package com.audiomixing.app;

import android.app.KeyguardManager;
import android.content.Context;
import android.content.SharedPreferences;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.PixelFormat;
import android.graphics.RectF;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import android.provider.Settings;
import android.util.DisplayMetrics;
import android.util.Log;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowManager;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * ★ 2.102：后台链路小浮窗（可选）。
 *
 * <p>用户要求：只在 App 进入后台且有活动链路时显示；点对点每个活动设备一个
 * 小球+外圈，域每个成员一个，只听显示广播源，广播发送只显示“无反馈”灰球；
 * 未测到/无反馈用空心灰；状态 2 秒去抖；默认点击完全穿透（FLAG_NOT_TOUCHABLE），
 * 不抢焦点、不挡其他应用操作；不透明度 30%~100%；
 * 设置页手动开关（默认关闭），需要系统“显示在其他应用上层”特殊权限，启动绝不自动请求。
 *
 * <p>★ 2.106：手机位置可调 + 横竖两种排列（不贴边隐藏）。
 * <ul>
 *   <li>默认仍点击穿透；设置页可临时开启“允许拖动浮窗位置”，此时去掉
 *       FLAG_NOT_TOUCHABLE，可拖到任意位置，靠近左/右/上/下四边自动吸附；</li>
 *   <li>位置/吸附边存入 SharedPreferences，下次显示沿用；</li>
 *   <li>布局支持竖排/横排两种（设置页切换），贴边时也保持完整显示，不隐藏成边条；</li>
 *   <li>仍然只有“权限已允许 + 开关已开启 + 后台且未锁屏 + 有活动链路”才显示，
 *       回前台/锁屏/无活动链路自动隐藏。</li>
 * </ul>
 */
final class LinkOverlay {
    private static final String TAG = "AudioMixing";
    private static final String PREFS = "am_overlay";
    private static final String KEY_ENABLED = "enabled";
    private static final String KEY_OPACITY = "opacity";
    private static final String KEY_INTERACTIVE = "interactive";
    private static final String KEY_HORIZONTAL = "horizontal";
    private static final String KEY_DOCK = "dock";
    private static final String KEY_X = "x";
    private static final String KEY_Y = "y";
    static final int MIN_OPACITY = 30;
    static final int MAX_OPACITY = 100;
    private static final int DEFAULT_OPACITY = 80;
    private static final long TICK_MS = 1000L;
    /** 贴边圆点边条被触摸/悬停后，完整浮窗弹出的停留时长。 */
    private static final long EXPAND_MS = 3500L;
    private static final int MAX_SLOTS = 6;

    private static final int C_GRAY = 0;
    private static final int C_GREEN = 1;
    private static final int C_YELLOW = 2;
    private static final int C_RED = 3;

    private static Handler mainHandler;
    private static Context appCtx;
    private static boolean serviceRunning;
    private static WindowManager windowManager;
    private static OverlayView overlayView;
    private static WindowManager.LayoutParams overlayLp;
    private static boolean lastEnabled;
    private static boolean dragging;
    private static float dragStartRawX;
    private static float dragStartRawY;
    private static int dragStartX;
    private static int dragStartY;
    private static int lastCount = 1;
    private static boolean lastHorizontal;
    private static boolean lastInteractive;
    private static boolean lastHidden;
    private static boolean lastHiddenVertical;
    private static long expandUntilMs;
    private static final Runnable collapseRunnable = new Runnable() {
        @Override
        public void run() {
            if (SystemClock.uptimeMillis() >= expandUntilMs && !dragging) {
                update();
            }
        }
    };

    // 颜色去抖：同一个设备连续两次（约 2 秒）同色才切换，避免 Wi-Fi 抖动红绿乱闪。
    private static final Map<String, Integer> stableColor = new HashMap<String, Integer>();
    private static final Map<String, Integer> pendingColor = new HashMap<String, Integer>();
    private static final Map<String, Integer> pendingCount = new HashMap<String, Integer>();

    private static final Runnable tick = new Runnable() {
        @Override
        public void run() {
            update();
            if (serviceRunning && mainHandler != null) {
                mainHandler.postDelayed(this, TICK_MS);
            }
        }
    };

    private LinkOverlay() {
    }

