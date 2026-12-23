"""实时音频线程调度辅助：Windows MMCSS「Audio」任务 + 1ms 定时器精度。

★ 2.54.20：用户反馈「电脑高负载（玩戴森球等）时域传输声音变电音」。
  排查发现：只有域渲染线程登记了 MMCSS；采集线程、本机循环/域发声总线线程、
  UDP 发送线程、UDP 接收线程都按普通优先级跑。CPU 被游戏吃满时，这些每 10ms
  就要跑一次的线程会被饿几十到几百毫秒 —— 采集块/发送包要么迟到后成串补发、
  要么断档，接收端抖动缓冲只能靠 PLC/保持采样/重采样硬接，听感就是"电音"。
  MMCSS 是 Windows 给实时音频线程的正规调度通道（按时限保障 CPU 配额，不硬绑
  某个核心，也不改变其它进程的亲和性）；登记失败时退回 THREAD_PRIORITY_HIGHEST。
"""

from __future__ import annotations

import sys
import threading

_lock = threading.Lock()
_timer_raised = False


def ensure_timer_resolution(ms: int = 1) -> None:
    """把本进程的 Windows 定时器精度提到 1ms（只做一次，失败忽略）。

    默认 15.6ms 的滴答会让 `time.sleep(0.01)` 之类的配速抖动到 15ms 以上；
    10ms 音频块的发送/接收配速对这点误差很敏感。
    """
    global _timer_raised
    if sys.platform != "win32" or _timer_raised:
        return
    with _lock:
        if _timer_raised:
            return
        try:
            import ctypes
            ctypes.windll.winmm.timeBeginPeriod(max(1, int(ms)))
        except Exception:
            pass
        _timer_raised = True


def boost_current_thread(task: str = "Audio") -> str:
    """提升当前线程的调度优先级，返回实际生效方式：'mmcss' / 'highest' / 'none'。"""
    if sys.platform != "win32":
        return "none"
    ensure_timer_resolution()
    try:
        import ctypes
        from ctypes import wintypes

        avrt = ctypes.WinDLL("avrt.dll")
        avrt.AvSetMmThreadCharacteristicsW.argtypes = [
            wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
        avrt.AvSetMmThreadCharacteristicsW.restype = wintypes.HANDLE
        index = wintypes.DWORD()
        if avrt.AvSetMmThreadCharacteristicsW(task, ctypes.byref(index)):
            return "mmcss"
    except Exception:
        pass
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32.dll")
        k32.GetCurrentThread.restype = wintypes.HANDLE
        k32.SetThreadPriority.argtypes = [wintypes.HANDLE, ctypes.c_int]
        k32.SetThreadPriority.restype = wintypes.BOOL
        if k32.SetThreadPriority(k32.GetCurrentThread(), 2):  # THREAD_PRIORITY_HIGHEST
            return "highest"
    except Exception:
        pass
    return "none"
