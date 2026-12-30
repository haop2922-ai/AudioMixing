package com.audiomixing.app;

import android.app.Activity;
import android.content.ClipData;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;
import android.util.Log;

import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.BufferedOutputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InterruptedIOException;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.Semaphore;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * ★ 2026-12-19：手机端多设备自动更新（手机↔手机 / 手机↔电脑）。
 *
 * <p>和电脑端 {@code audiomixing/updater.py} 同一套协议，双向都通：
 * <ul>
 *   <li><b>作为提供方</b>：开机后在随机空闲端口起一个只读 HTTP 服务，提供
 *       {@code GET /api/update/manifest}（自己的版本/大小/SHA256）和
 *       {@code GET /api/update/apk}（流式发自己已安装的 APK）；端口通过发现信标里的
 *       {@code update_port} 告诉局域网里的其它手机和电脑。</li>
 *   <li><b>作为接收方</b>：周期扫描发现表里的对端——
 *       高版本手机带着 {@code update_port}，高版本电脑带着 {@code web_port} 和
 *       信标里的 {@code phone_version}（它内嵌/缓存了更新的手机安装包）。
 *       发现比自己新的版本就自动 GET 清单、下载 APK 到应用私有目录、校验大小 + SHA256，
 *       然后落盘等待用户确认。</li>
 *   <li><b>安装必须用户手动确认</b>：这里只打开系统安装器（ACTION_VIEW + ApkProvider 只读
 *       Content URI）；Android 不允许也不存在静默安装。用户点「稍后」只隐藏提示，不删包；
 *       真正安装完成后新版本启动，旧包按版本号自动清理。</li>
 * </ul>
 *
 * <p><b>安全边界</b>：只接受版本号严格更高的安装包；只从发现表里的局域网对端拉取；
 * 清单里的 SHA256 必须是 64 位十六进制、大小在合理范围；下载到 {@code .part} 临时文件，
 * 大小和 SHA256 都吻合才原子改名；安装前再校验一次。文件名一律由校验过的版本号本地生成，
 * 不信任对端传来的文件名/下载地址（下载端点固定为同一对端的 {@code /api/update/apk}）。
 */
public final class Updater {

    private static final String TAG = "AM-Updater";
    static final String UPDATES_DIR = "updates";
    private static final String PREFS = "audiomixing_update";
    public static final String APK_MIME = "application/vnd.android.package-archive";

    private static final long FIRST_CHECK_DELAY_MS = 3500L;
    private static final long CHECK_INTERVAL_MS = 15000L;
    private static final int CONNECT_TIMEOUT_MS = 3000;
    private static final int MANIFEST_TIMEOUT_MS = 4000;
    private static final int DOWNLOAD_TIMEOUT_MS = 20000;
    private static final int MANIFEST_MAX_BYTES = 64 * 1024;
    private static final int READ_BUF = 16 * 1024;
    /** ★ 2.114（审查第 9 条）：更新分发 HTTP 同时处理的连接数上限，防止每连接建线程被刷爆。 */
    private static final int MAX_CLIENTS = 4;
    private static final long MIN_APK_BYTES = 1024L;
    private static final long MAX_APK_BYTES = 256L * 1024L * 1024L;

    public static final int INSTALL_OK = 0;
    public static final int INSTALL_NEED_PERMISSION = 1;
    public static final int INSTALL_ERROR = 2;

    private static final Pattern VERSION_RE = Pattern.compile("(\\d+(?:\\.\\d+)*)");
    private static final Pattern VERSION_STRICT_RE = Pattern.compile("^[0-9]+(\\.[0-9]+)*$");
    private static final Pattern SHA_RE = Pattern.compile("^[0-9a-fA-F]{64}$");
    private static final Pattern SAFE_NAME_RE = Pattern.compile("^[0-9A-Za-z._\\-\\u4e00-\\u9fff]+$");

    /** 安装结果：code = {@link #INSTALL_OK} / {@link #INSTALL_NEED_PERMISSION} / {@link #INSTALL_ERROR}。 */
    public static final class InstallResult {
        public final int code;
        public final String message;

        InstallResult(int code, String message) {
            this.code = code;
            this.message = message;
        }
    }

    /** 给界面轮询的只读状态快照（字段都是深拷贝，界面线程直接读）。 */
    public static final class Status {
        public final String localVersion;
        public final boolean available;
        public final String state;
        public final String version;
        public final String filename;
        public final long size;
        public final String sha256;
        public final String sourceName;
        public final String sourceVersion;
        public final String sourceHost;
        public final long receivedAt;
        public final int progress;
        public final String error;
        public final int servingPort;
        public final boolean serving;
        public final long lastCheckAt;

        Status(String localVersion, boolean available, String state, String version,
               String filename, long size, String sha256, String sourceName,
               String sourceVersion, String sourceHost, long receivedAt, int progress,
               String error, int servingPort, boolean serving, long lastCheckAt) {
            this.localVersion = localVersion;
            this.available = available;
            this.state = state;
            this.version = version;
            this.filename = filename;
            this.size = size;
            this.sha256 = sha256;
            this.sourceName = sourceName;
            this.sourceVersion = sourceVersion;
            this.sourceHost = sourceHost;
            this.receivedAt = receivedAt;
            this.progress = progress;
            this.error = error;
            this.servingPort = servingPort;
            this.serving = serving;
            this.lastCheckAt = lastCheckAt;
        }
    }

