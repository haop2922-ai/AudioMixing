"""使用须知接受状态与「支持作者」本地计时。

★ 2.59.15：状态单独放个人配置目录里的 ui_state.json，不写 config.json，
不参与升级/备份逻辑；删除个人配置时一起清掉。只在本地读写，不联网。
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

from .config import config_dir

SUPPORT_THRESHOLD_SECONDS = 48 * 3600

_LOCK = threading.RLock()


def state_path() -> Path:
    return config_dir() / "ui_state.json"


def _defaults() -> dict[str, Any]:
    return {
        "notice_accepted": False,
        "support_seconds": 0.0,
        "support_prompt_shown": False,
    }


def load_state() -> dict[str, Any]:
    state = _defaults()
    try:
        raw = json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return state
    if not isinstance(raw, dict):
        return state
    state["notice_accepted"] = bool(raw.get("notice_accepted"))
    try:
        state["support_seconds"] = max(0.0, float(raw.get("support_seconds") or 0.0))
    except (TypeError, ValueError):
        state["support_seconds"] = 0.0
    state["support_prompt_shown"] = bool(raw.get("support_prompt_shown"))
    return state


def _save_state(state: dict[str, Any]) -> None:
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def notice_accepted() -> bool:
    with _LOCK:
        return bool(load_state().get("notice_accepted"))


def accept_notice() -> dict[str, Any]:
    with _LOCK:
        state = load_state()
        state["notice_accepted"] = True
        _save_state(state)
        return state


def support_status() -> dict[str, Any]:
    with _LOCK:
        state = load_state()
    seconds = float(state.get("support_seconds") or 0.0)
    entry_visible = seconds >= SUPPORT_THRESHOLD_SECONDS
    return {
        "entry_visible": entry_visible,
        "popup_pending": entry_visible and not bool(state.get("support_prompt_shown")),
        "support_seconds": round(seconds, 1),
        "threshold_seconds": SUPPORT_THRESHOLD_SECONDS,
        "prompt_shown": bool(state.get("support_prompt_shown")),
    }


def add_support_seconds(seconds: float) -> dict[str, Any]:
    delta = float(seconds or 0.0)
    if delta <= 0:
        return load_state()
    with _LOCK:
        state = load_state()
        state["support_seconds"] = max(0.0, float(state.get("support_seconds") or 0.0) + delta)
        _save_state(state)
        return state


def mark_support_prompt_shown() -> dict[str, Any]:
    with _LOCK:
        state = load_state()
        state["support_prompt_shown"] = True
        _save_state(state)
        return state


class UsageTracker:
    """按实际运行时间累计电脑端使用时长；睡眠/退出期间不计时。"""

    def __init__(self, interval: float = 10.0, flush_interval: float = 30.0) -> None:
        self.interval = max(1.0, float(interval))
        self.flush_interval = max(self.interval, float(flush_interval))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="audiomixing-usage-tracker", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        last = time.monotonic()
        pending = 0.0
        while not self._stop.wait(self.interval):
            now = time.monotonic()
            delta = now - last
            last = now
            # 系统睡眠/时钟跳变时单次间隔会异常大，不计入“实际运行”。
            if delta < 0:
                delta = 0.0
            elif delta > self.interval * 3.0:
                delta = self.interval
            pending += delta
            if pending >= self.flush_interval:
                try:
                    add_support_seconds(pending)
                except OSError:
                    pass
                pending = 0.0
        now = time.monotonic()
        delta = max(0.0, min(now - last, self.interval * 3.0))
        pending += delta
        if pending > 0:
            try:
                add_support_seconds(pending)
            except OSError:
                pass

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(2.0, self.interval + 2.0))
        self._thread = None
