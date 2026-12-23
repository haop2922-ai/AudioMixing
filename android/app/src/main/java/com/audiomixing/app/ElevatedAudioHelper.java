package com.audiomixing.app;

import android.annotation.SuppressLint;
import android.content.Context;
import android.media.AudioAttributes;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.os.Build;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;

/**
 * ★ 2.65：Elevated shell 助手入口（由 {@link ElevatedAdb} 通过无线调试 adbd 以 shell 身份启动）：
 *
 *   CLASSPATH=<apk> app_process /system/bin com.audiomixing.app.ElevatedAudioHelper <token>
 *
 * <p>启动后在 127.0.0.1 随机端口监听，stdout 打印 {@code ready <port>}；收到 token + {@code A}
 * 后用 shell 的 CAPTURE_AUDIO_OUTPUT / REMOTE_SUBMIX 直接采设备内部声音（48kHz 立体声
 * PCM16，10ms = 1920 字节一帧）写到同一个 socket，全程不弹 MediaProjection 授权窗。
 * 客户端断开后助手退出。
 */
public final class ElevatedAudioHelper {
    private static final int RATE = 48000;
    private static final int CHANNEL_MASK = AudioFormat.CHANNEL_IN_STEREO;
    private static final int ENCODING = AudioFormat.ENCODING_PCM_16BIT;
    private static final int FRAME_BYTES = (RATE / 100) * 2 * 2;   // 1920 字节 = 10ms

    private ElevatedAudioHelper() {
    }

    public static void main(String[] args) {
        // ★ 2.70：首行必须是 stdout 的「ready <端口>」。以前这里先往 stderr 打一行 banner，
        //   adbd shell 会把 stdout/stderr 合进同一条流，客户端只读第一行就永远读到 banner，
        //   导致 Elevated 免弹窗采音与静默安装全部失败（2.65~2.69 现场根因）。
        String token = args != null && args.length > 0 ? args[0] : "";
        if (token.length() < 32) {
            System.err.println("usage: ElevatedAudioHelper <token>");
            return;
        }
        ServerSocket server = null;
        try {
            server = new ServerSocket();
            server.setReuseAddress(true);
            try {
                server.bind(new InetSocketAddress(InetAddress.getByName("127.0.0.1"), 0), 4);
            } catch (Throwable t) {
                server.close();
                server = new ServerSocket(0, 4);
            }
            System.out.println("ready " + server.getLocalPort());
            System.out.flush();
            while (!server.isClosed()) {
                final Socket client;
                try {
                    client = server.accept();
                } catch (Throwable t) {
                    break;
                }
                handle(client, token);
                closeQuietly(client);
                // 一次采音连接结束（客户端停送）后助手退出；下次再启动一个新的。
                break;
            }
        } catch (Throwable t) {
            System.out.println("error " + t);
            System.out.flush();
            System.err.println("ElevatedAudioHelper failed: " + t);
        } finally {
            if (server != null) {
                try {
                    server.close();
                } catch (Throwable ignored) {
                }
            }
        }
    }

    private static void handle(Socket client, String token) {
        try {
            client.setTcpNoDelay(true);
            try {
                client.setSendBufferSize(Math.max(client.getSendBufferSize(), 256 * 1024));
            } catch (Throwable ignored) {
            }
            java.io.InputStream in = client.getInputStream();
            // 注意：必须自己逐字节读行（不能用 BufferedReader）——「INSTALL」命令后面紧跟 APK 二进制，
            // BufferedReader 会预读并吞掉包体字节。
            String given = readLine(in);
            if (given == null || !constantTimeEquals(given.trim(), token)) {
                return;
            }
            String cmd = readLine(in);
            if (cmd == null) {
                return;
            }
            cmd = cmd.trim();
            if ("A".equals(cmd)) {
                streamDeviceAudio(client.getOutputStream());
            } else if (cmd.startsWith("INSTALL ")) {
                // ★ 2.65.1：无线调试助手代装更新（等价 adb install -r，不弹系统安装器）。
                long size = 0L;
                try {
                    size = Long.parseLong(cmd.substring(8).trim());
                } catch (Throwable ignored) {
                    size = 0L;
                }
                if (size > 0) {
                    installApk(in, client.getOutputStream(), size);
                }
            }
        } catch (Throwable t) {
            System.err.println("ElevatedAudioHelper connection failed: " + t);
        }
    }

