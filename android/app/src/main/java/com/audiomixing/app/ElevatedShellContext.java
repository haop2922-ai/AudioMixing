package com.audiomixing.app;

import android.annotation.SuppressLint;
import android.content.Context;
import android.content.ContextWrapper;
import android.content.res.Configuration;
import android.os.Build;
import android.os.Looper;

/**
 * ★ 2.65：shell 助手进程里用的「com.android.shell」系统 Context（照 NectarLink ShellContext，scrcpy 同款）。
 * Android 12+ 的 AudioRecord.Builder.setContext 需要它；没有的话 Android 17 上 REMOTE_SUBMIX
 * 的 startRecording 会抛异常（NectarLink #518/#1061）。
 */
@SuppressLint({"PrivateApi", "DiscouragedPrivateApi", "SoonBlockedPrivateApi", "BlockedPrivateApi"})
final class ElevatedShellContext extends ContextWrapper {
    private static final String SHELL = "com.android.shell";
    private static volatile ElevatedShellContext instance;

    private ElevatedShellContext(Context base) {
        super(base);
    }

    @Override
    public String getPackageName() {
        return SHELL;
    }

    @Override
    public String getOpPackageName() {
        return SHELL;
    }

    @Override
    public Context getApplicationContext() {
        return this;
    }

    @Override
    public android.content.AttributionSource getAttributionSource() {
        if (Build.VERSION.SDK_INT >= 31) {
            return new android.content.AttributionSource.Builder(android.os.Process.SHELL_UID)
                    .setPackageName(SHELL).build();
        }
        return super.getAttributionSource();
    }

    static synchronized ElevatedShellContext get() {
        if (instance == null) {
            instance = new ElevatedShellContext(systemContext());
        }
        return instance;
    }

    private static Context systemContext() {
        try {
            if (Looper.getMainLooper() == null) {
                Looper.prepareMainLooper();
            }
            Class<?> type = Class.forName("android.app.ActivityThread");
            java.lang.reflect.Constructor<?> ctor = type.getDeclaredConstructor();
            ctor.setAccessible(true);
            Object thread = ctor.newInstance();
            java.lang.reflect.Field cur = type.getDeclaredField("sCurrentActivityThread");
            cur.setAccessible(true);
            cur.set(null, thread);
            try {
                java.lang.reflect.Field sys = type.getDeclaredField("mSystemThread");
                sys.setAccessible(true);
                sys.setBoolean(thread, true);
            } catch (Throwable ignored) {
            }
            fillConfigurationController(type, thread);
            java.lang.reflect.Method get = type.getDeclaredMethod("getSystemContext");
            get.setAccessible(true);
            return (Context) get.invoke(thread);
        } catch (Throwable t) {
            throw new IllegalStateException("拿不到 shell 系统上下文：" + t);
        }
    }

    private static void fillConfigurationController(Class<?> type, Object thread) {
        if (Build.VERSION.SDK_INT < 33) {
            return;
        }
        try {
            Class<?> controllerType = Class.forName("android.app.ConfigurationController");
            Class<?> internal = Class.forName("android.app.ActivityThreadInternal");
            java.lang.reflect.Constructor<?> ctor = controllerType.getDeclaredConstructor(internal);
            ctor.setAccessible(true);
            Object controller = ctor.newInstance(thread);
            try {
                java.lang.reflect.Field cfg = controllerType.getDeclaredField("mConfiguration");
                cfg.setAccessible(true);
                Configuration c = new Configuration();
                c.setToDefaults();
                cfg.set(controller, c);
            } catch (Throwable ignored) {
            }
            java.lang.reflect.Field field = type.getDeclaredField("mConfigurationController");
            field.setAccessible(true);
            field.set(thread, controller);
        } catch (Throwable ignored) {
        }
    }
}
