package com.audiomixing.app;

import android.content.Context;
import android.content.SharedPreferences;
import android.media.AudioAttributes;
import android.media.AudioDeviceInfo;
import android.media.AudioManager;
import android.os.Build;
import android.os.SystemClock;
import android.util.Log;

import java.io.ByteArrayOutputStream;
import java.io.Closeable;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.BindException;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

import io.github.muntashirakon.adb.AbsAdbConnectionManager;
import io.github.muntashirakon.adb.AdbPairingCompat;
import io.github.muntashirakon.adb.AdbPairingRequiredException;
import io.github.muntashirakon.adb.AdbStream;

/**
 * ★ 2.65：NectarLink 同款 Elevated 路线 —— 用 Android 11+ 的「无线调试」在本机把本 App 的
 * shell 助手（{@link ElevatedAudioHelper}）以 shell 身份拉起，由助手用 REMOTE_SUBMIX
 * 直接采设备内部声音（48k 立体声 PCM16，10ms 一帧），全程不需要 MediaProjection 弹窗。
 *
 * <p>一次配对（系统「无线调试 → 使用配对码配对设备」）后，App 自己连着本机 127.0.0.1 的
 * adbd；以后每次开始采本机声音都直接重启助手，零弹窗。没有配对/无线调试关闭时，
 * 上层自动回退到原来的 MediaProjection 路线（仍会弹一次授权）。
 */
final class ElevatedAdb {
    private static final String TAG = "AudioMixing";
    private static final String PREFS = "audiomixing";
    private static final String KEY_PAIRED = "elevated_paired";
    /** ★ 2.54.20：上次连通的 adbd 端点缓存（`host:port`），下次先试它，省掉全端口扫描。 */
    private static final String KEY_LAST_ENDPOINT = "elevated_last_endpoint";
    private static final String HOST = "127.0.0.1";
    /** ★ 2.75：部分机型 adbd 只监听 IPv6 loopback（NectarLink Loopback 同款兼容）。 */
    private static final String HOST6 = "::1";
    private static final int EPHEMERAL_MIN = 32768;
    private static final int EPHEMERAL_MAX = 60999;
    private static final int OPEN_MS = 40;
    private static final int ANSWER_MS = 350;
    private static final int HEADER_BYTES = 24;
    private static final int A_CNXN = 0x4e584e43;
    private static final int A_AUTH = 0x48545541;
    private static final int A_STLS = 0x534c5453;
    private static final int VERSION = 0x01000001;
    private static final int MAX_DATA = 256 * 1024;

    private ElevatedAdb() {
    }

    static boolean isPaired(Context ctx) {
        if (ctx == null) return false;
        try {
            SharedPreferences sp = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
            if (sp.getBoolean(KEY_PAIRED, false)) {
                return true;
            }
            // ★ 2.54.20：用户反馈「设备更新软件后无线调试要反复重新配对」。
            //   配对标记（prefs）偶尔会随更新丢失，但配对密钥仍在（三份冗余）——
            //   密钥还在就说明 adbd 仍认这把公钥，直接恢复已配对状态，不逼用户重配。
            //   若 adbd 真的不再信任（AdbPairingRequiredException），openHelper 会删掉
            //   密钥并把标记置 false，不会在这里死循环。
            if (ElevatedKey.hasStored(ctx)) {
                sp.edit().putBoolean(KEY_PAIRED, true).apply();
                Log.i(TAG, "配对标记缺失但密钥仍在：自动恢复无线调试已配对状态");
                return true;
            }
            return false;
        } catch (Throwable t) {
            return false;
        }
    }

    static void setPaired(Context ctx, boolean paired) {
        if (ctx == null) return;
        try {
            ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
                    .putBoolean(KEY_PAIRED, paired).apply();
        } catch (Throwable ignored) {
        }
    }

    /**
     * ★ 2.70：Elevated 暂时不可用时的冷却窗口。
     *
     * <p>配对标志（{@link #isPaired}）只表示用户配过对；无线调试被关掉/助手起不来时，
     * 如果还按"已配对"一路当作可用，上层会每 1.5 秒重建一次 AudioSend 重试，
     * 失败瞬间又把静音档系统音量压下去再还原（用户听到/看到音量被反复调节）。
     * 失败后 30 秒内视为不可用：上层走"未授权"分支（不启动采集、不压音量），
     * 用户再点送声音/进域时改为拉起系统投屏授权兜底；30 秒后自动再给 Elevated 机会。
     */
    private static volatile long failUntilMs = 0L;
    private static final long UNAVAILABLE_COOLDOWN_MS = 30000L;

