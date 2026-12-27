package com.audiomixing.app;

import java.util.List;

/**
 * ★ 2026-12-26：多网络出口选择的纯 Java 规则（不依赖 android.*，JVM 直接测）。
 *
 * <p>为什么必须有它：Android 同时存在 Wi-Fi / 蜂窝（默认网络）与 USB 网络共享（非默认网络）时，
 * 没绑定 {@code Network} 的 socket 会按系统默认网络出口走 —— 发往 USB 对端（如 192.168.42.x）
 * 的音频包会从 Wi-Fi/蜂窝出去并被丢掉，现场就是“USB 不传音频、电脑听不到手机声音”。
 * 这里只负责“目标 IP 属于哪张本地网卡/哪个子网”，真正的 {@code Network.bindSocket}
 * 在 {@link NetBind} 里做。
 */
public final class NetPick {

    private NetPick() {
    }

    /** 一张本地 IPv4 网络（一张网卡的一个地址）。 */
    public static final class Face {
        public final String iface;      // 网卡名，如 rndis0 / wlan0 / eth0
        public final String ip;         // 本机 IPv4 地址
        public final int prefix;        // 前缀长度（通常 24）
        public final String kind;       // usb / wired / wireless / other
        public final String broadcast;  // 该子网的定向广播地址
        /** 安卓侧放 android.net.Network 对象；纯 Java 测试可放 null。 */
        public final Object tag;

        public Face(String iface, String ip, int prefix, String kind, String broadcast, Object tag) {
            this.iface = iface == null ? "" : iface;
            this.ip = ip == null ? "" : ip;
            this.prefix = prefix;
            this.kind = kind == null ? "other" : kind;
            this.broadcast = broadcast == null ? "" : broadcast;
            this.tag = tag;
        }

        @Override
        public String toString() {
            return iface + "(" + ip + "/" + prefix + "," + kind + ")";
        }
    }

    /** 把网卡名 + 系统声明的 transport 归成 usb / wired / wireless / other（与发现层同口径）。 */
    public static String kindOf(String iface, boolean usbTransport, boolean ethTransport,
                                boolean wifiTransport, boolean cellularTransport) {
        String n = iface == null ? "" : iface.toLowerCase(java.util.Locale.US);
        // USB 网络共享在部分 ROM 上 reported 成 Ethernet transport，所以网卡名优先判 USB。
        if (n.startsWith("usb") || n.startsWith("rndis") || usbTransport) {
            return "usb";
        }
        if (n.startsWith("wlan") || n.startsWith("swlan") || n.startsWith("ap")
                || wifiTransport) {
            return "wireless";
        }
        if (n.startsWith("eth") || ethTransport) {
            return "wired";
        }
        if (cellularTransport || n.startsWith("rmnet") || n.startsWith("ccmni")) {
            return "other";
        }
        return "other";
    }

    /** ★ 2.110：这张网卡是否算可用局域网（WiFi 无外网、USB 网络共享、有线都算）。 */
    public static boolean isLanKind(String kind) {
        String k = kind == null ? "" : kind.trim().toLowerCase(java.util.Locale.US);
        return "wireless".equals(k) || "usb".equals(k) || "wired".equals(k);
    }

    /** ★ 2.110：域内全部局域网链路断开后，满 2 秒才退出（防瞬时抖动误退）。 */
    public static final long DOMAIN_EXIT_DELAY_MS = 2000L;
    public static final String ZONE_LAN_LOST_MESSAGE = "局域网已断开，已自动退出域";
    public static final String P2P_LAN_LOST_MESSAGE = "局域网已断开，已自动停止点对点与广播";

    public static boolean shouldExitDomain(boolean inZone, boolean hasLan,
                                           long missingSince, long now) {
        return inZone && !hasLan && missingSince > 0
                && now - missingSince >= DOMAIN_EXIT_DELAY_MS;
    }

    /** ★ 2.59.27：局域网恢复后清掉上次断网自动退出的旧提示，不能一直挂在域页。 */
    public static boolean shouldClearLanLostMessage(String applyError, boolean hasLan) {
        return hasLan && ZONE_LAN_LOST_MESSAGE.equals(applyError == null ? "" : applyError);
    }

