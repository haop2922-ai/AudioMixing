"""MCP 工具层的纯逻辑测试：不启动 HTTP，也不改真实配置。"""

from __future__ import annotations

import os
import pathlib
import tempfile
import unittest
from unittest import mock

from audiomixing import mcp_server as mcp


class TestRouteMatching(unittest.TestCase):
    def test_direction_and_device_fields(self):
        route = {
            "to": ["peer-1"],
            "from": ["peer-2"],
            "sink_device": "sink-1",
            "source_device": "src-1",
        }
        self.assertTrue(mcp._route_matches(route, ["peer-1"], "to"))
        self.assertFalse(mcp._route_matches(route, ["peer-1"], "from"))
        self.assertTrue(mcp._route_matches(route, ["peer-2"], "from"))
        self.assertTrue(mcp._route_matches(route, ["sink-1"], "to"))
        self.assertTrue(mcp._route_matches(route, ["src-1"], "from"))

    def test_wildcard_matches(self):
        self.assertTrue(mcp._route_matches({"to": ["*"]}, ["anything"], "to"))
        self.assertFalse(mcp._route_matches({"to": ["*"]}, ["anything"], "from"))


class TestDeviceResolve(unittest.TestCase):
    def test_same_name_on_sink_and_source_is_ambiguous(self):
        peers = [{"id": "peer-1", "name": "设备A"}]
        devices = [("sinks", {"id": "sink-1", "name": "设备A"}),
                   ("sources", {"id": "src-1", "name": "设备A"})]
        matches = mcp._resolve("设备A", peers, devices)
        self.assertEqual({m["kind"] for m in matches}, {"peer", "sink", "source"})

    def test_id_exact_match(self):
        peers = []
        devices = [("sinks", {"id": "sink-1", "name": "耳机"})]
        matches = mcp._resolve("sink-1", peers, devices)
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["kind"], "sink")


class TestAuditFailure(unittest.TestCase):
    """★ 2.46.15：审计日志写不进去只能记原因，不能让工具调用失败。"""

    def test_bad_appdata_does_not_raise_and_records_reason(self):
        with tempfile.TemporaryDirectory(prefix="am-audit-") as tmp:
            blocker = pathlib.Path(tmp) / "not-a-directory"
            blocker.write_text("x", encoding="utf-8")
            before = mcp._AUDIT_ERROR_COUNT
            with mock.patch.dict(os.environ, {"APPDATA": str(blocker)}):
                mcp._audit("selftest", {"a": 1}, {"ok": True})
            self.assertEqual(mcp._AUDIT_ERROR_COUNT, before + 1)
            self.assertRegex(mcp._AUDIT_LAST_ERROR,
                             r"(FileExistsError|NotADirectoryError)")


class TestJsonRpcRobustness(unittest.TestCase):
    """★ 2026-11-30：一条坏消息只能回错误，不能把整个 MCP 进程带走。"""

    def test_non_object_params_gets_invalid_params(self):
        reply = mcp._handle({"jsonrpc": "2.0", "id": 7, "method": "initialize",
                             "params": []})
        self.assertEqual(reply["id"], 7)
        self.assertEqual(reply["error"]["code"], -32602)

    def test_non_object_arguments_gets_invalid_params(self):
        reply = mcp._handle({"jsonrpc": "2.0", "id": 8, "method": "tools/call",
                             "params": {"name": "get_state", "arguments": ["x"]}})
        self.assertEqual(reply["id"], 8)
        self.assertEqual(reply["error"]["code"], -32602)


if __name__ == "__main__":
    unittest.main()