    /**
     * ★ 2.72：REMOTE_SUBMIX 助手正在采音（录音器活着时系统会把媒体输出切到 remote_submix）。
     * 本应用自己的播放（域混音 / 本机监听）据此把音轨显式路由回真实扬声器/耳机：
     * 既让本机听得到，也不会被自己的 REMOTE_SUBMIX 再采回去形成回声。
     */
    private static volatile boolean capturing = false;

    static boolean isCapturing() {
        return capturing;
    }

    static void setCapturing(boolean on) {
        capturing = on;
    }

    /** 已配对且不在失败冷却窗口内。 */
    static boolean isUsable(Context ctx) {
        return isPaired(ctx) && SystemClock.elapsedRealtime() >= failUntilMs;
    }

    /**
     * ★ 2.54.19：蓝牙 A2DP/SCO/BLE 音频输出激活时，部分机型（K90 Android 17 实测）媒体输出走
     * 蓝牙 offload、不会改道到 remote_submix，Elevated 助手采到的 PCM 全是 0（校准探针 peak=0）。
     * MediaProjection 的 AudioPlaybackCapture 在路由前抓取，蓝牙输出下实测仍能正常采到声音。
     */
    static boolean mediaRouteBlocksElevated(Context ctx) {
        if (ctx == null || Build.VERSION.SDK_INT < 33) {
            return false;
        }
        try {
            AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
            if (am == null) {
                return false;
            }
            AudioAttributes aa = new AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                    .build();
            List<AudioDeviceInfo> devs = am.getAudioDevicesForAttributes(aa);
            if (devs == null) {
                return false;
            }
            for (AudioDeviceInfo d : devs) {
                int t = d.getType();
                if (t == AudioDeviceInfo.TYPE_BLUETOOTH_A2DP
                        || t == AudioDeviceInfo.TYPE_BLUETOOTH_SCO
                        || t == 27   // TYPE_HEARING_AID
                        || t == 30   // TYPE_BLE_HEADSET
                        || t == 31   // TYPE_BLE_SPEAKER
                        || t == 32) { // TYPE_BLE_BROADCAST
                    return true;
                }
            }
        } catch (Throwable ignored) {
        }
        return false;
    }

    /** 当前路由下是否优先走 Elevated（已配对、不在冷却、且不是会被蓝牙 offload 吃掉的输出）。 */
    static boolean canUseElevatedForRoute(Context ctx) {
        return isUsable(ctx) && !mediaRouteBlocksElevated(ctx);
    }

    static void markUnavailable(String reason) {
        failUntilMs = SystemClock.elapsedRealtime() + UNAVAILABLE_COOLDOWN_MS;
        Log.w(TAG, "Elevated 暂不可用（30 秒内走系统投屏授权兜底）：" + reason);
    }

    static void clearUnavailable() {
        failUntilMs = 0L;
    }

    private static final class Loop {
        final String host;
        final int port;

        Loop(String host, int port) {
            this.host = host;
            this.port = port;
        }

        @Override
        public String toString() {
            return host + ":" + port;
        }
    }

    private static final class Manager extends AbsAdbConnectionManager {
        private final ElevatedKey key;

        Manager(Context ctx, String host) {
            this.key = ElevatedKey.load(ctx);
            setApi(Build.VERSION.SDK_INT);
            setHostAddress(host);
            setTimeout(8000, TimeUnit.MILLISECONDS);
        }

        @Override
        protected java.security.PrivateKey getPrivateKey() {
            return key.privateKey;
        }

        @Override
        protected java.security.cert.Certificate getCertificate() {
            return key.certificate;
        }

        @Override
        protected String getDeviceName() {
            return "AudioMixing";
        }
    }

