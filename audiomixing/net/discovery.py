"""Device discovery: self-contained UDP beacons plus optional manual peers.

Why not mDNS? A pure-stdlib mDNS responder is possible but multicast DNS is
commonly blocked or rate-limited on corporate and guest Wi-Fi, and it cannot
express "which of my devices are allowed to send me audio". A 2-second JSON
beacon on a private group gives us the same UX with none of that fragility, and
`--peer` covers AP-isolated networks where even multicast does not work.

Beacon payload (JSON, <= 1200 bytes):

    {"wl":1,"id":"<uuid>","name":"办公笔记本","platform":"Windows-11",
     "version":"0.1.0","audio_port":47831,"web_port":17800,
     "sources":[{"id":..,"name":"扬声器 (Realtek) [loopback]","detail":"loopback"}],
     "sinks":  [{"id":..,"name":"耳机","detail":"render"}],
     "bt":["小红的手机"],"busy":false,"ctl":1,"disc_port":17830}

`bt` 是我能用**蓝牙**收谁的音（只有名字，没有 id）：手机端点「送声音」时拿它判断
"我这台机器在不在它的蓝牙名单里"，在就先问一句走蓝牙还是 WiFi（2026-10-15）。
老版本读到这个键会忽略。

`ctl:1` + `disc_port` 是**控制面搬家**的协商位（2026-10-15）。这一层信标每 2 秒一发一收、
设计上<b>一直活着</b>；而音频接收端是按需启停的。控制消息（谁请谁收听、共享音量）原来
发到音频端口，对端一停接收器就永远收不到 —— 所以改发到这一层：

    控制消息的外衣 = {"wl":1,"ctl":{……原来 T_STATS 的那份 JSON 正文……}}

收到的判定很简单：`ctl` 是<b>对象</b>就是控制消息，是<b>数字</b>就是能力位。
老版本收到这份外衣会当成"没有 id 的信标"直接丢掉（不会多出一台假设备），
我们对外发包前也先看对端信标里有没有 `ctl:1` —— 没有就照旧走音频端口，
所以新旧混跑不会互相打哑。
"""

from __future__ import annotations

import json
import platform
import socket
import struct
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from ..proto import (
    DISCOVERY_GROUP,
    PORT_DISCOVERY,
    SERVICE_TYPE,
    now_ns,
)

BEACON_INTERVAL_S = 2.0
NODE_TIMEOUT_S = 15.0
# ★ 2026-12-19 用户反馈：v2.52.15「放行完防火墙就出现网络质量下降」。排查发现链路质量
#   （信号评分）依赖信标心跳间隔，而旧逻辑只挡了 gap<=0.05s：同一台电脑从 Wi-Fi + 有线 +
#   VPN/热点多路径各来一份信标（间隔几十到几百毫秒）会被当成心跳样本，断线/休眠后 30 秒
#   回来也会被记成一次"心跳"，把 beat_jitter_ms 拉爆 → 分数直接掉 30。防火墙放行后多路径
#   信标都进来了，表现就是"放行后网络质量下降"。正常心跳周期 2s，只认 0.25~2.5 个周期。
BEACON_BEAT_MIN_S = BEACON_INTERVAL_S * 0.25
BEACON_BEAT_MAX_S = BEACON_INTERVAL_S * 2.5


# ★ 2.73：预设主题强调色对（与 kit.js / Palette.java 同一套）。
#   灯光主/副色若还停留在「另一个预设色」的旧值上，会让手机/电脑的选中按钮颜色
#   与当前主题色不一致（例如主题是橙色、按键却是旧默认蓝紫）——统一按未自定义处理，
#   回落到当前主题强调色。
PRESET_ACCENT_PAIRS = {
    "dark": {
        "blue": ("#38bdf8", "#6366f1"),
        "green": ("#34d399", "#10b981"),
        "purple": ("#a78bfa", "#7c3aed"),
        "orange": ("#fb923c", "#f59e0b"),
    },
    "light": {
        "blue": ("#0284c7", "#4f46e5"),
        "green": ("#059669", "#0d9488"),
        "purple": ("#7c3aed", "#a21caf"),
        "orange": ("#ea580c", "#d97706"),
    },
}


def sanitize_flow_colors(appearance: str, base: str, custom: bool, c1: str, c2: str,
                         flow_c1: str, flow_c2: str) -> tuple[str, str]:
    """把残留的旧预设灯效色清成空（空 = 跟随当前主题强调色）。

    只处理「灯效色恰好等于某一套预设色、但不是当前主题强调色」的情况；
    用户真正自定义的灯效色原样保留。
    """
    f1 = str(flow_c1 or "").strip().lower()
    f2 = str(flow_c2 or "").strip().lower()
    if not f1 or not f2:
        return f1, f2
    mode_pairs = PRESET_ACCENT_PAIRS.get("light" if appearance == "light" else "dark", {})
    if custom and c1:
        cur = (str(c1).strip().lower(), str(c2 or c1).strip().lower())
    else:
        cur = mode_pairs.get(base, mode_pairs.get("blue", ("", "")))
    if (f1, f2) == cur:
        return f1, f2
    all_pairs = {pair for modes in PRESET_ACCENT_PAIRS.values() for pair in modes.values()}
    if (f1, f2) in all_pairs:
        return "", ""
    return f1, f2


def normalize_peer_theme(raw: Any, ts: int | None = None) -> dict[str, Any] | None:
    """★ 2.55：把信标/控制消息里的主题字段规整成配置里存的那套；不合法返回 None。

    电脑之间在同一个域内按 `theme.ts` 选「最后一次修改」的主题跟随，所以这里必须和
    `_beacon_theme()` / `_handle_theme_control()` 用同一套白名单与默认值。
    """
    if not isinstance(raw, dict):
        return None
    appearance = str(raw.get("appearance") or "").strip().lower()
    if appearance not in ("light", "dark"):
        return None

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
    flow = bool(raw.get("flow", True))
    try:
        flow_speed = int(round(float(raw.get("flow_speed", 8))))
    except (TypeError, ValueError):
        flow_speed = 8
    flow_speed = max(2, min(20, flow_speed))
    value = ts if ts is not None else raw.get("ts", 0)
    try:
        theme_ts = int(value or 0)
    except (TypeError, ValueError):
        theme_ts = 0
    flow_c1, flow_c2 = sanitize_flow_colors(appearance, base, custom, c1, c2,
                                            _hex(raw.get("flow_c1")), _hex(raw.get("flow_c2")))
    return {
        "appearance": appearance, "base": base, "custom": custom,
        "c1": c1 if custom else "", "c2": c2 if custom else "",
        "gradient": gradient, "flow": flow, "flow_speed": flow_speed,
        "flow_c1": flow_c1, "flow_c2": flow_c2,
        "ts": theme_ts,
    }


_OPUS_RX_CACHE: bool | None = None


def _opus_decode_ready() -> bool:
    """★ 2.50：本机能不能解**手机发来的 Opus**（libopus 是否加载成功）。

    信标的 `opus_rx` 必须按它如实上报：报 1 却解不了，手机就会把系统声音压成
    Opus 发过来、电脑整包拒收 —— 现场症状是"手机说在送，电脑完全没声音"。
    加载失败一律按 0（手机继续发 PCM16），宁可多占带宽也不能没声音。

    结果缓存：信标每 2 秒发一次，库能不能用在整个进程里不会变；
    不缓存的话，libopus 缺失时每 2 秒都要重新搜一遍 DLL。
    """
    global _OPUS_RX_CACHE
    if _OPUS_RX_CACHE is None:
        try:
            from ..audio.opus import available

            _OPUS_RX_CACHE = bool(available())
        except Exception:
            _OPUS_RX_CACHE = False
    return _OPUS_RX_CACHE
#: 网卡类型（PowerShell）多久在后台重探一次；信标线程只读缓存，绝不同步探测。
IFACE_REFRESH_S = 20.0


# 作者：haop2922（HWHHYN）
def _safe_peer_id(value: Any, max_len: int = 128) -> str:
    text = str(value or "").strip()
    if not text or len(text) > max_len:
        return ""
    for ch in text:
        if ord(ch) < 32 or ch in '<>"\'&\\':
            return ""
    return text
def default_node_id() -> str:
    return str(uuid.uuid4())


def short_id(node_id: str) -> str:
    return node_id.replace("-", "")[:6]


def _norm_name(name: str) -> str:
    """名字归一：折叠连续空白、忽略大小写。

    2026-11-04（第 2/9 条）：同一台手机在重启/改 id 前后会用不同 node_id 上报，
    但显示名完全一样；判断"是不是同一台"时不能因为多一个尾随空格就当成两台。
    """
    return " ".join(str(name or "").split()).casefold()


