"""APK 验收检查：清单节点、类是否都在、中文有没有被编码坑弄乱。

不依赖任何第三方库，也不启动任何 exe —— 直接读 zip 和 dex。
（aapt2 的清单 dump 由调用方另跑，这里补它看不到的东西：dex 里的类与中文字符串。）

    python tools/check_apk.py [apk路径]
    python tools/check_apk.py --release [apk路径]     # 交付前：版本/符号/各副本哈希

★ 2026-11-03（Q3）：以前只查 debug 构建，交付时把 2.9 的包交给用户也没人拦得住。
release 模式把三件事钉死：versionName == 2.16、dex 里有 mediaVolumeRatio（手机音量联动
电脑输出靠它）、send_mode（2026-11-04 Q3：送声音档位，电脑端准入靠它）和
originId（2026-11-04 B：音频扩展段防自环）、交付 APK 与 installer payload 哈希一致
（六处副本必须同一颗）。
"""

from __future__ import annotations

import hashlib
import pathlib
import re
import sys
import zipfile

# 这台机器（以及很多中文 Windows）控制台是 GBK：报告里用了 ✓/✗ 这类字符，
# 不显式转 UTF-8 的话 print 会直接抛 UnicodeEncodeError，脚本 exit 1 ——
# 而验收条件写的是"跑 check_apk.py → RESULT: PASS"，那样根本跑不到结论。
# 这是个真实缺陷（由 android-ui 独立验收时发现），所以在这里堵死。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # pragma: no cover - Python < 3.7 或非常规 stdout
    pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT = ROOT / "android/app/build/outputs/apk/debug/app-debug.apk"
