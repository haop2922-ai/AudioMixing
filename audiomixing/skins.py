"""PC 端换肤 / 自定义 UI 资源管理（面向第三方界面设计者）。

设计原则
    - 默认 UI 与现有功能完全不变；没有启用皮肤时，本模块不影响任何页面；
    - 皮肤资源只放用户配置目录（``%APPDATA%\\AudioMixing\\skins\\<id>``），不写进安装目录；
    - 两类皮肤：
        1) 轻量换肤：``skin.json`` 里给 ``tokens``（CSS 变量）和 ``css`` 文件列表，
           自动注入内置页面；
        2) 整页替换：``skin.json`` 里给 ``index``，启用后根路径 ``/`` 加载它，
           它通过稳定的 ``/api/v1`` JSON 接口控制 PC 端。
    - 任何配置/文件错误都只导致该皮肤失效并回退内置 UI，不能阻止服务启动；
    - 兼容性由 ``schema``（清单格式）与 ``api``（所需公开 API 版本）声明，未来版本只做加法。
"""

from __future__ import annotations

import html as _html
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from .config import config_dir

SKIN_SCHEMA = 1
PUBLIC_API_VERSION = 1
_STATE_FILE = "ui_skin.json"
_SKINS_DIRNAME = "skins"
_MAX_MANIFEST = 64 * 1024
_MAX_CSS_FILE = 512 * 1024
_MAX_CSS_TOTAL = 1024 * 1024
_MAX_HTML = 2 * 1024 * 1024
_MAX_ASSET = 8 * 1024 * 1024
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_TOKEN_RE = re.compile(r"^--[A-Za-z0-9_-]{1,64}$")
_TOKEN_VALUE_BAD = re.compile(r"[;{}<>]")
_ASSET_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
}
_LOCK = threading.RLock()


class SkinError(ValueError):
    """皮肤清单/路径/兼容性错误。"""


def skins_root() -> Path:
    return config_dir() / _SKINS_DIRNAME


def _state_path() -> Path:
    return config_dir() / _STATE_FILE


def _env_disabled() -> bool:
    flag = str(os.environ.get("AUDIOMIXING_NO_SKIN") or "").strip().lower()
    return flag not in ("", "0", "false", "off", "no")


def _env_skin() -> str:
    return str(os.environ.get("AUDIOMIXING_SKIN") or "").strip()


def validate_skin_id(skin_id: Any) -> str:
    text = str(skin_id or "").strip()
    if not text or not _ID_RE.match(text) or ".." in text:
        raise SkinError("皮肤 id 非法（只允许字母数字与 _ . -）")
    return text


def _safe_rel(value: Any, *, suffix: str = "") -> str:
    raw = str(value or "").strip().replace("\\", "/")
    if not raw or raw.startswith("/") or ":" in raw:
        raise SkinError("皮肤文件路径必须是皮肤目录内的相对路径")
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        raise SkinError("皮肤文件路径不允许跳出皮肤目录")
    rel = "/".join(parts)
    if suffix and not rel.lower().endswith(suffix):
        raise SkinError("皮肤文件类型不符合要求：%s" % rel)
    return rel


def _inside(root: Path, rel: str) -> Path:
    base = root.resolve()
    target = (base / rel).resolve()
    try:
        target.relative_to(base)
    except ValueError as exc:
        raise SkinError("皮肤文件路径越界") from exc
    return target


def _parse_api(value: Any) -> int:
    if value is None or value == "":
        return 1
    if isinstance(value, bool):
        raise SkinError("api 版本非法")
    if isinstance(value, int):
        num = value
    elif isinstance(value, float) and value.is_integer():
        num = int(value)
    else:
        text = str(value).strip().lstrip("vV")
        head = re.split(r"[.\s<>=~,-]", text, maxsplit=1)[0]
        try:
            num = int(head)
        except (TypeError, ValueError) as exc:
            raise SkinError("api 版本非法：%r" % (value,)) from exc
    if num < 1:
        raise SkinError("api 版本非法")
    return num