def _as_int(value: Any, default: int = 0) -> int:
    """信标字段来自局域网 UDP 的 JSON，任何形状都可能出现：转不成整数就回落默认值。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_list(value: Any) -> list[Any]:
    """只接受真正的列表；数字/字符串/对象一律当空表（绝不抛 TypeError 拖垮监听线程）。"""
    return list(value) if isinstance(value, list) else []


def address_rank(host: str, local_ips: set[str] | None = None,
                 link_types: dict[str, str] | None = None,
                 preference: str = "auto") -> tuple[int, int, int]:
    """How good a peer address is; **lower is better**.

    A machine with a VPN overlay (Radmin, Hamachi, ZeroTier, Tailscale) is heard
    on two addresses at once, and both beacons arrive every couple of seconds.
    Picking "whichever arrived last" makes the audio path alternate between a
    direct LAN hop and a tunnel, which shows up as latency that randomly doubles.

    ★ 2.46.4：同一台设备同时有 Wi-Fi 和有线（网线 / USB 网络共享）时，
    也必须稳定选**有线**那条。`link_types` 是本机 IP -> wired/wireless/virtual，
    对端地址和哪块本机网卡同 /24，就按那块网卡的链路类型打分。
    """
    if not host:
        return (9, 9, 9)
    host = host.strip()
    same_subnet = 1
    ips = local_ips if local_ips else set()
    prefix = ""
    if host.count(".") == 3:
        prefix = host.rsplit(".", 1)[0] + "."
        if any(ip.startswith(prefix) for ip in ips if ip.count(".") == 3 and not ip.startswith("127.")):
            same_subnet = 0
    link = 3
    pref = str(preference or "auto").strip().lower()
    if pref == "wireless":
        order = {"wireless": 0, "usb": 1, "wired": 2}
    else:
        order = {"usb": 0, "wired": 1, "wireless": 2}
    if prefix:
        for ip, kind in (link_types or {}).items():
            if not ip.startswith(prefix):
                continue
            link = order.get(str(kind or "").lower(), 3)
            break
    return (0 if is_lan_address(host) else 1, same_subnet, link)


@dataclass
class PeerEndpoints:
    node_id: str
    name: str
    host: str
    audio_port: int
    web_port: int
    platform: str = ""
    version: str = ""
    sources: list[dict[str, Any]] = field(default_factory=list)
    sinks: list[dict[str, Any]] = field(default_factory=list)
    # 这台设备能通过**蓝牙**接收哪些设备的声音（名字列表，见 build_beacon 的 bt）。
    # 手机端"点送声音时先问蓝牙还是 WiFi"就靠这一条：自己的名字在名单里 = 它跟这台
    # 电脑已经配过对，蓝牙那条路是通的（2026-10-15 用户要求）。
    bt_devices: list[str] = field(default_factory=list)
    # ★ 控制面协商位（2026-10-15）：对端信标里 `ctl:1` = 它能收"控制消息走发现层"。
    #   只有它支持，我们才把 T_STATS 改发到它的发现端口；否则照旧发音频端口（向后兼容）。
    ctl: bool = False
    # ★ 「智连」协商位（2026-11-01）：对端信标里 `smart:1` = 它收到 want_listen 时，
    #   由**它自己**的「智连」开关决定要不要自动收听。只有它支持，我们才无条件把请求
    #   发过去（请求 ≠ 命令，接收方自己决定）；旧版本没这个键 → 维持旧做法：
    #   只有本机也开了「智连」才发，免得旧版本收到就替自己打开收听。
    smart: bool = False
    # 对端发现端口的实际端口（信标里的 disc_port）。0 / 缺失 = 按默认 17830 处理。
    disc_port: int = 0
    # ★ 2026-12-19：更新分发口（手机端自带的 APK HTTP 服务端口；电脑端 = web_port）。
    #   手机↔手机 / 手机↔电脑 之间互传安装包时用它，不再借 web_port。
    update_port: int = 0
    # ★ 2026-12-19：电脑信标里内嵌的「手机安装包版本」（__phone_version__）。
    #   手机据此判断「这台电脑装着比我新的 APK，可自动下载」，不需要先请求网页。
    phone_version: str = ""
    # ★ 2.54：「域」模式（原私域）。
    #   zone_on=域总开关（关闭=完全隐身：不能被加入、不出现在任何域的列表/标记里）；
    #   zone_mode="public" 公域（所有打开域的设备自动声音互通）/ "private" 私域（服务端协商专用端口）；
    #   zone_state: 1=激活（耳机全双工）/ 2=出声（扬声器外放）；
    #   zone_server=1 表示这台设备承担私域服务端；zone_master=私域成员所属服务端 node_id
    #   （公域/服务端自己为空）。私域专用端口不写进信标，只由服务端经控制面私下协商。
    zone_on: bool = False
    zone_mode: str = ""
    zone_state: int = 0
    zone_mic: bool = False
    zone_server: bool = False
    zone_master: str = ""
    # ★ 2.54.3：这台设备自己的「域音量」(0~2，默认 1)；所有域内设备共用同一个值。
    zone_vol: float = 1.0
    zone_vol_known: bool = False
    # ★ 2.55：对端信标里的主题（电脑之间在同一个域内跟随最后一次修改的主题）。
    theme: dict[str, Any] = field(default_factory=dict)
    theme_seen: bool = False
    theme_ts: int = 0
    # ★ 2.42.2：广播专用接收端口（信标里的 broadcast_port）。0 / 缺失 = 老版本，
    #   它把广播和点对点混在 audio_port 上；本版不再向这种对端发广播。
    broadcast_port: int = 0
    # ★ 2.42.3：对端声明的性能预算档位（空/缺失 = 老版本，按「均衡」处理）。
    quality: str = ""
    # ★ 2.31.1（#3）：对端能解 Opus（手机 2.31.1+ 信标里的 opus:1）。
    #   只有它为真才允许向 Android 目标发 Opus；老手机仍强制 PCM16。
    opus: bool = False
    first_seen: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    manual: bool = False
    local: bool = False
    # ★ 2026-11-04（B 第一阶段身份层）：设备身份与链路。
    #
    # 为什么不能再拿 node_id / IP / MAC 当主键：真机实测「手机一边蓝牙出、一边
    # WiFi 收」时，同一台手机的两条链路被当成两台设备，路由表里两个节点互相指向，
    # 声音绕成圈。现在由设备**自己生成、持久化、可备份**的 `device_id` 当主键，
    # 同一 deviceId 的多条链路（WiFi / 蓝牙 / 其它）合并成一个节点。
    #
    # `alias_ids` 是"以前用过的旧身份"（旧 node_id、manual:IP……），只用于解析路由，
    # **绝不自动合并** —— 合并错了比双节点更糟，所以辅助证据只做提示，最终要人点头。
    device_id: str = ""
    # 每次安装生成；用于发现"换机把旧配置搬过来导致两台真机共用同一个 deviceId"。
    # 同一个 deviceId 但 instanceId 不同 = 两条真机，必须分开显示，不能合并。
    instance_id: str = ""
    alias_ids: list[str] = field(default_factory=list)
    hosts: list[str] = field(default_factory=list)
    # ★ 扩展段（originId/hop）协商位：对端信标 `ext:1` = 它能安全解析多出来的 8 字节。
    #   只有它为真时我们才发扩展段；否则发老包（老端一个字节都不变）。
    ext: bool = False
    # 辅助证据（只提示、不自动合并）：对端观测到的蓝牙 MAC / AP 标识。
    observed_bt_mac: str = ""
    # ★ 2026-11-04（第 9 条）：手机自报的蓝牙名。同一台手机的 WiFi 链路与蓝牙链路
    #   会以两个 node_id 出现；蓝牙名与显示名一致时，关系图/合并不必只靠 MAC。
    observed_bt_name: str = ""
    observed_ap: str = ""
    # ★ 2026-11-06（Q2）：对端信标里自报的送声状态（`send_mode`/`broadcast`）。
    #   为什么不能只靠控制消息：控制消息可能只发给"它正在送的目标"，而点对点/广播
    #   切换的那一瞬间本机可能还拿着上一轮的声明。信标每 ~2 秒一发、面向全网，是
    #   "它现在到底在广播还是在点对点"最稳的证据；`send_state_at` 是收到它的时刻
    #   （墙钟），引擎按 PEER_TARGETED_TTL_S 判新鲜度。
    send_mode: int = 0
    broadcast: bool = False
    send_state_at: float = 0.0
    # 同一 deviceId 但 instanceId 冲突 → 疑似"换机搬配置"，面板要给人确认入口。
    identity_conflict: bool = False
    # 辅助证据命中的提示（"疑似同一台设备"）。空 = 没有提示。
    # `merge_hint_with` 是对端 node_id：面板拿它做"是否合并？"的 keep/drop。
    merge_hint: str = ""
    merge_hint_with: str = ""
    # Quality of the address currently in `host`. Kept out of to_json(): it is an
    # internal tie-breaker, not something the control panel needs to render.
    host_rank: tuple[int, ...] | None = None
    # ★ 心跳记录（2026-10-16 用户：「虽然二者没有收发声音，但是设备间信号应当存在」）：
    #   每收到一次它的信标就记一个间隔。为什么需要它 —— 手机端**不回 PING/PONG**
    #   （面板上"测连通"那句提示就是这么写的），所以对手机拿不到往返时延；能反映
    #   "这条链路好不好"的只剩信标节奏（本该每 ~2 秒一次，越拖越不稳就越差）。
    #   只留最近 8 个间隔，够算中位数又不至于把很久以前的抖动一直挂在身上。
    _beats: list[float] = field(default_factory=list)
    # 上一次被采纳的"真实心跳"时间；重复信标（其它网卡/多路径）只刷新 last_seen，
    # 不推进它，避免把下一拍间隔算短。
    _beat_last: float = 0.0

    @property
    def age_s(self) -> float:
        return time.time() - self.last_seen

    @property
    def online(self) -> bool:
        return self.manual or self.age_s < NODE_TIMEOUT_S

    @property
    def beat_ms(self) -> float | None:
        """信标心跳的中位间隔（毫秒）；样本少于 3 次返回 None（不够说明什么）。"""
        if len(self._beats) < 3:
            return None
        ordered = sorted(self._beats)
        return ordered[len(ordered) // 2] * 1000.0

    @property
    def beat_jitter_ms(self) -> float | None:
        """心跳间隔相对中位数的最大偏离（毫秒）：越接近 0 越稳。样本不足返回 None。"""
        if len(self._beats) < 3:
            return None
        ordered = sorted(self._beats)
        return round((ordered[-1] - ordered[len(ordered) // 2]) * 1000.0, 1)

    def to_json(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "short_id": short_id(self.node_id),
            "name": self.name,
            "host": self.host,
            "audio_port": self.audio_port,
            "broadcast_port": self.broadcast_port,
            # ★ 2.42.3：对端档位（面板据此显示协商结果）。
            "quality": self.quality,
            # ★ 2.31.1（#3）：对端能否解 Opus（面板/诊断可显示）。
            "opus": self.opus,
            "web_port": self.web_port,
            "platform": self.platform,
            "version": self.version,
            "sources": self.sources,
            "sinks": self.sinks,
            "bt": self.bt_devices,
            # 控制面能力：面板/诊断据此说明"控制消息走的是哪条路"。
            "ctl": self.ctl,
            # 「智连」协商位：面板不显示，引擎据此决定要不要发 want_listen。
            "smart": self.smart,
            "disc_port": self.disc_port,
            # ★ 身份层（2026-11-04）：主键 device_id 与旧身份别名、链路列表、扩展能力。
            #   `aliases` 给面板做"旧 ID 已降级"的说明；路由解析用 registry.resolve。
            "device_id": self.device_id,
            "instance_id": self.instance_id,
            "alias_ids": list(self.alias_ids),
            "hosts": list(self.hosts),
            "ext": self.ext,
            "identity_conflict": self.identity_conflict,
            "merge_hint": self.merge_hint,
            "merge_hint_with": self.merge_hint_with,
            "observed_bt_mac": self.observed_bt_mac,
            "observed_bt_name": self.observed_bt_name,
            "observed_ap": self.observed_ap,
            "send_mode": self.send_mode,
            "broadcast": self.broadcast,
            "zone_on": self.zone_on,
            "zone_mode": self.zone_mode,
            "zone_state": self.zone_state,
            "zone_mic": self.zone_mic,
            "zone_server": self.zone_server,
            "zone_master": self.zone_master,
            "zone_vol": round(max(0.0, min(2.0, float(self.zone_vol))), 3),
            "zone_vol_known": bool(self.zone_vol_known),
            "age_s": round(self.age_s, 1),
            # 心跳节奏：「设备间信号」在没有音频流时就是靠它算的（见 engine.signals_state）。
            "beat_ms": (round(self.beat_ms, 1) if self.beat_ms is not None else None),
            "beat_jitter_ms": self.beat_jitter_ms,
            "online": self.online,
            "manual": self.manual,
            "local": self.local,
        }


class DiscoveryRegistry:
    """Thread-safe view of every Audio Mixing node heard on the LAN."""

    def __init__(self, node_id: str, local_ips: set[str] | None = None) -> None:
        self.node_id = node_id
        self._peers: dict[str, PeerEndpoints] = {}
        self._lock = threading.Lock()
        self._local_ips: set[str] = set(local_ips or ())
        # ★ 2.46.4：本机 IP -> wired / wireless / virtual / other；以及链路偏好。
        #   对端同时有 Wi-Fi 和有线地址时，用它稳定选有线（或 Wi-Fi）。
        self._link_types: dict[str, str] = {}
        self.link_preference = "auto"
        # ★ 2026-11-03：这台机器**这台进程里见过一次**的身份（id / 名字 / 地址 / 短 id）。
        #   它和 `_peers` 是两件事：`_peers` 会被 `prune()` 清掉（界面上不再出现幽灵设备），
        #   而"见过"必须留下来 —— 否则一条指向"关机了的真设备"的路由会在清理之后
        #   被 `_route_is_orphan()` 当成"从没见过的假设备"删掉（用户要求不能误删真设备）。
        self._ever: set[str] = set()

    def set_local_ips(self, local_ips: set[str],
                      link_types: dict[str, str] | None = None) -> None:
        """Tell the registry which addresses belong to this machine.

        Used to rank peer addresses: an address on one of our own subnets is a
        direct LAN path and always beats one that only arrives over a VPN.
        ★ 2.46.4：`link_types` 让"有线地址"压过"Wi-Fi 地址"，不在两条路之间跳。
        """
        self._local_ips = set(local_ips or ())
        if link_types is not None:
            self._link_types = dict(link_types or {})

    def set_link_preference(self, preference: str) -> str:
        """auto / wired / wireless。改完清空 rank，让下一轮信标按新偏好重排。"""
        pref = str(preference or "auto").strip().lower()
        if pref not in ("auto", "wired", "wireless"):
            pref = "auto"
        self.link_preference = pref
        with self._lock:
            for peer in self._peers.values():
                peer.host_rank = None
        return pref

    def update(self, payload: dict[str, Any], host: str, *, local: bool = False, manual: bool = False) -> PeerEndpoints | None:
        pid = str(payload.get("id") or "")
        # ★ 2.59.24（审查第 1 条）：发现层也不接受可疑设备 ID（控制字符/HTML/引号/超长），
        #   与面板端转义双保险；名字仍允许任意文本，但渲染时一律转义。
        if not pid or pid == self.node_id or not _safe_peer_id(pid):
            return None
        # ★ 身份层：设备自报的稳定 device_id / 每次安装的 instance_id。
        #   老端没有这两个键 → 空串，退回"按 node_id 当主键"的老路径（向后兼容）。
        did = _safe_peer_id(payload.get("device_id") or payload.get("deviceId") or "")
        iid = _safe_peer_id(payload.get("instance_id") or payload.get("instanceId") or "")
        rank = address_rank(host, self._local_ips, self._link_types, self.link_preference)
        with self._lock:
            # 同一 deviceId 但 instanceId 不同 = 两台真机搬了同一份配置。
            # 绝不合并；分开放，并把 identity_conflict 标出来让人确认。
            conflict = False
            by_did = self._peers.get(did) if did else None
            if by_did is not None and by_did.instance_id and iid:
                conflict = by_did.instance_id != iid
            lookup = ("%s@%s" % (did, iid)) if conflict else (did or pid)
            peer = self._peers.get(lookup)
            if peer is None and not conflict:
                # 老记录可能是按 node_id 存的（升级前 / 老端）：并到 deviceId 主键下。
                old = self._peers.pop(pid, None) if did else None
                peer = old
                if old is not None:
                    old.device_id = did
                    if pid != old.node_id:
                        self._add_alias(old, pid)
                    self._peers[did] = old
            if peer is None:
                peer = PeerEndpoints(
                    node_id=pid,
                    name=str(payload.get("name") or short_id(pid)),
                    host=host,
                    audio_port=_as_int(payload.get("audio_port") or 0),
                    web_port=_as_int(payload.get("web_port") or 0),
                    broadcast_port=_as_int(payload.get("broadcast_port") or 0),
                    quality=str(payload.get("quality") or ""),
                    opus=bool(payload.get("opus")),
                    platform=str(payload.get("platform") or ""),
                    version=str(payload.get("version") or ""),
                    manual=manual,
                    local=local,
                    host_rank=rank,
                )
                self._peers[lookup] = peer
            elif pid != peer.node_id:
                # 同一台设备的另一条链路：合并进同一个节点，旧 id 只做别名解析。
                self._add_alias(peer, pid)
            if did:
                peer.device_id = did
            if iid:
                peer.instance_id = iid
            peer.identity_conflict = conflict or peer.identity_conflict
            if conflict:
                # 冲突时旧设备也要标出来（面板两边都提示，不能只标新来的）。
                if by_did is not None:
                    by_did.identity_conflict = True
            # Keep the best address we have heard for this node. A machine on a VPN
            # overlay beacons over *both* the physical LAN and the overlay, so a
            # plain "last packet wins" makes the audio path flap between them; the
            # overlay is slower and jitterier, so it must not win.
            if peer.host_rank is None or rank <= peer.host_rank:
                peer.host = host or peer.host
                peer.host_rank = rank
            peer.name = str(payload.get("name") or peer.name)
            peer.audio_port = _as_int(payload.get("audio_port") or peer.audio_port, peer.audio_port)
            peer.web_port = _as_int(payload.get("web_port") or peer.web_port, peer.web_port)
            if payload.get("broadcast_port"):
                peer.broadcast_port = _as_int(payload.get("broadcast_port") or 0)
            # ★ 2.42.3：对端档位。老版本没有这个键 → 保持空串（引擎按「均衡」协商）。
            if "quality" in payload:
                peer.quality = str(payload.get("quality") or "")
            peer.platform = str(payload.get("platform") or peer.platform)
            peer.version = str(payload.get("version") or peer.version)
            peer.sources = _as_list(payload.get("sources"))
            peer.sinks = _as_list(payload.get("sinks"))
            # 同一台设备的每条链路都留在 hosts 里（面板显示"WiFi/其它链路 N 条"）；
            # 真正走音频的仍是排过序的 peer.host。
            self._add_host(peer, host)
            # ★ 扩展段协商位：老端没有 ext 键 → False，于是继续发老包（向后兼容）。
            try:
                peer.ext = int(payload.get("ext") or 0) == 1
            except (TypeError, ValueError):
                peer.ext = False
            # 辅助证据：只存下来做"疑似同一台设备"的提示，**绝不据此自动合并**。
            peer.observed_bt_mac = str(payload.get("bt_mac") or "").strip().lower()
            peer.observed_bt_name = str(payload.get("bt_name") or "").strip()
            peer.observed_ap = str(payload.get("ap") or payload.get("ap_bssid") or "").strip().lower()
            # ★ 2026-11-06（Q2）：只在对端**真的带了**这个键时才更新 —— 老手机不发
            #   这两个键，不能把"没声明"当成"没在广播"，否则又会退回"能听见但被拒"。
            raw_mode = payload.get("send_mode", None)
            if raw_mode is not None:
                try:
                    peer.send_mode = max(0, min(2, int(raw_mode)))
                    raw_b = payload.get("broadcast")
                    if isinstance(raw_b, bool):
                        peer.broadcast = raw_b
                    else:
                        peer.broadcast = str(raw_b or "").strip().lower() in (
                            "1", "true", "yes", "on")
                    peer.send_state_at = time.time()
                except (TypeError, ValueError):
                    pass
            # 老版本没有这个字段 → 解析成空表（不是 None），手机端照旧走 WiFi。
            peer.bt_devices = [str(x) for x in _as_list(payload.get("bt")) if str(x or "").strip()]
            # ★ 控制面协商位：老版本没有这个键 → False，于是照旧发音频端口（向后兼容）。
            #   只认"真的是 1"，解析不出来就当不支持（宁可多发一份到音频端口，也不能
            #   因为一个看不懂的字段就把控制消息整条丢掉）。
            try:
                peer.ctl = int(payload.get("ctl") or 0) == 1
            except (TypeError, ValueError):
                peer.ctl = False
            # ★ 老版本没有 smart 键 → False（继续按旧的保守口径发请求）。
            try:
                peer.smart = int(payload.get("smart") or 0) == 1
            except (TypeError, ValueError):
                peer.smart = False
            try:
                disc_port = int(payload.get("disc_port") or 0)
            except (TypeError, ValueError):
                disc_port = 0
            if disc_port > 0:
                peer.disc_port = disc_port
            try:
                up_port = int(payload.get("update_port") or 0)
            except (TypeError, ValueError):
                up_port = 0
            if up_port > 0:
                peer.update_port = up_port
            if "phone_version" in payload:
                peer.phone_version = str(payload.get("phone_version") or "")
            # ★ 2.54：老版本没有 zone_on / zone_mode → 视为「没有打开域」（不参与、不标记）。
            if "zone_on" in payload:
                zon = payload.get("zone_on")
                peer.zone_on = (zon if isinstance(zon, bool)
                                else str(zon or "").strip().lower() in ("1", "true", "yes", "on"))
            if "zone_mode" in payload:
                zmode = str(payload.get("zone_mode") or "").strip().lower()
                peer.zone_mode = zmode if zmode in ("public", "private") else ""
            if "zone_state" in payload:
                try:
                    zs = int(payload.get("zone_state") or 0)
                except (TypeError, ValueError):
                    zs = 0
                peer.zone_state = max(0, min(2, zs))
            if "zone_mic" in payload:
                zm = payload.get("zone_mic")
                peer.zone_mic = (zm if isinstance(zm, bool)
                                 else str(zm or "").strip().lower() in ("1", "true", "yes", "on"))
            if "zone_server" in payload:
                zsrv = payload.get("zone_server")
                peer.zone_server = (zsrv if isinstance(zsrv, bool)
                                    else str(zsrv or "").strip().lower() in ("1", "true", "yes", "on"))
            if "zone_master" in payload:
                peer.zone_master = str(payload.get("zone_master") or "").strip()
            if "zone_vol" in payload:
                try:
                    zv = float(payload.get("zone_vol"))
                except (TypeError, ValueError):
                    zv = 1.0
                if zv == zv:
                    peer.zone_vol = round(max(0.0, min(2.0, zv)), 3)
                    peer.zone_vol_known = True
            # ★ 2.55：对端电脑信标里的主题（带 ts）；手机端信标不带 theme，不影响。
            if isinstance(payload.get("theme"), dict):
                norm_theme = normalize_peer_theme(payload.get("theme"))
                if norm_theme is not None:
                    peer.theme = norm_theme
                    peer.theme_ts = int(norm_theme.get("ts") or 0)
                    peer.theme_seen = True
            if local:
                peer.local = True
            if manual:
                peer.manual = True
            # ★ 记录信标间隔（"设备间信号"在没有音频流时靠它）：太短（同一个节点从
            #   LAN 和 VPN 两次地址各来一份）和太久（中间断了一大截）都不算有效样本，
            #   否则中位数会被这两种情况带歪。
            # ★ 2026-12-19：用独立的 _beat_last 推进心跳时钟 —— 重复信标只刷新
            #   last_seen，不推进 _beat_last；超过 2.5 个周期视为断过线，清空旧样本。
            now = time.time()
            if not peer._beat_last:
                peer._beat_last = now
            else:
                gap = now - peer._beat_last
                if gap >= BEACON_BEAT_MAX_S:
                    peer._beats.clear()
                    peer._beat_last = now
                elif gap >= BEACON_BEAT_MIN_S:
                    peer._beats.append(gap)
                    del peer._beats[:-8]
                    peer._beat_last = now
            peer.last_seen = now
            self._merge_same_host_duplicates(peer)
            self._note_merge_hints(peer)
            self._remember(peer)
            return peer

    # -- 身份层内部工具（调用方已持锁） -----------------------------------
    def _add_alias(self, peer: PeerEndpoints, token: str) -> None:
        text = str(token or "").strip()
        if text and text != peer.node_id and text not in peer.alias_ids:
            peer.alias_ids.append(text)
            # 别名不参与显示，但必须让"这身份见过"留下来，路由清理不能误删。
            self._ever.add(text.lower())

    def _add_host(self, peer: PeerEndpoints, host: str) -> None:
        text = str(host or "").strip()
        if not text:
            return
        if text not in peer.hosts:
            peer.hosts.append(text)
            del peer.hosts[:-8]

    def _merge_same_host_duplicates(self, peer: PeerEndpoints) -> None:
        """同一 IP 的重复记录并成一条。调用方已持锁。

        2026-11-04（第 2 条真机现象）：同一台手机重启后换了 node_id，旧记录还留着，
        面板就画出两张卡（一张挂着"XX 秒没有消息"的红字）。这里只用**强证据**合并：
        `host` 相同 + 名字归一后相同（platform 两边都有时也要相同）。

        第二种现场（同一台手机换身份后名字也变了，`机型A-xxxx` / `机型A-yyyy`）：
        同一 IP 上**旧的那条已经超时**，且两条名字的机型前缀相同 —— 才并。
        「旧的已超时」是必要条件：两台真机不可能同时占用同一个 IP；而 DHCP 复用
        到同型号的另一台手机时，机型前缀相同也只会在旧记录超时后才命中。

        蓝牙 MAC / 同一 AP 这类弱证据仍然只做提示，不在这里合并 —— **宁可多一张卡，
        也不能把两台真机并成一台**。manual（用户明确添加）不参与；`identity_conflict`
        （同 deviceId 不同 instanceId = 两台真机搬了配置）也不参与。
        """
        host = str(peer.host or "").strip()
        name = _norm_name(peer.name)
        if not host or not name:
            return
        platform = str(peer.platform or "").strip().lower()
        for key, other in list(self._peers.items()):
            if other is peer or other.manual or other.local != peer.local:
                continue
            if other.identity_conflict or peer.identity_conflict:
                continue
            if str(other.host or "").strip() != host:
                continue
            other_platform = str(other.platform or "").strip().lower()
            if platform and other_platform and platform != other_platform:
                continue
            same_name = _norm_name(other.name) == name
            if not same_name:
                # 名字必须"同一机型前缀"（`机型A-xxxx` / `机型A-yyyy` → `机型a`），
                # 且旧记录真的已经超时。两条都新鲜、名字又不同 → 绝不合并。
                if not self._same_name_family(peer.name, other.name):
                    continue
                if float(other.age_s) < NODE_TIMEOUT_S:
                    continue
            # 并进**刚刚更新过的**那条（它的 last_seen / host_rank 才是最新的）。
            self._add_alias(peer, other.node_id)
            if other.device_id:
                self._add_alias(peer, other.device_id)
            for alias in other.alias_ids:
                self._add_alias(peer, alias)
            for other_host in other.hosts:
                self._add_host(peer, other_host)
            if not peer.observed_bt_mac:
                peer.observed_bt_mac = other.observed_bt_mac
            if not peer.observed_bt_name:
                peer.observed_bt_name = other.observed_bt_name
            self._peers.pop(key, None)

    def _same_name_family(self, a: str, b: str) -> bool:
        """两个显示名是不是"同一机型、不同短 id"（`机型A-xxxx` vs `机型A-yyyy`）。"""
        first, second = _norm_name(a), _norm_name(b)
        if not first or not second or "-" not in first or "-" not in second:
            return False
        return first.rsplit("-", 1)[0] == second.rsplit("-", 1)[0]

    def _note_merge_hints(self, peer: PeerEndpoints) -> None:
        """辅助证据只提示、不合并。

        判据刻意很窄：两条记录都报了对端观测到的**同一个蓝牙 MAC**，并且在同一 AP。
        "同一 AP"单独出现没有意义（整间办公室都在同一个 AP），绝不能拿它合并。
        命中时只写 merge_hint，面板弹出"疑似同一台设备，是否合并？"，由人决定。
        """
        if not peer.observed_bt_mac:
            return
        for other in self._peers.values():
            if other is peer or not other.observed_bt_mac:
                continue
            if other.observed_bt_mac != peer.observed_bt_mac:
                continue
            same_ap = bool(peer.observed_ap and other.observed_ap and peer.observed_ap == other.observed_ap)
            if same_ap:
                peer.merge_hint = "同一蓝牙 MAC + 同一 AP"
                other.merge_hint = peer.merge_hint
                peer.merge_hint_with = other.node_id
                other.merge_hint_with = peer.node_id

    def _remember(self, peer: PeerEndpoints) -> None:
        """记下这台设备用过的每一个可写进路由的标识。调用方已持有 `_lock`。"""
        for token in (peer.node_id, short_id(peer.node_id), peer.name, peer.host,
                      peer.device_id, *peer.alias_ids, *peer.hosts):
            text = str(token or "").strip().lower()
            if text:
                self._ever.add(text)

    def ever_seen(self, selector: str) -> bool:
        """这台机器这台进程里有没有见过这个 id / 名字 / 地址（不管现在在不在线）。"""
        text = str(selector or "").strip().lower()
        if not text:
            return False
        with self._lock:
            return text in self._ever

    def prune(self, ttl_s: float = 60.0) -> list[str]:
        """清掉超过 `ttl_s` 没有音讯的自动发现设备，返回被清掉的 node_id 列表。

        ★ 2026-11-03 用户（图1）：`xxxxxxxx-xxxx-…` 这类"不在线 / 不可达"的
        历史节点一直留在设备图和列表里。根因是 `_peers` 只增不减：
        手机重装/改 id 之后旧身份永远在表里，界面就一直画着它。
        这里按"最后一次信标"淘汰；**手动添加的设备不删**（那是用户明确要求的），
        "见过"另存在 `_ever` 里，所以路由清理逻辑不会因此误删真设备。
        """
        now = time.time()
        removed: list[str] = []
        with self._lock:
            for pid, peer in list(self._peers.items()):
                if peer.manual:
                    continue
                if now - float(peer.last_seen or 0.0) > ttl_s:
                    self._peers.pop(pid, None)
                    removed.append(pid)
        return removed

    def get(self, node_id: str) -> PeerEndpoints | None:
        """按 node_id / device_id / 旧别名取记录。

        ★ 2026-11-04：主键改成 deviceId 之后，引擎里大量 `registry.get(node_id)`
        还会拿对端自报的 node_id 来查；直接 `_peers.get()` 会全部查空。这里先查
        主键，再按 node_id / alias_ids 扫一遍，保证老调用点一行都不用改。
        """
        if not node_id:
            return None
        with self._lock:
            peer = self._peers.get(node_id)
            if peer is not None:
                return peer
            low = str(node_id).lower()
            for candidate in self._peers.values():
                if candidate.node_id.lower() == low or candidate.device_id.lower() == low:
                    return candidate
                if any(alias.lower() == low for alias in candidate.alias_ids):
                    return candidate
        return None

    def resolve(self, selector: str) -> PeerEndpoints | None:
        """Resolve a node by full id, id prefix, short id, name, or host."""
        if not selector:
            return None
        with self._lock:
            if selector in self._peers:
                return self._peers[selector]
            low = selector.lower()
            for peer in self._peers.values():
                if (short_id(peer.node_id) == low or peer.name.lower() == low
                        or peer.device_id.lower() == low
                        or any(alias.lower() == low for alias in peer.alias_ids)):
                    return peer
            for peer in self._peers.values():
                if peer.node_id.lower().startswith(low) or peer.device_id.lower().startswith(low):
                    return peer
            for peer in self._peers.values():
                if low in peer.name.lower() or low in peer.host:
                    return peer
            # ★ 2026-12-26：按多链路地址（USB/有线/Wi-Fi）也能解析到同一台设备。
            for peer in self._peers.values():
                for h in peer.hosts:
                    if str(h or '').strip().lower() == low:
                        return peer
        return None

    def merge_identity(self, keep: str, drop: str) -> dict[str, Any]:
        """人工确认后把两条记录并成一个节点（**只有人点了才会走到这里**）。

        保留 `keep` 的主身份；`drop` 的 node_id / device_id / 旧别名 / 所有链路地址
        全部降级成 keep 的 aliasIds / hosts，然后删掉 drop 这条重复记录。
        返回合并后的快照，给面板回显"并成了哪一台、还剩几条链路"。
        """
        with self._lock:
            kept = self._peers.get(keep) or self.resolve_locked(keep)
            old = self._peers.get(drop) or self.resolve_locked(drop)
            if kept is None or old is None or kept is old:
                return {"ok": False, "reason": "找不到要合并的设备"}
            self._add_alias(kept, old.node_id)
            if old.device_id:
                self._add_alias(kept, old.device_id)
            for alias in old.alias_ids:
                self._add_alias(kept, alias)
            for host in old.hosts:
                self._add_host(kept, host)
            self._add_host(kept, old.host)
            for key, value in list(self._peers.items()):
                if value is old:
                    self._peers.pop(key, None)
            self._remember(kept)
            return {"ok": True, "peer": kept.to_json()}

    def split_identity(self, keep: str, drop_ids: list[str]) -> dict[str, Any]:
        """★ v2.27（用户第 6 条）：把人工合并过的一台设备拆开。

        只撤销"别名归并"这一层；如果被拆掉的那条真的是独立设备，它的信标下一轮就会
        重新登记成一张独立卡片。路由一条都不删。
        """
        with self._lock:
            kept = self._peers.get(keep) or self.resolve_locked(keep)
            if kept is None:
                return {"ok": False, "reason": "找不到保留的设备"}
            wanted = {str(x or '').strip().lower() for x in drop_ids if str(x or '').strip()}
            kept.alias_ids = [a for a in kept.alias_ids if a.lower() not in wanted]
            self._remember(kept)
            return {"ok": True, "peer": kept.to_json()}

    def resolve_locked(self, selector: str) -> PeerEndpoints | None:
        """`merge_identity` 内部用：已经持锁，不能再调会二次加锁的 resolve。"""
        low = str(selector or "").strip().lower()
        for peer in self._peers.values():
            if (peer.node_id.lower() == low or peer.device_id.lower() == low
                    or peer.name.lower() == low or peer.host == selector
                    or any(str(h or '').strip().lower() == low for h in peer.hosts)
                    or any(alias.lower() == low for alias in peer.alias_ids)):
                return peer
        return None

    def all(self, include_local: bool = True) -> list[PeerEndpoints]:
        with self._lock:
            peers = list(self._peers.values())
        if not include_local:
            peers = [p for p in peers if not p.local]
        peers.sort(key=lambda p: (not p.online, p.name.lower()))
        return peers

    def online(self, include_local: bool = False) -> list[PeerEndpoints]:
        return [p for p in self.all(include_local=include_local) if p.online]

    def register_identity(self, node_id: str, host: str, audio_port: int = 0,
                          web_port: int = 0, name: str = "") -> PeerEndpoints | None:
        """用对端自己报的身份登记它。

        手动添加设备只能填 IP，registry 里那条记录的 node_id 是 "manual:IP"，
        和路由里写的真实节点 ID 对不上，于是即使知道地址也发不出去。
        这里用对端 /api/status 里报的真实 ID 覆盖掉，写清楚主机和端口，
        对端就能被路由正确匹配到。

        这条路完全走"我们主动连对端"，不需要对端开放任何入站，所以
        防火墙挡入站的那台机器也能用它加入。
        """
        host = str(host or "").strip()
        if not host:
            return None
        real = str(node_id or "").strip() or ("manual:" + host)
        with self._lock:
            # 主键是 deviceId 时，real 只是 node_id：必须走别名查找，否则会多出一台假设备。
            peer = self._peers.get(real) or self.resolve_locked(real)
            if peer is None:
                peer = PeerEndpoints(
                    node_id=real,
                    name=str(name or host),
                    host=host,
                    audio_port=int(audio_port or 0) or 47831,
                    web_port=int(web_port or 0),
                    manual=True,
                    host_rank=(-1, -1),
                )
                self._peers[real] = peer
            else:
                peer.host = host
                if audio_port:
                    peer.audio_port = int(audio_port)
                if web_port:
                    peer.web_port = int(web_port)
                if name:
                    peer.name = str(name)
                peer.manual = True
            self._remember(peer)
            return peer



    def add_manual(self, host: str, audio_port: int = 0, name: str = "") -> PeerEndpoints:
        """Register a node we cannot hear beacons from (AP isolation, routing)."""
        pid = "manual:" + host
        with self._lock:
            peer = self._peers.get(pid)
            if peer is None:
                peer = PeerEndpoints(
                    node_id=pid,
                    name=name or host,
                    host=host,
                    audio_port=audio_port or 47831,
                    web_port=0,
                    manual=True,
                    host_rank=(-1, -1),  # the user asked for this one explicitly
                )
                self._peers[pid] = peer
            peer.last_seen = time.time()
            self._remember(peer)
            return peer

    def remove(self, node_id: str) -> bool:
        with self._lock:
            if self._peers.pop(node_id, None) is not None:
                return True
            peer = self.resolve_locked(node_id)
            if peer is None:
                return False
            for key, value in list(self._peers.items()):
                if value is peer:
                    self._peers.pop(key, None)
            return True

    def snapshot(self) -> list[dict[str, Any]]:
        return [p.to_json() for p in self.all()]


# ★ 2.54.28：原生网卡/地址枚举（iphlpapi GetAdaptersAddresses）。
#   以前 local_ip_addresses() 每 2 秒解析一次本机主机名、iface_types() 每 20 秒起一个
#   PowerShell 跑 Get-NetIPAddress/Get-NetAdapter（WMI）。这些周期性 WMI/PowerShell
#   查询在装了虚拟网卡/VPN/远程控制（例如 UU 远程）的机器上会带来无谓的 CPU/WMI 抖动，
#   个别环境还会扰动虚拟网卡。这里改为直接调 IP Helper API：纯只读、毫秒级、零子进程；
#   只有原生调用失败时才回退原来的 PowerShell/主机名解析路径。
_NATIVE_ADAPTERS: dict[str, Any] = {"tried": False, "api": None}
_NATIVE_ADAPTERS_LOCK = threading.Lock()


def _native_adapters_api() -> Any:
    """懒加载 GetAdaptersAddresses 的 ctypes 结构；任何失败返回 None。"""
    with _NATIVE_ADAPTERS_LOCK:
        if _NATIVE_ADAPTERS["tried"]:
            return _NATIVE_ADAPTERS["api"]
        _NATIVE_ADAPTERS["tried"] = True
        api = None
        if platform.system().lower() == "windows":
            try:
                import ctypes
                from ctypes import wintypes

                class SOCKET_ADDRESS(ctypes.Structure):
                    _fields_ = [("lpSockaddr", ctypes.c_void_p),
                                ("iSockaddrLength", ctypes.c_int)]

                class IP_ADAPTER_UNICAST_ADDRESS(ctypes.Structure):
                    pass

                IP_ADAPTER_UNICAST_ADDRESS._fields_ = [
                    ("Length", wintypes.ULONG), ("Flags", wintypes.DWORD),
                    ("Next", ctypes.POINTER(IP_ADAPTER_UNICAST_ADDRESS)),
                    ("Address", SOCKET_ADDRESS),
                    ("PrefixOrigin", ctypes.c_int), ("SuffixOrigin", ctypes.c_int),
                    ("DadState", ctypes.c_int),
                    ("ValidLifetime", wintypes.ULONG), ("PreferredLifetime", wintypes.ULONG),
                    ("LeaseLifetime", wintypes.ULONG),
                    # ★ 2.54.30：LH 结构这里是 OnLinkPrefixLength（UINT8），前面曾误命名为
                    #   Dhcpv6State。拿来算真实子网/广播地址，不能再硬编码 /24（用户现场
                    #   以太网是 172.18.34.232/21，旧代码显示/发送到 172.18.34.255）。
                    ("OnLinkPrefixLength", ctypes.c_ubyte),
                ]

                class IP_ADAPTER_ADDRESSES(ctypes.Structure):
                    pass

                # 注意：Vista+ 结构在 Next 后面还有一个 AdapterName 指针（GUID 字符串），
                # 少了它后面 Description/FriendlyName/IfType 全部错位（实测会读到垃圾）。
                IP_ADAPTER_ADDRESSES._fields_ = [
                    ("Length", wintypes.ULONG), ("IfIndex", wintypes.ULONG),
                    ("Next", ctypes.POINTER(IP_ADAPTER_ADDRESSES)),
                    ("AdapterName", ctypes.c_char_p),
                    ("FirstUnicastAddress", ctypes.POINTER(IP_ADAPTER_UNICAST_ADDRESS)),
                    ("FirstAnycastAddress", ctypes.c_void_p),
                    ("FirstMulticastAddress", ctypes.c_void_p),
                    ("FirstDnsServerAddress", ctypes.c_void_p),
                    ("DnsSuffix", ctypes.c_wchar_p), ("Description", ctypes.c_wchar_p),
                    ("FriendlyName", ctypes.c_wchar_p),
                    ("PhysicalAddress", ctypes.c_ubyte * 8),
                    ("PhysicalAddressLength", wintypes.ULONG),
                    ("Flags", wintypes.ULONG), ("Mtu", wintypes.ULONG),
                    ("IfType", wintypes.ULONG), ("OperStatus", ctypes.c_int),
                ]

                lib = ctypes.WinDLL("iphlpapi")
                lib.GetAdaptersAddresses.argtypes = [
                    wintypes.ULONG, wintypes.ULONG, ctypes.c_void_p,
                    ctypes.c_void_p, ctypes.POINTER(wintypes.ULONG)]
                lib.GetAdaptersAddresses.restype = wintypes.ULONG
                api = {"ctypes": ctypes, "wintypes": wintypes, "lib": lib,
                       "Adapter": IP_ADAPTER_ADDRESSES}
            except Exception:
                api = None
        _NATIVE_ADAPTERS["api"] = api
        return api


def _native_ipv4_adapters() -> list[dict[str, Any]] | None:
    """读本机 IPv4 单播地址与对应网卡；非 Windows / 调用失败返回 None（调用方走旧路径）。"""
    api = _native_adapters_api()
    if not api:
        return None
    ctypes = api["ctypes"]
    wintypes = api["wintypes"]
    lib = api["lib"]
    flags = 0x2 | 0x4 | 0x8       # SKIP_ANYCAST | SKIP_MULTICAST | SKIP_DNS_SERVER
    try:
        size = wintypes.ULONG(32 * 1024)
        buf = ctypes.create_string_buffer(size.value)
        rc = lib.GetAdaptersAddresses(2, flags, None, buf, ctypes.byref(size))
        if rc == 111:             # ERROR_BUFFER_OVERFLOW
            buf = ctypes.create_string_buffer(size.value)
            rc = lib.GetAdaptersAddresses(2, flags, None, buf, ctypes.byref(size))
        if rc != 0:
            return None
        rows: list[dict[str, Any]] = []
        p = ctypes.cast(buf, ctypes.POINTER(api["Adapter"]))
        while p:
            a = p.contents
            alias = str(a.FriendlyName or "")
            desc = str(a.Description or "")
            iftype = int(a.IfType)
            u = a.FirstUnicastAddress
            while u:
                ua = u.contents
                try:
                    length = max(16, int(ua.Address.iSockaddrLength or 16))
                    raw = ctypes.string_at(ua.Address.lpSockaddr, min(16, length))
                    if len(raw) >= 8 and int.from_bytes(raw[:2], "little") == 2:
                        rows.append({
                            "ip": ".".join(str(b) for b in raw[4:8]),
                            "alias": alias, "desc": desc, "iftype": iftype,
                            # ★ 2.54.30：oper / dad / prefix 用于过滤已断开或 Tentative 的
                            #   地址（如断开的 Netease UU TAP 172.19.163.2），并算真实子网。
                            "oper": int(a.OperStatus),
                            "dad": int(ua.DadState),
                            "prefix": int(ua.OnLinkPrefixLength or 0),
                        })
                except Exception:
                    pass
                u = ua.Next
            p = a.Next
        return rows
    except Exception:
        return None


def _adapter_row_active(row: dict[str, Any]) -> bool:
    """★ 2.54.30：只保留“网卡 Up 且地址非 Tentative/Duplicate”的 IPv4 地址。

    用户现场有一块断开的 Netease UU TAP 虚拟网卡残留 172.19.163.2/24（Manual/Tentative），
    旧代码把它当 LAN 地址展示并探测，误导诊断；这里统一过滤。测试里的假 row 可能没带
    oper/dad 字段，缺省按可用处理。
    """
    oper = row.get("oper")
    if oper is not None:
        try:
            if int(oper) != 1:
                return False
        except (TypeError, ValueError):
            pass
    dad = row.get("dad")
    if dad in (1, 2):             # 1=Tentative, 2=Duplicate
        return False
    ip = str(row.get("ip") or "").strip()
    if not ip or ip.startswith("169.254."):
        return False
    return True


def local_ip_addresses() -> list[str]:
    """Best-effort list of this host's IPv4 addresses (for same-machine detection)."""
    addrs: set[str] = set()
    native = _native_ipv4_adapters()
    if native is not None:
        for row in native:
            if _adapter_row_active(row):
                addrs.add(str(row.get("ip") or "").strip())
        addrs.add("127.0.0.1")
        return sorted(a for a in addrs if a)
    try:
        host = socket.gethostname()
        for info in socket.getaddrinfo(host, None, socket.AF_INET):
            addrs.add(info[4][0])
    except OSError:
        pass
    # The routing trick: the local address used to reach the internet.
    for probe in (("8.8.8.8", 80), ("1.1.1.1", 80)):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(probe)
            addrs.add(s.getsockname()[0])
        except OSError:
            pass
        finally:
            s.close()
    # ★ 2.46.8：这里**不再**调用 iface_types()。它内部会跑 PowerShell（本机实测约 1 秒，
    #   慢机器超时 6 秒），而本函数会在信标线程里每 2 秒被调一次 —— 一旦缓存过期就会
    #   把信标卡住几秒，对端 15 秒收不到就判死。需要全部网卡地址的调用方（BeaconService）
    #   自己把 iface_types() 的结果并进来，并把探测放到启动/后台线程里。
    addrs.add("127.0.0.1")
    return sorted(a for a in addrs if a)