    /** 配对：需要系统「无线调试 → 使用配对码配对设备」弹窗开着。返回空串=成功，否则给用户看的失败原因。 */
    static String pair(Context ctx, String code) {
        String c = code == null ? "" : code.trim();
        if (c.length() < 6 || !c.matches("[0-9]{6}")) {
            return "请输入系统「使用配对码配对设备」弹窗里的 6 位数字配对码";
        }
        if (Build.VERSION.SDK_INT < 29) {
            return "无线调试配对需要 Android 10 及以上";
        }
        // ★ 2.68：不再先给每个端口发 ADB CNXN 探测（可能打扰系统配对会话），
        //   只扫出 127.0.0.1 上正在监听的端口，然后并行尝试配对握手（每个都有 1.5s 连接 / 4s 读超时）。
        final List<Loop> open = openPorts();
        Log.d(TAG, "无线调试候选端口：" + open);
        if (open.isEmpty()) {
            return "没有发现配对端口：请先在系统「无线调试」里点「使用配对码配对设备」并保持弹窗打开";
        }
        final CountDownLatch done = new CountDownLatch(1);
        final AtomicBoolean ok = new AtomicBoolean(false);
        final ElevatedKey key = ElevatedKey.load(ctx);
        for (final Loop ep : open) {
            Thread th = new Thread(new Runnable() {
                @Override
                public void run() {
                    try {
                        // ★ 2.68：走公开 SSLSockets.exportKeyingMaterial，修 Android 17 hidden API 拦截配对必失败
                        if (AdbPairingCompat.pair(ep.host, ep.port, c, "AudioMixing",
                                key.privateKey, key.certificate)) {
                            ok.set(true);
                            Log.i(TAG, "无线调试配对成功（端口 " + ep + "，Elevated 免弹窗采音已就绪）");
                            done.countDown();
                        }
                    } catch (Throwable t) {
                        Log.d(TAG, "无线调试配对端口 " + ep + " 未成功：" + t);
                    }
                }
            }, "am-adb-pair-" + ep.port);
            th.setDaemon(true);
            th.start();
        }
        try {
            done.await(10, TimeUnit.SECONDS);
        } catch (InterruptedException ignored) {
            Thread.currentThread().interrupt();
        }
        if (ok.get()) {
            setPaired(ctx, true);
            clearUnavailable();
            return "";
        }
        return "配对失败：配对码错误，或系统配对弹窗已关闭（重新打开弹窗再试）";
    }

    /** 打开 127.0.0.1 上的 adbd，拉起 shell 助手并连到它的 PCM 流。未配对/失败返回 null 或抛异常。 */
    static Stream openAudio(Context ctx) throws Exception {
        return openHelper(ctx, "A");
    }

    /** 通过 shell 助手执行 {@code pm install -r -S <size>} 静默覆盖安装（同签名、数据保留、不弹系统安装器）。 */
    static String installApkFile(Context ctx, java.io.File apk) {
        if (ctx == null || apk == null || !apk.isFile()) {
            return "安装包不存在";
        }
        if (!isPaired(ctx)) {
            return "还没有配对无线调试（Elevated 未启用）";
        }
        long size = apk.length();
        if (size <= 0) {
            return "安装包为空";
        }
        Stream s = null;
        try {
            s = openHelper(ctx, "INSTALL " + size);
            java.io.FileInputStream fin = new java.io.FileInputStream(apk);
            try {
                OutputStream so = s.output;
                byte[] buf = new byte[16384];
                int n;
                while ((n = fin.read(buf)) > 0) {
                    so.write(buf, 0, n);
                }
                so.flush();
            } finally {
                try {
                    fin.close();
                } catch (Throwable ignored) {
                }
            }
            String resp = readLineFrom(s.input);
            if (resp != null && resp.startsWith("OK")) {
                Log.i(TAG, "无线调试助手静默安装成功：" + resp);
                setPaired(ctx, true);
                return "";
            }
            String msg = resp == null ? "助手没有返回结果" : resp.replaceFirst("^ERR\\s*", "");
            Log.w(TAG, "无线调试助手静默安装失败：" + msg);
            return "无线调试助手自动安装失败：" + msg;
        } catch (Throwable t) {
            Log.w(TAG, "无线调试助手静默安装异常", t);
            return "无线调试助手自动安装失败：" + t;
        } finally {
            if (s != null) {
                try {
                    s.close();
                } catch (Throwable ignored) {
                }
            }
        }
    }

    private static String readLineFrom(InputStream in) throws IOException {
        ByteArrayOutputStream buf = new ByteArrayOutputStream();
        int c;
        boolean any = false;
        while ((c = in.read()) >= 0) {
            any = true;
            if (c == '\n') break;
            if (c != '\r') buf.write(c);
            if (buf.size() > 1024) break;
        }
        if (!any) return null;
        return buf.toString("UTF-8");
    }

