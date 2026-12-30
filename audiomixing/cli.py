"""乐桥AUDIO MIXING command line interface.

    audiomixing devices                 list capture/playback devices
    audiomixing serve                   run the node + web control panel
    audiomixing status                  print the state of a running node
    audiomixing route add|list|rm|set   manage the route table (pushes to the LAN)
    audiomixing send / play             direct one-shot streaming without the daemon
    audiomixing peer add|list           manual peers for AP-isolated networks
    audiomixing doctor                  end-to-end self test on this machine
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import threading
import time
from typing import Any

from . import __version__, proto
from . import ports as port_guard
from .audio import base as audio_base
from .config import Config, config_path
from .engine import AudioMixingNode
from .net import discovery as disc
from .net.rtpaudio import JitterBuffer, Receiver, SenderSession


def _service_log(message: str) -> None:
    """serve 模式的"已启动 / 为什么退出"也写进 launcher.log。

    ★ v2.37：开机自启动走的就是 serve。可它以前只打 stdout，打包成 exe 后没有控制台，
    日志里只有启动器那四行「启动环境」—— 用户和我都看不出它到底起没起，
    于是被判定成"自启动没生效"（实际服务已经在 17800 上应答）。
    """
    try:
        base = config_path().parent
        with open(base / "launcher.log", "a", encoding="utf-8") as fh:
            fh.write("%s  [serve] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), message))
    except OSError:
        pass


def _serve_uses_tray() -> bool:
    """serve 模式是否进入托盘消息循环。

    ★ 2026-12-28 现场（Win11/Win7）：发行版是 GUI 子系统（Nuitka --windows-console-mode=disable）。
      从资源管理器/开机自启启动时没有真正的控制台，但 sys.stdout.isatty() 仍会返回 True，
      旧条件 ``not sys.stdout.isatty()`` 于是整块跳过托盘 —— 进程照常在后台常驻，任务栏却没有图标，
      launcher.log 也没有任何“托盘不可用”记录（实测安装版 2.60 通过注册表/ShellExecute 启动
      无 AudioMixingTrayWnd 窗口；带 stdout 管道启动才出现）。
      发行版非 headless 一律进托盘；源码在交互式终端里跑仍保持 Ctrl+C 形态。
    """
    if globals().get("__compiled__") is not None or getattr(sys, "frozen", False):
        return True
    try:
        exe_name = os.path.basename(str(sys.argv[0] or "")).lower()
        if exe_name.endswith(".exe") and not exe_name.startswith("python"):
            return True
    except Exception:
        pass
    try:
        out = sys.stdout
        return not bool(out is not None and out.isatty())
    except Exception:
        return True


def _ordered_lan_ips(node: Any, report: dict[str, Any]) -> list[str]:
    """按「对端最可能连得上」的顺序排私网地址。

    ★ 2026-11-06（真实启动自查）：`lan_report()` 的接口顺序 = Windows 网卡枚举顺序，
    这台机器第一项是 WSL/Hyper-V 的 172.23.128.1。启动横幅原来照这个顺序打印，
    还把第一项拿去 `--open-browser` 打开 —— 手机在 192.168.0.x，根本连不上。
    这里复用面板那套选择规则（`_best_local_address`），把推荐地址排到第一位。
    """
    from .webui import _best_local_address

    ips = [str(i.get("address") or "") for i in (report.get("interfaces") or [])
           if i.get("kind") == "private" and i.get("address")]
    try:
        best = _best_local_address(node, report)
    except Exception:
        best = ""
    if best in ips:
        ips.remove(best)
        ips.insert(0, best)
    return ips


def _print(obj: Any) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))


def _short(text: str, width: int = 46) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


def _existing_instance(port: int) -> dict[str, Any] | None:
    """Talk to an already-running 乐桥AUDIO MIXING control panel on `port`, if any.

    Double-clicking the exe twice is the single most confusing thing a user can do
    here: the second process cannot bind the ports, looks alive in Task Manager, and
    serves nothing. So we detect the first one and act on it instead.
    """
    if not port:
        return None
    import json as _json
    import urllib.error
    import urllib.request

    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/status" % port, timeout=1.5) as resp:
            data = _json.loads(resp.read().decode("utf-8"))
        return data if isinstance(data, dict) and "node" in data else None
    except (urllib.error.URLError, OSError, ValueError):
        return None


def _port_in_use(port: int, kind: str = "tcp") -> bool:
    """True when something is already listening on `port` on this machine."""
    if not port:
        return False
    import socket as _socket

    if kind == "udp":
        s = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
        try:
            s.bind(("0.0.0.0", port))
            return False
        except OSError:
            return True
        finally:
            s.close()
    s = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
    try:
        s.bind(("0.0.0.0", port))
        return False
    except OSError:
        return True
    finally:
        s.close()


def _isolate_config() -> str | None:
    """Point config storage at a throwaway directory for this process.

    Diagnostic commands (`doctor`, `netcheck`) must never read or write the user's
    real config: doing so once saved test ports (57168/58842...) and a test route into
    the user's %APPDATA%, which then made the control panel listen on a port nobody
    expected. Returns the previous value so the caller can restore it.
    """
    import tempfile

    previous = os.environ.get("AUDIOMIXING_HOME")
    os.environ["AUDIOMIXING_HOME"] = tempfile.mkdtemp(prefix="audiomixing-diag-")
    return previous


def _restore_config(previous: str | None) -> None:
    import shutil

    current = os.environ.get("AUDIOMIXING_HOME")
    if current and "audiomixing-diag-" in current:
        shutil.rmtree(current, ignore_errors=True)
    if previous is None:
        os.environ.pop("AUDIOMIXING_HOME", None)
    else:
        os.environ["AUDIOMIXING_HOME"] = previous


# --------------------------------------------------------------------------
# devices
# --------------------------------------------------------------------------

def cmd_net(args: argparse.Namespace) -> int:
    """Show this machine's LAN interfaces and what 乐桥AUDIO MIXING can reach."""
    report = disc.lan_report(refresh_types=True)
    cfg = Config.load()
    if args.json:
        _print(report)
        return 0
    local = [i for i in report["interfaces"] if i["kind"] == "private"]
    public = [i for i in report["interfaces"] if i["kind"] != "private"]
    print("乐桥AUDIO MIXING 只在局域网内工作（没有服务器、没有穿透、没有中继）")
    print("=" * 62)
    if not local:
        print("没有找到局域网接口：请确认已连接 Wi-Fi / 网线。")
        return 1
    print("  %-16s %-18s %-16s %s" % ("本机局域网地址", "所在网段", "广播地址", "主机名"))
    for iface in local:
        print("  %-16s %-18s %-16s %s" % (iface["address"], iface["subnet"], iface["broadcast"], iface["hostname"]))
    print()
    for iface in local:
        print("  同一局域网内的其它设备可访问控制台: http://%s:%d" % (iface["address"], cfg.web_port))
    if public:
        print()
        print("  注意：以下地址看起来不在局域网内（可能是 VPN / 虚拟网卡 / 公网），")
        print("        乐桥AUDIO MIXING 不会向它们投射，也不会被它们投射：")
        for iface in public:
            print("       %s (%s)" % (iface["address"], iface["subnet"] or "未知网段"))
    print()
    print("  判定规则：对端地址必须是私有/链路本地地址（如 192.168.x.x、10.x.x.x），")
    print("  跨网段或走公网的地址一律拒绝——这是设计如此，不是配置问题。")
    return 0