def is_lan_address(host: str) -> bool:
    """True when `host` plausibly belongs to the local network.

    Audio Mixing deliberately has no relay, no hole punching and no cloud rendezvous:
    it only ever sends to addresses on the same LAN. This helper is what the CLI
    and the control panel use to refuse a target that would need the internet.
    """
    import ipaddress

    if not host:
        return False
    h = host.strip().strip("[]")
    if h in ("localhost", "::1"):
        return True
    if h.endswith((".local", ".lan", ".home", ".localdomain")):
        return True
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        # A bare hostname with no dot is a NetBIOS/mDNS name -> local by definition.
        # A dotted name would need DNS, which may leave the LAN, so we refuse it.
        return "." not in h
    return bool(ip.is_private or ip.is_loopback or ip.is_link_local)


def lan_report(refresh_types: bool = False) -> dict[str, Any]:
    """What this machine can see on its local network — used by `audiomixing net`
    and by the control panel, which shows the user where to point other devices.

    ★ 2.46.9：默认**绝不**在调用线程里跑 PowerShell。`iface_types()` 缓存过期时
    会同步探测（本机约 1 秒，慢机器最长 6 秒），而 `/api/peers` 被面板每 800ms
    拉一次 —— 原来每 15 秒就卡一下。默认只读缓存，缓存为空时起后台线程补；
    一次性命令（`audiomixing net` / `doctor`）需要准确类型时传 refresh_types=True。
    """
    import ipaddress

    interfaces: list[dict[str, Any]] = []
    try:
        hostname = socket.gethostname()
    except OSError:
        hostname = ""
    # ★ 2.46.8：local_ip_addresses() 现在只做便宜的本机枚举（不跑 PowerShell），
    #   全量网卡地址在**这里**并进来 —— 否则面板的「本机 IP」/二维码又会只看到
    #   gethostname 那一块网卡，2.46.6 修过的 issue #1 会回归。
    addrs = set(local_ip_addresses())
    types = iface_types(force=True) if refresh_types else cached_iface_types()
    if not types and _iface_cache_stale():
        # ★ 只有"从未探测过 / 缓存已过期"才补一次后台探测。缓存是新鲜的但结果为空
        #   （没有网卡 / PowerShell 不可用）时不能再起 —— 否则面板每 800ms 调一次
        #   lan_report，就会变成不停启动 PowerShell 的死循环。
        _kick_iface_probe()
    addrs.update(types.keys())
    # ★ 2.54.30：真实前缀长度（如校园网 172.18.34.232/21 → 172.18.32.0/21、
    #   广播 172.18.39.255）；不再一律 /24。原生枚举不可用/测试假地址时按 /24 兜底。
    prefix_map: dict[str, int] = {}
    down_ips: set[str] = set()
    native = _native_ipv4_adapters()
    if native:
        for row in native:
            ip = str(row.get("ip") or "").strip()
            if _adapter_row_active(row):
                try:
                    prefix_map[ip] = int(row.get("prefix") or 24)
                except (TypeError, ValueError):
                    pass
            elif ip:
                # 断开的网卡/ Tentative 残留地址即使还在旧的 iface_types 缓存里也要剔除。
                down_ips.add(ip)
    reports: list[dict[str, Any]] = []
    for addr in addrs:
        if addr.startswith("127.") or addr.startswith("169.254.") or addr in down_ips:
            continue
        subnet = ""
        broadcast = ""
        try:
            prefix = prefix_map.get(addr, 24)
            if not (1 <= prefix <= 32):
                prefix = 24
            iface = ipaddress.ip_interface("%s/%d" % (addr, prefix))
            subnet = str(iface.network)
            broadcast = str(iface.network.broadcast_address)
        except ValueError:
            pass
        reports.append(
            {
                "address": addr,
                "subnet": subnet,
                "broadcast": broadcast,
                "kind": "private" if is_lan_address(addr) else "public",
                # ★ 2.46.4：有线 / Wi-Fi / 虚拟 / 其它。点对点链路优先用它判断，
                #   而不是只看 192.168 / 10 的网段排序（USB 网络共享也常是 192.168.x）。
                "type": types.get(addr, "other"),
                "hostname": hostname,
            }
        )
    if not reports:
        return {"interfaces": [], "lan_only": True}
    # Interface with the primary address first (the `ipaddress` import is used
    # above; keep the ordering stable so the UI does not flicker).
    return {"interfaces": reports, "lan_only": True}