    private static Stream openHelper(Context ctx, String command) throws Exception {
        if (!isPaired(ctx)) {
            return null;
        }
        // ★ 2.54.20：先试上次连通的端点（无线调试端口重启后会变，验证不通过再全扫）。
        Loop target = null;
        Loop cached = cachedEndpoint(ctx);
        if (cached != null && answersLikeAdbd(cached.host, cached.port)) {
            target = cached;
        }
        if (target == null) {
            List<Loop> open = openPorts();
            target = connectPort(open);
        }
        if (target == null) {
            markUnavailable("未发现本机无线调试端口");
            throw new IOException("没有发现本机无线调试端口（请在系统设置里打开「无线调试」）");
        }
        Manager mgr = new Manager(ctx, target.host);
        try {
            mgr.connect(target.host, target.port);
        } catch (AdbPairingRequiredException e) {
            // ★ 2.54.20：adbd 不认这把密钥了——把三份旧密钥一起删掉，避免 isPaired 的
            //   密钥兜底又把状态翻回已配对；下次配对会用新密钥重新来。
            closeQuietly(mgr);
            setPaired(ctx, false);
            ElevatedKey.delete(ctx);
            markUnavailable("无线调试已不再信任本机");
            throw new IOException("无线调试已不再信任本机（请重新配对）");
        } catch (Throwable t) {
            // ★ 2.54.24：连接失败（超时/IO/协议）原来把已经建好的 adb 连接对象丢在外面不关，
            //   反复重试会累积后台连接线程与 socket。失败时必须关掉它再抛。
            closeQuietly(mgr);
            markUnavailable("连接无线调试服务失败：" + t);
            throw new IOException("连接无线调试服务失败：" + t);
        }
        setPaired(ctx, true);
        saveEndpoint(ctx, target);
        String token = randomToken();
        String apk = ctx.getApplicationInfo().sourceDir;
        String cmd = "trap '' HUP; CLASSPATH=" + apk
                + " exec app_process /system/bin com.audiomixing.app.ElevatedAudioHelper " + token;
        AdbStream opened = null;
        final InputStream out;
        try {
            opened = mgr.openStream("shell:" + cmd);
            if (opened == null) {
                throw new IOException("adbd 返回空 shell 流");
            }
            out = opened.openInputStream();
        } catch (Throwable t) {
            // ★ 2.54.26：openInputStream 失败时也要关掉已打开的 shell 与 adb 管理器，避免泄漏连接/线程。
            if (opened != null) {
                closeQuietly(opened);
            }
            closeQuietly(mgr);
            markUnavailable("打开采音助手 shell 失败：" + t);
            throw new IOException("打开采音助手 shell 失败：" + t);
        }
        final AdbStream shell = opened;
        final String[] lineBox = new String[1];
        final StringBuilder extraLog = new StringBuilder();
        final CountDownLatch ready = new CountDownLatch(1);
        Thread reader = new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    // ★ 2.70：逐行读到「ready <端口>」为止。adbd shell 会把助手 stderr 的告警/横幅
                    //   合进同一条流；只读第一行会把告警当成结果（2.65~2.69 全部失败的根因）。
                    for (int lines = 0; lines < 16; lines++) {
                        ByteArrayOutputStream buf = new ByteArrayOutputStream();
                        boolean any = false;
                        while (buf.size() < 512) {
                            int b = out.read();
                            if (b < 0) break;
                            any = true;
                            if (b == '\n') break;
                            if (b != '\r') buf.write(b);
                        }
                        if (!any) break;
                        String line = buf.toString("UTF-8").trim();
                        if (line.startsWith("ready ")) {
                            lineBox[0] = line;
                            break;
                        }
                        if (line.length() > 0) {
                            if (extraLog.length() > 0) extraLog.append(" / ");
                            extraLog.append(line);
                        }
                    }
                } catch (Throwable ignored) {
                } finally {
                    ready.countDown();
                }
            }
        }, "am-helper-ready");
        reader.setDaemon(true);
        reader.start();
        if (!ready.await(8, TimeUnit.SECONDS)) {
            closeQuietly(shell);
            closeQuietly(mgr);
            markUnavailable("采音助手启动超时");
            throw new IOException("采音助手启动超时");
        }
        String first = lineBox[0] == null ? "" : lineBox[0].trim();
        int helperPort = 0;
        if (first.startsWith("ready ")) {
            try {
                helperPort = Integer.parseInt(first.substring(6).trim());
            } catch (Throwable ignored) {
                helperPort = 0;
            }
        }
        if (helperPort <= 0) {
            closeQuietly(shell);
            closeQuietly(mgr);
            String why = extraLog.length() > 0 ? extraLog.toString() : (first.isEmpty() ? "无输出" : first);
            markUnavailable(why);
            throw new IOException("采音助手没起来：" + why);
        }
        Socket sock = new Socket();
        try {
            sock.connect(new InetSocketAddress(HOST, helperPort), 3000);
            sock.setTcpNoDelay(true);
            OutputStream so = sock.getOutputStream();
            so.write((token + "\n" + command + "\n").getBytes(StandardCharsets.UTF_8));
            so.flush();
        } catch (Throwable t) {
            closeQuietly(sock);
            closeQuietly(shell);
            closeQuietly(mgr);
            markUnavailable("连接采音助手失败：" + t);
            throw new IOException("连接采音助手失败：" + t);
        }
        try {
            Stream stream = new Stream(mgr, shell, sock);
            clearUnavailable();
            Log.i(TAG, "Elevated 助手已启动（无线调试 shell）：" + (command.length() > 32 ? command.substring(0, 32) : command));
            return stream;
        } catch (Throwable t) {
            // ★ 2.54.26：Stream 构造取 socket 流失败时，socket / shell / adb 连接一并关闭，不留半开连接。
            closeQuietly(sock);
            closeQuietly(shell);
            closeQuietly(mgr);
            markUnavailable("初始化采音助手连接失败：" + t);
            throw new IOException("初始化采音助手连接失败：" + t);
        }
    }

    /** 一路正在运行的 Elevated 助手连接：A=48k 立体声 PCM16（1920 字节=10ms）；INSTALL=APK 字节流。 */
    static final class Stream implements Closeable {
        private final AbsAdbConnectionManager manager;
        private final AdbStream shell;
        private final Socket socket;
        final InputStream input;
        final OutputStream output;

        Stream(AbsAdbConnectionManager manager, AdbStream shell, Socket socket) throws IOException {
            this.manager = manager;
            this.shell = shell;
            this.socket = socket;
            this.input = socket.getInputStream();
            this.output = socket.getOutputStream();
        }

        @Override
        public void close() {
            closeQuietly(socket);
            closeQuietly(shell);
            closeQuietly(manager);
        }
    }

    private static String randomToken() {
        byte[] b = new byte[24];
        new SecureRandom().nextBytes(b);
        StringBuilder sb = new StringBuilder(48);
        for (byte x : b) sb.append(String.format("%02x", x & 0xff));
        return sb.toString();
    }

    private static void closeQuietly(Closeable c) {
        if (c == null) return;
        try {
            c.close();
        } catch (Throwable ignored) {
        }
    }

    // ── ★ 2.54.20：adbd 端点缓存（更新/重启后端口会变，缓存只是加速，连不上仍回退全扫）──

    private static Loop cachedEndpoint(Context ctx) {
        try {
            SharedPreferences sp = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
            String s = sp.getString(KEY_LAST_ENDPOINT, "");
            if (s == null || s.isEmpty()) {
                return null;
            }
            int i = s.lastIndexOf(':');
            if (i <= 0 || i >= s.length() - 1) {
                return null;
            }
            int port = Integer.parseInt(s.substring(i + 1).trim());
            String host = s.substring(0, i).trim();
            if (host.isEmpty() || port < EPHEMERAL_MIN || port > EPHEMERAL_MAX) {
                return null;
            }
            return new Loop(host, port);
        } catch (Throwable t) {
            return null;
        }
    }

    private static void saveEndpoint(Context ctx, Loop ep) {
        if (ctx == null || ep == null) {
            return;
        }
        try {
            ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
                    .putString(KEY_LAST_ENDPOINT, ep.host + ":" + ep.port).apply();
        } catch (Throwable ignored) {
        }
    }

    // ── 127.0.0.1 上找 adbd（照 NectarLink LoopbackAdb：Android 17 的 mDNS 会弹本机授权，不能用）──

    /** 先扫 IPv4 loopback；一个都没有再扫 IPv6 ::1（某些机型 adbd 只监听 v6）。 */
    private static List<Loop> openPorts() {
        List<Loop> out = openPorts(HOST);
        if (out.isEmpty()) {
            out = openPorts(HOST6);
        }
        return out;
    }

    private static List<Loop> openPorts(final String host) {
        List<Integer> taken = Collections.synchronizedList(new ArrayList<Integer>());
        List<Thread> threads = new ArrayList<Thread>();
        int span = EPHEMERAL_MAX - EPHEMERAL_MIN + 1;
        int chunks = 16;
        int step = (span + chunks - 1) / chunks;
        for (int c = 0; c < chunks; c++) {
            final int from = EPHEMERAL_MIN + c * step;
            final int to = Math.min(EPHEMERAL_MAX, from + step - 1);
            Thread th = new Thread(new Runnable() {
                @Override
                public void run() {
                    for (int p = from; p <= to; p++) {
                        if (isTaken(host, p)) {
                            taken.add(p);
                        }
                    }
                }
            }, "am-port-scan-" + c);
            threads.add(th);
            th.start();
        }
        for (Thread th : threads) {
            try {
                th.join(4000);
            } catch (InterruptedException ignored) {
                Thread.currentThread().interrupt();
            }
        }
        List<Integer> ports = new ArrayList<Integer>();
        for (int p : new ArrayList<Integer>(taken)) {
            if (isOpen(host, p)) ports.add(p);
        }
        Collections.sort(ports);
        List<Loop> out = new ArrayList<Loop>();
        for (int p : ports) out.add(new Loop(host, p));
        return out;
    }

    private static boolean isTaken(String host, int port) {
        ServerSocket ss = null;
        try {
            ss = new ServerSocket();
            ss.setReuseAddress(false);
            ss.bind(new InetSocketAddress(java.net.InetAddress.getByName(host), port), 1);
            return false;
        } catch (BindException e) {
            return true;
        } catch (Throwable t) {
            return false;
        } finally {
            if (ss != null) {
                try {
                    ss.close();
                } catch (Throwable ignored) {
                }
            }
        }
    }

    private static boolean isOpen(String host, int port) {
        Socket s = new Socket();
        try {
            s.connect(new InetSocketAddress(host, port), OPEN_MS);
            return true;
        } catch (Throwable t) {
            return false;
        } finally {
            closeQuietly(s);
        }
    }

    private static Loop connectPort(List<Loop> open) {
        for (Loop ep : open) {
            if (answersLikeAdbd(ep.host, ep.port)) return ep;
        }
        return null;
    }

    private static byte[] hello() {
        byte[] payload = "host::\u0000".getBytes(StandardCharsets.US_ASCII);
        int checksum = 0;
        for (byte b : payload) checksum += (b & 0xff);
        ByteBuffer buf = ByteBuffer.allocate(HEADER_BYTES + payload.length).order(ByteOrder.LITTLE_ENDIAN);
        buf.putInt(A_CNXN);
        buf.putInt(VERSION);
        buf.putInt(MAX_DATA);
        buf.putInt(payload.length);
        buf.putInt(checksum);
        buf.putInt(~A_CNXN);
        buf.put(payload);
        return buf.array();
    }

    private static boolean answersLikeAdbd(String host, int port) {
        Socket s = new Socket();
        try {
            s.connect(new InetSocketAddress(host, port), ANSWER_MS);
            s.setSoTimeout(ANSWER_MS);
            OutputStream out = s.getOutputStream();
            out.write(hello());
            out.flush();
            byte[] header = new byte[HEADER_BYTES];
            InputStream in = s.getInputStream();
            int got = 0;
            while (got < HEADER_BYTES) {
                int n = in.read(header, got, HEADER_BYTES - got);
                if (n <= 0) break;
                got += n;
            }
            if (got < HEADER_BYTES) return false;
            ByteBuffer b = ByteBuffer.wrap(header).order(ByteOrder.LITTLE_ENDIAN);
            int cmd = b.getInt(0);
            int magic = b.getInt(20);
            return (cmd == A_CNXN || cmd == A_AUTH || cmd == A_STLS) && magic == ~cmd;
        } catch (Throwable t) {
            return false;
        } finally {
            closeQuietly(s);
        }
    }
}
