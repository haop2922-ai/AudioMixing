"""Regression tests for the multi-machine routing bugs fixed on 2026-10-11/12.

每个用例都对应一次真实故障（两台电脑实测复现），目的是让它们不会再回来。
这些 bug 的共同特征是：单机测试全绿，但两台电脑一起跑就出问题 ——
所以这里刻意用【两个节点对象 + 显式 author_id】来模拟"两台电脑共享一张路由表"。

    python -m unittest tests.test_route_regressions -v
"""

from __future__ import annotations

import atexit
import json
import os
import pathlib
import shutil
import sys
import tempfile
import time
import types
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 测试会构造真实的 AudioMixingNode，而 set_routes 默认会落盘 ——
# 必须沙箱化，否则会往用户的 %APPDATA% 写测试端口和测试节点名。
_TEST_SANDBOX = tempfile.mkdtemp(prefix="audiomixing-regress-")
os.environ["AUDIOMIXING_HOME"] = _TEST_SANDBOX
atexit.register(lambda: shutil.rmtree(_TEST_SANDBOX, ignore_errors=True))

from audiomixing.config import Config          # noqa: E402
from audiomixing.engine import AudioMixingNode    # noqa: E402
from audiomixing.audio import base as audio_base  # noqa: E402


def free_udp_port() -> int:
    import socket

    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
    finally:
        s.close()


def config_stub(name: str = "本机", node_id: str = "node-self") -> Config:
    cfg = Config()
    cfg.name = name
    cfg.node_id = node_id
    cfg.autostart = False
    cfg.local = False
    cfg.broadcast = False
    cfg.listen = False
    return cfg


def make_node(name: str = "本机", node_id: str = "node-self") -> AudioMixingNode:
    return AudioMixingNode(config_stub(name, node_id),
                        audio_port=free_udp_port(),
                        discovery_port=free_udp_port(),
                        simulate=True)


def route(rid: str, src: str = "node-a", dst: str = "node-b") -> dict:
    return {"id": rid, "from": [src], "to": [dst], "gain": 1.0}


class _FakeHttpResponse:
    def __init__(self, payload) -> None:
        self._data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self) -> bytes:
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class RouteOwnershipTests(unittest.TestCase):
    """归属决定"谁的推送有资格替换它"，被改写就会误删别人的路由。"""

    def setUp(self) -> None:
        self.node = make_node("本机", "node-self")
        self.addCleanup(self.node.stop)

    def test_panel_style_push_does_not_steal_ownership(self) -> None:
        """面板提交【整张表】时，不能把别人建的路由过户到自己名下。

        现场故障：甲建的路由被乙的一次保存改成"归属乙"，乙之后推送自己的表
        （里面没有它），这条路由就被当成"作者已撤回"删掉 —— 监控里显示"残留"、
        字节数 0、对端永远不响。
        """
        self.node.set_routes([route("r-owner", "node-a", "node-b")],
                             persist=False, author_id="node-a", author_name="甲")
        before = {r["id"]: r["origin"] for r in self.node.routes}
        self.assertEqual(before.get("r-owner"), "node-a")

        # 乙（node-self）把整张表原样提交回来 —— 这就是面板的日常保存
        whole_table = [dict(r) for r in self.node.routes]
        self.node.set_routes(whole_table, persist=False, author_id="node-self", author_name="本机")

        after = {r["id"]: r["origin"] for r in self.node.routes}
        self.assertEqual(after.get("r-owner"), "node-a",
                         "归属被面板保存改写了：原作者下一次推送会把这条路由误删")

    def test_author_push_replaces_only_its_own_share(self) -> None:
        """甲推送自己的表，只能替换甲名下的路由，不能动乙的。"""
        self.node.set_routes([route("r-a", "node-a", "node-b")],
                             persist=False, author_id="node-a", author_name="甲")
        self.node.set_routes([route("r-b", "node-b", "node-self")],
                             persist=False, author_id="node-b", author_name="乙")
        ids = {r["id"] for r in self.node.routes}
        self.assertEqual(ids, {"r-a", "r-b"})

        # 甲重新推送，且只带自己的一条 —— 乙那条必须留着
        self.node.set_routes([route("r-a2", "node-a", "node-b")],
                             persist=False, author_id="node-a", author_name="甲")
        ids = {r["id"] for r in self.node.routes}
        self.assertIn("r-b", ids, "甲的推送删掉了乙的路由")
        self.assertIn("r-a2", ids)
        self.assertNotIn("r-a", ids, "甲撤回了自己的旧路由，应该被替换掉")