def _local_subnet_broadcasts(fallback_ips: list[str] | None = None) -> list[str]:
    """★ 2.54.30：各块 LAN 网卡的真实定向广播地址（按 OnLinkPrefixLength 计算）。

    原生枚举不可用（非 Windows / 失败）时退回旧的 /24 推算。只对 is_lan_address 为真的
    地址发（VPN 的 26.x 等公网样式地址不生成广播）。
    """
    import ipaddress

    out: set[str] = set()
    native = _native_ipv4_adapters()
    if native:
        for row in native:
            if not _adapter_row_active(row):
                continue
            ip = str(row.get("ip") or "").strip()
            if not ip or ip.startswith("127.") or not is_lan_address(ip):
                continue
            try:
                prefix = int(row.get("prefix") or 24)
                if not (1 <= prefix <= 30):
                    prefix = 24
                out.add(str(ipaddress.ip_interface("%s/%d" % (ip, prefix)).network.broadcast_address))
            except (TypeError, ValueError):
                continue
        return sorted(out)
    for ip in (fallback_ips or []):
        if ip.count(".") == 3 and not ip.startswith("127.") and is_lan_address(ip):
            out.add("%s.255" % ip.rsplit(".", 1)[0])
    return sorted(out)


# ★ 2.46.4：网卡类型缓存。Get-NetAdapter 要跑 PowerShell（几百毫秒），
#   而 lan_report() 会被面板频繁调用；缓存 15 秒，地址变了则强制刷新。
_IFACE_TYPES_CACHE: dict[str, Any] = {"at": 0.0, "types": {}}
_IFACE_TYPES_LOCK = threading.Lock()
_IFACE_TYPES_TTL_S = 15.0


