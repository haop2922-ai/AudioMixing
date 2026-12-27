"""桌面启动器：后台起服务，用应用模式打开监控窗。

界面只有一个，就是网页面板的监控页，用 Edge 的应用模式打开，没有地址栏和标签页，
看起来就是一个普通程序窗口。原来的 tkinter 窗口已经删除，因为它和网页面板是两套
外观，既不好看也要多维护一份。

监控窗显示：谁给谁数据、走哪个通道、数据量多少、延迟多少。

两种用法
    双击 exe                    起服务并打开监控窗
    exe serve 或带其他参数       走命令行，行为和以前一样
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request

if not getattr(sys, "frozen", False):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


# 作者：haop2922（HWHHYN）
def _log_path() -> str:
    """日志放哪：优先跟配置目录走，其次 %APPDATA%\\AudioMixing，最后用户主目录。

    ★ 2026-10-21：用户账户是中文名时，路径里全是中文（C:\\Users\\张三\\AppData\\...）。
      原来这里只认 APPDATA，自检/沙箱运行时（AUDIOMIXING_HOME 指向临时目录）会把日志
      写进真实配置旁边；而且一旦 APPDATA 不可写就悄悄丢日志。现在先认 AUDIOMIXING_HOME，
      和 config.config_dir() 保持同一口径，中文路径也原样交给 Python/Windows 的宽字符 API。
    """
    override = os.environ.get("AUDIOMIXING_HOME") or os.environ.get("WAVELINK_HOME")
    candidates = []
    if override:
        candidates.append(override)
    candidates.append(os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "AudioMixing"))
    for base in candidates:
        try:
            os.makedirs(base, exist_ok=True)
            return os.path.join(base, "launcher.log")
        except OSError:
            continue
    return os.path.join(os.path.expanduser("~"), "launcher.log")


def _log(message: str) -> None:
    try:
        with open(_log_path(), "a", encoding="utf-8") as fh:
            fh.write("%s  %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), message))
    except (OSError, UnicodeError):
        pass


def _log_environment() -> None:
    """把本次运行的真实环境写进日志 —— 中文路径问题只靠猜是查不出来的。"""
    try:
        comp = globals().get("__compiled__")
        fields = {}
        if comp is not None:
            for attr in ("original_argv0", "containing_dir", "containing_dir_absolute", "main_dir"):
                try:
                    fields[attr] = str(getattr(comp, attr, ""))
                except Exception:
                    pass
        _log("启动环境: Python=%s 系统=%s 架构=%s" %
             (sys.version.split()[0], platform.platform(), platform.machine()))
        _log("启动环境: executable=%r argv0=%r cwd=%r" %
             (sys.executable, (sys.argv or [""])[0], os.getcwd()))
        _log("启动环境: APPDATA=%r TEMP=%r" %
             (os.environ.get("APPDATA"), tempfile.gettempdir()))
        _log("启动环境: frozen=%r compiled=%r" %
             (getattr(sys, "frozen", False), fields or None))
    except Exception:
        pass


class _NullWriter:
    def write(self, _text: str) -> int:
        return 0

    def flush(self) -> None:
        pass


def _silence_std_streams() -> None:
    if sys.stdout is None:
        sys.stdout = _NullWriter()
    if sys.stderr is None:
        sys.stderr = _NullWriter()

# 作者：haop2922（HWHHYN）

def _enable_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _find_edge() -> str:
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


def _monitor_window_title(text: str) -> bool:
    """这个窗口标题是不是我们打开的监控/控制台/诊断窗。

    ★ 2026-10-26 用户现场：任务栏堆了十几个「Audio Mixing 监控」窗口。
      旧代码用 FindWindowW 精确匹配「Audio Mixing 监控」——用户一切到「控制台」
      或「诊断」，标题就变了，精确匹配立刻失配，再双击就又开一个新窗。
      改成前缀匹配，并排除普通浏览器标签页的标题后缀。

    ★ 2.49.2（用户「每次打开软件都弹监控窗没出现」）：品牌在 2.47.5 已改成
      「乐桥AUDIO MIXING」，但这里只认旧前缀「Audio Mixing」，于是真正的面板窗
      永远识别不出来 —— 启动器等 10 秒后弹框。现在新旧两个前缀都认。
    """
    t = str(text or "").strip()
    if not t.startswith(("乐桥AUDIO MIXING", "Audio Mixing")):
        return False
    # ★ 只排除普通浏览器标签页的尾巴；不要再排 " - 个人" / " - 工作"
    #   —— Edge 应用模式带配置名时标题就长这样，排掉会把真窗口漏掉。
    for suffix in (" - Microsoft", " - Google Chrome", " - Mozilla", " - Edge"):
        if suffix in t:
            return False
    return True


def _window_handle() -> int:
    """找已经打开的监控窗（任意页面），返回 HWND；没有返回 0。"""
    if sys.platform != "win32":
        return 0
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        found = [0]

        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def callback(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            if _monitor_window_title(buf.value):
                found[0] = int(hwnd)
                return False
            return True

        user32.EnumWindows(WNDENUMPROC(callback), 0)
        return found[0]
    except Exception:
        return 0


def _raise_window(handle: int) -> None:
    if not handle or sys.platform != "win32":
        return
    try:
        import ctypes

        user32 = ctypes.windll.user32
        user32.ShowWindow(handle, 9)
        user32.SetForegroundWindow(handle)
    except Exception:
        pass


def _panel_windows() -> list[int]:
    """所有可见的「Audio Mixing」窗口句柄，按 z 序（最上面的在前）。

    ★ Q1（2026-11-16）：以前只用一个 `_window_handle()` 找第一个窗口，
      但已经堆起来的重复窗口没人收拾；这里把全部句柄列出来，供去重使用。
    """
    if sys.platform != "win32":
        return []
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        handles: list[int] = []

        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def callback(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            if _monitor_window_title(buf.value):
                handles.append(int(hwnd))
            return True

        user32.EnumWindows(WNDENUMPROC(callback), 0)
        return handles
    except Exception:
        return []


def panel_open_action(window_count: int, monitor_process: bool) -> str:
    """该对面板窗做什么：raise（提已有的）/ skip（进程在但标题认不出）/ open（新开）。

    纯函数，便于单测；真正的 Win32 调用在 `open_monitor()` 里。
    """
    if int(window_count) > 0:
        return "raise"
    if monitor_process:
        return "skip"
    return "open"


def extra_panel_windows(handles: list[int], keep: int) -> list[int]:
    """除保留的那个之外，其余都是重复窗口。纯函数，便于单测。"""
    return [h for h in handles if int(h) != int(keep)]


def panel_allowed(env: dict[str, str]) -> bool:
    """这个进程允许弹出面板窗吗。

    ★ Q1（2026-11-16）：自检/验证进程（`verify_exe.py`、单测）会带
      `AUDIOMIXING_HOME` 指到临时沙箱；它们如果也弹面板，每跑一次验证
      就在用户桌面上留一个指向死端口的窗口。显式开关 `AUDIOMIXING_NO_PANEL`
      也可以强制关掉。
    """
    if str(env.get("AUDIOMIXING_NO_PANEL") or "").strip() not in ("", "0", "false", "False"):
        return False
    return not env.get("AUDIOMIXING_HOME")


def headless_requested(env: dict[str, str]) -> bool:
    """真无界面模式：不建原生窗、不开 Edge、不启托盘与悬浮窗，只保留引擎与 HTTP API。"""
    return str(env.get("AUDIOMIXING_HEADLESS") or "").strip().lower() not in (
        "", "0", "false", "off", "no")


def _close_window(handle: int) -> None:
    if not handle or sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.user32.PostMessageW(int(handle), 0x0010, 0, 0)  # WM_CLOSE
    except Exception:
        pass


def _dedupe_panel_windows() -> int:
    """把已经堆起来的重复面板窗关掉，只留最上面那个。返回关掉的数量。"""
    handles = _panel_windows()
    if len(handles) <= 1:
        return 0
    extra = extra_panel_windows(handles, handles[0])
    for handle in extra:
        _close_window(handle)
    _log("已关闭 %d 个重复面板窗（保留最上面一个）" % len(extra))
    return len(extra)


def _port_accepting(port: int, timeout: float = 0.25) -> bool:
    """本机这个 TCP 端口现在有没有人在监听。

    ★ 2.59.12 启动提速：正常没有旧实例时 127.0.0.1:端口 会立刻连接被拒，
    不用再起一次 `netstat` 子进程去查占用者；只有真有人在听才去查 PID 接管。
    """
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.settimeout(max(0.05, float(timeout)))
            return s.connect_ex(("127.0.0.1", int(port))) == 0
        finally:
            s.close()
    except OSError:
        return False


def _any_edge_process() -> bool:
    """本机是否存在 msedge.exe 进程（原生 Toolhelp 快照，几毫秒）。"""
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        from ctypes import wintypes

        TH32CS_SNAPPROCESS = 0x00000002

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_void_p),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        k32 = ctypes.windll.kernel32
        k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not snap or snap == ctypes.c_void_p(-1).value:
            return True
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            ok = k32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                if str(entry.szExeFile or "").lower() == "msedge.exe":
                    return True
                ok = k32.Process32NextW(snap, ctypes.byref(entry))
            return False
        finally:
            k32.CloseHandle(snap)
    except Exception:
        return True


def _port_owner(port: int) -> int:
    if sys.platform != "win32":
        return 0
    try:
        # 中文 Windows 上 netstat 的输出是 GBK：只写 text=True 会按 UTF-8 解码并抛
        # UnicodeDecodeError，被下面的 except 吞掉 → 悄悄返回 0。后果很严重：
        # 接管永远拿不到 PID，旧实例永远关不掉，新旧两个实例一起抢 17800
        # （2026-10-14 实测）。加 encoding/errors 后 ASCII 关键字一定能解析出来。
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], creationflags=_NO_WINDOW,
                             capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=15).stdout or ""
    except Exception:
        return 0
    needle = ":%d" % port
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0].upper() != "TCP":
            continue
        if parts[1].endswith(needle) and parts[3].upper() == "LISTENING":
            try:
                return int(parts[4])
            except ValueError:
                continue
    return 0


def _pid_path(pid: int) -> str:
    """PID → 可执行文件完整路径；拿不到就是空串（绝不猜）。"""
    if sys.platform != "win32" or not pid:
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            k32.QueryFullProcessImageNameW.argtypes = [
                wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                ctypes.POINTER(wintypes.DWORD)]
            ok = k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
            return str(buf.value) if ok else ""
        finally:
            k32.CloseHandle(handle)
    except Exception:
        return ""


def _is_our_path(path: str) -> bool:
    """这一条路径是不是 Audio Mixing 自己的 exe（新旧版本都算）。

    ★ 2026-11-01：用户的另一个同类软件也用同一组端口。旧代码只看
      "谁占着端口"就直接 taskkill，会误杀别人。这里只认自己的文件名。
    """
    name = os.path.basename(str(path or "")).strip().lower()
    return ("audiomixing" in name) or ("audio mixing" in name)


def _stop_port_owner(port: int) -> bool:
    pid = _port_owner(port)
    if not pid:
        return False
    path = _pid_path(pid)
    if not _is_our_path(path):
        _log("端口 %d 被其他程序占用（PID %d，%s），不结束它；交给端口探测自动换口"
             % (port, pid, path or "路径未知"))
        return False
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], creationflags=_NO_WINDOW,
                       capture_output=True, timeout=15)
        _log("已结束无界面的服务 PID %d" % pid)
        return True
    except Exception as exc:
        _log("结束 PID %d 失败: %s" % (pid, exc))
        return False



_TAKE_OVER = "takeover"
_DEFER = "defer"

# 进程级单实例锁的句柄。必须一直活着：句柄一关，锁就没了。
_SINGLETON_HANDLE = None


def _singleton_name() -> str:
    """同一台机器上，本程序只允许一个"服务实例"。

    名字**不带版本号**：v2.4 和 v2.5 也共用同一把锁，否则新旧版本会各起一个引擎。
    Local 前缀表示只在当前登录会话内有效，别的用户登录不互相干扰。
    """
    return "Local\\AudioMixing-Service-Singleton"


def _acquire_singleton() -> bool:
    """尝试拿单实例锁；拿到返回 True，已被别的本程序进程拿着返回 False。

    ★ 2026-10-26 用户真机：「打开软件时任务管理器里是两个软件，音频一卡一卡」。
      原来的唯一判据是"17800 上有没有健康检查应答"，而 `run_service()` 是
      **先 node.start()（占音频/发现端口）、再 ui.start()（才开网页端口）** ——
      从双击到 17800 能应答之间有几秒的空窗。用户在这几秒里再双击一次，
      第二个进程也会判定"没人在跑"，于是两个引擎同时活着：
        · 音频端口/发现端口都用 SO_REUSEADDR 绑定，Windows 允许两个都绑上；
        · 两个播放端各自往同一块声卡写同一路声音；
        · 两个面板互相推路由表。
      表现就是重复、断续、时大时小的声音，且任务管理器里真的有两个实例。
      命名互斥体在内核里，进程一退出（包括崩溃、强杀）就自动释放，没有残留。
    """
    global _SINGLETON_HANDLE
    if sys.platform != "win32":
        return True
    if _SINGLETON_HANDLE is not None:
        return True
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32
        k32.CreateMutexW.restype = wintypes.HANDLE
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = k32.CreateMutexW(None, False, _singleton_name())
        if not handle:
            _log("单实例锁创建失败，退回端口检查")
            return True
        if k32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            k32.CloseHandle(handle)
            return False
        _SINGLETON_HANDLE = handle
        return True
    except Exception as exc:
        # 锁本身出问题时宁可放行（端口检查还在），也别让程序打不开。
        _log("单实例锁异常（放行，端口检查兜底）: %s" % exc)
        return True


def _wait_singleton(seconds: float) -> bool:
    """等另一个实例退出后再拿锁（接管旧版本时用）。"""
    deadline = time.time() + max(0.0, seconds)
    while True:
        if _acquire_singleton():
            return True
        if time.time() >= deadline:
            return False
        time.sleep(0.25)


def _parse_version(text: object) -> tuple:
    """"1.13" / "Audio Mixing v1.13" → (1, 13)；读不出来就是空元组。"""
    import re

    found = re.search(r"(\d+(?:\.\d+)*)", str(text or ""))
    if not found:
        return ()
    try:
        return tuple(int(x) for x in found.group(1).split("."))
    except ValueError:
        return ()


def decide_takeover(running_version: object, our_version: object) -> str:
    """运行中的实例该不该被新版本顶掉。

    只按版本号比：比我们旧 → 接管（关掉它）；同版或更新 → 让位（不动它）。
    任何一方版本读不出来就保守让位 —— 宁可多开一个窗，也绝不乱杀进程。

    2026-10-14 用户的真实现场：双击新版，旧版还在跑，新版只是把旧版的面板
    叫到前面就退出了 —— 于是他测的始终是旧代码。「新版要把旧版关掉」是他明确
    提出的要求，这里就是那个判据（纯函数，好测）。
    """
    mine = _parse_version(our_version)
    theirs = _parse_version(running_version)
    if not mine or not theirs:
        return _DEFER
    return _TAKE_OVER if theirs < mine else _DEFER


def _our_version() -> str:
    try:
        from audiomixing import __version__

        return str(__version__)
    except Exception:
        return ""


def _configured_web_port() -> int:
    """面板端口以配置文件为准 —— 用户在「设置」里改过端口后，启动器不能还认 17800。"""
    try:
        from audiomixing.config import Config

        port = int(Config.load().web_port)
        if 1024 <= port <= 65534:
            return port
    except Exception as exc:
        _log("读取面板端口失败（回退 17800）: %s" % exc)
    return 17800


def _running_status(timeout: float = 2.5, port: int | None = None):
    """读面板端口上那个实例的 /api/status；不是本程序（读不到）就返回 None。"""
    port = int(port or _configured_web_port())
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/status" % port,
                                    timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    # 只认自家产品：status 必须同时带 node 和 build 两段，并且验明身份。
    # 新版本带 app 键；旧版本没有 app 键时按端口占用者的 exe 路径认亲。
    if not (isinstance(data, dict) and isinstance(data.get("node"), dict)
            and isinstance(data.get("build"), dict)):
        return None
    path = _pid_path(_port_owner(port))
    if path:
        if not _is_our_path(path):
            _log("端口 %d 上的实例不是 Audio Mixing（%s），不认作本程序" % (port, path))
            return None
    elif data.get("app") != "audiomixing":
        _log("端口 %d 上的实例路径未知且没有 app 标记，不认作本程序" % port)
        return None
    return data


def _message_box(text: str, title: str = "乐桥AUDIO MIXING") -> None:
    """程序没有控制台，又必须如实告诉用户 —— 用系统弹窗。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
    except Exception as exc:
        _log("弹窗失败: %s" % exc)