class DeletedRouteTests(unittest.TestCase):
    """被显式删除的路由，短期内任何入口都不许复活；但也不能永久拉黑。"""

    def setUp(self) -> None:
        self.node = make_node("本机", "node-self")
        self.addCleanup(self.node.stop)

    def test_explicit_delete_cannot_be_undone_by_a_stale_panel(self) -> None:
        """浏览器里那份旧表 PUT 回来时，删除结果必须保住。

        现场故障：删掉一条路由后，面板下一次自动保存又把它 PUT 回来 ——
        两边来回删/加，界面显示"残留"，音频链路反复重建。
        """
        self.node.set_routes([route("r-del", "node-a", "node-b")],
                             persist=False, author_id="node-a", author_name="甲")
        self.assertEqual(len(self.node.routes), 1)

        # 删除：本机把 id 记进删除表，并通知对端
        self.node.set_routes([], persist=False, drop=["r-del"])
        self.assertEqual([r["id"] for r in self.node.routes], [])

        # 面板（或对端）拿着旧表把它推回来 —— 不许复活
        self.node.set_routes([route("r-del", "node-a", "node-b")],
                             persist=False, author_id="node-a", author_name="甲")
        self.assertEqual([r["id"] for r in self.node.routes], [],
                         "已删除的路由被旧表复活了")

    def test_dropped_route_comes_back_after_the_ttl(self) -> None:
        """删除记录必须有有效期，否则对端重建同名路由也永远回不来。"""
        self.node.set_routes([route("r-ttl", "node-a", "node-b")],
                             persist=False, author_id="node-a", author_name="甲")
        self.node.set_routes([], persist=False, drop=["r-ttl"])
        self.assertEqual([r["id"] for r in self.node.routes], [])

        # 把删除时间往前拨，模拟过了有效期
        import time as _time

        self.node._dropped_ids["r-ttl"] = _time.time() - (AudioMixingNode.DROPPED_TTL + 1.0)

        self.node.set_routes([route("r-ttl", "node-a", "node-b")],
                             persist=False, author_id="node-a", author_name="甲")
        self.assertEqual([r["id"] for r in self.node.routes], ["r-ttl"],
                         "过了有效期之后同名路由仍然回不来 —— 删除记录成了永久拉黑")