def cmd_netcheck(args: argparse.Namespace) -> int:
    """Delegate to the standalone network diagnostic module (read-only w.r.t. config)."""
    from .netcheck import main as netcheck_main

    argv: list[str] = []
    if args.web_port:
        argv += ["--web-port", str(args.web_port)]
    return netcheck_main(argv)


def cmd_devices(args: argparse.Namespace) -> int:
    devices = audio_base.list_all_devices()
    if args.json:
        _print([d.to_json() for d in devices])
        return 0
    if not devices:
        print("没有找到任何音频设备。")
        return 1
    groups = [
        (audio_base.KIND_SOURCE, "可采集的声音（source）"),
        (audio_base.KIND_SINK, "可播放的目标（sink）"),
    ]
    for kind, title in groups:
        subset = [d for d in devices if d.kind == kind]
        if not subset:
            continue
        print("\n%s" % title)
        print("  %-8s %-9s %-5s %8s  %s" % ("backend", "detail", "ch", "rate", "name"))
        for d in subset:
            mark = "*" if d.is_default else " "
            print(
                "  %-8s %-9s %-5d %7dHz %s%s"
                % (d.backend, d.kind_detail or "-", d.channels, d.sample_rate, mark, _short(d.name))
            )
    print("\n提示：name 前缀 backend: 可精确指定，例如 --sink 'wasapi:耳机'。")
    return 0


# --------------------------------------------------------------------------
# serve
# --------------------------------------------------------------------------