RELEASE_DEFAULT = ROOT / "release/GOGO/AudioMixing-手机版-v3.0.0.apk"
REQUIRED_VERSION = "3.0.0"
# 2.10 的手机音量联动符号 + 2.11 的送声音档位字段（电脑端准入判据靠它）
# + 2.12 的防自环扩展段字段（音频帧 originId/hop）。
# 2.14 新增：bt_name / bt_mac（手机自报蓝牙身份，电脑端合并 WiFi/蓝牙链路的证据）。
# 2.16 新增：vol_in_capture（电脑端不再二次衰减）+ mediaVolumeRatioFor
#   （手机在发送前把系统媒体音量乘进 PCM —— 采集点在系统音量之前，不乘就"调不动"）。
# 2.17 新增：diagJson（把 vol_q14/gain_q14/total_q14/raw_peak/post_peak 随统计包上报，
#   真机上用来证明"音量乘法到底有没有生效"）。
# 2.18 新增：setSendState（把 send_mode/broadcast 写进信标）。
# 2.19 无新增符号（与本轮电脑端 2.31 配套，只升版本号；全部判据沿用 2.18）。
# 2.20 新增：silent_vol_policy / vol_policy（音量乘数绑到送声档位：外放档乘系统音量、
#   静音档默认只保留 App 内部音量；电脑端据此恒不叠乘，两端合计只乘一次）。
# 2.21 无新增符号（只把静音档策略改成只读，符号与 2.20 相同）。
# 2.22 同样无新增符号（电脑端 UI 重做，手机端仅顺延版本号）。
# 2.23 同样无新增符号（电脑端简洁档恢复音量/信号条，手机端仅顺延版本号）。
# 2.24 无新增符号（电脑端顶部自启动开关 + 启动文件夹方式，手机端仅顺延版本号）。
# 2.25 同样无新增符号（电脑端 serve 模式补托盘与启动日志，手机端仅顺延版本号）。
# 2.27 无新增符号（电脑端删配置卡/工具条挪位/蓝牙两键，手机端仅顺延版本号；判据沿用 2.26）。
# 2.28 新增：channelMode（广播专用接收器的独立准入；与点对点名单分开）。
# 2.29 新增：quality / quality_preset / setQuality（三档性能预算随信标公布并协商）
#            + setReservedPort（点对点/广播换口互不抢占）+ LegacyChannelJudge（旧版广播兼容）。
REQUIRED_SYMBOLS = ["Loc", "buildLookSettings", "Palette",
                    "mediaVolumeRatio", "mediaVolumeRatioFor", "send_mode", "originId",
                    "bt_name", "vol_in_capture", "diagJson", "total_q14", "setSendState",
                    "beaconSendMode", "silent_vol_policy", "vol_policy", "channelMode",
                    "quality", "setReservedPort", "LegacyChannelJudge", "concentus",
                    "HostGate", "storeChunks", "crossReceiverDup",
                    "localLinkTypes", "setLinkPreference",
                    # 2.31.5：9 键可缩放控制卡 + USB 网络共享自检
                    # 2.95：设置由弹窗改为独立页面（showSettingsDialog 已移除，改查 openSettingsPage）
                    "control_collapsed", "openSettingsPage", "usbTetherIp",
                    # 2.31.5（issue #1）：手动电脑 IP + 发现自检 + 附近的设备权限
                    "manual_peer_hosts", "discoverySummary", "setManualHosts",
                    "NEARBY_WIFI_DEVICES",
                    # 2.31.6（代码审查）：自检用尝试轮数
                    "beaconRounds", "discoveryAttempts",
                    # 2.31.7：按真实前缀发定向广播 + 手动 IP 覆盖全部发现端口
                    "localBroadcasts", "getInterfaceAddresses",
                    # 2.31.8：手机跟随电脑的自动音质档位（不再手选）
                    "followQuality", "ADVERTISED_QUALITY", "applyFollowedQuality",
                    # 2.31.10：低延迟抖动缓冲（深度预缓冲 + 短缺口不重置）
                    # 2.31.13：30ms 开播预缓冲 + 80ms 采集环形缓冲
                    # 2.31.13：Opus 丢包韧性（FEC/PLC 补包 + 序号对齐）
                    "PREBUFFER_MS", "GAP_RESET_MS", "CAPTURE_BUFFER_BLOCKS",
                    "MAX_CONCEAL_PACKETS", "decodeFec",
                    # 2.37：SonoBus 式自动抖动缓冲（按真实缺口加深，上限 250ms）+ 墙钟排程
                    "AUTO_GROW_MS", "takeGapDelta", "autoAdapt", "nextDueMs",
                    "baseTargetMs", "jitterMs",
                    # 2.38：原始麦克风优先 + 三次插值重采样 + 拼接 2ms 交叉淡化
                    "MIC_SOURCE_CHAIN", "cubic", "SPLICE_FADE_FRAMES", "smoothSplice",
                    # 2.39：自动收敛更快
                    # 2.40：收回激进收敛（下限回档位基准、5 秒/5ms）
                    "AUTO_SHRINK_MS", "AUTO_SHRINK_AFTER_MS",
                    # 2.41：手机→电脑 Opus + 采集/发送线程分离（开新 App 不暴跌）
                    "OpusSoundEncoder", "opus_rx", "setOpusEnabled",
                    "captureLoop", "sendLoop", "captureDrops", "payloadLen",
                    # 2.42：热修“全损音质”（发出时刻时间戳 + 发送线程 URGENT_AUDIO）
                    "encodeCostText",
                    # 2.43：CBR 失真 → VBR（复杂信号 SNR -4.9dB → +9.7dB）
                    "setUseVBR",
                    # 2.44：系统 MediaCodec Opus（NectarLink 路径）+ Concentus 回退
                    "OpusMediaCodecEncoder", "OpusPacketFrames", "OpusFeed",
                    "OpusPacketSink", "audio/opus",
                    # 2.45：底噪 + 长时间静音断开（静音保活 + CPU 锁 + 192kbps）
                    "SILENCE_KEEPALIVE_MS", "sendSilence", "lastPacketSentMs",
                    "PARTIAL_WAKE_LOCK",
                    # 2.46：息屏限流（电池不受限制状态 + 160ms 采集缓冲）
                    # 2.95：启动时不再自动弹电池优化窗口，改由「权限」页显示/跳转（查状态读取方法）
                    "batteryUnrestrictedGranted", "isIgnoringBatteryOptimizations",
                    # 2.47：发送队列 240ms + 统计上报采集丢帧（cap_drop）
                    "cap_drop",
                    # 2.48：抗丢包冗余（发新包前把上一包再发一次，接收端按 seq 去重）
                    "prevWire",
                    # 2.49：手机主题跟随电脑（信标 theme + 自定义色/渐变）
                    "applyFromPc", "themeSeen",
                    # 2.50：点对点相互智连（统计包 smart_link + 镜像）
                    "smart_link", "applyMirrorSmart",
                    # 2.51：多设备自动更新（手机↔手机 / 手机↔电脑；下载校验后用户手动确认安装）
                    # 注：REQUEST_INSTALL_PACKAGES 在 AndroidManifest（二进制清单）里，不在 dex 字符串里，
                    #     所以不放进这份 dex 符号表。
                    "Updater", "ApkProvider", "update_port", "phone_version",
                    "setUpdatePort", "updateStatus", "installPending",
                    # 2.52：私域（多设备单个耳机）—— 三档状态信标、全双工通道路由、外放优先
                    "zone_state", "setZoneState", "zoneState", "preferSpeaker",
                    "excludeUid",
                    # 2.54：私域总开关屏蔽点对点/广播 + 手机加入私域蓝牙优先（WiFi 兜底）
                    "zoneTryBluetoothFirst", "zoneLinkText",
                    # 2.55：私域服务端模式（开关=服务端、邀请/申请、双向白名单、拖拽邀请）
                    "zone_server", "zone_master", "zoneWhitelist", "zoneTrusted",
                    "zoneInvite", "zoneApply", "zoneRespondInvite", "zoneRespondApply",
                    # 2.60：私域进入关闭点对点/广播 + 私域广播仅同私域成员（防泄漏）
                    "HostJudge", "zonePeerAllowed", "zoneChannelHostAllowed",
                    # 2.62：域（原私域）—— 域开关 / 公域自动互通 / 私域协商专用端口 / 未开域隐身
                    "zone_on", "zone_mode", "setZoneEx", "zoneOn", "zoneMode",
                    "zonePort", "zoneSetPort", "setZoneOn", "notifyZonePortLocked",
                    # 2.63：域页面按模式折叠 + 卡片音量 + 激活未戴耳机不播放
                    "zoneHeadphonesConnected", "zoneListenPaused",
                    "zoneLocalGain", "setZoneLocalGain", "setLocalGain",
                    # 2.64：域内停用旧静音档 + 只有「出声」才播放
                    "zoneShouldPlayLocked", "silentVolumeTick", "syncSilentVolume",
                    # 2.65：域默认静音 + 音量全域网内同步 + Elevated 免弹窗采音
                    "ElevatedAudioHelper", "ElevatedAdb", "ElevatedShellContext",
                    "zoneSetPeerVolume", "zonePeerVolume", "zone_vol",
                    "setZoneHostGain", "effectiveSendMode",
                    # 2.66：无线调试自动静默升级 + 通知栏配对码输入 + 主题按连接同步
                    "PairingReplyReceiver", "ElevatedPairingNotification",
                    "installApkFile", "installSilently", "themeTs",
                    # 2.67：平板自适应布局（设备卡片竖屏 2 列/横屏 3 列 + 顶部按键 2 排/1 排 + 旋转重排）
                    "gridColumns", "matrixLayoutMode", "layoutPeerCards", "addCardGrid",
                    "fillFunctionMatrix", "buildTabletMatrix", "srcHalfStyle",
                    # 2.68：Android 17 无线调试配对改走公开 SSLSockets.exportKeyingMaterial（绕开 hidden API）
                    "AdbPairingCompat", "SSLSockets", "exportKeyingMaterial",
                    # 2.69：主题跟随只认实际音频流动 + 现代设置/对话框/输入框
                    "peerAudioFlowing", "actuallyReceivingFrom", "showModernDialog", "styleInput",
                    # 2.70：Elevated 握手逐行解析 + 失败冷却改投屏兜底 + 后台保活静音音轨
                    "isUsable", "markUnavailable", "startKeepAliveAudio", "stopKeepAliveAudio",
                    # 2.71：本机声音采音改回投屏优先（REMOTE_SUBMIX 只兜底）+ 静音保活连续发 +
                    #       已开启域的设备在点对点卡片置灰不可操作
                    "applyChipEnabled", "AudioPlaybackCaptureConfiguration",
                    # 2.72：公域/私域点对点判据 + 主题原地重建 + 浮点混音限幅 + 手机自动化 +
                    #       无线调试免弹窗（自校准 / 真实输出路由 / 采集标记）
                    "Automation", "isPublicZonePeer", "localPublicZone", "RealOutput",
                    "calibrateElevated", "pumpFloat", "mixAgc", "runAutomationRules",
                    # 2.73：主题残留旧预设灯效色清理（手机按键跟随主题色）+ 非无线调试静音保留音量索引
                    "sanitizeFlowForAppliedTheme", "isPresetFlowPair",
                    # 2.75：采集本机声音先走应用内确认框（配对无线调试免弹窗 / 临时投屏）；
                    #       已配对优先 Elevated、IPv6 loopback 兜底；系统音量=0 → 送出增益 0
                    "showCapturePrompt", "proceedWithSystemProjection", "retrySenderNow",
                    # 2.76：私域只可邀请加入 / 域内不点对点广播 / 互为白名单自动接受 / 默认本设备出声
                    "zoneJoinSpeaker", "zoneInvite", "zoneTick",
                    # 2.77：手机端自动化只读 + 电脑发到手机导入 + 域页简洁图形化
                    "automation_share", "parseShareText", "mergeRules", "onAutomationsImported",
                    # 2.78：域激活不外放 / 音量键调送出增益 / Elevated 低音量补偿与 k 持久化
                    "hasElevatedCapture", "playbackAttributes", "elevated_atten_k",
                    "elevatedCalibDone", "maybeCalibrateElevated",
                    "volumeKeysControlSend", "adjustSendKeyVolume", "sendKeyVolume",
                    "setSendKeyVolume", "keyGainQ14",
                    # 2.79：K90 蓝牙 offload 下 REMOTE_SUBMIX 全零 → 蓝牙路由改走系统投屏授权
                    "mediaRouteBlocksElevated", "canUseElevatedForRoute", "zoneBtProjAsked",
                    # 2.80：无线调试配对持久化（三份密钥冗余 + 配对标记自动恢复 + adbd 端点缓存）
                    #       + 域内出声播放改走投屏授权采集（真实媒体音量键可控）
                    "elevated_adb_backup", "hasStored", "elevated_last_endpoint",
                    "needsProjectionForPlayback", "preferProjection",
                    # 2.81：Opus 静音门控不再丢帧（固定 20ms 一包，沿用既有 sendSilence/OPUS_PACKET_FRAMES 符号）
                    # 2.82：点对点/广播外放档改投屏采集（新判定与广播授权待办方法）
                    "sendWouldPlayOutLoud", "requestBroadcastWithPlayback",
                    # 2.83：Elevated 静音门控按源电平归一（新字段）
                    "elevatedNormGain",
                    # 2.84：审计修复（广播权限续走 + 权限待办字段）
                    "startBroadcastFlow", "pendingBroadcastAfterMic",
                    # 2.85：审计第二轮无新增手机符号（修复在电脑端 webui.py，手机端只升版本号）
                    # 2.86：审计第三轮无新增符号（Engine.releaseProjection 清 pendingBroadcastOn +
                    #       ElevatedAdb.openHelper 失败路径回滚 shell/socket/adb 连接）
                    # 2.87：审计第四轮 MixService 保活线程代数（字段 keepAliveGen）
                    # 2.88：Android 端本轮无代码改动，仅随 PC 2.54.28 升版（无新增符号）
                    # 2.89：Android 端仍无代码改动，仅随 PC 2.54.29 升版（无新增符号）
                    # 2.90：Android 端仍无代码改动，仅随 PC 2.54.30 升版（无新增符号）
                    # 2.91：Android 端仍无代码改动，仅随 PC 2.54.31 升版（无新增符号）
                    # 2.92：Android 端仍无代码改动，仅随 PC 2.54.32 升版（无新增符号）
                    # 2.93：Android 自动化新增 zone_request_join（与 PC 2.54.33 域/私域邀请联动）
                    "keepAliveGen",
                    # 2.94：连接指定 WiFi 自动化状态机/诊断 + 电脑→手机自动化直传确认与回执
                    "WifiAutomationTracker", "wifiAutomationStatusText",
                    "AutomationSharePolicy", "automation_share_ack", "acceptAutomationShare",
                    # 2.95：设置改页面 + 权限集中管理页
                    # 2.96：权限页简洁/详细 + 自动化/报官/诊断改页面
                    "openPermissionsPage", "buildSettingsPage", "rebuildPermissionsPage",
                    "projectionFromPermissions", "openUnknownAppSourcesSettings",
                    "buildSimplePermissionsPage", "openAutomationPage", "rebuildAutomationPage",
                    "openReportPage", "openDiagnosisPage",
                    # 2.97：自动化删除 + 无法运行原因解释
                    "automationRuleBlocker", "wifiAutomationNeedsLocation",
                    "confirmDeleteAutomation", "refreshAutomationIfActive",
                    # 2.102：权限页完整清单（自动授予基础权限逐项 + 不申请清单）
                    "buildAutoPermissionsSection",
                    # 2.103：可选后台链路小浮窗（设置开关/透明度/穿透）
                    # 2.106：手机浮窗位置可拖/四边吸附 + 横竖两排（不贴边隐藏）
                    "buildOverlaySettings", "openOverlayPermissionSettings", "overlayItems",
                    "setInteractive", "setHorizontal", "setDockPosition",
                    # 2.107：USB 网络共享/多网络出口绑定 + 同一设备多链路地址识别
                    "NetBind", "NetPick", "knownHosts",
                    # 2.108：域跨网段中继（成员名单/音频转发/originId 还原）
                    "zonePeers", "zone_relay_cmd", "handleZoneRelayLocked", "markAliveForRelay",
                    # 2.109：首次启动《使用须知》同意门禁 + 设置页完整长文《使用须知》
                    "UsageNotice", "usage_notice_accepted", "usage_notice_version",
                    "showUsageNoticeDialog", "buildUsageNoticeCard", "usageNoticeAccepted",
                    "1012968310", "HAOP2922@GMAIL.COM", "haop2922-ai/AudioMixing",
                    # 2.110：无 WiFi/USB/有线局域网时自动完整退出域 + 投屏手动关闭 + 通知按需可关
                    "takeZoneAutoExitMessage", "closeScreenShareByUser", "hasActiveWork",
                    "ACTION_RELEASE_PROJECTION", "zoneNetCallback",
                    # 2.111：通知停止后记录用户主动停止不再自动重启 + 自动化/远端自动收听按需拉起服务
                    "stoppedByUser", "markStoppedByUser", "isRunning",
                    # 2.112：域接收忽略点对点旧增益 + 死掉的域接收器自动重建 + 出声还原旧静音标记
                    "setIgnoreHostGain", "ignoreHostGain",
                    # 2.114：域按需下发，激活中的手机不再实时收各设备域音频
                    "isAndroidPeer",
                    # 2.114：审查第 9/10/4 条——更新服务并发上限、接收流上限明确拒绝、更新包签名核对
                    "rejectedClients", "REJECT_SSRC", "streamsRejected", "updatePackageSignerError",
                    # 2.115：全局域网断开自动停止点对点/广播 + 局域网恢复清除域旧提示
                    "takeP2pAutoStopMessage", "shouldStopP2pOnLanLoss", "shouldClearLanLostMessage",
                    "P2P_LAN_LOST_MESSAGE",
                    # 2.116：悬浮窗贴边隐藏小圆点 + 触摸/悬停弹出
                    "shouldHideAtEdge", "hiddenMetrics", "drawHiddenDots",
                    "expandTemporarily", "onHoverEvent",
                    # 2.118：域内激活/出声无线调试优先，无线调试不通时自动兜底系统投屏授权
                    "CapturePolicy", "zoneRequiresProjection",
                    "zoneAutoFallbackToProjection",
                    ]
