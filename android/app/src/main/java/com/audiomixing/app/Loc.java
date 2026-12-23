package com.audiomixing.app;

import android.content.Context;
import android.content.SharedPreferences;
import android.content.res.Configuration;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;

/**
 * ★ 2026-12-14：界面多语言（中 / 英 / 日 / 韩）。
 *
 * <p>为什么用"中文原文做键"的字典，而不是 res/values-xx/strings.xml：
 * 这个 App 的界面全部是代码搭出来的（零依赖、没有 appcompat），文案散在几十个
 * build* 方法里。改成资源 id 要动上千处、还容易漏；用"原文 → 译文"的字典，
 * 只要在 {@code text()} / {@code setTextIfChanged()} 两个出口查一次，
 * 漏译的句子最差也就是显示中文，不会空白或崩。
 *
 * <p>语言默认跟随系统，用户在「⚙ 设置 → 语言」里选过就记住（SharedPreferences）。
 */
public final class Loc {

    private static final String SP = "am-prefs";
    private static final String KEY = "am-lang";
    private static final Map<String, String> EN = new HashMap<>();
    private static final Map<String, String> JA = new HashMap<>();
    private static final Map<String, String> KO = new HashMap<>();
    private static String lang = "zh";

    static {
        put(EN,
                "乐桥AUDIO MIXING 手机端", "乐桥AUDIO MIXING",
                "⚙ 设置", "⚙ Settings",
                "设置", "Settings",
                "关于", "About",
                "更多", "More",
                "停止", "Stop",
                "取消", "Cancel",
                "保存", "Save",
                "关闭", "Close",
                "完成", "Done",
                "知道了", "Got it",
                "添加", "Add",
                "复制", "Copy",
                "📋 复制", "📋 Copy",
                "当前：", "Now: ",
                "本机 ", "This device ",
                "本机", "This device",
                "对方", "Peer",
                "未知平台", "Unknown platform",
                "▾ 收起", "▾ Collapse",
                "✏️ 改名", "✏️ Rename",
                "✏️ 改本机名称", "✏️ Rename this device",
                "智连", "Auto-connect",
                "智连·广播中不可用", "Auto-connect unavailable while broadcasting",
                "广播模式不能和智连组合：智连只服务具名点对点", "Broadcast mode cannot be combined with Auto-connect: it only serves named peers",
                "搜索中…", "Searching…",
                "搜索中…（本机 1 台）", "Searching… (1 device here)",
                "正在搜索局域网里的设备…", "Searching for devices on the LAN…",
                "一直搜不到设备？先看上面那行自检：", "Never find any device? Check the self-test line above:",
                "还没手动添加。自动发现正常时不需要它。", "Nothing added manually yet. Not needed while auto-discovery works.",
                "还没收到它的心跳", "No heartbeat from it yet",
                "走 WiFi（推荐）", "Use Wi-Fi (recommended)",
                "走蓝牙（电脑去连）", "Use Bluetooth (PC connects)",
                "🔌 打开 USB 网络共享", "🔌 Enable USB tethering",
                "🥧 打开 USB 网络共享", "🥧 Enable USB tethering",
                "📡 频道状态", "📡 Channel status",
                "📢 广播我的声音", "📢 Broadcast my audio",
                "📻 听广播", "📻 Listen to broadcast",
                "🔊 本机声音", "🔊 Device audio",
                "🎤 麦克风", "🎤 Microphone",
                "🎧 收听", "🎧 Listen",
                "🚀 快速上手", "🚀 Quick start",
                "🚀 快速上手（30 秒）", "🚀 Quick start (30 s)",
                "🩺 诊断", "🩺 Diagnose",
                "🩺 诊断报告", "🩺 Diagnostic report",
                "📈 监控（只读）", "📈 Monitor (read-only)",
                "监控", "Monitor",
                "简洁", "Simple",
                "详细", "Detailed",
                "音质", "Quality",
                "点对点链路", "Peer link",
                "💾 保存端口", "💾 Save ports",
                "发现（自动找不到设备时）", "Discovery (when auto-find fails)",
                "发现端口设置（手机/电脑必须一致；保存后自动重启发现服务）", "Discovery port (must match the PC; the discovery service restarts after saving)",
                "音频端口：自动选择（信标里公布，电脑按它发过来），不需要手填。", "Audio port: chosen automatically and announced in the beacon; no manual entry.",
                "自动 = 有 USB 网络共享或网线就优先走有线，没插线才用 Wi-Fi。", "Auto = use USB tethering or Ethernet when available, Wi-Fi otherwise.",
                "自动发现靠组播/广播；有的路由器开了客户端隔离，手机就会一直 0 台。", "Auto-discovery uses multicast/broadcast; some routers enable client isolation and you stay at 0 devices.",
                "同一 Wi-Fi 下打开这个 App，设备会自己出现 —— 不用配对、不用房间号、不用扫码。\n", "Open this app on the same Wi-Fi and devices appear by themselves — no pairing, no room code, no QR.\n",
                "① 手机和电脑 / 另一台手机连同一个 Wi-Fi，打开 App —— 设备会自己出现，不用配对、不用扫码。\n", "① Phone and PC / another phone on the same Wi-Fi, open the app — devices appear automatically; no pairing, no QR.\n",
                "让另一台手机 / 电脑打开乐桥AUDIO MIXING，它就会自动出现在这里。", "Open 乐桥AUDIO MIXING on another phone/PC and it appears here automatically.",
                "别人在设备列表里看到的就是这个名字（下一个信标 2 秒内带出去）。\n", "This is the name others see in their device list (sent in the next beacon within 2 s).\n",
                "这台电脑也能用蓝牙接你的声音", "This PC can also take your audio over Bluetooth",
                "刚才那台电脑也能用蓝牙接你的声音", "That PC can also take your audio over Bluetooth",
                "它认得你 —— 你的手机名出现在这台电脑的蓝牙设备列表里。\n", "It knows you — your phone name shows up in this PC's Bluetooth list.\n",
                "静音档音量（只影响第 2 档；外放档永远乘系统媒体音量）", "Silent-mode volume (mode 2 only; speaker mode always uses system media volume)",
                "说明：静音档不再把系统媒体音量清零（清零会把 App 滑杆的位置", "Note: silent mode no longer zeroes system media volume (that would reset the app slider)",
                "静音档下：手机用 mute 保持不响；App / 音量键调多少，", "In silent mode: the phone stays mute; whatever you set with the app or volume keys,",
                "整段可以长按选中；点「复制」一键拷走。", "Long-press to select; tap Copy to take it all.",
                "普通 App 没有权限自己开关 USB 网络共享。插上线后可以在这里点一次；", "A normal app cannot toggle USB tethering by itself. After plugging in, tap here once;",
                "生成诊断报告失败：", "Failed to build the diagnostic report: ",
                "授权「附近的设备」", "Allow Nearby devices",
                "清空手动地址", "Clear manual addresses",
                "电脑上开着「广播我的声音」？直接点上面的「📻 听广播」就能听见 —— ", "Broadcasting on the PC? Just tap Listen to broadcast above — ",
                "自动跟随电脑：电脑按 CPU、丢包、接收卡顿决定档位，", "Follows the PC: it picks the tier from CPU, loss and receive stalls,",
                "这一档只看数字；要操作（收听 / 送声音 / 广播）点上面的「简洁」或「详细」。", "This view is read-only; to operate (listen / send / broadcast) switch to Simple or Detailed above.",
                "正在传输 本机 + ", "Transferring this device + ",
                "已连接", "Connected",
                "未连接", "Not connected",
                "连接中…", "Connecting…",
                "已停止", "Stopped",
                "正在播放", "Playing",
                "正在收听", "Listening",
                "正在广播", "Broadcasting",
                "已挂断", "Hung up",
                "等待中", "Waiting",
                "空闲", "Idle",
                "在线", "Online",
                "离线", "Offline",
                "出错了", "Something went wrong",
                "请稍候…", "Please wait…",
                "已保存", "Saved",
                "保存失败", "Save failed",
                "没有找到设备", "No devices found",
                "已断开", "Disconnected",
                "已连接上", "Connected",
                "语音", "Language",
                "乐桥AUDIO MIXING", "乐桥AUDIO MIXING",
                "乐桥AUDIO MIXING 诊断报告", "乐桥AUDIO MIXING diagnostic report",
                "乐桥AUDIO MIXING 正在运行", "乐桥AUDIO MIXING is running",
                "语言与主题", "Language & theme",
                "语言", "Language",
                "外观", "Appearance",
                "主题色", "Accent color",
                "跟随系统", "System",
                "亮色", "Light",
                "暗色", "Dark",
                "绿", "Green",
                "蓝", "Blue",
                "紫", "Purple",
                "橙", "Orange");
        put(JA,
                "乐桥AUDIO MIXING 手机端", "乐桥AUDIO MIXING スマホ版",
                "⚙ 设置", "⚙ 設定",
                "设置", "設定",
                "关于", "このアプリについて",
                "更多", "その他",
                "停止", "停止",
                "取消", "キャンセル",
                "保存", "保存",
                "关闭", "閉じる",
                "完成", "完了",
                "知道了", "了解",
                "添加", "追加",
                "复制", "コピー",
                "📋 复制", "📋 コピー",
                "当前：", "現在：",
                "本机 ", "この端末 ",
                "本机", "この端末",
                "对方", "相手",
                "未知平台", "不明なプラットフォーム",
                "▾ 收起", "▾ たたむ",
                "✏️ 改名", "✏️ 名前を変更",
                "✏️ 改本机名称", "✏️ この端末の名前を変更",
                "智连", "自動接続",
                "智连·广播中不可用", "ブロードキャスト中は自動接続できません",
                "广播模式不能和智连组合：智连只服务具名点对点", "ブロードキャストと自動接続は併用できません（自動接続は名前付きの相手専用）",
                "搜索中…", "検索中…",
                "搜索中…（本机 1 台）", "検索中…（この端末 1 台）",
                "正在搜索局域网里的设备…", "LAN 上のデバイスを検索中…",
                "一直搜不到设备？先看上面那行自检：", "デバイスが見つからない？上の自己診断を見てください：",
                "还没手动添加。自动发现正常时不需要它。", "手動追加はまだありません。自動検出が正常なら不要です。",
                "还没收到它的心跳", "まだハートビートがありません",
                "走 WiFi（推荐）", "Wi-Fi を使う（推奨）",
                "走蓝牙（电脑去连）", "Bluetooth を使う（PC から接続）",
                "🔌 打开 USB 网络共享", "🔌 USB テザリングを有効化",
                "🥧 打开 USB 网络共享", "🥧 USB テザリングを有効化",
                "📡 频道状态", "📡 チャンネル状態",
                "📢 广播我的声音", "📢 自分の音をブロードキャスト",
                "📻 听广播", "📻 ブロードキャストを聴く",
                "🔊 本机声音", "🔊 この端末の音",
                "🎤 麦克风", "🎤 マイク",
                "🎧 收听", "🎧 受信",
                "🚀 快速上手", "🚀 クイックスタート",
                "🚀 快速上手（30 秒）", "🚀 クイックスタート（30 秒）",
                "🩺 诊断", "🩺 診断",
                "🩺 诊断报告", "🩺 診断レポート",
                "📈 监控（只读）", "📈 モニター（読み取り専用）",
                "监控", "モニター",
                "简洁", "シンプル",
                "详细", "詳細",
                "音质", "音質",
                "点对点链路", "P2P リンク",
                "💾 保存端口", "💾 ポートを保存",
                "发现（自动找不到设备时）", "検出（自動で見つからない時）",
                "发现端口设置（手机/电脑必须一致；保存后自动重启发现服务）", "検出ポート（PC と一致必須。保存後に検出サービスを再起動）",
                "音频端口：自动选择（信标里公布，电脑按它发过来），不需要手填。", "音声ポート：自動選択（ビーコンで通知）。手入力は不要です。",
                "自动 = 有 USB 网络共享或网线就优先走有线，没插线才用 Wi-Fi。", "自動 = USB テザリングか有線があれば有線、なければ Wi-Fi。",
                "自动发现靠组播/广播；有的路由器开了客户端隔离，手机就会一直 0 台。", "自動検出はマルチキャスト/ブロードキャストを使用。ルーターのクライアント分離で 0 台のままになることがあります。",
                "同一 Wi-Fi 下打开这个 App，设备会自己出现 —— 不用配对、不用房间号、不用扫码。\n", "同じ Wi-Fi でこのアプリを開けばデバイスが自動で現れます。ペアリング・ルーム番号・QR は不要。\n",
                "① 手机和电脑 / 另一台手机连同一个 Wi-Fi，打开 App —— 设备会自己出现，不用配对、不用扫码。\n", "① スマホと PC / 別のスマホを同じ Wi-Fi につなぎ、アプリを開く — デバイスは自動で表示。ペアリングも QR も不要。\n",
                "让另一台手机 / 电脑打开乐桥AUDIO MIXING，它就会自动出现在这里。", "別のスマホ / PC で 乐桥AUDIO MIXING を開けば、ここに自動で表示されます。",
                "别人在设备列表里看到的就是这个名字（下一个信标 2 秒内带出去）。\n", "他の人のデバイス一覧に表示される名前です（次のビーコンで 2 秒以内に送信）。\n",
                "这台电脑也能用蓝牙接你的声音", "この PC は Bluetooth でも音を受け取れます",
                "刚才那台电脑也能用蓝牙接你的声音", "その PC は Bluetooth でも音を受け取れます",
                "它认得你 —— 你的手机名出现在这台电脑的蓝牙设备列表里。\n", "あなたを認識しています — スマホ名がこの PC の Bluetooth 一覧に出ます。\n",
                "静音档音量（只影响第 2 档；外放档永远乘系统媒体音量）", "無音モード音量（モード 2 のみ。外放モードは常にシステムのメディア音量）",
                "说明：静音档不再把系统媒体音量清零（清零会把 App 滑杆的位置", "説明：無音モードはシステムのメディア音量を 0 にしません（0 にするとアプリのスライダー位置が",
                "静音档下：手机用 mute 保持不响；App / 音量键调多少，", "無音モード：スマホは mute のまま。アプリや音量キーで設定した値が",
                "整段可以长按选中；点「复制」一键拷走。", "長押しで選択できます。「コピー」で一括コピー。",
                "普通 App 没有权限自己开关 USB 网络共享。插上线后可以在这里点一次；", "通常のアプリは USB テザリングを自分で切り替えられません。接続後にここを一度タップ；",
                "生成诊断报告失败：", "診断レポートの生成に失敗：",
                "授权「附近的设备」", "「付近のデバイス」を許可",
                "清空手动地址", "手動アドレスを消去",
                "电脑上开着「广播我的声音」？直接点上面的「📻 听广播」就能听见 —— ", "PC で「自分の音をブロードキャスト」中なら、上の「📻 ブロードキャストを聴く」で聞けます — ",
                "自动跟随电脑：电脑按 CPU、丢包、接收卡顿决定档位，", "PC に追従：PC が CPU・パケット損失・受信の詰まりで段階を決定。",
                "这一档只看数字；要操作（收听 / 送声音 / 广播）点上面的「简洁」或「详细」。", "この表示は閲覧のみ。操作（受信 / 送信 / ブロードキャスト）は上の「シンプル」か「詳細」へ。",
                "正在传输 本机 + ", "転送中 この端末 + ",
                "已连接", "接続済み",
                "未连接", "未接続",
                "连接中…", "接続中…",
                "已停止", "停止しました",
                "正在播放", "再生中",
                "正在收听", "受信中",
                "正在广播", "ブロードキャスト中",
                "已挂断", "切断済み",
                "等待中", "待機中",
                "空闲", "待機",
                "在线", "オンライン",
                "离线", "オフライン",
                "出错了", "エラーが発生しました",
                "请稍候…", "お待ちください…",
                "已保存", "保存しました",
                "保存失败", "保存に失敗",
                "没有找到设备", "デバイスが見つかりません",
                "已断开", "切断しました",
                "已连接上", "接続しました",
                "语音", "言語",
                "乐桥AUDIO MIXING", "乐桥AUDIO MIXING",
                "乐桥AUDIO MIXING 诊断报告", "乐桥AUDIO MIXING 診断レポート",
                "乐桥AUDIO MIXING 正在运行", "乐桥AUDIO MIXING 実行中",
                "语言与主题", "言語とテーマ",
                "语言", "言語",
                "外观", "外観",
                "主题色", "テーマ色",
                "跟随系统", "システムに従う",
                "亮色", "ライト",
                "暗色", "ダーク",
                "绿", "緑",
                "蓝", "青",
                "紫", "紫",
                "橙", "橙");
        put(KO,
                "乐桥AUDIO MIXING 手机端", "乐桥AUDIO MIXING 휴대폰",
                "⚙ 设置", "⚙ 설정",
                "设置", "설정",
                "关于", "정보",
                "更多", "더 보기",
                "停止", "중지",
                "取消", "취소",
                "保存", "저장",
                "关闭", "닫기",
                "完成", "완료",
                "知道了", "확인",
                "添加", "추가",
                "复制", "복사",
                "📋 复制", "📋 복사",
                "当前：", "현재: ",
                "本机 ", "이 기기 ",
                "本机", "이 기기",
                "对方", "상대",
                "未知平台", "알 수 없는 플랫폼",
                "▾ 收起", "▾ 접기",
                "✏️ 改名", "✏️ 이름 변경",
                "✏️ 改本机名称", "✏️ 이 기기 이름 변경",
                "智连", "자동 연결",
                "智连·广播中不可用", "브로드캐스트 중에는 자동 연결 불가",
                "广播模式不能和智连组合：智连只服务具名点对点", "브로드캐스트와 자동 연결은 함께 쓸 수 없습니다(자동 연결은 지정한 상대 전용)",
                "搜索中…", "검색 중…",
                "搜索中…（本机 1 台）", "검색 중…(이 기기 1대)",
                "正在搜索局域网里的设备…", "LAN의 장치를 검색하는 중…",
                "一直搜不到设备？先看上面那行自检：", "장치가 안 보이나요? 위의 자체 점검을 보세요:",
                "还没手动添加。自动发现正常时不需要它。", "수동 추가 없음. 자동 검색이 정상이면 필요 없습니다.",
                "还没收到它的心跳", "아직 하트비트가 없습니다",
                "走 WiFi（推荐）", "Wi-Fi 사용(권장)",
                "走蓝牙（电脑去连）", "블루투스 사용(PC가 연결)",
                "🔌 打开 USB 网络共享", "🔌 USB 테더링 켜기",
                "🥧 打开 USB 网络共享", "🥧 USB 테더링 켜기",
                "📡 频道状态", "📡 채널 상태",
                "📢 广播我的声音", "📢 내 소리 브로드캐스트",
                "📻 听广播", "📻 브로드캐스트 듣기",
                "🔊 本机声音", "🔊 이 기기의 소리",
                "🎤 麦克风", "🎤 마이크",
                "🎧 收听", "🎧 듣기",
                "🚀 快速上手", "🚀 빠른 시작",
                "🚀 快速上手（30 秒）", "🚀 빠른 시작(30초)",
                "🩺 诊断", "🩺 진단",
                "🩺 诊断报告", "🩺 진단 보고서",
                "📈 监控（只读）", "📈 모니터(읽기 전용)",
                "监控", "모니터",
                "简洁", "간단",
                "详细", "상세",
                "音质", "음질",
                "点对点链路", "P2P 링크",
                "💾 保存端口", "💾 포트 저장",
                "发现（自动找不到设备时）", "검색(자동으로 못 찾을 때)",
                "发现端口设置（手机/电脑必须一致；保存后自动重启发现服务）", "검색 포트(PC와 동일해야 함, 저장 후 검색 서비스 재시작)",
                "音频端口：自动选择（信标里公布，电脑按它发过来），不需要手填。", "오디오 포트: 자동 선택되어 비콘으로 공지됩니다. 직접 입력 불필요.",
                "自动 = 有 USB 网络共享或网线就优先走有线，没插线才用 Wi-Fi。", "자동 = USB 테더링이나 유선이 있으면 유선, 없으면 Wi-Fi.",
                "自动发现靠组播/广播；有的路由器开了客户端隔离，手机就会一直 0 台。", "자동 검색은 멀티캐스트/브로드캐스트를 사용합니다. 공유기의 클라이언트 격리 때문에 0대로 남을 수 있습니다.",
                "同一 Wi-Fi 下打开这个 App，设备会自己出现 —— 不用配对、不用房间号、不用扫码。\n", "같은 Wi-Fi에서 이 앱을 열면 장치가 자동으로 나타납니다. 페어링, 방 번호, QR 불필요.\n",
                "① 手机和电脑 / 另一台手机连同一个 Wi-Fi，打开 App —— 设备会自己出现，不用配对、不用扫码。\n", "① 휴대폰과 PC / 다른 휴대폰을 같은 Wi-Fi에 연결하고 앱을 여세요 — 장치가 자동으로 나타납니다. 페어링, QR 불필요.\n",
                "让另一台手机 / 电脑打开乐桥AUDIO MIXING，它就会自动出现在这里。", "다른 휴대폰/PC에서 乐桥AUDIO MIXING를 열면 여기에 자동으로 나타납니다.",
                "别人在设备列表里看到的就是这个名字（下一个信标 2 秒内带出去）。\n", "다른 사람의 장치 목록에 보이는 이름입니다(다음 비콘으로 2초 이내 전송).\n",
                "这台电脑也能用蓝牙接你的声音", "이 PC는 블루투스로도 소리를 받을 수 있습니다",
                "刚才那台电脑也能用蓝牙接你的声音", "그 PC는 블루투스로도 소리를 받을 수 있습니다",
                "它认得你 —— 你的手机名出现在这台电脑的蓝牙设备列表里。\n", "당신을 인식했습니다 — 휴대폰 이름이 이 PC의 블루투스 목록에 나타납니다.\n",
                "静音档音量（只影响第 2 档；外放档永远乘系统媒体音量）", "무음 모드 볼륨(모드 2만, 외부 재생 모드는 항상 시스템 미디어 볼륨)",
                "说明：静音档不再把系统媒体音量清零（清零会把 App 滑杆的位置", "설명: 무음 모드는 시스템 미디어 볼륨을 0으로 만들지 않습니다(0으로 만들면 앱 슬라이더 위치가",
                "静音档下：手机用 mute 保持不响；App / 音量键调多少，", "무음 모드: 휴대폰은 무음 유지. 앱이나 볼륨 키로 설정한 값이",
                "整段可以长按选中；点「复制」一键拷走。", "길게 눌러 선택하고 '복사'로 한 번에 복사하세요.",
                "普通 App 没有权限自己开关 USB 网络共享。插上线后可以在这里点一次；", "일반 앱은 USB 테더링을 직접 켤 수 없습니다. 연결 후 여기서 한 번 누르세요;",
                "生成诊断报告失败：", "진단 보고서 생성 실패: ",
                "授权「附近的设备」", "'주변 기기' 권한 허용",
                "清空手动地址", "수동 주소 지우기",
                "电脑上开着「广播我的声音」？直接点上面的「📻 听广播」就能听见 —— ", "PC에서 '내 소리 브로드캐스트' 중이라면 위의 '📻 브로드캐스트 듣기'를 누르세요 — ",
                "自动跟随电脑：电脑按 CPU、丢包、接收卡顿决定档位，", "PC를 따름: PC가 CPU, 패킷 손실, 수신 지연으로 단계를 결정.",
                "这一档只看数字；要操作（收听 / 送声音 / 广播）点上面的「简洁」或「详细」。", "이 화면은 보기 전용입니다. 조작(듣기/보내기/브로드캐스트)은 위의 '간단'이나 '상세'로 전환하세요.",
                "正在传输 本机 + ", "전송 중 이 기기 + ",
                "已连接", "연결됨",
                "未连接", "연결되지 않음",
                "连接中…", "연결 중…",
                "已停止", "중지됨",
                "正在播放", "재생 중",
                "正在收听", "듣는 중",
                "正在广播", "브로드캐스트 중",
                "已挂断", "연결 해제됨",
                "等待中", "대기 중",
                "空闲", "대기",
                "在线", "온라인",
                "离线", "오프라인",
                "出错了", "오류가 발생했습니다",
                "请稍候…", "잠시만 기다려 주세요…",
                "已保存", "저장했습니다",
                "保存失败", "저장 실패",
                "没有找到设备", "장치를 찾지 못했습니다",
                "已断开", "연결 해제됨",
                "已连接上", "연결되었습니다",
                "语音", "언어",
                "乐桥AUDIO MIXING", "乐桥AUDIO MIXING",
                "乐桥AUDIO MIXING 诊断报告", "乐桥AUDIO MIXING 진단 보고서",
                "乐桥AUDIO MIXING 正在运行", "乐桥AUDIO MIXING 실행 중",
                "语言与主题", "언어 및 테마",
                "语言", "언어",
                "外观", "화면",
                "主题色", "테마 색",
                "跟随系统", "시스템 설정",
                "亮色", "밝게",
                "暗色", "어둡게",
                "绿", "초록",
                "蓝", "파랑",
                "紫", "보라",
                "橙", "주황");
    }

