package com.audiomixing.app;

import android.content.Context;
import android.content.SharedPreferences;

/**
 * ★ 2026-12-14：主题色板（亮/暗 × 绿/蓝/紫/橙 = 8 套），和电脑面板/手机网页的 kit.js 同一套取值。
 *
 * <p>★ 2.52.18（用户）：「手机不是自定义，是连接了电脑之后直接跟随电脑」——
 * 手机不再自己选外观/主题色：电脑面板把当前主题（亮暗 + 预设色或自定义两色 + 渐变开关）
 * 写进信标，手机收到后由 {@link #applyFromPc} 直接套用同一套颜色，含自定义色与渐变。
 * 还没连过电脑时沿用默认（亮暗跟随系统 + 蓝色）。旧的手动选择方法保留只为兼容旧调用。
 *
 * <p>为什么颜色要在代码里算，而不是 res/values/themes.xml：
 * 这个 App 的界面是纯代码搭的（零依赖、没有 appcompat），颜色全是 int 常量。
 * 把常量换成"启动时按设置算一次"，整套界面就跟着变了 —— 不需要给每个控件写主题覆盖。
 */
public final class Palette {

    private static final String SP = "am-prefs";
    private static final String K_MODE = "am-mode";
    private static final String K_ACCENT = "am-accent";
    private static final String K_BASE = "am-base";
    private static final String K_CUSTOM = "am-theme-custom";
    private static final String K_C1 = "am-theme-c1";
    private static final String K_C2 = "am-theme-c2";
    private static final String K_GRAD = "am-theme-gradient";
    private static final String K_EXTERNAL = "am-theme-from-pc";
    private static final String K_FLOW = "am-theme-flow";
    private static final String K_FLOW_SPEED = "am-theme-flow-speed";
    private static final String K_FLOW_C1 = "am-theme-flow-c1";
    private static final String K_FLOW_C2 = "am-theme-flow-c2";

    public static String mode = "auto";      // auto / light / dark（来自电脑时永远是 light/dark）
    public static String accent = "blue";    // green / blue / purple / orange
    /** 中性底色用哪套预设（自定义色时仍决定背景/文字等底色）。 */
    public static String base = "blue";
    public static boolean custom;            // 电脑用了自定义主题色
    public static String c1 = "";            // 自定义主色 "#rrggbb"
    public static String c2 = "";            // 自定义渐变副色 "#rrggbb"
    public static boolean gradient = true;   // 是否使用渐变（两色）
    /** ★ 2.59：流动灯效（随电脑主题同步；手机以前完全没有这一层）。 */
    public static boolean flow = true;
    public static int flowSpeed = 8;         // 2~20 秒走完一轮
    public static String flowC1 = "";
    public static String flowC2 = "";
    public static boolean external;          // 当前主题来自电脑
    public static boolean light;             // 这一轮实际用的是不是亮色
    /**
     * 每次主题变化 +1：界面层据此 recreate 一次，把新颜色铺到所有控件上。
     * ★ 2.72：volatile —— 引擎的周期主题跟随可能从后台线程调用 applyFromPc，
     * 界面线程必须立刻看见新 revision（否则按键颜色会停在旧主题）。
     */
    public static volatile int revision = 0;

    public static int BG;
    public static int FG;
    public static int DIM;
    public static int ACC;
    public static int ACC2;
    public static int OK;
    public static int WARN;
    public static int ERR;
    public static int ON_TEXT;
    public static int CARD_BG;
    public static int LINE;
    public static int TRACK;
    public static int INPUT_BG;
    public static int PILL_BG;
    public static int RIPPLE;
    public static int GLOW1;
    public static int GLOW2;

    private Palette() {
    }

