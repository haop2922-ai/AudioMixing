package com.audiomixing.app;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/**
 * ★ 2.72（用户第 6 条）：手机端自动化（对齐电脑端「环境自动化」的核心能力）。
 *
 * <p>一条自动化 = 触发时机（软件启动 / 连接 WiFi / 断开 WiFi）+ 若干步骤。
 * 步骤覆盖手机上真正常用的能力：
 * <ul>
 *   <li>点对点：听它 / 送给它 / 智连 的开与关（绑定一台在线设备）</li>
 *   <li>广播：广播我的声音 / 听广播 的开与关</li>
 *   <li>域：打开（公域）/ 关闭 / 开启或关闭本机私域（服务端）/ 本机出声或切回激活</li>
 *   <li>音源：切到本机声音 / 麦克风</li>
 * </ul>
 *
 * <p>规则存 SharedPreferences（键 {@code automations}），由 {@link Engine} 在触发时机执行；
 * 界面在顶部「自动化」按键里管理（原「诊断」按键位置，诊断仍可从「报官」里打开）。
 */
final class Automation {

    private static final String PREFS = "audiomixing";
    private static final String KEY_RULES = "automations";

    static final String TRIGGER_STARTUP = "startup";
    static final String TRIGGER_WIFI_CONNECTED = "wifi_connected";
    static final String TRIGGER_WIFI_DISCONNECTED = "wifi_disconnected";

    static final String[] TRIGGER_KEYS = {
            TRIGGER_STARTUP, TRIGGER_WIFI_CONNECTED, TRIGGER_WIFI_DISCONNECTED
    };

    static final String[] TRIGGER_LABELS = {
            "软件启动时", "连接 WiFi 时", "断开 WiFi 时"
    };

    static final String MODE_P2P = "p2p";
    static final String MODE_BROADCAST = "broadcast";
    static final String MODE_ZONE = "zone";
    static final String MODE_SOURCE = "source";

    static final String[] MODE_KEYS = {MODE_P2P, MODE_BROADCAST, MODE_ZONE, MODE_SOURCE};
    static final String[] MODE_LABELS = {"点对点", "广播", "域", "音源"};

    static final String OP_LISTEN_ON = "p2p_listen_on";
    static final String OP_LISTEN_OFF = "p2p_listen_off";
    static final String OP_SEND_ON = "p2p_send_on";
    static final String OP_SEND_OFF = "p2p_send_off";
    static final String OP_SMART_ON = "p2p_smart_on";
    static final String OP_SMART_OFF = "p2p_smart_off";
    static final String OP_BROADCAST_ON = "broadcast_on";
    static final String OP_BROADCAST_OFF = "broadcast_off";
    static final String OP_LISTEN_CAST_ON = "listen_broadcast_on";
    static final String OP_LISTEN_CAST_OFF = "listen_broadcast_off";
    static final String OP_ZONE_ON = "zone_on";
    static final String OP_ZONE_OFF = "zone_off";
    static final String OP_ZONE_SERVER_ON = "zone_server_on";
    static final String OP_ZONE_SERVER_OFF = "zone_server_off";
    static final String OP_ZONE_OUTPUT_ON = "zone_output_on";
    static final String OP_ZONE_OUTPUT_OFF = "zone_output_off";
    // ★ 2.92（PC 2.54.33）：手机不直接加入私域，改为请求目标电脑的自动化发私域邀请。
    static final String OP_ZONE_REQUEST_JOIN = "zone_request_join";
    static final String OP_SOURCE_PLAYBACK = "source_playback";
    static final String OP_SOURCE_MIC = "source_mic";

    private static final String[][] P2P_OPS = {
            {OP_LISTEN_ON, "打开 · 听它"},
            {OP_LISTEN_OFF, "关闭 · 听它"},
            {OP_SEND_ON, "打开 · 送给它"},
            {OP_SEND_OFF, "关闭 · 送给它"},
            {OP_SMART_ON, "打开 · 智连"},
            {OP_SMART_OFF, "关闭 · 智连"},
    };
    private static final String[][] BROADCAST_OPS = {
            {OP_BROADCAST_ON, "打开广播"},
            {OP_BROADCAST_OFF, "关闭广播"},
            {OP_LISTEN_CAST_ON, "打开 · 听广播"},
            {OP_LISTEN_CAST_OFF, "关闭 · 听广播"},
    };
    private static final String[][] ZONE_OPS = {
            {OP_ZONE_ON, "打开域（公域）"},
            {OP_ZONE_OFF, "关闭域"},
            {OP_ZONE_SERVER_ON, "开启本机私域（服务端）"},
            {OP_ZONE_SERVER_OFF, "关闭本机私域（服务端）"},
            {OP_ZONE_OUTPUT_ON, "本机出声"},
            {OP_ZONE_OUTPUT_OFF, "切回激活（静音）"},
            {OP_ZONE_REQUEST_JOIN, "请求电脑邀请加入私域"},
    };
    private static final String[][] SOURCE_OPS = {
            {OP_SOURCE_PLAYBACK, "音源切到本机声音"},
            {OP_SOURCE_MIC, "音源切到麦克风"},
    };

