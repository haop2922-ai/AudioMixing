package com.audiomixing.app;

import android.bluetooth.BluetoothAdapter;
import android.content.Context;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.SystemClock;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.IOException;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.InterfaceAddress;
import java.net.MulticastSocket;
import java.net.NetworkInterface;
import java.net.SocketException;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.Enumeration;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * 自主发现：往局域网里喊自己的名字，同时听别人喊。
 *
 * <p><b>为什么不做配对/房间号/二维码</b>：用户要的是"打开就该看见对方"。
 * 所以这里一句话都不需要用户输入 —— 每 2 秒发一份 JSON 信标到组播组
 * {@code 239.255.77.120:17830}，<b>同时</b>再往子网广播地址发一份：
 * 很多家用/商用 Wi-Fi 的 AP 隔离组播（IGMP snooping 配置烂、或者干脆挡组播），
 * 只发组播会出现"一台能看见另一台、反过来看不见"的诡异现象，广播是兜底通道。
 *
 * <p><b>为什么必须拿 MulticastLock</b>：安卓为了省电，Wi-Fi 固件默认会把
 * 组播/广播帧直接丢掉（不在 DTIM 唤醒时投递给应用）。不拿这个锁，
 * {@code receive()} 会一直超时 —— 表现就是"两台手机都在发，但谁也看不见谁"。
 * 这是整个"自主发现"能不能用的关键，所以宁可多要一个权限也要锁住。
 *
 * <p>信标格式与电脑端 {@code audiomixing/net/discovery.py} 保持一致（逐字段对齐），
 * 这样手机能看见电脑、电脑也能看见手机：
 * <pre>
 * {"wl":1,"id":"&lt;uuid&gt;","name":"小红的手机","platform":"Android-14",
 *  "version":"2.1","audio_port":47831,"web_port":0,
 *  "sources":[{"id":"mic","name":"麦克风","detail":"mic"}],
 *  "sinks":[{"id":"speaker","name":"本机扬声器","detail":"render"}],
 *  "busy":false,"scope":"lan","ts":1700000000,"ctl":1,"disc_port":17830}
 * </pre>
 *
 * <p><b>★ 同一个 socket 上还跑第二种包：控制消息（2026-10-15）★</b>
 * 这一层每 2 秒一发一收、<b>设计上一直活着</b>；而音频接收端（{@link AudioRecv}）是按需
 * 启停的 —— 用户没在收听、没在听广播、没在送声音时它是停的。控制消息（"我在把声音送给你，
 * 请自动打开收听"、共享音量、"请电脑去连我的蓝牙"）原来发到音频端口，接收器一停对端就
 * 永远收不到，现场表现就是"电脑送声音打开了，手机的收听不会自己打开"。
 *
 * <p>所以控制消息也走这个 socket，外衣是：
 * <pre>
 * {"wl":1,"ctl":&lt;原来 T_STATS 那份 JSON 正文，一字不改&gt;}
 * </pre>
 * 判定很简单：{@code ctl} 是<b>对象</b>就是控制消息，是<b>数字</b>就是信标的能力位。
 * 老版本收到这份外衣会当成"没有 id 的信标"直接丢掉（不会多出一台假设备），
 * 我们对外发包前也先看对端信标里有没有 {@code ctl:1} —— 没有就照旧走音频端口，
 * 所以新旧混跑不会互相打哑。
 *
 * <p>电脑端的信标还可能多一个 {@code "bt":["小红的手机","平板"]}（<b>纯字符串数组</b>，只有名字
 * 没有 id）：那是"它这台电脑能用蓝牙收谁的音"。手机点「送声音」时拿它判断要不要先问用户
 * 走蓝牙还是 WiFi（老版本电脑没有这个键 → 按空表处理，见 {@link Peer#btNames}）。
 *
 * <p><b>线程约定</b>：所有网络 IO（建 socket、加入组播组、收发）都在自己的线程里，
 * 主线程只调用 {@link #start()} / {@link #stop()} / {@link #peers()}（纯内存操作）。
 * {@link Listener} 的回调在后台线程触发，界面层自己用 {@code runOnUiThread} 切回去。
 */
public final class Discovery {

    private static final String TAG = "AM-Discovery";

    /** 信标间隔：2 秒（见设计文档第二节）。 */
    public static final int BEACON_INTERVAL_MS = 2000;
    /** 超过这么久没收到某台的信标，就从列表里摘掉。 */
    public static final int PEER_TIMEOUT_MS = 15000;
    /** 文档规定信标不超过 1200 字节，超了说明字段写爆了，只记日志不改变行为。 */
    private static final int MAX_BEACON_BYTES = 1200;
    /** 收包缓冲区：信标很小，4096 足够，也顺手挡掉别人的大包。 */
    private static final int RECV_BUF = 4096;
    /**
     * ★ 信标里自报的版本 = <b>App 的实际版本</b>（{@code build.gradle} 的 versionName）。
     *
     * <p>用户反馈：手机上明明装着 v3.7，电脑端设备卡片上却写着 1.0.0 —— 因为这里原来把版本
     * 写死成协议版本 {@code "1.0.0"}（和 build.gradle 解耦）。协议本身是靠信标里的 {@code wl}
     * 字段判定的，跟这个展示字段无关；所以这里改成读 {@link BuildConfig#VERSION_NAME}，
     * 电脑端才能看到手机真实的版本号。
     */
    private static final String APP_VERSION = BuildConfig.VERSION_NAME;

    /** 设备列表变化回调（后台线程）。 */
    public interface Listener {
        /** 列表有增/删/改时触发；{@code peers} 是快照，可以直接持有。 */
        void onPeersChanged(List<Peer> peers);

        /** 出错但不致命（组播加不进去、锁拿不到…），给界面拿去显示"详情"。 */
        default void onDiscoveryError(String message) {
        }

        /**
         * ★ 收到一条控制消息（2026-10-15）：{@code json} 是 ctl 对象的原文。
         *
         * <p>和音频层那份"对端统计"是<b>同一份正文</b>（字段名一字不差），收端直接交给
         * {@code Diagnosis.parse} 就行 —— 两处走同一段解析、同一段处理逻辑。
         * 回调在发现线程上（和 {@link #onPeersChanged} 一样），界面/引擎自己切线程。
         */
        default void onControl(String host, String json) {
        }
    }

    /**
     * 局域网里听到的一台设备。字段都是 volatile：网络线程写、界面线程读。
     */
    public static final class Peer {
        /** 节点 UUID（电脑端和手机端同一套）。 */
        public final String nodeId;
        public volatile String name = "";
        /** 对端 IP（明文点分十进制）。 */
        public volatile String host = "";
        /**
         * ★ 2026-12-26：同一台设备可能同时经 USB 网络共享 / 有线 / Wi-Fi 发来信标或音频。
         * host 只保留排序最优的那条，其余历史地址记在这里；收包/准入/白名单要按整台设备匹配，
         * 不能只认 host 一个地址（否则换一条链路就认不出或直接拒收）。
         */
        private final java.util.ArrayList<String> hostList = new java.util.ArrayList<>();
        /** ★ 2026-12-26：跨网段域中继 —— 这台设备的真实来源标识（扩展段 origin_id）与中继信息。 */
        public volatile int originId;
        public volatile boolean relayed;
        public volatile String relayHost = "";
        public volatile String relayNodeId = "";

        /** ★ 2026-12-26：跨网段中继名单刷新存活时间（virtual peer 没有自己的信标）。 */
        public void markAliveForRelay() {
            lastSeen = System.currentTimeMillis();
            seenTick = SystemClock.elapsedRealtime();
        }

        /** 记住这台设备用过的地址（最多 8 条，自动去重）。 */
        public synchronized void rememberHost(String h) {
            String text = h == null ? "" : h.trim();
            if (text.isEmpty() || hostList.contains(text)) {
                return;
            }
            hostList.add(text);
            while (hostList.size() > 8) {
                hostList.remove(0);
            }
        }

        /** 这个来源地址是不是这台设备的（当前 host 或历史链路地址）。 */
        public synchronized boolean hasHost(String h) {
            String text = h == null ? "" : h.trim();
            if (text.isEmpty()) {
                return false;
            }
            return text.equals(host) || hostList.contains(text);
        }

        /** 当前 host + 全部历史链路地址（拷贝，界面/准入线程随便遍历）。 */
        public synchronized java.util.List<String> knownHosts() {
            java.util.ArrayList<String> out = new java.util.ArrayList<>();
            if (host != null && !host.isEmpty()) {
                out.add(host);
            }
            for (String h : hostList) {
                if (h != null && !h.isEmpty() && !out.contains(h)) {
                    out.add(h);
                }
            }
            return out;
        }
        public volatile int audioPort = Proto.DEFAULT_AUDIO_PORT;
        /** ★ 2.42.2（第 2 条）：广播专用端口；0 / 缺失 = 老版本，不向它发广播。 */
        public volatile int broadcastPort;
        /** ★ 2.42.3：对端性能预算档位（smooth / balanced / high）；空 = 老版本（按均衡）。 */
        public volatile String quality = "";
        /**
         * ★ 2.52.18：电脑面板主题（手机连接后直接跟随电脑）。
         * themeSeen=false 表示对端是老版本/还没同步过主题，不改手机当前颜色。
         */
        public volatile boolean themeSeen;
        /** ★ 2.54.4：这台电脑最后一次改主题的时间（毫秒）；多电脑连接时按最新 ts 选主题并同步。 */
        public volatile long themeTs;
        public volatile String themeMode = "";
        public volatile String themeBase = "blue";
        public volatile boolean themeCustom;
        public volatile String themeC1 = "";
        public volatile String themeC2 = "";
        public volatile boolean themeGradient = true;
        /** ★ 2.59：流动灯效（电脑主题里同步开关/速度/两色）。 */
        public volatile boolean themeFlow = true;
        public volatile int themeFlowSpeed = 8;
        public volatile String themeFlowC1 = "";
        public volatile String themeFlowC2 = "";
        /** 手机没有网页面板，正常是 0；电脑端会填 17800。 */
        public volatile int webPort;
        /**
         * ★ 2026-12-19：更新分发口。手机端起一个只读 HTTP 服务广播自己的 APK 时填端口；
         * 电脑端 = web_port。手机↔手机 / 手机↔电脑 互传安装包用它。
         */
        public volatile int updatePort;
        /** ★ 2026-12-19：电脑信标里携带的「手机安装包版本」（__phone_version__）。 */
        public volatile String phoneVersion = "";
        /** ★ 2.54：「域」（原私域）：zoneOn=域开关（关闭=完全隐身，不被加入/标记）；
         *  zoneMode="public" 公域 / "private" 私域；zoneState 1 激活 / 2 出声；
         *  zoneServer=私域服务端；zoneMaster=私域所属服务端 nodeId。 */
        public volatile boolean zoneOn;
        public volatile String zoneMode = "";
        public volatile int zoneState;
        public volatile boolean zoneMic;
        public volatile boolean zoneServer;
        public volatile String zoneMaster = "";
        /** ★ 2.54.3：这台设备自己的「域音量」(0~2)，与全域网内同步。 */
        public volatile float zoneVol = 1f;
        public volatile String platform = "";
        public volatile String version = "";
        /** ★ 2026-11-04（B 第一阶段）：对端的稳定主键 / 安装标识 / 扩展段能力。 */
        public volatile String deviceId = "";
        public volatile String instanceId = "";
        public volatile boolean ext = false;
        /**
         * ★ 2.50：对端能不能解「手机 → 电脑的 Opus」（信标 {@code opus_rx:1}）。
         * 老电脑没有这个键 → false，手机继续发 PCM16（老端收到 Opus 会整包丢掉）。
         */
        public volatile boolean opusRx = false;
        /** 对端正在传输时置真，界面可以显示"忙"。 */
        public volatile boolean busy;
        /** 对端能提供的音源名字（手机就是"麦克风"）。 */
        public volatile List<String> sources = Collections.emptyList();
        /** 对端能播放的名字（手机就是"本机扬声器"）。 */
        public volatile List<String> sinks = Collections.emptyList();
        /**
         * 对端（电脑）说它能用<b>蓝牙</b>收谁的音（名字列表，只有名字没有 id）。
         *
         * <p>用来判断要不要在「送声音」时先问用户走蓝牙还是 WiFi —— 用户原话：
         * 「手机界面点击送声音后，应当判断手机是否在电脑的蓝牙设备列表里。如果是就让用户判断
         * 到底用蓝牙还是WiFi。如果否就直接走WiFi路径。」判错也只是多问/少问一句。
         */
        public volatile List<String> btNames = Collections.emptyList();
        /**
         * ★ 控制面协商位（2026-10-15）：对端信标里 {@code "ctl":1} = 它能把控制消息收在
         * <b>发现层</b>（这一层一直活着）。只有它支持，我们才把统计包改发到它的发现端口；
         * 老版本对端没有这个键 → false，照旧发音频端口。
         */
        public volatile boolean ctl;
        /**
         * 对端发现端口的实际端口（信标里的 {@code disc_port}，端口被占时可能不是 17830）。
         * 缺失/为 0 时按默认处理。
         */
        public volatile int discPort = Proto.DEFAULT_DISCOVERY_PORT;
        /** 最后一次收到信标的墙钟毫秒（给人看的）。 */
        public volatile long lastSeen;
        /** 单调时钟（开机毫秒）：判断超时只能用这个，系统改时间不能把设备"改没了"。 */
        private volatile long seenTick;

        Peer(String nodeId) {
            this.nodeId = nodeId;
        }

        public String shortId() {
            return Proto.shortId(nodeId);
        }

        /** 距上次收到信标过了多少毫秒。 */
        public long ageMs() {
            long d = SystemClock.elapsedRealtime() - seenTick;
            return d < 0 ? 0 : d;
        }

        public boolean online() {
            return ageMs() < PEER_TIMEOUT_MS;
        }

        /** 界面上显示的名字，没名字时退回短 ID。 */
        public String label() {
            String n = name;
            return (n == null || n.isEmpty()) ? shortId() : n;
        }

        @Override
        public String toString() {
            return label() + "@" + host + ":" + audioPort + "(" + platform + ", " + ageMs() + "ms)";
        }

        @Override
        public boolean equals(Object o) {
            return o instanceof Peer && nodeId.equals(((Peer) o).nodeId);
        }

        @Override
        public int hashCode() {
            return nodeId.hashCode();
        }
    }

    private final Context appCtx;              // 可能为 null（拿不到 WifiManager 时也能发现，只是容易丢包）
    private final String nodeId;
    /** ★ 2026-11-04（B 第一阶段）：稳定设备主键 + 本次安装标识（字段初始化见构造函数）。 */
    final String deviceId;
    final String instanceId;
    private final Object lock = new Object();
    private final Object socketLock = new Object();
    /** 按 nodeId 索引；LinkedHashMap 只是让 peers() 的顺序稳定一点（界面不闪）。 */
    private final Map<String, Peer> peers = new LinkedHashMap<>();

    private volatile String nodeName;
    /** 名字是用户自己改的吗（默认名带短后缀区分同型号；用户改过就以用户的为准）。 */
    private volatile boolean customName;
    private volatile int audioPort;
    /** ★ 2.42.2（第 2 条）：广播专用接收端口，随信标公布。 */
    private volatile int broadcastPort = Proto.DEFAULT_BROADCAST_PORT;
    /** ★ 2.42.3：本机性能预算档位（smooth / balanced / high），随信标公布。 */
    private volatile String quality = "balanced";
    private volatile int webPort;
    /** ★ 2026-12-19：本机更新分发口（Updater 的只读 APK HTTP 服务端口；0 = 尚未启动）。 */
    private volatile int updatePort;
    /** ★ 2.54：本机域状态（随信标广播）：域开关、模式（public/private）、角色、麦克风、私域服务端/所属服务端。 */
    private volatile boolean zoneOn;
    private volatile String zoneMode = "";
    private volatile int zoneState;
    private volatile boolean zoneMic;
    private volatile boolean zoneServer;
    private volatile String zoneMaster = "";
    /** ★ 2.54.3：本机域音量 (0~2)，随信标广播，全域网内同步。 */
    private volatile float zoneVol = 1f;
    private volatile boolean busy;
    private volatile boolean running;
    private volatile MulticastSocket sock;
    /**
     * ★ 2026-12-26：多网络出口选择。USB 网络共享（rndis0/usb0）不是系统默认网络，
     * 没绑定 Network 的 socket 发信标/控制消息/音频都会从默认网络走而丢掉。
     */
    private final NetBind netBind;
    private final Object sendSocketLock = new Object();
    /** 按"网络+用途"缓存的发送 socket（发送线程用，closeSocket 时统一关）。 */
    private final Map<String, DatagramSocket> sendSockets = new HashMap<>();
    private volatile String sendSocketError = "";
    private volatile int boundPort = Proto.DEFAULT_DISCOVERY_PORT;
    /** 用户设置的发现端口（默认 17830）。绑定失败时才退回默认/临时端口。 */
    private volatile int preferredPort = Proto.DEFAULT_DISCOVERY_PORT;
    private volatile List<String> localIps = Collections.emptyList();
    // ★ 2.31.7：每块网卡的真实广播地址（由 InterfaceAddress 给出，前缀长度是多少都正确）。
    //   以前发定向广播时一律把最后一段替换成 .255 —— /24 没问题，但 /16、/23 的局域网
    //   会把信标发到网段里一台无关主机，定向广播这条路等于失效。
    private volatile Map<String, String> localBroadcasts = Collections.emptyMap();
    /**
     * ★ 2.31.3：本机 IP -> wired / wireless / other。
     * 同一台电脑同时有 Wi-Fi 和有线（网线 / USB 网络共享）时，用它稳定选有线地址。
     */
    private volatile Map<String, String> localLinkTypes = Collections.emptyMap();
    /** ★ 2.31.3：auto / wired / wireless。手机端默认 auto：检测到 USB 网络共享就优先走它。 */
    private volatile String linkPreference = "auto";
    /**
     * ★ 2.31.5：用户手动填的电脑 IP。
     *
     * <p>为什么需要它：自动发现靠组播/广播，有些路由器会开「客户端隔离」或丢掉组播，
     * 表现就是"手机列表里 0 台、电脑也看不到手机"。这时只要知道电脑 IP，
     * 每轮给这个地址**单播**一份信标，就能把对端拉回来（对端收到后会单播回我们）。
     */
    private volatile List<String> manualHosts = Collections.emptyList();
    private volatile Listener listener;
    private volatile String lastError = "";
    private volatile long beaconsSent;
    private volatile long beaconsReceived;
    /**
     * ★ 2.31.6：信标**尝试**轮数（每 2 秒 +1，不管这一轮有没有发成功）。
     *
     * <p>为什么不能只看 {@link #beaconsSent}：`beaconsSent` 只在一轮里至少有一份
     * 发成功时才 +1。局域网被系统/路由器拦掉时（EPERM、没有路由），发送全是失败，
     * `beaconsSent` 永远是 0，界面就永远不显示"发现自检"——最需要它的场景反而看不到。
     */
    private volatile long beaconRounds;

    // ── ★ 发现层自检（2026-10-12 真机反馈：74 秒只收到 8 个信标、列表里 0 台设备，
    //    而"到底是我们没发出去、还是对方的帧被 Wi-Fi 丢了"完全看不出来）。
    //    下面这些计数就是为了把这个问题一刀切开。──
    /** 组播/广播/单播各发出去多少份（哪条通道是通的，一眼可见）。 */
    private volatile long beaconsSentMc;
    private volatile long beaconsSentBc;
    private volatile long beaconsSentUni;
    /**
     * 自己发的信标绕回来收到几份。
     *
     * <p><b>这是最省事也最有用的一个自检</b>：socket 允许回环（setLoopbackMode(false)），
     * 所以只要"收组播"这条链路在本机是通的，我们就会收到自己的信标。
     * 如果这个数一直是 0，那说明本机根本收不到组播 —— 那就别再怀疑对方了，
     * 先解决网卡/AP 的组播问题（或者换广播/单播通道）。
     */
    private volatile long beaconsSelf;
    /** 收到但解析不出信标的帧（不是我们的协议 / 乱码），和 wl 版本不对的分开记。 */
    private volatile long beaconsBad;
    private volatile long beaconsWrongVersion;
    private volatile String lastBadFrameSample = "";
    /** 最近一次收到"自己"的信标是什么时候（elapsedRealtime）。 */
    private volatile long lastSelfBeaconMs;
    /** 最近一次收到别人信标的现场：谁、从哪个 IP、什么时候。 */
    private volatile String lastBeaconFrom = "";
    private volatile long lastBeaconAtMs;
    private volatile String lastBeaconNote = "";
    /** 最近一轮单播信标发给了几台已知设备（0 = 还没见过任何人，只能靠组播/广播）。 */
    private volatile int unicastTargets;
    /** 成功加入组播组的网卡名（空 = 一个都没加进去，只能靠广播）。 */
    private volatile String mcastIfaces = "";

    // ── ★ 控制面（2026-10-15）：这一层收发了多少条控制消息 ──
    // 诊断报告要如实写出这两个数：用户判断"控制消息到底走到没走到"就靠它，
    // 不用再靠猜（这正是上一版"收音器常驻"那种绕法最难自证的地方）。
    private volatile long ctrlSent;
    private volatile long ctrlReceived;
    private volatile String ctrlLastError = "";

    private WifiManager.MulticastLock mcastLock;
    private Thread txThread;
    private Thread rxThread;
    private boolean dirty;                     // 列表有变化但还没通知界面

    // ★ 节点身份必须持久化。
    //
    // 为什么这是硬需求（2026-10-12 真机反馈）：原来是每次启动都 UUID.randomUUID() 新建一个，
    // 于是**手机每重启一次，电脑的发现列表里就多出一台重名设备**（实测：同一台手机在同一 IP
    // 上挂了三份，三个不同的 node_id）。而且电脑端的路由表、ssrc 都是按 node_id 记的 ——
    // 换了 id，之前配好的路由就等于指向了一个不存在的节点。
    private static final String PREFS_NAME = "audiomixing";
    private static final String KEY_NODE_ID = "node_id";
    private static final String KEY_NAME = "node_name";
    // ★ 2026-11-04（B 第一阶段）：device_id = 设备稳定主键（同一台手机的多条链路
    //   WiFi/蓝牙靠它合并成一个节点）；instance_id = 本次安装生成，用于识破
    //   "换机把旧配置搬过来、两台真机共用同一个 deviceId"。
    private static final String KEY_DEVICE_ID = "device_id";
    private static final String KEY_INSTANCE_ID = "instance_id";

    /** 名字最长多少字符（信标有 1200 字节上限，名字不该把它撑爆，也不该在列表里占半屏）。 */
    private static final int MAX_NAME_LEN = 24;

    /** 取持久化的节点 ID；没有就生成一个存下来（装一次生成一次，之后永远不变）。 */
    private static String loadOrCreateNodeId(Context ctx) {
        if (ctx == null) {
            return java.util.UUID.randomUUID().toString();
        }
        try {
            android.content.SharedPreferences sp =
                    ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE);
            String id = sp.getString(KEY_NODE_ID, "");
            if (id != null && !id.isEmpty()) {
                return id;
            }
            String fresh = java.util.UUID.randomUUID().toString();
            sp.edit().putString(KEY_NODE_ID, fresh).apply();
            Log.i(TAG, "首次启动，生成节点 ID 并保存：" + fresh);
            return fresh;
        } catch (Throwable t) {
            // 存不了就只能退回"每次新建"（旧行为），但要让日志/诊断看得见。
            Log.w(TAG, "节点 ID 存不下来（这次会是临时的）：" + t);
            return java.util.UUID.randomUUID().toString();
        }
    }

    /** 取持久化的稳定设备主键；老安装没有就先生成并保存（老 node_id 继续做别名）。 */
    private static String loadOrCreateDeviceId(Context ctx, String fallback) {
        if (ctx == null) {
            return fallback == null ? "" : fallback;
        }
        try {
            android.content.SharedPreferences sp =
                    ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE);
            String id = sp.getString(KEY_DEVICE_ID, "");
            if (id != null && !id.trim().isEmpty()) {
                return id.trim();
            }
            String fresh = fallback != null && !fallback.trim().isEmpty()
                    ? fallback.trim() : java.util.UUID.randomUUID().toString();
            sp.edit().putString(KEY_DEVICE_ID, fresh).apply();
            Log.i(TAG, "首次生成 device_id 并保存：" + fresh);
            return fresh;
        } catch (Throwable t) {
            Log.w(TAG, "device_id 存不下来（这次用临时值）：" + t);
            return fallback == null ? "" : fallback;
        }
    }

    /** 本次安装的 instance_id：用于发现两台真机共用同一个 deviceId（绝不据此自动合并）。 */
    private static String loadOrCreateInstanceId(Context ctx) {
        if (ctx == null) {
            return java.util.UUID.randomUUID().toString();
        }
        try {
            android.content.SharedPreferences sp =
                    ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE);
            String id = sp.getString(KEY_INSTANCE_ID, "");
            if (id != null && !id.trim().isEmpty()) {
                return id.trim();
            }
            String fresh = java.util.UUID.randomUUID().toString();
            sp.edit().putString(KEY_INSTANCE_ID, fresh).apply();
            return fresh;
        } catch (Throwable t) {
            Log.w(TAG, "instance_id 存不下来（这次用临时值）：" + t);
            return java.util.UUID.randomUUID().toString();
        }
    }

    /** 用户自己改过的名字（没改过返回空串）。 */
    private static String loadSavedName(Context ctx) {
        if (ctx == null) {
            return "";
        }
        try {
            android.content.SharedPreferences sp =
                    ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE);
            String n = sp.getString(KEY_NAME, "");
            return (n == null) ? "" : n.trim();
        } catch (Throwable t) {
            return "";
        }
    }

    private static void saveName(Context ctx, String name) {
        if (ctx == null) {
            return;
        }
        try {
            ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                    .edit().putString(KEY_NAME, name).apply();
        } catch (Throwable t) {
            Log.w(TAG, "名字存不下来（这次改了，重启会变回默认）：" + t);
        }
    }

    public Discovery(Context context) {
        this(context, null, null, Proto.DEFAULT_AUDIO_PORT, 0);
    }

    public Discovery(Context context, String nodeId, String nodeName, int audioPort, int webPort) {
        this.appCtx = context == null ? null : context.getApplicationContext();
        this.nodeId = (nodeId != null && !nodeId.isEmpty())
                ? nodeId : loadOrCreateNodeId(this.appCtx);
        // ★ 2026-11-04（B 第一阶段）身份层：device_id 持久化、跨链路稳定；
        //   instance_id 每次安装生成。老 node_id 仍然保留，只降级为别名。
        this.deviceId = loadOrCreateDeviceId(this.appCtx, this.nodeId);
        this.instanceId = loadOrCreateInstanceId(this.appCtx);
        if (nodeName != null && !nodeName.isEmpty()) {
            this.nodeName = nodeName;           // 显式传进来的名字（测试/特殊用途）
            this.customName = true;
        } else {
            String saved = loadSavedName(this.appCtx);
            if (!saved.isEmpty()) {
                this.nodeName = saved;          // ★ 用户改过的名字，重启之后还在
                this.customName = true;
            } else {
                this.nodeName = defaultNameWithSuffix(this.nodeId);
            }
        }
        this.audioPort = audioPort > 0 ? audioPort : Proto.DEFAULT_AUDIO_PORT;
        this.webPort = Math.max(0, webPort);
        this.netBind = this.appCtx == null ? null : new NetBind(this.appCtx);
    }

    // ------------------------------------------------------------------ 对外

    /** 本机名：直接取机型（"Pixel 7"），用户一眼能认出哪台是哪台。 */
    public static String defaultName() {
        String model = Build.MODEL;
        return (model == null || model.isEmpty()) ? "Android 手机" : model;
    }

    /**
     * ★ 默认名 + 一个短后缀，用来区分同型号设备。
     *
     * <p>用户原话：「本机id最好支持自己编辑，不排除多人用同型号设备」。
     * 后缀取的是<b>持久化 node_id 的前 4 位</b>，所以同一台机器的默认名是稳定的
     * （不会每次启动换一个），两台同型号手机一看就不一样（{@code M332BF-7f3a} / {@code M332BF-1c05}）。
     * 用户可以随时把它改成"小红的手机"。
     */
    public static String defaultNameWithSuffix(String nodeId) {
        String base = defaultName();
        if (nodeId == null || nodeId.length() < 4) {
            return base;
        }
        return base + "-" + nodeId.substring(0, 4);
    }

    public static String defaultPlatform() {
        String rel = Build.VERSION.RELEASE;
        return "Android-" + ((rel == null || rel.isEmpty()) ? "?" : rel);
    }

    /**
     * 开始发现。<b>立刻返回</b>：建 socket / 加入组播组 / 收锁都在后台线程做，
     * 因为安卓禁止主线程碰网络（NetworkOnMainThreadException），
     * 而且 Wi-Fi 抖动时这些调用可能卡住，界面绝不能跟着卡。
     */
    public synchronized void start() {
        if (running) {
            return;
        }
        running = true;
        txThread = new Thread(this::txLoop, "am-beacon-tx");
        rxThread = new Thread(this::rxLoop, "am-beacon-rx");
        txThread.setDaemon(true);
        rxThread.setDaemon(true);
        txThread.start();
        rxThread.start();
    }

    /**
     * 停止发现并释放组播锁。
     *
     * <p>注意：不要在 {@link Listener} 回调里直接调用它（回调就在本类的接收线程上，
     * join 自己会死等）。这里做了保护，但换个线程调用才是正解。
     */
    public synchronized void stop() {
        running = false;
        closeSocket();
        Thread tx = txThread;
        Thread rx = rxThread;
        txThread = null;
        rxThread = null;
        joinQuiet(tx);
        joinQuiet(rx);
        releaseMulticastLock();
        synchronized (lock) {
            peers.clear();
        }
        notifyPeers(true);
    }

    public boolean isRunning() {
        return running;
    }

    /** 当前在线设备快照（按名字排序，已过期的不会出现在这里）。 */
    public List<Peer> peers() {
        List<Peer> out;
        synchronized (lock) {
            out = new ArrayList<>(peers.values());
        }
        out.sort(Comparator.comparing(Peer::label, String.CASE_INSENSITIVE_ORDER));
        return out;
    }

    /** 设置回调；会立刻用当前列表回调一次，界面不用傻等到下一个信标。 */
    public void setListener(Listener l) {
        listener = l;
        if (l != null) {
            l.onPeersChanged(peers());
        }
    }

    public String nodeId() {
        return nodeId;
    }

    /** ★ 2026-11-04：本机稳定设备主键（信标同名字段）。 */
    public String deviceId() {
        return deviceId;
    }

    /** ★ 2026-11-04：本次安装标识（用于发现"两台真机共用 deviceId"）。 */
    public String instanceId() {
        return instanceId;
    }

    /**
     * 本机信标的原文（诊断报告里贴一行）。
     *
     * <p>为什么值得贴出来：「电脑那边看到我的 id 是空的」这类怀疑，只有把<b>我们自己真正
     * 发出去的字节</b>摆出来才能一次说清 —— 里面有 id、有 audio_port、有多少字节，
     * 不用再靠猜。顺带也能一眼看出信标有没有超协议上限（1200 字节）。
     */
    public String beaconPreview() {
        try {
            byte[] b = buildBeacon();
            String s = new String(b, StandardCharsets.UTF_8);
            return s.length() > 320 ? (s.substring(0, 320) + "…（共 " + b.length + " 字节）")
                    : (s + "（共 " + b.length + " 字节）");
        } catch (Throwable t) {
            return "信标组装失败：" + t;
        }
    }

    public String name() {
        return nodeName;
    }

    /** 改名字后下一个信标就带出去（2 秒内生效）。<b>持久化</b>，重启后还在。 */
    public void setName(String name) {
        if (name == null) {
            return;
        }
        String n = name.trim();
        // 全是空白等于没改（否则列表里会出现一台"没名字"的设备）
        if (n.isEmpty()) {
            return;
        }
        if (n.length() > MAX_NAME_LEN) {
            n = n.substring(0, MAX_NAME_LEN);
        }
        nodeName = n;
        customName = true;
        saveName(appCtx, n);
    }

    /** 这个名字是用户自己改的吗（诊断报告里写清"用户自定义 / 默认"）。 */
    public boolean customName() {
        return customName;
    }

    public int audioPort() {
        return audioPort;
    }

    /** 音频端口如果被占，Engine 会换一个，这里要跟着改，信标里如实写。 */
    public void setAudioPort(int port) {
        if (port > 0) {
            audioPort = port;
        }
    }

    /** ★ 2.42.2：广播端口被占时 Engine 换了一个，同理要如实公布。 */
    public int broadcastPort() {
        return broadcastPort;
    }

    public void setBroadcastPort(int port) {
        if (port > 0 && port != audioPort) {
            broadcastPort = port;
        }
    }

    /** ★ 2.42.3：本机档位（smooth / balanced / high），随信标公布给对端协商。 */
    public String quality() {
        return quality;
    }

    public void setQuality(String value) {
        String q = value == null ? "" : value.trim().toLowerCase();
        if ("smooth".equals(q) || "balanced".equals(q) || "high".equals(q)) {
            quality = q;
        }
    }

    public boolean busy() {
        return busy;
    }

    public void setBusy(boolean b) {
        busy = b;
    }

    /** 本机在局域网里的 IPv4 地址（界面"详情"里显示用）。 */
    public List<String> localIps() {
        return localIps;
    }

    /** ★ 2.31.3：auto / wired / wireless。手机端默认 auto（有 USB 网络共享就优先）。 */
    public void setLinkPreference(String value) {
        String v = value == null ? "" : value.trim().toLowerCase(java.util.Locale.US);
        if ("wired".equals(v) || "wireless".equals(v)) {
            linkPreference = v;
        } else {
            linkPreference = "auto";
        }
    }

    public String linkPreference() {
        return linkPreference;
    }

    /** 实际绑定的发现端口（正常就是 17830）。 */
    public int boundPort() {
        return boundPort;
    }

    /** 设置发现端口；必须在 {@link #start()} 之前调用。 */
    public void setDiscoveryPort(int port) {
        if (port > 0) {
            preferredPort = port;
        }
    }

    public long beaconsSent() {
        return beaconsSent;
    }

    public long beaconsReceived() {
        return beaconsReceived;
    }

    /** ★ 2.31.6：信标尝试轮数（含全部失败的轮次）。 */
    public long beaconRounds() {
        return beaconRounds;
    }

    /** 组播/广播/单播各发出去多少份（哪条通道是通的，一眼可见）。 */
    public long beaconsSentMulticast() {
        return beaconsSentMc;
    }

    public long beaconsSentBroadcast() {
        return beaconsSentBc;
    }

    public long beaconsSentUnicast() {
        return beaconsSentUni;
    }

    /** 自己发的信标绕回来收到几份（>0 就证明本机收组播这条路是通的）。 */
    public long beaconsSelfReceived() {
        return beaconsSelf;
    }

    /** 收到但解析不出信标的帧数 / 版本不对的帧数。 */
    public long badFrames() {
        return beaconsBad;
    }

    public long wrongVersionFrames() {
        return beaconsWrongVersion;
    }

    public String lastBadFrameSample() {
        return lastBadFrameSample;
    }

    /** 最近一轮单播信标发给了几台已知设备。 */
    public int unicastTargets() {
        return unicastTargets;
    }

    /** 成功加入组播组的网卡（空 = 一张都没加进去，只能靠广播）。 */
    public String multicastIfaces() {
        return mcastIfaces;
    }

    public boolean multicastLockHeld() {
        WifiManager.MulticastLock l = mcastLock;
        try {
            return l != null && l.isHeld();
        } catch (Throwable t) {
            return l != null;
        }
    }

    /** ★ 2.31.5：手动添加的电脑地址（去掉重复/空项后保存）。 */
    public void setManualHosts(List<String> hosts) {
        List<String> copy = new ArrayList<String>();
        if (hosts != null) {
            for (String h : hosts) {
                String v = h == null ? "" : h.trim();
                if (!v.isEmpty() && !copy.contains(v)) {
                    copy.add(v);
                }
            }
        }
        manualHosts = copy;
    }

    public List<String> manualHosts() {
        return manualHosts;
    }

    /** 本机所有非回环 IPv4（发现自检那一行用；空表示没有局域网地址）。 */
    public String localIpText() {
        if (localIps.isEmpty()) {
            return "（没有 IPv4 地址）";
        }
        StringBuilder sb = new StringBuilder(64);
        for (String ip : localIps) {
            if (sb.length() > 0) {
                sb.append('、');
            }
            sb.append(ip);
        }
        return sb.toString();
    }

    /** 最近一次收到"自己的"信标距今多久（毫秒）；-1 = 从来没收到过。 */
    public long lastSelfBeaconAgeMs() {
        long t = lastSelfBeaconMs;
        return t <= 0 ? -1 : Math.max(0, SystemClock.elapsedRealtime() - t);
    }

    /** 最近一次收到别人的信标是谁、什么时候（人话）。 */
    public String lastBeaconText() {
        if (lastBeaconFrom.isEmpty()) {
            return "一个别人的信标都没收到";
        }
        return lastBeaconFrom + " " + lastBeaconNote + "，"
                + ageText(lastBeaconAtMs, SystemClock.elapsedRealtime());
    }

    /**
     * 发现层自检（多行，人话）—— 给诊断报告和界面"详情"直接用。
     *
     * <p>为什么值得占报告篇幅：真机上"列表里 0 台设备"可能是好几种完全不同的问题 ——
     * 本机没发出去 / 发出去了对端没收到 / 对端发了我没收到 / 收到了但不是我们的协议 /
     * 收到了但地址走错网卡。以前这些从报告里一个都看不出来，只能猜。
     */
    public String selfCheckText() {
        long now = SystemClock.elapsedRealtime();
        StringBuilder sb = new StringBuilder(640);
        sb.append("信标发  ：组播 ").append(beaconsSentMc)
                .append(" / 广播 ").append(beaconsSentBc)
                .append(" / 单播给已知设备 ").append(beaconsSentUni)
                .append("（本轮 ").append(unicastTargets).append(" 台）\n");
        sb.append("信标收  ：别人的 ").append(beaconsReceived)
                .append(" · 自己绕回来 ").append(beaconsSelf)
                .append(" · 不是我们的 ").append(beaconsBad)
                .append(" · 版本不对 ").append(beaconsWrongVersion).append('\n');
        // ★ 控制消息走的就是这一层（见类注释）：这条数一直不动就说明"请求收听/共享音量"
        //   根本没在路上 —— 上一版把控制消息挂在音频接收器上时，这一点完全看不出来。
        sb.append("控制消息：发 ").append(ctrlSent).append(" · 收 ").append(ctrlReceived)
                .append("（和信标同一条 socket，接收器停着也收得到）");
        if (ctrlLastError != null && ctrlLastError.length() > 0) {
            sb.append("　最后错误：").append(ctrlLastError);
        }
        sb.append('\n');
        sb.append("组播锁  ：").append(multicastLockHeld()
                ? "已持有 ✓" : "没有 ✗（安卓会把组播/广播帧丢掉）").append('\n');
        sb.append("加入组播：").append(mcastIfaces.isEmpty()
                ? "没有网卡加进去 ✗（只能靠广播这一路）" : mcastIfaces).append('\n');
        if (beaconsSelf > 0) {
            sb.append("自检    ：收到过自己的信标 ✓ → 本机收组播这条路是通的（最近 ")
                    .append(ageText(lastSelfBeaconMs, now)).append("）\n");
        } else {
            sb.append("自检    ：从没收到过自己的信标 ✗ → 本机收不到组播/广播。")
                    .append("问题在本机或 AP（Wi-Fi 省电、AP 的 IGMP/客户端隔离），")
                    .append("对方发得再好也没用\n");
        }
        sb.append("最近收到：").append(lastBeaconText()).append('\n');
        sb.append("本机网卡：").append(ifaceText()).append('\n');
        // ★ 节点身份：持久化之后每次启动都一样，电脑端才不会把同一台手机记成好几台。
        sb.append("我的节点 ID：").append(nodeId)
                .append("  ·  device_id：").append(deviceId)
                .append("  ·  instance_id：").append(instanceId)
                .append("（持久化保存，重启不变 ✓）\n");
        if (lastBadFrameSample.length() > 0) {
            sb.append("非信标帧：").append(lastBadFrameSample).append('\n');
        }
        return sb.toString();
    }

    /** 每张网卡一行：名字、IPv4、支不支持组播。判断"是不是走错网卡"用。 */
    private String ifaceText() {
        StringBuilder sb = new StringBuilder(192);
        try {
            Enumeration<NetworkInterface> all = NetworkInterface.getNetworkInterfaces();
            while (all != null && all.hasMoreElements()) {
                NetworkInterface nif = all.nextElement();
                if (!nif.isUp() || nif.isLoopback() || !hasIpv4(nif)) {
                    continue;
                }
                if (sb.length() > 0) {
                    sb.append("；");
                }
                sb.append(nif.getName()).append('(');
                StringBuilder ips = new StringBuilder(24);
                Enumeration<InetAddress> as = nif.getInetAddresses();
                while (as != null && as.hasMoreElements()) {
                    InetAddress a = as.nextElement();
                    if (a instanceof java.net.Inet4Address && !a.isLoopbackAddress()) {
                        if (ips.length() > 0) {
                            ips.append('/');
                        }
                        ips.append(a.getHostAddress());
                    }
                }
                sb.append(ips);
                sb.append(nif.supportsMulticast() ? " 支持组播" : " 不支持组播");
                try {
                    if (nif.isVirtual()) {
                        sb.append(" 虚拟");
                    }
                } catch (Throwable ignored) {
                    // 个别 ROM 不支持这个查询
                }
                sb.append(')');
            }
        } catch (Throwable t) {
            return "读取网卡失败：" + t;
        }
        return sb.length() == 0 ? "没有可用的非回环 IPv4 网卡" : sb.toString();
    }

    /** "3.2 秒前" 这种人话。 */
    private static String ageText(long atMs, long nowMs) {
        if (atMs <= 0) {
            return "从没收到过";
        }
        long d = Math.max(0, nowMs - atMs);
        if (d < 1000) {
            return d + " 毫秒前";
        }
        return String.format(java.util.Locale.US, "%.1f 秒前", d / 1000.0);
    }

    /** 对端地址和本机哪个地址同网段（/24）：判断"是不是走错网卡"最直接的线索。 */
    private String subnetNote(String host) {
        int dot = host.lastIndexOf('.');
        if (dot <= 0) {
            return "（地址格式看不懂）";
        }
        String prefix = host.substring(0, dot + 1);
        for (String ip : localIps) {
            if (ip.startsWith(prefix)) {
                return "（与本机 " + ip + " 同网段 ✓）";
            }
        }
        StringBuilder mine = new StringBuilder(48);
        for (String ip : localIps) {
            if (mine.length() > 0) {
                mine.append('/');
            }
            mine.append(ip);
        }
        return "（不在本机任何网段 ✗ 本机地址："
                + (mine.length() == 0 ? "没有非回环地址" : mine.toString()) + "）";
    }

    /** 一个"不是我们信标"的帧样本：来源 + 长度 + 开头 8 字节 hex + 能打印出来的字符。 */
    private static String sampleFrame(byte[] buf, int len, InetAddress from) {
        int n = Math.min(8, len);
        StringBuilder hex = new StringBuilder(32);
        for (int i = 0; i < n; i++) {
            int v = buf[i] & 0xFF;
            if (v < 16) {
                hex.append('0');
            }
            hex.append(Integer.toHexString(v)).append(' ');
        }
        StringBuilder txt = new StringBuilder(24);
        for (int i = 0; i < Math.min(24, len); i++) {
            int c = buf[i] & 0xFF;
            txt.append((c >= 0x20 && c < 0x7F) ? (char) c : '.');
        }
        return "来自 " + normalizeHost(from) + "，共 " + len + " 字节，开头 " + hex
                + "（可打印：" + txt + "）";
    }

    /** 最近一次错误，空串表示一切正常。 */
    public String lastError() {
        return lastError;
    }

    // ------------------------------------------------------- 发送（信标）线程

    private void txLoop() {
        // 第一件事就是收组播锁：放在这里而不是 start()，同样是为了不占主线程。
        acquireMulticastLock();
        while (running) {
            beaconRounds++;
            try {
                // 网卡地址变了（切 Wi-Fi / 开关热点 / VPN 起来）就必须重开 socket 重新加组，
                // 否则会一直对着旧网卡发，表现就是"换了个 Wi-Fi 就看不见设备了"。
                List<String> now = scanLocalIps();
                if (!now.equals(localIps)) {
                    localIps = now;
                    reopenSocket();
                } else if (sock == null) {
                    ensureSocket();
                }
                MulticastSocket s = sock;
                if (s != null || netBind != null) {
                    sendBeacon(s);
                }
            } catch (Throwable t) {
                // 这里绝不能让线程死掉：Wi-Fi 抖动、厂商 ROM 的奇怪异常都从这儿兜住。
                note("信标发送出错：" + t);
            }
            sleepQuiet(BEACON_INTERVAL_MS);
        }
    }

    private List<Integer> beaconPorts() {
        int sendPort = boundPort > 0 ? boundPort : preferredPort;
        List<Integer> ports = new ArrayList<>(3);
        ports.add(sendPort);
        if (sendPort != Proto.DEFAULT_DISCOVERY_PORT) {
            ports.add(Proto.DEFAULT_DISCOVERY_PORT);
        }
        if (preferredPort > 0 && preferredPort != sendPort
                && preferredPort != Proto.DEFAULT_DISCOVERY_PORT) {
            ports.add(preferredPort);
        }
        return ports;
    }

    /**
     * ★ 2026-12-26：按"本地网络"分别发信标（组播 + 受限广播 + 定向广播），不再只从
     * 一张首选网卡发组播。
     *
     * <p>用户现场：手机用 USB 网络共享连电脑（rndis0），同时/曾经连着 Wi-Fi。旧逻辑把
     * 组播出口钉在得分最高的那张卡（USB）上，Wi-Fi 侧另一台手机永远收不到它的信标；
     * 而非默认网络的广播/单播又没有绑定 Network，会从默认网络出去丢掉。现在每个本地
     * 网络各用自己绑定的 socket 发一份，USB 与 Wi-Fi 两边都能看见它。
     */
    private void sendBeacon(MulticastSocket recvSock) {
        byte[] data = buildBeacon();
        if (data.length > MAX_BEACON_BYTES) {
            Log.w(TAG, "信标 " + data.length + " 字节，超过协议上限 " + MAX_BEACON_BYTES);
        }
        int sent = 0;
        List<Integer> ports = beaconPorts();
        List<NetPick.Face> faces = netBind == null
                ? Collections.<NetPick.Face>emptyList() : netBind.faces(linkPreference);
        boolean multi = !faces.isEmpty();
        if (multi) {
            // ① 组播：每张网络用自己的网卡发一份（组播出口由 setNetworkInterface 指定）。
            for (NetPick.Face face : faces) {
                DatagramSocket ms = sendSocketForFace(face, true);
                if (ms == null) {
                    continue;
                }
                for (int port : ports) {
                    try {
                        ms.send(new DatagramPacket(data, data.length, groupAddress(), port));
                        sent++;
                        beaconsSentMc++;
                    } catch (IOException | RuntimeException ignored) {
                    }
                }
            }
            // ② 广播：受限广播 + 该网络自己的定向广播（用 Network 绑定的 socket，从对的网卡出去）。
            for (NetPick.Face face : faces) {
                DatagramSocket ds = sendSocketForFace(face, false);
                if (ds == null) {
                    continue;
                }
                for (int port : ports) {
                    try {
                        ds.send(new DatagramPacket(data, data.length,
                                InetAddress.getByName("255.255.255.255"), port));
                        sent++;
                        beaconsSentBc++;
                    } catch (IOException | RuntimeException ignored) {
                    }
                    if (face.broadcast != null && !face.broadcast.isEmpty()) {
                        try {
                            ds.send(new DatagramPacket(data, data.length,
                                    InetAddress.getByName(face.broadcast), port));
                            sent++;
                            beaconsSentBc++;
                        } catch (IOException | RuntimeException ignored) {
                        }
                    }
                }
            }
        } else if (recvSock != null) {
            // 兜底：拿不到 ConnectivityManager（老测试/异常环境）时沿用旧的单 socket 发送。
            for (InetSocketAddress target : beaconTargets()) {
                try {
                    recvSock.send(new DatagramPacket(data, data.length,
                            target.getAddress(), target.getPort()));
                    sent++;
                    if (target.getAddress() != null && target.getAddress().isMulticastAddress()) {
                        beaconsSentMc++;
                    } else {
                        beaconsSentBc++;
                    }
                } catch (IOException | RuntimeException e) {
                    // 某一个地址发不出去很正常（比如 /24 广播地址在当前网段不存在），
                    // 只要还有一份发出去就算数，不能因为一个地址失败就放弃整轮。
                }
            }
        }
        // ★ 单播给"已经见过面的设备"。
        //
        // 为什么必须加这一条：安卓 Wi-Fi 在省电模式下会大量丢组播/广播帧（真机实测：
        // 74 秒里对方发了 ~37 轮信标，我们只收到 8 个）。而发现列表 15 秒没信标就把设备
        // 摘掉，于是表现成"设备时有时无、列表里经常是 0 台"。更糟的是对面那台也一样：
        // 它把我们标成"不在线"之后，它的**广播音频就不会发给我们**（电脑端广播路由只发给
        // 在线节点），于是变成"电脑明明在广播，手机一个包都收不到"。
        // 单播帧不会被 AP 的组播过滤丢掉，只要互相见过一次面，这条路就一直通。
        int uni = 0;
        for (String[] target : knownPeerTargets()) {
            int port = Proto.DEFAULT_DISCOVERY_PORT;
            try {
                port = Integer.parseInt(target[1]);
            } catch (Throwable ignored) {
            }
            if (sendBeaconUnicast(target[0], port, data, recvSock)) {
                uni++;
                beaconsSentUni++;
            }
        }
        // 手动添加的电脑：新路径里自动发；旧路径 beaconTargets 已包含，不重复。
        if (multi) {
            for (String host : manualHosts) {
                for (int port : ports) {
                    if (sendBeaconUnicast(host, port, data, recvSock)) {
                        sent++;
                        beaconsSentBc++;
                    }
                }
            }
        }
        unicastTargets = uni;
        if (sent > 0 || uni > 0) {
            beaconsSent++;
        } else {
            note("信标一个都没发出去（Wi-Fi 可能断了）");
        }
    }

    /** 往指定地址发一份信标：优先用目标所属网络绑定的 socket，退回旧接收 socket。 */
    private boolean sendBeaconUnicast(String host, int port, byte[] data, MulticastSocket recvSock) {
        if (host == null || host.isEmpty() || port <= 0) {
            return false;
        }
        DatagramSocket s = null;
        if (netBind != null) {
            NetPick.Face face = netBind.faceForHost(host, linkPreference);
            if (face != null) {
                s = sendSocketForFace(face, false);
            }
        }
        if (s == null) {
            s = recvSock;
        }
        if (s == null) {
            return false;
        }
        try {
            s.send(new DatagramPacket(data, data.length, InetAddress.getByName(host), port));
            return true;
        } catch (IOException | RuntimeException e) {
            return false;
        }
    }

    /** 取（并缓存）某张本地网络的发送 socket；组播用 MulticastSocket，单播/广播用普通 socket。 */
    private DatagramSocket sendSocketForFace(NetPick.Face face, boolean multicast) {
        if (netBind == null || face == null) {
            return null;
        }
        String netKey = face.tag == null ? "0" : Integer.toHexString(face.tag.hashCode());
        String key = (multicast ? "mc:" : "uc:") + face.iface + "|" + face.ip + "/"
                + face.prefix + "|" + netKey;
        synchronized (sendSocketLock) {
            DatagramSocket s = sendSockets.get(key);
            if (s != null && !s.isClosed()) {
                return s;
            }
            sendSockets.remove(key);
            try {
                s = multicast ? netBind.openMulticastForFace(face) : netBind.openForFace(face);
            } catch (Throwable t) {
                sendSocketError = "打开 " + key + " 发送 socket 失败：" + t;
                return null;
            }
            if (s != null) {
                sendSockets.put(key, s);
            }
            return s;
        }
    }

    private void closeSendSockets() {
        synchronized (sendSocketLock) {
            for (DatagramSocket s : sendSockets.values()) {
                closeQuietly(s);
            }
            sendSockets.clear();
        }
    }

    /**
     * 已经见过面的设备地址（单播信标用）：{地址, 端口}。有上限 16 台（局域网里不会有这么多，
     * 防的是被人乱刷撑爆）。
     *
     * <p>端口用对端信标里公布的 {@code disc_port}（端口被占时它可能不是 17830）。
     * 写死默认端口的话，换过端口的那一台就永远收不到我们的单播信标 ——
     * 而那正是"经常丢设备"最容易藏起来的一种原因。
     */
    private List<String[]> knownPeerTargets() {
        List<String[]> out = new ArrayList<>(8);
        synchronized (lock) {
            for (Peer p : peers.values()) {
                String port = String.valueOf(p.discPort > 0
                        ? p.discPort : Proto.DEFAULT_DISCOVERY_PORT);
                // ★ 2026-12-26：同一台设备的 USB / 有线 / Wi-Fi 每条已知地址都单播一份信标，
                // 不能只发 peer.host 那一条（另一条链路可能反过来收不到我们）。
                for (String h : p.knownHosts()) {
                    boolean seen = false;
                    for (String[] t : out) {
                        if (h.equals(t[0])) {
                            seen = true;
                            break;
                        }
                    }
                    if (seen) {
                        continue;
                    }
                    out.add(new String[]{h, port});
                    if (out.size() >= 16) {
                        return out;
                    }
                }
            }
        }
        return out;
    }

    /**
     * 组播一份 + 受限广播一份 + 每个本机 /24 的定向广播一份。
     *
     * <p>★ 2.31.5：端口不是默认 17830 时（被别的 App 占了 / 用户改过），
     * <b>再往默认端口发一份</b> —— 否则对端只监听 17830，永远看不到我们，
     * 也就永远不会按我们信标里的 {@code disc_port} 回单播。
     * 手动添加的电脑同样每轮单播一份，这是路由器挡组播时的兜底。
     */
    private List<InetSocketAddress> beaconTargets() {
        // 必须发到"我们自己实际在听的那个端口"：用户把发现端口改成 47832 后，
        // 还发到默认 17830 的话，对端（同样改成 47832）永远收不到。
        int sendPort = boundPort > 0 ? boundPort : preferredPort;
        List<Integer> ports = new ArrayList<Integer>(3);
        ports.add(sendPort);
        if (sendPort != Proto.DEFAULT_DISCOVERY_PORT) {
            ports.add(Proto.DEFAULT_DISCOVERY_PORT);
        }
        if (preferredPort > 0 && preferredPort != sendPort
                && preferredPort != Proto.DEFAULT_DISCOVERY_PORT) {
            ports.add(preferredPort);
        }
        List<InetSocketAddress> out = new ArrayList<InetSocketAddress>(16);
        for (int port : ports) {
            out.add(new InetSocketAddress(groupAddress(), port));
            // 受限广播：有些 AP 放行这个但不放行组播。
            try {
                out.add(new InetSocketAddress(InetAddress.getByName("255.255.255.255"), port));
            } catch (IOException ignored) {
            }
            // 定向广播（192.168.1.255）：比受限广播更可靠，路由器不会丢。
            // ★ 2.31.7：用网卡自己上报的广播地址（任何前缀长度都正确）；
            //   老写法一律把最后一段替换成 .255，/16、/23 的局域网会发错主机。
            for (String ip : localIps) {
                String bc = localBroadcasts.get(ip);
                if (bc == null || bc.isEmpty()) {
                    int dot = ip.lastIndexOf('.');
                    if (dot <= 0) {
                        continue;
                    }
                    bc = ip.substring(0, dot) + ".255";
                }
                try {
                    out.add(new InetSocketAddress(InetAddress.getByName(bc), port));
                } catch (IOException ignored) {
                }
            }
        }
        // 手动添加的电脑：每轮单播一份（路由器挡组播时的兜底）。
        // ★ 2.31.7：以前只发默认 17830 —— 电脑把发现端口改成别的值时，手动 IP 这条
        //   兜底路完全失效。现在和组播/广播用同一组端口。
        for (String host : manualHosts) {
            for (int port : ports) {
                try {
                    out.add(new InetSocketAddress(InetAddress.getByName(host), port));
                } catch (IOException | RuntimeException ignored) {
                }
            }
        }
        // 去重：同一"地址:端口"只发一份，别因为补端口把流量翻倍。
        List<InetSocketAddress> uniq = new ArrayList<InetSocketAddress>(out.size());
        for (InetSocketAddress sa : out) {
            if (!uniq.contains(sa)) {
                uniq.add(sa);
            }
        }
        return uniq;
    }

    /**
     * 组播组的 InetAddress。只用 IPv4：IPv6 那边地址格式完全不同，
     * 而且安卓在双栈下 joinGroup 容易挑错网卡，局域网场景 IPv4 足够。
     */
    private InetAddress groupAddress() {
        try {
            return InetAddress.getByName(Proto.DISCOVERY_GROUP);
        } catch (IOException e) {
            throw new IllegalStateException("组播地址解析失败", e);
        }
    }

    /**
     * ★ 2026-11-06（Q2）：信标里自报"我现在是在广播还是在点对点送"。
     *
     * <p>为什么加在信标而不只靠 STATS：STATS 只发给"正在送的目标"，切换那一瞬间
     * 电脑可能还拿着上一轮的"点对点"声明，把广播包整条拒收（现场 3512 个）。
     * 信标每 ~2 秒面向全网发一次，电脑端随时能拿到最新、且与身份别名无关。
     */
    private volatile int beaconSendMode = 0;
    private volatile boolean beaconBroadcast = false;

    /** ★ 2026-12-20：「私域」状态变化时更新信标（下一拍 2 秒内广播出去）。 */
    public void setZoneState(int state, boolean mic) {
        setZoneState(state, mic, false, "");
    }

    /** ★ 2026-12-20：服务端模式 —— 同时带私域开关（server）与加入的服务端 nodeId（master）。 */
    public void setZoneState(int state, boolean mic, boolean server, String master) {
        setZoneEx(false, "", state, mic, server, master);
    }

    /** ★ 2.54：域（原私域）—— 域开关 + 模式 + 角色/麦克风 + 私域服务端/所属服务端。 */
    public void setZoneEx(boolean on, String mode, int state, boolean mic, boolean server, String master) {
        String m = mode == null ? "" : mode.trim().toLowerCase(Locale.US);
        if (!"public".equals(m) && !"private".equals(m)) {
            m = "";
        }
        zoneOn = on;
        zoneMode = on ? m : "";
        int s = Math.max(0, Math.min(2, state));
        zoneState = on ? s : 0;
        zoneMic = mic;
        zoneServer = server;
        zoneMaster = master == null ? "" : master.trim();
    }

    public boolean zoneOn() {
        return zoneOn;
    }

    public String zoneMode() {
        return zoneMode == null ? "" : zoneMode;
    }

    /** ★ 2.54.3：设置本机域音量（0~2），下一次信标带出去。 */
    public void setZoneVol(float v) {
        float n = Float.isNaN(v) ? 1f : Math.max(0f, Math.min(2f, v));
        if (Math.abs(n - zoneVol) > 0.0005f) {
            zoneVol = n;
        }
    }

    /** ★ 2026-12-19：Updater 启动/停止本机 APK 分发 HTTP 服务时更新信标里的端口。 */
    public void setUpdatePort(int port) {
        int p = Math.max(0, port);
        if (updatePort != p) {
            updatePort = p;
        }
    }

    /** 引擎在档位/广播/目标变化时调用（幂等；值没变就不动）。 */
    public void setSendState(int mode, boolean broadcast) {
        int m = Math.max(0, Math.min(2, mode));
        if (beaconSendMode != m || beaconBroadcast != broadcast) {
            beaconSendMode = m;
            beaconBroadcast = broadcast;
        }
    }

    private byte[] buildBeacon() {
        try {
            JSONObject o = new JSONObject();
            o.put("wl", 1);
            o.put("id", nodeId);
            // ★ 2026-11-06（Q2）：显式送声身份。老电脑不认识这两个键就忽略，
            //   不会因此改变任何旧行为。
            o.put("send_mode", beaconSendMode);
            o.put("broadcast", beaconBroadcast);
            // ★ 身份层（2026-11-04）：device_id 是合并主键；instance_id 识破"换机搬配置"。
            //   老电脑忽略这两个键，照样按 id 认设备（向后兼容）。
            o.put("device_id", deviceId);
            o.put("instance_id", instanceId);
            // ★ 扩展段能力位：1 = 我能安全解析音频包里多出来的 8 字节 originId/hop。
            //   只有声明了 1，电脑才会发扩展段；没声明就永远收老包。
            o.put("ext", 1);
            o.put("name", nodeName);
            o.put("platform", defaultPlatform());
            o.put("version", APP_VERSION);
            o.put("audio_port", audioPort);
            o.put("broadcast_port", broadcastPort);
            // ★ 2.42.3：性能预算档位。两端不一致时按较低那档协商生效。
            o.put("quality", quality);
            // ★ 2.31.1（#3）：我能解 Opus（Concentus）。老电脑忽略这个键，仍发 PCM。
            // ★ 2.72：同时用电脑端/手机端统一认的键 opus_rx（手机↔手机走 Opus，带宽降 8 倍）。
            o.put("opus", 1);
            o.put("opus_rx", 1);
            o.put("web_port", webPort);
            // ★ 2026-12-19：更新分发口（本机 APK HTTP 服务）；0 时省略，老版本忽略新键。
            if (updatePort > 0) {
                o.put("update_port", updatePort);
            }
            // ★ 2.54：域（原私域）状态（老版本忽略未知键）。
            o.put("zone_on", zoneOn ? 1 : 0);
            o.put("zone_mode", zoneMode == null ? "" : zoneMode);
            o.put("zone_state", zoneState);
            o.put("zone_mic", zoneMic);
            o.put("zone_server", zoneServer ? 1 : 0);
            o.put("zone_master", zoneMaster == null ? "" : zoneMaster);
            o.put("zone_vol", Math.round(zoneVol * 1000f) / 1000.0);
            JSONArray sources = new JSONArray();
            sources.put(item("mic", "麦克风", "mic"));
            o.put("sources", sources);
            JSONArray sinks = new JSONArray();
            sinks.put(item("speaker", "本机扬声器", "render"));
            o.put("sinks", sinks);
            o.put("busy", busy);
            // ★ 控制面能力位（2026-10-15）：1 = "请把控制消息发到我的发现端口"。
            //   恒为 1 —— 这一层的收发本来就是每台节点一直在做的事，没有"有时支持"的中间态。
            //   电脑端的信标里是同一个键（见 audiomixing/net/discovery.py），两边对称。
            o.put("ctl", 1);
            // ★ 2026-11-04（第 9 条）：手机自报**蓝牙身份**。电脑靠它把"同一台手机的
            //   WiFi 卡片"和"蓝牙卡片"合成一个节点（原来的名字 `M332BF-…` 与蓝牙名
            //   `瘾控` 毫无关系，只按 id 永远合不到一起）。取不到就发空串，电脑端不合并。
            o.put("bt_name", localBtName());
            o.put("bt_mac", localBtMac());
            // ★ 「智连」能力位（2026-11-01）：1 = 本机收到 want_listen 时，由**本机自己**
            //   的「智连」开关决定要不要自动收听。电脑端看到它就可以放心把请求发过来，
            //   不必再拿电脑自己的「智连」替手机做决定。
            //   旧版本没有这个键 → 电脑端维持原来的保守做法（只有电脑开了智连才请求）。
            o.put("smart", 1);
            // 我实际绑定的发现端口（被占时可能不是 17830）：对端按它发控制消息，
            // 写死默认端口的话换过端口的那一台就再也收不到。
            o.put("disc_port", boundPort);
            // scope/ts 是电脑端就有的字段，手机也带上，双方解析逻辑就完全对称了。
            o.put("scope", "lan");
            o.put("ts", System.currentTimeMillis() / 1000L);
            return o.toString().getBytes(StandardCharsets.UTF_8);
        } catch (Exception e) {
            // JSON 都是自己塞的常量，真出错也只可能是内存问题；给个最小可解析的信标保命。
            note("信标组装失败：" + e);
            return ("{\"wl\":1,\"id\":\"" + nodeId + "\",\"name\":\"" + nodeName
                    + "\",\"audio_port\":" + audioPort + "}").getBytes(StandardCharsets.UTF_8);
        }
    }

    /** 本机蓝牙名（例如「瘾控」）；没开蓝牙/没权限/没有适配器时返回空串。 */
    private String localBtName() {
        try {
            BluetoothAdapter adapter = BluetoothAdapter.getDefaultAdapter();
            if (adapter == null) return "";
            String name = adapter.getName();
            return name == null ? "" : name.trim();
        } catch (Exception e) {
            return "";
        }
    }

    /** 本机蓝牙 MAC。安卓 6+ 对普通应用一律返回 02:00:00:00:00:00，这种值不发。 */
    private String localBtMac() {
        try {
            BluetoothAdapter adapter = BluetoothAdapter.getDefaultAdapter();
            if (adapter == null) return "";
            String mac = adapter.getAddress();
            if (mac == null || "02:00:00:00:00:00".equals(mac)) return "";
            return mac.trim();
        } catch (Exception e) {
            return "";
        }
    }

    private static JSONObject item(String id, String name, String detail) throws Exception {
        JSONObject o = new JSONObject();
        o.put("id", id);
        o.put("name", name);
        o.put("detail", detail);
        return o;
    }

    // ------------------------------------------------------- 接收（信标）线程

    private void rxLoop() {
        byte[] buf = new byte[RECV_BUF];
        DatagramPacket pkt = new DatagramPacket(buf, buf.length);
        long lastSweep = 0;
        while (running) {
            MulticastSocket s = sock;
            if (s == null) {
                ensureSocket();
                s = sock;
            }
            if (s == null) {
                // ★ 没有 socket 时【也要】走到下面的 sweep：过期清理不能因为"这一下没网"就整段跳过 ——
                //   否则 socket 短暂不可用期间，早就断联的对端会一直留在列表里（用户真机截图：
                //   卡片断联 128 秒还挂在界面上）。睡一下再取新的 socket，线程不能退出。
                sleepQuiet(300);
            } else {
                try {
                    pkt.setLength(buf.length);
                    s.receive(pkt);
                    handleBeacon(buf, pkt.getLength(), pkt.getAddress());
                } catch (SocketTimeoutException te) {
                    // 超时是正常的：用它当心跳顺便做过期清理，省一个专用线程。
                } catch (IOException e) {
                    if (!running) {
                        return;
                    }
                    // socket 被换掉（切网）时会走到这里；睡一下再取新的 socket，线程不能退出。
                    sleepQuiet(100);
                } catch (Throwable t) {
                    note("信标接收出错：" + t);
                    sleepQuiet(100);
                }
            }
            long now = SystemClock.elapsedRealtime();
            if (now - lastSweep >= 1000) {
                lastSweep = now;
                sweep();
            }
            notifyPeers(false);
        }
    }

    private void handleBeacon(byte[] buf, int len, InetAddress from) {
        if (len <= 0 || len > RECV_BUF) {
            return;
        }
        String text = new String(buf, 0, len, StandardCharsets.UTF_8);
        // ★ 同一个 socket 上跑两种包：`"ctl":{…}` = 控制消息（见类注释）。
        //   这一条必须走在信标处理【之前】—— 控制消息没有 id，后面按 id 的那段会直接把它丢掉。
        String ctl = controlBodyOf(text);
        if (ctl != null) {
            String ctlHost = normalizeHost(from);
            if (!ctlHost.isEmpty() && listener != null) {
                ctrlReceived++;
                try {
                    listener.onControl(ctlHost, ctl);
                } catch (Throwable t) {
                    // 回调出问题绝不能连累发现线程：信标那条路还得继续跑。
                    note("控制消息回调出错：" + t);
                }
            }
            return;
        }
        JSONObject o;
        try {
            o = new JSONObject(text);
        } catch (Exception e) {
            // ★ 不是我们的信标（或者是别人家的 UDP 包）。计数 + 留一个样本：
            //   "一个都没收到"和"收到了但都不是我们的"是完全不同的两个问题。
            if (len > 0) {
                beaconsBad++;
                if (lastBadFrameSample.length() == 0) {
                    lastBadFrameSample = sampleFrame(buf, len, from);
                }
            }
            return;
        }
        if (o.optInt("wl", 0) != 1) {
            beaconsWrongVersion++;
            if (lastBadFrameSample.length() == 0) {
                lastBadFrameSample = "wl=" + o.optInt("wl", 0) + "（我们的是 1），" + sampleFrame(buf, len, from);
            }
            return;
        }
        String id = o.optString("id", "");
        if (id.isEmpty()) {
            return;
        }
        if (nodeId.equals(id)) {
            // ★ 自己的信标绕回来了 —— 说明"收组播/广播"这条链路在本机是通的。
            //   这个数一直是 0 就意味着本机根本收不到组播，问题在本机/AP，不在对方。
            beaconsSelf++;
            lastSelfBeaconMs = SystemClock.elapsedRealtime();
            return;   // 自己的信标不能进列表（否则会多出一台"自己"）
        }
        String host = normalizeHost(from);
        if (host.isEmpty()) {
            return;
        }
        beaconsReceived++;
        lastBeaconFrom = o.optString("name", "") + "@" + host
                + (o.optInt("audio_port", 0) > 0 ? (":" + o.optInt("audio_port", 0)) : "");
        lastBeaconAtMs = SystemClock.elapsedRealtime();
        lastBeaconNote = subnetNote(host);

        synchronized (lock) {
            Peer peer = peers.get(id);
            boolean fresh = peer == null;
            if (fresh) {
                peer = new Peer(id);
                peers.put(id, peer);
            }
            // ★ 2026-12-26：不管最终选哪条当主地址，都先记住这条链路（USB/有线/Wi-Fi）。
            peer.rememberHost(host);
            // 一台设备可能同时从 Wi-Fi 和 VPN 隧道发信标：优先留局域网地址，
            // 否则音频会被塞进慢且抖的隧道里（电脑端 address_rank 是同一个道理）。
            if (fresh || hostBetter(host, peer.host)) {
                if (!host.equals(peer.host)) {
                    peer.host = host;
                    dirty = true;
                }
            }
            String name = o.optString("name", "");
            if (!name.isEmpty() && !name.equals(peer.name)) {
                peer.name = name;
                dirty = true;
            }
            String platform = o.optString("platform", "");
            if (!platform.isEmpty()) {
                peer.platform = platform;
            }
            peer.version = o.optString("version", peer.version);
            // ★ 身份层：手机侧也记下对端的 device_id / ext 能力（诊断和日志用；
            //   老电脑没有这些键 → 空串/false，行为不变）。
            peer.deviceId = o.optString("device_id", peer.deviceId);
            peer.instanceId = o.optString("instance_id", peer.instanceId);
            peer.ext = o.optInt("ext", 0) == 1;
            // ★ 2.50：电脑声明能解手机发来的 Opus（老电脑没有这个键 → 继续 PCM16）。
            // ★ 2.72：手机信标历史上写的是 opus:1（能力相同），一并认；否则两台手机之间
            //   永远退回 PCM16 1.5Mbps/路，域内设备一多就把 Wi-Fi 挤爆、听感变差。
            peer.opusRx = o.optInt("opus_rx", 0) == 1 || o.optInt("opus", 0) == 1;
            int ap = o.optInt("audio_port", 0);
            if (ap > 0) {
                peer.audioPort = ap;
            }
            // ★ 2.42.2：对端广播端口。老版本没有这个键 → 0（不向它发广播）。
            peer.broadcastPort = o.optInt("broadcast_port", 0);
            // ★ 2.42.3：对端档位。老版本没有这个键 → 空（协商时按均衡处理）。
            // ★ 2.46.13：档位变化也要触发 onPeersChanged，手机才能跟随电脑的自动升/降档。
            String peerQuality = o.optString("quality", "");
            if (!peerQuality.equals(peer.quality)) {
                peer.quality = peerQuality;
                dirty = true;
            }
            // ★ 2.52.18：电脑主题（手机跟随）；主题变了也要触发 onPeersChanged，
            //   引擎会用 Palette.applyFromPc 套用同一套亮暗/颜色/渐变。
            JSONObject th = o.optJSONObject("theme");
            if (th != null) {
                String tm = th.optString("appearance", "");
                String tb = th.optString("base", "blue");
                boolean tc = th.optBoolean("custom", false);
                String t1 = th.optString("c1", "");
                String t2 = th.optString("c2", "");
                boolean tg = th.optBoolean("gradient", true);
                boolean tf = th.optBoolean("flow", true);
                int tfs = Math.max(2, Math.min(20, th.optInt("flow_speed", 8)));
                String tf1 = th.optString("flow_c1", "");
                String tf2 = th.optString("flow_c2", "");
                long tts = th.optLong("ts", 0L);
                if ("light".equals(tm) || "dark".equals(tm)) {
                    if (!peer.themeSeen || !tm.equals(peer.themeMode) || !tb.equals(peer.themeBase)
                            || tc != peer.themeCustom || !t1.equals(peer.themeC1)
                            || !t2.equals(peer.themeC2) || tg != peer.themeGradient
                            || tf != peer.themeFlow || tfs != peer.themeFlowSpeed
                            || !tf1.equals(peer.themeFlowC1) || !tf2.equals(peer.themeFlowC2)
                            || tts != peer.themeTs) {
                        peer.themeSeen = true;
                        peer.themeTs = tts;
                        peer.themeMode = tm;
                        peer.themeBase = tb;
                        peer.themeCustom = tc;
                        peer.themeC1 = t1;
                        peer.themeC2 = t2;
                        peer.themeGradient = tg;
                        peer.themeFlow = tf;
                        peer.themeFlowSpeed = tfs;
                        peer.themeFlowC1 = tf1;
                        peer.themeFlowC2 = tf2;
                        dirty = true;
                    }
                }
            }
            int wp = o.optInt("web_port", 0);
            if (wp >= 0) {
                peer.webPort = wp;
            }
            // ★ 2026-12-19：更新分发口 / 电脑信标里的手机安装包版本。
            int up = o.optInt("update_port", 0);
            if (up > 0) {
                peer.updatePort = up;
            }
            // ★ 2.54：老版本没有 zone_on / zone_mode → 视为「没打开域」（隐身、不参与、不标记）。
            peer.zoneOn = o.optInt("zone_on", peer.zoneOn ? 1 : 0) == 1;
            String zm = o.optString("zone_mode", peer.zoneMode == null ? "" : peer.zoneMode)
                    .trim().toLowerCase(Locale.US);
            peer.zoneMode = peer.zoneOn && ("public".equals(zm) || "private".equals(zm)) ? zm : "";
            peer.zoneState = Math.max(0, Math.min(2, o.optInt("zone_state", peer.zoneState)));
            peer.zoneMic = o.optBoolean("zone_mic", peer.zoneMic);
            peer.zoneServer = o.optInt("zone_server", peer.zoneServer ? 1 : 0) == 1;
            peer.zoneMaster = o.optString("zone_master", peer.zoneMaster == null ? "" : peer.zoneMaster).trim();
            if (o.has("zone_vol")) {
                double zv = o.optDouble("zone_vol", peer.zoneVol);
                if (!Double.isNaN(zv)) {
                    peer.zoneVol = (float) Math.max(0f, Math.min(2f, zv));
                }
            }
            peer.phoneVersion = o.optString("phone_version", peer.phoneVersion);
            peer.busy = o.optBoolean("busy", false);
            peer.sources = readItems(o.optJSONArray("sources"));
            peer.sinks = readItems(o.optJSONArray("sinks"));
            peer.btNames = readNames(o.optJSONArray("bt"));
            // ★ 控制面协商位：老版本没有这个键 → optInt 给 0 → false，照旧发音频端口。
            //   只认"真的是 1"，对端把 ctl 写成别的东西时一律当不支持（宁可多发一份到
            //   音频端口，也不能因为一个看不懂的字段把控制消息整条丢掉）。
            peer.ctl = o.optInt("ctl", 0) == 1;
            int discPort = o.optInt("disc_port", 0);
            if (discPort > 0) {
                peer.discPort = discPort;
            }
            try {
                String ident = (peer.deviceId != null && !peer.deviceId.isEmpty())
                        ? peer.deviceId : peer.nodeId;
                peer.originId = Proto.originIdOf(ident);
            } catch (Throwable ignored) {
            }
            peer.lastSeen = System.currentTimeMillis();
            peer.seenTick = SystemClock.elapsedRealtime();
            if (fresh) {
                dirty = true;
            }
        }
    }

    /**
     * 这一帧是不是「控制消息的外衣」（{@code {"wl":1,"ctl":{…正文…}}}）？
     * 是就返回 ctl 对象的原文，不是就返回 null。
     *
     * <p><b>为什么用抠字符串、不再解析一遍 JSON</b>：① 这套收发是每 2 秒一轮的热路径，
     * 信标本来就要解析一次，多解析一次纯属浪费；② 解析成对象再序列化回去，等于让
     * JSON 库决定那几个字段写成什么样 —— 而这段正文的读者是 {@code Diagnosis.parse}
     * （手写扫描，按字段名逐个找），写法必须原样保持，不能让库去做归一化。
     *
     * <p>判定规则只有一条：{@code ctl} 后面跟着 <b>对象</b>是控制消息，
     * 跟着<b>数字</b>就是信标的能力位（我们的信标写的就是 {@code "ctl":1}）。
     *
     * <p>单独开成 {@code public static} 是为了让离线门禁能直接断言它（
     * {@code android/tools/BeaconProbe.java}）—— 这条判定错了就是"一边收得到、一边收不到"，
     * 是最难在真机上定位的那类故障。
     */
    public static String controlBodyOf(String text) {
        if (text == null) {
            return null;
        }
        int at = text.indexOf("\"ctl\"");
        if (at < 0) {
            return null;
        }
        int colon = text.indexOf(':', at + 5);
        if (colon < 0) {
            return null;
        }
        int i = colon + 1;
        while (i < text.length() && Character.isWhitespace(text.charAt(i))) {
            i++;
        }
        if (i >= text.length() || text.charAt(i) != '{') {
            return null;      // 是数字（能力位）/ 是别的类型 → 不是控制消息
        }
        int depth = 0;
        boolean inString = false;
        for (int j = i; j < text.length(); j++) {
            char c = text.charAt(j);
            if (inString) {
                if (c == '\\') {
                    j++;                  // 跳过被转义的字符：名字里可能有引号或花括号
                } else if (c == '"') {
                    inString = false;
                }
                continue;
            }
            if (c == '"') {
                inString = true;
            } else if (c == '{') {
                depth++;
            } else if (c == '}') {
                depth--;
                if (depth == 0) {
                    return text.substring(i, j + 1);
                }
            }
        }
        return null;          // 括号不配对（被截断）：当垃圾丢掉，绝不猜
    }

    /**
     * ★ 往某台对端的发现端口发一条控制消息（外衣见类注释）。
     *
     * <p>用户原话（2026-10-15）：「我们设计了同一局域网设备能互相发现。那它本身就是
     * 多个设备都在互相同步数据啊」—— 控制消息就该走这条一直活着的路，
     * 而不是挂在按需启停的音频接收器上。
     *
     * @param bodyJson 原来 T_STATS 那份 JSON 正文（{@code Diagnosis.json(...)} 出来的字节）
     * @return 是否真的发出去了。调用方靠它决定"要不要退回音频端口再发一份" ——
     *         报成功却其实没出去，就等于把消息静默丢掉。
     */
    public boolean sendControl(String bodyJson, String host, int port) {
        if (bodyJson == null || bodyJson.isEmpty() || host == null || host.isEmpty()) {
            return false;
        }
        MulticastSocket s = sock;
        DatagramSocket sendSock = null;
        if (netBind != null) {
            // ★ 2026-12-26：控制消息按目标 IP 所属网络发送（USB 网络共享不是默认网络，
            // 旧代码复用未绑定的 sock 会从 Wi-Fi/蜂窝出去，对端永远收不到请求/统计/邀请）。
            NetPick.Face face = netBind.faceForHost(host, linkPreference);
            if (face != null) {
                sendSock = sendSocketForFace(face, false);
            }
        }
        DatagramSocket target = sendSock != null ? sendSock : s;
        if (target == null) {
            ctrlLastError = "发现层 socket 还没起来，控制消息发不出去";
            return false;
        }
        byte[] data = ("{\"wl\":1,\"ctl\":" + bodyJson + "}").getBytes(StandardCharsets.UTF_8);
        try {
            target.send(new DatagramPacket(data, data.length, InetAddress.getByName(host),
                    port > 0 ? port : Proto.DEFAULT_DISCOVERY_PORT));
        } catch (IOException | RuntimeException e) {
            ctrlLastError = host + ":" + port + " 发不出去：" + e;
            return false;
        }
        ctrlSent++;
        return true;
    }

    /** 这一层收发了多少条控制消息（诊断报告用）。 */
    public long controlsSent() {
        return ctrlSent;
    }

    public long controlsReceived() {
        return ctrlReceived;
    }

    public String controlLastError() {
        return ctrlLastError;
    }

    private static List<String> readItems(JSONArray arr) {
        if (arr == null || arr.length() == 0) {
            return Collections.emptyList();
        }
        List<String> out = new ArrayList<>(arr.length());
        for (int i = 0; i < arr.length(); i++) {
            JSONObject it = arr.optJSONObject(i);
            if (it == null) {
                continue;
            }
            String n = it.optString("name", "");
            out.add(n.isEmpty() ? it.optString("id", "") : n);
        }
        return out;
    }

    /**
     * 读一个<b>纯字符串数组</b>（电脑端信标里的 {@code "bt"}：它的蓝牙设备名列表）。
     *
     * <p>为什么不能复用 {@link #readItems}：那个只认"对象数组"（每条读 {@code name}/{@code id}），
     * 而 {@code bt} 跟 {@code sources}/{@code sinks} 不一样，它是纯字符串 —— 硬套会把每条都读成空。
     * 读不到就当空表（老版本电脑没有这个键）—— 空表含义就是"没名单"，界面直接走 WiFi。
     */
    private static List<String> readNames(JSONArray arr) {
        if (arr == null || arr.length() == 0) {
            return Collections.emptyList();
        }
        List<String> out = new ArrayList<>(arr.length());
        for (int i = 0; i < arr.length(); i++) {
            String n = arr.optString(i, "").trim();
            if (!n.isEmpty()) {
                out.add(n);
            }
        }
        return out;
    }

    /** 摘掉超时设备（15 秒没信标就当它走了）。 */
    private void sweep() {
        long now = SystemClock.elapsedRealtime();
        synchronized (lock) {
            java.util.Iterator<Map.Entry<String, Peer>> it = peers.entrySet().iterator();
            while (it.hasNext()) {
                Peer p = it.next().getValue();
                if (now - p.seenTick > PEER_TIMEOUT_MS) {
                    it.remove();
                    dirty = true;
                    Log.i(TAG, "设备超时移除：" + p);
                }
            }
        }
    }

    /** 把"列表变了"告诉界面；不在锁里回调，避免界面层回调里调 peers() 造成死锁。 */
    private void notifyPeers(boolean force) {
        Listener l = listener;
        if (l == null) {
            return;
        }
        boolean changed;
        synchronized (lock) {
            changed = dirty;
            dirty = false;
        }
        if (!changed && !force) {
            return;
        }
        List<Peer> snapshot = peers();
        try {
            l.onPeersChanged(snapshot);
        } catch (Throwable t) {
            note("回调异常：" + t);   // 界面层的 bug 不能把发现线程带走
        }
    }

    // ------------------------------------------------------------ socket 管理

    // 这里两处都是"故意用旧 API"：
    // · setLoopbackMode 的替代品 DatagramSocket.setOption 要 API 33+，而 minSdk 是 24；
    // · joinGroup(InetAddress) 只在"没有任何网卡支持组播"的兜底分支里走。
    @SuppressWarnings("deprecation")
    private void ensureSocket() {
        if (sock != null) {
            return;
        }
        synchronized (socketLock) {
            if (sock != null || !running) {
                return;
            }
            try {
                MulticastSocket s = new MulticastSocket(null);   // 先不绑，才能先设 reuse
                s.setReuseAddress(true);   // 和电脑端同时开着时也能各收各的
                s.setBroadcast(true);      // 不设这个，广播那份信标会被内核拒掉
                boolean bound = false;
                int wanted = preferredPort > 0 ? preferredPort : Proto.DEFAULT_DISCOVERY_PORT;
                // 先试用户设的端口；自定义端口失败再退回默认（让默认网络的设备还能找到）；
                // 最后 0 = 随便给一个，至少 App 不崩（此时发现基本不可用，界面会显示端口）。
                int[] candidates = wanted == Proto.DEFAULT_DISCOVERY_PORT
                        ? new int[]{wanted, 0}
                        : new int[]{wanted, Proto.DEFAULT_DISCOVERY_PORT, 0};
                for (int port : candidates) {
                    try {
                        s.bind(new InetSocketAddress(port));
                        boundPort = s.getLocalPort();
                        bound = true;
                        break;
                    } catch (IOException e) {
                        note("绑定发现端口 " + port + " 失败：" + e.getMessage());
                    }
                }
                if (!bound) {
                    closeQuietly(s);
                    return;
                }
                s.setTimeToLive(2);   // 只在本网段晃，不往路由器外面跑
                try {
                    // 注意这个 API 的参数是"是否禁用回环"，false 才是允许回环。
                    // 允许回环方便同机双进程自测；自己的信标靠 nodeId 过滤掉。
                    s.setLoopbackMode(false);
                } catch (SocketException ignored) {
                }
                joinGroups(s);
                s.setSoTimeout(500);   // 用超时驱动清理和列表变更通知
                sock = s;
                Log.i(TAG, "发现已启动：端口 " + boundPort + " 组播 " + Proto.DISCOVERY_GROUP
                        + " 本机地址 " + localIps);
            } catch (Throwable t) {
                note("打开发现 socket 失败：" + t);
            }
        }
    }

    /**
     * 加入组播组。逐个网卡尝试而不是 joinGroup(addr) 一把梭：
     * 手机同时有 wlan0 和 rmnet（数据）时，默认网卡可能被选成蜂窝，
     * 那样组播就永远收不到 —— 这是"发现时好时坏"的经典原因。
     */
    @SuppressWarnings("deprecation")
    private void joinGroups(MulticastSocket s) throws IOException {
        InetAddress group = groupAddress();
        InetSocketAddress sa = new InetSocketAddress(group, boundPort);
        NetworkInterface preferred = null;
        int preferredScore = -1;
        int joined = 0;
        StringBuilder joinedNames = new StringBuilder(32);
        Enumeration<NetworkInterface> all = NetworkInterface.getNetworkInterfaces();
        while (all != null && all.hasMoreElements()) {
            NetworkInterface nif = all.nextElement();
            try {
                if (!nif.isUp() || nif.isLoopback() || !nif.supportsMulticast() || !hasIpv4(nif)) {
                    continue;
                }
                s.joinGroup(sa, nif);
                joined++;
                if (joinedNames.length() > 0) {
                    joinedNames.append('/');
                }
                joinedNames.append(nif.getName());
                int score = ifaceScore(nif.getName());
                if (score > preferredScore) {
                    preferredScore = score;
                    preferred = nif;
                }
            } catch (IOException | RuntimeException e) {
                // 某张网卡加不进去（蜂窝网卡常见）不影响其它网卡。
                // ★ 但要记下来："一张都没加进去"和"加进去了但收不到"是两种不同的问题。
                if (joinedNames.length() > 0) {
                    joinedNames.append('/');
                }
                joinedNames.append(nif.getName()).append("失败");
            }
        }
        mcastIfaces = joinedNames.toString();
        if (joined == 0) {
            // 兜底：让系统自己挑默认网卡，总比一条都收不到强。
            s.joinGroup(group);
            mcastIfaces = "（没有网卡能加组播，已回退到默认网卡）" + mcastIfaces;
            note("没有网卡支持组播，已回退到默认网卡（可能只能靠广播发现）");
        }
        if (preferred != null) {
            try {
                s.setNetworkInterface(preferred);   // 发出去的组播也走同一张网卡
            } catch (SocketException ignored) {
            }
        }
    }

    /** ★ 2.31.3：Wi-Fi > 热点 > 有线 > 其它；用户可切成"有线优先"或"Wi-Fi 优先"。 */
    private int ifaceScore(String name) {
        if (name == null) {
            return 0;
        }
        String n = name.toLowerCase(java.util.Locale.US);
        boolean usb = n.startsWith("usb") || n.startsWith("rndis");
        boolean eth = n.startsWith("eth");
        boolean wlan = n.startsWith("wlan") || n.startsWith("swlan") || n.startsWith("ap");
        if ("wireless".equals(linkPreference)) {
            if (wlan) return 6;
            if (usb || eth) return 1;
            return 2;
        }
        // auto / wired：USB 网络共享 > 有线 > Wi-Fi。
        if (usb) return 6;
        if (eth) return 5;
        if (wlan) return 4;
        return 1;
    }

    /** 网卡名的链路类型。usb0/rndis0/eth0 = 有线；wlan0 = Wi-Fi。 */
    private static String ifaceKind(String name) {
        String n = name == null ? "" : name.toLowerCase(java.util.Locale.US);
        if (n.startsWith("usb") || n.startsWith("rndis") || n.startsWith("eth")) {
            return "wired";
        }
        if (n.startsWith("wlan") || n.startsWith("swlan") || n.startsWith("ap")) {
            return "wireless";
        }
        return "other";
    }

    private static boolean hasIpv4(NetworkInterface nif) {
        Enumeration<InetAddress> addrs = nif.getInetAddresses();
        while (addrs != null && addrs.hasMoreElements()) {
            InetAddress a = addrs.nextElement();
            if (a instanceof java.net.Inet4Address && !a.isLoopbackAddress()) {
                return true;
            }
        }
        return false;
    }

    private void reopenSocket() {
        Log.i(TAG, "网卡地址变化，重启发现 socket：" + localIps);
        closeSocket();
        ensureSocket();
    }

    private void closeSocket() {
        MulticastSocket s;
        synchronized (socketLock) {
            s = sock;
            sock = null;
        }
        closeQuietly(s);
        closeSendSockets();
    }

    private static void closeQuietly(MulticastSocket s) {
        if (s != null) {
            try {
                s.close();
            } catch (Throwable ignored) {
            }
        }
    }

    private static void closeQuietly(DatagramSocket s) {
        if (s != null) {
            try {
                s.close();
            } catch (Throwable ignored) {
            }
        }
    }

    // ------------------------------------------------------------------ 杂项

    private void acquireMulticastLock() {
        if (mcastLock != null || appCtx == null) {
            return;
        }
        try {
            WifiManager wm = (WifiManager) appCtx.getSystemService(Context.WIFI_SERVICE);
            if (wm == null) {
                note("拿不到 WifiManager，组播可能被系统丢掉");
                return;
            }
            WifiManager.MulticastLock l = wm.createMulticastLock("audiomixing-discovery");
            // 交给系统做引用计数的话，别的组件一次 release 就把我们的锁放了；
            // 自己管引用计数，stop() 时释放一次即可。
            l.setReferenceCounted(false);
            l.acquire();
            mcastLock = l;
        } catch (Exception e) {
            note("MulticastLock 获取失败：" + e);
        }
    }

    private void releaseMulticastLock() {
        WifiManager.MulticastLock l = mcastLock;
        mcastLock = null;
        if (l != null) {
            try {
                if (l.isHeld()) {
                    l.release();
                }
            } catch (Exception ignored) {
            }
        }
    }

    /** 本机所有非回环 IPv4 地址；★ 2.31.3：按链路偏好排序（USB/有线优先）。 */
    private List<String> scanLocalIps() {
        List<String> out = new ArrayList<>(4);
        Map<String, String> types = new HashMap<>();
        Map<String, Integer> scores = new HashMap<>();
        Map<String, String> broadcasts = new HashMap<>();
        try {
            Enumeration<NetworkInterface> all = NetworkInterface.getNetworkInterfaces();
            while (all != null && all.hasMoreElements()) {
                NetworkInterface nif = all.nextElement();
                try {
                    if (!nif.isUp() || nif.isLoopback()) {
                        continue;
                    }
                    String kind = ifaceKind(nif.getName());
                    int score = ifaceScore(nif.getName());
                    for (InterfaceAddress ia : nif.getInterfaceAddresses()) {
                        InetAddress a = ia.getAddress();
                        if (!(a instanceof java.net.Inet4Address) || a.isLoopbackAddress()) {
                            continue;
                        }
                        String ip = a.getHostAddress();
                        out.add(ip);
                        types.put(ip, kind);
                        scores.put(ip, score);
                        InetAddress bc = ia.getBroadcast();
                        if (bc != null) {
                            broadcasts.put(ip, bc.getHostAddress());
                        }
                    }
                } catch (SocketException ignored) {
                }
            }
        } catch (SocketException e) {
            return Collections.emptyList();
        }
        Collections.sort(out, (a, b) -> {
            int d = Integer.compare(scores.getOrDefault(b, 0), scores.getOrDefault(a, 0));
            return d != 0 ? d : a.compareTo(b);
        });
        localLinkTypes = types;
        localBroadcasts = broadcasts;
        return out;
    }

    /** DatagramPacket 里的地址有时带 "::ffff:" 前缀或 "/"（IPv6 映射），统一成点分十进制。 */
    private static String normalizeHost(InetAddress a) {
        if (a == null) {
            return "";
        }
        String h = a.getHostAddress();
        if (h == null) {
            return "";
        }
        int slash = h.indexOf('/');
        if (slash >= 0) {
            h = h.substring(slash + 1);
        }
        if (h.startsWith("::ffff:")) {
            h = h.substring(7);
        }
        return h;
    }

    /**
     * 这个地址是不是比现有的更好。分数高者胜，同分时后来的赢（对端换 IP 要跟得上）。
     * 判据：私有/链路本地 > 其它；同网段 > 不同网段。
     */
    private boolean hostBetter(String candidate, String current) {
        if (current == null || current.isEmpty()) {
            return true;
        }
        if (candidate.equals(current)) {
            return false;
        }
        return rank(candidate) >= rank(current);
    }

    private int rank(String host) {
        boolean lan = isPrivate(host);
        boolean sameSubnet = false;
        String kind = "";
        for (String ip : localIps) {
            int dot = ip.lastIndexOf('.');
            if (dot > 0 && host.startsWith(ip.substring(0, dot + 1))) {
                sameSubnet = true;
                kind = localLinkTypes.getOrDefault(ip, "");
                break;
            }
        }
        // ★ 2.31.3：有线地址 +2、Wi-Fi +1（无线优先时反过来）。
        //   同一台电脑同时发 Wi-Fi 和 USB 两条信标时，hostBetter 稳定选有线那条。
        int link = 0;
        if ("wireless".equals(linkPreference)) {
            if ("wireless".equals(kind)) link = 2;
            else if ("wired".equals(kind)) link = 1;
        } else {
            if ("wired".equals(kind)) link = 2;
            else if ("wireless".equals(kind)) link = 1;
        }
        return (lan ? 2 : 0) + (sameSubnet ? 1 : 0) + link;
    }

    private static boolean isPrivate(String host) {
        String[] p = host.split("\\.");
        if (p.length != 4) {
            return false;
        }
        try {
            int a = Integer.parseInt(p[0]);
            int b = Integer.parseInt(p[1]);
            if (a == 10 || a == 127 || a == 169 && b == 254) {
                return true;
            }
            if (a == 192 && b == 168) {
                return true;
            }
            return a == 172 && b >= 16 && b <= 31;
        } catch (NumberFormatException e) {
            return false;
        }
    }

    private void note(String msg) {
        lastError = msg;
        Log.w(TAG, msg);
        Listener l = listener;
        if (l != null) {
            try {
                l.onDiscoveryError(msg);
            } catch (Throwable ignored) {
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

    private static void joinQuiet(Thread t) {
        if (t == null || t == Thread.currentThread()) {
            return;   // join 自己会死等，保护一下
        }
        try {
            t.join(1500);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }
}