def _classify_iface(alias: str, desc: str, media: str, phys: str) -> str:
    """把一块网卡收敛成 usb / wired / wireless / virtual / other。

    顺序很重要：Hyper-V 的虚拟网卡描述里也带 "Ethernet"，必须先判虚拟；
    USB 网络共享（RNDIS / NDIS / Internet 共享）单独算 usb —— 用户说的"有线模式"
    就是它，auto 时必须压过 Wi-Fi，否则插上数据线还会选 Wi-Fi 地址。
    """
    text = " ".join((alias or "", desc or "", media or "", phys or "")).lower()
    if any(k in text for k in (
            "hyper-v", "vmware", "virtualbox", "wsl", "loopback", "vpn",
            "tap-", "tun", "bluetooth", "vethernet", "zerotier", "tailscale",
            "radmin", "hamachi", "虚拟")):
        return "virtual"
    if any(k in text for k in ("wi-fi", "wifi", "wlan", "wireless", "802.11")):
        return "wireless"
    if any(k in text for k in (
            "rndis", "ndis", "usb", "tether", "android", "internet sharing",
            "共享")):
        return "usb"
    # 以太网适配器的 MediaType 固定是 802.3；有些驱动描述里没有 "Ethernet" 这个词。
    if "802.3" in media.lower() or "802.3" in phys.lower():
        return "wired"
    if any(k in text for k in ("ethernet", "gbe", "以太网", "本地连接")):
        return "wired"
    return "other"


