package com.audiomixing.app;

import io.github.jaredmdobson.concentus.OpusApplication;
import io.github.jaredmdobson.concentus.OpusEncoder;

/**
 * ★ 2.50：手机 → 电脑的 Opus 编码（48 kHz 立体声，10 ms 一包）。
 *
 * <p><b>为什么要有它</b>：PCM16 立体声 48 kHz 是 <b>192 KB/s（1.5 Mbit/s）</b>每个目标，
 * 而 Opus 128 kbps 只要 <b>约 16 KB/s</b> —— 差 12 倍。手机上冷启动一个新 App 时，
 * Wi-Fi 和 CPU 同时被抢，1.5 Mbit/s 的 UDP 流最先出现丢包/迟到；带宽压到 1/12 之后，
 * 同样的网络波动下就稳得多（NectarLink 的「在此电脑上播放手机声音」用的就是这条路）。
 *
 * <p><b>为什么不用 NDK</b>：项目已经带了纯 Java 的 Concentus（{@link OpusPcmDecoder} 在用它
 * 解 PC 发来的 Opus）。这里用同一个库的 {@link OpusEncoder}，不用 NDK、不增大安装包，
 * 而且能在桌面上用真实的 PCM 做离线门禁。
 *
 * <p><b>失败怎么办</b>：对端不支持（信标没有 {@code opus_rx:1}）、编码器起不来、
 * 或者编码慢到跟不上实时，{@link AudioSend} 都会自动回退 PCM16 —— 绝不因为压缩把声音弄没。
 *
 * <p><b>线程</b>：只在发送线程里使用。{@link #encode} 每次吃正好 480 帧，
 * 输出一个 Opus 包；不在这里做重采样（调用方保证格式已经是 48000/2/PCM16）。
 */
public final class OpusSoundEncoder implements OpusFeed {

    /** 采集/发送格式，和协议一致。 */
    public static final int RATE = 48000;
    public static final int CHANNELS = 2;
    /** 10 ms = 480 帧，和 PCM 路径的包长完全一致（序号、时间戳都不用改口径）。 */
    public static final int FRAME_SAMPLES = 480;
    /**
     * ★ 2.52（用户"手机给电脑传还是有一点底噪"）：192 kbps，约 24 KB/s。
     *
     * <p>★ 2.72（用户"允许使用更多算力和网络提高音质"）：192 kbps → 256 kbps。
     * 域内设备一多，每台手机都要给多台设备各发一路；硬扛 PCM16（1.5 Mbps/路）
     * 会把 Wi-Fi 挤爆，不如在 Opus 里给足码率（256 kbps 仍比 PCM 小约 6 倍），
     * 编码器和解码端都按自己的算力上限吃性能。
     */
    public static final int BITRATE = 256_000;
    /**
     * 编码复杂度 0~10。5 是音乐/实时性的中间点：
     * 比默认 9/10 省 CPU，弱一点的手机也不会因为编码把发送线程拖到丢帧。
     * ★ 2.72：5 → 8（用户明确允许使用更多算力换音质）。
     */
    public static final int COMPLEXITY = 8;
    /** 告诉编码器"局域网上大约会丢 10%"，让它按这个预期做抗丢包（CELT 下是 no-op，不伤音质）。 */
    public static final int PACKET_LOSS_PERCENT = 10;

    private final OpusEncoder encoder;
    private final int frameSamples;
    private final short[] pcm;
    private final byte[] packet = new byte[1500];
    private long packets;

    public OpusSoundEncoder() throws Exception {
        this(FRAME_SAMPLES);
    }

    /**
     * @param frameSamples 一包多少帧（每声道）：480 = 10ms，960 = 20ms（发送端用 20ms）
     */
    public OpusSoundEncoder(int frameSamples) throws Exception {
        this.frameSamples = frameSamples > 0 ? frameSamples : FRAME_SAMPLES;
        this.pcm = new short[this.frameSamples * CHANNELS];
        encoder = new OpusEncoder(RATE, CHANNELS, OpusApplication.OPUS_APPLICATION_AUDIO);
        encoder.setBitrate(BITRATE);
        encoder.setComplexity(COMPLEXITY);
        // ★ 2.50.2（真机"全损音质"根因）：**必须用 VBR，绝不能用 CBR**。
        //   Concentus 的 CBR 实测严重失真：同一段复杂信号、同 128kbps/10ms，
        //   VBR 的 SNR 是 +9.4dB（接近 libopus 的 +10.5dB），CBR 只有 -4.9dB
        //   —— 失真比信号还大，听感就是"全损"。1kHz 纯音门禁看不出这个问题。
        //   带宽仍然可控：VBR 的目标码率就是 128kbps，平均值仍约 16 KB/s。
        encoder.setUseVBR(true);
        try {
            encoder.setUseInbandFEC(true);
            encoder.setPacketLossPercent(PACKET_LOSS_PERCENT);
        } catch (Throwable ignored) {
            // 老版本 Concentus 没有这两个旋钮时照常工作，不影响主路径。
        }
    }

    /**
     * 编码正好一帧（{@code len} 应等于 1920：480 帧 × 2 声道 × 2 字节）。
     *
     * @return 写进 {@code out} 的包长；小于等于 0 表示这一帧没编出来（调用方回退/丢弃）
     */
    public int encode(byte[] src, int len, byte[] out) {
        int need = frameSamples * CHANNELS * 2;
        if (src == null || out == null || len < need) {
            return -1;
        }
        for (int i = 0; i < pcm.length; i++) {
            int lo = src[i * 2] & 0xFF;
            int hi = src[i * 2 + 1];
            pcm[i] = (short) (lo | (hi << 8));
        }
        try {
            int n = encoder.encode(pcm, 0, frameSamples, out, 0, out.length);
            if (n > 0) {
                packets++;
            }
            return n;
        } catch (Throwable t) {
            return -1;
        }
    }

    /**
     * ★ 2.51：{@link OpusFeed} 入口 —— 喂一帧 PCM16，产出一个包回调给发送线程。
     * Concentus 是同步的，一次喂一帧必出一个包。
     */
    @Override
    public boolean feed(byte[] pcmBytes, int bytes, OpusPacketSink sink) {
        int n = encode(pcmBytes, bytes, packet);
        if (n <= 0) {
            return false;
        }
        return sink.onPacket(packet, n, frameSamples);
    }

    /** 编过多少包（诊断用）。 */
    public long packets() {
        return packets;
    }

    /** 一包大约多少字节（CBR 128 kbps / 每秒 100 包）。只用于界面文案，不参与逻辑。 */
    public static int expectedPacketBytes() {
        return BITRATE / 8 / 100;
    }

    /** 释放编码器。Concentus 是纯 Java 对象，这里只需要断开引用。 */
    public void release() {
        // 没有本地资源；保留方法让调用方的生命周期写法统一（将来换 MediaCodec 也不用改）。
    }
}
