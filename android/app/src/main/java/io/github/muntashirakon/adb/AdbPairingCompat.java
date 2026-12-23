package io.github.muntashirakon.adb;

import android.net.ssl.SSLSockets;
import android.os.Build;
import android.util.Log;

import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.security.PrivateKey;
import java.security.cert.Certificate;
import java.security.interfaces.RSAPublicKey;

import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLException;
import javax.net.ssl.SSLSocket;

/**
 * ★ 2.68：自己实现无线调试配对（照 libadb {@code PairingConnectionCtx} 的 ADB 配对协议）。
 *
 * <p>根因：libadb 3.1.1 在算 TLS exporter（adb-label）时反射
 * {@code com.android.org.conscrypt.Conscrypt.exportKeyingMaterial(SSLSocket, String, byte[], int)}；
 * Android 17 把这个隐藏方法标成 blocked，反射直接抛 {@code NoSuchMethodException}（日志
 * {@code hiddenapi ... api=blocked ... denied}），所以 K90 手动配对必失败。
 *
 * <p>这里改用 Android 公开 SDK API {@link SSLSockets#exportKeyingMaterial(SSLSocket, String, byte[], int)}
 * （API 29+ 公开，框架内部自己去调 Conscrypt，不经过应用反射），其余 SPAKE2 / PeerInfo 交换协议
 * 复用 libadb 的 {@link PairingAuthCtx}、{@link AndroidPubkey}，并补上连接/读超时（libadb 的
 * Socket 无超时会卡死在非配对端口上）。
 *
 * <p>放在同包名下是为了直接复用 libadb 里包内可见的 {@code PairingAuthCtx}/{@code SslUtils}/{@code AndroidPubkey}。
 */
public final class AdbPairingCompat {
    private static final String TAG = "AudioMixing";
    private static final String EXPORT_LABEL = "adb-label\u0000";
    private static final int EXPORT_SIZE = 64;
    private static final byte VERSION = 1;
    private static final byte TYPE_SPAKE2 = 0;
    private static final byte TYPE_PEER_INFO = 1;
    private static final int MAX_PAYLOAD = 16384;
    private static final int PEER_INFO_SIZE = 8192;
    private static final int CONNECT_TIMEOUT_MS = 1500;
    private static final int READ_TIMEOUT_MS = 4000;

    private AdbPairingCompat() {
    }

    /**
     * 对 {@code host:port} 用 6 位配对码走一遍 ADB 配对（SPAKE2 + 加密 PeerInfo）。
     * 返回 true = 系统 adbd 已记住本机公钥；失败抛异常由调用方收集原因。
     */
    public static boolean pair(String host, int port, String code, String deviceName,
                               PrivateKey privateKey, Certificate certificate) throws Exception {
        if (Build.VERSION.SDK_INT < 29) {
            throw new IOException("无线调试配对需要 Android 10 及以上");
        }
        Socket raw = new Socket();
        SSLSocket ssl = null;
        PairingAuthCtx auth = null;
        try {
            raw.connect(new InetSocketAddress(host, port), CONNECT_TIMEOUT_MS);
            raw.setSoTimeout(READ_TIMEOUT_MS);
            raw.setTcpNoDelay(true);
            KeyPair keyPair = new KeyPair(privateKey, certificate);
            // libadb 的 SslUtils 静态缓存不是线程安全的：并发尝试多个候选端口时，
            // 一个线程可能拿到「已赋值但还没 init()」的 SSLContext（IllegalStateException）。
            // 这里串行化首次初始化，之后直接命中缓存。
            SSLContext ctx;
            synchronized (AdbPairingCompat.class) {
                ctx = SslUtils.getSslContext(keyPair);
            }
            ssl = (SSLSocket) ctx.getSocketFactory().createSocket(raw, host, port, true);
            ssl.setSoTimeout(READ_TIMEOUT_MS);
            ssl.startHandshake();
            Log.d(TAG, "无线调试配对：TLS 握手成功（端口 " + port + "）");

            byte[] exported = exportKeyingMaterial(ssl);
            byte[] pswd = code.getBytes(StandardCharsets.UTF_8);
            byte[] material = new byte[pswd.length + exported.length];
            System.arraycopy(pswd, 0, material, 0, pswd.length);
            System.arraycopy(exported, 0, material, pswd.length, exported.length);
            auth = PairingAuthCtx.createAlice(material);
            if (auth == null) {
                throw new IOException("SPAKE2 初始化失败");
            }
            DataInputStream in = new DataInputStream(ssl.getInputStream());
            DataOutputStream out = new DataOutputStream(ssl.getOutputStream());

            // 1) 交换 SPAKE2 消息
            writePacket(out, TYPE_SPAKE2, auth.getMsg());
            byte[] peerMsg = readPacket(in, TYPE_SPAKE2);
            if (!auth.initCipher(peerMsg)) {
                return false;   // 配对码不对
            }

            // 2) 交换加密的 PeerInfo（本机 RSA 公钥 + 设备名）
            ByteBuffer info = ByteBuffer.allocate(PEER_INFO_SIZE).order(ByteOrder.BIG_ENDIAN);
            byte[] keyBlob = AndroidPubkey.encodeWithName(
                    (RSAPublicKey) keyPair.getPublicKey(),
                    deviceName == null ? "" : deviceName);
            info.put(TYPE_SPAKE2);   // PeerInfo.type: 0 = ADB_RSA_PUB_KEY
            byte[] data = new byte[PEER_INFO_SIZE - 1];
            System.arraycopy(keyBlob, 0, data, 0, Math.min(keyBlob.length, data.length));
            info.put(data);
            byte[] encrypted = auth.encrypt(info.array());
            if (encrypted == null) {
                throw new IOException("PeerInfo 加密失败");
            }
            writePacket(out, TYPE_PEER_INFO, encrypted);
            byte[] resp = readPacket(in, TYPE_PEER_INFO);
            byte[] plain = auth.decrypt(resp);
            if (plain == null || plain.length != PEER_INFO_SIZE) {
                throw new IOException("PeerInfo 校验失败");
            }
            return true;
        } finally {
            if (auth != null) {
                try {
                    auth.destroy();
                } catch (Throwable ignored) {
                }
            }
            if (ssl != null) {
                try {
                    ssl.close();
                } catch (Throwable ignored) {
                }
            }
            try {
                raw.close();
            } catch (Throwable ignored) {
            }
        }
    }