    /** ★ 2.59.27：点对点/广播在有工作时，所有局域网链路断开满 2 秒才自动停止。 */
    public static boolean shouldStopP2pOnLanLoss(boolean hasWork, boolean hasLan,
                                                 long missingSince, long now) {
        return shouldExitDomain(hasWork, hasLan, missingSince, now);
    }

    /** 链路偏好打分：越高越优先；auto/wired 与发现层一致 = USB > 有线 > Wi-Fi。 */
    public static int score(String kind, String preference) {
        String pref = preference == null ? "" : preference.trim().toLowerCase(java.util.Locale.US);
        String k = kind == null ? "" : kind.trim().toLowerCase(java.util.Locale.US);
        if ("wireless".equals(pref)) {
            if ("wireless".equals(k)) return 60;
            if ("usb".equals(k)) return 50;
            if ("wired".equals(k)) return 40;
            return 10;
        }
        if ("usb".equals(k)) return 60;
        if ("wired".equals(k)) return 50;
        if ("wireless".equals(k)) return 40;
        return 10;
    }

    /** 点分十进制 IPv4 → 无符号 32 位值（0..0xFFFFFFFF）；非法（域名/空串/越界）返回 -1。 */
    public static long ipv4ToInt(String ip) {
        if (ip == null) {
            return -1L;
        }
        String s = ip.trim();
        if (s.isEmpty() || s.indexOf(':') >= 0) {
            return -1L;
        }
        String[] parts = s.split("\\.", -1);
        if (parts.length != 4) {
            return -1L;
        }
        long v = 0L;
        for (String p : parts) {
            if (p.isEmpty() || p.length() > 3) {
                return -1L;
            }
            int n;
            try {
                n = Integer.parseInt(p);
            } catch (NumberFormatException e) {
                return -1L;
            }
            if (n < 0 || n > 255) {
                return -1L;
            }
            v = (v << 8) | n;
        }
        return v & 0xFFFFFFFFL;
    }

    public static String intToIpv4(long v) {
        return ((v >>> 24) & 0xFF) + "." + ((v >>> 16) & 0xFF) + "."
                + ((v >>> 8) & 0xFF) + "." + (v & 0xFF);
    }

    private static long maskOf(int prefix) {
        if (prefix <= 0) {
            return 0L;
        }
        if (prefix >= 32) {
            return 0xFFFFFFFFL;
        }
        return (0xFFFFFFFFL << (32 - prefix)) & 0xFFFFFFFFL;
    }

    /** addr 是否落在 ip/prefix 这个子网里。 */
    public static boolean inSubnet(long addr, String ip, int prefix) {
        long base = ipv4ToInt(ip);
        if (addr < 0 || base < 0 || prefix < 0 || prefix > 32) {
            return false;
        }
        long mask = maskOf(prefix);
        return ((addr & mask) == (base & mask));
    }

    /** 算该 IPv4/前缀的定向广播地址（失败返回空串）。 */
    public static String broadcastOf(String ip, int prefix) {
        long base = ipv4ToInt(ip);
        if (base < 0 || prefix < 0 || prefix > 32) {
            return "";
        }
        long mask = maskOf(prefix);
        long hostMask = (~mask) & 0xFFFFFFFFL;
        return intToIpv4((base & mask) | hostMask);
    }

    /** 目标 IP 落在哪张本地网络的子网里；找不到返回 null。 */
    public static Face pickBest(List<Face> faces, String host, String preference) {
        long target = ipv4ToInt(host);
        if (target < 0 || faces == null || faces.isEmpty()) {
            return null;
        }
        Face best = null;
        int bestScore = -1;
        for (Face f : faces) {
            if (f == null || !inSubnet(target, f.ip, f.prefix)) {
                continue;
            }
            int sc = score(f.kind, preference);
            if (sc > bestScore) {
                bestScore = sc;
                best = f;
            }
        }
        return best;
    }
}