PAYLOAD = ROOT / "tools/installer_payload/AudioMixing-手机版-v3.0.0.apk"
# 交付副本全部改为**带版本号**的文件名（用户实机装错过版本，第 6 条）。
# ★ v2.33（Q2 交付）：把桌面、面板 ui 目录、构建输出也纳入逐份哈希比对 ——
#   用户明确要求 APK 至少覆盖这六处，缺一处就可能在"扫码装 App"时发错包。
DESKTOP_APK = pathlib.Path.home() / "Desktop" / "AudioMixing-手机版-v3.0.0.apk"
DELIVERY_COPIES = [ROOT / "release/GOGO/AudioMixing-手机版-v3.0.0.apk",
                   ROOT / "release/AudioMixing-手机版-v3.0.0.apk",
                   PAYLOAD,
                   ROOT / "audiomixing/ui/AudioMixing-手机版-v3.0.0.apk",
                   DESKTOP_APK,
                   DEFAULT]

# ★ 2.101 安全加固：libadb-android 依赖清单会合并进存储/电话状态权限；本应用只用应用私有
#   目录，最终 APK 不得声明这些敏感权限（清单源文件用 tools:node="remove" 剔除）。
#   这里在交付门槛直接按二进制 AndroidManifest 字符串池做回归拦截，防止依赖升级再带回来。
FORBIDDEN_PERMISSIONS = [
    "android.permission.READ_EXTERNAL_STORAGE",
    "android.permission.WRITE_EXTERNAL_STORAGE",
    "android.permission.MANAGE_EXTERNAL_STORAGE",
    "android.permission.READ_MEDIA_IMAGES",
    "android.permission.READ_MEDIA_VIDEO",
    "android.permission.READ_MEDIA_AUDIO",
    "android.permission.ACCESS_MEDIA_LOCATION",
    "android.permission.READ_PHONE_STATE",
]

