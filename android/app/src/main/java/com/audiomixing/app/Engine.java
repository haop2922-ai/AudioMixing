package com.audiomixing.app;

import android.content.Context;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.media.projection.MediaProjection;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;

import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.Inet4Address;
import java.nio.charset.StandardCharsets;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Enumeration;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * 引擎：把「自主发现（Discovery）」「送声音（AudioSend）」「收听（AudioRecv）」串成一台可用的节点。
 *
 * <p>设计意图（见 docs/Android端设计.md 第四、五节）：
 * <ul>
 *   <li><b>没有配对、没有房间号、没有二维码。</b>Discovery 收到谁的信标，谁的卡片就出现在界面上，
 *       点一下就能用。电脑在不在都一样 —— 手机之间直连，不借任何中转。</li>
 *   <li>引擎是<b>进程级单例</b>：界面（MainActivity）和前台服务（MixService）共用同一个实例，
 *       所以 App 退到后台、界面被销毁，声音也不会断。</li>
 *   <li>发现 / 采集 / 播放各自在自己的线程里跑（见各自的类注释），这里只做状态簿记，
 *       <b>绝不阻塞界面线程</b>。</li>
 * </ul>
 *
 * <p>线程约定：本类的方法都可以从界面线程调。除了 {@link #peers()} 与
 * {@link #recvStats()} 会去读对方的快照（都是纯内存操作、对方也做了同步），其余纯状态读写。
 */
public final class Engine {

    private static final String TAG = "AudioMixing";

    /** 统计快照的复用窗口：界面每 150ms 刷一次，没必要每次都新建一个 Stats。 */
    private static final long STATS_TTL_MS = 120L;

    /** ★ 对端统计的交换周期：每 2 秒互报一次（用户说的"让俩设备自己交流"）。 */
    private static final long STATS_INTERVAL_MS = 2000L;
    /** 收到的对端统计保留多久：过期的留在内存里没意义（界面会显示"没在回话"）。 */
    private static final long PEER_STATS_KEEP_MS = 60000L;
    /** 最多记多少台的对端统计：局域网里不会有这么多，防的是被人乱刷撑爆内存。 */
    private static final int PEER_STATS_MAX = 32;

    private static volatile Engine sInstance;

    /** 取进程内唯一的引擎（Activity 与 Service 共用，保证退到后台不断流）。 */
    public static Engine get(Context ctx) {
        Engine e = sInstance;
        if (e != null) {
            return e;
        }
        synchronized (Engine.class) {
            if (sInstance == null) {
                Context app = (ctx != null) ? ctx.getApplicationContext() : null;
                sInstance = new Engine(app != null ? app : ctx);
            }
            return sInstance;
        }
    }

    private final Context app;
    private final Object lock = new Object();

    /** ★ 2.54.17：电脑把编辑好的自动化复制给手机后，通知界面刷新（手机端自动化只读）。 */
    public interface AutomationImportListener {
        void onAutomationsImported(int count, String fromName);
    }

    private volatile AutomationImportListener automationImportListener;

    public void setAutomationImportListener(AutomationImportListener l) {
        automationImportListener = l;
    }

    private volatile Discovery discovery;
    /** 同一时刻只送一路，换目标时先停旧的。 */
    private volatile AudioSend sender;
    /** 一个 UDP 端口收，收到几台就混几台 —— 这本来就是个"混音"工具。 */
    private volatile AudioRecv receiver;
    /**
     * ★ 2026-12-19：多设备自动更新（手机↔手机 / 手机↔电脑）。
     * 随引擎启停：起只读 APK 分发服务 + 周期检查更高版本设备并自动下载校验（不自动安装）。
     */
    private volatile Updater updater;
    /**
     * ★ 2.31.2：两个接收器共用的“一台设备同一时刻只播一条流”闸门。
     *
     * <p>2.42.2 起广播和点对点分成了两个端口、两个 AudioRecv；如果各用各的
     * hostActiveSsrc，同一台电脑的广播流和点对点流会同时播，叠在一起削顶/梳状滤波，
     * 听感就是“沙沙/发毛”。这里必须共用同一份。
     */
    private final HostGate hostGate = new HostGate();
    /**
     * ★ 2.42.2（第 2 条）：广播专用接收器，只绑定 {@link #broadcastPort}（默认 47832）。
     *
     * <p>它和 {@link #receiver} 是两个独立的 UDP socket、两套独立准入：
     * 广播只看「听广播」开关（{@code setChannelMode(true)} 跳过点对点名单），
     * 点对点只看每台设备的「收听」。一条的放行/拒收不会影响另一条。
     */
    private volatile AudioRecv channelReceiver;
    /** ★ 2.42.3：广播接收器绑口失败后的重试节流（避免 150ms 一轮地反复 bind）。 */
    private volatile long channelReceiverRetryAtMs;

    // ── ★ 送什么声音（用户指出过方向性缺陷：手机端不能只当对讲机）──

    /**
     * 用户选的音源。<b>默认"本机声音"</b>—— 这才是这个 App 的定位（把设备正在放的声音送出去），
     * 麦克风只是给对讲场景留的备选。
     *
     * <p>低于 Android 10 的机器没有 {@code AudioPlaybackCapture} 这个能力，
     * 构造时就直接定死麦克风 —— <b>不是"选了再说"，是根本不给选</b>，
     * 界面上会写明"你的安卓版本不支持"。
     */
    private volatile int sourceKind = AudioSend.playbackSupported()
            ? AudioSend.SRC_PLAYBACK : AudioSend.SRC_MIC;

    /**
     * ★ 音源开关（2026-10-19 用户第 4 条）：true = 按 sourceKind 采集，false = 已停止。
     *
     * <p>用户原话：「这俩按键要真实显示用户设备实际情况。点击未激活按键即为激活，再次点击即为关闭」。
     * 由用户点「🔊 本机声音」/「🎤 麦克风」切换（见 {@link SourcePolicy#toggle}）。
     * 它与 {@link #sourceKind} 一起，就是界面那两颗按钮的唯一真实来源。
     */
    private volatile boolean sourceEnabled = true;
    /** 上一次"音源被停掉"的原因（如实写进状态行；空 = 没停过）。 */
    private volatile String sourceStopReason = "";

    /**
     * 采本机声音要用的授权（MediaProjection）。<b>刻意在拿到之后一直留着</b>：
     * targetSdk 34 / Android 14 起，每次授权只能换一个 MediaProjection 对象，
     * 用完就丢的话用户每切一次音源都要再看一次系统弹窗。
     */
    private volatile MediaProjection projection;
    /** 授权失败的原因。界面和诊断报告必须把它写出来，不能让用户以为"选了就已经在送本机声音"。 */
    private volatile String projectionError = "";
    /** 授权弹窗已经弹出去、还没回来的那台设备 id（授权回来之后自动开始送）。 */
    private volatile String pendingSendId = "";
    /** ★ 2026-12-26：等投屏授权回来后切到的送声档位（切外放档用）；-1 = 不改档位。 */
    private volatile int pendingSendMode = -1;
    /** ★ 2.54.22：广播我的声音在外放档等投屏授权，授权回来自动打开广播。 */
    private volatile boolean pendingBroadcastOn = false;
    /** 主线程 Handler：MediaProjection 的回调要用它。 */
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    /**
     * 授权被系统收回的回调。<b>刻意懒创建</b>：MediaProjection.Callback 是 API 29 才有的类，
     * 在构造器里 new 出来会让 Android 9 及以下的机器一开 App 就 NoClassDefFoundError。
     */
    private MediaProjection.Callback projectionCallback;

    /** 用户点了「收听」的设备 id（可以多台）。 */
    private final Set<String> listenIds = new LinkedHashSet<String>();
    /**
     * 收听目标的地址（按 id 记）。
     *
     * <p>为什么要单独记：白名单原本是在 applyAllowedHosts() 里现查 peers() 得到的，
     * 而 Wi-Fi 上偶尔丢一两个信标是常态。设备只要在列表里闪一下，白名单就会退化成
     * "只允许 255.255.255.255"，于是一个包都收不进来 —— 真机现场表现就是
     * "界面还显示收听中，但缓冲 0ms、流 0"，而且自己永远好不了。
     * 把地址记在用户点选的那一刻，就不受设备列表抖动影响了。
     */
    private final Map<String, String> listenHosts = new LinkedHashMap<String, String>();
    /** 用户点了「送声音」的设备 id（只会有 0 或 1 台）。 */
    private final Set<String> sendIds = new LinkedHashSet<String>();

    /**
     * ★ 2026-11-04（Q3）：「送声音」档位 —— 0 未激活 / 1 送声+外放 / 2 送声+静默。
     *
     * <p>为什么要三档：真机复测时用户发现「手机把声音送出去的同时本机外放也在响」，
     * 而他要的是"只听电脑那头的"。档位只影响<b>本机外放的静音</b>，不影响送不送；
     * 送不送仍然看 {@link #sendIds} / {@link #broadcastOn}。
     *
     * <p>档位随统计包上报（{@code send_mode} + {@code broadcast}），电脑端据此决定准入 ——
     * 第 1/2 档都属于"对端声明要送"，区别只是本地外放。
     */
    private volatile int sendModePref = 2;   // ★ 2026-12-26：默认静音档（走无线调试 shell 采音，免投屏弹窗）
    /** 采集/发送是否**真的在跑**（目标集非空且音源可用）。第 2 档只在这时候压音量。 */
    private volatile boolean sendingActive;

    /**
     * ★ 2.42.3 修复（真机第 3 条）：静音档乘数改为**跟随手机音量**（{@code last_nonzero}）。
     * 旧默认 {@code internal_only} 固定乘 1.0，真机症状是「静音档传音，手机调音量电脑那头不变」。
     * 现在手机/电脑两端的旧值都会归一到 last_nonzero；乘数为 0 时退回 1.0，不会哑。
     *
     * <p>外放档永远乘当前系统媒体音量；这个开关只影响静音档。
     */
    private volatile String silentVolPolicy = SendVolume.POLICY_LAST;
    /** 每台电脑发来的静音档策略请求号（同一个号只处理一次）。 */
    private final Map<String, Long> silentPolicyReqSeen = new java.util.HashMap<String, Long>();

    /**
     * ★ ④ 用户在哪几台上选了「走蓝牙」（按地址记）。
     *
     * <p>用户原话（2026-10-15）：「手机确认走蓝牙后应当由电脑发送蓝牙请求并配对互相连接。」
     * 所以手机这边只负责**把这件事告诉电脑**（每 2 秒跟着统计包重复请求，幂等），
     * 真正去连的是电脑那边（电脑手里才有蓝牙设备列表）。
     *
     * <p>按地址而不是按 id：统计包是按地址逐台发的，这里必须能和那一处对上。
     * 界面线程添/删、发包线程读，所以用同步包装。
     */
    private final Map<String, Integer> btWantPorts =
            java.util.Collections.synchronizedMap(new LinkedHashMap<String, Integer>());

    /**
     * ★ 刚停掉「送声音」/「收听」之后，还要**再报几轮统计**的设备。
     *
     * <p>为什么需要（2026-10-15 用户反馈④）：「手机 WiFi 送声音关闭后，电脑听的选项不会自动关」。
     * 因为统计包的收件人就是"和我有关系的那些设备"——我这边一停，收件人立刻没了，
     * 电脑**再也收不到 want_listen=false**，只能一直以为自己还在被收听。
     * 所以停掉之后继续报 {@link #STATS_STOP_GRACE_MS} 毫秒，把"我停了"这件事送达。
     */
    private static final long STATS_STOP_GRACE_MS = 30000L;

    /**
     * ★ 对端"彻底没消息"多久之后，把它【替我们自动打开】的收听收回来（2026-10-15 自查补的缺口）。
     *
     * <p>为什么光靠 want_listen=false 不够：那条消息只有在<b>对端还在跑</b>时才送得到。
     * 对端（电脑）直接把 App 关掉、或者整台机器走了，就没有任何人来说这句 false ——
     * 那条自动打开的收听会一直挂着，界面显示"正在收听 XXX"，其实那边什么都没在发。
     * （用户第 3 条抱怨的正是这种"停不下来"，只是成因是关程序而不是关送声音。）
     *
     * <p>90 秒：对端每 2 秒就报一次统计，这个时长足够容忍 Wi-Fi 抖动和几轮丢包；
     * <b>只收自动开的那些</b>，用户自己点开的收听一律不碰（和 want_listen=false 一个边界）。
     */
    private static final long AUTO_LISTEN_STALE_MS = 90000L;
    /**
     * ★ 2026-11-04（A3）：智连自动收听的双判据阈值（毫秒），与电脑端
     * {@code AUTO_LISTEN_HANG_S = 4.0} 一致。
     * 音频包静默 + 对端统计心跳都超过它才收回；静音音频仍有包 ⇒ 永不误挂。
     */
    private static final long AUTO_LISTEN_HANG_MS = 4000L;
    /** 上一轮真正发过统计的地址（用来发现"刚刚停掉的那一台"）。 */
    private final Set<String> lastStatsHosts = new LinkedHashSet<String>();
    private final Map<String, Integer> statsGracePorts = new LinkedHashMap<String, Integer>();
    private final Map<String, Long> statsGraceUntil = new LinkedHashMap<String, Long>();

    /**
     * ★ 「听广播」（频道模式）：不挑发送方，谁往本机音频端口发声音就播谁。
     *
     * <p><b>为什么必须单独有这么一个开关</b>：我们的设计里广播和点对点是两条通道 ——
     * 电脑开着「广播我的声音」时，声音是发给<b>所有在线节点</b>的；而手机原来只会播
     * "用户点过🎧收听的那几台"（白名单），所以电脑广播过来的包会被按名单过滤掉。
     * 真机现场就是这样：电脑在广播，手机一个包都没播（"按名单过滤"那一条能看出来）。
     *
     * <p><b>为什么是"谁来都听"而不是"只听广播"</b>：音频包里没有路由标记（电脑端协议注释
     * 里写得很清楚：{@code An audio packet carries no route id}），接收端从包本身分不出
     * "这是广播给我的"还是"这是点对点给我的"。所以这里如实按"谁的都听"实现，
     * 界面上也照实这么写，不假装能分辨。
     */
    private volatile boolean channelListen;

    /** 系统媒体会话：让 Android 把我们识别成"正在放媒体的 App"（分应用音量用）。 */
    private volatile MediaSession mediaSession;

    /**
     * ★ 「📢 广播我的声音」：我的声音同时送给发现列表里每一台在线设备。
     *
     * <p>和上面那个「听广播」是一对：一个是"我收谁的"，一个是"我发给谁"。
     * 采集永远只有一份（一次采集 → 一包编码 → 分发给 N 个目标），
     * 所以开着广播不会多占一份麦克风/MediaProjection。
     */
    private volatile boolean broadcastOn;
    // ★ 2.54：「域」（原私域）—— 每次启动默认关闭 = 完全隐身（无法被加入任何域、不被标记）。
    //   zoneOn=域总开关；打开即进公域（所有打开域的设备自动声音互通）；
    //   zoneServer=私域服务端；zoneMaster=私域成员所属服务端 nodeId；
    //   zonePort=私域专用端口（服务端随机选或用户手动指定，经控制面私下协商）；
    //   zonePortPref=用户指定端口偏好（0=每次随机，持久化）；zoneState: 1 激活 / 2 出声。
    private volatile boolean zoneOn;
    private volatile int zonePort;
    private volatile int zonePortPref;
    /** ★ 2.54.1：域收听「本机音量」0~2（只作用于域/广播接收器的这一路，不改系统音量；持久化）。 */
    private volatile float zoneLocalGain = 1f;
    private volatile String zonePortError = "";
    private volatile long zonePortNotifyMs;
    // ★ 2.54.1：耳机检测缓存 + 激活状态播放节流（未戴耳机时激活不播放域声音）。
    private volatile boolean zoneHpChecked;
    private volatile boolean zoneHpValue;
    private volatile long zoneHpCheckedMs;
    private volatile long zoneHpSyncMs;
    private volatile int zoneState;
    private volatile boolean zoneMic;
    private volatile boolean zoneServer;
    private volatile String zoneMaster = "";
    private boolean zoneSavedListen;
    private boolean zoneSavedBroadcast;
    private boolean zoneSavedSourceEnabled = true;
    private int zoneSavedSourceKind;
    /** ★ 2026-12-20：手机加入私域时优先请这台电脑连本机蓝牙；连不上由 WiFi 兜底。 */
    private volatile String zoneBtHost = "";
    /** ★ 2.56：采集启动失败后的重试节流（避免界面 150ms tick 反复新建 AudioSend）。 */
    private volatile long lastSenderStartAttemptMs;
    /** ★ 2.56：第 2 档静音是否由本进程拉起（避免多线程反复 restore 刷日志/动音量）。 */
    private volatile boolean silentVolumeOn;
    /** ★ 2.110：无 WiFi/USB/有线任何可用局域网链路时自动完整退出域（2 秒防抖）。 */
    private android.net.ConnectivityManager zoneNetCm;
    private android.net.ConnectivityManager.NetworkCallback zoneNetCallback;
    private volatile boolean zoneNetDirty = true;
    private volatile long zoneNetLastCheckMs;
    private volatile long zoneNetMissingSince;
    private volatile String zoneAutoExitMsg = "";
    /** ★ 2.59.27：全部局域网链路断开后自动停止点对点/广播的一次性提示。 */
    private volatile String p2pAutoStopMsg = "";
    private volatile boolean stoppedByUser;
    private NetBind zoneNetBind;

    /** 私域请求（邀请 / 申请）条目：请求号 + 对端 + 名称 + 地址 + 时间。 */
    public static final class ZoneReq {
        public final long req;
        public final String peer;
        public final String name;
        public final String host;
        public final long atMs;
        /** ★ 2.54：邀请里带的私域专用端口（同意后直接切换）。 */
        public volatile int port;
        public volatile long lastSentMs;
        /** ★ 2.75：服务端白名单明确包含本机（邀请里 wl=1）。 */
        public volatile boolean wl;
        /** ★ 2.75：互为白名单（服务端白名单含本机 + 本机可信名单含服务端）→ 自动接受邀请。 */
        public volatile boolean mutual;
        public ZoneReq(long req, String peer, String name, String host, long atMs) {
            this.req = req;
            this.peer = peer == null ? "" : peer;
            this.name = name == null ? "" : name;
            this.host = host == null ? "" : host;
            this.atMs = atMs;
            this.lastSentMs = atMs;
        }
    }

    /** ★ 2.94：电脑发到手机、等待本机用户确认的一条自动化分享。 */
    public static final class SharedAutomation {
        public final String shareId;
        public final String fromId;
        public final String fromName;
        public final String host;
        public final int fromPort;
        public final String summary;
        public final boolean hasConflict;
        public final boolean updatesExisting;
        public final String conflictNames;
        final List<Automation.Rule> rules;

        SharedAutomation(String shareId, String fromId, String fromName, String host,
                         int fromPort, List<Automation.Rule> rules,
                         String summary, boolean hasConflict, boolean updatesExisting,
                         String conflictNames) {
            this.shareId = shareId == null ? "" : shareId;
            this.fromId = fromId == null ? "" : fromId;
            this.fromName = fromName == null ? "" : fromName;
            this.host = host == null ? "" : host;
            this.fromPort = fromPort;
            this.rules = rules == null ? new ArrayList<Automation.Rule>() : rules;
            this.summary = summary == null ? "" : summary;
            this.hasConflict = hasConflict;
            this.updatesExisting = updatesExisting;
            this.conflictNames = conflictNames == null ? "" : conflictNames;
        }
    }

    /** ★ 2.94：一次分享的处理结果（用于回执与重发去重）。 */
    private static final class SharedAutomationResult {
        final boolean ok;
        final String status;
        final String message;
        final String ruleId;
        final String ruleName;
        final int count;

        SharedAutomationResult(boolean ok, String status, String message,
                               String ruleId, String ruleName, int count) {
            this.ok = ok;
            this.status = status == null ? "" : status;
            this.message = message == null ? "" : message;
            this.ruleId = ruleId == null ? "" : ruleId;
            this.ruleName = ruleName == null ? "" : ruleName;
            this.count = count;
        }
    }

    /** ★ 2.94：自动化导入上限（超过时明确拒绝，不再静默删最旧规则）。 */
    private static final int AUTOMATION_RULES_MAX = 32;
    private static final String PREF_AUTOMATION_TRUSTED = "automation_trusted_pcs";
    private final List<SharedAutomation> pendingAutomationShares = new ArrayList<SharedAutomation>();
    private final Map<String, SharedAutomationResult> automationShareResults =
            new LinkedHashMap<String, SharedAutomationResult>();
    /** 被用户勾选“信任这台电脑”的电脑 node_id -> 名称（持久化到 SharedPreferences）。 */
    private final Map<String, String> automationTrustedPcs = new LinkedHashMap<String, String>();
    // 以下临时状态统一用 lock 保护（UI 只读 getter 拷贝）。
    private final Map<Long, ZoneReq> zoneInvites = new LinkedHashMap<Long, ZoneReq>();      // 本机收到的邀请
    private final Map<Long, ZoneReq> zoneOutInvites = new LinkedHashMap<Long, ZoneReq>();   // 服务端发出的邀请
    private final Map<Long, ZoneReq> zoneApplies = new LinkedHashMap<Long, ZoneReq>();      // 服务端收到的申请
    private volatile ZoneReq zoneOutApply;                                                  // 本机发出的申请
    private volatile String zoneApplyError = "";
    private final Map<String, Long> zoneKickUntil = new LinkedHashMap<String, Long>();
    private final Map<String, Long> zoneKickSentMs = new LinkedHashMap<String, Long>();
    private final Map<String, Long> zoneKickHideUntil = new LinkedHashMap<String, Long>();
    private volatile long zoneMasterMissingSince;
    private volatile long zoneMasterNotServerSince;
    private volatile long zoneReqSeq;
    private volatile long zoneTickAtMs;
    // ★ 双向白名单（持久化到 SharedPreferences）：服务端设备白名单 + 本机可信私域白名单。
    private final Set<String> zoneWhitelist = new LinkedHashSet<String>();
    private final Set<String> zoneTrusted = new LinkedHashSet<String>();
    private static final String PREF_ZONE_WHITELIST = "zone_whitelist";
    private static final String PREF_ZONE_TRUSTED = "zone_trusted";
    private static final String PREF_ZONE_PORT_PREF = "zone_port_pref";
    private static final String PREF_ZONE_LOCAL_GAIN = "zone_local_gain";
    /** ★ 2.54.3：域音量同步 —— 刚发给对端的新值先在本机生效，等对端信标 zone_vol 确认（8s 过期）。 */
    private final Map<String, Float> zonePeerVolPending = new LinkedHashMap<String, Float>();
    private final Map<String, Long> zonePeerVolPendingUntil = new LinkedHashMap<String, Long>();
    /** 最近一次真正下发给 channelReceiver 的「对端域音量」缓存（host -> gain），避免每轮重复设置。 */
    private final Map<String, Float> zonePeerGainApplied = new LinkedHashMap<String, Float>();
    private volatile long zonePeerGainSyncMs;
    /** 上一次同步给发送端的目标签名：没变就不重复设置（界面 tick 每 150ms 调一次）。 */
    private volatile String lastTargetSig = "";

    // ── ★ ④ 对端活性（安全检查：对方关掉了就不能再发）──
    /** 目标 id → 它的地址（发现列表里掉出去之后还要靠它判断/恢复）。 */
    private final Map<String, String> sendHosts = new LinkedHashMap<String, String>();
    /** 目标 id → 最近一次"确认它还活着"的时刻（elapsedRealtime）：信标或心跳都算。 */
    private final Map<String, Long> sendLastAliveMs = new LinkedHashMap<String, Long>();
    /** "已停止向 XXX 发送"的说明（空 = 没有暂停的目标）。 */
    private volatile String sendSuspendedText = "";

    /** Discovery 回调线程推过来的快照；peers() 优先问 Discovery，失败时退回这份。 */
    private volatile List<Discovery.Peer> cache = Collections.emptyList();
    /**
     * ★ 2026-12-26：跨网段域中继 —— 电脑同时连着 USB 和 Wi-Fi 时，把它能看见、但本机
     * 因跨网段直接看不见的域成员名单通过 zone_relay 控制消息发过来。只用于域显示/准入/
     * 每设备音量；点对点列表与发送目标仍只认真实直连的设备列表。
     */
    private final Map<String, Discovery.Peer> relayedPeers = new LinkedHashMap<String, Discovery.Peer>();
    private final Map<String, Long> relayedPeerUntil = new LinkedHashMap<String, Long>();
    /** originId → 真实设备 host 缓存（AudioRecv 收包线程只读，O(1)）。 */
    private volatile Map<Integer, String> originHosts = Collections.emptyMap();

    private volatile boolean started;
    private volatile boolean sawPeer;      // 这次运行里至少见过一台设备（用于判断"目标是真的走了"）
    private volatile float volume = 1f;
    /** ★ 2.54.18 / 2.54.20：前台音量键控制的送出音量（0..1）；只在「不出声的送声状态」生效。 */
    private volatile float sendKeyVolume = 1f;
    private volatile int audioPort = Proto.DEFAULT_AUDIO_PORT;
    /** ★ 2.42.2（第 2 条）：广播端口，和点对点 audioPort 必须分开。 */
    private volatile int broadcastPort = Proto.DEFAULT_BROADCAST_PORT;
    /**
     * ★ 2.46.13：音质改为「跟随电脑」。
     *
     * <p>手机不再提供手动三档：电脑按 CPU / 丢包 / 接收卡顿自动判定后，把档位写进信标；
     * 手机取所有在线电脑里最低的那一档，落到两路接收器的抖动缓冲目标上。
     * 手机自己在信标里固定公布 high（= 不限制电脑），否则老默认 balanced 会把电脑的自动升档永远压住。
     */
    private volatile String followQuality = "balanced";
    private static final String ADVERTISED_QUALITY = "high";
    /** ★ 2.31.4：auto / wired / wireless；手机端默认 auto（有 USB 网络共享就优先）。 */
    private volatile String linkPreference = "auto";
    /**
     * ★ 2.31.5：手动添加的电脑 IP（自动发现被路由器的组播/客户端隔离挡住时的兜底）。
     * 只作为"信标单播目标"，不直接伪造一台设备 —— 对方回信标后走正常发现流程。
     */
    private final List<String> manualPeerHosts = new ArrayList<String>();
    private static final String KEY_MANUAL_PEERS = "manual_peer_hosts";
    private volatile String lastSendError = "";

    private volatile AudioRecv.Stats statsCache;
    private volatile long statsCacheAt;

    // ── ★ 对端统计交换（用户要的"让俩设备自己交流"）──

    /** 对端自己报的统计，按来源 IP 存。key = host，value 每次收到都换成新对象（不再修改）。 */
    private final Map<String, Diagnosis.PeerStats> peerStats =
            new LinkedHashMap<String, Diagnosis.PeerStats>();
    /**
     * 专门保护 {@link #peerStats} 的锁，<b>刻意不复用 {@link #lock}</b>。
     *
     * <p>为什么：写这份统计的是<b>收包线程</b>（AudioRecv 的回调），而 {@link #lock} 会被
     * 界面线程拿着去停接收器（{@code stopReceiver()} 里有 join 等待收包线程退出）。
     * 如果两边抢同一把锁，就变成"界面线程等收包线程、收包线程等界面线程"——
     * 靠 join 的超时能解开，但界面会白卡一下。分开锁就完全没有这个交集。
     */
    private final Object peerLock = new Object();
    /**
     * 收听目标的端口（和 listenHosts 一起、在用户点选那一刻记下来）。
     *
     * <p>为什么要单独记端口：统计包要单播到对方的 audio_port（信标里公布的那个）。
     * 跟地址同样的道理 —— 设备列表抖一下不至于让统计发不出去。
     */
    private final Map<String, Integer> listenPorts = new LinkedHashMap<String, Integer>();

    /** 统计包发送线程：每 2 秒给"和我有关系的每一台"各发一个。 */
    private volatile Thread statsThread;
    private volatile boolean statsRunning;
    private volatile long statsSent;
    private volatile String statsLastError = "";
    /** 谁刚动了音量就置位（见 {@link #pokeStats()}）：让发送循环立刻醒一轮。 */
    private volatile boolean statsPoke;
    private final Object statsWake = new Object();
    /** 统计包的固定 ssrc：不是音频流，只为了在对端日志里能认出是同一个人发的。 */
    private final int statsSsrc = ((int) System.nanoTime()) | 1;

    // ★ 2.72：手机端自动化（规则存 SharedPreferences，由启动 / WiFi 连接或断开触发）。
    private volatile boolean startupAutomationScheduled;
    /** ★ 2.94：WiFi 环境自动化状态机 + 当前 WiFi/权限诊断文案（界面明确展示，读不到 SSID 不再静默）。 */
    private final WifiAutomationTracker wifiAutomation = new WifiAutomationTracker();
    private volatile String wifiAutomationDiag = "";
    private volatile String lastAutomationText = "";
    private volatile long lastAutomationAtMs = 0L;

    private Engine(Context ctx) {
        this.app = ctx;
        // ★ 第 2 档崩溃兜底：上次进程被杀时如果停在"手机静音"，这里先还原再继续。
        //   必须在 loadSendMode 之前 —— 否则会先按第 2 档去 sync，短暂再压一次音量。
        restoreSilentVolumeIfNeeded();
        loadSmartHosts();   // 从本地把「智连」名单读回来（默认空 = 一台都不自动听）
        loadSendMode();     // ★ 2026-11-04（Q3）：上次选的送声音档位（默认第 1 档）
        loadSilentVolPolicy();   // ★ 2026-11-08：静音档乘数策略（默认 internal_only）
        loadZonePrefs();    // ★ 2026-12-20：私域双向白名单（服务端设备名单 + 本机可信私域）
        loadAutomationTrustedPcs();   // ★ 2.94：自动化直传「信任这台电脑自动接收」名单
        zoneNetBind = new NetBind(app);
    }

    // ────────────────────────────── 生命周期 ──────────────────────────────

    /** 启动发现。可以重复调用（前台服务与界面都会叫一次，第二次是空操作）。 */
    public void start() {
        synchronized (lock) {
            if (started) {
                return;
            }
            started = true;
            stoppedByUser = false;
            sawPeer = false;
            startZoneNetworkWatchLocked();
            // ★ 2026-11-01 用户：手机端没有端口修改，电脑改端口后手机就连不上。
            //   本机端口现在从设置里读（发现端口默认 17830，音频端口固定自动选）。
            audioPort = configuredAudioPort();
            broadcastPort = Proto.DEFAULT_BROADCAST_PORT;
            if (broadcastPort == audioPort) {
                broadcastPort = audioPort + 1;
            }
            // ★ 2.46.13：档位不再从设置里恢复 —— 手机固定跟随电脑，启动先按均衡待机。
            followQuality = "balanced";
            // ★ 2.31.4：点对点链路偏好（默认 auto：有 USB 网络共享就优先）。
            String lp = savedText("link_preference", "auto");
            linkPreference = ("wired".equals(lp) || "wireless".equals(lp)) ? lp : "auto";
            // ★ 2.31.5：手动添加的电脑 IP（自动发现被 AP 隔离挡住时的兜底）。
            manualPeerHosts.clear();
            for (String item : savedText(KEY_MANUAL_PEERS, "").split("[,;\\s]+")) {
                String host = normalizeIpv4(item);
                if (!host.isEmpty() && !manualPeerHosts.contains(host)) {
                    manualPeerHosts.add(host);
                }
            }
            // ★ 接收器这次【不再】一开机就常驻。
            //
            // 上一个版本为了收对端那句"我在给你发声音、请收听我"（T_STATS 的 want_listen），
            // 把接收器一直开着、名单钉成一个不可能命中的地址 —— 用户当场就问过：
            // 「这一步不是瞎搞吗。我们设计了同一局域网设备能互相发现。那它本身就是
            //   多个设备都在互相同步数据啊」。
            //
            // 他说得对：那句话现在走**发现层**（见 Discovery 的类注释，onControl 回调），
            // 而那一层每 2 秒一发一收、本来就一直活着。接收器于是回到"按需启停"：
            // 真要收声音才起来（点「收听」/「听广播」/「送声音」那三条路各自会拉起它）。
            try {
                Discovery d = new Discovery(app, null, null, audioPort, 0);
                d.setDiscoveryPort(configuredDiscoveryPort());
                // ★ 2.42.2：信标里如实公布广播端口，电脑才知道往 47832 发。
                d.setBroadcastPort(broadcastPort);
                // ★ 2.46.13：手机是跟随端，公布 high = 不限制电脑的自动升档；
                //   手机自己按对端信标里的 quality 取较低档应用。
                d.setQuality(ADVERTISED_QUALITY);
                // ★ 2.31.4：把链路偏好交给发现层（USB/有线优先）。
                d.setLinkPreference(linkPreference);
                // ★ 2.31.5：手动添加的电脑每轮单播一份信标。
                d.setManualHosts(new ArrayList<String>(manualPeerHosts));
                // 回调在发现线程上，这里只做一件事：把列表存下来，别在这里碰界面。
                d.setListener(new Discovery.Listener() {
                    @Override
                    public void onPeersChanged(List<Discovery.Peer> p) {
                        if (p != null) {
                            cache = p;
                        }
                        // ★ 2.46.13：电脑的档位可能随自动判定变化，收到新信标就重新跟随。
                        //   applyFollowedQuality 内部只在真的变了时才改接收器，不会每轮重建。
                        mainHandler.post(new Runnable() {
                            @Override
                            public void run() {
                                applyFollowedQuality();
                                // ★ 2.52.18：电脑主题也一起跟随（手机不自己选主题）。
                                applyFollowedTheme();
                            }
                        });
                    }

                    @Override
                    public void onControl(String host, String json) {
                        // ★ 控制消息现在从发现层来（见 Discovery 的类注释）：这一层一直活着，
                        //   所以接收器停着也收得到"请自动收听我"。正文和音频层那份对端统计
                        //   是同一份，所以这里直接走同一个入口 —— 两处绝不能有两套处理逻辑。
                        if (host == null || host.isEmpty() || json == null || json.isEmpty()) {
                            return;
                        }
                        try {
                            JSONObject root = new JSONObject(json);
                            String ctlType = root.optString("t", "").trim().toLowerCase(Locale.US);
                            // ★ 2.54.17（用户第 7 条）：电脑端「发到手机」把自动化 JSON 推过来；
                            //   手机端只读保存，不允许在手机上编辑。
                            if ("automation_share".equals(ctlType)) {
                                handleAutomationShare(host, root);
                                return;
                            }
                            // ★ 2026-12-20：私域控制消息（邀请/申请/角色/移出/退出）走同一层。
                            if (json.indexOf("zone_") >= 0) {
                                if (ctlType.startsWith("zone_")) {
                                    handleZoneControl(host, root);
                                    return;
                                }
                            }
                            onPeerStats(host, json.getBytes(StandardCharsets.UTF_8));
                        } catch (Throwable t) {
                            Log.w(TAG, "发现层的控制消息处理失败（已忽略这一条）", t);
                        }
                    }
                });
                d.start();
                discovery = d;
                // ★ 2.54：把当前域状态同步进信标（启动时默认域关闭=完全隐身）。
                try {
                    d.setZoneEx(zoneOn, zoneMode(), zoneState, zoneMic, zoneServer, zoneMaster);
                } catch (Throwable ignored) {
                }
                // 端口真被占时 Discovery 会换一个，接收端必须跟着它走，否则信标里公布的端口没人听。
                audioPort = d.audioPort() > 0 ? d.audioPort() : Proto.DEFAULT_AUDIO_PORT;
                // ★ 2.46.13：如果启动时已经有电脑在线（手动 IP 兜底/快速重连），先跟一次。
                applyFollowedQuality();
                applyFollowedTheme();
            } catch (Throwable t) {
                // Wi-Fi 没开、组播锁拿不到等等：记下来但不让界面挂掉。
                Log.w(TAG, "启动自主发现失败", t);
            }
            // ★ 2026-12-19：自动更新管理器（只读 APK 分发 + 从高版本手机/电脑拉包校验，安装仍需用户确认）。
            try {
                Updater u = new Updater(app, this);
                u.start();
                updater = u;
            } catch (Throwable t) {
                Log.w(TAG, "启动自动更新服务失败", t);
            }
            // 对端统计的发送线程：和发现一起起来，它自己会在"没有任何关系"时静默空转。
            synchronized (peerLock) {
                peerStats.clear();
            }
            ensureStatsThread();
            // ★ 2.72：手机也支持自动化 —— 软件启动 3 秒后执行「启动时」规则（等发现/网络稍稳）。
            if (!startupAutomationScheduled) {
                startupAutomationScheduled = true;
                mainHandler.postDelayed(new Runnable() {
                    @Override
                    public void run() {
                        try {
                            runAutomationRules(Automation.TRIGGER_STARTUP, "");
                        } catch (Throwable t) {
                            Log.w(TAG, "启动自动化执行失败（已忽略）", t);
                        }
                    }
                }, 3000L);
            }
        }
    }

    /** 停止所有传输并关掉发现。 */
    public void stop() {
        AudioRecv p2pReceiver;
        AudioRecv broadcastReceiver;
        AudioSend activeSender;
        Discovery activeDiscovery;
        Updater activeUpdater;
        synchronized (lock) {
            started = false;
            listenIds.clear();
            listenHosts.clear();
            listenPorts.clear();
            autoListenHosts.clear();
            sendIds.clear();
            channelListen = false;      // 「停止」= 一切都停，重启后不要留着一个用户看不见的开关
            broadcastOn = false;
            zoneOn = false;
            zoneState = 0;
            zoneMic = false;
            zoneServer = false;
            zoneMaster = "";
            zonePort = 0;
            zonePortError = "";
            zonePortNotifyMs = 0;
            zoneInvites.clear();
            zoneOutInvites.clear();
            zoneApplies.clear();
            zoneOutApply = null;
            zoneApplyError = "";
            zoneKickUntil.clear();
            zoneKickSentMs.clear();
            zoneKickHideUntil.clear();
            zoneBtHost = "";
            Discovery zd = discovery;
            if (zd != null) {
                try {
                    zd.setZoneEx(false, "", 0, false, false, "");
                } catch (Throwable ignored) {
                }
            }
            // ★ 第 2 档：服务销毁/退出 App 时一定要把媒体音量还回去（不能把用户手机留在哑的状态）。
            sendingActive = false;      // 先摘掉"真的在送"这个条件，否则 sync 会以为还在送、又压回去
            syncSilentVolume();
            // ★ 2026-11-29（审计第 7 轮）：接收器 / 发送器 / 发现层的 stop() 内部要 join
            //   工作线程（最长 2.5s、1.5s、3s），而这些线程的监听回调又会来拿同一把 lock。
            //   原来整段 stop 都在 synchronized(lock) 里 → 关闭时两边互等，主线程可能
            //   一直卡到 ANR 阈值。现在锁内只"摘引用 + 改状态"，join 全部放到锁外。
            p2pReceiver = receiver;
            receiver = null;
            broadcastReceiver = channelReceiver;
            channelReceiver = null;
            activeSender = sender;
            sender = null;
            statsCache = null;
            startupAutomationScheduled = false;
            wifiAutomation.reset();
            wifiAutomationDiag = "";
            stopStatsThread();
            synchronized (peerLock) {
                peerStats.clear();
            }
            activeUpdater = updater;
            updater = null;
            activeDiscovery = discovery;
            discovery = null;
            cache = Collections.emptyList();
            stopZoneNetworkWatchLocked();
            zoneNetMissingSince = 0;
            zoneAutoExitMsg = "";
            p2pAutoStopMsg = "";
        }
        if (activeUpdater != null) {
            try {
                activeUpdater.stop();
            } catch (Throwable t) {
                Log.w(TAG, "停止自动更新服务失败", t);
            }
        }
        if (p2pReceiver != null) {
            try {
                p2pReceiver.stop();
            } catch (Throwable t) {
                Log.w(TAG, "停止收听失败", t);
            }
        }
        if (broadcastReceiver != null) {
            try {
                broadcastReceiver.stop();
            } catch (Throwable t) {
                Log.w(TAG, "停止广播接收失败", t);
            }
        }
        releaseMediaSession();
        if (activeSender != null) {
            try {
                activeSender.stop();
            } catch (Throwable t) {
                Log.w(TAG, "停止送声音失败", t);
            }
        }
        // 采集停了就把投屏授权也放掉：一直攥着它，系统状态栏会一直挂着"正在投放"的提示。
        releaseProjection();
        if (activeDiscovery != null) {
            try {
                activeDiscovery.stop();
            } catch (Throwable t) {
                Log.w(TAG, "停止发现失败", t);
            }
        }
    }

    public boolean isStarted() {
        return started;
    }

    /** ★ 2.111：用户从通知划掉/点「停止并关闭」主动停止；界面不得立刻又把引擎拉起来。 */
    public boolean stoppedByUser() {
        return stoppedByUser;
    }

    public void markStoppedByUser() {
        stoppedByUser = true;
    }

    // ────────────────────────────── ★ 2026-12-19：多设备自动更新 ──────────────────────────────

    /** 当前更新管理器（引擎没启动时为 null）。 */
    public Updater updater() {
        return updater;
    }

    /** 更新状态快照；引擎没启动时返回 null（界面自行回退到 BuildConfig.VERSION_NAME）。 */
    public Updater.Status updateStatus() {
        Updater u = updater;
        return u != null ? u.status() : null;
    }

    /**
     * Updater 的只读 APK 服务端口变化时写进发现信标。
     * 刻意不拿 {@link #lock}：Updater 线程启动时引擎可能正在持有 lock，互等会卡住启动。
     */
    void applyUpdatePort(int port) {
        Discovery d = discovery;
        if (d != null) {
            d.setUpdatePort(port);
        }
    }

    // ────────────────────────────── 设备（自主发现） ──────────────────────────────

    /** 当前局域网里看到的设备。返回的是拷贝，界面线程随便遍历，不受发现线程影响。 */
    public List<Discovery.Peer> peers() {
        Discovery d = discovery;
        if (d != null) {
            try {
                List<Discovery.Peer> l = d.peers();
                if (l != null) {
                    List<Discovery.Peer> fresh = dropStale(l);
                    cache = fresh;
                    if (!fresh.isEmpty()) {
                        sawPeer = true;
                    }
                    return new ArrayList<Discovery.Peer>(fresh);
                }
            } catch (Throwable t) {
                Log.w(TAG, "读取设备列表失败，用上一次的快照", t);
            }
        }
        return new ArrayList<Discovery.Peer>(dropStale(cache));
    }

    /**
     * ★ 断联超过 2 分钟的设备不再出现在列表里（口径见 {@link LinkPolicy#CARD_STALE_MS}）。
     *
     * <p>为什么这道过滤必须存在：设备列表的过期原本<b>只</b>靠 Discovery 里的 {@code sweep()}，
     * 而那一步在发现 socket 短暂不可用时会被整段跳过 —— 于是对端早就断联两分多钟了，
     * 卡片还挂在界面上（用户真机截图：一张 2025BJB 的卡片写着"还没收到它的心跳"，
     * 上面还有一行"已停止向 192.168.0.103 发送 —— 它已经 128 秒没有任何消息了"）。
     * 在这里按"它多久没消息了"再兜一道：超过 2 分钟的直接不返回，卡片就没了。
     */
    private static List<Discovery.Peer> dropStale(List<Discovery.Peer> in) {
        if (in == null || in.isEmpty()) {
            return new ArrayList<Discovery.Peer>();
        }
        List<Discovery.Peer> out = new ArrayList<Discovery.Peer>(in.size());
        for (Discovery.Peer p : in) {
            if (p == null || LinkPolicy.cardStale(p.ageMs())) {
                continue;
            }
            out.add(p);
        }
        return out;
    }

    /** ★ 2026-12-26：所有域内设备（真实直连 + 电脑跨网段中继过来的），域页用它渲染。 */
    public List<Discovery.Peer> zonePeers() {
        List<Discovery.Peer> direct = peers();
        synchronized (lock) {
            if (relayedPeers.isEmpty()) {
                return direct;
            }
            long now = SystemClock.elapsedRealtime();
            Set<String> seen = new LinkedHashSet<String>();
            for (Discovery.Peer p : direct) {
                if (p == null) {
                    continue;
                }
                if (p.nodeId != null && !p.nodeId.isEmpty()) {
                    seen.add(p.nodeId);
                }
                if (p.deviceId != null && !p.deviceId.isEmpty()) {
                    seen.add(p.deviceId);
                }
            }
            List<Discovery.Peer> out = new ArrayList<Discovery.Peer>(direct);
            for (Map.Entry<String, Discovery.Peer> e : relayedPeers.entrySet()) {
                Long until = relayedPeerUntil.get(e.getKey());
                if (until == null || now > until) {
                    continue;
                }
                Discovery.Peer p = e.getValue();
                if (p == null) {
                    continue;
                }
                if ((p.nodeId != null && seen.contains(p.nodeId))
                        || (p.deviceId != null && !p.deviceId.isEmpty() && seen.contains(p.deviceId))) {
                    continue;      // 同一台设备能直接看见时，以直连为唯一卡片（不重复显示）
                }
                out.add(p);
            }
            return out;
        }
    }

    /** ★ 2026-12-26：按中继设备 id 查找（发 zone_relay_cmd 用）。 */
    private Discovery.Peer relayedByNode(String id) {
        String key = id == null ? "" : id.trim();
        if (key.isEmpty()) {
            return null;
        }
        synchronized (lock) {
            Long until = relayedPeerUntil.get(key);
            if (until != null && SystemClock.elapsedRealtime() > until) {
                return null;
            }
            return relayedPeers.get(key);
        }
    }

    /** ★ 2026-12-26：AudioRecv 的回调 —— 转发包按 originId 还原成真实设备地址。 */
    private String originHostFor(int originId, String sourceHost) {
        if (originId == 0) {
            return sourceHost;
        }
        Map<Integer, String> map = originHosts;
        String h = map.get(originId);
        return (h != null && !h.isEmpty()) ? h : sourceHost;
    }

    /** 重建 originId → 真实 host 映射（调用方须持 lock；直连优先于中继）。 */
    private void refreshOriginHostsLocked() {
        Map<Integer, String> next = new LinkedHashMap<Integer, String>();
        long now = SystemClock.elapsedRealtime();
        for (Map.Entry<String, Discovery.Peer> e : relayedPeers.entrySet()) {
            Long until = relayedPeerUntil.get(e.getKey());
            if (until != null && now > until) {
                continue;
            }
            Discovery.Peer p = e.getValue();
            if (p != null && p.originId != 0 && p.host != null && !p.host.isEmpty()) {
                next.put(p.originId, p.host);
            }
        }
        for (Discovery.Peer p : peers()) {
            if (p == null || p.host == null || p.host.isEmpty()) {
                continue;
            }
            int oid = p.originId;
            if (oid == 0) {
                try {
                    String ident = (p.deviceId != null && !p.deviceId.isEmpty())
                            ? p.deviceId : p.nodeId;
                    oid = Proto.originIdOf(ident);
                } catch (Throwable ignored) {
                    oid = 0;
                }
            }
            if (oid != 0) {
                next.put(oid, p.host);       // 直连地址覆盖中继地址
            }
        }
        originHosts = next;
    }

    /** 清掉过期的中继成员（调用方须持 lock）。 */
    private void pruneRelayedLocked(long now) {
        boolean changed = false;
        java.util.Iterator<Map.Entry<String, Discovery.Peer>> it = relayedPeers.entrySet().iterator();
        while (it.hasNext()) {
            Map.Entry<String, Discovery.Peer> e = it.next();
            Long until = relayedPeerUntil.get(e.getKey());
            if (until == null || now > until) {
                it.remove();
                relayedPeerUntil.remove(e.getKey());
                changed = true;
            }
        }
        if (changed) {
            refreshOriginHostsLocked();
        }
    }

    /** 设备身份：优先用节点 UUID，没有就退回 IP（同一台机器不会因为换字段就变成两张卡片）。 */
    public static String idOf(Discovery.Peer p) {
        if (p == null) {
            return "";
        }
        String id = p.nodeId;
        if (id != null && id.length() > 0) {
            return id;
        }
        return p.host == null ? "" : p.host;
    }

    // ────────────────────────────── 收听 / 送声音 ──────────────────────────────

    /**
     * ★ ④ 在某台上选了「走蓝牙 / 走 WiFi」。
     *
     * <p>用户原话（2026-10-15）：「手机确认走蓝牙后应当由电脑发送蓝牙请求并配对互相连接。」
     * 手机这边只做两件事：① 记住这个选择 ② 每 2 秒跟着统计包把 {@code want_bt} 报给电脑
     * （幂等）。真正打开蓝牙 sink 的是电脑 —— 蓝牙设备列表在它手里。
     *
     * <p>选「走 WiFi」时传 false：请求自然撤回，不用额外的取消消息。
     */
    public void setBtWant(Discovery.Peer p, boolean on) {
        if (p == null || p.host == null || p.host.isEmpty()) {
            return;
        }
        if (on && !isStarted()) {
            start();
        }
        if (on) {
            // 必须连端口一起记：它要进统计包的发送名单，而统计包是按 (地址, 端口) 发的。
            btWantPorts.put(p.host, p.audioPort > 0 ? p.audioPort : Proto.DEFAULT_AUDIO_PORT);
        } else {
            btWantPorts.remove(p.host);
        }
    }

    /** 这一台是不是被用户选了「走蓝牙」（发包线程读）。 */
    public boolean btWantTo(String host) {
        return host != null && !host.isEmpty() && btWantPorts.containsKey(host);
    }

    /** 点「收听」：收这台发来的声音。可以同时收听多台，声音会混在一起。 */
    public void setListening(Discovery.Peer p, boolean on) {
        if (p == null) {
            return;
        }
        if (on && !isStarted()) {
            start();
        }
        if (localPublicZone()) {
            return;      // ★ 2.72：公域屏蔽点对点；私域允许
        }
        if (on && isPublicZonePeer(p)) {
            Log.i(TAG, "对方在域中，拒绝点对点收听：" + p.label());
            return;
        }
        String id = idOf(p);
        synchronized (lock) {
            if (on) {
                listenIds.add(id);
                // ★ 用户自己点开的：从"我们自动开的"里去掉 —— 以后对端说"我不送了"也不能收它。
                autoListenHosts.remove(p.host);
                if (p.host != null && !p.host.isEmpty()) {
                    // 记下地址：设备列表以后怎么抖，这条收听都不受影响。
                    listenHosts.put(id, p.host);
                    // 端口一起记住：对端统计要单播到它的 audio_port（信标里公布的那个）。
                    listenPorts.put(id, p.audioPort > 0 ? p.audioPort : Proto.DEFAULT_AUDIO_PORT);
                }
            } else {
                listenIds.remove(id);
                listenHosts.remove(id);
                listenPorts.remove(id);
                autoListenHosts.remove(p.host);     // 已经不在收听名单里了，不欠这一笔
                // ★ 用户手动关掉这条收听【不再】写进任何黑名单：要不要自动只由这台设备的
                //   「智连」开关说了算。旧代码在这里把设备永久记进 listenRevoked，正是用户第 1 条
                //   「电脑主动发送声音手机不会主动接收」卡死的根因（只要电脑一直在请求，那份记忆
                //   就永远不过期），已彻底拆掉。
            }
            if (listenIds.isEmpty()) {
                // 用户明确取消了全部收听：这时候才停接收器。
                // （注意顺序：上面已经把 id 移除，所以这里判断的是"用户真的都取消了"。）
                // ★ 但"听广播"还开着、或者还在送声音时不能停：前者靠它收频道音频，
                //   后者靠它收对端的统计回话。
                stopReceiverIfIdle();
            } else {
                ensureReceiver();
                applyAllowedHosts();
            }
        }
    }

    /** ★ 「听广播」开关。打开之后接收端不再按名单过滤（谁来都听），并且保持接收器活着。 */
    public boolean isChannelListening() {
        return channelListen;
    }

    public void setChannelListen(boolean on) {
        synchronized (lock) {
            if (zoneState > 0) {
                return;  // 私域开启时广播接收由私域接管
            }
            if (channelListen == on) {
                return;
            }
            channelListen = on;
            // ★ 2.42.2（第 2 条）：只启停**广播接收器**（47832）。
            //   点对点接收器（47831）的名单和启停完全不受这里影响。
            if (on) {
                ensureChannelReceiver();
            } else {
                stopChannelReceiver();
            }
            applyAllowedHosts();
            stopReceiverIfIdle();
        }
    }

    /**
     * 没有任何理由再收包时才停接收器。
     *
     * <p>三个理由：还开着「听广播」、还在送声音、还有收听目标。
     *
     * <p>★ 2026-10-15：这个方法以前是<b>反着写</b>的 —— 条件满足时不是停，而是把接收器
     * 拉起来并常驻（名单钉成一个不可能命中的地址，谁都播不了），只为了收对端那句
     * "请自动打开收听"。那是绕路，而且那条常驻的 Wi-Fi 锁会一直握着。用户当场就质疑过：
     * 「这一步不是瞎搞吗。我们设计了同一局域网设备能互相发现。那它本身就是多个设备都在
     *   互相同步数据啊」。
     *
     * <p>现在控制消息（want_listen / want_bt / 共享音量）都走发现层那个常驻 socket
     * （见 {@link Discovery} 的类注释与 {@code onControl} 回调），接收器不必再为了收请求
     * 而活着，所以这里回到本来的语义：真的没人要听、也没在送，就停掉。
     *
     * <p>「还在送声音」这一条留着：送的时候对端会把"我收了你多少"回过来，老版本对端
     * 是发到音频端口的，收不到那一句界面就只能显示"对方：等它回话"。
     */
    private void stopReceiverIfIdle() {
        // ★ 2.42.2：channelListen 现在由独立的 channelReceiver 承担，不再保活点对点接收器。
        if (sender != null || !listenIds.isEmpty()) {
            return;
        }
        stopReceiver();
    }

    /**
     * 点「送声音」：把我的声音送给这台（<b>可以同时送给好几台</b>，不再互斥）。
     *
     * <p>为什么改成可累加（2026-10-14 用户反馈）：用户要「📢 广播我的声音」和
     * "每台设备独立的收/送电平条"，这两条的前提都是"一次采集、同时送给多台"。
     * 采集仍然只有一份（见 {@link #syncSenderTargets()}），多送一台只是多一个收包人。
     */
    public void setSending(Discovery.Peer p, boolean on) {
        if (p == null) {
            return;
        }
        if (on && !isStarted()) {
            start();
        }
        if (localPublicZone()) {
            return;      // ★ 2.72：公域屏蔽点对点；私域允许
        }
        if (on && isPublicZonePeer(p)) {
            Log.i(TAG, "对方在域中，拒绝点对点送声：" + p.label());
            return;
        }
        String id = idOf(p);
        synchronized (lock) {
            if (on) {
                sendIds.add(id);
            } else {
                sendIds.remove(id);
            }
            syncSenderTargets();
            // ★ 第 2 档：开始/停止送声都要让静音状态跟上（停了最后一台就立刻还原音量）。
            syncSilentVolume();
            if (sendIds.isEmpty() && !broadcastOn) {
                // 送声停了、又没有别的收听目标：接收器只是刚才为了收对端统计才开着的，
                // 一起收掉（否则它会一直占着 UDP 端口和一个 WifiLock）。
                // ★ 但「听广播」开着就不能收 —— 那正是它存在的理由。
                // ★ 2.61：不再在停送/空闲时释放 MediaProjection —— 用户明确要求
                //   「手机软件只弹一次，而不是每次使用音频都弹出」。授权在 App 存活期间保留，
                //   下次切换音源/进入私域直接复用；只有系统收回或整个 App 停止时才释放。
                stopReceiverIfIdle();
            }
        }
    }

    // ────────────────── ★ 2026-12-20「私域」：多设备单个耳机（同时收听 + 发声） ──────────────────

    public boolean zoneOn() {
        synchronized (lock) {
            return zoneOn;
        }
    }

    /** 域模式："" 关闭 / "public" 公域 / "private" 私域（调用方须持 lock）。 */
    private String zoneModeLocked() {
        if (!zoneOn || zoneState <= 0) {
            return "";
        }
        if (zoneServer || (zoneMaster != null && !zoneMaster.isEmpty())) {
            return "private";
        }
        return "public";
    }

    public String zoneMode() {
        synchronized (lock) {
            return zoneModeLocked();
        }
    }

    public int zoneState() {
        return zoneState;
    }

    /**
     * ★ 2.54.20 / 2.54.22：域外点对点/广播的「外放档」本机声音采集走系统投屏授权
     * （AudioPlaybackCapture），不能走无线调试 REMOTE_SUBMIX：REMOTE_SUBMIX 改道后手机本来没声，
     * 要靠 AudioSend 的监听音轨把采到的 PCM 再播回扬声器；K90 上这条监听回路会拖慢采音线程或
     * 被回采，导致电脑端声音卡顿、音质断崖下降。
     *
     * <p>★ 2026-12-29 用户明确：只要已配对且无线调试当前可用，**域内激活与出声都优先走
     * 无线调试**（可像蓝牙耳机一样自由调送音设备音量）；只有无线调试不可用（系统关闭/连不上、
     * 蓝牙输出）时才由 AudioSend/MainActivity 自动兜底投屏（见 CapturePolicy）。
     */
    public boolean needsProjectionForPlayback() {
        synchronized (lock) {
            if (zoneOn && zoneState > 0) {
                return CapturePolicy.zoneRequiresProjection(
                        Build.VERSION.SDK_INT, zoneState, sourceKind);
            }
            return (broadcastOn || !sendIds.isEmpty()) && effectiveSendMode() == 1;
        }
    }

    /**
     * ★ 2.54.22：用户即将开始的送声（点对点/广播）会不会进入「外放档」（手机同时外放）。
     * 界面在点送声/广播前据此决定要不要先弹投屏授权确认；还没选目标时按 sendModePref 预判
     * （0 未送声 / 1 外放档 下次都会按外放档开始，只有明确选过静音档 2 才免弹窗）。
     */
    public boolean sendWouldPlayOutLoud() {
        synchronized (lock) {
            if (zoneOn && zoneState > 0) {
                return zoneState == 2;
            }
            if (broadcastOn || !sendIds.isEmpty()) {
                return effectiveSendMode() == 1;
            }
            // ★ 2026-12-26：停用/新装（0）一律按默认静音档预判，不再先外放再静音。
            return sendModePref == 1;
        }
    }

    /** 当前状态下是否允许用 Elevated（无线调试助手）采音：有声外放播放时禁用。 */
    private boolean canUseElevatedForCapture() {
        if (needsProjectionForPlayback()) {
            return false;
        }
        return ElevatedAdb.canUseElevatedForRoute(app);
    }

    public boolean zoneMic() {
        return zoneMic;
    }

    public boolean zoneServer() {
        synchronized (lock) {
            return zoneServer;
        }
    }

    public String zoneMaster() {
        String m = zoneMaster;
        return m == null ? "" : m;
    }

    public int zonePort() {
        return zonePort;
    }

    public int zonePortPref() {
        return zonePortPref;
    }

    public String zonePortError() {
        return zonePortError == null ? "" : zonePortError;
    }

    /** ★ 2.54.1：域卡片「本机音量」0~2（只作用于域收听这一路，不影响系统媒体音量）。 */
    public float zoneLocalGain() {
        return zoneLocalGain;
    }

    /**
     * ★ 2.54.18 / 2.54.20：当前音量键是否应控制「送出音量」而不是系统媒体音量。
     *
     * <p>用户 2.54.20 明确语义：
     * · 域内「不出声的送声设备」（激活/state=1，音源开着）：音量键调「域内其它设备听到我」
     *   的大小（送出增益），本机不播放域声音；
     * · 域内「出声设备」（state=2）：音量键必须回到系统媒体音量 —— 出声时本机在放域声音，
     *   用户要能把本机声音调大/调小/关掉，不能让外放声音关不掉（也不再让本机播放音量被
     *   进入域前的旧倍率锁死）；
     * · 点对点/广播：只有纯送声（本机没在播放收到的声音）才由按键调送出；本机正在出声播放
     *   收到的内容时同样交还给系统音量键。
     */
    public boolean volumeKeysControlSend() {
        synchronized (lock) {
            if (!started) {
                return false;
            }
            if (zoneOn && zoneState > 0) {
                if (zoneState == 2) {
                    return false;       // 出声：按键调系统音量（本机播放可调可关）
                }
                return sourceEnabled;   // 激活：不出声，只调送出音量
            }
            // 注意不能用 receiver != null 判断"正在播放"：只要在送声，点对点接收器就会
            // 为收对端统计回话而常驻（ensureReceiver），但它并不出声。
            if (channelListen || !listenIds.isEmpty()) {
                return false;           // 真的在收听（听广播/点对点收听）：按键调系统音量
            }
            // ★ 2.54.22：域外「外放档」(1) 手机在正常外放自己的声音，音量键交还系统媒体音量
            //   （本机可调可关，送出的电平也按外放档乘同一个系统音量）；只有「静音档」(2)
            //   本机不出声时才拦截为送出增益。
            if (effectiveSendMode() != 2) {
                return false;
            }
            AudioSend s = sender;
            return s != null && s.isRunning() && (broadcastOn || !sendIds.isEmpty());
        }
    }

    /** 当前音量键控制的送出音量（0..1，默认 1.0）。 */
    public float sendKeyVolume() {
        return sendKeyVolume;
    }

    /** ★ 2.54.18：音量键调一格送声增益（上下 10%）。返回新的百分比 0..100。 */
    public int adjustSendKeyVolume(int direction) {
        synchronized (lock) {
            float v = sendKeyVolume + (direction >= 0 ? 0.1f : -0.1f);
            v = Math.max(0f, Math.min(1f, Math.round(v * 10f) / 10f));
            if (Math.abs(v - sendKeyVolume) < 0.001f) {
                return Math.round(sendKeyVolume * 100f);
            }
            sendKeyVolume = v;
            AudioSend s = sender;
            if (s != null) {
                try {
                    s.setSendKeyVolume(v);
                } catch (Throwable ignored) {
                }
            }
            Log.i(TAG, "音量键 → 送出音量 " + Math.round(v * 100f) + "%（不改系统媒体音量）");
            return Math.round(v * 100f);
        }
    }

    /** ★ 2.54.1：调节域卡片「本机音量」；立刻生效、持久化，并随信标同步给域内所有设备。 */
    public void setZoneLocalGain(float g) {
        synchronized (lock) {
            applyZoneLocalGainLocked(g);
        }
    }

    private void applyZoneLocalGainLocked(float g) {
        float v = Float.isNaN(g) ? 1f : Math.max(0f, Math.min(2f, g));
        boolean changed = Math.abs(v - zoneLocalGain) > 0.001f;
        zoneLocalGain = v;
        AudioRecv r = channelReceiver;
        if (r != null) {
            try {
                r.setLocalGain(v);
            } catch (Throwable t) {
                Log.w(TAG, "设置域本机音量失败", t);
            }
        }
        if (changed) {
            if (app != null) {
                try {
                    app.getSharedPreferences("audiomixing", Context.MODE_PRIVATE).edit()
                            .putFloat(PREF_ZONE_LOCAL_GAIN, v).apply();
                } catch (Throwable ignored) {
                }
            }
            syncZoneBeaconLocked();
        }
    }

    /** ★ 2.54.3：某台对端当前的域音量（同步值：优先待确认的新值，否则对端信标 zone_vol）。 */
    public float zonePeerVolume(Discovery.Peer p) {
        if (p == null) {
            return 1f;
        }
        synchronized (lock) {
            long now = SystemClock.elapsedRealtime();
            String key = p.nodeId == null ? "" : p.nodeId;
            Float pend = zonePeerVolPending.get(key);
            if (pend != null) {
                Long until = zonePeerVolPendingUntil.get(key);
                if (until == null || now > until) {
                    zonePeerVolPending.remove(key);
                    zonePeerVolPendingUntil.remove(key);
                } else if (Math.abs(p.zoneVol - pend) < 0.01f) {
                    zonePeerVolPending.remove(key);
                    zonePeerVolPendingUntil.remove(key);
                    return pend;
                } else {
                    return pend;
                }
            }
            float v = Float.isNaN(p.zoneVol) ? 1f : p.zoneVol;
            return Math.max(0f, Math.min(2f, v));
        }
    }

    /** ★ 2.54.3：调节某台对端的域音量 → 发控制消息让它本机改（全域网内同步到同一值）。 */
    public String zoneSetPeerVolume(Discovery.Peer p, float g) {
        if (p == null) {
            return "找不到设备";
        }
        synchronized (lock) {
            if (!zoneOn || zoneState <= 0) {
                return "本机还没有打开域";
            }
            if (!p.zoneOn || p.zoneState <= 0 || !zonePeerAllowed(p)) {
                return "「" + p.label() + "」不在当前域中";
            }
            float v = Float.isNaN(g) ? 1f : Math.max(0f, Math.min(2f, g));
            String key = p.nodeId == null ? "" : p.nodeId;
            zonePeerVolPending.put(key, v);
            zonePeerVolPendingUntil.put(key, SystemClock.elapsedRealtime() + 8000L);
            // 立即按新值缩放这一路（等对端信标 zone_vol 确认）
            AudioRecv r = channelReceiver;
            if (r != null && p.host != null && !p.host.isEmpty()) {
                try {
                    r.setZoneHostGain(p.host, v);
                    zonePeerGainApplied.put(p.host, v);
                } catch (Throwable ignored) {
                }
            }
            try {
                JSONObject o = new JSONObject();
                o.put("t", "zone_vol");
                o.put("req", nextZoneReqLocked());
                o.put("vol", Math.round(v * 1000f) / 1000.0);
                sendZoneCtl(o, p.nodeId, p.host);
            } catch (Throwable ignored) {
            }
            Log.i(TAG, "域：已请「" + p.label() + "」把音量调到 " + Math.round(v * 100) + "%");
            return "";
        }
    }

    private static boolean isAndroidPeer(Discovery.Peer p) {
        return p != null && p.platform != null
                && p.platform.trim().toLowerCase(Locale.ROOT).startsWith("android");
    }

    /** ★ 2.54.3：每 500ms 把对端域音量落到 domain 接收器（按 host）；新流/重建后也自动补上。 */
    private void syncZonePeerGainsLocked() {
        AudioRecv r = channelReceiver;
        if (r == null || !zoneOn || zoneState <= 0) {
            return;
        }
        // ★ 2026-12-26：中继成员也按真实设备 host 应用域音量（PCM 流按 originId 映射到它）。
        List<Discovery.Peer> list = zonePeers();
        Map<String, Boolean> seen = new LinkedHashMap<String, Boolean>();
        for (Discovery.Peer p : list) {
            if (p == null || p.host == null || p.host.isEmpty()) {
                continue;
            }
            if (!p.zoneOn || p.zoneState <= 0 || !zonePeerAllowed(p)) {
                continue;
            }
            seen.put(p.host, Boolean.TRUE);
            float v = zonePeerVolume(p);
            Float last = zonePeerGainApplied.get(p.host);
            if (last == null || Math.abs(last - v) > 0.001f) {
                try {
                    r.setZoneHostGain(p.host, v);
                } catch (Throwable ignored) {
                }
                zonePeerGainApplied.put(p.host, v);
            }
        }
        for (java.util.Iterator<Map.Entry<String, Float>> it = zonePeerGainApplied.entrySet().iterator(); it.hasNext(); ) {
            Map.Entry<String, Float> e = it.next();
            if (!seen.containsKey(e.getKey())) {
                try {
                    r.setZoneHostGain(e.getKey(), 1f);
                } catch (Throwable ignored) {
                }
                it.remove();
            }
        }
    }

    /** ★ 2.54.1：当前是否连着耳机（有线耳机/耳麦/蓝牙 A2DP·SCO/USB 耳机等）。
     *  「激活（戴耳机）」状态只有检测到耳机才播放域声音；否则需点「出声」才用扬声器外放。 */
    public boolean zoneHeadphonesConnected() {
        long now = SystemClock.elapsedRealtime();
        if (zoneHpChecked && now - zoneHpCheckedMs < 1000L) {
            return zoneHpValue;
        }
        boolean hp = false;
        try {
            AudioManager am = (AudioManager) app.getSystemService(Context.AUDIO_SERVICE);
            if (am != null) {
                for (android.media.AudioDeviceInfo d : am.getDevices(AudioManager.GET_DEVICES_OUTPUTS)) {
                    int t = d.getType();
                    if (t == android.media.AudioDeviceInfo.TYPE_WIRED_HEADSET
                            || t == android.media.AudioDeviceInfo.TYPE_WIRED_HEADPHONES
                            || t == android.media.AudioDeviceInfo.TYPE_BLUETOOTH_A2DP
                            || t == android.media.AudioDeviceInfo.TYPE_BLUETOOTH_SCO
                            || t == android.media.AudioDeviceInfo.TYPE_USB_HEADSET
                            || t == android.media.AudioDeviceInfo.TYPE_BLE_HEADSET) {
                        hp = true;
                        break;
                    }
                }
            }
        } catch (Throwable ignored) {
        }
        zoneHpChecked = true;
        zoneHpCheckedMs = now;
        zoneHpValue = hp;
        return hp;
    }

    /** ★ 2.54.2：域内是否应在本机播放 —— 只有点过「出声」(state=2) 才播放；激活（没点出声）不播放。 */
    private boolean zoneShouldPlayLocked() {
        return zoneOn && zoneState == 2;
    }

    /** ★ 2.54.2：只有点过「出声」(state=2) 才播放域声音；激活（没点出声）本机不播放（仍可发送）。 */
    public boolean zoneListenPaused() {
        synchronized (lock) {
            return zoneOn && zoneState > 0 && !zoneShouldPlayLocked();
        }
    }

    /** 本机是否打开了域（公域或私域）。关闭 = 对局域网完全隐身。 */
    public boolean zoneInDomain() {
        synchronized (lock) {
            return zoneOn && zoneState > 0;
        }
    }

    /** 私域成员（非服务端）；公域成员不算 joined。 */
    public boolean zoneJoined() {
        synchronized (lock) {
            return zoneOn && !zoneServer && zoneMaster != null && !zoneMaster.isEmpty() && zoneState > 0;
        }
    }

    public String zoneMasterName() {
        synchronized (lock) {
            if (zoneServer) {
                return localName();
            }
            String m = zoneMaster;
            if (m == null || m.isEmpty()) {
                return "";
            }
            Discovery.Peer p = peerByNode(m);
            return p != null ? p.label() : m;
        }
    }

    /**
     * ★ 2.110：监听 WiFi / USB 网络共享 / 有线链路。
     * 只要还有任意一条可用局域网链路（WiFi 无外网也算）就不退出域；全部断开 2 秒后完整退出域。
     * VPN / 蜂窝在 NetBind.faces() 里已被过滤；USB 在部分 ROM 上报成 Ethernet，由 NetPick.kindOf 统一识别。
     */
    private void startZoneNetworkWatchLocked() {
        if (zoneNetCallback != null || app == null) {
            return;
        }
        try {
            android.net.ConnectivityManager cm = (android.net.ConnectivityManager)
                    app.getSystemService(Context.CONNECTIVITY_SERVICE);
            if (cm == null) {
                return;
            }
            zoneNetCm = cm;
            android.net.ConnectivityManager.NetworkCallback cb =
                    new android.net.ConnectivityManager.NetworkCallback() {
                        @Override
                        public void onAvailable(android.net.Network network) {
                            zoneNetDirty = true;
                        }

                        @Override
                        public void onLost(android.net.Network network) {
                            zoneNetDirty = true;
                        }

                        @Override
                        public void onCapabilitiesChanged(android.net.Network network,
                                                          android.net.NetworkCapabilities caps) {
                            zoneNetDirty = true;
                        }

                        @Override
                        public void onLinkPropertiesChanged(android.net.Network network,
                                                           android.net.LinkProperties lp) {
                            zoneNetDirty = true;
                        }
                    };
            int registered = 0;
            int[] transports = new int[]{
                    android.net.NetworkCapabilities.TRANSPORT_WIFI,
                    android.net.NetworkCapabilities.TRANSPORT_ETHERNET,
                    8   // TRANSPORT_USB（API 31 常量值 8）
            };
            for (int tr : transports) {
                try {
                    android.net.NetworkRequest req = new android.net.NetworkRequest.Builder()
                            .addTransportType(tr).build();
                    cm.registerNetworkCallback(req, cb);
                    registered++;
                } catch (Throwable ignored) {
                }
            }
            if (registered > 0) {
                zoneNetCallback = cb;
            }
        } catch (Throwable t) {
            Log.w(TAG, "注册局域网监听失败，将用低频兜底检查", t);
        }
    }

    private void stopZoneNetworkWatchLocked() {
        android.net.ConnectivityManager.NetworkCallback cb = zoneNetCallback;
        zoneNetCallback = null;
        android.net.ConnectivityManager cm = zoneNetCm;
        zoneNetCm = null;
        if (cb != null && cm != null) {
            try {
                cm.unregisterNetworkCallback(cb);
            } catch (Throwable ignored) {
            }
        }
    }

    private boolean hasUsableLanFace() {
        try {
            NetBind nb = zoneNetBind != null ? zoneNetBind : new NetBind(app);
            for (NetPick.Face f : nb.faces("auto")) {
                if (f == null) {
                    continue;
                }
                if (NetPick.isLanKind(f.kind)) {
                    return true;
                }
            }
        } catch (Throwable t) {
            return true;    // 读失败时先不误退
        }
        return false;
    }

    private boolean hasP2pOrBroadcastWorkLocked() {
        return broadcastOn || channelListen || !sendIds.isEmpty() || !listenIds.isEmpty()
                || sender != null || receiver != null || channelReceiver != null;
    }

    /** ★ 2.59.27：所有局域网链路断开满 2 秒后，停止点对点与广播（调用方须持 lock）。 */
    private boolean stopP2pForLanLossLocked() {
        if (!hasP2pOrBroadcastWorkLocked()) {
            return false;
        }
        broadcastOn = false;
        channelListen = false;
        sendIds.clear();
        sendHosts.clear();
        sendLastAliveMs.clear();
        listenIds.clear();
        listenHosts.clear();
        listenPorts.clear();
        autoListenHosts.clear();
        syncSenderTargets();
        stopReceiver();
        stopChannelReceiver();
        syncSilentVolume();
        return true;
    }

    /** 界面取走一条「自动停止点对点/广播」提示（取后清空）。 */
    public String takeP2pAutoStopMessage() {
        String s = p2pAutoStopMsg;
        p2pAutoStopMsg = "";
        return s == null ? "" : s;
    }

    private void clearStaleLanLostMessagesLocked() {
        if (NetPick.shouldClearLanLostMessage(zoneApplyError, true)) {
            zoneApplyError = "";
        }
        if (NetPick.ZONE_LAN_LOST_MESSAGE.equals(zoneAutoExitMsg)) {
            zoneAutoExitMsg = "";
        }
        if (NetPick.P2P_LAN_LOST_MESSAGE.equals(p2pAutoStopMsg)) {
            p2pAutoStopMsg = "";
        }
    }

    private void checkZoneLanWatch() {
        long now = SystemClock.elapsedRealtime();
        boolean inZone;
        boolean p2pWork;
        boolean staleMessage;
        synchronized (lock) {
            inZone = zoneOn || zoneState > 0;
            p2pWork = !inZone && hasP2pOrBroadcastWorkLocked();
            staleMessage = NetPick.shouldClearLanLostMessage(zoneApplyError, true)
                    || NetPick.ZONE_LAN_LOST_MESSAGE.equals(zoneAutoExitMsg)
                    || NetPick.P2P_LAN_LOST_MESSAGE.equals(p2pAutoStopMsg);
        }
        if (!inZone && !p2pWork) {
            zoneNetMissingSince = 0;
            if (!staleMessage) {
                zoneNetDirty = true;
                return;
            }
            // 上次断网自动退出的旧提示：局域网恢复后立即清掉，不一直挂在域页。
            if (!zoneNetDirty && now - zoneNetLastCheckMs < 500L) {
                return;
            }
            zoneNetDirty = false;
            zoneNetLastCheckMs = now;
            if (hasUsableLanFace()) {
                synchronized (lock) {
                    clearStaleLanLostMessagesLocked();
                }
            }
            return;
        }
        if (!zoneNetDirty && now - zoneNetLastCheckMs < 500L) {
            return;
        }
        zoneNetDirty = false;
        zoneNetLastCheckMs = now;
        if (hasUsableLanFace()) {
            zoneNetMissingSince = 0;
            if (staleMessage) {
                synchronized (lock) {
                    clearStaleLanLostMessagesLocked();
                }
            }
            return;
        }
        if (zoneNetMissingSince == 0) {
            zoneNetMissingSince = now;
            return;
        }
        boolean shouldStop = inZone
                ? NetPick.shouldExitDomain(true, false, zoneNetMissingSince, now)
                : NetPick.shouldStopP2pOnLanLoss(true, false, zoneNetMissingSince, now);
        if (!shouldStop) {
            return;
        }
        zoneNetMissingSince = 0;
        synchronized (lock) {
            if (zoneOn || zoneState > 0) {
                if (zoneServer) {
                    kickAllMembersLocked("局域网已断开");
                } else if (zoneJoined()) {
                    sendZoneLeaveLocked(zoneMaster);
                }
                zoneInvites.clear();
                zoneOutInvites.clear();
                zoneApplies.clear();
                zoneOutApply = null;
                exitZoneLocked();
                zoneApplyError = NetPick.ZONE_LAN_LOST_MESSAGE;
                zoneAutoExitMsg = zoneApplyError;
                Log.i(TAG, zoneAutoExitMsg);
            } else if (stopP2pForLanLossLocked()) {
                p2pAutoStopMsg = NetPick.P2P_LAN_LOST_MESSAGE;
                Log.i(TAG, p2pAutoStopMsg);
            }
        }
    }

    /** 界面取走一条「自动退出域」提示（取后清空）。 */
    public String takeZoneAutoExitMessage() {
        String s = zoneAutoExitMsg;
        zoneAutoExitMsg = "";
        return s == null ? "" : s;
    }

    /** ★ 2.110：是否还有真正需要后台前台服务的任务（送声/收听/广播/域/蓝牙/自动化规则）。 */
    public boolean hasActiveWork() {
        synchronized (lock) {
            if (zoneOn || zoneState > 0 || broadcastOn || channelListen || sendingActive) {
                return true;
            }
            if (!sendIds.isEmpty() || !listenIds.isEmpty() || !listenHosts.isEmpty()) {
                return true;
            }
            if (!btWantPorts.isEmpty()) {
                return true;
            }
            if (sender != null || receiver != null || channelReceiver != null) {
                return true;
            }
        }
        try {
            List<Automation.Rule> rules = Automation.load(app);
            if (rules != null && !rules.isEmpty()) {
                return true;
            }
        } catch (Throwable ignored) {
        }
        return false;
    }

    private void syncZoneBeaconLocked() {
        Discovery d = discovery;
        if (d == null) {
            return;
        }
        try {
            d.setZoneEx(zoneOn, zoneModeLocked(), zoneState, zoneMic, zoneServer, zoneMaster);
            d.setZoneVol(zoneLocalGain);
        } catch (Throwable ignored) {
        }
    }

    private void clearZoneBtLocked() {
        if (!zoneBtHost.isEmpty()) {
            btWantPorts.remove(zoneBtHost);
            zoneBtHost = "";
        }
    }

    /** 进入域全双工（调用方须持 lock）：真正关闭点对点/广播旧状态，打开域通道。 */
    private void enterZoneLocked(int st, boolean mic) {
        // ★ 2.60 用户要求：「私域不是默认开启是默认关闭。私域开启后点对点和广播都是关闭。
        //   只要设备进入私域点对点和广播都会被关闭。」——进入域时清掉点对点目标并让
        //   广播开关保持关闭，退出后也不自动恢复（要再用需用户手动重新打开）。
        sendIds.clear();
        listenIds.clear();
        listenHosts.clear();
        listenPorts.clear();
        autoListenHosts.clear();
        zoneSavedListen = false;
        zoneSavedBroadcast = false;
        zoneSavedSourceEnabled = sourceEnabled;
        zoneSavedSourceKind = sourceKind;
        zoneState = st;
        zoneMic = mic;
        // ★ 2.54.20：进入出声时清掉「音量键送出增益」残留（出声状态的音量由系统媒体音量
        //   控制，避免之前在激活里压低过的送出增益让出声时对端/本机莫名其妙变小）。
        if (st == 2) {
            sendKeyVolume = 1f;
        }
        sourceEnabled = true;
        sourceKind = zoneWantSource(st, mic);
        sourceStopReason = "";
        // ★ 2.54.18：先置域发送标记再同步送声档位。旧顺序下 effectiveSendMode() 看到
        //   sendIds 空且 broadcastOn=false 会返回 0，AudioSend 又把 0 当外放档 1 →
        //   「激活」时采音监听轨被误开，手机还会外放（realme 现场）。同时在域内清掉
        //   历史点对点接收器（进域即禁点对点，不能让旧流继续出声）。
        channelListen = true;
        broadcastOn = true;
        stopReceiver();
        AudioSend s = sender;
        if (s != null) {
            try {
                s.setProjection(projection);
                s.setSourceKind(sourceKind);
                s.setSendMode(effectiveSendMode()); // ★ 域内激活=静音源档(2) / 出声=外放档(1)
                s.setSendKeyVolume(st == 2 ? 1f : sendKeyVolume);
                // ★ 2026-12-29：域内激活/出声都优先无线调试，不通自动兜底投屏（needsProjectionForPlayback 域内恒 false）
                s.setPreferProjection(needsProjectionForPlayback());
            } catch (Throwable ignored) {
            }
        }
        zonePeerGainApplied.clear();
        stopChannelReceiver();
        ensureChannelReceiver();
        syncSenderTargets();
        // ★ 2.54.2：域内停用旧的「送声中 · 手机静音」档 —— 否则整个 STREAM_MUSIC 被静音，
        //   连「出声」的域播放也会一起没声（现场：K90 旧静音档残留，手机显示出声却没声音）。
        syncSilentVolume();
        lastSendError = "";
        syncZoneBeaconLocked();
        try {
            MixService.safeStart(app);
        } catch (Throwable ignored) {
        }
    }

    /** 退出域（完全关闭）：点对点/广播保持关闭；恢复音源设置（调用方须持 lock）。 */
    private void exitZoneLocked() {
        clearZoneBtLocked();
        zoneMasterMissingSince = 0;
        zoneMasterNotServerSince = 0;
        zoneOn = false;
        zoneState = 0;
        zoneMic = false;
        zoneServer = false;
        zoneMaster = "";
        zonePort = 0;
        zonePortError = "";
        zonePortNotifyMs = 0;
        channelListen = false;
        broadcastOn = false;
        sourceEnabled = zoneSavedSourceEnabled;
        sourceKind = zoneSavedSourceKind;
        sendKeyVolume = 1f;
        zonePeerGainApplied.clear();
        stopChannelReceiver();
        AudioSend s = sender;
        if (s != null) {
            try {
                s.setSourceKind(sourceKind);
                s.setSendMode(sendModePref >= 2 ? 2 : 1);   // ★ 2.54.2：退出域恢复用户之前的送声档位
                s.setSendKeyVolume(1f);
                s.setPreferProjection(false);
            } catch (Throwable ignored) {
            }
        }
        syncSenderTargets();
        syncZoneBeaconLocked();
        // ★ 2.57：退出域不释放 MediaProjection —— 用户在 App 存活期间只授权一次。
        syncSilentVolume();
    }

    /** ★ 2.54：退出私域 → 回到公域（域仍打开）：关掉专用端口、改回广播口接收、清私域状态。 */
    private void backToPublicLocked() {
        zoneServer = false;
        zoneMaster = "";
        zonePort = 0;
        zonePortError = "";
        zonePortNotifyMs = 0;
        zoneInvites.clear();
        zoneOutApply = null;
        if (zoneOn) {
            if (zoneState <= 0) {
                zoneState = 1;
                zoneMic = false;
            }
            stopChannelReceiver();
            ensureChannelReceiver();
            syncSenderTargets();
        } else {
            exitZoneLocked();
            return;
        }
        syncZoneBeaconLocked();
    }

    private void changeZoneRoleLocked(int state, boolean mic) {
        int st = state == 2 ? 2 : 1;
        zoneState = st;
        zoneMic = mic;
        // ★ 2.54.20：进「出声」时清掉激活档期间调的送出增益（出声按键归系统音量）；
        //   回到激活时从 100% 重新开始，避免旧增益让屏幕外的人听得忽大忽小。
        if (st == 2) {
            sendKeyVolume = 1f;
        }
        sourceKind = zoneWantSource(st, mic);
        AudioSend s = sender;
        if (s != null) {
            try {
                s.setSourceKind(sourceKind);
                s.setSendMode(effectiveSendMode());
                s.setSendKeyVolume(st == 2 ? 1f : sendKeyVolume);
                // ★ 2026-12-29：激活/出声都优先无线调试，不通再自动兜底投屏
                s.setPreferProjection(needsProjectionForPlayback());
            } catch (Throwable ignored) {
            }
        }
        // ★ 2.54.18：域内点对点已禁用，角色切换时也清掉可能残留的点对点接收器。
        stopReceiver();
        stopChannelReceiver();
        ensureChannelReceiver();
        syncSenderTargets();
        // ★ 2.54.3：角色切换立即同步静音（激活=静音源 / 出声=本机播放）。
        syncSilentVolume();
        syncZoneBeaconLocked();
    }

    private static int zoneWantSource(int st, boolean mic) {
        if (st == 1 && mic) {
            return AudioSend.SRC_MIC;
        }
        return AudioSend.playbackSupported() ? AudioSend.SRC_PLAYBACK : AudioSend.SRC_MIC;
    }

    /** ★ 2.54 域总开关：关 = 对局域网完全隐身（无法被加入任何域，也不会被标记）；开 = 进入公域。 */
    public void setZoneOn(boolean on) {
        if (on && !isStarted()) {
            start();
        }
        synchronized (lock) {
            if (on) {
                if (zoneOn && zoneState > 0) {
                    return;
                }
                zoneOn = true;
                zoneServer = false;
                zoneMaster = "";
                zonePort = 0;
                zonePortError = "";
                zoneInvites.clear();
                zoneOutInvites.clear();
                zoneApplies.clear();
                zoneOutApply = null;
                zoneApplyError = "";
                zoneMasterMissingSince = 0;
                zoneMasterNotServerSince = 0;
                if (zoneState <= 0) {
                    zoneState = 1;
                }
                enterZoneLocked(zoneState == 2 ? 2 : 1, false);
                Log.i(TAG, "域已打开：进入公域（所有打开域的设备自动互通）");
                return;
            }
            if (!zoneOn && zoneState <= 0) {
                return;
            }
            if (zoneServer) {
                kickAllMembersLocked("服务端已关闭域");
            } else if (zoneJoined()) {
                sendZoneLeaveLocked(zoneMaster);
            }
            zoneInvites.clear();
            zoneOutInvites.clear();
            zoneApplies.clear();
            zoneOutApply = null;
            exitZoneLocked();
            Log.i(TAG, "域已关闭：对局域网完全隐身（不能被加入任何域，也不会被标记）");
        }
    }

    /** 兼容旧入口：state>0 打开域（进公域）并设置角色；state=0 关闭域。 */
    public void setZoneState(int state, Boolean micOpt) {
        if (state > 0 && !isStarted()) {
            start();
        }
        synchronized (lock) {
            int st = Math.max(0, Math.min(2, state));
            boolean mic = micOpt == null ? zoneMic : micOpt.booleanValue();
            if (st <= 0) {
                if (zoneOn) {
                    setZoneOn(false);
                } else {
                    zoneState = 0;
                    zoneMic = false;
                    syncZoneBeaconLocked();
                }
                return;
            }
            if (!zoneOn || zoneState <= 0) {
                zoneOn = true;
                zoneServer = false;
                zoneMaster = "";
                zonePort = 0;
                enterZoneLocked(st, mic);
            } else {
                changeZoneRoleLocked(st, mic);
            }
        }
    }

    /** ★ 2.54：挑一个本机可用的私域端口（纯计算，不碰网络）：用户指定优先，否则随机高位端口。 */
    private int pickZonePort(int pref) {
        int[] reserved = {audioPort, broadcastPort, Proto.DEFAULT_AUDIO_PORT, Proto.DEFAULT_DISCOVERY_PORT};
        if (pref > 0) {
            if (pref < 1024 || pref > 65534) {
                return -1;
            }
            for (int r : reserved) {
                if (r == pref) {
                    return -1;
                }
            }
            return pref;
        }
        java.util.Random rnd = new java.util.Random();
        for (int i = 0; i < 32; i++) {
            int p = 49152 + rnd.nextInt(65534 - 49152 + 1);
            boolean skip = false;
            for (int r : reserved) {
                if (r == p) {
                    skip = true;
                    break;
                }
            }
            if (!skip) {
                return p;
            }
        }
        return -1;
    }

    /** 服务端把当前私域专用端口私下发给每个在线成员（调用方须持 lock）。 */
    private void notifyZonePortLocked() {
        if (!zoneServer || !"private".equals(zoneModeLocked()) || zonePort <= 0) {
            return;
        }
        String me = localNodeId();
        if (me.isEmpty()) {
            return;
        }
        zonePortNotifyMs = SystemClock.elapsedRealtime();
        for (Discovery.Peer p : peers()) {
            if (p == null || !p.online() || !p.zoneOn) {
                continue;
            }
            if (!me.equals(p.zoneMaster) || p.zoneState <= 0 || !"private".equals(zoneModeOfPeer(p))) {
                continue;
            }
            try {
                JSONObject o = new JSONObject();
                o.put("t", "zone_port");
                o.put("port", zonePort);
                sendZoneCtl(o, p.nodeId, p.host);
            } catch (Throwable ignored) {
            }
        }
    }

    /** 成员收到服务端协商的端口后切换收发端口（调用方须持 lock）。 */
    private void applyPrivatePortLocked(int port) {
        if (port < 1024 || port > 65534) {
            return;
        }
        if (port == zonePort) {
            return;
        }
        zonePort = port;
        zonePortError = "";
        if (zoneState > 0) {
            stopChannelReceiver();
            ensureChannelReceiver();
        }
        syncSenderTargets();
        Log.i(TAG, "私域端口已切换为 " + port + "（由服务端协商）");
    }

    /** ★ 2.54 私域服务端开关：打开 = 主持私域并协商专用端口（随机/手动）；关闭 = 移出成员并回公域。 */
    public void setZoneServer(boolean on) {
        synchronized (lock) {
            if (on) {
                if (!zoneOn || zoneState <= 0) {
                    zoneOn = true;
                    if (zoneState <= 0) {
                        zoneState = 1;
                    }
                }
                if (!zoneMaster.isEmpty()) {
                    sendZoneLeaveLocked(zoneMaster);
                    clearZoneBtLocked();
                }
                if (zoneServer && zonePort > 0 && "private".equals(zoneModeLocked())) {
                    return;
                }
                int pref = zonePortPref;
                int chosen = pickZonePort(pref);
                if (chosen <= 0) {
                    zonePortError = pref > 0
                            ? ("私域端口 " + pref + " 和点对点/广播/发现端口冲突，请换一个")
                            : "没有找到可用的私域端口，请手动指定一个（1024-65534）";
                    Log.w(TAG, zonePortError);
                    return;
                }
                zoneServer = true;
                zoneMaster = "";
                zonePort = chosen;
                zonePortError = "";
                zoneInvites.clear();
                zoneOutInvites.clear();
                zoneApplies.clear();
                zoneOutApply = null;
                zoneApplyError = "";
                zoneMasterMissingSince = 0;
                zoneMasterNotServerSince = 0;
                if (zoneState <= 0) {
                    zoneState = 1;
                }
                enterZoneLocked(zoneState == 2 ? 2 : 1, zoneMic);
                zonePortNotifyMs = 0;
                notifyZonePortLocked();
                Log.i(TAG, "私域服务端已开启：专用端口 " + zonePort + "（成员将自动切换）");
            } else {
                boolean was = zoneServer;
                if (was) {
                    kickAllMembersLocked("服务端已关闭私域");
                    zoneOutInvites.clear();
                    zoneApplies.clear();
                }
                if (!zoneMaster.isEmpty()) {
                    sendZoneLeaveLocked(zoneMaster);
                    clearZoneBtLocked();
                }
                zoneServer = false;
                zoneMaster = "";
                zoneInvites.clear();
                zoneOutApply = null;
                zoneApplyError = "";
                zoneMasterMissingSince = 0;
                zoneMasterNotServerSince = 0;
                if (zoneOn) {
                    backToPublicLocked();
                    Log.i(TAG, was ? "私域服务端已关闭：回到公域" : "私域：回到公域");
                } else {
                    zonePort = 0;
                    zonePortError = "";
                    if (zoneState > 0) {
                        exitZoneLocked();
                    } else {
                        syncZoneBeaconLocked();
                    }
                }
            }
        }
    }

    /** ★ 2.54：手动指定私域专用端口（仅私域服务端）。port=0 = 恢复随机并立即换新端口。 */
    public String zoneSetPort(int port) {
        synchronized (lock) {
            if (!zoneServer || !"private".equals(zoneModeLocked())) {
                return "只有正在主持私域的服务端才能设置私域端口";
            }
            if (port != 0 && (port < 1024 || port > 65534)) {
                return "私域端口必须在 1024-65534 之间";
            }
            int chosen = pickZonePort(port);
            if (chosen <= 0) {
                return "私域端口 " + port + " 和点对点/广播/发现端口冲突，请换一个";
            }
            zonePortPref = port > 0 ? port : 0;
            saveZonePrefs();
            if (chosen == zonePort) {
                return "";
            }
            zonePort = chosen;
            zonePortError = "";
            stopChannelReceiver();
            ensureChannelReceiver();
            syncSenderTargets();
            zonePortNotifyMs = 0;
            notifyZonePortLocked();
            Log.i(TAG, "私域端口已改为 " + zonePort + "（成员将自动切换）");
            return "";
        }
    }

    /** 成员设备退出当前私域：域仍打开时回到公域。 */
    public void zoneLeave() {
        synchronized (lock) {
            if (zoneServer) {
                setZoneServer(false);
                return;
            }
            if (zoneMaster.isEmpty()) {
                return;
            }
            sendZoneLeaveLocked(zoneMaster);
            clearZoneBtLocked();
            zoneMaster = "";
            zonePort = 0;
            zonePortError = "";
            zoneOutApply = null;
            zoneInvites.clear();
            zoneApplyError = "";
            zoneMasterMissingSince = 0;
            zoneMasterNotServerSince = 0;
            if (zoneOn) {
                backToPublicLocked();
                Log.i(TAG, "已退出私域，回到公域");
            } else if (zoneState > 0) {
                exitZoneLocked();
                Log.i(TAG, "已退出私域");
            } else {
                syncZoneBeaconLocked();
            }
        }
    }

    /** 已打开域后切换本机角色：1 激活（戴耳机全双工）/ 2 出声（扬声器外放）。 */
    public void zoneSetRole(int state) {
        synchronized (lock) {
            if (!zoneOn || zoneState <= 0) {
                return;
            }
            changeZoneRoleLocked(state == 2 ? 2 : 1, zoneMic);
        }
    }

    public void zoneSetMic(boolean on) {
        synchronized (lock) {
            if (!zoneOn || zoneState <= 0) {
                return;
            }
            changeZoneRoleLocked(zoneState <= 0 ? 1 : zoneState, on);
        }
    }

    private void joinZoneLocked(String masterId, String host, String name) {
        joinZoneLocked(masterId, host, name, 0);
    }

    private void joinZoneLocked(String masterId, String host, String name, int port) {
        String m = masterId == null ? "" : masterId.trim();
        if (m.isEmpty()) {
            return;
        }
        if (zoneServer) {
            setZoneServer(false);
        }
        if (!zoneMaster.isEmpty() && !zoneMaster.equals(m)) {
            sendZoneLeaveLocked(zoneMaster);
            clearZoneBtLocked();
        }
        zoneOn = true;
        zoneServer = false;
        zoneMaster = m;
        zonePort = (port >= 1024 && port <= 65534) ? port : 0;
        zonePortError = "";
        zoneInvites.clear();
        zoneOutApply = null;
        zoneApplyError = "";
        zoneMasterMissingSince = 0;
        zoneMasterNotServerSince = 0;
        if (zoneState <= 0) {
            enterZoneLocked(1, false);
        } else {
            changeZoneRoleLocked(1, false);
        }
        zoneTryBluetoothFirst();
        Log.i(TAG, "已加入私域：" + (name == null || name.isEmpty() ? m : name)
                + (zonePort > 0 ? ("（专用端口 " + zonePort + "）") : "（等待服务端协商专用端口）"));
    }

    private long nextZoneReqLocked() {
        long now = System.currentTimeMillis() % 2000000000L;
        zoneReqSeq = Math.max(zoneReqSeq + 1, now);
        return zoneReqSeq;
    }

    private boolean sendZoneCtl(JSONObject body, String targetNodeId, String host) {
        return sendCtlTo(body, targetNodeId, host, 0);
    }

    /** ★ 2.94：向指定节点单播控制消息；找不到对端时用 fallbackPort（如分享消息里带的电脑发现端口）。 */
    private boolean sendCtlTo(JSONObject body, String targetNodeId, String host, int fallbackPort) {
        try {
            Discovery d = discovery;
            if (d == null) {
                return false;
            }
            body.put("from", d.nodeId());
            body.put("from_name", localName());
            // ★ 2026-12-26：目标是电脑跨网段中继来的设备时，本机直接发给它是不通的；
            //   把指令包一层 zone_relay_cmd 交给中继电脑（同一局域网的电脑），由它转给真正目标。
            if (targetNodeId != null && !targetNodeId.isEmpty()) {
                Discovery.Peer rp = relayedByNode(targetNodeId);
                if (rp != null && rp.relayHost != null && !rp.relayHost.isEmpty()) {
                    JSONObject wrap = new JSONObject();
                    wrap.put("t", "zone_relay_cmd");
                    wrap.put("req", body.optLong("req", System.currentTimeMillis() & 0x7fffffff));
                    wrap.put("to", rp.nodeId);
                    wrap.put("cmd", body);
                    wrap.put("from", d.nodeId());
                    wrap.put("from_name", localName());
                    Discovery.Peer relayPeer = null;
                    if (rp.relayNodeId != null && !rp.relayNodeId.isEmpty()) {
                        relayPeer = peerByNode(rp.relayNodeId);
                    }
                    if (relayPeer == null) {
                        for (Discovery.Peer q : peers()) {
                            if (q != null && !q.relayed && q.hasHost(rp.relayHost)) {
                                relayPeer = q;
                                break;
                            }
                        }
                    }
                    int relayPort = (relayPeer != null && relayPeer.discPort > 0)
                            ? relayPeer.discPort : Proto.DEFAULT_DISCOVERY_PORT;
                    return d.sendControl(wrap.toString(), rp.relayHost, relayPort);
                }
            }
            Discovery.Peer p = null;
            if (targetNodeId != null && !targetNodeId.isEmpty()) {
                p = peerByNode(targetNodeId);
            }
            if (p == null && host != null && !host.isEmpty()) {
                p = peerByHost(host);
            }
            String h = (p != null && p.host != null && !p.host.isEmpty()) ? p.host : host;
            if (h == null || h.isEmpty()) {
                return false;
            }
            int port = (p != null && p.discPort > 0) ? p.discPort
                    : (fallbackPort > 0 ? fallbackPort : Proto.DEFAULT_DISCOVERY_PORT);
            return d.sendControl(body.toString(), h, port);
        } catch (Throwable t) {
            Log.w(TAG, "发送控制消息失败（已忽略）", t);
            return false;
        }
    }

    private void sendZoneLeaveLocked(String master) {
        if (master == null || master.isEmpty()) {
            return;
        }
        try {
            JSONObject o = new JSONObject();
            o.put("t", "zone_leave");
            o.put("req", nextZoneReqLocked());
            sendZoneCtl(o, master, "");
        } catch (Throwable ignored) {
        }
    }

    private void sendZoneKickLocked(String targetId, String host, String reason) {
        try {
            JSONObject o = new JSONObject();
            o.put("t", "zone_kick");
            o.put("req", nextZoneReqLocked());
            o.put("reason", reason == null ? "" : reason);
            sendZoneCtl(o, targetId, host);
        } catch (Throwable ignored) {
        }
    }

    private void kickAllMembersLocked(String reason) {
        String me = localNodeId();
        if (me.isEmpty()) {
            return;
        }
        long now = SystemClock.elapsedRealtime();
        try {
            for (Discovery.Peer p : peers()) {
                if (p == null || !p.online()) {
                    continue;
                }
                if (me.equals(p.zoneMaster) && p.zoneState > 0) {
                    zoneKickUntil.put(p.nodeId, now + 10000L);
                    zoneKickSentMs.put(p.nodeId, now);
                    zoneKickHideUntil.put(p.nodeId, now + 10000L);
                    sendZoneKickLocked(p.nodeId, p.host, reason);
                }
            }
        } catch (Throwable t) {
            Log.w(TAG, "移出私域成员失败", t);
        }
    }

    private String localNodeId() {
        Discovery d = discovery;
        return d != null ? d.nodeId() : "";
    }

    /** 供界面识别"本机是不是某私域服务端"用的节点 id（= 信标里的 id）。 */
    public String localId() {
        return localNodeId();
    }

    /** 对端的域模式：""（没开域/状态不完整）/ "public" / "private"（老信标按 server/master 兜底）。 */
    private static String zoneModeOfPeer(Discovery.Peer p) {
        if (p == null || !p.zoneOn || p.zoneState <= 0) {
            return "";
        }
        if ("public".equals(p.zoneMode) || "private".equals(p.zoneMode)) {
            return p.zoneMode;
        }
        return (p.zoneServer || (p.zoneMaster != null && !p.zoneMaster.isEmpty())) ? "private" : "";
    }

    /**
     * ★ 2.75（用户第 2 条）：开启域或私域的设备都不支持点对点与广播（在点对点/广播不可见）。
     * 方法名保留兼容旧调用；语义已覆盖公域 + 私域（只要对端 zoneOn 且 zoneState>0）。
     */
    public static boolean isPublicZonePeer(Discovery.Peer p) {
        return !zoneModeOfPeer(p).isEmpty();
    }

    /** 本机当前是否在域中（公域或私域，调用方须持 lock）—— 在域中不支持点对点与广播。 */
    private boolean localPublicZoneLocked() {
        return zoneOn && zoneState > 0;
    }

    public boolean localPublicZone() {
        synchronized (lock) {
            return localPublicZoneLocked();
        }
    }

    /** 对端是不是「本机当前域」的声音互通对象（公域=公域设备；私域=同一私域成员）。 */
    private boolean zonePeerAllowed(Discovery.Peer p) {
        String myMode = zoneModeLocked();
        String pm = zoneModeOfPeer(p);
        if (myMode.isEmpty() || pm.isEmpty()) {
            return false;
        }
        if ("public".equals(myMode)) {
            return "public".equals(pm);
        }
        if (!"private".equals(pm)) {
            return false;
        }
        if (zoneServer) {
            String me = localNodeId();
            return !me.isEmpty() && me.equals(p.zoneMaster) && p.zoneState > 0;
        }
        if (zoneMaster == null || zoneMaster.isEmpty()) {
            return false;
        }
        if (zoneMaster.equals(p.nodeId)) {
            return p.zoneServer;
        }
        return zoneMaster.equals(p.zoneMaster) && p.zoneState > 0;
    }

    /**
     * ★ 2.54：域音频准入（广播口 + 私域专用端口）。
     * <ul>
     *   <li>本机在公域：只收同样打开域且在公域的设备；</li>
     *   <li>本机在私域：只收同一私域成员（服务端/同服务端成员）；</li>
     *   <li>本机域关闭：任何打开域的设备（公域/私域）的声音都不收，就像这个模式不存在。</li>
     * </ul>
     */
    private boolean zoneChannelHostAllowed(String host) {
        Discovery.Peer p = peerByHost(host);
        if (zoneInDomain()) {
            return p != null && zonePeerAllowed(p);
        }
        if (p == null) {
            return true;
        }
        return zoneModeOfPeer(p).isEmpty();
    }

    // ── 私域双向白名单（服务端设备名单 + 本机可信私域名单）──

    private static String[] zonePeerKeys(Discovery.Peer p) {
        if (p == null) {
            return new String[0];
        }
        return new String[]{p.nodeId, p.deviceId, p.name, p.host};
    }

    private static boolean inZoneList(Set<String> list, String... keys) {
        if (list == null || list.isEmpty()) {
            return false;
        }
        for (String item : list) {
            if (item == null) {
                continue;
            }
            String v = item.trim().toLowerCase(Locale.US);
            if (v.isEmpty()) {
                continue;
            }
            for (String k : keys) {
                if (k != null && k.trim().toLowerCase(Locale.US).equals(v)) {
                    return true;
                }
            }
        }
        return false;
    }

    private boolean zoneWhitelistAllowsLocked(Discovery.Peer p) {
        if (zoneWhitelist.isEmpty()) {
            return true;
        }
        return inZoneList(zoneWhitelist, zonePeerKeys(p));
    }

    private boolean zoneWhitelistAllowsKeysLocked(String... keys) {
        if (zoneWhitelist.isEmpty()) {
            return true;
        }
        return inZoneList(zoneWhitelist, keys);
    }

    private boolean zoneTrustedAllowsLocked(Discovery.Peer p) {
        if (zoneTrusted.isEmpty()) {
            return true;
        }
        return inZoneList(zoneTrusted, zonePeerKeys(p));
    }

    private boolean zoneTrustedAllowsKeysLocked(String... keys) {
        if (zoneTrusted.isEmpty()) {
            return true;
        }
        return inZoneList(zoneTrusted, keys);
    }

    public List<String> zoneWhitelist() {
        synchronized (lock) {
            return new ArrayList<String>(zoneWhitelist);
        }
    }

    public List<String> zoneTrusted() {
        synchronized (lock) {
            return new ArrayList<String>(zoneTrusted);
        }
    }

    public boolean zoneWhitelistHas(Discovery.Peer p) {
        synchronized (lock) {
            return inZoneList(zoneWhitelist, zonePeerKeys(p));
        }
    }

    public boolean zoneTrustedHas(Discovery.Peer p) {
        synchronized (lock) {
            return inZoneList(zoneTrusted, zonePeerKeys(p));
        }
    }

    public boolean zoneWhitelistAllows(Discovery.Peer p) {
        synchronized (lock) {
            return zoneWhitelistAllowsLocked(p);
        }
    }

    public boolean zoneTrustedAllows(Discovery.Peer p) {
        synchronized (lock) {
            return zoneTrustedAllowsLocked(p);
        }
    }

    private Discovery.Peer peerByAnyKey(String raw) {
        String text = raw == null ? "" : raw.trim();
        if (text.isEmpty()) {
            return null;
        }
        Discovery.Peer p = peerByNode(text);
        if (p != null) {
            return p;
        }
        p = peerByHost(text);
        if (p != null) {
            return p;
        }
        for (Discovery.Peer q : peers()) {
            if (q != null && text.equalsIgnoreCase(q.label())) {
                return q;
            }
        }
        return null;
    }

    private void zoneListModify(Set<String> set, String pref, String raw, boolean add) {
        String text = raw == null ? "" : raw.trim();
        if (text.isEmpty()) {
            return;
        }
        Discovery.Peer p = peerByAnyKey(text);
        String ident = (p != null && p.nodeId != null && !p.nodeId.isEmpty()) ? p.nodeId : text;
        synchronized (lock) {
            if (add) {
                set.add(ident);
            } else {
                java.util.Iterator<String> it = set.iterator();
                while (it.hasNext()) {
                    String v = it.next();
                    if (v == null) {
                        it.remove();
                        continue;
                    }
                    if (v.equalsIgnoreCase(ident) || v.equalsIgnoreCase(text)
                            || (p != null && (v.equalsIgnoreCase(p.name)
                            || (p.host != null && v.equalsIgnoreCase(p.host))))) {
                        it.remove();
                    }
                }
            }
        }
        saveZonePrefs();
        Log.i(TAG, (add ? "白名单添加 " : "白名单移除 ") + text);
    }

    public void zoneWhitelistAdd(String raw) {
        zoneListModify(zoneWhitelist, PREF_ZONE_WHITELIST, raw, true);
    }

    public void zoneWhitelistRemove(String raw) {
        zoneListModify(zoneWhitelist, PREF_ZONE_WHITELIST, raw, false);
    }

    public void zoneWhitelistClear() {
        synchronized (lock) {
            zoneWhitelist.clear();
        }
        saveZonePrefs();
    }

    public void zoneTrustedAdd(String raw) {
        zoneListModify(zoneTrusted, PREF_ZONE_TRUSTED, raw, true);
    }

    public void zoneTrustedRemove(String raw) {
        zoneListModify(zoneTrusted, PREF_ZONE_TRUSTED, raw, false);
    }

    public void zoneTrustedClear() {
        synchronized (lock) {
            zoneTrusted.clear();
        }
        saveZonePrefs();
    }

    private static List<String> splitZoneList(String raw) {
        List<String> out = new ArrayList<String>();
        if (raw == null || raw.isEmpty()) {
            return out;
        }
        for (String part : raw.split("\n")) {
            String v = part == null ? "" : part.trim();
            if (!v.isEmpty() && !out.contains(v)) {
                out.add(v);
            }
        }
        return out;
    }

    private void loadZonePrefs() {
        if (app == null) {
            return;
        }
        try {
            android.content.SharedPreferences sp = app.getSharedPreferences("audiomixing", Context.MODE_PRIVATE);
            synchronized (lock) {
                zoneWhitelist.clear();
                zoneWhitelist.addAll(splitZoneList(sp.getString(PREF_ZONE_WHITELIST, "")));
                zoneTrusted.clear();
                zoneTrusted.addAll(splitZoneList(sp.getString(PREF_ZONE_TRUSTED, "")));
                int pref = sp.getInt(PREF_ZONE_PORT_PREF, 0);
                zonePortPref = (pref >= 1024 && pref <= 65534) ? pref : 0;
                float lg = sp.getFloat(PREF_ZONE_LOCAL_GAIN, 1f);
                zoneLocalGain = Float.isNaN(lg) ? 1f : Math.max(0f, Math.min(2f, lg));
            }
        } catch (Throwable t) {
            Log.w(TAG, "读私域白名单失败（按空名单处理）", t);
        }
    }

    private void saveZonePrefs() {
        if (app == null) {
            return;
        }
        String wl;
        String tr;
        int pref;
        synchronized (lock) {
            pref = zonePortPref;
            StringBuilder a = new StringBuilder();
            for (String v : zoneWhitelist) {
                if (v != null && !v.trim().isEmpty()) {
                    if (a.length() > 0) a.append('\n');
                    a.append(v.trim());
                }
            }
            StringBuilder b = new StringBuilder();
            for (String v : zoneTrusted) {
                if (v != null && !v.trim().isEmpty()) {
                    if (b.length() > 0) b.append('\n');
                    b.append(v.trim());
                }
            }
            wl = a.toString();
            tr = b.toString();
        }
        try {
            app.getSharedPreferences("audiomixing", Context.MODE_PRIVATE).edit()
                    .putString(PREF_ZONE_WHITELIST, wl)
                    .putString(PREF_ZONE_TRUSTED, tr)
                    .putInt(PREF_ZONE_PORT_PREF, pref)
                    .putFloat(PREF_ZONE_LOCAL_GAIN, zoneLocalGain)
                    .apply();
        } catch (Throwable t) {
            Log.w(TAG, "存私域白名单失败", t);
        }
    }

    // ── 私域动作（供界面调用；返回空串 = 成功，否则是给用户看的错误说明）──

    public String zoneInvite(Discovery.Peer p) {
        synchronized (lock) {
            if (!zoneServer) {
                return "只有打开私域开关、承担服务端角色的设备才能邀请设备";
            }
            if (p == null) {
                return "找不到这台设备";
            }
            String pm = zoneModeOfPeer(p);
            if (pm.isEmpty()) {
                return "「" + p.label() + "」没有打开域功能：无法被加入任何域（对方先打开域后才会出现在可邀请列表）";
            }
            if (p.zoneServer) {
                return "「" + p.label() + "」本身也是私域服务端，不能作为成员邀请";
            }
            if (localNodeId().equals(p.zoneMaster) && p.zoneState > 0 && "private".equals(pm)) {
                return "「" + p.label() + "」已在本机私域中";
            }
            if ("private".equals(pm)) {
                return "「" + p.label() + "」已在其它私域中，请先让对方退出那个私域";
            }
            if (!zoneWhitelistAllowsLocked(p)) {
                return "「" + p.label() + "」不在私域白名单中：请先把它加入白名单再邀请";
            }
            // ★ 2.75（用户第 3 条）：只有服务端白名单“明确包含”它（非空名单命中）才带 wl=1；
            //   对方再核对它自己的可信名单，双方都明确命中就自动接受（类似智连）。
            boolean wlStrict = !zoneWhitelist.isEmpty() && inZoneList(zoneWhitelist, zonePeerKeys(p));
            long now = SystemClock.elapsedRealtime();
            ZoneReq existing = null;
            for (ZoneReq z : zoneOutInvites.values()) {
                if (z.peer.equals(p.nodeId) || (!p.host.isEmpty() && p.host.equals(z.host))) {
                    existing = z;
                    break;
                }
            }
            if (existing == null) {
                long req = nextZoneReqLocked();
                existing = new ZoneReq(req, p.nodeId, p.label(), p.host, now);
                zoneOutInvites.put(req, existing);
                Log.i(TAG, "向「" + p.label() + "」发出私域邀请（" + (wlStrict ? "白名单命中，若互为白名单将自动接受" : "等待对方手动同意") + "）");
            }
            existing.wl = wlStrict;
            try {
                JSONObject o = new JSONObject();
                o.put("t", "zone_invite");
                o.put("req", existing.req);
                o.put("port", zonePort);
                o.put("wl", wlStrict ? 1 : 0);
                sendZoneCtl(o, p.nodeId, p.host);
            } catch (Throwable t) {
                return "邀请消息组装失败";
            }
            existing.lastSentMs = SystemClock.elapsedRealtime();
            return "";
        }
    }

    public void zoneCancelInvite(long req) {
        ZoneReq inv;
        synchronized (lock) {
            inv = zoneOutInvites.remove(req);
        }
        if (inv == null) {
            return;
        }
        try {
            JSONObject o = new JSONObject();
            o.put("t", "zone_invite_cancel");
            o.put("req", req);
            sendZoneCtl(o, inv.peer, inv.host);
        } catch (Throwable ignored) {
        }
    }

    public void zoneRespondInvite(long req, boolean accept) {
        synchronized (lock) {
            ZoneReq inv = zoneInvites.remove(req);
            if (inv == null) {
                return;
            }
            JSONObject o = new JSONObject();
            try {
                o.put("t", "zone_invite_resp");
                o.put("req", req);
                o.put("action", accept ? "accept" : "reject");
                if (!accept) {
                    o.put("reason", "对方拒绝邀请");
                }
            } catch (Throwable ignored) {
            }
            if (accept) {
                String fromId = inv.peer;
                String fromName = inv.name;
                String fromHost = inv.host;
                if (!zoneTrustedAllowsKeysLocked(fromId, fromName, fromHost)) {
                    try {
                        o.put("action", "reject");
                        o.put("reason", "服务端不在本机可信私域白名单");
                    } catch (Throwable ignored) {
                    }
                    sendZoneCtl(o, fromId, fromHost);
                    Log.i(TAG, "拒绝私域邀请：服务端不在可信白名单");
                    return;
                }
                joinZoneLocked(fromId, fromHost, fromName, inv.port);
                sendZoneCtl(o, fromId, fromHost);
            } else {
                sendZoneCtl(o, inv.peer, inv.host);
                Log.i(TAG, "已拒绝来自「" + inv.name + "」的私域邀请");
            }
        }
    }

    public String zoneApply(Discovery.Peer server) {
        // ★ 2.75（用户第 1 条）：未加入的私域不可见，私域只能由服务端邀请加入，不再支持主动申请。
        return "私域只能由服务端邀请加入：未加入的私域不可见，也不支持主动申请";
    }

    public void zoneCancelApply() {
        synchronized (lock) {
            zoneOutApply = null;
            zoneApplyError = "";
        }
    }

    public String zoneRespondApply(long req, boolean accept) {
        // ★ 2.75（用户第 1 条）：私域只能被邀请加入，旧的“申请加入”流程停用。
        return "私域只能由服务端邀请加入，不支持主动申请";
    }

    public String zoneKick(Discovery.Peer p) {
        synchronized (lock) {
            if (!zoneServer) {
                return "只有私域服务端可以移出成员";
            }
            if (p == null) {
                return "找不到设备";
            }
            if (!localNodeId().equals(p.zoneMaster) || p.zoneState <= 0) {
                return "「" + p.label() + "」不在你的私域中";
            }
            long now = SystemClock.elapsedRealtime();
            zoneKickUntil.put(p.nodeId, now + 10000L);
            zoneKickSentMs.put(p.nodeId, now);
            zoneKickHideUntil.put(p.nodeId, now + 10000L);
            sendZoneKickLocked(p.nodeId, p.host, "服务端已将设备移出私域");
            Log.i(TAG, "已将「" + p.label() + "」移出私域");
            return "";
        }
    }

    /** ★ 2.54.3：把同一域内任意设备（公域设备 / 同私域成员）切到 激活 或 出声。 */
    public String zoneSetMemberRole(Discovery.Peer p, int state) {
        synchronized (lock) {
            if (p == null) {
                return "找不到设备";
            }
            if (!zoneOn || zoneState <= 0) {
                return "本机还没有打开域";
            }
            if (!p.zoneOn || p.zoneState <= 0 || !zonePeerAllowed(p)) {
                return "「" + p.label() + "」不在当前域中";
            }
            try {
                JSONObject o = new JSONObject();
                o.put("t", "zone_role");
                o.put("req", nextZoneReqLocked());
                o.put("state", state == 2 ? 2 : 1);
                sendZoneCtl(o, p.nodeId, p.host);
            } catch (Throwable ignored) {
            }
            Log.i(TAG, "域：已请「" + p.label() + "」切到 " + (state == 2 ? "出声" : "激活"));
            return "";
        }
    }

    public List<ZoneReq> zoneInvites() {
        synchronized (lock) {
            // ★ 2.75：互为白名单的邀请会在 zoneTick 自动接受，不再弹手动同意条。
            List<ZoneReq> out = new ArrayList<ZoneReq>();
            for (ZoneReq z : zoneInvites.values()) {
                if (!z.mutual) out.add(z);
            }
            return out;
        }
    }

    public List<ZoneReq> zoneOutInvites() {
        synchronized (lock) {
            return new ArrayList<ZoneReq>(zoneOutInvites.values());
        }
    }

    public List<ZoneReq> zoneApplies() {
        // ★ 2.75（用户第 1 条）：不再支持主动申请加入私域。
        return new ArrayList<ZoneReq>();
    }

    public ZoneReq zoneOutApply() {
        return zoneOutApply;
    }

    public String zoneApplyError() {
        return zoneApplyError == null ? "" : zoneApplyError;
    }

    public boolean zoneKickHides(String nodeId) {
        synchronized (lock) {
            Long until = zoneKickHideUntil.get(nodeId);
            return until != null && until > SystemClock.elapsedRealtime();
        }
    }

    public boolean zoneInvitePendingFor(Discovery.Peer p) {
        synchronized (lock) {
            if (p == null) {
                return false;
            }
            for (ZoneReq z : zoneOutInvites.values()) {
                if (z.peer.equals(p.nodeId) || (!p.host.isEmpty() && p.host.equals(z.host))) {
                    return true;
                }
            }
            return false;
        }
    }

    /** ★ 2.94：收到电脑端发来的自动化分享（发现线程）：校验目标 → 去重 → 可信自动接收 / 等待手机确认。 */
    private void handleAutomationShare(String host, JSONObject o) {
        String myId = localNodeId();
        String to = o.optString("to", "").trim();
        // 目标不是本机（局域网里其它手机）：直接忽略，不导入、不回执、不弹窗。
        if (!to.isEmpty() && (myId.isEmpty() || !to.equals(myId))) {
            return;
        }
        String fromId = o.optString("from", "").trim();
        String fromName = o.optString("from_name", "").trim();
        if (fromName.isEmpty()) {
            fromName = (host == null || host.isEmpty()) ? "电脑" : host;
        }
        int fromPort = o.optInt("from_port", 0);
        String shareId = o.optString("share_id", "").trim();
        if (shareId.isEmpty()) {
            // 老版本电脑不带 share_id：本机生成一个本地键，仍可去重/等待确认。
            shareId = "local-" + System.nanoTime();
        }
        JSONArray arr = o.optJSONArray("rules");
        List<Automation.Rule> incoming = new ArrayList<Automation.Rule>();
        if (arr != null) {
            for (int i = 0; i < arr.length() && incoming.size() < AUTOMATION_RULES_MAX; i++) {
                Automation.Rule r = Automation.parseRule(arr.optJSONObject(i));
                if (r != null) {
                    incoming.add(r);
                }
            }
        }
        if (incoming.isEmpty()) {
            sendAutomationAck(shareId, fromId, host, fromPort, false, "error",
                    "没有可导入的规则", "", "");
            return;
        }
        SharedAutomationResult cached;
        boolean trusted;
        synchronized (lock) {
            cached = automationShareResults.get(shareId);
            trusted = !fromId.isEmpty() && automationTrustedPcs.containsKey(fromId);
        }
        if (cached != null) {
            // 电脑端没等到回执会重发同一条：不重复导入/弹窗，只把上次结果再回一次。
            sendAutomationAck(shareId, fromId, host, fromPort, cached.ok, cached.status,
                    cached.message, cached.ruleId, cached.ruleName);
            return;
        }
        if (trusted) {
            SharedAutomation sa = buildSharedAutomation(shareId, fromId, fromName, host,
                    fromPort, incoming);
            SharedAutomationResult res;
            synchronized (lock) {
                res = applySharedAutomationLocked(sa.rules, "skip");
                rememberAutomationShareResultLocked(shareId, res);
            }
            sendAutomationAck(shareId, fromId, host, fromPort, res.ok, res.status,
                    res.message, res.ruleId, res.ruleName);
            notifyAutomationImported(res.count, fromName);
            if (res.ok) {
                resetWifiAutomation();
            }
            return;
        }
        synchronized (lock) {
            for (SharedAutomation p : pendingAutomationShares) {
                if (shareId.equals(p.shareId)) {
                    return;   // 同一条已在待确认列表里，等用户点接收/拒绝
                }
            }
            pendingAutomationShares.add(buildSharedAutomation(shareId, fromId, fromName,
                    host, fromPort, incoming));
        }
        Log.i(TAG, "收到电脑「" + fromName + "」发来的自动化分享，等待本机用户确认");
    }

    private SharedAutomation buildSharedAutomation(String shareId, String fromId, String fromName,
                                                   String host, int fromPort,
                                                   List<Automation.Rule> rules) {
        StringBuilder summary = new StringBuilder();
        List<String> conflicts = new ArrayList<String>();
        boolean updatesExisting = false;
        List<Automation.Rule> existing = Automation.load(app);
        List<String> ids = new ArrayList<String>();
        List<String> names = new ArrayList<String>();
        if (existing != null) {
            for (Automation.Rule e : existing) {
                ids.add(e == null ? "" : e.id);
                names.add(e == null ? "" : e.name);
            }
        }
        for (Automation.Rule r : rules) {
            if (summary.length() > 0) {
                summary.append("；");
            }
            summary.append(Automation.describeRule(r));
            int act = AutomationSharePolicy.decide(r.id, r.name, ids, names);
            if (act == AutomationSharePolicy.ACTION_UPDATE) {
                updatesExisting = true;
            } else if (act == AutomationSharePolicy.ACTION_CONFLICT) {
                String nm = r.name == null ? "" : r.name.trim();
                if (!nm.isEmpty() && !conflicts.contains(nm)) {
                    conflicts.add(nm);
                }
            }
        }
        StringBuilder cn = new StringBuilder();
        for (String nm : conflicts) {
            if (cn.length() > 0) {
                cn.append("、");
            }
            cn.append("「").append(nm).append("」");
        }
        return new SharedAutomation(shareId, fromId, fromName, host, fromPort,
                new ArrayList<Automation.Rule>(rules), summary.toString(),
                !conflicts.isEmpty(), updatesExisting, cn.toString());
    }

    /** 应用分享规则：conflictPolicy = overwrite（覆盖同名）/ copy（另存副本）/ 其它（跳过冲突）。 */
    private SharedAutomationResult applySharedAutomationLocked(List<Automation.Rule> incoming,
                                                               String conflictPolicy) {
        List<Automation.Rule> existing = Automation.load(app);
        if (existing == null) {
            existing = new ArrayList<Automation.Rule>();
        }
        int added = 0, updated = 0, skipped = 0, full = 0;
        String lastRuleId = "", lastName = "";
        for (Automation.Rule r : incoming) {
            if (r == null) {
                continue;
            }
            List<String> ids = new ArrayList<String>();
            List<String> names = new ArrayList<String>();
            for (Automation.Rule e : existing) {
                ids.add(e == null ? "" : e.id);
                names.add(e == null ? "" : e.name);
            }
            int action = AutomationSharePolicy.decide(r.id, r.name, ids, names);
            if (action == AutomationSharePolicy.ACTION_UPDATE) {
                int idx = AutomationSharePolicy.findIdIndex(r.id, ids);
                if (idx >= 0) {
                    existing.set(idx, r);
                    updated++;
                    lastRuleId = r.id;
                    lastName = r.name;
                    continue;
                }
                action = AutomationSharePolicy.ACTION_ADD;
            }
            if (action == AutomationSharePolicy.ACTION_CONFLICT) {
                if ("overwrite".equals(conflictPolicy)) {
                    int idx = AutomationSharePolicy.findNameIndex(r.name, names);
                    if (idx >= 0) {
                        existing.set(idx, r);
                        updated++;
                        lastRuleId = r.id;
                        lastName = r.name;
                        continue;
                    }
                } else if ("copy".equals(conflictPolicy)) {
                    r.id = Automation.newId();
                    if (existing.size() >= AUTOMATION_RULES_MAX) {
                        full++;
                        continue;
                    }
                    existing.add(r);
                    added++;
                    lastRuleId = r.id;
                    lastName = r.name;
                    continue;
                } else {
                    // 信任电脑自动接收 / 未指定冲突策略：不覆盖同名规则，明确回执冲突。
                    skipped++;
                    lastRuleId = r.id;
                    lastName = r.name;
                    continue;
                }
            }
            if (existing.size() >= AUTOMATION_RULES_MAX) {
                full++;
                continue;
            }
            existing.add(r);
            added++;
            lastRuleId = r.id;
            lastName = r.name;
        }
        if (added + updated > 0) {
            Automation.save(app, existing);
        }
        int count = added + updated;
        if (count > 0) {
            String status = (updated > 0 && added == 0) ? "updated" : "added";
            String msg;
            if (added > 0 && updated > 0) {
                msg = "已新增 " + added + " 条、更新 " + updated + " 条自动化";
            } else if (added > 0) {
                msg = "已新增 " + added + " 条自动化";
            } else {
                msg = "已更新 " + updated + " 条自动化";
            }
            return new SharedAutomationResult(true, status, msg, lastRuleId, lastName, count);
        }
        if (skipped > 0) {
            return new SharedAutomationResult(false, "conflict",
                    "本机已有同名规则（ID 不同），未自动覆盖", lastRuleId, lastName, 0);
        }
        if (full > 0) {
            return new SharedAutomationResult(false, "rejected",
                    "本机自动化已达上限 " + AUTOMATION_RULES_MAX + " 条，未导入",
                    lastRuleId, lastName, 0);
        }
        return new SharedAutomationResult(false, "error", "没有导入任何规则", "", "", 0);
    }

    private void rememberAutomationShareResultLocked(String shareId, SharedAutomationResult res) {
        if (shareId == null || shareId.isEmpty() || res == null) {
            return;
        }
        automationShareResults.put(shareId, res);
        while (automationShareResults.size() > 64) {
            String first = automationShareResults.keySet().iterator().next();
            automationShareResults.remove(first);
        }
    }

    private void sendAutomationAck(String shareId, String targetNodeId, String host, int fallbackPort,
                                   boolean ok, String status, String message,
                                   String ruleId, String ruleName) {
        try {
            JSONObject ack = new JSONObject();
            ack.put("t", "automation_share_ack");
            ack.put("share_id", shareId == null ? "" : shareId);
            ack.put("ok", ok);
            ack.put("status", status == null ? "" : status);
            ack.put("message", message == null ? "" : message);
            ack.put("rule_id", ruleId == null ? "" : ruleId);
            ack.put("rule_name", ruleName == null ? "" : ruleName);
            ack.put("to", targetNodeId == null ? "" : targetNodeId);
            ack.put("ts", System.currentTimeMillis());
            sendCtlTo(ack, targetNodeId, host, fallbackPort);
        } catch (Throwable t) {
            Log.w(TAG, "发送自动化回执失败（已忽略）", t);
        }
    }

    private void notifyAutomationImported(int count, String fromName) {
        if (count <= 0) {
            return;
        }
        final int n = count;
        final AutomationImportListener l = automationImportListener;
        if (l != null) {
            mainHandler.post(new Runnable() {
                @Override
                public void run() {
                    try {
                        l.onAutomationsImported(n, fromName);
                    } catch (Throwable ignored) {
                    }
                }
            });
        }
    }

    /** 等待本机用户确认的电脑自动化分享（界面轮询/打开自动化页时读取）。 */
    public List<SharedAutomation> pendingAutomationShares() {
        synchronized (lock) {
            return new ArrayList<SharedAutomation>(pendingAutomationShares);
        }
    }

    public int pendingAutomationShareCount() {
        synchronized (lock) {
            return pendingAutomationShares.size();
        }
    }

    /** 用户确认接收某条分享；conflictPolicy = overwrite / copy（无冲突时传空串）。 */
    public String acceptAutomationShare(String shareId, boolean trustSender, String conflictPolicy) {
        SharedAutomation sa = null;
        synchronized (lock) {
            for (int i = 0; i < pendingAutomationShares.size(); i++) {
                if (pendingAutomationShares.get(i).shareId.equals(shareId)) {
                    sa = pendingAutomationShares.remove(i);
                    break;
                }
            }
        }
        if (sa == null) {
            return "这条分享已失效或已被处理";
        }
        if (trustSender && !sa.fromId.isEmpty()) {
            setAutomationTrustedPc(sa.fromId, sa.fromName, true);
        }
        final SharedAutomationResult res;
        synchronized (lock) {
            res = applySharedAutomationLocked(sa.rules,
                    conflictPolicy == null ? "" : conflictPolicy);
            rememberAutomationShareResultLocked(sa.shareId, res);
        }
        sendAutomationAck(sa.shareId, sa.fromId, sa.host, sa.fromPort, res.ok, res.status,
                res.message, res.ruleId, res.ruleName);
        if (res.ok) {
            // ★ 2.94：导入的如果是 WiFi 触发规则且当前已连目标 WiFi，立刻重新求值触发。
            resetWifiAutomation();
        }
        return res.message;
    }

    /** 用户拒绝某条分享：回执给电脑并移除待确认条目。 */
    public String rejectAutomationShare(String shareId) {
        SharedAutomation sa = null;
        synchronized (lock) {
            for (int i = 0; i < pendingAutomationShares.size(); i++) {
                if (pendingAutomationShares.get(i).shareId.equals(shareId)) {
                    sa = pendingAutomationShares.remove(i);
                    break;
                }
            }
        }
        if (sa == null) {
            return "这条分享已失效或已被处理";
        }
        SharedAutomationResult res = new SharedAutomationResult(false, "rejected",
                "用户拒绝接收", "", "", 0);
        synchronized (lock) {
            rememberAutomationShareResultLocked(sa.shareId, res);
        }
        sendAutomationAck(sa.shareId, sa.fromId, sa.host, sa.fromPort, false, "rejected",
                "用户拒绝接收", "", "");
        return "已拒绝电脑「" + sa.fromName + "」发来的自动化";
    }

    // ── ★ 2.94：自动化可信电脑（“信任这台电脑，以后自动接收”）──

    private void loadAutomationTrustedPcs() {
        if (app == null) {
            return;
        }
        try {
            android.content.SharedPreferences sp = app.getSharedPreferences("audiomixing",
                    Context.MODE_PRIVATE);
            String raw = sp.getString(PREF_AUTOMATION_TRUSTED, "");
            JSONArray arr = new JSONArray(raw == null || raw.trim().isEmpty() ? "[]" : raw);
            synchronized (lock) {
                automationTrustedPcs.clear();
                for (int i = 0; i < arr.length(); i++) {
                    JSONObject o = arr.optJSONObject(i);
                    if (o == null) {
                        continue;
                    }
                    String id = o.optString("id", "").trim();
                    if (!id.isEmpty()) {
                        automationTrustedPcs.put(id, o.optString("name", "").trim());
                    }
                }
            }
        } catch (Throwable t) {
            Log.w(TAG, "读可微信任电脑名单失败（按空名单处理）", t);
        }
    }

    private void saveAutomationTrustedPcsLocked() {
        if (app == null) {
            return;
        }
        try {
            JSONArray arr = new JSONArray();
            for (Map.Entry<String, String> e : automationTrustedPcs.entrySet()) {
                JSONObject o = new JSONObject();
                o.put("id", e.getKey());
                o.put("name", e.getValue() == null ? "" : e.getValue());
                arr.put(o);
            }
            app.getSharedPreferences("audiomixing", Context.MODE_PRIVATE).edit()
                    .putString(PREF_AUTOMATION_TRUSTED, arr.toString()).apply();
        } catch (Throwable t) {
            Log.w(TAG, "保存可微信任电脑名单失败", t);
        }
    }

    public void setAutomationTrustedPc(String id, String name, boolean trusted) {
        String key = id == null ? "" : id.trim();
        if (key.isEmpty()) {
            return;
        }
        synchronized (lock) {
            if (trusted) {
                automationTrustedPcs.put(key, name == null ? "" : name.trim());
            } else {
                automationTrustedPcs.remove(key);
            }
            saveAutomationTrustedPcsLocked();
        }
    }

    public void clearAutomationTrustedPcs() {
        synchronized (lock) {
            automationTrustedPcs.clear();
            saveAutomationTrustedPcsLocked();
        }
    }

    public List<String> automationTrustedPcNames() {
        List<String> out = new ArrayList<String>();
        synchronized (lock) {
            for (Map.Entry<String, String> e : automationTrustedPcs.entrySet()) {
                String nm = e.getValue();
                if (nm == null || nm.trim().isEmpty()) {
                    nm = e.getKey();
                }
                out.add(nm);
            }
        }
        return out;
    }

    // ── 私域控制消息处理（发现线程）──

    /**
     * ★ 2026-12-26：处理中继电脑发来的跨网段域成员名单（调用方须持 lock）。
     *
     * <p>只接受「本机当前域内、直连的」电脑（中继者）发来的名单；每台远端设备变成一个
     * 只在域里显示的 virtual peer（relayHost=电脑地址），8 秒没刷新自动摘掉。
     */
    private void handleZoneRelayLocked(JSONObject o, String fromId, String host, long now) {
        if (!zoneOn || zoneState <= 0) {
            return;
        }
        Discovery.Peer relay = null;
        String wantId = fromId == null ? "" : fromId.trim();
        if (!wantId.isEmpty()) {
            for (Discovery.Peer p : peers()) {
                if (p != null && !p.relayed && wantId.equals(p.nodeId)) {
                    relay = p;
                    break;
                }
            }
        }
        if (relay == null) {
            Discovery.Peer byHost = peerByHost(host);
            if (byHost != null && !byHost.relayed) {
                relay = byHost;
            }
        }
        if (relay == null || relay.relayed) {
            return;
        }
        if (!relay.zoneOn || relay.zoneState <= 0 || !zonePeerAllowed(relay)) {
            return;
        }
        JSONArray arr = o.optJSONArray("members");
        Set<String> keep = new LinkedHashSet<String>();
        if (arr != null) {
            for (int i = 0; i < arr.length(); i++) {
                JSONObject e = arr.optJSONObject(i);
                if (e == null) {
                    continue;
                }
                String id = e.optString("id", "").trim();
                if (id.isEmpty() || id.equals(localNodeId())) {
                    continue;
                }
                Discovery.Peer p = new Discovery.Peer(id);
                p.deviceId = e.optString("device_id", "");
                p.instanceId = e.optString("instance_id", "");
                p.name = e.optString("name", "");
                p.platform = e.optString("platform", "");
                p.version = e.optString("version", "");
                p.host = e.optString("host", "").trim();
                if (p.host.isEmpty()) {
                    continue;
                }
                p.zoneMode = e.optString("zone_mode", "");
                p.zoneState = e.optInt("zone_state", 0);
                p.zoneOn = p.zoneState > 0 && e.optInt("zone_on", 1) != 0;
                if (!p.zoneOn) {
                    continue;
                }
                p.zoneMic = e.optInt("zone_mic", 0) != 0;
                p.zoneServer = e.optInt("zone_server", 0) != 0;
                p.zoneMaster = e.optString("zone_master", "");
                p.zoneVol = (float) e.optDouble("zone_vol", 1.0);
                p.audioPort = e.optInt("audio_port", Proto.DEFAULT_AUDIO_PORT);
                p.broadcastPort = e.optInt("broadcast_port", 0);
                p.webPort = e.optInt("web_port", 0);
                p.discPort = e.optInt("disc_port", Proto.DEFAULT_DISCOVERY_PORT);
                p.originId = e.optInt("origin_id", 0);
                if (p.originId == 0) {
                    try {
                        String ident = (p.deviceId != null && !p.deviceId.isEmpty())
                                ? p.deviceId : p.nodeId;
                        p.originId = Proto.originIdOf(ident);
                    } catch (Throwable ignored) {
                    }
                }
                p.ext = true;
                p.ctl = true;
                p.relayed = true;
                p.relayHost = host == null || host.isEmpty() ? relay.host : host;
                p.relayNodeId = relay.nodeId;
                p.markAliveForRelay();
                relayedPeers.put(id, p);
                relayedPeerUntil.put(id, now + 8000L);
                keep.add(id);
            }
        }
        // 中继者这次没再报的旧成员立刻摘掉（比如远端退出域/下线）。
        String relayId = relay.nodeId;
        java.util.Iterator<Map.Entry<String, Discovery.Peer>> it = relayedPeers.entrySet().iterator();
        while (it.hasNext()) {
            Map.Entry<String, Discovery.Peer> e = it.next();
            Discovery.Peer p = e.getValue();
            if (p != null && relayId.equals(p.relayNodeId) && !keep.contains(e.getKey())) {
                it.remove();
                relayedPeerUntil.remove(e.getKey());
            }
        }
        refreshOriginHostsLocked();
    }

    private void handleZoneControl(String host, JSONObject o) {
        String t = o.optString("t", "").trim().toLowerCase(Locale.US);
        if (!t.startsWith("zone_")) {
            return;
        }
        long req = o.optLong("req", 0L);
        String fromId = o.optString("from", "").trim();
        if (fromId.isEmpty()) {
            Discovery.Peer fp = peerByHost(host);
            fromId = fp != null ? fp.nodeId : (host == null ? "" : host);
        }
        String name = o.optString("from_name", o.optString("name", "")).trim();
        if (name.isEmpty()) {
            Discovery.Peer fp = peerByNode(fromId);
            name = fp != null ? fp.label() : (fromId.isEmpty() ? "设备" : fromId);
        }
        long now = SystemClock.elapsedRealtime();
        synchronized (lock) {
            if ("zone_relay".equals(t)) {
                // ★ 2026-12-26：中继电脑发来的「本机看不见、但它在同一个域里」的成员名单。
                handleZoneRelayLocked(o, fromId, host, now);
                return;
            }
            if ("zone_invite".equals(t)) {
                if (!zoneOn || zoneState <= 0) {
                    // ★ 2.54：域关闭 = 完全隐身，不接受任何域的邀请/加入。
                    sendZoneReplyLocked("zone_invite_resp", req, "reject", "本机没有打开域功能",
                            fromId, host);
                    return;
                }
                if (zoneServer) {
                    sendZoneReplyLocked("zone_invite_resp", req, "reject", "本机正在主持私域",
                            fromId, host);
                    return;
                }
                if (!zoneMaster.isEmpty() && zoneState > 0) {
                    if (fromId.equals(zoneMaster)) {
                        return;
                    }
                    sendZoneReplyLocked("zone_invite_resp", req, "reject", "本机已在其它私域中",
                            fromId, host);
                    return;
                }
                if (!zoneTrustedAllowsKeysLocked(fromId, name, host)) {
                    sendZoneReplyLocked("zone_invite_resp", req, "reject",
                            "服务端不在本机可信私域白名单", fromId, host);
                    return;
                }
                ZoneReq z = new ZoneReq(req, fromId, name, host, now);
                z.port = o.optInt("port", 0);
                z.wl = o.optInt("wl", 0) == 1;
                // ★ 2.75（用户第 3 条）：双方白名单互相明确命中 → 自动接受（类似智连）；
                // ★ 2.92（PC 2.54.33 用户口径）：手机把邀请方电脑放进本机可信私域白名单后，
                //   该白名单设备的邀请都自动同意（不再要求服务端一定回带 wl=1）。
                boolean trustedStrict = !zoneTrusted.isEmpty() && inZoneList(zoneTrusted, fromId, name, host);
                z.mutual = trustedStrict;
                zoneInvites.put(req, z);
                while (zoneInvites.size() > 4) {
                    java.util.Iterator<Long> it = zoneInvites.keySet().iterator();
                    if (!it.hasNext()) break;
                    it.next();
                    it.remove();
                }
                return;
            }
            if ("zone_invite_cancel".equals(t)) {
                ZoneReq inv = zoneInvites.get(req);
                if (inv != null && (inv.peer.isEmpty() || inv.peer.equals(fromId))) {
                    zoneInvites.remove(req);
                }
                return;
            }
            if ("zone_invite_resp".equals(t)) {
                if (!zoneServer) {
                    return;
                }
                ZoneReq inv = zoneOutInvites.remove(req);
                if (inv == null) {
                    return;
                }
                String action = o.optString("action", "").trim().toLowerCase(Locale.US);
                if ("accept".equals(action)) {
                    if (!zoneWhitelistAllowsKeysLocked(fromId, name, host)) {
                        Discovery.Peer p = peerByNode(fromId);
                        if (p == null && !host.isEmpty()) p = peerByHost(host);
                        if (p != null) {
                            zoneKickUntil.put(p.nodeId, now + 10000L);
                            zoneKickSentMs.put(p.nodeId, now);
                            zoneKickHideUntil.put(p.nodeId, now + 10000L);
                            sendZoneKickLocked(p.nodeId, p.host, "不在私域白名单");
                        }
                        Log.i(TAG, "「" + inv.name + "」同意加入但不在私域白名单，已拒绝");
                    } else {
                        Log.i(TAG, "「" + inv.name + "」已同意加入私域");
                    }
                } else {
                    String reason = o.optString("reason", "对方拒绝邀请");
                    Log.i(TAG, "「" + inv.name + "」拒绝加入私域：" + reason);
                }
                return;
            }
            if ("zone_apply".equals(t)) {
                // ★ 2.75（用户第 1 条）：私域只能由服务端邀请加入，主动申请一律拒绝（兼容旧端提示）。
                sendZoneReplyLocked("zone_apply_resp", req, "reject",
                        "私域只能由服务端邀请加入，不支持主动申请", fromId, host);
                return;
            }
            if ("zone_apply_resp".equals(t)) {
                ZoneReq oa = zoneOutApply;
                if (oa == null || oa.req != req) {
                    return;
                }
                zoneOutApply = null;
                String action = o.optString("action", "").trim().toLowerCase(Locale.US);
                if ("accept".equals(action)) {
                    joinZoneLocked(oa.peer, host.isEmpty() ? oa.host : host, oa.name,
                            o.optInt("port", 0));
                } else {
                    String reason = o.optString("reason", "服务端拒绝加入申请");
                    zoneApplyError = "加入私域被拒绝：" + reason;
                    Log.i(TAG, zoneApplyError);
                }
                return;
            }
            if ("zone_port".equals(t)) {
                // ★ 2.54：服务端协商私域专用端口 → 成员统一切换收发端口。
                if (!zoneJoined() || !fromId.equals(zoneMaster)) {
                    return;
                }
                int p = o.optInt("port", 0);
                if (p >= 1024 && p <= 65534) {
                    applyPrivatePortLocked(p);
                }
                return;
            }
            if ("zone_role".equals(t)) {
                // ★ 2.54.3：同一域内任意设备都能把本机切到 激活/出声（控制哪台设备出声哪台才出声）。
                if (!zoneOn || zoneState <= 0) {
                    return;
                }
                Discovery.Peer fp = peerByNode(fromId);
                if (fp == null) {
                    fp = peerByHost(host);
                }
                if (fp == null || !fp.zoneOn || fp.zoneState <= 0 || !zonePeerAllowed(fp)) {
                    return;
                }
                int st = o.optInt("state", 0);
                if (st == 1 || st == 2) {
                    changeZoneRoleLocked(st, zoneMic);
                    Log.i(TAG, "「" + name + "」将本机域角色设为 " + (st == 2 ? "出声" : "激活"));
                }
                return;
            }
            if ("zone_vol".equals(t)) {
                // ★ 2.54.3：对端把「我」的域音量改了（音量在所有域设备间同步）。
                if (!zoneOn || zoneState <= 0) {
                    return;
                }
                Discovery.Peer fp = peerByNode(fromId);
                if (fp == null) {
                    fp = peerByHost(host);
                }
                if (fp == null || !fp.zoneOn || fp.zoneState <= 0 || !zonePeerAllowed(fp)) {
                    return;
                }
                double dv = o.optDouble("vol", Double.NaN);
                if (Double.isNaN(dv) || dv < 0 || dv > 2.0001) {
                    return;
                }
                float v = (float) Math.max(0f, Math.min(2f, dv));
                if (Math.abs(v - zoneLocalGain) > 0.001f) {
                    applyZoneLocalGainLocked(v);
                    Log.i(TAG, "「" + name + "」把本机域音量调到 " + Math.round(v * 100) + "%");
                }
                return;
            }
            if ("zone_kick".equals(t)) {
                if (!zoneJoined() || !fromId.equals(zoneMaster)) {
                    return;
                }
                String reason = o.optString("reason", "");
                zoneMaster = "";
                zonePort = 0;
                zonePortError = "";
                zoneOutApply = null;
                zoneInvites.clear();
                zoneApplyError = "已被服务端移出私域" + (reason.isEmpty() ? "" : "：" + reason);
                zoneMasterMissingSince = 0;
                zoneMasterNotServerSince = 0;
                if (zoneOn) {
                    backToPublicLocked();
                } else if (zoneState > 0) {
                    exitZoneLocked();
                } else {
                    syncZoneBeaconLocked();
                }
                Log.i(TAG, zoneApplyError);
                return;
            }
            if ("zone_leave".equals(t)) {
                if (!zoneServer) {
                    return;
                }
                java.util.Iterator<Map.Entry<Long, ZoneReq>> it = zoneOutInvites.entrySet().iterator();
                while (it.hasNext()) {
                    ZoneReq z = it.next().getValue();
                    if (fromId.equals(z.peer) || (!host.isEmpty() && host.equals(z.host))) {
                        it.remove();
                    }
                }
                java.util.Iterator<Map.Entry<Long, ZoneReq>> ait = zoneApplies.entrySet().iterator();
                while (ait.hasNext()) {
                    ZoneReq z = ait.next().getValue();
                    if (fromId.equals(z.peer) || (!host.isEmpty() && host.equals(z.host))) {
                        ait.remove();
                    }
                }
                Log.i(TAG, "「" + name + "」已退出私域");
            }
        }
    }

    private void sendZoneReplyLocked(String type, long req, String action, String reason,
                                     String peerId, String host) {
        sendZoneReplyLocked(type, req, action, reason, peerId, host, 0);
    }

    private void sendZoneReplyLocked(String type, long req, String action, String reason,
                                     String peerId, String host, int port) {
        try {
            JSONObject o = new JSONObject();
            o.put("t", type);
            o.put("req", req);
            o.put("action", action);
            o.put("reason", reason == null ? "" : reason);
            if (port > 0) {
                o.put("port", port);
            }
            sendZoneCtl(o, peerId, host);
        } catch (Throwable ignored) {
        }
    }

    /** 私域维护：邀请/申请重发与超时、移出重试、白名单强制执行、服务端离线自动退出。 */
    private void zoneTick() {
        long now = SystemClock.elapsedRealtime();
        synchronized (lock) {
            java.util.Iterator<Map.Entry<Long, ZoneReq>> invIt = zoneInvites.entrySet().iterator();
            while (invIt.hasNext()) {
                if (now - invIt.next().getValue().atMs > 15000L) {
                    invIt.remove();
                }
            }
            // ★ 2.75（用户第 3 条）：互为白名单的邀请自动接受（类似智连），无需用户手动点。
            for (ZoneReq z : new ArrayList<ZoneReq>(zoneInvites.values())) {
                if (z.mutual) {
                    Log.i(TAG, "互为白名单：自动接受「" + z.name + "」的私域邀请");
                    zoneRespondInvite(z.req, true);
                }
            }
            java.util.Iterator<Map.Entry<Long, ZoneReq>> appIt = zoneApplies.entrySet().iterator();
            while (appIt.hasNext()) {
                if (now - appIt.next().getValue().atMs > 120000L) {
                    appIt.remove();
                }
            }
            String me = localNodeId();
            java.util.Iterator<Map.Entry<Long, ZoneReq>> oit = zoneOutInvites.entrySet().iterator();
            while (oit.hasNext()) {
                ZoneReq z = oit.next().getValue();
                Discovery.Peer row = peerByNode(z.peer);
                if (row != null && row.online() && me.equals(row.zoneMaster) && row.zoneState > 0) {
                    oit.remove();
                    Log.i(TAG, "「" + row.label() + "」已加入私域");
                    continue;
                }
                if (now - z.atMs > 30000L) {
                    oit.remove();
                    Log.i(TAG, "邀请「" + z.name + "」超时未回应，已自动取消");
                    continue;
                }
                if (now - z.lastSentMs >= 2000L) {
                    try {
                        JSONObject o = new JSONObject();
                        o.put("t", "zone_invite");
                        o.put("req", z.req);
                        o.put("port", zonePort);
                        o.put("wl", z.wl ? 1 : 0);
                        sendZoneCtl(o, z.peer, z.host);
                    } catch (Throwable ignored) {
                    }
                    z.lastSentMs = now;
                }
            }
            ZoneReq oa = zoneOutApply;
            if (oa != null) {
                Discovery.Peer srv = peerByNode(oa.peer);
                if (srv == null || !srv.online() || !srv.zoneServer) {
                    zoneOutApply = null;
                    zoneApplyError = "申请加入失败：该私域服务端已离线或已关闭";
                    Log.i(TAG, zoneApplyError);
                } else if (now - oa.atMs > 25000L) {
                    zoneOutApply = null;
                    zoneApplyError = "申请加入超时（服务端未处理），请稍后重试";
                    Log.i(TAG, zoneApplyError);
                } else if (now - oa.lastSentMs >= 2000L) {
                    try {
                        JSONObject o = new JSONObject();
                        o.put("t", "zone_apply");
                        o.put("req", oa.req);
                        sendZoneCtl(o, oa.peer, oa.host);
                    } catch (Throwable ignored) {
                    }
                    oa.lastSentMs = now;
                }
            }
            java.util.Iterator<Map.Entry<String, Long>> kit = zoneKickUntil.entrySet().iterator();
            while (kit.hasNext()) {
                Map.Entry<String, Long> e = kit.next();
                String key = e.getKey();
                Discovery.Peer p = peerByNode(key);
                if (p == null || !p.online() || !me.equals(p.zoneMaster) || p.zoneState <= 0) {
                    kit.remove();
                    zoneKickSentMs.remove(key);
                    continue;
                }
                if (now > e.getValue().longValue()) {
                    kit.remove();
                    zoneKickSentMs.remove(key);
                    zoneKickHideUntil.remove(key);
                    continue;
                }
                Long sent = zoneKickSentMs.get(key);
                if (sent == null || now - sent.longValue() >= 2000L) {
                    sendZoneKickLocked(key, p.host, "服务端已将设备移出私域");
                    zoneKickSentMs.put(key, now);
                }
            }
            java.util.Iterator<Map.Entry<String, Long>> hit = zoneKickHideUntil.entrySet().iterator();
            while (hit.hasNext()) {
                if (hit.next().getValue().longValue() <= now) {
                    hit.remove();
                }
            }
            if (zoneServer && !zoneWhitelist.isEmpty()) {
                for (Discovery.Peer p : peers()) {
                    if (p == null || !p.online() || p.zoneState <= 0 || !me.equals(p.zoneMaster)) {
                        continue;
                    }
                    if (zoneWhitelistAllowsLocked(p) || zoneKickUntil.containsKey(p.nodeId)) {
                        continue;
                    }
                    zoneKickUntil.put(p.nodeId, now + 10000L);
                    zoneKickSentMs.put(p.nodeId, now);
                    zoneKickHideUntil.put(p.nodeId, now + 10000L);
                    sendZoneKickLocked(p.nodeId, p.host, "不在私域白名单");
                }
            }
            if (!zoneServer && !zoneMaster.isEmpty() && zoneState > 0) {
                Discovery.Peer srv = peerByNode(zoneMaster);
                if (srv == null || !srv.online()) {
                    zoneMasterNotServerSince = 0;
                    if (zoneMasterMissingSince == 0) {
                        zoneMasterMissingSince = now;
                    } else if (now - zoneMasterMissingSince >= 12000L) {
                        zoneMasterMissingSince = 0;
                        leaveAfterMasterGoneLocked("私域服务端已离线，已自动退出私域");
                    }
                } else if (!srv.zoneServer) {
                    zoneMasterMissingSince = 0;
                    if (zoneMasterNotServerSince == 0) {
                        zoneMasterNotServerSince = now;
                    } else if (now - zoneMasterNotServerSince >= 6000L) {
                        zoneMasterNotServerSince = 0;
                        leaveAfterMasterGoneLocked("私域服务端已关闭，已自动退出私域");
                    }
                } else {
                    zoneMasterMissingSince = 0;
                    zoneMasterNotServerSince = 0;
                }
            }
            // ★ 2.54：私域服务端周期性把专用端口私下发给每个在线成员（防漏收/后加入）。
            if (zoneServer && "private".equals(zoneModeLocked()) && zonePort > 0
                    && now - zonePortNotifyMs >= 2500L) {
                notifyZonePortLocked();
            }
            // ★ 2.54.2：只有「出声」(state=2) 才播放域声音；激活（没点出声）停用接收器（仍可发送）。
            //   每秒最多同步一次，插拔耳机/切换角色后自动启停。
            if (zoneOn && zoneState > 0) {
                long hpNow = SystemClock.elapsedRealtime();
                if (hpNow - zoneHpSyncMs >= 1000L) {
                    zoneHpSyncMs = hpNow;
                    boolean wantPause = !zoneShouldPlayLocked();
                    // ★ 2.54.3：同步各设备域音量到域接收器（每 500ms 最多一次）。
                    if (hpNow - zonePeerGainSyncMs >= 500L) {
                        zonePeerGainSyncMs = hpNow;
                        syncZonePeerGainsLocked();
                    }
                    AudioRecv current = channelReceiver;
                    boolean hasReceiver = current != null;
                    boolean listening = hasReceiver && current.isRunning();
                    boolean canListen = !"private".equals(zoneModeLocked()) || zonePort > 0;
                    if (wantPause && hasReceiver) {
                        stopChannelReceiver();
                        Log.i(TAG, "域：激活（未点出声）→ 本机不播放域声音（仍可发送）");
                    } else if (!wantPause && !listening && canListen) {
                        // ★ 2.111：isRunning=false（端口绑定失败/子线程退出）也要重建，
                        //   旧代码只看引用非空，失败一次就永远不再恢复。
                        if (hasReceiver) {
                            stopChannelReceiver();
                        }
                        ensureChannelReceiver();
                        Log.i(TAG, "域：已切到出声 → 本机播放域声音");
                    }
                }
            }
        }
    }

    private void leaveAfterMasterGoneLocked(String text) {
        zoneMaster = "";
        zonePort = 0;
        zonePortError = "";
        zoneOutApply = null;
        zoneInvites.clear();
        zoneApplyError = text;
        if (zoneOn) {
            backToPublicLocked();
        } else if (zoneState > 0) {
            exitZoneLocked();
        } else {
            syncZoneBeaconLocked();
        }
        Log.i(TAG, text);
    }

    /**
     * ★ 2026-12-20 用户要求：手机加入私域时，先尝试本手机和服务端电脑的蓝牙连接；
     * 连不上则由已经常开的 WiFi 私域通路兜底（状态里会写明）。
     */
    private void zoneTryBluetoothFirst() {
        zoneBtHost = "";
        try {
            final String me = localName();
            List<Discovery.Peer> list = peers();
            Discovery.Peer picked = null;
            String master = zoneMaster;
            // 先找服务端本人（最符合"与主持私域的电脑先走蓝牙"）。
            if (master != null && !master.isEmpty()) {
                for (Discovery.Peer p : list) {
                    if (p != null && master.equals(p.nodeId) && btCandidate(p, me)) {
                        picked = p;
                        break;
                    }
                }
            }
            if (picked == null) {
                for (Discovery.Peer p : list) {
                    if (p != null && btCandidate(p, me)) {
                        picked = p;
                        break;
                    }
                }
            }
            if (picked != null) {
                setBtWant(picked, true);
                zoneBtHost = picked.host == null ? "" : picked.host;
            }
        } catch (Throwable t) {
            Log.w(TAG, "私域蓝牙优先请求失败（已走 WiFi）", t);
            zoneBtHost = "";
        }
    }

    private static boolean btCandidate(Discovery.Peer p, String me) {
        String plat = p.platform == null ? "" : p.platform.toLowerCase(Locale.US);
        return plat.contains("windows") && LinkPolicy.btNameMatches(me, p.btNames);
    }

    /** 域连接方式说明（界面显示：私域=专用端口；公域=自动互通）。 */
    public String zoneLinkText() {
        synchronized (lock) {
            if (!zoneOn || zoneState <= 0) {
                return "";
            }
            if ("public".equals(zoneModeLocked())) {
                return "公域：所有打开域的设备自动声音互通（广播口 47832）";
            }
            String portTxt = zonePort > 0 ? ("专用端口 " + zonePort) : "等待服务端协商专用端口";
            if (!zoneBtHost.isEmpty()) {
                return "蓝牙优先：已请电脑连接本机蓝牙；连不上会自动走 WiFi（" + portTxt + "）";
            }
            return "WiFi 私域（" + portTxt + "）";
        }
    }

    // ────────────────── ★ 「📢 广播我的声音」（一次采集 → 送给每一台在线设备） ──────────────────

    /**
     * 「📢 广播我的声音」开关。
     *
     * <p>做法照电脑端：**对发现列表里每个在线节点各建一条单播发送**，
     * 而不是往广播地址盲发（Wi-Fi 上盲发不可靠，电脑端也没那么做）。
     * 对用户来说就是"我的声音，谁在线谁就能听见"。
     */
    public void setBroadcasting(boolean on) {
        if (on && !isStarted()) {
            start();
        }
        synchronized (lock) {
            if (zoneState > 0) {
                return;  // 私域开启时广播发送由私域接管
            }
            broadcastOn = on;
            syncSenderTargets();
            // ★ 第 2 档：广播也是"在送声"，第 2 档同样适用；关掉广播且没有逐台送声就还原音量。
            syncSilentVolume();
            if (!on && sendIds.isEmpty()) {
                // ★ 2.61：停广播不释放投屏授权（同上：整个 App 存活期间只授权一次）。
                stopReceiverIfIdle();
            }
        }
    }

    public boolean isBroadcasting() {
        return broadcastOn;
    }

    // ────────────────── ★ 2026-11-04（Q3 + 第 2 档）：送声音三档 ──────────────────

    /**
     * 当前对外的送声音档位：<b>0 = 没有任何声音在往外送</b>（既没点对点也没广播），
     * 1 = 送声+外放，2 = 送声+手机静音（音频**照常**继续发给电脑，只把本机媒体音量降到 0）。
     */
    /**
     * ★ 2.54.3：当前实际生效的送声档位。
     * 域内：激活(zoneState!=2)=静音源（2：本机静音但采集照常发送），出声(zoneState==2)=外放档（1）。
     * 域外：用户选的 sendModePref。
     */
    private int effectiveSendMode() {
        // ★ 2.54.18：域内角色优先判（激活=静音源档 2 / 出声=外放档 1），
        //   不会再被「刚进域时 sendIds/broadcastOn 还没同步」误判成 0 → 外放档。
        if (zoneOn && zoneState > 0) {
            return zoneState == 2 ? 1 : 2;
        }
        if (sendIds.isEmpty() && !broadcastOn) {
            return 0;
        }
        // ★ 2026-12-26：默认静音档（sendModePref=0 是停止后保留的旧值，也按静音档起送）。
        return sendModePref == 1 ? 1 : 2;
    }

    public int sendMode() {
        synchronized (lock) {
            return effectiveSendMode();
        }
    }

    /** 用户选的档位偏好（0 / 1 / 2）。没在送声时也保留，下一次送声按这个档位开始。 */
    public int sendModePref() {
        return sendModePref;
    }

    /**
     * 切换档位。即时生效、不动采集（音频流一秒都不会断）：
     * <ul>
     *   <li>0 —— 停掉所有点对点「送声音」，并<b>恢复系统媒体音量</b>（广播是独立线路，不归这里管）；</li>
     *   <li>1 —— 继续送，本机外放照常，并<b>恢复系统媒体音量</b>；</li>
     *   <li>2 —— 继续送，把 <b>STREAM_MUSIC 临时降到 0</b>（只这一条流；铃声/通知/通话都不碰），
     *       手机扬声器不响、但音频数据照常完整发送，电脑那头照常能听。</li>
     * </ul>
     *
     * <p><b>已知副作用</b>：因为是压低系统媒体音量，手机上其它 App 的媒体声音也会一起变哑 ——
     * 这是用户明确接受的代价；本应用做不到"只压这一路"（采集的是别的 App，没有独立播放通道）。
     *
     * <p>切换档位只改目标集合与音量，<b>不重建发送会话</b>，所以不会出现"断一下再连"。
     */
    public void setSendMode(int mode) {
        int m = mode <= 0 ? 0 : (mode >= 2 ? 2 : 1);
        synchronized (lock) {
            boolean changed = sendModePref != m;
            sendModePref = m;
            if (m == 0) {
                sendIds.clear();
                syncSenderTargets();
                if (!broadcastOn) {
                    stopReceiverIfIdle();
                }
            } else if (changed) {
                syncSenderTargets();
            }
            // ★ 第 2 档：真正的开关只在这一处；0/1 档一律恢复（不会把用户的音量留在 0）。
            syncSilentVolume();
            // ★ 2026-11-08：音量乘数跟着档位即时变化（外放档乘系统音量；静音档默认不乘）。
            // ★ 2.54.3：域内按角色决定（激活=静音源档 2；出声=外放档 1）。
            AudioSend s = sender;
            if (s != null) {
                // ★ 2.54.22：档位切换同时决定采音路线（外放档=投屏采集，静音档=Elevated 免弹窗），
                //   setPreferProjection 会置 switchPending 让 captureLoop 原地重建采集。
                s.setPreferProjection(needsProjectionForPlayback());
                s.setSendMode(effectiveSendMode());
            }
            if (changed) {
                saveSendMode();
            }
        }
    }

    /** 第 2 档对用户的一句话（UI 详情/长按用）。 */
    public static final String SEND_MODE_SILENT_NOTE =
            "第 2 档：手机会静音（系统媒体临时静音，保留音量档位），声音仍在完整传给电脑。"
            + "退出 App、停止送声、切到第 0/1 档都会自动还原音量。"
            + "注意：手机其它 App 的媒体声音也会一起变哑 —— 本应用采集的就是系统媒体声，做不到只压一路。";

    private static final String PREF_SEND_MODE = "send_mode";
    // ★ 第 2 档崩溃兜底：进入静默前先落盘"原音量 + 进入时间"，下次启动若发现残留就立即还原。
    private static final String PREF_SILENT_ACTIVE = "silent_vol_active";
    private static final String PREF_SILENT_ORIG = "silent_vol_orig";
    private static final String PREF_SILENT_AT = "silent_vol_at";


    private void loadSendMode() {
        if (app == null) {
            return;
        }
        try {
            // ★ 2026-12-26（用户）：每次打开 App 默认静音档（无线调试 shell 采音，免投屏弹窗）；
            //   外放档只在本次送声过程中按需切一次，不再沿用上次残留的档位/先外放后静音。
            sendModePref = 2;
            app.getSharedPreferences("audiomixing", Context.MODE_PRIVATE)
                    .getInt(PREF_SEND_MODE, 2);
        } catch (Throwable t) {
            sendModePref = 2;
            Log.w(TAG, "读送声音档位失败（按第 2 档静音档处理）：" + t);
        }
    }

    private void saveSendMode() {
        if (app == null) {
            return;
        }
        try {
            app.getSharedPreferences("audiomixing", Context.MODE_PRIVATE).edit()
                    .putInt(PREF_SEND_MODE, sendModePref).apply();
        } catch (Throwable t) {
            Log.w(TAG, "存送声音档位失败（下次仍按默认第 1 档）：" + t);
        }
    }

    // ── ★ 2026-11-08：静音档乘数策略（internal_only / last_nonzero） ──

    private static final String PREF_SILENT_VOL_POLICY = "silent_vol_policy";

    private void loadSilentVolPolicy() {
        if (app == null) {
            return;
        }
        try {
            String v = app.getSharedPreferences("audiomixing", Context.MODE_PRIVATE)
                    .getString(PREF_SILENT_VOL_POLICY, SendVolume.POLICY_LAST);
            silentVolPolicy = SendVolume.normalizePolicy(v);
        } catch (Throwable t) {
            silentVolPolicy = SendVolume.POLICY_LAST;
            Log.w(TAG, "读静音档乘数策略失败（按 last_nonzero 处理）：" + t);
        }
    }

    /** 静音档乘数策略（唯一值 last_nonzero：跟随手机音量）。 */
    public String silentVolPolicy() {
        return silentVolPolicy;
    }

    /**
     * 切换静音档乘数策略。手机界面点击和电脑下发都走这里 —— 状态只有一份。
     *
     * @param persist true = 写进本地（两个入口都写，重启后保持一致）
     */
    public void setSilentVolPolicy(String policy, boolean persist) {
        String p = SendVolume.normalizePolicy(policy);
        silentVolPolicy = p;
        AudioSend s = sender;
        if (s != null) {
            s.setSilentVolPolicy(p);
        }
        if (persist && app != null) {
            try {
                app.getSharedPreferences("audiomixing", Context.MODE_PRIVATE).edit()
                        .putString(PREF_SILENT_VOL_POLICY, p).apply();
            } catch (Throwable t) {
                Log.w(TAG, "存静音档乘数策略失败（本次仍生效）：" + t);
            }
        }
        Log.i(TAG, "静音档乘数策略 = " + p + "（" + SendVolume.policyText(p) + "）");
    }

    /** 手机界面/诊断报告里的一行中文（当前档位 + 策略 + 实际乘数）。 */
    public String volumeModeText() {
        int mode = effectiveSendMode();     // ★ 2.54.3：域内按角色（激活=静音源 / 出声=外放）
        if (mode == 0) {
            mode = zoneOn ? (zoneState == 2 ? 1 : 2) : sendModePref;
        }
        int volQ14 = SendVolume.q14(mediaVolumeRatio());
        int mediaQ14 = SendVolume.mediaQ14(mode, silentVolPolicy, volQ14, volQ14);
        return SendVolume.text(mode, silentVolPolicy, mediaQ14);
    }

    /** 当前实际生效的档位名（external/silent）—— 统计包用。 */
    public String volumeSource() {
        // ★ 2.54.3：域内激活=静音源(silent) / 出声=外放(external)。
        int mode = effectiveSendMode();
        if (mode == 0) {
            mode = zoneOn ? (zoneState == 2 ? 1 : 2) : sendModePref;
        }
        return SendVolume.modeName(mode);
    }

    /**
     * ★ 第 2 档的唯一实现点：**整个工程里只有这里允许调用 setStreamVolume**。
     *
     * <p>为什么集中成一个函数：这条路径要能被审计（"到底哪里动了用户音量"），
     * 也保证 `setStreamMute` 一处都不出现 —— 静音用"音量归零"而不是 mute 标志，
     * 这样用户自己调音量条也能立刻听出来、不会被我们偷偷锁住。
     *
     * <p>进入前先把原音量与时间写进 SharedPreferences（用 commit 同步落盘），
     * 进程被杀/崩溃也不会把用户手机留在哑的状态；{@link #restoreSilentVolumeIfNeeded()}
     * 在下次启动时兜底还原。
     */
    /**
     * ★ 2.72：无线调试 REMOTE_SUBMIX 采音期间，本地静音由系统改道虚拟输出天然完成
     * （媒体被路由到 remote_submix，扬声器/耳机听不到）；此时绝不能再去压 STREAM_MUSIC 索引，
     * 否则会把 remote_submix 的设备音量索引一起置 0，助手采到的 PCM 全零（对端没声）。
     */
    private boolean elevatedHandlesSilence() {
        try {
            if (app == null || !ElevatedAdb.isUsable(app)) {
                return false;
            }
            // 只有采「本机声音」才会启动 REMOTE_SUBMIX 助手；麦克风不需要这样静音。
            if (!(sourceEnabled && sourceKind == AudioSend.SRC_PLAYBACK)) {
                return false;
            }
            // ★ 2.54.18：必须真的在走 Elevated 采音（流已打开且在跑）才算“系统已改道虚拟输出”，
            //   否则助手没起来/已回退投屏时跳过静音会让本机媒体直接外放。
            AudioSend s = sender;
            return s != null && s.isRunning() && s.hasElevatedCapture()
                    && ElevatedAdb.isCapturing();
        } catch (Throwable t) {
            return false;
        }
    }

    private void applySilentVolume(boolean on) {
        if (app == null) {
            return;
        }
        try {
            AudioManager am = (AudioManager) app.getSystemService(Context.AUDIO_SERVICE);
            if (am == null) {
                return;
            }
            if (on) {
                if (elevatedHandlesSilence()) {
                    // 由 REMOTE_SUBMIX 改道实现本机静音；若之前已压过音量先还原一次。
                    // ★ 2026-12-30：不再每个 tick 都尝试 ADJUST_UNMUTE —— 音量落到 0 时
                    //   会被 silentVolumeTick 每 100ms 重复调用，AudioService 也不起作用。
                    if (silentVolumeOn) {
                        restoreSilentVolumeIfNeeded();
                        silentVolumeOn = false;
                    }
                    return;
                }
                android.content.SharedPreferences sp =
                        app.getSharedPreferences("audiomixing", Context.MODE_PRIVATE);
                if (!sp.getBoolean(PREF_SILENT_ACTIVE, false)) {
                    int orig = am.getStreamVolume(AudioManager.STREAM_MUSIC);
                    sp.edit()
                            .putBoolean(PREF_SILENT_ACTIVE, true)
                            // ★ 2026-12-30：不要把 0 当成可恢复原音量，避免以后用 0/旧值来回折腾。
                            .putInt(PREF_SILENT_ORIG, orig > 0 ? orig : -1)
                            .putLong(PREF_SILENT_AT, System.currentTimeMillis())
                            .commit();          // 先落盘再静音：崩在下一行也能还原
                } else {
                    // 用户/App 在静音期间把音量键调大了：把新值记成"最新意图"（供静音档乘数跟随），
                    // 随后再钉回 0。★ 2.54.18：只在系统当前确实未静音（用户/App 真的调过）时更新，
                    // 避免某些 ROM 把 mute 当成索引值读回时把旧值污染成极小值。
                    int cur = am.getStreamVolume(AudioManager.STREAM_MUSIC);
                    if (cur > 0 && !am.isStreamMute(AudioManager.STREAM_MUSIC)) {
                        int user = sp.getInt(PREF_SILENT_ORIG, cur);
                        if (cur != user) {
                            sp.edit().putInt(PREF_SILENT_ORIG, cur).apply();
                        }
                    }
                }
                // ★ 2.73：非无线调试路径（系统投屏 AudioPlaybackCapture / 麦克风）静音用
                //   ADJUST_MUTE 静音标志，保留 STREAM_MUSIC 的音量索引不变。
                //   2.72 曾把索引压到 0：投屏采集本身不受影响，但用户会看到系统媒体音量被
                //   一直拉到最低（K90 现场），且每次压 0/还原还会和音量键打架。
                //   投屏采集点在系统音量之前，mute 标志不影响采到的 PCM；REMOTE_SUBMIX 路径
                //   已由上面的 elevatedHandlesSilence() 单独处理，绝不走这里。
                if (!am.isStreamMute(AudioManager.STREAM_MUSIC)) {
                    am.adjustStreamVolume(AudioManager.STREAM_MUSIC,
                            AudioManager.ADJUST_MUTE, 0);
                }
                silentVolumeOn = true;
            } else {
                // ★ 2.111：不只信内存标志；崩溃/异常路径留下 PREF_SILENT_ACTIVE 时也要还原，
                //   避免域「出声」时系统媒体仍被旧静音标志压住而没有声音。
                boolean prefActive = false;
                try {
                    prefActive = app.getSharedPreferences("audiomixing", Context.MODE_PRIVATE)
                            .getBoolean(PREF_SILENT_ACTIVE, false);
                } catch (Throwable ignored) {
                }
                if (!silentVolumeOn && !prefActive) {
                    return;
                }
                restoreSilentVolumeIfNeeded();
                silentVolumeOn = false;
            }
        } catch (Throwable t) {
            Log.w(TAG, "第 2 档音量切换失败（不改用户音量，如实记录）：" + t);
        }
    }

    /** 有残留标记（上次进程被杀/崩溃）就立刻还原，并把标记清掉。可重复调用。 */
    private void restoreSilentVolumeIfNeeded() {
        if (app == null) {
            return;
        }
        try {
            android.content.SharedPreferences sp =
                    app.getSharedPreferences("audiomixing", Context.MODE_PRIVATE);
            if (!sp.getBoolean(PREF_SILENT_ACTIVE, false)) {
                return;
            }
            int orig = sp.getInt(PREF_SILENT_ORIG, -1);
            // ★ 2026-12-30：只有本次运行里确实由我们压过静音（silentVolumeOn）才允许在
            //   解除静音后仍为 0 时补回保存原值；启动残留恢复不强行抬高音量，避免把用户
            //   已经调低的音量恢复成旧的高音量、连带其它应用突然变响。
            boolean ownMute = silentVolumeOn;
            AudioManager am = (AudioManager) app.getSystemService(Context.AUDIO_SERVICE);
            if (am != null) {
                if (am.isStreamMute(AudioManager.STREAM_MUSIC)) {
                    am.adjustStreamVolume(AudioManager.STREAM_MUSIC,
                            AudioManager.ADJUST_UNMUTE, 0);
                }
                int cur = am.getStreamVolume(AudioManager.STREAM_MUSIC);
                if (cur <= 0 && orig > 0 && ownMute) {
                    am.setStreamVolume(AudioManager.STREAM_MUSIC, orig, 0);
                } else if (cur <= 0 && orig > 0) {
                    Log.w(TAG, "解除静音后媒体音量仍为 0，保留用户当前音量（不强行恢复旧值 "
                            + orig + "）");
                }
            }
            sp.edit()
                    .remove(PREF_SILENT_ACTIVE)
                    .remove(PREF_SILENT_ORIG)
                    .remove(PREF_SILENT_AT)
                    .commit();
            Log.i(TAG, "第 2 档残留标记已还原媒体音量：" + orig);
        } catch (Throwable t) {
            Log.w(TAG, "还原第 2 档音量失败（标记保留，下次启动再试）：" + t);
        }
    }

    /**
     * 让"系统媒体音量"跟当前档位/发送状态对齐（幂等，可每次状态变化都调）。
     * 只在 `syncSilentVolume` 里判条件，真正的 setStreamVolume 仍集中在 {@link #applySilentVolume}。
     */
    private void syncSilentVolume() {
        // ★ 2.54.3：进入域后所有设备默认没有声音 ——
        //   激活(zoneState!=2)：静音源（系统媒体静音，采集照常把本机声音发到域里）；
        //   出声(zoneState==2)：取消静音，本机播放整个域混合声。
        //   域外仍按用户选的送声档位（只有真的在送才压音量）。
        boolean zoneSilent = zoneOn && zoneState > 0 && zoneState != 2;
        boolean want = zoneOn ? (zoneSilent && sourceEnabled)
                : (sendModePref == 2 && sendingActive && sourceEnabled);
        applySilentVolume(want);
    }

    /**
     * ★ 2026-11-20（真机第 4 条）：静音档音量后台跟踪，不再依赖界面 tick。
     *
     * <p>原来的轮询只挂在 Activity 的 150ms tick 上，而 {@code onPause()} 会把 tick 停掉。
     * 用户切到视频/音乐 App 调音量时，这里一次都不会跑：既没把新音量记成乘数，
     * 也没把 STREAM_MUSIC 重新压回 0 —— 现场表现就是「静音档下调 App 音量，
     * 电脑那头一直不变」，手机自己反而会漏音。
     *
     * <p>统计线程随引擎常驻（和前台服务同生共死），把这一步挂进它的 100ms 小步里，
     * 界面在不在前台都照样跟随。条件用"发送器真的在跑"，目标掉线时能自动还原音量。
     */
    private void silentVolumeTick() {
        try {
            checkZoneLanWatch();
        } catch (Throwable ignored) {
        }
        try {
            AudioSend s = sender;
            boolean running = s != null && s.isRunning();
            sendingActive = running;
            boolean should;
            if (zoneOn) {
                // ★ 2.54.3：域内激活=静音源（即使发送还没起来本机也先静音）；出声=不静音。
                should = zoneState > 0 && zoneState != 2 && sourceEnabled;
            } else {
                should = sendModePref == 2 && sourceEnabled && running;
            }
            applySilentVolume(should);
        } catch (Throwable t) {
            // 跟踪失败绝不能影响统计/音频线程
        }
    }

    /**
     * 把"现在应该送给谁"同步给发送端。
     *
     * <p><b>关键</b>：目标集合变化<b>不会重启采集</b> —— 采集器只在"从没送过/停了"时起一次，
     * 之后都是 {@code setTargets()}。所以对方上线/下线时正在送的声音不会断一下。
     */
    private void syncSenderTargets() {
        // ★ 2026-11-06（Q2）：把当前送声身份同步进信标。这个函数每 150ms 被 tick
        //   调一次，值没变时 Discovery 内部直接跳过，不会增加网络负担。
        if (discovery != null) {
            discovery.setSendState(sendMode(), broadcastOn);
        }
        if (!sourceEnabled) {
            // ★ 音源关了 = 不采也不发（"送给谁"的意图已在 applySourceState 里清掉）。
            sendingActive = false;
            syncSilentVolume();      // ★ 第 2 档：音源不可用就还原音量，不能把手机留在哑的状态
            stopSender();
            return;
        }
        List<String> eps = collectSendTargets();
        // 这个函数每 150ms 会被界面 tick 调一次：目标没变就什么都不做，
        // 免得一直重建目标表（目标表的比较用字符串签名，几分之一微秒的事）。
        String sig = eps.toString();
        boolean changed = !sig.equals(lastTargetSig);
        lastTargetSig = sig;
        AudioSend s = sender;
        // ★ 2026-11-04（B 第一阶段）：扩展段只在**所有当前目标**都声明 ext:1 时启用。
        //   只要目标里还有一台老电脑，就整条链路发老包 —— 老电脑不能因为多出的 8 字节
        //   听到"开头 8 个字节被吃掉"的杂音。这是向后兼容的硬要求。
        boolean extOk = targetsSupportExt(eps);
        // ★ 2.50：Opus 只在**所有目标**都声明能解（opus_rx:1）时启用；老电脑/手填 IP 一律 PCM16。
        boolean opusOk = targetsSupportOpusRx(eps);
        if (s != null) {
            s.setSelfOriginId(selfOriginId());
            s.setExtEnabled(extOk);
            s.setOpusEnabled(opusOk);
        }
        // ★ 2.56 真机实测：私域默认送「设备媒体声」，但还没拿到 MediaProjection 授权时
        //   AudioSend.openCapture 会失败退出；旧代码每个 150ms tick 都新建一个 AudioSend
        //   重试，导致 WifiLock 狂刷 + 第 2 档静音标记反复压缩/还原（音量 spam）。
        //   没授权就先不启动采集，等 onProjectionGranted 再重建；已有 sender 也停掉。
        if (sourceKind == AudioSend.SRC_PLAYBACK && projection == null
                && !canUseElevatedForCapture()) {
            sendingActive = false;
            syncSilentVolume();
            if (s != null) {
                stopSender();
            }
            return;
        }
        if (eps.isEmpty()) {
            // ★ 第 2 档：没有收包人了（关机/换网/蓝牙断）→ 还原音量，别让手机白哑着。
            sendingActive = false;
            syncSilentVolume();
            if (s != null) {
                stopSender();
            }
            // 注意：这里不要顺手 releaseProjection —— onProjectionGranted 会先 sync 再把
            // 刚授权的目标加进 sendIds；在这里释放会把刚拿到的授权当场作废。
            // 「用户主动停送 / 停广播」两个入口会各自调 releaseProjectionIfIdle()。
            return;
        }
        if (s == null || !s.isRunning()) {
            long nowMs = SystemClock.elapsedRealtime();
            if (s != null && nowMs - lastSenderStartAttemptMs < 1500L) {
                // 上一次启动刚失败（比如采集被占/权限被收回）：1.5 秒内不重复重建。
                sendingActive = false;
                syncSilentVolume();
                return;
            }
            lastSenderStartAttemptMs = nowMs;
            try {
                // 用不带目标的构造：采集只有一份，目标随后由 setTargets 给。
                AudioSend fresh = new AudioSend(app);
                fresh.setGain(volume);
                fresh.setSendKeyVolume(sendKeyVolume);
                // ★ 2026-12-29：域内激活/出声都优先无线调试，不通才兜底投屏。
                fresh.setPreferProjection(needsProjectionForPlayback());
                fresh.setSelfOriginId(selfOriginId());
                fresh.setExtEnabled(extOk);
                fresh.setOpusEnabled(opusOk);
                // ★ 2026-11-08：音量乘数跟着送声档位走（外放档乘系统音量、静音档默认不乘）。
                // ★ 2.54.3：域内按角色（激活=静音源档 2 / 出声=外放档 1）。
                fresh.setSendMode(effectiveSendMode());
                fresh.setSilentVolPolicy(silentVolPolicy);
                // ★ 把"送什么声音"接上：音源 + 本机声音的授权。
                //   拿不到授权、或低于 Android 10 时，AudioSend 自己会退回麦克风并记下原因，
                //   界面拿 activeSourceKind() 如实显示"现在实际送的是哪一个"。
                fresh.setProjection(projection);
                fresh.setSourceKind(sourceKind);
                fresh.setTargets(eps);
                restoreGains(fresh);     // ★ 把（用户或对端同步来的）逐目标音量补回去
                fresh.start();
                sender = fresh;
                lastSendError = "";
                // ★ 送声音的同时把接收器也开起来：对方会把"我收到了多少"用统计包发回来，
                //   没有接收器就收不到这句回话（白名单里没有收听目标，所以不会出声）。
                ensureReceiver();
            } catch (Throwable t) {
                // 拿不到采集（被别的 App 占用 / 没权限）时不要把界面搞崩。
                Log.w(TAG, "启动发送失败 -> " + eps, t);
                lastSendError = String.valueOf(t);
                sendIds.clear();
                broadcastOn = false;
            }
        } else if (changed) {
            s.setTargets(eps);      // ★ 不重启采集，只换目标
            Log.i(TAG, "发送目标已更新：" + eps);
        }
        // ★ 第 2 档：以"发送器真的在跑"为准，而不是只看勾选意图 —— 采集失败时会还原音量。
        AudioSend nowSending = sender;
        sendingActive = nowSending != null && nowSending.isRunning();
        syncSilentVolume();
    }

    /**
     * 算出现在该送给哪些地址："广播"给全部在线设备 + 用户单独勾的那几台。
     *
     * <p><b>并且判"对端是不是确认走了"</b>（2026-10-14 用户反馈的安全问题：
     * 「电脑关闭应用，手机声音还在向电脑发送」）：勾选/广播是<b>意图</b>，
     * 这里再叠一层<b>活性</b> —— 确认走了的就不发，但意图保留，对方回来自动恢复。
     */
    /** ★ 2026-11-04：本机 originId = device_id 的稳定哈希（和电脑端 CRC32 口径一致）。 */
    private int selfOriginId() {
        Discovery d = discovery;
        return Proto.originIdOf(d == null ? "" : d.deviceId());
    }

    /**
     * ★ 2026-11-04（B 第一阶段）：这些发送目标是否**全部**声明 ext:1。
     *
     * <p>只认"发现列表里同一 host 的那台设备"；有一台找不到或 ext=false 就返回 false，
     * 整条链路退回老包。宁可少一层防环，也不能把老端的音频解码搞坏。
     */
    private boolean targetsSupportExt(List<String> eps) {
        if (eps == null || eps.isEmpty()) {
            return false;
        }
        Discovery d = discovery;
        List<Discovery.Peer> peers = d == null ? null : d.peers();
        if (peers == null || peers.isEmpty()) {
            return false;
        }
        for (String ep : eps) {
            if (ep == null) {
                return false;
            }
            int colon = ep.lastIndexOf(':');
            String host = colon > 0 ? ep.substring(0, colon).trim() : ep.trim();
            boolean found = false;
            for (Discovery.Peer p : peers) {
                if (p != null && p.host != null && p.host.equalsIgnoreCase(host)) {
                    found = true;
                    if (!p.ext) {
                        return false;
                    }
                    break;
                }
            }
            if (!found) {
                return false;
            }
        }
        return true;
    }

    /**
     * ★ 2.50：这些发送目标是否**全部**在信标里声明能解 Opus（{@code opus_rx:1}）。
     *
     * <p>和 {@link #targetsSupportExt(List)} 同一个口径：只认发现列表里同一 host 的那台；
     * 有一台找不到或不支持就整条链路用 PCM16。手填 IP 的电脑没有信标 → 永远 PCM16。
     * 这是向后兼容的硬要求：老电脑收到 Opus 负载只会当坏包丢掉，症状是"完全没声音"。
     */
    private boolean targetsSupportOpusRx(List<String> eps) {
        if (eps == null || eps.isEmpty()) {
            return false;
        }
        Discovery d = discovery;
        List<Discovery.Peer> peers = d == null ? null : d.peers();
        if (peers == null || peers.isEmpty()) {
            return false;
        }
        for (String ep : eps) {
            if (ep == null) {
                return false;
            }
            int colon = ep.lastIndexOf(':');
            String host = colon > 0 ? ep.substring(0, colon).trim() : ep.trim();
            boolean found = false;
            for (Discovery.Peer p : peers) {
                if (p != null && p.host != null && p.host.equalsIgnoreCase(host)) {
                    found = true;
                    if (!p.opusRx) {
                        return false;
                    }
                    break;
                }
            }
            if (!found) {
                return false;
            }
        }
        return true;
    }

    private List<String> collectSendTargets() {
        List<String> out = new ArrayList<String>();
        long nowMs = SystemClock.elapsedRealtime();
        StringBuilder gone = new StringBuilder();

        // ① 发现层看得见的设备：能看见 = 它活着（信标就是活性证据）
        boolean inZone = zoneInDomain();
        for (Discovery.Peer p : peers()) {
            if (p == null || p.host == null || p.host.isEmpty()) {
                continue;
            }
            // ★ 2.75（用户第 2 条）：开启域或私域的设备不支持点对点与广播；
            //   本机在域中只和同域成员走域通道；本机不在域中时域设备不进入点对点/广播目标。
            boolean zoneAllowed = inZone ? zonePeerAllowed(p) : zoneModeOfPeer(p).isEmpty();
            String id = idOf(p);
            boolean wantsP2p = sendIds.contains(id) && !inZone && !isPublicZonePeer(p);
            boolean wantsZone = broadcastOn && zoneAllowed;
            // ★ 2.113：域内按需下发 —— 手机/平板处于「激活」(state=1，不播放) 时不再
            //   实时收各设备的域音频；切到「出声」(state=2) 后信标更新自动恢复。
            //   电脑端保留接收（它可能兼作跨网段中继/声音总控，不能停喂）。
            if (wantsZone && inZone && p.zoneState != 2 && isAndroidPeer(p)) {
                wantsZone = false;
            }
            if (!wantsP2p && !wantsZone) {
                continue;   // ★ 2.60：域声音只发给同一私域成员/公域设备，不泄漏给局域网其它设备
            }
            sendHosts.put(id, p.host);
            sendLastAliveMs.put(id, nowMs);
            // ★ 2.42.2（第 2 条）：广播和点对点走各自独立的端口。
            //   广播 → 对端的 broadcast_port（47832）；点对点 → audio_port（47831）。
            //   老版本对端不公布广播口时**不回落** audio_port，否则端口隔离又失效了。
            if (wantsZone) {
                int bp = p.broadcastPort;
                boolean priv = inZone && "private".equals(zoneMode());
                if (priv) {
                    // ★ 2.54：私域声音只走私域专用端口（服务端协商/用户指定），不再走 47832。
                    bp = zonePort;
                    if (bp <= 0) {
                        // 等待服务端协商专用端口：只跳过域广播这一份，点对点照发。
                        bp = 0;
                    }
                }
                if (bp > 0) {
                    String ep = p.host + ":" + bp;
                    if (!out.contains(ep)) {
                        out.add(ep);
                    }
                } else if (!(inZone && "private".equals(zoneMode()))) {
                    gone.append("「").append(p.name).append("」版本过旧，没有广播端口（47832），")
                            .append("这次不给它发广播；请升级对端。\n");
                }
            }
            if (wantsP2p) {
                int port = p.audioPort > 0 ? p.audioPort : Proto.DEFAULT_AUDIO_PORT;
                String ep = p.host + ":" + port;
                if (!out.contains(ep)) {
                    out.add(ep);
                }
            }
        }
        // ② 用户单独勾过、但发现列表里暂时没有的：看心跳（T_STATS）还在不在，
        //    以及"上次确认它还活着"距今多久。超过宽限期就不发（意图保留）。
        //    ★ 但断联超过 2 分钟（LinkPolicy.CARD_STALE_MS）就直接删掉：这个对端不会回来了，
        //      连"送声音"的意图一起清（用户原话「这种已经信号断联两分钟的就直接删掉就好了，
        //      不然全堆积在程序里」）—— 那行"已停止向 XXX 发送"的陈旧提示也随之消失。
        List<String> staleIds = new ArrayList<String>();
        for (String id : new ArrayList<String>(sendIds)) {
            String host = sendHosts.get(id);
            Long last = sendLastAliveMs.get(id);
            if (host != null && last != null && LinkPolicy.cardStale(nowMs - last)) {
                staleIds.add(id);
                continue;
            }
            if (out.contains(endpointOf(id))) {
                continue;
            }
            if (broadcastOn && out.size() > 0) {
                continue;   // 广播模式下别的设备已经在发了，这台单独走下面的活性判断
            }
            if (host == null || last == null) {
                continue;   // 还没见过它长什么样：交给发现层去发现，不算"走了"
            }
            long silent = nowMs - last;
            if (silent > LinkPolicy.GRACE_MS) {
                gone.append(LinkPolicy.goneText(nameOfHost(host), silent)).append('\n');
            } else {
                Discovery.Peer p = findById(id);
                int port = (p != null && p.audioPort > 0) ? p.audioPort : Proto.DEFAULT_AUDIO_PORT;
                String ep = host + ":" + port;
                if (!out.contains(ep)) {
                    out.add(ep);
                }
            }
        }
        for (String id : staleIds) {
            // 意图、地址、活性记录一起清 —— 不留任何"堆在程序里"的陈旧条目。
            sendIds.remove(id);
            sendHosts.remove(id);
            sendLastAliveMs.remove(id);
            Log.i(TAG, "对端断联超过 2 分钟，已清掉送声目标：" + id);
        }
        if (broadcastOn && out.isEmpty() && !sendIds.isEmpty()) {
            gone.append("广播开着，但现在一台设备都联系不上（都离线了）。\n");
        }
        String gt = gone.toString().trim();
        if (!gt.equals(sendSuspendedText)) {
            sendSuspendedText = gt;
            if (gt.length() > 0) {
                Log.i(TAG, "发送目标被暂停：" + gt.replace('\n', ' '));
            }
        }
        return out;
    }

    /** 取 map 里的增益；没有就返回 GAIN_UNSET（= "我没报过"，对端会保持它自己的值）。 */
    private static float gainOf(Map<String, Float> m, String host) {
        Float v = m.get(host);
        return v == null ? Diagnosis.GAIN_UNSET : v;
    }

    private static long tsOf(Map<String, Long> m, String host) {
        Long v = m.get(host);
        return v == null ? 0L : v;
    }

    /** 某一台的目标地址（"host:port"）；不知道就返回空串。 */
    private String endpointOf(String id) {        String host = sendHosts.get(id);
        if (host == null || host.isEmpty()) {
            return "";
        }
        Discovery.Peer p = findById(id);
        int port = (p != null && p.audioPort > 0) ? p.audioPort : Proto.DEFAULT_AUDIO_PORT;
        return host + ":" + port;
    }

    /** ★ 因为"确认走了"而暂停发送的说明（没有就返回空串）。界面/通知/报告都用它。 */
    public String sendSuspendedText() {
        return sendSuspendedText == null ? "" : sendSuspendedText;
    }

    /** 某台设备现在是不是"用户想送、但确认走了所以暂停了"（界面显示用）。 */
    public boolean isSuspendedTarget(String host) {
        if (host == null || host.isEmpty()) {
            return false;
        }
        AudioSend s = sender;
        if (s != null) {
            for (SendFanout.TargetStats ts : s.targetStats()) {
                if (host.equals(ts.host)) {
                    return false;      // 还在目标表里 = 还在发
                }
            }
        }
        for (Map.Entry<String, String> e : sendHosts.entrySet()) {
            if (host.equals(e.getValue()) && (sendIds.contains(e.getKey()) || broadcastOn)) {
                return true;
            }
        }
        return false;
    }

    /** 「📢 广播我的声音」界面状态用的人话。 */
    public String broadcastStateText() {
        int n = sendTargetCount();
        StringBuilder sb = new StringBuilder(200);
        if (!broadcastOn) {
            sb.append("没开：只有你单独点了「送声音」的设备会收到。");
            if (n > 0) {
                sb.append("现在送 ").append(n).append(" 台。");
            }
            return sb.toString();
        }
        sb.append("正在广播：我的声音同时送给 ").append(n).append(" 台在线设备");
        if (n == 0) {
            sb.append("（现在一台都没看见 —— 对面得先能被发现）");
        }
        sb.append("。");
        sb.append(bandwidthText());
        return sb.toString();
    }

    /**
     * ★ 带宽的实话。
     *
     * <p>PCM16 立体声 48kHz = 48000×2×2 = 192000 字节/秒 ≈ <b>0.19 MB/s（1.5 Mbit/s）每个目标</b>。
     * （注意别把 1536 kbit/s 念成 1536 KB/s —— 差 8 倍。这里写的是字节数。）
     * 真正先吃紧的不是带宽，而是每个 1948 字节的包会被 IP 层拆成 2 个分片、以及每多一个目标
     * 就多一次系统调用 —— 所以目标多时提示"可能卡"，而不是编一个更吓人的数字。
     */
    public String bandwidthText() {
        int n = Math.max(1, sendTargetCount());
        AudioSend s = sender;
        if (s != null && s.opusActive()) {
            // ★ 2.50：Opus 128kbps + 28 字节包头 + 8 字节扩展段，每 10ms 一包。
            double perSec = (Proto.HEADER_SIZE + Proto.EXT_SIZE
                    + OpusSoundEncoder.expectedPacketBytes()) * 100.0;
            double total = n * perSec / 1048576.0;
            return String.format(java.util.Locale.US,
                    "Opus %dkbps：每台约 %.1f KB/s；%d 台合计约 %.2f MB/s。",
                    OpusSoundEncoder.BITRATE / 1000, perSec / 1024.0, n, total);
        }
        double mbPerSec = n * (Proto.SAMPLE_RATE * Proto.CHANNELS * 2) / 1048576.0;
        String t = String.format(java.util.Locale.US,
                "每台约 0.19 MB/s（1.5 Mbit/s）；%d 台合计约 %.2f MB/s。", n, mbPerSec);
        if (n >= 4) {
            t += "⚠ 目标较多：包会被拆成 IP 分片、空口占用也成倍增加，可能卡顿。";
        }
        return t;
    }

    /** 当前实际送给了几台。 */
    public int sendTargetCount() {
        AudioSend s = sender;
        return (s == null) ? 0 : s.targetCount();
    }

    /** 逐目标发送统计（界面"送"电平条 + 诊断报告）。发送器不在时返回空表。 */
    public List<SendFanout.TargetStats> sendTargetStats() {
        AudioSend s = sender;
        if (s == null) {
            return new ArrayList<SendFanout.TargetStats>();
        }
        try {
            return s.targetStats();
        } catch (Throwable t) {
            return new ArrayList<SendFanout.TargetStats>();
        }
    }

    /** 送给某一台的电平 0~1（界面"送"电平条用）。 */
    public float sendPeakFor(String host) {
        AudioSend s = sender;
        if (s == null || host == null || host.isEmpty()) {
            return 0f;
        }
        try {
            return clamp01(s.targetPeak(host));
        } catch (Throwable t) {
            return 0f;
        }
    }

    /** 在线设备数（含本机）。 */
    public int onlineCountIncludingSelf() {
        return peers().size() + 1;
    }

    // ────────────────── ★ 每台设备自己的可调音量（"我听它的 / 我送它的"） ──────────────────
    //
    // 用户原话：「我要求的是各设备【可调节】的音量条。当然现在有的显示实际音量条也不错」
    // —— 所以电平条（实时显示）保留，旁边再加一条可调滑杆。
    // 两条滑杆控制的都是【我们这一层】的增益（绝不碰手机系统音量，这条口径和回归测试都在）：
    //   · 我听它的 → AudioRecv 里只乘这一路的样本
    //   · 我送它的 → SendFanout 里只缩放发给这一台的那份包
    // 主音量滑杆（"我们这一层的音量"）是总增益，叠在这些单台增益之上，互不冲突。

    /** 设定"我听它的"增益（0~1.5，1.0 = 原样）。立刻生效，并且会同步给对端（共享增益）。 */
    public void setPeerRecvGain(String host, float g) {
        float v = LinkPolicy.clampGain(g);
        applyRecvGain(host, v);
        linkRecvGainTs.put(host, System.currentTimeMillis());     // 本地改的：时间戳最新
        linkRecvGainChangedAtMs.put(host, SystemClock.elapsedRealtime());
        pokeGainStats();      // 别让对端等满 2 秒才看到新值（拖动时按 ~120ms 节流）
    }

    /** 某一台现在的"我听它的"增益。 */
    public float peerRecvGain(String host) {
        Float v = linkRecvGain.get(host);
        if (v != null) {
            return v;
        }
        AudioRecv r = receiver;
        if (r == null || host == null) {
            return 1f;
        }
        try {
            return r.hostGain(host);
        } catch (Throwable t) {
            return 1f;
        }
    }

    /** 设定"我送它的"增益（0~1.5，1.0 = 原样）。立刻生效，并且会同步给对端（共享增益）。 */
    public void setPeerSendGain(String host, float g) {
        float v = LinkPolicy.clampGain(g);
        applySendGain(host, v);
        linkSendGainTs.put(host, System.currentTimeMillis());
        linkSendGainChangedAtMs.put(host, SystemClock.elapsedRealtime());
        pokeGainStats();      // 同上：对端不等那 2 秒（拖动时按 ~120ms 节流）
    }

    /** 上一次因为"拖音量"叫醒统计线程的时刻（elapsedRealtime）。 */
    private volatile long lastGainPokeMs;

    /**
     * ★ 2026-11-01 真机自测（USB 调试）：拖动滑杆时每一帧都会调 setPeerRecvGain/
     * setPeerSendGain，原来每一帧都 {@link #pokeStats()}，一次拖动就是几十个统计包。
     * 电脑端按到达顺序落增益，UDP 乱序时最后可能停在**中间值**（实测 0.51 被 1.45 顶掉）。
     * 这里按 120ms 节流：拖动过程仍有连续的视觉反馈，松手时界面会再补一次
     * {@link #pokeStats()}（见 MainActivity.onStopTrackingTouch），保证**最终值**最后一个发出。
     */
    private void pokeGainStats() {
        long now = SystemClock.elapsedRealtime();
        if (now - lastGainPokeMs < 120L) {
            return;
        }
        lastGainPokeMs = now;
        pokeStats();
    }

    /** 某一台现在的"我送它的"增益。 */
    public float peerSendGain(String host) {
        Float v = linkSendGain.get(host);
        if (v != null) {
            return v;
        }
        return 1f;
    }

    public boolean isListening(Discovery.Peer p) {
        synchronized (lock) {
            return p != null && listenIds.contains(idOf(p));
        }
    }

    /**
     * 这台设备现在会不会收到我的声音（**用户单独勾了它**才算）。
     *
     * <p>★ 2026-10-16 用户澄清（原话）：「手机点击开广播，手机上就会直接打开所有路由上的"送声音"…
     * 广播是设备只有开关本机"听""送"的权利的」——
     * 广播是**一条独立的线路**，不是"逐台针对性发送"。所以这一台卡片上的「送声音」
     * 永远只反映用户自己勾过的选择；广播开着时不再把每张卡都点亮
     * （"我正在广播"只由上面那个 📢 开关显示）。
     * 广播期间逐台那个按钮会被画成灰的、点了给一句说明（见 MainActivity.onSendClick）。
     */
    public boolean isSending(Discovery.Peer p) {
        synchronized (lock) {
            if (p == null) {
                return false;
            }
            return sendIds.contains(idOf(p));
        }
    }

    public int listeningCount() {
        synchronized (lock) {
            return listenIds.size();
        }
    }

    public int sendingCount() {
        synchronized (lock) {
            if (broadcastOn) {
                // 广播时"送声几台"就是实际目标数（否则通知栏会写"送声 0"而其实在广播）
                return Math.max(sendIds.size(), sendTargetCount());
            }
            return sendIds.size();
        }
    }

    /** 「已连接几台」：收或发都算连上（同一台既收又发只算一台；广播时算上所有在线设备）。 */
    public int connectedCount() {
        synchronized (lock) {
            Set<String> all = new LinkedHashSet<String>(listenIds);
            all.addAll(sendIds);
            if (broadcastOn) {
                boolean inZone = zoneOn && zoneState > 0;
                for (Discovery.Peer p : peers()) {
                    if (inZone && !zonePeerAllowed(p)) {
                        continue;   // ★ 2.54：域里只统计真正互通的成员（公域设备/同私域成员）
                    }
                    all.add(idOf(p));
                }
            }
            return all.size();
        }
    }

    /**
     * 把已经消失的设备从「收听 / 送声」名单里摘掉。
     *
     * <p>为什么要这个：对端关机或走出 Wi-Fi 后，Discovery 15 秒会把它的卡片摘掉，
     * 卡片一没，用户就再也点不到那个开关 —— 麦克风却还开着。这既是隐私问题也是体验问题。
     * 所以卡片消失 = 自动停掉对应的传输。
     *
     * <p>只有"确实见过设备、且发现服务在跑"时才清理：否则 Wi-Fi 刚打开、列表还是空的时候，
     * 用户刚点下的开关会被立刻清掉。
     */
    public void pruneGoneTargets() {
        synchronized (lock) {
            // ★ 「听广播」或「广播我的声音」开着时不能提前返回：那时用户很可能一台设备都没看见，
            //   而目标集合的同步（新设备上线要自动开始收我的声音）就靠下面那几行。
            if (!channelListen && !broadcastOn
                    && (!sawPeer || (sendIds.isEmpty() && listenIds.isEmpty()))) {
                return;
            }
            Discovery d = discovery;
            if (d == null || !d.isRunning()) {
                return;
            }
            Set<String> alive = new LinkedHashSet<String>();
            for (Discovery.Peer p : peers()) {
                alive.add(idOf(p));
            }
            boolean changed = false;
            for (String id : new ArrayList<String>(sendIds)) {
                if (!alive.contains(id)) {
                    // ★ 不再把用户的"送声音"意图删掉（2026-10-14 安全检查）：
                    //   对方关掉 App 之后我们要停止发送，但**意图要留着** —— 它回来自动恢复，
                    //   不该让用户再点一次。真正决定"发不发"的是 collectSendTargets 里的活性判断。
                    changed = true;
                }
            }
            // ★ 关键修复（2026-10-12 真机反馈）：不再因为"设备列表里暂时没有"就取消
            // 用户的「收听」选择。Wi-Fi 上偶尔丢一两个信标是常态（15 秒没收到就当设备走了），
            // 设备只要在列表里闪一下，下面这段就会把 listenIds 清空 → 接收器被停 →
            // 而且再也不会自己起来。现场表现正是"界面显示收听中，但缓冲 0ms、流 0"。
            // 用户的勾选只有用户自己能取消；对方真的关机了，收不到包自然就没声音，不需要停。
            //
            // ★ 发送侧改成"同步目标集合"（2026-10-14）：广播开着时，新上线的设备要自动开始收到
            //   我的声音；目标没了就自动少发一份。全程不重启采集（见 syncSenderTargets）。
            syncSenderTargets();
            if (changed && sendIds.isEmpty() && !broadcastOn) {
                Log.i(TAG, "送声音的目标没了，发送器已停");
            }
            // ★ 2.42.2（第 2 条）：两档收听各管各的接收器，互不替代。
            if (channelListen && !channelReceiverRunning()) {
                ensureChannelReceiver();
            } else if (!channelListen && channelReceiver != null) {
                stopChannelReceiver();
            }
            if (!listenIds.isEmpty() && receiver == null) {
                ensureReceiver();
            } else if (listenIds.isEmpty() && sender == null && receiver != null) {
                // 既不听也不送：点对点接收器只是刚才为了收对端统计才开着的，可以收掉了。
                stopReceiver();
            }
            applyAllowedHosts();
        }
    }

    // ────────────────────────── ★ 送什么声音（音源 + 授权） ──────────────────────────

    /** 用户选的音源。注意这可能和实际采的不一样，看 {@link #activeSourceKind()}。 */
    public int sourceKind() {
        return sourceKind;
    }

    /** <b>实际</b>在采的音源：没在送声音时就是用户选的那个。界面显示"现在送的是什么"必须用它。 */
    public int activeSourceKind() {
        AudioSend s = sender;
        if (s != null && s.isRunning() && s.activeSourceKind() >= 0) {
            return s.activeSourceKind();
        }
        return sourceKind;
    }

    /** 用户选的音源和实际在采的不一样吗（= 界面上要显眼地写清楚原因）。 */
    public boolean sourceMismatch() {
        AudioSend s = sender;
        return s != null && s.isRunning() && s.activeSourceKind() >= 0
                && s.activeSourceKind() != sourceKind;
    }

    /** 音源开关：true = 在采（按 sourceKind），false = 已停止。 */
    public boolean sourceEnabled() {
        return sourceEnabled;
    }

    /**
     * 音源<b>真实的状态</b>（{@link SourcePolicy} 的 SRC_OFF / SRC_MIC / SRC_PLAYBACK）。
     *
     * <p>界面那两颗按钮的视觉状态只许从它读，而且<b>每次刷新都重新算</b>（实时问采集端
     * {@link #activeSourceKind()}）—— 绝不用缓存的标志位，否则就会出现用户报过的
     * "实际在采麦克风、按钮却还是灰的"。
     */
    public int sourceState() {
        return SourcePolicy.state(sourceEnabled, activeSourceKind());
    }

    /** 这一颗音源按钮现在该不该点亮（供界面读；返回的就是引擎当下的真实状态）。 */
    public boolean sourceActive(int kind) {
        return SourcePolicy.lit(sourceState(), kind);
    }

    /**
     * 应用一个音源状态（值来自 {@link SourcePolicy} 的纯函数，界面据此点亮/熄灭按钮）。
     *
     * <p>OFF = 停止采集：顺带把"送给谁 / 广播"的意图也清掉 —— 停止采集还显示"在送声音"是骗人的。
     * MIC / PLAYBACK = 打开（或热切）那一路；<b>同一时刻只有一路</b>（采集端只有一份 AudioRecord）。
     *
     * @param state           {@link SourcePolicy} 的状态值
     * @param whyIfStopping   停止时的原因（写进界面；空则用"你手动停止了采集"）
     */
    public void applySourceState(int state, String whyIfStopping) {
        synchronized (lock) {
            boolean on = state != SourcePolicy.SRC_OFF;
            sourceEnabled = on;
            if (on) {
                sourceKind = state;
                sourceStopReason = "";
            } else {
                String why = (whyIfStopping == null) ? "" : whyIfStopping;
                sourceStopReason = why.length() > 0 ? why : "你手动停止了采集";
                sendIds.clear();
                broadcastOn = false;
                // ★ 2.54.24：停掉音源时把还在等投屏授权的待办一并作废，避免授权回来
                //   又把 sourceEnabled 打开、自动继续送声/广播（用户已经说不要了）。
                pendingSendId = "";
                pendingBroadcastOn = false;
            }
            AudioSend s = sender;
            if (on && s != null) {
                try {
                    s.setProjection(projection);
                    s.setSourceKind(sourceKind);
                } catch (Throwable t) {
                    Log.w(TAG, "切换音源失败", t);
                }
            }
            syncSenderTargets();
            // ★ 2.61（用户要求「手机软件只弹一次，而不是每次使用音频都弹出」）：
            //   关闭采集/切到麦克风都不再释放 MediaProjection。授权留在 App 进程里，
            //   下次切回「本机声音」或进入私域直接复用；只有系统收回授权、
            //   或整个服务停止（用户退出 App / 系统回收）时才释放。
            if (!on) {
                stopReceiverIfIdle();
            }
        }
    }

    /** 这台机器支不支持采本机声音（Android 10+）。 */
    public boolean playbackSupported() {
        return AudioSend.playbackSupported();
    }

    /**
     * ★ 2.75：用户点了「重试无线调试」或刚配对回来 → 立刻重新尝试启动发送端/对齐静音，
     * 不用等下一次目标变化或 30 秒冷却自动过期。
     */
    public void retrySenderNow() {
        synchronized (lock) {
            syncSenderTargets();
            syncSilentVolume();
        }
    }

    public boolean hasProjection() {
        return projection != null;
    }

    /**
     * ★ 2.110：用户手动点「关闭屏幕共享」时释放 MediaProjection 授权（长期授权策略不变，
     * 只有用户主动点或系统收回才释放）。如果正在用投屏采本机声音，按隐私口径停采而不是
     * 偷偷改用麦克风；下次再采本机声音需要重新向系统授权一次。
     */
    public boolean closeScreenShareByUser() {
        synchronized (lock) {
            if (projection == null) {
                selectedNoProjectionError();
                return false;
            }
            releaseProjection();
            projectionError = "已手动关闭屏幕共享授权；下次采本机声音需要重新授权";
            applySourceState(SourcePolicy.afterPlaybackLost(sourceState()), projectionError);
        }
        Log.i(TAG, "用户手动关闭屏幕共享授权，系统投屏通知应消失");
        return true;
    }

    private void selectedNoProjectionError() {
        // 没授权时点关闭只当作已关闭，保持原因可读，不让界面误以为仍持有。
        try {
            projectionError = "当前没有屏幕共享授权";
        } catch (Throwable ignored) {
        }
    }

    // ── ★ 端口设置（2026-11-01）：电脑端改过端口后，手机必须能填同样的值 ──

    private int savedPort(String key, int def) {
        try {
            int v = app.getSharedPreferences("audiomixing", Context.MODE_PRIVATE)
                    .getInt(key, def);
            return (v >= 1024 && v <= 65534) ? v : def;
        } catch (Throwable t) {
            return def;
        }
    }

    // ── ★ 2.42.3：三档性能预算（流畅 / 均衡 / 高音质）──

    private String savedText(String key, String def) {
        try {
            String v = app.getSharedPreferences("audiomixing", Context.MODE_PRIVATE)
                    .getString(key, def);
            return v == null ? def : v;
        } catch (Throwable t) {
            return def;
        }
    }

    /** 手机端抖动缓冲目标：流畅 55ms（20ms 包）/ 均衡 45ms（10ms 包）/ 高音质 60ms。 */
    private static int targetMsFor(String preset) {
        if ("smooth".equals(preset)) {
            return 55;
        }
        if ("high".equals(preset)) {
            return 60;
        }
        return AudioRecv.DEFAULT_TARGET_MS;
    }

    public String followQuality() {
        return followQuality;
    }

    /** ★ 2.31.4：auto / wired / wireless。 */
    public String linkPreference() {
        return linkPreference;
    }

    public String linkPreferenceLabel() {
        if ("wired".equals(linkPreference)) return "有线优先";
        if ("wireless".equals(linkPreference)) return "Wi-Fi 优先";
        return "自动";
    }

    /** 切换链路偏好；立即写 SharedPreferences 并通知发现层。 */
    public String setLinkPreference(String value) {
        String v = value == null ? "" : value.trim().toLowerCase();
        if (!"wired".equals(v) && !"wireless".equals(v)) {
            v = "auto";
        }
        linkPreference = v;
        try {
            app.getSharedPreferences("audiomixing", Context.MODE_PRIVATE)
                    .edit().putString("link_preference", v).apply();
        } catch (Throwable ignored) {
        }
        Discovery d = discovery;
        if (d != null) {
            d.setLinkPreference(v);
        }
        return v;
    }

    // ─────────────────── ★ 2.31.5 手动添加电脑（发现兜底） ───────────────────

    /** 已保存的手动电脑地址（只读副本）。 */
    public List<String> manualPeerHosts() {
        synchronized (lock) {
            return new ArrayList<String>(manualPeerHosts);
        }
    }

    /**
     * 手动添加一台电脑的 IP。
     *
     * <p>为什么不是"直接造一台设备"：我们不知道对方的音频端口/广播端口，
     * 伪造出来的卡片点了也没用。这里只把它当作**信标单播目标**：
     * 每轮给这个 IP 发一份信标，对方按正常流程回信标，发现层再把真实信息填满。
     *
     * @return 归一化后的 IP；格式不对返回空串（界面据此提示）。
     */
    public String addManualPeer(String raw) {
        String host = normalizeIpv4(raw);
        if (host.isEmpty()) {
            return "";
        }
        synchronized (lock) {
            if (!manualPeerHosts.contains(host)) {
                manualPeerHosts.add(host);
            }
            persistManualPeersLocked();
            Discovery d = discovery;
            if (d != null) {
                d.setManualHosts(new ArrayList<String>(manualPeerHosts));
            }
        }
        noteManualPeer("已手动添加电脑 " + host + "：每 2 秒给它单播一次信标");
        return host;
    }

    /** 清空手动添加的地址（回到纯自动发现）。 */
    public void clearManualPeers() {
        synchronized (lock) {
            manualPeerHosts.clear();
            persistManualPeersLocked();
            Discovery d = discovery;
            if (d != null) {
                d.setManualHosts(new ArrayList<String>(manualPeerHosts));
            }
        }
        noteManualPeer("已清空手动添加的电脑地址");
    }

    /** 手动电脑地址的变更只写日志（不冒充"送声错误"，避免界面上误报）。 */
    private void noteManualPeer(String message) {
        Log.i(TAG, message);
    }

    private void persistManualPeersLocked() {
        StringBuilder sb = new StringBuilder();
        for (String host : manualPeerHosts) {
            if (sb.length() > 0) {
                sb.append(',');
            }
            sb.append(host);
        }
        try {
            app.getSharedPreferences("audiomixing", Context.MODE_PRIVATE)
                    .edit().putString(KEY_MANUAL_PEERS, sb.toString()).apply();
        } catch (Throwable ignored) {
        }
    }

    /** 只接受点分十进制 IPv4；允许误带端口（"192.168.2.100:17830"）。
     *  只收私网/链路本地地址 —— 本程序只在同一局域网工作，绝不能把信标发到公网。 */
    private static String normalizeIpv4(String raw) {
        String s = raw == null ? "" : raw.trim();
        if (s.isEmpty()) {
            return "";
        }
        int colon = s.indexOf(':');
        if (colon > 0) {
            s = s.substring(0, colon);
        }
        String[] parts = s.split("\\.");
        if (parts.length != 4) {
            return "";
        }
        int[] oct = new int[4];
        for (int i = 0; i < 4; i++) {
            try {
                int v = Integer.parseInt(parts[i]);
                if (v < 0 || v > 255) {
                    return "";
                }
                oct[i] = v;
            } catch (NumberFormatException e) {
                return "";
            }
        }
        boolean lan = oct[0] == 10
                || (oct[0] == 172 && oct[1] >= 16 && oct[1] <= 31)
                || (oct[0] == 192 && oct[1] == 168)
                || (oct[0] == 169 && oct[1] == 254);
        return lan ? s : "";
    }

    /**
     * 发现自检的一句话摘要（界面"0 台设备"时显示）。
     *
     * <p>把"本机地址 / 发现端口 / 发了几份 / 收了几份 / 收到过自己没有"摊开：
     * 0 台设备可能是本机没发出去、发出去了没人收到、收到了但不是我们的协议……
     * 这几个数一比就能定位，不用再让用户猜。
     */
    public String discoverySummary() {
        Discovery d = discovery;
        if (d == null) {
            return "发现层未启动";
        }
        StringBuilder sb = new StringBuilder(220);
        sb.append("本机 ").append(d.localIpText())
                .append(" · 发现端口 ").append(d.boundPort())
                .append(" · 信标 发 ").append(d.beaconsSent())
                .append(" / 尝试 ").append(d.beaconRounds())
                .append(" / 收 ").append(d.beaconsReceived())
                .append(" / 自己 ").append(d.beaconsSelfReceived());
        if (!d.manualHosts().isEmpty()) {
            sb.append(" · 手动 ").append(d.manualHosts().size()).append(" 个");
        }
        String err = d.lastError();
        if (err != null && err.length() > 0) {
            sb.append("\n最近错误：").append(err);
        }
        return sb.toString();
    }

    /** 收到过多少份别人的信标（0 = 这条路从来没通过）。 */
    public long discoveryReceived() {
        Discovery d = discovery;
        return d == null ? 0 : d.beaconsReceived();
    }

    /** ★ 2.31.6：信标尝试轮数（含全部发送失败的轮次）。 */
    public long discoveryAttempts() {
        Discovery d = discovery;
        return d == null ? 0 : d.beaconRounds();
    }

    /** 当前跟随的档位：所有在线电脑里最低的那一档（没有电脑时均衡）。 */
    public String effectiveQuality() {
        int rank = 99;
        String eff = null;
        for (Discovery.Peer p : peers()) {
            if (p == null || !p.online() || !isComputerPeer(p)) {
                continue;
            }
            int r = qualityRank(p.quality);
            if (r < rank) {
                rank = r;
                eff = qualityName(r);
            }
        }
        return eff != null ? eff : "balanced";
    }

    /** 只跟电脑走：别的手机公布什么档位不该限制这台手机。 */
    private static boolean isComputerPeer(Discovery.Peer p) {
        if (p.webPort > 0) {
            return true;
        }
        String platform = p.platform == null ? "" : p.platform.toLowerCase();
        return platform.contains("win");
    }

    private static int qualityRank(String q) {
        if ("smooth".equals(q)) return 0;
        if ("high".equals(q)) return 2;
        return 1;   // balanced / 空 / 未知（老版本）= 均衡
    }

    private static String qualityName(int rank) {
        return rank <= 0 ? "smooth" : (rank >= 2 ? "high" : "balanced");
    }

    public String qualityLabel(String q) {
        if ("smooth".equals(q)) return "流畅";
        if ("high".equals(q)) return "高音质";
        return "均衡";
    }

    /**
     * ★ 2.46.13：电脑自动判定后把档位写进信标，手机这边跟着落到两路接收器。
     * 只在真的变了时才改，避免每次信标都重设缓冲目标。
     */
    public void applyFollowedQuality() {
        String eff = effectiveQuality();
        synchronized (lock) {
            if (eff.equals(followQuality)) {
                return;
            }
            followQuality = eff;
        }
        applyQualityToReceivers();
    }

    private void applyQualityToReceivers() {
        int ms = targetMsFor(followQuality);
        AudioRecv r = receiver;
        if (r != null) {
            r.setTargetBufferMs(ms);
        }
        AudioRecv c = channelReceiver;
        if (c != null) {
            c.setTargetBufferMs(ms);
        }
    }

    /**
     * ★ 2.52.18：跟随电脑主题（亮暗 + 预设色/自定义两色 + 渐变）。
     * 取第一台在线且带主题的电脑；调 {@link Palette#applyFromPc} 真正套用，
     * 变了会递增 Palette.revision，界面层看到后重建一次。
     */
    /**
     * ★ 2.54.4：主题只跟随「有音频连接」的设备（不再抓局域网第一台电脑就同步）：
     * <ul>
     *   <li>域内：私域成员跟随服务端（master）主题；本机是服务端时以本机主题为准；
     *       公域跟随域内连接的最新主题电脑。</li>
     *   <li>点对点：只算正在收听/送声/广播的电脑；同时连着 A/B 两台电脑时，
     *       选它们中「最后一次改主题（themeTs 最大）」的那套，并把该主题发给其余电脑（三端一致）。</li>
     * </ul>
     */
    public void applyFollowedTheme() {
        try {
            Discovery.Peer chosen = null;
            java.util.List<Discovery.Peer> connected = new java.util.ArrayList<Discovery.Peer>();
            for (Discovery.Peer p : peers()) {
                if (p == null || !p.online() || !isComputerPeer(p) || !p.themeSeen) {
                    continue;
                }
                if (!peerThemeConnected(p)) {
                    continue;
                }
                connected.add(p);
                if (chosen == null || p.themeTs > chosen.themeTs) {
                    chosen = p;
                }
            }
            if (chosen == null) {
                return;
            }
            Palette.applyFromPc(app, chosen.themeMode, chosen.themeBase, chosen.themeCustom,
                    chosen.themeC1, chosen.themeC2, chosen.themeGradient,
                    chosen.themeFlow, chosen.themeFlowSpeed, chosen.themeFlowC1, chosen.themeFlowC2);
            if (chosen.themeTs <= 0) {
                return;
            }
            StringBuilder sig = new StringBuilder(chosen.nodeId).append('#').append(chosen.themeTs);
            for (Discovery.Peer p : connected) {
                sig.append('|').append(p.nodeId).append('=').append(p.themeTs);
            }
            String key = sig.toString();
            if (key.equals(lastThemeSyncKey)) {
                return;
            }
            lastThemeSyncKey = key;
            for (Discovery.Peer p : connected) {
                if (p == chosen) {
                    continue;
                }
                if (p.themeTs >= chosen.themeTs && sameThemeFields(p, chosen)) {
                    continue;
                }
                sendThemeSyncTo(p, chosen);
            }
        } catch (Throwable t) {
            Log.w(TAG, "跟随电脑主题失败（已忽略）", t);
        }
    }

    private String lastThemeSyncKey = "";

    /**
     * 这台电脑现在和手机有没有「实际音频流动」（★ 2.69 从配置开关改成看真实链路）：
     * <ul>
     *   <li>本机真的在收它的声音（点对点 / 域 / 广播任一接收器最近 1 秒内有包）→ 是；</li>
     *   <li>本机在给它送声 / 广播 / 在域里送声，且对端统计确认正在收到我的包（新鲜且 recv&gt;0）→ 是；</li>
     *   <li>只是本机「一厢情愿」点了送声（例如对方开着域、根本不收点对点包）→ 否。</li>
     * </ul>
     */
    private boolean peerAudioFlowing(Discovery.Peer p) {
        if (p == null || p.host == null || p.host.isEmpty()) {
            return false;
        }
        if (actuallyReceivingFrom(p.host)) {
            return true;
        }
        boolean sendingToIt = broadcastOn || isSending(p);
        if (!sendingToIt) {
            return false;
        }
        Diagnosis.PeerStats ps = peerStats(p.host);
        if (ps == null) {
            return false;
        }
        long now = SystemClock.elapsedRealtime();
        return ps.fresh(now) && ps.recv > 0;
    }

    /** 本机任一接收器（点对点主接收器或域/广播接收器）最近是否真的收到这台设备的音频包。 */
    private boolean actuallyReceivingFrom(String host) {
        try {
            AudioRecv r = receiver;
            if (r != null && r.receivingFrom(host)) {
                return true;
            }
            AudioRecv c = channelReceiver;
            return c != null && c.receivingFrom(host);
        } catch (Throwable t) {
            return false;
        }
    }

    /** 这台电脑现在和手机有没有音频连接（域成员 / 点对点收听或送声 / 广播或听广播）。 */
    private boolean peerThemeConnected(Discovery.Peer p) {
        if (p == null || !p.online()) {
            return false;
        }
        if (zoneOn && zoneState > 0) {
            if (zoneServer && !zoneJoined()) {
                return false;   // 本机是私域服务端：以本机主题为准，不跟随成员
            }
            if ("private".equals(zoneModeLocked()) && zoneJoined()) {
                String m = zoneMaster == null ? "" : zoneMaster;
                if (m.isEmpty() || !(m.equals(p.nodeId) || m.equals(p.deviceId))) {
                    return false;
                }
                return peerAudioFlowing(p);
            }
            if (!(p.zoneOn && p.zoneState > 0 && zonePeerAllowed(p))) {
                return false;
            }
            return peerAudioFlowing(p);
        }
        // ★ 2.69：点对点/广播/听广播同样只认真实流动，不再因为「本机点了送声」就一厢情愿跟随主题。
        return peerAudioFlowing(p);
    }

    private static boolean sameThemeFields(Discovery.Peer a, Discovery.Peer b) {
        return a != null && b != null
                && eq(a.themeMode, b.themeMode) && eq(a.themeBase, b.themeBase)
                && a.themeCustom == b.themeCustom && eq(a.themeC1, b.themeC1)
                && eq(a.themeC2, b.themeC2) && a.themeGradient == b.themeGradient
                && a.themeFlow == b.themeFlow && a.themeFlowSpeed == b.themeFlowSpeed
                && eq(a.themeFlowC1, b.themeFlowC1) && eq(a.themeFlowC2, b.themeFlowC2);
    }

    private static boolean eq(String a, String b) {
        return (a == null ? "" : a).equals(b == null ? "" : b);
    }

    /** ★ 2.54.4：把最新主题同步给同连接的其它电脑（PC 端按 ts 只采纳更新的，不回环）。 */
    private void sendThemeSyncTo(Discovery.Peer target, Discovery.Peer src) {
        try {
            JSONObject th = new JSONObject();
            th.put("appearance", src.themeMode);
            th.put("base", src.themeBase);
            th.put("custom", src.themeCustom);
            th.put("c1", eq(src.themeC1, null) ? "" : src.themeC1);
            th.put("c2", eq(src.themeC2, null) ? "" : src.themeC2);
            th.put("gradient", src.themeGradient);
            th.put("flow", src.themeFlow);
            th.put("flow_speed", src.themeFlowSpeed);
            th.put("flow_c1", eq(src.themeFlowC1, null) ? "" : src.themeFlowC1);
            th.put("flow_c2", eq(src.themeFlowC2, null) ? "" : src.themeFlowC2);
            JSONObject o = new JSONObject();
            o.put("t", "theme");
            o.put("req", (int) (System.currentTimeMillis() & 0x7fffffff));
            o.put("ts", src.themeTs);
            o.put("theme", th);
            sendZoneCtl(o, target.nodeId, target.host);
        } catch (Throwable ignored) {
        }
    }

    /** 面板上的一行字：手机只显示「自动跟随电脑」和当前结果。 */
    public String qualityStateText() {
        String eff = effectiveQuality();
        int ms = targetMsFor(eff);
        boolean hasPc = false;
        for (Discovery.Peer p : peers()) {
            if (p != null && p.online() && isComputerPeer(p)) {
                hasPc = true;
                break;
            }
        }
        if (!hasPc) {
            return "音质：自动跟随电脑 · 未发现电脑，按" + qualityLabel("balanced")
                    + " · 抖动上限 " + ms + "ms";
        }
        return "音质：自动跟随电脑 · 当前 " + qualityLabel(eff)
                + " · 抖动上限 " + ms + "ms";
    }

    /**
     * 保存的发现端口（默认 17830）。
     *
     * ★ 2026-11-01 用户：两端默认端口选 17830。老版本存下来的是旧默认 47830 ——
     * 那是"从没改过"的值，升级时自动搬到 17830，和电脑端一起换（否则两端都停在
     * 47830 也还能连，但新的默认就永远落不了地）。用户自己填过的其它值（如 17930）
     * 一律不动。
     */
    public int configuredDiscoveryPort() {
        int v = savedPort("disc_port", Proto.DEFAULT_DISCOVERY_PORT);
        if (v == Proto.LEGACY_DISCOVERY_PORT) {
            v = Proto.DEFAULT_DISCOVERY_PORT;
            try {
                app.getSharedPreferences("audiomixing", Context.MODE_PRIVATE)
                        .edit().putInt("disc_port", v).apply();
            } catch (Throwable t) {
                Log.w(TAG, "迁移旧发现端口失败（本次仍按 17830 用）", t);
            }
        }
        return v;
    }

    /** 音频端口不再让用户填：自动选空闲口，并在信标里公布，电脑按它发。 */
    public int configuredAudioPort() {
        return Proto.DEFAULT_AUDIO_PORT;
    }

    /** 当前实际绑定的发现端口（没启动时返回配置值）。 */
    public int discoveryPort() {
        Discovery d = discovery;
        return (d != null) ? d.boundPort() : configuredDiscoveryPort();
    }

    /**
     * 只保存发现端口。音频端口自动选空闲口并通过信标公布，不再让用户填。
     * 端口在 {@link #start()} 时生效，所以界面保存后要提示"重启 App"。
     */
    public boolean savePorts(int disc) {
        if (disc < 1024 || disc > 65534) {
            return false;
        }
        try {
            app.getSharedPreferences("audiomixing", Context.MODE_PRIVATE)
                    .edit()
                    .putInt("disc_port", disc)
                    .remove("audio_port")
                    .apply();
            return true;
        } catch (Throwable t) {
            Log.w(TAG, "端口设置存不下来", t);
            return false;
        }
    }

    public String projectionError() {
        return projectionError == null ? "" : projectionError;
    }

    /** 授权弹窗之前先记下"授权回来要送给哪一台"，拿不到授权就清掉。 */
    public void requestSendWithPlayback(Discovery.Peer p) {
        pendingSendId = (p == null) ? "" : idOf(p);
        pendingSendMode = -1;
    }

    /** ★ 2026-12-26：拿到投屏授权后把送声档位切到 mode（1=外放档）。 */
    public void requestSendWithPlayback(Discovery.Peer p, int mode) {
        pendingSendId = (p == null) ? "" : idOf(p);
        pendingSendMode = (mode == 1 || mode == 2) ? mode : -1;
    }

    /** ★ 2.54.22：外放档广播我的声音前等投屏授权；授权回来后自动打开广播。 */
    public void requestBroadcastWithPlayback() {
        pendingBroadcastOn = true;
    }

    /** 用户放弃了授权（关掉了系统窗口/点了拒绝）：把待办清掉，别让界面一直转圈。 */
    public void cancelPendingSend(String why) {
        String id = pendingSendId;
        pendingSendId = "";
        pendingSendMode = -1;
        pendingBroadcastOn = false;
        if (id != null && id.length() > 0) {
            lastSendError = (why == null || why.length() == 0) ? "没有拿到送本机声音的授权" : why;
        }
    }

    /** 待办的那台设备 id（诊断报告里用：不是空的就是"卡在等授权"）。 */
    public String pendingSendId() {
        return pendingSendId == null ? "" : pendingSendId;
    }

    /**
     * 授权成功。由 {@link MixService} 调用 —— 而且必须在<b>已经启动的、
     * 类型含 mediaProjection 的前台服务里</b>调：targetSdk 34 下顺序反了系统直接抛
     * SecurityException（这是 Android 14 的硬性要求）。
     */
    public void onProjectionGranted(MediaProjection p) {
        if (p == null) {
            onProjectionFailed("系统没有返回授权对象");
            return;
        }
        String target;
        boolean wantBroadcast;
        synchronized (lock) {
            // ★ 2.61：授权照样保存并长期复用。以前如果弹窗期间用户关了「本机声音」就 p.stop()，
            //   导致下一次用音频又要重新弹系统窗；现在保留授权，源停着也不影响以后热切回来。
            projection = p;
            projectionError = "";
            sourceStopReason = "";
            try {
                // 必须注册回调：授权被系统收回时要立刻知道，否则界面会一直显示"送声中"
                // 而实际上一片静音 —— 那是最难查的一种假象。
                p.registerCallback(projectionCallback(), mainHandler);
            } catch (Throwable t) {
                Log.w(TAG, "注册投屏回调失败（继续用，只是收不到系统收回的通知）", t);
            }
            target = (pendingSendId == null) ? "" : pendingSendId;
            pendingSendId = "";
            int wantMode = pendingSendMode;
            pendingSendMode = -1;
            wantBroadcast = pendingBroadcastOn;
            pendingBroadcastOn = false;
            if (wantMode == 1 || wantMode == 2) {
                sendModePref = wantMode;
                saveSendMode();
            }
            // ★ 用户点了系统授权窗口 = 明确要本机声音：把音源开关打开，再热切到本机声音。
            if (sourceKind == AudioSend.SRC_PLAYBACK) {
                sourceEnabled = true;
            }
            AudioSend s = sender;
            if (s != null && sourceEnabled && sourceKind == AudioSend.SRC_PLAYBACK) {
                try {
                    s.setProjection(p);
                    s.setSourceKind(AudioSend.SRC_PLAYBACK);
                    if (wantMode == 1 || wantMode == 2) {
                        // ★ 2026-12-26：静音档 → 外放档切换拿到投屏授权后，立刻让采集改走投屏。
                        s.setPreferProjection(needsProjectionForPlayback());
                        s.setSendMode(effectiveSendMode());
                    }
                } catch (Throwable t) {
                    Log.w(TAG, "授权到手后切换到本机声音失败", t);
                }
            }
            if (wantMode == 1 || wantMode == 2) {
                syncSilentVolume();
            }
            // 授权到位后重建一次发送端：之前没授权时它打不开，现在能采了。
            syncSenderTargets();
        }
        if (wantBroadcast) {
            setBroadcasting(true);         // ★ 2.54.22：外放档广播等授权的那次，现在开始广播
            return;
        }
        if (target.length() > 0 && sourceEnabled) {
            Discovery.Peer t = findById(target);
            if (t != null && t.host != null && !t.host.isEmpty()) {
                setSending(t, true);       // 授权前用户点的那一台：现在真的开始送
            } else {
                lastSendError = "授权拿到了，但设备列表里已经找不到那台设备了";
                Log.w(TAG, lastSendError);
            }
        }
    }

    /** 授权失败（用户在系统窗口点了拒绝，或系统不给）。必须如实记下来。 */
    public void onProjectionFailed(String err) {
        String msg = (err == null || err.length() == 0) ? "授权失败（原因未知）" : err;
        synchronized (lock) {
            projectionError = msg;
            pendingSendId = "";
            pendingSendMode = -1;
            pendingBroadcastOn = false;
            AudioSend s = sender;
            if (s != null) {
                try {
                    s.setProjection(null);
                } catch (Throwable ignored) {
                }
            }
            // ★ 绝不自动开麦：本机声音这条路断了就【停止】，并由用户自己决定下一步。
            applySourceState(SourcePolicy.afterPlaybackLost(sourceState()), msg);
        }
        Log.w(TAG, "采本机声音的授权没拿到：" + msg);
    }

    /**
     * 系统把授权收回了（用户在状态栏点"停止投放"、或者被别的 App / 系统抢走）。
     *
     * <p>★ 2026-10-19 用户第 1 条（隐私硬约束）：<b>绝不自动退回麦克风</b>。
     * 旧代码在这里 {@code setSourceKind(SRC_MIC)}，于是用户"停止本机声音采集"时麦克风被
     * <b>悄悄打开</b>（而按钮还是灰的，显示与实际不一致）—— 这正是"严重危害用户安全"那条。
     * 现在的处理：本机声音采集一律<b>停止</b>，界面如实显示"已停止 + 原因"。
     */
    public void onProjectionStopped() {
        synchronized (lock) {
            boolean wasGranted = projection != null;
            projection = null;
            // ★ 2.54.24：授权被系统收回同样作废等授权的待办（否则下次授权会莫名续送/续广播）。
            pendingSendId = "";
            pendingBroadcastOn = false;
            if (wasGranted) {
                projectionError = "系统收回了「录制/投射」授权（在状态栏点了停止，或被别的 App 抢走）";
            }
            String reason = projectionError.length() > 0 ? projectionError : "「录制/投射」授权没了";
            AudioSend s = sender;
            if (s != null) {
                try {
                    s.setProjection(null);
                } catch (Throwable t) {
                    Log.w(TAG, "清掉旧授权失败", t);
                }
            }
            // 本机声音还在采 → 停掉；麦克风在采则不受影响（那条路和授权无关）。
            applySourceState(SourcePolicy.afterPlaybackLost(sourceState()), reason);
        }
        Log.w(TAG, "采本机声音的授权被系统收回了");
    }

    /**
     * ★ 2.61：旧版本在「停止送声 / 停止广播 / 切走音源」时调用它释放投屏授权，
     * 结果每次再用音频都要重新弹一次系统窗口（用户明确要求只弹一次）。
     * 现在保留为空操作，授权只在系统收回或整个 App/服务停止时释放。
     */
    private void releaseProjectionIfIdle() {
        // 故意不释放：见 applySourceState / setSending / setBroadcasting 的说明。
    }

    /** 释放授权（停引擎时调用）。释放之后要再送本机声音就得重新授权一次。 */
    private void releaseProjection() {
        MediaProjection p;
        synchronized (lock) {
            p = projection;
            projection = null;
            pendingSendId = "";
            // ★ 2.54.26：停引擎/释放授权时同样作废「等授权回来开广播」的待办；
            //   否则进程内单例 Engine 重启后，下一次任意投屏授权回来会莫名把广播打开。
            pendingBroadcastOn = false;
            // 采集端手里那份引用也要清掉：它继续拿着一个已经 stop 的对象，
            // 下次热切回本机声音只会得到一片静音。
            AudioSend s = sender;
            if (s != null) {
                try {
                    s.setProjection(null);
                } catch (Throwable ignored) {
                }
            }
        }
        if (p == null) {
            return;
        }
        try {
            MediaProjection.Callback cb = projectionCallback;
            if (cb != null) {
                p.unregisterCallback(cb);
            }
        } catch (Throwable ignored) {
            // 没注册成功过就会抛，忽略
        }
        try {
            p.stop();
        } catch (Throwable t) {
            Log.w(TAG, "停止投屏授权失败", t);
        }
    }

    private MediaProjection.Callback projectionCallback() {
        if (projectionCallback == null) {
            projectionCallback = new MediaProjection.Callback() {
                @Override
                public void onStop() {
                    onProjectionStopped();
                }
            };
        }
        return projectionCallback;
    }

    // ── 这些是给界面和诊断报告用的人话（只在这一处定义，免得两种说法把用户绕晕）──

    /** 「当前选择」那一行。 */
    public String sourceNameText() {
        return AudioSend.sourceName(sourceKind)
                + (sourceKind == AudioSend.SRC_PLAYBACK ? "（手机上正在放的音乐/视频/游戏）" : "（对讲用）");
    }

    /** 「实际采集」那一行：和用户选的不一样时，把原因一起写出来。 */
    public String activeSourceText() {
        AudioSend s = sender;
        if (s == null || !s.isRunning() || s.activeSourceKind() < 0) {
            return "没在采集（没点过任何一台的「送声音」）";
        }
        int act = s.activeSourceKind();
        StringBuilder sb = new StringBuilder(AudioSend.sourceName(act));
        if (act == sourceKind) {
            sb.append(" ✓");
        } else {
            sb.append(" ⚠（你要的是 ").append(AudioSend.sourceName(sourceKind))
                    .append("，采不到：").append(mismatchReason(s)).append("）");
        }
        return sb.toString();
    }

    /** 采集不到时给用户看的原因（优先用采集线程记下的那条）。 */
    public String mismatchReason(AudioSend s) {
        String e = (s == null) ? "" : s.lastError();
        if (e != null && e.length() > 0) {
            return e;
        }
        String p = projectionError();
        return p.length() > 0 ? p : "原因未知（看诊断报告）";
    }

    /** 「系统支持」那一行。 */
    public String playbackSupportText() {
        String ver = "Android " + Build.VERSION.RELEASE + "（API " + Build.VERSION.SDK_INT + "）";
        if (AudioSend.playbackSupported()) {
            return "支持 ✓ —— " + ver + "，可以用系统声音采集（AudioPlaybackCapture）";
        }
        return "不支持 ✗ —— " + ver + " 低于 Android 10，系统没有采集本机声音这个能力，只能用麦克风";
    }

    /** 「授权状态」那一行。 */
    public String projectionStateText() {
        if (!AudioSend.playbackSupported()) {
            return "不需要（低版本没有这个能力）";
        }
        if (projection != null) {
            return "已授权 ✓（本次 App 运行期间一直复用：切换音源 / 停送 / 进出私域都不再弹窗；重启 App 或系统收回后才需再授权一次）";
        }
        String e = projectionError();
        if (e.length() > 0) {
            return "没有授权 ✗ —— " + e;
        }
        return "还没授权 —— 点任意一台的「送声音」会弹一次系统授权框，允许后就能送本机声音";
    }

    /** 「采集格式」那一行。 */
    public String captureFormatText() {
        AudioSend s = sender;
        if (s == null || !s.isRunning()) {
            return "（没在采集）";
        }
        return s.captureFormatText();
    }

    /**
     * 「静音情况」那一行 —— 采本机声音时最值钱的一条：
     * 包在发、但一直是零，几乎就是 DRM 保护内容或"禁止被采集的 App"。
     */
    public String silenceText() {
        AudioSend s = sender;
        if (s == null || !s.isRunning()) {
            return "（没在采集）";
        }
        long ms = s.silentMs();
        if (ms < 1500) {
            return "有声音 ✓（最近 " + (ms / 100) / 10f + " 秒内采到过内容）";
        }
        String sec = String.format(java.util.Locale.US, "%.1f", ms / 1000.0);
        if (!s.everLoud()) {
            return "一直是静音 ✗（已连续 " + sec + " 秒没有任何声音）"
                    + (s.activeSourceKind() == AudioSend.SRC_PLAYBACK
                    ? "—— 采本机声音时这通常意味着：这段内容是 DRM 保护的（部分音乐/影视 App）、"
                    + "或者那个 App 主动禁止了被采集；先在手机上放点声音试试。"
                    : "—— 麦克风没收到声音（手机静音了？离得远？）");
        }
        return "最近 " + sec + " 秒没有声音（之前在正常采）";
    }

    /**
     * 界面主卡片里那句「现在送的是什么」。
     *
     * <p>★ 说的是<b>引擎当下的真实状态</b>（{@link #sourceState()}，实时问采集端），不是"用户上次选的"。
     * 用户第 1 条报的"实际在采麦克风、按钮却还是灰的"就是两者不一致造成的。
     */
    public String sourceStateText() {
        if (!AudioSend.playbackSupported()) {
            return "你的安卓版本（Android " + Build.VERSION.RELEASE + "）不支持采集本机声音，只能用麦克风。"
                    + "要送手机上正在放的声音，需要 Android 10 及以上。";
        }
        int state = sourceState();
        if (state == SourcePolicy.SRC_OFF) {
            String why = sourceStopReason.length() > 0 ? ("（" + sourceStopReason + "）") : "";
            return "已停止采集" + why + "：两个音源都关着（同一时刻只能采一路）。"
                    + "点「🔊 本机声音」或「🎤 麦克风」才会重新开始采。";
        }
        AudioSend s = sender;
        boolean sending = s != null && s.isRunning();
        if (state == SourcePolicy.SRC_PLAYBACK) {
            if (sending) {
                return "正在送：🔊 本机声音（手机上正在放的音乐/视频/游戏）";
            }
            return "已打开 🔊 本机声音采集；点任意一台设备的「送声音」开始送"
                    + (projection == null ? "（第一次会让你在系统窗口里点一次允许）" : "") + "。";
        }
        // 麦克风：把"另一颗为什么灭了"写清楚（用户第 3 条口径：同一时刻只能采一路）。
        String exclusive = "（同一时刻只能采一路：开了麦克风，「🔊 本机声音」那颗就是关的）";
        if (sending) {
            return "正在送：🎤 麦克风（对讲用的）" + exclusive;
        }
        return "已打开 🎤 麦克风采集；点任意一台设备的「送声音」开始送。" + exclusive;
    }

    /** 采本机声音却一直是静音时的提醒；不需要提醒就返回空串。 */
    public String silenceHintText() {
        AudioSend s = sender;
        if (s == null || !s.isRunning() || s.activeSourceKind() != AudioSend.SRC_PLAYBACK) {
            return "";
        }
        long ms = s.silentMs();
        if (ms < 4000) {
            return "";
        }
        String sec = String.format(java.util.Locale.US, "%.0f", ms / 1000.0);
        if (!s.everLoud()) {
            return "⚠ 本机声音已经送了 " + sec + " 秒，但一直是静音："
                    + "DRM 保护的内容（部分音乐/影视 App）和主动禁止被采集的 App 采不到，属正常现象；"
                    + "先在手机上放点声音验证一下。";
        }
        return "本机声音最近 " + sec + " 秒是静的（之前采到过）。";
    }

    private Discovery.Peer findById(String id) {
        for (Discovery.Peer p : peers()) {
            if (id.equals(idOf(p))) {
                return p;
            }
        }
        return null;
    }

    private void ensureReceiver() {
        if (receiver != null) {
            return;
        }
        try {
            // 带 Context 的构造会拿 WifiLock：不收包时 Wi-Fi 进省电模式会把抖动缓冲冲垮。
            AudioRecv r = new AudioRecv(app, audioPort, hostGate);
            // ★ 2026-12-30：新建接收器立即套用当前「我们这一层」音量，避免重建后跳回 1.0。
            r.setGain(Math.min(1f, Math.max(0f, volume)));
            // ★ 2.42.3（第 1 条）：点对点接收器换口时不许抢占广播口 47832。
            r.setReservedPort(broadcastPort);
            // ★ 2.46.13：抖动目标跟随电脑当前档位（没有电脑时按均衡 = 45ms）。
            r.setTargetBufferMs(targetMsFor(followQuality));
            // ★ 2.42.3（第 1 条）：旧版本电脑仍把广播发到 47831；只对这类旧设备放行，
            //   新设备走 47832，两档隔离不受影响。
            r.setLegacyChannelJudge(new AudioRecv.LegacyChannelJudge() {
                @Override
                public boolean allow(String host) {
                    return legacyChannelAllowed(host);
                }
            });
            // ★ 2026-11-04（B 第一阶段）：自回声过滤的基准。对自己 device_id 的哈希；
            //   收到 originId == 自己的帧直接丢并计数（诊断页显示"自回声丢弃 N"）。
            r.setSelfOriginId(selfOriginId());
            // ★ 2026-12-26：跨网段中继包按 originId 还原真实设备（显示/准入/音量都按它）。
            r.setOriginHostResolver(new AudioRecv.OriginHostResolver() {
                @Override
                public String resolve(int originId, String sourceHost) {
                    return originHostFor(originId, sourceHost);
                }
            });
            // ★ 对端统计的回话入口：对方每 2 秒会说一次"我发了多少、是不是正在发"。
            //   回调在收包线程上，所以只做"解析 + 存起来"；解析失败就当没收到，
            //   绝不能让一份坏包把"收听"整条链路带走。
            r.setStatsListener(new AudioRecv.StatsListener() {
                @Override
                public void onStats(String host, byte[] payload) {
                    onPeerStats(host, payload);
                }
            });
            // ★ 2026-11-02：默认音频端口被别的 App 占时，AudioRecv 会自己换空闲口；
            //   必须在信标里公布实际端口，否则电脑按旧端口发过来全部丢包。
            r.setPortListener(new AudioRecv.PortListener() {
                @Override
                public void onPortChanged(int oldPort, int newPort) {
                    audioPort = newPort;
                    Discovery d = discovery;
                    if (d != null) {
                        try {
                            d.setAudioPort(newPort);
                        } catch (Throwable t) {
                            Log.w(TAG, "同步音频端口到信标失败", t);
                        }
                    }
                    Log.i(TAG, "音频端口已改为 " + newPort + "（原 " + oldPort + "），信标已同步");
                }
            });
            r.start();
            receiver = r;
            // ★ 端口被别的 App 占了时 AudioRecv 会换一个；信标必须跟着改，
            //   否则电脑按信标里的旧端口发过来，手机永远收不到。
            int actual = r.port();
            if (actual > 0 && actual != audioPort) {
                audioPort = actual;
                Discovery d = discovery;
                if (d != null) {
                    d.setAudioPort(actual);
                }
            }
            applyAllowedHosts();
            // ★ 2026-11-02：接收器重建后，把每台设备用户设过的「我听它的」补回去。
            //   原来只补发送侧（restoreGains），重开收听/保存端口后滑杆还写着 0.40，
            //   实际接收增益却回到了 1.00 —— 条子和声音不一致。
            restoreRecvGains(r);
            ensureMediaSession();
        } catch (Throwable t) {
            Log.w(TAG, "启动收听失败（端口 " + audioPort + " 可能被占）", t);
        }
    }

    /**
     * 把「要听哪几台」同步给接收端。
     *
     * <p>地址取自 listenHosts（用户点选那一刻记下来的），**不**在这里现查设备列表 ——
     * 现查的话，设备只要在列表里闪一下，白名单就会退化成"只允许 255.255.255.255"，
     * 一个包都收不进来，而且不会自己恢复（这是真机上遇到的头号问题）。
     *
     * <p>AudioRecv 的语义是"名单空 = 全收"，所以这里必须把名单显式写满 ——
     * 一台都没有时留一个不可能命中的占位地址，避免退化成全收。
     */
    private void applyAllowedHosts() {
        // ★ 2026-12-26：后台统计线程也会周期性同步白名单（补上同一设备新出现的链路地址）；
        // 与 UI 线程的 listenIds/listenHosts 修改互斥，避免并发遍历。
        synchronized (lock) {
        AudioRecv r = receiver;
        if (r == null) {
            return;
        }
        try {
            r.clearAllowed();
            // ★ 2.42.2（第 2 条）：这里只维护**点对点**名单。广播由独立的
            //   channelReceiver（47832、channelMode=true）负责，不再靠"名单留空 = 全收"。
            int n = 0;
            for (String id : listenIds) {
                // ★ 2026-12-26：一台设备可能有多条链路地址（USB/有线/Wi-Fi）；允许它
                // 全部已知地址，否则音频从另一条链路来时会被白名单直接拒收。
                java.util.List<String> hosts = new java.util.ArrayList<String>();
                Discovery.Peer peer = peerByNode(id);
                if (peer != null) {
                    hosts.addAll(peer.knownHosts());
                }
                String primary = listenHosts.get(id);
                if (primary != null && !primary.isEmpty() && !hosts.contains(primary)) {
                    hosts.add(primary);
                }
                for (String host : hosts) {
                    if (host != null && !host.isEmpty()) {
                        r.allow(host, true);
                        n++;
                    }
                }
            }
            if (n == 0) {
                r.allow("255.255.255.255", true);
            }
        } catch (Throwable t) {
            Log.w(TAG, "同步收听名单失败", t);
        }
        }
    }

    private void stopReceiver() {
        AudioRecv r = receiver;
        receiver = null;
        statsCache = null;
        if (r != null) {
            try {
                r.stop();
            } catch (Throwable t) {
                Log.w(TAG, "停止收听失败", t);
            }
        }
        // ★ 2.42.2：广播接收器还活着时，媒体会话不能拆。
        if (channelReceiver == null) {
            releaseMediaSession();
        }
    }

    /**
     * ★ 2.42.2（第 2 条）：拉起**广播专用**接收器（47832）。
     *
     * <p>它用 {@code setChannelMode(true)}，准入只看「听广播」开关，
     * 不经过点对点名单；和 {@link #ensureReceiver()} 完全独立。
     */
    private void ensureChannelReceiver() {
        // ★ 2.54.2：只有「出声」(state=2) 才启动域接收/播放；激活（没点出声）不启动（发送照常），
        //   等用户点「出声」后由 zoneTick 自动恢复。
        if (zoneOn && zoneState > 0 && !zoneShouldPlayLocked()) {
            return;
        }
        if (channelReceiver != null && channelReceiver.isRunning()) {
            return;
        }
        if (channelReceiver != null) {
            // ★ 2.42.3（第 1 条）：上一次起来了但绑口失败（running=false）。不重建的话
            //   它会一直挂在那里、再也收不到任何广播包 —— 重建一次才有机会恢复。
            //   绑口失败后 3 秒内不重复尝试：端口被别人占着时，150ms 一轮地 bind 只是白烧 CPU。
            long now = SystemClock.elapsedRealtime();
            if (now < channelReceiverRetryAtMs) {
                return;
            }
            channelReceiverRetryAtMs = now + 3000L;
            stopChannelReceiver();
        }
        try {
            final boolean privateMode = zoneInDomain() && "private".equals(zoneMode());
            int listenPort = broadcastPort;
            if (privateMode) {
                listenPort = zonePort;
                if (listenPort <= 0) {
                    return;     // ★ 等待服务端协商专用端口（不能退回广播口，否则私域不私）
                }
            }
            AudioRecv r = new AudioRecv(app, listenPort, hostGate);
            // ★ 2026-12-30：域/广播接收器新建时也立即套用当前「我们这一层」音量。
            r.setGain(Math.min(1f, Math.max(0f, volume)));
            // ★ 2.42.3（第 1 条）：广播接收器换口时不许抢占点对点口 47831。
            r.setReservedPort(audioPort);
            // ★ 2.46.13：广播接收器同样跟随电脑档位。
            r.setTargetBufferMs(targetMsFor(followQuality));
            r.setChannelMode(true);
            // ★ 2.111：域接收只认域音量/本机音量，不带入点对点「我听它的」旧增益（防旧值压哑）。
            r.setIgnoreHostGain(zoneInDomain());
            // ★ 2.54.1：域卡片「本机音量」也作用到域/广播这一路接收器。
            r.setLocalGain(zoneLocalGain);
            // ★ 2.54：域来源准入（公域=只收公域设备；私域=只收同一私域成员；域关闭拒收域设备）。
            r.setHostJudge(new AudioRecv.HostJudge() {
                @Override
                public boolean allow(String host) {
                    return zoneChannelHostAllowed(host);
                }
            });
            if (zoneState == 2) {
                // ★ 2.54.2：出声 = 本机播放整个域混合声；有耳机走耳机（耳机在哪就听哪），没耳机用扬声器外放。
                r.setPreferSpeaker(!zoneHeadphonesConnected());
            }
            r.setSelfOriginId(selfOriginId());
            // ★ 2026-12-26：域通道是跨网段中继音频的入口，按 originId 还原真实设备 host。
            r.setOriginHostResolver(new AudioRecv.OriginHostResolver() {
                @Override
                public String resolve(int originId, String sourceHost) {
                    return originHostFor(originId, sourceHost);
                }
            });
            r.setStatsListener(new AudioRecv.StatsListener() {
                @Override
                public void onStats(String host, byte[] payload) {
                    onPeerStats(host, payload);
                }
            });
            r.setPortListener(new AudioRecv.PortListener() {
                @Override
                public void onPortChanged(int oldPort, int newPort) {
                    if (zoneInDomain() && "private".equals(zoneMode())) {
                        synchronized (lock) {
                            if (zoneServer) {
                                zonePort = newPort;
                                zonePortError = "";
                                zonePortNotifyMs = 0;
                                notifyZonePortLocked();
                                Log.i(TAG, "私域端口 " + oldPort + " 被占用，服务端改用 " + newPort + " 并通知成员");
                            } else {
                                zonePortError = "私域端口 " + oldPort + " 被占用（实际绑定 " + newPort + "），请让服务端换一个端口";
                                Log.w(TAG, zonePortError);
                            }
                        }
                        return;
                    }
                    broadcastPort = newPort;
                    Discovery d = discovery;
                    if (d != null) {
                        try {
                            d.setBroadcastPort(newPort);
                        } catch (Throwable t) {
                            Log.w(TAG, "同步广播端口到信标失败", t);
                        }
                    }
                    Log.i(TAG, "广播端口已改为 " + newPort + "（原 " + oldPort + "），信标已同步");
                }
            });
            r.start();
            channelReceiver = r;
            statsCache = null;
            int actual = r.port();
            if (!privateMode && actual > 0 && actual != broadcastPort && actual != audioPort) {
                broadcastPort = actual;
                Discovery d = discovery;
                if (d != null) {
                    d.setBroadcastPort(actual);
                }
            }
            restoreRecvGains(r);
            zonePeerGainApplied.clear();
            syncZonePeerGainsLocked();      // ★ 2.54.3：重建接收器后立刻恢复各来源设备的域音量
            ensureMediaSession();
            Log.i(TAG, (privateMode ? "私域接收器已启动：专用端口 " : "广播接收器已启动：") + listenPort
                    + "（点对点 " + audioPort + " 不受影响）");
        } catch (Throwable t) {
            Log.w(TAG, "启动广播接收失败（端口 " + (zoneInDomain() && "private".equals(zoneMode()) ? zonePort : broadcastPort) + " 可能被占）", t);
        }
    }

    private void stopChannelReceiver() {
        AudioRecv r = channelReceiver;
        channelReceiver = null;
        zonePeerGainApplied.clear();
        statsCache = null;
        if (r != null) {
            try {
                r.stop();
            } catch (Throwable t) {
                Log.w(TAG, "停止广播接收失败", t);
            }
        }
        if (receiver == null) {
            releaseMediaSession();
        }
    }

    /**
     * ★ 2026-11-02 用户：手机音量面板里分「手机音量」和「App 音量」，
     * 希望本应用能出现在「App 音量」那一栏，而不是只跟着手机媒体总音量走。
     *
     * <p>Android 的分应用音量只认"正在播放媒体的、有 MediaSession 的 App"。
     * 我们播放用的是 AudioTrack（USAGE_MEDIA），但没有会话 —— 系统音量面板里
     * 就只剩一个总的媒体音量。这里在开始收听时建一个本地播放的 MediaSession
     * （不接管按键、不做播放控制，只为让系统把我们识别成媒体 App），
     * 停止收听时立刻释放；不常驻、不伪造"正在播放"。
     */
    private void ensureMediaSession() {
        if (mediaSession != null || app == null) {
            return;
        }
        synchronized (lock) {
            if (mediaSession != null) {
                return;
            }
            try {
                AudioAttributes attrs = new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_MEDIA)
                        .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                        .build();
                MediaSession s = new MediaSession(app, "AudioMixing");
                // ★ 2026-12-30：显式传主线程 Handler，避免发现线程（无 Looper）调
                //   changeZoneRoleLocked 时 MediaSession.setCallback 抛 NullPointerException。
                s.setCallback(new MediaSession.Callback() {
                    // 不接管播放/暂停：这个会话只为让系统看见"我们在放媒体"。
                }, mainHandler);
                s.setPlaybackToLocal(attrs);
                PlaybackState state = new PlaybackState.Builder()
                        .setState(PlaybackState.STATE_PLAYING,
                                PlaybackState.PLAYBACK_POSITION_UNKNOWN, 1.0f)
                        .build();
                s.setPlaybackState(state);
                s.setActive(true);
                mediaSession = s;
            } catch (Throwable t) {
                Log.w(TAG, "创建媒体会话失败（分应用音量可能不显示）", t);
            }
        }
    }

    private void releaseMediaSession() {
        MediaSession s = mediaSession;
        mediaSession = null;
        if (s == null) {
            return;
        }
        try {
            s.setActive(false);
        } catch (Throwable ignored) {
        }
        try {
            s.release();
        } catch (Throwable ignored) {
        }
    }

    private void stopSender() {
        AudioSend s = sender;
        sender = null;
        if (s != null) {
            try {
                s.stop();
            } catch (Throwable t) {
                Log.w(TAG, "停止送声音失败", t);
            }
        }
    }

    // ────────────────────────── ★ 对端统计交换（两机互报） ──────────────────────────

    /**
     * 收到一份对端统计（<b>跑在收包线程上</b>）。
     *
     * <p>为什么这里还要再兜一层 try/catch：{@link AudioRecv} 的收包线程虽然也兜了，
     * 但真机 Wi-Fi 上什么怪包都有，解析失败顶多是这一份统计丢掉，
     * <b>绝不能让"收听"整条链路陪葬</b>（那条链路刚刚才修好）。
     */
    private void onPeerStats(String host, byte[] payload) {
        try {
            if (host == null || host.isEmpty() || payload == null) {
                return;
            }
            Diagnosis.PeerStats ps = Diagnosis.parse(payload, payload.length);
            if (ps == null) {
                return;                 // 不是统计包/被截断了，静默丢掉
            }
            // ★ 2026-11-01 用户：「电脑端修改音量手机不同步」。
            //   根因在这里：这一层原来把**UDP 来源 IP** 当设备键，而界面 / 收听名单 /
            //   发送目标用的都是**发现层选出的 peer.host**。电脑有双网卡 / VPN / Wi-Fi 与
            //   有线并存时，统计包从哪块网卡发出和信标里报的地址可能不是同一个 ——
            //   音量就被写进了一个界面永远不读的键（手机→电脑那条按 node_id 走，所以正常）。
            //   统计包里的 `node` 才是稳定身份：先用它反查出同一个 peer.host，再往下传，
            //   两处的键从此是同一个字符串。
            String key = resolveHost(ps.node, host);
            ps.host = key;
            ps.receivedAtMs = SystemClock.elapsedRealtime();
            // ★ 心跳也是一条"它还活着"的证据：电脑关掉 App 之后信标和心跳都会停，
            //   这两条一起构成"确认走了"的判据（见 collectSendTargets 的宽限期）。
            onHeartbeat(key);
            if (!key.equals(host)) {
                onHeartbeat(host);      // 发送名单万一还按来源地址记着，也一并刷新
            }
            // ★ 2026-11-08：电脑端可以切换"静音档乘数策略"（同一个设置，两个入口）。
            handleRemoteSilentPolicy(key, ps);
            if (ps.silentPolicyOnly) {
                return;             // 纯设置包：不参与收听/增益/对端统计，处理完就走
            }
            // ★ 2026-12-19：点对点相互智连 —— 对端在统计里声明它对我们开了智连 → 先镜像本机名单。
            applyMirrorSmart(key, ps);
            // ★ ① 对端请求我收听它（它正在把声音送给我）→ 自动打开收听（可撤销）
            handleWantListen(key, ps);
            // ★ ① 共享音量：对端报的"它送我的那条链路"的音量 = 我这条接收链路的音量。
            //   第二个地址是**音频包真正的来源**（AudioRecv 按它记增益），两者不一致时一起设。
            handleRemoteGain(key, ps, host);
            synchronized (peerLock) {
                peerStats.remove(key);
                peerStats.put(key, ps);    // 重新插入 = 最新的排在最后，下面按顺序淘汰最老的
                while (peerStats.size() > PEER_STATS_MAX) {
                    java.util.Iterator<String> it = peerStats.keySet().iterator();
                    if (!it.hasNext()) {
                        break;
                    }
                    it.next();
                    it.remove();
                }
            }
        } catch (Throwable t) {
            Log.w(TAG, "对端统计解析失败（已忽略这一份）", t);
        }
    }

    // ────────────────── ★ ④ 心跳 / ① 自动收听 / ① 共享音量 ──────────────────

    /** 收到一个统计包 = 对端还活着：把这台设备的"最后确认活着"时间刷新。 */
    private void onHeartbeat(String host) {
        long nowMs = SystemClock.elapsedRealtime();
        for (Map.Entry<String, String> e : sendHosts.entrySet()) {
            if (host.equals(e.getValue())) {
                sendLastAliveMs.put(e.getKey(), nowMs);
            }
        }
    }

    /**
     * ★ 「智连」名单（按设备地址 host 记，2026-10-18 用户第 6 条）。
     *
     * <p>命中的设备：它点「送给它」时，本机<b>自动替它打开收听</b>。手机端<b>只</b>自动开"听"，
     * 绝不自动往外送声音 —— 那是用户点名的安全边界。默认名单是空的 = 一台都不自动。
     *
     * <p>为什么按 host 而不按节点 id：这张名单是**用户点出来**的，地址在发现列表里最直观；
     * 而统计包那条路（{@link #onPeerStats}）会先把 node 反查成同一个 peer.host 再进来，
     * 所以两处用的仍然是同一个键。
     */
    private final Set<String> smartHosts = new LinkedHashSet<String>();
    /** ★ 2026-12-19：对端上一次自报的「它对我们是否开了智连」，用来识别 true→false 的明确关闭。 */
    private final Map<String, Boolean> remoteSmartSeen = new java.util.HashMap<String, Boolean>();
    // ★ 2026-11-04（A）：电脑显式「请开始/停止接收」的请求号与回执。
    //   host → 已处理到的最大 reqId（同一个号只处理一次）；
    //   host → "id|action|reason"（拼进本机统计发回去，电脑端能看到结果）。
    private final Map<String, Long> lastListenReqId = new java.util.HashMap<String, Long>();
    private final Map<String, String> listenAckFor = new java.util.HashMap<String, String>();
    /**
     * ★ 我们替哪几台【自动打开过】收听（按 host 记，2026-10-15 用户反馈第 3 条）。
     *
     * <p>为什么必须单独记一笔：对端说"我不送了"（wantListen=false）时，只有
     * <b>我们替它自动开的</b>那一条该收回；用户自己点开的一律不碰（撤销不是惩罚，
     * 只是把当初替他打开的那一下收回去）。没有这份记录就只能猜，猜错就是动用户的设置。
     */
    private final Set<String> autoListenHosts = new LinkedHashSet<String>();

    /** 这台设备开没开「智连」（host 为空一律算没开；界面拿它给第 4 颗按钮上色）。 */
    public boolean isSmart(String host) {
        if (host == null || host.isEmpty()) {
            return false;
        }
        synchronized (lock) {
            return smartOnLocked(host);
        }
    }

    /**
     * ★ 2026-11-04（第 7 条）：智连名单**不能只按 IP** 判。
     *
     * <p>用户真机：手机上开了智连，电脑一「送声音」手机却不自动收听 —— 电脑有双网卡/
     * VPN 时，统计包从另一块网卡进来（或者信标里报的地址换过一次），`resolveHost`
     * 算出的 host 与当初点开关时的 host 不是同一个字符串，`smartHosts.contains(host)`
     * 就永远 false，代码看起来全对、功能就是不生效。
     *
     * <p>现在同一个设备只要命中任一稳定键就算开了：当前地址、节点 id、设备名。
     * 旧版本存下来的纯 IP 名单照常有效（向后兼容）。
     */
    private boolean smartOnLocked(String host) {
        if (smartHosts.contains(host)) {
            return true;
        }
        Discovery.Peer p = peerByHost(host);
        if (p == null) {
            return false;
        }
        if (smartHosts.contains(idOf(p))) {
            return true;
        }
        String name = p.name == null ? "" : p.name.trim();
        return !name.isEmpty() && smartHosts.contains(name);
    }

    /**
     * 切换这台设备的「智连」开关并落盘，返回<b>新状态</b>（界面据此立刻上色，不必等下一帧）。
     *
     * <p>不用额外做别的：名单一变，下一轮统计包（每 ~2 秒一次）走到 {@link #handleWantListen}
     * 时判据自然就变了 —— 对端还在请求的话，那一轮就会自动把收听打开；对端没在请求，
     * 开了也只是"允许"，不会凭空多出一条收听。
     */
    public boolean toggleSmart(String host) {
        if (host == null || host.isEmpty()) {
            return false;
        }
        boolean nowOn;
        synchronized (lock) {
            boolean on;
            if (smartOnLocked(host)) {
                // 关掉时把该设备的几个键一起摘掉（地址 / 节点 id / 名字），
                // 避免"换了 IP 还显示开、点一下却关不掉"。
                smartHosts.remove(host);
                Discovery.Peer p0 = peerByHost(host);
                if (p0 != null) {
                    smartHosts.remove(idOf(p0));
                    if (p0.name != null) smartHosts.remove(p0.name.trim());
                }
                on = false;
            } else {
                // ★ 2.72：只有「公域」的对方设备不接受点对点智连；私域允许。
                Discovery.Peer pz = peerByHost(host);
                if (pz != null && isPublicZonePeer(pz)) {
                    Log.i(TAG, "对方在域中，拒绝打开智连：" + host);
                    return false;
                }
                if (localPublicZoneLocked()) {
                    Log.i(TAG, "本机在域中，拒绝打开智连：" + host);
                    return false;
                }
                // ★ 2026-11-04（A 硬规则）：广播模式和智连不能组合。广播开着时
                //   只能关、不能开；UI 也会置灰，但引擎必须再挡一次（防旧界面绕过）。
                if (isBroadcasting()) {
                    Log.i(TAG, "广播开着，拒绝打开智连：" + host);
                    return false;
                }
                // 同时记节点 id / 名字：以后它换 IP 了，智连仍然跟着这台设备走。
                smartHosts.add(host);
                Discovery.Peer p1 = peerByHost(host);
                if (p1 != null) {
                    smartHosts.add(idOf(p1));
                    if (p1.name != null && !p1.name.trim().isEmpty()) {
                        smartHosts.add(p1.name.trim());
                    }
                }
                on = true;
            }
            saveSmartHosts();
            nowOn = on;
        }
        // ★ 2026-12-19：点对点相互智连 —— 开关一变立刻补发一轮统计，把 smart_link 报给对端。
        pokeStats();
        // ★ 2026-11-04（第 11 条）：刚打开智连就**立刻**看一次对端缓存的统计，
        //   对方已经在送就马上开始收 —— 不再等下一轮 2 秒统计包，更不该等二十秒。
        if (nowOn) {
            applySmartNow(host);
        }
        return nowOn;
    }

    /**
     * ★ 2026-12-19（用户）：点对点模式下两个设备的「智连」相互生效。
     *
     * <p>对端在统计包里带 {@code smart_link}（它对「我们」是否开了智连）：
     * 开启 → 本机也把这台设备加入智连名单（双方按钮同时亮、双向自动收听）；
     * 关闭 → 只有先看到过它 true、现在变 false 才镜像关闭（避免请求在途时被上一轮 false 误删）；
     * 广播模式下不镜像（智连只服务具名点对点）。
     */
    private void applyMirrorSmart(String host, Diagnosis.PeerStats ps) {
        if (host == null || host.isEmpty() || ps == null || !ps.hasSmartLink) {
            return;
        }
        boolean changed = false;
        boolean mirroredOn = false;
        synchronized (lock) {
            Boolean prev = remoteSmartSeen.get(host);
            remoteSmartSeen.put(host, ps.smartLink);
            boolean local = smartOnLocked(host);
            if (ps.smartLink) {
                Discovery.Peer pCheck = peerByHost(host);
                if (!local && !isBroadcasting() && !localPublicZoneLocked() && !isPublicZonePeer(pCheck)) {
                    smartHosts.add(host);
                    Discovery.Peer p = peerByHost(host);
                    if (p != null) {
                        smartHosts.add(idOf(p));
                        if (p.name != null && !p.name.trim().isEmpty()) {
                            smartHosts.add(p.name.trim());
                        }
                    }
                    saveSmartHosts();
                    changed = true;
                    mirroredOn = true;
                    Log.i(TAG, "「智连」相互生效（对端已开启）：" + nameOrHost(host));
                }
            } else if (prev != null && prev.booleanValue() && local
                    && !ps.broadcast && !isBroadcasting()) {
                smartHosts.remove(host);
                Discovery.Peer p = peerByHost(host);
                if (p != null) {
                    smartHosts.remove(idOf(p));
                    if (p.name != null) {
                        smartHosts.remove(p.name.trim());
                    }
                }
                saveSmartHosts();
                changed = true;
                Log.i(TAG, "「智连」相互关闭（对端已关闭）：" + nameOrHost(host));
            }
        }
        if (changed) {
            if (mirroredOn) {
                applySmartNow(host);
            }
            pokeStats();
        }
    }

    /** 开智连的瞬间用缓存里的最后一份统计走一遍同一套判据（不伪造发送状态）。 */
    private void applySmartNow(String host) {
        if (host == null || host.isEmpty()) {
            return;
        }
        Diagnosis.PeerStats cached = null;
        synchronized (peerLock) {
            cached = peerStats.get(host);
        }
        if (cached != null && cached.sending) {
            handleWantListen(host, cached);
        }
    }

    // ── 「智连」名单的持久化（键 smart_hosts，逗号分隔；host 里不会有逗号）──

    private void saveSmartHosts() {
        if (app == null) {
            return;
        }
        try {
            StringBuilder sb = new StringBuilder();
            for (String h : smartHosts) {
                if (sb.length() > 0) {
                    sb.append(',');
                }
                sb.append(h);
            }
            app.getSharedPreferences("audiomixing", Context.MODE_PRIVATE)
                    .edit().putString("smart_hosts", sb.toString()).apply();
        } catch (Throwable t) {
            Log.w(TAG, "「智连」名单存不下来", t);
        }
    }

    private void loadSmartHosts() {
        if (app == null) {
            return;
        }
        try {
            String raw = app.getSharedPreferences("audiomixing", Context.MODE_PRIVATE)
                    .getString("smart_hosts", "");
            for (String h : raw.split(",")) {
                String t = h.trim();
                if (!t.isEmpty()) {
                    smartHosts.add(t);
                }
            }
        } catch (Throwable t) {
            Log.w(TAG, "「智连」名单读不回来", t);
        }
    }

    /** 对端在请求我收听：**只有这台设备开了「智连」**才自动加进收听名单。 */
    private void handleWantListen(String host, Diagnosis.PeerStats ps) {
        synchronized (lock) {
            // ★ 2.72：公域屏蔽点对点；私域允许（与卡片按钮/引擎开关同一判据）。
            if (localPublicZoneLocked() || isPublicZonePeer(peerByHost(host))) {
                return;
            }
            boolean already = false;
            for (String id : listenIds) {
                if (host.equals(listenHosts.get(id))) {
                    already = true;
                    break;
                }
            }
            // ★ 2026-10-18 用户第 6 条：判据只剩「这台设备开没开『智连』」。
            //   删掉的两个旧判据（全局总开关 + "关过一次就永不再自动"的黑名单）见 LinkPolicy.listenAction。
            boolean smart = smartOnLocked(host);
            // ★ 这条收听是不是【我们替它自动开的】：只有这种才允许被"我不送了"收回去。
            boolean autoAdded = autoListenHosts.contains(host);
            // ★ 2026-11-01 用户：「智连不好用，实际状态和按键表达状态不匹配」。
            //   根因之一是 `want_listen` 由**发送方**决定发不发（旧电脑只在它自己开了
            //   「智连」时才发）。智连开在**本机**这张卡片上，就不该等对方开口：
            //   对方统计里 `sending=true` = 它确实在往我这儿发（点对点或广播都一样），
            //   本机直接收下。`want_listen` 仍然保留 —— 对方明确请求时也照样自动开。
            //   反向的停止语义不变：`sending=false` 且是我们替它开的，就收回。
            // ★ 2026-11-04（A 硬规则）：广播模式和智连不能组合 —— 广播开着时
            //   智连不再自动开收听（按钮也置灰）；用户手动点的收听不受影响。
            boolean want = !isBroadcasting() && (ps.wantListen || (smart && ps.sending));
            int action = LinkPolicy.listenAction(smart, already, want, autoAdded);
            if (action == LinkPolicy.LISTEN_ADD) {
                // 用节点 id 做键（找不到 Peer 就用地址兜底，和 listenHosts 的约定一致）
                Discovery.Peer p = peerByHost(host);
                String id = (p != null) ? idOf(p) : host;
                listenIds.add(id);
                listenHosts.put(id, host);
                listenPorts.put(id, (p != null && p.audioPort > 0) ? p.audioPort : Proto.DEFAULT_AUDIO_PORT);
                autoListenHosts.add(host);      // 记一笔：这条是我们替它开的
                // ★ 不再往界面上弹"XX 请求收听，已自动打开"这类提示（用户第 6 条点名不要）：
                //   是否需要自动听由「智连」开关说了算，开着就静默生效，不需要每次都说一句。
                Log.i(TAG, "「智连」已自动打开收听：" + ((p != null) ? p.label() : host));
                ensureReceiver();
                applyAllowedHosts();
            } else if (action == LinkPolicy.LISTEN_REMOVE) {
                // ★ 2026-10-15 用户反馈第 3 条「电脑停止送音后手机依旧收音不停止」：
                //   对端明确说"我不送了" → 收回我们替它自动打开的那一条。
                //   边界与电脑端逐字对齐：只收自动开的，用户自己点开的收听不碰。
                java.util.Iterator<String> it = listenIds.iterator();
                while (it.hasNext()) {
                    String id = it.next();
                    if (host.equals(listenHosts.get(id))) {
                        it.remove();
                        listenHosts.remove(id);
                        listenPorts.remove(id);
                    }
                }
                autoListenHosts.remove(host);
                Log.i(TAG, "对端停了送声音，已收回自动打开的收听：" + nameOrHost(host));
                applyAllowedHosts();
                stopReceiverIfIdle();
            }
            // ★ 2026-10-18 用户第 6 条：LISTEN_REVOKED 这个分支已随旧黑名单一起删掉。
            //   旧的「关过一次就永不再自动」会永久卡死自动收听（用户第 1 条真机 bug），
            //   现在"不自动"只是「智连」没开，对端再请求也会正常按开关重新判断。
            // ★ 2026-11-04（A）：显式「请开始/停止接收」必须处理并回 ack —— 不再单向。
            handleExplicitListenRequest(host, ps);
        }
    }

    /**
     * ★ 2026-11-04（A）：处理电脑发来的显式 listen_req，并写下回执。
     *
     * <p>策略和「智连」一致：**接收方的智连说了算**。没开智连 → 明确回 ignored，
     * 电脑能显示"对方没开智连"，而不是傻等；开了智连 → start 自动收听、stop 只收回
     * 我们替它自动开的那条（用户手动点开的收听绝不碰），并回 started/already/stopped/kept。
     */
    private void handleExplicitListenRequest(String host, Diagnosis.PeerStats ps) {
        synchronized (lock) {
            String req = ps.listenReq == null ? "" : ps.listenReq.trim();
            long reqId = ps.listenReqId;
            if (req.isEmpty() || reqId <= 0) {
                return;
            }
            Long before = lastListenReqId.get(host);
            if (before != null && reqId <= before) {
                return;                               // 同一个号只处理一次
            }
            lastListenReqId.put(host, reqId);
            boolean smart = smartOnLocked(host);
            boolean listening = false;
            for (String id : listenIds) {
                if (host.equals(listenHosts.get(id))) {
                    listening = true;
                    break;
                }
            }
            boolean autoAdded = autoListenHosts.contains(host);
            String action;
            String reason = "";
            if (!smart) {
                action = "ignored";
                reason = "本机未开智连";
            } else if (isBroadcasting() && "start".equals(req)) {
                action = "ignored";
                reason = "广播模式不能和智连组合";
            } else if ("start".equals(req)) {
                if (listening) {
                    action = "already";
                } else {
                    // 直接按"自动收听"打开（键=节点 id，地址=host），和 handleWantListen 同一套。
                    Discovery.Peer p = peerByHost(host);
                    String id = (p != null) ? idOf(p) : host;
                    listenIds.add(id);
                    listenHosts.put(id, host);
                    listenPorts.put(id, (p != null && p.audioPort > 0)
                            ? p.audioPort : Proto.DEFAULT_AUDIO_PORT);
                    autoListenHosts.add(host);
                    ensureReceiver();
                    applyAllowedHosts();
                    action = "started";
                }
            } else if ("stop".equals(req)) {
                if (autoAdded) {
                    java.util.Iterator<String> it = listenIds.iterator();
                    while (it.hasNext()) {
                        String id = it.next();
                        if (host.equals(listenHosts.get(id))) {
                            it.remove();
                            listenHosts.remove(id);
                            listenPorts.remove(id);
                        }
                    }
                    autoListenHosts.remove(host);
                    applyAllowedHosts();
                    stopReceiverIfIdle();
                    action = "stopped";
                } else {
                    action = "kept";
                    reason = "用户手动收听，不自动收回";
                }
            } else {
                action = "ignored";
                reason = "未知请求";
            }
            listenAckFor.put(host, reqId + "|" + action + "|" + reason);
            Log.i(TAG, "电脑请求 " + req + "（#" + reqId + "）→ " + action
                    + (reason.isEmpty() ? "" : "（" + reason + "）"));
        }
    }

    private String nameOrHost(String host) {
        Discovery.Peer p = peerByHost(host);
        return (p != null) ? p.label() : host;
    }

    private Discovery.Peer peerByHost(String host) {
        for (Discovery.Peer p : peers()) {
            // ★ 2026-12-26：同一台设备可能有 USB/有线/Wi-Fi 多条地址；只要来源地址是它的
            // 任意一条已发现链路，就必须认出是同一台设备（域准入/点对点收听都靠这个）。
            if (p != null && p.hasHost(host)) {
                return p;
            }
        }
        // ★ 2026-12-26：跨网段中继成员的真实 host 也要能被认出（AudioRecv 按 originId
        //   还原成真实 host 后会拿它过域准入/每设备音量）。
        synchronized (lock) {
            long now = SystemClock.elapsedRealtime();
            for (Map.Entry<String, Discovery.Peer> e : relayedPeers.entrySet()) {
                Long until = relayedPeerUntil.get(e.getKey());
                if (until != null && now > until) {
                    continue;
                }
                Discovery.Peer p = e.getValue();
                if (p != null && p.hasHost(host)) {
                    return p;
                }
            }
        }
        return null;
    }

    /** 按节点 id 找这台设备（统计包里的 {@code node} → 发现列表里的同一台）。 */
    private Discovery.Peer peerByNode(String nodeId) {
        if (nodeId == null || nodeId.isEmpty()) {
            return null;
        }
        for (Discovery.Peer p : peers()) {
            if (p != null && nodeId.equals(p.nodeId)) {
                return p;
            }
        }
        return null;
    }

    /**
     * 把"一条消息里说的那台设备"落到发现层的地址上（2026-11-01）。
     *
     * <p>优先按 {@code node} 反查 {@code peer.host}；查不到（信标还没到 / 老对端没报 node）
     * 才退回消息来源地址。界面、收听名单、发送目标全都按 {@code peer.host} 记，
     * 所以统一到这一个键，音量条才会两端同步。
     */
    private String resolveHost(String nodeId, String fallback) {
        if (nodeId != null && !nodeId.isEmpty()) {
            Discovery.Peer p = peerByNode(nodeId);
            if (p != null && p.host != null && !p.host.isEmpty()) {
                return p.host;
            }
        }
        return fallback;
    }

    // ── 共享音量（一个增益，两端同一个值；谁后改以谁为准）──

    /** host → 我"送"它的增益（= 我→它那条链路的共享音量）。 */
    private final Map<String, Float> linkSendGain = new LinkedHashMap<String, Float>();
    /** host → 我"听"它的增益（= 它→我那条链路的共享音量）。 */
    private final Map<String, Float> linkRecvGain = new LinkedHashMap<String, Float>();
    /** 我最后一次修改"我送它的"的墙钟毫秒（发给对端用于判新旧）。 */
    private final Map<String, Long> linkSendGainTs = new LinkedHashMap<String, Long>();
    /** 我最后一次修改"我听它的"的墙钟毫秒（对端会采纳它当它的"送"）。 */
    private final Map<String, Long> linkRecvGainTs = new LinkedHashMap<String, Long>();
    /** 我最后一次修改的时刻（elapsedRealtime）。★ 两个方向必须分开，见字段注释。 */
    private final Map<String, Long> linkSendGainChangedAtMs = new LinkedHashMap<String, Long>();
    private final Map<String, Long> linkRecvGainChangedAtMs = new LinkedHashMap<String, Long>();

    /**
     * ★ 2026-11-08（用户方案）：电脑端下发的"静音档乘数策略"。
     *
     * <p>同一个号只处理一次（{@code silent_vol_policy_req} 单调递增）；电脑重启后号会从 1
     * 重新计，这时手机本地可能已经有一个别的选择 —— 用"策略不同也接受"兜底，保证电脑上的
     * 设置最终一定生效。旧电脑不发这两个键 ⇒ 这里什么都不做（手机本地选择保持不变）。
     */
    private void handleRemoteSilentPolicy(String host, Diagnosis.PeerStats ps) {
        String raw = ps.silentPolicy == null ? "" : ps.silentPolicy.trim().toLowerCase(java.util.Locale.US);
        if (!SendVolume.POLICY_INTERNAL.equals(raw) && !SendVolume.POLICY_LAST.equals(raw)) {
            return;              // 空 / 不认识：老电脑或别的包，保持本地选择
        }
        Long seenObj = silentPolicyReqSeen.get(host);
        long seen = seenObj == null ? 0L : seenObj;
        if (ps.silentPolicyReq > 0 && ps.silentPolicyReq <= seen) {
            return;              // 这个号已经处理过
        }
        silentPolicyReqSeen.put(host, ps.silentPolicyReq);
        if (!raw.equals(silentVolPolicy)) {
            setSilentVolPolicy(raw, true);
            Log.i(TAG, "电脑 " + host + " 切换静音档乘数策略 → " + raw
                    + "（" + SendVolume.policyText(raw) + "）");
        }
    }

    /**
     * 对端报来的增益：采纳"它送我的那条链路"的音量，作为我的"我听它的"。
     *
     * @param host      发现层的 peer.host（界面和发送目标用的键）
     * @param audioHost 这条统计包的来源地址（AudioRecv 按它记接收增益；通常和 host 相同，
     *                  电脑多网卡时会不同 —— 那时两边都要设，声音和滑杆才对得上）
     */
    private void handleRemoteGain(String host, Diagnosis.PeerStats ps, String audioHost) {
        if (!ps.hasGain()) {
            return;      // 老版本没有这个字段：什么都不做（混跑兼容）
        }
        float mine = linkRecvGain.containsKey(host) ? linkRecvGain.get(host) : 1f;
        Long localTsObj = linkRecvGainTs.get(host);
        long localTs = localTsObj == null ? 0L : localTsObj;
        long sinceRecvLocal = LinkPolicy.NEVER;
        Long recvAt = linkRecvGainChangedAtMs.get(host);
        if (recvAt != null) {
            sinceRecvLocal = SystemClock.elapsedRealtime() - recvAt;
        }
        long sinceSendLocal = LinkPolicy.NEVER;
        Long sendAt = linkSendGainChangedAtMs.get(host);
        if (sendAt != null) {
            sinceSendLocal = SystemClock.elapsedRealtime() - sendAt;
        }
        if (LinkPolicy.adoptRemoteGain(ps.gainTs, localTs, sinceRecvLocal, ps.gain, mine)) {
            applyRecvGain(host, ps.gain);
            if (audioHost != null && !audioHost.isEmpty() && !audioHost.equals(host)) {
                // 音频包来自另一个地址（多网卡/VPN）：接收端也要按那个键设一次，
                // 否则滑杆显示对了、真正播出来的声音还是旧音量。
                AudioRecv r = receiver;
                if (r != null) {
                    try {
                        r.setHostGain(audioHost, LinkPolicy.clampGain(ps.gain));
                    } catch (Throwable t) {
                        Log.w(TAG, "设置接收增益失败（音频来源地址）", t);
                    }
                }
                AudioRecv ch = channelReceiver;
                if (ch != null) {
                    try {
                        ch.setHostGain(audioHost, LinkPolicy.clampGain(ps.gain));
                    } catch (Throwable t) {
                        Log.w(TAG, "设置域接收增益失败（音频来源地址）", t);
                    }
                }
            }
            linkRecvGainTs.put(host, ps.gainTs);
            linkRecvGainChangedAtMs.put(host, SystemClock.elapsedRealtime());
            Log.i(TAG, "采纳对端报的共享音量：" + host + " → 我听它的 " + ps.gain);
        }
        // ★ 对端报的"我听它的"（gain_rx）= 它→我这条链路的另一个视角 = 我的"我送它的"
        if (ps.gainRx != Diagnosis.GAIN_UNSET) {
            float mySend = linkSendGain.containsKey(host) ? linkSendGain.get(host) : 1f;
            Long mySendTsObj = linkSendGainTs.get(host);
            long mySendTs = mySendTsObj == null ? 0L : mySendTsObj;
            if (LinkPolicy.adoptRemoteGain(ps.gainRxTs, mySendTs, sinceSendLocal, ps.gainRx, mySend)) {
                applySendGain(host, ps.gainRx);
                linkSendGainTs.put(host, ps.gainRxTs);
                linkSendGainChangedAtMs.put(host, SystemClock.elapsedRealtime());
                Log.i(TAG, "采纳对端报的共享音量：" + host + " → 我送它的 " + ps.gainRx);
            }
        }
    }

    /** 真正把"我听它的"落到接收端（+记住值）。 */
    private void applyRecvGain(String host, float g) {
        float v = LinkPolicy.clampGain(g);
        linkRecvGain.put(host, v);
        AudioRecv r = receiver;
        if (r != null) {
            try {
                r.setHostGain(host, v);
            } catch (Throwable t) {
                Log.w(TAG, "设置接收增益失败", t);
            }
        }
        // ★ 2.54.1：域收听走的是 channelReceiver（独立接收器），卡片音量必须同时落到它身上。
        AudioRecv ch = channelReceiver;
        if (ch != null) {
            try {
                ch.setHostGain(host, v);
            } catch (Throwable t) {
                Log.w(TAG, "设置域接收增益失败", t);
            }
        }
    }

    /** 真正把"我送它的"落到发送端（+记住值）。 */
    private void applySendGain(String host, float g) {
        float v = LinkPolicy.clampGain(g);
        linkSendGain.put(host, v);
        AudioSend s = sender;
        if (s != null) {
            try {
                s.setTargetGain(host, v);
            } catch (Throwable t) {
                Log.w(TAG, "设置发送增益失败", t);
            }
        }
    }

    /** 发送端新建/目标重新上线时，把用户（或对端同步过来）的增益补回去。 */
    private void restoreGains(AudioSend s) {
        if (s == null) {
            return;
        }
        for (Map.Entry<String, Float> e : linkSendGain.entrySet()) {
            try {
                s.setTargetGain(e.getKey(), e.getValue());
            } catch (Throwable ignored) {
                // 补不上就保持默认 1.00
            }
        }
    }

    /** 接收端重建时，把每台设备的「我听它的」补回去（和 restoreGains 对称）。 */
    private void restoreRecvGains(AudioRecv r) {
        if (r == null) {
            return;
        }
        try {
            for (Map.Entry<String, Float> e : new LinkedHashMap<String, Float>(linkRecvGain).entrySet()) {
                r.setHostGain(e.getKey(), e.getValue());
            }
        } catch (Throwable t) {
            Log.w(TAG, "恢复接收增益失败（继续用默认 1.00）", t);
        }
    }

    /** 某一台自己报告的状态；没有就是 null（界面据此显示"等它回话…"）。 */
    public Diagnosis.PeerStats peerStats(String host) {
        if (host == null) {
            return null;
        }
        synchronized (peerLock) {
            Diagnosis.PeerStats direct = peerStats.get(host);
            if (direct != null) {
                return direct;
            }
        }
        // ★ 2026-11-01：统计包可能比信标先到 —— 那时只能按来源 IP 存，而界面拿的是
        //   信标里的地址。用这台设备的 node id 再对一次，免得"明明在回话却显示等它回话"。
        //   （先取 node 再进 peerLock：peerByHost 会去读发现表，别把两把锁套在一起。）
        Discovery.Peer p = peerByHost(host);
        String node = (p != null) ? p.nodeId : "";
        if (node == null || node.isEmpty()) {
            return null;
        }
        synchronized (peerLock) {
            for (Diagnosis.PeerStats ps : peerStats.values()) {
                if (node.equals(ps.node)) {
                    return ps;
                }
            }
        }
        return null;
    }

    /** 所有对端报告的统计（按最近回话排序）。返回拷贝，界面线程随便遍历。 */
    public List<Diagnosis.PeerStats> peerStatsList() {
        synchronized (peerLock) {
            return new ArrayList<Diagnosis.PeerStats>(peerStats.values());
        }
    }

    /** 本机已经发出去了多少个统计包（诊断报告里用：为 0 说明统计交换根本没跑起来）。 */
    public long statsPacketsSent() {
        return statsSent;
    }

    /** 本应用还在已安装状态吗？（APK 文件消失是比 getPackageInfo 更硬的证据）。 */
    private boolean packageStillInstalled() {
        try {
            String apk = app.getPackageCodePath();
            if (apk != null && !apk.isEmpty() && !new File(apk).exists()) {
                return false;
            }
        } catch (Throwable ignored) {
            // 取不到路径就不能据此判负，继续看包名
        }
        try {
            app.getPackageManager().getPackageInfo(app.getPackageName(), 0);
            return true;
        } catch (android.content.pm.PackageManager.NameNotFoundException e) {
            return false;
        } catch (Throwable t) {
            return true;
        }
    }

    private void ensureStatsThread() {
        if (statsRunning) {
            return;
        }
        statsRunning = true;
        Thread t = new Thread(this::statsLoop, "am-stats-tx");
        t.setDaemon(true);
        statsThread = t;
        t.start();
    }

    private void stopStatsThread() {
        statsRunning = false;
        pokeStats();
        Thread t = statsThread;
        statsThread = null;
        if (t != null && t != Thread.currentThread()) {
            try {
                // 循环里每 100ms 看一眼开关，所以这里很快就能等到它退出，不用干等一轮 2 秒。
                t.join(600);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        }
    }

    /**
     * 本机刚动了音量 / 收发状态 → <b>立刻</b>补发一轮统计，不等那 2 秒一次的周期。
     *
     * <p>用户真机反馈（2026-10-16）：「两边的音量调同步太慢了，要反应很久」。
     * 统计包是唯一携带共享增益（{@code gain / gain_ts / gain_rx}）的消息，而它原来是固定的
     * 2 秒一轮 —— 拖完滑杆，对端最多要等 2 秒才看见新值（再叠上对端自己的处理周期）。
     * 这里只叫醒发送循环，包还是由它那一条线程发出去，界面线程不会为了一个包去等网络。
     */
    public void pokeStats() {
        statsPoke = true;
        synchronized (statsWake) {
            statsWake.notifyAll();
        }
    }

    /**
     * 统计包发送循环：每 2 秒给"和我有关系的每一台"单播一个 {@code T_STATS}。
     *
     * <p><b>为什么放在引擎这一层、而不是 AudioSend 里</b>：用户完全可能"只收听、不送声音"，
     * 那时候 AudioSend 根本不存在 —— 可恰恰是这种时候最需要告诉对方"我没在发"。
     * 否则对面看到的就是"连上了、数字在动、就是没声音"，还是只能靠猜。
     * 放在这里，统计和具体的音频收发解耦：只要和某台有收听/送声关系，就互报。
     *
     * <p><b>★ 发到哪条路（2026-10-15）</b>：对端信标里有 {@code ctl:1} → 走<b>发现层</b>
     * （{@link Discovery#sendControl}，那层的 socket 一直活着）；老版本对端 → 照旧发
     * <b>对方的音频端口</b>（信标里公布的 {@code audio_port}，由对方的 AudioRecv 收）。
     * 分流的理由见 {@link Discovery} 的类注释：控制消息挂在按需启停的音频接收器上，
     * 对端一停就永远收不到 —— 那就是"电脑送声音开着、手机的收听却不自动打开"的成因。
     */
    // ────────────────── ★ 2.72：手机端自动化（执行 + WiFi 环境触发）──────────────────

    /** 最近一次自动化执行的中文摘要（界面/诊断可读）。 */
    public String automationLastText() {
        return lastAutomationText == null ? "" : lastAutomationText;
    }

    public long automationLastAtMs() {
        return lastAutomationAtMs;
    }

    /** 立即执行一条规则（界面「运行」按钮用），返回中文结果。 */
    public String runAutomationRuleNow(Automation.Rule rule) {
        if (rule == null) {
            return "没有这条自动化";
        }
        List<String> fails = new ArrayList<String>();
        int done = 0;
        for (Automation.Step s : rule.steps) {
            String err = runAutomationStep(s);
            if (err == null || err.isEmpty()) {
                done++;
            } else {
                fails.add(Automation.describeStep(s) + "：" + err);
            }
        }
        String desc = Automation.describeRule(rule);
        String res;
        if (fails.isEmpty()) {
            res = "已执行「" + desc + "」（" + done + " 步）";
        } else {
            StringBuilder fb = new StringBuilder();
            for (String f : fails) {
                if (fb.length() > 0) {
                    fb.append("；");
                }
                fb.append(f);
            }
            res = "「" + desc + "」执行 " + done + " 步，失败 " + fails.size() + " 步：" + fb;
        }
        lastAutomationText = res;
        lastAutomationAtMs = System.currentTimeMillis();
        Log.i(TAG, "自动化：" + res);
        return res;
    }

    /** 按触发时机执行所有启用的规则；返回结果摘要（多条用「；」连接）。 */
    public String runAutomationRules(String trigger, String wifiSsid) {
        List<Automation.Rule> rules = Automation.load(app);
        if (rules == null || rules.isEmpty()) {
            return "";
        }
        String norm = Automation.normalizeTrigger(trigger);
        String ssid = wifiSsid == null ? "" : wifiSsid.trim();
        StringBuilder summary = new StringBuilder();
        for (Automation.Rule r : rules) {
            if (r == null || !r.enabled || !norm.equals(Automation.normalizeTrigger(r.trigger))) {
                continue;
            }
            boolean wifiTrig = Automation.TRIGGER_WIFI_CONNECTED.equals(norm)
                    || Automation.TRIGGER_WIFI_DISCONNECTED.equals(norm);
            if (wifiTrig && r.wifiSsid != null && !r.wifiSsid.trim().isEmpty()) {
                // 指定了 WiFi 名称：读不到 SSID 或对不上就不触发（避免误执行）。
                if (ssid.isEmpty() || !r.wifiSsid.trim().equalsIgnoreCase(ssid)) {
                    continue;
                }
            }
            String res = runAutomationRuleNow(r);
            if (summary.length() > 0) {
                summary.append("；");
            }
            summary.append(res);
        }
        return summary.toString();
    }

    private Discovery.Peer findAutomationPeer(Automation.Step step) {
        if (step == null) {
            return null;
        }
        String id = step.device == null ? "" : step.device.trim();
        String name = step.deviceName == null ? "" : step.deviceName.trim();
        for (Discovery.Peer p : peers()) {
            if (p == null) {
                continue;
            }
            if (!id.isEmpty() && (id.equals(p.nodeId) || id.equals(p.deviceId)
                    || id.equalsIgnoreCase(p.host == null ? "" : p.host))) {
                return p;
            }
            if (!name.isEmpty() && name.equalsIgnoreCase(p.label())) {
                return p;
            }
        }
        return null;
    }

    /** 执行一个自动化步骤；成功返回空串，失败返回原因。 */
    private String runAutomationStep(Automation.Step step) {
        if (step == null) {
            return "空步骤";
        }
        String op = step.op == null ? "" : step.op.trim();
        String mode = Automation.modeOfOp(op);
        if (Automation.MODE_P2P.equals(mode)) {
            Discovery.Peer peer = findAutomationPeer(step);
            if (peer == null) {
                String n = step.deviceName != null && !step.deviceName.isEmpty()
                        ? step.deviceName : (step.device == null ? "" : step.device);
                return "找不到设备「" + n + "」（不在线）";
            }
            if (Automation.OP_LISTEN_ON.equals(op)) {
                setListening(peer, true);
            } else if (Automation.OP_LISTEN_OFF.equals(op)) {
                setListening(peer, false);
            } else if (Automation.OP_SEND_ON.equals(op)) {
                setSending(peer, true);
            } else if (Automation.OP_SEND_OFF.equals(op)) {
                setSending(peer, false);
            } else if (Automation.OP_SMART_ON.equals(op)) {
                if (!isSmart(peer.host)) {
                    toggleSmart(peer.host);
                }
            } else if (Automation.OP_SMART_OFF.equals(op)) {
                if (isSmart(peer.host)) {
                    toggleSmart(peer.host);
                }
            }
            return "";
        }
        if (Automation.OP_BROADCAST_ON.equals(op)) {
            setBroadcasting(true);
        } else if (Automation.OP_BROADCAST_OFF.equals(op)) {
            setBroadcasting(false);
        } else if (Automation.OP_LISTEN_CAST_ON.equals(op)) {
            setChannelListen(true);
        } else if (Automation.OP_LISTEN_CAST_OFF.equals(op)) {
            setChannelListen(false);
        } else if (Automation.OP_ZONE_ON.equals(op)) {
            setZoneOn(true);
        } else if (Automation.OP_ZONE_OFF.equals(op)) {
            setZoneOn(false);
        } else if (Automation.OP_ZONE_SERVER_ON.equals(op)) {
            setZoneServer(true);
        } else if (Automation.OP_ZONE_SERVER_OFF.equals(op)) {
            setZoneServer(false);
        } else if (Automation.OP_ZONE_OUTPUT_ON.equals(op)) {
            if (!zoneInDomain()) {
                return "域未打开";
            }
            zoneSetRole(2);
        } else if (Automation.OP_ZONE_OUTPUT_OFF.equals(op)) {
            if (!zoneInDomain()) {
                return "域未打开";
            }
            zoneSetRole(1);
        } else if (Automation.OP_ZONE_REQUEST_JOIN.equals(op)) {
            // ★ 2.92（PC 2.54.33）：手机自动化的「加入私域」= 请求目标电脑的自动化邀请自己；
            //   私域只能被服务端邀请加入，手机不能自己硬加入。
            Discovery.Peer target = findAutomationPeer(step);
            if (target == null) {
                String dn = (step.deviceName == null ? "" : step.deviceName).trim();
                if (dn.isEmpty()) dn = (step.device == null ? "" : step.device).trim();
                return "找不到目标电脑「" + dn + "」（不在线）";
            }
            long req;
            synchronized (lock) {
                if (zoneServer) {
                    return "本机正在主持私域，不能再请求加入其它私域";
                }
                if (!zoneMaster.isEmpty()) {
                    zoneLeave();
                }
                if (!zoneOn || zoneState <= 0) {
                    setZoneOn(true);
                }
                if (!zoneOn || zoneState <= 0) {
                    return "打开域失败，无法请求加入私域";
                }
                req = nextZoneReqLocked();
            }
            JSONObject ask = new JSONObject();
            try {
                ask.put("t", "zone_join_request");
                ask.put("req", req);
            } catch (Exception e) {
                return "构造加入私域请求失败";
            }
            if (!sendZoneCtl(ask, target.nodeId, target.host)) {
                return "发送加入私域请求失败（目标电脑不在线？）";
            }
        } else if (Automation.OP_SOURCE_PLAYBACK.equals(op)) {
            applySourceState(SourcePolicy.SRC_PLAYBACK, "");
        } else if (Automation.OP_SOURCE_MIC.equals(op)) {
            applySourceState(SourcePolicy.SRC_MIC, "");
        } else {
            return "不支持的步骤";
        }
        return "";
    }

    /** 每 ~2 秒看一次 WiFi 连接状态：连接/断开/切换真正变化时触发对应规则（★ 2.94 修正判定与首轮行为）。 */
    private void checkWifiAutomation() {
        if (app == null) {
            return;
        }
        boolean connected = false;
        String ssid = "";
        String diag = "";
        try {
            android.net.ConnectivityManager cm = (android.net.ConnectivityManager)
                    app.getSystemService(Context.CONNECTIVITY_SERVICE);
            if (cm != null) {
                android.net.NetworkCapabilities wifiCaps = null;
                // ★ 2.94：不能只看默认网络 —— 目标 WiFi 无外网被系统切移动数据、开 VPN、
                //   或 USB 共享网络时 getActiveNetwork() 往往不是 WiFi，旧逻辑会误判“未连接”。
                try {
                    for (android.net.Network n : cm.getAllNetworks()) {
                        android.net.NetworkCapabilities caps = cm.getNetworkCapabilities(n);
                        if (caps != null && caps.hasTransport(
                                android.net.NetworkCapabilities.TRANSPORT_WIFI)) {
                            connected = true;
                            wifiCaps = caps;
                            break;
                        }
                    }
                } catch (Throwable ignored) {
                }
                if (!connected) {
                    android.net.Network n = cm.getActiveNetwork();
                    android.net.NetworkCapabilities caps = n != null
                            ? cm.getNetworkCapabilities(n) : null;
                    connected = caps != null && caps.hasTransport(
                            android.net.NetworkCapabilities.TRANSPORT_WIFI);
                    if (connected) {
                        wifiCaps = caps;
                    }
                }
                if (!connected) {
                    // 兜底：部分 ROM 的 getAllNetworks 不列出非默认 WiFi；WifiManager 仍能报出已连网络。
                    try {
                        android.net.wifi.WifiManager wm = (android.net.wifi.WifiManager)
                                app.getApplicationContext().getSystemService(Context.WIFI_SERVICE);
                        android.net.wifi.WifiInfo wi = wm != null ? wm.getConnectionInfo() : null;
                        if (wi != null && wi.getNetworkId() != -1) {
                            connected = true;
                        }
                    } catch (Throwable ignored) {
                    }
                }
                if (connected) {
                    String raw = null;
                    // Android 10+ 优先从这个 WiFi 网络的 capabilities 取 WifiInfo。
                    try {
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q && wifiCaps != null) {
                            android.net.TransportInfo ti = wifiCaps.getTransportInfo();
                            if (ti instanceof android.net.wifi.WifiInfo) {
                                raw = ((android.net.wifi.WifiInfo) ti).getSSID();
                            }
                        }
                    } catch (Throwable ignored) {
                    }
                    if (raw == null || raw.isEmpty()) {
                        try {
                            android.net.wifi.WifiManager wm = (android.net.wifi.WifiManager)
                                    app.getApplicationContext().getSystemService(Context.WIFI_SERVICE);
                            android.net.wifi.WifiInfo wi = wm != null ? wm.getConnectionInfo() : null;
                            raw = wi != null ? wi.getSSID() : null;
                        } catch (Throwable ignored) {
                        }
                    }
                    ssid = WifiAutomationTracker.cleanSsid(raw);
                }
            }
        } catch (Throwable t) {
            diag = "读取 WiFi 状态失败：" + t;
        }
        if (diag.isEmpty()) {
            if (!connected) {
                diag = "当前 WiFi：未连接";
            } else if (ssid.isEmpty()) {
                // 读不到 WiFi 名称时把原因说清楚（旧版静默把规则跳过，用户根本不知道发生了什么）。
                boolean locOk = false;
                try {
                    locOk = app.checkSelfPermission(android.Manifest.permission.ACCESS_FINE_LOCATION)
                            == android.content.pm.PackageManager.PERMISSION_GRANTED
                            || app.checkSelfPermission(android.Manifest.permission.ACCESS_COARSE_LOCATION)
                            == android.content.pm.PackageManager.PERMISSION_GRANTED;
                } catch (Throwable ignored) {
                }
                diag = locOk
                        ? "当前 WiFi：已连接，但读不到 WiFi 名称（请确认系统定位服务已开启）"
                        : "当前 WiFi：已连接，但缺少定位权限，读不到 WiFi 名称";
            } else {
                diag = "当前 WiFi：「" + ssid + "」";
            }
        }
        wifiAutomationDiag = diag;
        List<WifiAutomationTracker.Event> events = wifiAutomation.observe(connected, ssid);
        for (WifiAutomationTracker.Event ev : events) {
            fireWifiAutomation(ev.trigger, ev.ssid);
        }
    }

    /** ★ 2.94：导入/保存规则或位置权限变化后，按当前 WiFi 状态重新求值（对齐电脑端保存后立刻生效）。 */
    public void resetWifiAutomation() {
        wifiAutomation.reset();
        pokeStats();
    }

    /** 当前 WiFi 自动化诊断文案（自动化页/设置页显示）。 */
    public String wifiAutomationDiag() {
        String d = wifiAutomationDiag;
        return d == null ? "" : d;
    }

    /** 当前是否有启用中的 WiFi 触发规则（决定是否在界面提醒定位权限/定位服务）。 */
    public boolean wifiAutomationHasRules() {
        List<Automation.Rule> rules = Automation.load(app);
        if (rules == null) {
            return false;
        }
        for (Automation.Rule r : rules) {
            if (r == null || !r.enabled) {
                continue;
            }
            String t = Automation.normalizeTrigger(r.trigger);
            if (Automation.TRIGGER_WIFI_CONNECTED.equals(t)
                    || Automation.TRIGGER_WIFI_DISCONNECTED.equals(t)) {
                return true;
            }
        }
        return false;
    }

    /** 当前 WiFi 状态 + 最近一次自动化执行结果（给手机自动化页/设置页一行展示）。 */
    public String wifiAutomationStatusText() {
        StringBuilder sb = new StringBuilder();
        String d = wifiAutomationDiag();
        if (!d.isEmpty()) {
            sb.append(d);
        }
        String last = automationLastText();
        if (!last.isEmpty()) {
            if (sb.length() > 0) {
                sb.append("；");
            }
            sb.append("最近执行：").append(last);
        }
        return sb.toString();
    }

    /** 定位权限 + 系统定位开关是否就绪（只用于说明自动化为什么不能运行，绝不主动申请权限）。 */
    private boolean locationReadyForAutomation() {
        boolean perm;
        try {
            perm = app.checkSelfPermission(android.Manifest.permission.ACCESS_FINE_LOCATION)
                    == android.content.pm.PackageManager.PERMISSION_GRANTED
                    || app.checkSelfPermission(android.Manifest.permission.ACCESS_COARSE_LOCATION)
                    == android.content.pm.PackageManager.PERMISSION_GRANTED;
        } catch (Throwable t) {
            perm = false;
        }
        if (!perm) {
            return false;
        }
        try {
            android.location.LocationManager lm = (android.location.LocationManager)
                    app.getSystemService(Context.LOCATION_SERVICE);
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

    /** ★ 2.54.37：是否存在「指定 WiFi 名称」的启用规则且读不到名称（只在用到这类自动化时提醒）。 */
    public boolean wifiAutomationNeedsLocation() {
        if (locationReadyForAutomation()) {
            return false;
        }
        List<Automation.Rule> rules = Automation.load(app);
        if (rules == null) {
            return false;
        }
        for (Automation.Rule r : rules) {
            if (r == null || !r.enabled) {
                continue;
            }
            String t = Automation.normalizeTrigger(r.trigger);
            boolean wifi = Automation.TRIGGER_WIFI_CONNECTED.equals(t)
                    || Automation.TRIGGER_WIFI_DISCONNECTED.equals(t);
            if (wifi && r.wifiSsid != null && !r.wifiSsid.trim().isEmpty()) {
                return true;
            }
        }
        return false;
    }

    /** ★ 2.54.37：这条手机自动化当前无法运行 / 无法自动触发的原因；空串 = 未发现阻碍。 */
    public String automationRuleBlocker(Automation.Rule rule) {
        if (rule == null) {
            return "规则为空";
        }
        List<String> blocks = new ArrayList<String>();
        if (!rule.enabled) {
            blocks.add("已停用：不会自动触发（点「运行」仍可手动执行）");
        }
        if (rule.steps == null || rule.steps.isEmpty()) {
            blocks.add("没有可执行步骤，无法运行");
        }
        String trig = Automation.normalizeTrigger(rule.trigger);
        boolean wifiTrig = Automation.TRIGGER_WIFI_CONNECTED.equals(trig)
                || Automation.TRIGGER_WIFI_DISCONNECTED.equals(trig);
        String ssidRule = rule.wifiSsid == null ? "" : rule.wifiSsid.trim();
        if (wifiTrig && !ssidRule.isEmpty() && !locationReadyForAutomation()) {
            blocks.add("无法自动触发：缺少定位权限或系统「位置信息」未开启，读不到当前 WiFi 名称，"
                    + "无法匹配指定 WiFi「" + ssidRule + "」（到顶部「权限」页授权定位）");
        }
        int curSrc = sourceKind();
        boolean needMicPerm = false;
        boolean needPlayback = false;
        boolean zoneOpen = zoneInDomain();
        boolean zoneOpenedInRule = false;
        for (Automation.Step s : rule.steps) {
            if (s == null) {
                continue;
            }
            String op = s.op == null ? "" : s.op.trim();
            if (Automation.OP_SOURCE_MIC.equals(op)) {
                curSrc = AudioSend.SRC_MIC;
                needMicPerm = true;
            } else if (Automation.OP_SOURCE_PLAYBACK.equals(op)) {
                curSrc = AudioSend.SRC_PLAYBACK;
                needPlayback = true;
            }
            if (Automation.OP_ZONE_ON.equals(op)) {
                zoneOpenedInRule = true;
            }
            if (Automation.OP_SEND_ON.equals(op) || Automation.OP_BROADCAST_ON.equals(op)
                    || Automation.OP_ZONE_ON.equals(op) || Automation.OP_ZONE_SERVER_ON.equals(op)) {
                if (curSrc == AudioSend.SRC_MIC) {
                    needMicPerm = true;
                } else {
                    needPlayback = true;
                }
            }
            if (Automation.OP_ZONE_OUTPUT_ON.equals(op) || Automation.OP_ZONE_OUTPUT_OFF.equals(op)) {
                if (!zoneOpen && !zoneOpenedInRule) {
                    blocks.add("步骤「" + Automation.describeStep(s)
                            + "」需要先打开域（在规则里先加「打开域」或先手动打开域）");
                }
            }
            if (Automation.OP_ZONE_REQUEST_JOIN.equals(op) && zoneServer) {
                blocks.add("无法请求加入私域：本机正在主持私域");
            }
            if (Automation.needsDevice(op) && findAutomationPeer(s) == null) {
                String dn = s.deviceName == null ? "" : s.deviceName.trim();
                if (dn.isEmpty()) {
                    dn = s.device == null ? "" : s.device.trim();
                }
                blocks.add("步骤「" + Automation.describeStep(s) + "」找不到设备「"
                        + (dn.isEmpty() ? "未指定" : dn) + "」（不在线）");
            }
        }
        boolean recOk = false;
        try {
            recOk = app.checkSelfPermission(android.Manifest.permission.RECORD_AUDIO)
                    == android.content.pm.PackageManager.PERMISSION_GRANTED;
        } catch (Throwable ignored) {
        }
        if (needMicPerm && !recOk) {
            blocks.add("无法采集麦克风：缺少录音权限（到顶部「权限」页授权麦克风/录音）");
        }
        if (needPlayback) {
            if (!recOk) {
                blocks.add("无法采集本机声音：缺少录音权限（到顶部「权限」页授权麦克风/录音）");
            }
            boolean canCap = hasProjection();
            if (!canCap) {
                try {
                    canCap = ElevatedAdb.canUseElevatedForRoute(app);
                } catch (Throwable ignored) {
                }
            }
            if (!canCap) {
                blocks.add("无法采集本机声音：未授权「共享屏幕读取」且未配对可用无线调试（到顶部「权限」页处理）");
            }
        }
        StringBuilder sb = new StringBuilder();
        for (String b : blocks) {
            if (b == null || b.isEmpty() || sb.indexOf(b) >= 0) {
                continue;
            }
            if (sb.length() > 0) {
                sb.append("；");
            }
            sb.append(b);
        }
        return sb.toString();
    }

    private void fireWifiAutomation(final String trigger, final String ssid) {
        if (app == null) {
            return;
        }
        final List<Automation.Rule> rules = Automation.load(app);
        boolean any = false;
        for (Automation.Rule r : rules) {
            if (r != null && r.enabled && trigger.equals(Automation.normalizeTrigger(r.trigger))) {
                any = true;
                break;
            }
        }
        if (!any) {
            return;
        }
        mainHandler.post(new Runnable() {
            @Override
            public void run() {
                // 放到主线程：涉及域/接收器/发送器的启停，和界面操作同一条线程最稳。
                runAutomationRules(trigger, ssid);
                pokeStats();
            }
        });
    }

    private void statsLoop() {
        DatagramSocket s;
        try {
            s = new DatagramSocket();
            s.setSendBufferSize(16 * 1024);
        } catch (Throwable t) {
            // 统计发不出去不影响音频，只是用户少了"对方视角"这一半信息。
            statsLastError = "统计 socket 打不开：" + t;
            Log.w(TAG, statsLastError, t);
            statsRunning = false;
            return;
        }
        try {
            while (statsRunning) {
                // ★ 2026-11-02（第二道保险）：卸载时前台服务可能已被系统停掉，
                //   但进程还活着；服务里的 installWatch 就一起没了。引擎自己的常驻线程
                //   每 2 秒再看一眼"包/ apk 还在不在"，不在了立刻 stop() 释放投屏授权。
                if (app != null && !packageStillInstalled()) {
                    Log.w(TAG, "引擎检测到本应用已被卸载，停止并释放投屏授权");
                    stop();
                    return;
                }
                try {
                    sendStatsRound(s);
                } catch (Throwable t) {
                    // 对端还没起来/刚走，send 报错很正常，绝不能因此退出循环。
                    statsLastError = "发统计失败：" + t;
                    Log.w(TAG, statsLastError);
                }
                // 拆成 100ms 小步睡：stop() 时能立刻醒来，不用等满 2 秒；
                // 谁刚动了音量（pokeStats）也能立刻醒来，不必把新值压到下一轮 2 秒。
                for (int i = 0; i < STATS_INTERVAL_MS / 100 && statsRunning && !statsPoke; i++) {
                    // ★ 2026-11-20：静音档音量跟随必须在后台也跑（界面 onPause 后 tick 会停）。
                    silentVolumeTick();
                    // ★ 2.72：每 ~2 秒顺手看一次 WiFi 连接状态（环境自动化触发）。
                    if (i == 0) {
                        try {
                            checkWifiAutomation();
                        } catch (Throwable ignored) {
                        }
                        // ★ 2026-12-26：发现层随时可能补上同一台设备的第二条链路地址（USB↔Wi-Fi），
                        // 后台每 ~2 秒同步一次点对点收听白名单，不依赖界面刷新。
                        try {
                            synchronized (lock) {
                                pruneRelayedLocked(SystemClock.elapsedRealtime());
                                refreshOriginHostsLocked();
                            }
                        } catch (Throwable ignored) {
                        }
                        try {
                            applyAllowedHosts();
                        } catch (Throwable ignored) {
                        }
                        // ★ 2.72：主题也周期跟随一次（不依赖发现回调是否因 dirty 没触发）——
                        //   对端改了主题但没置 dirty/回调延迟时，手机按键颜色仍能跟上电脑。
                        try {
                            mainHandler.post(new Runnable() {
                                @Override
                                public void run() {
                                    try {
                                        applyFollowedTheme();
                                    } catch (Throwable ignored) {
                                    }
                                }
                            });
                        } catch (Throwable ignored) {
                        }
                    }
                    synchronized (statsWake) {
                        try {
                            statsWake.wait(100);
                        } catch (InterruptedException ignored) {
                            break;
                        }
                    }
                }
                statsPoke = false;
            }
        } finally {
            try {
                s.close();
            } catch (Throwable ignored) {
            }
        }
    }

    /** 发一轮统计：给每台"有关系的设备"各发一个（内容按方向区分）。 */
    /** ★ 2026-11-04（A）：本机对这台设备的 listen_req 回执，拼成 JSON 片段；没有则空串。 */
    private String listenAckJson(String host) {
        String v;
        synchronized (lock) {
            v = listenAckFor.get(host);
        }
        if (v == null || v.isEmpty()) {
            return "";
        }
        String[] parts = v.split("\\|", 3);
        if (parts.length < 2) {
            return "";
        }
        String reason = parts.length >= 3 ? parts[2] : "";
        // 回执内容是我们自己写死的短词/短句（没有引号、反斜杠），可以安全内联。
        return ",\"listen_ack_id\":" + parts[0]
                + ",\"listen_ack_action\":\"" + parts[1] + "\""
                + ",\"listen_ack_reason\":\"" + reason + "\"";
    }

    private void sendStatsRound(DatagramSocket s) {
        // ★ 每轮先看一眼"对端是不是已经彻底没消息了"（关程序/离开局域网时没人来说
        //   want_listen=false，只能靠这条兜底）—— 必须在下面那个 targets.isEmpty() 提前返回
        //   之前跑，否则"什么都没在发生"的那一轮正好把该收的收听留下了。
        revokeStaleAutoListens();
        try {
            zoneTick();
        } catch (Throwable t) {
            Log.w(TAG, "私域维护失败（已忽略）", t);
        }
        AudioSend snd;
        Map<String, Integer> targets = new LinkedHashMap<String, Integer>();
        synchronized (lock) {
            // 我收听的那些：告诉它们"我收了你多少、我有没有在发"。
            for (Map.Entry<String, String> e : listenHosts.entrySet()) {
                String host = e.getValue();
                if (host == null || host.isEmpty()) {
                    continue;
                }
                Integer port = listenPorts.get(e.getKey());
                targets.put(host, (port != null && port > 0) ? port : Proto.DEFAULT_AUDIO_PORT);
            }
            // ★ 我正在送声音的每一台：逐台告诉它"我发给你多少、我又收了你多少"。
            //   （原来是单目标，只报一台；现在广播/多目标时每台都要收到自己那一份回话。）
            snd = sender;
            if (snd != null) {
                for (SendFanout.TargetStats ts : snd.targetStats()) {
                    if (ts.host != null && !ts.host.isEmpty()) {
                        targets.put(ts.host, ts.port > 0 ? ts.port : Proto.DEFAULT_AUDIO_PORT);
                    }
                }
            }
            // ★ ④ 只是"请电脑去连我的蓝牙"的那些，也必须进名单。
            //   2026-10-15 用户真机：手机点了「走蓝牙（电脑去连）」，电脑毫无反应 ——
            //   因为这种时候我既没在收听、也没在发送，targets 是空的，下面那句
            //   `if (targets.isEmpty() && !channelListen) return;` 直接把整轮跳过，
            //   want_bt **一个包都发不出去**（等于死代码）。
            //   记在 btWantPorts 里的就是"我还要请它连蓝牙"的设备，直到用户改选 WiFi。
            targets.putAll(btWantPorts);
            // ★ 2026-12-19：本机对这台设备开了智连 → 也进收件人，把 smart_link 报给它
            //   （没有路由/没在收发时也要让对方知道，才能相互镜像）。
            for (Discovery.Peer p : peers()) {
                if (p == null || p.host == null || p.host.isEmpty()) {
                    continue;
                }
                if (!smartOnLocked(p.host)) {
                    continue;
                }
                targets.put(p.host, p.audioPort > 0 ? p.audioPort : Proto.DEFAULT_AUDIO_PORT);
            }
            // ★ ④ 「我刚停了」也要送达：停掉的那一台再报 30 秒（want_listen 已经是 false），
            //   否则电脑那边永远收不到"你停了"，它替自动打开的那条收听就一直开着。
            long nowMs = SystemClock.elapsedRealtime();
            for (String host : lastStatsHosts) {
                if (!targets.containsKey(host) && !statsGracePorts.containsKey(host)) {
                    statsGracePorts.put(host, portForHost(host));
                    statsGraceUntil.put(host, nowMs + STATS_STOP_GRACE_MS);
                }
            }
            java.util.Iterator<Map.Entry<String, Integer>> it =
                    statsGracePorts.entrySet().iterator();
            while (it.hasNext()) {
                Map.Entry<String, Integer> e = it.next();
                Long until = statsGraceUntil.get(e.getKey());
                if (until == null || until <= nowMs) {
                    it.remove();
                    statsGraceUntil.remove(e.getKey());
                    continue;
                }
                targets.put(e.getKey(), e.getValue());
            }
            lastStatsHosts.clear();
            lastStatsHosts.addAll(targets.keySet());
        }
        // ★ 听广播时，把"我正在收的每一路"也告诉对方：对面才知道它广播的东西到没到我这儿。
        //   （否则用户只能看到"手机没声音"，而电脑那边毫无反馈。）
        if (channelListen) {
            AudioRecv.Stats st0 = recvStats();
            if (st0 != null && st0.streams != null) {
                for (AudioRecv.StreamStats ss : st0.streams) {
                    if (ss.host == null || ss.host.isEmpty() || targets.containsKey(ss.host)) {
                        continue;
                    }
                    targets.put(ss.host, portForHost(ss.host));
                }
            }
        }
        if (targets.isEmpty() && !channelListen) {
            expirePeerStats();
            return;
        }

        // ★ 每台各自算"我有没有在发给你、发了多少"：广播时每台都是"在发"，各报各的包数。
        boolean sendingNow = snd != null && snd.isRunning();
        Map<String, SendFanout.TargetStats> perTarget = new LinkedHashMap<String, SendFanout.TargetStats>();
        if (snd != null) {
            for (SendFanout.TargetStats ts : snd.targetStats()) {
                perTarget.put(ts.host, ts);
            }
        }
        AudioRecv.Stats st = recvStats();
        int streams = (st == null) ? 0 : st.streamCount;

        for (Map.Entry<String, Integer> t : targets.entrySet()) {
            String host = t.getKey();
            if (host == null || host.isEmpty()) {
                continue;
            }
            int port = (t.getValue() == null || t.getValue() <= 0)
                    ? Proto.DEFAULT_AUDIO_PORT : t.getValue();
            // 只对"我正在送的那些"报已发包数；对别的设备要如实说"我没在发给你"，
            // 否则对面会以为那些包是发给它的（负载里的 target 字段就是干这个的）。
            SendFanout.TargetStats ts = perTarget.get(host);
            boolean iSendToIt = sendingNow && ts != null;
            long mySent = (ts == null) ? 0 : ts.packetsSent;
            long myBytes = (ts == null) ? 0 : ts.bytesSent;
            // ★ 2026-10-16 用户澄清的语义：广播是**一条独立线路** ——
            //   "我在广播"这件事不再被写成"我在针对性送给你、请你自动打开收听"。
            //   所以 want_listen 只对**用户单独勾过的那几台**为真（点对点路由）；
            //   广播覆盖的那些照旧如实报 sending/sent（对端能看到有声音在来），
            //   但绝不替对端把收听打开 —— 要不要听由**对端自己那台**的「听」决定
            //   （用户原话：「广播是设备只有开关本机"听""送"的权利的」）。
            Discovery.Peer dp = peerByHost(host);
            boolean targeted = dp != null && sendIds.contains(idOf(dp));
            // 这条链路的收包数单独取：对方最想知道的就是"我发出去的它到底收到多少"。
            long recv = 0;
            long lost = 0;
            int buf = 0;
            if (st != null && st.streams != null) {
                for (AudioRecv.StreamStats ss : st.streams) {
                    if (host.equals(ss.host)) {
                        recv = ss.received;
                        lost = ss.lost;
                        buf = ss.bufferedMs;
                        break;
                    }
                }
            }
            Discovery dForId = discovery;
            String myNodeId = (dForId != null) ? dForId.nodeId() : "";
            byte[] rawPayload = Diagnosis.json(myNodeId, nodeName(),
                    iSendToIt ? mySent : 0, iSendToIt ? myBytes : 0, iSendToIt,
                    recv, lost, buf, streams, host,
                    // ★ ① 请求对端自动收听：**只有用户单独点了「送声音」的那几台**才请求
                    //   （广播这条独立线路不请求 —— 见上面 targeted 的说明）
                    iSendToIt && targeted,
                    // ★ ① 我→它这条链路的共享音量（我这边的"我送它的"）
                    gainOf(linkSendGain, host), tsOf(linkSendGainTs, host),
                    // ★ ① 它→我这条链路的共享音量（我这边的"我听它的"）
                    gainOf(linkRecvGain, host), tsOf(linkRecvGainTs, host),
                    // ★ ④ 我在这台上选了「走蓝牙」→ 请**电脑**去连我的蓝牙（幂等）
                    btWantTo(host),
                    // ★ 2026-11-03 Q3：我的媒体/App 音量 → 电脑端按这条路由衰减
                    mediaVolumeRatio(),
                    // ★ 2026-11-04（Q3）：显式声明档位（0/1/2）与"这是广播线路吗"。
                    //   电脑端准入只认这两个键，不再从 want_listen 推断。
                    sendMode(), broadcastOn,
                    // ★ 2026-11-08：音量乘数由档位决定 —— 上报档位/策略，电脑端据此恒不叠乘。
                    volumeSource(), volumeSource(), silentVolPolicy(),
                    // ★ 2026-12-19：本机是否对这台设备开了「智连」（点对点相互智连）。
                    smartOnLocked(host));
            // ★ 2026-11-04（A）：把对"请开始/停止接收"的回执拼进统计 JSON。
            // ★ 2026-11-06（第 2 条取证）：同时把采集层的增益乘数/前后电平拼进去。
            //   两者都只含数字和固定 ASCII，不含引号，老电脑忽略多余键。
            byte[] payload = rawPayload;
            AudioSend diagSender = sender;
            String extra = listenAckJson(host) + (diagSender != null ? diagSender.diagJson() : "");
            if (!extra.isEmpty()) {
                String text = new String(rawPayload, StandardCharsets.UTF_8);
                payload = (text.substring(0, text.length() - 1) + extra + "}")
                        .getBytes(StandardCharsets.UTF_8);
            }
            // ★ 2026-10-15：对端信标里有 ctl:1 → 这条统计/请求改发**发现端口**。
            //   那一层每 2 秒一发一收、一直活着，所以对端（手机）即使没在收听、接收器停着，
            //   也照样收得到"我在把声音送给你，请自动打开收听" —— 这就是 ⑤ 的正解。
            //   老版本对端没有这个键：落到下面照旧发音频端口，一个字都不少（新旧混跑不打哑）。
            //   （dp 就是上面为了算 targeted 已经查过的那一台，别查第二遍。）
            if (dp != null && dp.ctl && discovery != null) {
                int dport = (dp.discPort > 0) ? dp.discPort : Proto.DEFAULT_DISCOVERY_PORT;
                try {
                    if (discovery.sendControl(new String(payload, StandardCharsets.UTF_8),
                            host, dport)) {
                        statsSent++;
                        continue;
                    }
                } catch (Throwable e) {
                    // 发不出去（对端刚走 / Wi-Fi 抖动）：绝不能静默丢掉 —— 落到音频端口再发一份。
                    statsLastError = "控制消息发不到 " + host + ":" + dport + "：" + e;
                    Log.w(TAG, statsLastError);
                }
            }
            Proto.Pkt pkt = new Proto.Pkt(Proto.T_STATS);
            pkt.ssrc = statsSsrc;                                  // 固定一个，对端日志里好认
            pkt.tsNs = System.currentTimeMillis() * 1_000_000L;
            pkt.payload = payload;
            byte[] raw = Proto.encode(pkt);
            try {
                s.send(new DatagramPacket(raw, raw.length, InetAddress.getByName(host), port));
                statsSent++;
            } catch (Throwable e) {
                statsLastError = "统计包发不到 " + host + ":" + port + "：" + e;
                Log.w(TAG, statsLastError);
            }
        }
        expirePeerStats();
    }

    /**
     * ★ 把"对端已经彻底没消息"的那些【自动打开的收听】收回来（见 AUTO_LISTEN_STALE_MS）。
     *
     * <p>跑在统计线程上（每 2 秒一轮）—— 必须是常驻线程：界面关掉时也要收，
     * 否则用户回到界面看到的就是一条挂着的收听。
     */
    private void revokeStaleAutoListens() {
        java.util.List<String> hosts;
        synchronized (lock) {
            if (autoListenHosts.isEmpty()) {
                return;
            }
            hosts = new ArrayList<String>(autoListenHosts);
        }
        // 先只读快照对端统计（peerLock），再去动收听名单（lock）—— 两把锁不嵌套，避免出现
        // "收包线程等界面线程、界面线程等收包线程"那种谁都不动的局面。
        long now = SystemClock.elapsedRealtime();
        java.util.List<String> stale = new ArrayList<String>();
        // ★ 2026-11-04（A3）：双判据，和电脑端逐字对齐 ——「没声音」不挂断，
        //   音频包静默 **且** 对端统计（发现层心跳）也消失，两个都超过 4 秒才收回。
        //   静音音频仍然有包 ⇒ 音频 age 很小 ⇒ 永远不会被误挂。
        java.util.Map<String, Long> audioAge = new java.util.HashMap<String, Long>();
        AudioRecv r = receiver;
        AudioRecv.Stats rst = (r == null) ? null : r.stats();
        if (rst != null && rst.streams != null) {
            for (AudioRecv.StreamStats ss : rst.streams) {
                if (ss == null || ss.host == null) {
                    continue;
                }
                Long old = audioAge.get(ss.host);
                if (old == null || ss.ageMs < old) {
                    audioAge.put(ss.host, ss.ageMs);
                }
            }
        }
        synchronized (peerLock) {
            for (String host : hosts) {
                Diagnosis.PeerStats ps = peerStats.get(host);
                long age = (ps == null) ? Long.MAX_VALUE : (now - ps.receivedAtMs);
                Long a = audioAge.get(host);
                long audio = (a == null) ? Long.MAX_VALUE : a;
                if (age > AUTO_LISTEN_HANG_MS && audio > AUTO_LISTEN_HANG_MS) {
                    stale.add(host);
                    Log.i(TAG, "自动收听收回判据：心跳 " + age + "ms / 音频静默 " + audio + "ms");
                }
            }
        }
        if (stale.isEmpty()) {
            return;
        }
        synchronized (lock) {
            for (String host : stale) {
                if (!autoListenHosts.remove(host)) {
                    continue;
                }
                java.util.Iterator<String> ids = listenIds.iterator();
                while (ids.hasNext()) {
                    String id = ids.next();
                    if (host.equals(listenHosts.get(id))) {
                        ids.remove();
                        listenHosts.remove(id);
                        listenPorts.remove(id);
                    }
                }
                Log.i(TAG, "对端已经没消息了，已收回自动打开的收听：" + nameOrHost(host));
            }
            applyAllowedHosts();
            stopReceiverIfIdle();
        }
    }

    /** 过期的对端统计定期清掉：界面会显示"没在回话"，没必要一直占着内存。 */
    private void expirePeerStats() {
        long now = SystemClock.elapsedRealtime();
        synchronized (peerLock) {
            java.util.Iterator<Map.Entry<String, Diagnosis.PeerStats>> it =
                    peerStats.entrySet().iterator();
            while (it.hasNext()) {
                Diagnosis.PeerStats ps = it.next().getValue();
                if (ps == null || now - ps.receivedAtMs > PEER_STATS_KEEP_MS) {
                    it.remove();
                }
            }
        }
    }

    private static void sleepQuiet(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    // ────────────────────────────── 电平 ──────────────────────────────

    /** 送声音的实时电平 0~1（AudioSend 已经归一化过）。 */
    public float sendPeak() {
        AudioSend s = sender;
        if (s == null) {
            return 0f;
        }
        try {
            return clamp01(s.peak());
        } catch (Throwable t) {
            return 0f;
        }
    }

    /** 收听的混音总电平 0~1。 */
    public float recvPeak() {
        AudioRecv r = receiver;
        if (r == null) {
            return 0f;
        }
        try {
            return clamp01(r.peak());
        } catch (Throwable t) {
            return 0f;
        }
    }

    /** 某一台正在发来的声音的电平 0~1（这一行自己的电平条）。 */
    public float recvPeakFor(String host) {
        if (host == null || host.isEmpty()) {
            return 0f;
        }
        AudioRecv.Stats st = recvStats();
        if (st == null || st.streams == null) {
            return 0f;
        }
        for (AudioRecv.StreamStats ss : st.streams) {
            if (host.equals(ss.host)) {
                return clamp01(ss.peak);
            }
        }
        return 0f;   // 这台还没在发（点了收听但对方没点送声音）
    }

    /**
     * 这一路的「信号质量」0~100；没有可测的链路返回 {@code -1}（界面据此写"不可测"）。
     *
     * <p>★ 2026-10-16 用户（图6）：「电脑手机现在都只有"送""收"两个条，现在定义为音量
     * 显示条。并添加一个信号质量条。」—— 分值只用<b>实测计数器</b>算：丢包比例越小分越高，
     * 缓冲越深（说明这一路一直在补迟到/重排的包）再扣一点。
     *
     * <p>为什么没有依据时返回 -1 而不是 0：0 分看起来像"链路很差"，而"根本没测到"和
     * "链路很差"是两件事。界面按 -1 写"不可测"，绝不编一个分数。
     */
    public int peerQualityFor(String host) {
        if (host == null || host.isEmpty()) {
            return -1;
        }
        AudioRecv.Stats st = recvStats();
        // ★ 2026-11-02（2.6）：接收器没跑（没点「收听」/「听广播」）时 recvStats() 返回 null，
        //   旧代码在这里直接 return -1 → 卡片永远写「还没收到它的心跳」，
        //   哪怕对方的信标每 2 秒都在、设备在线。这就是用户说的"反馈不真实"。
        //   现在：没有音频统计就往下走心跳那条兜底（信标新鲜 = 链路正常）。
        if (st != null && st.streams != null) {
            for (AudioRecv.StreamStats ss : st.streams) {
                if (!host.equals(ss.host)) {
                    continue;
                }
                // 算式放在 LinkPolicy 里：那样 PolicyProbe 那道零桩门禁能直接把它测了，
                // 不用起 Android 运行时（这条判据是纯计算，没有理由藏在 Engine 里）。
                return LinkPolicy.qualityScore(ss.received, ss.lost, ss.bufferedMs);
            }
        }
        // ★ 2026-10-16 用户（图1）：「虽然二者没有收发声音，但是设备间信号应当存在」——
        //   没有音频流的时候**不能写"没有依据"**：链路本身一直在（互相看得见信标）。
        //   手机端不回 PING/PONG，所以这条路是唯一的兜底 —— 用心跳新鲜度给分。
        Discovery.Peer peer = peerByHost(host);
        if (peer != null && peer.online()) {
            return LinkPolicy.heartbeatScore(peer.ageMs());
        }
        return -1;
    }

    private static float clamp01(float v) {
        if (Float.isNaN(v) || v <= 0f) {
            return 0f;
        }
        return v > 1f ? 1f : v;
    }

    /**
     * ★ 2.102：给后台悬浮窗用的链路快照（每项 = 一个小球）。
     * 颜色：0 空心灰（未测到/无反馈）；1 绿；2 黄；3 红。
     * <ul>
     *   <li>域（公域/私域）：每个允许的域成员一项（每台链路不同，不能共用一个颜色）；</li>
     *   <li>只听广播：每个正在收的广播源一项；没有源时灰球“听”；</li>
     *   <li>广播我的声音：无逐听众反馈，灰球“播”；</li>
     *   <li>点对点：只放当前活动设备（我收听或我送声的）；</li>
     *   <li>有音频收包用丢包/缓冲分；只有对端统计时用对端确认分；否则用心跳分；</li>
     *   <li>离线活动设备红色。</li>
     * </ul>
     */
    public static final class OverlayItem {
        public final String key;
        public final String label;
        public final int color;

        public OverlayItem(String key, String label, int color) {
            this.key = key;
            this.label = label == null ? "" : label;
            this.color = color;
        }
    }

    private static int overlayColorOfScore(int q) {
        if (q < 0) {
            return 0;
        }
        if (q >= 75) {
            return 1;
        }
        if (q >= 40) {
            return 2;
        }
        return 3;
    }

    private int overlayColorForPeer(Discovery.Peer p) {
        if (p == null) {
            return 0;
        }
        if (!p.online()) {
            return 3;   // 活动链路里的设备掉线：红
        }
        return overlayColorForHost(p.host);
    }

    private int overlayColorForHost(String host) {
        if (host == null || host.isEmpty()) {
            return 0;
        }
        // 1) 本机正在收它的声音：真实接收统计（丢包 + 缓冲）
        try {
            if (recvReceivingFrom(host)) {
                AudioRecv.Stats st = recvStats();
                if (st != null && st.streams != null) {
                    for (AudioRecv.StreamStats ss : st.streams) {
                        if (ss != null && host.equals(ss.host)) {
                            int q = LinkPolicy.qualityScore(ss.received, ss.lost, ss.bufferedMs);
                            if (q >= 0) {
                                return overlayColorOfScore(q);
                            }
                        }
                    }
                }
            }
        } catch (Throwable ignored) {
        }
        // 2) 对端统计确认收到我的包（送声方向）：有采样才算
        try {
            Diagnosis.PeerStats ps = peerStats(host);
            if (ps != null && ps.recv > 0 && ps.fresh(SystemClock.elapsedRealtime())) {
                int q = LinkPolicy.qualityScore(ps.recv, ps.lost, ps.bufMs);
                if (q >= 0) {
                    return overlayColorOfScore(q);
                }
            }
        } catch (Throwable ignored) {
        }
        // 3) 在线心跳（没有音频/对端统计时的兜底，与卡片信号口径一致）
        int q = peerQualityFor(host);
        if (q >= 0) {
            return overlayColorOfScore(q);
        }
        return 0;       // 未测到/无反馈：空心灰，绝不把 0 分当成链路差
    }

    public List<OverlayItem> overlayItems() {
        List<OverlayItem> out = new ArrayList<OverlayItem>();
        if (zoneInDomain()) {
            List<Discovery.Peer> list = peers();
            synchronized (lock) {
                for (Discovery.Peer p : list) {
                    if (p == null || !zonePeerAllowed(p)) {
                        continue;
                    }
                    out.add(new OverlayItem("z:" + p.nodeId, p.label(), overlayColorForPeer(p)));
                }
            }
            return out;
        }
        // 只听广播：显示当前正在收的广播源；无源用灰球“听”占位
        if (isChannelListening()) {
            boolean added = false;
            try {
                AudioRecv.Stats st = recvStats();
                if (st != null && st.streams != null) {
                    for (AudioRecv.StreamStats ss : st.streams) {
                        if (ss == null || ss.host == null || ss.host.isEmpty()) {
                            continue;
                        }
                        if (!recvReceivingFrom(ss.host)) {
                            continue;
                        }
                        Discovery.Peer p = peerByHost(ss.host);
                        String label = p != null ? p.label() : ss.host;
                        out.add(new OverlayItem("l:" + ss.host, label,
                                overlayColorForHost(ss.host)));
                        added = true;
                    }
                }
            } catch (Throwable ignored) {
            }
            if (!added) {
                out.add(new OverlayItem("l:wait", "听", 0));
            }
        }
        // 广播我的声音：没有逐听众反馈，只给一个空心灰“播”，不编造红绿黄
        if (isBroadcasting()) {
            out.add(new OverlayItem("b:tx", "播", 0));
        }
        // 点对点：只显示当前活动设备（正在收听或送声）
        List<Discovery.Peer> list = peers();
        for (Discovery.Peer p : list) {
            if (p == null) {
                continue;
            }
            if (isListening(p) || isSending(p)) {
                out.add(new OverlayItem("p:" + p.nodeId, p.label(), overlayColorForPeer(p)));
            }
        }
        return out;
    }

    /**
     * 接收统计快照。120ms 内复用同一个对象：界面每 150ms 刷一次、每行都要读电平，
     * 不缓存的话一秒会新建几十个 Stats，没必要。
     */
    public AudioRecv.Stats recvStats() {
        AudioRecv r = receiver;
        AudioRecv c = channelReceiver;
        if (r == null && c == null) {
            return null;
        }
        long now = System.currentTimeMillis();
        AudioRecv.Stats st = statsCache;
        if (st != null && now - statsCacheAt < STATS_TTL_MS) {
            return st;
        }
        try {
            // ★ 2.42.2（第 2 条）：上报给电脑的统计必须合并两个接收器 ——
            //   否则手机在听广播时，电脑看到的 streams 仍是点对点那一路，
            //   会误判成"未收听"。
            st = mergeStats(r == null ? null : r.stats(), c == null ? null : c.stats());
            statsCache = st;
            statsCacheAt = now;
            return st;
        } catch (Throwable t) {
            return statsCache;
        }
    }

    private static AudioRecv.Stats mergeStats(AudioRecv.Stats a, AudioRecv.Stats b) {
        if (a == null) {
            return b;
        }
        if (b == null) {
            return a;
        }
        a.received += b.received;
        a.lost += b.lost;
        a.late += b.late;
        a.duplicates += b.duplicates;
        a.badPackets += b.badPackets;
        a.filtered += b.filtered;
        a.controls += b.controls;
        a.recoveries += b.recoveries;
        a.trackErrors += b.trackErrors;
        a.streamCount += b.streamCount;
        a.streamsRejected += b.streamsRejected;
        a.badMagic += b.badMagic;
        a.badVersion += b.badVersion;
        a.badShort += b.badShort;
        a.badCodec += b.badCodec;
        a.badFrames += b.badFrames;
        a.bufferedMs = Math.max(a.bufferedMs, b.bufferedMs);
        a.targetMs = Math.max(a.targetMs, b.targetMs);
        a.peak = Math.max(a.peak, b.peak);
        if (b.streams != null && !b.streams.isEmpty()) {
            List<AudioRecv.StreamStats> merged = new ArrayList<AudioRecv.StreamStats>(a.streams);
            merged.addAll(b.streams);
            a.streams = merged;
        }
        return a;
    }

    // ────────────────────────────── 统计 / 本机信息 ──────────────────────────────

    /**
     * 只看一眼当前实例，<b>不创建</b>。
     *
     * <p>给 {@link Diagnosis#build(android.content.Context)} 用：生成一份诊断报告
     * 不该顺手把引擎建起来（那会真的去开组播端口、拿 WifiLock）。没有实例就返回 null，
     * 报告里照实写"引擎没在运行"。
     */
    public static Engine peek() {
        return sInstance;
    }

    /** 点对点接收器在跑吗（诊断报告和界面都要用）。 */
    public boolean receiverRunning() {
        AudioRecv r = receiver;
        return r != null && r.isRunning();
    }

    /**
     * ★ 2.42.3（第 1 条）：广播接收器在跑吗。
     *
     * <p>以前界面/诊断只看 {@link #receiverRunning()}（点对点那一个）。手机只开「听广播」时
     * 点对点接收器本来就是停的，于是界面会误报「接收器没起来」—— 把一条正常的广播链路
     * 说成坏的。现在两档分开问、分开报。
     */
    public boolean channelReceiverRunning() {
        AudioRecv c = channelReceiver;
        return c != null && c.isRunning();
    }

    /** 广播接收器实际绑定的端口（没起来时返回计划端口）。 */
    public int channelReceiverPort() {
        AudioRecv c = channelReceiver;
        return c != null ? c.port() : broadcastPort;
    }

    /**
     * ★ 2.42.3（第 1 条）：这个来源是不是「旧版本发送方」。
     *
     * <p>判据只认一条：它的信标里没有广播端口（{@code broadcastPort == 0}）。
     * 这种电脑只可能把广播发到本机 47831，所以在「听广播」开着时允许从点对点口放行。
     */
    private boolean legacyChannelAllowed(String host) {
        if (!channelListen || host == null || host.isEmpty()) {
            return false;
        }
        for (Discovery.Peer p : peers()) {
            if (p != null && host.equals(p.host)) {
                return p.broadcastPort <= 0;
            }
        }
        return false;
    }

    /** 在线但信标里没有广播端口的对端名字（界面要据此明确提示，绝不默默静音）。 */
    public List<String> legacyBroadcastPeerNames() {
        List<String> out = new ArrayList<String>();
        for (Discovery.Peer p : peers()) {
            if (p != null && p.broadcastPort <= 0) {
                out.add(p.label());
            }
        }
        return out;
    }

    /** 发送器在跑吗。注意 start() 之后麦克风还有可能打开失败，所以这里问的是它自己的状态。 */
    public boolean senderRunning() {
        AudioSend s = sender;
        return s != null && s.isRunning();
    }

    public boolean discoveryRunning() {
        Discovery d = discovery;
        return d != null && d.isRunning();
    }

    /** 正在收听哪几台的地址（给诊断报告用的人话）。 */
    public String listenTargetsText() {
        synchronized (lock) {
            StringBuilder sb = new StringBuilder();
            for (String h : listenHosts.values()) {
                if (h == null || h.isEmpty()) {
                    continue;
                }
                if (sb.length() > 0) {
                    sb.append(" / ");
                }
                sb.append(h);
            }
            return sb.length() == 0 ? "（无）" : sb.toString();
        }
    }

    /** 正在送给谁（可能多台；没在送就是"（无）"）。 */
    public String sendTargetText() {
        AudioSend s = sender;
        if (s == null || s.targetCount() == 0) {
            return "（无）";
        }
        int n = s.targetCount();
        String list = s.targetCount() <= 4 ? s.targetText() : (n + " 台");
        return n + " 台 · " + list + (s.isRunning() ? "" : "（已停止）");
    }

    // ────────────────────────── ★ 本机名称（可编辑） ──────────────────────────

    /**
     * 改本机名称。
     *
     * <p>用户原话：「本机id最好支持自己编辑，不排除多人用同型号设备」。
     * 注意分工：<b>用户编辑的是"名字"，节点 ID 是身份、永远保持持久唯一</b>（不能让人改成重复的，
     * 否则电脑端的路由表就指向不清了）。改完立刻生效：下一个信标（≤2 秒）带出去，
     * 别人列表里马上变。
     */
    public void setLocalName(String name) {
        Discovery d = discovery;
        if (d == null) {
            return;
        }
        d.setName(name);
    }

    /** 本机名称（信标里对外用的那个）。 */
    public String localName() {
        return nodeName();
    }

    public boolean localNameIsCustom() {
        Discovery d = discovery;
        return d != null && d.customName();
    }

    /** ★ 2.50：现在实际用的编码（诊断报告里如实显示 Opus / PCM16 及回退原因）。 */
    public String sendCodecText() {
        AudioSend s = sender;
        return s == null ? "没在发" : s.codecText();
    }

    /** ★ 2.50：发送队列满被丢掉的采集帧数（网络/编码跟不上的直接证据）。 */
    public long sendCaptureDrops() {
        AudioSend s = sender;
        return s == null ? 0 : s.captureDrops();
    }

    /** ★ 2.50.1：Opus 每帧编码耗时（诊断用；空串 = 没在用 Opus）。 */
    public String sendEncodeCostText() {
        AudioSend s = sender;
        return s == null ? "" : s.encodeCostText();
    }

    public long sentPackets() {
        AudioSend s = sender;
        return s == null ? 0 : s.packetsSent();
    }

    public long sentBytes() {
        AudioSend s = sender;
        return s == null ? 0 : s.bytesSent();
    }

    public int sendErrors() {
        AudioSend s = sender;
        return s == null ? 0 : s.sendErrors();
    }

    /** 发送侧最近一次错误（没有发送器时退回"启动失败"的那条）。 */
    public String sendLastError() {
        AudioSend s = sender;
        String e = (s == null) ? lastSendError : s.lastError();
        return e == null ? "" : e;
    }

    public String recvLastError() {
        AudioRecv r = receiver;
        String e = (r == null) ? "" : r.lastError();
        return e == null ? "" : e;
    }

    public String discLastError() {
        Discovery d = discovery;
        String e = (d == null) ? "" : d.lastError();
        return e == null ? "" : e;
    }

    /** 详情面板里的「丢包统计」。 */
    public String statsText() {
        if (receiver == null) {
            return "未在收听（点某台的「收听」开始）";
        }
        AudioRecv.Stats st = recvStats();
        if (st == null) {
            return "暂无统计";
        }
        StringBuilder sb = new StringBuilder();
        sb.append("收 ").append(st.received).append(" 包 · 丢 ").append(st.lost)
                .append(" · 迟到 ").append(st.late).append(" · 坏包 ").append(st.badPackets);
        // ★ 坏包分类：详情面板也要能一眼看出"坏在哪"（真机排查就卡在一个总数上）
        if (st.badPackets > 0) {
            sb.append("\n坏包明细 magic ").append(st.badMagic)
                    .append(" · 版本 ").append(st.badVersion)
                    .append(" · 太短 ").append(st.badShort)
                    .append(" · 编码 ").append(st.badCodec)
                    .append(" · 帧长 ").append(st.badFrames);
            String sample = (st.lastCodecSample != null && st.lastCodecSample.length() > 0)
                    ? st.lastCodecSample : st.lastMagicSample;
            if (sample != null && sample.length() > 0) {
                sb.append("\n").append(sample);
            }
        }
        sb.append("\n缓冲 ").append(st.bufferedMs).append("ms（目标 ").append(st.targetMs)
                .append("ms）· 流 ").append(st.streamCount);
        if (st.duplicates > 0 || st.filtered > 0) {
            sb.append("\n重复 ").append(st.duplicates).append(" · 按名单过滤 ").append(st.filtered);
        }
        if (st.trackErrors > 0) {
            sb.append("\n音频轨错误 ").append(st.trackErrors);
        }
        AudioRecv r = receiver;
        if (r != null) {
            String err = r.lastError();
            if (err != null && err.length() > 0) {
                sb.append("\n最近：").append(err);
            }
            // 每一路单独一行：谁在发、发了多少、丢了多少，一眼能对上号。
            if (st.streams != null) {
                for (AudioRecv.StreamStats ss : st.streams) {
                    sb.append("\n· ").append(ss.host)
                            .append(" 收 ").append(ss.received)
                            .append(" 丢 ").append(ss.lost)
                            .append(" 缓冲 ").append(ss.bufferedMs).append("ms");
                    // ★ 2.31.13：丢包补回来的证据 —— FEC 恢复 / PLC 外推各多少次。
                    if (ss.fec > 0 || ss.plc > 0) {
                        sb.append(" FEC ").append(ss.fec).append(" / PLC ").append(ss.plc);
                    }
                }
            }
        }
        return sb.toString();
    }

    /** 详情面板里的「发送统计」。 */
    public String sendStatsText() {
        AudioSend s = sender;
        if (s == null) {
            return lastSendError.length() > 0 ? ("未在送声音\n" + lastSendError) : "未在送声音";
        }
        try {
            double mb = s.bytesSent() / 1048576.0;
            StringBuilder sb = new StringBuilder();
            // ★ 多目标：逐台列出"发了多少包 / 多少字节 / 失败几次 / 最近一次成功多久前"，
            //   用户才能看出"是哪一台没在收"（单目标时代只有一个数字，广播时根本不够用）。
            sb.append("目标 ").append(s.targetCount()).append(" 台");
            if (broadcastOn) {
                sb.append("（📢 广播中）");
            }
            sb.append("\n合计已发 ").append(s.packetsSent()).append(" 包 / ")
                    .append(String.format(java.util.Locale.US, "%.1f", mb)).append(" MB");
            if (s.sendErrors() > 0) {
                sb.append(" · 失败 ").append(s.sendErrors()).append(" 次");
            }
            for (SendFanout.TargetStats ts : s.targetStats()) {
                sb.append("\n· ").append(ts.host).append(':').append(ts.port)
                        .append(" 发 ").append(ts.packetsSent).append(" 包");
                if (ts.sendErrors > 0) {
                    sb.append(" 失败 ").append(ts.sendErrors).append(" 次");
                }
                if (ts.lastOkAgeMs < 0) {
                    sb.append("（还没成功发出过）");
                } else if (ts.lastOkAgeMs > 2000) {
                    sb.append("（最近一次成功 ").append(ts.lastOkAgeMs / 1000).append(" 秒前）");
                }
            }
            // ★ 音源写在详情里：用户看"送声音"到底送的是什么，这里是最直接的答案。
            int act = s.activeSourceKind();
            sb.append("\n音源 ").append(act < 0 ? "（还没打开）" : AudioSend.sourceName(act));
            if (act >= 0 && act != sourceKind) {
                sb.append("（你要的是 ").append(AudioSend.sourceName(sourceKind)).append("）");
            }
            sb.append(" · ").append(s.captureFormatText());
            if (s.targetCount() > 1) {
                sb.append("\n带宽 ").append(bandwidthText());
            }
            String hint = silenceHintText();
            if (hint.length() > 0) {
                sb.append('\n').append(hint);
            }
            String last = s.lastError();
            if (last != null && last.length() > 0) {
                sb.append("\n最近：").append(last);
            }
            return sb.toString();
        } catch (Throwable t) {
            return "发送统计不可用";
        }
    }

    /** 界面「听广播」那一行的人话（带"收到几个包"这种能直接定性的数字）。 */
    public String channelStateText() {
        if (!channelListen) {
            return "没开：只有你点过「🎧 收听」的设备才会出声。";
        }
        AudioRecv c = channelReceiver;
        AudioRecv.Stats st = c == null ? null : c.stats();
        long recv = st == null ? 0 : st.received;
        int streams = st == null ? 0 : st.streamCount;
        int boundPort = channelReceiverPort();
        StringBuilder sb = new StringBuilder(240);
        sb.append("正在听广播：谁往广播端口 ").append(boundPort).append(" 发声音就播谁。");
        if (!channelReceiverRunning()) {
            sb.append("⚠ 广播接收器没起来（端口 ").append(boundPort)
                    .append(" 可能被别的 App 占了）；点一下「听广播」重开即可重试。");
        } else if (recv == 0) {
            sb.append("广播口已绑定 ").append(boundPort)
                    .append("，已经收到 0 个音频包 —— 对面要开着「广播我的声音」，")
                    .append("而且它得先能看见本机（点「详情」看发现自检那几行）。");
        } else if (streams == 0) {
            sb.append("广播口 ").append(boundPort).append(" 累计收到 ").append(recv)
                    .append(" 包，但当前没有活跃的流（对面可能刚停）。");
        } else {
            sb.append("广播口 ").append(boundPort).append(" 收到 ").append(recv)
                    .append(" 包 · 活跃流 ").append(streams).append(" 条。");
        }
        if (c != null) {
            AudioRecv.Stats s = c.stats();
            if (s != null && s.filtered > 0 && s.received == 0) {
                sb.append("（有 ").append(s.filtered).append(" 个包被准入挡下）");
            }
        }
        // ★ 2.42.3（第 1 条）：新旧混装时明确说清，不默默静音。
        List<String> legacy = legacyBroadcastPeerNames();
        if (!legacy.isEmpty()) {
            sb.append("\n兼容旧版本发送方：");
            for (int i = 0; i < legacy.size() && i < 3; i++) {
                if (i > 0) sb.append('、');
                sb.append('「').append(legacy.get(i)).append('」');
            }
            sb.append(" 的信标里没有广播端口，它的广播仍从 47831 收；升级对端后自动改走 47832。");
        }
        return sb.toString();
    }

    /** 详情面板里的「发现统计」（含 ★ 发现层自检：列表空着时到底卡在哪一步）。 */
    public String discoveryStatsText() {
        Discovery d = discovery;
        if (d == null) {
            return "发现未启动";
        }
        try {
            StringBuilder sb = new StringBuilder(768);
            sb.append("发现端口 ").append(d.boundPort())
                    .append(" · 组播 ").append(Proto.DISCOVERY_GROUP).append(" · TTL 2\n");
            sb.append(d.selfCheckText().trim());
            String err = d.lastError();
            if (err != null && err.length() > 0) {
                sb.append("\n最近：").append(err);
            }
            return sb.toString();
        } catch (Throwable t) {
            return "发现统计不可用";
        }
    }

    /** 某台设备的音频端口（从发现列表里查；查不到就用默认端口）。 */
    private int portForHost(String host) {
        if (host == null || host.isEmpty()) {
            return Proto.DEFAULT_AUDIO_PORT;
        }
        try {
            for (Discovery.Peer p : peers()) {
                if (host.equals(p.host) && p.audioPort > 0) {
                    return p.audioPort;
                }
            }
        } catch (Throwable ignored) {
            // 查不到就用默认端口
        }
        return Proto.DEFAULT_AUDIO_PORT;
    }

    /** 本机 IP：和电脑端 netcheck 同一套判定 —— 只要私有地址，避开 VPN 叠加网段。 */
    public String localIp() {
        try {
            Enumeration<NetworkInterface> ifs = NetworkInterface.getNetworkInterfaces();
            String best = null;
            int bestScore = Integer.MIN_VALUE;
            while (ifs != null && ifs.hasMoreElements()) {
                NetworkInterface ni = ifs.nextElement();
                if (ni == null || !ni.isUp() || ni.isLoopback()) {
                    continue;
                }
                String nic = ni.getName() == null ? "" : ni.getName().toLowerCase();
                for (InterfaceAddress ia : ni.getInterfaceAddresses()) {
                    if (ia == null) {
                        continue;
                    }
                    InetAddress a = ia.getAddress();
                    if (!(a instanceof Inet4Address) || a.isLoopbackAddress()) {
                        continue;
                    }
                    String ip = a.getHostAddress();
                    int score = scoreIp(ip, nic);
                    if (score > bestScore) {
                        bestScore = score;
                        best = ip;
                    }
                }
            }
            if (best != null) {
                return best;
            }
        } catch (Throwable t) {
            Log.w(TAG, "读取本机 IP 失败", t);
        }
        return "—";
    }

    /** 本机所有局域网地址（主地址在前），Discovery 那边扫到的也一起列出来。 */
    public String localIpsText() {        String best = localIp();
        StringBuilder sb = new StringBuilder(best);
        Discovery d = discovery;
        if (d != null) {
            try {
                for (String ip : d.localIps()) {
                    if (ip != null && !ip.equals(best)) {
                        sb.append(" / ").append(ip);
                    }
                }
            } catch (Throwable ignored) {
                // 拿不到就只显示主地址
            }
        }
        return sb.toString();
    }

    // ────────────────────── ★ 音量：只动我们这一层 ──────────────────────

    /**
     * 「我们这一层的音量」当前值（发送侧 / 播放侧各是多少）。
     *
     * <p><b>为什么要有这个方法</b>（2026-10-12 真机反馈，用户原话）：
     * 「手机在调节本机音量时（本意应当是使收听方音量更适合），会直接调节系统声音大小。
     * 我们的声音计算方式应当是：系统声音 × 被监听软件声音 × 我们软件声音 = 实际接收端声音大小」。
     * 所以滑杆从此只作用于<b>我们自己处理的 PCM</b>（发侧采样后乘增益 / 收侧 AudioTrack 音量），
     * <b>绝不碰系统媒体音量</b>。这一行就是"我们这一层"的如实值。
     */
    public String volumeText() {
        AudioSend s = sender;
        AudioRecv r = receiver;
        float send = (s != null) ? s.gain() : volume;
        float recv = (r != null) ? r.gain() : Math.min(1f, Math.max(0f, volume));
        return String.format(java.util.Locale.US,
                "发送 %.2f / 播放 %.2f（滑杆 %.2f）", send, recv, volume);
    }

    /**
     * 系统媒体音量：<b>只显示，永远不修改</b>。
     *
     * <p>用户要的分层是：系统音量 × 播放器自己的音量 × 我们这一层 = 实际听到的大小。
     * 我们只负责最后一层 —— 把系统音量读出来写在界面上，是让用户知道"这一层你得自己调"，
     * 而不是让我们替他调。
     */
    public String systemVolumeText() {
        if (app == null) {
            return "读不到（没有 Context）";
        }
        try {
            android.media.AudioManager am =
                    (android.media.AudioManager) app.getSystemService(Context.AUDIO_SERVICE);
            if (am == null) {
                return "读不到（没有音频服务）";
            }
            int cur = am.getStreamVolume(android.media.AudioManager.STREAM_MUSIC);
            int max = am.getStreamMaxVolume(android.media.AudioManager.STREAM_MUSIC);
            return cur + " / " + max + "（只显示，我们不修改它）";
        } catch (Throwable t) {
            return "读不到：" + t;
        }
    }

    /**
     * ★ 2.29.4 诊断：一次列出各条流的音量，用来找出「App 自己的滑块」到底改的是哪一条。
     * 用户现场：系统音量条有效、App 内滑块无效；如果 App 改的是 VOICE_CALL 等别的流，
     * 这里能直接看出来。只读，不修改任何音量。
     */
    public String allStreamVolumeText() {
        if (app == null) {
            return "读不到（没有 Context）";
        }
        try {
            AudioManager am = (AudioManager) app.getSystemService(Context.AUDIO_SERVICE);
            if (am == null) {
                return "读不到（没有音频服务）";
            }
            int[] streams = {
                    AudioManager.STREAM_MUSIC,
                    AudioManager.STREAM_VOICE_CALL,
                    AudioManager.STREAM_SYSTEM,
                    AudioManager.STREAM_RING,
                    AudioManager.STREAM_ALARM,
                    AudioManager.STREAM_NOTIFICATION};
            String[] names = {"音乐", "通话", "系统", "铃声", "闹钟", "通知"};
            StringBuilder sb = new StringBuilder("各流音量：");
            for (int i = 0; i < streams.length; i++) {
                try {
                    sb.append(names[i]).append(' ')
                            .append(am.getStreamVolume(streams[i])).append('/')
                            .append(am.getStreamMaxVolume(streams[i])).append("  ");
                } catch (Throwable ignored) {
                }
            }
            sb.append("· 音乐静音=").append(am.isStreamMute(AudioManager.STREAM_MUSIC) ? "是" : "否");
            return sb.toString();
        } catch (Throwable t) {
            return "读不到：" + t;
        }
    }

    /**
     * ★ 2026-11-03 Q3 / v2.28（用户第 2 条）：当前系统媒体音量归一化到 0..1。
     *
     * <p>★ v2.28 为什么要改成"手机自己乘"：v2.27 假设 {@code AudioPlaybackCapture}
     * 采到的 PCM 已经带上了系统/App 音量，于是让电脑端不要乘（{@code vol_in_capture}）。
     * 真机结果是**音量旋钮完全不影响耳机**——说明采集点在系统音量之前（录屏语义：
     * 录屏不该受扬声器音量影响）。App 自己的音量（{@code AudioTrack.setVolume}）在混音前
     * 就写进轨道了，所以它在 PCM 里；缺的是**系统媒体音量**这一级。
     * 现在由 {@link AudioSend} 在发送前一帧乘上本函数的值，电脑端仍然不乘（单级衰减）。
     *
     * <p>只读，仍然不调用 {@code setStreamVolume} —— 手机自己的音量面板/按键行为不变。
     *
     * <p>用 {@code getStreamMinVolume} 做区间归一化（有些 ROM 的 min 不是 0）。
     * 读不到（极少数 ROM 抛异常）时返回 1.0：**绝不能因为读音量失败而把对端变成静音**。
     */
    public float mediaVolumeRatio() {
        return mediaVolumeRatioFor(app);
    }

    /**
     * 静态版：给发送线程（AudioSend）直接读。
     *
     * <p>第 2 档（"手机不出声、只送声音"）会把系统媒体音量压到 0；那时如果还读当前值，
     * 送出去的 PCM 也会被乘成 0 —— 用户听到的就是"开了第 2 档反而没声音"。所以
     * 静音标记存在时，返回**用户最后一次设定的那一档**；这个值由
     * {@link #applySilentVolume} 在每次归零前按"用户/App 刚调过的值"实时更新，
     * 不再固定为进入静音那一刻的旧值（v2.29 的 0.11 一直不动就是它造成的）。
     */
    public static float mediaVolumeRatioFor(Context ctx) {
        if (ctx == null) {
            return 1f;
        }
        try {
            android.media.AudioManager am =
                    (android.media.AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
            if (am == null) {
                return 1f;
            }
            int cur = am.getStreamVolume(android.media.AudioManager.STREAM_MUSIC);
            android.content.SharedPreferences sp =
                    ctx.getSharedPreferences("audiomixing", Context.MODE_PRIVATE);
            if (sp.getBoolean(PREF_SILENT_ACTIVE, false)) {
                // ★ 2.29.3：静音档用 mute 标志，索引保留；这里返回用户/App
                //   最后一次设定的音量（2.18/2.26 的成功语义）。
                int orig = sp.getInt(PREF_SILENT_ORIG, -1);
                if (orig >= 0) {
                    cur = orig;
                }
            }
            int max = am.getStreamMaxVolume(android.media.AudioManager.STREAM_MUSIC);
            int min = 0;
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                try {
                    min = am.getStreamMinVolume(android.media.AudioManager.STREAM_MUSIC);
                } catch (Throwable ignored) {
                    min = 0;
                }
            }
            int span = max - min;
            if (span <= 1) {
                // 真的只有"最小/最大"两档的 ROM：如实报 0/1，让这一级仍然能静音/满音量。
                return cur <= min ? 0f : 1f;
            }
            return Math.max(0f, Math.min(1f, (cur - min) / (float) span));
        } catch (Throwable t) {
            Log.w(TAG, "读媒体音量失败（按 1.0 处理）：" + t);
            return 1f;
        }
    }

    /**
     * ★ 监控档的实时数字面板（一屏读完）。
     *
     * <p>为什么放在 Engine 而不是界面里拼：这四段用的全是本类已有的查询接口
     * （发现层、收端、发端、音量），界面只负责把它画出来 —— 这样"同一份数据三种呈现"
     * 才成立，不会出现"监控档的数字和诊断报告对不上"这种事。
     */
    public String monitorText() {
        StringBuilder sb = new StringBuilder(1024);

        // ── 发现 ──
        sb.append("── 发现 ──\n");
        Discovery d = discovery;
        if (d == null || !d.isRunning()) {
            sb.append("发现没在跑 ✗\n");
        } else {
            sb.append("信标 收 ").append(d.beaconsReceived())
                    .append(" · 发 ").append(d.beaconsSent())
                    .append(" · 自己绕回 ").append(d.beaconsSelfReceived()).append('\n');
            sb.append("组播 ").append(d.multicastIfaces().isEmpty() ? "没加进去 ✗" : d.multicastIfaces())
                    .append(" · 组播锁 ").append(d.multicastLockHeld() ? "✓" : "✗")
                    .append(" · 端口 ").append(d.boundPort()).append('\n');
            sb.append("最近 ").append(d.lastBeaconText()).append('\n');
        }

        // ── 接收 ──
        sb.append("── 接收 ──\n");
        AudioRecv.Stats st = recvStats();
        if (st == null || !receiverRunning()) {
            sb.append("接收器没跑（没开听广播、也没点过收听）\n");
        } else {
            sb.append("收 ").append(st.received).append(" · 丢 ").append(st.lost)
                    .append(" · 迟到 ").append(st.late).append(" · 重复 ").append(st.duplicates)
                    .append(" · 坏包 ").append(st.badPackets).append('\n');
            sb.append("坏包分类 magic ").append(st.badMagic).append(" / 版本 ").append(st.badVersion)
                    .append(" / 太短 ").append(st.badShort).append(" / 编码 ").append(st.badCodec)
                    .append(" / 帧长 ").append(st.badFrames).append('\n');
            if (st.samplesMismatch > 0) {
                // ★ 不是坏包：是对方 samples 字段语义不同（电脑端历史版本填累计值）。
                //   单独一行写出来，免得又被当成"包全坏了"。
                sb.append("samples 字段异常 ").append(st.samplesMismatch)
                        .append(" 次（已按负载长度接收）\n");
            }
            sb.append("缓冲 ").append(st.bufferedMs).append("ms（目标 ").append(st.targetMs)
                    .append("）· 流 ").append(st.streamCount)
                    .append(" · 混音 ").append(pctText(st.peak)).append('\n');
            if (st.streams != null) {
                for (AudioRecv.StreamStats ss : st.streams) {
                    sb.append("  · ").append(ss.host).append(" 收 ").append(ss.received)
                            .append(" · 丢 ").append(ss.lost)
                            .append(" · 缓冲 ").append(ss.bufferedMs).append("ms")
                            .append(" · 电平 ").append(pctText(ss.peak))
                            .append(" · ").append(ss.ageMs).append("ms 前\n");
                }
            }
            if (st.streamsRejected > 0) {
                sb.append("  流上限已拒绝 ").append(st.streamsRejected).append(" 包\n");
            }
            if (st.dupRoutePackets > 0) {
                sb.append("  重复流已抑制 ").append(st.dupRoutePackets).append(" 包\n");
            }
        }

        // ── 发送 ──
        sb.append("── 发送 ──\n");
        AudioSend snd = sender;
        if (snd == null || !snd.isRunning()) {
            sb.append("发送器没跑（没点过送声音、也没开发广播）\n");
        } else {
            sb.append("目标 ").append(snd.targetCount()).append(" 台")
                    .append(zoneInDomain()
                            ? ("（域内互通 · " + ("private".equals(zoneMode()) ? "私域" : "公域") + "）")
                            : (broadcastOn ? "（📢 广播中）" : ""))
                    .append(" · 合计 ").append(snd.packetsSent()).append(" 包 / ")
                    .append(Diagnosis.bytesText(snd.bytesSent()))
                    .append(" · 失败 ").append(snd.sendErrors()).append('\n');
            for (SendFanout.TargetStats ts : snd.targetStats()) {
                sb.append("  · ").append(ts.host).append(':').append(ts.port)
                        .append(" 发 ").append(ts.packetsSent).append(" 包")
                        .append(" · ").append(pctText(ts.peak))
                        .append(" · 音量 ").append(String.format(java.util.Locale.US, "%.2f", ts.gain));
                if (ts.sendErrors > 0) {
                    sb.append(" · 失败 ").append(ts.sendErrors);
                }
                if (ts.lastOkAgeMs < 0) {
                    sb.append(" · 还没成功 ✗");
                } else if (ts.lastOkAgeMs > 2000) {
                    sb.append(" · ").append(ts.lastOkAgeMs / 1000).append(" 秒前 ✗");
                } else {
                    sb.append(" · 正在发 ✓");
                }
                sb.append('\n');
            }
            int n = Math.max(1, snd.targetCount());
            sb.append("带宽 每台约 0.19 MB/s（1.5 Mbit/s）· 合计约 ")
                    .append(String.format(java.util.Locale.US, "%.2f",
                            n * (Proto.SAMPLE_RATE * Proto.CHANNELS * 2) / 1048576.0))
                    .append(" MB/s\n");
        }

        // ── 音量（三层）──
        sb.append("── 音量 ──\n");
        sb.append("我们这一层 ").append(volumeText()).append('\n');
        sb.append("系统 ").append(systemVolumeText()).append('\n');
        return sb.toString();
    }

    /** 0~1 变成 "34%"（监控面板里数字要短）。 */
    private static String pctText(float v) {
        if (Float.isNaN(v) || v < 0f) {
            v = 0f;
        }
        return Math.round(Math.min(1f, v) * 100f) + "%";
    }

    /** 三层关系的人话（界面和报告共用一处，免得两种说法）。 */
    public String volumeExplainText() {
        return "实际听到的大小 = 系统音量 × 播放器自己的音量 × 我们这一层的音量。"
                + "这个滑杆只管最后一层，不动你的系统音量。";
    }

    /** 节点 ID：持久化保存，重启不变（电脑端据此把同一台手机认成同一台）。 */
    public String nodeIdText() {
        Discovery d = discovery;
        String id = (d != null) ? d.nodeId() : "";
        if (id == null || id.isEmpty()) {
            return "（还没有）";
        }
        return id + "（持久化，重启不变 ✓）";
    }

    /** 本机信标原文（诊断报告里贴一行，证明 id 不是空的、信标组得出来）。 */
    public String beaconPreviewText() {
        Discovery d = discovery;
        if (d == null) {
            return "发现未启动";
        }
        try {
            return d.beaconPreview();
        } catch (Throwable t) {
            return "读取信标失败：" + t;
        }
    }

    // ────────────────────── ★ 实际收到哪几路（界面要看得见） ──────────────────────

    /**
     * 「当前实际收到哪几路」——用户说的"路由模式和广播模式混淆"最后就落在这一行上：
     * 开关是意图，这一行才是事实。
     */
    public String recvStreamsText() {
        AudioRecv r = receiver;
        if (r == null || !r.isRunning()) {
            return "接收器没在跑（没开「听广播」，也没点过任何一台的「🎧 收听」）";
        }
        AudioRecv.Stats st = recvStats();
        if (st == null || st.streams == null || st.streams.isEmpty()) {
            return "当前没在收任何音频流（对面还没开始发，或者包没到）";
        }
        StringBuilder sb = new StringBuilder(96);
        sb.append("当前实际收到 ").append(st.streams.size()).append(" 路：");
        for (int i = 0; i < st.streams.size(); i++) {
            AudioRecv.StreamStats ss = st.streams.get(i);
            if (i > 0) {
                sb.append('、');
            }
            sb.append(nameOfHost(ss.host));
            if (ss.ageMs > 1000) {
                sb.append("（静了 ").append(ss.ageMs / 1000).append(" 秒）");
            }
        }
        return sb.toString();
    }

    /** 某台设备现在有没有真的在出声（设备卡片上显示"实际生效状态"用）。 */
    public boolean recvReceivingFrom(String host) {
        AudioRecv r = receiver;
        if (r == null) {
            return false;
        }
        try {
            return r.receivingFrom(host);
        } catch (Throwable t) {
            return false;
        }
    }

    /** 去重（同一台设备的第 2 条流被抑制）的情况，给人看的一句话；没有就返回空串。 */
    public String dupRouteStatsText() {
        AudioRecv.Stats a = recvStats();
        AudioRecv.Stats b = null;
        AudioRecv c = channelReceiver;
        if (c != null) {
            try {
                b = c.stats();
            } catch (Throwable ignored) {
                b = null;
            }
        }
        long dup = (a == null ? 0 : a.dupRoutePackets) + (b == null ? 0 : b.dupRoutePackets);
        long cross = (a == null ? 0 : a.crossReceiverDup) + (b == null ? 0 : b.crossReceiverDup);
        if (dup <= 0 && cross <= 0) {
            return "";
        }
        StringBuilder sb = new StringBuilder(200);
        sb.append("已抑制 ").append(dup).append(" 个包（同一台设备的第 2 条流，绝不叠加播放）");
        long confirmed = (a == null ? 0 : a.dupRouteConfirmed) + (b == null ? 0 : b.dupRouteConfirmed);
        if (confirmed > 0) {
            sb.append("；其中 ").append(confirmed)
                    .append(" 个包内容指纹相同 → 确认是同一份声音从两条路进来（广播 + 点对点路由）");
        }
        if (cross > 0) {
            sb.append("；跨接收器（广播 ↔ 点对点）抑制 ").append(cross).append(" 个包");
            String text = b != null && b.crossReceiverText != null && b.crossReceiverText.length() > 0
                    ? b.crossReceiverText
                    : (a == null ? "" : a.crossReceiverText);
            if (text != null && text.length() > 0) {
                sb.append("；").append(text);
            }
        }
        String text = b != null && b.dupRouteText != null && b.dupRouteText.length() > 0
                ? b.dupRouteText
                : (a == null ? "" : a.dupRouteText);
        if (text != null && text.length() > 0) {
            sb.append("；").append(text);
        }
        return sb.toString();
    }

    /** 把一个 host 换成人能认的名字（找不到就退回 IP）。 */
    public String nameOfHost(String host) {
        if (host == null || host.isEmpty()) {
            return "?";
        }
        try {
            for (Discovery.Peer p : peers()) {
                if (host.equals(p.host)) {
                    return p.label() + "（" + host + "）";
                }
            }
        } catch (Throwable ignored) {
            // 查不到就用 IP
        }
        return host;
    }

    private static int scoreIp(String ip, String nic) {
        int score;
        if (ip.startsWith("192.168.")) {
            score = 50;                       // 家用 Wi-Fi 最常见
        } else if (ip.startsWith("10.")) {
            score = 40;
        } else if (ip.startsWith("172.")) {
            int second = -1;
            try {
                second = Integer.parseInt(ip.split("\\.")[1]);
            } catch (Throwable ignored) {
                // 保持 -1
            }
            score = (second >= 16 && second <= 31) ? 40 : 5;
        } else if (ip.startsWith("169.254.")) {
            score = -20;                      // 没拿到 DHCP 的自分配地址
        } else {
            score = 0;
        }
        // VPN / 隧道网卡优先级压低：真正能通局域网的是 wlan0。
        if (nic.startsWith("tun") || nic.startsWith("ppp") || nic.startsWith("tap")) {
            score -= 30;
        }
        if (nic.startsWith("wlan")) {
            score += 5;
        }
        return score;
    }

    /** 音频端口（接收绑的端口，也是信标里对外公布的端口）。 */
    public int audioPort() {
        return audioPort;
    }

    /**
     * 本机名字（信标/通知/统计包里对外用的那个）。
     *
     * <p>注意必须取 {@link Discovery#name()}（用户可能改过），<b>不能</b>现算 {@code Build.MODEL}
     * —— 那样用户改的名字在通知和对端列表里就不生效了。
     */
    public String nodeName() {
        Discovery d = discovery;
        String n = (d != null) ? d.name() : null;
        if (n == null || n.length() == 0) {
            n = Discovery.defaultName();
        }
        return (n == null || n.length() == 0) ? "Android 设备" : n;
    }

    public String platform() {
        return Discovery.defaultPlatform();
    }

    // ────────────────────────────── 增益 ──────────────────────────────

    public float volume() {
        return volume;
    }

    /**
     * 「我们这一层的音量」滑杆（0~1.5）。
     *
     * <p>只作用于我们自己处理的 PCM：发送侧交给 AudioSend.setGain()（协议里的 gain_q14 会如实
     * 描述音量），接收侧交给 AudioRecv.setGain()（它只认 0~1，超出就削到 1）。
     * <b>刻意不碰系统媒体音量</b> —— 用户明确要求过这一点（系统音量是另一层，我们只显示它）。
     */
    public void setVolume(float v) {
        volume = v;
        AudioSend s = sender;
        if (s != null) {
            try {
                s.setGain(v);
            } catch (Throwable ignored) {
                // 调不了音量不影响传输
            }
        }
        float g = Math.min(1f, Math.max(0f, v));
        AudioRecv r = receiver;
        if (r != null) {
            try {
                r.setGain(g);
            } catch (Throwable ignored) {
                // 同上
            }
        }
        // ★ 2026-12-30：域/广播接收器同样跟随全局播放音量。
        AudioRecv ch = channelReceiver;
        if (ch != null) {
            try {
                ch.setGain(g);
            } catch (Throwable ignored) {
            }
        }
    }
}
