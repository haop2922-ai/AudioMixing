package com.audiomixing.app;

import android.content.Context;
import android.media.AudioAttributes;
import android.media.AudioDeviceInfo;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioPlaybackCaptureConfiguration;
import android.media.AudioRecord;
import android.media.AudioTrack;
import android.media.MediaRecorder;
import android.media.projection.MediaProjection;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.PowerManager;
import android.os.SystemClock;
import android.util.Log;

import java.io.IOException;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.util.ArrayDeque;
import java.util.Locale;
import java.util.Arrays;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.TimeUnit;

/**
 * 采集 + 打包 + UDP 单播：把「本机的声音」变成一条 UDP 音频流。
 *
 * <p><b>★ 两种音源，用户可选 —— 这是这个 App 的定位问题，不是小功能。</b>
 * 早期版本只有麦克风，用户的原话是「你这手机都是采集的麦克风的声音，那不成对讲机了吗？
 * 我的需求一直都是桌面音频啊」。所以：
 * <ul>
 *   <li>{@link #SRC_PLAYBACK} 🔊 <b>本机正在播放的声音</b>（音乐 / 视频 / 游戏 / 网页）——
 *       {@link MediaProjection} 拿授权 + {@link AudioPlaybackCaptureConfiguration} 建 AudioRecord，
 *       Android 10（API 29）起才有这个能力；</li>
 *   <li>{@link #SRC_MIC} 🎤 <b>麦克风</b> —— 对讲场景仍然有用，所以保留。</li>
 * </ul>
 * <b>采不到就如实停下、不假装成功</b>：原因记在 {@link #lastError()} / {@link #captureProblem} 里，
 * 让界面和诊断报告能写清"到底怎么了"。★ 2026-10-19 用户隐私硬约束：<b>绝不自动改用麦克风</b>
 * （停止本机声音采集时自动开麦是严重危害用户安全的行为），麦克风只由用户主动点击才开。
 *
 * <p><b>参数固定</b> 48000Hz / 立体声，一次读 480 帧（10 毫秒）打一个包。
 *
 * <p><b>★ 2.50：编码可以是 Opus，也可以是 PCM16</b>
 * <ul>
 *   <li>PCM16 立体声 48k = <b>192 KB/s（1.5 Mbit/s）</b>每个目标；</li>
 *   <li>Opus 128 kbps ≈ <b>16 KB/s</b>，差 12 倍（详情见 {@link OpusSoundEncoder}）。</li>
 * </ul>
 * 只有**所有当前目标**都在信标里声明能解 Opus（{@code opus_rx:1}，见
 * {@code Engine.targetsSupportOpusRx}）才启用；有一台老电脑就整条链路退回 PCM16，
 * 绝不让老端收到它解不了的负载。编码器起不来/跟不上实时也会自动回退，并写进诊断。
 *
 * <p><b>线程（★ 2.50 起是两条）</b>：{@link #start()} 只负责起线程并立刻返回。
 * <ul>
 *   <li>{@code am-audio-tx}：只做 {@code AudioRecord.read()} + 音量 + 进队列，
 *       优先级 {@code THREAD_PRIORITY_URGENT_AUDIO} —— 手机上冷启动一个新 App 时，
 *       它被调度走超过 80ms 就会丢采集帧，这是"音质突然暴跌"最直接的一环；</li>
 *   <li>{@code am-audio-tx-net}：编码（Opus）+ UDP 发送。Wi-Fi 拥堵时
 *       {@code send()} 可能被拖住，绝不能让它把采集一起拖死；</li>
 *   <li>两条线程之间是一个 80ms 的有界队列：网络/编码跟不上时<b>丢最旧的帧</b>，
 *       并在下一帧开头做 2ms 淡入，而不是让延迟越积越大（见 {@link #enqueueFrame}）。</li>
 * </ul>
 * 界面线程一秒都不能卡。
 *
 * <p><b>换音源</b>：{@link #setSourceKind(int)} 只挂一个"待换"标记，真正重建 AudioRecord
 * 是在采集线程里做的 —— 同一个线程里先关旧的再开新的，所以<b>永远不会有两份采集同时往
 * socket 里灌</b>（那会让对端听到叠在一起的两路声音）。
 *
 * <p><b>时钟</b>：{@code ts_ns} 用墙钟（{@code System.currentTimeMillis() * 1e6}），
 * 和电脑端 {@code time.time_ns()} 同源；接收端主要靠"到达顺序 + 预缓冲"播放，
 * 这个时间戳用于统计和对齐参考。
 */
public final class AudioSend {

    private static final String TAG = "AM-AudioSend";

    /** 一包的负载字节数：480 帧 × 2 声道 × 2 字节 = 1920。 */
    public static final int FRAME_BYTES = Proto.FRAME_SAMPLES * Proto.CHANNELS * 2;
    /**
     * AudioRecord 环形缓冲块数：8 × 10ms = 80ms。read() 仍是 10ms 一块，
     * 不增加稳态延迟；只是手机被调度走时不容易采满溢出（NectarLink 同款 8 块）。
     */
    /**
     * ★ 2.46：采集缓冲 8 块（80ms）→ 16 块（160ms）。
     *
     * <p>息屏/系统限流时采集线程可能被冻住几十毫秒；80ms 缓冲一溢出就丢声音，
     * 电脑端听感是断续/嘈杂。160ms 只是"最多能攒多少"，正常读取仍是 10ms 一块，
     * **不增加延迟**，但能吸收息屏后的调度抖动。
     */
    private static final int CAPTURE_BUFFER_BLOCKS = 16;
    /**
     * ★ 2.50：采集线程 → 发送线程的有界队列，8 帧 = 80ms。
     *
     * <p>★ 2.47：**8 帧（80ms）→ 24 帧（240ms）**。真机现场（电脑端 2.52.4 实测）：
     * 手机每秒只送来 47,626 帧（应为 48,000）、Opus 序号却一个不丢 —— 说明不是网络
     * 丢包，而是手机侧发送线程被 Wi-Fi 抢占超过 80ms 时丢了采集帧。用户听到的
     * "每 3~7 秒一次瑕疵"正是这些被丢掉的 10ms 帧（每帧还带 2ms 淡入）。
     * 加大队列只增加"最多能攒多少"：稳态仍然只有 0~1 帧（延迟不变），
     * 只有真的卡顿时才多等最多 160ms，换来的是不再丢采集帧。
     */
    private static final int SEND_QUEUE_FRAMES = 24;
    /** ★ 2.50：丢帧后的淡入长度（96 帧 = 2ms @48k），避免波形硬切"咔"一声。 */
    private static final int SPLICE_FADE_FRAMES = 96;
    /** Opus 输出缓冲：128 kbps 一包约 160 字节，留 1500 足够任何合法包。 */
    private static final int OPUS_OUT_BYTES = 1500;
    /**
     * ★ 2.51：Opus 一包 20ms（960 帧 = 3840 字节）。
     *
     * <p>NectarLink 和系统 MediaCodec 的 Opus 编码器都按 20ms 出包；20ms 比 10ms
     * 编码效率更高（实测 libopus 480 帧 +8.6dB → 960 帧 +12.4dB），也少一半包数。
     * 代价是编码多 10ms 延迟 —— 仍然远小于抖动缓冲。
     */
    private static final int OPUS_PACKET_FRAMES = 960;
    private static final int OPUS_PACKET_BYTES = OPUS_PACKET_FRAMES * Proto.CHANNELS * 2;
    /**
     * ★ 2.52：静音时每 100ms 发一个"静音包"保活。
     *
     * <p>为什么不是不发：电脑端 `STREAM_TIMEOUT_S = 4s` 会把 4 秒没有音频包的流收回；
     * 用户现场"送音设备长时间静音就自动断开"就是这条。100ms 一个包只有约 2 KB/s，
     * 而且让电脑端的播放头一直有东西可排，音乐恢复时不会先"迟到"一下。
     */
    private static final long SILENCE_KEEPALIVE_MS = 100L;
    /** RFC 6716 的标准 20ms 静音包（libopus/Concentus 都能解成 960 帧静音）。 */
    private static final byte[] OPUS_SILENCE = {(byte) 0xF8, (byte) 0xFF, (byte) 0xFE};
    /** PCM 路径的静音包：480 帧全零。 */
    private static final byte[] PCM_SILENCE = new byte[FRAME_BYTES];
    /**
     * 编码一帧（10ms 音频）最多允许花多少毫秒。连着 {@link #OPUS_SLOW_LIMIT} 帧超时
     * 就认定这台设备编不动，回退 PCM16 —— 编码拖慢发送比多占带宽更糟。
     */
    private static final long OPUS_SLOW_MS = 30;
    private static final int OPUS_SLOW_LIMIT = 10;

    // ══════════════════════════ ★ 送什么声音（音源） ══════════════════════════

    /** 音源：麦克风（对讲用，最早的实现）。★ 值和 {@link SourcePolicy} 同源，不再各写一份。 */
    public static final int SRC_MIC = SourcePolicy.SRC_MIC;
    /** 音源：本机正在播放的声音（音乐/视频/游戏），Android 10+ 才有。 */
    public static final int SRC_PLAYBACK = SourcePolicy.SRC_PLAYBACK;

    /**
     * 这台机器支不支持采"本机正在播放的声音"。
     *
     * <p>只有 Android 10（API 29）才有 {@code AudioPlaybackCapture}。低版本<b>没有</b>这个能力，
     * 界面上必须直说"你的安卓版本不支持，只能用麦克风"，不能装作选上了。
     */
    public static boolean playbackSupported() {
        return Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q;
    }

    /** 音源的人话名字（界面、通知、诊断报告共用一处定义，免得两种说法把用户又绕晕）。 */
    public static String sourceName(int kind) {
        return kind == SRC_PLAYBACK ? "🔊 本机声音" : "🎤 麦克风";
    }

    /** 音源的短名字（通知栏那种一行放不下的地方用）。 */
    public static String sourceShortName(int kind) {
        return kind == SRC_PLAYBACK ? "本机声音" : "麦克风";
    }

    /**
     * ★ 2.50（用户"少量电音"反馈）：麦克风音源优先选**不做语音处理**的原始通路。
     *
     * <p>原来第一位是 {@code VOICE_COMMUNICATION}：它为了通话会打开 AEC / 降噪 / 自动增益，
     * 对音乐来说是染色 —— 听感就是"电话音 / 轻微电音"。现在顺序改成：
     * 原始麦克风（UNPROCESSED，API 24+）→ 普通 MIC → DEFAULT → 最后才退回语音通信。
     * 设备不支持 UNPROCESSED 时会自动落到 MIC，行为仍然可用。
     */
    private static final int[] MIC_SOURCE_CHAIN = {
            MediaRecorder.AudioSource.UNPROCESSED,
            MediaRecorder.AudioSource.MIC,
            MediaRecorder.AudioSource.DEFAULT,
            MediaRecorder.AudioSource.VOICE_COMMUNICATION,
    };

    /** 本机声音采集要匹配的用法：音乐/视频、游戏、以及没标用途的 App。 */
    private static final int[] PLAYBACK_USAGES = {
            AudioAttributes.USAGE_MEDIA,
            AudioAttributes.USAGE_GAME,
            AudioAttributes.USAGE_UNKNOWN,
    };

    /** 低于这个电平就当这一帧是静音（16 位满量程 32768，约 -72dB）。 */
    private static final float SILENCE_LEVEL = 0.0008f;

    private final Context appCtx;          // 可以为 null：拿不到就不锁 Wi-Fi，功能照旧
    private volatile String host;
    private volatile int port;

    private final Object lifeLock = new Object();
    private volatile boolean running;
    /** 采集线程：只读 AudioRecord + 音量，绝不碰 socket。 */
    private Thread worker;
    /** ★ 2.50：发送线程：编码（Opus/PCM）+ UDP 发送，网络再慢也拖不住采集。 */
    private volatile Thread netWorker;
    /** 采集 → 发送的帧队列（80ms，满了丢最旧的）。 */
    private final ArrayBlockingQueue<Frame> sendQueue = new ArrayBlockingQueue<Frame>(SEND_QUEUE_FRAMES);
    /** 复用的 Frame 池：稳态下不产生垃圾（冷启动/GC 时一次停顿就是一次可听的缺口）。 */
    private final ArrayDeque<Frame> framePool = new ArrayDeque<Frame>();
    private final Object poolLock = new Object();
    private final Object releaseLock = new Object();
    private volatile AudioRecord record;
    /** ★ 2.65：Elevated（无线调试 shell 助手）采音流；非空时 readFrame 从它读 48k 立体声 PCM16。 */
    private volatile ElevatedAdb.Stream elevatedStream;
    private volatile Resampler resampler;   // 非空 = 采集格式要换算（绝大多数设备是 null）
    // 发送用的 UDP socket 现在归 SendFanout 管（它要同时发给 N 个目标，还负责逐目标统计）
    private WifiManager.WifiLock wifiLock;
    /**
     * ★ 2.52：送声期间持有 PARTIAL_WAKE_LOCK。
     *
     * <p>用户现场"送音设备长时间静音就自动断开"：长时间没有声音时，CPU 进入深睡，
     * MIUI 可能把前台服务也冻住，采集和信标一起停。WifiLock 只保 Wi-Fi，不保 CPU；
     * 这个锁保证"只要还在送，就每 100ms 有一个静音包能发出去"。
     */
    private PowerManager.WakeLock wakeLock;