    /** ★ 2026-12-15：后台常驻相关文案（设置页新增的卡片）。 */
    static {
        put(EN,
                "后台常驻", "Background",
                "已允许后台常驻：切后台/锁屏后继续传输", "Background allowed: keeps transferring after you switch away or lock the screen",
                "系统可能限制后台传输：切后台/锁屏后可能停止", "The system may restrict background transfer: it can stop after you switch away or lock the screen",
                "从最近任务里划掉本应用会停止传输；按 Home 或锁屏不受影响。", "Swiping this app away from Recents stops the transfer; Home or locking the screen does not.",
                "允许后台常驻", "Allow background",
                "打开电池优化设置", "Open battery settings",
                "打不开系统电池设置：", "Cannot open battery settings: "
        );
        put(JA,
                "后台常驻", "バックグラウンド",
                "已允许后台常驻：切后台/锁屏后继续传输", "バックグラウンド許可済み：画面を離れてもロックしても転送を続けます",
                "系统可能限制后台传输：切后台/锁屏后可能停止", "システムがバックグラウンド転送を制限する可能性があります（画面を離れる/ロックで停止することがあります）",
                "从最近任务里划掉本应用会停止传输；按 Home 或锁屏不受影响。", "最近タスクからこのアプリを消すと転送は止まります。ホームキーや画面ロックでは止まりません。",
                "允许后台常驻", "バックグラウンドを許可",
                "打开电池优化设置", "バッテリー設定を開く",
                "打不开系统电池设置：", "システムのバッテリー設定を開けません："
        );
        put(KO,
                "后台常驻", "백그라운드",
                "已允许后台常驻：切后台/锁屏后继续传输", "백그라운드 허용됨: 화면을 전환하거나 잠가도 계속 전송합니다",
                "系统可能限制后台传输：切后台/锁屏后可能停止", "시스템이 백그라운드 전송을 제한할 수 있습니다(화면 전환/잠금 시 중지될 수 있음)",
                "从最近任务里划掉本应用会停止传输；按 Home 或锁屏不受影响。", "최근 작업에서 이 앱을 지우면 전송이 중지됩니다. 홈 키나 화면 잠금은 영향 없습니다.",
                "允许后台常驻", "백그라운드 허용",
                "打开电池优化设置", "배터리 설정 열기",
                "打不开系统电池设置：", "시스템 배터리 설정을 열 수 없습니다: "
        );
    }