def _show_failure(detail: str) -> None:
    """启动失败时把最后几行异常贴到用户脸上，而不是写进日志就安静退出。

    ★ 2026-10-21：用户反馈“换了台电脑双击完全没反应”。原来的 run_service 把异常
      写进 launcher.log 就 return 1，没有控制台也没有弹窗，用户只能看到“什么都没发生”。
      现在失败一定会弹一个框，并给出日志路径；日志里还有启动环境（中文路径也在内）。
    """
    tail = "\n".join((detail or "").strip().splitlines()[-8:])
    _message_box("Audio Mixing 启动失败。\n\n%s\n\n完整日志：\n%s" % (tail, _log_path()))


def _take_over(pid: int, port: int | None = None) -> bool:
    """关掉占着面板端口的旧版本（连它的子进程），并把它开过的面板窗一并关掉。

    只杀端口占用者这一个进程树，不做任何按名字的横扫 —— 杀错别人的程序
    比"没能接管"严重得多。
    """
    port = int(port or _configured_web_port())
    if pid and pid != os.getpid() and not _is_our_path(_pid_path(pid)):
        _log("端口 %d 的 PID %d 不是 Audio Mixing（%s），拒绝接管"
             % (port, pid, _pid_path(pid) or "路径未知"))
        return False
    if pid and pid != os.getpid():
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           creationflags=_NO_WINDOW, capture_output=True, timeout=15)
            _log("已请求关闭旧版本 PID %d" % pid)
        except Exception as exc:
            _log("关闭旧版本 PID %d 失败: %s" % (pid, exc))
    _close_panel_windows()
    for _ in range(12):
        time.sleep(0.5)
        if _port_owner(port) == 0:
            return True
    return False


