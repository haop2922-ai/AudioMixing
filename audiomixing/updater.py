"""局域网自动更新（★ 2026-12-19 用户方案）：

高版本电脑把自己的安装包通过局域网提供给低版本电脑；低版本电脑检测到在线设备里
有更高版本的 Windows 电脑后，自动把安装包拉下来并校验 SHA256。**不自动安装**：
下载完成后在「版本号」区域给出提示，由用户手动点「确认安装并重启」，再交给一个
独立 PowerShell 更新助手等待本进程退出 → 备份旧包 → 替换 exe → 重新拉起。

为什么是「低版本主动拉」而不是「高版本推送」：
  · 高版本的 17800 HTTP 本来就在给手机/浏览器提供页面，低版本主动 GET 不依赖
    对端有没有开写入令牌 / 防火墙是否放行入站；
  · 高版本只需要提供两个只读接口：/api/update/manifest 和 /api/update/package。

安全边界：
  · 只接受同一平台（Windows）且语义版本号严格更高的对端；
  · 只从局域网地址拉取，下载到 .part 临时文件；大小 + SHA256 都吻合才落盘；
  · 安装前再校验一次；安装必须由本机页面用户点击确认（路由层还限制本机客户端）；
  · 安装前把旧 exe 备份到 updates/previous.exe，替换失败则重启旧版本。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from . import __version__, __phone_version__
from .config import config_path

UPDATE_STATE_IDLE = "idle"
UPDATE_STATE_CHECKING = "checking"
UPDATE_STATE_DOWNLOADING = "downloading"
UPDATE_STATE_READY = "ready"
UPDATE_STATE_INSTALLING = "installing"
UPDATE_STATE_ERROR = "error"

CHECK_INTERVAL_S = 20.0
FIRST_CHECK_DELAY_S = 2.5
MANIFEST_TIMEOUT_S = 4.0
DOWNLOAD_TIMEOUT_S = 30.0
MIN_PACKAGE_BYTES = 1024
_CHUNK = 64 * 1024
_SHA_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def parse_version(text: Any) -> tuple[int, ...]:
    """'v2.52.29' / '乐桥 v2.52.29.exe' → (2, 52, 29)；解析不出返回空元组。"""
    found = re.search(r"(\d+(?:\.\d+)*)", str(text or ""))
    if not found:
        return ()
    try:
        return tuple(int(x) for x in found.group(1).split("."))
    except ValueError:
        return ()


def _version_key(text: Any) -> tuple[int, ...]:
    v = parse_version(text)
    while len(v) > 1 and v[-1] == 0:
        v = v[:-1]
    return v


def is_newer(remote: Any, local: Any) -> bool:
    """remote 的版本号是否严格高于 local（尾部 0 视为相同：2.52 == 2.52.0）。"""
    a = _version_key(remote)
    b = _version_key(local)
    if not a:
        return False
    if not b:
        return True
    return a > b


def is_windows_platform(platform_text: Any) -> bool:
    text = str(platform_text or "").strip().lower()
    return text.startswith("windows") or "windows" in text


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            data = fh.read(chunk)
            if not data:
                break
            h.update(data)
    return h.hexdigest()


def package_filename(version: str) -> str:
    ver = str(version or "").strip() or "unknown"
    return "AudioMixing-v%s.exe" % ver


def apk_filename(version: str) -> str:
    """手机端安装包的规范文件名（交付链一直用带版本号的名字）。"""
    ver = str(version or "").strip() or "unknown"
    return "AudioMixing-手机版-v%s.apk" % ver


def is_android_platform(platform_text: Any) -> bool:
    text = str(platform_text or "").strip().lower()
    return text.startswith("android") or "android" in text


def updates_dir() -> Path:
    """更新包缓存目录：跟配置目录走（沙箱 AUDIOMIXING_HOME 也能隔离）。"""
    try:
        base = config_path().parent
    except Exception:
        base = Path(os.environ.get("APPDATA") or os.path.expanduser("~")) / "AudioMixing"
    return Path(base) / "updates"


def _url_host(host: str) -> str:
    h = str(host or "").strip()
    if ":" in h and not h.startswith("["):
        return "[%s]" % h
    return h


def _is_lan_host(host: str) -> bool:
    try:
        from .net.discovery import is_lan_address

        return bool(is_lan_address(host))
    except Exception:
        # 拿不到判定时退回私网/回环的保守判断
        h = str(host or "").strip()
        return h.startswith(("127.", "10.", "192.168.", "172.", "169.254."))


def _psq(value: Any) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def build_install_script(new_path: Path, target_path: Path, backup_path: Path,
                         pid: int, relaunch_args: list[str] | None = None,
                         cwd: str = "", dest_path: Path | None = None) -> str:
    """生成独立 PowerShell 更新脚本：等旧进程退出 → 备份 → 替换 → 拉起新版本。

    为什么用独立进程：Windows 不能覆盖正在运行的 exe，本进程必须退出让文件锁释放。
    复制失败（权限不足 / 杀软拦截）时会把旧版本重新拉起来，绝不让用户无程序可用。

    ★ 2.54.31：目标文件名改为新版本的规范名（dest_path，如 AudioMixing-v2.54.31.exe），
      成功后自动删除旧安装包（target_path，如残留的 AudioMixing-v2.53.0.exe），并把开机
      自启动的注册表 Run / 启动文件夹快捷方式改指向新文件。旧逻辑把新内容覆盖进旧文件名，
      导致更新后留下旧版本名字的“新程序”，旧安装包也不会消失。
    """
    args = [str(x) for x in (relaunch_args or [])]
    dest = Path(dest_path) if dest_path else Path(target_path)
    workdir = cwd or str(dest.parent)
    start_cmd = "Start-Process -FilePath %s -WorkingDirectory %s" % (
        _psq(dest), _psq(workdir))
    if args:
        start_cmd += " -ArgumentList @(%s)" % ",".join(_psq(x) for x in args)
    old_cmd = "Start-Process -FilePath %s -WorkingDirectory %s" % (
        _psq(target_path), _psq(cwd or str(Path(target_path).parent)))
    if args:
        old_cmd += " -ArgumentList @(%s)" % ",".join(_psq(x) for x in args)
    return (
        "$ErrorActionPreference = 'Continue'; "
        "$new = %s; $target = %s; $dest = %s; $backup = %s; $targetPid = %d; "
        "try { Copy-Item -LiteralPath $target -Destination $backup -Force -ErrorAction Stop } catch {}; "
        "while (Get-Process -Id $targetPid -ErrorAction SilentlyContinue) "
        "{ Start-Sleep -Milliseconds 250 }; "
        "Start-Sleep -Milliseconds 800; "
        "$ok = $false; "
        "for ($i = 0; $i -lt 48; $i++) { "
        "  try { Copy-Item -LiteralPath $new -Destination $dest -Force -ErrorAction Stop; $ok = $true; break } "
        "  catch { Start-Sleep -Milliseconds 250 } "
        "}; "
        "$same = ($dest -ieq $target); "
        "if ($ok) { "
        "  if (-not $same) { "
        "    for ($j = 0; $j -lt 24; $j++) { "
        "      try { Remove-Item -LiteralPath $target -Force -ErrorAction Stop; break } "
        "      catch { Start-Sleep -Milliseconds 250 } "
        "    }; "
        "    try { "
        "      $oldEsc = [regex]::Escape($target); $rep = $dest.Replace('$', '$$'); "
        "      $runKey = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run'; "
        "      if (Test-Path -LiteralPath $runKey) { "
        "        $item = Get-ItemProperty -LiteralPath $runKey -ErrorAction SilentlyContinue; "
        "        if ($item) { "
        "          $props = $item.PSObject.Properties | Where-Object { "
        "            $_.Name -notlike 'PS*' -and ([string]$_.Value) -match $oldEsc }; "
        "          foreach ($p in $props) { "
        "            $nv = [regex]::Replace([string]$p.Value, $oldEsc, $rep, "
        "              [System.Text.RegularExpressions.RegexOptions]::IgnoreCase); "
        "            Set-ItemProperty -LiteralPath $runKey -Name $p.Name -Value $nv -ErrorAction SilentlyContinue "
        "          } "
        "        } "
        "      }; "
        "      $startup = [Environment]::GetFolderPath('Startup'); "
        "      if ($startup -and (Test-Path -LiteralPath $startup)) { "
        "        $wsh = New-Object -ComObject WScript.Shell; "
        "        Get-ChildItem -LiteralPath $startup -Filter '*.lnk' -ErrorAction SilentlyContinue | "
        "          ForEach-Object { try { "
        "            $sc = $wsh.CreateShortcut($_.FullName); "
        "            if ($sc.TargetPath -and ($sc.TargetPath -ieq $target)) { "
        "              $sc.TargetPath = $dest; "
        "              $sc.WorkingDirectory = (Split-Path -Parent $dest); "
        "              $sc.Save() "
        "            } "
        "          } catch {} } "
        "      } "
        "    } catch {}; "
        "  }; "
        "  %s; Remove-Item -LiteralPath $new -Force -ErrorAction SilentlyContinue "
        "} else { "
        "  if (-not $same) { Remove-Item -LiteralPath $dest -Force -ErrorAction SilentlyContinue }; "
        "  %s "
        "}; "
    ) % (_psq(new_path), _psq(target_path), _psq(dest), _psq(backup_path),
         int(pid), start_cmd, old_cmd)


def spawn_helper(script: str) -> None:
    """启动隐藏窗口的 PowerShell 更新助手。单独成函数，单测可 mock。"""
    flags = 0x00000200   # CREATE_NEW_PROCESS_GROUP（与 _schedule_restart 同款，勿加 DETACHED_PROCESS）
    subprocess.Popen(
        ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script],
        creationflags=flags, close_fds=True,
    )


class UpdateManager:
    """一台电脑的「更新提供 + 自动拉取 + 等确认安装」状态机。

    · 高版本侧：``serving_package_path()`` / ``manifest()`` 供别的电脑拉包；
    · 低版本侧：``check_once()`` 后台轮询发现更高版本 Windows 对端并下载校验；
    · 安装：``install_pending()`` 只在用户确认后调用。
    """

    def __init__(self, node: Any, *, local_version: str | None = None,
                 local_phone_version: str | None = None,
                 updates_root: Path | None = None,
                 package_provider: Callable[[], Any] | None = None,
                 phone_apk_provider: Callable[[], Any] | None = None,
                 check_interval_s: float = CHECK_INTERVAL_S) -> None:
        self.node = node
        self.local_version = str(local_version or __version__)
        self.local_phone_version = str(local_phone_version or __phone_version__)
        self.dir = Path(updates_root) if updates_root is not None else updates_dir()
        self._package_provider = package_provider
        self._package_override: Path | None = None
        self._phone_apk_provider = phone_apk_provider
        self._phone_apk_override: Path | None = None
        self._phone_cached: dict[str, Any] | None = None
        self._phone_active_version = ""
        self._interval_s = max(2.0, float(check_interval_s))
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._hash_cache: dict[tuple[str, int, int], str] = {}
        self._pending: dict[str, Any] | None = None
        self._state = UPDATE_STATE_IDLE
        self._progress = 0
        self._error = ""
        self._source_name = ""
        self._source_host = ""
        self._source_version = ""
        self._active_version = ""
        self._last_check_at = 0.0
        self._load_pending()
        self._load_phone_cache()

    # ---------------------------------------------------------------- 对外配置/状态
    def set_package_path(self, path: Path | str | None) -> None:
        """指定「我这台电脑提供给别人的安装包」（测试 / 环境变量调试用）。"""
        self._package_override = Path(path) if path else None

    def serving_package_path(self) -> Path | None:
        if self._package_override is not None:
            try:
                if self._package_override.is_file():
                    return self._package_override
            except OSError:
                pass
        env = os.environ.get("AUDIOMIXING_UPDATE_PACKAGE")
        if env:
            try:
                p = Path(env)
                if p.is_file():
                    return p
            except (OSError, ValueError):
                pass
        if self._package_provider is not None:
            try:
                p = self._package_provider()
                if p is not None and Path(p).is_file():
                    return Path(p)
            except Exception:
                pass
        return None

    def _serve_hash(self, path: Path) -> str:
        try:
            st = path.stat()
            key = (str(path), int(st.st_size), int(st.st_mtime_ns))
        except OSError:
            return ""
        cached = self._hash_cache.get(key)
        if cached:
            return cached
        try:
            digest = sha256_file(path)
        except OSError:
            return ""
        if len(self._hash_cache) > 8:
            self._hash_cache.clear()
        self._hash_cache[key] = digest
        return digest

    def manifest(self) -> dict[str, Any]:
        """给低版本电脑读取的清单（只读；不含本机路径）。"""
        path = self.serving_package_path()
        base = {"platform": "windows", "version": self.local_version,
                "source_name": str(getattr(self.node, "name", "") or ""),
                "source_node_id": str(getattr(self.node, "node_id", "") or "")}
        if path is None:
            base.update({"ok": False, "package_ready": False,
                         "error": "当前不是打包后的 exe（或没有可提供的安装包），无法提供更新"})
            # 即使这台电脑暂时不能给电脑提供 exe，它对手机仍可能能提供内嵌/缓存的 APK。
            base["phone"] = self.phone_apk_info()
            return base
        try:
            size = path.stat().st_size
        except OSError as exc:
            base.update({"ok": False, "package_ready": False, "error": "读取安装包失败：%s" % exc})
            base["phone"] = self.phone_apk_info()
            return base
        digest = self._serve_hash(path)
        if not digest:
            base.update({"ok": False, "package_ready": False, "error": "安装包校验值计算失败"})
            base["phone"] = self.phone_apk_info()
            return base
        base.update({
            "ok": True, "package_ready": True,
            "filename": package_filename(self.local_version),
            "size": int(size), "sha256": digest,
            "build_time": self._build_time(),
        })
        # ★ 2026-12-19：同一份清单也附带「这台电脑能提供的手机 APK」。
        #   低版本手机读到 phone.version 比自己新，就去 /api/update/apk 自动拉包。
        base["phone"] = self.phone_apk_info()
        return base

    # ---------------------------------------------------------------- 手机 APK（PC ↔ 手机 / 手机 ↔ 手机）
    def set_phone_apk_path(self, path: Path | str | None) -> None:
        """指定这台电脑内嵌/提供的手机安装包（测试 / 环境调试用）。"""
        self._phone_apk_override = Path(path) if path else None

    def _embedded_apk_path(self) -> Path | None:
        if self._phone_apk_override is not None:
            try:
                if self._phone_apk_override.is_file():
                    return self._phone_apk_override
            except OSError:
                pass
        env = os.environ.get("AUDIOMIXING_UPDATE_APK")
        if env:
            try:
                p = Path(env)
                if p.is_file():
                    return p
            except (OSError, ValueError):
                pass
        if self._phone_apk_provider is not None:
            try:
                p = self._phone_apk_provider()
                if p is not None and Path(p).is_file():
                    return Path(p)
            except Exception:
                pass
        return None

    def _phone_cache_file(self) -> Path:
        return self.dir / "android.json"

    def _phone_cache_dir(self) -> Path:
        return self.dir / "android"

    def _drop_phone_cache_file(self) -> None:
        try:
            self._phone_cache_file().unlink()
        except OSError:
            pass

    def _load_phone_cache(self) -> None:
        try:
            raw = json.loads(self._phone_cache_file().read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(raw, dict):
            return
        version = str(raw.get("version") or "").strip()
        filename = str(raw.get("filename") or "").strip()
        try:
            size = int(raw.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        digest = str(raw.get("sha256") or "").strip().lower()
        if not version or not filename or "/" in filename or "\\" in filename or ".." in filename:
            self._drop_phone_cache_file()
            return
        path = self._phone_cache_dir() / filename
        if not is_newer(version, self.local_phone_version):
            self._drop_phone_cache_file()
            try:
                if path.is_file():
                    path.unlink()
            except OSError:
                pass
            return
        try:
            if not path.is_file() or path.stat().st_size != size or not _SHA_RE.match(digest):
                self._drop_phone_cache_file()
                return
            if sha256_file(path) != digest:
                self._drop_phone_cache_file()
                return
        except OSError:
            self._drop_phone_cache_file()
            return
        with self._lock:
            self._phone_cached = {
                "version": version, "filename": filename, "size": size, "sha256": digest,
                "source_name": str(raw.get("source_name") or ""),
                "source_version": str(raw.get("source_version") or ""),
                "source_host": str(raw.get("source_host") or ""),
                "received_at": float(raw.get("received_at") or 0.0),
            }

    def _save_phone_cache(self, meta: dict[str, Any]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self._phone_cache_file().with_suffix(".json.tmp")
        tmp.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._phone_cache_file())

    def _apk_info_from_path(self, path: Path, version: str, source_name: str,
                            source_version: str = "", cached: bool = False) -> dict[str, Any]:
        try:
            size = int(path.stat().st_size)
        except OSError as exc:
            return {"ok": False, "package_ready": False, "platform": "android",
                    "error": "读取手机安装包失败：%s" % exc}
        digest = self._serve_hash(path)
        if not digest:
            return {"ok": False, "package_ready": False, "platform": "android",
                    "error": "手机安装包校验值计算失败"}
        return {
            "ok": True, "package_ready": True, "platform": "android",
            "version": str(version or ""), "filename": apk_filename(version),
            "size": size, "sha256": digest,
            "source_name": str(source_name or ""),
            "source_version": str(source_version or ""),
            "url": "/api/update/apk", "cached": bool(cached),
        }

    def phone_apk_info(self) -> dict[str, Any]:
        """当前这台电脑能提供给手机的 APK：优先缓存的新版，否则内嵌版。"""
        with self._lock:
            cached = dict(self._phone_cached) if self._phone_cached else None
        if cached and is_newer(cached.get("version"), self.local_phone_version):
            path = self._phone_cache_dir() / str(cached.get("filename") or "")
            if path.is_file():
                info = self._apk_info_from_path(
                    path, str(cached.get("version") or ""),
                    str(cached.get("source_name") or ""),
                    str(cached.get("source_version") or ""), cached=True)
                if info.get("ok"):
                    return info
        path = self._embedded_apk_path()
        if path is None:
            return {"ok": False, "package_ready": False, "platform": "android",
                    "version": self.local_phone_version,
                    "error": "这台电脑没有可提供的手机安装包"}
        return self._apk_info_from_path(
            path, self.local_phone_version, str(getattr(self.node, "name", "") or ""),
            source_version=self.local_phone_version)

    def serving_apk_path(self) -> Path | None:
        with self._lock:
            cached = dict(self._phone_cached) if self._phone_cached else None
        if cached and is_newer(cached.get("version"), self.local_phone_version):
            path = self._phone_cache_dir() / str(cached.get("filename") or "")
            if path.is_file():
                return path
        return self._embedded_apk_path()

    def _phone_best_version(self) -> str:
        with self._lock:
            cached = self._phone_cached
            if cached and is_newer(cached.get("version"), self.local_phone_version):
                return str(cached.get("version") or self.local_phone_version)
        return self.local_phone_version

    @staticmethod
    def _build_time() -> str:
        try:
            from . import __build_time__

            return str(__build_time__ or "")
        except Exception:
            return ""

    def pending(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._pending) if self._pending else None

    def status(self) -> dict[str, Any]:
        with self._lock:
            pending = dict(self._pending) if self._pending else None
            state = self._state
            if pending and state in (UPDATE_STATE_IDLE, UPDATE_STATE_ERROR,
                                     UPDATE_STATE_CHECKING, UPDATE_STATE_DOWNLOADING):
                state = UPDATE_STATE_READY
            return {
                "state": state,
                "available": bool(pending) and state != UPDATE_STATE_INSTALLING,
                "local_version": self.local_version,
                "version": (pending or {}).get("version", "") or self._active_version,
                "filename": (pending or {}).get("filename", ""),
                "size": int((pending or {}).get("size", 0) or 0),
                "sha256": (pending or {}).get("sha256", ""),
                "source_name": ((pending or {}).get("source_name", "") or self._source_name),
                "source_version": ((pending or {}).get("source_version", "") or self._source_version),
                "source_host": ((pending or {}).get("source_host", "") or self._source_host),
                "received_at": (pending or {}).get("received_at", 0.0),
                "progress": int(self._progress),
                "error": self._error,
                "last_check_at": self._last_check_at,
                "phone": self.phone_apk_info(),
                "phone_version": self._phone_best_version(),
            }

    # ---------------------------------------------------------------- 持久化 pending
    def _pending_file(self) -> Path:
        return self.dir / "pending.json"

    def _load_pending(self) -> None:
        try:
            raw = json.loads(self._pending_file().read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(raw, dict):
            return
        version = str(raw.get("version") or "").strip()
        filename = str(raw.get("filename") or "").strip()
        try:
            size = int(raw.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        digest = str(raw.get("sha256") or "").strip().lower()
        if not version or not filename or "/" in filename or "\\" in filename or ".." in filename:
            self._drop_pending_file()
            return
        path = self.dir / filename
        # 已经升到同版本或更高版本：旧的待安装包作废
        if not is_newer(version, self.local_version):
            self._drop_pending_file()
            try:
                if path.is_file():
                    path.unlink()
            except OSError:
                pass
            return
        try:
            if not path.is_file() or path.stat().st_size != size or not _SHA_RE.match(digest):
                self._drop_pending_file()
                return
            if sha256_file(path) != digest:
                self._drop_pending_file()
                return
        except OSError:
            self._drop_pending_file()
            return
        with self._lock:
            self._pending = {
                "version": version, "filename": filename, "size": size, "sha256": digest,
                "source_name": str(raw.get("source_name") or ""),
                "source_version": str(raw.get("source_version") or ""),
                "source_host": str(raw.get("source_host") or ""),
                "received_at": float(raw.get("received_at") or 0.0),
            }
            self._state = UPDATE_STATE_READY
            self._error = ""

    def _drop_pending_file(self) -> None:
        try:
            self._pending_file().unlink()
        except OSError:
            pass

    def _save_pending(self, meta: dict[str, Any]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self._pending_file().with_suffix(".json.tmp")
        tmp.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._pending_file())

    # ---------------------------------------------------------------- 后台轮询
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="audiomixing-update-check", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=1.5)
        self._thread = None

    def _loop(self) -> None:
        if self._stop.wait(FIRST_CHECK_DELAY_S):
            return
        while not self._stop.is_set():
            try:
                self.check_once()
            except Exception as exc:
                with self._lock:
                    self._error = "检查更新失败：%s" % exc
                    if self._pending is None:
                        self._state = UPDATE_STATE_ERROR
            if self._stop.wait(self._interval_s):
                break

    def _candidates(self) -> list[dict[str, Any]]:
        """扫描发现表：只挑 Windows 平台、在线、web_port 有效、版本号更高的对端。"""
        out: list[dict[str, Any]] = []
        try:
            peers = list(self.node.registry.online(include_local=False))
        except Exception:
            peers = []
        for peer in peers:
            host = str(getattr(peer, "host", "") or "").strip()
            try:
                port = int(getattr(peer, "web_port", 0) or 0)
            except (TypeError, ValueError):
                port = 0
            version = str(getattr(peer, "version", "") or "").strip()
            platform = str(getattr(peer, "platform", "") or "")
            if not host or not port or not is_windows_platform(platform):
                continue
            if not _is_lan_host(host):
                continue
            if not is_newer(version, self.local_version):
                continue
            out.append({
                "host": host, "web_port": port, "version": version,
                "name": str(getattr(peer, "name", "") or host),
                "node_id": str(getattr(peer, "node_id", "") or ""),
            })
        out.sort(key=lambda x: _version_key(x["version"]), reverse=True)
        return out

    def _sync_beacon_phone_version(self, version: str) -> None:
        """把最新的手机 APK 版本同步进信标，低版本手机 2 秒内就能发现。"""
        try:
            beacon = getattr(self.node, "beacon", None)
            if beacon is not None:
                beacon.phone_version = str(version or self.local_phone_version)
        except Exception:
            pass

    def _phone_sources(self) -> list[dict[str, Any]]:
        """扫描可以「提供手机 APK」的局域网对端（高版本手机 / 内嵌或缓存了新版 APK 的电脑）。"""
        best = self._phone_best_version()
        out: list[dict[str, Any]] = []
        try:
            peers = list(self.node.registry.online(include_local=False))
        except Exception:
            peers = []
        for peer in peers:
            host = str(getattr(peer, "host", "") or "").strip()
            if not host or not _is_lan_host(host):
                continue
            platform = str(getattr(peer, "platform", "") or "")
            name = str(getattr(peer, "name", "") or host)
            if is_windows_platform(platform):
                try:
                    port = int(getattr(peer, "web_port", 0) or 0)
                except (TypeError, ValueError):
                    port = 0
                ver = str(getattr(peer, "phone_version", "") or "").strip()
                if not port or not is_newer(ver, best):
                    continue
                out.append({"host": host, "port": port, "name": name,
                            "source_version": ver, "kind": "pc"})
            elif is_android_platform(platform):
                try:
                    port = int(getattr(peer, "update_port", 0) or 0)
                except (TypeError, ValueError):
                    port = 0
                ver = str(getattr(peer, "version", "") or "").strip()
                if not port or not is_newer(ver, best):
                    continue
                out.append({"host": host, "port": port, "name": name,
                            "source_version": ver, "kind": "android"})
        out.sort(key=lambda x: _version_key(x["source_version"]), reverse=True)
        return out

    def _check_phone_apk_sources(self) -> None:
        """从高版本手机 / 高版本电脑自动拉取手机 APK，校验后缓存起来提供给其它手机。"""
        self._sync_beacon_phone_version(self._phone_best_version())
        for cand in self._phone_sources():
            base = "http://%s:%d" % (_url_host(cand["host"]), cand["port"])
            try:
                with urllib.request.urlopen(base + "/api/update/manifest", timeout=MANIFEST_TIMEOUT_S) as resp:
                    raw = resp.read(65536)
                data = json.loads(raw.decode("utf-8", errors="replace"))
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            if cand["kind"] == "pc":
                info = data.get("phone") if isinstance(data.get("phone"), dict) else None
                if not isinstance(info, dict):
                    continue
            else:
                info = data
                if str(info.get("platform") or "android").lower() not in ("android", ""):
                    continue
            if not info.get("ok", info.get("package_ready")):
                continue
            version = str(info.get("version") or cand["source_version"] or "").strip()
            if not is_newer(version, self._phone_best_version()):
                continue
            digest = str(info.get("sha256") or "").strip().lower()
            try:
                size = int(info.get("size") or 0)
            except (TypeError, ValueError):
                size = 0
            if not _SHA_RE.match(digest) or size < MIN_PACKAGE_BYTES:
                continue
            source_name = str(info.get("source_name") or cand["name"] or cand["host"])
            filename = apk_filename(version)
            adir = self._phone_cache_dir()
            target = adir / filename
            try:
                adir.mkdir(parents=True, exist_ok=True)
                part = target.with_suffix(target.suffix + ".part")
                try:
                    part.unlink()
                except OSError:
                    pass
                req = urllib.request.Request(base + "/api/update/apk", method="GET")
                h = hashlib.sha256()
                written = 0
                with urllib.request.urlopen(req, timeout=DOWNLOAD_TIMEOUT_S) as resp, open(part, "wb") as fh:
                    while True:
                        chunk = resp.read(_CHUNK)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > size:
                            raise ValueError("手机安装包比清单声明的大")
                        fh.write(chunk)
                        h.update(chunk)
                        if self._stop.is_set():
                            raise InterruptedError("已取消")
                if written != size:
                    raise ValueError("手机安装包大小不一致（收到 %d，应为 %d）" % (written, size))
                got = h.hexdigest()
                if got.lower() != digest:
                    raise ValueError("手机安装包 SHA256 校验失败（%s… / %s…）" % (got[:12], digest[:12]))
                old = self._phone_cached
                os.replace(part, target)
                if old and old.get("filename") and old.get("filename") != filename:
                    try:
                        (adir / str(old["filename"])).unlink()
                    except OSError:
                        pass
                meta = {
                    "version": version, "filename": filename, "size": size, "sha256": digest,
                    "source_name": source_name, "source_version": str(cand["source_version"]),
                    "source_host": cand["host"], "received_at": time.time(),
                }
                self._save_phone_cache(meta)
                with self._lock:
                    self._phone_cached = dict(meta)
                self._sync_beacon_phone_version(version)
                try:
                    self.node.note("已从「%s」收到新版手机安装包 v%s（自动提供给其它手机更新）"
                                   % (source_name, version))
                except Exception:
                    pass
                return
            except Exception:
                try:
                    if 'part' in locals():
                        part.unlink()
                except OSError:
                    pass
                continue

    def check_once(self) -> dict[str, Any]:
        """执行一轮检查：发现更高版本对端 → 拉清单 → 下载到临时文件 → 校验 → 待安装。"""
        with self._lock:
            if self._state in (UPDATE_STATE_DOWNLOADING, UPDATE_STATE_INSTALLING):
                return self.status()
            self._last_check_at = time.time()
            if self._pending is None:
                self._state = UPDATE_STATE_CHECKING
                self._error = ""
        # ★ 2026-12-19：手机安装包单独走一条（高版本手机 / 高版本电脑都可提供）。
        try:
            self._check_phone_apk_sources()
        except Exception:
            pass
        candidates = self._candidates()
        if not candidates:
            with self._lock:
                if self._pending is None:
                    self._state = UPDATE_STATE_IDLE
                else:
                    self._state = UPDATE_STATE_READY
                self._source_name = self._source_host = self._source_version = ""
            return self.status()

        for cand in candidates:
            base = "http://%s:%d" % (_url_host(cand["host"]), cand["web_port"])
            try:
                with urllib.request.urlopen(base + "/api/update/manifest", timeout=MANIFEST_TIMEOUT_S) as resp:
                    raw = resp.read(65536)
                info = json.loads(raw.decode("utf-8", errors="replace"))
            except Exception:
                continue
            if not isinstance(info, dict) or not info.get("package_ready"):
                continue
            version = str(info.get("version") or "").strip()
            if not is_newer(version, self.local_version):
                continue
            if str(info.get("platform") or "windows").lower() not in ("windows", "win32", ""):
                continue
            digest = str(info.get("sha256") or "").strip().lower()
            try:
                size = int(info.get("size") or 0)
            except (TypeError, ValueError):
                size = 0
            if not _SHA_RE.match(digest) or size < MIN_PACKAGE_BYTES:
                continue
            filename = package_filename(version)
            target = self.dir / filename
            source_name = str(info.get("source_name") or cand.get("name") or cand["host"])
            source_host = cand["host"]

            # 已经下载好的同一版本：不重复下载，只刷新来源信息
            with self._lock:
                cur = self._pending
                if (cur and str(cur.get("version")) == version
                        and str(cur.get("sha256")) == digest and target.is_file()
                        and target.stat().st_size == size):
                    self._state = UPDATE_STATE_READY
                    self._error = ""
                    self._source_name = source_name
                    self._source_host = source_host
                    self._source_version = str(cand["version"])
                    return self.status()

            try:
                self.dir.mkdir(parents=True, exist_ok=True)
                part = target.with_suffix(target.suffix + ".part")
                try:
                    part.unlink()
                except OSError:
                    pass
                with self._lock:
                    self._state = UPDATE_STATE_DOWNLOADING
                    self._progress = 0
                    self._error = ""
                    self._source_name = source_name
                    self._source_host = source_host
                    self._source_version = str(cand["version"])
                    self._active_version = version
                req = urllib.request.Request(base + "/api/update/package", method="GET")
                h = hashlib.sha256()
                written = 0
                with urllib.request.urlopen(req, timeout=DOWNLOAD_TIMEOUT_S) as resp, open(part, "wb") as fh:
                    while True:
                        chunk = resp.read(_CHUNK)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > size:
                            raise ValueError("安装包比清单声明的大")
                        fh.write(chunk)
                        h.update(chunk)
                        with self._lock:
                            self._progress = min(99, int(written * 100 / max(1, size)))
                        if self._stop.is_set():
                            raise InterruptedError("已取消")
                if written != size:
                    raise ValueError("安装包大小不一致（收到 %d，应为 %d）" % (written, size))
                got = h.hexdigest()
                if got.lower() != digest:
                    raise ValueError("SHA256 校验失败（收到 %s…，应为 %s…）" % (got[:12], digest[:12]))
                # 清理旧版本的待安装文件，再原子换名
                old = self._pending
                os.replace(part, target)
                if old and old.get("filename") and old.get("filename") != filename:
                    try:
                        (self.dir / str(old["filename"])).unlink()
                    except OSError:
                        pass
                meta = {
                    "version": version, "filename": filename, "size": size, "sha256": digest,
                    "source_name": source_name, "source_version": str(cand["version"]),
                    "source_host": source_host, "received_at": time.time(),
                }
                self._save_pending(meta)
                with self._lock:
                    self._pending = dict(meta)
                    self._state = UPDATE_STATE_READY
                    self._progress = 100
                    self._error = ""
                    self._active_version = version
                try:
                    self.node.note("已收到来自「%s」的更新包 v%s（等待用户在版本号处确认安装）"
                                   % (source_name, version))
                except Exception:
                    pass
                return self.status()
            except Exception as exc:
                try:
                    if 'part' in locals():
                        part.unlink()
                except OSError:
                    pass
                with self._lock:
                    self._error = "接收更新包失败：%s" % exc
                    if self._pending is None:
                        self._state = UPDATE_STATE_ERROR
                    else:
                        self._state = UPDATE_STATE_READY
                continue
        with self._lock:
            if self._pending is not None:
                self._state = UPDATE_STATE_READY
                self._error = ""
            elif self._state not in (UPDATE_STATE_READY, UPDATE_STATE_ERROR):
                self._state = UPDATE_STATE_IDLE
        return self.status()

    # ---------------------------------------------------------------- 安装（用户确认后）
    def install_pending(self, *, target_exe: Path | str, pid: int | None = None,
                        relaunch_args: list[str] | None = None,
                        cwd: str = "") -> dict[str, Any]:
        """校验下载包 → 启动独立更新助手。只负责启动助手，不退出本进程。"""
        with self._lock:
            pending = dict(self._pending) if self._pending else None
        if not pending:
            return {"ok": False, "error": "还没有收到更新包，请稍候或重新检测"}
        if not is_newer(pending.get("version"), self.local_version):
            return {"ok": False, "error": "更新包版本不高于当前版本"}
        target = Path(target_exe)
        new_path = self.dir / str(pending.get("filename") or "")
        try:
            if not new_path.is_file() or not target.is_file():
                raise FileNotFoundError("安装包或当前程序文件不存在")
            if new_path.resolve() == target.resolve():
                raise ValueError("安装包路径与当前程序相同")
            if new_path.stat().st_size != int(pending.get("size") or 0):
                raise ValueError("安装包大小与记录不一致")
            digest = sha256_file(new_path)
            if digest.lower() != str(pending.get("sha256") or "").lower():
                raise ValueError("安装包 SHA256 校验失败")
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        backup = self.dir / "previous.exe"
        # ★ 2.54.31：更新后程序用新版本规范文件名（AudioMixing-v<新版本>.exe），旧安装包删除；
        #   旧逻辑把新内容覆盖进旧文件名（旧版名字里还是新版本），用户看到旧安装包没被替代。
        version_text = str(pending.get("version") or "").strip()
        dest = target.parent / package_filename(version_text)
        script = build_install_script(new_path, target, backup, int(pid or os.getpid()),
                                      relaunch_args=relaunch_args,
                                      cwd=cwd or str(target.parent),
                                      dest_path=dest)
        try:
            spawn_helper(script)
        except Exception as exc:
            return {"ok": False, "error": "更新助手没有启动：%s" % exc}
        # 助手已接管：清掉 pending 记录，避免新版本启动后又提示一次
        self._drop_pending_file()
        with self._lock:
            self._pending = None
            self._state = UPDATE_STATE_INSTALLING
            self._progress = 100
            self._error = ""
        try:
            self.node.note("用户已确认安装 v%s：等待本进程退出后替换为 %s 并重启"
                           % (version_text, dest.name))
        except Exception:
            pass
        return {
            "ok": True, "installing": True,
            "version": version_text,
            "target": str(dest),
            "old_target": str(target),
            "message": ("更新助手已启动：本程序将退出，旧安装包会被删除并重启为 %s（v%s）"
                        % (dest.name, version_text)),
        }
