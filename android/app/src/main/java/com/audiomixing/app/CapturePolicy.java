package com.audiomixing.app;

/**
 * ★ 2026-12-28：域内采音路线策略（纯函数，便于 JVM 单测）。
 *
 * <p>用户要求（2026-12-28 纠正）：**无线调试能用时必须优先走无线调试（免弹窗）；
 * 无线调试不通时自动改走系统共享屏幕/投屏授权，而不是直接放弃，也不能一律禁用无线调试。**
 *
 * <p>用户再次明确（2026-12-29）：**只要有无线调试权限且当前可用，域内「出声」(state=2)
 * 也要优先走无线调试**（该路线可以像蓝牙耳机一样自由调节送音设备音量），不再把出声
 * 列为强制投屏角色。只有无线调试已配对但当下不可用（无线调试被系统关闭/连不上、蓝牙输出
 * 导致采不到）时，才自动兜底到 MediaProjection / AudioPlaybackCapture（只传声音、不传画面，
 * 一次授权 App 存活期间有效）。麦克风音源不需要投屏授权。
 */
final class CapturePolicy {
    /** Android 17（API 37）：此版本起系统不再自动关闭无线调试；判断兜底以无线调试当下是否可用为准。 */
    static final int ANDROID_17_API = 37;

    private CapturePolicy() {
    }

    /**
     * 域内这条采音路线是否无视无线调试、必须使用系统投屏授权。
     * 2026-12-29 起：没有任何域内角色强制投屏（激活/出声都优先无线调试，不可用时由
     * {@link #zoneAutoFallbackToProjection} 兜底）。
     */
    static boolean zoneRequiresProjection(int sdkInt, int zoneState, int sourceKind) {
        return false;
    }

    /**
     * 域内（激活 state=1 或出声 state=2、本机声音）无线调试优先；当**已配对但无线调试
     * 当前不可用**时，是否自动改用系统投屏授权兜底（而不是直接放弃采音）。
     */
    static boolean zoneAutoFallbackToProjection(int sdkInt, int zoneState, int sourceKind,
            boolean paired, boolean elevatedReady) {
        return (zoneState == 1 || zoneState == 2)
                && sourceKind == SourcePolicy.SRC_PLAYBACK
                && paired
                && !elevatedReady;
    }
}
