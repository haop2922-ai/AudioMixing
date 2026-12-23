"""自动化：一级卡片（环境自动化 / 按键自动化）+ 二级卡片（蓝牙 / 点对点 / 广播）拖拽组合成一条完整流程。

★ 2026-12-19 用户（第二轮）：
  · 自动化分两类：**环境自动化**（软件启动时自动执行，例：启动后用蓝牙连接设备）
    与 **按键自动化**（点顶部快捷键 1/2/3 执行，例：快捷键1 用点对点打开设备A的「送给他」）；
    创建时由用户主动选择其中一种（一级卡片）。
  · 蓝牙 / 点对点 / 广播 是二级卡片，由用户拖拽组合成一条完整自动化：
      - 蓝牙：打开 / 关闭 / 重启
      - 点对点：打开/关闭 送给他、打开/关闭 智连、打开/关闭 听
      - 广播：打开/关闭 广播、打开/关闭 听广播
  · 选设备必须是**当前实际已连接/在线**的设备（每一个可选设备都是一张卡片），
    选了不存在/未连接的设备不允许保存（前端只列真实设备卡片，后端保存时再校验一次）。

这里只放数据与纯函数（归一化 / 校验 / 人话描述），不碰音频设备与网络，方便单测。
"""

from __future__ import annotations

import re
import uuid
from typing import Any

# 一级：自动化类型
KIND_ENVIRONMENT = "environment"
KIND_KEY = "key"
KIND_KEYS = (KIND_ENVIRONMENT, KIND_KEY)
KINDS: tuple[tuple[str, str, str], ...] = (
    (KIND_ENVIRONMENT, "环境自动化", "软件启动 / 连接或断开指定 WiFi 时自动执行"),
    (KIND_KEY, "按键自动化", "点顶部快捷键 1 / 2 / 3 时执行"),
)
KIND_LABELS = {k: label for k, label, _ in KINDS}

TRIGGER_STARTUP = "startup"
# ★ 2.53：环境自动化新增 WiFi 环境触发 —— 连接到指定 WiFi / 断开指定 WiFi。
TRIGGER_WIFI_CONNECTED = "wifi_connected"
TRIGGER_WIFI_DISCONNECTED = "wifi_disconnected"
# ★ 2.54.33：手机自动化「请求加入私域」触发电脑自动化邀请手机加入（电脑端事件触发）。
TRIGGER_ZONE_JOIN_REQUEST = "zone_join_request"
TRIGGER_KEYS = ("startup", TRIGGER_WIFI_CONNECTED, TRIGGER_WIFI_DISCONNECTED,
                TRIGGER_ZONE_JOIN_REQUEST, "shortcut1", "shortcut2", "shortcut3")
ENV_TRIGGER_KEYS = (TRIGGER_STARTUP, TRIGGER_WIFI_CONNECTED, TRIGGER_WIFI_DISCONNECTED,
                    TRIGGER_ZONE_JOIN_REQUEST)
TRIGGERS: tuple[tuple[str, str], ...] = (
    (TRIGGER_STARTUP, "软件启动时"),
    (TRIGGER_WIFI_CONNECTED, "连接到 WiFi"),
    (TRIGGER_WIFI_DISCONNECTED, "断开 WiFi"),
    (TRIGGER_ZONE_JOIN_REQUEST, "收到加入私域请求"),
    ("shortcut1", "快捷键 1"),
    ("shortcut2", "快捷键 2"),
    ("shortcut3", "快捷键 3"),
)
TRIGGER_LABELS = dict(TRIGGERS)

