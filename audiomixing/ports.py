"""Startup port guard: never start on ports held by another app.

Why this exists (2026-11-01 user report): a second, separately built app derived
from Audio Mixing uses the same default ports. Both sockets set ``SO_REUSEADDR``,
so on Windows both binds succeed and the two programs fight over the same UDP
port; in the field both died. The engine itself cannot see this because
``SO_REUSEADDR`` deliberately allows sharing.

This module is called *before* the engine starts. It probes each configured port
with an **exclusive** bind and, when a port is taken, picks the next free one.
The caller updates the config and tells the user the new ports (the phone needs
to be set to the same discovery/audio ports).

Only the launcher uses this; unit tests pass ``save=False`` so the user's real
config is never touched.
"""

from __future__ import annotations

import socket
import sys
from typing import Any

TCP = "tcp"
UDP = "udp"
_MAX_SPAN = 200
# ★ 2.59.24（审查第 8 条）：配置加载 / 面板 / CLI / 端口守卫共用同一套边界。
MIN_PORT = 1024
MAX_PORT = 65534
MAX_WEB_PORT = 65533      # web_port + 1 也必须是合法 TCP 端口
MAX_AUDIO_PORT = 65533    # 需要留一个端口给 broadcast_port = audio_port + 1


def valid_udp_port(port: Any) -> bool:
    try:
        if isinstance(port, bool):
            return False
        value = int(port)
    except (TypeError, ValueError):
        return False
    return MIN_PORT <= value <= MAX_PORT


def valid_audio_port(port: Any) -> bool:
    try:
        if isinstance(port, bool):
            return False
        value = int(port)
    except (TypeError, ValueError):
        return False
    return MIN_PORT <= value <= MAX_AUDIO_PORT


def valid_web_port(port: Any) -> bool:
    try:
        if isinstance(port, bool):
            return False
        value = int(port)
    except (TypeError, ValueError):
        return False
    return MIN_PORT <= value <= MAX_WEB_PORT


def _tcp_free(port: int) -> bool:
    if not valid_udp_port(port):
        return False
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.2)
            sock.bind(("0.0.0.0", int(port)))
        return True
    except OSError:
        return False


def _udp_free(port: int) -> bool:
    if not valid_udp_port(port):
        return False
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # On Windows SO_REUSEADDR lets two processes bind the same UDP port.
        # SO_EXCLUSIVEADDRUSE is the only way to ask "is somebody already there?".
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("0.0.0.0", int(port)))
        return True
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


def _next_tcp_pair(start: int, reserved: set[int]) -> int:
    for port in range(int(start) + 1, min(65535, int(start) + _MAX_SPAN)):
        if port in reserved or (port + 1) in reserved:
            continue
        if _tcp_free(port) and _tcp_free(port + 1):
            return port
    raise OSError(
        "端口 %d 附近 %d 个 TCP 端口都被占用，找不到一对可用端口。"
        "请关闭占用端口的程序，或在设置里手动换端口。" % (start, _MAX_SPAN)
    )


def _next_udp(start: int, reserved: set[int]) -> int:
    for port in range(int(start) + 1, min(65535, int(start) + _MAX_SPAN)):
        if port in reserved:
            continue
        if _udp_free(port):
            return port
    raise OSError(
        "端口 %d 附近 %d 个 UDP 端口都被占用，找不到可用端口。"
        "请关闭占用端口的程序，或在设置里手动换端口。" % (start, _MAX_SPAN)
    )


def ensure_ports(cfg: Any, *, save: bool = True) -> dict[str, int]:
    """Move conflicting ports to the next free ones; return ``{field: new}``.

    Checks the four things this program really listens on:
      * TCP web port (panel)
      * TCP web port + 1 (phone raw-audio long connection)
      * UDP audio port
      * UDP discovery port

    Ports stay as configured when free. Only a conflicting one moves; the new
    values are written back to ``cfg`` (and saved unless ``save=False``).
    """
    web = int(getattr(cfg, "web_port", 17800))
    audio = int(getattr(cfg, "audio_port", 47831))
    bcast = int(getattr(cfg, "broadcast_port", 0) or 0) or (audio + 1)
    disc = int(getattr(cfg, "discovery_port", 17830))
    # 兼容旧调用方直接塞边界值进 cfg：守卫只处理自己支持的范围。
    if not valid_web_port(web):
        web = 17800
    if not valid_audio_port(audio):
        audio = 47831
    if not valid_udp_port(bcast):
        bcast = audio + 1
    if not valid_udp_port(disc):
        disc = 17830

    # A valid layout needs four distinct numbers and web/web+1 free.
    reserved = {audio, disc}
    if web in reserved or (web + 1) in reserved or not _tcp_free(web) or not _tcp_free(web + 1):
        new_web = _next_tcp_pair(web, reserved)
        changed_web = True
    else:
        new_web = web
        changed_web = False

    reserved = {new_web, new_web + 1, disc}
    if audio in reserved or not _udp_free(audio):
        new_audio = _next_udp(audio, reserved)
    else:
        new_audio = audio

    reserved = {new_web, new_web + 1, new_audio}
    # ★ 2.42.2：广播口必须与点对点口分开；冲突时单独挪广播口。
    if bcast == new_audio or bcast in reserved or not _udp_free(bcast):
        new_bcast = _next_udp(bcast, reserved | {new_audio})
    else:
        new_bcast = bcast

    reserved = {new_web, new_web + 1, new_audio, new_bcast}
    if disc in reserved or not _udp_free(disc):
        new_disc = _next_udp(disc, reserved)
    else:
        new_disc = disc

    changed: dict[str, int] = {}
    if changed_web:
        cfg.web_port = new_web
        changed["web_port"] = new_web
    if new_audio != audio:
        cfg.audio_port = new_audio
        changed["audio_port"] = new_audio
    if new_bcast != bcast:
        cfg.broadcast_port = new_bcast
        changed["broadcast_port"] = new_bcast
    elif int(getattr(cfg, "broadcast_port", 0) or 0) != new_bcast:
        cfg.broadcast_port = new_bcast
    if new_disc != disc:
        cfg.discovery_port = new_disc
        changed["discovery_port"] = new_disc

    if changed and save:
        try:
            cfg.save()
        except Exception:
            # Caller still gets the in-memory values; a failed save only means the
            # next launch will probe again and make the same choice.
            pass
    return changed
