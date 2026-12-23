package com.audiomixing.app;

import java.util.Arrays;
import java.util.List;

/**
 * AutomationSharePolicy 的纯 JVM 自检（不依赖安卓，javac/java 直接跑）：
 *
 * <pre>
 *   javac -d out AutomationSharePolicy.java AutomationSharePolicyTest.java
 *   java -cp out com.audiomixing.app.AutomationSharePolicyTest
 * </pre>
 */
public final class AutomationSharePolicyTest {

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
        List<String> ids = Arrays.asList("r1", "r2");
        List<String> names = Arrays.asList("回家", "办公");

        check(AutomationSharePolicy.decide("r1", "新名字", ids, names)
                        == AutomationSharePolicy.ACTION_UPDATE,
                "同 ID 优先算更新（即使名字不同）");
        check(AutomationSharePolicy.decide("r9", "回家", ids, names)
                        == AutomationSharePolicy.ACTION_CONFLICT,
                "同名不同 ID → 冲突，不静默覆盖");
        check(AutomationSharePolicy.decide("r9", " 回家 ", ids, names)
                        == AutomationSharePolicy.ACTION_CONFLICT,
                "同名比较忽略首尾空格");
        check(AutomationSharePolicy.decide("r9", "新规则", ids, names)
                        == AutomationSharePolicy.ACTION_ADD,
                "全新 ID/名称 → 新增");
        check(AutomationSharePolicy.decide("r9", "", ids, names)
                        == AutomationSharePolicy.ACTION_ADD,
                "空名称不参与同名冲突");
        check(AutomationSharePolicy.findIdIndex("r2", ids) == 1, "findIdIndex 命中");
        check(AutomationSharePolicy.findIdIndex("r9", ids) == -1, "findIdIndex 未命中");
        check(AutomationSharePolicy.findNameIndex(" 回家 ", names) == 0, "findNameIndex 命中");
        check(AutomationSharePolicy.findNameIndex("不存在", names) == -1, "findNameIndex 未命中");

        System.out.println("----------------------------------------");
        System.out.println("共 " + (passed + failed) + " 项，通过 " + passed + "，失败 " + failed);
        if (failed > 0) {
            System.exit(1);
        }
    }
}