def _load_manifest(dir_path: Path) -> dict[str, Any]:
    skin_id = validate_skin_id(dir_path.name)
    manifest_path = dir_path / "skin.json"
    try:
        raw = manifest_path.read_bytes()
    except OSError as exc:
        raise SkinError("缺少 skin.json：%s" % exc) from exc
    if len(raw) > _MAX_MANIFEST:
        raise SkinError("skin.json 过大")
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SkinError("skin.json 不是合法 JSON：%s" % exc) from exc
    if not isinstance(data, dict):
        raise SkinError("skin.json 顶层必须是对象")
    schema = data.get("schema", SKIN_SCHEMA)
    if isinstance(schema, bool) or not isinstance(schema, int) or schema != SKIN_SCHEMA:
        raise SkinError("skin.json schema 不兼容（需要 %d）" % SKIN_SCHEMA)
    api_need = _parse_api(data.get("api", 1))
    if api_need > PUBLIC_API_VERSION:
        raise SkinError("该皮肤需要 API v%d，当前只支持 v%d" % (api_need, PUBLIC_API_VERSION))
    name = str(data.get("name") or skin_id).strip()[:64] or skin_id
    version = str(data.get("version") or "").strip()[:32]
    author = str(data.get("author") or "").strip()[:64]
    description = str(data.get("description") or "").strip()[:240]
    css_raw = data.get("css")
    if css_raw is None:
        css_items: list[Any] = []
    elif isinstance(css_raw, str):
        css_items = [css_raw]
    elif isinstance(css_raw, list):
        css_items = css_raw
    else:
        raise SkinError("css 必须是文件名或文件名列表")
    css: list[str] = []
    for item in css_items:
        rel = _safe_rel(item, suffix=".css")
        path = _inside(dir_path, rel)
        if not path.is_file():
            raise SkinError("CSS 文件不存在：%s" % rel)
        css.append(rel)
    tokens_raw = data.get("tokens") or {}
    if not isinstance(tokens_raw, dict):
        raise SkinError("tokens 必须是对象")
    tokens: dict[str, str] = {}
    for key, value in tokens_raw.items():
        k = str(key or "").strip()
        v = str(value if value is not None else "").strip()
        if not _TOKEN_RE.match(k) or len(v) > 240 or _TOKEN_VALUE_BAD.search(v):
            raise SkinError("tokens 里的变量名或值非法：%s" % k)
        tokens[k] = v
    index_rel = ""
    if data.get("index"):
        index_rel = _safe_rel(data.get("index"), suffix=".html")
        if not _inside(dir_path, index_rel).is_file():
            raise SkinError("index 页面不存在：%s" % index_rel)
    stamp_parts = [str(manifest_path.stat().st_mtime_ns)]
    for rel in css:
        try:
            stamp_parts.append(str(_inside(dir_path, rel).stat().st_mtime_ns))
        except OSError:
            pass
    return {
        "id": skin_id,
        "name": name,
        "version": version,
        "author": author,
        "description": description,
        "schema": schema,
        "api": api_need,
        "css": css,
        "tokens": tokens,
        "index": index_rel,
        "dir": str(dir_path.resolve()),
        "stamp": "-".join(stamp_parts),
    }


def _skin_dir(skin_id: str) -> Path:
    sid = validate_skin_id(skin_id)
    return _inside(skins_root(), sid)


def get_skin(skin_id: str) -> dict[str, Any] | None:
    try:
        dir_path = _skin_dir(skin_id)
        if not dir_path.is_dir():
            return None
        return _load_manifest(dir_path)
    except (SkinError, OSError):
        return None


def _read_state() -> str:
    try:
        data = json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return ""
    if not isinstance(data, dict):
        return ""
    try:
        return validate_skin_id(data.get("active") or "") if data.get("active") else ""
    except SkinError:
        return ""


def active_skin_id() -> str:
    if _env_disabled():
        return ""
    env_value = _env_skin()
    if env_value:
        return env_value if get_skin(env_value) is not None else ""
    value = _read_state()
    return value if value and get_skin(value) is not None else ""


def active_skin() -> dict[str, Any] | None:
    sid = active_skin_id()
    return get_skin(sid) if sid else None


def list_skins() -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    root = skins_root()
    try:
        dirs = sorted([p for p in root.iterdir() if p.is_dir()], key=lambda p: p.name.lower())
    except OSError:
        dirs = []
    for dir_path in dirs:
        try:
            item = _load_manifest(dir_path)
            rows.append({
                "id": item["id"], "name": item["name"], "version": item["version"],
                "author": item["author"], "description": item["description"],
                "api": item["api"], "css": item["css"], "tokens": item["tokens"],
                "has_ui": bool(item["index"]), "compatible": True, "error": "",
            })
        except SkinError as exc:
            rows.append({
                "id": dir_path.name, "name": dir_path.name, "version": "", "author": "",
                "description": "", "api": 0, "css": [], "tokens": {}, "has_ui": False,
                "compatible": False, "error": str(exc),
            })
    active = active_skin_id()
    return {
        "schema": SKIN_SCHEMA,
        "api_version": PUBLIC_API_VERSION,
        "disabled": _env_disabled(),
        "active": active,
        "active_info": next((r for r in rows if r["id"] == active), None) if active else None,
        "skins": rows,
        "skins_dir": str(root),
    }


