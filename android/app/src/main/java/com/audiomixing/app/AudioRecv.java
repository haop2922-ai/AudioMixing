package com.audiomixing.app;

import android.content.Context;
import android.media.AudioAttributes;
import android.media.AudioDeviceInfo;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioTrack;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.SystemClock;
import android.util.Log;

import java.io.IOException;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.SocketTimeoutException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CopyOnWriteArrayList;

/**
 * 接收 + 抖动缓冲 + 混音播放。
 *
 * <p>一个 UDP socket 绑 {@link Proto#DEFAULT_AUDIO_PORT}，收到的每个包按
 * <b>来源 + ssrc</b> 分流到各自的抖动缓冲；播放线程每 10 毫秒从每个流取一帧，
 * 相加（削顶保护）后写进一个 {@link AudioTrack}。多台手机同时"送声音"就是靠这一步混在一起的。
 *
 * <p><b>为什么要有抖动缓冲</b>：Wi-Fi 上包不会匀速到达，早到晚到几十毫秒是常态。
 * 每收到一包就立刻播，晚到的包只能扔掉（咔哒声）；先攒 {@value #DEFAULT_TARGET_MS} 毫秒再匀速播，
 * 抖动就被吸收掉了。代价是固定多这么点延迟 —— 局域网内这个交换很划算。
 *
 * <p><b>丢包为什么用静音补</b>：播放时钟必须匀速往前走。等丢的那一包，
 * 整条流就会卡一下、后面的包全变成"迟到"；直接补一段静音，听感上只是一个极短的凹陷，
 * 而且是可预期的。包真丢了就补静音，包晚到了就按序号放进缓冲（还没播到就还来得及）。
 *
 * <p><b>为什么不做 PING/PONG 时钟对齐</b>：设计文档里的 PING/PONG 是为了算两台设备的时钟偏差。
 * 但接收端现在是"按到达顺序 + 小预缓冲"播放，局域网上时钟偏差远小于 45 毫秒的缓冲目标，
 * 拿它去做播放时刻判断反而会引入新的抖；两端的时钟漂移由"超过目标就丢旧帧"吸收。
 * 协议字段 {@code ts_ns} 照收，用来判断"这包在路上走了多久"。
 *
 * <p><b>不用 Opus</b>：手机端只有 PCM16（见设计文档第三节），收到别的 codec 直接丢并计数，
 * 这样整包 APK 不需要一行 NDK。
 *
 * <p><b>线程</b>：一个收包线程（网络）+ 一个播放线程（音频 + 混音）。
 * 界面线程只读 {@link #stats()} / {@link #peak()}，绝不碰 socket 和 AudioTrack。
 */
public final class AudioRecv {

    private static final String TAG = "AM-AudioRecv";

    /** 一帧的字节数（480 帧 × 2 声道 × 2 字节）。 */
    public static final int FRAME_BYTES = Proto.FRAME_SAMPLES * Proto.CHANNELS * 2;
    /** 抖动缓冲档位基准：90 毫秒。缓冲是"上限"不是"开播门槛"：开播只等 30ms 音频或 15ms 墙钟。 */
    public static final int DEFAULT_TARGET_MS = 90;
    public static final int MIN_TARGET_MS = 30;
    /** ★ 2.49：Wi-Fi 上允许自动加深到 250ms（32 槽 = 320ms 容量，仍留得下丢弃阈值）。 */
    public static final int MAX_TARGET_MS = 250;
    /**
     * ★ 2.49（学习 SonoBus 的 Auto 抖动缓冲）：目标不是写死的，按"实际有没有卡"自动加深。
     * <ul>
     *   <li>出现缺口（该到的包没到）→ 一次 +20ms；一秒内缺口 ≥3 次 → +40ms；</li>
     *   <li>没有缺口但到达抖动持续偏大 → 按 抖动×3 + 30ms 补足（只加不减）；</li>
     *   <li>连续 8 秒既没缺口、抖动也小 → 每 2 秒收 5ms，最终回到档位基准。</li>
     * </ul>
     * 快速加深、缓慢回收，和电脑端 JitterBuffer._adapt 的口径一致，避免来回震荡。
     */
    private static final int AUTO_GROW_MS = 20;
    private static final int AUTO_GROW_FAST_MS = 40;
    /**
     * ★ 2.49.3（用户「2.39 连续间断性音质下降，不如上一版」）：收回 2.39 的激进收敛。
     *
     * <p>2.39 把下限压到「档位基准 - 40ms」并每秒收 10ms，真机上形成震荡：
     * 目标降到 50ms → Wi-Fi 一抖产生缺口 → 加深并垫一段静音 → 干净 3 秒又降回去，
     * 听感就是"每隔几秒音质掉一下"。现在：
     *   · 下限回到档位基准（不再低于它）；
     *   · 干净 5 秒后每秒收 5ms（比 2.38 快，但不会在临界点来回跳）。
     */
    private static final int AUTO_SHRINK_MS = 5;
    private static final long AUTO_SHRINK_AFTER_MS = 5000L;
    private static final long AUTO_TICK_MS = 1000L;
    /** 环形缓冲槽数，必须是 2 的幂（取模只花一次与运算）：32 槽 = 320 毫秒。 */
    private static final int SLOTS = 32;
    private static final int MASK = SLOTS - 1;
    /** 开播预缓冲：攒到 30ms 音频，或从首包起最多等 15ms 墙钟，先到先播。 */
    private static final int PREBUFFER_MS = 30;
    private static final int PREBUFFER_MAX_WAIT_MS = 15;
    /** ★ 2.46.23：一个网络缺口最多用 PLC 补这么多包；更长的断流补出来是瞎猜。 */
    private static final int MAX_CONCEAL_PACKETS = 4;
    /** 缓冲积到"目标 + 25ms"就主动丢帧把延迟拉回来（两端音频时钟有 ppm 级漂移，不校正会越积越多）。 */
    private static final int DROP_ABOVE_EXTRA_MS = 25;
    /** 这么久没有新包就把这条流摘掉（对端关掉了/走了）。 */
    private static final int STREAM_IDLE_MS = 3000;
    /**
     * 浅缓冲下，连续丢几包时"手上没有更新的包"是常态，不能立刻当断流重置。
     * 最后一条包在 200ms 内到达过，就按短缺口补静音、保留播放头；超过才真正重置。
     */
    private static final int GAP_RESET_MS = 200;
    /** 收包缓冲区：一包 28 + 1920 = 1948 字节，4096 留足余量。 */
    private static final int RECV_BUF = 4096;
    /** ★ 2.114（审查第 10 条）：总流数和单设备流数上限，防止伪造来源无限建流。 */
    private static final int MAX_STREAMS = 64;
    private static final int MAX_STREAMS_PER_HOST = 8;
    /** ★ 2.50：丢帧/缺口处的交叉淡化长度（96 帧 = 2ms @48k）。 */
    private static final int SPLICE_FADE_FRAMES = 96;
    private static final float PEAK_DECAY = 0.82f;
    /** PONG 包的 ssrc：固定一个，对端的日志/诊断里好认。 */
    private static final int PONG_SSRC = 0x506F6E67;   // "Pong"

    /**
     * 对端发来的统计包（{@code ptype=7 T_STATS}）回调：两台设备"自己交流"的入口。
     *
     * <p><b>回调跑在收包线程上</b>：实现里只许做"解析 + 存起来"这种微秒级的事
     * （见 {@link Engine} 的实现），绝不能在这里发网络请求或者碰界面。
     * 就算实现里抛了异常也影响不到收包 —— 调用处套了 try/catch。
     */
    public interface StatsListener {
        void onStats(String host, byte[] payload);
    }

    /** 谁想知道对端统计就设进来；为 null 表示不需要（默认）。 */
    private volatile StatsListener statsListener;

    public void setStatsListener(StatsListener l) {
        statsListener = l;
    }

    /**
     * 实际绑定的音频端口和请求值不同时回调。
     *
     * <p>★ 2026-11-02：默认音频端口被别的 App 占用时，原来只记一句日志就退出，
     * 信标里还公布旧端口，对端按旧端口发来的包全丢。现在这里换空闲口重试，
     * 并把实际端口交给 Engine 同步到信标。
     */
    public interface PortListener {
        void onPortChanged(int oldPort, int newPort);
    }

    private volatile PortListener portListener;

    public void setPortListener(PortListener l) {
        portListener = l;
    }

    /** 收包统计，给界面"详情"用。 */
    public static final class Stats {
        public long received;
        public long lost;
        public long late;
        public long duplicates;
        public long badPackets;
        public long filtered;
        public long controls;
        public long recoveries;
        public long trackErrors;
        public int streamCount;
        /** 当前缓冲深度（毫秒，取最大的那条流）。 */
        public int bufferedMs;
        /** 当前**有效**抖动目标（档位基准 + 自动加深）。 */
        public int targetMs;
        /** ★ 2.49：档位给的基准目标，以及自动加深了多少（诊断用来区分"谁把目标调深了"）。 */
        public int baseTargetMs;
        public int autoGrowMs;
        /** ★ 2.49：各流里最大的到达抖动（毫秒，RFC3550 EWMA）。 */
        public float jitterMs;
        /** 混音输出峰值 0~1（不受本机音量滑杆影响）。 */
        public float peak;
        /** ★ 2026-12-30：播放链路诊断：混音限幅系数、AudioTrack 增益与真实路由。 */
        public float mixAgc = 1f;
        public float trackGain = 1f;
        public boolean trackPlaying;
        public boolean preferSpeaker;
        public String preferredDevice = "";
        public String routedDevice = "";
        public List<StreamStats> streams = Collections.emptyList();

        // ── ★ 坏包按原因分类（2026-10-12 真机反馈）──
        // 原来只有一个"坏包 3220"的总数、报告里只解释了其中 49 个，剩下 3171 个只能猜。
        // "有数字没线索"是排查里最难受的状态，所以每一类都单独计数 + 留一个现场样本。
        /** magic 不对：根本不是我们的协议（别人的广播、扫描器、别的 App 的流量）。 */
        public long badMagic;
        /** 版本号不是 1（将来协议升级时能一眼看出来）。 */
        public long badVersion;
        /** 连 28 字节包头都不够（被截断）。 */
        public long badShort;
        /** 是我们的包，但编码不是 PCM16（手机只有 PCM16，Opus/浮点都解不了）。 */
        public long badCodec;
        /** 是我们的 PCM16 包，但负载超过 8 块 × 1920 字节（80ms）。 */
        public long badFrames;
        /** 各类最近一个坏包的现场（人话，直接抄进诊断报告）。 */
        public String lastMagicSample = "";
        public String lastVersionSample = "";
        public String lastShortSample = "";
        public String lastCodecSample = "";
        public String lastFramesSample = "";
        /** 最近见过的编码值（"codec=3(Opus)"）：判断"对面到底用什么编码发的"最直接的证据。 */
        public String lastCodecSeen = "";
        /**
         * ★ 坏包来源前几名（"192.168.0.109 3171 个"）。
         *
         * <p>这一条把"是某一台设备在按我们不懂的方式发"和"整个网段的噪声都在往这个端口灌"
         * 彻底分开 —— 后者通常说明这个端口号被别的软件占了/被扫了。
         */
        public String badBySource = "";
        /**
         * ★ 坏包长度分布前几名（"1948 字节 3171 个"）。
         *
         * <p>长度是最便宜也最有效的"指纹"：<b>1948 字节</b>正好是"28 字节包头 + 480 帧 PCM16"
         * 的长度 —— 如果坏包全是这个长度，那它几乎肯定是一条<b>音频流</b>（只是头不对/编码不对）；
         * 如果长度是 60/200/1200 这种零碎的，那就是网络里别人的杂流量。
         * 有了这一条，"3171 个坏包到底是什么"就不必再猜。
         */
        public String badByLen = "";
        /** ★ 2.114：因总流数/单设备流数/占位表已满而被拒的新流包数。 */
        public long streamsRejected;
        /** ★ 被抑制掉的"同一台设备第 2 条流"的包数（去重生效的证据）。 */
        public long dupRoutePackets;
        /** 其中"内容指纹确认是同一份声音"的包数（>0 = 确认是同一音源从两条路进来）。 */
        public long dupRouteConfirmed;
        /** 现场描述：谁的哪两条 ssrc 在打架。 */
        public String dupRouteText = "";
        /** ★ 2.31.2：被另一个接收器（广播 ↔ 点对点）抑制掉的包数。 */
        public long crossReceiverDup;
        /** 跨接收器抑制的现场描述。 */
        public String crossReceiverText = "";
        /**
         * ★ 对面报的 samples 和负载长度对不上的次数（包照收，不算坏包）。
         * 电脑端历史版本填的是累计帧偏移，就靠这一条看出来。
         */
        public long samplesMismatch;
        /** 这件事最近一次的现场（人话）。 */
        public String lastSamplesNote = "";
        /** ★ 2026-11-04（B 第一阶段）：自回声丢弃 / 超跳丢弃（诊断页要显示）。 */
        public long echoDropped;
        public long hopDropped;

        @Override
        public String toString() {
            String s = "收 " + received + " 丢 " + lost + " 迟到 " + late + " 坏包 " + badPackets
                    + " 流 " + streamCount + " 缓冲 " + bufferedMs + "ms";
            if (echoDropped > 0 || hopDropped > 0) {
                s += " · 自回声丢弃 " + echoDropped + " · 超跳丢弃 " + hopDropped;
            }
            return s;
        }
    }

    /** 单条发送方的状态。 */
    public static final class StreamStats {
        public int ssrc;
        public String host = "";
        public long received;
        public long lost;
        public int bufferedMs;
        public float peak;
        public long ageMs;
        /** ★ 2.49：这一路的到达抖动（毫秒），以及自动加深判定用的缺口数。 */
        public float jitterMs;
        public long gaps;
        /** ★ 2.31.13：用 in-band FEC 补回来的包数 / 用 PLC 补出来的包数。 */
        public long fec;
        public long plc;
    }