def _wait_for_monitor_window(seconds: float) -> bool:
    """等监控窗出现。标题带「Audio Mixing 监控」就算出现。"""
    if sys.platform != "win32":
        return True
    deadline = time.time() + max(0.0, seconds)
    while time.time() < deadline:
        try:
            import ctypes

            user32 = ctypes.windll.user32
            found = [False]

            from ctypes import wintypes

            WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

            def callback(hwnd, _lparam):
                if user32.IsWindowVisible(hwnd):
                    buf = ctypes.create_unicode_buffer(256)
                    user32.GetWindowTextW(hwnd, buf, 256)
                    if _monitor_window_title(buf.value):
                        found[0] = True
                        return False
                return True

            user32.EnumWindows(WNDENUMPROC(callback), 0)
            if found[0]:
                return True
        except Exception:
            return True
        time.sleep(0.25)
    return False


def _close_panel_windows() -> int:
    """关掉我们打开过的监控窗和控制台窗，返回关掉几个。

    这些窗口是 Edge 的应用模式，启动时带了 Audio Mixing 自己的配置目录，
    所以命令行里有独一无二的标记，可以精确识别。用户自己的浏览器窗口
    没有这个标记，不会被误关。
    """
    if sys.platform != "win32":
        return 0
    script = (
        "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
        "Where-Object { $_.CommandLine -like '*panel-profile*' } | "
        "ForEach-Object { $_.ProcessId }"
    )
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                             creationflags=_NO_WINDOW, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=20).stdout or ""
    except Exception as exc:
        _log("列出面板窗口进程失败: %s" % exc)
        return 0
    closed = 0
    killed = set()
    for line in out.splitlines():
        pid = line.strip()
        if not pid.isdigit() or pid in killed:
            continue
        killed.add(pid)
        try:
            subprocess.run(["taskkill", "/PID", pid, "/T", "/F"], creationflags=_NO_WINDOW,
                           capture_output=True, timeout=15)
            closed += 1
        except Exception as exc:
            _log("关闭面板窗口 PID %s 失败: %s" % (pid, exc))
    if closed:
        _log("已关闭 %d 个面板窗口" % closed)
    return closed