# ★ 2.103：权限页完整清单必须和最终 APK 完全一致。这里钉死唯一允许的 18 项系统权限
#   （10 项系统自动授予 + 7 项手动运行时/特殊权限 + 1 项可选悬浮窗特殊权限）；
#   多出任何一项（包括存储/电话状态/相机/通讯录/短信/后台定位等）或缺项都在 release 门禁 FAIL；
#   新增权限时必须同步权限页与文档再改这里。
ALLOWED_PERMISSIONS = frozenset({
    # 10 项安装时系统自动授予（普通权限）
    "android.permission.INTERNET",
    "android.permission.ACCESS_NETWORK_STATE",
    "android.permission.ACCESS_WIFI_STATE",
    "android.permission.CHANGE_WIFI_MULTICAST_STATE",
    "android.permission.MODIFY_AUDIO_SETTINGS",
    "android.permission.WAKE_LOCK",
    "android.permission.FOREGROUND_SERVICE",
    "android.permission.FOREGROUND_SERVICE_MEDIA_PLAYBACK",
    "android.permission.FOREGROUND_SERVICE_MICROPHONE",
    "android.permission.FOREGROUND_SERVICE_MEDIA_PROJECTION",
    # 7 项需要用户手动授权/允许（位置为 FINE + COARSE 两项）
    "android.permission.RECORD_AUDIO",
    "android.permission.ACCESS_FINE_LOCATION",
    "android.permission.ACCESS_COARSE_LOCATION",
    "android.permission.NEARBY_WIFI_DEVICES",
    "android.permission.POST_NOTIFICATIONS",
    "android.permission.REQUEST_IGNORE_BATTERY_OPTIMIZATIONS",
    "android.permission.REQUEST_INSTALL_PACKAGES",
    # 1 项可选特殊权限：后台链路小浮窗（设置里手动开关，默认关闭）
    "android.permission.SYSTEM_ALERT_WINDOW",
})

