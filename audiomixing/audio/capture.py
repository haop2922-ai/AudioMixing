"""Capture fan-out.

One physical capture device has a single read cursor. When two routes need the
same source (for example "my laptop's sound to my headset *and* to my partner's
headset") both sessions must see the *same* samples, not alternate blocks.

``CaptureHub`` solves that: it owns one reader thread per capture device and gives
every consumer an independent cursor over a small rolling buffer, so consumers
never block each other and the device is opened exactly once.
"""

from __future__ import annotations

import threading
import time
from array import array
from collections import deque
from typing import Any, Callable

# A capture that has read nothing for this long, while a consumer waits, is stuck:
# its reader thread is parked inside a source whose read() never returns.
WEDGED_AFTER_S = 6.0
# ★ 2.46.19：回环采集在"系统没在放声音"时本来就不出块，6 秒判死会把它
#   每 6 秒重建一次（诊断包里 pad 就是这样循环）。给它两分钟；
#   期间一旦有声音，read() 立刻出块，wedged 马上变 False。
LOOPBACK_WEDGED_AFTER_S = 120.0

# ★ 2026-11-06（第 3 条）：低于这个电平就当这一块是静音（16 位满量程约 -40dB）。
SILENCE_PEAK = 0.01
SILENT_AFTER_S = 20.0

from .format import CHANNELS, SAMPLE_RATE, as_float_array
from .rtprio import boost_current_thread

TAP_BUFFER_BLOCKS = 64


