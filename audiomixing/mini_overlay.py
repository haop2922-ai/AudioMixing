"""★ 2.58：PC 迷你悬浮窗（清晰版 + 吸附边缘只露一条边 + 可切换鼠标穿透调位置）。

- 置顶、无边框；默认点击完全穿透（WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE），
  不抢焦点、不挡鼠标操作；
- 不透明度 30%~100%；设置页/托盘手动开关（默认关闭）；
- 数据直接读本机引擎 `node.overlay_items()`，不额外开端口、不走 HTTP 轮询；
- 小球+外圈颜色：绿/黄/红/空心灰；2 次采样（约 2 秒）同色才切换，避免红绿乱闪；
- 域按成员逐个显示；只听显示广播源（无源灰“听”）；广播发送无逐听众反馈，只显示灰“播”；
- 按屏幕 DPI 缩放 + GDI+ 抗锯齿绘制（圆环/文字更清晰），像素级透明（UpdateLayeredWindow）；
- 吸附左/右边缘后平时把每个圆环缩成对应颜色的小圆点（绿/黄/红，未测到/无反馈为空心灰），
  鼠标靠边自动展开完整浮窗，移开收回；点击穿透状态下圆点/完整浮窗照常显示；
- 设置页/托盘可勾选“允许鼠标拖动（关闭点击穿透）”：此时浮窗恢复鼠标操作，可拖到任意位置，
  拖到左/右边缘自动吸附；拖好后取消勾选恢复点击穿透与边缘收纳。位置保存在 config 中。
"""

from __future__ import annotations

import ctypes
import sys
import threading
from typing import Any, Callable

IS_WIN = sys.platform == "win32"

COLOR_GRAY = 0
COLOR_GREEN = 1
COLOR_YELLOW = 2
COLOR_RED = 3

MIN_OPACITY = 30
MAX_OPACITY = 100
DEFAULT_OPACITY = 80
MAX_SLOTS = 6

_LWA_ALPHA = 0x00000002
_SWP_NOACTIVATE = 0x0010
_SWP_FRAMECHANGED = 0x0020
_SWP_NOMOVE = 0x0002
_SWP_NOSIZE = 0x0001
_SWP_NOZORDER = 0x0004
_GWL_EXSTYLE = -20
_HTTRANSPARENT = -1
_IDC_SIZEALL = 32646


def clamp_opacity(value: Any) -> int:
    try:
        v = int(value)
    except (TypeError, ValueError):
        v = DEFAULT_OPACITY
    return max(MIN_OPACITY, min(MAX_OPACITY, v))


def _normalize_color(value: Any) -> int:
    try:
        c = int(value)
    except (TypeError, ValueError):
        return COLOR_GRAY
    return c if COLOR_GRAY <= c <= COLOR_RED else COLOR_GRAY


def hidden_dot_states(items: list[dict[str, Any]] | None,
                      max_slots: int = MAX_SLOTS) -> list[int]:
    """贴边隐藏态的小圆点状态：每个设备一个圆点（颜色=当前连接情况），最多 max_slots 个。

    设备数超过上限时，最后一个点用空心灰表示“还有更多”；空列表返回空列表。
    """
    rows = [it for it in (items or []) if isinstance(it, dict)]
    n = min(max(0, int(max_slots)), len(rows))
    more = len(rows) > n
    out: list[int] = []
    for i in range(n):
        if more and i == n - 1:
            out.append(COLOR_GRAY)
        else:
            out.append(_normalize_color(rows[i].get("color")))
    return out


def edge_hover_active(dock: str, screen_w: int, win_x: int, win_y: int, win_w: int, win_h: int,
                      cursor_x: int, cursor_y: int, was_expanded: bool = False,
                      scale: float = 1.0, screen_h: int = 0) -> bool:
    """吸附边是否应展开：收起时靠边触发，已展开时用更宽的保持区（避免鼠标移到浮窗上又立刻收回）。

    支持 left/right/top/bottom 四边；top/bottom 用 screen_h 判断上下边，横向坐标按 win_x/win_w 限制。
    """
    if dock not in ("left", "right", "top", "bottom"):
        return False
    try:
        s = max(1.0, float(scale or 1.0))
        sw = int(screen_w)
        x = int(win_x)
        y = int(win_y)
        w = int(win_w)
        h = int(win_h)
        cx = int(cursor_x)
        cy = int(cursor_y)
        sh = int(screen_h or 0)
    except (TypeError, ValueError):
        return False
    pad = max(60, int(round(70 * s)))
    gap = 8
    trigger = max(28, int(round(36 * s)))
    keep = max(12, int(round(18 * s)))
    if dock in ("left", "right"):
        if cy < y - pad or cy > y + h + pad:
            return False
        if was_expanded:
            if dock == "right":
                return cx >= sw - w - gap - keep
            return cx <= gap + w + keep
        if dock == "right":
            return cx >= sw - trigger
        return cx <= trigger
    if sh <= 0:
        return False
    if cx < x - pad or cx > x + w + pad:
        return False
    if was_expanded:
        if dock == "top":
            return cy <= gap + h + keep
        return cy >= sh - h - gap - keep
    if dock == "top":
        return cy <= trigger
    return cy >= sh - trigger


