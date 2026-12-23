package com.audiomixing.app;

/**
 * ★ 2.51：Opus 编码器每产出一个包就回调一次。
 *
 * <p>为什么需要它：系统 MediaCodec 编码器是异步的，一次喂 20ms 可能产出 0 个、
 * 也可能产出 1 个包；Concentus 则是同步的。用一个回调把两种编码器统一起来，
 * 发送线程只关心"拿到包 → 加协议头 → 发出去"。
 */
public interface OpusPacketSink {
    /**
     * @param data  Opus 包
     * @param len   有效字节数
     * @param frames 包里的采样帧数（每声道，48kHz）；960 = 20ms
     * @return false = 停止发送（用户停了 / 目标全没了）
     */
    boolean onPacket(byte[] data, int len, int frames);
}