# 二级：模式卡片
MODE_BT = "bt"
MODE_P2P = "p2p"
MODE_BROADCAST = "broadcast"
MODE_MULTI = "multi"
# ★ 2026-12-19 用户：「自动化还要能支持换主题颜色、语言」—— 主题色 / 语言也做成二级卡片。
MODE_THEME = "theme"
MODE_LANG = "lang"
# ★ 2.53：环境自动化要能「接入 WiFi A 自动加入私域 A」，私有域成为可编排的二级卡片。
# ★ 2.54.33：域卡片统一成「域」，动作下拉覆盖公域/私域/本机出声/邀请与请求加入私域。
MODE_ZONE = "zone"
MODE_KEYS = (MODE_BT, MODE_P2P, MODE_BROADCAST, MODE_MULTI, MODE_THEME, MODE_LANG, MODE_ZONE)
MODES: tuple[tuple[str, str, str], ...] = (
    (MODE_BT, "蓝牙", "打开 / 关闭 / 重启"),
    (MODE_P2P, "点对点", "送给它 / 智连 / 听"),
    (MODE_BROADCAST, "广播", "打开 / 关闭 · 预先选择采音设备"),
    (MODE_MULTI, "声音总控", "打开 / 关闭 · 预先设置音频链接线路"),
    (MODE_THEME, "主题色", "切换界面主题色"),
    (MODE_LANG, "语言", "切换界面语言"),
    (MODE_ZONE, "域", "公域 / 私域 / 本机出声 / 邀请或请求加入私域"),
)
MODE_LABELS = {k: label for k, label, _ in MODES}

THEME_COLORS: tuple[tuple[str, str], ...] = (
    ("green", "绿色"),
    ("blue", "蓝色"),
    ("purple", "紫色"),
    ("orange", "橙色"),
)
THEME_COLOR_KEYS = tuple(k for k, _ in THEME_COLORS)
THEME_COLOR_LABELS = dict(THEME_COLORS)

LANGUAGES: tuple[tuple[str, str], ...] = (
    ("zh", "中文"),
    ("en", "English"),
    ("ja", "日本語"),
    ("ko", "한국어"),
)
LANGUAGE_KEYS = tuple(k for k, _ in LANGUAGES)
LANGUAGE_LABELS = dict(LANGUAGES)

# 每个模式卡片可选的「动作」；device_mode=True 表示必须绑定一台设备卡片。
STEP_OPS: dict[str, tuple[tuple[str, str], ...]] = {
    MODE_BT: (
        ("bt_connect", "打开蓝牙"),
        ("bt_disconnect", "关闭蓝牙"),
        ("bt_restart", "重启蓝牙"),
    ),
    MODE_P2P: (
        ("p2p_send_on", "打开 · 送给它"),
        ("p2p_send_off", "关闭 · 送给它"),
        ("p2p_smart_on", "打开 · 智连"),
        ("p2p_smart_off", "关闭 · 智连"),
        ("p2p_listen_on", "打开 · 听它"),
        ("p2p_listen_off", "关闭 · 听它"),
    ),
    MODE_BROADCAST: (
        ("broadcast_on", "打开广播"),
        ("broadcast_off", "关闭广播"),
        ("broadcast_listen_on", "打开 · 听广播"),
        ("broadcast_listen_off", "关闭 · 听广播"),
    ),
    MODE_MULTI: (
        ("multi_on", "打开声音总控"),
        ("multi_off", "关闭声音总控"),
    ),
    MODE_THEME: (
        ("theme_set", "切换主题色"),
    ),
    MODE_LANG: (
        ("lang_set", "切换语言"),
    ),
    MODE_ZONE: (
        ("zone_public_on", "打开域（公域）"),
        ("zone_public_off", "关闭域"),
        ("zone_join", "加入私域"),
        ("zone_leave", "退出私域"),
        ("zone_server_on", "开启本机私域（服务端）"),
        ("zone_server_off", "关闭本机私域（服务端）"),
        ("zone_output_on", "本机出声"),
        ("zone_output_off", "切回激活"),
        ("zone_invite", "邀请指定设备加入私域"),
        ("zone_request_join", "请求电脑邀请加入私域"),
    ),
}
MODE_ZONE_DEVICE_OPS = ("zone_join", "zone_invite", "zone_request_join")
OP_LABELS: dict[str, str] = {op: label for ops in STEP_OPS.values() for op, label in ops}
OP_MODES: dict[str, str] = {op: mode for mode, ops in STEP_OPS.items() for op, _ in ops}
MODE_OPS = {mode: tuple(op for op, _ in ops) for mode, ops in STEP_OPS.items()}