    /** 逐字节读一行（上限 512 字节），不预读后面的二进制内容。 */
    private static String readLine(java.io.InputStream in) throws java.io.IOException {
        java.io.ByteArrayOutputStream buf = new java.io.ByteArrayOutputStream();
        int c;
        boolean any = false;
        while ((c = in.read()) >= 0) {
            any = true;
            if (c == '\n') break;
            if (c != '\r') buf.write(c);
            if (buf.size() > 512) break;
        }
        if (!any) return null;
        return new String(buf.toByteArray(), StandardCharsets.UTF_8);
    }

    @SuppressLint({"PrivateApi", "DiscouragedPrivateApi"})
    private static void installApk(java.io.InputStream in, OutputStream out, long size) {
        try {
            ProcessBuilder pb = new ProcessBuilder("/system/bin/pm", "install", "-r", "-S", String.valueOf(size));
            pb.redirectErrorStream(true);
            Process proc = pb.start();
            OutputStream pin = proc.getOutputStream();
            byte[] buf = new byte[8192];
            long left = size;
            while (left > 0) {
                int want = (int) Math.min(buf.length, left);
                int n = in.read(buf, 0, want);
                if (n <= 0) break;
                pin.write(buf, 0, n);
                left -= n;
            }
            try {
                pin.flush();
                pin.close();
            } catch (Throwable ignored) {
            }
            StringBuilder sb = new StringBuilder();
            BufferedReader pr = new BufferedReader(new InputStreamReader(proc.getInputStream(), StandardCharsets.UTF_8));
            String line;
            while ((line = pr.readLine()) != null) {
                if (sb.length() > 0) sb.append(' ');
                sb.append(line.trim());
            }
            int code = proc.waitFor();
            String text = sb.toString().trim();
            boolean ok = code == 0 && text.contains("Success") && left <= 0;
            String resp = (ok ? "OK " : "ERR ") + text;
            out.write((resp + "\n").getBytes(StandardCharsets.UTF_8));
            out.flush();
            System.err.println("ElevatedAudioHelper install result: " + resp);
        } catch (Throwable t) {
            try {
                out.write(("ERR " + t + "\n").getBytes(StandardCharsets.UTF_8));
                out.flush();
            } catch (Throwable ignored) {
            }
        }
    }

    private static boolean constantTimeEquals(String a, String b) {
        if (a == null || b == null) return false;
        byte[] x = a.getBytes(StandardCharsets.UTF_8);
        byte[] y = b.getBytes(StandardCharsets.UTF_8);
        if (x.length != y.length) return false;
        int diff = 0;
        for (int i = 0; i < x.length; i++) diff |= (x[i] ^ y[i]);
        return diff == 0;
    }