    private volatile int gainQ14 = Proto.GAIN_ONE;
    /**
     * ★ 2.54.18 / 2.54.20：音量键控制的「送出音量」（0..1，默认 1.0）。只有本机不出声
     * （域内激活 / 纯送声）时音量键才乘这一级送出增益：0 = 对端听不到本机，1 = 原样。
     * 域内出声或正在收听时音量键交还系统媒体音量，本机播放可调大调小/关掉。
     */
    private volatile int keyGainQ14 = Proto.GAIN_ONE;
    /**
     * ★ 2.54.20：域内「出声」(state=2) 时必须避开 Elevated（REMOTE_SUBMIX）。
     * REMOTE_SUBMIX 会把系统媒体输出改道到虚拟设备：系统音量键只调 remote_submix 的
     * 音量索引（往往停在 150），而本应用显式路由到真实扬声器/耳机的播放音轨用的是
     * 扬声器自己的索引（K90 现场 20/150）—— 结果就是"出声很轻且按音量键没用、
     * 外放关不掉"。出声时改用系统投屏授权采集，媒体输出保持直通，音量键就是真实音量。
     */
    private volatile boolean preferProjection;
    private volatile long lastRouteCheckMs;
    // ★ v2.28（用户第 2 条）：系统媒体音量必须由手机自己乘进 PCM。
    //   采集点（AudioPlaybackCapture）在系统音量之前，不乘的话电脑端听到的音量
    //   和手机音量旋钮完全无关（v2.27 就是这么"修"坏的）。这里 400ms 读一次，
    //   和 gainQ14 合成一个 Q14 再套到每一帧上——只衰减一次，电脑端不再乘。
    private volatile int mediaVolQ14 = Proto.GAIN_ONE;
    private long lastMediaVolMs;
    // ★ 2026-11-08（用户方案）：媒体音量乘数绑在"送声档位"上，不再有用户可见的
    //   system/capture/auto 三档：
    //   · 外放档（sendMode=1）：乘 STREAM_MUSIC（原行为）；
    //   · 静音档（sendMode=2）：STREAM_MUSIC 被我们锁 0，这个 0 无信息量 → 默认不乘；
    //     策略 last_nonzero 才沿用进入静音前最后一次非零音量。
    //   电脑端只读档位声明、系数恒 1.0 —— 两端合计只乘一次。
    private volatile int sendMode = 1;
    private volatile String silentVolPolicy = SendVolume.POLICY_INTERNAL;
    private volatile String volSource = SendVolume.MODE_EXTERNAL;
    private volatile int systemVolQ14 = Proto.GAIN_ONE;
    // ★ 2026-11-06（第 2 条取证）：把"这一层到底乘了多少"随统计包报给电脑。
    //   用户实测调视频 App 音量"纹丝不动"，光靠电脑端一个 vol 数值分辨不出
    //   "手机没乘"还是"乘了但被抹平"。这里同时报乘数（Q14）和增益前后的峰值，
    //   电脑端点开「诊断」就能看到 原始峰值 → 增益后峰值 是否按 Q14 比例变化。
    private volatile int diagGainQ14 = Proto.GAIN_ONE;
    private volatile int diagMediaQ14 = Proto.GAIN_ONE;
    private volatile int diagTotalQ14 = Proto.GAIN_ONE;
    /** ★ 2.29.3：系统媒体音量索引的实时读数 + mute 标志，用来验证"mute 时索引还在"。 */
    private volatile int diagSysQ14 = Proto.GAIN_ONE;
    private volatile int diagSysMute = 0;
    private volatile float diagRawPeak;
    private volatile float diagPostPeak;
    // ★ 2026-11-04（B 第一阶段）：originId/hop 扩展段。
    //   · originId 固定为本机 device_id 的哈希（原始声音主人，全程不改）；
    //   · extEnabled 只有在**所有当前目标都声明 ext:1** 时才为真 —— 目标里只要有一台
    //     老电脑，就整条链路发老包，避免老电脑把多出来的 8 字节当音频听成噪音。
    private volatile int selfOriginId = 0;
    private volatile boolean extEnabled = false;
    /**
     * ★ 2.50：对端是否全部声明能解 Opus（信标 {@code opus_rx:1}）。
     * Engine 每 150ms 按目标集合刷新；为 false 时永远发 PCM16。
     */
    private volatile boolean opusWanted = false;
    /** 发送线程正在用 Opus 编（界面/诊断要如实显示"现在到底发的是什么"）。 */
    private volatile boolean opusActive = false;
    /** 这台设备上 Opus 已经证明"起不来/跟不上"，本次会话不再尝试。 */
    private volatile boolean opusBlocked = false;
    /** ★ 2.51：现在用的是系统 MediaCodec（true）还是 Concentus 回退（false）。 */
    private volatile boolean opusNative = false;
    /** 系统编码器的名字（诊断用，如 c2.android.opus.encoder）。 */
    private volatile String opusEncoderName = "";
    /** 发送线程里的 20ms 累加缓冲（两帧 10ms → 一包）。 */
    private final byte[] opusAcc = new byte[OPUS_PACKET_BYTES];
    private int opusAccBytes;
    /** Opus 不可用的原因（诊断里直接引用）。 */
    private volatile String codecNote = "";
    /** 队列满被丢掉的采集帧数（网络/编码跟不上的直接证据）。 */
    private volatile long captureDrops;
    /** ★ 2.52：最后一个音频包发出的时刻（静音保活的节拍器）。 */
    private volatile long lastPacketSentMs;
    /**
     * ★ 2.48：抗丢包冗余用的"上一包"副本（只在 Opus 音频包之间做）。
     *
     * <p>真机现场（电脑端 2.52.5）：10482 包里丢 141 个（1.35%），听感每 3~7 秒一次瑕疵。
     * 局域网不该丢包，但热点/USB 共享/Wi-Fi 省电都会丢；UDP 本身没法重传，
     * 所以这里把**上一包**在发新包之前原样再发一次：
     * <ul>
     *   <li>上一包已到达 → 接收端按 seq 判重复并丢弃，声音完全不受影响；</li>
     *   <li>上一包丢了 → 这一份晚 20ms 到达，抖动缓冲（目标 40~60ms）按顺序补上；</li>
     *   <li>先旧后新 → 到达顺序仍是 N-1 → N，不会把抖动缓冲写成乱序。</li>
     * </ul>
     * 代价：Opus 由 24 KB/s 变约 48 KB/s；PCM16（192 KB/s）不做冗余，太重。
     */
    private byte[] prevWire;
    private int prevWireLen;
    private boolean prevWasOpus;
    /** ★ 2.50.1：Opus 每帧编码耗时（诊断用；10ms 是实时上限）。 */
    private volatile long encodeCount;
    private volatile long encodeSumMs;
    private volatile long encodeMaxMs;
    private volatile float peak;
    private volatile long packetsSent;
    private volatile long bytesSent;
    private volatile int sendErrors;
    private volatile String lastError = "";
    private volatile int audioSourceUsed = -1;

    // ── ★ 音源状态：wantSource = 用户要的，activeSource = 真正在采的（可能不一样，界面上要如实说） ──
    private volatile int wantSource = SRC_MIC;
    private volatile int activeSource = -1;
    private volatile boolean switchPending;
    private volatile MediaProjection projection;    // 采本机声音必须有它（由 Engine 授权后交过来）
    /**
     * ★ 2.72：无线调试 REMOTE_SUBMIX 采音的实测固定衰减 k（相对系统音量曲线，正常机型≈1.0）。
     * 真机发现 ColorOS 的音量曲线很陡（index 8/16 只有 -19.5dB≈0.106、满档才是 1.0）：
     * REMOTE_SUBMIX 采到的是「源 × 曲线(index) × k」。先播一段极低的 440Hz 测试音
     * （走 remote_submix 虚拟输出，扬声器/耳机听不到）测出 k，发送/监听时再按
     * 「线性音量比 / (k × 当前曲线幅度)」换算，保证 50% 音量在各机型上的听感一致。
     */
    private volatile float elevatedAtten = 1f;
    /** ★ 2.54.18：校准是否已得到可信 k（本次或上次保存）；没有时低音量下先别测。 */
    private volatile boolean elevatedCalibDone;
    private volatile long elevatedCalibTryMs;
    private volatile int elevatedCalibAttempts;
    private static final String PREF_ELEVATED_K = "elevated_atten_k";
    /**
     * ★ 2.54.18：REMOTE_SUBMIX 后级衰减补偿上限。旧上限 12× 在低系统音量/音量曲线陡的
     * 机型上远远不够（K90 现场：手机音量低时送出与本机监听都极小）。REMOTE_SUBMIX 是
     * 数字域采音，放大不会抬模拟底噪；上限提高到 256× 后低档音量也能按线性目标送出。
     */
    private static final float ELEVATED_GAIN_MAX = 256f;
    /** 当前生效的无线调试发送增益 / 监听增益（Q14，随媒体音量变化在 applyVolumePolicy 里重算）。 */
    private volatile int elevatedSendQ14 = Proto.GAIN_ONE;
    private volatile int elevatedMonQ14 = Proto.GAIN_ONE;
    /**
     * ★ 2.54.23：Elevated（REMOTE_SUBMIX）采到的 PCM 已乘过系统音量曲线 × 固定衰减 k；
     * 这里保存 1/(k×曲线) 用来把静音门控的阈值换算回「源信号电平」。否则手机媒体音量
     * 偏低时（K90 静音档/域激活现场 10/150），正常音乐压到阈值以下会被当静音替换成
     * 全零静音包 → 听感断断续续、一顿一顿。投屏/麦克风路径本就在音量之前采集，保持 1.0。
     */
    private volatile float elevatedNormGain = 1f;
    /** ★ 2.72：无线调试采音时本机「外放」的监听音轨（把采到的本机媒体声放回真实扬声器/耳机）。 */
    private volatile AudioTrack monitorTrack;
    private volatile int captureRate = Proto.SAMPLE_RATE;
    private volatile int captureChannels = Proto.CHANNELS;
    /** 打开采集失败的原因（本机声音采不到时，界面/诊断报告直接引用这句话）。 */
    private volatile String captureProblem = "";

    // ── 静音观察：采到了但一直是静音是"DRM/被禁止采集"最典型的表现，报告里要能看出来 ──
    private volatile long lastLoudMs;
    private volatile boolean everLoud;

    private int ssrc;

    // ★ 一发多：一次采集、一包编码 → 分发给 N 个目标（见 SendFanout 的类注释）。
    //   单独拎出来还有一个好处：它是纯 java.net 逻辑，能拿真实 UDP 回环做离线门禁。
    private final SendFanout fanout = new SendFanout();

    public AudioSend(String host, int port) {
        this(null, host, port);
    }

    /**
     * ★ 不带目标的版本：先建好采集器，目标后面用 {@link #setTargets} 给。
     *
     * <p>「📢 广播我的声音」和"同时送给好几台"都走这个 —— 采集只有一份，
     * 送给谁是一个可以随时变的集合。
     */
    public AudioSend(Context context) {
        this(context, null, 0);
        fanout.setTargets(java.util.Collections.<String>emptyList());
    }

    /**
     * 带 Context 的版本会顺手拿一个 {@code WifiLock}：息屏后 Wi-Fi 进省电模式时，
     * 发包会被攒到 DTIM 周期才出去，听感就是"一顿一顿的"。前台服务能保住进程，
     * 但保不住 Wi-Fi 射频，所以这里要单独锁一下。
     *
     * <p>Context 还有一个用途：查本机音频通路的原生采样率（本机声音采集降级时要用）。
     */
    public AudioSend(Context context, String host, int port) {
        this.appCtx = context == null ? null : context.getApplicationContext();
        this.host = host;
        this.port = port;
        if (this.appCtx != null) {
            // ★ 2026-12-26：按目标 IP 所属网络绑定发送 socket（USB 网络共享/无外网 Wi-Fi
            // 不是系统默认网络，不绑定的话音频包会走默认网络出去丢掉）。
            fanout.setSocketOpener(new NetBind(this.appCtx));
        }
        this.ssrc = new java.util.Random().nextInt();
        if (this.ssrc == 0) {
            this.ssrc = 1;
        }
        if (host != null && !host.isEmpty() && port > 0) {
            fanout.setTargets(java.util.Collections.singletonList(host + ":" + port));
        }
    }

    // ------------------------------------------------------------------ 对外

    /** 开始采集并发送；重复调用无副作用。 */
    public void start() {
        synchronized (lifeLock) {
            if (running) {
                return;
            }
            running = true;
            opusActive = false;
            opusNative = false;
            opusEncoderName = "";
            opusAccBytes = 0;
            clearQueue();
            worker = new Thread(this::captureLoop, "am-audio-tx");
            worker.setDaemon(true);
            netWorker = new Thread(this::sendLoop, "am-audio-tx-net");
            netWorker.setDaemon(true);
            worker.start();
            netWorker.start();
        }
    }

    /** 停止发送并释放采集。两条线程都会在几十毫秒内退出，join 有上限。 */
    public void stop() {
        Thread c;
        Thread n;
        synchronized (lifeLock) {
            if (!running && worker == null && netWorker == null) {
                return;
            }
            running = false;
            c = worker;
            n = netWorker;
            worker = null;
            netWorker = null;
            clearQueue();   // 用户点了停：队列里还没发的帧不再补发
        }
        joinQuiet(c, 1500);
        joinQuiet(n, 1500);
        releaseAll();   // 万一线程没退干净，这里兜底释放，采集不能一直被占着
    }

