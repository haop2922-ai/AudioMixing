"""诊断页 HTML 生成（原 audiomixing/webui.py 的 render_diagnose_html，旧入口继续转发）。"""

from __future__ import annotations

import html as _html
from typing import Any


def render_diagnose_html(data: dict[str, Any]) -> str:
    """把 /api/diagnose 的纯文本报告渲染成清晰的分区诊断面板（原始文本折叠保留）。

    ★ 2026-12-19 第二轮：用户反馈「诊断还是有点丑」。上一版只是把原文一行行塞进卡片，
    长段落 / 状态行 / 端点列表全挤在一起，告警还经常误标。这一版按内容类型真正结构化：
      · 顶部概览：健康结论 + 统计 + 元信息 chips + 分区快速跳转；
      · 蓝牙段：每台设备一张独立状态卡（状态胶囊、布尔事实、端点标签、提示）；
      · 快速上手：带编号的步骤卡；网络自检：带状态点的清单；
      · 通用段：键值对两列排版、提示/告警行单独样式、空状态简洁呈现、日志等宽区；
      · 原始文本仍完整保留在下方折叠区，复制 / 下载诊断包行为不变。
    """
    import re

    text = str(data.get("text") or "")
    lines = text.splitlines()
    meta_lines: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    cur_title = ""
    cur_lines: list[str] = []
    for raw in lines:
        s = raw.strip()
        if s.startswith("=====") and s.endswith("=====") and len(s) > 10:
            if cur_title:
                sections.append((cur_title, cur_lines))
            elif cur_lines:
                meta_lines.extend(cur_lines)
            cur_title = s.strip("=").strip()
            cur_lines = []
        else:
            cur_lines.append(raw)
    if cur_title:
        sections.append((cur_title, cur_lines))
    elif cur_lines:
        meta_lines.extend(cur_lines)

    def esc(v: Any) -> str:
        return _html.escape(str(v if v is not None else ""))

    meta: dict[str, str] = {}
    extra_meta: list[str] = []
    for line in meta_lines:
        stripped = line.strip()
        if not stripped:
            continue
        matched = False
        for key in ("生成时间", "系统", "程序", "版本"):
            if stripped.startswith(key + " "):
                meta.setdefault(key, stripped[len(key):].strip())
                matched = True
                break
        if matched or stripped.startswith("乐桥AUDIO MIXING"):
            continue
        extra_meta.append(stripped)

    # ★ 2026-12-19 第三轮：用户现场「后面出现了一个报错，但上面全是显示正常」——
    #   上一版只认 [失败]/★ 等少数前缀，漏掉了网络自检的「[不通过] 入站规则：当前程序未放行」、
    #   各段里的「打开失败：…」以及日志里的 `maintenance error: …`。这里统一识别中英文报错，
    #   同时排除「错误=无 / 失败 0 次 / no errors」这类正常计数，避免误标。
    NEG_OK = re.compile(
        r"(?:错误|失败|异常)\s*[=:：]?\s*(?:无|0(?:\s*(?:次|个|条))?|否|none|false)"
        r"|(?:无|没有|0\s*(?:个|次|条)?)\s*(?:失败|错误|异常)"
        r"|\b(?:no|0|zero)\s+(?:errors?|failures?)\b", re.I)
    ERR_RE = re.compile(
        r"(?:失败|出错|错误|异常|不通过|未放行|未找到|不可用|冲突|断了|超时|拒绝|崩溃"
        r"|traceback|exception|\berror\b|\bfailed?\b|\bfailure\b)", re.I)
    WARN_RE = re.compile(r"(?:★|已知问题|不可用|未找到|冲突|断了|超时|拒绝)")

    def line_kind(s: str) -> str:
        st = str(s or "").strip()
        if not st:
            return ""
        if st.startswith(("[通过]", "已核对", "✔")) or st == "通过":
            return "ok"
        if st.startswith(("[不通过]", "不通过", "[失败]", "失败", "错误")):
            return "err"
        if st.startswith("引擎 last_error") and not re.search(r"[:：]\s*(None|无)?\s*$", st):
            return "err"
        if "★" in st or "已知问题" in st:
            return "warn"
        if not NEG_OK.search(st):
            if ERR_RE.search(st):
                return "err" if re.search(
                    r"(?:失败|出错|错误|不通过|未放行|异常|traceback|exception|\berror\b|\bfailed?\b)",
                    st, re.I) else "warn"
            if WARN_RE.search(st):
                return "warn"
        return ""

    # ── 分区专用渲染 ─────────────────────────────────────────────────────────
    def render_bluetooth(body_lines: list[str]) -> str:
        blocks: list[list[Any]] = []
        stray: list[str] = []
        for raw in body_lines:
            if not raw.strip():
                continue
            indent = len(raw) - len(raw.lstrip(" "))
            if "｜" in raw and indent == 0:
                blocks.append([raw.strip(), []])
            elif blocks:
                blocks[-1][1].append(raw.strip())
            else:
                stray.append(raw.strip())
        if not blocks:
            return render_generic(body_lines)

        def endpoint_tags(rest: str) -> str:
            items = [x.strip() for x in rest.split("；") if x.strip()]
            out = []
            for x in items:
                on = bool(re.search(r"state=1(?![0-9])", x)) or "（active）" in x
                out.append('<span class="tag%s">%s</span>' % (" tag-on" if on else "", esc(x)))
            return '<div class="taglist">%s</div>' % "".join(out)

        cards = []
        for head, details in blocks:
            cols = [c.strip() for c in head.split("｜") if c.strip()]
            status = cols[0] if cols else ""
            name = cols[1] if len(cols) > 1 else ""
            facts: list[str] = []
            state_code = ""
            for col in cols[2:]:
                m = re.match(r"^([^=]+)=(.+)$", col)
                if not m:
                    facts.append('<span class="fact">%s</span>' % esc(col))
                    continue
                key, val = m.group(1).strip(), m.group(2).strip()
                if key.lower() == "state":
                    state_code = '<code class="bt-state">%s</code>' % esc(col)
                    continue
                on = str(val).lower() in ("true", "1", "yes", "是", "active")
                facts.append('<span class="fact %s"><i></i>%s</span>'
                             % ("on" if on else "off", esc(key)))
            if any(x in status for x in ("正在接收", "已连接", "正在发送")):
                tone = "ok"
            elif any(x in status for x in ("已打开", "等待", "只连了通话", "接通")):
                tone = "warn"
            elif "未连接" in status:
                tone = "muted"
            else:
                tone = "info"
            detail_html: list[str] = []
            for d in details:
                if "：" in d and (d.startswith("MMDevice 端点") or d.startswith("本机所有 A2DP/SNK 端点")):
                    label, rest = d.split("：", 1)
                    rest = rest.strip()
                    if rest.startswith("没找到"):
                        detail_html.append('<div class="bt-row"><span class="mk">%s</span>'
                                           '<span class="muted">%s</span></div>'
                                           % (esc(label), esc(rest)))
                    else:
                        detail_html.append('<div class="bt-row"><span class="mk">%s</span>%s</div>'
                                           % (esc(label), endpoint_tags(rest)))
                elif d.startswith("蓝牙「打开」："):
                    val = d.split("：", 1)[1].strip()
                    on = val.startswith("是")
                    detail_html.append('<div class="bt-row"><span class="mk">蓝牙「打开」</span>'
                                       '<span class="fact %s"><i></i>%s</span></div>'
                                       % ("on" if on else "off", esc("是" if on else "否")))
                elif d.startswith("听不到声音时："):
                    detail_html.append('<div class="bt-hint">%s</div>' % esc(d))
                else:
                    detail_html.append('<div class="bt-line">%s</div>' % esc(d))
            cards.append(
                '<div class="bt-card tone-%s">'
                '<div class="bt-head"><span class="bt-dot"></span>'
                '<span class="bt-name">%s</span>'
                '<span class="bt-status %s">%s</span>%s</div>'
                '%s%s</div>'
                % (tone, esc(name or "未知蓝牙设备"), tone, esc(status),
                   (" " + state_code) if state_code else "",
                   ('<div class="bt-facts">%s</div>' % "".join(facts)) if facts else "",
                   "".join(detail_html)))
        if stray:
            cards.append('<div class="bt-stray">%s</div>'
                         % "".join('<div class="p">%s</div>' % esc(x) for x in stray))
        return '<div class="bt-list">%s</div>' % "".join(cards)

    def render_steps(body_lines: list[str]) -> str:
        steps: list[dict[str, Any]] = []
        stray: list[str] = []
        for raw in body_lines:
            s = raw.strip()
            if not s:
                continue
            m = re.match(r"^第\s*(\d+)\s*步\s*(.*?)\s*→\s*(.*)$", s)
            if m:
                steps.append({"num": m.group(1), "title": m.group(2).strip(),
                              "text": m.group(3).strip(), "details": []})
                continue
            indent = len(raw) - len(raw.lstrip(" "))
            if steps and (indent >= 2 or not re.match(r"^第\s*\d+\s*步", s)):
                steps[-1]["details"].append(s)
            else:
                stray.append(s)
        if not steps:
            return render_generic(body_lines)
        out = []
        for st in steps:
            txt = st["text"]
            if any(k in txt for k in ("还没", "看不到", "听不到", "失败", "未开始")):
                tone = "warn"
            elif any(k in txt for k in ("正常", "成功", "可以", "已")):
                tone = "ok"
            else:
                tone = "info"
            det = "".join('<div class="step-d">%s</div>' % esc(d) for d in st["details"])
            out.append(
                '<div class="step tone-%s"><div class="step-n">%s</div>'
                '<div class="step-b"><div class="step-t">%s</div>'
                '<div class="step-x">%s</div>%s</div></div>'
                % (tone, esc(st["num"]), esc(st["title"]), esc(txt), det))
        if stray:
            out.append('<div class="p">%s</div>' % "<br>".join(esc(x) for x in stray))
        return '<div class="steps">%s</div>' % "".join(out)

    def render_checks(body_lines: list[str]) -> str:
        rows: list[str] = []
        stray: list[str] = []
        for raw in body_lines:
            s = raw.strip()
            if not s:
                continue
            m = re.match(r"^\[([^\]]+)\]\s*(.*)$", s)
            if not m:
                stray.append(s)
                continue
            tag = m.group(1).strip()
            rest = m.group(2).strip()
            if tag in ("通过", "OK", "正常"):
                tone, show = "ok", tag
            elif any(k in tag for k in ("失败", "错误", "不通过")):
                tone, show = "err", tag
            else:
                tone, show = "warn", ("提示" if tag in ("?", "？") else tag)
            if "：" in rest:
                k, v = rest.split("：", 1)
                body = '<span class="ck">%s</span><span class="cv">%s</span>' % (esc(k), esc(v))
            else:
                body = esc(rest)
            rows.append('<div class="check-row %s"><span class="check-dot"></span>'
                        '<span class="check-tag">%s</span><span class="check-body">%s</span></div>'
                        % (tone, esc(show), body))
        if not rows:
            return render_generic(body_lines)
        extra = "".join('<div class="p">%s</div>' % esc(x) for x in stray)
        return '<div class="checks">%s</div>%s' % ("".join(rows), extra)

    def render_logs(body_lines: list[str]) -> str:
        rows = []
        for raw in body_lines:
            s = raw.rstrip()
            if not s.strip():
                continue
            k = line_kind(s)
            rows.append('<div class="logline%s">%s</div>'
                        % ((" " + k) if k else "", esc(s)))
        if not rows:
            return '<div class="empty-state"><div>暂无日志</div></div>'
        return '<div class="logbox">%s</div>' % "".join(rows)

    PROSE_KEYS = {"说明", "处置", "本工具兜底", "跨终端无声", "听不到声音时",
                  "已知问题", "这是", "如果", "但", "但是", "所以", "或者",
                  "当前", "一个", "任何", "最近", "第"}

    def kv_split(s: str) -> tuple[str, str] | None:
        m = re.match(r"^([^：:]{1,18})[：:]\s*(.+)$", s)
        if m:
            key = m.group(1).strip()
            val = m.group(2).strip()
            if key and key not in PROSE_KEYS and not any(ch in key for ch in "。，；,."):
                return key, val
        m = re.match(r"^(\S{1,10})\s+(.+)$", s)
        if m:
            key, val = m.group(1), m.group(2).strip()
            if (key not in PROSE_KEYS
                    and not any(ch in key for ch in "。，；,.:：!！?？｜")
                    and re.match(r"^[\w\u4e00-\u9fff./()（）-]+$", key)
                    and val and not val.startswith(("=", "→"))):
                return key, val
        return None

    def render_generic(body_lines: list[str]) -> str:
        nonempty = [ln.strip() for ln in body_lines if ln.strip()]
        empty_markers = ("没有", "没有任何", "一个都没有", "当前没有任何",
                         "引擎没有给出", "未连接")
        if (nonempty and len(nonempty) <= 2
                and all(any(mk in x for mk in empty_markers) for x in nonempty)):
            return '<div class="empty-state"><div>%s</div></div>' % "<br>".join(
                esc(x) for x in nonempty)
        items: list[str] = []
        i = 0
        total = len(body_lines)
        while i < total:
            raw = body_lines[i]
            s = raw.strip()
            if not s:
                i += 1
                continue
            indent = len(raw) - len(raw.lstrip(" "))
            if indent >= 2:
                group = []
                while i < total:
                    cur = body_lines[i]
                    if not cur.strip():
                        break
                    if (len(cur) - len(cur.lstrip(" "))) < 2:
                        break
                    group.append(cur.strip())
                    i += 1
                items.append('<div class="subnote">%s</div>'
                             % "".join('<div class="subl">%s</div>' % esc(x) for x in group))
                continue
            kind = line_kind(s)
            src = re.match(r"^\[([^\]]+)\]\s*(.+)$", s)
            if src and src.group(1) not in ("通过", "?", "？", "失败", "警告"):
                items.append('<div class="src-row"><span class="src-tag">%s</span>'
                             '<span class="src-body">%s</span></div>'
                             % (esc(src.group(1)), esc(src.group(2))))
            elif s.startswith(("{", "[")):
                items.append('<pre class="mini-code">%s</pre>' % esc(s))
            elif kind == "err":
                items.append('<div class="callout err">%s</div>' % esc(s))
            elif kind == "warn":
                items.append('<div class="callout warn">%s</div>' % esc(s))
            else:
                kv = kv_split(s)
                if kv:
                    items.append('<div class="kvrow"><div class="k">%s</div>'
                                 '<div class="v">%s</div></div>'
                                 % (esc(kv[0]), esc(kv[1])))
                else:
                    items.append('<div class="p">%s</div>' % esc(s))
            i += 1
        return "".join(items) or '<div class="empty-state"><div>（空）</div></div>'

    def render_body(title: str, body_lines: list[str]) -> str:
        if "蓝牙" in title:
            return render_bluetooth(body_lines)
        if "快速上手" in title:
            return render_steps(body_lines)
        if "网络自检" in title:
            return render_checks(body_lines)
        if "最近日志" in title:
            return render_logs(body_lines)
        return render_generic(body_lines)

    ICON_PATHS = {
        "cpu": '<rect x="4" y="4" width="8" height="8" rx="1.5"/>'
               '<path d="M6 1v3M10 1v3M6 12v3M10 12v3M1 6h3M1 10h3M12 6h3M12 10h3"/>',
        "host": '<rect x="1.5" y="2.5" width="13" height="9" rx="1.8"/>'
                '<path d="M5 14h6M8 11.5V14"/>',
        "phone": '<rect x="4.5" y="1.5" width="7" height="13" rx="2"/>'
                 '<path d="M7 12.5h2"/>',
        "wave": '<path d="M1 8h2l1.5-4 2.5 8 2-6 1.5 4 1.5-2h2"/>',
        "route": '<circle cx="3.5" cy="4" r="1.7"/><circle cx="12.5" cy="12" r="1.7"/>'
                 '<path d="M5.2 4H9a2 2 0 0 1 2 2v4.3"/>',
        "globe": '<circle cx="8" cy="8" r="6"/>'
                 '<path d="M2 8h12M8 2c2.2 1.8 2.2 10.2 0 12-2.2-1.8-2.2-10.2 0-12z"/>',
        "log": '<path d="M3 4h10M3 8h10M3 12h7"/>',
        "doc": '<path d="M4 1.8h5l3 3V14H4z"/><path d="M9 1.8V5h3M6 8h4M6 11h4"/>',
        "check": '<path d="M3 8.5l3.2 3.2L13 4.8"/>',
    }

    def section_icon(title: str) -> str:
        if "进程" in title or "适配" in title or "CPU" in title:
            key = "cpu"
        elif "本机" in title:
            key = "host"
        elif "对端" in title:
            key = "phone"
        elif "控制面" in title or "频道" in title or "音源" in title:
            key = "wave"
        elif "路由" in title or "发送端" in title or "接收端" in title or "播放端" in title:
            key = "route"
        elif "蓝牙" in title or "声音来源" in title:
            key = "wave"
        elif "网络" in title:
            key = "globe"
        elif "日志" in title:
            key = "log"
        elif "快速上手" in title:
            key = "check"
        else:
            key = "doc"
        return ('<svg viewBox="0 0 16 16" width="15" height="15" fill="none" '
                'stroke="currentColor" stroke-width="1.5" stroke-linecap="round" '
                'stroke-linejoin="round" aria-hidden="true">%s</svg>' % ICON_PATHS[key])

    def fix_action(title: str, body_lines: list[str], sec_warn: int) -> dict[str, str] | None:
        """★ 2026-12-19：异常分区里条件允许的项，给出「一键修复」动作。

        只接真实存在、且只做安全动作的接口：
          · 网络自检未放行 → /api/firewall（清理旧规则 + 当前程序放行，会弹管理员确认）；
          · 播放端/音源出错 → /api/audio/recover（重开所有播放端，等同 Windows 里切一次输出）。
        其余异常（日志报错、设备缺失等）不做假修复，返回 None。
        """
        if not sec_warn:
            return None
        joined = "\n".join(body_lines)
        # ★ 2.54.31：旧判据只要「网络自检」里任意一行含 "入站规则" 就冒出一键修复（哪怕入站规则是通过、
        #   异常其实是代理/hosts/DNS 或程序路径）→ 点了放行防火墙当然修不好，用户看到的就是「无法一键修复」。
        # ★ 2.54.32：只认“确实未放行”的失败摘要；「防火墙规则查询失败」（查询本身出错，不是规则缺失）
        #   不能给放行按钮，否则点了也修不好查询故障。
        firewall_failed = any(
            any(k in ln for k in ("当前程序未放行", "规则已被禁用", "没有覆盖当前网络类型",
                                  "只放行了", "没有任何和本程序有关的入站规则"))
            for ln in body_lines)
        if "网络自检" in title and firewall_failed:
            return {"kind": "firewall", "label": "一键修复",
                    "hint": "清理旧版本防火墙规则，并为当前程序重建 TCP/UDP 放行（会弹管理员确认）"}
        if (any(k in title for k in ("播放端", "本机声音来源", "音源状态", "接收端"))
                and any(k in joined for k in ("打开失败", "自动重开", "出错", "失败", "错误",
                                              "不可用", "未找到"))):
            return {"kind": "recover", "label": "一键修复",
                    "hint": "重开所有播放端（等同在 Windows 声音里切换一次输出）"}
        return None

    # ── 汇总与卡片 ───────────────────────────────────────────────────────────
    all_bodies = [body for _title, body in sections]
    warn_total = sum(1 for body in all_bodies for ln in body if line_kind(ln) in ("warn", "err"))
    warn_total += sum(1 for ln in extra_meta if line_kind(ln) in ("warn", "err"))
    ok_total = sum(1 for body in all_bodies for ln in body if line_kind(ln) == "ok")

    cards: list[str] = []
    toc: list[str] = []
    for idx, (title, body_lines) in enumerate(sections):
        body_html = render_body(title, body_lines)
        sec_warn = sum(1 for ln in body_lines if line_kind(ln) in ("warn", "err"))
        long_lines = sum(1 for ln in body_lines if len(ln.strip()) > 120)
        wide = (any(k in title for k in ("蓝牙", "快速上手", "最近日志", "发送端判定依据"))
                or len(body_lines) > 18 or long_lines >= 3)
        badge = ('<span class="cnt">%d 项需注意</span>' % sec_warn) if sec_warn else ""
        sec_fix = fix_action(title, body_lines, sec_warn)
        fix_btn = ('<button type="button" class="fix-btn" onclick="runFix(\'%s\', this)" '
                   'title="%s">%s</button>'
                   % (esc(sec_fix["kind"]), esc(sec_fix["hint"]), esc(sec_fix["label"]))) if sec_fix else ""
        cards.append(
            '<section class="sec%s%s" id="sec-%d">'
            '<div class="sec-h"><span class="sec-ico">%s</span>'
            '<span class="sec-t">%s</span>%s%s</div>'
            '<div class="sec-b">%s</div></section>'
            % (" wide" if wide else "", " tone-warn" if sec_warn else "",
               idx, section_icon(title), esc(title), fix_btn, badge, body_html))
        short = title.split("（")[0].strip()
        if len(short) > 14:
            short = short[:14] + "…"
        # ★ 2.59.4（用户）：顶部小按键收在「诊断」展开区下面；有可修复动作的异常按钮旁跟一颗「一键修复」。
        # ★ 2.59.7（用户）：单击即跳转；不再双击隐藏/变淡。
        toc_tip = (("此分区有异常 · " if sec_warn else "") + "单击：跳转到本分区")
        toc.append('<button type="button" class="toc-btn%s" data-target="sec-%d" '
                   'title="%s">%s</button>'
                   % (" abn" if sec_warn else "", idx, esc(toc_tip), esc(short)))
        if sec_fix:
            toc.append('<button type="button" class="toc-fix" onclick="runFix(\'%s\', this)" '
                       'title="%s">%s</button>'
                       % (esc(sec_fix["kind"]), esc(sec_fix["hint"]), esc(sec_fix["label"])))

    chips = []
    for key in ("版本", "系统", "生成时间", "程序"):
        if meta.get(key):
            chips.append('<div class="chip" title="%s"><span class="ck">%s</span>'
                         '<span class="cv">%s</span></div>'
                         % (esc(meta[key]), key, esc(meta[key])))
    banners = []
    for line in extra_meta:
        cls = "banner warn" if line_kind(line) in ("warn", "err") or "更新" in line else "banner"
        banners.append('<div class="%s">%s</div>' % (cls, esc(line)))

    healthy = warn_total == 0
    sum_title = "未发现明显异常" if healthy else "发现 %d 项需要注意" % warn_total
    sum_sub = ("各分区状态正常；点分区小标题可跳转到对应分区。"
               if healthy else
               "异常分区在小标题上标黄；可修复项旁有「一键修复」；点小标题可跳转到对应分区。")
    summary = (
        '<div class="sum-card %s">'
        '<div class="sum-main"><div class="sum-ico">%s</div>'
        '<div><div class="sum-t">%s</div><div class="sum-s">%s</div></div></div>'
        '<div class="sum-stats">'
        '<div class="stat"><b>%d</b><span>检查分区</span></div>'
        '<div class="stat %s"><b>%d</b><span>需注意</span></div>'
        '<div class="stat ok"><b>%d</b><span>已通过</span></div>'
        '</div></div>'
        % ("tone-warn" if not healthy else "tone-ok",
           "!" if not healthy else "✓", esc(sum_title), esc(sum_sub),
           len(sections), "warn" if warn_total else "", warn_total, ok_total))

    css = r"""
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;background:var(--bg,#070b12);color:var(--fg,#eaf1fb);
  font:13px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei UI","Microsoft YaHei",system-ui,sans-serif;
  -webkit-font-smoothing:antialiased}
a{color:inherit}
.wrap{max-width:1440px;margin:0 auto;padding:20px 24px 36px}
.top{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin-bottom:14px}
.brand{display:flex;align-items:center;gap:11px;min-width:210px}
.logo{width:38px;height:38px;border-radius:12px;display:grid;place-items:center;font-weight:800;font-size:17px;
  color:var(--on-acc,#04121f);background:linear-gradient(140deg,var(--acc,#38bdf8),var(--acc2,#6366f1));
  box-shadow:0 8px 22px rgba(var(--acc-rgb,56,189,248),.30);flex:0 0 auto}
.h1{font-size:17px;font-weight:750;letter-spacing:.2px;line-height:1.25}
.sub2{font-size:11.5px;color:var(--dim,#8ea0b8);margin-top:2px}
.nav{display:inline-flex;gap:4px;margin-left:6px}
.nav a{font-size:12px;text-decoration:none;color:var(--dim,#8ea0b8);padding:4px 10px;border-radius:8px;
  border:1px solid transparent}
.nav a:hover{color:var(--fg,#eaf1fb);border-color:var(--line,#283244);background:rgba(var(--surf-rgb,255,255,255),.05)}
.nav a.on{color:var(--acc-fg,#7dd3fc);background:rgba(var(--acc-rgb,56,189,248),.12);
  border-color:rgba(var(--acc-rgb,56,189,248),.28);font-weight:600}
.acts{display:flex;gap:8px;flex-wrap:wrap;margin-left:auto}
.btn{display:inline-flex;align-items:center;gap:6px;padding:8px 13px;border-radius:11px;
  border:1px solid var(--line,#283244);background:rgba(var(--surf-rgb,255,255,255),.05);
  color:var(--fg,#eaf1fb);font:inherit;font-size:12.5px;cursor:pointer;text-decoration:none;
  transition:border-color .16s,background .16s,transform .16s}
.btn:hover{border-color:var(--line2,#3a465c);background:rgba(var(--surf-rgb,255,255,255),.09);transform:translateY(-1px)}
.btn.primary{border:0;background:linear-gradient(140deg,var(--acc,#38bdf8),var(--acc2,#6366f1));
  color:var(--on-acc,#04121f);font-weight:700;box-shadow:0 6px 16px rgba(var(--acc-rgb,56,189,248),.25)}
.btn.primary:hover{filter:brightness(1.06)}
.btn.ghost{opacity:.82}
.rec{font-size:12px;color:var(--dim,#8ea0b8);margin:0 0 12px;min-height:18px}
.rec.ok{color:var(--ok-fg,#7ee7bd)}
.rec.err{color:var(--err-fg,#fca5a5)}
.sum-card{display:flex;align-items:center;gap:16px;flex-wrap:wrap;border:1px solid var(--line,#283244);
  border-radius:16px;background:var(--card,rgba(255,255,255,.045));padding:14px 16px 14px 18px;
  margin-bottom:12px;position:relative;overflow:hidden}
.sum-card::before{content:"";position:absolute;left:0;top:0;bottom:0;width:4px;background:var(--acc,#38bdf8)}
.sum-card.tone-ok::before{background:var(--ok,#34d399)}
.sum-card.tone-warn::before{background:var(--warn,#fbbf24)}
.sum-main{display:flex;align-items:center;gap:11px;min-width:240px;flex:1 1 300px}
.sum-ico{width:32px;height:32px;border-radius:10px;display:grid;place-items:center;font-weight:800;
  font-size:15px;flex:0 0 auto;background:rgba(var(--ok-rgb,52,211,153),.14);color:var(--ok-fg,#7ee7bd)}
.sum-card.tone-warn .sum-ico{background:rgba(var(--warn-rgb,251,191,36),.14);color:var(--warn-fg,#fcd34d)}
.sum-t{font-size:14px;font-weight:700}
.sum-s{font-size:11.5px;color:var(--dim,#8ea0b8);margin-top:1px}
.sum-stats{display:flex;gap:8px;flex-wrap:wrap}
.stat{min-width:84px;padding:7px 11px;border-radius:11px;background:rgba(var(--surf-rgb,255,255,255),.04);
  border:1px solid var(--line,#283244);text-align:center}
.stat b{display:block;font-size:16px;line-height:1.2}
.stat span{font-size:10.5px;color:var(--dim,#8ea0b8)}
.stat.warn b{color:var(--warn-fg,#fcd34d)}
.stat.ok b{color:var(--ok-fg,#7ee7bd)}
.meta{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:12px}
.chip{display:inline-flex;align-items:center;gap:7px;padding:5px 10px;border-radius:10px;
  background:var(--card,rgba(255,255,255,.045));border:1px solid var(--line,#283244);
  font-size:11.5px;max-width:100%}
.chip .ck{color:var(--dim,#8ea0b8);flex:0 0 auto}
.chip .cv{font-family:ui-monospace,"Cascadia Code",Consolas,monospace;font-size:11px;
  word-break:break-all;color:var(--fg2,#cbd8ea)}
.banners{display:flex;flex-direction:column;gap:6px;margin-bottom:12px}
.banner{padding:8px 12px;border-radius:11px;font-size:12px;
  background:rgba(var(--acc-rgb,56,189,248),.09);border:1px solid rgba(var(--acc-rgb,56,189,248),.25);
  color:var(--fg2,#cbd8ea)}
.banner.warn{background:rgba(var(--warn-rgb,251,191,36),.10);
  border-color:rgba(var(--warn-rgb,251,191,36),.38);color:var(--warn-fg,#fcd34d)}
.toc{display:flex;flex-wrap:wrap;gap:6px;margin:0}
/* ★ 2.59.4（用户）：分区小按键统一收在「诊断」折叠下面；默认展开可见，点标题可收起。 */
.diag-fold{margin:0 0 14px;padding:8px 12px;border:1px solid var(--line,#283244);border-radius:12px;
  background:rgba(var(--surf-rgb,255,255,255),.025)}
.diag-fold>summary{cursor:pointer;list-style:none;display:flex;align-items:center;gap:8px;
  font-size:13px;font-weight:700;color:var(--fg,#eaf1fb);user-select:none}
.diag-fold>summary::-webkit-details-marker{display:none}
.diag-fold>summary::before{content:'▸';font-size:11px;color:var(--dim,#8ea0b8);transition:transform .18s}
.diag-fold[open]>summary::before{transform:rotate(90deg)}
.diag-fold .fold-tip{font-size:11px;font-weight:400;color:var(--dim,#8ea0b8);margin-left:4px}
.diag-fold .toc{margin-top:10px}
/* ★ 2026-12-19：分区小按键 —— 正常无色，异常黄色；2.59.7：单击立即跳转（无隐藏） */
.toc-btn{font:inherit;font-size:11px;line-height:1.4;color:var(--dim,#8ea0b8);
  background:transparent;border:1px solid transparent;padding:4px 9px;border-radius:8px;
  cursor:pointer;user-select:none;white-space:nowrap;transition:color .15s,border-color .15s,background .15s,opacity .15s}
.toc-btn:hover{color:var(--fg,#eaf1fb);border-color:var(--line,#283244);
  background:rgba(var(--surf-rgb,255,255,255),.06)}
.toc-btn.abn{color:var(--warn-fg,#fcd34d);font-weight:700;
  background:rgba(var(--warn-rgb,251,191,36),.13);border-color:rgba(var(--warn-rgb,251,191,36),.5)}
.toc-btn.abn:hover{color:var(--warn-fg,#fcd34d);
  background:rgba(var(--warn-rgb,251,191,36),.22);border-color:rgba(var(--warn-rgb,251,191,36),.72)}
.toc-fix{font:inherit;font-size:11px;line-height:1.4;font-weight:700;color:var(--on-acc,#04121f);
  background:linear-gradient(140deg,var(--acc,#38bdf8),var(--acc2,#6366f1));border:0;padding:4px 9px;
  border-radius:8px;cursor:pointer;white-space:nowrap;box-shadow:0 2px 8px rgba(var(--acc-rgb,56,189,248),.22)}
.toc-fix:hover{filter:brightness(1.07)}
.toc-fix:disabled,.fix-btn:disabled{opacity:.55;cursor:default;filter:none}
.fix-btn{font:inherit;font-size:11px;line-height:1.4;font-weight:700;padding:3px 9px;border-radius:8px;
  border:0;cursor:pointer;white-space:nowrap;color:var(--on-acc,#04121f);
  background:linear-gradient(140deg,var(--acc,#38bdf8),var(--acc2,#6366f1))}
.fix-btn:hover{filter:brightness(1.07)}
.sec.flash{animation:secFlash 1.2s ease}
@keyframes secFlash{0%{background:rgba(var(--acc-rgb,56,189,248),.10)}100%{background:transparent}}
/* ★ 2.59.4（用户图2）：诊断分区不再做成卡片 —— 去掉圆角外框/底色/阴影，改成普通竖排文档式分区。 */
.grid{display:flex;flex-direction:column;gap:16px;align-items:stretch}
.sec{background:transparent;border:0;border-radius:0;box-shadow:none;overflow:visible;
  scroll-margin-top:12px;min-width:0}
.sec.wide{grid-column:auto}
.sec-h{display:flex;align-items:center;gap:9px;padding:4px 0 8px;
  border-bottom:1px solid var(--line,#283244);background:transparent}
.sec-ico{width:24px;height:24px;border-radius:7px;display:grid;place-items:center;flex:0 0 auto;
  background:transparent;color:var(--dim,#8ea0b8);border:0}
.sec.tone-warn .sec-ico{color:var(--warn-fg,#fcd34d)}
.sec-t{font-weight:700;font-size:13.5px;flex:1 1 auto;line-height:1.35;word-break:break-word}
.cnt{font-size:10.5px;padding:2px 8px;border-radius:999px;color:var(--warn-fg,#fcd34d);
  background:rgba(var(--warn-rgb,251,191,36),.12);border:1px solid rgba(var(--warn-rgb,251,191,36),.32);
  white-space:nowrap;flex:0 0 auto}
.sec-b{padding:10px 0 4px;font-size:12.5px;line-height:1.68;color:var(--fg2,#cbd8ea)}
.p{margin:2px 0;white-space:pre-wrap;word-break:break-word}
.kvrow{display:grid;grid-template-columns:minmax(72px,128px) 1fr;gap:10px;padding:4px 0;
  border-bottom:1px dashed rgba(var(--surf-rgb,255,255,255),.07)}
.kvrow:last-child{border-bottom:0}
.kvrow .k{color:var(--dim,#8ea0b8);font-size:11.5px;word-break:break-word}
.kvrow .v{color:var(--fg,#eaf1fb);word-break:break-word;white-space:pre-wrap}
.subnote{margin:4px 0 8px;padding:7px 10px;border-left:2px solid rgba(var(--acc-rgb,56,189,248),.35);
  background:rgba(var(--surf-rgb,255,255,255),.03);border-radius:0 9px 9px 0}
.subl{font-size:11.5px;color:var(--dim,#8ea0b8);line-height:1.65;white-space:pre-wrap;word-break:break-word}
.callout{margin:5px 0;padding:7px 10px;border-radius:9px;font-size:12px;line-height:1.65;
  white-space:pre-wrap;word-break:break-word}
.callout.warn{background:rgba(var(--warn-rgb,251,191,36),.08);border-left:2px solid var(--warn,#fbbf24);
  color:var(--warn-fg,#fcd34d)}
.callout.err{background:rgba(var(--err-rgb,248,113,113),.09);border-left:2px solid var(--err,#f87171);
  color:var(--err-fg,#fca5a5)}
.mini-code{margin:4px 0;padding:8px 10px;border-radius:9px;background:rgba(0,0,0,.16);
  font-size:11px;line-height:1.55;font-family:ui-monospace,"Cascadia Code",Consolas,monospace;
  white-space:pre-wrap;word-break:break-all;color:var(--fg2,#cbd8ea)}
.src-row{display:flex;align-items:flex-start;gap:8px;padding:5px 0;
  border-bottom:1px dashed rgba(var(--surf-rgb,255,255,255),.07);font-size:12px}
.src-row:last-child{border-bottom:0}
.src-tag{flex:0 0 auto;font-size:10.5px;padding:1px 7px;border-radius:6px;font-weight:600;
  background:rgba(var(--acc-rgb,56,189,248),.12);color:var(--acc-fg,#7dd3fc)}
.src-body{flex:1 1 auto;white-space:pre-wrap;word-break:break-word}
.empty-state{display:flex;align-items:flex-start;gap:8px;padding:7px 2px;color:var(--dim,#8ea0b8);
  font-size:12px;line-height:1.65}
.empty-state::before{content:"";width:6px;height:6px;border-radius:50%;margin-top:6px;
  background:var(--dim2,#7a8ba3);flex:0 0 auto;opacity:.55}
.bt-list{display:grid;grid-template-columns:repeat(auto-fit,minmax(360px,1fr));gap:10px}
.bt-card{border:1px solid var(--line,#283244);border-radius:13px;padding:10px 12px 10px 15px;
  background:rgba(var(--surf-rgb,255,255,255),.025);position:relative;overflow:hidden;min-width:0}
.bt-card::before{content:"";position:absolute;left:0;top:0;bottom:0;width:3px;background:var(--line2,#3a465c)}
.bt-card.tone-ok::before{background:var(--ok,#34d399)}
.bt-card.tone-warn::before{background:var(--warn,#fbbf24)}
.bt-card.tone-info::before{background:var(--acc,#38bdf8)}
.bt-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.bt-dot{width:8px;height:8px;border-radius:50%;background:var(--dim2,#7a8ba3);flex:0 0 auto}
.bt-card.tone-ok .bt-dot{background:var(--ok,#34d399);box-shadow:0 0 0 3px rgba(var(--ok-rgb,52,211,153),.15)}
.bt-card.tone-warn .bt-dot{background:var(--warn,#fbbf24)}
.bt-name{font-weight:700;font-size:13px;color:var(--fg,#eaf1fb)}
.bt-status{font-size:10.5px;padding:2px 8px;border-radius:999px;border:1px solid var(--line,#283244);
  color:var(--dim,#8ea0b8);white-space:nowrap}
.bt-card.tone-ok .bt-status{color:var(--ok-fg,#7ee7bd);border-color:rgba(var(--ok-rgb,52,211,153),.35);
  background:rgba(var(--ok-rgb,52,211,153),.10)}
.bt-card.tone-warn .bt-status{color:var(--warn-fg,#fcd34d);
  border-color:rgba(var(--warn-rgb,251,191,36),.35);background:rgba(var(--warn-rgb,251,191,36),.10)}
.bt-state{margin-left:auto;font-size:10px;color:var(--dim2,#7a8ba3);
  font-family:ui-monospace,"Cascadia Code",Consolas,monospace;word-break:break-all}
.bt-facts{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0 2px}
.fact{display:inline-flex;align-items:center;gap:5px;font-size:11px;padding:2px 8px;
  border-radius:8px;background:rgba(var(--surf-rgb,255,255,255),.04);color:var(--dim,#8ea0b8);
  border:1px solid var(--line,#283244)}
.fact i{width:5px;height:5px;border-radius:50%;background:var(--dim2,#7a8ba3);display:inline-block}
.fact.on{color:var(--ok-fg,#7ee7bd);border-color:rgba(var(--ok-rgb,52,211,153),.25)}
.fact.on i{background:var(--ok,#34d399)}
.fact.off{color:var(--dim2,#7a8ba3)}
.fact.off i{background:var(--dim2,#7a8ba3);opacity:.6}
.bt-row{display:flex;align-items:flex-start;gap:8px;margin-top:7px;font-size:11.5px}
.bt-row .mk{flex:0 0 auto;color:var(--dim,#8ea0b8);min-width:74px}
.taglist{display:flex;flex-wrap:wrap;gap:5px;min-width:0}
.tag{font-size:10.5px;padding:2px 7px;border-radius:7px;word-break:break-all;
  background:rgba(var(--surf-rgb,255,255,255),.04);border:1px solid var(--line,#283244);
  color:var(--dim,#8ea0b8);font-family:ui-monospace,"Cascadia Code",Consolas,monospace}
.tag.tag-on{color:var(--ok-fg,#7ee7bd);border-color:rgba(var(--ok-rgb,52,211,153),.30);
  background:rgba(var(--ok-rgb,52,211,153),.07)}
.muted{color:var(--dim2,#7a8ba3)}
.bt-hint{margin-top:8px;padding:6px 9px;border-radius:8px;font-size:11px;line-height:1.6;
  background:rgba(var(--surf-rgb,255,255,255),.03);color:var(--dim,#8ea0b8)}
.bt-line{margin-top:5px;font-size:11.5px;color:var(--dim,#8ea0b8);white-space:pre-wrap;word-break:break-word}
.steps{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:9px}
.step{display:flex;gap:10px;padding:10px 11px;border-radius:12px;border:1px solid var(--line,#283244);
  background:rgba(var(--surf-rgb,255,255,255),.025)}
.step.tone-warn{border-color:rgba(var(--warn-rgb,251,191,36),.25);
  background:rgba(var(--warn-rgb,251,191,36),.045)}
.step.tone-ok{border-color:rgba(var(--ok-rgb,52,211,153),.25)}
.step-n{width:24px;height:24px;border-radius:8px;display:grid;place-items:center;font-size:11px;
  font-weight:800;flex:0 0 auto;background:rgba(var(--acc-rgb,56,189,248),.14);color:var(--acc-fg,#7dd3fc)}
.step.tone-warn .step-n{background:rgba(var(--warn-rgb,251,191,36),.16);color:var(--warn-fg,#fcd34d)}
.step.tone-ok .step-n{background:rgba(var(--ok-rgb,52,211,153),.15);color:var(--ok-fg,#7ee7bd)}
.step-b{min-width:0;flex:1 1 auto}
.step-t{font-size:12px;font-weight:700;color:var(--fg,#eaf1fb)}
.step-x{font-size:11.5px;color:var(--fg2,#cbd8ea);margin-top:2px;line-height:1.65}
.step-d{font-size:11px;color:var(--dim,#8ea0b8);margin-top:4px;line-height:1.6}
.checks{display:flex;flex-direction:column;gap:6px}
.check-row{display:flex;align-items:flex-start;gap:8px;padding:8px 10px;border-radius:10px;
  border:1px solid var(--line,#283244);background:rgba(var(--surf-rgb,255,255,255),.025);font-size:12px}
.check-dot{width:7px;height:7px;border-radius:50%;margin-top:5px;flex:0 0 auto;background:var(--dim2,#7a8ba3)}
.check-row.ok .check-dot{background:var(--ok,#34d399)}
.check-row.warn .check-dot{background:var(--warn,#fbbf24)}
.check-row.err .check-dot{background:var(--err,#f87171)}
.check-tag{flex:0 0 auto;font-size:10.5px;font-weight:700;padding:1px 7px;border-radius:6px;
  background:rgba(var(--surf-rgb,255,255,255),.05);color:var(--dim,#8ea0b8)}
.check-row.ok .check-tag{color:var(--ok-fg,#7ee7bd);background:rgba(var(--ok-rgb,52,211,153),.10)}
.check-row.warn .check-tag{color:var(--warn-fg,#fcd34d);background:rgba(var(--warn-rgb,251,191,36),.10)}
.check-row.err .check-tag{color:var(--err-fg,#fca5a5);background:rgba(var(--err-rgb,248,113,113),.10)}
.check-body{min-width:0;flex:1 1 auto;word-break:break-word;line-height:1.6}
.check-body .ck{color:var(--dim,#8ea0b8);margin-right:7px}
.check-body .cv{color:var(--fg,#eaf1fb)}
.logbox{max-height:360px;overflow:auto;border-radius:11px;border:1px solid var(--line,#283244);
  background:rgba(0,0,0,.16);padding:8px 10px;font-family:ui-monospace,"Cascadia Code",Consolas,monospace;
  font-size:11px;line-height:1.7;color:var(--fg2,#cbd8ea)}
.logline{white-space:pre-wrap;word-break:break-word;padding:0 2px}
.logline.warn{color:var(--warn-fg,#fcd34d)}
.logline.err{color:var(--err-fg,#fca5a5)}
.raw{margin-top:14px;background:var(--card,rgba(255,255,255,.045));
  border:1px solid var(--line,#283244);border-radius:14px;padding:10px 14px}
.raw summary{cursor:pointer;font-size:12.5px;color:var(--dim,#8ea0b8);font-weight:600}
.raw pre{margin:10px 0 0;padding:11px;border-radius:10px;background:rgba(0,0,0,.16);color:var(--fg,#eaf1fb);
  font-size:11px;line-height:1.65;white-space:pre-wrap;word-break:break-all;max-height:460px;overflow:auto;
  font-family:ui-monospace,"Cascadia Code",Consolas,monospace}
html.embed body{background:transparent}
html.embed .wrap{padding:2px 2px 8px;max-width:none}
html.embed .brand,html.embed .nav{display:none}
html.embed .top{margin-bottom:10px}
html.embed .top .acts{margin-left:0;width:100%;justify-content:flex-end}
html.embed .rec{margin-bottom:8px}
/* ★ 2.59.6（用户）：主控制台打开诊断（带 railnav=1）时，分区小节点已搬到左栏两列显示，
   页内的「诊断」折叠不再重复显示；监控页原地加载诊断（不带 railnav）时仍保留页内折叠。 */
html.railnav .diag-fold{display:none!important}
/* ★ 2.59.9（用户）：滚动条和主面板一致——TRAE 风窄圆角、无轨道无箭头、颜色跟主题 */
::-webkit-scrollbar{width:9px;height:9px}
::-webkit-scrollbar-track{background:transparent}
::-webkit-scrollbar-thumb{background:rgba(var(--surf-rgb,255,255,255),.16);border-radius:999px;border:2px solid transparent;background-clip:content-box}
::-webkit-scrollbar-thumb:hover{background:rgba(var(--surf-rgb,255,255,255),.3);border:2px solid transparent;background-clip:content-box}
::-webkit-scrollbar-corner{background:transparent}
::-webkit-scrollbar-button{display:none;width:0;height:0}
@media(max-width:700px){
  .wrap{padding:12px}
  .grid{grid-template-columns:1fr}
  .bt-list{grid-template-columns:1fr}
  .sum-stats{width:100%}
  .sum-stats .stat{flex:1 1 0}
}
"""
    body = (
        '<div class="wrap">'
        '<header class="top">'
        '<div class="brand"><span class="logo">A</span><div>'
        '<div class="h1">系统诊断</div>'
        '<div class="sub2">乐桥AUDIO MIXING · 设备 / 链路 / 音频 / 网络快照</div></div></div>'
        '<nav class="nav"><a href="/">控制台</a><a href="/?pane=monitor">监控</a>'
        '<a class="on" href="/?pane=diagnose">诊断</a></nav>'
        '<div class="acts">'
        '<a class="btn primary" href="/api/diagnose/bundle" download>⬇ 下载诊断包</a>'
        '<button class="btn" type="button" onclick="copyReport()">复制报告</button>'
        '<button class="btn" type="button" onclick="recoverAudio()">恢复声音</button>'
        '<button class="btn ghost" type="button" onclick="location.reload()">重新生成</button>'
        '</div></header>'
        '%s'
        '%s'
        '<div class="rec" id="rec">诊断已就绪：下载 zip 直接发回，不用再全选复制</div>'
        '%s%s'  # toc details + grid
        '<div class="grid">%s</div>'
        '<details class="raw"><summary>查看原始诊断文本（可全选复制）</summary>'
        '<pre id="rawText">%s</pre></details>'
        '</div>'
        '<script>'
        'function say(t,ok){var b=document.getElementById("rec");'
        'b.textContent=t;b.className="rec"+(ok===true?" ok":(ok===false?" err":""));}'
        'async function copyReport(){try{var t=document.getElementById("rawText").textContent;'
        'if(navigator.clipboard&&navigator.clipboard.writeText){await navigator.clipboard.writeText(t);}'
        'else{var a=document.createElement("textarea");a.value=t;document.body.appendChild(a);'
        'a.select();document.execCommand("copy");a.remove();}say("已复制诊断报告到剪贴板",true);}'
        'catch(e){say("复制失败："+e.message,false);}}'
        'async function recoverAudio(){say("正在重开播放端…");'
        'try{var r=await fetch("/api/audio/recover",{method:"POST"});var d=await r.json();'
        'say(d.ok?("已重开 "+d.restarted+" 路播放端"):("失败："+(d.error||"未知")),!!d.ok);}'
        'catch(e){say("失败："+e.message,false);}}'
        'async function runFix(kind,btn){if(!btn)return;btn.disabled=true;'
        'function done(ok,msg){say(msg,ok);if(!ok){btn.disabled=false;}}'
        'try{'
        'if(kind==="firewall"){say("正在请求管理员权限放行防火墙…");'
        'var r=await fetch("/api/firewall",{method:"POST"});var d=null;try{d=await r.json();}catch(e){}'
        'if(!r.ok||(d&&d.ok===false)){done(false,"放行失败："+((d&&d.error)||("HTTP "+r.status)));return;}'
        'say("已弹出管理员确认窗口：请点「是」，等待放行完成…");'
        'for(var i=0;i<80;i++){await new Promise(function(res){setTimeout(res,1500);});'
        'var rd=null;try{var rr=await fetch("/api/firewall/result",{cache:"no-store"});rd=await rr.json();}catch(e){}'
        'if(rd&&rd.state==="ok"){'
        'var nc=null;try{var nr=await fetch("/api/netcheck",{cache:"no-store"});nc=await nr.json();}catch(e){}'
        'var row=null;try{var cs=(nc&&nc.checks)||[];for(var j=0;j<cs.length;j++){if(cs[j].name==="入站规则（当前程序）"){row=cs[j];break;}}}catch(e){}'
        'if(row&&row.ok===false){done(false,"放行脚本已执行，但自检仍未通过："+(row.summary||row.detail||"未知"));return;}'
        'done(true,"放行完成，正在刷新诊断…");setTimeout(function(){location.reload();},700);return;}'
        'if(rd&&rd.state==="fail"){done(false,"放行失败："+(rd.detail||"未知")+"；可右键以管理员运行 "+((d&&d.bat)||"防火墙脚本"));return;}'
        '}'
        'done(false,"等待管理员放行超时：请确认弹窗后点「重新生成」复查，或右键以管理员运行 "+((d&&d.bat)||"防火墙脚本"));return;}'
        'if(kind==="recover"){say("正在重开播放端…");'
        'var r2=await fetch("/api/audio/recover",{method:"POST"});var d2=await r2.json();'
        'if(d2&&d2.ok){done(true,"已重开 "+(d2.restarted||0)+" 路播放端，正在刷新诊断…");'
        'setTimeout(function(){location.reload();},900);return;}'
        'done(false,"恢复失败："+((d2&&d2.error)||"未知"));return;}'
        'done(false,"这个异常暂时没有可用的自动修复动作");'
        '}catch(e){done(false,"修复失败："+(e.message||e));}}'
        '(function(){'
        'function target(btn){return document.getElementById(btn.getAttribute("data-target"));}'
        'function jump(btn){var sec=target(btn);if(!sec)return;'
        'try{sec.scrollIntoView({behavior:"instant",block:"start"});}catch(e){sec.scrollIntoView();}'
        'sec.classList.remove("flash");void sec.offsetWidth;sec.classList.add("flash");'
        'setTimeout(function(){sec.classList.remove("flash");},1400);}'
        'Array.prototype.forEach.call(document.querySelectorAll(".toc-btn"),function(btn){'
        'btn.addEventListener("click",function(){jump(btn);});'
        '});'
        '})();'
        '</script>'
    ) % (
        summary,
        ('<div class="meta">%s</div>' % "".join(chips)) if chips else "",
        ('<div class="banners">%s</div>' % "".join(banners)) if banners else "",
        ('<details class="diag-fold" open><summary>诊断 <span class="fold-tip">单击跳转</span></summary>'
         '<nav class="toc">%s</nav></details>' % "".join(toc)) if toc else "",
        "".join(cards),
        esc(text),
    )
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>乐桥AUDIO MIXING 诊断</title>'
            '<script>if(location.search.indexOf("embed=1")>=0)document.documentElement.classList.add("embed");'
            'if(location.search.indexOf("railnav=1")>=0)document.documentElement.classList.add("railnav")</script>'
            '<script src="/ui/kit.js"></script><style>' + css + '</style></head><body>'
            + body + '</body></html>')