    @SuppressLint({"MissingPermission", "PrivateApi", "DiscouragedPrivateApi", "WrongConstant"})
    private static void streamDeviceAudio(OutputStream out) {
        // ★ 2.54.23：助手是独立 shell 进程，息屏/省电/CPU 繁忙时可能被延迟几十毫秒。
        //   原来 AudioRecord 缓冲只有 40ms，延迟超一点就静默丢帧（接收端表现为内容缺口/卡顿，
        //   网络统计还完全正常）。缓冲加到 100ms 并提升为音频紧急优先级，尽量不让采集丢帧；
        //   不取更大是为了迟到补发时突发不超过接收端抖动缓冲的紧急裁剪阈值。
        try {
            android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_URGENT_AUDIO);
        } catch (Throwable ignored) {
        }
        int channelMask = CHANNEL_MASK;
        int minBuf = Math.max(AudioRecord.getMinBufferSize(RATE, channelMask, ENCODING), FRAME_BYTES * 10);
        AudioFormat format = new AudioFormat.Builder()
                .setSampleRate(RATE)
                .setChannelMask(channelMask)
                .setEncoding(ENCODING)
                .build();
        AudioRecord recorder = startRecorder(format, minBuf);
        if (recorder == null) {
            System.err.println("device audio unavailable: cannot open REMOTE_SUBMIX recorder");
            return;
        }
        try {
            byte[] buf = new byte[FRAME_BYTES];
            while (true) {
                int n = recorder.read(buf, 0, buf.length);
                if (n <= 0) break;
                out.write(buf, 0, n);
            }
        } catch (Throwable t) {
            System.err.println("device audio stopped: " + t);
        } finally {
            try {
                recorder.stop();
            } catch (Throwable ignored) {
            }
            try {
                recorder.release();
            } catch (Throwable ignored) {
            }
        }
    }

    @SuppressLint({"PrivateApi", "DiscouragedPrivateApi", "WrongConstant"})
    private static AudioRecord startRecorder(AudioFormat format, int minBuf) {
        // 1. shell 自己的 Context（Android 12+，NectarLink 首选；Android 17 上缺它会 startRecording 抛错）
        if (Build.VERSION.SDK_INT >= 31) {
            try {
                Context shellCtx = ElevatedShellContext.get();
                AudioRecord.Builder b = new AudioRecord.Builder();
                java.lang.reflect.Method setCtx = b.getClass().getMethod("setContext", Context.class);
                setCtx.invoke(b, shellCtx);
                b.setAudioSource(8);   // REMOTE_SUBMIX
                b.setAudioFormat(format);
                b.setBufferSizeInBytes(minBuf);
                AudioRecord rec = b.build();
                if (rec.getState() == AudioRecord.STATE_INITIALIZED) {
                    try {
                        rec.startRecording();
                        return rec;
                    } catch (Throwable t) {
                        System.err.println("REMOTE_SUBMIX with shell context start failed: " + t);
                        try {
                            rec.release();
                        } catch (Throwable ignored) {
                        }
                    }
                } else {
                    try {
                        rec.release();
                    } catch (Throwable ignored) {
                    }
                }
            } catch (Throwable t) {
                System.err.println("shell-context recorder path failed: " + t);
            }
        }
        // 2. AudioAttributes.setInternalCapturePreset(REMOTE_SUBMIX) 反射
        try {
            AudioAttributes.Builder ab = new AudioAttributes.Builder();
            java.lang.reflect.Method preset = ab.getClass().getMethod(
                    "setInternalCapturePreset", int.class);
            preset.invoke(ab, 8);
            AudioRecord.Builder rb = new AudioRecord.Builder();
            java.lang.reflect.Method setAttrs = rb.getClass().getMethod(
                    "setAudioAttributes", AudioAttributes.class);
            setAttrs.invoke(rb, ab.build());
            rb.setAudioFormat(format);
            rb.setBufferSizeInBytes(minBuf);
            AudioRecord rec = rb.build();
            if (rec.getState() == AudioRecord.STATE_INITIALIZED) {
                try {
                    rec.startRecording();
                    return rec;
                } catch (Throwable t) {
                    try {
                        rec.release();
                    } catch (Throwable ignored) {
                    }
                }
            } else {
                try {
                    rec.release();
                } catch (Throwable ignored) {
                }
            }
        } catch (Throwable ignored) {
        }
        // 3. 老式构造函数
        try {
            @SuppressWarnings("deprecation")
            AudioRecord rec = new AudioRecord(8, RATE, CHANNEL_MASK, ENCODING, minBuf);
            if (rec.getState() == AudioRecord.STATE_INITIALIZED) {
                try {
                    rec.startRecording();
                    return rec;
                } catch (Throwable t) {
                    try {
                        rec.release();
                    } catch (Throwable ignored) {
                    }
                }
            } else {
                try {
                    rec.release();
                } catch (Throwable ignored) {
                }
            }
        } catch (Throwable t) {
            System.err.println("legacy REMOTE_SUBMIX recorder failed: " + t);
        }
        return null;
    }

    private static void closeQuietly(Socket s) {
        if (s == null) return;
        try {
            s.close();
        } catch (Throwable ignored) {
        }
    }
}
