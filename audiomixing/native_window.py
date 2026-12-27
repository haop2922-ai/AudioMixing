"""★ 2.59.13：WebView2 原生桌面窗口（替代“另开 Edge 应用窗口”）。

为什么改：
  · 以前网页面板是靠 `msedge.exe --app=...` 打开一个独立浏览器进程：启动慢（冷启动约 1 秒）、
    标题/进程识别要靠 EnumWindows + PowerShell 兜底、任务栏/托盘各是一套。
  · 现在用系统自带的 WebView2 Runtime（Windows 11 自带；本机实测 159.x）把同一个网页
    嵌进本进程窗口：仍是原生桌面窗口（WinForms 宿主 + WebView2 控件），不再调用 Edge，
    页面与 121 个接口完全复用，功能零改动。
  · 不往 %TEMP% 解压：窗口数据放 `%LOCALAPPDATA%\\Audio Mixing\\webview-data`，
    临时文件由 WebView2 自己管理在用户数据目录内，不产生 onefile_* 垃圾。

线程约定：
  · `create()` 和 `run()` 必须在主线程调用（WinForms 消息循环要求）；
  · `show()` / `hide()` / `close()` 可以从托盘线程调用——pywebview 的窗口方法会切回 UI 线程。
"""
from __future__ import annotations

import os
import sys
import threading
import time

WEBVIEW2_MIN_VERSION = (86, 0, 622, 0)
_WEBVIEW2_CLIENT_KEYS = (
    "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",   # WebView2 Runtime
    "{2CD8A007-E189-409D-A2C8-9AF4EF3C72AA}",   # Beta
    "{0D50BFEC-CD6A-4F9A-964C-C7416E3ACB10}",   # Dev
    "{65C35B14-6C1D-4122-AC46-7148CC9D6497}",   # Canary
)


def _version_tuple(text: str) -> tuple[int, ...]:
    try:
        parts = [int(p) for p in str(text or "").strip().split(".")]
    except (TypeError, ValueError):
        return ()
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts[:4])


def _detect_webview2_runtime() -> tuple[bool, str]:
    """检查系统是否有可供 pywebview 使用的 WebView2 Runtime。

    ★ 2.59.18：判据必须和 pywebview `webview/platforms/winforms.py` 的 `_is_chromium()`
    一致（.NET Framework >= 4.6.2 + EdgeUpdate WebView2 Runtime >= 86.0.622.0）。
    不满足时 pywebview 不会报错，而是静默退回 IE/MSHTML —— 页面会变成无样式裸 HTML、
    脚本不跑、一直停在「页面已下载，正在连接本机服务…」。宁可这里提前判定不可用并
    回退 Edge 应用模式，也绝不让 MSHTML 窗口出现在用户面前。
    """
    if sys.platform != "win32":
        return False, "仅 Windows 支持 WebView2"
    try:
        import winreg
    except Exception as exc:
        return False, "无法读取注册表（%s）" % exc
    try:
        with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full") as key:
            release, _ = winreg.QueryValueEx(key, "Release")
        if int(release) < 394802:   # .NET 4.6.2
            return False, ".NET Framework 低于 4.6.2（Release=%s）" % release
    except Exception:
        return False, "未检测到 .NET Framework 4.6.2+"
    # 与 pywebview 相同的注册表路径规则：HKCU 读非 WOW6432Node，HKLM 在 64 位 Python
    # 下读 WOW6432Node（WebView2 安装器写在那里）。
    import platform
    machine = str(platform.machine() or "").lower()
    for key_type, root in (("HKEY_CURRENT_USER", winreg.HKEY_CURRENT_USER),
                           ("HKEY_LOCAL_MACHINE", winreg.HKEY_LOCAL_MACHINE)):
        if machine in ("x86", "i386", "i686") or key_type == "HKEY_CURRENT_USER":
            base = r"SOFTWARE\Microsoft\EdgeUpdate\Clients"
        else:
            base = r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients"
        for guid in _WEBVIEW2_CLIENT_KEYS:
            try:
                with winreg.OpenKey(root, base + "\\" + guid) as key:
                    pv, _ = winreg.QueryValueEx(key, "pv")
            except Exception:
                continue
            ver = _version_tuple(str(pv or ""))
            if ver and ver >= WEBVIEW2_MIN_VERSION:
                return True, "WebView2 Runtime %s" % pv
    return False, "未检测到 Microsoft Edge WebView2 Runtime（需要 86.0.622.0+）"