class StaleSourceDeviceTests(unittest.TestCase):
    """配置里记着的采集设备消失后，不能一直拿旧名字去开。"""

    def setUp(self) -> None:
        self.node = make_node("本机", "node-self")
        self.addCleanup(self.node.stop)

    def _fake_devices(self, names: list[str]) -> None:
        # simulate=True 时 default_source_spec() 会返回测试音，这里要测的是真实选择逻辑。
        # 同时把"后端可用性"打桩掉：不这样做就要真的导入 wasapi 后端，而那个导入是
        # 全局副作用，会打乱其它测试（曾经一次搞坏 9 个用例）。打桩只影响本用例。
        self.node.simulate = False
        patcher = unittest.mock.patch.object(
            audio_base, "available_backends", lambda: {"wasapi": True, "file": True, "null": True})
        patcher.start()
        self.addCleanup(patcher.stop)
        items = []
        for i, name in enumerate(names):
            items.append(types.SimpleNamespace(
                name=name, kind="sink", kind_detail="render",
                backend="wasapi", is_default=(i == 0)))
        self.node.devices = items

    def test_missing_configured_device_falls_back_to_a_live_one(self) -> None:
        """设备拔掉/断开之后，采集源要自动退回当前可用的设备。

        现场故障：配置里记着"耳机 (某型号)"，设备断开后采集端每次都
        start failed，一个字节都产不出来 —— 对端永远听不到声音。
        """
        self._fake_devices(["扬声器 (可用的)", "耳机 (还在的)"])
        self.node.config.source_device = "耳机 (已经拔掉的型号)"

        spec = self.node.default_source_spec()
        self.assertNotEqual(spec.get("device"), "耳机 (已经拔掉的型号)",
                            "仍然拿着一个不存在的设备名去采集")
        self.assertIn(spec.get("device"), ["扬声器 (可用的)", "耳机 (还在的)"])

    def test_existing_configured_device_is_kept(self) -> None:
        """设备还在的时候，必须尊重用户的选择，不能自作主张换掉。"""
        self._fake_devices(["扬声器 (可用的)", "耳机 (还在的)"])
        self.node.config.source_device = "耳机 (还在的)"

        spec = self.node.default_source_spec()
        self.assertEqual(spec.get("device"), "耳机 (还在的)",
                         "用户选定的采集设备还在，却被换掉了")


class RoutePersistenceAtomicityTests(unittest.TestCase):
    """★ V3.0.0：严格保存路由失败时，运行态和磁盘状态都不能“半生效”。"""

    def setUp(self) -> None:
        self.node = make_node("本机", "node-self")
        self.addCleanup(self.node.stop)

    def test_strict_save_failure_rolls_back_routes_epoch_and_dropped_ids(self) -> None:
        self.node.set_routes([route("r-old", "node-self", "node-a")], persist=False)
        old_routes = [dict(r) for r in self.node.routes]
        old_epoch = self.node.route_epoch()
        old_cfg_routes = [dict(r) for r in self.node.config.routes]
        old_cfg_epoch = self.node.config.route_epoch
        old_dropped = dict(self.node._dropped_ids)

        with unittest.mock.patch.object(self.node.config, "save", side_effect=OSError("disk full")), \
                unittest.mock.patch.object(self.node, "apply_routes") as apply_mock, \
                unittest.mock.patch.object(self.node, "push_peer_stats_now") as push_mock:
            with self.assertRaises(OSError):
                self.node.set_routes([route("r-new", "node-self", "node-a")], strict=True)

        self.assertEqual([r["id"] for r in self.node.routes], [r["id"] for r in old_routes])
        self.assertEqual(self.node.route_epoch(), old_epoch)
        self.assertEqual([r["id"] for r in self.node.config.routes],
                         [r["id"] for r in old_cfg_routes])
        self.assertEqual(self.node.config.route_epoch, old_cfg_epoch)
        self.assertEqual(self.node._dropped_ids, old_dropped)
        apply_mock.assert_not_called()
        push_mock.assert_not_called()

        # 带 drop 的严格保存失败同样不能把路由删掉，也不能把 id 留在删除名单里
        with unittest.mock.patch.object(self.node.config, "save", side_effect=OSError("disk full")), \
                unittest.mock.patch.object(self.node, "apply_routes") as apply_mock, \
                unittest.mock.patch.object(self.node, "push_peer_stats_now") as push_mock:
            with self.assertRaises(OSError):
                self.node.set_routes([], drop=["r-old"], strict=True)

        self.assertEqual([r["id"] for r in self.node.routes], ["r-old"])
        self.assertNotIn("r-old", self.node._dropped_ids)
        self.assertEqual(self.node.route_epoch(), old_epoch)
        apply_mock.assert_not_called()
        push_mock.assert_not_called()

    def test_webui_route_api_failure_restores_smart_link_and_gain_stamp(self) -> None:
        from audiomixing.webui import AudioMixingApi, ApiError

        self.node.config.smart_link = ["peer-1"]
        self.node.set_routes([route("r-listen", "peer-1", "node-self")],
                             persist=False, author_id="peer-1", author_name="手机")
        self.node.set_routes([route("r-out", "node-self", "peer-1",)],
                             persist=False)
        api = AudioMixingApi(self.node)

        with unittest.mock.patch.object(self.node.config, "save", side_effect=OSError("disk full")), \
                unittest.mock.patch.object(self.node, "apply_routes") as apply_mock, \
                unittest.mock.patch.object(self.node, "push_peer_stats_now") as push_mock:
            with self.assertRaises(ApiError):
                api.delete_route({"id": "r-listen"})

        self.assertIn("r-listen", [r["id"] for r in self.node.routes])
        self.assertIn("peer-1", self.node.config.smart_link)
        apply_mock.assert_not_called()
        push_mock.assert_not_called()

        with unittest.mock.patch.object(self.node.config, "save", side_effect=OSError("disk full")), \
                unittest.mock.patch.object(self.node, "apply_routes") as apply_mock, \
                unittest.mock.patch.object(self.node, "push_peer_stats_now") as push_mock:
            with self.assertRaises(ApiError):
                api.update_route({"id": "r-out", "gain": 0.5})

        out = [r for r in self.node.routes if r["id"] == "r-out"][0]
        self.assertAlmostEqual(float(out["gain"]), 1.0, places=3)
        self.assertNotIn("r-out", self.node._gain_local_at)
        apply_mock.assert_not_called()
        push_mock.assert_not_called()