class LinkStabilizer:
    """同一设备连续两次（约 2 秒）同色才切换；设备消失清掉状态。"""

    def __init__(self) -> None:
        self._stable: dict[str, int] = {}
        self._pending: dict[str, int] = {}
        self._count: dict[str, int] = {}

    def reset(self) -> None:
        self._stable.clear()
        self._pending.clear()
        self._count.clear()

    def apply(self, items: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for it in items or []:
            if not isinstance(it, dict):
                continue
            key = str(it.get("key") or "")
            if not key or key in seen:
                continue
            seen.add(key)
            raw = _normalize_color(it.get("color"))
            cur = self._stable.get(key)
            if cur is None:
                self._stable[key] = raw
                shown = raw
            else:
                shown = cur
                if cur != raw:
                    pending = self._pending.get(key)
                    count = (self._count.get(key, 0) + 1) if pending == raw else 1
                    if count >= 2:
                        self._stable[key] = raw
                        self._pending.pop(key, None)
                        self._count.pop(key, None)
                        shown = raw
                    else:
                        self._pending[key] = raw
                        self._count[key] = count
                else:
                    self._pending.pop(key, None)
                    self._count.pop(key, None)
            out.append({
                "key": key,
                "label": str(it.get("label") or ""),
                "color": shown,
            })
        for key in list(self._stable.keys()):
            if key not in seen:
                self._stable.pop(key, None)
                self._pending.pop(key, None)
                self._count.pop(key, None)
        return out


def make_provider(node: Any) -> Callable[[], dict[str, Any]]:
    """给悬浮窗线程用的实时状态读取器；只读 config 与引擎内存快照。"""

    def provider() -> dict[str, Any]:
        cfg = getattr(node, "config", None)
        enabled = bool(getattr(cfg, "mini_overlay", False))
        opacity = clamp_opacity(getattr(cfg, "mini_overlay_opacity", DEFAULT_OPACITY))
        interactive = bool(getattr(cfg, "mini_overlay_interactive", False))
        dock = str(getattr(cfg, "mini_overlay_dock", "right") or "").strip().lower()
        if dock not in ("left", "right", "top", "bottom", ""):
            dock = "right"
        try:
            px = max(0, int(getattr(cfg, "mini_overlay_x", 0) or 0))
        except (TypeError, ValueError):
            px = 0
        try:
            py = max(0, int(getattr(cfg, "mini_overlay_y", 0) or 0))
        except (TypeError, ValueError):
            py = 0
        items: list[dict[str, Any]] = []
        if enabled:
            try:
                items = list(node.overlay_items())
            except Exception:
                items = []
        return {
            "enabled": enabled,
            "opacity": opacity,
            "interactive": interactive,
            "dock": dock,
            "x": px,
            "y": py,
            "items": items,
        }

    return provider


def make_saver(node: Any) -> Callable[[str, int, int], None]:
    """拖动结束保存吸附边/位置到 config（只写本机配置，不发网络）。"""

    def save(dock: str, x: int, y: int) -> None:
        cfg = getattr(node, "config", None)
        if cfg is None:
            return
        try:
            setattr(cfg, "mini_overlay_dock",
                    dock if dock in ("left", "right", "top", "bottom", "") else "")
            setattr(cfg, "mini_overlay_x", max(0, int(x)))
            setattr(cfg, "mini_overlay_y", max(0, int(y)))
            saver = getattr(cfg, "save", None)
            if callable(saver):
                saver()
        except Exception:
            pass

    return save


if IS_WIN:
    from ctypes import wintypes

    class WNDCLASSW(ctypes.Structure):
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

    class RECT(ctypes.Structure):
        _fields_ = [
            ("left", wintypes.LONG),
            ("top", wintypes.LONG),
            ("right", wintypes.LONG),
            ("bottom", wintypes.LONG),
        ]

    class POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    class SIZE(ctypes.Structure):
        _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]

    class RECTF(ctypes.Structure):
        _fields_ = [
            ("X", ctypes.c_float),
            ("Y", ctypes.c_float),
            ("Width", ctypes.c_float),
            ("Height", ctypes.c_float),
        ]

    class BLENDFUNCTION(ctypes.Structure):
        _fields_ = [
            ("BlendOp", wintypes.BYTE),
            ("BlendFlags", wintypes.BYTE),
            ("SourceConstantAlpha", wintypes.BYTE),
            ("AlphaFormat", wintypes.BYTE),
        ]

    class GdiplusStartupInput(ctypes.Structure):
        _fields_ = [
            ("GdiplusVersion", wintypes.UINT),
            ("DebugEventCallback", ctypes.c_void_p),
            ("SuppressBackgroundThread", wintypes.BOOL),
            ("SuppressExternalCodecs", wintypes.BOOL),
        ]
else:  # pragma: no cover - 非 Windows 只允许纯函数测试
    WNDCLASSW = RECT = POINT = SIZE = RECTF = BLENDFUNCTION = GdiplusStartupInput = object  # type: ignore


def _argb(a: int, r: int, g: int, b: int) -> int:
    return ((int(a) & 0xFF) << 24) | ((int(r) & 0xFF) << 16) | ((int(g) & 0xFF) << 8) | (int(b) & 0xFF)


_PALETTE = {
    COLOR_GRAY: _argb(255, 148, 163, 184),
    COLOR_GREEN: _argb(255, 34, 197, 94),
    COLOR_YELLOW: _argb(255, 234, 179, 8),
    COLOR_RED: _argb(255, 239, 68, 68),
}
_BG = _argb(0xEB, 11, 18, 32)        # 深色半透明胶囊底（窗口再加 30~100% 不透明度）
_FILL = _argb(255, 30, 41, 59)
_TEXT = _argb(255, 248, 250, 252)
_BORDER = _argb(0x66, 148, 163, 184)