def iface_types(force: bool = False) -> dict[str, str]:
    """IP -> wired / wireless / virtual / other（Windows；拿不到就是空表）。

    只用 PowerShell 的 Get-NetIPAddress + Get-NetAdapter，不装第三方库。
    失败/超时一律返回上一次缓存（没有就空表），绝不让面板因为探测网卡而卡住。
    """
    now = time.time()
    with _IFACE_TYPES_LOCK:
        cached = dict(_IFACE_TYPES_CACHE.get("types") or {})
        cached_at = float(_IFACE_TYPES_CACHE.get("at") or 0)
        # ★ 探测失败也缓存 15 秒：否则面板每次轮询都要再跑一遍 PowerShell，
        #   一台没有 Get-NetAdapter 的机器会被拖慢到没法用。
        if not force and cached_at and now - cached_at < _IFACE_TYPES_TTL_S:
            return cached
    if platform.system().lower() != "windows":
        return {}
    # ★ 2.54.28：优先原生 GetAdaptersAddresses（毫秒级、零子进程、不碰 WMI）。
    native = _native_ipv4_adapters()
    if native is not None:
        types: dict[str, str] = {}
        for row in native:
            ip = str(row.get("ip") or "").strip()
            if not ip or ip.startswith("127.") or not _adapter_row_active(row):
                continue
            iftype = int(row.get("iftype") or 0)
            media = "802.11" if iftype == 71 else ("802.3" if iftype == 6 else "")
            types[ip] = _classify_iface(
                str(row.get("alias") or ""), str(row.get("desc") or ""), media, "")
        with _IFACE_TYPES_LOCK:
            _IFACE_TYPES_CACHE["at"] = now
            _IFACE_TYPES_CACHE["types"] = dict(types)
        return types
    import subprocess

    script = (
        "$OutputEncoding=[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
        "$ips=Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | "
        "Where-Object {$_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*'};"
        "$ads=@{};"
        "Get-NetAdapter -ErrorAction SilentlyContinue | ForEach-Object {$ads[[int]$_.ifIndex]=$_};"
        "$out=@();"
        "foreach($ip in $ips){$a=$ads[[int]$ip.InterfaceIndex];"
        "if($null -ne $a){$out += [pscustomobject]@{ip=$ip.IPAddress;"
        "alias=[string]$ip.InterfaceAlias;desc=[string]$a.InterfaceDescription;"
        "media=[string]$a.MediaType;phys=[string]$a.PhysicalMediaType}}};"
        "if($out.Count -gt 0){$out | ConvertTo-Json -Compress -Depth 3}"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=6, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = (proc.stdout or "").strip()
    except Exception:
        with _IFACE_TYPES_LOCK:
            _IFACE_TYPES_CACHE["at"] = now
        return cached
    data: Any = []
    if out:
        try:
            data = json.loads(out)
        except ValueError:
            data = []
    if isinstance(data, dict):
        data = [data]
    types: dict[str, str] = {}
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict):
            continue
        ip = str(item.get("ip") or "").strip()
        if not ip:
            continue
        types[ip] = _classify_iface(
            str(item.get("alias") or ""), str(item.get("desc") or ""),
            str(item.get("media") or ""), str(item.get("phys") or ""))
    with _IFACE_TYPES_LOCK:
        _IFACE_TYPES_CACHE["at"] = now
        _IFACE_TYPES_CACHE["types"] = dict(types)
    return types


def cached_iface_types() -> dict[str, str]:
    """只读上一次探测结果，**不跑 PowerShell**（信标线程专用）。

    ★ 2.46.8：`iface_types()` 在缓存过期时会同步跑 PowerShell；信标线程每 2 秒
    调一次，绝不能让它卡在那里。需要刷新时由 `BeaconService` 另起后台线程。
    """
    with _IFACE_TYPES_LOCK:
        return dict(_IFACE_TYPES_CACHE.get("types") or {})


_IFACE_PROBE_LOCK = threading.Lock()
_IFACE_PROBE_RUNNING = False


def _iface_cache_stale() -> bool:
    """网卡类型缓存是不是"从没探测过 / 已经过期"（空结果但刚测过不算过期）。"""
    with _IFACE_TYPES_LOCK:
        at = float(_IFACE_TYPES_CACHE.get("at") or 0.0)
    return (not at) or (time.time() - at >= _IFACE_TYPES_TTL_S)


def _kick_iface_probe() -> None:
    """缓存为空时起一次性后台探测，**不阻塞调用方**（★ 2.46.9）。

    `lan_report()` 会被面板高频调用；在没有缓存（刚启动 / CLI）时不能同步跑
    PowerShell，否则又是“每 15 秒卡一次”。这里只保证同一时刻最多一个探测线程。
    """
    global _IFACE_PROBE_RUNNING
    with _IFACE_PROBE_LOCK:
        if _IFACE_PROBE_RUNNING:
            return
        _IFACE_PROBE_RUNNING = True

    def runner() -> None:
        global _IFACE_PROBE_RUNNING
        try:
            iface_types(force=True)
        finally:
            with _IFACE_PROBE_LOCK:
                _IFACE_PROBE_RUNNING = False

    threading.Thread(target=runner, name="audiomixing-iface-probe-one",
                     daemon=True).start()


