"""PC 端公开控制接口 v1（面向第三方 UI / Studio / ComfyUI 等外部前端）。

定位
    - 现有面板页面继续使用原来的 ``/api/*``，语义不变；
    - 这里只提供新增的稳定命名空间 ``/api/v1/*``，版本号只在破坏性变更时增加；
    - 外部界面可以完全替代内置 UI，只需要通过 HTTP 调用本模块；
    - 默认只读/普通控制开放，高危本机管理动作需要显式 ``AUDIOMIXING_API_ADMIN=1``。

响应格式（所有 /api/v1/* JSON 接口一致）::

    成功: {"ok": true,  "data": {...}}
    失败: {"ok": false, "error": {"code": "...", "message": "...", "status": 400}}

鉴权由 HTTP 层负责：本机回环免令牌；非本机请求必须带 ``X-AudioMixing-Token``
（现有局域网写令牌）或 ``Authorization: Bearer <token>``。
"""

from __future__ import annotations

import os
import time
from typing import Any

from . import __version__
from . import skins

API_VERSION = 1

# 端点清单会同时出现在 GET /api/v1/capabilities 与控制台说明里；新增接口必须登记。
ENDPOINTS: list[dict[str, Any]] = [
    {"method": "GET", "path": "/api/v1/health", "scope": "read", "description": "健康检查与版本"},
    {"method": "GET", "path": "/api/v1/capabilities", "scope": "read", "description": "能力/端点/皮肤清单"},
    {"method": "GET", "path": "/api/v1/status", "scope": "read", "description": "节点综合状态（替代 tick 快照）"},
    {"method": "GET", "path": "/api/v1/devices", "scope": "read", "description": "本机音频设备（?refresh=1 强制刷新）"},
    {"method": "GET", "path": "/api/v1/peers", "scope": "read", "description": "局域网设备列表"},
    {"method": "GET", "path": "/api/v1/routes", "scope": "read", "description": "路由表"},
    {"method": "PUT", "path": "/api/v1/routes", "scope": "control", "description": "整表保存路由"},
    {"method": "POST", "path": "/api/v1/routes", "scope": "control", "description": "整表保存路由（POST 兼容）"},
    {"method": "POST", "path": "/api/v1/routes/add", "scope": "control", "description": "添加一条路由"},
    {"method": "POST", "path": "/api/v1/routes/update", "scope": "control", "description": "更新一条路由"},
    {"method": "POST", "path": "/api/v1/routes/delete", "scope": "control", "description": "删除一条路由"},
    {"method": "POST", "path": "/api/v1/routes/purge-stale", "scope": "control", "description": "清理失效路由"},
    {"method": "POST", "path": "/api/v1/peers/add", "scope": "control", "description": "手动添加设备"},
    {"method": "POST", "path": "/api/v1/peers/remove", "scope": "control", "description": "移除手动设备"},
    {"method": "POST", "path": "/api/v1/identity/merge", "scope": "control", "description": "合并设备身份"},
    {"method": "POST", "path": "/api/v1/relation/merge", "scope": "control", "description": "合并设备关系"},
    {"method": "POST", "path": "/api/v1/relation/split", "scope": "control", "description": "拆分设备关系"},
    {"method": "GET", "path": "/api/v1/settings", "scope": "read", "description": "当前配置"},
    {"method": "PUT", "path": "/api/v1/settings", "scope": "control", "description": "更新配置（与 PATCH/POST 同）"},
    {"method": "PATCH", "path": "/api/v1/settings", "scope": "control", "description": "更新配置"},
    {"method": "GET", "path": "/api/v1/theme", "scope": "read", "description": "主题设置"},
    {"method": "PUT", "path": "/api/v1/theme", "scope": "control", "description": "更新主题设置"},
    {"method": "GET", "path": "/api/v1/multout", "scope": "read", "description": "多路输出/音源设备快照（?refresh=1）"},
    {"method": "PUT", "path": "/api/v1/multout", "scope": "control", "description": "设置多路输出（等同 Studio mix）"},
    {"method": "POST", "path": "/api/v1/mix", "scope": "control", "description": "设置混音多路输出（Studio mix 别名）"},
    {"method": "POST", "path": "/api/v1/audio/recover", "scope": "control", "description": "恢复声音/重开播放端"},
    {"method": "POST", "path": "/api/v1/test-tone", "scope": "control", "description": "测试音"},
    {"method": "GET", "path": "/api/v1/zone", "scope": "read", "description": "域状态"},
    {"method": "POST", "path": "/api/v1/zone", "scope": "control", "description": "域操作（与内置面板 zone_action 一致）"},
    {"method": "GET", "path": "/api/v1/broadcast", "scope": "read", "description": "广播状态"},
    {"method": "POST", "path": "/api/v1/broadcast", "scope": "control", "description": "开关广播/设置广播音源"},
    {"method": "GET", "path": "/api/v1/logs", "scope": "read", "description": "日志"},
    {"method": "GET", "path": "/api/v1/streams", "scope": "read", "description": "音频流统计"},
    {"method": "GET", "path": "/api/v1/apps", "scope": "read", "description": "正在出声的 App 列表"},
    {"method": "GET", "path": "/api/v1/app", "scope": "read", "description": "手机安装包/APK 信息"},
    {"method": "GET", "path": "/api/v1/mic", "scope": "read", "description": "手机/网络麦克风音源列表"},
    {"method": "POST", "path": "/api/v1/mic/gain", "scope": "control", "description": "设置网络音源增益"},
    {"method": "POST", "path": "/api/v1/mic/mute", "scope": "control", "description": "静音/取消静音网络音源"},
    {"method": "POST", "path": "/api/v1/mic/revoke", "scope": "control", "description": "撤销手机推流会话与令牌"},
    {"method": "GET", "path": "/api/v1/net", "scope": "read", "description": "本机网卡与局域网地址"},
    {"method": "GET", "path": "/api/v1/monitor", "scope": "read", "description": "监控关系图数据"},
    {"method": "POST", "path": "/api/v1/monitor/disconnect", "scope": "control", "description": "断开某条链路（kind/id 同内置监控页）"},
    {"method": "GET", "path": "/api/v1/guide", "scope": "read", "description": "快速上手自检"},
    {"method": "GET", "path": "/api/v1/netcheck", "scope": "read", "description": "网络体检"},
    {"method": "GET", "path": "/api/v1/diagnose", "scope": "read", "description": "诊断报告 JSON"},
    {"method": "GET", "path": "/api/v1/notice", "scope": "control", "description": "使用须知状态（仅本机）"},
    {"method": "POST", "path": "/api/v1/notice/accept", "scope": "control", "description": "同意使用须知（仅本机）"},
    {"method": "POST", "path": "/api/v1/notice/decline", "scope": "control", "description": "拒绝使用须知（仅本机）"},
    {"method": "GET", "path": "/api/v1/support", "scope": "control", "description": "支持作者提示状态（仅本机）"},
    {"method": "POST", "path": "/api/v1/support/prompt-shown", "scope": "control", "description": "记录支持作者提示已显示（仅本机）"},
    {"method": "POST", "path": "/api/v1/token/rotate", "scope": "control", "description": "更换局域网写令牌（仅本机）"},
    {"method": "POST", "path": "/api/v1/mcp/open", "scope": "control", "description": "打开 AI 控制配置文件（仅本机）"},
    {"method": "POST", "path": "/api/v1/report", "scope": "control", "description": "生成诊断包并复制说明（仅本机）"},
    {"method": "POST", "path": "/api/v1/report/open", "scope": "control", "description": "打开最近诊断包位置（仅本机）"},
    {"method": "GET", "path": "/api/v1/automations", "scope": "read", "description": "自动化规则"},
    {"method": "POST", "path": "/api/v1/automations", "scope": "control", "description": "保存自动化规则"},
    {"method": "POST", "path": "/api/v1/automations/run", "scope": "control", "description": "运行自动化"},
    {"method": "POST", "path": "/api/v1/automations/share", "scope": "control", "description": "分享自动化到手机"},
    {"method": "POST", "path": "/api/v1/automations/share/status", "scope": "control", "description": "查询自动化分享状态"},
    {"method": "POST", "path": "/api/v1/guide/fix", "scope": "control", "description": "修复快速上手自检发现的问题"},
    {"method": "GET", "path": "/api/v1/bluetooth", "scope": "read", "description": "蓝牙缓存设备"},
    {"method": "POST", "path": "/api/v1/bluetooth/connect", "scope": "control", "description": "连接蓝牙设备"},
    {"method": "POST", "path": "/api/v1/bluetooth/disconnect", "scope": "control", "description": "断开蓝牙设备"},
    {"method": "POST", "path": "/api/v1/bluetooth/always", "scope": "control", "description": "长期放行蓝牙设备（常开名单）"},
    {"method": "POST", "path": "/api/v1/bluetooth/cleanup", "scope": "control", "description": "清理本程序旧蓝牙记录"},
    {"method": "GET", "path": "/api/v1/skins", "scope": "control", "description": "皮肤列表与当前启用皮肤"},
    {"method": "PUT", "path": "/api/v1/skins/active", "scope": "control", "description": "启用/停用皮肤（body.active 为空停用）"},
    {"method": "POST", "path": "/api/v1/skins/active", "scope": "control", "description": "启用/停用皮肤（POST 兼容）"},
    {"method": "DELETE", "path": "/api/v1/skins/active", "scope": "control", "description": "停用皮肤"},
    {"method": "GET", "path": "/api/v1/firewall/result", "scope": "read", "description": "防火墙放行结果"},
    {"method": "GET", "path": "/api/v1/update/status", "scope": "read", "description": "自动更新状态"},
    {"method": "GET", "path": "/api/v1/mcp/config", "scope": "read", "description": "MCP 配置信息"},
    {"method": "POST", "path": "/api/v1/firewall", "scope": "admin", "description": "放行防火墙（需 AUDIOMIXING_API_ADMIN=1 且本机）"},
    {"method": "POST", "path": "/api/v1/update/install", "scope": "admin", "description": "打开更新安装包（需 admin 且本机）"},
    {"method": "POST", "path": "/api/v1/uninstall", "scope": "admin", "description": "卸载（需 admin 且本机）"},
]