    private static void joinQuiet(Thread t, long ms) {
        if (t == null || t == Thread.currentThread()) {
            return;
        }
        try {
            t.interrupt();
            t.join(ms);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    public boolean isRunning() {
        return running;
    }

    /** ★ 2.54.18：当前是否真的在走无线调试 REMOTE_SUBMIX 采音（流已打开且线程在跑）。 */
    public boolean hasElevatedCapture() {
        return running && elevatedStream != null;
    }

    /**
     * ★ 2026-11-06（第 2 条取证）：随 T_STATS 上报的增益取证片段（JSON 键值，不含大括号）。
     *
     * <p>电脑端用它回答"乘法到底有没有生效"：
     * <ul>
     *   <li>{@code vol_q14} —— 这一层读到的媒体/App 音量（Q14，16384=1.00）；</li>
     *   <li>{@code gain_q14} —— 用户「送声音」那条增益（Q14）；</li>
     *   <li>{@code total_q14} —— 真正套到 PCM 上的合成乘数（Q14）；</li>
     *   <li>{@code raw_peak/post_peak} —— 增益前/后的电平。两者之比应接近
     *       {@code total_q14/16384}；如果 post 恒等于 raw，说明乘法被后续环节抹平。</li>
     * </ul>
     * 老电脑会把这些键当未知字段忽略，不影响新旧混跑。
     */
    public String diagJson() {
        if (!running) return "";
        return String.format(Locale.US,
                ",\"vol_q14\":%d,\"gain_q14\":%d,\"total_q14\":%d"
                        + ",\"sys_q14\":%d,\"sys_mute\":%d,\"raw_peak\":%.4f,\"post_peak\":%.4f"
                        // ★ 2.47：采集队列丢帧累计（电脑端直接看到"是不是手机在丢声音"）。
                        + ",\"cap_drop\":%d",
                diagMediaQ14, diagGainQ14, diagTotalQ14, diagSysQ14, diagSysMute,
                diagRawPeak, diagPostPeak, captureDrops);
    }

    // ------------------------------------------------------------ ★ 送声档位音量

    /**
     * ★ 2026-11-08：档位变化时更新媒体乘数（不重建采集，声音一秒都不断）。
     *
     * @param mode 1 = 外放档（乘 STREAM_MUSIC）；2 = 静音档（默认不乘）
     */
    public void setSendMode(int mode) {
        int m = mode >= 2 ? 2 : 1;
        if (m == sendMode) {
            return;
        }
        sendMode = m;
        applyVolumePolicy();
        Log.i(TAG, "送声档位 → " + SendVolume.text(m, silentVolPolicy, mediaVolQ14)
                + "（vol_source=" + volSource + "）");
    }

    /**
     * 静音档乘数策略：{@code internal_only}（默认，1.0）｜{@code last_nonzero}。
     * 只影响静音档；外放档永远乘当前系统媒体音量。
     */
    public void setSilentVolPolicy(String policy) {
        String p = SendVolume.normalizePolicy(policy);
        if (p.equals(silentVolPolicy)) {
            return;
        }
        silentVolPolicy = p;
        applyVolumePolicy();
        Log.i(TAG, "静音档乘数策略 → " + SendVolume.policyText(p)
                + "（media=" + String.format(Locale.US, "%.2f", mediaVolQ14 / (float) SendVolume.ONE) + "）");
    }

    /** 当前档位（1 外放 / 2 静音）。 */
    public int sendMode() {
        return sendMode;
    }

    /** 真正生效的档位名（external/silent）—— 统计包和电脑端都用它。 */
    public String volumeSource() {
        return volSource;
    }

    /** 静音档乘数策略（internal_only / last_nonzero）。 */
    public String silentVolPolicy() {
        return silentVolPolicy;
    }

    /** 重算"这一层乘多少"。档位/策略/系统音量的任何变化都走这里。 */
    private void applyVolumePolicy() {
        float vol = Engine.mediaVolumeRatioFor(appCtx);
        systemVolQ14 = SendVolume.q14(vol);
        // ★ 2.29.3 取证：实时索引 + mute 标志。
        try {
            AudioManager am = appCtx == null ? null
                    : (AudioManager) appCtx.getSystemService(Context.AUDIO_SERVICE);
            int idx = 0;
            int max = 1;
            if (am != null) {
                idx = am.getStreamVolume(AudioManager.STREAM_MUSIC);
                max = Math.max(1, am.getStreamMaxVolume(AudioManager.STREAM_MUSIC));
                diagSysQ14 = SendVolume.q14(idx / (float) max);
                diagSysMute = am.isStreamMute(AudioManager.STREAM_MUSIC) ? 1 : 0;
            }
            if (elevatedStream != null) {
                // ★ 2.72：无线调试采到的是「源 × 系统音量曲线(index) × 固定衰减 k」。
                //   媒体音量不再二次相乘（mediaVol=1），改由 elevatedSendQ14 统一换算：
                //   发送 = 线性音量比 / (k × 曲线幅度) → 手机 50% 时对端收到 -6dB（和投屏路径一致）；
                //   监听 = 1 / (k × 曲线幅度) → 还原到源电平，由扬声器设备音量正常缩放。
                // ★ 2.75（用户第 3 条）：系统媒体音量为 0 时直接把送出增益置 0 ——
                //   对端完全听不到本机，但本机听对端/AudioRecv 走 RealOutput 真实输出，不受影响。
                //   这样点对点/域里都能用系统音量键单独控制"别人听我多大声"。
                mediaVolQ14 = SendVolume.ONE;
                if (idx <= 0) {
                    elevatedSendQ14 = 0;
                    elevatedMonQ14 = 0;
                    elevatedNormGain = 0f;
                } else {
                    float curve = streamCurveAmplitude(am, idx, max);
                    float k = elevatedAtten > 0.02f ? elevatedAtten : 1f;
                    float denom = Math.max(0.0005f, k * curve);
                    // ★ 2026-12-30（用户反馈手机低音量送出白噪底噪）：不再用
                    //   linear/(k×曲线) 把发送电平拉回线性目标 —— REMOTE_SUBMIX 采到的
                    //   固定量化/电路底噪会随补偿倍数一起被放大，手机音量越低底噪越大。
                    //   现在发送端保持原样（1.0），手机音量降低时电脑听到自然变小，底噪不放大；
                    //   本机监听仍走 1/(k×曲线) 还原（后面还要再乘真实设备音量，净底噪不变）。
                    elevatedSendQ14 = Proto.GAIN_ONE;
                    float monG = 1f / denom;
                    elevatedMonQ14 = Math.round(Math.max(0.05f, Math.min(ELEVATED_GAIN_MAX, monG)) * SendVolume.ONE);
                    elevatedNormGain = 1f / denom;
                }
            } else {
                mediaVolQ14 = SendVolume.mediaQ14(sendMode, silentVolPolicy,
                        systemVolQ14, systemVolQ14);
                elevatedSendQ14 = SendVolume.ONE;
                elevatedMonQ14 = SendVolume.ONE;
                elevatedNormGain = 1f;
            }
        } catch (Throwable ignored) {
            mediaVolQ14 = SendVolume.mediaQ14(sendMode, silentVolPolicy,
                    systemVolQ14, systemVolQ14);
            elevatedNormGain = 1f;
        }
        volSource = SendVolume.modeName(sendMode);
    }

    // ------------------------------------------------------------ ★ 音源切换

    /**
     * 请求换音源。真正的重建在采集线程里做（先关旧的再开新的，不会有两路叠着发）。
     *
     * <p>如果请求的是本机声音但采不到（没授权 / 低于 Android 10 / ROM 阉割），
     * 采集线程会<b>停下并把原因写进 {@link #lastError()}</b>（<b>绝不自动改用麦克风</b>）。
     */
    public void setSourceKind(int kind) {
        if (kind == SRC_PLAYBACK && !playbackSupported()) {
            kind = SRC_MIC;         // 低版本没有这个能力，不装作能选
        }
        if (kind == wantSource && activeSource == kind) {
            return;
        }
        wantSource = kind;
        if (running) {
            switchPending = true;   // 线程没在跑就不用挂标记，start() 时会直接按 wantSource 打开
        }
    }

    /** 用户/引擎选的音源（可能因为不支持或采不到而和实际不一致）。 */
    public int requestedSourceKind() {
        return wantSource;
    }

    /** <b>实际</b>在采的音源；-1 = 还没打开。界面显示"现在送的是什么"必须用这个。 */
    public int activeSourceKind() {
        return activeSource;
    }

    /** 把授权拿到的 MediaProjection 交给采集端（采本机声音必须）。 */
    public void setProjection(MediaProjection p) {
        projection = p;
        // 换了（或丢了）授权就要重建 AudioRecord：老的那个绑在旧 projection 上，
        // 继续用只会得到一片静音，而且用户完全看不出来。
        if (running && wantSource == SRC_PLAYBACK) {
            switchPending = true;
        }
    }

    /** ★ 2026-12-29：非域外放档或需要兜底时置 true；域内激活/出声有无线调试时保持 false（优先 Elevated）。 */
    public void setPreferProjection(boolean on) {
        if (preferProjection == on) {
            return;
        }
        preferProjection = on;
        if (running && wantSource == SRC_PLAYBACK) {
            switchPending = true;
        }
    }

    public boolean preferProjection() {
        return preferProjection;
    }

    public boolean hasProjection() {
        return projection != null;
    }

    /** 实际采集用的采样率/声道数（正常就是 48000/2，降级过就写实际值）。 */
    public int captureRate() {
        return captureRate;
    }

    public int captureChannels() {
        return captureChannels;
    }

    /**
     * 已经连续多少毫秒没有采到非静音内容（elapsedRealtime 口径，0 = 没在采）。
     *
     * <p>为什么值得看：本机声音采到了、包也在发，但全是零 —— 这就是 DRM 保护内容
     * 或"主动禁止被采集的 App"最典型的样子。不写出来的话用户只会以为"这个功能坏了"。
     */
    public long silentMs() {
        if (!running || activeSource < 0) {
            return 0;
        }
        long t = lastLoudMs;
        return t <= 0 ? 0 : Math.max(0, SystemClock.elapsedRealtime() - t);
    }

    /** 这次采集里到底出过声音没有（配合 {@link #silentMs()} 区分"一直静音"和"刚刚静了"）。 */
    public boolean everLoud() {
        return everLoud;
    }

    /** 这次采集用的格式说明（诊断报告里用）。 */
    public String captureFormatText() {
        if (activeSource < 0) {
            return "还没打开采集";
        }
        StringBuilder sb = new StringBuilder();
        sb.append(captureRate).append("Hz ");
        sb.append(captureChannels == 1 ? "单声道" : "立体声");
        sb.append(" PCM16");
        if (resampler != null) {
            sb.append("（设备只给得出这个格式，已在发送前换算成 48000Hz 立体声）");
        }
        return sb.toString();
    }

    /**
     * 实时电平 0.0~1.0（峰值，快起慢落），界面画电平条用。
     * 取的是<b>加过音量之后</b>的值，也就是真正发出去的电平。
     */
    public float peak() {
        return peak;
    }

    /** 发送增益，0.0~2.0（1.0 = 原样）。界面「我们这一层的音量」滑杆接这里（只乘我们自己的 PCM）。 */
    public void setGain(float g) {
        setGainQ14(Math.round(Math.max(0f, Math.min(2f, g)) * Proto.GAIN_ONE));
    }

    public float gain() {
        return gainQ14 / (float) Proto.GAIN_ONE;
    }

    /** 直接写协议里的 Q14 定点增益。 */
    public void setGainQ14(int q14) {
        gainQ14 = Math.max(0, Math.min(Proto.GAIN_ONE * 2, q14));
    }

    public int gainQ14() {
        return gainQ14;
    }

    /** ★ 2.54.18：音量键控制的送出音量（0..1，0=对端完全听不到本机）。 */
    public void setSendKeyVolume(float v) {
        float x = Float.isNaN(v) ? 1f : Math.max(0f, Math.min(1f, v));
        keyGainQ14 = Math.round(x * Proto.GAIN_ONE);
    }

    public float sendKeyVolume() {
        return keyGainQ14 / (float) Proto.GAIN_ONE;
    }

    /** 运行中也能改目标（对端换 IP、用户改勾选都用得上）。单目标版本的便捷写法。 */
    public void setTarget(String host, int port) {
        this.host = host;
        this.port = port;
        fanout.setTargets(java.util.Collections.singletonList(host + ":" + port));
    }

    /**
     * ★ 设定"送给谁"（可以多台）。目标集合变化<b>不会重启采集</b> —— 麦克风/MediaProjection
     * 一直开着，只是每包多发给几个人或几个人不发而已。
     *
     * @param endpoints "host:port" 列表（Engine 按发现列表 + 用户勾选算出来）
     */
    /** ★ 2026-11-04：设置本机 originId（device_id 的稳定哈希，来自 Engine/Discovery）。 */
    public void setSelfOriginId(int originId) {
        this.selfOriginId = originId;
    }

    /** ★ 2026-11-04：当前所有目标是否都支持扩展段（都支持才发 originId/hop）。 */
    public void setExtEnabled(boolean enabled) {
        this.extEnabled = enabled;
    }

    /**
     * ★ 2.50：当前所有目标是否都声明能解 Opus（{@code opus_rx:1}）。
     *
     * <p>由 Engine 按目标集合每 150ms 刷新一次；只要有一台不支持就传 false，
     * 发送线程下一帧立刻回到 PCM16。编码器起不来/跟不上的设备会被
     * {@link #opusBlocked} 永久挡在门外（本次会话不再尝试）。
     */
    public void setOpusEnabled(boolean enabled) {
        this.opusWanted = enabled && !opusBlocked;
    }

    /** 现在实际用的编码（诊断/面板用；没在发时如实说"没在发"）。 */
    public String codecText() {
        if (!running) {
            return "没在发";
        }
        if (opusActive) {
            String who = opusNative
                    ? "系统编码器 " + opusEncoderName
                    : "Concentus 回退";
            return "Opus " + (OpusSoundEncoder.BITRATE / 1000) + "kbps（" + who
                    + "，20ms/包，约 24 KB/s）";
        }
        String s = "PCM16（1920 字节/包，192 KB/s）";
        String note = codecNote;
        if (note != null && note.length() > 0) {
            s += "；" + note;
        }
        return s;
    }

    /** 现在是不是真的在用 Opus 编（Engine 的带宽文案按它算）。 */
    public boolean opusActive() {
        return opusActive;
    }

    /** 队列满被丢掉的采集帧数（0 = 网络/编码一直跟得上）。 */
    public long captureDrops() {
        return captureDrops;
    }

    /**
     * ★ 2.51：编码耗时（人话）。系统 MediaCodec 是平台 native，不在这里计时；
     * Concentus 每 20ms 必须编完一包，平均超过 20ms 或最大经常 30ms+ 就说明 CPU 跟不上。
     */
    public String encodeCostText() {
        if (opusNative) {
            return "系统编码器（平台 libopus，不在这里计时）";
        }
        long n = encodeCount;
        if (n <= 0) {
            return "";
        }
        long avg = encodeSumMs / n;
        return "平均 " + avg + "ms / 最大 " + encodeMaxMs + "ms（每 20ms 编一包）";
    }

    public void setTargets(java.util.List<String> endpoints) {
        fanout.setTargets(endpoints);
        if (endpoints != null && !endpoints.isEmpty()) {
            String first = endpoints.get(0);
            int colon = first.lastIndexOf(':');
            if (colon > 0) {
                this.host = first.substring(0, colon);
                try {
                    this.port = Integer.parseInt(first.substring(colon + 1).trim());
                } catch (Throwable ignored) {
                    // 端口解析不了就保持原值
                }
            }
        }
    }

    /** 当前目标数（界面/诊断用）。 */
    public int targetCount() {
        return fanout.targetCount();
    }

    /** 目标列表的字符串（"192.168.0.109:47831 / …"，诊断报告用）。 */
    public String targetText() {
        return fanout.targetText();
    }

    /** 逐目标的发送统计（界面"送"电平条 + 诊断报告）。 */
    public java.util.List<SendFanout.TargetStats> targetStats() {
        return fanout.stats();
    }

    /** 发给某一台的电平 0~1（没送给它就是 0）。 */
    public float targetPeak(String host) {
        return fanout.peakFor(host);
    }

    /** ★ 设定"我送它的"增益（0~1.5，1.0 = 原样）。逐目标，各台互不影响。 */
    public void setTargetGain(String host, float g) {
        fanout.setTargetGain(host, g);
    }

    /** 某一台现在的发送增益。 */
    public float targetGain(String host) {
        return fanout.targetGain(host);
    }

    public String host() {
        return host;
    }

    public int port() {
        return port;
    }

    /** 本次会话的流标识（接收端按它分流）。 */
    public int ssrc() {
        return ssrc;
    }

    public long packetsSent() {
        return packetsSent;
    }

    public long bytesSent() {
        return bytesSent;
    }

    /** 发送失败的次数（对端关了、Wi-Fi 断了都算），界面"详情"里可以显示。 */
    public int sendErrors() {
        return sendErrors;
    }

    /** 实际打开的麦克风音源（MediaRecorder.AudioSource.*）；采本机声音时是 -1（没有麦克风音源这回事）。 */
    public int audioSource() {
        return audioSourceUsed;
    }

    public String lastError() {
        return lastError;
    }

    // ------------------------------------------------------------- 工作线程

    /** ★ 2.50：采集 → 发送之间传递的一帧（对象复用，稳态下不产生垃圾）。 */
    private static final class Frame {
        final byte[] pcm = new byte[FRAME_BYTES];
        int len;
        float peak;
        /** 上一帧因为队列满被丢了：这一帧开头做 2ms 淡入，避免硬切。 */
        boolean afterDrop;
        /** ★ 2.52：这一帧采集到的是静音（-72dB 以下）。 */
        boolean silent;
    }

    /**
     * 采集线程：只做 {@code AudioRecord.read()} + 音量 + 入队。
     *
     * <p><b>为什么单独一条线程</b>：手机上冷启动一个新 App 时，CPU/IO 会被抢；
     * 这条线程只要被调度走超过 80ms，AudioRecord 的环形缓冲就溢出、声音直接缺一块。
     * 它现在不编码、不碰 socket，优先级又提到 URGENT_AUDIO，被拖走的概率最小。
     */
    private void captureLoop() {
        android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_URGENT_AUDIO);
        int consecutiveErrors = 0;
        int reopenCount = 0;
        byte[] monBuf = new byte[FRAME_BYTES];
        try {
            acquireWifiLock();
            if (!openCapture()) {
                running = false;
                return;
            }
            // 开机这一次已经按最新的 wantSource 打开了，把可能残留的换音源标记清掉。
            switchPending = false;
            Log.i(TAG, "开始发送：目标 " + fanout.targetCount() + " 个（" + fanout.targetText()
                    + "）音源=" + sourceName(activeSource) + " ssrc=" + ssrc);

            while (running) {
                // ★ 换音源：只在这个线程里重建，先关旧的再开新的，绝不会两路声音叠着发。
                if (switchPending) {
                    switchPending = false;
                    clearQueue();       // 旧音源还没发出去的帧不能再送
                    if (!rebuildCapture()) {
                        note("换音源后采集打不开了，停止发送");
                        break;
                    }
                }
                // ★ 2.54.18：开机时音量太低没校准成 → 音量抬起来后补测一次（只用一次）。
                if (elevatedStream != null && !elevatedCalibDone) {
                    maybeCalibrateElevated();
                }
                // ★ 2.54.19：Elevated 采音中一旦蓝牙输出接通（媒体改走蓝牙 offload，remote_submix
                //   会变成全零），立即重建采集：有投屏授权就自动改走投屏，没有就停采并提示授权。
                if (elevatedStream != null) {
                    long nowRoute = SystemClock.elapsedRealtime();
                    if (nowRoute - lastRouteCheckMs >= 1500L) {
                        lastRouteCheckMs = nowRoute;
                        if (preferProjection || ElevatedAdb.mediaRouteBlocksElevated(appCtx)) {
                            Log.w(TAG, preferProjection
                                    ? "本机需要外放播放：停用 REMOTE_SUBMIX，改走系统投屏授权采集"
                                    : "蓝牙音频输出激活：REMOTE_SUBMIX 采不到蓝牙声音，重建采集");
                            switchPending = true;
                            continue;
                        }
                    }
                }

                Frame f = obtainFrame();
                int n = readFrame(f.pcm);
                if (n <= 0) {
                    recycleFrame(f);
                    if (n == AudioRecord.ERROR_INVALID_OPERATION || n == AudioRecord.ERROR_BAD_VALUE
                            || n == AudioRecord.ERROR_DEAD_OBJECT) {
                        if (consecutiveErrors++ > 20) {
                            // 音频服务重启（ERROR_DEAD_OBJECT）、或者投屏授权被系统收回，
                            // 都是会被用户感觉到的常见故障：重建一次采集就能继续，
                            // 而不是让"送声音"这个开关悄悄失效。
                            if (reopenCount++ > 5 || !rebuildCapture()) {
                                note(sourceShortName(wantSource) + "反复打开失败，停止发送：" + n);
                                break;
                            }
                            consecutiveErrors = 0;
                            continue;
                        }
                        sleepQuiet(10);
                        continue;
                    }
                    continue;   // 偶发负数，跳过这一块
                }
                consecutiveErrors = 0;
                reopenCount = 0;

                // 静音观察用的是【加 App 增益之前】的电平：用户把"我们这一层的音量"拖到 0 不该被当成
                // "采不到声音"（那会指向完全错误的排查方向）。
                float rawPeak = rawPeak(f.pcm);
                long nowMs = SystemClock.elapsedRealtime();
                if (lastMediaVolMs == 0 || nowMs - lastMediaVolMs >= 400) {
                    lastMediaVolMs = nowMs;
                    applyVolumePolicy();
                }
                long total = ((long) gainQ14 * mediaVolQ14) / Proto.GAIN_ONE;
                boolean elevatedNow = elevatedStream != null;
                // ★ 2.54.23：Elevated 的 rawPeak 已经被系统音量曲线压过（手机音量越低越小），
                //   静音门控必须按「源信号电平」判，否则正常音乐在低音量下会被误判成静音、
                //   整包替换成全零静音包 → 静音档/域激活在 K90 上一顿一顿。
                //   投屏与麦克风本来就在音量之前采，sourcePeak = rawPeak。
                float sourcePeak = rawPeak;
                if (elevatedNow) {
                    // ★ 2.72：无线调试采音：按「线性音量比 / (实测固定衰减 k × 系统音量曲线)」换算
                    //   （见 applyVolumePolicy；随音量变化每 400ms 更新）。
                    total = (total * elevatedSendQ14) / Proto.GAIN_ONE;
                    sourcePeak = Math.min(1f, rawPeak * elevatedNormGain);
                }
                // ★ 2.54.18：音量键送声增益（只影响发出去的电平，不动系统媒体音量/本机听感）。
                if (keyGainQ14 != Proto.GAIN_ONE) {
                    total = (total * keyGainQ14) / Proto.GAIN_ONE;
                }
                int totalQ14 = (int) Math.min(Math.round((double) Proto.GAIN_ONE * ELEVATED_GAIN_MAX), total);
                float p = applyGain(f.pcm, totalQ14);
                // ★ 2026-11-06（第 2 条取证）：记下乘数和增益前后的电平（供统计包上报）。
                diagGainQ14 = gainQ14;
                diagMediaQ14 = mediaVolQ14;
                diagTotalQ14 = totalQ14;
                diagRawPeak = rawPeak;
                diagPostPeak = p;
                if (sourcePeak > SILENCE_LEVEL) {
                    lastLoudMs = SystemClock.elapsedRealtime();
                    everLoud = true;
                }
                // 快起慢落，跟真实电平表的观感一致（否则数字每秒跳 100 次，根本看不清）。
                peak = p >= peak ? p : peak * 0.82f;

                f.len = FRAME_BYTES;
                f.peak = p;
                // ★ 2.52（用户"手机给电脑传有一点底噪"）：静音门控。
                //   源信号 -62dB 以下才当成静音，不再送编码器的量化噪声/底噪；
                //   发送线程会用静音包做保活（100ms 一个），链路不会因为长时间安静被收回。
                // ★ 2.54.23：判定改用 sourcePeak（Elevated 已换算回源电平），见上。
                f.silent = sourcePeak <= SILENCE_LEVEL;
                // ★ 2.72：无线调试采音时，系统把别的 App 的媒体输出改道到 remote_submix 虚拟输出，
                //   用户手机本身听不到。需要「外放」时（外放档 / 域内出声）把采到的声音按校准增益
                //   放回真实扬声器/耳机；音轨走真实输出，不会被 REMOTE_SUBMIX 再采回去。
                syncMonitor(elevatedNow);
                AudioTrack mon = monitorTrack;
                if (mon != null) {
                    if (f.silent) {
                        Arrays.fill(monBuf, (byte) 0);
                    } else {
                        System.arraycopy(f.pcm, 0, monBuf, 0, FRAME_BYTES);
                        // 监听回放还原到源电平（1/(k×曲线)），再由扬声器/耳机设备音量正常缩放。
                        applyGain(monBuf, elevatedMonQ14);
                    }
                    try {
                        mon.write(monBuf, 0, FRAME_BYTES, AudioTrack.WRITE_NON_BLOCKING);
                    } catch (Throwable ignored) {
                    }
                }
                enqueueFrame(f);
            }
        } catch (Throwable t) {
            note("采集线程异常退出：" + t);
        } finally {
            running = false;
            clearQueue();
            releaseMonitor();
            ElevatedAdb.setCapturing(false);
            joinQuiet(netWorker, 400);
            releaseAll();
            Log.i(TAG, "发送结束，共 " + packetsSent + " 包 / " + bytesSent + " 字节");
        }
    }

    /**
     * ★ 2.72：无线调试 REMOTE_SUBMIX 采音时的本机监听（外放档 / 域内出声）。
     * 只在「采的是本机声音 + 需要外放（sendMode==1）」时创建；静音档/激活时立刻释放。
     */
    private void syncMonitor(boolean elevatedNow) {
        boolean want = elevatedNow && activeSource == SRC_PLAYBACK && sendMode == 1 && running
                && appCtx != null;
        AudioTrack m = monitorTrack;
        if (want && m == null) {
            try {
                int minBuf = AudioTrack.getMinBufferSize(Proto.SAMPLE_RATE,
                        AudioFormat.CHANNEL_OUT_STEREO, AudioFormat.ENCODING_PCM_16BIT);
                int bufBytes = Math.max(minBuf > 0 ? minBuf : 0, FRAME_BYTES * 8);
                AudioFormat fmt = new AudioFormat.Builder()
                        .setSampleRate(Proto.SAMPLE_RATE)
                        .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                        .setChannelMask(AudioFormat.CHANNEL_OUT_STEREO)
                        .build();
                // ★ 2.54.18：监听回放（把被 REMOTE_SUBMIX 改道的本机媒体放回真实输出）保持媒体流，
                //   不把用户自己的音乐/视频送进语音通信处理通路；接收到的对端声音才用独立流。
                AudioAttributes attrs = new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_MEDIA)
                        .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                        .build();
                AudioTrack t = new AudioTrack.Builder()
                        .setAudioAttributes(attrs)
                        .setAudioFormat(fmt)
                        .setBufferSizeInBytes(bufBytes)
                        .setTransferMode(AudioTrack.MODE_STREAM)
                        .build();
                if (t.getState() != AudioTrack.STATE_INITIALIZED) {
                    try {
                        t.release();
                    } catch (Throwable ignored) {
                    }
                    return;
                }
                // 真实输出（有耳机/蓝牙选它，否则扬声器）：绕过 remote_submix，不形成回声。
                RealOutput.apply(appCtx, t, false);
                t.play();
                monitorTrack = t;
            } catch (Throwable t) {
                note("无线调试监听音轨创建失败：" + t);
            }
        } else if (!want && m != null) {
            monitorTrack = null;
            try {
                m.pause();
            } catch (Throwable ignored) {
            }
            try {
                m.flush();
            } catch (Throwable ignored) {
            }
            try {
                m.release();
            } catch (Throwable ignored) {
            }
        }
    }

