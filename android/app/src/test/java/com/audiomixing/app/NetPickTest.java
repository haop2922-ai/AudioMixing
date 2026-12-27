package com.audiomixing.app;

import java.util.ArrayList;
import java.util.List;

/**
 * ★ 2026-12-26：多网络出口选择的纯 JVM 自检（不依赖安卓）。
 *
 * <pre>
 *   javac -d out NetPick.java NetPickTest.java
 *   java -cp out com.audiomixing.app.NetPickTest
 * </pre>
 *
 * <p>钉住两类必错点：① 发往 USB 网络共享子网的包必须选中 usb 那条网络（不能误走 Wi-Fi，
 * 否则 Android 会把非默认网络出口的包发丢）；② 任意前缀（/24、/21）的子网与广播地址计算正确。
 */
public final class NetPickTest {

    private static int passed = 0;
    private static int failed = 0;

    private static void check(String label, boolean ok) {
        if (ok) {
            passed++;
            System.out.println("  [PASS] " + label);
        } else {
            failed++;
            System.out.println("  [FAIL] " + label);
        }
    }

    public static void main(String[] args) {
        List<NetPick.Face> faces = new ArrayList<>();
        NetPick.Face wifi = new NetPick.Face("wlan0", "192.168.0.129", 24, "wireless",
                NetPick.broadcastOf("192.168.0.129", 24), "wifi-tag");
        NetPick.Face usb = new NetPick.Face("rndis0", "192.168.42.129", 24, "usb",
                NetPick.broadcastOf("192.168.42.129", 24), "usb-tag");
        faces.add(wifi);
        faces.add(usb);

        System.out.println("== 1. 网卡类型 / 排序偏好 ==");
        check("rndis0 归为 usb（即使系统报成 Ethernet transport）",
                "usb".equals(NetPick.kindOf("rndis0", false, true, false, false)));
        check("wlan0 归为 wireless", "wireless".equals(NetPick.kindOf("wlan0", false, false, true, false)));
        check("eth0 归为 wired", "wired".equals(NetPick.kindOf("eth0", false, true, false, false)));
        check("auto 偏好 USB > 有线 > Wi-Fi",
                NetPick.score("usb", "auto") > NetPick.score("wired", "auto")
                        && NetPick.score("wired", "auto") > NetPick.score("wireless", "auto"));
        check("Wi-Fi 优先时 wireless 最高",
                NetPick.score("wireless", "wireless") > NetPick.score("usb", "wireless"));

        System.out.println();
        System.out.println("== 2. 按目标 IP 选对本地网络 ==");
        NetPick.Face pickUsb = NetPick.pickBest(faces, "192.168.42.1", "auto");
        check("目标 192.168.42.1（USB 对端）→ 选中 usb 网络",
                pickUsb != null && "usb".equals(pickUsb.kind) && "usb-tag".equals(pickUsb.tag));
        NetPick.Face pickWifi = NetPick.pickBest(faces, "192.168.0.102", "auto");
        check("目标 192.168.0.102（Wi-Fi 对端）→ 选中 wireless 网络",
                pickWifi != null && "wireless".equals(pickWifi.kind));
        check("不在任何本地子网的地址返回 null（退回默认出口）",
                NetPick.pickBest(faces, "10.9.8.7", "auto") == null);
        check("非法/域名地址返回 null", NetPick.pickBest(faces, "example.com", "auto") == null);

        System.out.println();
        System.out.println("== 3. 子网与广播地址（任意前缀）==");
        check("IPv4 解析 192.168.42.129",
                NetPick.ipv4ToInt("192.168.42.129") == 0xC0A82A81L);
        check("越界地址判非法", NetPick.ipv4ToInt("192.168.1.999") == -1);
        check("/24 广播 192.168.42.255",
                "192.168.42.255".equals(NetPick.broadcastOf("192.168.42.129", 24)));
        check("/21 广播 172.18.39.255（不再硬编码 /24）",
                "172.18.39.255".equals(NetPick.broadcastOf("172.18.34.232", 21)));
        check("172.18.34.232/21 与 172.18.39.200 同子网",
                NetPick.inSubnet(NetPick.ipv4ToInt("172.18.39.200"), "172.18.34.232", 21));
        check("172.18.34.232/21 与 172.18.40.1 不同子网",
                !NetPick.inSubnet(NetPick.ipv4ToInt("172.18.40.1"), "172.18.34.232", 21));

        System.out.println();
        System.out.println("== 4. 域断网退出（WiFi/USB/有线，2 秒防抖）==");
        check("wireless/usb/wired 都算局域网", NetPick.isLanKind("wireless")
                && NetPick.isLanKind("usb") && NetPick.isLanKind("wired"));
        check("cellular/other 不算局域网",
                !NetPick.isLanKind("other") && !NetPick.isLanKind(""));
        check("未满 2 秒不退出", !NetPick.shouldExitDomain(true, false, 1000L, 2500L));
        check("满 2 秒且无局域网才退出", NetPick.shouldExitDomain(true, false, 1000L, 3000L));
        check("还有 USB/有线局域网时不退出", !NetPick.shouldExitDomain(true, true, 1000L, 9000L));
        check("不在域中不触发退出", !NetPick.shouldExitDomain(false, false, 1000L, 9000L));
        check("局域网恢复后清掉断网自动退出旧提示",
                NetPick.shouldClearLanLostMessage(NetPick.ZONE_LAN_LOST_MESSAGE, true));
        check("局域网还没恢复时保留提示",
                !NetPick.shouldClearLanLostMessage(NetPick.ZONE_LAN_LOST_MESSAGE, false));
        check("不误清其他错误提示",
                !NetPick.shouldClearLanLostMessage("加入私域被拒绝", true));
        check("点对点/广播断网未满 2 秒不停止",
                !NetPick.shouldStopP2pOnLanLoss(true, false, 1000L, 2500L));
        check("点对点/广播断网满 2 秒自动停止",
                NetPick.shouldStopP2pOnLanLoss(true, false, 1000L, 3000L));
        check("还有 USB/有线时不停止点对点/广播",
                !NetPick.shouldStopP2pOnLanLoss(true, true, 1000L, 9000L));
        check("没有点对点/广播工作时不触发停止",
                !NetPick.shouldStopP2pOnLanLoss(false, false, 1000L, 9000L));

        System.out.println("----------------------------------------");
        System.out.println("共 " + (passed + failed) + " 项，通过 " + passed + "，失败 " + failed);
        if (failed > 0) {
            System.exit(1);
        }
    }
}