def build_beacon(
    node_id: str,
    name: str,
    audio_port: int,
    web_port: int,
    sources: list[dict[str, Any]],
    sinks: list[dict[str, Any]],
    version: str = "0.1.0",
    bt_devices: list[str] | None = None,
    discovery_port: int = 0,
    device_id: str = "",
    instance_id: str = "",
    broadcast_port: int = 0,
    quality: str = "",
    send_mode: int = 0,
    broadcast: bool = False,
    theme: dict[str, Any] | None = None,
    phone_version: str = "",
    update_port: int = 0,
    zone_state: int = 0,
    zone_mic: bool = False,
    zone_server: bool = False,
    zone_master: str = "",
    zone_on: bool = False,
    zone_mode: str = "",
    zone_vol: float = 1.0,
) -> bytes:
    payload = {
        "wl": 1,
        "id": node_id,
        # ★ 身份层（2026-11-04）：device_id 是设备自生成、持久化的主键，同一设备
        #   的多条链路（WiFi / 蓝牙 / 其它）靠它合并成一个节点；instance_id 每次
        #   安装生成，用来识破"换机把旧配置搬过来、两台真机共用一个 deviceId"。
        #   老端只会忽略这两个键，不影响它继续工作。
        "device_id": device_id or node_id,
        "instance_id": instance_id,
        "name": name,
        "platform": "%s-%s" % (platform.system() or "?", platform.release() or "?"),
        "version": version,
        # ★ 2026-12-19：电脑端内嵌的手机安装包版本；手机听到它比本机新就会自动拉 APK。
        "phone_version": str(phone_version or ""),
        "zone_on": 1 if zone_on else 0,
        "zone_mode": str(zone_mode or "").strip().lower(),
        "zone_state": max(0, min(2, int(zone_state or 0))),
        "zone_mic": bool(zone_mic),
        "zone_server": 1 if zone_server else 0,
        "zone_master": str(zone_master or "").strip(),
        "zone_vol": round(max(0.0, min(2.0, float(zone_vol or 0.0))), 3) if zone_vol is not None else 1.0,
        # ★ 2026-12-19：手机端 APK 更新分发口（手机起 HTTP 服务时为端口号；电脑 = web_port）。
        "update_port": int(update_port or 0),
        "audio_port": audio_port,
        # ★ 2.42.2：广播走独立端口。老版本没有这个键 → 0，新版本不会向它发广播。
        "broadcast_port": int(broadcast_port or 0),
        # ★ 2.46.26：本机现在到底在广播还是在点对点送声。
        #   以前只有安卓端发这两个键，电脑端不发 —— 于是「正在广播的设备」在
        #   电脑↔电脑之间永远空着。老端读到会忽略，不影响兼容。
        "send_mode": max(0, min(2, int(send_mode or 0))),
        "broadcast": bool(broadcast),
        "web_port": web_port,
        "sources": sources,
        "sinks": sinks,
        # 我能用蓝牙收谁的音（名字列表，只报名字、不报 id）：手机端拿它判断
        # "我这台机器在不在它的蓝牙名单里"，从而决定要不要先问用户走蓝牙还是 WiFi。
        # 老版本读到这个字段会直接忽略（它只认自己认识的那几个键）。
        "bt": list(bt_devices or []),
        # ★ 控制面能力位（见模块开头那段说明）：1 = "请把控制消息发到我的发现端口"。
        #   恒为 1：这一层的收发本来就是每台节点一直在做的事，没有"有时支持"的中间态。
        "ctl": 1,
        # ★ 「智连」能力位（2026-11-01）：1 = 请求发过来，由接收方自己的「智连」决定。
        #   与手机端 Discovery.buildBeacon 同名同义；老版本忽略它。
        "smart": 1,
        # ★ 扩展段能力位（2026-11-04）：1 = 我能安全解析音频包里多出来的 8 字节
        #   originId/hop。只有这里为 1 的对端才会收到带扩展段的包；老端永远收老包。
        "ext": 1,
        # ★ 2.50：1 = 我能解**手机发来的 Opus**（电脑端 libopus 解码 + FEC/PLC）。
        #   手机只有看到目标信标里这一位才改发 Opus（约 16 KB/s），
        #   老电脑没有这个键 → 手机继续发 PCM16，行为与以前完全一致。
        #   ★ 必须按"本机真的能解"来报：libopus 没加载成功时仍报 1，
        #     手机会把声音压成 Opus 发过来，然后整条流被拒收 —— 症状是完全没声音。
        "opus_rx": 1 if _opus_decode_ready() else 0,
        # ★ 2.42.3：三档性能预算（smooth / balanced / high）。两端不一致时按较低那档
        #   协商生效。老版本没有这个键 → 引擎按「均衡」处理（它确实就是均衡的听感）。
        "quality": str(quality or ""),
        # ★ 2.52.18：电脑面板主题（手机连接后跟随电脑；老版本忽略这个键）。
        **({"theme": theme} if isinstance(theme, dict) and theme else {}),
        # 我实际绑定的发现端口（端口被占时可能不是 17830），对端按它发包。
        "disc_port": int(discovery_port or 0),
        "scope": "lan",  # this protocol never leaves the local network
        "ts": int(time.time()),
    }
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