    private Loc() {
    }

    private static void put(Map<String, String> m, String... kv) {
        for (int i = 0; i + 1 < kv.length; i += 2) {
            m.put(kv[i], kv[i + 1]);
        }
    }

    /** 按系统语言猜一个；zh / en / ja / ko 之外的都落到英文。 */
    public static String systemLang() {
        String l = Locale.getDefault().getLanguage();
        if (l == null) {
            return "en";
        }
        l = l.toLowerCase(Locale.ROOT);
        if (l.startsWith("zh")) {
            return "zh";
        }
        if (l.startsWith("ja")) {
            return "ja";
        }
        if (l.startsWith("ko")) {
            return "ko";
        }
        return "en";
    }

    public static void load(Context c) {
        String saved = "";
        try {
            saved = c.getSharedPreferences(SP, Context.MODE_PRIVATE).getString(KEY, "");
        } catch (Exception ignored) {
        }
        lang = normalized(saved);
    }

    private static String normalized(String code) {
        if ("zh".equals(code) || "en".equals(code) || "ja".equals(code) || "ko".equals(code)) {
            return code;
        }
        return systemLang();
    }

    public static String lang() {
        return lang;
    }

    public static boolean isZh() {
        return "zh".equals(lang);
    }

    public static void setLang(Context c, String code) {
        lang = normalized(code);
        try {
            SharedPreferences.Editor e = c.getSharedPreferences(SP, Context.MODE_PRIVATE).edit();
            e.putString(KEY, lang).apply();
        } catch (Exception ignored) {
        }
    }

    /** 查字典；没译文的原样返回（宁可显示中文，也不要空白）。 */
    public static String tr(String s) {
        if (s == null || s.isEmpty() || "zh".equals(lang)) {
            return s;
        }
        Map<String, String> m = "ja".equals(lang) ? JA : ("ko".equals(lang) ? KO : EN);
        String v = m.get(s);
        if (v == null) {
            v = m.get(s.trim());
        }
        return v == null ? s : v;
    }

    /** logo 方块里的那个字：中文用「乐」，其它语言用 Y。 */
    public static String brandMark() {
        return isZh() ? "乐" : "Y";
    }

    /** 界面上按钮文字用的语言名（各自用母语写，切错了也认得出来）。 */
    public static String langName(String code) {
        if ("en".equals(code)) {
            return "English";
        }
        if ("ja".equals(code)) {
            return "日本語";
        }
        if ("ko".equals(code)) {
            return "한국어";
        }
        return "中文";
    }

    /** 供 Palette 判断是否跟随系统深色：用户手动选过亮/暗就以手动为准。 */
    public static boolean systemNight(Context c) {
        try {
            int m = c.getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK;
            return m == Configuration.UI_MODE_NIGHT_YES;
        } catch (Exception e) {
            return true;
        }
    }
}