    private static final class Pending {
        final String version;
        final String filename;
        final long size;
        final String sha256;
        final String sourceName;
        final String sourceVersion;
        final String sourceHost;
        final long receivedAt;

        Pending(String version, String filename, long size, String sha256,
                String sourceName, String sourceVersion, String sourceHost, long receivedAt) {
            this.version = version;
            this.filename = filename;
            this.size = size;
            this.sha256 = sha256;
            this.sourceName = sourceName;
            this.sourceVersion = sourceVersion;
            this.sourceHost = sourceHost;
            this.receivedAt = receivedAt;
        }
    }

    private static final class Candidate {
        final String host;
        final int port;
        final String sourceVersion;
        final String name;
        final String kind;

        Candidate(String host, int port, String sourceVersion, String name, String kind) {
            this.host = host;
            this.port = port;
            this.sourceVersion = sourceVersion;
            this.name = name;
            this.kind = kind;
        }
    }

    private final Context app;
    private final Engine engine;
    private final String localVersion;
    private final File updatesDir;
    private final Object lock = new Object();
    private final Object lifecycleLock = new Object();

    private volatile boolean running;
    private ServerSocket serverSocket;
    private Thread serverThread;
    private Thread checkThread;

    private volatile Pending pending;
    private volatile String state = "idle";
    private volatile int progress;
    private volatile String error = "";
    private volatile int servingPort;
    private volatile long lastCheckAt;
    private final Semaphore clientSlots = new Semaphore(MAX_CLIENTS);
    private volatile long rejectedClients;

    private String ownSha = "";
    private long ownShaSize = -1L;

    public Updater(Context app, Engine engine) {
        this.app = (app != null && app.getApplicationContext() != null)
                ? app.getApplicationContext() : app;
        this.engine = engine;
        this.localVersion = normalizeVersion(BuildConfig.VERSION_NAME);
        this.updatesDir = new File(this.app.getFilesDir(), UPDATES_DIR);
    }

    public String localVersion() {
        return localVersion;
    }

    public void start() {
        synchronized (lifecycleLock) {
            if (running) {
                return;
            }
            running = true;
            try {
                if (!updatesDir.isDirectory()) {
                    updatesDir.mkdirs();
                }
            } catch (Throwable t) {
                Log.w(TAG, "创建更新缓存目录失败", t);
            }
            serverThread = new Thread(new Runnable() {
                @Override
                public void run() {
                    serverLoop();
                }
            }, "am-update-server");
            serverThread.setDaemon(true);
            serverThread.start();
            checkThread = new Thread(new Runnable() {
                @Override
                public void run() {
                    checkLoop();
                }
            }, "am-update-check");
            checkThread.setDaemon(true);
            checkThread.start();
        }
    }

    public void stop() {
        Thread s;
        Thread c;
        ServerSocket ss;
        synchronized (lifecycleLock) {
            if (!running) {
                return;
            }
            running = false;
            ss = serverSocket;
            serverSocket = null;
            s = serverThread;
            serverThread = null;
            c = checkThread;
            checkThread = null;
        }
        if (ss != null) {
            try {
                ss.close();
            } catch (Throwable ignored) {
            }
        }
        if (c != null) {
            c.interrupt();
        }
        if (s != null) {
            s.interrupt();
        }
        if (c != null && c != Thread.currentThread()) {
            try {
                c.join(300);
            } catch (Throwable ignored) {
            }
        }
        if (s != null && s != Thread.currentThread()) {
            try {
                s.join(300);
            } catch (Throwable ignored) {
            }
        }
        servingPort = 0;
        applyUpdatePort(0);
    }

    /** 当前状态快照（界面线程每 150ms 调一次，纯内存操作）。 */
    public Status status() {
        Pending p = pending;
        boolean avail = p != null && isNewer(p.version, localVersion);
        String st = state;
        if (avail && ("idle".equals(st) || "checking".equals(st)
                || "downloading".equals(st) || "error".equals(st))) {
            st = "ready";
        }
        int port = servingPort;
        return new Status(localVersion, avail, st,
                avail ? p.version : "",
                p != null ? p.filename : "",
                p != null ? p.size : 0L,
                p != null ? p.sha256 : "",
                p != null ? p.sourceName : "",
                p != null ? p.sourceVersion : "",
                p != null ? p.sourceHost : "",
                p != null ? p.receivedAt : 0L,
                progress, error, port, port > 0, lastCheckAt);
    }