class _OverlayWindow:
    """独立线程里的置顶穿透窗口（1 秒刷新数据、约 8Hz 检查边缘悬停/拖动）。"""

    WINDOW_CLASS = "AudioMixingMiniOverlayWnd"

    def __init__(self, provider: Callable[[], dict[str, Any]],
                 saver: Callable[[str, int, int], None] | None = None) -> None:
        self.provider = provider
        self.saver = saver
        self.stabilizer = LinkStabilizer()
        self.hwnd: int = 0
        self.visible = False
        self._thread: threading.Thread | None = None
        self._tid: int = 0
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._wndproc = None
        self._gdiplus_token: int = 0
        self._enabled = False
        self._opacity = DEFAULT_OPACITY
        self._interactive = False
        self._style_interactive = False
        self._dock = "right"
        self._free_x = 0
        self._free_y = 0
        self._raw_items: list[dict[str, Any]] = []
        self._items: list[dict[str, Any]] = []
        self._w = 0
        self._h = 0
        self._cur_x = 0
        self._cur_y = 0
        self._cur_hidden = False
        self._dragging = False
        self._scale = 1.0
        self._declare()

    def _declare(self) -> None:
        if not IS_WIN:
            return
        from ctypes import c_int, c_void_p, c_size_t, c_ssize_t

        u = ctypes.windll.user32
        g = ctypes.windll.gdi32
        k = ctypes.windll.kernel32
        gp = ctypes.windll.gdiplus

        u.DefWindowProcW.restype = c_ssize_t
        u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.CreateWindowExW.restype = wintypes.HWND
        u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                      wintypes.DWORD, c_int, c_int, c_int, c_int,
                                      wintypes.HWND, wintypes.HANDLE, wintypes.HANDLE, c_void_p]
        u.RegisterClassW.argtypes = [c_void_p]
        u.RegisterClassW.restype = wintypes.WORD
        u.DestroyWindow.argtypes = [wintypes.HWND]
        u.ShowWindow.argtypes = [wintypes.HWND, c_int]
        u.SetWindowPos.restype = wintypes.BOOL
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, c_int, c_int,
                                   c_int, c_int, wintypes.UINT]
        u.SetTimer.argtypes = [wintypes.HWND, c_size_t, wintypes.UINT, c_void_p]
        u.SetTimer.restype = c_size_t
        u.KillTimer.argtypes = [wintypes.HWND, c_size_t]
        u.GetMessageW.argtypes = [c_void_p, wintypes.HWND, wintypes.UINT, wintypes.UINT]
        u.GetMessageW.restype = c_int
        u.TranslateMessage.argtypes = [c_void_p]
        u.DispatchMessageW.argtypes = [c_void_p]
        u.DispatchMessageW.restype = c_ssize_t
        u.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.PostQuitMessage.argtypes = [c_int]
        u.GetSystemMetrics.argtypes = [c_int]
        u.GetSystemMetrics.restype = c_int
        # ★ 2026-12-27 修复：ctypes.windll.user32 是进程共享的函数对象，GetCursorPos 的 argtypes
        # 不能写成 POINTER(本模块自定义 POINT)——否则会覆盖托盘线程的声明，让托盘调用
        # GetCursorPos(byref(wintypes.POINT)) 抛 ArgumentError、右键菜单静默失败。
        u.GetCursorPos.argtypes = [ctypes.c_void_p]
        u.GetCursorPos.restype = wintypes.BOOL
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
        u.GetWindowRect.restype = wintypes.BOOL
        u.ReleaseCapture.restype = wintypes.BOOL
        u.SendMessageW.restype = c_ssize_t
        u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.LoadCursorW.restype = c_void_p
        u.LoadCursorW.argtypes = [wintypes.HANDLE, c_void_p]
        u.SetCursor.restype = c_void_p
        u.SetCursor.argtypes = [c_void_p]
        u.GetDC.restype = c_void_p
        u.GetDC.argtypes = [wintypes.HWND]
        u.ReleaseDC.argtypes = [wintypes.HWND, c_void_p]
        u.ValidateRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
        u.ValidateRect.restype = wintypes.BOOL
        u.UpdateLayeredWindow.restype = wintypes.BOOL
        u.UpdateLayeredWindow.argtypes = [wintypes.HWND, c_void_p, ctypes.POINTER(POINT),
                                          ctypes.POINTER(SIZE), c_void_p, ctypes.POINTER(POINT),
                                          wintypes.DWORD, ctypes.POINTER(BLENDFUNCTION),
                                          wintypes.DWORD]
        try:
            u.SetWindowLongPtrW.restype = c_ssize_t
            u.SetWindowLongPtrW.argtypes = [wintypes.HWND, c_int, c_ssize_t]
        except Exception:
            u.SetWindowLongW.restype = c_ssize_t
            u.SetWindowLongW.argtypes = [wintypes.HWND, c_int, c_ssize_t]

        g.CreateCompatibleDC.restype = c_void_p
        g.CreateCompatibleDC.argtypes = [c_void_p]
        g.DeleteDC.argtypes = [c_void_p]
        g.SelectObject.restype = c_void_p
        g.SelectObject.argtypes = [c_void_p, c_void_p]
        g.DeleteObject.restype = wintypes.BOOL
        g.DeleteObject.argtypes = [c_void_p]

        k.GetModuleHandleW.restype = wintypes.HANDLE
        k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        k.GetCurrentThreadId.restype = wintypes.DWORD
        k.GetCurrentThreadId.argtypes = []

        gp.GdiplusStartup.restype = c_int
        gp.GdiplusStartup.argtypes = [ctypes.POINTER(c_size_t), ctypes.POINTER(GdiplusStartupInput), c_void_p]
        gp.GdiplusShutdown.argtypes = [c_size_t]
        gp.GdipCreateBitmapFromScan0.restype = c_int
        gp.GdipCreateBitmapFromScan0.argtypes = [c_int, c_int, c_int, c_int, c_void_p,
                                                 ctypes.POINTER(c_void_p)]
        gp.GdipGetImageGraphicsContext.restype = c_int
        gp.GdipGetImageGraphicsContext.argtypes = [c_void_p, ctypes.POINTER(c_void_p)]
        gp.GdipDisposeImage.argtypes = [c_void_p]
        gp.GdipDeleteGraphics.argtypes = [c_void_p]
        gp.GdipSetSmoothingMode.restype = c_int
        gp.GdipSetSmoothingMode.argtypes = [c_void_p, c_int]
        gp.GdipSetTextRenderingHint.restype = c_int
        gp.GdipSetTextRenderingHint.argtypes = [c_void_p, c_int]
        gp.GdipCreateSolidFill.restype = c_int
        gp.GdipCreateSolidFill.argtypes = [wintypes.DWORD, ctypes.POINTER(c_void_p)]
        gp.GdipDeleteBrush.argtypes = [c_void_p]
        gp.GdipFillEllipse.restype = c_int
        gp.GdipFillEllipse.argtypes = [c_void_p, c_void_p, ctypes.c_float, ctypes.c_float,
                                       ctypes.c_float, ctypes.c_float]
        gp.GdipFillRectangle.restype = c_int
        gp.GdipFillRectangle.argtypes = [c_void_p, c_void_p, ctypes.c_float, ctypes.c_float,
                                         ctypes.c_float, ctypes.c_float]
        gp.GdipCreatePen1.restype = c_int
        gp.GdipCreatePen1.argtypes = [wintypes.DWORD, ctypes.c_float, c_int, ctypes.POINTER(c_void_p)]
        gp.GdipDeletePen.argtypes = [c_void_p]
        gp.GdipDrawEllipse.restype = c_int
        gp.GdipDrawEllipse.argtypes = [c_void_p, c_void_p, ctypes.c_float, ctypes.c_float,
                                       ctypes.c_float, ctypes.c_float]
        gp.GdipCreateFontFamilyFromName.restype = c_int
        gp.GdipCreateFontFamilyFromName.argtypes = [wintypes.LPCWSTR, c_void_p, ctypes.POINTER(c_void_p)]
        gp.GdipDeleteFontFamily.argtypes = [c_void_p]
        gp.GdipCreateFont.restype = c_int
        gp.GdipCreateFont.argtypes = [c_void_p, ctypes.c_float, c_int, c_int, ctypes.POINTER(c_void_p)]
        gp.GdipDeleteFont.argtypes = [c_void_p]
        gp.GdipCreateStringFormat.restype = c_int
        gp.GdipCreateStringFormat.argtypes = [c_int, wintypes.WORD, ctypes.POINTER(c_void_p)]
        gp.GdipDeleteStringFormat.argtypes = [c_void_p]
        gp.GdipSetStringFormatAlign.restype = c_int
        gp.GdipSetStringFormatAlign.argtypes = [c_void_p, c_int]
        gp.GdipSetStringFormatLineAlign.restype = c_int
        gp.GdipSetStringFormatLineAlign.argtypes = [c_void_p, c_int]
        gp.GdipDrawString.restype = c_int
        gp.GdipDrawString.argtypes = [c_void_p, wintypes.LPCWSTR, c_int, c_void_p,
                                      ctypes.POINTER(RECTF), c_void_p, c_void_p]
        gp.GdipCreateHBITMAPFromBitmap.restype = c_int
        gp.GdipCreateHBITMAPFromBitmap.argtypes = [c_void_p, ctypes.POINTER(c_void_p), wintypes.DWORD]

    def start(self) -> None:
        if not IS_WIN or self._thread is not None:
            return
        self._stop.clear()
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="am-mini-overlay", daemon=True)
        self._thread.start()
        self._ready.wait(2.0)

    def stop(self) -> None:
        if not IS_WIN:
            return
        self._stop.set()
        tid = self._tid
        if tid:
            try:
                ctypes.windll.user32.PostThreadMessageW(tid, 0x0012, 0, 0)  # WM_QUIT
            except Exception:
                pass
        t = self._thread
        self._thread = None
        if t is not None:
            t.join(1.5)

    def _dpi_scale(self) -> float:
        try:
            u = ctypes.windll.user32
            fn = getattr(u, "GetDpiForWindow", None)
            if fn is not None:
                fn.restype = ctypes.c_uint
                fn.argtypes = [wintypes.HWND]
                dpi = int(fn(self.hwnd))
                if dpi > 0:
                    return max(1.0, min(3.0, dpi / 96.0))
        except Exception:
            pass
        try:
            g = ctypes.windll.gdi32
            u = ctypes.windll.user32
            hdc = u.GetDC(None)
            dpi = int(g.GetDeviceCaps(hdc, 88)) if hdc else 96
            if hdc:
                u.ReleaseDC(None, hdc)
            if dpi > 0:
                return max(1.0, min(3.0, dpi / 96.0))
        except Exception:
            pass
        return 1.0

    # ---- 窗口与消息 ----
    def _run(self) -> None:
        if not IS_WIN:
            return
        u = ctypes.windll.user32
        k = ctypes.windll.kernel32
        gp = ctypes.windll.gdiplus
        self._tid = int(k.GetCurrentThreadId())
        try:
            gi = GdiplusStartupInput(1, None, 0, 0)
            tok = ctypes.c_size_t(0)
            status = gp.GdiplusStartup(ctypes.byref(tok), ctypes.byref(gi), None)
            self._gdiplus_token = int(tok.value) if status == 0 else 0
        except Exception:
            self._gdiplus_token = 0

        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                     wintypes.WPARAM, wintypes.LPARAM)

        def handler(hwnd, msg, wparam, lparam):
            if msg == 0x0113:          # WM_TIMER
                if int(wparam) == 1:
                    self._refresh_data()
                else:
                    self._position_update(force=False)
                return 0
            if msg == 0x0014:          # WM_ERASEBKGND：分层窗口自己画，不擦背景
                return 1
            if msg == 0x000F:          # WM_PAINT：内容全部由 UpdateLayeredWindow 提供
                u.ValidateRect(hwnd, None)
                return 0
            if msg == 0x0084:          # WM_NCHITTEST
                if self._interactive:
                    return u.DefWindowProcW(hwnd, msg, wparam, lparam)
                return _HTTRANSPARENT  # 点击穿透
            if msg == 0x0020:          # WM_SETCURSOR
                if self._interactive:
                    cur = u.LoadCursorW(None, ctypes.c_void_p(_IDC_SIZEALL))
                    if cur:
                        u.SetCursor(cur)
                    return 1
                return u.DefWindowProcW(hwnd, msg, wparam, lparam)
            if msg == 0x0201:          # WM_LBUTTONDOWN
                if self._interactive:
                    self._dragging = True
                    u.ReleaseCapture()
                    u.SendMessageW(hwnd, 0x00A1, 2, 0)   # WM_NCLBUTTONDOWN / HTCAPTION → 原生拖动
                    self._dragging = False
                    self._on_drag_end()
                    return 0
                return 0
            if msg == 0x0232:          # WM_EXITSIZEMOVE
                if self._interactive:
                    self._on_drag_end()
                return 0
            if msg == 0x0010:          # WM_CLOSE
                u.DestroyWindow(hwnd)
                return 0
            if msg == 0x0002:          # WM_DESTROY
                u.KillTimer(hwnd, 1)
                u.KillTimer(hwnd, 2)
                u.PostQuitMessage(0)
                return 0
            return u.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc = WNDPROC(handler)
        hinst = k.GetModuleHandleW(None)
        cls = WNDCLASSW()
        cls.lpfnWndProc = ctypes.cast(self._wndproc, ctypes.c_void_p)
        cls.hInstance = hinst
        cls.lpszClassName = self.WINDOW_CLASS
        if not u.RegisterClassW(ctypes.byref(cls)):
            if k.GetLastError() != 1410:
                self._ready.set()
                return
        ex_style = 0x00080000 | 0x00000020 | 0x00000008 | 0x00000080 | 0x08000000
        # WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        hwnd = u.CreateWindowExW(ex_style, self.WINDOW_CLASS, "AudioMixingMiniOverlay",
                                  0x80000000, 0, 0, 60, 120, None, None, hinst, None)
        if not hwnd:
            self._ready.set()
            return
        self.hwnd = int(hwnd)
        self._scale = self._dpi_scale()
        u.SetTimer(hwnd, 1, 1000, None)   # 1 秒刷新链路数据
        u.SetTimer(hwnd, 2, 120, None)    # 约 8Hz 检查边缘悬停/位置变化（不取数据）
        self._ready.set()
        self._refresh_data()
        msg = wintypes.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))
        self.hwnd = 0
        self.visible = False
        if self._gdiplus_token:
            try:
                gp.GdiplusShutdown(ctypes.c_size_t(self._gdiplus_token))
            except Exception:
                pass
            self._gdiplus_token = 0

    # ---- 数据 ----
    def _refresh_data(self) -> None:
        if not self.hwnd:
            return
        try:
            st = self.provider()
        except Exception:
            st = {}
        self._enabled = bool(st.get("enabled", False))
        self._opacity = clamp_opacity(st.get("opacity", DEFAULT_OPACITY))
        self._interactive = bool(st.get("interactive", False))
        dock = str(st.get("dock", "right") or "").strip().lower()
        self._dock = dock if dock in ("left", "right", "top", "bottom", "") else "right"
        try:
            self._free_x = max(0, int(st.get("x", 0) or 0))
            self._free_y = max(0, int(st.get("y", 0) or 0))
        except (TypeError, ValueError):
            self._free_x = 0
            self._free_y = 0
        raw = list(st.get("items") or []) if self._enabled else []
        if not self._enabled or not raw:
            self.stabilizer.reset()
            self._items = []
            self._raw_items = []
        else:
            self._raw_items = raw
            self._items = self.stabilizer.apply(raw)
        self._apply_interactive_style()
        self._position_update(force=True)

    def _apply_interactive_style(self) -> None:
        if not self.hwnd or self._style_interactive == self._interactive:
            return
        self._style_interactive = self._interactive
        u = ctypes.windll.user32
        ex = 0x00080000 | 0x00000008 | 0x00000080 | 0x08000000
        if not self._interactive:
            ex |= 0x00000020
        setter = getattr(u, "SetWindowLongPtrW", None) or getattr(u, "SetWindowLongW", None)
        if setter is not None:
            try:
                setter(self.hwnd, _GWL_EXSTYLE, ex)
            except Exception:
                pass
        u.SetWindowPos(self.hwnd, None, 0, 0, 0, 0,
                       _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOZORDER | _SWP_NOACTIVATE | _SWP_FRAMECHANGED)

    def _is_horizontal(self) -> bool:
        return self._dock in ("top", "bottom")

    def _metrics(self) -> tuple[int, int, int, int]:
        """按吸附边自动选择方向：左/右竖排，上/下横排；自由位置保持竖排。"""
        s = self._scale
        cross = max(36, int(round(60 * s)))
        pad = max(5, int(round(10 * s)))
        slot = max(26, int(round(42 * s)))
        n = max(1, min(MAX_SLOTS, len(self._items)))
        length = pad * 2 + n * slot
        # 贴边隐藏后露出的小圆点条：比旧版 12px 稍宽，保证圆点+深色底条清晰可见。
        peek = max(14, int(round(20 * s)))
        if self._is_horizontal():
            return length, cross, slot, peek
        return cross, length, slot, peek

    def _clamp_y(self, sh: int, h: int) -> int:
        if self._free_y > 0:
            return max(0, min(max(0, sh - h), self._free_y))
        return max(0, (sh - h) // 2)

    def _clamp_x(self, sw: int, w: int) -> int:
        if self._free_x > 0:
            return max(0, min(max(0, sw - w), self._free_x))
        return max(0, (sw - w) // 2)

    def _hover_near_edge(self, dock: str, sw: int, sh: int, x: int, y: int, w: int, h: int) -> bool:
        try:
            pt = POINT()
            if not ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
                return False
        except Exception:
            return False
        was_expanded = bool(self.visible and not self._cur_hidden)
        return edge_hover_active(dock, sw, x, y, w, h, pt.x, pt.y,
                                 was_expanded=was_expanded, scale=self._scale, screen_h=sh)

    def _position_update(self, force: bool = False) -> None:
        if not self.hwnd:
            return
        if not self._enabled or not self._items:
            self._hide()
            return
        if self._dragging:
            return
        u = ctypes.windll.user32
        sw = int(u.GetSystemMetrics(0))
        sh = int(u.GetSystemMetrics(1))
        w, h, _slot, peek = self._metrics()
        hidden = False
        if self._dock in ("left", "right", "top", "bottom"):
            # 只要贴了边就自动收起成小圆点，鼠标靠近再展开（拖动模式下同样如此，靠近后即可拖）。
            if self._dock in ("left", "right"):
                x_exp = (max(0, sw - w - 8) if self._dock == "right" else 8)
                y_exp = self._clamp_y(sh, h)
            else:
                x_exp = self._clamp_x(sw, w)
                y_exp = (8 if self._dock == "top" else max(0, sh - h - 8))
            hover = self._hover_near_edge(self._dock, sw, sh, x_exp, y_exp, w, h)
            if hover:
                x, y = x_exp, y_exp
            else:
                hidden = True
                if self._dock == "left":
                    x, y = -(w - peek), y_exp
                elif self._dock == "right":
                    x, y = sw - peek, y_exp
                elif self._dock == "top":
                    x, y = x_exp, -(h - peek)
                else:
                    x, y = x_exp, sh - peek
        else:
            x = max(0, min(max(0, sw - w), self._free_x))
            y = max(0, min(max(0, sh - h), self._free_y))
        if (not force and x == self._cur_x and y == self._cur_y and w == self._w
                and h == self._h and hidden == self._cur_hidden and self.visible):
            return
        self._render(x, y, w, h, hidden)

    def _hide(self) -> None:
        if self.visible and self.hwnd:
            try:
                ctypes.windll.user32.ShowWindow(self.hwnd, 0)
            except Exception:
                pass
        self.visible = False

    def _on_drag_end(self) -> None:
        if not self.hwnd:
            return
        u = ctypes.windll.user32
        rc = RECT()
        if not u.GetWindowRect(self.hwnd, ctypes.byref(rc)):
            return
        sw = int(u.GetSystemMetrics(0))
        sh = int(u.GetSystemMetrics(1))
        w, h, _slot, _peek = self._metrics()
        snap = max(24, int(round(56 * self._scale)))
        edges = {
            "left": int(rc.left),
            "right": int(sw - rc.right),
            "top": int(rc.top),
            "bottom": int(sh - rc.bottom),
        }
        best = min(edges, key=lambda k: edges[k])
        dock = best if edges[best] <= snap else ""
        x = max(0, min(max(0, sw - w), int(rc.left)))
        y = max(0, min(max(0, sh - h), int(rc.top)))
        self._dock = dock
        self._free_x = x
        self._free_y = y
        if self.saver is not None:
            try:
                self.saver(dock, x, y)
            except Exception:
                pass
        self._position_update(force=True)

    # ---- GDI+ 绘制 + UpdateLayeredWindow ----
    def _render(self, x: int, y: int, w: int, h: int, hidden: bool) -> None:
        if not IS_WIN or not self.hwnd or self._gdiplus_token == 0:
            return
        from ctypes import c_float, c_int, c_void_p

        u = ctypes.windll.user32
        g = ctypes.windll.gdi32
        gp = ctypes.windll.gdiplus
        bitmap = c_void_p()
        graphics = c_void_p()
        hbm = c_void_p()
        mem_dc = None
        screen_dc = None
        old_bmp = None
        created: list[tuple[Any, str]] = []
        try:
            # PixelFormat32bppPARGB = 0xE200B（预乘 alpha，适合 UpdateLayeredWindow）
            if gp.GdipCreateBitmapFromScan0(w, h, 0, 0xE200B, None, ctypes.byref(bitmap)) != 0:
                return
            if gp.GdipGetImageGraphicsContext(bitmap, ctypes.byref(graphics)) != 0:
                return
            gp.GdipSetSmoothingMode(graphics, 4)       # AntiAlias
            gp.GdipSetTextRenderingHint(graphics, 4)   # AntiAliasGridFit

            def brush(argb: int):
                hb = c_void_p()
                if gp.GdipCreateSolidFill(argb, ctypes.byref(hb)) == 0:
                    created.append((hb, "brush"))
                    return hb
                return None

            def pen(argb: int, width: Any):
                hp = c_void_p()
                try:
                    wf = float(getattr(width, "value", width))
                except (TypeError, ValueError):
                    wf = 1.0
                if gp.GdipCreatePen1(argb, c_float(wf), 0, ctypes.byref(hp)) == 0:
                    created.append((hp, "pen"))
                    return hp
                return None

            if hidden:
                # 贴边隐藏时显示一条深色小边条，里面每个设备一个小圆点：
                # 绿/黄/红实心，未测到/无反馈为空心灰；左/右吸附竖排，上/下吸附横排。
                # 鼠标靠近自动展开完整浮窗；点击穿透状态下圆点同样显示。
                s = self._scale
                _w, _h, slot, peek = self._metrics()
                pad = max(5, int(round(10 * s)))
                dot_r = max(2.6, 4.4 * s)
                dots = hidden_dot_states(self._items)
                horiz = self._is_horizontal()
                tab = brush(_BG)
                if tab:
                    if horiz:
                        y0 = 0.0 if self._dock == "bottom" else max(0.0, h - peek)
                        r = peek / 2.0
                        gp.GdipFillRectangle(graphics, tab, c_float(r), c_float(y0),
                                             c_float(max(0.0, w - 2.0 * r)), c_float(peek))
                        gp.GdipFillEllipse(graphics, tab, 0.0, c_float(y0), c_float(peek), c_float(peek))
                        gp.GdipFillEllipse(graphics, tab, c_float(max(0.0, w - peek)), c_float(y0),
                                           c_float(peek), c_float(peek))
                    else:
                        x0 = 0.0 if self._dock == "right" else max(0.0, w - peek)
                        r = peek / 2.0
                        gp.GdipFillRectangle(graphics, tab, c_float(x0), c_float(r),
                                             c_float(peek), c_float(max(0.0, h - 2.0 * r)))
                        gp.GdipFillEllipse(graphics, tab, c_float(x0), 0.0, c_float(peek), c_float(peek))
                        gp.GdipFillEllipse(graphics, tab, c_float(x0), c_float(max(0.0, h - peek)),
                                           c_float(peek), c_float(peek))
                for i, semantic in enumerate(dots):
                    if horiz:
                        cx = pad + i * slot + slot / 2.0
                        cy = (peek / 2.0) if self._dock == "bottom" else (h - peek / 2.0)
                    else:
                        cx = (peek / 2.0) if self._dock == "right" else (w - peek / 2.0)
                        cy = pad + i * slot + slot / 2.0
                    if semantic == COLOR_GRAY:
                        rp = pen(_PALETTE[COLOR_GRAY], c_float(max(1.4, 1.8 * s)))
                        if rp:
                            gp.GdipDrawEllipse(graphics, rp, c_float(cx - dot_r), c_float(cy - dot_r),
                                               c_float(2 * dot_r), c_float(2 * dot_r))
                    else:
                        dot = brush(_PALETTE[semantic])
                        if dot:
                            gp.GdipFillEllipse(graphics, dot, c_float(cx - dot_r), c_float(cy - dot_r),
                                               c_float(2 * dot_r), c_float(2 * dot_r))
            else:
                horiz = self._is_horizontal()
                # 胶囊背景：左/右为竖条，上/下为横条
                bg = brush(_BG)
                if bg:
                    if horiz:
                        r = h / 2.0
                        gp.GdipFillRectangle(graphics, bg, c_float(r), 0.0,
                                             c_float(max(0.0, w - 2 * r)), c_float(h))
                        gp.GdipFillEllipse(graphics, bg, 0.0, 0.0, c_float(h), c_float(h))
                        gp.GdipFillEllipse(graphics, bg, c_float(max(0.0, w - h)), 0.0,
                                           c_float(h), c_float(h))
                    else:
                        r = w / 2.0
                        gp.GdipFillRectangle(graphics, bg, 0.0, c_float(r), c_float(w),
                                             c_float(max(0.0, h - 2 * r)))
                        gp.GdipFillEllipse(graphics, bg, 0.0, 0.0, c_float(w), c_float(w))
                        gp.GdipFillEllipse(graphics, bg, 0.0, c_float(max(0.0, h - w)),
                                           c_float(w), c_float(w))
                s = self._scale
                w_, h_, slot, _peek = self._metrics()
                pad = max(5, int(round(10 * s)))
                r_outer = 15.0 * s
                r_inner = 10.5 * s
                font_px = 14.0 * s
                family = c_void_p()
                font = c_void_p()
                fmt = c_void_p()
                try:
                    if gp.GdipCreateFontFamilyFromName("Microsoft YaHei", None, ctypes.byref(family)) == 0:
                        if gp.GdipCreateFont(family, c_float(font_px), 1, 2, ctypes.byref(font)) == 0:
                            if gp.GdipCreateStringFormat(0, 0, ctypes.byref(fmt)) == 0:
                                gp.GdipSetStringFormatAlign(fmt, 1)      # Center
                                gp.GdipSetStringFormatLineAlign(fmt, 1)  # Center
                    fill = brush(_FILL)
                    txt = brush(_TEXT)
                    n = min(MAX_SLOTS, len(self._items))
                    more = len(self._items) > MAX_SLOTS
                    for i in range(n):
                        if horiz:
                            cx = pad + i * slot + slot / 2.0
                            cy = h / 2.0
                        else:
                            cx = w / 2.0
                            cy = pad + i * slot + slot / 2.0
                        if more and i == MAX_SLOTS - 1:
                            semantic = COLOR_GRAY
                            label = "+%d" % (len(self._items) - (MAX_SLOTS - 1))
                        else:
                            it = self._items[i]
                            semantic = _normalize_color(it.get("color"))
                            label = str(it.get("label") or "").strip()[:1]
                        if fill:
                            gp.GdipFillEllipse(graphics, fill, c_float(cx - r_inner), c_float(cy - r_inner),
                                               c_float(2 * r_inner), c_float(2 * r_inner))
                        rp = pen(_PALETTE.get(semantic, _PALETTE[COLOR_GRAY]), c_float(max(2.0, 3.4 * s)))
                        if rp:
                            gp.GdipDrawEllipse(graphics, rp, c_float(cx - r_outer), c_float(cy - r_outer),
                                               c_float(2 * r_outer), c_float(2 * r_outer))
                        if label and font and fmt and txt:
                            rf = RECTF(c_float(cx - r_outer), c_float(cy - r_outer),
                                       c_float(2 * r_outer), c_float(2 * r_outer))
                            gp.GdipDrawString(graphics, label, -1, font, ctypes.byref(rf), fmt, txt)
                finally:
                    if fmt:
                        gp.GdipDeleteStringFormat(fmt)
                    if font:
                        gp.GdipDeleteFont(font)
                    if family:
                        gp.GdipDeleteFontFamily(family)

            if gp.GdipCreateHBITMAPFromBitmap(bitmap, ctypes.byref(hbm), 0) != 0 or not hbm:
                return
            mem_dc = g.CreateCompatibleDC(None)
            screen_dc = u.GetDC(None)
            if not mem_dc or not screen_dc:
                return
            old_bmp = g.SelectObject(mem_dc, hbm)
            pt_dst = POINT(x, y)
            sz = SIZE(w, h)
            pt_src = POINT(0, 0)
            alpha = max(1, min(255, int(round(255 * self._opacity / 100.0))))
            blend = BLENDFUNCTION(0, 0, alpha, 1)   # AC_SRC_OVER, AC_SRC_ALPHA
            ok = u.UpdateLayeredWindow(self.hwnd, screen_dc, ctypes.byref(pt_dst), ctypes.byref(sz),
                                       mem_dc, ctypes.byref(pt_src), 0, ctypes.byref(blend), 2)
            if ok:
                if not self.visible:
                    u.ShowWindow(self.hwnd, 4)      # SW_SHOWNOACTIVATE
                    self.visible = True
                u.SetWindowPos(self.hwnd, -1, 0, 0, 0, 0,
                               _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE)  # 保持置顶
                self._w, self._h = w, h
                self._cur_x, self._cur_y = x, y
                self._cur_hidden = hidden
        finally:
            if mem_dc and old_bmp:
                try:
                    g.SelectObject(mem_dc, old_bmp)
                except Exception:
                    pass
            if hbm:
                try:
                    g.DeleteObject(hbm)
                except Exception:
                    pass
            if mem_dc:
                try:
                    g.DeleteDC(mem_dc)
                except Exception:
                    pass
            if screen_dc:
                try:
                    u.ReleaseDC(None, screen_dc)
                except Exception:
                    pass
            for hobj, kind in reversed(created):
                try:
                    if kind == "brush":
                        gp.GdipDeleteBrush(hobj)
                    else:
                        gp.GdipDeletePen(hobj)
                except Exception:
                    pass
            if graphics:
                gp.GdipDeleteGraphics(graphics)
            if bitmap:
                gp.GdipDisposeImage(bitmap)


class MiniOverlayController:
    """对外只暴露 start()/stop()；非 Windows 安全空操作。"""

    def __init__(self, node: Any) -> None:
        self._window = _OverlayWindow(make_provider(node), make_saver(node)) if IS_WIN else None

    def start(self) -> "MiniOverlayController":
        if self._window is not None:
            self._window.start()
        return self

    def stop(self) -> None:
        if self._window is not None:
            self._window.stop()


def start(node: Any) -> MiniOverlayController:
    return MiniOverlayController(node).start()
