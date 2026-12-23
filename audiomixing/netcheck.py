"""Audio Mixing network doctor - prints everything needed to diagnose "phone cannot connect".

Run it, then copy the whole output. Output is ASCII-only on purpose so it survives
copy/paste and any console code page.

    dist\\AudioMixing.exe netcheck          (packaged)
    python -m audiomixing netcheck          (from source)

What it answers:
  1. is an Audio Mixing node actually running, and on which port?
  2. is the UDP audio port bound?
  3. which of this machine's addresses are usable from another device?
  4. are the Windows firewall rules present?
  5. is the active network profile Private or Public?
  6. can this machine reach itself over its LAN address (loopback bypass test)?
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import socket
import subprocess
import sys
import sys
import time
import urllib.error
import urllib.request
from typing import Any

from .config import Config, config_path
from .net import discovery as disc

OK = "[ OK ]"
BAD = "[FAIL]"
WARN = "[WARN]"
INFO = "[INFO]"

problems: list[str] = []


def line(text: str = "") -> None:
    print(text)


NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def decode_powershell(raw: bytes | None) -> str:
    """解 PowerShell 的输出：先按 UTF-8，不行就按系统 ANSI（中文 Windows = GBK/936）。

    为什么不能只写 `encoding="utf-8", errors="replace"`（2026-10-16 用户图1 实证）：
    PowerShell 5.1 在中文 Windows 上重定向输出用的是**系统编码**（GBK），按 UTF-8 解不出来
    就整片替换成 "?" 方块 —— 于是防火墙规则里那些中文目录名（版本备份 / 成品）和网络位置名
    全成了乱码，而英文部分照旧正常，看起来就像"只是中文出了点问题"，很容易被当成字体问题去查。
    先 UTF-8 是为了兼容设了 chcp 65001 或英文机器；两条都不行才退回替换。
    """
    data = raw or b""
    if isinstance(data, str):          # 有的调用方（测试替身）直接给字符串
        return data
    for enc in ("utf-8", "mbcs"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError, ValueError):
            continue
    return data.decode("utf-8", "replace")


def run_cmd(args: list[str], timeout: float = 20.0) -> str:
    try:
        proc = subprocess.run(args, creationflags=NO_WINDOW, capture_output=True, timeout=timeout)
        return decode_powershell((proc.stdout or b"") + (proc.stderr or b""))
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _own_exe_path() -> str:
    """这一份程序**自己**的 exe 路径；源码运行时返回空串。

    为什么口径要复用 tray._real_exe()、而不是 sys.executable：Nuitka onefile 下
    ``sys.executable`` 指向解包出来的临时 python.exe，而防火墙规则绑的是用户双击的那颗 exe
    —— 这里要是拿错了，会把"规则没覆盖当前 exe"误报成覆盖了（项目里真踩过，见 tray.py 那段）。
    源码运行时它给的是启动脚本（.py / .bat），拿它去比防火墙规则没有意义 → 只认 .exe。
    """
    try:
        from .tray import _real_exe

        path = str(_real_exe() or "")
    except Exception:
        return ""
    return path if path.lower().endswith(".exe") else ""


def check_label(ok: bool, name: str, detail: str = "") -> None:
    print("%s %s%s" % (OK if ok else BAD, name, (" - " + detail) if detail else ""))
    if not ok:
        problems.append(name)


# --------------------------------------------------------------------------
# ★ 2.54.32：本程序相关入站防火墙规则的只读查询（PowerShell + netsh 兜底）
#
# 现场（某 Windows 10 测试机）执行一键修复后，批处理已确认创建了
# "Audio Mixing TCP" 规则，但自检返回「没有任何和本程序有关的入站规则」：
# 旧 PowerShell 查询把整张 ApplicationFilter/PortFilter 表按 InstanceID 建哈希，
# 在部分 Win10/非管理员环境下可能报错/无输出，而 stderr 被丢弃、解析成 0 条规则，
# 界面就把它当成「没放行」。现在：
#   · PowerShell 查询逐字段 try/catch 并输出 QUERY_ERROR|... 错误标记；
#   · 查不到或报错时自动用系统自带 `netsh advfirewall firewall show rule
#     name=all dir=in verbose` 再查一遍（中英文标签都解析）；
#   · 两者都失败时把错误原因原样返回，绝不误报“没有任何规则”。
# --------------------------------------------------------------------------
_OUR_RULE_PREFIXES = ("audio mixing", "wavelink", "audiomixing")


def _looks_our_rule_name(name: str) -> bool:
    low = str(name or "").strip().lower()
    return any(low.startswith(p) for p in _OUR_RULE_PREFIXES)


def _parse_ps_rule_lines(text: str) -> tuple[list[dict[str, str]], str]:
    rules: list[dict[str, str]] = []
    error = ""
    for raw in str(text or "").splitlines():
        s = raw.strip()
        if not s:
            continue
        if s.startswith("QUERY_ERROR|"):
            error = s.split("|", 1)[1].strip()
            continue
        parts = [p.strip() for p in s.split("|")]
        if len(parts) < 5:
            continue
        name, program, proto, action, enabled = parts[:5]
        profile = parts[5] if len(parts) > 5 else ""
        direction = parts[6] if len(parts) > 6 else "Inbound"
        low_dir = direction.lower()
        if low_dir.startswith("out") or low_dir == "2" or "出" in direction:
            continue
        if not _looks_our_rule_name(name):
            continue
        rules.append({"name": name, "program": program, "protocol": proto,
                      "action": action, "enabled": enabled, "profile": profile,
                      "direction": direction})
    return rules, error


def _parse_netsh_inbound(text: str) -> list[dict[str, str]]:
    """解析 `netsh advfirewall firewall show rule ... dir=in verbose` 的中英文输出。"""
    blocks: list[dict[str, str]] = []
    cur: dict[str, str] | None = None

    def flush() -> None:
        nonlocal cur
        if cur is not None:
            blocks.append(cur)
            cur = None

    for raw in str(text or "").splitlines():
        s = raw.strip().replace("：", ":")
        if not s or s == "Ok." or set(s) <= {"-"}:
            continue
        if ":" not in s:
            continue
        key, val = s.split(":", 1)
        k = key.strip().lower()
        v = val.strip()
        if k in ("rule name", "规则名称"):
            flush()
            cur = {"name": v}
        elif cur is None:
            continue
        elif k in ("enabled", "已启用"):
            cur["enabled"] = v
        elif k in ("profiles", "profile", "配置文件"):
            cur["profile"] = v
        elif k in ("protocol", "协议"):
            cur["protocol"] = v
        elif k in ("program", "程序"):
            cur["program"] = v
        elif k in ("action", "操作"):
            cur["action"] = v
    flush()
    out: list[dict[str, str]] = []
    for row in blocks:
        if not _looks_our_rule_name(row.get("name", "")):
            continue
        out.append({
            "name": str(row.get("name") or ""),
            "program": str(row.get("program") or ""),
            "protocol": str(row.get("protocol") or ""),
            "action": str(row.get("action") or ""),
            "enabled": str(row.get("enabled") or ""),
            "profile": str(row.get("profile") or ""),
            "direction": "Inbound",
        })
    return out


def _proc_text(proc: Any) -> str:
    """把 run() 结果里的 stdout+stderr 拼成文本（兼容测试替身的 str/bytes 与缺属性）。"""
    out = getattr(proc, "stdout", b"") or b""
    err = getattr(proc, "stderr", b"") or b""
    if isinstance(out, str) or isinstance(err, str):
        a = out if isinstance(out, str) else decode_powershell(out)
        b = err if isinstance(err, str) else decode_powershell(err)
        return a + b
    return decode_powershell(out + err)


def _ps_firewall_rules(timeout: float = 20.0) -> tuple[str, str]:
    # 快速版：整表 ApplicationFilter/PortFilter 建哈希 + 仅缺失时逐条回退，避免 200+ 条旧规则超时。
    script = (
        "$ErrorActionPreference = 'SilentlyContinue'; "
        "try { "
        "$apps = @{}; Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue | ForEach-Object { "
        "if ($_.InstanceID) { $apps[[string]$_.InstanceID] = [string]$_.Program } }; "
        "$ports = @{}; Get-NetFirewallPortFilter -ErrorAction SilentlyContinue | ForEach-Object { "
        "if ($_.InstanceID) { $ports[[string]$_.InstanceID] = [string]$_.Protocol } }; "
        "$rules = @(Get-NetFirewallRule -ErrorAction Stop); "
        "foreach ($r in $rules) { "
        "$dn = [string]$r.DisplayName; "
        "if (-not ($dn -like 'Audio Mixing*' -or $dn -like 'WaveLink*' -or $dn -like 'audiomixing*')) { continue }; "
        "$id = [string]$r.InstanceID; "
        "$prog = $apps[$id]; if ($null -eq $prog) { $prog = '' }; "
        "if ($prog -eq '') { try { $af = @($r | Get-NetFirewallApplicationFilter -ErrorAction Stop | "
        "Select-Object -First 1); if ($af.Count -gt 0) { $prog = [string]$af[0].Program } } catch {} }; "
        "$proto = $ports[$id]; if ($null -eq $proto) { $proto = '' }; "
        "if ($proto -eq '' -and $dn -like 'Audio Mixing*') { "
        "try { $pf = @($r | Get-NetFirewallPortFilter -ErrorAction Stop | Select-Object -First 1); "
        "if ($pf.Count -gt 0) { $proto = [string]$pf[0].Protocol } } catch {} }; "
        "Write-Output ($dn + '|' + $prog + '|' + $proto + '|' + [string]$r.Action + '|' + "
        "[string]$r.Enabled + '|' + [string]$r.Profile + '|' + [string]$r.Direction) } "
        "} catch { Write-Output ('QUERY_ERROR|' + $_.Exception.Message) }"
    )
    try:
        proc = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                              creationflags=NO_WINDOW, capture_output=True, timeout=timeout)
        out = decode_powershell(getattr(proc, "stdout", b"") or b"")
        err = decode_powershell(getattr(proc, "stderr", b"") or b"")
        return out, err
    except Exception as exc:
        return "", "%s: %s" % (type(exc).__name__, exc)


def firewall_rules_snapshot(timeout: float = 20.0) -> dict[str, Any]:
    """只读查询本程序相关入站防火墙规则。

    返回 {"rules": [...], "error": "", "source": "netsh"|"powershell"|"none"}。
    先用系统自带 netsh 全量入站文本（快、不依赖 PowerShell/WMI 权限，中文/英文标签都解析），
    失败或无输出时再用 PowerShell 兜底；两者都失败则 error 非空，绝不误报成“没有任何规则”。
    """
    netsh_out = ""
    netsh_err = ""
    try:
        proc = subprocess.run(
            ["netsh", "advfirewall", "firewall", "show", "rule", "name=all", "dir=in", "verbose"],
            creationflags=NO_WINDOW, capture_output=True, timeout=timeout)
        netsh_out = _proc_text(proc)
    except Exception as exc:
        netsh_err = "%s: %s" % (type(exc).__name__, exc)
    if netsh_out.strip():
        nrules = _parse_netsh_inbound(netsh_out)
        if nrules:
            return {"rules": nrules, "error": "", "source": "netsh"}
        low = netsh_out.lower()
        if "no rules match" in low or "没有与指定标准" in netsh_out or "ok." in low:
            return {"rules": [], "error": "", "source": "netsh"}
    out, err = _ps_firewall_rules(timeout)
    rules, qerr = _parse_ps_rule_lines(out)
    if rules and not qerr:
        return {"rules": rules, "error": "", "source": "powershell"}
    detail = (qerr or str(err or "").strip() or netsh_err
              or ("netsh 无输出" if not netsh_out.strip() else "netsh 无匹配结果"))
    return {"rules": [], "error": detail[:240], "source": "none"}


# --------------------------------------------------------------------------
# 网络调度体检（只读）：默认路由/跃点、系统代理、hosts、DNS
#
# ★ 2.54.31：用户反馈「用户电脑的原神依旧无法进入，怀疑是网络调度问题」。
#   本程序自身只读网卡、从不修改系统路由/跃点/代理/DNS/hosts（唯一会改整机
#   上网路由的 USB 网络共享已改为默认关闭、需显式勾选且有 adb 才生效）。
#   这里把「谁在决定上网选路 / 有没有代理或自定义 hosts」直接摆到网络自检里，
#   下次连不上时能一眼分清是本程序还是外部网络/加速器/VPN/校园网造成。
# --------------------------------------------------------------------------
_VIRTUAL_ALIAS_WORDS = (
    "vpn", "virtual", "radmin", "vmware", "virtualbox", "vbox", "hyper-v",
    "vethernet", "tap", "tun", "wireguard", "wintun", "tailscale", "zerotier",
    "hamachi", "clash", "mihomo", "sing-box", "warp", "loopback",
)


def _ps_stdout(script: str, timeout: float = 10.0) -> str:
    """跑一段只读 PowerShell，只取 stdout（兼容测试替身缺 stderr 属性的情况）。"""
    try:
        proc = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                              creationflags=NO_WINDOW, capture_output=True, timeout=timeout)
        return decode_powershell(getattr(proc, "stdout", b"") or b"").strip()
    except Exception:
        return ""


def _read_wininet_proxy() -> tuple[bool, str, str]:
    """返回 (是否启用, 说明, 原始摘要)。只读注册表，不修改任何代理设置。"""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
            def read(name: str) -> Any:
                try:
                    return winreg.QueryValueEx(key, name)[0]
                except OSError:
                    return None

            enabled = int(read("ProxyEnable") or 0)
            server = str(read("ProxyServer") or "").strip()
            pac = str(read("AutoConfigURL") or "").strip()
    except Exception as exc:
        return False, "读取失败：%s" % exc, ""
    if enabled or pac:
        parts = []
        if enabled:
            parts.append("ProxyEnable=1 ProxyServer=%s" % (server or "(空)"))
        if pac:
            parts.append("AutoConfigURL=%s" % pac)
        return True, "已启用：" + "；".join(parts), server
    note = "未启用" + (("（仅残留 ProxyServer=%s）" % server) if server else "")
    return False, note, server


def _read_hosts_entries() -> tuple[int, list[str]]:
    """统计 hosts 里除默认 localhost 以外的自定义解析行（只读）。"""
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    path = os.path.join(root, "System32", "drivers", "etc", "hosts")
    rows: list[str] = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            raw_lines = fh.readlines()
    except OSError:
        return 0, []
    for raw in raw_lines:
        text = str(raw).split("#", 1)[0].strip()
        if not text:
            continue
        parts = text.split()
        if len(parts) < 2:
            continue
        names = [p.lower() for p in parts[1:]]
        if all(n in ("localhost", "localhost.localdomain") or n.startswith("localhost.")
               for n in names):
            continue
        rows.append(text)
    return len(rows), rows


def network_schedule_checks() -> list[dict[str, Any]]:
    """系统网络调度体检（只读）。返回 [{name, ok, detail}]，ok=None 表示仅信息。"""
    out: list[dict[str, Any]] = []

    # ---- 默认路由 / 有效 metric（RouteMetric + InterfaceMetric）----------
    route_script = (
        "$ifs=@{}; Get-NetIPInterface -AddressFamily IPv4 -ErrorAction SilentlyContinue | "
        "ForEach-Object { try { $ifs[[int]$_.ifIndex]=[int]$_.InterfaceMetric } catch {} }; "
        "Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0' "
        "-ErrorAction SilentlyContinue | ForEach-Object { "
        "$m=[int]$_.RouteMetric; $ix=[int]$_.ifIndex; "
        "if($ifs.ContainsKey($ix)){$m+=$ifs[$ix]}; "
        "Write-Output ($_.InterfaceAlias + '|' + $_.NextHop + '|' + $m) }"
    )
    raw_routes = _ps_stdout(route_script, timeout=12.0)
    routes: list[tuple[int, str, str]] = []
    for ln in raw_routes.splitlines():
        parts = [p.strip() for p in ln.split("|")]
        if len(parts) < 3:
            continue
        try:
            metric = int(parts[2])
        except ValueError:
            continue
        routes.append((metric, parts[0], parts[1]))
    routes.sort(key=lambda x: x[0])
    if routes:
        best_metric, best_alias, best_hop = routes[0]
        detail = "首选：%s → %s（有效 metric=%d）" % (
            best_alias or "?", best_hop or "?", best_metric)
        others = routes[1:]
        if others:
            detail += "；其他：" + "、".join(
                "%s → %s（有效 metric=%d）" % (a or "?", h or "?", m)
                for m, a, h in others[:4])
        best_low = str(best_alias or "").lower()
        virtual_best = any(w in best_low for w in _VIRTUAL_ALIAS_WORDS)
        if virtual_best:
            detail += "　⚠ 首选默认路由落在虚拟/VPN 网卡上，部分软件或游戏可能选错出口；如连不上请临时断开该 VPN 再试"
        out.append({"name": "默认路由（上网选路）", "ok": None, "detail": detail})
    else:
        out.append({"name": "默认路由（上网选路）", "ok": None,
                    "detail": "读不到（非 Windows 或 PowerShell 无返回）"})

    # ---- 系统代理（WinINET / WinHTTP）------------------------------------
    proxy_on, proxy_detail, _server = _read_wininet_proxy()
    winhttp_raw = run_cmd(["netsh", "winhttp", "show", "proxy"], timeout=6.0) if sys.platform == "win32" else ""
    winhttp_direct = True
    winhttp_detail = "未知"
    if winhttp_raw:
        low = winhttp_raw.lower()
        if "direct access" in low or "直接访问" in winhttp_raw or "no proxy" in low:
            winhttp_direct = True
            winhttp_detail = "Direct access（无代理）"
        elif "proxy server" in low or "代理服务器" in winhttp_raw:
            winhttp_direct = False
            snippet = " ".join(x.strip() for x in winhttp_raw.splitlines() if x.strip())
            winhttp_detail = snippet[:140] or "已设置代理"
    detail = "WinINET：%s；WinHTTP：%s" % (proxy_detail, winhttp_detail)
    if proxy_on or not winhttp_direct:
        detail += "　⚠ 系统代理已启用，部分游戏/软件会走代理导致连不上服务器；如连不上请临时关闭代理再试"
    out.append({"name": "系统代理（WinINET/WinHTTP）", "ok": None, "detail": detail})

    # ---- hosts 自定义解析 ------------------------------------------------
    hosts_n, hosts_rows = _read_hosts_entries()
    if hosts_n:
        sample = "；".join(hosts_rows[:3])
        if len(sample) > 140:
            sample = sample[:140] + "…"
        out.append({"name": "hosts 自定义解析", "ok": None,
                    "detail": "⚠ 有 %d 条自定义 hosts 记录（可能影响游戏/软件域名解析）：%s"
                              % (hosts_n, sample)})
    else:
        out.append({"name": "hosts 自定义解析", "ok": None,
                    "detail": "0 条（只有默认 localhost 或为空）"})

    # ---- DNS 服务器 ------------------------------------------------------
    dns_raw = _ps_stdout(
        "Get-DnsClientServerAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | "
        "Where-Object { $_.ServerAddresses -and $_.ServerAddresses.Count -gt 0 } | "
        "ForEach-Object { $_.InterfaceAlias + '=' + ($_.ServerAddresses -join ',') }",
        timeout=10.0)
    dns_lines = [x.strip() for x in dns_raw.splitlines() if x.strip()]
    out.append({"name": "DNS 服务器", "ok": None,
                "detail": "；".join(dns_lines[:6]) if dns_lines else "读不到"})
    return out


def probe_health(port: int) -> dict[str, Any] | None:
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/status" % port, timeout=2.0) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError):
        return None


def port_bound(port: int, kind: str) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM if kind == "udp" else socket.SOCK_STREAM)
    try:
        s.bind(("0.0.0.0", port))
        return False
    except OSError:
        return True
    finally:
        s.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="audiomixing netcheck", description="诊断手机/别的电脑连不上的原因")
    parser.add_argument("--web-port", type=int, default=0)
    args = parser.parse_args(argv)

    # Read the config but never create or modify it: a diagnostic that changes state
    # is not a diagnostic, and an earlier version left test ports in %APPDATA%.
    cfg = Config.load(create=False)
    web_port = args.web_port or cfg.web_port
    audio_port = cfg.audio_port

    line("=" * 72)
    line(" Audio Mixing netcheck")
    line("=" * 72)
    line("%s system      : %s %s" % (INFO, platform.system(), platform.release()))
    line("%s python      : %s" % (INFO, sys.version.split()[0]))
    line("%s config file : %s" % (INFO, config_path()))
    line("%s saved ports : web=%d audio=%d discovery=%d" % (INFO, cfg.web_port, cfg.audio_port, cfg.discovery_port))
    # 非默认端口不再是"上次运行留下的痕迹"——v2.10 起「设置」页允许用户自己改。
    # 这里只如实提示手机要用下面打印的端口，不再当成故障。
    defaults = (17800, 17830, 47831)
    actual = (cfg.web_port, cfg.discovery_port, cfg.audio_port)
    if actual != defaults:
        line("%s 自定义端口：web=%d / 发现=%d / 音频=%d" % (INFO, *actual))
        line("       手机/别的电脑必须用下面打印的端口，不是 17800。")
    line()

    # ---- 1. is the node running? ----------------------------------------
    line("--- 1. node status ---")
    status = probe_health(web_port)
    if status is None:
        line("%s no Audio Mixing node answers on port %d" % (BAD, web_port))
        line("       -> start it first: dist\\AudioMixing.exe  (or python -m audiomixing serve)")
        problems.append("node is not running")
    else:
        node = status.get("node", {})
        line("%s node running: %s (port %s, up %.0fs)"
             % (OK, node.get("name"), node.get("audio_port"), float(node.get("uptime_s") or 0)))
        line("%s listening     : %s" % (INFO, json.dumps(
            {k: v for k, v in status.get("totals", {}).items()}, ensure_ascii=True)))
    line()

    # ---- 2. audio port ---------------------------------------------------
    line("--- 2. audio port ---")
    check_label(port_bound(audio_port, "udp"), "udp/%d is bound (audio can be received)" % audio_port)
    line()

    # ---- 3. addresses ----------------------------------------------------
    line("--- 3. addresses (use the LAN one on the phone) ---")
    report = disc.lan_report(refresh_types=True)
    lan: list[str] = []
    for iface in report["interfaces"]:
        tag = "LAN  <-- use this" if iface["kind"] == "private" else "NOT LAN (VPN/public, phone cannot use)"
        line("%s %-16s %-18s %s" % (INFO, iface["address"], iface["subnet"], tag))
        if iface["kind"] == "private":
            lan.append(iface["address"])
    if not lan:
        line("%s no LAN address found - connect Wi-Fi or a network cable" % BAD)
        problems.append("no LAN address")
    else:
        for ip in lan:
            line("       -> http://%s:%d" % (ip, web_port))
    line()

    # ---- 3b. network scheduling (read-only) ------------------------------
    line("--- 3b. network scheduling / proxy / hosts / DNS (read-only) ---")
    try:
        for c in network_schedule_checks():
            mark = OK if c.get("ok") is True else (WARN if c.get("ok") is False else INFO)
            line("%s %s: %s" % (mark, c.get("name"), c.get("detail")))
    except Exception as exc:
        line("%s network scheduling check failed: %s" % (WARN, exc))
    line("       (AudioMixing does not change routes/metrics/proxy/DNS/hosts)")
    line()

    # ---- 4. firewall -----------------------------------------------------
    line("--- 4. Windows firewall ---")
    if platform.system() == "Windows":
        # ★ 2026-10-15 自查：这里原来只按 DisplayName 'WaveLink*' 找规则 —— 可是
        #   tray.py 现在建的规则叫「Audio Mixing TCP / UDP / …-out」**和 WaveLink 一个都匹配不上**，
        #   于是报告里永远写「规则不通过」，用户按提示点多少次「放行防火墙」都不会变绿。
        #   两套命名（新的 + 旧的）都要认；判定也改成"只和这一份 exe 自己比"，
        #   不再拿任何与机器绑定的字面量去猜。
        # ★ 2.54.30：旧实现 `Select-Object ...,Program` 是无效属性（Program 在
        #   ApplicationFilter 上），且整体 Get-NetFirewallPortFilter 会漏 netsh 规则；
        #   同时没匹配 Windows 自动生成规则 `audiomixing-<exe>.exe`，导致现场
        #   「规则里的程序路径不是当前这份 exe」误报。现在按 ApplicationFilter 取路径，
        #   当前 exe/自定义规则逐条回退取 Protocol，并纳入 audiomixing*。
        ours = _own_exe_path()
        snap = firewall_rules_snapshot()
        rules = list(snap.get("rules") or [])
        if snap.get("error") and not rules:
            line("%s 防火墙规则查询失败：%s" % (BAD, snap["error"]))
            line("       -> 请重启程序后重试；或改用管理员命令行运行 netcheck 查看。")
            problems.append("firewall query failed")
        elif rules:
            for r in rules:
                line("%s %s | %s | %s | %s | %s | %s" % (
                    INFO, r.get("name"), r.get("program"), r.get("protocol"),
                    r.get("action"), r.get("enabled"), r.get("profile")))
            names_lower = " ".join(str(r.get("name") or "") for r in rules).lower()
            check_label(any(k in names_lower for k in ("audio mixing", "wavelink", "audiomixing")),
                        "放行规则存在（Audio Mixing / 旧名 WaveLink / 系统自动规则）")
            if not ours:
                line("%s 源码运行 / 拿不到当前 exe 路径：跳过「规则绑的是不是这一份」的比对" % INFO)
            elif any(ours.lower() in str(r.get("program") or "").lower() for r in rules):
                line("%s 规则里已经有当前这份 exe：%s" % (OK, ours))
            else:
                # 这正是"每换一版 exe 都要再点一次「放行防火墙」"的原因（规则按程序路径绑），
                # 必须说出来，别让用户对着一条永远不绿的检查猜。
                line("%s 规则里的程序路径不是当前这份 exe：%s" % (WARN, ours))
                line("       -> 在托盘菜单里点一次「放行防火墙」，把当前这份 exe 加进去")
        else:
            line("%s 一条放行规则都没有（入站 TCP/UDP 会被 Windows 拦掉）" % BAD)
            line("       -> 在托盘菜单里点「放行防火墙」（会弹一次管理员确认）")
            problems.append("no firewall rule")

        profiles = run_cmd(["powershell", "-NoProfile", "-Command",
                            "Get-NetFirewallProfile | Select-Object Name,Enabled,DefaultInboundAction | "
                            "Format-Table -AutoSize | Out-String -Width 120"])
        for r in profiles.strip().splitlines():
            line("%s %s" % (INFO, r.rstrip()))

        netprof = run_cmd(["powershell", "-NoProfile", "-Command",
                           "Get-NetConnectionProfile | Select-Object Name,InterfaceAlias,NetworkCategory | "
                           "Format-Table -AutoSize | Out-String -Width 160"])
        for r in netprof.strip().splitlines():
            line("%s %s" % (INFO, r.rstrip()))
        if "Public" in netprof:
            line("%s the active network is categorised as 'Public'." % WARN)
            line("       Windows applies its strictest rules there. The fix tool adds rules for all profiles,")
            line("       or set it to Private: Settings > Network > Ethernet/Wi-Fi > Private network.")
    else:
        line("%s not Windows, skipping firewall inspection" % INFO)
    line()

    # ---- 5. self reachability -------------------------------------------
    line("--- 5. reachability from another device (self test) ---")
    for ip in lan:
        u = "http://%s:%d/healthz" % (ip, web_port)
        try:
            with urllib.request.urlopen(u, timeout=3.0) as resp:
                ok = resp.status == 200
            check_label(ok, "reachable via %s" % u, "HTTP %s" % resp.status)
            line("       (this only proves the server listens on that address; the phone also needs")
            line("        the same subnet, no AP isolation, and the firewall rule above)")
        except Exception as exc:
            check_label(False, "reachable via %s" % u, str(exc)[:80])
    line()

    # ---- verdict ---------------------------------------------------------
    line("=" * 72)
    if problems:
        line(" problems found: %d" % len(problems))
        for p in problems:
            line("   - %s" % p)
        line()
        line(" most common fixes, in order:")
        line("   1. 在托盘菜单里点「放行防火墙」（会弹一次管理员确认，添加入站规则）")
        line("   2. use the LAN address printed in section 3, with the port printed there too")
        line("   3. make sure the phone is on the same Wi-Fi (not mobile data, not a guest network)")
        line("   4. if the Wi-Fi has AP isolation, use the phone as a hotspot and join it from the PC")
    else:
        line(" no problems found on this machine.")
        line(" if the phone still cannot connect, the block is in the network path")
        line(" (AP isolation, different subnet, or a VPN on the phone).")
    line("=" * 72)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