# 每个交付的类都要在这里 —— 漏掉一个，那个类整个丢了脚本也照样报 PASS
# （Diagnosis.java 是 task-6 的主要交付物，之前就漏在清单外）。
CLASSES = ["Proto", "Discovery", "AudioSend", "AudioRecv", "Engine", "MixService",
           "MainActivity", "Diagnosis", "OpusPcmDecoder", "OpusSoundEncoder",
           "OpusMediaCodecEncoder", "OpusPacketFrames", "OpusFeed", "OpusPacketSink",
           "HostGate", "Updater", "ApkProvider",
           # 2.65：NectarLink 式 Elevated（无线调试 shell 助手）免弹窗采音
           "ElevatedAdb", "ElevatedAudioHelper", "ElevatedShellContext", "ElevatedKey",
           # 2.66：通知栏配对码输入 + 无线调试自动静默升级
           "PairingReplyReceiver", "ElevatedPairingNotification",
           # 2.72：手机自动化 + 无线调试采音真实输出路由
           "Automation", "RealOutput",
           # 2.94：WiFi 自动化状态机 + 自动化直传冲突判定
           "WifiAutomationTracker", "AutomationSharePolicy",
           # 2.103：后台链路小浮窗
           "LinkOverlay",
           # 2.109：使用须知文本/键名
           "UsageNotice",
           # 2.117：Android 17 以前域内采音投屏策略
           "CapturePolicy"]
