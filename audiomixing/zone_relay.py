"""域跨网段中继（从 AudioMixingNode 拆出）。

★ 第 5 阶段：ZoneRelay 持有中继 socket/子网缓存/节流状态，负责跨网段成员判定、
  成员名单广播与音频包原样转发（originId/hop）。节点保留同名转发方法，旧调用点、
  测试 monkeypatch 的 `_zone_relay_subnets` / `_zone_relay_socket` / `_zone_send`
  仍通过 node 调用生效。
"""

from __future__ import annotations

import socket
import threading
import time
from typing import Any

from . import proto


class ZoneRelay:
    def __init__(self, node: Any = None) -> None:
        self.node = node
        self.sock: Any = None
        self.sock_lock = threading.RLock()
        self.subnet_cache: Any = None
        self.sent_at = 0.0
        self.sent_to: set[str] = set()


    def subnets(self, refresh: bool = False) -> list[tuple[Any, str]]:
        """本机可用的局域网子网（缓存 5 秒；不含虚拟/VPN 网卡）。

        收包线程调用时只读缓存（refresh=False），避免在 10ms 音频路径里枚举网卡；
        后台维护线程每 5 秒传 refresh=True 刷新一次。
        """
        now = time.monotonic()
        cached = self.subnet_cache
        if cached is not None and (not refresh or now - cached[0] < 5.0):
            return cached[1]
        out: list[tuple[Any, str]] = []
        try:
            import ipaddress
            from .net.discovery import lan_report
            for it in (lan_report(False).get("interfaces") or []):
                typ = str(it.get("type") or "")
                subnet = str(it.get("subnet") or "")
                if not subnet or typ in ("virtual", "vpn"):
                    continue
                try:
                    out.append((ipaddress.ip_network(subnet, strict=False), typ))
                except ValueError:
                    pass
        except Exception:
            out = []
        self.subnet_cache = (now, out)
        return out


    def host_keys(self, host: str) -> set[str]:
        keys: set[str] = set()
        text = str(host or "").strip()
        if not text:
            return keys
        try:
            import ipaddress
            addr = ipaddress.ip_address(text)
            for net, _typ in self.node._zone_relay_subnets():
                try:
                    if addr in net:
                        keys.add(str(net))
                except (TypeError, ValueError):
                    pass
        except ValueError:
            pass
        return keys


    def peer_keys(self, peer: Any) -> set[str]:
        keys: set[str] = set()
        for h in [getattr(peer, "host", "")] + list(getattr(peer, "hosts", None) or []):
            keys |= self.node._zone_relay_host_keys(str(h or ""))
        return keys


    def peer_needs_relay(self, source: Any, target: Any) -> bool:
        """source 与 target 是否处在电脑的两张不同网段上（直连不通，需要电脑转发）。

        判断不了（主机不在本机任何已知子网）时返回 False：宁可不多发，绝不乱转发。
        """
        a = self.node._zone_relay_peer_keys(source)
        b = self.node._zone_relay_peer_keys(target)
        if not a or not b:
            return False
        return not bool(a & b)


    def members(self) -> list[Any]:
        out: list[Any] = []
        try:
            peers = self.node.registry.all(include_local=False)
        except Exception:
            return out
        for p in peers:
            try:
                if bool(getattr(p, "local", False)):
                    continue
                if str(getattr(p, "node_id", "") or "") == self.node.node_id:
                    continue
                if not bool(getattr(p, "online", False)):
                    continue
                if not self.node._zone_target_is_member(p):
                    continue
                if not str(getattr(p, "host", "") or "").strip():
                    continue
                out.append(p)
            except Exception:
                continue
        return out


    def relay_socket(self):
        with self.sock_lock:
            if self.sock is None:
                try:
                    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    try:
                        s.setblocking(False)
                    except OSError:
                        pass
                    self.sock = s
                except OSError:
                    return None
            return self.sock


    def targets(self, source: Any) -> list[tuple[str, int]]:
        if not self.node._zone_in_domain():
            return []
        members = self.node._zone_relay_members()
        if len(members) < 2:
            return []
        mode = self.node._zone_mode()
        zone_port = int(getattr(self.node.config, "zone_port", 0) or 0)
        out: list[tuple[str, int]] = []
        for t in members:
            try:
                if str(t.node_id) == str(source.node_id):
                    continue
                # ★ 2.59.23：跨网段中继按需——只转给「出声」成员，激活成员不白吃流量；
                #   中继名单（给对端显示/控制用）仍由 _zone_relay_members 保留全部成员。
                try:
                    if int(getattr(t, "zone_state", 0) or 0) != 2:
                        continue
                except (TypeError, ValueError):
                    continue
                if not self.node._zone_peer_needs_relay(source, t):
                    continue
                # 目标必须支持扩展段（origin_id/hop），否则收到转发包认不出原始来源，
                # 宁可先不转，等对端升级；老端本来也不在跨网段场景里。
                if not bool(getattr(t, "ext", False)):
                    continue
                if mode == "private":
                    if zone_port <= 0:
                        continue
                    port = zone_port
                else:
                    port = int(getattr(t, "broadcast_port", 0) or 0)
                host = str(getattr(t, "host", "") or "").strip()
                if host and port > 0:
                    out.append((host, port))
            except Exception:
                continue
        return out


    def relay_audio(self, pkt: Any, addr: tuple[str, int], channel: bool) -> None:
        """★ 2026-12-26：把域内某个成员的音频原样转发给另一个网段的域成员。

        只转发「原始发送」的包（hop==0），转发包 hop+1 且保留原 origin_id；接收端靠
        origin_id 把来源映射回真实的远端设备（显示、域准入、每设备音量全按真实设备算）。
        同网段成员不转发（它们本来就能直连，转了会重复回声）。
        """
        if not channel:
            return
        try:
            if not self.node._zone_in_domain():
                return
        except Exception:
            return
        if int(getattr(pkt, "hop", 0) or 0) > 0:
            return
        if not addr:
            return
        host = str(addr[0] or "").strip()
        if not host:
            return
        peer = None
        try:
            node_id = self.node._node_id_for_host(host)
            if node_id and node_id != self.node.node_id:
                peer = self.node.registry.get(node_id)
            if peer is None:
                peer = self.node.registry.resolve(host)
        except Exception:
            peer = None
        if peer is None:
            return
        try:
            if str(getattr(peer, "node_id", "") or "") == self.node.node_id:
                return
            if not self.node._zone_target_is_member(peer):
                return
        except Exception:
            return
        targets = self.node._zone_relay_targets(peer)
        if not targets:
            return
        origin = int(getattr(pkt, "origin_id", 0) or 0)
        if origin <= 0:
            ident = str(getattr(peer, "device_id", "") or "") or str(getattr(peer, "node_id", "") or "")
            try:
                origin = int(proto.origin_id_of(ident) or 0)
            except Exception:
                origin = 0
        if origin <= 0:
            return
        try:
            out = proto.Packet(
                type=pkt.type, payload=pkt.payload, codec=pkt.codec,
                flags=(int(getattr(pkt, "flags", 0) or 0) & ~proto.FLAG_EXT),
                seq=pkt.seq, ssrc=pkt.ssrc, samples=pkt.samples, ts_ns=pkt.ts_ns,
                gain_q14=pkt.gain_q14, origin_id=origin,
                hop=int(getattr(pkt, "hop", 0) or 0) + 1,
            )
            data = out.encode()
        except Exception:
            return
        sock = self.node._zone_relay_socket()
        if sock is None:
            return
        for thost, tport in targets:
            try:
                sock.sendto(data, (thost, int(tport)))
            except OSError:
                pass


    def tick(self) -> None:
        """★ 2026-12-26：每 ~1.5 秒把「电脑能看见、但对端因跨网段看不见」的域成员名单发给对端。"""
        now = time.monotonic()
        if now - self.sent_at < 1.5:
            return
        self.sent_at = now
        try:
            if not self.node._zone_in_domain():
                self.sent_to.clear()
                return
            try:
                # 在维护线程刷新子网缓存，收包线程转发时只读缓存（不阻塞音频路径）。
                self.node._zone_relay_subnets(True)
            except Exception:
                pass
            members = self.node._zone_relay_members()
            if not members:
                return
            for y in members:
                entries: list[dict[str, Any]] = []
                for x in members:
                    if str(x.node_id) == str(y.node_id):
                        continue
                    if not self.node._zone_peer_needs_relay(x, y):
                        continue
                    try:
                        ident = str(getattr(x, "device_id", "") or "") or str(getattr(x, "node_id", "") or "")
                        entries.append({
                            "id": str(getattr(x, "node_id", "") or ""),
                            "device_id": str(getattr(x, "device_id", "") or ""),
                            "instance_id": str(getattr(x, "instance_id", "") or ""),
                            "name": str(getattr(x, "name", "") or ""),
                            "platform": str(getattr(x, "platform", "") or ""),
                            "version": str(getattr(x, "version", "") or ""),
                            "host": str(getattr(x, "host", "") or ""),
                            "hosts": list(getattr(x, "hosts", None) or []),
                            "zone_on": 1,
                            "zone_mode": self.node._zone_peer_mode(x),
                            "zone_state": int(getattr(x, "zone_state", 0) or 0),
                            "zone_mic": 1 if bool(getattr(x, "zone_mic", False)) else 0,
                            "zone_server": 1 if bool(getattr(x, "zone_server", False)) else 0,
                            "zone_master": str(getattr(x, "zone_master", "") or ""),
                            "zone_vol": float(getattr(x, "zone_vol", 1.0) or 1.0),
                            "origin_id": int(proto.origin_id_of(ident) or 0),
                            "audio_port": int(getattr(x, "audio_port", 0) or 0),
                            "broadcast_port": int(getattr(x, "broadcast_port", 0) or 0),
                            "web_port": int(getattr(x, "web_port", 0) or 0),
                            "disc_port": int(getattr(x, "disc_port", 0) or 0),
                        })
                    except Exception:
                        continue
                if not entries and str(y.node_id) not in self.sent_to:
                    continue
                ok = self.node._zone_send(
                    {"t": "zone_relay", "relay_id": self.node.node_id,
                     "members": entries, "at": int(time.time())},
                    str(y.node_id), str(getattr(y, "host", "") or ""),
                    int(getattr(y, "audio_port", 0) or 0))
                if ok:
                    if entries:
                        self.sent_to.add(str(y.node_id))
                    else:
                        self.sent_to.discard(str(y.node_id))
        except Exception as exc:
            self.node._note_once("域中继名单广播失败（已忽略）：%s" % exc)