    private void releaseMonitor() {
        AudioTrack m = monitorTrack;
        monitorTrack = null;
        if (m != null) {
            try {
                m.pause();
            } catch (Throwable ignored) {
            }
            try {
                m.flush();
            } catch (Throwable ignored) {
            }
            try {
                m.release();
            } catch (Throwable ignored) {
            }
        }
    }

    /**
     * 发送线程：按协商结果编 Opus 或 PCM16，再交给 {@link SendFanout} 发给所有目标。
     *
     * <p>网络再慢也只会让队列变深（然后丢最旧的帧），不会把采集线程一起拖死。
     */
    private void sendLoop() {
        // ★ 2.50.1：发送线程也要 URGENT_AUDIO。Opus 编码每 20ms 必须完成一包；
        //   用普通音频优先级时，手机冷启动 App 的 CPU 抢占会让它晚 50~100ms，
        //   包虽然发出去了，电脑端按时间戳判定却已经"迟到"（现场：晚到 2%、重同步 19 次）。
        android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_URGENT_AUDIO);
        final Proto.Pkt pkt = new Proto.Pkt(Proto.T_AUDIO);
        pkt.ssrc = ssrc;
        final int[] seq = {0};
        final float[] peak = {0f};
        final byte[] wire = new byte[Proto.HEADER_SIZE + Proto.EXT_SIZE
                + Math.max(FRAME_BYTES, OPUS_OUT_BYTES)];
        // ★ 2.51：编码器统一走 OpusFeed；系统 MediaCodec 出包是异步的（可能一次 0 个/1 个）。
        final OpusPacketSink sink = (data, len, frames) -> {
            pkt.codec = Proto.CODEC_OPUS;
            pkt.samples = frames;
            pkt.payload = data;
            pkt.payloadLen = len;
            sendOne(pkt, seq[0]++, peak[0], wire);
            return true;
        };
        OpusFeed opus = null;
        int slow = 0;
        boolean wasSilent = false;
        boolean accVoice = false;   // ★ 2.54.21：当前 20ms 累加包里是否含非静音帧