def cmd_serve(args: argparse.Namespace) -> int:
    headless = bool(getattr(args, "headless", False))
    if headless:
        os.environ["AUDIOMIXING_HEADLESS"] = "1"
        args.open_browser = False
    if getattr(args, "skin", ""):
        os.environ["AUDIOMIXING_SKIN"] = str(args.skin).strip()
    if getattr(args, "no_skin", False):
        os.environ["AUDIOMIXING_NO_SKIN"] = "1"
    if getattr(args, "api_admin", False):
        os.environ["AUDIOMIXING_API_ADMIN"] = "1"
    host = str(getattr(args, "host", "") or "").strip()
    if not host:
        host = "127.0.0.1" if headless else "0.0.0.0"
    cfg = Config.load()
    if args.name:
        cfg.name = args.name
    if args.codec:
        cfg.codec = args.codec
    if args.source_device:
        cfg.source_device = args.source_device
    if args.sink_device:
        cfg.sink_device = args.sink_device
    # ★ 2.59.24（审查第 8 条）：CLI 端口参数与配置加载/面板共用同一套支持范围。
    if args.web_port and not port_guard.valid_web_port(args.web_port):
        print("--web-port 必须在 %d–%d 之间（且 web_port+1 可用）"
              % (port_guard.MIN_PORT, port_guard.MAX_WEB_PORT), file=sys.stderr)
        return 2
    if args.audio_port and not port_guard.valid_audio_port(args.audio_port):
        print("--audio-port 必须在 %d–%d 之间（需要留一个端口给广播口）"
              % (port_guard.MIN_PORT, port_guard.MAX_AUDIO_PORT), file=sys.stderr)
        return 2
    if args.discovery_port and not port_guard.valid_udp_port(args.discovery_port):
        print("--discovery-port 必须在 %d–%d 之间"
              % (port_guard.MIN_PORT, port_guard.MAX_PORT), file=sys.stderr)
        return 2
    if args.web_port:
        cfg.web_port = args.web_port
    # ★ 2026-11-01：这次运行实际用的音频/发现端口也要同步到内存里的 config。
    #   否则「设置」页保存时 previous_ports 读到的是文件里的旧默认值，
    #   自动重启 / 查重都会按错误的端口算（仍然不写盘）。
    if args.audio_port:
        cfg.audio_port = args.audio_port
    if args.discovery_port:
        cfg.discovery_port = args.discovery_port
    # 端口是「这一次运行」的参数，不写回配置：
    # 以前 --web-port 跑一次就把以后双击的端口也改掉，用户完全不知道。
    # 要长期改端口，走面板「设置」页（保存后会自动重启，见 webui._schedule_restart）。
    if not (args.web_port or args.audio_port or args.discovery_port):
        cfg.save()

    node = AudioMixingNode(cfg, audio_port=args.audio_port or cfg.audio_port, discovery_port=args.discovery_port or cfg.discovery_port,
                        simulate=args.simulate)
    from .webui import WebUI

    # Detect a port collision *before* starting: the previous behaviour was to walk
    # the web port up by one (findable, but the URL changed silently) and to let the
    # audio socket fail, leaving a live-looking process that served nothing.
    requested_web = cfg.web_port
    requested_audio = cfg.audio_port

    running = _existing_instance(requested_web)
    if running is not None:
        node_info = running.get("node", {})
        print("乐桥AUDIO MIXING 已经在这台电脑上运行了 —— 不需要再启动一个。")
        print("  节点名称 : %s" % node_info.get("name"))
        print("  已运行   : %.0f 秒" % float(node_info.get("uptime_s") or 0))
        print("  发送/播放: %s / %s" % (running.get("totals", {}).get("active_senders", 0),
                                        running.get("totals", {}).get("active_sinks", 0)))
        print()
        print("  请直接用这个网址（本机或手机/别的电脑都可以）：")
        for ip in [i["address"] for i in disc.lan_report(refresh_types=True)["interfaces"] if i["kind"] == "private"]:
            print("      http://%s:%d" % (ip, requested_web))
        print("      http://127.0.0.1:%d  （仅本机）" % requested_web)
        print()
        print("  这个新窗口会退出。要重启服务，请先关闭原来那个黑窗口。")
        _service_log("已有实例在跑（127.0.0.1:%d），本进程按单实例规则退出" % requested_web)
        if getattr(args, "open_browser", False):
            urls = ["http://%s:%d" % (i["address"], requested_web)
                    for i in disc.lan_report(refresh_types=True)["interfaces"] if i["kind"] == "private"]
            try:
                import webbrowser

                webbrowser.open(urls[0] if urls else "http://127.0.0.1:%d" % requested_web)
            except Exception:
                pass
        return 0

    if _port_in_use(requested_web, "tcp"):
        print("⚠ 端口 %d 被其它程序占用（不是 乐桥AUDIO MIXING）。改用其它端口启动。" % requested_web)
        print()
    if _port_in_use(requested_audio, "udp"):
        print("⚠ 音频端口 udp/%d 被其它程序占用 —— 这台机器将无法接收音频。" % requested_audio)
        print("  请关闭占用它的程序后重启 乐桥AUDIO MIXING。")
        print()

    # ★ 2026-11-01：exe serve 也支持保存端口后自动重启（源码运行会因未打包而跳过）。
    #   重启命令行**不带端口参数** —— 新端口已经写进配置文件，下一次启动从那里读；
    #   带了旧端口参数会把用户刚保存的新值又顶掉。
    restart_argv = ["serve", "--host", host]
    if headless:
        restart_argv.append("--headless")
    for flag, value in (("--name", args.name), ("--codec", args.codec),
                        ("--source-device", args.source_device),
                        ("--sink-device", args.sink_device)):
        if value:
            restart_argv.extend([flag, str(value)])
    if args.simulate:
        restart_argv.append("--simulate")
    if args.open_browser:
        restart_argv.append("--open-browser")
    ui = WebUI(node, host=host, port=cfg.web_port, restart_argv=restart_argv)
    node.start()
    # 面板上"声音大小"那根条 / 圆心那个百分比来自**直读当前输出设备**的电平表。
    # 只在这里（真正的服务进程）打开；单元测试不会去碰真实声卡。
    node.enable_output_meter()
    overlay = None
    if not headless:
        try:
            from . import mini_overlay as overlay_module
            overlay = overlay_module.start(node)
        except Exception as exc:
            _service_log("迷你悬浮窗初始化失败: %s" % exc)
    port = ui.start()
    # ★ 2.59.15：按实际运行时间累计电脑端使用时长（只写本地 ui_state.json）。
    usage_tracker = None
    if not headless:
        try:
            from . import usernotice as _usernotice

            usage_tracker = _usernotice.UsageTracker()
            usage_tracker.start()
        except Exception as exc:
            _service_log("使用时长统计启动失败: %s" % exc)
    node.config.web_port = port
    # Persist the port actually in use so `status` and the next launch agree.
    try:
        node.config.save()
    except OSError:
        pass
    if port != requested_web:
        print("⚠ 原定端口 %d 被占用，控制台实际运行在 %d。" % (requested_web, port))
    # Only advertise addresses that are actually on a LAN. A VPN adapter or a public
    # address would look like a valid choice to the user and then fail on the other
    # machine -- exactly the kind of dead end this printout exists to prevent.
    # ★ 2.46.9：这里用默认（只读缓存）——否则冷启动会在打印横幅前同步跑一次
    #   PowerShell，把 last-run.txt 也一起拖后；面板的地址列表会由后台探测补齐。
    lan_report = disc.lan_report()
    lan_ips = _ordered_lan_ips(node, lan_report)
    skipped = [i["address"] for i in lan_report["interfaces"] if i["kind"] != "private"]
    local_url = "http://127.0.0.1:%d" % port
    lan_urls = ["http://%s:%d" % (ip, port) for ip in lan_ips]
    print("=" * 70)
    print(" 乐桥AUDIO MIXING %s 已启动" % __version__)
    print("=" * 70)
    if lan_urls:
        print("  给『别的电脑/手机』用这个网址（复制到它的浏览器里打开）:")
        for u in lan_urls:
            print("      %s" % u)
        print()
    else:
        print("  ⚠ 没有检测到局域网地址：请先连上 Wi-Fi 或网线，否则别的设备连不进来。")
        print()
    print("  这台电脑自己用这个网址:")
    print("      %s" % local_url)
    print()
    if skipped:
        print("  (已忽略这些非局域网地址: %s)" % "、".join(skipped))
        print()
    print("  节点名称   : %s (%s)" % (node.name, disc.short_id(node.node_id)))
    print("  音频端口   : udp/%d    发现端口: udp/%d" % (node.config.audio_port, node.config.discovery_port))
    print("  配置文件   : %s" % config_path())
    if args.simulate:
        print("  [模拟模式] 不打开真实声卡，使用内置测试音。")
    print()
    print("  下一步: 在页面上「设备与路由」里选择'声音来自'和'播放在'，点添加路由。")
    print("  关闭本窗口即停止服务（或按 Ctrl+C）。")
    print()
    _flush()

    if getattr(args, "open_browser", False):
        # Open the LAN address, not the loopback one: that is the URL the user has to
        # type on the *other* machines, and seeing it in the address bar removes the
        # "is this only local?" confusion. Fall back to loopback if none was found.
        url_to_open = lan_urls[0] if lan_urls else local_url
        try:
            import webbrowser

            webbrowser.open(url_to_open)
        except Exception:
            pass

    # A double-clicked .exe has no console to print into on some systems, so also
    # write a short breadcrumb next to the config for troubleshooting.
    try:
        log_path = config_path().with_name("last-run.txt")
        log_path.write_text(
            "乐桥AUDIO MIXING %s\n启动时间: %s\n给别的设备用: %s\n本机用: %s\n"
            % (
                __version__,
                time.strftime("%Y-%m-%d %H:%M:%S"),
                ", ".join(lan_urls) or "无（没有检测到局域网地址）",
                local_url,
            ),
            encoding="utf-8",
        )
    except OSError:
        pass

    # ★ v2.37：serve 模式（开机自启动走的就是它）补上**托盘**和一行"已启动"日志。
    #   以前它没有任何可见迹象：没有窗口、没有托盘、日志也不写"已启动"，
    #   用户开机后只能得出"没自启动"的结论 —— 实际服务已经在 17800 上应答。
    #   仍然不弹面板（用户要的是后台托盘），双击托盘才打开面板。
    _service_log("已启动 %s（后台常驻，不弹面板）" % local_url)

    def stop_everything() -> None:
        _service_log("从托盘退出")
        if usage_tracker is not None:
            try:
                usage_tracker.stop()
            except Exception:
                pass
        try:
            if overlay is not None:
                overlay.stop()
        except Exception:
            pass
        try:
            ui.stop()
        except Exception as exc:
            _service_log("停止面板失败: %s" % exc)
        try:
            node.stop()
        except Exception as exc:
            _service_log("停止节点失败: %s" % exc)
        try:
            from . import bluetooth as _bt

            _bt.disconnect_all()
        except Exception:
            pass

    # ★ 2.59.14：设置页「卸载」确认后先停服务，卸载器等本进程退出再删文件。
    try:
        ui.api.on_uninstall_exit = stop_everything
        ui.api.on_exit_request = stop_everything
    except Exception:
        pass

    def open_panel() -> None:
        # ★ Q1（2026-11-16）：这里原来直接用 webbrowser 打开面板地址，完全绕开
        #   audiomixing_launcher.open_monitor 的去重。serve 模式（开机自启动就是
        #   这条路径）下，每双击一次托盘就多一个浏览器窗口 —— 正是"窗口无限多开"。
        #   现在优先用启动器那套：已有窗口就提窗，没有才开，跨进程串行。
        opener = None
        try:
            import __main__ as main_module

            opener = getattr(main_module, "open_monitor", None)
        except Exception:
            opener = None
        if not callable(opener):
            try:
                from audiomixing_launcher import open_monitor as opener  # noqa: F811
            except Exception:
                opener = None
        if callable(opener):
            try:
                opener(local_url)
                return
            except Exception as exc:
                _service_log("打开面板失败（启动器路径）: %s" % exc)
        # 最后兜底：也走应用模式 + 去重，绝不直接开一个普通浏览器窗。
        try:
            from . import tray as tray_module

            tray_module.open_url_fallback(local_url)
        except Exception as exc:
            _service_log("打开面板失败: %s" % exc)

    # 有控制台时（开发者在终端里跑）保持原来的 Ctrl+C 形态，不额外加托盘；
    # 发行版（含开机自启 / 双击 exe）一律要托盘 —— 不再用 sys.stdout.isatty() 判断，
    # 因为 GUI 子系统无控制台时它在 Windows 上仍可能返回 True（2026-12-28 实测）。
    if not headless and _serve_uses_tray():
        try:
            from . import tray as tray_module

            def _overlay_on() -> bool:
                return bool(getattr(node.config, "mini_overlay", False))

            def _toggle_overlay() -> None:
                node.config.mini_overlay = not bool(getattr(node.config, "mini_overlay", False))
                if not node.config.mini_overlay:
                    node.config.mini_overlay_interactive = False
                try:
                    node.config.save()
                except Exception as exc:
                    _service_log("保存迷你悬浮窗开关失败: %s" % exc)
                _service_log("迷你悬浮窗: %s" % ("开" if node.config.mini_overlay else "关"))

            def _overlay_move_on() -> bool:
                return bool(getattr(node.config, "mini_overlay_interactive", False))

            def _toggle_overlay_move() -> None:
                want = not bool(getattr(node.config, "mini_overlay_interactive", False))
                node.config.mini_overlay_interactive = want
                if want:
                    node.config.mini_overlay = True
                try:
                    node.config.save()
                except Exception as exc:
                    _service_log("保存浮窗位置调整开关失败: %s" % exc)
                _service_log("迷你悬浮窗位置调整(关闭点击穿透): %s" % ("开" if want else "关"))

            tray_module.set_panel_opener(open_panel)
            if tray_module.Tray(local_url, on_quit=stop_everything,
                                on_toggle_overlay=_toggle_overlay,
                                overlay_enabled=_overlay_on,
                                on_toggle_overlay_move=_toggle_overlay_move,
                                overlay_move_enabled=_overlay_move_on,
                                on_ready=lambda: _service_log("托盘已启动（消息循环运行中）"),
                                log=_service_log).run():
                _service_log("托盘图标已退出，进程结束")
                try:
                    if overlay is not None:
                        overlay.stop()
                except Exception:
                    pass
                return 0
            _service_log("托盘不可用，退化为无界面常驻")
        except Exception as exc:
            _service_log("托盘不可用，退化为无界面常驻: %s" % exc)

    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\n正在停止…")
    finally:
        try:
            if overlay is not None:
                overlay.stop()
        except Exception:
            pass
        ui.stop()
        node.stop()
        # 蓝牙连接握在助手子进程里，进程退掉不会自动挂断 —— 退出前必须显式放掉，
        # 否则"关闭服务后手机声音还在往电脑里送"（用户真机反馈）。
        try:
            from . import bluetooth as _bt

            _bt.disconnect_all()
        except Exception:
            pass
    return 0


