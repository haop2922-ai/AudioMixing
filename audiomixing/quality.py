"""三档「性能预算」：流畅 / 均衡 / 高音质。

用户的原话（2026-11-18）把这个功能钉死在"性能预算"上，不是"延迟换音质"：

* **流畅**：让老机器/低配机器跑得动 —— 降采样率或编码复杂度、减缓冲与线程开销，
  宁可音质一般，也要 CPU 占用低、不容易卡。不是单纯为压延迟。
* **均衡**：默认档，等同于 2.42.2 及以前的行为，绝大多数机器用这个。
* **高音质**：主动吃性能换音质 —— 提码率、提高编码复杂度与重采样质量、加大缓冲，
  允许 CPU 占用上去。

三档本质是"同一条链路给多少性能预算"，延迟只是副作用之一。两端的档位各自可设，
不一致时**按较低那档协商生效**（谁的性能预算低就听谁的），协商结果进信标。

这里只放数据与纯函数，不碰音频设备，方便单测。

实测基准（本机 2026-11-18，48k 立体声 44.1k→48k 重采样，单核百分比；
抖动缓冲的「起点」就是稳态延迟量级）::

    档位    重采样 CPU     抖动缓冲起点   缓冲区间
    流畅    ≈ 8%          40 ms         40–150 ms
    均衡    ≈ 18%         50 ms         40–250 ms
    高音质  ≈ 28%         65 ms         50–300 ms

★ 2.49（参考 SonoBus 的 Auto 抖动缓冲）：上限不是稳态延迟，而是"链路真的卡时最多能
加深到多少"。Wi-Fi 的空口竞争、DTIM 攒包、蓝牙共存都会让包晚到 100ms 以上，
旧上限（90/150/200）会被顶满仍然卡；干净链路上目标仍从档位起点起步，延迟不变。
★ 2.54.16：下限从 20/25ms 提到 40/50ms —— 20ms 一包的流半包余量只有 20ms，
目标收到底后包间隙里几毫秒抖动就会欠载（极小失音），重采样还会为追深度持续变调。

Opus 码率/复杂度只在 codec=opus 时生效；PCM16 是无损的，码率由采样格式决定，
所以三档在 PCM 下主要差在帧长（包数）、抖动缓冲与重采样质量。
"""

from __future__ import annotations

from typing import Any

#: 默认档。老配置里没有这个键 → 均衡（默认档）。
DEFAULT = "balanced"

#: 档位顺序（0 最低预算）。协商取较小值就靠这个顺序。
ORDER = ("smooth", "balanced", "high")

#: 每个档位的真实旋钮。所有值都接到现有实现上，没有"只写在面板上"的装饰参数。
PRESETS: dict[str, dict[str, Any]] = {
    # 老机器：20ms 一包（包数减半）+ 更便宜的编码/重采样 + 更浅的抖动缓冲。
    "smooth": {
        "label": "流畅",
        "rank": 0,
        "hint": "老机器/低配机器选这个：CPU 占用最低，偶尔网络抖动时宁可音质一般也不卡。",
        "frames_per_packet": 960,      # 20ms @48k，包数减半
        "jitter_start_ms": 40.0,
        "jitter_min_ms": 40.0,
        "jitter_max_ms": 150.0,
        "opus_bitrate": 64000,
        "opus_complexity": 2,
        "resample_zero_crossings": 8,  # 重采样抽头更少 = CPU 更低
    },
    # 默认：10ms 一包，50/40/250 —— 下限保证一个 20ms 包周期的余量，避免包间隙欠载。
    "balanced": {
        "label": "均衡",
        "rank": 1,
        "hint": "默认档，大多数机器用这个：10ms 一包，低延迟优先。",
        "frames_per_packet": 480,
        "jitter_start_ms": 50.0,
        "jitter_min_ms": 40.0,
        "jitter_max_ms": 250.0,
        "opus_bitrate": 128000,
        "opus_complexity": 6,
        "resample_zero_crossings": 16,
    },
    # 机器够好：更高码率与编码复杂度、更贵的重采样、稍深的缓冲换稳定与音质。
    "high": {
        "label": "高音质",
        "rank": 2,
        "hint": "机器够好选这个：主动吃性能换音质，CPU 占用会上去。",
        "frames_per_packet": 480,
        "jitter_start_ms": 65.0,
        "jitter_min_ms": 50.0,
        "jitter_max_ms": 300.0,
        "opus_bitrate": 192000,
        "opus_complexity": 10,
        "resample_zero_crossings": 24,
    },
}


def normalize(value: Any) -> str:
    """任何输入都收敛到一个合法档位名；认不出 = 均衡（老配置/坏配置不改变现有听感）。"""
    text = str(value or "").strip().lower()
    return text if text in PRESETS else DEFAULT


#: ★ 2.46.13：「自动」是默认策略，不是第四个档位 —— 系统按下面的信号自己选
#: smooth / balanced / high，手动三档只作为排障兜底。
AUTO = "auto"