        try {
            while (running || !sendQueue.isEmpty()) {
                Frame f;
                try {
                    f = sendQueue.poll(50, TimeUnit.MILLISECONDS);
                } catch (InterruptedException e) {
                    break;
                }
                if (f == null) {
                    continue;
                }
                try {
                    boolean wantOpus = opusWanted && !opusBlocked;
                    if (wantOpus && opus == null) {
                        opus = createOpus();
                    }
                    boolean useOpus = wantOpus && opus != null;
                    if (!useOpus) {
                        opusActive = false;
                        opusAccBytes = 0;      // 切回 PCM：丢掉半包，避免两种编码混在一起
                        accVoice = false;
                        if (f.silent) {
                            wasSilent = true;
                            long nowMs = SystemClock.elapsedRealtime();
                            if (nowMs - lastPacketSentMs >= SILENCE_KEEPALIVE_MS) {
                                sendSilence(pkt, seq, false, wire);
                            }
                            continue;
                        }
                        if (f.afterDrop || wasSilent) {
                            fadeIn(f.pcm, SPLICE_FADE_FRAMES);
                            wasSilent = false;
                        }
                        sendPcm(pkt, seq, f, wire);
                        continue;
                    }
                    // ★ 2.54.21：Opus 固定每 20ms 一包，静音帧与有声帧进同一个 20ms 累加器。
                    //   旧逻辑遇到静音帧就清空 opusAcc、单个 10ms 静音帧也不发包：静音↔有声
                    //   每切换一次就少发 10ms 音频，发送总时长比真实时间短，接收端 ring 被慢慢
                    //   抽空、频繁欠载（用户听感：媒体有停顿/轻声时"一顿一顿"）。
                    //   现在一帧都不丢：全静音的 20ms 发 3 字节标准 Opus 静音包；混合包把静音帧
                    //   原样（≤ -62dB）一起编码，时间轴始终连续、边界不会出现 10ms 断口。
                    if (!f.silent) {
                        if (f.afterDrop || wasSilent) {
                            // 丢帧或从静音恢复：开头 2ms 淡入，避免硬切"咔"一声。
                            fadeIn(f.pcm, SPLICE_FADE_FRAMES);
                            wasSilent = false;
                        }
                        accVoice = true;
                        peak[0] = f.peak;
                    }
                    // 两帧 10ms 攒成 20ms 再编：和 NectarLink / 系统编码器的出包节奏一致。
                    System.arraycopy(f.pcm, 0, opusAcc, opusAccBytes, f.len);
                    opusAccBytes += f.len;
                    if (opusAccBytes < OPUS_PACKET_BYTES) {
                        continue;
                    }
                    opusAccBytes = 0;
                    if (!accVoice) {
                        wasSilent = true;
                        sendSilence(pkt, seq, true, wire);
                        continue;
                    }
                    accVoice = false;
                    long t0 = System.nanoTime();
                    boolean ok = opus.feed(opusAcc, OPUS_PACKET_BYTES, sink);
                    long costMs = (System.nanoTime() - t0) / 1_000_000L;
                    if (!opusNative) {
                        // 只有 Concentus 需要盯耗时；系统 MediaCodec 是平台 native。
                        encodeCount++;
                        encodeSumMs += costMs;
                        if (costMs > encodeMaxMs) {
                            encodeMaxMs = costMs;
                        }
                        slow = costMs >= OPUS_SLOW_MS ? slow + 1 : 0;
                    }
                    if (ok && (opusNative || slow < OPUS_SLOW_LIMIT)) {
                        opusActive = true;
                        continue;
                    }
                    // 系统编码器失败/Concentus 跟不上：先回退 Concentus，再不行回退 PCM。
                    boolean wasNative = opusNative;
                    opus.release();
                    opus = null;
                    opusActive = false;
                    if (wasNative) {
                        codecNote = "系统 Opus 编码器失败，已回退 Concentus";
                        opus = createConcentus();
                        if (opus != null && opus.feed(opusAcc, OPUS_PACKET_BYTES, sink)) {
                            opusActive = true;
                            continue;
                        }
                    }
                    blockOpus("Opus 编码跟不上实时（单包 " + costMs + "ms），已回退 PCM16");
                    sendPcm(pkt, seq, f, wire);
                } finally {
                    recycleFrame(f);
                }
            }
        } catch (Throwable t) {
            // 发送线程死了就等于"送声音"失效：必须让采集也停下，界面如实显示已停止，
            // 而不是让采集继续往一个没人取的队列里丢帧、用户却看到"正在送"。
            note("发送线程异常退出：" + t);
            running = false;
        } finally {
            if (opus != null) {
                opus.release();
            }
            opusActive = false;
        }
    }

    private void sendPcm(Proto.Pkt pkt, int[] seq, Frame f, byte[] wire) {
        pkt.codec = Proto.CODEC_PCM_S16;
        pkt.samples = Proto.FRAME_SAMPLES;
        pkt.payload = f.pcm;
        pkt.payloadLen = f.len;
        sendOne(pkt, seq[0]++, f.peak, wire);
    }

    /** ★ 2.52：静音保活包（Opus 用标准 20ms 静音包，PCM 用 10ms 全零）。 */
    private void sendSilence(Proto.Pkt pkt, int[] seq, boolean opus, byte[] wire) {
        if (opus) {
            pkt.codec = Proto.CODEC_OPUS;
            pkt.samples = OPUS_PACKET_FRAMES;
            pkt.payload = OPUS_SILENCE;
            pkt.payloadLen = OPUS_SILENCE.length;
            opusActive = true;
        } else {
            pkt.codec = Proto.CODEC_PCM_S16;
            pkt.samples = Proto.FRAME_SAMPLES;
            pkt.payload = PCM_SILENCE;
            pkt.payloadLen = PCM_SILENCE.length;
        }
        sendOne(pkt, seq[0]++, 0f, wire);
    }

    private void sendOne(Proto.Pkt pkt, int seq, float peak, byte[] wire) {
        pkt.seq = seq & 0xFFFF;                       // uint16 回绕
        // ★ 扩展段只在协商成功时写；否则 originId=0，encodeInto() 不会加 FLAG_EXT，
        //   老电脑收到的字节数、偏移、音频都和以前一模一样。
        pkt.originId = extEnabled ? selfOriginId : 0;
        pkt.hop = 0;
        // ★ 2.50.1（现场：电脑端晚到 2%、重同步 19 次）：时间戳必须是**真正发出去的这一刻**。
        //   2.50.0 记的是采集时刻，Opus 编码/线程被抢占的那几十毫秒没算进去；
        //   电脑端按采集时刻排播放头，缓冲被白白吃掉 20~50ms，于是周期性重同步。
        pkt.tsNs = System.currentTimeMillis() * 1_000_000L;
        pkt.gainQ14 = gainQ14;
        // ★ 一包只编码一次，然后分发给所有目标（所有人收到的字节完全一样）。
        int len = Proto.encodeInto(pkt, wire);
        // ★ 2.48：先把上一包原样再发一次（抗丢包），再发这一包 —— 顺序不能反。
        //   只冗余真正的音频包：静音保活包只有 3 字节，丢了下一包 100ms 内也会来。
        // ★ 2.74：这里必须看 payloadLen（音频负载），不能看 len（整包线长，含 28+ 字节头，
        //   静音包也永远 >16 → 之前静音保活包也被冗余发了两遍，白白翻倍占带宽）。
        boolean redundant = pkt.codec == Proto.CODEC_OPUS && pkt.payloadLen > 16;
        if (redundant && prevWasOpus && prevWireLen > 0) {
            int r = fanout.send(prevWire, prevWireLen, peak);
            if (r > 0) {
                packetsSent += r;
                bytesSent += (long) prevWireLen * r;
            }
        }
        int sent = fanout.send(wire, len, peak);
        lastPacketSentMs = SystemClock.elapsedRealtime();
        if (redundant) {
            if (prevWire == null || prevWire.length < len) {
                prevWire = new byte[Math.max(len, OPUS_OUT_BYTES)];
            }
            System.arraycopy(wire, 0, prevWire, 0, len);
            prevWireLen = len;
            prevWasOpus = true;
        } else {
            prevWireLen = 0;
            prevWasOpus = false;
        }
        if (sent > 0) {
            packetsSent += sent;
            bytesSent += (long) len * sent;
        } else {
            sendErrors++;
            // 一个目标都没有 / 全都发不出去：很常见（对端刚走），不要因此退出线程。
            if (sendErrors % 100 == 1) {
                note("这一包没有发出去（目标 " + fanout.targetCount() + " 个）");
            }
            sleepQuiet(5);
        }
    }

    /**
     * ★ 2.51：优先用系统 MediaCodec（底层 libopus，NectarLink 同款），没有就回退 Concentus。
     * 两条路都是 20ms 一包、VBR。
     */
    private OpusFeed createOpus() {
        OpusMediaCodecEncoder mc = OpusMediaCodecEncoder.create(OpusSoundEncoder.BITRATE);
        if (mc != null) {
            opusNative = true;
            opusEncoderName = mc.codecName();
            codecNote = "";
            Log.i(TAG, "Opus 编码器：系统 " + opusEncoderName + " / "
                    + OpusSoundEncoder.BITRATE + "bps / 20ms");
            return mc;
        }
        return createConcentus();
    }

    private OpusFeed createConcentus() {
        opusNative = false;
        opusEncoderName = "Concentus";
        try {
            OpusSoundEncoder e = new OpusSoundEncoder(OPUS_PACKET_FRAMES);
            Log.i(TAG, "Opus 编码器：Concentus VBR / " + OpusSoundEncoder.BITRATE
                    + "bps / 20ms");
            return e;
        } catch (Throwable t) {
            blockOpus("Opus 编码器起不来（" + t + "），已回退 PCM16");
            return null;
        }
    }

    /** 本次会话永久停用 Opus（设备编不动 / 编码失败），并如实记下原因。 */
    private void blockOpus(String why) {
        opusBlocked = true;
        opusWanted = false;
        opusActive = false;
        opusNative = false;
        codecNote = why;
        Log.w(TAG, why);
    }

    /**
     * 把采集好的一帧放进队列。队列满（发送线程被网络/编码拖住超过 80ms）时
     * <b>丢最旧的那一帧</b>，并给新帧打上"前面缺了一段"的标记。
     *
     * <p>为什么不阻塞采集：阻塞等于把网络延迟原封不动变成声音延迟，而且会连带
     * AudioRecord 溢出。丢一帧的听感是一个很短的缺口；越积越多的听感是"越来越卡"。
     */
    private void enqueueFrame(Frame f) {
        if (sendQueue.offer(f)) {
            return;
        }
        Frame dropped = sendQueue.poll();
        if (dropped != null) {
            captureDrops++;
            f.afterDrop = true;
            recycleFrame(dropped);
        }
        if (!sendQueue.offer(f)) {
            recycleFrame(f);
        }
    }

    private void clearQueue() {
        Frame f;
        while ((f = sendQueue.poll()) != null) {
            recycleFrame(f);
        }
        opusAccBytes = 0;   // 半包也丢掉，避免换音源/重启时把旧声音拼进新包
    }

    private Frame obtainFrame() {
        synchronized (poolLock) {
            Frame f = framePool.pollLast();
            if (f != null) {
                f.afterDrop = false;
                return f;
            }
        }
        return new Frame();
    }

    private void recycleFrame(Frame f) {
        if (f == null) {
            return;
        }
        synchronized (poolLock) {
            if (framePool.size() < SEND_QUEUE_FRAMES + 4) {
                framePool.addLast(f);
            }
        }
    }

    /** 把开头 {@code frames} 帧做线性淡入（16 位小端交错立体声）。 */
    private static void fadeIn(byte[] buf, int frames) {
        int samples = Math.min(buf.length / 2, frames * Proto.CHANNELS);
        if (samples <= 1) {
            return;
        }
        for (int i = 0; i < samples; i++) {
            float g = i / (float) (samples - 1);
            int off = i * 2;
            int v = (short) ((buf[off] & 0xFF) | ((buf[off + 1] & 0xFF) << 8));
            int out = Math.round(v * g);
            buf[off] = (byte) out;
            buf[off + 1] = (byte) (out >> 8);
        }
    }

    /** 取一帧（480 帧立体声 PCM16）。直接采集或换算，都会把 {@code frame} 填满。 */
    private int readFrame(byte[] frame) {
        // ★ 2.65：Elevated 路线 —— 助手 socket 就是 48k 立体声 PCM16（1920 字节 = 10ms）。
        ElevatedAdb.Stream es = elevatedStream;
        if (es != null) {
            int got = 0;
            try {
                while (got < FRAME_BYTES) {
                    int n = es.input.read(frame, got, FRAME_BYTES - got);
                    if (n <= 0) {
                        return got > 0 ? got : AudioRecord.ERROR_DEAD_OBJECT;
                    }
                    got += n;
                }
                return got;
            } catch (Throwable t) {
                return AudioRecord.ERROR_DEAD_OBJECT;
            }
        }
        AudioRecord rec = record;
        if (rec == null) {
            return AudioRecord.ERROR_INVALID_OPERATION;
        }
        Resampler rs = resampler;
        if (rs == null) {
            int n = rec.read(frame, 0, FRAME_BYTES);
            if (n > 0 && n < FRAME_BYTES) {
                // 短读：补齐成固定 480 帧，接收端就不用处理变长包（丢的是几毫秒静音，听不出来）。
                Arrays.fill(frame, n, FRAME_BYTES, (byte) 0);
            }
            return n;
        }
        return rs.fill(rec, frame, Proto.FRAME_SAMPLES);
    }

    /**
     * 按 wantSource 打开采集。打不开就返回 false（调用方负责收尾）。
     *
     * <p>本机声音打不开时<b>返回 false 停下</b>（绝不自动改用麦克风）：界面据此显示
     * "已停止 + 原因"（见 Engine.sourceStateText）。
     */
    private boolean openCapture() {
        closeRecord();                  // 保险：任何情况下都不允许两份采集并存
        captureProblem = "";            // 清空上一次的原因，免得报出一条早就过时的解释
        Capture c = null;
        if (wantSource == SRC_PLAYBACK) {
            if (!playbackSupported()) {
                captureProblem = "你的安卓版本低于 Android 10，系统没有「采集本机声音」这个能力";
            } else {
                // ★ 2.75（用户第 1、3 条）：
                //   · 已配对无线调试 → **优先**走 Elevated（REMOTE_SUBMIX）：
                //     1) 免弹窗（NectarLink 同款，App 重启也不用重新授权）；
                //     2) 系统媒体音量直接决定送出去的电平，而本机收听（RealOutput 显式路由到
                //        真实扬声器/耳机）不受影响 —— 静音档/域激活下也能独立调"对方听我多大声"。
                //   · 助手失败（无线调试被关）才退回 MediaProjection（如果之前授权过）；
                //     2.72/2.73 已修掉 REMOTE_SUBMIX 的"静音采到全零 / 把自己播放采回来"两个问题。
                if (appCtx != null && ElevatedAdb.isUsable(appCtx)
                        && ElevatedAdb.mediaRouteBlocksElevated(appCtx)) {
                    note("检测到蓝牙音频输出：无线调试采音采不到蓝牙声音，改用系统投屏授权采集");
                }
                if (preferProjection) {
                    note("外放/出声播放：改用系统投屏授权采集（媒体输出不改道，不再用监听音轨回路）");
                }
                if (appCtx != null && !preferProjection && ElevatedAdb.canUseElevatedForRoute(appCtx)) {
                    try {
                        ElevatedAdb.Stream es = ElevatedAdb.openAudio(appCtx);
                        if (es == null) {
                            // ★ 2026-12-28：助手没返回流也按「无线调试不通」处理，让 UI 自动走共享屏幕兜底。
                            ElevatedAdb.setCapturing(false);
                            ElevatedAdb.markUnavailable("采音：无线调试助手未返回音频流");
                            note("Elevated 采音不可用（改用系统投屏授权）：助手未返回音频流");
                        }
                        if (es != null) {
                            elevatedStream = es;
                            ElevatedAdb.setCapturing(true);
                            record = null;
                            resampler = null;
                            captureRate = Proto.SAMPLE_RATE;
                            captureChannels = Proto.CHANNELS;
                            activeSource = SRC_PLAYBACK;
                            audioSourceUsed = -1;
                            peak = 0f;
                            lastLoudMs = SystemClock.elapsedRealtime();
                            everLoud = false;
                            // ★ 2.72：先自校准一次机型固定衰减（极低测试音走 remote_submix，听不到），
                            //   否则 realme 这类机型采到的电平只有源信号的 ~27%，对端听感"很轻"。
                            // ★ 2.54.18：优先用上次保存的 k；没有或这次音量太低时延后补测，
                            //   绝不把低音量探测失败当成 k=1.0 一直用（K90 极低音量根因之一）。
                            loadElevatedAtten();
                            if (!elevatedCalibDone) {
                                calibrateElevated(es);
                            }
                            applyVolumePolicy();
                            note("本机声音：Elevated 无线调试助手采音（免弹窗）· 固定衰减 k="
                                    + String.format(Locale.US, "%.2f", elevatedAtten));
                            return true;
                        }
                    } catch (Throwable t) {
                        ElevatedAdb.setCapturing(false);
                        ElevatedAdb.markUnavailable("采音：" + t);
                        note("Elevated 采音不可用（改用系统投屏授权）：" + t);
                    }
                }
                if (c == null && projection != null) {
                    c = openPlaybackCapture(projection);
                }
                if (c == null) {
                    if (captureProblem.length() == 0) {
                        if (projection == null && preferProjection) {
                            captureProblem = "外放档/域内出声需要系统投屏授权采集（点「继续」授权一次；只传声音，授权后本机正常外放）";
                        } else if (projection == null && ElevatedAdb.mediaRouteBlocksElevated(appCtx)) {
                            captureProblem = "检测到蓝牙音频输出：无线调试采音采不到蓝牙声音，请允许「屏幕共享/投屏」授权（或断开蓝牙后再进域）";
                        } else {
                            captureProblem = projection == null
                                ? "还没拿到采音授权（应用内选「配对无线调试」可免弹窗；或选「继续」弹一次系统授权）"
                                : "系统投屏采音通路打不开（授权可能已失效，重新点一次送声音/进域授权）";
                        }
                    }
                    String why = captureProblem;
                    // ★ 绝不自动改用麦克风：只如实记下原因（界面据此显示"已停止 + 原因"）。
                    note("本机声音采不到：" + why + "（不会自动改用麦克风）");
                    captureProblem = why;
                }
            }
        } else {
            c = openMicCapture();
        }
        if (c == null) {
            if (wantSource == SRC_MIC) {
                note("没有可用的麦克风音源（RECORD_AUDIO 权限给了吗？）");
            }
            return false;
        }
        record = c.rec;
        resampler = c.rs;
        captureRate = c.rate;
        captureChannels = c.channels;
        activeSource = c.kind;
        audioSourceUsed = c.kind == SRC_MIC ? c.micSource : -1;
        peak = 0f;
        lastLoudMs = SystemClock.elapsedRealtime();
        everLoud = false;
        try {
            c.rec.startRecording();
        } catch (Throwable t) {
            note("startRecording 抛异常：" + t);
            closeRecord();
            return false;
        }
        if (c.rec.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) {
            note(c.kind == SRC_PLAYBACK ? "本机声音 startRecording 失败（授权被系统收回了？）"
                    : "麦克风 startRecording 失败（权限被拒？）");
            closeRecord();
            return false;
        }
        if (c.kind != wantSource) {
            // 退回麦克风了：activeSource 和 wantSource 不一致，界面据此显示警告。
            activeSource = c.kind;
        }
        return true;
    }

    /** ★ 2.54.18：载入上次成功校准的 k（同一台设备跨会话复用，低音量启动不再退化成 1.0）。 */
    private void loadElevatedAtten() {
        elevatedAtten = 1f;
        elevatedCalibDone = false;
        elevatedCalibAttempts = 0;
        elevatedCalibTryMs = 0L;
        try {
            if (appCtx == null) {
                return;
            }
            float saved = appCtx.getSharedPreferences("audiomixing", Context.MODE_PRIVATE)
                    .getFloat(PREF_ELEVATED_K, 0f);
            if (saved >= 0.05f && saved <= 3f) {
                elevatedAtten = saved;
                elevatedCalibDone = true;
            }
        } catch (Throwable ignored) {
        }
    }

    private void saveElevatedAtten(float k) {
        try {
            if (appCtx != null) {
                appCtx.getSharedPreferences("audiomixing", Context.MODE_PRIVATE).edit()
                        .putFloat(PREF_ELEVATED_K, k).apply();
            }
        } catch (Throwable ignored) {
        }
    }

    /** ★ 2.54.18：采音线程里音量合适时补测一次校准（限频，避免每帧播测试音）。 */
    private void maybeCalibrateElevated() {
        ElevatedAdb.Stream es = elevatedStream;
        if (es == null || elevatedCalibDone || elevatedCalibAttempts >= 5) {
            return;
        }
        long now = SystemClock.elapsedRealtime();
        if (now - elevatedCalibTryMs < 1500L) {
            return;
        }
        elevatedCalibTryMs = now;
        try {
            int[] vim = volumeIndexAndMax(appCtx);
            if (vim[1] <= 0 || vim[0] <= 0 || vim[0] / (float) vim[1] < 0.05f) {
                return;
            }
            if (streamCurveAmplitude(vim[0], vim[1]) < 0.003f) {
                return;   // 音量仍太低，测不准；等音量升上来再说（不消耗尝试次数）
            }
            elevatedCalibAttempts++;
            Log.i(TAG, "校准补测 #" + elevatedCalibAttempts + "：idx="
                    + vim[0] + "/" + vim[1]);
            if (calibrateElevated(es)) {
                applyVolumePolicy();
                Log.i(TAG, "无线调试采音校准完成：固定衰减 k="
                        + String.format(Locale.US, "%.2f", elevatedAtten));
            }
        } catch (Throwable t) {
            Log.w(TAG, "无线调试采音校准重试失败：" + t);
        }
    }

    /**
     * ★ 2.72 / 2.54.18：无线调试 REMOTE_SUBMIX 采音的自动校准 —— 测出本机固定衰减 k。
     *
     * <p>做法：助手采音期间系统会把普通媒体输出切到 remote_submix；播 250ms、幅度 6144 的
     * 440Hz 正弦（没有 preferred device → 走虚拟输出，人听不到），对采到的 PCM 用 440Hz
     * 相关（10 帧=100ms=44 个整周期）取基波幅度，再除以系统音量曲线得到固定衰减 k。
     * 用 440Hz 相关而不是整段峰值：用户当时正在放歌/看视频也不会污染测量。
     * 低音量（索引 0/曲线过小）测不出时返回 false，保留历史 k（没有就先按 1.0），
     * 等音量升上来由 {@link #maybeCalibrateElevated()} 补测。
     */
    private boolean calibrateElevated(ElevatedAdb.Stream es) {
        float prevAtten = elevatedAtten > 0.02f ? elevatedAtten : 1f;
        AudioTrack probe = null;
        try {
            if (es == null || appCtx == null) {
                return false;
            }
            int[] vim = volumeIndexAndMax(appCtx);
            int idx = vim[0];
            int max = Math.max(1, vim[1]);
            if (idx <= 0) {
                return false;
            }
            float linear = Math.min(1f, idx / (float) max);
            if (linear < 0.05f) {
                return false;
            }
            float curve = streamCurveAmplitude(idx, max);
            if (curve < 0.003f) {
                // 后级衰减太大，采到的测试音只剩几个 LSB，测不准
                Log.i(TAG, "校准跳过：音量曲线过小 idx=" + idx + "/" + max
                        + " curve=" + String.format(Locale.US, "%.4f", curve));
                return false;
            }
            Log.i(TAG, "校准探测开始：idx=" + idx + "/" + max
                    + " curve=" + String.format(Locale.US, "%.3f", curve)
                    + " prevK=" + String.format(Locale.US, "%.2f", prevAtten));
            final int amp = 6144;                       // 0.1875 full-scale
            final int MAX_FRAMES = 60;                  // 最多读 600ms
            byte[] frame = new byte[FRAME_BYTES];
            AudioFormat fmt = new AudioFormat.Builder()
                    .setSampleRate(Proto.SAMPLE_RATE)
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_STEREO)
                    .build();
            AudioAttributes attrs = new AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                    .build();
            int minBuf = AudioTrack.getMinBufferSize(Proto.SAMPLE_RATE,
                    AudioFormat.CHANNEL_OUT_STEREO, AudioFormat.ENCODING_PCM_16BIT);
            probe = new AudioTrack.Builder()
                    .setAudioAttributes(attrs)
                    .setAudioFormat(fmt)
                    .setBufferSizeInBytes(Math.max(minBuf > 0 ? minBuf : 0, FRAME_BYTES * 4))
                    .setTransferMode(AudioTrack.MODE_STREAM)
                    .build();
            if (probe.getState() != AudioTrack.STATE_INITIALIZED) {
                Log.w(TAG, "校准失败：探针 AudioTrack 未初始化 state=" + probe.getState());
                return false;
            }
            // 先把助手 socket 里启动瞬间积压的旧帧读掉（否则会全部读到静音，校准误判失败）。
            try {
                byte[] sink = new byte[FRAME_BYTES];
                for (int d = 0; d < 40; d++) {
                    int avail = es.input.available();
                    if (avail <= 0) {
                        break;
                    }
                    int n = es.input.read(sink, 0, Math.min(avail, sink.length));
                    if (n <= 0) {
                        break;
                    }
                }
            } catch (Throwable ignored) {
            }
            probe.play();
            final AudioTrack pTrack = probe;
            Thread writer = new Thread(new Runnable() {
                @Override
                public void run() {
                    short[] b = new short[Proto.FRAME_SAMPLES * Proto.CHANNELS];
                    for (int k = 0; k < 25; k++) {
                        for (int i = 0; i < Proto.FRAME_SAMPLES; i++) {
                            double ph = 2.0 * Math.PI * 440.0 * (k * Proto.FRAME_SAMPLES + i) / Proto.SAMPLE_RATE;
                            short v = (short) Math.round(amp * Math.sin(ph));
                            b[i * 2] = v;
                            b[i * 2 + 1] = v;
                        }
                        try {
                            pTrack.write(b, 0, b.length);
                        } catch (Throwable t) {
                            break;
                        }
                    }
                }
            }, "am-cal-tone");
            writer.setDaemon(true);
            writer.start();
            double[] re = new double[MAX_FRAMES];
            double[] ims = new double[MAX_FRAMES];
            int peak = 0;
            int gotFr = 0;
            long deadline = SystemClock.elapsedRealtime() + 1500L;
            while (gotFr < MAX_FRAMES && SystemClock.elapsedRealtime() < deadline) {
                int got = readFully(es.input, frame, 0, FRAME_BYTES);
                if (got < FRAME_BYTES) {
                    break;
                }
                int startSample = gotFr * Proto.FRAME_SAMPLES;
                double sr = 0.0;
                double si = 0.0;
                for (int i = 0; i < Proto.FRAME_SAMPLES; i++) {
                    int o = i * 4;   // 左声道 16-bit（2 声道 × 2 字节）
                    int v = (short) ((frame[o] & 0xFF) | ((frame[o + 1] & 0xFF) << 8));
                    int a = v < 0 ? -v : v;
                    if (a > peak) {
                        peak = a;
                    }
                    if (gotFr >= 3) {
                        double ph = 2.0 * Math.PI * 440.0 * (startSample + i) / Proto.SAMPLE_RATE;
                        double s = v / 32768.0;
                        sr += s * Math.cos(ph);
                        si += s * Math.sin(ph);
                    }
                }
                re[gotFr] = sr;
                ims[gotFr] = si;
                gotFr++;
            }
            try {
                writer.join(250);
            } catch (InterruptedException ignored) {
                Thread.currentThread().interrupt();
            }
            if (gotFr >= 13 && peak >= 12) {
                double best = 0.0;
                for (int s = 3; s + 10 <= gotFr; s++) {
                    double sr = 0.0;
                    double si = 0.0;
                    for (int k = 0; k < 10; k++) {
                        sr += re[s + k];
                        si += ims[s + k];
                    }
                    double a = 2.0 * Math.sqrt(sr * sr + si * si) / (10.0 * Proto.FRAME_SAMPLES);
                    if (a > best) {
                        best = a;
                    }
                }
                if (best >= 0.00025) {
                    // 采到的 440Hz 幅度比 = k × 系统音量曲线(index)。
                    float ratio = (float) (best / (amp / 32768.0));
                    if (ratio >= 0.001f && ratio <= 2.5f) {
                        float k = ratio / curve;
                        if (k >= 0.05f && k <= 3f) {
                            elevatedAtten = k;
                            elevatedCalibDone = true;
                            saveElevatedAtten(k);
                            Log.i(TAG, "无线调试采音校准：k="
                                    + String.format(Locale.US, "%.2f", k)
                                    + "（volume " + idx + "/" + max + "，curve="
                                    + String.format(Locale.US, "%.3f", curve) + "）");
                            return true;
                        }
                        Log.w(TAG, "校准失败：k 越界 k=" + String.format(Locale.US, "%.3f", k)
                                + " ratio=" + String.format(Locale.US, "%.4f", ratio)
                                + " curve=" + String.format(Locale.US, "%.4f", curve)
                                + " got=" + gotFr + " peak=" + peak);
                    } else {
                        Log.w(TAG, "校准失败：ratio 越界 ratio="
                                + String.format(Locale.US, "%.4f", ratio)
                                + " best=" + String.format(Locale.US, "%.5f", best)
                                + " got=" + gotFr + " peak=" + peak);
                    }
                } else {
                    Log.w(TAG, "校准失败：440Hz 幅度过小 best="
                            + String.format(Locale.US, "%.5f", best)
                            + " got=" + gotFr + " peak=" + peak);
                }
            } else {
                Log.w(TAG, "校准失败：采音数据不足 got=" + gotFr + " peak=" + peak);
            }
            elevatedAtten = prevAtten;
            return false;
        } catch (Throwable t) {
            elevatedAtten = prevAtten;
            Log.w(TAG, "无线调试采音校准失败（沿用 k="
                    + String.format(Locale.US, "%.2f", prevAtten) + "）：" + t);
            return false;
        } finally {
            if (probe != null) {
                try {
                    probe.stop();
                } catch (Throwable ignored) {
                }
                try {
                    probe.release();
                } catch (Throwable ignored) {
                }
            }
        }
    }

    /** 当前媒体音量索引与最大值（取不到返回 {0,1}）。 */
    private static int[] volumeIndexAndMax(Context ctx) {
        int[] out = new int[]{0, 1};
        try {
            if (ctx == null) {
                return out;
            }
            AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
            if (am != null) {
                out[0] = Math.max(0, am.getStreamVolume(AudioManager.STREAM_MUSIC));
                out[1] = Math.max(1, am.getStreamMaxVolume(AudioManager.STREAM_MUSIC));
            }
        } catch (Throwable ignored) {
        }
        return out;
    }

    /**
     * ★ 2.72：系统媒体音量曲线在某个索引上的线性幅度（0..1）。
     * API 28+ 直接问系统 {@code getStreamVolumeDb}（ColorOS 等非线性曲线也准）；老系统按索引线性近似。
     */
    private static float streamCurveAmplitude(AudioManager am, int idx, int max) {
        int m = Math.max(1, max);
        int i = Math.max(0, Math.min(m, idx));
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P && am != null) {
            try {
                float db = am.getStreamVolumeDb(AudioManager.STREAM_MUSIC, i,
                        AudioDeviceInfo.TYPE_BUILTIN_SPEAKER);
                if (db == Float.NEGATIVE_INFINITY) {
                    return 0.0005f;
                }
                if (!Float.isNaN(db) && !Float.isInfinite(db)) {
                    double a = Math.pow(10.0, db / 20.0);
                    return (float) Math.max(0.0005, Math.min(1.0, a));
                }
            } catch (Throwable ignored) {
            }
        }
        return Math.max(0.0005f, i / (float) m);
    }

    private float streamCurveAmplitude(int idx, int max) {
        AudioManager am = null;
        try {
            if (appCtx != null) {
                am = (AudioManager) appCtx.getSystemService(Context.AUDIO_SERVICE);
            }
        } catch (Throwable ignored) {
        }
        return streamCurveAmplitude(am, idx, max);
    }

    /** 从流里读满 len 字节；对端关闭返回已读数。 */
    private static int readFully(java.io.InputStream in, byte[] buf, int off, int len) throws IOException {
        int got = 0;
        while (got < len) {
            int n = in.read(buf, off + got, len - got);
            if (n <= 0) {
                break;
            }
            got += n;
        }
        return got;
    }

    /** 采集线程里换音源：先关旧的，再按当前 wantSource 开新的（同一个线程，绝不并发）。 */
    private boolean rebuildCapture() {
        Log.i(TAG, "换音源 → " + sourceName(wantSource));
        return openCapture();
    }

    /** 关掉当前的 AudioRecord（stop + release），并把状态清干净。 */
    private void closeRecord() {
        ElevatedAdb.Stream es = elevatedStream;
        elevatedStream = null;
        if (es != null) {
            try {
                es.close();
            } catch (Throwable ignored) {
            }
        }
        ElevatedAdb.setCapturing(false);
        elevatedAtten = 1f;
        elevatedCalibDone = false;
        elevatedCalibTryMs = 0L;
        elevatedCalibAttempts = 0;
        elevatedSendQ14 = Proto.GAIN_ONE;
        elevatedMonQ14 = Proto.GAIN_ONE;
        elevatedNormGain = 1f;
        releaseMonitor();
        AudioRecord rec = record;
        record = null;
        resampler = null;
        activeSource = -1;
        if (rec != null) {
            try {
                if (rec.getRecordingState() == AudioRecord.RECORDSTATE_RECORDING) {
                    rec.stop();
                }
            } catch (Throwable ignored) {
                // 已经被系统收掉时会抛，忽略
            }
            try {
                rec.release();
            } catch (Throwable ignored) {
                // 同上
            }
        }
        peak = 0f;
    }

    /**
     * 打开「本机正在播放的声音」。
     *
     * <p>关键点：{@code AudioRecord.Builder} 上<b>只能设</b> playback capture 配置，
     * <b>不能同时设音源</b>（设了会抛 UnsupportedOperationException）——
     * 这也是"采本机声音"和"采麦克风"在代码上必须分成两条路的原因。
     *
     * <p>格式按 48000/立体声 起试：绝大多数设备一次就成，走的是零拷贝那条路。
     * 少数机型只给得出 44100 或单声道，就降级并用 {@link Resampler} 换算成协议格式 ——
     * 不然对端听到的会整体变调。
     */
    private Capture openPlaybackCapture(MediaProjection p) {
        AudioPlaybackCaptureConfiguration cfg;
        try {
            AudioPlaybackCaptureConfiguration.Builder b =
                    new AudioPlaybackCaptureConfiguration.Builder(p);
            for (int usage : PLAYBACK_USAGES) {
                b.addMatchingUsage(usage);
            }
            // ★ 2026-12-20「私域」防回声：绝不采到本 App 自己播出去的私域混合声（否则会无限回灌）。
            try {
                b.excludeUid(android.os.Process.myUid());
            } catch (Throwable ignored) {
            }
            cfg = b.build();
        } catch (Throwable t) {
            // 授权被收回、或者 ROM 把这条 API 砍了：如实记下来，退回麦克风。
            captureProblem = "系统拒绝了本机声音采集（" + t + "）";
            return null;
        }
        for (int[] fmt : playbackFormats()) {
            int rate = fmt[0];
            int ch = fmt[1];
            AudioRecord rec = null;
            try {
                int mask = (ch == 1) ? AudioFormat.CHANNEL_IN_MONO : AudioFormat.CHANNEL_IN_STEREO;
                int minBuf = AudioRecord.getMinBufferSize(rate, mask, AudioFormat.ENCODING_PCM_16BIT);
                if (minBuf <= 0) {
                    minBuf = FRAME_BYTES * CAPTURE_BUFFER_BLOCKS;
                }
                // 硬件缓冲至少留 8 块（80ms），防止线程被调度走时采集溢出丢样本；
                // read() 仍按 10ms 返回，稳态延迟不变。
                int bufBytes = Math.max(minBuf, FRAME_BYTES * CAPTURE_BUFFER_BLOCKS);
                AudioFormat af = new AudioFormat.Builder()
                        .setSampleRate(rate)
                        .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                        .setChannelMask(mask)
                        .build();
                rec = new AudioRecord.Builder()
                        .setAudioFormat(af)
                        .setBufferSizeInBytes(bufBytes)
                        .setAudioPlaybackCaptureConfig(cfg)   // ★ 这一行就是"采本机声音"
                        .build();
                if (rec.getState() == AudioRecord.STATE_INITIALIZED) {
                    Resampler rs = (rate == Proto.SAMPLE_RATE && ch == Proto.CHANNELS)
                            ? null : new Resampler(rate, ch, Proto.FRAME_SAMPLES);
                    Log.i(TAG, "本机声音采集已打开：" + rate + "Hz/" + ch + "ch"
                            + (rs == null ? "（零拷贝）" : "（发送前换算）"));
                    return new Capture(rec, rs, SRC_PLAYBACK, rate, ch, -1);
                }
                rec.release();
                rec = null;
                Log.w(TAG, "本机声音采集 " + rate + "Hz/" + ch + "ch 打不开，试下一个格式");
            } catch (Throwable t) {
                if (rec != null) {
                    try {
                        rec.release();
                    } catch (Throwable ignored) {
                    }
                }
                captureProblem = "本机声音采集打不开（" + t + "）";
                Log.w(TAG, "本机声音采集失败 " + rate + "Hz/" + ch + "ch", t);
            }
        }
        if (captureProblem.length() == 0) {
            captureProblem = "这台设备的系统声音采集通路打不开（有些厂商 ROM 阉割了 AudioPlaybackCapture）";
        }
        return null;
    }

    /** 本机声音的候选格式：48000/立体声 → 48000/单声道 → 设备原生采样率的立体声/单声道。 */
    private int[][] playbackFormats() {
        int devRate = 0;                    // 设备音频通路的原生采样率（变量名不能叫 native，那是关键字）
        try {
            AudioManager am = (AudioManager) appCtx.getSystemService(Context.AUDIO_SERVICE);
            if (am != null) {
                String s = am.getProperty(AudioManager.PROPERTY_OUTPUT_SAMPLE_RATE);
                if (s != null && s.trim().length() > 0) {
                    devRate = Integer.parseInt(s.trim());
                }
            }
        } catch (Throwable ignored) {
            // 拿不到就用默认，不影响主路径
        }
        if (devRate <= 0 || devRate == Proto.SAMPLE_RATE) {
            return new int[][]{{Proto.SAMPLE_RATE, 2}, {Proto.SAMPLE_RATE, 1}};
        }
        return new int[][]{
                {Proto.SAMPLE_RATE, 2},
                {Proto.SAMPLE_RATE, 1},
                {devRate, 2},
                {devRate, 1},
        };
    }

    /** 打开麦克风（原来的那条路，一行逻辑都没改）。 */
    private Capture openMicCapture() {
        int minBuf;
        try {
            minBuf = AudioRecord.getMinBufferSize(Proto.SAMPLE_RATE,
                    AudioFormat.CHANNEL_IN_STEREO, AudioFormat.ENCODING_PCM_16BIT);
        } catch (Throwable t) {
            minBuf = AudioRecord.ERROR;
        }
        if (minBuf <= 0) {
            // 极少见：有些 ROM 在 specific 组合下返回 ERROR。给个保守值试一把。
            minBuf = FRAME_BYTES * CAPTURE_BUFFER_BLOCKS;
        }
        // 硬件缓冲至少留 8 块（80ms），防止线程被调度走时采集溢出丢样本；
        // read() 仍按 10ms 返回，稳态延迟不变。
        int bufBytes = Math.max(minBuf, FRAME_BYTES * CAPTURE_BUFFER_BLOCKS);
        AudioFormat fmt = new AudioFormat.Builder()
                .setSampleRate(Proto.SAMPLE_RATE)
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                .setChannelMask(AudioFormat.CHANNEL_IN_STEREO)
                .build();
        // 刻意不设 AudioAttributes：AudioRecord.Builder 会按音源推导属性，
        // 两个都设反而在部分版本上把音源（也就是回声消除）丢掉，甚至直接抛异常。
        for (int src : MIC_SOURCE_CHAIN) {
            AudioRecord rec = null;
            try {
                rec = new AudioRecord.Builder()
                        .setAudioSource(src)
                        .setAudioFormat(fmt)
                        .setBufferSizeInBytes(bufBytes)
                        .build();
                if (rec.getState() == AudioRecord.STATE_INITIALIZED) {
                    return new Capture(rec, null, SRC_MIC, Proto.SAMPLE_RATE, Proto.CHANNELS, src);
                }
                rec.release();
            } catch (Throwable t) {
                // 权限没给会抛 SecurityException；某些 ROM 对特定音源直接抛。
                if (rec != null) {
                    try {
                        rec.release();
                    } catch (Throwable ignored) {
                    }
                }
                note("音源 " + src + " 打不开：" + t);
            }
        }
        captureProblem = "没有可用的麦克风音源（RECORD_AUDIO 权限给了吗？）";
        return null;
    }

    /**
     * 就地把 PCM16 乘上 Q14 增益（1.0 = 16384 不动样本）。
     * 在发送端做音量有个好处：接收端不需要知道发送端的滑杆位置，
     * 协议里的 gain_q14 仍然是"这条流现在多大音量"的如实描述。
     *
     * @return 加完增益后的峰值 0.0~1.0
     */
    private static float applyGain(byte[] buf, int gainQ14) {
        int peakAbs = 0;
        for (int i = 0; i + 1 < buf.length; i += 2) {
            int v = (buf[i] & 0xFF) | ((buf[i + 1] & 0xFF) << 8);
            v = (short) v;                                  // 还原成有符号 16 位
            // ★ 2.72：用 long 相乘 —— 无线调试采音校准补偿可能到 8~12 倍，int 相乘会溢出成爆音。
            // ★ 2026-12-30：四舍五入而不是向下截断，避免整数右移本身引入量化噪声/直流偏移。
            int g = (int) (((long) v * gainQ14 + 8192L) >> 14);
            if (g > 32767) {
                g = 32767;                                  // 必须削顶，回绕会变成刺耳的爆音
            } else if (g < -32768) {
                g = -32768;
            }
            buf[i] = (byte) g;
            buf[i + 1] = (byte) (g >> 8);
            int a = g < 0 ? -g : g;
            if (a > peakAbs) {
                peakAbs = a;
            }
        }
        return peakAbs / 32768f;
    }

    /** 加增益之前的峰值（判断"是不是真的没声音"必须用它，不能用被音量滑杆影响的那个值）。 */
    private static float rawPeak(byte[] buf) {
        int peakAbs = 0;
        for (int i = 0; i + 1 < buf.length; i += 2) {
            int v = (short) ((buf[i] & 0xFF) | ((buf[i + 1] & 0xFF) << 8));
            int a = v < 0 ? -v : v;
            if (a > peakAbs) {
                peakAbs = a;
            }
        }
        return peakAbs / 32768f;
    }

    @SuppressWarnings("deprecation")
    private void acquireWifiLock() {
        if (appCtx == null) {
            return;
        }
        // ★ 2.52：先拿 CPU 锁，再拿 Wi-Fi 锁。两个都不依赖对方。
        if (wakeLock == null) {
            try {
                PowerManager pm = (PowerManager) appCtx.getSystemService(Context.POWER_SERVICE);
                if (pm != null) {
                    PowerManager.WakeLock w = pm.newWakeLock(
                            PowerManager.PARTIAL_WAKE_LOCK, "audiomixing:send");
                    w.setReferenceCounted(false);
                    w.acquire();
                    wakeLock = w;
                }
            } catch (Throwable t) {
                note("CPU 锁获取失败（长时间静音可能被系统冻结）：" + t);
            }
        }
        if (wifiLock != null) {
            return;
        }
        try {
            WifiManager wm = (WifiManager) appCtx.getSystemService(Context.WIFI_SERVICE);
            if (wm == null) {
                return;
            }
            int mode = Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q
                    ? WifiManager.WIFI_MODE_FULL_LOW_LATENCY
                    : WifiManager.WIFI_MODE_FULL_HIGH_PERF;
            WifiManager.WifiLock l = wm.createWifiLock(mode, "audiomixing-send");
            l.setReferenceCounted(false);   // 引用计数自己管，避免被别的组件顺手 release
            l.acquire();
            wifiLock = l;
        } catch (Exception e) {
            note("WifiLock 获取失败（继续发送，只是息屏后可能变抖）：" + e);
        }
    }

    private void releaseAll() {
        // 采集线程的 finally 和 stop() 都可能走到这里；加锁保证音频资源只释放一次。
        synchronized (releaseLock) {
            closeRecord();
            // 发送 socket 归 SendFanout 管；这里一起收掉（目标集合保留，下次 start 会重开 socket）
            fanout.close();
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
            PowerManager.WakeLock w = wakeLock;
            wakeLock = null;
            if (w != null) {
                try {
                    if (w.isHeld()) {
                        w.release();
                    }
                } catch (Throwable ignored) {
                }
            }
            peak = 0f;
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

    // ══════════════════════════ 内部小结构 ══════════════════════════

    /** 打开成功的一份采集：AudioRecord + 是否需要换算 + 实际格式。 */
    private static final class Capture {
        final AudioRecord rec;
        final Resampler rs;      // null = 采集格式就是协议格式（零拷贝）
        final int kind;          // SRC_MIC / SRC_PLAYBACK
        final int rate;
        final int channels;
        final int micSource;     // 麦克风音源（MediaRecorder.AudioSource.*），本机声音时是 -1

        Capture(AudioRecord rec, Resampler rs, int kind, int rate, int channels, int micSource) {
            this.rec = rec;
            this.rs = rs;
            this.kind = kind;
            this.rate = rate;
            this.channels = channels;
            this.micSource = micSource;
        }
    }

    /**
     * 采集格式 → 协议格式（48000Hz 立体声 PCM16）的换算。
     *
     * <p><b>为什么需要它</b>：协议里每包固定 480 帧 / 48000Hz，而个别设备（尤其是被厂商改过的
     * 系统声音采集通路）只给得出 44100Hz 或单声道。直接把 44100 的样本当 48000 发出去，
     * 对端听到的会整体变调、包的时间也对不上 —— 所以这里做线性插值重采样 + 单声道复制。
     *
     * <p><b>绝大多数设备根本走不到这里</b>：48000/立体声能直接打开时用的是零拷贝那条路，
     * 这个类连对象都不会建。
     */
    private static final class Resampler {
        private final int srcCh;        // 1 或 2
        private final double ratio;     // 输入帧数 / 输出帧数（<1 = 升采样）
        private final short[] in;       // 交错的输入样本
        private final int capFrames;    // in 最多装多少帧
        private int frames;             // in 里的有效帧数
        private double phase;           // 下一个输出帧对应的输入位置（单位：帧，可含小数）

        Resampler(int srcRate, int srcCh, int outFrames) {
            this.srcCh = (srcCh == 1) ? 1 : 2;
            this.ratio = srcRate / (double) Proto.SAMPLE_RATE;
            // 每轮最多用到「相位 + (outFrames-1)*ratio + 插值要的下一帧」，再留几个富余。
            this.capFrames = (int) Math.ceil(outFrames * ratio) + 8;
            this.in = new short[capFrames * this.srcCh];
        }

        /**
         * 从 {@code rec} 取够数据，往 {@code out} 里写满 {@code outFrames} 帧 48000Hz 立体声。
         *
         * @return 本轮读到的输入帧数（>0 正常）；AudioRecord 的错误码（<0）原样返回，
         *         让调用方的"重建采集"逻辑照旧生效。
         */
        int fill(AudioRecord rec, byte[] out, int outFrames) {
            // ★ 2.50：4 点三次插值要用到 i0-1 .. i0+2，所以多留 3 帧而不是 2 帧。
            int need = (int) Math.floor(phase + (outFrames - 1) * ratio) + 3;
            if (need > capFrames) {
                need = capFrames;
            }
            int got = 0;
            int lastErr = 0;
            for (int attempt = 0; frames < need && attempt < 8; attempt++) {
                int room = (capFrames - frames) * srcCh;
                if (room <= 0) {
                    break;
                }
                int n;
                try {
                    // 注意：这个重载返回的是 short 的个数，不是帧数。
                    n = rec.read(in, frames * srcCh, room);
                } catch (Throwable t) {
                    lastErr = AudioRecord.ERROR_INVALID_OPERATION;
                    break;
                }
                if (n < 0) {
                    lastErr = n;
                    break;
                }
                int f = n / srcCh;
                if (f <= 0) {
                    break;
                }
                frames += f;
                got += f;
            }
            if (got == 0 && lastErr < 0 && frames < need) {
                return lastErr;                 // 真的出错了，交给上层按错误码处理
            }
            if (frames <= 0) {
                Arrays.fill(out, 0, outFrames * 4, (byte) 0);
                return 0;
            }

            final int maxIdx = frames - 1;
            for (int i = 0, o = 0; i < outFrames; i++, o += 4) {
                double p = phase + i * ratio;
                int i0 = (int) p;                       // p >= 0，直接截断就是 floor
                if (i0 < 0) {
                    i0 = 0;
                } else if (i0 > maxIdx) {
                    i0 = maxIdx;
                }
                // ★ 2.50：线性插值换成 Catmull-Rom 三次插值。
                //   线性插值在 44.1k→48k 时会在高频产生可听的镜像/毛刺（"电音"感），
                //   三次插值只多看两个点，CPU 可以忽略，但高频干净得多。
                int im1 = i0 > 0 ? i0 - 1 : 0;
                int i1 = i0;
                int i2 = (i0 + 1 > maxIdx) ? maxIdx : i0 + 1;
                int i3 = (i0 + 2 > maxIdx) ? maxIdx : i0 + 2;
                double f = p - i0;
                if (f < 0) {
                    f = 0;
                } else if (f > 1) {
                    f = 1;                              // 数据没跟上时保持最后一帧，不产生爆音
                }
                int l;
                int r;
                if (srcCh == 1) {
                    l = r = cubic(in[im1], in[i1], in[i2], in[i3], f);   // 单声道复制成两声道，和电脑端一致
                } else {
                    l = cubic(in[im1 * 2], in[i1 * 2], in[i2 * 2], in[i3 * 2], f);
                    r = cubic(in[im1 * 2 + 1], in[i1 * 2 + 1], in[i2 * 2 + 1], in[i3 * 2 + 1], f);
                }
                out[o] = (byte) l;
                out[o + 1] = (byte) (l >> 8);
                out[o + 2] = (byte) r;
                out[o + 3] = (byte) (r >> 8);
            }

            // 收尾：把用过的整帧丢掉，小数相位留到下一轮，保证长时间跑不会漂。
            double consumed = phase + outFrames * ratio;
            int drop = (int) Math.floor(consumed);
            if (drop > frames) {
                drop = frames;
            }
            if (drop > 0) {
                System.arraycopy(in, drop * srcCh, in, 0, (frames - drop) * srcCh);
                frames -= drop;
                phase = consumed - drop;
            } else {
                phase = consumed;
            }
            return got;
        }

        /** Catmull-Rom 三次插值；结果按 PCM16 削顶。 */
        private static int cubic(int p0, int p1, int p2, int p3, double t) {
            double a = -0.5 * p0 + 1.5 * p1 - 1.5 * p2 + 0.5 * p3;
            double b = p0 - 2.5 * p1 + 2.0 * p2 - 0.5 * p3;
            double c = -0.5 * p0 + 0.5 * p2;
            double y = ((a * t + b) * t + c) * t + p1;
            int v = (int) Math.round(y);
            if (v > 32767) {
                v = 32767;
            } else if (v < -32768) {
                v = -32768;
            }
            return v;
        }
    }
}