    public static void load(Context c) {
        SharedPreferences sp = c.getSharedPreferences(SP, Context.MODE_PRIVATE);
        external = sp.getBoolean(K_EXTERNAL, false);
        if (external) {
            mode = normalizeMode(sp.getString(K_MODE, "dark"), "dark");
            base = normalizeAccent(sp.getString(K_BASE, "blue"));
            accent = base;
            custom = sp.getBoolean(K_CUSTOM, false);
            c1 = normHex(sp.getString(K_C1, ""));
            c2 = normHex(sp.getString(K_C2, ""));
            gradient = sp.getBoolean(K_GRAD, true);
            flow = sp.getBoolean(K_FLOW, true);
            flowSpeed = Math.max(2, Math.min(20, sp.getInt(K_FLOW_SPEED, 8)));
            flowC1 = normHex(sp.getString(K_FLOW_C1, ""));
            flowC2 = normHex(sp.getString(K_FLOW_C2, ""));
            if (!custom || c1.isEmpty()) {
                custom = false;
                c1 = "";
                c2 = "";
            } else {
                if (c2.isEmpty()) c2 = c1;
                if (!gradient) c2 = c1;
            }
        } else {
            // 还没连过电脑：默认跟随系统 + 蓝（手机不再自己选主题）。
            mode = "auto";
            String saved = sp.getString(K_ACCENT, "blue");
            accent = base = normalizeAccent(saved);
            custom = false;
            c1 = "";
            c2 = "";
            gradient = true;
            flow = true;
            flowSpeed = 8;
            flowC1 = "";
            flowC2 = "";
        }
        apply(c);
        sanitizeFlowForAppliedTheme(c);
    }

    /** ★ 2.73：残留的「旧预设灯效色」清空（空 = 跟随当前主题强调色）。 */
    private static String presetAccent1(boolean isLight, String key) {
        if ("green".equals(key)) return isLight ? "#059669" : "#34d399";
        if ("purple".equals(key)) return isLight ? "#7c3aed" : "#a78bfa";
        if ("orange".equals(key)) return isLight ? "#ea580c" : "#fb923c";
        return isLight ? "#0284c7" : "#38bdf8";
    }

    private static String presetAccent2(boolean isLight, String key) {
        if ("green".equals(key)) return isLight ? "#0d9488" : "#10b981";
        if ("purple".equals(key)) return isLight ? "#a21caf" : "#7c3aed";
        if ("orange".equals(key)) return isLight ? "#d97706" : "#f59e0b";
        return isLight ? "#4f46e5" : "#6366f1";
    }

    private static boolean isPresetFlowPair(int a, int b) {
        for (boolean l : new boolean[]{false, true}) {
            for (String k : new String[]{"green", "blue", "purple", "orange"}) {
                if (rgb(presetAccent1(l, k)) == a && rgb(presetAccent2(l, k)) == b) {
                    return true;
                }
            }
        }
        return false;
    }

    private static void sanitizeFlowForAppliedTheme(Context c) {
        if (flowC1.isEmpty() || flowC2.isEmpty()) {
            return;
        }
        int f1 = rgb(flowC1);
        int f2 = rgb(flowC2);
        if (!isPresetFlowPair(f1, f2) || (f1 == ACC && f2 == ACC2)) {
            return;
        }
        flowC1 = "";
        flowC2 = "";
        try {
            c.getSharedPreferences(SP, Context.MODE_PRIVATE).edit()
                    .remove(K_FLOW_C1).remove(K_FLOW_C2).apply();
        } catch (Throwable ignored) {
        }
    }

    public static void setMode(Context c, String value) {
        mode = ("light".equals(value) || "dark".equals(value)) ? value : "auto";
        c.getSharedPreferences(SP, Context.MODE_PRIVATE).edit().putString(K_MODE, mode).apply();
        apply(c);
    }

    public static void setAccent(Context c, String value) {
        accent = base = normalizeAccent(value);
        c.getSharedPreferences(SP, Context.MODE_PRIVATE).edit().putString(K_ACCENT, accent).apply();
        apply(c);
    }

