"""测试公共沙箱与辅助函数（不直接包含测试用例，避免被 unittest discover 收集）。

★ 从 test_audiomixing.py 抽出：所有测试统一使用临时 AUDIOMIXING_HOME，
  避免写入用户真实的 %APPDATA%\\AudioMixing\\config.json，并在退出时清理。
"""

from __future__ import annotations

import atexit
import os
import pathlib
import shutil
import socket
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_SANDBOXES: list[pathlib.Path] = []


def _mkdtemp(prefix: str = "") -> pathlib.Path:
    """建一个测试沙箱，并登记到退出时统一删除。"""
    path = pathlib.Path(tempfile.mkdtemp(prefix=prefix))
    _SANDBOXES.append(path)
    return path


def _cleanup_sandboxes() -> None:
    for path in _SANDBOXES:
        shutil.rmtree(path, ignore_errors=True)


atexit.register(_cleanup_sandboxes)
_TEST_SANDBOX = _mkdtemp(prefix="audiomixing-tests-")
os.environ["AUDIOMIXING_HOME"] = str(_TEST_SANDBOX)

# ★ 2026-11-02：单元测试不能去"拉取对端路由表"（会拉进用户真实 17800 实例的路由）。
#   所有拆出的测试文件都先 import 本模块，因此隔离放在这里统一生效。
from audiomixing.engine import AudioMixingNode as _AudioMixingNode  # noqa: E402

_AudioMixingNode._pull_peer_routes = lambda self: None  # noqa: E731


def free_udp_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port