    /** TLS exporter：优先用公开 SDK API（Android 17 不再被 hidden API 拦截），失败再退回 Conscrypt 反射。 */
    private static byte[] exportKeyingMaterial(SSLSocket ssl) throws SSLException {
        try {
            byte[] out = SSLSockets.exportKeyingMaterial(ssl, EXPORT_LABEL, null, EXPORT_SIZE);
            if (out != null && out.length == EXPORT_SIZE) {
                return out;
            }
        } catch (Throwable t) {
            Log.w(TAG, "SSLSockets.exportKeyingMaterial 失败，尝试兼容回退：" + t);
        }
        try {
            Class<?> cls = Class.forName("com.android.org.conscrypt.Conscrypt");
            java.lang.reflect.Method m = cls.getMethod("exportKeyingMaterial",
                    SSLSocket.class, String.class, byte[].class, int.class);
            Object r = m.invoke(null, ssl, EXPORT_LABEL, null, EXPORT_SIZE);
            if (r instanceof byte[]) {
                return (byte[]) r;
            }
        } catch (Throwable t) {
            throw new SSLException("无法导出 TLS 配对密钥：" + t);
        }
        throw new SSLException("无法导出 TLS 配对密钥");
    }

    private static void writePacket(DataOutputStream out, byte type, byte[] payload) throws IOException {
        if (payload == null || payload.length <= 0 || payload.length > MAX_PAYLOAD) {
            throw new IOException("配对包长度不合法：" + (payload == null ? 0 : payload.length));
        }
        ByteBuffer header = ByteBuffer.allocate(6).order(ByteOrder.BIG_ENDIAN);
        header.put(VERSION);
        header.put(type);
        header.putInt(payload.length);
        out.write(header.array());
        out.write(payload);
        out.flush();
    }

    private static byte[] readPacket(DataInputStream in, byte expectedType) throws IOException {
        byte[] hb = new byte[6];
        in.readFully(hb);
        ByteBuffer header = ByteBuffer.wrap(hb).order(ByteOrder.BIG_ENDIAN);
        byte ver = header.get();
        byte type = header.get();
        int size = header.getInt();
        if (ver != VERSION || type != expectedType || size <= 0 || size > MAX_PAYLOAD) {
            throw new IOException("配对回包不合法：ver=" + ver + " type=" + type + " size=" + size);
        }
        byte[] payload = new byte[size];
        in.readFully(payload);
        return payload;
    }
}