    static final class Step {
        String mode = "";
        String op = "";
        String device = "";
        String deviceName = "";
    }

    static final class Rule {
        String id = "";
        String name = "";
        boolean enabled = true;
        String trigger = TRIGGER_STARTUP;
        String wifiSsid = "";
        final List<Step> steps = new ArrayList<Step>();

        String summary() {
            return Automation.describeRule(this);
        }
    }

    private Automation() {
    }

    static String newId() {
        return UUID.randomUUID().toString().replace("-", "").substring(0, 8);
    }

    static String triggerLabel(String key) {
        for (int i = 0; i < TRIGGER_KEYS.length; i++) {
            if (TRIGGER_KEYS[i].equals(key)) {
                return TRIGGER_LABELS[i];
            }
        }
        return key == null ? "" : key;
    }

    static String modeLabel(String key) {
        for (int i = 0; i < MODE_KEYS.length; i++) {
            if (MODE_KEYS[i].equals(key)) {
                return MODE_LABELS[i];
            }
        }
        return key == null ? "" : key;
    }

    static String[][] opsFor(String mode) {
        if (MODE_P2P.equals(mode)) {
            return P2P_OPS;
        }
        if (MODE_BROADCAST.equals(mode)) {
            return BROADCAST_OPS;
        }
        if (MODE_ZONE.equals(mode)) {
            return ZONE_OPS;
        }
        if (MODE_SOURCE.equals(mode)) {
            return SOURCE_OPS;
        }
        return new String[0][];
    }

    static String modeOfOp(String op) {
        for (String mode : MODE_KEYS) {
            for (String[] pair : opsFor(mode)) {
                if (pair[0].equals(op)) {
                    return mode;
                }
            }
        }
        return "";
    }

    static String opLabel(String op) {
        for (String mode : MODE_KEYS) {
            for (String[] pair : opsFor(mode)) {
                if (pair[0].equals(op)) {
                    return pair[1];
                }
            }
        }
        return op == null ? "" : op;
    }

    static boolean needsDevice(String op) {
        return MODE_P2P.equals(modeOfOp(op)) || OP_ZONE_REQUEST_JOIN.equals(op);
    }

    static String describeStep(Step step) {
        if (step == null) {
            return "";
        }
        String base = opLabel(step.op);
        if (needsDevice(step.op)) {
            String d = (step.deviceName == null ? "" : step.deviceName).trim();
            if (d.isEmpty()) {
                d = (step.device == null ? "" : step.device).trim();
            }
            return base + " → " + (d.isEmpty() ? "?" : d);
        }
        return base;
    }

    static String describeRule(Rule rule) {
        if (rule == null) {
            return "";
        }
        String trig = triggerLabel(rule.trigger);
        if ((TRIGGER_WIFI_CONNECTED.equals(rule.trigger) || TRIGGER_WIFI_DISCONNECTED.equals(rule.trigger))
                && rule.wifiSsid != null && !rule.wifiSsid.trim().isEmpty()) {
            trig += "「" + rule.wifiSsid.trim() + "」";
        }
        StringBuilder sb = new StringBuilder(trig).append("：");
        boolean first = true;
        for (Step s : rule.steps) {
            if (!first) {
                sb.append(" → ");
            }
            first = false;
            sb.append(describeStep(s));
        }
        if (rule.name != null && !rule.name.trim().isEmpty()) {
            sb.append("（").append(rule.name.trim()).append("）");
        }
        return sb.toString();
    }

    static List<Rule> load(Context ctx) {
        List<Rule> out = new ArrayList<Rule>();
        if (ctx == null) {
            return out;
        }
        try {
            SharedPreferences sp = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
            String raw = sp.getString(KEY_RULES, "[]");
            JSONArray arr = new JSONArray(raw == null || raw.trim().isEmpty() ? "[]" : raw);
            for (int i = 0; i < arr.length(); i++) {
                JSONObject o = arr.optJSONObject(i);
                Rule r = parseRule(o);
                if (r != null) {
                    out.add(r);
                }
            }
        } catch (Throwable ignored) {
        }
        return out;
    }

    static void save(Context ctx, List<Rule> rules) {
        if (ctx == null) {
            return;
        }
        JSONArray arr = new JSONArray();
        if (rules != null) {
            for (Rule r : rules) {
                JSONObject o = toJson(r);
                if (o != null) {
                    arr.put(o);
                }
            }
        }
        try {
            ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                    .edit().putString(KEY_RULES, arr.toString()).apply();
        } catch (Throwable ignored) {
        }
    }