# --------------------------------------------------------------------------
# status
# --------------------------------------------------------------------------

def cmd_status(args: argparse.Namespace) -> int:
    cfg = Config.load()
    port = args.web_port or cfg.web_port
    try:
        import urllib.request

        with urllib.request.urlopen("http://127.0.0.1:%d/api/status" % port, timeout=2.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        print("无法连接本机控制台 (端口 %d): %s" % (port, exc))
        print("先运行: audiomixing serve")
        return 1
    if args.json:
        _print(data)
        return 0
    node = data["node"]
    totals = data.get("totals", {})
    print("节点 %s (%s)  运行 %.0f 秒" % (node["name"], node["short_id"], node["uptime_s"]))
    print("  音频端口 %d · 网页 %d" % (node["audio_port"], node["web_port"]))
    print("  发送 %d 路 (%s kbps) · 播放 %d 路 · 接收 %d 路"
          % (totals.get("active_senders", 0), totals.get("sent_kbps", 0), totals.get("active_sinks", 0), totals.get("active_streams", 0)))
    peers = data.get("peers", [])
    print("  设备 %d 台:" % len(peers))
    for p in peers:
        mark = "本机" if p.get("local") else ("在线" if p.get("online") else "离线")
        print("    - %-24s %-15s %s" % (_short(p["name"], 24), p.get("host", ""), mark))
    routes = data.get("routes", [])
    print("  路由 %d 条:" % len(routes))
    for r in routes:
        print("    - %s -> %s  音量 %s %s" % (",".join(r["from"]), ",".join(r["to"]), r["gain"], "(静音)" if r["mute"] else ""))
    if data.get("last_error"):
        print("  最近错误: %s" % data["last_error"])
    return 0


# --------------------------------------------------------------------------
# route
# --------------------------------------------------------------------------

def _post(port: int, path: str, body: dict) -> dict:
    import urllib.request

    req = urllib.request.Request(
        "http://127.0.0.1:%d%s" % (port, path),
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5.0) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _get(port: int, path: str) -> dict:
    import urllib.request

    with urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, path), timeout=5.0) as resp:
        return json.loads(resp.read().decode("utf-8"))


