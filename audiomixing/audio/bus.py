"""进程内虚拟音频总线：把一路 48k 立体声 PCM 扇出给多个独立读取者。

★ 2.76（用户要求：域在「声音总控」里既是采音设备又是出声设备）：
  · 域接收总线：Engine 渲染混音线程把域内收到的声音 publish 进来；
    MultiOut 的「域（收域内声音）」音源行用 VirtualReader 读取，送到本机任意输出设备。
  · 域发送总线：MultiOut 的虚拟输出 `@zone` 把选中的本机采音设备混好后 publish 进来；
    Engine 的域发送端用 VirtualReader 读取，编码发给同一私域/公域的设备。

读取者独立队列、丢旧保新（最多 max_blocks 块），并且按 10ms 块自行配速：
没有新数据时返回等长静音而不是马上返回，避免调用线程空转或把设备喂得过快。
"""

from __future__ import annotations

import threading
import time
from array import array
from collections import deque
from typing import Any

from .format import CHANNELS, SAMPLE_RATE

BLOCK_FRAMES = 480            # 10ms @48k
BLOCK_SECONDS = BLOCK_FRAMES / float(SAMPLE_RATE)


class VirtualReader:
    """某个 VirtualBus 上的独立读取者（start/read/stop 与真实采集读取器一致）。"""

    def __init__(self, bus: "VirtualBus", sid: int, name: str = "") -> None:
        self._bus = bus
        self._sid = sid
        self.name = name or bus.name or "虚拟音源"
        self.sample_rate = SAMPLE_RATE
        self.channels = CHANNELS
        self.started = False
        self._stop = threading.Event()
        self._deadline = 0.0

    @property
    def endpoint_name(self) -> str:
        return self.name

    def start(self) -> None:
        if self.started:
            return
        self.started = True
        self._stop.clear()
        self._deadline = time.monotonic()

    def read(self):
        if not self.started or self._stop.is_set():
            return None
        # 按真实时间每 10ms 交一块；队列里没有新数据就交静音，保证下游节奏稳定。
        self._deadline += BLOCK_SECONDS
        delay = self._deadline - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        elif delay < -0.25:
            self._deadline = time.monotonic()
        block = self._bus._take(self._sid)
        if block is not None:
            return block
        return array("f", [0.0]) * (BLOCK_FRAMES * CHANNELS)

    def stop(self) -> None:
        self._stop.set()
        self.started = False
        self._bus.unsubscribe(self._sid)

    def drain_nowait(self):
        """MixReader 约定：把自上次以来到达的块拼起来返回（没有就空数组，绝不阻塞）。"""
        out = array("f")
        while True:
            block = self._bus._take(self._sid)
            if block is None:
                break
            out.extend(block)
        return out

    def describe(self) -> dict[str, Any]:
        return {"backend": "virtual", "device": self.name, "name": self.name,
                "kind": "source", "loopback": False}


class VirtualBus:
    """一路 PCM 的发布端 + 任意数量独立读取者。publish 永不阻塞。"""

    def __init__(self, name: str = "", max_blocks: int = 16) -> None:
        self.name = name
        self.max_blocks = max(1, int(max_blocks))
        self._lock = threading.Lock()
        self._subs: dict[int, deque] = {}
        self._next_id = 0
        self.published_blocks = 0
        self.dropped_blocks = 0

    def subscribe(self, name: str = "") -> VirtualReader:
        with self._lock:
            self._next_id += 1
            sid = self._next_id
            self._subs[sid] = deque(maxlen=self.max_blocks)
        return VirtualReader(self, sid, name=name)

    def unsubscribe(self, sid: int) -> None:
        with self._lock:
            self._subs.pop(sid, None)

    def _take(self, sid: int):
        with self._lock:
            queue = self._subs.get(sid)
            if not queue:
                return None
            return queue.popleft()

    def publish(self, samples) -> None:
        if samples is None:
            return
        # 引擎混音出来的是 numpy (frames, channels) 数组，先展平成 float 列表再进 array。
        if hasattr(samples, "ravel"):
            try:
                samples = samples.ravel()
            except Exception:
                pass
        try:
            base = array("f", samples)
        except (TypeError, ValueError):
            return
        if not base:
            return
        with self._lock:
            subs = list(self._subs.values())
            self.published_blocks += 1
        if not subs:
            return
        for queue in subs:
            if len(queue) >= self.max_blocks:
                self.dropped_blocks += 1
            # 每个读者拿到自己的副本：读取者（增益/编码）可能改写数组。
            queue.append(array("f", base))

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "name": self.name,
                "readers": len(self._subs),
                "queued_blocks": sum(len(q) for q in self._subs.values()),
                "published_blocks": self.published_blocks,
                "dropped_blocks": self.dropped_blocks,
            }
