import com.audiomixing.app.OpusPacketFrames;
import com.audiomixing.app.OpusPcmDecoder;
import com.audiomixing.app.OpusSoundEncoder;

/**
 * ★ 2.50 手机→电脑 Opus 编码的离线门禁。
 *
 * <p>被测的是仓库里的真代码：`OpusSoundEncoder.java` + `OpusPcmDecoder.java`
 * （都是纯 Java + Concentus，不需要安卓设备、不需要 Gradle）。
 *
 * <p>钉住四件事：
 * <ol>
 *   <li>编码器能建起来（Concentus 版本/API 对了）；</li>
 *   <li>一包 10ms 的 Opus 确实远小于 1920 字节 PCM（带宽压下来了）；</li>
 *   <li>解回来还是那个 1kHz 正弦（不是噪声、不是静音）；</li>
 *   <li>非法帧长返回 -1，而不是抛异常把发送线程打死。</li>
 * </ol>
 */
public final class OpusSendProbe {

    private static int failures;
    private static int checks;

    public static void main(String[] args) throws Exception {
        System.out.println("== 手机→电脑 Opus 编码离线门禁 ==");
        System.out.println("被测：OpusSoundEncoder.java + OpusPcmDecoder.java（原样，纯 Java）");
        System.out.println("码率：" + OpusSoundEncoder.BITRATE + " bps / "
                + OpusSoundEncoder.RATE + " Hz / " + OpusSoundEncoder.CHANNELS + " ch / "
                + OpusSoundEncoder.FRAME_SAMPLES + " 帧一包");
        System.out.println();

        OpusSoundEncoder enc = new OpusSoundEncoder();
        byte[] pcm = new byte[OpusSoundEncoder.FRAME_SAMPLES * OpusSoundEncoder.CHANNELS * 2];
        byte[] out = new byte[1500];
        OpusPcmDecoder dec = new OpusPcmDecoder();

        int packets = 50;                       // 0.5 秒
        int packetBytes = 0;
        int decodedFrames = 0;
        // 跳过最开始两包（编码器预滚/lookahead），后面的样本用来量频率。
        int skip = 2;
        int crossings = 0;
        int measured = 0;
        int prev = 0;
        boolean havePrev = false;

        for (int p = 0; p < packets; p++) {
            fillTone(pcm, p * OpusSoundEncoder.FRAME_SAMPLES);
            int n = enc.encode(pcm, pcm.length, out);
            check("第 " + p + " 包编码成功", n > 0);
            if (n <= 0) {
                break;
            }
            packetBytes += n;
            check("第 " + p + " 包小于 400 字节（PCM 是 1920）", n < 400);
            // ★ 2.51：系统 MediaCodec 出包后靠 TOC 算 samples，这里先钉住解析器。
            check("第 " + p + " 包 TOC 解析 = 480 帧", OpusPacketFrames.of(out, n) == 480);

            byte[] got = dec.decode(out, n, OpusSoundEncoder.FRAME_SAMPLES);
            int frames = got.length / (OpusSoundEncoder.CHANNELS * 2);
            check("第 " + p + " 包解回 480 帧", frames == OpusSoundEncoder.FRAME_SAMPLES);
            decodedFrames += frames;
            if (p < skip) {
                continue;
            }
            for (int i = 0; i < frames; i++) {
                int off = i * OpusSoundEncoder.CHANNELS * 2;   // 左声道
                int v = (short) ((got[off] & 0xFF) | ((got[off + 1] & 0xFF) << 8));
                if (havePrev && prev < 0 && v >= 0) {
                    crossings++;
                }
                prev = v;
                havePrev = true;
                measured++;
            }
        }

        check("50 包总共解回 24000 帧", decodedFrames == packets * OpusSoundEncoder.FRAME_SAMPLES);
        double bytesPerSec = packetBytes / (packets * 0.01);
        System.out.printf("实测带宽：%.1f KB/s（PCM16 是 192 KB/s）%n", bytesPerSec / 1024.0);
        check("带宽小于 40 KB/s（PCM 的 1/4 以下）", bytesPerSec < 40 * 1024);

        double hz = measured <= 0 ? 0 : crossings * (double) OpusSoundEncoder.RATE / measured;
        System.out.printf("解回频率：%.1f Hz（原始 1000 Hz，测了 %d 帧）%n", hz, measured);
        check("频率在 1000 ± 30Hz", Math.abs(hz - 1000.0) <= 30.0);

        int bad = enc.encode(pcm, 100, out);
        check("非法帧长返回 -1（不抛异常）", bad == -1);

        enc.release();

        // ★ 2.50.2：纯 1kHz 正弦测不出编码器的失真（CBR 也能把正弦编对）。
        //   现场"全损音质"的根因就是 CBR：复杂信号下 SNR 只有 -4.9dB（VBR +9.7dB）。
        //   这一段用多音 + 噪声脉冲编 0.5 秒，对齐后直接算 SNR —— CBR 会明显掉下去。
        qualitySection();

        System.out.println();
        System.out.println();
        if (failures == 0) {
            System.out.println("== Opus 编码离线门禁通过（" + checks + " 项断言）==");
            System.exit(0);
        }
        System.out.println("== Opus 编码离线门禁失败（" + failures + "/" + checks + " 项）==");
        System.exit(1);
    }