def cmd_route(args: argparse.Namespace) -> int:
    cfg = Config.load()
    port = args.web_port or cfg.web_port
    try:
        if args.action == "list":
            data = _get(port, "/api/routes")
            if args.json:
                _print(data)
            else:
                for r in data["routes"]:
                    print("%-10s %-28s -> %-28s gain=%.2f %s %s"
                          % (r["id"], ",".join(r["from"]), ",".join(r["to"]), r["gain"], r["codec"], "(muted)" if r["mute"] else ""))
                if not data["routes"]:
                    print("（没有路由）")
            return 0
        if args.action == "add":
            if not args.to:
                print("需要 --to（目标设备，可重复）")
                return 2
            body = {
                "route": {
                    "from": args.from_ or ["self"],
                    "to": args.to,
                    "gain": args.gain,
                    "codec": args.codec or cfg.codec,
                    "sink_device": args.sink_device or "",
                    "mute": False,
                }
            }
            data = _post(port, "/api/routes/add", body)
            _print(data)
            return 0
        if args.action == "rm":
            if not args.id:
                print("需要 --id")
                return 2
            _print(_post(port, "/api/routes/delete", {"id": args.id}))
            return 0
        if args.action == "mute":
            _print(_post(port, "/api/routes/update", {"id": args.id, "mute": True}))
            return 0
        if args.action == "unmute":
            _print(_post(port, "/api/routes/update", {"id": args.id, "mute": False}))
            return 0
        if args.action == "gain":
            _print(_post(port, "/api/routes/update", {"id": args.id, "gain": args.gain}))
            return 0
        if args.action == "clear":
            _print(_post(port, "/api/routes", {"routes": []}))
            return 0
    except Exception as exc:
        print("操作失败（控制台在 %d 端口运行吗？）: %s" % (port, exc))
        return 1
    print("未知操作")
    return 2


# --------------------------------------------------------------------------
# peer
# --------------------------------------------------------------------------

def cmd_peer(args: argparse.Namespace) -> int:
    cfg = Config.load()
    if args.action == "list":
        if args.json:
            _print(cfg.manual_peers)
            return 0
        for p in cfg.manual_peers:
            local = disc.is_lan_address(str(p.get("host") or ""))
            print("%-16s discovery=%s audio=%s %s%s" % (p.get("host"), p.get("port", cfg.discovery_port),
                                                        p.get("audio_port", cfg.audio_port), p.get("name", ""),
                                                        "" if local else "   [非局域网地址，会被忽略]"))
        if not cfg.manual_peers:
            print("（没有手动设备）")
        return 0
    if args.action == "add":
        if not args.host:
            print("需要 host")
            return 2
        if not disc.is_lan_address(args.host):
            print("拒绝添加 %s：不是局域网地址（乐桥AUDIO MIXING 不做跨网穿透）。" % args.host)
            return 2
        cfg.manual_peers = [p for p in cfg.manual_peers if p.get("host") != args.host]
        cfg.manual_peers.append({"host": args.host, "port": cfg.discovery_port, "audio_port": cfg.audio_port, "name": args.name or ""})
        cfg.save()
        print("已添加 %s（重启 serve 后生效；也可在网页里立即添加）" % args.host)
        return 0
    if args.action == "rm":
        cfg.manual_peers = [p for p in cfg.manual_peers if p.get("host") != args.host]
        cfg.save()
        print("已删除 %s" % args.host)
        return 0
    return 2


# --------------------------------------------------------------------------
# send / play (one-shot, no daemon)
# --------------------------------------------------------------------------

def cmd_send(args: argparse.Namespace) -> int:
    """Capture this machine's audio and stream it to a remote 乐桥AUDIO MIXING node."""
    if not disc.is_lan_address(args.host) and not args.allow_wan:
        print("拒绝发送到 %s：这不是局域网地址。" % args.host)
        print("乐桥AUDIO MIXING 是局域网内工具（不做穿透/中继）。想强制发送请加 --allow-wan，")
        print("但请确认这是你自己的网络，跨公网传输未加密。")
        return 2
    spec: dict[str, Any] = {"backend": args.backend or audio_base.default_backend_name()}
    if args.file:
        spec = {"backend": "file", "path": args.file, "loop": args.loop}
    else:
        spec["device"] = args.source or "@default"
        spec["loopback"] = not args.microphone
    codec = proto.CODEC_BY_NAME.get(args.codec, proto.CODEC_PCM_S16)
    source = audio_base.open_source(spec)
    session = SenderSession(
        source,
        args.host,
        args.port,
        codec=codec,
        gain=args.gain,
        node_id=Config.load().node_id,
        source_name=source.name,
    )
    if not session.supported:
        print("该机器不支持 %s 编码，改用 pcm_s16" % args.codec)
        session.codec = proto.CODEC_PCM_S16
        from .net.rtpaudio import make_encoder

        session._encoder = make_encoder(proto.CODEC_PCM_S16)
    session.start()
    print("正在发送 %s -> %s:%d (%s)，Ctrl+C 停止" % (source.describe().get("device"), args.host, args.port, proto.CODEC_NAMES[session.codec]))
    try:
        while True:
            time.sleep(1.0)
            st = session.stats()
            print("  已发送 %d 包 / %.1f kbps%s" % (st["packets"], st["kbps"], (" 错误: " + st["error"]) if st["error"] else ""), end="\r")
    except KeyboardInterrupt:
        print("\n停止发送")
    finally:
        session.stop()
    return 0


