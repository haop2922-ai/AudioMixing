package com.audiomixing.app;

import android.Manifest;
import android.app.Activity;
import android.app.Dialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.text.InputType;
import android.util.Log;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.net.Uri;
import android.graphics.Canvas;
import android.graphics.ColorFilter;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.PixelFormat;
import android.graphics.RectF;
import android.graphics.RadialGradient;
import android.graphics.Shader;
import android.graphics.Typeface;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.graphics.drawable.StateListDrawable;
import android.media.AudioManager;
import android.media.projection.MediaProjectionManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import android.provider.Settings;
import android.util.TypedValue;
import android.view.DragEvent;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowManager;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.SeekBar;
import android.widget.TextView;
import android.widget.Toast;
import android.widget.EditText;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * 界面：打开就能看见局域网里的设备，点一下就能用。
 *
 * <p><b>没有配对、没有房间号、没有二维码</b> —— 用户原话是"一个局域网下的没什么意义"。
 * 设备列表完全来自 {@link Discovery} 的自主发现：谁在发信标，谁的卡片就出现；
 * 15 秒没信标就自己消失。手机之间直连，电脑关掉照常工作。
 *
 * <p>每一行两个开关：
 * <ul>
 *   <li><b>🎧 收听</b>：收这台发来的声音（可以同时收听多台，声音会混在一起）。</li>
 *   <li><b>🔊 送声音</b>：把<b>本机正在播放的声音</b>送给这台（音乐/视频/游戏）——
 *       这是这个 App 本来的用法；切成 🎤 麦克风就是对讲。</li>
 * </ul>
 *
 * <p><b>★ 为什么"送什么声音"要做成显式可选的</b>：早期版本只采麦克风，用户的原话是
 * 「你这手机都是采集的麦克风的声音，那不成对讲机了吗？我的需求一直都是桌面音频啊」。
 * 所以这个页面上：①音源选择放在最显眼的位置；②下面那行<b>永远写"实际在送的是哪一个"</b>；
 * ③限制（安卓 10 以下没有这个能力、DRM/主动禁止采集的内容采不到、部分 ROM 阉割）都写在界面上。
 *
 * <p>★ 2026-10-19 用户第 1/2/3/4 条：主控区那两颗音源按钮（🔊 本机声音 / 🎤 麦克风）现在是
 * <b>真正的 toggle</b>：视觉状态每次刷新都从引擎的<b>真实状态</b>读（见 {@link Engine#sourceState}），
 * 点未激活的 = 激活、点已激活的 = 关闭。两个音源<b>互斥</b>（同一时刻只能采一路）——
 * 点麦克风时「本机声音」那颗会真地灭掉，并在状态行里写明原因。<b>绝不自动开麦</b>：
 * 本机声音采集停止/授权被收回时一律显示"已停止 + 原因"，麦克风只由用户主动点击才开。
 *
 * <p>视觉对齐 {@code audiomixing/ui/phone.html}：深色底 + 圆角卡片 + 大状态 + 电平条。
 * 工程零依赖（没有 appcompat），所以界面全部用代码搭、圆角用 {@link GradientDrawable} 画。
 */
public class MainActivity extends Activity {

    // ── 配色：和网页版共用同一套令牌（Palette 在 onCreate 里按「亮暗 + 强调色」算好）──
    //    ★ 2026-12-14：原来是 static final 常量（只有一套暗色）。改主题色必须能变，
    //      所以去掉 final，在 onCreate 里从 Palette 赋值；默认值仍写原来那套，防止有代码早于 onCreate 用到。
    private static int BG = 0xFF070B12;
    private static int FG = 0xFFEAF1FB;
    private static int DIM = 0xFF8EA0B8;
    private static int ACC = 0xFF38BDF8;
    private static int ACC2 = 0xFF6366F1;
    private static int OK = 0xFF34D399;
    private static int WARN = 0xFFFBBF24;
    private static int CARD_BG = 0x0BFFFFFF;   // rgba(255,255,255,.045)
    private static int LINE = 0x17FFFFFF;      // rgba(255,255,255,.09)
    private static int TRACK = 0x1AFFFFFF;     // 电平条底槽
    private static int ON_TEXT = 0xFF04121F;   // 亮色按钮上的深色字

    private static final int MATCH = ViewGroup.LayoutParams.MATCH_PARENT;
    private static final int WRAP = ViewGroup.LayoutParams.WRAP_CONTENT;

    private static final int REQ_MIC = 1001;
    private static final int REQ_NOTIF = 1002;
    /** ★ 「采本机声音」的系统授权窗口（MediaProjection 的一次性许可）。 */
    private static final int REQ_PROJ = 1003;
    /** ★ 2.31.5：「附近的设备」（Android 13+，Android 16/17 的本地网络保护也归这一组）。 */
    private static final int REQ_NEARBY = 1004;
    /** ★ 2.94：读取当前 WiFi 名称（连接指定 WiFi 的环境自动化）需要的定位权限。 */
    private static final int REQ_WIFI_LOCATION = 1005;
    /** ★ 2.95：从「权限」页单独申请录音权限（不复用送声流程的 REQ_MIC）。 */
    private static final int REQ_PERM_MIC = 1006;
    /** 界面刷新间隔：150ms 足够跟手，又不会一直在重画。 */
    private static final long TICK_MS = 150L;

    private Engine engine;
    private Handler ui;
    private int uiPaletteRevision;
    /** ★ 2.109：是否已同意《使用须知》；未同意前不启动引擎/前台服务，主界面也不可操作。 */
    private boolean usageAccepted;
    /** ★ 2.109：主界面是否已经进入（避免重复搭建/启动）。 */
    private boolean mainEntered;
    /** ★ 2.109：首次启动的《使用须知》对话框（不可取消，必须二选一）。 */
    private Dialog usageNoticeDialog;

    private LinearLayout listBox;
    private TextView pill;
    private LinearLayout detailWrap;
    /** 头部那行"本机名字 · 平台"（点它就能改名）。 */
    private TextView subLine;
    // ★ 主控大块里分成"三档都能看见"和"只有详细档才有"的两部分
    /** 音源的实时状态（"现在实际送的是哪一个" + 静音提醒）：补充信息，只在详细档露出。 */
    private LinearLayout sourceInfoWrap;
    // ★ 2.31.4（用户图1）：9 个按键合成一张大卡片，可收成一条可展开的横线。
    /** 卡片的按钮主体：收起时整块隐藏。 */
    private LinearLayout controlBody;
    /** 收起后仍常驻的那条横线：左侧是状态摘要。 */
    private TextView controlSummary;
    /** 折叠/展开按键（卡片头右侧）。 */
    private TextView controlToggle;
    /** 第 3 行（听广播 / 广播我的声音）：监控档隐藏。 */
    private View controlChannelRow;
    private boolean controlCollapsed;
    /** ★ 2.31.5：空列表时那条"发现自检"（一直收不到别人的信标才显示）。 */
    private TextView discoveryNow;
    // ★ 音源
    private TextView playChip;
    private TextView micChip;
    private TextView sourceNow;
    private TextView sourceWarn;
    private String lastSrcSig;
    // ★ 「听广播」（频道模式）
    private TextView channelChip;
    private TextView channelNow;
    private boolean lastChannelOn;
    // ★ 「📢 广播我的声音」（发出去）
    private TextView broadcastChip;
    private TextView broadcastNow;
    private boolean lastBroadcastOn;
    // ★ 2.42.3：三档性能预算（流畅 / 均衡 / 高音质）。
    //   ★ 2.31.4：三个档位按钮搬进「⚙ 设置」对话框，这里只留当前生效值 ——
    //     对话框关着时它是 null（刷新时判空跳过），打开时由 refreshChannelRow 实时更新。
    private TextView qualityNow;
    /** 「⚙ 设置」里链路偏好的当前值（对话框关着时为 null）。 */
    private TextView linkNowText;
    /** 「⚙ 设置」里 USB 网络共享状态（对话框关着时为 null）。 */
    private TextView linkUsbText;
    /** ★ 2026-12-19：收到高版本手机/电脑传来的新版 APK 时在顶部显示的提示条（点击手动确认安装）。 */
    private TextView updateBanner;
    /** 用户已点「安装更新」但还在等系统「安装未知应用」授权：授权返回后继续打开安装器。 */
    private boolean pendingInstallPermission;
    /** ★ 2.65.1：已配对无线调试时自动静默安装（每个版本只自动试一次，失败回退手动安装）。 */
    private boolean autoInstallingUpdate;
    private String autoInstallTriedVersion = "";
    /** ★ 2026-12-20：私域卡片容器与刷新签名。 */
    private LinearLayout zoneBody;
    private String zoneSig = "";
    /** ★ 2.54.1：私域模式时公域默认折叠；点公域标题展开/收起。 */
    private boolean zoneFoldPublic = false;
    /** ★ 2.75（用户第 4 条）：加入域前默认「本设备出声」（默认开，可点按钮关闭）。 */
    private boolean zoneJoinSpeaker = true;
    private String zoneUiLastMode = "";
    /** ★ 2.54.1：拖动域卡片音量条时暂停重建（否则 150ms 刷新会把滑杆重建、拖动中断）。 */
    private boolean zoneVolDragging = false;
    /** ★ 2026-12-20：手机主界面分区（设备 / 私域独立分区）；私域不再混在设备列表里。 */
    private LinearLayout pageMain;
    private LinearLayout pageZone;
    private LinearLayout pageBroadcast;
    /** ★ 2.95：设置页与权限页（不再用弹窗；主界面内独立页面，底部矩阵可随时切换）。 */
    private LinearLayout pageSettings;
    private LinearLayout pagePermissions;
    /** ★ 2.96：自动化 / 报官 / 诊断也改为页面（不再用弹窗）。 */
    private LinearLayout pageAutomation;
    private LinearLayout pageReport;
    private LinearLayout pageDiagnosis;
    private TextView permBtn;
    private TextView navSettings;
    private TextView navAutomation;
    private TextView navReport;
    private int settingsReturnPage = 0;
    private int permissionsReturnPage = 0;
    private int automationReturnPage = 0;
    private int reportReturnPage = 0;
    private int diagnosisReturnPage = 0;
    /** ★ 2.95：从「权限」页点「授权共享屏幕读取」时置位，授权返回后给出对应提示。 */
    private boolean projectionFromPermissions;
    /** ★ 2.58：手机顶部 3×3 功能矩阵（诊断/报官/设置；点对点/私域/广播；简洁/详细/声源）。 */
    private TextView navP2P;
    private TextView navZone;
    private TextView navBroadcast;
    /** ★ 2.59：矩阵「声源」格拆成左右半边按键：左=本机声音、右=麦克风，选中的那半边亮起。 */
    private TextView srcPlaybackBtn;
    private TextView srcMicBtn;
    /** ★ 2.67：顶部功能按键容器（手机 3×3；平板竖屏 2 排；平板横屏 1 排），旋转时按屏幕形态重建。 */
    private LinearLayout matrixBox;
    /** ★ 2.67：声源键是否是手机 3×3 里的「左右半边键」样式（平板用两个独立整键）。 */
    private boolean srcHalfStyle;
    private int activePage = 0;
    /** ★ 2.102：界面是否在前台（供后台小浮窗判断“只后台显示”；启动默认 true，避免刚进界面闪一下）。 */
    public static volatile boolean uiForeground = true;
    /** 用户在设置里打开浮窗开关但系统悬浮窗权限未给时，去系统页授权回来自动续开。 */
    private boolean pendingOverlayEnable;
    private TextView zoneBlockNote;
    /** ★ 2026-12-20：收到私域邀请 / 服务端有待审批申请时的顶部提示条（点击进私域分区）。 */
    private TextView zonePromptBanner;
    /** 已经弹过手动同意对话框的邀请请求号（避免每 150ms 弹一次）。 */
    private long zoneDialogReq;
    /** ★ 2.94：已经弹过确认框的电脑自动化分享号（避免每 150ms 弹一次；待确认条目仍可在自动化页再点开）。 */
    private String automationSharePromptedKey = "";
    /** ★ 2.56：进入私域后是否已经为「设备媒体声」拉起过系统投屏授权（避免每 150ms 重复弹）。 */
    private boolean zoneProjAsked;
    /** ★ 2026-12-28：无线调试已配对但当前不通（Android 17 以前会自动关闭无线调试）时，是否已自动拉起过一次系统共享屏幕授权兜底。 */
    private boolean zoneAutoProjTried;
    /** ★ 2.75：NectarLink 式应用内确认框的用途（点对点 / 域 / 本机声音开关）。 */
    private static final int CAP_PROMPT_ZONE = 1;
    private static final int CAP_PROMPT_SEND = 2;
    private static final int CAP_PROMPT_SOURCE = 3;
    /** ★ 2.54.22：外放档「广播我的声音」先要投屏授权（授权回来 Engine 自动 setBroadcasting(true)）。 */
    private static final int CAP_PROMPT_BROADCAST = 4;
    private boolean capturePromptShowing;
    /** ★ 2026-12-26：正在送静音档，点一下要切外放档、等投屏授权回来再切。 */
    private boolean pendingSwitchToExternal;
    /** ★ 2.75：只有用户明确点了「配对无线调试」才在配对回来时自动续送（避免按返回键关掉确认框后冷却过期自动开始送声）。 */
    private boolean pendingSendAfterPair;
    // ★ ④ 安全停发提示（"已停止向 XXX 发送…"，和自动收听是两件事，保留）。
    //   ★ 2026-10-18 用户第 6 条：全局的「自动收听路由声音」开关及其提示/一键收回已整段删掉 ——
    //     自动听不听改由每台设备卡片上的第 4 颗「智连」按钮各自决定（默认关），
    //     不再有能"随机触发"的全局开关，也就没有需要解释/收回的东西。
    private TextView suspendedLine;

    private final Map<String, PeerRow> rows = new LinkedHashMap<String, PeerRow>();
    private final Map<String, TextView> kvValues = new LinkedHashMap<String, TextView>();

    /** null 表示还没建过列表，这样第一次刷新一定会把"搜索中"的空状态画出来。 */
    private String lastSig;
    private boolean ticking;
    private int tickCount;
    /** 等权限 / 等投屏授权回来之后再开始送的那台设备。 */
    private Discovery.Peer pendingSend;
    /** ★ 2.54.24：广播点下去时缺录音权限，授权回来之后自动继续广播。 */
    private boolean pendingBroadcastAfterMic;

    // ══════════════════ ★ 三档浏览模式：简洁 / 详细 / 监控 ══════════════════
    //
    // 用户原话：「补充：手机app也应当设置监控/简洁/详细，三个页面。」
    // 三档的定位（和电脑端、和用户统一的口径，名字不再改）：
    //   · 简洁：只留最关键的东西 —— 打开就知道点哪里
    //   · 详细：本机信息 + 每台的完整信息 + 所有说明文字，常驻展开
    //   · 监控：只读的实时数字面板（收发/丢包/坏包/缓冲/带宽/逐流/发现层自检），一屏读完
    //
    // ★ 2026-10-15 用户把这条规则说死了：「简洁模式下所有的标注补充式文本全部不要」，
    //   以及「（快速上手/改名/详情/展开说明）全部删掉，这些详细页全部都有还不常用，
    //   凭什么出现在简洁页面」。所以「简洁」现在是【真的简洁】：一句说明、一个多余入口都没有
    //   （连"❔ 展开说明"那个按钮也一起去掉了 —— 有它在，简洁档就等于还没简洁）。
    // ★ 同一份数据三种呈现：三档全部复用 Engine 的查询接口，没有第二套取数逻辑。
    private static final int MODE_SIMPLE = 0;
    private static final int MODE_DETAIL = 1;
    private static final int MODE_MONITOR = 2;
    private static final String PREFS_NAME = "audiomixing";
    private static final String KEY_VIEW_MODE = "view_mode";
    /** ★ 2.31.4：9 键控制卡是否已收成一条横线。 */
    private static final String KEY_CONTROL_COLLAPSED = "control_collapsed";

    private int viewMode = MODE_SIMPLE;
    private TextView modeSimple;
    private TextView modeDetail;
    private TextView modeMonitor;
    private TextView monitorText;
    private View monitorCard;
    private View channelCard;
    private View hintCard;
    /** 说明性长文字：只有「详细」档才显示（简洁档一个补充字都不要）。 */
    private final List<View> longTextViews = new ArrayList<View>();
    /**
     * 每次换设备列表（{@link #rebuild}）都会重建的那几块长说明（空列表状态卡片里的）。
     * 单独放一个列表、每次 rebuild 清空，免得把已经丢弃的旧 View 一直留在集合里（那是个内存泄漏）。
     */
    private final List<View> dynLongTextViews = new ArrayList<View>();

    /** 三档切换（分段控件，和音源那两格同一套视觉）。 */
    private void setViewMode(int mode) {
        viewMode = mode;
        saveViewMode();
        applyMode();
        // ★ 2.96：权限页跟随 简洁/详细 —— 简洁只列哪些已开启/缺少，详细才展示完整卡片。
        if (activePage == 4) {
            rebuildPermissionsPage();
        }
        if (mode == MODE_MONITOR && monitorText != null) {
            setTextIfChanged(monitorText, engine.monitorText());   // 切过去立刻有内容，不等 300ms
        }
        refreshNow();
    }

    private void saveViewMode() {
        try {
            getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
                    .edit().putInt(KEY_VIEW_MODE, viewMode).apply();
        } catch (Throwable ignored) {
            // 存不了就只是"下次打开回到默认档"，不影响使用
        }
    }

    private int loadViewMode() {
        try {
            int m = getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
                    .getInt(KEY_VIEW_MODE, MODE_SIMPLE);
            return (m == MODE_DETAIL || m == MODE_MONITOR) ? m : MODE_SIMPLE;
        } catch (Throwable t) {
            return MODE_SIMPLE;      // 默认「简洁」：第一次用的人最需要"点哪里"
        }
    }

    /**
     * 说明性长文字该不该露出来：<b>只有「详细」档露</b>。
     *
     * <p>★ 2026-10-15：原来「简洁」档也能靠「❔ 展开说明」把这些放出来 —— 用户把这条否了：
     * 「简洁模式下所有的标注补充式文本全部不要」。而那个展开按钮本身就是"简洁页上多出来
     * 的一个东西"，所以按钮一起去掉：简洁档从此一句补充说明都没有。
     */
    private boolean longTextVisible() {
        return viewMode == MODE_DETAIL;
    }

    // ══════════════════ ★ 2.31.4：9 键控制卡（缩放 / 收起） ══════════════════
    //
    // 用户原话：「绿框内 8 个按键保留合成一个大卡片…并添加一个缩放按键，允许这 9 个按键
    // 构成的卡片可以变成一条可展开的横线」。收起后只留卡片头那一行 —— 模式 + 音源 +
    // 收听/广播状态，一眼知道现在是什么状态；点整行或右边的「▸ 展开」恢复。

    private void setControlCollapsed(boolean collapsed) {
        controlCollapsed = collapsed;
        try {
            getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
                    .edit().putBoolean(KEY_CONTROL_COLLAPSED, collapsed).apply();
        } catch (Throwable ignored) {
            // 存不了就只是"下次打开回到展开"，不影响使用
        }
        applyControlCollapsed();
    }

    private boolean loadControlCollapsed() {
        try {
            return getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
                    .getBoolean(KEY_CONTROL_COLLAPSED, false);
        } catch (Throwable t) {
            return false;
        }
    }

    private void applyControlCollapsed() {
        if (controlBody != null) {
            controlBody.setVisibility(controlCollapsed ? View.GONE : View.VISIBLE);
        }
        if (controlToggle != null) {
            styleChip(controlToggle, false, controlCollapsed ? "▸ 展开" : "▾ 收起");
        }
        refreshControlSummary();
    }

    /** 收起后那条横线上的摘要：模式 + 音源 + 听广播 / 广播中。 */
    private void refreshControlSummary() {
        if (controlSummary == null) {
            return;
        }
        String mode = viewMode == MODE_DETAIL ? "详细"
                : (viewMode == MODE_MONITOR ? "监控" : "简洁");
        StringBuilder sb = new StringBuilder("控制 · ").append(mode);
        int src = engine.sourceState();
        sb.append(" · 音源").append(src == SourcePolicy.SRC_OFF ? "关"
                : (src == SourcePolicy.SRC_MIC ? "麦克风" : "本机声音"));
        if (engine.zoneInDomain()) {
            sb.append(" · 域内互通（").append("private".equals(engine.zoneMode()) ? "私域" : "公域").append("）");
        } else {
            if (engine.isChannelListening()) {
                sb.append(" · 听广播中");
            }
            if (engine.isBroadcasting()) {
                sb.append(" · 广播中");
            }
        }
        setTextIfChanged(controlSummary, sb.toString());
    }

    /** 把一块解释性长说明登记进"只有详细档才显示"的集合，并按当前档位立刻定一次可见性。 */
    private void registerLong(List<View> into, View v) {
        into.add(v);
        v.setVisibility(longTextVisible() ? View.VISIBLE : View.GONE);
    }

    /** 按当前档位切换"显示什么"—— 数据一份，呈现三样。 */
    private void applyMode() {
        boolean monitor = viewMode == MODE_MONITOR;
        boolean detail = viewMode == MODE_DETAIL;
        if (modeSimple != null) {
            if (srcHalfStyle) {
                styleHalfChip(modeSimple, viewMode == MODE_SIMPLE, "简洁", true);
            } else {
                styleChip(modeSimple, viewMode == MODE_SIMPLE, "简洁");
            }
        }
        if (modeDetail != null) {
            if (srcHalfStyle) {
                styleHalfChip(modeDetail, detail, "详细", false);
            } else {
                styleChip(modeDetail, detail, "详细");
            }
        }
        if (modeMonitor != null) {
            styleChip(modeMonitor, monitor, "监控");
        }
        if (monitorCard != null) {
            monitorCard.setVisibility(monitor ? View.VISIBLE : View.GONE);
        }
        if (listBox != null) {
            listBox.setVisibility(monitor ? View.GONE : View.VISIBLE);
        }
        // ★ 音源那两格（本机声音 / 麦克风）：监控档是只读面板，不出现。
        //   诊断那一格照旧常在 —— 它是"看"的入口，不是开关。
        if (playChip != null) {
            playChip.setVisibility(monitor ? View.GONE : View.VISIBLE);
        }
        if (micChip != null) {
            micChip.setVisibility(monitor ? View.GONE : View.VISIBLE);
        }
        // ★ 2.31.4：「听广播 / 广播我的声音」搬进控制卡后同样按监控档隐藏。
        if (controlChannelRow != null) {
            controlChannelRow.setVisibility(monitor ? View.GONE : View.VISIBLE);
        }
        // 下面这些全是"补充信息/不常用入口"：只有详细档露（用户原话见类里的那段说明）。
        if (sourceInfoWrap != null) {
            sourceInfoWrap.setVisibility(detail ? View.VISIBLE : View.GONE);
        }
        if (hintCard != null) {
            hintCard.setVisibility(detail ? View.VISIBLE : View.GONE);
        }
        for (View v : longTextViews) {
            v.setVisibility(detail ? View.VISIBLE : View.GONE);
        }
        for (View v : dynLongTextViews) {
            v.setVisibility(detail ? View.VISIBLE : View.GONE);
        }
        if (detailWrap != null) {
            // 「详细」档：本机信息块（IP/端口/统计/对端回话…）常驻展开。
            detailWrap.setVisibility(detail ? View.VISIBLE : View.GONE);
        }
        refreshControlSummary();
    }

    private final Runnable tick = new Runnable() {
        @Override
        public void run() {
            if (!ticking) {
                return;
            }
            refresh();
            tickCount++;
            if (tickCount % 4 == 0) {
                refreshDetails();     // 详情里的统计没必要 150ms 刷一次
            }
            ui.postDelayed(this, TICK_MS);
        }
    };

    // ────────────────────────────── 生命周期 ──────────────────────────────

    /**
     * ★ 2.54.18 / 2.54.20：音量键语义按「本机是否在出声」分流（见 Engine.volumeKeysControlSend）。
     * · 域内出声 / 正在收听（本机在放域或对端声音）：交给系统调媒体音量 —— 本机播放能调大、
     *   调小、关掉，不再出现"出声很轻/外放关不掉"；
     * · 域内激活 / 纯送声（本机不出声）：拦截为「送出音量」（只缩放发给对端/域里的 PCM），
     *   不改系统媒体音量，本机听音不受影响。
     */
    @Override
    public boolean dispatchKeyEvent(KeyEvent event) {
        int code = event.getKeyCode();
        if (code == KeyEvent.KEYCODE_VOLUME_UP || code == KeyEvent.KEYCODE_VOLUME_DOWN) {
            Engine e = engine;
            if (e != null && e.volumeKeysControlSend()) {
                if (event.getAction() == KeyEvent.ACTION_DOWN && event.getRepeatCount() == 0) {
                    int pct = e.adjustSendKeyVolume(code == KeyEvent.KEYCODE_VOLUME_UP ? 1 : -1);
                    toast("送出音量 " + pct + "%（本机听音不受影响）");
                }
                return true;
            }
        }
        return super.dispatchKeyEvent(event);
    }

    @Override
    public void onBackPressed() {
        // ★ 2.109：《使用须知》未处理前，返回键不能绕过。
        if (!usageAccepted) {
            return;
        }
        super.onBackPressed();
    }

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        // ★ 2026-12-14：先按「语言 + 亮暗 + 强调色」算好，再搭界面。
        //   顺序不能反：buildUi() 里所有 text()/chip() 都要查字典、所有颜色都读这些字段，
        //   晚一步就会闪出第一帧中文/暗色。
        Loc.load(this);
        Palette.load(this);
        uiPaletteRevision = Palette.revision;
        applyPaletteFields();
        // ★ 2026-11-02：手机音量键要作用在媒体流上。
        //   以前没有 setVolumeControlStream，界面在前台时音量键可能落到铃声/通知流，
        //   表现为"按音量键声音不变"。我们播放用的就是 STREAM_MUSIC（AudioTrack 的
        //   USAGE_MEDIA），这里明确把音量键指向它；绝不主动改系统音量。
        setVolumeControlStream(AudioManager.STREAM_MUSIC);
        ui = new Handler(Looper.getMainLooper());
        applySystemBars();
        // ★ 2.109：首次启动必须先处理《使用须知》—— 同意前不创建引擎、不搭主界面、不启动服务。
        if (usageNoticeAccepted()) {
            usageAccepted = true;
            enterMain();
        } else {
            View placeholder = new View(this);
            placeholder.setBackgroundColor(BG);
            setContentView(placeholder);
            showUsageNoticeDialog();
        }
        // ★ 2.95：需要用户手动授予/开启的权限统一收进顶部「权限」页；
        //   启动时不再自动弹通知/附近设备/定位/电池优化窗口（避免一打开就连续要权限）。
    }

    /** ★ 2.109：用户同意《使用须知》（或此前已同意）后，才启动引擎/前台服务并搭建主界面。 */
    private void enterMain() {
        if (mainEntered) {
            return;
        }
        mainEntered = true;
        engine = Engine.get(this);
        // ★ 2.54.17：电脑「发到手机」推来自动化 → 手机端只读保存并提示（不提供手机编辑）。
        engine.setAutomationImportListener(new Engine.AutomationImportListener() {
            @Override
            public void onAutomationsImported(final int count, final String fromName) {
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        toast("已从「" + (fromName == null || fromName.isEmpty() ? "电脑" : fromName)
                                + "」导入 " + count + " 条自动化（手机端只读）");
                    }
                });
            }
        });
        // ★ 系统媒体音量现在只在「详细」档和诊断报告里出现（引擎那边读的），
        //   界面上不再单开一行 —— 用户把「送什么声音」那一整块连同它一起删掉了。
        viewMode = loadViewMode();     // ★ 上次看的是哪一档，这次还看哪一档
        applySystemBars();
        setContentView(buildUi());
        engine.start();               // 同意后才开始找设备
        // ★ 2.110：不再一打开 App 就起常驻前台服务/通知；真正开始送声/收听/广播/域时才按需启动。
        if (uiForeground) {
            ticking = true;
            ui.removeCallbacks(tick);
            ui.post(tick);
        }
    }

    /** ★ 2.109：首次启动的精简版《使用须知》（不可返回/点外部绕过；必须二选一）。 */
    private void showUsageNoticeDialog() {
        final Dialog d = new Dialog(this);
        d.requestWindowFeature(Window.FEATURE_NO_TITLE);
        d.setCancelable(false);
        d.setCanceledOnTouchOutside(false);

        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setBackground(roundRect(Palette.dialogBg(), dp(20), LINE, Math.max(1, dpi(1))));
        int pad = dpi(16);
        box.setPadding(pad, pad, pad, pad);

        box.addView(text("使用须知", 17f, FG, true));

        TextView body = text(UsageNotice.compactText(), 12f, FG, false);
        body.setLineSpacing(dp(4), 1f);
        ScrollView sv = new ScrollView(this);
        sv.setVerticalScrollBarEnabled(true);
        sv.addView(body, new ViewGroup.LayoutParams(MATCH, WRAP));
        int bodyH = Math.max(dpi(180),
                (int) (getResources().getDisplayMetrics().heightPixels * 0.46f));
        box.addView(sv, margins(MATCH, bodyH, 0, dpi(10), 0, dpi(12)));

        LinearLayout btns = new LinearLayout(this);
        btns.setOrientation(LinearLayout.HORIZONTAL);

        TextView agree = chip("我已阅读并同意");
        styleChip(agree, true, "我已阅读并同意");
        agree.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                markUsageNoticeAccepted();
                usageAccepted = true;
                usageNoticeDialog = null;
                d.dismiss();
                enterMain();
            }
        });
        LinearLayout.LayoutParams alp = margins(0, dpi(46), 0, 0, dpi(8), 0);
        alp.weight = 1f;
        btns.addView(agree, alp);

        TextView disagree = chip("不同意退出");
        disagree.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                usageNoticeDialog = null;
                d.dismiss();
                finishAffinity();
            }
        });
        LinearLayout.LayoutParams dlp = margins(0, dpi(46), 0, 0, 0, 0);
        dlp.weight = 1f;
        btns.addView(disagree, dlp);
        box.addView(btns);

        // 返回键不能关闭须知（setCancelable(false) 之外再拦一层）。
        d.setOnKeyListener(new Dialog.OnKeyListener() {
            @Override
            public boolean onKey(android.content.DialogInterface dialog, int keyCode, KeyEvent event) {
                return keyCode == KeyEvent.KEYCODE_BACK;
            }
        });
        usageNoticeDialog = d;
        showModernDialog(d, box, 520f);
    }

    /** ★ 2.109：读取「已同意使用须知」标记（仅本应用私有 SharedPreferences）。 */
    private boolean usageNoticeAccepted() {
        try {
            return getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
                    .getBoolean(UsageNotice.KEY_ACCEPTED, false);
        } catch (Throwable t) {
            return false;
        }
    }

    /** ★ 2.109：写入「已同意使用须知」标记（带须知版本号）。 */
    private void markUsageNoticeAccepted() {
        try {
            getSharedPreferences(PREFS_NAME, MODE_PRIVATE).edit()
                    .putBoolean(UsageNotice.KEY_ACCEPTED, true)
                    .putString(UsageNotice.KEY_VERSION, UsageNotice.VERSION)
                    .apply();
        } catch (Throwable ignored) {
            // 存不了只是下次启动还会再看一次须知，不影响使用
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        uiForeground = true;
        ticking = usageAccepted;
        // 从系统「热点和网络共享」页回来时，设置页可能还开着：立刻重读 USB 状态。
        if (linkUsbText != null) {
            setTextIfChanged(linkUsbText, usbTetherStatusText());
        }
        // ★ 2.102：从系统「显示在其他应用上层」授权页回来，若刚才是在设置里点开浮窗开关，自动续开。
        if (pendingOverlayEnable) {
            pendingOverlayEnable = false;
            if (LinkOverlay.canDraw(this)) {
                LinkOverlay.setEnabled(this, true);
                toast("已允许悬浮窗权限，悬浮窗监控已开启（回桌面/切后台且有活动链路时显示）");
                LinkOverlay.refresh(this);
            } else {
                toast("仍未允许「显示在其他应用上层」：悬浮窗监控保持关闭");
            }
            if (activePage == 3) {
                rebuildSettingsPage();
            }
        }
        // ★ 2.95：从系统设置/权限页返回时，重建「权限」页让各项状态实时更新。
        if (engine != null && activePage == 4 && pagePermissions != null) {
            rebuildPermissionsPage();
        }
        LinkOverlay.refresh(this);
        // ★ 2.96：从别的页面回来时刷新自动化/诊断页内容。
        if (engine != null && activePage == 5 && pageAutomation != null) {
            rebuildAutomationPage();
        }
        if (engine != null && activePage == 7 && pageDiagnosis != null) {
            rebuildDiagnosisPage();
        }
        // ★ 2026-12-19：用户刚在系统页面允许「安装未知应用」→ 继续之前那次手动安装（仍会弹系统安装界面）。
        if (pendingInstallPermission) {
            pendingInstallPermission = false;
            Updater u = engine.updater();
            Updater.Status ust = engine.updateStatus();
            if (u != null && ust != null && ust.available && Updater.canInstallPackages(this)) {
                Updater.InstallResult res = u.installPending(this);
                Toast.makeText(this, res.message, Toast.LENGTH_LONG).show();
            }
        }
        // ★ 2.75：从系统「无线调试」配对页回来（或刚配对成功）：
        //   若还在等某台设备的「送声音」，自动继续；同时让发送端立刻按最新的采集方式启动。
        if (engine != null && ElevatedAdb.isUsable(this)) {
            if (pendingSend != null && pendingSendAfterPair
                    && checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
                Discovery.Peer pp = pendingSend;
                pendingSend = null;
                pendingSendAfterPair = false;
                pendingSwitchToExternal = false;
                startSendFlow(pp);
            } else {
                engine.retrySenderNow();
            }
        }
        if (usageAccepted) {
            ui.removeCallbacks(tick);
            ui.post(tick);
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        ticking = false;              // 界面不可见就别刷了（音频照跑，那是 Service 的事）
        uiForeground = false;
        LinkOverlay.refresh(this);
        ui.removeCallbacks(tick);
    }

    @Override
    public void onConfigurationChanged(android.content.res.Configuration newConfig) {
        super.onConfigurationChanged(newConfig);
        if (engine == null || matrixBox == null) {
            return;
        }
        // ★ 2.67：平板竖屏/横屏切换会改变卡片列数（2 列 ↔ 3 列）和顶部按键排布（2 排 ↔ 1 排）。
        //   清单里声明了 configChanges，旋转不会重建 Activity，所以这里主动重排一次。
        applyResponsiveLayout();
    }

    /** ★ 2.67：按当前屏幕宽高重排顶部按键、设备卡片网格与域卡片网格（手机保持原单列/3×3）。 */
    private void applyResponsiveLayout() {
        fillFunctionMatrix();
        applyMode();
        selectPage(activePage);
        lastSig = null;      // 下一次 refresh 会重建 PeerRow（列数可能已经变了）
        zoneSig = "";        // 域页卡片也按新列数重排
        refreshNow();
    }

    @Override
    protected void onDestroy() {
        // ★ 2026-11-01：用户按返回键/关掉界面（isFinishing）＝"关 App"，
        //   这时必须把前台服务一起停掉，否则它会继续持有 MediaProjection，
        //   系统状态栏一直显示「正在获取屏幕」。
        //   按 Home 或切到别的 App 不算 finishing，后台传输照旧由服务负责。
        if (isFinishing()) {
            uiForeground = false;
            try {
                stopService(new Intent(this, MixService.class));
            } catch (Throwable t) {
                Log.w("AM-Main", "关闭界面时停止前台服务失败", t);
            }
            if (engine != null) {
                try {
                    engine.stop();
                } catch (Throwable ignored) {
                }
            }
        }
        ui.removeCallbacks(tick);
        super.onDestroy();
    }

    @Override
    public void onRequestPermissionsResult(int req, String[] perms, int[] granted) {
        super.onRequestPermissionsResult(req, perms, granted);
        if (req == REQ_NOTIF) {
            boolean ok = granted.length > 0 && granted[0] == PackageManager.PERMISSION_GRANTED;
            toast(ok ? "已允许通知" : "没有通知权限：可在顶部「权限」页查看用途并重新授权");
            refreshPermissionsIfActive();
            refreshNow();
            return;
        }
        if (req == REQ_NEARBY) {
            boolean ok = granted.length > 0 && granted[0] == PackageManager.PERMISSION_GRANTED;
            if (ok) {
                toast("已允许「附近的设备」：局域网发现会更可靠");
            } else {
                toast("没有「附近的设备」权限：部分系统（Android 16+）会拦局域网发现；"
                        + "可在顶部「权限」页重新授权");
            }
            refreshPermissionsIfActive();
            refreshNow();
            return;
        }
        if (req == REQ_WIFI_LOCATION) {
            boolean ok = wifiLocationGranted();
            if (ok) {
                toast(locationServiceEnabled()
                        ? "已允许读取 WiFi 名称：连接指定 WiFi 的自动化会立刻重新检查"
                        : "已允许定位权限，但系统「位置信息」开关还关着：请打开后连接 WiFi 才会触发自动化");
                // ★ 2.94：权限到手后立刻按当前已连 WiFi 重新求值（和电脑端保存规则后立刻生效一致）。
                engine.resetWifiAutomation();
            } else {
                toast("没有定位权限：读取不到当前 WiFi 名称，连接指定 WiFi 的自动化不会触发；"
                        + "可在顶部「权限」页查看用途并重新授权");
            }
            refreshPermissionsIfActive();
            refreshNow();
            return;
        }
        if (req == REQ_PERM_MIC) {
            boolean ok = granted.length > 0 && granted[0] == PackageManager.PERMISSION_GRANTED;
            toast(ok ? "已允许录音权限：麦克风与本机声音采集可用"
                    : "没有录音权限：麦克风对讲和本机声音采集都无法启动");
            refreshPermissionsIfActive();
            refreshNow();
            return;
        }
        if (req != REQ_MIC) {
            return;
        }
        boolean ok = granted.length > 0 && granted[0] == PackageManager.PERMISSION_GRANTED;
        Discovery.Peer p = pendingSend;
        boolean wantBroadcast = pendingBroadcastAfterMic;
        pendingSend = null;
        pendingSendAfterPair = false;
        pendingSwitchToExternal = false;
        pendingBroadcastAfterMic = false;
        if (!ok) {
            // 采本机声音也要这个权限（系统对 AudioRecord 一律要求），所以这句话必须说准，
            // 否则用户会以为"我不给麦克风权限就送不了本机声音"是 Bug。
            toast("没有录音权限，送不了声音（采本机声音也需要它，但不会采你说话的声音）");
            engine.cancelPendingSend("没有录音权限");
            refreshNow();
            return;
        }
        if (engine.zoneInDomain()) {
            // ★ 2.56：私域里刚拿到录音权限 → 下一拍继续申请「设备媒体声」的投屏授权。
            zoneProjAsked = false;
            // ★ 2026-12-28：自动兜底投屏若停在录音权限申请，权限回来后下一拍继续自动拉起系统授权。
            zoneAutoProjTried = false;
        }
        // 权限到手了，再叫一次服务把 microphone 这个前台类型补上（安卓 14 要求）。
        // 注意是"再叫一次"而不是 stop+start —— 后者会把刚开起来的送声一起掐掉。
        MixService.safeStart(this);
        if (p != null) {
            startSendFlow(p);     // 接着走：如果选的是本机声音，下一步就是投屏授权
        } else if (wantBroadcast) {
            startBroadcastFlow(); // ★ 2.54.24：广播缺录音权限的那次，授权回来继续走广播流程
        }
        refreshNow();
    }

    /**
     * ★ 投屏授权的返回。这里<b>不</b>自己换 MediaProjection，而是交给前台服务去做：
     * targetSdk 34 起必须先有带 mediaProjection 类型的前台服务，再调 getMediaProjection，
     * 顺序反了系统直接抛异常。服务那边会把这两步按顺序做完（见 MixService.armProjection）。
     */
    @Override
    protected void onActivityResult(int req, int resultCode, Intent data) {
        super.onActivityResult(req, resultCode, data);
        if (req != REQ_PROJ) {
            return;
        }
        if (resultCode != RESULT_OK || data == null) {
            boolean fromPerm = projectionFromPermissions;
            projectionFromPermissions = false;
            pendingSend = null;
            pendingSendAfterPair = false;
            pendingSwitchToExternal = false;
            engine.cancelPendingSend("你在系统窗口里拒绝了授权");
            if (fromPerm) {
                toast("没有授权共享屏幕读取：采集本机声音仍不可用（可改用麦克风，或在顶部「权限」页配对无线调试免弹窗）");
            } else {
                toast(engine.zoneInDomain()
                        ? (engine.needsProjectionForPlayback()
                            ? "没有授权：本机还能播放域声音，但采不到本机声音送出去（不影响听其他人）"
                            : "没有授权采不到设备媒体声；可在「域」页打开「附带麦克风」改用麦克风")
                        : ((engine.sendWouldPlayOutLoud() || engine.needsProjectionForPlayback())
                            ? "没有授权：手机还能正常外放，但采不到本机声音送不出去；可切到「静音档」走无线调试免弹窗采音"
                            : "没有授权采不到本机声音；也可以改用麦克风"));
            }
            refreshPermissionsIfActive();
            refreshNow();
            return;
        }
        boolean fromPerm = projectionFromPermissions;
        projectionFromPermissions = false;
        MixService.armProjection(this, resultCode, data);
        toast(fromPerm ? "已授权共享屏幕读取：采集本机声音可用（App 存活期间有效）"
                : "已授权，正在开始送本机声音…");
        refreshPermissionsIfActive();
        refreshNow();
    }

    // ────────────────────────────── 列表刷新 ──────────────────────────────

    /** ★ 2.72：把 Palette 的当前颜色同步到界面静态字段（每次换主题重建界面时调用）。 */
    private void applyPaletteFields() {
        BG = Palette.BG;
        FG = Palette.FG;
        DIM = Palette.DIM;
        ACC = Palette.ACC;
        ACC2 = Palette.ACC2;
        OK = Palette.OK;
        WARN = Palette.WARN;
        ON_TEXT = Palette.ON_TEXT;
        CARD_BG = Palette.CARD_BG;
        LINE = Palette.LINE;
        TRACK = Palette.TRACK;
    }

    /** ★ 2.72：状态栏/导航栏底色与按键图标明暗跟随主题。 */
    private void applySystemBars() {
        try {
            Window w = getWindow();
            w.setStatusBarColor(BG);
            w.setNavigationBarColor(BG);
            View decor = w.getDecorView();
            int flags = decor.getSystemUiVisibility();
            if (Palette.light) {
                flags |= View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    flags |= View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
                }
            } else {
                flags &= ~View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    flags &= ~View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
                }
            }
            decor.setSystemUiVisibility(flags);
        } catch (Throwable ignored) {
        }
    }

    /** ★ 2.111：界面按需拉起后台服务的检查节流（避免 150ms 刷一次 SharedPreferences）。 */
    private long lastServiceCheckMs;

    private void refresh() {
        // ★ 2.109：《使用须知》未处理前不启动引擎、不刷新主界面。
        if (!usageAccepted || engine == null) {
            return;
        }
        // ★ 2.52.18：连接电脑后主题跟随电脑 —— 引擎套用新主题后 Palette.revision 变化。
        // ★ 2.72（用户第 3 条「按键颜色不同步」）：不再依赖 recreate()（在后台/恢复瞬间
        //   可能失效，而旧代码已经把 revision 记成已处理 → 按钮永远停在旧颜色）。
        //   改成原地：同步全部颜色令牌 → 整页重新搭一遍（同样不走 Activity 生命周期）。
        if (Palette.revision != uiPaletteRevision && !isFinishing()) {
            uiPaletteRevision = Palette.revision;
            applyPaletteFields();
            applySystemBars();
            lastSig = null;
            zoneSig = "";
            lastSrcSig = null;
            lastChannelOn = false;      // 强制新按钮按新主题重新上色（否则"按键颜色不同步"）
            lastBroadcastOn = false;
            rows.clear();
            kvValues.clear();
            setContentView(buildUi());
            refreshNow();
            return;
        }
        // 服务被系统停掉而界面还开着：自动恢复发现；但用户从通知主动「停止并关闭」/划掉后
        // 不得立刻又把引擎拉起来（2.111）。
        if (!engine.isStarted()) {
            if (!engine.stoppedByUser()) {
                engine.start();
            }
        }
        // ★ 2.111：有自动化规则/远端自动收听等后台工作但服务没在跑时，按需恢复前台服务；
        //   用户主动停止后保持停止，直到下一次用户操作（Engine.start 会清掉 stoppedByUser）。
        long nowMono = android.os.SystemClock.elapsedRealtime();
        if (nowMono - lastServiceCheckMs >= 1000L) {
            lastServiceCheckMs = nowMono;
            try {
                if (!engine.stoppedByUser() && engine.hasActiveWork() && !MixService.isRunning()) {
                    MixService.safeStart(this);
                }
            } catch (Throwable ignored) {
            }
        }
        // ★ 2.110：没有 WiFi/USB/有线可用局域网链路时，引擎自动完整退出域后在这里提示。
        String zoneAutoMsg = engine.takeZoneAutoExitMessage();
        if (zoneAutoMsg != null && !zoneAutoMsg.isEmpty()) {
            toast(zoneAutoMsg);
        }
        String p2pAutoMsg = engine.takeP2pAutoStopMessage();
        if (p2pAutoMsg != null && !p2pAutoMsg.isEmpty()) {
            toast(p2pAutoMsg);
        }
        // ★ 2.56：私域默认送设备媒体声 —— 加入私域后若还没系统投屏授权，主动拉起一次授权窗口。
        maybeRequestZoneProjection();
        // 目标设备 15 秒没信标就自动停掉：否则对端走了，麦克风还一直开着，界面上却找不到开关。
        engine.pruneGoneTargets();

        List<Discovery.Peer> peers;
        try {
            peers = engine.peers();
        } catch (Throwable t) {
            peers = new ArrayList<Discovery.Peer>();
        }
        // ★ 2.75（用户第 2 条）：开启域/私域的设备不支持点对点与广播 ——
        //   本机在域中时点对点列表整体隐藏；不在域中时隐藏已开启域的对端。
        List<Discovery.Peer> p2pPeers = new ArrayList<Discovery.Peer>();
        if (!engine.zoneInDomain()) {
            for (Discovery.Peer p : peers) {
                if (p != null && !Engine.isPublicZonePeer(p)) {
                    p2pPeers.add(p);
                }
            }
        }
        String sig = signature(p2pPeers);
        if (lastSig == null || !sig.equals(lastSig)) {
            lastSig = sig;
            rebuild(p2pPeers);
        }
        for (PeerRow r : rows.values()) {
            r.sync();
        }
        refreshSourceRow();
        refreshChannelRow();
        refreshControlSummary();
        // ★ 2.31.5：一直收不到别人的信标（自己已经发了一阵子）就把发现自检摊开，
        //   别让用户对着"搜索中"干等 —— 这一行能直接区分"我没发出去 / 发了没人回"。
        if (discoveryNow != null) {
            boolean show = engine.discoveryReceived() == 0 && engine.discoveryAttempts() >= 10;
            discoveryNow.setVisibility(show ? View.VISIBLE : View.GONE);
            if (show) {
                setTextIfChanged(discoveryNow, engine.discoverySummary());
            }
        }
        if (subLine != null) {
            // 名字被改过之后，标题下面那行要跟着变（信标 2 秒内带出去，界面立刻变）
            setTextIfChanged(subLine, engine.localName() + " ✏️ · " + engine.platform());
        }
        if (viewMode == MODE_MONITOR && monitorText != null && tickCount % 2 == 0) {
            // 监控档的数字每 300ms 刷一次就够（屏幕上的数字跳得太快反而看不清）
            setTextIfChanged(monitorText, engine.monitorText());
        }
        updateHeader(peers.size());
        maybeAutoInstallUpdate();
        refreshUpdateBanner();
        // ★ 2026-12-26：域页显示「真实直连 + 中继电脑跨网段转来的域成员」；点对点列表仍用直连 peers。
        refreshZone(engine.zonePeers());
        refreshZoneBlock(peers);
        maybeShowZoneInviteDialog();
        maybeShowAutomationShareDialog();
    }

    /** ★ 2026-12-20：私域开启时把主界面上的点对点/广播控件置灰并提示；并更新邀请/申请提示条。 */
    private void refreshZoneBlock(List<Discovery.Peer> peers) {
        boolean on = engine.zoneInDomain();
        if (zoneBlockNote != null) {
            zoneBlockNote.setVisibility(on ? View.VISIBLE : View.GONE);
            if (on) {
                String mode = engine.zoneMode();
                setTextIfChanged(zoneBlockNote, "private".equals(mode)
                        ? (engine.zoneServer()
                            ? "域开启中（私域 · 本机服务端）：域内自动互通；点对点、听广播与广播我的声音已关闭，关闭域后需手动重新开启。"
                            : "域开启中（私域 · 成员）：域内自动互通；点对点、听广播与广播我的声音已关闭，关闭域后需手动重新开启。")
                        : "域开启中（公域）：域内自动互通；点对点、听广播与广播我的声音已关闭，关闭域后需手动重新开启。");
            }
        }
        if (channelCard != null) {
            channelCard.setAlpha(on ? 0.45f : 1f);
        }
        if (channelChip != null) {
            channelChip.setEnabled(!on);
        }
        if (broadcastChip != null) {
            broadcastChip.setEnabled(!on);
        }
        for (PeerRow r : rows.values()) {
            if (r.card != null) {
                // ★ 2.75：域中（公域/私域）点对点卡片列表已隐藏；这里只做兜底置灰。
                r.card.setAlpha(on ? 0.42f : 1f);
            }
        }
        // 顶部邀请提示条：收到邀请必须在本机手动同意（互为白名单会自动接受，不再出现）。
        if (zonePromptBanner != null) {
            List<Engine.ZoneReq> invs = engine.zoneInvites();
            String prompt = "";
            if (invs != null && !invs.isEmpty()) {
                Engine.ZoneReq z = invs.get(0);
                prompt = "「" + (z.name.isEmpty() ? z.peer : z.name)
                        + "」邀请你加入私域 · 点此进入「域」分区手动同意/拒绝";
            }
            zonePromptBanner.setVisibility(prompt.isEmpty() ? View.GONE : View.VISIBLE);
            if (!prompt.isEmpty()) {
                setTextIfChanged(zonePromptBanner, prompt);
            }
        }
    }

    // ────────────────────────────── ★ 2026-12-20：私域（多设备单个耳机） ──────────────────────────────

    private View buildZoneCard() {
        LinearLayout card = card();
        card.addView(text("域", 14.5f, FG, true));
        // ★ 2.54.17：标题下的小字只在详细档显示；简洁档只留基础按键，省画面空间。
        TextView zsub = text("域：公域 / 私域 · 打开即自动互通 · 开启关闭点对点与广播 · 私域只能被邀请加入",
                11.5f, DIM, false);
        registerLong(longTextViews, zsub);
        card.addView(zsub, margins(MATCH, WRAP, 0, dpi(2), 0, dpi(2)));
        TextView help = text("域关闭 = 对局域网完全隐身：不能被加入任何域，也不会被标记（就像这个模式不存在）。\n"
                + "打开域默认本设备出声（加入前可在域页切换），进入域后任何设备都能在本机切「激活/出声」；点哪台设备的「出声」哪台才播放整个域混合声（有耳机走耳机，否则扬声器外放，自动忽略麦克风）。\n"
                + "各设备卡片的「音量」就是该设备的域音量：在任何一台设备上调，全域网内同步。\n"
                + "域开启后点对点、广播与蓝牙自动关闭（公域/私域都不支持点对点与广播）；加入域的设备在点对点/广播列表不可见。\n"
                + "私域：与公域互斥，只能由服务端邀请加入（未加入的私域不可见，不能主动申请）；双方白名单互相包含时邀请自动接受（类似智连）；服务端选专用端口并协商所有成员统一切换；退出私域自动回公域。",
                11.5f, DIM, false);
        help.setLineSpacing(dp(2), 1f);
        registerLong(longTextViews, help);
        card.addView(help, margins(MATCH, WRAP, 0, dpi(2), 0, dpi(8)));
        zoneBody = new LinearLayout(this);
        zoneBody.setOrientation(LinearLayout.VERTICAL);
        card.addView(zoneBody, margins(MATCH, WRAP, 0, dpi(2), 0, 0));
        return card;
    }

    /** ★ 2.54：私域端口设置（手动指定或随机；服务端改端口会自动通知成员跟着切）。★ 2.69 改为现代自定义对话框。 */
    private void showZonePortDialog() {
        final Dialog d = new Dialog(this);
        d.requestWindowFeature(Window.FEATURE_NO_TITLE);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        int cur = engine.zonePort();
        box.addView(text("私域专用端口", 16f, FG, true));
        TextView sub = text("当前：" + (cur > 0 ? ("专用端口 " + cur) : "每次随机") + "\n"
                + "服务端会通知所有成员自动切换到该端口；留空点「随机」则立即换一个新随机端口。",
                11.5f, DIM, false);
        sub.setLineSpacing(dp(2), 1f);
        box.addView(sub, margins(MATCH, WRAP, 0, dpi(8), 0, dpi(12)));

        final EditText input = inputBox("留空 = 每次随机（1024-65534）", InputType.TYPE_CLASS_NUMBER);
        if (cur > 0) {
            input.setText(String.valueOf(cur));
        }
        box.addView(input, margins(MATCH, dpi(46), 0, 0, 0, dpi(14)));

        LinearLayout btns = new LinearLayout(this);
        btns.setOrientation(LinearLayout.HORIZONTAL);
        TextView rnd = chip("随机");
        rnd.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                String err = engine.zoneSetPort(0);
                if (err != null && !err.isEmpty()) {
                    toast(err);
                } else {
                    toast("已随机换用新私域端口，成员自动切换");
                }
                zoneSig = "";
                refreshNow();
                d.dismiss();
            }
        });
        LinearLayout.LayoutParams rlp = margins(0, dpi(44), 0, 0, dpi(6), 0);
        rlp.weight = 1f;
        btns.addView(rnd, rlp);

        TextView cancel = chip("取消");
        cancel.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                d.dismiss();
            }
        });
        LinearLayout.LayoutParams clp = margins(0, dpi(44), 0, 0, dpi(6), 0);
        clp.weight = 1f;
        btns.addView(cancel, clp);

        TextView apply = chip("应用");
        styleChip(apply, true, "应用");
        apply.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                String raw = input.getText() == null ? "" : input.getText().toString().trim();
                int port = 0;
                if (!raw.isEmpty()) {
                    try {
                        port = Integer.parseInt(raw);
                    } catch (Throwable t) {
                        port = -1;
                    }
                    if (port < 1024 || port > 65534) {
                        toast("私域端口必须是 1024-65534 的整数（留空=随机）");
                        return;
                    }
                }
                String err = engine.zoneSetPort(port);
                if (err != null && !err.isEmpty()) {
                    toast(err);
                    return;
                }
                toast(port > 0 ? ("私域端口已设为 " + port + "，成员自动切换") : "已随机换用新私域端口");
                zoneSig = "";
                refreshNow();
                d.dismiss();
            }
        });
        LinearLayout.LayoutParams alp = margins(0, dpi(44), 0, 0, 0, 0);
        alp.weight = 1f;
        btns.addView(apply, alp);
        box.addView(btns);
        showModernDialog(d, box, 420f);
    }

    private void refreshZone(List<Discovery.Peer> peers) {
        if (zoneBody == null) {
            return;
        }
        if (zoneVolDragging) {
            return;     // 正在拖音量条：等松手后再重建，避免打断拖动
        }
        final List<Discovery.Peer> peerList = peers == null
                ? new ArrayList<Discovery.Peer>() : new ArrayList<Discovery.Peer>(peers);
        int st = Math.max(0, Math.min(2, engine.zoneState()));
        boolean mic = engine.zoneMic();
        boolean zoneOn = engine.zoneOn();
        // ★ 2.54.17（用户第 3 条）：手机简洁档几乎完全图形化，只留基础按键；
        //   说明小字/空分区/端口行只在详细档显示。
        boolean simpleZone = viewMode != MODE_DETAIL;
        final String mode = engine.zoneMode();
        if (!mode.equals(zoneUiLastMode)) {
            zoneFoldPublic = false;     // 进入私域时公域默认折叠显示
            zoneUiLastMode = mode;
        }
        boolean hp = engine.zoneHeadphonesConnected();
        boolean paused = engine.zoneListenPaused();
        float localGain = engine.zoneLocalGain();
        boolean server = engine.zoneServer();
        boolean inDomain = engine.zoneInDomain();
        boolean joined = engine.zoneJoined();
        int port = engine.zonePort();
        int portPref = engine.zonePortPref();
        String portError = engine.zonePortError();
        String master = engine.zoneMaster();
        String masterName = engine.zoneMasterName();
        String meId = engine.localId();
        List<Engine.ZoneReq> invites = engine.zoneInvites();
        List<Engine.ZoneReq> applies = engine.zoneApplies();
        List<Engine.ZoneReq> outInvites = engine.zoneOutInvites();
        Engine.ZoneReq outApply = engine.zoneOutApply();
        String applyError = engine.zoneApplyError();
        List<String> whitelist = engine.zoneWhitelist();
        List<String> trusted = engine.zoneTrusted();

        StringBuilder sb = new StringBuilder();
        sb.append(simpleZone ? 'S' : 'D').append('|');
        sb.append(zoneOn ? '1' : '0').append('|').append(mode).append('|').append(st).append('|')
                .append(mic ? '1' : '0').append('|').append(server ? 'S' : 'm')
                .append('|').append(master).append('|').append(inDomain ? '1' : '0')
                .append('|').append(joined ? '1' : '0').append('|').append(port)
                .append('|').append(portPref).append('|').append(portError)
                .append('|').append(applyError).append('|').append(engine.zoneLinkText())
                .append('|').append(zoneFoldPublic ? 'F' : 'f')
                .append('|').append(zoneJoinSpeaker ? 'J' : 'j')
                .append('|').append(hp ? 'H' : 'h').append('|').append(paused ? 'P' : 'p')
                .append('|').append(Math.round(localGain * 100f));
        for (Engine.ZoneReq z : invites) sb.append("|I").append(z.req).append(':').append(z.peer).append(':').append(z.name).append(':').append(z.port);
        for (Engine.ZoneReq z : applies) sb.append("|A").append(z.req).append(':').append(z.peer).append(':').append(z.name);
        for (Engine.ZoneReq z : outInvites) sb.append("|O").append(z.req).append(':').append(z.peer);
        if (outApply != null) sb.append("|OA").append(outApply.req).append(':').append(outApply.peer);
        for (String s : whitelist) sb.append("|W").append(s);
        for (String s : trusted) sb.append("|T").append(s);
        for (Discovery.Peer p : peerList) {
            if (p == null) continue;
            sb.append('|').append(p.nodeId).append(',').append(p.zoneOn ? '1' : '0').append(',')
                    .append(p.zoneMode == null ? "" : p.zoneMode).append(',').append(p.zoneState).append(',')
                    .append(p.zoneMic ? '1' : '0').append(',').append(p.zoneServer ? '1' : '0')
                    .append(',').append(p.zoneMaster == null ? "" : p.zoneMaster).append(',')
                    .append(p.online() ? '1' : '0').append(',').append(p.label()).append(',')
                    .append(p.platform).append(',').append(engine.zoneKickHides(p.nodeId) ? '1' : '0')
                    .append(',').append(p.host).append(':').append(Math.round(engine.zonePeerVolume(p) * 100f));
        }
        String sig = sb.toString();
        if (sig.equals(zoneSig)) {
            return;
        }
        zoneSig = sig;
        zoneBody.removeAllViews();

        // ── 明显总开关：域开关（关=完全隐身；开=进入公域）──
        String swText = simpleZone ? "域开关" : (!zoneOn ? "域开关：已关闭（点此打开，进入公域）"
                : ("private".equals(mode)
                    ? (server ? "域开关：已打开 · 当前在私域（服务端）" : "域开关：已打开 · 当前在私域（成员）")
                    : "域开关：已打开 · 当前在公域"));
        TextView sw = chip(swText);
        styleChip(sw, zoneOn, swText);
        sw.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (engine.zoneOn()) {
                    engine.setZoneOn(false);
                } else {
                    // ★ 2.75（用户第 4 条）：加入前默认本设备出声（可点旁边按钮关掉）。
                    engine.setZoneState(zoneJoinSpeaker ? 2 : 1, Boolean.FALSE);
                    MixService.safeStart(MainActivity.this);
                }
                zoneSig = "";
                refreshNow();
            }
        });
        zoneBody.addView(sw, margins(MATCH, dpi(48), 0, 0, 0, dpi(6)));
        if (!zoneOn) {
            String jsText = simpleZone ? "默认出声" : ("加入后本设备出声：" + (zoneJoinSpeaker ? "开" : "关"));
            TextView joinSpk = chip(jsText);
            styleChip(joinSpk, zoneJoinSpeaker, jsText);
            joinSpk.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    zoneJoinSpeaker = !zoneJoinSpeaker;
                    zoneSig = "";
                    refreshNow();
                }
            });
            zoneBody.addView(joinSpk, margins(MATCH, dpi(40), 0, 0, 0, dpi(6)));
        }
        String hint;
        if (!zoneOn) {
            hint = "域已关闭：对局域网完全隐身 —— 不能被加入任何域，也不会被标记。打开域即进入公域：所有打开域的设备自动声音互通；点对点、广播与蓝牙将自动关闭。";
        } else if ("private".equals(mode)) {
            hint = server
                    ? ("本机正在主持私域（专用端口 " + port + "）；成员统一使用该端口；点对点与广播已关闭。关闭私域服务端会回到公域。")
                    : ("本机已加入「" + masterName + "」的私域（专用端口 " + (port > 0 ? String.valueOf(port) : "协商中") + "）；点对点与广播已关闭。退出私域会回到公域。");
        } else {
            hint = "本机在公域：所有打开域的设备自动声音互通；点对点、广播与蓝牙已关闭。私域只能由服务端邀请加入，未加入的私域不可见。";
        }
        if (!simpleZone) {
            zoneBody.addView(text(hint, 11f, DIM, false), margins(MATCH, WRAP, 0, 0, 0, dpi(6)));
        }
        if (zoneOn) {
            // ★ 2.54.17：动作按钮统一成一颗「私域」（服务端开关 / 已加入则退出回公域）；
            //   端口设置只在详细档作为第二颗「端口」按钮出现；简洁档一颗不多。
            final boolean serverNow = engine.zoneServer();
            final boolean joinedNow = engine.zoneJoined();
            LinearLayout topActs = new LinearLayout(this);
            topActs.setOrientation(LinearLayout.HORIZONTAL);
            String privLabel = simpleZone ? "私域" : (serverNow ? "关闭私域服务端" : (joinedNow ? "退出私域" : "开启私域服务端"));
            TextView srvBtn = chip(privLabel);
            styleChip(srvBtn, serverNow || joinedNow, privLabel);
            srvBtn.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    if (joinedNow && !serverNow) {
                        engine.zoneLeave();
                    } else {
                        engine.setZoneServer(!serverNow);
                    }
                    zoneSig = "";
                    refreshNow();
                }
            });
            LinearLayout.LayoutParams lp1 = margins(0, dpi(40), 0, 0, dpi(6), 0);
            lp1.weight = 1f;
            topActs.addView(srvBtn, lp1);
            if (serverNow && !simpleZone) {
                TextView portBtn = chip("端口 " + port);
                portBtn.setOnClickListener(new View.OnClickListener() {
                    @Override
                    public void onClick(View v) {
                        showZonePortDialog();
                    }
                });
                LinearLayout.LayoutParams lp2 = margins(0, dpi(40), 0, 0, 0, 0);
                lp2.weight = 1f;
                topActs.addView(portBtn, lp2);
            }
            zoneBody.addView(topActs, margins(MATCH, WRAP, 0, 0, 0, dpi(6)));
        }
        if (joined && !simpleZone) {
            String link = engine.zoneLinkText();
            if (link != null && !link.isEmpty()) {
                zoneBody.addView(text(link, 10.5f, DIM, false), margins(MATCH, WRAP, 0, 0, 0, dpi(6)));
            }
        }
        if (portError != null && !portError.isEmpty()) {
            zoneBody.addView(text(portError, 11f, WARN, true), margins(MATCH, WRAP, 0, 0, 0, dpi(6)));
        }
        if (applyError != null && !applyError.isEmpty()) {
            TextView err = text(applyError, 11f, WARN, true);
            err.setLineSpacing(dp(2), 1f);
            zoneBody.addView(err, margins(MATCH, WRAP, 0, 0, 0, dpi(6)));
        }

        // ── 收到的邀请（必须在本机手动同意）──
        for (final Engine.ZoneReq z : invites) {
            LinearLayout pc = zoneBaseCard(ACC);
            pc.addView(text("「" + (z.name.isEmpty() ? z.peer : z.name) + "」邀请你加入私域", 12.5f, FG, true));
            if (!simpleZone) {
                pc.addView(text("同意后本机离开公域进入该私域，并自动切换到服务端协商的专用端口"
                        + (z.port >= 1024 && z.port <= 65534 ? "（" + z.port + "）" : "")
                        + "；默认激活（本机不播放），需要本机播放时可再打开「出声」。互为白名单的设备会自动接受，无需手动点。",
                        10.5f, DIM, false), margins(MATCH, WRAP, 0, dpi(3), 0, dpi(5)));
            }
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            TextView ok = chip("同意加入");
            styleChip(ok, true, "同意加入");
            ok.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    engine.zoneRespondInvite(z.req, true);
                    zoneSig = "";
                    refreshNow();
                }
            });
            LinearLayout.LayoutParams lp1 = margins(0, dpi(36), 0, 0, dpi(5), 0);
            lp1.weight = 1f;
            row.addView(ok, lp1);
            TextView no = chip("拒绝");
            no.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    engine.zoneRespondInvite(z.req, false);
                    zoneSig = "";
                    refreshNow();
                }
            });
            LinearLayout.LayoutParams lp2 = margins(0, dpi(36), 0, 0, 0, 0);
            lp2.weight = 1f;
            row.addView(no, lp2);
            pc.addView(row);
            zoneBody.addView(pc, margins(MATCH, WRAP, 0, 0, 0, dpi(8)));
        }

        // ── 服务端收到的加入申请（同意/拒绝）──
        for (final Engine.ZoneReq z : applies) {
            LinearLayout pc = zoneBaseCard(WARN);
            pc.addView(text("「" + (z.name.isEmpty() ? z.peer : z.name) + "」申请加入私域", 12.5f, FG, true));
            if (!simpleZone) {
                pc.addView(text("同意后它离开公域、切换到本私域的专用端口（" + port + "），成为私域成员。",
                        10.5f, DIM, false), margins(MATCH, WRAP, 0, dpi(3), 0, dpi(5)));
            }
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            TextView ok = chip("同意");
            styleChip(ok, true, "同意");
            ok.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    String err = engine.zoneRespondApply(z.req, true);
                    if (err != null && !err.isEmpty()) toast(err);
                    zoneSig = "";
                    refreshNow();
                }
            });
            LinearLayout.LayoutParams lp1 = margins(0, dpi(36), 0, 0, dpi(5), 0);
            lp1.weight = 1f;
            row.addView(ok, lp1);
            TextView no = chip("拒绝");
            no.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    engine.zoneRespondApply(z.req, false);
                    zoneSig = "";
                    refreshNow();
                }
            });
            LinearLayout.LayoutParams lp2 = margins(0, dpi(36), 0, 0, 0, 0);
            lp2.weight = 1f;
            row.addView(no, lp2);
            pc.addView(row);
            zoneBody.addView(pc, margins(MATCH, WRAP, 0, 0, 0, dpi(8)));
        }

        // ── 分类（★ 2.54：没打开域的设备完全隐身，不进任何列表/标记）──
        final List<Discovery.Peer> publicMembers = new ArrayList<Discovery.Peer>();
        final List<Discovery.Peer> greenMembers = new ArrayList<Discovery.Peer>();
        final List<Discovery.Peer> yellowPeers = new ArrayList<Discovery.Peer>();
        final List<Discovery.Peer> redServers = new ArrayList<Discovery.Peer>();
        Discovery.Peer masterPeer = null;
        for (Discovery.Peer p : peerList) {
            if (p == null || !p.zoneOn || p.zoneState <= 0) {
                continue;
            }
            String pm = p.zoneMode == null ? "" : p.zoneMode;
            if (pm.isEmpty()) {
                pm = (p.zoneServer || (p.zoneMaster != null && !p.zoneMaster.isEmpty())) ? "private" : "";
            }
            if (pm.isEmpty()) {
                continue;
            }
            if ("public".equals(pm) && p.online()) {
                publicMembers.add(p);
                yellowPeers.add(p);
            }
            if ("private".equals(pm)) {
                if (server) {
                    if (p.online() && meId.equals(p.zoneMaster) && p.zoneState > 0
                            && !engine.zoneKickHides(p.nodeId) && engine.zoneWhitelistAllows(p)) {
                        greenMembers.add(p);
                    }
                } else if (joined) {
                    if (p.nodeId.equals(master)) {
                        masterPeer = p;
                    } else if (p.online() && master.equals(p.zoneMaster) && p.zoneState > 0) {
                        greenMembers.add(p);
                    }
                }
                // ★ 2.75（用户第 1 条）：未加入的私域不可见 —— 不再收集/渲染其它私域服务端。
            }
        }

        // ★ 2.75（用户第 1、4 条）：域只保留「公域」「私域」两个框；未加入的私域不可见，
        //   私域只能由服务端邀请加入（不再渲染红区/申请加入）。简洁模式隐藏长说明与白名单，
        //   详细模式才显示白名单。
        boolean detailZone = viewMode == MODE_DETAIL;
        // ★ 2.54.17（用户第 3 条）：域未开启时公域/私域两个框都不显示，只留上方两个按键。
        if (zoneOn) {
            // ── 公域框（简洁档在私域模式下不显示空公域框）──
            boolean showPub = "public".equals(mode) || !simpleZone;
            if (showPub) {
            LinearLayout pub = zoneSection("公域", ACC);
            if ("public".equals(mode)) {
                List<View> pubCards = new ArrayList<View>();
                pubCards.add(buildZoneLocalCard(st, mic, false, false, "", false));
                for (Discovery.Peer p : publicMembers) {
                    pubCards.add(buildZonePublicCard(p));
                }
                addCardGrid(pub, pubCards);
                if (publicMembers.isEmpty() && !simpleZone) {
                    pub.addView(text("公域里暂时只有本机：其它设备打开域后会自动出现在这里并声音互通。", 11f, DIM, false));
                }
            } else {
                pub.addView(text("本机在私域中，暂离公域 · 公域在线 " + (1 + yellowPeers.size()) + " 台", 11f, DIM, false));
            }
            zoneBody.addView(pub, margins(MATCH, WRAP, 0, 0, 0, dpi(8)));
            }

            // ── 私域框：简洁档在公域且没开私域服务端/没加入时不显示空私域框 ──
            boolean showPriv = "private".equals(mode) || server || joined || !simpleZone;
            if (showPriv) {
            LinearLayout priv = zoneSection("私域", OK);
            if ("private".equals(mode)) {
                List<View> greenCards = new ArrayList<View>();
                greenCards.add(buildZoneLocalCard(st, mic, server, joined, masterName, true));
                if (joined && masterPeer != null) {
                    greenCards.add(buildZoneServerCard(masterPeer));
                }
                for (final Discovery.Peer p : greenMembers) {
                    greenCards.add(buildZoneMemberCard(p, server, peerList));
                }
                addCardGrid(priv, greenCards);
                if (server && greenMembers.isEmpty() && !simpleZone) {
                    priv.addView(text("私域里还没有成员：从下方「可邀请进私域的公域设备」中邀请；对方手动同意（互为白名单会自动接受）后自动切到专用端口。", 11f, DIM, false));
                }
                if (server) {
                    priv.addView(text("可邀请进私域的公域设备（仅服务端可见）", 11.5f, WARN, true),
                            margins(MATCH, WRAP, 0, dpi(8), 0, dpi(4)));
                    if (yellowPeers.isEmpty()) {
                        if (!simpleZone) {
                            priv.addView(text("暂时没有可邀请的公域设备（没打开域的不显示、也不能被加入任何域）。", 11f, DIM, false));
                        }
                    } else {
                        List<View> yellowCards = new ArrayList<View>();
                        for (final Discovery.Peer p : yellowPeers) {
                            yellowCards.add(buildZoneYellowCard(p, true, outInvites, peerList));
                        }
                        addCardGrid(priv, yellowCards);
                    }
                }
            } else if (!simpleZone) {
                priv.addView(text("未加入私域：未加入的私域不可见，只能由私域服务端发出邀请后加入。", 11f, DIM, false));
            }
            if (detailZone) {
                priv.addView(buildZoneListSection(
                        "私域设备白名单（服务端）", "为空=不限制；非空仅名单内设备可被邀请/加入。在可邀请/成员卡片上维护。",
                        whitelist, true, peerList), margins(MATCH, WRAP, 0, dpi(8), 0, 0));
                priv.addView(buildZoneListSection(
                        "可信私域白名单（本机）", "为空=不限制；非空只接受名单内服务端的邀请。与服务端白名单互相包含时，邀请会自动接受（类似智连）。",
                        trusted, false, peerList), margins(MATCH, WRAP, 0, dpi(8), 0, 0));
            }
            zoneBody.addView(priv, margins(MATCH, WRAP, 0, 0, 0, dpi(8)));
            }
        }

        if (!simpleZone) {
        String roleText;
        if (!zoneOn) {
            roleText = "域已关闭：本机完全隐身（不能被加入任何域，也不会被标记）";
        } else if ("private".equals(mode)) {
            roleText = server ? ("本机在私域（服务端）· 专用端口 " + port)
                    : ("本机在私域「" + masterName + "」· 专用端口 " + (port > 0 ? String.valueOf(port) : "协商中"));
        } else {
            roleText = "本机在公域 · 所有打开域的设备自动互通";
        }
        int activeCount = !zoneOn ? 0 : (1 + ("public".equals(mode) ? publicMembers.size() : greenMembers.size()));
        zoneBody.addView(text(roleText + (zoneOn ? ("；当前域在线 " + activeCount + " 台（含本机）") : ""),
                10.5f, DIM, false), margins(MATCH, WRAP, 0, 0, 0, dpi(2)));
        }
    }

    private boolean zoneSimpleUi() {
        return viewMode != MODE_DETAIL;
    }

    private LinearLayout zoneBaseCard(int color) {
        LinearLayout c = new LinearLayout(this);
        c.setOrientation(LinearLayout.VERTICAL);
        c.setBackground(roundRect(Palette.PILL_BG, dp(12), color, Math.max(1, dpi(1))));
        c.setPadding(dpi(10), dpi(9), dpi(10), dpi(9));
        return c;
    }

    private TextView zoneRoleTag(Discovery.Peer p) {
        int ps = Math.max(0, Math.min(2, p.zoneState));
        if (ps == 2) {
            return text("出声", 11f, WARN, true);
        }
        if (ps == 1) {
            return text("激活" + (p.zoneMic ? " · 含麦克风" : ""), 11f, OK, true);
        }
        return text("未参与", 11f, DIM, true);
    }

    private View buildZoneLocalCard(int st, boolean mic, boolean server, boolean joined,
                                    String masterName, boolean privateCtx) {
        LinearLayout c = zoneBaseCard(OK);
        LinearLayout h = new LinearLayout(this);
        h.setOrientation(LinearLayout.HORIZONTAL);
        h.setGravity(Gravity.CENTER_VERTICAL);
        h.addView(text(engine.localName() + "（本机）", 12.5f, FG, true),
                new LinearLayout.LayoutParams(0, WRAP, 1f));
        String role;
        if (privateCtx) {
            role = server ? "私域服务端" : (joined ? "私域成员" : "本机");
        } else {
            role = "公域";
        }
        if (!zoneSimpleUi()) {
            h.addView(text(role, 10.5f, DIM, false), margins(WRAP, WRAP, 0, 0, dpi(6), 0));
        }
        h.addView(text(st == 2 ? "出声" : "激活" + (mic && !zoneSimpleUi() ? " · 含麦克风" : ""),
                11f, st == 2 ? WARN : OK, true));
        c.addView(h);
        final boolean speaker = st == 2;
        TextView outBtn = chip("出声");
        styleChip(outBtn, speaker, "出声");
        outBtn.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                engine.zoneSetRole(speaker ? 1 : 2);
                zoneSig = "";
                refreshNow();
            }
        });
        String micLabel = zoneSimpleUi() ? "麦克风" : ("附带麦克风：" + (mic ? "开" : "关"));
        TextView micBtn = chip(micLabel);
        styleChip(micBtn, mic && st == 1, micLabel);
        micBtn.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                engine.zoneSetMic(!engine.zoneMic());
                zoneSig = "";
                refreshNow();
            }
        });
        // ★ 2.68：与域里其它设备卡片统一 —— 「出声」整行等宽；本机独有的「附带麦克风」另起一行同样整行等宽。
        c.addView(outBtn, margins(MATCH, dpi(34), 0, dpi(5), 0, 0));
        c.addView(micBtn, margins(MATCH, dpi(34), 0, dpi(5), 0, 0));
        // ★ 2.54.1：卡片音量可调（本机域收听音量 0~200%）
        c.addView(zoneVolRow(null, engine.zoneLocalGain()), margins(MATCH, WRAP, 0, 0, 0, dpi(2)));
        int port = engine.zonePort();
        String note;
        if (!privateCtx) {
            note = "公域 · 与所有打开域的设备自动声音互通";
        } else {
            note = server ? ("本机作为私域服务端主持私域 · 专用端口 " + port)
                    : ("已加入「" + (masterName == null ? "" : masterName) + "」的私域 · 专用端口 "
                        + (port > 0 ? String.valueOf(port) : "协商中"));
        }
        if (st == 2 && mic) {
            note += "；出声时已自动忽略麦克风（防回声/啸叫）";
        } else if (st == 2) {
            note += engine.zoneHeadphonesConnected()
                    ? "；正在出声（本机播放整个" + (privateCtx ? "私域" : "域") + "混合声 · 已连接耳机走耳机）"
                    : "；正在出声（扬声器外放整个" + (privateCtx ? "私域" : "域") + "混合声）";
        } else {
            note += "；激活（加入域 · 本机静音，采集照常发送；点「出声」由本机播放整个" + (privateCtx ? "私域" : "域") + "混合声）";
        }
        if (!zoneSimpleUi()) {
            c.addView(text(note, 10.5f, DIM, false), margins(MATCH, WRAP, 0, dpi(4), 0, 0));
        }
        return c;
    }

    /**
     * ★ 2.54.3：域卡片上的设备音量滑杆（0~200%）。targetPeer 为 null = 本机域音量；
     * 否则是那台设备的域音量（发控制消息让它本机改，全域网内同步）。
     */
    private LinearLayout zoneVolRow(final Discovery.Peer targetPeer, float value) {
        final boolean local = targetPeer == null;
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.addView(text("音量", 10.5f, DIM, false), new LinearLayout.LayoutParams(dpi(34), WRAP));
        final SeekBar bar = new SeekBar(this);
        bar.setMax(200);
        int pct = Math.round(Math.max(0f, Math.min(2f, value)) * 100f);
        bar.setProgress(pct);
        bar.setProgressTintList(ColorStateList.valueOf(ACC));
        bar.setThumbTintList(ColorStateList.valueOf(ACC));
        LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(0, dpi(30));
        blp.weight = 1f;
        row.addView(bar, blp);
        final TextView val = text(pct + "%", 10.5f, DIM, false);
        val.setGravity(Gravity.END);
        val.setTypeface(Typeface.MONOSPACE);
        row.addView(val, new LinearLayout.LayoutParams(dpi(40), WRAP));
        bar.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override
            public void onProgressChanged(SeekBar sb, int progress, boolean fromUser) {
                setTextIfChanged(val, progress + "%");
                if (!fromUser) {
                    return;
                }
                float g = progress / 100f;
                if (local) {
                    engine.setZoneLocalGain(g);
                } else {
                    String err = engine.zoneSetPeerVolume(targetPeer, g);
                    if (err != null && !err.isEmpty()) {
                        toast(err);
                    }
                }
            }

            @Override
            public void onStartTrackingTouch(SeekBar sb) {
                zoneVolDragging = true;
            }

            @Override
            public void onStopTrackingTouch(SeekBar sb) {
                zoneVolDragging = false;
                zoneSig = "";
                refreshNow();
            }
        });
        return row;
    }

    private View buildZonePublicCard(final Discovery.Peer p) {
        LinearLayout c = zoneBaseCard(OK);
        LinearLayout h = new LinearLayout(this);
        h.setOrientation(LinearLayout.HORIZONTAL);
        h.setGravity(Gravity.CENTER_VERTICAL);
        h.addView(text(p.label(), 12.5f, FG, true), new LinearLayout.LayoutParams(0, WRAP, 1f));
        if (!zoneSimpleUi() && p.platform != null && !p.platform.isEmpty()) {
            h.addView(text(p.platform, 10.5f, DIM, false), margins(WRAP, WRAP, 0, 0, dpi(6), 0));
        }
        h.addView(zoneRoleTag(p));
        c.addView(h);
        final int nextState = p.zoneState == 2 ? 1 : 2;
        TextView outBtn = chip("出声");
        styleChip(outBtn, p.zoneState == 2, "出声");
        outBtn.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                String err = engine.zoneSetMemberRole(p, nextState);
                if (err != null && !err.isEmpty()) toast(err);
                zoneSig = "";
                refreshNow();
            }
        });
        c.addView(outBtn, margins(MATCH, dpi(34), 0, dpi(5), 0, 0));
        if (p.host != null && !p.host.isEmpty()) {
            c.addView(zoneVolRow(p, engine.zonePeerVolume(p)), margins(MATCH, WRAP, 0, dpi(2), 0, 0));
        }
        if (!zoneSimpleUi()) {
            c.addView(text(p.zoneState == 2 ? "打开域 · 公域自动互通 · 正在出声（本机播放）"
                            : "打开域 · 公域自动互通 · 激活（本机静音，不播放）",
                    10.5f, DIM, false), margins(MATCH, WRAP, 0, dpi(4), 0, 0));
        }
        return c;
    }

    private View buildZoneServerCard(final Discovery.Peer p) {
        LinearLayout c = zoneBaseCard(OK);
        LinearLayout h = new LinearLayout(this);
        h.setOrientation(LinearLayout.HORIZONTAL);
        h.setGravity(Gravity.CENTER_VERTICAL);
        h.addView(text(p.label(), 12.5f, FG, true), new LinearLayout.LayoutParams(0, WRAP, 1f));
        if (!zoneSimpleUi()) {
            h.addView(text("私域服务端", 10.5f, DIM, false), margins(WRAP, WRAP, 0, 0, dpi(6), 0));
        }
        h.addView(zoneRoleTag(p));
        c.addView(h);
        // ★ 2.68：服务端卡片也统一带整行等宽的「出声」按钮（同域成员可远程切服务端出声/激活）
        final int nextState = p.zoneState == 2 ? 1 : 2;
        TextView outBtn = chip("出声");
        styleChip(outBtn, p.zoneState == 2, "出声");
        outBtn.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                String err = engine.zoneSetMemberRole(p, nextState);
                if (err != null && !err.isEmpty()) toast(err);
                zoneSig = "";
                refreshNow();
            }
        });
        c.addView(outBtn, margins(MATCH, dpi(34), 0, dpi(5), 0, 0));
        if (p.host != null && !p.host.isEmpty()) {
            c.addView(zoneVolRow(p, engine.zonePeerVolume(p)), margins(MATCH, WRAP, 0, dpi(2), 0, 0));
        }
        int port = engine.zonePort();
        if (!zoneSimpleUi()) {
            c.addView(text("服务端「" + p.label() + "」正在主持本私域 · 专用端口 "
                            + (port > 0 ? String.valueOf(port) : "协商中") + (p.online() ? "" : "（离线）"),
                    10.5f, DIM, false), margins(MATCH, WRAP, 0, dpi(4), 0, 0));
        }
        return c;
    }

    private View buildZoneMemberCard(final Discovery.Peer p, final boolean server,
                                     final List<Discovery.Peer> peerList) {
        LinearLayout c = zoneBaseCard(OK);
        LinearLayout h = new LinearLayout(this);
        h.setOrientation(LinearLayout.HORIZONTAL);
        h.setGravity(Gravity.CENTER_VERTICAL);
        h.addView(text(p.label(), 12.5f, FG, true), new LinearLayout.LayoutParams(0, WRAP, 1f));
        if (!zoneSimpleUi()) {
            h.addView(text("私域成员", 10.5f, DIM, false), margins(WRAP, WRAP, 0, 0, dpi(6), 0));
        }
        h.addView(zoneRoleTag(p));
        c.addView(h);
        final int nextState = p.zoneState == 2 ? 1 : 2;
        TextView outBtn = chip("出声");
        styleChip(outBtn, p.zoneState == 2, "出声");
        outBtn.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                String err = engine.zoneSetMemberRole(p, nextState);
                if (err != null && !err.isEmpty()) toast(err);
                zoneSig = "";
                refreshNow();
            }
        });
        c.addView(outBtn, margins(MATCH, dpi(34), 0, dpi(5), 0, 0));
        if (p.host != null && !p.host.isEmpty()) {
            c.addView(zoneVolRow(p, engine.zonePeerVolume(p)), margins(MATCH, WRAP, 0, dpi(2), 0, 0));
        }
        LinearLayout actions = new LinearLayout(this);
        actions.setOrientation(LinearLayout.HORIZONTAL);
        if (server) {
            TextView wl = chip(engine.zoneWhitelistHas(p) ? "移出白名单" : "加入白名单");
            wl.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    if (engine.zoneWhitelistHas(p)) engine.zoneWhitelistRemove(p.nodeId);
                    else engine.zoneWhitelistAdd(p.nodeId);
                    zoneSig = "";
                    refreshNow();
                }
            });
            LinearLayout.LayoutParams lp = margins(0, dpi(34), 0, 0, dpi(5), 0);
            lp.weight = 1f;
            actions.addView(wl, lp);
            TextView kick = chip("移出私域");
            kick.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    String err = engine.zoneKick(p);
                    toast(err == null || err.isEmpty() ? "已请对方离开私域（回到公域）" : err);
                    zoneSig = "";
                    refreshNow();
                }
            });
            LinearLayout.LayoutParams lp2 = margins(0, dpi(34), 0, 0, 0, 0);
            lp2.weight = 1f;
            actions.addView(kick, lp2);
            c.addView(actions);
        } else if (!zoneSimpleUi()) {
            c.addView(text(p.zoneState == 2 ? "正在出声（本机播放整个私域混合声）" : "激活（本机静音，不播放；点「出声」播放）",
                    10.5f, DIM, false), margins(MATCH, WRAP, 0, dpi(4), 0, 0));
        }
        return c;
    }

    private View buildZoneYellowCard(final Discovery.Peer p, final boolean server,
                                     List<Engine.ZoneReq> outInvites,
                                     final List<Discovery.Peer> peerList) {
        LinearLayout c = zoneBaseCard(WARN);
        LinearLayout h = new LinearLayout(this);
        h.setOrientation(LinearLayout.HORIZONTAL);
        h.setGravity(Gravity.CENTER_VERTICAL);
        h.addView(text(p.label(), 12.5f, FG, true), new LinearLayout.LayoutParams(0, WRAP, 1f));
        if (!zoneSimpleUi() && p.platform != null && !p.platform.isEmpty()) {
            h.addView(text(p.platform, 10.5f, DIM, false), margins(WRAP, WRAP, 0, 0, dpi(6), 0));
        }
        h.addView(text("公域", 11f, OK, true));
        c.addView(h);
        if (!zoneSimpleUi()) {
            c.addView(text(server
                    ? "当前在公域；点「邀请加入」进入私域，对方手动同意（互为白名单会自动接受）后自动切到专用端口。"
                    : "当前在公域；等待私域服务端邀请（未加入的私域不可见，不支持主动申请）。",
                    10.5f, DIM, false), margins(MATCH, WRAP, 0, dpi(4), 0, dpi(4)));
        }
        if (server) {
            Engine.ZoneReq pending = null;
            for (Engine.ZoneReq z : outInvites) {
                if (p.nodeId.equals(z.peer) || (!p.host.isEmpty() && p.host.equals(z.host))) {
                    pending = z;
                    break;
                }
            }
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            if (pending != null) {
                final long req = pending.req;
                TextView wait = chip("已邀请，等对方同意");
                styleChip(wait, true, "已邀请，等对方同意");
                wait.setOnClickListener(new View.OnClickListener() {
                    @Override
                    public void onClick(View v) {
                        engine.zoneCancelInvite(req);
                        zoneSig = "";
                        refreshNow();
                    }
                });
                LinearLayout.LayoutParams lp = margins(0, dpi(34), 0, 0, dpi(5), 0);
                lp.weight = 1f;
                row.addView(wait, lp);
            } else {
                TextView inv = chip("邀请加入");
                styleChip(inv, true, "邀请加入");
                inv.setOnClickListener(new View.OnClickListener() {
                    @Override
                    public void onClick(View v) {
                        String err = engine.zoneInvite(p);
                        toast(err == null || err.isEmpty()
                                ? "已发出私域邀请，等待对方手动同意" : err);
                        zoneSig = "";
                        refreshNow();
                    }
                });
                LinearLayout.LayoutParams lp = margins(0, dpi(34), 0, 0, dpi(5), 0);
                lp.weight = 1f;
                row.addView(inv, lp);
            }
            TextView wl = chip(engine.zoneWhitelistHas(p) ? "移出白名单" : "加入白名单");
            wl.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    if (engine.zoneWhitelistHas(p)) engine.zoneWhitelistRemove(p.nodeId);
                    else engine.zoneWhitelistAdd(p.nodeId);
                    zoneSig = "";
                    refreshNow();
                }
            });
            LinearLayout.LayoutParams lp2 = margins(0, dpi(34), 0, 0, 0, 0);
            lp2.weight = 1f;
            row.addView(wl, lp2);
            c.addView(row);
            c.setOnLongClickListener(new View.OnLongClickListener() {
                @Override
                public boolean onLongClick(View v) {
                    ClipData data = ClipData.newPlainText("zone_peer", p.nodeId);
                    View.DragShadowBuilder shadow = new View.DragShadowBuilder(v);
                    v.startDragAndDrop(data, shadow, null, 0);
                    toast("拖到上方绿区即可邀请「" + p.label() + "」进入私域");
                    return true;
                }
            });
        }
        return c;
    }

    private View buildZoneRedCard(final Discovery.Peer p, boolean zoneOn, boolean inPublic,
                                  String master, Engine.ZoneReq outApply,
                                  final List<Discovery.Peer> peerList) {
        LinearLayout c = zoneBaseCard(Palette.ERR);
        LinearLayout h = new LinearLayout(this);
        h.setOrientation(LinearLayout.HORIZONTAL);
        h.setGravity(Gravity.CENTER_VERTICAL);
        h.addView(text(p.label(), 12.5f, FG, true), new LinearLayout.LayoutParams(0, WRAP, 1f));
        h.addView(text("私域", 11f, Palette.ERR, true));
        c.addView(h);
        int members = 1;
        for (Discovery.Peer q : peerList) {
            if (q != null && q.zoneOn && q.online() && p.nodeId.equals(q.zoneMaster) && q.zoneState > 0) {
                members++;
            }
        }
        String note = "服务端在线 · 在线成员 " + members + " 台（含服务端）";
        if (engine.zoneTrustedHas(p)) {
            note += " · 已在可信白名单";
        }
        c.addView(text(note, 10.5f, DIM, false), margins(MATCH, WRAP, 0, dpi(4), 0, dpi(4)));
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        boolean isCurrent = engine.zoneJoined() && p.nodeId.equals(master);
        boolean applying = outApply != null && p.nodeId.equals(outApply.peer);
        if (isCurrent) {
            TextView cur = chip("当前所在私域");
            styleChip(cur, true, "当前所在私域");
            LinearLayout.LayoutParams lp = margins(0, dpi(34), 0, 0, dpi(5), 0);
            lp.weight = 1f;
            row.addView(cur, lp);
        } else if (applying) {
            TextView cancel = chip("已申请 · 点此取消");
            styleChip(cancel, true, "已申请 · 点此取消");
            cancel.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    engine.zoneCancelApply();
                    zoneSig = "";
                    refreshNow();
                }
            });
            LinearLayout.LayoutParams lp = margins(0, dpi(34), 0, 0, dpi(5), 0);
            lp.weight = 1f;
            row.addView(cancel, lp);
        } else if (!engine.zoneTrustedAllows(p)) {
            TextView warn = chip("不在可信白名单");
            LinearLayout.LayoutParams lp = margins(0, dpi(34), 0, 0, dpi(5), 0);
            lp.weight = 1f;
            row.addView(warn, lp);
        } else if (!inPublic) {
            TextView msg = chip(zoneOn ? "在私域中，先退出" : "先打开域");
            LinearLayout.LayoutParams lp = margins(0, dpi(34), 0, 0, dpi(5), 0);
            lp.weight = 1f;
            row.addView(msg, lp);
        } else {
            TextView apply = chip("申请加入");
            styleChip(apply, true, "申请加入");
            apply.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    String err = engine.zoneApply(p);
                    toast(err == null || err.isEmpty()
                            ? "已提交加入申请，等待服务端同意（同意后离开公域、切到专用端口）" : err);
                    zoneSig = "";
                    refreshNow();
                }
            });
            LinearLayout.LayoutParams lp = margins(0, dpi(34), 0, 0, dpi(5), 0);
            lp.weight = 1f;
            row.addView(apply, lp);
        }
        TextView tr = chip(engine.zoneTrustedHas(p) ? "移出可信" : "设为可信");
        tr.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (engine.zoneTrustedHas(p)) engine.zoneTrustedRemove(p.nodeId);
                else engine.zoneTrustedAdd(p.nodeId);
                zoneSig = "";
                refreshNow();
            }
        });
        LinearLayout.LayoutParams lp2 = margins(0, dpi(34), 0, 0, 0, 0);
        lp2.weight = 1f;
        row.addView(tr, lp2);
        c.addView(row);
        return c;
    }

    private LinearLayout buildZoneListSection(String title, String help, List<String> ids,
                                              final boolean whitelist,
                                              List<Discovery.Peer> peers) {
        LinearLayout box = zoneSection(title, DIM);
        box.addView(text(help, 10.5f, DIM, false), margins(MATCH, WRAP, 0, 0, 0, dpi(5)));
        if (ids == null || ids.isEmpty()) {
            box.addView(text("未设置（不限制）", 11f, DIM, false));
            return box;
        }
        for (final String ident : ids) {
            String label = ident;
            for (Discovery.Peer p : peers) {
                if (p == null) continue;
                if (ident.equalsIgnoreCase(p.nodeId) || ident.equalsIgnoreCase(p.name)) {
                    label = p.label();
                    break;
                }
            }
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setGravity(Gravity.CENTER_VERTICAL);
            row.addView(text(label, 11.5f, FG, false), new LinearLayout.LayoutParams(0, WRAP, 1f));
            TextView rm = chip("移除");
            rm.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    if (whitelist) engine.zoneWhitelistRemove(ident);
                    else engine.zoneTrustedRemove(ident);
                    zoneSig = "";
                    refreshNow();
                }
            });
            row.addView(rm, margins(WRAP, dpi(30), 0, 0, 0, 0));
            box.addView(row, margins(MATCH, WRAP, 0, dpi(2), 0, dpi(2)));
        }
        TextView clear = chip("清空白名单");
        clear.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (whitelist) engine.zoneWhitelistClear();
                else engine.zoneTrustedClear();
                zoneSig = "";
                refreshNow();
            }
        });
        box.addView(clear, margins(WRAP, dpi(32), 0, dpi(4), 0, 0));
        return box;
    }

    /**
     * ★ 2.56 真机实测：私域里默认送「设备媒体声」（Android 10+ 需 MediaProjection 授权）。
     * 进入私域且没有授权时主动弹一次系统窗口；授权回来后 onProjectionGranted 会接手重建采集。
     * 用户拒绝后不反复弹 —— 可在私域页打开「附带麦克风」改用麦克风。
     */
    private boolean zoneBtProjAsked = false;

    private void maybeRequestZoneProjection() {
        if (!engine.zoneInDomain()) {
            zoneProjAsked = false;
            zoneBtProjAsked = false;
            zoneAutoProjTried = false;
            return;
        }
        if (engine.sourceKind() != AudioSend.SRC_PLAYBACK) {
            return;      // 已切到麦克风
        }
        if (engine.hasProjection()) {
            zoneProjAsked = true;
            zoneAutoProjTried = false;   // 投屏授权已在；万一以后丢了还能再次自动兜底
            return;
        }
        // ★ 2.75/2.54.19：已配对且当前路由可用 → 无线调试直接采音，**不弹任何系统窗口**。
        //   蓝牙 A2DP/BLE 输出激活时，部分机型（K90 Android 17）REMOTE_SUBMIX 采到全零，
        //   必须改走系统投屏授权；即使用户中途接通蓝牙，也允许再弹一次应用内提示。
        // ★ 2026-12-29 用户明确：域内「激活」与「出声」都优先无线调试（可像蓝牙耳机一样自由
        //   调送音设备音量）；只有无线调试已配对但当前不可用时才自动兜底共享屏幕。
        boolean needPlaybackOutput = engine.needsProjectionForPlayback();
        boolean btBlocks = ElevatedAdb.mediaRouteBlocksElevated(this);
        boolean paired = ElevatedAdb.isPaired(this);
        boolean elevatedReady = ElevatedAdb.canUseElevatedForRoute(this);
        if (!btBlocks && !needPlaybackOutput && elevatedReady) {
            zoneBtProjAsked = false;
            zoneAutoProjTried = false;   // 无线调试恢复可用 → 仍优先免弹窗；下次不通还能再自动兜底
            return;
        }
        if (!btBlocks && !needPlaybackOutput) {
            zoneBtProjAsked = false;
        }
        if (capturePromptShowing) {
            return;      // 别和正在显示的授权/配对确认框叠窗
        }
        // ★ 2026-12-28/29（用户纠正）：域内激活/出声都优先无线调试；已配对但无线调试当前不通
        //   （Android 17 以前系统会自动关闭无线调试）→ 不放弃，自动拉起系统共享屏幕授权兜底
        //   （只传声音、不传画面）。授权后 AudioSend 直接用投屏采音；无线调试恢复后仍优先无线调试。
        if (!btBlocks && !needPlaybackOutput && paired
                && CapturePolicy.zoneAutoFallbackToProjection(Build.VERSION.SDK_INT,
                        engine.zoneState(), engine.sourceKind(), paired, elevatedReady)) {
            if (zoneAutoProjTried) {
                return;
            }
            if (checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                    != PackageManager.PERMISSION_GRANTED) {
                zoneAutoProjTried = true;   // 授权回调里复位 → 下一拍继续自动拉起共享屏幕授权
                requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_MIC);
                return;
            }
            zoneAutoProjTried = true;
            zoneProjAsked = true;
            toast("无线调试连不上，自动改用系统共享屏幕授权（只传声音、不传画面）；请在系统窗口点「允许」");
            if (!requestProjection()) {
                zoneAutoProjTried = false;
                toast("这台设备没有投屏服务，采不了设备媒体声；请打开系统「无线调试」后再进域");
            }
            return;
        }
        if (btBlocks || needPlaybackOutput) {
            if (zoneBtProjAsked) {
                return;
            }
            zoneBtProjAsked = true;
        } else if (zoneProjAsked) {
            return;
        }
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                != PackageManager.PERMISSION_GRANTED) {
            zoneProjAsked = true;
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_MIC);
            return;
        }
        zoneProjAsked = true;
        showCapturePrompt(CAP_PROMPT_ZONE, null);
    }

    /** ★ 2.94：收到电脑发来的自动化分享时弹确认框（每 150ms 刷新只弹一次；待确认仍可在自动化页再打开）。 */
    private void maybeShowAutomationShareDialog() {
        if (engine == null) {
            return;
        }
        List<Engine.SharedAutomation> pending = engine.pendingAutomationShares();
        if (pending == null || pending.isEmpty()) {
            return;
        }
        for (Engine.SharedAutomation sa : pending) {
            if (sa == null) {
                continue;
            }
            if (sa.shareId.equals(automationSharePromptedKey)) {
                continue;
            }
            automationSharePromptedKey = sa.shareId;
            showAutomationShareDialog(sa);
            return;
        }
    }

    /** ★ 2.94：电脑→手机自动化直传确认框（来源 + 规则摘要 + 冲突选择 + 信任此电脑 + 拒绝）。 */
    private void showAutomationShareDialog(final Engine.SharedAutomation sa) {
        if (sa == null) {
            return;
        }
        final Dialog d = new Dialog(this);
        d.requestWindowFeature(Window.FEATURE_NO_TITLE);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setBackground(roundRect(Palette.dialogBg(), dp(18), LINE, Math.max(1, dpi(1))));
        int pad = dpi(16);
        box.setPadding(pad, pad, pad, pad);
        box.addView(text("接收电脑自动化", 16f, FG, true));
        StringBuilder msg = new StringBuilder();
        msg.append("来自电脑「").append(sa.fromName.isEmpty() ? "电脑" : sa.fromName)
                .append("」").append(sa.host.isEmpty() ? "" : "（" + sa.host + "）").append("：\n\n");
        msg.append(sa.summary);
        msg.append("\n\n");
        if (sa.hasConflict) {
            msg.append("本机已有同名规则").append(sa.conflictNames)
                    .append("（ID 不同）。直接接收不会自动覆盖，请选择「覆盖并接收」或「另存副本」。");
        } else if (sa.updatesExisting) {
            msg.append("本机已有同 ID 规则：接收后会更新它（手机端只读，可随时点「运行」执行）。");
        } else {
            msg.append("接收后会新增到本机自动化（手机端只读，可随时点「运行」执行）。");
        }
        TextView body = text(msg.toString(), 12f, FG, false);
        body.setLineSpacing(dp(3), 1f);
        box.addView(body, margins(MATCH, WRAP, 0, dpi(8), 0, dpi(8)));

        final android.widget.CheckBox trust = new android.widget.CheckBox(this);
        trust.setText("信任这台电脑，以后自动接收（冲突仍不自动覆盖）");
        trust.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f);
        trust.setTextColor(DIM);
        trust.setPadding(0, 0, 0, 0);
        box.addView(trust, margins(MATCH, WRAP, 0, 0, 0, dpi(8)));

        LinearLayout btns = new LinearLayout(this);
        btns.setOrientation(LinearLayout.HORIZONTAL);
        if (sa.hasConflict) {
            TextView overwrite = chip("覆盖并接收");
            styleChip(overwrite, true, "覆盖并接收");
            overwrite.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    d.dismiss();
                    String res = engine.acceptAutomationShare(sa.shareId,
                            trust.isChecked(), "overwrite");
                    automationSharePromptedKey = "";
                    toast(res);
                    hintWifiLocationIfNeeded();
                    refreshAutomationIfActive();
                    refreshNow();
                }
            });
            LinearLayout.LayoutParams lp1 = margins(0, dpi(44), 0, 0, dpi(4), 0);
            lp1.weight = 1f;
            btns.addView(overwrite, lp1);

            TextView copy = chip("另存副本");
            copy.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    d.dismiss();
                    String res = engine.acceptAutomationShare(sa.shareId,
                            trust.isChecked(), "copy");
                    automationSharePromptedKey = "";
                    toast(res);
                    hintWifiLocationIfNeeded();
                    refreshAutomationIfActive();
                    refreshNow();
                }
            });
            LinearLayout.LayoutParams lp2 = margins(0, dpi(44), 0, 0, dpi(4), 0);
            lp2.weight = 1f;
            btns.addView(copy, lp2);
        } else {
            TextView ok = chip("接收");
            styleChip(ok, true, "接收");
            ok.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    d.dismiss();
                    String res = engine.acceptAutomationShare(sa.shareId,
                            trust.isChecked(), "");
                    automationSharePromptedKey = "";
                    toast(res);
                    hintWifiLocationIfNeeded();
                    refreshAutomationIfActive();
                    refreshNow();
                }
            });
            LinearLayout.LayoutParams lp1 = margins(0, dpi(44), 0, 0, dpi(6), 0);
            lp1.weight = 1f;
            btns.addView(ok, lp1);
        }
        TextView no = chip("拒绝");
        no.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                d.dismiss();
                String res = engine.rejectAutomationShare(sa.shareId);
                automationSharePromptedKey = "";
                toast(res);
                refreshAutomationIfActive();
                refreshNow();
            }
        });
        LinearLayout.LayoutParams lp3 = margins(0, dpi(44), 0, 0, 0, 0);
        lp3.weight = 1f;
        btns.addView(no, lp3);
        box.addView(btns);
        showModernDialog(d, box, 500f);
    }

    /** 收到新邀请时弹一个深色对话框：必须由用户在本机手动同意/拒绝。 */
    private void maybeShowZoneInviteDialog() {
        List<Engine.ZoneReq> invs = engine.zoneInvites();
        if (invs == null || invs.isEmpty()) {
            return;
        }
        for (Engine.ZoneReq z : invs) {
            if (z.req == zoneDialogReq) {
                continue;
            }
            zoneDialogReq = z.req;
            showZoneInviteDialog(z);
            return;
        }
    }

    private void showZoneInviteDialog(final Engine.ZoneReq inv) {
        final Dialog d = new Dialog(this);
        d.requestWindowFeature(Window.FEATURE_NO_TITLE);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setBackground(roundRect(Palette.dialogBg(), dp(18), LINE, Math.max(1, dpi(1))));
        int pad = dpi(16);
        box.setPadding(pad, pad, pad, pad);
        box.addView(text("私域邀请", 16f, FG, true));
        TextView msg = text("「" + (inv.name.isEmpty() ? inv.peer : inv.name)
                + "」邀请你加入它的私域。\n\n同意后本机离开公域进入该私域，并自动切换到服务端协商的专用端口"
                + (inv.port >= 1024 && inv.port <= 65534 ? "（" + inv.port + "）" : "")
                + "（默认激活：本机不播放；需要本机播放时可再打开「出声」）；"
                + "拒绝后保持当前状态。只有你手动同意后才会加入。", 12f, FG, false);
        msg.setLineSpacing(dp(3), 1f);
        box.addView(msg, margins(MATCH, WRAP, 0, dpi(8), 0, dpi(12)));
        LinearLayout btns = new LinearLayout(this);
        btns.setOrientation(LinearLayout.HORIZONTAL);
        TextView ok = chip("同意加入");
        styleChip(ok, true, "同意加入");
        ok.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                d.dismiss();
                engine.zoneRespondInvite(inv.req, true);
                zoneSig = "";
                refreshNow();
            }
        });
        LinearLayout.LayoutParams lp1 = margins(0, dpi(44), 0, 0, dpi(6), 0);
        lp1.weight = 1f;
        btns.addView(ok, lp1);
        TextView no = chip("拒绝");
        no.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                d.dismiss();
                engine.zoneRespondInvite(inv.req, false);
                zoneSig = "";
                refreshNow();
            }
        });
        LinearLayout.LayoutParams lp2 = margins(0, dpi(44), 0, 0, dpi(6), 0);
        lp2.weight = 1f;
        btns.addView(no, lp2);
        TextView later = chip("稍后");
        later.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                d.dismiss();
            }
        });
        LinearLayout.LayoutParams lp3 = margins(0, dpi(44), 0, 0, 0, 0);
        lp3.weight = 1f;
        btns.addView(later, lp3);
        box.addView(btns);
        showModernDialog(d, box, 480f);
    }

    /**
     * ★ 2.67：域分区里的设备卡片在平板上也按列排（竖屏 2 列 / 横屏 3 列），手机仍单列整宽。
     * 每行卡片等宽等高，最后一行不足 cols 张时用不可见占位格补齐，列边缘与上一行对齐。
     */
    private void addCardGrid(LinearLayout parent, List<View> cards) {
        if (cards == null || cards.isEmpty()) {
            return;
        }
        int cols = gridColumns();
        if (cols <= 1) {
            for (View v : cards) {
                parent.addView(v, margins(MATCH, WRAP, 0, 0, 0, dpi(6)));
            }
            return;
        }
        int gap = dpi(8);
        int n = cards.size();
        for (int start = 0; start < n; start += cols) {
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setBaselineAligned(false);
            for (int c = 0; c < cols; c++) {
                int idx = start + c;
                View cell;
                if (idx < n) {
                    cell = cards.get(idx);
                } else {
                    cell = new View(this);
                    cell.setVisibility(View.INVISIBLE);
                }
                LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0,
                        idx < n ? MATCH : WRAP, 1f);
                lp.leftMargin = c == 0 ? 0 : gap / 2;
                lp.rightMargin = c == cols - 1 ? 0 : gap / 2;
                row.addView(cell, lp);
            }
            parent.addView(row, margins(MATCH, WRAP, 0, 0, 0, dpi(6)));
        }
    }

    private LinearLayout zoneSection(String title, int color) {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setBackground(roundRect(Palette.PILL_BG, dp(14), color, Math.max(1, dpi(1))));
        box.setPadding(dpi(10), dpi(8), dpi(10), dpi(10));
        box.addView(text(title, 12f, color, true), margins(MATCH, WRAP, 0, 0, 0, dpi(6)));
        return box;
    }

    // ────────────────────────────── ★ 2026-12-19：收到新版安装包提示（手动确认） ──────────────────────────────

    /** 用户点过「稍后」的版本号：只隐藏顶部提示，设置 → 关于 里仍可随时确认安装。 */
    private String updateDismissedVersion() {
        try {
            return getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
                    .getString("update_dismissed_version", "");
        } catch (Throwable t) {
            return "";
        }
    }

    private void dismissUpdateVersion(String version) {
        try {
            getSharedPreferences(PREFS_NAME, MODE_PRIVATE).edit()
                    .putString("update_dismissed_version", version == null ? "" : version).apply();
        } catch (Throwable ignored) {
        }
    }

    /**
     * ★ 2.65.1：已配对无线调试 Elevated 时，收到新版 APK（已下载+SHA256 校验）直接让 shell 助手
     * {@code pm install -r} 静默覆盖安装，不需要用户点系统安装器、不需要「安装未知应用」权限。
     * 每个版本只自动试一次；失败则回退原来的顶部提示条 + 手动安装。
     */
    private void maybeAutoInstallUpdate() {
        if (autoInstallingUpdate || !ElevatedAdb.isPaired(this)) {
            return;
        }
        Updater u = engine.updater();
        Updater.Status st = engine.updateStatus();
        if (u == null || st == null || !st.available || !"ready".equals(st.state)) {
            return;
        }
        if (st.version.equals(autoInstallTriedVersion)) {
            return;
        }
        autoInstallingUpdate = true;
        autoInstallTriedVersion = st.version;
        final android.content.Context appCtx = getApplicationContext();
        final Updater updater = u;
        toast("已配对无线调试：正在自动安装新版 v" + st.version + "（无需手动确认）…");
        new Thread(new Runnable() {
            @Override
            public void run() {
                final Updater.InstallResult res = updater.installSilently(appCtx);
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        autoInstallingUpdate = false;
                        if (res.code == Updater.INSTALL_OK) {
                            toast(res.message);
                        } else {
                            toast(res.message + "（已回退为手动安装）");
                            refreshNow();
                        }
                    }
                });
            }
        }, "am-auto-update").start();
    }

    /** 顶部更新提示条：只有「已下载并校验好、等待用户确认」或「正在接收」时才显示。 */
    private void refreshUpdateBanner() {
        if (updateBanner == null) {
            return;
        }
        Updater.Status st = engine.updateStatus();
        if (st == null) {
            updateBanner.setVisibility(View.GONE);
            return;
        }
        if (st.available && !st.version.equals(updateDismissedVersion())) {
            String src = st.sourceName.isEmpty() ? "局域网设备" : st.sourceName;
            if (ElevatedAdb.isPaired(this) && "ready".equals(st.state)) {
                setTextIfChanged(updateBanner, "⬆ 收到新版 v" + st.version + "（来自「" + src
                        + "」，已校验）· 已配对无线调试，正在自动安装…");
            } else {
                setTextIfChanged(updateBanner, "⬆ 收到新版 v" + st.version + "（来自「" + src
                        + "」，已校验）· 点此确认安装");
            }
            updateBanner.setTextColor(WARN);
            updateBanner.setVisibility(View.VISIBLE);
        } else if ("downloading".equals(st.state) && st.progress > 0) {
            setTextIfChanged(updateBanner, "正在接收新版手机安装包（" + st.progress + "%）…");
            updateBanner.setTextColor(DIM);
            updateBanner.setVisibility(View.VISIBLE);
        } else {
            updateBanner.setVisibility(View.GONE);
        }
    }

    /** 手动确认弹窗：明确告知还需要在系统安装界面点「安装」，本应用不会静默安装。 */
    private void showUpdateDialog() {
        final Updater.Status st = engine.updateStatus();
        if (st == null || !st.available) {
            toast("还没有收到可安装的新版安装包");
            return;
        }
        final Dialog d = new Dialog(this);
        d.requestWindowFeature(Window.FEATURE_NO_TITLE);

        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setBackground(roundRect(Palette.dialogBg(), dp(18), LINE, Math.max(1, dpi(1))));
        int pad = dpi(16);
        box.setPadding(pad, pad, pad, pad);

        box.addView(text("⬆ 发现新版本 v" + st.version, 16f, FG, true));
        String src = st.sourceName.isEmpty() ? "局域网设备" : st.sourceName;
        String body = "已从「" + src + "」自动下载并校验完整性（SHA256 一致）。\n"
                + "注意：SHA256 只验证文件完整性，不验证发送设备身份；请只使用可信局域网设备。\n"
                + "当前版本：v" + st.localVersion + " → 新版本：v" + st.version + "\n"
                + "安装包大小：" + Math.max(1, Math.round(st.size / 1024f)) + " KB\n\n"
                + "点「安装更新」只会打开系统安装界面，还需要你在系统界面里点「安装」确认；"
                + "打开前会显式核对更新包签名与当前应用一致。本应用不会静默安装，也不会自动重启。";
        TextView info = text(body, 12f, FG, false);
        info.setLineSpacing(dp(3), 1f);
        box.addView(info, margins(MATCH, WRAP, 0, dpi(10), 0, dpi(12)));

        LinearLayout btns = new LinearLayout(this);
        btns.setOrientation(LinearLayout.HORIZONTAL);
        TextView install = chip("安装更新");
        styleChip(install, true, "安装更新");
        install.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                d.dismiss();
                installUpdateNow();
            }
        });
        LinearLayout.LayoutParams ilp = margins(0, dpi(46), 0, 0, dpi(8), 0);
        ilp.weight = 1f;
        btns.addView(install, ilp);

        TextView later = chip("稍后");
        later.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                dismissUpdateVersion(st.version);
                d.dismiss();
                refreshNow();
            }
        });
        LinearLayout.LayoutParams llp = margins(0, dpi(46), 0, 0, 0, 0);
        llp.weight = 1f;
        btns.addView(later, llp);
        box.addView(btns);

        showModernDialog(d, box, 480f);
    }

    /** 用户已手动确认：再校验一次安装包并打开系统安装器（或先引导开「安装未知应用」权限）。 */
    private void installUpdateNow() {
        Updater u = engine.updater();
        if (u == null) {
            toast("更新管理器还没就绪，请稍候再试");
            return;
        }
        Updater.InstallResult res = u.installPending(this);
        if (res.code == Updater.INSTALL_NEED_PERMISSION) {
            pendingInstallPermission = true;
        }
        Toast.makeText(this, res.message, Toast.LENGTH_LONG).show();
        refreshNow();
    }

    /** 刷新「听广播 / 广播我的声音」那一块（状态会随"收到几个包"变，所以每 150ms 一起刷）。 */
    private void refreshChannelRow() {
        if (channelNow == null) {
            return;
        }
        boolean inZone = engine.zoneInDomain();
        boolean on = !inZone && engine.isChannelListening();
        if (channelChip != null && on != lastChannelOn) {
            lastChannelOn = on;
            styleChip(channelChip, on, "📻 听广播");
        }
        setTextIfChanged(channelNow, inZone ? "域开启中：听广播已关闭" : engine.channelStateText());
        int color = on ? OK : DIM;
        if (channelNow.getCurrentTextColor() != color) {
            channelNow.setTextColor(color);
        }

        // ★ 发送侧：📢 广播我的声音
        boolean bc = !inZone && engine.isBroadcasting();
        if (broadcastChip != null && bc != lastBroadcastOn) {
            lastBroadcastOn = bc;
            styleChip(broadcastChip, bc, "📢 广播我的声音");
        }
        if (broadcastNow != null) {
            setTextIfChanged(broadcastNow, inZone ? "域开启中：广播我的声音已关闭" : engine.broadcastStateText());
            broadcastNow.setVisibility(
                    (inZone || bc || engine.sendTargetCount() > 0) ? View.VISIBLE : View.GONE);
            // 目标多的时候用警告色 —— 带宽/分片的代价要显眼，但不拦着用户用
            int bcColor = !bc ? DIM : (engine.sendTargetCount() >= 4 ? WARN : OK);
            if (broadcastNow.getCurrentTextColor() != bcColor) {
                broadcastNow.setTextColor(bcColor);
            }
        }

        // ★ ④ 「已停止向 XXX 发送 —— 它已经 18 秒没有消息了…」
        if (suspendedLine != null) {
            String susp = engine.sendSuspendedText();
            setTextIfChanged(suspendedLine, susp.length() > 0 ? ("⏸ " + susp) : "");
            suspendedLine.setVisibility(susp.length() > 0 ? View.VISIBLE : View.GONE);
        }
        // ★ 2.42.3：档位（按钮已搬进「⚙ 设置」，这里只更新当前生效值）
        if (qualityNow != null) setTextIfChanged(qualityNow, engine.qualityStateText());
        if (linkNowText != null) {
            setTextIfChanged(linkNowText, "当前：" + engine.linkPreferenceLabel());
        }
    }

    /**
     * 刷新「送什么声音」那一块。
     *
     * <p>为什么每 150ms 都刷：音源会因为"授权被系统收回""设备采不到本机声音"而<b>自己变</b>，
     * 用户看到的必须是当下真实的那一个，而不是他上次点的那个。
     *
     * <p>★ 2026-10-19 用户第 2/4 条：两颗按钮的视觉状态<b>每次都从引擎的真实状态</b>
     * （{@link Engine#sourceActive}）现读，不用任何缓存的标志位 —— 否则就会出现
     * "实际在采麦克风、按钮却还是灰的"。
     */
    private void refreshSourceRow() {
        boolean supported = engine.playbackSupported();
        boolean sending = engine.senderRunning();
        int state = engine.sourceState();      // 真实状态：OFF / MIC / PLAYBACK
        // 只在状态真的变了才重建按钮背景（150ms 一次，别一直产生垃圾对象）
        String sig = state + "|" + supported + "|" + sending + "|" + engine.hasProjection()
                + "|" + Palette.flow + "|" + Palette.revision;
        if (!sig.equals(lastSrcSig)) {
            lastSrcSig = sig;
            if (srcHalfStyle) {
                // ★ 2.59：声源半边按键 —— 两个音源互斥，哪一路在采就亮对应半边。
                styleHalfChip(srcPlaybackBtn, supported && engine.sourceActive(AudioSend.SRC_PLAYBACK),
                        "本机声音", true);
                styleHalfChip(srcMicBtn, engine.sourceActive(AudioSend.SRC_MIC), "麦克风", false);
            } else {
                // ★ 2.67：平板顶部是独立整键，用普通 chip 样式。
                styleChip(srcPlaybackBtn, supported && engine.sourceActive(AudioSend.SRC_PLAYBACK),
                        "本机声音");
                styleChip(srcMicBtn, engine.sourceActive(AudioSend.SRC_MIC), "麦克风");
            }
            // 低版本把「本机声音」画成没选中的样子：点了会明确告诉你"不支持"，
            // 而不是选中了却什么也采不到（那正是会误导人的地方）。
            if (playChip != null) {
                styleChip(playChip, supported && engine.sourceActive(AudioSend.SRC_PLAYBACK), "🔊 本机声音");
            }
            if (micChip != null) {
                styleChip(micChip, engine.sourceActive(AudioSend.SRC_MIC), "🎤 麦克风");
            }
        }
        if (sourceNow == null) {
            return;
        }
        setTextIfChanged(sourceNow, engine.sourceStateText());
        int color = engine.sourceMismatch() ? WARN : (sending ? OK : DIM);
        if (sourceNow.getCurrentTextColor() != color) {
            sourceNow.setTextColor(color);
        }
        String hint = engine.silenceHintText();
        setTextIfChanged(sourceWarn, hint);
        sourceWarn.setVisibility(hint.length() == 0 ? View.GONE : View.VISIBLE);
    }

    private void refreshNow() {
        refresh();
        refreshDetails();
    }

    private static String signature(List<Discovery.Peer> peers) {
        StringBuilder sb = new StringBuilder();
        for (Discovery.Peer p : peers) {
            sb.append(Engine.idOf(p)).append('|');
        }
        return sb.toString();
    }

    private void rebuild(List<Discovery.Peer> peers) {
        listBox.removeAllViews();
        rows.clear();
        discoveryNow = null;           // 旧空状态卡片一起被丢掉，别再更新它
        dynLongTextViews.clear();      // 空状态卡片里的长说明跟着旧 View 一起丢掉
        if (peers.isEmpty()) {
            listBox.addView(buildEmptyCard());
            return;
        }
        List<PeerRow> list = new ArrayList<PeerRow>();
        for (Discovery.Peer p : peers) {
            PeerRow r = new PeerRow(p);
            rows.put(Engine.idOf(p), r);
            list.add(r);
        }
        layoutPeerCards(list);
    }

    /**
     * ★ 2.67：设备卡片按列排布 —— 手机 1 列（原样纵向整宽）；平板竖屏 2 列、横屏 3 列。
     *
     * <p>用「行 LinearLayout + 等权重格子」实现：同一行卡片等宽等高；最后一行不足时用不可见占位格补齐，
     * 并给每个格子相同的左右半间距，保证最后一行的卡片宽度与上面几行严格对齐。
     */
    private void layoutPeerCards(List<PeerRow> list) {
        int cols = gridColumns();
        if (cols <= 1) {
            for (PeerRow r : list) {
                r.card.setLayoutParams(margins(MATCH, WRAP, 0, dpi(10), 0, 0));
                listBox.addView(r.card);
            }
            return;
        }
        int gap = dpi(10);
        int n = list.size();
        for (int start = 0; start < n; start += cols) {
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setBaselineAligned(false);
            for (int c = 0; c < cols; c++) {
                int idx = start + c;
                View cell;
                if (idx < n) {
                    cell = list.get(idx).card;
                } else {
                    cell = new View(this);
                    cell.setVisibility(View.INVISIBLE);
                }
                LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0,
                        idx < n ? MATCH : WRAP, 1f);
                lp.leftMargin = c == 0 ? 0 : gap / 2;
                lp.rightMargin = c == cols - 1 ? 0 : gap / 2;
                row.addView(cell, lp);
            }
            listBox.addView(row, margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        }
    }

    private void updateHeader(int peerCount) {
        int conn = engine.connectedCount();
        // ★ 在线数含本机（用户原话：「右上角应当显示三台设备在线。因为本机也算。」）。
        //   文案上写清楚"含本机"，不让人自己猜这个数字包不包含自己。
        int online = peerCount + 1;
        if (conn > 0) {
            setTextIfChanged(pill, "正在传输 本机 + " + conn + " 台");
            stylePill(OK);
        } else if (peerCount > 0) {
            setTextIfChanged(pill, online + " 台在线（含本机）");
            stylePill(ACC);
        } else {
            setTextIfChanged(pill, "搜索中…（本机 1 台）");
            stylePill(DIM);
        }
    }

    private void refreshDetails() {
        if (viewMode != MODE_DETAIL) {
            return;      // 只有「详细」档才刷这串数字（别的档这些 View 本来就看不见，白算一遍）
        }
        put("name", engine.nodeName() + " · " + engine.platform()
                + (engine.localNameIsCustom() ? "（名字：用户自定义）" : "（名字：默认）"));
        put("ip", engine.localIpsText());
        put("port", engine.audioPort() + "（UDP，收发都用它）");
        put("disc_port", engine.discoveryPort() + "（UDP，发现/控制；要和电脑一致）");
        put("found", engine.peers().size() + " 台");
        put("conn", "收听 " + engine.listeningCount() + " 台 / 送声 " + engine.sendingCount() + " 台");
        // ★ 「实际收到哪几路」：开关是意图，这一行才是事实（放最前面，跟"已连接"挨着）
        put("streams", engine.recvStreamsText());
        // ★ 发出去：几台、逐台发了多少、带宽是多少（不藏代价）
        put("send", engine.sendStatsText());
        put("volume", engine.volumeText() + "\n" + engine.systemVolumeText()
                + "\n" + engine.allStreamVolumeText());
        put("volmode", engine.volumeModeText());
        put("recv", engine.statsText());
        put("send", engine.sendStatsText());
        // 对端回话：这是"哪一端没在发"最直接的证据（对方自己说的）。
        put("peers", Diagnosis.peersSummary(engine.peerStatsList(), SystemClock.elapsedRealtime()));
        put("disc", engine.discoveryStatsText());
        // ★ 2.42.3（第 1 条）：广播这一条链的现场证据（端口 → 包数 → 活跃流）。
        put("broadcast", engine.channelStateText());
        put("quality", engine.qualityStateText());
    }

    private void put(String key, String value) {
        TextView v = kvValues.get(key);
        if (v != null) {
            setTextIfChanged(v, value);
        }
    }

    // ────────────────────────────── 交互 ──────────────────────────────

    private void onListenClick(Discovery.Peer p) {
        if (engine.localPublicZone()) {
            toast("本机在域中：点对点与广播不可用，请先在「域」分区关闭域");
            return;
        }
        if (Engine.isPublicZonePeer(p) && !engine.isListening(p)) {
            toast("「" + p.label() + "」已开启域：点对点与广播不可用，请在「域」里互通");
            return;
        }
        boolean on = engine.isListening(p);
        engine.setListening(p, !on);
        if (!on) {
            MixService.safeStart(this);
        }
        toast((on ? "已停止收听 " : "开始收听 ") + p.label());
        refreshNow();
    }

    private void onSendClick(Discovery.Peer p) {
        if (engine.localPublicZone()) {
            toast("本机在域中：点对点与广播不可用，请先在「域」分区关闭域");
            return;
        }
        if (Engine.isPublicZonePeer(p) && !engine.isSending(p)) {
            toast("「" + p.label() + "」已开启域：点对点与广播不可用，请在「域」里互通");
            return;
        }
        // ★ 2026-10-16 用户把这件事钉死了：「广播是和路由独立开的。你别混一起了。
        //   广播就是设备想说就说想听就听，但是不能关闭或者开启其他设备的听说。」
        //   所以这里**不再**因为"正在广播"去拦着逐台那个按钮 —— 广播是电台，
        //   逐台「送声音」是点对点，两条线互不相干：广播开着也能单独补送给某台。
        if (engine.isSending(p)) {
            // ★ 2026-12-26（用户）：改成「静音档先、外放档后」循环 0 停止 → 2 静音 → 1 外放 → 0。
            //   大多数人要的是静音档直接走无线调试 shell 采音（免投屏弹窗），不再先强制外放。
            int mode = engine.sendMode();
            if (mode == 1) {
                engine.setSendMode(0);      // 内部会把音量还原
                toast("已停止送声音：" + p.label() + "（第 0 档）");
                refreshNow();
                return;
            }
            // 静音档（2）→ 外放档（1）：本机声音需要投屏授权；已授权或麦克风直接切。
            if (engine.sourceKind() != AudioSend.SRC_PLAYBACK || engine.hasProjection()) {
                engine.setSendMode(1);
                toast("已切到外放档：手机也会播放本机声音");
                refreshNow();
                return;
            }
            pendingSend = p;
            pendingSendAfterPair = false;
            pendingSwitchToExternal = true;
            showCapturePrompt(CAP_PROMPT_SEND, p);
            return;
        }
        // 已经在送别的设备（档位 1/2）：把这一台加进目标，保持当前档位。
        // 这就是"多送一台只是多一个收包人"，不重建采集。
        if (engine.sendMode() >= 1 && engine.sourceEnabled()) {
            engine.setSending(p, true);
            MixService.safeStart(this);
            toast("开始送声音：" + p.label() + "（第 " + engine.sendMode() + " 档）");
            refreshNow();
            return;
        }
        // ★ 2026-10-19：音源开关关着就没有声音可送 —— 明确提示去主控区打开，而不是悄悄替你开
        //   （尤其是绝不能替用户打开麦克风）。
        if (!engine.sourceEnabled()) {
            toast("音源已关闭：先在主控区点「🔊 本机声音」或「🎤 麦克风」打开采集");
            return;
        }
        // ★ ④ 用户原话：「手机界面点击送声音后，应当判断手机是否在电脑的蓝牙设备列表里。
        //   如果是就让用户判断到底用蓝牙还是WiFi。如果否就直接走WiFi路径。」
        //   只在"从没在送 → 要开始送"这条路上问（上面的"正在送 → 停止"已经提前返回，绝不弹窗）。
        //   匹配不上（老电脑没报 bt / 名单里没有我这台）就完全保持原样，直接走 WiFi。
        if (LinkPolicy.btNameMatches(engine.localName(), p.btNames)) {
            askBluetoothOrWifi(p);
            return;
        }
        startSendFlow(p);
    }

    /**
     * ★ ④ 这台电脑的蓝牙名单里有我 —— 先问一句走蓝牙还是 WiFi。
     *
     * <p>为什么默认/推荐是 WiFi：用户前几条反馈刚把 WiFi 这条路修好并测通，而蓝牙那条
     * （电脑端面板 ②「设备与路由」里的蓝牙那一段）还在验证中；所以推荐项永远是 WiFi，
     * 让用户"什么都不想，点一下最左边的按钮"就能拿到今天这个已经能用的结果。
     *
     * <p>为什么选「走蓝牙」不直接开始发送：蓝牙这条路要先在系统设置里把电脑连上、
     * 还要确认「媒体音频」开着 —— 这两件事 App 没有权限替用户做，只能把人送到设置页。
     */
    private void askBluetoothOrWifi(final Discovery.Peer p) {
        final String pcName = p.label();      // 电脑名：toast 里要照着念给它
        // 用工程自己的深色 Dialog，不用系统 AlertDialog —— 理由见 showDiagnosisDialog 的注释：
        // 系统那个是亮色底板，和整页深色视觉不搭（这个工程零依赖、圆角全靠自己画）。
        final Dialog d = new Dialog(this);
        d.requestWindowFeature(Window.FEATURE_NO_TITLE);

        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setBackground(roundRect(Palette.dialogBg(), dp(18), LINE, Math.max(1, dpi(1))));
        int pad = dpi(16);
        box.setPadding(pad, pad, pad, pad);

        box.addView(text("这台电脑也能用蓝牙接你的声音", 16f, FG, true));
        TextView hint = text("它认得你 —— 你的手机名出现在这台电脑的蓝牙设备列表里。\n"
                + "走 WiFi：和现在一样，声音走局域网，已经在正常工作（推荐）。\n"
                + "走蓝牙：**由电脑去连你的蓝牙**（连接由那边发起，你这边不用动手）—— "
                + "声音就不占 WiFi 了。要是电脑回报「没找到你这台」，说明还没在 Windows 里配对过，"
                + "去手机蓝牙设置里配对一次就好。", 11.5f, DIM, false);
        hint.setLineSpacing(dp(3), 1f);
        box.addView(hint, margins(MATCH, WRAP, 0, dpi(8), 0, dpi(12)));

        TextView wifi = chip("走 WiFi（推荐）");
        styleChip(wifi, true, "走 WiFi（推荐）");     // 推荐项高亮，等于"点最上面那个就是今天的效果"
        wifi.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                d.dismiss();
                startSendFlow(p);                    // 保持今天的行为
            }
        });
        box.addView(wifi, margins(MATCH, dpi(46), 0, 0, 0, dpi(8)));

        TextView bt = chip("走蓝牙（电脑去连）");
        bt.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                d.dismiss();
                askPcForBluetooth(p);
            }
        });
        box.addView(bt, margins(MATCH, dpi(46), 0, 0, 0, dpi(8)));

        TextView cancel = chip("取消");
        cancel.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                d.dismiss();
            }
        });
        box.addView(cancel, margins(MATCH, dpi(46), 0, 0, 0, 0));

        showModernDialog(d, box, 480f);
    }

    // ★ 2026-11-04（第 4 条）：三档弹窗已删除，改为「按一下换一下」的循环按键（0↔1）。

    /**
     * ★ ④ 请**电脑**去连我的蓝牙（用户原话：「手机确认走蓝牙后应当由电脑发送蓝牙请求
     * 并配对互相连接」）。
     *
     * <p>手机这边只把请求挂在这台的统计包里（每 2 秒重复一次，幂等）；真正打开
     * A2DP sink 的是电脑 —— 蓝牙设备列表在它那边，而且一次连接要跑几秒 PowerShell。
     * <p>电脑连成没连成，会在**电脑面板 ② 里「蓝牙（手机的声音）」那一段**写出来
     * （以及电脑的诊断报告里），所以这里只负责把话说清楚，不让用户盯着手机等。
     */
    private void askPcForBluetooth(final Discovery.Peer p) {
        engine.setBtWant(p, true);
        MixService.safeStart(this);
        toast("已请电脑去连你的蓝牙 —— 连上后声音就走蓝牙过去；"
                + "连成没连成看电脑面板 ② 里「蓝牙（手机的声音）」那一段");
    }

    /**
     * 「送声音」的完整流程。顺序是有原因的：
     * <ol>
     *   <li>低于安卓 10 → 本机声音这个能力根本不存在，直接改成麦克风并说清楚；</li>
     *   <li>要录音权限 —— <b>采本机声音同样需要它</b>（系统对 AudioRecord 一律要求 RECORD_AUDIO），
     *       界面上会写明"不会采你说话的声音"，免得用户又以为这是对讲机；</li>
     *   <li>选的是本机声音且还没授权 → 弹一次系统授权窗口，授权回来之后由前台服务接着开始送。</li>
     * </ol>
     */
    private void startSendFlow(Discovery.Peer p) {
        if (p == null) {
            return;
        }
        // 走这条路 = 走 WiFi：把之前"请电脑连蓝牙"的请求撤掉（幂等字段，撤了自然变 false），
        // 免得用户改主意之后电脑还一直往蓝牙那条路使劲。
        engine.setBtWant(p, false);
        int want = engine.sourceKind();
        if (want == AudioSend.SRC_PLAYBACK && !engine.playbackSupported()) {
            // ★ 绝不自动改用麦克风（用户隐私硬约束）：如实说明，让用户自己去点「🎤 麦克风」。
            toast("你的安卓版本不支持采本机声音（要 Android 10 及以上），请改用麦克风");
            return;
        }
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                != PackageManager.PERMISSION_GRANTED) {
            pendingSend = p;
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_MIC);
            return;
        }
        if (want == AudioSend.SRC_PLAYBACK && !engine.hasProjection()
                && (engine.sendWouldPlayOutLoud() || !ElevatedAdb.canUseElevatedForRoute(this))) {
            // ★ 2.75：不再直接拉系统「共享屏幕」窗口 —— 先弹应用内确认框（NectarLink 式）：
            //   已配对但暂时连不上 → 重试无线调试 / 临时投屏；
            //   未配对 → 一次配对无线调试（以后免弹窗） / 继续走系统授权。
            // ★ 2026-12-26：默认静音档时已配对走 shell 会直接放行，不会走到这里。
            pendingSend = p;
            pendingSendAfterPair = false;
            pendingSwitchToExternal = false;
            showCapturePrompt(CAP_PROMPT_SEND, p);
            return;
        }
        pendingSend = null;
        pendingSendAfterPair = false;
        pendingSwitchToExternal = false;
        // ★ 2026-12-26：新起送声默认静音档（shell 采音），不会先落进外放档触发投屏弹窗。
        boolean silentStart = engine.sourceKind() == AudioSend.SRC_PLAYBACK
                && engine.sendModePref() != 1;
        engine.setSending(p, true);
        // 提示里说的是"打算送什么"；真实采到的是什么，下面那行状态 150ms 内就会如实刷新
        // （采不到本机声音时会写"已退回麦克风 + 原因"）。
        toast("开始送声音：" + AudioSend.sourceShortName(want) + " → " + p.label()
                + (silentStart ? "（静音档，手机不响）" : ""));
        MixService.safeStart(this);
        refreshNow();
    }

    /**
     * ★ 2.54.24：点「广播我的声音」的统一入口。
     * 旧实现漏了两件事：① 没检查/申请 RECORD_AUDIO（全新安装后点广播采集直接失败，
     * 界面只显示错误、广播开关却已经亮了）；② 开启广播没像 startSendFlow 那样叫
     * MixService.safeStart()，服务被通知栏停掉后广播会缺少前台服务/WakeLock。
     * 现在与送声音走同一条前置流程：录音权限 → 外放档投屏授权提示 → 再真正开广播。
     */
    private void startBroadcastFlow() {
        if (engine == null) {
            return;
        }
        if (engine.zoneState() > 0) {
            toast("域开启中：广播我的声音已屏蔽，请先关闭域开关");
            return;
        }
        boolean on = !engine.isBroadcasting();
        if (on && !engine.sourceEnabled()) {
            toast("音源已关闭：先点「🔊 本机声音」或「🎤 麦克风」打开采集");
            return;
        }
        if (on && checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                != PackageManager.PERMISSION_GRANTED) {
            pendingBroadcastAfterMic = true;
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_MIC);
            return;
        }
        // ★ 2.54.22：外放档广播改用投屏授权采集（手机正常外放、无监听音轨回路）；
        //   静音档仍走无线调试 Elevated 免弹窗。
        if (on && engine.sourceKind() == AudioSend.SRC_PLAYBACK
                && !engine.hasProjection()
                && (engine.sendWouldPlayOutLoud() || !ElevatedAdb.canUseElevatedForRoute(this))) {
            showCapturePrompt(CAP_PROMPT_BROADCAST, null);
            return;
        }
        engine.setBroadcasting(on);
        if (on) {
            MixService.safeStart(this);
        }
        toast(on ? "已开始广播：我的声音送给每一台在线设备" : "已停止广播");
        refreshNow();
    }

    /** 弹系统授权窗口（「是否允许乐桥AUDIO MIXING 录制或投放？」）。返回 false = 连窗口都拉不起来。 */
    private boolean requestProjection() {
        try {
            MediaProjectionManager mgr =
                    (MediaProjectionManager) getSystemService(MEDIA_PROJECTION_SERVICE);
            if (mgr == null) {
                return false;
            }
            startActivityForResult(mgr.createScreenCaptureIntent(), REQ_PROJ);
            return true;
        } catch (Throwable t) {
            toast("拉不起授权窗口：" + t);
            return false;
        }
    }

    /**
     * ★ 2.75（用户第 1 条，参照 NectarLink）：采集本机声音前的**应用内确认框**。
     *
     * <p>以前一点「送声音」/进域就直接拉起 Android 的「录制或投放（共享屏幕）」系统窗口，
     * 一次重启 App 又要再弹，用户感受很差。NectarLink 的做法是：配对无线调试后直接由
     * shell 助手（REMOTE_SUBMIX）采音，系统窗口一次都不弹；没配对时才让系统询问。
     * 这里把流程改成：
     * <ul>
     *   <li>已配对且可用 → 直接开始，连这个框都不弹；</li>
     *   <li>已配对但暂时连不上 → 本框提供「重试无线调试」/「临时用系统投屏授权」；</li>
     *   <li>未配对 → 本框推荐「配对无线调试一次（以后免弹窗）」，也允许「继续」走系统授权一次。</li>
     * </ul>
     * 只采集手机正在播放的声音，不采屏幕画面、不采麦克风（文案与系统窗口的「共享屏幕」区分开）。
     */
    private void showCapturePrompt(final int kind, final Discovery.Peer peer) {
        if (capturePromptShowing || isFinishing()) {
            return;
        }
        capturePromptShowing = true;
        final boolean[] acted = {false};
        final Dialog d = new Dialog(this);
        d.requestWindowFeature(Window.FEATURE_NO_TITLE);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setBackground(roundRect(Palette.dialogBg(), dp(18), LINE, Math.max(1, dpi(1))));
        int pad = dpi(16);
        box.setPadding(pad, pad, pad, pad);
        String who = (peer != null && peer.label() != null && !peer.label().isEmpty())
                ? "「" + peer.label() + "」"
                : (kind == CAP_PROMPT_ZONE ? "域内设备"
                        : (kind == CAP_PROMPT_BROADCAST ? "局域网里的设备" : "本应用"));
        box.addView(text(who + "想播放你手机的声音", 16f, FG, true));
        boolean paired = ElevatedAdb.isPaired(this);
        boolean btBlocks = ElevatedAdb.mediaRouteBlocksElevated(this);
        // ★ 2.54.22：点对点/广播的「外放档」（手机也外放）同样必须走投屏采集：不再经过
        //   REMOTE_SUBMIX + 监听音轨回放（K90 上这条回路会拖慢/回采采音流，导致电脑端卡顿）。
        // ★ 2026-12-29：域内激活/出声都优先无线调试，不再有「域内出声强制投屏」分支。
        final boolean sendPlayback = (kind == CAP_PROMPT_SEND || kind == CAP_PROMPT_BROADCAST)
                && engine != null && (engine.sendWouldPlayOutLoud() || pendingSwitchToExternal);
        final boolean playbackProj = sendPlayback;
        String body;
        if (pendingSwitchToExternal) {
            body = "当前正在「静音档」送声（手机不响，走无线调试 shell 采音）。\n\n"
                    + "切到外放档（手机也播放本机声音）需要系统投屏授权采集（只传声音、不传画面）："
                    + "这样媒体输出不会被改道，手机正常外放、音量键调的就是本机真实音量。\n\n"
                    + "Android 会弹一次「录制或投放」窗口（授权时选「共享整个屏幕」）；App 存活期间只需授权一次。\n"
                    + "不想授权就点「取消」：保持静音档继续送声，不会中断。";
        } else if (sendPlayback) {
            body = "当前「送声音」是外放档（手机也会播放本机声音）。\n\n"
                    + "外放档要让手机按正常通路外放，同时把同一份声音送给对方，所以采本机声音要用系统投屏授权"
                    + "（只传声音、不传画面）：不再经过会把媒体改道、再用监听音轨回放的无线调试方式 —— "
                    + "那会拖慢或回采采音流，导致送出去的声音卡顿、音质断崖下降。\n\n"
                    + "Android 会弹一次「录制或投放」窗口（授权时选「共享整个屏幕」）；App 存活期间只需授权一次。\n"
                    + "只想静默送声、不需要手机外放时，切到「静音档」即可继续走无线调试免弹窗采音。";
        } else if (btBlocks) {
            body = "检测到蓝牙音频输出：这种路由下无线调试助手采不到蓝牙声音（会全是静音）。\n\n"
                    + "请点「继续」用系统屏幕共享/投屏授权采集（授权时选「共享整个屏幕」；只传声音，不传画面），"
                    + "或者断开蓝牙后再进域使用无线调试免弹窗采音。";
        } else if (paired) {
            body = "已配对无线调试，但当前连不上本机的无线调试服务（Android 17 以前系统会自动关闭「无线调试」）。\n\n"
                    + "域内采音会自动改用系统共享屏幕授权兜底；也可以在这里手动选择：\n"
                    + "· 重试无线调试：不弹任何系统窗，由无线调试助手直接采音。\n"
                    + "· 继续：Android 会弹一次「录制或投放」窗口（它写着共享屏幕，其实只传声音）。\n\n"
                    + "只采集手机正在播放的声音（音乐/视频/游戏），不包括屏幕画面，也不采麦克风。";
        } else {
            body = "只采集手机正在播放的声音（音乐/视频/游戏），不包括屏幕画面，也不采麦克风。\n\n"
                    + "· 配对无线调试（推荐）：配对一次，以后直接开始，App 重启也不用再授权（NectarLink 同款方案）。\n"
                    + "· 继续：Android 会弹一次「录制或投放」窗口 —— 它写着共享屏幕，其实只传声音；App 存活期间只需授权一次。";
        }
        TextView msg = text(body, 12f, DIM, false);
        msg.setLineSpacing(dp(3), 1f);
        box.addView(msg, margins(MATCH, WRAP, 0, dpi(8), 0, dpi(12)));

        if (!playbackProj && paired && !btBlocks) {
            TextView retry = chip("重试无线调试（免弹窗）");
            styleChip(retry, true, retry.getText().toString());
            retry.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    acted[0] = true;
                    d.dismiss();
                    ElevatedAdb.clearUnavailable();
                    zoneProjAsked = false;
                    zoneAutoProjTried = false;
                    resumeCaptureAfterElevated(kind, peer);
                }
            });
            box.addView(retry, margins(MATCH, dpi(46), 0, 0, 0, dpi(8)));
        } else if (!playbackProj && !btBlocks) {
            TextView pair = chip("配对无线调试（一次，以后免弹窗）");
            styleChip(pair, true, pair.getText().toString());
            pair.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    acted[0] = true;
                    d.dismiss();
                    if (kind == CAP_PROMPT_SEND) {
                        pendingSend = peer;   // 配对完成回到本页后自动继续送声
                        pendingSendAfterPair = true;
                    }
                    zoneProjAsked = false;
                    zoneAutoProjTried = false;
                    startElevatedPairingFlow();
                }
            });
            box.addView(pair, margins(MATCH, dpi(46), 0, 0, 0, dpi(8)));
        }

        TextView sys = chip("继续（系统会弹一次屏幕共享授权）");
        sys.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                acted[0] = true;
                d.dismiss();
                proceedWithSystemProjection(kind, peer);
            }
        });
        box.addView(sys, margins(MATCH, dpi(46), 0, 0, 0, dpi(8)));

        TextView cancel = chip("取消");
        cancel.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                acted[0] = true;
                d.dismiss();
                pendingSwitchToExternal = false;
                if (kind == CAP_PROMPT_SEND || kind == CAP_PROMPT_BROADCAST) {
                    if (kind == CAP_PROMPT_SEND) {
                        pendingSend = null;
                        pendingSendAfterPair = false;
                    }
                    engine.cancelPendingSend("已取消");
                }
            }
        });
        box.addView(cancel, margins(MATCH, dpi(46), 0, 0, 0, 0));

        d.setOnDismissListener(new android.content.DialogInterface.OnDismissListener() {
            @Override
            public void onDismiss(android.content.DialogInterface dialog) {
                capturePromptShowing = false;
                if (!acted[0] && (kind == CAP_PROMPT_SEND || kind == CAP_PROMPT_BROADCAST)) {
                    // 按返回键/点遮罩关掉确认框 ≠ 选择配对：清掉待办，避免之后冷却过期自动开始送声。
                    pendingSwitchToExternal = false;
                    if (kind == CAP_PROMPT_SEND) {
                        pendingSend = null;
                        pendingSendAfterPair = false;
                    }
                    engine.cancelPendingSend("已取消");
                }
            }
        });
        showModernDialog(d, box, 480f);
    }

    /** 用户在应用内确认框里选了「继续」：走原来的系统投屏授权（弹一次）。 */
    private void proceedWithSystemProjection(final int kind, final Discovery.Peer peer) {
        if (kind == CAP_PROMPT_ZONE) {
            zoneProjAsked = true;
            if (!requestProjection()) {
                toast("这台设备没有投屏服务，采不了设备媒体声；可在应用内配对无线调试（免弹窗）");
                return;
            }
            toast("请在系统窗口点「允许」。（域内激活/出声都优先走无线调试；无线调试不通时会自动改用系统共享屏幕授权）");
            return;
        }
        if (kind == CAP_PROMPT_SEND) {
            pendingSend = peer;
            pendingSendAfterPair = false;
            boolean switchExternal = pendingSwitchToExternal;
            pendingSwitchToExternal = false;
            if (peer != null) {
                if (switchExternal) {
                    engine.requestSendWithPlayback(peer, 1);   // 授权回来切到外放档
                } else {
                    engine.requestSendWithPlayback(peer);      // 授权回来之后还知道要送给谁
                }
            }
            if (!requestProjection()) {
                pendingSend = null;
                engine.cancelPendingSend("这台设备没有投屏服务，送不了本机声音");
                toast(switchExternal
                        ? "这台设备没有投屏服务，切不了外放档；保持静音档继续送声"
                        : "这台设备没有投屏服务，送不了本机声音；可以改用麦克风或静音档");
            } else if (engine != null && (engine.sendWouldPlayOutLoud() || switchExternal)) {
                toast("请在系统窗口点「允许」（外放档用系统投屏授权采集，手机正常外放，不再走监听音轨回路）");
            }
            return;
        }
        if (kind == CAP_PROMPT_BROADCAST) {
            engine.requestBroadcastWithPlayback();         // ★ 2.54.22：授权回来自动打开广播
            if (!requestProjection()) {
                engine.cancelPendingSend("这台设备没有投屏服务，广播不了本机声音");
                toast("这台设备没有投屏服务，广播不了本机声音；可以改用麦克风或静音档");
                return;
            }
            toast("请在系统窗口点「允许」（外放档用系统投屏授权采集，手机正常外放，不再走监听音轨回路）");
            return;
        }
        // CAP_PROMPT_SOURCE
        if (!requestProjection()) {
            engine.applySourceState(SourcePolicy.SRC_OFF, "这台设备没有投屏服务");
            toast("这台设备没有投屏服务，采不了本机声音；可以改用麦克风");
        } else {
            toast("请在系统窗口里点「允许」。系统声音只需授权一次，App 存活期间不再重复弹窗；"
                    + "重启 App 或系统收回授权后才需再点一次");
        }
    }

    /** 用户点了「重试无线调试」：立刻清掉失败冷却，重新走 Elevated（不弹系统窗）。 */
    private void resumeCaptureAfterElevated(final int kind, final Discovery.Peer peer) {
        if (kind == CAP_PROMPT_SEND && peer != null) {
            startSendFlow(peer);
            return;
        }
        toast("正在重试无线调试免弹窗采音（请确认系统设置里的「无线调试」已打开）");
        if (engine != null) {
            engine.retrySenderNow();
        }
        refreshNow();
    }

    /**
     * 用户点了音源按钮。
     *
     * <p>★ 2026-10-19 用户第 4 条：<b>真正的 toggle</b> ——
     * 「点击未激活按键即为激活，再次点击即为关闭」。新状态由纯策略
     * {@link SourcePolicy#toggle} 算出来（当前真实状态 → 点这颗之后的状态），
     * 所以"点在已亮的那颗 = 关闭"这件事和线上跑的是同一段逻辑（离线探针逐条钉住）。
     *
     * <p>同一时刻只能采一路（采集端只有一份 AudioRecord）：点麦克风时"本机声音"那颗会自动灭，
     * 界面在状态行里写明原因（见 Engine.sourceStateText）。
     */
    private void onSourceClick(int kind) {
        int current = engine.sourceState();
        int next = SourcePolicy.toggle(current, kind);
        if (next == SourcePolicy.SRC_PLAYBACK && !engine.playbackSupported()) {
            toast("你的安卓版本不支持采集本机声音（要 Android 10 及以上），只能用麦克风");
            return;
        }
        engine.applySourceState(next, "");
        if (next == SourcePolicy.SRC_PLAYBACK && !engine.hasProjection()
                && (engine.needsProjectionForPlayback() || !ElevatedAdb.canUseElevatedForRoute(this))) {
            // ★ 2.75：先弹应用内确认框（已配对→重试无线调试；未配对→配对一次免弹窗 / 继续系统授权）。
            showCapturePrompt(CAP_PROMPT_SOURCE, null);
        } else if (next == SourcePolicy.SRC_OFF) {
            toast("已关闭「" + AudioSend.sourceShortName(kind) + "」采集");
        } else {
            toast("已打开「" + AudioSend.sourceShortName(kind) + "」采集；点任意一台的「送声音」开始送");
        }
        refreshNow();
    }

    // ────────────────────────────── 诊断 ──────────────────────────────

    /**
     * ★ 「🚀 快速上手」对话框：把"该点哪里"写成 30 秒能读完的步骤。
     *
     * <p>为什么要有它：用户的评价标准是"打开就知道点哪里"。三档切换之后，
     * 简洁档把长说明收起来了，所以必须有一个**三档都进得来**的地方把这些话说清楚。
     */
    private void showQuickStartDialog() {
        final Dialog d = new Dialog(this);
        d.requestWindowFeature(Window.FEATURE_NO_TITLE);

        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setBackground(roundRect(Palette.dialogBg(), dp(18), LINE, Math.max(1, dpi(1))));
        int pad = dpi(16);
        box.setPadding(pad, pad, pad, pad);

        box.addView(text("🚀 快速上手（30 秒）", 16f, FG, true));

        TextView body = text(
                "① 手机和电脑 / 另一台手机连同一个 Wi-Fi，打开 App —— 设备会自己出现，不用配对、不用扫码。\n"
                + "② 想听电脑正在放的声音：电脑上开「广播我的声音」→ 手机上点「📻 听广播」。\n"
                + "③ 想让别的设备听我这台的声音：点「📢 广播我的声音」（所有人都听，逐个单播、不盲发），"
                + "或者点某一台的「🔊 送声音」（只送它）。\n"
                + "④ 送出去的是手机正在放的音乐/视频/游戏（第一次会让你授权一次）；"
                + "换成「🎤 麦克风」就是对讲。\n"
                + "⑤ 没声音时点「🩺 诊断」，把整段复制出来发给对方 —— 报告里写明了是哪一端没在发。\n"
                + "⑥ 音量滑杆只管「我们这一层」（不改你的系统音量）；系统音量单独一行只显示。\n"
                + "⑦ 顶部三档：简洁（只留操作）/ 详细（带完整信息）/ 监控（只读实时数字）。",
                12f, FG, false);
        body.setLineSpacing(dp(5), 1f);
        ScrollView sv = new ScrollView(this);
        sv.addView(body, new ViewGroup.LayoutParams(MATCH, WRAP));
        int bodyH = Math.max(dpi(200),
                (int) (getResources().getDisplayMetrics().heightPixels * 0.46f));
        box.addView(sv, margins(MATCH, bodyH, 0, dpi(10), 0, dpi(12)));

        TextView ok = chip("知道了");
        ok.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                d.dismiss();
            }
        });
        box.addView(ok, margins(MATCH, dpi(46), 0, 0, 0, 0));

        showModernDialog(d, box, 480f);
    }

    /**
     * ★ 「✏️ 改本机名称」对话框。
     *
     * <p>用户原话：「本机id最好支持自己编辑，不排除多人用同型号设备」。
     * 这里改的只是<b>名字</b>（别人列表里看到的那个）；节点 ID 是身份，不在界面上暴露、也不允许改
     * —— 改重复了电脑端就分不清谁是谁，路由表也会指向不清。
     */
    private void showRenameDialog() {
        final Dialog d = new Dialog(this);
        d.requestWindowFeature(Window.FEATURE_NO_TITLE);

        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setBackground(roundRect(Palette.dialogBg(), dp(18), LINE, Math.max(1, dpi(1))));
        int pad = dpi(16);
        box.setPadding(pad, pad, pad, pad);

        box.addView(text("✏️ 改本机名称", 16f, FG, true));
        TextView hint = text("别人在设备列表里看到的就是这个名字（下一个信标 2 秒内带出去）。\n"
                + "两台同型号手机默认名已经用后缀区分（例如 M332BF-7f3a），想改成「小红的手机」这种更好认的，在这里改。\n"
                + "改完会记住，重启还在。（节点 ID 是身份，不在这里改 —— 改重了别人就分不清了。）",
                11.5f, DIM, false);
        hint.setLineSpacing(dp(3), 1f);
        box.addView(hint, margins(MATCH, WRAP, 0, dpi(8), 0, dpi(10)));

        final EditText et = inputBox("例如：小红的手机", InputType.TYPE_CLASS_TEXT);
        et.setText(engine.localName());
        et.setSelection(et.getText().length());
        box.addView(et, margins(MATCH, dpi(46), 0, 0, 0, dpi(12)));

        LinearLayout btns = new LinearLayout(this);
        btns.setOrientation(LinearLayout.HORIZONTAL);

        TextView save = chip("保存");
        save.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                String name = et.getText() == null ? "" : et.getText().toString().trim();
                if (name.isEmpty()) {
                    toast("名字不能是空的（保持原名字就行）");
                    return;
                }
                engine.setLocalName(name);
                toast("已改名为：" + engine.localName());
                d.dismiss();
                refreshNow();
            }
        });
        LinearLayout.LayoutParams slp = margins(0, dpi(46), 0, 0, dpi(8), 0);
        slp.weight = 1f;
        btns.addView(save, slp);

        TextView cancel = chip("取消");
        cancel.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                d.dismiss();
            }
        });
        LinearLayout.LayoutParams clp = margins(0, dpi(46), 0, 0, 0, 0);
        clp.weight = 1f;
        btns.addView(cancel, clp);
        box.addView(btns);

        showModernDialog(d, box, 480f, true);
    }

    /**
     * 「🩺 诊断」对话框：上半部分是可滚动、可长按选中的报告全文，下面是「复制」。
     *
     * <p><b>为什么不用 AlertDialog</b>：这个工程零依赖、主题是深色的，
     * 系统 AlertDialog 的亮色底板和整套视觉不搭，还得为它单独调主题；自己搭一个
     * {@link Dialog} 反而代码更少、圆角和配色都能直接复用页面那套 tools。
     *
     * <p><b>为什么自动刷新</b>：这报告是给"现场盯着数字变化"用的（对方还在不在发、
     * 丢包涨不涨），一打开就定格的快照没什么用。所以每 1.5 秒重算一次；
     * 用户点一下正文（想手动选中一段）就停掉自动刷新，免得把选区刷没。
     */
    /** ★ 2.96：打开「诊断」页（原弹窗改为主界面内独立页面；可复制、刷新、返回）。 */
    private void openDiagnosisPage() {
        if (activePage != 7) {
            diagnosisReturnPage = activePage;
        }
        rebuildDiagnosisPage();
        selectPage(7);
    }

    private void rebuildDiagnosisPage() {
        if (pageDiagnosis == null) {
            return;
        }
        pageDiagnosis.removeAllViews();
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.addView(text("🩺 诊断报告", 18f, FG, true));
        TextView hint = text("整段可以长按选中；点「复制」一键拷走，点「刷新」重新生成当前状态。", 11.5f, DIM, false);
        hint.setLineSpacing(dp(3), 1f);
        box.addView(hint, margins(MATCH, WRAP, 0, dpi(6), 0, dpi(10)));

        final TextView body = text("", 11f, FG, false);
        body.setTypeface(Typeface.MONOSPACE);
        body.setTextIsSelectable(true);
        body.setLineSpacing(dp(3), 1f);
        String report;
        try {
            report = Diagnosis.build(this);
        } catch (Throwable t) {
            report = "生成诊断报告失败：" + t;
        }
        body.setText(report);
        box.addView(body, margins(MATCH, WRAP, 0, 0, 0, dpi(8)));

        LinearLayout btns = new LinearLayout(this);
        btns.setOrientation(LinearLayout.HORIZONTAL);
        TextView copy = chip("📋 复制");
        copy.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                copyToClipboard("乐桥AUDIO MIXING 诊断报告", body.getText().toString());
            }
        });
        LinearLayout.LayoutParams clp = margins(0, dpi(46), 0, dpi(12), dpi(6), 0);
        clp.weight = 1f;
        btns.addView(copy, clp);
        TextView again = chip("⟳ 刷新");
        again.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                rebuildDiagnosisPage();
            }
        });
        LinearLayout.LayoutParams alp = margins(0, dpi(46), 0, dpi(12), 0, 0);
        alp.weight = 1f;
        btns.addView(again, alp);
        box.addView(btns);

        TextView back = chip("返回");
        back.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                selectPage(diagnosisReturnPage);
            }
        });
        box.addView(back, margins(MATCH, dpi(44), 0, dpi(6), 0, 0));
        pageDiagnosis.addView(box);
    }

    /** 复制到剪贴板并提示。任何异常都只提示、不崩（某些 ROM 在受限状态下会抛）。 */
    private void copyToClipboard(String label, String value) {
        try {
            ClipboardManager cm = (ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
            if (cm == null) {
                toast("这台设备没有剪贴板服务");
                return;
            }
            cm.setPrimaryClip(ClipData.newPlainText(label, value == null ? "" : value));
            toast("已复制");
        } catch (Throwable t) {
            toast("复制失败：" + t);
        }
    }

    private void askNotificationPermission() {
        // 安卓 13（TIRAMISU）起通知也要运行时授权；12 及以下不用问。
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) {
            return;
        }
        if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, REQ_NOTIF);
        }
    }

    /**
     * ★ 2.31.5：请求「附近的设备」。
     *
     * <p>Android 13+ 的 NEARBY_WIFI_DEVICES 本身是 Wi-Fi 相关权限；Android 16 的
     * 「本地网络保护」试验开关也把授予它当作放行 UDP/组播的条件，Android 17 起更是
     * 并进了 ACCESS_LOCAL_NETWORK 同一权限组。我们只做局域网发现，问这一句是合理的；
     * 用户拒绝也不拦着用，只是发现可能被系统拦掉（设置里有状态和再次授权入口）。
     */
    private void askNearbyPermission() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) {
            return;
        }
        try {
            if (checkSelfPermission(Manifest.permission.NEARBY_WIFI_DEVICES)
                    != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(new String[]{Manifest.permission.NEARBY_WIFI_DEVICES}, REQ_NEARBY);
            }
        } catch (Throwable t) {
            Log.w("AM-Main", "请求「附近的设备」权限失败", t);
        }
    }

    private boolean nearbyGranted() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) {
            return true;
        }
        try {
            return checkSelfPermission(Manifest.permission.NEARBY_WIFI_DEVICES)
                    == PackageManager.PERMISSION_GRANTED;
        } catch (Throwable t) {
            return false;
        }
    }

    // ────────────────────────────── ★ 2.94：连接指定 WiFi 的自动化定位权限 ──────────────────────────────

    /** Android 8.1+ 读取 SSID 需要定位权限（精确或粗略均可）；没有它系统只返回 &lt;unknown ssid&gt;。 */
    private boolean wifiLocationGranted() {
        try {
            return checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)
                    == PackageManager.PERMISSION_GRANTED
                    || checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION)
                    == PackageManager.PERMISSION_GRANTED;
        } catch (Throwable t) {
            return false;
        }
    }

    /** 系统定位服务总开关是否打开（Android 10+ 即使有权限，定位关闭时 SSID 也会被隐藏）。 */
    private boolean locationServiceEnabled() {
        try {
            android.location.LocationManager lm = (android.location.LocationManager)
                    getSystemService(LOCATION_SERVICE);
            if (lm == null) {
                return true;
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                return lm.isLocationEnabled();
            }
            return lm.isProviderEnabled(android.location.LocationManager.GPS_PROVIDER)
                    || lm.isProviderEnabled(android.location.LocationManager.NETWORK_PROVIDER);
        } catch (Throwable t) {
            return true;
        }
    }

    /** 请求定位权限（Android 12+ 必须同时请求精确+粗略，否则系统会忽略本次请求）。 */
    private void askWifiLocationPermission() {
        if (wifiLocationGranted()) {
            return;
        }
        try {
            requestPermissions(new String[]{Manifest.permission.ACCESS_FINE_LOCATION,
                    Manifest.permission.ACCESS_COARSE_LOCATION}, REQ_WIFI_LOCATION);
        } catch (Throwable t) {
            Log.w("AM-Main", "请求定位权限失败", t);
        }
    }

    private void openLocationSettings() {
        try {
            startActivity(new Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS));
        } catch (Throwable t) {
            toast("打不开系统定位设置，请手动到系统设置里打开「位置信息」");
        }
    }

    /** ★ 2.54.37：只在有「指定 WiFi 名称」的启用规则且读不到 WiFi 名称时提醒；绝不主动请求权限。 */
    private void hintWifiLocationIfNeeded() {
        if (engine == null || !engine.wifiAutomationNeedsLocation()) {
            return;
        }
        toast("指定 WiFi 自动化无法生效：缺少定位权限或系统定位未开启，读不到 WiFi 名称；请点顶部「权限」查看并授权");
    }

    private void toast(String s) {
        Toast.makeText(this, s, Toast.LENGTH_SHORT).show();
    }

    // ────────────────────────────── 界面搭建 ──────────────────────────────

    private View buildUi() {
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(BG);
        // ★ 2.68：不用 fillViewport（它会把内容根节点强行拉成一屏高，平板多列网格的最后一行卡片
        //   因 height=MATCH 会被拉成整屏高的空白大卡片）；改用 minHeight 兜底背景渐变。
        scroll.setFillViewport(false);
        scroll.setVerticalScrollBarEnabled(false);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackground(new PageBg());
        root.setMinimumHeight(getResources().getDisplayMetrics().heightPixels);
        int pad = dpi(18);
        root.setPadding(pad, dpi(20), pad, dpi(28));
        scroll.addView(root, new ViewGroup.LayoutParams(MATCH, WRAP));

        root.addView(buildHeader());
        // ★ 2026-12-19：收到高版本手机/电脑传来的新版安装包时，在顶部显眼提示，由用户手动确认安装。
        updateBanner = text("", 12.5f, WARN, true);
        updateBanner.setPadding(dpi(12), dpi(10), dpi(12), dpi(10));
        updateBanner.setBackground(roundRect(CARD_BG, dp(12), WARN, Math.max(1, dpi(1))));
        updateBanner.setVisibility(View.GONE);
        updateBanner.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                Updater.Status st = engine.updateStatus();
                if (st != null && st.available) {
                    showUpdateDialog();
                }
            }
        });
        root.addView(updateBanner, margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        // ★ 2.58：按用户要求改成 3×3 功能矩阵：
        //   第一行 诊断 / 报官 / 设置；第二行 点对点 / 私域 / 广播；第三行 简洁 / 详细 / 声源。
        // ★ 2.67：平板不再用三排大按钮 —— 竖屏 2 排、横屏 1 排，由 fillFunctionMatrix() 按屏幕形态生成。
        matrixBox = new LinearLayout(this);
        matrixBox.setOrientation(LinearLayout.VERTICAL);
        root.addView(matrixBox, margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        fillFunctionMatrix();
        // ★ 2026-12-20：收到私域邀请 / 待审批申请时的顶部提示条（点击进入私域分区处理）。
        zonePromptBanner = text("", 12f, FG, true);
        zonePromptBanner.setPadding(dpi(12), dpi(10), dpi(12), dpi(10));
        zonePromptBanner.setBackground(roundRect(CARD_BG, dp(12), ACC, Math.max(1, dpi(1))));
        zonePromptBanner.setVisibility(View.GONE);
        zonePromptBanner.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                selectPage(1);
            }
        });
        root.addView(zonePromptBanner, margins(MATCH, WRAP, 0, dpi(8), 0, 0));

        pageMain = new LinearLayout(this);
        pageMain.setOrientation(LinearLayout.VERTICAL);
        zoneBlockNote = text("域开启中：点对点、听广播与广播我的声音已关闭；关闭域后也保持关闭，需手动重新开启。",
                11.5f, WARN, true);
        zoneBlockNote.setVisibility(View.GONE);
        pageMain.addView(zoneBlockNote, margins(MATCH, WRAP, 0, dpi(8), 0, 0));
        pageMain.addView(buildMainCard());
        listBox = new LinearLayout(this);
        listBox.setOrientation(LinearLayout.VERTICAL);
        pageMain.addView(listBox, margins(MATCH, WRAP, 0, dpi(4), 0, 0));
        monitorCard = buildMonitorCard();
        pageMain.addView(monitorCard);
        hintCard = buildHintCard();
        pageMain.addView(hintCard);
        root.addView(pageMain, margins(MATCH, WRAP, 0, dpi(10), 0, 0));

        pageZone = new LinearLayout(this);
        pageZone.setOrientation(LinearLayout.VERTICAL);
        pageZone.addView(buildZoneCard());
        root.addView(pageZone, margins(MATCH, WRAP, 0, dpi(10), 0, 0));

        pageBroadcast = new LinearLayout(this);
        pageBroadcast.setOrientation(LinearLayout.VERTICAL);
        channelCard = buildChannelCard();
        pageBroadcast.addView(channelCard);
        root.addView(pageBroadcast, margins(MATCH, WRAP, 0, dpi(10), 0, 0));

        // ★ 2.95：设置改为主界面内的页面（不再用弹窗）；新增「权限」页（原「简洁」按键位置）。
        pageSettings = buildSettingsPage();
        root.addView(pageSettings, margins(MATCH, WRAP, 0, dpi(10), 0, 0));

        pagePermissions = new LinearLayout(this);
        pagePermissions.setOrientation(LinearLayout.VERTICAL);
        root.addView(pagePermissions, margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        if (activePage == 4) {
            rebuildPermissionsPage();
        }

        // ★ 2.96：自动化 / 报官 / 诊断改为主界面内页面（不再弹窗）。
        pageAutomation = new LinearLayout(this);
        pageAutomation.setOrientation(LinearLayout.VERTICAL);
        root.addView(pageAutomation, margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        if (activePage == 5) {
            rebuildAutomationPage();
        }
        pageReport = new LinearLayout(this);
        pageReport.setOrientation(LinearLayout.VERTICAL);
        root.addView(pageReport, margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        if (activePage == 6) {
            rebuildReportPage();
        }
        pageDiagnosis = new LinearLayout(this);
        pageDiagnosis.setOrientation(LinearLayout.VERTICAL);
        root.addView(pageDiagnosis, margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        if (activePage == 7) {
            rebuildDiagnosisPage();
        }

        applyMode();
        selectPage(activePage);
        return scroll;
    }

    /**
     * ★ 2.31.4（用户图1）：把原来散在两个卡片里的 8 个按键合成<b>一张大卡片</b>，
     * 再加上第 9 个「⚙ 设置」，右上角还有一个「缩放」键。
     *
     * <p>用户原话：「绿框内 8 个按键保留合成一个大卡片并添加一个设置按键。把你觉得应该
     * 属于设置的东西都放进去。并添加一个缩放按键，允许这 9 个按键构成的卡片可以变成
     * 一条可展开的横线。」
     *
     * <p>结构：卡片头（模式 + 音源 + 收听/广播状态摘要 + ▾收起/▸展开）常驻；
     * {@link #controlBody} 里是 9 个按键，收起时整块隐藏，只剩卡片头那一条横线。
     * 音质、链路偏好、端口、静音档说明、快速上手、改名、版本号全部收进「⚙ 设置」。
     *
     * <p>音量滑杆并没有消失：每台设备卡片里本来就有一对自己的「收 / 送」滑杆（见
     * {@link #gainRow}），那才是用户真正在调的东西 —— 全局那一根是重复的，所以拿掉。
     */
    private View buildMainCard() {
        // ★ 2.58：旧的 9 键控制卡已经由顶部 3×3 功能矩阵取代；
        //   这里只留一行状态摘要 + 详细档的音源状态/本机信息，不再重复放按钮。
        LinearLayout card = card();
        controlSummary = text("", 12f, DIM, false);
        card.addView(controlSummary, margins(MATCH, WRAP, 0, 0, 0, dpi(2)));
        controlCollapsed = false;

        // ── 音源的实时状态（"现在实际送的是哪一个" + 静音提醒 + 限制说明）：只有详细档露 ──
        sourceInfoWrap = new LinearLayout(this);
        sourceInfoWrap.setOrientation(LinearLayout.VERTICAL);
        sourceNow = text("", 12f, FG, false);
        sourceNow.setLineSpacing(dp(3), 1f);
        sourceInfoWrap.addView(sourceNow, margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        sourceWarn = text("", 11.5f, WARN, false);
        sourceWarn.setLineSpacing(dp(3), 1f);
        sourceWarn.setVisibility(View.GONE);
        sourceInfoWrap.addView(sourceWarn, margins(MATCH, WRAP, 0, dpi(8), 0, 0));
        TextView limit = text("🔊 本机声音 = 手机上正在放的音乐/视频/游戏（第一次要授权一次，之后一直用；"
                + "安卓 10 以下没有这个能力，只能用麦克风）。\n"
                + "注意：DRM 保护的内容（部分音乐/影视 App）和主动禁止被采集的 App 采不到，会是静音；"
                + "少数厂商 ROM 也阉割了这个接口。\n"
                + "🎤 麦克风 = 对讲：说给对面听。两种都走同一条音频链路，音质一样。", 11.5f, DIM, false);
        limit.setLineSpacing(dp(3), 1f);
        sourceInfoWrap.addView(limit, margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        card.addView(sourceInfoWrap);

        // ── 详细档的本机信息 ──
        detailWrap = new LinearLayout(this);
        detailWrap.setOrientation(LinearLayout.VERTICAL);
        card.addView(detailWrap);

        kv("本机名称", "name");
        kv("本机 IP", "ip");
        kv("音频端口", "port");
        kv("发现端口", "disc_port");
        kv("已发现", "found");
        kv("已连接", "conn");
        kv("实际收到", "streams");
        kv("音量分层", "volume");
        kv("收端统计", "recv");
        kv("发端统计", "send");
        kv("对端回话", "peers");
        kv("发现统计", "disc");
        kv("广播接收", "broadcast");
        kv("音质档位", "quality");
        kv("音量乘数", "volmode");
        return card;
    }

    /**
     * ★ 2026-11-08（用户方案）：静音档乘数策略 —— 只读展示。
     *
     * <p>外放档永远乘当前系统媒体音量，与本项无关。静音档为了不让手机外放，
     * 会把 {@code STREAM_MUSIC} 压到 0；但那个值只当作「你要多大」来用，
     * 电脑那头仍按手机当前音量跟随（2.42.3 起固定 last_nonzero）。
     *
     * <p>★ v2.33（Q2）：这里改成**只读**。电脑面板「设置 → 静音档音量乘数」是唯一可写入口
     * （Engine.handleSilentPolicy 会 persist=true 下发并落盘）；手机这边原来那两个 chip 是
     * 第二个真源，谁后写谁生效，用户无法判断以谁为准。只读仍保留当前值与限制说明 ——
     * 那是排障时要看的证据，不能删。
     */
    private View buildVolumePolicySettings() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);

        box.addView(text("静音档音量（只影响第 2 档；外放档永远乘系统媒体音量）", 11.5f, DIM, false));

        final TextView status = text(engine.volumeModeText(), 11.5f, DIM, false);
        status.setLineSpacing(dp(2), 1f);
        box.addView(status, margins(MATCH, WRAP, 0, dpi(4), 0, dpi(6)));
        box.addView(text("静音档下：手机用 mute 保持不响；App / 音量键调多少，"
                + "电脑那头就跟随多少。", 11.5f, DIM, false),
                margins(MATCH, WRAP, 0, 0, 0, dpi(6)));

        TextView limits = text("说明：静音档不再把系统媒体音量清零（清零会把 App 滑杆的位置"
                + "一起抹掉）；诊断里的 sys_q14 是实时音量索引。", 11.5f, DIM, false);
        limits.setLineSpacing(dp(2), 1f);
        box.addView(limits, margins(MATCH, WRAP, 0, dpi(8), 0, 0));

        return box;
    }

    /** 「详细」档里的端口设置：发现/音频两个输入框 + 保存。 */
    private View buildPortSettings() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);

        TextView title = text("发现端口设置（手机/电脑必须一致；保存后自动重启发现服务）", 11.5f, DIM, false);
        title.setLineSpacing(dp(2), 1f);
        box.addView(title);

        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);

        EditText disc = inputBox("发现端口 17830", InputType.TYPE_CLASS_NUMBER);
        disc.setText(String.valueOf(engine.configuredDiscoveryPort()));
        row.addView(disc, new LinearLayout.LayoutParams(0, dpi(44), 1f));

        TextView save = chip("💾 保存端口");
        styleChip(save, true, "💾 保存端口");
        save.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                int d;
                try {
                    d = Integer.parseInt(disc.getText().toString().trim());
                } catch (Throwable t) {
                    toast("端口必须是数字");
                    return;
                }
                if (!engine.savePorts(d)) {
                    toast("端口不合法：范围 1024–65534");
                    return;
                }
                // ★ 2026-11-01 用户：「修改端口号后自动重启」。
                //   发现端口是启动时绑死的，保存后必须真的重绑；不再让用户手动重启 App。
                toast("已保存发现端口 " + d + "，正在自动重启…");
                restartDiscovery(d);
            }
        });
        LinearLayout.LayoutParams slp = new LinearLayout.LayoutParams(WRAP, dpi(44));
        slp.leftMargin = dpi(8);
        row.addView(save, slp);

        box.addView(row, margins(MATCH, WRAP, 0, dpi(6), 0, 0));
        TextView auto = text("音频端口：自动选择（信标里公布，电脑按它发过来），不需要手填。",
                10.5f, DIM, false);
        auto.setLineSpacing(dp(2), 1f);
        box.addView(auto, margins(MATCH, WRAP, 0, dpi(4), 0, 0));
        TextView hint = text("只有「发现端口」需要和电脑端一致；面板端口/音频端口由电脑自动选择，"
                + "手机通过发现信标读取。", 10.5f, DIM, false);
        hint.setLineSpacing(dp(2), 1f);
        box.addView(hint, margins(MATCH, WRAP, 0, dpi(4), 0, 0));
        return box;
    }

    // ══════════════════ ★ 2.31.4：「⚙ 设置」对话框（第 9 个按键） ══════════════════
    //
    // 用户原话：「把你觉得应该属于设置的东西都放进去」。这里收的是：
    //   音质档位 / 点对点链路偏好 + USB 网络共享入口 / 发现端口 / 静音档说明 /
    //   快速上手 / 改名 / 版本与节点 ID。
    // 这样主控卡只留 9 个按键，详细档也不再拖着一长串表单。

    /** ★ 2.95：打开「设置」页（不再用弹窗；主界面内独立页面，和域/广播同级切换）。 */
    private void openSettingsPage() {
        if (activePage != 3) {
            settingsReturnPage = activePage;
        }
        // ★ 2.102：每次打开设置都重建，悬浮窗权限/开关/透明度状态不会过期。
        rebuildSettingsPage();
        selectPage(3);
        refreshNow();
    }

    /** ★ 2.102：重建设置页内容（保留外层 pageSettings 容器与页面显隐状态）。 */
    private void rebuildSettingsPage() {
        if (pageSettings == null) {
            return;
        }
        LinearLayout fresh = buildSettingsPage();
        pageSettings.removeAllViews();
        while (fresh.getChildCount() > 0) {
            View child = fresh.getChildAt(0);
            ViewGroup.LayoutParams lp = child.getLayoutParams();
            fresh.removeViewAt(0);
            pageSettings.addView(child, lp);
        }
    }

    /** ★ 2.95：设置页正文（原设置弹窗的所有非权限设置内容）。 */
    private LinearLayout buildSettingsPage() {
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);

        // 现代页头（渐变小徽标 + 标题/副标题），与主界面视觉统一
        LinearLayout head = new LinearLayout(this);
        head.setOrientation(LinearLayout.HORIZONTAL);
        head.setGravity(Gravity.CENTER_VERTICAL);
        TextView logo = text("⚙", 18f, ON_TEXT, true);
        logo.setGravity(Gravity.CENTER);
        logo.setBackground(activeFill(dp(12), false, true));
        head.addView(logo, new LinearLayout.LayoutParams(dpi(40), dpi(40)));
        LinearLayout headCol = new LinearLayout(this);
        headCol.setOrientation(LinearLayout.VERTICAL);
        headCol.addView(text("设置", 18f, FG, true));
        headCol.addView(text("乐桥 AUDIO MIXING · 外观 / 连接 / 端口 / 其他", 10.5f, DIM, false),
                margins(MATCH, WRAP, 0, dpi(1), 0, 0));
        LinearLayout.LayoutParams hclp = margins(0, WRAP, dpi(10), 0, 0, 0);
        hclp.weight = 1f;
        head.addView(headCol, hclp);
        page.addView(head, margins(MATCH, WRAP, 0, 0, 0, dpi(12)));

        final Runnable leave = new Runnable() {
            @Override
            public void run() {
                selectPage(settingsReturnPage);
            }
        };
        // ★ 2026-12-14：语言与主题放在最上面 —— 用户换语言时不用先翻到底。
        page.addView(buildLookSettings(), margins(MATCH, WRAP, 0, 0, 0, 0));
        page.addView(buildQualitySettings(), margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        page.addView(buildLinkSettings(), margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        page.addView(buildDiscoverySettings(), margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        page.addView(buildPortSettings(), margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        page.addView(buildVolumePolicySettings(), margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        page.addView(buildAutomationTrustedSettings(), margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        page.addView(buildOverlaySettings(), margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        page.addView(buildQuickEntries(leave), margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        page.addView(buildAbout(leave), margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        // ★ 2.109：设置页底部完整长文《使用须知》（Android 端内容，随设置页滚动完整展示）。
        page.addView(buildUsageNoticeCard(), margins(MATCH, WRAP, 0, dpi(10), 0, 0));

        TextView ok = chip("完成");
        styleChip(ok, true, "完成");
        ok.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                selectPage(settingsReturnPage);
            }
        });
        page.addView(ok, margins(MATCH, dpi(46), 0, dpi(12), 0, 0));
        return page;
    }

    /**
     * ★ 2.65.1（照 Shizuku / NectarLink）：直接跳系统「无线调试」页，同时在通知栏放一个
     * 可回复的配对码输入框（RemoteInput）；用户在系统「使用配对码配对设备」弹窗拿到 6 位码后
     * 下拉通知栏直接输入即可，不用回 App 找输入框。
     */
    private void startElevatedPairingFlow() {
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, REQ_NOTIF);
            toast("配对码输入框显示在通知栏，请先允许通知，允许后再点一次");
            return;
        }
        ElevatedPairingNotification.showWaiting(this);
        toast("已把配对码输入框放到通知栏：在系统「无线调试」里点「使用配对码配对设备」，再下拉通知栏输入 6 位码");
        boolean opened = false;
        for (String action : new String[]{"android.settings.WIRELESS_DEBUGGING",
                android.provider.Settings.ACTION_APPLICATION_DEVELOPMENT_SETTINGS,
                android.provider.Settings.ACTION_WIRELESS_SETTINGS}) {
            try {
                Intent i = new Intent(action);
                i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                startActivity(i);
                opened = true;
                break;
            } catch (Throwable ignored) {
            }
        }
        if (!opened) {
            toast("打不开系统无线调试页，请手动到：设置 → 开发者选项 → 无线调试");
        }
    }

    /** 设置里每一块：独立圆角卡片 + 主题色小标题（★ 2.69 现代风格）。 */
    private LinearLayout settingsSection(String title) {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setBackground(roundRect(CARD_BG, dp(14), LINE, Math.max(1, dpi(1))));
        int p = dpi(12);
        box.setPadding(p, p, p, p);
        TextView t = text(title, 12f, ACC, true);
        box.addView(t, margins(MATCH, WRAP, 0, 0, 0, dpi(4)));
        return box;
    }

    /**
     * ★ 2026-12-14：语言（中/英/日/韩）与主题（亮暗 × 绿蓝紫橙）。
     * 改完直接 recreate()：颜色和文案在 onCreate 里统一算，重建一次就全局生效，
     * 比逐个控件改文字/颜色可靠 —— 不会出现"设置页变了、主界面还是旧语言"。
     */
    private View buildLookSettings() {
        LinearLayout box = settingsSection("语言与主题");

        box.addView(text("语言", 11.5f, DIM, false), margins(MATCH, WRAP, 0, dpi(4), 0, dpi(4)));
        LinearLayout langs = new LinearLayout(this);
        langs.setOrientation(LinearLayout.HORIZONTAL);
        final String[] codes = {"zh", "en", "ja", "ko"};
        for (int i = 0; i < codes.length; i++) {
            final String code = codes[i];
            langs.addView(lookChip(Loc.langName(code), code.equals(Loc.lang()), new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    if (!code.equals(Loc.lang())) {
                        Loc.setLang(MainActivity.this, code);
                        recreate();
                    }
                }
            }));
        }
        box.addView(langs);

        /* ★ 2.52.18 用户：「手机不是自定义，是连接了电脑之后直接跟随电脑」——
           手机不再自己选外观/主题色，连上电脑后自动套用电脑的亮暗 + 颜色（含自定义与渐变）。 */
        box.addView(text("外观与主题色", 11.5f, DIM, false), margins(MATCH, WRAP, 0, dpi(10), 0, dpi(4)));
        TextView follow = text(Palette.followText() + "\n在电脑面板改外观/主题色，手机连上后会自动跟着变。",
                12f, DIM, false);
        follow.setLineSpacing(dp(2), 1f);
        box.addView(follow, margins(MATCH, WRAP, 0, 0, 0, dpi(4)));
        return box;
    }

    /** 当前是否已加入系统电池优化白名单（后台常驻）。 */
    private boolean batteryUnrestrictedGranted() {
        try {
            PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
            return pm != null && pm.isIgnoringBatteryOptimizations(getPackageName());
        } catch (Throwable t) {
            return false;
        }
    }

    private void openBatteryWhitelist() {
        try {
            PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M && pm != null
                    && !pm.isIgnoringBatteryOptimizations(getPackageName())) {
                Intent i = new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS);
                i.setData(Uri.parse("package:" + getPackageName()));
                startActivity(i);
                return;
            }
        } catch (Throwable ignored) {
        }
        try {
            startActivity(new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS));
        } catch (Throwable t) {
            toast("打不开系统电池设置：" + t.getMessage());
        }
    }

    /** 设置里那一排等宽小按钮。 */
    private TextView lookChip(String label, boolean on, View.OnClickListener l) {
        TextView b = chip(label);
        styleChip(b, on, Loc.tr(label));
        b.setOnClickListener(l);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, dpi(38), 1f);
        lp.rightMargin = dpi(6);
        b.setLayoutParams(lp);
        return b;
    }

    /** 音质：手机只显示「自动跟随电脑」的结果，不再提供手动三档。 */
    private View buildQualitySettings() {
        LinearLayout box = settingsSection("音质");
        TextView desc = text("自动跟随电脑：电脑按 CPU、丢包、接收卡顿决定档位，"
                + "手机这边只显示当前结果，不需要手选。", 10.5f, DIM, false);
        desc.setLineSpacing(dp(2), 1f);
        box.addView(desc, margins(MATCH, WRAP, 0, dpi(4), 0, dpi(6)));
        qualityNow = text(engine.qualityStateText(), 11.5f, DIM, false);
        box.addView(qualityNow, margins(MATCH, WRAP, 0, dpi(6), 0, 0));
        return box;
    }

    /**
     * 点对点链路偏好 + USB 网络共享入口。
     *
     * <p>★ 用户实测反馈（2.31.3）：「只有『有线优先』的时候手机才能被电脑检测到，自动挡都不行」。
     * 2.31.4 起「自动」的排序已改成 USB &gt; 网线 &gt; Wi-Fi（和电脑端一致），
     * 这里把口径写清楚，并给出 USB 网络共享的开关入口与当前状态。
     */
    private View buildLinkSettings() {
        LinearLayout box = settingsSection("点对点链路");
        TextView desc = text("自动 = 有 USB 网络共享或网线就优先走有线，没插线才用 Wi-Fi。"
                + "两边（电脑 / 手机）要能互通，设备列表才会出现。", 10.5f, DIM, false);
        desc.setLineSpacing(dp(2), 1f);
        box.addView(desc, margins(MATCH, WRAP, 0, dpi(4), 0, dpi(6)));

        final String[] values = {"auto", "wired", "wireless"};
        final String[] labels = {"自动", "有线优先", "Wi-Fi 优先"};
        final TextView[] chips = new TextView[3];
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        for (int i = 0; i < values.length; i++) {
            final int idx = i;
            chips[i] = chip(labels[i]);
            chips[i].setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    engine.setLinkPreference(values[idx]);
                    for (int k = 0; k < values.length; k++) {
                        styleChip(chips[k], k == idx, labels[k]);
                    }
                    toast("链路偏好：已切到「" + labels[idx] + "」");
                    refreshNow();
                }
            });
            LinearLayout.LayoutParams lp = margins(0, dpi(40), i < values.length - 1 ? dpi(6) : 0, 0, 0, 0);
            lp.weight = 1f;
            row.addView(chips[i], lp);
            styleChip(chips[i], values[i].equals(engine.linkPreference()), labels[i]);
        }
        box.addView(row);

        linkNowText = text("当前：" + engine.linkPreferenceLabel(), 11.5f, DIM, false);
        box.addView(linkNowText, margins(MATCH, WRAP, 0, dpi(6), 0, 0));

        linkUsbText = text(usbTetherStatusText(), 11f, DIM, false);
        linkUsbText.setLineSpacing(dp(2), 1f);
        box.addView(linkUsbText, margins(MATCH, WRAP, 0, dpi(8), 0, 0));

        TextView open = chip("🔌 打开 USB 网络共享");
        open.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                openTetheringSettings();
            }
        });
        box.addView(open, margins(MATCH, dpi(40), 0, dpi(6), 0, 0));

        TextView note = text("普通 App 没有权限自己开关 USB 网络共享。插上线后可以在这里点一次；"
                + "也可以打开电脑端「设置 → 点对点链路 → USB 自动」——"
                + "电脑会用 adb 自动启动手机端并尝试打开共享（手机需先开启一次「USB 调试」，"
                + "和 spacedesk 的 USB 模式同理）。", 10.5f, DIM, false);
        note.setLineSpacing(dp(2), 1f);
        box.addView(note, margins(MATCH, WRAP, 0, dpi(6), 0, 0));
        return box;
    }

    /**
     * ★ 2.31.5：发现兜底 —— 路由器挡组播/广播时，手动填电脑 IP。
     *
     * <p>为什么这一块要放在「⚙ 设置」：用户实测"安卓端搜不到 Windows"时，
     * 常见原因是同一 Wi-Fi 下 AP 开了客户端隔离或丢了组播帧。自动那条路修不了路由器，
     * 但只要有电脑 IP，单播信标就能把两端拉起来。这里同时把发现自检摆出来，
     * 让"发了几份 / 收了几份"一眼可见。
     */
    private View buildDiscoverySettings() {
        LinearLayout box = settingsSection("发现（自动找不到设备时）");
        TextView desc = text("自动发现靠组播/广播；有的路由器开了客户端隔离，手机就会一直 0 台。"
                + "把电脑面板顶部那个局域网 IP 填在这里，App 每 2 秒直接给它单播一份信标。",
                10.5f, DIM, false);
        desc.setLineSpacing(dp(2), 1f);
        box.addView(desc, margins(MATCH, WRAP, 0, dpi(4), 0, dpi(6)));

        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);

        // ★ 2.31.6：不能用 TYPE_CLASS_PHONE —— 部分输入法的拨号键盘没有小数点，
        //   而这是"自动发现失败"时唯一的兜底入口，打不出 IP 等于没有兜底。
        final EditText host = inputBox("电脑 IP，例如 192.168.2.100",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        row.addView(host, new LinearLayout.LayoutParams(0, dpi(44), 1f));

        final TextView list = text("", 11.5f, DIM, false);
        list.setLineSpacing(dp(2), 1f);

        TextView add = chip("添加");
        styleChip(add, true, "添加");
        add.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                String added = engine.addManualPeer(host.getText() == null
                        ? "" : host.getText().toString());
                if (added.isEmpty()) {
                    toast("IP 格式不对，例如 192.168.2.100（可在电脑面板顶部看到）");
                    return;
                }
                host.setText("");
                toast("已添加电脑 " + added + "：每 2 秒给它单播一次信标");
                renderManualPeers(list);
            }
        });
        LinearLayout.LayoutParams alp = new LinearLayout.LayoutParams(WRAP, dpi(44));
        alp.leftMargin = dpi(8);
        row.addView(add, alp);
        box.addView(row, margins(MATCH, WRAP, 0, dpi(6), 0, 0));

        renderManualPeers(list);
        box.addView(list, margins(MATCH, WRAP, 0, dpi(6), 0, 0));

        TextView clear = chip("清空手动地址");
        clear.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                engine.clearManualPeers();
                renderManualPeers(list);
                toast("已清空手动添加的电脑地址");
            }
        });
        box.addView(clear, margins(MATCH, dpi(40), 0, dpi(6), 0, 0));

        // 发现自检（打开设置这一刻的快照；关掉再开就是最新值）
        TextView self = text(engine.discoverySummary(), 10.5f, DIM, false);
        self.setLineSpacing(dp(2), 1f);
        self.setTextIsSelectable(true);
        box.addView(self, margins(MATCH, WRAP, 0, dpi(8), 0, 0));
        // ★ 2.95：附近的设备/定位等权限统一在顶部「权限」页管理（设置里不再重复）。
        return box;
    }

    /** ★ 2.102：设置 → 悬浮窗监控（可选；默认关闭、点击穿透、透明度 30%~100%）。 */
    private View buildOverlaySettings() {
        LinearLayout box = settingsSection("悬浮窗监控（可选）");
        TextView desc = text("回桌面/切到后台且有活动链路时显示小浮窗：点对点只显示当前活动设备、"
                + "域显示每个成员（各自链路不同）、只听显示广播源、广播发送显示空心灰“无反馈”；"
                + "未测到/无反馈也是空心灰。默认点击完全穿透不挡操作；可在下面临时允许拖动调整位置"
                + "（靠近左/右/上/下四边自动吸附），并选择竖排或横排；贴边时会自动隐藏成小圆点边条"
                + "（无论是否开启点击穿透/拖动模式），每个设备一个圆点、用颜色区分当前连接情况；"
                + "触摸圆点边条附近（或鼠标/手写笔悬停）会弹出完整浮窗，片刻后自动收回。"
                + "锁屏/回前台/无活动链路自动隐藏。默认关闭，需要系统“显示在其他应用上层”特殊权限。", 11.5f, DIM, false);
        desc.setLineSpacing(dp(2), 1f);
        box.addView(desc, margins(MATCH, WRAP, 0, dpi(2), 0, dpi(6)));
        final boolean can = LinkOverlay.canDraw(this);
        if (!can) {
            TextView warn = text("尚未允许「显示在其他应用上层」：打开下面开关会跳到系统授权页，"
                    + "本应用不会自动弹窗请求。", 11f, WARN, false);
            warn.setLineSpacing(dp(2), 1f);
            box.addView(warn, margins(MATCH, WRAP, 0, 0, 0, dpi(6)));
        }
        // ★ 2.104：把当前真实状态写出来，避免“开了没看见”误以为没实现：
        // 需要 权限已允许 + 开关已开启 + 有活动链路 + 已切到后台 四个条件同时满足才会显示。
        int activeLinks = 0;
        try {
            if (engine != null) {
                activeLinks = engine.overlayItems().size();
            }
        } catch (Throwable ignored) {
        }
        String nowState = "当前：" + (can ? "权限已允许" : "权限未允许")
                + " · " + (LinkOverlay.enabled(this) ? "开关已开启" : "开关已关闭")
                + " · 活动链路 " + activeLinks + " 个"
                + (activeLinks > 0 ? "（切到后台后显示）" : "（无活动链路时不会显示）");
        TextView stateLine = text(nowState, 11f, activeLinks > 0 && can ? OK : DIM, true);
        stateLine.setLineSpacing(dp(2), 1f);
        box.addView(stateLine, margins(MATCH, WRAP, 0, 0, 0, dpi(4)));
        final android.widget.CheckBox cb = new android.widget.CheckBox(this);
        cb.setText("启用悬浮窗监控（需允许“显示在其他应用上层”）");
        cb.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f);
        cb.setTextColor(FG);
        cb.setChecked(LinkOverlay.enabled(this) && can);
        cb.setOnCheckedChangeListener(new android.widget.CompoundButton.OnCheckedChangeListener() {
            @Override
            public void onCheckedChanged(android.widget.CompoundButton buttonView, boolean isChecked) {
                if (!isChecked) {
                    LinkOverlay.setEnabled(MainActivity.this, false);
                    LinkOverlay.refresh(MainActivity.this);
                    return;
                }
                if (!LinkOverlay.canDraw(MainActivity.this)) {
                    pendingOverlayEnable = true;
                    buttonView.setChecked(false);
                    openOverlayPermissionSettings();
                    toast("请允许「显示在其他应用上层」，返回后自动开启悬浮窗监控");
                    return;
                }
                LinkOverlay.setEnabled(MainActivity.this, true);
                LinkOverlay.refresh(MainActivity.this);
                toast("悬浮窗监控已开启：回桌面/切后台且有活动链路时显示");
            }
        });
        box.addView(cb, margins(MATCH, WRAP, 0, dpi(2), 0, dpi(4)));

        // ★ 2.106：手机浮窗位置可调（临时关闭点击穿透拖动、四边吸附）+ 横竖两种排列
        final android.widget.CheckBox cbDrag = new android.widget.CheckBox(this);
        cbDrag.setText("允许拖动浮窗位置（关闭点击穿透；贴四边自动吸附）");
        cbDrag.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f);
        cbDrag.setTextColor(FG);
        cbDrag.setChecked(LinkOverlay.interactive(this));
        cbDrag.setOnCheckedChangeListener(new android.widget.CompoundButton.OnCheckedChangeListener() {
            @Override
            public void onCheckedChanged(android.widget.CompoundButton buttonView, boolean isChecked) {
                if (isChecked && !LinkOverlay.enabled(MainActivity.this)) {
                    buttonView.setChecked(false);
                    toast("请先开启悬浮窗监控，再允许拖动位置");
                    return;
                }
                LinkOverlay.setInteractive(MainActivity.this, isChecked);
                LinkOverlay.refresh(MainActivity.this);
                if (isChecked) {
                    toast("位置调整模式：切到桌面拖动浮窗，靠边自动吸附；拖好后回来取消勾选恢复点击穿透");
                } else {
                    toast("已恢复点击穿透（贴边时自动收起为小圆点）");
                }
            }
        });
        box.addView(cbDrag, margins(MATCH, WRAP, 0, dpi(2), 0, dpi(4)));

        final android.widget.CheckBox cbHoriz = new android.widget.CheckBox(this);
        cbHoriz.setText("横排显示浮窗（不勾选为竖排；贴边隐藏时左/右竖排、上/下横排）");
        cbHoriz.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f);
        cbHoriz.setTextColor(FG);
        cbHoriz.setChecked(LinkOverlay.horizontal(this));
        cbHoriz.setOnCheckedChangeListener(new android.widget.CompoundButton.OnCheckedChangeListener() {
            @Override
            public void onCheckedChanged(android.widget.CompoundButton buttonView, boolean isChecked) {
                LinkOverlay.setHorizontal(MainActivity.this, isChecked);
                LinkOverlay.refresh(MainActivity.this);
                toast(isChecked ? "浮窗已设为横排" : "浮窗已设为竖排");
            }
        });
        box.addView(cbHoriz, margins(MATCH, WRAP, 0, dpi(2), 0, dpi(4)));

        LinearLayout opRow = new LinearLayout(this);
        opRow.setOrientation(LinearLayout.HORIZONTAL);
        opRow.setGravity(Gravity.CENTER_VERTICAL);
        opRow.addView(text("不透明度", 11.5f, FG, false), margins(WRAP, WRAP, 0, 0, 0, 0));
        final SeekBar bar = new SeekBar(this);
        bar.setMax(LinkOverlay.MAX_OPACITY - LinkOverlay.MIN_OPACITY);
        final int cur = LinkOverlay.opacity(this);
        bar.setProgress(cur - LinkOverlay.MIN_OPACITY);
        bar.setProgressTintList(ColorStateList.valueOf(ACC));
        bar.setThumbTintList(ColorStateList.valueOf(ACC));
        LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(0, dpi(30));
        blp.weight = 1f;
        blp.leftMargin = dpi(8);
        blp.rightMargin = dpi(8);
        opRow.addView(bar, blp);
        final TextView val = text(cur + "%", 11f, DIM, false);
        val.setGravity(Gravity.END);
        opRow.addView(val, new LinearLayout.LayoutParams(dpi(42), WRAP));
        bar.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override
            public void onProgressChanged(SeekBar sb, int progress, boolean fromUser) {
                int pct = LinkOverlay.MIN_OPACITY + progress;
                setTextIfChanged(val, pct + "%");
                if (!fromUser) {
                    return;
                }
                LinkOverlay.setOpacity(MainActivity.this, pct);
                LinkOverlay.refresh(MainActivity.this);
            }

            @Override
            public void onStartTrackingTouch(SeekBar sb) {
            }

            @Override
            public void onStopTrackingTouch(SeekBar sb) {
            }
        });
        box.addView(opRow, margins(MATCH, WRAP, 0, dpi(4), 0, dpi(4)));
        TextView tip = text("范围 30%（最淡）~100%（不透明）；开启后浮窗只做只读状态提示，"
                + "不显示任何声音内容，也不采集新权限。位置默认贴右侧竖排，拖动松手后自动保存；"
                + "形状仍为每个设备一个圆环（颜色：绿/黄/红/空心灰）。", 10.5f, DIM, false);
        tip.setLineSpacing(dp(2), 1f);
        box.addView(tip, margins(MATCH, WRAP, 0, 0, 0, dpi(2)));
        addPermActions(box, permAction(can ? "打开悬浮窗权限设置" : "允许悬浮窗权限", !can,
                new View.OnClickListener() {
                    @Override
                    public void onClick(View v) {
                        openOverlayPermissionSettings();
                    }
                }));
        return box;
    }

    private void openOverlayPermissionSettings() {
        try {
            Intent i = new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                    Uri.parse("package:" + getPackageName()));
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(i);
        } catch (Throwable t) {
            try {
                Intent i = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                        Uri.parse("package:" + getPackageName()));
                i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                startActivity(i);
            } catch (Throwable t2) {
                toast("打不开悬浮窗权限页，请手动到：系统设置 → 应用 → 特殊访问权限 → 显示在其他应用上层");
            }
        }
    }

    /** ★ 2.95：设置 → 自动化可信电脑（发来自动化自动接收的电脑名单）。 */
    private View buildAutomationTrustedSettings() {
        LinearLayout box = settingsSection("自动化可信电脑");
        List<String> trusted = engine.automationTrustedPcNames();
        if (trusted.isEmpty()) {
            TextView empty = text("还没有信任的电脑。收到电脑发来的自动化时，在确认框勾选"
                    + "「信任这台电脑，以后自动接收」后会列在这里。", 11f, DIM, false);
            empty.setLineSpacing(dp(2), 1f);
            box.addView(empty, margins(MATCH, WRAP, 0, dpi(4), 0, 0));
            return box;
        }
        StringBuilder sb = new StringBuilder("已信任的电脑（发来自动化自动接收）：");
        for (int i = 0; i < trusted.size(); i++) {
            if (i > 0) {
                sb.append("、");
            }
            sb.append(trusted.get(i));
        }
        TextView tr = text(sb.toString(), 11f, FG, false);
        tr.setLineSpacing(dp(2), 1f);
        box.addView(tr, margins(MATCH, WRAP, 0, dpi(4), 0, 0));
        TextView clear = chip("清空已信任的电脑");
        clear.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                engine.clearAutomationTrustedPcs();
                toast("已清空已信任的电脑：以后电脑发来自动化都会先询问");
            }
        });
        box.addView(clear, margins(MATCH, dpi(40), 0, dpi(6), 0, 0));
        return box;
    }

    // ══════════════════ ★ 2.95：「权限」页（原「简洁」按键位置，集中管理所有需手动授予的权限） ══════════════════

    private void rebuildPermissionsPage() {
        if (pagePermissions == null) {
            return;
        }
        pagePermissions.removeAllViews();
        if (viewMode == MODE_DETAIL) {
            // 详细-权限：完整卡片（用途 / 没有它会怎样 / 详细说明 / 操作按钮）。
            pagePermissions.addView(buildPermissionsHeader());
            View[] cards = new View[]{
                    buildPermissionBatteryCard(),
                    buildPermissionLocationCard(),
                    buildPermissionMicCard(),
                    buildPermissionProjectionCard(),
                    buildPermissionWirelessDebugCard(),
                    buildPermissionNotificationCard(),
                    buildPermissionNearbyCard(),
                    buildPermissionInstallCard(),
                    buildPermissionOverlayCard(),
            };
            for (View card : cards) {
                pagePermissions.addView(card, margins(MATCH, WRAP, 0, dpi(10), 0, 0));
            }
            pagePermissions.addView(buildAutoPermissionsSection(),
                    margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        } else {
            // 简洁-权限：只简短列出哪些权限已开启、哪些缺少（点缺少项可直达授权/设置）。
            pagePermissions.addView(buildSimplePermissionsPage());
            // ★ 2.102：权限那一栏必须完整——简洁模式也列出系统自动授予的 10 项基础权限与“不申请”清单。
            pagePermissions.addView(buildAutoPermissionsSection(),
                    margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        }
        TextView back = chip("返回");
        styleChip(back, true, "返回");
        back.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                selectPage(permissionsReturnPage);
            }
        });
        pagePermissions.addView(back, margins(MATCH, dpi(46), 0, dpi(12), 0, 0));
    }

    private static final int PERM_FIX_BATTERY = 0;
    private static final int PERM_FIX_LOCATION = 1;
    private static final int PERM_FIX_MIC = 2;
    private static final int PERM_FIX_PROJECTION = 3;
    private static final int PERM_FIX_WIRELESS_DEBUG = 4;
    private static final int PERM_FIX_NOTIFICATION = 5;
    private static final int PERM_FIX_NEARBY = 6;
    private static final int PERM_FIX_INSTALL = 7;
    private static final int PERM_FIX_OVERLAY = 8;

    private void fixPermission(int which) {
        switch (which) {
            case PERM_FIX_BATTERY:
                openBatteryWhitelist();
                break;
            case PERM_FIX_LOCATION:
                if (!wifiLocationGranted()) {
                    askWifiLocationPermission();
                } else {
                    openLocationSettings();
                }
                break;
            case PERM_FIX_MIC:
                try {
                    requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_PERM_MIC);
                } catch (Throwable t) {
                    toast("请求录音权限失败：" + t);
                }
                break;
            case PERM_FIX_PROJECTION:
                requestProjectionFromPermissions();
                break;
            case PERM_FIX_WIRELESS_DEBUG:
                startElevatedPairingFlow();
                break;
            case PERM_FIX_NOTIFICATION:
                askNotificationPermission();
                break;
            case PERM_FIX_NEARBY:
                askNearbyPermission();
                break;
            case PERM_FIX_INSTALL:
                openUnknownAppSourcesSettings();
                break;
            case PERM_FIX_OVERLAY:
                openOverlayPermissionSettings();
                break;
            default:
                break;
        }
    }

    /** ★ 2.96：简洁版权限页 —— 只简短显示哪些权限已开启、哪些缺少。 */
    private View buildSimplePermissionsPage() {
        boolean needNotif = Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU;
        boolean battery = batteryUnrestrictedGranted();
        // 说明：8 项必开/必确认项 + 1 项可选悬浮窗；后者不计入“缺少”数量。
        boolean loc = wifiLocationGranted() && locationServiceEnabled();
        boolean mic = micGrantedForPage();
        boolean proj = engine.hasProjection();
        boolean wire = ElevatedAdb.isPaired(this);
        boolean notif = !needNotif
                || checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                == PackageManager.PERMISSION_GRANTED;
        boolean nearby = !needNotif || nearbyGranted();
        boolean install = Updater.canInstallPackages(this);
        int total = 8;
        int okCount = (battery ? 1 : 0) + (loc ? 1 : 0) + (mic ? 1 : 0) + (proj ? 1 : 0)
                + (wire ? 1 : 0) + (notif ? 1 : 0) + (nearby ? 1 : 0) + (install ? 1 : 0);
        // total 仍为 8 项必开/必确认（悬浮窗是可选项，单独列出）

        LinearLayout box = settingsSection("权限（简洁）");
        TextView sum = text(okCount >= total ? "需要手动开启/确认：8 项全部已就绪 ✓（另有 1 项可选悬浮窗）"
                        : ("需要手动开启/确认：8 项 · 已开启 " + okCount + " · 缺少 " + (total - okCount)
                        + "（另有 1 项可选悬浮窗）"),
                12.5f, okCount >= total ? OK : WARN, true);
        box.addView(sum, margins(MATCH, WRAP, 0, dpi(2), 0, dpi(6)));

        LinearLayout list = new LinearLayout(this);
        list.setOrientation(LinearLayout.VERTICAL);
        addSimplePermissionRow(list, "后台常驻（电池优化）", battery, "已开启 ✓", OK, PERM_FIX_BATTERY);
        addSimplePermissionRow(list, "位置信息读取（WiFi 名称）", loc, "已开启 ✓", OK, PERM_FIX_LOCATION);
        addSimplePermissionRow(list, "麦克风 / 录音", mic, "已开启 ✓", OK, PERM_FIX_MIC);
        addSimplePermissionRow(list, "共享屏幕读取（本机声音）", proj, "已开启 ✓", OK, PERM_FIX_PROJECTION);
        addSimplePermissionRow(list, "无线调试（免弹窗采音）", wire, "已配对 ✓", OK, PERM_FIX_WIRELESS_DEBUG);
        addSimplePermissionRow(list, "通知权限", notif, needNotif ? "已开启 ✓" : "无需授权 ✓",
                needNotif ? OK : DIM, PERM_FIX_NOTIFICATION);
        addSimplePermissionRow(list, "附近的设备 / 本地网络", nearby, needNotif ? "已开启 ✓" : "无需授权 ✓",
                needNotif ? OK : DIM, PERM_FIX_NEARBY);
        addSimplePermissionRow(list, "安装未知应用", install, "已允许 ✓", OK, PERM_FIX_INSTALL);
        boolean overlayPerm = LinkOverlay.canDraw(this);
        boolean overlayOn = LinkOverlay.enabled(this);
        addOptionalPermissionRow(list, "悬浮窗监控（可选）", overlayPerm,
                overlayPerm ? (overlayOn ? "已允许 · 浮窗开 ✓" : "已允许 · 浮窗关") : "可选 · 未允许",
                PERM_FIX_OVERLAY);
        box.addView(list, margins(MATCH, WRAP, 0, dpi(4), 0, 0));

        TextView tip = text("点「缺少」的一项可直达授权或系统设置；下方列出系统自动授予的 10 项基础权限。"
                + "本应用不申请存储、电话状态等敏感权限；悬浮窗权限是可选项、默认关闭；"
                + "切到上方「详细」可看每项用途、缺失影响和原始权限名。",
                10.5f, DIM, false);
        tip.setLineSpacing(dp(2), 1f);
        box.addView(tip, margins(MATCH, WRAP, 0, dpi(6), 0, 0));
        return box;
    }

    /**
     * ★ 2.102：权限页完整清单——最终 APK 的 17 项系统权限里，有 10 项是安装时系统自动授予的
     * 普通权限（不会弹窗）。这里逐项列清楚“中文名 + 原始权限名 + 用途”，并写明本应用不申请
     * 哪些高敏感权限，避免用户只看到运行时权限就以为漏查。
     */
    private View buildAutoPermissionsSection() {
        LinearLayout box = settingsSection("系统自动授予的基础权限（10 项）");
        TextView desc = text("以下权限在安装时由 Android 系统自动授予，不会弹窗、也不需要你手动开启；"
                + "逐项列出用途只为让“手机到底用了哪些权限”一目了然。", 11.5f, DIM, false);
        desc.setLineSpacing(dp(2), 1f);
        box.addView(desc, margins(MATCH, WRAP, 0, dpi(2), 0, dpi(4)));

        String[][] rows = new String[][]{
                {"网络访问 · INTERNET", "局域网音频传输、控制消息、局域网更新；本应用不连接任何互联网服务器。"},
                {"网络状态 · ACCESS_NETWORK_STATE", "判断当前走 Wi-Fi、有线还是 USB 网络共享，用于设备发现与链路选择。"},
                {"Wi-Fi 状态 · ACCESS_WIFI_STATE", "查看 Wi-Fi 是否连接；读取当前 WiFi 名称时还需要定位权限。"},
                {"Wi-Fi 组播 · CHANGE_WIFI_MULTICAST_STATE", "局域网 UDP 广播/组播发现设备（组播锁），不用于读取个人数据。"},
                {"音频设置 · MODIFY_AUDIO_SETTINGS", "控制本机音频输出路由、静音和音量状态（静音档/真实输出）。"},
                {"保持唤醒 · WAKE_LOCK", "传输或播放期间保持 CPU 运行，切后台或锁屏时不断流。"},
                {"前台服务 · FOREGROUND_SERVICE", "传输时启动前台服务并显示常驻通知，避免被系统冻结。"},
                {"媒体播放前台服务 · FOREGROUND_SERVICE_MEDIA_PLAYBACK", "接收并播放电脑/对端声音时使用的前台服务类型。"},
                {"麦克风前台服务 · FOREGROUND_SERVICE_MICROPHONE", "麦克风对讲或本机声音采集时使用的前台服务类型。"},
                {"共享屏幕采集前台服务 · FOREGROUND_SERVICE_MEDIA_PROJECTION",
                        "用系统共享屏幕方式采集本机声音时使用的前台服务类型。"},
        };
        LinearLayout list = new LinearLayout(this);
        list.setOrientation(LinearLayout.VERTICAL);
        for (String[] r : rows) {
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.VERTICAL);
            row.setPadding(dpi(2), dpi(7), dpi(2), dpi(7));
            row.setBackground(roundRect(Palette.INPUT_BG, dp(10), LINE, Math.max(1, dpi(1))));
            TextView name = text(r[0], 12f, FG, true);
            TextView purpose = text(r[1], 10.5f, DIM, false);
            purpose.setLineSpacing(dp(2), 1f);
            row.addView(name, margins(MATCH, WRAP, 0, 0, 0, 0));
            row.addView(purpose, margins(MATCH, WRAP, 0, dpi(2), 0, 0));
            list.addView(row, margins(MATCH, WRAP, 0, 0, 0, dpi(4)));
        }
        box.addView(list, margins(MATCH, WRAP, 0, dpi(2), 0, 0));

        TextView no = text("本应用不申请：存储（外部存储 / 照片 / 视频 / 媒体库）、电话状态 / 通话记录、"
                + "通讯录、短信、相机、日历、后台定位。另有 1 项可选特殊权限：悬浮窗监控"
                + "（SYSTEM_ALERT_WINDOW，默认关闭，只在设置里主动开启后使用）；"
                + "最终 APK 权限清单固定为 18 项系统权限，交付门禁会逐项核对，防止依赖或构建误带。",
                10.5f, DIM, false);
        no.setLineSpacing(dp(2), 1f);
        box.addView(no, margins(MATCH, WRAP, 0, dpi(7), 0, 0));
        return box;
    }

    private void addSimplePermissionRow(LinearLayout list, String name, boolean ok,
                                        String okText, int okColor, final int fixId) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setPadding(dpi(2), dpi(10), dpi(2), dpi(10));
        row.setBackground(roundRect(Palette.INPUT_BG, dp(10), LINE, Math.max(1, dpi(1))));
        TextView n = text(name, 13f, FG, false);
        LinearLayout.LayoutParams nlp = margins(0, WRAP, 0, 0, dpi(8), 0);
        nlp.weight = 1f;
        row.addView(n, nlp);
        TextView st = text(ok ? okText : "缺少", 12f, ok ? okColor : WARN, true);
        row.addView(st, margins(WRAP, WRAP, 0, 0, 0, 0));
        if (!ok) {
            row.setClickable(true);
            row.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    fixPermission(fixId);
                }
            });
            st.setText("缺少 ›");
        }
        list.addView(row, margins(MATCH, WRAP, 0, 0, 0, dpi(4)));
    }

    /** ★ 2.102：可选权限行（未允许时显示“可选 · 未允许”，不计入必开 8 项）。 */
    private void addOptionalPermissionRow(LinearLayout list, String name, boolean allowed,
                                          String stateText, final int fixId) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setPadding(dpi(2), dpi(10), dpi(2), dpi(10));
        row.setBackground(roundRect(Palette.INPUT_BG, dp(10), LINE, Math.max(1, dpi(1))));
        TextView n = text(name, 13f, FG, false);
        LinearLayout.LayoutParams nlp = margins(0, WRAP, 0, 0, dpi(8), 0);
        nlp.weight = 1f;
        row.addView(n, nlp);
        TextView st = text(allowed ? stateText : stateText + " ›", 12f, allowed ? OK : DIM, true);
        row.addView(st, margins(WRAP, WRAP, 0, 0, 0, 0));
        if (!allowed) {
            row.setClickable(true);
            row.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    fixPermission(fixId);
                }
            });
            st.setText(stateText + " ›");
        }
        list.addView(row, margins(MATCH, WRAP, 0, 0, 0, dpi(4)));
    }

    private View buildPermissionsHeader() {
        LinearLayout box = settingsSection("权限说明");
        TextView desc = text("本应用最终 APK 实际使用 18 项系统权限：10 项由系统自动授予（见页面底部完整清单）、"
                + "7 项需要你在系统里手动授权/允许（位置包含精准+粗略 2 项，合并为一张卡片）、"
                + "1 项可选特殊权限：悬浮窗监控（SYSTEM_ALERT_WINDOW，默认关闭，只在设置里主动开启后使用）。"
                + "另有 2 项系统级授权：共享屏幕读取（MediaProjection）与无线调试配对（非清单权限）。"
                + "本应用不申请存储、电话状态、通讯录、短信、相机、日历等权限。"
                + "每项权限都写明用途、没有它的影响；应用启动时不会自动弹权限/电池优化/悬浮窗授权窗口。",
                11.5f, DIM, false);
        desc.setLineSpacing(dp(2), 1f);
        box.addView(desc, margins(MATCH, WRAP, 0, dpi(4), 0, 0));
        addPermLine(box, "手动项对应系统权限",
                "麦克风：RECORD_AUDIO；位置：ACCESS_FINE_LOCATION + ACCESS_COARSE_LOCATION；"
                + "附近的设备：NEARBY_WIFI_DEVICES；通知：POST_NOTIFICATIONS；"
                + "电池优化：REQUEST_IGNORE_BATTERY_OPTIMIZATIONS；安装未知应用：REQUEST_INSTALL_PACKAGES；"
                + "悬浮窗（可选）：SYSTEM_ALERT_WINDOW；"
                + "共享屏幕：MediaProjection 授权；无线调试：配对密钥（非清单权限）。", DIM);
        addPermActions(box, permAction("打开系统应用信息（全部权限）", false,
                new View.OnClickListener() {
                    @Override
                    public void onClick(View v) {
                        openAppDetailsSettings();
                    }
                }));
        return box;
    }

    /** 权限页卡片：标题 + 当前状态（绿=已就绪 / 黄=未就绪）。 */
    private LinearLayout permissionCard(String title, boolean ready, String state) {
        LinearLayout box = settingsSection(title);
        TextView st = text(state, 12f, ready ? OK : WARN, true);
        st.setLineSpacing(dp(2), 1f);
        box.addView(st, margins(MATCH, WRAP, 0, dpi(2), 0, dpi(6)));
        return box;
    }

    private TextView permExplain(String label, String body, int color) {
        TextView t = text(label + "：" + body, 11.5f, color, false);
        t.setLineSpacing(dp(2), 1f);
        return t;
    }

    private TextView permAction(String label, boolean primary, View.OnClickListener l) {
        TextView b = chip(label);
        styleChip(b, primary, label);
        b.setOnClickListener(l);
        return b;
    }

    private void addPermActions(LinearLayout box, TextView... btns) {
        int count = 0;
        for (TextView b : btns) {
            if (b != null) {
                count++;
            }
        }
        if (count == 0) {
            return;
        }
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        int shown = 0;
        for (TextView b : btns) {
            if (b == null) {
                continue;
            }
            LinearLayout.LayoutParams lp = margins(0, dpi(42), 0, 0,
                    shown < count - 1 ? dpi(6) : 0, 0);
            lp.weight = 1f;
            row.addView(b, lp);
            shown++;
        }
        box.addView(row, margins(MATCH, WRAP, 0, dpi(8), 0, 0));
    }

    private void addPermLine(LinearLayout box, String label, String body, int color) {
        box.addView(permExplain(label, body, color), margins(MATCH, WRAP, 0, dpi(4), 0, 0));
    }

    private boolean micGrantedForPage() {
        return checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED;
    }

    private void openAppDetailsSettings() {
        try {
            Intent i = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS);
            i.setData(Uri.parse("package:" + getPackageName()));
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(i);
        } catch (Throwable t) {
            toast("打不开系统应用信息页，请手动到系统设置 → 应用 → 乐桥AUDIO MIXING");
        }
    }

    private void openUnknownAppSourcesSettings() {
        try {
            Intent i = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES);
            i.setData(Uri.parse("package:" + getPackageName()));
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(i);
        } catch (Throwable t) {
            openAppDetailsSettings();
        }
    }

    private void requestProjectionFromPermissions() {
        if (engine == null) {
            return;
        }
        if (engine.hasProjection()) {
            toast("已授权共享屏幕读取：App 存活期间有效");
            return;
        }
        projectionFromPermissions = true;
        if (!requestProjection()) {
            projectionFromPermissions = false;
            toast("这台设备没有共享屏幕/录制服务，采不了本机声音；可改用麦克风或配对无线调试");
            return;
        }
        toast("请在系统窗口选择「共享整个屏幕」并允许（只采声音，不采集/保存画面）");
    }

    private View buildPermissionBatteryCard() {
        boolean ok = batteryUnrestrictedGranted();
        LinearLayout box = permissionCard("后台常驻（电池优化白名单）", ok,
                ok ? "状态：已加入电池优化白名单 ✓" : "状态：未允许 —— 系统可能限制后台传输");
        addPermLine(box, "用途", "切到后台或锁屏后继续稳定传输声音，避免系统冻结或限流本应用的后台进程。", FG);
        addPermLine(box, "没有它会怎样",
                "锁屏或切到后台后可能断续、无声甚至停止传输；从最近任务里划掉本应用仍会停止传输。", WARN);
        addPermLine(box, "详细说明",
                "Android 的电池优化/省电模式会限制后台进程和网络。点按钮后在系统弹窗选择「允许」即可设为无限制；"
                + "部分品牌（小米/OPPO/vivo 等）还可能需要到系统「电池 / 应用启动管理」里允许后台运行或自启动，"
                + "可点「应用信息」进入系统应用设置。", DIM);
        addPermActions(box,
                permAction(ok ? "打开电池优化设置" : "允许后台常驻", !ok,
                        new View.OnClickListener() {
                            @Override
                            public void onClick(View v) {
                                openBatteryWhitelist();
                            }
                        }),
                permAction("应用信息", false, new View.OnClickListener() {
                    @Override
                    public void onClick(View v) {
                        openAppDetailsSettings();
                    }
                }));
        return box;
    }

    private View buildPermissionLocationCard() {
        final boolean perm = wifiLocationGranted();
        final boolean svc = locationServiceEnabled();
        boolean ok = perm && svc;
        String state;
        if (ok) {
            state = "状态：定位权限已授予 · 系统定位服务已开启 ✓";
        } else if (!perm && !svc) {
            state = "状态：未授予定位权限 · 系统定位服务已关闭";
        } else if (!perm) {
            state = "状态：未授予定位权限";
        } else {
            state = "状态：已授予定位权限，但系统定位服务已关闭";
        }
        LinearLayout box = permissionCard("位置信息读取（仅用于匹配 WiFi 名称）", ok, state);
        String diag = engine.wifiAutomationDiag();
        if (diag != null && !diag.isEmpty()) {
            TextView now = text("当前：" + diag, 11f, DIM, false);
            now.setLineSpacing(dp(2), 1f);
            box.addView(now, margins(MATCH, WRAP, 0, dpi(2), 0, dpi(2)));
        }
        addPermLine(box, "用途",
                "仅用于读取当前连接的 WiFi 名称（SSID），匹配你配置的「连接到 WiFi / 断开 WiFi」自动化规则。"
                + "本应用不获取、不保存、不上传你的地理位置。", FG);
        addPermLine(box, "没有它会怎样",
                "系统读不到 WiFi 名称（只返回 <unknown ssid>），带指定 WiFi 名称的自动化不会触发；"
                + "「连接/断开任意 WiFi」的规则不受影响。", WARN);
        addPermLine(box, "详细说明",
                "Android 8.1 起把 WiFi 名称当作位置敏感信息：普通应用必须同时拥有定位权限且系统「位置信息」开关开启，"
                + "才能读到当前 WiFi 名称；Android 12+ 需要同时授予「精确/粗略位置」。本应用只调用 "
                + "WifiInfo.getSSID() 读取名称字符串，不调用定位服务获取经纬度。", DIM);
        if (!perm) {
            addPermActions(box,
                    permAction("授权定位权限", true, new View.OnClickListener() {
                        @Override
                        public void onClick(View v) {
                            askWifiLocationPermission();
                        }
                    }),
                    permAction("系统应用信息", false, new View.OnClickListener() {
                        @Override
                        public void onClick(View v) {
                            openAppDetailsSettings();
                        }
                    }));
        } else if (!svc) {
            addPermActions(box,
                    permAction("打开系统定位设置", true, new View.OnClickListener() {
                        @Override
                        public void onClick(View v) {
                            openLocationSettings();
                        }
                    }),
                    permAction("系统应用信息", false, new View.OnClickListener() {
                        @Override
                        public void onClick(View v) {
                            openAppDetailsSettings();
                        }
                    }));
        } else {
            addPermActions(box, permAction("系统应用信息", false, new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    openAppDetailsSettings();
                }
            }));
        }
        return box;
    }

    private View buildPermissionMicCard() {
        boolean ok = micGrantedForPage();
        LinearLayout box = permissionCard("麦克风 / 录音权限", ok,
                ok ? "状态：已授予 ✓" : "状态：未授予 —— 麦克风对讲和本机声音采集都无法启动");
        addPermLine(box, "用途",
                "用于「🎤 麦克风」对讲音源，以及采集本机正在播放的声音（Android 对 AudioRecord 采集统一要求录音权限，"
                + "即使只采系统声音也需要）。", FG);
        addPermLine(box, "没有它会怎样",
                "不能用麦克风对讲；点「送声音 / 广播 / 域采音」时采集无法启动（会先提示授权录音权限）。", WARN);
        addPermLine(box, "详细说明",
                "本应用不会在你没有开启「麦克风」音源或没有开始送本机声音时偷偷录音；选择「本机声音」时采集的是"
                + "系统播放的声音，不采你说话的声音，但系统仍要求授予录音权限。", DIM);
        if (!ok) {
            addPermActions(box,
                    permAction("授权麦克风权限", true, new View.OnClickListener() {
                        @Override
                        public void onClick(View v) {
                            try {
                                requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO},
                                        REQ_PERM_MIC);
                            } catch (Throwable t) {
                                toast("请求录音权限失败：" + t);
                            }
                        }
                    }),
                    permAction("系统应用信息", false, new View.OnClickListener() {
                        @Override
                        public void onClick(View v) {
                            openAppDetailsSettings();
                        }
                    }));
        } else {
            addPermActions(box, permAction("系统应用信息", false, new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    openAppDetailsSettings();
                }
            }));
        }
        return box;
    }

    private View buildPermissionProjectionCard() {
        boolean ok = engine.hasProjection();
        boolean paired = ElevatedAdb.isPaired(this);
        String state;
        if (ok) {
            state = "状态：已授权 ✓（App 存活期间有效）";
        } else if (paired) {
            state = "状态：未单独授权（已配对无线调试，可走免弹窗采音）";
        } else {
            state = "状态：未授权";
        }
        LinearLayout box = permissionCard("共享屏幕读取（采集本机声音）", ok, state);
        addPermLine(box, "用途",
                "用于采集手机正在播放的音乐、视频、游戏声音（「本机声音」），供送声音、广播、域采音使用。", FG);
        addPermLine(box, "没有它会怎样",
                "未授权且没有配对无线调试时，无法采集本机声音；只能切到「麦克风」对讲，或先配对无线调试使用免弹窗采音。", WARN);
        addPermLine(box, "详细说明",
                "这是 Android 系统的屏幕/音频采集授权：授权时系统会弹出「录制或投放」窗口，请选择「共享整个屏幕」并允许。"
                + "本应用只采集声音，不采集也不保存画面；App 存活期间有效，重启 App 后需要重新授权。"
                + "受 DRM 保护或主动禁止采集的 App 仍会静音。已配对无线调试时走免弹窗采音，不依赖此授权。", DIM);
        if (!ok) {
            TextView pairBtn = permAction("配对无线调试（免弹窗）", false, new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    startElevatedPairingFlow();
                }
            });
            addPermActions(box,
                    permAction("授权共享屏幕读取", true, new View.OnClickListener() {
                        @Override
                        public void onClick(View v) {
                            requestProjectionFromPermissions();
                        }
                    }),
                    paired ? null : pairBtn);
        } else {
            // ★ 2.110：保留长期授权，但给用户一个明确的手动关闭入口，释放后系统「屏幕共享中」通知消失。
            addPermActions(box, permAction("关闭屏幕共享（释放授权）", false, new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    boolean had = engine.closeScreenShareByUser();
                    toast(had
                            ? "已关闭屏幕共享授权，系统通知会消失；下次采本机声音需重新授权"
                            : "当前没有屏幕共享授权");
                    refreshNow();
                }
            }));
        }
        return box;
    }

    private View buildPermissionWirelessDebugCard() {
        boolean paired = ElevatedAdb.isPaired(this);
        boolean usable = paired && ElevatedAdb.isUsable(this);
        String state;
        if (!paired) {
            state = "状态：未配对";
        } else if (usable) {
            state = "状态：已配对且可用 ✓";
        } else {
            state = "状态：已配对（当前暂不可用：请确认系统「无线调试」已打开）";
        }
        LinearLayout box = permissionCard("无线调试（免弹窗采音 / 自动静默更新）", paired, state);
        addPermLine(box, "用途",
                "配对一次后，由无线调试 shell 助手直接采集手机内部声音（REMOTE_SUBMIX），采本机声音不再弹系统"
                + "「共享屏幕」授权；已配对时收到新版安装包也可静默安装更新。", FG);
        addPermLine(box, "没有它会怎样",
                "采集本机声音需要走系统「共享屏幕」授权；收到新版安装包需要手动确认安装。", WARN);
        addPermLine(box, "详细说明",
                "配对方法：打开系统开发者选项里的「无线调试」，点「使用配对码配对设备」拿到 6 位配对码，再点下方按钮"
                + "（会跳到无线调试页，同时把配对码输入框放到通知栏，需先允许通知权限）。系统关闭无线调试后需要重新打开；"
                + "域内采音优先走无线调试（免弹窗）；Android 17 以前系统会自动关闭无线调试，无线调试不通时会自动改用系统投屏授权（一次授权）；"
                + "部分品牌系统限制 REMOTE_SUBMIX 时会自动回退系统共享屏幕授权。", DIM);
        addPermActions(box, permAction(paired ? "重新配对无线调试" : "配对无线调试", !paired,
                new View.OnClickListener() {
                    @Override
                    public void onClick(View v) {
                        startElevatedPairingFlow();
                    }
                }));
        return box;
    }

    private View buildPermissionNotificationCard() {
        boolean need = Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU;
        boolean ok = !need || checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                == PackageManager.PERMISSION_GRANTED;
        String state;
        if (!need) {
            state = "状态：当前 Android 版本无需单独授权 ✓";
        } else {
            state = ok ? "状态：已授予 ✓" : "状态：未授予";
        }
        LinearLayout box = permissionCard("通知权限" + (need ? "" : "（当前系统无需单独授权）"), ok, state);
        addPermLine(box, "用途",
                "显示本应用的前台服务通知（正在传输/采音状态）、无线调试配对码输入框、新版安装包提示等。", FG);
        addPermLine(box, "没有它会怎样",
                "开启传输时状态栏可能看不到本应用通知；无线调试配对码输入框无法显示（配对前会要求先授权）；"
                + "音频传输本身仍可进行。", WARN);
        addPermLine(box, "详细说明",
                "Android 13 及以上需要允许通知；拒绝后系统一般不再重复弹窗，可点「系统应用信息」在通知权限里重新打开。", DIM);
        if (need) {
            if (!ok) {
                addPermActions(box,
                        permAction("授权通知权限", true, new View.OnClickListener() {
                            @Override
                            public void onClick(View v) {
                                askNotificationPermission();
                            }
                        }),
                        permAction("系统应用信息", false, new View.OnClickListener() {
                            @Override
                            public void onClick(View v) {
                                openAppDetailsSettings();
                            }
                        }));
            } else {
                addPermActions(box, permAction("系统应用信息", false, new View.OnClickListener() {
                    @Override
                    public void onClick(View v) {
                        openAppDetailsSettings();
                    }
                }));
            }
        }
        return box;
    }

    private View buildPermissionNearbyCard() {
        boolean need = Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU;
        boolean ok = !need || nearbyGranted();
        String state;
        if (!need) {
            state = "状态：当前 Android 版本无需单独授权 ✓";
        } else {
            state = ok ? "状态：已授予 ✓" : "状态：未授予";
        }
        LinearLayout box = permissionCard("附近的设备 / 本地网络" + (need ? "" : "（当前系统无需单独授权）"), ok, state);
        addPermLine(box, "用途",
                "用于局域网设备发现（UDP 广播/组播）、控制消息收发，以及 Android 16+「本地网络保护」放行；"
                + "Android 13+ 的 Wi-Fi 相关能力也归在这个权限组。", FG);
        addPermLine(box, "没有它会怎样",
                "Android 16+ 可能拦截局域网 UDP，导致搜不到电脑/手机、自动发现或控制消息收不到；"
                + "可以在「设置 → 发现」里手动添加电脑 IP 作为兜底。", WARN);
        addPermLine(box, "详细说明",
                "Android 13 及以上会弹出「附近的设备」授权；拒绝后不会影响普通互联网访问，但本应用的局域网发现可能被系统限制，"
                + "可到「系统应用信息 → 权限」里允许。", DIM);
        if (need) {
            if (!ok) {
                addPermActions(box,
                        permAction("授权附近的设备", true, new View.OnClickListener() {
                            @Override
                            public void onClick(View v) {
                                askNearbyPermission();
                            }
                        }),
                        permAction("系统应用信息", false, new View.OnClickListener() {
                            @Override
                            public void onClick(View v) {
                                openAppDetailsSettings();
                            }
                        }));
            } else {
                addPermActions(box, permAction("系统应用信息", false, new View.OnClickListener() {
                    @Override
                    public void onClick(View v) {
                        openAppDetailsSettings();
                    }
                }));
            }
        }
        return box;
    }

    private View buildPermissionInstallCard() {
        boolean ok = Updater.canInstallPackages(this);
        LinearLayout box = permissionCard("安装未知应用（自动更新）", ok,
                ok ? "状态：已允许 ✓" : "状态：未允许");
        addPermLine(box, "用途",
                "局域网收到更高版本 APK 后，点「安装更新」时打开系统安装器需要使用。", FG);
        addPermLine(box, "没有它会怎样",
                "收到新版安装包后不能直接打开系统安装器，需要先在这里允许，或自己到文件管理/系统设置里手动安装。", WARN);
        addPermLine(box, "详细说明",
                "允许后每次安装仍会弹出系统安装界面，由你手动点「安装」，本应用不会静默安装；"
                + "该权限可随时在系统应用信息里关闭。", DIM);
        addPermActions(box, permAction(ok ? "打开安装权限设置" : "允许安装未知应用", !ok,
                new View.OnClickListener() {
                    @Override
                    public void onClick(View v) {
                        openUnknownAppSourcesSettings();
                    }
                }));
        return box;
    }

    /** ★ 2.102：可选特殊权限卡片——悬浮窗监控（点击穿透、默认关闭、不主动请求）。 */
    private View buildPermissionOverlayCard() {
        boolean allowed = LinkOverlay.canDraw(this);
        boolean enabled = LinkOverlay.enabled(this);
        String state;
        if (!allowed) {
            state = "状态：未允许（可选，不影响音频功能）";
        } else if (enabled) {
            state = "状态：已允许 · 浮窗监控已开启 ✓";
        } else {
            state = "状态：已允许 · 浮窗监控当前关闭（去设置里开启）";
        }
        LinearLayout box = permissionCard("悬浮窗监控（可选）", allowed, state);
        addPermLine(box, "用途",
                "只在 App 退到后台且有活动链路时，在屏幕侧边显示只读小浮窗：点对点每个活动设备一个球、"
                + "域每个成员一个球、只听显示广播源、广播发送只显示空心灰“无反馈”；颜色表示链路状态。"
                + "点击完全穿透不挡其他应用操作。", FG);
        addPermLine(box, "没有它会怎样",
                "不影响任何音频传输/自动化/更新功能；只是后台没有侧边小浮窗，仍可用通知栏或回到 App 查看状态。", WARN);
        addPermLine(box, "详细说明",
                "需要系统「显示在其他应用上层」（SYSTEM_ALERT_WINDOW）特殊权限；默认关闭，本应用启动时不会自动请求，"
                + "只在设置里主动打开开关或点本页按钮时才跳到系统授权页。开启后可调不透明度 30%~100%；"
                + "回前台、锁屏或没有活动链路时自动隐藏，不显示声音内容、不新增其他权限。", DIM);
        addPermActions(box,
                permAction(allowed ? "打开悬浮窗权限设置" : "允许悬浮窗权限", !allowed,
                        new View.OnClickListener() {
                            @Override
                            public void onClick(View v) {
                                openOverlayPermissionSettings();
                            }
                        }),
                permAction("去设置开关浮窗", false, new View.OnClickListener() {
                    @Override
                    public void onClick(View v) {
                        openSettingsPage();
                    }
                }));
        return box;
    }

    /** 设置里"已手动添加：…"那一行。 */
    private void renderManualPeers(TextView into) {        if (into == null) {
            return;
        }
        List<String> hosts = engine.manualPeerHosts();
        if (hosts == null || hosts.isEmpty()) {
            into.setText("还没手动添加。自动发现正常时不需要它。");
            return;
        }
        StringBuilder sb = new StringBuilder("已手动添加：");
        for (String h : hosts) {
            if (sb.charAt(sb.length() - 1) != '：') {
                sb.append('、');
            }
            sb.append(h);
        }
        into.setText(sb.toString());
    }

    /** USB 网络共享是否已经开起来（看 rndis/usb 网卡有没有 IPv4）。 */
    private String usbTetherStatusText() {
        String ip = usbTetherIp();
        if (ip.length() > 0) {
            return "USB 网络共享：已开启（本机 " + ip + "）";
        }
        return "USB 网络共享：未开启（没检测到 USB 网卡地址）";
    }

    private String usbTetherIp() {
        try {
            java.util.Enumeration<java.net.NetworkInterface> nis =
                    java.net.NetworkInterface.getNetworkInterfaces();
            while (nis != null && nis.hasMoreElements()) {
                java.net.NetworkInterface ni = nis.nextElement();
                String n = ni.getName() == null ? "" : ni.getName().toLowerCase(Locale.ROOT);
                if (!n.startsWith("rndis") && !n.startsWith("usb")) {
                    continue;
                }
                for (java.net.InterfaceAddress a : ni.getInterfaceAddresses()) {
                    java.net.InetAddress ip = a.getAddress();
                    if (ip != null && ip instanceof java.net.Inet4Address && !ip.isLoopbackAddress()) {
                        return ip.getHostAddress();
                    }
                }
            }
        } catch (Throwable ignored) {
            // 拿不到就当"未开启"，只是少一行状态
        }
        return "";
    }

    /**
     * 跳到系统的「热点和网络共享」页。
     *
     * <p>`android.settings.TETHER_SETTINGS` 不是所有 ROM 都有，所以准备了
     * {@link android.provider.Settings#ACTION_WIRELESS_SETTINGS} 兜底，再不行就给一句人话。
     */
    private void openTetheringSettings() {
        String[] actions = {"android.settings.TETHER_SETTINGS",
                android.provider.Settings.ACTION_WIRELESS_SETTINGS};
        for (String action : actions) {
            try {
                Intent i = new Intent(action);
                i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                startActivity(i);
                return;
            } catch (Throwable ignored) {
                // 换下一个入口
            }
        }
        toast("没找到可打开的系统设置页，请到「设置 → 网络 → 热点和网络共享」里打开 USB 网络共享");
    }

    /** 快速上手 / 改名：从详细档搬进设置，三档都能进。 */
    private View buildQuickEntries(final Runnable leave) {
        LinearLayout box = settingsSection("更多");
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);

        TextView qs = chip("🚀 快速上手");
        qs.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                leave.run();
                showQuickStartDialog();
            }
        });
        LinearLayout.LayoutParams qlp = margins(0, dpi(42), 0, dpi(8), dpi(6), 0);
        qlp.weight = 1f;
        row.addView(qs, qlp);

        TextView rename = chip("✏️ 改名");
        rename.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                leave.run();
                showRenameDialog();
            }
        });
        LinearLayout.LayoutParams rlp = margins(0, dpi(42), 0, dpi(8), 0, 0);
        rlp.weight = 1f;
        row.addView(rename, rlp);
        box.addView(row);

        // ★ 2026-12-20：诊断从主控卡搬到设置「更多」，主界面少一排按键。
        TextView diag = chip("🩺 诊断");
        diag.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                leave.run();
                openDiagnosisPage();
            }
        });
        box.addView(diag, margins(MATCH, dpi(42), 0, 0, 0, 0));
        return box;
    }

    /** 版本与节点 ID（排障时核对"装的是不是这一轮交付的包"；也是更新确认的位置）。 */
    private View buildAbout(final Runnable leave) {
        LinearLayout box = settingsSection("关于");
        String ver = "";
        try {
            ver = getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
        } catch (Throwable ignored) {
            // 取不到就只显示名字
        }
        box.addView(text("乐桥AUDIO MIXING 手机端" + (ver.length() > 0 ? " v" + ver : ""),
                11.5f, FG, false), margins(MATCH, WRAP, 0, dpi(4), 0, 0));
        // ★ 2026-12-19：高版本手机/电脑会在局域网里自动传新版 APK 过来；是否安装由用户在这里确认。
        Updater.Status st = engine.updateStatus();
        if (st != null) {
            if (st.available) {
                String src = st.sourceName.isEmpty() ? "局域网设备" : st.sourceName;
                box.addView(text("⬆ 可更新到 v" + st.version + "（来自「" + src
                                + "」，已校验）", 12f, WARN, false),
                        margins(MATCH, WRAP, 0, dpi(8), 0, 0));
                TextView btn = chip("安装更新");
                styleChip(btn, true, "安装更新");
                btn.setOnClickListener(new View.OnClickListener() {
                    @Override
                    public void onClick(View v) {
                        leave.run();
                        showUpdateDialog();
                    }
                });
                box.addView(btn, margins(MATCH, dpi(42), 0, dpi(8), 0, 0));
            } else if ("downloading".equals(st.state)) {
                box.addView(text("正在接收新版手机安装包（" + st.progress + "%）…",
                        11.5f, DIM, false), margins(MATCH, WRAP, 0, dpi(6), 0, 0));
            } else {
                box.addView(text("没有收到更高版本的安装包。高版本手机/电脑在局域网里时会自动传过来，"
                                + "安装前都会请你手动确认。", 11f, DIM, false),
                        margins(MATCH, WRAP, 0, dpi(6), 0, 0));
            }
            String share = st.serving
                    ? "局域网安装包分享：已开启（端口 " + st.servingPort + "）"
                    : "局域网安装包分享：未开启";
            box.addView(text(share, 10.5f, DIM, false), margins(MATCH, WRAP, 0, dpi(6), 0, 0));
        }
        TextView id = text(engine.nodeIdText(), 10.5f, DIM, false);
        id.setLineSpacing(dp(2), 1f);
        id.setTextIsSelectable(true);
        box.addView(id, margins(MATCH, WRAP, 0, dpi(4), 0, 0));
        return box;
    }

    /** ★ 2.109：设置页底部的完整长文《使用须知》（Android 端内容）。 */
    private View buildUsageNoticeCard() {
        LinearLayout box = settingsSection("使用须知");
        TextView body = text(UsageNotice.fullText(), 11.5f, FG, false);
        body.setLineSpacing(dp(3), 1f);
        box.addView(body, margins(MATCH, WRAP, 0, dpi(4), 0, 0));
        return box;
    }

    /**
     * 保存发现端口后自动重启引擎（2026-11-01 用户要求）。
     *
     * <p>为什么必须 stop→start：发现 socket 在启动那一刻就绑死了，只改
     * SharedPreferences 不会换端口。放在后台线程里做，避免 UI 卡在
     * Discovery/AudioRecv 的 join 上；重启期间界面照常显示，完成后刷新一次。
     */
    private void restartDiscovery(final int wantPort) {
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    engine.stop();
                    engine.start();
                } catch (Throwable t) {
                    Log.w("AudioMixing", "端口保存后的自动重启失败", t);
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() {
                            toast("自动重启失败：" + t);
                        }
                    });
                    return;
                }
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        toast("发现端口 " + wantPort + " 已生效");
                        refreshNow();
                    }
                });
            }
        }, "am-port-restart").start();
    }

    /** ★ 监控档：一屏读完的实时数字面板（全部来自 Engine 已有的查询接口，不另算一套）。 */
    private View buildMonitorCard() {
        LinearLayout card = card();
        card.addView(text("📈 监控（只读）", 12.5f, DIM, false));
        monitorText = text("", 11f, FG, false);
        monitorText.setTypeface(Typeface.MONOSPACE);
        monitorText.setLineSpacing(dp(2), 1f);
        monitorText.setTextIsSelectable(true);
        card.addView(monitorText, margins(MATCH, WRAP, 0, dpi(8), 0, 0));
        TextView note = text("这一档只看数字；要操作（收听 / 送声音 / 广播）点上面的「简洁」或「详细」。",
                11f, DIM, false);
        note.setLineSpacing(dp(2), 1f);
        card.addView(note, margins(MATCH, WRAP, 0, dpi(8), 0, 0));
        return card;
    }

    /**
     * ★ 「频道」状态卡片。
     *
     * <p>★ 2.31.4（用户图1）：「📻 听广播 / 📢 广播我的声音」两个开关并入上面的 9 键控制卡，
     * 这张卡只留**状态**。控制卡收成一条横线时，这里仍然能看到"现在在听谁 / 发给几台 / 为什么停"，
     * 所以这张卡不能跟着一起收。
     *
     * <p>为什么广播和点对点是两条独立通道：电脑开「广播我的声音」时声音发给<b>所有在线节点</b>，
     * 而手机原来只播"用户点过🎧收听的那几台"，于是电脑广播过来的包全被按名单过滤掉 ——
     * 真机现场就是这样，一个包都没播。反过来，手机原来也<b>没有</b>"把我的声音广播出去"
     * （用户原话：「没有发广播」），这一对在控制卡里补齐。
     */
    private View buildChannelCard() {
        LinearLayout card = card();
        card.addView(text("📡 频道", 12.5f, DIM, false));

        // ★ 2026-12-20：听广播 / 广播我的声音 从主控卡搬到这里（和频道状态放一起，主卡更精简）。
        LinearLayout ctl = new LinearLayout(this);
        ctl.setOrientation(LinearLayout.HORIZONTAL);
        channelChip = chip("📻 听广播");
        channelChip.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (engine.zoneState() > 0) {
                    toast("域开启中：听广播已屏蔽，请先关闭域开关");
                    return;
                }
                boolean on = !engine.isChannelListening();
                engine.setChannelListen(on);
                toast(on ? "已打开听广播：谁在广播就听谁" : "已关闭听广播");
                refreshNow();
            }
        });
        LinearLayout.LayoutParams clp = margins(0, dpi(40), 0, dpi(6), dpi(6), 0);
        clp.weight = 1f;
        ctl.addView(channelChip, clp);
        broadcastChip = chip("📢 广播我的声音");
        broadcastChip.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                startBroadcastFlow();
            }
        });
        LinearLayout.LayoutParams blp = margins(0, dpi(40), 0, dpi(6), 0, 0);
        blp.weight = 1f;
        ctl.addView(broadcastChip, blp);
        controlChannelRow = ctl;
        card.addView(ctl, margins(MATCH, WRAP, 0, dpi(2), 0, dpi(2)));

        channelNow = text("", 12f, DIM, false);
        channelNow.setLineSpacing(dp(3), 1f);
        card.addView(channelNow, margins(MATCH, WRAP, 0, dpi(8), 0, 0));

        // ★ ④ 安全检查的结果：「已停止向 XXX 发送 —— 它已经 18 秒没有消息了…」
        suspendedLine = text("", 11.5f, WARN, false);
        suspendedLine.setLineSpacing(dp(3), 1f);
        suspendedLine.setVisibility(View.GONE);
        card.addView(suspendedLine, margins(MATCH, WRAP, 0, dpi(8), 0, 0));

        // ★ 2026-10-18 用户第 6 条：这里原来的「自动收听路由声音」全局开关 + 说明 +「一键收回」
        //   三块整段删掉 —— 自动听不听改由每台设备卡片上各自的第 4 颗「智连」按钮决定（默认关），
        //   不再有全局开关，也就没有"请求收听横幅"和"一键收回"存在的必要。

        // 发送侧的状态（含"送给几台 + 真实带宽"）
        broadcastNow = text("", 12f, DIM, false);
        broadcastNow.setLineSpacing(dp(3), 1f);
        broadcastNow.setVisibility(View.GONE);
        card.addView(broadcastNow, margins(MATCH, WRAP, 0, dpi(8), 0, 0));

        TextView hint = text("📻 听广播 = 「谁在广播就听谁」：电脑上开着「广播我的声音」时选这个就能听见，"
                + "不用先在这里点某台设备。\n"
                + "📢 广播我的声音 = 反过来：我这台的声音同时送给局域网里每一台在线设备"
                + "（逐个单播，不往广播地址盲发 —— 盲发在 Wi-Fi 上不可靠）。\n"
                + "🎧 收听 / 🔊 送声音 = 点对点，只跟你点名的那一台来往。\n"
                + "★ 广播和路由是【两条独立的线】，就像局域网里的 FM 电台：你想说就说、想听就听；"
                + "它不会去开关别人的「听」「送」，也不会替你改动任何一台设备的路由状态"
                + "（开着广播时，卡片上那些按钮还是你自己的选择）。\n"
                + "★ 2.42.2 起广播走独立端口 47832、点对点走 47831：两档收听各判各的，"
                + "开「听广播」不会顺带放行点对点，反过来也一样。",
                11.5f, DIM, false);
        hint.setLineSpacing(dp(3), 1f);
        registerLong(longTextViews, hint);      // 简洁档收起来
        card.addView(hint, margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        return card;
    }

    /**
     * ★ 2.58：手机顶部 3×3 功能矩阵（用户指定排版）：
     * <pre>
     *   诊断   报官   设置
     *   点对点 私域   广播
     *   简洁   详细   声源
     * </pre>
     * 第一行是动作（弹诊断/报官/设置），第二行是三个页面，第三行是视图模式与音源选择。
     *
     * <p>★ 2.67：平板不再用三排大按钮 —— 竖屏排 2 排、横屏排 1 排（见 {@link #buildTabletMatrix(boolean)}）。
     */
    private void fillFunctionMatrix() {
        if (matrixBox == null) {
            return;
        }
        matrixBox.removeAllViews();
        navP2P = null;
        navZone = null;
        navBroadcast = null;
        modeSimple = null;
        modeDetail = null;
        modeMonitor = null;
        srcPlaybackBtn = null;
        srcMicBtn = null;
        permBtn = null;
        navSettings = null;
        navAutomation = null;
        navReport = null;
        lastSrcSig = null;                  // 新按钮需要立刻按真实音源状态重新着色
        int kind = matrixLayoutMode();
        if (kind == 0) {
            buildPhoneMatrix();
        } else {
            buildTabletMatrix(kind == 2);
        }
    }

    /** 手机：3×3 功能矩阵（自动化/报官/设置；点对点/域/广播；权限 / 简洁·详细半边键 / 声源半边键）。 */
    private void buildPhoneMatrix() {
        srcHalfStyle = true;
        final String[][] labels = {
                {"自动化", "报官", "设置"},
                {"点对点", "域", "广播"},
                {"权限", "详细", "声源"},
        };
        for (int r = 0; r < 3; r++) {
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            for (int c = 0; c < 3; c++) {
                LinearLayout.LayoutParams lp = margins(0, dpi(40), 0, 0,
                        c < 2 ? dpi(6) : 0, 0);
                lp.weight = 1f;
                if (r == 2 && c == 1) {
                    // ★ 2.95：简洁/详细合并到「详细」这一格，像声源一样左右半边键。
                    LinearLayout split = new LinearLayout(this);
                    split.setOrientation(LinearLayout.HORIZONTAL);
                    modeSimple = halfChip("简洁");
                    modeDetail = halfChip("详细");
                    modeSimple.setOnClickListener(new View.OnClickListener() {
                        @Override
                        public void onClick(View v) {
                            setViewMode(MODE_SIMPLE);
                        }
                    });
                    modeDetail.setOnClickListener(new View.OnClickListener() {
                        @Override
                        public void onClick(View v) {
                            setViewMode(MODE_DETAIL);
                        }
                    });
                    LinearLayout.LayoutParams lpL = new LinearLayout.LayoutParams(0, MATCH);
                    lpL.weight = 1f;
                    lpL.rightMargin = dpi(1);
                    split.addView(modeSimple, lpL);
                    LinearLayout.LayoutParams lpR = new LinearLayout.LayoutParams(0, MATCH);
                    lpR.weight = 1f;
                    lpR.leftMargin = dpi(1);
                    split.addView(modeDetail, lpR);
                    row.addView(split, lp);
                    continue;
                }
                if (r == 2 && c == 2) {
                    // ★ 2.59：声源格拆成「半边按键」：左半=本机声音，右半=麦克风。
                    LinearLayout split = new LinearLayout(this);
                    split.setOrientation(LinearLayout.HORIZONTAL);
                    srcPlaybackBtn = halfChip("本机声音");
                    srcMicBtn = halfChip("麦克风");
                    styleHalfChip(srcPlaybackBtn, false, "本机声音", true);
                    styleHalfChip(srcMicBtn, false, "麦克风", false);
                    srcPlaybackBtn.setOnClickListener(new View.OnClickListener() {
                        @Override
                        public void onClick(View v) {
                            onSourceClick(AudioSend.SRC_PLAYBACK);
                        }
                    });
                    srcMicBtn.setOnClickListener(new View.OnClickListener() {
                        @Override
                        public void onClick(View v) {
                            onSourceClick(AudioSend.SRC_MIC);
                        }
                    });
                    LinearLayout.LayoutParams lpL = new LinearLayout.LayoutParams(0, MATCH);
                    lpL.weight = 1f;
                    lpL.rightMargin = dpi(1);
                    split.addView(srcPlaybackBtn, lpL);
                    LinearLayout.LayoutParams lpR = new LinearLayout.LayoutParams(0, MATCH);
                    lpR.weight = 1f;
                    lpR.leftMargin = dpi(1);
                    split.addView(srcMicBtn, lpR);
                    row.addView(split, lp);
                    continue;
                }
                final int rr = r, cc = c;
                final String label = labels[r][c];
                TextView b = chip(label);
                b.setOnClickListener(new View.OnClickListener() {
                    @Override
                    public void onClick(View v) {
                        onMatrixClick(rr, cc);
                    }
                });
                row.addView(b, lp);
                if (r == 1 && c == 0) {
                    navP2P = b;
                } else if (r == 1 && c == 1) {
                    navZone = b;
                } else if (r == 1 && c == 2) {
                    navBroadcast = b;
                } else if (r == 2 && c == 0) {
                    permBtn = b;
                } else if (r == 0 && c == 0) {
                    navAutomation = b;
                } else if (r == 0 && c == 1) {
                    navReport = b;
                } else if (r == 0 && c == 2) {
                    navSettings = b;
                }
            }
            matrixBox.addView(row, margins(MATCH, WRAP, 0, r == 0 ? 0 : dpi(6), 0, 0));
        }
    }

    /**
     * ★ 2.67：平板顶部按键改成紧凑排布，按钮高度和字号都比手机 3×3 小：
     * <ul>
     *   <li>竖屏（二排）：点对点/域/广播/简洁/详细；本机声音/麦克风/诊断/报官/设置。</li>
     *   <li>横屏（一排）：点对点/域/广播/简洁/详细/本机声音/麦克风/诊断/报官/设置。</li>
     * </ul>
     * 声源改为两个独立整键（不再用左右半边键），触控目标更清楚。
     */
    private void buildTabletMatrix(boolean singleRow) {
        srcHalfStyle = false;
        final float sp = singleRow ? 13f : 13.5f;
        int h = dpi(singleRow ? 36 : 38);
        int gap = dpi(singleRow ? 5 : 6);

        navP2P = matrixChip("点对点", sp, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                selectPage(0);
            }
        });
        navZone = matrixChip("域", sp, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                selectPage(1);
            }
        });
        navBroadcast = matrixChip("广播", sp, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                selectPage(2);
            }
        });
        modeSimple = matrixChip("简洁", sp, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                setViewMode(MODE_SIMPLE);
            }
        });
        modeDetail = matrixChip("详细", sp, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                setViewMode(MODE_DETAIL);
            }
        });
        srcPlaybackBtn = matrixChip("本机声音", sp, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                onSourceClick(AudioSend.SRC_PLAYBACK);
            }
        });
        srcMicBtn = matrixChip("麦克风", sp, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                onSourceClick(AudioSend.SRC_MIC);
            }
        });
        TextView diag = matrixChip("自动化", sp, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                openAutomationPage();
            }
        });
        navAutomation = diag;
        TextView report = matrixChip("报官", sp, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                openReportPage();
            }
        });
        navReport = report;
        TextView settings = matrixChip("设置", sp, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                openSettingsPage();
            }
        });
        navSettings = settings;
        permBtn = matrixChip("权限", sp, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                openPermissionsPage();
            }
        });
        if (singleRow) {
            addMatrixRow(h, gap, 0, navP2P, navZone, navBroadcast, modeSimple, modeDetail,
                    srcPlaybackBtn, srcMicBtn, permBtn, diag, report, settings);
        } else {
            addMatrixRow(h, gap, 0, navP2P, navZone, navBroadcast, modeSimple, modeDetail);
            addMatrixRow(h, gap, dpi(5), srcPlaybackBtn, srcMicBtn, permBtn, diag, report, settings);
        }
    }

    /** 顶部矩阵按键：居中单行、可点击、未选中样式由 styleChip 统一管理。 */
    private TextView matrixChip(String label, float sp, View.OnClickListener click) {
        TextView b = text(label, sp, DIM, true);
        b.setGravity(Gravity.CENTER);
        b.setSingleLine(true);
        b.setClickable(true);
        b.setFocusable(true);
        styleChip(b, false, Loc.tr(label));
        b.setOnClickListener(click);
        return b;
    }

    /** 把一组顶部矩阵按键等宽塞进一行，行间距由外层控制。 */
    private void addMatrixRow(int heightPx, int gapPx, int topMarginPx, TextView... cells) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        for (int i = 0; i < cells.length; i++) {
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, heightPx, 1f);
            if (i > 0) {
                lp.leftMargin = gapPx;
            }
            row.addView(cells[i], lp);
        }
        matrixBox.addView(row, margins(MATCH, WRAP, 0, topMarginPx, 0, 0));
    }

    private void onMatrixClick(int row, int col) {
        if (row == 0) {
            if (col == 0) {
                openAutomationPage();
            } else if (col == 1) {
                openReportPage();
            } else {
                openSettingsPage();
            }
            return;
        }
        if (row == 1) {
            selectPage(col == 0 ? 0 : (col == 1 ? 1 : 2));
            return;
        }
        if (col == 0) {
            openPermissionsPage();
        } else if (col == 1) {
            setViewMode(MODE_DETAIL);
        } else {
            showSourceDialog();
        }
    }

    /** ★ 2.58：「声源」按钮 —— 在任意页面都能选音源（本机声音 / 麦克风）。 */
    private void showSourceDialog() {
        final Dialog d = new Dialog(this);
        d.requestWindowFeature(Window.FEATURE_NO_TITLE);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setBackground(roundRect(Palette.dialogBg(), dp(18), LINE, Math.max(1, dpi(1))));
        int pad = dpi(16);
        box.setPadding(pad, pad, pad, pad);
        box.addView(text("音源", 16f, FG, true));
        TextView now = text(engine.sourceStateText(), 11.5f, DIM, false);
        now.setLineSpacing(dp(2), 1f);
        box.addView(now, margins(MATCH, WRAP, 0, dpi(6), 0, dpi(10)));

        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        boolean supported = engine.playbackSupported();
        TextView play = chip("🔊 本机声音");
        styleChip(play, supported && engine.sourceActive(AudioSend.SRC_PLAYBACK), "🔊 本机声音");
        play.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                d.dismiss();
                onSourceClick(AudioSend.SRC_PLAYBACK);
            }
        });
        LinearLayout.LayoutParams lp1 = margins(0, dpi(46), 0, 0, dpi(6), 0);
        lp1.weight = 1f;
        row.addView(play, lp1);
        TextView mic = chip("🎤 麦克风");
        styleChip(mic, engine.sourceActive(AudioSend.SRC_MIC), "🎤 麦克风");
        mic.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                d.dismiss();
                onSourceClick(AudioSend.SRC_MIC);
            }
        });
        LinearLayout.LayoutParams lp2 = margins(0, dpi(46), 0, 0, 0, 0);
        lp2.weight = 1f;
        row.addView(mic, lp2);
        box.addView(row);

        TextView hint = text("点已选中的音源 = 关闭；同一时刻只能选一路。\n"
                + "本机声音 = 手机正在放的音乐/视频/游戏（第一次需系统授权一次）；麦克风 = 对讲。",
                11f, DIM, false);
        hint.setLineSpacing(dp(3), 1f);
        box.addView(hint, margins(MATCH, WRAP, 0, dpi(10), 0, dpi(10)));

        TextView close = chip("关闭");
        close.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                d.dismiss();
            }
        });
        box.addView(close, margins(MATCH, dpi(42), 0, 0, 0, 0));

        showModernDialog(d, box, 480f);
    }

    // ────────────────────────────── ★ 2.72：自动化（替换顶部「诊断」按键） ──────────────────────────────

    private interface OnAutomationPick {
        void onPick(Object value);
    }

    /** ★ 2.96：打开「自动化」页（不再弹窗；主界面内独立页面，手机端只读可运行）。 */
    private void openAutomationPage() {
        if (activePage != 5) {
            automationReturnPage = activePage;
        }
        rebuildAutomationPage();
        selectPage(5);
    }

    /** 自动化页正文（按当前规则/待确认分享/WiFi 权限状态重建）。 */
    private void rebuildAutomationPage() {
        if (pageAutomation == null) {
            return;
        }
        pageAutomation.removeAllViews();
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.addView(text("自动化", 18f, FG, true));
        TextView sub = text("手机端只读；可点「运行」立即执行，点「删除」移除这条自动化。", 11.5f, DIM, false);
        sub.setLineSpacing(dp(2), 1f);
        box.addView(sub, margins(MATCH, WRAP, 0, dpi(4), 0, dpi(8)));
        String wst = engine.wifiAutomationStatusText();
        if (wst != null && !wst.isEmpty()) {
            TextView wnow = text(wst, 11f, DIM, false);
            wnow.setLineSpacing(dp(2), 1f);
            box.addView(wnow, margins(MATCH, WRAP, 0, 0, 0, dpi(8)));
        }
        if (engine.wifiAutomationNeedsLocation()) {
            TextView warn = text("检测到指定 WiFi 的自动化，但定位权限/系统定位未就绪：系统读不到当前 WiFi 名称，"
                    + "这些规则无法生效。", 11f, WARN, false);
            warn.setLineSpacing(dp(2), 1f);
            box.addView(warn, margins(MATCH, WRAP, 0, 0, 0, dpi(6)));
            TextView ask = chip("去「权限」页查看并授权");
            ask.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    openPermissionsPage();
                }
            });
            box.addView(ask, margins(MATCH, dpi(42), 0, 0, 0, dpi(8)));
        }
        final List<Engine.SharedAutomation> pendingShares = engine.pendingAutomationShares();
        if (pendingShares != null && !pendingShares.isEmpty()) {
            TextView pbtn = chip("有 " + pendingShares.size() + " 条电脑发来的自动化待确认（点此查看）");
            styleChip(pbtn, true, "有 " + pendingShares.size() + " 条电脑发来的自动化待确认（点此查看）");
            pbtn.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    Engine.SharedAutomation first = pendingShares.get(0);
                    automationSharePromptedKey = first.shareId;
                    showAutomationShareDialog(first);
                }
            });
            box.addView(pbtn, margins(MATCH, dpi(42), 0, 0, 0, dpi(8)));
        }

        final List<Automation.Rule> rules = Automation.load(this);
        LinearLayout list = new LinearLayout(this);
        list.setOrientation(LinearLayout.VERTICAL);
        if (rules.isEmpty()) {
            list.addView(text("还没有自动化。请在电脑端编辑好，再「发到手机」或复制后粘贴导入。", 12f, DIM, false),
                    margins(MATCH, WRAP, 0, dpi(6), 0, dpi(6)));
        }
        for (final Automation.Rule r : rules) {
            LinearLayout card = new LinearLayout(this);
            card.setOrientation(LinearLayout.VERTICAL);
            card.setBackground(roundRect(Palette.PILL_BG, dp(12), LINE, Math.max(1, dpi(1))));
            card.setPadding(dpi(12), dpi(10), dpi(12), dpi(10));
            TextView desc = text((r.enabled ? "" : "（已停用）") + r.summary(), 12.5f, r.enabled ? FG : DIM, true);
            desc.setLineSpacing(dp(2), 1f);
            card.addView(desc);
            String blocker = engine.automationRuleBlocker(r);
            if (blocker != null && !blocker.isEmpty()) {
                TextView bw = text("无法运行说明：" + blocker, 11f, WARN, false);
                bw.setLineSpacing(dp(2), 1f);
                card.addView(bw, margins(MATCH, WRAP, 0, dpi(6), 0, 0));
            }

            LinearLayout acts = new LinearLayout(this);
            acts.setOrientation(LinearLayout.HORIZONTAL);
            TextView run = chip("运行");
            styleChip(run, true, "运行");
            run.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
            run.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    String res = engine.runAutomationRuleNow(r);
                    toast(res);
                    refreshNow();
                }
            });
            LinearLayout.LayoutParams rlp = margins(0, dpi(38), 0, 0, dpi(6), 0);
            rlp.weight = 1f;
            acts.addView(run, rlp);
            TextView del = chip("删除");
            styleChip(del, false, "删除");
            del.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
            del.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    confirmDeleteAutomation(r);
                }
            });
            LinearLayout.LayoutParams dlp = margins(0, dpi(38), 0, 0, 0, 0);
            dlp.weight = 1f;
            acts.addView(del, dlp);
            card.addView(acts, margins(MATCH, dpi(38), 0, dpi(8), 0, 0));
            list.addView(card, margins(MATCH, WRAP, 0, dpi(8), 0, 0));
        }
        box.addView(list, margins(MATCH, WRAP, 0, 0, 0, dpi(6)));

        TextView paste = chip("从剪贴板导入");
        paste.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                String text = "";
                try {
                    ClipboardManager cm = (ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
                    if (cm != null && cm.hasPrimaryClip() && cm.getPrimaryClip() != null
                            && cm.getPrimaryClip().getItemCount() > 0) {
                        CharSequence cs = cm.getPrimaryClip().getItemAt(0).coerceToText(MainActivity.this);
                        text = cs == null ? "" : cs.toString();
                    }
                } catch (Throwable ignored) {
                }
                List<Automation.Rule> incoming = Automation.parseShareText(text);
                if (incoming.isEmpty()) {
                    toast("剪贴板里没有可导入的自动化分享文本");
                    return;
                }
                List<Automation.Rule> current = Automation.load(MainActivity.this);
                int changed = Automation.mergeRules(current, incoming);
                if (changed <= 0) {
                    toast("剪贴板里没有可导入的自动化分享文本");
                    return;
                }
                Automation.save(MainActivity.this, current);
                // ★ 2.94：导入后立刻按当前 WiFi 状态重新求值，并在有 WiFi 规则时提示去权限页。
                engine.resetWifiAutomation();
                hintWifiLocationIfNeeded();
                toast("已粘贴导入 " + changed + " 条自动化");
                rebuildAutomationPage();
            }
        });
        box.addView(paste, margins(MATCH, dpi(44), 0, dpi(10), 0, 0));
        TextView back = chip("返回");
        back.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                selectPage(automationReturnPage);
            }
        });
        box.addView(back, margins(MATCH, dpi(42), 0, dpi(12), 0, 0));
        pageAutomation.addView(box);
    }

    private void refreshAutomationIfActive() {
        if (activePage == 5 && pageAutomation != null) {
            rebuildAutomationPage();
        }
    }

    /** ★ 2.54.37：删除一条手机自动化（确认后移除并保存；属于及时确认，允许用弹窗）。 */
    private void confirmDeleteAutomation(final Automation.Rule rule) {
        if (rule == null) {
            return;
        }
        final Dialog d = new Dialog(this);
        d.requestWindowFeature(Window.FEATURE_NO_TITLE);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setBackground(roundRect(Palette.dialogBg(), dp(18), LINE, Math.max(1, dpi(1))));
        int pad = dpi(16);
        box.setPadding(pad, pad, pad, pad);
        box.addView(text("删除自动化", 16f, FG, true));
        TextView msg = text("确定删除这条自动化吗？\n\n" + rule.summary(), 12f, FG, false);
        msg.setLineSpacing(dp(3), 1f);
        box.addView(msg, margins(MATCH, WRAP, 0, dpi(10), 0, dpi(14)));
        LinearLayout btns = new LinearLayout(this);
        btns.setOrientation(LinearLayout.HORIZONTAL);
        TextView del = chip("删除");
        styleChip(del, true, "删除");
        del.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                d.dismiss();
                List<Automation.Rule> rules = Automation.load(MainActivity.this);
                boolean removed = false;
                String rid = rule.id == null ? "" : rule.id;
                for (int i = rules.size() - 1; i >= 0; i--) {
                    Automation.Rule x = rules.get(i);
                    if (x == null) {
                        continue;
                    }
                    if ((!rid.isEmpty() && rid.equals(x.id))
                            || (rid.isEmpty() && rule.summary().equals(x.summary()))) {
                        rules.remove(i);
                        removed = true;
                    }
                }
                if (removed) {
                    Automation.save(MainActivity.this, rules);
                    engine.resetWifiAutomation();
                    toast("已删除自动化");
                    hintWifiLocationIfNeeded();
                } else {
                    toast("这条自动化已经不存在");
                }
                rebuildAutomationPage();
                refreshNow();
            }
        });
        LinearLayout.LayoutParams lp1 = margins(0, dpi(44), 0, 0, dpi(6), 0);
        lp1.weight = 1f;
        btns.addView(del, lp1);
        TextView cancel = chip("取消");
        cancel.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                d.dismiss();
            }
        });
        LinearLayout.LayoutParams lp2 = margins(0, dpi(44), 0, 0, 0, 0);
        lp2.weight = 1f;
        btns.addView(cancel, lp2);
        box.addView(btns);
        showModernDialog(d, box, 460f);
    }

    /** 新建/编辑一条自动化：名称（可空）+ 触发时机 + 步骤列表（点对点/广播/域/音源）。 */
    private void showAutomationEditor(final Automation.Rule src) {
        final Automation.Rule r = src == null ? new Automation.Rule() : src;
        if (r.id == null || r.id.isEmpty()) {
            r.id = Automation.newId();
        }
        final Dialog d = new Dialog(this);
        d.requestWindowFeature(Window.FEATURE_NO_TITLE);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.addView(text(src == null ? "新建自动化" : "编辑自动化", 16f, FG, true), margins(MATCH, WRAP, 0, 0, 0, dpi(8)));

        final EditText nameInput = inputBox("备注（可空，例如：回家自动听电脑）", InputType.TYPE_CLASS_TEXT);
        nameInput.setText(r.name == null ? "" : r.name);
        box.addView(nameInput, margins(MATCH, dpi(44), 0, 0, 0, dpi(10)));

        box.addView(text("触发时机", 12f, FG, true));
        final String[] triggerBox = {Automation.normalizeTrigger(r.trigger)};
        final TextView[] triggerChips = new TextView[Automation.TRIGGER_KEYS.length];
        final EditText ssidInput = inputBox("指定 WiFi 名称（留空 = 任意 WiFi）", InputType.TYPE_CLASS_TEXT);
        ssidInput.setText(r.wifiSsid == null ? "" : r.wifiSsid);
        final Runnable syncSsidVisibility = new Runnable() {
            @Override
            public void run() {
                boolean wifiTrig = !Automation.TRIGGER_STARTUP.equals(triggerBox[0]);
                ssidInput.setVisibility(wifiTrig ? View.VISIBLE : View.GONE);
            }
        };
        LinearLayout trigRow = new LinearLayout(this);
        trigRow.setOrientation(LinearLayout.HORIZONTAL);
        for (int i = 0; i < Automation.TRIGGER_KEYS.length; i++) {
            final int idx = i;
            TextView chip = chip(Automation.TRIGGER_LABELS[i]);
            chip.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f);
            triggerChips[i] = chip;
            styleChip(chip, triggerBox[0].equals(Automation.TRIGGER_KEYS[i]), Automation.TRIGGER_LABELS[i]);
            chip.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    triggerBox[0] = Automation.TRIGGER_KEYS[idx];
                    for (int k = 0; k < triggerChips.length; k++) {
                        styleChip(triggerChips[k],
                                triggerBox[0].equals(Automation.TRIGGER_KEYS[k]),
                                Automation.TRIGGER_LABELS[k]);
                    }
                    syncSsidVisibility.run();
                }
            });
            LinearLayout.LayoutParams lp = margins(0, dpi(38), 0, 0, i < Automation.TRIGGER_KEYS.length - 1 ? dpi(5) : 0, 0);
            lp.weight = 1f;
            trigRow.addView(chip, lp);
        }
        box.addView(trigRow, margins(MATCH, WRAP, 0, dpi(6), 0, dpi(8)));
        box.addView(ssidInput, margins(MATCH, dpi(44), 0, 0, 0, dpi(8)));
        syncSsidVisibility.run();

        box.addView(text("步骤（按顺序执行）", 12f, FG, true), margins(MATCH, WRAP, 0, dpi(4), 0, dpi(6)));
        LinearLayout stepsBox = new LinearLayout(this);
        stepsBox.setOrientation(LinearLayout.VERTICAL);
        if (r.steps.isEmpty()) {
            stepsBox.addView(text("还没有步骤。点下方「＋ 添加步骤」。", 12f, DIM, false),
                    margins(MATCH, WRAP, 0, dpi(4), 0, dpi(4)));
        }
        for (final Automation.Step s : r.steps) {
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setGravity(Gravity.CENTER_VERTICAL);
            TextView t = text(Automation.describeStep(s), 12.5f, FG, false);
            LinearLayout.LayoutParams tlp = margins(0, WRAP, 0, 0, dpi(6), 0);
            tlp.weight = 1f;
            row.addView(t, tlp);
            TextView del = chip("删");
            del.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f);
            del.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    r.steps.remove(s);
                    d.dismiss();
                    showAutomationEditor(r);
                }
            });
            row.addView(del, margins(dpi(58), dpi(34), 0, 0, 0, 0));
            stepsBox.addView(row, margins(MATCH, WRAP, 0, dpi(4), 0, dpi(4)));
        }
        ScrollView stepScroll = new ScrollView(this);
        stepScroll.setVerticalScrollBarEnabled(false);
        stepScroll.addView(stepsBox, new ViewGroup.LayoutParams(MATCH, WRAP));
        box.addView(stepScroll, margins(MATCH, dpi(150), 0, 0, 0, dpi(6)));

        TextView addStep = chip("＋ 添加步骤");
        addStep.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                d.dismiss();
                showAutomationModePicker(r);
            }
        });
        box.addView(addStep, margins(MATCH, dpi(40), 0, 0, 0, dpi(8)));

        LinearLayout btns = new LinearLayout(this);
        btns.setOrientation(LinearLayout.HORIZONTAL);
        TextView save = chip("保存");
        styleChip(save, true, "保存");
        save.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (r.steps.isEmpty()) {
                    toast("请至少添加一个步骤");
                    return;
                }
                r.name = nameInput.getText() == null ? "" : nameInput.getText().toString().trim();
                r.trigger = triggerBox[0];
                if (Automation.TRIGGER_STARTUP.equals(r.trigger)) {
                    r.wifiSsid = "";
                } else {
                    r.wifiSsid = ssidInput.getText() == null ? "" : ssidInput.getText().toString().trim();
                }
                List<Automation.Rule> all = Automation.load(MainActivity.this);
                boolean replaced = false;
                for (int i = 0; i < all.size(); i++) {
                    if (all.get(i) != null && r.id.equals(all.get(i).id)) {
                        all.set(i, r);
                        replaced = true;
                        break;
                    }
                }
                if (!replaced) {
                    all.add(r);
                }
                Automation.save(MainActivity.this, all);
                engine.resetWifiAutomation();
                hintWifiLocationIfNeeded();
                toast("已保存自动化");
                d.dismiss();
                openAutomationPage();
            }
        });
        LinearLayout.LayoutParams slp = margins(0, dpi(42), 0, 0, dpi(6), 0);
        slp.weight = 1f;
        btns.addView(save, slp);
        TextView cancel = chip("取消");
        cancel.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                d.dismiss();
                openAutomationPage();
            }
        });
        LinearLayout.LayoutParams clp = margins(0, dpi(42), 0, 0, 0, 0);
        clp.weight = 1f;
        btns.addView(cancel, clp);
        box.addView(btns);
        showModernDialog(d, box, 520f);
    }

    /** 添加步骤 第 1 步：选大类（点对点 / 广播 / 域 / 音源）。 */
    private void showAutomationModePicker(final Automation.Rule r) {
        final List<String> labels = new ArrayList<String>();
        final List<Object> values = new ArrayList<Object>();
        for (int i = 0; i < Automation.MODE_KEYS.length; i++) {
            labels.add(Automation.MODE_LABELS[i]);
            values.add(Automation.MODE_KEYS[i]);
        }
        pickAutomationOption("添加步骤 · 选类型", labels, values, new OnAutomationPick() {
            @Override
            public void onPick(Object value) {
                showAutomationOpPicker(r, String.valueOf(value));
            }
        });
    }

    /** 第 2 步：选具体动作；点对点动作用完再选一台在线设备。 */
    private void showAutomationOpPicker(final Automation.Rule r, final String mode) {
        String[][] ops = Automation.opsFor(mode);
        final List<String> labels = new ArrayList<String>();
        final List<Object> values = new ArrayList<Object>();
        for (String[] pair : ops) {
            labels.add(pair[1]);
            values.add(pair[0]);
        }
        pickAutomationOption("添加步骤 · " + Automation.modeLabel(mode), labels, values, new OnAutomationPick() {
            @Override
            public void onPick(Object value) {
                final String op = String.valueOf(value);
                if (!Automation.needsDevice(op)) {
                    Automation.Step s = new Automation.Step();
                    s.mode = mode;
                    s.op = op;
                    r.steps.add(s);
                    showAutomationEditor(r);
                    return;
                }
                // 点对点：只能从当前在线设备里选（不存在/离线的设备不能保存）。
                final List<String> devLabels = new ArrayList<String>();
                final List<Object> devValues = new ArrayList<Object>();
                for (Discovery.Peer p : engine.peers()) {
                    if (p == null) {
                        continue;
                    }
                    String plat = p.platform == null ? "" : p.platform;
                    devLabels.add(p.label() + (plat.isEmpty() ? "" : "（" + plat + "）"));
                    devValues.add(p);
                }
                if (devLabels.isEmpty()) {
                    toast("当前没有在线设备：请先让目标设备上线再添加点对点步骤");
                    showAutomationEditor(r);
                    return;
                }
                pickAutomationOption("选择设备", devLabels, devValues, new OnAutomationPick() {
                    @Override
                    public void onPick(Object picked) {
                        Discovery.Peer p = (Discovery.Peer) picked;
                        Automation.Step s = new Automation.Step();
                        s.mode = mode;
                        s.op = op;
                        s.device = p.nodeId == null ? "" : p.nodeId;
                        s.deviceName = p.label();
                        r.steps.add(s);
                        showAutomationEditor(r);
                    }
                });
            }
        });
    }

    /** 通用列表选择弹窗（深色圆角，和整页视觉一致）。 */
    private void pickAutomationOption(String title, List<String> labels, final List<Object> values,
                                      final OnAutomationPick cb) {
        final Dialog d = new Dialog(this);
        d.requestWindowFeature(Window.FEATURE_NO_TITLE);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.addView(text(title, 15f, FG, true), margins(MATCH, WRAP, 0, 0, 0, dpi(8)));
        LinearLayout list = new LinearLayout(this);
        list.setOrientation(LinearLayout.VERTICAL);
        for (int i = 0; i < labels.size(); i++) {
            final int idx = i;
            TextView b = chip(labels.get(i));
            b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f);
            b.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    d.dismiss();
                    cb.onPick(values.get(idx));
                }
            });
            list.addView(b, margins(MATCH, dpi(40), 0, dpi(4), 0, dpi(4)));
        }
        ScrollView sv = new ScrollView(this);
        sv.setVerticalScrollBarEnabled(false);
        sv.addView(list, new ViewGroup.LayoutParams(MATCH, WRAP));
        box.addView(sv, margins(MATCH, dpi(300), 0, 0, 0, dpi(8)));
        TextView cancel = chip("取消");
        cancel.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                d.dismiss();
            }
        });
        box.addView(cancel, margins(MATCH, dpi(40), 0, 0, 0, 0));
        showModernDialog(d, box, 480f);
    }

    /** ★ 2.96：打开「报官」页（不再弹窗；自动复制诊断报告并显示 QQ 群号）。 */
    private void openReportPage() {
        if (activePage != 6) {
            reportReturnPage = activePage;
        }
        String report;
        try {
            report = Diagnosis.build(this);
        } catch (Throwable t) {
            report = "生成诊断报告失败：" + t;
        }
        copyToClipboard("乐桥AUDIO MIXING 诊断报告", report);
        rebuildReportPage();
        selectPage(6);
    }

    private void rebuildReportPage() {
        if (pageReport == null) {
            return;
        }
        pageReport.removeAllViews();
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.addView(text("报官", 18f, FG, true));
        TextView msg = text("QQ群号：1012968310\n诊断报告已复制到剪贴板，请到 QQ 群发给群主。",
                12.5f, FG, false);
        msg.setLineSpacing(dp(4), 1f);
        box.addView(msg, margins(MATCH, WRAP, 0, dpi(10), 0, dpi(14)));

        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        TextView view = chip("查看诊断");
        view.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                openDiagnosisPage();
            }
        });
        LinearLayout.LayoutParams lp1 = margins(0, dpi(44), 0, 0, dpi(6), 0);
        lp1.weight = 1f;
        row.addView(view, lp1);
        TextView copy = chip("再复制一次");
        copy.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                String r = "";
                try {
                    r = Diagnosis.build(MainActivity.this);
                } catch (Throwable t) {
                    r = "生成诊断报告失败：" + t;
                }
                copyToClipboard("乐桥AUDIO MIXING 诊断报告", r);
            }
        });
        LinearLayout.LayoutParams lp2 = margins(0, dpi(44), 0, 0, 0, 0);
        lp2.weight = 1f;
        row.addView(copy, lp2);
        box.addView(row);
        TextView back = chip("返回");
        back.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                selectPage(reportReturnPage);
            }
        });
        box.addView(back, margins(MATCH, dpi(42), 0, dpi(8), 0, 0));
        pageReport.addView(box);
    }

    /** ★ 2.95：打开「权限」页（原「简洁」按键位置；不弹窗，独立页面）。 */
    private void openPermissionsPage() {
        if (activePage != 4) {
            permissionsReturnPage = activePage;
        }
        rebuildPermissionsPage();
        selectPage(4);
    }

    private void refreshPermissionsIfActive() {
        if (activePage == 4 && pagePermissions != null) {
            rebuildPermissionsPage();
        }
    }

    private void selectPage(int page) {
        if (page < 0 || page > 7) {
            page = 0;
        }
        if (page == 2 && viewMode == MODE_MONITOR) {
            viewMode = MODE_SIMPLE;
            saveViewMode();
            applyMode();
        }
        activePage = page;
        if (pageMain != null) {
            pageMain.setVisibility(page == 0 ? View.VISIBLE : View.GONE);
        }
        if (pageZone != null) {
            pageZone.setVisibility(page == 1 ? View.VISIBLE : View.GONE);
        }
        if (pageBroadcast != null) {
            pageBroadcast.setVisibility(page == 2 ? View.VISIBLE : View.GONE);
        }
        if (pageSettings != null) {
            pageSettings.setVisibility(page == 3 ? View.VISIBLE : View.GONE);
        }
        if (pagePermissions != null) {
            pagePermissions.setVisibility(page == 4 ? View.VISIBLE : View.GONE);
            if (page == 4 && pagePermissions.getChildCount() == 0) {
                rebuildPermissionsPage();
            }
        }
        if (pageAutomation != null) {
            pageAutomation.setVisibility(page == 5 ? View.VISIBLE : View.GONE);
            if (page == 5 && pageAutomation.getChildCount() == 0) {
                rebuildAutomationPage();
            }
        }
        if (pageReport != null) {
            pageReport.setVisibility(page == 6 ? View.VISIBLE : View.GONE);
            if (page == 6 && pageReport.getChildCount() == 0) {
                rebuildReportPage();
            }
        }
        if (pageDiagnosis != null) {
            pageDiagnosis.setVisibility(page == 7 ? View.VISIBLE : View.GONE);
            if (page == 7 && pageDiagnosis.getChildCount() == 0) {
                rebuildDiagnosisPage();
            }
        }
        if (navP2P != null) {
            styleChip(navP2P, page == 0, "点对点");
        }
        if (navZone != null) {
            styleChip(navZone, page == 1, "域");
        }
        if (navBroadcast != null) {
            styleChip(navBroadcast, page == 2, "广播");
        }
        if (permBtn != null) {
            styleChip(permBtn, page == 4, "权限");
        }
        if (navAutomation != null) {
            styleChip(navAutomation, page == 5, "自动化");
        }
        if (navReport != null) {
            styleChip(navReport, page == 6, "报官");
        }
        if (navSettings != null) {
            styleChip(navSettings, page == 3, "设置");
        }
        if (page == 1) {
            zoneSig = "";
            refreshNow();
        }
    }

    private View buildHeader() {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);

        row.addView(new LogoView(this), new LinearLayout.LayoutParams(dpi(38), dpi(38)));

        LinearLayout titles = new LinearLayout(this);
        titles.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams tlp = margins(0, WRAP, dpi(11), 0, 0, 0);
        tlp.weight = 1f;
        row.addView(titles, tlp);

        titles.addView(text("乐桥AUDIO MIXING", 16f, FG, true));
        TextView sub = text(engine.localName() + " ✏️ · " + engine.platform(), 12f, DIM, false);
        sub.setSingleLine(true);
        // ★ 点名字就能改（用户原话：「本机id最好支持自己编辑，不排除多人用同型号设备」）
        sub.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                showRenameDialog();
            }
        });
        subLine = sub;
        titles.addView(sub);

        pill = text("搜索中…", 11.5f, DIM, false);
        pill.setPadding(dpi(10), dpi(5), dpi(10), dpi(5));
        stylePill(DIM);
        row.addView(pill);
        return row;
    }

    private View buildHintCard() {
        LinearLayout card = card();
        TextView t = text("同一 Wi-Fi 下打开这个 App，设备会自己出现 —— 不用配对、不用房间号、不用扫码。\n"
                + "📻 听广播 = 谁在广播就听谁（电脑上开着「广播我的声音」时用这个）；\n"
                + "🎧 收听 = 点对点，只收你点名的那一台（可多台混音）。\n"
                + "🔊 送声音 = 把【本机正在放的声音】送给它（音乐/视频/游戏）—— 这才是这个 App 的用法；\n"
                + "🎤 换成麦克风就是对讲（说给对面听）。\n"
                + "手机之间直连，关掉电脑照常工作。", 12f, DIM, false);
        t.setLineSpacing(dp(4), 1f);
        card.addView(t);
        return card;
    }

    /**
     * 一条「标签 + 电平条 + 说明」的行（设备卡片上的「收」/「送」）。
     *
     * <p>为什么要带文字标签：用户原话「每个设备都应当配备独立的收/送声音音频条」——
     * 光有两根条子还是分不清哪根是哪根，所以每条前面写「收」/「送」，后面写一句人话。
     */
    private LinearLayout levelRow(String tag, LevelBar bar, String tail) {
        return levelRow(tag, bar, tail, null);
    }

    /**
     * 同上的版本，但把右边那句说明的 TextView 交回给调用方，好让它每 150ms 跟着改。
     *
     * <p>★ 2026-10-16（图6）之后多了「信号」那一条（信号质量条），它的说明是动态的
     * （「78 分」/「不可测」），不能像原来那样在构造时写死。
     *
     * <p>标签宽度从 18dp 放宽到 28dp：现在会出现两个字（「信号」）。
     */
    private LinearLayout levelRow(String tag, LevelBar bar, String tail, TextView[] tailOut) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);

        TextView k = text(tag, 11.5f, DIM, true);
        row.addView(k, new LinearLayout.LayoutParams(dpi(28), WRAP));

        LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(0, dpi(10));
        blp.weight = 1f;
        row.addView(bar, blp);

        TextView t = text(tail, 10.5f, DIM, false);
        row.addView(t, margins(WRAP, WRAP, dpi(8), 0, 0, 0));
        if (tailOut != null && tailOut.length > 0) {
            tailOut[0] = t;
        }
        return row;
    }

    /**
     * 一条「标签 + 可调滑杆 + 数值」的行（设备卡片上的「我听它的」/「我送它的」）。
     *
     * <p>为什么和电平条分开两条：用户原话「我要求的是各设备<b>可调节</b>的音量条。
     * 当然现在有的显示实际音量条也不错」—— 电平条看实时、滑杆动手调，两件事不合并。
     *
     * @param recv true = 收侧增益（只乘这一路的样本）；false = 送侧增益（只缩放发给这一台的包）
     */
    private LinearLayout gainRow(final Discovery.Peer peer, String tag, final SeekBar bar,
                                 final boolean recv) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);

        TextView k = text(tag, 11f, DIM, false);
        row.addView(k, new LinearLayout.LayoutParams(dpi(52), WRAP));

        bar.setMax(200);              // 0.00 ~ 2.00，和电脑端滑杆**同一个上限**（2026-10-17 用户要求统一）
        bar.setProgress(100);
        bar.setProgressTintList(ColorStateList.valueOf(ACC));
        bar.setThumbTintList(ColorStateList.valueOf(ACC));
        LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(0, WRAP);
        blp.weight = 1f;
        row.addView(bar, blp);

        final TextView val = text("1.00", 11f, DIM, false);
        val.setGravity(Gravity.END);
        val.setTypeface(Typeface.MONOSPACE);
        val.setTag("gainVal");                 // 只是标识：这行显示的是数值
        row.addView(val, new LinearLayout.LayoutParams(dpi(38), WRAP));
        bar.setTag(val);                       // 监听器里要更新它

        bar.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override
            public void onProgressChanged(SeekBar sb, int progress, boolean fromUser) {
                float g = progress / 100f;
                Object t = sb.getTag();
                if (t instanceof TextView) {
                    setTextIfChanged((TextView) t, String.format(Locale.US, "%.2f", g));
                }
                if (fromUser && peer != null && peer.host != null && !peer.host.isEmpty()) {
                    // 立刻生效：收侧改这一路的样本增益，送侧改发给这一台的包
                    if (recv) {
                        engine.setPeerRecvGain(peer.host, g);
                    } else {
                        engine.setPeerSendGain(peer.host, g);
                    }
                }
            }

            @Override
            public void onStartTrackingTouch(SeekBar sb) {
            }

            @Override
            public void onStopTrackingTouch(SeekBar sb) {
                // ★ 2026-11-01 真机自测：拖动过程按 120ms 节流，松手时补发一次**最终值**。
                //   否则一次快速拖动的最后一个值可能被电脑端的 1.2 秒防抢挡掉，
                //   两端会停在中间值（实测松手 0.51，几秒后又弹回 1.45）。
                engine.pokeStats();
            }
        });
        return row;
    }

    /**
     * 未激活的可调音量条要和 PC 端长得一样：灰掉、不能拖、数值写「—」。
     *
     * <p>只改"表现"，不改引擎里的值 —— 链路一旦连上，下一帧 {@code sync()} 会恢复成
     * 真实值。PC 端（index.html 的 {@code gainTargetFor}）就是"没有那条路由/目标时
     * target 为 null → 滑杆 disabled"，这里用的是同一套判据。
     */
    private void styleGainBar(SeekBar bar, boolean active, float value) {
        if (bar == null) {
            return;
        }
        bar.setEnabled(active);
        bar.setAlpha(active ? 1f : 0.35f);
        Object tag = bar.getTag();
        if (tag instanceof TextView) {
            TextView shown = (TextView) tag;
            shown.setAlpha(active ? 1f : 0.35f);
            setTextIfChanged(shown, active
                    ? String.format(Locale.US, "%.2f", value) : "—");
        }
    }

    /**
     * 「送声音」按钮上的字：图标表达当前音源（🔊 本机声音 / 🎤 麦克风），后缀表达档位。
     *
     * ★ 2026-11-04（Q3 + 第 2 档）：同一颗按钮表达档位，循环 0 → 1 → 2 → 0。
     * 用户要求"别新加一排按钮"。
     */
    private static String sendChipLabel(int kind, int mode) {
        String src = (kind == AudioSend.SRC_PLAYBACK) ? "🔊" : "🎤";
        if (mode >= 2) {
            return src + " 送声中 · 手机静音";
        }
        if (mode == 1) {
            return src + " 送声中 · 外放";
        }
        return src + " 送声音";
    }

    /** 兼容旧调用：只看音源，按第 0 档文字。 */
    private static String sendChipLabel(int kind) {
        return sendChipLabel(kind, 0);
    }

    private View buildEmptyCard() {
        LinearLayout card = card();
        TextView t = text("正在搜索局域网里的设备…", 14.5f, FG, true);
        t.setGravity(Gravity.CENTER);
        card.addView(t);

        ProgressBar pb = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        pb.setIndeterminate(true);
        pb.setIndeterminateTintList(ColorStateList.valueOf(ACC));
        card.addView(pb, margins(MATCH, dpi(4), 0, dpi(14), 0, 0));

        TextView h = text("让另一台手机 / 电脑打开乐桥AUDIO MIXING，它就会自动出现在这里。", 12f, DIM, false);
        h.setGravity(Gravity.CENTER);
        card.addView(h, margins(MATCH, WRAP, 0, dpi(12), 0, 0));
        registerLong(dynLongTextViews, h);      // 教学文字：简洁档收起来

        // ★ 列表空着不等于没得听：电脑在广播时「听广播」照样能出声。
        //   真机现场最常见的就是"列表 0 台设备"，这时候必须给用户一条能走的路。
        TextView h2 = text("电脑上开着「广播我的声音」？直接点上面的「📻 听广播」就能听见 —— "
                + "不用等它出现在这个列表里。", 12f, ACC, false);
        h2.setGravity(Gravity.CENTER);
        card.addView(h2, margins(MATCH, WRAP, 0, dpi(10), 0, 0));

        TextView e = text("本机 " + engine.nodeName() + " · " + engine.localIpsText(),
                11.5f, DIM, false);
        e.setGravity(Gravity.CENTER);
        card.addView(e, margins(MATCH, WRAP, 0, dpi(6), 0, 0));
        registerLong(dynLongTextViews, e);      // 本机 IP/名字属于细节：简洁档收起来

        // ★ 2.31.5：一直收不到信标才显示（refresh() 控制可见性）。
        //   把"发了几份 / 收了几份 / 收到自己没有 / 发现端口"摆出来，一眼能分清是哪一段断了。
        discoveryNow = text("", 11f, WARN, false);
        discoveryNow.setGravity(Gravity.CENTER);
        discoveryNow.setLineSpacing(dp(3), 1f);
        discoveryNow.setTextIsSelectable(true);
        discoveryNow.setVisibility(View.GONE);
        card.addView(discoveryNow, margins(MATCH, WRAP, 0, dpi(10), 0, 0));

        // 一张小抄：列表空着时按这个顺序查（和诊断报告里的【发现自检】对得上）
        TextView tip = text("一直搜不到设备？先看上面那行自检："
                + "「收 0 / 自己 0」多半是路由器开了 AP 隔离或丢了组播 —— 换一个 Wi-Fi，"
                + "或在「⚙ 设置 → 发现」里手动填电脑 IP。点「🩺 诊断」可复制完整自检。",
                11.5f, DIM, false);
        tip.setGravity(Gravity.CENTER);
        tip.setLineSpacing(dp(3), 1f);
        card.addView(tip, margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        registerLong(dynLongTextViews, tip);    // 排查说明（原理/教程）：简洁档收起来
        return card;
    }

    private void kv(String label, String key) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        TextView k = text(label, 12f, DIM, false);
        k.setTypeface(Typeface.MONOSPACE);
        row.addView(k, new LinearLayout.LayoutParams(dpi(70), WRAP));
        TextView v = text("—", 12f, FG, false);
        v.setTypeface(Typeface.MONOSPACE);
        LinearLayout.LayoutParams vlp = margins(0, WRAP, 0, 0, 0, 0);
        vlp.weight = 1f;
        row.addView(v, vlp);
        kvValues.put(key, v);
        detailWrap.addView(row, margins(MATCH, WRAP, 0, dpi(10), 0, 0));
    }

    // ────────────────────────────── 小工具 ──────────────────────────────

    /** 一张深色圆角卡片：rgba(255,255,255,.045) 底 + 1px 白边，对齐网页版 .card。 */
    private LinearLayout card() {
        LinearLayout l = new LinearLayout(this);
        l.setOrientation(LinearLayout.VERTICAL);
        l.setBackground(roundRect(CARD_BG, dp(16), LINE, Math.max(1, dpi(1))));
        int p = dpi(14);
        l.setPadding(p, p, p, p);
        l.setLayoutParams(margins(MATCH, WRAP, 0, dpi(10), 0, 0));
        return l;
    }

    private TextView text(String s, float sizeSp, int color, boolean bold) {
        TextView t = new TextView(this);
        t.setText(Loc.tr(s));
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sizeSp);
        t.setTextColor(color);
        t.setTypeface(Typeface.create("sans-serif-medium",
                bold ? Typeface.BOLD : Typeface.NORMAL));
        return t;
    }

    private static void setTextIfChanged(TextView t, String s) {
        String cur = (t.getText() == null) ? "" : t.getText().toString();
        // ★ 2026-12-14：运行时拼出来的状态句（"正在收听 · 已挂断"）也在这里查一次字典；
        //   没有译文的原样显示，不会被吞掉。
        String next = Loc.tr((s == null) ? "" : s);
        if (!next.equals(cur)) {
            t.setText(next);
        }
    }

    private void stylePill(int color) {
        int stroke = (color & 0x00FFFFFF) | 0x59000000;   // 同色 35% 透明描边
        pill.setBackground(roundRect(Palette.PILL_BG, dp(999), stroke, Math.max(1, dpi(1))));
        pill.setTextColor(color);
    }

    /**
     * ★ 2026-11-04（A 硬规则）：广播开着时「智连」按钮置灰 + 写明原因。
     * 只改按钮可用性/透明度/文案，不碰任何路由开关（广播不碰用户已勾的选择）。
     */
    private void applySmartAvailability(TextView chip, boolean available) {
        if (chip == null) {
            return;
        }
        chip.setEnabled(available);
        chip.setAlpha(available ? 1f : 0.45f);
        chip.setText(Loc.tr(available ? "智连" : "智连·广播中不可用"));
        chip.setContentDescription(Loc.tr(available ? "智连"
                : "广播模式不能和智连组合：智连只服务具名点对点"));
    }

    /** 选中态底色：流动灯效开 = 会移动的三色渐变；关 = 静态 ACC→ACC2。 */
    private Drawable activeFill(float radiusPx, boolean half, boolean left) {
        if (Palette.flow) {
            return new FlowFillDrawable(radiusPx, half, left);
        }
        GradientDrawable d = new GradientDrawable();
        d.setOrientation(GradientDrawable.Orientation.LEFT_RIGHT);
        d.setColors(new int[]{ACC, ACC2});
        if (half) {
            setHalfCorners(d, radiusPx, left);
        } else {
            d.setCornerRadius(radiusPx);
        }
        return d;
    }

    private static void setHalfCorners(GradientDrawable d, float r, boolean left) {
        if (left) {
            d.setCornerRadii(new float[]{r, r, 0, 0, 0, 0, r, r});
        } else {
            d.setCornerRadii(new float[]{0, 0, r, r, r, r, 0, 0});
        }
    }

    /** ★ 2.59：半边按键（声源格左/右半）初始文本视图。 */
    private TextView halfChip(String label) {
        TextView t = new TextView(this);
        t.setText(Loc.tr(label == null ? "" : label));
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 10.5f);
        t.setGravity(Gravity.CENTER);
        t.setTypeface(Typeface.create("sans-serif-medium", Typeface.BOLD));
        t.setSingleLine(true);
        t.setPadding(dpi(1), 0, dpi(1), 0);
        return t;
    }

    /** 半边按键样式：选中的半边亮（流动渐变），未选中半边透明底细描边。 */
    private void styleHalfChip(TextView v, boolean on, String label, boolean left) {
        if (v == null) {
            return;
        }
        float r = dp(11);
        if (on) {
            Drawable fill = activeFill(r, true, left);
            if (Palette.flow) {
                v.setBackground(fill);
            } else {
                v.setBackground(new RippleDrawable(ColorStateList.valueOf(Palette.RIPPLE), fill, null));
            }
            v.setTextColor(ON_TEXT);
        } else {
            GradientDrawable d = new GradientDrawable();
            d.setColor(Palette.INPUT_BG);
            d.setStroke(Math.max(1, dpi(1)), LINE);
            setHalfCorners(d, r, left);
            v.setBackground(new RippleDrawable(ColorStateList.valueOf(Palette.RIPPLE), d, null));
            v.setTextColor(DIM);
        }
        setTextIfChanged(v, label);
    }

    /** 开关按钮：关 = 透明底 + 细描边；开 = 渐变实底（流动灯效开时动态流动）。 */
    private void styleChip(TextView v, boolean on, String label) {
        if (v == null) {
            return;
        }
        if (on) {
            Drawable fill = activeFill(dp(11), false, true);
            if (Palette.flow) {
                v.setBackground(fill);
            } else {
                v.setBackground(new RippleDrawable(ColorStateList.valueOf(Palette.RIPPLE), fill, null));
            }
            v.setTextColor(ON_TEXT);
        } else {
            GradientDrawable d = new GradientDrawable();
            d.setCornerRadius(dp(11));
            d.setColor(Palette.INPUT_BG);
            d.setStroke(Math.max(1, dpi(1)), LINE);
            v.setTextColor(DIM);
            v.setBackground(new RippleDrawable(ColorStateList.valueOf(Palette.RIPPLE), d, null));
        }
        setTextIfChanged(v, label);
    }

    /** radius / strokeWidth 都按像素算（GradientDrawable 的单位就是 px），调用处用 dp() 换算。 */
    private static GradientDrawable roundRect(int fill, float radiusPx, int stroke, int strokePx) {
        GradientDrawable d = new GradientDrawable();
        d.setShape(GradientDrawable.RECTANGLE);
        d.setColor(fill);
        d.setCornerRadius(radiusPx);
        if (strokePx > 0) {
            d.setStroke(strokePx, stroke);
        }
        return d;
    }

    private LinearLayout.LayoutParams margins(int w, int h, int l, int t, int r, int b) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(w, h);
        p.leftMargin = l;
        p.topMargin = t;
        p.rightMargin = r;
        p.bottomMargin = b;
        return p;
    }

    /** ★ 2.69：输入框统一成现代圆角样式（聚焦时主题色描边），不再用系统默认下划线输入框。 */
    private void styleInput(EditText et) {
        if (et == null) {
            return;
        }
        StateListDrawable states = new StateListDrawable();
        states.addState(new int[]{android.R.attr.state_focused},
                roundRect(Palette.INPUT_BG, dp(12), ACC, Math.max(1, dpi(1.5f))));
        states.addState(new int[]{},
                roundRect(Palette.INPUT_BG, dp(12), LINE, Math.max(1, dpi(1))));
        et.setBackground(states);
        et.setTextColor(FG);
        et.setHintTextColor(DIM);
        et.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f);
        et.setPadding(dpi(12), dpi(8), dpi(12), dpi(8));
        et.setSingleLine(true);
    }

    /** ★ 2.69：带现代样式的单行输入框。 */
    private EditText inputBox(String hint, int inputType) {
        EditText et = new EditText(this);
        et.setInputType(inputType);
        et.setHint(Loc.tr(hint));
        styleInput(et);
        return et;
    }

    /** ★ 2.69：统一现代对话框外观（居中圆角大卡片 + 最大宽度限制 + 统一遮罩）。 */
    private void showModernDialog(final Dialog d, LinearLayout box, float maxWidthDp) {
        showModernDialog(d, box, maxWidthDp, false);
    }

    private void showModernDialog(final Dialog d, LinearLayout box, float maxWidthDp, boolean showKeyboard) {
        box.setBackground(roundRect(Palette.dialogBg(), dp(22), LINE, Math.max(1, dpi(1))));
        int pad = dpi(18);
        box.setPadding(pad, pad, pad, pad);
        box.setElevation(dp(14));
        d.setContentView(box);
        Window dw = d.getWindow();
        if (dw != null) {
            dw.setBackgroundDrawable(new ColorDrawable(0));
            dw.addFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND);
            dw.setDimAmount(0.68f);
            dw.setGravity(Gravity.CENTER);
            int sw = getResources().getDisplayMetrics().widthPixels;
            int w = Math.max(dpi(240), Math.min(sw - dpi(28), dpi(maxWidthDp)));
            dw.setLayout(w, WRAP);
            if (showKeyboard) {
                // 弹出键盘：改名是个纯输入动作，用户不该再点一次输入框
                dw.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_VISIBLE);
            }
        }
        d.show();
    }

    private float dp(float v) {
        return TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics());
    }

    private int dpi(float v) {
        return Math.round(dp(v));
    }

    // ★ 2.67：平板自适应布局 —— 以最小宽度 600dp 区分平板与手机（横竖屏都稳定）。

    /** 设备卡片每行列数：手机 1 列；平板竖屏 2 列、横屏 3 列。 */
    private int gridColumns() {
        android.content.res.Configuration cfg = getResources().getConfiguration();
        if (cfg.smallestScreenWidthDp < 600 || cfg.screenWidthDp < 600) {
            return 1;
        }
        return cfg.screenWidthDp > cfg.screenHeightDp ? 3 : 2;
    }

    /** 顶部按键排布：0 = 手机 3×3；1 = 平板竖屏 2 排；2 = 平板横屏 1 排。 */
    private int matrixLayoutMode() {
        android.content.res.Configuration cfg = getResources().getConfiguration();
        if (cfg.smallestScreenWidthDp < 600) {
            return 0;
        }
        return cfg.screenWidthDp > cfg.screenHeightDp ? 2 : 1;
    }

    // ────────────────────────────── 一行设备 ──────────────────────────────

    private final class PeerRow {
        final Discovery.Peer peer;
        final LinearLayout card;
        final TextView name;
        final TextView meta;
        final TextView state;
        final TextView listenChip;
        final TextView sendChip;
        /** ★ 2026-10-18 第 6 条：这台设备的「智连」（默认关；只自动开"听"）。 */
        final TextView smartChip;
        /** 「收」电平条：我从它收到多少（= 音量大小）。 */
        final LevelBar recvLevel;
        /** 「送」电平条：我送给它多少（逐目标统计，见 SendFanout）（= 音量大小）。 */
        final LevelBar sendLevel;
        /** ★ 「信号」条：这一路的链路质量（见 Engine.peerQualityFor）。 */
        final LevelBar signalLevel;
        /** 「信号」条右边那句动态说明（「78 分」/「不可测」）。 */
        final TextView signalTail;
        /** 「收」「送」两条右边那句动态说明（「声音大小 43%」）。 */
        final TextView recvTail;
        final TextView sendTail;
        /** ★ 「我听它的」可调滑杆（收侧增益，只影响这一路）。 */
        final SeekBar recvGainBar;
        /** ★ 「我送它的」可调滑杆（送侧逐目标增益）。 */
        final SeekBar sendGainBar;
        /** ★ 「对方：…」那一行（两台设备互报的统计）。 */
        final TextView peerLine;
        private boolean styledOnce;
        private boolean styledListen;
        private boolean styledSend;
        private boolean styledSmart;
        // ★ 2026-11-04（A 硬规则）：广播开着时「智连」不可用；记住上次的可用状态，
        //   只在变化时改按钮，避免每 150ms 反复 setAlpha/setEnabled。
        private boolean styledSmartAvail = true;
        private int styledSrc = -1;
        /** ★ 2026-11-04（Q3）：这颗按钮上一次显示的档位（0/1/2），只在变化时重建。 */
        private int styledSendMode = -1;

        PeerRow(Discovery.Peer p) {
            this.peer = p;
            final boolean compact = gridColumns() > 1;   // ★ 2.67：平板多列卡片（更窄）
            card = card();
            if (compact) {
                card.setPadding(dpi(12), dpi(11), dpi(12), dpi(11));
            }

            if (compact) {
                // ★ 2.67：多列卡片宽度有限 —— 状态和名字同一行、平台/IP 单独一行整行显示，
                //   避免长状态（「收听中…（还没收到包）」）把设备信息列挤没。
                LinearLayout top = new LinearLayout(MainActivity.this);
                top.setOrientation(LinearLayout.HORIZONTAL);
                top.setGravity(Gravity.CENTER_VERTICAL);
                name = text(p.label(), 15f, FG, true);
                name.setSingleLine(true);
                name.setEllipsize(android.text.TextUtils.TruncateAt.END);
                LinearLayout.LayoutParams nlp = margins(0, WRAP, 0, 0, 0, 0);
                nlp.weight = 1f;
                top.addView(name, nlp);
                state = text("", 12f, OK, true);
                state.setSingleLine(true);
                top.addView(state, margins(WRAP, WRAP, dpi(8), 0, 0, 0));
                card.addView(top);
                meta = text(metaText(p), 12f, DIM, false);
                meta.setSingleLine(true);
                meta.setEllipsize(android.text.TextUtils.TruncateAt.END);
                card.addView(meta, margins(MATCH, WRAP, 0, dpi(1), 0, 0));
            } else {
                LinearLayout head = new LinearLayout(MainActivity.this);
                head.setOrientation(LinearLayout.HORIZONTAL);
                head.setGravity(Gravity.CENTER_VERTICAL);

                LinearLayout col = new LinearLayout(MainActivity.this);
                col.setOrientation(LinearLayout.VERTICAL);
                LinearLayout.LayoutParams clp = margins(0, WRAP, 0, 0, 0, 0);
                clp.weight = 1f;
                head.addView(col, clp);

                name = text(p.label(), 15.5f, FG, true);
                name.setSingleLine(true);
                col.addView(name);
                meta = text(metaText(p), 12f, DIM, false);
                meta.setSingleLine(true);
                col.addView(meta);

                state = text("", 12f, OK, true);
                head.addView(state, margins(WRAP, WRAP, dpi(8), 0, 0, 0));
                card.addView(head);
            }

            // ★ 两条独立电平条（收 / 送）—— 用户原话：
            //   「每个设备都应当配备独立的收/送声音音频条」。原来只有一条，看不出是收还是送。
            // ★ 2026-10-16 用户（图6）之后这两条的右边写**音量百分比**（不再是"我从它收到
            //   多少"这种说明），因为它们现在就是"音量显示条"。
            TextView[] recvTailOut = new TextView[1];
            recvLevel = new LevelBar(MainActivity.this, Math.max(2, dpi(3)));
            card.addView(levelRow("收", recvLevel, "没有在收", recvTailOut),
                    margins(MATCH, WRAP, 0, compact ? dpi(8) : dpi(11), 0, 0));
            recvTail = recvTailOut[0];
            TextView[] sendTailOut = new TextView[1];
            sendLevel = new LevelBar(MainActivity.this, Math.max(2, dpi(3)));
            card.addView(levelRow("送", sendLevel, "没有在送", sendTailOut),
                    margins(MATCH, WRAP, 0, compact ? dpi(4) : dpi(5), 0, 0));
            sendTail = sendTailOut[0];

            // ★ 2026-10-16 用户（图6）：「电脑手机现在都只有"送""收"两个条，现在定义为
            //   音量显示条。并添加一个信号质量条。」——前两条本来就是**峰值**（音量），
            //   这里补上第三条：信号质量。它只用实测计数器算（丢包比例 + 缓冲深度），
            //   测不到就如实写"不可测"，不编一个分数。
            TextView[] signalTailOut = new TextView[1];
            signalLevel = new LevelBar(MainActivity.this, Math.max(2, dpi(3)));
            card.addView(levelRow("信号", signalLevel, "—", signalTailOut),
                    margins(MATCH, WRAP, 0, compact ? dpi(4) : dpi(5), 0, 0));
            signalTail = signalTailOut[0];

            // ★★ 可调音量条（用户原话：「我要求的是各设备【可调节】的音量条。
            //    当然现在有的显示实际音量条也不错」）—— 电平条保留，旁边再加一条可调滑杆。
            //    两条滑杆控制的都是【我们这一层】的增益：
            //      · 我听它的 → 只乘这一路的样本（AudioRecv.Stream.gain）
            //      · 我送它的 → 只缩放发给这一台的那份包（SendFanout.Target.gain）
            //    都不碰手机系统音量。
            recvGainBar = new SeekBar(MainActivity.this);
            card.addView(gainRow(p, "我听它的", recvGainBar, true),
                    margins(MATCH, WRAP, 0, compact ? dpi(6) : dpi(9), 0, 0));
            sendGainBar = new SeekBar(MainActivity.this);
            card.addView(gainRow(p, "我送它的", sendGainBar, false),
                    margins(MATCH, WRAP, 0, compact ? dpi(3) : dpi(4), 0, 0));

            // ★ 「对方」那一行：两台设备互报的结果。用户原话是"不知道是哪一端没在发"，
            //   这一行就是答案 —— 对方自己说它有没有在发、它收了我多少。
            //   放宽在电平条下面（而不是塞进右上角），因为这句话有时候要换行。
            peerLine = text("", 11.5f, DIM, false);
            peerLine.setLineSpacing(dp(3), 1f);
            peerLine.setVisibility(View.GONE);
            card.addView(peerLine, margins(MATCH, WRAP, 0, compact ? dpi(6) : dpi(9), 0, 0));

            listenChip = chip("🎧 收听");
            listenChip.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    onListenClick(peer);
                }
            });

            sendChip = chip(sendChipLabel(engine.sourceKind()));
            sendChip.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    onSendClick(peer);
                }
            });
            // ★ 2026-11-04（第 4 条 + 第 2 档）：长按把三档顺序、静音语义、还原路径
            //   与副作用一次说全 —— 用户明确要求"详情/长按里写清"。
            sendChip.setOnLongClickListener(new View.OnLongClickListener() {
                @Override
                public boolean onLongClick(View v) {
                    toast("送声音按一下换一档：0 停止 → 2 送声+手机静音（默认，走无线调试 shell 采音免弹窗）"
                            + " → 1 送声+外放 → 0。" + Engine.SEND_MODE_SILENT_NOTE);
                    return true;
                }
            });

            // ★ 2026-10-18 用户第 6 条：第 4 颗按钮「智连」，**默认关闭**。
            //   手机端**只**自动开"听"（用户原话「手机端只能自动开启'听'，为了用户安全考虑」）——
            //   开了之后：这台设备送声音过来，本机自动开始收听它。
            //   绝不自动替本机往外送声音（那是把话筒往别人耳朵里塞，必须自己点）。
            smartChip = chip("智连");
            smartChip.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    // ★ 广播和智连不能组合：点击时再挡一次（即使按钮因刷新延迟还亮着）。
                    if (engine.isBroadcasting()) {
                        toast("广播模式不能和智连组合：智连只服务具名点对点。请先关闭广播。");
                        return;
                    }
                    if (Engine.isPublicZonePeer(peer) && !engine.isSmart(peer.host)) {
                        toast("「" + peer.label() + "」已开启域：点对点与广播不可用，请在「域」里互通");
                        return;
                    }
                    if (engine.localPublicZone() && !engine.isSmart(peer.host)) {
                        toast("本机在域中：点对点与广播不可用，请先在「域」分区关闭域");
                        return;
                    }
                    boolean on = engine.toggleSmart(peer.host);
                    toast(on ? ("已开「智连」：" + peer.label() + " 与本机相互智连（双向自动收听，对端无需再开）")
                             : ("已关「智连」：" + peer.label() + " 以后要自己点「🎧 收听」"));
                    refreshNow();
                }
            });

            if (compact) {
                // ★ 2.67：平板多列时卡片变窄 —— 三颗按键分两排（收听 + 送声音 / 智连），
                //   字号与高度略收，长文案「送声中 · 手机静音」也能完整显示。
                listenChip.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
                sendChip.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
                smartChip.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
                LinearLayout topBtns = new LinearLayout(MainActivity.this);
                topBtns.setOrientation(LinearLayout.HORIZONTAL);
                LinearLayout.LayoutParams llp = margins(0, dpi(38), dpi(6), 0, 0, 0);
                llp.weight = 1f;
                topBtns.addView(listenChip, llp);
                LinearLayout.LayoutParams slp = margins(0, dpi(38), 0, 0, 0, 0);
                slp.weight = 1f;
                topBtns.addView(sendChip, slp);
                card.addView(topBtns, margins(MATCH, WRAP, 0, dpi(9), 0, 0));

                LinearLayout bottomBtns = new LinearLayout(MainActivity.this);
                bottomBtns.setOrientation(LinearLayout.HORIZONTAL);
                LinearLayout.LayoutParams mlp = margins(0, dpi(36), 0, 0, 0, 0);
                mlp.weight = 1f;
                bottomBtns.addView(smartChip, mlp);
                card.addView(bottomBtns, margins(MATCH, WRAP, 0, dpi(6), 0, 0));
            } else {
                LinearLayout btns = new LinearLayout(MainActivity.this);
                btns.setOrientation(LinearLayout.HORIZONTAL);
                LinearLayout.LayoutParams llp = margins(0, dpi(44), 0, 0, 0, 0);
                llp.weight = 1f;
                btns.addView(listenChip, llp);
                LinearLayout.LayoutParams slp = margins(0, dpi(44), dpi(8), 0, 0, 0);
                slp.weight = 1f;
                btns.addView(sendChip, slp);
                LinearLayout.LayoutParams mlp = margins(0, dpi(44), dpi(8), 0, 0, 0);
                mlp.weight = 1f;
                btns.addView(smartChip, mlp);
                card.addView(btns, margins(MATCH, WRAP, 0, dpi(12), 0, 0));
            }
            sync();
        }

        void sync() {
            boolean listen = engine.isListening(peer);
            boolean send = engine.isSending(peer);
            // 按钮上的图标直接表达"送的是什么"：🔊 本机声音 / 🎤 麦克风。
            int src = engine.sourceKind();
            // ★ 2026-11-04（Q3）：档位只对"正在送这台"有意义；没送时显示第 0 档的文字。
            int sendMode = send ? engine.sendMode() : 0;
            boolean smart = engine.isSmart(peer.host);
            // ★ 2026-11-04（A 硬规则）：广播模式和智连不能组合。广播开着时按钮置灰、
            //   文案写"广播中不可用"，点击给出原因；关掉广播立刻恢复。UI 和引擎双保险
            //   （引擎 setSmart 也会拒绝，防止旧界面绕过）。
            boolean smartAvail = !engine.isBroadcasting();
            if (!styledOnce) {
                styledOnce = true;
                styledListen = listen;
                styledSend = send;
                styledSrc = src;
                styledSendMode = sendMode;
                styledSmart = smart;
                styledSmartAvail = smartAvail;
                styleChip(listenChip, listen, "🎧 收听");
                styleChip(sendChip, send, sendChipLabel(src, sendMode));
                styleChip(smartChip, smart, "智连");
                applySmartAvailability(smartChip, smartAvail);
            } else {
                if (listen != styledListen) {
                    styledListen = listen;
                    styleChip(listenChip, listen, "🎧 收听");
                }
                if (send != styledSend || src != styledSrc || sendMode != styledSendMode) {
                    styledSend = send;
                    styledSrc = src;
                    styledSendMode = sendMode;
                    styleChip(sendChip, send, sendChipLabel(src, sendMode));
                }
                if (smart != styledSmart) {
                    styledSmart = smart;
                    styleChip(smartChip, smart, "智连");
                }
                if (smartAvail != styledSmartAvail) {
                    styledSmartAvail = smartAvail;
                    applySmartAvailability(smartChip, smartAvail);
                }
            }

            // ★ 2.72（用户第 2 条）：只有「公域」的对方设备不能在点对点里操作；
            //   私域设备允许点对点。按钮置灰（透明度 0.35）、点不上；
            //   如果某条点对点连接早就存在（对方后来才进公域），保留那颗亮着的按钮以便用户断开它。
            final boolean peerZone = Engine.isPublicZonePeer(peer);
            applyChipEnabled(listenChip, !(peerZone && !listen));
            applyChipEnabled(sendChip, !(peerZone && !send));
            applyChipEnabled(smartChip, smartAvail && !(peerZone && !smart));

            // ★ 这里**故意没有**"广播开着就把逐台按钮变灰"那套 —— 用户明确否了：
            //   「广播是和路由独立开的…也不能对特定设备关闭听」。广播不碰任何一条路由的开关。
            //   （卡片上按钮的亮/暗只反映用户自己勾过的选择；见 Engine.isSending。）

            // ★ 两条电平条各画各的（用户要的"每个设备独立的收/送音频条"）：
            //   「收」= 我从它收到多少（对方那一路的收包电平，不是混音总值）；
            //   「送」= 我送给它多少（SendFanout 逐目标统计，这一路发不出去它会自己塌下去）。
            //   ★ 2026-10-16：广播开着时**每一台都真的在收到我的声音**（电台式），
            //     所以这条音量条不能只看"用户有没有单独勾过它" —— 那样会显示 0 而其实在送。
            //     按钮的亮/暗仍然只反映用户自己的勾选（广播不点亮卡片），这两件事分开。
            boolean broadcasting = engine.isBroadcasting();
            boolean getsMySound = send || broadcasting;
            float recvPeak = listen ? engine.recvPeakFor(peer.host) : 0f;
            float sendPeak = getsMySound ? engine.sendPeakFor(peer.host) : 0f;
            recvLevel.setLevel(recvPeak);
            sendLevel.setLevel(sendPeak);
            // 「音量显示条」：右边写清楚这一条现在是多少 dB 平量的百分比。0 就是真没有声音
            // （不是"没在收"）—— 点了收听但对方没送声音时也走这一句，和电脑端的口径一致。
            setTextIfChanged(recvTail, recvPeak > 0.001f
                    ? ("声音大小 " + Math.round(recvPeak * 100) + "%")
                    : (listen ? "收到的是静音" : "没有在收"));
            setTextIfChanged(sendTail, sendPeak > 0.001f
                    ? ("声音大小 " + Math.round(sendPeak * 100) + "%")
                    : (getsMySound ? "送出去的是静音" : "没有在送"));
            // ★ 第三条：信号质量。只用实测计数器算；没有依据时（还没收到过它的包）
            //   条子留空、右边写"不可测" —— 不拿一个 0 冒充"链路很差"。
            int quality = engine.peerQualityFor(peer.host);
            if (quality < 0) {
                signalLevel.setLevel(0f);
                setTextIfChanged(signalTail, "还没收到它的心跳");
            } else {
                signalLevel.setLevel(quality / 100f);
                // ★ 2026-10-16 用户（图1）：「虽然二者没有收发声音，但是设备间信号应当存在」——
                //   没有音频流时这一格也要有读数（链路一直在）。右边那句话还必须说清
                //   这个分是拿什么量出来的：正在收它的声音 / 只是"在线"（心跳）。
                setTextIfChanged(signalTail, quality + " 分 · "
                        + (engine.recvReceivingFrom(peer.host) ? "正在收声音" : "在线"));
            }

            // ★ 两条可调滑杆跟着引擎里的真实值走（对方重新上线、接收器重建之后不会"跳回 1.00"）；
            //   正在被用户拖的那条不动（否则会跟手指打架）。
            float recvGain = engine.peerRecvGain(peer.host);
            float sendGain = engine.peerSendGain(peer.host);
            if (recvGainBar != null && !recvGainBar.isPressed()) {
                int want = Math.round(recvGain * 100);
                if (recvGainBar.getProgress() != want) {
                    recvGainBar.setProgress(want);
                }
            }
            if (sendGainBar != null && !sendGainBar.isPressed()) {
                int want = Math.round(sendGain * 100);
                if (sendGainBar.getProgress() != want) {
                    sendGainBar.setProgress(want);
                }
            }
            // ★ 2026-11-01 用户：「未激活的音量条应该像 PC 端一样是灰色的，手机端依旧是可调」。
            //   PC 端的判据是"这条链路现在有没有对象"：没有路由就灰掉、写「—」、不能拖。
            //   手机照抄同一套：
            //     · 我听它的 —— 只有真的有一条"它→我"的收听才可调；
            //     · 我送它的 —— 只有真的在送它（或广播覆盖到它）才可调。
            //   不能只看"这台设备在线"，否则会出现"调了一个根本不存在的音量"。
            styleGainBar(recvGainBar, listen, recvGain);
            styleGainBar(sendGainBar, getsMySound, sendGain);

            String st;
            int color;
            // ★ 「实际生效状态」：点了「收听」不等于真的在收 —— 用户说的"路由模式和广播模式
            //   混淆"就出在这里。所以这里区分三种：真的在收 / 点了但没收到包 / 没在听。
            //   （broadcasting 上面算音量条时已经取过一次，这里不再查第二遍。）
            boolean reallyReceiving = listen && engine.recvReceivingFrom(peer.host);
            if (peerZone && !listen && !send) {
                st = "在域 · 点对点与广播不可用";
                color = WARN;
            } else if (listen && send) {
                st = "收听✓ + 送声·" + AudioSend.sourceShortName(engine.activeSourceKind())
                        + (broadcasting ? "（广播）" : "");
                color = OK;
            } else if (listen) {
                st = reallyReceiving ? "收听中 ✓ 正在收" : "收听中…（还没收到包）";
                color = reallyReceiving ? OK : WARN;
            } else if (send) {
                // 送声时把音源也写在状态里：用户一眼就知道送出去的是本机声音还是他说话
                st = "送声·" + AudioSend.sourceShortName(engine.activeSourceKind())
                        + (broadcasting ? "（广播）" : "");
                color = WARN;
            } else if (peer.busy) {
                st = "对端忙";
                color = WARN;
            } else {
                st = "";
                color = DIM;
            }
            setTextIfChanged(state, st);
            state.setTextColor(color);

            setTextIfChanged(name, peer.label());
            setTextIfChanged(meta, metaText(peer));

            // ★ 「对方：已发 5938 包 / 11.0 MB · 正在发 ✓」/「没在发 ✗」那一行。
            //   只在有「收听/送声音」关系时显示：没关系时对方本来就不会回话，
            //   显示了反而让人以为"对方坏了"。
            //   ★ 三档差异：简洁档不显示（"打开就知道点哪里"），详细/监控档显示。
            if ((listen || send) && viewMode != MODE_SIMPLE) {
                long nowMs = SystemClock.elapsedRealtime();
                Diagnosis.PeerStats ps = engine.peerStats(peer.host);
                setTextIfChanged(peerLine, Diagnosis.cardLine(ps, nowMs));
                // 颜色也表达结论：绿=对面在发、黄=对面没在发、灰=还没回话/已过期。
                int pc = DIM;
                if (ps != null && ps.fresh(nowMs)) {
                    pc = ps.sending ? OK : WARN;
                }
                if (peerLine.getCurrentTextColor() != pc) {
                    peerLine.setTextColor(pc);
                }
                peerLine.setVisibility(View.VISIBLE);
            } else {
                peerLine.setVisibility(View.GONE);
            }
        }
    }

    private static String metaText(Discovery.Peer p) {
        StringBuilder sb = new StringBuilder();
        String plat = (p.platform == null || p.platform.isEmpty()) ? "未知平台" : p.platform;
        sb.append(plat);
        if (p.host != null && !p.host.isEmpty()) {
            sb.append(" · ").append(p.host);
        }
        if (p.webPort > 0) {
            sb.append(" · 有网页面板");
        }
        return sb.toString();
    }

    private TextView chip(String label) {
        TextView t = text(label, 14.5f, DIM, true);
        t.setGravity(Gravity.CENTER);
        t.setClickable(true);
        t.setFocusable(true);
        styleChip(t, false, Loc.tr(label));
        return t;
    }

    /** ★ 2.71：置灰/恢复一颗芯片（只在实际变化时改，避免 150ms 刷新反复 invalidate）。 */
    private static void applyChipEnabled(TextView chip, boolean enabled) {
        if (chip == null) {
            return;
        }
        float wantAlpha = enabled ? 1f : 0.35f;
        if (chip.isEnabled() != enabled) {
            chip.setEnabled(enabled);
        }
        if (Math.abs(chip.getAlpha() - wantAlpha) > 0.01f) {
            chip.setAlpha(wantAlpha);
        }
    }

    // ────────────────────────────── 自绘小控件 ──────────────────────────────

    /** 电平条：22 段小方块，从青到绿，和网页版那排竖条一个观感。 */
    private static final class LevelBar extends View {
        private static final int SEG = 22;
        private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final int gap;
        private float shown;

        LevelBar(Context c, int gapPx) {
            super(c);
            gap = gapPx;
        }

        void setLevel(float v) {
            if (Float.isNaN(v) || v < 0f) {
                v = 0f;
            }
            if (v > 1f) {
                v = 1f;
            }
            // 快起慢落：真实电平表都是这个观感，否则 150ms 一刷会闪得看不清。
            shown = Math.max(v, shown * 0.72f);
            invalidate();
        }

        @Override
        protected void onDraw(Canvas cv) {
            float w = getWidth();
            float h = getHeight();
            if (w <= 0 || h <= 0) {
                return;
            }
            float segW = (w - gap * (SEG - 1)) / SEG;
            if (segW <= 0) {
                segW = w / SEG;
            }
            int lit = Math.round(shown * SEG);
            for (int i = 0; i < SEG; i++) {
                float left = i * (segW + gap);
                p.setColor(i < lit ? blend(ACC, OK, i / (float) (SEG - 1)) : TRACK);
                cv.drawRoundRect(left, 0, left + segW, h, h / 2f, h / 2f, p);
            }
        }

        private static int blend(int a, int b, float t) {
            int ar = (a >> 16) & 0xFF, ag = (a >> 8) & 0xFF, ab = a & 0xFF;
            int br = (b >> 16) & 0xFF, bg = (b >> 8) & 0xFF, bb = b & 0xFF;
            return 0xFF000000
                    | ((int) (ar + (br - ar) * t) << 16)
                    | ((int) (ag + (bg - ag) * t) << 8)
                    | (int) (ab + (bb - ab) * t);
        }
    }

    /**
     * 顶部左上角那枚角标：蓝色渐变圆角方块 + 白色「A」。
     *
     * <p>★ 2026-10-18 用户：「现在这个版本的手机版，左上角角标还没有更换」。
     * 上一轮只换了**桌面上那个启动图标**（mipmap 里的 ic_launcher）和电脑端/网页上的方块，
     * 手机 App 界面里这枚角标画的还是旧标识那四条音频柱 —— 里外就对不上，正是用户图3 说的那件事。
     * 现在这里画的就是同一套东西：140° 蓝色渐变（{@link #ACC} → {@link #ACC2}）圆角方块 + 白 A，
     * 和 exe 图标、APK 图标、电脑面板、监控窗逐字一致。
     */
    private static final class LogoView extends View {
        private final Paint box = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint glyph = new Paint(Paint.ANTI_ALIAS_FLAG);

        LogoView(Context c) {
            super(c);
            glyph.setColor(ON_TEXT);
            glyph.setTypeface(Typeface.create(Typeface.DEFAULT, Typeface.BOLD));
            glyph.setTextAlign(Paint.Align.CENTER);
        }

        @Override
        protected void onDraw(Canvas cv) {
            float w = getWidth();
            float h = getHeight();
            if (w <= 0 || h <= 0) {
                return;
            }
            box.setShader(new LinearGradient(0, 0, w, h, ACC, ACC2, Shader.TileMode.CLAMP));
            cv.drawRoundRect(0, 0, w, h, w * 0.30f, w * 0.30f, box);
            // 字号按边长走；竖直居中必须用 FontMetrics 算基线 —— 直接把基线设成 h/2
            // 会偏上一截（字形只在基线以上，ascent/descent 才是它真正占的高度）。
            glyph.setTextSize(h * 0.62f);
            Paint.FontMetrics fm = glyph.getFontMetrics();
            float baseline = h / 2f - (fm.ascent + fm.descent) / 2f;
            cv.drawText("A", w / 2f, baseline, glyph);
        }
    }

    /**
     * ★ 2.59：流动灯效的选中态填充（对齐电脑端 active/primary 按钮的移动渐变）。
     * 颜色取 {@link Palette#flowColor1/2/3}，周期取 flow_speed；关闭流动灯效时不会创建本类。
     */
    private static final class FlowFillDrawable extends Drawable {
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Path path = new Path();
        private final RectF rect = new RectF();
        private final float radius;
        private final boolean half;
        private final boolean left;
        private final Runnable tick = new Runnable() {
            @Override
            public void run() {
                invalidateSelf();
            }
        };

        FlowFillDrawable(float radius, boolean half, boolean left) {
            this.radius = radius;
            this.half = half;
            this.left = left;
        }

        @Override
        public void draw(Canvas c) {
            int w = getBounds().width();
            int h = getBounds().height();
            if (w <= 0 || h <= 0) {
                return;
            }
            rect.set(getBounds());
            float r = radius;
            float[] radii;
            if (half) {
                radii = left ? new float[]{r, r, 0, 0, 0, 0, r, r}
                             : new float[]{0, 0, r, r, r, r, 0, 0};
            } else {
                radii = new float[]{r, r, r, r, r, r, r, r};
            }
            path.reset();
            path.addRoundRect(rect, radii, Path.Direction.CW);
            int c1 = Palette.flowColor1();
            int c2 = Palette.flowColor2();
            int c3 = Palette.flowColor3();
            if (Palette.flow) {
                long period = Palette.flowPeriodMs();
                float phase = (SystemClock.uptimeMillis() % period) / (float) period;
                float span = w * 2f;
                float start = -phase * span;
                paint.setShader(new LinearGradient(start, 0, start + span, 0,
                        new int[]{c1, c2, c3, c1}, new float[]{0f, 0.33f, 0.66f, 1f},
                        Shader.TileMode.CLAMP));
                c.drawPath(path, paint);
                if (isVisible() && getCallback() != null) {
                    unscheduleSelf(tick);
                    scheduleSelf(tick, SystemClock.uptimeMillis() + 60L);
                }
            } else {
                paint.setShader(new LinearGradient(0, 0, w, 0, c1, c2, Shader.TileMode.CLAMP));
                c.drawPath(path, paint);
            }
        }

        @Override
        public boolean setVisible(boolean visible, boolean restart) {
            boolean changed = super.setVisible(visible, restart);
            unscheduleSelf(tick);
            if (visible && Palette.flow && getCallback() != null) {
                scheduleSelf(tick, SystemClock.uptimeMillis() + 60L);
            }
            return changed;
        }

        @Override
        public void setAlpha(int alpha) {
        }

        @Override
        public void setColorFilter(ColorFilter cf) {
        }

        @Override
        public int getOpacity() {
            return PixelFormat.TRANSLUCENT;
        }
    }

    /**
     * 页面底色：深蓝黑 + 顶部偏蓝、右下偏紫两团辉光（网页版的 CSS 渐变用 Canvas 重画）。
     * ★ 2.59：流动灯效开启时再叠三团跟电脑端同款、随时间缓慢移动的柔光。
     */
    private static final class PageBg extends Drawable {
        private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Runnable tick = new Runnable() {
            @Override
            public void run() {
                invalidateSelf();
            }
        };

        private void blob(Canvas c, int w, int h, float cx, float cy, float rad, int color, int alpha) {
            p.setShader(new RadialGradient(cx, cy, Math.max(1f, rad),
                    Palette.withAlpha(color, alpha), Palette.withAlpha(color, 0),
                    Shader.TileMode.CLAMP));
            c.drawRect(0, 0, w, h, p);
        }

        @Override
        public void draw(Canvas c) {
            int w = getBounds().width();
            int h = getBounds().height();
            if (w <= 0 || h <= 0) {
                return;
            }
            c.drawColor(BG);
            p.setShader(new RadialGradient(w * 0.5f, -h * 0.10f, Math.max(1f, w * 0.78f),
                    Palette.GLOW1, Palette.fade(Palette.GLOW1), Shader.TileMode.CLAMP));
            c.drawRect(0, 0, w, h, p);
            p.setShader(new RadialGradient(w * 1.10f, h * 1.10f, Math.max(1f, w * 0.72f),
                    Palette.GLOW2, Palette.fade(Palette.GLOW2), Shader.TileMode.CLAMP));
            c.drawRect(0, 0, w, h, p);
            if (Palette.flow) {
                long period = Palette.flowPeriodMs();
                double a = ((SystemClock.uptimeMillis() % period) / (double) period) * Math.PI * 2.0;
                int light = Palette.light ? 1 : 0;
                blob(c, w, h, w * (0.30f + 0.24f * (float) Math.sin(a)),
                        h * (0.16f + 0.18f * (float) Math.cos(a)), w * 0.72f,
                        Palette.flowColor1(), light == 1 ? 0x30 : 0x58);
                blob(c, w, h, w * (0.80f - 0.22f * (float) Math.sin(a + 1.0)),
                        h * (0.82f + 0.14f * (float) Math.cos(a + 1.0)), w * 0.66f,
                        Palette.flowColor2(), light == 1 ? 0x2C : 0x50);
                blob(c, w, h, w * (0.50f + 0.30f * (float) Math.cos(a)),
                        h * (0.50f + 0.28f * (float) Math.sin(a)), w * 0.54f,
                        Palette.flowColor3(), light == 1 ? 0x22 : 0x3C);
                if (isVisible() && getCallback() != null) {
                    unscheduleSelf(tick);
                    scheduleSelf(tick, SystemClock.uptimeMillis() + 80L);
                }
            }
            p.setShader(null);
        }

        @Override
        public boolean setVisible(boolean visible, boolean restart) {
            boolean changed = super.setVisible(visible, restart);
            unscheduleSelf(tick);
            if (visible && Palette.flow && getCallback() != null) {
                scheduleSelf(tick, SystemClock.uptimeMillis() + 80L);
            }
            return changed;
        }

        @Override
        public void setAlpha(int alpha) {
        }

        @Override
        public void setColorFilter(ColorFilter cf) {
        }

        @Override
        public int getOpacity() {
            return PixelFormat.OPAQUE;
        }
    }
}