# ★ 2026-12-19 用户：「快捷键点击是启动。再点应当关闭」—— 停止时把每一步换成相反动作，
#   并按相反顺序执行（先开的最后关）。主题色/语言在浏览器侧恢复点击前的偏好，这里跳过。
STOP_OPS: dict[str, str] = {
    "bt_connect": "bt_disconnect",
    "bt_disconnect": "bt_connect",
    "bt_restart": "bt_disconnect",
    "p2p_send_on": "p2p_send_off",
    "p2p_send_off": "p2p_send_on",
    "p2p_smart_on": "p2p_smart_off",
    "p2p_smart_off": "p2p_smart_on",
    "p2p_listen_on": "p2p_listen_off",
    "p2p_listen_off": "p2p_listen_on",
    "broadcast_on": "broadcast_off",
    # broadcast_off / multi_off 本身是关闭动作：停止自动化时无需再反向打开
    # （旧版方案里它们没有保存采音设备 / 线路，反向打开会必然失败）。
    "broadcast_listen_on": "broadcast_listen_off",
    "broadcast_listen_off": "broadcast_listen_on",
    "multi_on": "multi_off",
    # ★ 2.53：私域动作的关闭版本；zone_leave / zone_server_off 本身是关闭动作，无反向动作。
    "zone_join": "zone_leave",
    "zone_server_on": "zone_server_off",
    # ★ 2.54.33：公域与域角色动作
    "zone_public_on": "zone_public_off",
    "zone_output_on": "zone_output_off",
}

MAX_RULES = 64
MAX_STEPS = 16
WIFI_SSID_MAX = 64


def normalize_ssid(raw: Any) -> str:
    """WiFi 名称（SSID）：去掉首尾空白，最长 64 字符。"""
    return str(raw or "").strip()[:WIFI_SSID_MAX]

# ★ 2026-12-19 用户：「快捷键允许备注了，那应当用备注替换快捷键原本的名字。
#   备注限制在中文5字以下英文10字以下」。
NAME_MAX_CJK = 5
NAME_MAX_EN = 10
_CJK_RE = re.compile(r"[\u3400-\u9fff]")


def normalize_name(raw: Any, *, strict: bool = False) -> str:
    """备注/快捷键名：压缩空白；含中文时最多 5 个字，纯英文（非中文）最多 10 个字符。"""
    text = " ".join(str(raw or "").split())
    if not text:
        return ""
    limit = NAME_MAX_CJK if _CJK_RE.search(text) else NAME_MAX_EN
    if len(text) > limit:
        if strict:
            raise ValueError("备注最多中文 %d 个字 / 英文 %d 个字符（现在 %d 个）"
                             % (NAME_MAX_CJK, NAME_MAX_EN, len(text)))
        text = text[:limit].strip()
    return text


def normalize_theme_color(raw: Any, *, strict: bool = False) -> str:
    text = str(raw or "").strip().lower()
    if text in THEME_COLOR_KEYS:
        return text
    if strict and text:
        raise ValueError("主题色只能是：绿色 / 蓝色 / 紫色 / 橙色")
    return "blue"


def normalize_language(raw: Any, *, strict: bool = False) -> str:
    text = str(raw or "").strip().lower()
    if text in LANGUAGE_KEYS:
        return text
    # 「中文 / 简体中文 / chinese」这类也认
    if text in ("cn", "zh-cn", "chinese", "中文", "简体中文"):
        return "zh"
    if text in ("english", "en-us", "英文"):
        return "en"
    if text in ("jp", "japanese", "日语", "日文"):
        return "ja"
    if text in ("kr", "korean", "韩语", "韩文"):
        return "ko"
    if strict and text:
        raise ValueError("语言只能是：中文 / English / 日本語 / 한국어")
    return "zh"

# 旧版（v2.52.21 第一版自动化）扁平 action → 新步骤的兼容映射
_LEGACY_ACTION = {
    "bt_connect": (MODE_BT, "bt_connect"),
    "p2p_send": (MODE_P2P, "p2p_send_on"),
    "p2p_listen": (MODE_P2P, "p2p_listen_on"),
}


