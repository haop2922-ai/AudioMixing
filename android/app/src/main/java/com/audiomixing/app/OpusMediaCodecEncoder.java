package com.audiomixing.app;

import android.media.MediaCodec;
import android.media.MediaCodecList;
import android.media.MediaFormat;
import android.os.Build;
import android.util.Log;

import java.nio.ByteBuffer;

/**
 * ★ 2.51：手机 → 电脑的 Opus 编码，走**系统 MediaCodec**（NectarLink 同款路径）。
 *
 * <p><b>为什么换掉纯 Java 的 Concentus</b>：Concentus 是 Java 移植，实测在复杂音乐上
 * 比 libopus 差（VBR 20ms：Concentus +10.9dB，libopus +12.4dB），而且它的 CBR 模式
 * 直接是坏的（SNR -4.9dB，2.50.2 已修）。系统 MediaCodec 底层就是 libopus，
 * 音质、CPU 占用、20ms 出包节奏都和 NectarLink 一致。
 *
 * <p><b>没有系统编码器怎么办</b>：{@link #create} 返回 null，调用方回退到
 * {@link OpusSoundEncoder}（Concentus VBR），再不行回退 PCM16。绝不因为编码器缺失没声音。
 *
 * <p><b>线程</b>：只在发送线程里用，不同步；MediaCodec 的输入/输出缓冲按同步模式取。
 */
public final class OpusMediaCodecEncoder implements OpusFeed {

    private static final String TAG = "AM-OpusCodec";
    /** 协议里的 MIME 是 audio/opus；API 29 才有无常量，这里用字符串避免低版本引用不到。 */
    private static final String MIME = "audio/opus";
    public static final int RATE = 48000;
    public static final int CHANNELS = 2;

    private final MediaCodec codec;
    private final MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
    private final String codecName;
    private long ptsUs;

    private OpusMediaCodecEncoder(MediaCodec codec, String codecName) {
        this.codec = codec;
        this.codecName = codecName;
    }

    /**
     * 建一个系统 Opus 编码器；这台设备没有（或 API < 29）就返回 null。
     *
     * @param bitrate 目标码率（bps），128000 = 约 16 KB/s
     */
    public static OpusMediaCodecEncoder create(int bitrate) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) {
            return null;
        }
        MediaCodec codec = null;
        try {
            MediaFormat format = MediaFormat.createAudioFormat(MIME, RATE, CHANNELS);
            format.setInteger(MediaFormat.KEY_BIT_RATE, bitrate);
            String name = new MediaCodecList(MediaCodecList.REGULAR_CODECS)
                    .findEncoderForFormat(format);
            if (name == null) {
                Log.i(TAG, "这台设备没有系统 Opus 编码器，回退 Concentus");
                return null;
            }
            codec = MediaCodec.createByCodecName(name);
            codec.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE);
            codec.start();
            Log.i(TAG, "系统 Opus 编码器就绪：" + name + " / " + bitrate + "bps");
            return new OpusMediaCodecEncoder(codec, name);
        } catch (Throwable t) {
            Log.w(TAG, "系统 Opus 编码器起不来：" + t);
            if (codec != null) {
                try {
                    codec.release();
                } catch (Throwable ignored) {
                }
            }
            return null;
        }
    }

    public String codecName() {
        return codecName;
    }

    /**
     * 喂 20ms（960 帧 = 3840 字节）PCM16，编出来的包逐个回调。
     *
     * @return false = 编码器坏了（调用方回退 Concentus）
     */
    @Override
    public boolean feed(byte[] pcm, int bytes, OpusPacketSink sink) {
        if (pcm == null || bytes <= 0) {
            return true;
        }
        try {
            if (!feedInput(pcm, Math.min(bytes, pcm.length))) {
                return false;
            }
            drain(sink);
            return true;
        } catch (Throwable t) {
            Log.w(TAG, "系统 Opus 编码失败：" + t);
            return false;
        }
    }

    private boolean feedInput(byte[] pcm, int bytes) {
        // 最多等 1ms：发送线程每 20ms 才进来一次，1ms 不会拖慢实时；
        // 返回 false 时调用方回退，绝不会把这一段悄悄吞掉。
        int index = codec.dequeueInputBuffer(1000);
        if (index < 0) {
            return false;
        }
        ByteBuffer buffer = codec.getInputBuffer(index);
        if (buffer == null) {
            return false;
        }
        buffer.clear();
        int n = Math.min(bytes, buffer.remaining());
        buffer.put(pcm, 0, n);
        codec.queueInputBuffer(index, 0, n, ptsUs, 0);
        // 3840 字节 = 960 帧立体声；PTS 只用于编码器内部，不影响网络时间戳。
        ptsUs += (long) (n / (CHANNELS * 2)) * 1_000_000L / RATE;
        return true;
    }

    private void drain(OpusPacketSink sink) {
        while (true) {
            int index = codec.dequeueOutputBuffer(info, 0);
            if (index == MediaCodec.INFO_TRY_AGAIN_LATER) {
                return;
            }
            if (index == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                continue;
            }
            if (index < 0) {
                continue;
            }
            try {
                if (info.size > 0 && (info.flags & MediaCodec.BUFFER_FLAG_CODEC_CONFIG) == 0) {
                    ByteBuffer buffer = codec.getOutputBuffer(index);
                    if (buffer != null) {
                        buffer.position(info.offset);
                        buffer.limit(info.offset + info.size);
                        byte[] packet = new byte[info.size];
                        buffer.get(packet);
                        int frames = OpusPacketFrames.of(packet);
                        if (!sink.onPacket(packet, packet.length, frames)) {
                            return;
                        }
                    }
                }
            } finally {
                codec.releaseOutputBuffer(index, false);
            }
        }
    }

    @Override
    public void release() {
        try {
            codec.stop();
        } catch (Throwable ignored) {
        }
        try {
            codec.release();
        } catch (Throwable ignored) {
        }
    }
}