class RoutePullSyncTests(unittest.TestCase):
    """★ V3.0.0：主动拉取的路由轮询、空表清理和所有权边界。"""

    def setUp(self) -> None:
        self.node = make_node("本机", "node-self")
        self.addCleanup(self.node.stop)
        self.node.apply_routes = lambda: None
        self.node.push_peer_stats_now = lambda: None
        self.node.config.save = lambda *a, **k: None

    def _patch_urlopen(self, routes_by_host: dict):
        def _open(url, timeout=None):
            host = url.split("://", 1)[1].split(":", 1)[0]
            info = routes_by_host[host]
            if url.endswith("/api/status"):
                return _FakeHttpResponse({"node": {"id": info["id"], "name": info["id"]}})
            if url.endswith("/api/routes"):
                return _FakeHttpResponse({"routes": info["routes"]})
            raise AssertionError(url)
        return unittest.mock.patch("audiomixing.route_service.urllib.request.urlopen", _open)

    def test_pull_rotates_across_more_than_two_peers(self) -> None:
        peers = [
            {"node_id": "peer-a", "name": "A", "host": "10.0.0.1", "web_port": 18001},
            {"node_id": "peer-b", "name": "B", "host": "10.0.0.2", "web_port": 18002},
            {"node_id": "peer-c", "name": "C", "host": "10.0.0.3", "web_port": 18003},
        ]
        self.node.peers_json = lambda: peers
        routes_by_host = {
            p["host"]: {"id": p["node_id"],
                        "routes": [route("r-" + p["node_id"], p["node_id"], "node-self")]}
            for p in peers
        }
        pulled: list[str] = []
        original_set_routes = self.node.set_routes

        def recording_set_routes(routes, **kwargs):
            pulled.append(str(kwargs.get("author_id") or ""))
            return original_set_routes(routes, **kwargs)

        self.node.set_routes = recording_set_routes
        rounds: list[list[str]] = []
        with self._patch_urlopen(routes_by_host):
            for _ in range(3):
                pulled.clear()
                self.node._pull_peer_routes_sync()
                rounds.append(list(pulled))

        self.assertEqual([len(r) for r in rounds], [2, 2, 2])
        self.assertEqual(rounds[0], ["peer-a", "peer-b"])
        self.assertIn("peer-c", rounds[1], "第三台对端不能永远排不到")
        self.assertEqual(set(sum(rounds, [])), {"peer-a", "peer-b", "peer-c"})

    def test_pull_empty_routes_clears_only_peer_owned_share(self) -> None:
        self.node.set_routes([route("r-self", "node-self", "peer-a")], persist=False)
        self.node.set_routes([route("r-peer", "peer-a", "node-self")],
                             persist=False, author_id="peer-a", author_name="A")
        self.node.peers_json = lambda: [
            {"node_id": "peer-a", "name": "A", "host": "10.0.0.1", "web_port": 18001}]
        with self._patch_urlopen({"10.0.0.1": {"id": "peer-a", "routes": []}}):
            self.node._pull_peer_routes_sync()
        self.assertEqual([r["id"] for r in self.node.routes], ["r-self"])
        self.assertEqual(self.node.routes[0].get("origin"), "node-self")

    def test_pull_invalid_shape_keeps_existing_peer_route(self) -> None:
        self.node.set_routes([route("r-peer", "peer-a", "node-self")],
                             persist=False, author_id="peer-a", author_name="A")
        self.node.peers_json = lambda: [
            {"node_id": "peer-a", "name": "A", "host": "10.0.0.1", "web_port": 18001}]
        with self._patch_urlopen({"10.0.0.1": {"id": "peer-a", "routes": "bad-shape"}}):
            self.node._pull_peer_routes_sync()
        self.assertEqual([r["id"] for r in self.node.routes], ["r-peer"])

    def test_pull_does_not_overwrite_other_owner_with_stale_copy(self) -> None:
        self.node.set_routes([
            {"id": "r-self", "from": ["node-self"], "to": ["peer-a"], "gain": 0.3,
             "origin": "node-self"},
        ], persist=False)
        stale = {"id": "r-self", "from": ["node-self"], "to": ["peer-a"],
                 "gain": 1.0, "origin": "node-self"}
        peer_owned = {"id": "r-peer", "from": ["peer-a"], "to": ["node-self"],
                      "gain": 1.0, "origin": "peer-a"}
        self.node.peers_json = lambda: [
            {"node_id": "peer-a", "name": "A", "host": "10.0.0.1", "web_port": 18001}]
        with self._patch_urlopen({"10.0.0.1": {"id": "peer-a", "routes": [stale, peer_owned]}}):
            self.node._pull_peer_routes_sync()
        by_id = {r["id"]: r for r in self.node.routes}
        self.assertAlmostEqual(float(by_id["r-self"]["gain"]), 0.3, places=3,
                               msg="对端的旧整表副本不能覆盖本机路由")
        self.assertIn("r-peer", by_id)


