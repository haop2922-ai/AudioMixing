"""路由共享状态与路由表操作服务（从 AudioMixingNode 拆出）。

★ 第 5 阶段：RouteService 唯一持有路由运行态（routes/删除名单/epoch/拉取互斥），
  并负责路由表归一化合并、去重、本地路由查询和有效路由计算。
  AudioMixingNode 保留同名转发方法，旧调用点/测试无需改动；两边不复制状态。
  apply_routes/push_peer_stats_now/域控制仍由节点执行，服务只通过 node 调用它们。
"""

from __future__ import annotations

import json
import math
import threading
import time
import urllib.request
from typing import Any, Iterable

from .net.discovery import _safe_peer_id
from .route_model import is_self_token


class RouteService:
    """唯一持有路由运行态的对象；锁对象也由它持有，节点通过属性共享同一把锁。"""

    def __init__(self, config: Any, node: Any = None) -> None:
        self.node = node
        self.routes: list[dict[str, Any]] = []
        self.lock = threading.RLock()
        self.dropped_ids: dict[str, float] = {}
        self.route_epoch = int(getattr(config, "route_epoch", 0) or 0)
        self.push_epochs: dict[str, int] = {}
        self.pull_busy = False
        self.pull_lock = threading.Lock()
        self.last_push_ts = 0.0
        # 无 epoch 旧对端的时间戳要按作者分别记录：一个节点的时间戳不能挡掉另一个节点。
        self.push_timestamps: dict[str, float] = {}
        # ★ V3.0.0：拉取轮询记录每台对端最近一次尝试序号，优先最久没试过的设备。
        self.pull_attempt_seq = 0
        self.pull_attempts: dict[str, int] = {}

    def bind_node(self, node: Any) -> None:
        self.node = node

    # -- 路由身份/去重 ---------------------------------------------------------
    def purge_dropped(self) -> None:
        """把过期的"已删除路由"记录清掉，让同名路由有机会重新进来。"""
        try:
            now = time.time()
            ttl = float(getattr(self.node, "DROPPED_TTL", 120.0) or 120.0)
            for key, stamp in list(self.dropped_ids.items()):
                if now - float(stamp or 0.0) > ttl:
                    self.dropped_ids.pop(key, None)
        except Exception:
            pass

    def canonical_route_token(self, token: str) -> str:
        """把一个端点 token 归一到"真实身份"再比较：别名/旧 id/IP 和真 id 等价。"""
        node = self.node
        text = str(token or "").strip()
        if not text or text == "*":
            return text
        if node is None:
            return text
        if is_self_token(text, node.node_id, node.name):
            return node.node_id
        try:
            peer = node.registry.get(text)
            if peer is not None and str(getattr(peer, "node_id", "")):
                return str(peer.node_id)
        except Exception:
            pass
        return text

    def route_equivalence_key(self, rule: dict[str, Any]) -> tuple:
        """同一对端点 + 同一采集/输出设备 = 同一条路由（重复的那条只会把声音播两遍）。"""
        frm = frozenset(self.canonical_route_token(t) for t in (rule.get("from") or []))
        to = frozenset(self.canonical_route_token(t) for t in (rule.get("to") or []))
        return (frm, to, str(rule.get("sink_device") or ""), str(rule.get("source_device") or ""))

    def dedupe_routes(self, table: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """★ v2.27（Bug-3）把语义重复的路由收敛成一条。

        "收听它"要点两次才取消、开「只听」后声音变嘈杂，根因都是同一对端点上有
        两条路由（旧别名一条 + 当前 id 一条，或自动收听一条 + 手工一条）：两条都挂
        同一个流就会叠着播两遍。这里只按"端点 + 设备"判重，保留手工路由，不动增益。
        """
        out: list[dict[str, Any]] = []
        index: dict[tuple, int] = {}
        for rule in table:
            if not isinstance(rule, dict):
                continue
            key = self.route_equivalence_key(rule)
            slot = index.get(key)
            if slot is None:
                index[key] = len(out)
                out.append(rule)
                continue
            old = out[slot]
            # 手工建的优先于自动收听/自动加入；同为手工时保留先到的那条（id 稳定）。
            if bool(old.get("auto")) and not bool(rule.get("auto")):
                out[slot] = rule
        return out

    # -- 路由表写/读 -----------------------------------------------------------
    def set_routes(
        self,
        routes: list[dict[str, Any]],
        persist: bool = True,
        author_id: str | None = None,
        author_name: str = "",
        drop: Iterable[str] = (),
        strict: bool = False,
    ) -> list[dict[str, Any]]:
        """Replace `author`'s share of the route table and reconcile.

        行为与原 `AudioMixingNode.set_routes` 完全一致；状态由本服务唯一持有。
        ★ V3.0.0：严格保存失败时回滚内存路由/epoch/dropped_ids，不应用路由、不通知对端。
        """
        node = self.node
        drop_ids = [str(x) for x in drop]
        with self.lock:
            old_routes = self.routes
            old_epoch = self.route_epoch
            old_cfg_routes = node.config.routes
            old_cfg_epoch = node.config.route_epoch
            old_dropped = dict(self.dropped_ids)
            _drop_now = time.time()
            for _x in drop_ids:
                self.dropped_ids[_x] = _drop_now
            self.purge_dropped()
            author = author_id or node.node_id
            if not author_name and author == node.node_id:
                author_name = node.name
            if not author_name:
                peer = node.registry.get(author)
                author_name = peer.name if peer is not None else ""
            incoming = [node._normalize_route(r, author, author_name) for r in routes if isinstance(r, dict)]
            # ★ 2.44.1（#6）：本机↔本机自环没有意义，直接丢弃（互送 A→B / B→A 不受影响）。
            loops = [r for r in incoming if r.get('from') == [author] and r.get('to') == [author]]
            if loops:
                incoming = [r for r in incoming if r not in loops]
                node.note("已忽略 %d 条本机↔本机自环路由" % len(loops))
            # ★ 保留已存在路由的"归属"（详见原实现注释）。
            try:
                origin_by_id = {str(r.get("id") or ""): r.get("origin") for r in (self.routes or [])}
            except Exception:
                origin_by_id = {}
            if origin_by_id:
                for r in incoming:
                    old = origin_by_id.get(str(r.get("id") or ""))
                    if old:
                        r["origin"] = old
            dropped = set(drop_ids)
            self.purge_dropped()
            if self.dropped_ids:
                blocked = set(self.dropped_ids)
                dropped = dropped | blocked
                incoming = [r for r in incoming if str(r.get("id") or "") not in blocked]
            # ★ v2.27（Bug-3）：删一条 = 删掉"语义相同的全部副本"。
            if dropped:
                keys = {self.route_equivalence_key(r) for r in (self.routes or [])
                        if str(r.get("id") or "") in dropped}
                if keys:
                    for r in (self.routes or []):
                        if str(r.get("id") or "") in dropped:
                            continue
                        if self.route_equivalence_key(r) in keys:
                            dropped = dropped | {str(r.get("id") or "")}

            incoming_ids = {r["id"] for r in incoming}
            kept = [
                r for r in self.routes
                if r.get("origin") != author and r["id"] not in incoming_ids and r["id"] not in dropped
            ]
            merged = self.dedupe_routes(kept + incoming)
            self.routes = merged
            self.route_epoch = int(self.route_epoch or 0) + 1
            node.config.route_epoch = self.route_epoch
            node.config.routes = [r for r in merged if r.get("origin") in (None, node.node_id)]
            save_error: OSError | None = None
            if persist:
                try:
                    # ★ 2.59.24（审查第 7 条）：用户主动改路由必须严格保存，写盘失败要报错。
                    node.config.save(strict=strict)
                except OSError as exc:
                    node.note("could not save config: %s" % exc)
                    save_error = exc
                    if strict:
                        self.routes = old_routes
                        self.route_epoch = old_epoch
                        node.config.routes = old_cfg_routes
                        node.config.route_epoch = old_cfg_epoch
                        self.dropped_ids.clear()
                        self.dropped_ids.update(old_dropped)
            if save_error is not None and strict:
                raise save_error
        node.apply_routes()
        # ★ 对端要立刻知道本机刚改了路由表 / 音量。
        node.push_peer_stats_now()
        return merged

    def local_routes(self) -> list[dict[str, Any]]:
        """The routes this node's own user created (what the panel edits)."""
        with self.lock:
            node_id = self.node.node_id if self.node is not None else ""
            return [r for r in self.routes if r.get("origin") in (None, node_id)]

    def effective_routes(self) -> list[dict[str, Any]]:
        """The table plus the synthesised channel rules (never persisted)."""
        node = self.node
        if node is not None and node._zone_active():
            return node.channel_routes()
        with self.lock:
            table = list(self.routes)
        return node.channel_routes() + self.dedupe_routes(table)


    def reset_push_timestamps(self, value: float = 0.0) -> None:
        """兼容旧测试/调试入口：重置旧版无 epoch 推送的时间戳记录。"""
        self.last_push_ts = float(value or 0.0)
        self.push_timestamps.clear()

    def _validate_pushed_route_message(self, message: dict[str, Any]):
        """校验一条 ROUTE 消息；合法返回 (作者, 路由, 删除名单, epoch, ts)，否则返回 None。"""
        if not isinstance(message, dict):
            return None
        routes = message.get("routes")
        if not isinstance(routes, list):
            return None
        if any(not isinstance(item, dict) for item in routes):
            self.node._note_once('已拒绝字段格式错误的路由推送')
            return None
        origin = str(message.get("from") or "").strip()
        # ★ 2.59.24（审查第 2 条）：T_ROUTE 没有密码学签名，最低限度必须拒绝空作者、
        #   未知节点以及 UDP 来源地址与已发现节点不一致的伪装包（伪造源 IP 的残留风险见文档）。
        if not origin or origin == self.node.node_id or not _safe_peer_id(origin):
            self.node._note_once('已拒绝空/非法作者的路由推送')
            return None
        if len(routes) > 256:
            self.node._note_once('已拒绝超过 256 条的路由推送')
            return None
        source = str(message.get("_from") or "").strip()
        source_host = source.rsplit(":", 1)[0].strip("[]") if source else ""
        if not source_host:
            self.node._note_once('已拒绝缺少 UDP 来源地址的路由推送')
            return None
        peer = None
        try:
            peer = self.node.registry.get(origin)
        except Exception:
            peer = None
        known_hosts = set()
        if peer is not None:
            for item in [getattr(peer, 'host', '')] + list(getattr(peer, 'hosts', None) or []):
                text = str(item or '').strip()
                if text:
                    known_hosts.add(text)
        # ★ 2.59.27：手动添加/登记的节点仍保留 manual 标记（用于不参与自动淘汰/身份合并），
        #   但已通过 /api/status 登记真实身份且来源 IP 匹配时允许其推送；只拒绝占位身份
        #   manual:IP、未知节点和来源 IP 不一致的推送。
        placeholder = origin.lower().startswith("manual:")
        if peer is None or placeholder or source_host not in known_hosts:
            self.node._note_once('已拒绝来源不一致的路由推送：作者 %s 来源 %s' % (origin[:16], source_host))
            return None
        # ★ 2.44.1（#6）：优先用作者自己的 epoch 判新旧；老对端没有 epoch 再用 ts。
        # ★ 2026-12-18 / 2026-12-27 审计：这两个字段来自局域网 UDP，坏值不能把整拍 tick 打崩，
        #   也不能把 NaN/Infinity 写进时间戳记录让后续旧消息比较全部失效；形状不对整条拒绝。
        raw_epoch = message.get("epoch")
        if raw_epoch is None or raw_epoch == "":
            epoch = 0
        elif isinstance(raw_epoch, bool):
            self.node._note_once('已拒绝非法 epoch 的路由推送')
            return None
        else:
            try:
                if isinstance(raw_epoch, float) and not math.isfinite(raw_epoch):
                    raise ValueError("epoch")
                epoch = int(raw_epoch)
            except (TypeError, ValueError, OverflowError):
                self.node._note_once('已拒绝非法 epoch 的路由推送')
                return None
            if epoch < 0:
                self.node._note_once('已拒绝非法 epoch 的路由推送')
                return None
        raw_stamp = message.get("ts")
        if raw_stamp is None or raw_stamp == "":
            stamp = 0.0
        elif isinstance(raw_stamp, bool):
            self.node._note_once('已拒绝非法时间戳的路由推送')
            return None
        else:
            try:
                stamp = float(raw_stamp)
            except (TypeError, ValueError, OverflowError):
                self.node._note_once('已拒绝非法时间戳的路由推送')
                return None
            if not math.isfinite(stamp) or stamp < 0:
                self.node._note_once('已拒绝非法时间戳的路由推送')
                return None
        raw_removed = message.get("removed")
        if raw_removed is None:
            removed: set[str] = set()
        elif not isinstance(raw_removed, list):
            self.node._note_once('已拒绝 removed 非列表的路由推送')
            return None
        else:
            removed = {str(x) for x in raw_removed if x is not None}
        return (origin, routes, removed, epoch, stamp)

    def apply_pushed_routes(self) -> None:
        """Accept route tables pushed by another node's control panel.

        路由表是绝对表，但同一轮可能收到多个作者各自推来的表。先按作者分别校验并
        只取该作者最新的一条有效消息，再逐作者合并；任何一条无效消息都不能连累其他作者。
        """
        with self.node.receiver._lock:  # noqa: SLF001 - receiver owns the message queue
            messages = []
            keep = []
            for message in self.node.receiver.control_messages:
                if isinstance(message, dict) and message.get("_type") == "ROUTE":
                    messages.append(message)
                else:
                    keep.append(message)
            self.node.receiver.control_messages = keep
        if not messages:
            return
        candidates = []
        for index, message in enumerate(messages):
            try:
                parsed = self._validate_pushed_route_message(message)
            except Exception as exc:
                self.node._note_once('已忽略畸形路由推送：%s' % exc)
                parsed = None
            if parsed is not None:
                candidates.append((index, parsed))
        if not candidates:
            return
        # 同一作者只保留最新有效的一条：有 epoch 比 epoch，否则比 ts，最后比到达顺序。
        latest_by_origin: dict[str, tuple[int, tuple]] = {}
        for index, parsed in candidates:
            origin, _routes, _removed, epoch, stamp = parsed
            key = (1 if epoch > 0 else 0, epoch, stamp, index)
            previous = latest_by_origin.get(origin)
            if previous is None:
                latest_by_origin[origin] = (index, parsed)
            else:
                _p_index, p_parsed = previous
                _o, _r, _rm, p_epoch, p_stamp = p_parsed
                prev_key = (1 if p_epoch > 0 else 0, p_epoch, p_stamp, _p_index)
                if key > prev_key:
                    latest_by_origin[origin] = (index, parsed)
        chosen = {entry[0] for entry in latest_by_origin.values()}
        for index, parsed in candidates:
            if index not in chosen:
                continue
            origin, routes, removed, epoch, stamp = parsed
            if epoch > 0:
                last_epoch = self.node._push_epochs.get(origin, 0)
                if epoch <= last_epoch:
                    continue
            else:
                # ★ V3.0.0：该作者已经用 epoch 推送过，就不允许再退回无 epoch 旧包，
                # 否则延迟到达的旧版本 UDP 包能绕过 epoch 防回滚。
                if self.node._push_epochs.get(origin, 0) > 0:
                    continue
                # 无 epoch 旧对端：按作者各自比较/记录时间戳，互不影响。
                last_stamp = self.push_timestamps.get(origin, 0.0)
                if stamp and stamp <= last_stamp:
                    continue
            # Routes the pusher explicitly deleted. Honouring these is what makes
            # "delete" work from either panel: without it the owner's own copy would
            # simply be re-pushed on the next change and the route would come back.
            # The sender's own routes replace that sender's share; everyone else's
            # (including ours) stay, except the ids it explicitly removed. `self` inside
            # those routes means *them*, and `_normalize_route` resolves it against the
            # pusher, not against us.
            try:
                self.node.set_routes(routes, author_id=origin, drop=removed)
            except Exception as exc:
                self.node._note_once('应用路由推送失败（已忽略）：%s' % exc)
                continue
            # 只有真正应用成功才推进该作者的 epoch/时间戳，失败消息不能占住最新水位。
            if epoch > 0:
                self.node._push_epochs[origin] = epoch
            else:
                applied_stamp = stamp or time.time()
                self.push_timestamps[origin] = applied_stamp
                if applied_stamp > self.last_push_ts:
                    self.last_push_ts = applied_stamp
            self.node.note("merging %d route(s) pushed by %s%s"
                      % (len(routes), (origin or "?")[:8],
                         " (removed %d)" % len(removed) if removed else ""))


    def pull_peer_routes(self) -> None:
        """Ask peers for their route table, instead of only pushing ours.

        路由平时是推过去的。推的方向是"我们连对端的面板端口"，如果对端防火墙挡了入站
        （公司网里的笔记本很常见），这一推就永远到不了：对端不知道有这条路由，于是
        该发声音的那一方保持安静，而两边的界面都看不出问题。

        反过来问一句走的是永远通畅的方向：对端连我们是出站，通常不被挡。

        ★ 2026-11-29（审计第 1 轮）：这一段是**同步 HTTP**（每台最多两次、单次 1.5s），
        原来直接跑在 0.5 秒一轮的 reconcile 线程里。对端掉线/被防火墙丢包时，
        一次拉取能把路由对齐、音量应用、自动收听全部阻塞好几秒。现在放到后台线程，
        同一时刻只允许一个拉取在跑，reconcile 线程立即返回。
        """
        if self.node._stop.is_set():
            return
        # 用一把非阻塞锁做"同一时刻只有一个拉取"的原子判据：
        # apply_routes 会从维护线程和 HTTP 线程同时进来，先查后设的布尔量挡不住并发。
        if not self.node._route_pull_lock.acquire(blocking=False):
            return
        self.node._route_pull_busy = True

        def worker() -> None:
            try:
                if not self.node._stop.is_set():
                    self.node._pull_peer_routes_sync()
            except Exception as exc:
                self.node._note_once('拉取对端路由失败（已忽略）：%s' % exc)
            finally:
                self.node._route_pull_busy = False
                self.node._route_pull_lock.release()

        try:
            threading.Thread(target=worker, name='audiomixing-route-pull',
                             daemon=True).start()
        except Exception:
            self.node._route_pull_busy = False
            self.node._route_pull_lock.release()


    def pull_peer_routes_sync(self) -> None:
        try:
            peers = self.node.peers_json()
        except Exception:
            return
        pulled = 0
        candidates = []
        for index, peer in enumerate(peers or []):
            if not isinstance(peer, dict):
                continue
            host = str(peer.get("host") or "")
            if not host:
                continue
            try:
                port = int(peer.get("web_port") or 17800)
            except (TypeError, ValueError):
                port = 17800
            peer_id = str(peer.get("node_id") or peer.get("id") or "")
            if not peer_id:
                continue
            candidates.append((self.pull_attempts.get(peer_id.lower(), 0),
                               index, peer, host, port, peer_id))
        # ★ V3.0.0：最久没尝试过的对端优先；列表顺序稳定时也不会永远只拉前两台。
        #   尝试失败/返回异常的设备同样推进序号，避免离线设备长期占住队首。
        candidates.sort(key=lambda item: (item[0], item[1]))
        for _attempt, _index, peer, host, port, peer_id in candidates:
            if self.node._stop.is_set():
                return
            if pulled >= 2:
                break
            self.pull_attempt_seq = int(getattr(self, "pull_attempt_seq", 0) or 0) + 1
            self.pull_attempts[peer_id.lower()] = self.pull_attempt_seq
            # 先问对端是谁。手动添加设备只能填 IP，登记表里的身份是 "manual:IP"，
            # 和路由里写的真实节点 ID 对不上，光有地址也发不出去。
            try:
                with urllib.request.urlopen("http://%s:%d/api/status" % (host, port),
                                            timeout=1.5) as resp:
                    info = json.loads(resp.read().decode("utf-8"))
                node = info.get("node") or {}
                real_id = str(node.get("id") or "")
                if real_id and real_id != peer_id:
                    self.node.registry.register_identity(
                        real_id, host, int(node.get("audio_port") or 0),
                        int(node.get("web_port") or port), str(node.get("name") or ""))
                    peer_id = real_id
                    self.pull_attempts[peer_id.lower()] = self.pull_attempt_seq
                # 能问到它的状态页 = 它确实还活着。这条证据比信标更硬。
                self.node._note_peer_seen(host, real_id or peer_id)
            except Exception:
                pass
            url = "http://%s:%d/api/routes" % (host, port)
            try:
                with urllib.request.urlopen(url, timeout=1.5) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
            except Exception:
                continue
            routes = data.get("routes") if isinstance(data, dict) else data
            if not isinstance(routes, list) or any(not isinstance(r, dict) for r in routes):
                # 请求失败或返回形状不合法：保留原有路由，不能误清空。
                continue
            # ★ V3.0.0：只合并“该对端自己拥有”的份额。对端返回的整表里可能夹着
            # 本机或其他设备的路由旧副本，不能拿它覆盖本机刚改好的音量/路由；
            # 空列表也是合法结果，必须调用 set_routes 清掉该对端名下的旧路由。
            peer_routes = []
            peer_token = self.canonical_route_token(peer_id)
            for rule in routes:
                origin = str(rule.get("origin") or peer_id)
                if origin == peer_id or self.canonical_route_token(origin) == peer_token:
                    peer_routes.append(rule)
            if self.node._stop.is_set():
                # ★ 2026-11-29（审计第 10 轮）：拉路由现在是后台线程，可能在节点
                #   stop() 之后才拿到响应。停止后绝不能再 set_routes —— 那会重新
                #   apply_routes、重新打开播放端，留下一个"退出了还有声音"的进程。
                return
            try:
                self.node.set_routes(peer_routes, persist=False, author_id=peer_id,
                                author_name=str(peer.get("name") or ""))
                pulled += 1
            except Exception as exc:
                self.node._note_once("合并对端路由失败：%s" % exc)
        if pulled:
            self.node._note_once("已从 %d 台电脑拉取路由表" % pulled)


    def route_epoch_value(self) -> int:
        """★ 2.44.1（#6）：本地路由表版本号，随 routes push 发给对端。"""
        return int(self.node._route_epoch or 0)


    def link_routes(self) -> list[dict[str, Any]]:
        """Every row that can describe one of *my* links, including rows a peer authored.

        `local_routes()` answers "which rows may this panel edit" (origin == me).
        A route's `origin` is **who wrote it**, not **who it connects**. Smart-link
        auto-listen rows are written with `origin = peer node id`, so using
        `local_routes()` for gain sync / stats targets silently skipped the very
        link the user was dragging: PC showed 1.60 while the phone showed 0.40
        (2026-11-02). Link facts must be read from the whole table.
        """
        with self.node._routes_lock:
            return [dict(r) for r in self.node.routes]