# 2.67：平板自适应（无新增类，只改 MainActivity 布局；清单保持全量）
WORDS = ["麦克风", "收听", "送声音", "详情", "设备", "正在", "局域网", "配对", "同一", "音量"]


def _manifest_has_version(apk: pathlib.Path, version: str) -> bool:
    """APK 清单里的 versionName 是不是指定值。

    APK 里的 AndroidManifest.xml 是二进制 AXML，字符串池通常按 UTF-16LE 存；
    为了兼容 UTF-8 池，两种编码都找。这样不依赖 aapt2（它在别人的机器上不一定有）。
    """
    try:
        raw = zipfile.ZipFile(apk).read("AndroidManifest.xml")
    except (KeyError, zipfile.BadZipFile, OSError):
        return False
    # ★ 2026-12-29：必须做整串边界匹配，不能用子串 —— versionName=2.120 包含 "2.12"，
    #   旧实现会把 2.120 误判成包含旧版本 2.12，导致旧包拦截测试假阳性。
    for enc, width in (("utf-16-le", 2), ("utf-8", 1)):
        needle = version.encode(enc)
        start = 0
        while True:
            i = raw.find(needle, start)
            if i < 0:
                break
            prev_char = raw[max(0, i - width):i].decode(enc, "ignore") if i >= width else ""
            nxt = raw[i + len(needle):i + len(needle) + width]
            next_char = nxt.decode(enc, "ignore") if len(nxt) == width else ""
            if (not prev_char or not (prev_char.isdigit() or prev_char == ".")) and \
                    (not next_char or not (next_char.isdigit() or next_char == ".")):
                return True
            start = i + len(needle)
    return False


