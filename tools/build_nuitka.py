"""用 Nuitka 打包出单文件 AudioMixing.exe。

为什么不用 PyInstaller（2026-10-11 实测结论，详见 docs/BUG修复明细.md 第 3c 节）：
    PyInstaller 的单文件模式启动时会创建临时目录并把自己解压进去，
    这个动作会命中部分安全软件（火绒 HIPS / 游戏加加注入）的规则，
    典型报错：  Could not create temporary directory!
    换参数、换目录、清网络标记、改配置目录 —— 全都无效。
    Nuitka 的启动 stub 与 PyInstaller 的 bootloader 完全不同，
    换过去一次通过，产物体积还更小（20.3 MB vs 34 MB）。

前置条件：
    * 必须用 python.org 的官方 Python
      微软商店版 Python 不提供链接用库文件，Nuitka 会报：
          error: unable to find dynamic system library 'python313'
    * pip install nuitka numpy pyogg opuslib_next qrcode pillow
      （首次编译时 Nuitka 会自动下载 MinGW 编译器，约 100 MB）

用法：
    python tools/build_nuitka.py            # 编译
    python tools/build_nuitka.py --test     # 编译后跑一次自我检查

产物：
    dist_nuitka/AudioMixing.exe            单文件，可直接复制给别人
"""

from __future__ import annotations

import argparse
import os
import pathlib
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import zipfile


def _free_tcp_port() -> int:
    """让操作系统给一个当前空着的 TCP 端口（自检用，绝不碰用户正在跑的 17800）。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
    finally:
        s.close()


def _free_udp_port() -> int:
    """同上，UDP（音频端口）。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
    finally:
        s.close()

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "dist_nuitka"
NAME = "AudioMixing.exe"
ENTRY = "audiomixing_launcher.py"
BUILDMETA = ROOT / "audiomixing" / "_buildmeta.py"


