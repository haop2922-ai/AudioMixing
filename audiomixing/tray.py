"""托盘图标：程序在后台跑，右下角有个图标可以管它。

为什么要自己写
    不用第三方库。Windows 的 Shell_NotifyIcon 用 ctypes 直接调，几十行就够，
    打包出来的体积也不增加。

菜单
    左键双击   打开监控
    右键       打开监控 / 打开控制台 / 停止服务并退出
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from ctypes import wintypes

WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B
WM_NULL = 0x0000
WM_TIMER = 0x0113
WM_APP = 0x8000
# ★ 2026-12-28：托盘图标添加失败/任务栏重建后的重试定时器
TRAY_RETRY_TIMER_ID = 0x4D58
TRAY_RETRY_INTERVAL_MS = 2000
TRAY_RETRY_LOG_EVERY = 15
WM_TRAY = WM_APP + 1
# ★ 2.59.13：第二次双击 exe 时，由新进程给正在运行的托盘窗口发这条消息，把原生窗口提到前台
WM_SHOW_PANEL = WM_APP + 2
NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_RIGHTBUTTON = 0x0002
ID_OPEN_MONITOR = 1001
ID_OPEN_PANEL = 1002
ID_DIAGNOSE = 1005
ID_FIREWALL = 1004
ID_QUIT = 1003
ID_BUNDLE = 1006
ID_RECOVER = 1007
ID_OVERLAY = 1009
ID_OVERLAY_MOVE = 1010

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


class NOTIFYICONDATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
    ]



class WNDCLASSW(ctypes.Structure):
    """窗口类结构。ctypes.wintypes 里没有，得自己写。"""
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HANDLE),
        ("hIcon", wintypes.HANDLE),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HANDLE),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


# 作者：haop2922（HWHHYN）
def _find_edge() -> str:
    """找 Edge 的可执行文件；找不到返回空串（那时才退回默认浏览器）。

    为什么自己找、不跨模块 import：这里原来写的是
    ``from wavelink_launcher import _find_edge`` —— 可模块早就改名成
    audiomixing_launcher 了，那个 import 必然失败、异常又被吞掉，于是 edge 恒为空、
    每次都走 webbrowser.open：用户双击托盘图标看到的是「网页版」，
    而不是那个没有地址栏的应用窗口（2026-10-14 用户现场）。
    """
    for path in (
        os.path.join(os.environ.get("ProgramFiles(x86)", ""), "Microsoft", "Edge",
                     "Application", "msedge.exe"),
        os.path.join(os.environ.get("ProgramFiles", ""), "Microsoft", "Edge",
                     "Application", "msedge.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Edge",
                     "Application", "msedge.exe"),
    ):
        if path and os.path.isfile(path):
            return path
    return ""


def _is_panel_title(text: str) -> bool:
    """窗口标题是不是我们打开的面板窗（排除普通浏览器标签页）。"""
    t = str(text or "").strip()
    if not t.startswith("Audio Mixing"):
        return False
    return not any(s in t for s in (" - Microsoft", " - Google Chrome", " - Mozilla", " - Edge"))


def _panel_windows() -> list[tuple[int, str]]:
    """当前所有可见顶层窗口的 (HWND, 标题)，按 z 序。"""
    if sys.platform != "win32":
        return []
    try:
        user32 = ctypes.windll.user32
        rows: list[tuple[int, str]] = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def callback(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            rows.append((int(hwnd), buf.value))
            return True

        user32.EnumWindows(WNDENUMPROC(callback), 0)
        return rows
    except Exception:
        return []


def pick_panel_window(windows: list[tuple[int, str]]) -> int:
    """从窗口列表里挑出第一个面板窗；没有返回 0。纯函数，便于单测。"""
    for hwnd, title in windows:
        if _is_panel_title(title):
            return int(hwnd)
    return 0


def _raise_window(handle: int) -> None:
    if not handle or sys.platform != "win32":
        return
    try:
        user32 = ctypes.windll.user32
        user32.ShowWindow(int(handle), 9)
        user32.SetForegroundWindow(int(handle))
    except Exception:
        pass


def _open_url(url: str) -> None:
    """用应用模式打开页面；已有面板窗就提窗，绝不再开第二个。

    ★ Q1（2026-11-16）：这里原来每次都直接 `Edge --app` 开新窗，完全绕过去重。
      托盘在没有注入启动器 opener 时会走到这里，于是每点一次多一个窗口。
    """
    existing = pick_panel_window(_panel_windows())
    if existing:
        _raise_window(existing)
        return
    edge = _find_edge()
    if edge:
        try:
            profile = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
                                   "Audio Mixing", "panel-profile")
            args = [edge, "--app=" + url, "--window-size=1000,700",
                    "--no-first-run", "--no-default-browser-check"]
            try:
                os.makedirs(profile, exist_ok=True)
                args.append("--user-data-dir=" + profile)
            except OSError:
                pass
            subprocess.Popen(args, creationflags=_NO_WINDOW, close_fds=True)
            return
        except Exception:
            pass
    try:
        import webbrowser

        webbrowser.open(url)
    except Exception:
        pass


def open_url_fallback(url: str) -> None:
    """给 cli/启动器用的兜底入口：应用模式 + 去重（不再直接开普通浏览器窗）。"""
    _open_url(url)


_PANEL_OPENER = None


def set_panel_opener(opener) -> None:
    """由启动器注入 `open_monitor`。

    ★ 2026-10-26：冻结包里 `__main__` 不一定能拿到启动器的函数，
      `import audiomixing_launcher` 也不一定成立。直接注入函数最稳，
      保证托盘和启动器走**同一套**去重逻辑。
    """
    global _PANEL_OPENER
    _PANEL_OPENER = opener


def _resolve_panel_opener():
    """拿启动器里的 `open_monitor`（带去重/提窗）；拿不到就返回 None。"""
    if callable(_PANEL_OPENER):
        return _PANEL_OPENER
    try:
        import __main__ as main_module

        opener = getattr(main_module, "open_monitor", None)
        if callable(opener):
            return opener
    except Exception:
        pass
    try:
        from audiomixing_launcher import open_monitor as opener

        return opener
    except Exception:
        return None


def _panel_url(address: str, page: str = "") -> str:
    """旧页面名 → 新控制台对应页面（与启动器 `_panel_url` 同一口径）。

    ★ 2026-12-19：老独立监控页 `/monitor` 不再作为入口，托盘「打开监控」/双击
    一律打开新控制台的监控页（/?pane=monitor）；空 page 是控制台首页。
    """
    base = str(address or "").rstrip("/")
    name = str(page or "").strip().lstrip("/")
    if not name:
        return base + "/"
    if name in ("monitor", "diagnose", "ver", "auto", "qr",
                "status", "devices", "cast", "multi"):
        return base + "/?pane=" + name
    return base + "/" + name


def _open_panel(address: str, page: str = "monitor") -> None:
    """托盘打开监控/控制台：必须走和启动器同一套去重逻辑。

    ★ 2026-10-26 用户反馈：窗口无限开仍存在。根因是托盘双击和菜单直接调
      `_open_url`，每次都 `Edge --app` 开一个新窗，完全绕过启动器的互斥体。
      这里统一改成调用启动器的 `open_monitor()`：已有窗口就提窗，不再新开。
    ★ 2026-12-19：page="monitor" 现在由启动器映射成新控制台的 ?pane=monitor，
      不再激活老独立监控页；兜底 `_open_url` 也用同一个映射。
    """
    opener = _resolve_panel_opener()
    if opener is not None:
        try:
            opener(address, page)
            return
        except Exception:
            pass
    _open_url(_panel_url(address, page))


# 作者：haop2922（HWHHYN）
def _real_exe() -> str:
    """这次运行"到底是哪个程序"—— 用户双击的那颗 exe，源码运行时是入口 .py。

    为什么不能直接信 sys.frozen / sys.executable（2026-10-15 自检时抓到的真缺陷）：
      Nuitka onefile **既不设 sys.frozen**，又把 __file__ 指进**每次运行都不同的**
      解包临时目录（...\\Temp\\onefile_<pid>_<随机串>\\audiomixing\\tray.py）。
      于是原来的判断走的是"源码那条分支"，算出来的路径是那个临时目录里的
      audiomixing_launcher.py —— 后果是：
        · 放行防火墙写出来的规则绑在一个临时路径上，等于**什么都没放行**：
          用户点完按钮，诊断报告还是写「规则没有覆盖当前路径」，手机照样连不上；
        · 托盘图标 ExtractIconW 拿到的是那个 .py，取不到图标 → 退化成系统默认图标。
      正确做法和 webui.py 里那处一致：先问 Nuitka 的 __compiled__ 要原始 exe 路径。
    注意这几个候选可能指向不存在的路径（比如解包出来的临时 python.exe），
    所以逐个 is_file() 试，第一个真实存在的才算数。
    """
    comp = globals().get("__compiled__")
    if comp is not None:
        for attr in ("original_argv0", "containing_dir"):
            try:
                value = getattr(comp, attr, None)
            except Exception:
                continue
            if value and os.path.isfile(str(value)):
                return str(value)
    if getattr(sys, "frozen", False) and sys.executable:       # PyInstaller
        return sys.executable
    try:
        argv0 = str(sys.argv[0] or "")
    except Exception:
        argv0 = ""
    if argv0 and os.path.isfile(argv0):
        return os.path.abspath(argv0)
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "audiomixing_launcher.py"))


class FirewallError(RuntimeError):
    """★ 2.54.31：启动管理员放行失败（用户取消 UAC / 无管理员权限 / 系统拒绝启动）。"""

    def __init__(self, message: str, bat: str = "") -> None:
        super().__init__(message)
        self.bat = bat


def _runtime_state_dir() -> str:
    """★ 2.59.20：放行批处理/结果不再写 %TEMP%，改用持久本地目录。"""
    base = (os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
            or os.path.expanduser("~"))
    return os.path.join(base, "Audio Mixing")


def firewall_result_path() -> str:
    """放行批处理写回的完成标记（诊断页「一键修复」轮询用）。"""
    return os.path.join(_runtime_state_dir(), "firewall.result")


def firewall_result_state() -> dict[str, str]:
    """读取放行完成标记：pending（还没写入）/ ok / fail（带原因）。只读。"""
    path = firewall_result_path()
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read().strip()
    except OSError:
        return {"state": "pending", "detail": ""}
    upper = text.upper()
    if upper.startswith("RUNNING:"):
        key = text.split(":", 1)[1].strip().lower() if ":" in text else ""
        labels = {
            "clean": "正在清理旧版本防火墙规则…",
            "del": "正在删除旧 TCP/UDP 规则…",
            "tcp": "正在添加 TCP 放行规则…",
            "udp": "正在添加 UDP 放行规则…",
            "verify": "正在校验放行规则…",
        }
        return {"state": "running", "detail": labels.get(key, key or "正在放行…")}
    if upper.startswith("OK"):
        return {"state": "ok", "detail": ""}
    if upper.startswith("FAIL"):
        detail = text.split(":", 1)[1].strip() if ":" in text else "rules"
        if detail == "rules":
            detail = "没有成功创建当前程序的 TCP/UDP 入站规则"
        return {"state": "fail", "detail": detail}
    return {"state": "pending", "detail": ""}


def add_firewall_rules(*, strict: bool = False) -> str:
    """给当前程序在防火墙上放行入站 TCP 和 UDP，返回批处理文件的路径。

    为什么写成批处理再以管理员运行：
        之前是把整串 netsh 命令拼成一个字符串交给 cmd，引号和大于号太容易出错，
        点了没反应也看不出哪里错。改成一行一条命令的批处理文件，路径用系统
        编码写（程序可能放在中文目录里），双击或右键以管理员运行都能用。
        弹不出确认窗口时，用户还可以自己右键那个文件运行。

    放行入站 UDP 同样重要：收不到对方的发现广播，对端就不知道你在哪。

    ★ 2.54.31：
      · ShellExecuteW 的返回值以前被丢掉 —— 用户取消 UAC / 没管理员权限 /
        系统没弹出确认窗口时也照样报成功，界面就是「点了没反应/无法一键修复」。
        现在严格模式（面板 /api/firewall）会把启动失败如实抛 FirewallError。
      · 用 cmd.exe /d /c 显式运行批处理，不依赖 .bat 文件关联。
      · 批处理执行完写本地持久目录 firewall.result（OK / FAIL:rules），
        诊断页轮询它，成功后自动刷新，不再让用户自己猜有没有生效。
    """
    exe = _real_exe()
    result_path = firewall_result_path()
    try:
        os.makedirs(os.path.dirname(result_path), exist_ok=True)
        if os.path.exists(result_path):
            os.remove(result_path)
    except OSError:
        pass

    # 不带 chcp：批处理文件用系统编码写，控制台保持系统编码，中文路径才不会变乱码
    lines = ["@echo off", "setlocal", "title Audio Mixing Firewall"]
    lines.append('set "RESULT=%s"' % result_path)
    lines.append('del "%RESULT%" >nul 2>&1')

    # ★ 2026-12-24：旧写法对每条匹配规则单独跑一次 Get-NetFirewallApplicationFilter，
    #   机器上规则/过滤器多时要 30 秒以上，窗口看起来像卡死；改为一次性取 ApplicationFilter
    #   建 Hashtable 再匹配，实测 4 条旧规则机器上约 2 秒完成。
    #   同时把步骤写入 RESULT（RUNNING:...），控制台打印 [1/5]..[5/5]，成功保留 8 秒结果再关闭。
    lines.append('echo RUNNING:clean>"%RESULT%"')
    lines.append("echo [1/5] Cleaning old firewall rules / 正在清理旧版本规则...")
    exe_ps = exe.replace("'", "''")
    lines.append(
        'powershell -NoProfile -ExecutionPolicy Bypass -Command '
        '"$cur = \'%s\'; $app = @{}; '
        'Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue | '
        'ForEach-Object { $app[$_.InstanceID] = [string]$_.Program }; '
        'Get-NetFirewallRule -ErrorAction SilentlyContinue | '
        'Where-Object { $_.DisplayName -like \'Audio Mixing*\' -or $_.DisplayName -like \'WaveLink*\' '
        '-or $_.DisplayName -like \'audiomixing*\' } | ForEach-Object { '
        '$p = [string]$app[$_.InstanceID]; if (-not $p) { $p = \'\' }; '
        '$b = [IO.Path]::GetFileName($p).ToLower(); '
        '$ours = ($p -ieq $cur) -or ($b -like \'audiomixing*\') -or ($b -like \'audio mixing*\') '
        '-or ($p -eq \'\' -and $_.DisplayName -like \'Audio Mixing*\'); '
        '$legacy = ($b -like \'wavelink*\') -and (-not [IO.File]::Exists($p)); '
        'if ($ours -or $legacy) { Remove-NetFirewallRule -Name $_.InstanceID -ErrorAction SilentlyContinue } }"'
        % exe_ps)
    lines.append('echo RUNNING:del>"%RESULT%"')
    lines.append("echo [2/5] Deleting old TCP/UDP rules / 正在删除旧规则...")
    for proto in ("TCP", "UDP"):
        name = "Audio Mixing " + proto
        lines.append('netsh advfirewall firewall delete rule name="%s" >nul 2>&1' % name)
        lines.append('netsh advfirewall firewall delete rule name="%s-out" >nul 2>&1' % name)
    lines.append('echo RUNNING:tcp>"%RESULT%"')
    lines.append("echo [3/5] Adding TCP rules / 正在添加 TCP 规则...")
    lines.append('netsh advfirewall firewall add rule name="Audio Mixing TCP" dir=in action=allow '
                 'program="%s" protocol=TCP enable=yes profile=any' % exe)
    lines.append("if errorlevel 1 goto fw_fail")
    lines.append('netsh advfirewall firewall add rule name="Audio Mixing TCP-out" dir=out action=allow '
                 'program="%s" protocol=TCP enable=yes profile=any' % exe)
    lines.append("if errorlevel 1 goto fw_fail")
    lines.append('echo RUNNING:udp>"%RESULT%"')
    lines.append("echo [4/5] Adding UDP rules / 正在添加 UDP 规则...")
    lines.append('netsh advfirewall firewall add rule name="Audio Mixing UDP" dir=in action=allow '
                 'program="%s" protocol=UDP enable=yes profile=any' % exe)
    lines.append("if errorlevel 1 goto fw_fail")
    lines.append('netsh advfirewall firewall add rule name="Audio Mixing UDP-out" dir=out action=allow '
                 'program="%s" protocol=UDP enable=yes profile=any' % exe)
    lines.append("if errorlevel 1 goto fw_fail")
    lines.append('echo RUNNING:verify>"%RESULT%"')
    lines.append("echo [5/5] Verifying rules / 正在校验规则...")
    lines.append('netsh advfirewall firewall show rule name="Audio Mixing TCP" '
                 '| findstr /C:"Audio Mixing TCP" >nul')
    lines.append("if errorlevel 1 goto fw_fail")
    lines.append('netsh advfirewall firewall show rule name="Audio Mixing UDP" '
                 '| findstr /C:"Audio Mixing UDP" >nul')
    lines.append("if errorlevel 1 goto fw_fail")
    lines.append('echo OK>"%RESULT%"')
    lines.append("echo.")
    lines.append("echo [OK] Done / 已为下面这个程序放行入站与出站 TCP/UDP：")
    lines.append("echo %s" % exe)
    lines.append("echo.")
    lines.append('netsh advfirewall firewall show rule name="Audio Mixing TCP" '
                 '| findstr /C:"Audio Mixing TCP"')
    lines.append("echo.")
    lines.append("echo This window closes in 8 seconds / 本窗口 8 秒后自动关闭（面板也会提示结果）")
    lines.append("timeout /t 8 /nobreak >nul")
    lines.append("exit /b 0")
    lines.append(":fw_fail")
    lines.append('echo FAIL:rules>"%RESULT%"')
    lines.append("echo.")
    lines.append("echo [FAIL] No inbound rules were created / 没有成功创建当前程序的入站规则；"
                 "请确认管理员确认窗口点了「是」，仍失败请用管理员身份重新运行本脚本。")
    lines.append("pause")
    lines.append("exit /b 1")

    try:
        os.makedirs(_runtime_state_dir(), exist_ok=True)
    except OSError:
        pass
    path = os.path.join(_runtime_state_dir(), "firewall.bat")
    text = "\r\n".join(lines) + "\r\n"
    try:
        with open(path, "w", encoding="mbcs", errors="replace") as fh:
            fh.write(text)
    except OSError:
        with open(path, "w", encoding="utf-8", errors="replace") as fh:
            fh.write(text)

    rc = 0
    try:
        fn = ctypes.windll.shell32.ShellExecuteW
        try:
            fn.restype = ctypes.c_void_p
        except Exception:
            pass
        raw = fn(None, "runas", "cmd.exe", '/d /c ""%s""' % path, None, 1)
        rc = int(raw or 0)
    except Exception as exc:
        rc = -1
        if strict:
            raise FirewallError("系统无法启动管理员窗口（%s）。请右键以管理员身份运行：%s"
                                % (exc, path), path) from exc
    if rc <= 32:
        if rc in (5, 1223):
            reason = "管理员确认被取消，或当前账户没有管理员权限"
        else:
            reason = "系统未能启动管理员确认窗口"
        message = "%s（错误码 %s）。请右键以管理员身份运行：%s" % (reason, rc, path)
        if strict:
            raise FirewallError(message, path)
    return path



def open_diagnose(address: str) -> None:
    """打开诊断报告，方便复制发人。"""
    url = address.rstrip("/") + "/api/diagnose"
    path = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"),
                        "Audio Mixing", "诊断报告.txt")
    try:
        with urllib.request.urlopen(url, timeout=20) as resp:
            text = resp.read().decode("utf-8")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    except Exception:
        pass
    try:
        os.startfile(path)          # noqa: S606 - 用户自己点开的菜单
    except Exception:
        _open_panel(address, "diagnose")


def _message_box(text: str, title: str = "Audio Mixing") -> None:
    try:
        ctypes.windll.user32.MessageBoxW(None, str(text), title, 0x40)
    except Exception:
        pass


def export_diagnose_bundle(address: str) -> None:
    """托盘「导出诊断包」：下载 zip 到本机并选中它。

    ★ 2026-10-26 用户：「下次直接生成诊断包吧，老是复制好麻烦」。
      托盘也能直接出包：不打开网页、不选文字，保存后资源管理器会定位到文件。
    """
    url = address.rstrip("/") + "/api/diagnose/bundle"
    base = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "Audio Mixing")
    path = os.path.join(base, "AudioMixing-诊断包-%s.zip" % time.strftime("%Y%m%d-%H%M%S"))
    try:
        os.makedirs(base, exist_ok=True)
        with urllib.request.urlopen(url, timeout=60) as resp:
            data = resp.read()
        with open(path, "wb") as fh:
            fh.write(data)
    except Exception as exc:
        _message_box("导出诊断包失败：%s\n\n可打开控制台 → 诊断页手动下载。" % exc)
        return
    try:
        subprocess.Popen(["explorer", "/select,", path])
    except Exception:
        pass
    _message_box("诊断包已保存：\n%s\n\n把这个 zip 发回去即可。" % path)


def recover_audio(address: str) -> None:
    """托盘「恢复声音」：重开全部播放端（等同切换一次 Windows 输出）。"""
    url = address.rstrip("/") + "/api/audio/recover"
    try:
        req = urllib.request.Request(url, data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8") or "{}")
    except Exception as exc:
        _message_box("恢复声音失败：%s" % exc)
        return
    if data.get("ok"):
        _message_box("已重开 %s 路播放端%s。"
                     % (data.get("restarted") or 0,
                        "，本机广播监听也重建了" if data.get("loop_stopped") else ""))
    else:
        _message_box("恢复声音失败：%s" % (data.get("error") or "未知"))



class Tray:
    """托盘图标与它的菜单。必须在主线程跑消息循环。"""

    def __init__(self, address: str, on_quit, on_toggle_overlay=None,
                 overlay_enabled=None, on_toggle_overlay_move=None,
                 overlay_move_enabled=None, on_ready=None, log=None) -> None:
        self.address = address.rstrip("/")
        self.on_quit = on_quit
        self.on_toggle_overlay = on_toggle_overlay
        self.overlay_enabled = overlay_enabled
        self.on_toggle_overlay_move = on_toggle_overlay_move
        self.overlay_move_enabled = overlay_move_enabled
        self.on_ready = on_ready
        # ★ 2026-12-28：日志回调（cli 注入 _service_log 写 launcher.log）；自检/单测可不传。
        self._log = log if callable(log) else None
        self._taskbar_created = 0
        self._icon_added = False
        self._retry_timer_on = False
        self._retry_count = 0
        self.user32 = ctypes.windll.user32
        self.shell32 = ctypes.windll.shell32
        self.kernel32 = ctypes.windll.kernel32
        self.hwnd = None
        self._wndproc = None
        self._declare()

    def _declare(self) -> None:
        """声明用到的函数原型。

        不声明的话 ctypes 默认按 32 位整数传参和返回，句柄会被截断、
        大的 lparam 会报 OverflowError。这些声明是必须的，不是保险。
        """
        from ctypes import c_int, c_ssize_t, c_void_p

        u = self.user32
        u.DefWindowProcW.restype = c_ssize_t
        u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                     wintypes.LPARAM]
        u.CreateWindowExW.restype = wintypes.HWND
        u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                      wintypes.DWORD, c_int, c_int, c_int, c_int,
                                      wintypes.HWND, wintypes.HANDLE, wintypes.HANDLE,
                                      c_void_p]
        u.RegisterClassW.argtypes = [c_void_p]
        u.RegisterClassW.restype = wintypes.WORD
        u.CreatePopupMenu.restype = wintypes.HANDLE
        u.AppendMenuW.argtypes = [wintypes.HANDLE, wintypes.UINT, ctypes.c_size_t,
                                  wintypes.LPCWSTR]
        u.TrackPopupMenu.argtypes = [wintypes.HANDLE, wintypes.UINT, c_int, c_int,
                                     wintypes.UINT, wintypes.HWND, c_void_p]
        u.TrackPopupMenu.restype = wintypes.BOOL
        u.GetCursorPos.argtypes = [c_void_p]
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        # ★ 2026-12-27 修复：菜单关闭后补发 WM_NULL，按 Win32 推荐做法解除菜单模态；
        # 同时在 WndProc 里兼容 WM_CONTEXTMENU 并掩码取低 16 位事件号。
        if hasattr(u, "PostMessageW"):
            u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                       wintypes.WPARAM, wintypes.LPARAM]
        u.DestroyMenu.argtypes = [wintypes.HANDLE]
        u.DestroyWindow.argtypes = [wintypes.HWND]
        u.PostQuitMessage.argtypes = [c_int]
        u.GetMessageW.argtypes = [c_void_p, wintypes.HWND, wintypes.UINT, wintypes.UINT]
        u.GetMessageW.restype = c_int
        u.TranslateMessage.argtypes = [c_void_p]
        u.DispatchMessageW.argtypes = [c_void_p]
        u.DispatchMessageW.restype = c_ssize_t
        # LoadIconW 的第二个参数既可能是字符串也可能是整数资源号，
        # 所以只声明返回值，不声明参数，交给 ctypes 自己转换。
        u.LoadIconW.restype = wintypes.HANDLE
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, c_int]
        u.EnumWindows.argtypes = [c_void_p, wintypes.LPARAM]
        # ★ 2026-12-28：托盘重试定时器 + 任务栏重建广播消息
        u.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, c_void_p]
        u.SetTimer.restype = ctypes.c_size_t
        u.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
        u.KillTimer.restype = wintypes.BOOL
        u.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
        u.RegisterWindowMessageW.restype = wintypes.UINT

        s = self.shell32
        s.Shell_NotifyIconW.argtypes = [wintypes.DWORD, c_void_p]
        s.Shell_NotifyIconW.restype = wintypes.BOOL
        s.ExtractIconW.restype = wintypes.HANDLE
        s.ExtractIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT]
        self.kernel32.GetModuleHandleW.restype = wintypes.HANDLE
        self.kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]

    # -- 窗口与图标 --------------------------------------------------------
    def _create_window(self) -> bool:
        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                     wintypes.WPARAM, wintypes.LPARAM)

        # ★ 2026-12-28：explorer 启动晚于本进程、或 explorer 崩溃重启后会广播
        #   "TaskbarCreated"；不处理它，托盘图标被清掉就永远不回来（Win7 现场）。
        try:
            self._taskbar_created = int(
                self.user32.RegisterWindowMessageW("TaskbarCreated") or 0)
        except Exception:
            self._taskbar_created = 0

        def handler(hwnd, msg, wparam, lparam):
            if msg == WM_SHOW_PANEL:
                # ★ 2.59.13：第二次双击 exe → 运行中的实例把自己的原生窗口提到最前面。
                _open_panel(self.address, "")
                return 0
            if self._taskbar_created and msg == self._taskbar_created:
                # 任务栏重建：系统已清掉所有托盘图标，立即重新添加，失败自动重试。
                self._icon_added = False
                self._retry_count = 0
                self._add_icon_or_retry("任务栏重建")
                return 0
            if msg == WM_TIMER and int(wparam) == TRAY_RETRY_TIMER_ID:
                self._add_icon_or_retry("重试")
                return 0
            if msg == WM_TRAY:
                event = int(lparam) & 0xFFFF
                if event == WM_LBUTTONDBLCLK:
                    _open_panel(self.address, "monitor")
                elif event in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._show_menu(hwnd)
                return 0
            if msg == WM_COMMAND:
                cmd = wparam & 0xFFFF
                if cmd == ID_OPEN_MONITOR:
                    _open_panel(self.address, "monitor")
                elif cmd == ID_OPEN_PANEL:
                    _open_panel(self.address, "")
                elif cmd == ID_DIAGNOSE:
                    open_diagnose(self.address)
                elif cmd == ID_BUNDLE:
                    threading.Thread(target=export_diagnose_bundle,
                                     args=(self.address,), daemon=True).start()
                elif cmd == ID_RECOVER:
                    threading.Thread(target=recover_audio,
                                     args=(self.address,), daemon=True).start()
                elif cmd == ID_FIREWALL:
                    add_firewall_rules()
                elif cmd == ID_OVERLAY:
                    cb = self.on_toggle_overlay
                    if callable(cb):
                        try:
                            cb()
                        except Exception:
                            pass
                elif cmd == ID_OVERLAY_MOVE:
                    cb = self.on_toggle_overlay_move
                    if callable(cb):
                        try:
                            cb()
                        except Exception:
                            pass
                elif cmd == ID_QUIT:
                    self._remove_icon()
                    try:
                        self.on_quit()
                    except Exception:
                        pass
                    self.user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                self.user32.PostQuitMessage(0)
                return 0
            return self.user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc = WNDPROC(handler)
        hinstance = self.kernel32.GetModuleHandleW(None)
        cls = WNDCLASSW()
        cls.lpfnWndProc = ctypes.cast(self._wndproc, ctypes.c_void_p)
        cls.hInstance = hinstance
        cls.lpszClassName = "AudioMixingTrayWnd"
        if not self.user32.RegisterClassW(ctypes.byref(cls)):
            err = self.kernel32.GetLastError()
            if err != 1410:                      # 1410 = 类已注册
                return False
        self.hwnd = self.user32.CreateWindowExW(0, "AudioMixingTrayWnd", "Audio Mixing", 0,
                                                0, 0, 0, 0, None, None, hinstance, None)
        return bool(self.hwnd)

    def _icon(self):
        # 优先用 exe 自带的图标，这样托盘和程序图标一致（系统默认图标认不出谁是谁）
        try:
            path = _real_exe()
            if path and path.lower().endswith(".exe"):
                hicon = self.shell32.ExtractIconW(None, path, 0)
                if hicon and hicon != 1:
                    return hicon
        except Exception:
            pass
        return self.user32.LoadIconW(None, 32512)     # IDI_APPLICATION

    def _note(self, message: str) -> None:
        """写进程日志（cli 注入 _service_log；没注入时静默）。"""
        if self._log is None:
            return
        try:
            self._log(message)
        except Exception:
            pass

    def _schedule_retry(self) -> None:
        if self._retry_timer_on or not self.hwnd:
            return
        try:
            timer_id = int(self.user32.SetTimer(
                self.hwnd, TRAY_RETRY_TIMER_ID, TRAY_RETRY_INTERVAL_MS, None))
        except Exception:
            timer_id = 0
        self._retry_timer_on = bool(timer_id)

    def _stop_retry(self) -> None:
        if not self._retry_timer_on or not self.hwnd:
            return
        try:
            self.user32.KillTimer(self.hwnd, TRAY_RETRY_TIMER_ID)
        except Exception:
            pass
        self._retry_timer_on = False

    def _add_icon_or_retry(self, reason: str = "") -> bool:
        """加图标；失败就挂上 2 秒定时器重试，绝不直接放弃托盘。"""
        if self._add_icon():
            had_retry = self._retry_count > 0 or self._retry_timer_on
            self._icon_added = True
            self._stop_retry()
            if had_retry:
                self._note("托盘图标添加成功（重试 %d 次后恢复）" % max(1, self._retry_count))
            self._retry_count = 0
            return True
        self._icon_added = False
        self._retry_count += 1
        if self._retry_count == 1 or self._retry_count % TRAY_RETRY_LOG_EVERY == 0:
            self._note("托盘图标添加失败（%s，第 %d 次），%d 毫秒后重试"
                       % (reason or "启动", self._retry_count, TRAY_RETRY_INTERVAL_MS))
        self._schedule_retry()
        return False

    def _add_icon(self) -> bool:
        data = NOTIFYICONDATA()
        data.cbSize = ctypes.sizeof(NOTIFYICONDATA)
        data.hWnd = self.hwnd
        data.uID = 1
        data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        data.uCallbackMessage = WM_TRAY
        data.hIcon = self._icon()
        data.szTip = "Audio Mixing 正在运行，双击打开监控"
        try:
            if self.shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(data)):
                return True
        except Exception:
            return False
        # 图标已存在时 NIM_ADD 会返回 FALSE（例如重复收到 TaskbarCreated），改用它刷新。
        try:
            return bool(self.shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(data)))
        except Exception:
            return False

    def _remove_icon(self) -> None:
        self._stop_retry()
        self._icon_added = False
        try:
            data = NOTIFYICONDATA()
            data.cbSize = ctypes.sizeof(NOTIFYICONDATA)
            data.hWnd = self.hwnd
            data.uID = 1
            self.shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(data))
        except Exception:
            pass

    def _show_menu(self, hwnd) -> None:
        menu = self.user32.CreatePopupMenu()
        self.user32.AppendMenuW(menu, MF_STRING, ID_OPEN_MONITOR, "打开监控")
        self.user32.AppendMenuW(menu, MF_STRING, ID_OPEN_PANEL, "打开控制台")
        self.user32.AppendMenuW(menu, MF_STRING, ID_DIAGNOSE, "查看诊断报告")
        self.user32.AppendMenuW(menu, MF_STRING, ID_BUNDLE, "导出诊断包（zip）")
        self.user32.AppendMenuW(menu, MF_STRING, ID_RECOVER, "恢复声音（重开播放端）")
        if callable(self.on_toggle_overlay):
            try:
                on = bool(self.overlay_enabled()) if callable(self.overlay_enabled) else False
            except Exception:
                on = False
            self.user32.AppendMenuW(
                menu, MF_STRING, ID_OVERLAY,
                "关闭迷你悬浮窗（点击穿透）" if on else "开启迷你悬浮窗（点击穿透）")
        if callable(self.on_toggle_overlay_move):
            try:
                moving = bool(self.overlay_move_enabled()) if callable(self.overlay_move_enabled) else False
            except Exception:
                moving = False
            self.user32.AppendMenuW(
                menu, MF_STRING, ID_OVERLAY_MOVE,
                "恢复点击穿透（位置已调整）" if moving else "调整浮窗位置（关闭鼠标穿透）")
        self.user32.AppendMenuW(menu, MF_STRING, ID_FIREWALL, "放行防火墙并清理旧规则（需管理员）")
        self.user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        self.user32.AppendMenuW(menu, MF_STRING, ID_QUIT, "停止服务并退出")
        point = wintypes.POINT()
        self.user32.GetCursorPos(ctypes.byref(point))
        # 菜单关闭前要有人 SetForegroundWindow，否则点别处菜单不消失
        self.user32.SetForegroundWindow(hwnd)
        self.user32.TrackPopupMenu(menu, TPM_RIGHTBUTTON, point.x, point.y, 0, hwnd, None)
        try:
            if hasattr(self.user32, "PostMessageW"):
                self.user32.PostMessageW(hwnd, WM_NULL, 0, 0)
        except Exception:
            pass
        self.user32.DestroyMenu(menu)

    # -- 对外 -------------------------------------------------------------
    def run(self) -> bool:
        if sys.platform != "win32":
            return False
        if not self._create_window():
            return False
        # ★ 2026-12-28：首次加图标失败不再直接返回 False（那会退化成“无界面常驻”，
        #   托盘从此消失）。改为进入消息循环、定时重试，并处理 TaskbarCreated。
        self._retry_count = 0
        self._add_icon_or_retry("启动")
        if callable(self.on_ready):
            try:
                self.on_ready()
            except Exception:
                pass
        msg = wintypes.MSG()
        while self.user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            self.user32.TranslateMessage(ctypes.byref(msg))
            self.user32.DispatchMessageW(ctypes.byref(msg))
        self._remove_icon()
        return True
