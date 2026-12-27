package com.audiomixing.app;

/**
 * ★ 2.109：UsageNotice 纯 JVM 自检（不依赖安卓）。
 *
 * <pre>
 *   javac -encoding UTF-8 -d out UsageNotice.java UsageNoticeTest.java
 *   java -cp out com.audiomixing.app.UsageNoticeTest
 * </pre>
 *
 * <p>钉住：首次启动精简版与设置页完整长文的必备声明、联系方式、权限说明、配置位置，
 * 以及 Android 端不出现赞助/捐赠入口。
 */
public final class UsageNoticeTest {

    private static int passed = 0;
    private static int failed = 0;

    private static void check(boolean ok, String label) {
        if (ok) {
            passed++;
            System.out.println("  [PASS] " + label);
        } else {
            failed++;
            System.out.println("  [FAIL] " + label);
        }
    }

    public static void main(String[] args) {
        String compact = UsageNotice.compactText();
        String full = UsageNotice.fullText();

        System.out.println("== 1. 首次启动精简版《使用须知》 ==");
        check(compact.contains("本软件完全免费，任何收费渠道均属盗版"), "包含免费/盗版声明");
        check(compact.contains("haop2922（HWHHYN）"), "包含作者");
        check(compact.contains("QQ：1012968310"), "包含 QQ");
        check(compact.contains("HAOP2922@GMAIL.COM"), "包含邮箱");
        check(compact.contains("https://github.com/haop2922-ai/AudioMixing"), "包含 GitHub");
        check(compact.contains("网络 / 本地网络 / 附近的设备"), "包含必要网络权限说明");
        check(compact.contains("麦克风 / 录音"), "包含麦克风/录音说明");
        check(compact.contains("屏幕 / 系统音频捕获授权"), "包含系统音频捕获授权说明");
        check(compact.contains("通知"), "包含可选通知说明");
        check(compact.contains("位置信息"), "包含位置信息用途");
        check(compact.contains("电池优化白名单"), "包含电池优化白名单说明");
        check(compact.contains("悬浮窗"), "包含悬浮窗说明");
        check(compact.contains("安装未知应用"), "包含安装未知应用说明");
        check(compact.contains("无线调试配对"), "包含无线调试配对说明");
        check(compact.contains("开机自启动 / 桌面快捷方式"), "包含开机自启动/桌面快捷方式说明");
        check(compact.contains("SharedPreferences"), "包含配置文件位置");
        check(compact.contains("卸载 App 时随应用数据一起删除"), "包含卸载删除说明");
        check(!compact.contains("赞助") && !compact.contains("捐赠"), "不含赞助/捐赠入口");

        System.out.println();
        System.out.println("== 2. 设置页完整长文《使用须知》 ==");
        String[] sections = {"完全免费", "作者与联系方式", "适用范围", "权限说明",
                "网络安全", "音频使用注意", "个人配置、升级与卸载", "隐私与数据",
                "免责声明", "反馈与支持"};
        for (String section : sections) {
            check(full.contains(section), "包含章节：" + section);
        }
        check(full.contains("QQ：1012968310")
                        && full.contains("HAOP2922@GMAIL.COM")
                        && full.contains("https://github.com/haop2922-ai/AudioMixing")
                        && full.contains("haop2922（HWHHYN）"),
                "长文包含完整联系方式");
        check(full.contains("SharedPreferences / 私有存储"), "长文包含配置位置说明");
        check(!full.contains("赞助") && !full.contains("捐赠"), "长文不含赞助/捐赠入口");

        System.out.println();
        System.out.println("== 3. SharedPreferences 键名 ==");
        check("audiomixing".equals(UsageNotice.PREFS_NAME), "prefs 名为 audiomixing");
        check("usage_notice_accepted".equals(UsageNotice.KEY_ACCEPTED), "同意标记 key");
        check("usage_notice_version".equals(UsageNotice.KEY_VERSION), "版本 key");

        System.out.println("----------------------------------------");
        System.out.println("共 " + (passed + failed) + " 项，通过 " + passed + "，失败 " + failed);
        if (failed > 0) {
            System.exit(1);
        }
    }
}