def webview2_runtime_status() -> tuple[bool, str]:
    """供 create/run 与单测统一调用的 WebView2 可用性检查。"""
    return _detect_webview2_runtime()


class NativePanel:
    """WebView2 原生窗口控制器（一个进程只应有一个实例）。"""

    def __init__(self, address: str, url_builder, *, title: str = "乐桥AUDIO MIXING",
                 logger=None, on_loaded=None, on_user_close=None) -> None:
        self.address = str(address or "").rstrip("/")
        self.url_builder = url_builder
        self.title = title
        self._log = logger or (lambda _msg: None)
        self._on_loaded = on_loaded
        self._on_user_close = on_user_close
        self._window = None
        self._webview = None
        self._lock = threading.RLock()
        self._quitting = False
        self._tray_available = True      # 托盘不可用时，关窗口=真退出
        self._ready = threading.Event()
        self._closed = threading.Event()
        self._loaded_once = threading.Event()
        self._initial_page = ""
        self.last_error = ""

    # -- 路径 ----------------------------------------------------------------
    def _storage_dir(self) -> str:
        """WebView2 用户数据目录：绝不放 %TEMP%，卸载时随安装目录一起清掉。

        ★ 2.59.14：安装位置允许用户自定义，不能再写死 `%LOCALAPPDATA%\\Programs\\AudioMixing`；
          改为看 exe 同目录是否存在 NSIS 卸载器 `uninstall.exe`：
          · 安装版（任意自定义目录）：数据放 `<安装目录>\\webview-data`，
            卸载器 RMDir /r 安装目录时一并删除；
          · 便携版/单文件/源码运行：放 `%LOCALAPPDATA%\\Audio Mixing\\webview-data`，
            同样不在 TEMP 里，用户能在资源管理器里看见并删除。
        """
        local = os.environ.get("LOCALAPPDATA") or ""
        candidates: list[str] = []
        comp = globals().get("__compiled__")
        if comp is not None:
            for attr in ("original_argv0", "containing_dir"):
                try:
                    value = getattr(comp, attr, None)
                except Exception:
                    value = None
                if value:
                    candidates.append(str(value))
        try:
            candidates.append(str(sys.executable or ""))
        except Exception:
            pass
        try:
            candidates.append(str(sys.argv[0] or ""))
        except Exception:
            pass
        for raw in candidates:
            if not raw:
                continue
            exe = os.path.abspath(raw)
            if os.path.isdir(exe):
                exe = os.path.join(exe, "AudioMixing.exe")
            if os.path.basename(exe).lower() != "audiomixing.exe":
                continue
            exe_dir = os.path.dirname(exe)
            if os.path.isfile(os.path.join(exe_dir, "uninstall.exe")):
                path = os.path.join(exe_dir, "webview-data")
                try:
                    os.makedirs(path, exist_ok=True)
                    return path
                except OSError:
                    continue
        base = local or os.environ.get("APPDATA") or os.path.expanduser("~")
        path = os.path.join(base, "Audio Mixing", "webview-data")
        try:
            os.makedirs(path, exist_ok=True)
        except OSError:
            path = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"),
                                "Audio Mixing", "webview-data")
            try:
                os.makedirs(path, exist_ok=True)
            except OSError:
                pass
        return path

    # -- 生命周期 -------------------------------------------------------------
    def create(self, page: str = "") -> bool:
        """在**主线程**创建窗口对象（还没显示/还没跑消息循环）。失败返回 False。"""
        self._initial_page = str(page or "")
        # ★ 2.59.18：缺 WebView2 Runtime/.NET 时 pywebview 会静默退 MSHTML(IE)，
        #   必须提前拦住并返回 False，让启动器走 Edge 应用模式回退。
        wv_ok, wv_reason = webview2_runtime_status()
        if not wv_ok:
            self.last_error = "WebView2 不可用：%s" % wv_reason
            self._log("原生窗口跳过（%s），将回退 Edge 应用模式" % self.last_error)
            return False
        try:
            import webview
        except Exception as exc:
            self.last_error = "pywebview 导入失败：%s" % exc
            self._log("原生窗口不可用（pywebview 导入失败）：%s" % exc)
            return False
        try:
            url = self.url_builder(self.address, self._initial_page)
            window = webview.create_window(
                self.title,
                url=url,
                width=1000,
                height=700,
                min_size=(760, 520),
                resizable=True,
                background_color="#FFFFFF",
                confirm_close=False,
                text_select=True,
                zoomable=False,
                focus=True,
            )
            self._window = window
            self._webview = webview
            try:
                window.events.loaded += self._on_loaded_event
                window.events.closing += self._on_closing_event
            except Exception:
                pass
            return True
        except Exception as exc:
            self.last_error = "原生窗口创建失败：%s" % exc
            self._log("原生窗口创建失败：%s" % exc)
            self._window = None
            return False

    def run(self) -> bool:
        """在**主线程**运行窗口消息循环，直到窗口真正关闭（不是隐藏）。"""
        with self._lock:
            wv = self._webview
            win = self._window
            if wv is None or win is None:
                return False
        # 双重保险：即使 create 后被外部环境改了注册表/环境，也不允许跑成 MSHTML。
        wv_ok, wv_reason = webview2_runtime_status()
        if not wv_ok:
            self.last_error = "WebView2 不可用：%s" % wv_reason
            self._log("原生窗口消息循环跳过（%s），将回退 Edge 应用模式" % self.last_error)
            self._window = None
            self._webview = None
            return False
        try:
            wv.start(
                gui="edgechromium",
                private_mode=False,          # 持久化登录态/主题等；数据放固定目录，不放 TEMP
                storage_path=self._storage_dir(),
                http_server=False,           # 页面由本机 WebUI 提供，不用 pywebview 自带服务器
                debug=False,
                icon=None,
            )
            return True
        except Exception as exc:
            self._log("原生窗口运行失败：%s" % exc)
            return False
        finally:
            self._closed.set()
            self._ready.set()

    def wait_loaded(self, timeout: float = 0.0) -> bool:
        return self._loaded_once.wait(timeout) if timeout else self._loaded_once.is_set()

    def is_closed(self) -> bool:
        return self._closed.is_set()

    def set_tray_available(self, available: bool) -> None:
        self._tray_available = bool(available)

    # -- 供托盘/二次双击调用（可在任意线程） ------------------------------------
    def show(self, page: str = "") -> bool:
        with self._lock:
            win = self._window
            if win is None:
                return False
        try:
            if page:
                url = self.url_builder(self.address, page)
                win.load_url(url)
            win.show()
            try:
                win.restore()
            except Exception:
                pass
            return True
        except Exception as exc:
            self._log("显示原生窗口失败：%s" % exc)
            return False

    def hide(self) -> None:
        with self._lock:
            win = self._window
        if win is not None:
            try:
                win.hide()
            except Exception:
                pass

    def close(self) -> None:
        """真正关闭窗口（托盘退出时调用）：让主线程的 webview.start() 返回。"""
        with self._lock:
            self._quitting = True
            win = self._window
        if win is not None:
            try:
                win.destroy()
            except Exception as exc:
                self._log("关闭原生窗口失败：%s" % exc)

    # -- 窗口事件（UI 线程回调） ----------------------------------------------
    def _on_loaded_event(self) -> None:
        if self._loaded_once.is_set():
            return
        self._loaded_once.set()
        if callable(self._on_loaded):
            try:
                self._on_loaded()
            except Exception:
                pass

    def _on_closing_event(self) -> bool:
        """点窗口右上角 X：隐藏到托盘，不停止服务；托盘退出时才真正关闭。"""
        if self._quitting:
            return None          # 不取消，允许关闭
        if not self._tray_available:
            # 没有托盘可召回时，关窗口就当作退出整个程序
            self._quitting = True
            if callable(self._on_user_close):
                try:
                    self._on_user_close()
                except Exception:
                    pass
            return None
        # 取消本次关闭，并尽快隐藏（不能在 FormClosing 里同步 Hide，可能和 WinForms 互锁）
        try:
            threading.Timer(0.02, self.hide).start()
        except Exception:
            pass
        return False