_MONITOR_LOCK_NAME = "Local\\AudioMixing-Monitor-Open"
# ★ 2.59.13：当前进程里的 WebView2 原生窗口控制器（由 run_service 创建；不在服务进程里时为 None）。
_NATIVE_PANEL = None
_WM_SHOW_PANEL = 0x8002


def _signal_running_instance_show() -> bool:
    """服务已在运行但没有可见窗口（被收进托盘）时，通知它的托盘窗口把原生窗口显示出来。"""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32
        user32.FindWindowW.restype = ctypes.c_void_p
        user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        hwnd = user32.FindWindowW("AudioMixingTrayWnd", "Audio Mixing")
        if not hwnd:
            return False
        user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t,
                                        ctypes.c_size_t]
        user32.PostMessageW(hwnd, _WM_SHOW_PANEL, 0, 0)
        return True
    except Exception:
        return False


def _acquire_monitor_open_lock(timeout_ms: int = 15000) -> int:
    """跨进程串行化“打开监控窗”，成功后返回互斥体句柄（0=没拿到）。

    这把锁只负责“谁去开窗”，和单实例锁是两回事：服务已经在跑时，多个双击
    进程都会走到“没有监控窗”这一步；没有这把锁就会各开一个 Edge 窗口。
    等待超时说明另一个进程正在开，调用方只 FindWindow 提窗、不再重复开。
    """
    if sys.platform != "win32":
        return 0
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32
        k32.CreateMutexW.restype = wintypes.HANDLE
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.WaitForSingleObject.restype = wintypes.DWORD
        handle = k32.CreateMutexW(None, False, _MONITOR_LOCK_NAME)
        if not handle:
            return 0
        waited = k32.WaitForSingleObject(handle, int(timeout_ms))
        if waited in (0x00000000, 0x00000080):  # WAIT_OBJECT_0 / WAIT_ABANDONED
            return int(handle)
        k32.CloseHandle(handle)
        return 0
    except Exception:
        return 0


def _release_monitor_open_lock(handle: int) -> None:
    if not handle:
        return
    try:
        import ctypes

        k32 = ctypes.windll.kernel32
        k32.ReleaseMutex(handle)
        k32.CloseHandle(handle)
    except Exception:
        pass


def _monitor_process_exists() -> bool:
    """是否已经有一个带面板配置目录的 Edge 应用进程。

    ★ 2026-10-26 用户反馈：窗口标题在真机上不一定能认出来（Edge 版本/配置名
      会改标题）。如果只靠标题判断，每次双击都还会再开一个。这里直接看进程：
      有 `--app=` 且带 `panel-profile` 的 msedge 在，就认定“监控窗已经有了”，
      只记日志，不再开新窗。
    """
    if sys.platform != "win32":
        return False
    # ★ 2.59.12 启动提速：本机根本没有 msedge.exe 时，不可能有面板进程，直接返回；
    #   只有 Edge 真在运行时才需要 PowerShell 查命令行（省掉常规启动的 0.2~0.8 秒）。
    if not _any_edge_process():
        return False
    script = (
        "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
        "Where-Object { $_.CommandLine -like '*panel-profile*' -and "
        "$_.CommandLine -like '*--app=*' } | "
        "Select-Object -First 1 -ExpandProperty ProcessId"
    )
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                             creationflags=_NO_WINDOW, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=15).stdout or ""
        return bool(out.strip())
    except Exception:
        return False


def open_monitor(address: str, page: str = "monitor") -> None:
    """打开/提到监控窗。同一时刻只允许一个进程真正去开，避免窗口无限堆叠。

    ★ 2.59.13：本进程有 WebView2 原生窗口时，直接由它显示/切页；
      只有拿不到原生窗口（老端/回退/单测）才走原来的 Edge 应用模式。
    """
    panel = _NATIVE_PANEL
    if panel is not None:
        try:
            panel.show(page)
            return
        except Exception as exc:
            _log("原生窗口显示失败，退回 Edge 应用模式: %s" % exc)
    # 以下是旧的 Edge 应用模式兜底/兼容路径（2.59.13 前的老逻辑保留）：
    #   跨进程锁串行化“检查 → 打开 → 等窗口”，并加进程级兜底，避免重复窗口。
    if sys.platform == "win32":
        lock = _acquire_monitor_open_lock(15000)
        if not lock:
            handles = _panel_windows()
            if handles:
                _raise_window(handles[0])
                _log("监控窗已在打开/已存在，提到最前面")
            else:
                _log("另一个实例正在打开监控窗，本进程不再重复开")
            return
        try:
            handles = _panel_windows()
            action = panel_open_action(len(handles), False if handles else _monitor_process_exists())
            if action == "raise":
                if len(handles) > 1:
                    _dedupe_panel_windows()
                _raise_window(handles[0])
                _log("监控窗已存在，提到最前面")
                return
            if action == "skip":
                _log("已有监控窗进程（标题未识别），不再开第二个")
                return
            _open_monitor_unlocked(address, page)
        finally:
            _release_monitor_open_lock(lock)
        return
    _open_monitor_unlocked(address, page)


