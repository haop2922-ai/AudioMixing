"""Persistent configuration (~/.audiomixing/config.json; on Windows: %APPDATA%\\AudioMixing)."""

from __future__ import annotations

import json
import os
import platform
import socket
import sys
import threading
import uuid
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from .net.discovery import default_node_id
from .proto import LEGACY_PORT_DISCOVERY, PORT_BROADCAST, PORT_DISCOVERY
from . import quality
from . import automation
from . import ports as port_guard

CONFIG_VERSION = 1
# ★ 2026-11-29（审计第 4 轮）：save() 会被引擎线程、HTTP 线程、托盘同时调用，
#   而它用固定的 `<config>.tmp` 做原子替换 —— 两个线程同时写同一个临时文件时，
#   Windows 上 `tmp.replace(p)` 会因文件被占用抛错（non-strict 时被吞掉，
#   这一次保存就丢了）。加一把进程内锁，保存串行化。
_SAVE_LOCK = threading.Lock()


# 作者：haop2922（HWHHYN）
def _migrate_old_dir(new_dir: "Path") -> None:
    """把旧的 %APPDATA%\\WaveLink 整棵复制到新目录（只做一次）。

    用户的设备选择、路由表、蓝牙配对都在里面 —— 直接换路径会让它们凭空消失。
    复制而不是移动：万一下次还要跑老版本，老目录仍然完整。
    """
    import shutil

    try:
        old = new_dir.parent / "WaveLink"
        if new_dir.exists() or not old.is_dir():
            return
        shutil.copytree(old, new_dir, dirs_exist_ok=True)
    except Exception:
        # 迁移失败不影响启动：大不了回到默认设置
        pass


def config_dir() -> Path:
    # 新名优先、旧名兜底：v1.22 及更早的启动器/脚本导出的还是 WAVELINK_HOME，
    # 换了名字之后不能让它们悄悄指丢配置目录。
    override = os.environ.get("AUDIOMIXING_HOME") or os.environ.get("WAVELINK_HOME")
    if override:
        return Path(override)
    system = platform.system()
    if system == "Windows":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        target = Path(base) / "AudioMixing"
        _migrate_old_dir(target)
        return target
    if system == "Darwin":
        return Path.home() / "Library" / "Application Support" / "AudioMixing"
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(base) / "audiomixing"


def config_path() -> Path:
    return config_dir() / "config.json"


def default_node_name() -> str:
    host = socket.gethostname() or "audiomixing"
    return host


# ★ 2026-11-03：这些 id 只会由测试/联调脚本生成，真实安装的 App 用的是 uuid4。
#   见到它们说明配置曾被测试污染，需要把身份修回真实值；但**不据此删除用户路由**。
_SYNTHETIC_NODE_IDS = {
    "self-node", "node-self", "peer-1", "peer-2", "test-node", "test-node-a",
    "test-node-b", "selftest-node", "selftest-node-a", "selftest-node-b",
}
_SYNTHETIC_ID_PREFIXES = ("self-node-", "node-self-", "selftest-", "test-node-",
                          "peer-", "am-test-")


def _is_synthetic_node_id(value: str) -> bool:
    text = str(value or "").strip().lower()
    if not text:
        return False
    return text in _SYNTHETIC_NODE_IDS or text.startswith(_SYNTHETIC_ID_PREFIXES)


def _backup_before_migration(path: Path) -> Path:
    """把即将被迁移的 config.json 原样备份成 `config.json.bak-<时间戳>`。

    ★ 2026-11-03（Q1）：迁移会改写用户身份与 smart_link，虽然不是"删数据"，
      但用户可能正靠旧身份连着别的设备。改前留一份原件，出问题能人工回退。
      同一秒内跑两次时加 -2/-3 后缀，绝不覆盖已有备份。
    """
    return _backup_config_file(path, "bak")


def _backup_corrupt(path: Path) -> Path:
    """★ 2.59.24：配置损坏/编码错误时先留原件再写默认配置，绝不静默覆盖。"""
    return _backup_config_file(path, "corrupt")


def _backup_config_file(path: Path, tag: str) -> Path:
    import shutil
    import time

    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = path.with_name("%s.%s-%s" % (path.name, tag, stamp))
    serial = 2
    while target.exists():
        target = path.with_name("%s.%s-%s-%d" % (path.name, tag, stamp, serial))
        serial += 1
    shutil.copy2(path, target)
    return target


def _cfg_int(value: Any, default: int, lo: int | None = None, hi: int | None = None) -> int:
    try:
        if isinstance(value, bool):
            raise ValueError("bool")
        n = int(value)
    except (TypeError, ValueError):
        n = int(default)
    if lo is not None:
        n = max(lo, n)
    if hi is not None:
        n = min(hi, n)
    return n


def _cfg_float(value: Any, default: float, lo: float | None = None, hi: float | None = None) -> float:
    try:
        if isinstance(value, bool):
            raise ValueError("bool")
        f = float(value)
    except (TypeError, ValueError):
        f = float(default)
    if lo is not None:
        f = max(lo, f)
    if hi is not None:
        f = min(hi, f)
    return f


def _cfg_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        t = value.strip().lower()
        if t in ("1", "true", "yes", "on"):
            return True
        if t in ("0", "false", "no", "off", ""):
            return False
    return bool(default)


def _cfg_str(value: Any, default: str, *, strip: bool = False) -> str:
    if isinstance(value, str):
        return value.strip() if strip else value
    if value is None:
        return default
    return str(value).strip() if strip else str(value)


