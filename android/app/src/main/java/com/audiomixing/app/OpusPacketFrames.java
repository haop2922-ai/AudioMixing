package com.audiomixing.app;

/**
 * ★ 2.51：从 Opus 包的 TOC 字节算出这个包有多少采样帧（48kHz）。
 *
 * <p>为什么需要：系统 MediaCodec 的 Opus 编码器按自己的节奏出包（通常 20ms，
 * 也可能 10ms），协议里的 {@code samples} 必须如实写这个包的真实时长，
 * 否则电脑端的抖动缓冲/统计会按错误的口径理解它。
 *
 * <p>规则来自 RFC 6716 §3.1：config（TOC 高 5 位）决定 SILK/Hybrid/CELT 的帧长，
 * TOC 低 2 位决定一个包里装几帧。
 */
public final class OpusPacketFrames {

    /** 读不出来时按 20ms 处理（Android 的 Opus 编码器默认就是这个）。 */
    public static final int DEFAULT_FRAMES = 960;

    private static final int[] SILK = {480, 960, 1920, 2880};   // 10/20/40/60ms
    private static final int[] HYBRID = {480, 960};             // 10/20ms
    private static final int[] CELT = {120, 240, 480, 960};     // 2.5/5/10/20ms

    private OpusPacketFrames() {
    }

    public static int of(byte[] packet) {
        return of(packet, packet == null ? 0 : packet.length);
    }

    public static int of(byte[] packet, int len) {
        if (packet == null || len <= 0) {
            return DEFAULT_FRAMES;
        }
        int toc = packet[0] & 0xFF;
        int config = toc >>> 3;
        int frameLength;
        if (config < 12) {
            frameLength = SILK[config % 4];
        } else if (config < 16) {
            frameLength = HYBRID[config % 2];
        } else {
            frameLength = CELT[config % 4];
        }
        int count;
        switch (toc & 0x3) {
            case 0:
                count = 1;
                break;
            case 1:
            case 2:
                count = 2;
                break;
            default:
                count = (len < 2) ? 0 : (packet[1] & 0x3F);
                break;
        }
        return count <= 0 ? DEFAULT_FRAMES : frameLength * count;
    }
}