def cmd_play(args: argparse.Namespace) -> int:
    """Receive 乐桥AUDIO MIXING audio on this machine and play it to a chosen device."""
    import numpy as np  # noqa: F401  (only to fail fast if numpy is missing)

    from .audio.format import CHANNELS, SAMPLE_RATE
    from .net.rtpaudio import Receiver

    node_id = args.node_id or Config.load().node_id
    receiver = Receiver(node_id, args.port)
    spec: dict[str, Any] = {"backend": args.backend or audio_base.default_backend_name()}
    if args.file:
        spec = {"backend": "file", "path": args.file}
    else:
        spec["device"] = args.sink or "@default"
    sink = audio_base.open_sink(spec)
    sink.start()
    receiver.start()
    print("正在接收 udp/%d 并播放到 %s，Ctrl+C 停止" % (args.port, sink.describe().get("device")))
    frames = 480
    prefill = sink.target_frames()
    silence = [0.0] * (frames * CHANNELS)
    filled = 0
    while filled < prefill:
        n = sink.write(silence)
        if n == 0:
            break
        filled += n
    deadline = time.monotonic()
    try:
        while True:
            blocks = receiver.mix_by_route(frames)
            block = blocks.get("")
            if block is None:
                block = silence
            sink.write(list(block))
            deadline += frames / float(SAMPLE_RATE)
            sleep = deadline - time.monotonic()
            if sleep > 0:
                time.sleep(sleep)
            elif sleep < -0.05:
                deadline = time.monotonic()
    except KeyboardInterrupt:
        print("\n停止接收")
    finally:
        receiver.stop()
        sink.stop()
    return 0


# --------------------------------------------------------------------------
# doctor
# --------------------------------------------------------------------------

def cmd_doctor(args: argparse.Namespace) -> int:
    """Full self-test: capture, encode, UDP loopback, jitter buffer, decode, render.

    Runs against a throwaway config directory so it can never leave test ports or
    test routes in the user's %APPDATA% (that happened during development and made
    the control panel listen somewhere unexpected).
    """
    previous_home = _isolate_config()
    try:
        return _doctor_body(args)
    finally:
        _restore_config(previous_home)