@dataclass
class Config:
    node_id: str = field(default_factory=default_node_id)
    # ★ 2026-11-04（B 第一阶段身份层）：
    #   device_id —— 设备自生成、持久化、可备份的稳定主键。同一台设备的多条链路
    #     （WiFi / 蓝牙 / 其它）靠它合并成一个节点；旧配置没有这个键时在 load()
    #     里迁移成 node_id（这样老路由一条都不用改，也不会突然变成"别的设备"）。
    #   instance_id —— 每次安装生成；同一 device_id + 不同 instance_id = 两台真机
    #     共用了同一份配置（换机搬数据），必须分开显示，绝不自动合并。
    #   alias_ids —— 旧 node_id / manual:IP 一律降级成别名，只用于解析路由。
    device_id: str = ""
    instance_id: str = ""
    alias_ids: list[str] = field(default_factory=list)
    identity_migrated: bool = False
    # 人工确认过的"这两条其实是同一台设备"映射（绝不自动写入）。
    identity_merges: list[dict[str, Any]] = field(default_factory=list)
    # ★ v2.27（用户第 6 条）：关系图里"蓝牙卡片 ↔ 某台局域网设备"的人工合并。
    #   只影响面板显示，不动注册表身份；面板上可以随时「拆开」。
    relation_merges: list[dict[str, Any]] = field(default_factory=list)
    name: str = field(default_factory=default_node_name)
    # Ports
    # ★ 2026-11-01 用户：默认发现端口改为 17830（两端必须一致）。老配置里的 47830
    #   在 load() 里自动迁移；用户自己填的其它值不动。
    discovery_port: int = PORT_DISCOVERY
    audio_port: int = 47831
    # ★ 2.42.2（第 2 条）：广播专用接收端口，和点对点 audio_port 完全分开。
    #   0 / 缺失（老配置）= 自动取 audio_port + 1；与 audio_port 相同也会被纠正。
    broadcast_port: int = PORT_BROADCAST
    web_port: int = 17800
    # Routing / privacy
    routes: list[dict[str, Any]] = field(default_factory=list)
    # ★ 2.44.1（#6 防环最小闭环）：路由表版本号。每次 set_routes 递增，
    #   随路由推送带给对端；对端按 (作者, epoch) 拒绝旧包，避免重放/乱序把旧路由复活。
    route_epoch: int = 0
    accept_unknown: bool = False
    manual_peers: list[dict[str, Any]] = field(default_factory=list)
    # Local device choices
    forward_to: str = ""  # "host:port" for forward-only mode
    source_device: str = "@default"
    sink_device: str = "@default"
    codec: str = "pcm_s16"
    jitter_ms: float = 55.0
    autostart: bool = True
    # ★ v2.27（用户新 UI 需求）：Windows 开机自启动（写 HKCU\...\Run）。
    #   与上面的 autostart 不是一回事：那个是"启动后自动连蓝牙"。
    launch_at_login: bool = False
    # ★ v2.36（用户方案）：自启动方式二选一，同一时刻只留一种，避免开机被拉起两次。
    #   registry —— 写 HKCU\...\Run（默认）；
    #   startup  —— 在 shell:startup 里放一个指向本 exe 的 .lnk（参数 serve）。
    autostart_method: str = "registry"
    # LAN "radio channel". `broadcast` sends this machine's sound to every node on the
    # network; `listen` plays whatever arrives on the channel. A listener sends
    # nothing, which is what makes the channel loop-free by construction - the same
    # reason a radio receiver never feeds back into the transmitter.
    broadcast: bool = False
    listen: bool = False
    channel_gain: float = 1.0
    # ★ 2026-12-28：广播发送增益。只放大/缩小广播发出去的样本（0–8 倍），不修改
    #   Windows 麦克风/声卡设置；默认 1.0 = 与旧版完全一致的发送音量。
    broadcast_gain: float = 1.0
    # ★ 2.46.25（用户 图1 / 图3）：频道工作状态改成三段互斥（收听 / 未工作 / 广播），
    #   并为「正在广播的设备」提供逐台收听开关。这里存的是**本机不听**的对端 node_id：
    #   默认空 = 所有正在广播的设备都听；点一下某台设备就把它加进来，本机不再收它从
    #   广播口发来的音频（引擎在收包准入处过滤，改完立刻生效，不用等流重建）。
    channel_muted: list[str] = field(default_factory=list)
    # ★ 2026-11-04（Q2）：手机音量二次叠加开关。
    #   "auto"  —— 自动判定（比较上报 vol 与这条流实际收到的峰值）；
    #   "off"   —— 强制关：PC 只乘路由增益，不再乘手机 vol；
    #   "on"    —— 强制开：沿用旧行为（路由增益 × 手机 vol）。
    #   默认 auto；判定样本不足时按"叠加"处理（与 2.10 之前的行为一致）。
    phone_volume_mode: str = "auto"
    # ★ 2.42.3 修复（真机第 3 条）：静音档乘数策略。
    #   last_nonzero —— 默认：跟随用户/App 最近一次设定的媒体音量（进静音前的最后一次非零值；
    #                    静音档里每次音量键/App 滑杆的调整都会被记成新值，再被钉回 0）。
    #   internal_only  —— 旧默认（固定 1.0）。真机上表现为"调手机音量、电脑那头不变"，
    #                    已不再使用；老配置读到它会在 load() 里迁移成 last_nonzero。
    #   外放档永远乘当前系统媒体音量，与本项无关。
    phone_silent_vol_policy: str = "last_nonzero"
    # What the channel broadcasts. Empty means "this machine's own source_device".
    # Several entries are mixed into one stream, which is how several phones - each on
    # its own Bluetooth adapter - or a phone plus this machine's sound travel as one.
    channel_sources: list[str] = field(default_factory=list)
    # ★ 2.42.3：三档性能预算（smooth / balanced / high）。
    #   老配置没有这个键 → 均衡（= 2.42.2 行为，音质与延迟都不变）。
    #   档位只影响本机的编码/缓冲/重采样开销；对端不一致时两端按较低那档协商。
    quality_preset: str = quality.DEFAULT
    # ★ 2.46.13：默认由系统自动判定档位（quality_preset 只作为手动兜底）。
    #   老配置没有这个键 → True：用户不用再手选，PCM16 下会自动停在均衡。
    quality_auto: bool = True
    # ★ 2.46.12：手机网页版听众的音频质量（saver / balanced / quality）。
    #   只影响浏览器听众（WebSocket / HTTP PCM）的采样率与声道，不影响 App 的 RTP。
    #   saver=24kHz 单声道(~47KB/s) / balanced=48kHz 单声道(~94KB/s) /
    #   quality=48kHz 立体声(~188KB/s)。默认 balanced（视频、会议、日常）。
    listen_quality: str = "balanced"
    # ★ 2.46.4：点对点链路偏好（auto / wired / wireless）。
    #   auto = 有网线 / USB 网络共享时优先走有线；wired/wireless 可强制。
    #   只影响"选哪块网卡的地址/往哪个对端 IP 发"，不改变任何音频参数。
    link_preference: str = "auto"
    # ★ 2.52.18：电脑面板当前主题（由控制台页面同步上来，随信标发给手机端跟随）。
    #   {appearance: light/dark, base: green/blue/purple/orange, custom: bool,
    #    c1: "#rrggbb", c2: "#rrggbb", gradient: bool}；空 = 还没同步过。
    theme: dict[str, Any] = field(default_factory=dict)
    # ★ 2026-12-19 用户：自动化（启动/快捷键1-3 → 蓝牙连接 / 点对点送给它 / 点对点收听它的）。
    #   每条：{id, name, enabled, trigger, action, target}；字段归一在 automation.py。
    automations: list[dict[str, Any]] = field(default_factory=list)
    # ★ 2.46.5：「插上 USB 自动触发」——像 spacedesk 的 USB 模式一样，插线就自动启动
    #   手机端并尝试打开 USB 网络共享。需要手机开启 USB 调试 + 电脑有 adb.exe；
    #   没有 adb、或那台设备没装我们的手机端时，它什么都不做（只记一条状态）。
    #   默认开：用户要的是"连上直接触发"，不该再让他在设置里找一次开关。
    usb_auto: bool = True
    # ★ 2026-12-19 用户反馈：v2.52.15 放行防火墙后「整台电脑上网质量变差、三角洲网络异常、
    #   原神连不上服务器」。排查到 usb_auto 默认会自动执行 adb rndis / tethering 打开手机的
    #   「USB 网络共享」——那会在电脑上新增一块 RNDIS 网卡并可能抢走默认路由，整机上网改走
    #   手机流量，游戏就会掉线/连不上服务器。现在拆成两个开关：
    #     usb_auto  = 插上 USB 自动启动手机 App（默认开，安全）
    #     usb_tether = 是否允许同时自动开启 USB 网络共享（默认关，会改变整机上网路由，需用户显式勾选）
    usb_tether: bool = False
    # ① 自动收听（与手机端同名同义）：
    #   smart_link —— ★ 2026-10-18 用户第 6 条：全局总开关换成**每台设备一个「智连」**。
    #     名单里有的那台设备，"它送声音过来"时才自动开始收听它（= 接受它的「送」）；
    #     同时也表示"允许它听我"（它请求听本机时自动把声音送给它）。
    #     **默认空 = 一台都不自动**（用户原话「默认关闭」）。
    #     用户明确否掉的旧口径：那个"关过一次就永不再自动"的黑名单（listen_optout）——
    #     它正是"电脑送音、手机不自动收"那条真机反馈的根因，现在删掉了。
    smart_link: list[str] = field(default_factory=list)
    # 本机多设备输出：勾选的输出设备（每项含 device/gain/delay_ms）
    multi_out_devices: list[dict[str, Any]] = field(default_factory=list)
    # ★ 2.54：「域」模式（原私域）。每次启动默认关闭 = 完全隐身（不能被加入任何域、不被标记）。
    #   zone_on       = 域总开关；打开即进公域（所有打开域的设备自动声音互通）；
    #   zone_mode     = "public" 公域 / "private" 私域（服务端协商专用端口）；
    #   zone_port     = 私域专用 UDP 端口（会话态，服务端随机选或用户手动指定）；
    #   zone_port_pref= 用户指定的私域端口（0=每次随机，持久化）；
    #   zone_state    = 0 未参与 / 1 激活（耳机全双工）/ 2 出声（扬声器外放）；
    #   zone_server   = 本机承担私域服务端角色；zone_master = 本机所属私域服务端 node_id；
    #   zone_whitelist/zone_trusted = 私域双向白名单（持久化）。
    zone_on: bool = False
    zone_mode: str = ""
    zone_port: int = 0
    zone_port_pref: int = 0
    zone_state: int = 0
    zone_mic: bool = False
    zone_server: bool = False
    zone_master: str = ""
    zone_whitelist: list[str] = field(default_factory=list)
    zone_trusted: list[str] = field(default_factory=list)
    # ★ 2.54.1：域卡片音量 —— zone_volumes = {对端 node_id: 我听它的音量 0~2}（本地混音增益）；
    #   zone_local_gain = 本机播放域声音的音量 0~2（默认 1.0）。两者持久化、独立于系统音量。
    zone_volumes: dict[str, float] = field(default_factory=dict)
    zone_local_gain: float = 1.0
    # Play the channel's sources on *this* machine's output as well. This is what makes
    # "phone over Bluetooth -> this PC -> my headphones" work without any second node.
    local: bool = False
    # ★ v2.42：「打开」的长期放行名单（**设备 id**）。语义：电脑侧只让系统长期放行，
    #   不主动配对、不主动连接，接收端一直挂着；手机自己连上来就开始音频传输，
    #   断开后继续等下一次。启动时按这份名单挂常驻接收端，所以重启后仍然生效。
    #   （v2.41.3 的「常开」与旧「智连」autoconnect 已合并成这一个状态。）
    bt_always: list[str] = field(default_factory=list)
    # ★ 2026-10-18 用户（图2）：「「正在发送的手机自动播放」就是蓝牙的「智连」」——
    #   原来这里有一个全局开关 `auto_play`（面板上那个勾：手机一开始送声音就自动收编成音源播放）。
    #   它和"每台设备的「智连」"说的是同一件事，所以整块删掉：要不要自动收下这台设备的声音，
    #   只看那台设备的卡片开没开「智连」（局域网看 smart_link；蓝牙的 autoconnect 已于
    #   v2.42 整条下线，蓝牙声音由 Windows 直接播放）。
    #   默认 = 一台都不自动（用户第 6 条的原话「默认关闭」）。
    #   老配置里那个 "auto_play" 键不再读（from_dict 会当未知键忽略），不会报错。
    # Which window to open when the app starts: "none", "simple" or "full".
    # Set from the detailed panel; it is a rarely used preference, so it is hidden in
    # the simple view and never appears in the desktop window.
    open_panel_on_start: str = "none"
    # ★ 2.56：PC 迷你悬浮窗（置顶、点击穿透；设置/托盘手动开关，默认关闭）。
    mini_overlay: bool = False
    mini_overlay_opacity: int = 80
    # ★ 2.58：位置调整模式（临时关闭点击穿透，允许鼠标拖动到左/右边缘吸附）。
    mini_overlay_interactive: bool = False
    mini_overlay_dock: str = "right"
    mini_overlay_x: int = 0
    mini_overlay_y: int = 0
    # Phones that turned their own broadcast off. They stay in channel_sources (the local
    # mix still uses them) but are left out of the LAN broadcast - and auto-play must not
    # quietly add them back, which is exactly why the phone's button appeared stuck on.
    broadcast_excluded: list[str] = field(default_factory=list)
    # Cushion for phone audio over Wi-Fi, in milliseconds. Deliberately separate from
    # jitter_ms above: that one is the network stream buffer between computers, this one
    # is how long a phone's audio is held before it is played. 50ms matches a 20ms sender
    # block; NetMic grows it automatically for an old phone that still sends 100ms blocks.
    netmic_jitter_ms: int = 50
    # ★ 2.46.21：电脑送声时静音本机（手机「静音档」的电脑版）。WASAPI 回环在端点
    #   静音后仍有数据（实测 muted peak 0.80），所以本机不响、远端照常收。
    send_muted: bool = False
    # 崩溃恢复：我们静音过的端点 -> 它原来的静音状态（False = 原来没静音）。
    send_mute_saved: dict[str, bool] = field(default_factory=dict)
    version: int = CONFIG_VERSION

    # -- persistence -------------------------------------------------------
    @classmethod
    def load(cls, path: Path | None = None, create: bool = True) -> "Config":
        """Read the config, creating it with defaults when missing.

        ``create=False`` is for read-only tools (`netcheck`): loading must not have
        the side effect of writing a file into the user's config directory, which
        once made a pure diagnostic run leave test ports behind.
        """
        p = path or config_path()
        if not p.is_file():
            cfg = cls()
            if create:
                cfg.save(p)
            return cfg
        # ★ 2.59.24（审查第 5 条）：损坏/编码错误先备份原件再写默认配置，
        #   不能静默覆盖用户的路由/自动化；非法 UTF-8 也要走恢复分支而不是启动即崩。
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            backup = None
            if create and p.is_file():
                try:
                    backup = _backup_corrupt(p)
                except OSError:
                    backup = None
            cfg = cls()
            cfg._load_recovery = {"reason": "%s: %s" % (type(exc).__name__, exc),
                                  "backup": str(backup or "")}
            if create:
                cfg.save(p)
            return cfg
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as exc:
            backup = None
            if create:
                try:
                    backup = _backup_corrupt(p)
                except OSError:
                    backup = None
            cfg = cls()
            cfg._load_recovery = {"reason": "JSONDecodeError: %s" % exc,
                                  "backup": str(backup or "")}
            if create:
                cfg.save(p)
            return cfg
        if not isinstance(raw, dict):
            # ★ 2026-11-29（审计第 4 轮）：文件内容是合法 JSON 但不是对象
            #   （被手工改成 `[]` / `"x"` / `null`，或被别的工具覆盖）。原来
            #   直接 `raw.items()` → AttributeError，程序**启动即崩**，用户
            #   只能看到窗口一闪而过。这里按"配置损坏"处理：先备份原件，
            #   再用默认配置继续启动。
            backup = None
            if create:
                try:
                    backup = _backup_corrupt(p)
                except OSError:
                    pass
            cfg = cls()
            cfg._load_recovery = {"reason": "配置顶层不是 JSON 对象",
                                  "backup": str(backup or "")}
            if create:
                cfg.save(p)
            return cfg
        cfg = cls()
        # ★ 2026-12-19：多耳机「锁定默认播放 / 还原默认播放」整套已删除。
        #   老配置若还停在「锁住且未还原」状态，记一笔让引擎启动时把系统默认放回原设备；
        #   配置文件里不再保留 multi_lock_* 字段（旧键会被下面的 known_fields 忽略）。
        legacy_lock = raw.get("multi_lock_original")
        if (bool(raw.get("multi_lock_active")) and isinstance(legacy_lock, dict)
                and str(legacy_lock.get("id") or "").strip()):
            try:
                cfg._legacy_restore_default = {
                    "id": str(legacy_lock.get("id") or ""),
                    "name": str(legacy_lock.get("name") or ""),
                }
            except Exception:
                pass
        # ★ 2026-12-18（深度找 bug）：只认真正声明过的配置字段。原来用
        #   `hasattr(cfg, key)` —— 配置文件里出现 `"save": "x"` 这种键名时会把
        #   实例方法 save 覆盖成字符串，接下来任何 cfg.save()（含本函数后面的
        #   身份/默认名迁移）都抛 TypeError: 'str' object is not callable，
        #   程序直接启动即崩。
        known_fields = {f.name for f in fields(cfg)}
        for key, value in raw.items():
            if key in known_fields:
                setattr(cfg, key, value)
        # ★ 2026-11-29（审计第 4 轮）：容器类型兜底。手工编辑/别的工具写坏时，
        #   `"routes": null` 会让 load() 自己 `for rule in cfg.routes` 抛 TypeError，
        #   同样是启动即崩。这里只修"形状"，不猜语义：非列表→空列表，
        #   列表里非 dict/非字符串的项丢掉。
        for key in ("routes", "manual_peers", "identity_merges",
                    "relation_merges", "multi_out_devices", "automations"):
            value = getattr(cfg, key, None)
            if not isinstance(value, list):
                setattr(cfg, key, [])
            else:
                setattr(cfg, key, [x for x in value if isinstance(x, dict)])
        # 自动化规则逐条收敛（坏触发/坏路径/空目标丢掉，老配置没有这个键就是空表）。
        cfg.automations = automation.normalize_rules(getattr(cfg, "automations", []))
        for key in ("alias_ids", "channel_sources", "smart_link", "bt_always",
                    "broadcast_excluded", "channel_muted",
                    "zone_whitelist", "zone_trusted"):
            value = getattr(cfg, key, None)
            if not isinstance(value, list):
                setattr(cfg, key, [])
            else:
                setattr(cfg, key, [x.strip() for x in value
                                   if isinstance(x, str) and x.strip()])
        # ★ 2.59.24（审查第 6 条）：已知字段统一按类型兜底。合法 JSON 里一个标量写坏
        #   （例如 netmic_jitter_ms: "abc"）不能把整个启动流程炸掉；非法值回落默认值。
        for key, default in (
                ("accept_unknown", False), ("autostart", True),
                ("launch_at_login", False), ("broadcast", False), ("listen", False),
                ("quality_auto", True), ("usb_auto", True), ("usb_tether", False),
                ("local", False), ("mini_overlay", False),
                ("mini_overlay_interactive", False), ("zone_on", False),
                ("zone_mic", False), ("zone_server", False), ("identity_migrated", False),
                ("send_muted", False)):
            setattr(cfg, key, _cfg_bool(getattr(cfg, key, default), default))
        for key, default in (
                ("node_id", ""), ("device_id", ""), ("instance_id", ""),
                ("forward_to", ""), ("source_device", "@default"),
                ("sink_device", "@default"), ("codec", "pcm_s16"),
                ("autostart_method", "registry"), ("phone_volume_mode", "auto"),
                ("phone_silent_vol_policy", "last_nonzero"), ("quality_preset", ""),
                ("listen_quality", "balanced"), ("link_preference", "auto"),
                ("open_panel_on_start", "none"), ("mini_overlay_dock", "right"),
                ("zone_mode", ""), ("zone_master", "")):
            setattr(cfg, key, _cfg_str(getattr(cfg, key, default), default, strip=True))
        cfg.name = _cfg_str(getattr(cfg, "name", ""), default_node_name(), strip=True) or default_node_name()
        cfg.route_epoch = _cfg_int(getattr(cfg, "route_epoch", 0), 0, 0)
        cfg.jitter_ms = _cfg_float(getattr(cfg, "jitter_ms", 55.0), 55.0, 0.0, 5000.0)
        cfg.channel_gain = _cfg_float(getattr(cfg, "channel_gain", 1.0), 1.0, 0.0, 2.0)
        cfg.broadcast_gain = _cfg_float(getattr(cfg, "broadcast_gain", 1.0), 1.0, 0.0, 8.0)
        cfg.netmic_jitter_ms = _cfg_int(getattr(cfg, "netmic_jitter_ms", 50), 50, 10, 1000)
        cfg.mini_overlay_opacity = _cfg_int(getattr(cfg, "mini_overlay_opacity", 80), 80, 30, 100)
        cfg.mini_overlay_x = _cfg_int(getattr(cfg, "mini_overlay_x", 0), 0, 0)
        cfg.mini_overlay_y = _cfg_int(getattr(cfg, "mini_overlay_y", 0), 0, 0)
        cfg.zone_port = _cfg_int(getattr(cfg, "zone_port", 0), 0, 0, port_guard.MAX_PORT)
        cfg.zone_port_pref = _cfg_int(getattr(cfg, "zone_port_pref", 0), 0, 0, port_guard.MAX_PORT)
        cfg.zone_state = _cfg_int(getattr(cfg, "zone_state", 0), 0, 0, 2)
        # ★ 2.46.25（用户 图3）：广播与收听严格互斥。老配置里两者同时为真（旧版允许
        #   "会议模式"）时保留广播、关掉收听 —— 用户要的是"要么说、要么听"。
        cfg.broadcast = bool(getattr(cfg, "broadcast", False))
        cfg.listen = bool(getattr(cfg, "listen", False))
        if cfg.broadcast and cfg.listen:
            cfg.listen = False
        try:
            cfg.zone_state = max(0, min(2, int(getattr(cfg, "zone_state", 0) or 0)))
        except (TypeError, ValueError):
            cfg.zone_state = 0
        cfg.zone_mic = bool(getattr(cfg, "zone_mic", False))
        # ★ 2.54：域/私域是会话态功能，每次启动默认关闭（用户原话「私域的默认关闭是指，
        #   无法被加入任何域的那种，就像是这个模式从来不存在」）。域开关、模式、端口、
        #   服务端/成员关系、角色一律不跨进程恢复；只保留双向白名单与用户指定的私域端口偏好。
        cfg.zone_on = False
        cfg.zone_mode = ""
        cfg.zone_port = 0
        cfg.zone_server = False
        cfg.zone_master = ""
        cfg.zone_state = 0
        cfg.zone_mic = False
        try:
            pref = int(getattr(cfg, "zone_port_pref", 0) or 0)
        except (TypeError, ValueError):
            pref = 0
        cfg.zone_port_pref = pref if 1024 <= pref <= 65534 else 0
        # ★ 2.54.1：域卡片音量（对端增益映射 + 本机播放增益）持久化并做边界清洗。
        try:
            raw_vols = getattr(cfg, "zone_volumes", None)
            clean_vols: dict[str, float] = {}
            if isinstance(raw_vols, dict):
                for k, v in raw_vols.items():
                    ks = str(k or "").strip()
                    if not ks:
                        continue
                    try:
                        fv = float(v)
                    except (TypeError, ValueError):
                        continue
                    if 0.0 <= fv <= 2.0 and abs(fv - 1.0) > 0.005:
                        clean_vols[ks] = round(fv, 3)
            cfg.zone_volumes = clean_vols
        except Exception:
            cfg.zone_volumes = {}
        try:
            raw_lg = getattr(cfg, "zone_local_gain", 1.0)
            lg = 1.0 if raw_lg is None else float(raw_lg)
        except (TypeError, ValueError):
            lg = 1.0
        cfg.zone_local_gain = max(0.0, min(2.0, lg))
        if not isinstance(getattr(cfg, "theme", None), dict):
            cfg.theme = {}
        cfg.mini_overlay = bool(getattr(cfg, "mini_overlay", False))
        try:
            _overlay_op = int(getattr(cfg, "mini_overlay_opacity", 80) or 80)
        except (TypeError, ValueError):
            _overlay_op = 80
        cfg.mini_overlay_opacity = max(30, min(100, _overlay_op))
        cfg.mini_overlay_interactive = bool(getattr(cfg, "mini_overlay_interactive", False))
        _dock = str(getattr(cfg, "mini_overlay_dock", "right") or "").strip().lower()
        cfg.mini_overlay_dock = _dock if _dock in ("left", "right", "top", "bottom", "") else "right"
        for _k in ("mini_overlay_x", "mini_overlay_y"):
            try:
                _v = int(getattr(cfg, _k, 0) or 0)
            except (TypeError, ValueError):
                _v = 0
            setattr(cfg, _k, max(0, _v))
        # ★ 2.59.24（审查第 8 条）：端口必须落在端口守卫实际支持的范围，配置加载、
        #   面板、CLI、ports.ensure_ports 共用 ports.py 同一套判定。
        for key, default, check in (
                ("discovery_port", cls.discovery_port, port_guard.valid_udp_port),
                ("audio_port", cls.audio_port, port_guard.valid_audio_port),
                ("broadcast_port", cls.broadcast_port, port_guard.valid_udp_port),
                ("web_port", cls.web_port, port_guard.valid_web_port)):
            value = getattr(cfg, key, None)
            try:
                number = None if isinstance(value, bool) else int(value)
            except (TypeError, ValueError):
                number = None
            if number is None or not check(number):
                setattr(cfg, key, int(default))
            else:
                setattr(cfg, key, number)
        if not cfg.node_id:
            cfg.node_id = default_node_id()
        # ★ 2.46.17：手机麦克风缓冲的旧默认 150ms 没有面板入口，属于内部默认而不是
        #   用户选择。新默认 50ms；老配置里恰好是 150 的按旧默认迁移，否则升级后
        #   手机→电脑仍然白送 150ms 延迟。
        #   ★ 2.48.1：保持 50ms 起步 —— netmic 自带自适应垫层（_adapt_cushion），
        #   Wi-Fi 抖动会被实测 gap 抬到 100ms+；直接把初始值抬到 90 反而破坏
        #   "干净链路保持低延迟"的设计（门禁测试就是这么钉的）。
        if int(getattr(cfg, "netmic_jitter_ms", 50) or 50) == 150:
            cfg.netmic_jitter_ms = 50
            if create:
                try:
                    cfg.save(p)
                except OSError:
                    pass
        # ★ 2.46.21：崩溃恢复字段必须是 dict[str, bool]；坏值当空，不能带病启动。
        raw_saved = getattr(cfg, "send_mute_saved", {}) or {}
        cfg.send_mute_saved = (
            {str(k): bool(v) for k, v in raw_saved.items() if str(k).strip()}
            if isinstance(raw_saved, dict) else {}
        )
        cfg.send_muted = bool(getattr(cfg, "send_muted", False))
        # ★ 2026-11-04（B 第一阶段）身份迁移：
        #   ① 先备份（迁移失败/不想迁移就保留原配置，绝不删用户路由）；
        #   ② device_id 缺省 → 取 node_id（老路由、老设备立刻继续可用）；
        #   ③ instance_id 缺省 → 本机生成一个（用于识破"换机搬配置"）；
        #   ④ 每条路由的老 node_id / manual:IP 原样保留，只**追加**到 aliasIds；
        #      路由条数一条都不减（用户明确要求：不许删用户路由）。
        if not cfg.device_id:
            cfg.device_id = cfg.node_id
        if not cfg.instance_id:
            cfg.instance_id = str(uuid.uuid4())
        if not cfg.identity_migrated:
            # 合成测试身份会走下面那段"换掉假 node_id"的迁移；它已经备份一次。
            # 这里再备份会让用户看到两份 .bak，既有测试也按"恰好一份"卡着。
            if create and not _is_synthetic_node_id(cfg.node_id):
                try:
                    _backup_before_migration(p)
                except OSError as exc:
                    print("AudioMixing: 身份迁移前备份失败，本次不迁移（原配置保留）：%s" % exc,
                          file=sys.stderr)
                    return cfg
            for rule in cfg.routes:
                if not isinstance(rule, dict):
                    continue
                aliases = rule.get("aliasIds")
                alias_list = [str(x) for x in aliases] if isinstance(aliases, list) else []
                for key in ("from", "to"):
                    values = rule.get(key)
                    if not isinstance(values, list):
                        continue
                    for value in values:
                        token = str(value or "").strip()
                        if token and token.lower() != cfg.node_id.lower() and token not in alias_list:
                            alias_list.append(token)
                if alias_list:
                    rule["aliasIds"] = alias_list
            cfg.identity_migrated = True
            if create:
                cfg.save(p)
        # ★ 2026-11-03 用户（图1）：设备图里永远是 `xxxxxxxx-xxxx-…` 这类历史节点。
        #   根因之一是测试/历史联调把**假 node_id**（`self-node`、`node-self`、`peer-1`…）
        #   写进了用户配置；用它建出来的路由，端点对不上任何真实设备，于是永远"不在线"。
        #   这里只做一件确定安全的事：把假身份换成真 UUID，并把路由里指向假身份的 token
        #   原地改写成新身份（路由语义不变）。**不删任何路由** —— 真设备只是关机了的情况
        #   由引擎按"有没有见过"判断（见 DiscoveryRegistry.ever_seen）。
        if _is_synthetic_node_id(cfg.node_id):
            old_id = str(cfg.node_id)
            backup: Path | None = None
            if create:
                # ★ 2026-11-03（Q1）：动用户配置前先留一份原件。备份失败就不迁移 ——
                #   宁可这一轮还是假身份，也不能在无法回退的情况下改写用户配置。
                try:
                    backup = _backup_before_migration(p)
                except OSError as exc:
                    print("AudioMixing: 配置备份失败，本次不改身份（原配置保留）：%s" % exc,
                          file=sys.stderr)
                    return cfg
            cfg.node_id = default_node_id()
            # 身份迁移若刚把 device_id 取成旧（假）node_id，这里跟着换成新身份，
            # 否则信标里的 device_id 会和本机 node_id 分家。
            if str(cfg.device_id or "").strip().lower() == old_id.lower():
                cfg.device_id = cfg.node_id
            for rule in cfg.routes:
                if not isinstance(rule, dict):
                    continue
                for key in ("from", "to"):
                    values = rule.get(key)
                    if isinstance(values, list):
                        rule[key] = [cfg.node_id if str(v).strip().lower() == old_id.lower() else v
                                     for v in values]
                if str(rule.get("origin") or "").strip().lower() == old_id.lower():
                    rule["origin"] = cfg.node_id
            cfg.smart_link = [x for x in cfg.smart_link if not _is_synthetic_node_id(str(x))]
            if create:
                cfg.save(p)
                if backup is not None:
                    print("AudioMixing: 已把测试身份 %r 迁成 %r，原配置备份在 %s"
                          % (old_id, cfg.node_id, backup), file=sys.stderr)
        # ★ 2026-11-02 用户：电脑在别人设备上显示成「本机」。
        #   老版本把默认名写成「本机」，这个值跟着配置一路存到现在；
        #   现在新默认是主机名，老默认值一律迁移。用户自己起的名字不动。
        if str(getattr(cfg, "name", "") or "").strip() in ("", "本机", "我的电脑", "电脑"):
            cfg.name = default_node_name()
            if create:
                cfg.save(p)
        # ★ 2026-11-01 用户：两端默认发现端口改为 17830。老配置里存着旧默认 47830 ——
        #   那是"从没改过"的值，跟着新默认一起搬（手机端同样迁移），否则新默认永远落不了地。
        #   用户自己填过的其它端口（例如截图里的 17930）一律不动。
        #   create=False（netcheck 这种只读工具）只改内存，不往用户配置目录写文件。
        if int(getattr(cfg, "discovery_port", 0) or 0) == LEGACY_PORT_DISCOVERY:
            cfg.discovery_port = PORT_DISCOVERY
            if create:
                cfg.save(p)
        # ★ 2.42.2（第 2 条）：老配置没有 broadcast_port → 取 audio_port + 1。
        #   与 audio_port 撞在一起也必须纠正，否则广播和点对点又回到同一个端口。
        try:
            bport = int(getattr(cfg, "broadcast_port", 0) or 0)
        except (TypeError, ValueError):
            bport = 0
        audio_now = int(getattr(cfg, "audio_port", 47831) or 47831)
        if bport <= 0 or not port_guard.valid_udp_port(bport):
            bport = audio_now + 1
        if bport == audio_now:
            bport += 1
        if not port_guard.valid_udp_port(bport) or bport == audio_now:
            bport = PORT_BROADCAST if audio_now != PORT_BROADCAST else (audio_now + 1)
        if bport != int(getattr(cfg, "broadcast_port", 0) or 0):
            cfg.broadcast_port = bport
            if create:
                cfg.save(p)
        # ★ 2.46.3：老配置没有 quality_preset（或写坏了）→ 均衡，不改变现有听感。
        want_preset = quality.normalize(getattr(cfg, "quality_preset", ""))
        if want_preset != getattr(cfg, "quality_preset", None):
            cfg.quality_preset = want_preset
            if create:
                cfg.save(p)
        # ★ 2.46.12：手机网页版听众音质；缺失/写坏 → balanced。
        want_listen_q = str(getattr(cfg, "listen_quality", "balanced") or "balanced").strip().lower()
        if want_listen_q not in ("saver", "balanced", "quality"):
            want_listen_q = "balanced"
        if want_listen_q != getattr(cfg, "listen_quality", None):
            cfg.listen_quality = want_listen_q
            if create:
                cfg.save(p)
        # ★ 2.42.3 修复（真机第 3 条）：静音档必须跟随手机音量。
        #   旧默认 internal_only（固定乘 1.0）在真机上的症状就是
        #   「静音档传音，手机调音量电脑那头不变」。老配置里的 internal_only 一并迁移；
        #   写坏的/缺失的值也落到 last_nonzero（乘数为 0 时手机端会退回 1.0，不会哑）。
        if str(getattr(cfg, "phone_silent_vol_policy", "") or "").strip().lower() != "last_nonzero":
            cfg.phone_silent_vol_policy = "last_nonzero"
            if create:
                cfg.save(p)
        # ★ 2.46.4：点对点链路偏好。老配置没有这个键 / 写坏了 → auto。
        want_link = str(getattr(cfg, "link_preference", "auto") or "auto").strip().lower()
        if want_link not in ("auto", "wired", "wireless"):
            want_link = "auto"
        if want_link != getattr(cfg, "link_preference", None):
            cfg.link_preference = want_link
            if create:
                cfg.save(p)
        # ★ 2.46.5：usb_auto 只接受布尔；字符串形式的旧值归一。
        if not isinstance(getattr(cfg, "usb_auto", None), bool):
            raw_usb = getattr(cfg, "usb_auto", False)
            cfg.usb_auto = str(raw_usb).strip().lower() in ("1", "true", "yes", "on")
        if not isinstance(getattr(cfg, "usb_tether", None), bool):
            raw_tether = getattr(cfg, "usb_tether", False)
            cfg.usb_tether = str(raw_tether).strip().lower() in ("1", "true", "yes", "on")
            if create:
                cfg.save(p)
        return cfg

    def save(self, path: Path | None = None, strict: bool = False) -> Path:
        p = path or config_path()
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            # 建不了目录也要能跑：安全软件（火绒 HIPS 之类）会拦"新程序往
            # %APPDATA% 建目录"，以前这里直接抛异常 → 启动即崩。
            # 但「保存端口」这类用户动作必须知道失败，所以给了 strict。
            if strict:
                raise OSError("建不了配置目录 %s: %s" % (p.parent, exc)) from exc
            return p
        # ★ 2.46.29：快照构造和原子写必须在同一把锁内。原来 data 在锁外生成，
        #   A 先拍旧快照、B 再保存新值并先完成时，A 最后仍会把旧内容写回磁盘。
        #   HTTP 设置层的 RLock 只覆盖 set_settings，覆盖不了手机音源/蓝牙等直接
        #   调用 save() 的路径，因此这里必须是最终的统一串行点。
        with _SAVE_LOCK:
            if not self.device_id:
                self.device_id = self.node_id
            if not self.instance_id:
                self.instance_id = str(uuid.uuid4())
            data = {
            "version": CONFIG_VERSION,
            "node_id": self.node_id,
            "device_id": self.device_id,
            "instance_id": self.instance_id,
            "alias_ids": self.alias_ids,
            "identity_migrated": self.identity_migrated,
            "identity_merges": self.identity_merges,
            "relation_merges": self.relation_merges,
            "name": self.name,
            "discovery_port": self.discovery_port,
            "audio_port": self.audio_port,
            "broadcast_port": self.broadcast_port,
            "web_port": self.web_port,
            "routes": self.routes,
            "route_epoch": int(self.route_epoch or 0),
            "accept_unknown": self.accept_unknown,
            "manual_peers": self.manual_peers,
            "forward_to": self.forward_to,
            "source_device": self.source_device,
            "sink_device": self.sink_device,
            "codec": self.codec,
            "jitter_ms": self.jitter_ms,
            # ★ 2.42.3：三档性能预算（流畅/均衡/高音质）。
            "quality_preset": quality.normalize(self.quality_preset),
            # ★ 2.46.13：自动判定（默认），quality_preset 只作为手动兜底。
            "quality_auto": bool(self.quality_auto),
            # ★ 2.46.12：手机网页版听众音质（省电/均衡/音质）。
            "listen_quality": self.listen_quality if self.listen_quality in ("saver", "balanced", "quality") else "balanced",
            # ★ 2.46.4：点对点链路偏好（自动 / 有线 / Wi-Fi）。
            "link_preference": self.link_preference if self.link_preference in ("auto", "wired", "wireless") else "auto",
            # ★ 2.52.18：面板当前主题（手机连接后跟随电脑）。
            "theme": dict(self.theme or {}),
            # ★ 2026-12-19：自动化规则（启动 / 快捷键1-3 × 蓝牙 / 点对点）。
            "automations": automation.normalize_rules(getattr(self, "automations", None) or []),
            # ★ 2.46.5：插上 USB 自动触发（需要 USB 调试 + adb）。
            "usb_auto": bool(self.usb_auto),
            "usb_tether": bool(getattr(self, "usb_tether", False)),
            "autostart": self.autostart,
            "launch_at_login": self.launch_at_login,
            "autostart_method": self.autostart_method,
            "broadcast": self.broadcast,
            "listen": self.listen,
            "channel_gain": self.channel_gain,
            "broadcast_gain": self.broadcast_gain,
            "channel_muted": self.channel_muted,
            "phone_volume_mode": self.phone_volume_mode,
            "phone_silent_vol_policy": self.phone_silent_vol_policy,
            "channel_sources": self.channel_sources,
            "smart_link": self.smart_link,
            "local": self.local,
            # ★ 2.46.21：送声时静音本机 + 崩溃恢复标记。
            "send_muted": bool(self.send_muted),
            "send_mute_saved": dict(self.send_mute_saved or {}),
            "bt_always": self.bt_always,
            # 启动时顺手打开面板窗口。在详细版面板里可以勾选。
            "open_panel_on_start": self.open_panel_on_start,
            "mini_overlay": bool(getattr(self, "mini_overlay", False)),
            "mini_overlay_opacity": int(getattr(self, "mini_overlay_opacity", 80) or 80),
            "mini_overlay_interactive": bool(getattr(self, "mini_overlay_interactive", False)),
            "mini_overlay_dock": str(getattr(self, "mini_overlay_dock", "right") or "right"),
            "mini_overlay_x": int(getattr(self, "mini_overlay_x", 0) or 0),
            "mini_overlay_y": int(getattr(self, "mini_overlay_y", 0) or 0),
            "broadcast_excluded": self.broadcast_excluded,
            "netmic_jitter_ms": self.netmic_jitter_ms,
            # ★ Q2：多耳机的设备清单之前漏存了（set_multi_out 改完重启就丢），一起补上。
            "multi_out_devices": self.multi_out_devices,
            "zone_on": bool(getattr(self, "zone_on", False)),
            "zone_mode": str(getattr(self, "zone_mode", "") or ""),
            "zone_port": int(getattr(self, "zone_port", 0) or 0),
            "zone_port_pref": int(getattr(self, "zone_port_pref", 0) or 0),
            "zone_state": self.zone_state,
            "zone_mic": self.zone_mic,
            "zone_server": bool(getattr(self, "zone_server", False)),
            "zone_master": str(getattr(self, "zone_master", "") or ""),
            "zone_whitelist": list(getattr(self, "zone_whitelist", []) or []),
            "zone_trusted": list(getattr(self, "zone_trusted", []) or []),
            "zone_volumes": dict(getattr(self, "zone_volumes", {}) or {}),
            "zone_local_gain": float(getattr(self, "zone_local_gain", 1.0) or 0.0),
            }
            # 端口待重启表也必须在同一把锁内应用。
            pending_ports = getattr(self, "_pending_ports", None)
            if isinstance(pending_ports, dict):
                for key in ("web_port", "audio_port", "broadcast_port", "discovery_port"):
                    if key in pending_ports:
                        try:
                            data[key] = int(pending_ports[key])
                        except (TypeError, ValueError):
                            pass
            tmp = p.with_suffix(".tmp")
            try:
                tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
                tmp.replace(p)
            except Exception as exc:
                # 写不进去就跳过：启动时不能因为"存不了设置"而崩掉。
                # 用户主动保存（strict）则必须如实报错，不能假装成功。
                if strict:
                    raise OSError("写不了配置文件 %s: %s" % (p, exc)) from exc
                return p
        return p

    def to_json(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "device_id": self.device_id,
            "instance_id": self.instance_id,
            "alias_ids": self.alias_ids,
            "identity_migrated": self.identity_migrated,
            "identity_merges": self.identity_merges,
            "relation_merges": self.relation_merges,
            "name": self.name,
            "discovery_port": self.discovery_port,
            "audio_port": self.audio_port,
            "broadcast_port": self.broadcast_port,
            "web_port": self.web_port,
            "routes": self.routes,
            "route_epoch": int(self.route_epoch or 0),
            "accept_unknown": self.accept_unknown,
            "manual_peers": self.manual_peers,
            "forward_to": self.forward_to,
            "source_device": self.source_device,
            "sink_device": self.sink_device,
            "codec": self.codec,
            "jitter_ms": self.jitter_ms,
            # ★ 2.42.3：三档性能预算（流畅/均衡/高音质）。
            "quality_preset": quality.normalize(self.quality_preset),
            # ★ 2.46.13：自动判定（默认），quality_preset 只作为手动兜底。
            "quality_auto": bool(self.quality_auto),
            # ★ 2.46.12：手机网页版听众音质（省电/均衡/音质）。
            "listen_quality": self.listen_quality if self.listen_quality in ("saver", "balanced", "quality") else "balanced",
            # ★ 2.46.4：点对点链路偏好（自动 / 有线 / Wi-Fi）。
            "link_preference": self.link_preference if self.link_preference in ("auto", "wired", "wireless") else "auto",
            # ★ 2.52.18：面板当前主题（手机连接后跟随电脑）。
            "theme": dict(self.theme or {}),
            # ★ 2026-12-19：自动化规则（启动 / 快捷键1-3 × 蓝牙 / 点对点）。
            "automations": automation.normalize_rules(getattr(self, "automations", None) or []),
            # ★ 2.46.5：插上 USB 自动触发（需要 USB 调试 + adb）。
            "usb_auto": bool(self.usb_auto),
            "usb_tether": bool(getattr(self, "usb_tether", False)),
            "autostart": self.autostart,
            "launch_at_login": self.launch_at_login,
            "autostart_method": self.autostart_method,
            "broadcast": self.broadcast,
            "listen": self.listen,
            "channel_gain": self.channel_gain,
            "broadcast_gain": self.broadcast_gain,
            "channel_muted": self.channel_muted,
            "phone_volume_mode": self.phone_volume_mode,
            "phone_silent_vol_policy": self.phone_silent_vol_policy,
            "channel_sources": self.channel_sources,
            "local": self.local,
            # ★ 2.46.21：送声时静音本机 + 崩溃恢复标记。
            "send_muted": bool(self.send_muted),
            "send_mute_saved": dict(self.send_mute_saved or {}),
            "bt_always": self.bt_always,
            "open_panel_on_start": self.open_panel_on_start,
            "mini_overlay": bool(getattr(self, "mini_overlay", False)),
            "mini_overlay_opacity": int(getattr(self, "mini_overlay_opacity", 80) or 80),
            "mini_overlay_interactive": bool(getattr(self, "mini_overlay_interactive", False)),
            "mini_overlay_dock": str(getattr(self, "mini_overlay_dock", "right") or "right"),
            "mini_overlay_x": int(getattr(self, "mini_overlay_x", 0) or 0),
            "mini_overlay_y": int(getattr(self, "mini_overlay_y", 0) or 0),
            "netmic_jitter_ms": self.netmic_jitter_ms,
            # ★ 2.46.28：to_json() 同时服务 /api/config；不能只在 save() 里返回
            #   这些名单，否则页面刷新后智连镜像为空、广播排除状态也不可见。
            "smart_link": self.smart_link,
            "broadcast_excluded": self.broadcast_excluded,
            "multi_out_devices": self.multi_out_devices,
            "zone_on": bool(getattr(self, "zone_on", False)),
            "zone_mode": str(getattr(self, "zone_mode", "") or ""),
            "zone_port": int(getattr(self, "zone_port", 0) or 0),
            "zone_port_pref": int(getattr(self, "zone_port_pref", 0) or 0),
            "zone_state": self.zone_state,
            "zone_mic": self.zone_mic,
            "zone_server": bool(getattr(self, "zone_server", False)),
            "zone_master": str(getattr(self, "zone_master", "") or ""),
            "zone_whitelist": list(getattr(self, "zone_whitelist", []) or []),
            "zone_trusted": list(getattr(self, "zone_trusted", []) or []),
            "zone_volumes": dict(getattr(self, "zone_volumes", {}) or {}),
            "zone_local_gain": float(getattr(self, "zone_local_gain", 1.0) or 0.0),
            "path": str(config_path()),
        }