    static Rule parseRule(JSONObject o) {
        if (o == null) {
            return null;
        }
        Rule r = new Rule();
        r.id = o.optString("id", "").trim();
        if (r.id.isEmpty()) {
            r.id = newId();
        }
        r.name = o.optString("name", "").trim();
        r.enabled = o.optBoolean("enabled", true);
        String trig = o.optString("trigger", TRIGGER_STARTUP).trim().toLowerCase();
        r.trigger = normalizeTrigger(trig);
        r.wifiSsid = o.optString("wifi_ssid", o.optString("ssid", "")).trim();
        JSONArray arr = o.optJSONArray("steps");
        if (arr != null) {
            for (int i = 0; i < arr.length() && r.steps.size() < 16; i++) {
                Step s = parseStep(arr.optJSONObject(i));
                if (s != null) {
                    r.steps.add(s);
                }
            }
        }
        if (r.steps.isEmpty()) {
            return null;
        }
        return r;
    }

    static Step parseStep(JSONObject o) {
        if (o == null) {
            return null;
        }
        Step s = new Step();
        s.op = o.optString("op", "").trim().toLowerCase();
        s.mode = modeOfOp(s.op);
        if (s.mode.isEmpty()) {
            return null;
        }
        s.device = o.optString("device", "").trim();
        s.deviceName = o.optString("device_name", o.optString("deviceName", "")).trim();
        if (s.deviceName.isEmpty()) {
            s.deviceName = s.device;
        }
        if (needsDevice(s.op) && s.device.isEmpty() && s.deviceName.isEmpty()) {
            return null;
        }
        return s;
    }

    static JSONObject toJson(Rule r) {
        if (r == null || r.steps.isEmpty()) {
            return null;
        }
        try {
            JSONObject o = new JSONObject();
            o.put("id", r.id == null || r.id.isEmpty() ? newId() : r.id);
            o.put("name", r.name == null ? "" : r.name.trim());
            o.put("enabled", r.enabled);
            o.put("trigger", normalizeTrigger(r.trigger));
            o.put("wifi_ssid", r.wifiSsid == null ? "" : r.wifiSsid.trim());
            JSONArray arr = new JSONArray();
            for (Step s : r.steps) {
                if (s == null || modeOfOp(s.op).isEmpty()) {
                    continue;
                }
                JSONObject so = new JSONObject();
                so.put("mode", modeOfOp(s.op));
                so.put("op", s.op);
                so.put("device", s.device == null ? "" : s.device);
                so.put("device_name", s.deviceName == null ? "" : s.deviceName);
                arr.put(so);
            }
            if (arr.length() == 0) {
                return null;
            }
            o.put("steps", arr);
            return o;
        } catch (Throwable t) {
            return null;
        }
    }

    /** ★ 2.54.17：解析电脑端复制/发来的自动化分享文本（支持单条 rule / rules 数组 / 裸规则）。 */
    static List<Rule> parseShareText(String text) {
        List<Rule> out = new ArrayList<Rule>();
        if (text == null) {
            return out;
        }
        String raw = text.trim();
        int start = raw.indexOf('{');
        int end = raw.lastIndexOf('}');
        if (start < 0 || end <= start) {
            return out;
        }
        raw = raw.substring(start, end + 1);
        try {
            JSONObject root = new JSONObject(raw);
            JSONArray arr = root.optJSONArray("rules");
            if (arr == null) {
                JSONObject one = root.optJSONObject("rule");
                if (one == null && root.optJSONArray("steps") != null) {
                    one = root;
                }
                if (one != null) {
                    Rule r = parseRule(one);
                    if (r != null) {
                        out.add(r);
                    }
                }
                return out;
            }
            for (int i = 0; i < arr.length(); i++) {
                Rule r = parseRule(arr.optJSONObject(i));
                if (r != null) {
                    out.add(r);
                }
            }
        } catch (Throwable ignored) {
        }
        return out;
    }

    /** 合并导入的规则：同 id 覆盖，否则追加（达到上限时不再静默删旧规则）；返回实际写入条数。 */
    static int mergeRules(List<Rule> existing, List<Rule> incoming) {
        if (existing == null || incoming == null || incoming.isEmpty()) {
            return 0;
        }
        int changed = 0;
        for (Rule r : incoming) {
            if (r == null) {
                continue;
            }
            boolean replaced = false;
            for (int i = 0; i < existing.size(); i++) {
                Rule old = existing.get(i);
                if (old != null && r.id != null && r.id.equals(old.id)) {
                    existing.set(i, r);
                    replaced = true;
                    break;
                }
            }
            if (!replaced) {
                if (existing.size() >= 32) {
                    continue;   // ★ 2.94：上限时明确不导入，不再静默删最旧规则
                }
                existing.add(r);
            }
            changed++;
        }
        return changed;
    }

    static String normalizeTrigger(String raw) {
        String t = raw == null ? "" : raw.trim().toLowerCase();
        if (TRIGGER_WIFI_CONNECTED.equals(t) || "wifi_on".equals(t) || "wifi_connect".equals(t)) {
            return TRIGGER_WIFI_CONNECTED;
        }
        if (TRIGGER_WIFI_DISCONNECTED.equals(t) || "wifi_off".equals(t) || "wifi_disconnect".equals(t)) {
            return TRIGGER_WIFI_DISCONNECTED;
        }
        return TRIGGER_STARTUP;
    }
}