def _doctor_body(args: argparse.Namespace) -> int:
    import numpy as np

    from .audio.format import CHANNELS, SAMPLE_RATE, make_tone, measure_frequency, signal_report
    from .net.rtpaudio import Receiver, SenderSession

    failures: list[str] = []
    notes: list[str] = []
    print("乐桥AUDIO MIXING %s 自检" % __version__)
    print("=" * 62)

    # 1. backends ---------------------------------------------------------
    avail = audio_base.available_backends()
    print("1. 音频后端: %s" % ", ".join("%s=%s" % (k, "可用" if v else "不可用") for k, v in avail.items()))
    if not any(v for k, v in avail.items() if k not in ("null", "file")):
        notes.append("没有可用的真实音频后端，只测试数据通路")

    # 2. devices ----------------------------------------------------------
    devices = audio_base.list_all_devices()
    sources = [d for d in devices if d.kind == audio_base.KIND_SOURCE]
    sinks = [d for d in devices if d.kind == audio_base.KIND_SINK]
    print("2. 设备: 可采集 %d 个, 可播放 %d 个" % (len(sources), len(sinks)))
    for d in sources[:6]:
        print("     src  %-9s %s" % (d.kind_detail or d.backend, _short(d.name)))
    for d in sinks[:6]:
        print("     sink %-9s %s" % (d.kind_detail or d.backend, _short(d.name)))

    # 3. protocol ---------------------------------------------------------
    pkt = proto.Packet(type=proto.T_AUDIO, seq=1234, ssrc=0xDEADBEEF & 0x7FFFFFFF, samples=480, ts_ns=proto.now_ns(), payload=b"\x01\x02\x03")
    decoded = proto.decode(pkt.encode())
    if decoded is None or decoded.seq != 1234 or decoded.ssrc != (0xDEADBEEF & 0x7FFFFFFF) or decoded.payload != b"\x01\x02\x03":
        failures.append("报文编解码不一致")
    print("3. 报文: 头 %d 字节, 往返 %s" % (proto.HEADER_SIZE, "OK" if decoded else "失败"))

    # 4. UDP path on the loopback interface --------------------------------
    port = args.port or 47999
    receiver = Receiver("doctor", port)
    receiver.start()
    received_frames = 0

    from .audio.format import CHANNELS, SAMPLE_RATE, Chirp, best_lag, make_tone, signal_report

    class ToneSource:
        """Phase-continuous chirp source; it also remembers how many frames it made
        so the test can predict what the receiver *should* measure."""

        name = "test-chirp"
        sample_rate = SAMPLE_RATE
        channels = CHANNELS

        def __init__(self, blocks: int) -> None:
            self.chirp = Chirp(300.0, 3000.0, seconds=max(0.5, blocks * 0.01))
            self.blocks = blocks
            self.i = 0
            self.eof = False
            self.frames = 0
            self.first_block = None   # reference copy for the latency measurement

        def start(self) -> None:
            pass

        def read(self):
            if self.i >= self.blocks:
                self.eof = True
                return []
            self.i += 1
            block = self.chirp.read(480, CHANNELS)
            if self.first_block is None:
                self.first_block = list(block)
            self.frames += 480
            return block

        def stop(self) -> None:
            pass

    source = ToneSource(150)
    session = SenderSession(
        source,
        "127.0.0.1",
        port,
        codec=proto.CODEC_PCM_S16,
        node_id="doctor-src",
        source_name="chirp",
    )
    session.start()
    # Consume exactly 10 ms of audio every 10 ms, the same way a real sink render
    # thread does; anything else would measure our own test pacing, not the link.
    blocks = []
    frames = 480
    deadline = time.monotonic()
    end = deadline + 1.5
    mix_calls = 0
    slow_calls = 0
    while time.monotonic() < end:
        t_call = time.perf_counter()
        blocks.append(receiver.mix(frames))
        mix_calls += 1
        if time.perf_counter() - t_call > 0.02:
            slow_calls += 1
        deadline += frames / float(SAMPLE_RATE)
        sleep = deadline - time.monotonic()
        if sleep > 0:
            time.sleep(sleep)
        elif sleep < -0.05:
            deadline = time.monotonic()
    if args.debug:
        print("   [debug] mix calls=%d slow(>20ms)=%d expected=150" % (mix_calls, slow_calls))
    session.stop()
    time.sleep(0.1)
    stack = np.concatenate(blocks, axis=0).reshape(-1)
    received_frames = len(stack) // CHANNELS
    report = signal_report(list(stack))
    # The chirp sweeps 300 -> 3000 Hz over `source.frames` frames of audio. A clean
    # path reproduces exactly that shape, so compare the measured rate over the
    # middle 60% against what the sweep should be doing there. The receiver buffers
    # a pre-roll before it starts playing, which shows up as leading silence; the
    # expected value must therefore be taken from where the audio really starts.
    total_audio_s = source.frames / float(SAMPLE_RATE)
    mono_lead = 0
    peak = report["peak"]
    if peak > 0:
        ch = CHANNELS
        flat = np.asarray(stack, dtype=np.float32).reshape(-1, ch)[:, 0]
        idx = np.nonzero(np.abs(flat) > max(1e-4, peak * 0.15))[0]
        if len(idx):
            mono_lead = int(idx[0])
    mid_lo = int(received_frames * 0.2)
    mid_hi = int(received_frames * 0.8)
    avg_s = (mid_lo + mid_hi) / 2.0 / float(SAMPLE_RATE) - mono_lead / float(SAMPLE_RATE)
    expected_mid = 300.0 + (3000.0 - 300.0) * min(1.0, max(0.0, avg_s / max(1e-6, total_audio_s)))
    measured_mid = signal_report(list(stack[mid_lo * CHANNELS : mid_hi * CHANNELS]))["frequency"]

    # End-to-end latency: the receiver pads a pre-roll of silence before playback
    # starts, so the sent block is NOT at offset 0 of the returned stream. Slide the
    # sent reference over the received stream and take the best match; the offset is
    # the real capture-to-playback latency through the whole chain.
    latency_ms = None
    latency_score = 0.0
    if peak > 0 and source.first_block:
        sent_ref = np.asarray(source.first_block, dtype=np.float64)[::CHANNELS]
        recv_mono = np.asarray(stack, dtype=np.float64).reshape(-1, CHANNELS)[:, 0]
        window = recv_mono[: min(len(recv_mono), SAMPLE_RATE)]  # search the first second
        if len(window) > len(sent_ref) + 16 and float(np.sum(sent_ref * sent_ref)) > 0:
            corr = np.correlate(window, sent_ref, mode="valid")
            power = np.convolve(window * window, np.ones(len(sent_ref)), mode="valid")
            denom = np.sqrt(power) * np.sqrt(float(np.sum(sent_ref * sent_ref)))
            with np.errstate(divide="ignore", invalid="ignore"):
                ncc = np.where(denom > 0, corr / denom, 0.0)
            if ncc.size:
                best = int(np.argmax(ncc))
                latency_score = float(ncc[best])
                if latency_score > 0.5:
                    latency_ms = best / float(SAMPLE_RATE) * 1000.0
    if args.debug and latency_ms is None:
        print("   [debug] 延迟相关失败: lead=%s score=%.2f" % (mono_lead, latency_score))

    print(
        "4. UDP 数据通路: 收到 %d 帧, peak=%.3f, 中段 %.0f Hz (应为 %.0f Hz), 全程 %.0f Hz%s"
        % (
            received_frames,
            report["peak"],
            measured_mid,
            expected_mid,
            report["frequency"],
            "" if latency_ms is None else ", 端到端延迟 %.0f ms" % latency_ms,
        )
    )
    if args.debug:
        win = SAMPLE_RATE // 10 * CHANNELS
        env = [float(np.sqrt(np.mean(stack[w : w + win] ** 2))) for w in range(0, max(0, len(stack) - win), win)]
        print("   [debug] per-100ms rms: %s" % " ".join("%.2f" % v for v in env[:20]))
        print("   [debug] receiver buffers: %s" % {"%08x" % k: v.stats() for k, v in receiver.buffers.items()})
        print("   [debug] mix calls=%d slow(>20ms)=%d expected=150" % (mix_calls, slow_calls))
    if received_frames < 24000:
        failures.append("UDP 通路收包不足（%d 帧）" % received_frames)
    if report["peak"] < 0.05:
        failures.append("UDP 通路没有可听音频（peak=%.3f）" % report["peak"])
    elif abs(measured_mid - expected_mid) > 0.06 * expected_mid:
        failures.append("UDP 通路频率不符: %.1f Hz (期望 %.1f Hz)" % (measured_mid, expected_mid))
    receiver.stop()

    # 5. jitter buffer ----------------------------------------------------
    buf = JitterBuffer()
    t0 = proto.now_ns()
    for i in range(10):
        buf.write(make_tone(440.0, 480, 0.3, CHANNELS), t0 + i * 10_000_000, 0.0)
    stats = buf.stats()
    print("5. 抖动缓冲: 写入 %d 帧, 目标 %.0f ms, 深度 %.0f ms" % (stats["written"], stats["target_ms"], stats["depth_ms"]))
    if stats["written"] != 4800:
        failures.append("抖动缓冲写入量错误: %d" % stats["written"])

    # 6. real capture -> real playback (only if hardware exists) -----------
    if avail.get("wasapi") and sources and sinks:
        from .audio.capture import CaptureHub

        hub = CaptureHub()
        reader = None
        sink = None
        try:
            reader = hub.reader({"backend": "wasapi", "device": "@default", "loopback": True})
            sink_spec = {"backend": "wasapi", "device": "@default"}
            sink = audio_base.open_sink(sink_spec)
            sink.start()
            collected = []
            t_end = time.monotonic() + 1.0
            # Play a tone while recording loopback, so we prove the capture path.
            tone = make_tone(880.0, 480, 0.3, CHANNELS)
            while time.monotonic() < t_end:
                block = reader.read()
                if block:
                    sink.write(tone)
                    collected.extend(block)
            rep = signal_report(collected)
            print("6. 真机回路测试: 采集 %d 帧, peak=%.3f, rms=%.4f"
                  % (rep["frames"], rep["peak"], rep["rms"]))
            if rep["rms"] < 0.005:
                notes.append("系统声音采集到的是静音（这台机器当前没有在播放声音？）")
        except Exception as exc:
            # ★ 2.46.25：默认输出/采集设备可能正处于不可用状态（蓝牙耳机断开但仍是
            #   系统默认端点、驱动模块暂时卸载等）。那是**环境**问题，不是数据通路坏了，
            #   前面 1-5 步已经证明编解码与 UDP 通路正常；这里只记一条注意，不判失败。
            notes.append("真机回路测试没做成：%s（不影响前面 1-5 步的数据通路结论）" % exc)
            print("6. 真机回路测试: 跳过（%s）" % exc)
        finally:
            try:
                if reader is not None:
                    reader.stop()
            except Exception:
                pass
            try:
                hub.stop_all()
            except Exception:
                pass
            try:
                if sink is not None:
                    sink.stop()
            except Exception:
                pass
    else:
        print("6. 真机回路测试: 跳过（没有真实音频后端）")

    print("=" * 62)
    for n in notes:
        print("注意: %s" % n)
    if failures:
        for f in failures:
            print("失败: %s" % f)
        return 1
    print("自检通过。")
    return 0