    static SharedPreferences prefs(Context ctx) {
        return ctx.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    static boolean enabled(Context ctx) {
        try {
            return prefs(ctx).getBoolean(KEY_ENABLED, false);
        } catch (Throwable t) {
            return false;
        }
    }

    static void setEnabled(Context ctx, boolean on) {
        try {
            prefs(ctx).edit().putBoolean(KEY_ENABLED, on).apply();
        } catch (Throwable ignored) {
        }
    }

    static int opacity(Context ctx) {
        try {
            int v = prefs(ctx).getInt(KEY_OPACITY, DEFAULT_OPACITY);
            return Math.max(MIN_OPACITY, Math.min(MAX_OPACITY, v));
        } catch (Throwable t) {
            return DEFAULT_OPACITY;
        }
    }

    static void setOpacity(Context ctx, int pct) {
        int v = Math.max(MIN_OPACITY, Math.min(MAX_OPACITY, pct));
        try {
            prefs(ctx).edit().putInt(KEY_OPACITY, v).apply();
        } catch (Throwable ignored) {
        }
    }

    /** 是否处于位置调整模式（临时关闭点击穿透，允许触屏拖动）。 */
    static boolean interactive(Context ctx) {
        try {
            return prefs(ctx).getBoolean(KEY_INTERACTIVE, false);
        } catch (Throwable t) {
            return false;
        }
    }

    static void setInteractive(Context ctx, boolean on) {
        try {
            prefs(ctx).edit().putBoolean(KEY_INTERACTIVE, on).apply();
        } catch (Throwable ignored) {
        }
    }

    /** 横排（true）或竖排（false）。 */
    static boolean horizontal(Context ctx) {
        try {
            return prefs(ctx).getBoolean(KEY_HORIZONTAL, false);
        } catch (Throwable t) {
            return false;
        }
    }

    static void setHorizontal(Context ctx, boolean on) {
        try {
            prefs(ctx).edit().putBoolean(KEY_HORIZONTAL, on).apply();
        } catch (Throwable ignored) {
        }
    }

    /** 当前吸附边：left / right / top / bottom / 空（自由位置）。 */
    static String dock(Context ctx) {
        try {
            String d = prefs(ctx).getString(KEY_DOCK, "right");
            if (d == null) {
                return "right";
            }
            d = d.trim().toLowerCase();
            if (d.equals("left") || d.equals("right") || d.equals("top") || d.equals("bottom")) {
                return d;
            }
            return "";
        } catch (Throwable t) {
            return "right";
        }
    }

    static int posX(Context ctx) {
        try {
            return prefs(ctx).getInt(KEY_X, -1);
        } catch (Throwable t) {
            return -1;
        }
    }

    static int posY(Context ctx) {
        try {
            return prefs(ctx).getInt(KEY_Y, -1);
        } catch (Throwable t) {
            return -1;
        }
    }

    static void setDockPosition(Context ctx, String dock, int x, int y) {
        try {
            prefs(ctx).edit()
                    .putString(KEY_DOCK, dock == null ? "" : dock)
                    .putInt(KEY_X, x)
                    .putInt(KEY_Y, y)
                    .apply();
        } catch (Throwable ignored) {
        }
    }

    /** 系统“显示在其他应用上层”是否已允许（Android 8+ 都用这同一个特殊权限判断）。 */
    static boolean canDraw(Context ctx) {
        if (ctx == null) {
            return false;
        }
        try {
            return Build.VERSION.SDK_INT < 23 || Settings.canDrawOverlays(ctx);
        } catch (Throwable t) {
            return false;
        }
    }

    static void onServiceStarted(Context ctx) {
        if (ctx == null) {
            return;
        }
        appCtx = ctx.getApplicationContext();
        if (mainHandler == null) {
            mainHandler = new Handler(Looper.getMainLooper());
        }
        mainHandler.post(new Runnable() {
            @Override
            public void run() {
                serviceRunning = true;
                mainHandler.removeCallbacks(tick);
                mainHandler.post(tick);
            }
        });
    }

    static void onServiceStopped() {
        if (mainHandler == null) {
            return;
        }
        mainHandler.post(new Runnable() {
            @Override
            public void run() {
                serviceRunning = false;
                mainHandler.removeCallbacks(tick);
                hide();
            }
        });
    }

    /** 立即刷新（设置开关/透明度/位置/前后台切换/锁屏解锁）。 */
    static void refresh(Context ctx) {
        if (ctx != null) {
            appCtx = ctx.getApplicationContext();
        }
        if (mainHandler == null) {
            mainHandler = new Handler(Looper.getMainLooper());
        }
        mainHandler.post(new Runnable() {
            @Override
            public void run() {
                update();
            }
        });
    }

    private static boolean lockedOrOff(Context ctx) {
        try {
            KeyguardManager km = (KeyguardManager) ctx.getSystemService(Context.KEYGUARD_SERVICE);
            if (km != null && km.isKeyguardLocked()) {
                return true;
            }
        } catch (Throwable ignored) {
        }
        try {
            PowerManager pm = (PowerManager) ctx.getSystemService(Context.POWER_SERVICE);
            if (pm != null && !pm.isInteractive()) {
                return true;
            }
        } catch (Throwable ignored) {
        }
        return false;
    }

    private static int[] metrics(Context ctx, int count, boolean horiz) {
        float d = ctx.getResources().getDisplayMetrics().density;
        int n = Math.max(1, Math.min(MAX_SLOTS, count));
        int pad = Math.max(5, Math.round(10f * d));
        int slot = Math.max(26, Math.round(40f * d));
        int cross = Math.max(36, Math.round(54f * d));
        int length = pad * 2 + n * slot;
        return horiz ? new int[]{length, cross} : new int[]{cross, length};
    }

    private static int[] computePos(Context ctx, int[] size, String dock, int sx, int sy,
                                    boolean hidden) {
        DisplayMetrics dm = ctx.getResources().getDisplayMetrics();
        int sw = dm.widthPixels;
        int sh = dm.heightPixels;
        int w = size[0];
        int h = size[1];
        int maxX = Math.max(0, sw - w);
        int maxY = Math.max(0, sh - h);
        int margin = hidden ? 0 : dp(ctx, 3f);
        int edgeX = Math.min(margin, maxX);
        int edgeY = Math.min(margin, maxY);
        int x;
        int y;
        if ("left".equals(dock)) {
            x = edgeX;
            y = sy < 0 ? maxY / 2 : clamp(sy, 0, maxY);
        } else if ("right".equals(dock)) {
            x = Math.max(0, maxX - margin);
            y = sy < 0 ? maxY / 2 : clamp(sy, 0, maxY);
        } else if ("top".equals(dock)) {
            y = edgeY;
            x = sx < 0 ? maxX / 2 : clamp(sx, 0, maxX);
        } else if ("bottom".equals(dock)) {
            y = Math.max(0, maxY - margin);
            x = sx < 0 ? maxX / 2 : clamp(sx, 0, maxX);
        } else {
            x = clamp(sx < 0 ? maxX / 2 : sx, 0, maxX);
            y = clamp(sy < 0 ? maxY / 2 : sy, 0, maxY);
        }
        return new int[]{x, y};
    }

    /** 吸附在任意一边时自动收起为小圆点边条；无论是否开启点击穿透/拖动模式都一样。 */
    static boolean shouldHideAtEdge(String dock, boolean interactive) {
        return "left".equals(dock) || "right".equals(dock)
                || "top".equals(dock) || "bottom".equals(dock);
    }

    private static void expandTemporarily() {
        expandUntilMs = SystemClock.uptimeMillis() + EXPAND_MS;
        if (mainHandler != null) {
            mainHandler.removeCallbacks(collapseRunnable);
            mainHandler.postDelayed(collapseRunnable, EXPAND_MS + 120L);
        }
    }

    /** 贴边隐藏后的边条尺寸：左/右竖排，上/下横排；每个设备占一个小圆点位。 */
    private static int[] hiddenMetrics(Context ctx, int count, boolean vertical) {
        float d = ctx.getResources().getDisplayMetrics().density;
        int n = Math.max(1, Math.min(MAX_SLOTS, count));
        int pad = Math.max(4, Math.round(8f * d));
        int slot = Math.max(14, Math.round(22f * d));
        int peek = Math.max(12, Math.round(20f * d));
        int length = pad * 2 + n * slot;
        return vertical ? new int[]{peek, length} : new int[]{length, peek};
    }

    private static int flagsFor(boolean interactive, boolean hidden) {
        int flags = WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                | WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL
                | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN;
        // 点击穿透模式下，只有贴边小圆点边条本身可触摸（用来点出完整浮窗）；
        // 完整浮窗仍保持点击穿透，不挡其他应用操作。
        if (!interactive && !hidden) {
            flags |= WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE;
        }
        return flags;
    }

    private static void update() {
        if (appCtx == null) {
            return;
        }
        boolean show = serviceRunning
                && enabled(appCtx)
                && canDraw(appCtx)
                && !MainActivity.uiForeground
                && !lockedOrOff(appCtx);
        if (!show) {
            hide();
            return;
        }
        Engine e = Engine.peek();
        if (e == null) {
            hide();
            return;
        }
        List<Engine.OverlayItem> items;
        try {
            items = e.overlayItems();
        } catch (Throwable t) {
            Log.w(TAG, "读取悬浮窗链路状态失败", t);
            hide();
            return;
        }
        if (items == null || items.isEmpty()) {
            hide();
            return;
        }
        List<Ball> balls = stabilize(items);
        int opacity = opacity(appCtx);
        boolean horiz = horizontal(appCtx);
        boolean inter = interactive(appCtx);
        String dock = dock(appCtx);
        boolean docked = shouldHideAtEdge(dock, inter);
        boolean expanded = docked && (dragging || SystemClock.uptimeMillis() < expandUntilMs);
        boolean hidden = docked && !expanded;
        boolean hiddenVertical = "left".equals(dock) || "right".equals(dock);
        int count = Math.max(1, balls.size());
        int[] size = hidden ? hiddenMetrics(appCtx, count, hiddenVertical)
                : metrics(appCtx, count, horiz);
        try {
            if (overlayView == null) {
                windowManager = (WindowManager) appCtx.getSystemService(Context.WINDOW_SERVICE);
                if (windowManager == null) {
                    return;
                }
                OverlayView v = new OverlayView(appCtx);
                WindowManager.LayoutParams lp = new WindowManager.LayoutParams(
                        WindowManager.LayoutParams.WRAP_CONTENT,
                        WindowManager.LayoutParams.WRAP_CONTENT,
                        Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                                ? WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
                                : WindowManager.LayoutParams.TYPE_PHONE,
                        flagsFor(inter, hidden),
                        PixelFormat.TRANSLUCENT);
                lp.gravity = Gravity.TOP | Gravity.START;
                lastCount = count;
                lastHorizontal = horiz;
                lastInteractive = inter;
                lastHidden = hidden;
                lastHiddenVertical = hiddenVertical;
                int[] pos = computePos(appCtx, size, dock, posX(appCtx), posY(appCtx), hidden);
                lp.x = pos[0];
                lp.y = pos[1];
                v.setHorizontal(horiz);
                v.setHidden(hidden, hiddenVertical);
                v.setAlpha(opacity / 100f);
                v.setBalls(balls);
                overlayLp = lp;
                windowManager.addView(v, lp);
                overlayView = v;
            } else {
                overlayView.setAlpha(opacity / 100f);
                boolean layoutChanged = false;
                if (lastHorizontal != horiz) {
                    lastHorizontal = horiz;
                    overlayView.setHorizontal(horiz);
                    layoutChanged = true;
                }
                if (lastHidden != hidden || (hidden && lastHiddenVertical != hiddenVertical)) {
                    lastHidden = hidden;
                    lastHiddenVertical = hiddenVertical;
                    overlayView.setHidden(hidden, hiddenVertical);
                    layoutChanged = true;
                }
                if (lastCount != count) {
                    layoutChanged = true;
                }
                lastCount = count;
                overlayView.setBalls(balls);
                if (overlayLp != null && windowManager != null) {
                    int wantFlags = flagsFor(inter, hidden);
                    if (lastInteractive != inter || overlayLp.flags != wantFlags) {
                        lastInteractive = inter;
                        overlayLp.flags = wantFlags;
                        layoutChanged = true;
                    }
                    if (!dragging) {
                        int[] pos = computePos(appCtx, size, dock, posX(appCtx), posY(appCtx), hidden);
                        if (overlayLp.x != pos[0] || overlayLp.y != pos[1]) {
                            overlayLp.x = pos[0];
                            overlayLp.y = pos[1];
                            layoutChanged = true;
                        }
                    }
                    if (layoutChanged) {
                        windowManager.updateViewLayout(overlayView, overlayLp);
                    }
                }
            }
            lastEnabled = true;
        } catch (Throwable t) {
            Log.w(TAG, "显示/更新悬浮窗失败", t);
            hide();
        }
    }

    private static void hide() {
        View v = overlayView;
        overlayView = null;
        overlayLp = null;
        dragging = false;
        if (v != null && windowManager != null) {
            try {
                windowManager.removeView(v);
            } catch (Throwable ignored) {
            }
        }
        if (!lastEnabled) {
            return;
        }
        lastEnabled = false;
        // 隐藏时清掉去抖状态，下次出现从真实颜色开始。
        stableColor.clear();
        pendingColor.clear();
        pendingCount.clear();
        lastHidden = false;
        lastHiddenVertical = false;
        expandUntilMs = 0L;
        if (mainHandler != null) {
            mainHandler.removeCallbacks(collapseRunnable);
        }
    }

    /** 手机没有鼠标悬停：手指点到贴边小圆点边条（或鼠标/手写笔悬停到它上面）就临时弹出完整浮窗。 */
    private static boolean handleTouch(View v, MotionEvent ev) {
        if (appCtx == null || overlayLp == null || windowManager == null) {
            return false;
        }
        if (lastHidden) {
            if (ev.getActionMasked() == MotionEvent.ACTION_DOWN) {
                expandTemporarily();
                update();
            }
            return true;
        }
        if (!interactive(appCtx)) {
            return false;
        }
        switch (ev.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                expandTemporarily();
                dragging = true;
                dragStartRawX = ev.getRawX();
                dragStartRawY = ev.getRawY();
                dragStartX = overlayLp.x;
                dragStartY = overlayLp.y;
                return true;
            case MotionEvent.ACTION_MOVE:
                if (!dragging) {
                    return true;
                }
                expandTemporarily();
                DisplayMetrics dm = appCtx.getResources().getDisplayMetrics();
                int[] sz = metrics(appCtx, lastCount, lastHorizontal);
                int maxX = Math.max(0, dm.widthPixels - sz[0]);
                int maxY = Math.max(0, dm.heightPixels - sz[1]);
                int nx = clamp(dragStartX + Math.round(ev.getRawX() - dragStartRawX), 0, maxX);
                int ny = clamp(dragStartY + Math.round(ev.getRawY() - dragStartRawY), 0, maxY);
                if (nx != overlayLp.x || ny != overlayLp.y) {
                    overlayLp.x = nx;
                    overlayLp.y = ny;
                    try {
                        windowManager.updateViewLayout(v, overlayLp);
                    } catch (Throwable ignored) {
                    }
                }
                return true;
            case MotionEvent.ACTION_UP:
            case MotionEvent.ACTION_CANCEL:
                if (dragging) {
                    dragging = false;
                    expandTemporarily();
                    finishDrag(v, overlayLp.x, overlayLp.y);
                }
                return true;
            default:
                return true;
        }
    }

    private static void finishDrag(View v, int x, int y) {
        if (appCtx == null || overlayLp == null || windowManager == null) {
            return;
        }
        DisplayMetrics dm = appCtx.getResources().getDisplayMetrics();
        int[] sz = metrics(appCtx, lastCount, lastHorizontal);
        int w = sz[0];
        int h = sz[1];
        int maxX = Math.max(0, dm.widthPixels - w);
        int maxY = Math.max(0, dm.heightPixels - h);
        x = clamp(x, 0, maxX);
        y = clamp(y, 0, maxY);
        int snap = dp(appCtx, 28f);
        int best = snap + 1;
        String dock = "";
        if (x < best) {
            best = x;
            dock = "left";
        }
        if (maxX - x < best) {
            best = maxX - x;
            dock = "right";
        }
        if (y < best) {
            best = y;
            dock = "top";
        }
        if (maxY - y < best) {
            dock = "bottom";
        }
        int sx = x;
        int sy = y;
        if ("left".equals(dock) || "right".equals(dock)) {
            sx = -1;
        } else if ("top".equals(dock) || "bottom".equals(dock)) {
            sy = -1;
        }
        setDockPosition(appCtx, dock, sx, sy);
        int[] pos = computePos(appCtx, sz, dock, sx, sy, false);
        overlayLp.x = pos[0];
        overlayLp.y = pos[1];
        try {
            windowManager.updateViewLayout(v, overlayLp);
        } catch (Throwable ignored) {
        }
    }

    private static int clamp(int v, int lo, int hi) {
        if (hi < lo) {
            return lo;
        }
        return Math.max(lo, Math.min(hi, v));
    }

    private static List<Ball> stabilize(List<Engine.OverlayItem> items) {
        List<Ball> out = new ArrayList<Ball>();
        Map<String, Boolean> seen = new HashMap<String, Boolean>();
        for (Engine.OverlayItem it : items) {
            if (it == null) {
                continue;
            }
            seen.put(it.key, Boolean.TRUE);
            int raw = normalizeColor(it.color);
            int shown;
            Integer cur = stableColor.get(it.key);
            if (cur == null) {
                stableColor.put(it.key, raw);
                shown = raw;
            } else {
                shown = cur;
                if (cur.intValue() != raw) {
                    Integer pc = pendingColor.get(it.key);
                    int count = (pc != null && pc.intValue() == raw)
                            ? (pendingCount.containsKey(it.key) ? pendingCount.get(it.key) + 1 : 1)
                            : 1;
                    if (count >= 2) {
                        stableColor.put(it.key, raw);
                        pendingColor.remove(it.key);
                        pendingCount.remove(it.key);
                        shown = raw;
                    } else {
                        pendingColor.put(it.key, raw);
                        pendingCount.put(it.key, count);
                    }
                } else {
                    pendingColor.remove(it.key);
                    pendingCount.remove(it.key);
                }
            }
            out.add(new Ball(it.label, shown));
        }
        // 清理已消失设备的去抖状态
        List<String> gone = new ArrayList<String>();
        for (String k : stableColor.keySet()) {
            if (!seen.containsKey(k)) {
                gone.add(k);
            }
        }
        for (String k : gone) {
            stableColor.remove(k);
            pendingColor.remove(k);
            pendingCount.remove(k);
        }
        return out;
    }

    private static int normalizeColor(int c) {
        if (c < C_GRAY || c > C_RED) {
            return C_GRAY;
        }
        return c;
    }

    private static int colorOf(int semantic) {
        switch (semantic) {
            case C_GREEN:
                return 0xFF22C55E;
            case C_YELLOW:
                return 0xFFEAB308;
            case C_RED:
                return 0xFFEF4444;
            case C_GRAY:
            default:
                return 0xFF94A3B8;
        }
    }

    private static int dp(Context ctx, float v) {
        return Math.max(1, Math.round(v * ctx.getResources().getDisplayMetrics().density));
    }

    static final class Ball {
        final String label;
        final int color;

        Ball(String label, int color) {
            this.label = label == null ? "" : label;
            this.color = color;
        }
    }

    /** 胶囊浮窗：支持竖排/横排，每个球外圈按链路颜色，内圈画设备名首字；超过 6 个画 +N。 */
    private static final class OverlayView extends View {
        private final Paint bgPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint ringPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint fillPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint dotPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint grayRingPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint textPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final RectF rect = new RectF();
        private final float density;
        private List<Ball> balls = new ArrayList<Ball>();
        private boolean horizontalMode;
        private boolean hiddenMode;
        private boolean hiddenVertical;

        OverlayView(Context ctx) {
            super(ctx);
            density = ctx.getResources().getDisplayMetrics().density;
            bgPaint.setColor(0xEB0B1220);
            ringPaint.setStyle(Paint.Style.STROKE);
            ringPaint.setStrokeWidth(dp(3.5f));
            fillPaint.setStyle(Paint.Style.FILL);
            fillPaint.setColor(0xFF1E293B);
            dotPaint.setStyle(Paint.Style.FILL);
            grayRingPaint.setStyle(Paint.Style.STROKE);
            grayRingPaint.setStrokeWidth(dp(1.8f));
            textPaint.setColor(0xFFF8FAFC);
            textPaint.setTextAlign(Paint.Align.CENTER);
            textPaint.setFakeBoldText(true);
            textPaint.setTextSize(dp(10.5f));
            setBackgroundColor(Color.TRANSPARENT);
        }

        private int dp(float v) {
            return Math.max(1, Math.round(v * density));
        }

        void setHorizontal(boolean horiz) {
            if (horizontalMode != horiz) {
                horizontalMode = horiz;
                requestLayout();
                invalidate();
            }
        }

        void setBalls(List<Ball> next) {
            balls = next == null ? new ArrayList<Ball>() : next;
            requestLayout();
            invalidate();
        }

        /** 贴边隐藏时只画小圆点边条：左/右竖排，上/下横排。 */
        void setHidden(boolean hidden, boolean vertical) {
            if (hiddenMode != hidden || (hidden && hiddenVertical != vertical)) {
                hiddenMode = hidden;
                hiddenVertical = vertical;
                requestLayout();
                invalidate();
            }
        }

        @Override
        protected void onMeasure(int widthMeasureSpec, int heightMeasureSpec) {
            int[] sz = hiddenMode
                    ? LinkOverlay.hiddenMetrics(getContext(), balls.size(), hiddenVertical)
                    : LinkOverlay.metrics(getContext(), balls.size(), horizontalMode);
            setMeasuredDimension(sz[0], sz[1]);
        }

        @Override
        public boolean onTouchEvent(MotionEvent event) {
            if (LinkOverlay.handleTouch(this, event)) {
                return true;
            }
            return super.onTouchEvent(event);
        }

        @Override
        public boolean onHoverEvent(MotionEvent event) {
            int action = event.getActionMasked();
            if ((action == MotionEvent.ACTION_HOVER_ENTER || action == MotionEvent.ACTION_HOVER_MOVE)
                    && LinkOverlay.lastHidden) {
                LinkOverlay.expandTemporarily();
                LinkOverlay.update();
                return true;
            }
            return super.onHoverEvent(event);
        }

        @Override
        protected void onDraw(Canvas canvas) {
            super.onDraw(canvas);
            float w = getWidth();
            float h = getHeight();
            if (w <= 0 || h <= 0) {
                return;
            }
            rect.set(0f, 0f, w, h);
            if (hiddenMode) {
                drawHiddenDots(canvas, w, h);
                return;
            }
            float radius = dp(20f);
            canvas.drawRoundRect(rect, radius, radius, bgPaint);
            int n = Math.min(MAX_SLOTS, balls.size());
            boolean more = balls.size() > MAX_SLOTS;
            float pad = dp(10f);
            float slot = dp(40f);
            for (int i = 0; i < n; i++) {
                float cx = horizontalMode ? (pad + i * slot + slot / 2f) : (w / 2f);
                float cy = horizontalMode ? (h / 2f) : (pad + i * slot + slot / 2f);
                int semantic;
                String label;
                if (more && i == MAX_SLOTS - 1) {
                    semantic = C_GRAY;
                    label = "+" + (balls.size() - (MAX_SLOTS - 1));
                } else {
                    Ball b = balls.get(i);
                    semantic = b.color;
                    label = firstChar(b.label);
                }
                ringPaint.setColor(colorOf(semantic));
                canvas.drawCircle(cx, cy, dp(12.5f), ringPaint);
                canvas.drawCircle(cx, cy, dp(8.5f), fillPaint);
                if (!label.isEmpty()) {
                    canvas.drawText(label, cx, cy - (textPaint.ascent() + textPaint.descent()) / 2f,
                            textPaint);
                }
            }
        }

        /** 贴边隐藏态：深色小边条里每个设备一个小圆点，颜色表示当前连接状态，灰=未测到/无反馈空心圈。 */
        private void drawHiddenDots(Canvas canvas, float w, float h) {
            float radius = Math.min(w, h) / 2f;
            canvas.drawRoundRect(rect, radius, radius, bgPaint);
            int n = Math.min(MAX_SLOTS, balls.size());
            boolean more = balls.size() > MAX_SLOTS;
            float pad = Math.max(4, Math.round(8f * density));
            float slot = Math.max(14, Math.round(22f * density));
            float dotR = dp(4.4f);
            for (int i = 0; i < n; i++) {
                float cx = hiddenVertical ? (w / 2f) : (pad + i * slot + slot / 2f);
                float cy = hiddenVertical ? (pad + i * slot + slot / 2f) : (h / 2f);
                int semantic;
                if (more && i == MAX_SLOTS - 1) {
                    semantic = C_GRAY;
                } else {
                    semantic = balls.get(i).color;
                }
                if (semantic == C_GRAY) {
                    grayRingPaint.setColor(colorOf(C_GRAY));
                    canvas.drawCircle(cx, cy, dotR, grayRingPaint);
                } else {
                    dotPaint.setColor(colorOf(semantic));
                    canvas.drawCircle(cx, cy, dotR, dotPaint);
                }
            }
        }

        private static String firstChar(String s) {
            if (s == null) {
                return "";
            }
            String t = s.trim();
            if (t.isEmpty()) {
                return "";
            }
            int cp = t.codePointAt(0);
            return new String(Character.toChars(cp));
        }
    }
}