class RoutePushEpochCooldownTests(unittest.TestCase):
    """★ V3.0.0：作者的 epoch 水位建立后，无 epoch 旧包不能再把路由倒回去。"""

    def test_legacy_push_rejected_after_epoch_push_from_same_author(self) -> None:
        node = make_node("A机", "node-a")
        self.addCleanup(node.stop)
        node.config.save = lambda *a, **k: None
        node.apply_routes = lambda: None
        node.push_peer_stats_now = lambda: None
        node.registry.update({"wl": 1, "id": "node-b", "name": "B机",
                              "audio_port": 47990, "web_port": 1}, "192.168.1.50")
        now = time.time()
        node.receiver.control_messages.append({
            "_type": "ROUTE", "from": "node-b", "_from": "192.168.1.50:54321",
            "epoch": 5, "ts": now + 100,
            "routes": [route("r-epoch", "node-b", "node-a")],
        })
        node._apply_pushed_routes()
        self.assertEqual([r["id"] for r in node.routes], ["r-epoch"])

        node.receiver.control_messages.append({
            "_type": "ROUTE", "from": "node-b", "_from": "192.168.1.50:54321",
            "epoch": 0, "ts": now + 200,
            "routes": [route("r-legacy", "node-b", "node-a")],
        })
        node._apply_pushed_routes()
        self.assertEqual([r["id"] for r in node.routes], ["r-epoch"],
                         "已建立 epoch 水位的作者不能用无 epoch 旧包回滚路由")


if __name__ == "__main__":
    unittest.main(verbosity=2)