def set_active_skin(skin_id: Any = "") -> dict[str, Any]:
    text = str(skin_id or "").strip()
    with _LOCK:
        if text:
            sid = validate_skin_id(text)
            if get_skin(sid) is None:
                raise SkinError("皮肤不存在或清单不兼容：%s" % sid)
        else:
            sid = ""
        path = _state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"schema": SKIN_SCHEMA, "active": sid,
                                   "updated": time.time()}, ensure_ascii=False),
                       encoding="utf-8")
        tmp.replace(path)
    return list_skins()


def skin_css() -> tuple[str, dict[str, Any] | None]:
    """当前启用皮肤的 CSS 文本（含 tokens）；无皮肤返回空串。"""
    skin = active_skin()
    if skin is None:
        return "", None
    dir_path = Path(skin["dir"])
    parts: list[str] = []
    tokens = skin.get("tokens") or {}
    if tokens:
        # 内置主题由 kit.js 在运行时写 html:root{...}；皮肤变量用同优先级 + !important 才能覆盖它。
        lines = ["html:root{"]
        for key, value in tokens.items():
            if isinstance(key, str) and isinstance(value, str) and _TOKEN_RE.match(key) \
                    and not _TOKEN_VALUE_BAD.search(value):
                lines.append("%s:%s !important;" % (key, value))
        lines.append("}")
        parts.append("\n".join(lines))
    total = 0
    for rel in skin.get("css") or []:
        try:
            data = _inside(dir_path, rel).read_bytes()
        except (SkinError, OSError):
            continue
        if len(data) > _MAX_CSS_FILE or total + len(data) > _MAX_CSS_TOTAL:
            continue
        total += len(data)
        try:
            parts.append(data.decode("utf-8-sig"))
        except UnicodeDecodeError:
            continue
    if not parts:
        return "", skin
    header = "/* AudioMixing active skin: %s (api v%d) */\n" % (skin["id"], skin["api"])
    return header + "\n".join(parts), skin


def inject_skin_css(html_text: str) -> str:
    """给内置页面注入皮肤 CSS 链接（无皮肤时返回原文）。"""
    if not html_text or active_skin() is None:
        return html_text
    css, skin = skin_css()
    if not css or skin is None:
        return html_text
    link = ('<link rel="stylesheet" id="audiomixing-skin-css" '
            'href="/skin/active.css?v=%s">' % _html.escape(str(skin.get("stamp") or ""), quote=True))
    match = re.search(r"</head\s*>", html_text, flags=re.I)
    if match:
        return html_text[:match.start()] + link + "\n" + html_text[match.start():]
    return link + "\n" + html_text


def full_ui_html() -> tuple[str, dict[str, Any]] | None:
    """启用皮肤带 index 时返回整页替换 HTML（注入 base 使其相对资源落在皮肤目录）。"""
    skin = active_skin()
    if skin is None or not skin.get("index"):
        return None
    dir_path = Path(skin["dir"])
    try:
        rel = _safe_rel(skin["index"], suffix=".html")
        data = _inside(dir_path, rel).read_bytes()
        if len(data) > _MAX_HTML:
            return None
        text = data.decode("utf-8-sig")
    except (SkinError, OSError, UnicodeDecodeError):
        return None
    base_tag = '<base href="/skin/%s/">' % _html.escape(skin["id"], quote=True)
    has_css = bool(skin.get("tokens") or skin.get("css"))
    css_link = ""
    if has_css:
        css_link = '<link rel="stylesheet" id="audiomixing-skin-css" href="/skin/active.css?v=%s">' % _html.escape(
            str(skin.get("stamp") or ""), quote=True)
    additions = base_tag + ("\n" + css_link if css_link else "")
    if re.search(r"<base\b", text, flags=re.I):
        if not css_link:
            return text, skin
        head = re.search(r"<head\b[^>]*>", text, flags=re.I)
        if head:
            return text[:head.end()] + "\n" + css_link + text[head.end():], skin
        return css_link + "\n" + text, skin
    head = re.search(r"<head\b[^>]*>", text, flags=re.I)
    if head:
        return text[:head.end()] + "\n" + additions + text[head.end():], skin
    return additions + "\n" + text, skin


def serve_asset(skin_id: Any, rel_path: Any) -> tuple[bytes, str] | None:
    """安全读取皮肤目录内的文件（只允许常见静态资源，禁止越界）。"""
    try:
        sid = validate_skin_id(skin_id)
        if get_skin(sid) is None:
            return None
        root = _skin_dir(sid)
        rel = _safe_rel(rel_path)
        if any(part.startswith(".") for part in rel.split("/")):
            return None
        suffix = Path(rel).suffix.lower()
        ctype = _ASSET_TYPES.get(suffix)
        if not ctype:
            return None
        path = _inside(root, rel)
        if not path.is_file():
            return None
        size = path.stat().st_size
        if size > _MAX_ASSET:
            return None
        return path.read_bytes(), ctype
    except (SkinError, OSError):
        return None