    // ══════════════════ ★ 同一台设备只让一条流出声（去重） ══════════════════
    //
    // 为什么必须去重（2026-10-12 真机反馈，用户原话「路由模式和广播模式有些许混淆了」）：
    // 电脑同时开着「广播」和「点对点路由」时，**同一份声音会从两条路各来一份**，而两条路的
    // ssrc 不一样（电脑端 ssrc = crc32(node_id|route_id)），在接收端就是两条独立的流 ——
    // 叠加播放的结果是音量翻倍 + 两路的时序差打架（梳状滤波），听感就是"糊、忽大忽小"。
    //
    // 音频包里没有路由 id（电脑端协议注释写得很清楚：An audio packet carries no route id），
    // 所以接收端没法问"你是哪条路由"。能站得住的判据只有一条：**一台设备同一时刻只播一条流**。
    // 它同时也能兜住"同一个 ssrc 被两个 socket 收到"这种更少见的情况。
    //
    // 代价（必须说清楚，不藏着）：如果某一台设备<b>故意</b>同时给你送两路不同的声音
    //   （比如电脑的系统声音 + 电脑的麦克风），这里只会播其中一路 —— 另一路会被抑制，
    //   并在诊断报告里写明"抑制了谁"。宁可少一路，也不要叠着放把音量翻倍。
    /**
     * ★ 2.31.2：跨接收器共享的“一台设备只播一条流”闸门。
     * 广播接收器和点对点接收器必须用同一份，否则同一台电脑的两条流会叠着播。
     */
    private final HostGate hostGate;
    /** 被另一个接收器抑制掉的包数（跨接收器重复流的直接证据）。 */
    private volatile long crossReceiverDup;
    private volatile String crossReceiverText = "";
    private volatile long streamsRejected;
    /** 被抑制掉的重复流包数 / 其中"内容指纹确认是同一份声音"的包数。 */
    private volatile long dupRoutePackets;
    private volatile long dupRouteConfirmed;
    /** 现场描述（诊断报告直接用）。 */
    private volatile String dupRouteText = "";
    /** 指纹历史：只用来"确认"两条流是不是同一份声音，不参与"是否抑制"的判定。 */
    private static final int FP_HISTORY = 64;
    private static final int FP_WINDOW_MS = 120;
    private final int[] fpValue = new int[FP_HISTORY];
    private final int[] fpSsrc = new int[FP_HISTORY];
    private final String[] fpHost = new String[FP_HISTORY];
    private final long[] fpAt = new long[FP_HISTORY];
    private int fpIdx;

    private final Context appCtx;
    /** 端口不是 final：界面层可以"先建对象、启动时再定端口"（要先探测空闲端口就得这么用）。 */
    private volatile int port;
    private final Object lifeLock = new Object();
    private final Object allowLock = new Object();
    /** 只由收包线程添加；播放线程只做移除，所以用写时复制的列表在热路径上零加锁。 */
    private final CopyOnWriteArrayList<Stream> streams = new CopyOnWriteArrayList<>();
    /** 空 = 全收（还没勾任何人时"打开就能听"）；一旦用户动过开关，就只播明确打开的那些。 */
    private final Map<String, Boolean> allowed = new HashMap<>();
    /**
     * ★ 2.42.2（第 2 条）：本接收器专收广播口（47832）。
     *
     * <p>频道模式跳过 {@link #allowed} 名单 —— 广播和点对点各用各的端口、各判各的，
     * 一条的放行/拒收不会影响另一条。点对点接收器永远不开这个开关。
     */
    private volatile boolean channelMode;
    /** ★ 2026-12-20「私域」：出声档优先把声音送到本机扬声器（即使插着耳机）。 */
    private volatile boolean preferSpeaker;

    public void setPreferSpeaker(boolean on) {
        preferSpeaker = on;
    }

    /**
     * ★ 2.42.3（第 1 条）：旧版本发送方的兼容判据。
     *
     * <p>2.42.2 之后广播走独立端口 47832；但 2.42.1 及更早的电脑仍把广播发到本机 47831。
     * 手机这边如果严格执行「点对点口只认勾过收听的设备」，旧电脑的广播就会被整条拒掉 ——
     * 用户看到的就是「升级手机后听不到旧电脑的广播，而且没有任何提示」。
     *
     * <p>所以由引擎注入一个判据：**只对信标里没有广播端口的旧设备**放行
     * （见 {@code Engine#legacyChannelAllowed}）。新设备永远走 47832，两档隔离不受影响。
     */
    public interface LegacyChannelJudge {
        boolean allow(String host);
    }

    /**
     * ★ 2.60：频道模式的来源准入（私域只收同私域成员；不在私域时不收私域广播）。
     * 只对广播口（{@link #channelMode}）生效，点对点仍走 {@link #allowed} 名单。
     */
    public interface HostJudge {
        boolean allow(String host);
    }

    private volatile HostJudge hostJudge;

    public void setHostJudge(HostJudge judge) {
        hostJudge = judge;
    }

    private boolean channelHostAllowed(String host) {
        HostJudge j = hostJudge;
        if (j == null) {
            return true;
        }
        try {
            return j.allow(host);
        } catch (Throwable t) {
            return false;
        }
    }

    private volatile LegacyChannelJudge legacyChannelJudge;

    public void setLegacyChannelJudge(LegacyChannelJudge judge) {
        legacyChannelJudge = judge;
    }

    private boolean legacyChannelAllowed(String host) {
        LegacyChannelJudge j = legacyChannelJudge;
        if (j == null) {
            return false;
        }
        try {
            return j.allow(host);
        } catch (Throwable t) {
            return false;
        }
    }

    /**
     * ★ 2.42.3（第 1 条）：本接收器**绝不能**占用的端口。
     *
     * <p>点对点接收器（47831）被别的 App 占了时会往后找空闲口，原来会一路找到 47832 ——
     * 那正是广播接收器的端口。两个 socket 都带 SO_REUSEADDR 绑同一个 UDP 口时，
     * 内核只把单播投给其中一个（通常是后绑的那个），于是广播包进到了点对点接收器，
     * 被它按「没勾收听」拒掉：现场表现就是「听广播没声音，但端口确实收到了包」。
     * 所以点对点接收器要把广播口列为禁区，广播接收器同理。
     */
    private volatile int reservedPort;

    private volatile boolean running;
    private Thread rxThread;
    private Thread mixThread;
    private volatile DatagramSocket socket;
    private volatile AudioTrack track;
    private volatile boolean trackPlaying;
    private WifiManager.WifiLock wifiLock;

    /** 有效抖动目标（档位基准 + 自动加深），播放/丢弃都用它。 */
    private volatile int targetMs = DEFAULT_TARGET_MS;
    /** 档位给的基准目标（Engine 按音质档位设置）；自动加深只在这个值之上加。 */
    private volatile int baseTargetMs = DEFAULT_TARGET_MS;
    /** 自动加深了多少毫秒（0 = 还停在档位基准）。 */
    private volatile int autoGrowMs;
    /**
     * ★ 2.49：还需要"垫"几个 10ms 块的静音。
     *
     * <p>手机端是 FIFO 环形缓冲：只把 targetMs 调大并不会让缓冲变深（播放头还是每 10ms
     * 取一帧）。要让自动加深真正生效，必须在加深的瞬间暂停消费几块 —— 收包线程继续收，
     * 播放头原地等，缓冲深度就真的增加了。SonoBus 的 Auto 抖动缓冲同样会在加深时
     * 出现一次短暂顿挫（它的用户手册原文就写了"You might hear some glitches"）。
     */
    private volatile int padTicks;
    /** ★ 2.50：上一块混音输出的最后一帧（-1..1），拼接时用它做交叉淡化起点。 */
    private final float[] lastMixFrame = new float[Proto.CHANNELS];
    private boolean haveLastMix;
    private boolean fadeInAfterPad;
    /** Engine 线程会把它清零（换档位），所以用 volatile。 */
    private volatile long lastAutoTickMs;
    private long autoCleanSinceMs;
    // ★ 2026-11-04（B 第一阶段）：本机 originId（device_id 哈希），用于丢"绕回来的自回声"。
    private volatile int selfOriginId = 0;
    private volatile long echoDropped;
    private volatile long hopDropped;
    private volatile float gain = 1f;
    private volatile float peak;
    /** ★ 2.72：多路混音自动限幅器的当前增益（只有混音线程读写）。 */
    private float mixAgc = 1f;
    private volatile String lastError = "";

    // received,lost,late,dup,bad,filtered,controls,recoveries,
    // 8..12 = ★ 坏包分类：magic / version / 太短 / 编码不是 PCM16 / 帧长不对
    private final long[] counters = new long[16];
    private volatile long trackErrors;
    private int ssrcSeen;
    /**
     * ★ 坏包现场样本的节流表：<b>每一类各自节流</b>。
     *
     * <p>为什么不能用一个全局节流：真机上往往是好几种坏包混在一起（这次就是）。
     * 全局节流会让"先到的那一类"把后面每一类的样本都吞掉 —— 结果报告里只有一类的现场，
     * 剩下的还是只能猜。分开之后每一类都能立刻留下自己的第一条现场。
     */
    private final long[] lastSampleMs = new long[6];
    // ★ 坏包现场样本（收包线程写、界面线程读，所以是 volatile）
    private volatile String lastMagicSample = "";
    private volatile String lastVersionSample = "";
    private volatile String lastShortSample = "";
    private volatile String lastCodecSample = "";
    private volatile String lastFramesSample = "";
    /** 最近见过的编码（"codec=3（Opus…）"）：判断对面用什么编码发的最直接的证据。 */
    private volatile String lastCodecSeen = "";
    /**
     * ★ 对面报的 samples 和负载长度对不上的次数 + 最近一次的现场。
     *
     * <p>这不是错误计数（包照收照播），而是"对方那个字段语义不同"的证据 ——
     * 电脑端历史版本把 samples 填成累计帧偏移，就是靠这两条看出来的。
     */
    private volatile long samplesMismatch;
    private volatile String lastSamplesNote = "";
    /**
     * ★ 坏包按来源 IP 计数（只由收包线程写，读的时候拿 counters 锁）。
     * 上限 8 个来源：局域网里不会有更多，防的是被人乱刷撑爆内存。
     */
    private final Map<String, Long> badBySource = new java.util.LinkedHashMap<>();
    /** ★ 坏包按"整包长度"计数（同一个上限策略：只留最近 8 种长度）。 */
    private final Map<Integer, Long> badByLen = new java.util.LinkedHashMap<>();

    /** 用默认端口 47831。 */
    public AudioRecv() {
        this(null, Proto.DEFAULT_AUDIO_PORT);
    }

    public AudioRecv(int port) {
        this(null, port);
    }

    /**
     * 带 Context 的版本会拿 {@code WifiLock}：不收包的时候 Wi-Fi 会进省电模式，
     * 包被攒到 DTIM 周期才一起送上来，抖动缓冲会被瞬间冲垮（听感就是周期性的卡顿）。
     */
    public AudioRecv(Context context, int port) {
        this(context, port, new HostGate());
    }

    /**
     * ★ 2.31.2：传入和另一个接收器共用的 {@link HostGate}。
     * Engine 给点对点接收器和广播接收器各传同一份，跨端口的重复流才能互相看见。
     */
    public AudioRecv(Context context, int port, HostGate gate) {
        this.appCtx = context == null ? null : context.getApplicationContext();
        this.port = port > 0 ? port : Proto.DEFAULT_AUDIO_PORT;
        this.hostGate = gate == null ? new HostGate() : gate;
    }

    // ------------------------------------------------------------------ 对外

    /** 开始接收并播放（用构造时定的端口）；重复调用无副作用。 */
    public void start() {
        start(port);
    }