    /** 用户点了「安装更新」：再校验一次安装包，然后打开系统安装器（绝不静默安装）。 */
    public InstallResult installPending(Activity act) {
        if (act == null) {
            return new InstallResult(INSTALL_ERROR, "界面不可用，无法打开安装程序");
        }
        Pending p = pending;
        if (p == null) {
            return new InstallResult(INSTALL_ERROR, "还没有收到新版安装包");
        }
        if (!isNewer(p.version, localVersion)) {
            synchronized (lock) {
                clearPendingLocked();
            }
            return new InstallResult(INSTALL_ERROR, "当前已经是最新版本，无需安装");
        }
        if (!isSafeApkName(p.filename)) {
            return new InstallResult(INSTALL_ERROR, "安装包文件名异常，已拒绝安装");
        }
        File file = new File(updatesDir, p.filename);
        try {
            if (!file.isFile() || file.length() != p.size) {
                throw new IOException("安装包不存在或大小不一致");
            }
            String got = sha256(file);
            if (!got.equalsIgnoreCase(p.sha256)) {
                throw new IOException("安装包 SHA256 校验失败");
            }
        } catch (Throwable t) {
            synchronized (lock) {
                clearPendingLocked();
            }
            return new InstallResult(INSTALL_ERROR, "安装包校验失败，已清除，请等待重新接收：" + t.getMessage());
        }
        // ★ 2.59.24（审查第 4 条）：打开系统安装器前显式核对包名 + 签名与当前应用一致；
        //   不能只依赖系统安装界面最后才发现签名不符。
        String signerErr = updatePackageSignerError(act, file);
        if (!signerErr.isEmpty()) {
            synchronized (lock) {
                clearPendingLocked();
            }
            try {
                file.delete();
            } catch (Throwable ignored) {
            }
            return new InstallResult(INSTALL_ERROR, signerErr);
        }
        if (!canInstallPackages(act)) {
            try {
                Intent i = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse("package:" + act.getPackageName()));
                i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                act.startActivity(i);
                return new InstallResult(INSTALL_NEED_PERMISSION,
                        "请在系统页面允许本应用「安装未知应用」，返回后再点「安装更新」");
            } catch (Throwable t) {
                try {
                    Intent fallback = new Intent(Settings.ACTION_SECURITY_SETTINGS);
                    fallback.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                    act.startActivity(fallback);
                } catch (Throwable ignored) {
                }
                return new InstallResult(INSTALL_NEED_PERMISSION,
                        "请在系统设置里允许本应用「安装未知应用」后重试");
            }
        }
        Uri uri = ApkProvider.uriFor(p.filename);
        Intent view = new Intent(Intent.ACTION_VIEW);
        view.setDataAndType(uri, APK_MIME);
        view.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
        view.setClipData(ClipData.newRawUri("apk", uri));
        try {
            act.startActivity(view);
        } catch (Throwable t) {
            return new InstallResult(INSTALL_ERROR, "打不开系统安装程序：" + t);
        }
        return new InstallResult(INSTALL_OK, "已打开系统安装程序：请点「安装」完成更新（需要你手动确认）");
    }

    /**
     * ★ 2.65.1：已配对无线调试 Elevated 时，走 shell 助手 {@code pm install -r -S <size>} 静默覆盖安装
     * （等价 adb install -r：同签名、保留数据、不弹系统安装器、不需要「安装未知应用」权限）。
     */
    public InstallResult installSilently(Context ctx) {
        if (ctx == null) {
            return new InstallResult(INSTALL_ERROR, "上下文不可用，无法静默安装");
        }
        Pending p = pending;
        if (p == null) {
            return new InstallResult(INSTALL_ERROR, "还没有收到新版安装包");
        }
        if (!isNewer(p.version, localVersion)) {
            synchronized (lock) {
                clearPendingLocked();
            }
            return new InstallResult(INSTALL_ERROR, "当前已经是最新版本，无需安装");
        }
        if (!isSafeApkName(p.filename)) {
            return new InstallResult(INSTALL_ERROR, "安装包文件名异常，已拒绝安装");
        }
        File file = new File(updatesDir, p.filename);
        try {
            if (!file.isFile() || file.length() != p.size) {
                throw new IOException("安装包不存在或大小不一致");
            }
            String got = sha256(file);
            if (!got.equalsIgnoreCase(p.sha256)) {
                throw new IOException("安装包 SHA256 校验失败");
            }
        } catch (Throwable t) {
            synchronized (lock) {
                clearPendingLocked();
            }
            return new InstallResult(INSTALL_ERROR, "安装包校验失败，已清除，请等待重新接收：" + t.getMessage());
        }
        // 静默覆盖安装前先核对包名 + 签名与当前 App 一致（Shell 的 pm install -r 也会拒，但这里先给明确原因）
        String signerErr = updatePackageSignerError(ctx, file);
        if (!signerErr.isEmpty()) {
            return new InstallResult(INSTALL_ERROR, signerErr);
        }
        String err = ElevatedAdb.installApkFile(ctx, file);
        if (err == null || err.isEmpty()) {
            synchronized (lock) {
                state = "installing";
                error = "";
            }
            return new InstallResult(INSTALL_OK, "已通过无线调试助手自动安装完成，应用即将重启");
        }
        return new InstallResult(INSTALL_ERROR, err);
    }

    /** ★ 2.59.24（审查第 4 条）：更新包包名/签名与当前应用一致时返回空串，否则返回明确原因。 */
    private static String updatePackageSignerError(Context ctx, File file) {
        try {
            android.content.pm.PackageManager pm = ctx.getPackageManager();
            android.content.pm.PackageInfo cur = pm.getPackageInfo(
                    ctx.getPackageName(), android.content.pm.PackageManager.GET_SIGNATURES);
            android.content.pm.PackageInfo arc = pm.getPackageArchiveInfo(
                    file.getAbsolutePath(), android.content.pm.PackageManager.GET_SIGNATURES);
            if (arc == null || arc.packageName == null || !ctx.getPackageName().equals(arc.packageName)) {
                return "更新包不是本应用的安装包，已拒绝安装";
            }
            String a = (cur != null && cur.signatures != null && cur.signatures.length > 0)
                    ? sigHex(cur.signatures[0].toByteArray()) : "";
            String b = (arc.signatures != null && arc.signatures.length > 0)
                    ? sigHex(arc.signatures[0].toByteArray()) : "";
            if (a.isEmpty() || !a.equalsIgnoreCase(b)) {
                return "更新包签名与当前版本不一致，已拒绝安装";
            }
            return "";
        } catch (Throwable t) {
            return "校验更新包签名失败：" + t;
        }
    }

    private static String sigHex(byte[] b) {
        if (b == null || b.length == 0) {
            return "";
        }
        StringBuilder sb = new StringBuilder(b.length * 2);
        for (byte x : b) {
            sb.append(String.format(Locale.ROOT, "%02x", x & 0xff));
        }
        return sb.toString();
    }

    /** 本应用有没有被系统允许安装未知来源应用（Android 8+ 是应用级开关）。 */
    public static boolean canInstallPackages(Context ctx) {
        if (ctx == null) {
            return false;
        }
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) {
            return true;
        }
        try {
            return ctx.getPackageManager().canRequestPackageInstalls();
        } catch (Throwable t) {
            return false;
        }
    }

    // ────────────────────────────── 只读 APK HTTP 服务 ──────────────────────────────

    private void serverLoop() {
        ServerSocket ss;
        try {
            ss = new ServerSocket();
            ss.setReuseAddress(true);
            ss.bind(new InetSocketAddress(0));
        } catch (Throwable t) {
            Log.w(TAG, "更新分发服务启动失败", t);
            return;
        }
        synchronized (lifecycleLock) {
            if (!running) {
                try {
                    ss.close();
                } catch (Throwable ignored) {
                }
                return;
            }
            serverSocket = ss;
            servingPort = ss.getLocalPort();
        }
        applyUpdatePort(servingPort);
        Log.i(TAG, "更新分发服务已启动，端口 " + servingPort);
        while (running) {
            try {
                final Socket client = ss.accept();
                if (!clientSlots.tryAcquire()) {
                    rejectedClients++;
                    Log.w(TAG, "更新分发并发已满，拒绝连接（累计 " + rejectedClients + "）");
                    try {
                        client.close();
                    } catch (Throwable ignored) {
                    }
                    continue;
                }
                try {
                    Thread t = new Thread(new Runnable() {
                        @Override
                        public void run() {
                            try {
                                handleClient(client);
                            } finally {
                                clientSlots.release();
                            }
                        }
                    }, "am-update-http");
                    t.setDaemon(true);
                    t.start();
                } catch (Throwable t) {
                    clientSlots.release();
                    throw t;
                }
            } catch (IOException e) {
                if (!running) {
                    break;
                }
                sleepQuiet(100);
            } catch (Throwable t) {
                if (running) {
                    sleepQuiet(100);
                }
            }
        }
        try {
            ss.close();
        } catch (Throwable ignored) {
        }
    }

    private void handleClient(Socket client) {
        try {
            client.setSoTimeout(8000);
            InputStream in = client.getInputStream();
            OutputStream out = client.getOutputStream();
            String reqLine = readLine(in, 2048);
            if (reqLine == null || reqLine.isEmpty()) {
                return;
            }
            String[] parts = reqLine.split(" ");
            if (parts.length < 2) {
                sendJson(out, 400, "Bad Request", "{\"ok\":false,\"error\":\"bad request\"}");
                return;
            }
            String method = parts[0].toUpperCase(Locale.ROOT);
            String target = parts[1];
            int q = target.indexOf('?');
            if (q >= 0) {
                target = target.substring(0, q);
            }
            // 读完请求头（我们不需要任何头，但不能留着让客户端以为没收到）
            for (int i = 0; i < 100; i++) {
                String line = readLine(in, 4096);
                if (line == null || line.isEmpty()) {
                    break;
                }
            }
            if (!"GET".equals(method) && !"HEAD".equals(method)) {
                sendJson(out, 405, "Method Not Allowed", "{\"ok\":false,\"error\":\"read only\"}");
                return;
            }
            boolean head = "HEAD".equals(method);
            if ("/api/update/manifest".equals(target)) {
                byte[] body = buildManifestJson().getBytes(StandardCharsets.UTF_8);
                writeHeaders(out, 200, "OK", "application/json; charset=utf-8",
                        body.length, null);
                if (!head) {
                    out.write(body);
                }
                out.flush();
                return;
            }
            if ("/api/update/apk".equals(target)) {
                File apk = ownApkFile();
                if (apk == null || !apk.isFile()) {
                    sendJson(out, 404, "Not Found", "{\"ok\":false,\"error\":\"apk not found\"}");
                    return;
                }
                long length = apk.length();
                String disp = "attachment; filename=\"AudioMixing-phone-v"
                        + asciiVersion(localVersion) + ".apk\"";
                writeHeaders(out, 200, "OK", APK_MIME, length, disp);
                if (head) {
                    out.flush();
                    return;
                }
                FileInputStream fis = new FileInputStream(apk);
                try {
                    byte[] buf = new byte[32 * 1024];
                    int n;
                    while ((n = fis.read(buf)) > 0) {
                        out.write(buf, 0, n);
                    }
                    out.flush();
                } finally {
                    try {
                        fis.close();
                    } catch (Throwable ignored) {
                    }
                }
                return;
            }
            sendJson(out, 404, "Not Found", "{\"ok\":false,\"error\":\"not found\"}");
        } catch (Throwable t) {
            // 客户端主动断开/超时：静默收尾即可
        } finally {
            try {
                client.close();
            } catch (Throwable ignored) {
            }
        }
    }

    private String buildManifestJson() {
        JSONObject o = new JSONObject();
        try {
            File apk = ownApkFile();
            String sha = ownApkSha256(apk);
            if (apk == null || !apk.isFile() || sha.isEmpty()) {
                o.put("ok", false);
                o.put("package_ready", false);
                o.put("platform", "android");
                o.put("version", localVersion);
                o.put("error", "读不到本机安装包");
                return o.toString();
            }
            String source = "";
            try {
                source = engine != null ? engine.nodeName() : "";
            } catch (Throwable ignored) {
            }
            o.put("ok", true);
            o.put("package_ready", true);
            o.put("platform", "android");
            o.put("version", localVersion);
            o.put("filename", apkFilename(localVersion));
            o.put("size", apk.length());
            o.put("sha256", sha);
            o.put("source_name", source);
            o.put("url", "/api/update/apk");
            o.put("cached", false);
        } catch (Throwable t) {
            try {
                o.put("ok", false);
                o.put("package_ready", false);
                o.put("error", String.valueOf(t.getMessage()));
            } catch (Throwable ignored) {
            }
        }
        return o.toString();
    }

    private static void writeHeaders(OutputStream out, int code, String reason,
                                     String contentType, long length, String disposition)
            throws IOException {
        StringBuilder sb = new StringBuilder();
        sb.append("HTTP/1.1 ").append(code).append(' ').append(reason).append("\r\n");
        sb.append("Content-Type: ").append(contentType).append("\r\n");
        sb.append("Content-Length: ").append(length).append("\r\n");
        if (disposition != null) {
            sb.append("Content-Disposition: ").append(disposition).append("\r\n");
        }
        sb.append("Cache-Control: no-store\r\n");
        sb.append("Connection: close\r\n\r\n");
        out.write(sb.toString().getBytes(StandardCharsets.US_ASCII));
    }

    private static void sendJson(OutputStream out, int code, String reason, String json) throws IOException {
        byte[] body = json.getBytes(StandardCharsets.UTF_8);
        writeHeaders(out, code, reason, "application/json; charset=utf-8", body.length, null);
        out.write(body);
        out.flush();
    }

    private static String readLine(InputStream in, int max) throws IOException {
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        while (bos.size() < max) {
            int b = in.read();
            if (b < 0) {
                if (bos.size() == 0) {
                    return null;
                }
                break;
            }
            if (b == '\n') {
                break;
            }
            if (b != '\r') {
                bos.write(b);
            }
        }
        return new String(bos.toByteArray(), StandardCharsets.US_ASCII);
    }

    private File ownApkFile() {
        try {
            String src = app.getApplicationInfo().sourceDir;
            if (src == null || src.isEmpty()) {
                return null;
            }
            return new File(src);
        } catch (Throwable t) {
            return null;
        }
    }

    private synchronized String ownApkSha256(File apk) {
        if (apk == null || !apk.isFile()) {
            return "";
        }
        long size = apk.length();
        if (ownShaSize == size && !ownSha.isEmpty()) {
            return ownSha;
        }
        try {
            ownSha = sha256(apk);
            ownShaSize = size;
            return ownSha;
        } catch (Throwable t) {
            Log.w(TAG, "计算本机安装包 SHA256 失败", t);
            return "";
        }
    }

    // ────────────────────────────── 检查 / 下载 ──────────────────────────────

    private void checkLoop() {
        // 先把上次已经下载好、还没安装的包校验恢复（进程重启后提示不能丢）
        try {
            loadPending();
        } catch (Throwable t) {
            Log.w(TAG, "恢复待安装包失败", t);
        }
        if (!sleepInterruptible(FIRST_CHECK_DELAY_MS)) {
            return;
        }
        while (running) {
            try {
                checkOnce();
            } catch (Throwable t) {
                Log.w(TAG, "检查更新失败", t);
            }
            if (!sleepInterruptible(CHECK_INTERVAL_MS)) {
                return;
            }
        }
    }

    private void loadPending() {
        SharedPreferences sp = app.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        String version = sp.getString("version", "");
        String filename = sp.getString("filename", "");
        long size = sp.getLong("size", 0L);
        String sha = sp.getString("sha256", "");
        if (version.isEmpty() && filename.isEmpty()) {
            cleanStrayFiles();
            return;
        }
        if (!isNewer(version, localVersion) || !isSafeApkName(filename)
                || !SHA_RE.matcher(sha == null ? "" : sha).matches()
                || size < MIN_APK_BYTES || size > MAX_APK_BYTES) {
            synchronized (lock) {
                clearPendingLocked();
            }
            return;
        }
        File file = new File(updatesDir, filename);
        if (!file.isFile() || file.length() != size) {
            synchronized (lock) {
                clearPendingLocked();
            }
            return;
        }
        try {
            if (!sha256(file).equalsIgnoreCase(sha)) {
                synchronized (lock) {
                    clearPendingLocked();
                }
                return;
            }
        } catch (Throwable t) {
            synchronized (lock) {
                clearPendingLocked();
            }
            return;
        }
        Pending p = new Pending(
                version, filename, size, sha.toLowerCase(Locale.ROOT),
                sp.getString("source_name", ""),
                sp.getString("source_version", ""),
                sp.getString("source_host", ""),
                sp.getLong("received_at", 0L));
        synchronized (lock) {
            pending = p;
            state = "ready";
            error = "";
        }
        // ★ 2026-12-30：有效包恢复后清掉目录里其它历史 APK，只保留当前待安装这一颗。
        cleanUpdatesDir(filename);
    }

    /**
     * 清理更新缓存目录：始终删 .part；删除所有 .apk，只保留 keepFilename（当前有效待安装包）。
     * ★ 2026-12-30：旧实现只删 .part，导致每次更新留下的旧 APK 越堆越多（K90 实测 24 个约 112MB）。
     */
    private void cleanUpdatesDir(String keepFilename) {
        try {
            File[] files = updatesDir.listFiles();
            if (files == null) {
                return;
            }
            String keep = (keepFilename == null || keepFilename.isEmpty()) ? "" : keepFilename;
            for (File f : files) {
                if (f == null) {
                    continue;
                }
                String name = f.getName();
                if (name.endsWith(".part")) {
                    f.delete();
                } else if (name.endsWith(".apk") && !name.equals(keep)) {
                    f.delete();
                }
            }
        } catch (Throwable ignored) {
        }
    }

    /** 没有有效 pending 时的清理入口（兼容旧调用名）。 */
    private void cleanStrayFiles() {
        cleanUpdatesDir(null);
    }

    private void clearPendingLocked() {
        Pending old = pending;
        pending = null;
        progress = 0;
        if (old != null && isSafeApkName(old.filename)) {
            try {
                File f = new File(updatesDir, old.filename);
                if (f.isFile()) {
                    f.delete();
                }
            } catch (Throwable ignored) {
            }
        }
        try {
            app.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().clear().apply();
        } catch (Throwable ignored) {
        }
        // ★ 2026-12-30：pending 清掉后，目录里所有旧 APK/.part 一并清掉，避免用户数据累计。
        cleanUpdatesDir(null);
    }

    private void savePending(Pending p) {
        try {
            app.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
                    .putString("version", p.version)
                    .putString("filename", p.filename)
                    .putLong("size", p.size)
                    .putString("sha256", p.sha256)
                    .putString("source_name", p.sourceName)
                    .putString("source_version", p.sourceVersion)
                    .putString("source_host", p.sourceHost)
                    .putLong("received_at", p.receivedAt)
                    .apply();
        } catch (Throwable t) {
            Log.w(TAG, "保存待安装记录失败", t);
        }
    }

    private void checkOnce() {
        if (!running) {
            return;
        }
        Pending cur = pending;
        if (cur != null && !isNewer(cur.version, localVersion)) {
            synchronized (lock) {
                clearPendingLocked();
            }
            cur = null;
        }
        String best = cur != null ? cur.version : localVersion;
        lastCheckAt = System.currentTimeMillis();
        if (cur == null) {
            state = "checking";
        }
        List<Candidate> cands = candidates(best);
        if (cands.isEmpty()) {
            if (pending == null && "checking".equals(state)) {
                state = "idle";
            }
            return;
        }
        for (Candidate c : cands) {
            if (!running) {
                return;
            }
            if (downloadCandidate(c, best)) {
                return;
            }
        }
        if (pending == null && "checking".equals(state)) {
            state = "idle";
        }
    }

    private List<Candidate> candidates(String best) {
        List<Candidate> out = new ArrayList<Candidate>();
        List<Discovery.Peer> peers;
        try {
            peers = (engine != null) ? engine.peers() : Collections.<Discovery.Peer>emptyList();
        } catch (Throwable t) {
            peers = Collections.emptyList();
        }
        if (peers == null || peers.isEmpty()) {
            return out;
        }
        for (Discovery.Peer p : peers) {
            if (p == null) {
                continue;
            }
            String host = p.host == null ? "" : p.host.trim();
            if (host.isEmpty()) {
                continue;
            }
            String platform = p.platform == null ? "" : p.platform.toLowerCase(Locale.ROOT);
            String name = p.label();
            if (platform.contains("windows")) {
                String ver = p.phoneVersion == null ? "" : p.phoneVersion.trim();
                if (p.webPort <= 0 || !isNewer(ver, best)) {
                    continue;
                }
                out.add(new Candidate(host, p.webPort, ver, name, "pc"));
            } else if (platform.contains("android")) {
                String ver = p.version == null ? "" : p.version.trim();
                if (p.updatePort <= 0 || !isNewer(ver, best)) {
                    continue;
                }
                out.add(new Candidate(host, p.updatePort, ver, name, "android"));
            }
        }
        Collections.sort(out, new Comparator<Candidate>() {
            @Override
            public int compare(Candidate a, Candidate b) {
                return compareVersion(b.sourceVersion, a.sourceVersion);
            }
        });
        return out;
    }

    private JSONObject fetchManifest(String base, String kind) {
        HttpURLConnection conn = null;
        InputStream in = null;
        try {
            URL url = new URL(base + "/api/update/manifest");
            conn = (HttpURLConnection) url.openConnection();
            conn.setConnectTimeout(CONNECT_TIMEOUT_MS);
            conn.setReadTimeout(MANIFEST_TIMEOUT_MS);
            conn.setRequestMethod("GET");
            int code = conn.getResponseCode();
            if (code != 200) {
                return null;
            }
            in = conn.getInputStream();
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            int total = 0;
            while ((n = in.read(buf)) > 0) {
                total += n;
                if (total > MANIFEST_MAX_BYTES) {
                    return null;
                }
                bos.write(buf, 0, n);
            }
            JSONObject root = new JSONObject(new String(bos.toByteArray(), StandardCharsets.UTF_8));
            if ("pc".equals(kind)) {
                return root.optJSONObject("phone");
            }
            String plat = root.optString("platform", "android").toLowerCase(Locale.ROOT);
            if (!plat.isEmpty() && !plat.contains("android")) {
                return null;
            }
            return root;
        } catch (Throwable t) {
            // ★ 2026-12-20：原来静默吞异常，系统因明文 HTTP 被拦时界面完全没反应。
            Log.w(TAG, "读取更新清单失败：" + base, t);
            return null;
        } finally {
            if (in != null) {
                try {
                    in.close();
                } catch (Throwable ignored) {
                }
            }
            if (conn != null) {
                conn.disconnect();
            }
        }
    }

    private boolean downloadCandidate(Candidate c, String best) {
        String base = "http://" + urlHost(c.host) + ":" + c.port;
        JSONObject info = fetchManifest(base, c.kind);
        if (info == null) {
            return false;
        }
        if (!info.optBoolean("package_ready", false) || !info.optBoolean("ok", true)) {
            return false;
        }
        String version = info.optString("version", c.sourceVersion).trim();
        if (!VERSION_STRICT_RE.matcher(version).matches()) {
            return false;
        }
        if (!isNewer(version, best) || !isNewer(version, localVersion)) {
            return false;
        }
        String sha = info.optString("sha256", "").trim().toLowerCase(Locale.ROOT);
        long size = info.optLong("size", 0L);
        if (!SHA_RE.matcher(sha).matches() || size < MIN_APK_BYTES || size > MAX_APK_BYTES) {
            return false;
        }
        String filename = apkFilename(version);
        if (!isSafeApkName(filename)) {
            return false;
        }
        String sourceName = info.optString("source_name", "").trim();
        if (sourceName.isEmpty()) {
            sourceName = c.name;
        }
        if (!updatesDir.isDirectory()) {
            updatesDir.mkdirs();
        }
        File target = new File(updatesDir, filename);
        File part = new File(updatesDir, filename + ".part");
        HttpURLConnection conn = null;
        InputStream in = null;
        BufferedOutputStream bos = null;
        FileOutputStream fos = null;
        try {
            if (part.exists()) {
                part.delete();
            }
            state = "downloading";
            progress = 0;
            error = "";
            URL url = new URL(base + "/api/update/apk");
            conn = (HttpURLConnection) url.openConnection();
            conn.setConnectTimeout(CONNECT_TIMEOUT_MS);
            conn.setReadTimeout(DOWNLOAD_TIMEOUT_MS);
            conn.setRequestMethod("GET");
            int code = conn.getResponseCode();
            if (code != 200) {
                throw new IOException("HTTP " + code);
            }
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            in = new BufferedInputStream(conn.getInputStream());
            fos = new FileOutputStream(part);
            bos = new BufferedOutputStream(fos);
            byte[] buf = new byte[READ_BUF];
            long written = 0L;
            int n;
            while ((n = in.read(buf)) > 0) {
                written += n;
                if (written > size) {
                    throw new IOException("安装包比清单声明的大");
                }
                bos.write(buf, 0, n);
                md.update(buf, 0, n);
                progress = (int) Math.min(99L, written * 100L / size);
                if (!running) {
                    throw new InterruptedIOException("已停止");
                }
            }
            bos.flush();
            bos.close();
            bos = null;
            fos.close();
            fos = null;
            if (written != size) {
                throw new IOException("安装包大小不一致（收到 " + written + "，应为 " + size + "）");
            }
            String got = hex(md.digest());
            if (!got.equalsIgnoreCase(sha)) {
                throw new IOException("SHA256 校验失败（" + got.substring(0, 12)
                        + "… / " + sha.substring(0, 12) + "…）");
            }
            // ★ 2.59.24（审查第 4 条）：哈希通过后再核对包名/签名与当前应用一致，防同源替换。
            String signerErr = updatePackageSignerError(app, part);
            if (!signerErr.isEmpty()) {
                throw new IOException(signerErr);
            }
            if (target.exists()) {
                target.delete();
            }
            if (!part.renameTo(target)) {
                throw new IOException("保存安装包失败");
            }
            Pending old = pending;
            Pending np = new Pending(version, filename, size, sha, sourceName,
                    c.sourceVersion, c.host, System.currentTimeMillis());
            savePending(np);
            synchronized (lock) {
                pending = np;
                state = "ready";
                progress = 100;
                error = "";
            }
            if (old != null && !old.filename.equals(filename) && isSafeApkName(old.filename)) {
                try {
                    File of = new File(updatesDir, old.filename);
                    if (of.isFile()) {
                        of.delete();
                    }
                } catch (Throwable ignored) {
                }
            }
            // ★ 2026-12-30：下载成功后统一清理所有历史 APK，只保留刚收到的这一颗。
            cleanUpdatesDir(filename);
            Log.i(TAG, "已从「" + sourceName + "」收到新版安装包 v" + version + "（等待用户确认安装）");
            return true;
        } catch (Throwable t) {
            try {
                if (bos != null) {
                    bos.close();
                }
            } catch (Throwable ignored) {
            }
            try {
                if (fos != null) {
                    fos.close();
                }
            } catch (Throwable ignored) {
            }
            if (part.exists()) {
                part.delete();
            }
            error = "接收手机安装包失败：" + t.getMessage();
            if (pending == null) {
                state = "error";
            } else {
                state = "ready";
            }
            Log.w(TAG, "从「" + c.name + "」下载更新包失败", t);
            return false;
        } finally {
            if (in != null) {
                try {
                    in.close();
                } catch (Throwable ignored) {
                }
            }
            if (conn != null) {
                conn.disconnect();
            }
        }
    }

    // ────────────────────────────── 工具 ──────────────────────────────

    private void applyUpdatePort(int port) {
        if (engine == null) {
            return;
        }
        try {
            engine.applyUpdatePort(port);
        } catch (Throwable ignored) {
        }
    }

    private boolean sleepInterruptible(long ms) {
        long end = System.currentTimeMillis() + ms;
        while (running) {
            long left = end - System.currentTimeMillis();
            if (left <= 0) {
                return true;
            }
            try {
                Thread.sleep(Math.min(left, 250L));
            } catch (InterruptedException e) {
                return false;
            }
        }
        return false;
    }

    private static void sleepQuiet(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException ignored) {
        }
    }

    private static String urlHost(String host) {
        String h = host == null ? "" : host.trim();
        if (h.indexOf(':') >= 0 && !h.startsWith("[")) {
            return "[" + h + "]";
        }
        return h;
    }

    private static String normalizeVersion(String v) {
        String s = v == null ? "" : v.trim();
        if (s.startsWith("v") || s.startsWith("V")) {
            s = s.substring(1);
        }
        return s.isEmpty() ? "0" : s;
    }

    private static String asciiVersion(String v) {
        String s = normalizeVersion(v);
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if ((c >= '0' && c <= '9') || c == '.') {
                sb.append(c);
            }
        }
        return sb.length() == 0 ? "0" : sb.toString();
    }

    static String apkFilename(String version) {
        return "AudioMixing-手机版-v" + normalizeVersion(version) + ".apk";
    }

    static boolean isSafeApkName(String name) {
        if (name == null || name.isEmpty() || name.length() > 120) {
            return false;
        }
        if (name.contains("..") || name.contains("/") || name.contains("\\")) {
            return false;
        }
        return SAFE_NAME_RE.matcher(name).matches();
    }

    static boolean isNewer(String remote, String local) {
        int[] a = parseVersion(remote);
        int[] b = parseVersion(local);
        if (a.length == 0) {
            return false;
        }
        if (b.length == 0) {
            return true;
        }
        int n = Math.max(a.length, b.length);
        for (int i = 0; i < n; i++) {
            int x = i < a.length ? a[i] : 0;
            int y = i < b.length ? b[i] : 0;
            if (x != y) {
                return x > y;
            }
        }
        return false;
    }

    static int compareVersion(String a, String b) {
        int[] x = parseVersion(a);
        int[] y = parseVersion(b);
        int n = Math.max(x.length, y.length);
        for (int i = 0; i < n; i++) {
            int p = i < x.length ? x[i] : 0;
            int q = i < y.length ? y[i] : 0;
            if (p != q) {
                return p > q ? 1 : -1;
            }
        }
        return 0;
    }

    static int[] parseVersion(String text) {
        if (text == null) {
            return new int[0];
        }
        Matcher m = VERSION_RE.matcher(text);
        if (!m.find()) {
            return new int[0];
        }
        String[] parts = m.group(1).split("\\.");
        int[] out = new int[parts.length];
        try {
            for (int i = 0; i < parts.length; i++) {
                out[i] = Integer.parseInt(parts[i]);
            }
        } catch (NumberFormatException e) {
            return new int[0];
        }
        return out;
    }

    static String sha256(File file) throws IOException {
        MessageDigest md;
        try {
            md = MessageDigest.getInstance("SHA-256");
        } catch (Exception e) {
            throw new IOException("没有 SHA-256 实现");
        }
        FileInputStream in = new FileInputStream(file);
        try {
            byte[] buf = new byte[64 * 1024];
            int n;
            while ((n = in.read(buf)) > 0) {
                md.update(buf, 0, n);
            }
        } finally {
            try {
                in.close();
            } catch (Throwable ignored) {
            }
        }
        return hex(md.digest());
    }

    private static String hex(byte[] bytes) {
        StringBuilder sb = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) {
            sb.append(String.format(Locale.ROOT, "%02x", b & 0xff));
        }
        return sb.toString();
    }
}
