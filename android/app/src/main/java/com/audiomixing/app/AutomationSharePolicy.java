package com.audiomixing.app;

import java.util.List;

/**
 * ★ 2.94：电脑→手机自动化直传的冲突判定（纯 Java，不依赖 Android，方便单测）。
 *
 * <p>规则：
 * <ul>
 *   <li>同 ID 已存在 → 更新（电脑改了同一条规则再发一次）；</li>
 *   <li>同 ID 不存在、但本机已有同名规则（大小写不敏感）→ 冲突，不能静默覆盖；</li>
 *   <li>否则 → 新增。</li>
 * </ul>
 */
final class AutomationSharePolicy {

    static final int ACTION_ADD = 0;
    static final int ACTION_UPDATE = 1;
    static final int ACTION_CONFLICT = 2;

    private AutomationSharePolicy() {
    }

    static int decide(String incomingId, String incomingName,
                      List<String> existingIds, List<String> existingNames) {
        String id = incomingId == null ? "" : incomingId.trim();
        if (!id.isEmpty() && existingIds != null) {
            for (int i = 0; i < existingIds.size(); i++) {
                String old = existingIds.get(i);
                if (old != null && id.equals(old.trim())) {
                    return ACTION_UPDATE;
                }
            }
        }
        String name = incomingName == null ? "" : incomingName.trim();
        if (!name.isEmpty() && existingNames != null) {
            for (int i = 0; i < existingNames.size(); i++) {
                String old = existingNames.get(i);
                if (old != null && !old.trim().isEmpty() && name.equalsIgnoreCase(old.trim())) {
                    return ACTION_CONFLICT;
                }
            }
        }
        return ACTION_ADD;
    }

    static int findIdIndex(String id, List<String> existingIds) {
        String want = id == null ? "" : id.trim();
        if (want.isEmpty() || existingIds == null) {
            return -1;
        }
        for (int i = 0; i < existingIds.size(); i++) {
            String old = existingIds.get(i);
            if (old != null && want.equals(old.trim())) {
                return i;
            }
        }
        return -1;
    }

    static int findNameIndex(String name, List<String> existingNames) {
        String want = name == null ? "" : name.trim();
        if (want.isEmpty() || existingNames == null) {
            return -1;
        }
        for (int i = 0; i < existingNames.size(); i++) {
            String old = existingNames.get(i);
            if (old != null && !old.trim().isEmpty() && want.equalsIgnoreCase(old.trim())) {
                return i;
            }
        }
        return -1;
    }
}
