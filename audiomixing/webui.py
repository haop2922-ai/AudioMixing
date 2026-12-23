"""The control panel: a dependency-free HTTP server plus a single-page UI.

Runs inside the 乐桥AUDIO MIXING node process, so one command gives you both the audio
engine and the thing you click on. The page itself lives in ``audiomixing/ui/index.html``
(plain HTML/CSS/JS — no build step, no node_modules, no CDN, so it works on an
isolated LAN); this module only serves it and exposes the JSON API it talks to.

    http://<this-machine>:17800
"""

from __future__ import annotations

import html as _html

import base64
import hashlib
import hmac
import secrets
from datetime import datetime
import json
import os
import select
import socket
import struct
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, quote, urlparse

from .net import discovery as disc
from .net import rtpaudio
from . import bluetooth
from . import automation
from . import proto
from . import updater
# 解 PowerShell 输出的编码（中文 Windows 上是 GBK）——见 netcheck.decode_powershell 的说明。
from .netcheck import decode_powershell as _decode_powershell

MAX_BODY = 256 * 1024
_LAST_FORCED_BT = 0.0

# ★ 2026-11-04（第 2 条）：离线设备卡片在面板上保留多久。
# 发现表本身留 90 秒（`PEER_PRUNE_TTL_S`，那是给"已暂停发送"的告警留证据），
# 但**卡片**不需要挂那么久 —— 用户真机看到同一台手机的两张卡里有一张早就该消失。
# 30 秒 = 15 个信标周期，Wi-Fi 抖一下不会闪没；真关机半分钟内卡片就回收。
# 手动添加的设备永远保留（那是用户明确写下的地址）。
PEER_CARD_TTL_S = 30.0


def _self_identity_keys(node: Any) -> set[str]:
    """本机的全部身份键：node_id、device_id、instance_id、历史别名、本机地址。

    ★ 2026-11-06（UI 残留）：判断"这张卡是不是本机"不能只比一种 id ——
    身份归一/换网之后，对端表里可能留着旧别名，只比 node_id 会漏。
    """
    ids = {str(getattr(node, "node_id", "") or ""),
           str(getattr(getattr(node, "config", None), "device_id", "") or ""),
           str(getattr(getattr(node, "config", None), "instance_id", "") or "")}
    ids.update(str(x) for x in (getattr(getattr(node, "config", None), "alias_ids", None) or []))
    try:
        ids.update(str(x) for x in (disc.local_ip_addresses() or []))
    except Exception:
        pass
    ids.discard("")
    return ids


def _peer_is_self(item: dict[str, Any], self_ids: set[str]) -> bool:
    """对端表里的这一条是不是本机自己（本机信标绕回 / 旧别名残留）。

    ★ 2026-11-06（双节点自检抓到）：**不能只按地址判**。同一台电脑上跑两个节点时
    （selftest_twonode、或用户开两个实例），两个 peer 的 host 都是 127.0.0.1 /
    192.168.0.105，按地址判会把对方也当成"本机"过滤掉 —— 自检的
    "控制台列出对端设备" 就是这样变成 peers=[] 的。地址只在**完全没有唯一身份**
    （手动按 IP 添加的设备）时才作为兜底判据。
    """
    if bool(item.get("local")):
        return True
    ids = {str(item.get("node_id") or ""), str(item.get("device_id") or ""),
           str(item.get("instance_id") or "")}
    ids.update(str(x) for x in (item.get("alias_ids") or []))
    ids.discard("")
    if ids & self_ids:
        return True
    if not ids:
        hosts = {str(item.get("host") or "")}
        hosts.update(str(x) for x in (item.get("hosts") or []))
        hosts.discard("")
        return bool(hosts & self_ids)
    return False

# ★ v2.28（用户新 UI 需求）：Windows 开机自启动。
#   只写 HKCU\Software\Microsoft\Windows\CurrentVersion\Run，不需要管理员权限；
#   不碰系统服务、不写 HKLM。用 `serve` 启动：登录后服务在后台就绪，不弹面板。
_AUTOSTART_VALUE = "AudioMixing"
# ★ 2026-11-06（第 5 条）：老版本/w 其它名字写过的值也一起清 —— 取消勾选要"清干净"，
#   不能让一个旧的、指向临时目录的值继续把程序拉起来。
_AUTOSTART_LEGACY_VALUES = ("AudioMixing", "audiomixing", "AudioMixingNode", "AudioMixingLauncher")
# ★ v2.36（用户方案）：第二种方式 —— 在 shell:startup 放一个 .lnk。
#   两种方式**互斥**：同一时刻只允许一种生效，换方式时先把旧方式清干净，
#   否则开机会被同样的 exe 拉起两次（第二次撞单实例锁，看起来像"没起来"）。
_AUTOSTART_REGISTRY = "registry"
_AUTOSTART_STARTUP = "startup"
_AUTOSTART_METHODS = (_AUTOSTART_REGISTRY, _AUTOSTART_STARTUP)
_AUTOSTART_METHOD_LABELS = {_AUTOSTART_REGISTRY: "注册表 Run 键",
                            _AUTOSTART_STARTUP: "启动文件夹快捷方式"}
_STARTUP_LNK_NAME = "AudioMixing.lnk"
_STARTUP_LEGACY_LNK = ("AudioMixing.lnk", "Audio Mixing.lnk", "AudioMixingNode.lnk")


def _in_onefile_temp(path: str) -> bool:
    """这个路径是不是 Nuitka onefile 每次运行生成的临时解包目录。

    onefile 的临时目录退出即删；把它的 `python.exe` 或 `audiomixing_launcher.py`
    写进 `Run` 等于写了一个**下次开机不存在的路径** —— 这就是现场"勾了自启动、
    开机不起"的直接原因。
    """
    low = str(path or "").lower()
    if not low:
        return True
    if "onefile_" in low:
        return True
    if os.environ.get("NUITKA_ONEFILE_PARENT") and ("\\temp\\" in low or "/temp/" in low):
        return True
    return False


def _onefile_parent_exe() -> str:
    """onefile 的"外层进程"对应的 exe 路径（Nuitka 把 PID 放在这个环境变量里）。

    `sys.argv[0]` 在某些启动方式（比如快捷方式/被别的进程拉起）下可能拿不到原始
    exe 路径，这时按 PID 问系统要可执行文件全路径，比猜测临时目录靠谱。
    """
    pid = os.environ.get("NUITKA_ONEFILE_PARENT")
    if not pid or sys.platform != "win32":
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        handle = k32.OpenProcess(0x1000, False, int(pid))  # QUERY_LIMITED_INFORMATION
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(4096)
            size = wintypes.DWORD(len(buf))
            query = k32.QueryFullProcessImageNameW
            query.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                              ctypes.POINTER(wintypes.DWORD)]
            if query(handle, 0, buf, ctypes.byref(size)):
                return str(buf.value or "")
        finally:
            k32.CloseHandle(handle)
    except Exception:
        return ""
    return ""


def _program_exe_path() -> str:
    """打包后"用户双击的那颗 exe"的路径；源码运行时返回空串。

    判据必须和 `_is_frozen()` 一致：Nuitka **不设** `sys.frozen`，只看它就会
    走进开发分支、把 onefile 临时目录写进注册表。候选按可靠度排序：
    `__compiled__.original_argv0` → `sys.argv[0]` → `sys.executable`，
    任何一个落在 onefile 临时目录里的都丢弃。
    """
    if not (globals().get("__compiled__") or getattr(sys, "frozen", False)):
        return ""
    candidates: list[str] = []
    comp = globals().get("__compiled__")
    if comp is not None:
        try:
            original = getattr(comp, "original_argv0", None)
        except Exception:
            original = None
        if original:
            candidates.append(str(original))
    try:
        candidates.append(str(sys.argv[0] or ""))
    except Exception:
        pass
    candidates.append(str(getattr(sys, "executable", "") or ""))
    candidates.append(_onefile_parent_exe())

    for raw in candidates:
        if not raw:
            continue
        try:
            p = Path(raw).resolve()
        except (OSError, ValueError):
            continue
        if p.suffix.lower() != ".exe" or not p.is_file():
            continue
        if _in_onefile_temp(str(p)):
            continue
        return str(p)
    return ""


def _autostart_command() -> str:
    """返回写进 Run 键的命令行；开发态用 pythonw + launcher，打包态用 exe 自身。

    ★ 2026-11-06（第 5 条）：打包态必须写**外层 exe**（带引号，路径含空格也不怕），
    参数 `serve` 让它登录后只起后台服务。源码态才用 pythonw + launcher。
    """
    exe = _program_exe_path()
    if exe:
        return '"%s" serve' % exe
    python = sys.executable or "python"
    pythonw = str(Path(python).with_name("pythonw.exe"))
    if os.path.exists(pythonw):
        python = pythonw
    launcher = Path(__file__).resolve().parent.parent / "audiomixing_launcher.py"
    return '"%s" "%s" serve' % (python, launcher)


def _run_key():
    import winreg
    return winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                          r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                          winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE)


def _startup_dir() -> Path:
    """shell:startup 对应的真实目录。

    测试用 AUDIOMIXING_STARTUP_DIR 指到临时目录，绝不碰用户真实的启动项。
    """
    override = os.environ.get("AUDIOMIXING_STARTUP_DIR")
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def _startup_lnk_path() -> Path:
    return _startup_dir() / _STARTUP_LNK_NAME


def _startup_spec() -> dict[str, str]:
    """快捷方式该写什么：target 必须是用户双击的那颗 exe，绝不允许 onefile 临时目录。"""
    exe = _program_exe_path()
    if not exe or _in_onefile_temp(exe):
        return {}
    return {"target": exe, "arguments": "serve",
            "workdir": str(Path(exe).parent), "icon": exe}


def _powershell(script: str, timeout: float = 25.0) -> tuple[int, str]:
    """跑一段 PowerShell（隐藏窗口），返回 (退出码, 输出)。"""
    import subprocess

    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    creation = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
            capture_output=True, timeout=timeout, creationflags=creation)
    except Exception as exc:
        return 1, "调用 PowerShell 失败：%s" % exc
    out = (proc.stdout or b"").decode("utf-8", "replace").strip()
    err = (proc.stderr or b"").decode("utf-8", "replace").strip()
    return proc.returncode, out or err


def _same_path(a: str, b: str) -> bool:
    try:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
    except (OSError, ValueError):
        return False


def startup_state() -> dict[str, Any]:
    """启动文件夹里到底有没有快捷方式、它指向哪 —— 读真实文件，不读"用户的意愿"。"""
    path = _startup_lnk_path()
    state: dict[str, Any] = {"method": _AUTOSTART_STARTUP,
                             "label": _AUTOSTART_METHOD_LABELS[_AUTOSTART_STARTUP],
                             "path": str(path), "exists": path.is_file(),
                             "target": "", "arguments": "", "ok": False, "problem": ""}
    if not state["exists"]:
        return state
    if sys.platform != "win32":
        state["problem"] = "启动文件夹方式只支持 Windows"
        return state
    quoted = str(path).replace("'", "''")
    script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8\n"
              "$w = New-Object -ComObject WScript.Shell\n"
              "$s = $w.CreateShortcut('%s')\n"
              "@{target=$s.TargetPath; arguments=$s.Arguments; workdir=$s.WorkingDirectory}"
              " | ConvertTo-Json -Compress\n" % quoted)
    rc, out = _powershell(script)
    if rc != 0 or not out:
        state["problem"] = "读取启动文件夹快捷方式失败：%s" % (out or "PowerShell 没有输出")
        return state
    try:
        data = json.loads(out.splitlines()[-1])
    except ValueError:
        state["problem"] = "读取启动文件夹快捷方式失败：输出看不懂（%s）" % out[:120]
        return state
    state["target"] = str(data.get("target") or "")
    state["arguments"] = str(data.get("arguments") or "")
    exe = _program_exe_path()
    if not state["target"]:
        state["problem"] = "快捷方式没有目标（可能已损坏），重新保存一次即可"
    elif exe and not _same_path(state["target"], exe):
        state["problem"] = ("快捷方式指向 %s，不是当前程序 %s（重新保存一次即可修正）"
                            % (state["target"], exe))
    elif "serve" not in state["arguments"].lower():
        state["problem"] = "快捷方式没有带 serve 参数，开机会弹面板而不是后台就绪"
    else:
        state["ok"] = True
    return state


def _write_startup_lnk(spec: dict[str, str]) -> tuple[bool, str]:
    path = _startup_lnk_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, "建不了启动文件夹 %s：%s" % (path.parent, exc)
    payload = dict(spec)
    payload["lnk"] = str(path)
    tmp = Path(os.environ.get("TEMP") or str(Path.home())) / ("audiomixing-lnk-%d.json" % os.getpid())
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        return False, "写临时文件失败：%s" % exc
    script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8\n"
              "$ErrorActionPreference='Stop'\n"
              "try {\n"
              "  $spec = Get-Content -LiteralPath '%s' -Raw -Encoding UTF8 | ConvertFrom-Json\n"
              "  $w = New-Object -ComObject WScript.Shell\n"
              "  $s = $w.CreateShortcut($spec.lnk)\n"
              "  $s.TargetPath = $spec.target\n"
              "  $s.Arguments = $spec.arguments\n"
              "  $s.WorkingDirectory = $spec.workdir\n"
              "  $s.IconLocation = $spec.icon + ',0'\n"
              "  $s.Save()\n"
              "  'OK'\n"
              "} catch { 'ERR ' + $_.Exception.Message; exit 1 }\n"
              % str(tmp).replace("'", "''"))
    rc, out = _powershell(script)
    try:
        tmp.unlink()
    except OSError:
        pass
    if rc != 0 or not out.startswith("OK"):
        return False, ("创建启动文件夹快捷方式失败：%s"
                       % (out.replace("ERR ", "") or "PowerShell 没有成功返回"))
    return True, ""


def _delete_startup_lnk() -> tuple[bool, str]:
    errors = []
    for name in _STARTUP_LEGACY_LNK:
        p = _startup_dir() / name
        if not p.is_file():
            continue
        try:
            p.unlink()
        except OSError as exc:
            errors.append("%s（%s）" % (p.name, exc))
    if errors:
        return False, "删不掉启动文件夹里的快捷方式：%s" % "；".join(errors)
    return True, ""


def _registry_state() -> dict[str, Any]:
    state: dict[str, Any] = {"method": _AUTOSTART_REGISTRY,
                             "label": _AUTOSTART_METHOD_LABELS[_AUTOSTART_REGISTRY],
                             "exists": False, "command": "", "expected": "",
                             "ok": False, "problem": ""}
    if sys.platform != "win32":
        state["problem"] = "开机自启动只支持 Windows"
        return state
    try:
        import winreg
        state["expected"] = _autostart_command()
        with _run_key() as key:
            for name in _AUTOSTART_LEGACY_VALUES:
                try:
                    value, _kind = winreg.QueryValueEx(key, name)
                except FileNotFoundError:
                    continue
                state["exists"] = True
                state["command"] = str(value)
                break
    except Exception as exc:
        state["problem"] = "读取开机自启动失败：%s" % exc
        return state
    if not state["exists"]:
        return state
    state["ok"] = state["command"] == state["expected"]
    if not state["ok"]:
        state["problem"] = ("注册表里的启动命令和当前程序对不上：已写 %r，应为 %r"
                            "（重新保存一次即可修正）"
                            % (state["command"], state["expected"]))
    return state


def _delete_registry_values() -> tuple[bool, str]:
    if sys.platform != "win32":
        return False, "开机自启动只支持 Windows"
    try:
        import winreg
        with _run_key() as key:
            for name in _AUTOSTART_LEGACY_VALUES:
                try:
                    winreg.DeleteValue(key, name)
                except FileNotFoundError:
                    pass
        return True, ""
    except Exception as exc:
        return False, "删注册表启动项失败：%s" % exc


# ---------- ★ v2.38（用户）：多版本残留归一 ----------
#   用户真机反馈"还会存在上几个版本的开机自启动残留"。这里把识别与清理做成一条规矩：
#   只认「值是本程序 exe」或「lnk target 是本程序 exe」的项（路径去引号、展开环境变量、
#   绝对化、大小写无关后比较），其它软件一律不碰；同一时刻只保留一条、且必须指向
#   当前正在运行的这颗 exe；指向旧版本或已不存在文件的，删掉并写进 launcher.log。
_OUR_EXE_PREFIXES = ("audiomixing", "audio mixing")
_HKCU = "HKEY_CURRENT_USER"
_HKLM = "HKEY_LOCAL_MACHINE"
_RUN_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUNONCE_PATH = r"Software\Microsoft\Windows\CurrentVersion\RunOnce"
_STARTUP_APPROVED_RUN = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
_STARTUP_APPROVED_FOLDER = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\StartupFolder"


def _normalize_exe_path(value: str) -> str:
    """从一条启动命令里取出 exe 路径：去引号、取第一段、展开 %VAR%、绝对化、大小写无关。"""
    text = str(value or "").strip()
    if text.startswith('"'):
        end = text.find('"', 1)
        text = text[1:end] if end > 0 else text[1:]
    text = os.path.expandvars(text)
    # 没加引号的路径也可能带空格（「乐桥AUDIO MIXING v2.35.exe - 快捷方式」）：
    # 先按第一个 ".exe" 截断，剩下的才是参数；没有 .exe 才退回"第一段"的老办法。
    cut = text.lower().find(".exe")
    if cut >= 0:
        text = text[:cut + 4]
    else:
        parts = text.split()
        text = parts[0] if parts else ""
    try:
        text = os.path.abspath(text)
    except (OSError, ValueError):
        pass
    return os.path.normcase(text)


def _looks_like_our_exe(path: str) -> bool:
    """只认文件名以 AudioMixing / Audio Mixing 开头的 .exe —— 剩下的软件不碰。"""
    name = os.path.basename(str(path or "")).strip().lower()
    return name.endswith(".exe") and name.startswith(_OUR_EXE_PREFIXES)


def plan_autostart_cleanup(run_values: dict[str, str], runonce_values: dict[str, str],
                           hklm_values: dict[str, str], lnk_targets: dict[str, str],
                           current_exe: str, method: str = _AUTOSTART_REGISTRY) -> dict[str, Any]:
    """算出该删哪些残留、该保留哪一条。纯函数，不碰注册表和磁盘，方便单测。"""
    cur = _normalize_exe_path(current_exe)
    keep_run = None
    keep_lnk = None
    rows: list[dict[str, Any]] = []
    delete_run: list[str] = []
    delete_runonce: list[str] = []
    delete_hklm: list[str] = []
    delete_lnk: list[str] = []

    ours_run = []
    for name, value in sorted(run_values.items()):
        exe = _normalize_exe_path(value)
        if _looks_like_our_exe(exe):
            ours_run.append((name, value, exe))

    if method == _AUTOSTART_REGISTRY:
        for name, value, exe in ours_run:
            if exe == cur and name.lower() == _AUTOSTART_VALUE.lower():
                keep_run = (name, value)
                break
        if keep_run is None:
            for name, value, exe in ours_run:
                if exe == cur:
                    keep_run = (name, value)
                    break

    for name, value, exe in ours_run:
        if keep_run and name == keep_run[0]:
            rows.append({"kind": "HKCU Run", "name": name, "value": value, "exe": exe,
                         "action": "keep", "reason": "指向当前程序，保留这一条"})
            continue
        if exe != cur:
            reason = ("指向旧版本或别的位置（%s）" % exe) if os.path.isfile(exe) \
                else ("指向不存在的文件（%s）" % exe)
        else:
            reason = "同一程序的重复登记，只保留一条"
        delete_run.append(name)
        rows.append({"kind": "HKCU Run", "name": name, "value": value, "exe": exe,
                     "action": "delete", "reason": reason})

    for name, value in sorted(runonce_values.items()):
        exe = _normalize_exe_path(value)
        if _looks_like_our_exe(exe):
            delete_runonce.append(name)
            rows.append({"kind": "HKCU RunOnce", "name": name, "value": value, "exe": exe,
                         "action": "delete", "reason": "RunOnce 不应持有本程序的自启动"})

    for name, value in sorted(hklm_values.items()):
        exe = _normalize_exe_path(value)
        if _looks_like_our_exe(exe):
            delete_hklm.append(name)
            rows.append({"kind": "HKLM Run", "name": name, "value": value, "exe": exe,
                         "action": "delete", "reason": "本程序只登记 HKCU 一条"})

    ours_lnk = []
    for path, target in sorted(lnk_targets.items()):
        exe = _normalize_exe_path(target)
        if _looks_like_our_exe(exe):
            ours_lnk.append((path, target, exe))
    if method == _AUTOSTART_STARTUP:
        for path, target, exe in ours_lnk:
            if exe == cur and Path(path).name.lower() == _STARTUP_LNK_NAME.lower():
                keep_lnk = (path, target)
                break
        if keep_lnk is None:
            for path, target, exe in ours_lnk:
                if exe == cur:
                    keep_lnk = (path, target)
                    break

    for path, target, exe in ours_lnk:
        if keep_lnk and path == keep_lnk[0]:
            rows.append({"kind": "Startup .lnk", "name": Path(path).name, "value": target,
                         "exe": exe, "action": "keep", "reason": "指向当前程序，保留这一条"})
            continue
        if exe != cur:
            reason = ("指向旧版本或别的位置（%s）" % exe) if os.path.isfile(exe) \
                else ("指向不存在的文件（%s）" % exe)
        else:
            reason = "同一程序的重复快捷方式，只保留一条"
        delete_lnk.append(path)
        rows.append({"kind": "Startup .lnk", "name": Path(path).name, "value": target,
                     "exe": exe, "action": "delete", "reason": reason})

    return {"keep_run": keep_run, "keep_lnk": keep_lnk, "delete_run": delete_run,
            "delete_runonce": delete_runonce, "delete_hklm": delete_hklm,
            "delete_lnk": delete_lnk, "rows": rows}


def _autostart_log(message: str) -> None:
    """自启动相关的动作写进 launcher.log —— 删了哪条、为什么删，事后都能查。"""
    try:
        home = os.environ.get("AUDIOMIXING_HOME")
        base = Path(home) if home else (Path(os.environ.get("APPDATA") or str(Path.home())) / "AudioMixing")
        with open(base / "launcher.log", "a", encoding="utf-8") as fh:
            fh.write("%s  [autostart] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), message))
    except OSError:
        pass


def _read_registry_values(hive: str, path: str) -> dict[str, str]:
    if sys.platform != "win32":
        return {}
    try:
        import winreg

        root = winreg.HKEY_CURRENT_USER if hive == _HKCU else winreg.HKEY_LOCAL_MACHINE
        out: dict[str, str] = {}
        with winreg.OpenKey(root, path, 0, winreg.KEY_READ) as key:
            index = 0
            while True:
                try:
                    name, value, _kind = winreg.EnumValue(key, index)
                except OSError:
                    break
                out[str(name)] = str(value)
                index += 1
        return out
    except Exception:
        return {}


def _read_lnk_targets() -> dict[str, str]:
    """启动文件夹里每个 .lnk 实际指向哪（看 target，不看文件名）。"""
    directory = _startup_dir()
    if not directory.is_dir():
        return {}
    # ★ 2.54.29：启动文件夹里没有 .lnk 时不必起 PowerShell（新用户默认就是空的）。
    try:
        if not any(p.is_file() and p.suffix.lower() == ".lnk" for p in directory.iterdir()):
            return {}
    except OSError:
        return {}
    quoted = str(directory).replace("'", "''")
    script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8\n"
              "$w = New-Object -ComObject WScript.Shell\n"
              "$r = @(Get-ChildItem -LiteralPath '%s' -Filter *.lnk -File | ForEach-Object {"
              " $s = $w.CreateShortcut($_.FullName);"
              " [pscustomobject]@{path=$_.FullName; target=$s.TargetPath} })\n"
              "@($r) | ConvertTo-Json -Compress\n" % quoted)
    rc, out = _powershell(script, timeout=6.0)
    if rc != 0 or not out:
        return {}
    try:
        data = json.loads(out)
    except ValueError:
        return {}
    if isinstance(data, dict):
        data = [data]
    return {str(item.get("path")): str(item.get("target") or "")
            for item in data if isinstance(item, dict) and item.get("path")}


def _delete_startup_approved(names: set[str]) -> None:
    """同名项在任务管理器里被禁用过的记录一并清掉，否则残留状态会跟着名字走。"""
    if not names or sys.platform != "win32":
        return
    try:
        import winreg

        for path in (_STARTUP_APPROVED_RUN, _STARTUP_APPROVED_FOLDER):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0,
                                    winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) as key:
                    for name in names:
                        try:
                            winreg.DeleteValue(key, name)
                        except OSError:
                            pass
            except OSError:
                pass
    except Exception:
        pass


def normalize_autostart(method: str = _AUTOSTART_REGISTRY) -> dict[str, Any]:
    """把本程序在各启动位置的登记收拢成「一条、指向当前 exe」。

    程序启动（含 serve）时调用一次；切换方式前也调用一次。返回值里带清单，便于测试。
    """
    method = str(method or _AUTOSTART_REGISTRY).strip().lower()
    if method not in _AUTOSTART_METHODS:
        method = _AUTOSTART_REGISTRY
    if sys.platform != "win32":
        return {"ok": False, "problem": "只支持 Windows", "removed": [], "plan": None}
    current = _program_exe_path()
    if not current:
        return {"ok": False, "problem": "无法确定当前程序路径，跳过归一", "removed": [], "plan": None}

    run_values = _read_registry_values(_HKCU, _RUN_PATH)
    runonce_values = _read_registry_values(_HKCU, _RUNONCE_PATH)
    hklm_values = _read_registry_values(_HKLM, _RUN_PATH)
    lnk_targets = _read_lnk_targets()
    plan = plan_autostart_cleanup(run_values, runonce_values, hklm_values,
                                  lnk_targets, current, method)
    _autostart_log("归一扫描（方式=%s）：注册表保留=%s，快捷方式保留=%s，待删 %d 条"
                   % (method, plan["keep_run"], plan["keep_lnk"],
                      len(plan["delete_run"]) + len(plan["delete_runonce"])
                      + len(plan["delete_hklm"]) + len(plan["delete_lnk"])))
    for row in plan["rows"]:
        if row["action"] == "delete":
            _autostart_log("删除残留 [%s] %s = %s（%s）"
                           % (row["kind"], row["name"], row["value"], row["reason"]))

    removed: list[str] = []
    if plan["delete_run"] or plan["delete_runonce"] or plan["delete_hklm"]:
        try:
            import winreg

            pairs = [(_HKCU, _RUN_PATH, plan["delete_run"]),
                     (_HKCU, _RUNONCE_PATH, plan["delete_runonce"]),
                     (_HKLM, _RUN_PATH, plan["delete_hklm"])]
            for hive, path, names in pairs:
                if not names:
                    continue
                root = winreg.HKEY_CURRENT_USER if hive == _HKCU else winreg.HKEY_LOCAL_MACHINE
                try:
                    with winreg.OpenKey(root, path, 0,
                                        winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) as key:
                        for name in names:
                            try:
                                winreg.DeleteValue(key, name)
                                removed.append("%s\\%s" % (path, name))
                            except OSError as exc:
                                _autostart_log("删除 %s\\%s 失败：%s" % (path, name, exc))
                except OSError as exc:
                    _autostart_log("打开 %s 失败（HKLM 需要管理员）：%s" % (path, exc))
        except Exception as exc:
            _autostart_log("清理注册表启动项失败：%s" % exc)

    _delete_startup_approved(set(plan["delete_run"]))

    for path in plan["delete_lnk"]:
        try:
            Path(path).unlink()
            removed.append(path)
        except OSError as exc:
            _autostart_log("删除快捷方式 %s 失败：%s" % (path, exc))

    return {"ok": True, "problem": "", "removed": removed, "plan": plan}


def autostart_state(method: str = _AUTOSTART_REGISTRY) -> dict[str, Any]:
    """面板显示用的"真实状态"：注册表与启动文件夹各读一遍，谁也不靠勾选意愿。"""
    method = str(method or _AUTOSTART_REGISTRY).strip().lower()
    if method not in _AUTOSTART_METHODS:
        method = _AUTOSTART_REGISTRY
    registry = _registry_state()
    startup = startup_state()
    active = registry if method == _AUTOSTART_REGISTRY else startup
    state: dict[str, Any] = {
        "supported": sys.platform == "win32",
        "method": method,
        "method_label": _AUTOSTART_METHOD_LABELS[method],
        "enabled": bool(registry["exists"] or startup["exists"]),
        "command": registry["command"] or (
            ('"%s" %s' % (startup["target"], startup["arguments"])).strip()
            if startup["exists"] else ""),
        "expected": registry["expected"],
        "ok": bool(active["ok"]),
        "problem": "",
        "registry": registry,
        "startup": startup,
        "methods": [{"value": k, "label": _AUTOSTART_METHOD_LABELS[k]}
                    for k in _AUTOSTART_METHODS],
    }
    if not state["supported"]:
        state["problem"] = "开机自启动只支持 Windows"
    elif not state["enabled"]:
        state["problem"] = ""
    elif registry["exists"] and startup["exists"]:
        state["problem"] = ("两种方式同时存在（注册表 + 启动文件夹），开机会被拉起两次；"
                            "在设置里保存一次自启动即可只保留当前方式")
    elif not active["ok"]:
        state["problem"] = active["problem"] or "启动项指向的不是当前程序"
    return state


def set_windows_autostart(enabled: bool, method: str = _AUTOSTART_REGISTRY) -> tuple[bool, str]:
    """写/删开机自启动项。返回 (ok, 错误文本)。非 Windows 明确返回不可用。

    ★ v2.36：method 决定用哪种方式；两种方式互斥 —— 开启前先把另一种清干净，
    再写当前这种（用户要求"换方式先清旧的，别开机起两次"）。
    """
    if sys.platform != "win32":
        return False, "开机自启动只支持 Windows"
    method = str(method or _AUTOSTART_REGISTRY).strip().lower()
    if method not in _AUTOSTART_METHODS:
        return False, "未知的开机自启动方式：%s" % method
    try:
        if not enabled:
            ok, err = _delete_registry_values()
            if not ok:
                return False, err
            return _delete_startup_lnk()
        if method == _AUTOSTART_STARTUP:
            spec = _startup_spec()
            if not spec:
                return False, ("无法确定程序路径（或它指向 onefile 临时目录），"
                               "启动文件夹快捷方式没有写入")
            ok, err = _delete_registry_values()
            if not ok:
                return False, "清理旧的注册表启动项失败：%s" % err
            ok, err = _write_startup_lnk(spec)
            if not ok:
                return False, err
            check = startup_state()
            if not check["ok"]:
                _delete_startup_lnk()
                return False, "写入后校验不一致：%s" % (check["problem"] or "快捷方式指向不对")
            return True, ""

        import winreg
        command = _autostart_command()
        if not command:
            return False, "无法确定程序路径，开机自启动没有写入"
        if _in_onefile_temp(command):
            return False, ("启动命令指向临时解包目录（%s），重启后就不存在；"
                           "请用发布包里的 exe 重新勾选" % command)
        ok, err = _delete_startup_lnk()
        if not ok:
            return False, "清理旧的启动文件夹快捷方式失败：%s" % err
        with _run_key() as key:
            winreg.SetValueEx(key, _AUTOSTART_VALUE, 0, winreg.REG_SZ, command)
            # 历史上别的名字写过的值一并删掉，避免同一台机器登录时被拉起两次
            # （老版本的名字指向旧 exe，更容易看起来"自启动坏了"）。
            # ★ 2026-11-06（Q4）：注册表值名**不区分大小写**，这里按小写比较。
            for name in _AUTOSTART_LEGACY_VALUES:
                if name.lower() != _AUTOSTART_VALUE.lower():
                    try:
                        winreg.DeleteValue(key, name)
                    except FileNotFoundError:
                        pass
            # 写完立刻读回来校验：被安全软件拦、路径写错，都能在这一步暴露，
            # 不再"看着成功、开机不起"。
            try:
                written, _kind = winreg.QueryValueEx(key, _AUTOSTART_VALUE)
            except OSError as exc:
                return False, "写入后读不回来：%s" % exc
            if str(written) != command:
                return False, ("写入后校验不一致：注册表是 %r，应为 %r"
                               % (written, command))
        return True, ""
    except Exception as exc:
        return False, "写入开机自启动失败：%s" % exc

# Host 允许名单（每 30 秒刷新一次局域网 IP）：挡住 DNS rebinding ——
# 恶意域名解析到 127.0.0.1 时，浏览器仍会带 Host: evil.com；只看 Origin 是拦不住的。
_HOST_IPS: set[str] = set()
_HOST_AT = 0.0
_HOST_LOCK = threading.Lock()

# ★ 2.46.23：本机网卡地址（每 30 秒刷新一次）。局域网里的其它设备发来的写操作
#   必须带访问令牌；本机浏览器（127.0.0.1 或用本机 IP 打开）不需要。
_LOCAL_IPS: set[str] = set()
_LOCAL_IPS_AT = 0.0
_LOCAL_IPS_LOCK = threading.Lock()


def _is_local_client(ip: str) -> bool:
    """这个请求是不是这台电脑自己发的（回环地址或本机网卡 IP）。

    ★ 2.46.27（用户反馈）：原来只认 `socket.gethostbyname_ex(hostname)` 返回的地址。
    这台机器同时有有线 192.168.0.102 和无线 192.168.0.103，而 hostname 解析
    只回了 .102 —— 用户用 .103 打开面板时，服务端把他当成局域网设备，
    `/api/config` 不回令牌，设置页里就是空白。

    现在改成和 `_host_allowed()` 同源：直接列本机所有网卡地址
    （`disc.lan_report().interfaces`），再补 hostname 解析结果。
    只要是本机网卡上的地址，用哪个 IP 打开都能看到令牌。
    """
    host = str(ip or "").strip().lower()
    if host in ("127.0.0.1", "::1", "localhost"):
        return True
    global _LOCAL_IPS_AT
    now = time.monotonic()
    with _LOCAL_IPS_LOCK:
        if now - _LOCAL_IPS_AT > 30.0 or not _LOCAL_IPS:
            ips: set[str] = set()
            try:
                ips.update(str(i.get("address") or "").strip().lower()
                           for i in (disc.lan_report().get("interfaces") or [])
                           if str(i.get("address") or "").strip())
            except Exception:
                pass
            try:
                ips.update(str(a).strip().lower()
                           for a in socket.gethostbyname_ex(socket.gethostname())[2])
            except OSError:
                pass
            ips.add("127.0.0.1")
            _LOCAL_IPS.clear()
            _LOCAL_IPS.update(ips)
            _LOCAL_IPS_AT = now
        return host in _LOCAL_IPS


def _host_allowed(raw: str) -> bool:
    if not raw:
        return True
    try:
        host = (urlparse("//" + raw).hostname or "").strip().lower()
    except ValueError:
        return False
    if not host:
        return True
    if host in ("127.0.0.1", "localhost", "::1"):
        return True
    local_name = (socket.gethostname() or "").strip().lower()
    if local_name and (host == local_name or host.split(".")[0] == local_name):
        return True
    global _HOST_AT
    now = time.monotonic()
    with _HOST_LOCK:
        if now - _HOST_AT > 30.0:
            try:
                ips = {str(i.get("address") or "").strip().lower()
                       for i in (disc.lan_report().get("interfaces") or [])
                       if str(i.get("kind") or "") == "private"}
            except Exception:
                ips = set()
            _HOST_IPS.clear()
            _HOST_IPS.update(ips)
            _HOST_AT = now
        return host in _HOST_IPS


def _packaging_style() -> str:
    """这次跑的是源码、单文件还是免解包文件夹。

    ★ 2026-10-26：用户看到任务管理器里有两个 乐桥AUDIO MIXING，怀疑是重复启动。
      单文件（Nuitka onefile）本来就是两个进程：引导器负责解包并等待，真正的
      程序在它拉起来的子进程里。报告里必须先说清楚形态，用户才知道该不该紧张。
    """
    if not (globals().get("__compiled__") or getattr(sys, "frozen", False)):
        return "源码运行"
    exe = str(getattr(sys, "executable", "") or "").lower()
    # Nuitka onefile: %TEMP%\onefile_<pid>_<随机串>\...；PyInstaller onefile: \_MEIxxxx\...
    # 只认这两个特征，不能见到 "temp" 就判单文件（免解包版也可能放在 Temp 下）。
    if "onefile_" in exe or "\\_mei" in exe or "/_mei" in exe:
        return "单文件（Nuitka onefile）"
    return "免解包文件夹（Nuitka onedir）"


def _cpu_vendor() -> str:
    """CPU 厂商（GenuineIntel / AuthenticAMD）。诊断蓝牙适配用。

    ★ 2026-10-26 用户：「部分 inter（Intel）电脑蓝牙没声音」，随后要求「AMD 的也加上」。
      先确认平台，再结合蓝牙适配器型号给处置；AMD 机器的蓝牙同样是板载模块，
      不能因为 CPU 不是 Intel 就把“连接正常但不出声”当成别的问题。
    """
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            return str(winreg.QueryValueEx(key, "VendorIdentifier")[0] or "").strip()
    except Exception:
        return ""


def _parent_process_info() -> tuple[int, str]:
    """父进程 PID 和映像路径（拿不到就空）。只用于诊断，不参与运行逻辑。"""
    if sys.platform != "win32":
        return 0, ""
    try:
        ppid = int(os.getppid())
    except Exception:
        return 0, ""
    if ppid <= 0:
        return 0, ""
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = k32.OpenProcess(0x1000, False, ppid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ppid, ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            k32.QueryFullProcessImageNameW.argtypes = [
                wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
            ok = k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
            return ppid, (buf.value if ok else "")
        finally:
            k32.CloseHandle(handle)
    except Exception:
        return ppid, ""


class ApiError(Exception):
    # 作者：haop2922（HWHHYN）
    def __init__(self, message: str, status: int = 400, data: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status = status
        # 附带的机器可读信息（比如"哪些名字被拒了"）。页面据此能给出"一键移除"，
        # 而不是只把一句话丢给用户。旧调用方不传，等于空字典。
        self.data: dict[str, Any] = dict(data or {})


class RawAudioServer(threading.Thread):
    """Phone audio over one plain TCP connection.

    The HTTP endpoint needs a request *and* a response per 20 ms block, so a slow reply is
    a slow microphone - which is why this sounded worse than Bluetooth or WO Mic, both of
    which simply stream. Here: one connection, a one line header naming the phone, then raw
    PCM16 until the connection drops. Nothing on the send path ever waits for anything.
    """

    def __init__(self, node, port: int) -> None:
        super().__init__(daemon=True, name="audiomixing-rawmic")
        self.node = node
        self.port = port
        self.stop_event = threading.Event()
        self.error = ""
        self.clients = 0
        self.bytes_in = 0

    def run(self) -> None:
        import socket

        try:
            server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind(("0.0.0.0", self.port))
            server.listen(16)
            server.settimeout(0.5)
        except Exception as exc:
            self.error = "%s: %s" % (type(exc).__name__, exc)
            self._note("音频长连接通道无法监听 %d：%s" % (self.port, exc))
            return
        self._note("手机音频长连接通道已监听 %d" % self.port)
        while not self.stop_event.is_set():
            try:
                conn, _addr = server.accept()
            except socket.timeout:
                continue
            except OSError as exc:
                self.error = str(exc)
                break
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()
        try:
            server.close()
        except OSError:
            pass

    def _note(self, message: str) -> None:
        try:
            self.node.note(message)
        except Exception:
            pass

    def _serve(self, conn) -> None:
        import socket

        from .audio.backends import netmic as netmic_backend

        name = "手机"
        registered = False
        stream = None
        try:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            # No read timeout: a phone that is simply not playing anything goes quiet for
            # minutes, and timing it out dropped the connection - after which the app fell
            # back to the slow HTTP route and never came back. TCP keepalive still notices
            # a phone that actually disappeared.
            conn.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            conn.settimeout(None)
            stream = conn.makefile("rb")
            header = stream.readline(200).decode("utf-8", "replace").strip()
            parts = header.split()
            name = parts[1] if len(parts) > 1 else "手机"
            rate = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 48000
            mic = netmic_backend.open_mic(name, rate)
            self.clients += 1
            registered = True
            self.node.wake()
            self._note("手机 %s 用长连接开始发送（%d Hz）" % (name, rate))
            carry = b""
            while not self.stop_event.is_set():
                # Read one 20 ms unit at a time, not a big block: a buffered read of
                # 8 kB holds four blocks back and adds 80 ms of delay for nothing.
                try:
                    chunk = stream.read(1920)
                except socket.timeout:
                    break
                if not chunk:
                    break
                data = carry + chunk
                if len(data) % 2:
                    carry = data[-1:]
                    data = data[:-1]
                else:
                    carry = b""
                if data:
                    mic.push(data)
                    self.bytes_in += len(data)
        except Exception as exc:
            self.error = "%s: %s" % (type(exc).__name__, exc)
            self._note("手机 %s 的长连接出错：%s" % (name, exc))
        finally:
            # ★ 2026-11-29（审计第 3 轮）：open_mic 失败（槽位满/参数坏）时
            #   原来也会走到这里减一，把**别的**在线手机从计数里抹掉。
            if registered:
                self.clients = max(0, self.clients - 1)
            self._note("手机 %s 的长连接已断开" % name)
            # ★ 2.54.27：socket.makefile() 持有独立的文件引用；只 close(conn) 时底层 fd
            #   要等 GC 才真正释放（反复重连的场景下连接/描述符会滞留）。必须先关流。
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
            try:
                conn.close()
            except OSError:
                pass

    def stats(self) -> dict:
        return {"port": self.port, "error": self.error, "clients": self.clients,
                "bytes_in": self.bytes_in}

    def stop(self) -> None:
        self.stop_event.set()


def open_local_file(path) -> str:
    """用系统默认程序打开本地文件；没有关联程序时依次降级到记事本、资源管理器。

    ★ 2026-11-23 用户现场：这台机器没给 `.json` 关联任何程序，`os.startfile` 抛
      `WinError -2147221003 找不到应用程序`，面板只弹一条红字，看起来像配置坏了。
      返回实际用的方式（default / notepad / explorer）；空串表示三条路都没成功。
    """
    import subprocess

    p = str(path)
    attempts: list[tuple[str, Callable[[], Any]]] = []
    if os.name == "nt":
        attempts.append(("default", lambda: os.startfile(p)))
        attempts.append(("notepad", lambda: subprocess.Popen(["notepad.exe", p])))
        attempts.append(("explorer", lambda: subprocess.Popen(["explorer.exe", "/select,%s" % p])))
    else:
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        attempts.append(("default", lambda: subprocess.Popen([opener, p])))
    for name, fn in attempts:
        try:
            fn()
            return name
        except OSError:
            continue
    return ""


_THEME_BASES = ("green", "blue", "purple", "orange")


def normalize_theme(raw: Any) -> dict[str, Any]:
    """把主题对象收敛成固定结构（面板 → 服务端 → 信标 → 手机端同一口径）。

    字段：appearance(light/dark) / base(预设底色) / custom / c1 / c2 / gradient。
    不合法/缺失的值回落到安全默认；自定义必须带合法主色，否则退回预设色。
    """
    if not isinstance(raw, dict):
        raw = {}
    appearance = str(raw.get("appearance") or raw.get("mode") or "").strip().lower()
    if appearance not in ("light", "dark"):
        appearance = "dark"
    base = str(raw.get("base") or raw.get("accent") or "").strip().lower()
    if base not in _THEME_BASES:
        base = "blue"

    def _hex(value: Any) -> str:
        text = str(value or "").strip().lower()
        if len(text) == 7 and text.startswith("#"):
            try:
                int(text[1:], 16)
                return text
            except ValueError:
                return ""
        return ""

    c1 = _hex(raw.get("c1") or raw.get("color1"))
    c2 = _hex(raw.get("c2") or raw.get("color2"))
    custom = bool(raw.get("custom")) and bool(c1)
    if not custom:
        c1 = c2 = ""
    gradient = bool(raw.get("gradient", True))
    if custom:
        c2 = c2 or c1
        if not gradient:
            c2 = c1
    else:
        gradient = True
    # ★ 2026-12-19 用户：「主题色要支持流动灯效（可关闭），速度颜色可调节那种」。
    flow_raw = raw.get("flow", True)
    if isinstance(flow_raw, str):
        flow = flow_raw.strip().lower() not in ("0", "false", "off", "no", "")
    else:
        flow = bool(flow_raw)
    try:
        flow_speed = int(round(float(raw.get("flow_speed", raw.get("flowSpeed", 8)))))
    except (TypeError, ValueError):
        flow_speed = 8
    flow_speed = max(2, min(20, flow_speed))
    flow_c1 = _hex(raw.get("flow_c1") or raw.get("flowC1"))
    flow_c2 = _hex(raw.get("flow_c2") or raw.get("flowC2"))
    flow_c1, flow_c2 = disc.sanitize_flow_colors(appearance, base, custom, c1, c2,
                                                 flow_c1, flow_c2)
    return {"appearance": appearance, "base": base, "custom": custom,
            "c1": c1, "c2": c2, "gradient": gradient,
            "flow": flow, "flow_speed": flow_speed,
            "flow_c1": flow_c1, "flow_c2": flow_c2}


# ★ 2026-12-19 用户：「我要报官」自动复制群号并弹窗提示。
REPORT_QQ = "1012968310"
REPORT_MESSAGE = "QQ群号：1012968310，你的下载里有诊断包发群主。"


def _set_clipboard_text(text: str) -> bool:
    """把一段文本写进 Windows 剪贴板（「我要报官」自动复制 QQ 群号用）。

    不走 PowerShell（启动慢、还要转义）；直接用 Win32 剪贴板 API。失败返回 False，
    页面再退回 navigator.clipboard。
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.OpenClipboard.restype = wintypes.BOOL
        user32.EmptyClipboard.restype = wintypes.BOOL
        user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        user32.SetClipboardData.restype = wintypes.HANDLE
        user32.CloseClipboard.restype = wintypes.BOOL
        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
        kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        data = (str(text) + "\0").encode("utf-16-le")
        if not user32.OpenClipboard(None):
            return False
        try:
            user32.EmptyClipboard()
            handle = kernel32.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
            if not handle:
                return False
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return False
            try:
                ctypes.memmove(ptr, data, len(data))
            finally:
                kernel32.GlobalUnlock(handle)
            if not user32.SetClipboardData(13, handle):  # CF_UNICODETEXT
                return False
        finally:
            user32.CloseClipboard()
        return True
    except Exception:
        return False


def _downloads_dir() -> Path:
    """用户「下载」文件夹；测试用 AUDIOMIXING_DOWNLOADS_DIR 重定向到临时目录。"""
    override = os.environ.get("AUDIOMIXING_DOWNLOADS_DIR")
    if override:
        target = Path(override)
        target.mkdir(parents=True, exist_ok=True)
        return target
    try:
        candidate = Path.home() / "Downloads"
        if candidate.is_dir():
            return candidate
    except OSError:
        pass
    return Path.home()


def render_diagnose_html(data: dict[str, Any]) -> str:
    """把 /api/diagnose 的纯文本报告渲染成清晰的分区诊断面板（原始文本折叠保留）。

    ★ 2026-12-19 第二轮：用户反馈「诊断还是有点丑」。上一版只是把原文一行行塞进卡片，
    长段落 / 状态行 / 端点列表全挤在一起，告警还经常误标。这一版按内容类型真正结构化：
      · 顶部概览：健康结论 + 统计 + 元信息 chips + 分区快速跳转；
      · 蓝牙段：每台设备一张独立状态卡（状态胶囊、布尔事实、端点标签、提示）；
      · 快速上手：带编号的步骤卡；网络自检：带状态点的清单；
      · 通用段：键值对两列排版、提示/告警行单独样式、空状态简洁呈现、日志等宽区；
      · 原始文本仍完整保留在下方折叠区，复制 / 下载诊断包行为不变。
    """
    import re

    text = str(data.get("text") or "")
    lines = text.splitlines()
    meta_lines: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    cur_title = ""
    cur_lines: list[str] = []
    for raw in lines:
        s = raw.strip()
        if s.startswith("=====") and s.endswith("=====") and len(s) > 10:
            if cur_title:
                sections.append((cur_title, cur_lines))
            elif cur_lines:
                meta_lines.extend(cur_lines)
            cur_title = s.strip("=").strip()
            cur_lines = []
        else:
            cur_lines.append(raw)
    if cur_title:
        sections.append((cur_title, cur_lines))
    elif cur_lines:
        meta_lines.extend(cur_lines)

    def esc(v: Any) -> str:
        return _html.escape(str(v if v is not None else ""))

    meta: dict[str, str] = {}
    extra_meta: list[str] = []
    for line in meta_lines:
        stripped = line.strip()
        if not stripped:
            continue
        matched = False
        for key in ("生成时间", "系统", "程序", "版本"):
            if stripped.startswith(key + " "):
                meta.setdefault(key, stripped[len(key):].strip())
                matched = True
                break
        if matched or stripped.startswith("乐桥AUDIO MIXING"):
            continue
        extra_meta.append(stripped)

    # ★ 2026-12-19 第三轮：用户现场「后面出现了一个报错，但上面全是显示正常」——
    #   上一版只认 [失败]/★ 等少数前缀，漏掉了网络自检的「[不通过] 入站规则：当前程序未放行」、
    #   各段里的「打开失败：…」以及日志里的 `maintenance error: …`。这里统一识别中英文报错，
    #   同时排除「错误=无 / 失败 0 次 / no errors」这类正常计数，避免误标。
    NEG_OK = re.compile(
        r"(?:错误|失败|异常)\s*[=:：]?\s*(?:无|0(?:\s*(?:次|个|条))?|否|none|false)"
        r"|(?:无|没有|0\s*(?:个|次|条)?)\s*(?:失败|错误|异常)"
        r"|\b(?:no|0|zero)\s+(?:errors?|failures?)\b", re.I)
    ERR_RE = re.compile(
        r"(?:失败|出错|错误|异常|不通过|未放行|未找到|不可用|冲突|断了|超时|拒绝|崩溃"
        r"|traceback|exception|\berror\b|\bfailed?\b|\bfailure\b)", re.I)
    WARN_RE = re.compile(r"(?:★|已知问题|不可用|未找到|冲突|断了|超时|拒绝)")

    def line_kind(s: str) -> str:
        st = str(s or "").strip()
        if not st:
            return ""
        if st.startswith(("[通过]", "已核对", "✔")) or st == "通过":
            return "ok"
        if st.startswith(("[不通过]", "不通过", "[失败]", "失败", "错误")):
            return "err"
        if st.startswith("引擎 last_error") and not re.search(r"[:：]\s*(None|无)?\s*$", st):
            return "err"
        if "★" in st or "已知问题" in st:
            return "warn"
        if not NEG_OK.search(st):
            if ERR_RE.search(st):
                return "err" if re.search(
                    r"(?:失败|出错|错误|不通过|未放行|异常|traceback|exception|\berror\b|\bfailed?\b)",
                    st, re.I) else "warn"
            if WARN_RE.search(st):
                return "warn"
        return ""

    # ── 分区专用渲染 ─────────────────────────────────────────────────────────
    def render_bluetooth(body_lines: list[str]) -> str:
        blocks: list[list[Any]] = []
        stray: list[str] = []
        for raw in body_lines:
            if not raw.strip():
                continue
            indent = len(raw) - len(raw.lstrip(" "))
            if "｜" in raw and indent == 0:
                blocks.append([raw.strip(), []])
            elif blocks:
                blocks[-1][1].append(raw.strip())
            else:
                stray.append(raw.strip())
        if not blocks:
            return render_generic(body_lines)

        def endpoint_tags(rest: str) -> str:
            items = [x.strip() for x in rest.split("；") if x.strip()]
            out = []
            for x in items:
                on = bool(re.search(r"state=1(?![0-9])", x)) or "（active）" in x
                out.append('<span class="tag%s">%s</span>' % (" tag-on" if on else "", esc(x)))
            return '<div class="taglist">%s</div>' % "".join(out)

        cards = []
        for head, details in blocks:
            cols = [c.strip() for c in head.split("｜") if c.strip()]
            status = cols[0] if cols else ""
            name = cols[1] if len(cols) > 1 else ""
            facts: list[str] = []
            state_code = ""
            for col in cols[2:]:
                m = re.match(r"^([^=]+)=(.+)$", col)
                if not m:
                    facts.append('<span class="fact">%s</span>' % esc(col))
                    continue
                key, val = m.group(1).strip(), m.group(2).strip()
                if key.lower() == "state":
                    state_code = '<code class="bt-state">%s</code>' % esc(col)
                    continue
                on = str(val).lower() in ("true", "1", "yes", "是", "active")
                facts.append('<span class="fact %s"><i></i>%s</span>'
                             % ("on" if on else "off", esc(key)))
            if any(x in status for x in ("正在接收", "已连接", "正在发送")):
                tone = "ok"
            elif any(x in status for x in ("已打开", "等待", "只连了通话", "接通")):
                tone = "warn"
            elif "未连接" in status:
                tone = "muted"
            else:
                tone = "info"
            detail_html: list[str] = []
            for d in details:
                if "：" in d and (d.startswith("MMDevice 端点") or d.startswith("本机所有 A2DP/SNK 端点")):
                    label, rest = d.split("：", 1)
                    rest = rest.strip()
                    if rest.startswith("没找到"):
                        detail_html.append('<div class="bt-row"><span class="mk">%s</span>'
                                           '<span class="muted">%s</span></div>'
                                           % (esc(label), esc(rest)))
                    else:
                        detail_html.append('<div class="bt-row"><span class="mk">%s</span>%s</div>'
                                           % (esc(label), endpoint_tags(rest)))
                elif d.startswith("蓝牙「打开」："):
                    val = d.split("：", 1)[1].strip()
                    on = val.startswith("是")
                    detail_html.append('<div class="bt-row"><span class="mk">蓝牙「打开」</span>'
                                       '<span class="fact %s"><i></i>%s</span></div>'
                                       % ("on" if on else "off", esc("是" if on else "否")))
                elif d.startswith("听不到声音时："):
                    detail_html.append('<div class="bt-hint">%s</div>' % esc(d))
                else:
                    detail_html.append('<div class="bt-line">%s</div>' % esc(d))
            cards.append(
                '<div class="bt-card tone-%s">'
                '<div class="bt-head"><span class="bt-dot"></span>'
                '<span class="bt-name">%s</span>'
                '<span class="bt-status %s">%s</span>%s</div>'
                '%s%s</div>'
                % (tone, esc(name or "未知蓝牙设备"), tone, esc(status),
                   (" " + state_code) if state_code else "",
                   ('<div class="bt-facts">%s</div>' % "".join(facts)) if facts else "",
                   "".join(detail_html)))
        if stray:
            cards.append('<div class="bt-stray">%s</div>'
                         % "".join('<div class="p">%s</div>' % esc(x) for x in stray))
        return '<div class="bt-list">%s</div>' % "".join(cards)

    def render_steps(body_lines: list[str]) -> str:
        steps: list[dict[str, Any]] = []
        stray: list[str] = []
        for raw in body_lines:
            s = raw.strip()
            if not s:
                continue
            m = re.match(r"^第\s*(\d+)\s*步\s*(.*?)\s*→\s*(.*)$", s)
            if m:
                steps.append({"num": m.group(1), "title": m.group(2).strip(),
                              "text": m.group(3).strip(), "details": []})
                continue
            indent = len(raw) - len(raw.lstrip(" "))
            if steps and (indent >= 2 or not re.match(r"^第\s*\d+\s*步", s)):
                steps[-1]["details"].append(s)
            else:
                stray.append(s)
        if not steps:
            return render_generic(body_lines)
        out = []
        for st in steps:
            txt = st["text"]
            if any(k in txt for k in ("还没", "看不到", "听不到", "失败", "未开始")):
                tone = "warn"
            elif any(k in txt for k in ("正常", "成功", "可以", "已")):
                tone = "ok"
            else:
                tone = "info"
            det = "".join('<div class="step-d">%s</div>' % esc(d) for d in st["details"])
            out.append(
                '<div class="step tone-%s"><div class="step-n">%s</div>'
                '<div class="step-b"><div class="step-t">%s</div>'
                '<div class="step-x">%s</div>%s</div></div>'
                % (tone, esc(st["num"]), esc(st["title"]), esc(txt), det))
        if stray:
            out.append('<div class="p">%s</div>' % "<br>".join(esc(x) for x in stray))
        return '<div class="steps">%s</div>' % "".join(out)

    def render_checks(body_lines: list[str]) -> str:
        rows: list[str] = []
        stray: list[str] = []
        for raw in body_lines:
            s = raw.strip()
            if not s:
                continue
            m = re.match(r"^\[([^\]]+)\]\s*(.*)$", s)
            if not m:
                stray.append(s)
                continue
            tag = m.group(1).strip()
            rest = m.group(2).strip()
            if tag in ("通过", "OK", "正常"):
                tone, show = "ok", tag
            elif any(k in tag for k in ("失败", "错误", "不通过")):
                tone, show = "err", tag
            else:
                tone, show = "warn", ("提示" if tag in ("?", "？") else tag)
            if "：" in rest:
                k, v = rest.split("：", 1)
                body = '<span class="ck">%s</span><span class="cv">%s</span>' % (esc(k), esc(v))
            else:
                body = esc(rest)
            rows.append('<div class="check-row %s"><span class="check-dot"></span>'
                        '<span class="check-tag">%s</span><span class="check-body">%s</span></div>'
                        % (tone, esc(show), body))
        if not rows:
            return render_generic(body_lines)
        extra = "".join('<div class="p">%s</div>' % esc(x) for x in stray)
        return '<div class="checks">%s</div>%s' % ("".join(rows), extra)

    def render_logs(body_lines: list[str]) -> str:
        rows = []
        for raw in body_lines:
            s = raw.rstrip()
            if not s.strip():
                continue
            k = line_kind(s)
            rows.append('<div class="logline%s">%s</div>'
                        % ((" " + k) if k else "", esc(s)))
        if not rows:
            return '<div class="empty-state"><div>暂无日志</div></div>'
        return '<div class="logbox">%s</div>' % "".join(rows)

    PROSE_KEYS = {"说明", "处置", "本工具兜底", "跨终端无声", "听不到声音时",
                  "已知问题", "这是", "如果", "但", "但是", "所以", "或者",
                  "当前", "一个", "任何", "最近", "第"}

    def kv_split(s: str) -> tuple[str, str] | None:
        m = re.match(r"^([^：:]{1,18})[：:]\s*(.+)$", s)
        if m:
            key = m.group(1).strip()
            val = m.group(2).strip()
            if key and key not in PROSE_KEYS and not any(ch in key for ch in "。，；,."):
                return key, val
        m = re.match(r"^(\S{1,10})\s+(.+)$", s)
        if m:
            key, val = m.group(1), m.group(2).strip()
            if (key not in PROSE_KEYS
                    and not any(ch in key for ch in "。，；,.:：!！?？｜")
                    and re.match(r"^[\w\u4e00-\u9fff./()（）-]+$", key)
                    and val and not val.startswith(("=", "→"))):
                return key, val
        return None

    def render_generic(body_lines: list[str]) -> str:
        nonempty = [ln.strip() for ln in body_lines if ln.strip()]
        empty_markers = ("没有", "没有任何", "一个都没有", "当前没有任何",
                         "引擎没有给出", "未连接")
        if (nonempty and len(nonempty) <= 2
                and all(any(mk in x for mk in empty_markers) for x in nonempty)):
            return '<div class="empty-state"><div>%s</div></div>' % "<br>".join(
                esc(x) for x in nonempty)
        items: list[str] = []
        i = 0
        total = len(body_lines)
        while i < total:
            raw = body_lines[i]
            s = raw.strip()
            if not s:
                i += 1
                continue
            indent = len(raw) - len(raw.lstrip(" "))
            if indent >= 2:
                group = []
                while i < total:
                    cur = body_lines[i]
                    if not cur.strip():
                        break
                    if (len(cur) - len(cur.lstrip(" "))) < 2:
                        break
                    group.append(cur.strip())
                    i += 1
                items.append('<div class="subnote">%s</div>'
                             % "".join('<div class="subl">%s</div>' % esc(x) for x in group))
                continue
            kind = line_kind(s)
            src = re.match(r"^\[([^\]]+)\]\s*(.+)$", s)
            if src and src.group(1) not in ("通过", "?", "？", "失败", "警告"):
                items.append('<div class="src-row"><span class="src-tag">%s</span>'
                             '<span class="src-body">%s</span></div>'
                             % (esc(src.group(1)), esc(src.group(2))))
            elif s.startswith(("{", "[")):
                items.append('<pre class="mini-code">%s</pre>' % esc(s))
            elif kind == "err":
                items.append('<div class="callout err">%s</div>' % esc(s))
            elif kind == "warn":
                items.append('<div class="callout warn">%s</div>' % esc(s))
            else:
                kv = kv_split(s)
                if kv:
                    items.append('<div class="kvrow"><div class="k">%s</div>'
                                 '<div class="v">%s</div></div>'
                                 % (esc(kv[0]), esc(kv[1])))
                else:
                    items.append('<div class="p">%s</div>' % esc(s))
            i += 1
        return "".join(items) or '<div class="empty-state"><div>（空）</div></div>'

    def render_body(title: str, body_lines: list[str]) -> str:
        if "蓝牙" in title:
            return render_bluetooth(body_lines)
        if "快速上手" in title:
            return render_steps(body_lines)
        if "网络自检" in title:
            return render_checks(body_lines)
        if "最近日志" in title:
            return render_logs(body_lines)
        return render_generic(body_lines)

    ICON_PATHS = {
        "cpu": '<rect x="4" y="4" width="8" height="8" rx="1.5"/>'
               '<path d="M6 1v3M10 1v3M6 12v3M10 12v3M1 6h3M1 10h3M12 6h3M12 10h3"/>',
        "host": '<rect x="1.5" y="2.5" width="13" height="9" rx="1.8"/>'
                '<path d="M5 14h6M8 11.5V14"/>',
        "phone": '<rect x="4.5" y="1.5" width="7" height="13" rx="2"/>'
                 '<path d="M7 12.5h2"/>',
        "wave": '<path d="M1 8h2l1.5-4 2.5 8 2-6 1.5 4 1.5-2h2"/>',
        "route": '<circle cx="3.5" cy="4" r="1.7"/><circle cx="12.5" cy="12" r="1.7"/>'
                 '<path d="M5.2 4H9a2 2 0 0 1 2 2v4.3"/>',
        "globe": '<circle cx="8" cy="8" r="6"/>'
                 '<path d="M2 8h12M8 2c2.2 1.8 2.2 10.2 0 12-2.2-1.8-2.2-10.2 0-12z"/>',
        "log": '<path d="M3 4h10M3 8h10M3 12h7"/>',
        "doc": '<path d="M4 1.8h5l3 3V14H4z"/><path d="M9 1.8V5h3M6 8h4M6 11h4"/>',
        "check": '<path d="M3 8.5l3.2 3.2L13 4.8"/>',
    }

    def section_icon(title: str) -> str:
        if "进程" in title or "适配" in title or "CPU" in title:
            key = "cpu"
        elif "本机" in title:
            key = "host"
        elif "对端" in title:
            key = "phone"
        elif "控制面" in title or "频道" in title or "音源" in title:
            key = "wave"
        elif "路由" in title or "发送端" in title or "接收端" in title or "播放端" in title:
            key = "route"
        elif "蓝牙" in title or "声音来源" in title:
            key = "wave"
        elif "网络" in title:
            key = "globe"
        elif "日志" in title:
            key = "log"
        elif "快速上手" in title:
            key = "check"
        else:
            key = "doc"
        return ('<svg viewBox="0 0 16 16" width="15" height="15" fill="none" '
                'stroke="currentColor" stroke-width="1.5" stroke-linecap="round" '
                'stroke-linejoin="round" aria-hidden="true">%s</svg>' % ICON_PATHS[key])

    def fix_action(title: str, body_lines: list[str], sec_warn: int) -> dict[str, str] | None:
        """★ 2026-12-19：异常分区里条件允许的项，给出「一键修复」动作。

        只接真实存在、且只做安全动作的接口：
          · 网络自检未放行 → /api/firewall（清理旧规则 + 当前程序放行，会弹管理员确认）；
          · 播放端/音源出错 → /api/audio/recover（重开所有播放端，等同 Windows 里切一次输出）。
        其余异常（日志报错、设备缺失等）不做假修复，返回 None。
        """
        if not sec_warn:
            return None
        joined = "\n".join(body_lines)
        # ★ 2.54.31：旧判据只要「网络自检」里任意一行含 "入站规则" 就冒出一键修复（哪怕入站规则是通过、
        #   异常其实是代理/hosts/DNS 或程序路径）→ 点了放行防火墙当然修不好，用户看到的就是「无法一键修复」。
        # ★ 2.54.32：只认“确实未放行”的失败摘要；「防火墙规则查询失败」（查询本身出错，不是规则缺失）
        #   不能给放行按钮，否则点了也修不好查询故障。
        firewall_failed = any(
            any(k in ln for k in ("当前程序未放行", "规则已被禁用", "没有覆盖当前网络类型",
                                  "只放行了", "没有任何和本程序有关的入站规则"))
            for ln in body_lines)
        if "网络自检" in title and firewall_failed:
            return {"kind": "firewall", "label": "一键修复",
                    "hint": "清理旧版本防火墙规则，并为当前程序重建 TCP/UDP 放行（会弹管理员确认）"}
        if (any(k in title for k in ("播放端", "本机声音来源", "音源状态", "接收端"))
                and any(k in joined for k in ("打开失败", "自动重开", "出错", "失败", "错误",
                                              "不可用", "未找到"))):
            return {"kind": "recover", "label": "一键修复",
                    "hint": "重开所有播放端（等同在 Windows 声音里切换一次输出）"}
        return None

    # ── 汇总与卡片 ───────────────────────────────────────────────────────────
    all_bodies = [body for _title, body in sections]
    warn_total = sum(1 for body in all_bodies for ln in body if line_kind(ln) in ("warn", "err"))
    warn_total += sum(1 for ln in extra_meta if line_kind(ln) in ("warn", "err"))
    ok_total = sum(1 for body in all_bodies for ln in body if line_kind(ln) == "ok")

    cards: list[str] = []
    toc: list[str] = []
    for idx, (title, body_lines) in enumerate(sections):
        body_html = render_body(title, body_lines)
        sec_warn = sum(1 for ln in body_lines if line_kind(ln) in ("warn", "err"))
        long_lines = sum(1 for ln in body_lines if len(ln.strip()) > 120)
        wide = (any(k in title for k in ("蓝牙", "快速上手", "最近日志", "发送端判定依据"))
                or len(body_lines) > 18 or long_lines >= 3)
        badge = ('<span class="cnt">%d 项需注意</span>' % sec_warn) if sec_warn else ""
        sec_fix = fix_action(title, body_lines, sec_warn)
        fix_btn = ('<button type="button" class="fix-btn" onclick="runFix(\'%s\', this)" '
                   'title="%s">%s</button>'
                   % (esc(sec_fix["kind"]), esc(sec_fix["hint"]), esc(sec_fix["label"]))) if sec_fix else ""
        cards.append(
            '<section class="sec%s%s" id="sec-%d">'
            '<div class="sec-h"><span class="sec-ico">%s</span>'
            '<span class="sec-t">%s</span>%s%s</div>'
            '<div class="sec-b">%s</div></section>'
            % (" wide" if wide else "", " tone-warn" if sec_warn else "",
               idx, section_icon(title), esc(title), fix_btn, badge, body_html))
        short = title.split("（")[0].strip()
        if len(short) > 14:
            short = short[:14] + "…"
        # ★ 2026-12-19 用户：顶部小按键 = 正常无色、异常黄色；单击显示/隐藏分区，双击跳转。
        #   异常分区不能单击隐藏（必须一直看得见）；有可修复动作的异常按钮旁边跟一颗「一键修复」。
        toc_tip = (("此分区有异常（不能隐藏） · " if sec_warn else "")
                   + "单击：显示/隐藏本分区；双击：跳转到本分区")
        toc.append('<button type="button" class="toc-btn%s" data-target="sec-%d" '
                   'aria-pressed="true" title="%s">%s</button>'
                   % (" abn" if sec_warn else "", idx, esc(toc_tip), esc(short)))
        if sec_fix:
            toc.append('<button type="button" class="toc-fix" onclick="runFix(\'%s\', this)" '
                       'title="%s">%s</button>'
                       % (esc(sec_fix["kind"]), esc(sec_fix["hint"]), esc(sec_fix["label"])))

    chips = []
    for key in ("版本", "系统", "生成时间", "程序"):
        if meta.get(key):
            chips.append('<div class="chip" title="%s"><span class="ck">%s</span>'
                         '<span class="cv">%s</span></div>'
                         % (esc(meta[key]), key, esc(meta[key])))
    banners = []
    for line in extra_meta:
        cls = "banner warn" if line_kind(line) in ("warn", "err") or "更新" in line else "banner"
        banners.append('<div class="%s">%s</div>' % (cls, esc(line)))

    healthy = warn_total == 0
    sum_title = "未发现明显异常" if healthy else "发现 %d 项需要注意" % warn_total
    sum_sub = ("各分区状态正常；顶部小按键单击可显示/隐藏分区，双击可跳转到分区。"
               if healthy else
               "异常分区在顶部小按键上标黄（不能隐藏）；可修复项旁有「一键修复」，双击小按键可跳转。")
    summary = (
        '<div class="sum-card %s">'
        '<div class="sum-main"><div class="sum-ico">%s</div>'
        '<div><div class="sum-t">%s</div><div class="sum-s">%s</div></div></div>'
        '<div class="sum-stats">'
        '<div class="stat"><b>%d</b><span>检查分区</span></div>'
        '<div class="stat %s"><b>%d</b><span>需注意</span></div>'
        '<div class="stat ok"><b>%d</b><span>已通过</span></div>'
        '</div></div>'
        % ("tone-warn" if not healthy else "tone-ok",
           "!" if not healthy else "✓", esc(sum_title), esc(sum_sub),
           len(sections), "warn" if warn_total else "", warn_total, ok_total))

    css = r"""
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;background:var(--bg,#070b12);color:var(--fg,#eaf1fb);
  font:13px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei UI","Microsoft YaHei",system-ui,sans-serif;
  -webkit-font-smoothing:antialiased}
a{color:inherit}
.wrap{max-width:1440px;margin:0 auto;padding:20px 24px 36px}
.top{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin-bottom:14px}
.brand{display:flex;align-items:center;gap:11px;min-width:210px}
.logo{width:38px;height:38px;border-radius:12px;display:grid;place-items:center;font-weight:800;font-size:17px;
  color:var(--on-acc,#04121f);background:linear-gradient(140deg,var(--acc,#38bdf8),var(--acc2,#6366f1));
  box-shadow:0 8px 22px rgba(var(--acc-rgb,56,189,248),.30);flex:0 0 auto}
.h1{font-size:17px;font-weight:750;letter-spacing:.2px;line-height:1.25}
.sub2{font-size:11.5px;color:var(--dim,#8ea0b8);margin-top:2px}
.nav{display:inline-flex;gap:4px;margin-left:6px}
.nav a{font-size:12px;text-decoration:none;color:var(--dim,#8ea0b8);padding:4px 10px;border-radius:8px;
  border:1px solid transparent}
.nav a:hover{color:var(--fg,#eaf1fb);border-color:var(--line,#283244);background:rgba(var(--surf-rgb,255,255,255),.05)}
.nav a.on{color:var(--acc-fg,#7dd3fc);background:rgba(var(--acc-rgb,56,189,248),.12);
  border-color:rgba(var(--acc-rgb,56,189,248),.28);font-weight:600}
.acts{display:flex;gap:8px;flex-wrap:wrap;margin-left:auto}
.btn{display:inline-flex;align-items:center;gap:6px;padding:8px 13px;border-radius:11px;
  border:1px solid var(--line,#283244);background:rgba(var(--surf-rgb,255,255,255),.05);
  color:var(--fg,#eaf1fb);font:inherit;font-size:12.5px;cursor:pointer;text-decoration:none;
  transition:border-color .16s,background .16s,transform .16s}
.btn:hover{border-color:var(--line2,#3a465c);background:rgba(var(--surf-rgb,255,255,255),.09);transform:translateY(-1px)}
.btn.primary{border:0;background:linear-gradient(140deg,var(--acc,#38bdf8),var(--acc2,#6366f1));
  color:var(--on-acc,#04121f);font-weight:700;box-shadow:0 6px 16px rgba(var(--acc-rgb,56,189,248),.25)}
.btn.primary:hover{filter:brightness(1.06)}
.btn.ghost{opacity:.82}
.rec{font-size:12px;color:var(--dim,#8ea0b8);margin:0 0 12px;min-height:18px}
.rec.ok{color:var(--ok-fg,#7ee7bd)}
.rec.err{color:var(--err-fg,#fca5a5)}
.sum-card{display:flex;align-items:center;gap:16px;flex-wrap:wrap;border:1px solid var(--line,#283244);
  border-radius:16px;background:var(--card,rgba(255,255,255,.045));padding:14px 16px 14px 18px;
  margin-bottom:12px;position:relative;overflow:hidden}
.sum-card::before{content:"";position:absolute;left:0;top:0;bottom:0;width:4px;background:var(--acc,#38bdf8)}
.sum-card.tone-ok::before{background:var(--ok,#34d399)}
.sum-card.tone-warn::before{background:var(--warn,#fbbf24)}
.sum-main{display:flex;align-items:center;gap:11px;min-width:240px;flex:1 1 300px}
.sum-ico{width:32px;height:32px;border-radius:10px;display:grid;place-items:center;font-weight:800;
  font-size:15px;flex:0 0 auto;background:rgba(var(--ok-rgb,52,211,153),.14);color:var(--ok-fg,#7ee7bd)}
.sum-card.tone-warn .sum-ico{background:rgba(var(--warn-rgb,251,191,36),.14);color:var(--warn-fg,#fcd34d)}
.sum-t{font-size:14px;font-weight:700}
.sum-s{font-size:11.5px;color:var(--dim,#8ea0b8);margin-top:1px}
.sum-stats{display:flex;gap:8px;flex-wrap:wrap}
.stat{min-width:84px;padding:7px 11px;border-radius:11px;background:rgba(var(--surf-rgb,255,255,255),.04);
  border:1px solid var(--line,#283244);text-align:center}
.stat b{display:block;font-size:16px;line-height:1.2}
.stat span{font-size:10.5px;color:var(--dim,#8ea0b8)}
.stat.warn b{color:var(--warn-fg,#fcd34d)}
.stat.ok b{color:var(--ok-fg,#7ee7bd)}
.meta{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:12px}
.chip{display:inline-flex;align-items:center;gap:7px;padding:5px 10px;border-radius:10px;
  background:var(--card,rgba(255,255,255,.045));border:1px solid var(--line,#283244);
  font-size:11.5px;max-width:100%}
.chip .ck{color:var(--dim,#8ea0b8);flex:0 0 auto}
.chip .cv{font-family:ui-monospace,"Cascadia Code",Consolas,monospace;font-size:11px;
  word-break:break-all;color:var(--fg2,#cbd8ea)}
.banners{display:flex;flex-direction:column;gap:6px;margin-bottom:12px}
.banner{padding:8px 12px;border-radius:11px;font-size:12px;
  background:rgba(var(--acc-rgb,56,189,248),.09);border:1px solid rgba(var(--acc-rgb,56,189,248),.25);
  color:var(--fg2,#cbd8ea)}
.banner.warn{background:rgba(var(--warn-rgb,251,191,36),.10);
  border-color:rgba(var(--warn-rgb,251,191,36),.38);color:var(--warn-fg,#fcd34d)}
.toc{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 14px}
/* ★ 2026-12-19：分区小按键 —— 正常无色，异常黄色；单击显示/隐藏，双击跳转 */
.toc-btn{font:inherit;font-size:11px;line-height:1.4;color:var(--dim,#8ea0b8);
  background:transparent;border:1px solid transparent;padding:4px 9px;border-radius:8px;
  cursor:pointer;user-select:none;white-space:nowrap;transition:color .15s,border-color .15s,background .15s,opacity .15s}
.toc-btn:hover{color:var(--fg,#eaf1fb);border-color:var(--line,#283244);
  background:rgba(var(--surf-rgb,255,255,255),.06)}
.toc-btn.abn{color:var(--warn-fg,#fcd34d);font-weight:700;
  background:rgba(var(--warn-rgb,251,191,36),.13);border-color:rgba(var(--warn-rgb,251,191,36),.5)}
.toc-btn.abn:hover{color:var(--warn-fg,#fcd34d);
  background:rgba(var(--warn-rgb,251,191,36),.22);border-color:rgba(var(--warn-rgb,251,191,36),.72)}
.toc-btn.off{opacity:.42}
.toc-fix{font:inherit;font-size:11px;line-height:1.4;font-weight:700;color:var(--on-acc,#04121f);
  background:linear-gradient(140deg,var(--acc,#38bdf8),var(--acc2,#6366f1));border:0;padding:4px 9px;
  border-radius:8px;cursor:pointer;white-space:nowrap;box-shadow:0 2px 8px rgba(var(--acc-rgb,56,189,248),.22)}
.toc-fix:hover{filter:brightness(1.07)}
.toc-fix:disabled,.fix-btn:disabled{opacity:.55;cursor:default;filter:none}
.fix-btn{font:inherit;font-size:11px;line-height:1.4;font-weight:700;padding:3px 9px;border-radius:8px;
  border:0;cursor:pointer;white-space:nowrap;color:var(--on-acc,#04121f);
  background:linear-gradient(140deg,var(--acc,#38bdf8),var(--acc2,#6366f1))}
.fix-btn:hover{filter:brightness(1.07)}
.sec.is-hidden{display:none}
.sec.flash{animation:secFlash 1.2s ease}
@keyframes secFlash{0%{box-shadow:0 0 0 0 rgba(var(--acc-rgb,56,189,248),.55)}
  100%{box-shadow:0 0 0 12px rgba(var(--acc-rgb,56,189,248),0)}}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:12px;align-items:start}
.sec{background:var(--card,rgba(255,255,255,.045));border:1px solid var(--line,#283244);
  border-radius:16px;overflow:hidden;box-shadow:0 8px 24px rgba(0,0,0,.10);
  scroll-margin-top:12px;min-width:0}
.sec.wide{grid-column:1/-1}
.sec-h{display:flex;align-items:center;gap:9px;padding:11px 14px;
  border-bottom:1px solid var(--line,#283244);background:rgba(var(--surf-rgb,255,255,255),.025)}
.sec-ico{width:26px;height:26px;border-radius:9px;display:grid;place-items:center;flex:0 0 auto;
  background:rgba(var(--acc-rgb,56,189,248),.12);color:var(--acc-fg,#7dd3fc);
  border:1px solid rgba(var(--acc-rgb,56,189,248),.22)}
.sec.tone-warn .sec-ico{background:rgba(var(--warn-rgb,251,191,36),.12);
  color:var(--warn-fg,#fcd34d);border-color:rgba(var(--warn-rgb,251,191,36),.30)}
.sec-t{font-weight:700;font-size:13px;flex:1 1 auto;line-height:1.35;word-break:break-word}
.cnt{font-size:10.5px;padding:2px 8px;border-radius:999px;color:var(--warn-fg,#fcd34d);
  background:rgba(var(--warn-rgb,251,191,36),.12);border:1px solid rgba(var(--warn-rgb,251,191,36),.32);
  white-space:nowrap;flex:0 0 auto}
.sec-b{padding:11px 14px 13px;font-size:12.5px;line-height:1.68;color:var(--fg2,#cbd8ea)}
.p{margin:2px 0;white-space:pre-wrap;word-break:break-word}
.kvrow{display:grid;grid-template-columns:minmax(72px,128px) 1fr;gap:10px;padding:4px 0;
  border-bottom:1px dashed rgba(var(--surf-rgb,255,255,255),.07)}
.kvrow:last-child{border-bottom:0}
.kvrow .k{color:var(--dim,#8ea0b8);font-size:11.5px;word-break:break-word}
.kvrow .v{color:var(--fg,#eaf1fb);word-break:break-word;white-space:pre-wrap}
.subnote{margin:4px 0 8px;padding:7px 10px;border-left:2px solid rgba(var(--acc-rgb,56,189,248),.35);
  background:rgba(var(--surf-rgb,255,255,255),.03);border-radius:0 9px 9px 0}
.subl{font-size:11.5px;color:var(--dim,#8ea0b8);line-height:1.65;white-space:pre-wrap;word-break:break-word}
.callout{margin:5px 0;padding:7px 10px;border-radius:9px;font-size:12px;line-height:1.65;
  white-space:pre-wrap;word-break:break-word}
.callout.warn{background:rgba(var(--warn-rgb,251,191,36),.08);border-left:2px solid var(--warn,#fbbf24);
  color:var(--warn-fg,#fcd34d)}
.callout.err{background:rgba(var(--err-rgb,248,113,113),.09);border-left:2px solid var(--err,#f87171);
  color:var(--err-fg,#fca5a5)}
.mini-code{margin:4px 0;padding:8px 10px;border-radius:9px;background:rgba(0,0,0,.16);
  font-size:11px;line-height:1.55;font-family:ui-monospace,"Cascadia Code",Consolas,monospace;
  white-space:pre-wrap;word-break:break-all;color:var(--fg2,#cbd8ea)}
.src-row{display:flex;align-items:flex-start;gap:8px;padding:5px 0;
  border-bottom:1px dashed rgba(var(--surf-rgb,255,255,255),.07);font-size:12px}
.src-row:last-child{border-bottom:0}
.src-tag{flex:0 0 auto;font-size:10.5px;padding:1px 7px;border-radius:6px;font-weight:600;
  background:rgba(var(--acc-rgb,56,189,248),.12);color:var(--acc-fg,#7dd3fc)}
.src-body{flex:1 1 auto;white-space:pre-wrap;word-break:break-word}
.empty-state{display:flex;align-items:flex-start;gap:8px;padding:7px 2px;color:var(--dim,#8ea0b8);
  font-size:12px;line-height:1.65}
.empty-state::before{content:"";width:6px;height:6px;border-radius:50%;margin-top:6px;
  background:var(--dim2,#7a8ba3);flex:0 0 auto;opacity:.55}
.bt-list{display:grid;grid-template-columns:repeat(auto-fit,minmax(360px,1fr));gap:10px}
.bt-card{border:1px solid var(--line,#283244);border-radius:13px;padding:10px 12px 10px 15px;
  background:rgba(var(--surf-rgb,255,255,255),.025);position:relative;overflow:hidden;min-width:0}
.bt-card::before{content:"";position:absolute;left:0;top:0;bottom:0;width:3px;background:var(--line2,#3a465c)}
.bt-card.tone-ok::before{background:var(--ok,#34d399)}
.bt-card.tone-warn::before{background:var(--warn,#fbbf24)}
.bt-card.tone-info::before{background:var(--acc,#38bdf8)}
.bt-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.bt-dot{width:8px;height:8px;border-radius:50%;background:var(--dim2,#7a8ba3);flex:0 0 auto}
.bt-card.tone-ok .bt-dot{background:var(--ok,#34d399);box-shadow:0 0 0 3px rgba(var(--ok-rgb,52,211,153),.15)}
.bt-card.tone-warn .bt-dot{background:var(--warn,#fbbf24)}
.bt-name{font-weight:700;font-size:13px;color:var(--fg,#eaf1fb)}
.bt-status{font-size:10.5px;padding:2px 8px;border-radius:999px;border:1px solid var(--line,#283244);
  color:var(--dim,#8ea0b8);white-space:nowrap}
.bt-card.tone-ok .bt-status{color:var(--ok-fg,#7ee7bd);border-color:rgba(var(--ok-rgb,52,211,153),.35);
  background:rgba(var(--ok-rgb,52,211,153),.10)}
.bt-card.tone-warn .bt-status{color:var(--warn-fg,#fcd34d);
  border-color:rgba(var(--warn-rgb,251,191,36),.35);background:rgba(var(--warn-rgb,251,191,36),.10)}
.bt-state{margin-left:auto;font-size:10px;color:var(--dim2,#7a8ba3);
  font-family:ui-monospace,"Cascadia Code",Consolas,monospace;word-break:break-all}
.bt-facts{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0 2px}
.fact{display:inline-flex;align-items:center;gap:5px;font-size:11px;padding:2px 8px;
  border-radius:8px;background:rgba(var(--surf-rgb,255,255,255),.04);color:var(--dim,#8ea0b8);
  border:1px solid var(--line,#283244)}
.fact i{width:5px;height:5px;border-radius:50%;background:var(--dim2,#7a8ba3);display:inline-block}
.fact.on{color:var(--ok-fg,#7ee7bd);border-color:rgba(var(--ok-rgb,52,211,153),.25)}
.fact.on i{background:var(--ok,#34d399)}
.fact.off{color:var(--dim2,#7a8ba3)}
.fact.off i{background:var(--dim2,#7a8ba3);opacity:.6}
.bt-row{display:flex;align-items:flex-start;gap:8px;margin-top:7px;font-size:11.5px}
.bt-row .mk{flex:0 0 auto;color:var(--dim,#8ea0b8);min-width:74px}
.taglist{display:flex;flex-wrap:wrap;gap:5px;min-width:0}
.tag{font-size:10.5px;padding:2px 7px;border-radius:7px;word-break:break-all;
  background:rgba(var(--surf-rgb,255,255,255),.04);border:1px solid var(--line,#283244);
  color:var(--dim,#8ea0b8);font-family:ui-monospace,"Cascadia Code",Consolas,monospace}
.tag.tag-on{color:var(--ok-fg,#7ee7bd);border-color:rgba(var(--ok-rgb,52,211,153),.30);
  background:rgba(var(--ok-rgb,52,211,153),.07)}
.muted{color:var(--dim2,#7a8ba3)}
.bt-hint{margin-top:8px;padding:6px 9px;border-radius:8px;font-size:11px;line-height:1.6;
  background:rgba(var(--surf-rgb,255,255,255),.03);color:var(--dim,#8ea0b8)}
.bt-line{margin-top:5px;font-size:11.5px;color:var(--dim,#8ea0b8);white-space:pre-wrap;word-break:break-word}
.steps{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:9px}
.step{display:flex;gap:10px;padding:10px 11px;border-radius:12px;border:1px solid var(--line,#283244);
  background:rgba(var(--surf-rgb,255,255,255),.025)}
.step.tone-warn{border-color:rgba(var(--warn-rgb,251,191,36),.25);
  background:rgba(var(--warn-rgb,251,191,36),.045)}
.step.tone-ok{border-color:rgba(var(--ok-rgb,52,211,153),.25)}
.step-n{width:24px;height:24px;border-radius:8px;display:grid;place-items:center;font-size:11px;
  font-weight:800;flex:0 0 auto;background:rgba(var(--acc-rgb,56,189,248),.14);color:var(--acc-fg,#7dd3fc)}
.step.tone-warn .step-n{background:rgba(var(--warn-rgb,251,191,36),.16);color:var(--warn-fg,#fcd34d)}
.step.tone-ok .step-n{background:rgba(var(--ok-rgb,52,211,153),.15);color:var(--ok-fg,#7ee7bd)}
.step-b{min-width:0;flex:1 1 auto}
.step-t{font-size:12px;font-weight:700;color:var(--fg,#eaf1fb)}
.step-x{font-size:11.5px;color:var(--fg2,#cbd8ea);margin-top:2px;line-height:1.65}
.step-d{font-size:11px;color:var(--dim,#8ea0b8);margin-top:4px;line-height:1.6}
.checks{display:flex;flex-direction:column;gap:6px}
.check-row{display:flex;align-items:flex-start;gap:8px;padding:8px 10px;border-radius:10px;
  border:1px solid var(--line,#283244);background:rgba(var(--surf-rgb,255,255,255),.025);font-size:12px}
.check-dot{width:7px;height:7px;border-radius:50%;margin-top:5px;flex:0 0 auto;background:var(--dim2,#7a8ba3)}
.check-row.ok .check-dot{background:var(--ok,#34d399)}
.check-row.warn .check-dot{background:var(--warn,#fbbf24)}
.check-row.err .check-dot{background:var(--err,#f87171)}
.check-tag{flex:0 0 auto;font-size:10.5px;font-weight:700;padding:1px 7px;border-radius:6px;
  background:rgba(var(--surf-rgb,255,255,255),.05);color:var(--dim,#8ea0b8)}
.check-row.ok .check-tag{color:var(--ok-fg,#7ee7bd);background:rgba(var(--ok-rgb,52,211,153),.10)}
.check-row.warn .check-tag{color:var(--warn-fg,#fcd34d);background:rgba(var(--warn-rgb,251,191,36),.10)}
.check-row.err .check-tag{color:var(--err-fg,#fca5a5);background:rgba(var(--err-rgb,248,113,113),.10)}
.check-body{min-width:0;flex:1 1 auto;word-break:break-word;line-height:1.6}
.check-body .ck{color:var(--dim,#8ea0b8);margin-right:7px}
.check-body .cv{color:var(--fg,#eaf1fb)}
.logbox{max-height:360px;overflow:auto;border-radius:11px;border:1px solid var(--line,#283244);
  background:rgba(0,0,0,.16);padding:8px 10px;font-family:ui-monospace,"Cascadia Code",Consolas,monospace;
  font-size:11px;line-height:1.7;color:var(--fg2,#cbd8ea)}
.logline{white-space:pre-wrap;word-break:break-word;padding:0 2px}
.logline.warn{color:var(--warn-fg,#fcd34d)}
.logline.err{color:var(--err-fg,#fca5a5)}
.raw{margin-top:14px;background:var(--card,rgba(255,255,255,.045));
  border:1px solid var(--line,#283244);border-radius:14px;padding:10px 14px}
.raw summary{cursor:pointer;font-size:12.5px;color:var(--dim,#8ea0b8);font-weight:600}
.raw pre{margin:10px 0 0;padding:11px;border-radius:10px;background:rgba(0,0,0,.16);color:var(--fg,#eaf1fb);
  font-size:11px;line-height:1.65;white-space:pre-wrap;word-break:break-all;max-height:460px;overflow:auto;
  font-family:ui-monospace,"Cascadia Code",Consolas,monospace}
html.embed body{background:transparent}
html.embed .wrap{padding:2px 2px 8px;max-width:none}
html.embed .brand,html.embed .nav{display:none}
html.embed .top{margin-bottom:10px}
html.embed .top .acts{margin-left:0;width:100%;justify-content:flex-end}
html.embed .rec{margin-bottom:8px}
@media(max-width:700px){
  .wrap{padding:12px}
  .grid{grid-template-columns:1fr}
  .bt-list{grid-template-columns:1fr}
  .sum-stats{width:100%}
  .sum-stats .stat{flex:1 1 0}
}
"""
    body = (
        '<div class="wrap">'
        '<header class="top">'
        '<div class="brand"><span class="logo">A</span><div>'
        '<div class="h1">系统诊断</div>'
        '<div class="sub2">乐桥AUDIO MIXING · 设备 / 链路 / 音频 / 网络快照</div></div></div>'
        '<nav class="nav"><a href="/">控制台</a><a href="/?pane=monitor">监控</a>'
        '<a class="on" href="/?pane=diagnose">诊断</a></nav>'
        '<div class="acts">'
        '<a class="btn primary" href="/api/diagnose/bundle" download>⬇ 下载诊断包</a>'
        '<button class="btn" type="button" onclick="copyReport()">复制报告</button>'
        '<button class="btn" type="button" onclick="recoverAudio()">恢复声音</button>'
        '<button class="btn ghost" type="button" onclick="location.reload()">重新生成</button>'
        '</div></header>'
        '%s'
        '%s'
        '<div class="rec" id="rec">诊断已就绪：下载 zip 直接发回，不用再全选复制</div>'
        '%s%s'
        '<div class="grid">%s</div>'
        '<details class="raw"><summary>查看原始诊断文本（可全选复制）</summary>'
        '<pre id="rawText">%s</pre></details>'
        '</div>'
        '<script>'
        'function say(t,ok){var b=document.getElementById("rec");'
        'b.textContent=t;b.className="rec"+(ok===true?" ok":(ok===false?" err":""));}'
        'async function copyReport(){try{var t=document.getElementById("rawText").textContent;'
        'if(navigator.clipboard&&navigator.clipboard.writeText){await navigator.clipboard.writeText(t);}'
        'else{var a=document.createElement("textarea");a.value=t;document.body.appendChild(a);'
        'a.select();document.execCommand("copy");a.remove();}say("已复制诊断报告到剪贴板",true);}'
        'catch(e){say("复制失败："+e.message,false);}}'
        'async function recoverAudio(){say("正在重开播放端…");'
        'try{var r=await fetch("/api/audio/recover",{method:"POST"});var d=await r.json();'
        'say(d.ok?("已重开 "+d.restarted+" 路播放端"):("失败："+(d.error||"未知")),!!d.ok);}'
        'catch(e){say("失败："+e.message,false);}}'
        'async function runFix(kind,btn){if(!btn)return;btn.disabled=true;'
        'function done(ok,msg){say(msg,ok);if(!ok){btn.disabled=false;}}'
        'try{'
        'if(kind==="firewall"){say("正在请求管理员权限放行防火墙…");'
        'var r=await fetch("/api/firewall",{method:"POST"});var d=null;try{d=await r.json();}catch(e){}'
        'if(!r.ok||(d&&d.ok===false)){done(false,"放行失败："+((d&&d.error)||("HTTP "+r.status)));return;}'
        'say("已弹出管理员确认窗口：请点「是」，等待放行完成…");'
        'for(var i=0;i<80;i++){await new Promise(function(res){setTimeout(res,1500);});'
        'var rd=null;try{var rr=await fetch("/api/firewall/result",{cache:"no-store"});rd=await rr.json();}catch(e){}'
        'if(rd&&rd.state==="ok"){'
        'var nc=null;try{var nr=await fetch("/api/netcheck",{cache:"no-store"});nc=await nr.json();}catch(e){}'
        'var row=null;try{var cs=(nc&&nc.checks)||[];for(var j=0;j<cs.length;j++){if(cs[j].name==="入站规则（当前程序）"){row=cs[j];break;}}}catch(e){}'
        'if(row&&row.ok===false){done(false,"放行脚本已执行，但自检仍未通过："+(row.summary||row.detail||"未知"));return;}'
        'done(true,"放行完成，正在刷新诊断…");setTimeout(function(){location.reload();},700);return;}'
        'if(rd&&rd.state==="fail"){done(false,"放行失败："+(rd.detail||"未知")+"；可右键以管理员运行 "+((d&&d.bat)||"防火墙脚本"));return;}'
        '}'
        'done(false,"等待管理员放行超时：请确认弹窗后点「重新生成」复查，或右键以管理员运行 "+((d&&d.bat)||"防火墙脚本"));return;}'
        'if(kind==="recover"){say("正在重开播放端…");'
        'var r2=await fetch("/api/audio/recover",{method:"POST"});var d2=await r2.json();'
        'if(d2&&d2.ok){done(true,"已重开 "+(d2.restarted||0)+" 路播放端，正在刷新诊断…");'
        'setTimeout(function(){location.reload();},900);return;}'
        'done(false,"恢复失败："+((d2&&d2.error)||"未知"));return;}'
        'done(false,"这个异常暂时没有可用的自动修复动作");'
        '}catch(e){done(false,"修复失败："+(e.message||e));}}'
        '(function(){'
        'var pending=null,pendingBtn=null;'
        'function target(btn){return document.getElementById(btn.getAttribute("data-target"));}'
        'function toggle(btn){var sec=target(btn);if(!sec)return;'
        'if(btn.classList.contains("abn")){say("此分区有异常，不能隐藏；双击可跳转到该分区",false);return;}'
        'var hidden=sec.classList.toggle("is-hidden");'
        'btn.classList.toggle("off",hidden);btn.setAttribute("aria-pressed",hidden?"false":"true");}'
        'function jump(btn){var sec=target(btn);if(!sec)return;'
        'sec.classList.remove("is-hidden");btn.classList.remove("off");'
        'btn.setAttribute("aria-pressed","true");'
        'try{sec.scrollIntoView({behavior:"smooth",block:"start"});}catch(e){sec.scrollIntoView();}'
        'sec.classList.remove("flash");void sec.offsetWidth;sec.classList.add("flash");'
        'setTimeout(function(){sec.classList.remove("flash");},1400);}'
        'Array.prototype.forEach.call(document.querySelectorAll(".toc-btn"),function(btn){'
        'btn.addEventListener("click",function(){'
        'if(pending){clearTimeout(pending);pending=null;pendingBtn=null;return;}'
        'pendingBtn=btn;'
        'pending=setTimeout(function(){pending=null;var b=pendingBtn;pendingBtn=null;if(b)toggle(b);},230);'
        '});'
        'btn.addEventListener("dblclick",function(ev){ev.preventDefault();'
        'if(pending){clearTimeout(pending);pending=null;pendingBtn=null;}'
        'jump(btn);});'
        '});'
        '})();'
        '</script>'
    ) % (
        summary,
        ('<div class="meta">%s</div>' % "".join(chips)) if chips else "",
        ('<div class="banners">%s</div>' % "".join(banners)) if banners else "",
        ('<nav class="toc">%s</nav>' % "".join(toc)) if toc else "",
        "".join(cards),
        esc(text),
    )
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>乐桥AUDIO MIXING 诊断</title>'
            '<script>if(location.search.indexOf("embed=1")>=0)document.documentElement.classList.add("embed")</script>'
            '<script src="/ui/kit.js"></script><style>' + css + '</style></head><body>'
            + body + '</body></html>')

class AudioMixingApi:
    """Thin logic layer; the HTTP handler only parses and serialises."""

    # ★ 2.54.37（用户第 3 条）：「我要报官」每点一次就重新打包诊断包；加时间判定防止连点反复触发，
    #   短时间内复用上次生成的诊断包（写入下载文件夹那份仍在且未过期时）。
    REPORT_REUSE_WINDOW_S = 60.0

    def __init__(self, node, *, web=None, on_routes_changed: Callable[..., None] | None = None,
                 restart_argv: list[str] | None = None) -> None:
        self.node = node
        self.web = web
        # ★ 2.46.29：设置请求会对 config 做整表读改写（尤其 channel_muted /
        #   smart_link）。HTTP 服务是多线程的，并发点两张设备卡曾互相覆盖，
        #   8 个并发静音更新最终一条都不剩。所有 set_settings 串行执行。
        self._settings_lock = threading.RLock()
        # ★ 2026-12-19「我要报官」：记住刚生成的诊断包路径，供「打开文件位置」按钮使用（不接受前端传路径）。
        self._last_report_path = ""
        # ★ 2.54.37：报官防连点——记录上次生成时间与完整结果，窗口内直接复用。
        self._last_report_at = 0.0
        self._last_report_result: dict[str, Any] | None = None
        self._report_lock = threading.RLock()
        # ★ 2.46.29：端口保存后运行中的 config 会恢复旧值，但磁盘上是等待重启的
        #   新值。普通设置保存必须继续写待重启值，否则一次无关的频道/音量修改就会
        #   把新端口覆盖回旧值。None 表示当前没有待重启差异。
        self._pending_ports: dict[str, int] | None = None
        # Config.save() 的其他调用点（手机音源、蓝牙等）也必须保留待重启端口。
        setattr(node.config, "_pending_ports", None)
        self.on_routes_changed = on_routes_changed
        # ★ 2026-11-01 用户：「修改端口号后自动重启」。
        #   这里存的是**重启时该带的命令行参数**：
        #     · 桌面形态（启动器）→ []（启动器自己读配置、开面板）
        #     · exe serve          → ["serve", "--host", ...]（去掉端口参数，改读新配置）
        #     · 单元测试 / 双节点自检 → None（绝不允许自动重启，否则会把测试进程杀掉）
        self.restart_argv = None if restart_argv is None else [str(x) for x in restart_argv]
        # ★ 2026-12-19 用户方案：高版本电脑自动把安装包给低版本；低版本收到后在版本号处
        #   提示、由用户手动确认安装。package_provider 让高版本直接把当前 exe 作为安装包。
        self.update_manager = updater.UpdateManager(
            node, package_provider=self._frozen_exe_path,
            phone_apk_provider=lambda: apk_path())
        self._update_exit_scheduled = False

    # -- GET ---------------------------------------------------------------
    def theme(self) -> dict[str, Any]:
        """当前电脑主题（手机连接后按它跟随）；带 ts（最后一次改主题的时间）。"""
        raw = getattr(self.node.config, "theme", None)
        if not raw:
            return {"theme": {}}
        out = normalize_theme(raw)
        try:
            out["ts"] = int(raw.get("ts") or 0) if isinstance(raw, dict) else 0
        except (TypeError, ValueError):
            out["ts"] = 0
        return {"theme": out}

    def set_theme(self, payload: dict[str, Any]) -> dict[str, Any]:
        """控制台页面把当前主题同步上来（保存进配置，随后随信标发给手机）。

        ★ 2.54.4：多电脑主题同步 —— 主题真的变了才刷新 ts（毫秒），没变保留原 ts，
        手机/别的电脑按「最后一次主题颜色设置」的 ts 决定跟随谁。
        """
        theme = normalize_theme(payload)
        raw_old = getattr(self.node.config, "theme", None)
        old_ts = 0
        old_norm: dict[str, Any] = {}
        if isinstance(raw_old, dict) and raw_old:
            try:
                old_ts = int(raw_old.get("ts") or 0)
            except (TypeError, ValueError):
                old_ts = 0
            old_norm = normalize_theme(raw_old)
        ts = old_ts
        if theme != old_norm:
            ts = max(int(time.time() * 1000), old_ts + 1)
        theme["ts"] = ts
        self.node.config.theme = theme
        try:
            self.node.config.save()
        except OSError as exc:
            raise ApiError("保存主题失败：%s" % exc, 500)
        return {"ok": True, "theme": theme}

    # -- 自动化（★ 2026-12-19）--------------------------------------------
    def automations(self, with_devices: bool = True) -> dict[str, Any]:
        """自动化规则 + 一级/二级卡片选项 + 最近执行记录 + 当前真实可选设备卡片。"""
        node = self.node
        rules = automation.normalize_rules(getattr(node.config, "automations", None) or [])
        empty_devices = {"bt": [], "p2p": [], "broadcast": [], "zones": [],
                         "multi": {"outputs": [], "sources": []}}
        try:
            devices = (node.automation_live_devices(
                need_bt=True, need_p2p=True, need_broadcast=True, need_multi=True, need_zone=True)
                if with_devices else dict(empty_devices))
        except Exception:
            devices = dict(empty_devices)
        try:
            runs = node.automation_runs()
        except Exception:
            runs = []
        try:
            shortcuts = node.automation_shortcut_states()
        except Exception:
            shortcuts = {"shortcut1": False, "shortcut2": False, "shortcut3": False}
        return {"automations": rules, "choices": automation.choices(),
                "runs": runs, "devices": devices, "shortcuts": shortcuts}

    def set_automations(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw = payload.get("automations")
        if raw is None:
            raw = []
        try:
            # ★ 2026-12-19：保存前校验每张设备卡片都必须是当前真实已连接/在线的设备。
            rules = self.node.validate_automation_targets(raw)
        except ValueError as exc:
            raise ApiError(str(exc), 400)
        self.node.config.automations = rules
        try:
            self.node.config.save(strict=True)
        except OSError as exc:
            raise ApiError("保存自动化失败：%s" % exc, 500)
        # ★ 2.53：保存后让 WiFi 环境触发器立刻按当前连接状态重新求值（新规则马上生效）。
        try:
            self.node._env_wifi_last = None
            self.node._env_wifi_poll_at = 0.0
        except Exception:
            pass
        self.node.note("自动化已保存（%d 条）" % len(rules))
        out = self.automations()
        out["ok"] = True
        return out

    def run_automations(self, payload: dict[str, Any]) -> dict[str, Any]:
        trigger = str(payload.get("trigger") or "").strip().lower()
        if trigger not in ("startup", "shortcut1", "shortcut2", "shortcut3"):
            raise ApiError("trigger 只能是 startup / shortcut1 / shortcut2 / shortcut3", 400)
        try:
            return self.node.run_automations(trigger, wait=False)
        except ValueError as exc:
            raise ApiError(str(exc), 400)

    def share_automation_to_phone(self, payload: dict[str, Any]) -> dict[str, Any]:
        """把电脑端编辑好的一条自动化复制给在线手机（★ 2.54.17，用户第 7 条）。"""
        node = self.node
        rule_id = str(payload.get("rule_id") or "").strip()
        rules = automation.normalize_rules(getattr(node.config, "automations", None) or [])
        rule = next((r for r in rules if str(r.get("id") or "") == rule_id), None)
        if rule is None:
            raise ApiError("找不到这条自动化（可能已被删除）", 404)
        phone_rule = automation.to_phone_rule(rule)
        if phone_rule is None:
            raise ApiError("这条自动化没有手机端能执行的步骤；手机支持：启动/WiFi 触发 + 点对点/广播/域动作", 400)
        node_id = str(payload.get("node_id") or "").strip()
        host = str(payload.get("host") or "").strip()
        peer = None
        try:
            registry = getattr(node, "registry", None)
            if registry is not None:
                peer = registry.get(node_id) if node_id else None
                if peer is None and host:
                    peer = registry.resolve(host)
        except Exception:
            peer = None
        online = getattr(peer, "online", True)
        if callable(online):
            online = online()
        if peer is None or not bool(online):
            raise ApiError("目标手机不在线", 404)
        try:
            platform = str(getattr(peer, "platform", "") or "").lower()
            if not platform.startswith("android"):
                raise ApiError("目标不是手机端（只能复制给手机）", 400)
            target_id = str(getattr(peer, "node_id", "") or node_id)
            target_host = str(getattr(peer, "host", "") or host)
            target_name = str(getattr(peer, "name", "") or target_id or "手机")
            audio_port = int(getattr(peer, "audio_port", 0) or proto.PORT_AUDIO)
            share_id = uuid.uuid4().hex[:16]
            # ★ 2.54.34：带目标 node_id（to）与 share_id/from_port —— 手机校验目标、单播回执、重试去重。
            body = {
                "t": "automation_share",
                "share_id": share_id,
                "to": target_id,
                "from": str(getattr(node, "node_id", "") or ""),
                "from_name": str(getattr(node, "name", "") or "电脑"),
                "from_port": int(getattr(node.config, "discovery_port", 0)
                                 or proto.PORT_DISCOVERY),
                "ts": int(time.time() * 1000),
                "rules": [phone_rule],
            }
            node.start_automation_share(share_id, target_id, target_name, target_host,
                                        audio_port, body, str(rule.get("name") or ""))
            try:
                node.note("已向手机「%s」发送自动化「%s」，等待手机确认"
                          % (target_name, rule.get("name") or rule_id))
            except Exception:
                pass
            return {"ok": True, "sent": True, "rules": 1, "share_id": share_id,
                    "target": target_name,
                    "skipped_steps": max(0, len(rule.get("steps") or [])
                                         - len(phone_rule.get("steps") or []))}
        except ApiError:
            raise
        except Exception as exc:
            raise ApiError("发送失败：%s" % exc, 500)

    def automation_share_status(self, payload: dict[str, Any]) -> dict[str, Any]:
        """★ 2.54.34：查询发到手机的自动化是否已被接收（手机回执自动化分享结果）。"""
        share_id = str(payload.get("share_id") or "").strip()
        if not share_id:
            raise ApiError("缺少 share_id", 400)
        return self.node.automation_share_status(share_id)

    def page_rev(self) -> str:
        """A fingerprint of the page being served right now.

        The panel is long-lived: a tab left open keeps running the JavaScript it loaded,
        so a fix could be invisible for hours with nothing on screen to say why. Each
        status response carries this, and the page reloads itself when it changes.
        """
        cached = getattr(self, "_page_rev_cache", None)
        if cached is not None:
            return cached
        try:
            # ★ 2.52.17：页面字符串在进程内是同一份，指纹只算一次即可；
            #   原来每次 /api/status（面板每 800ms 一次）都对 28 万字符做一次 sha1。
            cached = hashlib.sha1(index_html().encode("utf-8")).hexdigest()[:10]
        except Exception:
            cached = ""
        self._page_rev_cache = cached
        return cached

    def status(self) -> dict[str, Any]:
        data = self.node.status()
        # ★ 2.46.12：手机网页版听众的默认档位与真实格式（采样率/声道/码率）。
        listen_q = normalize_listen_quality(
            getattr(self.node.config, "listen_quality", DEFAULT_LISTEN_QUALITY))
        data["listen_quality"] = {"local": listen_q, "format": listen_format(listen_q)}
        # ★ 2026-11-01：启动器要靠它区分"自己人"和同端口的同类软件。
        data["app"] = "audiomixing"
        data["page_rev"] = self.page_rev()
        # 版本号 + 构建时间必须每次刷新都带上：用户上次就是拿一个 7 小时前的旧 exe
        # 测了一整天，而面板上没有任何地方能让他发现这件事。
        data["build"] = self.build_info()
        # ★ 2026-12-19 修：顶部快捷键高亮必须与实际启停一致 —— 每次轮询都带上真实状态，
        #   前端据此同步（异步蓝牙失败回滚 / 另一个标签页点击也能立即反映）。
        try:
            data["shortcuts"] = self.node.automation_shortcut_states()
        except Exception:
            data["shortcuts"] = {"shortcut1": False, "shortcut2": False, "shortcut3": False}
        web = getattr(self, "web", None)
        raw = getattr(web, "raw", None) if web is not None else None
        data["raw_audio"] = raw.stats() if raw is not None else {
            "port": 0, "error": "未启动", "clients": 0, "bytes_in": 0}
        return data

    # -- 版本可见性 --------------------------------------------------------
    @staticmethod
    def _version_tuple(text: str) -> tuple[int, ...]:
        """"1.9" / "v1.9" / "乐桥AUDIO MIXING v1.9.exe" → (1, 9)。解析不出来就是空元组。"""
        import re

        found = re.search(r"(\d+(?:\.\d+)*)", str(text or ""))
        if not found:
            return ()
        try:
            return tuple(int(x) for x in found.group(1).split("."))
        except ValueError:
            return ()

    @staticmethod
    def _is_frozen() -> bool:
        """现在是打包后的 exe 还是源码在跑（Nuitka 不设 sys.frozen，所以两个都看）。

        口径必须只有这一处：诊断报告和面板都调它。曾经诊断报告自己写
        `getattr(sys, "frozen", False)`，结果跑的是 exe、报告里却写「源码运行」，
        和同一份报告上方的「版本 exe」自相矛盾（2026-10-14 实测）。
        """
        return bool(globals().get("__compiled__")) or bool(getattr(sys, "frozen", False))

    @staticmethod
    def _frozen_exe_path() -> Path | None:
        """打包后，用户双击的那个 exe 到底在哪（找不到返回 None）。

        Nuitka onefile 实测形态：``sys.executable`` 指向解包出来的临时
        ``...\\Temp\\onefile_<pid>_...\\python.exe``，**不是**那个 exe；
        于是对它取 mtime 会失败（异常被吞掉 → 面板显示「构建于 未知」）。
        真正的位置按可靠度排序：

          __compiled__.original_argv0  onefile 原始的 argv[0]，就是那个 exe
          __compiled__.containing_dir  onedir/standalone：exe 所在目录
          sys.argv[0] / sys.executable 兜底（onedir 时 sys.executable 就是它）

        注意：这几个候选可能指向不存在的路径（如上面那个临时 python.exe），
        所以逐个 is_file() 试，第一个真实存在的才算数。
        """
        candidates: list[str] = []
        comp = globals().get("__compiled__")
        if comp is not None:
            for attr in ("original_argv0", "containing_dir"):
                try:
                    value = getattr(comp, attr, None)
                except Exception:
                    continue
                if value:
                    candidates.append(str(value))
        try:
            candidates.append(str(sys.argv[0] or ""))
        except Exception:
            pass
        candidates.append(str(getattr(sys, "executable", "") or ""))

        for raw in candidates:
            if not raw:
                continue
            try:
                p = Path(raw).resolve()
            except (OSError, ValueError):
                continue
            if p.is_file():
                return p
        return None

    def build_info(self) -> dict[str, Any]:
        """当前跑的是哪个版本、什么时候编出来的、旁边有没有更新的版本。

        用户的真实现场：桌面上摆着 v1.2/v1.3/v1.4 三个 exe，他双击的是 v1.2
        （比当时的代码早 7 个小时），于是所有修复都不在他测的那个程序里 ——
        而面板上没有任何地方写着版本。这条必须显眼。
        """
        from . import __version__, __build_time__

        frozen = self._is_frozen()
        if frozen:
            # sys.executable 在 Nuitka onefile 下指向解包出来的临时 python.exe，
            # 不是那个 exe —— 必须另找（见 _frozen_exe_path 的说明）。
            real = self._frozen_exe_path()
            path = real if real is not None else Path(sys.executable)
            channel = "exe"
        else:
            path = Path(__file__).resolve().parent / "__init__.py"
            channel = "源码"
        # 打包时写死的时间优先：exe 复制到桌面后文件时间会变，构建时间不该跟着变。
        # 拿不到（源码运行 / 老包）才退回看文件时间。
        build_time = __build_time__ if (frozen and __build_time__) else ""
        if not build_time:
            try:
                build_time = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
            except OSError:
                pass
        running = self._version_tuple(__version__)

        # 旁边有没有更新的版本：桌面 + 当前程序所在目录。
        # 只认 "Audio Mixing v<数字>.exe" 这个命名（交付规则就是这么命名的）。
        import re

        newer: dict[str, Any] | None = None
        dirs: list[Path] = []
        try:
            dirs.append(path.resolve().parent)
        except OSError:
            pass
        desktop = os.path.join(os.environ.get("USERPROFILE") or os.path.expanduser("~"), "Desktop")
        if os.path.isdir(desktop):
            dirs.append(Path(desktop))
        pattern = re.compile(r"Audio\s*Mixing\s*v(\d+(?:\.\d+)*)\.exe$", re.IGNORECASE)
        seen: set[str] = set()
        for folder in dirs:
            try:
                entries = list(folder.glob("*.exe"))
            except OSError:
                continue
            for item in entries:
                found = pattern.search(item.name)
                if not found:
                    continue
                version = self._version_tuple(found.group(1))
                if version <= running:
                    continue
                try:
                    if frozen and item.resolve() == path.resolve():
                        continue           # 就是现在跑的这个，别自己提醒自己
                except OSError:
                    pass
                key = str(item).lower()
                if key in seen:
                    continue
                seen.add(key)
                if newer is None or version > self._version_tuple(newer["version"]):
                    newer = {
                        "name": item.name,
                        "version": found.group(1),
                        "path": str(item),
                        "size_mb": round(item.stat().st_size / 1048576.0, 1),
                        "built_at": datetime.fromtimestamp(item.stat().st_mtime).strftime("%Y-%m-%d %H:%M"),
                    }
        text = "乐桥AUDIO MIXING v%s · %s · 构建于 %s" % (__version__, channel, build_time or "未知")
        update = {}
        try:
            mgr = getattr(self, "update_manager", None)
            if mgr is not None:
                update = mgr.status()
        except Exception:
            update = {}
        return {
            "version": __version__,
            "channel": channel,
            "build_time": build_time,
            "path": str(path),
            "text": text,
            "newer": newer,
            "update": update,
        }

    # -- 局域网自动更新（★ 2026-12-19）-------------------------------------
    def update_manifest(self) -> dict[str, Any]:
        """高版本电脑提供给低版本电脑的更新清单（只读，不含本机路径）。"""
        mgr = getattr(self, "update_manager", None)
        if mgr is None:
            return {"ok": False, "package_ready": False, "error": "更新管理器未初始化"}
        return mgr.manifest()

    def update_package_path(self) -> Path | None:
        mgr = getattr(self, "update_manager", None)
        return mgr.serving_package_path() if mgr is not None else None

    def update_apk_path(self) -> Path | None:
        """★ 2026-12-19：提供给手机（和缓存新版的其它电脑）的 APK 路径。"""
        mgr = getattr(self, "update_manager", None)
        return mgr.serving_apk_path() if mgr is not None else None

    def update_phone_apk_info(self) -> dict[str, Any]:
        mgr = getattr(self, "update_manager", None)
        return mgr.phone_apk_info() if mgr is not None else {"ok": False, "package_ready": False}

    def update_status(self) -> dict[str, Any]:
        mgr = getattr(self, "update_manager", None)
        return mgr.status() if mgr is not None else {"state": "idle", "available": False}

    def _schedule_update_exit(self) -> None:
        """更新助手已启动：让这次 HTTP 响应发完，然后退出，让助手替换 exe 并重启。"""
        if self._update_exit_scheduled:
            return
        self._update_exit_scheduled = True

        def exit_soon() -> None:
            time.sleep(1.0)
            os._exit(0)

        threading.Thread(target=exit_soon, name="audiomixing-update-exit", daemon=True).start()

    def install_update(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """用户在版本号区域点「确认安装并重启」后调用：校验并启动独立更新助手。"""
        mgr = getattr(self, "update_manager", None)
        if mgr is None:
            return {"ok": False, "error": "更新管理器未初始化"}
        if mgr.pending() is None:
            raise ApiError("还没有收到更新包，请等待局域网里的高版本设备传过来", 400)
        if sys.platform != "win32":
            return {"ok": False, "error": "自动安装只支持 Windows 电脑"}
        if not self._is_frozen():
            return {"ok": False, "error": "当前是源码运行，不能自动替换程序；请手动安装更新包"}
        target = self._frozen_exe_path()
        if target is None or not target.is_file():
            return {"ok": False, "error": "找不到当前程序 exe 的位置，无法自动替换"}
        args: list[str] = []
        if self.restart_argv:
            args = self._strip_port_args(list(self.restart_argv))
            if args and args[0] != "serve":
                args = []
        out = mgr.install_pending(target_exe=target, pid=os.getpid(),
                                  relaunch_args=args, cwd=str(target.parent))
        if out.get("ok"):
            self._schedule_update_exit()
        return out

    def guide(self) -> dict[str, Any]:
        """「🚀 快速上手」四步自检：每步给结论 + 一键修。

        用户的五个真实失败没有一个是代码算错，全是"没人告诉你怎么配"。
        所以这里不引入任何新判定：结论全部复用引擎里已有的口径
        （capture_state / channel_sources_report / peers / test-tone）。
        """
        node = self.node
        st = self.status()
        channel = st.get("channel") or {}
        cap = node.capture_state()
        local = st.get("local") or {}
        steps: list[dict[str, Any]] = []

        # ---- 第 1 步：电脑能采到声音吗？ ----
        live = [s for s in cap["sources"] if s["state"] == "ok"]
        stalled = cap["stalled"]
        candidates = cap["candidates"]
        actions: list[dict[str, Any]] = []
        if live:
            worst_age = max((s.get("last_data_age_s") or 0.0) for s in live)
            text = "电脑能采到声音：%s ✓" % "、".join(s["name"] for s in live)
            detail = ""
            # 有数据 ≠ 有声音：真声卡的环回在没人放声音时也会一直给静音块。
            # 所以再报一句电平，用户才知道"现在到底有没有声音在走这条路"。
            playing = bool(local.get("enabled")) and not local.get("error") \
                and int(local.get("frames") or 0) > 0
            if playing and not float(local.get("peak") or 0.0):
                detail = ("不过现在是静音：如果电脑正在放歌/视频，说明声音从另一块设备出来了 —— "
                          "在「广播」页的音源里换成正在出声的那一块。")
            steps.append({"id": "capture", "n": 1, "title": "电脑能采到声音吗？",
                          "state": "ok", "text": text, "detail": detail, "actions": []})
        elif stalled:
            worst = max(stalled, key=lambda s: float(s.get("last_data_age_s") or 999.0))
            text = ("采不到声音：「%s」%s。" % (worst["name"], worst.get("reason") or "现在没有数据")
                    + "换一块真有声音的设备就行。")
            actions.append({"label": "🔧 一键换到有声音的设备", "api": "/api/guide/fix",
                            "payload": {"action": "fix_broadcast"}, "kind": "primary"})
            for cand in candidates[:6]:
                alive = cand.get("alive")
                mark = ("有数据 ✓" if alive is True else
                        ("没数据 ✗" if alive is False else "未验证"))
                actions.append({"label": "换成 %s（%s）" % (cand["device"], mark),
                                "api": "/api/guide/fix",
                                "payload": {"action": "switch_capture", "device": cand["device"]},
                                "kind": "ghost"})
            if any(c.get("alive") is None for c in candidates):
                actions.insert(1, {"label": "先验一下候选设备（每块 2 秒）",
                                   "api": "/api/guide/fix",
                                   "payload": {"action": "probe_all"}, "kind": "ghost"})
            steps.append({"id": "capture", "n": 1, "title": "电脑能采到声音吗？",
                          "state": "bad", "text": text,
                          "detail": "不想挑就点第一个按钮，会自动换到有声音的那块并重新检查。",
                          "actions": actions})
        else:
            # 没在采集：分开说"还没打开"和"开了但设备还没起来"，否则用户会以为是自己没开。
            wanted = []
            if channel.get("broadcast"):
                wanted.append("广播")
            if local.get("enabled"):
                wanted.append("本机广播监听")
            if wanted:
                sw = cap.get("switch") or {}
                if sw and float(sw.get("age_s") or 9999) < 20:
                    # 刚刚自动换过设备：这时候"还没起来"是正常的，直接说清发生了什么。
                    text = ("刚自动把音源从「%s」换成了「%s」，正在重新开始采集 —— "
                            "等两秒点「重新检查」。" % (
                                sw.get("from") or "?", sw.get("to") or "?"))
                    detail = "这次切换已经记进配置，下次不会再走那块没声音的设备。"
                else:
                    text = ("「%s」开着，但声音还没采到 —— 等两秒点「重新检查」；"
                            "一直这样就点亮下面按钮修一下。" % "、".join(wanted))
                    detail = ""
            else:
                text = "还没开始采声音 —— 点下面按钮就会打开广播并开始采集电脑声音。"
                detail = ""
            steps.append({"id": "capture", "n": 1, "title": "电脑能采到声音吗？",
                          "state": "warn", "text": text, "detail": detail,
                          "actions": [{"label": "打开广播并开始采集", "api": "/api/guide/fix",
                                       "payload": {"action": "fix_broadcast"}, "kind": "primary"}]})

        # ---- 第 2 步：声音发得出去吗？ ----
        name = str((st.get("node") or {}).get("name") or "本机")
        warnings = [w for w in (channel.get("warnings") or []) if w.get("scope") != "capture"]
        if not channel.get("broadcast"):
            steps.append({"id": "send", "n": 2, "title": "声音发给手机了吗？", "state": "bad",
                          "text": "电脑还没开始广播 —— 手机听不到电脑的声音。",
                          "detail": "", "actions": [{"label": "一键打开广播", "api": "/api/guide/fix",
                                                     "payload": {"action": "fix_broadcast"},
                                                     "kind": "primary"}]})
        elif channel.get("will_send"):
            who = "、".join(channel.get("live") or []) or "?"
            if int(channel.get("receivers") or 0):
                steps.append({"id": "send", "n": 2, "title": "声音发给手机了吗？", "state": "ok",
                              "text": "电脑声音正在广播（采的是「%s」），有 %d 台设备在线能收到 ✓"
                                      % (who, int(channel.get("receivers") or 0)),
                              "detail": "", "actions": []})
            else:
                steps.append({"id": "send", "n": 2, "title": "声音发给手机了吗？", "state": "warn",
                              "text": "电脑声音已经准备好了，但现在没看到手机在线 —— 看第 3 步。",
                              "detail": "手机上点「📻 听广播」就能收到电脑的声音。",
                              "actions": []})
        elif not int(channel.get("receivers") or 0) and channel.get("live"):
            steps.append({"id": "send", "n": 2, "title": "声音发给手机了吗？", "state": "bad",
                          "text": "还没有手机在线，声音暂时没处可发。",
                          "detail": "先看第 3 步：让手机和电脑互相看得见。",
                          "actions": []})
        else:
            # 注意优先级：没有音源比"没有听众"更根本，先说这一条。
            # 原因只取"音源本身"的那些（接收端 0 台是另一件事，放在补充说明里）。
            broken = [e for e in (channel.get("sources") or [])
                      if not e.get("is_local") or e.get("excluded")
                      or e.get("state") in ("stalled", "no_data")]
            if broken:
                reasons = "；".join("「%s」%s" % (e.get("name"), e.get("reason") or "现在不可用")
                                   for e in broken)
            elif not (channel.get("live") or []):
                reasons = "现在选的音源没有声音（采集设备可能还没起来）"
            else:
                reasons = "现在选的音源一个都用不了"
            detail = "点下面的按钮：自动清掉用不了的音源、换成电脑默认声卡并打开广播。"
            if not int(channel.get("receivers") or 0):
                detail += "另外现在还没有手机在线（看第 3 步）。"
            steps.append({"id": "send", "n": 2, "title": "声音发给手机了吗？", "state": "bad",
                          "text": "广播没有音源，一个字节都不会发。" + reasons,
                          "detail": detail,
                          "actions": [{"label": "🔧 一键修广播", "api": "/api/guide/fix",
                                       "payload": {"action": "fix_broadcast"}, "kind": "primary"}]})

        # ---- 第 3 步：局域网里能看到别的设备吗？ ----
        peers = [p for p in (st.get("peers") or [])
                 if p.get("online") and not p.get("local") and p.get("node_id") != (st.get("node") or {}).get("id")]
        if peers:
            steps.append({"id": "lan", "n": 3, "title": "能看到手机吗？", "state": "ok",
                          "text": "已经看到 %d 台设备：%s ✓" % (
                              len(peers),
                              "、".join("%s（%s）" % (p.get("name"), p.get("host")) for p in peers[:6])),
                          "detail": "", "actions": []})
        else:
            steps.append({
                "id": "lan", "n": 3, "title": "能看到手机吗？", "state": "bad",
                "text": "还没看到手机 —— 检查这 3 点：① 手机和电脑连同一个 Wi-Fi；② 手机打开乐桥 App；③ 电脑防火墙放行。",
                "detail": ("如果手机只是开了网页，那不算一台设备，要打开 App。"
                           "还是看不到就点下面「防火墙自检」，按提示放行。"),
                "actions": [
                    {"label": "🧱 检查防火墙（约 5 秒）", "api": "/api/netcheck", "kind": "ghost"},
                    {"label": "放行并清理旧规则（需管理员）", "api": "/api/firewall", "kind": "ghost"},
                ]})

        # ---- 第 4 步：放一段测试音，让人耳确认 ----
        # 优先放到"广播正在采、而且确实有数据"的那块设备上 —— 只有放给它，
        # 走 UDP 广播的手机才听得到。那块设备采不到声音时退回到本机默认输出：
        # 至少用户自己的耳朵和网页听众（tap）能听到，能确认播放这一半是好的。
        tone_device = ""
        for item in (channel.get("live") or []):
            try:
                if node._selector_is_loopback(item):
                    tone_device = item
                    break
            except Exception:
                continue
        payload: dict[str, Any] = {"seconds": 2, "freq": 440}
        if tone_device:
            payload["device"] = tone_device
        where = ("从「%s」采出去" % tone_device) if tone_device else "走本机默认输出"
        url = self.phone_listen_url()
        steps.append({
            "id": "tone", "n": 4, "title": "听一下测试音", "state": "manual",
            "text": "点一下播放 2 秒测试音，手机或耳机里能听到就说明整条链路通了。",
            "detail": ("手机上点「📻 听广播」；不想装 App 就用手机浏览器打开 %s 也能听。"
                       "没听到就回第 1 步看电脑有没有采到声音。" % (url or "面板上的网址 + /listen")),
            "actions": [{"label": "🔔 播放测试音（2 秒）", "api": "/api/test-tone",
                         "payload": payload, "kind": "primary"}]})

        # 前 3 步全绿才算"可以用了"；第 4 步是让人耳确认，不参与自动判定。
        problems = [s for s in steps[:3] if s["state"] != "ok"]
        ready = not problems
        if ready:
            summary = ("可以用了 ✓ 手机上点「📻 听广播」，或点「🎧 收听 %s」。" % name)
        else:
            summary = ("还有 %d 步没过 —— 点对应的按钮修一下，再点「重新检查」。" % len(problems))
        return {
            "steps": steps,
            "summary": summary,
            "ready": ready,
            "build": st.get("build") or {},
            "capture": cap,
            "channel": {k: channel.get(k) for k in
                        ("broadcast", "will_send", "live", "effective", "receivers", "missing")},
        }

    def phone_listen_url(self) -> str:
        """手机浏览器能直接打开、用来听声音的地址。

        ★ 2026-10-26：原来取的是 `lan_report()` 里**第一块网卡**，在这台机器上
          拿到的是虚拟网卡（172.18.x.x，WSL/Hyper-V），手机根本连不上。
          改为复用 `_lan_host()` 的排序口径：优先 192.168 / 10 网段，跳过
          127 / 169.254，和二维码、面板上显示的地址保持一致。
        """
        try:
            host = _lan_host(self)
        except Exception:
            host = ""
        if not host:
            return ""
        return "http://%s/listen" % host

    def guide_fix(self, payload: dict[str, Any]) -> dict[str, Any]:
        """向导里的"一键修"。只做用户点的那一件事，做完把改了什么原样回报。"""
        action = str(payload.get("action") or "")
        node = self.node
        if action == "switch_capture":
            device = str(payload.get("device") or "").strip()
            if not device:
                raise ApiError("没有指定要换成哪一块设备")
            result = node.switch_capture(device, why="在「快速上手」里点的「换成这块设备」")
            note = "已把音源换成「%s」。" % device
            if result.get("switch", {}).get("from"):
                note = "已从「%s」换成「%s」。" % (result["switch"]["from"], device)
            return {"ok": True, "note": note, "switch": result.get("switch"),
                    "sources": result.get("sources")}
        if action == "probe":
            device = str(payload.get("device") or "").strip()
            if not device:
                raise ApiError("没有指定要试采哪一块设备")
            started = node.probe_capture_async(device)
            return {"ok": True, "started": bool(started),
                    "note": ("正在试采「%s」，约 2 秒后看结果。" % device) if started
                            else "已经有一块设备在试采了，等一下再看。"}
        if action == "probe_all":
            result = node.probe_candidates_async()
            return {"ok": True, "started": bool(result.get("started")),
                    "devices": result.get("devices") or [],
                    "note": result.get("note") or ""}
        if action == "fix_broadcast":
            result = node.auto_fix_channel()
            return {"ok": True, "note": result.get("note") or "已修好",
                    "changed": result.get("changed"), "picked": result.get("picked"),
                    "dropped": result.get("dropped")}
        raise ApiError("不认识的修复动作: %s" % action)

    def peers(self) -> dict[str, Any]:
        node = self.node
        report = disc.lan_report()
        return {
            "self": {
                "id": node.node_id,
                "short_id": disc.short_id(node.node_id),
                "name": node.name,
                # ★ 2026-11-03（Q1）：原来直接取 interfaces[0]，在这台机器上取到的是
                #   Hyper-V 默认交换机的 172.26.192.1，面板和手机都以为本机在 172.26 网段。
                #   _best_local_address() 会先找"和已知对端同网段"的地址，再退回物理网卡排序。
                "host": _best_local_address(node, report),
                "audio_port": node.config.audio_port,
                "broadcast_port": node.config.broadcast_port,
                "web_port": node.config.web_port,
                "sources": node.source_list(),
                "sinks": node.sink_list(),
            },
            "peers": self._peers_with_smart(node),
            "network": _network_payload(node, report),
            # ★ v2.27：关系图人工合并（蓝牙↔局域网）也随设备列表下发，
            #   面板刷新时不用再多打一次 /api/config。
            "identity_merges": list(getattr(node.config, "identity_merges", None) or []),
            "relation_merges": list(getattr(node.config, "relation_merges", None) or []),
        }

    def _peers_with_smart(self, node) -> list[dict[str, Any]]:
        """设备列表 + 本机「智连」的**实况**（2026-11-01 用户：「智连不是真实反馈」）。

        以前卡片只读 `config.smart_link`（名单本身），引擎到底有没有替它建收听路由
        完全看不出来：按钮亮着、实际什么都没发生。这里把三件事一起给页面：
          · `smart_on`      本机给这台设备开没开「智连」（引擎口径）
          · `smart_auto`    现在是否真的有一条**替它自动建的**收听路由（引擎实况）
          · `smart_blocked` 它想听本机、但本机没开智连 → 已拦下不给声音
        """
        try:
            peers = list(node.registry.snapshot() or [])
        except Exception:
            peers = []
        # ★ 2026-11-06（UI 残留）：本机的信标会从本机网卡绕回来（local=True），
        #   以前原样下发，面板「局域网里的设备」里就多出一张标着「本机」的卡。
        #   这里在服务端先剔一遍；页面的 renderDeviceCards 也剔一遍（双保险）。
        #   本机身份包括 node_id、device_id、instance_id、全部历史别名和本机地址。
        self_ids = _self_identity_keys(node)

        # 离线卡片超时回收（第 2 条）：只影响"面板上显示哪些卡"，
        # 注册表里的记录仍保留到 PEER_PRUNE_TTL_S，供路由告警与解析使用。
        peers = [p for p in peers
                 if not _peer_is_self(p, self_ids)
                 and (p.get("manual") or float(p.get("age_s") or 0.0) <= PEER_CARD_TTL_S)]
        auto: dict[str, dict[str, Any]] = {}
        try:
            for item in (node.auto_listen_state().get("items") or []):
                auto[str(item.get("node_id") or "")] = item
        except Exception:
            auto = {}
        blocked: dict[str, dict[str, Any]] = {}
        try:
            for item in (getattr(node, "_senders_blocked", {}) or {}).values():
                if item.get("smart_blocked"):
                    blocked[str(item.get("node_id") or "")] = item
        except Exception:
            blocked = {}
        # ★ 2026-11-04（第 5 条）：最近一次挂断（双判据）的信息按 node_id 索引。
        #   卡片据此把"✓ 收听中"换成"已挂断 · 待命"，并显示 audio/heartbeat 两个数。
        hangs: dict[str, dict[str, Any]] = {}
        try:
            for item in (node.auto_listen_state().get("hangs") or []):
                hangs[str(item.get("node_id") or "")] = item
        except Exception:
            hangs = {}
        for item in peers:
            node_id = str(item.get("node_id") or "")
            name = str(item.get("name") or "")
            try:
                item["smart_on"] = bool(node.smart_link_allows(node_id, name))
            except Exception:
                item["smart_on"] = False
            info = auto.get(node_id) or hangs.get(node_id) or {}
            item["smart_auto"] = bool(info.get("active"))
            item["smart_blocked"] = node_id in blocked
            item["listen_audio_s"] = info.get("audio_silence_s")
            item["listen_heartbeat_s"] = info.get("heartbeat_s")
            item["listen_hung"] = hangs.get(node_id)
        return peers

    def network(self) -> dict[str, Any]:
        return disc.lan_report()

    def routes(self) -> dict[str, Any]:
        # ★ 2026-11-04（第 10 条）：这里必须走 `routes_json()`。
        #   面板的关系图读的就是这个接口，原来直接回 `node.routes`（原始配置，没有 stale 位），
        #   前端那句 `if (r.stale) return` 永远不成立 —— 幽灵节点和虚线于是一直画在图上。
        return {"routes": self.node.routes_json()}

    def purge_stale_routes(self) -> dict[str, Any]:
        """「清理失效路由」：只删已经被标失效的条目（端点长时间不存在）。"""
        return self.node.purge_stale_routes()

    def devices(self) -> dict[str, Any]:
        # ★ 2.46.11：这里**不能** force=True。主面板每 800ms 调一次本接口，
        #   强制枚举会反复打开所有 WASAPI 端点（包括蓝牙 A2DP）读混音格式，
        #   用户听到的就是蓝牙音频一卡一卡。设备表 4 秒内复用缓存完全够用；
        #   真正要"刷新设备"的按钮走 /api/multiout?refresh=1（显式强制）。
        self.node.refresh_devices(force=False)
        return {
            "sources": self.node.source_list(),
            "sinks": self.node.sink_list(),
            "all": [d.to_json() for d in self.node.devices],
        }

    def netcheck(self) -> dict[str, Any]:
        """把和"连不通"有关的本机情况一次说清楚。

        为什么要这个东西：连不通的现象有好几种（防火墙挡入站、网络被判成公用、
        程序路径变了导致旧规则失效、没有放行 UDP 于是收不到发现广播），
        在故障的那台机器上跑一次这个，界面直接显示结论，不用去命令行敲。
        """
        import subprocess as sp

        out: dict[str, Any] = {"checks": [], "node": str(getattr(self.node, "name", ""))}

        def add(name: str, ok: bool | None, detail: str,
                summary: str | None = None, meta: dict[str, Any] | None = None) -> None:
            # ★ 2026-10-27：detail 给诊断/快速上手用；summary 给监控页主行用；
            #   meta 里放“历史规则”这类需要折叠的结构化数据，避免把几百条路径
            #   全塞进一行文字里。
            out["checks"].append({
                "name": name,
                "ok": ok,
                "detail": detail,
                "summary": detail if summary is None else summary,
                "meta": meta or {},
            })

        if sys.platform != "win32":
            add("防火墙", None, "只有 Windows 需要检查这一项")
            return out

        flags = getattr(sp, "CREATE_NO_WINDOW", 0)

        def ps(script: str) -> str:
            try:
                # ★ 2026-10-16 用户图1：规则里那些中文目录名（版本备份 / 成品）和网络位置名
                #   全显示成 "??" 方块 —— 就是这里原来写 `encoding="utf-8", errors="replace"`
                #   造成的：PowerShell 5.1 在中文 Windows 上输出的是 GBK 字节，按 UTF-8 解不出来
                #   就整片替换。改成**先按字节读回来**，再交给 decode_powershell 试 UTF-8 / 系统 ANSI。
                raw = sp.run(["powershell", "-NoProfile", "-Command", script],
                             creationflags=flags, capture_output=True,
                             timeout=25).stdout or b""
                return _decode_powershell(raw).strip()
            except Exception as exc:
                return "读取失败: %s" % exc

        # 网络位置：公用网络下入站更容易被挡
        prof = ps("Get-NetConnectionProfile | ForEach-Object { $_.Name + '|' + "
                  "$_.NetworkCategory }")
        public = [line for line in prof.splitlines() if line.strip().endswith("Public")]
        # "公用网络"本身不是错误：只要放行规则覆盖了公用，入站照样能通。
        # 以前这里一律标红，害得人以为必须去改网络位置。
        detail = "；".join(line.strip() for line in prof.splitlines() if line.strip()) or "读不到"
        if public:
            detail += "　（有公用网络；只要下面的入站规则覆盖了公用，就不影响使用）"
        add("网络位置", True, detail)

        # 防火墙总开关
        fw = ps("Get-NetFirewallProfile | ForEach-Object { $_.Name + '=' + $_.Enabled }")
        add("防火墙状态", True, "；".join(x.strip() for x in fw.splitlines() if x.strip()) or "读不到")

        # 我们先确定"当前程序是谁"：防火墙规则绑的是程序路径，判定必须以它为准。
        #
        # ★ 2026-10-16 修正（用户图2 里两个永久红叉的根因）：这里原来按
        #   `Program -like '*avelink*'` 过滤程序路径 —— 改名成 乐桥AUDIO MIXING 之后，
        #   规则绑的程序路径里根本没有 "avelink" 这串字（连 "AudioMixing" 都不含它），
        #   所以**一条规则都匹配不到**，现场就是「入站 TCP 放行 ✗ / 入站 UDP 放行 ✗」
        #   永远红着，用户点多少次「放行防火墙」都不会变。
        #   现在按**规则名**取（新版 乐桥AUDIO MIXING* / 旧版 WaveLink* / Windows 自动规则
        #   audiomixing-*.exe），并把绑定的
        #   程序路径一起读回来 —— 只有这样才能回答"覆盖的是不是当前这份 exe"。
        #
        # ★ 2026-10-27 用户：「用户如果和我一样拥有大量近似版本，应该也会这样子」。
        #   旧实现有两个问题：① 详情把每条规则都拼进一行，几百条旧版本路径铺满屏幕；
        #   ② tcp/udp 只看"任意一条历史规则"，旧版本规则会让主行显示“通过”，
        #   但当前这份 exe 实际没被放行。现在判定按当前路径 + Enabled + Profile，
        #   历史规则只聚合计数交给页面折叠，详情永远只写摘要。
        real = ""
        try:
            from .tray import _real_exe

            real = str(_real_exe() or "")
        except Exception:
            real = ""
        is_exe = real.lower().endswith(".exe")

        # ★ 2.54.18：规则一多（现场 46 条）逐条 `$_ | Get-NetFirewallPortFilter` 要 ~18 秒，
        #   把 /diagnose 拖过 20 秒。
        # ★ 2.54.30：把 'audiomixing*'（Windows 弹窗自动规则）也纳入，并按 ApplicationFilter /
        #   PortFilter 取 Program/Protocol。
        # ★ 2.54.32：现场（Windows 10 测试机）一键修复后批处理确认规则已建，但本查询整表建哈希
        #   在 Win10/非管理员下可能无输出/报错，旧代码丢弃 stderr 把它当成“0 条规则”。
        #   改走 netcheck.firewall_rules_snapshot()：PowerShell 逐条 try/catch + QUERY_ERROR 标记 +
        #   netsh 全量入站文本兜底；两者都失败时明确报“查询失败”，不再误报“没有任何规则”。
        from .netcheck import firewall_rules_snapshot

        snap = firewall_rules_snapshot()
        parsed: list[dict[str, str]] = [dict(r) for r in (snap.get("rules") or [])]
        query_error = str(snap.get("error") or "")
        rules_source = str(snap.get("source") or "")

        def _action_allow(value: str) -> bool:
            text = str(value or "").strip().lower()
            return text in ("allow", "2") or "allow" in text or "允许" in text

        def _proto_norm(value: str) -> str:
            text = str(value or "").strip().upper()
            if text in ("6", "TCP") or "TCP" in text:
                return "TCP"
            if text in ("17", "UDP") or "UDP" in text:
                return "UDP"
            return text

        allowed = [r for r in parsed if _action_allow(r.get("action") or "")]

        # 当前的网络类型（Public / Private / Domain）。规则只覆盖 Domain 时不等于
        # 在公用 Wi-Fi 上放行；以前完全没看 Profile。
        current_profiles: set[str] = set()
        for line in prof.splitlines():
            if "|" not in line:
                continue
            category = line.rsplit("|", 1)[-1].strip().lower()
            if category == "domainauthenticated":
                category = "domain"
            if category in ("domain", "private", "public"):
                current_profiles.add(category)

        def rule_enabled(rule: dict[str, str]) -> bool:
            text = str(rule.get("enabled") or "").strip().lower()
            return text in ("true", "1", "yes", "是") or "yes" in text

        def rule_profile_covers(rule: dict[str, str]) -> bool:
            text = str(rule.get("profile") or "").strip().lower()
            if not text or text in ("any", "任何", "所有", "0", "2147483647") or not current_profiles:
                return True
            if text.isdigit():
                # 个别系统把 Profile 枚举输出成位掩码（Domain=1 / Private=2 / Public=4）
                bits = int(text)
                parts = {name for bit, name in ((1, "domain"), (2, "private"), (4, "public"))
                         if bits & bit}
            else:
                norm = text.replace("域", "domain").replace("专用", "private").replace("公用", "public")
                parts = {part for part in norm.replace(",", " ").split() if part}
            return bool(parts & current_profiles)

        def norm_program(value: str) -> str:
            text = str(value or "").strip().strip('"')
            if not text:
                return ""
            try:
                return os.path.normcase(os.path.normpath(os.path.expandvars(text)))
            except Exception:
                return os.path.normcase(text)

        current_key = norm_program(real)

        def is_current(rule: dict[str, str]) -> bool:
            return bool(is_exe and current_key
                        and norm_program(rule.get("program") or "") == current_key)

        current_rules = [r for r in allowed if is_current(r)]
        current_enabled = [r for r in current_rules if rule_enabled(r)]
        tcp = any(_proto_norm(r.get("protocol") or "") == "TCP" and rule_profile_covers(r)
                  for r in current_enabled)
        udp = any(_proto_norm(r.get("protocol") or "") == "UDP" and rule_profile_covers(r)
                  for r in current_enabled)

        # 历史规则：当前路径以外的全部规则。只保留计数 + 最多 5 条示例，
        # 不再把完整路径塞进 detail。
        historical = [r for r in allowed if not is_current(r)]
        history_rules: dict[tuple[str, str], dict[str, str]] = {}
        history_paths: set[str] = set()
        for rule in historical:
            program = norm_program(rule.get("program") or "")
            key = (rule["name"], program)
            if key not in history_rules:
                history_rules[key] = rule
            if program:
                history_paths.add(program)
        missing_files = sum(1 for path in history_paths if not os.path.isfile(path))
        examples: list[dict[str, Any]] = []
        for rule in list(history_rules.values())[:5]:
            program = str(rule.get("program") or "")
            examples.append({
                "name": rule["name"],
                "program": program,
                "protocol": rule["protocol"],
                "exists": bool(program and os.path.isfile(program)),
            })
        history_meta = {
            "total": len(historical),
            "unique_rules": len(history_rules),
            "unique_paths": len(history_paths),
            "missing_files": missing_files,
            "disabled": sum(1 for r in historical if not rule_enabled(r)),
            "examples": examples,
            "truncated": len(history_rules) > len(examples),
        }

        profile_cn = {"public": "公用", "private": "专用", "domain": "域"}
        profile_text = "、".join(profile_cn.get(p, p) for p in sorted(current_profiles)) or "当前网络"
        if not parsed and query_error:
            rule_ok = False
            summary = "防火墙规则查询失败：%s" % query_error
        elif not is_exe:
            rule_ok: bool | None = None
            summary = "脚本方式启动（不是 exe），防火墙规则只对 exe 有意义"
        elif tcp and udp:
            rule_ok = True
            summary = "当前程序已放行 TCP/UDP（%s）" % profile_text
        elif current_rules and not current_enabled:
            rule_ok = False
            summary = "当前程序的规则已被禁用"
        elif current_rules and not (tcp or udp):
            rule_ok = False
            summary = "当前程序的规则没有覆盖当前网络类型（%s）" % profile_text
        elif tcp or udp:
            rule_ok = False
            have = "TCP" if tcp else "UDP"
            lack = "UDP" if tcp else "TCP"
            summary = "当前程序只放行了 %s，%s 没放行" % (have, lack)
        elif parsed:
            rule_ok = False
            summary = "当前程序未放行"
        else:
            rule_ok = False
            summary = "没有任何和本程序有关的入站规则"

        history_text = ""
        if historical:
            history_text = "；历史规则 %d 条（%d 个路径，%d 个文件已不存在）" % (
                len(historical), len(history_paths), missing_files)
        detail = summary + history_text
        if rule_ok is False and not query_error:
            detail += ("。点「放行防火墙」会清理旧版本规则，并为当前程序重建 TCP/UDP；"
                       "也可以右键托盘图标 →「放行防火墙（需管理员）」")
        add("入站规则（当前程序）", rule_ok, detail, summary=summary, meta={
            "current_path": real,
            "is_exe": is_exe,
            "covered": {"tcp": tcp, "udp": udp},
            "profiles": sorted(current_profiles),
            "rules_seen": len(parsed),
            "query_source": rules_source,
            "query_error": query_error,
            "current_rules": [
                {"name": r["name"], "protocol": r["protocol"],
                 "profile": r["profile"], "enabled": rule_enabled(r)}
                for r in current_rules[:10]
            ],
            "history": history_meta,
        })

        # 正在跑的程序是哪一个：规则是绑**程序路径**的，换了目录/文件名旧规则就失效。
        #
        # ★ 2026-10-16 修正（同一个红叉的第二个根因）：原来靠
        #   `Get-Process -Name AudioMixing` 找正在跑的 exe，而桌面那份叫
        #   「乐桥AUDIO MIXING v1.27.exe」—— 进程名带空格又带版本号，按 AudioMixing
        #   **一个都匹配不到**，于是永远写「读不到」（用户截图就是这一行）。
        #   改成本进程**自己**的路径：tray._real_exe() 在 Nuitka onefile 下会去取
        #   __compiled__.original_argv0，也就是用户双击的那颗 exe，这才是"规则该覆盖
        #   哪一个程序"的正确答案。
        if is_exe:
            add("当前程序路径", True, real)
        elif real:
            # 措辞刻意避开"源码运行"四个字：诊断报告里那四个字有专门含义（见
            # test_diagnose_says_exe_not_source_when_frozen），这里说的是"这一份不是 exe"。
            add("当前程序路径", None,
                "脚本方式启动（不是 exe）：%s —— 防火墙规则只对 exe 有意义" % real)
        else:
            add("当前程序路径", False, "读不到")

        # ★ 2.54.31：把默认路由/跃点、系统代理、hosts、DNS 也列进网络自检（只读）。
        #   用户怀疑「网络调度」导致游戏/其他软件连不上时，先看这里是不是外部
        #   VPN/加速器/代理/自定义 hosts 在左右选路；本程序不修改这些系统设置。
        try:
            from .netcheck import network_schedule_checks

            for row in network_schedule_checks():
                add(str(row.get("name") or "网络调度"), row.get("ok"),
                    str(row.get("detail") or ""))
        except Exception as exc:
            add("网络调度（默认路由/代理/hosts）", None, "读取失败：%s" % exc)

        out["ok"] = all(c["ok"] for c in out["checks"] if c["ok"] is not None)
        return out


    def bluetooth_requests(self) -> list[dict[str, Any]]:
        """对端（手机）点过「走蓝牙」的记录 —— 面板 ⑦ 与诊断报告共用同一份。"""
        fn = getattr(self.node, "bluetooth_requests", None)
        return list(fn()) if callable(fn) else []

    def bluetooth_always(self, payload: dict[str, Any]) -> dict[str, Any]:
        """蓝牙卡片的「打开 / 关闭」：长期放行名单存 `config.bt_always`（设备 id）。

        语义（v2.42，2.42.1 补充）：
          · 打开 —— 电脑侧长期放行，接收端常驻；**按下时主动尝试连接这台手机一次**
            （复用 connect() 的 StartAsync+Open 链路），失败也继续等手机自己连；
            手机自己连上来就开始音频传输，断开后助手不退出，重启后按名单自动再挂上。
          · 关闭 —— 真正断开并停掉常驻接收端，同时从持久名单里移除。
          · 重启 —— ★ 2.46.13：关掉旧助手后立刻按「打开」重新挂一个，名单保留。
            手机断链后自动回连、声音通道变了时，用它与「断开再重连」等价。
        「智连」（旧 config.autoconnect：启动时 StartAsync+Open 主动连一次）v2.42
        整条下线 —— 它和「打开」语义重复。
        """
        node = self.node
        device_id = str(payload.get("id") or "").strip()
        if not device_id:
            raise ApiError("缺少设备 id")
        on = bool(payload.get("on"))
        # ★ 2.46.13：卡片上的「重启」= 彻底停掉常驻助手再重新挂上。
        #   手机断链后自己连回来时，Windows 可能沿用旧的 A2DP 连接对象（State 仍是
        #   Opened，但底层媒体通路已经按另一次协商重建），表现为声音从另一个 Windows
        #   播放设备出来；只有销毁连接对象、重新 StartAsync + Open 才会重新协商。
        restart = bool(payload.get("restart"))
        ids = [str(x).strip() for x in (getattr(node.config, "bt_always", None) or [])
               if str(x).strip()]
        if on or restart:
            if device_id not in ids:
                ids.append(device_id)
        else:
            ids = [x for x in ids if x != device_id]
        node.config.bt_always = ids[:8]
        try:
            node.config.save(strict=True)
        except OSError as exc:
            raise ApiError("保存「常开」名单失败：%s" % exc, 500)
        def _bt_reset(with_guard: bool) -> None:
            # ★ 2.54：让引擎停掉旧 A2DP 峰值表/心跳并挂保护窗，避免这次重启被引擎的
            #   「手机重连自动重启」再拆一次（用户反馈重启后仍一顿一顿的另一半原因）。
            fn = getattr(node, "bt_runtime_reset", None)
            if callable(fn):
                try:
                    fn(device_id, guard_s=30.0 if with_guard else 0.0)
                except Exception:
                    pass

        if restart:
            # 先真正断开并等旧助手退出，再按「打开」的链路重新挂一个。
            # always_off 现在会给 WinRT conn.Close() 留时间；旧进程仍活着时绝不能
            # 再启动一个助手，否则两个 A2DP 连接会继续互相抢占。
            _bt_reset(True)
            stopped = bluetooth.always_off(device_id)
            if not stopped.get("ok", False):
                return {"ok": False, "restarted": False,
                        "state": stopped.get("state") or "busy",
                        "error": stopped.get("error") or "旧蓝牙连接尚未退出"}
            # ★ 2.54：重启要等价于「关闭再打开」——等旧链路真正释放再重挂，
            #   不要刚关 0.8 秒就 Open（真机表现：重启无效，手动关闭再打开才恢复）。
            try:
                bluetooth.wait_link_released(device_id)
            except Exception:
                pass
            result = bluetooth.always_on(device_id)
            result["restarted"] = True
            if result.get("ok"):
                return result
            result["note"] = result.get("error") or (
                "重启后没能挂上常驻接收端：%s" % (result.get("state") or "未知原因"))
            return result
        if not on:
            _bt_reset(False)
            return dict(bluetooth.always_off(device_id), ok=True)
        _bt_reset(True)
        result = bluetooth.always_on(device_id)
        if result.get("ok"):
            return result
        # 名单保留（手机可能只是没开机；下次启动会再挂），但把真实原因说清楚，
        # 尤其「没有配对记录」必须引导去 Windows 蓝牙设置，不做应用内静默配对。
        result["note"] = result.get("error") or (
            "没能打开常驻接收端：%s" % (result.get("state") or "未知原因"))
        return result

    # ★ 2026-11-04（第 11 条）：蓝牙卡片「本机播放」按钮与整条后端链路已删除
    #   （前端 btLocal() / POST /api/bluetooth/local / set_bluetooth_local_play）。
    #   驱动不出声时的手动兜底仍可用：「频道 → 音源」选中 `麦克风 (手机名 A2DP SNK)`，
    #   勾选「本机广播监听」即可，不需要这个按钮。

    def recover_audio(self) -> dict[str, Any]:
        """「恢复声音」：重开所有本机播放端 + 本机广播监听。

        ★ 2026-10-26 用户：其他终端（蓝牙/WiFi）连上后没声音，去 Windows 声音里
          切换几下输出才恢复，至少 7 个版本如此。程序现在会自动看门狗重开僵死
          的端点；这个接口是用户可点的兜底，作用等同手动切换一次输出。
        """
        return self.node.recover_audio()

    def firewall_result(self) -> dict[str, str]:
        """★ 2.54.31：一键修复放行防火墙的完成状态（供诊断页轮询后自动刷新）。"""
        from .tray import firewall_result_state

        return firewall_result_state()

    def diagnose(self) -> dict[str, Any]:
        """把所有和"传不了声音"有关的状态汇成一份纯文本报告。

        为什么做这个：排查要在出问题的那台机器上看，而那台机器上可能什么都没有
        （没 Python、没命令行习惯）。用户只要在监控窗点一下，报告就能复制出来发人。
        报告只读，不修改任何东西。
        """
        node = self.node
        lines: list[str] = []

        def head(title: str) -> None:
            lines.append("")
            lines.append("===== %s =====" % title)

        lines.append("乐桥AUDIO MIXING 诊断报告")
        lines.append("生成时间 %s" % time.strftime("%Y-%m-%d %H:%M:%S"))
        try:
            import platform

            lines.append("系统 %s" % platform.platform())
        except Exception:
            pass
        # 判据必须和面板/别处共用 _is_frozen()：Nuitka 不设 sys.frozen，
        # 曾经这里单看 sys.frozen，跑的是 exe 却报「源码运行」，与上方「版本 exe」矛盾。
        if self._is_frozen():
            exe = self._frozen_exe_path()
            lines.append("程序 %s" % (str(exe) if exe is not None else sys.executable))
        else:
            lines.append("程序 源码运行")
        # 版本必须在报告里：用户上次拿一个 7 小时前的旧 exe 测了一整天，
        # 而报告里没有任何一处写着"这是哪个版本"。
        try:
            build = self.build_info()
            lines.append("版本 %s" % build.get("text"))
            if build.get("newer"):
                lines.append("★ 发现更新的版本：%s（%s 构建）—— 现在跑的是 v%s，"
                             "请关掉现在这个，双击新的那个" % (
                                 build["newer"]["name"], build["newer"]["built_at"],
                                 build.get("version")))
            upd = build.get("update") or {}
            if upd.get("available"):
                lines.append("★ 已收到局域网更新包：v%s（来自「%s」，SHA256 已校验，%s 字节）"
                             "—— 请在「设置 → 版本与运行」点「确认安装并重启」" % (
                                 upd.get("version") or "?",
                                 upd.get("source_name") or "局域网设备",
                                 upd.get("size") or 0))
            elif upd.get("state") == "downloading":
                lines.append("正在接收局域网更新包：v%s（来自「%s」，%s%%）" % (
                    upd.get("version") or "?", upd.get("source_name") or "局域网设备",
                    upd.get("progress") or 0))
        except Exception as exc:
            lines.append("版本读取失败: %s: %s" % (type(exc).__name__, exc))

        # ★ 2026-10-26 用户现场：「双击后任务管理器里有两个 乐桥AUDIO MIXING，音频一卡一卡」。
        #   必须把"是不是两个实例"当场说清楚 —— 单文件打包的引导器本来就和真正的
        #   程序是两个进程，和"重复启动"是两回事。这段只读，不改任何东西。
        head("进程（任务管理器里那两个是什么）")
        lines.append("本进程 PID %d" % os.getpid())
        ppid, parent_exe = _parent_process_info()
        lines.append("父进程 PID %s%s" % (ppid or "?", ("　%s" % parent_exe) if parent_exe else ""))
        style = _packaging_style()
        lines.append("打包形态 %s" % style)
        if style.startswith("单文件"):
            lines.append("说明：单文件版启动时**本来就是两个进程**。父进程只负责把程序解包到")
            lines.append("      %TEMP%\\onefile_… 并等它结束，自己不碰音频；真正跑面板和音频的是")
            lines.append("      本进程。任务管理器「详细信息」里，路径在 Temp\\onefile_… 下的是子进程，")
            lines.append("      另一个是引导器。两个进程属正常，不会因此卡音频。")
            try:
                real = str(self._frozen_exe_path() or "")
            except Exception:
                real = ""
            if real and parent_exe and os.path.normcase(parent_exe) == os.path.normcase(real):
                lines.append("已核对：父进程就是本程序 exe（引导器），不是第二个 乐桥AUDIO MIXING 实例。")
        elif style.startswith("免解包"):
            lines.append("说明：免解包版只有一个 乐桥AUDIO MIXING 进程；如果任务管理器里还有第二个")
            lines.append("      同名进程，那才是重复启动 —— 请右键「结束任务」后重新打开。")

        # ★ 2026-10-26 用户：「部分 inter（Intel）电脑蓝牙没声音」；同一天又指出
        #   AMD 机器的诊断里只有「Intel 适配」，要求 AMD 也写清楚。CPU 厂商决定不了
        #   蓝牙模块：AMD 主板常见 MediaTek / Realtek / Qualcomm，Intel 机器也可能是
        #   别家模块；两边的现象和处置是一样的，所以这里按“实际适配器”说，不按 CPU 站队。
        head("适配（CPU / 蓝牙适配器）")
        vendor = _cpu_vendor()
        try:
            # ★ 这里必须用模块级别的 `bluetooth`，不能用 `bt`：同一个函数后面还有
            #   `from . import bluetooth as bt`，Python 会把整个函数里的 `bt` 当成
            #   局部变量；开头这句 `bt.radio_name()` 实际抛 UnboundLocalError，被
            #   except 吞掉 → 诊断永远写「蓝牙适配器 未知」（v2.7 起一直如此）。
            radio = bluetooth.radio_name()
        except Exception:
            radio = ""
        vlow = vendor.lower()
        cpu_label = ("Intel" if "genuineintel" in vlow else
                     "AMD" if "authenticamd" in vlow else (vendor or "未知"))
        lines.append("CPU %s（%s）" % (cpu_label, vendor or "厂商未知"))
        lines.append("蓝牙适配器 %s" % (radio or "未知（驱动没上报；不影响下面蓝牙段的判断）"))
        low = (vendor + " " + radio).lower()
        intel_bt = "intel" in low
        amd_cpu = "authenticamd" in vlow
        if intel_bt:
            lines.append("已知问题：部分 Intel 无线蓝牙驱动会「手机连接正常、媒体端点 active，但系统不出声」。")
            lines.append("  处置：设备管理器 → 蓝牙 → 卸载 Intel 蓝牙驱动 → 重启让 Windows 装通用驱动；")
            lines.append("        或更新/回退 Intel 蓝牙驱动后再试。")
            lines.append("  本工具兜底：手机媒体音频已到后，到「频道 → 音源」选中 "
                         "`麦克风 (手机名 A2DP SNK)` 并勾「本机广播监听」，由本工具采集并播放。")
        elif amd_cpu:
            lines.append("这是 AMD 平台。AMD 主板的蓝牙通常由板厂集成的模块提供（MediaTek / Realtek /")
            lines.append("Qualcomm 等），同样可能出现「手机连接正常、A2DP SNK 端点 active，但系统不出声」。")
            lines.append("  处置：先更新/重装主板或蓝牙模块驱动；仍无声就到「频道 → 音源」")
            lines.append("        选中 `麦克风 (手机名 A2DP SNK)` 并勾「本机广播监听」——")
            lines.append("        驱动不把端点列进 WASAPI 时，本工具会按注册表里的端点 id 直接打开它。")
        else:
            lines.append("不是 Intel 蓝牙；如果没声音，先看下面「蓝牙」段的媒体链路是否 active。")
        # ★ 老问题（用户说至少 7 个版本）：其他终端连上本机后没声音，去 Windows 声音里
        #   切换几下输出才恢复。下面这段把“程序自己已经在治”这件事写进报告，
        #   免得用户以为是随机故障。
        lines.append("跨终端无声：下面「播放端」段若出现「自动重开」> 0，就是本工具检测到端点僵死并")
        lines.append("  自行重建了 audio client；面板/托盘点「恢复声音」可立即重开全部播放端。")

        head("本机")
        st = self.status()
        n = st.get("node") or {}
        lines.append("名称 %s" % n.get("name"))
        lines.append("节点 ID %s" % n.get("id"))
        lines.append("端口 网页=%s 音频=%s 发现=%s" % (
            n.get("web_port"), n.get("audio_port"), n.get("discovery_port")))
        lines.append("已运行 %.0f 秒" % (n.get("uptime_s") or 0))

        head("对端")
        peers = st.get("peers") or []
        if not peers:
            lines.append("一个都没有。收不到对方的发现广播时，请手动添加对方 IP。")
        for p in peers:
            # ★ 2026-11-04（Q2）：用户"装了新 APK 但仍无效"时，第一件事就是确认
            #   手机上跑的到底是哪个版本、有没有把媒体音量报上来。老版本没有这两项，
            #   报告只能靠猜；现在直接写在「对端」一行里。
            # ★ v2.26 第 2 条：诊断要写清"vol 存到哪个键、查哪个键命中"，
            #   不能再把"未上报"一律归咎于"旧版不发"—— 2.14 是发 vol 的。
            vol = p.get("media_vol")
            keys = list(p.get("media_vol_keys") or [])
            hit = str(p.get("media_vol_key") or "")
            if vol is not None:
                vol_text = "%.2f（%s 秒前，命中键=%s）" % (
                    float(vol), p.get("media_vol_age_s"), hit or "?")
            else:
                vol_text = "未上报（已查 %d 个身份键未命中：%s）" % (
                    len(keys), "、".join(keys) or "无可用键")
            lines.append("%-14s host=%-16s 在线=%s 手动添加=%s 音频端口=%s 版本=%s 手机音量=%s id=%s" % (
                p.get("name"), p.get("host"), p.get("online"), p.get("manual"),
                p.get("audio_port"), p.get("version") or "?", vol_text, p.get("node_id")))
        vol_dbg = st.get("peer_volume_debug") or {}
        last_vol = vol_dbg.get("last") or {}
        if last_vol:
            lines.append("最近一次 vol 上报：node=%s host=%s vol=%s 存储键=%s（%s）" % (
                last_vol.get("node"), last_vol.get("host"), last_vol.get("vol"),
                "、".join(last_vol.get("keys") or []) or "无", last_vol.get("at")))
        elif vol_dbg:
            lines.append("最近一次 vol 上报：没有收到任何 vol（手机端可能还没开始发送，或旧版）")
        # ★ 2026-11-06（第 2 条）：把 vol 的**数值序列**写进诊断，直接回答
        #   "调 App 音量时手机上报的值到底动没动"。用户要的是证据，不是推断。
        for nid, series in (vol_dbg.get("series") or {}).items():
            samples = series.get("samples") or []
            seq = " → ".join("%.2f" % float(s.get("vol") or 0.0) for s in samples)
            lines.append("vol 序列 %s（%s）：%s　[样本 %s 个 · 最小 %.2f · 最大 %.2f · %s]" % (
                nid, series.get("host") or "?",
                seq or "（无）", series.get("count"), series.get("min"), series.get("max"),
                "有变化 ✓" if series.get("changed") else "一直没变 ✗（乘数没跟着 App 音量动）"))
        # ★ 2026-11-06（第 2 条）：手机 2.17+ 会把采集层的 Q14 乘数和增益前后峰值一起报上来。
        #   这行直接判定"乘法有没有生效"：post/raw 应当接近 total/16384。
        phone = (last_vol or {}).get("phone") or {}
        # ★ 2026-11-08（用户方案）：档位与乘数来源必须写在诊断里，用户一眼能看到
        #   "手机现在选的是哪一支、乘数从哪来"。老手机不发 vol_source 时留空，不猜。
        _src = str((last_vol or {}).get("vol_source") or "")
        _pol = str((last_vol or {}).get("vol_policy") or "")
        if _src == "external":
            mode_txt = "档位=外放档（手机已乘系统音量，电脑不叠加）"
        elif _src == "silent":
            mode_txt = "档位=静音档（手机不再叠加，电脑不叠加）"
        else:
            mode_txt = ""
        if _pol == "internal_only":
            mode_txt = (mode_txt + "　" if mode_txt else "") + "乘数来源=只用 App 内部音量（1.00）"
        elif _pol == "last_nonzero":
            mode_txt = (mode_txt + "　" if mode_txt else "") + "乘数来源=沿用进静音前的音量"
        if phone.get("vol_q14") is not None or phone.get("total_q14") is not None:
            q = float(phone.get("total_q14") or 0.0)
            raw = float(phone.get("raw_peak") or 0.0)
            post = float(phone.get("post_peak") or 0.0)
            ratio = (post / raw) if raw > 1e-4 else 0.0
            if raw > 1e-4 and q > 0:
                verdict = ("乘法生效 ✓（增益后/增益前 ≈ %.2f，应接近 %.2f）"
                           % (ratio, q / 16384.0)) if abs(ratio - q / 16384.0) <= 0.12 \
                    else ("乘法没生效 ✗（增益后/增益前 ≈ %.2f，但乘数应为 %.2f —— 有别的环节把它抹平了）"
                          % (ratio, q / 16384.0))
            else:
                verdict = "当前没有可比较的电平（原始峰值为 0）"
            lines.append("手机采集层：媒体音量 Q14=%s（=%.2f）· 本层增益 Q14=%s · 合成乘数 Q14=%s（=%.2f）"
                         "　原始峰值=%.3f → 增益后=%.3f　%s%s" % (
                             phone.get("vol_q14"), float(phone.get("vol_q14") or 0.0) / 16384.0,
                             phone.get("gain_q14"), q, q / 16384.0, raw, post, verdict,
                             ("　" + mode_txt) if mode_txt else ""))
            # ★ 2.43.2（#9）：静音档用 mute 标志后，实时索引才是"读到的条"。
            #   手机 2.30.1 起上报 sys_q14 / sys_mute；老手机没有这两个键就不显示。
            if phone.get("sys_q14") is not None:
                lines.append("手机系统流：实时索引 Q14=%s（=%.2f）· 静音标志=%s" % (
                    phone.get("sys_q14"), float(phone.get("sys_q14") or 0.0) / 16384.0,
                    "开" if int(float(phone.get("sys_mute") or 0)) else "关"))

        head("控制面（各走哪条路）")
        # ★ 2026-10-15 起控制消息分两条路（见 docs 与 net/discovery.py 开头）：
        #   对端信标里有 ctl:1 → 走【发现层】（那一层一直活着，接收器停着也收得到）；
        #   老版本对端不认这层外衣 → 只能走【音频端口】，而它的接收器是按需启停的，
        #   停下来的时候就收不到 —— 这正是"电脑送声音开着、手机的收听却不自动打开"的成因。
        #   把每台走哪条路如实写出来，用户不用再靠猜。
        ctl_stats = st.get("discovery") or {}
        lines.append("发现层控制消息：已发 %s 条 · 已收 %s 条%s" % (
            ctl_stats.get("ctl_sent", 0), ctl_stats.get("ctl_received", 0),
            ("　最后错误：%s" % ctl_stats.get("ctl_error")) if ctl_stats.get("ctl_error") else ""))
        # ★ 单播信标：手机端"经常丢失电脑端"就是因为电脑以前只发组播/广播（安卓省电会成批丢）。
        #   这个数一直停在 0 就说明这条路没在走 —— 一眼能看出来。
        lines.append("单播信标：已发 %s 份 · 这一轮 %s 台（手机端要靠它才不会丢设备）" % (
            ctl_stats.get("unicast_sent", 0), ctl_stats.get("unicast_targets", 0)))
        if not peers:
            lines.append("（没有对端，暂时没有控制消息可发）")
        for p in peers:
            lines.append("%-14s %s" % (
                p.get("name"),
                "走发现层（它信标里有 ctl:1 —— 接收器停着也收得到）" if p.get("ctl") else
                "只走音频端口（老版本对端：它的接收器一停就收不到控制消息）"))

        head("路由")
        routes = node.routes or []
        rewrites = ((st.get("identity") or {}).get("route_rewrites") or [])
        if rewrites:
            lines.append("身份归一改写记录（旧 id → 归一后的 device_id，最近 %d 条）：" % len(rewrites))
            for item in rewrites[-8:]:
                if item.get("old"):
                    lines.append("      %s %s: %s → %s（%s）" % (
                        str(item.get("route_id"))[:8], item.get("field"),
                        item.get("old"), item.get("new"), item.get("name") or item.get("host") or ""))
                else:
                    lines.append("      %s 合并重复路由：%s（保留 %s）" % (
                        str(item.get("route_id"))[:8], item.get("reason"),
                        str(item.get("kept"))[:8]))
        if not routes:
            lines.append("没有任何路由。没有路由就不会传声音，这是最常见的原因。")
        my_id = str(n.get("id") or "")
        for r in routes:
            frm = [str(x) for x in (r.get("from") or [])]
            to = [str(x) for x in (r.get("to") or [])]
            mine_from = my_id in frm or "self" in frm
            mine_to = my_id in to or "self" in to
            role = []
            if mine_from:
                role.append("本机要把声音发出去")
            if mine_to:
                role.append("本机要收下来播放")
            if not role:
                role.append("和本机无关")
            lines.append("id=%s 从=%s 到=%s 音量=%s 静音=%s 输出设备=%r 设备来源=%r 归属=%s" % (
                str(r.get("id"))[:8], r.get("from"), r.get("to"), r.get("gain"),
                r.get("mute"), r.get("sink_device"), r.get("source_device"),
                str(r.get("origin"))[:8]))
            lines.append("      本机角色：%s%s" % (
                "、".join(role),
                "　【这条是静音的，不会出声】" if r.get("mute") else ""))
            # ★ v2.26 第 1 条：诊断里直接对比"原始 token"和"identity 归一后的 id"，
            #   用户/我们下一次就能一眼看出还有没有 b1fbc20c 这种旧身份残留。
            try:
                frm_id = [node._display_identity_id(x) for x in frm]
                to_id = [node._display_identity_id(x) for x in to]
                if frm_id != frm or to_id != to:
                    lines.append("      身份归一：从=%s 到=%s（原始 从=%s 到=%s）" % (
                        frm_id, to_id, frm, to))
            except Exception as exc:
                lines.append("      身份归一：计算失败（%s）" % exc)

        head("发送端（本机往外送）")
        senders = st.get("senders") or []
        # senders 是列表，不是字典。以前这里按字典读，于是"正在广播"的时候
        # 报告里写"没有"，让人以为没在发。
        if isinstance(senders, dict):
            entries = list(senders.items())
        else:
            entries = [(str(x.get("route_id") or ""), x) for x in senders
                       if isinstance(x, dict)]
        if not entries:
            lines.append("没有。若你的角色是把声音送出去，说明路由的「从」没有指向本机。")
        for rid, info in entries:
            is_channel = str(rid).startswith("channel")
            kind = "广播通道" if is_channel else "点对点"
            lines.append("[%s] %s → %s:%s  速率=%s KB/s 包=%s 字节=%s" % (
                kind, info.get("source"), info.get("host"), info.get("port"),
                info.get("kbps"), info.get("packets"), info.get("bytes")))
            if is_channel:
                lines.append("      广播通道不依赖路由：它由「广播我的声音」开关和音源清单决定。"
                             "对端只有在打开「只听」时才会播放它。")

        head("频道广播音源判定（发不发得出去，为什么）")
        # "广播开着、上行 0 kbps"以前在报告里看不出原因：音源可能是另一台设备的名字、
        # 可能被排除、也可能采着但一直没有数据。这里直接把结论写出来。
        try:
            report = node.channel_sources_report()
        except Exception as exc:
            report = {}
            lines.append("判定失败：%s: %s" % (type(exc).__name__, exc))
        if report:
            lines.append("音源清单：%s" % ("、".join(report.get("configured") or []) or "（空）"))
            lines.append("广播实际采的设备：%s" % ("、".join(report.get("effective") or []) or "（没有）"))
            lines.append("其中现在真的在出音频的：%s" % ("、".join(report.get("live") or []) or "（没有）"))
            lines.append("能收到这条广播的在线设备：%s 台" % report.get("receivers"))
            lines.append("结论：%s" % ("会发出音频" if report.get("will_send")
                                      else "不会发出音频（0 字节）"))
            for item in report.get("sources") or []:
                lines.append("· %s　状态=%s%s　%s" % (
                    item.get("name"), item.get("state"),
                    "　[已排除]" if item.get("excluded") else "",
                    item.get("reason") or "正常"))
            for warn in report.get("warnings") or []:
                lines.append("[%s] %s" % (warn.get("level"), warn.get("text")))
                if warn.get("advice"):
                    lines.append("      建议：%s" % warn.get("advice"))

        head("快速上手自检（面板上「🚀 快速上手」那四步的结论）")
        try:
            for step in (self.guide().get("steps") or []):
                lines.append("第 %d 步 %s → %s" % (step.get("n"), step.get("title"), step.get("text")))
                if step.get("detail"):
                    lines.append("      %s" % step["detail"])
        except Exception as exc:
            lines.append("自检失败: %s: %s" % (type(exc).__name__, exc))

        head("接收端（本机收进来的流）")
        recv_stats = self.streams().get("receiver") or {}
        bind_error = str(recv_stats.get("broadcast_bind_error") or "")
        if bind_error:
            # ★ 2.46.15：广播口绑不上只影响广播，点对点仍正常；但必须写进诊断。
            lines.append("广播接收口不可用：%s" % bind_error)
        denied = int(recv_stats.get("packets_denied") or 0)
        if denied:
            # ★ 2026-11-04（Q2）：未经接受的**点对点**单播不再被通配「只听」接住。
            #   这个数就是"被挡在门外"的证据；为 0 且听得到不该听的声音 → 说明对端
            #   没有上报 want_listen（老版本），只能按频道处理。
            lines.append("未接受的点对点包：已丢弃 %s 个（这些来源都没被本机接受；"
                         "频道广播按声明放行，点对点必须先在设备卡片开「收听」）" % denied)
        recv = recv_stats.get("streams") or []
        if not recv:
            lines.append("没有。对端没在发，或者路由的「到」没有指向本机。")
        for s in recv:
            packets = int(s.get("packets") or 0)
            lost = int(s.get("lost") or 0)
            total = packets + lost
            loss_pct = (lost * 100.0 / total) if total else 0.0
            lines.append("来自=%s　编码=%s　包=%s　字节=%s　丢包=%s（%.2f%%）" % (
                s.get("node_name"), s.get("codec"), packets, s.get("bytes"), lost, loss_pct))
            # ★ 2026-10-26：只听"包/字节"永远看不出"卡"在哪。把抖动缓冲自己的
            #   计数写全：下溢=真的补了静音，保持=用上一个采样补了几毫秒的小缺口，
            #   溢出/修剪=缓冲太深被丢掉，晚到包=整包到得太晚。
            # ★ 2026-11-03（Q2）：`late` 的代码语义是"整包到得晚、样本照播"，不是"丢音"。
            #   旧文案「迟到」让用户以为和"丢包"同义，和「溢出」一起看就像自相矛盾。
            #   统一叫「晚到包」，并在下面一行写明它不代表丢音（只代表时间线被推迟）。
            lines.append("      晚到包=%s　溢出=%s　修剪=%s　保持=%s　下溢=%s　重同步=%s" % (
                s.get("late"), s.get("overflow"), s.get("trimmed"), s.get("held_gaps"),
                s.get("underruns"), s.get("resyncs")))
            lines.append("      说明：晚到包=整包到得晚、样本仍会播，不代表丢音；"
                         "溢出/修剪=缓冲太深被丢掉，才真的丢样本")
            # ★ 2026-11-04（Q1）：`target` 是**目标**，不是下限。实际队列会围绕它上下浮动
            #   （用户现场 116.0 < 150.0 就是这么来的），旧文案写「最低」等于自相矛盾。
            lines.append("      缓冲(当前)=%.0fms / 目标=%.0fms（目标值不是下限，实际会上下浮动）　"
                         "收到音量=%.2f　来源音量=%.2f（这一路实际乘上的手机音量）　已播/已写=%s/%s 帧" % (
                float(s.get("depth_ms") or 0), float(s.get("target_ms") or 0),
                float(s.get("peak") or 0), float(s.get("media_vol", 1.0)),
                s.get("played"), s.get("written")))
            if s.get("clock_ready"):
                lines.append("      时钟=已同步（偏移 %.1fms，样本 %s）　晚到包=%.2f%%（累计）" % (
                    float(s.get("clock_ms") or 0.0), s.get("clock_samples", "?"),
                    float(s.get("late_pct") or 0.0)))
            else:
                lines.append("      时钟=未同步（包时间戳不在本机时间轴上，晚到包一律不计数）")

        head("播放端（本机往设备写）")
        sinks = st.get("sinks") or []
        if not sinks:
            lines.append("没有。收到数据但没有播放端，通常是路由对不上本机。")
        for item in sinks:
            dev = item.get("device") or {}
            ep = dev.get("endpoint_format") or {}
            name = dev.get("name") or dev.get("device") or item.get("device_selector") or "?"
            written = int(item.get("frames_written") or 0)
            lines.append("路由 %s → 设备 %s（选择器 %r）" % (
                str(item.get("route_id") or "")[:8], name, item.get("device_selector")))
            lines.append("      引擎：%s　已写 %s 帧（约 %.1f 秒）　峰值=%.3f　错误=%s" % (
                "运行中" if item.get("running") else "已停止", written,
                written / 48000.0, float(item.get("peak") or 0),
                item.get("error") or "无"))
            # ★ 2026-11-04（Q1）：让用户报这三个数就能定位"音量链"断在哪一环：
            #   ① 路由增益（面板滑杆）② 手机上报的媒体音量 ③ 实际写进设备的增益。
            #   若 ② 有值而 ③ 仍等于 ①，就是乘算没发生（不是"听不出来"）。
            vol_raw = item.get("media_vol")
            wildcard = str(item.get("route_id") or "") == "channel"
            # ★ 2026-11-06（Q1）：旧文案「× 手机音量 0.11 → 实际 1.00」读不通，因为
            #   0.11 是**手机**在采集端乘的，本机这一级只乘路由增益。现在把三个数
            #   各自标清是本机还是手机做的，用户不用再猜。
            lines.append("      音量链：本机路由增益 %.2f × 本机来源系数 %.2f = 本机实际 %.2f"
                         "　（手机上报音量 %s 已由手机乘进 PCM，本机不重复乘）%s%s" % (
                             float(item.get("route_gain") or 1.0),
                             float(item.get("volume_factor") or 1.0),
                             float(item.get("gain") or 0.0),
                             ("%.2f" % float(vol_raw)) if vol_raw is not None else "1.00（未上报）",
                             ("　vol 键=%s" % item.get("media_vol_source"))
                             if item.get("media_vol_source") else "",
                             "　（频道路由：手机音量按每条流各自乘，见上面接收端「来源音量」）"
                             if wildcard else ""))
            # ★ 2026-11-06（第 2 条）：把"这条链路到底乘了几次"写成独立一行。
            #   实际增益 = 路由增益 × 来源系数；来源系数为 1.0 表示已判定"手机采集端
            #   自己衰减过"，电脑不再乘第二次 —— 用户据此排除"被二次乘/被归零"。
            lines.append("      来源系数 %.2f（%s）" % (
                float(item.get("volume_factor") or 1.0),
                item.get("volume_note") or "按上报音量乘一次"))
            if dev.get("backend"):
                lines.append("      设备：%s　端点 %sHz/%s声道　缓冲总长 %sms　当前攒 %sms　"
                             "待写积压 %s 帧　重采样=%s" % (
                                 dev.get("backend"), ep.get("sample_rate") or "?",
                                 ep.get("channels") or "?", dev.get("capacity_ms") or 0,
                                 dev.get("buffer_ms") or 0, dev.get("backlog_frames") or 0,
                                 "是" if dev.get("resampled") else "否"))
                lines.append("      断音证据：设备放空 %s 次　设备满(不是断音) %s 次　"
                             "整块没塞进去 %s 次　丢弃 %s 帧" % (
                                 dev.get("starvations") or 0, dev.get("underruns") or 0,
                                 item.get("underruns") or 0, item.get("dropped_frames") or 0))
                lines.append("      设备实际写入 %s 帧（这个数停止增长 = 端点僵死，看门狗会重开）"
                             % (dev.get("frames_submitted") or 0))
                lines.append("      喂块节奏：最长间隔 %.1fms / 声卡缓冲 %.1fms　超过缓冲 %s 次（共 %s 块）" % (
                    float(item.get("max_block_gap_ms") or 0),
                    float(item.get("device_buffer_ms") or 0),
                    item.get("late_blocks") or 0, item.get("blocks") or 0))
                lines.append("      自动重开：%s 次%s" % (
                    item.get("recoveries") or 0,
                    ("（最近原因：%s）" % item.get("last_reopen_reason"))
                    if item.get("last_reopen_reason") else ""))
            else:
                lines.append("      设备：%s" % json.dumps(dev, ensure_ascii=False)[:200])
        if sinks:
            lines.append("判读：「设备放空」或「超过缓冲」大于 0，才是声卡这一侧真的断过；")
            lines.append("      两个都为 0、人耳仍觉得卡 → 看接收端的丢包/溢出/下溢，"
                         "并确认任务管理器里不是重复启动了第二个实例。")

        head("本机声音来源与直通")
        for item in (st.get("inputs") or []):
            lines.append("[%s] %-14s %s %s" % (
                item.get("path_label"), item.get("name"), item.get("state"),
                str(item.get("detail") or "")[:60]))
        lines.append("直通 " + json.dumps(st.get("local") or {}, ensure_ascii=False)[:200])

        # ★ 蓝牙这一段是 2026-10-15 用户报「测试7异常，听不到声音」时补的：
        #   以前报告里**完全没有**这一路的状态，只能靠用户描述，没法定位。
        #   现在把"电脑这边打开没打开 sink、手机的媒体链路到底有没有上来"写清楚。
        #   （2026-10-15 稍后：面板上的 ⑦ 已经并进 ②「设备与路由」里的那一段，
        #     所以这里不再写编号，改成把位置说清楚。）
        head("蓝牙（手机的声音经蓝牙进电脑 —— 面板在「设备与路由」里）")
        try:
            from . import bluetooth as bt

            if not bt.available():
                lines.append("这台机器不支持（不是 Windows，或找不到 powershell.exe）")
            else:
                devices = bt.cached_devices()
                if not devices:
                    lines.append("列表是空的：Windows 里还没配对过任何能送声音过来的手机")
                link_cn = {"connected": "正在接收手机声音",
                           "always": "已打开·常驻接收（等手机自己连）",
                           "waiting": "手机已连接，但媒体音频未到",
                           "hfp": "只有通话通路（没有媒体声音）", "error": "出错", "off": "未连接"}
                always_ids = {str(x).strip()
                              for x in (getattr(node.config, "bt_always", None) or [])
                              if str(x).strip()}
                for dev in devices:
                    note = str(dev.get("state_note") or "").strip()
                    lines.append("%s｜%s｜state=%s｜电脑已打开sink=%s｜手机媒体链路=%s｜通话通路=%s%s" % (
                        link_cn.get(str(dev.get("link") or ""), str(dev.get("link") or "?")),
                        dev.get("name"), dev.get("state"), bool(dev.get("held")),
                        bool(dev.get("endpoint")), bool(dev.get("hfp")),
                        ("　（%s）" % note) if note else ""))
                    # ★ 2026-10-26：状态到底为什么是 False，必须能看到原始证据。
                    #   MMDevice 端点名 + DeviceState（1=active，8=未插入）直接写出来，
                    #   下次再出现"已经出声但报未到"时不用猜是名字没匹配还是真没到。
                    try:
                        eps = bt.endpoint_report(str(dev.get("name") or ""))
                    except Exception:
                        eps = []
                    if eps:
                        lines.append("      MMDevice 端点：%s" % "；".join(
                            "%s「%s」state=%s%s" % (
                                e.get("flow"), e.get("name"), e.get("state"),
                                "（active）" if e.get("active") else "（未激活）")
                            for e in eps[:6]))
                    else:
                        lines.append("      MMDevice 端点：没找到含「%s」的端点" % dev.get("name"))
                        try:
                            all_bt = bt.endpoint_report("")
                        except Exception:
                            all_bt = []
                        if all_bt:
                            lines.append("      本机所有 A2DP/SNK 端点：%s" % "；".join(
                                "%s「%s」state=%s" % (e.get("flow"), e.get("name"), e.get("state"))
                                for e in all_bt[:8]))
                    lines.append("      蓝牙「打开」：%s" % (
                        "是（长期放行、接收端常驻，不主动连手机）"
                        if str(dev.get("id") or "").strip() in always_ids else "否"))
                    lines.append("      听不到声音时：到「频道 → 音源」选中这块 A2DP SNK 并勾「本机广播监听」")
        except Exception as exc:
            lines.append("读取失败：%s" % exc)
        for req in (node.bluetooth_requests() if hasattr(node, "bluetooth_requests") else []):
            lines.append("对端请求走蓝牙（手机点了「走蓝牙」）：%s → %s%s" % (
                req.get("name"), req.get("state") or "?",
                ("　" + str(req.get("error"))) if req.get("error") else ""))

        head("网络自检")
        for c in (self.netcheck().get("checks") or []):
            mark = "?" if c.get("ok") is None else ("通过" if c.get("ok") else "不通过")
            lines.append("[%s] %s：%s" % (mark, c.get("name"), c.get("detail")))

        head("音源状态（每块采集源有没有数据）")
        # 只报事实：这块源收到过多少、最后一次收到是多久以前。
        # 空的那块会显示"没有音频数据"，用户自己就能看出该换成正在用的那一块。
        # 判断依据与设备类型无关（蓝牙/有线/USB/虚拟声卡一视同仁）。
        # ★ 2.46.20：优先用 captures（原始采集对象，带 start 失败原因）。
        #   pad 诊断包里 sources 恰好为空，报告只写"没有任何采集源"，真正的
        #   "找不到输出/回环端点 'Surface Omnisonic…'" 被藏在 status.json 里。
        sources = st.get("captures") or st.get("sources") or []
        if not sources:
            lines.append("当前没有任何采集源（程序没在采集）")
        for item in sources:
            spec = item.get("spec") or {}
            age = item.get("last_data_age_s")
            if item.get("blocks_read"):
                state = "有数据 ✓　最后一块 %.1f 秒前" % (age or 0.0)
            else:
                state = "没有音频数据 ✗　这块设备当前没有在出声（或没在推流、被独占、已断开）"
            lines.append("%s　[%s]　%s" % (
                item.get("name") or "?",
                str(spec.get("backend") or "") + ("/loopback" if spec.get("loopback") else ""),
                state))
            err = str(item.get("error") or "").strip()
            if err:
                lines.append("    打开失败：%s" % err)
            lines.append("    已收到 %s 块 / %s 帧　运行 %.0f 秒　错误=%s" % (
                item.get("blocks_read"), item.get("frames_read"),
                float(item.get("alive_for_s") or 0), err or "无"))

        if st.get("last_error"):
            lines.append("引擎 last_error：%s" % st.get("last_error"))

        head("发送端判定依据（引擎自报）")
        debug = st.get("debug") or {}
        if not debug:
            lines.append("引擎没有给出调试信息")
        for key, value in debug.items():
            lines.append("%s = %s" % (key, json.dumps(value, ensure_ascii=False)[:300]))

        head("最近日志")
        for line in (st.get("log") or [])[-25:]:
            lines.append(str(line))

        text = "\n".join(lines)
        path = ""
        try:
            base = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"),
                                "乐桥AUDIO MIXING")
            os.makedirs(base, exist_ok=True)
            path = os.path.join(base, "诊断报告.txt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
        except Exception:
            path = ""
        return {"text": text, "path": path}

    def diagnose_bundle(self) -> tuple[bytes, str]:
        """一键诊断包：把报告、状态、配置、设备/蓝牙端点和日志打成一个 zip。

        ★ 2026-10-26 用户：「下次直接生成诊断包吧，老是复制好麻烦」。
          以前只能把一屏文字全选复制，真机上很难操作，还容易漏行。现在面板、
          托盘和诊断页都提供下载，用户只需要把 zip 发回来。
        """
        import io
        import platform
        import zipfile

        from .config import config_dir

        report = self.diagnose()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        build: dict[str, Any] = {}
        try:
            build = self.build_info()
        except Exception as exc:
            build = {"error": "%s: %s" % (type(exc).__name__, exc)}
        status: dict[str, Any] = {}
        try:
            status = self.status()
        except Exception as exc:
            status = {"error": "%s: %s" % (type(exc).__name__, exc)}
        try:
            cfg = self.node.config.to_json()
        except Exception as exc:
            cfg = {"error": "%s: %s" % (type(exc).__name__, exc)}
        devices = []
        try:
            devices = [d.to_json() for d in (getattr(self.node, "devices", None) or [])]
        except Exception as exc:
            devices = [{"error": "%s: %s" % (type(exc).__name__, exc)}]
        bt_info: dict[str, Any] = {}
        try:
            bt_info = {
                "available": bluetooth.available(),
                "radio": bluetooth.radio_name(),
                "devices": bluetooth.cached_devices(),
                "endpoints": bluetooth.endpoint_report(""),
            }
        except Exception as exc:
            bt_info = {"error": "%s: %s" % (type(exc).__name__, exc)}
        env_lines = [
            "乐桥AUDIO MIXING 诊断包",
            "生成时间 %s" % time.strftime("%Y-%m-%d %H:%M:%S"),
            "版本 %s" % (build.get("text") or "?"),
            "构建时间 %s" % (build.get("built_at") or "?"),
            "打包形态 %s" % _packaging_style(),
            "系统 %s" % platform.platform(),
            "Python %s" % sys.version.replace("\n", " "),
            "PID %d" % os.getpid(),
            "程序 %s" % (self._frozen_exe_path() if self._is_frozen() else "源码运行"),
        ]
        try:
            env_lines.append("配置目录 %s" % config_dir())
        except Exception:
            pass
        node_log = "\n".join(str(x) for x in (getattr(self.node, "log", None) or [])[-4000:])
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("诊断报告.txt", report.get("text") or "")
            zf.writestr("环境.txt", "\n".join(env_lines) + "\n")
            zf.writestr("运行日志.txt", node_log)
            zf.writestr("build.json", json.dumps(build, ensure_ascii=False, indent=2, default=str))
            zf.writestr("status.json", json.dumps(status, ensure_ascii=False, indent=2, default=str))
            zf.writestr("config.json", json.dumps(cfg, ensure_ascii=False, indent=2, default=str))
            zf.writestr("devices.json", json.dumps(devices, ensure_ascii=False, indent=2, default=str))
            zf.writestr("bluetooth.json", json.dumps(bt_info, ensure_ascii=False, indent=2, default=str))
            # launcher.log 是排查启动/单实例问题最关键的一份，放在最外层容易找。
            log_paths: list[str] = []
            try:
                log_paths.append(str(config_dir() / "launcher.log"))
            except Exception:
                pass
            for base in (os.environ.get("AUDIOMIXING_HOME") or os.environ.get("WAVELINK_HOME"),
                         os.path.join(os.environ.get("APPDATA") or "", "AudioMixing"),
                         os.path.expanduser("~")):
                if base:
                    log_paths.append(os.path.join(str(base), "launcher.log"))
            seen: set[str] = set()
            index = 0
            for path in log_paths:
                key = os.path.normcase(os.path.abspath(path))
                if key in seen:
                    continue
                seen.add(key)
                try:
                    size = os.path.getsize(path)
                    with open(path, "rb") as fh:
                        if size > 1024 * 1024:
                            fh.seek(size - 1024 * 1024)
                        data = fh.read()
                except OSError:
                    continue
                index += 1
                zf.writestr("launcher%s.log" % ("" if index == 1 else "-%d" % index), data)
            zf.writestr("怎么发.txt",
                        "把整个 zip 发回给开发者即可。\n"
                        "里面包含：诊断报告、运行状态、配置、设备与蓝牙端点、启动日志。\n"
                        "不包含任何音频内容。\n")
        return buf.getvalue(), "AudioMixing-诊断包-%s.zip" % stamp

    def report_package(self) -> dict[str, Any]:
        """「我要报官」：自动打包诊断包写入系统「下载」文件夹 + 剪贴板写入 QQ 群号。

        ★ 2.54.37：短时间内（REPORT_REUSE_WINDOW_S，默认 60 秒）重复点击不再重新打包，
        直接复用上次生成且仍存在的诊断包；用户删掉文件或超过窗口才重新生成。
        """
        now = time.monotonic()
        with self._report_lock:
            last_path = str(getattr(self, "_last_report_path", "") or "")
            last_result = getattr(self, "_last_report_result", None)
            last_age = now - float(getattr(self, "_last_report_at", 0.0) or 0.0)
            window = float(getattr(self, "REPORT_REUSE_WINDOW_S", 60.0) or 0.0)
            if (last_path and os.path.isfile(last_path) and last_result is not None
                    and 0.0 <= last_age <= window):
                result = dict(last_result)
                result["reused"] = True
                result["age_s"] = round(last_age, 1)
                copied = False
                try:
                    copied = _set_clipboard_text(REPORT_QQ)
                except Exception:
                    copied = False
                result["copied"] = bool(copied)
                result["path"] = last_path
                result["filename"] = Path(last_path).name
                return result
            data, name = self.diagnose_bundle()
            saved_path = ""
            save_err = ""
            try:
                folder = _downloads_dir()
                target = folder / name
                if target.exists():
                    stem, suffix = target.stem, target.suffix
                    for idx in range(2, 100):
                        alt = folder / ("%s-%d%s" % (stem, idx, suffix))
                        if not alt.exists():
                            target = alt
                            break
                target.write_bytes(data)
                saved_path = str(target)
            except Exception as exc:
                save_err = str(exc)
            copied = False
            try:
                copied = _set_clipboard_text(REPORT_QQ)
            except Exception:
                copied = False
            if saved_path:
                self._last_report_path = saved_path
            result = {
                "ok": bool(saved_path),
                "filename": Path(saved_path).name if saved_path else name,
                "path": saved_path,
                "bytes": len(data),
                "copied": bool(copied),
                "clip_text": REPORT_QQ,
                "message": REPORT_MESSAGE,
                "reused": False,
                "age_s": 0.0,
            }
            if save_err:
                result["error"] = "保存诊断包失败：%s" % save_err
            if result.get("ok"):
                self._last_report_at = now
                self._last_report_result = dict(result)
            return result

    def open_last_report(self) -> dict[str, Any]:
        """「我要报官」弹窗里的「打开文件位置」：在资源管理器里定位刚生成的诊断包。"""
        path = str(getattr(self, "_last_report_path", "") or "")
        if not path or not os.path.isfile(path):
            return {"ok": False, "error": "还没有生成诊断包，请先点「我要报官」重新打包"}
        try:
            if sys.platform == "win32":
                import subprocess

                subprocess.Popen(["explorer.exe", "/select,%s" % os.path.normpath(path)])
                return {"ok": True, "path": path}
            folder = os.path.dirname(path)
            opener = getattr(os, "startfile", None)
            if callable(opener):
                opener(folder)
                return {"ok": True, "path": path}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "path": path}
        return {"ok": False, "error": "当前系统不支持自动打开文件夹", "path": path}

    def monitor(self) -> dict[str, Any]:
        """一条一条的流向：谁给谁，走哪个通道，多少数据，延迟多少。

        这里是给监控窗用的，只报能测到的东西。测不到的宁可写清楚，不编数字：
        Windows 的蓝牙 A2DP sink 是一块**采集设备**（麦克风 (<手机> A2DP SNK)），
        只有把这块设备加进「频道 → 音源」并播放之后，本工具才有数据可报；
        未加入时只报链路状态，不假装正在播放。
        """
        node = self.node
        status = self.status()
        flows: list[dict[str, Any]] = []
        try:
            zone_active = bool(node._zone_active())
            zone_mode = str(node._zone_mode() or "")
        except Exception:
            zone_active, zone_mode = False, ""
        zone_label = ("私域" if zone_mode == "private" else "公域") if zone_active else ""

        # 手机经 Wi-Fi 送进来，播放到本机。
        # 数据量来自网络音源自己的计数，速率用它和上一次采样的差值算。
        mics: dict = {}
        mic_error = ""
        try:
            from .audio.backends import netmic as netmic_backend

            # active() 返回的是 NetMic 对象，不是字典，所以按属性取。
            for item in netmic_backend.active():
                name = str(getattr(item, "name", "") or "")
                if name:
                    mics[name] = item
        except Exception as exc:
            # 不吞异常。之前这里静默变成空字典，监控里数据量恒为 0，
            # 而日志和界面都不说为什么，只能靠猜。
            mic_error = "%s: %s" % (type(exc).__name__, exc)
        now = time.time()
        previous = getattr(self, "_mon_prev", {})
        current_prev = {}
        for item in status.get("inputs") or []:
            if item.get("path") != "wifi":
                continue
            name = str(item.get("name") or "")
            mic = mics.get(name) or {}
            total = int(getattr(mic, "bytes_in", 0) or 0)
            rate = 0.0
            last = previous.get(name)
            if last and now > last[1] and total >= last[0]:
                rate = (total - last[0]) / 1024.0 / (now - last[1])
            current_prev[name] = (total, now)
            flows.append({
                "from": name,
                "to": "本机",
                "channel": "Wi-Fi",
                "state": str(item.get("state") or ""),
                "bytes": total,
                "rate_kbps": round(rate, 1),
                "latency_ms": round(float(item.get("median_ms") or 0.0), 1),
                "detail": str(item.get("detail") or ""),
                # ★ 2026-10-17 用户（图1）：「我们的每一个声音都应当有断开选项」。
                #   这一行是手机经 Wi-Fi 送进来、正在本机播放的声音，原来只有数字没有出口。
                #   这里给的是【本机侧的断开】：把这台手机的采集设备静音，本机立刻不再播放它
                #   （手机那边照常发送，它自己的「送声音」开关我们不去动 —— 跨端改别人的设置
                #   正是上一轮用户明确否掉的做法）。id 单独放 disconnect_id，不占用 route_id，
                #   免得把"已配置但当前没有数据"那一行的去重逻辑搅乱。
                "disconnect": "mic",
                "disconnect_id": name,
                "hint": "断开这台手机经 Wi-Fi 送来的声音（本机不再播放它，手机那边照常发送）",
            })
        self._mon_prev = current_prev

        # 手机经蓝牙进来：Windows 把它暴露成一块 A2DP 采集设备（麦克风 (<手机> A2DP SNK)）。
        # 这里只报**链路和媒体音频的状态**；有没有真正播放，取决于它有没有被加进音源。
        try:
            from . import bluetooth as bt

            for device in bt.cached_devices():
                link = str(device.get("link") or "")
                # ★ 2026-10-21：不能只在 connected 时显示。用户现场是“手机上连着、
                #   但媒体音频没送过来”，这时监控页整行消失，用户以为蓝牙断了/程序丢了。
                #   waiting / hfp 也要留一行，写清“为什么现在没有声音”和下一步怎么做。
                if link not in ("connected", "hfp", "waiting"):
                    continue
                phone = str(device.get("name") or "")
                if link == "connected":
                    state = "手机媒体音频已到（系统播放）"
                    detail = ("本机由 Windows 直接播放，不需要再加音源。要把手机声音转发到别的设备/频道，"
                              "才到控制台「频道 → 音源」选中「麦克风 (%s A2DP SNK)」并勾「广播我的声音」；"
                              "「本机广播监听」会和系统播放重复，慎用。" % phone)
                elif link == "waiting":
                    state = "手机已连接，但媒体音频未到"
                    detail = ("现在没有声音：请在手机蓝牙设置里确认「媒体音频」已打开，"
                              "并在手机上播放声音、把输出选成这台电脑；改完把手机蓝牙关一次再开，"
                              "或点蓝牙卡片的「刷新」。")
                else:
                    state = "手机只连了通话(HFP)，没有媒体音频"
                    detail = ("请在手机蓝牙设置里把这台电脑的「媒体音频」打开"
                              "（同时确认媒体没有走到别的蓝牙耳机），再把手机蓝牙关一次再开。")
                flows.append({
                    "from": phone,
                    "to": "本机",
                    "channel": "蓝牙",
                    "state": state,
                    "bytes": None,
                    "rate_kbps": None,
                    "latency_ms": None,
                    "detail": detail,
                    # ★ 2026-10-16 用户（图3）：「蓝牙模式缺少断开按钮」。
                    #   这一行原来只有状态、没有可操作的按钮，用户想断蓝牙只能去系统设置里找。
                    #   设备 id 就是 bluetooth.disconnect() 要的那个 —— /api/monitor/disconnect
                    #   的 bluetooth 分支早就有，只是没人给它填这两格。
                    "disconnect": "bluetooth",
                    # ★ v2.26 第 3 条：合并后的卡有多条历史配对 id，断开要把它们全断掉，
                    #   否则另一条历史记录还会把链路拉起来。用逗号串起来交给 monitor_disconnect。
                    "route_id": ",".join(str(x) for x in (device.get("ids") or [device.get("id")]) if x),
                    "hint": "断开这台手机的蓝牙音频（电脑这边松手，手机会回到自己的扬声器）",
                })
        except Exception:
            pass

        # 本机送给别的电脑。注意 senders 是**列表**，不是字典：
        # 以前这里按字典读，一条都匹配不上，于是"声音在传但监控什么都不显示"。
        try:
            senders = (node.sender.stats() or {})
        except Exception:
            senders = {}
        if isinstance(senders, dict):
            entries = list(senders.items())
        elif isinstance(senders, list):
            entries = [(str(item.get("route_id") or ""), item)
                       for item in senders if isinstance(item, dict)]
        else:
            entries = []
        live_ids = set()
        try:
            for rule in (node.routes or []):
                live_ids.add(str(rule.get("id") or ""))
        except Exception:
            pass
        for rid, info in entries:
            if not isinstance(info, dict):
                continue
            # 广播的发送端在引擎里也是"发送端"，标识以 channel 开头
            # （例如 channel|<节点ID>）。以前一律写成点对点，于是监控页
            # 把广播显示成点对点，而真正的广播流一条都不显示。
            is_channel = str(rid).startswith("channel") or str(
                info.get("route_id") or "").startswith("channel")
            # ★ 2.54.17（用户第 9 条）：域开启后点对点/广播已禁用；旧点对点残留发送端不显示。
            if zone_active and not is_channel:
                continue
            raw_state = str(info.get("state") or "")
            target = str(info.get("target") or info.get("peer") or "")
            host = str(info.get("host") or "")
            port = info.get("port")
            if not target and host:
                # "给谁"要写对端的节点名，不是 IP:端口 ——
                # 端口是内部细节，写出来只会让人以为是故障。
                for peer in (getattr(node, "registry", None).snapshot()
                             if getattr(node, "registry", None) is not None else []) or []:
                    if str(peer.get("host") or "") == host and peer.get("name"):
                        target = str(peer.get("name"))
                        break
            if not target:
                target = host or rid
            endpoint = (host + (":" + str(port) if port else "")) if host else ""
            amount = int(info.get("bytes") or info.get("sent_bytes") or 0)
            rate = round(float(info.get("kbps") or 0.0), 1)
            device = str(info.get("source") or "")
            # "从谁"这一列写的是**谁在发**，也就是这台机器的节点名（配置里那个名字），
            # 不是采集设备的名字。设备名放进说明里，免得让人以为声音来自耳机。
            node_name = str(getattr(node, "name", "") or "本机")
            source_label = node_name
            where = ("采自 " + device) if device else ""
            # ★ 会话键是 "<路由id>|<目标节点id>"，判断"残留"必须只取前半段。
            # 以前拿整个键去和路由表里的 id 比，永远匹配不上 —— 于是【正在正常发送】
            # 的行也被标成"残留"，用户看到的就是"明明在响却写着残留"（2026-10-12 定位）。
            # _sweep_dead_senders 里取 id 用的就是 split("|")[0]，这里保持一致。
            route_key = str(rid).split("|", 1)[0]
            stale = bool(live_ids) and not is_channel and route_key not in live_ids
            if is_channel:
                if zone_active:
                    # ★ 2.75（用户第 6 条）：域里的全双工发送不是广播，通道列写「域」。
                    flows.append({
                        "from": source_label,
                        "to": ("%s内设备（%s）" % (zone_label, target)) if zone_label else "域内设备",
                        "channel": "域",
                        "state": "正在域内发声",
                        "bytes": amount,
                        "rate_kbps": rate,
                        "latency_ms": None,
                        "detail": ("%s内全双工自动互通" % (zone_label or "域"))
                                  + (("，" + where) if where else ""),
                    })
                    continue
                flows.append({
                    "disconnect": "broadcast",
                    "hint": "停止广播",
                    "from": source_label,
                    "to": "全网设备（广播）",
                    "channel": "广播",
                    "state": "正在广播",
                    "bytes": amount,
                    "rate_kbps": rate,
                    "latency_ms": None,
                    "detail": ("手机和电脑里的听众都能收到" + (("，" + where) if where else "")),
                })
                continue
            flows.append({
                "disconnect": "route",
                "route_id": str(rid).split("|", 1)[0],
                "hint": "删掉这条路由（本机不再送给它）",
                "from": source_label,
                "to": target,
                "channel": "点对点",
                "state": "残留（这条路由已经删了，但它还在发）" if stale else "正在发送",
                "bytes": amount,
                "rate_kbps": rate,
                "latency_ms": None,
                "detail": ("残留：这条路由已经删了但它还在发　对端 " + endpoint if stale
                           else ("　".join(x for x in (where, ("对端 " + endpoint) if endpoint else "")
                                           if x) or str(info.get("error") or ""))),
            })

        # 广播的听众：谁在听这条广播
        try:
            channel = node.channel_state() or {}
        except Exception:
            channel = {}
        for listener in (channel.get("listeners") or channel.get("clients") or []):
            name = str(listener if not isinstance(listener, dict)
                       else listener.get("name") or listener.get("node_name") or "")
            if not name:
                continue
            flows.append({
                "from": "本机声音",
                "to": name,
                "channel": "广播",
                "state": "正在收听",
                "bytes": None,
                "rate_kbps": None,
                "latency_ms": None,
                "detail": "通过网页或手机收听这条广播",
            })

        # 别的电脑送给本机
        try:
            streams = (node.receiver.stats() or {}).get("streams") or []
        except Exception:
            streams = []
        for stream in streams:
            if not isinstance(stream, dict):
                continue
            # 缓冲细节：音质出问题时，能一眼看出是不是在反复裁剪/欠载。
            bits = []
            # ★ 2026-11-03（图3）：先写清统计口径，避免"累计 9.2MB / 0KB/s"看起来互相矛盾。
            if stream.get("seconds") is not None:
                bits.append("自开始 %s 秒（字节/计数器均为累计）" % stream.get("seconds"))
            if stream.get("depth_ms") is not None:
                bits.append("缓冲 %s 毫秒" % stream.get("depth_ms"))
            if stream.get("target_ms") is not None:
                # ★ 2026-11-04（Q1）：目标值不是"最低"，实际缓冲可以短时低于它。
                bits.append("目标 %s 毫秒（不是下限）" % stream.get("target_ms"))
            if stream.get("clock_ready"):
                bits.append("时钟已同步 %s 毫秒" % stream.get("clock_ms"))
            else:
                bits.append("时钟未同步（晚到不计数）")
            for label, field in (("裁剪", "trimmed"), ("补样", "drift_dup"), ("欠载", "underruns"),
                                 ("晚到包", "late"), ("溢出", "overflow"),
                                 ("重同步", "resyncs")):
                value = stream.get(field)
                if value:
                    bits.append("%s %s" % (label, value))
            if stream.get("late_pct"):
                bits.append("晚到 %.2f%%" % stream.get("late_pct"))
            # ★ 2026-10-17 用户（图1）：「每一个声音都应当有断开选项」—— 收进来的这一路
            #   原来只有一串数字，没有任何出口。路由 id 是【本机的】route id（接收端按
            #   desired_sinks() 的键给每条流打标，见 engine.assign_routes），所以能直接拿来断：
            #     · 有具名路由（点对点）→ 静音这条路由，本机立刻不再播放它；
            #     · 只剩频道那条（route_id 以 channel 开头，或根本没挂上任何路由）→ 关掉
            #       「听广播」这个开关（频道规则是引擎合成出来的、不落盘，update_route 改不到它）。
            #   route_id 可能是 "a,b" 这种多路由拼接，所以按逗号拆开再挑具名的那条。
            stream_routes = [x for x in str(stream.get("route_id") or "").split(",") if x]
            named_routes = [x for x in stream_routes if not x.startswith("channel")]
            zone_stream = bool(zone_active and not named_routes
                               and any(x.startswith("channel") for x in stream_routes))
            row: dict[str, Any] = {
                "from": str(stream.get("node_name") or stream.get("source") or "其它电脑"),
                "to": "本机",
                # 带上 route_id：这样"已配置但当前没有数据"那一行才能认出这条路由
                # 其实正在收数据，不会再多显示一行（2026-10-12 修）。
                "route_id": str(stream.get("route_id") or ""),
                # ★ 2026-10-20 用户：「我手机用的点对点，这边监控怎么是点对点/广播」——
                #   老注释说"协议里不带这个信息所以不猜"，其实**归属已经算出来了**（上面 named_routes）：
                #   命中的是具名路由 = 点对点；只落进频道（通配）那条 = 广播。
                #   一律写"点对点/广播"只会让用户以为把点对点当成广播处理了。
                # ★ 2.75（用户第 6 条）：域内全双工流写「域」，不再写成广播。
                "channel": ("域" if zone_stream else ("点对点" if named_routes else "广播")),
                # ★ 2026-11-03（图3）：状态原来写死"正在接收"，只要缓冲区对象还在就是
                #   正在接收，哪怕已经 N 秒没有新包。改成由"最近一次真实收到音频的时间"决定。
                "state": ("正在接收" if stream.get("receiving")
                          else "已停止（%s 秒无音频）" % stream.get("age_s", "?")),
                "bytes": int(stream.get("bytes") or 0),
                "rate_kbps": round(float(stream.get("kbps") or 0.0), 1),
                # 延迟只对"还在收"的流有意义；断流后残留的 depth 只会误导。
                "latency_ms": (round(float(stream.get("depth_ms") or 0.0), 1)
                               if stream.get("receiving") else None),
                "detail": "　".join(bits) or "丢包 %s 晚到包 %s" % (
                    stream.get("lost", 0), stream.get("late", 0)),
            }
            if zone_stream:
                row["detail"] = ("%s内全双工自动互通　" % (zone_label or "域")) + row["detail"]
            elif named_routes:
                row["disconnect"] = "route"
                row["disconnect_id"] = named_routes[0]
                row["hint"] = "删掉这条路由：本机不再播放这台设备送来的声音"
            else:
                row["disconnect"] = "listen"
                row["hint"] = "停止收听广播：本机不再收听广播里的声音（广播方不受影响）"
            flows.append(row)

        try:
            clocks = (node.receiver.stats() or {}).get("clocks") or []
        except Exception:
            clocks = []
        for item in clocks:
            if not isinstance(item, dict):
                continue
            flows.append({
                "from": str(item.get("peer") or "")[:8] or "对端",
                "to": "时钟对齐",
                "channel": "时钟",
                "state": "已对齐",
                "bytes": None,
                "rate_kbps": None,
                "latency_ms": None,
                "detail": "墙钟差 %s 毫秒（已在对齐里扣除）　往返 %s 毫秒　样本 %s" % (
                    item.get("offset_ms"), item.get("rtt_ms"), item.get("samples")),
            })

        # 已配置、但当前没有数据在流的路由，也要显示出来。
        # 不然"对端没在发"的时候监控页一片空白，用户会以为路由丢了 ——
        # 实际上路由还在，只是没有数据（2026-10-11 用户反馈）。
        try:
            shown = {str(f.get("route_id") or "") for f in flows if f.get("route_id")}

            def _name_of(node_id: str) -> str:
                text = str(node_id or "")
                if not text:
                    return "?"
                try:
                    peer = node.registry.get(text)
                    if peer is not None and peer.name:
                        return str(peer.name)
                except Exception:
                    pass
                if text == str(getattr(node, "node_id", "")):
                    return str(getattr(node, "name", "") or "本机")
                return text[:8]

            # ★ v2.26 第 1 条：监控页也要用 identity 归一后的结果，并且**不允许**再出现
            #   "不在线 / 不可达"这种既不能操作、也不能清理的裸行。
            #   三种状态各有出口：
            #     missing  → "失效 · 设备身份已不存在（可清理）"，按钮写成"清理失效路由"；
            #     offline  → "对端离线 · 路由保留"，按钮"删除这条路由"（不想等就删）；
            #     no_data  → "已配置 · 当前没有数据"，按钮"断开"（= 删路由）。
            route_states = {str(r.get("id") or ""): r for r in (status.get("routes") or [])}
            # ★ v2.26 第 1 条（③）：没有强证据自动改写的失效路由，如果当前**恰好只有一台**
            #   在线对端，就提供一个"一键修复"按钮（点它 = 用户确认就是这台），
            #   而不是只给"清理"一个出路。
            online_peers = {}
            for p in (status.get("peers") or []):
                if not p.get("online") or p.get("manual"):
                    continue
                canonical = str(p.get("device_id") or p.get("node_id") or "")
                if canonical:
                    online_peers[canonical] = p
            repair_peer = next(iter(online_peers.values())) if len(online_peers) == 1 else None
            for rule in (node.routes or []):
                # ★ 2.54.17（用户第 9 条）：开启域时监控只反映域通道，不再显示残留点对点路由行。
                if zone_active:
                    continue
                rid = str(rule.get("id") or "")
                if not rid or rid in shown:
                    continue
                info = route_states.get(rid) or rule
                src_ids = rule.get("from") or rule.get("source") or []
                dst_ids = rule.get("to") or rule.get("target") or []
                if isinstance(src_ids, str):
                    src_ids = [src_ids]
                if isinstance(dst_ids, str):
                    dst_ids = [dst_ids]
                # 归一后的 id 只用来判"还是不是同一台"；名字仍由 _name_of 解析成设备名。
                src_shown = "、".join(_name_of(x) for x in src_ids) or "?"
                dst_shown = "、".join(_name_of(x) for x in dst_ids) or "?"
                state = str(info.get("state") or "no_data")
                if state == "missing":
                    state_label = "失效 · 设备身份已不存在（可清理）"
                    detail = ("这条路由指向的旧设备（%s → %s）已经不在这台电脑的设备列表里，"
                              "不会再有任何声音。点右边按钮只删掉本机这条失效路由。"
                              % (src_shown, dst_shown))
                    if repair_peer:
                        detail += ("如果它就是当前在线的「%s」，点「改指向…」即可（会先备份配置）。"
                                   % repair_peer.get("name"))
                    action = "清理失效路由"
                    hint = "删掉这条失效路由（只删本机这条配置，不会动 Windows 蓝牙配对）"
                    repair = bool(repair_peer)
                    repair_action = ("改指向「%s」" % repair_peer.get("name")
                                     if repair_peer else "")
                elif state == "offline":
                    state_label = "对端离线 · 路由保留（等它回来）"
                    detail = ("对端暂时不在线（关机、换网或蓝牙断开）。路由会保留，"
                              "它回来以后会自动恢复；不想等就点右边删除。")
                    action = "删除这条路由"
                    hint = "删掉这条路由（两台都不再收发；对方那台也会清掉这一条）"
                else:
                    state_label = "已配置 · 当前没有数据"
                    detail = "这条路由已经建好了，但现在没有数据在流（对端没在发，或还没开始）"
                    action = "断开"
                    hint = "删掉这条路由（两台都不再收发；对方那台也会清掉这一条）"
                    repair = False
                    repair_action = ""
                flows.append({
                    "route_id": rid,
                    "disconnect": "route",
                    "disconnect_id": rid,
                    "hint": hint,
                    "action": action,
                    "repair": repair,
                    "repair_action": repair_action,
                    "from": src_shown,
                    "to": dst_shown,
                    "from_ids": [str(x) for x in src_ids],
                    "to_ids": [str(x) for x in dst_ids],
                    "channel": "点对点",
                    "state": state_label,
                    "bytes": 0,
                    "rate_kbps": 0.0,
                    "latency_ms": None,
                    "detail": detail,
                })
        except Exception:
            pass

        local = status.get("local") or {}
        return {
            "flows": flows,
            "mic_error": mic_error,
            "mic_count": len(mics),
            "updated": round(time.time(), 1),
            "uptime_s": round(time.time() - getattr(node, "started_at", time.time()), 1),
            # ★ 2026-10-16：这里原来只取 local.*（本机广播监听那一路）。而手机走蓝牙进来时
            #   声音是 Windows 直接播放的，本机广播监听根本没有数据 → 监控页脚那行
            #   「本机输出电平」永远是 0。改用和面板同一个口径（output_level()）。
            "local_peak": self.node.output_level().get("peak"),
            "node": str(getattr(node, "name", "")),
            # ★ 2.46.12：监控页显示当前手机听众档位与实际码率。
            "listen_quality": status.get("listen_quality"),
        }

# 作者：haop2922（HWHHYN）

    def monitor_disconnect(self, kind: str, target: str = "") -> tuple[int, dict[str, Any]]:
        """监控页每一行的「断开」，按 kind 分派，返回 (HTTP 码, 响应体)。

        ★ 2026-10-17 用户（图1）：「我们的每一个声音都应当有断开选项（WiFi/蓝牙/广播）」。
        原来只有 broadcast / route / bluetooth 三种，而且**在 GET 和 POST 两个分支里各抄了一份**
        一模一样的判定 —— 补一种就得改两处、必然漏一处（"放行防火墙"那个按钮就是只写进 GET
        分支、点下去拿 404 才发现的）。所以收到 Api 这一层统一实现，页面只做一层转发，
        测试也能直接考它，不用为了测四种 kind 去起一个 HTTP 服务。

        kind 一览：
          broadcast  停掉本机的「广播我的声音」
          listen     关掉本机的「听广播」（频道那条规则由引擎合成、不落盘，改不到它，只能改开关）
          route      删掉某条路由（点对点：两台都不再收发；与设备卡片"再点一次就断开"同一个意思）
          mic        静音某台手机的 Wi-Fi 音源（本机不再播放它；手机那边照常发送，不去动别人的设置）
          bluetooth  断开某台手机的蓝牙音频（电脑这边松手）
        """
        if kind == "broadcast":
            self.set_settings({"broadcast": False})
            return 200, {"ok": True, "note": "已停止广播"}
        if kind == "listen":
            self.set_settings({"listen": False})
            return 200, {"ok": True, "note": "已停止收听广播"}
        if kind == "repair" and target:
            # ★ v2.26 第 1 条：失效路由的"一键修复"——点它等于用户确认目标设备，
            #   把旧 id 改写为当前对端归一后的 device_id（改写前已备份 config.json）。
            result = self.node.repair_route_identity(str(target))
            return 200, result
        if kind == "route" and target:
            # ★ 2026-10-18 用户（图1）：「点对点没有"断开"。你忘加了。」
            #   顺带把语义纠成一个：这条路由上的「断开」= **删掉这条路由**，不是"静音"。
            #   设备卡片上的「收听它的 / 送给它」本来就是"再点一次就断开"= 删掉；监控页却只静音，
            #   于是用户点了"断开"，那条路由还在（仍然显示"已配置 · 当前没有数据"）——
            #   又是一次"点了没反应"。两处必须同一个意思。
            self.delete_route({"id": target})
            return 200, {"ok": True, "note": "已删掉这条路由"}
        if kind == "mic" and target:
            from .audio.backends import netmic as netmic_backend

            if not netmic_backend.set_muted(target, True):
                # 设备已经不在了（手机停了送声音、窗口关了）→ 目标其实已经达成，不算失败。
                return 200, {"ok": False, "note": "这台手机现在没有在送声音"}
            return 200, {"ok": True, "note": "已断开 %s 经 Wi-Fi 送来的声音" % target}
        if kind == "bluetooth" and target:
            from . import bluetooth as bt

            # ★ v2.26 第 3 条：target 可能是合并卡的多条历史配对 id（逗号分隔）。
            results = [bt.disconnect(part) for part in str(target).split(",") if part]
            ok = any(bool(item.get("ok")) for item in results) or not results
            note = "；".join(str(item.get("state") or item.get("error") or "")
                            for item in results if item.get("state") or item.get("error"))
            return 200, {"ok": ok, "note": note}
        return 400, {"error": "不支持的断开类型: %r" % kind}

    def streams(self) -> dict[str, Any]:
        stats = self.node.receiver.stats()
        captures = self.node.hub.stats()
        return {"receiver": stats, "captures": captures, "senders": self.node.sender.stats()}

    def logs(self) -> dict[str, Any]:
        node = self.node
        extra = getattr(self, "broadcast_log", [])
        return {"log": node.log[-200:], "last_error": node.last_error, "broadcast": extra[-50:]}

    def _note_manual_auto_close(self, removed: list[dict[str, Any]]) -> None:
        """★ 2026-11-04（A4）：用户手动删掉"收听"路由 → 同时关掉那台设备的智连。

        只处理**收听方向**（from=对端、to=本机）；「我送它的」自动路由被删只是停止
        送声，不代表用户想关自己的智连，不能跟着动。

        ★ v2.27（Bug-3.1）：这里不再要求"这条是自动路由"。用户删掉**任何**一条
        收听路由（自动的、手工的、或 v2.27 收敛后保留下来的手工那条）都表示"我不要
        再听这台"；如果只删路由、智连还开着，下一包统计（约 2 秒）就会把自动路由
        又建回来 —— 现场表现就是"取消收听要点两次"。删一次就把智连关掉，才真的停下。
        """
        mine = {str(self.node.node_id).strip().lower(), str(self.node.name).strip().lower()}

        def _is_me(token: str) -> bool:
            return str(token or "").strip().lower() in mine

        for rule in removed or []:
            try:
                frm = [str(t) for t in rule.get("from") or []]
                to = [str(t) for t in rule.get("to") or []]
                if not any(_is_me(t) for t in to):
                    continue
                for token in frm:
                    if token and not _is_me(token):
                        self.node.note_manual_listen_off(token)
                        break
            except Exception as exc:
                self.node.note("手动关闭收听时处理路由失败：%s" % exc)

    # -- POST --------------------------------------------------------------
    def mcp_config(self) -> dict[str, Any]:
        """★ 2.46.1：给「详细 → 设置 → AI 控制」生成 MCP 客户端配置。

        打包运行时 command 就是当前主 exe + `--mcp`（单 exe，不再有第二个文件）；
        源码运行时才回退到 python + audiomixing_launcher.py --mcp。
        配置必须按"当前 exe 路径 + 当前端口"现生成，不能随安装包写死。
        """
        import json
        import os
        import pathlib
        import sys

        root = pathlib.Path(__file__).resolve().parent.parent
        main_exe = pathlib.Path(sys.argv[0]).resolve() if sys.argv else pathlib.Path("")
        port = int(getattr(self.node.config, "web_port", 17800) or 17800)
        env = {"AUDIOMIXING_URL": "http://127.0.0.1:%d" % port}
        if main_exe.suffix.lower() == ".exe":
            # ★ 2.46.1：单 exe —— 主程序自己带 --mcp，不再需要第二个文件。
            command, args, mode = str(main_exe), ["--mcp"], "self"
        else:
            launcher = root / "audiomixing_launcher.py"
            if not launcher.is_file():
                return {"ok": False, "error": "找不到 audiomixing_launcher.py"}
            command, args, mode = sys.executable, [str(launcher), "--mcp"], "python"
        target = pathlib.Path(command)
        block = {"mcpServers": {"audiomixing": {
            "command": command, "args": args, "env": env,
        }}}
        return {
            "ok": True,
            "mode": mode,
            "command": command,
            "args": args,
            "env": env,
            "path": str(target),
            "config": json.dumps(block, ensure_ascii=False, indent=2),
            "hint": "把下面的配置粘到 AI 客户端的 MCP 设置里（只需一次）。"
                    "Claude Desktop：设置 → 开发者 → 编辑配置；Trae：设置 → MCP。"
                    "乐桥AUDIO MIXING 运行时，AI 就能看到 audiomixing 工具，不需要读文档。",
        }

    def mcp_open(self) -> dict[str, Any]:
        """★ 2.46.1：把配置写到 %APPDATA%\\AudioMixing\\mcp\\，并尽力帮用户打开。

        ★ 2026-11-23 用户现场：这台机器没有 .json 关联程序，os.startfile 直接报
          WinError -2147221003。现在降级为 默认程序 → 记事本 → 资源管理器选中，
          且无论能否打开都把 config 回传，前端可直接预览/复制。
        """
        import pathlib

        cfg = self.mcp_config()
        if not cfg.get("ok"):
            return cfg
        root = pathlib.Path(os.environ.get("APPDATA") or pathlib.Path.home()) / "AudioMixing" / "mcp"
        try:
            root.mkdir(parents=True, exist_ok=True)
            path = root / "audiomixing-mcp.json"
            path.write_text(str(cfg.get("config") or ""), encoding="utf-8")
        except OSError as exc:
            return {"ok": False, "error": "配置文件写入失败：%s" % exc,
                    "config": cfg.get("config")}
        opened = open_local_file(path)
        if not opened:
            return {"ok": False, "path": str(path), "config": cfg.get("config"),
                    "hint": cfg.get("hint"),
                    "error": "配置已生成，但没能自动打开：%s。可点「复制配置」直接粘贴。" % path}
        hint = cfg.get("hint")
        if opened == "notepad":
            hint = "这台电脑没有给 .json 关联程序，已用记事本打开。" + (hint or "")
        return {"ok": True, "path": str(path), "config": cfg.get("config"),
                "hint": hint, "opened_with": opened}

    def set_routes(self, payload: dict[str, Any]) -> dict[str, Any]:
        routes = payload.get("routes")
        if routes is None and isinstance(payload.get("route"), dict):
            routes = [payload["route"]]
        if not isinstance(routes, list):
            raise ApiError("body must contain a 'routes' list")
        if len(routes) > 200:
            raise ApiError("too many routes (max 200)")
        # ★ 2026-11-01：这里原来写的是 `self.node.note_local_gain_change(route_id)`，
        #   可 `route_id` 在这个函数里根本没定义 —— payload 一带 "gain" 就 NameError。
        #   而且"整表保存"可能一次改好几条，正确做法是**对比改前改后**，把真的变了的
        #   每条都记一笔（共享增益判"谁最后动"要用它）。
        # ★ 2026-11-04（A4）手动优先：整表保存时，先把"用户删掉的自动收听路由"
        #   对应的智连按钮关掉，否则下一包音频会把路由又自动建回来（你越关它越开）。
        new_ids = {str(r.get("id") or "") for r in routes if isinstance(r, dict)}
        self._note_manual_auto_close(
            [r for r in self.node.routes if str(r.get("id") or "") not in new_ids])
        before = {str(r.get("id") or ""): r.get("gain") for r in self.node.routes}
        applied = self.node.set_routes(routes)
        for rule in applied:
            rid = str(rule.get("id") or "")
            if rid not in before:
                continue
            try:
                changed_gain = abs(float(before[rid]) - float(rule.get("gain", 1.0))) >= 0.005
            except (TypeError, ValueError):
                changed_gain = True
            if changed_gain:
                self.node.note_local_gain_change(rid)
        if self.on_routes_changed is not None:
            self.on_routes_changed(applied)
        return {"ok": True, "routes": applied}

    def add_route(self, payload: dict[str, Any]) -> dict[str, Any]:
        route = payload.get("route") or payload
        if not isinstance(route, dict):
            raise ApiError("expected a route object")
        # ★ 2.75（用户第 2 条）：开启域或私域的设备都不支持点对点；加入域的设备在点对点不可见。
        if self.node._zone_in_domain():
            raise ApiError("本机在域中：点对点与广播不可用，请在「域」里互通", 409)
        end_ids = [str(x) for x in (list(route.get("from") or []) + list(route.get("to") or []))]
        zone_names = []
        for p in self.node.registry.all():
            if self.node._zone_peer_declares_zone(p) and (
                    p.node_id in end_ids or (p.name and p.name in end_ids)):
                zone_names.append(p.name or p.node_id)
        if zone_names:
            raise ApiError("「%s」已开启域：点对点与广播不可用，请在「域」里互通" % "、".join(zone_names), 409)
        # Edit only *our* routes. The rest of the table belongs to other nodes and
        # is re-merged by the engine, so adding a route here can never delete a
        # route somebody else created on their own machine.
        routes = self.node.local_routes() + [route]
        applied = self.node.set_routes(routes)
        if self.on_routes_changed is not None:
            self.on_routes_changed(applied)
        return {"ok": True, "routes": applied}

    def update_route(self, payload: dict[str, Any]) -> dict[str, Any]:
        route_id = str(payload.get("id") or "")
        if not route_id:
            raise ApiError("missing route id")
        routes = []
        found = False
        gain_changed = False
        # Any panel may adjust any route on the LAN - the volume slider is the
        # everyday case, and the node doing the playing is often not the node that
        # created the route. Ownership is preserved, so the author can still edit it.
        for existing in self.node.routes:
            if existing["id"] == route_id:
                merged = dict(existing)
                merged.update({k: v for k, v in payload.items() if k != "id"})
                routes.append(merged)
                found = True
                if "gain" in payload:
                    try:
                        gain_changed = abs(float(existing.get("gain", 1.0))
                                           - float(merged.get("gain", 1.0))) >= 0.005
                    except (TypeError, ValueError):
                        gain_changed = True
            else:
                routes.append(existing)
        if not found:
            raise ApiError("no such route: %s" % route_id, 404)
        # ★ 2026-11-01 用户：「电脑端调节音量条手机端不同步」。
        #   页面拖滑杆走的是这个接口，而旧实现**没有**记"本机用户刚动过"。
        #   于是对端每 2 秒照回来的旧值被当成"最后到达的"采纳，把电脑刚拖到的位置
        #   在两秒内改回去 —— 手机自然停在旧值，电脑自己也弹回。
        if gain_changed:
            self.node.note_local_gain_change(route_id)
        applied = self.node.set_routes(routes)
        if self.on_routes_changed is not None:
            self.on_routes_changed(applied)
        return {"ok": True, "routes": applied}

    def delete_route(self, payload: dict[str, Any]) -> dict[str, Any]:
        route_id = str(payload.get("id") or "")
        if not route_id:
            raise ApiError("missing route id")
        # Deleting a route another node owns needs two things: the id must leave our
        # own table (`drop`, because the merge would otherwise restore it), and it
        # must travel in the push so the owner drops its copy too - otherwise its
        # next push puts the route straight back.
        doomed = [r for r in self.node.routes if r["id"] == route_id]
        # ★ 2026-11-04（A4）：用户手动关掉自动打开的收听 → 同时关掉那台设备的智连，
        #   并等下一次人工打开才恢复。必须在删除前做（见 _note_manual_auto_close）。
        self._note_manual_auto_close(doomed)
        routes = [r for r in self.node.routes if r["id"] != route_id]
        applied = self.node.set_routes(routes, drop=[route_id])
        if self.on_routes_changed is not None:
            self.on_routes_changed(applied, [route_id])
        return {"ok": True, "routes": applied}

    def add_peer(self, payload: dict[str, Any]) -> dict[str, Any]:
        host = str(payload.get("host") or "").strip()
        if not host:
            raise ApiError("missing host")
        if not disc.is_lan_address(host):
            raise ApiError(
                "%s 不是局域网地址。乐桥AUDIO MIXING 只在同一局域网内工作（不做穿透/中继）。" % host,
                400,
            )
        # ★ 2.46.10：端口来自外部输入（页面/CLI/MCP）；非数字不能抛 500。
        try:
            port = int(payload.get("port") or self.node.config.discovery_port)
        except (TypeError, ValueError):
            raise ApiError("发现端口必须是整数", 400)
        try:
            audio_port = int(payload.get("audio_port") or self.node.config.audio_port)
        except (TypeError, ValueError):
            raise ApiError("音频端口必须是整数", 400)
        peer = self.node.registry.add_manual(host, audio_port, str(payload.get("name") or ""))
        if self.node.beacon is not None:
            self.node.beacon.add_manual_target(host, port)
        manual = [p for p in self.node.config.manual_peers if p.get("host") != host]
        manual.append({"host": host, "port": port, "name": payload.get("name") or ""})
        self.node.config.manual_peers = manual
        try:
            self.node.config.save()
        except OSError:
            pass
        return {"ok": True, "peer": peer.to_json()}

    def identity_merge(self, payload: dict[str, Any]) -> dict[str, Any]:
        """★ 2026-11-04（B 第一阶段）面板上"疑似同一台设备，是否合并？"的人工确认入口。

        请求体：{"keep": "<保留的 node_id/device_id>", "drop": "<被并掉的>"}。
        **不存在自动调用**：辅助证据（同一蓝牙 MAC + 同一 AP）只写进 status.identity.hints，
        人点了这个接口才合并；合并后旧 id 全部降级成 aliasIds，路由一条都不删。
        """
        keep = str(payload.get("keep") or "").strip()
        drop = str(payload.get("drop") or "").strip()
        if not keep or not drop:
            raise ApiError("identity merge 需要 keep 和 drop 两个设备标识", 400)
        result = self.node.identity_merge(keep, drop)
        if not result.get("ok"):
            raise ApiError(str(result.get("reason") or "合并失败"), 404)
        return result

    def relation_merge(self, payload: dict[str, Any]) -> dict[str, Any]:
        """★ v2.27（用户第 6 条）：关系图里拖动两个气泡重叠 → 确认后合并。"""
        a = str(payload.get("a") or "").strip()
        b = str(payload.get("b") or "").strip()
        if not a or not b:
            raise ApiError("relation merge 需要 a 和 b 两个气泡标识", 400)
        result = self.node.relation_merge(a, b, str(payload.get("a_name") or ""),
                                          str(payload.get("b_name") or ""))
        if not result.get("ok"):
            raise ApiError(str(result.get("reason") or "合并失败"), 400)
        return result

    def relation_split(self, payload: dict[str, Any]) -> dict[str, Any]:
        """★ v2.27（用户第 6 条）：合并后的「拆开」入口。"""
        key = str(payload.get("key") or payload.get("node_id") or payload.get("bt") or "").strip()
        if not key:
            raise ApiError("relation split 需要 key", 400)
        result = self.node.relation_split(key, str(payload.get("name") or ""))
        if not result.get("ok"):
            raise ApiError(str(result.get("reason") or "拆开失败"), 404)
        return result

    def remove_peer(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Forget a device the user no longer wants in the list.

        Two cases matter:
          * a **manually added** entry (wrong IP typed in, a guest that left) - it is
            removed from the registry *and* from config, so it does not come back on
            the next start;
          * a **discovered** node - it is dropped from the registry, but an active
            peer will simply reappear on its next beacon (about 2 s). The response
            says which case happened so the page can explain it instead of lying.
        """
        target = str(payload.get("node_id") or payload.get("id") or "").strip()
        if not target:
            raise ApiError("missing node_id")

        peer = self.node.registry.get(target) or self.node.registry.resolve(target)
        if peer is None:
            raise ApiError("no such device: %s" % target, 404)

        was_manual = peer.manual
        host = peer.host
        node_id = peer.node_id

        removed = self.node.registry.remove(node_id)
        if not removed and host:
            removed = self.node.registry.remove("manual:" + host)

        # Drop it from the manual peer list too, otherwise a restart re-adds it.
        manual = [p for p in self.node.config.manual_peers if p.get("host") != host]
        changed = len(manual) != len(self.node.config.manual_peers)
        self.node.config.manual_peers = manual
        if changed:
            try:
                self.node.config.save()
            except OSError:
                pass

        # Stop any traffic aimed at the removed device.
        try:
            self.node.apply_routes()
        except Exception:
            pass

        return {
            "ok": True,
            "removed": node_id,
            "was_manual": was_manual,
            "note": "已永久删除（手动添加的设备）" if was_manual else "已从列表移除；如果它还开着，几秒后会重新被发现",
        }

    # ── 端口保存后自动重启（2026-11-01 用户要求）────────────────────────────
    @staticmethod
    def _strip_port_args(argv: list[str]) -> list[str]:
        """去掉命令行里的三个端口参数，让重启后的进程从**新配置**读端口。

        只用于 ``exe serve`` 这种调试/脚本启动方式；用户双击的正常形态没有参数。
        支持 ``--web-port 50930`` 和 ``--web-port=50930`` 两种写法。
        """
        out: list[str] = []
        skip = False
        for item in argv:
            if skip:
                skip = False
                continue
            if item in ("--web-port", "--audio-port", "--discovery-port"):
                skip = True
                continue
            if item.startswith(("--web-port=", "--audio-port=", "--discovery-port=")):
                continue
            out.append(item)
        return out

    def _schedule_restart(self) -> tuple[bool, str]:
        """保存端口后，等本进程退出再由一个独立进程把同一个 exe 拉起来。

        为什么要等退出：端口在进程启动时绑死（尤其是面板端口 / 手机长连接端口
        web+1），不退出就不可能换端口。为什么要独立进程：本进程一退，
        单实例互斥体才释放；先起新进程会被它自己判定"已有实例"而退出。

        只在**打包后的 exe** 且调用方明确给了 `restart_argv` 时执行；
        源码运行 / 单元测试 / 双节点自检 `restart_argv=None` → 直接返回 blocked。
        返回值第二位是**为什么没重启**（写进接口返回值，真机上一眼就能查）。
        """
        if self.restart_argv is None:
            return False, "not-enabled"
        if os.name != "nt":
            return False, "not-windows"
        try:
            # ★ 2026-11-01：`_is_frozen` 是 **AudioMixingApi** 的方法（和 build_info 同一份口径）；
            #   写成 WebUI._is_frozen() 会 AttributeError → 被下面吞成 not-frozen，
            #   真机上表现为"保存成功但从不自动重启"。必须用 self。
            if not self._is_frozen():
                return False, "not-frozen"
        except Exception:
            return False, "not-frozen"
        argv = list(self.restart_argv)
        if argv and argv[0] != "serve":
            return False, "unsupported-argv"
        try:
            from .tray import _real_exe

            exe = str(_real_exe() or "")
        except Exception:
            exe = ""
        if not exe or not os.path.isfile(exe):
            return False, "exe-not-found"
        args = self._strip_port_args(argv) if argv else []
        cwd = os.path.dirname(exe) or os.getcwd()

        def psq(value: str) -> str:
            return "'" + str(value).replace("'", "''") + "'"

        start = "Start-Process -FilePath %s -WorkingDirectory %s" % (psq(exe), psq(cwd))
        if args:
            start += " -ArgumentList @(%s)" % ",".join(psq(a) for a in args)
        script = (
            "$targetPid = %d; "
            "while (Get-Process -Id $targetPid -ErrorAction SilentlyContinue) "
            "{ Start-Sleep -Milliseconds 250 }; "
            "Start-Sleep -Milliseconds 400; %s"
        ) % (os.getpid(), start)
        try:
            import subprocess

            # ★ 2026-11-01 真机自测：**不要加 DETACHED_PROCESS(0x8)**。
            #   PowerShell 在没有控制台时（DETACHED_PROCESS）会直接退出 / 不执行，
            #   实测 0x8 和 0x208 都不产出任何结果；只留 CREATE_NEW_PROCESS_GROUP(0x200)
            #   时，父进程退出后它仍然活着并把新 exe 拉起来（用文件探针逐种 flag 验证过）。
            flags = 0x00000200   # CREATE_NEW_PROCESS_GROUP
            subprocess.Popen(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script],
                creationflags=flags, close_fds=True,
            )
        except Exception as exc:
            self.node.note("自动重启的辅助进程没有起来：%s" % exc)
            return False, "spawn-failed"

        def exit_soon() -> None:
            # 先让这次 HTTP 响应完整发出去（页面要显示"正在重启"），再退。
            time.sleep(0.8)
            os._exit(0)

        threading.Thread(target=exit_soon, name="audiomixing-restart", daemon=True).start()
        self.node.note("端口已保存：正在自动重启 乐桥AUDIO MIXING（等待本进程退出后由辅助进程拉起）")
        return True, ""

    def rotate_access_token(self) -> str:
        """换一个新的局域网写操作令牌；旧令牌立即失效。"""
        self.access_token = secrets.token_urlsafe(9)
        return self.access_token

    def set_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        # 整个事务串行：锁必须覆盖“读旧名单→修改→save”，不能只包 save。
        with self._settings_lock:
            return self._set_settings_locked(payload)

    def _set_settings_locked(self, payload: dict[str, Any]) -> dict[str, Any]:
        node = self.node
        # ★ 2.46.29：同一请求可能同时带频道、静音和音源等字段。前面的字段先改了
        #   内存，后面的非法值/端口占用/写盘失败会抛错；若不回滚，客户端收到 400
        #   却发现频道已切换，而且下一次普通保存会把这次“失败”的状态落盘。
        #   在入口做快照：列表/字典也复制，回滚不会被后续 append 绕过。
        settings_snapshot = {
            key: (list(value) if isinstance(value, list)
                  else dict(value) if isinstance(value, dict)
                  else value)
            for key, value in vars(node.config).items()
        }
        runtime_snapshot = (
            str(getattr(node, "name", "")),
            str(getattr(node.sender, "node_name", "")),
            str(getattr(node.beacon, "name", "")) if node.beacon is not None else None,
        )
        save_state = {"completed": False}
        pending_before = (dict(self._pending_ports)
                          if self._pending_ports is not None else None)
        try:
            return self._apply_settings_payload(payload, save_state)
        except Exception:
            # 已经成功写盘后，后续刷新失败不能把内存回滚成和磁盘相反的状态。
            if not save_state["completed"]:
                self._restore_settings_snapshot(settings_snapshot)
                self._pending_ports = pending_before
                setattr(node.config, "_pending_ports", pending_before)
                node.name, node.sender.node_name, beacon_name = runtime_snapshot
                if node.beacon is not None and beacon_name is not None:
                    node.beacon.name = beacon_name
                try:
                    node.apply_routes()
                except Exception:
                    pass
                for buf in getattr(node.receiver, "buffers", {}).values():
                    try:
                        buf.target_frames = float(node.config.jitter_ms) * 48
                    except Exception:
                        pass
            raise

    def _restore_settings_snapshot(self, snapshot: dict[str, Any]) -> None:
        # 只恢复快照里已有的字段；不删除运行期动态挂到 config 上的其他属性。
        # 列表/字典在入口已复制，这里整体替换即可，旧引用不会再被后续逻辑修改。
        for key, value in snapshot.items():
            setattr(self.node.config, key, value)

    def _apply_settings_payload(self, payload: dict[str, Any],
                                save_state: dict[str, bool]) -> dict[str, Any]:
        node = self.node
        changed: list[str] = []
        smart_effect: dict[str, Any] | None = None
        for key in ("name", "codec", "source_device", "sink_device", "accept_unknown"):
            if key in payload:
                setattr(node.config, key, payload[key])
                changed.append(key)
                if key == "name":
                    node.name = str(payload[key])
                    node.sender.node_name = node.name
                    if node.beacon is not None:
                        node.beacon.name = node.name
        # ★ 2026-10-18 用户（图2）：「「正在发送的手机自动播放」就是蓝牙的「智连」」——
        #   原来这里还有一个 auto_play（面板上那个全局勾）可以改，现在整块删掉：
        #   收不收下某台设备送来的声音，只由那张卡片上的「智连」决定（局域网 smart_link /
        #   蓝牙 autoconnect，两张名单都在这下面各自处理）。
        # ★ 2.46.25（用户 图3）：频道工作状态改成一个三选一的大键（收听 / 未工作 / 广播）。
        #   以前面板同时提交 `broadcast` + `listen` 两个布尔值，下面的互斥逻辑会按
        #   "先看到哪个"来回把另一个关掉，结果两边都不对 —— 这就是"互斥一直没做好"。
        #   现在以 `channel_mode` 为唯一真相：一次只落一个状态，严格互斥。
        if "channel_mode" in payload:
            mode = str(payload.get("channel_mode") or "").strip().lower()
            if mode not in ("listen", "off", "broadcast"):
                raise ApiError("channel_mode 只能是 listen / off / broadcast", 400)
            want_broadcast = mode == "broadcast"
            want_listen = mode == "listen"
            if (want_broadcast != bool(node.config.broadcast)
                    or want_listen != bool(node.config.listen)):
                node.config.broadcast = want_broadcast
                node.config.listen = want_listen
                changed.extend(["broadcast", "listen"])
        elif "broadcast" in payload or "listen" in payload:
            # 兼容命令行/旧页面：两个布尔值同时出现时"广播优先"，一次定死，
            # 不再像以前那样先写一个再被另一个回写。
            want_broadcast = bool(payload.get("broadcast", node.config.broadcast))
            want_listen = bool(payload.get("listen", node.config.listen))
            # ★ 2.46.28：只提交 listen=true 是旧客户端明确要切到收听。若仍把
            #   未提交的 broadcast 按当前 true 计入，下面的“广播优先”会把这次
            #   请求重新压回广播，旧面板/脚本就永远无法退出广播。两个字段同时
            #   出现时仍保持广播优先；只提交 listen=false 时不主动关闭广播。
            if ("listen" in payload and "broadcast" not in payload
                    and want_listen):
                want_broadcast = False
            if want_broadcast:
                want_listen = False
            elif want_listen:
                want_broadcast = False
            if (want_broadcast != bool(node.config.broadcast)
                    or want_listen != bool(node.config.listen)):
                node.config.broadcast = want_broadcast
                node.config.listen = want_listen
                changed.extend(["broadcast", "listen"])
        if "local" in payload:
            node.config.local = bool(payload["local"])
            changed.append("local")
        if "channel_mute" in payload:
            # 逐台设备的「听 / 不听」：channel_mute={"node_id": "...", "listen": false}
            spec = payload.get("channel_mute") or {}
            if not isinstance(spec, dict):
                raise ApiError("channel_mute 需要 {\"node_id\": ..., \"listen\": true/false}", 400)
            node_key = str(spec.get("node_id") or "").strip()
            if not node_key:
                raise ApiError("channel_mute 缺少 node_id", 400)
            want_listen = bool(spec.get("listen", True))
            before = [str(x) for x in (node.config.channel_muted or []) if str(x).strip()]
            # ★ 2.46.28：历史上可能按旧 node_id / device_id / host 存过多个键。
            #   只删本次提交的 node_id，会留下仍命中收包过滤的旧别名，导致用户
            #   点了“听”却恢复不了。增删都按这台设备的完整身份集合处理。
            mute_keys = {node_key.strip().lower()}
            try:
                mute_keys.update(node._channel_mute_identity_keys(node_key))
            except Exception:
                pass
            kept = [x for x in before if x.strip().lower() not in mute_keys]
            if not want_listen:
                kept.append(node_key)
            if kept != before:
                node.config.channel_muted = kept
                changed.append("channel_muted")
        if "launch_at_login" in payload or "autostart_method" in payload:
            # ★ v2.36：开关与方式一起处理。换方式时 set_windows_autostart 会先把旧方式
            #   清干净再写新的 —— 两种方式永远只留一种，不会开机起两次。
            want = bool(payload.get("launch_at_login", node.config.launch_at_login))
            method = str(payload.get("autostart_method",
                                     getattr(node.config, "autostart_method", "registry"))
                         or "registry").strip().lower()
            if method not in _AUTOSTART_METHODS:
                raise ApiError("开机自启动方式只能是 registry 或 startup", 400)
            if want != bool(node.config.launch_at_login) \
                    or method != getattr(node.config, "autostart_method", "registry"):
                if want:
                    # ★ v2.38：换方式前先把各处的本程序登记归一，避免新旧并存。
                    normalize_autostart(method)
                ok, err = set_windows_autostart(want, method)
                if not ok:
                    raise ApiError(err, 500)
            old_method = getattr(node.config, "autostart_method", "registry")
            node.config.launch_at_login = want
            node.config.autostart_method = method
            changed.append("launch_at_login")
            if method != old_method:
                changed.append("autostart_method")
        if "open_panel_on_start" in payload:
            want = str(payload["open_panel_on_start"] or "none").strip().lower()
            if want not in ("none", "simple", "full"):
                raise ApiError("open_panel_on_start 只能是 none、simple 或 full", 400)
            node.config.open_panel_on_start = want
            changed.append("open_panel_on_start")
        if "smart_link" in payload:
            # ★ 2026-11-04（A 硬规则）：广播模式不允许和智连组合。
            #   广播开着时只能从名单里删，不能新增；UI 也会把按钮置灰。
            old_keys = {str(x).strip().lower() for x in (node.config.smart_link or [])}
            raw_keys = {str(x).strip().lower() for x in (
                [payload["smart_link"]] if isinstance(payload.get("smart_link"), str)
                else (payload.get("smart_link") or [])) if str(x).strip()}
            if node.config.broadcast and (raw_keys - old_keys):
                raise ApiError("广播模式不能和智连组合：智连只服务具名点对点。请先关闭广播。", 409)
        if "smart_link" in payload:
            # ★ 2026-10-18 用户第 6 条：每台设备一个「智连」，**默认空 = 一台都不自动**
            #   （用户原话「默认关闭」）。这里收的是**整张名单**，和设备卡片的 autoconnect 同一套做法。
            #   它取代了原来的两个旧口径：全局总开关 auto_accept_listen、
            #   以及"关过一次就永不再自动"的黑名单 listen_optout（后者正是"电脑送音手机不自动收"
            #   那条真机反馈的根因，已随这次改动一起删掉）。
            raw = payload["smart_link"]
            if isinstance(raw, str):
                raw = [raw]
            if not isinstance(raw, list):
                raise ApiError("smart_link must be a list of device ids or names")
            node.config.smart_link = [str(x).strip() for x in raw if str(x).strip()][:16]
            changed.append("smart_link")
            # ★ 2026-11-01 用户：「电脑的智连不是真实反馈，功能不完整」。
            #   旧实现只写名单：按钮已经变色，实际却要等下一包统计/下一轮清扫才动。
            #   这里立刻按新名单建/撤自动收听（对端正在送声音时当场就听得到）。
            try:
                smart_effect = node.apply_smart_link_now()
            except Exception as exc:
                smart_effect = {"error": str(exc)}
                node.note("「智连」立刻生效失败：%s" % exc)
        if "channel_gain" in payload:
            node.config.channel_gain = max(0.0, min(4.0, float(payload["channel_gain"])))
            changed.append("channel_gain")
        if "phone_volume_mode" in payload:
            # ★ 2026-11-04（Q2）：手机音量二次叠加：auto（自动判定）/ off（强制关）/ on（强制开）。
            want = str(payload["phone_volume_mode"] or "auto").strip().lower()
            if want not in ("auto", "off", "on"):
                raise ApiError("phone_volume_mode 只能是 auto、off 或 on", 400)
            node.config.phone_volume_mode = want
            changed.append("phone_volume_mode")
            # 立刻按新口径重算已有播放端的系数（不等下一轮调和，用户当场看到数变化）。
            try:
                node.apply_routes()
            except Exception as exc:
                node.note("「手机音量二次叠加」立即生效失败：%s" % exc)
        if "phone_silent_vol_policy" in payload:
            # ★ 2026-11-08（用户方案）：静音档乘数策略 internal_only / last_nonzero。
            want = str(payload["phone_silent_vol_policy"] or "internal_only").strip().lower()
            if want not in ("internal_only", "last_nonzero"):
                raise ApiError("phone_silent_vol_policy 只能是 internal_only 或 last_nonzero", 400)
            node.set_phone_silent_vol_policy(want)
            changed.append("phone_silent_vol_policy")
            try:
                node.apply_routes()
            except Exception as exc:
                node.note("「静音档乘数策略」立即生效失败：%s" % exc)
        if "quality_preset" in payload:
            # ★ 2.46.13：默认自动（auto）；手动三档只作为高级兜底。
            want = str(payload["quality_preset"] or "").strip().lower()
            if want not in ("auto", "smooth", "balanced", "high"):
                raise ApiError("quality_preset 只能是 auto、smooth、balanced 或 high", 400)
            node.set_quality_preset(want)
            changed.append("quality_preset")
            try:
                node.apply_routes()
            except Exception as exc:
                node.note("「音质档位」立即生效失败：%s" % exc)
        if "listen_quality" in payload:
            # ★ 2.46.12：手机网页版听众音质（省电 / 均衡 / 音质）。
            want = str(payload["listen_quality"] or "").strip().lower()
            if want not in ("saver", "balanced", "quality"):
                raise ApiError("listen_quality 只能是 saver、balanced 或 quality", 400)
            node.config.listen_quality = want
            changed.append("listen_quality")
        if "link_preference" in payload:
            # ★ 2.46.4：点对点链路偏好（auto / wired / wireless）。
            want = str(payload["link_preference"] or "").strip().lower()
            if want not in ("auto", "wired", "wireless"):
                raise ApiError("link_preference 只能是 auto、wired 或 wireless", 400)
            node.set_link_preference(want)
            changed.append("link_preference")
        if "usb_auto" in payload:
            # ★ 2.46.8：把原值交给 set_usb_auto 归一（字符串 "false" 不能变成开）。
            node.set_usb_auto(payload["usb_auto"])
            changed.append("usb_auto")
        if "usb_tether" in payload:
            # ★ 2026-12-19：是否允许自动开 USB 网络共享（默认关，避免改整机路由）。
            node.set_usb_tether(payload["usb_tether"])
            changed.append("usb_tether")
        if "channel_sources" in payload:
            raw = payload["channel_sources"]
            if isinstance(raw, str):
                raw = [raw]
            if not isinstance(raw, list):
                raise ApiError("channel_sources must be a list of device names")
            wanted = [str(x).strip() for x in raw if str(x).strip()][:8]
            # ★ 这里收下的名字必须是【这台电脑现在真的能采到的设备】。
            # 网络上的另一台设备（手机/电脑）不是本机的音源 —— 用户很自然地把
            # "要广播给谁"理解成了"音源是谁"，把手机名选了进来，于是广播永远没有音源、
            # 一个字节都不发，而界面上没有任何地方告诉他。所以这里不再"静默存入"。
            try:
                local = node._local_capture_names()
            except Exception:
                local = set()
            bad = [name for name in wanted if name.lower() not in local
                   and not node._is_system_sound_token(name)]
            if bad:
                reasons = node._explain_selectors(bad)
                raise ApiError(
                    "这些名字不是这台电脑上的采集设备，不能当「广播我的声音」的音源：%s"
                    % reasons,
                    400,
                    {"rejected": bad, "reasons": reasons},
                )
            node.config.channel_sources = wanted
            changed.append("channel_sources")
        # ★ 2.46.9：抖动缓冲必须在这里处理。上一版它被错误地缩进到了下面
        #   「autoconnect 已下线」的 raise 之后 —— 永远不会执行，设置页里改
        #   抖动缓冲完全没反应（也没有任何报错）。
        if "jitter_ms" in payload:
            try:
                jitter = float(payload["jitter_ms"])
            except (TypeError, ValueError):
                raise ApiError("jitter_ms 必须是数字", 400)
            jitter = max(rtpaudio.JITTER_MIN_MS,
                         min(rtpaudio.JITTER_MAX_MS, jitter))
            node.config.jitter_ms = jitter
            for buf in node.receiver.buffers.values():
                buf.target_frames = jitter * 48
            changed.append("jitter_ms")
        # ★ 2.46.21：电脑「静音送音」—— 本机端点静音，远端照常收。
        if "send_muted" in payload:
            node.config.send_muted = bool(payload["send_muted"])
            changed.append("send_muted")
        if "autoconnect" in payload:
            # ★ v2.42：蓝牙「智连」已整条下线（和「打开」重复），旧面板/旧脚本再发
            #   这个字段时不再落盘 —— 明确告诉调用方它没了，而不是静默写入一份没人读的配置。
            raise ApiError("蓝牙「智连」已下线：请用蓝牙卡片上的「打开 / 关闭」")
        # 端口自定义：别的软件占着端口、或同一局域网多人各用一套时，
        # 用户可以在「设置」页里改成自己机器空闲的端口。
        # ★ 端口在进程启动时就绑死了，所以这里只落盘，返回 restart_required，
        #   由用户重启 乐桥AUDIO MIXING 后再生效 —— 绝不假装"已经生效"。
        wanted_ports: dict[str, int] = {}
        for key, label in (("web_port", "面板端口"),
                           ("audio_port", "音频端口（UDP）"),
                           ("broadcast_port", "广播端口（UDP，独立于点对点）"),
                           ("discovery_port", "发现端口（UDP）")):
            if key not in payload:
                continue
            try:
                value = int(payload[key])
            except (TypeError, ValueError):
                raise ApiError("%s 必须是 1024–65534 的整数" % label, 400)
            if not 1024 <= value <= 65534:
                raise ApiError("%s 只能在 1024–65534 之间（%d 不可用）" % (label, value), 400)
            wanted_ports[key] = value
        # 记下运行中那份的真实端口：下面只是临时改成新值写盘，写完必须还原。
        previous_ports = {k: getattr(node.config, k)
                          for k in ("web_port", "audio_port", "broadcast_port", "discovery_port")}
        real_port_changes: dict[str, int] = {}
        # 对“本次明确提交的端口”计算是否需要重启。若它与当前运行值相同、但磁盘上
        # 还有更早的待重启值，本次提交表示用户要取消那次修改，仍然要提示重启。
        pending_before_ports = dict(self._pending_ports or {})
        if wanted_ports:
            current = {
                "web_port": int(node.config.web_port),
                "audio_port": int(node.config.audio_port),
                "broadcast_port": int(node.config.broadcast_port),
                "discovery_port": int(node.config.discovery_port),
            }
            current.update(wanted_ports)
            # ★ 2.42.2：广播端口必须与点对点端口分开；改了点对点口就自动跟着 +1。
            if "audio_port" in wanted_ports and "broadcast_port" not in wanted_ports:
                # ★ 2.46.10：65534 没有下一个端口可作广播端口 —— 不挡住就会把
                #   broadcast_port 写成 65535，保存"成功"、重启却绑不上。
                if current["audio_port"] >= 65534:
                    raise ApiError("音频端口 65534 没有下一个端口可作广播端口，"
                                   "请改成 65533 或更小", 400)
                current["broadcast_port"] = current["audio_port"] + 1
                wanted_ports["broadcast_port"] = current["broadcast_port"]
            if len(set(current.values())) != len(current):
                raise ApiError("四个端口不能重复：面板 %d / 点对点 %d / 广播 %d / 发现 %d"
                               % (current["web_port"], current["audio_port"],
                                  current["broadcast_port"], current["discovery_port"]), 400)
            # 面板端口 +1 是手机长连接端口（引擎自己也要绑它），一起查重。
            if current["web_port"] + 1 in (current["audio_port"], current["broadcast_port"],
                                           current["discovery_port"]):
                raise ApiError("面板端口 +1（%d）被点对点/广播/发现端口占用了，换一个面板端口"
                               % (current["web_port"] + 1), 400)
            # ★ 2026-11-01：保存后会**自动重启**，所以必须先把"新端口能不能真的绑上"
            #   查清楚。旧实现只校验范围和重复，端口被别的程序占着也会返回"保存成功"；
            #   重启后启动失败，用户看到的就是"端口改了，但软件打不开"。
            #   没变的端口跳过：本进程现在还合法地占着它。
            real_port_changes = {k: v for k, v in wanted_ports.items()
                                 if v != previous_ports[k]
                                 or k in pending_before_ports}
            if real_port_changes:
                from . import ports as _port_guard

                for key, value in real_port_changes.items():
                    # 取消待重启修改、目标就是当前运行端口时，本进程正合法占着它，
                    # 不能再按“新端口”做空闲检查。
                    if int(value) == int(previous_ports[key]):
                        continue
                    if key == "web_port":
                        if not _port_guard._tcp_free(value) or not _port_guard._tcp_free(value + 1):
                            raise ApiError(
                                "面板端口 %d（或它 +1 的 %d）已被别的程序占用，"
                                "换一个空闲的再保存" % (value, value + 1), 400)
                    elif not _port_guard._udp_free(value):
                        raise ApiError(
                            "%s %d 已被别的程序占用，换一个空闲的再保存"
                            % ("音频端口" if key == "audio_port" else "发现端口", value), 400)
            for key, value in wanted_ports.items():
                setattr(node.config, key, value)
                if key in real_port_changes:
                    changed.append(key)
        # ★ 只改磁盘，不改"正在跑的这份"：端口在启动时绑死了，把运行中的
        #   config.web_port 改成新值会让信标/面板横幅立刻广播一个还没监听的端口，
        #   对端照着连就是空白。运行中的值保持原样，重启后从磁盘读新端口。
        if wanted_ports:
            # 以本次明确提交的端口为准重新计算待重启差异；全部等于运行值时清空。
            # 必须在 save() 前更新 Config 的保存兼容表，否则旧 pending 会覆盖
            # 用户本次“改回当前端口/取消待重启”的明确请求。
            self._pending_ports = {
                key: int(value) for key, value in wanted_ports.items()
                if int(value) != int(previous_ports[key])
            } or None
            setattr(node.config, "_pending_ports", self._pending_ports)
        try:
            # 嵌入到别的宿主里时由宿主注入保存路径；独立运行时走 Config 默认路径。
            # strict=True：端口是用户主动保存的，写盘失败必须如实报错。
            # Config.save() 会自动应用当前 pending 表；普通请求不带端口时即保留
            # 此前等待重启的新值。这里再显式应用本次 wanted，双保险。
            save_ports = dict(previous_ports)
            if self._pending_ports:
                save_ports.update(self._pending_ports)
            save_ports.update(wanted_ports)
            for key, value in save_ports.items():
                setattr(node.config, key, value)
            node.config.save(getattr(self, "config_save_path", None), strict=True)
        except OSError as exc:
            raise ApiError("could not save config: %s" % exc, 500)
        finally:
            for key, value in previous_ports.items():
                setattr(node.config, key, value)
        save_state["completed"] = True
        # ★ 2026-11-01 用户：「修改端口号后自动重启」。
        #   只有真的改了端口才重启；原样点一次保存（页面现在只提交发现端口，
        #   但命令行/测试也可能带三个）不能平白把正在跑的程序重启一遍。
        restart_scheduled, restart_blocked = (
            self._schedule_restart() if real_port_changes else (False, "no-port-change"))
        node.refresh_devices(force=True)
        node.apply_routes()
        return {"ok": True, "changed": changed, "config": node.config.to_json(),
                "smart_effect": smart_effect,
                "restart_required": bool(real_port_changes),
                "restart_scheduled": restart_scheduled,
                "restart_blocked": restart_blocked,
                "restart_note": (
                    "端口已保存，正在自动重启；面板端口如果也改了，新窗口会打开在新地址。"
                    if restart_scheduled else
                    ("端口已保存，请手动重启 乐桥AUDIO MIXING 后生效。"
                     if real_port_changes else "端口没有变化。")),
                "pending_ports": dict(real_port_changes)}

    # ★ 2026-11-04（第 8 条）：测连通按钮与 POST /api/ping 一起下线（安卓端不回 PING/PONG，结果无参考价值）。

    def test_tone(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Play a short tone on a local sink device — the 'can I hear it?' button."""
        seconds = min(10.0, float(payload.get("seconds", 2.0)))
        device = str(payload.get("device") or "")
        freq = float(payload.get("freq", 440.0))
        from .audio import base as audio_base
        from .audio.format import CHANNELS, SAMPLE_RATE, make_tone

        spec = self.node.default_sink_spec()
        if device:
            # `device` may name another backend's device (e.g. "null"), which a WASAPI
            # spec cannot open - and the silent null sink is exactly what a phone-path
            # check wants, so it must be reachable here.
            spec = audio_base.spec_for_selector(spec, device)
        try:
            sink = audio_base.open_sink(spec)
            sink.start()
        except Exception as exc:
            raise ApiError("could not open %s: %s" % (spec.get("device"), exc), 500)
        frames = 480
        tone = make_tone(freq, int(seconds * SAMPLE_RATE), 0.25, CHANNELS)
        written = 0
        tap = self.node.tap

        def run() -> None:
            nonlocal written
            # Paced: the sink takes a whole block immediately and buffers what the
            # device has not accepted, so an unpaced loop would dump the whole tone in
            # one go and have it dropped as backlog (the tone was nearly inaudible).
            # Every block is also mirrored to the listener tap, which makes this button
            # the way to check that a phone can hear this machine.
            written = audio_base.write_paced(sink, tone, frames_per_block=frames, on_block=tap.publish)
            time.sleep(0.3)
            sink.stop()

        threading.Thread(target=run, name="audiomixing-tone", daemon=True).start()
        return {"ok": True, "device": spec.get("device"), "seconds": seconds, "freq": freq}


# --------------------------------------------------------------------------
# HTTP plumbing
# --------------------------------------------------------------------------

# --------------------------------------------------------------------------
# WebSocket plumbing for the phone listener
# --------------------------------------------------------------------------

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def ws_accept(key: str) -> str:
    """The Sec-WebSocket-Accept value for a client's Sec-WebSocket-Key (RFC 6455)."""
    digest = hashlib.sha1((key + WS_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def _ws_read_frame(conn: Any, max_len: int = 1 << 20) -> tuple[int, bytes] | None:
    """读一个**客户端发来**的 WebSocket 帧，返回 (opcode, payload)；连接断了返回 None。

    项目里原来只有"服务端往浏览器发"这一条路（/ws/audio 是单向的），所以一直没有
    读帧的代码。手机直连这条通道是双向的，必须真的解析：客户端帧一定带掩码，
    长度有三种编码，SDP 还可能被分片（continuation 0x0）—— 这里都按 RFC 6455 处理。
    """
    def read_exact(n: int) -> bytes | None:
        buf = b""
        while len(buf) < n:
            try:
                chunk = conn.recv(n - len(buf))
            except OSError:
                return None
            if not chunk:
                return None
            buf += chunk
        return buf

    head = read_exact(2)
    if head is None:
        return None
    b0, b1 = head[0], head[1]
    opcode = b0 & 0x0F
    fin = bool(b0 & 0x80)
    masked = bool(b1 & 0x80)
    length = b1 & 0x7F
    if length == 126:
        ext = read_exact(2)
        if ext is None:
            return None
        length = struct.unpack(">H", ext)[0]
    elif length == 127:
        ext = read_exact(8)
        if ext is None:
            return None
        length = struct.unpack(">Q", ext)[0]
    if length > max_len:
        return None
    mask = b""
    if masked:
        got = read_exact(4)
        if got is None:
            return None
        mask = got
    payload = b""
    if length:
        payload = read_exact(length)
        if payload is None:
            return None
        if mask:
            payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))

    # 分片：把后续的 continuation 帧拼起来（控制帧不参与拼接）
    if not fin and opcode in (0x1, 0x2):
        chunks = [payload]
        total = len(payload)
        first = opcode
        while True:
            nxt = _ws_read_frame(conn, max_len=max_len)
            if nxt is None:
                return None
            op2, pay2 = nxt
            total += len(pay2)
            if total > max_len:
                return None
            chunks.append(pay2)
            if op2 != 0x0:          # 控制帧：丢掉，继续等续帧
                continue
            break
        return first, b"".join(chunks)
    return opcode, payload


def ws_frame(payload: bytes, opcode: int = 0x2) -> bytes:
    """One server->client frame. Server frames are never masked."""
    header = bytearray([0x80 | opcode])
    size = len(payload)
    if size < 126:
        header.append(size)
    elif size < 65536:
        header.append(126)
        header += struct.pack(">H", size)
    else:
        header.append(127)
        header += struct.pack(">Q", size)
    return bytes(header) + payload


def ws_text_payload(data: bytes) -> str:
    """解析一个客户端 WebSocket 文本帧（浏览器发的帧一定带掩码）。

    ★ 2.46.12：听众页在连接内切换音质档位时会发一帧 JSON 文本；这里只负责
    把长度/掩码拆掉并解成 UTF-8。不是文本帧、长度不对、解码失败都返回空串，
    调用方当作“没有控制消息”即可，绝不能因此断开音频。
    """
    if not data or (data[0] & 0x0F) != 0x1:
        return ""
    try:
        ln = data[1] & 0x7F
        off = 2
        if ln == 126:
            ln = int.from_bytes(data[2:4], "big")
            off = 4
        elif ln == 127:
            ln = int.from_bytes(data[2:10], "big")
            off = 10
        masked = bool(data[1] & 0x80)
        if masked:
            mask = data[off:off + 4]
            off += 4
        body = bytearray(data[off:off + ln])
        if masked:
            for i in range(len(body)):
                body[i] ^= mask[i % 4]
        return bytes(body).decode("utf-8")
    except (IndexError, UnicodeDecodeError):
        return ""


# 并发上限：每条连接一个线程，局域网里有人乱开连接不能把线程数顶爆。
# 64 足够（一台手机 ≈ 2 条：面板 + 音频/长连接；家庭/小办公室远远用不完）。
MAX_CONNECTIONS = 64


class _BoundedHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer + 连接数上限（排队的连接直接关掉，不建线程）。"""

    daemon_threads = True
    request_queue_size = 128

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)

    def process_request(self, request, client_address) -> None:
        if not self._slots.acquire(blocking=False):
            try:
                request.close()
            except OSError:
                pass
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


class _Handler(BaseHTTPRequestHandler):
    server_version = "AudioMixing"
    sys_version = ""
    # ★ 2.54.29：启用 HTTP/1.1 keep-alive。原来默认 HTTP/1.0 —— 面板每 800ms 拉几次接口
    #   都要新建/关闭 TCP 连接，本机 127.0.0.1 瞬间堆几百个 TIME_WAIT 临时端口（实测约 90~450），
    #   既占系统动态端口（UU远程等 P2P 软件也在这段范围大量绑定端口）又白白耗 CPU。
    #   现在浏览器复用同一批连接；有请求体但没读完就提前拒绝的分支会显式 close_connection。
    protocol_version = "HTTP/1.1"
    api: AudioMixingApi
    quiet = True
    # 给每个连接的请求/响应一个上限：慢连接（Slowloris）不能永远占着一个线程。
    # 音视频长连接由自己的循环负责，不会因为这一条被掐断（它们要么持续 send，
    # 要么由 select 守着读）。
    timeout = 30

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003 - stdlib signature
        if not self.quiet:
            super().log_message(fmt, *args)

    def version_string(self) -> str:
        """别把 Python 补丁号挂在 Server 头上（那等于给扫描器报菜名）。"""
        return self.server_version

    def _origin_ok(self) -> bool:
        """只接受同源请求；没有 Origin 的（手机 App / curl / 本机）照旧。

        说明：这是给"任意网页都能跨域读/写面板"补的锁，不是鉴权 ——
        写操作的鉴权见 `_write_allowed`（本机免令牌，局域网设备要带令牌）。
        """
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return True
        if origin == "null":
            return False
        try:
            parsed = urlparse(origin)
        except ValueError:
            return False
        if parsed.scheme not in ("http", "https"):
            return False
        host = (self.headers.get("Host") or "").strip().lower()
        return bool(host) and parsed.netloc.lower() == host

    def _write_allowed(self, parsed) -> bool:
        """★ 2.46.23：写操作只信任本机，局域网设备必须带访问令牌。

        为什么不等同于"Host 白名单"：白名单只防 DNS rebinding，同一 Wi-Fi 下的
        任何设备仍然能打开面板改路由/改设备。令牌只在本机页面（/api/config，
        且仅回环/本机 IP 才返回）显示，局域网设备要用户手动抄一次。
        令牌可用 `X-AudioMixing-Token` 头或 `?token=` 传入。
        """
        if _is_local_client(self.client_address[0]):
            return True
        provided = (self.headers.get("X-AudioMixing-Token") or "").strip()
        if not provided:
            provided = str((parse_qs(parsed.query).get("token") or [""])[0]).strip()
        expected = str(getattr(self.api, "access_token", "") or "")
        return bool(provided and expected and hmac.compare_digest(provided, expected))

    def _bad_host(self) -> bool:
        """Host 只认本机/局域网地址；不认域名（防 DNS rebinding）。"""
        if _host_allowed(self.headers.get("Host") or ""):
            return False
        self._json(403, {"error": "Host 不被允许：请用本机或局域网 IP 访问"})
        return True

    # -- helpers -----------------------------------------------------------
    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        # 不再发 Access-Control-Allow-Origin: * —— 那会让任意网站读到面板数据。
        # 面板/手机页/下载都是同源，不需要 CORS。
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Referrer-Policy", "no-referrer")
        if self.close_connection:
            # ★ 2.54.29：提前拒绝且请求体没读时连接必须断开；显式告诉客户端别复用。
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, obj: Any) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8"), "application/json; charset=utf-8")

    def _send_apk(self) -> None:
        """Hand the phone the app itself, over the same LAN the audio uses."""
        apk = apk_path()
        if apk is None:
            self._json(404, {"error": "这台电脑上还没有手机端安装包（AudioMixing-mic.apk）"})
            return
        try:
            # The same bytes the version stamp describes, from one place.
            data = apk.read_bytes()
        except OSError as exc:
            self._json(500, {"error": "读取安装包失败: %s" % exc})
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/vnd.android.package-archive")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", content_disposition(apk_display_name(apk)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _send_update_apk(self) -> None:
        """★ 2026-12-19：把手机安装包流给低版本手机 / 需要缓存新 APK 的电脑。"""
        try:
            pkg = self.api.update_apk_path()
        except Exception:
            pkg = None
        if pkg is None:
            self._json(404, {"error": "这台电脑没有可提供的手机安装包"})
            return
        try:
            size = pkg.stat().st_size
            fh = open(pkg, "rb")
        except OSError as exc:
            self._json(500, {"error": "读取手机安装包失败: %s" % exc})
            return
        try:
            info = self.api.update_phone_apk_info()
            name = str(info.get("filename") or updater.apk_filename(info.get("version") or ""))
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.android.package-archive")
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", content_disposition(name))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command == "HEAD":
                return
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            try:
                fh.close()
            except OSError:
                pass

    def _send_update_package(self) -> None:
        """★ 2026-12-19：把当前打包好的 exe 流给低版本电脑（只读，供自动更新拉取）。"""
        try:
            pkg = self.api.update_package_path()
        except Exception:
            pkg = None
        if pkg is None:
            self._json(404, {"error": "这台电脑没有可提供的更新包（源码运行或找不到 exe）"})
            return
        try:
            size = pkg.stat().st_size
            fh = open(pkg, "rb")
        except OSError as exc:
            self._json(500, {"error": "读取安装包失败: %s" % exc})
            return
        try:
            manifest = self.api.update_manifest()
            name = str(manifest.get("filename") or updater.package_filename(manifest.get("version") or ""))
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", content_disposition(name))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command == "HEAD":
                return
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            try:
                fh.close()
            except OSError:
                pass

    def _mic_stream(self, parsed) -> None:
        """Accept a block of PCM16 mono from a phone and queue it as a capture device.

        Content-Length rather than a WebSocket or chunked body: a phone can post a fixed
        100 ms block ten times a second over one keep-alive connection, which needs no
        framing code on either side - and the very same endpoint serves the browser page
        and the native Android app.
        """
        from .audio.backends import netmic as netmic_backend

        query = parse_qs(parsed.query)
        name = (query.get("name") or ["手机"])[0].strip()[:64] or "手机"
        try:
            rate = int((query.get("rate") or ["48000"])[0] or 48000)
        except ValueError:
            rate = 48000
        if not 8000 <= rate <= 192000:
            # 采样率决定重采样器的比例；让远端随手填个天文数字没有意义。
            self.close_connection = True       # ★ 2.54.29：请求体未读，不能复用连接
            self._json(400, {"error": "rate 必须在 8000–192000 之间"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > 4_000_000 or length % 2:
            self.close_connection = True       # ★ 2.54.29：请求体未读，直接断开连接
            self._json(400, {"error": "expected a PCM16 body with an even byte count"})
            return
        body = self.rfile.read(length)
        if query.get("probe"):
            # A connectivity check from the phone app. It answers "can you hear me"
            # without becoming a device: registering it put a fake entry called
            # "连接测试" into every picker, and a one-click add wrote it into the config.
            self._json(200, {"ok": True, "probe": True, "bytes": len(body)})
            return
        known = netmic_backend.MICS.get(name)
        mic = netmic_backend.MICS.get(name)
        if mic is None or mic.device_rate != rate:
            try:
                mic = netmic_backend.open_mic(name, rate)
            except ValueError as exc:
                # 槽位满了：这是远端的名字，不能让它无限建下去。
                self._json(429, {"error": str(exc)})
                return
        if known is None:
            # First data from a phone: do not wait for the next poll to start playing it.
            try:
                self.api.node.wake()
            except Exception:
                pass
        frames = mic.push(body)
        state = mic.describe()
        self._json(200, {"ok": True, "frames": frames, "queued_frames": state["queued_frames"],
                         "dropped_frames": state["dropped_frames"]})

    def _stream_pcm(self, query: str = "") -> None:
        """把本机正在播放的声音按固定块长推给手机（PCM16，档位可配）。

        ★ 2.46.12：`?q=saver|balanced|quality` 可覆盖全局默认；响应头带上
        真实采样率/声道/块长，手机端不用猜。
        """
        conn = self.connection
        tap = self.api.node.tap
        qv = str((parse_qs(query or "").get("q") or [""])[0]).strip().lower()
        quality = normalize_listen_quality(
            qv or getattr(self.api.node.config, "listen_quality", DEFAULT_LISTEN_QUALITY))
        fmt = listen_format(quality)
        block = int(fmt["block_bytes"])
        sid = tap.subscribe()
        try:
            conn.sendall(
                (
                    "HTTP/1.1 200 OK\r\n"
                    "Content-Type: application/octet-stream\r\n"
                    "Transfer-Encoding: chunked\r\n"
                    "Cache-Control: no-store\r\n"
                    "X-Quality: %s\r\n"
                    "X-Sample-Rate: %d\r\n"
                    "X-Channels: %d\r\n"
                    "X-Block-Bytes: %d\r\n"
                    "Connection: close\r\n\r\n" % (
                        quality, int(fmt["rate"]), int(fmt["channels"]), block)
                ).encode("ascii")
            )
        except OSError:
            tap.unsubscribe(sid)
            return
        self.close_connection = True
        try:
            while True:
                payload = tap.drain(sid)
                if payload:
                    pcm = listen_pcm(payload, quality)
                    for off in range(0, len(pcm), block):
                        piece = pcm[off : off + block]
                        if len(piece) != block:
                            continue
                        # 分块传输：十六进制长度 + CRLF + 数据 + CRLF
                        conn.sendall(b"%x\r\n" % len(piece) + piece + b"\r\n")
                else:
                    time.sleep(0.005)
        except OSError:
            pass
        finally:
            tap.unsubscribe(sid)

    def _websocket_audio(self, query: str = "") -> None:
        """Stream this node's output to a browser as raw PCM16, over WebSocket.

        Not plain request/response: audio is continuous, and a browser has no UDP
        socket at all, so it can never join the audio plane itself. The tap is filled
        by the render loop, which means a phone hears exactly what this node plays -
        no second audio path, and no extra latency beyond the socket.
        """
        key = self.headers.get("Sec-WebSocket-Key", "")
        if not key or "websocket" not in (self.headers.get("Upgrade") or "").lower():
            self._json(400, {"error": "this endpoint speaks websocket"})
            return
        conn = self.connection
        try:
            # Written by hand so the status line is HTTP/1.1, which some browsers
            # insist on for an upgrade, regardless of the server's default version.
            conn.sendall(
                (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    "Sec-WebSocket-Accept: %s\r\n\r\n" % ws_accept(key)
                ).encode("ascii")
            )
        except OSError:
            return
        self.close_connection = True

        tap = self.api.node.tap
        sid = tap.subscribe()
        block_s = 480 / 48000.0
        # ★ 2.46.12：档位可由 `?q=` 指定（默认读配置）。WebSocket 拿不到响应头，
        #   所以先发一帧文本把真实格式告诉页面，之后才是固定块长的二进制音频。
        qv = str((parse_qs(query or "").get("q") or [""])[0]).strip().lower()
        quality = normalize_listen_quality(
            qv or getattr(self.api.node.config, "listen_quality", DEFAULT_LISTEN_QUALITY))
        fmt = listen_format(quality)
        block = int(fmt["block_bytes"])
        try:
            preamble = json.dumps({
                "type": "format", "quality": quality, "label": fmt["label"],
                "rate": int(fmt["rate"]), "channels": int(fmt["channels"]),
                "block_bytes": block, "kbps": fmt["kbps"],
            }, ensure_ascii=False).encode("utf-8")
            conn.sendall(ws_frame(preamble, opcode=0x1))
        except OSError:
            tap.unsubscribe(sid)
            return
        try:
            while True:
                payload = tap.drain(sid)
                if payload:
                    # 一块一块地重切，保证客户端每次收到的长度完全一样。
                    pcm = listen_pcm(payload, quality)
                    for off in range(0, len(pcm), block):
                        piece = pcm[off : off + block]
                        if len(piece) == block:
                            conn.sendall(ws_frame(piece))
                # Read whatever the client sent (close/ping) so it cannot pile up.
                ready, _, _ = select.select([conn], [], [], 0)
                if ready:
                    data = conn.recv(4096)
                    if not data:
                        break
                    opcode = data[0] & 0x0F
                    if opcode == 0x8:  # close
                        break
                    if opcode == 0x9:  # ping -> empty pong
                        conn.sendall(ws_frame(b"", opcode=0xA))
                    elif opcode == 0x1:
                        # ★ 2.46.12：听众页在连接内切换档位（不重连、不断流）。
                        try:
                            msg = json.loads(ws_text_payload(data) or "{}")
                            q2 = normalize_listen_quality(msg.get("quality"))
                            if msg.get("type") == "quality" and q2 != quality:
                                quality = q2
                                fmt = listen_format(quality)
                                block = int(fmt["block_bytes"])
                                conn.sendall(ws_frame(json.dumps({
                                    "type": "format", "quality": quality,
                                    "label": fmt["label"], "rate": int(fmt["rate"]),
                                    "channels": int(fmt["channels"]),
                                    "block_bytes": block, "kbps": fmt["kbps"],
                                }, ensure_ascii=False).encode("utf-8"), opcode=0x1))
                        except (ValueError, KeyError):
                            pass
                time.sleep(block_s)
        except (OSError, ValueError):
            pass
        finally:
            tap.unsubscribe(sid)

    def _read_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            self.close_connection = True   # ★ 2.54.29：长度不明，不能继续复用连接
            raise ApiError("invalid Content-Length")
        if length <= 0:
            return {}
        if length > MAX_BODY:
            self.close_connection = True   # ★ 2.54.29：请求体没读就拒收，必须断开
            raise ApiError("request too large", 413)
        raw = self.rfile.read(length)
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError("invalid JSON: %s" % exc)
        if not isinstance(obj, dict):
            raise ApiError("body must be a JSON object")
        return obj

    # -- verbs -------------------------------------------------------------
    def do_OPTIONS(self) -> None:  # noqa: N802
        # 不做跨域预检：本机页面/手机页都是同源，不需要 CORS。
        # 任意网站发来的预检会因为没有 ACAO 而被浏览器自己拦下。
        self._send(204, b"", "text/plain")

    def do_GET(self) -> None:  # noqa: N802
        if self._bad_host():
            return
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        try:
            if path == "/api/broadcast":
                # Am I broadcasting? is a per-phone question while the transport switch
                # is global, so the answer is both. Showing the global flag on every
                # phone made one phone's decision appear on all of them.
                node = self.api.node
                who = str((parse_qs(parsed.query).get("name") or [""])[0]).strip()
                sources = [str(s).strip() for s in node.config.channel_sources if str(s).strip()]
                excluded = [str(s).strip() for s in getattr(node.config, "broadcast_excluded", [])]
                self._json(200, {
                    "broadcast": bool(node.config.broadcast),
                    "mine": bool(who) and who in sources and who not in excluded,
                    "name": who,
                    "sources": sources,
                })
                return
            if path in ("/", "/index.html"):
                self._send(200, index_html().encode("utf-8"), "text/html; charset=utf-8")
                return
            # ★ 2026-12-14：多语言 / 多主题的共享运行时（PC 面板 + 手机网页共用同一份）。
            #   白名单形式，不接受任意路径 —— 别让这个静态入口变成读文件的通道。
            if path.startswith("/ui/"):
                name = path[len("/ui/"):]
                if name in _UI_ASSETS:
                    body = ui_asset(name)
                    if body is None:
                        self._send(404, b"ui asset missing", "text/plain; charset=utf-8")
                    else:
                        self._send(200, body.encode("utf-8"), _UI_ASSETS[name])
                    return
            if path in ("/listen", "/listen.html", "/radio"):
                self._send(200, listen_html().encode("utf-8"), "text/html; charset=utf-8")
                return
            # ★ v2.27（用户第 9 条）：手机 2.15 已能独立完成广播（SendFanout 直接发给
            #   所有在线对端，不借电脑转发信令），所以 /p2p、/p2p.html、/direct 三个入口
            #   一并下线。★ v2.33（Q2）：net/p2p.py、房间表与信令处理已整块删除，
            #   这里保留 410 只为让旧客户端立刻拿到"入口已移除"而不是 404。
            if path in ("/p2p", "/p2p.html", "/direct") or path == "/ws/p2p":
                self._send(410, b"p2p entry removed in v2.27", "text/plain; charset=utf-8")
                return
            if path == "/ws/audio":
                self._websocket_audio(parsed.query)
                return
            if path == "/api/bluetooth":
                # parsed.query is the raw string here; the dict comes from parse_qs, as
                # every other handler does. Asking a string for a key was an
                # AttributeError, which the panel showed as 读取失败.
                refresh = str((parse_qs(parsed.query).get("refresh") or [""])[0]).lower() in (
                    "1", "true", "yes")
                if refresh:
                    # A real listing starts a PowerShell process and takes about three
                    # seconds, and this endpoint is reachable by anything on the LAN. A
                    # button press is fine, a loop is not.
                    global _LAST_FORCED_BT
                    now = time.monotonic()
                    if now - _LAST_FORCED_BT < 5.0:
                        refresh = False
                    else:
                        _LAST_FORCED_BT = now
                # ★ 2026-12-18 用户：「蓝牙模块老是进去的很慢」——除了枚举脚本从 4.5 秒
                #   压到约 0.4 秒，这里再避免无谓的重枚举：
                #   · 握着连接时枚举会扰动正在保持的 A2DP 连接，缓存放长到 600 秒；
                #   · 平时 20 秒（与引擎后台刷新同频），面板每 2.5 秒的轮询基本都命中缓存。
                # ★ 2.54.29：只有点「刷新」(force) 才同步起 PowerShell 枚举；其余轮询
                #   立即回上次缓存（毫秒级）并在后台刷新（60 秒一次 / 握着连接 600 秒），
                #   避免每 20 秒把 HTTP 线程和系统卡住 0.4~3 秒。
                bt_max_age = 600.0 if bluetooth.held_count() else 60.0
                if refresh:
                    devices = bluetooth.list_devices_cached(max_age=bt_max_age, force=True)
                else:
                    bluetooth.request_refresh_async(max_age=bt_max_age)
                    devices = bluetooth.cached_devices()
                pending = not bluetooth.cache_ready()
                # ★ 2026-11-04（第 3 条）：配对列表为空时，原因由**服务端按真实状态**
                #   算好（无适配器 / 蓝牙关闭 / 已打开但未配对），前端只负责显示。
                #   这样文案不会再把"蓝牙没开"说成"没配对"。
                try:
                    radio = bluetooth.radio_state(force=refresh)
                    empty_reason = "" if (devices or pending) else bluetooth.empty_reason()
                except Exception:
                    radio, empty_reason = {}, ""
                self._json(200, {
                    "available": bluetooth.available(),
                    "pending": pending,
                    "devices": devices,
                    "radio": radio,
                    "empty_reason": empty_reason,
                    # ★ v2.41.3「常开」：长期放行名单（设备 id），面板据此显示第三态按钮。
                    "always": [str(x) for x in
                               (getattr(self.api.node.config, "bt_always", None) or [])
                               if str(x).strip()],
                    # ★ ④ 手机点过「走蓝牙」的记录：电脑这边去连它连成没连成，
                    #   面板 ⑦ 那张卡直接把结果写出来，用户不用猜。
                    "requests": self.api.bluetooth_requests(),
                })
                return
            if path in ("/mic", "/mic.html", "/microphone"):
                self._send(200, mic_html().encode("utf-8"), "text/html; charset=utf-8")
                return
            if path in ("/app", "/app.html", "/phone"):
                self._send(200, app_html().encode("utf-8"), "text/html; charset=utf-8")
                return
            if path == "/api/app":
                apk = apk_path()
                info = apk_info()
                self._json(200, {
                    "available": apk is not None,
                    "size_mb": round(apk.stat().st_size / 1048576.0, 1) if apk else 0,
                    "size_kb": round(apk.stat().st_size / 1024.0, 1) if apk else 0,
                    # A stamp on the file itself: "did the web page give me the new build?"
                    # had no answer on screen, so it was guessed at.
                    "built_at": (datetime.fromtimestamp(apk.stat().st_mtime).strftime("%m-%d %H:%M")
                                 if apk else ""),
                    # 用户看到的下载名带版本号（第 6 条），与 Content-Disposition 一致。
                    "name": apk_display_name(apk) if apk else "",
                    # Hash the exact bytes the download serves, and name the file, so the
                    # stamp can never describe a different build than the one you get.
                    "sha1": (info or {}).get("sha1", ""),
                    "path": (info or {}).get("path", ""),
                    "bytes": (info or {}).get("bytes", 0),
                })
                return
            if path in ("/app/download", "/app/AudioMixing-mic.apk",
                        "/app/AudioMixing-手机版.apk",
                        "/app/AudioMixing-手机版-v%s.apk" % __phone_version__,
                        "/app/wavelink-mic.apk"):
                self._send_apk()
                return
            if path == "/api/mic":
                from .audio.backends import netmic as netmic_backend

                # active(), not every slot: a phone that stopped keeps its slot so it
                # can come back without disturbing the reader, but it must not stay in
                # the list - a dead entry looks exactly like a broken one.
                # active() takes the module lock itself, so it must never be called
                # from inside that lock: a plain Lock is not reentrant, and the second
                # acquisition wedged this thread forever - which took the whole node
                # down with it (every other thread waits on the same lock).
                live_mics = netmic_backend.active()
                live = [m.describe() for m in live_mics]
                live_names = {m.name for m in live_mics}
                with netmic_backend._LOCK:
                    quiet = [m.describe() for m in netmic_backend.MICS.values()
                             if m.bytes_in > 0 and m.name not in live_names]
                self._json(200, {"mics": live, "stopped": quiet})
                return
            # Dead-simple text endpoints. They exist so a phone that fails to render the
            # real page can be tested with something that cannot fail on the client:
            # no JavaScript, no CSS, no relative resources.
            if path in ("/ping", "/test"):
                self._send(
                    200,
                    (
                        "乐桥AUDIO MIXING OK\n"
                        "server=%s\n"
                        "web_port=%d\n"
                        "time=%s\n"
                        "\n"
                        "If you can read this on the phone, the network path and HTTP are fine,\n"
                        "and the problem is in rendering the full page instead.\n"
                        % (
                            self.api.node.name,
                            self.api.node.config.web_port,
                            time.strftime("%Y-%m-%d %H:%M:%S"),
                        )
                    ).encode("utf-8"),
                    "text/plain; charset=utf-8",
                )
                return
            if path == "/plain":
                # An intentionally CSS/JS-free page: proves HTML rendering works too.
                self._send(
                    200,
                    (
                        "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
                        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
                        "<title>乐桥AUDIO MIXING 测试页</title></head><body>"
                        "<h1>乐桥AUDIO MIXING 可以访问</h1>"
                        "<p>这个页面没有任何 JavaScript 和 CSS。你能看到这段文字，说明：</p>"
                        "<ul><li>手机和电脑网络互通</li><li>HTTP 正常</li><li>页面能渲染</li></ul>"
                        "<p>那问题就在完整控制台的脚本渲染上，请把这句话告诉我。</p>"
                        "<p>节点: %s &nbsp; 端口: %d</p>"
                        "</body></html>"
                        % (_html.escape(str(self.api.node.name)), self.api.node.config.web_port)
                    ).encode("utf-8"),
                    "text/html; charset=utf-8",
                )
                return
            if path == "/api/status":
                self._json(200, self.api.status())
                return
            if path == "/api/theme":
                self._json(200, self.api.theme())
                return
            if path == "/api/update/manifest":
                self._json(200, self.api.update_manifest())
                return
            if path == "/api/update/status":
                self._json(200, self.api.update_status())
                return
            if path == "/api/update/package":
                self._send_update_package()
                return
            if path == "/api/update/apk":
                self._send_update_apk()
                return
            if path == "/api/automations":
                want_dev = str((parse_qs(parsed.query).get("devices") or ["0"])[0]).strip().lower() in ("1", "true", "yes")
                self._json(200, self.api.automations(with_devices=want_dev))
                return
            if path == "/api/guide":
                # 「快速上手」四步自检：结论 + 一键修。判定全部复用引擎里已有的口径。
                self._json(200, self.api.guide())
                return
            if path == "/api/peers":
                self._json(200, self.api.peers())
                return
            if path == "/api/routes":
                self._json(200, self.api.routes())
                return
            if path == "/api/mcp/config":
                self._json(200, self.api.mcp_config())
                return
            if path == "/api/devices":
                self._json(200, self.api.devices())
                return
            if path == "/api/streams":
                self._json(200, self.api.streams())
                return
            if path == "/api/logs":
                self._json(200, self.api.logs())
                return
            if path == "/api/firewall":
                # ★ 以前 GET 也执行放行脚本：任意网页一个 <img src=".../api/firewall">
                #   就能弹 UAC。现在只允许 POST（页面按钮本来就是 POST）。
                self._json(405, {"error": "放行防火墙只能用 POST"})
                return
            if path == "/api/firewall/result":
                # ★ 2.54.31：一键修复放行脚本的完成状态（只读结果文件）。
                self._json(200, self.api.firewall_result())
                return
            if path in ("/diagnose", "/diagnose.html"):
                # 单独一页，纯文本放在 pre 里，附一个返回监控的入口。
                # 不用新窗口链接（应用窗口会把它拦掉，点了没反应），也不依赖脚本。
                data = self.api.diagnose()
                body = render_diagnose_html(data)
                self._send(200, body.encode("utf-8"), "text/html; charset=utf-8")
                return
            if path == "/api/diagnose/bundle":
                data, name = self.api.diagnose_bundle()
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Content-Disposition", content_disposition(name))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)
                return
            if path == "/api/zone":
                # ★ 2026-12-20「私域」：GET 返回本机档位 + 在线设备卡片档位。
                self._json(200, self.api.node.zone_status())
                return
            if path == "/api/audio/recover":
                # 会重开播放端，属于写操作：只允许 POST（页面和托盘都用 POST）。
                self._json(405, {"error": "恢复声音只能用 POST"})
                return
            if path == "/api/diagnose":
                data = self.api.diagnose()
                self._send(200, data["text"].encode("utf-8"),
                           "text/plain; charset=utf-8")
                return
            if path == "/api/netcheck":
                self._json(200, self.api.netcheck())
                return
            if path == "/api/monitor/disconnect":
                # ★ 2.46.9：GET 分支曾经引用未定义的 `method`（NameError → 500）。
                #   断开是写操作，只允许 POST；GET 直接说清楚。
                self._json(405, {"error": "断开只能用 POST"})
                return
            if path == "/qr":
                # 手机上扫一下就进来，省得手输 IP。参数 what=listen|app，
                # 地址用访问这个页面时用的那个主机名，天然就是局域网地址。
                from urllib.parse import parse_qs as _parse_qs

                query = _parse_qs(parsed.query)
                what = (query.get("what") or ["listen"])[0]
                # 一律用局域网地址：在电脑上用 127.0.0.1 打开监控页时，
                # 如果用请求里的地址生成二维码，手机扫了会连到自己，永远打不开。
                host = _lan_host(self.api, self.headers.get("Host") or "")
                # listen=手机当喇叭 app=装手机端（p2p 入口已于 v2.27 下线）
                tail = {"app": "/app"}.get(what, "/listen")
                target = "http://%s%s" % (host or "127.0.0.1:17800", tail)
                png = _qr_png(target)
                if png is None:
                    self._json(503, {"error": "二维码库不可用"})
                    return
                self._send(200, png, "image/png")
                return
            if path == "/audio.pcm":
                # 手机 APK 用的低门槛入口：普通 HTTP 分块传输，读就行。
                self._stream_pcm(parsed.query)
                return
            if path == "/api/multiout":
                node = self.api.node
                out = node.multi_out.stats()
                # ★ 2026-11-17 蓝牙卡顿：面板每秒轮询原来会把同一份设备清单枚举三次
                #   （available / endpoints / lock 各一次），每次枚举都会打开所有端点
                #   （包括蓝牙）读混音格式。这里只枚举一次，三处共用。
                # ★ 2.46.11：默认走 refresh_devices() 的 4 秒缓存，别再每秒枚举；
                #   声音总控页的「刷新设备」按钮显式带 ?refresh=1 才强制重扫。
                devices_now: list = []
                try:
                    devices_now = node.refresh_devices(
                        force=("refresh=1" in (parsed.query or "")))
                except Exception:
                    devices_now = []
                # ★ Q2：GET 也必须排除「系统默认输出 / 正在采集的那块」。
                #   以前只有 POST 排除，页面刷新后默认设备又出现在列表里，
                #   用户勾上就是"同一路声音被播两遍"——老 BUG「一选默认耳机就炸」。
                out["available"] = node.multi_out.available_devices(devices=devices_now)
                out = _multi_view(node, out)
                # ★ 2026-12-19：锁默认播放 / 还原默认播放 / 重新应用路由整套已移除；
                #   GET 不再计算 lock / endpoints（页面从来没有展示 endpoints，锁控件也删了）。
                # ★ 2026-11-16 按 App 采音：这一段就是详细档左列「APP」的真实数据源。
                try:
                    from .audio import apps as app_mod

                    out["apps"] = app_mod.list_audio_apps()
                except Exception as exc:
                    out["apps"] = {"supported": False,
                                   "reason": "读不到 App 列表：%s" % exc, "apps": []}
                try:
                    spec = node.default_source_spec() or {}
                    out["capture"] = {
                        "device": str(spec.get("device") or ""),
                        "loopback": bool(spec.get("loopback")),
                        "label": ("本机桌面音频" if spec.get("loopback") else "麦克风 / 输入"),
                    }
                except Exception:
                    out["capture"] = {}
                # ★ 2.76：声音总控「采音设备」组需要本机麦克风列表（wasapi 非回环采集端点）。
                mics: list[dict[str, str]] = []
                seen_mics: set[str] = set()
                try:
                    for d in devices_now or []:
                        try:
                            if (str(getattr(d, "kind", "")) != "source"
                                    or str(getattr(d, "backend", "")) != "wasapi"):
                                continue
                            detail = str(getattr(d, "kind_detail", "") or "").lower()
                            if detail in ("loopback", "file", "generated", ""):
                                continue
                            name = str(getattr(d, "name", "") or "").strip()
                            if not name or name.lower() in seen_mics:
                                continue
                            seen_mics.add(name.lower())
                            mics.append({"name": name, "kind_detail": detail})
                        except Exception:
                            continue
                except Exception:
                    mics = []
                out["mics"] = mics
                self._json(200, out)
                return
            if path == "/api/apps":
                # 正在出声的 App 列表：音频会话 → PID → 进程名（活跃且非静音）。
                try:
                    from .audio import apps as app_mod

                    self._json(200, app_mod.list_audio_apps())
                except Exception as exc:
                    self._json(200, {"supported": False,
                                     "reason": "读不到 App 列表：%s" % exc, "apps": []})
                return
            if path == "/api/monitor":
                self._json(200, self.api.monitor())
                return
            if path in ("/monitor", "/monitor.html"):
                # ★ 2026-12-19 用户：「这个老的监控界面还是会被激活」——
                #   独立的老监控页不再作为入口；只有控制台 iframe 里的 ?embed=1 才直接渲染内容，
                #   直接访问 /monitor 一律 302 到新控制台的「监控」页（/?pane=monitor）。
                query = parse_qs(parsed.query)
                if str((query.get("embed") or [""])[0]).strip().lower() not in ("1", "true", "yes"):
                    self.send_response(302)
                    self.send_header("Location", "/?pane=monitor")
                    self.send_header("Content-Length", "0")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    return
                self._send(200, monitor_html().encode("utf-8"), "text/html; charset=utf-8")
                return
            if path == "/api/config":
                payload: dict[str, Any] = {
                    "config": self.api.node.config.to_json(),
                    "autostart": autostart_state(getattr(self.api.node.config, "autostart_method", "registry")),
                }
                # ★ 2.46.23：令牌只回给本机（回环/本机 IP）。局域网里的页面拿不到它，
                #   要改设置必须由用户在电脑上抄一次。
                if _is_local_client(self.client_address[0]):
                    payload["access_token"] = str(getattr(self.api, "access_token", "") or "")
                self._json(200, payload)
                return
            if path == "/api/net":
                self._json(200, self.api.network())
                return
            if path == "/healthz":
                # app 键用于启动器"认亲"：同端口的同类软件不能被当成自己人，
                # 否则会误开它的窗口、甚至在接管时杀掉它的进程。
                self._json(200, {"ok": True, "app": "audiomixing",
                                 "uptime_s": round(time.time() - self.api.node.started_at, 1)})
                return
            if path == "/api/favicon.ico":
                self._send(204, b"", "image/x-icon")
                return
            self._json(404, {"error": "not found", "path": path})
        except ApiError as exc:
            # 附带的机器可读字段一起发出去（例如 rejected: 哪些音源名被拒了），
            # 页面才能给出"一键移除"，而不是只把一句话丢给用户。
            body: dict[str, Any] = {"error": str(exc)}
            body.update(getattr(exc, "data", None) or {})
            self._json(exc.status, body)
        except Exception as exc:  # pragma: no cover - defensive
            self._json(500, {"error": "%s: %s" % (type(exc).__name__, exc)})

    def do_POST(self) -> None:  # noqa: N802
        if self._bad_host():
            self.close_connection = True
            return
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")
        if not self._origin_ok():
            # 别的网站发来的写操作一律拒绝（读操作没这个限制，但也不再给 ACAO *）。
            self.close_connection = True       # ★ 2.54.29：请求体未读，断开避免 keep-alive 错位
            self._json(403, {"error": "跨站请求被拒绝（只接受同源）"})
            return
        # ★ 2.46.23：局域网写操作要令牌；手机麦克风推流（/api/mic/stream）是媒体通道，
        #   手机页面上没有地方保存令牌，保持开放（它也改不了任何设置）。
        if path != "/api/mic/stream" and not self._write_allowed(parsed):
            self.close_connection = True
            self._json(403, {
                "error": "局域网写操作需要访问令牌：请在运行本程序的电脑上打开面板，"
                         "到「设置 → 局域网写操作令牌」查看，然后在当前页面填入。",
                "need_token": True,
            })
            return
        try:
            if path == "/api/mic/stream":
                # Binary body, so it must be handled before the JSON reader consumes it.
                self._mic_stream(parsed)
                return
            body = self._read_json()
            if path == "/api/token/rotate":
                # 只允许本机面板换令牌；局域网设备即使拿着旧令牌也不能换。
                if not _is_local_client(self.client_address[0]):
                    self._json(403, {"error": "只有运行本程序的电脑可以更换令牌"})
                    return
                self._json(200, {"access_token": self.api.rotate_access_token()})
                return
            if path == "/api/multiout":
                # 本机多设备输出：勾选几个输出设备就同时响几个。
                # 这里用 body（POST 分支里请求体叫 body，只有 GET 分支叫 payload，
                # 上次照 GET 抄成 payload 就 NameError 了）。
                items = parse_multi_out_devices(body.get("devices"))
                # ★ 2.46.9：拖音量滑杆的请求（?gain=1）走快速路径：只合并增益、不写配置，
                #   否则每 180ms 一次会反复枚举端点 + 写盘。
                gain_only = "gain=1" in self.path
                self.api.node.set_multi_out(items, gain_only=gain_only)
                out = self.api.node.multi_out.stats()
                out = _multi_view(self.api.node, out)
                self._json(200, out)
                return
            if path == "/api/firewall":
                # 放行防火墙。这条必须放在 POST 分支里，因为页面用的是 POST；
                # 之前只写进了 GET 分支，页面点按钮只会拿到 404。
                # ★ 2.54.31：启动管理员批处理失败（如用户取消 UAC / 无管理员权限 / 系统不允许）
                #   必须如实回错，不能假装成功；成功则由批处理写结果文件，诊断页轮询 /api/firewall/result。
                from .tray import FirewallError, add_firewall_rules

                try:
                    bat = add_firewall_rules(strict=True)
                except FirewallError as exc:
                    raise ApiError(str(exc), 500)
                self._json(200, {"ok": True, "bat": bat,
                                 "note": "已请求以管理员身份放行：会先清理旧版本规则，"
                                         "再为当前程序重建 TCP/UDP。若没看到管理员确认窗口，"
                                         "请右键运行 " + bat})
            elif path == "/api/monitor/disconnect":
                # 监控页每行的"断开"：必须放在 POST 分支 —— 页面用的是 POST，
                # 只写进 GET 分支的话点按钮只会拿到 404（放行防火墙踩过同一个坑）。
                # 判定只有一处：api.monitor_disconnect()。
                code, result = self.api.monitor_disconnect(
                    str(body.get("kind") or ""), str(body.get("id") or ""))
                self._json(code, result)
            elif path == "/api/mcp/open":
                # 打开文件属于本机动作；局域网里的手机/别的电脑不能触发。
                import socket
                host = str(self.client_address[0])
                local = host in ("127.0.0.1", "::1", "localhost")
                if not local:
                    try:
                        local = host in set(socket.gethostbyname_ex(socket.gethostname())[2])
                    except OSError:
                        local = False
                if not local:
                    self._json(403, {"ok": False, "error": "AI 控制只允许在本机打开配置文件"})
                else:
                    self._json(200, self.api.mcp_open())
            elif path == "/api/routes":
                self._json(200, self.api.set_routes(body))
            elif path == "/api/routes/add":
                self._json(200, self.api.add_route(body))
            elif path == "/api/routes/update":
                self._json(200, self.api.update_route(body))
            elif path == "/api/routes/delete":
                self._json(200, self.api.delete_route(body))
            elif path == "/api/routes/purge-stale":
                self._json(200, self.api.purge_stale_routes())
            elif path == "/api/peers/add":
                self._json(200, self.api.add_peer(body))
            elif path == "/api/peers/remove":
                self._json(200, self.api.remove_peer(body))
            elif path == "/api/identity/merge":
                self._json(200, self.api.identity_merge(body))
            elif path == "/api/relation/merge":
                self._json(200, self.api.relation_merge(body))
            elif path == "/api/relation/split":
                self._json(200, self.api.relation_split(body))
            elif path == "/api/settings":
                self._json(200, self.api.set_settings(body))
            elif path == "/api/theme":
                self._json(200, self.api.set_theme(body))
            elif path == "/api/automations":
                self._json(200, self.api.set_automations(body))
            elif path == "/api/automations/run":
                self._json(200, self.api.run_automations(body))
            elif path == "/api/automations/share":
                self._json(200, self.api.share_automation_to_phone(body))
            elif path == "/api/automations/share/status":
                self._json(200, self.api.automation_share_status(body))
            elif path == "/api/report":
                # ★ 2026-12-19「我要报官」：只允许运行本程序的这台电脑自己触发
                #   （写本机下载文件夹 + 写本机剪贴板，不能让局域网别的设备远程写）。
                if not _is_local_client(self.client_address[0]):
                    raise ApiError("「我要报官」只能在运行本程序的电脑上使用", 403)
                self._json(200, self.api.report_package())
            elif path == "/api/report/open":
                # 打开刚生成的诊断包所在位置（只打开服务端记住的那份，不接受任意路径）。
                if not _is_local_client(self.client_address[0]):
                    raise ApiError("「打开文件位置」只能在运行本程序的电脑上使用", 403)
                self._json(200, self.api.open_last_report())
            elif path == "/api/update/install":
                # ★ 2026-12-19：收到高版本安装包后必须由本机用户点确认才允许替换 exe；
                #   局域网里的别的设备/浏览器不能远程触发安装。
                if not _is_local_client(self.client_address[0]):
                    raise ApiError("「确认安装并重启」只能在运行本程序的电脑上使用", 403)
                self._json(200, self.api.install_update(body))
            elif path == "/api/guide/fix":
                # 「快速上手」里的"一键修"：换设备 / 试采 / 修广播。一次只做用户点的那一件。
                self._json(200, self.api.guide_fix(body))
            elif path == "/api/bluetooth/connect":
                bluetooth.invalidate_cache()
                self._json(200, bluetooth.connect(str(body.get("id") or "")))
            elif path == "/api/bluetooth/disconnect":
                bluetooth.invalidate_cache()
                # ★ v2.26 第 3 条：合并卡要一次断掉全部历史配对 id。
                ids = body.get("ids")
                # ★ v2.41.3：点「断开」也要把它从「常开」放行名单里摘掉，
                #   否则这次断开了、下次启动又自己挂回去，用户会觉得按钮没生效。
                targets = [str(x) for x in (ids if isinstance(ids, list) and ids
                                            else [body.get("id")]) if x]
                cfg = self.api.node.config
                kept = [x for x in (getattr(cfg, "bt_always", None) or []) if str(x) not in targets]
                if kept != (getattr(cfg, "bt_always", None) or []):
                    cfg.bt_always = kept
                    try:
                        cfg.save()
                    except OSError:
                        pass
                if isinstance(ids, list) and ids:
                    results = [bluetooth.disconnect(str(x)) for x in ids if x]
                    ok = any(bool(item.get("ok")) for item in results)
                    self._json(200, {"ok": ok, "note": "；".join(
                        str(item.get("state") or item.get("error") or "") for item in results)})
                else:
                    self._json(200, bluetooth.disconnect(str(body.get("id") or "")))
            elif path == "/api/bluetooth/cleanup":
                # ★ v2.26 第 3 条：只清本程序的旧记录；Windows 配对删不掉，响应里写明。
                self._json(200, bluetooth.cleanup_stale_records())
            elif path == "/api/bluetooth/always":
                # ★ v2.41.3「常开」：长期放行（只 StartAsync，不 Open），名单单独持久化。
                self._json(200, self.api.bluetooth_always(body))
            elif path == "/api/zone":
                # ★ 2026-12-20「私域」服务端模式：
                #   action = server_on/server_off/set_role/leave/invite/cancel_invite/
                #            respond_invite/apply/cancel_apply/respond_apply/kick/
                #            whitelist_add/remove/clear/trust_add/remove/clear；
                #   仍兼容旧的 {state:0/1/2, mic} 写法。
                try:
                    result = self.api.node.zone_action(body)
                except ValueError as exc:
                    raise ApiError(str(exc), 400)
                self._json(200, result)
            elif path == "/api/audio/recover":
                # 「恢复声音」：重开全部播放端 + 本机广播监听（等同在 Windows 声音里切一次输出）。
                self._json(200, self.api.recover_audio())
            elif path == "/api/mic/gain":
                from .audio.backends import netmic as netmic_backend

                name = str(body.get("name") or "")
                gain = float(body.get("gain") or 1.0)
                if not netmic_backend.set_gain(name, gain):
                    raise ApiError("没有这个网络音源: %s" % name, 404)
            elif path == "/api/broadcast":
                # One call for the phone's 广播 button: put this phone into the channel
                # sources, turn the broadcast on, and play it here too - so every other
                # node and every listening phone hears it. Doing it in one request avoids
                # the phone having to read the config, edit it and write it back.
                node = self.api.node
                turn_on = bool(body.get("on"))
                name = str(body.get("name") or "").strip()
                current = [str(s).strip() for s in node.config.channel_sources if str(s).strip()]
                excluded = [str(s).strip() for s in getattr(node.config, "broadcast_excluded", [])]
                stop_transport = not turn_on and not name
                warning = ""
                if name and turn_on:
                    # 这台手机必须"确实在送声音"才配当音源：它现在要么已经是本机的采集设备，
                    # 要么至少往这台电脑推过音频。否则收下它 = 广播永远没有音源、一个字节都
                    # 不发，而手机那边只看到按钮亮了 —— 缺陷 1 的另一扇门就是这个。
                    try:
                        known = name.lower() in node._local_capture_names() or name.lower() in node._phone_names()
                    except Exception:
                        known = True
                    if not known:
                        warning = ("这台手机现在没有在送声音，没有把它设成音源："
                                   "请先在手机上打开「送声音」，再点「广播我的声音」。")
                        turn_on = False
                if name:
                    if turn_on:
                        # Back in the broadcast, and out of the opt-out list.
                        if name not in current:
                            node.config.channel_sources = current + [name]
                        node.config.broadcast_excluded = [s for s in excluded if s != name]
                    else:
                        # The phone keeps feeding the local mix but leaves the LAN
                        # broadcast, and the opt-out sticks: auto-play must not add it
                        # back a moment later, or the button can never be turned off.
                        node.config.broadcast_excluded = excluded + ([] if name in excluded else [name])
                        try:
                            usable, _missing = node._live_channel_sources()
                        except Exception:
                            usable = [s for s in current if s not in excluded and s != name]
                        if not [s for s in usable if s not in node.config.broadcast_excluded]:
                            stop_transport = True
                if turn_on:
                    node.config.broadcast = True
                    # ★ 2.46.25：广播与收听严格互斥（用户 图3）。
                    node.config.listen = False
                elif stop_transport:
                    node.config.broadcast = False
                if turn_on:
                    node.config.local = True
                node.config.save()
                node.wake()
                sources = [str(s).strip() for s in node.config.channel_sources if str(s).strip()]
                excluded_now = [str(s).strip() for s in getattr(node.config, "broadcast_excluded", [])]
                self._json(200, {"ok": True, "broadcast": node.config.broadcast,
                                 "mine": bool(name) and name in sources and name not in excluded_now,
                                 "sources": sources,
                                 "warning": warning,
                                 "local": node.config.local})
            elif path == "/api/mic/mute":
                from .audio.backends import netmic as netmic_backend

                name = str(body.get("name") or "")
                muted = bool(body.get("muted"))
                if not netmic_backend.set_muted(name, muted):
                    raise ApiError("没有这个网络音源: %s" % name, 404)
                self._json(200, {"ok": True, "name": name, "muted": muted})
            elif path == "/api/test-tone":
                self._json(200, self.api.test_tone(body))
            else:
                self._json(404, {"error": "not found", "path": path})
        except ApiError as exc:
            # 附带的机器可读字段一起发出去（例如 rejected: 哪些音源名被拒了），
            # 页面才能给出"一键移除"，而不是只把一句话丢给用户。
            body: dict[str, Any] = {"error": str(exc)}
            body.update(getattr(exc, "data", None) or {})
            self._json(exc.status, body)
        except Exception as exc:  # pragma: no cover - defensive
            self._json(500, {"error": "%s: %s" % (type(exc).__name__, exc)})


class WebUI:
    """Owns the HTTP server thread."""

    def __init__(self, node, handler_factory: Callable[[], None] | None = None, host: str = "0.0.0.0",
                 port: int | None = None, *, restart_argv: list[str] | None = None) -> None:
        self.node = node
        self.host = host
        self.port = port or node.config.web_port
        self.api = AudioMixingApi(node, web=self, on_routes_changed=self.broadcast_routes,
                                  restart_argv=restart_argv)
        # ★ 2.46.23：每次启动重新生成。只在本机页面显示，重启即失效；
        #   不落盘，避免配置文件被拷走后令牌跟着泄露。
        self.api.access_token = secrets.token_urlsafe(9)
        self.httpd: ThreadingHTTPServer | None = None
        self.raw: RawAudioServer | None = None
        self.thread: threading.Thread | None = None
        self.bound_port = self.port
        self.broadcast_log: list[str] = []
        self.broadcast_at: float = 0.0

    def broadcast_routes(self, routes: list[dict[str, Any]], removed: list[str] | None = None) -> None:
        """Push the same route table to every known peer so the whole LAN agrees.

        Nodes treat this as idempotent state, which makes the system self-healing:
        the next beacon refresh is enough to converge even if a push is lost.
        `removed` names routes the receiver must drop even though it owns them -
        without it, deleting a peer's route here would be undone by its next push.
        """
        self.broadcast_at = time.time()
        gone = [str(x) for x in (removed or [])]

        def run() -> None:
            for peer in self.node.registry.online(include_local=True):
                if not peer.audio_port:
                    continue
                try:
                    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    body = {"routes": routes, "from": self.node.node_id,
                            "epoch": self.node.route_epoch(), "ts": time.time()}
                    if gone:
                        body["removed"] = gone
                    pkt = proto.Packet.control(proto.T_ROUTE, body)
                    sock.sendto(pkt.encode(), (peer.host, peer.audio_port))
                    sock.close()
                    self.broadcast_log.append(
                        "%s pushed %d route(s)%s to %s"
                        % (time.strftime("%H:%M:%S"), len(routes),
                           " (removed %d)" % len(gone) if gone else "", peer.name)
                    )
                except OSError as exc:
                    self.broadcast_log.append("push to %s failed: %s" % (peer.name, exc))
            del self.broadcast_log[:-50]

        threading.Thread(target=run, name="audiomixing-route-push", daemon=True).start()

    def start(self) -> int:
        # ★ 2026-11-06（第 5 条）：用户勾过自启动，就以**当前这份程序**为准重写一次。
        #   exe 被替换或挪了位置后，注册表里的旧路径会指向一个不存在的文件；
        #   每次启动自愈，比要求用户回设置页重勾一遍可靠。只在打包态做（源码态
        #   写的是 launcher.py 的开发路径，不替用户做这个决定）。
        # ★ v2.38（用户）：多版本残留归一放到服务起来之后的后台线程 ——
        #   它要读注册表、跑一次 PowerShell 解析快捷方式，不能挡住面板端口
        #   （verify_exe 的"serve 启动 30s"就是被它拖挂的）。
        #   顺序也必须在上面"以当前 exe 自愈重写"之后，否则会把刚写的那条当重复删掉。
        #   沙箱/自检进程（指定了 AUDIOMIXING_HOME）不碰用户真实的启动项。
        if sys.platform == "win32" and not os.environ.get("AUDIOMIXING_HOME") \
                and _program_exe_path():
            def _normalize_later() -> None:
                try:
                    normalize_autostart(getattr(self.node.config, "autostart_method", "registry"))
                except Exception as exc:
                    _autostart_log("启动时归一扫描失败：%s" % exc)

            threading.Thread(target=_normalize_later, name="audiomixing-autostart",
                             daemon=True).start()
        if sys.platform == "win32" and getattr(self.node.config, "launch_at_login", False) \
                and _program_exe_path():
            try:
                ok, err = set_windows_autostart(
                    True, getattr(self.node.config, "autostart_method", "registry"))
                if not ok:
                    self.node.note("开机自启动没有生效：%s" % err)
            except Exception:
                pass
        handler = type("BoundHandler", (_Handler,), {"api": self.api})
        for attempt in range(10):
            try:
                self.httpd = _BoundedHTTPServer((self.host, self.port + attempt), handler)
                self.bound_port = self.port + attempt
                break
            except OSError:
                continue
        if self.httpd is None:
            raise OSError("could not bind a web port starting at %d" % self.port)
        self.node.config.web_port = self.bound_port
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="audiomixing-web", daemon=True)
        self.thread.start()
        # ★ 2026-12-19：后台检查局域网里有没有更高版本的 Windows 电脑；有就自动把它的
        #   安装包拉到本地并校验（只下载，不安装；安装必须由用户在版本号处确认）。
        try:
            self.api.update_manager.start()
        except Exception as exc:
            self.node.note("启动自动更新检查失败：%s" % exc)
        # The phone's audio arrives on its own plain TCP port, next to the panel. One
        # connection, raw PCM, no request/response per block.
        try:
            self.raw = RawAudioServer(self.node, self.bound_port + 1)
            self.raw.start()
        except Exception as exc:
            # Never silently: a channel that fails to start must say so, or the phone
            # keeps using the slower path with nothing to explain why.
            self.raw = None
            self.node.note("音频长连接通道启动失败：%s: %s" % (type(exc).__name__, exc))
        return self.bound_port

    def stop(self) -> None:
        try:
            self.api.update_manager.stop()
        except Exception:
            pass
        # ★ 2026-11-29（审计第 3 轮）：RawAudioServer 是独立线程、单独占着
        #   bound_port+1，原来 WebUI.stop() 只关 HTTP 服务器，长连接端口一直
        #   留在旧线程手里。同进程重启（面板"重启"/测试/自检）时新实例绑不上，
        #   手机就被迫退回慢的 HTTP 逐块发送，日志里只有一条"通道启动失败"。
        if self.raw is not None:
            try:
                self.raw.stop()
                self.raw.join(timeout=2.0)
            except Exception:
                pass
            self.raw = None
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        if self.thread is not None:
            self.thread.join(timeout=2.0)
            self.thread = None


# --------------------------------------------------------------------------
# The page itself
# --------------------------------------------------------------------------

# The control panel lives in audiomixing/ui/index.html so that editing the UI never
# means editing Python. It is embedded into the executable by tools/build_exe.py
# (`--add-data`); when running from a source checkout it is read from disk. The
# placeholder below is only used if the file is genuinely missing, so the server
# can still explain itself instead of returning a stack trace.
FALLBACK_HTML = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>乐桥AUDIO MIXING</title>
<style>body{background:#0b0e14;color:#e8eef7;font:14px/1.7 system-ui,"Microsoft YaHei";padding:40px;max-width:720px;margin:auto}
code{background:#1a202c;padding:2px 6px;border-radius:4px}a{color:#60a5fa}</style></head><body>
<h2>乐桥AUDIO MIXING 控制台页面文件缺失</h2>
<p>后端正在运行，但没找到 <code>audiomixing/ui/index.html</code>。接口仍然可用：</p>
<ul>
  <li><a href="/api/status">/api/status</a> — 节点状态</li>
  <li><a href="/api/peers">/api/peers</a> — 设备列表</li>
  <li><a href="/api/routes">/api/routes</a> — 路由表</li>
  <li><a href="/api/devices">/api/devices</a> — 本机音频设备</li>
</ul>
<p>如果你是从源码运行，请确认 <code>audiomixing/ui/index.html</code> 存在；<br>
如果是打包版，请重新运行 <code>python tools/build_exe.py</code>。</p>
</body></html>
"""

_INDEX_CACHE: str | None = None


def index_html() -> str:
    """Return the control panel HTML, reading it from disk once."""
    global _INDEX_CACHE
    if _INDEX_CACHE is not None:
        return _INDEX_CACHE

    candidates: list[Path] = []
    # Frozen (PyInstaller): --add-data drops files under sys._MEIPASS.
    base = getattr(sys, "_MEIPASS", None)
    if base:
        candidates.append(Path(base) / "audiomixing" / "ui" / "index.html")
        candidates.append(Path(base) / "ui" / "index.html")
    # Source checkout / installed package.
    candidates.append(Path(__file__).resolve().parent / "ui" / "index.html")

    for path in candidates:
        try:
            if path.is_file():
                _INDEX_CACHE = path.read_text(encoding="utf-8")
                return _INDEX_CACHE
        except OSError:
            continue

    _INDEX_CACHE = FALLBACK_HTML
    return _INDEX_CACHE


def parse_multi_out_devices(raw: Any) -> list[dict]:
    """把 POST /api/multiout 的 devices 列表归一成引擎配置。

    ★ 2.42.1：每路可以接多个音源。显式 sources 列表（哪怕是空）必须原样保留 ——
      空列表代表"这一路没有音源、静音"，绝不能当成"没选 App 就采桌面混音"。
    ★ 2.76：新增麦克风（kind=mic）和域接收（kind=zone）两类音源；输出设备名
      可以是虚拟节点 @zone。
    """
    items: list[dict] = []
    if not isinstance(raw, list):
        return items
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("device") or "").strip()
        if not name:
            continue
        try:
            gain = float(entry.get("gain", 1.0))
        except (TypeError, ValueError):
            gain = 1.0
        try:
            delay = float(entry.get("delay_ms", 0.0))
        except (TypeError, ValueError):
            delay = 0.0
        try:
            app_pid = int(entry.get("app_pid") or 0)
        except (TypeError, ValueError):
            app_pid = 0
        item = {"device": name,
                "gain": max(0.0, min(4.0, gain)),
                "delay_ms": max(0.0, min(2000.0, delay))}
        if isinstance(entry.get("sources"), list):
            parsed: list[dict] = []
            for src in entry["sources"][:8]:
                if not isinstance(src, dict):
                    continue
                kind = str(src.get("kind") or "").strip().lower()
                if kind == "desktop":
                    parsed.append({"kind": "desktop"})
                    continue
                if kind in ("mic", "capture", "device"):
                    device = str(src.get("device") or src.get("name") or "").strip()[:160]
                    if device:
                        parsed.append({
                            "kind": "mic", "device": device,
                            "name": str(src.get("name") or device)[:120],
                        })
                    continue
                if kind == "zone":
                    parsed.append({"kind": "zone"})
                    continue
                if kind != "app":
                    continue
                try:
                    pid = int(src.get("pid") or 0)
                except (TypeError, ValueError):
                    pid = 0
                if pid > 0:
                    parsed.append({"kind": "app", "pid": pid,
                                   "name": str(src.get("name") or "")[:80]})
            item["sources"] = parsed
        else:
            # 旧版请求只有 app_pid：归成一条 App 音源。
            if app_pid > 0:
                item["app_pid"] = app_pid
                item["app_name"] = str(entry.get("app_name") or "")[:80]
        items.append(item)
    return items


def _multi_view(node: Any, out: dict[str, Any]) -> dict[str, Any]:
    """把声音总控状态整理成页面要的形状。

    ★ Q2 改（2026-11-16 用户）：系统默认播放设备永远在列表里、永远算「在听」，
      但它是**直出**（系统自己放，我们不复制），所以：
        · `devices` 第一行固定是它，带 `passthrough: True`；
        · `available` 里不再重复出现；
        · 其它设备才是我们真正开输出、走回环复制的。
    """
    default = ""
    try:
        default = str(node._default_render_name() or "")
    except Exception:
        default = ""
    real = [d for d in (out.get("devices") or [])
            if str(d.get("name") or d.get("device") or "") != default]
    rows: list[dict[str, Any]] = []
    if default:
        rows.append({"name": default, "device": default, "gain": 1.0, "delay_ms": 0.0,
                     "running": True, "passthrough": True,
                     "source": "直出（系统在放）", "sources": [], "source_count": 0,
                     "app_pid": 0, "fallback": ""})
    rows.extend(real)
    out["devices"] = rows
    out["available"] = [n for n in (out.get("available") or []) if n != default]
    out["passthrough"] = default
    out["lock_optional"] = True
    out["playing_now"] = [str(d.get("name") or d.get("device") or "") for d in rows]
    return out


# ★ 2026-12-14：多语言 / 多主题运行时的静态资源白名单（/ui/<名字>）。
#   只认这三个文件，且目录查找规则与 index.html / phone.html 完全一致 ——
#   否则打包成 exe 后页面能打开、脚本却 404（Nuitka onefile 的解包目录和源码目录不是同一个）。
_UI_ASSETS = {
    "kit.js": "application/javascript; charset=utf-8",
    "kit-dict.js": "application/javascript; charset=utf-8",
    "kit-dict-extra.js": "application/javascript; charset=utf-8",
}
_UI_CACHE: dict[str, str] = {}


def ui_asset(name: str) -> str | None:
    """读一份 /ui/ 下的共享前端资源（找不到返回 None，由调用方回 404）。"""
    if name in _UI_CACHE:
        return _UI_CACHE[name]
    candidates: list[Path] = []
    base = getattr(sys, "_MEIPASS", None)
    if base:
        candidates.append(Path(base) / "audiomixing" / "ui" / name)
        candidates.append(Path(base) / "ui" / name)
    candidates.append(Path(__file__).resolve().parent / "ui" / name)
    for path in candidates:
        try:
            if path.is_file():
                _UI_CACHE[name] = path.read_text(encoding="utf-8")
                return _UI_CACHE[name]
        except OSError:
            continue
    return None


def _phone_html(kind: str) -> str:
    """手机端页面：收听和送声音合成同一个界面（用页面内切换，不用两套 UI）。

    两个入口都发同一个 phone.html：
        /listen  → 默认「收听」模式
        /mic     → 默认「送声音」模式
    页面自己按路径判断默认模式（所以这里不需要注入任何东西）。
    """
    cache = _PHONE_CACHE.get(kind)
    if cache is not None:
        return cache

    candidates: list[Path] = []
    base = getattr(sys, "_MEIPASS", None)
    if base:
        candidates.append(Path(base) / "audiomixing" / "ui" / "phone.html")
        candidates.append(Path(base) / "ui" / "phone.html")
    candidates.append(Path(__file__).resolve().parent / "ui" / "phone.html")

    for path in candidates:
        try:
            if path.is_file():
                text = path.read_text(encoding="utf-8")
                _PHONE_CACHE[kind] = text
                return text
        except OSError:
            continue

    _PHONE_CACHE[kind] = FALLBACK_LISTEN_HTML
    return _PHONE_CACHE[kind]


def mic_html() -> str:
    """The phone-facing page that pushes its microphone in as a capture device."""
    return _phone_html("mic")


# ★ 2026-11-04（第 6 条）：交付名必须带版本号（用户实机装错过，分不清 2.11/2.12）。
#   带版本的名字排最前；旧名字只做兜底搜索，避免老目录/老 exe 突然找不到包。
from . import __phone_version__

_APK_NAMES = ("AudioMixing-手机版-v%s.apk" % __phone_version__,
              "AudioMixing-手机版.apk", "AudioMixing-mic.apk", "wavelink-mic.apk")


def apk_display_name(apk: Path | None = None) -> str:
    """下载时对用户显示的文件名：**永远带手机端版本号**。"""
    return "AudioMixing-手机版-v%s.apk" % __phone_version__


def _apk_dirs() -> list[Path]:
    """可能放着手机端安装包的目录，按可靠度排序。

    必须覆盖三种运行形态 —— 2026-10-15 用户现场（手机扫二维码装 App，页面报
    「这台电脑上还没有手机端安装包」）就是这里漏了前两种：
      · 双击 exe：包就在**那颗真 exe 旁边**（桌面上叫 AudioMixing-手机版.apk）。
        注意 Nuitka onefile 下 sys.executable 指向解包出来的临时 python.exe，
        对它取目录必然落空 —— 必须走 _frozen_exe_path()。
      · 源码运行：源码树根目录、audiomixing/ui/、以及 tools/installer_payload（安装器载荷）。
      · PyInstaller 解包：sys._MEIPASS/audiomixing/ui。
    """
    dirs: list[Path] = []
    real = AudioMixingApi._frozen_exe_path()
    if real is not None:
        dirs.append(real.parent)
    base = getattr(sys, "_MEIPASS", None)
    if base:
        dirs.append(Path(base) / "audiomixing" / "ui")
    here = Path(__file__).resolve().parent
    dirs.append(here / "ui")
    dirs.append(here.parent)
    dirs.append(here.parent / "tools" / "installer_payload")
    try:
        dirs.append(Path.cwd())
    except OSError:
        pass
    return dirs


def content_disposition(name: str) -> str:
    """给中文文件名的附件下载造一个**既能用又合法**的 Content-Disposition。

    为什么不能直接把文件名塞进头部：交付链上这颗安装包叫「AudioMixing-手机版.apk」，
    里面有非 ASCII 字符。HTTP 头按 RFC 只允许 ASCII，把 UTF-8 原样写进去，.NET 的
    HttpWebRequest 会直接判成"服务器提交了协议冲突（CR 后面必须是 LF）"，
    某些手机浏览器同样会当成坏响应 —— 用户点下载就失败（2026-10-15 实测）。
    所以：`filename=` 只放 ASCII 兜底名，真名用 RFC 5987 的 `filename*=UTF-8''百分号编码`。
    """
    stem, _dot, ext = str(name or "").rpartition(".")
    ascii_stem = "".join(ch for ch in stem if ch.isascii() and (ch.isalnum() or ch in "-_"))
    # ★ 2026-11-04（第 6 条）：名字加了版本号后，中文被过滤掉会留下两个连着的短横
    #   （「AudioMixing-手机版-v2.13」→「AudioMixing--v213」）。合并成一个再收边。
    while "--" in ascii_stem:
        ascii_stem = ascii_stem.replace("--", "-")
    ascii_stem = ascii_stem.strip("-_. ")          # 「AudioMixing-手机版」→「AudioMixing」，不留孤零零的短横
    ext = "".join(ch for ch in ext if ch.isascii() and ch.isalnum())
    safe = (ascii_stem or "AudioMixing") + ("." + ext if ext else "")
    return 'attachment; filename="%s"; filename*=UTF-8\'\'%s' % (safe, quote(name))


def apk_path() -> Path | None:
    """手机端安装包在哪；找不到返回 None（安装页会给出该把它放哪）。

    为什么是"搜索"而不是一个固定位置：谁编的 APK 都可以丢在 exe 旁边、塞进 ui 目录、
    或者用 AUDIOMIXING_APK 指过来（旧名 WAVELINK_APK 仍然认）。**但搜索本身必须不能抛异常** —— 这里原来是
    `Path(base)` 而 base 在非 PyInstaller 时是 None，于是 `apk_path()` 直接抛
    TypeError，/api/app 跟着 500，安装页只剩一句"还没有安装包"（用户看到的现场）。
    """
    env = os.environ.get("AUDIOMIXING_APK") or os.environ.get("WAVELINK_APK")
    if env:
        try:
            p = Path(env)
            if p.is_file():
                return p
        except (OSError, ValueError):
            pass
    for folder in _apk_dirs():
        for name in _APK_NAMES:
            try:
                p = folder / name
            except (TypeError, ValueError):
                continue
            try:
                if p.is_file():
                    return p
            except OSError:
                continue
    return None


_APP_CACHE: str | None = None


_APK_INFO: dict | None = None
_APK_INFO_KEY: tuple | None = None


def apk_info() -> dict | None:
    """Path, size and sha1 of the app the download actually serves.

    One record, computed once and reused by both /api/app and /app/download: computing it
    separately in each place produced a version stamp that described a different build
    than the file being handed out, which is worse than having no stamp at all.
    """
    global _APK_INFO, _APK_INFO_KEY
    apk = apk_path()
    if apk is None:
        return None
    try:
        stat = apk.stat()
        key = (str(apk), stat.st_mtime_ns, stat.st_size)
    except OSError:
        return None
    if _APK_INFO is not None and _APK_INFO_KEY == key:
        return _APK_INFO
    try:
        data = apk.read_bytes()
    except OSError:
        return None
    _APK_INFO = {
        "path": str(apk),
        "bytes": len(data),
        "sha1": hashlib.sha1(data).hexdigest()[:10],
        "built_at": datetime.fromtimestamp(stat.st_mtime).strftime("%m-%d %H:%M"),
    }
    _APK_INFO_KEY = key
    return _APK_INFO




def _best_local_address(node, report: dict[str, Any]) -> str:
    """这台机器应该对外报哪个局域网地址（面板「本机」栏、二维码、手机直连都用它）。

    ★ 2026-11-03（Q1）：`lan_report()` 的第一块网卡不一定是能连的那块 —— 这台机器上
      第一块是 Hyper-V 默认交换机的 172.26.192.1，而手机在 192.168.0.x，根本连不上。
      选择顺序：
        ① 和「已知对端」同 /24 的地址（有对端时可验证，最可靠）；
        ② 私网网段的物理网卡排序（192.168 优先，10. 次之，172.16~31 最后 ——
           WSL / Hyper-V 默认交换机的地址就在 172 段）；
        ③ 没有可用网卡时退回 127.0.0.1（只在完全离线的机器上出现）。
    """
    import ipaddress

    usable = [i for i in (report.get("interfaces") or [])
              if str(i.get("address") or "").strip()
              and not str(i.get("address")).startswith(("127.", "169.254."))]
    if not usable:
        return "127.0.0.1"
    pref = "auto"
    try:
        pref = str(getattr(node.config, "link_preference", "auto") or "auto").strip().lower()
    except Exception:
        pref = "auto"
    if pref not in ("auto", "wired", "wireless"):
        pref = "auto"
    # ★ 2.46.4：虚拟网卡（Hyper-V / WSL / VPN / 蓝牙 PAN）不参与"手机该连哪个"，
    #   除非整台机器只剩虚拟网卡。
    real = [i for i in usable if str(i.get("type") or "").lower() != "virtual"]
    if real:
        usable = real
    peer_hosts: set[str] = set()
    try:
        for item in (node.registry.snapshot() or []):
            host = str(item.get("host") or "").strip()
            if host:
                peer_hosts.add(host)
    except Exception:
        pass
    try:
        for item in (getattr(node.config, "manual_peers", None) or []):
            host = str((item or {}).get("host") or "").strip()
            if host:
                peer_hosts.add(host)
    except Exception:
        pass
    peer_nets: set[str] = set()
    for host in peer_hosts:
        try:
            peer_nets.add(str(ipaddress.ip_interface("%s/24" % host).network))
        except ValueError:
            continue

    def _link_rank(item: dict[str, Any]) -> int:
        kind = str(item.get("type") or "other").lower()
        if pref == "wireless":
            order = {"wireless": 0, "usb": 1, "wired": 2, "other": 3, "virtual": 4}
        else:
            order = {"usb": 0, "wired": 1, "wireless": 2, "other": 3, "virtual": 4}
        return order.get(kind, 3)

    def _rank(item: dict[str, Any]) -> tuple[int, int, str]:
        addr = str(item.get("address") or "")
        if addr.startswith("192.168."):
            ip_rank = 0
        elif addr.startswith("10."):
            ip_rank = 1
        else:
            ip_rank = 2  # 172.16~31 段（WSL / Hyper-V）和其余公网地址排在最后
        return (_link_rank(item), ip_rank, addr)

    same_subnet = [i for i in usable if str(i.get("subnet") or "") in peer_nets]
    if same_subnet:
        return str(sorted(same_subnet, key=_rank)[0].get("address"))
    # 没有已知对端同网段：按偏好过滤。强制有线但一块有线都没有时，仍然回退到全部，
    # 不能为了"优先"把唯一能用的 Wi-Fi 地址也丢掉。
    if pref == "wired":
        preferred = [i for i in usable if str(i.get("type") or "").lower() in ("usb", "wired")]
    elif pref == "wireless":
        preferred = [i for i in usable if str(i.get("type") or "").lower() == "wireless"]
    else:
        preferred = []
    if preferred:
        usable = preferred
    return str(sorted(usable, key=_rank)[0].get("address"))


def _network_payload(node: Any, report: dict[str, Any]) -> dict[str, Any]:
    """把网卡清单连同"面板该显示哪个地址"一起下发。

    ★ 2026-11-06（真实截图自查）：页面原来直接取 `interfaces` 的第一项，
      这台机器第一项是 172.23.128.1（WSL/Hyper-V 虚拟网卡），面板横幅和
      手机收听地址都印成了它 —— 手机根本连不上，而界面看上去"很正常"。
      服务端已经有 `_best_local_address()`（优先 192.168 / 10、跳过虚拟网卡），
      这里把它作为 `preferred` 一并给前端，前端不再自己猜第一项。
    """
    data = dict(report or {})
    try:
        data["preferred"] = _best_local_address(node, data)
    except Exception:
        data["preferred"] = ""
    return data


def _lan_host(api, fallback: str = "") -> str:
    """这台机器的局域网地址（带网页端口），拿不到就用 fallback。

    只认私有网段的 IPv4：127.0.0.1、公网地址、虚拟网卡（Radmin 之类）都不要，
    因为手机连不上它们。
    """
    port = 17800
    try:
        node = api.node
        port = int(getattr(node.config, "web_port", 0) or 17800)
    except Exception:
        pass
    try:
        from .net import discovery as _disc

        report = _disc.lan_report()
        host = _best_local_address(getattr(api, "node", None), report)
        if host and not host.startswith("127."):
            return "%s:%d" % (host, port)
    except Exception:
        pass
    host = fallback.split(":")[0] if fallback else ""
    if host and not host.startswith("127."):
        return "%s:%d" % (host, port)
    return ""

def _qr_png(text: str) -> bytes | None:
    """把一段文字生成二维码 PNG。库不在就返回 None，页面会显示提示。"""
    try:
        import io as _io

        import qrcode

        image = qrcode.make(text, border=2)
        buffer = _io.BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()
    except Exception:
        return None


LISTEN_QUALITIES: dict[str, dict[str, Any]] = {
    # ★ 2.46.12：手机网页版听众三档。只影响浏览器听众的带宽，不影响 App 的 RTP。
    "saver": {"label": "省电", "rate": 24000, "channels": 1, "block_bytes": 480},
    "balanced": {"label": "均衡", "rate": 48000, "channels": 1, "block_bytes": 960},
    "quality": {"label": "音质", "rate": 48000, "channels": 2, "block_bytes": 1920},
}
DEFAULT_LISTEN_QUALITY = "balanced"


def normalize_listen_quality(value: Any) -> str:
    """saver / balanced / quality；认不出的一律 balanced（默认档）。"""
    q = str(value or "").strip().lower()
    return q if q in LISTEN_QUALITIES else DEFAULT_LISTEN_QUALITY


def listen_format(value: Any) -> dict[str, Any]:
    """某档的采样率/声道/每块字节/实际码率（KB/s），给状态接口和页面用。"""
    q = normalize_listen_quality(value)
    info = dict(LISTEN_QUALITIES[q])
    info["quality"] = q
    info["kbps"] = round(info["rate"] * info["channels"] * 2 / 1000.0, 1)
    return info


def listen_pcm(pcm16: bytes, quality: Any) -> bytes:
    """把 48kHz 立体声 PCM16 转成目标档位，并按固定块长补齐。

    输入是 tap 的 48kHz/立体声/16bit 块（4 字节一帧）：
      * saver    每两帧取一帧、只留左声道 -> 24kHz 单声道（480 字节/块）
      * balanced 每帧只留左声道            -> 48kHz 单声道（960 字节/块）
      * quality  原样                       -> 48kHz 立体声（1920 字节/块）
    同一连接内块长必须恒定：客户端按一种长度播，另一种会变调。
    """
    q = normalize_listen_quality(quality)
    block = int(LISTEN_QUALITIES[q]["block_bytes"])
    try:
        import array as _array

        usable = len(pcm16) - (len(pcm16) % 4)
        if usable <= 0:
            return b""
        if q == "quality":
            out = pcm16[:usable]
        else:
            frames = _array.array("h")
            frames.frombytes(pcm16[:usable])
            if q == "balanced":
                mono = frames[0::2]
            else:
                mono = frames[0::4]
            out = mono.tobytes()
        if len(out) % block:
            out += b"\x00" * (block - (len(out) % block))
        return out
    except Exception:
        return b""



def monitor_html() -> str:
    """监控窗。谁给谁、走哪个通道、多少数据、延迟多少。"""
    return """<!doctype html>
<html lang="zh"><head><meta charset="utf-8">
<title>乐桥AUDIO MIXING 监控</title>
<script>if(location.search.indexOf('embed=1')>=0)document.documentElement.classList.add('embed')</script>
<!-- ★ favicon：2026-10-17 用户（图2）反馈监控窗「logo 不显示」。和主页面同款内联 SVG
     （蓝色渐变圆角方块 + 白 A），不引外部文件 —— 局域网里外链图片加载不出来，
     tools/check_ui_syntax.py 也会把 http(s) 外链判为不合格。 -->
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Cdefs%3E%3ClinearGradient id='g' x1='0' y1='0' x2='1' y2='1'%3E%3Cstop offset='0' stop-color='%2338bdf8'/%3E%3Cstop offset='1' stop-color='%236366f1'/%3E%3C/linearGradient%3E%3C/defs%3E%3Crect width='64' height='64' rx='14' fill='url(%23g)'/%3E%3Cpath fill='%23fff' fill-rule='evenodd' d='M32 13L50 51L41.4 51L38.3 44L25.7 44L22.6 51L14 51Z M32 25.5L27.4 36L36.6 36Z'/%3E%3C/svg%3E">
<style>
 :root{--bg:#0e1116;--card:#171c24;--line:#242c38;--fg:#e8edf5;--dim:#8b97a8;
       --ok:#3fb950;--warn:#d29922;--accent:#2f81f7}
 *{box-sizing:border-box}
 body{margin:0;background:var(--bg);color:var(--fg);
      font:14px/1.5 "Microsoft YaHei UI",system-ui,sans-serif}
 header{display:flex;align-items:center;gap:12px;padding:16px 20px 10px}
 h1{font-size:16px;margin:0;display:flex;align-items:center;gap:8px}
 /* ★ 2026-10-17：原来标题上只有一个绿点「●」，用户（图2）说 logo 不显示。
    这里换成和主页面同一套的蓝色渐变方块 + 白 A（品牌字形变了，方块里的字跟着改成 A）。 */
 .mark{width:22px;height:22px;border-radius:7px;flex:0 0 auto;
       background:linear-gradient(140deg,var(--acc),var(--acc2));
       display:grid;place-items:center;color:var(--on-acc);font-size:12px;font-weight:800}
 .dot{color:var(--ok)}
 .dim{color:var(--dim);font-size:12px}
 .tabs{display:flex;gap:6px;margin-left:6px}
 .tab{padding:4px 12px;border-radius:8px;background:rgba(var(--surf-rgb),.06);color:var(--fg);
      text-decoration:none;font-size:13px}
 .tab.on{background:var(--accent);color:var(--on-acc);font-weight:600}
 table{width:100%;border-collapse:collapse;margin:0 20px;width:calc(100% - 40px)}
 th,td{text-align:left;padding:10px 8px;border-bottom:1px solid var(--line);
       font-size:13px;vertical-align:top}
 th{color:var(--dim);font-weight:600;font-size:12px}
 .chip{display:inline-block;padding:2px 8px;border-radius:6px;background:rgba(var(--surf-rgb),.06);
       font-size:12px}
 .wifi{background:rgba(var(--acc-rgb),.18);color:var(--acc-fg)}
 .bt{background:rgba(var(--ok-rgb),.16);color:var(--ok-fg)}
 .p2p{background:rgba(var(--warn-rgb),.16);color:var(--warn-fg)}
 .zchip{background:rgba(var(--acc-rgb),.18);color:var(--acc-fg)}
 .num{font-family:Consolas,monospace}
 .disc{padding:2px 10px;border-radius:6px;border:1px solid rgba(var(--err-rgb),.45);background:rgba(var(--err-rgb),.12);
       color:var(--err-fg);cursor:pointer;font-size:12px}
 .empty{padding:30px 20px;color:var(--dim)}
 footer{padding:14px 20px;color:var(--dim);font-size:12px}
 /* ★ 2026-12-18：嵌进控制台同一个壳（/monitor?embed=1）时只留内容，不再带自己的头/脚。 */
 html.embed,html.embed body{background:transparent}
 html.embed header,html.embed footer,html.embed details.kitdet{display:none}
 html.embed table{margin-top:10px}
 html.embed #checks{margin-bottom:14px}
</style>
<script src="/ui/kit-dict.js"></script>
<script src="/ui/kit-dict-extra.js"></script>
<script src="/ui/kit.js"></script>
</head>
<body>
<header>
  <h1><span class="mark">A</span>乐桥AUDIO MIXING</h1>
  <nav class="tabs">
    <a class="tab on" href="/?pane=monitor">监控</a>
    <a class="tab" href="/">控制台</a>
  </nav>
  <span class="dim" id="who"></span>
  <span class="dim" id="listenQ" style="font-size:12px"></span>
  <a id="dgLink" href="/?pane=diagnose"
     title="诊断报告页：可一键下载诊断包（zip），不用再全选复制"
     style="padding:4px 12px;border-radius:8px;background:rgba(var(--surf-rgb),.06);color:var(--fg);
            text-decoration:none">诊断</a>
  <!-- ★ 2026-10-20 用户：「监控模式右上角『放行防火墙』的左侧添一个『本机』激活按钮，
       就仅监控与本机有关的设备，而不是整个局域网的设备全部监控，同时在激活情况下隐藏时钟通道。
       不然看起来太乱了」——打开后只留"本机收发的那几路"，并把时钟通道藏起来（开关状态记在浏览器里，
       下次打开还是你上次选的那个）。 -->
  <button id="localOnly"
          title="只看和本机有关的设备：打开后只显示本机收发的那几路，并隐藏时钟通道（关掉则显示整屏）"
          style="padding:4px 12px;border-radius:8px;border:0;background:rgba(var(--surf-rgb),.08);color:var(--fg);
                 cursor:pointer">本机</button>
  <span style="margin-left:auto;display:flex;gap:8px">
    <button id="recover"
            title="蓝牙/WiFi 连上后没声音时点这里：重开所有播放端，等同在 Windows 声音里切换一次输出"
            style="padding:4px 12px;border-radius:8px;border:0;
                   background:rgba(var(--surf-rgb),.08);color:var(--fg);cursor:pointer">恢复声音</button>
    <button id="fw" title="点对点或广播不通时，多半是本机防火墙挡了入站。点这里清理旧版本规则，并为当前程序放行。"
            style="padding:4px 12px;border-radius:8px;border:0;
                   background:rgba(var(--surf-rgb),.08);color:var(--fg);cursor:pointer">放行防火墙</button>
  </span>
  <span class="dim" id="when"></span>
</header>
<table>
  <thead><tr><th>从谁</th><th>给谁</th><th>通道</th><th>状态</th>
  <th>数据量</th><th>速率</th><th>延迟</th><th></th></tr></thead>
  <tbody id="rows"></tbody>
</table>
<div class="empty" id="empty" style="display:none">现在没有任何数据在流动</div>

<section id="checks" style="margin:16px 20px 0;padding:14px 16px;background:var(--card);
        border:1px solid var(--line);border-radius:10px">
  <div style="display:flex;align-items:center;gap:10px;margin-bottom:8px">
    <b style="font-size:13px">网络自检</b>
    <button id="runChk" style="padding:3px 10px;border-radius:6px;border:0;
            background:rgba(var(--surf-rgb),.08);color:var(--fg);cursor:pointer">检查</button>
    <span class="dim" id="chkNote"></span>
  </div>
  <div style="display:none">
  </div>
  <div id="chkRows" class="dim" style="font-size:12px">还没有检查</div>
</section>
<footer id="foot"></footer>
<details class="kitdet" style="margin:6px 20px 22px">
  <summary>显示与语言</summary>
  <div data-kit-prefs style="margin-top:10px;max-width:760px"></div>
</details>
<script>
function fmtBytes(n){
  if(n === null || n === undefined) return '不计量';
  if(n < 1024) return n + ' B';
  if(n < 1048576) return (n/1024).toFixed(1) + ' KB';
  if(n < 1073741824) return (n/1048576).toFixed(1) + ' MB';
  return (n/1073741824).toFixed(2) + ' GB';
}
function cls(ch){ return ch === '蓝牙' ? 'bt' : (ch === '域' ? 'zchip' : (ch === '点对点' ? 'p2p' : 'wifi')); }
/* ★ 2026-10-20：「本机」这颗开关 —— 打开后只看和本机有关的那几路，并隐藏时钟通道。 */
var localOnly = (localStorage.getItem('am.monitor.localOnly') === '1');
function paintLocalOnly(){
  var b = document.getElementById('localOnly');
  b.className = localOnly ? 'on' : '';
  b.textContent = localOnly ? '✓ 本机' : '本机';
  b.style.background = localOnly ? 'var(--accent)' : 'rgba(var(--surf-rgb),.08)';
  b.style.color = localOnly ? 'var(--on-acc)' : 'var(--fg)';
  b.style.fontWeight = localOnly ? '600' : '400';
}
document.getElementById('localOnly').onclick = function(){
  localOnly = !localOnly;
  localStorage.setItem('am.monitor.localOnly', localOnly ? '1' : '0');
  paintLocalOnly();
  tick();
};
paintLocalOnly();      // 打开页面就按上次选的那一档画一次
async function tick(){
  try{
    const d = await (await fetch('/api/monitor', {cache:'no-store'})).json();
    document.getElementById('who').textContent = d.node || '';
    // ★ 2.46.12：手机网页版听众当前档位 + 实际码率（服务端口径，不是猜的）。
    const lq = d.listen_quality || {};
    const lf = lq.format || {};
    const lqEl = document.getElementById('listenQ');
    if(lqEl){
      lqEl.textContent = lf.rate
        ? ('手机听众：' + (lf.label || lq.local || '') + ' · '
           + (lf.rate / 1000) + 'kHz/' + (lf.channels === 2 ? '立体声' : '单声道')
           + ' · ' + lf.kbps + 'KB/s')
        : '';
    }
    document.getElementById('when').textContent = '更新于 ' + new Date().toLocaleTimeString();
    let rows = d.flows || [];
    if(localOnly){
      /* 只留"本机收发的那几路"：其它设备之间的来往一律不显示；时钟通道（对端↔时钟对齐）也藏起来。
         ★ 2026-10-21 用户现场：打开「本机」后，唯一那行「手机 → 本机（蓝牙）」整行消失。
           原因是 /api/monitor 的本地端写的是字面量「本机」/「本机声音」，而这里只拿
           节点名（d.node）去比 —— 所有入向流都会被误判成"和本机无关"。
           本地端必须把节点名和这几种写法都认成本机。 */
      const me = String(d.node || '');
      const isLocalEnd = function(v){
        const s = String(v || '');
        return s === me || s === '本机' || s === '本机声音' || s === 'self';
      };
      rows = rows.filter(function(f){
        if(String(f.channel || '') === '时钟') return false;
        return isLocalEnd(f.from) || isLocalEnd(f.to);
      });
    }
    document.getElementById('empty').style.display = rows.length ? 'none' : 'block';
    document.getElementById('rows').innerHTML = rows.map(f => `
      <tr>
        <td>${f.from || ''}</td>
        <td>${f.to || ''}</td>
        <td><span class="chip ${cls(f.channel)}">${f.channel || ''}</span></td>
        <td>${f.state || ''}${f.detail ? '<div class="dim">' + f.detail + '</div>' : ''}</td>
        <td class="num">${fmtBytes(f.bytes)}</td>
        <td class="num">${f.rate_kbps == null ? '-' : f.rate_kbps + ' KB/s'}</td>
        <td class="num">${f.latency_ms == null ? '-' : f.latency_ms + ' ms'}</td>
        <td>${f.repair ? '<button class="disc" data-kind="repair" data-id="' +
             (f.repair_id || f.route_id || '') + '" title="把这条失效路由改指向当前唯一在线的对端（会先备份配置）">' +
             (f.repair_action || '一键修复') + '</button> ' : ''}${f.disconnect ?
             '<button class="disc" data-kind="' + f.disconnect +
             '" data-id="' + (f.disconnect_id || f.route_id || '') + '" title="' +
             (f.hint || '断开') + '">' + (f.action || '断开') + '</button>' : ''}</td>
      </tr>`).join('');
    const peak = d.local_peak;
    document.getElementById('foot').textContent =
      '本机输出电平 ' + (peak == null ? '-' : Math.round(peak*100) + '%') +
      '　已运行 ' + Math.round((d.uptime_s||0)/60) + ' 分钟' +
      '　数据每秒刷新';
  }catch(e){
    document.getElementById('empty').textContent = '读不到状态：' + e;
    document.getElementById('empty').style.display = 'block';
  }
}
tick(); setInterval(tick, 1000);
document.getElementById('dgLink').addEventListener('click', () => {});
function on(id, event, handler){
  // 每个监听单独包起来。以前一个元素出问题会让后面所有监听都不生效，
  // 表现就是"按钮点了没反应"，还查不出原因。
  const el = document.getElementById(id);
  if (!el) { console.error('找不到元素 ' + id); return; }
  el.addEventListener(event, async (...args) => {
    try { await handler(...args); }
    catch (e) { alert('操作失败：' + e); }
  });
}
window.addEventListener('error', e => {
  // 脚本出错要看得见，否则页面只是"点了没反应"。
  const box = document.getElementById('chkNote');
  if (box) box.textContent = '页面脚本出错：' + e.message;
});
function escHtml(value){
  return String(value == null ? '' : value).replace(/[&<>"']/g, function(ch){
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch];
  });
}
on('runChk', 'click', async () => {
  const box = document.getElementById('chkRows');
  box.textContent = '检查中…';
  try{
    const d = await (await fetch('/api/netcheck', {cache:'no-store'})).json();
    box.innerHTML = (d.checks || []).map(c => {
      const mark = c.ok === null ? '·' : (c.ok ? '✓' : '✗');
      const color = c.ok === null ? '#8b97a8' : (c.ok ? '#3fb950' : '#f85149');
      const meta = c.meta || {};
      const h = meta.history || {};
      let extra = '';
      if(h.total){
        const rows = (h.examples || []).map(function(e){
          return '<div style="margin-left:18px;color:#8b97a8">' +
                 escHtml(e.name) + ' → ' + escHtml(e.program || '(未绑定程序)') +
                 (e.exists ? '' : '　[文件不存在]') + '</div>';
        }).join('');
        const more = h.truncated
          ? '<div style="margin-left:18px;color:#8b97a8">还有 ' +
            Math.max(0, (h.unique_rules || h.total) - (h.examples || []).length) +
            ' 条未展开；点右上角「放行防火墙」可清掉全部旧版本规则。</div>'
          : '';
        extra = '<details style="margin:3px 0 6px 18px"><summary style="cursor:pointer;color:#8b97a8">' +
                '历史规则 ' + h.total + ' 条 · ' + h.unique_paths + ' 个路径 · ' +
                h.missing_files + ' 个文件已不存在</summary>' + rows + more + '</details>';
      }
      return '<div style="margin:4px 0"><span style="color:' + color + '">' + mark +
             '</span> <b>' + escHtml(c.name) + '</b>　' +
             escHtml(c.summary || c.detail || '') + extra + '</div>';
    }).join('');
    document.getElementById('chkNote').textContent = d.ok ? '全部通过' : '有项目没过，见下面';
  }catch(e){ box.textContent = '检查失败：' + e; }
});
document.getElementById('rows').addEventListener('click', async (ev) => {
  const btn = ev.target.closest ? ev.target.closest('button.disc') : null;
  if(!btn) return;
  const kind = btn.dataset.kind, id = btn.dataset.id || '';
  btn.disabled = true;
  try{
    const r = await (await fetch('/api/monitor/disconnect', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({kind: kind, id: id})
    })).json();
    if(r && r.ok === false){ alert(r.note || '没能断开'); }
    tick();
  }catch(e){ alert('断开失败：' + e); }
  finally{ btn.disabled = false; }
});
on('fw', 'click', async () => {
  try{
    await fetch('/api/firewall', {method:'POST'});
    alert('已弹出管理员确认窗口，点"是"就会放行。两台电脑都要放行。');
  }catch(e){ alert('调用失败：' + e); }
});
on('recover', 'click', async () => {
  const r = await (await fetch('/api/audio/recover', {method:'POST'})).json();
  if(r && r.ok){
    alert('已重开 ' + (r.restarted || 0) + ' 路播放端' +
          (r.loop_stopped ? '，本机广播监听也重建了。' : '。'));
  }else{
    alert('恢复失败：' + ((r && r.error) || '未知'));
  }
});
</script>
</body></html>"""


def app_html() -> str:
    """The phone-facing install page for the Android app."""
    global _APP_CACHE
    if _APP_CACHE is not None:
        return _APP_CACHE

    candidates: list[Path] = []
    base = getattr(sys, "_MEIPASS", None)
    if base:
        candidates.append(Path(base) / "audiomixing" / "ui" / "app.html")
        candidates.append(Path(base) / "ui" / "app.html")
    candidates.append(Path(__file__).resolve().parent / "ui" / "app.html")

    for path in candidates:
        try:
            if path.is_file():
                _APP_CACHE = path.read_text(encoding="utf-8")
                return _APP_CACHE
        except OSError:
            continue

    _APP_CACHE = FALLBACK_LISTEN_HTML
    return _APP_CACHE


_LISTEN_CACHE: str | None = None
_MIC_CACHE: str | None = None
# 手机页只有一个文件（phone.html），/listen 和 /mic 各自缓存一份读到的内容
_PHONE_CACHE: dict[str, str] = {}

# ★ v2.27（用户第 9 条）：手机端 2.15 已能独立完成广播（Engine.SendFanout 直接发给
#   所有在线对端，不借电脑转发信令），所以 /p2p、/p2p.html、/direct 三个入口下线。
#   页面与降级 HTML 一并删除，避免留下"能打开但什么都不做"的假入口。

FALLBACK_LISTEN_HTML = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>乐桥AUDIO MIXING 收音机</title></head>
<body style="background:#0e1116;color:#e8edf5;font:15px system-ui;padding:24px">
<h1>乐桥AUDIO MIXING 收音机</h1>
<p>这个页面需要 WebSocket 支持。请用手机上的 Chrome / Safari 打开本机地址的 <code>/listen</code>，
例如 <code>http://192.168.x.x:17800/listen</code>。</p>
</body></html>"""


def listen_html() -> str:
    """The phone-facing page: a one-tap "tune in" player for this node's output."""
    return _phone_html("listen")


# Kept as a module attribute for backwards compatibility with anything importing it.
INDEX_HTML = FALLBACK_HTML
