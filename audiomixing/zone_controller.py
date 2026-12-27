"""域状态控制器（从 AudioMixingNode 拆出）。

★ 第 5 阶段：ZoneController 唯一持有域会话状态（邀请/申请/踢出/控制去重/主节点失联/
  端口错误/音量待确认等），并提供只读核心判定方法。节点保留同名属性/方法转发，
  协议控制处理、成员列表、状态切换等仍由节点调用本控制器，不复制状态。
"""

from __future__ import annotations

import time
from typing import Any


class ZoneController:
    def __init__(self, node: Any = None) -> None:
        self.node = node
        self.invites: dict[str, dict[str, Any]] = {}
        self.out_invites: dict[str, dict[str, Any]] = {}
        self.applies: dict[str, dict[str, Any]] = {}
        self.out_apply: dict[str, Any] | None = None
        self.apply_error = ""
        self.kicks: dict[str, dict[str, Any]] = {}
        self.kick_hide: dict[str, float] = {}
        self.ctl_seen: dict[tuple, float] = {}
        self.req_seq = 0
        self.master_missing_since = 0.0
        self.master_not_server_since = 0.0
        self.port_error = ""
        self.port_notify_at = 0.0
        self.vol_pending: dict[str, tuple[float, float]] = {}


    def is_server(self) -> bool:
        return bool(getattr(self.node.config, "zone_server", False))

    def on(self) -> bool:
        return bool(getattr(self.node.config, "zone_on", False))

    def mode(self) -> str:
        """本机域模式：""=域关闭；"public"=公域；"private"=私域（服务端或成员）。"""
        if not self.node._zone_on():
            return ""
        if self.node._zone_is_server() or str(getattr(self.node.config, "zone_master", "") or "").strip():
            return "private"
        return "public"

    def joined(self) -> bool:
        """本机是私域成员（非服务端）。公域成员不算 joined。"""
        return (self.node._zone_on() and not self.node._zone_is_server()
                and bool(str(getattr(self.node.config, "zone_master", "") or "").strip())
                and self.node._zone_active())

    def in_domain(self) -> bool:
        """本机是否打开了域（公域或私域）。关闭 = 对局域网完全隐身。"""
        return self.node._zone_on() and self.node._zone_active()

    def active(self) -> bool:
        if int(getattr(self.node.config, "zone_state", 0) or 0) <= 0:
            return False
        return self.node._zone_on()

    @staticmethod
    def peer_enabled(peer: Any) -> bool:
        """对端是否打开了域。老版本/没打开 = 就像这个模式从来不存在。"""
        if peer is None:
            return False
        if not bool(getattr(peer, "zone_on", False)):
            return False
        try:
            state = int(getattr(peer, "zone_state", 0) or 0)
        except (TypeError, ValueError):
            state = 0
        return state > 0

    def next_req(self, _prefix: str = "") -> int:
        # 用毫秒时间戳当请求号：重启后也不会和上一轮的请求撞号。
        self.node._zone_req_seq = max(int(self.node._zone_req_seq or 0) + 1,
                                      int(time.time() * 1000) % 2000000000)
        return int(self.node._zone_req_seq)

    def control_keys(self, node_id: str, name: str, host: str) -> list[str]:
        keys = [str(x or "").strip() for x in (node_id, name, host) if str(x or "").strip()]
        rows = self.node._zone_peer_rows()
        row = self.node._zone_find_row(rows, node_id) or (self.node._zone_find_row(rows, host) if host else None)
        if row is not None:
            for key in self.node._zone_row_keys(row):
                if key not in keys:
                    keys.append(key)
        return keys
