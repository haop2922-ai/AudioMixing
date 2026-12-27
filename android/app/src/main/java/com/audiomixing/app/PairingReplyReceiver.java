package com.audiomixing.app;

import android.app.RemoteInput;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/**
 * ★ 2.65.1：接收通知栏输入框里回复的 6 位无线调试配对码 → 后台配对 → 更新通知结果。
 */
public class PairingReplyReceiver extends BroadcastReceiver {
    public static final String ACTION_REPLY = "com.audiomixing.app.PAIR_REPLY";

    @Override
    public void onReceive(Context context, Intent intent) {
        if (context == null || intent == null) return;
        if (!ACTION_REPLY.equals(intent.getAction())) return;
        final Context app = context.getApplicationContext();
        android.os.Bundle results = RemoteInput.getResultsFromIntent(intent);
        CharSequence cs = results == null ? null : results.getCharSequence(ElevatedPairingNotification.KEY_CODE);
        final String code = cs == null ? "" : cs.toString().trim();
        if (code.isEmpty()) {
            ElevatedPairingNotification.showWaiting(app);
            return;
        }
        ElevatedPairingNotification.showProgress(app);
        final PendingResult pr = goAsync();
        final Context ctx = app;
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    String err = ElevatedAdb.pair(ctx, code);
                    if (err == null || err.isEmpty()) {
                        ElevatedPairingNotification.showSuccess(ctx);
                    } else {
                        ElevatedPairingNotification.showError(ctx, err);
                    }
                } catch (Throwable t) {
                    ElevatedPairingNotification.showError(ctx, String.valueOf(t));
                } finally {
                    try {
                        pr.finish();
                    } catch (Throwable ignored) {
                    }
                }
            }
        }, "am-pair-reply").start();
    }
}