class BeaconService:
    """Announces this node and listens for other nodes' beacons."""

    def __init__(
        self,
        registry: DiscoveryRegistry,
        node_id: str,
        name: str,
        audio_port: int,
        web_port: int,
        source_provider: Callable[[], list[dict[str, Any]]],
        sink_provider: Callable[[], list[dict[str, Any]]],
        port: int = PORT_DISCOVERY,
        group: str = DISCOVERY_GROUP,
        version: str = "0.1.0",
        bt_provider: Callable[[], list[str]] | None = None,
        device_id: str = "",
        instance_id: str = "",
        broadcast_port: int = 0,
        quality: str = "",
        state_provider: Callable[[], tuple[int, bool]] | None = None,
        theme_provider: Callable[[], dict[str, Any]] | None = None,
        phone_version: str = "",
        update_port: int = 0,
        zone_state: int = 0,
        zone_mic: bool = False,
        zone_server: bool = False,
        zone_master: str = "",
        zone_on: bool = False,
        zone_mode: str = "",
        zone_vol: float = 1.0,
    ) -> None:
        self.registry = registry
        self.phone_version = str(phone_version or "")
        self.update_port = int(update_port or 0)
        self.zone_on = bool(zone_on)
        self.zone_mode = str(zone_mode or "").strip().lower()
        self.zone_state = max(0, min(2, int(zone_state or 0)))
        self.zone_mic = bool(zone_mic)
        self.zone_server = bool(zone_server)
        self.zone_master = str(zone_master or "").strip()
        # ★ 2.54.3：本机「域音量」随信标公布，所有域内设备显示/应用同一个值。
        self.zone_vol = round(max(0.0, min(2.0, float(zone_vol or 0.0))), 3)
        # ★ 2.46.26：每次发信标时现取 (send_mode, broadcast)。用户在面板上切
        #   「收听/广播」后两秒内对端就能看到，不用等重启。
        self.state_provider = state_provider
        # ★ 2.52.18：电脑当前主题（点一下外观/主题色后，下一条信标里就带上）。
        self.theme_provider = theme_provider
        self.node_id = node_id
        # ★ 身份层（2026-11-04）：信标里的稳定主键与每次安装标识。
        self.device_id = device_id or node_id
        self.instance_id = instance_id
        self.name = name
        self.audio_port = audio_port
        # ★ 2.42.2：广播专用接收端口，随信标公布给对端。
        self.broadcast_port = int(broadcast_port or 0)
        # ★ 2.42.3：本机当前档位，随信标公布；对端按较低那档协商。
        self.quality = str(quality or "")
        self.web_port = web_port
        self.source_provider = source_provider
        self.sink_provider = sink_provider
        # 可选的第三个提供者：我用蓝牙能收谁的音。默认没有（手机端不需要，电脑端由
        # engine 传进来）。**必须只读缓存**：列蓝牙设备要跑 3 秒 PowerShell，
        # 放在每 2 秒一次的信标里会把广播卡住（见 bluetooth.cached_devices）。
        self.bt_provider = bt_provider
        self.port = port
        self.group = group
        self.version = version
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._sock: socket.socket | None = None
        # ★ 2.46.8：不在这里探测网卡 —— __init__ 里跑 PowerShell 会和 start() 里的
        #   强制探测重复（本机实测两次各约 1 秒）。地址统一在 start() 里探测一次。
        self._local_ips: set[str] = set()
        # ★ 2.46.4：本机 IP -> wired/wireless/...，用于对端地址排序（有线优先）。
        self._link_types: dict[str, str] = {}
        # ★ 2.46.8：网卡探测（PowerShell）放到后台线程；信标线程只读缓存。
        self._last_iface_probe = 0.0
        self._iface_probe_running = False
        self.beacons_sent = 0
        self.beacons_received = 0
        # ★ 单播信标（发给"已经见过面的对端"）：手机上「丢设备」的根因就是缺这一条，
        #   所以这两个数要能看见（诊断报告里要写"单播给了几台"）—— 见 _unicast_targets。
        self.beacons_unicast = 0
        self.unicast_targets = 0
        self.last_error: str = ""
        self._manual_targets: list[str] = []

        # ── ★ 控制面（2026-10-15）：控制消息借这一层的 socket 收发 ──────────────
        #
        # 为什么搬到这里：这一层的收发<b>设计上一直活着</b>（每 2 秒一轮，见 _announce_loop
        # 与 _listen_loop）；而音频接收端是按需启停的 —— 用户没在收听、没在听广播、没在
        # 送声音时它是停的。控制消息（"我在把声音送给你，请自动打开收听"、共享音量、
        # "请电脑去连我的蓝牙"）原来发到音频端口，接收器一停对方就永远收不到，
        # 现场表现就是"电脑送声音打开了，手机的收听不会自己打开"。
        #
        # 收到的每一条都攒进这个列表，引擎按 _at 判新旧后再处理（和音频层那个
        # control_messages 的约定完全一样，两处的消费者是同一段代码）。
        self.control_messages: list[dict[str, Any]] = []
        self._ctl_lock = threading.Lock()
        self.ctrl_sent = 0
        self.ctrl_received = 0
        self.ctrl_last_error = ""

    # -- lifecycle ---------------------------------------------------------
    def add_manual_target(self, host: str, port: int | None = None) -> None:
        self._manual_targets.append("%s:%d" % (host, port or self.port))
        # Send a unicast hello immediately so the peer answers without waiting.
        if self._sock is not None:
            try:
                self._send_to(host, port or self.port)
            except OSError:
                pass

    def start(self) -> None:
        # ★ 2.46.9：启动时不再同步跑 PowerShell —— 慢机器上它会让信标晚 6 秒才开始
        #   发，对端 15 秒判死。先用缓存值开局，第一轮 _refresh_local_links 立刻
        #   安排后台探测，探测完再更新 registry。
        self._link_types = cached_iface_types()
        self._local_ips = set(local_ip_addresses()) | set(self._link_types or {})
        self._last_iface_probe = 0.0
        self.registry.set_local_ips(self._local_ips, self._link_types)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        except OSError:
            pass
        try:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
        except OSError:
            pass
        sock.bind(("0.0.0.0", self.port))
        try:
            mreq = struct.pack("4s4s", socket.inet_aton(self.group), socket.inet_aton("0.0.0.0"))
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        except OSError as exc:
            self.last_error = "multicast join failed: %s" % exc
        sock.settimeout(1.0)
        self._sock = sock
        self._threads = [
            threading.Thread(target=self._announce_loop, name="audiomixing-beacon-tx", daemon=True),
            threading.Thread(target=self._listen_loop, name="audiomixing-beacon-rx", daemon=True),
        ]
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        for t in self._threads:
            t.join(timeout=2.0)
        self._threads = []

    # -- internals ---------------------------------------------------------
    def _beacon_bytes(self) -> bytes:
        try:
            bt = list(self.bt_provider() or []) if self.bt_provider is not None else []
        except Exception:
            # 蓝牙那一路出问题不能连累发现层：没名单就是"没名单"，手机端照旧走 WiFi。
            bt = []
        try:
            send_mode, broadcast = self.state_provider() if self.state_provider is not None else (0, False)
        except Exception:
            send_mode, broadcast = 0, False
        try:
            theme = self.theme_provider() if self.theme_provider is not None else {}
        except Exception:
            theme = {}
        return build_beacon(
            self.node_id,
            self.name,
            self.audio_port,
            self.web_port,
            self.source_provider(),
            self.sink_provider(),
            self.version,
            bt,
            # 我实际的发现端口（端口被占时 Discovery 会换一个）—— 对端按它发控制消息，
            # 写死 17830 的话换过端口的那一台就再也收不到控制消息。
            self.port,
            self.device_id,
            self.instance_id,
            self.broadcast_port,
            self.quality,
            send_mode,
            broadcast,
            theme,
            self.phone_version,
            self.update_port,
            self.zone_state,
            self.zone_mic,
            self.zone_server,
            self.zone_master,
            self.zone_on,
            self.zone_mode,
            self.zone_vol,
        )

    def send_control(self, body: dict[str, Any], host: str, port: int) -> bool:
        """把一条控制消息发给某台对端（走的是发现层这个 socket，不是音频端口）。

        外衣是 `{"wl":1,"ctl":{...正文...}}`（见模块开头）。正文<b>原样</b>是原来 T_STATS
        那份 JSON —— 字段名一个都不改，这样收端的解析代码（引擎 / 手机端 Diagnosis.parse）
        完全不用分叉。

        返回是否真的发出去了：调用方据此知道"这条路不通"，而不是以为送达了。
        """
        sock = self._sock
        if sock is None or not host:
            return False
        try:
            data = json.dumps({"wl": 1, "ctl": dict(body)}, separators=(",", ":"),
                              ensure_ascii=False).encode("utf-8")
        except (TypeError, ValueError) as exc:
            self.ctrl_last_error = "控制消息组装失败：%s" % exc
            return False
        try:
            sock.sendto(data, (host, int(port or PORT_DISCOVERY)))
        except OSError as exc:
            self.ctrl_last_error = "%s:%s 发不出去：%s" % (host, port, exc)
            return False
        self.ctrl_sent += 1
        return True

    def _queue_control(self, body: dict[str, Any], addr: tuple[str, int], at: float) -> None:
        """收下一条控制消息：补上和音频层那套一样的 `_from` / `_type` / `_at` 三个字段。

        为什么要补齐：引擎处理这两处消息走的是<b>同一段代码</b>（_handle_peer_requests），
        它只认这三个下划线字段。两边字段不一致就会出现"从发现层收到的消息不生效"这种
        最难查的一类问题。
        """
        msg = dict(body)
        msg["_from"] = "%s:%d" % addr
        kind = str(msg.get("t") or "").strip().lower()
        msg["_type"] = "STATS" if kind == "stats" else (kind.upper() or "CTL")
        msg["_at"] = at
        with self._ctl_lock:
            self.control_messages.append(msg)
            # 和音频层同样的上限：攒着没被消费的消息没有意义（引擎每轮都读最新那条），
            # 但不能无限涨 —— 防的是有人往发现端口乱刷。
            if len(self.control_messages) > 200:
                del self.control_messages[:100]

    def _send_to(self, host: str, port: int) -> None:
        if self._sock is None:
            return
        self._sock.sendto(self._beacon_bytes(), (host, port))

    def _refresh_local_links(self) -> None:
        """★ 2.46.4：USB 网络共享是**运行中才出现**的新网卡。

        启动时记下的 _local_ips 不能一直不变；每轮信标顺手比一次，地址变了就
        重新探测类型并通知 registry —— 否则插上数据线后程序永远不知道有条有线。
        """
        # 便宜的本机地址每轮比一次（不跑 PowerShell）；类型用缓存。
        ips = set(local_ip_addresses()) | set(cached_iface_types().keys())
        if ips != self._local_ips:
            self._local_ips = ips
            self.registry.set_local_ips(self._local_ips, self._link_types)
        # 网卡类型 / 新网卡交给后台探测，绝不阻塞信标线程。
        now = time.time()
        if not self._iface_probe_running and now - self._last_iface_probe >= IFACE_REFRESH_S:
            self._last_iface_probe = now
            self._iface_probe_running = True
            threading.Thread(target=self._probe_local_links,
                             name="audiomixing-iface-probe", daemon=True).start()

    def _probe_local_links(self) -> None:
        """后台刷新网卡类型（PowerShell），完成后通知 registry。"""
        try:
            types = iface_types(force=True)
        except Exception:
            types = {}
        try:
            if self._stop.is_set():
                return
            ips = set(local_ip_addresses()) | set(types or {})
            changed = (ips != self._local_ips) or (bool(types) and types != self._link_types)
            if types:
                self._link_types = types
            self._local_ips = ips
            if changed:
                self.registry.set_local_ips(self._local_ips, self._link_types)
        finally:
            self._iface_probe_running = False

    def _announce_loop(self) -> None:
        while not self._stop.is_set():
            self._refresh_local_links()
            data = self._beacon_bytes()
            sock = self._sock
            if sock is None:
                return
            # ★ 2.46.6：端口不是默认 17830 时（配置改了 / 端口被占），再往默认端口发一份。
            #   否则只监听默认端口的手机永远看不到我们，也就不会按我们信标里的 disc_port
            #   回单播 —— 这正是 issue #1 里"两边谁也发现不了谁"的一种成因。
            ports = [self.port]
            if self.port != PORT_DISCOVERY:
                ports.append(PORT_DISCOVERY)
            # ★ 2.54.30：按各网卡真实前缀长度算定向广播地址（如 /21 → 172.18.39.255），
            #   不再假设 /24；VPN 的 26.x 等非 LAN 地址仍不发（is_lan_address 过滤）。
            bcasts = _local_subnet_broadcasts(self._local_ips)
            targets = []
            for port in ports:
                targets.append((self.group, port))
                targets.append(("255.255.255.255", port))
                for bcast in bcasts:
                    targets.append((bcast, port))
            for host_port in self._manual_targets:
                host, _, port = host_port.partition(":")
                targets.append((host, int(port or self.port)))
            # ★ 单播给"已经见过面的对端"（2026-10-15，手机端真机反馈：「手机端经常丢失电脑端」）。
            #
            # 为什么必须有这一条：手机端早就这么做了（见 Discovery.knownPeerHosts 那段注释），
            # 电脑端却只发组播/广播 —— Wi-Fi 省电时安卓会把组播/广播帧成批丢掉（真机实测：
            # 74 秒里 ~37 轮只收到 8 个）。结果是一个很难解释的**不对称**：
            #   · 电脑一直看得见手机（手机在单播给电脑）；
            #   · 手机 15 秒收不到信标就把电脑从列表里摘掉 → 手机"丢设备"、
            #     顺带把"正在送给它"也一起停掉（对端判死的逻辑），于是电脑端看起来像
            #     "收到声音信号却不自动打开收听"。
            # 单播帧不会被 AP 的组播过滤丢掉，只要互相见过一次面，这条路就一直通。
            unicast = self._unicast_targets()
            targets.extend(unicast)
            sent = 0
            for target in targets:
                try:
                    sock.sendto(data, target)
                    sent += 1
                except OSError:
                    continue
            if sent:
                self.beacons_sent += 1
            self.beacons_unicast += len(unicast)
            self.unicast_targets = len(unicast)
            self._stop.wait(BEACON_INTERVAL_S)

    def _unicast_targets(self) -> list[tuple[str, int]]:
        """单播信标要发给谁：最近还在、而且我们知道地址的那些对端。

        上限 16 台（局域网里不会有这么多）—— 防的是被人往发现端口乱刷、把这张表撑爆。
        只发给"最近 15 秒内还有消息"的（与 NODE_TIMEOUT_S 同一个口径）：对端真走了就别再
        一直往一个死地址发。
        """
        out: list[tuple[str, int]] = []
        try:
            peers = self.registry.all(include_local=False)
        except Exception:
            return out
        for peer in peers:
            try:
                if float(getattr(peer, "age_s", 999.0)) > NODE_TIMEOUT_S:
                    continue
            except Exception:
                continue
            # 端口用对端自己公布的发现端口（被占时可能不是 17830）；没报就用我们的默认。
            port = int(getattr(peer, "disc_port", 0) or 0) or self.port
            # ★ 2026-12-26：同一台设备可能同时有 USB / 有线 / Wi-Fi 多条地址；单播信标
            #   覆盖它的每一个已知地址，避免只往一条链路发、另一条链路永远收不到。
            candidates = [str(getattr(peer, "host", "") or "")]
            candidates.extend(str(h or "") for h in (getattr(peer, "hosts", None) or []))
            for host in candidates:
                host = host.strip()
                if not host or host in {h for h, _p in out}:
                    continue
                out.append((host, port))
                if len(out) >= 16:
                    return out
        return out

    def _listen_loop(self) -> None:
        while not self._stop.is_set():
            sock = self._sock
            if sock is None:
                return
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                if self._stop.is_set():
                    return
                continue
            try:
                payload = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if not isinstance(payload, dict) or payload.get("wl") != 1:
                continue
            # ★ 同一个 socket 上跑两种包，靠 ctl 的类型区分（见模块开头）：
            #   ctl 是【对象】→ 控制消息，交给引擎，绝不进设备列表（它没有 id，
            #   万一漏进去就会变成一台"名字是空"的假设备）；
            #   ctl 是【数字】/ 没有 → 信标，照旧更新设备列表。
            ctl = payload.get("ctl")
            if isinstance(ctl, dict):
                self.ctrl_received += 1
                self._queue_control(ctl, addr, time.monotonic())
                continue
            self.beacons_received += 1
            local = addr[0] in self._local_ips
            # ★ 2026-12-18（深度找 bug）：发现端口是局域网未鉴权的 UDP。一条字段
            #   形状不对的信标（例如 audio_port:"abc"、sources:5）会让 registry.update
            #   抛 ValueError/TypeError；这里原来没有任何保护 —— 异常直接杀死
            #   `_listen_loop` 线程，之后整台电脑再也收不到任何设备信标，直到重启。
            #   registry.update 内部已做类型容错，这里再兜一层，保证监听线程永远活着。
            try:
                self.registry.update(payload, addr[0], local=local)
            except Exception:
                continue

    # -- mDNS compatibility -------------------------------------------------
    def dns_sd_records(self) -> dict[str, Any]:
        """The records a DNS-SD responder would publish for this node.

        Exposed for the (optional) mDNS bridge and for debugging with
        `dns-sd -B _audiomixing._udp`; the beacon above is the primary mechanism.
        """
        return {
            "service": SERVICE_TYPE,
            "instance": "%s.%s" % (self.name, SERVICE_TYPE),
            "port": self.audio_port,
            "txt": {
                "id": self.node_id,
                "name": self.name,
                "web": str(self.web_port),
                "version": self.version,
            },
        }

    def stats(self) -> dict[str, Any]:
        return {
            "port": self.port,
            "group": self.group,
            "sent": self.beacons_sent,
            "received": self.beacons_received,
            # 单播信标：总共发出去多少份、这一轮发给了几台（0 = 还没见过任何对端）
            "unicast_sent": self.beacons_unicast,
            "unicast_targets": self.unicast_targets,
            "peers": len(self.registry.all()),
            "error": self.last_error,
            # ★ 控制面：这一层收发了多少条控制消息（诊断报告据此说明"控制消息真的走了
            #   这条路"，不用再靠猜）。
            "ctl_sent": self.ctrl_sent,
            "ctl_received": self.ctrl_received,
            "ctl_error": self.ctrl_last_error,
        }
