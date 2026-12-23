package com.audiomixing.app;

import java.util.ArrayList;
import java.util.List;

/**
 * 手机端「连接/断开指定 WiFi」环境自动化的状态机（纯 Java，不依赖 Android，方便单测）。
 *
 * <p>★ 2.94（用户反馈「连接特定 WiFi 的环境自动化在手机上不能有效触发」）：
 * <ul>
 *   <li>首次观察时如果已经连着 WiFi，按一次“连接事件”触发 —— 与电脑端
 *       {@code _environment_tick()} 保存规则后立即求值的口径对齐，避免“先连好 WiFi
 *       再开 App / 导入规则就永远不触发”；</li>
 *   <li>连接后暂时读不到 SSID（缺定位权限/定位关闭）时先保持“已连接、名称未知”，
 *       等权限到位、真的读到名称后再补发一次连接事件；</li>
 *   <li>切换 WiFi 只对非空旧名称发断开事件，读不到名称时不再误发“断开空 WiFi”；</li>
 *   <li>断开后清空旧名称，重连后即使先读不到名称，之后读到同一名称也能正确触发。</li>
 * </ul>
 *
 * <p>触发事件只负责“连接/断开 + SSID”，是否执行规则仍由 {@link Engine#runAutomationRules}
 * 决定（指定了 WiFi 名称的规则在 SSID 为空时不会执行）。
 */
final class WifiAutomationTracker {

    static final String TRIGGER_CONNECTED = "wifi_connected";
    static final String TRIGGER_DISCONNECTED = "wifi_disconnected";

    static final class Event {
        final String trigger;
        final String ssid;

        Event(String trigger, String ssid) {
            this.trigger = trigger;
            this.ssid = ssid == null ? "" : ssid;
        }
    }

    private boolean initialized;
    private boolean connected;
    private String lastSsid = "";

    /** 重新观察当前 WiFi 状态（导入/保存规则或权限变化后调用，让当前已连 WiFi 立刻重新求值）。 */
    synchronized void reset() {
        initialized = false;
        connected = false;
        lastSsid = "";
    }

    /** 传入一次观察结果，返回这次应触发的（trigger, ssid）事件列表。 */
    synchronized List<Event> observe(boolean nowConnected, String nowSsid) {
        String ssid = cleanSsid(nowSsid);
        List<Event> out = new ArrayList<Event>();
        if (!initialized) {
            initialized = true;
            connected = nowConnected;
            lastSsid = nowConnected ? ssid : "";
            // 与电脑端一致：首次观察到的已连接 WiFi 算一次连接事件。
            if (nowConnected && !ssid.isEmpty()) {
                out.add(new Event(TRIGGER_CONNECTED, ssid));
            }
            return out;
        }
        if (nowConnected && !connected) {
            connected = true;
            if (!ssid.isEmpty()) {
                lastSsid = ssid;
            }
            out.add(new Event(TRIGGER_CONNECTED, ssid));
        } else if (!nowConnected && connected) {
            String old = lastSsid;
            connected = false;
            lastSsid = "";
            out.add(new Event(TRIGGER_DISCONNECTED, old));
        } else if (nowConnected && connected) {
            if (!ssid.isEmpty() && !ssid.equals(lastSsid)) {
                String old = lastSsid;
                lastSsid = ssid;
                if (!old.isEmpty()) {
                    out.add(new Event(TRIGGER_DISCONNECTED, old));
                }
                out.add(new Event(TRIGGER_CONNECTED, ssid));
            } else if (!ssid.isEmpty()) {
                lastSsid = ssid;
            }
        }
        return out;
    }

    synchronized boolean isConnected() {
        return connected;
    }

    synchronized String lastSsid() {
        return lastSsid;
    }

    /** 清理系统返回的 SSID：去引号、过滤 {@code <unknown ssid>} 与 {@code 0x..} 隐藏网络。 */
    static String cleanSsid(String raw) {
        if (raw == null) {
            return "";
        }
        String s = raw.trim();
        if (s.length() >= 2 && s.startsWith("\"") && s.endsWith("\"")) {
            s = s.substring(1, s.length() - 1).trim();
        }
        if (s.isEmpty() || s.startsWith("<") || s.equalsIgnoreCase("unknown ssid")
                || s.startsWith("0x")) {
            return "";
        }
        return s;
    }
}
