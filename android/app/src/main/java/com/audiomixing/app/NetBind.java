package com.audiomixing.app;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.ConnectivityManager;
import android.net.LinkAddress;
import android.net.LinkProperties;
import android.net.Network;
import android.net.NetworkCapabilities;

import java.io.IOException;
import java.net.DatagramSocket;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/**
 * ★ 2026-12-26：Android 多网络出口选择 + socket 绑定。
 *
 * <p>USB 网络共享（rndis0/usb0）、无外网的 Wi-Fi、蜂窝数据、VPN 在 Android 上是不同的
 * {@link Network}；未绑定 {@code Network} 的 socket 只按系统默认网络走。发往 USB 对端
 * 子网的音频/信标会从默认网络出去或直接失败。本类用 {@link ConnectivityManager} 枚举
 * 全部网络，按目标 IP 所在子网选对应 {@link Network}，并调用
 * {@code network.bindSocket(socket)} 绑定出口。
 *
 * <p>找不到精确子网时返回 null（调用方退回系统默认出口，保持旧行为）。
 */
public final class NetBind implements SendFanout.SocketOpener {

    private static final String PREFS = "audiomixing";
    private static final String KEY_LINK_PREF = "link_preference";

    private final Context appCtx;
    private volatile String lastBindError = "";

    public NetBind(Context context) {
        this.appCtx = context == null ? null : context.getApplicationContext();
    }

    public String lastBindError() {
        return lastBindError;
    }

    /** 读本机保存的点对点链路偏好（auto / wired / wireless），默认 auto。 */
    public String preference() {
        if (appCtx == null) {
            return "auto";
        }
        try {
            SharedPreferences sp = appCtx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
            String v = sp.getString(KEY_LINK_PREF, "auto");
            return ("wired".equals(v) || "wireless".equals(v)) ? v : "auto";
        } catch (Throwable t) {
            return "auto";
        }
    }

    private ConnectivityManager cm() {
        if (appCtx == null) {
            return null;
        }
        try {
            Object svc = appCtx.getSystemService(Context.CONNECTIVITY_SERVICE);
            return (svc instanceof ConnectivityManager) ? (ConnectivityManager) svc : null;
        } catch (Throwable t) {
            return null;
        }
    }