    /**
     * 开始接收并播放，并在这里定下端口。
     *
     * <p>建 socket / 建 AudioTrack 都在工作线程里完成，所以这个方法立刻返回 ——
     * 主线程不会被 bind 或者音频设备初始化卡住。
     */
    public void start(int port) {
        synchronized (lifeLock) {
            if (running) {
                return;
            }
            if (port > 0) {
                this.port = port;
            }
            running = true;
            // ★ 2026-12-15：实时音频线程用音频优先级，避免后台/息屏时被普通调度拖住。
            rxThread = new Thread(() -> {
                // ★ 2.72：域内多路 Opus 解码在收包线程里做，提到音频紧急优先级，别被后台限流拖住。
                android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_URGENT_AUDIO);
                rxLoop();
            }, "am-audio-rx");
            mixThread = new Thread(() -> {
                android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_URGENT_AUDIO);
                mixLoop();
            }, "am-audio-mix");
            rxThread.setDaemon(true);
            mixThread.setDaemon(true);
            rxThread.start();
            mixThread.start();
        }
    }

    public void stop() {
        Thread r;
        Thread m;
        synchronized (lifeLock) {
            if (!running && rxThread == null && mixThread == null) {
                return;
            }
            running = false;
            r = rxThread;
            m = mixThread;
            rxThread = null;
            mixThread = null;
        }
        DatagramSocket s = socket;
        if (s != null) {
            s.close();   // 关掉 socket 才能把阻塞在 receive 的线程叫醒
        }
        AudioTrack t = track;
        if (t != null) {
            try {
                t.pause();
                t.flush();
            } catch (Throwable ignored) {
            }
        }
        if (r != null && r != Thread.currentThread()) {
            try {
                r.join(1000);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        }
        if (m != null && m != Thread.currentThread()) {
            try {
                m.join(1500);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        }
        streams.clear();
        hostGate.releaseAll(this);
        releaseTrack();
        releaseWifiLock();
        peak = 0f;
    }

    public boolean isRunning() {
        return running;
    }

    /**
     * 只收听某一台（界面上的「收听」开关）。没勾过任何人时是全收，
     * 这样"打开 App 就出声"；一旦勾过，就只播明确打开的那些，语义清楚不会两头猜。
     */
    public void allow(String host, boolean on) {
        if (host == null || host.isEmpty()) {
            return;
        }
        synchronized (allowLock) {
            allowed.put(host, on);
        }
    }

    /** 清空名单，回到"全收"。 */
    public void clearAllowed() {
        synchronized (allowLock) {
            allowed.clear();
        }
    }

    /** ★ 2.42.2：频道模式 = 这个接收器只收广播口，准入只看「听广播」开关。 */
    public void setChannelMode(boolean on) {
        channelMode = on;
    }

    public boolean isChannelMode() {
        return channelMode;
    }

    /** ★ 2.42.3：换空闲口时跳过这个端口（点对点 ↔ 广播互不抢占）。 */
    public void setReservedPort(int port) {
        reservedPort = port > 0 ? port : 0;
    }

    private boolean isAllowed(String host) {
        synchronized (allowLock) {
            if (allowed.isEmpty()) {
                return true;
            }
            Boolean v = allowed.get(host);
            return v != null && v;
        }
    }

    /**
     * 「我们这一层」的播放增益 0.0~1.0：用 {@code AudioTrack.setVolume}，不动样本（省一次 960 次乘法）。
     *
     * <p>注意它<b>只影响我们这条 AudioTrack</b>，绝不碰系统媒体音量 —— 用户明确要求过：
     * 三层是"系统音量 × 播放器自己的音量 × 我们这一层"，我们只负责最后一层。
     */
    public void setGain(float g) {
        gain = Math.max(0f, Math.min(1f, g));
        AudioTrack t = track;
        if (t != null) {
            try {
                t.setVolume(gain);
            } catch (Throwable ignored) {
            }
        }
    }

    /** {@link #setGain(float)} 的同义词：界面层管这个叫"音量"，名字顺着它更好接。 */
    public void setVolume(float v) {
        setGain(v);
    }

    public float gain() {
        return gain;
    }

    /** 当前**有效**的抖动目标毫秒数（档位基准 + 自动加深）。 */
    public int targetBufferMs() {
        return targetMs;
    }

    /** 档位基准（不含自动加深），给诊断区分"是档位设的"还是"链路逼出来的"。 */
    public int baseTargetBufferMs() {
        return baseTargetMs;
    }

    /** ★ 2026-11-04（B 第一阶段）：本机 originId；和电脑端 Receiver 的 self_origin_id 同义。 */
    public void setSelfOriginId(int originId) {
        this.selfOriginId = originId;
    }

    /**
     * 档位切换时设置基准目标。
     *
     * <p>★ 2.49：只有基准真的变了才清掉自动加深。Engine 每次收到信标都会按档位调一次，
     * 如果每次都清零，链路刚学会"需要更深"就会被下一条信标打回原形，自动加深永远长不起来。
     */
    public void setTargetBufferMs(int ms) {
        int next = Math.max(MIN_TARGET_MS, Math.min(MAX_TARGET_MS, ms));
        if (next != baseTargetMs) {
            baseTargetMs = next;
            autoGrowMs = 0;
            padTicks = 0;
        }
        targetMs = Math.max(MIN_TARGET_MS, Math.min(MAX_TARGET_MS, baseTargetMs + autoGrowMs));
        lastAutoTickMs = 0;   // 下一趟混音立刻重新评估
    }

    public int port() {
        return port;
    }

    /** 混音输出峰值 0~1，界面画总电平用。 */
    public float peak() {
        return peak;
    }

    /** 当前在收的流数量（用来显示"已连接几台"）。 */
    public int streamCount() {
        return streams.size();
    }

    public String lastError() {
        return lastError;
    }

    private static String deviceLabel(AudioDeviceInfo d) {
        if (d == null) {
            return "（无）";
        }
        try {
            CharSequence name = d.getProductName();
            return "type=" + d.getType() + " name=" + (name == null ? "" : name.toString());
        } catch (Throwable t) {
            return "type=" + d.getType();
        }
    }

    /** 收包/丢包/缓冲深度的快照。界面按 10Hz 调也没问题（只在堆上拼一个小对象）。 */
    public Stats stats() {
        Stats st = new Stats();
        synchronized (counters) {
            st.received = counters[0];
            st.lost = counters[1];
            st.late = counters[2];
            st.duplicates = counters[3];
            st.badPackets = counters[4];
            st.filtered = counters[5];
            st.controls = counters[6];
            st.recoveries = counters[7];
            st.badShort = counters[8];
            st.badMagic = counters[9];
            st.badVersion = counters[10];
            st.badCodec = counters[11];
            st.badFrames = counters[12];
            st.echoDropped = echoDropped;
            st.hopDropped = hopDropped;
            // ★ 坏包来源前 3 名：把"某一台在乱发"和"整个网段的噪声"分开。
            if (!badBySource.isEmpty()) {
                java.util.List<Map.Entry<String, Long>> list = new ArrayList<>(badBySource.entrySet());
                list.sort((a, b) -> Long.compare(b.getValue(), a.getValue()));
                StringBuilder bs = new StringBuilder(64);
                for (int i = 0; i < list.size() && i < 3; i++) {
                    if (bs.length() > 0) {
                        bs.append(" · ");
                    }
                    bs.append(list.get(i).getKey()).append(' ').append(list.get(i).getValue()).append(" 个");
                }
                st.badBySource = bs.toString();
            }
            // ★ 长度分布：1948 字节（28 头 + 480 帧 PCM16）= 一条音频流的形状；
            //   零碎长度 = 网络里别人的杂流量。
            if (!badByLen.isEmpty()) {
                java.util.List<Map.Entry<Integer, Long>> list = new ArrayList<>(badByLen.entrySet());
                list.sort((a, b) -> Long.compare(b.getValue(), a.getValue()));
                StringBuilder bs = new StringBuilder(64);
                for (int i = 0; i < list.size() && i < 3; i++) {
                    if (bs.length() > 0) {
                        bs.append(" · ");
                    }
                    bs.append(list.get(i).getKey()).append(" 字节 ").append(list.get(i).getValue()).append(" 个");
                }
                st.badByLen = bs.toString();
            }
        }
        st.lastMagicSample = lastMagicSample;
        st.lastVersionSample = lastVersionSample;
        st.lastShortSample = lastShortSample;
        st.lastCodecSample = lastCodecSample;
        st.lastFramesSample = lastFramesSample;
        st.lastCodecSeen = lastCodecSeen;
        st.streamsRejected = streamsRejected;
        st.dupRoutePackets = dupRoutePackets;
        st.dupRouteConfirmed = dupRouteConfirmed;
        st.dupRouteText = dupRouteText;
        st.crossReceiverDup = crossReceiverDup;
        st.crossReceiverText = crossReceiverText;
        st.samplesMismatch = samplesMismatch;
        st.lastSamplesNote = lastSamplesNote;
        st.trackErrors = trackErrors;
        st.targetMs = targetMs;
        st.baseTargetMs = baseTargetMs;
        st.autoGrowMs = autoGrowMs;
        st.peak = peak;
        st.mixAgc = mixAgc;
        st.trackGain = gain;
        st.trackPlaying = trackPlaying;
        st.preferSpeaker = preferSpeaker;
        try {
            AudioTrack t = track;
            if (t != null) {
                st.preferredDevice = deviceLabel(t.getPreferredDevice());
                st.routedDevice = deviceLabel(t.getRoutedDevice());
            }
        } catch (Throwable ignored) {
        }
        long now = SystemClock.elapsedRealtime();
        List<StreamStats> list = new ArrayList<>(streams.size());
        int maxBuf = 0;
        long streamLost = 0;
        float maxJitter = 0f;
        for (Stream s : streams) {
            StreamStats ss = new StreamStats();
            ss.ssrc = s.ssrc;
            ss.host = s.host;
            ss.received = s.received;
            ss.lost = s.lost;
            ss.bufferedMs = s.depthMs();
            ss.peak = s.peak;
            ss.ageMs = now - s.lastPacketMs;
            ss.jitterMs = s.jitterMs;
            ss.gaps = s.gapTicks;
            ss.fec = s.fecRecovered;
            ss.plc = s.plcFilled;
            if (ss.bufferedMs > maxBuf) {
                maxBuf = ss.bufferedMs;
            }
            if (ss.jitterMs > maxJitter) {
                maxJitter = ss.jitterMs;
            }
            streamLost += s.lost;
            list.add(ss);
        }
        st.streamCount = list.size();
        st.bufferedMs = maxBuf;
        st.jitterMs = maxJitter;
        st.streams = list;
        // 顶部这行原来只报 counters[1]，而真正的"播放时跳过了多少帧"记在每条流里
        // （丢包/补静音/压延迟都算），于是出现过"上面写丢 0、下面写丢 5908"的怪相。
        // 真机排查时这个数字是最关键的线索，必须报真实值。
        if (streamLost > st.lost) {
            st.lost = streamLost;
        }
        return st;
    }

    /**
     * 找一个能用的音频端口（47831 被别的进程占了就换）。
     *
     * <p><b>必须在工作线程调用</b>：它会真的 bind 一次 socket，而安卓禁止主线程碰网络。
     * 只是探测，探完立刻关掉 —— 正式收包由 {@link #start()} 在后台重新绑。
     */
    public static int pickFreePort(int preferred) {
        return pickFreePort(preferred, 0);
    }

    /**
     * ★ 2.42.3：找空闲口时跳过 {@code avoid}（另一档接收器的端口）。
     *
     * @return 找到的端口；一个都没找到返回 -1（调用方必须如实报错）
     */
    public static int pickFreePort(int preferred, int avoid) {
        int start = preferred > 0 ? preferred : Proto.DEFAULT_AUDIO_PORT;
        for (int p = start; p < start + 20 && p < 65535; p++) {
            if (p == avoid) {
                continue;
            }
            try (DatagramSocket probe = new DatagramSocket(null)) {
                probe.setReuseAddress(false);
                probe.bind(new InetSocketAddress(p));
                return p;
            } catch (IOException e) {
                // 被占了，试下一个
            }
        }
        return -1;      // ★ 一个都没找到：调用方必须如实报错，不能假装用的是 preferred
    }

    // -------------------------------------------------------------- 收包线程

    private void rxLoop() {
        acquireWifiLock();
        DatagramSocket s = null;
        IOException lastBindError = null;
        int want = port;
        // 默认端口可能被别的 App 占着：逐個试下一个空闲口（最多 6 次）。
        // 不在这里退出 —— 退出的表现是"界面显示已收听、但 0 个流"，最难查。
        for (int attempt = 0; attempt < 6 && running; attempt++) {
            DatagramSocket cand = null;
            try {
                cand = new DatagramSocket(null);   // 先建不绑，才能先设 reuse/缓冲再绑
                cand.setReuseAddress(true);
                try {
                    cand.setReceiveBufferSize(256 * 1024);   // 一次 GC/调度停顿可能积压几十个包
                } catch (IOException ignored) {
                }
                cand.bind(new InetSocketAddress(want));
                s = cand;
                lastBindError = null;
                if (want != port) {
                    int old = port;
                    port = want;
                    Log.i(TAG, "音频端口 " + old + " 被占用，改用 " + want);
                    PortListener l = portListener;
                    if (l != null) {
                        try {
                            l.onPortChanged(old, want);
                        } catch (Throwable t) {
                            Log.w(TAG, "通知新音频端口失败：" + t);
                        }
                    }
                }
                break;
            } catch (IOException e) {
                lastBindError = e;
                if (cand != null) {
                    try {
                        cand.close();
                    } catch (Throwable ignored) {
                    }
                }
                int next = want + 1;
                int free = pickFreePort(next, reservedPort);
                if (free < 0) {
                    break;
                }
                want = free;
            }
        }
        if (s == null) {
            note("音频端口 " + port + " 打不开（被占用？）：" + lastBindError);
            running = false;
            releaseWifiLock();       // ★ 绑定失败也要放锁，不能把 Wi-Fi 锁留在后台
            return;
        }
        try {
            s.setSoTimeout(500);
        } catch (IOException ignored) {
        }
        socket = s;
        if (running) {
            Log.i(TAG, "开始接收：0.0.0.0:" + port + " 抖动目标 " + targetMs + "ms");
        }
        byte[] buf = new byte[RECV_BUF];
        DatagramPacket p = new DatagramPacket(buf, buf.length);
        try {
            while (running) {
                try {
                    p.setLength(buf.length);
                    s.receive(p);
                    onPacket(buf, p.getLength(), p.getAddress(), p.getPort());
                } catch (SocketTimeoutException te) {
                    // 正常：用超时让循环有机会看到 running 变 false
                } catch (IOException e) {
                    if (!running) {
                        break;
                    }
                    // 网卡抖动时 UDP socket 也可能报错，歇一下继续，绝不能退出线程
                    sleepQuiet(50);
                } catch (Throwable t) {
                    note("收包异常：" + t);
                    sleepQuiet(50);
                }
            }
        } finally {
            try {
                s.close();
            } catch (Throwable ignored) {
            }
            if (socket == s) {
                socket = null;
            }
            Log.i(TAG, "接收结束：" + stats());
        }
    }

    /**
     * ★ 2026-12-26：跨网段域中继 —— 由电脑转发的音频包源 IP 是电脑，但扩展段里保留了
     * 原始设备的 originId。引擎用它把来源映射回真实设备（显示/准入/每设备音量都按真实设备）。
     */
    public interface OriginHostResolver {
        String resolve(int originId, String sourceHost);
    }

    private volatile OriginHostResolver originHostResolver;

    public void setOriginHostResolver(OriginHostResolver resolver) {
        this.originHostResolver = resolver;
    }

    private void onPacket(byte[] buf, int len, InetAddress from, int fromPort) {
        // 来源地址先解析出来：下面每个分支（包括坏包分类）都要用它，只算一次。
        String host = normalizeHost(from);
        // ★ 坏包原因分类（2026-10-12 真机反馈）：只有一个"坏包 3220"的总数查不出任何东西，
        //   所以在丢掉之前先分清"为什么丢"，每一类各留一个现场样本。
        //   注意：这里只是只读地看一眼包头，不改动 Proto（那个类和电脑端逐字节对过）。
        if (len < Proto.HEADER_SIZE) {
            bumpBad(8, host, len);
            sampleBad(1, buf, len, from, "长度 " + len + " 字节，连 28 字节包头都不够");
            return;
        }
        int magic = (buf[0] & 0xFF) | ((buf[1] & 0xFF) << 8);
        if (magic != Proto.MAGIC) {
            bumpBad(9, host, len);
            sampleBad(2, buf, len, from, "magic=0x" + Integer.toHexString(magic)
                    + "（我们的是 0x" + Integer.toHexString(Proto.MAGIC) + "）");
            return;
        }
        int ver = buf[2] & 0xFF;
        if (ver != Proto.VERSION) {
            bumpBad(10, host, len);
            sampleBad(3, buf, len, from, "version=" + ver + "（我们的是 " + Proto.VERSION + "）");
            return;
        }
        Proto.Pkt pkt = Proto.decode(buf, 0, len);
        if (pkt == null) {
            // magic 和版本都对、长度也够，decode 不该返回 null；真出现了也不能掩盖。
            bumpBad(0, host, len);
            sampleBad(0, buf, len, from, "包头能认出来但解码失败");
            return;
        }
        // ★ 2026-11-04（B 第一阶段）防自环，先于任何流/白名单判据：
        //   ① originId == 本机 → 这是自己的声音绕了一圈回来，绝不能播，计数后丢弃；
        //   ② hop > MAX_HOP → 已经在网里转了太多跳，继续传只会放大环。
        //   老电脑没有扩展段（originId=0）→ 两条都不触发，老路径原样。
        if (pkt.type == Proto.T_AUDIO && pkt.originId != 0) {
            if (selfOriginId != 0 && pkt.originId == selfOriginId) {
                echoDropped++;
                if (echoDropped % 50 == 1) {
                    note("丢弃自回声帧（originId == 本机）累计 " + echoDropped + " 个");
                }
                return;
            }
            if (pkt.hop > Proto.MAX_HOP) {
                hopDropped++;
                return;
            }
        }
        if (pkt.type != Proto.T_AUDIO) {
            bump(6);   // PING/PONG/BYE 之类的控制包，先计数
            // ★ 回 PONG：电脑端「测连通」发的是 UDP PING。这里原来只把它记一笔就返回，
            //   于是对手机测连通【必然】超时 —— 用户看到的永远是「没有回应 UDP 探测包」。
            //   协议里 T_PONG 早就定义了，电脑↔电脑那条路也一直在互回（见 rtpaudio 的
            //   _handle），只有手机缺这一段。
            if (pkt.type == Proto.T_PING) {
                replyPong(from, fromPort, pkt.payload);
            }
            // ★ 对端统计（T_STATS=7）：两台设备"自己交流"的唯一入口。对方每 2 秒说一次
            //   "我发了多少、是不是正在发、我收了你多少"，界面据此直接显示是哪一端的问题。
            //
            //   必须放在下面 isAllowed(host) 白名单检查【之前】：统计是双向的 ——
            //   我可能在给它送声音、但并没有勾「收听」它，这种时候同样要收得到它的回话。
            //   （音频包仍然严格走白名单，这里只是控制包的分发。）
            if (pkt.type == Proto.T_STATS) {
                dispatchStats(host, pkt.payload);
            }
            return;
        }
        // ★ 2026-12-26：跨网段中继包（源 IP 是中继电脑）按 originId 还原成真实设备地址。
        //   真实设备直接发来的包也会映射到它自己的 host（结果不变）；映射不到时保持源地址。
        if (pkt.originId != 0 && originHostResolver != null) {
            try {
                String mapped = originHostResolver.resolve(pkt.originId, host);
                if (mapped != null && !mapped.isEmpty()) {
                    host = mapped;
                }
            } catch (Throwable ignored) {
            }
        }
        int plen0 = pkt.payload == null ? 0 : pkt.payload.length;
        // 记下"对面到底用什么编码发的"：这一条比任何猜测都直接（电脑端广播/路由用的是
        // config.codec，默认 pcm_s16，但用户可能改成 opus 或 pcm_f32）。
        if (pkt.codec != Proto.CODEC_PCM_S16 && pkt.codec != Proto.CODEC_OPUS) {
            bumpBad(11, host, len);
            lastCodecSeen = "codec=" + pkt.codec + "（" + codecName(pkt.codec) + "）";
            sampleBad(4, buf, len, from, "编码 " + lastCodecSeen + "，负载 " + plen0
                    + " 字节，samples=" + pkt.samples);
            return;
        }
        if (!channelMode && !isAllowed(host) && !legacyChannelAllowed(host)) {
            bump(5);   // 用户没勾「收听」它（点对点口）；广播口走 channelMode，不看这份名单
            return;
        }
        if (channelMode && !channelHostAllowed(host)) {
            bump(5);   // ★ 2.60：不在同一私域 / 本机未进私域却收到私域广播 → 拒收
            return;
        }
        if (pkt.codec == Proto.CODEC_OPUS) {
            // ★ 2.31.1（#3）：Opus 包先解码，再按 480 帧切块进抖动缓冲。
            Integer busyOpus = acceptStreamFor(host, pkt.ssrc);
            if (busyOpus != null) {
                if (busyOpus.intValue() == HostGate.REJECT_SSRC) {
                    streamsRejected++;
                    return;
                }
                dupRoutePackets++;
                dupRouteText = host + "：ssrc " + Integer.toHexString(busyOpus) + " 正在放，"
                        + "ssrc " + Integer.toHexString(pkt.ssrc) + " 已抑制（同一台设备的第 2 条流，不叠加）";
                return;
            }
            Stream opusStream = streamFor(host, pkt.ssrc);
            if (opusStream == null) {
                return;
            }
            bump(0);
            // ★ 2.49：先如实记下"对面用的是 Opus"，再去解码。解码失败（例如解码器
            //   初始化失败）时诊断报告仍然应该显示 codec=3，而不是停在上一包的编码上。
            lastCodecSeen = "codec=3（Opus，已解码）";
            opusStream.storeOpus(pkt.payload, plen0, pkt.samples,
                    (pkt.flags & Proto.FLAG_SILENCE) != 0, pkt.seq);
            return;
        }
        lastCodecSeen = "codec=2（PCM 16位）";
        int plen = plen0;
        // ★★ 准入判据 = 【负载长度】，不再看 samples ★★
        //
        // 为什么（2026-10-14 跨端字段语义错误，用户报告里的真实数字）：
        //   电脑端 audiomixing/net/rtpaudio.py 把 samples 填成了"累计帧偏移"
        //   （4,924,800 = 480 × 10260），而 Python 接收端根本不读这个字段 ——
        //   所以电脑↔电脑一直没症状；手机端以前严格校验它，于是那些包全部被拒，
        //   表现就是"电脑在放声音、手机一个包都不收"。
        //
        // 新判据（只看负载；PCM16 立体声一包 1920 字节 = 480 帧 = 10ms）：
        //   · plen == 1920 → 收下（标准包）
        //   · plen <  1920 → 收下，尾巴补零（短读早就有这个能力，几毫秒静音听不出来）
        //   · plen >  1920 → ★ 2.31.2：允许最多 8 块（80ms），接收端自己切成 480 帧
        //     一块再进抖动缓冲。2.42.3 的「流畅」档一包 960 帧（3840 字节），原来这里
        //     一律拒收，手机等于全程静音；切成两块后老电脑也能正常播。
        // samples 只作参考：和负载对不上就记一笔、在诊断报告里写人话，绝不因此拒收。
        int chunks = (plen + FRAME_BYTES - 1) / FRAME_BYTES;
        if (chunks > 8) {
            bumpBad(12, host, len);
            sampleBad(5, buf, len, from, "负载 " + plen + " 字节 > 8×" + FRAME_BYTES
                    + " 字节（samples=" + pkt.samples + "）");
            return;
        }
        String smpNote = samplesNote(pkt.samples, plen);
        if (smpNote.length() > 0) {
            samplesMismatch++;
            lastSamplesNote = smpNote;
        }
        // ★ 同一台设备只让一条流出声（见上面那一大段说明）
        Integer busy = acceptStreamFor(host, pkt.ssrc);
        if (busy != null) {
            if (busy.intValue() == HostGate.REJECT_SSRC) {
                streamsRejected++;
                return;
            }
            dupRoutePackets++;
            if (fingerprintSeen(host, pkt.ssrc, pkt.payload, plen)) {
                dupRouteConfirmed++;
            }
            dupRouteText = host + "：ssrc " + Integer.toHexString(busy) + " 正在放，"
                    + "ssrc " + Integer.toHexString(pkt.ssrc) + " 已抑制（同一台设备的第 2 条流，不叠加）";
            return;                      // 不建流、不混音 —— 只播一条
        }
        rememberFingerprint(host, pkt.ssrc, pkt.payload, plen);
        Stream stream = streamFor(host, pkt.ssrc);
        if (stream == null) {
            return;
        }
        // received 的口径 = 真正收下并会播出去的包；被抑制掉的重复流不算在里面
        // （它们单独记在 dupRoutePackets，报告里分开写，免得"收包很多却没声音"这种假象）。
        bump(0);
        boolean silent = (pkt.flags & Proto.FLAG_SILENCE) != 0;
        if (chunks <= 1) {
            stream.store(pkt.seq, pkt.payload, plen, silent);
        } else {
            stream.storeChunks(pkt.seq, pkt.payload, plen, silent);
        }
    }

    /**
     * 这台设备现在允许哪条流出声。
     *
     * @return null = 放行（这台还没有流，或者就是它自己在发）；否则返回<b>正在放</b>的那条流的 ssrc
     *         （调用方据此抑制这一包）。
     */
    private Integer acceptStreamFor(String host, int ssrc) {
        long now = SystemClock.elapsedRealtime();
        Integer cur = hostGate.allow(host, ssrc, this, now);
        if (cur != null) {
            Object owner = hostGate.ownerOf(host);
            if (owner != null && owner != this) {
                crossReceiverDup++;
                crossReceiverText = host + "：另一个接收器正在放 ssrc "
                        + Integer.toHexString(cur) + "，本路已抑制（同一台设备不叠着播）";
            }
        }
        return cur;
    }

    /** 某台设备现在有没有在出声（界面用：显示"实际生效状态"）。 */
    public boolean receivingFrom(String host) {
        if (host == null || host.isEmpty()) {
            return false;
        }
        long now = SystemClock.elapsedRealtime();
        for (Stream s : streams) {
            if (host.equals(s.host) && now - s.lastPacketMs <= 1000) {
                return true;
            }
        }
        return false;
    }

    /**
     * 一小段内容指纹；<b>0 = 静音/太短，不参与比对</b>。
     *
     * <p>为什么静音要排除：静音包的字节几乎一模一样，全都会被判成"同一份声音"，
     * 那这个指标就永远是"确认"，一点信息量都没有。
     */
    private static int fingerprintOf(byte[] buf, int len) {
        if (buf == null || len < 16) {
            return 0;
        }
        int h = 0;
        int peak = 0;
        // 每 24 个样本取一个：够区分内容，又几乎不吃 CPU（一包 40 次循环，100 包/秒）
        for (int i = 0; i + 1 < len; i += 48) {
            int v = (short) ((buf[i] & 0xFF) | ((buf[i + 1] & 0xFF) << 8));
            int a = v < 0 ? -v : v;
            if (a > peak) {
                peak = a;
            }
            h = h * 31 + v;
        }
        return peak < 64 ? 0 : h;
    }

    /** 这个包的内容，是不是"同一台设备另一条流最近发过的同一份声音"。 */
    private boolean fingerprintSeen(String host, int ssrc, byte[] payload, int len) {
        int fp = fingerprintOf(payload, len);
        if (fp == 0) {
            return false;
        }
        long now = SystemClock.elapsedRealtime();
        for (int i = 0; i < FP_HISTORY; i++) {
            if (fpValue[i] == fp && fpSsrc[i] != ssrc && host.equals(fpHost[i])
                    && now - fpAt[i] <= FP_WINDOW_MS) {
                return true;
            }
        }
        return false;
    }

    private void rememberFingerprint(String host, int ssrc, byte[] payload, int len) {
        int fp = fingerprintOf(payload, len);
        if (fp == 0) {
            return;
        }
        fpValue[fpIdx] = fp;
        fpSsrc[fpIdx] = ssrc;
        fpHost[fpIdx] = host;
        fpAt[fpIdx] = SystemClock.elapsedRealtime();
        fpIdx = (fpIdx + 1) % FP_HISTORY;
    }

    /**
     * 描述"对面报的 samples 和负载长度对不上"这件事（人话）；对得上就返回空串。
     *
     * <p>为什么值得单独写一句话：电脑端历史版本把 samples 填成<b>累计帧偏移</b>
     * （用户报告里 4,924,800 = 480 × 10260）。这在真机上看起来像"包全坏了"，
     * 其实只是对方一个字段的语义不同 —— 报告里必须把这件事说清楚，
     * 否则下一个人又会去查"是不是丢包/是不是编码不对"。
     */
    private static String samplesNote(int samples, int plen) {
        int expect = plen / 4;                       // PCM16 立体声：4 字节一帧
        if (samples == expect) {
            return "";
        }
        if (plen == FRAME_BYTES && samples > Proto.FRAME_SAMPLES) {
            return "对面把 samples 填成了累计值（" + samples + "），不影响播放 —— 已按负载长度接收（"
                    + Proto.FRAME_SAMPLES + " 帧/" + FRAME_BYTES + " 字节）";
        }
        return "对面报的 samples=" + samples + " 和负载 " + plen
                + " 字节对不上（按负载算应是 " + expect + " 帧），已按负载长度接收";
    }

    /** 编码的人话名字（和电脑端 proto.CODEC_NAMES 一致，报告里两边对得上）。 */
    private static String codecName(int c) {
        switch (c) {
            case Proto.CODEC_PCM_F32:
                return "PCM 浮点32，手机解不了";
            case Proto.CODEC_PCM_S16:
                return "PCM 16位";
            case Proto.CODEC_OPUS:
                return "Opus，手机解不了";
            default:
                return "未知编码";
        }
    }

    /**
     * 记一个坏包现场。{@code kind}：0=其它 1=太短 2=magic 3=版本 4=编码 5=帧长。
     *
     * <p>为什么要带"开头 16 个字节的十六进制"：3220 个坏包到底是"别人的流量"还是
     * "我们自己的包但参数不对"，看一眼开头就能定性 —— 这是从一个数字变成一条线索的关键。
     * （我们的包头开头一定是 {@code 4c 57 01}；是纯文本的话还能直接认出协议名，比如
     * SSDP 的 "M-SEARCH"、DNS、mDNS 之类。）
     * 另外带来源 IP 和总长度：如果都来自同一个地址，那基本就是某台设备在按我们不懂的方式发。
     */
    private void sampleBad(int kind, byte[] buf, int len, InetAddress from, String why) {
        long now = SystemClock.elapsedRealtime();
        int slot = (kind >= 0 && kind < lastSampleMs.length) ? kind : 0;
        if (now - lastSampleMs[slot] < 500) {
            return;                 // 节流：同一类坏包成灾时不必每个都拼字符串
        }
        lastSampleMs[slot] = now;
        StringBuilder sb = new StringBuilder(128);
        sb.append(why).append("；共 ").append(len).append(" 字节，来自 ")
                .append(normalizeHost(from)).append("，开头 ");
        int n = Math.min(16, len);
        for (int i = 0; i < n; i++) {
            int v = buf[i] & 0xFF;
            if (v < 16) {
                sb.append('0');
            }
            sb.append(Integer.toHexString(v)).append(' ');
        }
        String s = sb.toString();
        switch (kind) {
            case 1:
                lastShortSample = s;
                break;
            case 2:
                lastMagicSample = s;
                break;
            case 3:
                lastVersionSample = s;
                break;
            case 4:
                lastCodecSample = s;
                break;
            case 5:
                lastFramesSample = s;
                break;
            default:
                if (lastMagicSample.length() == 0) {
                    lastMagicSample = s;
                }
        }
    }

    /**
     * 回一个 PONG 给发 PING 的那台设备。
     *
     * <p>为什么必须有：电脑端「测连通」发的是 UDP PING，而安卓这边原来只把它记一笔
     * （{@code bump(6)}）就返回 —— 于是对手机测连通【必然】超时，用户看到的永远是
     * 「没有回应 UDP 探测包」。协议里 {@code T_PONG} 早就定义好了，电脑↔电脑那条路也一直
     * 在互回（见 rtpaudio 的 _handle），只有手机缺这一段。回包里带上收到的 t0，
     * 对端将来可以直接用它算时钟偏差。
     *
     * <p>回给 {@code fromPort} 而不是某个固定端口：电脑端是用一个临时 socket 发的 PING，
     * 来源端口每次都不一样。
     */
    private void replyPong(InetAddress from, int fromPort, byte[] pingPayload) {
        DatagramSocket s = socket;
        if (s == null || from == null) {
            return;
        }
        long now = System.currentTimeMillis() * 1_000_000L;
        long t0 = jsonLong(pingPayload, "t0", 0L);
        Proto.Pkt pong = new Proto.Pkt(Proto.T_PONG);
        pong.ssrc = PONG_SSRC;
        pong.tsNs = now;
        pong.payload = ("{\"t0\":" + t0 + ",\"t1\":" + now + ",\"t2\":" + now + "}")
                .getBytes(java.nio.charset.StandardCharsets.UTF_8);
        byte[] raw = Proto.encode(pong);
        try {
            s.send(new DatagramPacket(raw, raw.length, from, fromPort));
        } catch (Throwable t) {
            note("回 PONG 失败（" + from + ":" + fromPort + "）：" + t);
        }
    }

    /** 从控制包的 JSON 负载里取一个整数字段。只认最简单的那种，不引 JSON 库。 */
    private static long jsonLong(byte[] payload, String key, long fallback) {
        if (payload == null || payload.length == 0) {
            return fallback;
        }
        String s = new String(payload, java.nio.charset.StandardCharsets.UTF_8);
        int i = s.indexOf("\"" + key + "\"");
        int c = i < 0 ? -1 : s.indexOf(':', i);
        if (c < 0) {
            return fallback;
        }
        int j = c + 1;
        while (j < s.length() && (s.charAt(j) == ' ' || s.charAt(j) == '\t')) {
            j++;
        }
        int k = j;
        while (k < s.length() && (s.charAt(k) == '-' || Character.isDigit(s.charAt(k)))) {
            k++;
        }
        if (k == j) {
            return fallback;
        }
        try {
            return Long.parseLong(s.substring(j, k));
        } catch (Throwable t) {
            return fallback;
        }
    }

    /**
     * 把统计包交给监听器。
     *
     * <p><b>为什么整段都套 try/catch</b>：这段跑在收包线程上，而监听器是 {@link Engine} 的代码
     * （里面要解析 JSON）。真机上 Wi-Fi 里什么怪包都有，解析失败一次就可能让"收听"整条链路停摆 ——
     * 外层 rxLoop 虽然也有兜底，但那里 catch 之后会 sleep 50ms，抖动缓冲会被冲垮。
     * 所以宁可在这里丢掉一份统计，也绝不让收包线程受一点影响。
     */
    private void dispatchStats(String host, byte[] payload) {
        StatsListener l = statsListener;
        if (l == null || payload == null || payload.length == 0) {
            return;
        }
        try {
            l.onStats(host, payload);
        } catch (Throwable t) {
            note("对端统计回调异常（已忽略）：" + t);
        }
    }

    /** 只由收包线程调用：找不到就新建一条流。 */
    private Stream streamFor(String host, int ssrc) {
        String key = host + "/" + (ssrc & 0xFFFFFFFFL);
        int hostCount = 0;
        for (Stream s : streams) {
            if (s.key.equals(key)) {
                return s;
            }
            if (host.equals(s.host)) {
                hostCount++;
            }
        }
        if (streams.size() >= MAX_STREAMS || hostCount >= MAX_STREAMS_PER_HOST) {
            streamsRejected++;
            return null;
        }
        Stream s = new Stream(key, host, ssrc);
        s.gain = effGain(host);      // 点对点增益 × 域同步音量 × 本机音量，新流也要带上
        streams.add(s);
        ssrcSeen++;
        Log.i(TAG, "新音频流：" + key);
        return s;
    }

    // -------------------------------------------------------- 播放/混音线程

    private void mixLoop() {
        // 复用同一个混音缓冲：每 10ms 一趟的循环里绝不分配大对象，否则 GC 一停顿就是爆音。
        byte[] mix = new byte[FRAME_BYTES];
        // ★ 2.72：多路混音先在 32 位浮点里相加（不再逐路硬削顶），最后统一软限幅。
        float[] mixF = new float[Proto.FRAME_SAMPLES * Proto.CHANNELS];
        int idleTicks = 0;
        long lastRouteMs = 0L;
        // ★ 2.49（"还是卡"的真根因之一）：原来每趟循环固定"睡 10ms、播 10ms"。
        //   线程调度、write 阻塞、GC 都会让一趟超过 10ms，于是每秒实际只播 90~98 块：
        //   AudioTrack 里的余量被一点点吃光，每隔几百毫秒就欠载一次（听感是周期性"卡一下"）。
        //   现在按**墙钟排程**：到期才播一块，播完把排程推进 10ms；
        //   线程被挂起很久（息屏/后台）时不补放过期音频，直接对齐到现在。
        long nextDueMs = SystemClock.elapsedRealtime();
        while (running) {
            try {
                long now = SystemClock.elapsedRealtime();
                autoAdapt(now);
                if (now < nextDueMs) {
                    // 5ms 粒度足够准，又不会因为 sleep(1) 把 CPU 占满。
                    sleepQuiet(Math.min(5L, nextDueMs - now));
                    continue;
                }
                if (now - nextDueMs > 100) {
                    // 落后超过 100ms：这段时间的声音已经过期，补播只会让人声越走越远。
                    nextDueMs = now;
                }
                Arrays.fill(mix, (byte) 0);
                boolean produced = mixOnce(mix, mixF);
                // ★ 2.75：无线调试采音一开始，系统会把所有媒体改道 remote_submix；
                //   本应用的播放音轨要尽快钉在真实输出上（否则最初 1 秒会被采回去形成回声）。
                long routeEveryMs = ElevatedAdb.isCapturing() ? 200L : 3000L;
                if (now - lastRouteMs >= routeEveryMs) {
                    lastRouteMs = now;
                    AudioTrack routed = track;
                    if (routed != null && appCtx != null) {
                        RealOutput.apply(appCtx, routed, preferSpeaker);
                    }
                }
                if (!produced) {
                    // 没有任何流在播：不写 AudioTrack，省电也省 CPU。
                    idleTicks++;
                    // 500ms 才 pause：短暂的停顿不值得重建 AudioTrack，重建后又要重新预缓冲。
                    if (idleTicks == 50 && trackPlaying) {
                        pauseTrack();
                    }
                    nextDueMs = now;   // 没声音的这段时间不攒"欠账"
                    sleepQuiet(10);
                    continue;
                }
                idleTicks = 0;
                if (!ensurePlaying()) {
                    nextDueMs = SystemClock.elapsedRealtime();
                    sleepQuiet(10);
                    continue;
                }
                AudioTrack t = track;
                if (t == null) {
                    nextDueMs = SystemClock.elapsedRealtime();
                    sleepQuiet(10);
                    continue;
                }
                int w = t.write(mix, 0, FRAME_BYTES);
                if (w < 0) {
                    trackErrors++;
                    if (trackErrors % 20 == 1) {
                        note("AudioTrack.write 失败：" + w + "，尝试重建");
                    }
                    // 后台 30 秒回来、音频设备被别的应用抢走等情况都会走到这里：
                    // 重建一次 AudioTrack 是最省事也最有效的自愈手段。
                    pauseTrack();
                    releaseTrack();
                    nextDueMs = SystemClock.elapsedRealtime();
                } else {
                    // 关键：推进的是"下一块该播的时刻"，不是"这一趟跑完了"。
                    // write 阻塞了多久都没关系 —— 下一趟会按到期情况自然补上。
                    nextDueMs += 10;
                }
            } catch (Throwable t) {
                note("混音线程异常：" + t);
                nextDueMs = SystemClock.elapsedRealtime();
                sleepQuiet(20);
            }
        }
        releaseTrack();
    }

    /**
     * ★ 2.49：自动抖动缓冲（学习 SonoBus 的 Receive Jitter Buffer Auto 模式）。
     *
     * <p>每秒结算一次，只做三件事：
     * <ol>
     *   <li>统计这一秒的"缺口"次数（该到的 10ms 包没到）和各流的到达抖动；</li>
     *   <li>有缺口/抖动偏大 → 加深目标（快，一次 20~40ms，上限 250ms）；</li>
     *   <li>连续 5 秒干净 → 每秒收 5ms，回到档位基准（不收到基准以下）。</li>
     * </ol>
     *
     * <p>为什么按"缺口"而不是"缓冲深度"加深：深度是结果，缺口才是病。
     * 按深度加会自我强化 —— 缓冲一深就永远深，目标被一路顶到上限（电脑端早期踩过这个坑）。
     */
    private void autoAdapt(long now) {
        if (now - lastAutoTickMs < AUTO_TICK_MS) {
            return;
        }
        lastAutoTickMs = now;
        float jitter = 0f;
        long gaps = 0;
        int maxDepth = 0;
        for (Stream s : streams) {
            if (s.jitterMs > jitter) {
                jitter = s.jitterMs;
            }
            gaps += s.takeGapDelta();
            int d = s.depthMs();
            if (d > maxDepth) {
                maxDepth = d;
            }
        }
        int current = baseTargetMs + autoGrowMs;
        int grow = 0;
        if (gaps > 0) {
            grow = gaps >= 3 ? AUTO_GROW_FAST_MS : AUTO_GROW_MS;
            autoCleanSinceMs = 0;
        } else if (jitter >= 12f) {
            // 平均偏离 jitter 是"单包时间轴偏了多少"；缓冲要吸收的是若干个包的连续偏离，
            // 取 ×3 + 30ms（一包余量）作为"这条链路需要多深"的估计。
            int need = Math.round(jitter * 3f) + 30;
            if (need > current) {
                // ★ 一次补到需要的位置（最多 60ms），而不是每秒只加 20ms：
                //   每次加深都要垫一次静音，分 5 次补就是 5 次可听的顿挫；一次补完只顿一次。
                grow = Math.min(60, need - current);
                autoCleanSinceMs = 0;
            }
        }
        if (grow > 0 && autoGrowMs < MAX_TARGET_MS - baseTargetMs) {
            int applied = Math.min(grow, MAX_TARGET_MS - baseTargetMs - autoGrowMs);
            autoGrowMs += applied;
            // ★ 2.49.3：只有"缓冲确实比新目标浅"时才垫静音。
            //   2.39 无条件垫，缓冲本来已经够深时也会硬插一段 → 每加深一次就掉一下。
            int newTarget = baseTargetMs + autoGrowMs;
            int needPad = newTarget - maxDepth - 10;
            if (needPad >= 10) {
                padTicks += Math.max(1, Math.min(6, (needPad + 9) / 10));
            }
        } else if (gaps == 0 && jitter < 12f) {
            // ★ 2.49.3：下限回到档位基准（不再收到基准以下，避免在临界点震荡）。
            if (autoCleanSinceMs == 0) {
                autoCleanSinceMs = now;
            } else if (now - autoCleanSinceMs >= AUTO_SHRINK_AFTER_MS && autoGrowMs > 0) {
                autoGrowMs = Math.max(0, autoGrowMs - AUTO_SHRINK_MS);
                autoCleanSinceMs = now - AUTO_SHRINK_AFTER_MS + 1000L;
            }
        } else {
            autoCleanSinceMs = 0;
        }
        targetMs = Math.max(MIN_TARGET_MS, Math.min(MAX_TARGET_MS, baseTargetMs + autoGrowMs));
    }

    /**
     * 让每条流往前走一帧，并把结果相加到混音缓冲里。
     * 具体每一步都在 {@link Stream#pump} 里（那里加了锁），这里只负责汇总。
     *
     * @return 是否有流在播放（没有的话调用方可以干脆不写 AudioTrack）
     */
    private boolean mixOnce(byte[] mix, float[] mixF) {
        long now = SystemClock.elapsedRealtime();
        // ★ 2.49：自动加深期间先垫几块静音，让 FIFO 真正攒深（见 padTicks 的说明）。
        //   mix 进函数前已经清零，所以这里直接返回就是一块静音。
        if (padTicks > 0) {
            padTicks--;
            // ★ 2.50：进入垫静音前先把上一块的声音淡出 2ms，别从波形中间硬切到 0。
            if (haveLastMix) {
                fadeOutMix(mix);
                haveLastMix = false;
                fadeInAfterPad = true;
            }
            peak *= PEAK_DECAY;
            return true;
        }
        float outPeak = 0f;
        boolean produced = false;
        boolean spliced = false;
        int dropAbove = targetMs + DROP_ABOVE_EXTRA_MS;
        Arrays.fill(mixF, 0f);

        for (Stream s : streams) {
            // 对端走了/断了：摘掉，别留着一个永远不出声的流占混音位置。
            if (now - s.lastPacketMs > STREAM_IDLE_MS) {
                streams.remove(s);
                Log.i(TAG, "音频流超时移除：" + s.key);
                continue;
            }
            if (s.pumpFloat(mixF, now, targetMs, dropAbove) != 0) {
                produced = true;
            }
            if (s.takeSplice()) {
                spliced = true;
            }
            if (s.peak > outPeak) {
                outPeak = s.peak;
            }
        }
        peak = outPeak;
        if (!produced) {
            haveLastMix = false;   // 没有声音了：下次起播从 0 开始，不拿旧波形去淡入
            return false;
        }
        // ★ 2.72：多设备同时出声时，各路样本在 32 位浮点里相加（不再逐路 int16 硬削顶），
        //   叠加超过 0dBFS 时由块级自动限幅（快压慢放）+ 末端软限幅处理：
        //   路数越多，旧实现削顶失真越重，这就是「域内多个设备打开出声音质下降加剧」的直接原因。
        float maxAbs = 0f;
        int n = mixF.length;
        for (int i = 0; i < n; i++) {
            float a = Math.abs(mixF[i]);
            if (a > maxAbs) {
                maxAbs = a;
            }
        }
        float target = maxAbs > 0.98f ? (0.98f / maxAbs) : 1f;
        if (target < mixAgc) {
            mixAgc = Math.max(target, mixAgc * 0.5f);       // 快压（约 20~30ms 到位）
        } else if (mixAgc < target) {
            mixAgc = Math.min(target, mixAgc + 0.03f);      // 慢放（约 330ms）
        }
        for (int i = 0, o = 0; i < n; i++, o += 2) {
            float x = mixF[i] * mixAgc;
            if (x > 0.95f) {
                x = 0.95f + 0.05f * (float) Math.tanh((x - 0.95f) / 0.05f);
            } else if (x < -0.95f) {
                x = -(0.95f + 0.05f * (float) Math.tanh((-x - 0.95f) / 0.05f));
            }
            int v = Math.round(x * 32767f);
            if (v > 32767) {
                v = 32767;
            } else if (v < -32768) {
                v = -32768;
            }
            mix[o] = (byte) v;
            mix[o + 1] = (byte) (v >> 8);
        }
        // ★ 2.50：这一块只要发生过丢帧/缺口/垫静音，就在开头 2ms 与上一块交叉淡化。
        smoothSplice(mix, spliced || fadeInAfterPad);
        fadeInAfterPad = false;
        return true;
    }

    /** ★ 2.50：把上一块混音的最后值在 2ms 内淡到 0（进入垫静音/断流时用）。 */
    private void fadeOutMix(byte[] mix) {
        int n = Math.min(SPLICE_FADE_FRAMES, Proto.FRAME_SAMPLES);
        for (int i = 0; i < n; i++) {
            float k = 1f - (i + 1) / (float) (n + 1);
            int o = i * 4;
            int l = Math.round(lastMixFrame[0] * 32767f * k);
            int r = Math.round(lastMixFrame[1] * 32767f * k);
            mix[o] = (byte) l;
            mix[o + 1] = (byte) (l >> 8);
            mix[o + 2] = (byte) r;
            mix[o + 3] = (byte) (r >> 8);
        }
    }

    /**
     * ★ 2.50：拼接处 2ms 交叉淡化。
     *
     * <p>丢帧/补静音会让波形从任意值瞬间跳到一个新值，听感是一声"咔"；连续发生时
     * 就是"电音/发毛"。这里把上一块输出的最后一帧作为起点，在 2ms 内线性过渡到新块，
     * 能量不变、只抹掉台阶。代价是这 2ms 的内容被混合了一点点，听不出来。
     */
    private void smoothSplice(byte[] mix, boolean splice) {
        if (splice) {
            int n = Math.min(SPLICE_FADE_FRAMES, Proto.FRAME_SAMPLES);
            float oldL = haveLastMix ? lastMixFrame[0] : 0f;
            float oldR = haveLastMix ? lastMixFrame[1] : 0f;
            for (int i = 0; i < n; i++) {
                float k = (i + 1) / (float) (n + 1);
                int o = i * 4;
                int l = (short) ((mix[o] & 0xFF) | ((mix[o + 1] & 0xFF) << 8));
                int r = (short) ((mix[o + 2] & 0xFF) | ((mix[o + 3] & 0xFF) << 8));
                int nl = Math.round(oldL * 32767f * (1f - k) + l * k);
                int nr = Math.round(oldR * 32767f * (1f - k) + r * k);
                if (nl > 32767) {
                    nl = 32767;
                } else if (nl < -32768) {
                    nl = -32768;
                }
                if (nr > 32767) {
                    nr = 32767;
                } else if (nr < -32768) {
                    nr = -32768;
                }
                mix[o] = (byte) nl;
                mix[o + 1] = (byte) (nl >> 8);
                mix[o + 2] = (byte) nr;
                mix[o + 3] = (byte) (nr >> 8);
            }
        }
        int base = (Proto.FRAME_SAMPLES - 1) * 4;
        lastMixFrame[0] = ((short) ((mix[base] & 0xFF) | ((mix[base + 1] & 0xFF) << 8))) / 32768f;
        lastMixFrame[1] = ((short) ((mix[base + 2] & 0xFF) | ((mix[base + 3] & 0xFF) << 8))) / 32768f;
        haveLastMix = true;
    }

    private boolean ensurePlaying() {
        AudioTrack t = track;
        if (t == null) {
            t = openTrack();
            if (t == null) {
                return false;
            }
            track = t;
        }
        if (!trackPlaying) {
            try {
                if (appCtx != null) {
                    // ★ 2.72：无线调试 REMOTE_SUBMIX 采音时，把本应用播放显式路由回真实扬声器/耳机，
                    //   否则系统会把它也切进 remote_submix（本机没声 + 又被采回去形成回声）。
                    // ★ 2.54.18：语音通信流默认走听筒，这里同样固定到真实输出。
                    RealOutput.apply(appCtx, t, preferSpeaker);
                }
                t.setVolume(gain);
                // ★ 2.49：先垫 20ms 静音再 play。AudioTrack 的缓冲是从 0 开始的，
                //   如果先 play 再等混音线程一块一块写，头一两块之间就会欠载一次
                //   （听感是每次开始收听/断流恢复时"哒"一下）。垫完再播，起播就是稳的。
                byte[] lead = new byte[FRAME_BYTES * 2];
                t.write(lead, 0, lead.length);
                t.play();
                trackPlaying = true;
            } catch (Throwable e) {
                note("AudioTrack.play 失败：" + e);
                releaseTrack();
                return false;
            }
        }
        return true;
    }

    private void pauseTrack() {
        AudioTrack t = track;
        if (t != null) {
            try {
                t.pause();
                t.flush();   // 把停下来这段时间的旧数据丢掉，恢复时才不会放出一段"过去的声音"
            } catch (Throwable ignored) {
            }
        }
        trackPlaying = false;
    }

    /**
     * ★ 2.54.18：本应用播放「对端/域传来的声音」用的音频属性。
     *
     * <p>保持 {@code USAGE_MEDIA}（STREAM_MUSIC）。实测 realme：STREAM_ACCESSIBILITY
     * 被 ColorOS 别名到 STREAM_MUSIC；语音通信/闹钟/助理等独立流活跃时，系统音量键会
     * 优先调那条流（而不是媒体流）——都会让音量键脱离「送声增益」语义。因此接收播放
     * 必须留在媒体流上，靠 Elevated 采音（REMOTE_SUBMIX）期间把本机播放固定到真实输出，
     * 由系统按设备区分媒体音量（远程虚拟输出 vs 扬声器/耳机），实现 2.75 已验证的旧特性。
     */
    static AudioAttributes playbackAttributes(Context ctx) {
        return new AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                .build();
    }

    private AudioTrack openTrack() {
        try {
            int minBuf = AudioTrack.getMinBufferSize(Proto.SAMPLE_RATE,
                    AudioFormat.CHANNEL_OUT_STEREO, AudioFormat.ENCODING_PCM_16BIT);
            if (minBuf <= 0) {
                minBuf = FRAME_BYTES * 4;
            }
            // 缓冲留 4 帧（40ms）再加系统最小值：抖动由我们自己的缓冲吸收，
            // AudioTrack 这层只是给线程调度留余量。★ 2026-12-15：原来只留 2 帧，
            // 后台/息屏时线程被调度得稀，20ms 余量不够，Wi-Fi 一抖就欠载（听感"卡一下"）。
            int bufBytes = Math.max(minBuf, FRAME_BYTES * 4);
            AudioFormat fmt = new AudioFormat.Builder()
                    .setSampleRate(Proto.SAMPLE_RATE)
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_STEREO)
                    .build();
            AudioAttributes attrs = playbackAttributes(appCtx);
            AudioTrack.Builder b = new AudioTrack.Builder()
                    .setAudioAttributes(attrs)
                    .setAudioFormat(fmt)
                    .setBufferSizeInBytes(bufBytes)
                    .setTransferMode(AudioTrack.MODE_STREAM);
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                // 能走快速混音通道就走；厂商不给也无所谓，只是延迟略大。
                b.setPerformanceMode(AudioTrack.PERFORMANCE_MODE_LOW_LATENCY);
            }
            AudioTrack t = b.build();
            if (t.getState() != AudioTrack.STATE_INITIALIZED) {
                note("AudioTrack 初始化失败（没有可用输出设备？）");
                try {
                    t.release();
                } catch (Throwable ignored) {
                }
                return null;
            }
            if (appCtx != null) {
                // ★ 2.72 / 2.54.18：显式选真实输出 —— 高优先级：避免被 REMOTE_SUBMIX 改道/采回；
                //   语音通信流默认走听筒，也必须靠这一步固定到耳机（有耳机）或扬声器（没耳机）。
                //   preferSpeaker=true（域里没戴耳机）→ 扬声器；false → 有耳机/蓝牙就选它，否则扬声器。
                boolean pinned = RealOutput.apply(appCtx, t, preferSpeaker);
                if (!pinned && preferSpeaker && Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                    try {
                        AudioManager am = (AudioManager)
                                appCtx.getSystemService(Context.AUDIO_SERVICE);
                        if (am != null) {
                            for (android.media.AudioDeviceInfo dev :
                                    am.getDevices(AudioManager.GET_DEVICES_OUTPUTS)) {
                                if (dev.getType() == android.media.AudioDeviceInfo.TYPE_BUILTIN_SPEAKER) {
                                    t.setPreferredDevice(dev);
                                    break;
                                }
                            }
                        }
                    } catch (Throwable ignored) {
                    }
                }
            }
            Log.i(TAG, "AudioTrack 就绪：缓冲 " + bufBytes + " 字节");
            return t;
        } catch (Throwable e) {
            note("AudioTrack 创建失败：" + e);
            return null;
        }
    }

    private void releaseTrack() {
        AudioTrack t = track;
        track = null;
        trackPlaying = false;
        if (t != null) {
            try {
                t.pause();
            } catch (Throwable ignored) {
            }
            try {
                t.flush();
            } catch (Throwable ignored) {
            }
            try {
                t.release();
            } catch (Throwable ignored) {
            }
        }
    }

    // ------------------------------------------------------------------ 内部

    /**
     * 一条发送方的抖动缓冲。
     *
     * <p>结构是一个 32 槽的环形数组，槽位下标就是 {@code seq & 31}：
     * {@code nextSeq} 是"下一个要播的序号"，收到的包按它到 {@code nextSeq} 的距离落槽；
     * 落在过去（已播过）的直接丢并计入迟到，超前的放进槽里等播放线程来取。
     * 这样写比维护一个有序 map 快得多，而且播放路径上完全不分配内存。
     *
     * <p><b>锁</b>：收包线程和播放线程都要碰 {@code nextSeq/filled}，所以这几个字段统一用
     * {@code synchronized(this)} 保护（每 10 毫秒抢一次、临界区只有几百纳秒，代价可以忽略）。
     * 统计字段用 volatile：界面线程会无锁读它们画电平条。
     */
    private final class Stream {
        final String key;
        final String host;
        final int ssrc;
        /** ★ 2.31.1（#3）：Opus 解码器（每路一个，状态不能混用）；null = 还没收到过 Opus。 */
        OpusPcmDecoder opus;
        int opusSeq;
        /** ★ 2.46.23：上一包的**网络序号**和帧长，用来发现丢包并按正确帧长补 FEC/PLC。 */
        int lastOpusSeq = -1;
        int lastOpusFrames = Proto.FRAME_SAMPLES;
        long fecRecovered;
        long plcFilled;
        String opusError = "";
        int codec = -1;
        final byte[][] slots = new byte[SLOTS][FRAME_BYTES];
        final boolean[] filled = new boolean[SLOTS];

        int nextSeq = -1;
        int highestSeq = 0;
        boolean playing;
        long prebufStartMs;
        volatile long lastPacketMs = SystemClock.elapsedRealtime();
        volatile long received;
        volatile long lost;
        volatile long late;
        volatile long dup;
        volatile float peak;
        /** ★ 这一路自己的增益（"我听它的"滑杆，1.0 = 原样）。由界面线程改、收包线程读。 */
        volatile float gain = 1f;
        /**
         * ★ 2.49：到达抖动（RFC3550 口径的 EWMA：|到达间隔 − 序号间隔| / 16）。
         *
         * <p>只统计真实网络包（PCM16）。Opus 是一包解码成多个 10ms 块，块与块之间
         * 没有网络意义，拿它算抖动会得到一个恒定的 10ms 假值。
         */
        volatile float jitterMs;
        private int lastArrivalSeq = -1;
        private long lastArrivalMs;
        /** 播放时"该到的包没到"的累计次数；自动加深只认这个，不认主动丢帧。 */
        volatile long gapTicks;
        /** 自动调参上次读到的缺口数（只有混音线程读写）。 */
        private long gapSeenByAuto;
        /**
         * ★ 2.50：这一 block 是否发生了"拼接"（丢帧/缺口/断流恢复）。
         * 外层混音据此在拼接处做 2ms 交叉淡化，避免波形硬切产生"咔/电音"。
         */
        private boolean spliced;

        /** 混音线程取一次并清掉拼接标记。 */
        boolean takeSplice() {
            boolean v = spliced;
            spliced = false;
            return v;
        }

        Stream(String key, String host, int ssrc) {
            this.key = key;
            this.host = host;
            this.ssrc = ssrc;
        }

        /**
         * ★ 2.49：记一包的真实到达时刻，滚动出到达抖动。
         *
         * <p>expected = 序号差 × 10ms（PCM16 一包恒定 480 帧）。
         * actual = 本包与上一包到本机的墙钟差。两者之差就是"这一包比上一包
         * 多/少走了多少"，Wi-Fi 上的 DTIM 攒包、重传、空口竞争都会直接体现在这里。
         */
        private void noteArrival(int seq, long nowMs) {
            if (lastArrivalSeq >= 0 && lastArrivalMs > 0) {
                int expected = ((seq - lastArrivalSeq) & 0xFFFF) * 10;
                long actual = nowMs - lastArrivalMs;
                float d = Math.abs(actual - expected);
                if (d > 400f) {
                    d = 400f;   // 断流/重连的极端间隔不参与均值，否则一次断流会把抖动记成上百毫秒
                }
                jitterMs += (d - jitterMs) / 16f;
            }
            lastArrivalSeq = seq;
            lastArrivalMs = nowMs;
        }

        /** 混音线程每秒取一次"这一秒新增了多少缺口"。 */
        long takeGapDelta() {
            long total = gapTicks;
            long delta = total - gapSeenByAuto;
            gapSeenByAuto = total;
            return delta < 0 ? total : delta;
        }

        /** 编码切换（PCM ↔ Opus）时清空这一路；ssrc 不变但包长语义完全不同。 */
        synchronized void resetForCodec(int c) {
            codec = c;
            nextSeq = -1;
            highestSeq = 0;
            playing = false;
            opusSeq = 0;
            lastOpusSeq = -1;
            lastOpusFrames = Proto.FRAME_SAMPLES;
            Arrays.fill(filled, false);
        }

        /**
         * ★ 2.31.1（#3）：收一包 Opus，解码后按 480 帧切块，走原来的抖动缓冲。
         *
         * <p>为什么切块：手机播放线程固定每 10ms 取 480 帧；PC 的 Opus 包可能是
         * 480/960/2880 帧（均衡/流畅/高音质），不切开就会一半样本没机会播。
         */
        void storeOpus(byte[] payload, int len, int frames, boolean silent, int seq) {
            if (opus == null) {
                try {
                    opus = new OpusPcmDecoder();
                } catch (Throwable t) {
                    opusError = String.valueOf(t);
                    return;
                }
            }
            // ★ 2.46.23：先按网络序号判断"这包是不是丢了/重复了/来晚了"。
            //   编码刚从 PCM 切到 Opus 时必须先清状态，否则 lastOpusSeq 还是上一次
            //   Opus 会话的旧值，会把这批新包全判成"太旧"直接丢掉（整条流不出声）。
            int gap = 0;
            synchronized (this) {
                if (codec != Proto.CODEC_OPUS) {
                    resetForCodec(Proto.CODEC_OPUS);
                }
                if (lastOpusSeq >= 0) {
                    gap = (seq - lastOpusSeq) & 0xFFFF;
                    if (gap == 0) {
                        dup++;
                        return;
                    }
                    if (gap >= 0x8000) {
                        // 乱序旧包：解码器是有状态的，倒着解会把后面的声音弄坏，直接丢。
                        late++;
                        return;
                    }
                }
            }
            // 缺 1 包用下一包的 FEC 恢复（质量最好）；连丢几包用 PLC 逐包外推。
            byte[] fecPcm = null;
            byte[][] plcPcms = null;
            int missing = gap > 0 ? gap - 1 : 0;
            if (missing > 0 && missing <= MAX_CONCEAL_PACKETS) {
                int lastFrames = lastOpusFrames > 0 ? lastOpusFrames : Proto.FRAME_SAMPLES;
                if (missing == 1) {
                    fecPcm = opus.decodeFec(payload, len, lastFrames);
                    if (fecPcm.length <= 0) {
                        fecPcm = null;
                    }
                }
                if (fecPcm == null) {
                    plcPcms = new byte[missing][];
                    for (int i = 0; i < missing; i++) {
                        byte[] plc = opus.conceal(lastFrames);
                        if (plc.length <= 0) {
                            plcPcms = null;
                            break;
                        }
                        plcPcms[i] = plc;
                    }
                }
            }
            byte[] pcm = opus.decode(payload, len, frames);
            if (pcm.length <= 0) {
                opusError = "decode 返回空（codec=3）";
                // 不更新 lastOpusSeq：下一包会把这一包当成"丢了"，用 FEC/PLC 补回来。
                return;
            }
            int totalFrames = pcm.length / (Proto.CHANNELS * 2);
            long now = SystemClock.elapsedRealtime();
            lastPacketMs = now;
            received++;
            synchronized (this) {
                if (codec != Proto.CODEC_OPUS) {
                    resetForCodec(Proto.CODEC_OPUS);
                }
                if (nextSeq < 0) {
                    nextSeq = opusSeq;
                    highestSeq = opusSeq;
                    prebufStartMs = now;
                }
                // ★ 2.46.23：丢包后 opusSeq 会落在播放头后面，新音频被写进"过去"，
                //   整条流会一直不出声。写之前先把它对齐到播放头。
                if (playing) {
                    int behind = (nextSeq - opusSeq) & 0xFFFF;
                    if (behind != 0 && behind < 0x8000) {
                        opusSeq = nextSeq;
                    }
                }
                // 缺口如果已经被播放头当成静音播过去了，补了也听不到，只对齐不补。
                boolean canFill = !playing || ((nextSeq - opusSeq) & 0xFFFF) == 0;
                if (canFill && fecPcm != null) {
                    writeOpusChunksLocked(fecPcm, silent);
                    fecRecovered++;
                }
                if (canFill && plcPcms != null) {
                    for (byte[] plc : plcPcms) {
                        writeOpusChunksLocked(plc, silent);
                    }
                    plcFilled += plcPcms.length;
                }
                writeOpusChunksLocked(pcm, silent);
                lastOpusSeq = seq;
                lastOpusFrames = totalFrames > 0 ? totalFrames : Proto.FRAME_SAMPLES;
            }
        }

        /** ★ 2.46.23：把一段 PCM16 按 480 帧切块写进环里，并推进 {@code opusSeq}。 */
        private void writeOpusChunksLocked(byte[] pcm, boolean silent) {
            int totalFrames = pcm.length / (Proto.CHANNELS * 2);
            int chunks = (totalFrames + Proto.FRAME_SAMPLES - 1) / Proto.FRAME_SAMPLES;
            if (chunks <= 0) {
                return;
            }
            for (int i = 0; i < chunks; i++) {
                int seq = (opusSeq + i) & 0xFFFF;
                int idx = seq & MASK;
                if (filled[idx]) {
                    dup++;
                    continue;
                }
                byte[] slot = slots[idx];
                if (silent) {
                    Arrays.fill(slot, (byte) 0);
                } else {
                    int off = i * FRAME_BYTES;
                    int n = Math.min(FRAME_BYTES, pcm.length - off);
                    if (n <= 0) {
                        Arrays.fill(slot, (byte) 0);
                    } else {
                        System.arraycopy(pcm, off, slot, 0, n);
                        if (n < FRAME_BYTES) {
                            Arrays.fill(slot, n, FRAME_BYTES, (byte) 0);
                        }
                        if (gain != 1f) {
                            scalePcm16(slot, slot, FRAME_BYTES, gain);
                        }
                    }
                }
                filled[idx] = true;
            }
            opusSeq = (opusSeq + chunks) & 0xFFFF;
            highestSeq = (opusSeq - 1) & 0xFFFF;
        }

        /** 收包线程调用：把这一包放进对应槽位。 */
        void store(int seq, byte[] payload, int len, boolean silent) {
            long now = SystemClock.elapsedRealtime();
            lastPacketMs = now;
            received++;
            noteArrival(seq, now);
            synchronized (this) {
                storeLocked(seq, payload, 0, len, silent, now);
            }
        }

        /**
         * ★ 2.31.2：一包 PCM16 里塞了多块 480 帧（960/2880 帧）时按块拆开。
         *
         * <p>老电脑 2.42.3 的「流畅」档发的是 960 帧/包（3840 字节），原来接收端
         * 直接判 badFrames 丢掉，手机等于全程静音。拆开之后抖动缓冲和播放线程
         * 完全不用知道原包多大。
         */
        void storeChunks(int seq, byte[] payload, int totalLen, boolean silent) {
            long now = SystemClock.elapsedRealtime();
            lastPacketMs = now;
            received++;          // received 按“一包”计一次，不按拆出来的块数
            noteArrival(seq, now);   // ★ 2.49：抖动按"包"测，不按拆出来的块测
            int chunks = (totalLen + FRAME_BYTES - 1) / FRAME_BYTES;
            synchronized (this) {
                for (int i = 0; i < chunks; i++) {
                    int off = i * FRAME_BYTES;
                    int n = Math.min(FRAME_BYTES, totalLen - off);
                    storeLocked((seq + i) & 0xFFFF, payload, off, n, silent, now);
                }
            }
        }

        /** 已持有 this 锁时调用；offset 用于长包拆块，普通包传 0。 */
        private void storeLocked(int seq, byte[] payload, int offset, int len,
                                 boolean silent, long now) {
            if (codec != Proto.CODEC_PCM_S16) {
                resetForCodec(Proto.CODEC_PCM_S16);
            }
            if (nextSeq < 0) {
                // 这条流的第一包：它就是播放的起点，预缓冲计时也从这一刻开始。
                nextSeq = seq;
                highestSeq = seq;
                prebufStartMs = now;
            } else {
                int d = (seq - nextSeq) & 0xFFFF;
                if (d >= 0x8000) {
                    late++;       // 已经播过这个序号了（迟到/重复的老包），不能倒回去播
                    return;
                }
                if (d >= SLOTS) {
                    late++;       // 太超前，缓冲装不下：说明我们这边卡了很久，丢比塞进去更安全
                    return;
                }
                if (((seq - nextSeq) & 0xFFFF) > ((highestSeq - nextSeq) & 0xFFFF)) {
                    highestSeq = seq;
                }
            }
            int idx = seq & MASK;
            if (filled[idx]) {
                dup++;
                return;
            }
            byte[] slot = slots[idx];
            if (silent || len <= 0) {
                // 对端明确标了"静音"：占住槽位但不拷数据，播放时就不会把它算成丢包。
                Arrays.fill(slot, (byte) 0);
            } else if (gain == 1f) {
                // 绝大多数情况走这条：原样拷贝，一次乘法都不做。
                System.arraycopy(payload, offset, slot, 0, len);
                if (len < FRAME_BYTES) {
                    Arrays.fill(slot, len, FRAME_BYTES, (byte) 0);   // 短包尾巴补零
                }
            } else {
                // ★ 这一台自己设了增益（"我听它的"滑杆）：只乘这一路的样本，别的流不受影响。
                scalePcm16(payload, offset, slot, len, gain);
                if (len < FRAME_BYTES) {
                    Arrays.fill(slot, len, FRAME_BYTES, (byte) 0);
                }
            }
            filled[idx] = true;
        }

        /**
         * 把 PCM16 样本乘上增益后拷进目标缓冲（带削顶）。
         *
         * <p><b>为什么放在 Stream 里面</b>：它只服务这一路。放在外层会让
         * {@code tools/extract_stream.awk} 抽出来的 Stream 类编译不过（抖动测试就废了），
         * 所以凡是 Stream 用到的东西都留在 Stream 内部。
         *
         * <p>超过 32767 必须削顶 —— 回绕会变成刺耳的爆音。
         */
        private void scalePcm16(byte[] src, byte[] dst, int len, float g) {
            scalePcm16(src, 0, dst, len, g);
        }

        /** ★ 2.31.2：带源偏移的版本，长包拆块时每块从 offset 开始乘。 */
        private void scalePcm16(byte[] src, int offset, byte[] dst, int len, float g) {
            for (int i = 0; i + 1 < len; i += 2) {
                int v = (short) ((src[offset + i] & 0xFF) | ((src[offset + i + 1] & 0xFF) << 8));
                int out = Math.round(v * g);
                if (out > 32767) {
                    out = 32767;
                } else if (out < -32768) {
                    out = -32768;
                }
                dst[i] = (byte) out;
                dst[i + 1] = (byte) (out >> 8);
            }
        }

        /**
         * 播放线程调用：让这条流往前走一帧（必要时先预缓冲、或主动丢一帧压延迟），
         * 有数据就相加进 {@code mix}。
         *
         * @return 0 = 这一 tick 这条流不出声（还在预缓冲）；1 = 在播（可能是补的静音）
         */
        synchronized int pump(byte[] mix, long now, int targetMs, int dropAboveMs) {
            return pumpImpl(mix, null, now, targetMs, dropAboveMs);
        }

        /**
         * ★ 2.72：浮点混音入口 —— 把本路样本直接累加进 32 位浮点混音缓冲（不削顶）。
         * 与 {@link #pump(byte[], long, int, int)} 共用同一套预缓冲/丢帧/补静音逻辑，
         * 只是最后一步从「int16 相加硬削顶」变成「浮点相加」，由外层统一限幅。
         */
        synchronized int pumpFloat(float[] mix, long now, int targetMs, int dropAboveMs) {
            return pumpImpl(null, mix, now, targetMs, dropAboveMs);
        }

        private int pumpImpl(byte[] mix, float[] mixF, long now, int targetMs, int dropAboveMs) {
            if (nextSeq < 0) {
                return 0;   // 还没收到第一包
            }
            if (!playing) {
                // ★ 2.31.10：按"缓冲深度"开播，不再按墙钟等满整个目标。
                //   过去 `now - prebufStartMs < targetMs` 会在局域网 5ms 就收齐的情况下
                //   仍然硬等 120ms；断流恢复还要再等一次。现在攒到 20ms 音频就播，
                //   最多只等 10ms 墙钟，剩下的抖动余量交给目标上限和丢旧帧控制。
                int bufferedMs = depthMs();
                if (bufferedMs < PREBUFFER_MS
                        && now - prebufStartMs < PREBUFFER_MAX_WAIT_MS) {
                    return 0;
                }
                playing = true;
            }
            // 缓冲积太多说明我们播得比对方发得慢（两端音频时钟有 ppm 级漂移），
            // 或者刚开始播时手里已经攒了一大段。要主动丢掉多余的，把延迟压回去。
            //
            // ★ 2026-10-12 真机反馈的头号问题（"连上了、数字都在动、就是没声音"）：
            //   这里原来是"每 tick 只丢一帧，然后 return"。对端每 10ms 也正好来一帧，
            //   于是变成收一帧丢一帧，缓冲深度永远降不下来 —— 结果每个 tick 都在丢，
            //   实测 5946 个包里 5908 个被这样丢掉，等于全程静音。
            //   修法：一次把多出来的全丢到目标深度，然后【继续往下正常播放】，不要 return。
            if (depthMs() > dropAboveMs) {
                int guard = 0;
                while (depthMs() > targetMs && guard++ < SLOTS) {
                    filled[nextSeq & MASK] = false;
                    nextSeq = (nextSeq + 1) & 0xFFFF;
                    lost++;
                    peak *= PEAK_DECAY;
                }
                // ★ 2.50：播放头跳过了若干帧 = 波形硬切，外层会做 2ms 交叉淡化。
                spliced = true;
                // 注意：这里不 return，让这一 tick 照常出声，否则永远播不出第一帧。
            }
            int idx = nextSeq & MASK;
            if (filled[idx]) {
                byte[] src = slots[idx];
                filled[idx] = false;
                float p = 0f;
                if (mixF != null) {
                    for (int i = 0, j = 0; i < FRAME_BYTES; i += 2, j++) {
                        int b = (short) ((src[i] & 0xFF) | ((src[i + 1] & 0xFF) << 8));
                        mixF[j] += b / 32768f;
                        int abs = b < 0 ? -b : b;
                        if (abs > p) {
                            p = abs;
                        }
                    }
                } else {
                    for (int i = 0; i < FRAME_BYTES; i += 2) {
                        int a = (mix[i] & 0xFF) | (mix[i + 1] << 8);
                        int b = (src[i] & 0xFF) | (src[i + 1] << 8);
                        int m = a + b;
                        if (m > 32767) {
                            m = 32767;          // 多台设备同时出声必须削顶，回绕会变成刺耳的噪声
                        } else if (m < -32768) {
                            m = -32768;
                        }
                        mix[i] = (byte) m;
                        mix[i + 1] = (byte) (m >> 8);
                        int abs = b < 0 ? -b : b;
                        if (abs > p) {
                            p = abs;
                        }
                    }
                }
                float pf = p / 32768f;
                // 快起慢落：数字每秒跳 100 次，不衰减的话界面根本看不清。
                peak = pf >= peak ? pf : peak * PEAK_DECAY;
            } else {
                // 这一包没到：补静音（什么都不混就是静音）。不补的话整条流会往后错位。
                // ★ 2.50：缺口同样是拼接点，外层做 2ms 交叉淡化，避免硬切"咔"声。
                spliced = true;
                int ahead = (highestSeq - nextSeq) & 0xFFFF;
                if ((ahead == 0 || ahead >= 0x8000)
                        && now - lastPacketMs > GAP_RESET_MS) {
                    // 200ms 内一个更新的包都没有 —— 这不是丢包，是流断了（对端切后台 / Wi-Fi 打个嗝）。
                    // 回到预缓冲状态，等它恢复时重新攒一段再播；继续傻等会让序号错位到最后全变"迟到"。
                    lost++;
                    gapTicks++;   // ★ 2.49：断流也算一次"链路不够稳"，自动加深会把它算进去
                    playing = false;
                    nextSeq = -1;
                    prebufStartMs = now;
                    Arrays.fill(filled, false);
                    bump(7);   // recoveries
                    // ★ 这里必须直接返回。原来会一路走到函数末尾那句无条件的
                    //   nextSeq = (nextSeq + 1) & 0xFFFF，把刚设好的 -1 推成 0：
                    //   播放头于是在一个空缓冲上空转计数，等对端恢复时新包全被判成"太超前"丢掉，
                    //   流再也回不来（离线抖动缓冲测试抓到："断流 2.5s 后恢复：重新出声 0 帧"）。
                    return 0;
                }
                // 浅缓冲下的短缺口：保留播放头，补一个 tick 的静音。
                // 这样连续丢 3 包不会被误判成断流、把后面迟到的包全扔掉。
                lost++;
                gapTicks++;   // ★ 2.49：这是"该到的包没到"的直接证据，自动加深只看它
            }
            // 双保险：恢复分支把 nextSeq 置成 -1 之后，绝不能再自增（-1 是"等第一包"的哨兵值）。
            if (nextSeq < 0) {
                return 0;
            }
            nextSeq = (nextSeq + 1) & 0xFFFF;
            return 1;
        }

        /** 缓冲里还有多少帧可用，折算成毫秒（槽位只有 32 个，数一遍比维护计数器更难写错）。 */
        synchronized int depthMs() {
            if (nextSeq < 0) {
                return 0;
            }
            int n = 0;
            for (int i = 0; i < SLOTS; i++) {
                if (filled[(nextSeq + i) & MASK]) {
                    n++;
                }
            }
            return n * 10;
        }
    }

    /**
     * ★ 每台设备各自的"我听它的"增益（界面滑杆）。
     *
     * <p>为什么不直接改总增益：用户要的是<b>每一台自己一条可调音量条</b>
     * （原话：「我要求的是各设备可调节的音量条」）。做法是把增益乘在<b>这一路</b>的样本上
     * （{@link Stream#store} 拷进槽位时乘），所以各台互不影响；总增益（AudioTrack 音量）照旧叠在上面。
     *
     * <p>写的是 copy-on-write 的不可变 map：收包线程每包要读一次，不能让它去抢锁。
     */
    private volatile Map<String, Float> hostGain = Collections.emptyMap();

    /**
     * ★ 2.54.1：域卡片「本机音量」—— 作用到本接收器**所有**流的额外增益（0~2，1 = 原样）。
     *
     * <p>和 {@link #hostGain}（每台设备各自的"我听它的"）相乘后落到每条流的样本增益上；
     * 不碰 AudioTrack 总音量（那一层是 {@link #setGain(float)}，只认 0~1）。
     */
    private volatile float localGain = 1f;

    /**
     * ★ 2.54.3：域内「同步音量」—— 按来源设备（host）的域音量（全域网内同一个值）。
     * 与 {@link #hostGain}（点对点「我听它的」）分开存，互不污染对方的共享增益同步。
     */
    private volatile Map<String, Float> zoneHostGain = Collections.emptyMap();

    /**
     * ★ 2.111：域接收器忽略点对点「我听它的」旧增益。
     *
     * <p>域内音量和点对点共享增益是两套独立语义；以前 effGain 把旧 hostGain 也乘进来，
     * 设备以前在点对点把某台调成很低/0，进同一域后即使域音量 100% 也会被旧值压哑。
     */
    private volatile boolean ignoreHostGain;

    /** ★ 2.54.1：设定本接收器的整体（本机）音量 0~2，立刻生效。 */
    public void setLocalGain(float g) {
        float v = Float.isNaN(g) ? 1f : Math.max(0f, Math.min(2f, g));
        localGain = v;
        for (Stream s : streams) {
            s.gain = effGain(s.host);
        }
    }

    /** ★ 2.54.3：设定某一来源设备的「域音量」（0~2，1 = 原样），立刻生效。 */
    public void setZoneHostGain(String host, float g) {
        if (host == null || host.isEmpty()) {
            return;
        }
        float v = Float.isNaN(g) ? 1f : Math.max(0f, Math.min(2f, g));
        Float old = zoneHostGain.get(host);
        if (old != null && Math.abs(old - v) < 0.0005f) {
            return;
        }
        Map<String, Float> next = new HashMap<>(zoneHostGain);
        next.put(host, v);
        zoneHostGain = Collections.unmodifiableMap(next);
        for (Stream s : streams) {
            if (host.equals(s.host)) {
                s.gain = effGain(s.host);
            }
        }
    }

    /** ★ 2.54.3：某一来源设备现在的域音量。 */
    public float zoneHostGain(String host) {
        Float v = zoneHostGain.get(host);
        return v == null ? 1f : v;
    }

    private float zoneGainFor(String host) {
        Float v = zoneHostGain.get(host);
        return v == null ? 1f : v;
    }

    /** 这条流的最终样本增益 = 点对点「我听它的」× 域音量 × 本机音量（均 0~2）。 */
    public void setIgnoreHostGain(boolean on) {
        ignoreHostGain = on;
        for (Stream s : streams) {
            s.gain = effGain(s.host);
        }
    }

    private float effGain(String host) {
        float base = ignoreHostGain ? 1f : gainFor(host);
        float eff = base * zoneGainFor(host) * localGain;
        return Math.max(0f, Math.min(2f, eff));
    }

    /** 设定某一台的接收增益（0~2，1.0 = 原样）。立刻生效。 */
    public void setHostGain(String host, float g) {
        if (host == null || host.isEmpty()) {
            return;
        }
        float v = Math.max(0f, Math.min(2f, g));
        Map<String, Float> next = new HashMap<>(hostGain);
        next.put(host, v);
        hostGain = Collections.unmodifiableMap(next);   // 一次替换，收包线程永远读到完整的一份
        for (Stream s : streams) {
            if (host.equals(s.host)) {
                s.gain = effGain(host);
            }
        }
    }

    /** 某一台现在的接收增益。 */
    public float hostGain(String host) {
        Float v = hostGain.get(host);
        return v == null ? 1f : v;
    }

    /** 新建流时把用户设过的增益带上（不然新流的滑杆会"跳回 1.00"）。 */
    private float gainFor(String host) {
        Float v = hostGain.get(host);
        return v == null ? 1f : v;
    }

    private void bump(int idx) {
        synchronized (counters) {
            counters[idx]++;
        }
    }

    /**
     * ★ 记一个坏包：总数 + 分类 + 来源 IP + 整包长度。
     *
     * @param idx 分类下标（0 = 其它/解码失败，8..12 见 counters 的注释）
     * @param host 来源地址（记不住就算了，不影响计数）
     * @param len 整包字节数（长度是最有效的"指纹"，见 {@link Stats#badByLen}）
     */
    private void bumpBad(int idx, String host, int len) {
        synchronized (counters) {
            counters[4]++;
            if (idx > 0) {
                counters[idx]++;
            }
            if (host != null && !host.isEmpty()) {
                Long c = badBySource.get(host);
                badBySource.put(host, (c == null ? 0L : c) + 1L);
                // 只有收包线程写；上限 8 个来源，超了就丢最老的那个。
                while (badBySource.size() > 8) {
                    java.util.Iterator<String> it = badBySource.keySet().iterator();
                    if (!it.hasNext()) {
                        break;
                    }
                    it.next();
                    it.remove();
                }
            }
            if (len > 0) {
                Integer key = len;
                Long c = badByLen.get(key);
                badByLen.put(key, (c == null ? 0L : c) + 1L);
                while (badByLen.size() > 8) {
                    java.util.Iterator<Integer> it = badByLen.keySet().iterator();
                    if (!it.hasNext()) {
                        break;
                    }
                    it.next();
                    it.remove();
                }
            }
        }
    }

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

    @SuppressWarnings("deprecation")
    private void acquireWifiLock() {
        if (appCtx == null || wifiLock != null) {
            return;
        }
        try {
            WifiManager wm = (WifiManager) appCtx.getSystemService(Context.WIFI_SERVICE);
            if (wm == null) {
                return;
            }
            // 29 起有 LOW_LATENCY 模式（明确告诉系统"这是实时音频"），老系统只有 HIGH_PERF。
            int mode = Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q
                    ? WifiManager.WIFI_MODE_FULL_LOW_LATENCY
                    : WifiManager.WIFI_MODE_FULL_HIGH_PERF;
            WifiManager.WifiLock l = wm.createWifiLock(mode, "audiomixing-recv");
            l.setReferenceCounted(false);
            l.acquire();
            wifiLock = l;
        } catch (Exception e) {
            note("WifiLock 获取失败（继续接收，只是息屏后可能变抖）：" + e);
        }
    }

    private void releaseWifiLock() {
        WifiManager.WifiLock l = wifiLock;
        wifiLock = null;
        if (l != null) {
            try {
                if (l.isHeld()) {
                    l.release();
                }
            } catch (Throwable ignored) {
            }
        }
    }

    private void note(String msg) {
        lastError = msg;
        Log.w(TAG, msg);
    }

    private static void sleepQuiet(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }
}
