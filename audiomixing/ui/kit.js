/* ★ 2026-12-14 乐桥AUDIO MIXING：PC 面板与所有手机网页共用的一份「外观 + 语言」运行时。
 *
 * 为什么是共享文件而不是每个页面各写一遍：
 *   · 用户要求「多语言（中英日韩）+ 多主题色（亮暗 × 绿蓝紫橙）」，五个页面各抄一份，
 *     迟早会出现"电脑上是紫色、手机上是蓝色"的割裂；
 *   · 页面本身仍是自包含的（只用相对路径 /ui/kit.js，不引任何外网资源，局域网里打不开外网也能用）。
 *
 * 主题怎么落地：页面 CSS 里的颜色全部改成 CSS 变量（--bg / --acc / --surf-rgb …），
 * 这里按「亮暗 + 强调色」算出一整套变量，写进 `html:root{...}`。
 * 为什么用 html:root 而不是 :root —— 页面自己那份 :root 特异性是 (0,1,0)，
 * html:root 是 (0,1,1)，一定赢；这样脚本插在 <head> 里也不会被页面样式盖掉。
 *
 * 语言怎么落地：不逐条改页面字符串（那要改上千处、还容易漏），
 * 而是用「中文原文 → 译文」的字典，对 DOM 文本节点/属性做一次翻译，再用 MutationObserver
 * 盯着运行时新插进来的内容。切回中文时按记住的原文还原，所以来回切不会丢字。
 */