def _manifest_has_text(apk: pathlib.Path, needle: str) -> bool:
    """二进制 AndroidManifest 的字符串池里有没有这段文本（UTF-16LE / UTF-8 都找）。"""
    try:
        raw = zipfile.ZipFile(apk).read("AndroidManifest.xml")
    except (KeyError, zipfile.BadZipFile, OSError):
        return False
    return (needle.encode("utf-16-le") in raw) or (needle.encode("utf-8") in raw)


def _manifest_permissions(apk: pathlib.Path) -> set[str]:
    """从二进制 AndroidManifest 字符串池提取实际声明的 android.permission.* 全集。"""
    try:
        raw = zipfile.ZipFile(apk).read("AndroidManifest.xml")
    except (KeyError, zipfile.BadZipFile, OSError):
        return set()
    pat = re.compile(r"android\.permission\.[A-Z0-9_]+")
    found: set[str] = set()
    for enc in ("utf-16-le", "utf-8"):
        found.update(pat.findall(raw.decode(enc, "ignore")))
    return found


def _sha256(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    args = [a for a in sys.argv[1:]]
    release = "--release" in args
    paths = [a for a in args if not a.startswith("--")]
    apk = pathlib.Path(paths[0]) if paths else (RELEASE_DEFAULT if release else DEFAULT)
    if not apk.is_file():
        print("找不到 APK: %s" % apk)
        return 2
    print("检查 %s（%.0f KB）%s" % (apk.name, apk.stat().st_size / 1024,
                                  "  [release 模式]" if release else ""))

    z = zipfile.ZipFile(apk)
    dex_files = sorted(n for n in z.namelist() if n.endswith(".dex"))
    print("\n== dex 文件 ==")
    for n in dex_files:
        print("   %-16s %8d 字节" % (n, z.getinfo(n).file_size))

    # 所有 dex 拼起来找 —— 只查 classes.dex 是查不到东西的（真代码可能在 classes2.dex）
    blob = b"".join(z.read(n) for n in dex_files)
    text = blob.decode("utf-8", "replace")

    print("\n== 每个交付的类都在吗（清单见 CLASSES）==")
    missing = 0
    for cls in CLASSES:
        ok = ("Lcom/audiomixing/app/%s;" % cls) in text
        if not ok:
            missing += 1
        print("   %-14s %s" % (cls, "✓" if ok else "✗ 缺失"))

    print("\n== 中文有没有被 encoding 坑弄乱 ==")
    cn = re.findall(r"[\u4e00-\u9fff][\u4e00-\u9fff，。·、！？0-9A-Za-z?]{1,40}", text)
    print("   dex 里的中文串共 %d 个" % len(cn))
    bad = 0
    for w in WORDS:
        ok = w in text
        if not ok:
            bad += 1
        print("   %-10s %s" % (w, "✓" if ok else "✗ 找不到"))
    # ★ 2.65：引入 libadb-android/BouncyCastle 后，dex 里二进制常量按 UTF-8 replace 解码会随机
    #   产生「拉丁扩展字符」片段，原来的 [\u00c0-\u00ff]{4,} 会误报。乱码的真实特征是
    #   UTF-8 被当 Latin-1 读出的「Ã/Â + 续字节」或连续问号，按这个判更准。
    garbled = any("???" in s for s in cn) or bool(re.search(r"[ÃÂ][\u0080-\u00ff]", text))
    print("   乱码特征（连续问号 / 连续拉丁扩展字符）:", "有 ✗" if garbled else "没有 ✓")
    print("   举例:", "、".join(dict.fromkeys(cn))[:180] or "（一个中文串都没有）")

    release_ok = True
    if release:
        print("\n== 交付门槛（release 模式）==")
        version_ok = _manifest_has_version(apk, REQUIRED_VERSION)
        print("   versionName == %s：%s" % (REQUIRED_VERSION, "✓" if version_ok else "✗ 不是交付版本"))
        release_ok = release_ok and version_ok
        symbols_ok = True
        for sym in REQUIRED_SYMBOLS:
            ok = sym in text
            print("   dex 含 %s：%s" % (sym, "✓" if ok else "✗ 缺失"))
            symbols_ok = symbols_ok and ok
        release_ok = release_ok and symbols_ok
        # ★ 2026-12-20：targetSdk 34 默认禁止明文 HTTP，2.51 局域网自动更新就是这样被拦的。
        cleartext_ok = _manifest_has_text(apk, "usesCleartextTraffic")
        print("   AndroidManifest 允许局域网明文 HTTP：%s"
              % ("✓" if cleartext_ok else "✗ 缺失（自动更新会被系统拦截）"))
        release_ok = release_ok and cleartext_ok
        leaked = [p for p in FORBIDDEN_PERMISSIONS if _manifest_has_text(apk, p)]
        print("   合并清单无存储/电话状态敏感权限：%s"
              % ("✓" if not leaked else "✗ 仍含 " + ", ".join(leaked)))
        release_ok = release_ok and not leaked
        actual_perms = _manifest_permissions(apk)
        extra_perms = sorted(actual_perms - ALLOWED_PERMISSIONS)
        missing_perms = sorted(ALLOWED_PERMISSIONS - actual_perms)
        perms_ok = not extra_perms and not missing_perms
        detail = ("✓ 与权限页 18 项完全一致" if perms_ok else
                  "✗ 多出 %s / 缺少 %s" % (extra_perms or "无", missing_perms or "无"))
        print("   APK 权限全集与权限页清单一致（18 项）：%s" % detail)
        release_ok = release_ok and perms_ok
        if not PAYLOAD.is_file():
            print("   installer payload：✗ 找不到 %s" % PAYLOAD)
            release_ok = False
        else:
            want = _sha256(PAYLOAD)
            print("   基准（installer payload）sha256 = %s" % want)
            for copy in [apk, *DELIVERY_COPIES]:
                if copy.resolve() == apk.resolve():
                    continue  # 被检查的就是这一份，不用再和自己比
                if not copy.is_file():
                    print("   %s：✗ 不存在" % copy)
                    release_ok = False
                    continue
                got = _sha256(copy)
                same = got == want
                print("   %s：%s %s" % (copy, "✓ 一致" if same else "✗ 不一致", got))
                release_ok = release_ok and same

    print("\n== 结论 ==")
    ok = missing == 0 and bad == 0 and not garbled and release_ok
    print("   类: %s   中文: %s   乱码: %s%s" % (
        "全在 ✓" if missing == 0 else "缺 %d 个 ✗" % missing,
        "正常 ✓" if bad == 0 else "有 %d 个找不到 ✗" % bad,
        "无 ✓" if not garbled else "有 ✗",
        "" if not release else "   交付门槛: %s" % ("全过 ✓" if release_ok else "有未过项 ✗")))
    print("   RESULT: " + ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