    /**
     * ★ 2.52.18：套用电脑面板的主题（连接电脑后直接跟随）。
     * 返回 true 表示颜色真的变了（调用方据此 recreate 界面）。
     */
    public static boolean applyFromPc(Context c, String appearance, String baseName,
                                      boolean isCustom, String color1, String color2, boolean grad) {
        return applyFromPc(c, appearance, baseName, isCustom, color1, color2, grad,
                true, 8, "", "");
    }

    public static synchronized boolean applyFromPc(Context c, String appearance, String baseName,
                                      boolean isCustom, String color1, String color2, boolean grad,
                                      boolean flowOn, int speed, String fc1, String fc2) {
        String m = normalizeMode(appearance, "");
        if (m.isEmpty()) {
            return false;
        }
        String b = normalizeAccent(baseName);
        String h1 = normHex(color1);
        String h2 = normHex(color2);
        boolean cust = isCustom && !h1.isEmpty();
        if (cust) {
            if (h2.isEmpty()) h2 = h1;
            if (!grad) h2 = h1;
        } else {
            h1 = "";
            h2 = "";
        }
        boolean fl = flowOn;
        int sp = Math.max(2, Math.min(20, speed <= 0 ? 8 : speed));
        String f1 = normHex(fc1);
        String f2 = normHex(fc2);
        if (!f1.isEmpty() && !f2.isEmpty()) {
            boolean isLight = "light".equals(m);
            int cur1;
            int cur2;
            if (cust) {
                cur1 = rgb(h1);
                cur2 = rgb(h2);
            } else {
                cur1 = rgb(presetAccent1(isLight, b));
                cur2 = rgb(presetAccent2(isLight, b));
            }
            int fi1 = rgb(f1);
            int fi2 = rgb(f2);
            if (isPresetFlowPair(fi1, fi2) && (fi1 != cur1 || fi2 != cur2)) {
                f1 = "";
                f2 = "";
            }
        }
        boolean same = external && m.equals(mode) && b.equals(base) && cust == custom
                && h1.equals(c1) && h2.equals(c2) && grad == gradient
                && fl == flow && sp == flowSpeed && f1.equals(flowC1) && f2.equals(flowC2);
        if (same) {
            return false;
        }
        mode = m;
        base = b;
        accent = b;
        custom = cust;
        c1 = h1;
        c2 = h2;
        gradient = grad || !cust;
        flow = fl;
        flowSpeed = sp;
        flowC1 = f1;
        flowC2 = f2;
        external = true;
        apply(c);
        revision++;
        try {
            c.getSharedPreferences(SP, Context.MODE_PRIVATE).edit()
                    .putBoolean(K_EXTERNAL, true)
                    .putString(K_MODE, mode)
                    .putString(K_ACCENT, accent)
                    .putString(K_BASE, base)
                    .putBoolean(K_CUSTOM, custom)
                    .putString(K_C1, c1)
                    .putString(K_C2, c2)
                    .putBoolean(K_GRAD, gradient)
                    .putBoolean(K_FLOW, flow)
                    .putInt(K_FLOW_SPEED, flowSpeed)
                    .putString(K_FLOW_C1, flowC1)
                    .putString(K_FLOW_C2, flowC2)
                    .apply();
        } catch (Throwable ignored) {
        }
        return true;
    }

    /** 设置页里那行只读说明：手机不自己选主题，连上电脑就跟随。 */
    public static String followText() {
        if (!external) {
            return "连接电脑后自动跟随电脑主题（手机不需单独设置）";
        }
        String modeText = light ? "亮色" : "暗色";
        String colorText;
        if (custom) {
            colorText = "自定义 " + c1 + (gradient && !c1.equals(c2) ? " → " + c2 : "");
        } else if ("green".equals(base)) {
            colorText = "绿";
        } else if ("purple".equals(base)) {
            colorText = "紫";
        } else if ("orange".equals(base)) {
            colorText = "橙";
        } else {
            colorText = "蓝";
        }
        return "跟随电脑主题 · " + modeText + " · " + colorText + " · 流动灯效" + (flow ? "开" : "关");
    }