#: 自动判定的阈值。写在这里而不是散在引擎里，单测和诊断页能读到同一份口径。
AUTO_CPU_HIGH = 0.85        # 系统 CPU 持续高于 85% → 流畅
AUTO_CPU_LOW = 0.55         # 低于 55% 才允许升到高音质
AUTO_OUT_LOSS_HIGH = 2.0    # 对端上报的丢包率（%）高于 2% → 流畅
AUTO_IN_BAD_HIGH = 1.0      # 本机接收迟到/欠载率（%）高于 1% → 加深缓冲
AUTO_CLEAN = 0.2            # 低于 0.2% 才算干净
AUTO_CPU_IN_BAD_MAX = 0.75  # 接收卡顿时 CPU 超过 75% 就不再加缓冲


def auto_choice(signals: dict[str, Any] | None = None) -> tuple[str, str]:
    """自动档的判定：返回 (档位, 人话原因)。

    三档本质是性能预算，所以自动判定看的是「现在缺什么」：
      · CPU 吃紧 / 对端丢包 → 流畅（低预算，先把声音稳住）；
      · 本机接收迟到、欠载 → 高音质（更深缓冲），但 CPU 已经偏高时保持均衡；
      · 链路干净、CPU 有余量、而且真的在用 Opus → 高音质（码率才有意义）；
      · 其余一律均衡。PCM16 是无损的，没有 Opus 时升到高音质并不会更好听。
    """
    signals = signals or {}
    active = bool(signals.get("active"))
    if not active:
        return "balanced", "当前没有音频在流，按均衡待机"
    cpu = signals.get("cpu_load")
    try:
        cpu = float(cpu) if cpu is not None else None
    except (TypeError, ValueError):
        cpu = None
    try:
        out_loss = float(signals.get("out_loss_pct") or 0.0)
    except (TypeError, ValueError):
        out_loss = 0.0
    try:
        in_bad = max(float(signals.get("in_late_pct") or 0.0),
                     float(signals.get("in_underrun_pct") or 0.0))
    except (TypeError, ValueError):
        in_bad = 0.0
    cpu_high = cpu is not None and cpu >= AUTO_CPU_HIGH
    # ★ 2026-11-30（用户决定）：CPU 读数拿不到时按「有余量」处理，允许升到高音质。
    #   之前审计曾改成保守（读不到就不升），但那会让采集失败的机器永远停在均衡；
    #   用户明确选择保留升档能力，所以这里恢复 fail-open。
    cpu_low = cpu is None or cpu <= AUTO_CPU_LOW
    opus = bool(signals.get("opus"))
    if cpu_high:
        return "smooth", "CPU 持续高于 %d%%，先降档保流畅" % round(AUTO_CPU_HIGH * 100)
    if out_loss >= AUTO_OUT_LOSS_HIGH:
        return "smooth", "对端上报丢包 %.1f%%，降档保稳定" % out_loss
    if in_bad >= AUTO_IN_BAD_HIGH:
        if cpu is not None and cpu > AUTO_CPU_IN_BAD_MAX:
            return "balanced", "本机接收有卡顿，但 CPU 已偏高，保持均衡"
        return "high", "本机接收迟到/欠载 %.1f%%，加深缓冲" % in_bad
    if opus and cpu_low and out_loss <= AUTO_CLEAN and in_bad <= AUTO_CLEAN:
        return "high", "链路干净、CPU 有余量，Opus 提档"
    if opus:
        return "balanced", "链路或 CPU 还不够稳，保持均衡"
    return "balanced", "PCM16 无损，按均衡最划算"


def profile(name: Any) -> dict[str, Any]:
    """取某一档的完整参数（返回副本，调用方随便改）。"""
    return dict(PRESETS[normalize(name)])


def rank(name: Any) -> int:
    return int(PRESETS[normalize(name)]["rank"])


def negotiate(local: Any, remote: Any) -> str:
    """两端协商：按**较低**那档生效。

    `remote` 为空/未知（老版本信标里没有这个键）时按"它等同于均衡"处理 ——
    老版本的听感就是均衡，这样既不会把新端无谓地降档，也不会假装对方支持高音质。
    """
    a = normalize(local)
    b = normalize(remote) if remote not in (None, "") else DEFAULT
    return a if rank(a) <= rank(b) else b


def label(name: Any) -> str:
    return str(PRESETS[normalize(name)]["label"])


def describe(name: Any, effective: str | None = None) -> str:
    """面板上的一行人话（含协商结果）。"""
    name = normalize(name)
    p = PRESETS[name]
    text = "%s（%s）" % (p["label"], p["hint"])
    if effective and normalize(effective) != name:
        text += " 本次协商生效：%s。" % label(effective)
    return text


def params(name: Any) -> dict[str, Any]:
    """给诊断/测试用的扁平参数表（数值原样，不做四舍五入）。"""
    p = profile(name)
    return {
        "preset": normalize(name),
        "label": p["label"],
        "rank": p["rank"],
        "frames_per_packet": p["frames_per_packet"],
        "jitter_start_ms": p["jitter_start_ms"],
        "jitter_min_ms": p["jitter_min_ms"],
        "jitter_max_ms": p["jitter_max_ms"],
        "opus_bitrate": p["opus_bitrate"],
        "opus_complexity": p["opus_complexity"],
        "resample_zero_crossings": p["resample_zero_crossings"],
    }