(function () {
  'use strict';

  var LKEY = 'am-lang', MKEY = 'am-mode', AKEY = 'am-accent';
  var LANGS = ['zh', 'en', 'ja', 'ko'];
  var LNAME = { zh: '中文', en: 'English', ja: '日本語', ko: '한국어' };
  var ACCENTS = ['green', 'blue', 'purple', 'orange'];

  /* ------------------------------------------------------------------ 调色板
   * 每一套都同时给「实心色」和「rgb 三元组」：页面里大量半透明叠色写的是
   * rgba(56,189,248,.16) 这种形式，换成 rgba(var(--acc-rgb),.16) 才能跟着主题走。
   * --surf-rgb 是"表面叠加色"：暗色主题下是白色（提亮），亮色主题下是深色（压暗），
   * 于是原来那几百处 rgba(255,255,255,.03) 不用逐个调，亮色下自动变成淡淡的灰。
   */
  var P = {
    dark: {
      blue: {
        bg: '#070b12', bg2: '#0b1220', card: 'rgba(255,255,255,.045)', card2: 'rgba(255,255,255,.03)',
        line: 'rgba(255,255,255,.09)', line2: 'rgba(255,255,255,.16)',
        fg: '#eaf1fb', fg2: '#cbd8ea', dim: '#8ea0b8', dim2: '#7a8ba3',
        acc: '#38bdf8', acc2: '#6366f1', accRgb: '56,189,248', acc2Rgb: '99,102,241',
        accFg: '#7dd3fc', onAcc: '#04121f',
        ok: '#34d399', okRgb: '52,211,153', okFg: '#7ee7bd',
        warn: '#fbbf24', warnRgb: '251,191,36', warnFg: '#fcd34d',
        err: '#f87171', errRgb: '248,113,113', errFg: '#fca5a5',
        glow1: '#14324d', glow2: '#2a1b52', pop: 'rgba(17,24,39,.94)', overlay: 'rgba(6,9,14,.72)'
      },
      green: {
        bg: '#06100c', bg2: '#0a1a13', card: 'rgba(255,255,255,.045)', card2: 'rgba(255,255,255,.03)',
        line: 'rgba(255,255,255,.09)', line2: 'rgba(255,255,255,.16)',
        fg: '#eafbf3', fg2: '#c9e9db', dim: '#8fb8a5', dim2: '#7aa38f',
        acc: '#34d399', acc2: '#10b981', accRgb: '52,211,153', acc2Rgb: '16,185,129',
        accFg: '#7ee7bd', onAcc: '#04120c',
        ok: '#34d399', okRgb: '52,211,153', okFg: '#7ee7bd',
        warn: '#fbbf24', warnRgb: '251,191,36', warnFg: '#fcd34d',
        err: '#f87171', errRgb: '248,113,113', errFg: '#fca5a5',
        glow1: '#123a2c', glow2: '#1b2440', pop: 'rgba(10,26,19,.94)', overlay: 'rgba(4,14,9,.72)'
      },
      purple: {
        bg: '#0b0814', bg2: '#150f24', card: 'rgba(255,255,255,.05)', card2: 'rgba(255,255,255,.03)',
        line: 'rgba(255,255,255,.10)', line2: 'rgba(255,255,255,.18)',
        fg: '#f2ecff', fg2: '#d9cdf5', dim: '#a99ec4', dim2: '#8f84ab',
        acc: '#a78bfa', acc2: '#7c3aed', accRgb: '167,139,250', acc2Rgb: '124,58,237',
        accFg: '#c4b5fd', onAcc: '#12081f',
        ok: '#34d399', okRgb: '52,211,153', okFg: '#7ee7bd',
        warn: '#fbbf24', warnRgb: '251,191,36', warnFg: '#fcd34d',
        err: '#f87171', errRgb: '248,113,113', errFg: '#fca5a5',
        glow1: '#2a1b52', glow2: '#3b1f4a', pop: 'rgba(21,15,36,.94)', overlay: 'rgba(9,6,18,.72)'
      },
      orange: {
        bg: '#100a06', bg2: '#1c120a', card: 'rgba(255,255,255,.05)', card2: 'rgba(255,255,255,.03)',
        line: 'rgba(255,255,255,.10)', line2: 'rgba(255,255,255,.18)',
        fg: '#fff1e6', fg2: '#f3d6c0', dim: '#c0a48f', dim2: '#a68a75',
        acc: '#fb923c', acc2: '#f59e0b', accRgb: '251,146,60', acc2Rgb: '245,158,11',
        accFg: '#fdba74', onAcc: '#1a0d04',
        ok: '#34d399', okRgb: '52,211,153', okFg: '#7ee7bd',
        warn: '#fbbf24', warnRgb: '251,191,36', warnFg: '#fcd34d',
        err: '#f87171', errRgb: '248,113,113', errFg: '#fca5a5',
        glow1: '#3a2412', glow2: '#3a1b2a', pop: 'rgba(28,18,10,.94)', overlay: 'rgba(14,8,4,.72)'
      }
    },
    light: {
      blue: {
        bg: '#f2f6fc', bg2: '#e8eef8', card: '#ffffff', card2: '#f6f9fe',
        line: 'rgba(15,23,42,.12)', line2: 'rgba(15,23,42,.22)',
        fg: '#0f1a2b', fg2: '#2b3a4f', dim: '#5a6b80', dim2: '#78889b',
        acc: '#0284c7', acc2: '#4f46e5', accRgb: '2,132,199', acc2Rgb: '79,70,229',
        accFg: '#0369a1', onAcc: '#ffffff',
        ok: '#059669', okRgb: '5,150,105', okFg: '#047857',
        warn: '#b45309', warnRgb: '180,83,9', warnFg: '#92400e',
        err: '#dc2626', errRgb: '220,38,38', errFg: '#b91c1c',
        glow1: '#dbeafe', glow2: '#ede9fe', pop: 'rgba(255,255,255,.96)', overlay: 'rgba(242,246,252,.8)'
      },
      green: {
        bg: '#f1faf5', bg2: '#e4f4ea', card: '#ffffff', card2: '#f5fcf8',
        line: 'rgba(6,46,32,.14)', line2: 'rgba(6,46,32,.24)',
        fg: '#0b1f17', fg2: '#254336', dim: '#547a68', dim2: '#719486',
        acc: '#059669', acc2: '#0d9488', accRgb: '5,150,105', acc2Rgb: '13,148,136',
        accFg: '#047857', onAcc: '#ffffff',
        ok: '#059669', okRgb: '5,150,105', okFg: '#047857',
        warn: '#b45309', warnRgb: '180,83,9', warnFg: '#92400e',
        err: '#dc2626', errRgb: '220,38,38', errFg: '#b91c1c',
        glow1: '#c7f0da', glow2: '#d9f2e6', pop: 'rgba(255,255,255,.96)', overlay: 'rgba(241,250,245,.8)'
      },
      purple: {
        bg: '#f7f4ff', bg2: '#efe9ff', card: '#ffffff', card2: '#faf8ff',
        line: 'rgba(46,16,90,.13)', line2: 'rgba(46,16,90,.22)',
        fg: '#1c1033', fg2: '#3c2a5c', dim: '#6b5b85', dim2: '#8577a0',
        acc: '#7c3aed', acc2: '#a21caf', accRgb: '124,58,237', acc2Rgb: '162,28,175',
        accFg: '#6d28d9', onAcc: '#ffffff',
        ok: '#059669', okRgb: '5,150,105', okFg: '#047857',
        warn: '#b45309', warnRgb: '180,83,9', warnFg: '#92400e',
        err: '#dc2626', errRgb: '220,38,38', errFg: '#b91c1c',
        glow1: '#e9d8ff', glow2: '#f3d9f8', pop: 'rgba(255,255,255,.96)', overlay: 'rgba(247,244,255,.8)'
      },
      orange: {
        bg: '#fdf6f0', bg2: '#f9e8db', card: '#ffffff', card2: '#fffaf6',
        line: 'rgba(64,26,6,.13)', line2: 'rgba(64,26,6,.22)',
        fg: '#2a1508', fg2: '#4d2c15', dim: '#7d604c', dim2: '#96795f',
        acc: '#ea580c', acc2: '#d97706', accRgb: '234,88,12', acc2Rgb: '217,119,6',
        accFg: '#c2410c', onAcc: '#ffffff',
        ok: '#059669', okRgb: '5,150,105', okFg: '#047857',
        warn: '#b45309', warnRgb: '180,83,9', warnFg: '#92400e',
        err: '#dc2626', errRgb: '220,38,38', errFg: '#b91c1c',
        glow1: '#fde3c8', glow2: '#fbe0dc', pop: 'rgba(255,255,255,.96)', overlay: 'rgba(253,246,240,.8)'
      }
    }
  };

  /* ------------------------------------------------------------------ 设置读取 */
  function read(key) {
    try { return localStorage.getItem(key) || ''; } catch (e) { return ''; }
  }
  function save(key, val) {
    try { localStorage.setItem(key, val); } catch (e) { /* 隐私模式：只影响下次记忆，不影响本次 */ }
  }
  function sysLang() {
    var l = String(navigator.language || navigator.userLanguage || 'zh').toLowerCase();
    if (l.indexOf('zh') === 0) return 'zh';
    if (l.indexOf('ja') === 0) return 'ja';
    if (l.indexOf('ko') === 0) return 'ko';
    if (l.indexOf('en') === 0) return 'en';
    return 'en';
  }
  function sysMode() {
    try {
      return window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
    } catch (e) { return 'dark'; }
  }

  var lang = read(LKEY);
  if (LANGS.indexOf(lang) < 0) lang = sysLang();      // 第一次跟着系统/浏览器语言
  var modePref = read(MKEY);
  if (['light', 'dark', 'auto'].indexOf(modePref) < 0) modePref = 'auto';   // 默认跟随系统亮暗
  var accent = read(AKEY);
  if (ACCENTS.indexOf(accent) < 0) accent = 'blue';   // 默认沿用原来的蓝色，老用户不会觉得"换了个软件"
  /* 允许用网址临时预览：?lang=en&mode=light&accent=purple（不写入记忆，刷新即回到设置里的选择） */
  try {
    var q = new URLSearchParams(location.search);
    var ql = q.get('lang'), qm = q.get('mode'), qa = q.get('accent');
    if (LANGS.indexOf(ql) >= 0) lang = ql;
    if (['light', 'dark', 'auto'].indexOf(qm) >= 0) modePref = qm;
    if (ACCENTS.indexOf(qa) >= 0) accent = qa;
  } catch (e) {}

  function mode() { return modePref === 'auto' ? sysMode() : modePref; }

  /* ------------------------------------------------------------------ 主题落地 */
  var styleEl = null, baseEl = null;
  function baseCss() {
    if (baseEl) return;
    baseEl = document.createElement('style');
    baseEl.id = 'am-kit-base';
    baseEl.textContent = [
      '.kitprefs{display:flex;flex-direction:column;gap:9px}',
      '.kitrow{display:flex;align-items:center;gap:7px;flex-wrap:wrap}',
      '.kitrow>b{font-size:12px;font-weight:600;color:var(--dim);min-width:52px}',
      '.kitbtn{font:inherit;font-size:12px;font-weight:600;color:var(--fg);cursor:pointer;',
      '  background:rgba(var(--surf-rgb),.04);border:1px solid var(--line);border-radius:9px;',
      '  padding:5px 10px;transition:.16s ease}',
      '.kitbtn:hover{border-color:var(--line2)}',
      '.kitbtn.on{color:var(--acc-fg);border-color:rgba(var(--acc-rgb),.55);',
      '  background:rgba(var(--acc-rgb),.14)}',
      '.kitsw{width:24px;height:24px;padding:0;border-radius:50%;cursor:pointer;',
      '  background:transparent;border:2px solid var(--line);display:grid;place-items:center}',
      '.kitsw i{width:14px;height:14px;border-radius:50%;display:block}',
      '.kitsw[data-sw="green"] i{background:#22c55e}',
      '.kitsw[data-sw="blue"] i{background:#38bdf8}',
      '.kitsw[data-sw="purple"] i{background:#a78bfa}',
      '.kitsw[data-sw="orange"] i{background:#fb923c}',
      '.kitsw.on{border-color:var(--acc);box-shadow:0 0 0 3px rgba(var(--acc-rgb),.18)}',
      '.kitdet>summary{cursor:pointer;color:var(--dim);font-size:12.5px;list-style:none}',
      '.kitdet>summary::-webkit-details-marker{display:none}',
      '.kitdet>summary:before{content:"▸ ";color:var(--dim)}',
      '.kitdet[open]>summary:before{content:"▾ "}'
    ].join('\n');
    (document.head || document.documentElement).appendChild(baseEl);
  }
  function themeVars(p) {
    var m = mode();
    return [
      '--bg:' + p.bg, '--bg2:' + p.bg2, '--card:' + p.card, '--card2:' + p.card2,
      '--line:' + p.line, '--line2:' + p.line2,
      '--fg:' + p.fg, '--fg2:' + p.fg2, '--dim:' + p.dim, '--dim2:' + p.dim2,
      '--acc:' + p.acc, '--acc2:' + p.acc2, '--accent:' + p.acc,
      '--acc-rgb:' + p.accRgb, '--acc2-rgb:' + p.acc2Rgb,
      '--acc-fg:' + p.accFg, '--on-acc:' + p.onAcc,
      '--ok:' + p.ok, '--ok-rgb:' + p.okRgb, '--ok-fg:' + p.okFg,
      '--warn:' + p.warn, '--warn-rgb:' + p.warnRgb, '--warn-fg:' + p.warnFg,
      '--err:' + p.err, '--err-rgb:' + p.errRgb, '--err-fg:' + p.errFg,
      '--glow1:' + p.glow1, '--glow2:' + p.glow2, '--pop:' + p.pop, '--overlay:' + p.overlay,
      /* 少量"带底色的小块"：黄/绿提示条、红按钮上的字。亮色下不能沿用暗色的深底。 */
      '--warn-bg:' + (m === 'light' ? '#fff8e8' : '#1a1405'),
      '--warn-line:' + (m === 'light' ? '#efd39b' : '#5c4a12'),
      '--ok-bg:' + (m === 'light' ? '#e8f7ee' : '#151a12'),
      '--ok-bg2:' + (m === 'light' ? '#d7f0e1' : '#1d2318'),
      '--on-err:' + (m === 'light' ? '#ffffff' : '#2a0b0b'),
      /* 旧类名（--card2/--line2/--dim2/--bad）继续可用，不引入第二套颜色 */
      '--bad:' + p.err,
      /* 表面叠加：暗色=白、亮色=深，rgba(var(--surf-rgb),.03) 这种写法两种模式都成立 */
      '--surf-rgb:' + (m === 'light' ? '15,23,42' : '255,255,255'),
      '--shadow-rgb:0,0,0'
    ].join(';');
  }
  function applyTheme() {
    baseCss();
    if (!styleEl) {
      styleEl = document.createElement('style');
      styleEl.id = 'am-kit-style';
      (document.head || document.documentElement).appendChild(styleEl);
    }
    var m = mode();
    styleEl.textContent = 'html:root{' + themeVars(P[m][accent]) + '}';
    document.documentElement.setAttribute('data-mode', m);
    document.documentElement.setAttribute('data-accent', accent);
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', P[m][accent].bg);
  }

  /* ------------------------------------------------------------------ 语言：字典 */
  var DICT = window.AMKIT_DICT || { en: {}, ja: {}, ko: {} };
  var RULES = window.AMKIT_RULES || {};
  /* ★ 2026-12-14（用户第 3 条）：DOM 里**当前显示**的是哪种语言。
     切换语言时必须拿它来判断"这段文字是页面自己改的，还是我们上次翻的"——
     否则第二次切换会把英文译文当成新的"中文原文"存起来，
     于是从英文切日文时那一块永远停在英文（用户看到的"菜单文字不自动切换"）。 */
  var renderedLang = lang;

  function hitIn(code, key) {
    var d = DICT[code];
    if (d && Object.prototype.hasOwnProperty.call(d, key)) return d[key];
    return '';
  }
  var WS = /^(\s*)([\s\S]*?)(\s*)$/;
  function trIn(code, raw) {
    if (!raw || code === 'zh') return raw;
    var m = WS.exec(raw);
    /* 页面里的长段落被换行/缩进拆开了，查字典前把连续空白压成一个空格 ——
       否则同一句话因为多了一个换行就查不到译文。 */
    var core = m[2].replace(/\s+/g, ' ');
    if (!core) return raw;
    var got = hitIn(code, core);
    if (!got) got = ruleIn(code, core);
    return got ? m[1] + got + m[3] : raw;
  }
  function tr(raw) {
    return trIn(lang, raw);
  }
  /* 动态句子（"3 台在线" / "失败：…"）整句查字典查不到，用正则兜一层 */
  function ruleIn(code, s) {
    var list = (RULES[code] || []).concat(RULES['*'] || []);
    for (var i = 0; i < list.length; i++) {
      var m = list[i][0].exec(s);
      if (m) {
        var out = list[i][1](m);
        if (out) return out;
      }
    }
    return '';
  }

  /* ------------------------------------------------------------------ 语言：DOM */
  var SRC = new WeakMap();      // 文本节点 → 中文原文
  var ASRC = new WeakMap();     // 元素 → { 属性名: 中文原文 }
  var ATTRS = ['title', 'placeholder', 'aria-label', 'alt'];
  var SKIP = /^(SCRIPT|STYLE|NOSCRIPT|CODE|PRE|TEXTAREA)$/;
  var CJK = /[\u4e00-\u9fff]/;

  function translateText(node) {
    var raw = node.nodeValue;
    if (raw == null) return;
    var zh = SRC.get(node);
    /* 用"上一次渲染的语言"算旧译文，才能分清 raw 是页面写的中文、还是我们翻的英文 */
    var prev = zh ? trIn(renderedLang, zh) : null;
    if (zh === undefined || (raw !== zh && raw !== prev)) {
      if (!CJK.test(raw)) { SRC.delete(node); return; }
      zh = raw; SRC.set(node, zh);
    }
    var out = tr(zh);
    if (out !== node.nodeValue) node.nodeValue = out;
  }
  function translateAttr(el, name) {
    var raw = el.getAttribute(name);
    if (raw == null) return;
    var box = ASRC.get(el);
    if (!box) { box = {}; ASRC.set(el, box); }
    var zh = box[name];
    var prev = zh ? trIn(renderedLang, zh) : null;
    if (zh === undefined || (raw !== zh && raw !== prev)) {
      if (!CJK.test(raw)) { delete box[name]; return; }
      zh = raw; box[name] = zh;
    }
    var out = tr(zh);
    if (out !== raw) el.setAttribute(name, out);
  }
  function walk(root) {
    if (!root || root.nodeType === 3) { if (root && root.nodeType === 3) translateText(root); return; }
    if (root.nodeType !== 1) return;
    if (SKIP.test(root.nodeName) || root.hasAttribute('data-no-i18n')) return;
    for (var a = 0; a < ATTRS.length; a++) {
      if (root.hasAttribute(ATTRS[a])) translateAttr(root, ATTRS[a]);
    }
    var tw = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null, false);
    var n;
    while ((n = tw.nextNode())) {
      var p = n.parentNode;
      if (p && (SKIP.test(p.nodeName) || (p.closest && p.closest('[data-no-i18n]')))) continue;
      translateText(n);
    }
    var els = root.querySelectorAll('[title],[placeholder],[aria-label],[alt]');
    for (var i = 0; i < els.length; i++) {
      for (var b = 0; b < ATTRS.length; b++) {
        if (els[i].hasAttribute(ATTRS[b])) translateAttr(els[i], ATTRS[b]);
      }
    }
  }
  /* 只重译我们见过的节点：切语言时不用整页重扫（面板页有上千个节点） */
  var titleZh = '';
  function retranslate() {
    document.documentElement.lang = lang === 'zh' ? 'zh-CN' : lang;
    walk(document.body || document.documentElement);
    if (titleZh) document.title = tr(titleZh);
  }

  var observer = null;
  function observe() {
    if (!window.MutationObserver || observer) return;
    observer = new MutationObserver(function (list) {
      for (var i = 0; i < list.length; i++) {
        var m = list[i];
        if (m.type === 'characterData') { translateText(m.target); continue; }
        if (m.type === 'attributes') { translateAttr(m.target, m.attributeName); continue; }
        for (var j = 0; j < m.addedNodes.length; j++) {
          var n = m.addedNodes[j];
          if (n.nodeType === 3) translateText(n);
          else if (n.nodeType === 1) walk(n);
        }
      }
    });
    observer.observe(document.documentElement, {
      childList: true, subtree: true, characterData: true,
      attributes: true, attributeFilter: ATTRS
    });
  }

  /* ------------------------------------------------------------------ 设置面板 */
  function lab(zh) { return tr(zh); }
  function btn(text, on, fn) {
    var b = document.createElement('button');
    b.type = 'button';
    b.className = 'kitbtn' + (on ? ' on' : '');
    b.textContent = text;
    b.addEventListener('click', fn);
    return b;
  }
  function row(title) {
    var r = document.createElement('div');
    r.className = 'kitrow';
    var b = document.createElement('b');
    b.textContent = title;
    r.appendChild(b);
    return r;
  }
  function buildPrefs(host) {
    host.innerHTML = '';
    host.className = (host.className || '') + ' kitprefs';
    /* 语言 */
    var r1 = row(lab('语言'));
    LANGS.forEach(function (code) {
      r1.appendChild(btn(LNAME[code], code === lang, function () { setLang(code); }));
    });
    host.appendChild(r1);
    /* 亮暗 */
    var r2 = row(lab('外观'));
    [['auto', '跟随系统'], ['light', '亮色'], ['dark', '暗色']].forEach(function (it) {
      r2.appendChild(btn(lab(it[1]), modePref === it[0], function () { setMode(it[0]); }));
    });
    host.appendChild(r2);
    /* 强调色 */
    var r3 = row(lab('主题色'));
    var names = { green: '绿', blue: '蓝', purple: '紫', orange: '橙' };
    ACCENTS.forEach(function (name) {
      var sw = document.createElement('button');
      sw.type = 'button';
      sw.className = 'kitsw' + (name === accent ? ' on' : '');
      sw.setAttribute('data-sw', name);
      sw.title = lab(names[name]);
      sw.setAttribute('aria-label', lab(names[name]));
      sw.appendChild(document.createElement('i'));
      sw.addEventListener('click', function () { setAccent(name); });
      r3.appendChild(sw);
    });
    host.appendChild(r3);
  }
  var mounts = [];
  function renderPrefs() {
    for (var i = 0; i < mounts.length; i++) buildPrefs(mounts[i]);
  }

  /* ------------------------------------------------------------------ 对外接口 */
  function setLang(code) {
    if (LANGS.indexOf(code) < 0) return;
    lang = code;
    save(LKEY, code);
    /* 重译时 renderedLang 还是旧语言：translateText 靠它认出"现在屏上的是旧译文"，
       不会把旧译文当成新的中文原文。重译完再更新。 */
    retranslate();
    renderedLang = code;
    renderPrefs();
    try { window.dispatchEvent(new CustomEvent('amkit:lang', { detail: { lang: lang } })); } catch (e) {}
    if (typeof window.onAmkitLang === 'function') { try { window.onAmkitLang(lang); } catch (e) {} }
  }
  function setMode(pref) {
    if (['light', 'dark', 'auto'].indexOf(pref) < 0) return;
    modePref = pref;
    save(MKEY, pref);
    applyTheme();
    renderPrefs();
  }
  function setAccent(name) {
    if (ACCENTS.indexOf(name) < 0) return;
    accent = name;
    save(AKEY, name);
    applyTheme();
    renderPrefs();
  }

  var KIT = {
    lang: function () { return lang; },
    mode: function () { return mode(); },
    modePref: function () { return modePref; },
    accent: function () { return accent; },
    setLang: setLang, setMode: setMode, setAccent: setAccent,
    tr: tr,
    /* 给页面脚本用：把某个 CSS 变量读成实际颜色（canvas / SVG 需要真颜色值时） */
    color: function (name) {
      return getComputedStyle(document.documentElement).getPropertyValue('--' + name).trim();
    },
    untranslated: function () {
      var out = [];
      var tw = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, null, false), n;
      while ((n = tw.nextNode())) {
        if (CJK.test(n.nodeValue) && !(n.parentNode && SKIP.test(n.parentNode.nodeName))) out.push(n.nodeValue.trim());
      }
      return out;
    }
  };
  window.AMKIT = KIT;

  /* ------------------------------------------------------------------ 启动 */
  applyTheme();
  document.documentElement.lang = lang === 'zh' ? 'zh-CN' : lang;
  function start() {
    titleZh = document.title;
    var list = document.querySelectorAll('[data-kit-prefs]');
    for (var i = 0; i < list.length; i++) mounts.push(list[i]);
    renderPrefs();
    walk(document.body);
    if (titleZh) document.title = tr(titleZh);
    observe();
    try {
      window.matchMedia('(prefers-color-scheme: light)').addEventListener('change', function () {
        if (modePref === 'auto') applyTheme();
      });
    } catch (e) {}
  }
  /* 动态挂载点（设置弹窗里才出现的）也支持 */
  KIT.mount = function (el) {
    if (!el || mounts.indexOf(el) >= 0) return;
    mounts.push(el);
    buildPrefs(el);
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