def _panel_url(address: str, page: str = "") -> str:
    """把旧的页面名映射到新控制台里的对应页面。

    ★ 2026-12-19 用户：「这个老的监控界面还是会被激活」—— 老独立监控页 `/monitor`
    不再作为任何入口；托盘/启动器里的 "monitor" 改开新控制台的监控页（/?pane=monitor），
    空 page 开控制台首页，其余页面名（diagnose/ver/auto/qr/...）同样进新壳。
    纯函数，便于单测。
    """
    base = str(address or "").rstrip("/")
    name = str(page or "").strip().lstrip("/")
    if not name:
        return base + "/"
    if name in ("monitor", "diagnose", "ver", "auto", "qr",
                "status", "devices", "cast", "multi"):
        return base + "/?pane=" + name
    return base + "/" + name


def _open_monitor_unlocked(address: str, page: str = "monitor") -> None:
    """真正去拉起面板窗；调用方必须已经拿到 `_MONITOR_LOCK_NAME`。"""
    url = _panel_url(address, page)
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
            except OSError as exc:
                _log("建配置目录失败: %s" % exc)
            subprocess.Popen(args, creationflags=_NO_WINDOW, close_fds=True)
            _log("已请求应用模式打开监控窗")
            # 应用模式不一定真的出窗口：这台机器上 Edge 有时会弹「无法更新」而开不出来。
            # ★ 2026-10-26：Edge 已经拉起了就绝不再 webbrowser.open —— 那会多开一个
            #   标题认不出来的普通浏览器页；下一次双击又会再开一个，正是“无限开”的放大器。
            if _wait_for_monitor_window(10.0):
                _log("监控窗已出现")
                return
            # ★ 2.49.2：标题识别修好后仍可能遇到"Edge 进程起来了、标题还没就绪"。
            #   只要面板进程在，就按"已打开"处理：既不弹框，也不再多开一个窗口。
            if _monitor_process_exists():
                _log("Edge 面板进程已在，按已打开处理（标题可能还没就绪）")
                return
            _log("Edge 应用模式没有出现窗口；回退默认浏览器")
            try:
                import webbrowser

                if webbrowser.open(url):
                    _log("已用默认浏览器打开监控页")
                    return
            except Exception as exc:
                _log("默认浏览器也打不开: %s" % exc)
            _message_box("服务已经启动，但监控窗没有自动出现。\n\n"
                         "请手动打开：\n%s\n\n"
                         "如果任务栏里已经有「乐桥AUDIO MIXING」，点它即可。" % url)
            return
        except Exception as exc:
            _log("应用模式失败: %s" % exc)
    try:
        import webbrowser

        opened = bool(webbrowser.open(url))
        _log("已用默认浏览器打开监控页" if opened else "默认浏览器没有打开监控页")
    except Exception as exc:
        opened = False
        _log("打不开监控页: %s" % exc)
    if not opened:
        _message_box("服务已经启动，但没能自动打开监控窗口。\n\n"
                     "请在浏览器里手动打开：\n%s" % url)


def _existing_node_address(port: int | None = None) -> str:
    """已经有**本程序**的节点在跑就返回它的地址，否则空串。

    ★ 2026-11-01：同类软件也会在同一个端口上回一个 JSON。旧代码只要
      "能解析出 JSON" 就当成本程序，于是会把对方的窗口当自己的打开，
      甚至后续接管时把人家的进程杀掉。现在必须验明身份：
      新版本 healthz 里带 `"app":"audiomixing"`；
      旧版本没有这个键，就用端口占用者的 exe 路径来判断。
    """
    port = int(port or _configured_web_port())
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/healthz" % port,
                                    timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return ""
    if not isinstance(data, dict):
        return ""
    # 路径是最硬的证据：同类软件就算抄了 app 键，只要 exe 不是我们的就不认。
    path = _pid_path(_port_owner(port))
    if path:
        return ("http://127.0.0.1:%d" % port) if _is_our_path(path) else ""
    # 拿不到路径（权限/进程刚退出）才退回 app 键
    return ("http://127.0.0.1:%d" % port) if data.get("app") == "audiomixing" else ""