def _padded_version() -> str:
    """把 audiomixing/__init__.py 的 __version__ 补成 Nuitka 要的四段数字。

    这里原来是写死的（1.22.0.0）—— 改版本号时极容易只改 __init__.py 而漏掉这里，
    结果 exe 右键属性里的版本和面板上的版本对不上，用户没法靠属性确认拿的是哪一版。
    直接从 __version__ 推就不会再漏。
    """
    src = (ROOT / "audiomixing" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', src)
    nums = [int(p) for p in re.findall(r"\d+", match.group(1))][:4] if match else []
    while len(nums) < 4:
        nums.append(0)
    return ".".join(str(n) for n in nums)

def nuitka_args(onedir: bool) -> list[str]:
    """Nuitka 参数。onedir=True 出免解包文件夹（推荐分发），False 出单文件。

    ★ 2026-10-21：用户另一台电脑（中文账户）双击单文件版完全没反应，而本机用
      中文 TEMP / 中文 APPDATA / 中文 exe 路径复现时都能启动。单文件模式每次运行都要
      往 %TEMP% 里解压自己，这是最容易被安全软件和超长中文路径卡住的一步；
      改成 onedir（--standalone）后启动时不再解压，是这次分发的默认形态。
    """
    return [
        "-m", "nuitka",
        # ★ 2026-10-21：显式用 zig + baseline（配合 build_env() 的 -mcpu=baseline），
        #   避免在支持 AVX-512 的构建机上生成只有 AVX-512 CPU 能跑的产物。
        "--zig",
        "--target-arch=x86_64",
        # ★ 2026-10-22：Nuitka 的全局依赖缓存（%LOCALAPPDATA%\Nuitka\...\library_dependencies）
        #   被系统/安全软件拒绝写入（WinError 5，depends_legacy 建目录都失败）。
        #   这个缓存只是加速，关掉不影响产物；zig 的缓存仍由 build_env() 的独立目录管理。
        "--disable-cache=all",
        # ★ 2026-10-26：默认 16 路 zig 并发在这台机器上会卡在 C 编译阶段
        #   （16 组 zig 进程全部 0 CPU、四十分钟不动）。限制到 4 路后能稳定完成。
        #   构建慢一点可以接受，构建卡死一小时不能接受。
        "--jobs=4",
        "--standalone" if onedir else "--onefile",
        "--assume-yes-for-downloads",          # 首次自动下载 MinGW 编译器
        "--enable-plugin=numpy",
        "--windows-console-mode=disable",      # 无控制台窗口（等同 PyInstaller --windowed）
        "--include-package=audiomixing",
        "--include-package-data=pyogg",        # opus.dll 随包走
        "--include-package-data=opuslib_next",
        "--include-package-data=qrcode",
        # ★ 2.59.12：不能再把整个 audiomixing/ui 目录塞进来 —— 历史版本把几十个旧手机
        #   APK 都堆在这里（205MB），每次启动都要解压，exe 也被撑到 41MB。
        #   网页文件由 ui_data_args() 只挑非 APK 的文件带入；当前版 APK 由 apk_args() 单独带。
        "--output-dir=dist_nuitka",
        "--output-filename=" + NAME,
        # 完整的版本信息 + 图标。不只是好看：
        # 未签名、又完全没有版本信息的单文件 exe，最容易被杀软的机器学习启发式
        # 判成 Trojan:Win32/Bearfoos.B!ml 之类的误报（2026-10-11 实测遇到）。
        # 正规软件都会带这些字段，补上能明显降低误报率。
        # 注意：Nuitka 要求这几个版本字段【成套出现】，只给其中一个会直接报错。
        "--company-name=Audio Mixing Project",
        "--product-name=Audio Mixing",
        "--file-description=Audio Mixing - LAN audio casting",
        # 版本号跟着 audiomixing/__init__.py 的 __version__ 走（v1.8 时写的是 1.1.0.0，
        # 结果文件属性里显示的版本和面板上的版本对不上，用户没法靠右键属性确认自己拿的是哪一版）。
        "--file-version=%s" % _padded_version(),
        "--product-version=%s" % _padded_version(),
        "--copyright=Apache License 2.0",
        ENTRY,
    ]


def installer_output_name(version: str) -> str:
    return "AudioMixing-v%s-setup.exe" % version


def installer_final_path(version: str) -> pathlib.Path:
    return ROOT / "release" / ("AudioMixing-v%s-安装版.exe" % version)


def _nsis_escape(value: str) -> str:
    """普通双引号 NSIS 字符串转义（$ 需要写成 $$）。"""
    return str(value).replace("$", "$$").replace('"', '$\\"')


def _stop_process_ps1_nsis() -> str:
    """只结束目标安装目录里的 AudioMixing.exe（不误杀其他目录的副本/用户进程）。

    返回写在 NSIS 反引号字符串里的片段：`$` 必须写成 `$$`，运行时会原样写进 .ps1。
    实测 Windows PowerShell 5 下 `Get-Process .Path` 对部分进程拿不到路径，
    用 `Get-CimInstance Win32_Process.ExecutablePath` 更可靠。
    """
    return (
        "$$p=[Environment]::GetEnvironmentVariable('AM_UNINSTALL_EXE');"
        "if($$p){$$f=[IO.Path]::GetFullPath($$p);"
        "Get-CimInstance Win32_Process -Filter \"Name='AudioMixing.exe'\" |"
        "Where-Object { $$_.ExecutablePath -and ([IO.Path]::GetFullPath($$_.ExecutablePath) -ieq $$f) } |"
        "ForEach-Object { Stop-Process -Id $$_.ProcessId -Force -ErrorAction SilentlyContinue }}"
    )


def installer_script(version: str, payload_dir: pathlib.Path,
                     out_file: pathlib.Path, icon: pathlib.Path | None = None) -> str:
    """★ 2.59.14：自建中文 NSIS 安装/卸载脚本。

    修掉 Nuitka 内置模板的三个问题：
      · 界面是英文（用户看不懂）→ `MUI_LANGUAGE "SimpChinese"` + 中文欢迎/完成/卸载文案；
      · 禁止用户改安装目录 → 保留标准目录页，默认 `%LOCALAPPDATA%\\Programs\\AudioMixing`，
        用户可自定义（`InstallDirRegKey` 记住上次位置）；
      · 卸载不提供删除个人配置选项、也不清自启动 → 卸载器中文询问是否删除
        `%APPDATA%\\AudioMixing`（/DELETEUSERDATA 删除、/KEEPUSERDATA 或静默默认保留），
        并清理开机自启动 Run 键/启动文件夹快捷方式，尽力清理防火墙规则。
    安装/卸载前只结束 `$INSTDIR\\AudioMixing.exe` 这个路径的进程，避免文件占用删一半。

    ★ 2.59.17：安装完成后把安装器自身复制到 `$INSTDIR\\版本管理\\AudioMixing-v<版本>-安装版.exe`，
    并清掉该目录里旧版本安装包，只保留当前最高版本这一份，供局域网更新使用。

    ★ 2.59.19：首次安装与更新安装区分：检测目标目录/注册表旧安装后，欢迎页与完成页
    使用两套不同标题和文案；安装段写入一次性 `install_state.ini`（mode=first/update +
    previous_version），供程序启动时提示对应的「首次安装」/「更新安装」信息。
    """
    version4 = ".".join((version.split(".") + ["0", "0", "0", "0"])[:4])
    if not all(part.isdigit() for part in version4.split(".")):
        version4 = _padded_version()
    icon_define = ""
    if icon and pathlib.Path(icon).is_file():
        icon_define = '!define MUI_ICON "%s"' % _nsis_escape(str(icon))
    payload = _nsis_escape(str(payload_dir / "*"))
    out_path = _nsis_escape(str(out_file))
    stop_ps1 = _stop_process_ps1_nsis()
    template = r'''Unicode true
!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "nsDialogs.nsh"
!include "LogicLib.nsh"

Name "乐桥AUDIO MIXING"
OutFile "@OUT_FILE@"
RequestExecutionLevel user
InstallDir "$LOCALAPPDATA\Programs\AudioMixing"
InstallDirRegKey HKCU "Software\Audio Mixing Project\Audio Mixing" "InstallDir"
BrandingText "乐桥AUDIO MIXING"

Var Dialog
Var IsUpdate
Var OldVer
Var OldVerText

VIProductVersion "@VERSION4@"
VIAddVersionKey "ProductName" "Audio Mixing"
VIAddVersionKey "CompanyName" "Audio Mixing Project"
VIAddVersionKey "FileDescription" "Audio Mixing - LAN audio casting"
VIAddVersionKey "FileVersion" "@VERSION@"
VIAddVersionKey "ProductVersion" "@VERSION@"
VIAddVersionKey "LegalCopyright" "Apache License 2.0"

!define MUI_ABORTWARNING
@ICON_DEFINE@
!define MUI_WELCOMEPAGE_TITLE "安装 乐桥AUDIO MIXING"
!define MUI_WELCOMEPAGE_TEXT "这个向导会把 乐桥AUDIO MIXING 安装到你的电脑。$\r$\n$\r$\n默认安装到当前用户目录，不需要管理员权限；点“下一步”可以自己修改安装位置。$\r$\n$\r$\n点击“下一步”继续。"
!define MUI_DIRECTORYPAGE_TEXT_TOP "选择安装位置：默认装到当前用户目录（无需管理员权限）；也可以点“浏览”改到你自己的文件夹。"
!define MUI_FINISHPAGE_TITLE "安装完成"
!define MUI_FINISHPAGE_TEXT "乐桥AUDIO MIXING 已经安装完成。$\r$\n$\r$\n桌面和开始菜单都有快捷方式；以后可以在 Windows“设置 → 应用”或软件“设置”页里卸载。$\r$\n$\r$\n个人配置独立保存在 C 盘用户目录，升级或卸载重装默认不会丢失。"

Function DetectInstallMode
  StrCpy $IsUpdate "0"
  StrCpy $OldVer ""
  StrCpy $OldVerText "旧版本（版本号未知）"
  ; 目标目录已有旧程序/卸载器 → 更新
  IfFileExists "$INSTDIR\AudioMixing.exe" am_mode_update
  IfFileExists "$INSTDIR\uninstall.exe" am_mode_update
  ; 本机注册表已有旧安装记录（即使这次选了新目录）也统一按更新安装，保证欢迎页/完成页/marker 一致
  ReadRegStr $R0 HKCU "Software\Audio Mixing Project\Audio Mixing" "InstallDir"
  ReadRegStr $OldVer HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Audio Mixing" "DisplayVersion"
  StrCmp $R0 "" am_check_oldver
  Goto am_mode_update
am_check_oldver:
  StrCmp $OldVer "" am_mode_done 0
am_mode_update:
  StrCpy $IsUpdate "1"
  StrCmp $OldVer "" am_mode_done
  StrCpy $OldVerText "v$OldVer"
am_mode_done:
FunctionEnd

Function .onInit
  Call DetectInstallMode
FunctionEnd

Function WelcomeCreate
  IfSilent am_welcome_done
  Call DetectInstallMode
  nsDialogs::Create 1018
  Pop $Dialog
  ${If} $Dialog == error
    Abort
  ${EndIf}
  ${If} $IsUpdate == "1"
    ${NSD_CreateLabel} 0 0 100% 24u "更新 乐桥AUDIO MIXING"
    Pop $0
    ${NSD_CreateLabel} 0 34u 100% 150u "检测到已安装旧版本 $OldVerText，本次是更新安装到 v@VERSION@。$\r$\n$\r$\n将停止旧版程序并覆盖安装目录，桌面/开始菜单快捷方式和卸载信息同步更新；$\r$\n个人配置（%APPDATA%\AudioMixing）不会改动。$\r$\n$\r$\n点击“下一步”继续。"
    Pop $0
  ${Else}
    ${NSD_CreateLabel} 0 0 100% 24u "安装 乐桥AUDIO MIXING"
    Pop $0
    ${NSD_CreateLabel} 0 34u 100% 150u "这个向导会把 乐桥AUDIO MIXING v@VERSION@ 首次安装到你的电脑。$\r$\n$\r$\n默认安装到当前用户目录，不需要管理员权限；点“下一步”可以自己修改安装位置。$\r$\n个人配置独立保存在 %APPDATA%\AudioMixing，以后升级或卸载重装默认不会丢失。$\r$\n$\r$\n点击“下一步”继续。"
    Pop $0
  ${EndIf}
  nsDialogs::Show
am_welcome_done:
FunctionEnd

Function WelcomeLeave
FunctionEnd

Function FinishCreate
  IfSilent am_finish_done
  Call DetectInstallMode
  nsDialogs::Create 1018
  Pop $Dialog
  ${If} $Dialog == error
    Abort
  ${EndIf}
  ${If} $IsUpdate == "1"
    ${NSD_CreateLabel} 0 0 100% 24u "更新完成"
    Pop $0
    ${NSD_CreateLabel} 0 34u 100% 150u "乐桥AUDIO MIXING 已从 $OldVerText 更新到 v@VERSION@。$\r$\n$\r$\n桌面和开始菜单快捷方式、卸载信息已更新；个人配置未改动。$\r$\n$\r$\n点击“完成”关闭向导。"
    Pop $0
  ${Else}
    ${NSD_CreateLabel} 0 0 100% 24u "安装完成"
    Pop $0
    ${NSD_CreateLabel} 0 34u 100% 150u "乐桥AUDIO MIXING v@VERSION@ 首次安装完成。$\r$\n$\r$\n桌面和开始菜单都有快捷方式；以后可以在 Windows“设置 → 应用”或软件“设置”页里卸载。$\r$\n$\r$\n点击“完成”关闭向导。"
    Pop $0
  ${EndIf}
  nsDialogs::Show
am_finish_done:
FunctionEnd

Function FinishLeave
FunctionEnd

Page custom WelcomeCreate WelcomeLeave
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
Page custom FinishCreate FinishLeave

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_UNPAGE_FINISH

!insertmacro MUI_LANGUAGE "SimpChinese"

Section "安装 乐桥AUDIO MIXING" SecInstall
  SectionIn RO
  SetShellVarContext current
  ; ★ 2.59.19：目录页最终确定 $INSTDIR 后再确认一次首次安装/更新安装，保证 marker 准确。
  Call DetectInstallMode
  InitPluginsDir
  ; 安装前只结束旧安装目录里的 AudioMixing.exe，防止旧进程占用文件导致覆盖失败
  System::Call 'kernel32::SetEnvironmentVariable(t "AM_UNINSTALL_EXE", t "$INSTDIR\AudioMixing.exe")'
  FileOpen $0 "$PLUGINSDIR\audiomixing-stop.ps1" w
  FileWrite $0 `@STOP_PS1@`
  FileClose $0
  nsExec::ExecToLog '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "$PLUGINSDIR\audiomixing-stop.ps1"'
  Pop $1
  Sleep 400

  SetOutPath "$INSTDIR"
  File /r "@PAYLOAD_DIR@"
  WriteUninstaller "$INSTDIR\uninstall.exe"

  ; ★ 2.59.17：安装目录内「版本管理」只保留当前版本的完整安装包（安装器自身副本）。
  ;   先清掉旧版本安装包，再把本次安装器复制成规范文件名；如果本次就是从
  ;   「版本管理」里双击运行的同一份安装包，跳过复制，避免源和目标相同导致失败。
  CreateDirectory "$INSTDIR\版本管理"
  Delete "$INSTDIR\版本管理\AudioMixing-v*-安装版.exe"
  Delete "$INSTDIR\版本管理\*.part"
  StrCpy $2 "$INSTDIR\版本管理\AudioMixing-v@VERSION@-安装版.exe"
  StrCmp "$EXEPATH" "$2" am_keep_self_installer
  ${GetFileName} "$EXEPATH" $3
  CopyFiles /SILENT "$EXEPATH" "$INSTDIR\版本管理"
  StrCmp "$3" "AudioMixing-v@VERSION@-安装版.exe" am_keep_self_installer
  Rename "$INSTDIR\版本管理\$3" "$2"
am_keep_self_installer:

  ; ★ 2.59.19：写一次性安装方式标记（first/update），程序启动读取后走不同提示流程。
  Delete "$INSTDIR\install_state.ini"
  ${If} $IsUpdate == "1"
    WriteINIStr "$INSTDIR\install_state.ini" "install" "mode" "update"
    WriteINIStr "$INSTDIR\install_state.ini" "install" "previous_version" "$OldVer"
  ${Else}
    WriteINIStr "$INSTDIR\install_state.ini" "install" "mode" "first"
    WriteINIStr "$INSTDIR\install_state.ini" "install" "previous_version" ""
  ${EndIf}
  WriteINIStr "$INSTDIR\install_state.ini" "install" "version" "@VERSION@"

  WriteRegStr HKCU "Software\Audio Mixing Project\Audio Mixing" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Audio Mixing" "DisplayName" "乐桥AUDIO MIXING"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Audio Mixing" "DisplayVersion" "@VERSION@"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Audio Mixing" "Publisher" "Audio Mixing Project"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Audio Mixing" "DisplayIcon" "$\"$INSTDIR\AudioMixing.exe$\""
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Audio Mixing" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Audio Mixing" "UninstallString" "$\"$INSTDIR\uninstall.exe$\""
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Audio Mixing" "QuietUninstallString" "$\"$INSTDIR\uninstall.exe$\" /S"
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Audio Mixing" "NoModify" 1
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Audio Mixing" "NoRepair" 1

  CreateShortcut "$DESKTOP\Audio Mixing.lnk" "$INSTDIR\AudioMixing.exe" "" "$INSTDIR\AudioMixing.exe" 0 SW_SHOWNORMAL "" "乐桥AUDIO MIXING"
  CreateDirectory "$SMPROGRAMS"
  CreateShortcut "$SMPROGRAMS\Audio Mixing.lnk" "$INSTDIR\AudioMixing.exe" "" "$INSTDIR\AudioMixing.exe" 0 SW_SHOWNORMAL "" "乐桥AUDIO MIXING"
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  InitPluginsDir
  ; 只结束安装目录里的 AudioMixing.exe（不误杀其他目录的副本/用户进程）
  System::Call 'kernel32::SetEnvironmentVariable(t "AM_UNINSTALL_EXE", t "$INSTDIR\AudioMixing.exe")'
  FileOpen $0 "$PLUGINSDIR\audiomixing-stop.ps1" w
  FileWrite $0 `@STOP_PS1@`
  FileClose $0
  nsExec::ExecToLog '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "$PLUGINSDIR\audiomixing-stop.ps1"'
  Pop $1
  Sleep 500

  ; 是否删除个人配置：/DELETEUSERDATA 删除；/KEEPUSERDATA 保留；无参数时中文询问（静默默认保留）
  ${GetParameters} $R0
  StrCpy $R1 "ask"
  ClearErrors
  ${GetOptions} $R0 "/DELETEUSERDATA" $R2
  IfErrors 0 un_delete_flag
  ClearErrors
  ${GetOptions} $R0 "/KEEPUSERDATA" $R2
  IfErrors 0 un_keep_flag
  Goto un_decide
un_delete_flag:
  StrCpy $R1 "delete"
  Goto un_decide
un_keep_flag:
  StrCpy $R1 "keep"
un_decide:
  StrCmp $R1 "delete" un_do_delete
  StrCmp $R1 "keep" un_do_keep
  IfSilent un_do_keep
  MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 "卸载 乐桥AUDIO MIXING 时，是否同时删除你的个人配置？$\r$\n$\r$\n个人配置独立保存在：$\r$\n$APPDATA\AudioMixing$\r$\n（节点名称、路由、端口、备份等，体积很小）$\r$\n$\r$\n选择“是”：删除个人配置，重装后回到默认状态。$\r$\n选择“否”：保留个人配置，以后重装或升级不会丢失。" IDNO un_do_keep
  StrCpy $R1 "delete"
  Goto un_do_delete
un_do_keep:
  Goto un_after_config
un_do_delete:
  RMDir /r "$APPDATA\AudioMixing"
  RMDir /r "$LOCALAPPDATA\Audio Mixing"
  Goto un_after_config
un_after_config:
  ; 清理开机自启动（Run 键 / 启动文件夹快捷方式）
  DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "AudioMixing"
  DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "AudioMixingNode"
  DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "AudioMixingLauncher"
  DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run" "AudioMixing"
  Delete "$SMSTARTUP\AudioMixing.lnk"
  Delete "$SMSTARTUP\Audio Mixing.lnk"
  Delete "$SMSTARTUP\AudioMixingNode.lnk"

  ; 尽力清理本程序防火墙规则（无管理员权限时系统会拒绝，忽略）
  nsExec::ExecToLog 'netsh advfirewall firewall delete rule name="Audio Mixing TCP"'
  nsExec::ExecToLog 'netsh advfirewall firewall delete rule name="Audio Mixing TCP-out"'
  nsExec::ExecToLog 'netsh advfirewall firewall delete rule name="Audio Mixing UDP"'
  nsExec::ExecToLog 'netsh advfirewall firewall delete rule name="Audio Mixing UDP-out"'
  nsExec::ExecToLog 'netsh advfirewall firewall delete rule name="audiomixing.exe"'

  Delete "$DESKTOP\Audio Mixing.lnk"
  Delete "$SMPROGRAMS\Audio Mixing.lnk"
  Delete "$INSTDIR\uninstall.exe"
  RMDir /r "$INSTDIR"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Audio Mixing"
  DeleteRegKey HKCU "Software\Audio Mixing Project\Audio Mixing"
SectionEnd
'''
    return (template.replace("@OUT_FILE@", out_path)
            .replace("@VERSION4@", version4)
            .replace("@VERSION@", _nsis_escape(version))
            .replace("@ICON_DEFINE@", icon_define)
            .replace("@STOP_PS1@", stop_ps1)
            .replace("@PAYLOAD_DIR@", payload))


def create_windows_installer(exe_path: pathlib.Path, version: str) -> pathlib.Path:
    """用自建中文 NSIS 脚本生成当前用户安装包（默认允许自定义安装位置）。"""
    payload_dir = exe_path.parent
    setup_out = OUT / installer_output_name(version)
    if setup_out.exists():
        setup_out.unlink()
    icon = ROOT / "tools" / "audiomixing.ico"
    script = installer_script(version, payload_dir, setup_out, icon=icon)
    build_dir = OUT / "audiomixing_launcher.installer-build"
    build_dir.mkdir(parents=True, exist_ok=True)
    script_path = build_dir / "installer.nsi"
    # NSIS Unicode 脚本必须带 UTF-8 BOM（否则中文报 Bad text encoding）
    script_path.write_text(script, encoding="utf-8-sig")

    nsis_cache = pathlib.Path(tempfile.mkdtemp(prefix="nuitka-nsis-cache-"))
    old_cache_env = os.environ.get("NUITKA_CACHE_DIR")
    os.environ["NUITKA_CACHE_DIR"] = str(nsis_cache)
    try:
        from nuitka.utils.Download import getCachedDownload
        makensis = getCachedDownload(
            name="nsis",
            url="https://downloads.sourceforge.net/project/nsis/NSIS%203/3.11/nsis-3.11.zip",
            is_arch_specific=None,
            specificity="3.11",
            binary=r"nsis-3.11\makensis.exe",
            unzip=True,
            flatten=False,
            message="Nuitka 需要 NSIS 生成 Windows 安装包，会下载并缓存供以后使用。",
            reject="需要 NSIS 才能生成 Windows 安装包。",
            assume_yes_for_downloads=True,
            download_ok=True,
        )
        if not makensis or not os.path.isfile(makensis):
            raise RuntimeError("无法获取 NSIS（makensis.exe）")
        proc = subprocess.run(
            [str(makensis), "/V2", str(script_path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if proc.returncode != 0 or not setup_out.is_file():
            detail = (proc.stderr or proc.stdout or "").strip()[-1200:]
            raise RuntimeError("NSIS 生成安装包失败（rc=%s）：%s" % (proc.returncode, detail))
        final_setup = installer_final_path(version)
        final_setup.parent.mkdir(parents=True, exist_ok=True)
        if final_setup.exists():
            final_setup.unlink()
        shutil.move(str(setup_out), str(final_setup))
        return final_setup
    finally:
        if old_cache_env is None:
            os.environ.pop("NUITKA_CACHE_DIR", None)
        else:
            os.environ["NUITKA_CACHE_DIR"] = old_cache_env
        shutil.rmtree(nsis_cache, ignore_errors=True)
        shutil.rmtree(build_dir, ignore_errors=True)


def buildmeta_args() -> list[str]:
    """把本次构建时间写进 audiomixing/_buildmeta.py，随包编进去。

    为什么：面板的「构建于」原本靠 exe 文件时间算，而 Nuitka onefile 下
    sys.executable 指向解包出来的临时 python.exe，取 mtime 失败 →
    面板显示「构建于 未知」（2026-10-14 实测）。写死一个时间常量就不依赖文件位置；
    exe 复制到桌面后文件时间会变，这个常量也不会跟着变。
    编完即删（.gitignore 已忽略），源码里不留构建痕迹。
    """
    import datetime

    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    BUILDMETA.write_text(
        '"""由 tools/build_nuitka.py 生成，不要手改，也不进仓库。"""\n'
        'BUILD_TIME = "%s"\n' % stamp,
        encoding="utf-8",
    )
    return ["--include-module=audiomixing._buildmeta"]


_BUILD_CACHE_DIRS: list[str] = []


def build_env() -> dict:
    """给本次构建一套全新的 zig 编译器缓存目录，并强制 baseline CPU。

    ★ 2026-10-21 真机事故（0xc000001d 非法指令）：
      构建机是 Ryzen 9800X3D（支持 AVX-512），对方是 Intel Core Ultra 5 125H（不支持）。
      Nuitka 用 zig 编译时，**链接阶段**从 compiler-rt 选了一个 AVX-512 的 memcpy
      （反汇编是 `vmovups zmm0, [rdx]`），程序在进入 Python 之前就崩，所以双击“完全没反应”、
      连 launcher.log 都没有。v2.1 单文件版和 v2.2 免解包版都崩在同一条指令上。

      关键：只加 CFLAGS=-mcpu=baseline 不够（compiler-rt 在链接时选），
      必须同时给 **LDFLAGS=-mcpu=baseline**。实测：
        · 不加 LDFLAGS：.text 里 95 条 zmm（AVX-512）指令；
        · 加上 LDFLAGS：0 条。
      这组参数让产物跑在任何 x86-64 CPU 上，而不是只在编译机上能跑。
    """
    env = dict(os.environ)
    cache = tempfile.mkdtemp(prefix="nuitka-zig-cache-")
    _BUILD_CACHE_DIRS.append(cache)
    env["ZIG_GLOBAL_CACHE_DIR"] = os.path.join(cache, "global")
    env["ZIG_LOCAL_CACHE_DIR"] = os.path.join(cache, "local")
    # ★ 2026-10-22：Nuitka 默认把模块/依赖缓存放在 %LOCALAPPDATA%\Nuitka\Nuitka\Cache，
    #   这台机器上被沙箱/安全软件拒绝写入（建 depends_legacy 目录都 WinError 5）。
    #   Nuitka 支持 NUITKA_CACHE_DIR，把整套缓存也挪到本次构建的临时目录里，
    #   既不和系统权限打架，也不会把上一次的旧缓存喂回来。
    env["NUITKA_CACHE_DIR"] = os.path.join(cache, "nuitka")
    env["CFLAGS"] = "-mcpu=baseline"
    env["CXXFLAGS"] = "-mcpu=baseline"
    env["LDFLAGS"] = "-mcpu=baseline"
    return env


def icon_args() -> list[str]:
    """带上图标（有则用，没有就跳过）。"""
    ico = ROOT / "tools" / "audiomixing.ico"
    if ico.is_file():
        return ["--windows-icon-from-ico=%s" % ico]
    print("[build] 提示：没找到 tools/audiomixing.ico，本次不带图标")
    return []


def opus_dll_args() -> list[str]:
    """把 opus.dll 明确放进包里 + 放到 exe 旁边（双保险）。

    实测（2026-10-11）：Nuitka 打包版界面报
        RuntimeError: Opus 不可用: Could not find Opus library.
    原因：打包后模块的 __file__ 指向源码路径，而且 Nuitka 不设
    sys.frozen / sys._MEIPASS，原来那几个搜索分支全部落空。
    这里除了带上包数据，还把 dll 复制到 exe 同级（onefile 解压根目录），
    配合 audiomixing/audio/opus.py 的多路径查找一定能命中。
    """
    try:
        import pyogg

        dll = pathlib.Path(pyogg.__file__).resolve().parent / "opus.dll"
        if dll.is_file():
            return ["--include-data-files=%s=opus.dll" % dll]
        print("[build] 警告：没找到 pyogg/opus.dll，打包后可能没有 Opus 压缩")
    except Exception as exc:
        print("[build] 警告：定位 pyogg 失败（%s），继续打包" % exc)
    return []


def ui_data_args() -> list[str]:
    """把面板网页文件打进包，但**排除 audiomixing/ui 里堆积的历史 APK**。

    历史原因：每次发版都把新的 `AudioMixing-手机版-v*.apk` 复制进 audiomixing/ui，
    到 2.59.11 已经堆了 57 个（约 205MB）。旧打包参数 `--include-data-dir=audiomixing/ui`
    会把它们全带进单文件 exe 的 payload：
      · payload 从约 100MB 膨胀到约 308MB → 每次双击启动解压慢 1 秒多；
      · exe 从约 23MB 涨到 41MB（Nuitka 整体压缩把近似 APK 去重了，但仍占体积）。
    现在只带网页/脚本文件；当前版本手机 APK 由 `apk_args()` 单独带入，一份就够。
    """
    ui = ROOT / "audiomixing" / "ui"
    out: list[str] = []
    if not ui.is_dir():
        return out
    for path in sorted(ui.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() == ".apk":
            continue
        rel = path.relative_to(ui).as_posix()
        out.append("--include-data-files=%s=audiomixing/ui/%s" % (path, rel))
    return out


def webview_args() -> list[str]:
    """WebView2 原生窗口（pywebview + pythonnet + clr_loader）的打包参数。

    ★ 2.59.13：启动器改用 WebView2 原生窗口后，pywebview 的平台后端是运行时
      动态 import 的（`webview.platforms.winforms` / `edgechromium`），Nuitka
      静态扫描看不到；pythonnet 与 clr_loader 还要在包目录里找到 .NET 运行时
      和 WebView2 互操作 DLL，所以必须显式带上模块与数据目录。缺一项，冻结后
      就会在 `NativePanel.create()/run()` 抛异常并悄悄退回 Edge 窗口。
    """
    try:
        import clr_loader
        import pythonnet
        import webview
    except Exception as exc:
        print("[build] 警告：定位 pywebview/pythonnet 失败（%s），本次不带原生窗口依赖" % exc)
        return []
    webview_root = pathlib.Path(webview.__file__).resolve().parent
    pythonnet_root = pathlib.Path(pythonnet.__file__).resolve().parent
    clr_root = pathlib.Path(clr_loader.__file__).resolve().parent
    args = [
        "--include-module=clr",
        "--include-module=webview.platforms.winforms",
        "--include-module=webview.platforms.edgechromium",
    ]
    data_dirs = (
        (webview_root / "lib", "webview/lib"),
        (webview_root / "js", "webview/js"),
        (pythonnet_root / "runtime", "pythonnet/runtime"),
        (clr_root / "ffi" / "dlls", "clr_loader/ffi/dlls"),
    )
    for src, dst in data_dirs:
        if src.is_dir():
            args.append("--include-data-dir=%s=%s" % (src, dst))
        else:
            print("[build] 警告：缺少原生窗口数据目录 %s" % src)
    return args


def apk_args() -> list[str]:
    """把手机端安装包编进包里 —— 面板的「扫码装 App」页要能自己把 APK 发给手机。

    为什么要编进去：那个安装页是**电脑面板**提供的，用户扫码时手机上还什么都没有。
    如果只靠"exe 旁边放一个 apk"，exe 一旦被单独拷走，这个入口就废了 ——
    2026-10-15 用户现场就是这样：页面报「这台电脑上还没有手机端安装包」。
    （编进去之后 apk_path() 走 audiomixing/ui 那一条就能找到，旁边那份仍然优先。）
    """
    # ★ 2026-11-04（第 6 条）：编进包里的名字也带手机端版本号，
    #   面板下载时 `Content-Disposition` 与文件本体一致，用户能一眼看出装的是哪版。
    src_text = (ROOT / "audiomixing" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__phone_version__\s*=\s*"([^"]+)"', src_text)
    ver = match.group(1) if match else "0"
    target = "audiomixing/ui/AudioMixing-手机版-v%s.apk" % ver
    for cand in (ROOT / "release" / "GOGO" / ("AudioMixing-手机版-v%s.apk" % ver),
                 ROOT / "release" / ("AudioMixing-手机版-v%s.apk" % ver),
                 ROOT / "release" / "GOGO" / "AudioMixing-手机版.apk",
                 ROOT / "release" / "AudioMixing-mic.apk",
                 ROOT / "tools" / "installer_payload" / ("AudioMixing-手机版-v%s.apk" % ver),
                 ROOT / "tools" / "installer_payload" / "AudioMixing-mic.apk"):
        if cand.is_file():
            return ["--include-data-files=%s=%s" % (cand, target)]
    print("[build] 提示：没找到手机端 APK，本次不编进包里（安装页只能从 exe 旁边找）")
    return []


def _version_text() -> str:
    """面板上显示的版本号（例如 2.2），用来给 zip 命名。"""
    src = (ROOT / "audiomixing" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', src)
    return match.group(1) if match else "0"


def _find_built_exe(onedir: bool) -> pathlib.Path | None:
    """Nuitka 的产物位置：单文件在 OUT/NAME，免解包在 OUT/<name>.dist/NAME。"""
    if not onedir:
        direct = OUT / NAME
        return direct if direct.is_file() else None
    candidates = [p for p in OUT.rglob(NAME) if p.parent != OUT]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def _zip_onedir(exe: pathlib.Path) -> pathlib.Path:
    """把 <name>.dist 整个文件夹压成 zip，顶层目录固定叫 AudioMixing。

    这样对方解压出来就是一个完整的 AudioMixing 文件夹，双击里面的 AudioMixing.exe
    即可，不需要每次启动再往 %TEMP% 解压自己。
    """
    root = exe.parent
    out = ROOT / "release" / ("AudioMixing-v%s-免解包版.zip" % _version_text())
    out.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            zf.write(path, arcname=str(pathlib.Path("AudioMixing") / path.relative_to(root)))
            total += path.stat().st_size
        # ★ 2026-10-21：把一键诊断也放进去，和 exe 同级。对方解压后直接双击
        #   AudioMixing-诊断.bat 就能把启动环境/拦截情况带回来，不用再教他找路径。
        diag = ROOT / "release" / "诊断工具"
        for name in ("AudioMixing-诊断.bat", "diagnose.ps1"):
            path = diag / name
            if path.is_file():
                zf.write(path, arcname=str(pathlib.Path("AudioMixing") / name))
                total += path.stat().st_size
    print("[build] 已打包: %s  %.1f MB（解压后 %.1f MB）"
          % (out, out.stat().st_size / 1024 / 1024, total / 1024 / 1024))
    return out


def _pe_text_bytes(exe: pathlib.Path) -> bytes:
    """取 PE 的 .text 段（单文件取 stub，免解包取主程序）。"""
    data = exe.read_bytes()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    num_sec = struct.unpack_from("<H", data, pe + 6)[0]
    opt_size = struct.unpack_from("<H", data, pe + 20)[0]
    sec_off = pe + 24 + opt_size
    for i in range(num_sec):
        base = sec_off + i * 40
        name = data[base:base + 8].rstrip(b"\0")
        vsize, vaddr, rawsize, rawptr = struct.unpack_from("<IIII", data, base + 8)
        if name == b".text":
            return data[rawptr:rawptr + rawsize]
    return b""


def check_portable_isa(exe: pathlib.Path) -> bool:
    """发布前的 CPU 兼容门禁：产物里不能有 AVX-512（zmm）指令。

    ★ 2026-10-21 真机事故：构建机 Ryzen 9800X3D 有 AVX-512，zig 在链接时选了
      AVX-512 的 memcpy；对方 Intel Ultra 5 125H 没有 AVX-512，启动第一条
      `vmovups zmm0` 就 0xc000001d（非法指令），双击完全没反应。
      这扇门就是防止再交付一颗“只有编译机能跑”的 exe。
    """
    text = _pe_text_bytes(exe)
    if not text:
        print("[build] 可移植性检查: 没找到 .text 段，跳过")
        return True
    # 已知的 AVX-512 memcpy 特征（不依赖 capstone 也能抓到这次事故）
    if b"\x62\xf1\x7c\x48" in text:
        print("[build] 可移植性检查: 发现 AVX-512 memcpy 特征 => FAIL")
        return False
    try:
        from capstone import Cs, CS_ARCH_X86, CS_MODE_64
    except Exception:
        print("[build] 可移植性检查: 未安装 capstone，只做了特征字节检查 => PASS（建议装 capstone 做全量扫描）")
        return True
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    zmm = 0
    # ★ 2.54.36：旧实现逐个扫描 0x62 字节并从那里强制反汇编，会把别的指令位移/立即数里
    #   恰好出现的 0x62 误当成 EVEX 前缀（2.54.36 构建就误报 1 条 vpermt2q）。
    #   改为从 .text 段起点做线性反汇编，只在真实指令边界上统计 zmm 指令。
    try:
        for ins in md.disasm(text, 0):
            if "zmm" in (ins.mnemonic + " " + ins.op_str):
                zmm += 1
    except Exception:
        pass
    print("[build] 可移植性检查: AVX-512(zmm) 指令 %d 条 => %s" % (zmm, "PASS" if zmm == 0 else "FAIL"))
    return zmm == 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true", help="编译后启动一次，检查面板是否响应")
    ap.add_argument("--onedir", action="store_true",
                    help="打包成免解包文件夹（--standalone），并 zip 到 release/")
    ap.add_argument("--no-zip", action="store_true", help="onedir 时不生成 zip")
    ap.add_argument("--zip", action="store_true",
                    help="onedir 时额外生成免解包 zip（仅安装版模式下默认不输出）")
    ap.add_argument("--installer", action="store_true",
                    help="onedir 时生成中文当前用户安装包（NSIS，需联网下载一次 NSIS）")
    args = ap.parse_args()

    # 1. 官方 Python 检查：商店版没有链接库，直接给出可读的错误
    exe = pathlib.Path(sys.executable)
    if "WindowsApps" in str(exe):
        print("[build] 当前是微软商店版 Python，Nuitka 无法编译。")
        print("[build] 请装 python.org 官方版后重试：")
        print("[build]   https://www.python.org/downloads/windows/")
        print("[build]   （安装时勾 InstallAllUsers=0，商店版可以共存）")
        return 2

    # 2. 编译
    extra = opus_dll_args() + icon_args() + apk_args() + ui_data_args() + webview_args()
    if extra:
        print("[build] 已附带 opus.dll、图标、界面文件、原生窗口依赖，以及当前版本手机端安装包（历史 APK 不进包）")
    extra = extra + buildmeta_args()
    print("[build] Nuitka 编译中（首次会下载 MinGW，约 100 MB，10-30 分钟）…")
    # ★ 2026-10-19 用户：「本次测试中发现各个链路的音频质量出现了下降，存在短小杂音」——
    #   时间上正好压在我连着编译的那几分钟里：Nuitka 会把所有核吃满，实时音频线程抢不到
    #   CPU 就是一声"咔"。编译本身不赶时间，所以整棵进程树都降到**低于正常**优先级：
    #   音频优先，编译慢一点无所谓。（Windows 子进程默认继承父进程的优先级类别，
    #   zig/clang 那些子进程也跟着降下来。）
    flags = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
    cmd = nuitka_args(args.onedir)
    try:
        rc = subprocess.call([sys.executable, *cmd[:-1], *extra, cmd[-1]],
                             cwd=ROOT, env=build_env(), creationflags=flags)
    finally:
        # 构建时间那个模块只在编译期存在（已编进产物），编完即删
        try:
            BUILDMETA.unlink()
        except OSError:
            pass
        # ★ 2.54.16：本次构建的 zig/Nuitka 缓存约 700MB，用完即删。
        #   旧代码把目录建在 %TEMP%\nuitka-zig-cache-* 后从不清理，真机已累计 106 个 ≈72GB。
        for _cache in _BUILD_CACHE_DIRS:
            shutil.rmtree(_cache, ignore_errors=True)
        _BUILD_CACHE_DIRS.clear()
    if rc != 0:
        print("[build] 失败，退出码 %d" % rc)
        return rc

    made = _find_built_exe(args.onedir)
    if made is None:
        print("[build] 没有找到产物 %s（onedir=%r）" % (OUT, args.onedir))
        return 1
    print("[build] 完成: %s  %.1f MB" % (made, made.stat().st_size / 1024 / 1024))
    if not check_portable_isa(made):
        print("[build] 产物包含目标 CPU 不支持的 AVX-512 指令，拒绝交付")
        return 1
    if args.onedir and args.installer:
        try:
            final_setup = create_windows_installer(made, _version_text())
        except Exception as exc:
            print("[build] 生成安装包失败: %s" % exc)
            return 1
        print("[build] 安装包: %s  %.1f MB"
              % (final_setup, final_setup.stat().st_size / 1024 / 1024))
    want_zip = bool(args.onedir and not args.no_zip and (args.zip or not args.installer))
    if want_zip:
        _zip_onedir(made)
        print("[build] 分发方式：把 zip 整个发给对方，解压后运行 AudioMixing.exe")
    elif args.onedir and args.installer:
        print("[build] 分发方式：交付安装版（当前用户安装、可自定义目录、中文卸载）；未额外输出 zip/单文件")
    else:
        print("[build] 提示: 这个文件可以单独复制给别人（第一次运行需在 SmartScreen 点「仍要运行」）")
    print("[build] 提示: 不要放在反复编译的目录里运行 —— 那个目录可能已被安全软件按路径拦截")

    # 3. 可选自检：不只看端口活没活，还要断言"编进去的确实是这一版"
    if args.test:
        import json
        import time
        import urllib.request

        # ★ 2026-10-16 修三件事（都是实测撞出来的）：
        #   ① 自检原来写死 17800 —— 用户**正开着面板**时，这里的 healthz 会打到**他那一个
        #      旧实例**上去，于是"面板已响应"是**假通过**（根本没验证到新 exe）；
        #      而且新 exe 一起就被"旧实例"拦住 / 或反过来把用户那个实例挤掉。
        #   ② 现在自检跑在一个**临时空端口**上：既碰不到用户的实例，也不可能对着别人的
        #      面板假通过（端口是我们刚探测确认没人听的）。
        #   ③ **自检绝不能写用户的配置**。改成临时端口之后踩到了这一条：exe 的 serve 会把
        #      web_port/audio_port 存进配置，于是自检那两个随机端口被写进了**用户真实配置**
        #      （%APPDATA%\AudioMixing\config.json）—— 用户下次双击，面板就跑到 57590
        #      这种端口上，手机和另一台电脑都找不到他。审计工具当场抓到。
        #      `AUDIOMIXING_HOME` 指向一次性目录，exe 的一切读写都落在里面，编完就删。
        #      （tools/selftest_twonode.py 早就这么做了，这里照抄它的做法。）
        test_port = _free_tcp_port()
        test_audio = _free_udp_port()
        # ★ 2026-10-21：自检必须覆盖“中文账户”的真实形态 —— 中文 TEMP（单文件解压路径）、
        #   中文配置目录、中文 exe 所在目录。只在本机 ASCII 路径下通过，不能算过。
        cn_root = tempfile.mkdtemp(prefix="AudioMixing-构建自检-中文-")
        cn_temp = os.path.join(cn_root, "临时目录")
        sandbox = os.path.join(cn_root, "配置目录")
        os.makedirs(cn_temp, exist_ok=True)
        env = dict(os.environ)
        env["TEMP"] = cn_temp
        env["TMP"] = cn_temp
        env["AUDIOMIXING_HOME"] = sandbox
        print("[build] 启动并等待面板（自检端口 %d，不碰 17800；中文临时目录 %s）…"
              % (test_port, cn_root))
        proc = subprocess.Popen(
            [str(made), "serve", "--host", "127.0.0.1",
             "--web-port", str(test_port), "--audio-port", str(test_audio)],
            cwd=str(made.parent), env=env,
        )
        build = {}
        cfg_ok = False
        try:
            for _ in range(40):
                time.sleep(2)
                try:
                    with urllib.request.urlopen("http://127.0.0.1:%d/healthz" % test_port, timeout=3) as r:
                        if r.status == 200:
                            print("[build] 面板已响应 (ok)  http://127.0.0.1:%d" % test_port)
                            break
                except Exception:
                    continue
            else:
                print("[build] 面板 80 秒内没响应 —— 请手动双击确认")
                return 1
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/api/status" % test_port, timeout=10) as r:
                    build = (json.loads(r.read().decode("utf-8")) or {}).get("build") or {}
            except Exception as exc:
                print("[build] 读 /api/status 失败: %s" % exc)
            # 配置必须真的落到中文目录里（读一次，确认不是空文件/编码坏）
            cfg_file = os.path.join(sandbox, "config.json")
            cfg_ok = os.path.isfile(cfg_file)
            if cfg_ok:
                try:
                    json.loads(pathlib.Path(cfg_file).read_text(encoding="utf-8"))
                except Exception as exc:
                    print("[build] 中文配置读取失败: %s" % exc)
                    cfg_ok = False
        finally:
            # onefile 的 exe 是个 stub，真正在跑面板的是它拉起来的子进程 ——
            # 只 terminate() 那个 stub 会留下一个**仍然占着自检端口的孤儿**，
            # 于是下一次自检会被"旧实例"拦住（2026-10-15 实测）。
            # 必须连整棵树一起收掉。
            try:
                subprocess.call(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                proc.terminate()
            # ★ 2026-10-18 补一道兜底（实测撞到两次）：onefile 的 stub 有时已经自己退出，
            #   这时 `taskkill /T` 再也找不到那棵"树"，它拉起来的**孤儿**子进程会活下来，
            #   一直占着构建目录里的 opus.dll —— 表现就是**下一次编译**直接
            #   `PermissionError: dist_nuitka\audiomixing_launcher.dist\opus.dll` 失败，
            #   而报错完全指不到"上一次自检留下的孤儿"这个真凶。
            #   所以按"可执行文件就在构建目录里"再扫一遍清干净；
            #   用户在桌面上跑的那颗 exe 不在这个目录里，不会被误伤。
            try:
                if os.name == "nt":
                    pat = str(OUT).replace("'", "''")
                    out = subprocess.run(
                        ["powershell", "-NoProfile", "-Command",
                         ("Get-Process -ErrorAction SilentlyContinue | "
                          "Where-Object { $_.Path -like '%s*' } | ForEach-Object { $_.Id }" % pat)],
                        capture_output=True, text=True, timeout=20).stdout or ""
                    for pid in [x.strip() for x in out.splitlines() if x.strip().isdigit()]:
                        subprocess.call(["taskkill", "/F", "/PID", pid],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass
            # 临时配置目录只服务这一次自检，编完就删（源码里不留构建痕迹）。
            shutil.rmtree(cn_root, ignore_errors=True)

        # 这条断言是 2026-10-14 那次事故的门禁：源码和 C 都是新的，
        # 却因为 zig 缓存把旧目标文件链接进来，交付了一颗跑旧逻辑的 exe。
        # 2026-10-21 再加一条：版本号必须等于源码里的 __version__（防止又交付旧产物）。
        channel = build.get("channel")
        build_time = build.get("build_time") or ""
        version = build.get("version") or ""
        ok = channel == "exe" and bool(build_time) and version == _version_text() and cfg_ok
        print("[build] 自检: channel=%r version=%r build_time=%r 中文配置落盘=%r => %s"
              % (channel, version, build_time, cfg_ok, "OK" if ok else "FAIL"))
        if not ok:
            print("[build] 自检失败：产物里的版本/配置不对，别交付。")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