class _Capture:
    def __init__(self, spec: dict[str, Any], source: Any, factory: Callable[[dict], Any]) -> None:
        self.spec = spec
        self.source = source
        self.factory = factory
        self.blocks: deque[Any] = deque(maxlen=TAP_BUFFER_BLOCKS)
        self.lock = threading.Condition()
        self.next_index = 0
        self.consumers = 0
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.error = ""
        self.blocks_read = 0
        self.frames_read = 0
        self.peak = 0.0                 # 最近的衰减峰值（判断"在出数据但全是静音"）
        self.last_loud_at = 0.0         # 最后一次 peak ≥ SILENCE_PEAK 的时间
        self.name = getattr(source, "name", str(spec.get("device", "")))
        self.closed = False

    def endpoint_name(self) -> str:
        """The real capture endpoint's name, once the device has been opened.

        `_Capture.name` is only a label: it is computed before `start()`, so for the
        Windows default endpoint it is literally "@default". Anything that needs to
        know *which* device is being captured - the echo guard, for one - has to ask
        here, because the answer only exists after the source is running.
        """
        return str(getattr(self.source, "name", "") or self.name)

    def start_reader(self) -> None:
        # ★ 2.54.24：多个消费者可能同时 start（路由重建 + 本机循环 + 发送线程），
        #   原实现先查 thread is None 再赋值没有锁，两个线程会同时起两个采集线程抢同一设备。
        with self.lock:
            if self.thread is not None:
                return
            self.created_at = time.monotonic()
            th = threading.Thread(target=self._reader,
                                  name="audiomixing-capture-%s" % self.name[:16], daemon=True)
            self.thread = th
        th.start()

    def wedged(self, now: float | None = None) -> bool:
        """Has this capture produced nothing at all while somebody waits for it?

        A source whose read() never returns leaves the reader thread parked forever:
        no error, not closed, just silence - which the panel could only report as "the
        pass-through is ready" while not a single block moved. That is impossible to
        diagnose from the outside, so it is detected and rebuilt instead.
        """
        if self.consumers <= 0 or self.blocks_read > 0 or self.closed:
            return False
        limit = LOOPBACK_WEDGED_AFTER_S if self.spec.get("loopback") else WEDGED_AFTER_S
        return ((now if now is not None else time.monotonic()) - self.created_at) > limit

    def _reader(self) -> None:
        # ★ 2.54.20：采集线程也要 MMCSS —— 高负载下晚读几十毫秒就是域声音"电音"的源头。
        boost_current_thread("Audio")
        try:
            self.source.start()
        except Exception as exc:
            self.error = "start failed: %s" % exc
            # ★ 2.54.24：启动失败也要标记 closed 并唤醒等待中的 TapReader，否则读端
            #   只能每 0.2s 空等到 wedged 超时；并尝试 stop 释放半开设备。
            with self.lock:
                self.closed = True
                self.lock.notify_all()
            try:
                self.source.stop()
            except Exception:
                pass
            return
        while not self.stop_event.is_set():
            try:
                block = self.source.read()
            except Exception as exc:
                self.error = "%s: %s" % (type(exc).__name__, exc)
                break
            if not block:
                if getattr(self.source, "eof", False):
                    break
                time.sleep(0.002)
                continue
            with self.lock:
                self.blocks.append((self.next_index, block))
                self.next_index += 1
                self.blocks_read += 1
                self.frames_read += len(block) // CHANNELS
                # ★ 2026-11-06（第 3 条）：只数"块数"会把蓝牙端点持续送 0 当成健康。
                #   这里同时记电平，面板才能区分"有数据"和"有数据但一直是静音"。
                try:
                    pk = max(abs(float(v)) for v in block) if block else 0.0
                except Exception:
                    pk = 0.0
                self.peak = max(pk, self.peak * 0.92)
                now = time.monotonic()
                if pk >= SILENCE_PEAK:
                    self.last_loud_at = now
                # 记下"最后一次真的收到音频"的时间。这是判断一块音源是不是空的最直接
                # 依据，而且与设备类型无关（蓝牙/有线/USB/虚拟声卡一视同仁）。
                self.last_block_at = now
                self.lock.notify_all()
        with self.lock:
            self.closed = True
            self.lock.notify_all()
        try:
            self.source.stop()
        except Exception:
            pass

    def close_reader(self) -> None:
        self.stop_event.set()
        with self.lock:
            self.lock.notify_all()
        if self.thread is not None:
            self.thread.join(timeout=1.5)
            self.thread = None

    def stats(self) -> dict[str, Any]:
        """这块采集源的实时状态。字段刻意保持"事实"：收到过多少、最后什么时候收到。

        面板和诊断报告据此显示"这块音源是空的还是有数据"，不做任何设备类型的假设。
        """
        last = float(getattr(self, "last_block_at", 0.0) or 0.0)
        loud = float(getattr(self, "last_loud_at", 0.0) or 0.0)
        now = time.monotonic()
        silent_for = (now - loud) if loud > 0 else (now - float(getattr(self, "created_at", now) or now))
        info: dict[str, Any] = {}
        try:
            diag_fn = getattr(self.source, "diagnostic_info", None)
            if callable(diag_fn):
                info = diag_fn()
        except Exception:
            info = {}
        return {
            "name": self.endpoint_name(),
            "spec": dict(self.spec),
            # ★ 2026-12-30：采集端点格式/声道转换前后峰值，用于区分 Windows 前级衰减与转换丢声道。
            "source_info": info,
            "consumers": self.consumers,
            "blocks_read": self.blocks_read,
            "frames_read": self.frames_read,
            "error": self.error,
            "closed": self.closed,
            # 一直没有数据时是 None，界面据此显示"没有音频数据"
            "last_data_age_s": round(max(0.0, now - last), 1) if last > 0 else None,
            "alive_for_s": round(max(0.0, now - float(getattr(self, "created_at", now) or now)), 1),
            # ★ 2026-11-06（第 3 条）：这块设备"到底有没有声音"。
            #   只数块数会把蓝牙端点持续送 0 当成健康（现场就是这样：包在走、全是静音，
            #   面板显示"正常"，用户听到的却是没声）。peak 是衰减峰值，silent 是结论。
            "peak": round(float(getattr(self, "peak", 0.0) or 0.0), 4),
            "silent_for_s": round(max(0.0, silent_for), 1),
            "silent": bool(self.blocks_read > 0 and silent_for > SILENT_AFTER_S),
        }