def run_service() -> int:
    """起节点并打开监控窗，自己不占窗口。"""
    global _NATIVE_PANEL
    _NATIVE_PANEL = None
    overlay_holder = {"obj": None}
    usage_tracker = None
    headless = headless_requested(dict(os.environ))
    if headless:
        os.environ["AUDIOMIXING_HEADLESS"] = "1"
    t_begin = time.perf_counter()
    t_last = [t_begin]

    def _phase(name: str) -> None:
        """★ 2.59.12：把启动各阶段耗时写进 launcher.log，方便定位“打开慢在哪一段”。"""
        now = time.perf_counter()
        try:
            _log("启动耗时: %s %d ms（累计 %d ms）"
                 % (name, int((now - t_last[0]) * 1000), int((now - t_begin) * 1000)))
        except Exception:
            pass
        t_last[0] = now

    try:
        from audiomixing.config import Config
        from audiomixing.engine import AudioMixingNode
        from audiomixing.webui import WebUI

        cfg = Config.load()
        # ★ 2026-11-01：另一个基于本项目做的软件会用同一组默认端口。
        #   两个 UDP socket 都设了 SO_REUSEADDR，Windows 会允许两边都绑上，
        #   于是两个程序抢同一组端口、现场表现为"两个一起死"。
        #   这里在引擎启动前用**独占绑定**逐口探测；冲突就自动换成下一组空闲端口，
        #   并把新端口写回配置。手机端**只需要填相同的发现端口**：音频端口在信标里
        #   公布，电脑按它发过去（2026-11-01 用户要求：只统一发现端口）。
        from audiomixing import ports as port_guard

        moved = port_guard.ensure_ports(cfg)
        if moved:
            _log("端口冲突，已自动改用空闲端口: %s" % moved)
            _message_box(
                "检测到端口被另一个程序占用（可能是另一个同类软件）。\n\n"
                "已自动改用空闲端口：\n"
                "  面板 TCP   %d\n"
                "  音频 UDP   %d\n"
                "  发现 UDP   %d\n\n"
                "手机端请在「详细 → 端口设置」里把「发现端口」填成 %d，\n"
                "保存后重启手机 App。音频端口由信标自动协商，不需要手填。"
                % (cfg.web_port, cfg.audio_port, cfg.discovery_port, cfg.discovery_port)
            )
        _phase("导入模块与配置/端口检查")
        port = int(cfg.web_port)
        wanted_port = port
        node = AudioMixingNode(cfg, audio_port=cfg.audio_port,
                            discovery_port=cfg.discovery_port, simulate=False)
        # ★ 2026-11-01 用户：「修改端口号后自动重启」—— 桌面形态无参数重启，
        #   启动器会重新读配置、按新端口开面板窗口。
        # 无界面模式默认只监听本机回环；需要局域网访问时由用户显式用 serve --host 指定。
        ui = WebUI(node, host=("127.0.0.1" if headless else "0.0.0.0"),
                   port=port, restart_argv=[])
        _phase("构造引擎/面板对象")
        node.start()
        _phase("启动引擎（收发/发现/设备/路由）")
        # ★ 2.59.12 启动提速：开始监听面板端口后**先开监控窗**，非首屏工作全部后置。
        port = int(ui.start() or port)
        _phase("启动网页面板服务")
        if port != wanted_port:
            # ★ 2026-10-26：WebUI 在 17800 被占时会悄悄往 17801/17802 顺延，但
            #   node.start() 里的信标已经拿着 17800 广播出去了（手机/另一台电脑
            #   找过来就是空的），面板自己还会把实际端口写进配置。这种现象比
            #   "启动失败"更难查：看着哪儿都活着，就是连不上。
            #   单实例锁已经保证不是本程序的另一个实例占着它，所以这里直接报错。
            try:
                ui.stop()
            except Exception:
                pass
            try:
                node.stop()
            except Exception:
                pass
            raise OSError("网页端口 %d 已被别的程序占用（实际只能绑到 %d）。"
                          "请关掉占用该端口的程序，或把端口改回空闲的再启动。"
                          % (wanted_port, port))
        # ★ 2.52.7（绿天鹅现场：面板老弹「刷新失败: Failed to fetch」、点按钮多次无效）：
        #   本机窗口必须走 **127.0.0.1**。
        #   以前这里取"第一个私有网卡"当地址 —— 那台机器上第一个是 Radmin VPN 的
        #   172.18.34.232。后果有两个：
        #   ① 虚拟网卡一抖，窗口的 origin 就没了，所有 fetch 直接失败（红条）；
        #   ② 页面按"非本机"处理，写操作要填「局域网写操作令牌」，点按钮等于没点。
        #   局域网地址只该在页面里展示给别的设备看（/api/status 会算），
        #   绝不能拿来当本机窗口的地址。
        address = "http://127.0.0.1:%d" % port
        _log("服务已启动 %s" % address)
        # ★ 2.59.15：按实际运行时间累计电脑端使用时长（只写本地 ui_state.json）。
        if not headless:
            try:
                from audiomixing import usernotice as _usernotice

                usage_tracker = _usernotice.UsageTracker()
                usage_tracker.start()
            except Exception as exc:
                _log("使用时长统计启动失败: %s" % exc)
        # 面板上"声音大小"那根条 / 圆心那个百分比来自**直读当前输出设备**的电平表 ——
        # 手机走蓝牙进来时，播放可能由 Windows 或其他程序完成，本工具那条路不一定有数据；
        # 直读输出设备仍然能看到"现在到底有没有声音"。
        # ★ 2.59.12：放到后台线程初始化，不挡住监控窗出现。
        def _meter_init() -> None:
            try:
                node.enable_output_meter()
            except Exception as exc:
                _log("输出电平表初始化失败: %s" % exc)

        try:
            threading.Thread(target=_meter_init, name="audiomixing-meter-init",
                             daemon=True).start()
        except Exception:
            _meter_init()
        # ★ 2.59.13：优先用 WebView2 原生桌面窗口（不再另开 Edge 应用窗口）；
        #   拿不到 WebView2/pywebview 时才回退到旧的 Edge 应用模式。
        # ★ Q1（2026-11-16）：自检/沙箱进程不弹面板 —— 否则每跑一次验证就在
        #   用户桌面上多留一个指向临时端口的窗口。
        allow_panel = panel_allowed(dict(os.environ)) and not headless
        native_panel = None
        panel_ok = False
        if allow_panel:
            try:
                from audiomixing.native_window import NativePanel

                native_panel = NativePanel(
                    address, _panel_url, title="乐桥AUDIO MIXING", logger=_log,
                    on_loaded=lambda: _phase("打开原生监控窗（页面加载完成）"))
                panel_ok = bool(native_panel.create(""))
                if panel_ok:
                    _log("已请求打开原生监控窗（WebView2）")
                else:
                    _log("原生窗口创建失败，退回 Edge 应用模式")
            except Exception as exc:
                _log("原生窗口初始化失败，退回 Edge 应用模式: %s" % exc)
                native_panel = None
                panel_ok = False
        else:
            _log("无界面/自检/沙箱进程：跳过自动打开面板窗")

        def _start_overlay() -> None:
            try:
                from audiomixing import mini_overlay as overlay_module

                obj = overlay_module.start(node)
                overlay_holder["obj"] = obj
                _log("迷你悬浮窗控制器已启动")
                _phase("初始化迷你悬浮窗")
            except Exception as exc:
                _log("迷你悬浮窗初始化失败: %s" % exc)

        stop_lock = threading.RLock()
        stopped = {"v": False}

        def stop_everything() -> None:
            """托盘菜单里选退出（或窗口关闭且无托盘）时走这里：先停服务，再结束进程。"""
            with stop_lock:
                if stopped["v"]:
                    return
                stopped["v"] = True
            _log("从托盘退出")
            if usage_tracker is not None:
                try:
                    usage_tracker.stop()
                except Exception as exc:
                    _log("停止使用时长统计失败: %s" % exc)
            try:
                overlay = overlay_holder["obj"]
                if overlay is not None:
                    overlay.stop()
            except Exception as exc:
                _log("停止迷你悬浮窗失败: %s" % exc)
            try:
                ui.stop()
            except Exception as exc:
                _log("停止面板失败: %s" % exc)
            try:
                node.stop()
            except Exception as exc:
                _log("停止节点失败: %s" % exc)
            # ★ 用户真机反馈：「关闭服务后，手机声音依旧通过蓝牙传入电脑」。
            #   蓝牙连接的寿命绑在助手子进程上，主进程退掉并不会挂断它 —— 必须显式
            #   把所有还握着的连接放掉（见 bluetooth.disconnect_all 的说明）。
            try:
                from audiomixing import bluetooth as _bt

                result = _bt.disconnect_all()
                _log("退出时挂断蓝牙连接 %d 个（失败 %d 个）"
                     % (result.get("count", 0), len(result.get("failed") or [])))
            except Exception as exc:
                _log("挂断蓝牙连接失败: %s" % exc)
            # 有原生窗口就关它，让主线程的 webview 消息循环返回；
            # 只有回退到旧 Edge 窗口时才需要去关 Edge 面板窗。
            if native_panel is not None:
                try:
                    native_panel.close()
                except Exception as exc:
                    _log("关闭原生窗口失败: %s" % exc)
            elif not headless:
                _close_panel_windows()

        # ★ 2.59.14：设置页「卸载」确认后由它停服务/关原生窗口；卸载器等本进程退出再删文件。
        try:
            ui.api.on_uninstall_exit = stop_everything
            ui.api.on_exit_request = stop_everything
        except Exception:
            pass

        def _overlay_on() -> bool:
            return bool(getattr(node.config, "mini_overlay", False))

        def _toggle_overlay() -> None:
            node.config.mini_overlay = not bool(getattr(node.config, "mini_overlay", False))
            if not node.config.mini_overlay:
                node.config.mini_overlay_interactive = False
            try:
                node.config.save()
            except Exception as exc:
                _log("保存迷你悬浮窗开关失败: %s" % exc)
            _log("迷你悬浮窗: %s" % ("开" if node.config.mini_overlay else "关"))

        def _overlay_move_on() -> bool:
            return bool(getattr(node.config, "mini_overlay_interactive", False))

        def _toggle_overlay_move() -> None:
            want = not bool(getattr(node.config, "mini_overlay_interactive", False))
            node.config.mini_overlay_interactive = want
            if want:
                node.config.mini_overlay = True
            try:
                node.config.save()
            except Exception as exc:
                _log("保存浮窗位置调整开关失败: %s" % exc)
            _log("迷你悬浮窗位置调整(关闭点击穿透): %s" % ("开" if want else "关"))

        if headless:
            _log("无界面模式：不创建窗口/托盘/悬浮窗，仅提供引擎与 /api/v1")
            try:
                while not stopped["v"]:
                    time.sleep(0.5)
            except KeyboardInterrupt:
                pass
            stop_everything()
            return 0

        # 托盘图标是唯一的控制入口：程序没有窗口，所以必须有个地方能停它。
        # ★ 2026-10-26：把 open_monitor 直接注入给托盘，冻结包里不靠 import 主模块。
        from audiomixing import tray as tray_module

        tray_module.set_panel_opener(open_monitor)
        if panel_ok:
            # ── 原生窗口模式：主线程跑 WebView2 消息循环，托盘放到后台线程 ──
            _NATIVE_PANEL = native_panel
            native_panel.set_tray_available(False)
            # 浮窗与托盘都在后台准备，不挡窗口消息循环启动
            threading.Thread(target=_start_overlay, name="audiomixing-overlay-init",
                             daemon=True).start()

            def _run_tray() -> None:
                try:
                    tray = tray_module.Tray(
                        address, on_quit=stop_everything,
                        on_toggle_overlay=_toggle_overlay,
                        overlay_enabled=_overlay_on,
                        on_toggle_overlay_move=_toggle_overlay_move,
                        overlay_move_enabled=_overlay_move_on,
                        on_ready=lambda: (
                            _log("托盘图标已显示"),
                            native_panel.set_tray_available(True)))
                    _log("准备在托盘中显示图标")
                    if tray.run():
                        _log("托盘图标已退出")
                    else:
                        _log("托盘不可用，退化为仅窗口模式")
                except Exception as exc:
                    _log("托盘线程异常: %s" % exc)

            tray_thread = threading.Thread(target=_run_tray, name="audiomixing-tray", daemon=True)
            tray_thread.start()
            _phase("创建原生窗口与托盘")
            _log("开始运行原生窗口消息循环")
            run_ok = native_panel.run()
            _phase("原生窗口关闭")
            if not run_ok and not stopped["v"]:
                # 原生窗口消息循环没能起来（例如 WebView2 控件初始化失败）：退回 Edge 应用窗口，
                # 保持程序可用，托盘线程继续负责退出。
                _log("原生窗口消息循环失败，退回 Edge 应用模式")
                try:
                    open_monitor(address, page="")
                except Exception as exc:
                    _log("退回 Edge 应用模式失败: %s" % exc)
                try:
                    while not stopped["v"] and tray_thread.is_alive():
                        time.sleep(0.5)
                except KeyboardInterrupt:
                    pass
            try:
                if not stopped["v"]:
                    stop_everything()
            except Exception:
                pass
            try:
                _NATIVE_PANEL = None
            except Exception:
                pass
            return 0

        # ── 回退路径：没有 WebView2 原生窗口时，沿用旧的 Edge 应用模式 + 主线程托盘 ──
        if allow_panel:
            open_monitor(address, page="")
            _phase("打开监控窗")
        _start_overlay()
        tray = tray_module.Tray(address, on_quit=stop_everything,
                                on_toggle_overlay=_toggle_overlay,
                                overlay_enabled=_overlay_on,
                                on_toggle_overlay_move=_toggle_overlay_move,
                                overlay_move_enabled=_overlay_move_on)
        _log("准备在托盘中显示图标")
        if tray.run():
            _log("托盘图标已退出，进程结束")
            try:
                if overlay_holder["obj"] is not None:
                    overlay_holder["obj"].stop()
            except Exception:
                pass
            return 0
        _log("托盘不可用，退化为无界面常驻")
    except Exception:
        try:
            overlay = overlay_holder["obj"]
            if overlay is not None:
                overlay.stop()
        except Exception:
            pass
        detail = traceback.format_exc()
        # 端口被占是最常见的一种：另一个实例已经在这个端口上跑着，
        # 这时不该报错，而应该打开那个实例的监控窗然后安静退出。
        existing = _existing_node_address()
        if existing:
            _log("已经有节点在 %s 上运行，改为打开它的控制台" % existing)
            open_monitor(existing, page="")
            return 0
        _log("启动失败\n" + detail)
        _show_failure(detail)
        return 1

    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        _log("收到中断，退出")
    finally:
        try:
            overlay = overlay_holder["obj"]
            if overlay is not None:
                overlay.stop()
        except Exception:
            pass
    return 0