def normalize_trigger(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text in ("startup", "start", "boot", "启动", "软件启动时"):
        return TRIGGER_STARTUP
    if text in ("wifi_connected", "wifi_connect", "wifi_on", "wifi", "连接到wifi", "连接到 wifi", "连接wifi", "接入wifi"):
        return TRIGGER_WIFI_CONNECTED
    if text in ("wifi_disconnected", "wifi_disconnect", "wifi_off", "断开wifi", "断开 wifi", "离开wifi"):
        return TRIGGER_WIFI_DISCONNECTED
    if text in ("zone_join_request", "join_request", "zone_join_req", "收到加入私域请求", "请求加入私域"):
        return TRIGGER_ZONE_JOIN_REQUEST
    if text in ("shortcut1", "shortcut_1", "key1", "快捷键1", "快捷键 1"):
        return "shortcut1"
    if text in ("shortcut2", "shortcut_2", "key2", "快捷键2", "快捷键 2"):
        return "shortcut2"
    if text in ("shortcut3", "shortcut_3", "key3", "快捷键3", "快捷键 3"):
        return "shortcut3"
    return text if text in TRIGGER_KEYS else ""


def kind_for_trigger(trigger: str) -> str:
    return KIND_ENVIRONMENT if trigger in ENV_TRIGGER_KEYS else KIND_KEY


def normalize_kind(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text in ("environment", "env", "startup", "环境", "环境自动化"):
        return KIND_ENVIRONMENT
    if text in ("key", "shortcut", "hotkey", "按键", "按键自动化"):
        return KIND_KEY
    return text if text in KIND_KEYS else ""


def normalize_mode(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text in ("bt", "bluetooth", "蓝牙"):
        return MODE_BT
    if text in ("p2p", "point", "点对点"):
        return MODE_P2P
    if text in ("broadcast", "radio", "广播"):
        return MODE_BROADCAST
    if text in ("multi", "multiout", "multi_out", "声音总控", "多耳机"):
        return MODE_MULTI
    if text in ("zone", "private", "privatedomain", "私域"):
        return MODE_ZONE
    return text if text in MODE_KEYS else ""


def _as_bool(value: Any, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value or "").strip().lower()
    if not text:
        return default
    return text in ("1", "true", "yes", "on", "开", "是")


def _norm_capture_devices(raw: Any) -> list[str]:
    values = raw if isinstance(raw, list) else ([] if raw in (None, "") else [raw])
    out: list[str] = []
    for item in values:
        if isinstance(item, dict):
            text = str(item.get("device") or item.get("name") or "").strip()
        else:
            text = str(item or "").strip()
        text = text[:160]
        if text and text not in out:
            out.append(text)
    return out[:8]


def normalize_lines(raw: Any, *, strict: bool = False) -> list[dict[str, Any]]:
    """声音总控的「音频链接线路」：每条 = 输出设备 + 音源（桌面混音 / App）。"""
    if not isinstance(raw, list):
        if strict and raw not in (None, []):
            raise ValueError("声音总控音频线路必须是列表")
        return []
    out: list[dict[str, Any]] = []
    seen: set[tuple] = set()
    for item in raw[:32]:
        if not isinstance(item, dict):
            if strict:
                raise ValueError("每条音频线路必须是对象")
            continue
        device = str(item.get("device") or item.get("device_name") or "").strip()[:160]
        if not device:
            if strict:
                raise ValueError("声音总控线路必须选择输出设备卡片")
            continue
        kind = str(item.get("source_kind") or item.get("kind") or "desktop").strip().lower()
        if kind not in ("desktop", "app"):
            if strict:
                raise ValueError("声音总控线路音源只能是：桌面混音 或 正在播放的 App")
            kind = "desktop"
        try:
            pid = int(item.get("pid") or 0)
        except (TypeError, ValueError):
            pid = 0
        if kind == "app" and pid <= 0:
            if strict:
                raise ValueError("声音总控线路选了 App 音源，但没有有效的进程号")
            kind = "desktop"
        source_name = str(item.get("source_name") or item.get("name") or "").strip()[:80]
        if kind == "desktop":
            pid = 0
            source_name = source_name or "本机桌面混音"
        key = (device.casefold(), kind, pid)
        if key in seen:
            continue
        seen.add(key)
        out.append({"device": device, "device_name": device,
                    "source_kind": kind, "pid": pid, "source_name": source_name})
    return out[:16]


def normalize_step(raw: Any, *, strict: bool = False) -> dict[str, Any] | None:
    """收敛一个二级卡片步骤：{id, mode, op, device, device_name, capture_devices, lines}。"""
    if not isinstance(raw, dict):
        if strict:
            raise ValueError("每个步骤必须是卡片对象")
        return None
    mode = normalize_mode(raw.get("mode"))
    if not mode:
        if strict:
            raise ValueError("步骤模式只能是：蓝牙 / 点对点 / 广播 / 声音总控")
        return None
    op = str(raw.get("op") or "").strip().lower()
    if op not in MODE_OPS.get(mode, ()):
        if strict:
            raise ValueError("「%s」卡片不支持动作：%s" % (MODE_LABELS.get(mode, mode), op or "（空）"))
        return None
    device = str(raw.get("device") or "").strip()[:160]
    device_name = str(raw.get("device_name") or "").strip()[:160] or device
    capture_devices: list[str] = []
    lines: list[dict[str, Any]] = []
    theme_color = ""
    language = ""
    if mode in (MODE_BT, MODE_P2P) or (mode == MODE_ZONE and op in MODE_ZONE_DEVICE_OPS):
        if not device and not device_name:
            if strict:
                raise ValueError("「%s」步骤必须选择一台设备卡片" % MODE_LABELS[mode])
            return None
        if not device:
            device = device_name
        if not device_name:
            device_name = device
    elif mode == MODE_ZONE:
        device = ""
        device_name = ""
    elif mode == MODE_BROADCAST:
        # 广播：频道级动作，但「打开广播」必须预先选好采音设备（可以多选，混成一路）。
        device = ""
        device_name = ""
        capture_devices = _norm_capture_devices(
            raw.get("capture_devices")
            or raw.get("capture")
            or raw.get("devices")
            or (raw.get("device") if op == "broadcast_on" else None))
        if op == "broadcast_on" and not capture_devices and strict:
            raise ValueError("「广播」打开动作必须预先选择采音设备卡片")
    elif mode == MODE_MULTI:
        # 声音总控：必须预先设置音频链接线路（输出设备 + 音源）。
        device = ""
        device_name = ""
        lines = normalize_lines(raw.get("lines") or raw.get("routes") or [], strict=strict)
        if op == "multi_on" and not lines and strict:
            raise ValueError("「声音总控」打开动作必须预先设置音频链接线路（输出设备 + 音源）")
    elif mode == MODE_THEME:
        device = ""
        device_name = ""
        raw_color = raw.get("theme_color") or raw.get("color") or raw.get("value")
        if strict and not str(raw_color or "").strip():
            raise ValueError("「主题色」卡片必须选择要切换成的主题色")
        theme_color = normalize_theme_color(raw_color, strict=strict)
    elif mode == MODE_LANG:
        device = ""
        device_name = ""
        raw_lang = raw.get("language") or raw.get("lang") or raw.get("value")
        if strict and not str(raw_lang or "").strip():
            raise ValueError("「语言」卡片必须选择要切换成的语言")
        language = normalize_language(raw_lang, strict=strict)
    return {
        "id": str(raw.get("id") or "").strip()[:32] or uuid.uuid4().hex[:8],
        "mode": mode,
        "op": op,
        "device": device,
        "device_name": device_name,
        "capture_devices": capture_devices,
        "lines": lines,
        "theme_color": theme_color,
        "language": language,
    }


def normalize_rule(raw: Any, *, strict: bool = False) -> dict[str, Any] | None:
    """把一条自动化收敛成固定结构；strict=True 时非法输入抛 ValueError。"""
    if not isinstance(raw, dict):
        if strict:
            raise ValueError("每条自动化必须是一个对象")
        return None

    kind = normalize_kind(raw.get("kind"))
    trigger = normalize_trigger(raw.get("trigger"))
    steps_raw = raw.get("steps")
    was_legacy = False

    # 兼容第一版扁平规则 {trigger, action, target}
    if steps_raw is None and raw.get("action"):
        legacy_action = str(raw.get("action") or "").strip().lower()
        mapped = _LEGACY_ACTION.get(legacy_action)
        if mapped is not None:
            was_legacy = True
            mode, op = mapped
            target = str(raw.get("target") or "").strip()[:160]
            steps_raw = [{"mode": mode, "op": op,
                          "device": target, "device_name": target}]

    # ★ 2026-12-19（第二轮）：新建自动化必须由用户主动选一级卡片（环境/按键），
    #   接口严格模式下不接受"只给步骤不选一级卡片"；读旧配置仍允许按 trigger 推断。
    if strict and not kind and not was_legacy:
        raise ValueError("请先选择一级卡片：环境自动化 或 按键自动化")

    if not kind and trigger:
        kind = kind_for_trigger(trigger)
    if kind and not trigger:
        trigger = TRIGGER_STARTUP if kind == KIND_ENVIRONMENT else ""
    if not kind:
        if strict:
            raise ValueError("请先选择一级卡片：环境自动化 或 按键自动化")
        return None
    if kind == KIND_ENVIRONMENT:
        if not trigger:
            trigger = TRIGGER_STARTUP
        if trigger not in ENV_TRIGGER_KEYS:
            if strict:
                raise ValueError("环境自动化只能由「软件启动 / 连接到 WiFi / 断开 WiFi」触发，不能绑定快捷键")
            trigger = TRIGGER_STARTUP
    else:
        if trigger in ENV_TRIGGER_KEYS or not trigger:
            if strict:
                raise ValueError("按键自动化必须选择快捷键 1 / 2 / 3，不能设为环境触发")
            return None
        if trigger not in ("shortcut1", "shortcut2", "shortcut3"):
            if strict:
                raise ValueError("按键自动化必须选择快捷键 1 / 2 / 3")
            return None
    wifi_ssid = normalize_ssid(raw.get("wifi_ssid") or raw.get("ssid") or raw.get("wifi"))
    if kind == KIND_ENVIRONMENT and trigger in (TRIGGER_WIFI_CONNECTED, TRIGGER_WIFI_DISCONNECTED):
        if not wifi_ssid:
            if strict:
                raise ValueError("WiFi 触发的环境自动化必须填写 WiFi 名称（SSID）")
            return None
    else:
        wifi_ssid = ""

    if not isinstance(steps_raw, list) or not steps_raw:
        if strict:
            raise ValueError("至少要拖入一张二级卡片（蓝牙 / 点对点 / 广播）组成自动化流程")
        return None
    if strict and len(steps_raw) > MAX_STEPS:
        raise ValueError("一条自动化最多 %d 个步骤" % MAX_STEPS)

    steps: list[dict[str, Any]] = []
    seen_step_ids: set[str] = set()
    for item in steps_raw:
        step = normalize_step(item, strict=strict)
        if step is None:
            continue
        if step["id"] in seen_step_ids:
            step["id"] = uuid.uuid4().hex[:8]
        seen_step_ids.add(step["id"])
        steps.append(step)
        if len(steps) >= MAX_STEPS:
            break
    if not steps:
        if strict:
            raise ValueError("至少要保留一张有效的二级卡片")
        return None

    rule_id = str(raw.get("id") or "").strip()[:32] or uuid.uuid4().hex[:8]
    name = normalize_name(raw.get("name"), strict=strict)
    return {
        "id": rule_id,
        "name": name,
        "enabled": _as_bool(raw.get("enabled", True), True),
        "kind": kind,
        "trigger": trigger,
        "wifi_ssid": wifi_ssid,
        "steps": steps,
    }


def normalize_rules(raw: Any, *, strict: bool = False) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        if strict and raw not in (None, []):
            raise ValueError("automations 必须是列表")
        return []
    if strict and len(raw) > MAX_RULES:
        raise ValueError("自动化最多 %d 条" % MAX_RULES)
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in raw:
        rule = normalize_rule(item, strict=strict)
        if rule is None:
            continue
        if rule["id"] in seen_ids:
            rule["id"] = uuid.uuid4().hex[:8]
        seen_ids.add(rule["id"])
        out.append(rule)
        if len(out) >= MAX_RULES:
            break
    return out


def stop_steps(rule: dict[str, Any] | None) -> list[dict[str, Any]]:
    """把一条规则的步骤换成「关闭/还原」版本（逆序 + 相反动作）。

    主题色/语言由浏览器侧恢复点击前的偏好，这里不生成服务端动作。
    """
    if not isinstance(rule, dict):
        return []
    out: list[dict[str, Any]] = []
    for step in reversed(rule.get("steps") or []):
        if not isinstance(step, dict):
            continue
        mode = str(step.get("mode") or "")
        if mode in (MODE_THEME, MODE_LANG):
            continue
        op = str(step.get("op") or "")
        stop_op = STOP_OPS.get(op)
        if not stop_op:
            continue
        out.append(dict(step, op=stop_op))
    return out


def describe_step(step: dict[str, Any] | None) -> str:
    if not isinstance(step, dict):
        return ""
    mode = MODE_LABELS.get(str(step.get("mode") or ""), str(step.get("mode") or ""))
    op = OP_LABELS.get(str(step.get("op") or ""), str(step.get("op") or ""))
    mode_key = str(step.get("mode") or "")
    if mode_key == MODE_THEME:
        color = THEME_COLOR_LABELS.get(str(step.get("theme_color") or ""), str(step.get("theme_color") or ""))
        return "%s · %s → %s" % (mode, op, color)
    if mode_key == MODE_LANG:
        lang = LANGUAGE_LABELS.get(str(step.get("language") or ""), str(step.get("language") or ""))
        return "%s · %s → %s" % (mode, op, lang)
    if mode_key == MODE_BROADCAST:
        caps = [str(x) for x in (step.get("capture_devices") or []) if str(x).strip()]
        return "%s · %s%s" % (mode, op, ("（采音：" + "、".join(caps) + "）") if caps else "")
    if mode_key == MODE_ZONE:
        if str(step.get("op") or "") in MODE_ZONE_DEVICE_OPS:
            dev = str(step.get("device_name") or step.get("device") or "").strip()
            return "%s · %s → %s" % (mode, op, dev or "?")
        return "%s · %s" % (mode, op)
    device = str(step.get("device_name") or step.get("device") or "").strip()
    return "%s · %s → %s" % (mode, op, device)


# ★ 2.54.33：电脑端「域」动作 → 手机端已有/新增动作。
# 私域加入不再从电脑「加入私域」硬映射成手机「打开公域」；手机加入私域走
# 「请求电脑邀请（zone_request_join）→ 电脑自动化邀请 → 白名单自动同意」。
_PHONE_ZONE_OPS = {
    "zone_public_on": "zone_on",
    "zone_public_off": "zone_off",
    "zone_server_on": "zone_server_on",
    "zone_server_off": "zone_server_off",
    "zone_output_on": "zone_output_on",
    "zone_output_off": "zone_output_off",
    "zone_request_join": "zone_request_join",
}
_PHONE_BROADCAST_OPS = {"broadcast_listen_on": "listen_broadcast_on",
                        "broadcast_listen_off": "listen_broadcast_off"}


def to_phone_rule(rule: Any) -> dict[str, Any] | None:
    """把电脑端一条自动化转成手机端可执行格式（★ 2.54.17 / 2.54.33）。

    手机端只支持：触发 = 软件启动 / 连接 WiFi / 断开 WiFi（不支持快捷键与电脑事件）；
    步骤 = 点对点 / 广播 / 域 / 音源。电脑端独有的蓝牙 / 声音总控 / 主题色 / 语言
    以及对不上的触发会被跳过；没有任何可执行步骤时返回 None。
    """
    norm = normalize_rule(rule)
    if not norm:
        return None
    trig = str(norm.get("trigger") or "")
    if trig not in ENV_TRIGGER_KEYS or trig == TRIGGER_ZONE_JOIN_REQUEST:
        return None
    steps: list[dict[str, Any]] = []
    for raw in norm.get("steps") or []:
        mode = str(raw.get("mode") or "")
        op = str(raw.get("op") or "")
        if mode == MODE_P2P:
            device = str(raw.get("device") or raw.get("device_name") or "").strip()
            if not device or op not in MODE_OPS.get(MODE_P2P, ()):
                continue
            steps.append({"mode": "p2p", "op": op, "device": device,
                          "device_name": str(raw.get("device_name") or device)})
        elif mode == MODE_BROADCAST:
            out_op = _PHONE_BROADCAST_OPS.get(op, op)
            if out_op not in ("broadcast_on", "broadcast_off",
                              "listen_broadcast_on", "listen_broadcast_off"):
                continue
            steps.append({"mode": "broadcast", "op": out_op,
                          "device": "", "device_name": ""})
        elif mode == MODE_ZONE:
            out_op = _PHONE_ZONE_OPS.get(op)
            if not out_op:
                # zone_join / zone_leave / zone_invite：手机不直接做私域加入/邀请。
                continue
            if out_op == "zone_request_join":
                device = str(raw.get("device") or raw.get("device_name") or "").strip()
                if not device:
                    continue
                steps.append({"mode": "zone", "op": out_op, "device": device,
                              "device_name": str(raw.get("device_name") or device)})
            else:
                steps.append({"mode": "zone", "op": out_op,
                              "device": "", "device_name": ""})
        # 蓝牙 / 声音总控 / 主题色 / 语言：手机端没有对应能力，忽略。
    if not steps:
        return None
    return {
        "id": str(norm.get("id") or ""),
        "name": str(norm.get("name") or ""),
        "enabled": bool(norm.get("enabled", True)),
        "trigger": trig,
        "wifi_ssid": str(norm.get("wifi_ssid") or "") if trig.startswith("wifi_") else "",
        "steps": steps,
    }


def describe_rule(rule: dict[str, Any] | None) -> str:
    """一行中文说明，给日志/快捷键提示用。"""
    if not isinstance(rule, dict):
        return ""
    trigger_key = str(rule.get("trigger") or "")
    trigger = TRIGGER_LABELS.get(trigger_key, trigger_key)
    if trigger_key in (TRIGGER_WIFI_CONNECTED, TRIGGER_WIFI_DISCONNECTED):
        ssid = normalize_ssid(rule.get("wifi_ssid"))
        if ssid:
            trigger += "「%s」" % ssid
    steps = [describe_step(s) for s in (rule.get("steps") or [])]
    text = "%s：%s" % (trigger, " → ".join(x for x in steps if x))
    label = str(rule.get("name") or "").strip()
    if label:
        text += "（%s）" % label
    return text


def rule_uses_bluetooth(rule: dict[str, Any]) -> bool:
    return any(str(s.get("mode") or "") == MODE_BT for s in (rule.get("steps") or []) if isinstance(s, dict))


def choices() -> dict[str, Any]:
    """前端渲染一级/二级卡片与动作下拉用；顺序固定。"""
    return {
        "kinds": [{"value": k, "label": label, "hint": hint} for k, label, hint in KINDS],
        "modes": [{"value": k, "label": label, "hint": hint} for k, label, hint in MODES],
        "triggers": [{"value": k, "label": v} for k, v in TRIGGERS],
        "env_triggers": [{"value": k, "label": v} for k, v in TRIGGERS
                         if k in ENV_TRIGGER_KEYS],
        "ops": {mode: [{"value": op, "label": label} for op, label in ops]
                for mode, ops in STEP_OPS.items()},
        "theme_colors": [{"value": k, "label": v} for k, v in THEME_COLORS],
        "languages": [{"value": k, "label": v} for k, v in LANGUAGES],
        "name_limits": {"cjk": NAME_MAX_CJK, "en": NAME_MAX_EN},
    }
