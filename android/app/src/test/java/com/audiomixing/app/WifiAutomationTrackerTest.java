package com.audiomixing.app;

import java.util.List;

/**
 * WifiAutomationTracker 的纯 JVM 自检（不依赖安卓，javac/java 直接跑）：
 *
 * <pre>
 *   javac -d out WifiAutomationTracker.java WifiAutomationTrackerTest.java
 *   java -cp out com.audiomixing.app.WifiAutomationTrackerTest
 * </pre>
 */
public final class WifiAutomationTrackerTest {

    private static int passed = 0;
    private static int failed = 0;

    private static void check(boolean ok, String label) {
        if (ok) {
            passed++;
            System.out.println("  [PASS] " + label);
        } else {
            failed++;
            System.out.println("  [FAIL] " + label);
        }
    }

    private static boolean one(List<WifiAutomationTracker.Event> evs, String trigger, String ssid) {
        return evs != null && evs.size() == 1
                && trigger.equals(evs.get(0).trigger)
                && ssid.equals(evs.get(0).ssid);
    }

    public static void main(String[] args) {
        System.out.println("== SSID 清理 ==");
        check("HomeA".equals(WifiAutomationTracker.cleanSsid("\"HomeA\"")), "去掉系统引号");
        check("Home A".equals(WifiAutomationTracker.cleanSsid("  Home A  ")), "去掉首尾空格");
        check("".equals(WifiAutomationTracker.cleanSsid("<unknown ssid>")), "过滤 <unknown ssid>");
        check("".equals(WifiAutomationTracker.cleanSsid("unknown ssid")), "过滤 unknown ssid");
        check("".equals(WifiAutomationTracker.cleanSsid("0x1234")), "过滤隐藏网络 0x");
        check("".equals(WifiAutomationTracker.cleanSsid(null)), "null 当空串");

        System.out.println("== 首次已连接：对齐电脑端，立刻触发一次连接 ==");
        WifiAutomationTracker t = new WifiAutomationTracker();
        List<WifiAutomationTracker.Event> ev = t.observe(true, "HomeA");
        check(one(ev, WifiAutomationTracker.TRIGGER_CONNECTED, "HomeA"),
                "首次观察已连 HomeA → 触发连接 HomeA");
        check(t.isConnected() && "HomeA".equals(t.lastSsid()), "状态记为已连接 HomeA");
        check(t.observe(true, "HomeA").isEmpty(), "同一 WiFi 不重复触发");

        System.out.println("== 切换 / 断开 / 重连 ==");
        ev = t.observe(true, "HomeB");
        check(ev.size() == 2
                        && WifiAutomationTracker.TRIGGER_DISCONNECTED.equals(ev.get(0).trigger)
                        && "HomeA".equals(ev.get(0).ssid)
                        && WifiAutomationTracker.TRIGGER_CONNECTED.equals(ev.get(1).trigger)
                        && "HomeB".equals(ev.get(1).ssid),
                "A→B 触发断开 A + 连接 B");
        ev = t.observe(false, "");
        check(one(ev, WifiAutomationTracker.TRIGGER_DISCONNECTED, "HomeB"), "断开触发断开 HomeB");
        check(!t.isConnected() && "".equals(t.lastSsid()), "断开后清空旧名称");
        ev = t.observe(true, "");
        check(one(ev, WifiAutomationTracker.TRIGGER_CONNECTED, ""), "重连但读不到名称 → 连接空名称");
        ev = t.observe(true, "HomeB");
        check(one(ev, WifiAutomationTracker.TRIGGER_CONNECTED, "HomeB"),
                "之后读到 HomeB 补发连接（不误发断开空名称）");
        check(t.observe(true, "HomeB").isEmpty(), "补发后同一 WiFi 不再重复");

        System.out.println("== 权限未授予：先读不到 SSID，授予后补触发 ==");
        WifiAutomationTracker p = new WifiAutomationTracker();
        check(p.observe(true, "").isEmpty(), "首次已连接但读不到名称 → 不触发指定 WiFi");
        ev = p.observe(true, "PhoneHotspot");
        check(one(ev, WifiAutomationTracker.TRIGGER_CONNECTED, "PhoneHotspot"),
                "权限到位读到名称 → 补发连接 PhoneHotspot");

        System.out.println("== 启动时未连 WiFi，之后连接 ==");
        WifiAutomationTracker d = new WifiAutomationTracker();
        check(d.observe(false, "").isEmpty(), "首次未连接 → 不触发");
        ev = d.observe(true, "Cafe");
        check(one(ev, WifiAutomationTracker.TRIGGER_CONNECTED, "Cafe"), "随后连接 Cafe → 触发连接");

        System.out.println("== reset：导入/保存规则/授权后按当前 WiFi 重新求值 ==");
        d.reset();
        ev = d.observe(true, "Cafe");
        check(one(ev, WifiAutomationTracker.TRIGGER_CONNECTED, "Cafe"),
                "reset 后仍连着 Cafe → 再次触发连接");

        System.out.println("----------------------------------------");
        System.out.println("共 " + (passed + failed) + " 项，通过 " + passed + "，失败 " + failed);
        if (failed > 0) {
            System.exit(1);
        }
    }
}