    /** 左/右声道都是 1kHz 正弦，幅度 0.5；{@code start} 是相位起点（帧序号）。 */
    private static void fillTone(byte[] pcm, int startFrame) {
        int frames = pcm.length / (OpusSoundEncoder.CHANNELS * 2);
        for (int i = 0; i < frames; i++) {
            double phase = 2.0 * Math.PI * 1000.0 * (startFrame + i) / OpusSoundEncoder.RATE;
            short v = (short) Math.round(Math.sin(phase) * 16384.0);
            int off = i * OpusSoundEncoder.CHANNELS * 2;
            for (int c = 0; c < OpusSoundEncoder.CHANNELS; c++) {
                pcm[off + c * 2] = (byte) v;
                pcm[off + c * 2 + 1] = (byte) (v >> 8);
            }
        }
    }

    /**
     * ★ 2.50.2：复杂信号保真度。纯正弦看不出 CBR 的失真；这里用多音 + 噪声脉冲，
     * 解码后与原始样本对齐算 SNR。VBR 约 +9~10dB，CBR 会掉到负值（现场"全损"）。
     */
    private static void qualitySection() throws Exception {
        OpusSoundEncoder enc = new OpusSoundEncoder();
        OpusPcmDecoder dec = new OpusPcmDecoder();
        int packets = 50;
        byte[] pcm = new byte[OpusSoundEncoder.FRAME_SAMPLES * OpusSoundEncoder.CHANNELS * 2];
        byte[] out = new byte[1500];
        float[] orig = new float[packets * OpusSoundEncoder.FRAME_SAMPLES];
        float[] got = new float[orig.length];
        int gotFrames = 0;
        java.util.Random rnd = new java.util.Random(42);
        for (int p = 0; p < packets; p++) {
            fillComplex(pcm, p * OpusSoundEncoder.FRAME_SAMPLES, orig, rnd);
            int n = enc.encode(pcm, pcm.length, out);
            check("复杂信号第 " + p + " 包编码成功", n > 0);
            if (n <= 0) {
                break;
            }
            byte[] raw = dec.decode(out, n, OpusSoundEncoder.FRAME_SAMPLES);
            int frames = raw.length / 4;
            for (int i = 0; i < frames && gotFrames < got.length; i++) {
                int off = i * 4;
                int v = (short) ((raw[off] & 0xFF) | ((raw[off + 1] & 0xFF) << 8));
                got[gotFrames++] = v / 32768.0f;
            }
        }
        enc.release();

        // 找最佳对齐（Opus 编码器有约 6.5ms 的 lookahead）
        int bestLag = 0;
        double best = -1e18;
        // 留出 600 样本的搜索余量，否则 probe 取满时循环只跑 lag=0（2.50.2 踩过）。
        int probe = Math.max(1000, Math.min(20000, gotFrames - 600));
        for (int lag = 0; lag <= 600; lag++) {
            if (lag + probe > gotFrames) {
                break;
            }
            double dot = 0;
            for (int i = 0; i < probe; i += 4) {
                dot += orig[i] * got[lag + i];
            }
            if (dot > best) {
                best = dot;
                bestLag = lag;
            }
        }
        int n = Math.min(orig.length, gotFrames - bestLag);
        double sig = 0;
        double err = 0;
        for (int i = 0; i < n; i++) {
            double o = orig[i];
            double d = got[bestLag + i];
            sig += o * o;
            err += (o - d) * (o - d);
        }
        double snr = 10 * Math.log10(sig / Math.max(1e-12, err));
        System.out.printf("复杂信号 SNR：%.2f dB（对齐 %d 样本）%n", snr, bestLag);
        check("复杂信号 SNR > 5dB（CBR 会掉到负值）", snr > 5.0);
    }

    private static void fillComplex(byte[] pcm, int startFrame, float[] orig, java.util.Random rnd) {
        int frames = pcm.length / 4;
        for (int i = 0; i < frames; i++) {
            int t = startFrame + i;
            double sec = t / 48000.0;
            double env = 0.55 + 0.35 * Math.sin(2 * Math.PI * 1.3 * sec);
            double l = 0.30 * Math.sin(2 * Math.PI * 220 * sec)
                    + 0.18 * Math.sin(2 * Math.PI * 440 * sec)
                    + 0.10 * Math.sin(2 * Math.PI * 880 * sec)
                    + 0.06 * Math.sin(2 * Math.PI * 1760 * sec);
            double pos = sec % 0.25;
            double burst = pos < 0.012 ? 0.25 * (1.0 - pos / 0.012) : 0.0;
            double noise = burst * (rnd.nextDouble() * 2 - 1);
            double v = (l * env + noise) * 0.8;
            short s = (short) Math.max(-32768, Math.min(32767, Math.round(v * 32767)));
            int off = i * 4;
            pcm[off] = (byte) s;
            pcm[off + 1] = (byte) (s >> 8);
            pcm[off + 2] = (byte) s;
            pcm[off + 3] = (byte) (s >> 8);
            orig[t] = s / 32768.0f;
        }
    }

    private static void check(String what, boolean ok) {
        checks++;
        if (!ok) {
            failures++;
            System.out.println("  ✗ " + what);
        }
    }
}
