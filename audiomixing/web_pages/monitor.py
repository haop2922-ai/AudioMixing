"""监控页 HTML 生成（原 audiomixing/webui.py 的 monitor_html，旧入口继续转发）。"""

from __future__ import annotations


def monitor_html() -> str:
    """监控窗。谁给谁、走哪个通道、多少数据、延迟多少。"""
    return """<!doctype html>
<html lang="zh"><head><meta charset="utf-8">
<title>乐桥AUDIO MIXING 监控</title>
<script>
(function(){
  if(location.search.indexOf('embed=1')>=0)document.documentElement.classList.add('embed');
  var m = (location.search.match(/[?&]view=(text|graph)/) || [])[1] || 'graph';
  document.documentElement.setAttribute('data-monview', m);
})();
</script>
<!-- ★ favicon：2026-10-17 用户（图2）反馈监控窗「logo 不显示」。和主页面同款内联 SVG
     （蓝色渐变圆角方块 + 白 A），不引外部文件 —— 局域网里外链图片加载不出来，
     tools/check_ui_syntax.py 也会把 http(s) 外链判为不合格。 -->
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Cdefs%3E%3ClinearGradient id='g' x1='0' y1='0' x2='1' y2='1'%3E%3Cstop offset='0' stop-color='%2338bdf8'/%3E%3Cstop offset='1' stop-color='%236366f1'/%3E%3C/linearGradient%3E%3C/defs%3E%3Crect width='64' height='64' rx='14' fill='url(%23g)'/%3E%3Cpath fill='%23fff' fill-rule='evenodd' d='M32 13L50 51L41.4 51L38.3 44L25.7 44L22.6 51L14 51Z M32 25.5L27.4 36L36.6 36Z'/%3E%3C/svg%3E">
<style>
 :root{--bg:#0e1116;--card:#171c24;--line:#242c38;--fg:#e8edf5;--dim:#8b97a8;
       --ok:#3fb950;--warn:#d29922;--accent:#2f81f7}
 *{box-sizing:border-box}
 body{margin:0;background:var(--bg);color:var(--fg);
      font:14px/1.5 "Microsoft YaHei UI",system-ui,sans-serif}
 header{display:flex;align-items:center;gap:12px;padding:16px 20px 10px}
 h1{font-size:16px;margin:0;display:flex;align-items:center;gap:8px}
 /* ★ 2026-10-17：原来标题上只有一个绿点「●」，用户（图2）说 logo 不显示。
    这里换成和主页面同一套的蓝色渐变方块 + 白 A（品牌字形变了，方块里的字跟着改成 A）。 */
 .mark{width:22px;height:22px;border-radius:7px;flex:0 0 auto;
       background:linear-gradient(140deg,var(--acc),var(--acc2));
       display:grid;place-items:center;color:var(--on-acc);font-size:12px;font-weight:800}
 .dot{color:var(--ok)}
 .dim{color:var(--dim);font-size:12px}
 .tabs{display:flex;gap:6px;margin-left:6px}
 .tab{padding:4px 12px;border-radius:8px;background:rgba(var(--surf-rgb),.06);color:var(--fg);
      text-decoration:none;font-size:13px}
 .tab.on{background:var(--accent);color:var(--on-acc);font-weight:600}
 table{width:100%;border-collapse:collapse;margin:0 20px;width:calc(100% - 40px)}
 th,td{text-align:left;padding:10px 8px;border-bottom:1px solid var(--line);
       font-size:13px;vertical-align:top}
 th{color:var(--dim);font-weight:600;font-size:12px}
 .chip{display:inline-block;padding:2px 8px;border-radius:6px;background:rgba(var(--surf-rgb),.06);
       font-size:12px}
 .wifi{background:rgba(var(--acc-rgb),.18);color:var(--acc-fg)}
 .bt{background:rgba(var(--ok-rgb),.16);color:var(--ok-fg)}
 .p2p{background:rgba(var(--warn-rgb),.16);color:var(--warn-fg)}
 .zchip{background:rgba(var(--acc-rgb),.18);color:var(--acc-fg)}
 .num{font-family:Consolas,monospace}
 .disc{padding:2px 10px;border-radius:6px;border:1px solid rgba(var(--err-rgb),.45);background:rgba(var(--err-rgb),.12);
       color:var(--err-fg);cursor:pointer;font-size:12px}
 .empty{padding:30px 20px;color:var(--dim)}
 footer{padding:14px 20px;color:var(--dim);font-size:12px}
 /* ★ 2.59.22：监控页内置「图文结合」关系图。保留原设置页的关系图不动；
    这里用 8 方向折线（横/竖/45°斜）画实时流向，线上标实时速率与累计数据量。 */
 .monrel{margin:12px 20px 16px;padding:12px 14px;background:var(--card);
         border:1px solid var(--line);border-radius:12px}
 .monrel-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px}
 .monrel-head b{font-size:13px}
 .monrel-head .monrel-note{color:var(--dim);font-size:11.5px;flex:1;min-width:180px}
 .monbtn{padding:3px 10px;border-radius:6px;border:1px solid var(--line);
         background:rgba(var(--surf-rgb),.07);color:var(--fg);cursor:pointer;font-size:11.5px}
 .monbtn:hover{border-color:var(--acc)}
 #monMergeHint{position:fixed;z-index:60;display:none;pointer-events:none;padding:5px 9px;
   border-radius:8px;background:var(--card);border:1px solid var(--warn);color:var(--warn);
   font-size:12px;white-space:nowrap}
 #monToast{position:fixed;left:50%;bottom:26px;transform:translate(-50%,10px);z-index:80;
   padding:8px 14px;border-radius:10px;background:var(--card);border:1px solid var(--line);
   color:var(--fg);font-size:12.5px;opacity:0;pointer-events:none;transition:opacity .18s,transform .18s}
 #monToast.show{opacity:1;transform:translate(-50%,0)}
 #monToast.ok{border-color:rgba(var(--ok-rgb),.55)}
 #monToast.err{border-color:rgba(var(--err-rgb),.55)}
 #monRelWrap{position:relative;height:388px;overflow:hidden;border:1px solid var(--line);
   border-radius:12px;cursor:grab;
   background:
     radial-gradient(640px 280px at 10% 0%,rgba(var(--acc-rgb),.07),transparent),
     radial-gradient(560px 260px at 90% 100%,rgba(var(--acc2-rgb),.07),transparent),
     rgba(var(--surf-rgb),.02)}
 #monRelWrap.panning{cursor:grabbing}
 #monRelStage{position:absolute;left:0;top:0;width:1000px;height:400px;transform-origin:0 0}
 #monRelSvg{position:absolute;left:0;top:0;width:100%;height:100%;overflow:visible;z-index:1}
 #monRelNodes{position:absolute;left:0;top:0;width:100%;height:100%;pointer-events:none;z-index:2}
 .mon-zone{position:absolute;z-index:0;pointer-events:none;box-sizing:border-box;
   border:1.5px solid rgba(176,108,255,.62);border-radius:18px;
   background:rgba(176,108,255,.055);box-shadow:inset 0 0 34px rgba(176,108,255,.07)}
 .mon-zone-head{position:absolute;left:14px;top:0;transform:translateY(-50%);
   display:flex;align-items:baseline;gap:7px;max-width:calc(100% - 28px);
   padding:2px 10px;border-radius:999px;background:var(--bg2,var(--card));
   border:1px solid rgba(176,108,255,.55);color:#e6d2ff;font-size:11.5px;font-weight:650;
   white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
 .mon-zone-head span{color:var(--dim);font-size:10px;font-weight:400}
 .monrel-node{position:absolute;width:190px;height:104px;padding:7px 10px;border-radius:12px;
   background:var(--card);border:1px solid var(--line);pointer-events:auto;cursor:grab;
   user-select:none;overflow:visible;box-shadow:0 2px 8px rgba(0,0,0,.10);
   transition:border-color .15s,box-shadow .15s}
 .monrel-node:hover{border-color:var(--line2,var(--acc2));box-shadow:0 3px 14px rgba(0,0,0,.18)}
 .monrel-node.self{border-color:rgba(var(--acc-rgb),.55);
   background:linear-gradient(180deg,rgba(var(--acc-rgb),.12),rgba(var(--acc2-rgb),.06))}
 .monrel-node.bt{border-color:rgba(var(--ok-rgb),.42)}
 .monrel-node.zonemem{border-color:rgba(176,108,255,.58)}
 .monrel-node.off{opacity:.55}
 .monrel-node.dragging{cursor:grabbing;z-index:4;box-shadow:0 6px 20px rgba(0,0,0,.28)}
 .monrel-node.merge-ready{border-color:var(--warn);
   box-shadow:0 0 0 3px rgba(var(--warn-rgb),.25),0 0 18px rgba(var(--warn-rgb),.35)}
 /* 连线圆点：只有本机那两个能当拖拽起点（送在右、收在左）；其它可路由设备的圆点只是落点提示。 */
 .monrel-node .rk{position:absolute;top:50%;width:12px;height:12px;margin-top:-6px;border-radius:50%;
   background:var(--bg);border:2px solid var(--line2);pointer-events:auto;z-index:3}
 .monrel-node .rk.send{right:-7px;cursor:crosshair}
 .monrel-node .rk.recv{left:-7px;cursor:crosshair}
 .monrel-node .rk.drop{left:-7px;background:rgba(var(--surf-rgb),.05);border-color:var(--line)}
 .monrel-node .rk:hover{border-color:var(--acc);background:var(--acc)}
 .monrel-node.bt .rk,.monrel-node.zone .rk{display:none}
 .monrel-node.linking{cursor:crosshair}
 .mon-split{flex:0 0 auto;font-size:10px;line-height:1.4;padding:1px 6px;border-radius:7px;
   border:1px solid var(--line2);background:rgba(var(--surf-rgb),.06);color:var(--dim);cursor:pointer}
 .mon-split:hover{color:var(--warn);border-color:var(--warn)}
 .mn-top{display:flex;align-items:center;gap:8px;min-width:0}
 .mon-ico{width:28px;height:28px;border-radius:8px;display:grid;place-items:center;flex:0 0 auto}
 .mon-ico svg{width:18px;height:18px;display:block}
 .mon-ico.self{background:linear-gradient(140deg,var(--acc),var(--acc2));color:#fff;
   font-size:12px;font-weight:800}
 .mon-ico.lan{background:rgba(var(--acc-rgb),.16);color:var(--acc)}
 .mon-ico.bt{background:rgba(var(--ok-rgb),.16);color:var(--ok)}
 .mon-ico.bc{background:rgba(var(--warn-rgb),.16);color:var(--warn)}
 .mon-ico.zone{background:rgba(176,108,255,.18);color:#c79bff}
 .mn-name{min-width:0;flex:1}
 .mn-name b{display:block;font-size:12.5px;line-height:1.35;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
 .mn-name span{display:block;font-size:10px;line-height:1.35;color:var(--dim);
   white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
 .mn-badges{display:flex;gap:4px;align-items:center;height:17px;margin-top:4px;overflow:hidden}
 .mn-badge{display:inline-block;font-size:9.5px;line-height:15px;padding:0 6px;border-radius:999px;
   white-space:nowrap;border:1px solid var(--line);color:var(--dim);background:rgba(var(--surf-rgb),.05)}
 .mn-badge.zone{color:#d8b8ff;border-color:rgba(176,108,255,.55);background:rgba(176,108,255,.14)}
 .mn-badge.bt{color:var(--ok);border-color:rgba(var(--ok-rgb),.45);background:rgba(var(--ok-rgb),.12)}
 .mn-badge.out{color:var(--fg)}
 .mn-stats{margin-top:3px;font-family:ui-monospace,Consolas,monospace;font-size:10px;line-height:14.5px;color:var(--dim)}
 .mn-stats .rt{color:var(--fg)}
 .mn-meter{height:3px;margin-top:4px;border-radius:2px;background:rgba(var(--surf-rgb),.12);overflow:hidden}
 .mn-meter i{display:block;height:100%;width:0;background:linear-gradient(90deg,var(--acc),var(--ok));transition:width .25s}
 #monRelSvg .monln{fill:none;stroke-width:2.4;stroke-linecap:square;stroke-linejoin:miter;
   pointer-events:stroke;cursor:pointer}
 #monRelSvg .mon-ghost{fill:none;stroke:var(--accent);stroke-width:2.4;stroke-dasharray:5 5;
   pointer-events:none;opacity:.85}
 #monRelSvg .monln.wifi{stroke:var(--acc)}
 #monRelSvg .monln.bt{stroke:var(--ok)}
 #monRelSvg .monln.bc{stroke:var(--warn)}
 #monRelSvg .monln.zone{stroke:#b06cff}
 #monRelSvg .monln.clock{stroke:var(--dim)}
 #monRelSvg .monln.dashed{stroke-dasharray:7 5;opacity:.5}
 #monRelSvg .monln.nodata{opacity:.42}
 #monRelSvg .monln:hover{opacity:1;filter:brightness(1.25)}
 .monlabel{cursor:pointer}
 .monlabel rect{fill:var(--card);stroke:var(--line);stroke-width:1}
 .monlabel text{font-size:10px;fill:var(--fg);font-weight:600;font-family:"Microsoft YaHei UI",system-ui,sans-serif}
 .monlabel text.sub{font-size:9.5px;fill:var(--dim);font-weight:400}
 .monrel-legend{display:flex;gap:14px;flex-wrap:wrap;align-items:center;margin-top:8px;
   font-size:11px;color:var(--dim)}
 .monrel-legend .sw{display:inline-block;width:16px;height:3px;margin-right:5px;
   vertical-align:middle;border-radius:0}
 .monrel-legend .sw.wifi{background:var(--acc)}
 .monrel-legend .sw.bt{background:var(--ok)}
 .monrel-legend .sw.bc{background:var(--warn)}
 .monrel-legend .sw.zone{background:#b06cff}
 .monrel-legend .sw.dash{background:repeating-linear-gradient(90deg,var(--dim) 0 4px,transparent 4px 7px)}
 /* ★ 2.59.23：文字 / 图像二选一显示，不再把关系图和文字表同时完整堆出来。 */
 html[data-monview="graph"] table,
 html[data-monview="graph"] #empty,
 html[data-monview="graph"] #checks,
 html[data-monview="graph"] footer{display:none!important}
 html[data-monview="text"] #monRelCard{display:none!important}
 /* ★ 2026-12-18：嵌进控制台同一个壳（/monitor?embed=1）时只留内容，不再带自己的头/脚。 */
 html.embed,html.embed body{background:transparent}
 html.embed header,html.embed footer,html.embed details.kitdet{display:none}
 html.embed table{margin-top:10px}
 html.embed #checks{margin-bottom:14px}
</style>
<script src="/ui/kit-dict.js"></script>
<script src="/ui/kit-dict-extra.js"></script>
<script src="/ui/kit.js"></script>
</head>
<body>
<header>
  <h1><span class="mark">A</span>乐桥AUDIO MIXING</h1>
  <nav class="tabs">
    <a class="tab on" href="/?pane=monitor">监控</a>
    <a class="tab" href="/">控制台</a>
  </nav>
  <span class="dim" id="who"></span>
  <span class="dim" id="listenQ" style="font-size:12px"></span>
  <a id="dgLink" href="/?pane=diagnose"
     title="诊断报告页：可一键下载诊断包（zip），不用再全选复制"
     style="padding:4px 12px;border-radius:8px;background:rgba(var(--surf-rgb),.06);color:var(--fg);
            text-decoration:none">诊断</a>
  <!-- ★ 2026-10-20 用户：「监控模式右上角『放行防火墙』的左侧添一个『本机』激活按钮，
       就仅监控与本机有关的设备，而不是整个局域网的设备全部监控，同时在激活情况下隐藏时钟通道。
       不然看起来太乱了」——打开后只留"本机收发的那几路"，并把时钟通道藏起来（开关状态记在浏览器里，
       下次打开还是你上次选的那个）。 -->
  <button id="localOnly"
          title="只看和本机有关的设备：打开后只显示本机收发的那几路，并隐藏时钟通道（关掉则显示整屏）"
          style="padding:4px 12px;border-radius:8px;border:0;background:rgba(var(--surf-rgb),.08);color:var(--fg);
                 cursor:pointer">本机</button>
  <span style="margin-left:auto;display:flex;gap:8px">
    <button id="recover"
            title="蓝牙/WiFi 连上后没声音时点这里：重开所有播放端，等同在 Windows 声音里切换一次输出"
            style="padding:4px 12px;border-radius:8px;border:0;
                   background:rgba(var(--surf-rgb),.08);color:var(--fg);cursor:pointer">恢复声音</button>
    <button id="fw" title="点对点或广播不通时，多半是本机防火墙挡了入站。点这里清理旧版本规则，并为当前程序放行。"
            style="padding:4px 12px;border-radius:8px;border:0;
                   background:rgba(var(--surf-rgb),.08);color:var(--fg);cursor:pointer">放行防火墙</button>
  </span>
  <span class="dim" id="when"></span>
</header>
<section class="monrel" id="monRelCard">
  <div class="monrel-head">
    <b>设备关系图</b>
    <span class="monrel-note" id="monRelNote">拖本机圆点连到设备 = 建路由 · 点线删路由 · 拖两张设备卡重叠 = 合并 · Ctrl+滚轮缩放 / 空白处平移</span>
    <button id="monRelPurge" class="monbtn" title="删除对端身份确实不存在（旧 id / 脏数据）的路由；两端在线的活路由不受影响">清理失效路由</button>
    <button id="monRelFit" class="monbtn" title="恢复自动排布并把视图重置为完整显示">重排</button>
  </div>
  <div id="monRelWrap">
    <div id="monMergeHint">松开即合并为同一台设备</div>
    <div id="monRelStage">
      <div class="mon-zone" id="monRelZone" style="display:none"></div>
      <svg id="monRelSvg" xmlns="http://www.w3.org/2000/svg"></svg>
      <div id="monRelNodes"></div>
    </div>
  </div>
  <div class="monrel-legend">
    <span><i class="sw wifi"></i>Wi-Fi / 点对点</span>
    <span><i class="sw bt"></i>蓝牙</span>
    <span><i class="sw bc"></i>广播 / 收听</span>
    <span><i class="sw zone"></i>域（全双工）</span>
    <span><i class="sw dash"></i>暂无数据</span>
    <span class="dim">线越粗 · 实时速率越高</span>
  </div>
</section>
<div id="monToast"></div>
<table>
  <thead><tr><th>从谁</th><th>给谁</th><th>通道</th><th>状态</th>
  <th>数据量</th><th>速率</th><th>延迟</th><th></th></tr></thead>
  <tbody id="rows"></tbody>
</table>
<div class="empty" id="empty" style="display:none">现在没有任何数据在流动</div>

<section id="checks" style="margin:16px 20px 0;padding:14px 16px;background:var(--card);
        border:1px solid var(--line);border-radius:10px">
  <div style="display:flex;align-items:center;gap:10px;margin-bottom:8px">
    <b style="font-size:13px">网络自检</b>
    <button id="runChk" style="padding:3px 10px;border-radius:6px;border:0;
            background:rgba(var(--surf-rgb),.08);color:var(--fg);cursor:pointer">检查</button>
    <span class="dim" id="chkNote"></span>
  </div>
  <div style="display:none">
  </div>
  <div id="chkRows" class="dim" style="font-size:12px">还没有检查</div>
</section>
<footer id="foot"></footer>
<details class="kitdet" style="margin:6px 20px 22px">
  <summary>显示与语言</summary>
  <div data-kit-prefs style="margin-top:10px;max-width:760px"></div>
</details>
<script>
function fmtBytes(n){
  if(n === null || n === undefined) return '不计量';
  if(n < 1024) return n + ' B';
  if(n < 1048576) return (n/1024).toFixed(1) + ' KB';
  if(n < 1073741824) return (n/1048576).toFixed(1) + ' MB';
  return (n/1073741824).toFixed(2) + ' GB';
}
function cls(ch){ return ch === '蓝牙' ? 'bt' : (ch === '域' ? 'zchip' : (ch === '点对点' ? 'p2p' : 'wifi')); }
/* ★ 2026-10-20：「本机」这颗开关 —— 打开后只看和本机有关的那几路，并隐藏时钟通道。 */
var localOnly = (localStorage.getItem('am.monitor.localOnly') === '1');
function paintLocalOnly(){
  var b = document.getElementById('localOnly');
  b.className = localOnly ? 'on' : '';
  b.textContent = localOnly ? '✓ 本机' : '本机';
  b.style.background = localOnly ? 'var(--accent)' : 'rgba(var(--surf-rgb),.08)';
  b.style.color = localOnly ? 'var(--on-acc)' : 'var(--fg)';
  b.style.fontWeight = localOnly ? '600' : '400';
}
document.getElementById('localOnly').onclick = function(){
  localOnly = !localOnly;
  localStorage.setItem('am.monitor.localOnly', localOnly ? '1' : '0');
  paintLocalOnly();
  tick();
};
paintLocalOnly();      // 打开页面就按上次选的那一档画一次

/* ★ 2.59.23：控制台左栏「文字 / 图像」切换（只切显示，不重载页面）。 */
var monViewMode = (document.documentElement.getAttribute('data-monview') === 'text') ? 'text' : 'graph';
function monApplyViewMode(v){
  monViewMode = (v === 'text') ? 'text' : 'graph';
  document.documentElement.setAttribute('data-monview', monViewMode);
  if(monViewMode === 'graph'){
    setTimeout(function(){ try { if(monModel) monFitView(); } catch(e){} }, 30);
  }
}
window.addEventListener('message', function(ev){
  var d = ev && ev.data;
  if(d && typeof d === 'object' && d.type === 'am-monitor-view') monApplyViewMode(d.view);
});
monApplyViewMode(monViewMode);

/* ===== ★ 2.59.22：监控关系图（8 方向硬折线 + 图文结合 + 实时数据量） ===== */
var MON_W = 190, MON_H = 104, MON_GX = 170, MON_GY = 26, MON_PAD = 28;
var monModel = null, monUserPos = {}, monView = {x:0, y:0, k:1};
var monDrag = null, monPan = null, monHasView = false, monLastSig = '';
var monDragRoute = null, monMergeTarget = null, monEls = {}, monToastTimer = null;
var MON_COLOR = {wifi:'var(--acc)', bt:'var(--ok)', bc:'var(--warn)', zone:'#b06cff', clock:'var(--dim)'};

function monNorm(v){
  return String(v == null ? '' : v).trim().split(' ').filter(Boolean).join(' ').toLowerCase();
}
function monFmtRate(v){
  if(v == null || isNaN(v)) return '—';
  var n = Number(v);
  return (Math.abs(n) >= 100 ? Math.round(n) : n.toFixed(1)) + ' KB/s';
}
function monEsc(v){ return escHtml(v == null ? '' : v); }
function monToast(msg, kind){
  var el = document.getElementById('monToast');
  if(!el) return;
  el.textContent = msg || '';
  el.className = 'show' + (kind ? ' ' + kind : '');
  clearTimeout(monToastTimer);
  monToastTimer = setTimeout(function(){ el.className = ''; }, 2800);
}
async function monApi(path, body){
  var r = await fetch(path, {method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body || {})});
  var j = {};
  try { j = await r.json(); } catch(e){}
  if(!r.ok) throw new Error(j.error || ('HTTP ' + r.status));
  return j;
}
function monTextW(text, size){
  var w = 0, s = String(text || '');
  for(var i = 0; i < s.length; i++){
    w += s.charCodeAt(i) > 255 ? size : size * 0.58;
  }
  return w;
}
function monIcon(kind){
  if(kind === 'self') return '<span class="mon-ico self">A</span>';
  if(kind === 'bt') return '<span class="mon-ico bt"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M7 7l10 10-5 4V3l5 4L7 17"/></svg></span>';
  if(kind === 'bc') return '<span class="mon-ico bc"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 13v8"/><circle cx="12" cy="11" r="2"/><path d="M7.5 15.5a6.4 6.4 0 0 1 0-9"/><path d="M16.5 6.5a6.4 6.4 0 0 1 0 9"/><path d="M4.7 18.3a10.4 10.4 0 0 1 0-14.6"/><path d="M19.3 3.7a10.4 10.4 0 0 1 0 14.6"/></svg></span>';
  if(kind === 'zone') return '<span class="mon-ico zone"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 2.8l7.4 4.3v8.6L12 20 4.6 15.7V7.1z"/><circle cx="12" cy="11.5" r="2.5"/></svg></span>';
  return '<span class="mon-ico lan"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><rect x="6.5" y="2.5" width="11" height="19" rx="2.4"/><path d="M10 18.5h4"/><circle cx="12" cy="5.6" r="0.7" fill="currentColor"/></svg></span>';
}

function monBuildGraph(d, rows){
  var g = (d && d.graph && typeof d.graph === 'object') ? d.graph : {};
  var model = {nodes:{}, edges:[], routes:(g.routes || []).slice(), pos:{}, zone:null,
    aliases:{}, selfId:String(g.node_id || 'self') || 'self', peak:Number((d && d.local_peak) || 0)};
  var aliases = model.aliases;
  function reg(key, vals){
    (vals || []).forEach(function(v){
      var n = monNorm(v);
      if(n && !aliases[n]) aliases[n] = key;
    });
  }
  function addNode(key, kind, name, sub, opt){
    opt = opt || {};
    var n = {key:key, kind:kind || 'lan', name:String(name || '?'), sub:String(sub || ''),
      online:opt.online !== false, host:opt.host || '', zoneRole:'', zoneMember:false,
      zoneState:0, bt:false, btLink:'', observedBt:'', inRate:0, outRate:0,
      inBytes:0, outBytes:0, hasInBytes:false, hasOutBytes:false,
      activeIn:false, activeOut:false, id:'', mergeable:false, aliases:[],
      relationMerged:false, identityMerged:false};
    model.nodes[key] = n;
    return n;
  }
  function rememberAlias(key, vals){
    var n = model.nodes[key];
    if(!n) return;
    if(!n.aliases) n.aliases = [];
    var base = monNorm(n.name);
    (vals || []).forEach(function(v){
      var s = String(v == null ? '' : v).trim();
      if(!s || monNorm(s) === base) return;
      if(!n.aliases.some(function(a){ return monNorm(a) === monNorm(s); })) n.aliases.push(s);
    });
  }
  var selfName = String((g && g.name) || (d && d.node) || '本机');
  var selfNode = addNode('self', 'self', selfName, '本机', {online:true});
  selfNode.id = String(g.node_id || 'self');
  reg('self', [selfName, d && d.node, g && g.node_id, '本机', '本机声音', 'self']);

  (g.peers || []).forEach(function(p){
    if(!p || typeof p !== 'object' || !p.name && !p.node_id && !p.host) return;
    if(aliases[monNorm(p.name)] === 'self') return;
    var key = 'peer:' + (p.node_id || p.device_id || p.host || p.name);
    var n = model.nodes[key] || addNode(key, 'lan', p.name || p.node_id || '?',
      (p.host || '') + (p.online === false ? ' · 离线' : ''), {online:p.online !== false, host:p.host || ''});
    n.online = p.online !== false;
    n.host = p.host || '';
    n.id = String(p.node_id || p.device_id || p.host || '');
    n.mergeable = true;
    n.zoneOn = !!p.zone_on;
    n.zoneState = Number(p.zone_state || 0);
    n.zoneMode = String(p.zone_mode || '');
    n.zoneMaster = String(p.zone_master || '');
    n.zoneServer = !!p.zone_server;
    if(p.observed_bt_name) n.observedBt = String(p.observed_bt_name);
    reg(key, [p.node_id, p.device_id, p.short_id, p.name, p.host, p.observed_bt_name]
             .concat(p.bt_aliases || []).concat(p.alias_ids || []));
  });

  // ★ 2026-12-28：设置页关系图并入监控页 —— 人工合并（蓝牙 ↔ 局域网）记录必须在这里生效，
  //   否则在监控图里把蓝牙卡拖到设备卡上合并后刷新，还是两张卡。
  var relMergeBt = {};
  (g.relation_merges || []).forEach(function(m){
    if(!m) return;
    var bt = String(m.bt || '').trim();
    var pid = String(m.peer || '').trim();
    var ownerKey = pid ? (aliases[monNorm(pid)] || '') : '';
    if((!ownerKey || !model.nodes[ownerKey]) && pid){
      Object.keys(model.nodes).some(function(k){
        var n = model.nodes[k];
        if(n && n.id && String(n.id) === pid){ ownerKey = k; return true; }
        return false;
      });
    }
    if(!ownerKey || !model.nodes[ownerKey]) return;
    model.nodes[ownerKey].relationMerged = true;
    if(bt){
      relMergeBt[monNorm(bt)] = ownerKey;
      rememberAlias(ownerKey, [bt]);
      reg(ownerKey, [bt]);
    }
  });

  (g.bt || []).forEach(function(b){
    if(!b || !b.name) return;
    // ★ 2.59.23：蓝牙缓存里会有很多早已断开的配对记录（名字像设备但不在当前链路），
    //   和域/声音无关，不往监控关系图里塞；只保留当前连着/等媒体/仅通话的。
    var blink = String(b.link || '');
    if(blink !== 'connected' && blink !== 'hfp' && blink !== 'waiting') return;
    var nm = monNorm(b.name);
    var key = relMergeBt[nm] || aliases[nm];
    if(!key){
      Object.keys(model.nodes).some(function(k){
        var n = model.nodes[k];
        if(n && n.observedBt && monNorm(n.observedBt) === nm){ key = k; return true; }
        return false;
      });
    }
    if(key === 'self') return;
    if(key && model.nodes[key]){
      var owner = model.nodes[key];
      owner.bt = true;
      owner.btLink = String(b.link || '');
      if(b.link === 'connected') owner.online = true;
      rememberAlias(key, [b.name].concat(b.aliases || []));
      reg(key, [b.name].concat(b.aliases || []));
      return;
    }
    var bk = 'bt:' + nm;
    var bn = model.nodes[bk] || addNode(bk, 'bt', b.name,
      (b.address || '蓝牙') + (b.link === 'connected' ? '' : ' · 未连接'),
      {online:b.link === 'connected'});
    bn.bt = true;
    bn.btLink = String(b.link || '');
    bn.mergeable = true;
    reg(bk, [b.name, b.address].concat(b.aliases || []).concat(b.ids || []));
  });
  (g.identity_merges || []).forEach(function(m){
    if(!m) return;
    [m.keep, m.drop].concat(m.drop_ids || []).forEach(function(v){
      var k = aliases[monNorm(v)];
      if(k && model.nodes[k]) model.nodes[k].identityMerged = true;
    });
  });

  var z = (g.zone && typeof g.zone === 'object') ? g.zone : {};
  var zoneOn = !!z.on && !!z.in_domain;
  if(zoneOn){
    var mode = String(z.mode || '');
    var st = Number(z.state || 0);
    var isServer = !!z.server;
    var masterName = String(z.master_name || '');
    if(!masterName && z.master){
      (z.peers || []).forEach(function(r){
        if(String(r.node_id || '') === String(z.master)) masterName = String(r.name || '');
      });
    }
    model.zone = {mode:mode, state:st, server:isServer, port:Number(z.port || 0),
      title: mode === 'private' ? '域 · 私域' : '域 · 公域',
      sub: mode === 'private'
        ? ((isServer ? '本机主持' : ('加入 ' + (masterName || '私域'))) + ' · 端口 ' + Number(z.port || 0) + ' · 全双工')
        : '自动互通 · 全双工',
      members: 0, box:null};
    var selfNode = model.nodes.self;
    selfNode.zoneMember = true;
    selfNode.zoneState = st;
    selfNode.zoneRole = mode === 'private'
      ? ('域 · 私域 · ' + (isServer ? '服务端' : '成员') + ' · ' + (st === 2 ? '出声' : '激活'))
      : ('域 · 公域 · ' + (st === 2 ? '出声' : '激活'));
    var members = mode === 'private' ? (z.green || []) : (mode === 'public' ? (z.public_members || []) : []);
    members.forEach(function(r){
      if(!r || typeof r !== 'object') return;
      var key = aliases[monNorm(r.node_id)] || aliases[monNorm(r.host)] || aliases[monNorm(r.name)];
      if(key === 'self') return;
      if(!key || !model.nodes[key]){
        key = 'zone:' + monNorm(r.node_id || r.name || r.host);
        if(!model.nodes[key]){
          var zn = addNode(key, 'lan', r.name || r.node_id || '域内设备',
            (r.host || '') + (r.online === false ? ' · 离线' : ''),
            {online:r.online !== false, host:r.host || ''});
          zn.id = String(r.node_id || r.host || '');
          reg(key, [r.node_id, r.name, r.host]);
        }
      }
      var mn = model.nodes[key];
      if(!mn || mn.key === 'self') return;
      mn.zoneMember = true;
      mn.zoneState = Number(r.zone_state || 0);
      mn.zoneMode = mode;
      mn.zoneRole = mode === 'private'
        ? ('域 · 私域 · ' + (r.role === 'server' ? '服务端' : '成员') + ' · ' + (mn.zoneState === 2 ? '出声' : '激活'))
        : ('域 · 公域 · ' + (mn.zoneState === 2 ? '出声' : '激活'));
    });
  }

  function cleanText(s){
    var t = String(s == null ? '' : s).trim();
    if(!t) return '';
    var m = t.match(/^(?:公域|私域|域)内设备[（(](.+)[）)]$/);
    if(m) return m[1].trim();
    if(t === '公域内设备' || t === '私域内设备' || t === '域内设备') return '域内设备';
    if(t === '本机声音' || t === '本机') return 'self';
    if(t === '全网设备（广播）' || t === '全网设备') return '全网设备';
    return t;
  }
  function resolve(name, channel){
    var t = cleanText(name);
    if(!t) return null;
    if(t === 'self') return model.nodes.self;
    var key = aliases[monNorm(t)];
    if(key && model.nodes[key]) return model.nodes[key];
    if(t === '全网设备'){
      var vk = 'virtual:all';
      if(!model.nodes[vk]) addNode(vk, 'bc', '全网设备', '广播听众', {online:true});
      reg(vk, ['全网设备', '全网设备（广播）']);
      return model.nodes[vk];
    }
    if(t === '域内设备'){
      var dk = 'virtual:zone';
      if(!model.nodes[dk]) addNode(dk, 'zone', '域内设备', '全双工', {online:true});
      reg(dk, ['域内设备']);
      return model.nodes[dk];
    }
    var nk = 'dyn:' + monNorm(t);
    if(!model.nodes[nk]){
      addNode(nk, channel === '蓝牙' ? 'bt' : 'lan', t,
        channel === '蓝牙' ? '蓝牙链路' : '当前数据流', {online:true});
      reg(nk, [t]);
    }
    return model.nodes[nk];
  }
  function chClass(ch){
    if(ch === '蓝牙') return 'bt';
    if(ch === '广播') return 'bc';
    if(ch === '域') return 'zone';
    if(ch === '时钟') return 'clock';
    return 'wifi';
  }

  var grouped = {};
  (rows || []).forEach(function(f){
    if(!f || typeof f !== 'object') return;
    var ch = String(f.channel || '');
    if(ch === '时钟') return;
    var cls = chClass(ch);
    var a = resolve(f.from, ch), b = resolve(f.to, ch);
    if(!a || !b || a.key === b.key) return;
    var gk = a.key + '|' + b.key + '|' + cls;
    var e = grouped[gk];
    if(!e){
      e = grouped[gk] = {from:a.key, to:b.key, cls:cls, channel:ch,
        rate:0, bytes:0, hasRate:false, hasBytes:false, states:[], details:[], stopped:false,
        routes:[]};
    }
    if(f.route_id){
      String(f.route_id).split(',').forEach(function(rid){
        rid = rid.trim();
        if(rid && e.routes.indexOf(rid) < 0) e.routes.push(rid);
      });
    }
    if(f.rate_kbps != null && f.rate_kbps !== ''){ e.hasRate = true; e.rate += Number(f.rate_kbps) || 0; }
    if(f.bytes != null && f.bytes !== ''){ e.hasBytes = true; e.bytes += Number(f.bytes) || 0; }
    var stxt = String(f.state || '');
    if(stxt) e.states.push(stxt);
    if(f.detail) e.details.push(String(f.detail));
    if(/已停止|残留|离线|已失效/.test(stxt)) e.stopped = true;
  });

  Object.keys(grouped).forEach(function(gk){
    var e = grouped[gk];
    var st = e.states.join(' / ');
    var active = !e.stopped && ((e.hasRate && e.rate > 0.05) || (e.hasBytes && e.bytes > 0) || /正在|已到/.test(st));
    e.active = active;
    e.dashed = !active;
    var clsLabel = e.cls === 'bt' ? '蓝牙' : (e.cls === 'bc' ? '广播' : (e.cls === 'zone' ? '域' : 'Wi-Fi / 点对点'));
    var rateTxt;
    if(e.hasRate && (e.rate > 0.05 || active)) rateTxt = monFmtRate(e.rate);
    else if(active) rateTxt = '不计量';
    else if(/等待|未到/.test(st)) rateTxt = '等待媒体';
    else if(/已停止|残留/.test(st)) rateTxt = '已停止';
    else if(/离线/.test(st)) rateTxt = '离线';
    else rateTxt = '暂无数据';
    e.l1 = clsLabel + ' · ' + rateTxt;
    if(e.hasBytes && (e.bytes > 0 || active)) e.l2 = '累计 ' + fmtBytes(e.bytes);
    else if(active) e.l2 = '正在传输（不计量）';
    else if(st) e.l2 = st.length > 18 ? (st.slice(0, 18) + '…') : st;
    else e.l2 = '';
    var r = Math.max(0, Number(e.rate || 0));
    e.width = active ? Math.min(5, 2.4 + Math.log(1 + r) / Math.LN10 * 0.55) : 2.2;
    model.edges.push(e);
  });

  // ★ 2.59.23：域是全双工，一对设备只画一条线（双向箭头 + 双向合并数据），不再两条平行线。
  var rawEdges = model.edges.slice();
  var zoneGroups = {};
  rawEdges.forEach(function(e){
    if(e.cls !== 'zone') return;
    var zk = [e.from, e.to].sort().join('||');
    (zoneGroups[zk] = zoneGroups[zk] || []).push(e);
  });
  var mergedEdges = [], zoneUsed = {};
  rawEdges.forEach(function(e){
    if(e.cls !== 'zone'){ mergedEdges.push(e); return; }
    var zk = [e.from, e.to].sort().join('||');
    if(zoneUsed[zk]) return;
    zoneUsed[zk] = true;
    var grp = zoneGroups[zk] || [e];
    if(grp.length < 2){ mergedEdges.push(e); return; }
    var a = grp[0], b = grp[1];
    var sumRate = 0, sumBytes = 0, hasRate = false, hasBytes = false;
    var active = a.active || b.active;
    grp.forEach(function(x){
      if(x.hasRate){ hasRate = true; sumRate += x.rate; }
      if(x.hasBytes){ hasBytes = true; sumBytes += x.bytes; }
    });
    var m = {from:a.from, to:a.to, cls:'zone', channel:'域', both:true, lane:0,
      rate:sumRate, bytes:sumBytes, hasRate:hasRate, hasBytes:hasBytes,
      active:active, stopped:!!(a.stopped && b.stopped), dashed:!active,
      states:a.states.concat(b.states), details:a.details.concat(b.details)};
    m.width = active ? Math.min(5, 2.4 + Math.log(1 + sumRate) / Math.LN10 * 0.55) : 2.2;
    m.l1 = '域 · ' + (active ? ('双向 ' + monFmtRate(sumRate)) : '暂无数据');
    m.l2 = (hasBytes && (sumBytes > 0 || active))
      ? ('合计累计 ' + fmtBytes(sumBytes))
      : (active ? '正在传输（不计量）' : (a.l2 || b.l2 || ''));
    var an = model.nodes[a.from], bn = model.nodes[a.to];
    var an2 = model.nodes[b.from], bn2 = model.nodes[b.to];
    function dirText(x, u, v){
      return (u ? u.name : x.from) + ' → ' + (v ? v.name : x.to)
        + ' ｜ ' + x.l1 + (x.l2 ? (' ｜ ' + x.l2) : '');
    }
    m.tip = '域内全双工（一条线表示双向）：'
      + dirText(a, an, bn) + ' ｜ ' + dirText(b, an2, bn2);
    mergedEdges.push(m);
  });
  model.statsEdges = rawEdges;
  model.edges = mergedEdges;

  // 清理没有关系又离线的孤立节点（蓝牙缓存/旧设备残留不应占满关系图）
  var linked = {self:true};
  model.edges.forEach(function(e){ linked[e.from] = true; linked[e.to] = true; });
  Object.keys(model.nodes).forEach(function(k){
    if(k === 'self') return;
    var n = model.nodes[k];
    if(!linked[k] && !n.zoneMember && n.online === false){
      delete model.nodes[k];
    }
  });

  // 只连本机模式下：把跟本机无关的孤立卡片收掉（域成员仍算相关）
  if(typeof localOnly !== 'undefined' && localOnly){
    var keep = {self:true};
    model.edges.forEach(function(e){ keep[e.from] = true; keep[e.to] = true; });
    Object.keys(model.nodes).forEach(function(k){
      if(!keep[k] && !model.nodes[k].zoneMember) delete model.nodes[k];
    });
  }

  Object.keys(model.nodes).forEach(function(k){
    var n = model.nodes[k];
    n.inRate = n.outRate = n.inBytes = n.outBytes = 0;
    n.hasInBytes = n.hasOutBytes = false;
    n.activeIn = n.activeOut = false;
  });
  (model.statsEdges || model.edges).forEach(function(e){
    var a = model.nodes[e.from], b = model.nodes[e.to];
    if(!a || !b) return;
    if(e.hasRate && (e.rate > 0.05 || e.active)){ a.outRate += e.rate; b.inRate += e.rate; }
    if(e.hasBytes && (e.bytes > 0 || e.active)){
      a.outBytes += e.bytes; a.hasOutBytes = true;
      b.inBytes += e.bytes; b.hasInBytes = true;
    }
    if(e.active){ a.activeOut = true; b.activeIn = true; }
  });
  model.edges.forEach(function(e){
    if(e.both){
      if(e.routes && e.routes.length) e.tip = (e.tip || '') + ' ｜ 点这条线可删路由';
      return;
    }
    var an = model.nodes[e.from], bn = model.nodes[e.to];
    e.tip = (an ? an.name : e.from) + ' → ' + (bn ? bn.name : e.to)
      + ' ｜ ' + e.l1 + (e.l2 ? (' ｜ ' + e.l2) : '')
      + (e.details.length ? (' ｜ ' + e.details[0]) : '')
      + ((e.routes && e.routes.length) ? ' ｜ 点这条线可删路由' : '');
  });
  return model;
}

function monAssignLanes(model){
  var groups = {};
  model.edges.forEach(function(e){
    var k = [e.from, e.to].sort().join('||');
    (groups[k] = groups[k] || []).push(e);
  });
  Object.keys(groups).forEach(function(k){
    var arr = groups[k];
    if(arr.length === 1){ arr[0].lane = 0; return; }
    var dirs = {f:0, r:0};
    arr.forEach(function(e){ dirs[e.from < e.to ? 'f' : 'r']++; });
    var fi = 0, ri = 0;
    arr.forEach(function(e){
      var d = e.from < e.to ? 'f' : 'r';
      if(dirs.f && dirs.r){
        var idx = d === 'f' ? fi++ : ri++;
        e.lane = (d === 'f' ? -8 : 8) + (idx ? (d === 'f' ? -7 : 7) * idx : 0);
      } else {
        var i = d === 'f' ? fi++ : ri++;
        e.lane = i === 0 ? 0 : ((i % 2) ? 8 : -8) * Math.ceil(i / 2);
      }
    });
  });
}

function monLayout(model){
  var nodes = model.nodes;
  var relate = {};
  model.edges.forEach(function(e){
    relate[e.from] = relate[e.from] || {};
    relate[e.to] = relate[e.to] || {};
    if(e.from === 'self' && e.to !== 'self') relate[e.to].out = true;
    if(e.to === 'self' && e.from !== 'self') relate[e.from].in = true;
  });
  var left = [], right = [];
  Object.keys(nodes).forEach(function(k){
    if(k === 'self') return;
    var n = nodes[k], r = relate[k] || {};
    if(n.zoneMember || r.out) right.push(n);
    else if(r.in) left.push(n);
    else if(n.kind === 'bt') left.push(n);
    else if(n.kind === 'bc' || n.kind === 'zone') right.push(n);
    else left.push(n);
  });
  function sorter(a, b){
    if(!!a.zoneMember !== !!b.zoneMember) return a.zoneMember ? -1 : 1;
    if(a.online !== b.online) return a.online ? -1 : 1;
    return String(a.name).localeCompare(String(b.name), 'zh');
  }
  left.sort(sorter);
  var zMembers = right.filter(function(n){ return n.zoneMember; }).sort(sorter);
  var others = right.filter(function(n){ return !n.zoneMember; }).sort(sorter);
  right = zMembers.concat(others);

  var leftX = MON_PAD;
  var centerX = left.length ? (MON_PAD + MON_W + MON_GX) : MON_PAD;
  var rightX = centerX + MON_W + MON_GX;
  var y = MON_PAD, zTop = 0, zBottom = 0;
  zMembers.forEach(function(n, i){
    model.pos[n.key] = {x: rightX, y: y};
    if(i === 0) zTop = y;
    zBottom = y + MON_H;
    y += MON_H + MON_GY;
  });
  if(zMembers.length) y += 8;
  others.forEach(function(n){
    model.pos[n.key] = {x: rightX, y: y};
    y += MON_H + MON_GY;
  });
  var selfY;
  if(zMembers.length){
    selfY = Math.round((zTop + zBottom - MON_H) / 2);
  } else if(right.length){
    var rTop = model.pos[right[0].key].y;
    var rBot = model.pos[right[right.length - 1].key].y + MON_H;
    selfY = Math.round((rTop + rBot - MON_H) / 2);
  } else {
    selfY = MON_PAD + 48;
  }
  var selfCy = selfY + MON_H / 2;
  var lh = left.length ? (left.length * MON_H + (left.length - 1) * MON_GY) : 0;
  var ly = Math.round(selfCy - lh / 2);
  if(ly < MON_PAD || !left.length) ly = MON_PAD;
  left.forEach(function(n, i){
    model.pos[n.key] = {x: leftX, y: ly + i * (MON_H + MON_GY)};
  });
  model.pos.self = {x: centerX, y: selfY};
  // 自动排布签名：只用于判断"节点分组/位置变了"要不要重新适配视图；
  // 用户拖过的位置不参与，避免每次轮询把用户缩放/平移冲掉。
  model.autoSig = Object.keys(model.pos).sort().map(function(k){
    return k + ':' + model.pos[k].x + ',' + model.pos[k].y;
  }).join('|');

  Object.keys(model.pos).forEach(function(k){
    var up = monUserPos[k];
    if(up && isFinite(up.x) && isFinite(up.y)){
      model.pos[k] = {x: Math.round(up.x), y: Math.round(up.y)};
    }
  });

  var maxX = 0, maxY = 0;
  Object.keys(model.pos).forEach(function(k){
    if(!nodes[k]) return;
    var p = model.pos[k];
    maxX = Math.max(maxX, p.x + MON_W);
    maxY = Math.max(maxY, p.y + MON_H);
  });
  var hasVertical = model.edges.some(function(e){
    var a = model.pos[e.from], b = model.pos[e.to];
    return a && b && Math.abs(a.x - b.x) < 30;
  });
  model.W = Math.max(620, Math.round(maxX + MON_PAD + (hasVertical ? 150 : 0)));
  model.H = Math.max(210, Math.round(maxY + MON_PAD));

  if(model.zone){
    var keys = ['self'];
    Object.keys(nodes).forEach(function(k){ if(k !== 'self' && nodes[k].zoneMember) keys.push(k); });
    var minX = Infinity, minY = Infinity, mxx = -Infinity, mxy = -Infinity, cnt = 0;
    keys.forEach(function(k){
      var p = model.pos[k];
      if(!p || !nodes[k]) return;
      minX = Math.min(minX, p.x); minY = Math.min(minY, p.y);
      mxx = Math.max(mxx, p.x + MON_W); mxy = Math.max(mxy, p.y + MON_H);
      cnt++;
    });
    if(cnt){
      model.zone.box = {left: Math.max(4, minX - 16), top: Math.max(12, minY - 28),
        width: (mxx - minX) + 32, height: (mxy - minY) + 44};
      model.zone.members = cnt;
    }
  }
}

function monCleanPts(pts){
  var out = [];
  for(var i = 0; i < pts.length; i++){
    var p = [Number(pts[i][0]), Number(pts[i][1])];
    if(!isFinite(p[0]) || !isFinite(p[1])) continue;
    if(out.length){
      var last = out[out.length - 1];
      if(Math.abs(last[0] - p[0]) < 0.01 && Math.abs(last[1] - p[1]) < 0.01) continue;
    }
    out.push(p);
  }
  var changed = true;
  while(changed && out.length > 2){
    changed = false;
    for(var j = 1; j < out.length - 1; j++){
      var a = out[j - 1], b = out[j], c = out[j + 1];
      var dx1 = b[0] - a[0], dy1 = b[1] - a[1];
      var dx2 = c[0] - b[0], dy2 = c[1] - b[1];
      if(Math.abs(dx1 * dy2 - dy1 * dx2) < 0.01 && (dx1 * dx2 + dy1 * dy2) > 0){
        out.splice(j, 1); changed = true; break;
      }
    }
  }
  return out;
}
/* 只允许 8 个方向：水平、垂直、±45°斜。 */
function monOctPoints(x1, y1, x2, y2){
  var sx = x2 >= x1 ? 1 : -1;
  var adx = Math.abs(x2 - x1);
  var dy = y2 - y1, ady = Math.abs(dy), sy = dy >= 0 ? 1 : -1;
  if(adx < 0.001 && ady < 0.001) return [[x1, y1]];
  if(ady < 0.001 || adx < 0.001) return [[x1, y1], [x2, y2]];
  if(adx < 40){
    // 近乎同列：用横-竖-横绕过去，不画出歪斜率
    var xm = Math.round((x1 + x2) / 2);
    return monCleanPts([[x1, y1], [xm, y1], [xm, y2], [x2, y2]]);
  }
  // 不超过 adx 四分之一，保证向左/向右后不会倒折
  var lead = Math.min(46, adx * 0.26);
  var xa = x1 + sx * lead, xb = x2 - sx * lead;
  var gap = Math.abs(xb - xa);
  var pts = [[x1, y1]];
  if(ady <= gap){
    pts.push([xa, y1]);
    pts.push([xa + sx * ady, y2]);
    pts.push([x2, y2]);
  } else {
    var diag = gap / 2;
    pts.push([xa, y1]);
    if(diag > 0.001){
      pts.push([xa + sx * diag, y1 + sy * diag]);
      pts.push([xb - sx * diag, y2 - sy * diag]);
      pts.push([xb, y2]);
    } else {
      pts.push([xa, y2]);
    }
    pts.push([x2, y2]);
  }
  return monCleanPts(pts);
}

function monEdgePath(model, e){
  var a = model.pos[e.from], b = model.pos[e.to];
  if(!a || !b) return null;
  var lane = Number(e.lane || 0);
  var cyA = a.y + MON_H / 2, cyB = b.y + MON_H / 2;
  if(Math.abs(a.x - b.x) < 30){
    var cx = a.x + MON_W / 2 + lane;
    if(cyB >= cyA) return {pts:[[cx, a.y + MON_H], [cx, b.y]]};
    return {pts:[[cx, b.y + MON_H], [cx, a.y]]};
  }
  var rightward = b.x > a.x;
  var x1 = rightward ? a.x + MON_W : a.x;
  var y1 = cyA + lane;
  var x2 = rightward ? b.x : b.x + MON_W;
  var y2 = cyB + lane;
  var selfPos = model.pos.self;
  var touchesSelf = e.from === 'self' || e.to === 'self';
  if(!touchesSelf && selfPos && ((a.x < selfPos.x && b.x > selfPos.x) || (a.x > selfPos.x && b.x < selfPos.x))){
    var midY = ((cyA + cyB) / 2 < (selfPos.y + MON_H / 2)) ? (selfPos.y - 24) : (selfPos.y + MON_H + 24);
    var leftCh = selfPos.x - 28, rightCh = selfPos.x + MON_W + 28;
    var det;
    if(rightward){
      det = [[x1, y1], [leftCh, y1], [leftCh, midY], [rightCh, midY], [rightCh, y2], [x2, y2]];
    } else {
      det = [[x1, y1], [rightCh, y1], [rightCh, midY], [leftCh, midY], [leftCh, y2], [x2, y2]];
    }
    return {pts: monCleanPts(det)};
  }
  return {pts: monOctPoints(x1, y1, x2, y2)};
}

function monPolyMid(pts){
  var total = 0, i;
  for(i = 1; i < pts.length; i++){
    total += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
  }
  if(total <= 0) return {x:pts[0][0], y:pts[0][1], nx:0, ny:-1};
  var target = total / 2, acc = 0;
  for(i = 1; i < pts.length; i++){
    var a = pts[i - 1], b = pts[i];
    var dx = b[0] - a[0], dy = b[1] - a[1], len = Math.hypot(dx, dy);
    if(acc + len >= target && len > 0){
      var t = (target - acc) / len;
      var mx = a[0] + dx * t, my = a[1] + dy * t;
      var nx = -dy / len, ny = dx / len;
      if(Math.abs(dx) < 0.5 && Math.abs(dy) > 0.5){ nx = 1; ny = 0; }
      else if(ny > 0){ nx = -nx; ny = -ny; }
      return {x:mx, y:my, nx:nx, ny:ny};
    }
    acc += len;
  }
  return {x:pts[pts.length - 1][0], y:pts[pts.length - 1][1], nx:0, ny:-1};
}

function monArrowDefs(){
  var defs = '<defs>';
  [['wifi', 'var(--acc)'], ['bt', 'var(--ok)'], ['bc', 'var(--warn)'],
   ['zone', '#b06cff'], ['clock', 'var(--dim)']].forEach(function(it){
    defs += '<marker id="mon-arr-' + it[0] + '" viewBox="0 0 10 10" markerUnits="strokeWidth" markerWidth="6" markerHeight="6" refX="8.2" refY="5" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 Z" fill="' + it[1] + '"></path></marker>';
  });
  return defs + '</defs>';
}

function monEdgeSvg(model, e, idx){
  var path = monEdgePath(model, e);
  if(!path || !path.pts || path.pts.length < 2) return '';
  e.pts = path.pts;
  var d = path.pts.map(function(p, i){
    return (i ? 'L' : 'M') + p[0].toFixed(1) + ' ' + p[1].toFixed(1);
  }).join(' ');
  var cls = 'monln ' + e.cls + (e.dashed ? ' dashed nodata' : '');
  var width = Number(e.width || 2.4);
  var out = '<path data-i="' + idx + '" d="' + d + '" class="' + cls + '" stroke-width="' + width.toFixed(1)
    + '" marker-end="url(#mon-arr-' + e.cls + ')"'
    + (e.both ? (' marker-start="url(#mon-arr-' + e.cls + ')"') : '')
    + '><title>' + monEsc(e.tip || '') + '</title></path>';
  var mid = monPolyMid(path.pts);
  var vertical = Math.abs(mid.nx) > 0.9 && Math.abs(mid.ny) < 0.1;
  var mag = vertical ? (MON_W / 2 + 58) : (e.lane ? 21 : 17);
  var ox = mid.nx * mag, oy = mid.ny * mag;
  if(!vertical && e.lane > 0){ ox = -ox; oy = -oy; }
  var lines = [e.l1 || ''];
  if(e.l2) lines.push(e.l2);
  var tw = 0;
  lines.forEach(function(t, i){ tw = Math.max(tw, monTextW(t, i ? 9.5 : 10)); });
  var lw = Math.ceil(tw) + 14;
  var lh = lines.length > 1 ? 30 : 19;
  var cx = mid.x + ox, cy = mid.y + oy;
  var rx = Math.round(Math.max(4, Math.min(model.W - lw - 4, cx - lw / 2)));
  var ry = Math.round(Math.max(4, Math.min(model.H - lh - 4, cy - lh / 2)));
  out += '<g class="monlabel" data-i="' + idx + '"><rect x="' + rx + '" y="' + ry + '" width="' + lw + '" height="' + lh + '" rx="6"></rect>';
  out += '<text x="' + (rx + lw / 2) + '" y="' + (ry + 13) + '" text-anchor="middle">' + monEsc(e.l1 || '') + '</text>';
  if(e.l2) out += '<text class="sub" x="' + (rx + lw / 2) + '" y="' + (ry + 25.5) + '" text-anchor="middle">' + monEsc(e.l2) + '</text>';
  out += '</g>';
  return out;
}

function monPaintZone(model){
  var zEl = document.getElementById('monRelZone');
  if(!zEl) return;
  if(model.zone && model.zone.box){
    var b = model.zone.box;
    zEl.style.display = 'block';
    zEl.style.left = b.left + 'px';
    zEl.style.top = b.top + 'px';
    zEl.style.width = b.width + 'px';
    zEl.style.height = b.height + 'px';
    zEl.innerHTML = '<div class="mon-zone-head"><b>' + monEsc(model.zone.title) + '</b><span>'
      + monEsc(model.zone.members + ' 台 · ' + model.zone.sub) + '</span></div>';
  } else {
    zEl.style.display = 'none';
    zEl.innerHTML = '';
  }
}
function monPaintEdges(model){
  var svg = document.getElementById('monRelSvg');
  if(!svg) return;
  var parts = [monArrowDefs()];
  model.edges.forEach(function(e, i){ parts.push(monEdgeSvg(model, e, i)); });
  svg.innerHTML = parts.join('');
  monPaintZone(model);
}
function monPaintStage(model){
  var stage = document.getElementById('monRelStage');
  if(!stage) return;
  stage.style.width = model.W + 'px';
  stage.style.height = model.H + 'px';
}
function monPaintNodes(model){
  var box = document.getElementById('monRelNodes');
  if(!box) return;
  box.innerHTML = Object.keys(model.nodes).map(function(k){
    var n = model.nodes[k], p = model.pos[k];
    if(!p) return '';
    var cls = 'monrel-node';
    if(n.kind === 'self') cls += ' self';
    if(n.kind === 'bt') cls += ' bt';
    if(n.zoneMember) cls += ' zonemem';
    if(n.online === false) cls += ' off';
    var badges = '';
    if(n.zoneRole) badges += '<span class="mn-badge zone">' + monEsc(n.zoneRole) + '</span>';
    if(n.bt) badges += '<span class="mn-badge bt">蓝牙</span>';
    if(n.kind === 'bc') badges += '<span class="mn-badge">广播</span>';
    if(!badges) badges = '<span class="mn-badge">' + (n.online === false ? '离线' : (n.kind === 'self' ? '本机' : '在线')) + '</span>';
    var sub = n.sub || (n.kind === 'self' ? '本机' : '');
    var outRate = (n.outRate > 0 || n.activeOut) ? monFmtRate(n.outRate) : '—';
    var inRate = (n.inRate > 0 || n.activeIn) ? monFmtRate(n.inRate) : '—';
    var outTot = n.hasOutBytes ? fmtBytes(n.outBytes) : '—';
    var inTot = n.hasInBytes ? fmtBytes(n.inBytes) : '—';
    var metered = n.hasOutBytes || n.hasInBytes || n.outRate > 0 || n.inRate > 0;
    var flowing = n.activeIn || n.activeOut;
    var statHtml;
    if(!metered && flowing){
      statHtml = '<div class="mn-stats">正在传输（不计量）</div>'
        + '<div class="mn-stats">' + (n.kind === 'bt' ? '蓝牙音频已到本机' : (n.kind === 'bc' ? '广播 / 收听中' : '实时流动中')) + '</div>';
    } else if(!metered){
      statHtml = '<div class="mn-stats">' + (n.online === false ? '离线 · 无数据' : '当前没有数据流') + '</div>';
    } else {
      statHtml = '<div class="mn-stats"><span class="rt">↑ ' + outRate + '</span>　<span class="rt">↓ ' + inRate + '</span></div>'
        + '<div class="mn-stats">发 ' + outTot + ' · 收 ' + inTot + '</div>';
    }
    var meter = n.kind === 'self'
      ? '<div class="mn-meter" title="本机输出电平"><i style="width:'
        + Math.max(0, Math.min(100, Math.round(Number(model.peak || 0) * 100))) + '%"></i></div>' : '';
    var ports = '';
    if(n.kind === 'self'){
      ports = '<span class="rk send" title="从这儿拖到某台设备 = 把这台电脑的声音送给它（主动发）"></span>'
        + '<span class="rk recv" title="从这儿拖到某台设备 = 收听那台设备送来的声音"></span>';
    } else if(n.mergeable && n.kind !== 'bt' && k.indexOf('zone:') !== 0){
      ports = '<span class="rk drop" title="把本机圆点拖到这儿 = 建路由；把另一张设备卡拖到这儿 = 合并"></span>';
    }
    var splitBtn = '';
    if(n.kind !== 'self' && (n.relationMerged || n.identityMerged)){
      splitBtn = '<button class="mon-split" data-split-key="' + monEsc(k) + '" data-split-name="'
        + monEsc(n.name) + '" title="把合并过的两半恢复成两张卡">拆开</button>';
    }
    var shownNames = [n.name].concat(n.aliases || []).filter(Boolean);
    var fullName = shownNames.join(' / ');
    var subText = n.relationMerged
      ? ((sub ? sub + ' · ' : '') + '含蓝牙链路')
      : (sub || '');
    return '<div class="' + cls + '" data-key="' + monEsc(k) + '" style="left:' + p.x + 'px;top:' + p.y + 'px" title="'
      + monEsc(fullName + (subText ? ' · ' + subText : '')) + '">'
      + '<div class="mn-top">' + monIcon(n.kind) + '<div class="mn-name"><b>' + monEsc(n.name)
      + '</b><span>' + monEsc(subText) + '</span></div>' + splitBtn + '</div>'
      + '<div class="mn-badges">' + badges + '</div>' + statHtml + meter + ports + '</div>';
  }).join('');
  monEls = {};
  Array.prototype.forEach.call(box.querySelectorAll('.monrel-node'), function(el){
    monEls[el.getAttribute('data-key')] = el;
  });
}
function monApplyView(){
  var stage = document.getElementById('monRelStage');
  if(stage) stage.style.transform = 'translate(' + monView.x + 'px,' + monView.y + 'px) scale(' + monView.k + ')';
}
function monFitView(){
  var wrap = document.getElementById('monRelWrap');
  if(!wrap || !monModel) return;
  var w = wrap.clientWidth || 600, h = wrap.clientHeight || 380;
  var k = Math.min(1, (w - 16) / Math.max(1, monModel.W), (h - 16) / Math.max(1, monModel.H));
  k = Math.max(0.35, k);
  monView.k = k;
  monView.x = Math.round((w - monModel.W * k) / 2);
  monView.y = Math.round((h - monModel.H * k) / 2);
  monApplyView();
}
function renderMonRel(d, rows){
  if(monDrag || monPan || monDragRoute) return;
  try{
    var model = monBuildGraph(d, rows);
    monAssignLanes(model);
    monLayout(model);
    monModel = model;
    monPaintStage(model);
    monPaintNodes(model);
    monPaintEdges(model);
    var sig = model.autoSig || Object.keys(model.nodes).sort().join('|');
    if(!monHasView || sig !== monLastSig){
      monLastSig = sig;
      monHasView = true;
      monFitView();
    }
  }catch(err){
    var note = document.getElementById('monRelNote');
    if(note) note.textContent = '关系图渲染失败：' + err;
  }
}
function monRepaint(){
  if(!monModel) return;
  monPaintStage(monModel);
  monPaintNodes(monModel);
  monPaintEdges(monModel);
}
async function monRefreshSoon(){
  try { await tick(); } catch(e){}
}
function monNodeName(key){
  var n = monModel && monModel.nodes[key];
  return n ? (n.name || key) : key;
}
function monCanMergeNode(n){
  return !!(n && n.mergeable && n.key !== 'self');
}
function monClearMergeHighlight(){
  monMergeTarget = null;
  Object.keys(monEls).forEach(function(k){
    if(monEls[k]) monEls[k].classList.remove('merge-ready');
  });
  var hint = document.getElementById('monMergeHint');
  if(hint) hint.style.display = 'none';
}
function monFindMergeTarget(key){
  var src = monEls[key];
  if(!src || !monModel) return '';
  var a = src.getBoundingClientRect();
  if(!a.width || !a.height) return '';
  var best = '', bestRatio = 0;
  Object.keys(monModel.nodes).forEach(function(k){
    if(k === key) return;
    var n = monModel.nodes[k];
    if(!monCanMergeNode(n)) return;
    var el = monEls[k];
    if(!el || !el.getBoundingClientRect) return;
    var b = el.getBoundingClientRect();
    if(!b.width || !b.height) return;
    var w = Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left));
    var h = Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));
    var area = w * h;
    var smaller = Math.max(1, Math.min(a.width * a.height, b.width * b.height));
    var ratio = area / smaller;
    if(ratio >= 0.25 && ratio > bestRatio){ best = k; bestRatio = ratio; }
  });
  return best;
}
function monHitNode(clientX, clientY){
  var best = '', bestD = Infinity;
  Object.keys(monEls).forEach(function(k){
    var el = monEls[k];
    if(!el || !el.getBoundingClientRect) return;
    var r = el.getBoundingClientRect();
    if(!r.width || !r.height) return;
    var dx = Math.max(r.left - clientX, 0, clientX - r.right);
    var dy = Math.max(r.top - clientY, 0, clientY - r.bottom);
    if(dx === 0 && dy === 0){ best = k; bestD = 0; return; }
    if(bestD === 0) return;
    var d = Math.sqrt(dx * dx + dy * dy);
    if(d < bestD){ bestD = d; best = k; }
  });
  return bestD <= 36 ? best : '';
}
function monDrawGhost(){
  var svg = document.getElementById('monRelSvg');
  if(!svg || !monModel) return;
  var old = svg.querySelector('.mon-ghost');
  if(old && old.parentNode) old.parentNode.removeChild(old);
  if(!monDragRoute) return;
  var p = monModel.pos.self;
  if(!p) return;
  var y = p.y + MON_H / 2;
  var x1 = monDragRoute.mode === 'send' ? (p.x + MON_W) : p.x;
  var pts = monOctPoints(x1, y, monDragRoute.x, monDragRoute.y);
  if(!pts || pts.length < 2) return;
  var d = pts.map(function(q, i){
    return (i ? 'L' : 'M') + q[0].toFixed(1) + ' ' + q[1].toFixed(1);
  }).join(' ');
  var path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.setAttribute('class', 'mon-ghost');
  path.setAttribute('d', d);
  svg.appendChild(path);
}
async function monCreateRoute(fromKey, toKey){
  if(!monModel) return;
  var a = monModel.nodes[fromKey], b = monModel.nodes[toKey];
  if(!a || !b || fromKey === toKey) return;
  if(monModel.zone && monModel.zone.box){
    monToast('域内设备自动互通，不需要点对点路由；请先到「域」页退出或关闭域', 'err');
    return;
  }
  if(a.kind === 'bt' || b.kind === 'bt'){
    monToast('蓝牙是点对点的物理链路，不能当路由端点：请到蓝牙卡片操作', 'err');
    return;
  }
  if(!a.id || !b.id || String(fromKey).indexOf('virtual:') === 0
      || String(toKey).indexOf('virtual:') === 0
      || String(fromKey).indexOf('dyn:') === 0 || String(toKey).indexOf('dyn:') === 0){
    monToast('这台设备还没上报过节点 id（等它发一次信标再来拖）', 'err');
    return;
  }
  function endMatch(node, v){
    v = String(v);
    if(v === '*' || !v) return false;
    if(node.key === 'self') return v === 'self' || v === String(node.id);
    return !!node.id && v === String(node.id);
  }
  var already = (monModel.routes || []).some(function(r){
    var f = [].concat(r.from || []).map(String), t = [].concat(r.to || []).map(String);
    return f.length === 1 && t.length === 1 && endMatch(a, f[0]) && endMatch(b, t[0]);
  });
  if(already){
    monToast(a.name + ' → ' + b.name + ' 这条线已经有了', 'ok');
    return;
  }
  try{
    var r = await monApi('/api/routes/add', {route:{from:[a.id], to:[b.id], codec:'pcm_s16', gain:1.0}});
    if(r && r.ok === false) throw new Error(r.error || r.reason || '建路由失败');
    monToast('已建路由：' + a.name + ' 送给 ' + b.name, 'ok');
    await monRefreshSoon();
  }catch(e){
    monToast('建路由失败：' + (e && e.message || e), 'err');
  }
}
async function monDeleteEdge(e){
  if(!e) return;
  var text = monNodeName(e.from) + ' → ' + monNodeName(e.to);
  if(e.cls === 'bt'){
    monToast('蓝牙是物理链路，不能当路由删除；请到蓝牙卡片断开或关闭', 'err');
    return;
  }
  if(e.cls === 'bc'){
    monToast('这条是广播 / 收听关系：请到「广播」那页把开关关掉', 'err');
    return;
  }
  if(e.cls === 'zone'){
    monToast('这条是域成员关系：请到「域」页退出私域或关闭域', 'err');
    return;
  }
  var rids = (e.routes || []).slice();
  if(!rids.length){
    monToast('这条线不是本机建的路由，删不掉（它由对方那台管）', 'err');
    return;
  }
  var NL = String.fromCharCode(10);
  var msg = rids.length > 1 ? ('删掉这条线上的 ' + rids.length + ' 条路由吗？' + NL + text)
    : ('删掉这条路由吗？' + NL + text);
  if(!window.confirm(msg)) return;
  try{
    for(var i = 0; i < rids.length; i++){
      var r = await monApi('/api/routes/delete', {id: rids[i]});
      if(r && r.ok === false) throw new Error(r.error || r.reason || '删除失败');
    }
    monToast(rids.length > 1 ? ('已删掉 ' + rids.length + ' 条路由') : ('已删掉 ' + text), 'ok');
    await monRefreshSoon();
  }catch(e2){
    monToast('删除失败：' + (e2 && e2.message || e2), 'err');
  }
}
async function monMergeDrop(aKey, bKey){
  var a = monModel && monModel.nodes[aKey];
  var b = monModel && monModel.nodes[bKey];
  if(!a || !b){ monRepaint(); return; }
  if(!monCanMergeNode(a) || !monCanMergeNode(b)){ monRepaint(); return; }
  var NL = String.fromCharCode(10, 10);
  var msg = '把「' + a.name + '」和「' + b.name + '」合并为同一台设备？' + NL
    + '合并后：图上一张卡、共用路由入口；不会再出现"同一台手机两条线"。' + String.fromCharCode(10)
    + '随时可以在卡片上的「拆开」恢复成两张卡。' + NL + '确定合并吗？';
  if(!window.confirm(msg)){ monRepaint(); return; }
  try{
    var r = await monApi('/api/relation/merge', {a:aKey, b:bKey, a_name:a.name, b_name:b.name});
    if(r && r.ok === false) throw new Error(r.reason || '合并失败');
    monToast('已合并：' + a.name + ' ↔ ' + b.name, 'ok');
    await monRefreshSoon();
  }catch(e){
    monToast('合并失败：' + (e && e.message || e), 'err');
    monRepaint();
  }
}
async function monSplitIdentity(key, name){
  if(!window.confirm('把「' + (name || key) + '」拆开成独立的设备？'
      + String.fromCharCode(10, 10) + '只撤销面板上的合并；路由一条都不会删。')) return;
  try{
    var r = await monApi('/api/relation/split', {key:key, name:name || ''});
    if(r && r.ok === false) throw new Error(r.reason || '没有找到这条合并记录');
    delete monUserPos[key];
    monToast('已拆开：' + (name || key), 'ok');
    await monRefreshSoon();
  }catch(e){
    monToast('拆开失败：' + (e && e.message || e), 'err');
  }
}
async function monPurgeStale(){
  try{
    var r = await monApi('/api/routes/purge-stale', {});
    var n = Number((r && r.count) || 0);
    monToast(n ? ('已清理 ' + n + ' 条失效路由') : '没有失效路由需要清理', 'ok');
    await monRefreshSoon();
  }catch(e){
    monToast('清理失效路由失败：' + (e && e.message || e), 'err');
  }
}
function monInitEvents(){
  var wrap = document.getElementById('monRelWrap');
  if(!wrap || wrap.getAttribute('data-init')) return;
  wrap.setAttribute('data-init', '1');
  function stagePoint(ev){
    var r = wrap.getBoundingClientRect();
    return {x:(ev.clientX - r.left - monView.x) / monView.k,
            y:(ev.clientY - r.top - monView.y) / monView.k};
  }
  wrap.addEventListener('wheel', function(ev){
    if(!ev.ctrlKey) return;
    ev.preventDefault();
    var r = wrap.getBoundingClientRect();
    var cx = (ev.clientX - r.left - monView.x) / monView.k;
    var cy = (ev.clientY - r.top - monView.y) / monView.k;
    var k = Math.max(0.35, Math.min(2.4, monView.k * (ev.deltaY < 0 ? 1.12 : 1 / 1.12)));
    monView.k = k;
    monView.x = ev.clientX - r.left - cx * k;
    monView.y = ev.clientY - r.top - cy * k;
    monApplyView();
  }, {passive:false});
  wrap.addEventListener('mousedown', function(ev){
    if(ev.button !== 0) return;
    if(ev.target.closest && ev.target.closest('.mon-split')) return;
    var nodeEl = ev.target.closest ? ev.target.closest('.monrel-node') : null;
    if(nodeEl && monModel){
      var key = nodeEl.getAttribute('data-key');
      var port = ev.target.closest ? ev.target.closest('.rk') : null;
      var sp = stagePoint(ev);
      if(port && key === 'self' && (port.classList.contains('send') || port.classList.contains('recv'))){
        monDragRoute = {mode: port.classList.contains('send') ? 'send' : 'recv', x:sp.x, y:sp.y};
        nodeEl.classList.add('linking');
        monDrawGhost();
        ev.preventDefault();
        return;
      }
      if(port) return;   // 落点圆点只做提示，不拖动卡片
      var p = monModel.pos[key];
      if(!p) return;
      monDrag = {key:key, ox:sp.x - p.x, oy:sp.y - p.y, el:nodeEl};
      nodeEl.classList.add('dragging');
      ev.preventDefault();
      return;
    }
    monPan = {sx:ev.clientX, sy:ev.clientY, vx:monView.x, vy:monView.y};
    wrap.classList.add('panning');
    ev.preventDefault();
  });
  document.addEventListener('mousemove', function(ev){
    if(monPan){
      monView.x = monPan.vx + (ev.clientX - monPan.sx);
      monView.y = monPan.vy + (ev.clientY - monPan.sy);
      monApplyView();
      return;
    }
    if(monDragRoute && monModel){
      var sr = stagePoint(ev);
      monDragRoute.x = sr.x;
      monDragRoute.y = sr.y;
      monDrawGhost();
      return;
    }
    if(!monDrag || !monModel) return;
    var sp = stagePoint(ev);
    var x = Math.max(2, Math.min(monModel.W - MON_W - 2, sp.x - monDrag.ox));
    var y = Math.max(2, Math.min(monModel.H - MON_H - 2, sp.y - monDrag.oy));
    var p = monModel.pos[monDrag.key];
    if(!p) return;
    p.x = Math.round(x); p.y = Math.round(y);
    monUserPos[monDrag.key] = {x:p.x, y:p.y};
    if(monDrag.el){ monDrag.el.style.left = p.x + 'px'; monDrag.el.style.top = p.y + 'px'; }
    monLayout(monModel);
    monPaintStage(monModel);
    monPaintEdges(monModel);
    var dragged = monModel.nodes[monDrag.key];
    var mt = monCanMergeNode(dragged) ? monFindMergeTarget(monDrag.key) : '';
    if(mt !== monMergeTarget){
      monClearMergeHighlight();
      monMergeTarget = mt;
      if(mt && monEls[mt]) monEls[mt].classList.add('merge-ready');
    }
    var hint = document.getElementById('monMergeHint');
    if(hint){
      if(monMergeTarget){
        hint.textContent = '松开即把「' + monNodeName(monMergeTarget) + '」合并为同一台设备';
        hint.style.display = 'block';
        hint.style.left = (ev.clientX + 12) + 'px';
        hint.style.top = (ev.clientY + 12) + 'px';
      } else {
        hint.style.display = 'none';
      }
    }
  });
  document.addEventListener('mouseup', function(ev){
    if(monPan){ monPan = null; wrap.classList.remove('panning'); return; }
    if(monDragRoute){
      var dr = monDragRoute;
      monDragRoute = null;
      var svg = document.getElementById('monRelSvg');
      var ghost = svg ? svg.querySelector('.mon-ghost') : null;
      if(ghost && ghost.parentNode) ghost.parentNode.removeChild(ghost);
      Object.keys(monEls).forEach(function(k){ if(monEls[k]) monEls[k].classList.remove('linking'); });
      var toKey = monHitNode(ev.clientX, ev.clientY);
      if(toKey && toKey !== 'self'){
        if(dr.mode === 'recv') monCreateRoute(toKey, 'self'); else monCreateRoute('self', toKey);
      } else {
        monPaintEdges(monModel);
      }
      return;
    }
    if(monDrag){
      var fromKey = monDrag.key;
      var target = monMergeTarget;
      if(monDrag.el) monDrag.el.classList.remove('dragging');
      monDrag = null;
      monClearMergeHighlight();
      if(target && target !== fromKey){
        monMergeDrop(fromKey, target);
      } else {
        monRepaint();
      }
    }
  });
  var fit = document.getElementById('monRelFit');
  if(fit) fit.addEventListener('click', function(){
    monUserPos = {};
    if(!monModel) return;
    monLayout(monModel);
    monPaintStage(monModel);
    monPaintNodes(monModel);
    monPaintEdges(monModel);
    monFitView();
  });
  var purge = document.getElementById('monRelPurge');
  if(purge) purge.addEventListener('click', function(){ monPurgeStale(); });
  var svgBox = document.getElementById('monRelSvg');
  if(svgBox) svgBox.addEventListener('click', function(ev){
    var hit = ev.target.closest ? ev.target.closest('[data-i]') : null;
    if(!hit || !monModel) return;
    var idx = parseInt(hit.getAttribute('data-i'), 10);
    if(isFinite(idx) && monModel.edges[idx]) monDeleteEdge(monModel.edges[idx]);
  });
  var nodeBox = document.getElementById('monRelNodes');
  if(nodeBox) nodeBox.addEventListener('click', function(ev){
    var btn = ev.target.closest ? ev.target.closest('.mon-split') : null;
    if(!btn) return;
    ev.preventDefault();
    ev.stopPropagation();
    monSplitIdentity(btn.getAttribute('data-split-key'), btn.getAttribute('data-split-name'));
  });
}
monInitEvents();

async function tick(){
  try{
    const d = await (await fetch('/api/monitor', {cache:'no-store'})).json();
    document.getElementById('who').textContent = d.node || '';
    // ★ 2.46.12：手机网页版听众当前档位 + 实际码率（服务端口径，不是猜的）。
    const lq = d.listen_quality || {};
    const lf = lq.format || {};
    const lqEl = document.getElementById('listenQ');
    if(lqEl){
      lqEl.textContent = lf.rate
        ? ('手机听众：' + (lf.label || lq.local || '') + ' · '
           + (lf.rate / 1000) + 'kHz/' + (lf.channels === 2 ? '立体声' : '单声道')
           + ' · ' + lf.kbps + 'KB/s')
        : '';
    }
    document.getElementById('when').textContent = '更新于 ' + new Date().toLocaleTimeString();
    let rows = d.flows || [];
    if(localOnly){
      /* 只留"本机收发的那几路"：其它设备之间的来往一律不显示；时钟通道（对端↔时钟对齐）也藏起来。
         ★ 2026-10-21 用户现场：打开「本机」后，唯一那行「手机 → 本机（蓝牙）」整行消失。
           原因是 /api/monitor 的本地端写的是字面量「本机」/「本机声音」，而这里只拿
           节点名（d.node）去比 —— 所有入向流都会被误判成"和本机无关"。
           本地端必须把节点名和这几种写法都认成本机。 */
      const me = String(d.node || '');
      const isLocalEnd = function(v){
        const s = String(v || '');
        return s === me || s === '本机' || s === '本机声音' || s === 'self';
      };
      rows = rows.filter(function(f){
        if(String(f.channel || '') === '时钟') return false;
        return isLocalEnd(f.from) || isLocalEnd(f.to);
      });
    }
    document.getElementById('empty').style.display = rows.length ? 'none' : 'block';
    try { renderMonRel(d, rows); } catch (e) { console.error('关系图：', e); }
    document.getElementById('rows').innerHTML = rows.map(f => `
      <tr>
        <td>${f.from || ''}</td>
        <td>${f.to || ''}</td>
        <td><span class="chip ${cls(f.channel)}">${f.channel || ''}</span></td>
        <td>${f.state || ''}${f.detail ? '<div class="dim">' + f.detail + '</div>' : ''}</td>
        <td class="num">${fmtBytes(f.bytes)}</td>
        <td class="num">${f.rate_kbps == null ? '-' : f.rate_kbps + ' KB/s'}</td>
        <td class="num">${f.latency_ms == null ? '-' : f.latency_ms + ' ms'}</td>
        <td>${f.repair ? '<button class="disc" data-kind="repair" data-id="' +
             (f.repair_id || f.route_id || '') + '" title="把这条失效路由改指向当前唯一在线的对端（会先备份配置）">' +
             (f.repair_action || '一键修复') + '</button> ' : ''}${f.disconnect ?
             '<button class="disc" data-kind="' + f.disconnect +
             '" data-id="' + (f.disconnect_id || f.route_id || '') + '" title="' +
             (f.hint || '断开') + '">' + (f.action || '断开') + '</button>' : ''}</td>
      </tr>`).join('');
    const peak = d.local_peak;
    document.getElementById('foot').textContent =
      '本机输出电平 ' + (peak == null ? '-' : Math.round(peak*100) + '%') +
      '　已运行 ' + Math.round((d.uptime_s||0)/60) + ' 分钟' +
      '　数据每秒刷新';
  }catch(e){
    document.getElementById('empty').textContent = '读不到状态：' + e;
    document.getElementById('empty').style.display = 'block';
  }
}
tick(); setInterval(tick, 1000);
document.getElementById('dgLink').addEventListener('click', () => {});
function on(id, event, handler){
  // 每个监听单独包起来。以前一个元素出问题会让后面所有监听都不生效，
  // 表现就是"按钮点了没反应"，还查不出原因。
  const el = document.getElementById(id);
  if (!el) { console.error('找不到元素 ' + id); return; }
  el.addEventListener(event, async (...args) => {
    try { await handler(...args); }
    catch (e) { alert('操作失败：' + e); }
  });
}
window.addEventListener('error', e => {
  // 脚本出错要看得见，否则页面只是"点了没反应"。
  const box = document.getElementById('chkNote');
  if (box) box.textContent = '页面脚本出错：' + e.message;
});
function escHtml(value){
  return String(value == null ? '' : value).replace(/[&<>"']/g, function(ch){
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch];
  });
}
on('runChk', 'click', async () => {
  const box = document.getElementById('chkRows');
  box.textContent = '检查中…';
  try{
    const d = await (await fetch('/api/netcheck', {cache:'no-store'})).json();
    box.innerHTML = (d.checks || []).map(c => {
      const mark = c.ok === null ? '·' : (c.ok ? '✓' : '✗');
      const color = c.ok === null ? '#8b97a8' : (c.ok ? '#3fb950' : '#f85149');
      const meta = c.meta || {};
      const h = meta.history || {};
      let extra = '';
      if(h.total){
        const rows = (h.examples || []).map(function(e){
          return '<div style="margin-left:18px;color:#8b97a8">' +
                 escHtml(e.name) + ' → ' + escHtml(e.program || '(未绑定程序)') +
                 (e.exists ? '' : '　[文件不存在]') + '</div>';
        }).join('');
        const more = h.truncated
          ? '<div style="margin-left:18px;color:#8b97a8">还有 ' +
            Math.max(0, (h.unique_rules || h.total) - (h.examples || []).length) +
            ' 条未展开；点右上角「放行防火墙」可清掉全部旧版本规则。</div>'
          : '';
        extra = '<details style="margin:3px 0 6px 18px"><summary style="cursor:pointer;color:#8b97a8">' +
                '历史规则 ' + h.total + ' 条 · ' + h.unique_paths + ' 个路径 · ' +
                h.missing_files + ' 个文件已不存在</summary>' + rows + more + '</details>';
      }
      return '<div style="margin:4px 0"><span style="color:' + color + '">' + mark +
             '</span> <b>' + escHtml(c.name) + '</b>　' +
             escHtml(c.summary || c.detail || '') + extra + '</div>';
    }).join('');
    document.getElementById('chkNote').textContent = d.ok ? '全部通过' : '有项目没过，见下面';
  }catch(e){ box.textContent = '检查失败：' + e; }
});
document.getElementById('rows').addEventListener('click', async (ev) => {
  const btn = ev.target.closest ? ev.target.closest('button.disc') : null;
  if(!btn) return;
  const kind = btn.dataset.kind, id = btn.dataset.id || '';
  btn.disabled = true;
  try{
    const r = await (await fetch('/api/monitor/disconnect', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({kind: kind, id: id})
    })).json();
    if(r && r.ok === false){ alert(r.note || '没能断开'); }
    tick();
  }catch(e){ alert('断开失败：' + e); }
  finally{ btn.disabled = false; }
});
on('fw', 'click', async () => {
  try{
    await fetch('/api/firewall', {method:'POST'});
    alert('已弹出管理员确认窗口，点"是"就会放行。两台电脑都要放行。');
  }catch(e){ alert('调用失败：' + e); }
});
on('recover', 'click', async () => {
  const r = await (await fetch('/api/audio/recover', {method:'POST'})).json();
  if(r && r.ok){
    alert('已重开 ' + (r.restarted || 0) + ' 路播放端' +
          (r.loop_stopped ? '，本机广播监听也重建了。' : '。'));
  }else{
    alert('恢复失败：' + ((r && r.error) || '未知'));
  }
});
</script>
</body></html>"""
