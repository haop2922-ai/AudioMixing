"""路由目标选择相关的纯函数（从 engine.py 拆出，旧入口继续由 engine 转发）。"""

from __future__ import annotations

import math
import uuid

from . import proto
from .net.discovery import short_id


def codec_for_target(codec: int, platform: str, opus_capable: bool) -> int:
    """★ 2.44.1（#3）：给一台目标挑实际编码。

    Android 只有 PCM16 解码器；2.31.1 起信标带 ``opus:1``，才允许发 Opus。
    老手机/没声明 opus 的一律强制 PCM16，避免"端口通、包在发、手机全丢"。
    PC↔PC 不受影响，仍按配置的 codec。

    ★ 2.72（用户第 4 条）：域内多设备出声时音质下降加剧 —— 根因之一是电脑默认把
    ``pcm_s16``（1.5 Mbps/路）发给手机，域里 3~4 台设备就是十几 Mbps UDP，Wi-Fi
    直接拥塞、丢包顿挫。只要手机声明能解 Opus（信标 ``opus:1``），默认 PCM16 也自动
    升成 Opus（192 kbps 档按协商档位走，仍比 PCM 小约 8 倍）。
    """
    if str(platform or '').strip().lower().startswith('android'):
        if opus_capable:
            # 能解 Opus 的安卓端：PCM16/Opus 都发 Opus（其余不认识的编码仍退回 PCM16）。
            if codec in (proto.CODEC_PCM_S16, proto.CODEC_OPUS):
                return proto.CODEC_OPUS
            return proto.CODEC_PCM_S16
        return proto.CODEC_PCM_S16
    return codec


def frames_for_target(frames: int, codec: int, platform: str) -> int:
    """★ 2.46.3：Android 的 PCM16 接收端只认 480 帧/包（负载 1920 字节）。

    AudioRecv 对 ``plen > 1920`` 的 PCM16 包直接判 badFrames 丢弃；2.42.3 的
    「流畅」档一包 960 帧（3840 字节），于是整条链路"包在发、手机全丢"。
    Opus 包在手机端会解码后重新切成 480 帧，所以仍可用 960 帧。
    """
    if str(platform or '').strip().lower().startswith('android') \
            and int(codec) == proto.CODEC_PCM_S16:
        return 480
    return int(frames)



SELF_KEYWORDS = ('self', '*self*', '@self', 'me', '本机', '自己')


def is_self_token(token: str, node_id: str, name: str) -> bool:
    t = (token or "").strip().lower()
    return t in SELF_KEYWORDS or t == node_id.lower() or t == short_id(node_id) or t == name.lower()


def normalize_route(raw: dict, *, author_id: str = '', author_name: str = '',
                   node_id: str = '', default_codec: str = 'pcm_s16') -> dict:
    """纯路由归一化（从 AudioMixingNode._normalize_route 拆出，保持原行为）。"""
    def as_list(value):
        if value is None or value == '':
            return ['*']
        if isinstance(value, str):
            return [value]
        try:
            return [str(v) for v in value]
        except TypeError:
            return [str(value)]

    def resolve(tokens):
        if not author_id:
            return tokens
        out = []
        for token in tokens:
            if is_self_token(token, author_id, author_name):
                out.append(author_id)
            else:
                out.append(token)
        return out

    def as_gain(value):
        try:
            gain = float(value)
        except (TypeError, ValueError):
            return 1.0
        if not math.isfinite(gain):
            return 1.0
        return max(0.0, min(gain, 8.0))

    def as_text(value):
        if value not in (None, ''):
            return str(value)
        return ''

    origin = str(raw.get('origin') or '') or author_id or node_id
    return {'id': str(raw.get('id') or uuid.uuid4().hex[:8]), 'from': resolve(as_list(raw.get('from'))), 'to': resolve(as_list(raw.get('to'))), 'gain': as_gain(raw.get('gain', 1.0)), 'mute': bool(raw.get('mute', False)), 'codec': str(raw.get('codec') or default_codec), 'source_device': as_text(raw.get('source_device')), 'sink_device': as_text(raw.get('sink_device')), 'label': str(raw.get('label') or ''), 'origin': origin, 'auto': bool(raw.get('auto', False))}