class ApiV1Error(Exception):
    def __init__(self, message: str, status: int = 400, code: str = "bad_request") -> None:
        super().__init__(message)
        self.status = int(status)
        self.code = str(code or "bad_request")


def _env_true(name: str) -> bool:
    return str(os.environ.get(name) or "").strip().lower() not in ("", "0", "false", "off", "no")


def _q(query: dict[str, list[str]] | dict[str, Any], key: str, default: str = "") -> str:
    if not isinstance(query, dict):
        return default
    value = query.get(key, default)
    if isinstance(value, (list, tuple)):
        return str(value[0]) if value else default
    return str(value) if value is not None else default


def _q_bool(query: dict[str, Any], key: str) -> bool:
    return _q(query, key, "").strip().lower() in ("1", "true", "yes", "on")


def _dict_body(body: Any) -> dict[str, Any]:
    if body is None:
        return {}
    if not isinstance(body, dict):
        raise ApiV1Error("请求体必须是 JSON 对象", 400, "invalid_body")
    return body


class PublicApi:
    """把现有 AudioMixingApi/节点的能力包装为稳定的 /api/v1 JSON 接口。"""

    def __init__(self, api: Any) -> None:
        self.api = api
        self.node = api.node

    # -- 公共辅助 ----------------------------------------------------------
    def _require_local(self, local: bool) -> None:
        if not local:
            raise ApiV1Error("该操作只允许在本机调用", 403, "local_only")

    def _require_admin(self, local: bool) -> None:
        self._require_local(local)
        if not _env_true("AUDIOMIXING_API_ADMIN"):
            raise ApiV1Error("高危接口默认关闭：启动时显式设置 AUDIOMIXING_API_ADMIN=1 后可用",
                             403, "admin_disabled")

    def _capabilities(self) -> dict[str, Any]:
        admin = _env_true("AUDIOMIXING_API_ADMIN")
        endpoints = []
        for row in ENDPOINTS:
            item = dict(row)
            item["available"] = True if row["scope"] != "admin" else admin
            if row["scope"] == "admin":
                item["local_only"] = True
            endpoints.append(item)
        return {
            "api_version": API_VERSION,
            "app": "audiomixing",
            "version": __version__,
            "headless": _env_true("AUDIOMIXING_HEADLESS")
                        or str(os.environ.get("AUDIOMIXING_NO_PANEL") or "").strip().lower()
                        not in ("", "0", "false"),
            "auth": {
                "local": "本机回环免令牌",
                "remote": "X-AudioMixing-Token 或 Authorization: Bearer",
            },
            "admin_enabled": admin,
            "skin_schema": skins.SKIN_SCHEMA,
            "skin_api_version": skins.PUBLIC_API_VERSION,
            "skin_disabled": skins._env_disabled(),
            "endpoints": endpoints,
        }

    def _multiout_snapshot(self, refresh: bool = False) -> dict[str, Any]:
        from .webui import _multi_view

        node = self.node
        out = node.multi_out.stats()
        try:
            devices_now = node.refresh_devices(force=bool(refresh))
        except Exception:
            devices_now = []
        out["available"] = node.multi_out.available_devices(devices=devices_now)
        out = _multi_view(node, out)
        mics: list[dict[str, str]] = []
        seen_mics: set[str] = set()
        for d in devices_now or []:
            try:
                if str(getattr(d, "kind", "")) != "source" or str(getattr(d, "backend", "")) != "wasapi":
                    continue
                detail = str(getattr(d, "kind_detail", "") or "").lower()
                if detail in ("loopback", "file", "generated", ""):
                    continue
                name = str(getattr(d, "name", "") or "").strip()
                if not name or name.lower() in seen_mics:
                    continue
                seen_mics.add(name.lower())
                mics.append({"name": name, "kind_detail": detail})
            except Exception:
                continue
        out["mics"] = mics
        try:
            from .audio import apps as app_mod

            out["apps"] = app_mod.list_audio_apps()
        except Exception as exc:
            out["apps"] = {"supported": False, "reason": str(exc), "apps": []}
        try:
            spec = node.default_source_spec() or {}
            out["capture"] = {
                "device": str(spec.get("device") or ""),
                "loopback": bool(spec.get("loopback")),
                "label": "本机桌面音频" if spec.get("loopback") else "麦克风 / 输入",
            }
        except Exception:
            out["capture"] = {}
        return out

    def _set_multout(self, body: dict[str, Any]) -> dict[str, Any]:
        from .webui import parse_multi_out_devices

        payload = body
        if "devices" not in payload and isinstance(payload.get("outputs"), list):
            payload = dict(payload)
            payload["devices"] = payload.get("outputs")
        if "devices" not in payload:
            raise ApiV1Error("缺少 devices 列表", 400, "invalid_body")
        items = parse_multi_out_devices(payload.get("devices"))
        gain_only = bool(body.get("gain_only"))
        self.node.set_multi_out(items, gain_only=gain_only)
        return self._multiout_snapshot(refresh=False)

    def _broadcast_state(self) -> dict[str, Any]:
        node = self.node
        sources = [str(s).strip() for s in node.config.channel_sources if str(s).strip()]
        excluded = [str(s).strip() for s in getattr(node.config, "broadcast_excluded", [])]
        return {
            "broadcast": bool(node.config.broadcast),
            "sources": sources,
            "excluded": excluded,
            "local": bool(getattr(node.config, "local", False)),
        }

    def _set_broadcast(self, body: dict[str, Any]) -> dict[str, Any]:
        node = self.node
        turn_on = bool(body.get("on"))
        name = str(body.get("name") or "").strip()
        current = [str(s).strip() for s in node.config.channel_sources if str(s).strip()]
        excluded = [str(s).strip() for s in getattr(node.config, "broadcast_excluded", [])]
        stop_transport = not turn_on and not name
        warning = ""
        if name and turn_on:
            try:
                known = name.lower() in node._local_capture_names() or name.lower() in node._phone_names()
            except Exception:
                known = True
            if not known:
                warning = "该音源当前没有在送声音，未设为广播音源"
                turn_on = False
        if name:
            if turn_on:
                if name not in current:
                    node.config.channel_sources = current + [name]
                node.config.broadcast_excluded = [s for s in excluded if s != name]
            else:
                node.config.broadcast_excluded = excluded + ([] if name in excluded else [name])
                try:
                    usable, _missing = node._live_channel_sources()
                except Exception:
                    usable = [s for s in current if s not in excluded and s != name]
                if not [s for s in usable if s not in node.config.broadcast_excluded]:
                    stop_transport = True
        if turn_on:
            node.config.broadcast = True
            node.config.listen = False
            node.config.local = True
        elif stop_transport:
            node.config.broadcast = False
        try:
            node.config.save(strict=True)
        except OSError as exc:
            raise ApiV1Error("保存广播设置失败：%s" % exc, 500, "save_failed") from exc
        try:
            node.wake()
        except Exception:
            pass
        result = self._broadcast_state()
        result.update({"ok": True, "mine": bool(name) and name in result["sources"]
                       and name not in result["excluded"], "warning": warning})
        return result

    # -- 分发 --------------------------------------------------------------
    def dispatch(self, method: str, path: str, query: dict[str, Any] | None,
                 body: Any, *, local: bool) -> tuple[int, dict[str, Any]]:
        method = str(method or "GET").upper()
        path = "/" + str(path or "").strip("/")
        q = query or {}
        data_body = _dict_body(body) if method in ("POST", "PUT", "PATCH", "DELETE") else {}
        try:
            result = self._dispatch(method, path, q, data_body, local=bool(local))
            if isinstance(result, dict) and result.get("ok") is True and set(result.keys()) <= {
                    "ok", "warning", "mine", "local", "broadcast", "sources", "excluded"}:
                return 200, {"ok": True, "data": result}
            return 200, {"ok": True, "data": result}
        except ApiV1Error as exc:
            return exc.status, {"ok": False, "error": {
                "code": exc.code, "message": str(exc), "status": exc.status}}
        except Exception as exc:
            from .webui import ApiError

            if isinstance(exc, ApiError):
                return exc.status, {"ok": False, "error": {
                    "code": "api_error", "message": str(exc), "status": exc.status}}
            return 500, {"ok": False, "error": {
                "code": "internal_error", "message": "%s: %s" % (type(exc).__name__, exc),
                "status": 500}}

    def _dispatch(self, method: str, path: str, q: dict[str, Any],
                  body: dict[str, Any], *, local: bool) -> Any:
        api = self.api
        node = self.node

        if method == "GET":
            if path == "/api/v1/health":
                return {
                    "ok": True, "app": "audiomixing", "version": __version__,
                    "api_version": API_VERSION,
                    "uptime_s": round(max(0.0, time.time() - getattr(node, "started_at", time.time())), 1),
                }
            if path == "/api/v1/capabilities":
                return self._capabilities()
            if path == "/api/v1/status":
                out = api.status()
                out["api_version"] = API_VERSION
                return out
            if path == "/api/v1/devices":
                refresh = _q_bool(q, "refresh")
                if refresh:
                    try:
                        node.refresh_devices(force=True)
                    except Exception:
                        pass
                return api.devices()
            if path == "/api/v1/peers":
                return api.peers()
            if path == "/api/v1/routes":
                return api.routes()
            if path == "/api/v1/settings":
                return {"config": node.config.to_json()}
            if path == "/api/v1/theme":
                return api.theme()
            if path == "/api/v1/multout":
                return self._multiout_snapshot(refresh=_q_bool(q, "refresh"))
            if path == "/api/v1/zone":
                return node.zone_status()
            if path == "/api/v1/broadcast":
                return self._broadcast_state()
            if path == "/api/v1/logs":
                return api.logs()
            if path == "/api/v1/streams":
                return api.streams()
            if path == "/api/v1/apps":
                try:
                    from .audio import apps as app_mod

                    return app_mod.list_audio_apps()
                except Exception as exc:
                    return {"supported": False, "reason": str(exc), "apps": []}
            if path == "/api/v1/app":
                from .webui import apk_display_name, apk_info, apk_path

                apk = apk_path()
                info = apk_info() or {}
                return {
                    "available": apk is not None,
                    "size_mb": round(apk.stat().st_size / 1048576.0, 1) if apk else 0,
                    "size_kb": round(apk.stat().st_size / 1024.0, 1) if apk else 0,
                    "name": apk_display_name(apk) if apk else "",
                    "sha1": info.get("sha1", ""),
                    "path": info.get("path", ""),
                    "bytes": info.get("bytes", 0),
                }
            if path == "/api/v1/mic":
                from .audio.backends import netmic as netmic_backend

                live_mics = netmic_backend.active()
                live = [m.describe() for m in live_mics]
                live_names = {m.name for m in live_mics}
                with netmic_backend._LOCK:
                    quiet = [m.describe() for m in netmic_backend.MICS.values()
                             if m.bytes_in > 0 and m.name not in live_names]
                return {"mics": live, "stopped": quiet}
            if path == "/api/v1/net":
                return api.network()
            if path == "/api/v1/monitor":
                return api.monitor()
            if path == "/api/v1/notice":
                state = api.notice_state()
                state = dict(state) if isinstance(state, dict) else {"accepted": bool(state)}
                state.setdefault("local", bool(local))
                return state
            if path == "/api/v1/support":
                return api.support_state() if local else {"entry_visible": False,
                                                          "popup_pending": False}
            if path == "/api/v1/guide":
                return api.guide()
            if path == "/api/v1/netcheck":
                return api.netcheck()
            if path == "/api/v1/diagnose":
                return api.diagnose()
            if path == "/api/v1/automations":
                return api.automations(with_devices=_q_bool(q, "devices"))
            if path == "/api/v1/bluetooth":
                from . import bluetooth

                bluetooth.request_refresh_async(max_age=60.0)
                return {
                    "available": bluetooth.available(),
                    "pending": not bluetooth.cache_ready(),
                    "devices": bluetooth.cached_devices(),
                    "radio": bluetooth.radio_state(force=False),
                }
            if path == "/api/v1/skins":
                return skins.list_skins()
            if path == "/api/v1/firewall/result":
                return api.firewall_result()
            if path == "/api/v1/update/status":
                return api.update_status()
            if path == "/api/v1/mcp/config":
                return api.mcp_config()
            raise ApiV1Error("未知接口：GET %s" % path, 404, "not_found")

        if method in ("PUT", "PATCH", "POST"):
            if path == "/api/v1/routes" and method in ("PUT", "POST"):
                return api.set_routes(body)
            if path == "/api/v1/routes/add":
                return api.add_route(body)
            if path == "/api/v1/routes/update":
                return api.update_route(body)
            if path == "/api/v1/routes/delete":
                return api.delete_route(body)
            if path == "/api/v1/routes/purge-stale":
                return api.purge_stale_routes()
            if path == "/api/v1/peers/add":
                return api.add_peer(body)
            if path == "/api/v1/peers/remove":
                return api.remove_peer(body)
            if path == "/api/v1/identity/merge":
                return api.identity_merge(body)
            if path == "/api/v1/relation/merge":
                return api.relation_merge(body)
            if path == "/api/v1/relation/split":
                return api.relation_split(body)
            if path == "/api/v1/settings":
                return api.set_settings(body)
            if path == "/api/v1/theme":
                return api.set_theme(body)
            if path in ("/api/v1/multout", "/api/v1/mix"):
                return self._set_multout(body)
            if path == "/api/v1/audio/recover":
                return api.recover_audio()
            if path == "/api/v1/test-tone":
                return api.test_tone(body)
            if path == "/api/v1/zone":
                try:
                    return node.zone_action(body)
                except ValueError as exc:
                    raise ApiV1Error(str(exc), 400, "invalid_zone_action") from exc
            if path == "/api/v1/broadcast":
                return self._set_broadcast(body)
            if path == "/api/v1/automations":
                return api.set_automations(body)
            if path == "/api/v1/automations/run":
                return api.run_automations(body)
            if path == "/api/v1/automations/share":
                return api.share_automation_to_phone(body)
            if path == "/api/v1/automations/share/status":
                return api.automation_share_status(body)
            if path == "/api/v1/guide/fix":
                return api.guide_fix(body)
            if path == "/api/v1/mic/gain":
                from .audio.backends import netmic as netmic_backend

                name = str(body.get("name") or "")
                try:
                    gain = float(body.get("gain") if body.get("gain") is not None else 1.0)
                except (TypeError, ValueError) as exc:
                    raise ApiV1Error("gain 必须是数字", 400, "invalid_body") from exc
                if not netmic_backend.set_gain(name, gain):
                    raise ApiV1Error("没有这个网络音源：%s" % name, 404, "not_found")
                return {"ok": True, "name": name, "gain": gain}
            if path == "/api/v1/mic/mute":
                from .audio.backends import netmic as netmic_backend

                name = str(body.get("name") or "")
                muted = bool(body.get("muted"))
                if not netmic_backend.set_muted(name, muted):
                    raise ApiV1Error("没有这个网络音源：%s" % name, 404, "not_found")
                return {"ok": True, "name": name, "muted": muted}
            if path == "/api/v1/mic/revoke":
                from .audio.backends import netmic as netmic_backend

                name = str(body.get("name") or "").strip()[:64]
                if not name:
                    raise ApiV1Error("缺少要撤销的音源名称", 400, "invalid_body")
                with netmic_backend._LOCK:
                    existed = name in netmic_backend.MICS
                netmic_backend.close_mic(name)
                revoked = api.revoke_mic_tokens(name)
                try:
                    node.wake()
                except Exception:
                    pass
                return {"ok": True, "name": name, "removed": bool(existed),
                        "tokens_revoked": int(revoked)}
            if path == "/api/v1/monitor/disconnect":
                code, result = api.monitor_disconnect(
                    str(body.get("kind") or ""), str(body.get("id") or ""))
                result = dict(result) if isinstance(result, dict) else {"ok": bool(result)}
                if code >= 400:
                    raise ApiV1Error(str(result.get("error") or result.get("note") or "断开发失败"),
                                     code, "monitor_disconnect_failed")
                return result
            if path == "/api/v1/token/rotate":
                self._require_local(local)
                return {"access_token": api.rotate_access_token()}
            if path == "/api/v1/mcp/open":
                self._require_local(local)
                return api.mcp_open()
            if path == "/api/v1/notice/accept":
                self._require_local(local)
                return api.accept_notice()
            if path == "/api/v1/notice/decline":
                self._require_local(local)
                return api.decline_notice()
            if path == "/api/v1/support/prompt-shown":
                self._require_local(local)
                return api.mark_support_prompt_shown()
            if path == "/api/v1/report":
                self._require_local(local)
                return api.report_package()
            if path == "/api/v1/report/open":
                self._require_local(local)
                return api.open_last_report()
            if path == "/api/v1/bluetooth/connect":
                from . import bluetooth

                bluetooth.invalidate_cache()
                return bluetooth.connect(str(body.get("id") or ""))
            if path == "/api/v1/bluetooth/disconnect":
                from . import bluetooth

                bluetooth.invalidate_cache()
                ids = body.get("ids")
                targets = [str(x) for x in (ids if isinstance(ids, list) and ids
                                            else [body.get("id")]) if x]
                cfg = node.config
                kept = [x for x in (getattr(cfg, "bt_always", None) or []) if str(x) not in targets]
                if kept != (getattr(cfg, "bt_always", None) or []):
                    old_kept = list(getattr(cfg, "bt_always", None) or [])
                    cfg.bt_always = kept
                    try:
                        cfg.save(strict=True)
                    except OSError as exc:
                        cfg.bt_always = old_kept
                        raise ApiV1Error("保存蓝牙常开名单失败：%s" % exc, 500, "save_failed") from exc
                if isinstance(ids, list) and ids:
                    results = [bluetooth.disconnect(str(x)) for x in ids if x]
                    ok = any(bool(item.get("ok")) for item in results)
                    return {"ok": ok, "note": "；".join(
                        str(item.get("state") or item.get("error") or "") for item in results)}
                return bluetooth.disconnect(str(body.get("id") or ""))
            if path == "/api/v1/bluetooth/always":
                return api.bluetooth_always(body)
            if path == "/api/v1/bluetooth/cleanup":
                from . import bluetooth

                return bluetooth.cleanup_stale_records()
            if path == "/api/v1/skins/active":
                try:
                    return skins.set_active_skin(body.get("active") or body.get("id") or "")
                except skins.SkinError as exc:
                    raise ApiV1Error(str(exc), 400, "invalid_skin") from exc
            if path == "/api/v1/firewall":
                self._require_admin(local)
                from .tray import FirewallError, add_firewall_rules

                try:
                    bat = add_firewall_rules(strict=True)
                except FirewallError as exc:
                    raise ApiV1Error(str(exc), 500, "firewall_failed") from exc
                return {"ok": True, "bat": bat}
            if path == "/api/v1/update/install":
                self._require_admin(local)
                return api.install_update(body)
            if path == "/api/v1/uninstall":
                self._require_admin(local)
                return api.uninstall(body)
            raise ApiV1Error("未知接口：%s %s" % (method, path), 404, "not_found")

        if method == "DELETE":
            if path == "/api/v1/skins/active":
                return skins.set_active_skin("")
            raise ApiV1Error("未知接口：DELETE %s" % path, 404, "not_found")

        raise ApiV1Error("不支持的 HTTP 方法：%s" % method, 405, "method_not_allowed")