# --------------------------------------------------------------------------
# argument parsing
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="audiomixing", description="把多台设备的声音投射到指定的音响设备（局域网）")
    p.add_argument("--version", action="version", version="audiomixing %s" % __version__)
    sub = p.add_subparsers(dest="cmd")

    d = sub.add_parser("devices", help="列出本机可采集/可播放的音频设备")
    d.add_argument("--json", action="store_true")
    d.set_defaults(func=cmd_devices)

    net = sub.add_parser("net", help="查看本机的局域网接口（确认哪些地址可以互投）")
    net.add_argument("--json", action="store_true")
    net.set_defaults(func=cmd_net)

    s = sub.add_parser("serve", help="启动节点与控制台（推荐）")
    s.add_argument("--name", help="设备显示名")
    s.add_argument("--host", default="", help="控制台监听地址（默认 0.0.0.0；--headless 默认 127.0.0.1）")
    s.add_argument("--headless", action="store_true",
                   help="无界面模式：不建窗口/托盘/悬浮窗，仅提供引擎与 /api/v1")
    s.add_argument("--skin", default="", metavar="NAME",
                   help="启动时启用指定换肤/自定义 UI（用户配置目录 skins/<NAME>）")
    s.add_argument("--no-skin", action="store_true", help="禁用全部第三方皮肤（安全模式）")
    s.add_argument("--api-admin", action="store_true",
                   help="允许本机调用 /api/v1 高危接口（防火墙/更新/卸载）")
    s.add_argument("--web-port", type=int, default=0)
    s.add_argument("--audio-port", type=int, default=0)
    s.add_argument("--discovery-port", type=int, default=0)
    s.add_argument("--source-device", default="", help="默认采集设备（含 loopback 的系统声音）")
    s.add_argument("--sink-device", default="", help="默认播放设备")
    s.add_argument("--codec", choices=["pcm_s16", "pcm_f32", "opus"], default="")
    s.add_argument("--simulate", action="store_true", help="不打开真实声卡，用内置测试音")
    s.add_argument("--open-browser", action="store_true", help="启动后自动打开浏览器")
    s.set_defaults(func=cmd_serve)

    st = sub.add_parser("status", help="查看正在运行的节点")
    st.add_argument("--web-port", type=int, default=0)
    st.add_argument("--json", action="store_true")
    st.set_defaults(func=cmd_status)

    r = sub.add_parser("route", help="管理路由表")
    r.add_argument("action", choices=["list", "add", "rm", "mute", "unmute", "gain", "clear"])
    r.add_argument("--from", dest="from_", action="append", help="源设备（可重复，默认 self）")
    r.add_argument("--to", action="append", help="目标设备（可重复）")
    r.add_argument("--id", help="路由 id")
    r.add_argument("--gain", type=float, default=1.0)
    r.add_argument("--sink-device", default="")
    r.add_argument("--codec", default="")
    r.add_argument("--web-port", type=int, default=0)
    r.add_argument("--json", action="store_true")
    r.set_defaults(func=cmd_route)

    pe = sub.add_parser("peer", help="手动管理设备（组播不可用时）")
    pe.add_argument("action", choices=["list", "add", "rm"])
    pe.add_argument("host", nargs="?", default="")
    pe.add_argument("--name", default="")
    pe.add_argument("--json", action="store_true")
    pe.set_defaults(func=cmd_peer)

    se = sub.add_parser("send", help="把本机声音直接发给某台设备（不用守护进程）")
    se.add_argument("host")
    se.add_argument("--port", type=int, default=proto.PORT_AUDIO)
    se.add_argument("--source", default="@default")
    se.add_argument("--microphone", action="store_true", help="采集麦克风而不是系统声音")
    se.add_argument("--file", help="改为发送 WAV 文件")
    se.add_argument("--loop", action="store_true")
    se.add_argument("--codec", default="pcm_s16", choices=list(proto.CODEC_BY_NAME))
    se.add_argument("--gain", type=float, default=1.0)
    se.add_argument("--backend", default="")
    se.add_argument("--allow-wan", action="store_true", help="允许发送到非局域网地址（默认拒绝）")
    se.set_defaults(func=cmd_send)

    pl = sub.add_parser("play", help="接收音频并播放到指定设备")
    pl.add_argument("--port", type=int, default=proto.PORT_AUDIO)
    pl.add_argument("--sink", default="@default")
    pl.add_argument("--file", help="改为写入 WAV 文件")
    pl.add_argument("--node-id", default="")
    pl.add_argument("--backend", default="")
    pl.set_defaults(func=cmd_play)

    doc = sub.add_parser("doctor", help="端到端自检")
    doc.add_argument("--port", type=int, default=0)
    doc.add_argument("--debug", action="store_true", help="打印每一步的原始测量数据")
    doc.set_defaults(func=cmd_doctor)

    nc = sub.add_parser("netcheck", help="诊断手机/别的电脑连不上的原因（输出可复制粘贴）")
    nc.add_argument("--web-port", type=int, default=0)
    nc.set_defaults(func=cmd_netcheck)
    return p


def _use_utf8_output() -> None:
    """Make Chinese output safe regardless of the console code page.

    A packaged exe inherits whatever code page the user's console has (often GBK on
    Chinese Windows, sometimes cp437). Reconfiguring the std streams to UTF-8 with
    replacement avoids both mojibake and the classic UnicodeEncodeError crash when a
    log line contains a character the code page cannot represent.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def _flush() -> None:
    """Flush stdout so a double-clicked exe shows its banner immediately.

    When stdout is redirected (or when the exe is launched by Explorer), Python
    switches to block buffering: without this the user stares at an empty window and
    assumes the program is broken.
    """
    try:
        sys.stdout.flush()
    except (ValueError, OSError):
        pass


def main(argv: list[str] | None = None) -> int:
    _use_utf8_output()
    argv = list(sys.argv[1:] if argv is None else argv)
    # Double-clicked executable with no arguments: behave like a normal desktop app.
    # A console window opens, the node starts, and the control panel appears in the
    # browser. This is the entry point a non-technical user should ever need.
    if not argv and getattr(sys, "frozen", False):
        argv = ["serve", "--open-browser"]
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # a packaged exe must not vanish without a trace
        print("\n[乐桥AUDIO MIXING] 出错了: %s: %s" % (type(exc).__name__, exc))
        import traceback

        traceback.print_exc()
        if getattr(sys, "frozen", False):
            print("\n这个窗口不会自动关闭，方便你看清错误。按回车退出。")
            try:
                input()
            except EOFError:
                pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
