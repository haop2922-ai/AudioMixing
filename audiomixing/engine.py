'''The node engine: turns a route table into real streams, threads and audio.

A running node owns:

* a **Receiver** on the audio port (one UDP socket, one jitter buffer per stream),
* zero or more **sender sessions** (one per local source -> remote sink pair),
* zero or more **sink engines**, one per local output device that is targeted by
  some route; each has its own render thread that mixes, applies gain and writes
  to the device at the device's own pace.

Route table semantics
---------------------
A route rule is ``{"id", "from": [node|"*"], "to": [node|"*"], "gain", "mute",
"codec", "source_device", "sink_device"}``.

* **Origin rule** - this node starts a sender when it matches ``from`` and some
  remote node matches ``to`` (that node's sink device must match ``sink_device``).
  ``from`` matching "self" means either the ``self`` keyword, this node's id, or
  this node's short id / name.
* **Termination rule** - this node plays audio when it matches ``to`` and some
  other node matches ``from``. One sink engine is created per matching route,
  which is what lets two people share a headset, or one person listen to two
  computers, without either side re-encoding anything.
* When ``from``/``to`` is ``"*"`` the rule applies to everyone (used for the
  "party" mode); a sender picks the most recently active node as the origin so
  that exactly one device captures each source.
'''

from __future__ import annotations
import json
import math
import urllib.request
import sys
import threading
import socket
import time
import uuid
from dataclasses import dataclass, field
from typing import (Any, Callable, Iterable)
from . import proto
from . import __version__, __phone_version__
from . import quality
from . import usb_auto
from . import automation
from .audio import base as audio_base
from .audio.format import (CHANNELS, SAMPLE_RATE, apply_gain, as_float_array, peak as sample_peak)
from .audio import format as audio_format
from .config import Config
from .net.discovery import (BeaconService, DiscoveryRegistry, PeerEndpoints, _safe_peer_id, normalize_peer_theme, sanitize_flow_colors, short_id)
from .net.rtpaudio import (JitterBuffer, Receiver, Sender, SenderSession)
from .route_service import RouteService  # noqa: E402
from .zone_relay import ZoneRelay  # noqa: E402
from .zone_controller import ZoneController  # noqa: E402
from .route_model import (  # noqa: E402,F401  （兼容旧入口）
    SELF_KEYWORDS,
    codec_for_target,
    frames_for_target,
    is_self_token,
    normalize_route,
)
from .audio.capture import CaptureHub, SILENT_AFTER_S
from .audio.rtprio import boost_current_thread as _rt_boost_current_thread
from .audio.multiout import MultiOut, normalize_sources
from .audio.bus import VirtualBus
from .audio.local import LocalLoop
from .audio.tap import AudioTap
PRUNE_AFTER_S = 60.0
NO_DATA_WARN_S = 10.0
CAPTURE_FALLBACK_COOLDOWN_S = 180.0
CAPTURE_PROBE_S = 2.0
PEER_SILENCE_GRACE_S = 12.0
AUTO_LISTEN_HANG_S = 4.0
STATS_STOP_GRACE_S = 30.0
GAIN_ECHO_WINDOW_S = 10.0
AUTO_LISTEN_LABEL = '对方请求收听（自动）'
PEER_PRUNE_TTL_S = 90.0
# ★ 2026-12-19：已「打开」的蓝牙卡片在手机蓝牙重新连回电脑时自动重启接收端（解决旧连接对象假死）。
BT_RECONNECT_POLL_INTERVAL_S = 1.0      # 维护循环里每 1 秒查一次物理连接状态（毫秒级 API）
BT_RECONNECT_MIN_AWAY_S = 1.5           # 至少断开这么久才算一次真重连（避免射频抖动误触发）
BT_RECONNECT_COOLDOWN_S = 10.0          # 两次自动重启的最小间隔
BT_RECONNECT_RETRY_DELAY_S = 15.0       # 自动重启失败后的重试间隔
BT_RECONNECT_MAX_ATTEMPTS = 3           # 同一次重连最多尝试次数（不无限刷）
# ★ 2.54：本程序自己「打开 / 重启 / 启动自动挂常开」拉起的蓝牙连接，
#   在保护窗口内绝不能被误判为「手机重新连回电脑」再自动重启一次
#   （2.53 现场日志：启动挂上常开后 2 秒就被自动重启，立刻断开重连 → 声音一顿一顿）。
BT_RESTART_GUARD_S = 30.0
ENV_WIFI_POLL_INTERVAL_S = 3.0          # ★ 2.53：环境自动化 WiFi 状态轮询间隔（秒）
# ★ 2.46.13：自动音质 —— 升/降档都要连续命中，避免来回抖。
# ★ 2.52.18 用户：「音质这方面好像切换没有那么及时」——
#   原来每 5 秒看一次、升档要 3 次（15 秒）、每次切完还要冷却 30 秒，
#   一次波动最坏要等 10~45 秒才真正换档。现在每 2 秒看一次、升/降都连续 2 次
#   命中（约 4 秒）就切，冷却缩到 10 秒 —— 判定阈值本身有很宽的回差
#   （CPU 85%↔55%、丢包 2%↔0.2%），缩短时间不会造成频繁跳档。
AUTO_QUALITY_EVAL_S = 2.0
AUTO_QUALITY_SWITCH_COOLDOWN_S = 10.0


class _CpuLoadSampler:
    """系统 CPU 占用（0..1）；Windows 用 GetSystemTimes，其它平台退回 loadavg。

    只给自动音质用。第一次采样没有基准，返回 None（按"未知"处理，不升降档）。
    """

    def __init__(self) -> None:
        self._prev: tuple[int, int, int] | None = None
        self._lock = threading.Lock()

    def sample(self) -> float | None:
        with self._lock:
            if sys.platform == "win32":
                try:
                    import ctypes
                    from ctypes import wintypes

                    class FILETIME(ctypes.Structure):
                        _fields_ = [("dwLowDateTime", wintypes.DWORD),
                                    ("dwHighDateTime", wintypes.DWORD)]

                    idle, kernel, user = FILETIME(), FILETIME(), FILETIME()
                    if not ctypes.windll.kernel32.GetSystemTimes(
                            ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
                        return None

                    def q(v: FILETIME) -> int:
                        return (int(v.dwHighDateTime) << 32) | int(v.dwLowDateTime)

                    cur = (q(idle), q(kernel), q(user))
                except Exception:
                    return None
            else:
                try:
                    import os
                    load = float(os.getloadavg()[0])
                    cores = max(1, int(os.cpu_count() or 1))
                    return max(0.0, min(1.0, load / cores))
                except Exception:
                    return None
        prev, self._prev = self._prev, cur
        if prev is None:
            return None
        d_idle = max(0, cur[0] - prev[0])
        d_kernel = max(0, cur[1] - prev[1])
        d_user = max(0, cur[2] - prev[2])
        total = d_kernel + d_user
        if total <= 0:
            return None
        busy = max(0, d_kernel - d_idle) + d_user
        return max(0.0, min(1.0, float(busy) / float(total)))






def sender_session_dead(session: Any) -> bool:
    """这条发送会话是不是"根本没启动、也从没发出去过"。

    ★ 2026-11-30 真机（QQ音乐 → 手机广播）：音源在创建会话那一刻打不开
    （例如默认回环当时没有音频、被独占），``Sender.add`` 先把会话放进表里、
    ``session.start()`` 再抛异常 —— 会话就以 ``_thread=None / packets=0``
    留在 ``sender.sessions`` 里。之后 ``apply_routes`` 的 ``same_target``
    只看 host/port/codec，认为"已经建好了"直接跳过，于是广播永远 0 包；
    ``_sweep_dead_senders`` 又因为"广播开关还开着"刻意不清理它。
    结果：面板显示广播中、手机在等，但一个字节都不会发，只有重启才恢复。

    这里把"线程没起来（或已经退出）且一个包都没发过"的会话判死，让
    reconcile 立刻重建。**必须给新会话一个宽限期**：``Sender.add`` 是先放进
    表、再 ``start()``，这中间若另一个线程进来 reconcile，会把还没开始的
    会话当成死的反复重建（实测会把同一个采集设备的 consumers 涨到 3）。
    已经发过数据的会话不在此列（文件音源读完之类不应每轮重开），
    非真实 SenderSession（测试替身）也一律不判死。
    """
    if not isinstance(session, SenderSession):
        return False
    thread = getattr(session, '_thread', None)
    if thread is not None and thread.is_alive():
        return False
    try:
        packets = int(getattr(session, 'packets_sent', 0) or 0)
    except (TypeError, ValueError):
        packets = 0
    if packets > 0:
        return False
    try:
        started_at = float(getattr(session, 'started_at', 0.0) or 0.0)
    except (TypeError, ValueError):
        started_at = 0.0
    if started_at and time.time() - started_at < 5.0:
        return False
    return True
ROUTE_STALE_AFTER_S = 60.0
PEER_VOLUME_TTL_S = 30.0
PEER_VOLUME_DETECT_MIN_S = 10.0
PEER_VOLUME_DETECT_DELTA = 0.15
PEER_VOLUME_DETECT_CONFIRM = 2
PEER_VOLUME_AUDIBLE_MIN = 0.02
PEER_TARGETED_TTL_S = 10.0
CHANNEL_ROUTE_ID = 'channel'
# ★ 2.52.47：私域「设备媒体声」采集哨兵 —— Windows 10 2004+ 用按进程回环的
#   「排除本进程树」模式，采到其它 App 的系统媒体声，但绝不把本机私域回放再采回去
#   （否则电脑会把手机的声音原样回灌给手机，形成数字回环/金属机器人音）。
ZONE_EXCLUDE_SELECTOR = '@zone-exclude-self'
MAX_BACKLOG_BLOCKS = 6


def bt_sink_phone_name(device_name: str) -> str:
    """从蓝牙采集设备名里取出手机名（"麦克风 (<某台手机> A2DP SNK)" → "<某台手机>"）。

    手机走蓝牙把声音送进来时，Windows 把它暴露成一块**采集**设备：名字形如
    `麦克风 (<手机名> A2DP SNK)`（`engine` 里"连上了但没声音"那个坑也是它）。
    只有这种名字才回手机名 —— 别的采集设备一律返回空串：
    ★ 2026-10-18 用户（图2）「「正在发送的手机自动播放」就是蓝牙的「智连」」——
      这里就是"这张蓝牙卡片开没开「智连」"的落点，认错名字等于把别的设备也自动收编。
    """
    text = str(device_name or "").strip()
    if not text:
        return ""
    low = text.lower()
    if "a2dp" not in low:
        return ""
    start, end = text.find("(") if "(" in text else text.find("（"), text.rfind(")")
    if start < 0:
        return ""
    inner = text[start + 1:end if end > start else len(text)].strip()
    for tail in ("A2DP SNK", "A2DP Sink", "A2DP"):
        idx = inner.upper().rfind(tail.upper())
        if idx >= 0:
            inner = inner[:idx].strip()
            break
    return inner.strip(" -·")

@dataclass
class SourceState:
    spec: 'dict[str, Any]'
    source: 'Any'
    device: 'str'
    started_ns: 'float' = 0.0

def _boost_current_thread() -> None:
    """把当前线程登记成 Windows MMCSS 的「Audio」任务；不行就提高线程优先级。

    ★ 2026-10-26：渲染线程每 10ms 必须喂一次声卡，晚于声卡缓冲时长就会断音。
      普通优先级线程在编译、杀软扫描、浏览器抢 CPU 时抢不过，听感就是"一卡一卡"
      （项目里 v1.39 已经因为编译吃满 CPU 出现过同样的"咔"）。MMCSS 是 Windows
      给实时音频线程的正规通道，和设备类型无关；线程退出时系统会自动归还。
      失败时退回 THREAD_PRIORITY_HIGHEST，仍然比默认强。
    ★ 2.54.20：实现抽到 audio/rtprio.py，采集/本机循环/域发送/接收线程共用同一套。
    """
    _rt_boost_current_thread("Audio")

@dataclass
class SinkEngine:
    route_id: 'str'
    device_selector: 'str'
    gain: 'float' = 1.0
    route_gain: 'float' = 1.0
    media_vol: 'float' = 1.0
    media_vol_source: 'str' = ''
    volume_factor: 'float' = 1.0
    volume_note: 'str' = ''
    mute: 'bool' = False
    frames_per_block: 'int' = 480
    sink: 'Any' = None
    thread: 'threading.Thread | None' = None
    stop_event: 'threading.Event' = field(default_factory=threading.Event)
    error: 'str' = ''
    frames_written: 'int' = 0
    underruns: 'int' = 0
    dropped_frames: 'int' = 0
    started_ns: 'float' = 0.0
    peak: 'float' = 0.0
    paused: 'bool' = False
    blocks: 'int' = 0
    late_blocks: 'int' = 0
    max_block_gap_ms: 'float' = 0.0
    device_buffer_ms: 'float' = 0.0
    last_progress_ns: 'float' = 0.0
    progress_frames: 'int' = -1
    reopen_requested: 'bool' = False
    recoveries: 'int' = 0
    last_reopen_reason: 'str' = ''
    def describe(self) -> dict[str, Any]:
        device = self.sink.describe() if self.sink is not None else {'device': self.device_selector}
        return {'route_id': self.route_id, 'device_selector': self.device_selector, 'gain': self.gain, 'route_gain': self.route_gain, 'media_vol': self.media_vol, 'media_vol_source': self.media_vol_source, 'volume_factor': self.volume_factor, 'volume_note': self.volume_note, 'mute': self.mute, 'frames_written': self.frames_written, 'underruns': self.underruns, 'dropped_frames': self.dropped_frames, 'running': bool(self.thread and self.thread.is_alive()), 'error': self.error, 'peak': round(self.peak, 4), 'blocks': self.blocks, 'late_blocks': self.late_blocks, 'max_block_gap_ms': round(self.max_block_gap_ms, 1), 'device_buffer_ms': round(self.device_buffer_ms, 1), 'recoveries': self.recoveries, 'last_reopen_reason': self.last_reopen_reason, 'device': device}


class _SinkFeed:
    '''一条路由借用别人的播放端时的占位对象。

    它不进设备、不开线程，只说明"这条路由的声音由哪个播放端负责"。
    保留这个对象是必要的：路由表、监控和测试都按 route_id 找播放端，
    对象不存在会被当成"这条路由没有输出"。
    '''

    def __init__(self, route_id: str, device_selector: str, feeds_into: Any) -> None:
        self.route_id = route_id
        self.device_selector = device_selector
        self.feeds_into = feeds_into
        self.gain = 1.0
        self.route_gain = 1.0
        self.media_vol = 1.0
        self.media_vol_source = ''
        self.volume_factor = 1.0
        self.volume_note = ''
        self.mute = False
        self.peak = 0.0
        self.error = ''
        self.thread = None
        self.sink = None
        self.frames_written = 0
        self.underruns = 0
        self.dropped_frames = 0
        self.stop_event = threading.Event()
        self.started_ns = time.monotonic()

    def describe(self) -> dict[str, Any]:
        '''和 SinkEngine.describe 同样的形状。

        状态接口对 self.sinks 里的每个对象都调用它。少这个方法时，
        /api/status 会直接 500 —— 现场就是"一打开只听监控页就报错"。
        '''

        holder = getattr(self.feeds_into, 'route_id', '')
        return {'route_id': self.route_id, 'device_selector': self.device_selector, 'gain': self.gain, 'route_gain': self.route_gain, 'media_vol': self.media_vol, 'media_vol_source': self.media_vol_source, 'volume_factor': self.volume_factor, 'volume_note': self.volume_note, 'mute': self.mute, 'frames_written': self.frames_written, 'underruns': self.underruns, 'dropped_frames': self.dropped_frames, 'running': bool(getattr(self.feeds_into, 'thread', None) and self.feeds_into.thread.is_alive()), 'error': self.error, 'peak': round(self.peak, 4), 'blocks': 0, 'late_blocks': 0, 'max_block_gap_ms': 0.0, 'recoveries': 0, 'last_reopen_reason': '', 'device_buffer_ms': 0.0, 'device': {'device': self.device_selector}, 'feeds_into': holder}


def _rtt_score(rtt_ms: float) -> int:
    """往返时延折算成分：≤2ms 满分，之后每毫秒扣 0.5 分（100ms → 50，200ms → 0）。

    LAN 上正常是 1~5ms，所以健康的链路看起来基本是满的 —— 这是**对的**，
    不要为了让条子"看起来有变化"把满分线压低。
    """
    return max(0, min(100, int(round(100.0 - min(100.0, max(0.0, rtt_ms) * 0.5)))))

def _heartbeat_score(age_s: float, jitter_ms: float | None) -> int:
    """只有信标心跳可用时的分（手机不回 PING/PONG，走的就是这一条）。

    心跳本该每 ~2 秒一次：刚听到（≤2.5 秒）算满，越久没听到扣得越多
    （5 秒 → 80 分，10 秒 → 40 分，15 秒 → 0 分）；间隔忽长忽短再扣一点。
    """
    penalty = max(0.0, age_s - 2.5) * 8.0
    if jitter_ms:
        penalty += min(30.0, float(jitter_ms) * 0.5)
    return max(0, min(100, int(round(100.0 - min(100.0, penalty)))))

def _loss_score(stats: dict[str, Any]) -> int | None:
    """正在收声音那一路的丢包/缓冲分；一个包都没统计到返回 None（**不是 0**）。"""
    received = int(stats.get("packets") or 0)
    lost = int(stats.get("lost") or 0)
    if received + lost <= 0:
        return None
    penalty = (lost / float(received + lost)) * 400.0
    buffered = float(stats.get("buffered_ms") or 0.0)
    target = float(stats.get("target_ms") or 0.0)
    if target and buffered > target * 1.5:
        penalty += min(30.0, (buffered - target) * 0.5)
    return max(0, min(100, int(round(100.0 - min(100.0, penalty)))))

class _OutputLevelMeter(threading.Thread):
    '''后台直读「当前输出设备」的峰值表（见 ``wasapi.WasapiMeter``）。

    为什么是"直读"而不是再开一路回环采集：真机反馈过"同一块设备多开一路采集会越听越卡"
    （特别是蓝牙耳机），而手机走蓝牙进来时声音是 **Windows 直接播放**的，本工具那一路
    根本没有数据 —— 面板上的"本机播放电平"于是永远是 0。``IAudioMeterInformation`` 是
    音频引擎自带的峰值表，读一次 float 就有数，不占设备、不打扰正在播放的声音。

    带一点衰减记忆：峰值表的窗口是 100ms，读到的值在 0 和峰值之间跳得厉害，直接显示会
    变成一堆看不清的数字。
    '''

    def __init__(self, spec: dict[str, Any], *, interval: float = 0.1) -> None:
        super().__init__(daemon=True, name="audiomixing-outmeter")
        self.spec = dict(spec)
        self.interval = float(interval)
        self.peak = 0.0
        self.device = str(self.spec.get("device") or "@default")
        self.error = ""
        self._stop = threading.Event()
        self._meter: Any = None

    def run(self) -> None:
        from .audio.backends.wasapi import WasapiMeter

        self._meter = WasapiMeter(self.spec)
        if self._meter.open():
            self.device = self._meter.device()
        else:
            self.error = self._meter.error
        misses = 0
        while not self._stop.is_set():
            value = self._meter.peak()
            if value is None:
                # 接口失效（设备换了一块/被独占/驱动重启）：隔三秒重开一次，
                # 而不是每 100ms 都去撞一次失败的 COM 调用。
                misses += 1
                if misses >= 30:
                    misses = 0
                    if self._meter.open():
                        self.device = self._meter.device()
                        self.error = ""
                    else:
                        self.error = self._meter.error
            else:
                misses = 0
                self.peak = max(float(value), self.peak * 0.82)
            self._stop.wait(self.interval)

    def stop(self) -> None:
        self._stop.set()
        if self._meter is not None:
            try:
                self._meter.close()
            except Exception:
                pass


def split_multi_devices(devices: list[dict[str, Any]], default_name: str) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """把「声音总控」清单拆成（真正要复制的设备, 直出的默认设备）。

    ★ Q2 改（2026-11-16 用户）：系统默认播放设备永远算在「在听」里，但它走系统
      原生直出 —— 我们绝不为它开输出、不做回环复制。以前是把它从列表里排除，
      结果用户还是会手动勾上，于是同一路声音播两遍（金属音）。现在显式分支。
    """
    wanted: list[dict[str, Any]] = []
    passthrough: dict[str, Any] | None = None
    for item in devices or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("device") or "").strip()
        if not name:
            continue
        if default_name and name == default_name:
            passthrough = {"device": name, "name": name, "gain": 1.0,
                           "delay_ms": 0.0, "running": True, "passthrough": True}
            continue
        # ★ 2.42.1：一个输出设备可以同时接多个音源；显式空列表 = 静音。
        sources = normalize_sources(item, legacy_desktop=True)
        first_app = next((s for s in sources if str(s.get("kind") or "") == "app"), {})
        wanted.append({"device": name,
                       "gain": float(item.get("gain", 1.0) or 1.0),
                       "delay_ms": float(item.get("delay_ms", 0.0) or 0.0),
                       # ★ 2.42.1：每路自己的音源集合（0 条 = 静音，不回落桌面）。
                       "sources": sources,
                       # 兼容旧 UI/旧测试：同时带上第一条 App 音源。
                       "app_pid": int(first_app.get("pid") or 0),
                       "app_name": str(first_app.get("name") or "")})
    return wanted, passthrough


class AudioMixingNode:
    '''One AudioMixing instance on one machine.'''

    # ★ 第 5 阶段：路由运行态统一由 RouteService 持有；这里只做属性转发，
    #   引擎老方法和测试继续按原字段名读写，绝不产生第二份状态。
    def __getattr__(self, name: str):
        # ★ 第 5 阶段：兼容测试里用 AudioMixingNode.__new__() 构造的半初始化节点，
        #   以及旧对象恢复路径 —— 按需创建唯一服务对象，不复制状态。
        if name == "_zone_controller":
            obj = ZoneController(self)
            object.__setattr__(self, name, obj)
            return obj
        if name == "_zone_relay":
            obj = ZoneRelay(self)
            object.__setattr__(self, name, obj)
            return obj
        if name == "_route_service":
            obj = RouteService(getattr(self, "config", None), self)
            object.__setattr__(self, name, obj)
            return obj
        raise AttributeError(name)

    @property
    def _zone_invites(self):
        return self._zone_controller.invites

    @_zone_invites.setter
    def _zone_invites(self, value) -> None:
        self._zone_controller.invites = value

    @property
    def _zone_out_invites(self):
        return self._zone_controller.out_invites

    @_zone_out_invites.setter
    def _zone_out_invites(self, value) -> None:
        self._zone_controller.out_invites = value

    @property
    def _zone_applies(self):
        return self._zone_controller.applies

    @_zone_applies.setter
    def _zone_applies(self, value) -> None:
        self._zone_controller.applies = value

    @property
    def _zone_out_apply(self):
        return self._zone_controller.out_apply

    @_zone_out_apply.setter
    def _zone_out_apply(self, value) -> None:
        self._zone_controller.out_apply = value

    @property
    def _zone_apply_error(self):
        return self._zone_controller.apply_error

    @_zone_apply_error.setter
    def _zone_apply_error(self, value) -> None:
        self._zone_controller.apply_error = value

    @property
    def _zone_kicks(self):
        return self._zone_controller.kicks

    @_zone_kicks.setter
    def _zone_kicks(self, value) -> None:
        self._zone_controller.kicks = value

    @property
    def _zone_kick_hide(self):
        return self._zone_controller.kick_hide

    @_zone_kick_hide.setter
    def _zone_kick_hide(self, value) -> None:
        self._zone_controller.kick_hide = value

    @property
    def _zone_ctl_seen(self):
        return self._zone_controller.ctl_seen

    @_zone_ctl_seen.setter
    def _zone_ctl_seen(self, value) -> None:
        self._zone_controller.ctl_seen = value

    @property
    def _zone_req_seq(self):
        return self._zone_controller.req_seq

    @_zone_req_seq.setter
    def _zone_req_seq(self, value) -> None:
        self._zone_controller.req_seq = value

    @property
    def _zone_master_missing_since(self):
        return self._zone_controller.master_missing_since

    @_zone_master_missing_since.setter
    def _zone_master_missing_since(self, value) -> None:
        self._zone_controller.master_missing_since = value

    @property
    def _zone_master_not_server_since(self):
        return self._zone_controller.master_not_server_since

    @_zone_master_not_server_since.setter
    def _zone_master_not_server_since(self, value) -> None:
        self._zone_controller.master_not_server_since = value

    @property
    def _zone_port_error(self):
        return self._zone_controller.port_error

    @_zone_port_error.setter
    def _zone_port_error(self, value) -> None:
        self._zone_controller.port_error = value

    @property
    def _zone_port_notify_at(self):
        return self._zone_controller.port_notify_at

    @_zone_port_notify_at.setter
    def _zone_port_notify_at(self, value) -> None:
        self._zone_controller.port_notify_at = value

    @property
    def _zone_vol_pending(self):
        return self._zone_controller.vol_pending

    @_zone_vol_pending.setter
    def _zone_vol_pending(self, value) -> None:
        self._zone_controller.vol_pending = value

    @property
    def _zone_relay_sock(self):
        return self._zone_relay.sock

    @_zone_relay_sock.setter
    def _zone_relay_sock(self, value) -> None:
        self._zone_relay.sock = value

    @property
    def _zone_relay_sock_lock(self) -> threading.RLock:
        return self._zone_relay.sock_lock

    @property
    def _zone_relay_subnet_cache(self):
        return self._zone_relay.subnet_cache

    @_zone_relay_subnet_cache.setter
    def _zone_relay_subnet_cache(self, value) -> None:
        self._zone_relay.subnet_cache = value

    @property
    def _zone_relay_sent_at(self) -> float:
        return self._zone_relay.sent_at

    @_zone_relay_sent_at.setter
    def _zone_relay_sent_at(self, value: float) -> None:
        self._zone_relay.sent_at = float(value or 0.0)

    @property
    def _zone_relay_sent_to(self) -> set[str]:
        return self._zone_relay.sent_to

    @property
    def routes(self) -> list[dict[str, Any]]:
        return self._route_service.routes

    @routes.setter
    def routes(self, value: list[dict[str, Any]]) -> None:
        self._route_service.routes = value

    @property
    def _routes_lock(self) -> threading.RLock:
        return self._route_service.lock

    @property
    def _dropped_ids(self) -> dict[str, float]:
        return self._route_service.dropped_ids

    @property
    def _route_epoch(self) -> int:
        return self._route_service.route_epoch

    @_route_epoch.setter
    def _route_epoch(self, value: int) -> None:
        self._route_service.route_epoch = int(value or 0)

    @property
    def _push_epochs(self) -> dict[str, int]:
        return self._route_service.push_epochs

    @property
    def _last_push_ts(self) -> float:
        return self._route_service.last_push_ts

    @_last_push_ts.setter
    def _last_push_ts(self, value: float) -> None:
        self._route_service.reset_push_timestamps(float(value or 0.0))

    @property
    def _route_pull_busy(self) -> bool:
        return self._route_service.pull_busy

    @_route_pull_busy.setter
    def _route_pull_busy(self, value: bool) -> None:
        self._route_service.pull_busy = bool(value)

    @property
    def _route_pull_lock(self) -> threading.Lock:
        return self._route_service.pull_lock

    ''
    def __init__(self, config: Config | None=None, *, audio_port: int | None=None, broadcast_port: int | None=None, discovery_port: int | None=None, bind_host: str='0.0.0.0', simulate: bool=False) -> None:
        self.config = config or Config.load()
        self.bind_host = bind_host
        self.simulate = simulate
        if audio_port:
            self.config.audio_port = audio_port
            # ★ 2.42.2：广播口必须和点对点口分开；调用方没显式给就跟着 audio_port 走。
            if not broadcast_port:
                self.config.broadcast_port = int(audio_port) + 1
        if broadcast_port:
            self.config.broadcast_port = int(broadcast_port)
        if discovery_port:
            self.config.discovery_port = discovery_port
        if int(getattr(self.config, 'broadcast_port', 0) or 0) == int(self.config.audio_port):
            self.config.broadcast_port = int(self.config.audio_port) + 1
        self.node_id = self.config.node_id
        self.device_id = str(getattr(self.config, 'device_id', '') or self.config.node_id)
        self.instance_id = str(getattr(self.config, 'instance_id', '') or '')
        self.origin_id = proto.origin_id_of(self.device_id)
        self.name = self.config.name
        self.registry = DiscoveryRegistry(self.node_id)
        self.sender = Sender(self.node_id, self.name)
        self.receiver = Receiver(self.node_id, self.config.audio_port, on_first_packet=self._on_stream_start, accept_source=self._stream_is_accepted, resolve_source=self._node_id_for_host, bind_host=bind_host, self_origin_id=self.origin_id, broadcast_port=self.config.broadcast_port, accept_channel=self._channel_stream_is_accepted, on_audio_packet=self._relay_domain_audio)
        # ★ 2.54.1：域卡片音量 —— 混音时按「这条流来自哪台设备」乘本地增益（0~2）。
        self.receiver.channel_stream_gain = self._zone_stream_output_gain
        self.sinks = {}
        self.hub = CaptureHub()
        self.tap = AudioTap(name='out')
        self._loop = None
        self._loop_key = None
        self._local_note = ''
        self._out_meter = None
        self._out_meter_lock = threading.RLock()
        # ★ 2.47.3：蓝牙「常开」助手的心跳。有音频在走时刷新它，助手就不会
        #   在 20 分钟到点时把正在听的 A2DP 连接断开重连（听感是一声爆鸣）。
        self._bt_beat_at = 0.0
        self._bt_capture_seen = {}
        self._a2dp_meter = None
        self._a2dp_meter_name = ""
        self._a2dp_meter_lock = threading.RLock()
        # ★ 2026-12-19：蓝牙重连自动重启的状态机（device_id → 连接基线/断开时刻/重试）。
        #   只跟踪 config.bt_always（「打开」名单）里的设备；关闭的卡片不记录、不动作。
        self._bt_link_seen: dict[str, dict[str, Any]] = {}
        self._bt_link_lock = threading.RLock()
        self._bt_link_poll_at = 0.0
        # ★ 2.54：device_id → 保护截止时刻（本程序自己重连/重启蓝牙期间，不触发自动重启）。
        self._bt_link_guard: dict[str, float] = {}
        # ★ 2.54.34：电脑→手机自动化直传：等待手机回执的分享记录（share_id -> 记录）。
        self._automation_shares: dict[str, dict[str, Any]] = {}
        self._automation_share_lock = threading.RLock()
        # ★ 2.53：环境自动化（WiFi 连接/断开触发）的状态。_wifi_ssid_provider 供测试注入。
        self._env_wifi_last: str | None = None
        self._env_wifi_poll_at = 0.0
        self._wifi_ssid_provider: Callable[[], str] | None = None
        self._silent_captures = {}
        self._local_logged = ''
        self._last_capture_switch = None
        self._capture_health = {}
        self._probe_name = None
        self._probe_started = 0.0
        self._probe_result = None
        self._last_fallback_at = 0.0
        self._dead_since = {}
        self._peer_seen = {}
        # ★ 2026-12-19：点对点「智连」相互生效 —— 对端在统计包 smart_link 字段里
        #   告知它是否对我们开了智连；这里记上一次看到的值，用来识别 true→false 的
        #   明确关闭（首次 false 不撤销本机刚打开的开关，避免请求在途时误删）。
        self._peer_smart_seen = {}
        # ★ 2026-12-19：最近向哪些对端报过 smart_link=true（关掉后继续发一小段 false，
        #   否则没有路由的纯智连对端收不到「已关闭」，相互智连关不掉）。
        self._smart_last_on = {}
        # ★ 2026-12-19：自动化最近执行记录（id -> 结果）+ 执行/保存的轻量锁。
        self._automation_runs = {}
        # ★ 2026-12-19 用户：「快捷键点击是启动，再点应当关闭」—— 记录每条规则当前是否处于
        #   已启动状态；同一个快捷键再次触发时执行相反步骤（逆序）并把状态切回关闭。
        self._automation_active: dict[str, bool] = {}
        self._automation_lock = threading.RLock()
        # ★ 2026-11-29（审计第 1 轮）：HTTP 探活/拉路由都是**同步阻塞**调用，
        #   不能每 0.5 秒一次压在 reconcile 线程上 —— 对端被防火墙丢包时
        #   一次 0.8s 超时就把路由、音量、自动收听全部拖慢。这里按主机限频，
        #   并把拉路由挪到后台线程（见 _pull_peer_routes）。
        self._liveness_probe_at = {}
        self._last_route_pull = 0.0
        self._senders_blocked = {}
        self._auto_listen_granted = {}
        self._auto_listen_hangs = {}
        self._peer_listen_ack = {}
        self._listen_req_seq = 0
        self._listen_req_state = {}
        self._auto_stop_requested = {}
        self._pending_auto_listen = {}
        self._pending_auto_lock = threading.Lock()
        self._gain_local_at = {}
        self._handled_stats_at = 0.0
        self._last_peer_stats = 0.0
        self._stats_last_keys = set()
        self._stats_seen = {}
        # ★ 2.42.1：对端**上报**的接收统计（它收到了我发的多少包、开了几条流）。
        #   广播页要回答"谁在听、谁没在听"，只能拿对端自己的话当证据。
        self._peer_rx_report: dict[str, dict[str, Any]] = {}
        self._stats_grace = {}
        self._bt_requests = {}
        self._bt_request_at = {}
        # ★ 第 5 阶段：域会话状态/核心判定由 ZoneController 唯一持有。
        self._zone_controller = ZoneController(self)
        # ★ 第 5 阶段：域跨网段中继状态/生命周期由 ZoneRelay 唯一持有。
        self._zone_relay = ZoneRelay(self)
        self._gain_ts = {}
        self._gain_published = {}
        # ★ 第 5 阶段：路由表/删除名单/epoch/拉取互斥的唯一状态所有者。
        self._route_service = RouteService(self.config, self)
        # ★ 2.54.12：路由对齐（apply_routes）必须跨线程互斥。
        #   原来只做了同线程重入保护，HTTP 面板线程和后台维护线程可能同时进入
        #   _start_sink：两边都看到 sinks 里没有 channel，都启动一个渲染线程，
        #   后写入的覆盖前者，旧线程泄漏后继续读同一份抖动缓冲并往同一个耳机写
        #   → 读帧翻倍、欠载 100%、两路错位叠加，听感就是“电音/机器人音”。
        self._apply_lock = threading.RLock()
        self._stop = threading.Event()
        self._threads = []
        # ★ 2.46.5：可选的 USB 自动触发（adb）。默认关，没 adb 时线程自己退出。
        self._usb_bridge: usb_auto.UsbAutoBridge | None = None
        self._wake = threading.Event()
        # ★ 2.76：域虚拟音频总线 —— 域在「声音总控」里既是采音设备又是出声设备。
        self.zone_rx_bus = VirtualBus(name="域接收")
        self.zone_tx_bus = VirtualBus(name="域发声")
        self.multi_out = MultiOut(self.hub)
        self.multi_out.zone_source_reader = lambda: self.zone_rx_bus.subscribe(name="域（收域内声音）")
        self.multi_out.zone_sink_publisher = self.zone_tx_bus.publish
        # ★ Q2 改：系统默认输出永远算「在听」，但它直出、我们不复制。
        self.multi_passthrough: dict[str, Any] | None = None
        self._multi_passthrough_noted = False
        self._route_first_seen = {}
        self._last_orphan_sweep = 0.0
        self._last_auto_sweep = 0.0
        self._last_peer_prune = 0.0
        self._unknown_route_since = {}
        self._stale_route_ids = set()
        self._stale_route_missing_s = {}
        # ★ 2026-11-04（第 1 条）：每条路由的三态 —— ok / no_data / offline / missing。
        #   只有 missing（对端**确实不存在**）才画虚线、才进「清理失效路由」。
        self._route_states = {}
        self._peer_volume = {}
        self._peer_vol_last = {}
        # ★ 2026-11-06（第 2 条）：每台对端最近 12 次 `vol` 的原始数值序列。
        #   用户实测"手机视频 App 调音量，声音纹丝不动"，光看一个瞬时值分辨不出
        #   "手机没上报变化"还是"电脑没跟着变"。把序列留在状态接口里，点一下「诊断」
        #   就能看到 vol 到底动没动 —— 这是数值证据，不是推断。
        self._peer_vol_hist = {}
        self._identity_rewrites = []
        self._peer_send_mode = {}
        self._peer_vol_trace = {}
        self._peer_vol_verdict = {}
        self._peer_vol_pending = {}
        # ★ v2.27（Bug-1）：手机自己声明"采集点已经在音量之后"。声明优先于自动判定，
        #   因为 auto 在 vol 长期不变时没有样本，会退回"叠加"，把中间档压成平方衰减。
        self._peer_vol_declared = {}
        # ★ 2026-11-08：手机声明的"音量乘数由档位决定"。
        #   vol_declared = 手机已经处理过这一级（外放档乘系统音量 / 静音档不叠加），PC 恒不叠乘；
        #   vol_source   = external / silent（只用于把中文说明写准确）；
        #   vol_policy   = 静音档乘数策略（internal_only / last_nonzero）。
        self._peer_vol_source = {}
        self._peer_vol_policy = {}
        # 电脑切换"静音档乘数策略"时的请求号（单调递增；手机按它只处理一次）。
        self._silent_policy_seq = 0
        self._shared_sinks = {}
        self.beacon = None
        self.devices = []
        self.devices_refreshed_at = 0.0
        # ★ 2.52.17：channel 状态的设备短缓存（见 `_fresh_device_list` / `_local_capture_names`）。
        self._devices_fn = None
        self._device_enum_cache: dict[str, Any] = {}
        self._capture_names_cache: dict[str, Any] = {}
        self.started_at = time.time()
        self.log = []
        self.last_reconcile_at = 0.0
        self.last_error = ''
        self.render_frames = 480
        # ★ 2.46.13：自动音质。默认均衡起步，之后由 tick 里的采样决定升降；
        #   手动三档（quality_auto=False）完全不碰这些字段。
        self._auto_quality = quality.DEFAULT
        self._auto_reason = "启动默认"
        self._auto_signals: dict[str, Any] = {}
        self._auto_last_eval = 0.0
        self._auto_last_switch = 0.0
        self._auto_candidate = ""
        self._auto_candidate_hits = 0
        self._auto_peer_prev: dict[str, tuple[float, int, int]] = {}
        self._cpu_sampler = _CpuLoadSampler()

    def note(self, message: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self.log.append("%s %s" % (stamp, message))
        del self.log[:-200]

    def save_config(self) -> None:
        """把当前配置落盘（统一入口：历史上多处误写成 self.save_config() 而实际不存在，
        AttributeError 被 except 吞掉 → 私域/声音总控设置从未真正写进 config.json）。"""
        self.config.save()

    def source_list(self) -> list[dict[str, Any]]:
        """Capture devices, grouped so the UI can show the useful ones first.

        ``kind_class`` is what the page keys off:
          * ``system``    - WASAPI loopback: what this machine is *playing* (desktop
                            audio). This is what "分享桌面音频" means.
          * ``mic``       - a real microphone/capture endpoint.
          * ``generated`` - built-in test tone, for checking the link without audio.
          * ``file``      - WAV reader, a testing/automation aid.
        """
        out: list[dict[str, Any]] = []
        for d in self.devices:
            if d.kind != audio_base.KIND_SOURCE:
                continue
            detail = (d.kind_detail or "").lower()
            if detail == "loopback":
                cls = "system"
            elif detail in ("capture", "mic"):
                cls = "mic"
            elif detail == "file":
                cls = "file"
            else:
                cls = "generated"
            out.append({"id": d.id, "name": d.name, "detail": d.kind_detail, "backend": d.backend, "kind_class": cls})
        order = {"system": 0, "mic": 1, "generated": 2, "file": 3}
        out.sort(key=lambda x: (order.get(x["kind_class"], 9), x["name"].lower()))
        return out

    def sink_list(self) -> list[dict[str, Any]]:
        """Playback devices, grouped the same way (``output`` vs test aids)."""
        out: list[dict[str, Any]] = []
        for d in self.devices:
            if d.kind != audio_base.KIND_SINK:
                continue
            detail = (d.kind_detail or "").lower()
            if detail == "render":
                cls = "output"
            elif detail == "file":
                cls = "file"
            else:
                cls = "generated"
            out.append({"id": d.id, "name": d.name, "detail": d.kind_detail, "backend": d.backend, "kind_class": cls})
        order = {"output": 0, "generated": 1, "file": 2}
        out.sort(key=lambda x: (order.get(x["kind_class"], 9), x["name"].lower()))
        return out

    def refresh_devices(self, force: bool = False) -> list[audio_base.AudioDevice]:
        if not force and time.time() - self.devices_refreshed_at < 4.0:
            return self.devices
        try:
            fn = audio_base.list_all_devices
            devices = fn()
            self.devices = devices
            self.devices_refreshed_at = time.time()
            self._devices_fn = fn
            # ★ 2.52.17：这次枚举结果同时放进 channel 状态用的共享短缓存，
            #   见 `_fresh_device_list()` 的说明。
            self._device_enum_cache = {"fn": fn, "own": devices,
                                       "at": time.monotonic(),
                                       "devices": list(devices or [])}
        except Exception as exc:  # a device API can fail transiently
            self.last_error = "device enumeration failed: %s" % exc
        return self.devices

    def _fresh_device_list(self, max_age: float = 2.0) -> list[audio_base.AudioDevice]:
        """最近一次枚举到的设备清单（最多复用 max_age 秒）。

        ★ 2.52.17 用户：「软件感觉反应有点慢，有时候按键按下去没有反应」。
        实测根因之一：面板每 800ms 拉一次 `/api/status`，而 `channel_state()`
        每次都会走 `_local_capture_names()` 和 `_capture_names_for()`，两处各自
        调 `audio_base.list_all_devices()`（Windows 上是约 25ms 的 WASAPI 枚举）
        → 一次 `/api/status` 实测 55~70ms，白白占着 CPU 和 GIL。
        这里让它们共用同一份短缓存：同一轮状态只枚举一次，后面的轮询直接命中。

        缓存键带上枚举函数对象与 `self.devices` 的列表身份：测试/调用方替换
        `audio_base.list_all_devices` 或刷新设备清单后会立即失效，不会读到旧数据。
        """
        fn = audio_base.list_all_devices
        own = self.devices
        now = time.monotonic()
        # 优先直接复用引擎自己的 4 秒设备清单（`tick()` 每 0.5 秒调 `refresh_devices()`，
        # 真正枚举每 4 秒才一次，且发生在引擎线程）—— 面板轮询（每 800ms）走 HTTP 线程，
        # 这里不能再触发 25ms 的 WASAPI 枚举，否则每几秒就卡一下。
        if (fn is getattr(self, "_devices_fn", None)
                and time.time() - float(getattr(self, "devices_refreshed_at", 0.0)) < 4.0):
            return list(own or [])
        cache = getattr(self, "_device_enum_cache", None)
        if (isinstance(cache, dict) and cache.get("fn") is fn
                and cache.get("own") is own
                and now - float(cache.get("at") or 0.0) < max_age):
            return list(cache.get("devices") or [])
        try:
            devices = list(fn() or [])
        except Exception:
            devices = []
        self._device_enum_cache = {"fn": fn, "own": own,
                                   "at": now, "devices": devices}
        return list(devices)

    def default_source_spec(self) -> dict[str, Any]:
        backend = audio_base.default_backend_name()
        if self.simulate:
            return {"backend": "null", "device": "tone:440", "freq": 440.0}
        if "wasapi" not in audio_base.available_backends():
            # Silence, never a test tone. Substituting a full-scale 440 Hz tone for a real
            # capture turned a transient WASAPI failure into a loud high-pitched noise on
            # every phone that had joined as a speaker. The tone belongs to simulation,
            # where somebody asked for it.
            return {"backend": "null", "device": "silence", "freq": 440.0}
        selector = (self.config.source_device or "").strip() or "@default"
        if selector.lower() in ("default", "@default"):
            # 系统默认输出若是虚拟声卡，采它就是采一片空白（日志里那句"默认输出设备
            # 采不到数据"就是这么来的），而且它往往是回声源。换成真实的输出设备。
            picked = self._default_render_name()
            if picked:
                selector = picked
        elif not self._selector_still_exists(selector):
            # 配置里记着的那块设备现在可能已经不在了（拔掉、断开、改名、驱动重装），
            # 这与设备类型无关 —— 蓝牙、USB、板载、虚拟声卡都会发生。
            # 以前这里会拿着这个不存在的名字反复去开：采集端每次都 start failed，
            # 一个字节都产不出来，对端永远收不到声音，而界面上只看到"没有音频数据"。
            # 现在退回"当前真实可用的输出"，并在日志里说清发生了什么、怎么固定回去。
            picked = self._default_render_name() or self._best_loopback_selector()
            if picked and not self._same_endpoint(picked, selector):
                self._note_once(
                    "音源「%s」现在在这台电脑上找不到了，已临时改用「%s」。"
                    "要让程序固定用它，请把该设备接回来；否则请在控制台的音源清单里"
                    "改成你现在正在使用的那一块。" % (selector, picked))
                selector = picked
        # ★ 2.46.20：设备可能被 Windows/驱动改名（Surface 诊断包：「Surface Omnisonic
        #   扬声器 (…)" 在设备清单里其实叫「扬声器 (…)」）。_selector_still_exists 用
        #   宽松包含判断会认为"还在"，但 WASAPI 严格匹配找不到，capture.start() 直接失败，
        #   界面却只显示"没有音频数据"。这里改成设备清单里真实存在的名字。
        before = selector
        resolved = self._resolve_device_name(selector)
        if resolved and resolved != selector:
            self._note_once("音源「%s」现在在系统里叫「%s」，已按实际端点打开。"
                            % (selector, resolved))
            selector = resolved
            original = str(getattr(self.config, "source_device", "") or "").strip()
            if original and original.lower() not in ("default", "@default") \
                    and self._same_endpoint(original, before):
                try:
                    self.config.source_device = resolved
                    self.config.save()
                except Exception:
                    pass
        # 返回单个规格字典（调用方要的是 dict，不是 list）。
        # 选的是麦克风就按输入打开，选的是输出设备才采它的回环。
        return {"backend": "wasapi", "device": selector,
                "loopback": self._selector_is_loopback(selector)}

    def _desktop_all_apps_spec(self) -> dict[str, Any] | None:
        """「本机桌面音频」的全软件采集规格（★ 2.54.18）。

        用户要求「系统桌面音频应当包含电脑上所有软件的声音」。普通 WASAPI 回环只采
        Windows 默认输出端点，软件一旦把声音送到第二块声卡 / 显示器音频 / 串流设备，
        就会从「本机桌面音频」里消失。按进程回环「排除本机进程树」覆盖所有输出端点上的
        其它软件，同时不会把本程序自己播出的声音再采回来（避免数字回声/叠音）。
        Win10 2004 之前不支持按进程回环，返回 None 由调用方退回默认端点回环。
        """
        if getattr(self, "simulate", False):
            return None
        try:
            if "wasapi" not in audio_base.available_backends():
                return None
        except Exception:
            return None
        spec = self._zone_process_loopback_spec()
        if spec is None:
            return None
        out = dict(spec)
        out["kind"] = "desktop-all"
        out["name"] = "系统桌面音频（电脑上所有软件）"
        return out

    def _desktop_source_spec(self) -> dict[str, Any]:
        """声音总控「本机桌面音频」/ 默认桌面路由实际使用的采集规格。"""
        selector = str(getattr(self.config, "source_device", "") or "").strip()
        if not selector or selector.lower() in ("default", "@default"):
            spec = self._desktop_all_apps_spec()
            if spec is not None:
                return spec
        return self.default_source_spec()

    def _resolve_device_name(self, selector: str, detail: str | None = None) -> str:
        """把用户选择器换成设备清单里真实存在的名字（同名端点优先精确匹配）。

        只做名字归一，不改变方向：选回环就只在 loopback 端点里找，选麦克风就只在
        capture 端点里找；`detail` 用来明确方向（例如送声目标是 render 端点）。
        找不到就原样返回，让上层继续报错。
        """
        name = str(selector or "").strip()
        if not name or name.lower() in ("default", "@default"):
            return name
        if detail is None:
            detail = "loopback" if self._selector_is_loopback(name) else "capture"
        best = ""
        try:
            for item in self.devices:
                item_detail = str(getattr(item, "kind_detail", "") or "").lower()
                if item_detail != detail:
                    continue
                item_name = str(getattr(item, "name", "") or "")
                if not item_name:
                    continue
                if self._device_name_key(item_name) == self._device_name_key(name):
                    return item_name
                if not best and self._same_endpoint(item_name, name):
                    best = item_name
        except Exception:
            return name
        return best or name

    def _selector_still_exists(self, selector: str) -> bool:
        """这个名字现在还能在这台电脑上找到吗（输入或输出都算）。

        只做"存不存在"的事实判断，不看设备类型。
        """
        name = str(selector or "").strip()
        if not name:
            return True
        try:
            for item in self.devices:
                if self._same_endpoint(str(getattr(item, "name", "") or ""), name):
                    return True
        except Exception:
            # 设备枚举失败时不要因此把用户的设置换掉
            return True
        return False

    def _looks_virtual(self, name: str) -> bool:
        """是不是一块虚拟声卡。

        虚拟声卡（Steam 串流、各种虚拟音频线、远程串流）可以被设成系统默认，
        但它永远不出声：声音进了虚空。所以默认设备是它的时候要另选一块真实的。
        这些名字在任何一台装了对应软件的机器上都一样，不是针对某台机器的特判。
        """
        text = str(name or "").lower()
        for marker in ("steam", "virtual", "虚拟", "vb-audio", "voicemeeter", "cable",
                       "vac ", "loopback", "远程", "remote audio"):
            if marker in text:
                return True
        return False

    def _default_render_name(self) -> str:
        """系统默认输出设备的名字；若它是虚拟声卡，换一块真实的。

        虚拟声卡（Steam 串流、虚拟音频线、远程串流）可以被设成系统默认，但它永远
        不出声 —— 采它等于采一片空白，而且它常常是个回声源。播放和采集都走这条判断，
        这样"默认设备"在两边的含义是一致的。返回空串表示看不出来，调用方按原样处理。
        """
        try:
            render = [d for d in self.devices
                      if d.kind == audio_base.KIND_SINK
                      and (d.kind_detail or "").lower() == "render"]
        except Exception:
            render = []
        default = next((d for d in render if d.is_default), None)
        if default is not None and not self._looks_virtual(str(default.name or "")):
            return str(default.name or "")
        for item in render:
            name = str(item.name or "")
            if name and not self._looks_virtual(name):
                self._note_once("系统默认是虚拟声卡（%s），改用 %s"
                                % (str(getattr(default, "name", "") or "?"), name))
                return name
        return str(getattr(default, "name", "") or "")

    def default_sink_spec(self) -> dict[str, Any]:
        """本机默认往哪块设备放声音。

        优先用配置里明确写的设备。没写就用系统默认，但如果系统默认是虚拟声卡，
        就换一块真实的输出设备 —— 虚拟声卡永远不出声。
        """
        # 播放必须走真实声卡。旧版这里写死 wasapi，我重建时改成了
        # default_backend_name()，而那个函数返回的是"第一个可用的后端"（file 排在最前），
        # 结果两台电脑收到的声音都被写进了文件，扬声器一点声音都没有。
        if self.simulate or "wasapi" not in audio_base.available_backends():
            return {"backend": "null", "device": "null"}
        backend = "wasapi"
        configured = str(self.config.sink_device or "").strip()
        if configured and configured.lower() not in ("default", "@default"):
            # ★ 2.46.22：送声目标也可能被驱动改名（冷门机型/更新驱动后常见），
            #   先换成本机设备清单里的真实名字，免得每次开 sink 都失败。
            configured = self._resolve_device_name(configured, "render")
            # 指定的设备是什么后端就用什么后端：写 WAV 文件的测试设备不能当成声卡去
            # 打开，反之亦然。找不到这个设备时退回默认后端。
            for item in (self.devices or []):
                if (item.kind == audio_base.KIND_SINK
                        and str(item.name or "") == configured
                        and str(item.backend or "")):
                    return {"backend": str(item.backend), "device": configured}
            return {"backend": backend, "device": configured}
        # sink_list() 不带 is_default 字段（它按名字排序给界面用），
        # 默认设备要从 devices 原始列表里找，否则永远找不到默认的那一块。
        picked = self._default_render_name()
        if picked:
            return {"backend": backend, "device": picked}
        return {"backend": backend, "device": "@default"}

    def _capture_selectors(self) -> list[str]:
        """现在正在采集的设备选择器。

        用于"音源就是输出设备本身"这个判断：同一个设备既采又放会啸叫，
        所以这里报的是真实的采集目标，而不是配置里写了什么。
        """
        names: list[str] = []
        try:
            spec = self.default_source_spec()
            device = str(spec.get("device") or "")
            if device:
                names.append(device)
        except Exception:
            pass
        try:
            loop = getattr(self, "_loop", None)
            if loop is not None:
                info = loop.describe() or {}
                current = str(info.get("device_name") or info.get("device") or "")
                if current and current not in names:
                    names.append(current)
        except Exception:
            pass
        return names

    def _same_endpoint(self, a: str, b: str) -> bool:
        """两个设备选择器是不是指同一块设备。

        宽松比较：设备名里有括号、有别名、有前后缀，严格相等会漏判，
        而漏判的代价是把"同一块设备"当成两块，从而出现自采集或者重复打开。
        """
        na = str(a or "").strip().lower()
        nb = str(b or "").strip().lower()
        if na == nb:
            return True
        if na in ("", "default", "@default") and nb in ("", "default", "@default"):
            return True
        if not na or not nb:
            return False
        return na in nb or nb in na

    def _pick_live_capture(self) -> str:
        """挑一个能真正出数据的采集设备名。

        与 _best_loopback_selector 的区别：这个会跳过已知"打开了却没数据"的设备
        （断开的蓝牙耳机就常这样）。没有可用记录时退回真实输出设备。
        """
        silent = getattr(self, "_silent_captures", {}) or {}
        for item in (self.devices or []):
            try:
                if item.kind != audio_base.KIND_SINK:
                    continue
                name = str(item.name or "")
                if name and name not in silent and not self._looks_virtual(name):
                    return name
            except Exception:
                continue
        return self._best_loopback_selector()

    def _best_loopback_selector(self) -> str:
        """挑一块真实输出设备的名字，用来做本机回环采集。

        听广播、放点对点、播手机声音都需要从某块输出设备上采声音。
        这里返回的是设备名（不是 @default），调用方在解析不到默认设备时用它兜底。
        """
        picked = self._default_render_name()
        if picked:
            return picked
        try:
            for item in (self.devices or []):
                if item.kind == audio_base.KIND_SINK and not self._looks_virtual(str(item.name or "")):
                    return str(item.name or "")
        except Exception:
            pass
        return ""

    def _selector_is_loopback(self, selector: str) -> bool:
        """这个选择器指的是不是一块输出设备（我们采它的回环）。

        手机走蓝牙进来时，Windows 把它暴露成一个**采集**设备
        （"麦克风 (xxx A2DP SNK)"）。那种名字去要 render 端点是找不到的，
        采集端根本打不开，表现就是"连上了但没声音"。所以这里必须先判断类型。
        认不出来的名字保持老行为（当输出设备），免得误伤。
        """
        text = str(selector or "").strip().lower()
        if not text or text in ("default", "@default"):
            return True
        try:
            devices = list(self.devices or [])
        except Exception:
            devices = []
        for item in devices:
            name = str(getattr(item, "name", "") or "").strip().lower()
            if not name:
                continue
            if text == name or text in name or name in text:
                # 字段名是 kind_detail（"loopback" / "capture"），不是 path。
                detail = str(getattr(item, "kind_detail", "") or "").lower()
                return detail != "capture"
        return True

    def _bt_names(self) -> list[str]:
        """我用蓝牙能收谁的音（名字列表）—— 交给发现信标，手机端据此决定要不要问用户。

        用户原话（2026-10-15）：「手机界面点击送声音后，应当判断手机是否在电脑的蓝牙
        设备列表里。如果是就让用户判断到底用蓝牙还是 WiFi。」

        这里**只读缓存**：列设备要跑 3 秒 PowerShell，而信标每 2 秒发一次
        （见 bluetooth.cached_names 的说明）。取不到就返回空表 —— 手机端照旧走 WiFi。
        """
        try:
            from . import bluetooth as bt

            return bt.cached_names()
        except Exception:
            return []

    def _bt_always(self, wanted: list[str]) -> list[str]:
        """「打开」：把长期放行名单逐个挂成常驻接收端（v2.41.3 起叫「常开」，v2.42 改名「打开」）。

        与手机点「走蓝牙」触发的 `connect_by_name()` 刻意分开：
          · 后者是**手机请求**电脑主动连一次（会调 Open()），只在对方点的时候发生；
          · 这里只调 StartAsync（让系统长期放行），不主动连手机，也不做设备枚举
            —— `list_devices_cached()` 是约 3 秒的枚举，还会扰动正在保持的连接。
        手机自己连上来就出声，断开后助手继续等。
        """
        from . import bluetooth as bt

        if not bt.available():
            self.note("常开：这台机器不支持（不是 Windows 或缺少 powershell.exe）")
            return []
        done: list[str] = []
        for device_id in wanted:
            device_id = str(device_id or "").strip()
            if not device_id:
                continue
            # ★ 2.54：这次连接是本程序自己拉起的，先挂保护窗，别把「挂上常开」误判成手机重连。
            try:
                self.bt_runtime_reset(device_id, guard_s=BT_RESTART_GUARD_S)
            except Exception:
                pass
            try:
                result = bt.always_on(device_id)
            except Exception as exc:
                self.note("常开：%s 挂接收端失败 %s" % (device_id, exc))
                continue
            self.note("常开「%s」-> %s" % (device_id, result.get("state") or result.get("error")))
            if result.get("ok"):
                done.append(device_id)
        return done

    # ────────────────────────── ★ 2026-12-19：手机蓝牙重连 → 自动重启对应蓝牙卡片 ──────────────────────────

    def _bt_card_names(self, wanted: list[str]) -> dict[str, str]:
        """从蓝牙缓存里取「打开」卡片的显示名（按名字兜底匹配/日志用，绝不触发枚举）。"""
        try:
            from . import bluetooth as bt
            devices = bt.cached_devices() or []
        except Exception:
            return {}
        out: dict[str, str] = {}
        for dev in devices:
            if not isinstance(dev, dict):
                continue
            name = str(dev.get("name") or "").strip()
            if not name:
                continue
            ids = [str(dev.get("id") or "")] + [str(x) for x in (dev.get("ids") or [])]
            for did in ids:
                did = did.strip()
                if did and did in wanted and did not in out:
                    out[did] = name
        return out

    def _bt_reconnect_tick(self, now: float | None = None) -> None:
        """★ 2026-12-19 用户需求：手机蓝牙离开后重新连回电脑时，如果电脑上对应的蓝牙设备
        卡片原本就是「打开」状态，自动执行一次「重启」（关掉旧助手再重新挂上）；
        卡片原本是「关闭」状态则什么都不做。

        为什么需要：手机离开再回来时，Windows 蓝牙会直接重连，但常驻助手的
        WinRT AudioPlaybackConnection 可能沿用旧连接对象（面板甚至仍写 Opened），
        表现为「手机蓝牙连上了但电脑没声音」，手动点卡片「重启」才恢复。

        检测信号用 Windows 蓝牙物理连接状态（bthprops，几毫秒）：手机离开 → fConnected
        变 false，回来 → 变 true；离开至少 BT_RECONNECT_MIN_AWAY_S 才认定是一次真重连，
        避免蓝牙射频抖动误触发。只遍历 config.bt_always（打开名单），关闭的卡片不碰。
        """
        now = time.monotonic() if now is None else float(now)
        if self._zone_in_domain():
            return      # ★ 2.53：私域开启期间不允许蓝牙自动重连/重启（进入私域已断开蓝牙）
        if now - float(getattr(self, "_bt_link_poll_at", 0.0)) < BT_RECONNECT_POLL_INTERVAL_S:
            return
        self._bt_link_poll_at = now
        wanted = [str(x).strip() for x in (getattr(self.config, "bt_always", None) or [])
                  if str(x).strip()]
        with self._bt_link_lock:
            for key in list(self._bt_link_seen):
                if key not in wanted:
                    self._bt_link_seen.pop(key, None)
        if not wanted:
            return
        try:
            from . import bluetooth as bt
            states = bt.physical_connection_map()
        except Exception:
            return
        if not states:
            return      # 非 Windows / 没有适配器 / API 不可用：不猜，不动作
        names = self._bt_card_names(wanted)
        for did in wanted:
            name = names.get(did, "")
            try:
                connected = bt.device_physical_state(did, name=name, map_data=states)
            except Exception:
                connected = None
            if connected is None:
                continue
            self._bt_reconnect_observe(did, name or did, bool(connected), now)

    def bt_runtime_reset(self, device_id: str = "", *, guard_s: float = 0.0) -> None:
        """★ 2.54：面板「打开 / 重启 / 关闭」与手动连接后重置引擎侧的蓝牙运行态。

        用户反馈：「手机传输蓝牙声音一顿一顿。点击重启依旧存在问题，关闭再打开问题消失」。
        两条链路（重启 = 关旧助手后立刻重开；关闭再打开 = 中间隔着人手操作的几秒）
        在引擎侧并不等价：
          · 重启时 `bt_always` 一直非空，`_touch_bt_audio_beat()` 不会停掉旧的 A2DP 峰值表，
            旧端点句柄被带进新连接；关闭时 `bt_always` 清空，下一拍 `_stop_a2dp_meter()`
            释放旧端点，再打开时重新建一份干净的。
          · 重启后 helper 自己 Open() 让物理连接由断变连，`_bt_reconnect_observe()` 会把它
            当成「手机重新连回电脑」再自动重启一次（2.53 现场日志 23:10:33 实测），
            等于刚连上就被拆掉重建；启动时自动挂常开也会踩同一个坑。
        这里统一：停掉旧 A2DP 峰值表、清音频心跳；`guard_s>0` 表示本程序马上要自己重连，
        在保护窗内观察到的连接只记基线、不触发自动重启；`guard_s=0` 表示真的关闭了卡片，
        连历史观察一起清掉。
        """
        try:
            self._stop_a2dp_meter()
        except Exception:
            pass
        try:
            self._bt_beat_at = 0.0
        except Exception:
            pass
        did = str(device_id or "").strip()
        if not did:
            return
        now = time.monotonic()
        guard_active = bool(guard_s and float(guard_s) > 0)
        with self._bt_link_lock:
            if guard_active:
                self._bt_link_guard[did] = now + float(guard_s)
            else:
                self._bt_link_guard.pop(did, None)
            entry = self._bt_link_seen.get(did)
            if entry is not None:
                if guard_active:
                    entry["restarting"] = True
                    entry["attempts"] = 0
                    entry["next_retry_at"] = 0.0
                else:
                    self._bt_link_seen.pop(did, None)

    def _bt_reconnect_observe(self, device_id: str, shown: str, connected: bool, now: float) -> None:
        """记录一次物理连接观察并决定是否触发自动重启（状态机与真实动作分开，便于测试）。"""
        guard_until = float(getattr(self, "_bt_link_guard", {}).get(device_id, 0.0) or 0.0)
        if guard_until > 0:
            if now < guard_until:
                # ★ 2.54：本程序自己再次挂上的连接：只更新基线，绝不自动重启。
                with self._bt_link_lock:
                    entry = self._bt_link_seen.get(device_id)
                    if entry is None:
                        self._bt_link_seen[device_id] = {
                            "name": shown, "connected": bool(connected),
                            "disconnected_since": 0.0 if connected else now,
                            "restarting": False, "attempts": 0,
                            "next_retry_at": 0.0, "last_restart_at": 0.0,
                        }
                    else:
                        if shown:
                            entry["name"] = shown
                        entry["connected"] = bool(connected)
                        entry["disconnected_since"] = 0.0 if connected else now
                        entry["restarting"] = False
                        entry["attempts"] = 0
                        entry["next_retry_at"] = 0.0
                return
            with self._bt_link_lock:
                self._bt_link_guard.pop(device_id, None)
        action = ""
        with self._bt_link_lock:
            entry = self._bt_link_seen.get(device_id)
            if entry is None:
                # 首次观察只记基线：刚打开卡片/刚启动时手机已经连着就不该立刻重启一次
                self._bt_link_seen[device_id] = {
                    "name": shown, "connected": bool(connected),
                    "disconnected_since": 0.0 if connected else now,
                    "restarting": False, "attempts": 0,
                    "next_retry_at": 0.0, "last_restart_at": 0.0,
                }
                return
            if shown:
                entry["name"] = shown
            was = bool(entry.get("connected"))
            if connected and not was:
                away = now - float(entry.get("disconnected_since") or now)
                entry["connected"] = True
                entry["attempts"] = 0
                entry["next_retry_at"] = 0.0
                entry["disconnected_since"] = 0.0
                if (away >= BT_RECONNECT_MIN_AWAY_S
                        and not entry.get("restarting")
                        and now - float(entry.get("last_restart_at") or 0.0) >= BT_RECONNECT_COOLDOWN_S):
                    entry["restarting"] = True
                    entry["last_restart_at"] = now
                    action = "reconnect"
            elif not connected and was:
                entry["connected"] = False
                entry["disconnected_since"] = now
                return
            elif not connected and not was:
                # 还在断开期间：清掉失效的重试计划（等真的重连再说）
                entry["next_retry_at"] = 0.0
                entry["attempts"] = 0
                return
            else:
                # 一直连着：上次自动重启失败的话，到点重试（次数有限，不无限刷）
                attempts = int(entry.get("attempts") or 0)
                if (not entry.get("restarting") and 0 < attempts < BT_RECONNECT_MAX_ATTEMPTS
                        and now >= float(entry.get("next_retry_at") or 0.0)
                        and now - float(entry.get("last_restart_at") or 0.0) >= BT_RECONNECT_RETRY_DELAY_S):
                    entry["restarting"] = True
                    entry["last_restart_at"] = now
                    action = "retry"
            shown_now = str(entry.get("name") or shown or device_id)
        if action:
            self.note("检测到手机蓝牙重新连回电脑（%s），自动重启对应蓝牙接收端…" % shown_now)
            self._spawn_bt_auto_restart(device_id, shown_now, action)

    def _spawn_bt_auto_restart(self, device_id: str, shown: str, action: str = "reconnect") -> None:
        if self._zone_in_domain():
            return
        threading.Thread(target=self._bt_auto_restart_worker, args=(device_id, shown, action),
                         name="audiomixing-bt-auto-restart", daemon=True).start()

    def _bt_auto_restart_worker(self, device_id: str, shown: str, action: str = "reconnect") -> None:
        """★ 自动重启的真实动作：与面板「重启」按钮完全同一条链路（always_off → always_on）。

        停旧助手前后都再确认该设备仍在 config.bt_always（「打开」名单）里：
        如果用户在自动重启期间点了「关闭」，绝不能把它重新打开。
        """
        from . import bluetooth as bt
        ok = False
        user_closed = False
        detail = ""
        # ★ 2.54：先停旧 A2DP 峰值表并挂保护窗，避免自己这次重启再次被当成手机重连。
        try:
            self.bt_runtime_reset(device_id, guard_s=BT_RESTART_GUARD_S)
        except Exception:
            pass
        try:
            stopped = dict(bt.always_off(device_id) or {})
        except Exception as exc:
            stopped = {"ok": False, "error": str(exc)}
        if stopped.get("ok", False):
            ids_now = [str(x).strip() for x in (getattr(self.config, "bt_always", None) or [])
                       if str(x).strip()]
            if device_id not in ids_now:
                user_closed = True
                detail = "已关闭"
            else:
                # ★ 2.54：重启要和「关闭再打开」一样等旧蓝牙链路真正释放，再挂新助手；
                #   否则立刻重开容易沿用半断开的旧连接 → 声音一顿一顿。
                try:
                    bt.wait_link_released(device_id)
                except Exception:
                    pass
                try:
                    result = dict(bt.always_on(device_id) or {})
                except Exception as exc:
                    result = {"ok": False, "error": str(exc)}
                ok = (bool(result.get("ok"))
                      and not str(result.get("state") or "").startswith("always:error:"))
                if ok:
                    detail = str(result.get("state") or "已重新挂上")
                else:
                    detail = str(result.get("note") or result.get("error")
                                 or result.get("state") or "未知原因")
        else:
            detail = str(stopped.get("error") or "旧蓝牙助手没有退出")
        if ok:
            self.note("已自动重启蓝牙「%s」：手机蓝牙重新连回电脑后旧连接对象已销毁，接收端重新挂上（%s）"
                      % (shown, detail))
        elif user_closed:
            self.note("自动重启蓝牙「%s」已取消：检测到设备已被关闭，不再重新打开" % shown)
        else:
            self.note("检测到手机蓝牙重新连回电脑，但自动重启蓝牙「%s」没成功：%s" % (shown, detail))
        with self._bt_link_lock:
            entry = self._bt_link_seen.get(device_id)
            if entry is not None:
                entry["restarting"] = False
                if ok:
                    entry["attempts"] = 0
                    entry["next_retry_at"] = 0.0
                elif not user_closed:
                    entry["attempts"] = int(entry.get("attempts") or 0) + 1
                    entry["next_retry_at"] = time.monotonic() + BT_RECONNECT_RETRY_DELAY_S

    def start(self, *, announce: bool=True) -> None:
        '''Bring the node up: receiver, device list, discovery, background loops.

        `announce=False` keeps everything off the network, which is what the tests use.
        '''

        # ★ 2026-12-19：旧版声音总控「锁定默认播放」功能已整套删除；如果老配置还停在
        #   锁住未还原状态，启动时一次性把 Windows 默认播放放回当时的原设备。
        legacy_lock = getattr(self.config, "_legacy_restore_default", None)
        if isinstance(legacy_lock, dict) and str(legacy_lock.get("id") or "").strip():
            try:
                from .audio import defaultdev

                err = defaultdev.set_default_render(str(legacy_lock["id"]))
                if not err:
                    self.note("旧版声音总控「锁定默认播放」已停用，系统默认播放已还原为「%s」"
                              % (legacy_lock.get("name") or legacy_lock["id"]))
                try:
                    delattr(self.config, "_legacy_restore_default")
                except Exception:
                    pass
            except Exception:
                pass
        self.receiver.start()
        bind_error = str(getattr(self.receiver, "broadcast_bind_error", "") or "")
        if bind_error:
            # ★ 2.46.15：广播口绑不上不再静默；写进面板日志/诊断，但点对点继续跑。
            self.note(bind_error)
        # ★ 2.42.3：接收侧的抖动缓冲按本机档位初始化（默认均衡 = 2.42.2 行为）。
        self.apply_quality_preset()
        # ★ 2.46.4：把链路偏好交给发现层；对端同时有 Wi-Fi/有线地址时按它选。
        try:
            self.registry.set_link_preference(self.link_preference())
        except Exception:
            pass
        self.refresh_devices()
        # ★ 2.46.21：上次进程如果停在「静音送音」中途被杀，先把我们静音过的端点还原。
        self._restore_send_mute()
        if self.config.routes:
            try:
                self.set_routes([dict(r) for r in self.config.routes if isinstance(r, dict)], persist=False)
            except Exception as exc:
                self.note('恢复上次的路由失败（已跳过）：%s' % exc)
        if announce:
            self.beacon = BeaconService(self.registry, self.node_id, self.name, self.config.audio_port, self.config.web_port, self.source_list, self.sink_list, port=self.config.discovery_port, version=__version__, bt_provider=self._bt_names, device_id=self.device_id, instance_id=self.instance_id, broadcast_port=self.config.broadcast_port, quality=self.local_quality(), state_provider=self._beacon_send_state, theme_provider=self._beacon_theme, phone_version=__phone_version__, update_port=self.config.web_port, zone_on=bool(getattr(self.config, 'zone_on', False)), zone_mode=str(getattr(self.config, 'zone_mode', '') or ''), zone_state=self.config.zone_state, zone_mic=self.config.zone_mic, zone_server=bool(getattr(self.config, 'zone_server', False)), zone_master=str(getattr(self.config, 'zone_master', '') or ''))
            for peer in self.config.manual_peers:
                host = str(peer.get('host') or '')
                if not host:
                    continue
                self.beacon.add_manual_target(host, int(peer.get('port') or 0) or None)
                self.registry.add_manual(host, int(peer.get('port') or 0) or self.config.audio_port, str(peer.get('name') or ''))
            self.beacon.start()
        self.note('engine started on node %s (%s), audio port %d' % (short_id(self.node_id), self.name, self.config.audio_port))
        for target, thread_name in (self._maintenance_loop, 'audiomixing-maintenance'), (self._ping_loop, 'audiomixing-ping'):
            worker = threading.Thread(target=target, name=thread_name, daemon=True)
            self._threads.append(worker)
            worker.start()
        always = [str(x) for x in (getattr(self.config, 'bt_always', None) or []) if str(x).strip()]
        if always:
            # 「打开」要等 StartAsync（最长十几秒），不能拖住 start()；后台逐个挂，
            # 失败只记 note。★ v2.42：蓝牙「智连」(autoconnect) 已整条下线，
            # 启动时不再对手机做任何主动连接。
            threading.Thread(target=self._bt_always, args=(always,),
                             name='audiomixing-bt-always', daemon=True).start()
        self.apply_routes()
        # ★ 2026-12-19：用户配了「软件启动时」的自动化 → 等网络/设备稍稳后后台执行。
        try:
            self._schedule_startup_automations()
        except Exception as exc:
            self.note('启动自动化安排失败（已忽略）：%s' % exc)
        # ★ 2.46.5：插上 USB 自动触发（只有用户显式打开、且本机有 adb 才跑）。
        self._start_usb_bridge()

    def _start_usb_bridge(self) -> None:
        if not self.usb_auto_enabled():
            return
        # ★ 2.46.9：线程只建一次。关→开复用同一个线程（见 _stop_usb_bridge），
        #   不会出现旧线程还在跑命令、新线程已经起来的情况。
        bridge = self._usb_bridge
        if bridge is not None and bridge.is_alive():
            bridge.set_enabled(True)
            return
        self._usb_bridge = usb_auto.UsbAutoBridge(on_note=self.note,
                                                  tether_enabled=self.usb_tether_enabled)
        self._usb_bridge.set_enabled(True)
        self._usb_bridge.start()

    def _stop_usb_bridge(self, *, shutdown: bool = False) -> None:
        bridge = self._usb_bridge
        if bridge is None:
            return
        bridge.set_enabled(False)
        if shutdown:
            bridge.stop()
            self._usb_bridge = None

    def stop(self) -> None:
        self._stop.set()
        self._stop_usb_bridge(shutdown=True)
        try:
            self.multi_out.stop()
        except Exception:
            pass
        if self._out_meter is not None:
            self._out_meter.stop()
            self._out_meter = None
        self._stop_a2dp_meter()
        self._restore_send_mute()
        self.sender.stop_all()
        with self._apply_lock:
            for engine in list(self.sinks.values()):
                self._stop_sink(engine.route_id)
        if self.beacon is not None:
            self.beacon.stop()
        self.receiver.stop()
        with self._zone_relay_sock_lock:
            relay_sock = self._zone_relay_sock
            self._zone_relay_sock = None
        if relay_sock is not None:
            try:
                relay_sock.close()
            except OSError:
                pass
        self._zone_relay_sent_to.clear()
        # ★ 2026-11-29（审计第 10 轮）：本机广播监听（LocalLoop）原来不在 stop() 里，
        #   停止服务/退出引擎后它仍握着采集与播放设备继续出声 —— 用户听到的就是
        #   "关了服务声音还在"。这里和 sink/sender 一起停掉并清掉复用键。
        if self._loop is not None:
            try:
                self._loop.stop()
            except Exception:
                pass
            self._loop = None
            self._loop_key = None
        self.hub.stop_all()
        for t in self._threads:
            t.join(timeout=2.0)
        self._threads = []

    def wake(self) -> None:
        """Run the next maintenance tick right away.

        A phone that has just connected should be heard in a fraction of a second, not
        whenever the next poll happens to come round.
        """
        wake = getattr(self, "_wake", None)
        if wake is not None:
            wake.set()

    def _sweep_dead_senders(self) -> None:
        """清掉"路由已经失效、而且一直没发出任何数据"的发送端。

        apply_routes 每轮都会停掉不该存在的发送端，正常情况下这就够了。但实测里
        出现过一种情况：会话对象留在那里、路由已经删掉/标失效、字节数一直是 0 ——
        界面上就是一行"残留"，对端也收不到东西。这里做一次兜底清扫。

        ★ 2.46.19：不能只看"零字节"。回环音源在系统没放声音时本来就不出数据，
        但路由是真实在线的（用户随时会开始播放）——诊断包里 pad→电脑就是这样，
        发送端每 8 秒被判死重建，采集也跟着反复开关，声音永远起不来。
        所以只在"路由不在表里"或"路由已标失效"时才清；在线路由的静音源交给
        采集端自己的健康检查。
        """
        try:
            live = {str(r.get("id") or "") for r in (self.routes or [])}
        except Exception:
            return
        stale = set(getattr(self, "_stale_route_ids", set()) or ())
        now = time.time()
        for key, session in list((getattr(self.sender, "sessions", {}) or {}).items()):
            rid = str(key).split("|", 1)[0]
            if not rid:
                continue
            if rid.startswith(CHANNEL_ROUTE_ID):
                # 广播/域通道由开关控制：广播、听广播、域内任一开着，这条就是在线路由。
                # ★ 2.54.13：以前只认 broadcast/listen，私域里的 channel|<peer> 被当成
                #   "路由不在表里"——自动音质切档重建会话后，新会话还没发出第一包就被扫掉，
                #   接着再重建，反复断流。域激活时 channel 路由真实存在，不能清。
                if self.config.broadcast or self.config.listen or self._zone_active():
                    continue
            elif rid in live and rid not in stale:
                # 路由真实在线：零字节可能只是音源当前静音，不能当成死会话。
                continue
            sent = 0
            try:
                stats = session.stats() if hasattr(session, "stats") else None
                if isinstance(stats, dict):
                    for field in ("bytes", "packets", "frames", "sent"):
                        sent = max(sent, int(stats.get(field) or 0))
                sent = max(sent, int(getattr(session, "bytes_sent", 0) or 0))
            except Exception:
                sent = 0
            if sent:
                continue
            # 会话自己不一定带开始时间，所以自己记一笔"第一次见到它"的时间。
            # 以前写的是 started_at or now，遇到 0 就当成刚创建，于是永远扫不掉。
            seen = getattr(self, "_session_first_seen", None)
            if seen is None:
                seen = self._session_first_seen = {}
            # ★ 2.54.13：这个"第一次见到"必须绑定**会话对象本身**。以前只用 key 记时间，
            #   旧的零数据会话在表里留下的旧时间会被新建的同 key 会话继承，导致新会话
            #   几秒内（甚至同一拍）就被当成"挂了很久的死会话"清掉 —— 现场日志里
            #   「自动音质切档 → sending channel|realme → 清掉残留发送端 channel|realme」
            #   每次切档都发生，手机端 0.5~3 秒无声。
            seen_obj = getattr(self, "_session_seen_obj", None)
            if seen_obj is None:
                seen_obj = self._session_seen_obj = {}
            sid = id(session)
            if seen_obj.get(key) != sid or key not in seen:
                seen_obj[key] = sid
                seen[key] = now
            first_seen = seen[key]
            age = now - first_seen
            started = float(getattr(session, "started_at", 0.0) or 0.0)
            if started > 0:
                age = max(age, now - started)
            if age < 8.0:
                continue
            # 会话还在，就把记录清掉，避免长期占用
            seen.pop(key, None)
            seen_obj.pop(key, None)
            try:
                self.sender.remove(key)
                self.note("清掉残留发送端 %s（一直没有数据，判定为死会话）" % key)
            except Exception as exc:
                self._note_once("清理残留发送端失败：%s" % exc)

    def _zone_silent_output_endpoint(self) -> str:
        """★ 2.54.3：域内「激活(未点出声)=本机默认不出声」→ 要静音的默认输出端点（空=不静音）。

        用户口径：进入域后所有设备默认没有声音，控制哪台设备「出声」哪台才出声。
        这里静音本机默认输出端点，让本机其它 App 的媒体声也安静下来（ProcessLoopback
        采集的是进程混音流，端点静音不影响采集，声音照常送往域内）。
        """
        if self.simulate:
            return ""
        try:
            if not self._zone_in_domain():
                return ""
            if int(getattr(self.config, "zone_state", 0) or 0) == 2:
                return ""
            spec = self.default_sink_spec()
        except Exception:
            return ""
        if str(spec.get("backend") or "") != "wasapi":
            return ""
        name = str(spec.get("device") or "").strip()
        if not name or name.lower() in ("default", "@default", "null"):
            return ""
        return name

    def _apply_send_mute(self, wanted) -> None:
        """电脑「静音送音」：送声时静音源输出端点，远端照常收。

        只处理 WASAPI 回环源（采本机输出）。WASAPI 回环在端点静音后仍有数据，
        所以本机不响不会把发出去的音频也掐掉（2.46.21 实测）。
        `send_mute_saved` 记录"我们静音过的端点 + 它原来的状态"，进程崩溃后
        下次启动由 `_restore_send_mute` 还原，绝不把用户的电脑永久留在静音。
        """
        try:
            from .audio.backends import wasapi as wasapi_backend
        except Exception:
            return
        endpoints: list[str] = []
        # ★ 2.54.3：域内激活(未出声)默认静音本机输出（出声/离开域自动还原）。
        try:
            zone_ep = self._zone_silent_output_endpoint()
        except Exception:
            zone_ep = ""
        if zone_ep:
            endpoints.append(zone_ep)
        # ★ 2.59.21：域内本机静音只由域角色决定（激活静音 / 出声播放），旧的「静音送音」
        #   选项不能把域「出声」设备的默认输出端点静音，否则界面显示正在出声却没有声音。
        if self.config.send_muted and not self._zone_in_domain():
            for _rid, _target, rule in (wanted or []):
                try:
                    spec = self._source_spec_for(rule)
                except Exception:
                    continue
                if str(spec.get("backend")) != "wasapi" or not spec.get("loopback"):
                    continue
                name = str(spec.get("device") or "").strip()
                if name and name.lower() not in ("default", "@default") and name not in endpoints:
                    endpoints.append(name)

        saved = dict(getattr(self.config, "send_mute_saved", {}) or {})
        saved_before = dict(saved)
        changed = False
        for name in list(saved):
            if name in endpoints:
                continue
            if not saved[name]:
                try:
                    wasapi_backend.set_endpoint_mute(name, False)
                except Exception:
                    pass
            saved.pop(name, None)
            changed = True
        for name in endpoints:
            if name in saved:
                # ★ 2.54.37：静音送音/域不出声期间，用户可能误调音量或手动取消系统静音，
                #   声音会重新漏出来而界面仍显示静音。维护循环每次复查实际静音状态：
                #   一旦被外部解除就立即重新静音并提示（已经被我们静音的不重复设置）。
                if name in saved_before:
                    try:
                        actual_muted = wasapi_backend.get_endpoint_mute(name)
                    except Exception:
                        actual_muted = None
                    if actual_muted is False:
                        try:
                            if wasapi_backend.set_endpoint_mute(name, True):
                                self._note_once(
                                    "检测到系统静音被手动取消，已重新静音本机输出「%s」"
                                    "（当前静音送音/域不出声仍然生效；退出或切到出声时会还原）" % name)
                        except Exception:
                            pass
                continue
            try:
                was_muted = wasapi_backend.get_endpoint_mute(name)
            except Exception:
                was_muted = None
            if was_muted is None:
                continue
            if not was_muted:
                try:
                    if not wasapi_backend.set_endpoint_mute(name, True):
                        continue
                except Exception:
                    continue
            saved[name] = bool(was_muted)
            changed = True
        if changed:
            self.config.send_mute_saved = saved
            try:
                self.config.save()
            except Exception:
                pass

    def _restore_send_mute(self) -> None:
        """把「静音送音」留下的端点静音还原（退出/崩溃后启动时都调用）。"""
        saved = dict(getattr(self.config, "send_mute_saved", {}) or {})
        if not saved:
            return
        try:
            from .audio.backends import wasapi as wasapi_backend
        except Exception:
            wasapi_backend = None
        for name, was_muted in saved.items():
            if was_muted or wasapi_backend is None:
                continue
            try:
                wasapi_backend.set_endpoint_mute(name, False)
            except Exception:
                pass
        self.config.send_mute_saved = {}
        try:
            self.config.save()
        except Exception:
            pass

    def _maintenance_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as exc:  # keep the node alive whatever happens
                self.last_error = "%s: %s" % (type(exc).__name__, exc)
                self.note("maintenance error: %s" % self.last_error)
            # Half a second, not two: a phone that starts sending has to be picked up, mixed
            # and played, and every second of that cycle was a second of silence on
            # first connection.
            wake = getattr(self, "_wake", None)
            if wake is not None:
                wake.wait(0.5)
                wake.clear()
            else:
                self._stop.wait(0.5)

    def _ping_loop(self) -> None:
        # ★ 2026-12-18（深度找 bug）：原来把 targets 只算一次就传进
        #   `receiver.ping_loop(lambda: targets)` —— 而 ping_loop 自身是个
        #   "直到 receiver 停止才返回"的阻塞循环。于是第一台对端上线后，目标表
        #   就被永远钉死：之后新上线的设备一次 PING 都收不到 → 时钟永远 sync 不上
        #   （clock_ready=False，抖动缓冲退回按到达时间起锚、迟到统计也失效），
        #   而已经下线的旧地址还会被一直探测。这里把"取目标"做成每轮现算。
        def _targets() -> list[tuple[str, int, str]]:
            out: list[tuple[str, int, str]] = []
            try:
                for peer in self.registry.online(include_local=True):
                    if peer.audio_port:
                        out.append((peer.host, peer.audio_port, peer.node_id))
            except Exception:
                pass
            return out

        while not self._stop.is_set():
            self.receiver.ping_loop(_targets, interval=1.0)
            self._stop.wait(0.5)

    def tick(self) -> None:
        self.refresh_devices()
        self._apply_pushed_routes()
        self.apply_routes()
        self._apply_multi_out()
        try:
            self._auto_quality_tick()
        except Exception as exc:
            self._note_once('自动音质判定出错（已忽略）：%s' % exc)
        try:
            self._sweep_dead_senders()
        except Exception as exc:
            self._note_once('残留清扫出错（已忽略）：%s' % exc)
        if time.monotonic() - self._last_orphan_sweep >= self.ORPHAN_SWEEP_INTERVAL_S:
            self._last_orphan_sweep = time.monotonic()
            try:
                self._sweep_orphan_routes()
            except Exception as exc:
                self._note_once('孤儿路由清扫出错（已忽略）：%s' % exc)
        if time.monotonic() - self._last_auto_sweep >= self.AUTO_ROUTE_SWEEP_INTERVAL_S:
            self._last_auto_sweep = time.monotonic()
            try:
                self._sweep_unwanted_auto_routes()
            except Exception as exc:
                self._note_once('自动路由清扫出错（已忽略）：%s' % exc)
        if time.monotonic() - self._last_peer_prune >= 5.0:
            self._last_peer_prune = time.monotonic()
            try:
                removed = self.registry.prune(PEER_PRUNE_TTL_S)
                if removed:
                    self.note('清掉 %d 台 90s 没有音讯的历史设备（只是不再显示，路由保留）' % len(removed))
                # ★ v2.26 第 1 条：先按 identity 归一改写旧 id 的路由，再判三态。
                self.normalize_route_identities()
                self._refresh_route_staleness()
            except Exception as exc:
                self._note_once('设备/路由清理出错（已忽略）：%s' % exc)
        try:
            self._bt_reconnect_tick()
        except Exception as exc:
            self._note_once('蓝牙重连自动重启检测出错（已忽略）：%s' % exc)
        try:
            self._zone_tick()
        except Exception as exc:
            self._note_once('私域维护出错（已忽略）：%s' % exc)
        try:
            self._environment_tick()
        except Exception as exc:
            self._note_once('环境自动化检测出错（已忽略）：%s' % exc)
        try:
            self._automation_share_tick()
        except Exception as exc:
            self._note_once('自动化分享重试/超时检查出错（已忽略）：%s' % exc)

    def _current_wifi_ssid(self) -> str:
        """当前连接的 WiFi 名称（Windows：netsh wlan show interfaces）；读不到返回空串。"""
        provider = getattr(self, '_wifi_ssid_provider', None)
        if callable(provider):
            try:
                return automation.normalize_ssid(provider())
            except Exception:
                return ''
        if sys.platform != 'win32':
            return ''
        try:
            import re as _re
            import subprocess as _sp
            flags = getattr(_sp, 'CREATE_NO_WINDOW', 0)
            proc = _sp.run(['netsh', 'wlan', 'show', 'interfaces'],
                           capture_output=True, timeout=3, creationflags=flags)
            raw = proc.stdout or b''
        except Exception:
            return ''
        text = ''
        for enc in ('utf-8', 'mbcs', 'gbk'):
            try:
                text = raw.decode(enc)
                break
            except Exception:
                continue
        if not text:
            return ''
        for line in text.splitlines():
            m = _re.match(r'^\s*SSID\s*:\s*(.+?)\s*$', line)
            if m:
                ssid = automation.normalize_ssid(m.group(1))
                if ssid:
                    return ssid
        return ''

    def _fire_environment_wifi(self, trigger: str, ssid: str) -> None:
        try:
            res = self.run_automations(trigger, wait=False, ssid=ssid)
            if res.get('configured'):
                self.note('环境变化：%s「%s」→ 执行 %d 条自动化'
                          % (automation.TRIGGER_LABELS.get(trigger, trigger), ssid,
                             int(res.get('configured') or 0)))
        except Exception as exc:
            self._note_once('环境自动化（WiFi「%s」）执行失败：%s' % (ssid, exc))

    def _environment_tick(self) -> None:
        """环境自动化：检测 WiFi 连接/断开变化并触发对应规则。

        ★ 2.53 用户：环境自动化是「当环境发生特定变化自动化执行某些行为」，
        例如接入 A 家 WiFi 自动加入私域 A、接入 B 家 WiFi 自动加入私域 B。
        没有配置 WiFi 规则时完全不调 netsh，零开销。
        """
        rules = automation.normalize_rules(getattr(self.config, 'automations', None) or [])
        wifi_rules = [r for r in rules if r.get('enabled')
                      and r.get('kind') == automation.KIND_ENVIRONMENT
                      and r.get('trigger') in (automation.TRIGGER_WIFI_CONNECTED,
                                               automation.TRIGGER_WIFI_DISCONNECTED)]
        if not wifi_rules:
            self._env_wifi_last = None
            return
        now = time.monotonic()
        if now - float(getattr(self, '_env_wifi_poll_at', 0.0) or 0.0) < ENV_WIFI_POLL_INTERVAL_S:
            return
        self._env_wifi_poll_at = now
        ssid = self._current_wifi_ssid()
        if self._env_wifi_last is None:
            # 首次观察：把“当前已连着的 WiFi”当成一次连接事件，配置规则后立刻生效。
            self._env_wifi_last = ''
        old = str(self._env_wifi_last or '')
        if ssid == old:
            return
        self._env_wifi_last = ssid
        if old:
            self._fire_environment_wifi(automation.TRIGGER_WIFI_DISCONNECTED, old)
        if ssid:
            self._fire_environment_wifi(automation.TRIGGER_WIFI_CONNECTED, ssid)


    DROPPED_TTL = 120.0
    ORPHAN_GRACE_S = 180.0
    ORPHAN_SWEEP_INTERVAL_S = 30.0
    AUTO_ROUTE_SWEEP_INTERVAL_S = 2.0
    def _sweep_orphan_routes(self) -> None:
        """清掉"整条路由都是在说一台这台电脑从来没见过的设备"的路由。

        ★ 2026-10-19（用户连着两次反馈）：他在面板上看到一堆 `preview-…`「不在线 / 不可达」
          的节点和红线 —— 那是我为了改功能在同一台电脑上起的**临时测试节点**留下的路由。
          路由表是全网共享的（任何面板都能改，见 set_routes），被合进某台机器的内存表之后
          就**再没人清**：它们的作者早就不在了，而两台机器还会互相把这张表推来推去，
          于是删掉几秒后又回来（实测：本机删掉 8 条，另一台电脑还留着 7 条；只删一边没用）。

        判据刻意选得**保守**，正常路由（对方只是关机了）不受任何影响：
          · 注册表里的条目在本进程内**不会被删**（掉线只是把 online 置成 False），所以
            "注册表里查不到"就等于"这台电脑从头到尾没见过这台设备"；
          · 只要作者、或任意一端是本机自己 / 广播星号 / 注册表里认识的设备，就不算孤儿；
          · 还有 ORPHAN_GRACE_S 宽限。
        清掉时带上 drop 名单，对端在 TTL 内再推同样的 id 也会被挡住（不会来回打架）。
        """
        try:
            alive = {str(r.get("id") or "") for r in self.routes if str(r.get("id") or "")}
            for rid in list(self._route_first_seen):
                if rid not in alive:
                    self._route_first_seen.pop(rid, None)
            now = time.monotonic()
            orphans: list[str] = []
            for rule in self.routes:
                rid = str(rule.get("id") or "")
                if not rid:
                    continue
                first = self._route_first_seen.setdefault(rid, now)
                if now - first < self.ORPHAN_GRACE_S:
                    continue
                if self._route_is_orphan(rule):
                    orphans.append(rid)
            if not orphans:
                return
            gone = set(orphans)
            self.set_routes([r for r in self.routes if str(r.get("id") or "") not in gone],
                            drop=orphans)
            self._note_once("清掉了 %d 条「整条路由都是没见过的设备」的残留路由"
                            "（多半是别人测试留下的）" % len(orphans))
        except Exception as exc:
            self._note_once("孤儿路由清扫出错（已忽略）：%s" % exc)

    def _route_is_orphan(self, rule: dict[str, Any]) -> bool:
        '''这条路由说的设备（作者 + 两端），这台电脑是不是**一个都没见过**？'''

        tokens = [str(t) for t in rule.get('from') or []] + [str(t) for t in rule.get('to') or []]
        try:
            for token in tokens:
                if not token or token == '*':
                    continue
                if is_self_token(token, self.node_id, self.name):
                    return False
                if self.registry.get(token) is not None:
                    return False
                if self.registry.ever_seen(token):
                    return False
        except Exception:
            return False
        return True

    def _route_has_traffic(self, rid: str) -> bool:
        '''这条路由现在有没有音频在流（判断 no_data 用）。

        "静音"也算有流：只要收/发两端还在出包，`last_packet` 就一直在刷新，
        和"用户把音量拖到 0"无关 —— 这正是为什么不能用峰值判断。
        '''
        rid = str(rid or '')
        if not rid:
            return False
        try:
            for item in self.receiver.stats().get('streams') or []:
                ids = {p for p in str(item.get('route_id') or '').split(',') if p}
                if rid in ids and float(item.get('age_s') or 999.0) < NO_DATA_WARN_S:
                    return True
            for item in self.sender.stats() or []:
                if str(item.get('route_id') or '') == rid and bool(item.get('sending')):
                    return True
        except Exception:
            return False
        return False

    def _canonical_peer_id(self, peer: Any) -> str:
        '''对端的"归一后 identity"：优先 device_id，老端没有就退回 node_id。

        ★ 2026-11-04（v2.26 第 1 条）：路由里可能写着手机**旧身份**（b1fbc20c / 5e65addb），
          而列表里那台手机只报 e9b8cc51。只要注册表能按旧 id 精确命中（aliasIds），
          就说明它是同一台设备的旧身份，可以安全改写。
        '''
        if peer is None:
            return ''
        return str(getattr(peer, 'device_id', '') or getattr(peer, 'node_id', '') or '')

    def normalize_route_identities(self) -> dict[str, Any]:
        '''把路由里能**精确解析**到的旧 id 改写成对端归一后的 device_id。

        ★ 2026-11-04（v2.26 第 1 条）用户诊断包：
          id=68c622a3 / id=4eecefd4 两条路由仍指向 b1fbc20c、5e65addb —— 这两条是
          同一台手机（e9b8cc51，host 192.168.0.100）的旧身份。关系图上一轮已经不再画
          它们，但监控页/路由表还在，并且两条都只会空转。根因是**路由 token 没跟随
          identity 合并改写**，解析虽然靠 aliasIds 命中，但界面仍拿旧 id 显示。

        这里只在**强证据**下改写：`registry.get(token)` 是精确命中（node_id / device_id /
        aliasIds），不是名称模糊匹配。命中后：
          · 把 token 改成对端的 device_id（老端没有 device_id 就用 node_id）；
          · 改写后如果两条本地路由变得完全一样（from/to/增益/采集/输出都相同），
            只保留第一条，其余记进 `identity_rewrites` —— 否则同一台手机会收到两份声音；
          · 改写前备份 config.json，改写只落盘**本机自己的**路由，不碰对端推送的。

        无强证据（解析不到）的 token 原样保留，继续由 `_refresh_route_staleness`
        标 missing，交给用户在监控页一键清理。
        '''
        changes: list[dict[str, Any]] = []
        merged: list[dict[str, Any]] = []
        with self._routes_lock:
            for rule in list(self.routes):
                # 只改**本机自己的**路由。对端推送的路由每一轮都可能被重新下发，
                # 在这里改它只会打日志、下一轮又变回去；显示层用 identity 归一即可。
                if str(rule.get('origin') or '') not in ('', self.node_id):
                    continue
                for key in ('from', 'to'):
                    tokens = rule.get(key)
                    if not isinstance(tokens, (list, tuple)):
                        continue
                    new_tokens = list(tokens)
                    for index, raw in enumerate(list(tokens)):
                        token = str(raw or '').strip()
                        if not token or token == '*' or is_self_token(token, self.node_id, self.name):
                            continue
                        peer = self.registry.get(token)
                        canonical = self._canonical_peer_id(peer)
                        if not canonical or canonical.lower() == token.lower():
                            continue
                        new_tokens[index] = canonical
                        changes.append({
                            'route_id': str(rule.get('id') or ''),
                            'field': key,
                            'old': token,
                            'new': canonical,
                            'peer': str(getattr(peer, 'node_id', '') or ''),
                            'name': str(getattr(peer, 'name', '') or ''),
                            'host': str(getattr(peer, 'host', '') or ''),
                        })
                    if new_tokens != list(tokens):
                        rule[key] = new_tokens
            if not changes:
                self._identity_rewrites = list(getattr(self, '_identity_rewrites', []))[-32:]
                return {'ok': True, 'changed': 0, 'changes': []}
            # 改写后可能产生"同一对端、同一源/输出"的重复路由。只对**本机自己的**路由去重，
            # 对端推送的路由不删（下一次推送会自己修正）。
            seen: dict[tuple[Any, ...], str] = {}
            for rule in list(self.routes):
                if str(rule.get('origin') or '') not in ('', self.node_id):
                    continue
                signature = self._route_identity_signature(rule)
                rid = str(rule.get('id') or '')
                if signature not in seen:
                    seen[signature] = rid
                    continue
                self.routes.remove(rule)
                merged.append({'route_id': rid, 'kept': seen[signature], 'reason': '旧身份改写后与已有路由完全相同'})
        self.config.routes = [r for r in self.routes
                              if str(r.get('origin') or '') in ('', self.node_id)]
        self._persist_identity_rewrites()
        log = list(getattr(self, '_identity_rewrites', []))[-32:] + changes + merged
        self._identity_rewrites = log[-64:]
        self.note('路由身份归一：改写 %d 处旧 id，合并 %d 条重复路由（已备份 config.json）'
                  % (len(changes), len(merged)))
        return {'ok': True, 'changed': len(changes), 'merged': len(merged),
                'changes': changes, 'merged_routes': merged}

    def repair_route_identity(self, route_id: str, target_id: str = '') -> dict[str, Any]:
        '''一键把一条失效路由的旧 id 改成当前对端的 device_id。

        自动改写只在**精确命中**（aliasIds / device_id）时发生；如果旧 id 在本次进程里
        已经解析不到（例如手机重装后换了 node_id，旧 alias 没有持久化），监控页会给
        一个"一键修复"按钮。点它 = 用户确认"就是这台"，属于人工强证据，允许改写。
        没传 target_id 时只在"当前恰好只有一台在线对端"时猜它，绝不批量乱改。
        '''
        with self._routes_lock:
            rule = next((r for r in self.routes
                         if str(r.get('id') or '') == str(route_id or '')), None)
            if rule is None:
                return {'ok': False, 'error': '找不到这条路由（可能已被清理）'}
            peer = self.registry.get(target_id) if target_id else None
            if peer is None:
                candidates = [p for p in self.registry.all()
                              if getattr(p, 'online', False) and not getattr(p, 'manual', False)]
                unique = {self._canonical_peer_id(p): p for p in candidates}
                if len(unique) != 1:
                    return {'ok': False,
                            'error': '当前有 %d 台在线对端，无法确定改指向哪一台；请先连上目标设备' % len(unique)}
                peer = next(iter(unique.values()))
            canonical = self._canonical_peer_id(peer)
            if not canonical:
                return {'ok': False, 'error': '目标设备没有可用的 identity'}
            changed = 0
            for key in ('from', 'to'):
                tokens = list(rule.get(key) or [])
                for index, raw in enumerate(tokens):
                    token = str(raw or '').strip()
                    if not token or token == '*' or is_self_token(token, self.node_id, self.name):
                        continue
                    if self.registry.get(token) is not None:
                        continue
                    tokens[index] = canonical
                    changed += 1
                if tokens:
                    rule[key] = tokens
            if not changed:
                return {'ok': False, 'error': '这条路由没有需要修复的旧 id'}
        self._identity_rewrites = list(getattr(self, '_identity_rewrites', []))[-63:] + [{
            'route_id': str(route_id), 'field': 'manual-repair',
            'old': '旧身份', 'new': canonical,
            'name': str(getattr(peer, 'name', '') or ''),
            'host': str(getattr(peer, 'host', '') or ''),
        }]
        self._persist_identity_rewrites()
        # 改写后可能又出现重复路由，交给同一套归一去重（不会产生新的自动改写，除非还能命中）。
        self.normalize_route_identities()
        self.note('已按你的确认把路由 %s 改指向「%s」（%s），配置已备份'
                  % (str(route_id)[:8], getattr(peer, 'name', '') or '?', canonical))
        return {'ok': True, 'target': canonical, 'name': str(getattr(peer, 'name', '') or ''), 'changed': changed}

    def _route_identity_signature(self, rule: dict[str, Any]) -> tuple[Any, ...]:
        '''判断两条路由是不是"同一条"（忽略 id / 归属 / 创建时间等身份字段）。'''

        def items(value: Any) -> tuple[str, ...]:
            if isinstance(value, (list, tuple)):
                return tuple(str(x or '') for x in value)
            return (str(value or ''),)

        return (items(rule.get('from')), items(rule.get('to')),
                round(float(rule.get('gain', 1.0) or 0.0), 3),
                bool(rule.get('mute', False)),
                str(rule.get('source_device') or ''),
                str(rule.get('sink_device') or ''),
                str(rule.get('codec') or ''))

    def _persist_identity_rewrites(self) -> None:
        '''改写路由前先备份 config.json，再只保存本机自己的路由。'''

        try:
            from .config import _backup_before_migration, config_path

            path = config_path()
            if path.is_file():
                _backup_before_migration(path)
        except Exception as exc:
            # 不吞异常：备份失败就不落盘（内存里的改写仍然有效，下次启动旧 id 还会再来）。
            self.note('身份归一：改写前备份 config.json 失败，本次不改写配置文件：%s' % exc)
            return
        try:
            self.config.routes = [r for r in self.routes
                                  if str(r.get('origin') or '') in ('', self.node_id)]
            self.config.save()
        except OSError as exc:
            self.note('身份归一：保存 config.json 失败（路由已在内存中生效）：%s' % exc)

    def _refresh_route_staleness(self) -> None:
        '''给每条路由判三态（只影响界面，不删配置）。

        ★ 2026-11-04（第 1 条回退）：上一版把"端点当前一个都不在线"一律当 stale，
          结果把**真设备只是关机/换网/暂时没数据**的活路由也画成了虚线 ——
          用户现场看到的"虚线节点反而更多"就是这个判定过宽。
        现在分三种，含义严格区分：
          · `ok`       —— 两端在线，而且这条路由现在有音频在流；
          · `no_data`  —— 两端在线，但这条流暂时没数据：**保持实线**，只标注；
          · `offline`  —— 对端是**见过面的真设备**，只是现在不在线：实线 + 离线标注，
                          **不算失效**（它随时会回来，删了就是丢用户配置）；
          · `missing`  —— 对端身份**从来没在这台电脑上出现过**（旧 id / 脏配置 / 重装换了 id），
                          连续 60 秒都解析不到 → 才画虚线，才进「清理失效路由」。
        判定只看"身份是否真的不存在"，不看"现在有没有声音"——后者是 `no_data`。
        '''

        now = time.monotonic()
        stale = set()
        missing_s = {}
        states = {}
        try:
            for rule in list(self.routes):
                rid = str(rule.get('id') or '')
                if not rid:
                    continue
                tokens = [str(t) for t in rule.get('from') or []] + [str(t) for t in rule.get('to') or []]
                unknown = False
                offline = False
                remote = 0
                for token in tokens:
                    if not token or token == '*':
                        continue
                    if is_self_token(token, self.node_id, self.name):
                        # 本机不是"对端"：它永远在线，不能拿来掩盖对端掉线这件事。
                        continue
                    if self._is_manual_peer(token):
                        # 用户手写的地址：本机配置的一部分，不能因为"没看到信标"就当不存在。
                        remote += 1
                        continue
                    remote += 1
                    peer = self.registry.resolve(token)
                    if peer is not None:
                        if not (peer.online or peer.local):
                            offline = True
                        continue
                    if self.registry.ever_seen(token):
                        offline = True
                    else:
                        unknown = True
                if unknown:
                    since = self._unknown_route_since.setdefault(rid, now)
                    age = now - since
                    if age >= ROUTE_STALE_AFTER_S:
                        stale.add(rid)
                        missing_s[rid] = round(age, 1)
                        states[rid] = 'missing'
                    else:
                        # 刚消失不到 60 秒：先按"等待对端"处理，**不**画虚线。
                        states[rid] = 'offline'
                    continue
                self._unknown_route_since.pop(rid, None)
                if offline:
                    states[rid] = 'offline'
                elif not remote:
                    # 只有本机 / 占位符的路由：没有对端可判，按"暂时没数据"呈现。
                    states[rid] = 'no_data'
                else:
                    states[rid] = 'ok' if self._route_has_traffic(rid) else 'no_data'
        except Exception:
            return
        live_ids = {str(r.get('id') or '') for r in self.routes}
        for rid in list(self._unknown_route_since):
            if rid not in live_ids:
                self._unknown_route_since.pop(rid, None)
        self._stale_route_ids = stale
        self._stale_route_missing_s = missing_s
        self._route_states = states

    def purge_stale_routes(self) -> dict[str, Any]:
        '''一键清掉**已经标失效**的路由（界面「清理失效路由」按钮）。

        为什么只删 stale：真实设备只是关机/换网时，路由先标失效（图上消失、配置仍在）；
        用户确认"这些设备我确实不再用了"才点这个按钮，删掉的就是这些条目，
        并记进删除名单挡住对端再推回来。**不会**碰任何当前在线的路由。
        '''

        stale = sorted(self._stale_route_ids)
        if not stale:
            return {'ok': True, 'removed': [], 'count': 0}
        gone = set(stale)
        self.set_routes([r for r in self.routes if str(r.get('id') or '') not in gone], drop=stale)
        self._stale_route_ids = set()
        self._stale_route_missing_s = {}
        self.note('已清理 %d 条失效路由（端点长时间不存在）' % len(stale))
        return {'ok': True, 'removed': stale, 'count': len(stale)}

    def _purge_dropped(self) -> None:
        self._route_service.purge_dropped()

    def _canonical_route_token(self, token: str) -> str:
        return self._route_service.canonical_route_token(token)

    def _route_equivalence_key(self, rule: dict[str, Any]) -> tuple:
        return self._route_service.route_equivalence_key(rule)

    def _dedupe_routes(self, table: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return self._route_service.dedupe_routes(table)

    def set_routes(
        self,
        routes: list[dict[str, Any]],
        persist: bool = True,
        author_id: str | None = None,
        author_name: str = "",
        drop: Iterable[str] = (),
        strict: bool = False,
    ) -> list[dict[str, Any]]:
        return self._route_service.set_routes(
            routes, persist=persist, author_id=author_id,
            author_name=author_name, drop=drop, strict=strict)

    def _is_manual_peer(self, token: str) -> bool:
        text = str(token or '').strip().lower()
        if not text:
            return False
        for item in getattr(self.config, 'manual_peers', None) or []:
            if isinstance(item, dict):
                keys = item.get('node_id'), item.get('name'), item.get('host')
                if any((str(k or '').strip().lower() == text for k in keys)):
                    return True
        return False









    def local_routes(self) -> list[dict[str, Any]]:
        """The routes this node's own user created (what the panel edits)."""
        return self._route_service.local_routes()


    # ★ 第 5 阶段：路由推送/拉取/连接查询保留原入口，转发到 RouteService。
    def _apply_pushed_routes(self) -> None:
        self._route_service.apply_pushed_routes()

    def _pull_peer_routes(self) -> None:
        self._route_service.pull_peer_routes()

    def _pull_peer_routes_sync(self) -> None:
        self._route_service.pull_peer_routes_sync()

    def route_epoch(self) -> int:
        return self._route_service.route_epoch_value()

    def _link_routes(self) -> list[dict[str, Any]]:
        return self._route_service.link_routes()

    def _normalize_route(self, raw: dict[str, Any], author_id: str='', author_name: str='') -> dict[str, Any]:
        return normalize_route(raw, author_id=author_id, author_name=author_name,
                               node_id=self.node_id, default_codec=self.config.codec)


    def _is_origin_for(self, rule: dict[str, Any]) -> bool:
        if rule.get("kind") == "listen":
            return False  # a listener is never a source, whatever its `from` says
        from_tokens = rule["from"]
        if any(is_self_token(t, self.node_id, self.name) for t in from_tokens):
            return True
        # "*" (or a peer listing us) makes us a candidate origin, but only one node
        # may capture a given source, or the same sound would be sent twice. The
        # rule is deterministic and needs no negotiation: this node does it if it
        # sorts first among the matching nodes (our own id always sorts first,
        # because it is compared against itself).
        if "*" in from_tokens:
            candidates = sorted(self._matching_nodes(from_tokens), key=lambda p: p.node_id)
            if not candidates:
                return True
            return candidates[0].node_id == self.node_id
        return False

    def _self_peer(self) -> PeerEndpoints:
        peer = self.registry.get(self.node_id)
        if peer is None:
            peer = PeerEndpoints(
                node_id=self.node_id,
                name=self.name,
                host="127.0.0.1",
                audio_port=self.config.audio_port,
                web_port=self.config.web_port,
                local=True,
                manual=True,
            )
        return peer

    def _live_alias(self, peer: PeerEndpoints) -> PeerEndpoints | None:
        '''同 IP 上还有另一条在线的记录吗？（重复身份时优先用它，第 2 条）'''

        try:
            peers = self.registry.all(include_local=False)
        except Exception:
            return
        for other in peers:
            if not other.online or other.local:
                continue
            if not peer.host:
                continue
            if not other.host == peer.host:
                continue
            return other

    def _matching_nodes(self, tokens: list[str]) -> list[PeerEndpoints]:
        nodes = []
        seen = set()
        for token in tokens:
            if token in ('*', ''):
                for peer in [self._self_peer()] + self.registry.all(include_local=True):
                    if not peer.online:
                        continue
                    if peer.node_id not in seen:
                        seen.add(peer.node_id)
                        nodes.append(peer)
                continue
            peer = self.registry.resolve(token)
            if peer is not None and not peer.online and not peer.manual:
                peer = self._live_alias(peer) or peer
            if peer is not None:
                if peer.node_id not in seen:
                    seen.add(peer.node_id)
                    nodes.append(peer)
                    continue
            if not is_self_token(token, self.node_id, self.name):
                continue
            local = self._self_peer()
            if local.node_id in seen:
                continue
            seen.add(local.node_id)
            nodes.append(local)
            continue
        return nodes

    def _send_target_port(self, rule: dict[str, Any], target: PeerEndpoints) -> int:
        """这条规则应该发到对端的哪个端口。

        ★ 2.42.2（第 2 条）：广播 → `broadcast_port`；点对点 → `audio_port`。
        广播对端没公布广播口（老版本）时返回 0 —— 绝不回落到 audio_port，
        否则两条通道又混在同一个端口上，端口隔离就失效了。
        """
        if rule.get('kind') == 'zone_broadcast' and self._zone_mode() == 'private':
            # ★ 2.54：私域声音只走私域专用端口（服务端协商/用户指定），不再走 47832 广播口。
            return int(getattr(self.config, 'zone_port', 0) or 0)
        if rule.get('kind') in ('broadcast', 'zone_broadcast'):
            return int(getattr(target, 'broadcast_port', 0) or 0)
        return int(getattr(target, 'audio_port', 0) or 0)

    def _legacy_broadcast_peers(self) -> list[dict[str, Any]]:
        """在线、但信标里没有广播端口（2.42.1 及更早）的对端。

        ★ 2.42.3（第 1 条）：新旧混装时本机不向它们发广播（端口隔离优先），
        但**绝不能默默静音** —— 面板要把名字和原因逐台写出来，用户才知道该升级谁。
        """
        out: list[dict[str, Any]] = []
        try:
            nodes = self._matching_nodes(['*'])
        except Exception:
            return out
        for peer in nodes:
            if peer.node_id == self.node_id:
                continue
            if not bool(getattr(peer, 'online', True)):
                continue
            if int(getattr(peer, 'broadcast_port', 0) or 0) > 0:
                continue
            out.append({
                'node_id': peer.node_id,
                'name': peer.name,
                'host': peer.host,
                'text': ('「%s」是旧版本（信标里没有广播端口），这次收不到广播；'
                         '把对端升级到 2.42.2 及以上后自动改走 47832。' % peer.name),
            })
        return out

    # ─────────────────────── 2.46.4 点对点链路偏好 ───────────────────────

    def link_preference(self) -> str:
        """auto / wired / wireless。认不出 = auto。"""
        value = str(getattr(self.config, 'link_preference', 'auto') or 'auto').strip().lower()
        return value if value in ('auto', 'wired', 'wireless') else 'auto'

    def set_link_preference(self, value: Any, *, persist: bool = True) -> str:
        """切换点对点链路偏好：自动 / 有线优先 / Wi-Fi 优先。

        只影响"选哪条网卡的地址"，不改音频参数。auto = 有网线或 USB 网络共享时
        优先走有线；找不到有线才退回 Wi-Fi。
        """
        pref = str(value or 'auto').strip().lower()
        if pref not in ('auto', 'wired', 'wireless'):
            pref = 'auto'
        self.config.link_preference = pref
        if persist:
            try:
                self.config.save(strict=True)
            except OSError as exc:
                self.note('保存链路偏好失败（本次仍生效）：%s' % exc)
        try:
            self.registry.set_link_preference(pref)
        except Exception:
            pass
        label = {'auto': '自动', 'wired': '有线优先', 'wireless': 'Wi-Fi 优先'}[pref]
        self.note('点对点链路设为：%s' % label)
        return pref

    # ─────────────────────── 2.46.5 USB 自动触发（可选） ───────────────────────

    def usb_auto_enabled(self) -> bool:
        return bool(getattr(self.config, 'usb_auto', False))

    def usb_tether_enabled(self) -> bool:
        """是否允许自动开启 USB 网络共享（默认关：开了可能改整机默认路由 → 游戏掉线）。"""
        return bool(getattr(self.config, 'usb_tether', False))

    def usb_auto_state(self) -> dict[str, Any]:
        bridge = self._usb_bridge
        return {
            'enabled': self.usb_auto_enabled(),
            'tether': self.usb_tether_enabled(),
            'adb': str(getattr(bridge, 'adb', '') or usb_auto.find_adb()),
            'running': bool(bridge is not None and bridge.is_alive()
                            and bridge.enabled()),
            'error': str(getattr(bridge, 'last_error', '') or ''),
        }

    def set_usb_tether(self, value: Any, *, persist: bool = True) -> bool:
        """打开/关闭「允许自动开启 USB 网络共享」（默认关）。"""
        on = usb_auto.as_bool(value)
        self.config.usb_tether = on
        if persist:
            try:
                self.config.save(strict=True)
            except OSError as exc:
                self.note('保存 USB 网络共享开关失败（本次仍生效）：%s' % exc)
        self.note('已允许自动开启 USB 网络共享（会改变整机上网路由）' if on
                  else '已关闭自动开启 USB 网络共享（只启动手机 App）')
        return on

    def set_usb_auto(self, value: Any, *, persist: bool = True) -> bool:
        """打开/关闭「插上 USB 自动触发」。

        这不是普通应用能自己开 USB 共享：必须手机已开 USB 调试、电脑端有 adb。
        命令是固定的（启动 App；只有另开了 usb_tether 才尝试 rndis），不执行任何用户输入。
        """
        on = usb_auto.as_bool(value)
        self.config.usb_auto = on
        if persist:
            try:
                self.config.save(strict=True)
            except OSError as exc:
                self.note('保存 USB 自动模式失败（本次仍生效）：%s' % exc)
        if on:
            if not usb_auto.find_adb():
                self.note('USB 自动模式已开启，但本机没找到 adb.exe；'
                          '装 Android SDK Platform-Tools，或把 adb.exe 放到程序目录。')
            self._start_usb_bridge()
        else:
            self._stop_usb_bridge()
            self.note('USB 自动模式已关闭')
        return on

    # ─────────────────────── 2.42.3 三档性能预算 ───────────────────────

    def local_quality(self) -> str:
        """本机此刻的档位：自动模式下是系统判定结果，手动模式下是用户锁定的那档。"""
        if bool(getattr(self.config, 'quality_auto', True)):
            return quality.normalize(getattr(self, '_auto_quality', quality.DEFAULT))
        return quality.normalize(getattr(self.config, 'quality_preset', quality.DEFAULT))

    def _auto_quality_signals(self, now: float) -> dict[str, Any]:
        """自动档要看的现场信号：CPU、对端上报的丢包、本机接收迟到/欠载。

        只读现有计数器，不为了判定去枚举设备或开新端口。
        """
        active = False
        opus = False
        try:
            for session in self.sender.sessions.values():
                if int(getattr(session, 'packets_sent', 0) or 0) <= 0:
                    continue
                active = True
                if int(getattr(session, 'codec', 0) or 0) == proto.CODEC_OPUS:
                    opus = True
        except Exception:
            pass
        in_late = 0.0
        in_underrun = 0.0
        try:
            for stream in (self.receiver.stats().get('streams') or []):
                if bool(stream.get('receiving')):
                    active = True
                in_late = max(in_late, float(stream.get('late_pct') or 0.0))
                in_underrun = max(in_underrun, float(stream.get('underrun_pct') or 0.0))
        except Exception:
            pass
        out_loss = 0.0
        for node_id, report in list(getattr(self, '_peer_rx_report', {}).items()):
            try:
                at = float(report.get('at') or 0.0)
                if now - at > 10.0:
                    continue
                lost = int(report.get('lost') or 0)
                recv = int(report.get('recv') or 0)
                prev = self._auto_peer_prev.get(node_id)
                if prev is not None:
                    d_lost = max(0, lost - prev[1])
                    d_recv = max(0, recv - prev[2])
                    total = d_lost + d_recv
                    if total >= 10:
                        out_loss = max(out_loss, 100.0 * float(d_lost) / float(total))
                self._auto_peer_prev[node_id] = (at, lost, recv)
            except (TypeError, ValueError):
                continue
        try:
            cpu = self._cpu_sampler.sample()
        except Exception:
            cpu = None
        return {
            'active': active,
            'opus': opus,
            'cpu_load': cpu,
            'out_loss_pct': round(out_loss, 2),
            'in_late_pct': round(in_late, 2),
            'in_underrun_pct': round(in_underrun, 2),
        }

    def _auto_quality_tick(self) -> None:
        """自动档的节拍：每 2 秒看一次；升/降档都连续 2 次命中，切档冷却 10 秒。"""
        if not bool(getattr(self.config, 'quality_auto', True)):
            return
        now = time.monotonic()
        if now - self._auto_last_eval < AUTO_QUALITY_EVAL_S:
            return
        self._auto_last_eval = now
        signals = self._auto_quality_signals(now)
        self._auto_signals = signals
        candidate, reason = quality.auto_choice(signals)
        current = quality.normalize(getattr(self, '_auto_quality', quality.DEFAULT))
        # ★ 2.54.13：高音质有"加深缓冲"职责，带滞回，避免 均衡↔高音质 来回抖。
        #   现场日志：接收迟到/欠载 1.3% → 升到高音质；缓冲加深后降到 0.2~1.0% 之间，
        #   又被判"还不够稳"降回均衡；于是每 10~20 秒来回切一次。现在只要接收还有
        #   轻微卡顿（> AUTO_CLEAN）且 CPU/对端丢包都没告警，就继续留在高音质。
        if current == 'high' and candidate == 'balanced':
            try:
                in_bad = max(float(signals.get('in_late_pct') or 0.0),
                             float(signals.get('in_underrun_pct') or 0.0))
                out_loss = float(signals.get('out_loss_pct') or 0.0)
                cpu = signals.get('cpu_load')
                cpu_ok = cpu is None or float(cpu) <= quality.AUTO_CPU_IN_BAD_MAX
            except (TypeError, ValueError):
                in_bad, out_loss, cpu_ok = 0.0, 99.0, False
            if cpu_ok and out_loss <= quality.AUTO_CLEAN and in_bad > quality.AUTO_CLEAN:
                self._auto_candidate = ''
                self._auto_candidate_hits = 0
                self._auto_reason = ('高音质缓冲仍在吸收轻微卡顿（接收 %.1f%%），保持'
                                     % in_bad)
                return
        if candidate == current:
            self._auto_candidate = ''
            self._auto_candidate_hits = 0
            self._auto_reason = reason
            return
        if candidate == self._auto_candidate:
            self._auto_candidate_hits += 1
        else:
            self._auto_candidate = candidate
            self._auto_candidate_hits = 1
        # ★ 2.52.18：升/降都连续 2 次命中（约 4 秒）就切，配合 10 秒冷却。
        need = 2
        if self._auto_candidate_hits < need:
            return
        if now - self._auto_last_switch < AUTO_QUALITY_SWITCH_COOLDOWN_S:
            return
        self._auto_quality = candidate
        self._auto_reason = reason
        self._auto_last_switch = now
        self._auto_candidate = ''
        self._auto_candidate_hits = 0
        self.apply_quality_preset()
        self.note('自动音质：%s → %s（%s）'
                  % (quality.label(current), quality.label(candidate), reason))

    def effective_quality(self) -> str:
        """两端协商后的档位：按**较低**那档生效（谁的性能预算低就听谁的）。

        对端信标里没有 `quality` 键（老版本）= 均衡 —— 老版本的实际听感就是均衡，
        这样既不会把新端无谓降档，也不会假装对方支持高音质。
        """
        eff = self.local_quality()
        try:
            for peer in self._matching_nodes(['*']):
                if peer.node_id == self.node_id:
                    continue
                if not bool(getattr(peer, 'online', True)):
                    continue
                eff = quality.negotiate(eff, getattr(peer, 'quality', ''))
        except Exception:
            pass
        return eff

    def audio_quality_state(self) -> dict[str, Any]:
        """面板/诊断读的档位实况：本机选的、协商生效的、以及实际接到代码里的参数。"""
        auto = bool(getattr(self.config, 'quality_auto', True))
        local = self.local_quality()
        eff = self.effective_quality()
        manual = quality.normalize(getattr(self.config, 'quality_preset', quality.DEFAULT))
        prof = quality.params(eff)
        prof.update({
            'local': local,
            'local_label': quality.label(local),
            # ★ 2.46.13：自动判定是默认；quality_preset 只是高级兜底。
            'auto': auto,
            'manual': manual,
            'manual_label': quality.label(manual),
            'auto_reason': self._auto_reason if auto else '',
            'auto_signals': dict(self._auto_signals) if auto else {},
            'effective': eff,
            'effective_label': quality.label(eff),
            'negotiated': eff != local,
            # 接收端**当前真正在用**的抖动缓冲区间（新流按它建；已在收的流保持当前目标）。
            'receiver_jitter_start_ms': round(float(getattr(self.receiver, 'jitter_start_ms', 0.0)), 1),
            'receiver_jitter_min_ms': round(float(getattr(self.receiver, 'jitter_min_ms', 0.0)), 1),
            'receiver_jitter_max_ms': round(float(getattr(self.receiver, 'jitter_max_ms', 0.0)), 1),
        })
        return prof

    def _sync_quality(self) -> str:
        eff = self.effective_quality()
        prof = quality.profile(eff)
        try:
            self.receiver.set_quality_profile(
                prof['jitter_start_ms'], prof['jitter_min_ms'], prof['jitter_max_ms'])
        except Exception:
            pass
        # 重采样质量只影响**之后新建**的重采样器（切档后重开音源完整生效）。
        try:
            audio_format.set_default_zero_crossings(int(prof['resample_zero_crossings']))
        except Exception:
            pass
        return eff

    def apply_quality_preset(self) -> None:
        """把档位对齐到接收端与信标（发送端在每条会话创建时按对端协商值取参数）。"""
        eff = self._sync_quality()
        beacon = getattr(self, 'beacon', None)
        if beacon is not None:
            try:
                beacon.quality = eff
            except Exception:
                pass

    def set_quality_preset(self, value: Any, *, persist: bool = True) -> str:
        """面板切换档位。传 "auto" 回到自动；其余值写入手动兜底并关掉自动。

        返回真正生效的档位（可能被对端协商拉低）。
        """
        raw = str(value or '').strip().lower()
        if raw == quality.AUTO:
            self.config.quality_auto = True
            self._auto_quality = quality.DEFAULT
            self._auto_reason = "手动切回自动"
            self._auto_candidate = ''
            self._auto_candidate_hits = 0
            name = quality.AUTO
        else:
            name = quality.normalize(raw)
            self.config.quality_auto = False
            self.config.quality_preset = name
        if persist:
            try:
                self.config.save(strict=True)
            except OSError as exc:
                self.note('保存音质档位失败（本次仍生效）：%s' % exc)
        self.apply_quality_preset()
        eff = self.effective_quality()
        self.note('音质档位设为「%s」，协商生效「%s」'
                  % ('自动' if name == quality.AUTO else quality.label(name),
                     quality.label(eff)))
        return eff

    def desired_senders(self) -> list[tuple[str, PeerEndpoints, dict[str, Any]]]:
        '''[(session_key, target_node, rule)] this node should be sending right now.

        The session key is ``<route id>|<target node id>``, *not* just the route id:
        one route may name several 播放在 targets, and each of those needs its own
        stream. Keying only by route id made later targets silently overwrite earlier
        ones, so a multi-target route played on a single speaker.
        '''

        listen_only = (bool(self.config.listen) and not bool(self.config.broadcast)
                       and not self._zone_active())
        # ★ 2.42.3：对端上下线会改变协商结果（取较低档），每轮对齐一次接收端。
        self._sync_quality()
        out = []
        self._senders_blocked = {}
        for rule in self.effective_routes():
            if rule.get('kind') in ('listen', 'zone_listen'):
                continue
            if listen_only and rule.get('kind') == 'broadcast':
                continue
            if rule['mute'] or not self._is_origin_for(rule):
                continue
            # ★ v2.28：同一台设备可能同时以"手动 IP"和"信标发现"两条记录存在，
            #   它们 host/audio_port 完全相同。以前按 node_id 建会话，同一路声音会向
            #   同一个端口发两遍 —— 手机端两条流各自播放，听感就是"嘈杂/回声"。
            #   这里按 (host, audio_port) 去重，真机身份（非 manual）优先。
            seen_endpoints: set[tuple[str, int]] = set()
            for target in sorted(self._matching_nodes(rule['to']),
                                 key=lambda p: (1 if p.manual else 0, str(p.node_id))):
                if target.node_id == self.node_id:
                    continue
                if rule.get('kind') == 'zone_broadcast' and not self._zone_target_is_member(target):
                    continue  # 私域声音只发给同一私域成员，绝不泄漏给局域网其它设备
                # ★ 2.59.23：域内按需下发 —— 只实时发给「出声」(state=2) 的成员；
                #   处于「激活」（不播放）的成员不再持续收每个设备的域音频，省掉无谓网络/解码。
                #   它随时点「出声」后信标 zone_state 变 2，下一轮发送目标表自动恢复。
                if rule.get('kind') == 'zone_broadcast':
                    try:
                        _tstate = int(getattr(target, 'zone_state', 0) or 0)
                    except (TypeError, ValueError):
                        _tstate = 0
                    if _tstate != 2:
                        continue
                # ★ 2.75（用户第 2 条）：开启域/私域的设备不支持点对点与广播（在本机对端列表不可见）；
                #   只有域自己的 zone_broadcast 规则可以发给域成员。
                if rule.get('kind') not in ('zone_broadcast', 'zone_listen') \
                        and self._zone_peer_declares_zone(target):
                    continue
                port = self._send_target_port(rule, target)
                if not port:
                    if rule.get('kind') == 'broadcast' and not any(
                            p.node_id == target.node_id and int(getattr(p, 'broadcast_port', 0) or 0)
                            for p in self._matching_nodes(rule['to'])):
                        key = f'{rule['id']!s}|{target.node_id!s}'
                        self._senders_blocked[key] = {
                            'session_key': key, 'route_id': rule['id'],
                            'node_id': target.node_id, 'name': target.name,
                            'host': target.host, 'old_peer': True,
                            'text': ('「%s」的版本过旧，没有广播端口（47832）→ 这次不给它发广播；'
                                     '请把它的手机端/电脑端升级到支持独立广播端口的版本。'
                                     % target.name)}
                    continue
                endpoint = (str(target.host), int(port))
                if endpoint in seen_endpoints:
                    continue
                seen_endpoints.add(endpoint)
                if self._is_auto_route(rule):
                    if not self.smart_link_allows(target.node_id, target.name):
                        key = f'{rule['id']!s}|{target.node_id!s}'
                        self._senders_blocked[key] = {'session_key': key, 'route_id': rule['id'], 'node_id': target.node_id, 'name': target.name, 'host': target.host, 'smart_blocked': True, 'text': '「%s」想听本机的声音，但它没开「智连」→ 已拦下、不给声音（要放行就在它的卡片上点「智连」）。' % target.name}
                        continue
                silent = self._peer_silent_for(target)
                if silent > PEER_SILENCE_GRACE_S:
                    key = f'{rule['id']!s}|{target.node_id!s}'
                    self._senders_blocked[key] = {'session_key': key, 'route_id': rule['id'], 'node_id': target.node_id, 'name': target.name, 'host': target.host, 'silent_for_s': round(silent, 1), 'text': '已暂停向「%s」发送：这个节点 ID 已经 %.0f 秒没有任何消息。如果这台设备还开着（只是换了 ID 或网络），在设备列表里把它合并/重新选择即可恢复。' % (target.name, silent)}
                    continue
                if rule['sink_device'] and target.sinks:
                    if not any((rule['sink_device'].lower() in (s.get('name') or '').lower() or rule['sink_device'] == s.get('id') for s in target.sinks)):
                        continue
                out.append((f'{rule['id']!s}|{target.node_id!s}', target, rule))
        return out

    def desired_sinks(self) -> dict[str, dict[str, Any]]:
        """{route_id: {"rule":.., "peers":[..]}} for streams to play locally."""
        out: dict[str, dict[str, Any]] = {}
        for rule in self.effective_routes():
            if not any(is_self_token(t, self.node_id, self.name) for t in rule["to"]) and "*" not in rule["to"]:
                continue
            # ★ 2.75（用户第 2 条）：开启域/私域的设备不参与点对点路由；只有同一域规则由域通道接管。
            peers = [p for p in self._matching_nodes(rule["from"])
                     if p.node_id != self.node_id
                     and (rule.get("kind") in ("zone_listen", "zone_broadcast")
                          or not self._zone_peer_declares_zone(p))]
            # ★ 2026-10-16 用户真机反馈第 6 条：「广播模式下。电脑开只听没有声音。」
            #   根因就在这里：这条规则原来是"一个在线的发送方都没有 → 干脆不建播放端"。
            #   频道（from:["*"]）是**广播式**的：收听方根本不需要先认识广播方 ——
            #   谁在发就听谁。原来一旦对方还没被登记成在线设备（手动填的 IP、信标丢了、
            #   路由器做了 AP 隔离），播放端就一个都不建，于是"开着只听、什么都没有"，
            #   而面板上开关是亮着的，用户完全看不出为什么（探针复现：对方标离线后
            #   desired_sinks 变空 → sinks 空 → 到的包只能写 "has no local sink yet"）。
            #   所以只有**具名**规则（from 里没有通配）才要求"至少有一个在线对端"。
            if not peers and "*" not in (rule.get("from") or []):
                continue
            # A route may name the output it wants, but that name was typed on some
            # machine's panel and this table is shared with every node on the LAN. It
            # is a hint, not a requirement: if this machine does not have that device,
            # play on this machine's own default. Requiring a match silenced whole
            # routes on the receiving side whenever the name belonged to the sender.
            local_rule = rule
            wanted = (rule.get("sink_device") or "").strip()
            if wanted and self.devices and not self._has_local_sink(wanted):
                local_rule = dict(rule)
                local_rule["sink_device"] = ""
            entry = out.setdefault(rule["id"], {"rule": local_rule, "peers": []})
            entry["peers"].extend(peers)
        return out

    def _has_local_sink(self, selector: str) -> bool:
        """True when `selector` names an output this machine actually has."""
        low = (selector or "").strip().lower()
        if not low:
            return False
        return any(
            low in (d.name or "").lower() or low == (d.id or "").lower()
            for d in self.devices
            if d.kind == audio_base.KIND_SINK
        )

    def _default_loopback_name(self) -> str:
        """Name of the playback endpoint Windows currently calls the default."""
        for d in self.devices:
            if d.kind == audio_base.KIND_SOURCE and (d.kind_detail or "") == "loopback" and d.is_default:
                return d.name or ""
        return ""

    def _resolved_source_key(self, spec: dict[str, Any]) -> tuple[str, str]:
        """Identity of the device a capture spec will actually open.

        A literal selector is already an identity. "@default" is not: it means
        "whatever Windows currently uses", and that changes while the program runs.
        Folding the resolved name into the key lets the reconciler notice the change
        and rebuild the stream instead of capturing a device nobody plays to.
        """
        key = (str(spec.get("backend")), str(spec.get("device")))
        sources = [str(s).strip() for s in (spec.get("sources") or []) if str(s).strip()]
        if sources:
            # Any change to the mixed inputs must rebuild the stream.
            return (key[0], " + ".join(self._resolved_source_key(self._single_source_spec(s))[1] for s in sources))
        if key[1].strip().lower() in ("", "@default", "default"):
            return (key[0], "@default:" + (self._default_loopback_name() or "?"))
        return key

    def _sink_device_still_valid(self, engine: SinkEngine, rule: dict[str, Any]) -> bool:
        """May a running sink stay on the endpoint it already has?

        The wanted device is recomputed on every reconcile, and a device list refresh
        can reorder two otherwise equal candidates (Windows flips `is_default` when a
        Bluetooth device sleeps). Re-opening the sink each time is heard as constant
        dropouts, so a running sink keeps its endpoint while that endpoint is still a
        sensible place to play.
        """
        selector = (engine.device_selector or "").strip()
        if not selector:
            return False
        wanted = (rule.get("sink_device") or "").strip()
        if wanted and not self._same_endpoint(selector, wanted):
            return False  # the route now asks for a specific device
        outputs = [d for d in self.devices if d.kind == audio_base.KIND_SINK]
        if outputs and not any(
            self._same_endpoint(selector, d.name) or selector.lower() == (d.id or "").lower() for d in outputs
        ):
            return False  # the device is gone (unplugged, disabled)
        return True

    def channel_routes(self) -> list[dict[str, Any]]:
        """The LAN "radio channel": one station transmits, anyone can tune in.

        `broadcast` sends this machine's sound to every node on the network.
        `listen` plays everything that arrives on the channel, and a listening node
        sends nothing at all - that is what makes the channel loop-free by
        construction, exactly like a radio receiver never feeding back into the
        transmitter. Both together is a conference, and is allowed; it echoes only if
        the same sound device is captured and played, which is the operator's call.
        """
        out: list[dict[str, Any]] = []
        # ★ 2026-12-20「私域」：同时收听 + 发声（全双工会议）。
        #   复用频道广播的 47832 端口与收发链路，但和电台「收听/广播」互斥开关解耦：
        #   私域激活时只生成私域的两条规则；退出私域后恢复原来的电台规则。
        if self._zone_active():
            # ★ 2.54.1：本机播放增益 × 频道增益；激活（戴耳机）却没检测到耳机时静音，
            #   必须点「出声」才用扬声器外放（或接上耳机自动恢复播放）。
            try:
                local_gain = float(getattr(self.config, "zone_local_gain", 1.0))
            except (TypeError, ValueError):
                local_gain = 1.0
            local_gain = max(0.0, min(2.0, local_gain))
            out.append({
                "id": CHANNEL_ROUTE_ID, "from": ["*"], "to": [self.node_id],
                "gain": float(self.config.channel_gain) * local_gain,
                "mute": bool(self._zone_listen_muted()),
                "codec": self.config.codec, "source_device": "", "sink_device": "",
                "label": "域收听", "origin": self.node_id, "kind": "zone_listen",
            })
            out.append({
                "id": CHANNEL_ROUTE_ID, "from": [self.node_id], "to": ["*"],
                "gain": 1.0, "mute": False,
                "codec": self.config.codec, "source_device": "", "sink_device": "",
                "label": "私域发声", "origin": self.node_id, "kind": "zone_broadcast",
            })
            return out
        if self.config.listen:
            out.append({
                "id": CHANNEL_ROUTE_ID, "from": ["*"], "to": [self.node_id],
                "gain": float(self.config.channel_gain), "mute": False,
                "codec": self.config.codec, "source_device": "", "sink_device": "",
                "label": "频道收听", "origin": self.node_id, "kind": "listen",
            })
        if self.config.broadcast and self._broadcast_sources():
            # ★ 2.42.2（第 1 条）：没选音源就不生成广播规则 —— 一条流都不建。
            #   以前只看 `config.broadcast`，空清单照样生成规则，`_source_spec_for`
            #   再回落到桌面混音，于是"一个音源都没选却把桌面广播出去了"。
            out.append({
                "id": CHANNEL_ROUTE_ID, "from": [self.node_id], "to": ["*"],
                "gain": 1.0, "mute": False,
                "codec": self.config.codec, "source_device": "", "sink_device": "",
                "label": "频道广播", "origin": self.node_id, "kind": "broadcast",
            })
        return out







    @classmethod
    def _zone_peer_mode(cls, peer: Any) -> str:
        """对端的域模式：""（未开域/状态不完整）/ "public" / "private"。"""
        if not cls._zone_peer_enabled(peer):
            return ""
        mode = str(getattr(peer, "zone_mode", "") or "").strip().lower()
        if mode in ("public", "private"):
            return mode
        server = bool(getattr(peer, "zone_server", False))
        master = str(getattr(peer, "zone_master", "") or "").strip()
        return "private" if (server or master) else ""

    @classmethod
    def _zone_peer_declares_zone(cls, peer: Any) -> bool:
        """对端是否打开了域（公域或私域）。未打开的设备不进任何域、不被标记。"""
        return cls._zone_peer_enabled(peer)

    @classmethod
    def _zone_row_mode(cls, row: dict[str, Any]) -> str:
        if not row or not row.get("zone_on") or int(row.get("zone_state") or 0) <= 0:
            return ""
        mode = str(row.get("zone_mode") or "").strip().lower()
        if mode in ("public", "private"):
            return mode
        return "private" if (row.get("zone_server") or row.get("zone_master")) else ""

    def _zone_headphones_connected(self) -> bool:
        """★ 2.54.1：本机默认输出是不是耳机/耳麦（决定「激活（戴耳机）」要不要播放）。

        用户反馈：没有点「出声」却直接收到并播放了声音 ——
        激活（默认）本意是戴耳机的设备全双工收听；电脑默认输出是扬声器时原来照样外放。
        现在：激活且没检测到耳机 → 静音不播放（点「出声」才用扬声器外放；接耳机后自动恢复）。
        """
        override = getattr(self, "_zone_headphone_provider", None)
        if callable(override):
            try:
                return bool(override())
            except Exception:
                return False
        if self.simulate:
            return False
        name = ""
        try:
            spec = self.default_sink_spec()
            name = str(spec.get("device") or "").strip()
        except Exception:
            name = ""
        if not name or name.lower() in ("@default", "default", "null"):
            try:
                name = str(self._default_render_name() or "").strip()
            except Exception:
                name = ""
        keywords = ("耳机", "耳麦", "耳塞", "headphone", "headset", "earphone",
                    "earbud", "airpods", "buds", "in-ear")
        devices: list[Any] = []
        try:
            devices = list(getattr(self, "devices", []) or [])
        except Exception:
            devices = []
        matched = None
        for item in devices:
            try:
                if str(getattr(item, "kind", "")) != "sink":
                    continue
                iname = str(getattr(item, "name", "") or "")
                if not iname:
                    continue
                if name and iname == name:
                    matched = item
                    break
                if not name and bool(getattr(item, "is_default", False)):
                    matched = item
                    break
            except Exception:
                continue
        if matched is not None:
            extra = getattr(matched, "extra", None) or {}
            try:
                ff = int(extra.get("form_factor", -1))
            except Exception:
                ff = -1
            if ff in (3, 5):
                return True
            if ff == 1:
                return False
            iname = str(getattr(matched, "name", "") or "").lower()
            return any(k in iname for k in keywords)
        return any(k in name.lower() for k in keywords)

    def _zone_listen_muted(self) -> bool:
        """★ 2.54.1/2.54.2：只有点过「出声」(state=2) 本机才播放域声音。

        用户口径：「依据设定应该是手机出声，电脑不出声」——激活（没点出声）只加入域
        （收发本机媒体声），本机一律不播放；即使默认输出恰好是已连接的耳机也不放行，
        避免手机已「出声」时电脑又把同一路声音播出来。
        """
        if not self._zone_active():
            return False
        # ★ 2.76 / 2.59.21：如果「声音总控」已经把域接收作为音源接到具体输出设备，
        #   本机默认域播放端静音（由 MultiOut 按矩阵送到指定设备），避免两路叠音；
        #   但只有那条输出路线路真的在运行时才静音 —— 设备没打开/打开失败时回落默认
        #   域播放端，绝不能出现「界面显示正在出声、两边都没有声音」。
        if self._multi_zone_source_configured() and self._multi_out_zone_route_running():
            return True
        return int(getattr(self.config, "zone_state", 0) or 0) != 2

    def _multi_out_zone_route_running(self) -> bool:
        """★ 2.59.21：声音总控里是否真有一条运行中的本地输出在播放「域接收」音源。"""
        multi = getattr(self, "multi_out", None)
        if multi is None:
            return False
        try:
            stats = multi.stats() or {}
        except Exception:
            return False
        for dev in stats.get("devices") or []:
            if not isinstance(dev, dict) or not dev.get("running"):
                continue
            if str(dev.get("device") or dev.get("name") or "").strip() == "@zone":
                continue
            for src in dev.get("sources") or []:
                if (isinstance(src, dict)
                        and str(src.get("kind") or "").strip().lower() == "zone"):
                    return True
        return False

    def _zone_pending_volume(self, node_id: str) -> float | None:
        """★ 2.54.3：刚发给对端的音量（等对端信标 zone_vol 确认；8 秒后过期）。"""
        key = str(node_id or "")
        if not key:
            return None
        item = self._zone_vol_pending.get(key)
        if not item:
            return None
        val, until = item
        if time.monotonic() > until:
            self._zone_vol_pending.pop(key, None)
            return None
        return float(val)

    def _zone_peer_volume_from_row(self, row: dict[str, Any]) -> float:
        """★ 2.54.3：一台设备的「域音量」—— 新对端以它信标里的 zone_vol 为准（全域网内同一个值）；
        老对端没发 zone_vol 时退回本地缓存（兼容旧行为）。"""
        node_id = str(row.get("node_id") or "")
        pend = self._zone_pending_volume(node_id)
        try:
            adv = float(row.get("zone_vol", 1.0))
        except Exception:
            adv = 1.0
        if pend is not None:
            if abs(adv - pend) < 0.01:
                self._zone_vol_pending.pop(node_id, None)
                return round(max(0.0, min(2.0, pend)), 3)
            return round(max(0.0, min(2.0, pend)), 3)
        if bool(row.get("zone_vol_known")):
            return round(max(0.0, min(2.0, adv)), 3)
        vols = getattr(self.config, "zone_volumes", None) or {}
        try:
            cached = float(vols.get(node_id, 1.0)) if isinstance(vols, dict) else 1.0
        except Exception:
            cached = 1.0
        return round(max(0.0, min(2.0, cached)), 3)

    def _zone_volume_for_owner(self, owner: str) -> float:
        """★ 2.54.3：按流来源（node_id / IP / host:port）查该设备的「域音量」（同步值），默认 1.0。"""
        key = str(owner or "").strip()
        if not key:
            return 1.0
        rows = self._zone_peer_rows()
        row = self._zone_find_row(rows, key)
        if row is None:
            host = key.split(":", 1)[0] if ":" in key else key
            row = self._zone_find_row(rows, host)
        if row is not None:
            return self._zone_peer_volume_from_row(row)
        # 对端不在发现列表（刚离线 / 单元测试）：退回本地缓存
        vols = getattr(self.config, "zone_volumes", None) or {}
        if isinstance(vols, dict):
            host = key.split(":", 1)[0] if key.count(".") == 3 and ":" in key else key
            for cand in (key, host):
                try:
                    if cand in vols:
                        return round(max(0.0, min(2.0, float(vols[cand]))), 3)
                except Exception:
                    pass
        return 1.0

    def _zone_stream_output_gain(self, owner: str) -> float:
        if not self._zone_active():
            return 1.0
        try:
            return max(0.0, min(2.0, float(self._zone_volume_for_owner(owner))))
        except Exception:
            return 1.0

    def _zone_row_volume(self, row: dict[str, Any]) -> float:
        return self._zone_peer_volume_from_row(row)

    def zone_set_volume(self, target: Any = "self", value: Any = 1.0, *, persist: bool = True) -> dict[str, Any]:
        """★ 2.54.3：调节域卡片音量（全域网内同步）。
        target=self/空/本机 node_id = 本机域音量；否则=那台设备的域音量（发控制消息让它本机改，所有设备同步）。"""
        try:
            v = float(value)
        except (TypeError, ValueError):
            raise ValueError("音量必须是 0~2 的数字（100% = 1）")
        if v != v or v < 0.0:
            raise ValueError("音量不能小于 0%")
        v = round(min(2.0, v), 3)
        raw = str(target or "").strip()
        if raw in ("", "self", "local", self.node_id):
            local = getattr(self, "config", None)
            setattr(local, "zone_local_gain", v)
            self._zone_commit(persist=persist,
                              note_text="域：本机音量 %d%%" % int(round(v * 100)))
            return self.zone_status()
        rows = self._zone_peer_rows()
        row = self._zone_find_row(rows, raw)
        key = str(row["node_id"]) if row else raw
        vols = dict(getattr(self.config, "zone_volumes", {}) or {})
        if abs(v - 1.0) < 0.005:
            vols.pop(key, None)
        else:
            vols[key] = v
        self.config.zone_volumes = vols
        self._zone_vol_pending[key] = (v, time.monotonic() + 8.0)
        sent = False
        if row is not None and row.get("online"):
            sent = self._zone_send({"t": "zone_vol", "req": self._zone_next_req("vol"), "vol": v},
                                   row["node_id"], row["host"], row.get("audio_port", 0))
        label = (row or {}).get("name") or key
        note_txt = "域：「%s」音量 %d%%%s" % (
            label, int(round(v * 100)), "" if (sent or row is None) else "（对方不在线，等上线后生效）")
        self._zone_commit(persist=persist, note_text=note_txt)
        return self.zone_status()

    def _zone_target_is_member(self, peer: Any) -> bool:
        """对端是不是「本机当前域」的声音互通对象。

        公域 = 所有打开域且处于公域的设备；私域 = 同一私域的服务端/成员。
        """
        if peer is None:
            return False
        mode = self._zone_mode()
        pmode = self._zone_peer_mode(peer)
        if mode == "public":
            return pmode == "public"
        if mode != "private":
            return False
        try:
            pstate = int(getattr(peer, "zone_state", 0) or 0)
        except (TypeError, ValueError):
            pstate = 0
        if self._zone_is_server():
            return (pmode == "private"
                    and str(getattr(peer, "zone_master", "") or "") == self.node_id
                    and pstate > 0)
        master = str(getattr(self.config, "zone_master", "") or "").strip()
        if not master:
            return False
        if str(getattr(peer, "node_id", "") or "") == master:
            return pmode == "private" and bool(getattr(peer, "zone_server", False))
        return (pmode == "private"
                and str(getattr(peer, "zone_master", "") or "") == master
                and pstate > 0)

    # ── ★ 2026-12-26：域跨网段中继（多网卡电脑把 USB-only / Wi-Fi-only 成员连成一个域）──









    def _zone_disconnect_bluetooth(self) -> None:
        """私域开启时断开所有蓝牙连接并暂停蓝牙自动重连。

        用户反馈：「私域打开，蓝牙没有断开。」——蓝牙（尤其是「手机媒体音频」A2DP 接收端）
        和私域都走本机音频链路，同时开着会抢输出/回采；私域模式只保留局域网私域链路。
        与点对点/广播同一口径：进入私域即关闭，退出后保持关闭（需手动重新打开）。
        """
        had_always = list(getattr(self.config, "bt_always", None) or [])
        if had_always:
            self.config.bt_always = []
        if self.simulate:
            return
        closed = 0
        try:
            from . import bluetooth as bt
            res = bt.disconnect_all() or {}
            closed = int(res.get("count") or 0)
            try:
                bt.invalidate_cache()
            except Exception:
                pass
        except Exception as exc:
            self._note_once("私域开启时断开蓝牙失败（已忽略）：%s" % exc)
        try:
            with self._bt_link_lock:
                self._bt_link_seen.clear()
            self._bt_link_poll_at = time.monotonic()
        except Exception:
            pass
        if closed:
            self.note("域开启：已断开 %d 个蓝牙连接（关闭域后保持关闭，需手动重新打开）" % closed)
        elif had_always:
            self.note("域开启：已关闭蓝牙常开接收端（关闭域后保持关闭，需手动重新打开）")

    # ★ 第 5 阶段：域核心判定方法保留原入口，转发到 ZoneController。
    def _zone_is_server(self) -> bool:
        return self._zone_controller.is_server()

    def _zone_on(self) -> bool:
        return self._zone_controller.on()

    def _zone_mode(self) -> str:
        return self._zone_controller.mode()

    def _zone_joined(self) -> bool:
        return self._zone_controller.joined()

    def _zone_in_domain(self) -> bool:
        return self._zone_controller.in_domain()

    def _zone_active(self) -> bool:
        return self._zone_controller.active()

    @staticmethod
    def _zone_peer_enabled(peer: Any) -> bool:
        return ZoneController.peer_enabled(peer)

    def _zone_next_req(self, _prefix: str = "") -> int:
        return self._zone_controller.next_req(_prefix)

    def _zone_control_keys(self, node_id: str, name: str, host: str) -> list[str]:
        return self._zone_controller.control_keys(node_id, name, host)

    # ★ 第 5 阶段：域中继方法保留原入口，转发到 ZoneRelay。
    def _zone_relay_subnets(self, refresh: bool = False):
        return self._zone_relay.subnets(refresh=refresh)

    def _zone_relay_host_keys(self, host: str):
        return self._zone_relay.host_keys(host)

    def _zone_relay_peer_keys(self, peer: Any):
        return self._zone_relay.peer_keys(peer)

    def _zone_peer_needs_relay(self, source: Any, target: Any) -> bool:
        return self._zone_relay.peer_needs_relay(source, target)

    def _zone_relay_members(self) -> list[Any]:
        return self._zone_relay.members()

    def _zone_relay_socket(self):
        return self._zone_relay.relay_socket()

    def _zone_relay_targets(self, source: Any) -> list[tuple[str, int]]:
        return self._zone_relay.targets(source)

    def _relay_domain_audio(self, pkt: Any, addr: tuple[str, int], channel: bool) -> None:
        self._zone_relay.relay_audio(pkt, addr, channel)

    def _zone_relay_tick(self) -> None:
        self._zone_relay.tick()

    def _zone_disable_point_to_point_and_broadcast(self) -> None:
        """进入私域时真正关闭点对点与广播（不是临时屏蔽，退出私域后也保持关闭）。

        用户口径：「私域开启后点对点和广播都是关闭。只要设备进入私域点对点和广播都会被关闭。」
        同时按用户反馈「私域打开，蓝牙没有断开」断开蓝牙接收端并清空常开名单。
        """
        self.config.broadcast = False
        self.config.listen = False
        self.config.local = False
        try:
            self._zone_disconnect_bluetooth()
        except Exception:
            pass
        ids = [str(r.get("id") or "") for r in (self.routes or []) if str(r.get("id") or "")]
        try:
            if ids:
                self.set_routes([], persist=False, drop=ids)
            else:
                with self._routes_lock:
                    self.routes = []
                    self.config.routes = []
        except Exception:
            with self._routes_lock:
                self.routes = []
                self.config.routes = []

    @staticmethod
    def _zone_process_loopback_spec() -> dict[str, Any] | None:
        """私域采集源：按进程回环「排除本进程树」——其它 App 的媒体声照常送，
        本机自己播放的私域混合声不会被再采回去（消除数字回环/机器人音）。"""
        try:
            from .audio.backends import wasapi_com as _wc
            ok, _reason = _wc.process_loopback_available()
        except Exception:
            ok = False
        if not ok:
            return None
        return {
            "backend": "wasapi", "kind": "zone-exclude", "exclude_self": True,
            "device": ZONE_EXCLUDE_SELECTOR, "loopback": False,
            "name": "系统媒体声（不含本机私域回放）",
        }

    def _zone_sync_beacon(self) -> None:
        beacon = self.beacon
        if beacon is None:
            return
        try:
            beacon.zone_on = self._zone_on()
            beacon.zone_mode = self._zone_mode()
            beacon.zone_state = max(0, min(2, int(getattr(self.config, "zone_state", 0) or 0)))
            beacon.zone_mic = bool(getattr(self.config, "zone_mic", False))
            beacon.zone_server = self._zone_is_server()
            beacon.zone_master = str(getattr(self.config, "zone_master", "") or "")
            # ★ 2.54.3：本机域音量随信标公布（所有域内设备显示/应用同一个值）。
            try:
                bez = float(getattr(self.config, "zone_local_gain", 1.0) or 0.0)
            except (TypeError, ValueError):
                bez = 1.0
            beacon.zone_vol = round(max(0.0, min(2.0, bez)), 3)
        except Exception:
            pass

    @staticmethod
    def _zone_match_entries(entries: Any, keys: list[str]) -> bool | None:
        """名单为空返回 None（不限制）；非空返回是否命中。"""
        norm = {str(x or "").strip().lower() for x in (entries or []) if str(x or "").strip()}
        if not norm:
            return None
        for key in keys:
            if str(key or "").strip().lower() in norm:
                return True
        return False

    @staticmethod
    def _zone_row_keys(row: dict[str, Any]) -> list[str]:
        keys: list[str] = []
        for name in ("node_id", "device_id", "instance_id", "host", "name"):
            value = str(row.get(name) or "").strip()
            if value and value not in keys:
                keys.append(value)
        for alias in row.get("alias_ids") or []:
            value = str(alias or "").strip()
            if value and value not in keys:
                keys.append(value)
        return keys

    @staticmethod
    def _zone_clean_list(value: Any) -> list[str]:
        out: list[str] = []
        if not isinstance(value, list):
            return out
        for item in value:
            text = str(item or "").strip()
            if text and text not in out:
                out.append(text)
        return out


    def _zone_peer_rows(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        try:
            snapshot = list(self.registry.snapshot() or [])
        except Exception:
            snapshot = []
        whitelist = getattr(self.config, "zone_whitelist", [])
        trusted = getattr(self.config, "zone_trusted", [])
        for peer in snapshot:
            if bool(peer.get("local")):
                continue
            row = {
                "node_id": str(peer.get("node_id") or ""),
                "name": str(peer.get("name") or peer.get("node_id") or ""),
                "host": str(peer.get("host") or ""),
                "platform": str(peer.get("platform") or ""),
                "online": bool(peer.get("online")),
                "zone_on": bool(peer.get("zone_on")),
                "zone_mode": str(peer.get("zone_mode") or ""),
                "zone_state": max(0, min(2, int(peer.get("zone_state") or 0))),
                "zone_mic": bool(peer.get("zone_mic")),
                "zone_server": bool(peer.get("zone_server")),
                "zone_master": str(peer.get("zone_master") or ""),
                "zone_vol": max(0.0, min(2.0, float(peer.get("zone_vol", 1.0) or 0.0))),
                "zone_vol_known": bool(peer.get("zone_vol_known")),
                "device_id": str(peer.get("device_id") or ""),
                "instance_id": str(peer.get("instance_id") or ""),
                "alias_ids": list(peer.get("alias_ids") or []),
                "audio_port": int(peer.get("audio_port") or 0),
            }
            keys = self._zone_row_keys(row)
            wl = self._zone_match_entries(whitelist, keys)
            tr = self._zone_match_entries(trusted, keys)
            row["in_whitelist"] = (wl is True)
            row["whitelist_ok"] = (wl is not False)
            row["in_trusted"] = (tr is True)
            row["trusted_ok"] = (tr is not False)
            rows.append(row)
        rows.sort(key=lambda r: (0 if r["online"] else 1, str(r["name"])))
        return rows

    @staticmethod
    def _zone_find_row(rows: list[dict[str, Any]], target: str) -> dict[str, Any] | None:
        text = str(target or "").strip().lower()
        if not text:
            return None
        for row in rows:
            for key in (row.get("node_id"), row.get("host"), row.get("name"), row.get("device_id")):
                if str(key or "").strip().lower() == text:
                    return row
        return None

    @staticmethod
    def _zone_row_matches_targets(row: dict[str, Any], *targets: Any) -> bool:
        wanted = {str(t or "").strip().lower() for t in targets if str(t or "").strip()}
        if not wanted:
            return False
        keys = {str(row.get(k) or "").strip().lower()
                for k in ("node_id", "host", "name", "device_id")}
        return bool(keys & wanted)


    def _zone_send(self, body: dict[str, Any], node_id: str = "", host: str = "",
                   audio_port: int = 0) -> bool:
        """发一条私域控制消息（走发现层控制通路，和统计包同一套新旧兼容）。"""
        target = None
        try:
            if node_id:
                target = self.registry.get(node_id)
            if target is None and host:
                target = self.registry.resolve(host)
        except Exception:
            target = None
        if target is not None:
            node_id = str(getattr(target, "node_id", "") or node_id)
            host = str(getattr(target, "host", "") or host)
            audio_port = int(getattr(target, "audio_port", 0) or audio_port)
        if not host:
            return False
        payload = dict(body)
        payload.setdefault("from", self.node_id)
        payload.setdefault("from_name", self.name)
        try:
            self._send_ctl(payload, node_id, host, audio_port or proto.PORT_AUDIO)
            return True
        except Exception as exc:
            self._note_once("私域控制消息发送失败（已忽略）：%s" % exc)
            return False

    def _zone_loopback_selector(self) -> str:
        """私域默认送出的「设备媒体声」：系统默认输出设备的回环采集。"""
        name = self._default_loopback_name() or self._best_loopback_selector()
        return str(name or "").strip()

    def _zone_mic_selector(self) -> str:
        """可选的麦克风采集设备（默认麦克风优先，否则第一块非回环输入）。"""
        try:
            devices = list(self.devices or [])
        except Exception:
            devices = []
        fallback = ""
        for d in devices:
            if getattr(d, "kind", "") != audio_base.KIND_SOURCE:
                continue
            if (getattr(d, "kind_detail", "") or "") == "loopback":
                continue
            name = str(getattr(d, "name", "") or "").strip()
            if not name:
                continue
            if bool(getattr(d, "is_default", False)):
                return name
            if not fallback:
                fallback = name
        return fallback

    def _zone_source_spec(self) -> dict[str, Any]:
        """私域发声音源：默认系统媒体声（回环）；状态 1 且勾了麦克风时混入麦克风。

        状态 2「出声」会自动忽略麦克风（防回声/啸叫），只送设备媒体声。
        ★ 2.52.47：优先用「按进程回环·排除本进程树」——本机播放的私域混合声不再被
        采回去发给对端（否则两端互送对方声音形成数字回环，听感像机器人/赛博坦语）。
        系统不支持按进程回环时才退回普通默认输出回环。
        """
        # ★ 2.76：如果「声音总控」配置了虚拟输出 `@zone`，域发送端直接读它混好的音频
        #   （音源由矩阵里接到「域」列的那些采音设备决定），不再固定采默认桌面混音。
        if self._multi_zone_output_entry() is not None:
            return {"backend": "zone_bus", "device": "@zone", "name": "域发声"}
        if self.simulate:
            return self.default_source_spec()
        spec = self._zone_process_loopback_spec()
        loop = ""
        if spec is None:
            loop = self._zone_loopback_selector()
            if not loop:
                return self.default_source_spec()
            try:
                spec = dict(self._single_source_spec(loop))
            except Exception:
                return self.default_source_spec()
        want_mic = (bool(getattr(self.config, "zone_mic", False))
                    and int(getattr(self.config, "zone_state", 0) or 0) == 1)
        if want_mic:
            mic = self._zone_mic_selector()
            if mic:
                merged = dict(spec)
                first = ZONE_EXCLUDE_SELECTOR if spec.get("exclude_self") else loop
                merged["sources"] = [first, mic]
                merged["device"] = first
                return merged
        return spec

    def _zone_commit(self, *, note_text: str = "", persist: bool = True) -> None:
        self._zone_sync_beacon()
        self._zone_sync_port()
        if persist:
            try:
                self.save_config()
            except Exception:
                pass
        try:
            self.apply_routes()
        except Exception as exc:
            self.note("私域应用路由失败：%s" % exc)
        if note_text:
            self.note(note_text)

    def _zone_sync_port(self) -> None:
        """★ 2.54：把私域专用端口同步到接收端：私域=绑定该端口；公域/关闭=关闭该端口。"""
        want = int(getattr(self.config, "zone_port", 0) or 0) if self._zone_mode() == "private" else 0
        if self.simulate:
            return
        recv = getattr(self, "receiver", None)
        if recv is None or not hasattr(recv, "set_zone_port"):
            return
        try:
            if int(getattr(recv, "zone_port", -1) or 0) == want and (
                    want == 0 or getattr(recv, "_zone_sock", None) is not None):
                self._zone_port_error = ""
                return
        except Exception:
            pass
        try:
            res = recv.set_zone_port(want)
        except Exception as exc:
            res = {"ok": False, "port": 0, "error": str(exc)}
        if not res.get("ok"):
            self._zone_port_error = str(res.get("error") or "私域端口绑定失败")
            try:
                self.note(self._zone_port_error)
            except Exception:
                pass
        else:
            self._zone_port_error = ""

    def _zone_pick_port(self, preferred: int = 0) -> int:
        """★ 2.54：为私域挑一个空闲 UDP 端口：用户指定优先，否则每次随机高位端口。"""
        import random
        import socket as _socket
        try:
            pref = int(preferred or 0)
        except (TypeError, ValueError):
            pref = 0
        reserved = {int(getattr(self.config, "audio_port", 0) or 0),
                    int(getattr(self.config, "broadcast_port", 0) or 0),
                    int(getattr(self.config, "discovery_port", 0) or 0)}
        if pref and not (1024 <= pref <= 65534):
            raise ValueError("私域端口必须在 1024-65534 之间")
        rng = random.SystemRandom()
        candidates: list[int] = [pref] if pref else []
        if not pref:
            for _ in range(32):
                p = rng.randint(49152, 65534)
                if p not in reserved and p not in candidates:
                    candidates.append(p)
        for port in candidates:
            if port in reserved:
                if pref:
                    raise ValueError("私域端口 %d 和本机点对点/广播/发现端口冲突，请换一个" % port)
                continue
            if self.simulate:
                return int(port)
            s = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
            try:
                s.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
                s.bind(("0.0.0.0", int(port)))
            except OSError:
                try:
                    s.close()
                except Exception:
                    pass
                if pref:
                    raise ValueError("私域端口 %d 已被占用，请换一个端口" % port)
                continue
            try:
                s.close()
            except Exception:
                pass
            return int(port)
        raise ValueError("没有找到可用的私域端口，请手动指定一个（1024-65534）")

    def _zone_notify_port(self) -> None:
        """服务端把当前私域专用端口私下发给每个在线成员，让它们切换端口。"""
        if not self._zone_is_server() or self._zone_mode() != "private":
            return
        port = int(getattr(self.config, "zone_port", 0) or 0)
        if port <= 0:
            return
        for r in self._zone_peer_rows():
            if (r["online"] and r["zone_on"] and r["zone_master"] == self.node_id
                    and self._zone_row_mode(r) == "private" and int(r["zone_state"] or 0) > 0):
                self._zone_send({"t": "zone_port", "port": port}, r["node_id"],
                                r["host"], r["audio_port"])

    def _zone_set_private_port(self, port: int) -> None:
        """★ 2.54：私域成员收到服务端协商的端口后，把本机接收/发送端口统一切过去。"""
        try:
            p = int(port or 0)
        except (TypeError, ValueError):
            p = 0
        if not (1024 <= p <= 65534):
            return
        if p == int(getattr(self.config, "zone_port", 0) or 0):
            return
        if not self.simulate and hasattr(self.receiver, "set_zone_port"):
            try:
                res = self.receiver.set_zone_port(p)
            except Exception as exc:
                res = {"ok": False, "error": str(exc)}
            if not res.get("ok"):
                self._zone_port_error = str(res.get("error") or ("私域端口 %d 绑定失败" % p))
                self.note(self._zone_port_error)
                return
        self.config.zone_port = p
        self._zone_port_error = ""
        self._zone_commit(note_text="私域端口已切换为 %d（由服务端协商）" % p)

    def zone_set_on(self, on: bool, *, persist: bool = True,
                    state: Any = None) -> dict[str, Any]:
        """★ 2.54 域总开关。关 = 对局域网完全隐身（无法被加入任何域，也不会被标记）；
        开 = 进入公域（所有打开域的设备自动声音互通）。

        ★ 2.75：`state` 可指定加入时的默认角色（1=激活不播放，2=本设备出声，默认 2）——
        「加入域前有一个默认本设备出声的按键」。
        """
        on = bool(on)
        if on:
            if self._zone_in_domain():
                return self.zone_status()
            self.config.zone_on = True
            self.config.zone_server = False
            self.config.zone_master = ""
            self.config.zone_port = 0
            self.config.zone_mode = "public"
            st = 1
            try:
                if state is not None and int(state) in (1, 2):
                    st = int(state)
            except (TypeError, ValueError):
                st = 1
            if state is not None or int(getattr(self.config, "zone_state", 0) or 0) <= 0:
                self.config.zone_state = st
            self._zone_invites.clear()
            self._zone_out_invites.clear()
            self._zone_applies.clear()
            self._zone_out_apply = None
            self._zone_apply_error = ""
            self._zone_port_error = ""
            self._zone_master_missing_since = 0.0
            self._zone_master_not_server_since = 0.0
            self._zone_disable_point_to_point_and_broadcast()
            label = {1: "激活（耳机全双工）", 2: "出声（扬声器外放）"}.get(
                int(getattr(self.config, "zone_state", 1) or 1), "激活")
            self._zone_commit(
                persist=persist,
                note_text="域已打开：进入公域（%s）；所有打开域的设备自动声音互通；点对点、广播与蓝牙已关闭" % label)
            return self.zone_status()
        if self._zone_is_server():
            self._zone_kick_all_members("服务端已关闭域")
        elif self._zone_joined():
            self._zone_notify_leave()
        self.config.zone_on = False
        self.config.zone_mode = ""
        self.config.zone_port = 0
        self.config.zone_server = False
        self.config.zone_master = ""
        self.config.zone_state = 0
        self.config.zone_mic = False
        self._zone_invites.clear()
        self._zone_out_invites.clear()
        self._zone_applies.clear()
        self._zone_out_apply = None
        self._zone_apply_error = ""
        self._zone_port_error = ""
        self._zone_master_missing_since = 0.0
        self._zone_master_not_server_since = 0.0
        self._zone_commit(
            persist=persist,
            note_text="域已关闭：对局域网完全隐身（无法被加入任何域，也不会被标记）")
        return self.zone_status()

    def zone_set_port(self, port: Any = 0, *, persist: bool = True) -> dict[str, Any]:
        """★ 2.54：用户手动指定私域专用端口（仅私域服务端）。port=0/留空 = 恢复随机并立即换新端口。"""
        if not self._zone_is_server():
            raise ValueError("只有正在主持私域的服务端才能设置私域端口")
        try:
            want = int(port or 0)
        except (TypeError, ValueError):
            raise ValueError("私域端口必须是 1024-65534 的整数（留空 = 每次随机）")
        if want != 0 and not (1024 <= want <= 65534):
            raise ValueError("私域端口必须在 1024-65534 之间")
        old = int(getattr(self.config, "zone_port", 0) or 0)
        chosen = int(self._zone_pick_port(want))
        if chosen == old:
            self.config.zone_port_pref = int(want if want else 0)
            if persist:
                try:
                    self.save_config()
                except Exception:
                    pass
            return self.zone_status()
        if not self.simulate and hasattr(self.receiver, "set_zone_port"):
            try:
                res = self.receiver.set_zone_port(chosen)
            except Exception as exc:
                res = {"ok": False, "error": str(exc)}
            if not res.get("ok"):
                raise ValueError(str(res.get("error") or ("私域端口 %d 绑定失败" % chosen)))
        self.config.zone_port = chosen
        self.config.zone_port_pref = int(want if want else 0)
        self._zone_port_error = ""
        self._zone_commit(persist=persist,
                          note_text="私域端口已改为 %d（成员将自动切换到该端口）" % chosen)
        try:
            self._zone_notify_port()
        except Exception:
            pass
        return self.zone_status()

    def _zone_notify_leave(self) -> None:
        master = str(getattr(self.config, "zone_master", "") or "").strip()
        if not master:
            return
        rows = self._zone_peer_rows()
        row = next((r for r in rows if r["node_id"] == master), None)
        self._zone_send({"t": "zone_leave", "req": self._zone_next_req("leave")},
                        master, (row or {}).get("host", ""), (row or {}).get("audio_port", 0))

    def zone_leave(self, *, notify: bool = True, persist: bool = True,
                   note_text: str = "已退出私域") -> dict[str, Any]:
        """私域成员退出当前私域：域仍打开时回到公域；域关闭时彻底退出。"""
        if self._zone_is_server() and not str(getattr(self.config, "zone_master", "") or "").strip():
            return self.zone_set_server(False, persist=persist)
        if notify:
            self._zone_notify_leave()
        self.config.zone_master = ""
        self.config.zone_port = 0
        self.config.zone_mic = False
        self._zone_out_apply = None
        self._zone_invites.clear()
        self._zone_apply_error = ""
        self._zone_master_missing_since = 0.0
        self._zone_master_not_server_since = 0.0
        if self.config.zone_on:
            self.config.zone_mode = "public"
            if int(getattr(self.config, "zone_state", 0) or 0) <= 0:
                self.config.zone_state = 1
            if note_text == "已退出私域":
                note_text = "已退出私域，回到公域"
        else:
            self.config.zone_mode = ""
            self.config.zone_state = 0
        self._zone_commit(note_text=note_text, persist=persist)
        return self.zone_status()

    def zone_join(self, master_id: str, host: str = "", name: str = "",
                  port: Any = 0, *, persist: bool = True) -> dict[str, Any]:
        """加入某个私域服务端（离开公域，自动切到服务端协商的专用端口）。"""
        master_id = str(master_id or "").strip()
        if not master_id:
            raise ValueError("缺少要加入的私域服务端标识")
        try:
            pnum = int(port or 0)
        except (TypeError, ValueError):
            pnum = 0
        if pnum and not (1024 <= pnum <= 65534):
            pnum = 0
        if self._zone_is_server():
            self.zone_set_server(False, persist=persist)
        elif self._zone_joined() and str(self.config.zone_master or "") != master_id:
            self._zone_notify_leave()
        self.config.zone_on = True
        self.config.zone_server = False
        self.config.zone_master = master_id
        self.config.zone_mode = "private"
        self.config.zone_port = pnum
        if int(getattr(self.config, "zone_state", 0) or 0) <= 0:
            self.config.zone_state = 1
        self.config.zone_mic = False
        self._zone_invites.clear()
        self._zone_out_apply = None
        self._zone_apply_error = ""
        self._zone_port_error = ""
        self._zone_master_missing_since = 0.0
        self._zone_master_not_server_since = 0.0
        self._zone_disable_point_to_point_and_broadcast()
        label = name or master_id
        tail = ("；专用端口 %d（成员自动切换端口）" % pnum) if pnum else "；等待服务端协商专用端口"
        role = {1: "激活", 2: "出声"}.get(int(self.config.zone_state or 1), "激活")
        self._zone_commit(persist=persist,
                          note_text="已加入「%s」的私域（%s）%s" % (label, role, tail))
        return self.zone_status()

    def zone_set_server(self, on: bool, *, port: Any = None, persist: bool = True) -> dict[str, Any]:
        """★ 2.54 私域服务端开关：打开 = 主持私域并协商专用端口（随机或手动指定）；
        关闭 = 移出所有成员并回到公域（域仍打开时）。
        """
        on = bool(on)
        if on:
            if self._zone_joined():
                self._zone_notify_leave()
            if self._zone_is_server() and self._zone_mode() == "private":
                if port is None:
                    return self.zone_status()
                return self.zone_set_port(port, persist=persist)
            preferred = int(getattr(self.config, "zone_port_pref", 0) or 0)
            if port is not None:
                try:
                    preferred = int(port or 0)
                except (TypeError, ValueError):
                    raise ValueError("私域端口必须是 1024-65534 的整数")
                if preferred and not (1024 <= preferred <= 65534):
                    raise ValueError("私域端口必须在 1024-65534 之间")
            chosen = self._zone_pick_port(preferred)
            if not self.simulate and hasattr(self.receiver, "set_zone_port"):
                try:
                    res = self.receiver.set_zone_port(chosen)
                except Exception as exc:
                    res = {"ok": False, "error": str(exc)}
                if not res.get("ok"):
                    raise ValueError(str(res.get("error") or ("私域端口 %d 绑定失败" % chosen)))
            self.config.zone_on = True
            self.config.zone_server = True
            self.config.zone_master = ""
            self.config.zone_mode = "private"
            self.config.zone_port = int(chosen)
            if int(getattr(self.config, "zone_state", 0) or 0) <= 0:
                self.config.zone_state = 1
            self._zone_invites.clear()
            self._zone_out_invites.clear()
            self._zone_applies.clear()
            self._zone_out_apply = None
            self._zone_apply_error = ""
            self._zone_port_error = ""
            self._zone_master_missing_since = 0.0
            self._zone_master_not_server_since = 0.0
            self._zone_disable_point_to_point_and_broadcast()
            label = {1: "激活", 2: "出声"}.get(
                int(getattr(self.config, "zone_state", 1) or 1), "激活")
            self._zone_commit(
                persist=persist,
                note_text="私域服务端已开启：专用端口 %d（%s）；成员将自动切换到该端口；点对点、广播与蓝牙已关闭" % (
                    int(chosen), label))
            try:
                self._zone_notify_port()
            except Exception:
                pass
            return self.zone_status()
        was_server = self._zone_is_server()
        if was_server:
            self._zone_kick_all_members("服务端已关闭私域")
            self._zone_out_invites.clear()
            self._zone_applies.clear()
        if self._zone_joined():
            self._zone_notify_leave()
        self.config.zone_server = False
        self.config.zone_master = ""
        self.config.zone_port = 0
        self._zone_invites.clear()
        self._zone_out_apply = None
        self._zone_apply_error = ""
        self._zone_port_error = ""
        self._zone_master_missing_since = 0.0
        self._zone_master_not_server_since = 0.0
        if self.config.zone_on:
            self.config.zone_mode = "public"
            if int(getattr(self.config, "zone_state", 0) or 0) <= 0:
                self.config.zone_state = 1
            self._zone_commit(
                persist=persist,
                note_text=("私域服务端已关闭：已退出服务端并回到公域" if was_server
                           else "私域：回到公域"))
        else:
            self.config.zone_mode = ""
            self.config.zone_state = 0
            self.config.zone_mic = False
            self._zone_commit(persist=persist, note_text="私域开关：已关闭")
        return self.zone_status()

    def _zone_apply_role(self, state: int, mic: Any = None, *, persist: bool = True,
                         note_text: str = "") -> dict[str, Any]:
        st = max(1, min(2, int(state or 1)))
        if mic is not None:
            self.config.zone_mic = bool(mic)
        self.config.zone_state = st
        mic_eff = bool(getattr(self.config, "zone_mic", False)) and st == 1
        if not note_text:
            label = {1: "激活", 2: "出声"}.get(st, "激活")
            note_text = "域：%s%s" % (label, "（含麦克风）" if mic_eff else "（仅设备媒体声）")
        self._zone_commit(note_text=note_text, persist=persist)
        return self.zone_status()

    def zone_set_role(self, state: int, mic: Any = None, *, persist: bool = True) -> dict[str, Any]:
        """已打开域后切换本机角色：1 激活（耳机全双工）/ 2 出声（扬声器外放）。"""
        if not self._zone_in_domain():
            raise ValueError("本机还没有打开域：请先打开域开关（公域），或加入/主持一个私域")
        st = int(state) if state is not None else 0
        if st not in (1, 2):
            raise ValueError("域角色只能是 1（激活）或 2（出声）")
        return self._zone_apply_role(st, mic, persist=persist)

    def set_zone_state(self, state: Any = 0, mic: Any = None, *, persist: bool = True) -> dict[str, Any]:
        """兼容旧接口：state>0 打开域并设置角色；state=0 关闭域/退出私域到公域。"""
        try:
            st = max(0, min(2, int(state or 0)))
        except (TypeError, ValueError):
            st = 0
        if st == 0:
            if self._zone_on():
                return self.zone_set_on(False, persist=persist)
            self.config.zone_state = 0
            if mic is not None:
                self.config.zone_mic = bool(mic)
            self._zone_commit(note_text="域：未打开", persist=persist)
            return self.zone_status()
        if not self._zone_in_domain():
            self.zone_set_on(True, persist=persist)
        return self._zone_apply_role(st, mic, persist=persist)

    def _zone_prune_transient(self, now: float) -> None:
        for key, inv in list(self._zone_invites.items()):
            if now - float(inv.get("at") or 0.0) > 15.0:
                self._zone_invites.pop(key, None)
        for key, app in list(self._zone_applies.items()):
            if now - float(app.get("at") or 0.0) > 120.0:
                self._zone_applies.pop(key, None)
        for key, until in list(self._zone_kick_hide.items()):
            if float(until or 0.0) <= now:
                self._zone_kick_hide.pop(key, None)
        # 去重键必须比 beacon.control_messages 的保留时间活得久（那份列表按 200 条滚动，
        # 低流量时一条旧消息能留好几分钟）；以前 30 秒就清，旧的 zone_apply / zone_invite
        # 会被反复当成新消息重放（真机实测：已同意的申请半小时后又冒出来）。
        if len(self._zone_ctl_seen) > 5000:
            for key in sorted(list(self._zone_ctl_seen),
                              key=lambda k: self._zone_ctl_seen.get(k, 0.0))[:2500]:
                self._zone_ctl_seen.pop(key, None)
        for key, at in list(self._zone_ctl_seen.items()):
            if now - float(at or 0.0) > 1800.0:
                self._zone_ctl_seen.pop(key, None)

    def _zone_kick_target(self, row: dict[str, Any], reason: str = "") -> None:
        req = self._zone_next_req("kick")
        now = time.monotonic()
        target = str(row.get("node_id") or "")
        if not target:
            return
        self._zone_kicks[target] = {
            "req": req, "target": target, "name": row.get("name") or target,
            "host": row.get("host") or "", "reason": reason,
            "created": now, "last_sent": now, "until": now + 10.0,
        }
        self._zone_kick_hide[target] = now + 10.0
        self._zone_send({"t": "zone_kick", "req": req, "reason": reason},
                        target, row.get("host") or "", row.get("audio_port") or 0)

    def _zone_kick_all_members(self, reason: str) -> None:
        try:
            rows = self._zone_peer_rows()
        except Exception:
            rows = []
        for row in rows:
            if (row.get("zone_master") == self.node_id
                    and int(row.get("zone_state") or 0) > 0):
                self._zone_kick_target(row, reason)

    def zone_invite(self, target: str) -> dict[str, Any]:
        """服务端邀请一台公域设备加入私域。

        互为白名单（服务端 zone_whitelist 包含它 + 它本机 zone_trusted 包含服务端）
        时，对方会像「智连」一样自动接受；否则对方收到提示后手动同意。
        """
        if not self._zone_is_server():
            raise ValueError("只有打开私域开关、承担服务端角色的设备才能邀请设备")
        rows = self._zone_peer_rows()
        row = self._zone_find_row(rows, target)
        if row is None:
            raise ValueError("找不到设备：%s" % (target or "（空）"))
        if not row.get("zone_on") or self._zone_row_mode(row) == "":
            raise ValueError("「%s」没有打开域功能：无法被加入任何域（对方先打开域后才会出现在可邀请列表）"
                             % row.get("name"))
        if row.get("zone_server"):
            raise ValueError("「%s」本身也是私域服务端，不能作为成员邀请" % row.get("name"))
        if row.get("zone_master") == self.node_id and self._zone_row_mode(row) == "private" \
                and int(row.get("zone_state") or 0) > 0:
            raise ValueError("「%s」已在本机私域中" % row.get("name"))
        if self._zone_row_mode(row) == "private":
            raise ValueError("「%s」已在其它私域中，请先让对方退出那个私域" % row.get("name"))
        wl_match = self._zone_match_entries(getattr(self.config, "zone_whitelist", []),
                                            self._zone_row_keys(row))
        if wl_match is False:
            raise ValueError("「%s」不在私域白名单中：请先把它加入白名单再邀请" % row.get("name"))
        # 只有“服务端白名单明确包含它”(严格命中，不是空名单不限制) 才告诉对方可能互为白名单。
        wl_flag = 1 if wl_match is True else 0
        existing = None
        for inv in list(self._zone_out_invites.values()):
            if self._zone_row_matches_targets(row, inv.get("target"), inv.get("host"), inv.get("target_name")):
                existing = inv
                break
        if existing is None:
            req = self._zone_next_req("inv")
            now = time.monotonic()
            existing = {
                "req": req, "target": row["node_id"], "target_name": row["name"],
                "host": row["host"], "audio_port": row["audio_port"],
                "created": now, "last_sent": now, "wl": wl_flag,
            }
            self._zone_out_invites[str(req)] = existing
            self.note("已向「%s」发出私域邀请（互为白名单会自动接受，否则等对方手动同意）" % row["name"])
        else:
            existing["wl"] = wl_flag
        self._zone_send({"t": "zone_invite", "req": existing["req"],
                         "port": int(getattr(self.config, "zone_port", 0) or 0),
                         "wl": int(existing.get("wl") or 0)},
                        row["node_id"], row["host"], row["audio_port"])
        existing["last_sent"] = time.monotonic()
        return self.zone_status()

    def zone_cancel_invite(self, req: Any = None, target: Any = None) -> dict[str, Any]:
        victim = None
        if req is not None:
            victim = self._zone_out_invites.pop(str(req), None)
        elif target:
            for key, inv in list(self._zone_out_invites.items()):
                if str(target).strip().lower() in {
                        str(inv.get("target") or "").lower(),
                        str(inv.get("host") or "").lower(),
                        str(inv.get("target_name") or "").lower()}:
                    victim = self._zone_out_invites.pop(key, None)
                    break
        if victim is None:
            raise ValueError("没有找到这条待处理的邀请")
        self._zone_send({"t": "zone_invite_cancel", "req": victim["req"]},
                        victim.get("target") or "", victim.get("host") or "",
                        victim.get("audio_port") or 0)
        self.note("已取消对「%s」的私域邀请" % (victim.get("target_name") or "设备"))
        return self.zone_status()

    def zone_respond_invite(self, req: Any, accept: bool) -> dict[str, Any]:
        """成员端手动同意/拒绝收到的私域邀请。"""
        key = str(req)
        inv = self._zone_invites.get(key)
        if inv is None and req is None and len(self._zone_invites) == 1:
            key = next(iter(self._zone_invites))
            inv = self._zone_invites[key]
        if inv is None:
            raise ValueError("没有这条私域邀请（可能已过期或已处理）")
        self._zone_invites.pop(key, None)
        if not accept:
            self._zone_send({"t": "zone_invite_resp", "req": inv["req"], "action": "reject",
                             "reason": "对方拒绝邀请"}, inv.get("from") or "",
                            inv.get("host") or "")
            self.note("已拒绝「%s」的私域邀请" % (inv.get("from_name") or inv.get("from") or "服务端"))
            return self.zone_status()
        from_id = str(inv.get("from") or "")
        from_name = str(inv.get("from_name") or from_id)
        host = str(inv.get("host") or "")
        # 再校验一次可信私域白名单（名单可能刚被改过）。
        if self._zone_match_entries(getattr(self.config, "zone_trusted", []),
                                    self._zone_control_keys(from_id, from_name, host)) is False:
            self._zone_send({"t": "zone_invite_resp", "req": inv["req"], "action": "reject",
                             "reason": "服务端不在本机可信私域白名单"}, from_id, host)
            raise ValueError("「%s」不在本机可信私域白名单中，已拒绝邀请" % from_name)
        self.zone_join(from_id, host=host, name=from_name, port=int(inv.get("port") or 0))
        self._zone_send({"t": "zone_invite_resp", "req": inv["req"], "action": "accept"},
                        from_id, host)
        return self.zone_status()

    def zone_apply(self, master: str) -> dict[str, Any]:
        """★ 2.75（用户第 1 条）：私域只能由服务端邀请加入，不再支持主动申请。"""
        raise ValueError("私域只能由服务端邀请加入：未加入的私域不可见，也不支持主动申请")

    def zone_cancel_apply(self) -> dict[str, Any]:
        if self._zone_out_apply is None:
            raise ValueError("本机当前没有待处理的加入申请")
        self._zone_out_apply = None
        self._zone_apply_error = ""
        self.note("已取消加入申请")
        return self.zone_status()

    def zone_respond_apply(self, req: Any, accept: bool) -> dict[str, Any]:
        """★ 2.75（用户第 1 条）：私域只能被邀请加入，旧的“申请加入”流程停用。"""
        raise ValueError("私域只能由服务端邀请加入，不支持主动申请")

    def zone_kick(self, target: str) -> dict[str, Any]:
        if not self._zone_is_server():
            raise ValueError("只有私域服务端可以移出成员")
        rows = self._zone_peer_rows()
        row = self._zone_find_row(rows, target)
        if row is None:
            raise ValueError("找不到设备：%s" % (target or "（空）"))
        if (row.get("zone_master") != self.node_id or int(row.get("zone_state") or 0) <= 0
                or self._zone_row_mode(row) != "private"):
            raise ValueError("「%s」不在你的私域中" % row.get("name"))
        self._zone_kick_target(row, "服务端已将设备移出私域，成员回到公域")
        self.note("已将「%s」移出私域（对方回到公域）" % row.get("name"))
        return self.zone_status()

    def zone_set_member_role(self, target: str, state: int) -> dict[str, Any]:
        """★ 2.54.3：把同一域内（公域任意设备 / 同私域成员）某台设备切到 激活 或 出声。"""
        if not self._zone_in_domain():
            raise ValueError("本机还没有打开/加入域")
        st = int(state) if state is not None else 0
        if st not in (1, 2):
            raise ValueError("域角色只能是 1（激活）或 2（出声）")
        rows = self._zone_peer_rows()
        row = self._zone_find_row(rows, target)
        if row is None:
            raise ValueError("找不到设备：%s" % (target or "（空）"))
        if int(row.get("zone_state") or 0) <= 0 or not row.get("zone_on"):
            raise ValueError("「%s」没有打开域" % row.get("name"))
        my_mode = self._zone_mode()
        peer_mode = self._zone_row_mode(row)
        allowed = False
        if my_mode == "public" and peer_mode == "public":
            allowed = True
        elif my_mode == "private":
            if self._zone_is_server():
                allowed = (peer_mode == "private" and str(row.get("zone_master") or "") == self.node_id)
            elif self._zone_joined():
                allowed = (peer_mode == "private"
                           and str(row.get("zone_master") or "") == str(self.config.zone_master or ""))
        if not allowed:
            raise ValueError("「%s」不在你当前所在的域中" % row.get("name"))
        req = self._zone_next_req("role")
        self._zone_send({"t": "zone_role", "req": req, "state": st},
                        row["node_id"], row["host"], row.get("audio_port", 0))
        label = {1: "激活", 2: "出声"}.get(st, "激活")
        self.note("已请「%s」切换为「%s」" % (row.get("name"), label))
        return self.zone_status()

    def zone_update_list(self, which: str, action: str, value: Any = None,
                         *, persist: bool = True) -> dict[str, Any]:
        """维护双向白名单：which=whitelist（服务端设备名单）/ trusted（本机可信私域）。"""
        attr = "zone_whitelist" if which == "whitelist" else "zone_trusted"
        current = self._zone_clean_list(getattr(self.config, attr, []))
        action = str(action or "").strip().lower()
        if action == "clear":
            current = []
            self.note("私域白名单已清空（不再限制）" if which == "whitelist"
                      else "可信私域白名单已清空（不再限制）")
        else:
            raw = str(value or "").strip()
            if not raw:
                raise ValueError("缺少要设置的设备/私域标识")
            rows = self._zone_peer_rows()
            row = self._zone_find_row(rows, raw)
            ident = str((row or {}).get("node_id") or raw).strip()
            if action == "add":
                if ident not in current:
                    current.append(ident)
                label = (row or {}).get("name") or ident
                if which == "whitelist":
                    self.note("私域设备白名单已添加「%s」（非空后仅名单内设备可被邀请/加入）" % label)
                else:
                    self.note("可信私域白名单已添加「%s」（非空后仅接受名单内服务端的邀请）" % label)
            elif action == "remove":
                target = ident.lower()
                current = [x for x in current if x.lower() != target
                           and x.lower() != raw.lower()]
                self.note("已从%s白名单移除「%s」" % ("私域设备" if which == "whitelist" else "可信私域",
                                                    (row or {}).get("name") or raw))
            else:
                raise ValueError("白名单动作只能是 add / remove / clear")
        setattr(self.config, attr, current)
        if persist:
            try:
                self.save_config()
            except Exception:
                pass
        return self.zone_status()

    def zone_action(self, body: dict[str, Any] | None) -> dict[str, Any]:
        """POST /api/zone 的统一入口：所有私域操作都返回最新 zone_status()。"""
        payload = body if isinstance(body, dict) else {}
        action = str(payload.get("action") or "").strip().lower()
        if not action:
            if "on" in payload:
                return self.zone_set_on(bool(payload.get("on")))
            if "server" in payload:
                return self.zone_set_server(bool(payload.get("server")))
            if "state" in payload:
                try:
                    st = int(payload.get("state") or 0)
                except (TypeError, ValueError):
                    raise ValueError("state 只能是 0 / 1 / 2")
                if st not in (0, 1, 2):
                    raise ValueError("state 只能是 0 / 1 / 2")
                return self.set_zone_state(st, payload.get("mic") if "mic" in payload else None)
            raise ValueError("缺少 action")
        if action in ("on", "domain_on"):
            return self.zone_set_on(True, state=payload.get("state") if "state" in payload else None)
        if action in ("off", "domain_off"):
            return self.zone_set_on(False)
        if action == "server_on":
            return self.zone_set_server(True, port=payload.get("port") if "port" in payload else None)
        if action == "server_off":
            return self.zone_set_server(False)
        if action in ("set_port", "port"):
            return self.zone_set_port(payload.get("port") if "port" in payload else payload.get("value"))
        if action in ("set_volume", "volume"):
            tgt = payload.get("target")
            if tgt is None:
                tgt = payload.get("device") or "self"
            return self.zone_set_volume(tgt, payload.get("value", 1.0))
        if action == "set_role":
            target = str(payload.get("target") or "").strip()
            try:
                st = int(payload.get("state") or 0)
            except (TypeError, ValueError):
                raise ValueError("私域角色只能是 1（激活）或 2（出声）")
            if target:
                return self.zone_set_member_role(target, st)
            return self.zone_set_role(st, payload.get("mic") if "mic" in payload else None)
        if action == "set_mic":
            if not self._zone_in_domain():
                raise ValueError("本机尚未加入私域")
            st = int(getattr(self.config, "zone_state", 1) or 1)
            return self._zone_apply_role(st, bool(payload.get("mic")))
        if action == "leave":
            return self.zone_leave()
        if action == "invite":
            return self.zone_invite(str(payload.get("target") or ""))
        if action == "cancel_invite":
            return self.zone_cancel_invite(payload.get("req"), payload.get("target"))
        if action == "respond_invite":
            return self.zone_respond_invite(payload.get("req"), bool(payload.get("accept")))
        if action == "apply":
            return self.zone_apply(str(payload.get("master") or payload.get("target") or ""))
        if action == "cancel_apply":
            return self.zone_cancel_apply()
        if action == "respond_apply":
            return self.zone_respond_apply(payload.get("req"), bool(payload.get("accept")))
        if action == "kick":
            return self.zone_kick(str(payload.get("target") or ""))
        if action == "whitelist_add":
            return self.zone_update_list("whitelist", "add",
                                         payload.get("device") or payload.get("target"))
        if action == "whitelist_remove":
            return self.zone_update_list("whitelist", "remove",
                                         payload.get("device") or payload.get("target"))
        if action == "whitelist_clear":
            return self.zone_update_list("whitelist", "clear")
        if action == "trust_add":
            return self.zone_update_list("trusted", "add",
                                         payload.get("server") or payload.get("target"))
        if action == "trust_remove":
            return self.zone_update_list("trusted", "remove",
                                         payload.get("server") or payload.get("target"))
        if action == "trust_clear":
            return self.zone_update_list("trusted", "clear")
        raise ValueError("不认识的私域动作：%s" % action)

    def zone_status(self) -> dict[str, Any]:
        """私域页面/接口用的实时状态（服务端/成员三色分区 + 邀请/申请/白名单）。"""
        now = time.monotonic()
        self._zone_prune_transient(now)
        state = max(0, min(2, int(getattr(self.config, "zone_state", 0) or 0)))
        mic = bool(getattr(self.config, "zone_mic", False))
        server = self._zone_is_server()
        mode = self._zone_mode()
        on = self._zone_on()
        master = str(getattr(self.config, "zone_master", "") or "").strip()
        if server:
            master = ""
        in_domain = bool(on and state > 0)
        joined = bool(in_domain and not server and master)
        if not in_domain:
            state = 0
        if mode != "private":
            master = ""
        mic_eff = bool(mic and state == 1 and in_domain)
        rows = self._zone_peer_rows()
        by_id = {r["node_id"]: r for r in rows}
        master_row = by_id.get(master) if master else None

        # ★ 2.54：未打开域的设备「就像这个模式从来不存在」：不进任何列表/标记，也不能被加入。
        #   本机域关闭时同样什么都不显示（不能被加入任何域，也看不到别人的域）。
        # ★ 2.75（用户第 1 条）：未加入的私域不可见 —— 公域设备只看得到公域设备；
        #   私域设备/成员只有同一私域的服务端或成员才看得到，其它私域服务端不再列出。
        all_domain_rows = ([r for r in rows if r.get("zone_on") and self._zone_row_mode(r) != ""]
                           if on else [])
        domain_rows: list[dict[str, Any]] = []
        for r in all_domain_rows:
            rm = self._zone_row_mode(r)
            if rm == "public":
                domain_rows.append(r)
                continue
            if rm != "private":
                continue
            if server and in_domain:
                if str(r.get("zone_master") or "") == self.node_id and int(r.get("zone_state") or 0) > 0:
                    domain_rows.append(r)
            elif joined:
                if r.get("node_id") == master:
                    domain_rows.append(r)
                elif (str(r.get("zone_master") or "") == master
                      and int(r.get("zone_state") or 0) > 0):
                    domain_rows.append(r)
        peers_payload: list[dict[str, Any]] = []
        for r in domain_rows:
            item = {k: r[k] for k in ("node_id", "name", "host", "platform", "online",
                                      "zone_on", "zone_state", "zone_mic",
                                      "zone_server", "zone_master",
                                      "in_whitelist", "whitelist_ok", "in_trusted",
                                      "trusted_ok")}
            item["zone_mode"] = self._zone_row_mode(r)
            peers_payload.append(item)

        public_members: list[dict[str, Any]] = []
        if in_domain and mode == "public":
            for r in domain_rows:
                if r["online"] and self._zone_row_mode(r) == "public":
                    public_members.append(dict(r, zone_mode="public", role="member",
                                               volume=self._zone_row_volume(r)))

        green: list[dict[str, Any]] = []
        if server and mode == "private":
            for r in domain_rows:
                if not r["online"]:
                    continue
                if self._zone_row_mode(r) != "private":
                    continue
                if r["zone_master"] != self.node_id or r["zone_state"] <= 0:
                    continue
                if float(self._zone_kick_hide.get(r["node_id"], 0) or 0) > now:
                    continue
                if not r["whitelist_ok"]:
                    continue
                green.append(dict(r, zone_mode="private", role="member",
                                  volume=self._zone_row_volume(r)))
        elif joined:
            if (master_row is not None and master_row["online"]
                    and self._zone_row_mode(master_row) == "private"):
                green.append(dict(master_row, zone_mode="private", role="server",
                                  volume=self._zone_row_volume(master_row)))
            for r in domain_rows:
                if r["node_id"] == master or not r["online"]:
                    continue
                if self._zone_row_mode(r) != "private":
                    continue
                if r["zone_master"] == master and r["zone_state"] > 0:
                    green.append(dict(r, zone_mode="private", role="member",
                                      volume=self._zone_row_volume(r)))

        # 可邀请名单 = 公域里的域设备（仅私域服务端用于邀请进私域）；未打开域的设备完全不出现。
        yellow: list[dict[str, Any]] = []
        if server and mode == "private":
            for r in domain_rows:
                if not r["online"] or self._zone_row_mode(r) != "public":
                    continue
                item = dict(r, zone_mode="public", volume=self._zone_row_volume(r))
                pending = None
                for inv in list(self._zone_out_invites.values()):
                    if self._zone_row_matches_targets(r, inv.get("target"), inv.get("host"),
                                                      inv.get("target_name")):
                        pending = inv
                        break
                item["invited"] = pending is not None
                item["invite_req"] = pending.get("req") if pending else None
                item["mutual"] = bool(pending and int(pending.get("wl") or 0) > 0)
                yellow.append(item)

        # ★ 2.75（用户第 1 条）：未加入的私域不可见 —— 不再把局域网内其它私域服务端列出来。
        red: list[dict[str, Any]] = []

        invites: list[dict[str, Any]] = []
        for inv in sorted(list(self._zone_invites.values()), key=lambda x: x.get("at", 0.0)):
            if inv.get("mutual"):
                continue     # ★ 2.75：互为白名单的邀请自动接受，不弹手动同意
            invites.append({
                "req": inv.get("req"), "from": inv.get("from"),
                "from_name": inv.get("from_name") or inv.get("from") or "服务端",
                "host": inv.get("host") or "",
                "age_s": round(max(0.0, now - float(inv.get("at") or now)), 1),
            })
        out_invites: list[dict[str, Any]] = []
        for inv in list(self._zone_out_invites.values()):
            out_invites.append({
                "req": inv.get("req"), "target": inv.get("target"),
                "target_name": inv.get("target_name") or inv.get("target"),
                "host": inv.get("host") or "",
            })
        applies: list[dict[str, Any]] = []
        for app in sorted(list(self._zone_applies.values()), key=lambda x: x.get("at", 0.0)):
            applies.append({
                "req": app.get("req"), "from": app.get("from"),
                "name": app.get("name") or app.get("from") or "设备",
                "host": app.get("host") or "",
            })
        applying = None
        if self._zone_out_apply:
            oa = self._zone_out_apply
            mrow = by_id.get(str(oa.get("master") or ""))
            applying = {
                "req": oa.get("req"), "master": oa.get("master"),
                "master_name": (mrow or {}).get("name") or oa.get("master_name") or oa.get("master"),
                "since_s": round(max(0.0, now - float(oa.get("since") or now)), 1),
            }

        def _list_items(values: list[str]) -> list[dict[str, str]]:
            out: list[dict[str, str]] = []
            for ident in values:
                row = self._zone_find_row(rows, ident)
                out.append({"id": ident, "label": (row or {}).get("name") or ident})
            return out

        whitelist = self._zone_clean_list(getattr(self.config, "zone_whitelist", []))
        trusted = self._zone_clean_list(getattr(self.config, "zone_trusted", []))

        alerts: list[str] = []
        if in_domain:
            if (not self.simulate and self._zone_process_loopback_spec() is None
                    and not self._zone_loopback_selector()):
                alerts.append("没有找到系统默认输出的回环采集源：域暂发不出设备媒体声。")
            if bool(mic) and state == 2:
                alerts.append("出声会自动关闭麦克风上传，避免回声/啸叫。")
            if mode == "private" and int(getattr(self.config, "zone_port", 0) or 0) <= 0:
                alerts.append("私域专用端口尚未协商/指定，暂时不能互通。")
        if server:
            if not green and not yellow:
                alerts.append("局域网里还没有其它打开域的设备；对方打开域后可在黄区邀请进私域。")
        if self._zone_apply_error:
            alerts.append(self._zone_apply_error)
        if getattr(self, "_zone_port_error", ""):
            alerts.append(str(self._zone_port_error))
        if joined and master_row is None:
            alerts.append("私域服务端暂时离线；长时间离线后会自动退出私域回到公域。")

        label = ({1: "激活", 2: "出声"}.get(state, "激活") if in_domain else "未打开")
        active_count = 0
        if in_domain:
            active_count = (1 + len(public_members)) if mode == "public" else (1 + len(green))
        try:
            local_volume = round(max(0.0, min(2.0, float(getattr(self.config, "zone_local_gain", 1.0)))), 3)
        except (TypeError, ValueError):
            local_volume = 1.0
        headphones = bool(self._zone_headphones_connected()) if in_domain else False
        listen_muted = bool(self._zone_listen_muted()) if in_domain else False
        return {
            "node_id": self.node_id,
            "local_name": str(self.name or self.node_id or "本机"),
            "on": bool(on),
            "headphones": headphones,
            "listen_muted": listen_muted,
            "local_volume": local_volume,
            "mode": mode,
            "mode_label": {"": "未打开", "public": "公域", "private": "私域"}.get(mode, "未打开"),
            "port": int(getattr(self.config, "zone_port", 0) or 0),
            "port_pref": int(getattr(self.config, "zone_port_pref", 0) or 0),
            "port_error": str(getattr(self, "_zone_port_error", "") or ""),
            "server": server,
            "master": master,
            "master_name": (master_row or {}).get("name") or "",
            "in_domain": in_domain,
            "joined": joined,
            "state": state,
            "label": label,
            "mic": mic,
            "mic_effective": mic_eff,
            "active_count": active_count,
            "public_members": public_members,
            "peers": peers_payload,
            "yellow": yellow,
            "green": green,
            "red": red,
            "invites": invites,
            "out_invites": out_invites,
            "applies": applies,
            "applying": applying,
            "whitelist": whitelist,
            "whitelist_items": _list_items(whitelist),
            "whitelist_mode": bool(whitelist),
            "trusted": trusted,
            "trusted_items": _list_items(trusted),
            "trusted_mode": bool(trusted),
            "alerts": alerts,
            "source": ("含麦克风（设备媒体声 + 麦克风）" if mic_eff else "设备媒体声（系统默认输出）")
                      if in_domain else "",
        }

    def _zone_tick(self) -> None:
        """私域维护：邀请/申请重发、超时清理、踢出重试、服务端离线自动退出。"""
        now = time.monotonic()
        self._zone_prune_transient(now)
        rows = self._zone_peer_rows()
        by_id = {r["node_id"]: r for r in rows}
        for key, inv in list(self._zone_out_invites.items()):
            row = by_id.get(str(inv.get("target") or ""))
            if (row is not None and row["online"] and row["zone_master"] == self.node_id
                    and row["zone_state"] > 0):
                self._zone_out_invites.pop(key, None)
                self.note("「%s」已加入私域" % (row.get("name") or inv.get("target_name") or "设备"))
                continue
            if now - float(inv.get("created") or now) > 30.0:
                self._zone_out_invites.pop(key, None)
                self.note("邀请「%s」超时未回应，已自动取消"
                          % (inv.get("target_name") or inv.get("target") or "设备"))
                continue
            if now - float(inv.get("last_sent") or 0.0) >= 1.5:
                host = (row or {}).get("host") or inv.get("host") or ""
                if host:
                    self._zone_send({"t": "zone_invite", "req": inv["req"],
                                     "port": int(getattr(self.config, "zone_port", 0) or 0),
                                     "wl": int(inv.get("wl") or 0)},
                                    inv.get("target") or "", host,
                                    (row or {}).get("audio_port") or inv.get("audio_port") or 0)
                    inv["last_sent"] = now
        # ★ 2.75（用户第 3 条）：互为白名单（服务端白名单含本机 + 本机可信名单含服务端）
        #   的邀请像「智连」一样自动接受，不再等用户手动点同意。
        for key, inv in list(self._zone_invites.items()):
            if inv.get("mutual"):
                try:
                    who = inv.get("from_name") or inv.get("from") or "服务端"
                    self.zone_respond_invite(inv.get("req", key), True)
                    self.note("已按互为白名单自动接受「%s」的私域邀请（类似智连）" % who)
                except Exception as exc:
                    self._note_once("自动接受私域邀请失败：%s" % exc)
        oa = self._zone_out_apply
        if oa:
            master = str(oa.get("master") or "")
            row = by_id.get(master)
            if row is None or not row["online"] or not row["zone_server"]:
                self._zone_out_apply = None
                self._zone_apply_error = "申请加入失败：该私域服务端已离线或已关闭"
                self.note(self._zone_apply_error)
            elif now - float(oa.get("since") or now) > 25.0:
                self._zone_out_apply = None
                self._zone_apply_error = "申请加入超时（服务端未处理），请稍后重试"
                self.note(self._zone_apply_error)
            elif now - float(oa.get("last_sent") or 0.0) >= 1.5:
                self._zone_send({"t": "zone_apply", "req": oa["req"]},
                                master, row.get("host") or oa.get("host") or "",
                                row.get("audio_port") or oa.get("audio_port") or 0)
                oa["last_sent"] = now
        for key, kick in list(self._zone_kicks.items()):
            row = by_id.get(str(kick.get("target") or key))
            if (row is None or not row["online"] or row["zone_master"] != self.node_id
                    or row["zone_state"] <= 0):
                self._zone_kicks.pop(key, None)
                continue
            if now > float(kick.get("until") or 0.0):
                self._zone_kicks.pop(key, None)
                self._zone_kick_hide.pop(key, None)
                continue
            if now - float(kick.get("last_sent") or 0.0) >= 1.5:
                self._zone_send({"t": "zone_kick", "req": kick["req"],
                                 "reason": kick.get("reason") or ""},
                                kick.get("target") or "", row.get("host") or kick.get("host") or "",
                                row.get("audio_port") or 0)
                kick["last_sent"] = now
        if self._zone_is_server() and getattr(self.config, "zone_whitelist", []):
            for row in rows:
                if (row["online"] and row["zone_master"] == self.node_id
                        and row["zone_state"] > 0 and not row["whitelist_ok"]
                        and row["node_id"] not in self._zone_kicks):
                    self._zone_kick_target(row, "不在私域白名单")
        if self._zone_joined():
            master = str(self.config.zone_master or "")
            row = by_id.get(master)
            if row is None or not row["online"]:
                self._zone_master_not_server_since = 0.0
                if not self._zone_master_missing_since:
                    self._zone_master_missing_since = now
                elif now - self._zone_master_missing_since >= 12.0:
                    self._zone_master_missing_since = 0.0
                    self.zone_leave(notify=False, persist=True,
                                    note_text="私域服务端已离线，本机退出私域回到公域")
            elif not row["zone_server"]:
                self._zone_master_missing_since = 0.0
                if not self._zone_master_not_server_since:
                    self._zone_master_not_server_since = now
                elif now - self._zone_master_not_server_since >= 4.0:
                    self._zone_master_not_server_since = 0.0
                    self.zone_leave(notify=False, persist=True,
                                    note_text="私域服务端已关闭，本机退出私域回到公域")
            else:
                self._zone_master_missing_since = 0.0
                self._zone_master_not_server_since = 0.0
        if self._zone_is_server() and self._zone_mode() == "private":
            if now - float(getattr(self, "_zone_port_notify_at", 0.0) or 0.0) >= 2.5:
                self._zone_port_notify_at = now
                try:
                    self._zone_notify_port()
                except Exception:
                    pass
        try:
            self._zone_follow_theme()
        except Exception as exc:
            self._note_once('域内主题跟随出错（已忽略）：%s' % exc)
        try:
            self._zone_relay_tick()
        except Exception as exc:
            self._note_once('域中继名单广播出错（已忽略）：%s' % exc)

    def _broadcast_sources(self) -> list[str]:
        """广播真正允许使用的音源：配置清单里、扣除「已排除」的那些。

        空列表 = 用户还没选音源，广播必须彻底不发（不建规则、不建会话、0 包），
        绝不回落到本机默认桌面混音。
        """
        excluded = {str(s).strip() for s in getattr(self.config, "broadcast_excluded", [])}
        return [str(s).strip() for s in self.config.channel_sources
                if str(s).strip() and str(s).strip() not in excluded]

    @staticmethod
    def _is_system_sound_token(name: Any) -> bool:
        return str(name or "").strip().lower() in ("@system", "system", "系统声音")

    def _resolve_channel_selectors(self, names: list[str]) -> list[str]:
        """把广播音源里的特殊标记 `@system` 解析成当前系统默认输出的回环端点。

        ★ 2.76（用户第 2 条）：广播页只保留一张「系统声音（跟随系统默认输出）」卡，
        不再把每个扬声器/耳机的 loopback 都列成一张卡。
        """
        out: list[str] = []
        for raw in names or []:
            name = str(raw).strip()
            if not name:
                continue
            if self._is_system_sound_token(name):
                dev = ""
                try:
                    # 「跟随系统默认输出」：优先当前默认输出的回环端点，其次默认输出本身。
                    dev = (self._default_loopback_name() or self._default_render_name()
                           or self._pick_live_capture())
                except Exception:
                    dev = ""
                if not dev:
                    try:
                        dev = str(self.default_source_spec().get("device") or "")
                    except Exception:
                        dev = ""
                if dev:
                    out.append(dev)
                continue
            out.append(name)
        return out

    def effective_routes(self) -> list[dict[str, Any]]:
        """The table plus the synthesised channel rules (never persisted)."""
        # ★ 2.75（用户第 2 条）：开启域/私域时不走点对点与广播，只保留域合成规则。
        return self._route_service.effective_routes()

    def broadcast_receiver_state(self) -> dict[str, Any]:
        """广播页的「谁在听 / 谁在播 / 本机有没有送出去」。

        ★ 2.42.1：只报能证明的东西，不按"我发了"推断"对方在听"。
          · 本机侧：广播发送会话数、已发包数、已发字节（`channel` 前缀会话）；
          · 对端侧：对端 T_STATS 里自报的 `recv/streams`（最近 15 秒有效）；
          · 状态：已收听 / 未收听 / 被拒 / 离线。
        老版本对端不上报时写"对端未上报"，不编造。
        """
        now = time.monotonic()
        sessions: list[Any] = []
        try:
            for session in list(self.sender.sessions.values()):
                route_id = str(getattr(session, "route_id", "") or "")
                if route_id.split("|", 1)[0] == CHANNEL_ROUTE_ID:
                    sessions.append(session)
        except Exception:
            sessions = []
        packets = sum(int(getattr(s, "packets_sent", 0) or 0) for s in sessions)
        bytes_sent = sum(int(getattr(s, "bytes_sent", 0) or 0) for s in sessions)
        per_target: dict[str, dict[str, int]] = {}
        for session in sessions:
            # ★ 2026-12-18（深度找 bug）：优先用创建会话时记下的目标 node_id
            #   （真实会话的 session.node_id 是本机 id，不是对端）。
            key = str(getattr(session, "target_node_id", "") or getattr(session, "node_id", "") or "")
            if not key:
                continue
            acc = per_target.setdefault(key, {"packets": 0, "bytes": 0})
            acc["packets"] += int(getattr(session, "packets_sent", 0) or 0)
            acc["bytes"] += int(getattr(session, "bytes_sent", 0) or 0)
        rows: list[dict[str, Any]] = []
        try:
            peers = list(self.registry.snapshot() or [])
        except Exception:
            peers = []
        for peer in peers:
            node_id = str(peer.get("node_id") or "")
            if not node_id:
                continue
            name = str(peer.get("name") or node_id)
            host = str(peer.get("host") or "")
            age_s = float(peer.get("age_s") or 0.0)
            online = bool(peer.get("online", age_s <= 90.0))
            report: dict[str, Any] | None = None
            try:
                keys = [node_id]
                for extra in ("device_id", "instance_id"):
                    value = str(peer.get(extra) or "")
                    if value:
                        keys.append(value)
                keys.extend(str(a) for a in (peer.get("alias_ids") or []) if a)
                for key in keys:
                    item = self._peer_rx_report.get(key)
                    if item and (report is None
                                 or float(item.get("at") or 0) > float(report.get("at") or 0)):
                        report = item
            except Exception:
                report = self._peer_rx_report.get(node_id)
            fresh = bool(report and now - float(report.get("at") or 0) <= 15.0)
            ack = None
            try:
                ack = self._peer_listen_ack.get(node_id)
            except Exception:
                ack = None
            rejected = bool(ack and str(ack.get("action") or "") == "reject"
                            and time.time() - float(ack.get("at") or 0) <= 30.0)
            if fresh and str(report.get("listen_action") or "") == "reject":
                rejected = True
            # ★ 2.46.29：新对端分别上报全部流与广播流。广播页只能用后者，
            #   否则同机的点对点流会被误认成“已收听广播”。旧对端没有
            #   channel_* 字段，继续使用原 recv/streams 以保持兼容。
            has_channel_detail = fresh and (
                "channel_recv" in report or "channel_streams" in report)
            if has_channel_detail:
                recv = int(report.get("channel_recv") or 0)
                streams = int(report.get("channel_streams") or 0)
            else:
                recv = int(report.get("recv") or 0) if fresh else 0
                streams = int(report.get("streams") or 0) if fresh else 0
            if rejected:
                state = "被拒"
                detail = "对端明确拒绝了这条广播/收听请求"
            elif fresh and streams > 0 and recv > 0:
                state = "已收听"
                detail = "对端上报：已收到 %d 包、%d 条流" % (recv, streams)
            elif fresh and streams > 0:
                state = "未收听"
                detail = "对端上报 streams=%d 但 recv=0：流建立了，包没到（网络/防火墙）" % streams
            elif fresh:
                state = "未收听"
                detail = "对端上报 streams=0：流未建立（手机没在收这条广播）"
            else:
                state = "未收听"
                detail = "对端未上报接收统计（不能确认它在听）"
            sent = per_target.get(node_id) or {}
            rows.append({
                "node_id": node_id, "name": name, "host": host,
                "online": online, "age_s": round(age_s, 1),
                "state": state, "detail": detail,
                "recv": recv, "streams": streams,
                "reported_age_s": (round(now - float(report.get("at") or 0), 1)
                                   if fresh else None),
                "sent_packets": int(sent.get("packets") or 0),
                "sent_bytes": int(sent.get("bytes") or 0),
            })
        order = {"已收听": 0, "被拒": 1, "未收听": 2}
        # ★ 2.42.1：手动添加的地址和信标发现的同一台设备会各占一行；按
        #   （名字, 主机）合并，保留状态更好的那条，避免"一台手机两张卡"。
        merged: dict[tuple[str, str], dict[str, Any]] = {}
        for row in rows:
            key = (str(row.get("name") or ""), str(row.get("host") or ""))
            prev = merged.get(key)
            if prev is None:
                merged[key] = row
                continue
            prev["sent_packets"] = int(prev.get("sent_packets") or 0) + int(row.get("sent_packets") or 0)
            prev["sent_bytes"] = int(prev.get("sent_bytes") or 0) + int(row.get("sent_bytes") or 0)
            if order.get(str(row.get("state")), 3) < order.get(str(prev.get("state")), 3):
                prev.update({k: row.get(k) for k in
                             ("node_id", "state", "detail", "recv", "streams",
                              "reported_age_s", "online", "age_s")})
        rows = list(merged.values())
        rows.sort(key=lambda r: (0 if r.get("online") else 1,
                                 order.get(str(r.get("state")), 3),
                                 str(r.get("name") or "")))
        return {
            "broadcast": bool(self.config.broadcast),
            "sessions": len(sessions),
            "packets": packets,
            "bytes": bytes_sent,
            "targets": len(per_target),
            "receiver_list": rows,
        }

    def channel_broadcaster_state(self) -> list[dict[str, Any]]:
        """★ 2.46.25（用户 图1）：正在广播的设备，以及本机听不听它。

        方向和 `broadcast_receiver_state()` 相反：
          · receiver_list = 谁在听**我**的广播；
          · 本清单       = 谁在广播、**我**听不听它（点一下切换）。
        只列对端自己声明 `broadcast=true` 的设备（信标/STATS，10 秒内有效），
        不把"在线但没广播"的设备混进来 —— 那种设备没有声音可听。
        """
        try:
            peers = list(self.registry.snapshot() or [])
        except Exception:
            peers = []
        rows: list[dict[str, Any]] = []
        for peer in peers:
            node_id = str(peer.get("node_id") or "")
            if not node_id:
                continue
            declared = self._peer_send_mode_for(node_id)
            if declared is None or not bool(declared[1]):
                continue
            # ★ 2.46.28：与收包过滤、统计回报共用同一套身份解析。这里原来只
            #   看快照里的 node_id/device_id/instance_id/alias_ids，漏掉 host、
            #   旧路由身份和 _node_id_for_host() 的兜底；配置里留下这些历史键时，
            #   会显示“在听”却实际拒收（或反过来）。
            is_muted = self._channel_peer_is_muted(node_id)
            rows.append({
                "node_id": node_id,
                "name": str(peer.get("name") or node_id),
                "host": str(peer.get("host") or ""),
                "online": bool(peer.get("online", float(peer.get("age_s") or 0.0) <= 90.0)),
                "age_s": round(float(peer.get("age_s") or 0.0), 1),
                # enabled = 用户的偏好（蓝色 = 听）；listening = 此刻真的在收。
                "enabled": not is_muted,
                "muted": is_muted,
                "listening": bool(self.config.listen) and not is_muted,
            })
        rows.sort(key=lambda r: (0 if r.get("online") else 1, str(r.get("name") or "")))
        return rows

    def channel_state(self) -> dict[str, Any]:
        """频道的实时状态，含"每个音源现在到底能不能用、广播会不会真的发出声音"。

        以前这里只有四个布尔值/数字，面板上"广播开着、上行 0 kbps"是看不出原因的；
        用户把手机上那台设备选成音源时，唯一的反馈就是"没有声音"。判定结论由
        `channel_sources_report()` 统一给出，面板和引擎日志用的是同一套口径。
        """
        report = self.channel_sources_report()
        # ★ 2.42.1：广播接收端清单 + 本机发送证据（同一次采样，避免两个数字对不上）。
        broadcast = self.broadcast_receiver_state()
        if self._zone_active():
            # ★ 2.75（用户第 2、6 条）：域开启时广播/听广播不可用；域内全双工流量不是广播。
            return {
                "broadcast": False,
                "listen": False,
                "gain": round(float(self.config.channel_gain), 3),
                "send_gain": round(float(getattr(self.config, "broadcast_gain", 1.0)), 3),
                "id": CHANNEL_ROUTE_ID,
                "zone_active": True,
                "zone_mode": self._zone_mode(),
                "sources": report.get("sources", []),
                "usable": False,
                "missing": report.get("missing", []),
                "excluded": report.get("excluded", []),
                "effective": [],
                "live": [],
                "will_send": False,
                "receivers": 0,
                "broadcast_blocked": "域开启中：点对点与广播不可用（由域全双工接管）",
                "broadcast_sent": {"sessions": 0, "packets": 0, "bytes": 0, "targets": 0},
                "receiver_list": [],
                "broadcasters": [],
                "channel_muted": sorted(self._channel_muted_keys()),
                "legacy_peers": [],
                "warnings": ["域开启中：点对点、广播与蓝牙已关闭；域内设备自动互通"],
                "switch": None,
            }
        return {
            "broadcast": bool(self.config.broadcast),
            "listen": bool(self.config.listen),
            "gain": round(float(self.config.channel_gain), 3),
            "send_gain": round(float(getattr(self.config, "broadcast_gain", 1.0)), 3),
            "id": CHANNEL_ROUTE_ID,
            # 配置里每个音源的判定（能不能用、为什么不能、现在有没有数据）
            "sources": report["sources"],
            "usable": report["usable"],
            "missing": report["missing"],
            "excluded": report["excluded"],
            # 广播真正会去采的设备，以及其中现在真的在出音频的
            "effective": report["effective"],
            "live": report["live"],
            # 广播现在会不会真的发出音频（含"一个字节都不会发"的人话警告）
            "will_send": report["will_send"],
            "receivers": report["receivers"],
            # ★ 2.42.2：为什么没在广播（空音源 = 0 包，绝不回落桌面）。
            "broadcast_blocked": (
                "未选音源：不广播任何东西（发送 0 包）"
                if self.config.broadcast and not report["configured"]
                else ("音源当前不可用：不广播（发送 0 包）"
                      if self.config.broadcast and not report["will_send"] else "")),
            # 本机广播到底送出去没有：会话 / 包 / 字节 / 目标数。
            "broadcast_sent": {
                "sessions": int(broadcast["sessions"]),
                "packets": int(broadcast["packets"]),
                "bytes": int(broadcast["bytes"]),
                "targets": int(broadcast["targets"]),
            },
            # 每个已知对端的广播接收状态（已收听 / 未收听 / 被拒 / 离线）。
            "receiver_list": list(broadcast["receiver_list"]),
            # ★ 2.46.25：正在广播的设备（本机逐台听/不听）。与 receiver_list 方向相反。
            "broadcasters": self.channel_broadcaster_state(),
            "channel_muted": sorted(self._channel_muted_keys()),
            # ★ 2.42.3（第 1 条）：在线但没有广播端口的老版本对端。
            #   广播开着时它们收不到（本版不回落 47831），界面必须把名字列出来 —— 不默默静音。
            "legacy_peers": self._legacy_broadcast_peers() if self.config.broadcast else [],
            "warnings": report["warnings"],
            # 最近一次"自动换了一台设备"的记录。不能静默：用户手动选过设备时更要写清楚。
            "switch": (dict(self._last_capture_switch,
                            age_s=round(time.time() - float(self._last_capture_switch.get("at") or 0), 1))
                       if self._last_capture_switch else None),
        }

    def apply_routes(self) -> None:
        """把"现在该收谁、该送谁"对齐到路由表上。

        ★ 2026-10-16 真机崩溃后的**同线程重入保护**（WER 记录：Audio Mixing v1.31.exe /
        audiomixing_launcher.dll / 0xC00000FD = 栈溢出，崩在用户拖音量那几分钟里）。
        这条路原来是一条**同步递归回路**：
            set_routes() → apply_routes() → _handle_peer_requests()
              → _grant_listen_request() / _apply_shared_gain() / _revoke_auto_listen()
              → set_routes() → …
        手机每 2 秒一条 T_STATS（带 want_listen + gain/gain_rx），只要有一条"新"消息，
        内层就把同一批消息**再处理一遍**、又改一次路由表、再进一层；探针实测嵌套到
        **198 层**。源码运行时 Python 只是慢（每条控制消息白跑几百遍完整 reconcile ——
        这正是用户说的"调音量反应很久"），Nuitka 打包版每帧占的 C 栈更大，
        1MB 线程栈当场撑爆 → 应用直接消失，用户看到的就是"调音量时电脑端应用重启"。

        只挡**同一条线程**里的重入（别的线程——HTTP 面板那条——照旧能进来）：
        外层这一轮马上会带着新的路由表把收发两端 reconcile 完（_handle_peer_requests
        在 desired_senders() 之前执行），所以被挡掉的内层调用不会漏掉任何事。
        """
        tl = getattr(self, "_apply_tls", None)
        if tl is None:
            tl = self._apply_tls = threading.local()
        if getattr(tl, "on", False):
            self._apply_reentered = int(getattr(self, "_apply_reentered", 0)) + 1
            return
        # ★ 2.54.12：别的线程（HTTP 面板 / 维护循环 / 统计回调）必须串行等待，
        #   否则会并发 _start_sink 泄漏播放渲染线程（听感：电音、双份错位）。
        with self._apply_lock:
            tl.on = True
            started = time.monotonic()
            try:
                self._apply_routes_once()
            finally:
                tl.on = False
                self._apply_ms = (time.monotonic() - started) * 1000.0

    def recover_audio(self) -> dict[str, Any]:
        """重开所有本机播放端（等同在 Windows 声音里切换一次输出）。"""
        with self._apply_lock:
            return self._recover_audio_locked()

    def _recover_audio_locked(self) -> dict[str, Any]:
        """重开所有本机播放端（内置实现；调用方必须已持有 _apply_lock）。

        ★ 2026-10-26 用户：其他终端（蓝牙/WiFi）连上后没声音，去 Windows 声音里
          切换几下输出就恢复，至少 7 个版本如此。自动看门狗会处理“打开着但不再
          消费”的端点；这个按钮/接口是兜底：用户不用再进 Windows 设置，点一下
          就把每一路播放端、本机广播监听全部按当前默认输出重新打开。
        """
        stopped: list[str] = []
        for rid in list(self.sinks.keys()):
            engine = self.sinks.get(rid)
            if engine is None:
                continue
            if getattr(engine, "feeds_into", None) is not None:
                self.sinks.pop(rid, None)
                stopped.append(rid)
                continue
            self._stop_sink(rid)
            stopped.append(rid)
        loop_stopped = False
        if self._loop is not None:
            try:
                self._loop.stop()
            except Exception:
                pass
            self._loop = None
            self._loop_key = None
            loop_stopped = True
        self.refresh_devices(force=True)
        self.apply_routes()
        active = sum(1 for e in self.sinks.values()
                     if getattr(e, "feeds_into", None) is None)
        self.note("手动恢复声音：重开 %d 路播放端（已停 %d 路）%s"
                  % (active, len(stopped), "，并重建本机广播监听" if loop_stopped else ""))
        return {
            "ok": True,
            "stopped": stopped,
            "restarted": active,
            "loop_stopped": loop_stopped,
            "loop_restarted": self._loop is not None,
        }

    def _sender_audio_gain(self, rule: dict[str, Any]) -> float:
        """★ 2026-12-28：这条发送路由在编码前要乘的样本增益。

        只有频道广播（kind=broadcast）使用 config.broadcast_gain（0–8，默认 1.0）；
        点对点、私域等其它路由一律 1.0 —— 不改原有 gain / 协议语义，也不动本机接收增益。
        """
        if rule.get('kind') != 'broadcast':
            return 1.0
        try:
            g = float(getattr(self.config, 'broadcast_gain', 1.0))
        except (TypeError, ValueError):
            g = 1.0
        return max(0.0, min(8.0, g))

    def _apply_routes_once(self) -> None:
        self.last_reconcile_at = time.time()
        self._track_peer_liveness()
        self._refresh_stream_identities()
        self._handle_peer_requests()
        self._apply_pending_auto_listen()
        self._sweep_auto_listen_hangs()
        self._apply_identity_merges()
        wanted = self.desired_senders()
        try:
            self._apply_send_mute(wanted)
        except Exception as exc:
            self.last_error = "%s: %s" % (type(exc).__name__, exc)
        wanted_ids = {rid for rid, _t, _r in wanted}
        for rid in list(self.sender.sessions.keys()):
            if rid not in wanted_ids:
                self.sender.remove(rid)
                try:
                    getattr(self, '_session_first_seen', {}).pop(rid, None)
                    getattr(self, '_session_seen_obj', {}).pop(rid, None)
                except Exception:
                    pass
                entry = self._senders_blocked.get(rid)
                if isinstance(entry, dict) and entry.get('source_error'):
                    self._senders_blocked.pop(rid, None)
                self.note('stopped sender %s' % rid)
        for rid, target, rule in wanted:
            spec = self._source_spec_for(rule)
            target_port = self._send_target_port(rule, target)
            # ★ 2026-12-28：只有频道广播吃「广播发送增益」；点对点/域路由保持 1.0。
            send_gain = self._sender_audio_gain(rule)
            source_key = str(spec.get('backend')), str(spec.get('device'))
            resolved_key = self._resolved_source_key(spec)
            session = self.sender.get(rid)
            # ★ 2.42.3：协商档位变了（切档/对端上下线）也要重建会话，否则 frames_per_packet
            #   这些参数只在创建时生效，面板显示"已切档"而实际没变。
            # ★ 2.46.3：codec 必须和创建会话时用同一个 codec_for_target；帧长也要按
            #   目标**实际**编码算（Android PCM16 只认 480 帧），否则会每轮重建会话。
            want_q = quality.negotiate(self.local_quality(), getattr(target, 'quality', ''))
            qprof = quality.profile(want_q)
            want_codec = codec_for_target(
                proto.CODEC_BY_NAME.get(rule['codec'], proto.CODEC_PCM_S16),
                getattr(target, 'platform', ''),
                bool(getattr(target, 'opus', False)),
            )
            want_frames = frames_for_target(
                int(qprof['frames_per_packet']), want_codec,
                getattr(target, 'platform', ''))
            have_codec = (int(getattr(session, 'request_codec',
                                      getattr(session, 'codec', -1)))
                          if session is not None else -1)
            expect_frames = frames_for_target(
                int(qprof['frames_per_packet']),
                int(getattr(session, 'codec', want_codec)) if session is not None else want_codec,
                getattr(target, 'platform', ''))
            same_target = (session is not None and not sender_session_dead(session)
                           and session.host == target.host
                           and session.port == target_port
                           and have_codec == int(want_codec)
                           and int(getattr(session, 'frames_per_packet', -1)) == int(expect_frames))
            if same_target and getattr(session, 'source_resolved', None) == resolved_key:
                if session.gain != rule['gain']:
                    session.gain = rule['gain']
                # ★ 2026-12-28：广播发送增益改了要原地生效，不能等会话重建（否则断流）。
                if abs(float(getattr(session, 'audio_gain', 1.0)) - send_gain) > 1e-6:
                    session.audio_gain = send_gain
                if getattr(session, 'target_node_id', None) != target.node_id:
                    session.target_node_id = target.node_id
                # ★ 2.54.13：均衡↔高音质 帧长/编码完全相同，只有码率/复杂度不同。
                #   以前这里要求 quality_preset 相等，自动音质每切一次档就把所有发送会话
                #   连同采集源重建一遍 → 对端 0.5~3 秒无声。现在原地更新编码器，不断流。
                if getattr(session, 'quality_preset', None) != want_q:
                    upd = getattr(session, 'set_audio_quality', None)
                    if callable(upd):
                        try:
                            upd(int(qprof['opus_bitrate']), int(qprof['opus_complexity']))
                        except Exception:
                            pass
                    session.quality_preset = want_q
                continue
            if session is not None:
                if sender_session_dead(session):
                    self._note_once('发送端 %s 没有启动，已自动重建' % rid)
                self.sender.remove(rid)
                try:
                    getattr(self, '_session_first_seen', {}).pop(rid, None)
                    getattr(self, '_session_seen_obj', {}).pop(rid, None)
                except Exception:
                    pass
            source = None
            try:
                source = self._open_source(spec)
            except Exception as exc:
                # ★ 2026-11-06（第 3 条）：音源打不开时**不能**继续往下走。
                #   原来失败后 `source` 没赋值，下一行 `SenderSession(source…)` 会抛
                #   UnboundLocalError，整个 reconcile 停摆，界面只看到"没声音"。
                fallback = self._best_loopback_selector()
                if fallback and str(fallback) != str(spec.get('device', '')):
                    try:
                        retry = dict(spec)
                        retry['device'] = fallback
                        source = self._open_source(retry)
                        spec = retry
                        source_key = str(spec.get('backend')), str(spec.get('device'))
                        resolved_key = self._resolved_source_key(spec)
                        self.last_error = ''
                        self.note('音源「%s」打不开（%s），已临时改用「%s」' % (
                            str(rule.get('source_device') or '@default'), str(exc), str(fallback)))
                    except Exception as exc2:
                        self.last_error = f'cannot open source {spec!s}: {exc2!s}'
                else:
                    self.last_error = f'cannot open source {spec!s}: {exc!s}'
                if source is None:
                    self.note(self.last_error)
                    text = ('送声失败：音源「%s」打不开（%s）。'
                            '请确认这块输出设备还连着、并且不是被独占；或换一块正在出声的输出设备。'
                            % (str(rule.get('source_device') or spec.get('device') or '@default'), self.last_error))
                    self._senders_blocked[rid] = {
                        'session_key': rid, 'route_id': rid, 'node_id': target.node_id,
                        'name': target.name, 'host': target.host, 'source_error': True,
                        'source_device': str(rule.get('source_device') or spec.get('device') or ''),
                        'text': text,
                    }
                    continue
            codec = want_codec
            # ★ 2.42.3：每条会话按「本机 vs 这台对端」协商出来的较低档取参数。
            #   frames_per_packet / Opus 码率与复杂度都真的接进编码链路，不只是面板数字。
            # ★ 2.46.3：Android 的 PCM16 只能 480 帧/包，帧长按 frames_for_target 收敛。
            session = SenderSession(source, target.host, target_port, codec=codec, gain=rule['gain'], audio_gain=send_gain, node_id=self.node_id, node_name=self.name, source_name=source.name if hasattr(source, 'name') else spec.get('device', ''), route_id=rid, origin_id=self.origin_id if bool(getattr(target, 'ext', False)) else 0, hop=0, frames_per_packet=int(want_frames), opus_bitrate=int(qprof['opus_bitrate']), opus_complexity=int(qprof['opus_complexity']))
            session.quality_preset = want_q
            session.request_codec = want_codec
            session.source_key = source_key
            session.source_resolved = resolved_key
            try:
                getattr(self, '_session_first_seen', {}).pop(rid, None)
                getattr(self, '_session_seen_obj', {}).pop(rid, None)
            except Exception:
                pass
            # ★ 2026-12-18（深度找 bug）：`SenderSession.node_id` 是**本机** node_id
            #   （用于派生稳定的 ssrc，同一发送端+路由重启后不变）；对端身份必须单独记。
            #   以前 `_send_peer_stats` / `broadcast_receiver_state` 拿 `session.node_id`
            #   当对端 id，真实会话里它永远是本机 id —— 所有发送会话挤进同一个键、
            #   同一条统计被发两遍（一遍 sending=true 一遍 sending=false），
            #   want_listen 用本机 id 查「智连」永远为假，多目标时只剩最后一台能收到。
            session.target_node_id = target.node_id
            if not session.supported:
                self.note('codec %s unavailable, falling back to pcm_s16' % rule['codec'])
                session.codec = proto.CODEC_PCM_S16
                session._encoder = __import__('audiomixing.proto', fromlist=['x']).encode_pcm_s16
                # ★ 2.46.3：Opus 不可用时实际走 PCM16，帧长必须跟着回到 Android 能收的档。
                session.frames_per_packet = frames_for_target(
                    int(qprof['frames_per_packet']), proto.CODEC_PCM_S16,
                    getattr(target, 'platform', ''))
            try:
                self.sender.add(rid, session)
                # 送声恢复后只清掉"音源打不开"这一类提示；
                # 「对端消失/smart_blocked」的原因要保留给面板解释为什么没在送。
                entry = self._senders_blocked.get(rid)
                if isinstance(entry, dict) and entry.get('source_error'):
                    self._senders_blocked.pop(rid, None)
                self.note('sending %s -> %s:%d (%s)' % (rid, target.host, target_port, target.name))
                # ★ 2026-11-04（第 11 条）：一开始送就**立刻**把 listen_req 推给对端，
                #   不再等 `_send_peer_stats` 那 2 秒一次的节流 —— 手机开智连后应当
                #   在第一个音频包前后就开始收，而不是二十秒后。
                self.push_peer_stats_now()
            except Exception as exc:
                self.last_error = f'sender {rid!s} failed: {exc!s}'
                self.note(self.last_error)
            continue
        desired = self.desired_sinks()
        for rid in list(self.sinks.keys()):
            if rid not in desired:
                engine = self.sinks.get(rid)
                feeds = getattr(engine, 'feeds_into', None)
                if feeds is not None:
                    extra = getattr(feeds, 'extra_routes', None)
                    if extra and rid in extra:
                        extra.remove(rid)
                    self.sinks.pop(rid, None)
                    self.note(f'sink {rid!s} 不再复用 {feeds.route_id!s} 的设备')
                    continue
                self._stop_sink(rid)
                self.note('closed sink %s' % rid)
        for rid, entry in desired.items():
            rule = entry['rule']
            spec = self._sink_spec_for(rule)
            wanted_selector = str(spec.get('device') or '')
            engine = self.sinks.get(rid)
            if engine is not None and engine.device_selector != wanted_selector:
                explicit = bool((rule.get('sink_device') or '').strip()) or (self.config.sink_device or '').strip().lower() not in ('', 'default', '@default')
                if not explicit and not wanted_selector:
                    wanted_selector = engine.device_selector
                elif not explicit and self._same_endpoint(engine.device_selector, wanted_selector):
                    wanted_selector = engine.device_selector
                else:
                    self._stop_sink(rid)
                    self.note(f'sink {rid!s} moved to {wanted_selector or '?'!s}')
                    engine = None
            if engine is not None and not getattr(engine, 'reopen_requested', False) and engine.thread is not None and not engine.thread.is_alive() and not engine.stop_event.is_set() and time.monotonic() - engine.started_ns > 1.0:
                engine.reopen_requested = True
                engine.last_reopen_reason = '渲染线程已退出'
            if engine is not None and getattr(engine, 'reopen_requested', False):
                reason = engine.last_reopen_reason or '端点停止消费'
                count = engine.recoveries
                self._stop_sink(rid)
                engine = self._start_sink(rid, rule)
                if engine is not None:
                    engine.recoveries = count + 1
                    engine.last_reopen_reason = reason
                    self._note_once('播放端卡住（%s），已自动重开设备' % reason)
                    self.note('sink %s auto-reopened (%s) #%d' % (rid, reason, engine.recoveries))
            if engine is None:
                shared = None
                for other in list(self.sinks.values()):
                    if other is engine or getattr(other, 'feeds_into', None) is not None:
                        continue
                    if wanted_selector:
                        if self._same_endpoint(other.device_selector, wanted_selector):
                            shared = other
                            break
                        continue
                    if other.device_selector:
                        continue
                    shared = other
                    break
                if shared is not None:
                    extra = getattr(shared, 'extra_routes', None)
                    if extra is None:
                        extra = []
                        shared.extra_routes = extra
                    if rid not in extra:
                        extra.append(rid)
                    self.sinks[rid] = _SinkFeed(rid, wanted_selector, shared)
                    self.note(f'sink {rid!s} 复用 {shared.route_id!s} 的设备 {wanted_selector or '默认'!s}')
                    continue
                if wanted_selector:
                    if any((self._same_endpoint(wanted_selector, s) for s in self._capture_selectors())):
                        # ★ v2.26 第 4 条：这句原来是英文，用户看不懂也不知道该做什么。
                        #   改成中文 + 两个明确处置：换输出设备；或者"当前没开采集"就忽略。
                        self.note("提示：输出设备「%s」同时也是本机默认的采集设备。"
                                  "如果你正开着「广播我的声音」或本机广播监听（采集在跑），"
                                  "对方会听到自己的回音 —— 请换一个输出设备；"
                                  "当前没有开采集的话，这条提示可以忽略。" % wanted_selector)
                engine = self._start_sink(rid, rule)
                if engine is None:
                    continue
            self._apply_sink_gain(engine, rule)
            continue
        self._apply_stream_volume()
        self._reattach_stream_routes()
        try:
            from .audio.backends import netmic as _netmic
            _netmic.set_jitter_ms(getattr(self.config, 'netmic_jitter_ms', 50))
        except Exception:
            pass
        self._auto_play_sources()
        self.hub.reap()
        for name in self.hub.health():
            self._note_once('音源「%s」一直没有产出音频数据（已自动重建采集）。常见原因：这块设备当前没有在播放声音、被其它程序独占、已经被拔出或断开、或者它是虚拟设备而没有在推流。如果持续如此，请在控制台的音源清单里确认选中的就是你正在使用的那一块。' % name)
        self._apply_local_loop()
        self._send_peer_stats()
        self._track_dead_captures()
        self._recover_stalled_capture()
        try:
            self._touch_bt_audio_beat()
        except Exception as exc:
            self._note_once('蓝牙心跳刷新出错（已忽略）：%s' % exc)
        self._sample_quality()
        try:
            from . import bluetooth as _bt_refresh
            # ★ 2.54.29：后台刷新，不阻塞 apply_routes/reconcile 线程；周期 20→60 秒。
            _bt_refresh.request_refresh_async(
                max_age=600.0 if _bt_refresh.held_count() else 60.0)
            try:
                loop = getattr(self, '_loop', None)
                if loop is not None:
                    info = loop.describe() or {}
                    started = float(getattr(loop, 'started_at', 0.0) or 0.0)
                    frames = int(info.get('frames') or 0)
                    device = str(info.get('device_name') or info.get('device') or '')
                    if started and frames == 0 and time.time() - started > 15.0 and device:
                        silent = getattr(self, '_silent_captures', None)
                        if silent is not None and device not in silent:
                            silent[device] = time.time()
                            self._note_once('采集设备 %s 打开后一直没数据，已标记并换用其它设备' % device)
            except Exception:
                pass
            else:
                now_mono = time.monotonic()
                if now_mono - getattr(self, '_last_route_pull', 0.0) >= 6.0:
                    self._last_route_pull = now_mono
                    self._pull_peer_routes()
        except Exception as exc:
            self._note_once(f'蓝牙列表刷新失败：{type(exc).__name__!s}: {exc!s}')

    def _beacon_theme(self) -> dict[str, Any]:
        """★ 2.52.18：随信标发给手机的主题（手机连上电脑后直接跟随）。"""
        raw = getattr(self.config, "theme", None)
        if not isinstance(raw, dict) or not raw:
            return {}
        appearance = str(raw.get("appearance") or "").strip().lower()
        if appearance not in ("light", "dark"):
            return {}

        def _hex(value: Any) -> str:
            text = str(value or "").strip().lower()
            if len(text) == 7 and text.startswith("#"):
                try:
                    int(text[1:], 16)
                    return text
                except ValueError:
                    return ""
            return ""

        base = str(raw.get("base") or "blue").strip().lower()
        if base not in ("green", "blue", "purple", "orange"):
            base = "blue"
        c1 = _hex(raw.get("c1"))
        c2 = _hex(raw.get("c2"))
        custom = bool(raw.get("custom")) and bool(c1)
        gradient = bool(raw.get("gradient", True)) if custom else True
        if custom:
            c2 = c2 or c1
            if not gradient:
                c2 = c1
        # ★ 2026-12-20：流动灯效也随主题下发（手机同步开关/速度/颜色）。
        flow = bool(raw.get("flow", True))
        try:
            flow_speed = int(round(float(raw.get("flow_speed", 8))))
        except (TypeError, ValueError):
            flow_speed = 8
        flow_speed = max(2, min(20, flow_speed))
        flow_c1 = _hex(raw.get("flow_c1"))
        flow_c2 = _hex(raw.get("flow_c2"))
        flow_c1, flow_c2 = sanitize_flow_colors(appearance, base, custom,
                                                 c1 if custom else "", c2 if custom else "",
                                                 flow_c1, flow_c2)
        try:
            theme_ts = int(raw.get("ts") or 0)
        except (TypeError, ValueError):
            theme_ts = 0
        return {"appearance": appearance, "base": base, "custom": custom,
                "c1": c1 if custom else "", "c2": c2 if custom else "",
                "gradient": gradient,
                "flow": flow, "flow_speed": flow_speed,
                "flow_c1": flow_c1, "flow_c2": flow_c2,
                # ★ 2.54.4：最后一次改主题的时间（手机与多电脑按 ts 选最新主题）
                "ts": theme_ts}

    def _note_peer_seen(self, *keys: str) -> None:
        """记下"刚刚听到这台对端"（信标 / 统计包 / 它的音频流 / HTTP 探测成功都算）。"""
        now = time.monotonic()
        for key in keys:
            text = str(key or "").strip().lower()
            if text:
                self._peer_seen[text] = now

    def _peer_silent_for(self, peer) -> float:
        """这台对端已经多久没有任何消息了（秒）。越小越新鲜。"""
        # 信标是最常见的一种"它还在"：age_s 就是"上次听到它的信标是几秒前"。
        try:
            age = float(getattr(peer, "age_s", 999.0))
        except Exception:
            age = 999.0
        best = 0.0
        for key in (str(getattr(peer, "node_id", "") or ""), str(getattr(peer, "host", "") or "")):
            seen = self._peer_seen.get(key.strip().lower())
            if seen and seen > best:
                best = seen
        # 取"最硬的那条证据"：信标年龄 vs 最近一次统计包/音频/HTTP 探测。
        if best:
            return min(age, time.monotonic() - best)
        return age

    def _track_peer_liveness(self) -> None:
        '''把"这台对端最近还在"的证据都收进来（引擎每个循环跑一次）。

        为什么不能只看"能不能连上"：UDP 没有握手，手机端也不回 PING/PONG，
        连通性根本问不出来。能问出来的只有"最近有没有它的任何消息"。
        '''

        try:
            for item in self.receiver.stats().get('streams') or []:
                node_id = str(item.get('node_id') or '')
                self._note_peer_seen(node_id)
                if not node_id:
                    continue
                if node_id not in self._auto_listen_granted:
                    continue
                try:
                    try:
                        age = max(0.0, float(item.get('age_s') or 0.0))
                    except (TypeError, ValueError):
                        age = 0.0
                except Exception:
                    break
                self._auto_listen_granted[node_id]['last_audio'] = time.monotonic() - age
        except Exception:
            pass
        try:
            cutoff = time.monotonic() - PEER_SILENCE_GRACE_S
            for msg in self._control_messages():
                if float(msg.get('_at') or 0.0) <= cutoff:
                    continue
                src = str(msg.get('_from') or '')
                self._note_peer_seen(src.split(':')[0], str(msg.get('node') or msg.get('node_id') or ''))
        except Exception:
            pass
        try:
            # ★ 2026-11-29（审计第 1 轮）：原来是"每轮对每个可疑对端都探一次"，
            #   而 apply_routes 每 0.5 秒跑一轮。对端掉线但路由表还在时，
            #   TCP 连接要等满 0.8s 超时 —— 一台就能把 reconcile 拖成 1.3 秒一轮，
            #   音量/自动收听全部跟着变慢。现在：每台主机 15 秒最多探一次，
            #   每轮最多探一台（探活只是"补充证据"，晚几秒不影响正确性）。
            probed = 0
            now = time.monotonic()
            for peer in self.registry.all(include_local=True):
                if probed >= 1:
                    break
                silent = self._peer_silent_for(peer)
                if not PEER_SILENCE_GRACE_S * 0.5 <= silent <= PEER_SILENCE_GRACE_S * 4:
                    continue
                host = str(getattr(peer, 'host', '') or '')
                if not host:
                    continue
                key = host.strip().lower()
                if now - float(self._liveness_probe_at.get(key) or 0.0) < 15.0:
                    continue
                self._liveness_probe_at[key] = now
                probed += 1
                port = int(getattr(peer, 'web_port', 0) or 0) or 17800
                try:
                    with urllib.request.urlopen('http://%s:%d/api/status' % (host, port), timeout=0.6) as resp:
                        json.loads(resp.read().decode('utf-8'))
                except Exception:
                    continue
                self._note_peer_seen(peer.node_id, host)
            if len(self._liveness_probe_at) > 256:
                cutoff = now - 300.0
                self._liveness_probe_at = {k: v for k, v in self._liveness_probe_at.items()
                                           if float(v or 0.0) >= cutoff}
        except Exception:
            return

    def blocked_senders(self) -> list[dict[str, Any]]:
        """这一轮因为"对端已经没了"而停发的那些（面板据此说明原因）。"""
        return list(self._senders_blocked.values())

    @staticmethod
    def _as_ms(value: Any) -> int:
        """把对端的时间戳按【整数】毫秒解析，绝不经过浮点。

        手机端踩过这个坑：借道 float 会把 13 位毫秒时间戳截断成 1.7e8，
        "谁后改谁赢"直接失效。这里按字符串取整数部分。
        """
        try:
            text = str(value).strip()
            if not text:
                return 0
            if "." in text:
                text = text.split(".", 1)[0]
            if text.lower().startswith("e"):
                return 0
            return int(text)
        except (TypeError, ValueError):
            return 0

    def _route_between(self, peer_id: str, direction: str) -> dict[str, Any] | None:
        """direction='out' → 我→它 那一条（我的「我送它的」）；'in' → 它→我 那一条。"""
        for rule in self._link_routes():
            frm = [str(t) for t in rule.get("from") or []]
            to = [str(t) for t in rule.get("to") or []]
            mine_from = any(is_self_token(t, self.node_id, self.name) for t in frm)
            mine_to = any(is_self_token(t, self.node_id, self.name) for t in to)
            if direction == "out" and mine_from and peer_id in to:
                return rule
            if direction == "in" and mine_to and peer_id in frm:
                return rule
        return None

    def _link_gains(self, peer_id: str) -> dict[str, Any]:
        """我和这台对端两条链路的当前增益 + "最后一次改动时刻"（整数毫秒）。

        ★ 2026-10-16 真机反馈（"有时候听/送两条音量条都自己刷回 1"）：
        这里原来**不管有没有那条路由**都报 `gain=1.0` —— "没有这条路由"和"音量就是 1.0"
        在对面看起来一模一样，于是对面会把一个凭空来的 1.00 采纳过去（音量条当场跳回 1）。
        现在：**没有那条路由就一个字都不报**（不报 = 对面什么都不做，
        手机端的 `hasGain()` 本来就把缺字段当"老版本/没有值"处理）。有路由才报值。
        """
        out = self._route_between(peer_id, "out")
        inn = self._route_between(peer_id, "in")
        gains: dict[str, Any] = {}
        now = time.monotonic()
        if out is not None:
            rid = str(out.get("id") or "")
            value = round(float(out.get("gain", 1.0)), 3)
            gains["gain"] = value
            gains["gain_ts"] = int(self._gain_ts.get(rid, 0))
            self._gain_published[rid] = (value, now)
        if inn is not None:
            rid = str(inn.get("id") or "")
            value = round(float(inn.get("gain", 1.0)), 3)
            gains["gain_rx"] = value
            gains["gain_rx_ts"] = int(self._gain_ts.get(rid, 0))
            self._gain_published[rid] = (value, now)
        return gains

    def _control_messages(self) -> list[dict[str, Any]]:
        """两处控制消息的合集：音频层（老对端）＋ 发现层（新对端）。

        为什么必须两处都读：老版本对端只会把 T_STATS 发到音频端口（它不知道发现层这条
        路），新对端发到发现层（那一层一直活着，不受音频接收器启停影响）。只读一处就会
        漏掉一整类对端 —— 那正是"混跑时一台好一台坏"的来源，也是最难查的一种状态。
        """
        out: list[dict[str, Any]] = []
        try:
            out.extend(list(self.receiver.control_messages))
        except Exception:
            pass
        beacon = self.beacon
        if beacon is not None:
            try:
                out.extend(list(beacon.control_messages))
            except Exception:
                pass
        return out

    def _ctl_target(self, node_id: str, host: str) -> tuple[str, int] | None:
        """这台对端能不能收"走发现层"的控制消息？能就给出 (地址, 发现端口)，否则 None。

        判据是它信标里的 `ctl:1`（见 net/discovery.py 开头）。**只有对端支持才改路**：
        老版本对端不认这层外衣，改过去就等于把控制消息全部打哑（它的接收器只在按需
        启停时才活着，又收不到发现层的包）。
        """
        peer = None
        try:
            if node_id:
                peer = self.registry.get(node_id)
            if peer is None and host:
                peer = self.registry.resolve(host)
        except Exception:
            peer = None
        if peer is None or not bool(getattr(peer, "ctl", False)):
            return None
        port = int(getattr(peer, "disc_port", 0) or 0)
        if port <= 0:
            # 对端报了 ctl 但没报端口（理论上不会有）：按默认发现端口兜底，
            # 而不是干脆不发 —— 少一条消息比整条链路哑掉难查得多。
            port = int(self.config.discovery_port or proto.PORT_DISCOVERY)
        return (str(getattr(peer, "host", "") or host), port)

    def _send_ctl(self, body: dict[str, Any], node_id: str, host: str, port: int) -> None:
        """把一条控制消息发出去：优先走发现层，对端不支持就退回音频端口（老格式）。"""
        target = self._ctl_target(node_id, host) if self.beacon is not None else None
        delivered = False
        if target is not None:
            try:
                delivered = bool(self.beacon.send_control(body, target[0], target[1]))
            except Exception:
                delivered = False
        if delivered:
            return
        try:
            self.receiver.send_control(proto.T_STATS, body, (str(host), int(port)))
        except Exception:
            pass

    def _send_peer_stats(self, force: bool=False) -> None:
        '''给"正在给它发声音"的对端发统计 + 收听请求 + 两条链路的共享增益。

用户要的两件事都搭在这个每 2 秒一次的统计包上：
  · 我点「送给它」→ 对方自动开始收听（want_listen，幂等）；
  · 两端音量条是同一个增益，谁调都以最新为准（gain/gain_rx + 时间戳）。

2026-10-15 起这条路分两条：对端信标里有 `ctl:1` 就发到它的<b>发现端口</b>
（那一层一直活着），否则照旧发<b>音频端口</b>（老版本只有这条路能收到）。
见 _ctl_target 与 net/discovery.py 开头的说明。

★ 2026-10-15（用户反馈第 3 条「电脑停止送音后手机依旧收音不停止」）：
"我停了"这件事也必须送达 —— 停掉之后还要再报 {@link STATS_STOP_GRACE_S} 秒
`want_listen=false`。原来这个循环只遍历"还在送的会话"，我这边一停会话就没了，
一个包都发不出去，对端（手机）永远不知道我停了，它替自动打开的那条收听就一直开着。
（手机端早就为同一个原因加了 30 秒宽限，电脑端一直漏着。）
'''

        now = time.monotonic()
        if getattr(self, '_ctl_push_pending', False):
            self._ctl_push_pending = False
            force = True
        if not force:
            if now - getattr(self, '_last_peer_stats', 0.0) < 2.0:
                return
        self._last_peer_stats = now
        try:
            sessions = list(self.sender.sessions.items())
        except Exception:
            return
        targets = {}
        for skey, session in sessions:
            # ★ 2026-11-04（第 11 条）：强制推送（刚建好发送会话 / 刚改路由）时，
            #   哪怕第一个音频包还没发出去也要送 listen_req —— 用户要的是"第一个包
            #   就能接上"，不是等统计攒够再通知。周期性统计仍只报已经出过包的对端。
            if int(getattr(session, 'packets_sent', 0) or 0) <= 0 and not force:
                continue
            # ★ 2026-12-18（深度找 bug）：对端身份优先取创建会话时记下的
            #   `target_node_id`。`session.node_id` 是本机 node_id（用来派生 ssrc），
            #   以前当对端 id 用 → 键全是本机 id：多目标挤成一个、拼出的统计与
            #   路由补发的那条互相矛盾（同一台对端一周期收两条，后一条 sending=false
            #   / want_listen=false），`want_listen` 查本机 id 也永远被智连门拦成 False。
            peer_id = str(getattr(session, 'target_node_id', '') or '')
            if not peer_id:
                peer_id = str(getattr(session, 'node_id', '') or '')
            if not peer_id and '|' in str(skey):
                peer_id = str(skey).rsplit('|', 1)[1]
            key = peer_id or str(getattr(session, 'host', '') or '')
            if not key:
                continue
            broadcast_line = str(getattr(session, 'route_id', '') or '').split('|', 1)[0] == CHANNEL_ROUTE_ID
            targets[key] = {'node_id': peer_id, 'host': str(session.host), 'port': int(session.port), 'sending': True, 'sent': int(getattr(session, 'packets_sent', 0) or 0), 'bytes': int(getattr(session, 'bytes_sent', 0) or 0), 'want_listen': not broadcast_line, 'listen_req': None if broadcast_line else 'start'}
            continue
        for key, info in self._listening_peer_targets().items():
            targets.setdefault(key, info)
        for key, info in self._route_peer_targets().items():
            targets.setdefault(key, info)
        # ★ 2026-12-19：本机给这台设备开了「智连」→ 即使现在没有路由/没在收发，也把
        #   「本机已开智连」随统计报给它，让对端立即镜像成相互智连（无需两边各开一次）。
        try:
            for peer in self.registry.online(include_local=False):
                try:
                    allowed = self.smart_link_allows(peer.node_id, getattr(peer, 'name', ''))
                except Exception:
                    allowed = False
                host = str(getattr(peer, 'host', '') or '')
                port = int(getattr(peer, 'audio_port', 0) or 0)
                peer_nid = str(getattr(peer, 'node_id', '') or '')
                if not allowed:
                    continue
                if not host or port <= 0:
                    continue
                targets.setdefault(peer_nid or host, {
                    'node_id': peer_nid, 'host': host, 'port': port,
                    'sending': False, 'sent': 0, 'bytes': 0,
                    'want_listen': False, 'smart_only': True,
                })
                self._smart_last_on[peer_nid or host] = {
                    'at': now, 'host': host, 'port': port, 'node_id': peer_nid}
            # 曾经报过 smart_link=true、现在关掉了：短时继续发 false，让对端镜像关闭。
            for key, saved in list(self._smart_last_on.items()):
                host = str(saved.get('host') or '')
                port = int(saved.get('port') or 0)
                if not host or port <= 0:
                    self._smart_last_on.pop(key, None)
                    continue
                node_id = str(saved.get('node_id') or '')
                still_on = False
                if node_id:
                    try:
                        still_on = self.smart_link_allows(node_id, self._peer_name_of(node_id))
                    except Exception:
                        still_on = False
                if not still_on:
                    if now - float(saved.get('at') or 0.0) > 30.0:
                        self._smart_last_on.pop(key, None)
                        continue
                    targets.setdefault(node_id or host, {
                        'node_id': node_id, 'host': host, 'port': port,
                        'sending': False, 'sent': 0, 'bytes': 0,
                        'want_listen': False, 'smart_only': True,
                    })
        except Exception:
            pass
        # ★ 2.42.1（B）：频道收听（from:"*"）没有一台具体的对端，上面两张表都会跳过，
        #   于是广播接收端**永远不回统计** —— 发送方只能看到"对端未上报"，
        #   哪怕音频已经收到了也说不清是"没建立流"还是"建立了但没出声"。
        #   这里把"正在广播、我又在听"的发送方补进收件人：协议不变，还是那条 stats，
        #   只是让接收端也把自己的 recv/streams 报回去。
        if bool(getattr(self.config, 'listen', False)):
            try:
                # 信标里声明 broadcast=1 的设备就是"正在广播"的发送方。
                # 对端不一定给我们发过 stats，所以不能只靠 _peer_send_mode。
                candidates = list(self.registry.snapshot() or [])
            except Exception:
                candidates = []
            if candidates:
                for peer in candidates:
                    # ★ 2.42.1：收听着就把自己的 recv/streams 报给所有在线节点。
                    #   信标里没有 broadcast 字段（老设备/手机可能不上报），
                    #   只按 broadcast 过滤会导致接收端永远沉默；这条统计每 2 秒
                    #   一条，发给局域网里的几台设备开销可以忽略。
                    node_id = str(peer.get('node_id') or '')
                    host = str(peer.get('host') or '')
                    port = int(peer.get('audio_port') or 0)
                    if not node_id or node_id == self.node_id or not host or port <= 0:
                        continue
                    # ★ 2.46.25：点了「不听」的设备不再收到"本机在收听"的统计 ——
                    # 否则发送方的「广播接收端」会把本机误报成已收听。
                    if self._channel_peer_is_muted(node_id):
                        continue
                    # ★ 2.42.1：同一台电脑上跑两个节点时，信标会被判成 local=true；
                    #   只要 node_id 不是本机（上面已挡），它就是另一条实例，照常回统计。
                    targets.setdefault(node_id, {
                        'node_id': node_id, 'host': host, 'port': port,
                        'sending': False, 'sent': 0, 'bytes': 0,
                        'want_listen': False, 'listening': True,
                    })
            try:
                for key, value in list(self._peer_send_mode.items()):
                    if not value:
                        continue
                    is_broadcast = bool(value[1]) if len(value) > 1 else True
                    if not is_broadcast:
                        continue
                    try:
                        peer = self.registry.get(key) or self.registry.resolve(key)
                    except Exception:
                        peer = None
                    if peer is None:
                        continue
                    node_id = str(getattr(peer, 'node_id', '') or '')
                    host = str(getattr(peer, 'host', '') or '')
                    port = int(getattr(peer, 'audio_port', 0) or 0)
                    if not node_id or node_id == self.node_id or not host or port <= 0:
                        continue
                    # ★ 2.46.28：这一段会把第一段因静音跳过的广播源再补回来，
                    #   必须用同一份名单再判一次，否则对端仍误报“已收听”。
                    if self._channel_peer_is_muted(node_id):
                        continue
                    targets.setdefault(node_id, {
                        'node_id': node_id, 'host': host, 'port': port,
                        'sending': False, 'sent': 0, 'bytes': 0,
                        'want_listen': False, 'listening': True,
                    })
            except Exception:
                pass
        for key in list(getattr(self, '_stats_last_keys', ())):
            if key in targets or key in self._stats_grace:
                continue
            known = dict(self._stats_seen.get(key) or {})
            if known.get('host'):
                self._stats_grace[key] = dict(known, until=now + STATS_STOP_GRACE_S)
        for key, info in list(self._stats_grace.items()):
            if now > float(info.get('until') or 0.0):
                self._stats_grace.pop(key, None)
                continue
            targets.setdefault(key, dict(info, sending=False, want_listen=False, sent=0, bytes=0, listen_req='stop'))
        self._stats_last_keys = {k for k, t in targets.items() if t.get('sending')}
        self._stats_seen = {k: dict(t) for k, t in targets.items()}
        rx_by_peer = self._peer_recv_stats()
        channel_rx_by_peer = self._peer_recv_stats(channel=True)
        # ★ 2.46.26：把本机的工作状态随统计一起报给对端（广播/点对点/未送）。
        #   电脑端对端据此才能判断"它现在是不是在广播"，面板的「正在广播的设备」才有数据。
        send_mode_now, broadcast_now = self._beacon_send_state()
        for key in targets:
            info = targets[key]
            peer_id = str(info.get('node_id') or '')
            host = str(info.get('host') or '')
            if not host:
                continue
            gains = self._link_gains(peer_id) if peer_id else {}
            rx = rx_by_peer.get(peer_id) or {}
            channel_rx = channel_rx_by_peer.get(peer_id) or {}
            body = {'t': 'stats', 'node': self.node_id, 'name': self.name, 'sending': bool(info.get('sending')), 'sent': int(info.get('sent') or 0), 'bytes': int(info.get('bytes') or 0), 'recv': int(rx.get('recv') or 0), 'lost': int(rx.get('lost') or 0), 'buf_ms': int(rx.get('buf_ms') or 0), 'streams': int(rx.get('streams') or 0), 'channel_recv': int(channel_rx.get('recv') or 0), 'channel_lost': int(channel_rx.get('lost') or 0), 'channel_buf_ms': int(channel_rx.get('buf_ms') or 0), 'channel_streams': int(channel_rx.get('streams') or 0), 'send_mode': int(send_mode_now), 'broadcast': bool(broadcast_now), 'want_listen': bool(info.get('want_listen')) and (self._peer_supports_smart(peer_id) or self._smart_wants_listen(peer_id))}
            req = info.get('listen_req')
            if req:
                key = peer_id or host
                if self._listen_req_state.get(key) != req:
                    self._listen_req_seq += 1
                    self._listen_req_state[key] = str(req)
                body['listen_req'] = str(req)
                body['listen_req_id'] = self._listen_req_seq
            body.update(gains)
            # ★ 2.42.3 修复（真机第 3 条）：静音档必须跟随手机音量。
            #   旧版本这里允许 internal_only（固定 1.0），真机症状就是
            #   「静音档传音，手机调音量电脑那头不变」。现在只下发 last_nonzero。
            body['silent_vol_policy'] = 'last_nonzero'
            body['silent_vol_policy_req'] = int(getattr(self, '_silent_policy_seq', 0) or 0)
            # ★ 2026-12-19：本机对这台设备是否开了「智连」（对端据此镜像成相互智连）。
            try:
                body['smart_link'] = bool(self.smart_link_allows(
                    peer_id, self._peer_name_of(peer_id) if peer_id else ''))
            except Exception:
                body['smart_link'] = False
            self._send_ctl(body, peer_id, host, int(info.get('port') or 0))
            continue

    def set_phone_silent_vol_policy(self, policy: str) -> str:
        '''切换手机静音档乘数策略，并立即下发一次。

★ 2.42.3 修复（真机第 3 条）：只剩一种语义 `last_nonzero` —— 静音档跟随手机音量。
  旧值 `internal_only`（固定乘 1.0）会把"手机音量"整段丢掉，已废弃；
  这里仍接受旧 API 入参，但一律归一到 `last_nonzero`。
  设置页/API 都走这里：改本地配置 + 递增请求号 + 立刻单播给所有已发现节点。
        '''

        p = 'last_nonzero'
        self.config.phone_silent_vol_policy = p
        self._silent_policy_seq = int(getattr(self, '_silent_policy_seq', 0) or 0) + 1
        try:
            peers = list(self.registry.snapshot() or [])
        except Exception:
            peers = []
        for peer in peers:
            body = {
                't': 'stats', 'node': self.node_id, 'name': self.name,
                'silent_vol_policy': p,
                'silent_vol_policy_req': self._silent_policy_seq,
                'silent_vol_policy_only': True,   # 纯设置包：手机端不拿它做收听/增益判定
            }
            try:
                self._send_ctl(body, str(getattr(peer, 'node_id', '') or ''),
                               str(getattr(peer, 'host', '') or ''),
                               int(getattr(peer, 'audio_port', 0) or 0))
            except Exception:
                continue
        return p

    def _peer_recv_stats(self, channel: bool | None = None) -> dict[str, dict[str, int]]:
        """{对端 node_id: 我从它那儿收到的包/丢包/缓冲/流数} —— 回给对端自己看。

        ★ 2.46.29：``channel=True`` 只汇总广播口流，用于回传广播收听证据；
        ``None`` 保持旧行为，汇总全部流（点对点音量/诊断仍需要）。

        为什么按 node_id 聚合而不是按地址：接收端的流表就是按 node_id 记的
        （见 rtpaudio.StreamInfo.node_id），一台对端可能有不止一条流（多条路由），
        对端真正想知道的是"我发出去的总共到了多少"，所以这里做的是求和。

        解析不出来就当空表：这只是"给对方看的一行数字"，绝不能因为它让统计包发不出去。
        """
        out: dict[str, dict[str, int]] = {}
        try:
            streams = self.receiver.stats().get("streams") or []
        except Exception:
            return out
        for item in streams:
            pid = str(item.get("node_id") or "")
            if not pid:
                continue
            if channel is not None and bool(item.get("channel", False)) != channel:
                continue
            acc = out.setdefault(pid, {"recv": 0, "lost": 0, "buf_ms": 0, "streams": 0})
            acc["recv"] += int(item.get("packets") or 0)
            acc["lost"] += int(item.get("lost") or 0)
            try:
                buffered = int(round(float(item.get("buffered_ms") or 0)))
            except (TypeError, ValueError):
                buffered = 0
            acc["buf_ms"] = max(acc["buf_ms"], buffered)
            acc["streams"] += 1
        return out

    def _listening_peer_targets(self) -> dict[str, dict[str, Any]]:
        """我正从哪些设备收声音（`它 → 本机` 的路由）→ 这一轮也要给它们回统计。

        只认"我在收"这一侧：频道收听（`from:["*"]`）没有具体的一台设备，跳过。
        键用 node_id，和发送端的键一致，`setdefault` 保证同一条链路只报一次。
        """
        out: dict[str, dict[str, Any]] = {}
        try:
            rules = self._link_routes()
        except Exception:
            return out
        for rule in rules:
            if str(rule.get("kind") or "") == "listen":
                continue
            frm = [str(t) for t in (rule.get("from") or [])]
            to = [str(t) for t in (rule.get("to") or [])]
            if not any(is_self_token(t, self.node_id, self.name) for t in to):
                continue
            for token in frm:
                token = token.strip()
                if not token or token == "*" or is_self_token(token, self.node_id, self.name):
                    continue
                try:
                    peer = self.registry.get(token) or self.registry.resolve(token)
                except Exception:
                    peer = None
                if peer is None:
                    continue
                node_id = str(getattr(peer, "node_id", "") or token)
                if node_id in out:
                    continue
                host = str(getattr(peer, "host", "") or "")
                port = int(getattr(peer, "audio_port", 0) or 0)
                if not host or port <= 0:
                    continue
                out[node_id] = {
                    "node_id": node_id, "host": host, "port": port,
                    "sending": False, "sent": 0, "bytes": 0,
                    "want_listen": False, "listening": True,
                }
        return out

    def _route_peer_targets(self) -> dict[str, dict[str, Any]]:
        """本机有路由**指向**的对端 → 也要给它们报统计（哪怕现在还没发出音频）。

        为什么（2026-11-01 用户「电脑端修改音量手机不同步」）：
        `_send_peer_stats` 原来的收件人只来自 `sender.sessions`，并且要求
        `packets_sent > 0`。用户完全可能**先调音量、后开声音**，或者采集刚好空转 ——
        那时这条**唯一**携带 `gain / gain_rx` 的消息一个都不发，对面永远停在旧值。
        路由本身已经说明"我和这台之间有一条链路"，按它补上收件人即可。

        范围刻意只补"具体一台"的路由：`to: ["*"]`（广播）没有"某一台的共享音量"
        这回事；`from` 里没有本机的那些是"我在听它"，已经由
        :meth:`_listening_peer_targets` 覆盖。
        """
        out: dict[str, dict[str, Any]] = {}
        try:
            rules = self._link_routes()
        except Exception:
            return out
        for rule in rules:
            frm = [str(t) for t in (rule.get("from") or [])]
            to = [str(t) for t in (rule.get("to") or [])]
            if not any(is_self_token(t, self.node_id, self.name) for t in frm):
                continue
            for token in to:
                token = token.strip()
                if not token or token == "*" or is_self_token(token, self.node_id, self.name):
                    continue
                try:
                    peer = self.registry.get(token) or self.registry.resolve(token)
                except Exception:
                    peer = None
                if peer is None:
                    continue
                node_id = str(getattr(peer, "node_id", "") or token)
                if node_id in out or node_id == self.node_id:
                    continue
                host = str(getattr(peer, "host", "") or "")
                port = int(getattr(peer, "audio_port", 0) or 0)
                if not host or port <= 0:
                    continue
                out[node_id] = {
                    "node_id": node_id, "host": host, "port": port,
                    "sending": False, "sent": 0, "bytes": 0,
                    "want_listen": False,
                }
        return out

    def _peer_identity_keys(self, node_id: str = '', host: str = '') -> list[str]:
        '''一台对端所有可能被用来存/查媒体音量的键。

        ★ 2026-11-04（v2.26 第 2 条）：手机 2.14 明明在发 vol，PC 却显示"未上报"。
          根因不是手机没发，而是**键对不上**：identity 合并后，statistics 里的 node_id
          和对端记录的 node_id / 路由里的旧 alias 可能是三个不同字符串。旧实现只按
          node_id 存、只按 node_id + host 查，漏了 device_id / alias_ids / hosts。
          这里把一座对端的全部身份键集中列出，存和查都用同一份。
        '''
        keys: list[str] = []

        def add(value: Any) -> None:
            text = str(value or '').strip()
            if text and text.lower() not in {k.lower() for k in keys}:
                keys.append(text)

        add(node_id)
        add(host)
        peer = None
        try:
            peer = self.registry.get(node_id) if node_id else None
            if peer is None and host:
                peer = self.registry.resolve(host)
        except Exception:
            peer = None
        if peer is not None:
            add(getattr(peer, 'node_id', ''))
            add(getattr(peer, 'device_id', ''))
            add(getattr(peer, 'host', ''))
            for alias in getattr(peer, 'alias_ids', []) or []:
                add(alias)
            for other_host in getattr(peer, 'hosts', []) or []:
                add(other_host)
        try:
            add(self._node_id_for_host(host))
        except Exception:
            pass
        return keys

    def _handle_zone_control(self, msg: dict[str, Any]) -> None:
        """处理私域控制消息（邀请 / 申请 / 角色 / 移出 / 退出）。"""
        typ = str(msg.get("_type") or "").strip().upper()
        if not typ.startswith("ZONE_"):
            return
        now = time.monotonic()
        at = float(msg.get("_at") or 0.0)
        src = str(msg.get("_from") or "")
        host = src.split(":", 1)[0]
        req_raw = msg.get("req")
        req_key = str(req_raw) if req_raw is not None else ""
        dedup = (src, typ, round(at, 4), req_key)
        if dedup in self._zone_ctl_seen:
            return
        self._zone_ctl_seen[dedup] = now
        from_id = str(msg.get("from") or msg.get("node") or "").strip()
        if not from_id and host:
            try:
                from_id = str(self._node_id_for_host(host) or "")
            except Exception:
                from_id = ""
        name = str(msg.get("from_name") or msg.get("name") or from_id or host or "设备")

        if typ == "ZONE_JOIN_REQUEST":
            # ★ 2.54.33：手机自动化「请求加入私域」→ 触发电脑端「收到加入私域请求」自动化，
            #   由电脑规则里的「邀请指定设备加入私域」向请求方发邀请；规则目标不匹配则跳过。
            if not from_id and not host:
                return
            if from_id and str(from_id) == str(self.node_id):
                return
            try:
                peer = None
                if from_id:
                    peer = self.registry.get(from_id)
                if peer is None and host:
                    peer = self.registry.resolve(host)
                if peer is None:
                    self.note("收到「%s」加入私域请求，但找不到对应在线设备" % name)
                    return
            except Exception:
                return
            requester = {"node_id": from_id, "host": host, "name": name}
            try:
                res = self.run_automations(automation.TRIGGER_ZONE_JOIN_REQUEST,
                                           wait=True, requester=requester)
                if not res.get("count"):
                    self.note("收到「%s」加入私域请求，但电脑端没有配置「收到加入私域请求」自动化规则" % name)
                elif not res.get("ok"):
                    self.note("处理「%s」加入私域请求时部分步骤失败：%s" % (
                        name, "；".join(str(r.get("error") or r.get("note") or "")
                                       for r in (res.get("results") or []) if not r.get("ok"))))
            except Exception as exc:
                self._note_once("处理加入私域请求失败（已忽略）：%s" % exc)
            return

        if typ == "ZONE_VOL":
            # ★ 2.54.3：对端把「我」的域音量改了（音量在所有域设备间同步）。
            if not self._zone_in_domain():
                return
            try:
                vol = float(msg.get("vol"))
            except (TypeError, ValueError):
                return
            if vol != vol or vol < 0.0:
                return
            vol = round(max(0.0, min(2.0, vol)), 3)
            try:
                peer = self.registry.get(from_id) or self.registry.resolve(host)
            except Exception:
                peer = None
            if peer is None or not self._zone_target_is_member(peer):
                return
            try:
                cur = float(getattr(self.config, "zone_local_gain", 1.0))
            except (TypeError, ValueError):
                cur = 1.0
            if abs(cur - vol) < 0.005:
                return
            self.config.zone_local_gain = vol
            self._zone_commit(persist=True,
                              note_text="域：「%s」把本机音量调到 %d%%" % (name, int(round(vol * 100))))
            return

        if typ == "ZONE_INVITE":
            if not self._zone_on():
                # ★ 2.54：域关闭 = 完全隐身，不接受任何域的邀请/加入。
                self._zone_send({"t": "zone_invite_resp", "req": req_raw, "action": "reject",
                                 "reason": "本机没有打开域功能"}, from_id, host)
                return
            if self._zone_is_server():
                self._zone_send({"t": "zone_invite_resp", "req": req_raw, "action": "reject",
                                 "reason": "本机正在主持私域"}, from_id, host)
                return
            if self._zone_joined():
                if str(self.config.zone_master) == from_id:
                    return  # 已经在这个服务端的私域里，忽略重复邀请
                self._zone_send({"t": "zone_invite_resp", "req": req_raw, "action": "reject",
                                 "reason": "本机已在其它私域中"}, from_id, host)
                return
            keys = self._zone_control_keys(from_id, name, host)
            trusted_match = self._zone_match_entries(getattr(self.config, "zone_trusted", []), keys)
            if trusted_match is False:
                self._zone_send({"t": "zone_invite_resp", "req": req_raw, "action": "reject",
                                 "reason": "服务端不在本机可信私域白名单"}, from_id, host)
                return
            try:
                inv_port = int(msg.get("port") or 0)
            except (TypeError, ValueError):
                inv_port = 0
            if not (1024 <= inv_port <= 65534):
                inv_port = 0
            # ★ 2.75（用户第 3 条）：双方白名单互相明确命中 → 自动接受（类似智连）；
            #   只要任一方是空名单/不包含对方，就仍走手动同意。
            mutual = bool(msg.get("wl")) and trusted_match is True
            self._zone_invites[req_key] = {
                "req": req_raw, "from": from_id, "from_name": name,
                "host": host, "at": now, "port": inv_port, "mutual": mutual,
            }
            while len(self._zone_invites) > 4:
                oldest = min(self._zone_invites, key=lambda k: self._zone_invites[k].get("at", 0.0))
                self._zone_invites.pop(oldest, None)
            return

        if typ == "ZONE_INVITE_CANCEL":
            inv = self._zone_invites.get(req_key)
            if inv is not None and (not inv.get("from") or inv.get("from") == from_id):
                self._zone_invites.pop(req_key, None)
            return

        if typ == "ZONE_INVITE_RESP":
            if not self._zone_is_server():
                return
            inv = self._zone_out_invites.get(req_key)
            if inv is None:
                return
            self._zone_out_invites.pop(req_key, None)
            action = str(msg.get("action") or "").strip().lower()
            target_name = inv.get("target_name") or name or "设备"
            if action == "accept":
                keys = self._zone_control_keys(from_id, name, host)
                if self._zone_match_entries(getattr(self.config, "zone_whitelist", []), keys) is False:
                    rows = self._zone_peer_rows()
                    row = self._zone_find_row(rows, inv.get("target") or from_id)
                    if row is not None:
                        self._zone_kick_target(row, "不在私域白名单")
                    self.note("「%s」同意加入，但它不在私域白名单中，已拒绝" % target_name)
                else:
                    self.note("「%s」已同意加入私域" % target_name)
            else:
                reason = str(msg.get("reason") or "对方拒绝邀请")
                self.note("「%s」拒绝加入私域：%s" % (target_name, reason))
            return

        if typ == "ZONE_APPLY":
            # ★ 2.75（用户第 1 条）：私域只能由服务端邀请加入，主动申请一律拒绝（兼容旧端提示）。
            self._zone_send({"t": "zone_apply_resp", "req": req_raw, "action": "reject",
                             "reason": "私域只能由服务端邀请加入，不支持主动申请"}, from_id, host)
            return

        if typ == "ZONE_APPLY_RESP":
            oa = self._zone_out_apply
            if not oa or str(oa.get("req")) != req_key:
                return
            self._zone_out_apply = None
            action = str(msg.get("action") or "").strip().lower()
            if action == "accept":
                try:
                    jport = int(msg.get("port") or 0)
                except (TypeError, ValueError):
                    jport = 0
                self.zone_join(str(oa.get("master") or from_id), host=host,
                               name=str(oa.get("master_name") or name), port=jport)
            else:
                reason = str(msg.get("reason") or "服务端拒绝加入申请")
                self._zone_apply_error = "加入私域被拒绝：%s" % reason
                self.note(self._zone_apply_error)
            return

        if typ == "ZONE_PORT":
            # ★ 2.54：服务端协商私域专用端口 → 成员统一切换收发端口。
            if not self._zone_joined() or from_id != str(self.config.zone_master or ""):
                return
            try:
                port = int(msg.get("port") or 0)
            except (TypeError, ValueError):
                return
            if not (1024 <= port <= 65534):
                return
            if port != int(getattr(self.config, "zone_port", 0) or 0):
                self._zone_set_private_port(port)
            return

        if typ == "ZONE_RELAY_CMD":
            # ★ 2026-12-26：手机端域里显示的是跨网段中继出来的设备，它点「出声/音量」时
            #   把指令发给本机（同时连着两张网的电脑），由本机转给真正的目标设备。
            if not self._zone_in_domain():
                return
            try:
                from_peer = self.registry.get(from_id) or self.registry.resolve(host)
            except Exception:
                from_peer = None
            if from_peer is None or not self._zone_target_is_member(from_peer):
                return
            cmd = msg.get("cmd")
            if not isinstance(cmd, dict):
                return
            inner_type = str(cmd.get("t") or "").strip().lower()
            if inner_type not in ("zone_role", "zone_vol"):
                return
            to = str(msg.get("to") or "").strip()
            if not to:
                return
            try:
                target = self.registry.get(to)
            except Exception:
                target = None
            if target is None or str(getattr(target, "node_id", "")) == self.node_id:
                return
            if not self._zone_target_is_member(target):
                return
            inner = dict(cmd)
            # 目标设备只认它直接认识、且同域的设备；这里以本机身份转发，避免目标端
            # 因为不认识原始手机而在 zone_role/zone_vol 校验里直接丢弃。
            inner["from"] = self.node_id
            inner["from_name"] = self.name
            inner["req"] = self._zone_next_req("relay")
            self._zone_send(inner, str(target.node_id), str(target.host),
                            int(getattr(target, "audio_port", 0) or 0))
            return

        if typ == "ZONE_ROLE":
            # ★ 2.54.3：允许同一域内任意设备把本机切到「出声 / 激活」（控制哪台设备出声哪台才出声）。
            if not self._zone_in_domain():
                return
            try:
                peer = self.registry.get(from_id) or self.registry.resolve(host)
            except Exception:
                peer = None
            if peer is None or not self._zone_target_is_member(peer):
                return
            try:
                st = int(msg.get("state") or 0)
            except (TypeError, ValueError):
                return
            if st not in (1, 2):
                return
            label = {1: "激活", 2: "出声"}.get(st, "激活")
            self._zone_apply_role(st, None, persist=True,
                                  note_text="「%s」把本机域角色设为「%s」" % (name, label))
            return

        if typ == "ZONE_KICK":
            if not self._zone_joined() or from_id != str(self.config.zone_master or ""):
                return
            reason = str(msg.get("reason") or "")
            text = "已被服务端移出私域" + ("：%s" % reason if reason else "")
            self.zone_leave(notify=False, persist=True, note_text=text)
            return

        if typ == "ZONE_LEAVE":
            if not self._zone_is_server():
                return
            keys = {"node_id": from_id, "host": host, "name": name}
            for key, inv in list(self._zone_out_invites.items()):
                if self._zone_row_matches_targets(keys, inv.get("target"), inv.get("host"),
                                                  inv.get("target_name")):
                    self._zone_out_invites.pop(key, None)
            for key, app in list(self._zone_applies.items()):
                if str(app.get("from") or "") == from_id or (host and app.get("host") == host):
                    self._zone_applies.pop(key, None)
            self.note("「%s」已退出私域" % name)
            return

    def _adopt_theme_dict(self, raw: Any, ts: int, source_label: str = '') -> bool:
        """★ 2.55：把一份对端主题规整后按 ts 采纳（只有比本机更新才采纳）；返回是否采纳。"""
        norm = normalize_peer_theme(raw, ts)
        if norm is None:
            return False
        old_raw = getattr(self.config, 'theme', None)
        try:
            old_ts = int(old_raw.get('ts') or 0) if isinstance(old_raw, dict) else 0
        except (TypeError, ValueError):
            old_ts = 0
        if int(norm.get('ts') or 0) <= old_ts:
            return False
        self.config.theme = norm
        try:
            self.save_config()
        except Exception:
            pass
        try:
            if source_label:
                self.note('已同步「%s」的主题' % source_label)
        except Exception:
            pass
        return True

    def _handle_theme_control(self, msg: dict[str, Any]) -> None:
        """★ 2.54.4：收到对端的主题同步（t=theme）。

        规则：手机在「点对点同时连着 A/B 电脑」时选它们中最后一次改主题的那套，
        再把这套发给其余电脑；这里比较 ts，只有更新的主题才采纳（同样或更旧忽略，避免回环）。
        """
        from_src = str(msg.get('_from') or '')
        host = from_src.split(':')[0]
        from_id = str(msg.get('from') or msg.get('node') or '').strip()
        peer = None
        try:
            peer = (self.registry.get(from_id) if from_id else None) or self.registry.resolve(host)
        except Exception:
            peer = None
        if peer is None:
            return
        raw = msg.get('theme')
        if not isinstance(raw, dict):
            raw = msg
        try:
            ts = int(msg.get('ts') or raw.get('ts') or 0)
        except (TypeError, ValueError):
            ts = 0
        try:
            pname = str(getattr(peer, 'name', '') or '') or from_id or host
        except Exception:
            pname = ''
        self._adopt_theme_dict(raw, ts, pname)

    def _zone_follow_theme(self) -> bool:
        """★ 2.55：同一域内的电脑跟随另一台电脑最后修改的主题（与手机端同一口径）。

        <ul>
          <li>私域服务端：以本机主题为准，不跟随成员；</li>
          <li>私域成员：只跟随服务端（zone_master）；</li>
          <li>公域：跟随域内在线公域设备中 theme.ts 最大的那套（最后改的赢）。</li>
        </ul>
        只有比本机 theme.ts 更新才采纳，避免回环；对端主题来自信标里的 theme（PC 信标携带）。
        """
        if not self._zone_in_domain():
            return False
        local_raw = getattr(self.config, 'theme', None)
        try:
            local_ts = int(local_raw.get('ts') or 0) if isinstance(local_raw, dict) else 0
        except (TypeError, ValueError):
            local_ts = 0
        mode = self._zone_mode()
        if mode == 'private' and self._zone_is_server():
            return False
        master = str(getattr(self.config, 'zone_master', '') or '').strip()
        chosen = None
        chosen_ts = local_ts
        try:
            peers = self.registry.online(include_local=False)
        except Exception:
            peers = []
        for peer in peers:
            try:
                if not self._zone_peer_enabled(peer):
                    continue
                theme = getattr(peer, 'theme', None)
                if not isinstance(theme, dict) or not theme.get('appearance'):
                    continue
                p_ts = int(getattr(peer, 'theme_ts', 0) or theme.get('ts') or 0)
                if p_ts <= chosen_ts:
                    continue
                if mode == 'private':
                    if not master:
                        continue
                    matches_master = (str(getattr(peer, 'node_id', '') or '') == master
                                      or str(getattr(peer, 'device_id', '') or '') == master
                                      or master in (getattr(peer, 'alias_ids', None) or []))
                    if not matches_master or self._zone_peer_mode(peer) != 'private':
                        continue
                else:
                    if self._zone_peer_mode(peer) != 'public':
                        continue
                chosen = peer
                chosen_ts = p_ts
            except Exception:
                continue
        if chosen is None:
            return False
        label = str(getattr(chosen, 'name', '') or '') or str(getattr(chosen, 'node_id', '') or '')
        return self._adopt_theme_dict(getattr(chosen, 'theme', None), chosen_ts, label)

    def _handle_peer_requests(self) -> None:
        '''处理对端发来的 T_STATS：① 它请我听它 → 自动建路由（可撤销）；② 共享增益。'''

        now = time.monotonic()
        messages = self._control_messages()
        for msg in messages:
            mtype = str(msg.get('_type') or '').strip().upper()
            if mtype == 'AUTOMATION_SHARE_ACK':
                try:
                    self._handle_automation_share_ack(msg)
                except Exception as exc:
                    self._note_once('处理自动化分享回执失败（已忽略）：%s' % exc)
                continue
            if mtype.startswith('ZONE_'):
                try:
                    self._handle_zone_control(msg)
                except Exception as exc:
                    self._note_once('处理私域控制消息失败（已忽略）：%s' % exc)
                continue
            if mtype == 'THEME':
                # ★ 2.54.4：手机（或同连接的对端）把它选中的最新主题同步过来
                try:
                    self._handle_theme_control(msg)
                except Exception as exc:
                    self._note_once('处理主题同步消息失败（已忽略）：%s' % exc)
                continue
            if mtype != 'STATS':
                continue
            at = float(msg.get('_at') or 0.0)
            if at <= getattr(self, '_handled_stats_at', 0.0):
                continue
            src = str(msg.get('_from') or '')
            host = src.split(':')[0]
            node_id = str(msg.get('node') or msg.get('node_id') or msg.get('listen_from') or '')
            if not node_id:
                node_id = self._node_id_for_host(host)
            name = str(msg.get('name') or msg.get('listen_name') or host or '对端')
            ack_id = msg.get('listen_ack_id')
            if node_id and ack_id not in (None, '', 0):
                self._peer_listen_ack[node_id] = {'node_id': node_id, 'req_id': ack_id, 'action': str(msg.get('listen_ack_action') or ''), 'reason': str(msg.get('listen_ack_reason') or ''), 'at': time.time()}
            # ★ 2.42.1：记下对端**自己上报**的接收统计。
            #   广播页要回答"谁在听、谁没在听"，唯一可信的证据是对端收到的包数/流数；
            #   只按"我发了多少"判断会把"发了但对端没收到"说成已收听。
            if node_id:
                report = {'node_id': node_id, 'name': name, 'host': host, 'at': now}
                for key in ('recv', 'lost', 'buf_ms', 'streams',
                            'channel_recv', 'channel_lost', 'channel_buf_ms',
                            'channel_streams', 'sending', 'sent', 'bytes'):
                    if msg.get(key) is not None:
                        try:
                            report[key] = int(msg.get(key) or 0)
                        except (TypeError, ValueError):
                            pass
                action = str(msg.get('listen_ack_action') or '')
                if action:
                    report['listen_action'] = action
                    report['listen_reason'] = str(msg.get('listen_ack_reason') or '')
                if len(report) > 4:
                    # ★ 2.42.1：只按**唯一身份**存，不能把同机多节点共用的 IP 当键 ——
                    #   否则一台节点上报 recv=202，同机所有卡片都会显示"已收听"。
                    keys = {node_id}
                    for extra in ('device_id', 'instance_id'):
                        value = str(msg.get(extra) or '')
                        if value:
                            keys.add(value)
                    for alias in (msg.get('alias_ids') or []):
                        if alias:
                            keys.add(str(alias))
                    for key in keys:
                        self._peer_rx_report[key] = report
            # ★ 2026-12-19（用户）：点对点模式下两个设备的「智连」相互生效。
            #   对端在统计包里带 smart_link（它是否对本机开了智连）；本机镜像它的
            #   开关状态 → 任意一端打开，另一端卡片也亮、双向自动收听/请求都放行。
            if node_id and 'smart_link' in msg:
                raw_smart = msg.get('smart_link')
                if isinstance(raw_smart, bool):
                    remote_smart = raw_smart
                elif isinstance(raw_smart, (int, float)):
                    remote_smart = bool(raw_smart)
                else:
                    remote_smart = str(raw_smart or '').strip().lower() in ('1', 'true', 'yes', 'on')
                raw_b = msg.get('broadcast')
                peer_broadcast = raw_b if isinstance(raw_b, bool) else str(raw_b or '').strip().lower() in ('1', 'true', 'yes', 'on')
                # 对端正在广播时它的 smart_link=false 只表示「广播中不可用」，不是关闭；
                # 不能据此把本机开关也清掉。
                if remote_smart or not peer_broadcast:
                    try:
                        if self._mirror_remote_smart(node_id, name, host, remote_smart):
                            self.push_peer_stats_now()
                    except Exception as exc:
                        self._note_once('镜像对端智连状态失败（已忽略）：%s' % exc)
            if bool(msg.get('want_listen')):
                self._grant_listen_request(node_id, name, host)
            elif node_id:
                self._auto_stop_requested[node_id] = now
            if node_id:
                raw_mode = msg.get('send_mode')
                raw_broadcast = msg.get('broadcast')
                if raw_mode is not None or raw_broadcast is not None:
                    try:
                        mode = int(raw_mode) if raw_mode is not None else 1 if bool(msg.get('sending')) else 0
                    except (TypeError, ValueError):
                        mode = 1 if bool(msg.get('sending')) else 0
                    mode = max(0, min(2, mode))
                    if isinstance(raw_broadcast, bool):
                        broadcast = raw_broadcast
                    else:
                        broadcast = str(raw_broadcast or '').strip().lower() in (
                            '1', 'true', 'yes', 'on')
                    # ★ 2026-11-06（Q2）：和 vol 一样存进**这台对端的每一个身份键**。
                    #   现场 identity 合并后 statistics 报的 id 与音频包解析出的 id
                    #   可能只在一个别名上相等；旧实现只按一个键存/查，广播声明就会
                    #   "明明发了却查不到"，退回"按点对点拒绝"。
                    for key in self._peer_identity_keys(node_id, host):
                        self._peer_send_mode[key] = mode, broadcast, now
                else:
                    for key in self._peer_identity_keys(node_id, host):
                        self._peer_send_mode.pop(key, None)
            if bool(msg.get('want_bt')):
                self._request_bluetooth(node_id, name)
            # ★ 2026-12-18（深度找 bug）：gain / gain_rx 是局域网控制消息里的
            #   未可信字段。原来直接 float(...) —— 遇到 "abc" 这类坏值会在
            #   `_apply_routes_once` 里抛 ValueError，而 `_handled_stats_at` 要等
            #   整批处理完才前移，于是这条坏消息每一拍（0.5 秒）都被重新处理、
            #   每一拍都抛：路由调和、发送端/播放端更新从此**永久停摆**。
            #   现在坏值只忽略这一项，绝不让一条消息卡死整条调和链。
            if msg.get('gain') is not None and node_id:
                try:
                    gain_in = float(msg['gain'])
                except (TypeError, ValueError):
                    gain_in = None
                if gain_in is not None:
                    try:
                        self._apply_shared_gain(node_id, 'in', gain_in, self._as_ms(msg.get('gain_ts')))
                    except Exception as exc:
                        self._note_once('处理对端共享增益失败（已忽略）：%s' % exc)
            if msg.get('gain_rx') is not None and node_id:
                try:
                    gain_out = float(msg['gain_rx'])
                except (TypeError, ValueError):
                    gain_out = None
                if gain_out is not None:
                    try:
                        self._apply_shared_gain(node_id, 'out', gain_out, self._as_ms(msg.get('gain_rx_ts')))
                    except Exception as exc:
                        self._note_once('处理对端共享增益失败（已忽略）：%s' % exc)
            if msg.get('vol') is None:
                continue
            if not node_id:
                continue
            try:
                value = float(msg['vol'])
            except (TypeError, ValueError):
                value = -1.0
            if not 0.0 <= value <= 1.0:
                continue
            # ★ v2.26 第 2 条：把 vol 存进**这台对端的每一个身份键**（node_id / device_id /
            #   aliasIds / host / 历史地址）。旧实现只存 node_id，identity 改名后路由按
            #   旧 alias 查，永远命中不了 —— 这就是"手机 2.14 明明在发 vol 却显示未上报"。
            keys = self._peer_identity_keys(node_id, host)
            for key in keys:
                self._peer_volume[key] = value, now
            phone: dict[str, Any] = {}
            for key in ('vol_q14', 'gain_q14', 'total_q14', 'raw_peak', 'post_peak',
                        'sys_q14', 'sys_mute', 'cap_drop'):
                if msg.get(key) is not None:
                    try:
                        phone[key] = round(float(msg[key]), 4)
                    except (TypeError, ValueError):
                        pass
            # ★ 2026-11-08：诊断页要中文显示"手机当前档位与乘数来源"，
            #   所以把 vol_source/vol_policy 一并留在最近一次上报里（老手机为空）。
            raw_source = str(msg.get('vol_source') or '').strip().lower()
            raw_policy = str(msg.get('vol_policy') or '').strip().lower()
            self._peer_vol_last = {
                'node': node_id, 'host': host, 'vol': round(float(value), 3),
                'keys': keys, 'at': round(time.time(), 1), 'phone': phone,
                'vol_source': raw_source if raw_source in ('external', 'silent') else '',
                'vol_policy': raw_policy if raw_policy in ('internal_only', 'last_nonzero') else '',
            }
            self._record_peer_vol_history(node_id, host, value)
            if not node_id:
                continue
            try:
                peer = self.registry.get(node_id)
                canonical = str(getattr(peer, 'node_id', '') or node_id)
            except Exception:
                canonical = node_id
            # ★ 2026-11-08（用户方案）：手机上报"音量乘数由送声档位决定"。
            #   vol_source = external（外放档，手机乘了 STREAM_MUSIC）
            #              / silent（静音档，手机不再叠加）；
            #   vol_in_capture 按档位真实取值（外放 false / 静音 true）；
            #   vol_policy = 静音档乘数策略（internal_only / last_nonzero）。
            #
            #   关键：**两种档位都已经由手机处理过一次**，所以电脑端系数恒为 1.0 ——
            #   这就是"两端合计只乘一次"的落点。不能再用 vol_in_capture=false 去叠加
            #   （外放档那会二次衰减）。
            for key in keys:
                if raw_source in ('external', 'silent'):
                    self._peer_vol_source[key] = raw_source
                if raw_policy in ('internal_only', 'last_nonzero'):
                    self._peer_vol_policy[key] = raw_policy
            if raw_source in ('external', 'silent'):
                self._peer_vol_source[canonical] = raw_source
            if raw_policy in ('internal_only', 'last_nonzero'):
                self._peer_vol_policy[canonical] = raw_policy
            if raw_source in ('external', 'silent'):
                for key in keys:
                    self._peer_vol_declared[key] = True
                self._peer_vol_declared[canonical] = True
                self._peer_vol_verdict[canonical] = True
            elif bool(msg.get('vol_in_capture')):
                # 老手机（2.15+ / 2.19）：明确声明 PCM 里已经包含音量，PC 不再叠加。
                for key in keys:
                    self._peer_vol_declared[key] = True
                self._peer_vol_declared[canonical] = True
                self._peer_vol_verdict[canonical] = True
            elif msg.get('vol_in_capture') is False:
                # 老约定下的 false（没有 vol_source）：按"采集在音量之前"处理，允许 PC 叠加。
                for key in keys:
                    self._peer_vol_declared.pop(key, None)
                self._peer_vol_declared.pop(canonical, None)
            self._observe_peer_volume(canonical, value, now)
            continue
        self._handled_stats_at = now

    def _peer_media_volume(self, rule: dict[str, Any]) -> float:
        '''这条路由的源设备当前媒体音量（0..1）；没收到过或过期就按 1.0（行为不变）。'''

        return self._peer_media_volume_source(rule)[0]

    def _peer_media_volume_source(self, rule: dict[str, Any]) -> tuple[float, str]:
        '''同 `_peer_media_volume`，另外返回"这个值是从哪个键查到的"。

★ 2026-11-04（Q1）：键对齐不是走过场 —— 上一轮 `_clock_for` 就是栽在
  `node_id` / IP 两个键上。这里除了 token 本身，还会补上
  `resolve(token).node_id`、`resolve(token).host`，以及把 token 当 IP 反查出的
  node_id；任何一条命中都算。返回值里的键写进诊断，用户看到 `vol 键=…`
  就能判断是"没上报"还是"上报了但没匹配上"。
'''

        now = time.monotonic()
        best = None
        for raw in rule.get('from') or []:
            token = str(raw or '').strip()
            if token:
                if token == '*' or is_self_token(token, self.node_id, self.name):
                    continue
                # ★ v2.26 第 2 条：token 本身 + 对端的全部身份键（device_id / aliasIds / hosts）。
                try:
                    peer = self.registry.resolve(token)
                except Exception:
                    peer = None
                keys = [token]
                if peer is not None:
                    keys = self._peer_identity_keys(str(getattr(peer, 'node_id', '') or ''), str(getattr(peer, 'host', '') or ''))
                    keys.insert(0, token)
                for key in keys:
                    if not key:
                        continue
                    item = self._peer_volume.get(key)
                    if item is None:
                        continue
                    value, at = item
                    if now - at > PEER_VOLUME_TTL_S:
                        continue
                    value = max(0.0, min(1.0, float(value)))
                    if best is None or value < best[0]:
                        best = value, key
                    break
            continue
        if best is not None:
            return best
        return (1.0, '')

    def _peer_media_volume_for_node(self, node_id: str) -> float:
        '''按流的**发送方 node_id**查手机音量（通配路由只能这么查）。'''

        nid = str(node_id or '')
        if not nid:
            return 1.0
        now = time.monotonic()
        try:
            peer = self.registry.get(nid)
        except Exception:
            peer = None
        host = str(getattr(peer, 'host', '') or '')
        for key in self._peer_identity_keys(nid, host):
            item = self._peer_volume.get(key)
            if item is not None and now - item[1] <= PEER_VOLUME_TTL_S:
                return max(0.0, min(1.0, float(item[0])))
        return 1.0

    def _received_peak_for(self, node_id: str) -> float:
        '''这台发送方的流**实际收到的峰值**（解码后、乘任何增益之前）。

        `JitterBuffer.peak` 记的是接收端对原始 PCM 的滑动最大值，与 `vol` 无关 ——
        正好拿来和手机上报的 vol 做同比例比较。多路流取最大（同一台设备的多路音源
        都是它自己的采集，峰值口径一致）。
        '''

        nid = str(node_id or '')
        if not nid:
            return 0.0
        try:
            items = list(self.receiver.streams.copy().items())
        except Exception:
            return 0.0
        # ★ v2.26 第 2 条：流里的 node_id 可能是旧 alias，和路由/统计用的 id 不同。
        aliases = {nid.lower()}
        try:
            peer = self.registry.get(nid)
        except Exception:
            peer = None
        if peer is not None:
            for token in (getattr(peer, 'node_id', ''), getattr(peer, 'device_id', '')):
                if token:
                    aliases.add(str(token).lower())
            for token in getattr(peer, 'alias_ids', []) or []:
                aliases.add(str(token).lower())
        best = 0.0
        for ssrc, info in items:
            if str(getattr(info, 'node_id', '') or '').lower() not in aliases:
                continue
            buf = self.receiver.buffers.get(ssrc)
            if buf is not None:
                try:
                    value = float(getattr(buf, 'peak', 0.0))
                except (TypeError, ValueError):
                    continue
                if value > best:
                    best = value
        return best

    def _record_peer_vol_history(self, node_id: str, host: str, vol: float) -> None:
        '''记下一条 `vol` 样本，只留最近 12 条（约 24 秒，手机每 2 秒一条）。

        为什么留 12 条而不是只留最后一个：用户调 App 音量时，我们要能回答
        "vol 数值到底有没有跟着动"。连续 12 条都一样，就说明乘法拿到的乘数
        本身没变（问题在采集点），而不是电脑侧没乘 —— 这两种情况的修法完全不同。
        '''
        nid = str(node_id or host or '')
        if not nid:
            return
        hist = self._peer_vol_hist.get(nid)
        if not isinstance(hist, list):
            hist = []
            self._peer_vol_hist[nid] = hist
        hist.append({'t': round(time.time(), 1), 'vol': round(float(vol), 3),
                     'host': str(host or '')})
        del hist[:-12]

    def _peer_vol_series(self) -> dict[str, Any]:
        '''把每台对端的 vol 序列整理成"变没变"的结论，给诊断和状态接口用。

        额外算出 `min/max/changed`：changed=True 才说明大脑收到的乘数在动；
        changed=False 且样本≥6 时，界面可以直接说"这台手机报的媒体音量一直没变"。
        '''
        out: dict[str, Any] = {}
        for nid, items in list(self._peer_vol_hist.items()):
            vals = [float(i.get('vol') or 0.0) for i in items if isinstance(i, dict)]
            if not vals:
                continue
            out[nid] = {
                'host': items[-1].get('host', '') if items else '',
                'count': len(vals),
                'min': round(min(vals), 3),
                'max': round(max(vals), 3),
                'changed': (max(vals) - min(vals)) >= 0.02,
                'samples': list(items[-12:]),
            }
        return out

    def _observe_peer_volume(self, node_id: str, vol: float, now: float) -> None:
        '''把一轮 `(vol, 收到峰值)` 喂进判定窗口；样本够了才提交结论。

判定：峰值比 ≈ vol 比 → 采集端已衰减（PC 不叠加）；
      峰值比 ≈ 1      → 采集在音量之前（PC 仍叠加）。
两者都不像（声音内容自己变了）或音频太小 → 这一轮作废，把基准挪到当下等下一轮。
'''

        nid = str(node_id or '')
        if not nid:
            return
        if self._peer_vol_declared.get(nid):
            return
        peak = self._received_peak_for(nid)
        prev = self._peer_vol_trace.get(nid)
        if prev is None:
            self._peer_vol_trace[nid] = now, vol, peak, 0.0
            return
        at0, vol0, peak0, window_max = prev
        window_max = max(window_max, peak)
        if now - at0 < PEER_VOLUME_DETECT_MIN_S:
            self._peer_vol_trace[nid] = at0, vol0, peak0, window_max
            return
        if peak0 < PEER_VOLUME_AUDIBLE_MIN or window_max < PEER_VOLUME_AUDIBLE_MIN:
            self._peer_vol_trace[nid] = now, vol, peak, 0.0
            return
        if abs(vol - vol0) < PEER_VOLUME_DETECT_DELTA:
            self._peer_vol_trace[nid] = now, vol, window_max, 0.0
            return
        vol_ratio = vol / vol0 if vol0 > 1e-6 else 1.0
        peak_ratio = window_max / peak0
        same_ratio = abs(peak_ratio - vol_ratio) <= max(0.15, abs(vol_ratio) * 0.25)
        flat = abs(peak_ratio - 1.0) <= 0.15
        if same_ratio and not flat:
            verdict = True
        elif flat and not same_ratio:
            verdict = False
        else:
            self._peer_vol_trace[nid] = now, vol, window_max, 0.0
            return
        pending = self._peer_vol_pending.get(nid)
        current = self._peer_vol_verdict.get(nid)
        if current is None or current == verdict:
            self._peer_vol_verdict[nid] = verdict
            self._peer_vol_pending.pop(nid, None)
        else:
            count = pending[1] + 1 if pending is not None and pending[0] == verdict else 1
            if count >= PEER_VOLUME_DETECT_CONFIRM:
                self._peer_vol_verdict[nid] = verdict
                self._peer_vol_pending.pop(nid, None)
            else:
                self._peer_vol_pending[nid] = verdict, count
        self._peer_vol_trace[nid] = now, vol, window_max, 0.0

    def _volume_verdict_for(self, keys: Iterable[str]) -> bool | None:
        '''按若干可能的键（node_id / IP）查判定结论；没有样本返回 None。'''

        for raw in keys:
            key = str(raw or '')
            if not key:
                continue
            if key in self._peer_vol_declared:
                return True
            if key in self._peer_vol_verdict:
                return self._peer_vol_verdict[key]
            nid = self._node_id_for_host(key) if '.' in key else ''
            if not nid:
                continue
            if nid in self._peer_vol_verdict:
                return self._peer_vol_verdict[nid]

    def _peer_vol_source_for(self, keys: list[str]) -> str:
        '''从这台对端的任一身份键里取档位声明（external/silent）；没有返回空串。'''

        for key in keys or []:
            src = self._peer_vol_source.get(str(key or ''))
            if src in ('external', 'silent'):
                return src
        return ''

    def _peer_vol_policy_for(self, keys: list[str]) -> str:
        '''从这台对端的任一身份键里取静音档乘数策略；没有返回空串。'''

        for key in keys or []:
            policy = self._peer_vol_policy.get(str(key or ''))
            if policy in ('internal_only', 'last_nonzero'):
                return policy
        return ''

    def _volume_factor_for(self, vol: float, verdict: bool | None, source: str='') -> tuple[float, str]:
        '''返回 (最终乘数, 判定文本)。`phone_volume_mode` 的强制档在这里优先。

★ 2026-11-08（用户方案）不变式：**两端合计只乘一次**。
  手机 2.20+ 按送声档位决定 media_q14：
    · 外放档 vol_source=external → 手机乘了 STREAM_MUSIC（vol_in_capture=false）；
    · 静音档 vol_source=silent   → 手机不再叠加（vol_in_capture=true）。
  两种档位都已由手机处理过，电脑端系数必须是 1.0，否则就是二次衰减。
  只有老配置的 on/off 才延续"电脑自己乘"的旧语义。
'''

        mode = str(getattr(self.config, 'phone_volume_mode', 'auto') or 'auto').strip().lower()
        if mode == 'off':
            return (1.0, '强制关（不叠加）')
        if mode == 'on':
            return vol, '强制开（叠加）'
        src = str(source or '').strip().lower()
        if src == 'external':
            return (1.0, '外放档：手机已乘系统音量（不叠加）')
        if src == 'silent':
            return (1.0, '静音档：手机不再叠加（不叠加）')
        if verdict is None:
            return vol, '自动·样本不足（按叠加）'
        if verdict:
            return (1.0, '采集端已衰减（不叠加）')
        return vol, '采集在音量之前（叠加）'

    def _volume_decision_text(self, vol: float, peak: float, verdict: bool | None, factor: float, note: str) -> str:
        '''诊断一行：`vol=x.xx  收到峰值=y.yy  判定=…`（用户要"一眼判死"）。'''

        return 'vol=%.2f  收到峰值=%.2f  判定=%s（系数 %.2f）' % (max(0.0, min(1.0, float(vol))), max(0.0, float(peak)), note, float(factor))

    def _beacon_send_state(self) -> tuple[int, bool]:
        """★ 2.46.26：信标里自报的 (send_mode, broadcast)。

        0 = 现在没在送；1 = 点对点；2 = 广播。电脑端以前只把这两个键放在控制
        统计里，信标不带 —— 于是「正在广播的设备」在电脑↔电脑之间永远空着。
        每次发信标现取，用户切完工作状态两秒内对端就能看到。
        """
        # 和 channel_routes 同一判据：广播开着、而且真的选了音源，才算"在广播"。
        # 空音源时一条广播规则都不建，信标里也不该说自己正在广播。
        if bool(self.config.broadcast) and self._broadcast_sources():
            return 2, True
        try:
            active = bool(self.sender.sessions)
        except Exception:
            active = False
        return (1 if active else 0), False

    def _peer_send_mode_for(self, node_id: str) -> tuple[int, bool] | None:
        '''对端声明的 (档位, 是否广播)；没报或已过期返回 None。

        ★ 2026-11-06（Q2）：取"最新的一份声明"，来源有两处 ——
          ① STATS 控制消息里显式的 send_mode/broadcast（存进这台对端的每个身份键）；
          ② 发现层信标里同名字段（每 ~2 秒一封、面向全网，切换瞬间也不会漏）。
        两处都按 PEER_TARGETED_TTL_S 判新鲜度，取时间更近的那份。旧实现只看
        控制消息、且只认一个 node_id 键，身份归一/别名不一致时就会查不到声明，
        广播被误判成点对点而整条拒收。
        '''

        nid = str(node_id or '')
        if not nid:
            return None
        mono = time.monotonic()
        wall = time.time()
        best: tuple[float, int, bool, str] | None = None
        for key in self._peer_identity_keys(nid):
            item = self._peer_send_mode.get(key)
            if item is None:
                continue
            mode, broadcast, at = item
            at = float(at)
            if mono - at > PEER_TARGETED_TTL_S:
                continue
            if best is None or at > best[0]:
                best = (at, int(mode), bool(broadcast), 'ctl')
        peer = None
        try:
            peer = self.registry.get(nid)
            if peer is None:
                peer = self.registry.resolve(nid)
        except Exception:
            peer = None
        declared_at = float(getattr(peer, 'send_state_at', 0.0) or 0.0)
        if peer is not None and declared_at > 0:
            age = wall - declared_at
            if 0.0 <= age <= PEER_TARGETED_TTL_S:
                at_mono = mono - age
                if best is None or at_mono >= best[0]:
                    best = (at_mono, int(getattr(peer, 'send_mode', 0) or 0),
                            bool(getattr(peer, 'broadcast', False)), 'beacon')
        if best is None:
            return None
        return best[1], best[2]

    def _peer_sends_point_to_point(self, node_id: str) -> bool:
        '''对端是不是在对我"点对点送声音"（而不是在走频道广播）。

★ 2026-11-04（Q1 回退修复）：只认**发送端显式声明的模式**，不再用
  `want_listen` 推断。广播（`broadcast=true`）永远不算点对点，哪怕它因为
  残留的 sendIds 同时报了 want_listen。拿不到模式的老版本一律返回 False
  （= 放行，保证"能听"），不允许因为缺字段就静默失败。
'''

        item = self._peer_send_mode_for(node_id)
        if item is None:
            return False
        mode, broadcast = item
        return mode >= 1 and not broadcast

    def _channel_muted_keys(self) -> set[str]:
        '''本机明确「不听」的对端身份键（小写）。空集合 = 正在广播的设备全听。'''
        return {str(x).strip().lower() for x in (self.config.channel_muted or [])
                if str(x).strip()}

    def _channel_mute_identity_keys(self, node_id: str) -> set[str]:
        '''返回可用于这台节点静音匹配的身份键（小写）。

        ★ 2.46.28：只使用 node_id / device_id / instance_id / alias_ids 这些节点
        身份。host/IP 不是节点身份——同一台电脑上的两个实例会共用 IP，而且另一个
        节点下线后，“暂时独占的 IP”还可能重新命中并让旧静音突然复活。老配置里的
        IP 条目保留为无害孤儿，但不参与逐设备静音匹配。
        '''
        nid = str(node_id or '').strip()
        keys = {nid.lower()} if nid else set()
        if not nid:
            return keys
        try:
            peer = self.registry.get(nid) or self.registry.resolve(nid)
        except Exception:
            peer = None
        if peer is None:
            return keys
        peer_id = str(getattr(peer, 'node_id', '') or nid).strip()
        for value in (peer_id, getattr(peer, 'device_id', ''),
                      getattr(peer, 'instance_id', '')):
            text = str(value or '').strip()
            if text:
                keys.add(text.lower())
        for alias in getattr(peer, 'alias_ids', []) or []:
            text = str(alias or '').strip()
            if text:
                keys.add(text.lower())
        return keys

    def _channel_peer_is_muted(self, node_id: str) -> bool:
        '''★ 2.46.25：这台广播设备是否被本机点成「不听」。

        使用与设置 API 相同的节点身份集合；host/IP 不参与逐设备匹配。
        认不出来源时一律不算被静音。
        '''
        muted = self._channel_muted_keys()
        if not muted:
            return False
        return bool(self._channel_mute_identity_keys(node_id) & muted)

    def _zone_peer_is_member(self, node_id: str) -> bool:
        """域音频准入：公域=只收打开域且在公域的设备；私域=只收同一私域成员。"""
        nid = str(node_id or "").strip()
        if not nid:
            return False
        try:
            peer = self.registry.get(nid) or self.registry.resolve(nid)
        except Exception:
            peer = None
        if peer is None:
            return False
        return self._zone_target_is_member(peer)

    def _channel_stream_is_accepted(self, node_id: str) -> bool:
        '''★ 2.42.2（第 2 条）广播口准入：频道在「收听」且这台设备没被点成「不听」。

        与具名路由、点对点声明完全无关 —— 一条的放行/拒收不会影响另一条。
        ★ 2.46.25：逐设备开关在**收包时**判定，所以点一下立刻生效，不用等流重建。
        ★ 2026-12-20：私域激活时广播口承载私域全双工声音 —— 只收同一私域成员。
        '''
        if self._zone_active():
            # ★ 2.59.21：域内声音互通只看「是不是同一域成员」，不受普通「听广播」留下的
            #   逐设备静音名单影响；否则以前静音过的设备进同一域后会被整路拒收不出声。
            return self._zone_peer_is_member(node_id)
        if not bool(self.config.listen):
            return False
        # ★ 2.54：域关闭（或普通听广播）时，不能听到任何打开域的设备（公域或私域）的声音。
        try:
            peer = self.registry.get(node_id) or self.registry.resolve(node_id)
        except Exception:
            peer = None
        if self._zone_peer_declares_zone(peer):
            return False
        return not self._channel_peer_is_muted(node_id)

    def _stream_is_accepted(self, node_id: str, kind: str = 'p2p') -> bool:
        '''接收准入：这条流能不能进本机混音（Q2 的闸门）。

        ★ 2.42.2：按**端口**分成两套独立准入。
        * `kind='channel'`（广播口）→ `_channel_stream_is_accepted`，只看 `config.listen`；
        * 默认 `kind='p2p'`（点对点口）→ 旧判据（具名路由放行、显式点对点拒收、
          广播/老版本放行），与广播开关无关。
        '''

        if str(kind) == 'channel':
            return self._channel_stream_is_accepted(node_id)
        nid = str(node_id or '')
        if not nid:
            return True
        # ★ 2.75（用户第 2 条）：已开启域/私域的设备不走点对点口（它们的域声音走域/广播口）。
        try:
            peer = self.registry.get(nid) or self.registry.resolve(nid)
        except Exception:
            peer = None
        if self._zone_peer_declares_zone(peer):
            return False
        # ★ 2026-11-06（第 1 条，回归到 BUG-20261104-04）：勾「只听」不等于放行点对点。
        #   v2.28 为了修"只听下彻底没声"把这里改成一律放行，结果没开「收听」的手机
        #   也能把点对点流灌进频道通配路由 —— 声音是进来了，但走的是"频道"那条
        #   为广播准备的混音路径，现场表现就是"能听见、卡得很厉害"。
        #   正确语义（用户本轮确认 + 文档铁律）：只听只收**频道广播**；点对点必须
        #   在设备卡片上开「收听」才收。广播仍按 `_peer_sends_point_to_point` 放行。
        if self._accepted_routes_for(nid):
            return True
        return not self._peer_sends_point_to_point(nid)

    def _accepted_routes_for(self, node_id: str) -> set[str]:
        '''只为这台设备建过、且真的指向本机的路由（不含通配频道那条）。'''

        nid = str(node_id or '')
        if not nid:
            return set()
        specific = set()
        for route_id, entry in self.desired_sinks().items():
            if '*' in (entry['rule'].get('from') or []):
                continue
            if any((peer.node_id == nid for peer in entry['peers'])):
                specific.add(route_id)
        return specific

    def _volume_verdict_for_rule(self, rule: dict[str, Any]) -> bool | None:
        '''这条具名路由的来源设备有没有已判定的结论（键可能是 node_id 或 IP）。'''

        keys = []
        for raw in rule.get('from') or []:
            token = str(raw or '').strip()
            if token:
                if token == '*' or is_self_token(token, self.node_id, self.name):
                    continue
                keys.append(token)
                try:
                    peer = self.registry.resolve(token)
                except Exception:
                    peer = None
                if peer is not None:
                    keys.extend(self._peer_identity_keys(
                        str(getattr(peer, 'node_id', '') or ''),
                        str(getattr(peer, 'host', '') or '')))
                else:
                    nid = self._node_id_for_host(token)
                    if nid:
                        keys.append(nid)
            continue
        return self._volume_verdict_for(keys)

    def _volume_verdict_for_node(self, node_id: str) -> bool | None:
        '''通配路由只能按流的发送方 node_id（外加它的 IP）查结论。'''

        nid = str(node_id or '')
        if not nid:
            return
        try:
            peer = self.registry.get(nid)
        except Exception:
            peer = None
        host = str(getattr(peer, 'host', '') or '')
        return self._volume_verdict_for(self._peer_identity_keys(nid, host))

    def _apply_sink_gain(self, engine: Any, rule: dict[str, Any]) -> None:
        '''播放端最终增益 = 路由增益 × 来源设备的音量系数。

★ 2026-11-04（Q1）：这是用户要的那条式子，单测钉住它；三个分量也写进
  `describe()`，面板/诊断看到 "0.80 × 0.50 → 0.40" 就能判断乘算有没有发生。
★ 2026-11-04（Q2）：中间那个系数不再无条件等于 `vol` —— 判定出"采集端已衰减"
  时它是 1.0（`_volume_factor_for`），避免把手机音量乘成平方。
'''

        route_gain = float(rule.get('gain', 1.0))
        vol, vol_key = self._peer_media_volume_source(rule)
        verdict = self._volume_verdict_for([vol_key]) if vol_key else None
        if verdict is None:
            verdict = self._volume_verdict_for_rule(rule)
        factor, note = self._volume_factor_for(vol, verdict,
                                               self._peer_vol_source_for([vol_key]) if vol_key else '')
        engine.gain = route_gain * factor
        engine.route_gain = route_gain
        engine.media_vol = vol
        engine.media_vol_source = vol_key
        engine.volume_factor = factor
        engine.volume_note = note
        engine.mute = bool(rule.get('mute'))

    def _apply_stream_volume(self) -> None:
        '''把"来源音量"写到**每条流**上（只有通配路由需要，见 `mix_by_route`）。

        具名路由的播放端增益已经在 `_apply_routes_once` 里乘过，这里的流必须保持
        1.0；否则一路声音会被乘两次（用户提醒过的"平方衰减"）。
        '''

        try:
            items = list(self.receiver.streams.copy().items())
        except Exception:
            return
        try:
            rules = {rid: entry['rule'] for rid, entry in self.desired_sinks().items()}
        except Exception:
            return
        for ssrc, info in items:
            buf = self.receiver.buffers.get(ssrc)
            if buf is not None:
                wildcard = any(('*' in (rules.get(rid, {}).get('from') or []) for rid in buf.route_ids or ()))
                if wildcard:
                    vol = self._peer_media_volume_for_node(info.node_id)
                    verdict = self._volume_verdict_for_node(info.node_id)
                    factor, _note = self._volume_factor_for(
                        vol, verdict, self._peer_vol_source_for(self._peer_identity_keys(str(info.node_id or ''), str(getattr(info, 'host', '') or ''))))
                    buf.source_gain = factor
                else:
                    buf.source_gain = 1.0

    def _peers_with_media_volume(self) -> list[dict[str, Any]]:
        '''`registry.snapshot()` + 每台设备最近上报的媒体音量（Q2 验收用）。

        只读快照，不改发现表。`media_vol=None` 的含义很明确：这台设备没发过 vol
        （老版本手机 / 还没装 2.10），PC 端按 1.0 处理，行为与升级前完全一致。
        '''

        now = time.monotonic()
        peers = self.registry.snapshot()
        for peer in peers:
            value = None
            age = None
            hit_key = ''
            nid = str(peer.get('node_id') or '')
            host = str(peer.get('host') or '')
            keys = self._peer_identity_keys(nid, host)
            # ★ v2.26 第 2 条：诊断必须说清"查了哪些键、哪个命中"。
            #   `media_vol_key` 为空 = 这台设备一条 vol 都没有对上（不是"旧版不发"就一定是键的问题）。
            for key in keys:
                item = self._peer_volume.get(key)
                if item is None:
                    continue
                raw_value, at = item
                if not now - at <= PEER_VOLUME_TTL_S:
                    continue
                value = float(raw_value)
                age = now - at
                hit_key = key
                break
            peer['media_vol'] = round(max(0.0, min(1.0, value)), 2) if value is not None else None
            peer['media_vol_age_s'] = round(age, 1) if age is not None else None
            peer['media_vol_key'] = hit_key
            peer['media_vol_keys'] = keys
            verdict = self._volume_verdict_for(keys)
            source = self._peer_vol_source_for(keys)
            peak = self._received_peak_for(nid) if nid else 0.0
            factor, note = self._volume_factor_for(value if value is not None else 1.0, verdict, source)
            peer['vol_peak'] = round(peak, 2)
            peer['vol_verdict'] = verdict
            # ★ 2026-11-08：电脑端"读到手机当前实际模式"的三个字段（界面中文显示用）。
            peer['vol_mode'] = source or None
            peer['vol_source'] = source or None
            peer['vol_policy'] = self._peer_vol_policy_for(keys) or None
            peer['vol_in_capture'] = True if source == 'silent' else (False if source == 'external' else None)
            peer['volume_factor'] = round(factor, 2)
            peer['volume_note'] = (
                'vol=未上报（已按 node_id/device_id/旧别名/IP 查过 %s，未命中；'
                '手机 2.14 应发 vol，若手机在送声请把诊断里的 vol 键发给我们）'
                % ('、'.join(keys) or '无可用键')
                if value is None else self._volume_decision_text(value, peak, verdict, factor, note))
            declared = self._peer_send_mode_for(nid)
            peer['send_mode'] = declared[0] if declared is not None else None
            peer['broadcast'] = declared[1] if declared is not None else None
            continue
        return peers

    def _request_bluetooth(self, node_id: str, name: str) -> None:
        """对端（手机）点「走蓝牙」：由**电脑这边**去连它的蓝牙。

        用户原话（2026-10-15）：「手机确认走蓝牙后应当由电脑发送蓝牙请求并配对互相连接」。

        为什么必须节流（30 秒一台只试一次）：这条请求会跟着每 2 秒一次的统计包
        幂等地重复到达，而一次连接要跑几秒 PowerShell 起一个 helper —— 不节流就会
        反复去连，把用户正握着的音频链路顶掉。
        """
        key = str(node_id or name or "")
        if not key:
            return
        now = time.monotonic()
        if now - float(self._bt_request_at.get(key, 0.0)) < 30.0:
            return
        self._bt_request_at[key] = now
        self._bt_requests[key] = {"name": name, "at": time.time(), "state": "connecting",
                                 "ok": False}
        self.note("对端「%s」请求走蓝牙，正在连它…" % name)

        def run() -> None:
            try:
                from . import bluetooth as bt

                result = dict(bt.connect_by_name(name) or {})
            except Exception as exc:
                result = {"ok": False, "state": "error", "error": str(exc)}
            result.update({"name": name, "at": time.time()})
            self._bt_requests[key] = result
            self.note("蓝牙连接「%s」：%s" % (name, result.get("error") or result.get("state") or "完成"))

        threading.Thread(target=run, name="audiomixing-bt-request", daemon=True).start()

    def bluetooth_requests(self) -> list[dict[str, Any]]:
        """对端请求过蓝牙的记录（面板 ⑦ 和诊断报告要看）。"""
        return list(self._bt_requests.values())

    def _node_id_for_host(self, host: str) -> str:
        '''按 IP 从发现表反查对端的**真实** node id；查不到返回空串。

为什么要它：T_STATS 的负载里可能没有 node 字段（手机端就是如此），而
"给谁自动开门""跟谁同步音量"都必须认 id。发现表里的对端记录一直带着 id，
按来源 IP 就能对上 —— 也不依赖对端升级。查不到就退回原来的行为（不认领）。

★ 2026-11-04（审计 B1，第 2 轮）：只认真实身份，**不许**把 `manual:<IP>`
  占位当成身份。手动添加设备时 `add_manual()` 会先写一条 `manual:IP`，
  而真实身份（信标 / HTTP 探测）是另一条记录、同一个 host。`resolve(host)`
  按字典顺序可能先命中占位 —— 于是流的 `node_id` 被写成 `manual:IP`，
  而路由里写的是真实 id，永远匹配不上；`_refresh_stream_identities()`
  又只补空身份，这条流于是整场不出声（用户看到的就是"手动加的设备没声音"）。
  这里改成遍历同 host 的记录、只取真实 id（占位一律跳过）；同时按
  `last_seen` 取最新的那台，避免同一 IP 上多条记录时取到旧的。
'''

        host = str(host or '').strip()
        if not host:
            return ''
        # ★ 2.46.29：不能在这里先 `resolve(host)` 并返回第一条精确匹配。
        #   resolve 的字典顺序可能让旧实例或手动占位先命中，使下面的“同 IP 取最新”
        #   永远执行不到。直接遍历全部记录，跳过 manual 占位，再按 last_seen 选择。
        # ★ 2026-12-26：同一台设备的 USB / 有线 / Wi-Fi 可能各自发来音频包，来源 IP
        #   不一定等于当前选中的 peer.host；必须把 peer.hosts 里的历史地址也认成同一台。
        try:
            peers = self.registry.all()
        except Exception:
            return ''
        best = None
        for other in peers:
            oid = str(getattr(other, 'node_id', '') or '')
            if not oid or oid == self.node_id or oid.lower().startswith('manual:'):
                continue
            other_hosts = set()
            for value in [getattr(other, 'host', '')] + list(getattr(other, 'hosts', None) or []):
                text = str(value or '').strip()
                if text:
                    other_hosts.add(text)
            if host not in other_hosts:
                continue
            if best is None or float(getattr(other, 'last_seen', 0.0) or 0.0) > float(getattr(best, 'last_seen', 0.0) or 0.0):
                best = other
        if best is not None:
            return str(getattr(best, 'node_id', '') or '')
        return ''

    def _mirror_remote_smart(self, node_id: str, name: str, host: str, on: bool) -> bool:
        """对端说它对本机开了/关了智连 → 本机镜像同一份名单（点对点相互智连）。

        返回 True 表示本机名单真的变了（调用方据此立即推统计把新状态发回去）。
        · 开启：对端打开 → 本机也加入这台设备（双向自动收听/赠送都放行，不需要两边各开一次）。
        · 关闭：只有**先看到过对端 true、现在变成 false** 才镜像关闭；首次收到 false
          不撤销本机刚打开的开关（否则请求还没到对端时，对方上一轮 false 会把本机开关弹掉）。
        · 广播模式下不镜像（智连只服务点对点）。
        """
        if bool(getattr(self.config, 'broadcast', False)):
            return False
        peer_key = str(node_id or host or '').strip().lower()
        if not peer_key:
            return False
        prev = self._peer_smart_seen.get(peer_key)
        self._peer_smart_seen[peer_key] = bool(on)
        keys = [str(x).strip() for x in (getattr(self.config, 'smart_link', None) or []) if str(x).strip()]
        low = {k.lower() for k in keys}
        if on:
            add: list[str] = []
            for value in (node_id, name):
                text = str(value or '').strip()
                if text and text.lower() not in low and text not in add:
                    add.append(text)
            if not add:
                return False
            self.config.smart_link = (keys + add)[:16]
            try:
                self.config.save()
            except Exception:
                pass
            self.note('「智连」相互生效：%s 那边已开启，本机同步打开' % (name or node_id or host))
            return True
        if prev is not True:
            return False
        targets = {str(v).strip().lower() for v in (node_id, name) if str(v).strip()}
        if not targets:
            return False
        kept = [k for k in keys if k.lower() not in targets]
        if len(kept) == len(keys):
            return False
        self.config.smart_link = kept
        try:
            self.config.save()
        except Exception:
            pass
        self.note('「智连」相互关闭：%s 那边已关闭，本机同步关闭' % (name or node_id or host))
        return True

    def smart_link_keys(self) -> set[str]:
        """开了「智连」的设备（node_id / 名字，小写）。

        ★ 2026-10-18 用户第 6 条：这张名单取代了原来的两个旧口径
          （全局总开关 auto_accept_listen + "关过一次就永不再自动"的黑名单 listen_optout）。
          旧口径正是他报的第 1 条那个 bug 的根因：手机端关过一次收听，之后电脑再怎么点
          「送给它」，手机都永远不再自动打开收音。现在只有一件事说了算 ——
          **这台设备你有没有点开「智连」**：开了就一定自动，没开就一定不自动，不存在中间态。
        """
        return {str(x).strip().lower()
                for x in (getattr(self.config, "smart_link", None) or []) if str(x).strip()}

    def smart_link_allows(self, node_id: str, name: str='') -> bool:
        '''这台设备有没有开「智连」（node_id 或名字命中都算）。

        ★ 2026-11-04（A 硬规则）：广播模式**不允许**和智连组合。广播是"所有人一起听"，
        智连是"具名点对点自动接"，两者语义冲突；本机广播开着时这里一律返回 False，
        面板上的智连按钮同时置灰并给出原因（见 status 的 smart_available / smart_reason）。
        '''

        if bool(getattr(self.config, 'broadcast', False)):
            return False
        keys = self.smart_link_keys()
        if not keys:
            return False
        return any((str(v).strip().lower() in keys for v in (node_id, name) if str(v).strip()))

    def set_smart_link(self, node_id: str, name: str='', on: bool=True) -> dict[str, Any]:
        '''把一台设备加进/移出「智连」名单（就是设备卡片上那颗按钮）。'''

        if on and bool(getattr(self.config, 'broadcast', False)):
            return {'ok': False, 'on': False, 'reason': 'broadcast', 'error': '广播模式不能和智连组合：智连只服务具名点对点。请先关闭广播。'}
        keys = [str(x).strip() for x in getattr(self.config, 'smart_link', None) or [] if str(x).strip()]
        targets = {k.lower() for k in (node_id, name) if str(k).strip()}
        kept = [k for k in keys if k.lower() not in targets]
        if on:
            for value in node_id, name:
                value = str(value).strip()
                if not value:
                    continue
                if value not in kept:
                    kept.append(value)
        self.config.smart_link = kept[:16]
        try:
            self.config.save()
        except Exception:
            pass
        self.note(f'「智连」{'已开' if on else '已关'!s}：{name or node_id!s}')
        try:
            self.apply_smart_link_now()
        except Exception:
            pass
        # ★ 2026-12-19：立刻把「本机对这台设备是否开了智连」随统计报过去，对端镜像成相互智连。
        try:
            self.push_peer_stats_now()
        except Exception:
            pass
        return {'ok': True, 'smart_link': kept, 'on': bool(on)}

    def note_manual_listen_off(self, node_id: str, name: str='') -> None:
        '''★ 2026-11-04（A4）手动优先：用户手动关掉那条**自动打开的**收听 →
        这台设备的「智连」按钮随之关闭，直到用户下次人工再打开。

        为什么必须在删除路由的**同一个请求里**做：如果只删路由、智连还开着，
        下一包音频到达 `_queue_auto_listen` 会立刻把它又自动打开 ——
        现场就是用户说的"你越关它越开"。这里一次把名单里的 id/名字都摘掉。
        '''

        caller = str(node_id or '').strip()
        if not caller:
            return
        keys = [str(x).strip() for x in getattr(self.config, 'smart_link', None) or [] if str(x).strip()]
        targets = {caller.lower()}
        for value in name, self._peer_name_of(caller):
            text = str(value or '').strip()
            if text:
                targets.add(text.lower())
        kept = [k for k in keys if k.lower() not in targets]
        if len(kept) == len(keys):
            return
        self.config.smart_link = kept
        try:
            self.config.save()
        except Exception as exc:
            self.note('手动关闭收听时保存智连名单失败：%s' % exc)
        self.note('用户手动关闭自动收听 → 已同时关闭「%s」的智连（下次人工打开才恢复）' % (name or caller))

    def apply_smart_link_now(self) -> dict[str, Any]:
        """「智连」名单刚变 → **立刻**按新名单建/撤自动收听路由，不等下一包统计。

        ★ 2026-11-01 用户：「电脑的智连不是真实反馈，功能不完整」。
          旧实现只把名单写进配置：打开后要等对端下一次送声音（或下一轮统计包）
          才会真的自动收听；关掉后也要等清扫线程下一轮才撤。中间这段时间卡片上的
          按钮已经变色，实际什么也没发生 —— 这就是"不是真实反馈"。
          这里把两件事都做成同步的：关掉的立刻撤（`_sweep_unwanted_auto_routes`），
          打开并且**对端正在送声音**的立刻建收听路由（没在送就不建，避免平白占用
          输出设备，只显示"等它送声音"）。
        """
        # 1) 关掉的那些：把替它自动建的收听路由立刻收回
        try:
            self._sweep_unwanted_auto_routes()
        except Exception as exc:
            self.note("「智连」关闭后的清理失败：%s" % exc)
        # 2) 打开的那些：只对"现在真的有流进来"的设备立刻建路由
        live_ids: set[str] = set()
        try:
            for item in (self.receiver.stats().get("streams") or []):
                node_id = str(item.get("node_id") or "")
                host = str(item.get("host") or "")
                if node_id:
                    live_ids.add(node_id.lower())
                elif host:
                    mapped = self._node_id_for_host(host)
                    if mapped:
                        live_ids.add(mapped.lower())
        except Exception:
            pass
        granted: list[str] = []
        try:
            peers = list(self.registry.snapshot() or [])
        except Exception:
            peers = []
        for item in peers:
            node_id = str(item.get("node_id") or "")
            name = str(item.get("name") or "")
            host = str(item.get("host") or "")
            if not node_id or node_id == self.node_id:
                continue
            if not self.smart_link_allows(node_id, name):
                continue
            if node_id.lower() not in live_ids:
                continue
            try:
                self._grant_listen_request(node_id, name, host)
            except Exception as exc:
                self.note("「智连」立刻收听失败：%s" % exc)
                continue
            if node_id in self._auto_listen_granted:
                granted.append(name or node_id)
        if granted:
            self.note("「智连」已生效：%s 正在送声音，已立刻打开收听" % "、".join(granted))
        return {"granted": granted, "smart": sorted(self.smart_link_keys())}

    def _bt_phone_endpoint(self, phone: str) -> str:
        """这台手机的 A2DP SNK 采集端点名；当前没到就返回空串。

        注意不能把"手机名"直接写进 channel_sources：音源解析认的是完整设备名
        （`麦克风 (<手机> A2DP SNK)`）。2026-10-18 那版自动收编写的是短名，
        所以在 `_live_channel_sources()` 里永远解析不到 —— 看起来"开了智连却没反应"。
        """
        want = str(phone or "").strip()
        if not want:
            return ""
        for dev in (getattr(self, "devices", None) or []):
            if getattr(dev, "kind", "") != audio_base.KIND_SOURCE:
                continue
            if bt_sink_phone_name(getattr(dev, "name", "") or "") == want:
                return str(getattr(dev, "name", "") or "")
        # ★ 2026-10-26：WASAPI 的 ACTIVE 枚举里没有这块 A2DP SNK，但注册表里是 active。
        #   名字仍然要返回；采集端会用注册表里的 MMDevice id 直接 GetDevice。
        try:
            from . import bluetooth as _bt

            for entry in _bt.mmdevice_endpoints(want):
                if entry.get("active") and entry.get("name"):
                    return str(entry["name"])
        except Exception:
            pass
        for selector in (self.config.channel_sources or []):
            if bt_sink_phone_name(str(selector)) == want:
                return str(selector)
        return ""

    def _peer_name_of(self, node_id: str) -> str:
        """node_id → 显示名（注册表里的记录就带着名字）；查不到就回空串。

        为什么不用 webui 里那个 `_name_of`：那是界面层的局部函数，引擎里没有它 —— 直接写
        `self._name_of` 会被 AttributeError 吞掉（except 里返回 False），表现出来就是
        "智连开着也不生效"。这个坑 2026-10-19 就是它造成的，测试当场抓到。
        """
        try:
            peer = self.registry.get(node_id)
            return str(getattr(peer, "name", "") or "")
        except Exception:
            return ""

    def _smart_wants_listen(self, node_id: str) -> bool:
        """要不要请求对端"自动收听本机" —— 只看这张设备的「智连」（默认关）。

        ★ 2026-10-19 用户实测：「无论是否开启智连，设备都自动开启「听」「送」」。
          根因之一是这条请求（want_listen）原来无条件发出去 —— 对端（旧版本尤其）收到就替
          它自己开了收听。智连没开就不发这个请求，「自动开听」从源头上就没有了。
        """
        try:
            return self.smart_link_allows(node_id, self._peer_name_of(node_id))
        except Exception:
            return False

    def _peer_supports_smart(self, node_id: str) -> bool:
        """对端信标里有没有 `smart:1`（它收到 want_listen 后由**它自己**决定）。

        为什么不能只信本机的「智连」：请求的接受方是它，不是我们。旧版本没有这个键，
        只能按老口径保守发（本机开了智连才发），免得旧版本收到就替自己打开收听。
        """
        if not node_id:
            return False
        try:
            peer = self.registry.get(node_id)
            return bool(getattr(peer, "smart", False))
        except Exception:
            return False

    def _is_auto_route(self, rule: dict[str, Any]) -> bool:
        """这条路由是不是"自动建的"。

        ★ 2026-10-19：判据必须**跨版本**成立 —— 对端可能还是旧版本（v1.34 / 没重装的手机），
          它建的那条自动收听路由里**没有 `auto` 字段**（这个字段是 v1.35 才有的），只看 `auto`
          会让旧版本推来的自动路由被当成"用户手动建的"，照样收发、按钮照样自动亮（用户实测
          看到的就是这个）。所以三个特征任一命中就算自动：`auto` 字段 / id 前缀 `auto-listen-` /
          label 文本（这三样里 id 前缀自 v1.28 就没变过）。
        """
        if bool(rule.get("auto")):
            return True
        if str(rule.get("id") or "").startswith("auto-listen-"):
            return True
        return str(rule.get("label") or "").strip() == AUTO_LISTEN_LABEL

    def _auto_route_unwanted(self, rule: dict[str, Any]) -> bool:
        """这条自动路由的"对面那台设备"没有开「智连」吗？（两个方向都按这个判）"""
        if not self._is_auto_route(rule):
            return False
        try:
            for token in list(rule.get("from") or []) + list(rule.get("to") or []):
                token = str(token or "")
                if not token or token == "*":
                    continue
                if is_self_token(token, self.node_id, self.name):
                    continue
                if not self.smart_link_allows(token, self._peer_name_of(token)):
                    return True
            return False
        except Exception:
            return False

    def _sweep_unwanted_auto_routes(self) -> None:
        """清掉"本机没开智连、却被自动建出来"的路由 —— **听、送两个方向都清**。

        ★ 2026-10-19 用户实测：「无论是否开启智连，设备都自动开启「听」「送」」。
          这类路由留着，卡片上那两颗按钮就会自己亮起来（用户看到的就是这个），
          所以直接清掉、并记进"已删除"名单挡一段时间（挡住对端把同样的 id 再推回来），
          让面板如实显示"关着"。等用户真的点了「智连」，对端再请求时才会重新建（那是应该的）。
        两个来源都在这里收口：
          · 本机自己曾经替对端建的（现在请求已经不发，这些是历史残留）；
          · 对端（旧版本）建好推过来的（判据见 _is_auto_route，跨版本认得出来）。
        """
        unwanted = [str(r.get("id") or "") for r in self.routes
                    if r.get("id") and self._auto_route_unwanted(r)]
        if not unwanted:
            return
        gone = set(unwanted)
        self.set_routes([r for r in self.routes if str(r.get("id") or "") not in gone],
                        drop=unwanted)
        self._note_once("清掉了 %d 条「智连没开、却被自动建出来」的路由（听/送两个方向都清）"
                        % len(unwanted))

    def _queue_auto_listen(self, node_id: str, name: str, host: str) -> None:
        """收到一路没有路由的流：如果本机给这台设备开了「智连」，排队自动收听。

        只入队，不改路由表 —— 这个函数在接收线程上被调用，那里正握着 receiver 的锁，
        最多只能记一笔，真正的 set_routes 要回维护线程做。
        """
        # ★ 2026-11-01：手机端的音频流往往**没有 node_id**（它只发 T_AUDIO，不发 HELLO），
        #   这里原来直接 return，正是"手机开了智连、电脑却不自动收"的另一半成因。
        #   按来源 IP 从发现表反查一次即可（不依赖对端升级）。
        if not node_id:
            node_id = self._node_id_for_host(host)
        if not node_id:
            return
        if not name:
            name = self._peer_name_of(node_id)
        try:
            if not self.smart_link_allows(node_id, name):
                return
        except Exception:
            return
        # ★ 2026-11-04（第 8 条）：新的音频包到了 → 上一次的"已挂断"记录立刻作废。
        #   否则卡片会一直写"已挂断 · 待命"，而实际声音已经在流 —— 状态与时间对不上。
        self._auto_listen_hangs.pop(node_id, None)
        with self._pending_auto_lock:
            self._pending_auto_listen[node_id] = {"name": name, "host": host}

    def _apply_pending_auto_listen(self) -> None:
        """维护线程：把排队中的「智连」自动收听落成路由。"""
        with self._pending_auto_lock:
            pending = list(self._pending_auto_listen.items())
            self._pending_auto_listen.clear()
        for node_id, info in pending:
            name = str(info.get("name") or "")
            if not self.smart_link_allows(node_id, name):
                continue
            try:
                self._grant_listen_request(node_id, name, str(info.get("host") or ""))
            except Exception as exc:
                self.note("「智连」自动收听失败：%s" % exc)
                continue
            record = self._auto_listen_granted.get(node_id) or {}
            if record.get("created"):
                self.note("「智连」：%s 正在送声音过来 → 已自动打开收听" % (name or node_id))

    def _grant_listen_request(self, node_id: str, name: str, host: str) -> None:
        '''对端说"我在给你发声音，请收听我" → 自动建一条 从它到本机 的路由。

★ 2026-10-18 用户第 6 条：判据只剩一条 —— **这台设备有没有开「智连」**。
  开了就一定自动打开收听；没开就什么都不做（也不再记"被拒"的账：
  用户明确说那种自动打开的提示/警告不要出现在界面上）。
  顺带修掉用户第 1 条「电脑主动发送声音手机不会主动接收」——
  旧口径里那个"关过一次就永不再自动"的黑名单，在手机端就是同一个病根，两端一起拆了。
'''

        if not node_id or node_id == self.node_id:
            return
        if bool(getattr(self.config, 'broadcast', False)):
            return
        info = self._peer_send_mode.get(node_id)
        if info and bool(info[1]):
            return
        if not self.smart_link_allows(node_id, name):
            return
        self._auto_stop_requested.pop(node_id, None)
        existing = None
        for rule in self.routes:
            frm = [str(t) for t in rule.get('from') or []]
            to = [str(t) for t in rule.get('to') or []]
            if not node_id in frm:
                continue
            if not any((is_self_token(t, self.node_id, self.name) for t in to)):
                continue
            existing = rule
            break
        if existing is not None:
            self._auto_listen_granted[node_id] = {'node_id': node_id, 'name': name, 'host': host, 'route_id': str(existing.get('id') or ''), 'created': False, 'at': time.time(), 'last_audio': time.monotonic()}
            return
        rule = {'id': 'auto-listen-%s' % short_id(node_id), 'from': [node_id], 'to': [self.node_id], 'gain': 1.0, 'mute': False, 'codec': self.config.codec, 'source_device': '', 'sink_device': '', 'label': AUTO_LISTEN_LABEL, 'origin': node_id, 'auto': True}
        try:
            self._dropped_ids.pop(rule['id'], None)
        except Exception:
            pass
        try:
            self.set_routes(list(self.routes) + [rule])
        except Exception as exc:
            self.note('自动收听失败：%s' % exc)
        self._auto_listen_granted[node_id] = {'node_id': node_id, 'name': name, 'host': host, 'route_id': rule['id'], 'created': True, 'at': time.time(), 'last_audio': time.monotonic()}
        self.note('「%s」请求收听本机 → 已自动加了一条路由（可在面板上一键撤销）' % name)

    def _revoke_auto_listen(self, node_id: str) -> None:
        """只撤掉【自动建的】那一条，用户自己建的路由不动。

        ★ 2026-10-18：这里**不再**顺手把设备写进"永不再自动"名单了。
          那个动作是单向的、界面看不见的，而它造成的症状正是用户报的第 1 条
          （对方一旦被记进去，之后对方再怎么送声音都不会再自动打开）。
          现在"要不要自动"只由设备卡片上的「智连」决定，收回一条路由不改变那个选择。
        """
        if not node_id:
            return
        auto_ids = [str(r.get("id")) for r in self.routes
                    if r.get("auto") and node_id in [str(t) for t in r.get("from") or []]]
        if auto_ids:
            kept = [r for r in self.routes if str(r.get("id")) not in auto_ids]
            try:
                self.set_routes(kept, drop=auto_ids)
            except Exception:
                pass
        self._auto_listen_granted.pop(node_id, None)

    def _sweep_auto_listen_hangs(self) -> None:
        '''★ 2026-11-04（A3）智连挂断：双判据都"没了"才收回自动收听。

判据（用户口述，原样实现）：
  ① 音频包静默 ≥ AUTO_LISTEN_HANG_S（**不是**"现在没声音"：静音音频仍有包，
     `last_audio` 会一直刷新，所以静音永远不会挂）；
  ② 发现端口心跳也没了（信标 age ≥ 阈值）；或者对端显式宣告"停止送"
     （这是"数据流结束"的权威证据，可以替代心跳那一条）。
两条同时成立 → 收回**只撤自动建的那条**路由，并写下可观测字段
`audio_silence_s / heartbeat_s / threshold_s`，诊断页直接显示。
'''

        now = time.monotonic()
        for node_id, info in list(self._auto_listen_granted.items()):
            audio_age = max(0.0, now - float(info.get('last_audio') or now))
            peer = self.registry.get(node_id)
            heartbeat_age = float(peer.age_s) if peer is not None else float('inf')
            requested = node_id in self._auto_stop_requested
            if audio_age < AUTO_LISTEN_HANG_S:
                self._auto_listen_hangs.pop(node_id, None)
                continue
            if heartbeat_age < AUTO_LISTEN_HANG_S:
                if not requested:
                    continue
            created = bool(info.get('created'))
            self._auto_listen_hangs[node_id] = {'node_id': node_id, 'name': str(info.get('name') or ''), 'audio_silence_s': round(audio_age, 2), 'heartbeat_s': None if heartbeat_age == float('inf') else round(heartbeat_age, 2), 'threshold_s': AUTO_LISTEN_HANG_S, 'route_kept': not created, 'reason': 'stop_requested' if requested and heartbeat_age < AUTO_LISTEN_HANG_S else 'dual_silence', 'at': time.time()}
            self._auto_stop_requested.pop(node_id, None)
            self._auto_listen_granted.pop(node_id, None)
            if created:
                self._revoke_auto_listen(node_id)
                self.note('「%s」音频包静默 %.1fs 且心跳消失 → 已收回自动收听' % (info.get('name') or node_id, audio_age))
                continue
            self.note('「%s」音频包静默 %.1fs 且心跳消失 → 已挂断（路由保留，状态回到待命）' % (info.get('name') or node_id, audio_age))
            continue

    def _apply_shared_gain(self, peer_id: str, direction: str, value: float, ts: int) -> None:
        """共享增益：对端调了音量条 → 本机对应那条路由跟着变（谁最后动以谁为准）。

        两条链路的语义（与手机端一致）：
          direction='in'  → 它→我（我的「我听它的」），对端用 gain/gain_ts 报过来；
          direction='out' → 我→它（我的「我送它的」），对端用 gain_rx/gain_rx_ts 报过来。
        判新旧的规则（★ 2026-10-16 按真机反馈重写）：
          · 值一样就只对齐时间戳、绝不回推（否则两端会互相弹）；
          · **本机用户** 1.2 秒内刚动过这条 → 不抢（用户正在拖）；
          · 其余情况**最后到达的为准**（远端一次拖动会连发多个中间值，
            必须让最后一个落地；见本函数末尾 2026-11-01 的说明）。
        ★ 为什么不再拿时间戳判新旧：两台机器的墙钟本来就对不齐。原来那条
          「本机 5 秒没动过才采纳对端的值」在真机上的表现正是用户报的两件事 ——
          拖完音量**对端要等约 5 秒才跟上**，而 5 秒一到又会把一个默认值采纳进来、
          **两条音量条自己刷回 1.00**。延迟和回弹是同一个原因。
          时间戳现在只当"我上次改动的时刻"写回去（报给对方看），不参与该不该采纳的决定。
        """
        rule = self._route_between(peer_id, direction)
        if rule is None:
            return
        rid = str(rule.get("id") or "")
        value = max(0.0, min(2.0, float(value)))
        my_ts = int(self._gain_ts.get(rid, 0))
        if abs(float(rule.get("gain", 1.0)) - value) < 0.005:
            self._gain_ts[rid] = max(my_ts, ts)
            return
        # ★ 2026-11-01：这是**镜像回声**，不是对端用户改的音量。
        #   本机刚把 1.30 报过去，对端把它记成自己那个键，下一包又原样报回来；
        #   如果按"最后到达的为准"采纳，本机刚改的值会被自己上一次的旧值覆盖 ——
        #   现场就是"电脑拖完，手机没变，电脑自己又弹回去"。
        published = self._gain_published.get(rid)
        if (published is not None
                and abs(float(published[0]) - value) < 0.005
                and time.monotonic() - float(published[1]) < GAIN_ECHO_WINDOW_S):
            self._gain_ts[rid] = max(my_ts, ts)
            return
        idle = time.monotonic() - self._gain_local_at.get(rid, 0.0)
        if idle < 1.2:
            return
        updated = [dict(r) if str(r.get("id")) == rid else r for r in self.routes]
        for item in updated:
            if str(item.get("id")) == rid:
                item["gain"] = value
        try:
            self.set_routes(updated)
        except Exception:
            return
        # 采纳对端的时间戳：这样我们下次报出去的还是"这个值最后一次被改的时刻"，
        # 不会用自己的 now 把对端的更新顶掉（那就是回环）。
        self._gain_ts[rid] = max(my_ts, ts)
        # ★ 2026-11-01 真机自测（USB 调试、快速拖动手机滑杆）：
        #   这里原来还写了 `_gain_local_at[rid] = time.monotonic()`，于是**采纳一次对端值**
        #   也被当成"本机用户刚动过"，接下来 1.2 秒内的所有远端更新全被挡掉。
        #   一次拖动会发出很多中间值（1.56 → 1.45 → … → 0.51），第一个到达的 1.45 被采纳，
        #   后面的 0.51 全被这条 hold 挡在门外；两端最后就停在 1.45，松手值反而丢了。
        #   这条 hold 的本意只是"别抢本机用户正在拖的滑杆"—— 只有
        #   `note_local_gain_change()`（本机 UI 真的动了）才该写它。远端连续更新必须按顺序落地。
        self.note("对端把「%s」的音量调成了 %.2f，本机同步过去了"
                  % ("我听它的" if direction == "in" else "我送它的", value))

    def note_local_gain_change(self, route_id: str) -> None:
        """用户在本机动了某条路由的音量条 → 记下时刻（判"谁最后动"用）。"""
        rid = str(route_id or "")
        if not rid:
            return
        self._gain_local_at[rid] = time.monotonic()
        self._gain_ts[rid] = int(time.time() * 1000)

    def push_peer_stats_now(self) -> None:
        """本机刚改了路由表 / 音量 → **立刻**把控制消息推给对端，不等那 2 秒一次的周期。

        用户真机反馈（2026-10-16）：
          · 「两边的音量调同步太慢了，要反应很久」—— 拖完滑块，对端最多要等 2 秒才看见；
          · 「跨端自动启停同样慢」—— 电脑开始/停止送音，手机那一端要等 2 秒才开/关收音。
        这两件事都由 `_send_peer_stats` 承载，而它是 2 秒一次的节流循环。
        这里只做两件事：置一个"这一次别等"的标记，然后叫醒维护循环（它本来就有 wake()）——
        UDP 仍然由维护线程去发，HTTP 请求线程不会为了一个包去等网络。
        """
        self._ctl_push_pending = True
        self.wake()

    def auto_listen_state(self) -> dict[str, Any]:
        '''「智连」当前的实况：哪几台设备开了、以及引擎替它们自动建了哪几条收听路由。

★ 2026-10-18 改口径：以前这里还回一份"被拒请求 + 原因"（denied），因为那时
  自动打开是**默认行为**，被挡下来必须让用户看见。现在默认全关、由每台设备的
  「智连」决定（用户第 6 条），所以没有"被拒"这个概念了 —— 字段一起去掉，
  省得留一份没人看、又在 /api/status 里撑着旧逻辑的数据。
'''

        items = []
        live_now = time.monotonic()
        for info in self._auto_listen_granted.values():
            rule_id = str(info.get('route_id') or '')
            alive = any((str(r.get('id')) == rule_id for r in self.routes))
            peer = self.registry.get(str(info.get('node_id') or ''))
            items.append(dict(info, active=alive, age_s=round(time.time() - float(info.get('at') or 0), 1), audio_silence_s=round(max(0.0, live_now - float(info.get('last_audio') or live_now)), 2), heartbeat_s=None if peer is None else round(float(peer.age_s), 2)))
            continue
        broadcast_on = bool(getattr(self.config, 'broadcast', False))
        # ★ 2026-11-04（第 8 条）：挂断记录里的秒数必须是**现在**的，不是判定那一刻的快照。
        #   卡片、诊断、实际 audio/heartbeat 三个数字要对齐：截图 30 秒后就该是 30 秒左右，
        #   不能一直停在"音频静默 4.2s"而状态却还写收听中。
        now_wall = time.time()
        hangs = []
        for item in self._auto_listen_hangs.values():
            live = dict(item)
            recorded = float(item.get('audio_silence_s') or 0.0)
            live['audio_silence_s'] = round(max(0.0, recorded + (now_wall - float(item.get('at') or now_wall))), 2)
            peer = self.registry.get(str(item.get('node_id') or ''))
            beat = None if peer is None else round(float(peer.age_s), 2)
            if beat is None:
                beat = item.get('heartbeat_s')
            else:
                beat = max(float(beat), float(item.get('heartbeat_s') or 0.0))
            live['heartbeat_s'] = beat
            hangs.append(live)
        hangs.sort(key=(lambda item: float(item.get('at') or 0)), reverse=True)
        hangs = hangs[:8]
        return {'items': items, 'label': AUTO_LISTEN_LABEL, 'smart': sorted(getattr(self.config, 'smart_link', None) or []), 'available': not broadcast_on, 'reason': '广播模式不能和智连组合：智连只服务具名点对点。' if broadcast_on else '', 'hang_threshold_s': AUTO_LISTEN_HANG_S, 'hangs': hangs}

    def smart_link_accepts(self, name: str) -> bool:
        """这台设备的声音要不要"自动收下并播放" —— 只看它有没有开「智连」。

        ★ 2026-10-18 用户（图2）：「「正在发送的手机自动播放」就是蓝牙的「智连」」——
          原来那个面板上的全局勾（`config.auto_play`）就是这个判断，现在整块删掉：
          局域网设备看 `smart_link`（卡片上的「智连」）。
        ★ v2.42：蓝牙侧的「智连」（`config.autoconnect`）已整条下线（和「打开」重复），
          所以这里只看局域网那张名单；蓝牙声音由 Windows 直接播放，不再走自动收编。
        """
        want = str(name or "").strip().lower()
        if not want:
            return False
        try:
            return bool(self.smart_link_allows("", want))
        except Exception:
            return False

    def _auto_play_sources(self) -> None:
        """把**已经开了「智连」的那台设备**正在送进来的声音收编成音源（= 自动播放）。

        ★ 2026-10-18 用户（图2）：这条原来由一个全局开关（面板上「正在发送的手机自动播放」）
          无条件打开 —— 现在改成**逐台设备**判断，判据就是那张卡片上的「智连」，默认关。
          少了这个开关不等于少了能力：没开「智连」的设备仍然可以手动加进「音源」
          （频道那一页的「加入并开直通」，或者手机上自己点「收听」），只是不替用户做主。
        """
        from .audio.backends import netmic as netmic_backend
        try:
            names = [m.name for m in netmic_backend.active()
                     if not m.muted and self.smart_link_accepts(m.name)]
        except Exception:
            return
        # ★ 2026-10-26 用户重新钉死「智连」语义：
        #   蓝牙智连 = 打开软件时自动尝试连接一次配对过的蓝牙设备；
        #   连上后手机媒体音频由 **Windows 直接播放**（用户真机：手机蓝牙在播放，
        #   电脑也能听到），不再把 A2DP SNK 采集端点自动塞进「音源」——
        #   那会让本工具再采一遍、再放一遍，和系统播放叠在一起（回声/断续）。
        #   需要把手机声音转发到别的设备/频道时，仍然可以手动在「音源」里选它。
        if not names:
            return
        # A name whose phone has been gone for a while is dropped from the sources: it
        # would otherwise accumulate forever (renamed phones, one-off tests), and every
        # stale name is one more thing that can keep the mix from opening. Auto-play
        # re-adopts the phone the moment it comes back (while its 「智连」 is on), so
        # nothing is lost.
        try:
            gone = [m.name for m in netmic_backend.MICS.values()
                    if m.bytes_in > 0 and (time.monotonic() - m.last_push) > PRUNE_AFTER_S]
        except Exception:
            gone = []
        if gone:
            kept = [str(s).strip() for s in self.config.channel_sources if str(s).strip() not in gone]
            if len(kept) != len([s for s in self.config.channel_sources if str(s).strip()]):
                self.config.channel_sources = kept
                self._note_once("音源里这些手机已不在，已移出：%s" % "、".join(gone))
                try:
                    self.config.save()
                except Exception:
                    pass
        current = [str(s).strip() for s in self.config.channel_sources]
        added = [n for n in names if n not in current]
        if not added:
            return
        self.config.channel_sources = current + added
        if not self.config.local:
            self.config.local = True
        self._note_once("「智连」自动收下正在发送的设备：%s" % "、".join(added))
        try:
            self.config.save()
        except Exception:
            pass

    def _local_capture_names(self) -> set[str]:
        """这台电脑现在真的能采到的设备名（小写）。

        判定口径只有一条：名字出现在本机采集设备清单里。刻意【不】用
        `find_device()`：它还会按 id 匹配，而 Windows 后端给端点编号，
        于是一台早就不在送声音的手机也能"解析"到恰好占了那个编号的随便哪块设备
        （这正是以前把耳机当成音源、还被反馈保护判成啸叫的原因）。

        ★ 2.52.17：WASAPI 枚举 + 蓝牙注册表端点清单做 2 秒短缓存（见
        `_fresh_device_list`），否则每次 `/api/status` 要枚举两轮、耗时 55~70ms。
        手机刚开始送声音（netmic）不在缓存里等 —— 那只是一个加锁取列表的极便宜
        调用，每次都现取，保证手机一开送就能被认出来。
        """
        now = time.monotonic()
        fn = audio_base.list_all_devices
        own = self.devices
        cache = getattr(self, "_capture_names_cache", None)
        if (isinstance(cache, dict) and cache.get("fn") is fn
                and cache.get("own") is own
                and now - float(cache.get("at") or 0.0) < 2.0):
            names = set(cache.get("names") or ())
        else:
            names = {d.name.strip().lower() for d in self.devices
                     if d.kind == audio_base.KIND_SOURCE and d.name}
            try:
                # 外加一份现列的清单（短缓存内复用）：手机刚开始送声音时，
                # 先出现在这里，比周期性刷新更快一步（周期刷新最多 4 秒一次）。
                names |= {d.name.strip().lower() for d in self._fresh_device_list()
                          if d.kind == audio_base.KIND_SOURCE and d.name}
            except Exception:
                pass
            try:
                # ★ 2026-10-26：部分 Intel/Realtek 蓝牙驱动把 A2DP SNK 端点标成 active，
                #   但 WASAPI 的 ACTIVE 枚举里没有它。名字要认，采集端再按注册表 id 打开。
                from . import bluetooth as _bt

                names |= {str(e.get("name") or "").strip().lower()
                          for e in _bt.mmdevice_endpoints("") if e.get("active")}
            except Exception:
                pass
            self._capture_names_cache = {"fn": fn, "own": own, "at": now,
                                         "names": set(names)}
        try:
            from .audio.backends import netmic as _netmic
            names |= {str(m.name or "").strip().lower()
                      for m in _netmic.active() if str(m.name or "").strip()}
        except Exception:
            pass
        return names

    def _live_channel_sources(self) -> tuple[list[str], list[str]]:
        """Split the configured sources into (usable now, not available now).

        A name that cannot be resolved would make the whole mix fail to open, and then
        nothing plays at all - which is a very confusing way to react to a phone that
        happens to be away, or to a stale name left behind when a phone was renamed.

        用不了的名单不再"静默丢掉"：`_explain_selectors()` / `channel_sources_report()`
        会把每个名字为什么用不了写成人话，面板直接显示。
        """
        usable: list[str] = []
        missing: list[str] = []
        names = self._local_capture_names()
        for selector in [str(s).strip() for s in self.config.channel_sources if str(s).strip()]:
            if self._is_system_sound_token(selector) or selector.lower() in names:
                usable.append(selector)
            else:
                missing.append(selector)
        return usable, missing

    def _phone_names(self) -> set[str]:
        """之前通过网络送过声音的手机名（小写）。用来区分"拔掉的设备"和"没在送的手机"。"""
        try:
            from .audio.backends import netmic as netmic_backend

            return {str(name).strip().lower() for name in list(netmic_backend.MICS.keys())
                    if str(name).strip()}
        except Exception:
            return set()

    def _peer_names(self) -> dict[str, str]:
        """{局域网设备名(小写): node_id} —— 现在能被发现的其它节点。"""
        out: dict[str, str] = {}
        try:
            for peer in self.registry.all(include_local=False):
                name = str(getattr(peer, "name", "") or "").strip()
                if name:
                    out.setdefault(name.lower(), str(peer.node_id))
        except Exception:
            pass
        return out

    def _classify_missing_source(self, name: str, peers: dict[str, str] | None = None,
                                 phones: set[str] | None = None) -> tuple[str, str]:
        """(类别, 人话原因) —— 这个名字为什么不是本机可用的音源。

        这是缺陷 1 的核心：用户很自然地把"要广播给谁"理解成了"音源是谁"，
        于是把手机的名字选了进来。程序必须说清楚这不是本机的音源，
        而不是收下、然后一个字节都不发。三类原因分开报，处置办法完全不同。
        """
        low = (name or "").strip().lower()
        peers = self._peer_names() if peers is None else peers
        phones = self._phone_names() if phones is None else phones
        if low in peers:
            return "remote_node", ("%s 是网络上的另一台设备，不是本机的音源 —— "
                                   "它必须自己打开「广播我的声音」或「送声音」。" % name)
        if low in phones:
            return "phone_offline", ("%s 这台手机之前送过声音，现在没有在送 —— "
                                     "要它自己打开「送声音」或「广播我的声音」。" % name)
        return "gone", ("%s 现在不是这台电脑上的采集设备：它可能已经被拔掉、断开或改了名；"
                        "如果它其实是另一台手机/电脑，那它必须自己打开「广播我的声音」或「送声音」。"
                        % name)

    def _explain_selectors(self, names: list[str]) -> str:
        """把一批"用不了"的音源名连原因一起写成人话（引擎日志和面板共用）。"""
        peers = self._peer_names()
        phones = self._phone_names()
        out = []
        for name in names:
            _kind, reason = self._classify_missing_source(name, peers, phones)
            out.append(reason)
        return "；".join(out)

    @staticmethod
    def _device_name_key(name: str) -> str:
        """设备名归一化：去掉采集端自己加的 [loopback]/[capture] 后缀，大小写无关。

        同一个端点在这两个地方写法不同：设备清单里是「扬声器 (Realtek(R) Audio)」，
        采集对象的名字会多一个「 [loopback]」。不归一化就会"面板说在采、实际采的是另一块"。
        """
        text = str(name or "").strip().lower()
        for suffix in ("[loopback]", "[capture]"):
            if text.endswith(suffix):
                text = text[: -len(suffix)].strip()
        return text

    def _dead_age_for(self, name: str) -> float | None:
        """这块设备"一直没数据"持续了多久（跨采集重建累计）。没记录就是 None。"""
        since = self._dead_since.get(self._device_name_key(name))
        if since is None:
            return None
        return max(0.0, time.monotonic() - since)

    def _track_dead_captures(self) -> None:
        """记录每块采集设备"从什么时候开始一直没有数据"。

        为什么必须跨采集重建来记：一块坏设备（网易 UU 的虚拟声卡就是这样）会被
        看门狗每 6 秒判一次"卡住"并重建，而重建会把 alive_for_s 清零 ——
        只看 alive_for_s 就永远等不到"连续 10 秒没有数据"，自动回退也就永远不会触发。
        这里只按"有没有产出音频"记，与设备类型无关；一旦某块设备真的出数据了就立刻清掉。
        """
        now = time.monotonic()
        try:
            stats = self.hub.stats()
        except Exception:
            stats = []
        for item in stats:
            key = self._device_name_key(item.get("name"))
            if not key:
                continue
            blocks = int(item.get("blocks_read") or 0)
            age = item.get("last_data_age_s")
            fresh = blocks > 0 and (age is None or float(age) <= NO_DATA_WARN_S)
            if fresh:
                self._dead_since.pop(key, None)
            else:
                self._dead_since.setdefault(key, now)

    def _capture_stat_for(self, name: str) -> dict[str, Any]:
        """这块音源在采集端的实时计数（现在没在采它就是空字典）。"""
        low = self._device_name_key(name)
        if not low:
            return {}
        try:
            items = self.hub.stats()
        except Exception:
            return {}
        for item in items:
            cap_name = self._device_name_key(item.get("name"))
            spec_device = self._device_name_key((item.get("spec") or {}).get("device"))
            if low == cap_name or (spec_device and low == spec_device):
                return item
        return {}

    def _capture_data_state(self, stat: dict[str, Any]) -> tuple[str, str, bool]:
        """(状态, 人话原因, 是否"确定采不到") —— 一块采集源现在出不出音频。

        "确定采不到"用来决定要不要对用户说"一个字节都不会发"、要不要自动换设备：
        设备打开后一直没数据、或者已经超过 NO_DATA_WARN_S 没有新音频，都是确定采不到；
        而"还没开始采"只是暂时的，不该吓人。
        """
        if not stat:
            return "not_running", "设备在，但现在没有在采集它", False
        blocks = int(stat.get("blocks_read") or 0)
        age = stat.get("last_data_age_s")
        alive = float(stat.get("alive_for_s") or 0.0)
        if blocks <= 0:
            # 跨重建累计的"一直没数据"时长优先：坏设备每 6 秒被重建一次，alive_for_s 永远很小。
            dead_for = self._dead_age_for(str(stat.get("name") or ""))
            if dead_for is None:
                dead_for = alive
            definite = dead_for > NO_DATA_WARN_S
            reason = ("设备存在但当前没有数据：已经 %.0f 秒没有新音频" % dead_for) if definite \
                else "设备存在但当前没有数据：打开到现在一块音频都没收到"
            return "no_data", reason, definite
        if age is not None and float(age) > NO_DATA_WARN_S:
            return "stalled", ("设备存在但当前没有数据：已经 %.0f 秒没有新音频" % float(age)), True
        # ★ 2026-11-06（第 3 条）：块在走、但一直是 0 —— 蓝牙端点"连上了但在送静音"
        #   就是这个样子：包数健康、面板显示正常，用户听到的却是没声。
        #   这不是"确定采不到"（用户可能只是暂停了播放），所以 definite=False，
        #   只把原因如实说出来，不触发自动换设备。
        silent_for = float(stat.get("silent_for_s") or 0.0)
        if stat.get("silent") and silent_for > SILENT_AFTER_S:
            return "silent", ("设备在出数据，但已经 %.0f 秒没有电平（这块设备当前没有声音在播，"
                              "或蓝牙链路没把音频送过来）" % silent_for), False
        return "ok", "", False

    def channel_sources_report(self) -> dict[str, Any]:
        """「广播我的声音」现在采的是什么、发不发得出去、每个名字为什么不能用。

        为什么要有这个：解析不出来的音源以前被静默丢掉，面板上只有一个 0 B。
        他的真实配置就是：音源清单里只写了【手机的名字】，而这台还被
        `broadcast_excluded` 排除了 —— 广播永远没有音源、一个字节都不发，
        而界面上没有任何地方告诉他这件事。这里把结论写成人话，让面板直接显示。
        """
        configured = [str(s).strip() for s in self.config.channel_sources if str(s).strip()]
        excluded = {str(s).strip() for s in getattr(self.config, "broadcast_excluded", [])}
        usable, _missing = self._live_channel_sources()
        usable_low = {s.lower() for s in usable}
        peers = self._peer_names()
        phones = self._phone_names()

        entries: list[dict[str, Any]] = []
        for name in configured:
            low = name.lower()
            entry: dict[str, Any] = {
                "name": name,
                "excluded": name in excluded,
                "is_local": low in usable_low,
                "state": "ok",
                "reason": "",
            }
            if entry["is_local"]:
                lookup = name
                if self._is_system_sound_token(name):
                    try:
                        lookup = (self._resolve_channel_selectors([name]) or [name])[0]
                    except Exception:
                        lookup = name
                stat = self._capture_stat_for(lookup)
                state, reason, _definite = self._capture_data_state(stat)
                entry.update({
                    "state": state,
                    "reason": reason,
                    "capturing": bool(stat),
                    "blocks_read": int(stat.get("blocks_read") or 0),
                    "last_data_age_s": stat.get("last_data_age_s"),
                    "peak": stat.get("peak"),
                    "silent_for_s": stat.get("silent_for_s"),
                })
                if name in excluded:
                    entry["state"] = "excluded"
                    entry["reason"] = "已被排除：这台设备自己把「广播」关掉了，广播时会跳过它"
            else:
                kind, reason = self._classify_missing_source(name, peers, phones)
                entry.update({"state": kind, "reason": reason})
                if name in excluded:
                    entry["reason"] += "（它同时还在「已排除」名单里。）"
            entries.append(entry)

        # 广播实际会去采哪几块设备：配置里有能用的就用它们，否则退回「跟随采集设备」
        # （default_source_spec）。面板必须能看到这个"实际"，否则用户以为在采 A、
        # 程序其实在采 B，永远对不上。
        effective: list[str] = []
        try:
            rule = {"kind": "broadcast", "id": CHANNEL_ROUTE_ID, "source_device": ""}
            effective = self._capture_names_for(self._source_spec_for(rule))
        except Exception:
            effective = []

        by_low = {e["name"].lower(): e for e in entries}
        live: list[str] = []
        blocked: list[str] = []
        stuck_ones: list[tuple[str, str, str]] = []   # (名字, 状态, 原因)
        definite = False
        for name in effective:
            entry = by_low.get(name.lower())
            stat = self._capture_stat_for(name)
            state, data_reason, is_definite = self._capture_data_state(stat)
            if state == "ok":
                # 真的在采、而且确实有数据。这里不看"排除了没有"：全部被排除时引擎会
                # 回落到「跟随采集设备」，此刻采的就是默认输出设备，排除名单不参与。
                live.append(name)
                continue
            # 原因里如果已经带了名字（"<名字> 是网络上的另一台设备…"），
            # 外面又写了「名字」，就不必再说两遍。
            reason = (entry or {}).get("reason") or data_reason or "现在不可用"
            if reason.startswith(name):
                reason = reason[len(name):].lstrip(" 　：:，,")
            if entry is not None and not entry["is_local"]:
                # 配置里那个名字根本不是本机设备：它一定开不起来，广播发不出去。
                blocked.append("「%s」%s" % (name, reason))
                definite = True
            else:
                blocked.append("「%s」%s" % (name, data_reason or reason))
                definite = definite or is_definite
            if state in ("stalled", "no_data", "silent"):
                stuck_ones.append((name, state, data_reason))
            elif entry is not None and entry["state"] in ("stalled", "no_data", "silent"):
                stuck_ones.append((name, entry["state"], entry["reason"]))
            elif entry is not None and entry["excluded"]:
                stuck_ones.append((name, "excluded", entry["reason"]))

        # 面板上的警告。scope=capture 的进「音源状态」区域，scope=channel 的进⑥频道卡片。
        warnings: list[dict[str, Any]] = []
        for name, state, reason in stuck_ones:
            if state == "silent":
                advice = ("这块设备有数据但一直是静音：先在那台设备上放一点声音，再看这里；"
                          "如果它是蓝牙（A2DP SNK），确认音频确实在往这台电脑送。")
            else:
                advice = ("这块设备当前没有声音在播（虚拟声卡空转时就是采不到，"
                          "比如网易 UU 远程的虚拟声卡）；换成你真正的输出设备试试 —— "
                          "「频道」的「音源」里改，或「设置」。")
            warnings.append({
                "scope": "capture",
                "level": "warn",
                "source": name,
                "text": "音源「%s」%s。" % (name, reason),
                "advice": advice,
            })

        receivers = 0
        try:
            receivers = len([p for p in self._matching_nodes(["*"])
                             if p.node_id != self.node_id and p.online and p.audio_port])
        except Exception:
            receivers = 0

        # 配置里"现在用不了"的那些条目：不管广播此刻有没有别的音源可用，都要说出来。
        # 缺陷 1 就是这样被藏起来的 —— 用户选了手机的名字，程序收下了，然后什么都不说。
        broken = [e for e in entries if not e["is_local"] or e["excluded"]]
        if self.config.broadcast and broken:
            parts = []
            for e in broken:
                reason = e["reason"] or "现在不可用"
                # 单条展示时原因是以名字开头的完整句子（"<手机名> 是网络上的另一台设备…"）；
                # 汇总成一条时名字已经在「」里了，就不必再说两遍。
                if reason.startswith(e["name"]):
                    reason = reason[len(e["name"]):].lstrip(" 　：:，,")
                parts.append("「%s」%s" % (e["name"], reason))
            warnings.append({
                "scope": "channel",
                "level": "warn" if live else "bad",
                "text": "广播的音源清单里有 %d 条现在用不了：%s" % (len(broken), "；".join(parts)),
                "advice": ("点下面的「移除用不了的音源」一键清掉，再选本机的采集设备 —— "
                           "一般是「扬声器 (...) [loopback]」，也就是这台电脑正在播放的声音。"
                           "网络上的另一台手机/电脑必须自己打开「广播我的声音」或「送声音」。"),
            })

        if self.config.broadcast and not configured:
            # ★ 2.42.2（第 1 条）：空音源必须说成"不广播"，而不是静默地回落到桌面声音。
            warnings.append({
                "scope": "channel",
                "level": "bad",
                "text": "还没选音源：广播不会建立任何流，发送 0 包。",
                "advice": ("请在下面的「音源」里选一块本机采集设备（一般是「扬声器 (...) [loopback]」，"
                           "也就是这台电脑正在播放的声音）。网络上的另一台手机/电脑不是本机的音源。"),
            })
        if self.config.broadcast and not live and definite:
            warnings.append({
                "scope": "channel",
                "level": "bad",
                "text": "广播没有音源，一个字节都不会发。" + "；".join(blocked),
                "advice": ("请在「频道」的「音源」里选一块本机设备 —— 一般是「扬声器 (...) [loopback]」，"
                           "也就是这台电脑正在播放的声音。网络上的另一台手机/电脑不是本机的音源："
                           "它必须自己打开「广播我的声音」或「送声音」。"),
            })
        if self.config.broadcast and receivers == 0:
            warnings.append({
                "scope": "channel",
                "level": "warn",
                "text": ("广播已打开，但局域网上现在没有任何其它设备在线 —— "
                         "就算有音源也没有可发的对象（0 台）。"),
                "advice": ("确认对端设备开着、连在同一个 Wi-Fi 下；手机端还要点「听广播」或「收听」，"
                           "只打开网页不点是不会收的。"),
            })

        return {
            "configured": configured,
            "sources": entries,
            "usable": [e["name"] for e in entries if e["is_local"]],
            "missing": [e["name"] for e in entries if not e["is_local"]],
            "excluded": [e["name"] for e in entries if e["excluded"]],
            "effective": effective,
            "live": live,
            # 广播开着、而且现在确实有一块采集源在出音频，才叫"发得出去"。
            "will_send": bool(self.config.broadcast) and bool(live),
            "receivers": receivers,
            "warnings": warnings,
        }

    def stalled_effective_sources(self) -> list[dict[str, Any]]:
        """现在"确定采不到声音"的那几块音源（广播真正在采的范围内）。"""
        out: list[dict[str, Any]] = []
        try:
            report = self.channel_sources_report()
        except Exception:
            return out
        for name in report.get("effective") or []:
            stat = self._capture_stat_for(name)
            state, reason, definite = self._capture_data_state(stat)
            if definite and state in ("stalled", "no_data"):
                out.append({"name": name, "state": state, "reason": reason,
                            "last_data_age_s": (stat or {}).get("last_data_age_s"),
                            "blocks_read": int((stat or {}).get("blocks_read") or 0)})
        return out

    def capture_candidates(self, exclude: Iterable[str] = ()) -> list[dict[str, Any]]:
        """能当"系统声音"音源的候选设备：本机输出设备的回环，真实声卡优先。

        为什么只列输出设备：用户要的是"把电脑正在放的声音送出去"。
        麦克风是另一个用途，不该在"这块设备没有声音"的修复清单里出现。
        """
        skip = {self._device_name_key(x) for x in exclude if str(x or "").strip()}
        default_name = self._default_render_name()
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for device in self.devices:
            if device.kind != audio_base.KIND_SINK or not device.name:
                continue
            if str(device.backend or "") in ("file", "null"):
                continue          # 测试音源/写文件的后端不是"能让手机听到声音的设备"
            key = self._device_name_key(device.name)
            if not key or key in skip or key in seen:
                continue
            seen.add(key)
            health = self._capture_health.get(key) or {}
            out.append({
                "device": device.name,
                "virtual": bool(self._looks_virtual(device.name)),
                "is_default": bool(self._same_endpoint(device.name, default_name))
                if default_name else bool(getattr(device, "is_default", False)),
                # alive=True 表示"最近真的试采过并且收到了音频"；None = 还没验过。
                "alive": health.get("alive"),
                "checked_s": health.get("checked_s"),
                "note": health.get("note") or "",
            })
        # 排序：验过有数据的 > 没验过的 > 验过没数据的；同档里默认设备优先、真实声卡优先。
        out.sort(key=lambda c: (
            0 if c["alive"] is True else (1 if c["alive"] is None else 2),
            0 if c["is_default"] else 1,
            1 if c["virtual"] else 0,
            c["device"].lower(),
        ))
        return out

    def probe_candidates_async(self, limit: int = 4) -> dict[str, Any]:
        """把还没验过的候选设备逐个试采一遍（面板上"先验一下候选设备"）。

        试采同一时间只允许一块（`probe_capture_async` 自己会拒绝重复），
        所以这里排队等前一块结束再开下一块；整个过程在后台线程里，
        请求立刻返回，面板过几秒刷新就能看到"有数据 ✓ / 没数据 ✗"。
        """
        pending = [c["device"] for c in self.capture_candidates() if c.get("alive") is None][:max(1, limit)]
        if not pending:
            return {"started": False, "devices": [], "note": "候选设备都已经验过了"}

        def run() -> None:
            for name in pending:
                deadline = time.time() + 8.0
                while self._probe_name and time.time() < deadline:
                    time.sleep(0.2)
                if self._probe_name or not self.probe_capture_async(name):
                    continue
                until = time.time() + CAPTURE_PROBE_S + 4.0
                while self._probe_name and time.time() < until:
                    time.sleep(0.2)

        threading.Thread(target=run, name="audiomixing-probe-all", daemon=True).start()
        return {"started": True, "devices": pending,
                "note": "正在试采 %d 块候选设备（每块最多 %.0f 秒），大约 %d 秒后点「重新检查」。"
                        % (len(pending), CAPTURE_PROBE_S, int((CAPTURE_PROBE_S + 2) * len(pending)))}

    def capture_health(self) -> dict[str, dict[str, Any]]:
        """最近一次试采的结论（面板据此写"有数据 ✓ / 没数据 ✗ / 未验证"）。"""
        return dict(self._capture_health)

    def probe_capture_async(self, name: str) -> bool:
        """在后台试采一块设备：真的收到音频才算"有数据"。已经在试就别重复开。"""
        name = str(name or "").strip()
        if not name or self._probe_name:
            return False
        self._probe_name = name
        self._probe_started = time.monotonic()
        self._probe_result = None

        def run() -> None:
            self._probe_result = (name, self._probe_capture(name))

        threading.Thread(target=run, name="audiomixing-probe", daemon=True).start()
        return True

    def _probe_capture(self, name: str, timeout: float = CAPTURE_PROBE_S) -> dict[str, Any]:
        """真开一次这块设备读几块音频。必须真开：

        设备清单里"存在"和"有数据"是两件事 —— 网易 UU 的虚拟声卡一直在列表里、
        也一直能被打开，但一块音频都收不到（用户机器的真实数据：blocks_read 停在 9512，
        145 秒没有新数据）。不试采就没法说"换上它就有声音"。
        """
        result: dict[str, Any] = {"alive": False, "blocks": 0, "frames": 0,
                                  "peak": 0.0, "error": "", "seconds": 0.0}
        started = time.monotonic()
        try:
            spec = self._single_source_spec(name)
            source = audio_base.open_source(spec)
        except Exception as exc:
            result["error"] = "%s: %s" % (type(exc).__name__, exc)
            return result
        try:
            source.start()
            deadline = started + timeout
            while time.monotonic() < deadline:
                block = source.read()
                if block:
                    result["blocks"] += 1
                    result["frames"] += len(block) // CHANNELS
                    result["peak"] = max(result["peak"], float(sample_peak(block)))
                    if result["blocks"] >= 3:
                        # 三块（约 30 毫秒）就足够证明"它在出数据"了，不必等满 2 秒。
                        break
            result["alive"] = result["blocks"] > 0
        except Exception as exc:
            result["error"] = "%s: %s" % (type(exc).__name__, exc)
        finally:
            try:
                source.stop()
            except Exception:
                pass
        result["seconds"] = round(time.monotonic() - started, 2)
        return result

    def _capture_probe_tick(self) -> None:
        """推进"试采 → 决定要不要换"这个状态机（在引擎自己的循环里跑）。"""
        # 1) 收结果
        if self._probe_result is not None:
            name, res = self._probe_result
            self._probe_result = None
            self._probe_name = None
            key = self._device_name_key(name)
            self._capture_health[key] = {
                "alive": bool(res.get("alive")),
                "blocks": int(res.get("blocks") or 0),
                "peak": round(float(res.get("peak") or 0.0), 4),
                "error": str(res.get("error") or ""),
                "checked_s": round(time.monotonic(), 1),
                "note": ("试采到 %d 块音频（电平 %.3f）" % (res.get("blocks") or 0, res.get("peak") or 0.0)
                         if res.get("alive") else
                         ("打不开：%s" % res.get("error")) if res.get("error") else
                         "试采 %.1f 秒，一块音频都没收到" % float(res.get("seconds") or 0)),
            }
        # 2) 试采超时（read() 可能永远不返回）：当作"这块也没数据"，换下一块
        if self._probe_name and (time.monotonic() - self._probe_started) > (CAPTURE_PROBE_S + 3.0):
            key = self._device_name_key(self._probe_name)
            self._capture_health[key] = {"alive": False, "blocks": 0, "peak": 0.0,
                                         "error": "读取一直没有返回",
                                         "checked_s": round(time.monotonic(), 1),
                                         "note": "试采超时：打开后读不到任何数据"}
            self._note_once("试采「%s」超时，当作它也没有数据" % self._probe_name)
            self._probe_name = None

    def _recover_stalled_capture(self) -> None:
        """采集源空转 → 自动换到一块**真的收到过音频**的设备；没有就只告警。

        为什么要有：用户的电脑一直在采「扬声器 (UU远程虚拟音频设备)」——
        一块空转的虚拟声卡。v1.8 只把这件事报出来，用户还是得自己找到该换成哪一块。
        这里只做一件事：**确凿地**换到一块试采成功的设备；否则什么都不动。
        """
        self._capture_probe_tick()
        if self._probe_name:
            return                                   # 正在试采，等结果
        if time.monotonic() - self._last_fallback_at < CAPTURE_FALLBACK_COOLDOWN_S:
            return
        # 便宜的预检：先看采集端自己报的计数里有没有"确定采不到"的。
        # 没有就直接返回 —— 下面那步要重新枚举设备，不能每个循环都做。
        try:
            stats = self.hub.stats()
        except Exception:
            stats = []
        if not any(self._capture_data_state(item)[2] for item in stats):
            return
        stalled = self.stalled_effective_sources()
        if not stalled:
            return
        worst = max(stalled, key=lambda s: float(s.get("last_data_age_s") or 999.0))
        candidates = self.capture_candidates(exclude=[s["name"] for s in stalled])
        if not candidates:
            self._note_once("采集源「%s」一直没有数据，但这台电脑上没有别的输出设备可以换"
                            % worst["name"])
            return
        # 先在已经验过的里面找"有数据"的；没有就挑一块最像真的声卡的试采。
        proven = [c for c in candidates if c.get("alive") is True]
        if proven:
            self._apply_capture_switch(proven[0]["device"], worst, auto=True)
            return
        fresh = [c for c in candidates if c.get("alive") is None and not c.get("virtual")]
        if not fresh:
            fresh = [c for c in candidates if c.get("alive") is None]
        if not fresh:
            self._note_once("采集源「%s」一直没有数据，试过的其它输出设备也都没有数据 —— "
                            "没有自动切换（换过去也一样是静音）。" % worst["name"])
            self._last_fallback_at = time.monotonic()
            return
        self.probe_capture_async(fresh[0]["device"])

    def _apply_capture_switch(self, device: str, stalled: dict[str, Any], auto: bool,
                              note: str = "") -> dict[str, Any]:
        """把频道音源换成 device，并把这次切换明确记下来（日志 + 面板 + 配置）。"""
        stalled_name = str(stalled.get("name") or "")
        age = stalled.get("last_data_age_s")
        why = note or ("「%s」%s" % (stalled_name, stalled.get("reason") or "现在采不到声音") +
                       ("（%.0f 秒没有音频）" % float(age) if age is not None else ""))
        before = [str(s).strip() for s in self.config.channel_sources if str(s).strip()]
        bad = {self._device_name_key(s["name"]) for s in self.stalled_effective_sources()}
        bad |= {self._device_name_key(e["name"]) for e in self.channel_sources_report()["sources"]
                if not e["is_local"] or e["excluded"]}
        kept: list[str] = []
        for name in before:
            if self._device_name_key(name) in bad:
                continue
            kept.append(name)
        if not any(self._device_name_key(name) == self._device_name_key(device) for name in kept):
            kept.append(device)
        changed: list[str] = []
        if kept != before:
            self.config.channel_sources = kept
            changed.append("channel_sources")
        old_device = str(self.config.source_device or "")
        if not self._same_endpoint(old_device, device):
            # 也把"默认采集设备"指过去：否则广播一旦回落到「跟随采集设备」，
            # 又会回到那块坏设备上。
            self.config.source_device = device
            changed.append("source_device")
        if changed:
            try:
                self.config.save()
            except Exception as exc:
                self.note("切换后保存配置失败：%s" % exc)
        self._last_capture_switch = {
            "from": stalled_name or (before[0] if before else ""),
            "to": device,
            "why": why,
            "auto": bool(auto),
            "at": time.time(),
            "changed": changed,
        }
        self._last_fallback_at = time.monotonic()
        self.note("已自动从「%s」切到「%s」—— %s" % (stalled_name or "?", device, why)
                  if auto else "已把音源换成「%s」—— %s" % (device, why))
        # 注意：这里【不】调用 apply_routes()。自动回退是在 apply_routes 内部被调用的，
        # 再进去一次就会重入；下一个循环（约 2 秒后）自然会把新的采集源用上。
        # 面板点的"换成这块设备"走 switch_capture()，那里会立刻生效。
        return self._last_capture_switch

    def switch_capture(self, device: str, why: str = "", auto: bool = False) -> dict[str, Any]:
        """公开入口：把频道音源换成 device（面板的"换成有数据的设备"和自动回退共用）。"""
        device = str(device or "").strip()
        if not device:
            return {"ok": False, "error": "没有指定设备"}
        stalled = self.stalled_effective_sources()
        target = stalled[0] if stalled else {"name": "", "reason": why or "手动换设备"}
        result = self._apply_capture_switch(device, target, auto=auto, note=why)
        self.apply_routes()          # 面板点的：立刻生效，不等下一个循环
        return {"ok": True, "switch": result, "sources": list(self.config.channel_sources),
                "source_device": self.config.source_device}

    def auto_fix_channel(self) -> dict[str, Any]:
        """一键修广播：清掉用不了的音源，选一块真的有数据的设备，勾上广播。

        对应向导第 2 步的【一键修】。判定全部复用 channel_sources_report()，
        不另写一套口径；修完把"改了什么"原样回报给面板写文案。
        """
        before_sources = [str(s).strip() for s in self.config.channel_sources if str(s).strip()]
        report = self.channel_sources_report()
        dropped = [e["name"] for e in report["sources"]
                   if not e["is_local"] or e["excluded"] or e["state"] in ("stalled", "no_data")]
        usable = [e["name"] for e in report["sources"]
                  if e["is_local"] and not e["excluded"] and e["state"] == "ok"]
        picked = ""
        if not usable:
            # 没有一块能用的：从"真的收到过音频"的候选里挑（试采过的优先）。
            candidates = self.capture_candidates(exclude=dropped)
            proven = [c for c in candidates if c.get("alive") is True]
            if proven:
                picked = proven[0]["device"]
            else:
                live = [s.get("name") for s in (self.hub.stats() or []) if self._capture_is_fresh(s)]
                picked = (live[0] if live else "")
                if not picked:
                    # 最后才用"Windows 当前的默认输出"，它是这台电脑正在出声的地方。
                    picked = self._default_render_name() or self._default_loopback_name()
        changed: list[str] = []
        if picked:
            kept = [n for n in before_sources if n not in dropped
                    and self._device_name_key(n) != self._device_name_key(picked)]
            kept.append(picked)
            if kept != before_sources:
                self.config.channel_sources = kept
                changed.append("channel_sources")
            if not self._same_endpoint(str(self.config.source_device or ""), picked):
                self.config.source_device = picked
                changed.append("source_device")
        elif dropped:
            kept = [n for n in before_sources if n not in dropped]
            if kept != before_sources:
                self.config.channel_sources = kept
                changed.append("channel_sources")
        if not self.config.broadcast:
            self.config.broadcast = True
            changed.append("broadcast")
        # ★ 2.46.25：广播与收听互斥（用户 图3）。一键修打开广播时，把收听关掉，
        #   否则两个状态又同时为真，面板上的三段控件会指回「广播」但引擎还在收。
        if self.config.broadcast and self.config.listen:
            self.config.listen = False
            changed.append("listen")
        if not self.config.local:
            self.config.local = True
            changed.append("local")
        if changed:
            try:
                self.config.save()
            except Exception as exc:
                self.note("一键修广播后保存配置失败：%s" % exc)
        note = "已清掉用不了的音源" if dropped else ""
        if picked:
            note = (note + "；" if note else "") + "音源改成「%s」" % picked
        if "broadcast" in changed:
            note = (note + "；" if note else "") + "打开了广播"
        if not note:
            note = "已经是好的，没有改动"
        self.note("一键修广播：" + note)
        if changed:
            self.apply_routes()
        return {"ok": True, "changed": changed, "dropped": dropped, "picked": picked,
                "note": note, "sources": list(self.config.channel_sources)}

    def _capture_is_fresh(self, stat: dict[str, Any]) -> bool:
        """这块采集源现在是不是真的在出数据（面板/向导共用的唯一判据）。"""
        state, _reason, _definite = self._capture_data_state(stat)
        return state == "ok"

    def capture_state(self) -> dict[str, Any]:
        """向导第 1 步要的东西：现在在采什么、有没有数据、能换成什么。"""
        sources = []
        try:
            stats = self.hub.stats()
        except Exception:
            stats = []
        for item in stats:
            state, reason, _definite = self._capture_data_state(item)
            sources.append({
                "name": item.get("name") or "",
                "state": state,
                "reason": reason,
                "blocks_read": int(item.get("blocks_read") or 0),
                "last_data_age_s": item.get("last_data_age_s"),
                "consumers": int(item.get("consumers") or 0),
            })
        effective = []
        try:
            effective = self.channel_sources_report()["effective"]
        except Exception:
            pass
        stalled = self.stalled_effective_sources()
        # 采集对象可能正好卡在"重建的空档"里（坏设备每 6 秒被判一次卡住并重建，
        # 那一瞬间 hub.stats() 里什么都没有）—— 用跨重建的"一直没数据"记录补上，
        # 否则用户点「重新检查」正好赶上空档，看到的会是"采集设备还没起来"。
        if not stalled:
            for name in effective:
                age = self._dead_age_for(name)
                if age is not None and age > NO_DATA_WARN_S:
                    stalled.append({"name": name, "state": "no_data",
                                    "reason": "设备存在但当前没有数据：已经 %.0f 秒没有新音频" % age,
                                    "last_data_age_s": round(age, 1), "blocks_read": 0})
        last = self._last_capture_switch
        return {
            "sources": sources,
            "effective": effective,
            "stalled": stalled,
            "healthy": [s["name"] for s in sources if s["state"] == "ok"],
            "candidates": self.capture_candidates(exclude=[s["name"] for s in stalled]),
            "switch": (dict(last, age_s=round(time.time() - float(last.get("at") or 0), 1))
                       if last else None),
        }

    def _tap_wanted(self) -> bool:
        """现在有没有人需要这份音频：广播开着，或者有听众连着网页。"""
        try:
            if self.config.broadcast:
                return True
        except Exception:
            pass
        try:
            stats = self.tap.stats() or {}
            if int(stats.get("listeners") or 0) > 0:
                return True
        except Exception:
            pass
        return False

    # ★ 2.76：「声音总控」里的域虚拟节点（@zone 输出 / zone 音源行）。
    def _multi_zone_output_entry(self) -> dict[str, Any] | None:
        for item in list(getattr(self.config, "multi_out_devices", None) or []):
            if str(item.get("device") or "").strip() == "@zone":
                return item
        return None

    def _multi_zone_source_configured(self) -> bool:
        for item in list(getattr(self.config, "multi_out_devices", None) or []):
            # ★ 2.59.21：@zone 是「把本机声音送入域」的虚拟输出，不是本地播放端；
            #   域接收不能经 @zone 再送回域（回环），它也不该让默认域播放端静音。
            if str(item.get("device") or "").strip() == "@zone":
                continue
            for src in (item.get("sources") or []):
                if isinstance(src, dict) and str(src.get("kind") or "").strip().lower() == "zone":
                    return True
        return False

    def set_multi_out(self, devices: list[dict[str, Any]], *,
                      gain_only: bool = False) -> None:
        """设置"本机多设备输出"的设备清单，并立刻生效。

        ★ Q2 改（2026-11-16 用户）：默认设备永远按「直出」算，不存进复制清单，
          避免它同时出现在清单里、又被系统直接播放 —— 那就是双声。
        ★ 2026-12-19：锁默认播放 / 还原默认播放整套已按用户要求删除，
          本方法不再改 Windows 默认设备；「全部停止」= 只保留默认设备直出。

        ★ 2.46.9：`gain_only=True` 是面板拖动音量滑杆的快速路径。它只把音量合并进
          现有配置并让运行中的输出就地改增益，**不写配置文件**
          —— 否则每 180ms 一次会反复枚举播放端点并写盘（正是蓝牙卡顿的老坑）。
        """
        try:
            default_name = self._default_render_name() or ""
        except Exception:
            default_name = ""
        clean, _passthrough = split_multi_devices(devices, default_name)
        if gain_only:
            self._apply_multi_gains(clean)
            return
        self.config.multi_out_devices = clean
        self._apply_multi_out()
        try:
            self.save_config()
        except Exception:
            pass
        # ★ 2.76：域虚拟节点/域音源行变化后，立刻对齐域发送源与域播放静音（不等下一拍）。
        try:
            if self._zone_active():
                self.apply_routes()
        except Exception:
            pass

    def _apply_multi_gains(self, devices: list[dict[str, Any]]) -> None:
        """只合并音量：不动音源 / 延迟 / 设备清单，不锁默认设备，不写盘。"""
        wanted: dict[str, float] = {}
        for item in devices or []:
            name = str(item.get("device") or "").strip()
            if not name:
                continue
            try:
                wanted[name] = max(0.0, min(4.0, float(item.get("gain", 1.0))))
            except (TypeError, ValueError):
                continue
        if not wanted:
            return
        for item in list(getattr(self.config, "multi_out_devices", None) or []):
            name = str(item.get("device") or "").strip()
            if name in wanted:
                item["gain"] = wanted[name]
        self._apply_multi_out()

    def _apply_multi_out(self) -> None:
        """按配置起停"多设备输出"。配置没变时 MultiOut 内部直接返回，不会反复开关设备。

        ★ Q2 改（2026-11-16 用户）：系统默认播放设备永远算在「在听」里，但它是
          **直出**（系统自己放），我们不为它开一路、不做回环复制；其余设备才走
          回环采集 + 单独渲染。这样默认设备永远不会出现"播两遍"的金属音。
        """
        try:
            configured = list(getattr(self.config, "multi_out_devices", None) or [])
            if not configured:
                self.multi_passthrough = None
                if self.multi_out.running():
                    self.multi_out.stop()
                return
            spec = self._desktop_source_spec()
            try:
                default_name = self._default_render_name() or ""
            except Exception:
                default_name = ""
            wanted, passthrough = split_multi_devices(configured, default_name)
            # ★ Q2 边界：系统默认设备被用户从 A 换成 B。
            #   A 不能继续挂着"直出"标记（它已经不直出了），自动转成普通复制设备，
            #   页面上就变成一行可勾选的普通设备；用户不想要再取消。清单里不会重复。
            prev = self.multi_passthrough
            old = str((prev or {}).get("name") or "")
            # 只有"明确读到了新的默认设备、且和上次不同"才算切换。
            # 读不到默认设备（枚举失败返回空）时保持原状，否则会误判成 A 换走、
            # 把 A 加进复制清单 —— 那正好又变成双声。
            if old and passthrough and passthrough.get("name") != old:
                still_there = False
                try:
                    still_there = old in self.multi_out.available_devices()
                except Exception:
                    still_there = False
                if still_there and all(str(d.get("device") or "") != old for d in wanted):
                    wanted.append({"device": old, "gain": 1.0, "delay_ms": 0.0})
                    self.config.multi_out_devices = [dict(d) for d in wanted]
                    try:
                        self.save_config()
                    except Exception:
                        pass
                    self.note("系统默认播放已从「%s」换走，「%s」自动转为普通输出"
                              "（声音总控页可取消勾选）" % (old, old))
            if passthrough:
                self.multi_passthrough = passthrough
            if passthrough and not self._multi_passthrough_noted:
                self._multi_passthrough_noted = True
                self.note("「%s」是系统默认输出，按直出算（系统自己放，不再复制一路）"
                          % passthrough["name"])
            if not wanted:
                if self.multi_out.running():
                    self.multi_out.stop()
                return
            # ★ 2.76：给麦克风音源补上真实采集 spec（采集方向/后端由引擎解析）。
            runtime_wanted: list[dict[str, Any]] = []
            for item in wanted:
                it = dict(item)
                srcs: list[dict[str, Any]] = []
                for src in (it.get("sources") or []):
                    s = dict(src)
                    kind = str(s.get("kind") or "").strip().lower()
                    # ★ 2.59.21：域接收不能接回 @zone 输出（会形成域内数字回环并把本地播放抢掉）。
                    if kind == "zone" and str(it.get("device") or "").strip() == "@zone":
                        continue
                    if kind == "mic":
                        dev = str(s.get("device") or s.get("name") or "").strip()
                        if dev:
                            try:
                                s["_spec"] = dict(self._single_source_spec(dev))
                            except Exception:
                                pass
                    srcs.append(s)
                it["sources"] = srcs
                runtime_wanted.append(it)
            self.multi_out.configure(spec, runtime_wanted)
        except Exception as exc:
            self.note("多设备输出出错: %s" % exc)

    def _a2dp_capture_name(self) -> str:
        """蓝牙 A2DP SNK 采集端点名（手机把声音送进来的那一块）。

        只按**设备类别/协议标签**认（名字含 A2DP + SNK），不写任何型号。
        """
        for item in self.devices:
            if item.kind != audio_base.KIND_SOURCE:
                continue
            if str(item.kind_detail or "").lower() != "capture":
                continue
            low = str(item.name or "").lower()
            if "a2dp" in low and "snk" in low:
                return str(item.name or "")
        return ""

    def _ensure_a2dp_meter(self, name: str):
        """给 A2DP 采集端点起一个峰值表（只读，不占用音频流）。"""
        with self._a2dp_meter_lock:
            if self._a2dp_meter is not None and self._a2dp_meter_name == name:
                return self._a2dp_meter
            old = self._a2dp_meter
            self._a2dp_meter = None
            self._a2dp_meter_name = ""
            if old is not None:
                try:
                    old.stop()
                except Exception:
                    pass
            try:
                meter = _OutputLevelMeter({"backend": "wasapi", "device": name, "kind": "capture"})
                meter.start()
            except Exception:
                return None
            self._a2dp_meter = meter
            self._a2dp_meter_name = name
            return meter

    def _stop_a2dp_meter(self) -> None:
        with self._a2dp_meter_lock:
            meter = self._a2dp_meter
            self._a2dp_meter = None
            self._a2dp_meter_name = ""
        if meter is not None:
            try:
                meter.stop()
            except Exception:
                pass

    def _touch_bt_audio_beat(self) -> None:
        """有音频在走时刷新蓝牙「常开」助手的心跳。

        ★ 2.47.3 真机（观察器 22:29:04 / 22:49:05 各一次）：常开助手原来
          「Opened 满 20 分钟就断开重连」，正在听的蓝牙音频会被打断成一声
          “磁~”爆鸣。助手现在只在心跳过期（10 分钟没有音频）时才回收连接。

        ★ 2.47.4：心跳必须代表**手机那条 A2DP 链路**，不能用电脑输出电平代替。
          否则电脑本地在放歌时心跳一直是新的，手机链路即使已经假死也不会被回收，
          用户看到的就是“手机长时间不播、再播电脑没声”。
          这里优先读 `麦克风 (<手机> A2DP SNK)` 采集端点自己的峰值表（实测可用，
          只读 IAudioMeterInformation，不占用音频流）；只有找不到这块端点时，
          才退回输出电平表 / 播放端 / 本机直通 / 采集块增长。
        """
        if not (getattr(self.config, "bt_always", None) or []):
            self._stop_a2dp_meter()
            return
        now = time.monotonic()
        if now - self._bt_beat_at < 2.0:
            return
        active = False
        a2dp_name = self._a2dp_capture_name()
        if a2dp_name:
            meter = self._ensure_a2dp_meter(a2dp_name)
            if meter is not None:
                active = float(getattr(meter, "peak", 0.0) or 0.0) > 0.005
            else:
                a2dp_name = ""  # 打不开就退回旧信号，别让心跳永远不刷新
        if not a2dp_name:
            meter = self._out_meter
            if meter is not None and float(getattr(meter, "peak", 0.0) or 0.0) > 0.005:
                active = True
            if not active:
                for engine in self.sinks.values():
                    if float(getattr(engine, "peak", 0.0) or 0.0) > 0.005:
                        active = True
                        break
            if not active and self._loop is not None:
                active = float(getattr(self._loop, "peak", 0.0) or 0.0) > 0.005
            if not active:
                try:
                    for item in self.hub.stats():
                        key = str(item.get("name") or "")
                        blocks = int(item.get("blocks_read") or 0)
                        if blocks > int(self._bt_capture_seen.get(key, 0)):
                            active = True
                        self._bt_capture_seen[key] = blocks
                except Exception:
                    pass
        if not active:
            return
        try:
            from . import bluetooth as _bt
            _bt.touch_audio_beat()
            self._bt_beat_at = now
        except Exception:
            pass

    def _local_loop_spec(self) -> tuple[Any, dict[str, Any], tuple]:
        """(source, sink spec, change key) for the local capture->render path."""
        channels, missing = self._live_channel_sources()
        if missing:
            # 不再只说"打不开"：说清是网络上的另一台设备、是没在送的手机，还是真被拔了。
            # 用户看到的就是这句话，含糊等于没说。
            self._note_once("音源里这些现在用不了，已跳过：%s" % self._explain_selectors(missing))
        # ★ 2.76：广播页只剩一张「系统声音」卡（@system），这里要解析成当前默认输出回环。
        channels = self._resolve_channel_selectors(channels)
        channel_spec: dict[str, Any] = dict(self.default_source_spec())
        if len(channels) > 1:
            channel_spec["sources"] = channels
            channel_spec["device"] = channels[0]
        elif len(channels) == 1:
            channel_spec = self._single_source_spec(channels[0])
        else:
            # ★ 2.42.2（第 1 条）：一个可用音源都没有 → 本机监听也不许回落桌面混音。
            #   用静音采集源，让"没选音源/选了但用不了"和"真的在采一块设备"区分开。
            channel_spec = {"backend": "null", "device": "silence", "loopback": False}
        sink_spec = self.default_sink_spec()
        key = (tuple(channels), str(sink_spec.get("device")), str(sink_spec.get("backend")))
        return channel_spec, sink_spec, key

    @staticmethod
    def _looks_like_same_device(a: str, b: str) -> bool:
        """Loose device-name comparison, for the local pass-through feedback guard.

        Deliberately loose: a false positive only costs a refused pass-through with an
        explanation, while a false negative costs a howl in someone's ears.
        """
        strip = " \t()（）[]【】{}<>"
        na = "".join(c for c in str(a or "").lower() if c not in strip)
        nb = "".join(c for c in str(b or "").lower() if c not in strip)
        if not na or not nb:
            return False
        return na == nb or na in nb or nb in na

    def _note_once(self, message: str) -> None:
        """Report a standing condition only when it changes.

        `apply_routes` runs every couple of seconds, so a guard that logs each time it
        refuses buried the log in duplicate lines within a minute.
        """
        if message != self._local_logged:
            self._local_logged = message
            self.note(message)

    def _loop_needs_restart(self) -> bool:
        """Should the local pass-through be rebuilt?

        Not merely because it is not ready yet: `apply_routes` runs every couple of
        seconds, and treating "not ready" as "start again" rebuilt the loop forever -
        which kept re-opening the capture and resetting its cursor, so audio could never
        settle. A device that has just started gets ten seconds; after that its error is
        reported once and it is retried on a slow timer instead.
        """
        loop = self._loop
        if loop is None:
            return False
        # Generous enough not to thrash a device that is still opening, short enough that
        # a transient failure is not heard as ten seconds of silence.
        if loop.error:
            return (time.time() - loop.started_at) > 3.0
        if not loop.ready:
            return (time.time() - loop.started_at) > 2.0
        return False

    def _record_input_history(self, inputs: list[dict[str, Any]]) -> None:
        """One history point per input, so every row can draw its own curve.

        The metric has to fit the path: an arrival interval means nothing for Bluetooth,
        where Windows exposes no timing at all - there the honest curve is the link state
        itself, which at least shows when it drops.
        """
        if not hasattr(self, "_input_hist"):
            self._input_hist = {}
        seen = set()
        for item in inputs:
            key = (item.get("path"), item.get("name"))
            seen.add(key)
            value = 0.0
            if item.get("path") == "wifi":
                value = float(item.get("median_ms") or 0.0)
            elif item.get("path") == "bluetooth":
                value = 100.0 if str(item.get("state") or "").startswith("正在接收") else 40.0
            elif item.get("path") == "p2p":
                value = float(item.get("depth_ms") or 0.0)
            history = self._input_hist.setdefault(key, [])
            history.append(round(value, 1))
            if len(history) > 60:
                del history[:-60]
            item["history"] = list(history)
        for key in list(self._input_hist):
            if key not in seen:
                del self._input_hist[key]

    def _inputs_with_history(self) -> list[dict[str, Any]]:
        inputs = self.inputs_state()
        try:
            self._record_input_history(inputs)
        except Exception as exc:
            self._note_once("输入历史记录失败：%s: %s" % (type(exc).__name__, exc))
        return inputs

    def inputs_state(self) -> list[dict[str, Any]]:
        """Every sound arriving at this machine, with the path it came in on.

        The panel used to show only the Wi-Fi phones, so a phone feeding audio over
        Bluetooth was invisible there even while the Bluetooth card showed it playing -
        and the Wi-Fi phone never said how it got here. One list answers both.
        """
        out: list[dict[str, Any]] = []
        # Wi-Fi phones
        try:
            from .audio.backends import netmic as netmic_backend
            for mic in netmic_backend.active():
                info = mic.describe()
                penalty = min(100.0, (info.get("gaps_over_100ms") or 0) * 8.0
                              + (info.get("underruns") or 0) * 1.0)
                out.append({
                    "path": "wifi",
                    "path_label": "Wi-Fi",
                    "name": info.get("name") or "",
                    "state": "正在传入" if info.get("live") else "已停止",
                    "score": int(max(0.0, 100.0 - penalty)),
                    "detail": "间隔中位 %.1fms · 最大 %.0fms · 断档 %d 次"
                              % (info.get("median_gap_ms") or 0.0, info.get("max_gap_ms") or 0.0,
                                 info.get("gaps_over_100ms") or 0),
                    "muted": bool(info.get("muted")),
                    "gain": info.get("gain") or 1.0,
                    "metric": "到达间隔 (ms)",
                    "ideal": 20.0,
                    "median_ms": float(info.get("median_gap_ms") or 0.0),
                })
        except Exception:
            pass
        # Phones arriving over Bluetooth (Windows renders those straight to a device)
        try:
            from . import bluetooth as _bt

            for dev in _bt.cached_devices():
                link = str(dev.get("link") or "off")
                if link not in ("connected", "hfp"):
                    continue
                out.append({
                    "path": "bluetooth",
                    "path_label": "蓝牙" + ("（通话通路）" if link == "hfp" else ""),
                    "name": str(dev.get("name") or ""),
                    "state": "正在接收手机声音" if link == "connected" else "通话通路（音质低）",
                    "score": None,
                    "detail": "蓝牙链路的丢包/重传 Windows 不提供计数，只能听感判断",
                    "muted": False,
                    "gain": 1.0,
                    "metric": "链路状态 (满格=正在接收)",
                    "ideal": 100.0,
                })
        except Exception as exc:
            self._note_once("读取蓝牙设备失败：%s: %s" % (type(exc).__name__, exc))
        # Streams from other computers
        try:
            recv = self.receiver.stats() or {}
            for stream in (recv.get("streams") or []):
                lost = int(stream.get("lost") or 0)
                late = int(stream.get("late") or 0)
                out.append({
                    "path": "p2p",
                    # ★ 2026-10-20：按真实归属标（具名路由=点对点，落在频道那条=广播），
                    #   不要再写"点对点/广播"这种让人以为混淆了两种路的东西。
                    "path_label": ("点对点" if [x for x in str(stream.get("route_id") or "").split(",")
                                                if x and not x.startswith("channel")] else "广播"),
                    "name": str(stream.get("node_name") or stream.get("source") or ""),
                    "state": "正在接收",
                    "score": int(max(0.0, 100.0 - min(100.0, lost * 5.0 + late * 2.0))),
                    "detail": "丢包 %d · 迟到 %d · 缓冲 %.0fms"
                              % (lost, late, float(stream.get("depth_ms") or 0.0)),
                    "muted": False,
                    "gain": 1.0,
                    "metric": "缓冲深度 (ms)",
                    "ideal": 60.0,
                    "depth_ms": float(stream.get("depth_ms") or 0.0),
                })
        except Exception:
            pass
        return out

    def quality_state(self) -> dict[str, Any]:
        """Per-path history for the panel's curves.

        A volume meter only says "something is playing". These say *which link* is
        misbehaving and by how much, which is the question that actually comes up.
        """
        if not hasattr(self, "quality_history"):
            self.quality_history = {}
        # Sample on demand as well as on the maintenance tick: the panel asks for status
        # every couple of seconds, so the curves fill from ordinary use even if the
        # periodic sampler is idle or its caller has stopped.
        last = getattr(self, "_quality_at", 0.0)
        if time.time() - last > 1.5:
            self._quality_at = time.time()
            try:
                self._sample_quality()
            except Exception as exc:
                self.note("质量采样出错：%s: %s" % (type(exc).__name__, exc))
        out: dict[str, Any] = {}
        for key in ("wifi", "bt", "p2p"):
            history = self.quality_history.get(key) or []
            out[key] = {
                "latest": (history[-1][1] if history else None),
                "history": [entry for _at, entry in history],
            }
        return out

    def _sample_quality(self) -> None:
        """One point per path, per maintenance tick (about every two seconds)."""
        try:
            from .audio.backends import netmic as netmic_backend
            mics = [m.describe() for m in netmic_backend.active()]
        except Exception:
            mics = []
        point: dict[str, Any] = {"wifi": None, "bt": None, "p2p": None}
        if mics:
            # Downstream rate and the full list of senders, so the panel can show what is
            # actually arriving instead of naming one phone and calling it the source.
            total_bytes = sum(int(d.get("bytes_in") or 0) for d in mics)
            now_mono = time.monotonic()
            prev = getattr(self, "_wifi_bytes", None)
            prev_at = getattr(self, "_wifi_at", 0.0)
            kbps = 0.0
            if prev is not None and now_mono - prev_at > 0.3:
                kbps = (total_bytes - prev) * 8 / 1000.0 / (now_mono - prev_at)
            self._wifi_bytes = total_bytes
            self._wifi_at = now_mono
            worst = max(mics, key=lambda d: d.get("median_gap_ms") or 0.0)
            penalty = min(100.0, (worst.get("gaps_over_100ms") or 0) * 8.0
                          + (worst.get("underruns") or 0) * 1.0)
            point["wifi"] = {
                "v": round(worst.get("median_gap_ms") or 0.0, 1),
                "score": int(max(0.0, 100.0 - penalty)),
                "label": " + ".join(d.get("name") or "" for d in mics),
                "count": len(mics),
                "kbps": round(max(0.0, kbps), 1),
                "unit": "ms",
                "ideal": 20.0,
                "detail": "块间隔 %.1fms · 最大 %.0fms · 断档 %d 次"
                          % (worst.get("median_gap_ms") or 0.0, worst.get("max_gap_ms") or 0.0,
                             worst.get("gaps_over_100ms") or 0),
            }
        try:
            local = self.local_state() or {}
        except Exception:
            local = {}
        # Named for what it measures: how the audio is fed to whatever the output
        # device happens to be. Calling it "Bluetooth" made the card look alive with
        # no headset connected - as misleading as a silent meter, and it also depended
        # on a name match against the paired-phone list, which never contained the
        # headset at all.
        if local.get("ready"):
            penalty = min(100.0, float(local.get("short_writes") or 0) * 5.0
                          + float(local.get("gaps") or 0) * 1.0)
            point["bt"] = {
                "v": round(float(local.get("max_gap_ms") or 0.0), 1),
                "score": int(max(0.0, 100.0 - penalty)),
                "label": "输出：" + str(local.get("sink") or ""),
                "unit": "ms",
                "ideal": 11.0,
                "detail": "喂声卡间隔最大 %.1fms · 短写 %d · 写入最大 %.1fms"
                          % (float(local.get("max_gap_ms") or 0.0),
                             int(local.get("short_writes") or 0),
                             float(local.get("slow_write_ms") or 0.0)),
            }
        try:
            recv = self.receiver.stats() or {}
            streams = recv.get("streams") or []
        except Exception:
            streams = []
        if streams:
            lost = sum(int(s.get("lost") or 0) for s in streams)
            late = sum(int(s.get("late") or 0) for s in streams)
            depth = max([float(s.get("depth_ms") or 0.0) for s in streams] or [0.0])
            penalty = min(100.0, lost * 5.0 + late * 2.0)
            point["p2p"] = {
                "v": round(depth, 1),
                "score": int(max(0.0, 100.0 - penalty)),
                "label": ", ".join(sorted({str(s.get("node_name") or "") for s in streams}))[:40],
                "unit": "ms",
                "ideal": 60.0,
                "detail": "丢包 %d · 迟到 %d · 缓冲 %.0fms" % (lost, late, depth),
            }
        if not hasattr(self, "quality_history"):
            self.quality_history = {}
        now = time.time()
        for key, entry in point.items():
            history = self.quality_history.setdefault(key, [])
            history.append((now, entry))
            if len(history) > 60:
                del history[:-60]

    def _system_sound_specs(self) -> list[dict[str, Any]]:
        """One loopback spec per real playback endpoint.

        "系统声音" is documented as everything this machine plays, so it has to be every
        output device, not just the endpoint Windows calls the default. Capturing only
        the default made audio sent to a second headset invisible - and turned a general
        option into one that had to be hand-tuned per machine.
        """
        # One device: whatever Windows is actually playing to, virtual or not. Summing
        # every render endpoint looked thorough and was wrong - idle virtual devices
        # (Steam's speakers, remote-desktop shims) hand back DC and sub-audio rumble, and a
        # stream that is 95% energy below 200 Hz is heard as a buzzing rattle on a phone
        # speaker. A virtual device is still correct to capture when it *is* the default:
        # that is where the sound genuinely goes.
        return [{"backend": "wasapi", "device": self._pick_live_capture(),
                 "loopback": True}]

    def _capture_names_for(self, spec: dict[str, Any]) -> list[str]:
        """The real device names a spec would capture (resolving @default as needed)."""
        names = [str(s).strip() for s in (spec.get("sources") or []) if str(s).strip()]
        if not names:
            names = [str(spec.get("device") or "@default")]
        out: list[str] = []
        # ★ 2.52.17：解析设备名也走共享的短缓存清单，不再每个选择器重新枚举一次。
        try:
            devices = list(self.devices or []) + self._fresh_device_list()
        except Exception:
            devices = None
        for selector in names:
            if self._is_system_sound_token(selector):
                out.append(self._default_loopback_name() or self._default_render_name()
                           or self._pick_live_capture() or "")
                continue
            if selector.strip().lower() in ("", "@default", "default"):
                out.append(self._default_loopback_name() or "")
                continue
            device = audio_base.find_device(selector, devices=devices)
            out.append(device.name if device is not None else selector)
        return [n for n in out if n]

    def _apply_local_loop(self) -> None:
        """Keep the local pass-through in step with the channel settings.

        Restarting on every change would click, so the loop is only rebuilt when the
        inputs or the output actually differ - and it is stopped outright when it is
        switched off, rather than left holding two devices open.
        """
        self._local_note = ""
        self._local_debug = {}
        if not self.config.local:
            if self._loop is not None:
                self._loop.stop()
                self._loop = None
                self._loop_key = None
            return
        # ★ 2.42.2（第 1 条）：没选音源就不建本机监听，更不许回落桌面混音。
        try:
            channels_now, _missing_now = self._live_channel_sources()
        except Exception:
            channels_now = []
        if not channels_now:
            self._local_note = "未选音源：不建本机监听（不回落桌面混音）"
            self._note_once(self._local_note)
            if self._loop is not None:
                self._loop.stop()
                self._loop = None
                self._loop_key = None
            return
        spec, sink_spec, key = self._local_loop_spec()
        self._local_debug = {"spec": dict(spec), "sink": dict(sink_spec),
                             "captures": self._capture_names_for(spec)}
        # Refuse to build a feedback loop. Capturing the very endpoint we are playing to
        # is a howl within a second, and the channel's source list can easily still name
        # the output device - which is exactly what happened to a user, who heard "a lot
        # of noise" the moment the local pass-through was switched on.
        sink_name = str(sink_spec.get("device") or "")
        # Drop only the offending input. Refusing the whole mix meant that one stale
        # source pointed at the output device silenced every other source with it - and
        # clicking anything that rebuilt the routes was needed to get sound back.
        keep = [name for name in self._capture_names_for(spec)
                if not self._looks_like_same_device(name, sink_name)]
        dropped = [name for name in self._capture_names_for(spec)
                   if self._looks_like_same_device(name, sink_name)]
        if dropped and keep:
            self._note_once("音源 %s 就是输出设备本身，已从混音里去掉（避免啸叫）" % "、".join(dropped))
            spec = dict(spec)
            spec.pop("sources", None)
            dropped_keys = {self._device_name_key(name) for name in dropped}
            kept = []
            for raw in self.config.channel_sources:
                name = str(raw).strip()
                if not name:
                    continue
                try:
                    resolved = (self._resolve_channel_selectors([name]) or [name])[0]
                except Exception:
                    resolved = name
                if (self._device_name_key(name) in dropped_keys
                        or self._device_name_key(resolved) in dropped_keys):
                    continue
                kept.append(name)
            if len(kept) > 1:
                spec["sources"] = kept
                spec["device"] = kept[0]
            elif kept:
                spec = self._single_source_spec(kept[0])
        if not keep:
            # Capturing the very device we are playing to would howl - but that input is
            # usually the machine's own sound, which is exactly what "broadcast my sound"
            # means. So the playback is what gets dropped, not the capture: read it into a
            # silent sink and keep publishing, and the phones still hear the PC while the
            # speakers do not howl.
            # 音源就是正在放的这块设备本身（例如直接选耳机回环）时，声音本来就在响。
            # 这种情况不该再开一路采集去空转：
            # 我们再开一路回环采集并静音播放，只会多占一份设备和 CPU，
            # 听感就是开始还行、越听越卡。
            if self._tap_wanted():
                # 有人在听：按原设计保留采集，但输出指向 null。
                # 手机/网页听众听得到，本机不会重复播放，所以既不啸叫也不叠音。
                sink_spec = {"backend": "null", "device": "null"}
                key = key + ("tap-only",)
                self._local_note = ("音源 %s 就是输出设备本身：本机不再重复播放，"
                                    "正在采集一份送给广播听众" % "、".join(dropped))
                self._note_once("广播开着（或有人在听），开始把本机声音送给听众")
            else:
                # 没人听：真的停掉，省一份设备和 CPU，也不打扰蓝牙那条路
                self._local_note = ("音源 %s 就是输出设备本身，声音由系统直接播放，"
                                    "这里不再重复处理。" % "、".join(dropped))
                if self._loop is not None:
                    self._loop.stop()
                    self._loop = None
                    self._loop_key = None
                return
        if self._loop is not None and self._loop_key == key and not self._loop_needs_restart():
            self._loop.gain = float(self.config.channel_gain)
            # The pass-through is the one thing that is always running when audio should
            # reach anyone - locally or over the LAN - so it always publishes. Making this
            # conditional produced a state where nobody published at all: the phones got
            # silence while the panel showed everything as healthy.
            self._loop.tap = self.tap
            return
        if self._loop is not None:
            self._loop.stop()
            self._loop = None
        source = None
        sink = None
        try:
            source = self._open_source(spec)
            sink = audio_base.open_sink(sink_spec)
            loop = LocalLoop(source, sink, gain=float(self.config.channel_gain), tap=self.tap)
            loop.start()
        except Exception as exc:
            # ★ 2.54.27：open_sink / LocalLoop 启动失败时，已经打开的采集读取器原来
            #   留在 hub 里（consumers>0，reap 也清不掉）；失败路径必须回收 source/sink。
            for item in (source, sink):
                if item is not None:
                    try:
                        item.stop()
                    except Exception:
                        pass
            self._local_note = "打不开设备: %s" % exc
            self._note_once("本机广播监听打不开设备: %s" % exc)
            return
        self._loop = loop
        self._loop_key = key
        self.note("本机广播监听: %s -> %s" % (loop.describe()["source"], sink_spec.get("device")))

    def local_state(self) -> dict[str, Any]:
        state = self._loop.describe() if self._loop is not None else {}
        state["enabled"] = bool(self.config.local)
        if self._local_note:
            state["note"] = self._local_note
        return state

    def _follow_output_meter_default(self) -> None:
        """系统默认输出端点变了，就把电平表切到新的默认端点。

        电平表只在 enable_output_meter() 时打开一次，绑定的是**端点**而不是名字。
        用户把 Windows 默认输出从一块设备换到另一块后，旧表还读旧端点，界面就会
        一直显示 0。这里只处理“播放设备跟随默认”的情况；用户明确指定了某块设备
        时尊重用户选择，不自动切。
        """
        meter = self._out_meter
        if meter is None:
            return
        configured = str(getattr(self.config, "sink_device", "") or "").strip().lower()
        if configured not in ("", "default", "@default"):
            return
        try:
            current = self._default_render_name() or ""
        except Exception:
            return
        if not current or current == str(getattr(meter, "device", "") or ""):
            return
        with self._out_meter_lock:
            meter = self._out_meter
            if meter is None or current == str(getattr(meter, "device", "") or ""):
                return
            try:
                meter.stop()
            except Exception:
                pass
            replacement = _OutputLevelMeter({"backend": "wasapi", "device": current})
            try:
                replacement.start()
            except Exception as exc:
                self._out_meter = None
                self._note_once("输出电平表跟随默认设备失败：%s" % exc)
                return
            self._out_meter = replacement

    def enable_output_meter(self) -> bool:
        """打开「当前输出设备电平直读」。返回是否真的开起来了。

        为什么做成显式开关、而不是 start() 里自动开：这是给**桌面应用**看的显示功能。
        单元测试（不少用例是 ``simulate=False``）不该因为跑一次测试就去碰真实声卡；
        真正的服务进程（audiomixing_launcher / ``python -m audiomixing serve``）各调一次。
        """
        if self._out_meter is not None:
            return True
        if self.simulate or "wasapi" not in audio_base.available_backends():
            return False
        meter = _OutputLevelMeter(self._output_meter_spec())
        meter.start()
        self._out_meter = meter
        return True

    def _output_meter_spec(self) -> dict[str, Any]:
        """要直读哪块输出设备的峰值表：优先按配置的播放设备，否则系统默认。"""
        sink = self.default_sink_spec()
        device = str(sink.get("device") or "")
        if str(sink.get("backend")) != "wasapi" or device.lower() in ("", "null", "default", "@default"):
            device = "@default"
        return {"backend": "wasapi", "device": device}

    def output_level(self) -> dict[str, Any]:
        """本机当前"在出声多大声"，0..1 —— 面板上「声音大小」的唯一口径。

        三个来源取最大，因为它们各自只看得到声音的一部分：
          * ``meter`` —— 当前输出设备的峰值表：**Windows 直接播放**的那种声音（手机走蓝牙
            进来就是这一类）只有这里看得到，本工具那条路根本没有数据；
          * ``local`` —— 本机广播监听那一路实际写进设备的数据；
          * ``sink``  —— 我们自己开的播放端实际渲染的数据。
        三者都沉默时才是真的 0（本机确实没在出声），不会再像以前那样"明明在响却恒为 0"。
        """
        self._follow_output_meter_default()
        candidates: list[tuple[str, float]] = []
        meter = self._out_meter
        if meter is not None:
            candidates.append(("meter", float(meter.peak or 0.0)))
        if self._loop is not None:
            candidates.append(("local", float(getattr(self._loop, "peak", 0.0) or 0.0)))
        for engine in self.sinks.values():
            candidates.append(("sink", float(getattr(engine, "peak", 0.0) or 0.0)))
        source, peak = ("none", 0.0)
        for name, value in candidates:
            if value > peak:
                source, peak = name, value
        out: dict[str, Any] = {
            "peak": round(min(1.0, max(0.0, peak)), 4),
            "source": source,
            "measured": bool(candidates),
            "meter_on": meter is not None,
        }
        if meter is not None:
            out["device"] = meter.device
            if meter.error:
                out["error"] = meter.error
            # 测不到的时候必须说清是"真的没在出声"还是"这台机器根本没有可直读的设备"，
            # 面板据此写"测不到"而不是拿一个 0 糊弄用户。
            out["meter_ok"] = not meter.error
        return out

    def signals_state(self) -> dict[str, dict[str, Any]]:
        """每台设备的链路信号。**和有没有在传声音没关系**。

        用户原话（2026-10-16）：「虽然二者没有收发声音，但是设备间信号应当存在」——
        原来这一格只在"正在收它的音频流"时才有分数，两台设备明明互相看得见，
        卡片上却写着"还没有可测的链路"。那不是一个显示 bug，是这一格的**判据选错了**。

        现在按三种真实证据取值，从最贴近"声音那条路"到最粗糙，取**最差**的那一个
        （哪条路有毛病都要看得见）：
          1) ``stream``  —— 正在收它的声音：用那一路的丢包/缓冲算；
          2) ``rtt``     —— 有 PING/PONG 样本（电脑对电脑）：用往返时延折算；
          3) ``heartbeat`` —— 只有信标心跳（**手机不回 PING/PONG**，只能走这条）：
                            用心跳新鲜度 + 间隔抖动折算。
        三种证据都没有（例如手动填了个 IP、对方从没回过话）才写"没有依据" ——
        那种情况下界面写"不可测"，绝不拿一个 0 冒充"链路很差"。
        """
        signals: dict[str, dict[str, Any]] = {}
        # 1) 正在收的声音
        try:
            for st in (self.receiver.stats().get("streams") or []):
                node = str(st.get("node_id") or "")
                if not node:
                    continue
                score = _loss_score(st)
                if score is None:
                    continue
                entry = signals.setdefault(node, {})
                entry["stream_score"] = score
                entry["packets"] = int(st.get("packets") or 0)
                entry["lost"] = int(st.get("lost") or 0)
        except Exception:
            pass
        # 2) PING/PONG 往返时延（每秒一轮，和有没有传声音无关）
        try:
            for clock in self.receiver.clock_stats():
                node = str(clock.get("peer") or "")
                if not node or int(clock.get("samples") or 0) <= 0:
                    continue
                rtt = float(clock.get("rtt_ms") or 0.0)
                entry = signals.setdefault(node, {})
                entry["rtt_ms"] = round(rtt, 3)
                entry["rtt_score"] = _rtt_score(rtt)
        except Exception:
            pass
        # 3) 信标心跳（手机也走这一条）
        try:
            for peer in self.registry.all():
                if peer.node_id == self.node_id:
                    continue
                jitter = peer.beat_jitter_ms
                entry = signals.setdefault(peer.node_id, {})
                entry["age_s"] = round(peer.age_s, 1)
                entry["online"] = bool(peer.online)
                if peer.beat_ms is not None:
                    entry["beat_ms"] = round(peer.beat_ms, 1)
                if jitter is not None:
                    entry["beat_jitter_ms"] = jitter
                if peer.online:
                    entry["heartbeat_score"] = _heartbeat_score(peer.age_s, jitter)
        except Exception:
            pass
        for entry in signals.values():
            picked = [(name, entry[key]) for name, key in
                      (("stream", "stream_score"), ("rtt", "rtt_score"),
                       ("heartbeat", "heartbeat_score")) if key in entry]
            if not picked:
                entry["known"] = False
                continue
            source, score = min(picked, key=lambda kv: kv[1])
            entry["known"] = True
            entry["source"] = source
            entry["score"] = int(score)
        return signals

    def overlay_items(self) -> list[dict[str, Any]]:
        """★ 2.56：PC 迷你悬浮窗用的链路快照（每项一个小球）。

        颜色：0 空心灰（未测到/无反馈）；1 绿；2 黄；3 红。
        与 Android 2.103 同一口径：点对点只显示当前活动设备；域按成员逐个显示
        （各设备链路不同）；只听显示广播源（无源灰“听”）；广播发送无逐听众反馈，
        只给空心灰“播”，不编造红绿黄。信号分复用 engine.signals_state() 的实测证据
        （正在收流 → RTT → 心跳，取最差）。
        """
        def color_of(score: Any) -> int:
            try:
                q = int(score)
            except (TypeError, ValueError):
                return 0
            if q < 0:
                return 0
            if q >= 75:
                return 1
            if q >= 40:
                return 2
            return 3

        try:
            signals = self.signals_state() or {}
        except Exception:
            signals = {}
        try:
            rows = list(self.registry.snapshot() or [])
        except Exception:
            rows = []
        by_id = {str(r.get("node_id") or ""): r for r in rows if r.get("node_id")}

        def item_for(nid: str, name: str, prefix: str) -> dict[str, Any]:
            row = by_id.get(nid) or {}
            peer = None
            try:
                peer = self.registry.get(nid)
            except Exception:
                peer = None
            label = str(row.get("name") or getattr(peer, "name", "") or name or nid)
            if row:
                online = bool(row.get("online", False))
            elif peer is not None:
                online = bool(getattr(peer, "online", False))
            else:
                online = False
            color = 0
            if not online:
                color = 3
            else:
                entry = signals.get(nid) or {}
                if entry.get("known"):
                    color = color_of(entry.get("score"))
                else:
                    color = 0
            return {"key": prefix + ":" + nid, "label": label, "color": color}

        out: list[dict[str, Any]] = []
        if self._zone_in_domain():
            mode = self._zone_mode()
            server = self._zone_is_server()
            master = str(getattr(self.config, "zone_master", "") or "")
            try:
                zrows = self._zone_peer_rows()
            except Exception:
                zrows = []
            for r in zrows:
                if not r.get("zone_on") or self._zone_row_mode(r) == "":
                    continue
                rm = self._zone_row_mode(r)
                if mode == "public":
                    ok = (rm == "public")
                elif server:
                    ok = (rm == "private"
                          and str(r.get("zone_master") or "") == self.node_id
                          and int(r.get("zone_state") or 0) > 0)
                else:
                    ok = (rm == "private"
                          and (str(r.get("node_id") or "") == master
                               or (str(r.get("zone_master") or "") == master
                                   and int(r.get("zone_state") or 0) > 0)))
                if not ok:
                    continue
                nid = str(r.get("node_id") or "")
                if nid:
                    out.append(item_for(nid, str(r.get("name") or ""), "z"))
            return out

        if bool(getattr(self.config, "listen", False)):
            added = False
            try:
                bcs = self.channel_broadcaster_state()
            except Exception:
                bcs = []
            for b in bcs:
                if not b.get("enabled", True):
                    continue
                if not (b.get("online") or b.get("listening")):
                    continue
                nid = str(b.get("node_id") or "")
                if not nid:
                    continue
                out.append(item_for(nid, str(b.get("name") or ""), "l"))
                added = True
            if not added:
                out.append({"key": "l:wait", "label": "听", "color": 0})
        if bool(getattr(self.config, "broadcast", False)):
            out.append({"key": "b:tx", "label": "播", "color": 0})

        active: dict[str, str] = {}
        try:
            for _rid, peer, rule in self.desired_senders():
                kind = str((rule or {}).get("kind") or "")
                if kind in ("broadcast", "zone_broadcast", "zone_listen"):
                    continue
                nid = str(getattr(peer, "node_id", "") or "")
                if nid:
                    active[nid] = str(getattr(peer, "name", "") or "")
        except Exception:
            pass
        try:
            for nid in self._listening_peer_targets().keys():
                active.setdefault(str(nid), "")
        except Exception:
            pass
        for nid, name in active.items():
            out.append(item_for(nid, name, "p"))
        return out

    def _source_spec_for(self, rule: dict[str, Any]) -> dict[str, Any]:
        if rule.get("kind") == "zone_broadcast":
            return self._zone_source_spec()
        if rule.get("kind") == "broadcast":
            # ★ 2.42.2（第 1 条）：广播只允许用「频道音源」。
            #   空清单 = 用户没选音源，返回静音源；**绝不**回落到
            #   `default_source_spec()`（那就是本机桌面混音，正是本 bug）。
            sources = self._broadcast_sources()
            if not sources:
                return {"backend": "null", "device": "silence", "loopback": False}
            resolved = self._resolve_channel_selectors(sources) or sources
            spec = dict(self.default_source_spec())
            spec["sources"] = resolved
            spec["device"] = resolved[0]
            return spec
        spec = dict(self.default_source_spec())
        selector = (rule.get("source_device") or "").strip()
        if selector:
            # ★ 2.46.22：路由上选的音源也可能被驱动改名，和默认音源走同一套归一。
            selector = self._resolve_device_name(
                selector, "loopback" if self._selector_is_loopback(selector) else "capture")
            spec = audio_base.spec_for_selector(spec, selector)
            # A route may name any input: a loopback of a playback device, a
            # microphone, or a phone that arrived over Bluetooth A2DP.
            spec["loopback"] = self._selector_is_loopback(selector)
        return spec

    def _open_source(self, spec: dict[str, Any]):
        """Get a fan-out reader for a capture device.

        Two routes that target two different sinks must send *identical* samples,
        so the hub opens the device once and every session reads its own cursor.
        A spec carrying several `sources` (the LAN channel) is mixed here, on the
        sending side, so the wire format and the receiver stay unchanged.
        """
        if str(spec.get("backend")) == "zone_bus":
            return self.zone_tx_bus.subscribe(name=str(spec.get("name") or "域发声"))

        # "System sound" resolves to every playback endpoint here, so it really is
        # everything this machine plays.
        if (str(spec.get("backend")) == "wasapi" and spec.get("loopback")
                and str(spec.get("device") or "").lower() in ("", "@default", "default")):
            specs = self._system_sound_specs()
            if len(specs) > 1:
                self._note_once("系统声音：正在采集 %d 块输出设备" % len(specs))
                return self.hub.mixer(specs, name="系统声音")
        sources = [str(s).strip() for s in (spec.get("sources") or []) if str(s).strip()]
        if len(sources) > 1:
            specs = [self._single_source_spec(s) for s in sources]
            if all(str(sp.get("backend")) == "netmic" for sp in specs):
                # ★ 2.54.27：手机音源也走 CaptureHub 扇出，不能绕开它直读共享单例。
                #   同一台手机常被多个模块同时使用（频道发送 / 本机监听 / 路由 /
                #   声音总控）；直读同一个 NetMic 会把队列里的块分给不同消费者
                #   （双方都隔块丢音），任意一方 stop() 还会把共享 NetMic 停掉，
                #   其余正在播的消费者从此永久无声。hub 的每消费者独立游标正好解决。
                usable = []
                for sp in specs:
                    try:
                        audio_base.open_source(sp)
                        usable.append(sp)
                    except Exception as exc:
                        self._note_once("混音里这台打不开，已跳过：%s（%s）" % (sp.get("device"), exc))
                if not usable:
                    raise RuntimeError("没有可用的手机音源")
                if len(usable) == 1:
                    return self.hub.reader(usable[0], name=str(usable[0].get("device") or ""))
                self._note_once("多台手机混音：%s" % "、".join(str(sp.get("device") or "") for sp in usable))
                return self.hub.mixer(usable, name="频道混音")
            return self.hub.mixer(specs, name="频道混音")
        if len(sources) == 1:
            spec = self._single_source_spec(sources[0])
        key = (str(spec.get("backend")), str(spec.get("device")), int(spec.get("pid") or 0))
        return self.hub.reader(spec, name=str(spec.get("device") or key[1]))

    def _single_source_spec(self, selector: str) -> dict[str, Any]:
        """A full spec for one selector, with the right capture direction."""
        selector = str(selector or "").strip()
        # ★ 2.76：广播页/声音总控里的「系统声音」标记（@system）统一解析成当前默认输出回环。
        if self._is_system_sound_token(selector):
            selector = (self._default_loopback_name() or self._default_render_name()
                        or self._pick_live_capture() or "@default")
        if selector == ZONE_EXCLUDE_SELECTOR:
            spec = self._zone_process_loopback_spec()
            if spec is not None:
                return spec
            selector = self._zone_loopback_selector() or "@default"
        selector = self._resolve_device_name(
            selector, "loopback" if self._selector_is_loopback(selector) else "capture")
        spec = audio_base.spec_for_selector(dict(self.default_source_spec()), selector)
        spec["loopback"] = self._selector_is_loopback(selector)
        return spec

    def _sink_spec_for(self, rule: dict[str, Any]) -> dict[str, Any]:
        spec = dict(self.default_sink_spec())
        if rule.get("sink_device"):
            spec["device"] = self._resolve_device_name(rule["sink_device"], "render")
        return spec

    def _start_sink(self, route_id: str, rule: dict[str, Any]) -> SinkEngine | None:
        spec = self._sink_spec_for(rule)
        try:
            sink = audio_base.open_sink(spec)
            sink.start()
        except Exception as exc:
            self.last_error = "cannot open sink %s: %s" % (spec, exc)
            self.note(self.last_error)
            return None
        engine = SinkEngine(
            route_id=route_id,
            device_selector=str(spec.get("device")),
            gain=float(rule.get("gain", 1.0)),
            mute=bool(rule.get("mute", False)),
            frames_per_block=self.render_frames,
            sink=sink,
        )
        engine.started_ns = time.monotonic()
        engine.last_progress_ns = engine.started_ns
        engine.thread = threading.Thread(target=self._render_loop, args=(engine,), name="audiomixing-sink-%s" % route_id, daemon=True)
        self.sinks[route_id] = engine
        engine.thread.start()
        # ★ 2.52.9：把端点格式写进日志。市面上常见设备差别很大：
        #   2 声道普通耳机、8 声道（7.1/空间音频/LE Audio）、单声道（蓝牙免提）、
        #   44.1k/96k 端点 —— 出问题时一眼能看出走的是哪条适配路径。
        extra = ""
        try:
            fmt = (engine.sink.describe() or {}).get("endpoint_format") or {}
            ch = int(fmt.get("channels") or 0)
            rate = int(fmt.get("sample_rate") or 0)
            if ch > 2:
                extra += "，%d 声道端点（空间音频/多声道）：只输出前左/前右，其余静音" % ch
            elif ch == 1:
                extra += "，单声道端点：左右已合并"
            if rate and rate != SAMPLE_RATE:
                extra += "，%dHz 已由内部重采样" % rate
        except Exception:
            pass
        self.note("opened sink %s on %s%s" % (route_id, engine.device_selector, extra))
        return engine

    def _stop_sink(self, route_id: str) -> None:
        engine = self.sinks.pop(route_id, None)
        if engine is None:
            return
        engine.stop_event.set()
        if getattr(engine, "thread", None) is not None:
            getattr(engine, "thread", None).join(timeout=2.0)
        if engine.sink is not None:
            try:
                engine.sink.stop()
            except Exception:
                pass

    def _render_loop(self, engine: SinkEngine) -> None:
        _boost_current_thread()
        frames = engine.frames_per_block
        chunk = frames * CHANNELS
        # A render endpoint accepts only as much as fits in its buffer, so a block
        # often has to be handed over in pieces. Anything the device did not take
        # is *kept* for the next pass: dropping it (what this loop used to do) eats
        # a slice out of the audio several times a second, which is heard as a
        # click or a rapid ticking on a Bluetooth headset.
        backlog_cap = chunk * MAX_BACKLOG_BLOCKS
        prefill_target = None
        try:
            prefill_target = engine.sink.target_frames()
        except Exception:
            prefill_target = 0
        # Prime the device buffer so playback starts without an initial underrun.
        if prefill_target:
            try:
                silence = as_float_array([0.0] * chunk)
                filled = 0
                while filled < prefill_target and not engine.stop_event.is_set():
                    got = engine.sink.write(silence)
                    if got == 0:
                        break
                    filled += got
            except Exception as exc:
                engine.error = str(exc)
        next_deadline = time.monotonic()
        pending = as_float_array([])
        offset = 0  # frames of `pending` already handed to the device
        # ★ 2026-10-26：这块声卡真正的缓冲时长（共享模式由音频引擎决定，不一定是
        #   我们请求的 20ms）。两次喂块之间的间隔一旦超过它，声卡中间就会断音；
        #   以前报告里没有任何字段能看出这件事，只能靠猜"是网络还是声卡"。
        try:
            desc = engine.sink.describe() or {}
            capacity = desc.get("capacity_ms")
            if capacity is None:
                buf_frames = int(desc.get("buffer_frames") or 0)
                capacity = (buf_frames * 1000.0 / SAMPLE_RATE) if buf_frames else desc.get("buffer_ms")
            engine.device_buffer_ms = float(capacity or 0.0)
        except Exception:
            engine.device_buffer_ms = 0.0
        last_tick = time.monotonic()
        engine.last_progress_ns = last_tick
        next_health_check = last_tick + 1.0
        while not engine.stop_event.is_set():
            tick = time.monotonic()
            if engine.blocks:
                gap_ms = (tick - last_tick) * 1000.0
                engine.max_block_gap_ms = max(engine.max_block_gap_ms, gap_ms)
                if engine.device_buffer_ms > 0 and gap_ms > engine.device_buffer_ms:
                    engine.late_blocks += 1
            last_tick = tick
            engine.blocks += 1
            # ★ 2026-10-26 老问题看门狗：端点打开着、写也不报错，但设备从某一刻起
            #   再也不把缓冲里的音频放出去（padding 恒满，write 一直收 0 帧）。
            #   Windows 里手动切换输出就是在重建这个 audio client —— 我们照做。
            #   判据只认"设备真的收下过音频"的时刻，不看路由有没有声音：
            #   空闲时渲染线程也在写静音，帧数本来就应该一直涨。
            if tick >= next_health_check:
                next_health_check = tick + 1.0
                # ★ 不能看 engine.frames_written：WasapiSink.write() 返回的是“输入帧已
                #   接受”，设备一帧没放时它也会把这些帧存进 _out 并返回满值。真正证明
                #   设备还在消费的是它自己的 frames_submitted（实际写进缓冲的帧数）。
                #   非 WASAPI 后端没有这个字段，才退回 frames_written。
                submitted = None
                try:
                    desc = engine.sink.describe() or {}
                    if "frames_submitted" in desc:
                        submitted = int(desc.get("frames_submitted") or 0)
                except Exception:
                    submitted = None
                progress = submitted if submitted is not None else engine.frames_written
                if progress != engine.progress_frames:
                    engine.progress_frames = progress
                    engine.last_progress_ns = tick
                stalled_s = tick - (engine.last_progress_ns or engine.started_ns)
                if engine.blocks > 25 and stalled_s > 3.0:
                    engine.reopen_requested = True
                    engine.last_reopen_reason = "设备 %.1f 秒没有收下任何音频" % stalled_s
                    break
            try:
                if offset >= len(pending) // CHANNELS:
                    # 一块声卡只能有一条写入路径。广播通道和点对点如果各开一个
                    # 播放端、各写各的混音，就会互相踩：广播那头没人发时写的是静音，
                    # 会把点对点整个淹没（听起来"完全没声音"），两边都有内容时
                    # 混叠失真（听起来"音质极差"）。所以这里把同一块设备上的
                    # 多条路由的混音相加，只写这一次。
                    routes = [engine.route_id] + list(getattr(engine, "extra_routes", ()) or ())
                    blocks = self.receiver.mix_by_route(frames, routes=routes)
                    parts = [blocks.get(r) for r in routes if blocks.get(r) is not None]
                    if not parts:
                        block = [0.0] * chunk
                    elif len(parts) == 1:
                        block = parts[0]
                    else:
                        block = sum(parts[1:], parts[0])
                    pending = as_float_array(block)
                    offset = 0
                    # ★ 2.76：域内接收混音发布到接收总线（即使本机静音/未出声也发布），
                    #   供「声音总控」的「域（收域内声音）」音源行读取、送到任一本地输出。
                    if (CHANNEL_ROUTE_ID in routes and self._zone_active()
                            and getattr(self, "zone_rx_bus", None) is not None):
                        zblock = blocks.get(CHANNEL_ROUTE_ID)
                        if zblock is not None:
                            try:
                                self.zone_rx_bus.publish(as_float_array(zblock))
                            except Exception:
                                pass
                    if engine.mute:
                        pending = apply_gain(pending, 0.0)
                    elif engine.gain != 1.0:
                        pending = apply_gain(pending, float(engine.gain))
                    engine.peak = max(sample_peak(pending), engine.peak * 0.85)
                    # Deliberately NOT published here. The pass-through already publishes
                    # this same mix, and two copies arriving a few milliseconds apart sum
                    # into comb filtering - which is heard as a metallic, robotic edge on
                    # every phone that joined as a speaker.
                    if len(pending) > backlog_cap:
                        # The device has stopped draining (unplugged endpoint, stalled
                        # link). Holding all of it would add unbounded latency, so
                        # skip to the newest audio instead.
                        drop = len(pending) - backlog_cap
                        drop -= drop % CHANNELS
                        pending = pending[drop:]
                        engine.dropped_frames += drop // CHANNELS
                total = len(pending) // CHANNELS
                first_pass = offset == 0
                while offset < total:
                    got = engine.sink.write(pending[offset * CHANNELS :])
                    if got <= 0:
                        break
                    offset += got
                    engine.frames_written += got
                if first_pass and offset == 0:
                    engine.underruns += 1  # the device had no room at all
            except Exception as exc:
                engine.error = "%s: %s" % (type(exc).__name__, exc)
                pending = as_float_array([])
                offset = 0
                time.sleep(0.05)
            next_deadline += frames / float(SAMPLE_RATE)
            sleep_for = next_deadline - time.monotonic()
            if offset < len(pending) // CHANNELS:
                # Still holding audio back: catch up rather than sleep the full block.
                if sleep_for > 0:
                    time.sleep(min(sleep_for, 0.002))
            elif sleep_for > 0:
                time.sleep(sleep_for)
            elif sleep_for < -0.05:
                next_deadline = time.monotonic()

    def routes_for_sender(self, node_id: str, channel: bool = False) -> set[str]:
        '''The local route ids that want audio from `node_id`.

        This is the only correct answer to "which of my sinks does this incoming
        stream belong to"; the receiver cannot know it on its own, because the
        audio packet carries no route id.

        ★ 2.42.2（第 2 条）：`channel=True` 表示这条流来自广播端口，只允许挂
        `CHANNEL_ROUTE_ID`（且必须开着「听广播」）；点对点口不再落通配频道。
        '''

        if not channel:
            # ★ 2.75（用户第 2 条）：本机在域中（公域/私域）不支持点对点；
            #   对端是已开启域的设备时，点对点入口也不可用（加入域的设备在点对点不可见）。
            if self._zone_active():
                return set()
            if node_id:
                try:
                    peer = self.registry.get(node_id) or self.registry.resolve(node_id)
                except Exception:
                    peer = None
                if self._zone_peer_declares_zone(peer):
                    return set()
        if channel:
            if not (self.config.listen or self._zone_active()):
                return set()
            for route_id, entry in self.desired_sinks().items():
                if route_id == CHANNEL_ROUTE_ID and '*' in (entry['rule'].get('from') or []):
                    return {CHANNEL_ROUTE_ID}
            return set()
        if not node_id:
            node_id = ''
        specific = set()
        wildcard = set()
        for route_id, entry in self.desired_sinks().items():
            if '*' in (entry['rule'].get('from') or []):
                wildcard.add(route_id)
            elif any((peer.node_id == node_id for peer in entry['peers'])):
                specific.add(route_id)
        # ★ v2.27（Bug-3.2）：对端明确声明"我在广播"时，只走频道「只听」这一条。
        #   以前具名路由优先：手机切到广播后，之前智能收听留下的具名路由仍然命中，
        #   于是电脑没开「只听」也能听到；再打开「只听」就变成两条路由同时挂同一个流，
        #   听感就是"声音变嘈杂"（同一段 PCM 叠着播两遍）。广播语义必须是"只听专属"。
        mode = self._peer_send_mode_for(node_id) if node_id else None
        if mode is not None and bool(mode[1]):
            return wildcard
        if specific:
            return specific
        # ★ 2026-11-06（第 1 条）：v2.28 这里的 `if self.config.listen: return wildcard`
        #   让"没开收听"的点对点流也挂进频道通配路由 → 声音能听到但走频道混音路径，卡。
        #   恢复铁律：点对点发送方必须有点名接受的具名路由；没有就返回空集（不放行）。
        if node_id and self._peer_sends_point_to_point(node_id):
            return set()
        return wildcard

    def _sender_is_known(self, node_id: str) -> bool:
        """这个发送方是不是本机认得出的设备（注册表里有它）？"""
        nid = str(node_id or "")
        if not nid:
            return False
        try:
            return self.registry.get(nid) is not None
        except Exception:
            return False

    def _attach_stream_routes(self, info, addr) -> set[str]:
        """Work out a stream's routes, with a last-resort single-sink fallback."""

        channel = bool(getattr(info, "channel", False))
        routes = self.routes_for_sender(info.node_id, channel=channel)
        host = addr[0] if addr else ''
        if not routes and not channel:
            if len(self.sinks) == 1 and not self._sender_is_known(info.node_id) and self._is_manual_peer(host):
                routes = set(self.sinks)
        return routes

    def _refresh_stream_identities(self) -> None:
        '''★ 2026-11-04（审计 A1 的回归）：给"开播时还没认出来"的流补上身份。

        为什么必须补：`_on_stream_start` 只在第一个包到达时按来源 IP 查一次发现表。
        信标比音频晚到（同机自检、Wi-Fi 刚连上、对方刚启动）时 `node_id` 是空串，
        而空串匹配不上任何具名路由 —— 于是这条流既挂不上路由、也不会建播放端，
        **声音整场都不出来**，而且不会自愈（`node_id` 再不更新）。
        每半秒在调和前补一次：只填空的，不覆盖已有的，也不认领自己。
        '''

        try:
            streams = list(self.receiver.streams.copy().items())
        except Exception:
            return
        for _ssrc, info in streams:
            try:
                if getattr(info, 'node_id', ''):
                    continue
            except Exception:
                continue
            try:
                node_id = self._node_id_for_host(getattr(info, 'host', ''))
                if node_id:
                    if node_id != self.node_id:
                        info.node_id = node_id
            except Exception:
                continue

    def _reattach_stream_routes(self) -> None:
        """Re-resolve every live stream's routes after the table changed.

        A stream that arrived before its sink existed would otherwise stay
        attached to nothing for the rest of the session and never be heard.
        """

        try:
            with self.receiver._lock:
                streams = list(self.receiver.streams.items())
            for ssrc, info in streams:
                channel = bool(getattr(info, 'channel', False))
                routes = self.routes_for_sender(info.node_id, channel=channel)
                if not routes and not channel and len(self.sinks) == 1 and not self._sender_is_known(info.node_id) and self._is_manual_peer(getattr(info, 'host', '')):
                    routes = set(self.sinks)
                if not routes and info.node_id and not channel:
                    if self.smart_link_allows(info.node_id, getattr(info, 'node_name', '') or ''):
                        try:
                            self._grant_listen_request(info.node_id, getattr(info, 'node_name', '') or '', '')
                        except Exception:
                            pass
                        routes = self.routes_for_sender(info.node_id)
                if not routes:
                    continue
                self.receiver.assign_routes(ssrc, routes)
                continue
        except Exception as exc:
            self.last_error = 'route attach failed: %s' % exc

    def _on_stream_start(self, info, addr) -> None:
        host = addr[0] if addr else ''
        info.host = host
        node_id = self._node_id_for_host(host)
        peer = self.registry.get(node_id) if node_id else None
        if peer is not None:
            info.node_id = node_id
            info.node_name = peer.name
            with self.receiver._lock:
                placeholder = self.receiver._clock.pop('%s:%d' % (addr[0], addr[1]), None)
                if placeholder is not None and peer.node_id not in self.receiver._clock:
                    placeholder.name = peer.node_id
                    self.receiver._clock[peer.node_id] = placeholder
        routes = self._attach_stream_routes(info, addr)
        if routes:
            self.receiver.assign_routes(info.ssrc, routes)
            self.note('stream %08x from %s -> route(s) %s' % (info.ssrc, addr[0] if addr else '?', ','.join(sorted(routes))))
            return
        if getattr(info, "channel", False):
            # ★ 2.42.2：广播口来的流没有频道收听就只记账，不触发点对点自动收听。
            self.note('channel stream %08x from %s ignored (not listening)' % (info.ssrc, addr[0] if addr else '?'))
            return
        self._queue_auto_listen(str(getattr(info, 'node_id', '') or ''), str(getattr(info, 'node_name', '') or ''), addr[0] if addr else '')
        self.note('stream %08x from %s has no local sink yet' % (info.ssrc, addr[0] if addr else '?'))

    def peers_json(self) -> list[dict[str, Any]]:
        return self.registry.snapshot()

    def routes_json(self) -> list[dict[str, Any]]:
        '''给界面用的路由表副本：带三态 `state`（不落盘、不删配置）。

        `stale` 只在 `missing`（对端确实不存在）时为真 —— 这是第 1 条回退的落点：
        以前"端点不在线"就算 stale，把活路由也画成虚线；现在 `no_data` / `offline`
        保持实线，只有真 missing 才虚线并进入「清理失效路由」。
        '''

        stale = set(self._stale_route_ids)
        missing = dict(getattr(self, '_stale_route_missing_s', {}) or {})
        states = dict(getattr(self, '_route_states', {}) or {})
        out = []
        for rule in self._dedupe_routes(list(self.routes)):
            item = dict(rule)
            rid = str(item.get('id') or '')
            state = str(states.get(rid) or ('missing' if rid in stale else 'ok'))
            item['state'] = state
            item['stale'] = state == 'missing'
            item['no_data'] = state == 'no_data'
            item['offline'] = state == 'offline'
            if rid in missing:
                item['missing_s'] = missing[rid]
            # ★ v2.26 第 1 条：对外再给一份"identity 归一后的 id"，监控页/诊断统一用它，
            #   不再把 b1fbc20c 这类旧身份当设备名展示。
            item['from_identity'] = [self._display_identity_id(t) for t in (item.get('from') or [])]
            item['to_identity'] = [self._display_identity_id(t) for t in (item.get('to') or [])]
            out.append(item)
        return out

    def _display_identity_id(self, token: Any) -> str:
        '''把路由 token 归一成对端当前的 device_id；解析不到就原样返回（供界面标"旧身份"）。'''
        text = str(token or '').strip()
        if not text or text == '*' or is_self_token(text, self.node_id, self.name):
            return text
        try:
            peer = self.registry.get(text)
        except Exception:
            peer = None
        return self._canonical_peer_id(peer) or text

    def _apply_identity_merges(self) -> None:
        '''把 config.identity_merges 里人工确认过的关系重新套到当前注册表。

        只处理"两条记录都在"的情况；合并结果只影响注册表/别名解析，**不改路由表**，
        所以即使用户的旧路由指向被合并掉的那个 id，解析仍然能命中保留的那条。
        '''

        applied = getattr(self, '_identity_merges_applied', None)
        if applied is None:
            applied = self._identity_merges_applied = set()
        for record in list(getattr(self.config, 'identity_merges', None) or []):
            key = str(record.get('keep') or ''), str(record.get('drop') or '')
            if not key[0] or key in applied:
                continue
            kept = self.registry.get(key[0])
            old = self.registry.get(key[1])
            if kept is None or old is None or kept is old:
                continue
            result = self.registry.merge_identity(key[0], key[1])
            if result.get('ok'):
                applied.add(key)

    def identity_merge(self, keep: str, drop: str) -> dict[str, Any]:
        '''★ 2026-11-04（B 第一阶段）人工确认"这两条是同一台设备"后合并。

        **绝不自动调用**：自动合并错了比双节点更糟（用户原话）。只有面板上人点了
        "疑似同一台设备，是否合并？"才走这里。合并结果写进 config.identity_merges，
        下次启动仍然生效（但每次启动都只是按别名解析，不会凭空删路由）。
        '''

        result = self.registry.merge_identity(keep, drop)
        if not result.get('ok'):
            return result
        merges = list(getattr(self.config, 'identity_merges', None) or [])
        old = self.registry.get(drop)
        drop_ids = [drop]
        if old is not None:
            drop_ids.extend([old.node_id, old.device_id] + list(old.alias_ids))
        record = {'keep': keep, 'drop': drop, 'drop_ids': [x for x in dict.fromkeys(drop_ids) if x],
                  'at': time.time(), 'reason': '人工确认（面板）'}
        merges.append(record)
        self.config.identity_merges = merges[-64:]
        try:
            self.config.save()
        except Exception as exc:
            self.note('身份合并保存失败：%s' % exc)
        self.note(f'身份合并：{keep!s} ← {drop!s}（旧 ID 降级为别名，路由一条都没删）')
        return dict(result, merge=record)

    @staticmethod
    def _bt_key_name(key: str) -> str:
        text = str(key or '').strip()
        return text[3:] if text.lower().startswith('bt:') else text

    @staticmethod
    def _graph_key_id(key: str) -> str:
        """关系图节点键 → 注册表 node_id。

        ★ v2.28（用户第 3 条「蓝牙设备不被认为是一个节点，软件不让我合并」）：
          关系图发给后端的是**图节点键**（`lan:<node_id>` / `bt:<名字>`），
          而 `registry.get()` 要的是裸 node_id。v2.27 直接把 `lan:xxx` 拿去查表，
          永远查不到 → 一律回「找不到要合并的局域网设备」，所以怎么拖都合并不上。
        """
        text = str(key or '').strip()
        low = text.lower()
        for prefix in ('lan:', 'peer:'):
            if low.startswith(prefix):
                return text[len(prefix):]
        return text

    def relation_merge(self, a: str, b: str, a_name: str = '', b_name: str = '') -> dict[str, Any]:
        """★ v2.27（用户第 6 条）：关系图里把一个蓝牙气泡拖到一台局域网设备上合并。

        两条都认识（注册表里有）→ 走 identity_merge（真合并身份）；
        一条是蓝牙快照（没有 node_id）→ 只记 config.relation_merges，纯面板合并，
        随时可以在卡片上「拆开」。
        """
        ka, kb = self._graph_key_id(a), self._graph_key_id(b)
        if not ka or not kb or ka == kb:
            return {'ok': False, 'reason': '需要拖动两个不同的设备气泡'}
        if any(is_self_token(x, self.node_id, self.name) for x in (ka, kb)):
            return {'ok': False, 'reason': '本机不能和别的设备合并'}
        is_bt_a = ka.lower().startswith('bt:')
        is_bt_b = kb.lower().startswith('bt:')
        if is_bt_a and is_bt_b:
            return {'ok': False, 'reason': '两个蓝牙卡片不能合并（请拖到对应的 Wi-Fi 设备上）'}
        pa = None if is_bt_a else self.registry.get(ka)
        pb = None if is_bt_b else self.registry.get(kb)
        if pa is not None and pb is not None:
            out = self.identity_merge(pa.node_id, pb.node_id)
            out['kind'] = 'identity'
            return out
        bt_name = self._bt_key_name(ka if is_bt_a else kb)
        peer = pb if is_bt_a else pa
        if not bt_name or peer is None:
            return {'ok': False, 'reason': '找不到要合并的局域网设备（请等它上线后再拖）'}
        merges = list(getattr(self.config, 'relation_merges', None) or [])
        merges = [m for m in merges
                  if not (str(m.get('bt') or '').lower() == bt_name.lower()
                          and str(m.get('peer') or '') == peer.node_id)]
        record = {'bt': bt_name, 'peer': peer.node_id,
                  'peer_name': peer.name or a_name or b_name, 'at': time.time()}
        merges.append(record)
        self.config.relation_merges = merges[-64:]
        try:
            self.config.save()
        except Exception as exc:
            self.note('关系图合并保存失败：%s' % exc)
        self.note(f'关系图合并：蓝牙「{bt_name}」↔ 设备「{peer.name}」')
        return {'ok': True, 'kind': 'relation', 'merge': record}

    def relation_split(self, key: str, name: str = '') -> dict[str, Any]:
        """★ v2.27：拆开一个合并（身份合并或关系图合并都支持）。"""
        text = self._graph_key_id(key)
        if not text:
            return {'ok': False, 'reason': '没有指定要拆开的设备'}
        changed = False
        kept_merges = []
        for record in list(getattr(self.config, 'relation_merges', None) or []):
            if (text.lower().startswith('bt:')
                    and str(record.get('bt') or '').lower() == self._bt_key_name(text).lower()) \
                    or str(record.get('peer') or '') == text:
                changed = True
            else:
                kept_merges.append(record)
        self.config.relation_merges = kept_merges
        kept_identity = []
        for record in list(getattr(self.config, 'identity_merges', None) or []):
            ids = [str(record.get('keep') or ''), str(record.get('drop') or '')] + list(record.get('drop_ids') or [])
            if text in ids:
                keep = str(record.get('keep') or '')
                drop_ids = list(record.get('drop_ids') or [record.get('drop') or ''])
                self.registry.split_identity(keep, [x for x in drop_ids if x])
                changed = True
            else:
                kept_identity.append(record)
        self.config.identity_merges = kept_identity
        if changed:
            try:
                self.config.save()
            except Exception as exc:
                self.note('拆分保存失败：%s' % exc)
            self.note(f'已拆开：{text}')
            return {'ok': True}
        return {'ok': False, 'reason': '没有找到这条合并记录'}

    # ------------------------------------------------------------------
    # ★ 2026-12-19 自动化（启动 / 快捷键 1-3 → 蓝牙连接 / 点对点送给它 / 点对点收听它的）
    # ------------------------------------------------------------------
    # ★ 2.54.34：电脑→手机自动化直传（定向单播 + 手机确认 + 回执 + 重试/超时）。
    AUTOMATION_SHARE_RETRY_MAX = 3
    AUTOMATION_SHARE_RETRY_GAP_S = 1.2
    AUTOMATION_SHARE_TIMEOUT_S = 6.0
    AUTOMATION_SHARE_KEEP_S = 120.0

    def start_automation_share(self, share_id: str, target_id: str, target_name: str,
                               host: str, audio_port: int, body: dict[str, Any],
                               rule_name: str = '') -> None:
        """登记一条发往手机的自动化分享并立刻发出首包（后续由 tick 重试/超时）。

        保留原有点对点控制通道 `_send_ctl`：新手机按 share_id 回 `automation_share_ack`，
        旧手机不认新字段但也不会报错（`to` 缺省时新手机仍会弹确认）。
        """
        now = time.monotonic()
        sid = str(share_id or '')
        target = str(target_name or target_id or '手机')
        rec = {
            'share_id': sid,
            'target_id': str(target_id or ''),
            'target_name': target,
            'host': str(host or ''),
            'audio_port': int(audio_port or 0),
            'body': dict(body),
            'rule_name': str(rule_name or ''),
            'attempts': 1,
            'sent_at': now,
            'next_at': now + self.AUTOMATION_SHARE_RETRY_GAP_S,
            'expires_at': now + self.AUTOMATION_SHARE_TIMEOUT_S,
            'state': 'pending',
            'result': '',
            'ok': False,
            'message': '已发送给手机「%s」，等待手机确认…' % target,
            'done_at': 0.0,
        }
        with self._automation_share_lock:
            self._automation_shares[sid] = rec
            self._prune_automation_shares_locked()
        try:
            self._send_ctl(body, str(target_id or ''), str(host or ''), int(audio_port or 0))
        except Exception:
            with self._automation_share_lock:
                self._automation_shares.pop(sid, None)
            raise

    def _prune_automation_shares_locked(self) -> None:
        cutoff = time.time() - self.AUTOMATION_SHARE_KEEP_S
        for sid in list(self._automation_shares):
            rec = self._automation_shares[sid]
            if rec.get('state') != 'pending' and float(rec.get('done_at') or 0.0) < cutoff:
                self._automation_shares.pop(sid, None)

    def _automation_share_tick(self) -> None:
        """维护循环：未回执的分享短重发（最多 3 次），超时标记未送达，清理过期记录。"""
        now = time.monotonic()
        retries: list[tuple[dict[str, Any], str, str, int]] = []
        with self._automation_share_lock:
            for rec in self._automation_shares.values():
                if rec.get('state') != 'pending':
                    continue
                if now >= float(rec.get('expires_at') or 0.0):
                    rec['state'] = 'done'
                    rec['result'] = 'timeout'
                    rec['ok'] = False
                    rec['done_at'] = time.time()
                    rec['message'] = (
                        '手机「%s」没有回执（可能是旧版本手机、手机上还没确认、或网络不通）；'
                        '可点「复制」后发到手机粘贴导入'
                        % (rec.get('target_name') or rec.get('target_id') or '手机'))
                    continue
                if (int(rec.get('attempts') or 0) < self.AUTOMATION_SHARE_RETRY_MAX
                        and now >= float(rec.get('next_at') or 0.0)):
                    rec['attempts'] = int(rec.get('attempts') or 0) + 1
                    rec['next_at'] = now + self.AUTOMATION_SHARE_RETRY_GAP_S
                    retries.append((dict(rec.get('body') or {}),
                                    str(rec.get('target_id') or ''),
                                    str(rec.get('host') or ''),
                                    int(rec.get('audio_port') or 0)))
            self._prune_automation_shares_locked()
        for body, target_id, host, port in retries:
            try:
                self._send_ctl(body, target_id, host, port)
            except Exception:
                pass

    def _handle_automation_share_ack(self, msg: dict[str, Any]) -> None:
        """收到手机对某条自动化分享的回执（新增/更新/拒绝/冲突/错误）。"""
        share_id = str(msg.get('share_id') or '').strip()
        if not share_id:
            return
        src = str(msg.get('_from') or '')
        host = src.split(':', 1)[0]
        from_id = str(msg.get('from') or '').strip()
        if not from_id and host:
            try:
                from_id = str(self._node_id_for_host(host) or '')
            except Exception:
                from_id = ''
        raw_ok = msg.get('ok')
        if isinstance(raw_ok, bool):
            ok = raw_ok
        elif isinstance(raw_ok, (int, float)):
            ok = bool(raw_ok)
        else:
            ok = str(raw_ok or '').strip().lower() in ('1', 'true', 'yes', 'ok')
        status = str(msg.get('status') or '').strip().lower()
        message = str(msg.get('message') or '').strip()
        text = ''
        with self._automation_share_lock:
            rec = self._automation_shares.get(share_id)
            if rec is None or rec.get('state') != 'pending':
                return   # 记录不存在/已超时/重复回执：保留首次结果
            target_id = str(rec.get('target_id') or '')
            if from_id and target_id and from_id != target_id:
                return   # 只接受目标手机的回执，别台设备的乱包不改状态
            rec['ok'] = ok
            rec['result'] = status or ('added' if ok else 'rejected')
            rec['state'] = 'done'
            rec['done_at'] = time.time()
            target = str(rec.get('target_name') or target_id or '手机')
            rule_name = str(rec.get('rule_name') or '')
            if ok:
                action = '更新' if status == 'updated' else '新增'
                rec['message'] = ('手机「%s」已接收并%s自动化「%s」'
                                  % (target, action, rule_name or rec.get('share_id') or ''))
            else:
                rec['message'] = '手机「%s」未接收：%s' % (target, message or '已拒绝')
            text = str(rec.get('message') or '')
        if text:
            try:
                self.note('自动化分享：%s' % text)
            except Exception:
                pass

    def automation_share_status(self, share_id: str) -> dict[str, Any]:
        """查询一条自动化分享的当前状态（给面板轮询回执）。"""
        sid = str(share_id or '').strip()
        with self._automation_share_lock:
            rec = self._automation_shares.get(sid)
            if rec is None:
                return {'ok': True, 'found': False, 'share_id': sid, 'state': 'unknown',
                        'done': True, 'result': '', 'ok_result': False,
                        'message': '分享记录已过期或不存在', 'target': '',
                        'rule_name': '', 'attempts': 0}
            return {
                'ok': True,
                'found': True,
                'share_id': sid,
                'state': str(rec.get('state') or 'pending'),
                'done': rec.get('state') != 'pending',
                'result': str(rec.get('result') or ''),
                'ok_result': bool(rec.get('ok')),
                'message': str(rec.get('message') or ''),
                'target': str(rec.get('target_name') or ''),
                'rule_name': str(rec.get('rule_name') or ''),
                'attempts': int(rec.get('attempts') or 0),
            }

    def automation_runs(self) -> list[dict[str, Any]]:
        """最近 20 条自动化执行记录（新的在前），给面板/诊断看。"""
        with self._automation_lock:
            items = list(self._automation_runs.values())
        items.sort(key=lambda item: float(item.get('at_ts') or 0.0), reverse=True)
        return [dict(x) for x in items[:20]]

    def _remember_automation_run(self, result: dict[str, Any]) -> dict[str, Any]:
        out = dict(result)
        out['at_ts'] = time.time()
        out['at'] = time.strftime('%H:%M:%S', time.localtime(out['at_ts']))
        with self._automation_lock:
            key = str(out.get('rule_id') or '') + '|' + str(out.get('trigger') or '')
            self._automation_runs[key] = out
            while len(self._automation_runs) > 30:
                oldest = min(self._automation_runs,
                             key=lambda k: float(self._automation_runs[k].get('at_ts') or 0.0))
                self._automation_runs.pop(oldest, None)
        return out

    def _schedule_startup_automations(self) -> None:
        rules = [r for r in automation.normalize_rules(getattr(self.config, 'automations', None) or [])
                 if r.get('enabled') and r.get('trigger') == automation.TRIGGER_STARTUP]
        if not rules:
            return

        def runner() -> None:
            # 等 0.8 秒让发现/接收端就绪；蓝牙连接本身需要几秒，放后台绝不拖启动。
            time.sleep(0.8)
            if self._stop.is_set():
                return
            try:
                self.run_automations(automation.TRIGGER_STARTUP, wait=True)
            except Exception as exc:
                self.note('启动自动化执行失败：%s' % exc)

        threading.Thread(target=runner, name='audiomixing-automation-startup', daemon=True).start()

    def automation_shortcut_states(self) -> dict[str, bool]:
        """三个快捷键当前是「已启动」还是「已关闭」（给面板按钮高亮/提示用）。"""
        rules = automation.normalize_rules(getattr(self.config, 'automations', None) or [])
        out = {'shortcut1': False, 'shortcut2': False, 'shortcut3': False}
        with self._automation_lock:
            live_ids = {r['id'] for r in rules if r.get('enabled')}
            for rid in list(self._automation_active):
                if rid not in live_ids:
                    self._automation_active.pop(rid, None)
            for rule in rules:
                trig = str(rule.get('trigger') or '')
                if rule.get('enabled') and trig in out and self._automation_active.get(rule['id']):
                    out[trig] = True
        return out

    def _set_automation_active(self, rule_id: str, active: bool) -> None:
        if not rule_id:
            return
        with self._automation_lock:
            if active:
                self._automation_active[rule_id] = True
            else:
                self._automation_active.pop(rule_id, None)

    def _automation_rule_active(self, rule_id: str) -> bool:
        with self._automation_lock:
            return bool(self._automation_active.get(rule_id))

    def run_automations(self, trigger: str, *, wait: bool = True,
                        ssid: str | None = None,
                        requester: dict[str, Any] | None = None) -> dict[str, Any]:
        """执行/关闭某个触发时机下所有启用的自动化规则。

        ★ 2026-12-19 用户：「快捷键点击是启动。再点应当关闭」——
        同一个快捷键（shortcut1/2/3）第一次点执行步骤；再点把步骤换成相反动作（逆序）执行，
        即关闭这次启动的蓝牙/送给它/智连/广播/声音总控，并把按钮状态切回已关闭。
        ★ 2.53：环境自动化（startup / wifi_connected / wifi_disconnected）是事件触发，
          只执行一次，不做快捷键那种启动/关闭切换；WiFi 规则还要匹配 SSID。

        wait=False：蓝牙连接走后台线程（HTTP 快捷键点击立刻返回，不卡界面）；
        wait=True：全部同步执行（启动后台线程 / 单测用）。
        返回 {"ok", "trigger", "action", "active", "count", "results", "configured"}。
        """
        key = automation.normalize_trigger(trigger)
        if not key:
            raise ValueError('未知的自动化触发时机：%s' % trigger)
        wifi_event = key in (automation.TRIGGER_WIFI_CONNECTED,
                             automation.TRIGGER_WIFI_DISCONNECTED)
        ssid_norm = automation.normalize_ssid(ssid)
        all_rules = automation.normalize_rules(getattr(self.config, 'automations', None) or [])
        rules = []
        for r in all_rules:
            if not r.get('enabled') or r.get('trigger') != key:
                continue
            if wifi_event:
                r_ssid = automation.normalize_ssid(r.get('wifi_ssid'))
                if not ssid_norm or r_ssid.casefold() != ssid_norm.casefold():
                    continue
            rules.append(r)
        one_shot = key in automation.ENV_TRIGGER_KEYS
        if one_shot:
            action = 'start'
        else:
            active_before = any(self._automation_rule_active(r['id']) for r in rules)
            action = 'stop' if active_before else 'start'
        results: list[dict[str, Any]] = []
        work = rules if action == 'start' else list(reversed(rules))
        for rule in work:
            if action == 'stop':
                run_rule = dict(rule, steps=automation.stop_steps(rule))
            else:
                run_rule = rule
            if not run_rule.get('steps'):
                # 只有主题色/语言步骤：服务端没有开关要关，面板收到 action=stop 后恢复点击前的偏好。
                if action == 'stop':
                    self._set_automation_active(rule['id'], False)
                    res = {'rule_id': rule['id'], 'name': rule.get('name') or '',
                           'trigger': key, 'kind': rule.get('kind') or '', 'action': 'stop',
                           'steps_count': 0, 'ok': True, 'started': False, 'async': False,
                           'note': '已关闭（已恢复启动前状态）'}
                    results.append(self._remember_automation_run(res))
                    continue
                out = {'rule_id': rule['id'], 'name': rule.get('name') or '', 'trigger': key,
                       'kind': rule.get('kind') or '', 'action': 'start', 'ok': False,
                       'steps_count': 0, 'step_results': [],
                       'note': '这条自动化没有步骤', 'error': '这条自动化没有步骤'}
                results.append(self._remember_automation_run(out))
                continue
            if not one_shot:
                # 先乐观切换按钮状态（异步蓝牙真正失败时 worker / 同步收尾会回滚）。
                self._set_automation_active(rule['id'], action == 'start')
            if not wait and automation.rule_uses_bluetooth(run_rule):
                preview = ' → '.join(x for x in (automation.describe_step(s) for s in run_rule.get('steps') or []) if x)
                res = {'rule_id': rule['id'], 'name': rule.get('name') or '',
                       'trigger': key, 'kind': rule.get('kind') or '', 'action': action,
                       'steps_count': len(run_rule.get('steps') or []),
                       'ok': True, 'started': True, 'async': True,
                       'note': ('正在关闭：' if action == 'stop' else '正在执行：') + preview}
                if action == 'start':
                    ui_preview: dict[str, Any] = {}
                    for s in run_rule.get('steps') or []:
                        if s.get('mode') == automation.MODE_THEME:
                            ui_preview['theme'] = automation.normalize_theme_color(
                                s.get('theme_color') or s.get('value'))
                        elif s.get('mode') == automation.MODE_LANG:
                            ui_preview['language'] = automation.normalize_language(
                                s.get('language') or s.get('value'))
                    if ui_preview:
                        res['ui'] = ui_preview
                results.append(self._remember_automation_run(res))

                def worker(r: dict[str, Any] = run_rule, t: str = key, act: str = action,
                           req_ctx: dict[str, Any] | None = requester) -> None:
                    try:
                        out = self._run_one_automation(r, t, action=act, requester=req_ctx)
                    except Exception as exc:
                        out = {'rule_id': r['id'], 'name': r.get('name') or '', 'trigger': t,
                               'kind': r.get('kind') or '', 'action': act, 'ok': False,
                               'error': str(exc), 'step_results': [],
                               'note': ('关闭失败：' if act == 'stop' else '执行失败：') + str(exc)}
                    if t not in automation.ENV_TRIGGER_KEYS:
                        steps_done = out.get('step_results') or []
                        any_ok = any(bool(s.get('ok')) for s in steps_done)
                        if act == 'stop':
                            if not out.get('ok'):
                                self._set_automation_active(r['id'], True)
                            else:
                                self._set_automation_active(r['id'], False)
                        else:
                            self._set_automation_active(r['id'], bool(out.get('ok')) or any_ok)
                    self._remember_automation_run(out)

                threading.Thread(target=worker, name='audiomixing-automation-bt', daemon=True).start()
                continue
            out = self._run_one_automation(run_rule, key, action=action, requester=requester)
            if not one_shot:
                steps_done = out.get('step_results') or []
                any_ok = any(bool(s.get('ok')) for s in steps_done)
                if action == 'stop':
                    self._set_automation_active(rule['id'], not bool(out.get('ok')))
                else:
                    self._set_automation_active(rule['id'], bool(out.get('ok')) or any_ok)
            results.append(self._remember_automation_run(out))
        states = self.automation_shortcut_states()
        active_now = bool(states.get(key)) if not one_shot else False
        return {'ok': bool(results) and all(bool(r.get('ok')) for r in results),
                'trigger': key, 'wifi_ssid': ssid_norm if wifi_event else '',
                'action': action, 'active': active_now,
                'count': len(results), 'results': results, 'configured': len(rules)}

    def automation_live_devices(self, *, need_bt: bool = True, need_p2p: bool = True,
                                need_broadcast: bool = False,
                                need_multi: bool = False,
                                need_zone: bool = False) -> dict[str, Any]:
        """当前可选的三级设备卡片（全部来自本机/Windows 真实状态）：

        · bt：Windows 自带蓝牙设备列表（图1「蓝牙（手机的声音）」那些已配对设备，未连接也列出并标状态）；
        · p2p：registry.online(include_local=False) 的在线对端；
        · broadcast：本机真实可采的采音设备（wasapi 系统声音 / 麦克风 + 此刻正在送声音的手机 netmic）；
        · multi：输出设备卡片（wasapi 真实输出）+ 线路音源（本机桌面混音 + 正在出声的 App）。
        """
        bt_devices: list[dict[str, Any]] = []
        if need_bt:
            try:
                from . import bluetooth as bt
                for dev in (bt.list_devices_cached(
                        max_age=600.0 if bt.held_count() else 60.0) or []):
                    if not isinstance(dev, dict):
                        continue
                    name = str(dev.get('name') or '').strip()
                    if not name:
                        continue
                    if any(d['name'].casefold() == name.casefold() for d in bt_devices):
                        continue
                    link = str(dev.get('link') or '').strip() or 'off'
                    bt_devices.append({'id': str(dev.get('id') or ''),
                                       'name': name,
                                       'link': link,
                                       'connected': link == 'connected'})
            except Exception:
                pass
        p2p_devices: list[dict[str, Any]] = []
        if need_p2p:
            # ★ 2.54.33（用户第 1 条）：电脑端写「发给手机」的自动化时，手机要连的目标
            #   正是这台电脑本身（点对点 / 请求电脑邀请加入私域）。旧实现用
            #   online(include_local=False) + nid == self.node_id 把本机排除了，导致
            #   编辑器里根本选不到本机。这里把本机卡片放进 p2p 列表（self=True），
            #   本机执行时由 _run_automation_p2p_step / _run_automation_zone 跳过自身步骤。
            try:
                local_host = ''
                try:
                    from .net.discovery import local_ip_addresses, is_lan_address
                    for _ip in local_ip_addresses():
                        if _ip.startswith('127.') or _ip.startswith('169.254.'):
                            continue
                        if is_lan_address(_ip):
                            local_host = str(_ip)
                            break
                except Exception:
                    local_host = ''
                p2p_devices.append({'node_id': str(self.node_id),
                                    'name': str(self.name or self.node_id),
                                    'host': local_host,
                                    'self': True})
            except Exception:
                pass
            try:
                for peer in self.registry.online(include_local=False):
                    nid = str(getattr(peer, 'node_id', '') or '').strip()
                    if not nid or nid == self.node_id:
                        continue
                    p2p_devices.append({'node_id': nid,
                                        'name': str(getattr(peer, 'name', '') or nid),
                                        'host': str(getattr(peer, 'host', '') or '')})
            except Exception:
                pass
        broadcast_devices: list[dict[str, Any]] = []
        if need_broadcast:
            seen_src: set[str] = set()

            def _add_src(name: Any, kind: str, tag: str) -> None:
                nm = str(name or '').strip()
                if not nm or nm.casefold() in seen_src:
                    return
                seen_src.add(nm.casefold())
                broadcast_devices.append({'name': nm, 'kind': kind, 'label': tag})

            try:
                for item in self.source_list():
                    if str(item.get('backend') or '') != 'wasapi':
                        continue
                    cls = str(item.get('kind_class') or '')
                    if cls == 'system':
                        _add_src(item.get('name'), 'system', '系统声音')
                    elif cls == 'mic':
                        _add_src(item.get('name'), 'mic', '麦克风')
            except Exception:
                pass
            try:
                from .audio.backends import netmic as _netmic
                for mic in _netmic.active():
                    nm = str(getattr(mic, 'name', '') or '').strip()
                    if nm:
                        _add_src(nm, 'phone', '手机正在送声音')
            except Exception:
                pass
        multi: dict[str, list[dict[str, Any]]] = {'outputs': [], 'sources': []}
        if need_multi:
            seen_out: set[str] = set()
            try:
                for item in self.sink_list():
                    if str(item.get('backend') or '') != 'wasapi':
                        continue
                    if str(item.get('kind_class') or '') != 'output':
                        continue
                    nm = str(item.get('name') or '').strip()
                    if nm and nm.casefold() not in seen_out:
                        seen_out.add(nm.casefold())
                        multi['outputs'].append({'name': nm})
            except Exception:
                pass
            sources = [{'kind': 'desktop', 'pid': 0, 'name': '本机桌面混音'}]
            try:
                from .audio import apps as _apps
                data = _apps.list_audio_apps() or {}
                for app in (data.get('apps') or [])[:16]:
                    if not isinstance(app, dict):
                        continue
                    try:
                        pid = int(app.get('pid') or 0)
                    except (TypeError, ValueError):
                        pid = 0
                    name = str(app.get('name') or app.get('exe') or '').strip()
                    if pid > 0 and name:
                        sources.append({'kind': 'app', 'pid': pid, 'name': name[:80]})
            except Exception:
                pass
            multi['sources'] = sources
        zone_devices: list[dict[str, Any]] = []
        if need_zone:
            try:
                for peer in self.registry.online(include_local=False):
                    try:
                        if not bool(getattr(peer, 'zone_server', False)):
                            continue
                        if not bool(getattr(peer, 'zone_on', False)) or self._zone_peer_mode(peer) != 'private':
                            continue
                    except Exception:
                        continue
                    nid = str(getattr(peer, 'node_id', '') or '').strip()
                    if not nid or nid == self.node_id:
                        continue
                    zone_devices.append({'node_id': nid,
                                         'name': str(getattr(peer, 'name', '') or nid),
                                         'host': str(getattr(peer, 'host', '') or '')})
            except Exception:
                pass
        return {'bt': bt_devices, 'p2p': p2p_devices,
                'broadcast': broadcast_devices, 'multi': multi, 'zones': zone_devices}

    def validate_automation_targets(self, raw_rules: Any) -> list[dict[str, Any]]:
        """保存前校验：设备卡片必须是真实存在的（蓝牙=Windows 蓝牙列表；点对点=在线对端；
        广播采音=本机真实采集设备；声音总控线路=本机真实输出设备；私域=在线私域服务端）。"""
        rules = automation.normalize_rules(raw_rules, strict=True)
        need_bt = any(step.get('mode') == automation.MODE_BT
                      for r in rules for step in r.get('steps') or [])
        need_p2p = any(step.get('mode') == automation.MODE_P2P
                       or (step.get('mode') == automation.MODE_ZONE
                           and step.get('op') in ('zone_invite', 'zone_request_join'))
                       for r in rules for step in r.get('steps') or [])
        need_broadcast = any(step.get('mode') == automation.MODE_BROADCAST
                             and step.get('op') == 'broadcast_on'
                             for r in rules for step in r.get('steps') or [])
        need_multi = any(step.get('mode') == automation.MODE_MULTI
                         and step.get('op') == 'multi_on'
                         for r in rules for step in r.get('steps') or [])
        need_zone = any(step.get('mode') == automation.MODE_ZONE
                        and step.get('op') == 'zone_join'
                        for r in rules for step in r.get('steps') or [])
        live = self.automation_live_devices(need_bt=need_bt, need_p2p=need_p2p,
                                            need_broadcast=need_broadcast, need_multi=need_multi,
                                            need_zone=need_zone)
        bt_by_name = {d['name'].casefold(): d for d in live['bt']}
        p2p_by_id = {d['node_id']: d for d in live['p2p']}
        p2p_by_name = {d['name'].casefold(): d for d in live['p2p']}
        zone_by_id = {d['node_id']: d for d in live.get('zones', [])}
        zone_by_name = {d['name'].casefold(): d for d in live.get('zones', [])}
        bc_by_name = {d['name'].casefold(): d for d in live.get('broadcast', [])}
        out_by_name = {d['name'].casefold(): d for d in live.get('multi', {}).get('outputs', [])}
        for rule in rules:
            for step in rule['steps']:
                if step['mode'] == automation.MODE_BT:
                    name = str(step.get('device_name') or step.get('device') or '').strip()
                    dev = bt_by_name.get(name.casefold())
                    if dev is None:
                        raise ValueError('蓝牙设备「%s」不在 Windows 蓝牙设备列表里，不能创建这条自动化' % name)
                    step['device'] = dev['name']
                    step['device_name'] = dev['name']
                elif step['mode'] == automation.MODE_P2P:
                    key = str(step.get('device') or step.get('device_name') or '').strip()
                    dev = p2p_by_id.get(key) or p2p_by_name.get(key.casefold())
                    if dev is None:
                        raise ValueError('点对点设备「%s」当前不在线，不能创建这条自动化' % key)
                    step['device'] = dev['node_id']
                    step['device_name'] = dev['name']
                elif step['mode'] == automation.MODE_ZONE and step.get('op') == 'zone_join':
                    key = str(step.get('device') or step.get('device_name') or '').strip()
                    dev = zone_by_id.get(key) or zone_by_name.get(key.casefold())
                    if dev is None:
                        raise ValueError('私域服务端「%s」当前不在线或没有开启私域（需在线且打开域并开启私域服务端），不能创建这条自动化' % key)
                    step['device'] = dev['node_id']
                    step['device_name'] = dev['name']
                elif step['mode'] == automation.MODE_ZONE and step.get('op') == 'zone_invite':
                    key = str(step.get('device') or step.get('device_name') or '').strip()
                    dev = p2p_by_id.get(key) or p2p_by_name.get(key.casefold())
                    if dev is None:
                        raise ValueError('邀请目标「%s」当前不在线，不能创建这条自动化' % key)
                    if dev.get('self') or str(dev.get('node_id') or '') == str(self.node_id):
                        raise ValueError('不能邀请本机自己加入私域')
                    step['device'] = dev['node_id']
                    step['device_name'] = dev['name']
                elif step['mode'] == automation.MODE_ZONE and step.get('op') == 'zone_request_join':
                    key = str(step.get('device') or step.get('device_name') or '').strip()
                    dev = p2p_by_id.get(key) or p2p_by_name.get(key.casefold())
                    if dev is None:
                        raise ValueError('目标电脑「%s」当前不在线，不能创建这条自动化' % key)
                    step['device'] = dev['node_id']
                    step['device_name'] = dev['name']
                elif step['mode'] == automation.MODE_BROADCAST and step.get('op') == 'broadcast_on':
                    canon: list[str] = []
                    for raw_name in step.get('capture_devices') or []:
                        name = str(raw_name or '').strip()
                        dev = bc_by_name.get(name.casefold())
                        if dev is None:
                            raise ValueError('广播采音设备「%s」当前不可用，不能创建这条自动化' % name)
                        if dev['name'] not in canon:
                            canon.append(dev['name'])
                    step['capture_devices'] = canon
                elif step['mode'] == automation.MODE_MULTI and step.get('op') == 'multi_on':
                    for line in step.get('lines') or []:
                        name = str(line.get('device') or line.get('device_name') or '').strip()
                        dev = out_by_name.get(name.casefold())
                        if dev is None:
                            raise ValueError('声音总控输出设备「%s」当前不存在，不能创建这条自动化' % name)
                        line['device'] = dev['name']
                        line['device_name'] = dev['name']
        return rules

    def _run_one_automation(self, rule: dict[str, Any], trigger: str = '',
                            action: str = 'start',
                            requester: dict[str, Any] | None = None) -> dict[str, Any]:
        steps = [s for s in (rule.get('steps') or []) if isinstance(s, dict)]
        res: dict[str, Any] = {
            'rule_id': rule.get('id') or '', 'name': rule.get('name') or '',
            'trigger': trigger or rule.get('trigger') or '',
            'wifi_ssid': str(rule.get('wifi_ssid') or ''),
            'kind': rule.get('kind') or '', 'action': action,
            'ok': False, 'note': '', 'error': '', 'steps_count': len(steps),
            'step_results': [],
        }
        if not steps:
            res['note'] = '这条自动化没有步骤'
            return res
        step_results: list[dict[str, Any]] = []
        for step in steps:
            try:
                one = self._run_automation_step(step, requester=requester)
            except Exception as exc:
                one = {'mode': step.get('mode') or '', 'op': step.get('op') or '',
                       'device': step.get('device') or '',
                       'device_name': step.get('device_name') or '',
                       'ok': False, 'error': str(exc), 'note': str(exc)}
            step_results.append(one)
        res['step_results'] = step_results
        ok = all(bool(s.get('ok')) for s in step_results)
        res['ok'] = ok
        ui: dict[str, Any] = {}
        for s in step_results:
            if isinstance(s.get('ui'), dict):
                ui.update(s['ui'])
        if ui:
            res['ui'] = ui
        notes = [str(s.get('note') or s.get('error') or '') for s in step_results]
        default_note = ('关闭成功' if action == 'stop' else '执行成功') if ok else (
            '关闭失败' if action == 'stop' else '执行失败')
        res['note'] = '；'.join([n for n in notes if n]) or default_note
        errs = [str(s.get('error') or '') for s in step_results if not s.get('ok')]
        res['error'] = '；'.join([e for e in errs if e])
        summary = automation.describe_rule(dict(rule, trigger=res['trigger']))
        if action == 'stop':
            self.note('自动化关闭%s：%s' % ('成功' if ok else '部分失败', summary))
        else:
            self.note('自动化执行%s：%s' % ('成功' if ok else '部分失败', summary))
        return res

    def _run_automation_step(self, step: dict[str, Any],
                             requester: dict[str, Any] | None = None) -> dict[str, Any]:
        mode = str(step.get('mode') or '')
        op = str(step.get('op') or '')
        device = str(step.get('device') or '').strip()
        device_name = str(step.get('device_name') or '').strip() or device
        out: dict[str, Any] = {'mode': mode, 'op': op, 'device': device,
                               'device_name': device_name, 'ok': False, 'note': '', 'error': ''}
        if mode == automation.MODE_BT:
            return self._run_automation_bt(op, device, device_name, out)
        if mode == automation.MODE_P2P:
            return self._run_automation_p2p_step(op, device, device_name, out)
        if mode == automation.MODE_BROADCAST:
            caps = [str(x).strip() for x in (step.get('capture_devices') or []) if str(x).strip()]
            return self._run_automation_broadcast(op, caps, out)
        if mode == automation.MODE_MULTI:
            return self._run_automation_multi(step, out)
        if mode == automation.MODE_ZONE:
            return self._run_automation_zone(op, device, device_name, out, requester=requester)
        if mode == automation.MODE_THEME:
            # ★ 2026-12-19：主题色/语言是浏览器界面偏好；引擎返回要切换的值，面板收到结果后
            #   调 AMKIT.setAccent / setLang 生效（启动自动化也由面板加载时应用）。
            color = automation.normalize_theme_color(step.get('theme_color') or step.get('value'))
            out.update({'ok': True, 'note': '已切换主题色：%s' % automation.THEME_COLOR_LABELS.get(color, color),
                        'ui': {'theme': color}, 'theme_color': color})
            return out
        if mode == automation.MODE_LANG:
            lang = automation.normalize_language(step.get('language') or step.get('value'))
            out.update({'ok': True, 'note': '已切换语言：%s' % automation.LANGUAGE_LABELS.get(lang, lang),
                        'ui': {'language': lang}, 'language': lang})
            return out
        out['error'] = '未知的模式卡片：%s' % mode
        out['note'] = out['error']
        return out

    def _run_automation_bt(self, op: str, device: str, device_name: str,
                           out: dict[str, Any]) -> dict[str, Any]:
        # ★ 2026-12-19 用户：「保存了打开某台蓝牙设备的快捷键，但是在蓝牙链路中它没有反应，
        #   估计你是没有衔接好」—— 旧实现直接调 `connect_by_name()`（一次性 connect），
        #   没走面板「打开/关闭/重启」用的常驻链路（`always_on/always_off` + `config.bt_always`），
        #   所以蓝牙页看不到“打开”状态、常驻接收端也没挂上。这里与 `AudioMixingApi.bluetooth_always`
        #   完全同一套流程：写/清 `config.bt_always` -> always_on / always_off / 先关再开（重启）。
        try:
            from . import bluetooth as bt
        except Exception as exc:
            out.update({'ok': False, 'note': str(exc), 'error': str(exc)})
            return out
        wanted = (device_name or device).strip()
        if op not in ('bt_connect', 'bt_disconnect', 'bt_restart'):
            out['error'] = '不支持的蓝牙动作：%s' % op
            out['note'] = out['error']
            return out
        try:
            devices = list(bt.list_devices_cached(
                max_age=600.0 if bt.held_count() else 60.0) or [])
            err_read = ''
        except Exception as exc:
            devices = []
            err_read = str(exc)
        found = None
        wl = wanted.casefold()
        for dev in devices:
            if not isinstance(dev, dict):
                continue
            name = str(dev.get('name') or '').strip()
            did = str(dev.get('id') or '')
            ids = [str(x) for x in (dev.get('ids') or []) if str(x or '').strip()]
            if did and did not in ids:
                ids.append(did)
            if wanted and (wanted == did or wanted in ids or wl == name.casefold()
                           or (name and (wl in name.casefold() or name.casefold() in wl))):
                found = (dev, name or wanted, did or (ids[0] if ids else ''))
                break
        if found is None or not found[2]:
            msg = err_read or ('蓝牙设备「%s」不在 Windows 蓝牙设备列表里，无法执行「%s」'
                               % (wanted, automation.OP_LABELS.get(op, op)))
            out.update({'ok': False, 'note': msg, 'error': msg})
            return out
        _dev, shown, did = found
        # 与面板「打开/关闭/重启」同一份常开名单（config.bt_always，最多 8 个）。
        ids_now = [str(x).strip() for x in (getattr(self.config, 'bt_always', None) or [])
                   if str(x).strip()]
        if op in ('bt_connect', 'bt_restart'):
            if did not in ids_now:
                ids_now.append(did)
        else:
            ids_now = [x for x in ids_now if x != did]
        self.config.bt_always = ids_now[:8]
        try:
            self.config.save(strict=True)
        except Exception as exc:
            msg = '保存蓝牙常开名单失败：%s' % exc
            out.update({'ok': False, 'note': msg, 'error': msg})
            return out
        if op == 'bt_connect':
            try:
                self.bt_runtime_reset(did, guard_s=BT_RESTART_GUARD_S)
            except Exception:
                pass
            try:
                r = dict(bt.always_on(did) or {})
            except Exception as exc:
                r = {'ok': False, 'state': 'error', 'error': str(exc)}
            ok = bool(r.get('ok')) and not str(r.get('state') or '').startswith('always:error:')
            err = str(r.get('error') or '')
            if ok:
                conn_err = r.get('connect', {}).get('error') if isinstance(r.get('connect'), dict) else ''
                note = '已打开蓝牙「%s」：电脑长期放行，并已尝试连接一次' % shown
                if conn_err:
                    note += '（这次没连上：%s）' % conn_err
            else:
                note = str(r.get('note') or err or ('打开常驻接收端没成功（%s）' % (r.get('state') or '未知原因')))
            out.update({'ok': ok, 'note': note, 'error': '' if ok else note,
                        'state': str(r.get('state') or ''), 'device_id': did})
            return out
        if op == 'bt_disconnect':
            try:
                self.bt_runtime_reset(did)
            except Exception:
                pass
            try:
                r = dict(bt.always_off(did) or {})
            except Exception as exc:
                r = {'ok': False, 'error': str(exc)}
            # 与面板一致：关闭动作返回成功（结果里保留 always_off 的 state / error 说明）。
            note = '已关闭蓝牙「%s」：已断开，并停止常驻接收端' % shown
            if r.get('error'):
                note += '（%s）' % r.get('error')
            out.update({'ok': True, 'note': note, 'state': str(r.get('state') or 'off'),
                        'device_id': did})
            return out
        # bt_restart：先真正停掉旧助手并等它退出，再按「打开」重新挂一个（名单保留）。
        try:
            self.bt_runtime_reset(did, guard_s=BT_RESTART_GUARD_S)
        except Exception:
            pass
        try:
            stopped = dict(bt.always_off(did) or {})
        except Exception as exc:
            stopped = {'ok': False, 'error': str(exc)}
        if not stopped.get('ok', False):
            msg = str(stopped.get('error') or '旧蓝牙连接尚未退出，无法重启')
            out.update({'ok': False, 'note': msg, 'error': msg,
                        'state': str(stopped.get('state') or 'busy')})
            return out
        try:
            bt.wait_link_released(did)
        except Exception:
            pass
        try:
            r = dict(bt.always_on(did) or {})
        except Exception as exc:
            r = {'ok': False, 'state': 'error', 'error': str(exc)}
        ok = bool(r.get('ok')) and not str(r.get('state') or '').startswith('always:error:')
        if ok:
            note = '已重启蓝牙「%s」：旧连接已断开，接收端重新挂上' % shown
        else:
            note = str(r.get('note') or r.get('error') or
                       ('重启后没能挂上常驻接收端：%s' % (r.get('state') or '未知原因')))
        out.update({'ok': ok, 'note': note, 'error': '' if ok else note,
                    'state': str(r.get('state') or ''), 'device_id': did, 'restarted': True})
        return out

    def _run_automation_route(self, send: bool, peer_token: str, shown: str, on: bool) -> dict[str, Any]:
        token = peer_token
        target_names = {str(x).strip().casefold() for x in (token, shown) if str(x).strip()}

        def is_self(tokens: list[str]) -> bool:
            return any(is_self_token(t, self.node_id, self.name) for t in tokens)

        def has_target(tokens: list[str]) -> bool:
            return any(str(t).strip().casefold() in target_names for t in tokens)

        def matches(rule: dict[str, Any]) -> bool:
            frm = [str(t) for t in (rule.get('from') or [])]
            to = [str(t) for t in (rule.get('to') or [])]
            return (is_self(frm) and has_target(to)) if send else (has_target(frm) and is_self(to))

        existing = [r for r in self.routes if matches(r)]
        direction = '送给它' if send else '听它'
        if on:
            channel_switched = False
            if bool(getattr(self.config, 'broadcast', False)) or bool(getattr(self.config, 'listen', False)):
                self.config.broadcast = False
                self.config.listen = False
                channel_switched = True
            if existing:
                if any(bool(r.get('mute')) for r in existing):
                    updated = [dict(r, mute=False) if matches(r) else r for r in self.routes]
                    self.set_routes(updated, persist=True)
                elif channel_switched:
                    try:
                        self.config.save()
                    except Exception:
                        pass
                    self.apply_routes()
                return {'ok': True, 'created': False, 'already': True,
                        'route_id': str(existing[0].get('id') or ''),
                        'note': '点对点·%s「%s」已经开着（保持开启）%s' % (
                            direction, shown,
                            '；已切到点对点模式' if channel_switched else '')}
            new_rule = {
                'id': 'auto-task-%s' % uuid.uuid4().hex[:8],
                'from': ['self'] if send else [token],
                'to': [token] if send else ['self'],
                'gain': 1.0, 'mute': False, 'codec': self.config.codec,
                'source_device': '', 'sink_device': '',
                'label': '自动化 · %s（%s）' % (direction, shown),
                'origin': self.node_id,
            }
            self.set_routes(list(self.local_routes()) + [new_rule], persist=True)
            return {'ok': True, 'created': True, 'already': False,
                    'route_id': new_rule['id'],
                    'note': '点对点·%s「%s」已打开%s' % (
                        direction, shown,
                        '；已切到点对点模式' if channel_switched else '')}
        if not existing:
            return {'ok': True, 'removed': False, 'already': True,
                    'note': '点对点·%s「%s」本来就是关的' % (direction, shown)}
        ids = [str(r.get('id') or '') for r in existing]
        remaining = [r for r in self.routes if not matches(r)]
        self.set_routes(remaining, persist=True, drop=ids)
        return {'ok': True, 'removed': True, 'removed_ids': ids,
                'note': '点对点·%s「%s」已关闭' % (direction, shown)}

    def _run_automation_p2p_step(self, op: str, device: str, device_name: str,
                                 out: dict[str, Any]) -> dict[str, Any]:
        # ★ 2.54.33：设备卡片允许选「本机」（给发到手机的自动化用）；电脑本地执行到
        #   目标=本机的点对点步骤时跳过并记原因，不能对自己建路由/报在线错误。
        if (is_self_token(str(device or ''), self.node_id, self.name)
                or is_self_token(str(device_name or ''), self.node_id, self.name)):
            out.update({'ok': True, 'skipped': True,
                        'note': '本机自身步骤已跳过（供发到手机执行）'})
            return out
        peer = None
        try:
            peer = self.registry.resolve(device) or self.registry.get(device)
            if peer is None and device_name:
                peer = self.registry.resolve(device_name) or self.registry.get(device_name)
        except Exception:
            peer = None
        token = str(getattr(peer, 'node_id', '') or '') if peer is not None else (device or device_name)
        shown = str(getattr(peer, 'name', '') or '') if peer is not None else (device_name or device)
        is_on = op.endswith('_on')
        if is_on:
            online = False
            try:
                online = any(str(getattr(p, 'node_id', '') or '') == token
                             for p in self.registry.online(include_local=False))
            except Exception:
                online = False
            if not online:
                msg = '点对点设备「%s」当前不在线，无法执行「%s」' % (
                    shown or token, automation.OP_LABELS.get(op, op))
                out.update({'ok': False, 'note': msg, 'error': msg})
                return out
        try:
            if op in ('p2p_send_on', 'p2p_send_off'):
                r = self._run_automation_route(True, token, shown, op == 'p2p_send_on')
            elif op in ('p2p_listen_on', 'p2p_listen_off'):
                r = self._run_automation_route(False, token, shown, op == 'p2p_listen_on')
            elif op in ('p2p_smart_on', 'p2p_smart_off'):
                if op == 'p2p_smart_on' and (bool(getattr(self.config, 'broadcast', False))
                                             or bool(getattr(self.config, 'listen', False))):
                    # 智连只服务点对点：打开智连前先把频道切回「未工作」。
                    self.config.broadcast = False
                    self.config.listen = False
                    try:
                        self.config.save()
                    except Exception:
                        pass
                    self.apply_routes()
                r = self.set_smart_link(token, shown, on=(op == 'p2p_smart_on'))
                r = {'ok': bool(r.get('ok', True)),
                     'note': '点对点·%s「%s」' % (
                         '打开智连' if op == 'p2p_smart_on' else '关闭智连', shown)}
            else:
                r = {'ok': False, 'error': '不支持的点对点动作：%s' % op,
                     'note': '不支持的点对点动作：%s' % op}
        except Exception as exc:
            r = {'ok': False, 'error': str(exc), 'note': str(exc)}
        out.update(r)
        out['target_token'] = token
        out['device'] = token
        out['device_name'] = shown or token
        if not out.get('ok') and not out.get('error'):
            out['error'] = str(out.get('note') or '点对点操作失败')
        return out

    def _run_automation_zone(self, op: str, device: str, device_name: str,
                             out: dict[str, Any],
                             requester: dict[str, Any] | None = None) -> dict[str, Any]:
        """★ 2.53/2.54.33 域二级卡片：
        公域打开/关闭、私域加入/退出/开关服务端、本机出声/激活、邀请指定设备、
        手机侧「请求电脑邀请加入私域」。
        """
        try:
            if op == 'zone_public_on':
                if self._zone_in_domain():
                    if self._zone_mode() == 'private':
                        if self._zone_is_server():
                            st = self.zone_set_server(False)
                            note = '已退出私域服务端，回到公域'
                        else:
                            st = self.zone_leave()
                            note = '已退出私域，回到公域'
                    else:
                        st = self.zone_status()
                        note = '已在公域中'
                else:
                    st = self.zone_set_on(True)
                    note = '已打开域（公域）'
                out.update({'ok': True, 'note': note, 'zone': st})
                return out
            if op == 'zone_public_off':
                st = self.zone_set_on(False)
                out.update({'ok': True, 'note': '已关闭域（对局域网完全隐身）', 'zone': st})
                return out
            if op == 'zone_output_on' or op == 'zone_output_off':
                if not self._zone_in_domain():
                    msg = '域未打开，不能切换域角色（请先打开/加入域）'
                    out.update({'ok': False, 'error': msg, 'note': msg})
                    return out
                st = self.zone_set_role(2 if op == 'zone_output_on' else 1)
                out.update({'ok': True,
                            'note': ('本机域角色已设为「出声」' if op == 'zone_output_on'
                                     else '本机域角色已切回「激活」'),
                            'zone': st})
                return out
            if op == 'zone_server_on':
                st = self.zone_set_server(True)
                out.update({'ok': True, 'note': '已开启本机私域服务端（专用端口 %s）' % st.get('port'),
                            'zone': st})
                return out
            if op == 'zone_server_off':
                st = self.zone_set_server(False)
                out.update({'ok': True, 'note': '已关闭本机私域服务端（回到公域）', 'zone': st})
                return out
            if op == 'zone_leave':
                if self._zone_is_server():
                    st = self.zone_set_server(False)
                    out.update({'ok': True, 'note': '已退出私域（关闭服务端，回到公域）', 'zone': st})
                elif self._zone_joined():
                    st = self.zone_leave()
                    out.update({'ok': True, 'note': '已退出私域，回到公域', 'zone': st})
                else:
                    out.update({'ok': True, 'note': '本机本来就不在私域（公域不受影响）',
                                'zone': self.zone_status()})
                return out
            if op == 'zone_request_join':
                # ★ 2.54.33：这是给手机端执行的步骤（手机连接 WiFi → 请求电脑邀请加入私域）。
                #   电脑本地触发同一条规则时跳过自身步骤，不报错。
                out.update({'ok': True, 'skipped': True,
                            'note': '本机不执行「请求加入私域」（此步供发到手机后触发电脑邀请）'})
                return out
            if op == 'zone_invite':
                key = (device or device_name or '').strip()
                req = requester if isinstance(requester, dict) else None
                if req:
                    keys = {str(req.get('node_id') or '').strip().casefold(),
                            str(req.get('name') or '').strip().casefold(),
                            str(req.get('host') or '').strip().casefold()}
                    keys.discard('')
                    mine = {str(device or '').strip().casefold(),
                            str(device_name or '').strip().casefold()}
                    mine.discard('')
                    if not (keys & mine):
                        out.update({'ok': True, 'skipped': True,
                                    'note': '本次请求来自其他设备，与规则邀请目标不一致，已跳过'})
                        return out
                peer = None
                if key:
                    try:
                        peer = self.registry.get(key) or self.registry.resolve(key)
                    except Exception:
                        peer = None
                if peer is None and device_name:
                    try:
                        peer = self.registry.resolve(device_name) or self.registry.get(device_name)
                    except Exception:
                        peer = None
                nid = str(getattr(peer, 'node_id', '') or '').strip() if peer is not None else key
                if not nid:
                    msg = '邀请目标「%s」不在线' % (device_name or key or '?')
                    out.update({'ok': False, 'error': msg, 'note': msg})
                    return out
                if is_self_token(nid, self.node_id, self.name) or nid == self.node_id:
                    out.update({'ok': True, 'skipped': True,
                                'note': '不能邀请本机自己，已跳过'})
                    return out
                # 「邀请加入私域」默认要求本机是私域服务端；若当前还不是，先自动开启服务端。
                if not self._zone_is_server():
                    self.zone_set_server(True)
                st = self.zone_invite(nid)
                pname = str(getattr(peer, 'name', '') or device_name or nid) if peer is not None else (device_name or nid)
                out.update({'ok': True,
                            'note': '已邀请「%s」加入本机私域（等待对方同意/白名单自动同意）' % pname,
                            'zone': st})
                return out
            if op == 'zone_join':
                key = (device or device_name or '').strip()
                peer = None
                if key:
                    try:
                        peer = self.registry.get(key) or self.registry.resolve(key)
                    except Exception:
                        peer = None
                if peer is None and device_name:
                    try:
                        peer = self.registry.resolve(device_name) or self.registry.get(device_name)
                    except Exception:
                        peer = None
                if peer is None:
                    msg = '找不到私域服务端「%s」' % (device_name or key or '?')
                    out.update({'ok': False, 'error': msg, 'note': msg})
                    return out
                nid = str(getattr(peer, 'node_id', '') or '').strip()
                pname = str(getattr(peer, 'name', '') or nid)
                if nid == self.node_id or is_self_token(nid, self.node_id, self.name):
                    out.update({'ok': True, 'skipped': True,
                                'note': '本机自身步骤已跳过（供发到手机执行）'})
                    return out
                if not (bool(getattr(peer, 'zone_on', False))
                        and bool(getattr(peer, 'zone_server', False))
                        and self._zone_peer_mode(peer) == 'private'):
                    msg = '「%s」当前没有开启私域服务端，无法加入' % pname
                    out.update({'ok': False, 'error': msg, 'note': msg})
                    return out
                # 已在同一私域 → 幂等；在其他私域/本机是服务端 → 先退出再切过去。
                if self._zone_joined() and str(self.config.zone_master or '') == nid:
                    out.update({'ok': True, 'note': '已经在「%s」的私域里' % pname,
                                'zone': self.zone_status()})
                    return out
                try:
                    if self._zone_is_server():
                        self.zone_set_server(False)
                    elif self._zone_joined():
                        self.zone_leave()
                except Exception:
                    pass
                # ★ 2.54：私域具体端口由服务端协商下发（zone_apply_resp / zone_port 控制消息）。
                st = self.zone_join(nid, host=str(getattr(peer, 'host', '') or ''),
                                    name=pname)
                out.update({'ok': True, 'device': nid, 'device_name': pname,
                            'note': '已加入「%s」的私域（等待服务端协商专用端口）' % pname,
                            'zone': st})
                return out
            msg = '不支持的域动作：%s' % (op or '（空）')
            out.update({'ok': False, 'error': msg, 'note': msg})
            return out
        except Exception as exc:
            msg = '域动作失败：%s' % exc
            out.update({'ok': False, 'error': msg, 'note': msg})
            return out

    def _run_automation_broadcast(self, op: str, capture_devices: list[str],
                                  out: dict[str, Any]) -> dict[str, Any]:
        before = (bool(getattr(self.config, 'broadcast', False)),
                  bool(getattr(self.config, 'listen', False)))
        cs_before = [str(s).strip() for s in (getattr(self.config, 'channel_sources', None) or [])
                     if str(s).strip()]
        caps = [str(x).strip() for x in (capture_devices or []) if str(x).strip()]
        cs_changed = False
        if op == 'broadcast_on':
            if caps:
                self.config.channel_sources = list(caps)
                try:
                    self.config.broadcast_excluded = [
                        s for s in (getattr(self.config, 'broadcast_excluded', None) or [])
                        if s not in caps]
                except Exception:
                    pass
                cs_changed = cs_before != caps
                label = '已打开广播（采音：%s）' % '、'.join(caps)
            else:
                # 兼容旧规则：没带采音设备时沿用当前配置里的频道音源；一个都没有则拒绝。
                if not cs_before:
                    msg = '没有预先选择采音设备，不能打开广播'
                    out.update({'ok': False, 'note': msg, 'error': msg})
                    return out
                label = '已打开广播（采音：%s）' % '、'.join(cs_before)
            self.config.broadcast = True
            self.config.listen = False
        elif op == 'broadcast_off':
            self.config.broadcast = False
            label = '已关闭广播'
        elif op == 'broadcast_listen_on':
            self.config.listen = True
            self.config.broadcast = False
            label = '已打开听广播'
        elif op == 'broadcast_listen_off':
            self.config.listen = False
            label = '已关闭听广播'
        else:
            msg = '不支持的广播动作：%s' % op
            out.update({'ok': False, 'note': msg, 'error': msg})
            return out
        after = (bool(getattr(self.config, 'broadcast', False)),
                 bool(getattr(self.config, 'listen', False)))
        if after != before or cs_changed:
            try:
                self.config.save()
            except Exception:
                pass
            self.apply_routes()
        out.update({'ok': True, 'note': label + ('' if (after != before or cs_changed) else '（本来就是该状态）')})
        return out

    def _run_automation_multi(self, step: dict[str, Any], out: dict[str, Any]) -> dict[str, Any]:
        """声音总控二级卡片：按预先设置的「音频链接线路」打开/关闭多路输出。"""
        op = str(step.get('op') or '')
        if op == 'multi_off':
            try:
                self.set_multi_out([])
            except Exception as exc:
                msg = '关闭声音总控失败：%s' % exc
                out.update({'ok': False, 'note': msg, 'error': msg})
                return out
            out.update({'ok': True, 'note': '已关闭声音总控'})
            return out
        if op != 'multi_on':
            msg = '不支持的声音总控动作：%s' % op
            out.update({'ok': False, 'note': msg, 'error': msg})
            return out
        lines = [l for l in (step.get('lines') or []) if isinstance(l, dict)]
        items: list[dict[str, Any]] = []
        by_dev: dict[str, dict[str, Any]] = {}
        for line in lines:
            dev = str(line.get('device') or line.get('device_name') or '').strip()
            if not dev:
                continue
            item = by_dev.get(dev)
            if item is None:
                item = {'device': dev, 'gain': 1.0, 'delay_ms': 0.0, 'sources': []}
                by_dev[dev] = item
                items.append(item)
            kind = str(line.get('source_kind') or 'desktop').strip().lower()
            if kind == 'app':
                try:
                    pid = int(line.get('pid') or 0)
                except (TypeError, ValueError):
                    pid = 0
                if pid > 0:
                    src = {'kind': 'app', 'pid': pid,
                           'name': str(line.get('source_name') or '')[:80]}
                    if src not in item['sources']:
                        item['sources'].append(src)
            else:
                src = {'kind': 'desktop'}
                if src not in item['sources']:
                    item['sources'].append(src)
        if not items:
            msg = '没有预先设置音频链接线路，不能打开声音总控'
            out.update({'ok': False, 'note': msg, 'error': msg})
            return out
        try:
            self.set_multi_out(items)
        except Exception as exc:
            msg = '打开声音总控失败：%s' % exc
            out.update({'ok': False, 'note': msg, 'error': msg})
            return out
        enabled = False
        try:
            st = self.multi_out.stats() or {}
            enabled = bool(st.get('enabled')) or bool(st.get('devices'))
        except Exception:
            enabled = True
        if not enabled:
            msg = '声音总控没有成功打开（输出设备可能已断开）'
            out.update({'ok': False, 'note': msg, 'error': msg})
            return out
        out.update({'ok': True, 'note': '已打开声音总控：' + '、'.join(by_dev.keys())})
        return out

    def status(self) -> dict[str, Any]:
        recv = self.receiver.stats()
        return {'debug': getattr(self, '_local_debug', {}), 'quality': self.quality_state(), 'quality_preset': self.audio_quality_state(), 'link_preference': self.link_preference(), 'usb_auto': self.usb_auto_state(), 'inputs': self._inputs_with_history(), 'node': {'id': self.node_id, 'short_id': short_id(self.node_id), 'name': self.name, 'audio_port': self.config.audio_port, 'broadcast_port': self.config.broadcast_port, 'web_port': self.config.web_port, 'discovery_port': self.config.discovery_port, 'uptime_s': round(time.time() - self.started_at, 1), 'simulate': self.simulate}, 'backends': audio_base.available_backends(), 'opus': _opus_state(), 'devices': {'sources': self.source_list(), 'sinks': self.sink_list()}, 'peers': self._peers_with_media_volume(), 'routes': self.routes_json(), 'channel': self.channel_state(), 'local': self.local_state(), 'output': self.output_level(), 'signals': self.signals_state(), 'senders': self.sender.stats(), 'senders_blocked': self.blocked_senders(), 'auto_listen': self.auto_listen_state(), 'identity': {'device_id': self.device_id, 'instance_id': self.instance_id, 'node_id': self.node_id, 'alias_ids': list(getattr(self.config, 'alias_ids', []) or []), 'merges': list(getattr(self.config, 'identity_merges', []) or []), 'relation_merges': list(getattr(self.config, 'relation_merges', []) or []), 'conflicts': [dict(p.to_json()) for p in self.registry.all() if getattr(p, 'identity_conflict', False)], 'hints': [{'node_id': p.node_id, 'name': p.name, 'reason': p.merge_hint, 'with': p.merge_hint_with, 'device_id': p.device_id} for p in self.registry.all() if getattr(p, 'merge_hint', '')], 'route_rewrites': list(getattr(self, '_identity_rewrites', []) or [])[-32:]}, 'peer_volume_debug': {'ttl_s': PEER_VOLUME_TTL_S, 'keys': sorted(self._peer_volume.keys()), 'last': dict(getattr(self, '_peer_vol_last', {}) or {}), 'series': self._peer_vol_series()}, 'loop_guard': {'origin_id': self.origin_id, 'echo_dropped': int(recv.get('echo_dropped') or 0), 'hop_dropped': int(recv.get('hop_dropped') or 0), 'max_hop': int(recv.get('max_hop') or 0)}, 'listen_ack': dict(self._peer_listen_ack), 'peer_silence_grace_s': PEER_SILENCE_GRACE_S, 'sinks': [engine.describe() for engine in self.sinks.values()], 'multi_out': self.multi_out.stats(), 'sources': self.hub.stats(), 'receiver': recv, 'totals': {'sent_kbps': self.sender.total_kbps(), 'active_senders': len(self.sender.sessions), 'active_sinks': len(self.sinks), 'active_streams': recv.get('active_streams', 0)}, 'discovery': self.beacon.stats() if self.beacon is not None else {}, 'tap': self.tap.stats(), 'log': self.log[-40:], 'last_error': self.last_error, 'captures': self.hub.stats()}


def _opus_state() -> dict[str, Any]:
    """Opus 能不能用。打包后靠这个确认库有没有被带进去。"""
    try:
        from .audio import opus as _opus

        return {"available": bool(_opus.available()), "error": _opus.load_error()}
    except Exception as exc:
        return {"available": False, "error": "%s: %s" % (type(exc).__name__, exc)}

# WARNING: Decompyle incomplete
