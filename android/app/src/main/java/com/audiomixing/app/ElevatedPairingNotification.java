package com.audiomixing.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.RemoteInput;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;

/**
 * ★ 2.65.1：照 Shizuku / NectarLink —— 跳系统「无线调试」配对页的同时，在通知栏放一个可直接
 * 回复的输入框（RemoteInput），用户在系统弹窗看到 6 位配对码后直接下拉通知栏输入即可配对，
 * 不需要再回到 App 里找输入框。
 *
 * <p>★ 2.68：按用户反馈修交互 —— 通知本体不再绑 MainActivity（点通知不会跳回我们的 App），
 * 只保留「输入配对码」这个 RemoteInput 直答动作（在通知栏直接弹出输入框）；并与前台服务通知
 * 分成不同通知组，避免被系统/ROM 折叠成「2 条通知」导致根本看不到输入框（realme 实机）。
 */
final class ElevatedPairingNotification {
    static final String CHANNEL_ID = "am_pairing";
    static final int NOTIF_ID = 20265;
    static final String KEY_CODE = "pair_code";

    private ElevatedPairingNotification() {
    }

    private static void ensureChannel(Context ctx) {
        if (Build.VERSION.SDK_INT < 26) return;
        try {
            NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm == null) return;
            if (nm.getNotificationChannel(CHANNEL_ID) == null) {
                NotificationChannel ch = new NotificationChannel(CHANNEL_ID, "无线调试配对",
                        NotificationManager.IMPORTANCE_HIGH);
                ch.setDescription("无线调试配对码输入框（Elevated 免弹窗采音）");
                ch.setShowBadge(true);
                nm.createNotificationChannel(ch);
            }
        } catch (Throwable ignored) {
        }
    }

    @SuppressWarnings("deprecation")
    private static Notification build(Context ctx, String title, String text, boolean withReply) {
        ensureChannel(ctx);
        Notification.Builder b = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(ctx, CHANNEL_ID) : new Notification.Builder(ctx);
        // ★ 2.68：不设 contentIntent（点通知本体不会跳转 App）；配对码输入只走下面的 RemoteInput 动作。
        b.setSmallIcon(android.R.drawable.stat_notify_sync)
                .setContentTitle(title)
                .setContentText(text)
                .setStyle(new Notification.BigTextStyle().bigText(text))
                .setAutoCancel(false)
                .setOnlyAlertOnce(true)
                .setShowWhen(true)
                .setCategory(Notification.CATEGORY_STATUS)
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .setPriority(Notification.PRIORITY_HIGH);
        if (withReply) {
            RemoteInput ri = new RemoteInput.Builder(KEY_CODE)
                    .setLabel("输入 6 位配对码")
                    .setAllowFreeFormInput(true)
                    .build();
            Intent reply = new Intent(ctx, PairingReplyReceiver.class);
            reply.setAction(PairingReplyReceiver.ACTION_REPLY);
            PendingIntent rpi = PendingIntent.getBroadcast(ctx, 2, reply,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_MUTABLE);
            Notification.Action act = new Notification.Action.Builder(
                    android.R.drawable.ic_menu_send, "输入配对码", rpi)
                    .addRemoteInput(ri)
                    .setAllowGeneratedReplies(true)
                    .build();
            b.addAction(act);
        }
        return b.build();
    }

    static void showWaiting(Context ctx) {
        post(ctx, build(ctx, "输入无线调试配对码（直接在下拉通知里填）",
                "在系统「无线调试 → 使用配对码配对设备」弹窗拿到 6 位配对码后，下拉通知栏点本通知下方的「输入配对码」按钮直接输入（不会打开 App）；配对一次后采本机声音不再弹授权窗。",
                true));
    }

    static void showProgress(Context ctx) {
        post(ctx, build(ctx, "正在配对无线调试…", "已收到配对码，正在连接本机无线调试服务…", false));
    }

    static void showSuccess(Context ctx) {
        post(ctx, build(ctx, "无线调试配对成功",
                "以后采「本机声音」由无线调试助手直接采设备内部声音，不再弹授权窗（重启/换网后若无线调试被系统关闭会自动回退投屏授权）。",
                false));
        new Handler(Looper.getMainLooper()).postDelayed(new Runnable() {
            @Override
            public void run() {
                cancel(ctx);
            }
        }, 5000);
    }

    static void showError(Context ctx, String err) {
        post(ctx, build(ctx, "配对失败，请重新输入配对码",
                (err == null ? "" : err) + "\n请确认系统「使用配对码配对设备」弹窗还开着，再把新的 6 位配对码填在这里。",
                true));
    }

    static void cancel(Context ctx) {
        try {
            NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null) nm.cancel(NOTIF_ID);
        } catch (Throwable ignored) {
        }
    }

    private static void post(Context ctx, Notification n) {
        try {
            NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null) nm.notify(NOTIF_ID, n);
        } catch (Throwable ignored) {
        }
    }
}