    /** 枚举当前所有带 IPv4 地址的网络（过滤 VPN / 回环 / 链路本地）。 */
    public List<NetPick.Face> faces(String preference) {
        ConnectivityManager cm = cm();
        if (cm == null) {
            return Collections.emptyList();
        }
        List<NetPick.Face> out = new ArrayList<>();
        try {
            Network[] nets;
            try {
                nets = cm.getAllNetworks();
            } catch (Throwable t) {
                nets = null;
            }
            if (nets == null || nets.length == 0) {
                Network active = cm.getActiveNetwork();
                nets = active == null ? new Network[0] : new Network[]{active};
            }
            for (Network n : nets) {
                if (n == null) {
                    continue;
                }
                NetworkCapabilities caps = null;
                LinkProperties lp = null;
                try {
                    caps = cm.getNetworkCapabilities(n);
                } catch (Throwable ignored) {
                }
                try {
                    lp = cm.getLinkProperties(n);
                } catch (Throwable ignored) {
                }
                if (lp == null) {
                    continue;
                }
                boolean vpn = false, usb = false, eth = false, wifi = false, cell = false;
                if (caps != null) {
                    try {
                        vpn = caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN);
                        usb = caps.hasTransport(8);   // TRANSPORT_USB（API 31 常量值 8）
                        eth = caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET);
                        wifi = caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI);
                        cell = caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR);
                    } catch (Throwable ignored) {
                    }
                }
                if (vpn) {
                    continue;   // 虚拟/隧道网络不参与局域网直连出口选择（与地址排序一致）
                }
                String iface = "";
                try {
                    iface = lp.getInterfaceName() == null ? "" : lp.getInterfaceName();
                } catch (Throwable ignored) {
                }
                String kind = NetPick.kindOf(iface, usb, eth, wifi, cell);
                if (cell && !usb && !eth && !wifi) {
                    continue;   // 蜂窝网络不是局域网链路，别往它上面发信标/绑音频
                }
                List<LinkAddress> addrs = null;
                try {
                    addrs = lp.getLinkAddresses();
                } catch (Throwable ignored) {
                }
                if (addrs == null) {
                    continue;
                }
                for (LinkAddress la : addrs) {
                    if (la == null) {
                        continue;
                    }
                    InetAddress a = null;
                    int prefix = 24;
                    try {
                        a = la.getAddress();
                        prefix = la.getPrefixLength();
                    } catch (Throwable ignored) {
                    }
                    if (!(a instanceof Inet4Address) || a.isLoopbackAddress()) {
                        continue;
                    }
                    String ip = a.getHostAddress();
                    if (ip == null || ip.isEmpty() || ip.startsWith("169.254.")) {
                        continue;
                    }
                    if (prefix < 0 || prefix > 32) {
                        prefix = 24;
                    }
                    String bc = NetPick.broadcastOf(ip, prefix);
                    out.add(new NetPick.Face(iface, ip, prefix, kind, bc, n));
                }
            }
        } catch (Throwable t) {
            lastBindError = "枚举网络失败：" + t;
        }
        return out;
    }

    /** 目标 IP 所属的本地网络；找不到精确子网时退回当前默认网络（可能为 null）。 */
    public NetPick.Face faceForHost(String host, String preference) {
        List<NetPick.Face> fs = faces(preference);
        NetPick.Face pick = NetPick.pickBest(fs, host, preference);
        if (pick != null) {
            return pick;
        }
        ConnectivityManager cm = cm();
        if (cm != null && !fs.isEmpty()) {
            try {
                Network active = cm.getActiveNetwork();
                if (active != null) {
                    for (NetPick.Face f : fs) {
                        if (f != null && active.equals(f.tag)) {
                            return f;
                        }
                    }
                }
            } catch (Throwable ignored) {
            }
        }
        return null;
    }

    /**
     * 新建一个发送用 UDP socket，并绑定到 {@code face} 对应的 Network。
     * 绑定失败时仍返回未绑定 socket（退回默认出口，行为不弱于旧版），错误记在 lastBindError。
     */
    public DatagramSocket openForFace(NetPick.Face face) throws IOException {
        DatagramSocket s = new DatagramSocket();
        try {
            s.setSendBufferSize(64 * 1024);
        } catch (Throwable ignored) {
        }
        try {
            s.setBroadcast(true);
        } catch (Throwable ignored) {
        }
        if (face != null && face.tag instanceof Network) {
            try {
                ((Network) face.tag).bindSocket(s);
            } catch (Throwable t) {
                lastBindError = "绑定网络失败(" + face + ")：" + t;
                // 绑定失败不关闭：默认出口至少保留旧行为；目标链路是否通由发送结果反映。
            }
        }
        return s;
    }

    /**
     * 新建一个发送组播用的 MulticastSocket，并把组播出口固定到 {@code face} 的网卡。
     * 绑定失败时仍返回可用 socket（退回默认出口）。调用方负责缓存与关闭。
     */
    public java.net.MulticastSocket openMulticastForFace(NetPick.Face face) throws IOException {
        java.net.MulticastSocket ms = new java.net.MulticastSocket();
        try {
            ms.setTimeToLive(2);
        } catch (Throwable ignored) {
        }
        try {
            ms.setBroadcast(true);
        } catch (Throwable ignored) {
        }
        if (face != null) {
            try {
                java.net.NetworkInterface nif = java.net.NetworkInterface.getByName(face.iface);
                if (nif != null) {
                    ms.setNetworkInterface(nif);
                }
            } catch (Throwable t) {
                lastBindError = "设置组播网卡失败(" + face + ")：" + t;
            }
            if (face.tag instanceof Network) {
                try {
                    ((Network) face.tag).bindSocket(ms);
                } catch (Throwable t) {
                    lastBindError = "绑定组播网络失败(" + face + ")：" + t;
                }
            }
        }
        return ms;
    }

    /** SendFanout.SocketOpener 实现：按目标 IP 选网络并返回绑定后的 socket。 */
    @Override
    public DatagramSocket open(String host) throws IOException {
        return openForFace(faceForHost(host, preference()));
    }
}