class TapReader:
    """One consumer's cursor over a shared capture."""

    def __init__(self, capture: _Capture, name: str = "") -> None:
        self.capture = capture
        self.name = name or capture.name
        self.sample_rate = getattr(capture.source, "sample_rate", SAMPLE_RATE)
        self.channels = getattr(capture.source, "channels", CHANNELS)
        self._next = 0
        self.started = False
        self.dropped_blocks = 0

    @property
    def eof(self) -> bool:
        return self.capture.closed and not self.capture.blocks

    @property
    def endpoint_name(self) -> str:
        """Who this tap really reads from (see _Capture.endpoint_name)."""
        return self.capture.endpoint_name()

    def start(self) -> None:
        if self.started:
            return
        with self.capture.lock:
            self.capture.consumers += 1
            # Start from the newest block so a late consumer does not replay history.
            self._next = self.capture.next_index
        self.started = True
        if self.capture.thread is None:
            self.capture.start_reader()

    def read(self):
        cap = self.capture
        with cap.lock:
            while True:
                if cap.blocks:
                    if cap.blocks[-1][0] < self._next:
                        # We are ahead of the writer: nothing new yet.
                        pass
                    else:
                        for index, block in cap.blocks:
                            if index >= self._next:
                                self._next = index + 1
                                return block
                        # The buffer rolled past us while we were descheduled.
                        newest_index = cap.blocks[-1][0]
                        self.dropped_blocks += max(0, newest_index + 1 - self._next)
                        self._next = newest_index + 1
                if cap.closed:
                    return None
                cap.lock.wait(timeout=0.2)

    def drain_nowait(self) -> array:
        """Every block that arrived since the last call, concatenated (empty if none).

        The mixer uses this so one silent device can never block the others.
        """
        cap = self.capture
        out = array("f")
        with cap.lock:
            for index, block in cap.blocks:
                if index >= self._next:
                    self._next = index + 1
                    out.extend(as_float_array(block))
        return out

    def stop(self) -> None:
        if not self.started:
            return
        self.started = False
        with self.capture.lock:
            self.capture.consumers -= 1

    def describe(self) -> dict[str, Any]:
        d = {}
        try:
            d = self.capture.source.describe()
        except Exception:
            pass
        d.update({"consumers": self.capture.consumers, "dropped_blocks": self.dropped_blocks})
        return d


class MixReader:
    """Mixes several capture devices into one 48 kHz stereo stream.

    The LAN channel needs this: several phones (each on its own Bluetooth adapter), or
    a phone plus this machine's own sound, have to become *one* stream before they are
    sent, so a listener still receives a single mixed block every 10 ms instead of one
    stream per source. Mixing here rather than on the receiver also means the wire
    format does not change at all.

    Each input keeps its own queue and is padded with silence when it has nothing, so
    a device that has gone quiet cannot stall the others.
    """

    def __init__(self, readers: list[Any], name: str = "") -> None:
        self.readers = list(readers)
        self.name = name or "混音"
        self.sample_rate = SAMPLE_RATE
        self.channels = CHANNELS
        self.frames_per_block = 480
        self._pending = [array("f") for _ in self.readers]
        self._lock = threading.Lock()
        self._deadline = time.monotonic()
        self.started = False
        self.blocks_read = 0

    @property
    def endpoint_name(self) -> str:
        """Who this mixes, so the echo guard can see every input at once."""
        return " + ".join(r.endpoint_name for r in self.readers)

    def start(self) -> None:
        if self.started:
            return
        for reader in self.readers:
            reader.start()
        self.started = True
        self._deadline = time.monotonic()

    def read(self) -> array:
        """Exactly one 10 ms block, mixed, then paced like a real device."""
        need = self.frames_per_block * CHANNELS
        mix = [0.0] * need
        with self._lock:
            for i, reader in enumerate(self.readers):
                fresh = reader.drain_nowait()
                if fresh:
                    self._pending[i].extend(fresh)
                queue = self._pending[i]
                # A device that runs fast must not keep adding latency.
                if len(queue) > need * 8:
                    del queue[: len(queue) - need * 8]
                take = min(need, len(queue))
                for k in range(take):
                    mix[k] += queue[k]
                if take:
                    del queue[:take]
            for k in range(need):
                v = mix[k]
                mix[k] = -1.0 if v < -1.0 else (1.0 if v > 1.0 else v)
            self.blocks_read += 1
        self._deadline += self.frames_per_block / float(SAMPLE_RATE)
        sleep_for = self._deadline - time.monotonic()
        if sleep_for > 0:
            time.sleep(sleep_for)
        elif sleep_for < -0.2:
            self._deadline = time.monotonic()
        return array("f", mix)

    def stop(self) -> None:
        for reader in self.readers:
            try:
                reader.stop()
            except Exception:
                pass
        self.started = False

    def describe(self) -> dict[str, Any]:
        return {
            "backend": "mix",
            "device": self.name,
            "name": self.name,
            "kind": "mix",
            "sources": [r.endpoint_name for r in self.readers],
            "blocks_read": self.blocks_read,
        }


