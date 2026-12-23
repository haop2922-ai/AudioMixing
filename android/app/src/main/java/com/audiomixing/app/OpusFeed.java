package com.audiomixing.app;

/**
 * ★ 2.51：手机端 Opus 编码器的统一接口。
 *
 * <p>两个实现：
 * <ul>
 *   <li>{@link OpusMediaCodecEncoder}：系统 MediaCodec（底层 libopus，NectarLink 同款），首选；</li>
 *   <li>{@link OpusSoundEncoder}：纯 Java Concentus，没有系统编码器或系统编码器失败时回退。</li>
 * </ul>
 */
public interface OpusFeed {
    /**
     * 喂一段 PCM16 小端交错立体声，编出来的包通过 {@code sink} 回调。
     *
     * @param pcm    PCM16 小端交错
     * @param bytes  有效字节数（正常 = 960 帧 × 4 = 3840）
     * @return false = 编码器出错（调用方应回退或停止）
     */
    boolean feed(byte[] pcm, int bytes, OpusPacketSink sink);

    /** 释放编码器。 */
    void release();
}