def run_selftest(result_path: str) -> int:
    """冻结构建自检：验证 WebView2 原生窗口能创建、加载、点 X 隐藏到托盘、再显示、再真正退出。

    只给 `AudioMixing.exe --webview-selftest <json路径>` 用，避免正式启动路径的
    单实例锁/接管逻辑；结果写文件而不是 stdout（GUI 子系统没有控制台）。
    """
    import ctypes
    import http.server
    import time

    out = {"ok": False, "create": False, "loaded": False, "run": False,
           "closed": False, "x_hides": False, "show_again": False, "error": ""}
    title = "AudioMixing WebView selftest"
    body = (b"<!doctype html><meta charset='utf-8'><title>selftest</title>"
            b"<h1 style='font-family:sans-serif'>WebView2 native window OK</h1>")

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = None
    try:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        loaded = threading.Event()
        panel = NativePanel(
            "http://127.0.0.1:%d" % port,
            lambda addr, page: addr + ("/" + page if page else "/"),
            title=title, on_loaded=loaded.set,
        )
        out["storage_dir"] = panel._storage_dir()
        out["create"] = bool(panel.create(""))
        if not out["create"]:
            out["error"] = panel.last_error or "create failed"
            return _write_selftest(out, result_path)

        def _driver() -> None:
            if not loaded.wait(20):
                out["error"] = "loaded timeout"
                panel.close()
                return
            out["loaded"] = True
            time.sleep(0.5)
            try:
                u32 = ctypes.windll.user32
                u32.FindWindowW.restype = ctypes.c_void_p
                u32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
                u32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                             ctypes.c_size_t, ctypes.c_size_t]
                u32.IsWindowVisible.argtypes = [ctypes.c_void_p]
                hwnd = u32.FindWindowW(None, title)
                if hwnd:
                    u32.PostMessageW(hwnd, 0x0010, 0, 0)  # X / WM_CLOSE
                    time.sleep(0.7)
                    out["x_hides"] = (not panel.is_closed()
                                      and not bool(u32.IsWindowVisible(hwnd)))
                    panel.show("")
                    time.sleep(0.7)
                    out["show_again"] = (not panel.is_closed()
                                         and bool(u32.IsWindowVisible(hwnd)))
            except Exception as exc:
                out["error"] = "driver: %s" % exc
            finally:
                panel.close()

        driver = threading.Thread(target=_driver, daemon=True)
        driver.start()
        out["run"] = bool(panel.run())
        driver.join(2.0)
        out["closed"] = bool(panel.is_closed())
        out["ok"] = bool(out["run"] and out["closed"] and out["loaded"]
                         and out["x_hides"] and out["show_again"] and not out["error"])
    except Exception as exc:
        out["error"] = "%s: %s" % (type(exc).__name__, exc)
    finally:
        try:
            if server is not None:
                server.shutdown()
        except Exception:
            pass
    return _write_selftest(out, result_path)


def _write_selftest(out: dict, result_path: str) -> int:
    import json
    try:
        parent = os.path.dirname(os.path.abspath(result_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(result_path, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2)
    except Exception:
        pass
    return 0 if out.get("ok") else 1