def _main(argv: list[str] | None = None) -> int:
    _silence_std_streams()
    _enable_dpi_awareness()
    _log_environment()
    argv = list(sys.argv[1:] if argv is None else argv)

    if argv:
        from audiomixing.cli import main as cli_main

        return cli_main(argv)

    # ★ 2026-10-26：先抢内核里的单实例锁，再谈"面板端口有没有应答"。
    #   端口应答在启动完成前是空的，只靠它判断会让第二次双击也起一个完整引擎。
    # ★ 2026-10-30（v2.10）：端口不再写死 17800 —— 用户在「设置」里改过之后，
    #   这里必须跟着配置走，否则第二次双击会去错地方、还误报"没有实例在跑"。
    web_port = _configured_web_port()
    has_lock = _acquire_singleton()
    if not has_lock:
        _log("单实例锁已被占用：已有一个 Audio Mixing 在启动或运行")
        # 给它最多 15 秒把服务开起来（单文件版要先解包，慢的时候确实要几秒）。
        # 这里只等，绝不在这期间去起第二个引擎。
        deadline = time.time() + 15.0
        while time.time() < deadline:
            if _existing_node_address():
                break
            time.sleep(0.5)

    # 判断依据只能是"服务在不在跑"，不能是"有没有监控窗"。
    # 已经打开的监控窗在关掉之前一直存在，而它关了并不代表服务停了；
    # 反过来若拿窗口当依据，就会出现「窗口还在、服务没了」时程序拒绝启动。
    # 必须是**本程序**在应答，不能只看"这个端口上有东西回 JSON"。
    # 同类软件也用同一组端口；认错会把它的窗口当自己的、甚至接管时误杀它。
    existing = _existing_node_address(web_port)
    running = bool(existing)

    if running:
        # 服务在跑。先问清"跑的是谁、哪一版"，再决定顶掉它还是让位。
        # 2026-10-14 用户的真实现场：双击新版，旧版还在跑，新版只是把旧版的面板
        # 叫到前面就退出 —— 他测的始终是旧代码。新版必须能把旧版关掉。
        status = _running_status(port=web_port)
        if status is not None:
            running_version = (status.get("build") or {}).get("version") or ""
            if decide_takeover(running_version, _our_version()) == _TAKE_OVER:
                _log("面板端口 %d 上是旧版本 v%s，本版 v%s 接管"
                     % (web_port, running_version, _our_version()))
                if not _take_over(_port_owner(web_port), web_port):
                    _log("接管失败：旧版本 v%s 没能关掉" % running_version)
                    _message_box("检测到旧版本 v%s 在运行，但没能把它关掉。\n"
                                 "请手动退出它（托盘图标 → 退出），再双击本程序。"
                                 % running_version)
                    return 1
                _log("旧版本已关闭，端口已让出，开始启动本版")
                # 旧进程的锁可能还没释放完（进程刚被杀）；等它一下再起新服务。
                if not _wait_singleton(6.0):
                    _log("旧版本已关闭，但单实例锁迟迟没有释放")
                    _message_box("旧版本已关闭，但它占着的启动锁还没释放。\n"
                                 "请等几秒再双击本程序。")
                    return 1
                has_lock = True
                return run_service()
            # 同版或更新版：把它的监控窗叫到前面就够了，不要再起一个
            handle = _window_handle()
            if handle:
                _log("服务在跑（v%s），监控窗已存在，提到最前面" % running_version)
                _raise_window(handle)
            elif _signal_running_instance_show():
                _log("服务在跑（v%s），已通知运行中的原生窗口显示" % running_version)
            else:
                _log("服务在跑（v%s），打开控制台" % running_version)
                open_monitor("http://127.0.0.1:%d" % web_port, page="")
            return 0
        # 读不到状态：端口上确实有东西在应答，但认不出是哪一版。
        # 这时绝不乱杀（杀错别人的程序更糟），沿用旧行为把面板打开。
        handle = _window_handle()
        if handle:
            _log("服务在跑（读不到版本），提窗")
            _raise_window(handle)
        elif _signal_running_instance_show():
            _log("服务在跑（读不到版本），已通知运行中的原生窗口显示")
        else:
            _log("服务在跑（读不到版本），打开控制台")
            open_monitor("http://127.0.0.1:%d" % web_port, page="")
        return 0

    if not has_lock:
        # 走了 15 秒还没有健康应答，但锁仍在别的进程手里：那是有实例在启动/卡住。
        # 这时候再起一个引擎就会变成"两个软件一起往一块声卡写"。
        _log("另一个实例仍未就绪，本进程不启动第二个引擎")
        _message_box("已有一个 Audio Mixing 正在启动（单文件版可能正在解包），请稍等几秒再双击。\n\n"
                     "如果一直这样：在任务管理器「详细信息」里结束所有 Audio Mixing 进程，"
                     "再重新打开。")
        return 1

    # 服务不在跑：这里可能是上一轮留下的无界面进程占着端口。
    # ★ 2.59.12：先快速探一下端口有没有人在听，没人在听就不起 netstat 子进程。
    if _port_accepting(web_port) and _stop_port_owner(web_port):
        time.sleep(4.0)

    return run_service()


def main(argv: list[str] | None = None) -> int:
    """最外层兜底：连 _main 里的导入/环境错误也要让用户看见。"""
    raw = list(sys.argv[1:] if argv is None else argv)
    # ★ 2.46.1：单 exe 的 MCP 模式。必须在 _main 之前拦截 —— _main 会
    #   _silence_std_streams()，把 stdio 关掉，MCP 就没法说话了。
    if "--mcp" in raw:
        from audiomixing.mcp_server import run_mcp
        return run_mcp()
    # ★ 2.59.13：冻结构建自检 WebView2 原生窗口（不触碰配置/单实例锁/正在运行的旧版）
    if "--webview-selftest" in raw:
        from audiomixing.native_window import run_selftest
        idx = raw.index("--webview-selftest")
        path = raw[idx + 1] if idx + 1 < len(raw) else os.path.join(
            os.environ.get("TEMP", "."), "audiomixing-webview-selftest.json")
        return run_selftest(path)
    try:
        return _main(argv)
    except Exception:
        detail = traceback.format_exc()
        _log("启动器顶层异常\n" + detail)
        _show_failure(detail)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