    private static String normalizeMode(String value, String fallback) {
        return ("light".equals(value) || "dark".equals(value)) ? value : fallback;
    }

    private static String normalizeAccent(String value) {
        return ("green".equals(value) || "purple".equals(value) || "orange".equals(value))
                ? value : "blue";
    }

    private static String normHex(String value) {
        String s = value == null ? "" : value.trim().toLowerCase();
        if (s.length() != 7 || s.charAt(0) != '#') {
            return "";
        }
        for (int i = 1; i < 7; i++) {
            char ch = s.charAt(i);
            boolean hex = (ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f');
            if (!hex) {
                return "";
            }
        }
        return s;
    }

    private static int rgb(String hex) {
        String h = normHex(hex);
        if (h.isEmpty()) {
            h = "#38bdf8";
        }
        int r = Integer.parseInt(h.substring(1, 3), 16);
        int g = Integer.parseInt(h.substring(3, 5), 16);
        int b = Integer.parseInt(h.substring(5, 7), 16);
        return 0xFF000000 | (r << 16) | (g << 8) | b;
    }

    private static int mixHex(int a, int b, double t) {
        int r = (int) Math.round(((a >> 16) & 255) + (((b >> 16) & 255) - ((a >> 16) & 255)) * t);
        int g = (int) Math.round(((a >> 8) & 255) + (((b >> 8) & 255) - ((a >> 8) & 255)) * t);
        int bl = (int) Math.round((a & 255) + ((b & 255) - (a & 255)) * t);
        r = Math.max(0, Math.min(255, r));
        g = Math.max(0, Math.min(255, g));
        bl = Math.max(0, Math.min(255, bl));
        return 0xFF000000 | (r << 16) | (g << 8) | bl;
    }

    private static double luminance(int color) {
        double[] f = new double[3];
        int[] parts = {(color >> 16) & 255, (color >> 8) & 255, color & 255};
        for (int i = 0; i < 3; i++) {
            double v = parts[i] / 255.0;
            f[i] = v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
        }
        return 0.2126 * f[0] + 0.7152 * f[1] + 0.0722 * f[2];
    }

    private static void apply(Context c) {
        light = "light".equals(mode) || ("auto".equals(mode) && !Loc.systemNight(c));
        String key = normalizeAccent(base);
        if (light) {
            if ("green".equals(key)) {
                BG = 0xFFF1FAF5;
                FG = 0xFF0B1F17;
                DIM = 0xFF547A68;
                ACC = 0xFF059669;
                ACC2 = 0xFF0D9488;
                ON_TEXT = 0xFFFFFFFF;
                GLOW1 = 0xFFC7F0DA;
                GLOW2 = 0xFFD9F2E6;
            } else if ("purple".equals(key)) {
                BG = 0xFFF7F4FF;
                FG = 0xFF1C1033;
                DIM = 0xFF6B5B85;
                ACC = 0xFF7C3AED;
                ACC2 = 0xFFA21CAF;
                ON_TEXT = 0xFFFFFFFF;
                GLOW1 = 0xFFE9D8FF;
                GLOW2 = 0xFFF3D9F8;
            } else if ("orange".equals(key)) {
                BG = 0xFFFDF6F0;
                FG = 0xFF2A1508;
                DIM = 0xFF7D604C;
                ACC = 0xFFEA580C;
                ACC2 = 0xFFD97706;
                ON_TEXT = 0xFFFFFFFF;
                GLOW1 = 0xFFFDE3C8;
                GLOW2 = 0xFFFBE0DC;
            } else {
                BG = 0xFFF2F6FC;
                FG = 0xFF0F1A2B;
                DIM = 0xFF5A6B80;
                ACC = 0xFF0284C7;
                ACC2 = 0xFF4F46E5;
                ON_TEXT = 0xFFFFFFFF;
                GLOW1 = 0xFFDBEAFE;
                GLOW2 = 0xFFEDE9FE;
            }
            OK = 0xFF059669;
            WARN = 0xFFB45309;
            ERR = 0xFFDC2626;
            CARD_BG = 0x0A0F172A;
            LINE = 0x1F0F172A;
            TRACK = 0x140F172A;
            INPUT_BG = 0x0F0F172A;
            PILL_BG = 0x0A0F172A;
            RIPPLE = 0x1F000000;
        } else {
            if ("green".equals(key)) {
                BG = 0xFF06100C;
                FG = 0xFFEAFBF3;
                DIM = 0xFF8FB8A5;
                ACC = 0xFF34D399;
                ACC2 = 0xFF10B981;
                ON_TEXT = 0xFF04120C;
                GLOW1 = 0xFF123A2C;
                GLOW2 = 0xFF1B2440;
            } else if ("purple".equals(key)) {
                BG = 0xFF0B0814;
                FG = 0xFFF2ECFF;
                DIM = 0xFFA99EC4;
                ACC = 0xFFA78BFA;
                ACC2 = 0xFF7C3AED;
                ON_TEXT = 0xFF12081F;
                GLOW1 = 0xFF2A1B52;
                GLOW2 = 0xFF3B1F4A;
            } else if ("orange".equals(key)) {
                BG = 0xFF100A06;
                FG = 0xFFFFF1E6;
                DIM = 0xFFC0A48F;
                ACC = 0xFFFB923C;
                ACC2 = 0xFFF59E0B;
                ON_TEXT = 0xFF1A0D04;
                GLOW1 = 0xFF3A2412;
                GLOW2 = 0xFF3A1B2A;
            } else {
                BG = 0xFF070B12;
                FG = 0xFFEAF1FB;
                DIM = 0xFF8EA0B8;
                ACC = 0xFF38BDF8;
                ACC2 = 0xFF6366F1;
                ON_TEXT = 0xFF04121F;
                GLOW1 = 0xFF14324D;
                GLOW2 = 0xFF2A1B52;
            }
            OK = 0xFF34D399;
            WARN = 0xFFFBBF24;
            ERR = 0xFFF87171;
            CARD_BG = 0x0BFFFFFF;
            LINE = 0x17FFFFFF;
            TRACK = 0x1AFFFFFF;
            INPUT_BG = 0x12FFFFFF;
            PILL_BG = 0x0AFFFFFF;
            RIPPLE = 0x33FFFFFF;
        }
        if (custom && !normHex(c1).isEmpty()) {
            int a1 = rgb(c1);
            int a2 = rgb(c2.isEmpty() ? c1 : c2);
            if (!gradient) {
                a2 = a1;
            }
            ACC = a1;
            ACC2 = a2;
            ON_TEXT = luminance(a1) > 0.6 ? 0xFF07101A : 0xFFFFFFFF;
            GLOW1 = mixHex(a1, BG, 0.82);
            GLOW2 = mixHex(a2, BG, 0.82);
        }
    }

    /** ★ 2.59：流动灯效三色与周期（跟电脑主题的 flow/flow_speed/flow_c1/flow_c2 对齐）。 */
    public static int flowColor1() {
        return flowC1.isEmpty() ? ACC : rgb(flowC1);
    }

    public static int flowColor2() {
        return flowC2.isEmpty() ? ACC2 : rgb(flowC2);
    }

    public static int flowColor3() {
        return mixHex(flowColor1(), flowColor2(), 0.5);
    }

    public static long flowPeriodMs() {
        return Math.max(2, Math.min(20, flowSpeed)) * 1000L;
    }

    public static int withAlpha(int color, int alpha) {
        return (color & 0x00FFFFFF) | (Math.max(0, Math.min(255, alpha)) << 24);
    }

    /** 设置/诊断弹窗的底：比页面底色稍不透明一点。 */
    public static int dialogBg() {
        return (BG & 0x00FFFFFF) | 0xF5000000;
    }

    /** 渐变第二端要透明同色：只留 RGB，alpha 归零。 */
    public static int fade(int color) {
        return color & 0x00FFFFFF;
    }
}