class CaptureHub:
    """Opens each capture device once and hands out fan-out readers."""

    def __init__(self) -> None:
        self._captures: dict[tuple[str, str], _Capture] = {}
        self._lock = threading.RLock()
        self._reader_factory: Callable[[dict], Any] | None = None

    def configure(self, factory: Callable[[dict], Any]) -> None:
        self._reader_factory = factory

    def _open(self, spec: dict[str, Any]) -> Any:
        if self._reader_factory is not None:
            return self._reader_factory(spec)
        from . import base as audio_base

        return audio_base.open_source(spec)

    def reader(self, spec: dict[str, Any], name: str = "") -> TapReader:
        # ★ 2026-11-16 按 App 采音：同一个后端/设备上，不同 App 是不同的采集源，
        #   键里必须带 pid，否则"耳机 A 采 BILIBILI、耳机 B 采桌面"会共用一路。
        key = (str(spec.get("backend")), str(spec.get("device")),
               int(spec.get("pid") or 0))
        with self._lock:
            cap = self._captures.get(key)
            if cap is None or cap.closed:
                source = self._open(spec)
                cap = _Capture(dict(spec), source, self._open)
                self._captures[key] = cap
            reader = TapReader(cap, name)
        reader.start()
        return reader

    def health(self) -> list[str]:
        """Drop captures whose reader thread never produced a block.

        Rebuilding is safe: the next reader() re-opens the device, and a source that
        was merely slow has time to prove itself first (WEDGED_AFTER_S).
        """
        now = time.monotonic()
        dropped: list[str] = []
        with self._lock:
            for key, cap in list(self._captures.items()):
                if cap.wedged(now):
                    self._captures.pop(key, None)
                    cap.close_reader()
                    dropped.append(key[1])
        return dropped

    def mixer(self, specs: list[dict[str, Any]], name: str = "") -> MixReader:
        """One reader per device, mixed into a single stream (see MixReader)."""
        # ★ 2.54.26：第 N 个设备打不开时，前面已经打开的读取器原来留在 hub 里
        #   （consumers>0，reap 也清不掉，采集线程与设备句柄泄漏）。失败时先回收已建读取器。
        readers: list[Any] = []
        try:
            for spec in specs:
                readers.append(self.reader(spec, name=str(spec.get("device") or "")))
        except Exception:
            for reader in readers:
                try:
                    reader.stop()
                except Exception:
                    pass
            raise
        return MixReader(readers, name=name)

    def reap(self) -> None:
        with self._lock:
            for key, cap in list(self._captures.items()):
                if cap.consumers <= 0:
                    cap.close_reader()
                    del self._captures[key]

    def stats(self) -> list[dict[str, Any]]:
        with self._lock:
            return [cap.stats() for cap in self._captures.values()]

    def stop_all(self) -> None:
        with self._lock:
            captures = list(self._captures.values())
            self._captures.clear()
        for cap in captures:
            cap.close_reader()
