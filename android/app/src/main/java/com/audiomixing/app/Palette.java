package com.audiomixing.app;

import android.content.Context;
import android.content.SharedPreferences;

/**
 * ★ 2026-12-14：主题色板（亮/暗 × 绿/蓝/紫/橙 = 8 套），和电脑面板/手机网页的 kit.js 同一套取值。
 *
 * <p>为什么颜色要在代码里算，而不是 res/values/themes.xml：
 * 这个 App 的界面是纯代码搭的（零依赖、没有 appcompat），颜色全是 int 常量。
 * 把常量换成"启动时按设置算一次"，整套界面就跟着变了 —— 不需要给每个控件写主题覆盖。
 *
 * <p>第一次跟随系统亮暗；用户手动选过就记住。强调色默认蓝色（老用户看到的还是原来那套）。
 */
public final class Palette {

    private static final String SP = "am-prefs";
    private static final String K_MODE = "am-mode";
    private static final String K_ACCENT = "am-accent";

    public static String mode = "auto";      // auto / light / dark
    public static String accent = "blue";    // green / blue / purple / orange
    public static boolean light;             // 这一轮实际用的是不是亮色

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
        mode = sp.getString(K_MODE, "auto");
        if (!"light".equals(mode) && !"dark".equals(mode)) {
            mode = "auto";
        }
        accent = sp.getString(K_ACCENT, "blue");
        if (!"green".equals(accent) && !"purple".equals(accent) && !"orange".equals(accent)) {
            accent = "blue";
        }
        apply(c);
    }

    public static void setMode(Context c, String value) {
        mode = ("light".equals(value) || "dark".equals(value)) ? value : "auto";
        c.getSharedPreferences(SP, Context.MODE_PRIVATE).edit().putString(K_MODE, mode).apply();
        apply(c);
    }

    public static void setAccent(Context c, String value) {
        accent = ("green".equals(value) || "purple".equals(value) || "orange".equals(value))
                ? value : "blue";
        c.getSharedPreferences(SP, Context.MODE_PRIVATE).edit().putString(K_ACCENT, accent).apply();
        apply(c);
    }

    private static void apply(Context c) {
        light = "light".equals(mode) || ("auto".equals(mode) && !Loc.systemNight(c));
        if (light) {
            BG = 0xFFF2F6FC;
            FG = 0xFF0F1A2B;
            DIM = 0xFF5A6B80;
            OK = 0xFF059669;
            WARN = 0xFFB45309;
            ERR = 0xFFDC2626;
            ON_TEXT = 0xFFFFFFFF;
            CARD_BG = 0x0A0F172A;
            LINE = 0x1F0F172A;
            TRACK = 0x140F172A;
            INPUT_BG = 0x0F0F172A;
            PILL_BG = 0x0A0F172A;
            RIPPLE = 0x1F000000;
            GLOW1 = 0xFFDBEAFE;
            GLOW2 = 0xFFEDE9FE;
            if ("green".equals(accent)) {
                ACC = 0xFF059669;
                ACC2 = 0xFF0D9488;
            } else if ("purple".equals(accent)) {
                ACC = 0xFF7C3AED;
                ACC2 = 0xFFA21CAF;
            } else if ("orange".equals(accent)) {
                ACC = 0xFFEA580C;
                ACC2 = 0xFFD97706;
            } else {
                ACC = 0xFF0284C7;
                ACC2 = 0xFF4F46E5;
            }
        } else {
            BG = 0xFF070B12;
            FG = 0xFFEAF1FB;
            DIM = 0xFF8EA0B8;
            OK = 0xFF34D399;
            WARN = 0xFFFBBF24;
            ERR = 0xFFF87171;
            ON_TEXT = 0xFF04121F;
            CARD_BG = 0x0BFFFFFF;
            LINE = 0x17FFFFFF;
            TRACK = 0x1AFFFFFF;
            INPUT_BG = 0x12FFFFFF;
            PILL_BG = 0x0AFFFFFF;
            RIPPLE = 0x33FFFFFF;
            if ("green".equals(accent)) {
                ACC = 0xFF34D399;
                ACC2 = 0xFF10B981;
                GLOW1 = 0xFF123A2C;
                GLOW2 = 0xFF1B2440;
            } else if ("purple".equals(accent)) {
                ACC = 0xFFA78BFA;
                ACC2 = 0xFF7C3AED;
                GLOW1 = 0xFF2A1B52;
                GLOW2 = 0xFF3B1F4A;
            } else if ("orange".equals(accent)) {
                ACC = 0xFFFB923C;
                ACC2 = 0xFFF59E0B;
                GLOW1 = 0xFF3A2412;
                GLOW2 = 0xFF3A1B2A;
            } else {
                ACC = 0xFF38BDF8;
                ACC2 = 0xFF6366F1;
                GLOW1 = 0xFF14324D;
                GLOW2 = 0xFF2A1B52;
            }
        }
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
