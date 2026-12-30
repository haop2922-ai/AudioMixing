package com.audiomixing.app;

/**
 * ★ 2026-12-29：域内采音路线策略纯 JVM 自检。
 *
 * <p>钉住用户最新口径：只要已配对且无线调试当前可用，**域内激活(state=1)与出声(state=2)
 * 都优先无线调试（免弹窗）**；已配对但无线调试当前不通（Android 17 以前系统会自动关闭
 * 无线调试/连不上）→ 两者都自动兜底系统投屏授权；未配对/麦克风/未进域不触发自动兜底。
 */
public final class CapturePolicyTest {

    private static int passed = 0;
    private static int failed = 0;

    private static void check(String label, boolean ok) {
        if (ok) {
            passed++;
            System.out.println("  [PASS] " + label);
        } else {
            failed++;
            System.out.println("  [FAIL] " + label);
        }
    }

    public static void main(String[] args) {
        System.out.println("== CapturePolicy：域内激活/出声都无线调试优先 + 不通自动投屏兜底 ==");
        int mic = SourcePolicy.SRC_MIC;
        int playback = SourcePolicy.SRC_PLAYBACK;

        check("激活态+本机声音不强制投屏（Android 16/36 优先无线调试）",
                !CapturePolicy.zoneRequiresProjection(36, 1, playback));
        check("激活态+本机声音不强制投屏（Android 17/37、18/38 同样优先无线调试）",
                !CapturePolicy.zoneRequiresProjection(37, 1, playback)
                        && !CapturePolicy.zoneRequiresProjection(38, 1, playback));
        check("出声态+本机声音也不强制投屏（Android 16/36/37/38 都优先无线调试）",
                !CapturePolicy.zoneRequiresProjection(36, 2, playback)
                        && !CapturePolicy.zoneRequiresProjection(37, 2, playback)
                        && !CapturePolicy.zoneRequiresProjection(38, 2, playback));
        check("已配对+无线调试不可用 → 激活态自动走系统投屏兜底",
                CapturePolicy.zoneAutoFallbackToProjection(36, 1, playback, true, false));
        check("已配对+无线调试不可用 → 出声态同样自动走系统投屏兜底",
                CapturePolicy.zoneAutoFallbackToProjection(36, 2, playback, true, false)
                        && CapturePolicy.zoneAutoFallbackToProjection(37, 2, playback, true, false));
        check("已配对+无线调试可用 → 激活/出声都不弹投屏（继续免弹窗无线调试）",
                !CapturePolicy.zoneAutoFallbackToProjection(36, 1, playback, true, true)
                        && !CapturePolicy.zoneAutoFallbackToProjection(36, 2, playback, true, true));
        check("未配对 → 激活/出声都不自动强制投屏（保留配对/手动授权提示）",
                !CapturePolicy.zoneAutoFallbackToProjection(36, 1, playback, false, false)
                        && !CapturePolicy.zoneAutoFallbackToProjection(36, 2, playback, false, false));
        check("麦克风音源不强制投屏/激活与出声都不触发自动兜底",
                !CapturePolicy.zoneRequiresProjection(36, 2, mic)
                        && !CapturePolicy.zoneAutoFallbackToProjection(36, 1, mic, true, false)
                        && !CapturePolicy.zoneAutoFallbackToProjection(36, 2, mic, true, false));
        check("未进域(0) 不强制也不自动兜底",
                !CapturePolicy.zoneRequiresProjection(36, 0, playback)
                        && !CapturePolicy.zoneAutoFallbackToProjection(36, 0, playback, true, false));

        System.out.println("CapturePolicyTest: " + passed + " passed, " + failed + " failed");
        if (failed > 0) {
            System.exit(1);
        }
    }
}
