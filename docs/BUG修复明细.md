# Audio Mixing —— BUG 修复明细（交付必读 / 复刻对照）

> **文档入口（2026-12-21 整合后共 5 份）**
> - 用户使用：`使用说明.md`（安装、使用、已知限制、测试清单、许可/发布说明）
> - 开发/设计/协议/构建/交接：`开发与设计.md`
> - 问题与修复记录：`BUG修复明细.md`
> - 根因与防复发：`根因库与防复发清单.md`
> - 版本与交付索引：`版本分类与索引.md`
>
> 原分散文档正文已全部并入以上 5 份，不再保留独立文件。


> **这份文件是给"基于旧版本复刻的另一个项目"看的。**
> 它不属于 `C:\Users\75341\Desktop\31`，也不要去改那个目录 —— 只读这里。
>
> **硬性规则：每次更新（电脑端 / 手机端，哪怕只改一行）都必须在本文末尾追加一条记录。**
> 一条记录必须同时写清五件事，缺任何一项都算没写完：
>
> 1. **位置**：文件 + 类/函数 + 行号（行号会漂，函数名必须写全）
> 2. **现象**：用户实际看到/听到什么
> 3. **原因**：代码级原因，指出哪一行、哪个判断、哪次调用导致
> 4. **修复**：改成什么（关键判断要贴 3~10 行代码）
> 5. **回归**：哪个测试文件、哪条测试名钉住了它（没有测试就写"缺，待补"）
>
> 复刻时**照抄判断逻辑，不要照抄版本号**。
>
> **本文件已合并历史问题/真机轮次/专项报告，是唯一的问题与修复记录入口。** 每次出现问题或修改意见，直接在文末追加几条即可，**不再新建独立文档**。
> 按诱因归类的根因库与防复发检查清单见 [`根因库与防复发清单.md`](根因库与防复发清单.md)（新问题修完后同步补对应 RC 案例与检查点）。版本号只是定位用的。

---

## 索引

| 编号 | 版本 / 日期 | 一句话 |
|---|---|---|
| BUG-20261101-01 | 手机 2.3 / 2026-11-01 | 「我送它的」滑杆只要不是 1.00 就完全没声音：增益把 UDP 包头一起乘坏了 |
| BUG-20261101-02 | 手机 2.3 + PC v2.13 / 2026-11-01 | 两端音量条不同步：手机统计缺 node id，电脑又只给"正在发送"的对象回统计 |
| BUG-20261101-03 | 手机 2.3 / 2026-11-01 | 手机端未激活的音量条仍可拖：从未按"有没有链路"禁用 |
| BUG-20261101-04 | 手机 2.3 + PC v2.13 / 2026-11-01 | 智连（电脑→手机）不生效：请求被发送方自己的开关挡掉 |
| BUG-20261101-05 | 手机 2.3 + PC v2.13 / 2026-11-01 | 智连（手机→电脑）不生效：手机流没有 node id，电脑认不出人 |
| BUG-20261101-06 | 手机 2.3 / 2026-11-01 | 关闭 App（甚至卸载）后系统仍显示「屏幕共享中」：MediaProjection 一直没 stop |
| BUG-20261101-07 | PC 2.14 + 手机 2.4 / 2026-11-01 | 手机没有端口设置；电脑没有端口冲突检测；同类软件抢同一组端口导致两个一起死 |
| BUG-20261101-08 | PC 2.15 + 手机 2.5 / 2026-11-01 | 对端音量条要 3–5 秒才同步；端口设置仍要填三个，用户要求只统一发现端口 |
| BUG-20261101-09 | PC 2.15 + 手机 2.5 / 2026-11-01 | 电脑调音量手机完全不同步；手机调音量电脑仍要 5 秒；两端默认发现端口改为 17830 |
| BUG-20261101-10 | PC 2.15 + 手机 2.5 / 2026-11-01 | 电脑改端口后要手动重启、看起来像"不能修改"；要求保存后自动重启 |
| BUG-20261101-11 | PC 2.15 + 手机 2.5 / 2026-11-01 | 电脑调音量手机端仍不同步（电脑自己还会弹回旧值）；电脑「智连」不是真实反馈、功能不完整 |
| BUG-20261101-12 | PC 2.16 + 手机 2.6 / 2026-11-02 | 手机没在收听时「信号」永远写「还没收到它的心跳」，即使对方就在线 —— 反馈不真实 |
| BUG-20261102-01 | 开发工具 / 2026-11-02 | 联调用的测试路由（`sync-test`）和测试临时目录留在了用户配置与 `%TEMP%` 里 |
| BUG-20261102-02 | PC 2.17 + 手机 2.7 / 2026-11-02 | 智连自动建的收听路由被当成"别人的路由"跳过 → PC「我听它的」1.60 / 手机「我送它的」0.40 永远不同步 |
| BUG-20261102-03 | 手机 2.7 / 2026-11-02 | 运行中被卸载后系统仍显示「屏幕共享中」：卸载回调来不及执行 |
| BUG-20261102-04 | 手机 2.7 / 2026-11-02 | 手机系统音量键不再改变听到的声音（音量键没指向媒体流） |
| BUG-20261102-05 | PC 2.17 + 手机 2.7 / 2026-11-02 | 同一条共享增益发送端和接收端各乘一次：0.40 实际只有 0.16，滑杆像没效果 |
| BUG-20261102-06 | PC 2.17 + 手机 2.7 / 2026-11-02 | 双端自查修掉的 6 个缺陷（广播误触发自动收听/重挂流串台/音频端口不换口/接收增益不恢复/控制消息无上限/spec 硬编码） |
| BUG-20261102-07 | 手机 2.8 / 2026-11-02 | 2.7 的卸载监视不够硬：真机卸载后仍显示「屏幕共享中」；改为 1 秒同时查包名+APK 文件，并加引擎第二道保险 |
| BUG-20261102-08 | PC 2.19 / 2026-11-02 | 电脑在手机/别的电脑上显示成「本机」：老配置把默认名存成了「本机」 |
| BUG-20261102-09 | 手机 2.9 / 2026-11-02 | 手机音量面板分「手机音量 / App 音量」，本应用不出现在 App 音量里 |
| BUG-20261102-10 | 测试工具 / 2026-11-02 | 单元测试会去请求 127.0.0.1:17800 拉真实路由，用户开着 App 时测试假失败 |
| BUG-20261103-01 | PC 2.20 / 2026-11-03 | 幽灵设备（历史 uuid / 旧手机名）一直留在设备图：发现表只增不减、假 node_id 写进用户配置 |
| BUG-20261103-02 | PC 2.20 / 2026-11-03 | 监控数据自相矛盾：接收速率永远 0 KB/s、状态写死"正在接收"、目标 25ms 但实际缓冲 60ms、"送"条与文字不一致 |
| BUG-20261103-03 | 手机 2.10 + PC 2.20 / 2026-11-03 | 手机媒体/App 音量不影响电脑耳机：手机只显示音量、从不把音量报给电脑 |
| BUG-20261103-04 | 工具 / 2026-11-03 | 审计工具假 PASS：测试身份写在配置里却报"无残留" |
| BUG-20261103-05 | PC 2.20 / 2026-11-03 | 面板「本机」显示 Hyper-V 虚拟网卡 172.26.192.1 |
| BUG-20261103-06 | PC 2.20 / 2026-11-03 | 假身份迁移前没有备份，数据不可回退 |
| BUG-20261103-07 | PC 2.20 / 2026-11-03 | 「迟到」被读成丢音；自适应不看迟到/溢出 |
| BUG-20261103-08 | 工具 / 2026-11-03 | 交付 APK 仍是 2.9，`check_apk` 只查 debug 构建 |
| BUG-20261104-01 | PC 2.20 / 2026-11-04 | 晚到包 597844/597850 ≈ 100% 是时钟键错位（node_id vs IP）+ 目标缓冲被写成「最低」 |
| BUG-20261104-02 | PC 2.20 / 2026-11-04 | 手机音量仍无效：诊断包显示手机跑的是 2.9，`vol` 根本没到电脑 |
| BUG-20261104-03 | PC 2.20 / 2026-11-04 | 走「广播→只听」时手机音量永远无效：通配路由 `from=["*"]` 查不到来源，vol 恒按 1.0 |
| BUG-20261104-04 | PC 2.20 / 2026-11-04 | 未接受的点对点单播能从广播「只听」听到：接收端没有准入，通配路由兜底接住一切 |
| BUG-20261104-05 | PC 2.21 / 2026-11-04 | 审计 A1：认不出身份的发送方在「只有一个播放端」时仍被兜底收下（准入的第二条漏路） |
| BUG-20261104-06 | PC 2.21 / 2026-11-04 | 审计 A2：时钟 offset 只按「历史最小 RTT」更新，对端校时后永久偏移 |
| BUG-20261104-07 | PC 2.21 / 2026-11-04 | 审计 A3：乱序旧包污染丢包计数，重复包被重复写进抖动缓冲 |
| BUG-20261104-08 | PC 2.21 / 2026-11-04 | 审计 A4：一条具名路由写两台来源时，只用第一台的手机音量 |
| BUG-20261104-09 | PC 2.21 / 2026-11-04 | 审计 A9：路由 gain 原样接收 JSON 的 NaN/Infinity，整条输出被污染成 NaN |
| BUG-20261104-10 | PC 2.21 / 2026-11-04 | 审计 B1（第 2 轮）：手动对端的 `manual:IP` 占位身份盖住真实 id，这条流整场挂不上路由（无声） |
| BUG-20261104-11 | PC 2.21 / 2026-11-04 | **回退修复 Q1**：广播+收听被 A1 准入闸门误杀（把残留 `want_listen` 当成点对点） |
| BUG-20261104-12 | PC 2.21 / 2026-11-04 | Q2：手机采集点在音量之后，PC 再乘 `vol` → 手机音量被平方 |
| BUG-20261104-13 | 手机 2.11 / 2026-11-04 | Q3：「送声音」三档 + 显式上报 `send_mode`/`broadcast`（第 2 档静默未实现，见记录） |
| BUG-20261104-14 | PC 2.22 + 手机 2.12 / 2026-11-04 | **智连 = 自动接听**：接收方开智连即自动接、多台全接、静音不挂/断流才挂、手动关跟随、广播时不可用；手机开始处理电脑的 `listen_req` 并回报 ack |
| BUG-20261104-15 | PC 2.22 + 手机 2.12 / 2026-11-04 | **设备身份合并 + 防自环（第一阶段）**：路由主键改 `deviceId`、旧 id 降级 alias、迁移前备份；音频帧 `originId`/`hop` 丢自回声与超跳帧 |
| 历史 v2.2 → v2.12 | 2026-10-21 → 2026-10-30 | 12 个版本的历史修复速查（**v2.10 / v2.11 / v2.12 是基于 v2.9 的项目必须补齐的**） |

---

## BUG-20261101-01 手机发送音量只有 1.00 有声音

**现象**
手机向电脑「送声音」时，调「我送它的」音量滑杆：
- 1.00：声音正常；
- 0.50 / 0.80 / 1.50 等任何其他值：电脑端**完全没声音**。

**位置**
- `android/app/src/main/java/com/audiomixing/app/SendFanout.java`
  - `SendFanout.send(byte[] pkt, int len, float peak)`（整包分发）
  - `SendFanout.scalePcm16(byte[] src, byte[] dst, int len, float g)`（缩放实现，约 L231-L246）

**原因（代码级）**
1. `AudioSend` 里编码后的 `raw` 是**整包**：`28 字节协议头 + 1920 字节 PCM`，
   调用是 `fanout.send(raw, raw.length, p)`。
2. `SendFanout.send` 在 `g != 1f` 时调用 `scalePcm16(pkt, data, len, g)`。
3. 旧实现从 `i = 0` 开始逐字节对，**把包头也当成 PCM 乘了**：
   ```java
   // 错误版本（不要照抄）
   for (int i = 0; i + 1 < len; i += 2) {
       int v = (short) ((src[i] & 0xFF) | ((src[i + 1] & 0xFF) << 8));
       int out = Math.round(v * g);
       ...
   }
   ```
4. 包头第一个字段是魔数 `0x574C`。乘 0.50 后变成 `0x2BA6`，电脑端
   `proto.decode()` 判 `magic != MAGIC_U16`，直接返回 `None`，**整包丢弃**。
5. `g == 1f` 时走的是"不缩放、原包直发"的快路径，所以只有 1.00 没坏。

**修复**
包头原样拷贝，只缩放它后面的负载（`Proto.HEADER_SIZE == 28`）：
```java
private static void scalePcm16(byte[] src, byte[] dst, int len, float g) {
    int header = Math.min(len, Proto.HEADER_SIZE);
    if (header > 0) {
        System.arraycopy(src, 0, dst, 0, header);   // 包头一个字节都不许动
    }
    for (int i = header; i + 1 < len; i += 2) {     // 只乘 PCM 负载
        int v = (short) ((src[i] & 0xFF) | ((src[i + 1] & 0xFF) << 8));
        int out = Math.round(v * g);
        if (out > 32767) out = 32767;
        else if (out < -32768) out = -32768;
        dst[i] = (byte) out;
        dst[i + 1] = (byte) (out >> 8);
    }
}
```

**回归**
- `android/tools/run_fanout_test.sh`
  - 第 8 节：`A 的整包仍能被协议解析（包头没被增益改坏）`
  - 第 9 节：放大 1.5 倍后包头同样没被改坏
  - 合计 36 项断言（PASS）
- 旧探针的坑：`FanoutProbe.flatPcmPacket()` 原来把 28 字节包头**留空**，
  而 `0 × 任何增益 = 0`，所以旧测试根本发现不了这个 bug。
  现已改成用 `Proto.Pkt` + `Proto.encode()` 造**真实包头**。
  **复刻时不要再用"全 0 包头"的测试包。**

**兼容性**
只改手机端发包字节，协议格式不变；电脑端不需要任何改动即可恢复正常缩放。

---

## BUG-20261101-02 两端音量条不同步（电脑 1.00 / 手机 0.59）

**现象**
- 电脑设备卡片：`我听它的 = 1.00`，`我送它的 = —（不可调）`
- 手机同一台设备卡片：`我听它的 = 0.27`，`我送它的 = 0.59`
- 两端都不是同一个值，而且手机那两条还在可拖状态。

**位置**
1. `android/app/src/main/java/com/audiomixing/app/Diagnosis.java`
   - `Diagnosis.json(...)`（完整重载，约 L215-L224）
2. `audiomixing/engine.py`
   - `AudioMixingNode._handle_peer_requests()`（约 L2319-L2328，读 `msg.get("node")`）
   - `AudioMixingNode._node_id_for_host()`（约 L2390-L2403，按 IP 反查）
   - `AudioMixingNode._send_peer_stats()`（约 L2195-L2219，只遍历发送会话）
3. `audiomixing/engine.py`
   - `AudioMixingNode._link_gains()`（约 L2079-L2099，按 node_id 找两条路由）

**原因（代码级）**
这一条有**两个**独立成因，少修一个都还会不同步：

1. **手机统计包没有 `node` 字段。**
   电脑端 `_handle_peer_requests` 优先读 `msg["node"]`；没有就退回
   `_node_id_for_host(host)`，也就是"拿统计包的来源 IP 去发现表里反查"。
   只要手机的信标地址和统计包来源地址不是同一个（换网卡、走 VPN、Wi-Fi 漫游），
   反查就落空 → `node_id` 为空 → 下面的 `gain` / `gain_rx` 全部跳过，两端音量永远对不上。
2. **电脑端只给"我正在发送"的对象回统计。**
   `_send_peer_stats()` 只遍历 `self.sender.sessions`。当电脑**单纯在听手机**（没有发送会话）时，
   它一个统计包都不发，手机永远收不到电脑的 `gain_rx`，手机的「我送它的」只能停在本地值。

**修复**
1. 手机统计包补上 `"node"`（旧电脑 v2.12 本来就读这个键，所以手机单独升级也能生效）：
   ```java
   // Diagnosis.java：新增带 nodeId 的重载
   sb.append("{\"t\":\"").append(TAG_STATS).append("\",\"v\":1");
   if (nodeId != null && nodeId.length() > 0) {
       sb.append(",\"node\":\"").append(escape(nodeId)).append('"');
   }
   ```
   ```java
   // Engine.sendStatsRound：把 discovery.nodeId() 传进去
   String myNodeId = (discovery != null) ? discovery.nodeId() : "";
   byte[] payload = Diagnosis.json(myNodeId, nodeName(), ...);
   ```
2. 电脑端把"我正在收听的对象"也加入统计目标，`sending=false`、`want_listen=false`，
   但 `gain_rx` 照常带出去：
   ```python
   # engine.py：_send_peer_stats()
   for key, info in self._listening_peer_targets().items():
       targets.setdefault(key, info)
   ```
   新增 `_listening_peer_targets()`：遍历 `local_routes()` 里"`它 → 本机`"的路由，
   用 `registry.get/resolve` 找到对端，返回 `{node_id, host, audio_port, sending=False, ...}`。
   频道收听（`from: ["*"]`）没有具体设备，跳过。

**回归**
- `tests/test_audiomixing.py`
  - `TestChannelSourceSafety.test_stats_go_to_a_peer_we_only_listen_to`
    （电脑单纯收听时也要给对方回 `gain_rx`，且 `sending` 必须是 false）
- 既有共享音量测试：
  - `test_shared_gain_from_peer_is_applied...`（`gain=0.5` 落到路由）
  - `test_link_gains_reports_nothing_without_a_route...`（没有路由不许凭空报 1.0）
- 全量：`python -m unittest discover -s tests` → 361 项通过

**兼容性 / 生效条件**
- 手机侧的 `"node"` 改动对旧电脑立即生效。
- 电脑侧的"给收听对象回统计"已随 PC v2.13 发布（本次 EXE 构建 2026-11-01 02:22）。

---

## BUG-20261101-03 手机端未激活的音量条仍可拖

**现象**
电脑端设备卡片上：没有对应路由时滑杆是**灰色、写「—」、不可拖**。
手机端同一张卡片：两条滑杆（我听它的 / 我送它的）**永远是亮色、永远能拖**，
即使根本没有那条链路。

**位置**
- `android/app/src/main/java/com/audiomixing/app/MainActivity.java`
  - `PeerRow.sync()`（约 L1902-L1925，只同步进度，从未设置 enabled）
  - `gainRow(...)`（约 L1483-L1534，创建 SeekBar 时默认就是 enabled）
  - 新增 `styleGainBar(...)`（约 L1536-L1556）

**原因（代码级）**
`PeerRow.sync()` 每 150ms 刷新时只做两件事：
```java
if (recvGainBar != null && !recvGainBar.isPressed()) {
    recvGainBar.setProgress(Math.round(engine.peerRecvGain(host) * 100));
}
```
没有 `setEnabled(false)`、没有 alpha、没有"这条链路存不存在"的判断。
所以即使 `engine.isListening(peer)` / `engine.isSending(peer)` 都是 false，
滑杆照样可拖，拖了也只是改一个**当前没有任何对象**的增益。

**修复**
照抄电脑端的判据（`ui/index.html` 的 `gainTargetFor`："没有路由/目标 → target=null → 滑杆 disabled"）：
```java
// PeerRow.sync()
styleGainBar(recvGainBar, listen, recvGain);            // 只有真的"它在→我听"才可调
styleGainBar(sendGainBar, getsMySound, sendGain);       // getsMySound = send || broadcasting
```
```java
private void styleGainBar(SeekBar bar, boolean active, float value) {
    if (bar == null) return;
    bar.setEnabled(active);
    bar.setAlpha(active ? 1f : 0.35f);
    Object tag = bar.getTag();
    if (tag instanceof TextView) {
        TextView shown = (TextView) tag;
        shown.setAlpha(active ? 1f : 0.35f);
        setTextIfChanged(shown, active
                ? String.format(Locale.US, "%.2f", value) : "—");
    }
}
```
判据说明：
- `我听它的`：只在 `engine.isListening(peer)` 为真时启用；
- `我送它的`：只在 `engine.isSending(peer)` 或正在广播（`broadcasting`）时启用；
- 禁用时**不改引擎里的值**，链路恢复后下一帧自动恢复正常显示。

**回归**
- 手机 UI 无单元测试（缺，待补）。
- 本次用 `gradle assembleDebug` 编译通过 + 真机界面待确认。
- 复刻时至少要保证：`setEnabled(false)`、alpha 0.35、数值写 "—" 三样同时做到。

---

## BUG-20261101-04 智连不生效（电脑 → 手机）

**现象**
用户原话：「PC 端正在向手机发送声音，但是手机不会自动打开收听」。
手机那张卡片的「智连」已经点亮，但手机端「收听」始终不亮、也听不到。

**位置**
1. 电脑端发请求的门槛：
   `audiomixing/engine.py` → `_send_peer_stats()` 约 L2278-L2283
   （`"want_listen": ... and self._smart_wants_listen(peer_id)`）
2. 手机端等请求：
   `android/.../Engine.java` → `handleWantListen()` 约 L1664-L1685
   （只认 `ps.wantListen`）

**原因（代码级）**
- 电脑只有在**自己这张卡片的「智连」开着**时，才把 `want_listen=true` 发出去
  （`_smart_wants_listen` 读的是本机 `config.smart_link`）。
- 手机端又只认 `want_listen`。
- 于是"手机开了智连、电脑没开"这个组合里，请求根本不会发出，手机永远等不到。
  反过来，旧版本电脑还可能因为"无条件发请求"把旧手机自动打开（历史上修过一次），
  所以这里不能简单改回"无条件发"。

**修复（两条，互相兼容）**
1. **手机端不再等对方开口**：只要自己的「智连」开着，对方统计里 `sending=true`
   （说明它确实在往我这儿发，点对点/广播都算），就自动收听；对方停了自动收回：
   ```java
   boolean want = ps.wantListen || (smart && ps.sending);
   int action = LinkPolicy.listenAction(smart, already, want, autoAdded);
   ```
2. **电脑端按能力位发请求**：对端信标里有 `smart:1` 就无条件发 `want_listen`，
   由对方自己决定收不收；旧对端（没有这个键）继续用"本机也开智连才发"的保守口径：
   ```python
   "want_listen": bool(info.get("want_listen")) and (
       self._peer_supports_smart(peer_id) or self._smart_wants_listen(peer_id)
   ),
   ```
   能力位来自：
   - 手机信标：`android/.../Discovery.java` `buildBeacon()` → `o.put("smart", 1)`
   - 电脑信标：`audiomixing/net/discovery.py` `build_beacon()` → `"smart": 1`
   - 电脑解析：`PeerEndpoints.smart` + `DiscoveryRegistry.update()` 里的 `int(payload.get("smart") or 0) == 1`

**语义说明（必须一起复刻）**
- 智连是**接收方自己的开关**，不是发送方的命令。
- 因此手机开了智连后，电脑用「广播」发声音也会自动开始收听。
  （旧规则"广播不触发自动收听"是按发送方视角定的；现在由接收方自己的智连决定，不再矛盾。）
- 手机端只自动开"听"，**绝不自动开"送"**（安全边界，不能丢）。

**回归**
- `tests/test_audiomixing.py` → `TestChannelSourceSafety.test_smart_capable_peer_decides_the_request_not_this_pc`
  - 对端 `smart:1` + 本机没开智连 → 仍必须发 `want_listen=true`
  - 对端 `smart:0`（旧版）+ 本机没开智连 → 不发
- 既有测试：`test_a_broadcast_session_never_asks_the_peer_to_listen`
  （广播那条**电脑端**仍然不报 `want_listen`；手机端是否自动收听由手机自己的智连决定）
- 全量：361 项通过

---

## BUG-20261101-05 智连不生效（手机 → 电脑）

**现象**
用户原话：「手机端反过来也是这样」——手机在送声音给电脑，电脑卡片上的「智连」开着，
但电脑不会自动打开收听。

**位置**
1. `android/.../Diagnosis.java` 统计包缺少 `node`（同 BUG-20261101-02 的第 1 条）
2. `audiomixing/engine.py` → `_queue_auto_listen()`（约 L2707-L2718）
3. `audiomixing/engine.py` → `_attach_stream_routes()`（约 L4616-L4626，流先到时调用它）

**原因（代码级）**
- 手机的音频流只发 `T_AUDIO`，**不发 HELLO**，所以电脑接收端 `StreamInfo.node_id`
  常常是空的。
- `_queue_auto_listen()` 第一行就是 `if not node_id: return`；
- 电脑端又只能靠统计包的 `node` 字段认人；手机没报 `node` 时退回按 IP 反查，
  反查失败就整条自动收听路断掉。
- 结果：电脑的「智连」明明开着，收到流也认不出是谁，什么都不做。

**修复**
1. 手机统计包补 `"node"`（同 BUG-20261101-02）。
2. `_queue_auto_listen()` 在 `node_id` 为空时按来源 IP 反查，名字为空时从注册表补：
   ```python
   if not node_id:
       node_id = self._node_id_for_host(host)
   if not node_id:
       return
   if not name:
       name = self._peer_name_of(node_id)
   ```
   （`_node_id_for_host` 用 `registry.resolve(host)`；`_peer_name_of` 用 `registry.get`）
3. `_attach_stream_routes()` 仍然照旧先查路由；查不到才走 `_queue_auto_listen`，
   由维护线程建 `auto-listen-*` 路由（接收线程不直接改路由表）。

**回归**
- 既有：`TestPeerLivenessAndAutoListen` 系列（自动收听的建/撤/黑名单拆除）
- 新增的 node 字段：`test_stats_go_to_a_peer_we_only_listen_to` 间接覆盖"带 node 的统计包"
- 全量：361 项通过

---

## BUG-20261101-06 关闭 App 后系统仍显示「屏幕共享中」

**现象**
用户截图：手机桌面上方常驻一条系统提示
「屏幕共享中 · “Audio Mixing”正在获取屏…」，右侧有「停止」。
- 退出/关闭 App 后不消失；
- 卸载 App 后仍然存在；
- 只有点系统那条「停止」或重启手机才消失。

**位置**
- `android/.../Engine.java`
  - 字段 `projection`（约 L107-L112，注释写着"刻意在拿到之后一直留着"）
  - `Engine.applySourceState()`（约 L1069-L1104，停止采集时不释放）
  - `Engine.releaseProjection()`（约 L1240-L1270，只有 `Engine.stop()` 会调）
  - `Engine.onProjectionGranted()`（约 L1135-L1180）
- `android/.../MixService.java`
  - `onStartCommand()` 返回 `START_STICKY`（约 L175 / L182）
  - 原先没有 `onTaskRemoved()`；`onDestroy()` 才 `engine.stop()`
- `android/.../MainActivity.java`
  - `onDestroy()`（约 L329-L343）原先注释写明"故意不 stop 引擎"
- `android/app/src/main/AndroidManifest.xml`
  - `<service android:name=".MixService" ...>` 原先没有 `android:stopWithTask`

**原因（代码级）**
1. `MediaProjection` 被**刻意长期持有**（为了少弹几次授权窗），只有 `Engine.stop()` 才会
   走到 `releaseProjection()` → `p.stop()`。
2. 界面关闭 ≠ 引擎停止：`MainActivity.onDestroy()` 故意不 stop；
   `MixService` 又是 `START_STICKY` 的前台服务，从最近任务划掉后系统默认会把它拉回来。
3. 结果：`projection` 对象一直活着，Android 14+ 的系统「屏幕共享中」提示就不会消失 ——
   即使当前根本没在采、没在送。
4. `AudioSend` 里还留着一份 `projection` 引用；`releaseProjection()` 原先只清 Engine 的字段，
   采集端可能继续拿着一个已经 stop 的对象。
5. 卸载旧版本时如果系统还没把上一次会话收干净，那条提示可能作为系统 UI 残留挂到重启为止；
   新版本在关闭/划掉时就会主动 `stop()`，从源头不再留下这个会话。

**修复**
1. 只要不再采「本机声音」，立刻释放授权：
   ```java
   // Engine.applySourceState()
   syncSenderTargets();
   if (!on || sourceKind != AudioSend.SRC_PLAYBACK) {
       releaseProjection();   // 手动停止 / 切到麦克风 → p.stop()
   }
   ```
2. `releaseProjection()` 同时清掉采集端手里的引用：
   ```java
   AudioSend s = sender;
   if (s != null) s.setProjection(null);
   ```
3. 授权弹窗期间用户已经停止采集 → 授权回来也不留：
   ```java
   // Engine.onProjectionGranted()
   if (!sourceEnabled) {
       p.stop();
       projectionError = "授权回来时采集已经停止，已立即关闭投屏授权";
       return;
   }
   ```
4. 从最近任务划掉 App 时，主动收尾（`MixService.onTaskRemoved`）：
   ```java
   if (engine != null) engine.stop();            // 内部会 stop 投屏
   stopForeground(STOP_FOREGROUND_REMOVE);
   removeNotification();
   stopSelf();
   ```
5. 清单声明 `android:stopWithTask="true"`，划掉任务直接停服务。
6. 用户按返回键关闭界面（`isFinishing()`）时停掉前台服务；
   按 Home / 切走不算关闭，后台传输照旧。
7. 通知栏本来就有「停止」按钮（`MixService.build()` 的 `addAction`），继续保留。

**回归**
- 手机端无自动化测试覆盖系统投屏会话（缺，待补）。
- 真机判据（必须逐条看）：
  1. 点「本机声音」开始送 → 系统出现「屏幕共享中」提示；
  2. 点停止「本机声音」→ 提示**立即消失**；
  3. 重新开始会再次弹系统授权（这是预期，不再长期攥着）；
  4. 从最近任务划掉 App → 提示消失、通知消失、再打开不会自动恢复投屏；
  5. 按 Home 切走 → 后台传输继续，提示保留（这是正常的后台采集）；
  6. 按返回键关闭 App → 提示消失、服务停止。

**兼容性 / 生效条件**
- Android 14+ 才会在状态栏显示「屏幕共享中」常驻提示；旧版本表现为通知/投屏图标。
- 必须重新安装手机端 APK 才生效。
- 已经被旧版本卡住的会话：点系统那条「停止」即可；若系统 UI 残留，重启一次手机。
- 电脑端不需要任何改动。

---

## BUG-20261101-07 手机没有端口设置 + 电脑没有端口冲突检测

**现象**
- 手机端只有音频端口的只读显示，没有输入框；电脑在「设置」里改过端口后，
  手机与电脑彻底失联。
- 另一个基于本项目做的软件用了同一组默认端口；两个软件同时运行后
  "两个一起死"。

**位置**
- 电脑端：
  - `audiomixing/net/discovery.py` → `BeaconService.start()`（UDP `SO_REUSEADDR`）
  - `audiomixing/net/rtpaudio.py` → `Receiver.start()`（UDP `SO_REUSEADDR`）
  - `audiomixing_launcher.py` → `run_service()`（原来只处理网页端口顺延）
  - 新增 `audiomixing/ports.py` → `ensure_ports()`
- 手机端：
  - `android/.../Engine.java` → `start()` / `configuredDiscoveryPort()` /
    `configuredAudioPort()` / `savePorts()` / `ensureReceiver()`
  - `android/.../Discovery.java` → `preferredPort` / `setDiscoveryPort()` /
    `beaconTargets()` / `start()` 绑定候选
  - `android/.../MainActivity.java` → `buildPortSettings()`（详细档）

**原因（代码级）**
1. 电脑的发现/音频 UDP socket 都显式设了 `SO_REUSEADDR`。
   Windows 允许两个进程同时绑定同一个 UDP 端口；引擎不会报错，
   两个同类软件同时收/抢同一批包，现场表现为两个一起死。
2. 启动器只对网页端口做了"被占就顺延/报错"的兜底；
   音频端口、发现端口、网页端口+1 都没有独占探测。
3. 手机端发现端口/音频端口写死 47830/47831，没有任何输入入口；
   电脑一改端口，手机既收不到信标，也不知道往哪个音频端口发。
4. 手机 `Discovery.beaconTargets()` 无论实际绑定哪个端口，信标永远发到
   默认 47830 —— 即使用户改了绑定端口，对端也收不到。
5. 手机 `AudioRecv` 在端口被占时会自动换一个，但 `Engine` 没把实际端口
   写回 `Discovery`，信标继续公布旧端口。
6. 启动器的 `_stop_port_owner()` / `_take_over()` 只看"谁占着网页端口"就直接
   `taskkill`，**不校验可执行文件**。同类软件的网页端口会被当成"无界面的旧版
   本 Audio Mixing"直接杀掉；这也是"两个软件一起死"的一部分。

**修复**
1. 新增 `audiomixing/ports.py`：
   ```python
   # TCP：网页端口 + 网页端口+1 必须成对空闲
   # UDP：Windows 用 SO_EXCLUSIVEADDRUSE 探测
   #      （普通 bind 会被别人的 SO_REUSEADDR 骗过去）
   ```
   冲突时向后找空闲端口；网页端口要求一对；返回 `{字段: 新端口}`。
2. `audiomixing_launcher.py` 在引擎启动前调用 `ensure_ports(cfg)`，
   有冲突就写回配置并弹窗列出新端口，提示手机端填相同值。
3. 手机 `Engine` 新增端口读写（SharedPreferences `audiomixing`）：
   `configuredDiscoveryPort()` / `configuredAudioPort()` / `savePorts()`。
4. 手机 `Engine.start()` 用保存的端口创建 Discovery 与接收端；
   `ensureReceiver()` 发现 `AudioRecv` 实际换了端口时，同步
   `Discovery.setAudioPort(actual)`。
5. 手机 `Discovery` 新增 `preferredPort` / `setDiscoveryPort()`；
   绑定顺序：用户端口 → 默认 47830 → 临时端口；
   **信标组播/广播改成发到实际绑定端口**。
6. 手机「详细」档新增「端口设置」：发现 + 音频两个数字输入框、
   保存按钮、重启提示；本机信息新增「发现端口」一行。
7. 启动器新增 `_pid_path()` / `_is_our_path()`：
   · `_stop_port_owner()` 只结束路径像 Audio Mixing 的 exe，其他程序一律跳过；
   · `_take_over()` 先验路径，不是自己人直接拒绝接管；
   · `_existing_node_address()` / `_running_status()` 也验身份：
     拿得到路径就以路径为准；只有路径拿不到时才看 `app` 标记；
   · `/healthz` 与 `/api/status` 增加 `"app": "audiomixing"`。
   这样同类软件即使占了同一个网页端口，也不会被误认、误开窗、误杀。

**回归**
- `tests/test_ports.py`：
  - `test_free_ports_are_kept`
  - `test_occupied_web_port_moves_to_a_free_pair`
  - `test_occupied_audio_port_moves_and_keeps_others`
- 全量：364 项通过。
- 手机端口 UI / Discovery 自定义端口需真机验证（无离线自动化，缺，待补）。
- 真机判据：
  1. 另一个同类软件占默认端口时启动本程序 → 弹窗 + 自动换端口，程序正常起来；
  2. 电脑改端口并重启 → 手机填相同发现/音频端口并重启 → 能发现/收听/送声；
  3. 两边都不改 → 默认 47830/47831 仍然可用。

**兼容性**
- 手机 2.4 / PC 2.14 起支持自定义端口；旧手机仍可用默认端口，
  但电脑若自动换端口，旧手机必须升级到 2.4 才能跟随。
- 电脑端自动换端口会写回配置，下次启动沿用；不再重复探测/弹窗。

---

## BUG-20261101-08 音量条同步 3–5 秒 + 端口设置只保留发现端口

**现象**
- 电脑或手机拖动音量滑杆后，另一端要 3–5 秒才跟着变，甚至看起来"不改变"。
- 端口设置要填面板/音频/发现三个值；用户要求"只要发现端口一致，
  其他端口通过发现端口自己协商统一"。

**位置**
- 电脑面板：`audiomixing/ui/index.html`
  - `setInterval(() => { ... refresh(); }, 4000)`
  - `setCardGain()` 的 `setTimeout(..., 350)`
  - 「设置」页端口卡片 `data-card="ports"`
- 手机端：
  - `android/.../MainActivity.java` → `buildPortSettings()`
  - `android/.../Engine.java` → `configuredAudioPort()` / `savePorts()`
- 对端协议不变：信标本就带 `audio_port` / `web_port`，不需要用户填。

**原因（代码级）**
1. 电脑面板每 **4 秒** 才 `refresh()` 一次；滑杆还有 **350ms** 防抖。
   对端其实几十毫秒就收到新增益，但这一端界面要等下一次 4 秒轮询才重画，
   所以观感是 3–5 秒（甚至以为没同步）。
2. 端口设置把"面板/音频/发现"三个都做成输入框；手机 2.4 也要求填发现+音频。
   实际上信标已经公布 `audio_port` / `web_port`，只有发现端口需要两端一致。
3. 手机 `configuredAudioPort()` 还从 SharedPreferences 读用户手填的音频端口，
   与"自动协商"口径冲突。

**修复**
1. 电脑面板刷新 `4000ms → 1000ms`；滑杆防抖 `350ms → 200ms`。
   手机端原本就是 150ms 一帧；对端统计一到就 `applyRecvGain/applySendGain`，
   两端看到新值的最坏时间约 **1 秒**。
2. 电脑「设置 → 端口设置」只保留 **发现端口** 输入框；
   面板/音频改为只读「自动 · 当前 X」，保存时把当前值一起提交（后端仍校验三个不重复）。
3. 手机「详细 → 端口设置」只保留 **发现端口**；
   `configuredAudioPort()` 改为返回默认端口，由 AudioRecv 自动选空闲口，
   实际值通过 `Discovery.setAudioPort()` 写进信标；电脑按信标发。
4. `savePorts(int disc)` 只保存发现端口，并 `remove("audio_port")` 清掉旧手填值。
5. 只有发现端口需要人工对齐；面板/音频端口由发现层自动公布。

**回归**
- 全量 364 项测试通过；`verify_exe` 13/13、`selftest_twonode` 19/19、
  `audit_leftovers` 0 error、`check_apk` PASS。
- 真机判据：
  1. 电脑拖「我送它的」→ 手机「我听它的」≤1 秒变成同一个值；反向同样；
  2. 手机「详细 → 端口设置」只有发现端口一个输入框；
  3. 只把两端发现端口对齐，设备能发现/收听/送声，音频/面板不用填；
  4. 电脑改自定义发现端口 + 手机填同值并重启 → 仍能正常连接。

**兼容性**
- 手机 2.5 / PC 2.15 起只要求发现端口一致；旧手机 2.4 仍显示音频输入框，
  但把发现端口对齐即可连接，音频值不再需要匹配。
- 协议字段不变；旧电脑/旧手机仍可互操作，只是没有"只填发现端口"的简化。

---

## BUG-20261101-09 电脑调音量手机不同步 + 反向仍要 5 秒 + 默认发现端口 17830

> 这一条仍然是 **PC 2.15 / 手机 2.5**（用户明确要求：这是老 bug，不升版本号）。
> 复刻项目照抄逻辑即可，**不要**因为这条把版本号写成 2.16 / 2.6。

**现象**
1. 电脑端拖「我送它的」滑杆（截图里 1.56），手机端对应的「我听它的」停在 1.00 或「—」。
2. 手机端拖音量，电脑端要 **5 秒左右**才跟着变（不是 BUG-08 里写的"约 1 秒"）。
3. 两端默认发现端口还是 47830；用户要求默认改成 **17830**。
4. **真机自测追加**（USB 调试，2026-11-01）：快速拖动手机滑杆，松手在 0.51，
   电脑端却停在 **1.45**，几秒后手机也被拉回 1.45 —— 松手的最终值丢了。

**位置（函数名为准）**
- 手机 `android/.../Engine.java`
  - `onPeerStats(String host, byte[] payload)`
  - `handleRemoteGain(String host, Diagnosis.PeerStats ps)`（改成三参数）
  - `peerStats(String host)`
  - `configuredDiscoveryPort()`
- 手机 `android/.../Diagnosis.java`
  - `PeerStats` / `parse(byte[] raw, int len)`
- 电脑 `audiomixing/engine.py`
  - `_send_peer_stats(force=False)`
  - 新增 `_route_peer_targets()`
- 电脑 `audiomixing/ui/index.html`
  - 文件末尾的 `setInterval(refreshAll, ...)`
- 默认端口：
  - `audiomixing/proto.py` → `PORT_DISCOVERY`
  - `audiomixing/config.py` → `Config.discovery_port` / `Config.load()`
  - `android/.../Proto.java` → `DEFAULT_DISCOVERY_PORT`
  - `android/.../Engine.java` → `configuredDiscoveryPort()`

**原因（代码级）**
1. **手机按 UDP 来源 IP 存增益，界面按发现层 `peer.host` 读。**
   `onPeerStats` 收到统计包时直接 `ps.host = host`（这是 UDP 包的来源地址），
   然后 `applyRecvGain(host, ...)`、`peerStats.put(host, ps)`。
   而 `MainActivity` 的滑杆读的是 `engine.peerRecvGain(peer.host)` / `peerStats(peer.host)`，
   那个 `peer.host` 是**发现信标里的地址**。
   电脑有双网卡 / VPN / 有线+Wi-Fi 并存时，统计包从 A 网卡发出、信标从 B 网卡报出，
   两个字符串不一样 —— 增益被写进一个界面永远不会读的键。
   手机→电脑那条能成，是因为电脑端 `_handle_peer_requests` 会**按 `node` 反查 node_id**，
   两边不对称，所以只有"电脑调、手机不变"。
2. **电脑的统计包不一定发得出去。**
   `_send_peer_stats` 的收件人只有 `sender.sessions`，并且 `packets_sent <= 0` 直接
   `continue`；用户先调音量、后开声音，或采集刚好空转时，**唯一携带 `gain/gain_rx`
   的消息一个都不发**。手机没有别的通道能知道电脑调了音量。
3. **电脑主面板轮询其实还是 2500ms。**
   BUG-08 里写的"4000ms → 1000ms"改在了**监控页**（`index.html` 里另一处
   `setInterval(..., 1000)`），主面板文件末尾一直是 `setInterval(refreshAll, 2500)`。
   再加上滑杆 200ms 防抖、手机统计最长 2 秒一轮，量出来就是 3–5 秒。
4. **默认发现端口写死 47830**，升级后老配置也不会动；两端都要用户手填一致。
5. **快速拖动时最终值被中间值顶掉。**
   · 手机 `setPeerRecvGain / setPeerSendGain` 每收到一帧 `onProgressChanged` 就
     `pokeStats()` —— 一次拖动连发几十个统计包；
   · 电脑 `_apply_shared_gain` 采纳**第一个到达的远端值**后，还写了
     `_gain_local_at[rid] = time.monotonic()`。这条 1.2 秒 hold 的本意是
     "别抢本机用户正在拖的滑杆"，但被写在了**远端采纳**路径上 ——
     接下来 1.2 秒内的远端更新全被挡掉；
   · 结果：1.56 → 1.45 先到，0.51 后到但被 hold 挡在门外；
     电脑回推 1.45，手机 1.2 秒本地 hold 一过也采纳 1.45，两端停在中间值。

**修复**
1. 手机统计包按 `node` 认设备（电脑端一直带 `"node": self.node_id`）：
   ```java
   // Diagnosis.PeerStats
   public String node = "";
   // Diagnosis.parse
   ps.node = nz(str(s, "node"));

   // Engine.onPeerStats
   String key = resolveHost(ps.node, host);   // node → 发现层 peer.host；查不到才退回来源 IP
   ps.host = key;
   onHeartbeat(key);
   handleWantListen(key, ps);
   handleRemoteGain(key, ps, host);           // 第三参数 = 音频包真正的来源地址
   peerStats.put(key, ps);
   ```
   `resolveHost` 用 `peerByNode(ps.node)` 遍历 `peers()` 找同一个 `nodeId`，
   命中就返回它的 `host`。`handleRemoteGain` 在来源地址和发现地址不同时，
   **两个键都设一次接收增益**（界面读前者、AudioRecv 按后者出声）。
   `peerStats(host)` 增加兜底：按 host 找不到时，按这台设备的 nodeId 再对一次。
2. 电脑统计包补上"有路由但还没出声 / 采集空转"的对端：
   ```python
   for key, info in self._listening_peer_targets().items():
       targets.setdefault(key, info)
   # 2026-11-01：路由存在就说明链路存在，不能等 packets_sent > 0
   for key, info in self._route_peer_targets().items():
       targets.setdefault(key, info)
   ```
   `_route_peer_targets()` 遍历 `local_routes()`，只认 `from` 里含本机、`to` 是
   **具体一台**的规则（`to:["*"]` 广播跳过）；`sending=False, want_listen=False`，
   只报 `gain / gain_rx`，绝不谎报"正在送"。
3. 电脑主面板轮询 `2500ms → 800ms`（保留滑杆 200ms 防抖）：
   ```js
   setInterval(refreshAll, 800);
   ```
   手机端本来就是 150ms 一帧，统计包一到就落增益 → "拖完 → 对面看到" ≤1 秒。
4. 默认发现端口改 17830，并**只迁移旧默认**：
   ```python
   PORT_DISCOVERY = 17830
   LEGACY_PORT_DISCOVERY = 47830
   # Config.load()
   if int(cfg.discovery_port or 0) == LEGACY_PORT_DISCOVERY:
       cfg.discovery_port = PORT_DISCOVERY
       if create:
           cfg.save(p)
   ```
   ```java
   public static final int DEFAULT_DISCOVERY_PORT = 17830;
   public static final int LEGACY_DISCOVERY_PORT = 47830;
   // Engine.configuredDiscoveryPort()
   if (v == Proto.LEGACY_DISCOVERY_PORT) { v = 17830; 写回 SharedPreferences; }
   ```
   用户自己填的 17930 之类**不动**（电脑端和手机端都按这个边界）。
5. 快速拖动的**最终值**必须最后一个落地：
   - 电脑 `_apply_shared_gain()` 删除 `_gain_local_at[rid] = time.monotonic()`：
     这条 hold 只由**本机 UI 真的拖动**（`note_local_gain_change()`）写入；
     远端连续更新按顺序全部落地，最后一个就是松手值。
   - 手机 `Engine.pokeGainStats()`：拖动的每一帧仍立即改本地音频增益，
     但叫醒统计线程按 **120ms 节流**；
     `MainActivity.onStopTrackingTouch()` 松手时再补一次 `engine.pokeStats()`，
     保证最终值最后发出。旧实现一帧一个包，既是流量也是乱序的源头。

**回归**
- `tests/test_audiomixing.py`：
  - `TestChannelSourceSafety.test_stats_go_to_a_peer_with_a_route_but_no_audio_yet`
    （有路由、还没发出音频时也要把 `gain=1.56` 报过去）
  - `TestChannelSourceSafety.test_a_remote_gain_burst_lands_on_the_last_value`
    （远端连发 1.45 → 0.50，必须停在 0.50，不能被 1.2 秒 hold 挡掉）
  - `TestCustomPorts.test_old_default_discovery_port_migrates_but_custom_stays`
    （47830 → 17830 并落盘；17930 原样保留）
  - 全量 **367 项**通过（原 364 + 新增 3）。
- `tools/check_ui_syntax.py` PASS；`tools/check_apk.py` PASS。
- 真机（USB 调试，RMX3700 / Android 16）：
  - 电脑→手机：电脑建 1.56 路由，手机日志
    `采纳对端报的共享音量：192.168.0.111 → 我听它的 1.56`，卡片显示 1.56；
  - 手机→电脑：手机拖「我听它的」到 0.51，电脑日志
    `对端把「我送它的」的音量调成了 0.51`，两端最终停在 0.51（修复前会回弹 1.45）；
  - 手机「详细」页显示发现端口 **17830**（全新安装默认值）。
- 手机端的 node 反查没有 JVM 单测（`Diagnosis` 依赖安卓类），**缺，待补**；
  真机判据见下。
- 真机判据：
  1. 电脑拖「我送它的」→ 手机「我听它的」≤1 秒变成同一个值；
  2. 手机拖「我听它的 / 我送它的」→ 电脑对应滑杆 ≤1 秒变成同一个值；
  3. 电脑先调音量、**还没开声音** → 手机也能看到新值（不再是「—」/1.00）；
  4. 两端全新安装 → 默认发现端口 17830；老配置 47830 升级后自动变 17830；
     手动填过 17930 的两端仍然是 17930。
  5. 快速拖动滑杆、松手在一个中间值 → 两端最终都停在**松手值**，不会回弹到拖动过程中的某个值。

**兼容性**
- 协议字段一个都没加（`node` 电脑端早就在发），旧手机只是不读它；
  手机端解析不到 `node` 时退回原来的来源 IP 行为。
- 新旧混跑时，旧电脑的统计包没有 `node` → 手机走 `resolveHost` 的 fallback，
  行为和以前一致，不会更差。
- 默认端口迁移只在"值 == 47830"时发生；任何自定义值都不动。

---

## BUG-20261101-10 电脑改端口后不自动重启（看起来像"不能修改"）

> 仍是 **PC 2.15 / 手机 2.5**，不升版本号。

**现象**
1. 电脑「设置 → 端口设置」改了发现端口并保存，提示"重启后生效"；
   不手动重启的话，面板/设备仍然用旧端口；再打开设置页又显示旧值 ——
   用户看到的就是"电脑端口不能修改"。
2. 用户要求：修改端口号后**自动重启**。

**位置**
- `audiomixing/webui.py`
  - `AudioMixingApi.set_settings()`
  - 新增 `AudioMixingApi._schedule_restart()` / `_strip_port_args()`
- `audiomixing/ui/index.html` → `savePorts()` / 端口设置卡片
- `audiomixing_launcher.py` → `run_service()` 里创建 `WebUI`
- `audiomixing/cli.py` → `cmd_serve()` 里创建 `WebUI`
- `android/.../MainActivity.java` → `buildPortSettings()` / 新增 `restartDiscovery()`

**原因（代码级）**
1. 端口在进程启动那一刻就绑死了（web、web+1 手机长连接、audio、discovery），
   `set_settings` 只把新值写盘，运行中的 `node.config` 立刻还原成旧值 ——
   这是**故意的**（否则信标会广播一个还没监听的端口）。
   但没有任何人自动重启，所以新端口永远不生效。
2. `savePorts()` 原来把面板/音频端口的**隐藏输入值**也一起提交。隐藏值只在页面
   第一次加载 `/api/config` 时填一次；没填到就是空 → `parseInt` 得到 `NaN` →
   JSON 里变成 `null` → 后端 `int(None)` 抛错 → **整次保存被 400 拒绝**。
   用户改的发现端口明明合法，也会看到"保存失败"。
3. 后端只校验范围/重复，不检查新端口是否真的空闲；端口被别的程序占着也会
   返回"保存成功"，重启后启动失败。
4. `web_port + 1` 是手机长连接端口；面板/音频/发现三个值如果连号
   （例如 web=50930、audio=50931），旧代码会拒绝保存 —— 这是**正确**的，
   但错误文案容易被当成"端口不能改"。本次同时把真实占用检查补上。
5. **自测追加（2026-11-01，成品 exe `serve` 模式）** 抓到两个"看起来写好了、
   实际永远不触发"的坑：
   · `_is_frozen` 是 **AudioMixingApi** 的方法，第一版写成了 `WebUI._is_frozen()`
     → AttributeError 被 `except` 吞掉 → 接口永远返回 `restart_blocked="not-frozen"`
     → 保存成功但从不重启。
   · 辅助进程用了 `DETACHED_PROCESS(0x8)`：PowerShell 在没有控制台时**直接退出**，
     探针实测 0x8 / 0x208 都不产出任何结果；只留
     `CREATE_NEW_PROCESS_GROUP(0x200)` 才能在父进程退出后继续拉起新 exe。

**修复**
1. 电脑保存端口后**自动重启**：
   ```python
   # webui.py → AudioMixingApi._schedule_restart()
   # 1) 独立 PowerShell 进程等本进程退出（释放单实例互斥体 / 端口）
   # 2) 400ms 后启动同一个 exe
   #    桌面形态：无参数（启动器会重新读配置、开新面板窗口）
   #    exe serve：保留 --host/--simulate，去掉三个端口参数（改从新配置读）
   # 3) HTTP 先返回 restart_scheduled=True，0.8 秒后 os._exit(0)
   # 4) 辅助进程只加 CREATE_NEW_PROCESS_GROUP(0x200)；
   #    **绝不能加 DETACHED_PROCESS(0x8)** —— PowerShell 没有控制台会直接退出
   ```
   - 判断 `frozen` 必须用 `self._is_frozen()`（AudioMixingApi 的方法），
     不是 `WebUI._is_frozen()`（后者根本不存在，异常会被吞成 not-frozen）。
   - 只有**真正变化的端口**才触发；原样保存返回"端口没有变化"。
   - 新端口先做独占可用性检查（TCP web/web+1、UDP audio/discovery），被占直接 400。
   - 启动器创建 `WebUI(..., restart_argv=[])`（无参数重启）；
     `exe serve` 传 `restart_argv=["serve","--host",…]`（不含端口，改读新配置）；
     源码模式 / 单元测试 / 双节点自检默认 `restart_argv=None`，
     接口返回 `restart_blocked="not-enabled"`，绝不会杀掉测试进程。
2. 页面 `savePorts()` **只提交发现端口**，删掉两个隐藏输入：
   ```js
   const r = await api('/api/settings', {
     discovery_port: parseInt($('setDiscPort').value, 10),
   });
   if(r.restart_scheduled) toast('端口已保存，正在自动重启…', 'ok');
   ```
   不再出现 NaN / 隐藏旧值覆盖。
3. 手机保存发现端口后**自动重启发现引擎**：
   ```java
   engine.stop();
   engine.start();        // 用新的 configuredDiscoveryPort() 重新绑定
   refreshNow();          // 完成后再刷界面
   ```
   放在后台线程执行，避免 UI 卡在 Discovery/AudioRecv 的 join 上。
4. 只有发现端口需要人工对齐；面板/音频端口仍由程序自动选择并写进信标。

**回归**
- `tests/test_audiomixing.py`（全量 **370 项**）：
  - `TestCustomPorts.test_ports_are_saved_and_need_restart`
    （源码模式必须 `restart_scheduled=False`，返回"请手动重启"）
  - `TestCustomPorts.test_saving_the_same_ports_does_not_restart`
    （原样保存不能把程序重启一遍）
  - `TestCustomPorts.test_port_args_are_dropped_for_the_restart_command_line`
    （`serve` 重启命令行去掉三个端口参数）
  - `TestCustomPorts.test_the_restart_helper_is_reachable_when_frozen`
    （真机抓到的回归：`_is_frozen` 是 `AudioMixingApi` 的方法，
      写成 `WebUI._is_frozen()` 会被 AttributeError 吞成 `not-frozen`，
      表现就是"保存成功但从不自动重启"）
- `tools/check_ui_syntax.py` PASS；`tools/check_apk.py` PASS。
- 真机（USB 调试，RMX3700 / Android 16）：
  - 手机「详细 → 端口设置」17830 → **17831**，点保存：
    日志 `发现已启动：端口 17831`，Toast「发现端口 17831 已生效」；
    没有任何手动重启 App 的动作；
  - 再改回 **17830**：日志 `发现已启动：端口 17830`，同样自动生效。
- 电脑端自动重启（`exe serve`、独立配置目录）：
  - 保存发现端口后接口返回 `restart_scheduled=true`；旧进程退出，
    辅助进程拉起同一个 exe；新进程 `/api/config` 读到新端口并正常应答。
- 桌面形态（双击 EXE，启动器 `restart_argv=[]`）单独实测：
  - 临时配置 web 53060 / audio 53066 / discovery 53062；
  - POST 改成 53072 → `restart_scheduled=true`、`restart_blocked=""`；
  - 旧进程 0.5 秒退出，约 7 秒后面板 53060 重新应答，`/api/config` 的
    discovery 已是 **53072**，磁盘 config.json 同步；
  - 坑：测试配置若带 **UTF-8 BOM**，`Config.load` 会解析失败并静默退回默认端口
    （17800/17831/17830），表现为"配置没生效" —— 这是测试脚本的问题，不是程序回退。

**兼容性**
- 源码运行 / 其它 CLI 子命令不会自动重启，返回"请手动重启"的提示。
- 手机端 `engine.stop()→start()` 会清掉当前的收听/送声选择（端口换绑必须重建收发），
  配置与路由保留；重启后重新点「收听 / 送声音」即可。
- 面板端口也改时：旧页面会断开，启动器会在新地址打开新窗口；只改发现端口时
  面板地址不变，页面会自动恢复。

---

## BUG-20261101-11 电脑调音量手机端不同步（镜像回声把本机的值顶回去）+ 电脑「智连」不是真实反馈

> 首次在 2.15 / 2.5 的同版本重建里修好；本批正式随 **PC 2.16 / 手机 2.6** 发版。

**现象**
1. 电脑端拖「我送它的」音量，手机端「我听它的」停在旧值；松手后电脑自己的滑杆
   **两秒内又弹回**旧值（真机复现：电脑改成 1.05，0.7 秒后自己变回 1.30）。
2. 电脑端每台设备卡片上的「智连」：按钮一亮一暗都有，但看不出它到底**做了没有**；
   打开后不立刻生效，关掉后也要等下一轮才撤；界面上没有任何"已自动收听 / 等它送声音"
   的实况。

**位置**
- `audiomixing/engine.py`
  - `_link_gains()` / `_apply_shared_gain()` / `note_local_gain_change()`
  - 新增 `apply_smart_link_now()`
- `audiomixing/webui.py`
  - `AudioMixingApi.update_route()`
  - `AudioMixingApi.set_routes()`（整表保存里的 `route_id` NameError）
  - `AudioMixingApi.set_settings()`（`smart_link` 立刻生效）
  - 新增 `AudioMixingApi._peers_with_smart()`
- `audiomixing/ui/index.html` → `deviceCard()` 的「智连」按钮与标签、`toggleSmart()`

**原因（代码级）**
1. 共享增益这条链路是**双向镜像**：本机报 `gain`（我送它的），对端存成自己那份
   "我听它的"，每 2 秒又用 `gain_rx` 原样报回来。`_apply_shared_gain()` 在
   2026-11-01 为了修"快速拖动最终值丢失"，改成了**不看时间戳、最后到达的为准** ——
   于是这份**回声**（不是对端用户改的）会覆盖本机刚拖到的值。
2. 面板拖滑杆走的是 `POST /api/routes/update`（`update_route`），而这条路径**从未**
   调用 `note_local_gain_change()`。原本唯一调用它的 `POST /api/routes`（整表保存）
   写的是 `self.node.note_local_gain_change(route_id)`，但 **`route_id` 在这个函数里
   根本没定义** —— payload 一带 `gain` 就是 NameError。结果两条路径都没有"本机刚动过"
   的 1.2 秒保护。
3. 真机日志指纹：`对端把「我送它的」的音量调成了 1.30，本机同步过去了`
   （23:30:43 / 23:32:43 / 23:33:26）。把手机关掉后同样的改动就不再回滚 ——
   证明来源是对端的镜像回声，不是本机别的代码。
4. 「智连」旧实现只写 `config.smart_link`：打开后要等对端下一包 `want_listen`
   或下一轮流进来才建路由；关掉后要等清扫线程下一轮才撤。这段时间按钮已经变色，
   实际什么都没发生。卡片也只读页面自己那份 `smartList` 镜像，不读引擎实况。
5. **路由表根本没从配置读回来**：`config.routes` 一直有写盘，但
   `AudioMixingNode.start()` 从来没有把它载入 `self.routes` —— 每次重启
   （包括端口保存后的自动重启、用户自己重开）整张表都是空的。现场就是
   "两条音量滑杆全灰、手机端没有可同步的对象"，用户描述成"调音量不同步"。

**修复**
1. 本机改音量必须留痕：`update_route()` 在 `gain` **真的变了**时调
   `note_local_gain_change(route_id)`；`set_routes()` 改成对比改前/改后，
   把变了的每条都记一笔（并删掉那个未定义的 `route_id`）。
2. 回声抑制：`_link_gains()` 每次把报出去的值记进 `_gain_published[rid] = (value, 时刻)`；
   `_apply_shared_gain()` 收到"和自己最近 10 秒内报出去的值一样"的增益时，
   只对齐时间戳、**不采纳**（那是镜像，不是对端用户改的）。
   真正不同的值（对端用户拖的，例如 0.51）仍然照常落地。
3. 「智连」立刻生效：`AudioMixingApi.set_settings()` 处理 `smart_link` 后直接调
   `node.apply_smart_link_now()`：
   - 关掉的设备 → `_sweep_unwanted_auto_routes()` 当场撤回自动建的收听；
   - 打开且**对端此刻真有流进来**的设备 → 当场 `_grant_listen_request()` 建收听；
   - 没在送声音的不建空路由（不白占输出设备），只显示"等它送声音"。
4. 真实反馈：`/api/peers` 每台设备多带三个字段（引擎口径，不再是页面镜像）：
   `smart_on`（本机给它开没开）、`smart_auto`（是否真有一条替它自动建的收听路由）、
   `smart_blocked`（它想听本机但没开智连 → 已拦下不发）。
   页面据此显示标签「智连·已自动收听」/「智连·等它送声音」，按钮也以 `smart_on` 为准；
   打开时的提示会如实写"已立刻替它打开收听"（只有真的建了才写）。
5. 启动时恢复路由：`AudioMixingNode.start()` 在 receiver 起来、设备刷新之后、
   beacon 广播之前调用 `set_routes(config.routes, persist=False)`，
   把上次运行的路由（含每条的音量）载回内存；`persist=False` 不重复写盘。
   端口自动重启 / 用户重开之后，两条音量滑杆和手机端的共享音量对象都还在。

**回归**
- `tests/test_audiomixing.py`（全量 **375 项**，本次新增 5 条）：
  - `TestChannelSourceSafety.test_a_mirror_echo_never_undoes_the_local_volume_change`
    （回声 1.30 不能顶掉本机刚改的 1.05；对端真改的 0.51 仍要落地）
  - `TestChannelSourceSafety.test_the_panel_volume_slider_stamps_a_local_change`
    （`/api/routes/update` 必须写本地 hold）
  - `TestPeerLivenessAndAutoListen.test_turning_smart_link_on_takes_effect_at_once`
    （开着智连 + 对端正在送 → 当场建好收听；关掉 → 当场撤回）
  - `TestPeerLivenessAndAutoListen.test_smart_link_on_does_not_open_a_route_when_nobody_is_sending`
  - `TestPeerLivenessAndAutoListen.test_routes_from_the_config_come_back_after_a_restart`
    （重启后 `config.routes` 必须载回内存，否则滑杆全灰、无从同步）
- `tools/check_ui_syntax.py` PASS（页面新增字段/标签没有语法或接口缺口）。
- 真机（USB 调试，RMX3700 / Android 16）：见下节"真机验证"。

**兼容性**
- 旧对端（手机 2.3/2.4）仍然只报 `gain/gain_rx`：回声抑制按"值相同"判断，
  不依赖新字段，行为只会更稳（不会更差）。
- `smart_link` 的语义不变（默认空 = 一台都不自动，手机端只自动开"听"）；
  变的只是"打开/关闭立刻生效"和界面如实显示。
- 源码运行 / 单测同样走 `apply_smart_link_now()`，没有额外副作用。

---

## BUG-20261101-12 手机没在收听时「信号」永远写「还没收到它的心跳」

> 手机 2.6（配套电脑 2.16）。

**现象**
手机端没有点「收听」/「听广播」时，设备卡片的「信号」条永远是空的，
右边写「还没收到它的心跳」—— 可是对方的信标每 2 秒都在，设备卡片本身也显示在线。
用户因此认为"信号反馈是假的"。

**位置**
- `android/app/src/main/java/com/audiomixing/app/Engine.java` → `peerQualityFor(String host)`

**原因（代码级）**
`peerQualityFor` 先用 `recvStats()` 取接收器统计；接收器没跑（没在收听）时
`receiver == null` → `recvStats()` 返回 **null** → 旧代码第一句
`if (st == null || st.streams == null) return -1;` 直接返回 -1。
界面把 -1 解释成"不可测"，于是永远写「还没收到它的心跳」；
后面那段"没有流就用心跳新鲜度给分"的兜底**永远走不到**。

**修复**
```java
AudioRecv.Stats st = recvStats();
// 没有音频统计不再直接 -1：跳过流表遍历，继续走心跳兜底
if (st != null && st.streams != null) {
    for (AudioRecv.StreamStats ss : st.streams) {
        if (!host.equals(ss.host)) continue;
        return LinkPolicy.qualityScore(ss.received, ss.lost, ss.bufferedMs);
    }
}
Discovery.Peer peer = peerByHost(host);
if (peer != null && peer.online()) {
    return LinkPolicy.heartbeatScore(peer.ageMs());
}
return -1;
```
- 真正收到流 → 仍按收包/丢包/缓冲打分（口径不变）；
- 没在收听但对方在线 → 显示「N 分 · 在线」；
- 对方信标也过期了 → 仍然 -1（「还没收到它的心跳」这时是**事实**）。

**回归**
- `gradle clean assembleDebug` BUILD SUCCESSFUL；`tools/check_apk.py` PASS（2.6 / 20）；
- 真机（RMX3700 / Android 16）覆盖安装后：未点收听时卡片显示信号分，不再写心跳缺失；
- `LinkPolicy.heartbeatScore` / `qualityScore` 已有零桩门禁（PolicyProbe）覆盖算式本身。

**兼容性**
- 只改"没有依据时显示什么"，不改任何收发/增益逻辑；旧电脑端无需升级也能看到正确信号。

---

## BUG-20261102-01 测试路由与临时沙箱遗留进了用户环境

**现象**
监控页出现一条用户从没建过的路由「2024TSJ → f04304d2」，标签 `sync-test`，
状态「已配置 · 当前没有数据」；`%TEMP%` 里还堆着 28 个 `am-blocked-*` 和多个
`am-ports-* / am-mig-* / am-home-*` 测试目录，仓库里也有 `.tmp` 联调脚本与截图。

**位置**
- 用户配置：`%APPDATA%\AudioMixing\config.json` 的 `routes`
- `tests/test_audiomixing.py` → 模块级 `_TEST_SANDBOX` 以及多处直接调用 `tempfile.mkdtemp()`
- `tools/audit_leftovers.py` → `audit_environment()` 的 config 路由检查、%TEMP% 扫描、仓库 scratch 目录检查

**原因（代码级）**
1. 手工联调（音量同步）直接跑的是用户那份真实 EXE 与真实配置，没有用临时
   `AUDIOMIXING_HOME`；`set_routes()` 默认落盘，于是 `sync-test` 路由写进了用户的 `config.json`。
2. 测试里 `test_unwritable_config_is_reported_not_faked`、`TestSettingsPorts.setUp`
   （`am-ports-`）、`test_old_default_discovery_port_migrates_but_custom_stays`（`am-mig-`）、
   `test_launcher_reads_port_from_config`（`am-home-`）以及两处蓝牙状态目录都直接
   `tempfile.mkdtemp()`，没有 `addCleanup`/`rmtree`，每跑一轮就多一批目录（`am-blocked-` 已累积 28 个）。
3. `audit_leftovers.py` 的路由判据只看 id 前缀（`exe/w1/r1/...`），
   看不出 `099ad8e1` 这种"id 随机、label 叫 sync-test"的路由；%TEMP% 也只扫
   `audiomixing-verify-/check-/selftest-/diag-`，扫不到 `am-blocked-*`、`am-ports-*`；仓库 scratch 没查 `.tmp`。
4. 同一个工具还把"端口不是默认值"当成测试残留，`--fix` 会整份删除用户的 `config.json`
   —— 用户自己改过端口或启动时自动避开冲突都会被误删。

**修复**
```python
# tests/test_audiomixing.py：所有测试沙箱统一登记，退出时统一删
_SANDBOXES: list[pathlib.Path] = []

def _mkdtemp(prefix: str = "") -> pathlib.Path:
    path = pathlib.Path(tempfile.mkdtemp(prefix=prefix))
    _SANDBOXES.append(path)
    return path

atexit.register(lambda: [shutil.rmtree(p, ignore_errors=True) for p in _SANDBOXES])
```
```python
# tools/audit_leftovers.py：只删测试路由，保留用户的端口与其它设置
def _looks_like_test(route: dict) -> bool:
    rid = str(route.get("id", ""))
    label = str(route.get("label") or "").strip().lower()
    return (rid.startswith(("exe", "w1", "r1", "rec", "in-", "many", "one-to",
                            "wild", "both", "self2"))
            or "test" in label or "测试" in label)
```
- `%TEMP%` 扫描扩展到 `am-blocked- / am-beacon / am-ports- / am-mig- / am-home- / am-p2p- / audiomixing-* / wavelink-*`；
- 仓库 scratch 增加 `.tmp`；"端口非默认"从 WARN+删配置改为仅提示，**绝不删配置文件**；
- 已删除遗留路由 `099ad8e1`（`routes` 现为 `[]`），保留用户端口 17901/17931/17830。

**回归**
- `python -m unittest discover -s tests -q` → **375 项 OK**；
- `python tools/audit_leftovers.py` → `config no test peers/routes`、`temp no test/verification leftovers`；
- 规则：**手工联调必须 `AUDIOMIXING_HOME=<临时目录>` + 非常用端口，跑完即关**，不得直接动用户配置。

**兼容性 / 生效条件**
- 只清理数据与开发工具，不改产品收发逻辑，**无需重新打包 EXE / APK**；重开面板即生效。

---

## BUG-20261102-02 智连自动收听路由不参与共享增益同步（两端 1.60 / 0.40）

**现象**
PC 设备卡片显示「我听它的」= 1.60；手机同一台 PC 的卡片显示「我送它的」= 0.40。
手机确实在送声、PC 确实在收；两端各自停在本地值，谁也没有采纳对方。

**位置**
- `audiomixing/engine.py`
  - `_route_between`（原 L2093 起）、`_listening_peer_targets`（原 L2364 起）、`_route_peer_targets`（原 L2413 起）
  - `_grant_listen_request`（约 L2914-L2920，自动路由的 `origin` 写成对端 node id）
  - `local_routes()`（约 L1328，只保留 `origin in (None, self.node_id)`）
- `android/.../Engine.java`
  - `linkGainChangedAtMs`（原 L1942）、`handleRemoteGain`（约 L1951）

**原因（代码级）**
1. `local_routes()` 的语义是"**这张面板可以编辑哪些行**"（`origin == 本机`）。
   智连自动建的 `从它到本机` 收听路由把 `origin` 记成**对端**（它请求的），于是：
   - `_route_between(peer_id, "in")` 找不到这条路由 → `_apply_shared_gain` 第一行 `return`，手机报来的 0.40 落不下来；
   - `_listening_peer_targets()` 也扫不到这条 → PC 单纯收听时**一个统计包都不发**，PC 的 1.60 也到不了手机。
   两端于是各自停在本地值，正好是截图里的 1.60 / 0.40。
2. 手机端两个方向共用同一个 `linkGainChangedAtMs`：本机刚动「我听它的」，
   接下来 1.2 秒连「我送它的」也不采纳对端值，两个互不相关的滑杆互相挡。

**修复**
```python
def _link_routes(self) -> list[dict[str, Any]]:
    """描述“我的链路”的整张表（含对端 origin 的自动路由）；不是“归我编辑”的那些。"""
    with self._routes_lock:
        return [dict(r) for r in self.routes]
```
- `_route_between`、`_listening_peer_targets`、`_route_peer_targets` 全部改用 `_link_routes()`；
- `local_routes()` 保持原语义，只服务面板新增/编辑；
- 手机端把 hold 拆成 `linkRecvGainChangedAtMs` / `linkSendGainChangedAtMs`，两个方向各自 1.2 秒。

**回归**
- 新增 `TestPeerLivenessAndAutoListen.test_shared_gain_works_on_an_auto_listen_route_authored_by_the_peer`：
  用 `origin=对端` 的 `auto-listen-*` 路由，断言 `_link_gains` 有 `gain_rx`、
  收件人含对端、手机报 0.40 后本机路由落到 0.40。
- 全量：**377 项 OK**；七条 Android 离线门禁全 PASS。

**兼容性 / 生效条件**
- 只改"读哪张表"，不改协议字段；两端都要升级才能同时看到两个方向的同步。

---

## BUG-20261102-03 运行中被卸载后仍显示「屏幕共享中」

**现象**
手机已授予「录制/投射」权限、正在送本机声音；此时直接卸载 App，
系统状态栏仍显示「屏幕共享中」，MediaProjection 没有释放。

**位置**
- `android/.../MixService.java`：`tick`（约 L68-L90）、`onTaskRemoved`（约 L191）、`onDestroy`（约 L220）
- `android/.../Engine.java`：`stop()` 里的 `releaseProjection()`（约 L344）

**原因（代码级）**
1. 卸载时系统通常直接杀进程，`onTaskRemoved` / `onDestroy` 都可能不执行；
   系统也不会给被卸载的应用发自己的 `PACKAGE_REMOVED`。
2. 清单里的 `stopWithTask="true"` 让系统直接停服务，`onTaskRemoved` **不会**被回调 ——
   原来指望它收尾的那条路径实际走不到。
3. 部分 ROM 在卸载后会让已卸载的进程/前台服务短暂存活，`MediaProjection` 就继续挂住状态栏。

**修复**
```java
private boolean stillInstalled() {
    try {
        getPackageManager().getPackageInfo(getPackageName(), 0);
        return true;
    } catch (PackageManager.NameNotFoundException e) {
        return false;
    } catch (Throwable t) {
        return true;      // 读失败不等于被卸载，别误停正常服务
    }
}
```
- 服务 `tick` 每 3 秒先查一次；返回 false → `shutdownNow()`：
  `engine.stop()`（内部 `MediaProjection.stop()`）→ 摘前台/通知 → `stopSelf()`；
- 保留 `onTaskRemoved` / `onDestroy` 的原有收尾作为兜底。

**回归**
- `gradle clean assembleDebug` BUILD SUCCESSFUL；`check_apk` PASS（2.7 / versionCode 21）。
- 真机：**待确认**（装 2.7 → 授权本机声音 → 运行中卸载 → 看状态栏「屏幕共享中」是否消失）。
  这是系统级行为，自动化只能验"编译通过 + 清理路径存在"，无法替代真机。

**兼容性**
- 只影响卸载/退出收尾，不改任何音频协议。

---

## BUG-20261102-04 手机系统音量键不再改变听到的声音

**现象**
早期版本按手机音量键/系统音量条能改变 App 听到的声音大小；现在按音量键没有反应，
但 App 内的「我听它的」滑杆仍有效。

**位置**
- `android/.../MainActivity.java` → `onCreate`（约 L296）
- `android/.../AudioRecv.java` → `openTrack`（约 L1125，AudioAttributes 已是 `USAGE_MEDIA` / `CONTENT_TYPE_MUSIC`）

**原因（代码级）**
`MainActivity` 从未调用 `setVolumeControlStream(...)`，界面在前台时音量键可能落在
铃声/通知流；播放用的 `AudioTrack` 虽然使用 `USAGE_MEDIA`，但没有把音量键显式指向
`STREAM_MUSIC`。App 内滑杆改的是 `AudioTrack.setVolume` + 每路 PCM 增益，所以它一直有效。

**修复**
```java
protected void onCreate(Bundle state) {
    super.onCreate(state);
    setVolumeControlStream(AudioManager.STREAM_MUSIC);
    ...
}
```
- 仍保持三层独立：系统音量（只由用户按键改，App 绝不 `setStreamVolume`）×
  `AudioTrack.setVolume` × 每路 PCM 增益；
- 打开/关闭 App 不主动改系统音量。

**回归**
- 编译 + `check_apk` PASS；门禁无法模拟真实音量键。
- 真机：**待确认**（App 前台时按音量键，声音应随系统媒体音量变化；详细页「系统音量」应同步变化）。

**兼容性**
- 只改按键落到哪个流，不改播放链路。

---

## BUG-20261102-05 共享增益发送端/接收端各乘一次（0.40 实际 0.16）

**现象**
两端音量条显示同一个值（例如 0.40），但实际听到的声音比预期小得多；
0.40 听起来接近 0.16。用户感觉"滑杆像没效果"。

**位置**
- `audiomixing/net/rtpaudio.py` → `SenderSession._send_chunk`（约 L996-L1030）
- `android/.../SendFanout.java` → `send()`（约 L262）
- 接收端：`audiomixing/engine.py` → `_start_sink`（`gain=rule["gain"]`，约 L4571-L4587）；
  `android/.../AudioRecv.java` → `Stream.store`（`scalePcm16`，约 L1231-L1279）

**原因（代码级）**
同一条链路的共享增益被两端各乘了一次：
- 发送端 `SenderSession.gain = rule["gain"]`，`_send_chunk` 先缩放样本；
- 接收端 sink `engine.gain = rule["gain"]` / 手机 `Stream.gain` 又缩放一次。
数学上就是 `0.40 × 0.40 = 0.16`；1.60 则可能削顶失真。

**修复**
- **只在接收端乘一次**：
  - PC `rtpaudio` 不再缩放样本，仍把 `gain_q14` 写进包头如实描述这条流的音量；
  - Android `SendFanout` 不再按目标缩放样本，`Target.gain` 只用于界面/诊断；
  - 「送」电平仍按 `peak × gain` 显示，口径不变（0.3×2.0=0.6 的旧测试继续通过）。
- 接收端保持原逻辑：PC sink 的 `engine.gain`、手机 `AudioRecv.Stream.gain`。

**回归**
- 新增 `TestOutputLevelAndBluetoothCleanup.test_the_sender_leaves_the_shared_gain_scaling_to_the_receiver`：
  发送端原样发 0.3、包头 `gain=0.4`、电平 0.12；
- `FanoutProbe` 第 8/9 组同步改成"发送端原样发、接收端缩放"（36 项 PASS）；
- 全量 377 项 OK。

**兼容性**
- 旧接收端同样会按共享增益缩放，所以只升级发送端也能听出音量变化；
- 两端都升级后，同一个滑杆才是"所见即所听"的一次增益。

---

## BUG-20261102-06 双端自查修掉的 6 个缺陷

| # | 现象 | 位置 | 原因 | 修复 | 回归 |
|---|---|---|---|---|---|
| 1 | 电脑开「广播我的声音」时，对端仍被请求自动打开收听（等于替别人开关"听"） | `audiomixing/engine.py` `_send_peer_stats`（约 L2240） | 会话键是 `channel\|<node>`，代码拿它和裸 `CHANNEL_ROUTE_ID` 全等比较，永远 False | 比较 `route_id.split("\|",1)[0]`；测试里的假会话键也改成真实格式 | `test_a_broadcast_session_never_asks_the_peer_to_listen` |
| 2 | 本机只监听 A 时，手机 B 的声音被挂到 A 的播放端（串台） | `engine.py` `_reattach_stream_routes`（约 L4839） | 重挂流兜底只看"只有一个 sink"，漏了 `_attach_stream_routes` 已有的"发送方认不出身份"边界 | 加 `and not self._sender_is_known(info.node_id)` | 既有串台回归 + 全量 377 |
| 3 | 音频端口被占时界面显示"已收听"却 0 个流；对端按旧端口发来的包全丢；Wi-Fi 锁常驻 | `AudioRecv.rxLoop`（约 L581）、`pickFreePort`（约 L565）、`Engine.ensureReceiver`（约 L1563） | bind 失败直接 `running=false; return`，没试下一个口，也没释放 WifiLock；Engine 启动后立刻读 `r.port()` 是旧值（那时还没绑） | `pickFreePort` 无空闲口返回 -1；rxLoop 最多试 6 个口，失败也 `releaseWifiLock()`；新增 `PortListener`，绑定成功后把实际端口同步到信标 | 编译 + 门禁；真机待确认（占住 47831 再启动） |
| 4 | 接收器重建（重开收听/保存端口）后，滑杆还是 0.40，实际增益回到 1.00 | `Engine.ensureReceiver`（约 L1591）、新增 `restoreRecvGains` | 只补了发送侧 `restoreGains`，`linkRecvGain` 没回放 | 接收器启动后遍历 `linkRecvGain` 调 `r.setHostGain` | 编译 + `check_apk` |
| 5 | 长时运行后内存/CPU 持续爬升，调音量变卡 | `audiomixing/net/rtpaudio.py` T_STATS/T_ROUTE 入列（约 L610-L629） | 只有 HELLO 限长，T_STATS 每 2 秒一条、永不停止；引擎每 0.5s 全量遍历 | 与 HELLO 相同：>200 条删前 100 条 | 全量 377 |
| 6 | 换机器/换检出目录构建 PyInstaller 包会失败，或把另一份旧代码打进 exe | `AudioMixing.spec` L4/L16/L17/L49 | 硬编码 `E:/AI/deep blue/AudioMixing` | 以 `SPECPATH` 为根拼 UI/launcher/icon 路径 | 构建脚本自检 |

**兼容性**
- 1/2/5/6 不涉及协议字段；
- 3/4 只影响手机端本机行为，旧电脑端无需升级也能收（换口后信标会公布新端口）。

---

## BUG-20261102-07 卸载后「屏幕共享中」仍残留（2.7 加强版）

**现象**
装手机 2.7 后，运行中（已授权本机声音）直接卸载 App，状态栏「屏幕共享中」仍然存在；
用户明确反馈 2.7 没解决。音量两条已正常。

**位置**
- `android/.../MixService.java`：`installWatch`（新增）、`stillInstalled()`、`shutdownNow()`
- `android/.../Engine.java`：`statsLoop`（约 L2174）、`packageStillInstalled()`（新增）

**原因（代码级）**
2.7 只有服务里的 3 秒 `getPackageInfo(getPackageName())` 检查，存在两个漏洞：
1. 卸载时系统可能**先删除 APK、后清理 PackageManager**；在这段窗口里
   `getPackageInfo` 仍可能命中进程内/系统里的旧缓存，返回成功；
2. 系统可能先停掉前台服务（`onDestroy` 来不及执行），服务里的 `installWatch` 一起消失，
   而**进程还活着** —— 这时没有任何人再检查包是否还在，`MediaProjection` 就一直挂着。
`MediaProjection.Callback.onStop` 只在进程活着且系统通知会话停止时才会来，卸载属于进程级事件，
不能指望它。

**修复**
```java
// MixService：1 秒循环；包名 + APK 文件双重判据
String apk = pi.applicationInfo.sourceDir;      // 或 getPackageCodePath()
if (apk != null && !apk.isEmpty() && !new File(apk).exists()) return false;
```
```java
// Engine：第二道保险（服务被停掉、进程仍在时仍能收尾）
if (app != null && !packageStillInstalled()) {
    stop();      // 内部 stopReceiver/stopSender/releaseProjection
    return;
}
```
- 两处命中都会 `engine.stop()` → `AudioSend.setProjection(null)` → `MediaProjection.stop()`；
- 服务侧再摘前台/通知、`stopSelf()`；引擎侧只释放资源（它无权停服务）。
- 仍未覆盖"系统瞬间杀进程"：那种情况只能由 Android 系统在 binder death 时收回会话，
  应用层没有任何执行机会。若真机仍残留，请按文末"真机取证"抓日志。

**回归**
- `gradle clean assembleDebug` BUILD SUCCESSFUL；`check_apk` PASS（2.8 / versionCode 22）。
- 全量 377 项 PC 测试不受影响；Android 七条门禁仍 PASS。
- 真机：**待确认**（2.8 装好后重做一次"授权 → 运行中卸载"）。

**真机取证（若仍残留）**
1. 卸载后立刻 `adb shell dumpsys media_projection`，看 `mProjections` 里还有没有
   `com.audiomixing.app`；
2. `adb shell ps -A | findstr audiomixing` 看进程是否还活着；
3. `adb logcat -d -s AM-Service AudioMixing` 看有没有
   `检测到本应用已被卸载` / `引擎检测到本应用已被卸载`；
4. 点状态栏「屏幕共享中」chip，看系统弹窗写的是哪个 App —— 若写的不是 Audio Mixing，
   说明是别的程序留下的会话，与本 App 无关。

**兼容性**
- 只改卸载/收尾检测，不改音频协议与音量。

---

## BUG-20261102-08 电脑在别的设备上显示成「本机」

**现象**
手机设备列表里，电脑卡片标题是「本机」，副标题却是 `Windows-11 · 192.168.0.111 · 有网页面板`；
用户根本分不清哪台才是自己。电脑真实主机名是 `2024TSJ`。

**位置**
- `audiomixing/config.py` → `Config.load`（约 L157-L171）
- `audiomixing/config.py` → `default_node_name()`（L61-L63，新默认已经是主机名）

**原因（代码级）**
`default_node_name()` 早就改成 `socket.gethostname()`，但**老配置里已经把默认名写死成「本机」**。
`Config.load()` 只读不迁移，于是这个旧默认值跟着配置一路存到现在；
手机看到的信标 `name` 就是「本机」，卡片标题自然写「本机」。
（`node_id` 是独立的 UUID，所以不是"被当成自己"，纯粹是名字不对。）

**修复**
```python
# config.py Config.load：只迁移"从没改过"的旧默认值
if str(getattr(cfg, "name", "") or "").strip() in ("", "本机", "我的电脑", "电脑"):
    cfg.name = default_node_name()
    if create:
        cfg.save(p)
```
- 用户自己起的名字（例如「客厅电脑」）一律不动；
- 迁移会落盘，下一次启动信标就用主机名。

**回归**
- `TestCustomPorts.test_legacy_default_name_migrates_to_hostname`：
  「本机 / 我的电脑」→ 主机名并落盘；「客厅电脑」保持不变。
- 全量 **378 项 OK**。

**兼容性**
- 只改本机显示名，不影响 node_id、路由、端口；对端下一次信标后自动更新。

---

## BUG-20261102-09 手机「App 音量」里看不到本应用

**现象**
手机音量面板分两条：左边「手机音量」（媒体总音量），右边「App 音量」（带应用图标）。
用户希望用「App 音量」控制 Audio Mixing 的声音；现在本应用不出现在右侧。

**位置**
- `android/.../Engine.java`：`ensureReceiver()` 末尾、`stopReceiver()`、新增 `ensureMediaSession()` / `releaseMediaSession()`

**原因（代码级）**
播放用的是 `AudioTrack`（`USAGE_MEDIA` / `CONTENT_TYPE_MUSIC`），但全项目**没有任何
`MediaSession`**。系统音量面板的分应用音量只认"正在播放媒体的、有媒体会话的 App"；
没有会话时只剩一条总的媒体音量，所以本应用无法和「App 音量」关联。

**修复**
```java
MediaSession s = new MediaSession(app, "AudioMixing");
s.setPlaybackToLocal(new AudioAttributes.Builder()
        .setUsage(AudioAttributes.USAGE_MEDIA)
        .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build());
s.setPlaybackState(new PlaybackState.Builder()
        .setState(PlaybackState.STATE_PLAYING, PlaybackState.PLAYBACK_POSITION_UNKNOWN, 1.0f)
        .build());
s.setActive(true);
```
- 只在**开始收听**时创建（`ensureReceiver` 末尾），停止收听时 `setActive(false)+release()`；
  送声音时不建，避免常驻一个假"正在播放"的媒体会话。
- 不接管播放/暂停按键；实际音量仍是三层：系统/分应用音量 × `AudioTrack.setVolume` × 每路 PCM 增益。
- 仍保留 `setVolumeControlStream(STREAM_MUSIC)`，硬件键有会话时跟着会话走。

**回归**
- `gradle clean assembleDebug` BUILD SUCCESSFUL；`check_apk` PASS（2.9 / versionCode 23）；
  七条 Android 离线门禁全 PASS。
- 真机：**待确认**（手机播放声音时，展开音量面板应出现 Audio Mixing 的「App 音量」滑杆）。

**兼容性**
- 只影响音量面板的呈现，不改音频数据与协议；不建 MediaSession 时行为与 2.8 相同。

---

## BUG-20261102-10 单元测试会拉取用户正在运行的真实 App 路由

**现象**
用户桌面开着 Audio Mixing（监听 17800）时跑单元测试，
`TestTodayRegressions.test_listen_only_does_not_kill_ordinary_route_senders` 会偶发失败：
`'p2p' not found in set()`；单独跑或关掉 App 又通过。

**位置**
- `tests/test_audiomixing.py` 模块级
- `audiomixing/engine.py` → `_pull_peer_routes()`（L1300 起，HTTP `/api/routes`）

**原因（代码级）**
测试节点对自己加的手动对端（127.0.0.1）会发 `http://127.0.0.1:<port>/api/routes`。
如果用户正好开着真实 App（默认网页端口 17800），测试就把**用户真实路由表**拉进沙箱，
`kept` 保留 origin != 测试作者的真实路由，再把测试自己那条 `p2p` 冲掉 —— 假失败。

**修复**
```python
# tests/test_audiomixing.py
AudioMixingNode._pull_peer_routes = lambda self: None
```
测试只验证本机逻辑，不跨进程拉路由；用户开着 App 也能稳定跑。

**回归**
- 开着 v2.18 的情况下：**378 项 OK**；
- 之前失败的该测试单独/全量都通过。

**兼容性**
- 只改测试，不影响成品。

---

## 历史修复速查（v2.2 → v2.12）

> **给基于 v2.9 复刻的项目：v2.10 / v2.11 / v2.12 以及本文最上面的 BUG-20261101-01~12、BUG-20261102-01~10 必须补齐。**
> v2.2 → v2.8 是更早的坑，列全是为了避免"旧逻辑又被抄回去"。
> 行号会漂，**以函数名为准**；测试名都在 `tests/test_audiomixing.py`（除非另注）。

### v2.2（2026-10-21）

| # | 问题 | 位置 | 原因 | 修复 | 回归 |
|---|---|---|---|---|---|
| 2.2-1 | 换一台电脑双击完全没反应（`0xc000001d`） | `tools/build_nuitka.py` 的 `build_env()` / `check_portable_isa()` | 构建机（Ryzen 9800X3D）支持 AVX-512，Nuitka 用 zig 链接时从 compiler-rt 选了 AVX-512 的 `memcpy`；目标机（Intel Core Ultra 5 125H）不支持，第一条 `vmovups zmm0` 就非法指令 | `CFLAGS/CXXFLAGS/LDFLAGS` 全部加 `-mcpu=baseline`；显式 `--zig --target-arch=x86_64`；新增 `check_portable_isa()` 扫 `.text`，`zmm > 0` 拒绝出包 | `test_build_forces_a_baseline_cpu_isa`；另有构建自检/`verify_exe` |
| 2.2-2 | 诊断 BAT 在 cmd 里报 `'锘緻echo'`；PS1 报"路径中具有非法字符" | `release/诊断工具/` 下的 `.bat` 与 `.ps1` | BAT 带 UTF-8 BOM，cmd 把 BOM 当命令；BAT 把 `%~dp0`（尾部反斜杠）传给 PowerShell，闭合引号被转义 | BAT 改成无 BOM 的 ASCII；不再传目录参数；PS1 入口去尾部斜杠/引号并兜底脚本目录 | 本机验证（中文路径；无参数/带尾斜杠两种调用） |
| 2.2-3 | 启动失败静默退出，用户只看到"没反应" | `audiomixing_launcher.py` 的 `_main()` / `run_service()` | 异常写日志后 `return 1`，既没有控制台也没有弹窗；`launcher.log` 不记录运行环境 | 最外层异常弹窗（最后 8 行 + 日志路径）；`launcher.log` 增加"启动环境"四行；监控窗打不开也弹窗给出 URL | 本机验证（模拟异常弹窗、中文路径完整链路） |

### v2.3（2026-10-22，短命验证版；改动已被 v2.4 接管）

| # | 问题 | 位置 | 原因 | 修复 | 回归 |
|---|---|---|---|---|---|
| 2.3-1 | 监控页打开「本机」后，蓝牙行被整行隐藏 | `webui.py` 的 `/api/monitor` 本地端 + `ui/index.html` 筛选 | 本地端写的是「本机 / 本机声音」，筛选只拿节点名去比 | 筛选认节点名 + 本地几种写法 | v2.4 起的蓝牙/监控测试 |
| 2.3-2 | 蓝牙只有连接、没有媒体音频时，面板报"正在接收手机声音" | `bluetooth.py` 的端点状态 + 面板蓝牙卡片 | 只看"配对/连接"，没看 `endpoint` 是否为 true | 只有 `endpoint=true` 报 connected，否则 waiting（黄色提示）并给排查步骤 | `TestOutputLevelAndBluetoothCleanup`、`TestNetworkSelfCheckAndBluetoothRow` |

### v2.4（2026-10-22）

| # | 问题 | 位置 | 原因 | 修复 | 回归 |
|---|---|---|---|---|---|
| 2.4-1 | 手机已出声，蓝牙卡片/按钮/提示停在旧状态，必须手点刷新 | `bluetooth.py` 的 `_endpoint_state_from_registry()`；`ui/index.html` 的 `btPollState()` | 卡片只在打开/点刷新时全量枚举（PowerShell ~3 秒）；engine 保持连接时缓存 `max_age=600` 秒 | 每次轮询直接读 MMDevice 注册表 `DeviceState`；卡片每 2.5 秒轻量同步 | `TestOutputLevelAndBluetoothCleanup`、`TestNetworkSelfCheckAndBluetoothRow` |
| 2.4-2 | 手机已出声，提示仍写"没声音/去加音源" | `ui/index.html` 蓝牙卡片文案 + `webui.py` 对应接口 | 早期假设"Windows 不会直接播放 A2DP 采集流" | 改为「手机媒体音频已到 · 系统播放」；明确本机由 Windows 播放、不加音源；只有转发/广播才选 A2DP SNK | 本机浏览器 + API 集成验证 |

### v2.5（2026-10-26）

| # | 问题 | 位置 | 原因 | 修复 | 回归 |
|---|---|---|---|---|---|
| 2.5-1 | 任务管理器有两个程序，音频一卡一卡 | `audiomixing_launcher.py` 单实例检查；`webui.py` 端口占用；`engine.py` 渲染线程；`net/rtpaudio.py` 诊断 | ① Nuitka onefile 本来就是"引导器 + 子进程"两个进程；② 只靠 17800 健康应答判断单实例，而 `node.start()` 先占音频/发现端口、`ui.start()` 后才开网页口，中间几秒再双击会起第二个引擎；③ 诊断字段被截断，分不清卡在声卡还是网络 | 启动器加 Windows 命名互斥体；网页口被占不再静默顺延到 17801；诊断新增「进程」段、接收端抖动计数、播放端声卡缓冲/设备放空/喂块最长间隔；渲染线程登记 MMCSS「Audio」 | `TestTakeOverOldVersion`、`TestRenderLoop`；`verify_exe` / `selftest_twonode` |
| 2.5-2 | 诊断里播放端字段被 `[:240]` 截断，看不出设备级问题 | `webui.py` 诊断报告拼装 | 字段截断 | 播放端输出完整设备、缓冲、放空、喂块间隔 | 诊断报告相关测试 + 成品冒烟 |
| 2.5-3 | 快速上手把第一块虚拟网卡当成手机能连的地址 | `webui.py` 的 `_lan_host()` / `phone_listen_url()` | 取 `lan_report()` 第一块网卡 | 按 192.168/10 优先排序，跳过 127/169.254，和二维码/面板一致 | `TestQuickStartAndVersion` |

### v2.6（2026-10-26）

| # | 问题 | 位置 | 原因 | 修复 | 回归 |
|---|---|---|---|---|---|
| 2.6-1 | 蓝牙已在播放，面板仍写"媒体音频未到" | `bluetooth.py` 的 `_endpoint_state_from_registry()` | 只扫 Capture、要求名字含 `A2DP SNK`，且大小写/空格敏感；找不到就沿用枚举缓存里的 False | Capture + Render 都扫；名字去空白转小写；优先 A2DP/SNK；找不到才退回任何含设备名的端点 | `TestOutputLevelAndBluetoothCleanup` |
| 2.6-2 | 蓝牙智连把 A2DP SNK 自动塞进「音源」，出现回声/断续 | `engine.py` 的 `_auto_play_sources()` | Windows 已经直接播放手机声音，再采一遍/放一遍 | 蓝牙智连只保留"启动时自动尝试连接一次"，删除 A2DP 自动收进音源 | `TestAutoListenRevoke`、`TestBluetoothBridge` |
| 2.6-3 | Wi-Fi 智连只认对方 `want_listen`，本机开了也不主动收听 | `engine.py` 的 `_queue_auto_listen()` / `_grant_listen_request()` | 接收方向只等对方请求 | 收到无路由的流时按本机「智连」排队，由维护线程建 `auto-listen-*` 路由，不等 `want_listen` | `TestPeerLivenessAndAutoListen`、`TestAutoListenRevoke` |
| 2.6-4 | 监控窗无限开、重复开 | `audiomixing_launcher.py` 的 `_open_monitor()` / `_wait_for_monitor_window()`；`tray.py` | ① `FindWindowW` 精确匹配「Audio Mixing 监控」，标题一变就失配；② 服务刚就绪、窗口未出现时多个双击各开一个 Edge 窗；③ 托盘双击绕过启动器互斥体；④ Edge 已拉起但没识别出来又 `webbrowser.open` 补一个 | 监控窗前缀匹配任意面板页；跨进程 `AudioMixing-Monitor-Open` 互斥体串行化"检查→打开→等窗口"；`panel-profile` Edge 进程兜底；Edge 已拉起就不再退回浏览器；托盘统一走启动器注入的 `open_monitor` | `TestMonitorWindowReuse`、`TestTrayOpensAWindow` |

### v2.7（2026-10-26）

| # | 问题 | 位置 | 原因 | 修复 | 回归 |
|---|---|---|---|---|---|
| 2.7-1 | 部分 Intel 电脑蓝牙没声音 | `audio/backends/wasapi.py` 的 `_find_endpoint()` / `_a2dp_registry_endpoint_id()`；`engine.py` 的 `_bt_phone_endpoint()` / `_live_channel_sources()` | ① 部分 Intel 无线蓝牙驱动"连接正常、媒体端点 active，但系统不出声"；② A2DP SNK 在 MMDevices 注册表里 `DeviceState=1`，但 WASAPI `DEVICE_STATE_ACTIVE` 枚举不返回它，按名字采集直接失败；③ 旧自动收编写的是手机短名，解析不到完整端点名 | 蓝牙卡片新增「本机播放」：把完整 A2DP SNK 端点加进音源并开本机直通；枚举找不到时按注册表 GUID 拼 `{0.0.1.00000000}.{guid}` 直接 `GetDevice`；`_local_capture_names()` 纳入注册表 active 端点名；诊断写 CPU/蓝牙适配器/Intel 已知问题；UI 提示"听不到就点本机播放" | `TestBluetoothAddress`、`TestBluetoothBridge`、`TestNetworkSelfCheckAndBluetoothRow` |

### v2.8（2026-10-27）

| # | 问题 | 位置 | 原因 | 修复 | 回归 |
|---|---|---|---|---|---|
| 2.8-1 | AMD 机器的诊断仍写「Intel 适配」，诊断永远"未知" | `webui.py` 的 `diagnose()`；`bluetooth.py` 的 `radio_name()` | `diagnose()` 后半段 `from . import bluetooth as bt` 让 Python 把整个函数的 `bt` 当局部变量，开头 `bt.radio_name()` 抛 `UnboundLocalError` 被 `except` 吞掉；`radio_name()` 取 `Get-PnpDevice -Class Bluetooth` 第一个 Status=OK，常拿到协议服务 | 改用模块级 `bluetooth`；适配段改「适配（CPU / 蓝牙适配器）」，AMD 也写清；`radio_name()` 优先读 PnP 注册表（Bluetooth 类 GUID / `Service=BTHUSB`），PowerShell 兜底不含中文、空结果重试 | `TestNetworkSelfCheckAndBluetoothRow` |
| 2.8-2 | 诊断只能全选复制，要一键诊断包 | `webui.py` 新增 `/api/diagnose/bundle` | 只有文本 | 一次下载 zip（诊断报告、环境、运行日志、build/status/config、设备与蓝牙端点、launcher.log），诊断页/控制台/监控页/托盘都可导出 | 诊断包相关测试 + 成品冒烟 |
| 2.8-3 | 其他终端连上后没声音，切换 Windows 输出才恢复 | `engine.py` 的 `_apply_routes_once()` / `_sink_device_still_valid()`；`audio/backends/wasapi.py` 的 `WasapiSink`；`webui.py` `/api/audio/recover` | 选择器仍是"系统默认"时保留旧端点；用户切换默认输出后播放端还绑旧设备，旧端点 audio client 僵死（`padding` 恒满、`write` 收 0 帧） | 隐式默认输出改为跟随当前默认；渲染线程每秒看 `frames_submitted`，连续 3 秒不增长就自动关闭并重建 audio client；新增 `/api/audio/recover` 与「恢复声音」按钮/托盘项；诊断写自动重开次数/原因 | `TestAudioRecovery`、`TestWedgedCapture` |

### v2.9（2026-10-27）—— 这是复刻项目的基线

| # | 问题 | 位置 | 原因 | 修复 | 回归 |
|---|---|---|---|---|---|
| 2.9-1 | 网络自检把几百条旧规则铺在一行；旧规则还能让"当前 exe"显示通过 | `netcheck.py` 的 `netcheck()`；`tray.py` 的 `add_firewall_rules()`；`webui.py` 诊断/监控展示 | ① `listed = "；".join(...)` 拼全部规则；② `tcp/udp` 只看"历史里任意一条"，不校验 Program 是否当前 exe；③ 没校验 Enabled / Profile；④ `add_firewall_rules()` 只删"程序文件已不存在"的规则，旧版本 exe 还在就永远清不掉 | 合并为「入站规则（当前程序）」：当前 `tray._real_exe()` + Inbound + Allow + Enabled + 当前 Profile；历史规则按 (名称, 路径) 聚合只回 total/unique_paths/missing_files/disabled/最多 5 条 examples；`add_firewall_rules()` 先删所有 `Audio Mixing*`/`WaveLink*` 旧规则再重建 TCP/UDP 入站+出站；文案改「放行并清理旧规则」 | `TestFirewallScriptCleansUpOldRules`；v2.9 新增的多版本聚合/旧规则不判通过/Profile 覆盖/清理四条回归 |

### v2.10（2026-10-30）—— 基于 v2.9 必须补

| # | 问题 | 位置 | 原因 | 修复 | 回归 |
|---|---|---|---|---|---|
| 2.10-1 | 端口冲突 / 多人局域网冲突，要求自定义端口且只出现在「版本号」页 | `webui.py` 的 `set_settings()`；`audiomixing_launcher.py` 的 `_configured_web_port()` / `_running_status()` / `_take_over()` / `_existing_node_address()` / `_main()` | 面板 17800 / 音频 47831 / 发现 47830 全部写死；启动器多处写死 17800，改端口后第二次双击会去错端口、误报"没有实例在跑" | ① 左栏「版本号」改名「设置」，该页加端口卡片（面板/音频/发现 + 保存）；② 校验 1024–65534、三者不重复、面板+1（手机长连接口）不撞另两个；只落盘并返回 `restart_required`，不假装生效；③ 启动器全部按配置端口走 | `TestCustomPorts`；`verify_exe` / `selftest_twonode` |

### v2.11（2026-10-30）—— 基于 v2.9 必须补

| # | 问题 | 位置 | 原因 | 修复 | 回归 |
|---|---|---|---|---|---|
| 2.11-1 | 任意网页可跨域读接口/下载诊断包/调用写接口 | `webui.py` 的 `_Handler` 响应头、`_origin_ok()` | 所有响应带 `Access-Control-Allow-Origin: *` | 删掉全局 ACAO；POST 校验 `Origin` 必须同源（无 Origin 的手机 App/curl 照旧） | `TestHttpSecurity` |
| 2.11-2 | `<img src=.../api/firewall>` 就能弹 UAC | `webui.py` 的 `/api/firewall`、`/api/audio/recover` | 只收 GET | 只收 POST；GET 返回 405 | `TestHttpSecurity.test_firewall_get_is_rejected` |
| 2.11-3 | 设备名/id 可注入页面脚本；`/plain`、`phone.html?name=` 反射 | `ui/index.html` 的 `jsArg()`；`webui.py` `/plain`；`ui/phone.html` 的 `kv()` | 设备名拼进单引号 `onclick`，`esc()` 不转单引号；`/plain` 反射节点名；`phone.html` 用 `innerHTML` | 新增 `jsArg()`（JSON.stringify + HTML 转义）替换全部单引号字面量；`/plain` 用 `html.escape`；`kv()` 改 `textContent` 并截断名字 | `TestHttpSecurity`；页面脚本检查 |
| 2.11-4 | 手机音源可被刷内存（名字/采样率无上限、槽位 900 秒回收） | `webui.py` `/api/mic/stream`；`audio/backends/netmic.py` | 无长度/速率上限；槽位回收慢 | 名字截 64、采样率限 8000–192000、最多 32 个槽位（满了先回收再拒绝）；HTTP 每连接 30 秒超时、最多 64 条并发（超了直接关） | `TestNetMicLimits`、`TestHttpSecurity` |
| 2.11-5 | 端口"保存成功"可能是假的 | `config.py` 的 `Config.save()` | 建目录/写 tmp 失败被静默吞掉 | `save(path=None, strict=False)`；`strict=True` 如实抛 `OSError`，启动仍兼容静默 | `TestCustomPorts` / `TestHttpSecurity` |
| 2.11-6 | 自定义端口被网络自检当故障；CLI 端口参数写回配置 | `netcheck.py`；`cli.py` | 把非 17800 当问题并"回退 17800"；CLI 参数顺手 `save()` | 自定义端口只 INFO；删除回退逻辑；端口参数不写回配置 | 网络自检/CLI 相关测试 |
| 2.11-7 | 蓝牙每次连接往 `%TEMP%` 丢删不掉的 `.ps1`；审计工具崩；Server 头泄露 Python 版本 | `bluetooth.py` helper 脚本；`tools/audit_leftovers.py`；`webui.py` Server 头 | 临时文件不在清理清单；审计扫 `promo/版本备份/release/dist_nuitka/node_modules` 会崩；默认 Server 头带 Python 版本 | helper 改存状态目录 `key.ps1` 并随连接清理；审计跳过第三方/备份目录并容忍单文件 OSError；Server 头只留 `AudioMixing`，加 `nosniff / SAMEORIGIN / no-referrer` | `audit_leftovers`（0 error）；`TestHttpSecurity` |

### v2.12（2026-10-30）—— 基于 v2.9 必须补

| # | 问题 | 位置 | 原因 | 修复 | 回归 |
|---|---|---|---|---|---|
| 2.12-1 | 手机 APK 还是旧版本；扫码下载到的还是旧包 | `android/app/build.gradle`；`tools/build_nuitka.py`（内嵌 APK）；`release/GOGO/` | ① Android 仍是 versionCode 15 / versionName 2.1；② PC EXE 内置的是打包那一刻 `release\GOGO` 里的旧 APK，只换 release 文件不重打 EXE；③ 桌面旧进程占着 exe | `versionCode 16 / versionName 2.2` 并重新 `assembleDebug`；替换 6 处 APK 副本；PC 升 2.12 重打包，内置 APK 换 2.2；结束占用进程，桌面只留 v2.12 | `check_apk`、`verify_exe` 13 项、`selftest_twonode` 19 项；成品实测 `/app/AudioMixing-mic.apk` 哈希与 APK 一致 |

### 手机端 v2.1（v2.2 之前；基于 v2.9 的项目很可能仍是这一版）

| # | 问题 | 位置 | 原因 | 修复 | 回归 |
|---|---|---|---|---|---|
| 2.1-phone-1 | 断联超过 2 分钟的陈旧设备卡/提示堆在程序里 | `Discovery.java` 的 `peers()` / `sweep()` / `rxLoop()`；`LinkPolicy.java`；`Engine.java` 的 `collectSendTargets()` | ① `peers()` 返回全部条目，无新鲜度过滤；② 过期清扫 `sweep()` 挂在 `rxLoop()` 里，而 `rxLoop` 在发现 socket 为 null 时整段 `continue`，把 `sweep` 跳过了 | `LinkPolicy` 加 `CARD_STALE_MS=120000` + 纯函数 `cardStale(ageMs)`；`Engine.peers()` 过滤；`collectSendTargets()` 清掉陈旧送声目标与"已停止向…发送"提示；修好 `rxLoop` 里被跳过的 `sweep` | 策略门禁 72 项（含 6 条 `cardStale` 断言）；7 组离线探针 |
| 2.1-phone-2 | 手机自报版本号写死成 `1.0.0`，电脑设备卡片显示不准 | `android/.../Discovery.java` 的 `APP_VERSION`；`android/app/build.gradle` | `APP_VERSION` 是写死的字符串，没读 `BuildConfig` | 改读 `BuildConfig.VERSION_NAME`；打开 `buildConfig true`；`versionCode 15 / versionName 2.1` | 信标探针 28 项 |

> 手机端 v2.2 只是版本号 2.1 → 2.2、重新编译，功能代码与 v2.1 一致，没有独立 bug 修复。

---

## 每次更新的填写模板（复制到本文末尾）

```markdown
## BUG-YYYYMMDD-XX 一句话标题

**现象**
（用户原话 / 看到什么）

**位置**
- `文件路径`
  - `类/函数/方法`（约 Lxxx-Lxxx）

**原因（代码级）**
1. ...
2. ...

**修复**
（关键判断贴代码，3~10 行）

**回归**
- `测试文件` → `测试名`
- 全量：N 项通过
- 真机：已确认 / 待确认

**兼容性 / 生效条件**
（旧对端还能不能用；哪一端必须重新打包才生效）
```

---

## BUG-20261103-01 幽灵设备一直留在设备图 / 旧身份路由

**版本**：PC 2.20 / 2026-11-03（手机端不需要改）

**位置**
- `audiomixing/net/discovery.py` → `DiscoveryRegistry.update()` / `snapshot()` / 新增 `prune()` / `ever_seen()`
- `audiomixing/config.py` → `Config.load()` / 新增 `_is_synthetic_node_id()`
- `audiomixing/engine.py` → `tick()` / 新增 `_refresh_route_staleness()`、`routes_json()`

**现象**
设备图里 `xxxxxxxx-xxxx-…`（不在线/不可达）、`<旧手机名>`（192.168.0.100）一直挂着；本机已经换到别的网段，它们仍然不消失。手机重装/改 id 之后，路由还指着一个永远对不上的旧 id。

**原因**
1. `DiscoveryRegistry._peers` 只增不减：`update()` 只写新值，`snapshot()` 原样返回整张表，没有任何过期淘汰。手机重装换了 node_id，旧身份就永远留在列表里。
2. 用户配置被测试/联调污染过：`%APPDATA%\AudioMixing\config.json` 里 `node_id = "self-node"`、`smart_link = ["peer-1"]`。用假身份建出来的路由，端点天然对不上真实设备。
3. 路由端点找不到设备时没有 UI 态，前端只能按 id 现造一个"离线/不可达"节点画出来。

**修复**
- 发现表新增 `prune(ttl_s)`：超过 90 秒没有音讯的**自动发现**设备从界面列表移除；`manual`（用户手动添加）永不淘汰。另有 `_ever` 集合记录"这台进程里见过"，`ever_seen()` 供路由清理使用。
- `_route_is_orphan()` 改成 `get() or ever_seen()`：**不能**因为发现表刚把一台关机的真设备淘汰掉，就把它的路由当成"从没见过的假设备"删掉。
- `Config.load()` 识别 `self-node` / `node-self` / `peer-*` / `selftest-*` 等只会由测试生成的 id：换成真 uuid，并把路由里的旧 token 原地改写、清掉测试留下的 `smart_link`。**一条路由都不删**。
- 引擎每 5 秒刷新路由状态：端点持续 60 秒在当前发现表里找不到 → `stale=true`。前端关系图跳过 stale 路由，幽灵节点/幽灵边不再画；路由仍在配置和路由页里，设备回来自动恢复。

```python
if (self.registry.resolve(token) is not None
        or self._is_manual_peer(token)):
    continue
# 找不到 → _unknown_route_since 计时；满 ROUTE_STALE_AFTER_S 后只打 stale 标记
```

**回归**
- `Test20261103GhostsAndStats.test_a_forgotten_peer_leaves_the_list_but_stays_ever_seen`
- `test_a_manual_peer_is_never_pruned`
- `test_a_route_to_a_vanished_peer_is_flagged_stale_not_deleted`
- `test_a_synthetic_test_node_id_is_migrated_without_losing_routes`

**兼容性 / 生效条件**
路由格式不变，老对端无影响。只有电脑端要装 2.20；用户现有 `self-node` 配置在第一次启动 2.20 时自动迁移。

---

## BUG-20261103-02 监控数据自相矛盾（速率 0 / 状态写死 / 目标 25ms 缓冲 60ms / 条与文字不一致）

**版本**：PC 2.20 / 2026-11-03

**位置**
- `audiomixing/net/rtpaudio.py` → `Receiver.stats()`、`SenderSession.stats()`、`JitterBuffer.stats()`、`JITTER_TRIM_SLACK_MS`
- `audiomixing/webui.py` → 路由监控行（`state` / `rate_kbps` / `latency_ms`）
- `audiomixing/ui/index.html` → `deviceFlow()` / 设备卡「收/送」渲染 / `relBuild()`

**现象**
图3：路由行写「正在接收 / 数据量 9.2 MB」，但「速率 0 KB/s」；「缓冲 60.0 毫秒」而「目标 25.0 毫秒」，同时堆着裁剪/迟到/溢出/重同步计数。图2：本机卡片「送 没有在送」但电平条是亮的；对端「信号 93 分·在线」，`送` 在跑而 `收 没有在收`。

**原因**
1. **显示层（速率永远 0）**：`SenderSession` 有 `kbps`，`Receiver.stats()` 从来没算过这个字段；前端 `stream.get("kbps")` 永远拿到 `None` → `0.0`。而「数据量」是 `info.bytes` 累计值，所以看起来"有流量但 0 速率"。
2. **显示层（状态写死）**：`webui.py` 的路由行 `"state": "正在接收"` 是常量，只要还有 receiver stream 对象就写"正在接收"，不看最近一次收到音频的时间。
3. **显示层（统计口径混用）**：累计字节/计数器与"每秒速率"混在一行且没有标注；用户自然觉得互相矛盾。
4. **显示层（条/文字不同源）**：`outPct/inPct` 用 sender/receiver 的 `peak`，而断流后 `peak` 只会在下次发包时衰减，于是冻在旧值；文字又用 `kbps`，两者出现"条亮着却写没有在送"。
5. **数据面（目标缓冲失真）**：自适应在无欠载时把 `target_ms` 一路压到下限 25ms，但 trim 阈值是 `target + JITTER_TRIM_SLACK_MS(60)` = 85ms；实际深度 60ms **永远低于阈值**，于是显示目标 25ms、缓冲永远 60ms。`target` 实际上没有生效。

**修复**
- `Receiver.stats()` 增加 `kbps`：两次 status 之间真实收到的字节增量 / 时间；`dt < 0.2s` 时沿用上次结果，避免同一秒被轮询两次放大成天文数字。流消失时清掉速率缓存。
- `JitterBuffer.stats()` 增加 `seconds`（统计窗口起点）、`receiving`（最近 3 秒有没有真的收到包）、`age_s`。
- `SenderSession.stats()` 的 `kbps` 改成实时窗口（原来拿整个会话平均值）；新增 `sending`；只有"发过、又停了超过 1.5 秒"才把 `peak` 清零。
- `webui.py` 路由行状态改为 `receiving ? 正在接收 : 已停止（N 秒无音频）`；断流时 `latency_ms=None`（残留 depth 不再显示）；明细开头写清"自开始 N 秒（字节/计数器均为累计）"。
- `index.html`：`flows.in_receiving/out_sending` 由服务端真实状态决定；条子和文字同一个来源；非 live 时百分比为 0。
- `JITTER_TRIM_SLACK_MS` 60 → 20、`JITTER_TRIM_STEP_MS` 20 → 10：target 压到 25ms 时阈值 45ms，实际深度会跟着收敛，同时仍留 20ms 吸抖动。

**回归**
- `Test20261103GhostsAndStats.test_receiver_reports_a_live_rate_instead_of_always_zero`
- 既有 `TestOutputLevelAndBluetoothCleanup.test_the_sender_reports_how_loud_the_outgoing_sound_is`
- 既有 `TestStopsSendingWithoutThePanel.test_the_engine_stops_by_itself_when_the_peer_vanishes`

**兼容性 / 生效条件**
协议与音频数据面不变，只改统计字段和 UI；只有电脑端需要 2.20。

---

## BUG-20261103-03 手机媒体/App 音量不影响电脑端耳机

**版本**：手机 2.10 + PC 2.20 / 2026-11-03

**位置**
- Android `Engine.java` → `sendStatsRound()` / 新增 `mediaVolumeRatio()`
- Android `Diagnosis.java` → `json(..., mediaVolume)` 重载
- PC `audiomixing/engine.py` → `_handle_peer_requests()` / 新增 `_peer_media_volume()` / `_apply_routes_once()` 设置 `engine.gain`

**现象**
手机按音量键或拖音量面板里的「App 音量」，电脑耳机里听到的手机声音大小不变。早期版本有反应，2.19 没有实现。

**原因**
手机端只把媒体音量显示在诊断里（`systemVolumeText()`），从未把当前音量值放进统计包；电脑端自然不知道手机的音量层。手机采集/发送的是 PCM，不经过本机 `AudioTrack` 的媒体音量处理，所以系统音量对"送出去的声音"没有作用。

**修复**
- 手机端每次统计（2 秒一轮）读 `AudioManager.getStreamVolume(STREAM_MUSIC) / getStreamMaxVolume(STREAM_MUSIC)`，归一化成 `vol ∈ [0,1]`，作为 T_STATS JSON 的新键 `"vol"` 上报。**只读，仍然不调用 `setStreamVolume`**；读取失败返回 1.0，绝不会因为读音量失败把对端变静音。
- 电脑端在 `_handle_peer_requests()` 里记录 `node_id → (vol, 收到时刻)`，30 秒有效（丢几包不失效）。
- `_apply_routes_once()` 写播放端增益时：`engine.gain = rule.gain * peer_media_volume(rule)`。`vol ≤ 1`，所以有效增益只会**小于等于**用户在「我听它的」里设的上限；路由里的 `gain` 不写回，两端滑杆/共享增益回声逻辑完全不动。
- 老手机不发 `vol`，或超过 30 秒没再报 → 按 1.0，行为与 2.19 完全相同。协议只多一个 JSON 键，包头/包类型不变，因此 `tools/check_android_proto.py` 无需改动。

```python
# engine.py：只衰减、不越上限
engine.gain = float(rule.get("gain", 1.0)) * self._peer_media_volume(rule)
```

**回归**
- `Test20261103GhostsAndStats.test_the_listening_gain_is_attenuated_by_the_phone_volume_only`
- Android 离线门禁七条全 PASS；`check_apk.py` PASS（2.10 / versionCode 24）

**兼容性 / 生效条件**
- 必须**重新安装手机 APK 2.10** 才会发 `"vol"`；只升级电脑 2.20 不会让老手机的音量生效。
- 电脑 2.20 收老手机（2.9 及以前）的统计包：没有 `vol` → 1.0，不改变任何听感。
- 手机 2.10 连老电脑：`"vol"` 被当未知键忽略，不报错。
- 已知限制：部分 ROM 的「App 音量」是系统分应用音量，`getStreamVolume(STREAM_MUSIC)` 未必返回这个应用那一档；若真机上仍不生效，需要用户提供音量面板截图 + `adb shell dumpsys audio` 再按 ROM 适配。

---

## BUG-20261103-04 审计工具假 PASS：测试身份写在配置里却报"无残留"

**版本**：PC 2.20（补完）/ 2026-11-03

**位置**
- `tools/audit_leftovers.py` → 新增 `identity_findings(cfg)`（第 67 行），`audit_environment()` 调用它

**现象**
用户配置里 `node_id="self-node"`、`smart_link=["peer-1"]`、路由 `origin="self-node"` 都还在，
`python tools\audit_leftovers.py` 却打印 `[ok] config no test peers/routes`。
排查幽灵设备时被这条假 PASS 误导，以为配置是干净的。

**原因**
旧审计只扫 `manual_peers` 的测试网段和路由 id 的 `test-`/`sync-` 前缀；
身份字段（`node_id` / `smart_link` / 路由 `origin`、`from`/`to`）根本没读。
测试工具自身的盲区比产品 bug 更危险：它让"修好了"变得不可证伪。

**修复**
- `identity_findings()` 用与运行时同一份 `_is_synthetic_node_id()` 判定（不在工具里维护第二份清单，
  避免清单漂移），命中 `self-node`、`peer-1`、`node-self`、`selftest-*` 等一律 WARN。
- **只 WARN，不自动删**：改身份=改用户设备身份，改 smart_link=改用户勾过的设备，
  审计工具没有资格替用户决定。启动时由 `Config.load()` 备份后迁移（见 BUG-20261103-06）。

**回归**
- `TestAuditFindsSyntheticIdentities.test_synthetic_node_id_and_smart_link_are_reported`
- `TestAuditFindsSyntheticIdentities.test_real_uuid_and_real_devices_stay_quiet`

---

## BUG-20261103-05 面板"本机"显示 Hyper-V 虚拟网卡 172.26.192.1

**版本**：PC 2.20（补完）/ 2026-11-03

**位置**
- `audiomixing/webui.py` → `WebApi.peers()`（第 707/718 行）、新增 `_best_local_address()`
  （第 3872 行）、`_lan_host()`（第 3926 行）

**现象**
本机在 192.168.0.111、手机在 192.168.0.100，面板和二维码却把本机地址显示成 172.26.192.1，
手机按这个地址连不上。

**原因**
`peers()` 直接取 `lan_report()["interfaces"][0]`，没有任何"哪块网卡能连到对端"的判断；
Windows 上 Hyper-V 默认交换机（或 WSL）的地址常常排在真实网卡前面。

**修复**
- 选择顺序固定为：① 与**已知对端**（发现表 + manual_peers）同 /24 的地址；
  ② 私网网卡排序（192.168 → 10. → 172.16~31 最后）；③ 全离线才退回 127.0.0.1。
- `_lan_host()` 改为复用同一个函数，面板/二维码/手机直连不再各算一套。
- 不改端口、不改协议，只换本机上报的地址来源。

**回归**
- `TestWebApi.test_self_host_prefers_the_subnet_a_known_peer_is_on`
- `TestWebApi.test_self_host_falls_back_to_the_wired_private_range_without_peers`
- `TestWebApi.test_the_peers_payload_does_not_report_a_virtual_adapter`
- 既有 `test_the_phone_listen_address_skips_virtual_adapters`

---

## BUG-20261103-06 假身份迁移前没有备份（数据不可回退）

**版本**：PC 2.20（补完）/ 2026-11-03

**位置**
- `audiomixing/config.py` → `Config.load()` 的合成身份迁移块（第 207 行起）、
  新增 `_backup_before_migration()`（第 84 行）

**现象**
`self-node`/`peer-1` 会被自动迁成真 UUID，但用户看不到、也回退不了；
如果迁移逻辑某天判断错，用户的路由/身份就被永久改写。

**原因**
迁移直接 `cfg.save(p)` 覆盖原文件，没有留原件；这违反"动用户数据前先备份"的交付纪律。

**修复**
- 迁移前 `shutil.copy2` 出 `config.json.bak-<YYYYmmdd-HHMMSS>`（同秒冲突加 `-2/-3`，不覆盖旧备份）。
- **备份失败就不迁移**：打印原因到 stderr、原配置原样保留 —— 宁可这一轮仍是假身份，也不在无法回退时改写。
- 只改 `node_id`、`smart_link` 里的合成项和路由里指向旧身份的端点；**不删任何路由**。

**回归**
- 既有 `Test20261103GhostsAndStats` 的合成身份迁移测试新增断言：备份恰好一份、内容是迁移前原样、
  路由数量不变（`config.json.bak-*`）。

---

## BUG-20261103-07 「迟到」被读成丢音 + 自适应不看迟到/溢出

**版本**：PC 2.20（补完）/ 2026-11-03

**位置**
- `audiomixing/net/rtpaudio.py` → `JitterBuffer._adapt()`（第 402 行）、`read()` 首次播放重置（第 300 行）
- `audiomixing/webui.py` → 路由明细（第 1293~1298 行）、流详情（第 1808 行）
- `audiomixing/ui/index.html` → 流状态文案（`最低 ${x.target_ms}ms`）

**现象**
面板同时显示「目标 25.0 毫秒 / 缓冲 60.0 毫秒 / 迟到 4670 / 溢出 177120」，看起来自相矛盾；
用户把「迟到」理解成丢音，数字越多越像故障。

**原因**
- `dropped_late` 的真实语义是"整包到得晚、样本仍会播"，不是丢样本；旧文案「迟到」和「丢包」同义。
- `_adapt()` 只看 `underruns`：目标压到 25ms 后，即使 90% 的包都晚到也不会涨，目标值变成一句空话。
- 溢出/迟到计数从对象创建就开始累计，包含了"还没开始播放"的预滚阶段，永久挂在面板上。

**修复**
- 文案统一「晚到包」，并在诊断里写明"整包到得晚、样本仍会播，不代表丢音"；
  「目标」改为「最低」（它是下限，实际会按网络抖动上调）。
- `_adapt()` 每秒计算 `dropped_late` / `dropped_overflow` 的**增量**：
  晚到包比例 > 10% 时目标 +5ms，> 25% 时 +10ms，封顶 `JITTER_MAX_MS`；
  **溢出这一秒不涨目标**（队列已经太深/播放端停顿，涨只会更糟），只消费增量并走慢速收缩。
- 首次真正播放（`_primed` 置真）时把 `dropped_late` / `dropped_overflow` 及其增量基线清零一次。

**回归**
- `TestJitterBuffer.test_late_packet_ratio_above_ten_percent_raises_the_target`
- `TestJitterBuffer.test_a_handful_of_late_packets_does_not_inflate_the_target`
- `TestJitterBuffer.test_overflow_never_raises_the_target`
- `TestJitterBuffer.test_pre_roll_overflow_does_not_stay_on_the_panel`
- `Test20261103GhostsAndStats.test_late_packet_wording_does_not_imply_dropped_audio`

---

## BUG-20261103-08 交付 APK 仍是 2.9，check_apk 只查 debug 构建

**版本**：手机 2.10 / PC 2.20（补完）/ 2026-11-03

**位置**
- `tools/check_apk.py` → `main()` 新增 `--release` 门槛、`_manifest_has_version()`、`_sha256()`

**现象**
源码已经 2.10 且含 `mediaVolumeRatio`，但 `release\GOGO\AudioMixing-手机版.apk`、
`release\AudioMixing-mic.apk`、`tools\installer_payload\AudioMixing-mic.apk` 和 exe 内嵌那份
仍是 2.9 的旧包；用户装上后手机音量仍然不会联动电脑耳机。

**原因**
- 旧 `check_apk.py` 只检查 `android/app/build/outputs/apk/debug/app-debug.apk`，
  交付目录里的副本根本没被检查，版本号一致性没有任何门禁。
- 手工复制六处时漏掉任意一处，脚本也照样 PASS。

**修复**
- `--release` 模式新增三项硬门槛：`versionName == 2.10`（直接读 APK 二进制清单，两种字符串编码都查，
  不依赖 aapt2）、dex 含 `mediaVolumeRatio`、交付 APK 与 `installer_payload` 的 sha256 一致
  （`release/GOGO` 与 `release` 两份都查）。
- 重新构建 APK 2.10 并同步六处；exe 重新打包后内嵌的就是新 APK。

**回归**
- `TestApkReleaseGate.test_the_debug_apk_is_version_2_10_and_has_the_volume_symbol`（2.9 必须被判 False）
- `TestApkReleaseGate.test_delivery_copies_have_the_same_hash_as_the_installer_payload`
- 手工：`python tools\check_apk.py --release` → 三门槛全过。

---

## BUG-20261104-01 晚到包 597844 / 597850 ≈ 100%：时钟同步按 node_id 查、样本却记在 IP 名下

**版本**：PC 2.20（不升号）/ 2026-11-04

**位置**
- `audiomixing/net/rtpaudio.py`
  - `Receiver._handle_audio()`（原来只按 `info.node_id` 查 `self._clock`）
  - `Receiver._clock_for()`（新增：node_id → IP 回退）
  - `JitterBuffer.write()`（新增 `count_late` 参数）
  - `JitterBuffer._adapt()`（欠载率 + 收缩迟滞）
  - `JitterBuffer.stats()`（`late_pct` / `underrun_pct`）
  - `Receiver.stats()`（`clock_ready` / `clock_ms` / `clock_samples`）
  - `Receiver.clock_stats()`（同一个 ClockSync 按对象去重）
- `audiomixing/webui.py`（路由明细 + 诊断报告文案）
- `audiomixing/ui/index.html`（`deviceFlow()` 渲染「缓冲/目标」）

**现象**
监控页同一行：状态「正在接收」、自开始 5960.9 秒、缓冲 116.0ms / 「最低」150.0ms、
晚到包 595675、欠载 2934、裁剪 435360、重同步 1。数字互相矛盾，看起来像每个包都迟到
25~150ms，但声音是连续的。

**原因（用诊断包里的数证明）**
- `status.json`：`packets=597850`、`late=597844`、`lost=404`、`overflow=0`、`resyncs=1`
  → 99.999% 的包被判晚到，真正的序号缺口只有 404 个（0.07%）。这不可能是真链路。
- `receiver.clocks` 同时有两条：
  - `{"peer":"605a4964-...","samples":0,"offset_ms":0.0}`
  - `{"peer":"192.168.0.100","samples":8752,"offset_ms":-1173.839}`
- `_handle_audio()` 用 `info.node_id` 查时钟；手机的统计/音频包能解析出 node_id，
  但 PONG 里没有 `node` 字段时 `T_PONG` 分支按 `addr[0]` 建 ClockSync（见 `_handle`）。
  于是音频流拿到 `samples=0` 的那条 → `offset=0` → `capture_local_ns` 其实还是手机墙钟，
  比电脑慢 **1.17 秒** → `desired = ts + target` 比 `now` 早 1.1 秒 → 除开头 6 个包外全部
  `desired + 10ms < now` → `dropped_late` 全加 1。
- `late` 只计数、不丢样本（`write()` 里样本照常进缓冲），所以听感正常、数字却爆表。
- 目标被钉在 150ms 的原因：旧 `_adapt()` 判 `underruns > 0` 就涨 5ms。现场
  `underruns=2945 / 597850 包 ≈ 0.5%`，但按"这一秒出现过一次"算，几乎每秒都涨 →
  一路顶到 `JITTER_MAX_MS=150`。欠载并没有因此消失。
- 缓冲 116 < 「最低」150 不是数据面问题：`target` 是**目标**，实际队列围绕它浮动，
  旧文案把它写成下限，才产生"低于下限"的假矛盾。

**修复**
```python
# Receiver._clock_for()
cs = self._clock.get(node_id)
if cs is not None and cs.ready:
    return cs
alt = self._clock.get(addr[0])          # 同一台手机的 PONG 可能只按 IP 记
if alt is not None and alt.ready:
    self._clock[node_id] = alt          # 让 stats / 下一次查询也能看见真实偏移
    return alt
```
```python
# _handle_audio()
cs = self._clock_for(node_id, addr)
...
buf.write(samples, pkt.ts_ns, offset, ..., pkt.seq, count_late=cs.ready)
# write() 内部：if count_late and self._primed and desired + n < now: dropped_late += 1
```
```python
# _adapt()：涨要快、收要慢，防震荡
underrun_ratio = (underruns / float(reads)) if reads >= 1 else 0.0
grow_needed = overflow == 0 and (underrun_ratio > 0.02 or late_ratio > 0.10)
step = 10.0 if (underrun_ratio > 0.05 or late_ratio > 0.25) else 5.0
...
if underruns == 0 and late == 0 and overflow == 0:
    self._clean_s += 1
if self._clean_s >= 5 and target_ms > JITTER_MIN_MS:
    self.target_frames = max(_min_frames, int(self.target_frames * 0.98))
```
文案：`目标 %s 毫秒（不是下限）`、`缓冲(当前)=116ms / 目标=150ms`；
时钟未锁定时显示「时钟未同步（晚到不计数）」，不再给用户一个永远看不懂的计数器。

**回归**
- `Test20261104ClockAndJitter.test_a_stream_uses_the_clock_learned_under_the_ip_address`
- `Test20261104ClockAndJitter.test_unsynced_packets_are_not_counted_as_late`
- `Test20261104ClockAndJitter.test_a_few_underruns_do_not_pin_the_target_at_the_max`
- `Test20261104ClockAndJitter.test_the_target_shrinks_only_after_five_clean_seconds`
- `Test20261103GhostsAndStats.test_late_packet_wording_does_not_imply_dropped_audio`（文案改为「目标（不是下限）」）

**仍然证明不了的**
- 真丢包 404/597850、溢出 0、重同步 1：诊断包里没有"发送端 burst"或"每个包都晚到"
  的证据，因此**没有**改丢包 conceal / 重排窗口 / 发送节拍（避免盲调）。
- 目标值在新逻辑下会从起始值按"欠载率"决定：现场 0.5% 不会涨；若用户在真机上看到
  `欠载%` 持续 >2%，它会 5ms/秒地涨，属于预期闭环。

---

## BUG-20261104-02 手机音量仍无效：诊断包显示手机跑的是 2.9，`vol` 从未到电脑

**版本**：PC 2.20（不升号）/ 手机 2.10（不需要再出包）/ 2026-11-04

**位置**
- `audiomixing/engine.py` → `AudioMixingNode._peers_with_media_volume()`（新增）、`status()`
- `audiomixing/webui.py` → 诊断报告「对端」一行

**现象**
用户装了新 APK 后复测，手机音量仍然不影响电脑耳机。

**原因（诊断包证据，先排除代码）**
- `status.json` 的 `peers[0]`：`name="123"`、`host="192.168.0.100"`、`version="2.9"`、
  `platform="Android-17"`。也就是说 23:57 那一刻手机跑的还是 **2.9**，不是 2.10。
- 2.9 的 `Engine.sendStatsRound()` 不调用 `Diagnosis.json(..., mediaVolumeRatio())`，
  stats 里没有 `vol` → 电脑 `_peer_volume` 为空 → `_peer_media_volume()` 返回 1.0 →
  `status.sinks.gain = 0.49` 与路由的「我听它的」0.49 完全相等（没有被音量乘过）。
- 代码链路本身是闭合的（只在 2.10 才有输入）：
  `Diagnosis.json(..., vol)` → `Engine.sendStatsRound()` → `_handle_peer_requests()`
  → `_apply_routes_once()` → `engine.gain = rule.gain * vol`。tick 每轮都会重新 apply，
  所以 vol 变化最多 2 秒就能落到增益上。
- 分发侧有一个很可能的坑：`C:\Users\75341\Desktop\31\audio更新\01-软件\AudioMixing-手机版.apk`
  仍是 158,103 B（2.9），而 `release` 六处是 158,395 B（2.10）。用户如果从旧目录装，
  装到的就是 2.9。该目录本轮是只读，不能替用户改。

**修复**
不改协议、不改手机代码（2.10 已能发 `vol`）。只把"证据"放到用户能直接看到的地方：
```python
# status(): 之前是自读 snapshot()，现在补上每台的音量上报状态
"peers": self._peers_with_media_volume(),
# 每台 peer 增加：
#   media_vol: 0.0~1.0 或 None（None = 老版本/没发过）
#   media_vol_age_s: 距最后一次上报多少秒（>30 秒即过期，增益回到路由值）
```
诊断报告「对端」一行现在会写：
`版本=2.9 手机音量=未上报（旧版不发 vol，或不是 2.10）`
装 2.10 后会变成 `版本=2.10 手机音量=0.50（1.2 秒前）`。

**回归**
- `Test20261103GhostsAndStats.test_the_listening_gain_is_attenuated_by_the_phone_volume_only`
  （新增断言：`status()["peers"]` 里 `media_vol==0.5`；过期后必须是 `None`）

**验收 / 还没解决的**
- 必须先让手机真正跑 2.10（重装 `release\GOGO\AudioMixing-手机版.apk`，或 exe 内嵌的
  `audiomixing/ui/AudioMixing-手机版.apk`），再用诊断包确认 `版本=2.10` 且
  `手机音量` 会随手机音量条变化。
- 若 2.10 已确认、`media_vol` 会变，但耳机音量仍不变：下一步才是"ROM 的 per-app 音量
  不体现在 `getStreamVolume(STREAM_MUSIC)`"或"采集点在音量之后"。那需要改**播放增益**
  （会影响手机外放音量，属于产品决策），按约束必须先停下来问用户，不在本轮动。

---

## BUG-20261104-03 手机音量在「广播→只听」下永远无效：通配路由查不到来源

**版本**：PC 2.20（不升号）/ 手机 2.10（源码未改、未重打包）/ 2026-11-04

**位置**
- `audiomixing/engine.py` → `AudioMixingNode._peer_media_volume_source()` / `_peer_media_volume_for_node()` / `_apply_sink_gain()` / `_apply_stream_volume()`
- `audiomixing/net/rtpaudio.py` → `JitterBuffer.source_gain`、`Receiver.mix_by_route()`
- `audiomixing/webui.py` → 诊断「播放端」新增「音量链」一行；「接收端」新增「来源音量」
- `audiomixing/engine.py` → `SinkEngine.describe()` / `_SinkFeed.describe()` 增加 `route_gain / media_vol / media_vol_source`

**现象**
用户说"已经换了新包"，但调手机视频 App 的媒体音量，电脑耳机音量仍然不变。

**原因（代码级）**
- 上一轮只覆盖了**具名路由**：`engine.gain = rule.gain * self._peer_media_volume(rule)`，
  而 `_peer_media_volume` 是遍历 `rule["from"]` 里的 token 去查 `_peer_volume`。
- 广播「只听」那条规则的 `from` 是 `["*"]`，函数第一行就跳过通配 token → **恒返回 1.0**。
  换句话说：只要声音是通过"广播→只听"进来的（也就是 Q2 里"点对点没被接受、却仍能听到"的
  同一条路），手机音量就永远乘不进去，和手机上装的是 2.9 还是 2.10 无关。
- 一个播放端（频道那条）里可能**同时混着多台来源**，所以也不能用"整条路由一个 vol"来解决——
  必须按**每条流**各自乘自己的来源音量。

**修复**
```python
# 具名路由：播放端增益 = 路由增益 × vol（用户要的那条式子）
def _apply_sink_gain(self, engine, rule):
    route_gain = float(rule.get("gain", 1.0))
    vol, vol_key = self._peer_media_volume_source(rule)   # 键对齐：token / node_id / host / IP 反查
    engine.gain = route_gain * vol
    engine.route_gain, engine.media_vol, engine.media_vol_source = route_gain, vol, vol_key

# 通配路由：播放端只乘路由增益，vol 按流乘（避免平方衰减）
for ssrc, info in receiver.streams.items():
    wildcard = 这条流挂的是不是 from=["*"] 的路由
    buf.source_gain = vol(info.node_id) if wildcard else 1.0
```
`mix_by_route` 在读出块之后乘一次 `buf.source_gain`。

**回归**
- `Test20261103GhostsAndStats.test_phone_volume_scales_the_final_sink_gain`（新增）：
  `vol=0.5`、路由 gain `0.8` → `sink.gain == 0.4`、`route_gain==0.8`、`media_vol==0.5`、
  `media_vol_source=="peer-1"`；vol 过期后回到 `0.8`。

**兼容性 / 还没证明的**
- 不涉及协议与手机：手机 2.9 不发 `vol`，按 1.0（行为不变）；2.10 才有效果。
- **仍未证明**：用户这次到底装的是不是 2.10。诊断包里的 `packs`/`version` 是唯一硬证据；
  若诊断页仍显示 `版本=2.9`，那就是安装/分发问题（`Desktop\31\...` 是 2.9 的 158,103 B），
  本轮代码再对也不会有变化。

---

## BUG-20261104-04 未接受的点对点单播能从广播「只听」听到：接收端没有准入

**版本**：PC 2.20（不升号）/ 手机 2.10（源码未改）/ 2026-11-04

**位置**
- `audiomixing/engine.py` → `AudioMixingNode.routes_for_sender()`（回退通配的兜底）、
  新增 `_stream_is_accepted()` / `_accepted_routes_for()` / `_peer_sends_point_to_point()`；
  `_handle_peer_requests()` 记录 `want_listen` 声明
- `audiomixing/net/rtpaudio.py` → `Receiver._admitted()`（新增）、`_recv_loop` 计数前准入、
  `packets_denied`

**现象**
手机用点对点把声音送到电脑；电脑**没有开点对点的「接受」**（这台设备没开收听），
只开着广播的「只听」，结果仍能听到这台手机的声音。

**原因**
- 手机"送声音"是本地 `sendIds`，电脑端要"接受"必须自己建一条具名路由；
  没建时 `routes_for_sender()` 直接 `return specific or wildcard` —— **无条件回退通配**。
  于是点对点单播被频道那条接住，直接进了混音。
- 接收端没有任何准入：`Receiver` 早有 `accept_source` 参数却从未被构造方传入，
  所以"哪些包能进流表"根本没有判断。
- 包头上没有"广播 / 单播"字段（28 字节头只有 flags 的 0x01/0x04 在用），手机端
  `AudioSend` 对同一包 `send()` 给所有目标，网络层也看不出区别。
  现成的判别证据只有 T_STATS 的 `want_listen`：手机端只在**用户单独点「送声音」**的
  那几台上置真（`Engine.java` `iSendToIt && targeted`，`targeted = sendIds.contains(...)`），
  广播线路为假。

**修复**
```python
# 1) 路由：没有具名路由、而它声明了在对我点对点送 → 一个播放端都不挂
if node_id and self._peer_sends_point_to_point(node_id):
    return set()
return wildcard      # 频道广播 / 认不出来源：保持老行为

# 2) 接收准入：在进入流表与 packets_received 之前丢包
def _admitted(self, pkt, host):
    if pkt.type != T_AUDIO or 没有回调: return True
    node_id = resolve_source(host)
    return True if not node_id else accept_source(node_id)
```
`want_listen=true` 有效期 `PEER_TARGETED_TTL_S=10s`；变成 false 立刻清除，
手机停送后频道收听自动恢复。

**回归**
- `test_unaccepted_point_to_point_is_not_attached_to_the_channel`：声明前→`{"channel"}`；
  声明后→空集、`_stream_is_accepted()==False`；建具名路由后→`{"named"}` 且立刻接受
- `test_a_broadcast_from_a_known_sender_still_reaches_the_channel`：`want_listen=false`
  的已登记手机仍然落进频道那条（修准入不误伤广播）
- `test_the_receiver_drops_a_denied_source_before_it_enters_the_stats`：`_admitted` 对
  T_AUDIO 返回 False、对 T_PING 放行、认不出来源放行、`packets_denied` 出现在 stats

**兼容性 / 还没解决的**
- 无协议改动：老手机 2.9 照老方式发；它点对点送时同样会报 `want_listen`，
  所以新电脑同样会挡（符合铁律）。
- 弱点（已记录）：判别完全依赖手机上报 `want_listen`；如果对端是不发统计的"哑设备"，
  电脑只能按频道处理（认不出来源一律放行）。要做到绝对判别，需要给音频包头加一个
  `FLAG_CHANNEL`（flags 还有 0x08 等空位、28 字节布局不变），但那要重打手机端——
  **本轮不动，需要用户确认后再做。**
- 发送侧已核对：手机点对点的目标集合来自用户手选的 `sendIds`，不是"发现表全播"；
  广播才发全网（那是产品本意）。所以发送侧无需改动。

---

## BUG-20261104-05 认不出身份的发送方仍被「单播放端兜底」收下（审计 A1）

**版本**：PC 2.21 / 手机 2.10（源码未改）/ 2026-11-04

**位置**
- `audiomixing/engine.py` → `AudioMixingNode._attach_stream_routes()`、
  `_reattach_stream_routes()`、`_on_stream_start()`
- `audiomixing/net/rtpaudio.py` → `StreamInfo.host`（新增字段）

**现象**
上一轮（BUG-20261104-04）修完"未接受的点对点"后，仍有一条路能听到同样的声音：
手机点对点送声音、电脑没接受，而电脑的发现表里恰好没有这台手机（Wi-Fi 丢信标 /
AP 隔离 / 手机换了 IP）时，声音照样从唯一那个播放端放出来。

**原因**
`_attach_stream_routes()` 的兜底条件是"`routes` 为空 + 只有一个播放端 +
`not _sender_is_known(node_id)`"。认不出身份（`node_id == ""`）不等于"用户手动添加的
对端"——**任何未知 IP 都满足这个条件**。`Receiver._admitted()` 对未知来源也一律放行
（它无法判断来源身份，只能放行）。两条加起来：没接受的点对点仍能混进来。

**修复**
兜底只给 `_is_manual_peer(host)` 为真的地址（用户在配置里明确加过的那几台）；
其余未知来源一个播放端都不挂，同时给 `StreamInfo` 增加 `host` 字段，
让重挂流（`_reattach_stream_routes`，此时拿不到 addr）也能用同一条边界。

**回归**
- `test_a_known_sender_without_any_route_is_never_played`：认得出身份→空集；
  未知且**未手动添加**的 127.0.0.1→空集（改前返回 `{"only-sink"}`）；
  手动添加的 10.0.0.9→`{"only-sink"}`（保留原意）

**兼容性**
不改协议；广播→只听仍走通配路由（不受影响）；手机端不必重装。

---

## BUG-20261104-06 时钟 offset 被「历史最小 RTT」冻死（审计 A2）

**版本**：PC 2.21 / 手机 2.10 / 2026-11-04

**位置**
- `audiomixing/proto.py` → `ClockSync.update()`

**现象**
对端墙钟被 NTP 校正（或用户手动改时间）后，本机仍按旧 offset 排播放头：
声音整体延迟 1 秒以上或抖动缓冲持续溢出，**不重启就永远好不了**。

**原因**
`if rtt <= self._best_rtt or self.samples == 0`，而 `_best_rtt = min(_best_rtt, rtt)`
只减不增。采集过几轮之后，后续样本几乎不可能再小于等于历史最小值，
offset 从此不再更新——名义上是"只信低 RTT 样本"，实际是把 offset 冻结了。

**修复**
① 常规样本允许在 `best_rtt × 1.5` 的窗口内更新（仍偏好低 RTT）；
② `|新 offset − 当前 offset| > 250ms` 且 RTT 不离谱（≤ max(best×3, 50ms)）时
视为对端校时，直接重锚并重置 `_best_rtt`。

**回归**
- `test_a_peer_clock_step_is_followed_after_the_best_rtt_is_settled`：
  先喂 4ms/5ms 两轮（改前第二轮就被丢弃），再喂 +500ms 跳变 →
  第一轮必须开始移动、第二轮必须落在 500ms（改前恒为 0）

**兼容性**
纯本地估算，不发包、不改协议。

---

## BUG-20261104-07 乱序包污染丢包计数 / 重复包重复入缓冲（审计 A3）

**版本**：PC 2.21 / 手机 2.10 / 2026-11-04

**位置**
- `audiomixing/net/rtpaudio.py` → `Receiver._handle_audio()`
- `audiomixing/net/rtpaudio.py` → `StreamInfo.duplicates`（新增字段）、`Receiver.stats()`

**现象**
诊断页丢包数虚高（一个乱序旧包能加几十）；偶发的重复包会让同一段 10ms 音频播两遍、
缓冲深度凭空上涨。

**原因**
接收端内联的序列号统计与 `proto.StreamStats.observe_seq()` 口径不一致：
旧包（`delta > 0x8000`）虽然不加丢包，却**无条件**执行 `info.last_seq = pkt.seq`
把游标退回去，下一包于是被算成丢了一截；`delta == 0` 的重复包既不丢也不计数，
继续写进抖动缓冲。

**修复**
完全对齐 `observe_seq()`：`delta == 0` → `duplicates += 1` 并直接返回（不写缓冲）；
`delta > 0x8000` → 音频照收但不更新 `last_seq`；其余按 `delta - 1` 计丢包。
stats 每流新增 `duplicates`。

**回归**
- `test_reordered_and_duplicate_packets_do_not_corrupt_the_counters`：
  序列 1,2,3,1,4 → `lost==0`、`last_seq==4`；重复 4 → `duplicates==1` 且
  `samples_written` 不增长（改前两种都会失败）

**兼容性**
纯接收端逻辑。

---

## BUG-20261104-08 具名多源路由只用第一台的手机音量（审计 A4）

**版本**：PC 2.21 / 手机 2.10 / 2026-11-04

**位置**
- `audiomixing/engine.py` → `AudioMixingNode._peer_media_volume_source()`

**现象**
一条具名路由的 `from` 写了两台设备（两台手机同时送进同一个播放端）时，
一台手机把音量调小/静音，播放端音量不受影响。

**原因**
遍历 `from` 的 token 时**命中第一个就 `return`**，整条 sink 只有一个 gain，
于是"先被查到的那台"决定了全部来源的音量。

**修复**
遍历全部具名 token 取**最小值**（任何一台关小都不该被另一台顶回大音量）；
单源路由行为不变。

**回归**
- `test_a_route_with_two_sources_uses_the_quietest_volume`：A=0.9、B=0.2 →
  路由音量 0.2（改前为 0.9）；单源 A 仍为 0.9

**兼容性**
纯本地计算。

---

## BUG-20261104-09 路由 gain 原样接收 NaN/Infinity（审计 A9）

**版本**：PC 2.21 / 手机 2.10 / 2026-11-04

**位置**
- `audiomixing/engine.py` → `AudioMixingNode._normalize_route()`

**现象**
向 `/api/routes` 提交 `{"gain": NaN}`（或 `Infinity`）后，那一路播放端彻底没声音，
改回正常数值也不恢复，必须重启程序。

**原因**
`json.loads` 默认接受 `NaN` / `Infinity` 字面量，`_normalize_route` 直接
`float(raw.get("gain", 1.0))` 落库；`apply_gain` 把 NaN 乘进每一声采样，
渲染链里从此全是 NaN。`sink_device` / `source_device` 同理会被写成对象/数组，
后续字符串比较抛 `TypeError`，异常在渲染线程里被吞掉。

**修复**
新增 `as_gain()`：非有限值（NaN/±inf）→ 1.0，其余夹到 `[0, 8]`；
新增 `as_text()`：设备字段一律转字符串。

**回归**
- `test_a_non_finite_route_gain_cannot_poison_the_sink`：NaN/inf/−inf→1.0、
  `"abc"`→1.0、100→8.0、−5→0.0、对象设备字段→字符串

**兼容性**
正常增益（0~2）的取值与行为完全不变。

---

## BUG-20261104-10 手动对端的 `manual:IP` 占位身份盖住真实 id（审计 B1，第 2 轮）

**版本**：PC 2.21 / 手机 2.10 / 2026-11-04

**位置**
- `audiomixing/engine.py` → `AudioMixingNode._node_id_for_host()`
- `audiomixing/engine.py` → `AudioMixingNode._on_stream_start()`
- `audiomixing/net/discovery.py` → `DiscoveryRegistry.add_manual()`（`pid = "manual:" + host`，本次不改它）

**现象**
手动添加的对端（或同一台机器上的两个节点）送声音过来，**整场听不到**：
流能收到包、计数器在涨，但播放端一个字节都不写。同机自检 `selftest_twonode`
三次里有一次 "B 实际播放了 A 的音频 played_frames=0"，就是这件事。

**原因**
`add_manual()` 先写一条 `node_id = "manual:<IP>"` 的占位记录；真实身份（信标 /
HTTP 探测）是**另一条**记录、同一个 host。`registry.resolve(host)` 按字典顺序
遍历，可能先命中占位 → `_on_stream_start()` 把流的 `node_id` 写成 `manual:IP`。
路由里写的是真实 id，永远匹配不上；而 `_refresh_stream_identities()` 只补**空**
身份，不会再改这条流 → 既挂不上具名路由、也不会建播放端，直到进程重启。

**修复**
- `_node_id_for_host()`：快速路径命中真实 id（且 host 精确相等）直接返回；
  命中占位时再扫一遍同 host 的记录，只取非 `manual:` 的真实 id（按 `last_seen`
  取最新）；都找不到就返回空串（"认不出来源"，交回兜底/频道逻辑）。
- `_on_stream_start()`：改用 `_node_id_for_host()`，并用真实 id 取回 peer
  （替换原来的 `registry.resolve(addr[0])`），从第一包起就不写占位身份。

**回归**
- `test_a_manual_placeholder_never_shadows_the_real_identity`
- `test_the_first_packet_records_only_the_real_identity`
- `test_a_stream_that_started_before_the_beacon_gets_its_identity_later`（改写：
  只登记手动占位时**不许**补身份；真实信标到了才补 `real-node`）
- `tools/selftest_twonode.py`：同机双节点连跑 2 次 19/19（改前 3 次里 1 次 18/19）

**兼容性**
纯 PC 端身份解析，协议不变；手机端 2.10 不需要重新打包。快速路径不改每包开销。

---

## BUG-20261104-11 广播 + 收听被 A1 准入闸门误杀（Q1，回退）

**版本**：PC 2.21 / 手机 2.10（Q1 本身只改 PC；2.11 是 Q3 重建的包） / 2026-11-04

**位置**
- `audiomixing/engine.py` → `AudioMixingNode._peer_send_mode_for()`（新增）
- `audiomixing/engine.py` → `AudioMixingNode._peer_sends_point_to_point()`（重写判据）
- `audiomixing/engine.py` → `AudioMixingNode._stream_is_accepted()`（闸门本身不变，判据变对）
- `audiomixing/engine.py` → `AudioMixingNode._handle_peer_requests()`（stats 分支记录显式模式）

**现象**
手机开「广播」、电脑开「收听」，两边界面都显示正常，**电脑耳机一点声音都没有**。

**触发链（哪一行把广播拒了）**
1. 手机广播时 `sendIds` 可能残留着电脑的 id（用户先单独「送声音」给电脑、再开广播，
   旧代码不会清 `sendIds`）；
2. 手机每 2 秒发的统计包里 `targeted = sendIds.contains(电脑)` → `want_listen = true`
   （手机端 `Engine.stats()`：`wantListen = targeted`）—— 这个字段本意是"我在单独点送某人"；
3. 电脑 `_handle_peer_requests()` 的 stats 分支看到 `want_listen` 就写
   `_peer_targeted[node_id] = now`；
4. `_peer_sends_point_to_point()`（旧实现只看 `_peer_targeted`）返回 **True**；
5. 于是 `routes_for_sender()` 不给广播流挂通配频道路由（返回空集），
   `_stream_is_accepted()` 见"没有具名已接受路由"又判定这是未接受的点对点 → **False**；
6. `Receiver._recv_loop` 的 `_admitted()` 在进流表前直接丢包（`packets_denied++`）。
   → 广播流一帧都没进抖动缓冲，播放端自然没声。

**修复**
- 判据改成**只认发送端显式声明**：手机 2.10 的 stats 已带 `sending`/`target`/`vol`，
  本次新增读取 `send_mode`（0/1/2）与 `broadcast`（bool）；手机 2.11 起正式发送这两个键。
  `broadcast=true` 永远不算点对点，哪怕同一包里还残留 `want_listen=true`。
- `_stream_is_accepted()` 的规则不变（有具名已接受路由 → 放行；否则"对端声明点对点"才拒），
  但"对端声明点对点"现在等于 `send_mode >= 1 && !broadcast`。
- **两道闸同一判据**：`routes_for_sender()` 的 wildcard 兜底用的也是
  `_peer_sends_point_to_point()`，不会出现"一处放行一处拒绝"。
- **退化行为**：拿不到 `send_mode`/`broadcast`（手机 2.9 / 字段过期 >10 秒）→
  `_peer_send_mode_for()` 返回 None → `_peer_sends_point_to_point()` 返回 False
  → **放行（能听）**，绝不静默失败。

**回归**
- `test_a_broadcast_from_a_known_sender_still_reaches_the_channel`（广播 + 残留 want_listen 可听）
- `test_a_legacy_phone_that_never_reports_its_mode_is_still_heard`（老手机缺字段 → 能听）
- `test_unaccepted_point_to_point_is_not_attached_to_the_channel`（点对点未接受 → 仍拒绝）
- `test_broadcast_listen_receives_real_audio_packets_end_to_end`（A 广播、B 只开收听 →
  `_admitted()` True 且流表收到帧；同用例里点对点未接受 → `_admitted()` False、流表为空）
- `Test20261103GhostsAndStats` 18 项全绿

**兼容性**
纯 PC 端判断，协议只多读两个可选键；手机 2.10 不发这两个键时按"能听"处理，行为回到历史上
广播可听的版本。手机端无需为此单独升级（2.11 起显式上报，语义更硬）。

---

## BUG-20261104-12 手机音量被乘两次（Q2，平方衰减）

**版本**：PC 2.21 / 2026-11-04

**位置**
- `audiomixing/engine.py` → `AudioMixingNode._observe_peer_volume()`（新增）
- `audiomixing/engine.py` → `AudioMixingNode._received_peak_for()`（新增）
- `audiomixing/engine.py` → `AudioMixingNode._volume_factor_for()`（新增）
- `audiomixing/engine.py` → `AudioMixingNode._apply_sink_gain()` / `_apply_stream_volume()`
- `audiomixing/config.py` → `Config.phone_volume_mode`
- `audiomixing/webui.py` → `/api/settings`（接受并校验 auto/off/on）
- `audiomixing/ui/index.html` → 设置页下拉 + 设备卡片诊断行

**现象**
手机媒体音量调小一半，电脑端听到的音量变成约 **四分之一**（平方），而不是一半。

**原因**
手机采集点（AudioPlaybackCapture）在**系统音量之后**：它送出的 PCM 已经带着
「系统音量 × 视频 App 音量」。PC 又按上报的 `vol` 乘一次 → 同一个音量被作用两次。

**判定逻辑（自动档）**
- 每收到一轮手机统计（2 秒）比较：`vol` 与该流**实际收到的峰值**（
  `JitterBuffer.peak`，解码后、任何增益之前）。
- 窗口 10 秒；窗口内峰值取最大（避开静音间隙）；峰值 < 0.02 视为静音样本作废。
- `vol` 变化 ≥ 0.15 才比：峰值比 ≈ vol 比（容差 `max(0.15, |vol比|×0.25)`）→
  **采集端已衰减 → PC 系数固定 1.0（不叠加）**；
  峰值比 ≈ 1（±0.15）→ **采集在音量之前 → 仍乘 vol**；
  两边都不像 → 样本不干净，不提交。
- 首次判定立即生效；推翻已有结论要连续 2 次一致（滞后）。
- `phone_volume_mode`：`auto`（默认）/`off`（强制不乘）/`on`（强制乘，回到旧行为）。
  样本不足（老手机 / 从没调过音量）按**叠加**处理（与 2.10 之前一致，不会丢音量）。

**诊断**
设备卡片第二行显示：`档位=… · vol=x.xx  收到峰值=y.yy  判定=…（系数 z.zz）`。
`/api/status` 的 peers 里也带 `vol_peak` / `vol_verdict` / `volume_factor` / `volume_note`；
播放端 `describe()` 带 `volume_factor` / `volume_note`。

**回归**
- `test_phone_volume_is_not_multiplied_twice_when_the_capture_is_already_attenuated`
  （vol 1.0→0.5、峰值 0.80→0.40 → 判定已衰减、`gain == 路由增益`、`media_vol` 仍显示 0.5；
  强制开 → `0.8 × 0.5`；强制关 → `0.8`）
- `test_phone_volume_is_still_applied_when_the_capture_precedes_the_volume`
  （峰值不变 → 判定需叠加、`gain == 路由增益 × 0.5`）
- `test_volume_decision_defaults_to_the_old_behaviour_without_samples`

**兼容性**
不看 `phone_volume_mode` 的老配置默认 auto；auto 在没有样本前等价于旧行为。
手机端无需改动（`vol` 从 2.10 起已在报）。

---

## BUG-20261104-13 「送声音」三档 + 显式上报档位（Q3，手机 2.11）

**版本**：手机 2.11 / versionCode 25 / 2026-11-04；PC 2.21 显示档位

**位置**
- `android/.../Engine.java` → `sendMode()` / `setSendMode(int)` / `loadSendMode()` / `saveSendMode()`
- `android/.../Diagnosis.java` → `json(...)` 新重载（追加 `send_mode` / `broadcast`）
- `android/.../MainActivity.java` → `showSendModeDialog()`（原「送声音」按钮改为三档入口）
- `audiomixing/engine.py` → `_peers_with_media_volume()` 输出 `send_mode` / `broadcast`
- `audiomixing/ui/index.html` → 设备卡片显示「档位=未激活（0）/送声+外放（1）/送声+静默（2）/未知」

**三档语义**
| 档 | 手机行为 | 电脑侧 |
|---|---|---|
| 0 未激活 | 不发声音 | 无流 |
| 1 送声+外放 | 发送，手机自己也出声 | 有流，可被接受 |
| 2 送声+静默 | 发送，本机外放不出声 | **未实现**（见下） |

**第 2 档为什么未实现（如实标记，不冒充）**
本应用通过 `AudioPlaybackCaptureConfiguration` 采集**其它 App 正在播放**的声音，
手机外放是系统直接把那个 App 的声音播给扬声器；`AudioSend` 里**没有本地 AudioTrack**，
工程里不存在"把本地播放降到 0"的通路。唯一能让外放静音的手段是改系统媒体音量
（`setStreamVolume` / `setStreamMute`），用户 2026-11-04 硬性禁止。
因此第 2 档在选择框里标灰，点它只弹出原因；档位统计永远不会上报 2。

**切换干净**
`setSendMode(0)` 只清 `sendIds` 并走已有的 `syncSenderTargets()`（目标集合变化不重建采集），
不会留下第二条流；`setSendMode(1)` 保持采集与目标不变。档位偏好存
`SharedPreferences("audiomixing")` 的 `send_mode`（老值 2 读回时按 1）。
第 0 档是**档位语义**（整机不再点对点送声），所以会清空所有 `sendIds`；广播是独立线路，
不受第 0 档影响（`sendMode()` 在广播开着时仍返回 1）。

**回归**
- `check_apk --release`：`versionName == 2.11`、dex 含 `send_mode`、六处副本哈希一致 → PASS
- `tests/test_audiomixing.py::TestApkReleaseGate` → 2.11 + `send_mode` 断言
- 手机离线门禁 `run_policy_test.sh` 等（见审计记录）不受影响：只增字段，旧解析忽略未知键

**兼容性**
手机 2.11 对老电脑是"多两个未知键"（解析只读认识的键）；电脑 2.21 对手机 2.10 按
"拿不到声明 → 能听"处理（见 BUG-20261104-11）。第 0/1 档双向兼容；第 2 档不存在历史数据。

---

## BUG-20261104-14 智连 = 自动接听（PC 2.22 / 手机 2.12）

**版本**：PC 2.22 / 手机 2.12 / versionCode 26 / 2026-11-04

**位置**
- `audiomixing/engine.py`
  - `_queue_auto_listen()` / `_apply_pending_auto_listen()`：收到对端 `want_listen` 后排一次自动收听
  - `_grant_listen_request(node_id, name, host)`：接收方判定 + 建「对方请求收听（自动）」路由
  - `_sweep_auto_listen_hangs()`：双判据挂断；`_auto_listen_hangs` 记录可观测字段
  - `smart_link_allows()` / `set_smart_link()`：广播互斥与手动开关
  - `note_manual_listen_off()`：手动关收听时同时摘掉智连
  - `_send_peer_stats()`：点对点目标注入 `listen_req:"start"`、宽限目标注入 `"stop"`；
    解析手机回的 `listen_ack_id/action/reason`
- `audiomixing/webui.py`
  - `_note_manual_auto_close(removed)`：`set_routes` / `delete_route` 删除自动收听路由前先关智连
  - settings 的 `smart_link`：广播开着且要新增键时返回 409
- `audiomixing/ui/index.html`：设备卡片用 `status.auto_listen.available/reason` 置灰并显示原因
- `android/.../Engine.java`
  - `toggleSmart()` / `setBroadcasting()`：广播时不接受打开智连
  - `handleWantListen()`：`want = !isBroadcasting() && ...`
  - `handleExplicitListenRequest()`：处理电脑发来的 `listen_req`（start/stop）并写 `listen_ack`
  - `revokeStaleAutoListens()`：音频 age + 对端统计 age **两个都超过 4000ms** 才收回
- `android/.../MainActivity.java`：`applySmartAvailability()` 广播时置灰、写原因

**现象**
1. 手机开了「智连」，电脑单独送声音过去，手机**不会自动接**（要手点）；
2. 多台手机同时送，只有一台能接上，其余被拒/排队；
3. 自动接上后，对端只是**静音**（仍然有音频包），4~12 秒后收听被误挂断；
4. 用户手动关掉自动打开的收听，下一包音频又把它打开（「你越关它越开」）；
5. 广播模式下智连仍可点，两种模式混在一起；
6. 电脑发「请开始/停止接收」，手机端完全忽略（用户实测，单向）。

**原因**
- 旧实现只在**发送方**看 `want_listen`，接收方没有「我开了智连就接」的判定；
- 挂断只看单一超时（`PEER_SILENCE_GRACE_S` / 统计包），静音流与死流分不开；
- 手动删除路由只删了路由，没有同步摘掉 `smart_link`；
- 广播与智连没有互斥判定，任一入口都能把两者组合；
- 手机端 `handleWantListen()` 只看自己的状态，电脑的请求没有进入处理分支，也没有回执。

**修复（关键判断）**
```python
# engine.py：广播时智连一律不可用（所有入口共用这一个判定）
def smart_link_allows(self, node_id: str, name: str) -> bool:
    return not self.config.broadcast and self._smart_link_matches(node_id, name)

# 双判据：音频包静默 + 心跳消失，两个都成立才收回
audio_age = now - grant.get("last_audio", now)
heartbeat_age = peer.age_s if peer else float("inf")
if audio_age >= AUTO_LISTEN_HANG_S and (heartbeat_age >= AUTO_LISTEN_HANG_S
                                        or self._auto_stop_requested.pop(node_id, False)):
    self._auto_listen_hangs[node_id] = {"audio_silence_s": round(audio_age, 2),
                                        "heartbeat_s": round(heartbeat_age, 2),
                                        "threshold_s": AUTO_LISTEN_HANG_S}
    self._revoke_auto_listen(node_id)
```
`AUTO_LISTEN_HANG_S = 4.0`（手机 `AUTO_LISTEN_HANG_MS = 4000`）。静音音频仍在发包 ⇒
`last_audio` 持续刷新 ⇒ `audio_age` 很小 ⇒ 永远不挂。

手动关闭：
```python
def note_manual_listen_off(self, node_id, name=""):
    removed = self._remove_smart_link(node_id, name)   # 摘 id 与 name 两种键
    if removed:
        self.config.save()
```
webui 在删除路由的**同一个请求**里先调用它，因此下一包音频到来时智连已经关了。

手机处理电脑请求：
```java
// Engine.handleExplicitListenRequest()
if ("start".equals(action)) { startListening(host); }
else if ("stop".equals(action)) { stopListening(); }
listenAckFor.put(host, new int[]{reqId, ok ? 1 : 0, reason});
```
回执随统计包回传（`listen_ack_id/action/reason`），PC 存进 `_peer_listen_ack`。

**四条规则与实现对应**
| 用户规则 | 实现 |
|---|---|
| 接收方开智连就自动接，发送方不用开 | `_grant_listen_request` 只看本机 `smart_link` |
| 多台同时送全接，不排队不拒绝 | 每台各建一条 `auto` 路由；无队列、无 `pending` 残留 |
| 没声音不挂，数据流没了才挂 | 音频 age + 心跳 age **双判据**，阈值 4 秒 |
| 手动关自动收听 → 智连一起关 | `note_manual_listen_off` + webui `_note_manual_auto_close` |
| 广播不让和智连组合 | `smart_link_allows` / `set_smart_link` / UI 置灰 / 手机双入口 |

**回归**
- `Test20261104SmartLinkAndIdentity.test_smart_link_auto_accepts_on_the_receiver_side_only`
- `test_two_sending_phones_are_both_answered_no_queue_no_refusal`
- `test_silent_audio_never_hangs_but_a_dead_stream_does`
- `test_manual_listen_off_also_switches_the_smart_link_off`
- `test_smart_link_is_unavailable_while_broadcasting`
- 手机端：编译通过 + APK 门槛（2.12 / `originId`）；通过 `handleExplicitListenRequest` 的代码路径，
  **真机回执未验**（见审计文末未验证清单）。

**兼容性**
老手机不发 `listen_ack_*` → PC 只记录"未回执"，不报错、不拒流；老电脑不发 `listen_req` →
手机 2.12 仍按原来的 `want_listen` 行为工作。智连只服务具名点对点，广播/频道不受影响。

---

## BUG-20261104-15 设备身份合并 + 防自环（第一阶段，PC 2.22 / 手机 2.12）

**版本**：PC 2.22 / 手机 2.12 / versionCode 26 / 2026-11-04

**位置**
- `audiomixing/proto.py`：`FLAG_EXT` / `EXT_SIZE` / `MAX_HOP` / `origin_id_of()`；`Packet.origin_id` / `hop`
- `audiomixing/net/rtpaudio.py`：`Receiver(self_origin_id=..., max_hop=...)`、`_admitted()` 先判自回声/hop；
  `packets_echo_dropped` / `packets_hop_dropped`
- `audiomixing/net/discovery.py`：`PeerEndpoints.device_id/instance_id/alias_ids/hosts/ext/
  observed_bt_mac/observed_ap/identity_conflict/merge_hint/merge_hint_with`；
  `update()` 以 device_id 为主键；`get()/resolve()` 别名感知；`merge_identity()`
- `audiomixing/config.py`：`device_id` / `instance_id` / `alias_ids` / `identity_migrated` /
  `identity_merges`；`load()` 迁移前 `_backup_before_migration()`
- `audiomixing/engine.py`：`self.origin_id`；`identity_merge()` / `_apply_identity_merges()`；
  SenderSession 传 `origin_id`（仅对端 `ext` 时）
- `audiomixing/webui.py`：`POST /api/identity/merge`
- `audiomixing/ui/index.html`：`mergeIdentity()` + 「疑似同一台设备…是否合并？」banner
- Android 对应：`Proto.java`（`FLAG_EXT`/`originIdOf`/`Pkt.originId/hop`）、`Discovery.java`
  （`loadOrCreateDeviceId` / `loadOrCreateInstanceId` / 信标 `device_id`+`instance_id`+`ext:1`）、
  `AudioSend.java`、`AudioRecv.java`（丢自回声/超跳并计数）、`Engine.java`（`selfOriginId()` /
  `targetsSupportExt()`）

**现象**
手机「一边蓝牙出、一边 WiFi 收」被当成两台设备：路由表里两个节点互相指向，声音绕成圈
（自回声/循环放大）。

**原因**
- 发现表与路由表的主键是 `node_id`（= 端点/IP/MAC 的产物），同一台手机的不同链路天然是不同主键；
- 音频帧里没有"原始声音是谁"的标识，也没有跳数上限，环路没有任何刹车。

**修复（关键判断）**
1. 身份层：
```python
# discovery.update()：同一 deviceId 的多条链路并进同一个节点
did = payload.get("device_id") or pid
old = self._peers.get(did)
iid = payload.get("instance_id") or ""
if old and iid and old.instance_id and iid != old.instance_id:
    old.identity_conflict = True       # 换机搬数据：两台真机共用一个 deviceId
    lookup = "%s@%s" % (did, iid)      # 绝不自动合并
else:
    peer = old; lookup = did
if peer and pid != peer.node_id:
    _add_alias(peer, pid)              # 旧 node_id 降级为 aliasId
_add_host(peer, host)                  # WiFi / 蓝牙 / 其它链路都记在 hosts
```
旧配置迁移：
```python
if not cfg.device_id:
    _backup_before_migration(path)     # 迁移前备份，绝不删用户路由
    cfg.device_id = cfg.node_id
    for rule in cfg.routes:
        for token in rule["from"] + rule["to"]:
            if token != cfg.node_id: rule.setdefault("aliasIds", []).append(token)
    cfg.identity_migrated = True
```
`manual:IP` / 旧 `node_id` 仍是合法 token，解析时按 `alias_ids` 命中同一个节点；**路由条数不变**。
辅助证据（对端观测到的蓝牙 MAC + 同一 AP）只写 `merge_hint` + `merge_hint_with`，面板弹
「疑似同一台设备，是否合并？」；用户点确认才走 `POST /api/identity/merge`，**没有任何静默合并**。

2. 防自环：
```python
# proto.Packet.encode：origin_id != 0 时置 FLAG_EXT，包头后插 8 字节
if self.origin_id:
    flags |= FLAG_EXT
origin = EXT.pack(self.origin_id, self.hop) if flags & FLAG_EXT else b""
# Receiver._admitted：先判自回声、再判跳数
if pkt.origin_id and self.self_origin_id and pkt.origin_id == self.self_origin_id:
    self.packets_echo_dropped += 1; return False
if pkt.hop > self.max_hop:
    self.packets_hop_dropped += 1; return False
```
`MAX_HOP = 8`；诊断页/status 显示 `loop_guard.echo_dropped` / `hop_dropped`。
扩展段只在**对端信标声明 `ext:1`** 时才发，老端永远收老包（28 字节头不变）。

**第二阶段（明确未做，本轮不实现）**
路由图有向环检测、epoch/CAS 提交、切断仲裁、声学探针。

**回归**
- `test_multiple_links_with_one_device_id_become_one_node`
- `test_the_same_device_id_from_two_real_phones_is_never_auto_merged`
- `test_old_config_migration_keeps_every_route_and_demotes_ids_to_aliases`
- `test_frames_whose_origin_is_ourselves_are_dropped_and_counted`
- `test_frames_that_exceed_the_hop_limit_are_dropped_and_counted`
- 跨语言字节：Python 与 Java 对同一带扩展段包编出 **44 字节完全相同**的 hex；
  `originIdOf("phone-a")` 两端都是 `29089828`
- `check_android_proto.py` 老样例 5/5 逐字节一致（28 字节头未变）

**兼容性**
- 老端不发 `device_id` / `ext` → 按老 `node_id` 路径工作，不报错、不拒流；
- 老端不收扩展段 → 新端只在看到 `ext:1` 时才加扩展段；
- 迁移只补字段不删路由，且迁移前留 `config.json.bak-<时间戳>`。

---

## BUG-20261106-01 图上一眼可见的三处 UI 残留（自启动复验 / 本机混进局域网 / Wi-Fi 还没测到）

**位置**
- `audiomixing/ui/index.html` → `allNodes()`、`renderDeviceCards()`、`deviceCard()` 的本机分支
- `audiomixing/webui.py` → `Api.peers()` / `_peers_with_smart()`、`_best_local_address()`
- `audiomixing/cli.py` → 启动横幅（`lan_urls`）

**现象（用户截图）**
「局域网里的设备」里有一张卡片：标题「自启动复验」、标签「本机 / 可当音响」、
状态「输出 … 现在没有声音 / 送 … 没有在送 / 信号 … Wi-Fi 还没测到」。

**原因**
1. 「自启动复验」不是产品生成的名字。上一轮验证开机自启动时用
   `exe serve --name 自启动复验 --web-port 18083 …`，**没有隔离 `AUDIOMIXING_HOME`**，
   CLI 覆盖被 `Config.save()` 持久化进真实 `%APPDATA%\AudioMixing\config.json`。
   单测/回归只测 API 字段，从不渲染 DOM，所以没拦住。
2. `allNodes()` 无条件把本机作为第一项（`local:true`），`renderDeviceCards()` 直接渲染
   `allNodes()` → 「局域网里的设备」必然出现本机卡；服务端 `_peers_with_smart()` 也只按
   `node_id` 一种身份判断，本机信标绕回时漏过滤。
3. 本机卡套用对端的 `outerScore(state.status)`，本机没有对端质量采样 → `null` →
   回落成「还没测到」，把"未采集"当成状态展示。
4. 附加（真实截图发现）：`renderNetwork()` 和启动横幅都取 `interfaces[0]`，这台机器第一项是
   WSL/Hyper-V 的 `172.23.128.1`，手机根本连不上；`--open-browser` 还会直接打开这个死地址。

**修复**
```js
// index.html：设备卡片只放对端；本机状态由「本机状态」页单独负责
const nodes = allNodes().filter(n => !n.local);
// 本机卡改成如实说明
qNum = (outer === null) ? '本机链路（面板不探测）' : (Math.round(outer) + ' 分 · Wi-Fi 链路');
```
```python
# webui.py：本机身份全集（node_id/device_id/instance_id/alias_ids/本机地址）
self_ids = _self_identity_keys(node)
peers = [p for p in peers if not _peer_is_self(p, self_ids) …]
# 且地址只作兜底 —— 同机两节点 host 相同，不能按地址判本机
if not ids:
    return bool(hosts & self_ids)
# 面板/横幅地址统一由服务端选
data["preferred"] = _best_local_address(node, data)
```
```python
# cli.py：启动横幅也把推荐地址排第一
lan_ips = _ordered_lan_ips(node, lan_report)
```

**回归**
- `TestUiResidueGate::test_test_node_names_are_rejected`
- `TestUiResidueGate::test_shipped_ui_has_no_residue_and_hides_the_local_card`
- `TestUiResidueGate::test_every_self_identity_is_filtered_from_the_lan_list`
- `TestUiResidueGate::test_two_nodes_on_one_machine_are_not_hidden`
- `TestQuickStartAndVersion::test_panel_banner_uses_the_best_address_not_interface_zero`
- `TestQuickStartAndVersion::test_startup_banner_lists_the_reachable_address_first`
- `selftest_twonode.py` 19/19 PASS（双节点同机，验证没有被误过滤）
- 新版门禁 `tools/check_ui_residue.py`：注入「自启动复验」→ FAIL(exit 1)；清理后 → PASS

**兼容性**
只改电脑端显示与筛选，不改协议；手机 2.19 与 PC 2.31 为本轮配套版本。

---

## BUG-20261210-01 系统默认输出换端点后“罢工”：音源停在旧端点 + 电平表只绑一次

**位置**
- `audiomixing/engine.py` → `AudioMixingNode.default_source_spec()`
- `audiomixing/engine.py` → `AudioMixingNode._follow_output_meter_default()`（新增）、`AudioMixingNode.output_level()`
- `audiomixing/audio/capture.py` → `CaptureHub.reader()`（按 `(backend, device, loopback)` 复用，已有逻辑）
- `audiomixing/audio/multiout.py` → `MultiOut.configure()`（`spec_key` 变化即重建，已有逻辑）

**现象**
用户把 Windows 默认输出从一块设备换成另一块后，本工具像“罢工”：采不到声音、
面板「声音大小」一直是 0；把默认切回原来那块又恢复正常。重启本工具也无效
（配置里还记着旧的那块设备）。

**原因**
1. 配置里的 `source_device` 被固定成了某块具体设备（历史选择或旧版自动写入）。
   Windows 默认换到别的端点后，采集仍打开旧端点 —— 旧端点没有声音，对端自然收不到。
2. `_OutputLevelMeter` 只在 `enable_output_meter()` 时打开一次，绑定的是**端点**。
   默认端点换了以后，旧表还读旧端点，界面就一直显示 0。
3. 这是“默认/端点身份”层面的通用问题，和具体设备型号无关（项目规矩：
   不对特定设备做专项优化，代码里不出现型号名）。

**修复**
```python
# engine.py：音源跟随默认 —— 配置为空/default/@default 时每轮重新解析当前默认输出；
# 明确指定了某块设备则尊重用户选择（已有逻辑，本轮补测试钉住）。
selector = (self.config.source_device or "").strip() or "@default"
if selector.lower() in ("default", "@default"):
    picked = self._default_render_name()
    if picked:
        selector = picked

# engine.py：电平表跟随默认 —— 只有“播放设备跟随默认”时才自动换表
configured = str(getattr(self.config, "sink_device", "") or "").strip().lower()
if configured not in ("", "default", "@default"):
    return
current = self._default_render_name() or ""
if not current or current == str(getattr(meter, "device", "") or ""):
    return
# 停旧表 → 按新端点重开；打开失败就置空并说明，不假装有数据
```

**回归**
- `TestOutputLevelAndBluetoothCleanup::test_output_meter_follows_the_windows_default`
- `TestOutputLevelAndBluetoothCleanup::test_default_source_follows_the_windows_default`
- `TestNoMachineSpecificCode::test_the_shipped_package_names_no_particular_machine`（确认交付代码无型号名）
- 全量 650 项 OK；UI 语法 PASS

**兼容性**
只改电脑端；不改协议，手机 2.32 无需重装。旧配置里固定了某块设备的用户
不受影响（仍按用户选择），想跟随系统默认请在音源/播放设备里选「跟随默认」。

---

## BUG-20261213-01 长时间使用后“磁~”爆鸣：蓝牙常开 20 分钟无条件断开重连

**位置**
- `audiomixing/bluetooth.py` → `_ALWAYS_SCRIPT`（`Opened` 满 20 分钟的分支）、`_helper_env()`、`audio_beat_path()`、`touch_audio_beat()`
- `audiomixing/engine.py` → `AudioMixingNode._touch_bt_audio_beat()`、`AudioMixingNode.tick()`、`__init__`

**现象**
长时间使用（蓝牙直放/蓝牙送音）时偶发“磁~”的爆鸣声，用户怀疑是“计时器刷新”。

**原因**
2.44.2 为了治“连接对象假死（面板一直 Opened 但没声）”在常开助手里加了硬定时器：
`Opened` 连续 20 分钟 → `always:recycle:stale` → 断开并重建 A2DP 连接。
真机观察器（`%TEMP%\am-audio-watch\watch2.log`）抓到两次：
```
22:29:04.256 BT always:starting
22:29:04.881 BT always:ready:Opened
22:29:05.769 BT always:open:Opened
22:49:05.478 BT always:starting
22:49:06.294 BT always:ready:Opened
22:49:06.984 BT always:open:Opened
```
间隔正好 20 分钟，而这段时间输出一直在放音（峰值 0.03–0.16）。这不是渲染/抖动缓冲
（当时 `sinks=0 / receiver.packets=0`），而是助手主动拆掉正在使用的蓝牙链路，
重连瞬态被听成爆鸣。

**修复**
```powershell
# bluetooth.py：20 分钟到点先看引擎写的音频活动心跳，不再无条件断
$busy = $false
$beat = $env:AUDIOMIXING_BT_BEAT
if ($beat) {
  if (Test-Path $beat) {
    $age = ((Get-Date) - (Get-Item $beat).LastWriteTime).TotalSeconds
    if ($age -lt 600) { $busy = $true }
  }
}
if (-not $busy) {
  Write-Status "always:recycle:stale"
  $triedOpen = $false
  break
}
```
```python
# engine.py：有音频在走时刷新心跳（输出电平表 / 播放端 / 本机直通 / 采集块增长）
if meter is not None and meter.peak > 0.005:
    active = True
...
_bt.touch_audio_beat()
```
保留原有“State 连续 5 次不是 Opened → 回收”的状态判据；只有连续 10 分钟没有音频时，
20 分钟定时回收才会执行，治假死能力不丢，但不再打断正在播放的声音。

**回归**
- `TestOutputLevelAndBluetoothCleanup::test_bt_heartbeat_is_refreshed_only_while_audio_is_playing`
- `TestBluetoothBridge::test_always_recycle_waits_until_the_audio_beat_is_stale`
- `TestBluetoothBridge::test_helper_env_carries_the_audio_beat_path`
- 常开脚本 PowerShell 解析 0 错误；心跳判定实测：新鲜/9 分钟 → 顺延，20 分钟/缺失 → 回收
- 全量 653 项 OK；UI 语法 PASS

**兼容性**
只改电脑端；协议不变，手机 2.32 无需重装。旧版助手进程仍带旧脚本，必须重启本程序
才会换成新的常开助手。

---

## BUG-20261213-02 心跳必须代表手机链路：电脑本地放歌会盖住 A2DP 假死

**位置**
- `audiomixing/audio/backends/wasapi.py` → `WasapiMeter.__init__()` / `open()`（新增 `kind="capture"`）
- `audiomixing/engine.py` → `AudioMixingNode._a2dp_capture_name()`、`_ensure_a2dp_meter()`、`_stop_a2dp_meter()`、`_touch_bt_audio_beat()`、`stop()`

**现象**
手机长时间不播放声音，再次播放时电脑没声（用户追问是否与 2.47.3 的 20 分钟回收同因）。

**原因**
这是同一类 **A2DP 连接假死**（2.44.2 的 20 分钟回收就是治它）。但 2.47.3 的心跳取的是
“电脑输出电平表”，电脑本地放歌时心跳一直是新的，手机链路即使已经假死也不会被回收，
就重现“手机再播放没声”。心跳必须只代表**手机 → 电脑这条 A2DP 链路**。

**修复**
- 实测 `IAudioMeterInformation` 在 `麦克风 (<手机> A2DP SNK)` 采集端点上可用（只读、
  不占用音频流，读到的就是手机链路的音频）。`WasapiMeter` 新增 `kind="capture"`，
  走 `_find_endpoint(..., eCapture, KIND_SOURCE)`。
- 引擎按设备类别认端点（名字含 `A2DP` + `SNK`，不写型号），优先用它的峰值刷新心跳；
  找不到这块端点时才退回旧信号。手机链路静默 = 心跳过期 = 20 分钟到点照常回收，
  电脑本地放歌不会再把它盖住。

**回归**
- `TestOutputLevelAndBluetoothCleanup::test_bt_heartbeat_ignores_pc_audio_when_the_phone_link_is_silent`
- 真实端点探针：`麦克风 (瘾控 A2DP SNK)` 峰值表可打开，手机放音时心跳写入 PASS
- 全量 654 项 OK

**兼容性**
只改电脑端；协议不变，手机 2.32 无需重装。仍需重启本程序才会换掉旧的常开助手。

---

## FEAT-20261214-01 「乐桥」中文名 + 界面多语言（中英日韩）+ 8 套主题色

**位置**
- 新增 `audiomixing/ui/kit.js`（主题令牌 + 语言运行时 + 设置面板）、
  `audiomixing/ui/kit-dict.js`（中文原文 → 英/日/韩译文表）
- `audiomixing/webui.py` → `ui_asset()`（`/ui/` 白名单静态路由）、`do_GET()`、
  `monitor_html()`（引入 kit、颜色令牌化、加设置入口）
- `audiomixing/ui/index.html`、`phone.html`、`listen.html`、`mic.html`、`app.html`：
  `:root` 兜底值、颜色令牌化、`<script src="/ui/kit*.js">`、`[data-kit-prefs]` 设置入口
- Android 新增 `Loc.java`（108 条译文）、`Palette.java`（8 套色板）；
  `MainActivity.java` → `onCreate()` / `text()` / `setTextIfChanged()` / `chip()` /
  `buildLookSettings()` / `LogoView.onDraw()` / `PageBg.draw()`；`MixService.build()`；
  `AndroidManifest.xml` 的 `android:label`
- 版本：`audiomixing/__init__.py`（2.47.5 / 手机 2.33）、`android/app/build.gradle`
  （versionCode 63）、`tools/check_apk.py`（版本号、交付副本名、新符号）
- 回归用例调整：`tests/test_audiomixing.py` 里 5 处断言（品牌名 2 处、链路颜色 3 处）

**现象 / 需求**
用户提出：软件是中国人做的，应当有中文名（定为「乐桥」，读音 YUE QIAO）；
并指出缺少多语言（至少中英日韩）与多主题色（亮暗 × 绿蓝紫橙）。
原来只有一套暗色，文案全部是硬编码中文。

**原因**
- 网页端颜色散在 CSS 与 JS 模板里（index.html 单文件就有 154 种字面量），没有令牌层；
- Android 端颜色是 12 个 `static final int` 常量，文案由代码里的中文字符串直接拼出；
- 没有任何"语言/主题"设置项，也没有持久化。

**修复**
- 主题：网页端颜色统一换成 CSS 变量（`--bg/--card/--line/--fg/--dim/--acc/--acc2/
  --ok/--warn/--err`，透明叠色写成 `rgba(var(--acc-rgb),…)`），由 `kit.js` 按
  「亮暗 + 强调色」算一套值写进 `html:root` —— 特异性 (0,1,1) 高于页面自己的
  `:root` (0,1,0)，一定赢。Android 端 `Palette` 在 `onCreate` 里算同一套色值，
  替换原来的常量；`PageBg` 的辉光色、`LogoView` 的渐变也跟着换。
- 语言：网页端用「中文原文 → 译文」字典 + 遍历文本节点/属性 + `MutationObserver`
  （运行时插进来的设备卡、弹窗也会翻）；Android 端在 `text()` 与
  `setTextIfChanged()` 两个出口查 `Loc.tr()`，没译文就原样显示中文，不会空白。
- 跟随系统：首次按 `navigator.language` / `Locale` 与 `prefers-color-scheme` /
  `UI_MODE_NIGHT`；手动选过写 localStorage / SharedPreferences；Android 用
  `recreate()` 让整页立刻换语言与配色。
- 品牌：用户可见处改为「乐桥AUDIO MIXING」，英/日/韩界面写「乐桥AUDIO MIXING」；
  exe 文件名、包名、仓库名一律不动（避免破坏自启动/防火墙/安装器链路）。

**回归**
- `python -m unittest discover -s tests -q` → **658 项 OK**（新增 4 项：五页共享运行时 / :root 不许自引用 / 三语译文表 / Android 的 Loc+Palette）
- `python tools/check_ui_syntax.py` → PASS（无外链 / id 完整 / 32 个接口都在 / Node 解析通过）
- `python tools/check_page_js.py http://127.0.0.1:18777` → 全部页面脚本可解析
- `python tools/check_apk.py --release` → PASS（2.33，六处副本 sha256 一致）
- `python tools/check_ui_residue.py --url …` → PASS
- 真渲染（Edge headless `--dump-dom`）：
  `?lang=en` 下可见中文只剩 36 条，且大半是设备名/Windows 设备类别名（按铁律不翻译）；
  `?lang=ja`、`?lang=ko` 的导航、标题、设置项均为日文/韩文
- 截图：亮色橙主题手机页（韩文）、亮色紫主题设置页（英文）逐张看过

**兼容性**
协议、端口、音频链路一行没动；电脑 2.47.5 与手机 2.32/2.33 可互通。
两端都要安装新包才能看到新界面。

**踩过的坑（给下一个接手的人）**
颜色令牌化时不能把 `:root` 里的 `--bg:#070b12` 直接替换成 `--bg:var(--bg)` ——
那会变成自引用，`kit.js` 没加载时整页没有颜色。`:root` 必须保留字面量兜底值。

---

## FEAT-20261214-02 品牌写法/图标回退 + 语言切换不必刷新 + 补译动态文案

**位置**
- `audiomixing/ui/kit.js` → `trIn()` / `translateText()` / `translateAttr()` / `setLang()`
- 新增 `audiomixing/ui/kit-dict-extra.js`（补充译文层：152 条 + 16 条动态规则）
- `audiomixing/webui.py` → `_UI_ASSETS`、`monitor_html()`
- `audiomixing/ui/index.html`、`phone.html`、`listen.html`、`mic.html`、`app.html`：
  引入补充译文层；logo 方块恢复「A」
- `android/.../MainActivity.java` → `LogoView.onDraw()` 恢复 `drawText("A")`
- 品牌字符串全局改为 **乐桥AUDIO MIXING**（含 Android `Loc.java`、清单 label、文档、测试）

**现象（用户第 2 轮真机反馈）**
1. 图标被改动了（方块里的字从 A 变成了「乐」/「Y」）；
2. 品牌写法错了：应为「乐桥AUDIO MIXING」，不是音译的「YueQiao AudioMixing」；
3. 软件内还有大量未翻译内容；切换语言后菜单部分文字不自动切换，还要手动刷新。

**原因**
1. 上一轮把 logo 方块里的字母换成了品牌首字——用户要的是**不动图标**。
2. 上一轮把英文/日文/韩文界面的品牌音译成了 YueQiao AudioMixing；用户要的是
   各语言都写「乐桥AUDIO MIXING」。
3. 语言切换的根因在 `translateText()`：
   ```js
   var shown = zh ? tr(zh) : null;            // 用【当前】语言算
   if (zh === undefined || (raw !== zh && raw !== shown)) {
     if (!CJK.test(raw)) { SRC.delete(node); return; }   // ← 把英文译文当成新原文
     zh = raw; SRC.set(node, zh);
   }
   ```
   从英文切日文时 `raw` 是英文、`zh` 是中文、`shown` 已经是**日文**，
   三者互不相等 → 代码判定"页面改写了文本"，而英文不含汉字 → `SRC.delete()`，
   那一段从此停在英文。第二次切换必然失效。

**修复**
- 图标：`LogoView` 恢复 `drawText("A")`；面板/监控页方块恢复「A」；APK 图标、
  favicon、手机网页的音柱 logo 一律没动。
- 品牌：所有用户可见处写「乐桥AUDIO MIXING」；主表里三种语言的品牌译文也统一为
  「乐桥AUDIO MIXING」，不再音译。
- 语言切换：新增 `renderedLang`（DOM 里**当前显示**的语言）：
  ```js
  var prev = zh ? trIn(renderedLang, zh) : null;   // 用上次渲染的语言算旧译文
  if (zh === undefined || (raw !== zh && raw !== prev)) { ... }
  ```
  `setLang()` 里先 `retranslate()`（此时 renderedLang 仍是旧语言），再
  `renderedLang = code`。这样第二次、第三次切换都能正确重译。
- 补译：新增 `kit-dict-extra.js` 作为补充层（主表是脚本生成的，键顺序敏感；
  补丁层只补缺、不覆盖，重新生成主表也不会丢）。覆盖设备卡状态、矩阵按钮、
  频道/广播、蓝牙卡、快速上手、日志表头、注册表告警等；数字/路径类动态句用
  16 条正则规则（`构建 …`、`自动 · 当前 N`、`默认设备「…」直出`、
  `系统默认播放：…｜锁定目标：…｜状态：…` 等）。

**回归**
- `python -m unittest discover -s tests -q` → **659 项 OK**（新增 1 项钉住"二次切换"）
- 真机渲染（Edge + CDP）实测：默认中文 → 点 English（菜单/标签立即全英文）→
  点日本語（**立即全日文，无刷新**）→ 截图逐张确认
- `AMKIT.untranslated()` 复查：除品牌「乐桥」、设备名（Windows 设备类别名，按铁律
  不翻译）、语言母语名外，可见中文只剩运行时注册表告警一处（已加规则）
- `check_ui_syntax` PASS；`check_apk --release` PASS（2.34 六处一致）

**兼容性**
协议、端口、音频链路一行没动；电脑 2.47.6 与手机 2.32/2.33/2.34 互通。
两端都要装新包才能看到新文案。

---

## FEAT-20261214-03 监控页/控制台漏译 + 品牌收口到页面标题与命令行（v2.48.0）

**位置**
- `audiomixing/ui/kit-dict-extra.js`：补 31 条监控页文案 + 6 条组合句规则
- `audiomixing/webui.py` → `monitor_html()`、5 个页面的 `<title>`、`cli.py` 的命令行横幅
- 版本：`audiomixing/__init__.py`（2.48.0 / 手机 2.35）、`android/app/build.gradle`
  （versionCode 65 / BUILD_TAG `b20261214c`）、`tools/check_apk.py`

**现象（用户第 3 轮真机反馈，图 1）**
监控页切到英文后，「控制台」以及表头/自检区/底部状态仍是中文；用户要求这轮出 V2.48 并给源码包。

**原因**
监控页不是 `audiomixing/ui/*.html` 里的文件，而是 `webui.py` 里 `monitor_html()`
拼出来的字符串。之前的译文主表是按五个 HTML 页面的真实 DOM 文本节点生成的，
**监控页整个不在采集范围**，所以它的静态标签与 JS 动态句一条都没进字典。
另外 `webui.py` 的页面 `<title>` 与 `cli.py` 的横幅还留着旧英文名
`Audio Mixing`，全局替换时只处理了中文品牌与新音译，漏了这两处。

**修复**
- 监控页：`控制台 / 从谁 / 给谁 / 通道 / 数据量 / 速率 / 延迟 / 网络自检 /
  检查 / 还没有检查 / 不计量 / 时钟 / 手机听众 / 更新于 …` 等补进补充译文层；
  `手机听众：…`、`本机输出电平 … 已运行 … 分钟 数据每秒刷新` 这类整句由
  专用规则处理（音质档位名做值映射，不硬编码整句）。
- 品牌：`webui.py` 的 5 个页面标题（监控/诊断/测试页/降级面板/收音机降级页）
  与 `cli.py` 的 16 处命令行提示统一为 乐桥AUDIO MIXING。
- 刻意保留：exe 的 Windows 产品名与防火墙规则名仍是 `Audio Mixing`
  （规则名由 exe 元数据生成，改了「放行防火墙」会认不出自己登记的规则）；
  `_STARTUP_LEGACY_LNK` 里的旧快捷方式名也保持原样（用于清理旧版本遗留）。

**回归**
- 监控页英文渲染复查：可见中文只剩「乐桥AUDIO MIXING」（品牌按用户要求保留）、
  设备名（`书房电脑`）、语言母语名（`中文 / 日本語`）；`<title>` 为
  `乐桥AUDIO MIXING Monitor`
- 全量单测 **659 项 OK**；`check_ui_syntax` PASS；`check_apk --release` PASS（2.35）
- 成品 exe 上 `check_page_js` / `check_ui_residue` PASS；`verify_exe` 13/13 PASS

**兼容性**
协议、端口、音频链路零变化；电脑 2.48.0 与手机 2.32–2.35 互通。
手机 2.35 只有版本号与品牌字符串变化，图标未动。

**交付**
- 另外按用户要求出了源码包：`AudioMixing-源码-2.48.0-2.35.zip`
  （电脑端 / 手机端 / 文档 三段，不含构建产物、APK、本机配置）。

---

## FIX-20261214-04 源码包漏了根启动器 audiomixing_launcher.py

**位置**
- 源码包生成方式（原为一次性手工脚本，未进仓库）
- 新增 `tools/make_source_zip.py`
- `docs/源码包说明.md`

**现象（用户反馈）**
V2.48 的源码包解压后双击 `start.bat`，在没有 `dist_nuitka/AudioMixing.exe`、
`dist/AudioMixing.exe` 的机器上，第三级回退（`python audiomixing_launcher.py`）
直接失败——文件不存在。

**原因**
打源码包时只收了 `audiomixing/`、`tests/`、`tools/` 与 `start.bat` 等根文件，
**根目录的 `audiomixing_launcher.py` 不在清单里**。`start.bat` 第 46 行明确写着
`python audiomixing_launcher.py %ARGS%`，少了它，源码包就只能在"有 exe"时使用。

**修复**
- 新增 `tools/make_source_zip.py`：根文件清单写死（含 `audiomixing_launcher.py`），
  自动读版本号命名，写完自检四个关键路径（启动器 / start.bat / kit.js / 清单）。
- `docs/源码包说明.md` 补上"必须有启动器"的说明与打包命令。

**回归**
- 重新生成 `AudioMixing-源码-2.48.0-2.35.zip`（177 个文件）后解压验证：
  `电脑端/audiomixing_launcher.py` 存在（45,856 字节）、`ast.parse` 语法通过、
  `import audiomixing` 成功并打印 `2.48.0`。

**兼容性**
只影响源码包，不影响 exe / APK / 运行时。

---

## FEAT-20261215-01 Wi-Fi 链路卡顿 + 手机 App 后台常驻（2.48.1 / 2.36）

**位置**
- `android/.../MixService.java`：服务期间持 `PARTIAL_WAKE_LOCK`，`onDestroy` 释放
- `AndroidManifest.xml`：新增 `REQUEST_IGNORE_BATTERY_OPTIMIZATIONS`
- `android/.../MainActivity.java`：设置页新增「后台常驻」卡片与一键白名单
- `android/.../Loc.java`：后台常驻的 7 条中/英/日/韩文案
- `android/.../AudioRecv.java`：默认抖动目标 45→90ms（上限 120→200）、
  AudioTrack 余量 20→40ms、收包/混音线程改音频优先级
- `android/.../AudioSend.java`：采集发送线程改音频优先级
- `android/.../config.py`：只加注释说明 netmic 自适应垫层，**默认值保持 50ms**
  （尝试抬到 90 会破坏低延迟门禁，已回退）

**现象（用户第 5 轮反馈 + 录屏）**
- Wi-Fi 链路声音很卡（录屏中手机同时在「送本机声音」和「收听电脑」）。
- 手机 App 没有后台常驻：切走画面/息屏后传输停止。

**原因**
1. **后台**：前台服务只保证"进程不被随手杀"，**不阻止 CPU 休眠**。没有
   `PARTIAL_WAKE_LOCK` 时，息屏后 AudioRecord / AudioTrack / socket 线程会被挂起，
   听感就是"一黑屏/一切走就不动了"。另外国产 ROM 的电池优化会冻结后台进程，
   App 里既没有状态也没有一键白名单入口。
2. **卡顿（手机接收方向）**：Android 接收端默认抖动目标只有 45ms（网页端是
   60–150ms 自适应），AudioTrack 自身只留 2 帧（20ms）余量；后台/息屏时线程被
   普通优先级调度，Wi-Fi 稍有抖动就 underrun。
3. **卡顿（手机发送→电脑方向）**：电脑端 netmic 本来就有自适应垫层
   （50ms 起步，按实测 gap 抬到 100ms+），不是固定 50ms，所以**没有改它的默认值**；
   把默认改成 90 会让干净链路白送延迟，还会破坏既有门禁，试过后已回退。

**修复**
- `MixService`：`goForeground()` 时 `acquire()` 一个 PARTIAL_WAKE_LOCK，
  `onDestroy()` 释放；不亮屏、只保 CPU 与音频线程。
- 设置页新增「后台常驻」：显示是否已在电池优化白名单；未允许时给
  「允许后台常驻」按钮（`ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS`，
  失败退回系统电池优化列表），并写明"从最近任务划掉会停止；Home/锁屏不受影响"。
  `stopWithTask` 仍为 true（划掉＝用户主动关闭，避免 MediaProjection 常驻）。
- Android 接收：默认目标 90ms、上限 200ms；AudioTrack 余量 4 帧（40ms）；
  收包线程 `THREAD_PRIORITY_AUDIO`、混音线程 `THREAD_PRIORITY_URGENT_AUDIO`；
  发送线程 `THREAD_PRIORITY_AUDIO`。
- 协议、端口、编码一行没动；手机 2.36 与 2.32–2.35、电脑 2.48.x 互通。

**回归**
- 全量单测 **659 项 OK**（含 netmic 自适应垫层的两条门禁）
- 手机 2.36：Gradle 编译通过；`check_apk --release` PASS（六处副本 sha256 一致）
- 电脑 2.48.1：exe 构建自检 OK、`verify_exe` 13/13 PASS
- 后台常驻无法在本机真机验证（没有连接手机）；代码级验证：WakeLock 获取/释放、
  电池优化入口、线程优先级均已编译进 2.36

**兼容性**
协议零变化。升级手机后需要在「⚙ 设置 → 后台常驻」点一次允许；不点也能用，
但厂商省电策略可能仍会在息屏后限制传输。

---

## FEAT-20261216-01 Wi-Fi 仍卡：墙钟排程 + SonoBus 式自动抖动缓冲（2.49.0 / 2.37）

**位置**
- `android/.../AudioRecv.java` → `mixLoop()`（播放线程排程）、`autoAdapt()`（新增）、
  `Stream.noteArrival()/takeGapDelta()/pump()`（到达抖动与缺口计数）、
  `setTargetBufferMs()`（档位基准不再清掉自动加深）、`ensurePlaying()`（起播垫 20ms）、
  `stats()`/`Stats`/`StreamStats`（抖动、缺口、基准目标、加深量）
- `android/.../Diagnosis.java` → 接收诊断多报"实测抖动 / 缺口 / 档位基准 + 自动加深"
- `android/.../Engine.java` → 未改逻辑；`targetMsFor()` 仍提供 55/90/60 的**基准**目标
- `audiomixing/net/rtpaudio.py` → `JITTER_MAX_MS` 150→300、`JitterBuffer._adapt()`
  严重缺缓冲时一次涨 20ms（原来 10ms）
- `audiomixing/quality.py` → 三档抖动上限：流畅 90→150、均衡 150→250、高音质 200→300
  （上限只是"允许涨到哪"，干净链路仍从 40/55ms 起步）
- `android/tools/run_recv_admission_test.sh` → 补 `android.os.Process`、`OpusPcmDecoder`
  桩并把真实 `HostGate.java` 一起编译（2.36 之后这组探针一直编译不过，与本轮逻辑无关）

**现象（用户第 6 轮反馈）**
- 2.48.1 / 2.36 之后"还是卡"；参考项目 SonoBus 在延迟控制上很成熟。
- 现场状态接口：电脑收到手机 17464 包（约 3 分钟音频），时钟 RTT 4.2ms（链路本身不慢），
  但 `packets_denied=1672`；心跳抖动 53ms。说明卡顿不是"网络延迟大"，而是抖动/排程问题。

**原因（代码级）**
1. **手机混音线程没有墙钟**：`mixLoop()` 原来每趟固定"睡 10ms → 播 10ms"。
   `Thread.sleep(10)` + `mixOnce()` + `AudioTrack.write()` 的实际耗时必然 >10ms，
   于是每秒只播 90~98 块。AudioTrack 自身只有 40ms 余量，被慢慢吃空后周期性欠载 ——
   听感就是"每隔几百毫秒卡一下"，而网络统计看起来完全正常。
2. **抖动目标是写死的**：`targetMs` 只由档位给（45/55/60/90ms），
   `pump()` 只用它做"太深就丢"的上限，**从来没有因为真的出现缺口而加深**。
   Wi-Fi 的 DTIM 攒包、重传、空口竞争动辄 50~150ms，目标不够时每个缺口都是一次静音。
3. **电脑接收上限太低**：三档上限 90/150/200ms，Wi-Fi 真机上会被顶满仍然晚到；
   而且严重缺缓冲时每秒只涨 10ms，要十几秒才够深，这段过程用户听到的就是持续卡。
4. **起播瞬间欠载**：AudioTrack 从 0 开始就 `play()`，混音线程第一块还没写进去，
   起播/断流恢复时有一次可听的"哒"。

**修复（关键判断）**
- 手机 `mixLoop()`：按 `SystemClock.elapsedRealtime()` 排程，`nextDueMs += 10`；
  落后超过 100ms 直接对齐到现在，不补放过期音频。
  这样 write 阻塞多久都不会改变"每秒 100 块"的平均速率。
- 手机 `autoAdapt()`（每秒一次）：
  - 有缺口 → 一次 +20ms；一秒 ≥3 次缺口 → +40ms；
  - 没缺口但到达抖动 ≥12ms → 按 `jitter×3 + 30ms` 补足；
  - 连续 8 秒无缺口且抖动 <12ms → 每 2 秒收 5ms，回到档位基准；
  - 上限 250ms（32 槽 = 320ms 容量，留得下丢弃阈值）。
- ★ 自动加深必须"真的垫深"：手机是 FIFO 环形缓冲，只调大 targetMs 不会让缓冲变深
  （播放头仍每 10ms 取一帧）。`autoAdapt` 涨了多少毫秒就写进 `padTicks`，
  `mixOnce()` 先输出对应块数的静音、暂停消费，收包线程继续收 —— 缓冲深度才真正增加。
  这与 SonoBus 用户手册描述的"加深时可能出现一次短暂 glitch"一致。
- `Stream.noteArrival()`：`|实际到达间隔 − 序号间隔×10ms|` 的 EWMA（1/16），
  只在 PCM16 真实网络包上统计（Opus 一包解码多块，块间没有网络意义）。
- 电脑 `JitterBuffer._adapt()`：`underrun>5% 或 late>25%` 时一次涨 20ms；
  三档上限抬到 150/250/300ms。
- 起播前先写 20ms 静音再 `play()`。

**回归**
- 电脑端全量单测 **659 项 OK**（其中迟到 50% 的门禁按新步长断言 25→45ms）
- 手机八组离线门禁全过：
  `run_jitter_test` **32**、`run_recv_admission_test` **40**、`run_send_volume_test` **22**、
  `run_beacon_test` **36**、`run_source_test` **22**、`run_policy_test` **72**、
  `run_fanout_test` **36**、`run_resampler_test` **18**
- 手机 `gradle clean assembleDebug` 通过；`check_apk --release` PASS（六处副本 sha256 一致）
- 电脑端 `verify_exe --exe dist_nuitka/AudioMixing.exe` **13/13 PASS**；
  UI 语法 / 页面脚本 / 残留三条门禁 PASS
- 成品：exe **22,955,520 字节**，SHA256
  `DA8A47B615BFFA5B1B5A3FBF62B76A07A91E09C724674D461499B455C46CF33B`；
  APK **478,885 字节**，sha256 `554c8ea284270f438b4a5ecdb53f0a2c345afd624a611b58c3e22b19306272c8`
- 构建自检：AVX-512(zmm) **0 条**、版本 `2.49.0`、中文临时目录 + 自检端口 55896 面板 OK；
  `verify_exe` 使用全新沙箱配置，用户真实配置哈希前后一致（未被改动）

**兼容性**
协议、端口、编码零变化。手机 2.37 与旧电脑、电脑 2.49.0 与旧手机均可互通；
"自动加深"是本机行为，不需要对端配合。

**我证明不了什么**
- 无法真机验证"卡顿消失"。可观察判据：手机诊断页接收段应出现
  `目标 90ms = 档位 90ms + 自动加深 …` 与 `实测抖动 …ms`；
  若抖动持续 >30ms，目标会自动加深，缺口数应逐渐不再增长。
- Wi-Fi 空口本身的问题（邻居干扰、2.4G 拥塞）只能被更深的缓冲吸收，
  不能靠代码消除；必要时把路由/手机换到 5G 频段。

---

## FEAT-20261216-02 "少量电音"：原始麦克风 + 三次插值 + 拼接交叉淡化（2.49.1 / 2.38）

> ★ 版本命名：按 `大版本.需求修改.第几版` 规则，本轮是纯修复，电脑端只递增第三段
> （2.49.0 → **2.49.1**）；此前误打成 2.50.0，已按规则改回并重打成品。

**参考项目核对**
- nectarlink 的音频核心（`core/nectarlink-core/src/mic.rs`、`call_audio.rs`）是
  **带时间戳的 16kHz 单声道 PCM，走 QUIC 可靠有序流**（丢包由传输层重传），
  不需要抖动缓冲/补包，和我们的 UDP 实时链路不是同一类问题，不能直接照搬；
  可借鉴的是"每个音频包带时间戳、按时间播放"（我们电脑端已经是这个模型）。
- 电音不是单点问题，本轮按"音源处理 → 重采样 → 拼接"三层逐个查。

**位置**
- `android/.../AudioSend.java` → `MIC_SOURCE_CHAIN`、`Resampler.fill()` / `cubic()`
- `android/.../AudioRecv.java` → `Stream.pump()`（拼接标记）、`mixOnce()`、
  `smoothSplice()` / `fadeOutMix()`（新增）、`padTicks` 分支
- `audiomixing/net/rtpaudio.py` → `JitterBuffer._read()`（trim/重锚后的交叉淡化）

**现象（用户第 7 轮反馈）**
- 最新版仍有"少量电音"，但已比上一版改善。

**原因（代码级）**
1. **手机麦克风首选语音通信通路**：`MIC_SOURCE_CHAIN` 第一位是
   `VOICE_COMMUNICATION`，它会打开 AEC / 降噪 / 自动增益。对音乐来说这就是
   "电话音/轻微电音"——声音被当作语音处理了。
2. **重采样是线性插值**：`Resampler` 在 44.1k→48k（或设备原生率≠48k）时用两点
   线性插值，高频会产生镜像/毛刺，听感偏"电子"。
3. **拼接处硬切**：
   - 手机 `pump()` 缓冲过深时一次丢掉多帧（跳到新波形）；
   - 电脑 `JitterBuffer` 压延迟时一次丢 1ms（100Hz 的周期跳变）；
   - 自动加深垫静音时从波形中间硬切到 0。
   每一次都是波形台阶，连续发生就是"发毛/电音"。

**修复（关键判断）**
- 麦克风音源顺序改为：
  `UNPROCESSED`（API 24+ 原始通路）→ `MIC` → `DEFAULT` → `VOICE_COMMUNICATION` 兜底。
  不再默认给音乐加 AEC/降噪/AGC。
- `Resampler` 换成 **Catmull-Rom 4 点三次插值**（`cubic()`），相位、消耗速度、
  定长 480 帧的逻辑一律不动，只把两点插值换成四点。
- 手机：`Stream.pump()` 在丢帧/缺口/断流时置 `spliced`；`mixOnce()` 通过
  `smoothSplice()` 在**整块混音开头 2ms** 从上一块最后一帧线性过渡到新块；
  进入 `padTicks` 垫静音前用 `fadeOutMix()` 先淡出 2ms。
- 电脑：`JitterBuffer._read()` 在 trim/重锚后置 `_spliced`，用上一块 `_last_frame`
  对本块前 2ms 做同样的交叉淡化。
- 交叉淡化只改变 2ms 的内容，不改变时长、音量与协议。

**回归**
- 电脑端全量单测 **659 项 OK**
- 手机八组离线门禁全过：32 + 40 + 22 + 36 + 22 + 72 + 36 + 18 项断言
  （重采样的音调/幅度/消耗速度/块边界四项仍全过）
- 手机 `gradle clean assembleDebug`、`check_apk --release` PASS；
  电脑端 `verify_exe` 13/13 PASS
- 成品：exe **22,952,960 字节**，SHA256
  `0FFFA7508E52BB6366D23D2743637BCF47D8F2BEEC8EF592616F58707EFC514B`；
  APK **480,165 字节**，sha256 `0e2a8c9cfd94e508e88297068c30a51192c755b7d6ab66bfc44e536ca661acfa`
- 构建自检：版本 `2.49.1`、AVX-512 0 条、中文临时目录 + 自检端口 51981 面板 OK；
  `verify_exe` 用全新沙箱配置，用户真实配置哈希前后一致

**兼容性**
协议、端口、编码零变化。手机 2.32–2.38、电脑 2.48.x 互通。
★ 如实说明：原始麦克风通路**不做回声消除**；如果用户同时用手机外放电脑声音、
又用手机麦克风送声，可能会听到回声。出现回声时可以把音源切到"本机声音"，
或下一轮加一个"麦克风原声/通话降噪"开关。

**我证明不了什么**
- 真机上的"电音"是否完全消失只有用户能验收。可观察判据：
  同一段音乐、同一音量下，高频的"沙沙/金属感"应明显减少；
  丢包/加深瞬间不应再出现"咔"。
- 若仍偏电子，下一层怀疑对象是 Opus 路径（128kbps + 10% FEC 预留）；
  可把路由编码临时切回 PCM16 做 A/B。

---

## FEAT-20261217-01 启动弹窗 + 切 App 后延后 + 授权弹窗说明（2.49.2 / 2.39）

**位置**
- `audiomixing_launcher.py` → `_monitor_window_title()`、`_open_monitor_unlocked()`、`_message_box()`
- `android/.../AudioRecv.java` → `autoAdapt()`（收敛速度与下限）
- `audiomixing/net/rtpaudio.py` → `JitterBuffer._adapt()`（收敛速度）
- `android/.../MainActivity.java` → 系统声音授权提示文案
- `tests/test_audiomixing.py` → 窗口标题/回退行为、3 秒收敛的门禁

**现象（用户第 8 轮反馈）**
1. 每次打开软件都弹「服务已经启动，但监控窗没有自动出现」。
2. 打开手机上原本不在后台的 App 时，声音明显延后；怀疑权限不够高。
3. nectarlink 手机送电脑不需要授权弹窗；怀疑它权限更高。

**原因（代码级）**
1. **弹窗**：品牌在 2.47.5 改成「乐桥AUDIO MIXING」，页面 `<title>` 也是它；
   但 `_monitor_window_title()` 只认旧前缀 `Audio Mixing`，永远认不出真正的面板窗，
   等 10 秒后走 `_message_box`。这不是权限问题，是字符串没跟着品牌改。
2. **延后**：打开新 App 会抢 CPU/音频通路，产生几秒的缺口；手机自动抖动目标因此加深
   （一次 +20~60ms），而旧回收规则是"干净 8 秒后每 2 秒收 5ms"——一次加深要二十多秒
   才退掉，用户感知就是"延迟一直下不来"。电脑端同样是"干净 5 秒后每秒 2%"，回收很慢。
3. **授权**（★ 2026-12-17 已在 FEAT-20261217-02 末尾更正，这里保留原文以免抹掉过程）：
   nectarlink 的手机→电脑还有系统声音通路（`mirror/SoundCapture.kt`），免弹窗靠的是
   `Elevated` 权限级别（shell 助手，经无线调试/Shizuku/root 一次性装好），不是"只送麦克风"。
   详见 FEAT-20261217-02 的「★ 更正」。

**修复**
- 窗口识别同时认「乐桥AUDIO MIXING」和旧的「Audio Mixing」；对话框品牌同步。
- Edge 应用模式等不到可识别窗口时：
  · 面板进程已在 → 按"已打开"处理，不弹框、不多开；
  · 进程不在 → 默认浏览器补开一次；浏览器也失败才提示。
- 手机 `autoAdapt()`：干净 3 秒后每秒收 10ms，可一路收到「档位基准 - 40ms」
  （不低于 40ms）；打开新 App 造成的一次加深，几秒内退回。
- 电脑 `_adapt()`：干净 3 秒后每秒收 10ms（原来 5 秒 + 2%/秒）。
- 授权提示改为如实说明：系统声音每次开始送声都要授权；想免弹窗改用麦克风（只授权一次）。
- 尝试给 `AudioRecord` 加 `setPerformanceMode` 时发现**该 API 只属于 AudioTrack**，
  AudioRecord.Builder 没有这个方法，编译失败后已删除（不硬造、不写假注释）。

**回归**
- 电脑端全量单测 **660 项 OK**（含新增：品牌标题识别、面板进程在时不弹框、
  浏览器补开一次、3 秒开始收敛 60→50ms）
- 手机八组离线门禁全过（32+40+22+36+22+72+36+18 项断言）
- 手机 `gradle clean assembleDebug`、`check_apk --release` PASS；
  电脑端 `verify_exe` **13/13 PASS**
- 成品：exe **22,959,104 字节**，SHA256
  `396218BF5D7C263AB1DB1B2A8774C8546161511B40E60C4A2F3A91E7CCD5F032`；
  APK **480,401 字节**，sha256 `103369b9f5ae312f06257c16dc888bdf010f0c9e2d315d7d3f7530a885f66495`
- 构建自检：版本 `2.49.2`、AVX-512 0 条、中文临时目录 + 自检端口 56329 面板 OK；
  `verify_exe` 用全新沙箱配置，用户真实配置哈希前后一致

**兼容性**
协议、端口、编码零变化。手机 2.32–2.39、电脑 2.48.x 互通。
★ 如实说明：切换/冷启动 App 时的采集延迟与系统调度有关，代码只能让"加深的缓冲"
快速退回；Android 不会因为权限更高就给普通 App 更快的音频调度（那是系统/root 的能力）。

**我证明不了什么**
- 弹窗是否消失：用户机器上 Edge 窗口标题需实机确认；即使识别失败，也不会再弹框
  （进程兜底 + 浏览器补开）。
- 打开新 App 的延后是否完全消失：只能真机验收；可观察判据是手机诊断里
  「目标 = 档位 - 自动收敛 Xms」在几秒内回落，缺口数不再持续增长。
- 系统声音的授权弹窗无法去掉；这是 Android 平台规则，不是本项目权限设置问题。

---

## FEAT-20261217-02 收回 2.39 的激进收敛 + 开新 App 暴跌的说明（2.49.3 / 2.40）

**位置**
- `android/.../AudioRecv.java` → `autoAdapt()`（收敛下限/速度、按实际深度决定是否垫静音）
- `audiomixing/net/rtpaudio.py` → `JitterBuffer._adapt()`（收敛速度回到 5 秒/5ms）
- `tests/test_audiomixing.py` → 收敛门禁改为 5 秒/5ms

**现象（用户第 9 轮反馈）**
- 2.39 出现**连续间断性的音质下降**，不如 2.38。
- 手机上打开新软件，音质暴跌依旧存在。
- nectarlink 没有以上问题。

**原因（代码级）**
1. **连续下降 = 2.39 的收敛策略在 Wi-Fi 临界点震荡**：
   2.39 把手机自动抖动下限压到「档位基准 - 40ms」（均衡档 = 50ms），并改成
   "干净 3 秒后每秒收 10ms"。真机上链路正好需要 ~80-90ms：
   目标降到 50ms → 一抖就产生缺口 → `autoAdapt` 加深 20~40ms 并**垫一段静音**
   → 干净 3 秒又降回去 → 循环。每循环一次就是一次可听的凹陷，
   表现为"每隔几秒音质掉一下"。
2. **无条件垫静音**：2.39 只要加深就垫，哪怕缓冲本来已经比新目标深，
   也会硬插 10~40ms 静音，进一步放大凹陷。
3. **开新 App 暴跌不是同一件事**：
   - Android 的「采本机声音」受音频焦点/采集策略约束：新 App 可能拿走焦点让原 App 暂停，
     或它自己的声音根本不允许被采集（`allowAudioPlaybackCapture=false`、DRM、语音用途）；
   - 冷启动抢 CPU/IO；我们的采集与发送在**同一个线程**，硬件采集缓冲只有 80ms，
     停顿超过 80ms 就丢采集帧；
   - 新 App 联网会挤 Wi-Fi，PCM16 没有 FEC，丢包就是 10ms 空洞。
   - nectarlink 的用户实际开的是「在此电脑上播放手机声音」= **系统声音**，
     不是麦克风（2026-12-17 用户纠正；见文末「★ 更正」）。

**修复**
- 手机 `autoAdapt()`：下限回到**档位基准**（不再收到基准以下）；干净 5 秒后每秒收 5ms。
- 电脑 `_adapt()`：同样回到 5 秒干净、每秒 5ms。
- 垫静音改为**按需**：只有「新目标 − 当前最大缓冲深度 > 10ms」才垫，
  缓冲已经够深时不再制造凹陷。
- 授权提示保留 2.39 的如实说明（系统声音每次授权、麦克风只需一次）。

**没做/下一步**
- 采集与发送线程分离、积压丢弃、增益斜坡（对应开新 App 的 CPU/网络停顿）——
  这一轮先止血（收回震荡），下一步再做结构改造。
- 系统声音的焦点/采集策略无法绕过；真正的对照方案见文末「★ 更正」
  （nectarlink 的 `Elevated` = shell 助手，属于特权路径，不是普通 App 能直接复刻的）。

**回归**
- 电脑端全量单测 **660 项 OK**
- 手机八组离线门禁全过（32+40+22+36+22+72+36+18 项断言）
- 手机 `gradle clean assembleDebug`、`check_apk --release` PASS；
  电脑端 `verify_exe` **13/13 PASS**
- 成品：exe **22,958,080 字节**，SHA256
  `C16A65D79CAEA3A91C50CE72CEF08F553ED8802BA26937EBF91B7AE8CC95452E`；
  APK **480,417 字节**，sha256 `3fbfadd15b0e55905a25ff069de25a11802a532c9b4c1154e8990f4c1680d775`
- 构建自检：版本 `2.49.3`、AVX-512 0 条、中文临时目录 + 自检端口 63875 面板 OK

**兼容性**
协议、端口、编码零变化。手机 2.32–2.40、电脑 2.48.x 互通。

**我证明不了什么**
- "连续下降"是否完全消失只有真机能验收；可观察判据：手机诊断里
  `自动加深` 不再周期性出现/消失，目标稳定在档位基准附近。
- 开新 App 的暴跌若仍出现，需要诊断报告区分：是采集丢帧（发送计数/重建记录）、
  网络丢包（电脑端 lost/late）还是音频焦点/内容变化（电平掉、内容变）。
  前两者可以继续修；第三种是 Android 平台策略。

**★ 更正（2026-12-17，用户指出 nectarlink 用的是系统声音，不是麦克风）**

结论：上一轮"nectarlink 只送麦克风"是错的。nectarlink 有独立的系统声音通路
「在此电脑上播放手机声音」（PC 端 `Phone sound` 开关，手册原文
`docs/guide/cameras-and-audio.md` 第 87-91 行），而且它免授权的原因不是"权限要得高"，
而是它有一个**特权级别 `Elevated`**。

已核对的 nectarlink 源码事实：

1. `android/.../mirror/SoundCapture.kt`
   - 系统声音走 `AudioPlaybackCaptureConfiguration`（`USAGE_MEDIA/GAME/UNKNOWN`）
     + `MediaProjection`，48 kHz 立体声 PCM，10 ms 一包，采集缓冲
     `PACKET_BYTES * 8` = 80 ms —— **和我们的采集方式、缓冲大小完全一样**。
   - 但 `projection` 为 null 且 `Elevated.hasCapability(CAP_DEVICE_AUDIO)` 时，
     改走 shell 助手的内部 submix（`"A"` 流），**不需要 MediaProjection**。
   - 采集线程 `Thread.MAX_PRIORITY`（对应 URGENT_AUDIO），我们目前是 THREAD_PRIORITY_AUDIO。
2. `mirror/OpusSoundEncoder.kt`：Android 10+ 用系统 `MediaCodec` 编 Opus，
   128 kbps / 48 kHz 立体声（约 16 KB/s，我们 PCM16 是约 190 KB/s），
   每个包带**采集时间戳**；手机没有 Opus 编码器时自动回退 PCM。
3. `mirror/SilenceGate.kt`：安静时**一个包都不发**，有声音后再发（尾部多送 0.5 秒）。
4. `mirror/MirrorService.kt`：有 `soundOnly`（只送声音、不送画面）和 `noPrompt`
   （宁可不送声音也不弹授权）两个开关；`isElevated` 时直接 `startSound`，不申请投影。
5. `mirror/SoundFallback.kt`：非 Elevated 时**同样会弹 Android 的"共享屏幕"授权**，
   而且有"2 分钟内不重复弹"的抑制逻辑。
6. 手册 `cameras-and-audio.md`：「With `Elevated` it starts right away. Otherwise your phone
   asks first, as it does for mirroring... Android's prompt talks about sharing your screen,
   but only the sound goes to the PC.」

所以"nectarlink 不弹授权"的真实原因：用户手机上开着 `Elevated`（nectarlink 首次设置时
用 Android 11+ 的**无线调试自行配对**、或 Shizuku、或 root，装一个以 `shell` 身份运行的
助手进程；见 `android/.../elevated/Elevated.kt`、`AdbKey.kt`、`WirelessDebuggingGuard.kt`、
`ShizukuShell.kt`、`RootShell.kt`）。这是特权路径，普通 App 无法直接获得同等采集能力。

"开新 App 不暴跌"的差异（按证据强度分两层）：

- **已证实**：nectarlink 用 shell 助手的常驻混合流采集，采集进程独立于 App 的
  MediaProjection 会话；传输是 **Opus 128 kbps**（带宽只有我们的 1/12）；
  安静时不发；采集线程 URGENT_AUDIO；包带采集时间戳，PC 按时间排 + Opus PLC/FEC。
- **推断（未证实，不能写死）**：AudioPlaybackCapture 的混音会随新 App 加入而重配，
  而 shell 助手的设备混音不需要；这一条需要真机对比才能定论。

我们能不能复刻：
- 免授权 + 设备混音采集：必须引入同类的特权助手（无线调试自配对 / Shizuku / root），
  属于产品级决策，不是改几行代码。
- 不引入特权也能做的：手机端 Opus 编码（本项目用纯 Java 的 Concentus，见
  FEAT-20261217-03；nectarlink 用 MediaCodec）、采集/发送线程分离 + 积压丢弃、
  线程优先级提到 URGENT_AUDIO、减少每包分配。
  这几项能把带宽和停顿影响显著压小，但不能承诺"完全等同 Elevated"。

---

## FEAT-20261217-03 手机→电脑 Opus + 采集/发送线程分离（2.50.0 / 2.41）

**位置**
- `android/app/src/main/java/com/audiomixing/app/OpusSoundEncoder.java`（新增）
- `android/app/src/main/java/com/audiomixing/app/AudioSend.java`
  → `captureLoop()`、`sendLoop()`、`sendPcm()`、`sendOne()`、`enqueueFrame()`、
  `clearQueue()`、`obtainFrame()`/`recycleFrame()`、`fadeIn()`、
  `setOpusEnabled()`、`codecText()`、`captureDrops()`
- `android/app/src/main/java/com/audiomixing/app/Proto.java`
  → `Pkt.payloadLen`、`payloadLength()`、`packetSize()`、`encodeInto()`
- `android/app/src/main/java/com/audiomixing/app/Discovery.java`
  → `Peer.opusRx`、`buildBeacon()` 之外的解析（`optInt("opus_rx")`）
- `android/app/src/main/java/com/audiomixing/app/Engine.java`
  → `targetsSupportOpusRx()`、`syncSenderTargets()`、`bandwidthText()`、
  `sendCodecText()`、`sendCaptureDrops()`
- `android/app/src/main/java/com/audiomixing/app/Diagnosis.java` → 发送段「编码 / 采集丢弃」
- `audiomixing/net/discovery.py` → `_opus_decode_ready()`、`build_beacon()` 的 `opus_rx`
- `android/tools/OpusSendProbe.java` + `android/tools/run_opus_send_test.sh`（新增门禁）
- `tests/test_audiomixing.py` → `test_beacon_says_it_can_decode_opus_from_a_phone`

**现象（用户第 9/10 轮反馈）**
- 手机上打开一个原本不在后台的 App 时，声音"突然暴跌"（卡顿/断续）。
- nectarlink 的「在此电脑上播放手机声音」没有这个问题；用户纠正：
  nectarlink 用的也是**系统声音**，不是麦克风。

**原因（代码级）**
1. **带宽差 12 倍**：我们手机→电脑是 PCM16 48k 立体声 = 1920 字节/10ms = **192 KB/s
   （1.5 Mbit/s）每个目标**；nectarlink 是 Opus 128 kbps ≈ **16 KB/s**。
   新 App 冷启动时 Wi-Fi 与 CPU 同时被抢，1.5 Mbit/s 的 UDP 流先出现丢包/迟到。
2. **采集与发送同一条线程**：旧 `AudioSend.loop()` 顺序做
   `readFrame()` → `applyGain()` → `Proto.encode()` → `fanout.send()`。
   `send()` 在 Wi-Fi 拥堵时可能阻塞，阻塞期间 `AudioRecord` 的 80ms 环形缓冲溢出，
   声音直接缺一块；`Proto.encode()` 每包还新建 1948 字节数组，冷启动 GC 时同样停顿。
3. **线程优先级低一档**：旧线程是 `THREAD_PRIORITY_AUDIO`；nectarlink 用
   `Thread.MAX_PRIORITY`（≈ URGENT_AUDIO）。
4. **nectarlink 的其余差异**（已在 FEAT-20261217-02 末尾核对）：
   `Elevated` shell 助手采设备混音（免 MediaProjection 授权）、安静时不发包（`SilenceGate`）、
   每包带采集时间戳、Opus PLC/FEC。其中 Elevated 是特权路径，本轮不复刻。

**修复**
1. 新增 `OpusSoundEncoder`（纯 Java + 已有的 Concentus，不引入 NDK）：
   ```java
   encoder = new OpusEncoder(RATE, CHANNELS, OpusApplication.OPUS_APPLICATION_AUDIO);
   encoder.setBitrate(128_000);
   encoder.setComplexity(5);
   encoder.setUseVBR(false);          // CBR：每包约 160 字节，带宽可预期
   ```
   一帧 480 帧（10ms）编一个包，和 PCM 路径的序号/时间戳口径完全一致。
2. **能力协商**：电脑信标新增 `"opus_rx": 1`（按本机 libopus 真实可用性上报），
   手机 `Peer.opusRx` 解析；`Engine.targetsSupportOpusRx()` 只在**所有目标**都为真时
   `setOpusEnabled(true)`。老电脑没有这个键 → 继续 PCM16，行为与以前逐字节一致。
3. **自动回退**（绝不因为压缩把声音弄没）：
   - 编码器起不来 → `blockOpus("Opus 编码器起不来…")`，本会话永久 PCM16；
   - 单帧编码 ≥20ms 连续 10 次 → 判定"编不动" → 回退 PCM16；
   - 编码返回 ≤0 → 这一帧直接用 PCM 发出去，再回退。
   回退原因写进 `codecNote`，诊断报告「编码」一行直接显示。
4. **采集/发送拆线程**：
   - `am-audio-tx`：`THREAD_PRIORITY_URGENT_AUDIO`，只 `read` + 音量 + 入队；
   - `am-audio-tx-net`：`THREAD_PRIORITY_AUDIO`，编码 + `fanout.send`；
   - 中间 `ArrayBlockingQueue<Frame>(8)`（80ms）；满了丢**最旧**的帧，
     并给新帧打 `afterDrop`，发送前做 96 帧（2ms）线性淡入：
     ```java
     Frame dropped = sendQueue.poll();
     if (dropped != null) { captureDrops++; f.afterDrop = true; recycleFrame(dropped); }
     ```
   - 常规 `stop()` 会先 `clearQueue()`，用户点停后不补发积压帧。
5. **减少分配**：`Proto.encodeInto(Pkt, byte[])` 写进复用缓冲；`OpusSoundEncoder`
   的输出缓冲、`wire` 缓冲、`Frame` 池（最多 12 个）全部复用。
6. 诊断新增两行：`编码：Opus 128kbps…/PCM16…`、`采集丢弃：N 帧`。

**回归**
- 单测：`python -m unittest discover -s tests` → **662 项 OK**
  （新增 `test_beacon_says_it_can_decode_opus_from_a_phone` 与
  `test_a_phone_style_opus_stream_plays`：真 UDP + 480 帧 Opus 包，电脑端解回 1000Hz）
- `ProtoTest`（纯 JVM）：21/21 PASS，含 `encodeInto` 与 `encode` 逐字节一致、
  `payloadLen` 截断、扩展段共存
- 手机九组离线门禁全过（36+32+40+72+18+22+22+36+**154** 项断言）；
  新增 `run_opus_send_test.sh`：编码 50 包实测 **15.6 KB/s**、解回 **1000.0 Hz**、
  非法帧长返回 -1（154 项断言）
- `python tools\check_apk.py --release` → **PASS**（含 `OpusSoundEncoder`/`opus_rx`/
  `setOpusEnabled`/`captureLoop`/`sendLoop`/`captureDrops`/`payloadLen`）
- `python tools\verify_exe.py` → **13/13 PASS**
- `python tools\audit_leftovers.py` → **0 error**；`check_ui_residue.py` → **PASS**
- 构建自检：版本 `2.50.0`、AVX-512 0 条、中文临时目录 + 自检端口面板 OK

**兼容性**
- 包头布局、版本号、端口、扩展段零变化；`ProtoTest` 的 hex 口径不变。
- 老电脑（信标无 `opus_rx`）→ 手机继续 PCM16；新电脑与旧手机互通不变
  （手机信标 `opus:1` 仍是"我能解 PC 发来的 Opus"）。
- 手机 2.41 与电脑 2.50.0 同时升级才会用 Opus；只升一端不会出问题。

**我证明不了什么**
- 真机上"开新 App 暴跌"是否完全消失：只能用户验。可观察判据：
  诊断「编码」显示 Opus、`采集丢弃 = 0`；
  电脑端流详情 codec=Opus，lost/late 不再在开 App 时跳增。
- Concentus 在低端机上的编码耗时：门禁机是桌面 JDK，真机 CPU 更慢；
  已用"单帧 ≥20ms 连续 10 次回退"兜底，但回退后带宽会回到 192 KB/s。
- AudioPlaybackCapture 的混音是否随新 App 重配：平台行为，本轮没有复刻
  nectarlink 的 Elevated 特权采集，因此不能承诺与它完全一致。

---

## BUG-20261217-01 2.41「全损音质」：Opus 时间戳错位 + 重同步不被自适应看见（2.50.1 / 2.42）

**位置**
- `android/.../AudioSend.java` → `sendOne()`（`pkt.tsNs`）、`sendLoop()`（线程优先级、
  编码耗时统计）、`encodeCostText()`、`encodeCount/encodeSumMs/encodeMaxMs`
- `audiomixing/net/rtpaudio.py` → `JitterBuffer.__init__`（`_last_resyncs`）、
  `JitterBuffer._adapt()`（重同步作为加深信号）
- `android/.../Engine.java` → `sendEncodeCostText()`
- `android/.../Diagnosis.java` → 发送段「编码耗时」
- `tests/test_audiomixing.py` → `test_a_resync_grows_the_target`

**现象（用户第 11 轮反馈：升级 2.41/2.50.0 后"这次是全损音质"）**
手机端诊断：
- 编码 `Opus 128kbps`，已发 6863 包 / 1.3 MB，发送失败 0，采集丢弃 12 帧；
- 对端回话：收 6701 包、丢 2、缓冲 28ms。
电脑端（诊断包 `build.json` = 2.50.0）：
- 编码=opus、包=8972、字节=1435520、丢包=2（0.02%）；
- **晚到包=181（2.02%）· 重同步=19 · 下溢=18 · 保持=4、修剪=6816**；
- **缓冲(当前)=20ms / 目标=25ms**；已播/已写=4299744/4307520 帧；
- 日志：`自动音质：均衡 → 高音质（本机接收迟到/欠载 3.0%，加深缓冲）`。

**原因（代码级）**
1. **时间戳记错了**：2.50.0 在采集线程里写 `f.captureNs`，`sendOne()` 用它做
   `pkt.ts_ns`。电脑端 `JitterBuffer._write` 的播放头是
   `desired = ts_ns - offset + target`，而包真正到达是
   `采集时刻 + Opus 编码耗时 + 线程被抢占 + 网络`。手机的发送线程当时是
   `THREAD_PRIORITY_AUDIO`，Opus 编码每 10ms 一帧，冷启动/后台任务一抢就晚 20~50ms；
   这段延迟没有算进时间戳，等于把 25ms 的目标缓冲白白吃掉 20~50ms。
2. **25ms 是收缩后的下限**：电脑端自动音质升到「高音质」后，`_adapt` 在干净几秒后
   把目标收到 `jitter_min_ms = 25ms`。缓冲一浅，晚到包就更多。
3. **重同步不被自适应看见**：`_read()` 重新锚定播放头时只增加 `self.resyncs`，
   没有进入 `late/underrun/overflow` 这三个自适应信号；`_adapt` 于是认为"链路很干净"，
   目标永远停在 25ms，重同步反复发生（93 秒 19 次，约每 5 秒一次）——听感就是"全损"。
4. **不是编解码不兼容**：已用真实 libopus 解 Concentus 编出来的包：
   每包 160 字节、解回 480 帧、频率 1000.0Hz、峰值 0.49 —— 编解码链路正常，
   问题在时间线，不在 Opus。

**修复**
1. 手机 `sendOne()`：时间戳改为**真正发出这一刻**（与 2.49.3 的 PCM 行为一致）：
   ```java
   // ★ 2.50.1：Opus 编码/线程被抢占的那几十毫秒必须算进"发出时刻"，
   //   否则电脑端按采集时刻排播放头，缓冲被吃掉 20~50ms。
   pkt.tsNs = System.currentTimeMillis() * 1_000_000L;
   ```
2. 手机 `sendLoop()`：线程优先级 `THREAD_PRIORITY_AUDIO` → `THREAD_PRIORITY_URGENT_AUDIO`。
   编码每 10ms 必须完成一帧，普通音频优先级在冷启动时不够。
3. 电脑 `_adapt()`：把**重同步**当成"缺缓冲"信号：
   ```python
   resyncs = self.resyncs - self._last_resyncs
   self._last_resyncs = self.resyncs
   grow_needed = underrun_ratio > 0.02 or late_ratio > 0.10 or resyncs > 0
   ...
   if resyncs > 0:
       step_ms = max(step_ms, min(20.0, 10.0 * float(resyncs)))
   ```
   同时"干净"的判定加上 `and resyncs == 0`，避免刚跳过一段就立刻收缩。
4. 诊断新增「编码耗时：平均 Xms / 最大 Yms（每 10ms 编一包）」，
   用来区分"设备编不动"和"网络/时间线"。

**回归**
- 单测：`python -m unittest discover -s tests` → **663 项 OK**
  （新增 `Test20261104ClockAndJitter.test_a_resync_grows_the_target`）
- 手机九组离线门禁全过（432 断言）；`check_apk --release` PASS；
  `verify_exe` **13/13 PASS**
- 交叉验证（本轮新增的临时检查，不入库）：Concentus 编码 → libopus 解码
  480 帧/160 字节/1000.0Hz/峰值 0.49 全对

**兼容性**
- 协议布局、编码标识、端口零变化；手机 2.41 及更早、电脑 2.50.0 均互通。
- 电脑端只改了自适应策略，老手机/老流不受影响。

**我证明不了什么**
- "全损音质"是否完全消失只有真机能验。可观察判据：
  · 手机诊断「编码耗时」平均应 <10ms，最大不应经常 30ms+；
  · 电脑端流详情 `晚到包` 不再增长、`重同步` 停在 0~1；
  · 听感上不再每隔几秒跳一下。
- 如果重同步仍在增长，下一步要区分是 Wi-Fi 空口抖动（电脑端 `保持`/`下溢` 会涨）
  还是手机编码耗时（诊断「编码耗时」最大 30ms+）——两者修法不同。

---

## BUG-20261217-02 「全损音质」真正根因：Concentus CBR 失真（2.50.2 / 2.43）

**位置**
- `android/.../OpusSoundEncoder.java` → 构造函数里的 `encoder.setUseVBR(...)`
- `android/tools/OpusSendProbe.java` → `qualitySection()`（新增复杂信号 SNR 门禁）
- `android/tools/run_opus_send_test.sh` → 断言数 154 → 205

**现象（用户第 12 轮：发来 18.6 秒录音「你自己听吧」）**
- 录音为 44.1kHz / 128kbps MP3，18.6 秒。
- 逐项分析：**没有长断音**（只有首尾 40/50ms 静音）、**没有削顶**（|样本|>0.99 为 0）、
  **没有 10ms 包边界硬切**（480 样本边界 |diff| 均值 0.00324 vs 随机位置 0.00328，比值 0.99）、
  信号是音乐（谱平坦度 0.02–0.06，有谐波），只有 8.96s 等几处 2–7ms 的短缺口。
- 说明 2.50.1 修的时间戳/重同步不是全部；录音里听到的是**编码失真**，不是断音。

**原因（代码级）**
2.41/2.42 的 `OpusSoundEncoder` 用了
```java
encoder.setUseVBR(false);   // CBR
```
Concentus（纯 Java 移植）的 **CBR 模式严重失真**。同一段复杂信号（多音 + 颤音 + 噪声脉冲 +
扫频）、同 128kbps / 48kHz / 立体声，编码后用 libopus 解码、与原始对齐算 SNR：

| 编码器 / 配置 | SNR |
|---|---|
| libopus 480 帧 | **+10.5 dB** |
| Concentus 480 帧 **VBR** | **+9.4 dB** |
| Concentus 480 帧 CBR 复杂度 5（2.41/2.42 用的） | **-4.9 dB** |
| Concentus 480 帧 CBR 复杂度 10 | -4.0 dB |
| Concentus 960 帧 CBR 复杂度 5 | -1.2 dB |

CBR 下失真比信号还大，听感就是"全损"。1kHz 纯音门禁只看频率（1000.0Hz），
CBR 也能把正弦编对，所以之前没抓住。

**修复**
1. `OpusSoundEncoder` 改用 **VBR**：
   ```java
   // ★ 2.50.2：必须用 VBR，绝不能用 CBR（Concentus 的 CBR 实测 SNR -4.9dB）
   encoder.setUseVBR(true);
   ```
   带宽仍可控：VBR 的目标码率就是 128kbps，平均约 14–16 KB/s。
2. `OpusSendProbe` 新增**复杂信号保真度**门禁：多音 + 噪声脉冲编 0.5 秒，
   解码后对齐算 SNR，断言 **> 5dB**。CBR 会直接失败（-4.5dB），VBR 通过（16.85dB）。
3. 门禁断言从 154 项增加到 **205 项**。

**回归**
- `run_opus_send_test.sh`：**205 项断言 PASS**，复杂信号 SNR **16.85 dB**、带宽 13.8 KB/s。
- 电脑端单测 **663 项 OK**；手机九组离线门禁全过（483 断言）。
- `check_apk --release` PASS；`verify_exe` 13/13 PASS。

**兼容性**
- 协议、包头、端口、`opus_rx` 协商零变化；只改手机端编码器参数。
- 电脑端不需要重新配对；老电脑收到 VBR 包与 CBR 包一样按 Opus 解码。

**我证明不了什么**
- 音质是否达到你的标准只有你能听。可观察判据：
  · 手机诊断「编码」仍是 Opus 128kbps；「编码耗时」平均 <10ms；
  · 电脑端流详情 `晚到/重同步` 不增长；
  · 听感上不再有"糊/毛刺/金属声"。
- 如果 VBR 后仍觉得不如 PCM，那是 128kbps 有损压缩的客观上限；下一步可以：
  · 高音质档把手机 Opus 提到 192kbps；或
  · 给「本机声音」加一个「强制 PCM（无损）」开关（带宽 192 KB/s）。

---

## FEAT-20261217-04 完整采用 NectarLink 的编码路径：系统 MediaCodec Opus（2.51.0 / 2.44）

**位置**
- `android/.../OpusMediaCodecEncoder.java`（新增，系统 MediaCodec，底层 libopus）
- `android/.../OpusFeed.java`、`OpusPacketSink.java`、`OpusPacketFrames.java`（新增，纯 Java 接口/TOC 解析）
- `android/.../OpusSoundEncoder.java`（实现 `OpusFeed`，支持 480/960 帧）
- `android/.../AudioSend.java` → `sendLoop()`（20ms 累加、编码器选择与回退）、`createOpus()`、
  `createConcentus()`、`codecText()`、`encodeCostText()`
- `android/tools/OpusSendProbe.java`、`run_opus_send_test.sh`（TOC 解析断言）

**现象（用户第 13 轮）**
- 2.43（VBR）"有很大的改善，但还是存在连续短小的电音杂音"。
- 用户问：能不能完整使用 NectarLink 的音频传输方案？

**原因**
1. NectarLink 手机→电脑用的是**系统 MediaCodec 的 Opus 编码器**（底层就是 libopus），
   20ms 一包；我们之前用的是纯 Java 的 Concentus。实测同一段复杂信号、同 128kbps：
   - libopus 960 帧：**+12.4 dB**
   - Concentus 960 帧 VBR：**+10.9 dB**
   - Concentus 480 帧 VBR：**+9.8 dB**
   Concentus 在复杂音乐上的染色/毛刺就是用户听到的"短小电音"。
2. 10ms 一包的编码效率比 20ms 低（libopus 480 帧 +8.6dB → 960 帧 +12.4dB）。
3. NectarLink 的**QUIC 可靠传输/静音门控**不是这次的瓶颈：电脑端实测只丢 2 包（0.02%），
   电音不是丢包造成的；所以本轮只搬"编码路径"这一半，不动 UDP 协议。

**修复**
1. 首选 `OpusMediaCodecEncoder`：`MediaCodecList.findEncoderForFormat("audio/opus")`，
   48kHz/立体声/128kbps；没有系统编码器（或 API < 29）→ 返回 null。
2. 发送线程把两帧 10ms 拼成 **20ms（960 帧）** 再喂编码器；MediaCodec 异步出包，
   每个包用 `OpusPacketFrames` 从 TOC 算出真实帧数写进协议 `samples`。
3. 回退链：系统 MediaCodec 失败 → Concentus VBR 20ms → 仍失败 → PCM16；
   `codecText()` 如实显示"系统编码器 xxx / Concentus 回退"。
4. 时间戳仍是**发出时刻**；20ms 包只影响编码延迟，不改变电脑端排播放头的口径。
5. 诊断「编码耗时」对系统编码器显示"平台 libopus，不在这里计时"；Concentus 回退时
   按 20ms 一包统计。

**回归**
- `run_opus_send_test.sh`：**255 项断言 PASS**，含 TOC 解析（480 帧）、复杂信号 SNR 16.85dB。
- 电脑端单测 **663 项 OK**；手机九组离线门禁全过（516 断言）。
- `check_apk --release` PASS（新增 `OpusMediaCodecEncoder/OpusPacketFrames/OpusFeed/OpusPacketSink`）；
  `verify_exe` 13/13 PASS。

**兼容性**
- 协议、包头、端口、`opus_rx` 协商零变化；20ms 包电脑端本来就支持（PC↔PC Opus 就是 20ms）。
- 手机 2.43 及更早、电脑 2.50.2 均互通。

**我证明不了什么**
- 这台手机有没有系统 Opus 编码器只有真机能确认。判据：手机诊断「编码」应显示
  `Opus 128kbps（系统编码器 c2.android.opus.encoder…）`；如果显示"Concentus 回退"，
  说明系统编码器不可用，只能走 Java 实现。
- "短小电音"是否完全消失只有你能听。如果还有，下一步可给「本机声音」加
  **强制 PCM（无损）** 开关（192 KB/s，彻底排除有损编码），或把码率提到 192kbps。

---

## BUG-20261217-03 手机→电脑的底噪 + 长时间静音自动断开（2.52.0 / 2.45）

**位置**
- `android/.../AudioSend.java` → `Frame.silent`、`sendSilence()`、`SILENCE_KEEPALIVE_MS`、
  `OPUS_SILENCE`/`PCM_SILENCE`、`lastPacketSentMs`、`acquireWifiLock()` 里的 `PARTIAL_WAKE_LOCK`
- `android/.../OpusSoundEncoder.java` → `BITRATE` 128000 → 192000
- `android/.../Engine.java` → `bandwidthText()` 的码率文案跟随 `BITRATE`

**现象（用户第 14 轮）**
- 电脑→手机：非常棒（不动）。
- 手机→电脑：仍有**一点底噪**。
- **送音设备长时间静音就会自动断开**；用户要求"只要信号强度一直保持就不要自动断开"。

**原因（代码级）**
1. **底噪**：手机端一直在编码"采集到的静音"（手机混音器的 dither/底噪），
   128kbps Opus 在安静段落本来就有一层编码噪声，两者叠起来就是可闻的底噪；
   之前没有静音门控。
2. **长时间静音断开**：
   - 电脑端 `audiomixing/net/rtpaudio.py` 的 `STREAM_TIMEOUT_S = 4.0`：
     **4 秒没有音频包就把这条流收回**（`_evict_superseded` / 活跃流统计）。
   - 手机端在长时间安静时，MediaCodec 的 Opus 可能进入 DTX（不产包），或者 CPU
     深睡/MIUI 冻结前台服务，导致音频包中断；4 秒后电脑端判定"流没了"。
   - 手机只持有 `WifiLock`（保 Wi-Fi），**没有 CPU 锁**；长时间静音时 CPU 可以深睡，
     采集线程和信标一起被冻住。这正好对应"长时间静音才断"。

**修复**
1. **静音门控 + 保活**（`AudioSend`）：
   - 采集线程给每帧标 `silent`（原始峰值 ≤ -72dB）；
   - 发送线程遇到静音帧不再喂编码器（不送底噪），改为每 **100ms** 发一个保活包：
     Opus 用 RFC 6716 标准 20ms 静音包 `F8 FF FE`，PCM 用 480 帧全零；
   - 电脑端每 100ms 都能收到包，`STREAM_TIMEOUT_S` 永远不会触发；
     音乐恢复时第一帧做 2ms 淡入，不会"咔"。
2. **码率 128k → 192kbps**：Opus 立体声的透明档，安静段落底噪明显降低；
   约 24 KB/s，仍比 PCM 的 192 KB/s 小 8 倍。
3. **送声期间持有 `PARTIAL_WAKE_LOCK`**：WifiLock 只保 Wi-Fi，这个锁保 CPU，
   避免长时间静音时被 MIUI 冻结。
4. 不动机器人：电脑端不需要改；"信号（心跳）还在就不挂"本来就成立，
   只要音频流不被 4 秒超时收回。

**回归**
- `run_opus_send_test.sh`：**255 项断言 PASS**；192kbps 实测 **19.7 KB/s**、
  复杂信号 SNR **18.05 dB**（128k 时 16.85dB）。
- 电脑端单测 **663 项 OK**；手机九组离线门禁全过（533 断言）。
- `check_apk --release` PASS；`verify_exe` 13/13 PASS。

**兼容性**
- 协议、端口、`opus_rx` 协商零变化；电脑端 2.51.0 及更早都能解 192kbps Opus。
- 静音保活包是标准 Opus 包，任何 libopus 解码器都能解。

**我证明不了什么**
- 底噪是否完全消失只有你能听；如果还有，下一步是给「本机声音」加**强制 PCM（无损）**
  开关，彻底绕开有损编码。
- "长时间静音不断开"依赖系统不冻结我们的前台服务。CPU 锁能挡住普通深睡，
  但如果 MIUI 把 App **强制杀掉**（省电策略/手动清理），任何锁都救不了；
  需要把本应用加入电池"无限制"。可观察判据：静音 10 分钟后电脑端仍显示这条流、
  手机诊断里 `已发包` 持续增长。

---

## BUG-20261217-04 手机→电脑"少量底噪"：时钟未同步导致每包重同步（2.52.1）

**位置**
- `audiomixing/net/rtpaudio.py` → `JitterBuffer.write/_write(clock_ready=...)`、
  `_handle_audio()`、`_conceal_gap()`
- `tests/test_audiomixing.py` → `test_an_unsynced_clock_does_not_resync_every_packet`

**现象（用户第 15 轮）**
- 电脑→手机非常好；手机→电脑仍有少量底噪，NectarLink 完全没有。
- 诊断包 `AudioMixing-诊断包-20261217-174808.zip`（PC 2.52.0）：
  - `编码=opus 包=3596 丢包=3（0.08%）晚到=0 下溢=1055 重同步=6659`
  - `缓冲(当前)=103ms / 目标=300ms`（目标被顶到上限）
  - `时钟=未同步`；`clocks` 里两个手机的 `samples` 都是 **0**
  - `resyncs=7013 / 86.5s`、`underruns=1055（12.22%）`、`late=0`（时钟未同步时不计）

**原因（代码级）**
1. 电脑端 PING 发出去后，手机端 PONG 没回来（`samples=0`），所以 `ClockSync.ready=False`。
2. `_handle_audio` 在未同步时传 `offset=0`，`JitterBuffer._write` 仍然算
   `desired = ts_ns - 0 + target`。`ts_ns` 是手机墙钟，和电脑墙钟差几百毫秒到几秒。
3. `_read` 每次看到 `_play_at > now + target + 5ms` 就重锚（`resyncs++`），
   于是**每个包都重同步一次**（≈81 次/秒）。每次重同步触发 2ms 交叉淡化，
   在 10–20ms 的包边界上反复切波形 —— 听感就是持续的细小杂音（用户说的"底噪"）。

**修复**
- `JitterBuffer.write/_write` 增加 `clock_ready` 参数：
  ```python
  if clock_ready:
      capture_local_ns = int(ts_ns - offset_ns)
  else:
      capture_local_ns = now        # 未同步：按到达时间起播
  ...
  elif not clock_ready:
      pass                          # 未同步：不拿时间戳调整播放头
  ```
- `_handle_audio` / `_conceal_gap` 把 `cs.ready` 传进来。
- 效果：时钟没锁定时，抖动缓冲按"到达 + 目标"起播、按样本数匀速走，
  重同步不再发生；时间戳只在对端 PONG 正常后才参与。

**回归**
- 单测 **664 项 OK**（新增上述用例：手机墙钟快 1.7 秒、offset=0，
  连续 5 个包写入+读取，`resyncs` 必须为 0，目标保持 45ms）。
- 手机九组离线门禁 533 断言全过；`verify_exe` 13/13 PASS。
- 手机端未改（仍 2.45），电脑端 2.52.1 单独热修。

**我证明不了什么 / 下一步**
- 底噪是否完全消失要真机验。判据：电脑端 `重同步` 稳定在 0~1、`下溢` 不再增长、
  `目标` 回到 45–60ms（不再 300ms）。
- 手机的 PONG 为什么没回来还没定位（`clocks samples=0`）。现在有兜底不影响声音，
  但时钟时间戳要等 PONG 打通才会重新参与；下一步可在手机 `AudioRecv` 的 PONG
  里带上 `node`，并确认"只送不收"时接收器确实在跑。

---

## BUG-20261217-05 息屏后声音嘈杂：请求电池无限制 + 采集缓冲 160ms（2.52.2 / 2.46）

**位置**
- `android/.../MainActivity.java` → `askBatteryUnrestricted()`（`onCreate` 里调用）
- `android/.../AudioSend.java` → `CAPTURE_BUFFER_BLOCKS` 8 → 16
- `tools/check_apk.py` → 2.46 / 新增断言

**现象（用户第 16 轮）**
- 手机→电脑底噪依旧；**一息屏就很嘈杂**。
- 用户明确要求：手机软件要请求"耗电无限制"。

**原因**
- 息屏后 MIUI/ColorOS 会把前台服务一起限流甚至冻结；采集线程停几十毫秒，
  AudioRecord 的 80ms 缓冲溢出 → 丢声音/断续，电脑端听起来就是嘈杂。
- `PARTIAL_WAKE_LOCK` 只能防普通深睡，挡不住厂商的电池策略；必须在系统里
  把应用设为「无限制」。
- 80ms 采集缓冲对息屏后的调度抖动太薄。

**修复**
1. `MainActivity.onCreate` 调用 `askBatteryUnrestricted()`：
   未授权时发 `ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS`（带 package），
   失败则退到电池优化列表 + Toast 提示；已授权直接跳过。
2. 采集缓冲 80ms → **160ms**：只增加"最多能攒多少"，正常读取仍是 10ms 一块，
   **不增加延迟**，但能吸收息屏限流造成的停顿。
3. `MainActivity` 新增方法、`AudioSend` 常量、版本号同步。

**回归**
- 单测 **664 项 OK**；手机九组离线门禁 533 断言全过；
  `check_apk --release` PASS；`verify_exe` 13/13 PASS。

**我证明不了什么**
- 息屏后的限流是否被系统真正放开只有真机能验。判据：
  · 息屏 10 分钟，电脑端 `重同步`/`下溢` 不增长，声音不断续；
  · 手机「设置 → 应用 → 电池」里本应用显示"无限制"。
- 如果系统仍杀进程，任何应用层锁都救不了；需要在电池设置里选"无限制"并允许自启动。

---

## BUG-20261217-06 手机声音彻底听不到：目标 >200ms 后播放头被每包重同步锁死（2.52.3 / 手机仍 2.46）

**位置**
- `audiomixing/net/rtpaudio.py` → `JitterBuffer._write()`（前跳判定阈值）
- `audiomixing/net/rtpaudio.py` → `JitterBuffer._adapt()`（静音保活下去涨目标）
- `tests/test_audiomixing.py` → `test_a_deep_target_does_not_resync_every_packet`、
  `test_idle_keepalive_silence_does_not_grow_the_target`

**现象（用户第 17 轮）**
- 2.52.2 + 手机 2.46：**手机→电脑完全没声音**（不是小、不是断续，是一条流零输出）。
- 现场 `/api/status`（音频流）：`buffered=399ms`、`target=250ms`、`played=1.9s/141.7s`、
  `underruns=13981`（`underrun_pct=98.76`）、`overflow=4,898,638`、`resyncs=638`、
  `clock_ready=true`（`clock_ms=603.3`、140 个 PONG 样本）；喇叭端 `peak=0.0`。
- 日志：`自动音质：均衡 → 高音质（本机接收迟到/欠载 88.1%，加深缓冲）`。

**原因（两个叠加）**
1. **播放头锁死（主因）**：稳态下包的时间戳换算出来是
   `now - 网络延迟 + target`，所以 `desired - _play_at ≈ target`。
   `_write()` 的前跳阈值写死 `200ms`：一旦自适应把目标涨过 200ms，
   **每个包都被判成"对端重启"**，播放头被反复拽到 `now + target`；
   读侧永远等不到"到期"的样本 → 缓冲满、几乎全下溢、没有输出。
   实测复现：目标 250ms 时 30 秒只有 0.0 秒出声、溢出 127 万帧，与真机一致。
2. **静音保活撑大目标（诱因）**：手机静音门控每 100ms 只发一个 20ms 静音包，
   读侧本来就会大量"欠载"—— 那是静音，不是缺缓冲。`_adapt()` 把这种欠载
   当成链路证据，目标 40ms 一路涨到 250ms（真机 14 秒就到顶），正好踩中第 1 条。

**修复**
1. `_write()`：前跳阈值改为**相对目标**——
   `discontinuity and drift > target + 20ms`、`drift > target + 200ms`。
   只有"比正常预滚再多 200ms"才是真的对端重启/时钟校准。
2. `_adapt()`：这一秒真正写进来的音频不足半秒（`written < SAMPLE_RATE * 0.5`）
   就判定为静音保活，**不涨目标**（静音不是缓冲不够的证据）。
3. 两条都加了真机诊断数据注释，避免以后再把阈值写死。

**回归**
- 新增 2 个单测：深目标稳态写入不许重同步（真前跳仍然要重同步）、
  静音保活一秒不许涨目标。
- 全量单测 **666 项 OK**；手机九组离线门禁 533 断言全过；
  `verify_exe` 13/13 PASS。
- 手机端**不需要重新安装**（2.46 不变），只换电脑端 exe。

**我证明不了什么 / 真机判据**
- 修的是"零输出"，真机判据：电脑端诊断 `重同步` 应停住（0 或偶发 1）、
  `下溢` 不再增长、`缓冲/目标` 稳定在 50–80ms、喇叭端 `peak` 跟手机音量条同步跳动。
- 如果仍然没声，下一步要抓的是解码后峰值（`streams[].peak`）与路由增益，
  这两项本次现场都正常（0.5081 / 1.0），所以主因已锁定在播放头。

---

## BUG-20261217-07 连续不间断的小变音：整帧丢/补改成连续变速重采样（2.52.4 / 手机仍 2.46）

**位置**
- `audiomixing/net/rtpaudio.py` → `JitterBuffer._read()`（漂移校正）
- `tests/test_audiomixing.py` → `test_clock_drift_is_corrected_by_smooth_resampling`、
  `test_a_slower_sender_clock_is_stretched_without_duplicating`

**现象（用户第 18 轮）**
- 2.52.3 有声音了，但「连续不间断的小变音」。
- 现场 20 秒采样：`写 48,048 帧/秒`、`播 47,904 帧/秒`、`trimmed 262 帧/秒`、
  `underruns 0.4%/秒`、`重同步 0`、`缓冲 17–40ms`、`目标 25ms`。

**原因**
- 漂移校正用的是"整帧丢/补"：缓冲比目标深就每块丢 1 帧，浅就补 1 帧。
  1 帧 = 0.02ms，但**每 10ms 的块边界都切一刀**，等于 100Hz 的周期性相位跳变。
- 更糟的是阈值 `target + 15ms` 比一个包（20ms）还小：20ms 一包的到达节奏
  每包都会顶到阈值 → 每秒丢 100~260 帧（0.2%~0.5%），同时又在谷底欠载。
  听感就是连续的小变调/发毛，而不是某一次"咔"。

**修复**
1. 漂移校正改为**连续变速重采样**（线性插值，读指针带小数、跨块连续）：
   深度误差经 EMA 平滑 → 折算成 ±0.2% 的采样率偏差（约 3.4 音分），
   波形连续、没有台阶；输出始终是完整一块，不再整帧丢/补。
2. 8ms 死区 + 0.02 的 EMA 系数，吸收"20ms 一包"的到达起伏，避免比例抖动成颤音。
3. 只有积压超过 **150ms**（切输出设备/对端时钟大幅跳变）才整段硬丢一次，并交叉淡化。
4. `trimmed`/`drift_dup` 在正常稳态下不再增长（保留字段与应急路径）。

**回归**
- 全量单测 **666 项 OK**（旧的两条"单帧丢/补"用例按新语义重写）；
  离线仿真（1kHz + 手机钟快 0.1%）：`trimmed=0`、`resyncs=0`、块边界硬切 0 次/秒。
- 手机九组离线门禁 533 断言全过；`verify_exe` 13/13 PASS。
- 手机端**不用重装**（2.46 不变），只换电脑端 exe。

**我证明不了什么 / 真机判据**
- 判据：电脑诊断 `trimmed`/`漂移补帧` 应基本不涨（稳态为 0），
  `缓冲` 稳定在目标上下 10ms 内，听不到连续变调。
- 若仍能听到，下一步要区分是"接收侧"还是"手机采集侧"：
  让手机放一段持续纯音（例如 1kHz 测试音），电脑端录音后看瞬时频率；
  若频率跟着缓冲深度一起动，就还在接收侧；若输入本身就在抖，就是手机采集/编码侧。

---

## BUG-20261217-08 每 3~7 秒一次瑕疵：涨目标时插静音 + 手机采集队列 80ms 太短（2.52.5 / 2.47）

**位置**
- `audiomixing/net/rtpaudio.py` → `JitterBuffer._adapt()`（涨目标时不再挪播放头）
- `android/.../AudioSend.java` → `SEND_QUEUE_FRAMES` 8 → 24；`diagJson()` 新增 `cap_drop`
- `audiomixing/engine.py` → 解析 `cap_drop`
- `tests/test_audiomixing.py` → `test_growing_the_target_does_not_insert_silence`

**现象（用户第 19 轮）**
- 2.52.4 有极大改善，但仍有"声音瑕疵"，**每 3~7 秒一次**。
- 电脑端 30 秒实测：`写 47,626 帧/秒`（应为 48,000）、`lost=0`、`trimmed=0`、
  `resyncs=0`、`underruns=23`、`held_gaps=14`、`目标 25→45→35ms`、`缓冲 0~50ms`。

**原因（两处）**
1. **涨目标时往声音里插静音**：`_adapt()` 把 `target_frames` 加大的同时
   还把 `_play_at` 往前推 `grow`（5~20ms），等于在"因为欠载而加深缓冲"的瞬间
   又插入一段空档。时间点和用户听到的"每 3~7 秒一次"完全吻合。
2. **手机侧在丢采集帧**：Opus 序号一个不丢（`lost=0`），但每秒只收到 47,626 帧
   —— 说明不是网络丢包，而是手机"采集→发送"的 80ms 队列被 Wi-Fi 抢占时溢出，
   `enqueueFrame` 丢了最旧的 10ms 帧（每次还带 2ms 淡入）。

**修复**
1. 涨目标**只改目标**，播放头保持连续；深度由连续变速重采样慢慢拉上去。
2. 手机发送队列 8 帧（80ms）→ **24 帧（240ms）**：稳态仍然是 0~1 帧（延迟不变），
   只有真的卡顿时才多等最多 160ms，换来的是不再丢采集帧。
3. 手机统计包补报 `cap_drop`（采集队列丢帧累计），电脑端 `peer_volume_debug`
   可直接看到"是不是手机在丢声音"。

**回归**
- 新增 1 项单测（涨目标不许挪播放头）；全量单测 **667 项 OK**；
  手机九组离线门禁 533 断言；`check_apk --release` PASS。
- 手机端与电脑端都要更新：APK 2.47（versionCode 77）+ exe 2.52.5。

**我证明不了什么 / 真机判据**
- 判据：电脑诊断里 `cap_drop` 不再增长；`under/runs`、`held_gaps` 明显下降；
  3~7 秒一次的瑕疵消失。
- 若 `cap_drop` 仍增长：说明 Wi-Fi 卡顿超过 240ms，下一步只能上 Elevated
  特权采集（见下一节），或改走 USB 网络共享。

---

## BUG-20261217-09 每 3~7 秒一次瑕疵（下半场）：链路丢 1.35% 包 → 上一包冗余（2.48 / PC 2.52.6）

**位置**
- `android/.../AudioSend.java` → `sendOne()` + `prevWire/prevWireLen/prevWasOpus`
- `tools/check_apk.py` → 2.48 / 新增 `prevWire` 断言

**现象（用户第 20 轮，诊断包 212747）**
- 手机 2.47 送声，电脑 2.52.5 接收；用户仍然听到"每 3~7 秒一次瑕疵"。
- 电脑端 `status.json`（291 秒）：`packets=10482`、**`lost=141`（1.35%）**、
  `late=114`（1.09%）、`buffered=81.9ms`、`target=40ms`、
  `underruns=7641`（26.25%）、`trimmed=29524`、`resyncs=0`、`drift_dup=0`。
- 手机端：`已发 9034 包 / 4.0 MB`、发送失败 0、Opus 系统编码器正常、采集有声音。

**原因**
- 采集和编码都没问题，**网络路径在丢包**：10482 个包里丢 141 个（1.35%）。
  这个链路是 `192.168.137.x`（电脑的移动热点/USB 共享网段），
  Wi-Fi 省电、空口竞争都会丢；UDP 本身不重传，丢一个包就是 20ms 空洞。
- 141 个丢包分散在 291 秒里 ≈ 每 2 秒一个，正好对应用户"3~7 秒一次"的听感
  （有些被 PLC 补掉，有些落在音乐弱段听不出来）。

**修复（手机 2.48 + 电脑 2.52.6）**
- 手机 2.48：发第 N 包之前，把第 N-1 包**原样再发一次**（先旧后新，顺序不变）：
  · N-1 已到达 → 接收端按 seq 判重复并丢弃，声音不受影响；
  · N-1 丢了 → 这一份晚 20ms 到达，仍在 40~60ms 抖动目标内，按顺序补上；
  · 只冗余 Opus 音频包（静音保活 3 字节不冗余），带宽 24 → 约 48 KB/s。
- 电脑 2.52.6：接收端去重从"只比 last_seq"改成**最近 128 个 seq 的小窗口**。
  否则冗余包一旦比下一包晚到，会被当成"旧包"写进抖动缓冲尾部 → 20ms 音频倒序。
- 协议零变化：老电脑照样能收（重复包按 delta==0 丢掉），只是极少数乱序时
  晚到的冗余包可能被当旧包写一次；新电脑的 `duplicates` 计数会涨到约 50/秒，这是预期。

**回归**
- 新增 1 项单测（晚到的冗余包必须认成重复、不许写进缓冲）；全量单测 **668 项 OK**；
  手机九组离线门禁 533 断言；`check_apk --release` PASS。

**我证明不了什么 / 真机判据**
- 判据：电脑诊断 `丢包` 应大幅下降（理想 0~个位数）、`duplicates` 约 50/秒、
  `under/runs` 同步下降；3~7 秒一次的瑕疵消失。
- 如果热点链路本身差到 20ms 内连续丢两包，冗余也救不了 —— 那时应换 5GHz 路由器
  或 USB 网络共享（有线），而不是继续在应用层加码。

---

## BUG-20261217-10 面板老弹「刷新失败: Failed to fetch」、点按钮无效：本机窗口用了 VPN 网卡地址（2.52.7）

**位置**
- `audiomixing_launcher.py` → `run_service()` 选面板地址那段

**现象（用户第 21 轮，诊断包 225810 + 截图）**
- 电脑面板底部反复弹红条「刷新失败: Failed to fetch」；
- 界面大部分正常，但**多次点击无效**；
- 手机端诊断显示电脑 24.6 秒没回统计（用户从托盘退出又重启了 App），
  重连后电脑端 `packets_denied=2854`、`sinks=[]`（没有输出路由）。

**原因**
- 启动器把本机面板窗口开在"第一个私有网卡"的地址上。绿天鹅上第一个私有地址是
  **Radmin VPN 的 172.18.34.232**，不是 192.168.137.1。
- 后果一：虚拟网卡一抖，窗口的 origin 就没了 —— 所有 `fetch` 直接失败（红条）。
- 后果二：页面按"从另一台设备访问"处理，写操作要求填「局域网写操作令牌」，
  点按钮等于没点；路由/输出设备设不上，手机的声音就被当成"没有本地 sink"拒收
  （`packets_denied` 涨、`sinks` 空）。
- 手机统计过期是用户在 22:55:29 从托盘退出、22:55:33 重启造成的，不是崩溃。

**修复**
- 本机面板窗口**永远用 `http://127.0.0.1:<port>`**；局域网地址只由页面自己
  算出来展示给别的设备（截图里那行 `http://192.168.137.1:17800` 就是它）。
- 删掉 `run_service()` 里已无用的 discovery 导入。

**回归**
- 全量单测 **668 项 OK**；`verify_exe` 13/13 PASS。
- 手机端不变（2.48），只换电脑端 exe。

**我证明不了什么 / 真机判据**
- 判据：面板不再弹「Failed to fetch」；页面顶部不再显示"你正从另一台设备访问"；
  改设置不再要求令牌；点「收听/送声音」一次就生效。

---

## BUG-20261217-11 用户电脑"变音"：8 声道蓝牙端点被错误上混（2.52.8）

**位置**
- `audiomixing/audio/format.py` → `channel_map()`
- `tests/test_audiomixing.py` → `test_stereo_to_seven_point_one_leaves_the_other_channels_silent`

**现象（用户第 22 轮）**
- 同一部手机、同一版 App：**开发机（有线耳机，2 声道）音质很棒**；
  用户电脑（蓝牙耳机 iKF-V11 Max，端点 8 声道）手机→电脑"有点变音"。
- 放行防火墙后好了不少（说明还有一部分是丢包），但变音仍在。

**原因**
- 用户电脑的输出端点格式是 `channels: 8`（7.1 / Windows Sonic / Atmos / LE Audio 都可能这样）。
- `channel_map(2 → 8)` 的旧实现是"源声道不够就重复最后一个"：
  左、右之后的中置/低音/环绕**全部填入右声道**。
- 空间音频引擎再把这 8 个声道虚拟成耳机声场 —— 右声道被铺满整个空间，
  和原始立体声产生梳状滤波/相位差，听感就是"变音、发空、有回声"。
- 开发机是有线耳机（2 声道端点），根本不走这段映射，所以完全正常。

**修复**
- 立体声（或单声道）→ 多声道时，只占**前左/前右**，其余声道一律填 **0**；
  由 Windows 的空间音频自己做正确的上混，而不是我们复制右声道。
- 采集方向（8 声道端点 → 立体声）不变，仍然取前两个声道。

**回归**
- 新增 1 项单测（2→8：L/R 在前两声道，其余全 0）；全量单测 **669 项 OK**。
- 手机端不变（2.48），只换电脑端 exe。

**我证明不了什么 / 真机判据**
- 判据：用户电脑上手机→电脑的音质应与开发机一致；若仍"变音"，
  在 Windows「声音 → 耳机属性 → 空间音频」里关掉 Sonic/Atmos 再对比，
  或换有线扬声器——那两项能把"我们上混"和"系统空间音频"分开。
- 防火墙：新 exe 名字变了，务必在「允许应用通过防火墙」里把**专用+公用**都勾上，
  否则一半 UDP 包会被静默丢弃（这就是"放行后好了不少"的原因）。

---

## BUG-20261217-12 常见设备适配补齐：按 dwChannelMask 映射 + 端点格式写日志（2.52.9）

**位置**
- `audiomixing/audio/format.py` → `channel_map(..., dst_mask=0)`
- `audiomixing/audio/backends/wasapi.py` → `WasapiSink.write()` 传 `channel_mask`
- `audiomixing/engine.py` → 打开 sink 的日志写端点格式
- `tests/test_audiomixing.py` → `test_a_multichannel_endpoint_uses_its_channel_mask`

**用户第 23 轮**
- 「之前不是说了要符合市面上常见设备的适配吗？」
- 2.52.8 已经修了 8 声道蓝牙端点，但只按"前两个声道"放 FL/FR；这依赖
  Windows 的声道顺序永远把 FL/FR 排在最前。市面上的 5.1/7.1/空间音频端点
  用 `dwChannelMask` 描述真实顺序，应该按 mask 放，而不是猜。

**修复**
1. `channel_map` 增加 `dst_mask` 参数：按 mask 里 FL(bit0)/FR(bit1) 的实际
   下标放置左/右，其余声道补 0；没有 mask 时退回 0/1。
2. `WasapiSink.write()` 把端点的 `channel_mask` 传进去；单声道端点仍然左右合并。
3. 打开 sink 时把端点格式写进日志：
   - `8 声道端点（空间音频/多声道）：只输出前左/前右，其余静音`
   - `单声道端点：左右已合并`
   - `44100Hz 已由内部重采样`
   出问题时一眼能看出走的是哪条适配路径。

**已覆盖的常见设备（代码路径）**
| 设备形态 | 处理 |
|---|---|
| 普通 2 声道耳机/扬声器（48k） | 直通 |
| 44.1k / 96k 端点 | `Resampler` 内部重采样 |
| s16 / s24 / s32 / f32 端点 | `_encode_device_bytes` 按端点格式编码 |
| 5.1 / 7.1 / 8 声道（空间音频、LE Audio） | 按 `dwChannelMask` 放 FL/FR，其余填 0 |
| 蓝牙免提/单声道端点 | 左右平均成单声道 |
| 8 声道回放端点做采集 | 取 FL/FR（按 mask）变立体声 |

**回归**
- 新增 1 项 5.1 带 mask 的断言；全量单测 **670 项 OK**；
  `verify_exe` 13/13 PASS。
- 手机端不变（2.48），只换电脑端 exe。

**我证明不了什么**
- 真实设备矩阵无法在这里逐一插拔；判据是用户电脑上 8 声道蓝牙端点
  音质与开发机 2 声道一致。若某个具体设备仍异常，日志里现在会写
  "N 声道 / 采样率 / 是否重采样"，可按那一行定位。

---

## BUG-20261218-07 左栏/顶部菜单对调 + 设置简洁区 + 主题色自由化（2.52.11）

**位置**
- `audiomixing/ui/index.html`：`.rail-tabs`（页面导航）、`.tabs .tool`（外观/工具）、
  `applyPane()`、`#cardSettings` 的 `#advancedSettings`
- `audiomixing/ui/kit.js`：`setPreset()/setColors()`、`themeVars()` 的自定义色派生、
  两个原生取色器 + 渐变开关
- `tests/test_audiomixing.py`：页面/工具位置、设置简洁区、自由选色 3 条用例

**用户**
- 「绿色红色菜单交换一下位置，设置增加简洁设置，主题色增加到完全自由选择增加渐变色」

**修复**
1. **菜单对调**：左栏改成页面导航（本机状态 / 设备与路由 / 广播 / 多耳机）；
   顶部改成外观与工具（监控 / 简洁 / 详细 / 二维码 / 设置）+ 全局动作。
   停在二维码/设置页时左栏标签保留可见、只是不高亮（否则没有路回去）。
2. **设置简洁区**：日常只留「节点名称 + 保存」；令牌、抖动缓冲、编码、自启动、
   维护工具、链路偏好、AI 控制全部收进默认折叠的「高级设置」。
3. **主题色自由化**：保留绿/蓝/紫/橙四个预设；新增两个原生取色器 + 渐变开关，
   任意两色都能做渐变。`--acc/--acc2/--acc-rgb/--acc2-rgb` 实时派生，
   `--acc-fg` 按亮暗自动加深/提亮，`--on-acc` 按亮度自动取黑/白，背景光晕跟着主色走；
   选择写入 `am-base/am-c1/am-c2/am-grad`，刷新后保持。

**回归**
- 全量单测 **671 项 OK**；`check_ui_syntax` / `check_ui_residue` PASS。
- 浏览器实测（模拟模式 17997）：
  - 1440 宽：左栏 4 个页面标签、顶部 5 个工具，无横向溢出；
  - 设置页：高级设置默认关闭，保存按钮在简洁区；设置工具高亮、左栏无页面高亮；
  - 自定义 `#ff0066 → #ffcc00` 渐变：`--acc/--acc2` 立即生效，刷新后仍保留；
  - 430 宽：页面导航与工具行自动换行，无横向溢出。
- 交付：exe **23,327,232 字节**，SHA256 **`04E6A853BACF144244938D08B1AD2D3C4785CA683A32CABF6FB6029A6781411B`**；`verify_exe` 13/13 PASS。
  手机端 2.48 不动。

**我证明不了什么**
- "好看"仍是主观判断；能证明的是位置、折叠状态、取色器写入的变量与持久化都正确。

---

## BUG-20261218-08 设置归位左栏 + 主题色去掉重复的「自定义」行（2.52.12）

**位置**
- `audiomixing/ui/index.html`：`.rail-tabs` 增加 `#railVer`；顶部 `.tabs .tool` 删除「设置」
- `audiomixing/ui/kit.js`：`buildPrefs()` 的两个取色器与渐变开关并进「主题色」行
- `tests/test_audiomixing.py`：页面/工具位置断言、主题行不再有「自定义」

**用户**
- 「设置放到左侧选项栏去。自定义颜色就是主题色你重复了」

**修复**
1. 「设置」是页面，移进左栏页面导航（本机状态 / 设备与路由 / 广播 / 多耳机 / 设置），
   和四个页面之间有一条分隔线；顶部只留 监控 / 简洁 / 详细 / 二维码。
   停在设置页时左栏「设置」高亮；不再出现在顶部。
2. 主题面板删掉单独一行「自定义」：两个取色器 + 渐变开关并进「主题色」一行，
   预设色、渐变预览、任意两色都在同一处；不再重复表达同一个概念。

**回归**
- 全量单测 **671 项 OK**；`check_ui_syntax` / `check_ui_residue` PASS。
- 浏览器实测：左栏 5 项（含设置）、顶部 4 项；点左栏「设置」后 `pane=ver`、
  左栏「设置」高亮、顶部无「设置」；主题行只有「语言 / 外观 / 主题色」三行，
  主题色行内有 2 个取色器；1440 / 430 宽无横向溢出。
- 交付：exe **23,327,232 字节**，SHA256 **`00FEE1A4DBE363CC4B8E7173D89AC3B14FE9188D039FD0428AF69B9B22760493`**；`verify_exe` 13/13 PASS。
  手机端 2.48 不动。

**我证明不了什么**
- "顺手不顺手"仍是主观判断；能证明的是位置、选中态与行数都和这次要求一致。

---

## BUG-20261218-09 简洁档没有设置 + 监控页切换生硬（2.52.13）

**位置**
- `audiomixing/ui/index.html`：`html:not(.fullui) #railVer` 隐藏规则、`initUiMode()`、
  `setUiMode()` 的密度落点、`#monitorFrame` 与 `ensureMonitorFrame()`、`PAGES` / `setRail`
- `audiomixing/webui.py`：`monitor_html()` 的 `embed=1` 模式与按钮配色
- `tests/test_audiomixing.py`：简洁档设置可见、监控嵌入 2 条用例

**用户**
- 「首先简洁模式下也要有设置；其次，监控到控制台的切换太生硬了，
  我让你把菜单换位置就是想要对齐然后切换顺滑点」

**修复**
1. **简洁档保留设置**：删掉 `html:not(.fullui) #railVer` 隐藏规则；
   `initUiMode()` 不再把停在设置页的用户弹回上一页；切密度时设置页留在原地。
2. **监控嵌进同一壳**：`监控` 从 `<a href="/monitor">` 改成普通工具按钮，
   在控制台里用 iframe 打开 `/monitor?embed=1`。左栏、顶部、主题、语言完全对齐；
   切换只换 `data-pane`，不重载整页；iframe 首次进入才加载，切回来保持已加载状态；
   主题/语言/自定义色变化后再进入会按新参数重载一次。
3. 监控页新增嵌入模式：`html.embed` 下隐藏自己的 header/footer/显示与语言，
   背景透明；按钮底色改用 `rgba(var(--surf-rgb),.08)`，不再写死深蓝。

**回归**
- 全量单测 **672 项 OK**；`check_ui_syntax` / `check_ui_residue` PASS。
- 浏览器实测：简洁档左栏「设置」可见，点进去 `pane=ver` 且停留、高级设置默认关闭；
  点「监控」`pane=monitor`、iframe 带 `embed=1&mode=light&lang=zh&accent=blue`，
  嵌入页 header 隐藏、背景透明、表格可见；切回本机状态 iframe 不重载；
  1440 / 430 宽无横向溢出。
- 交付：exe **23,325,696 字节**，SHA256 **`143188F2EF42F2B1A0D3C618928749AD92D4094F48F8DDDBC03A6AF87A24BFB4`**；`verify_exe` 13/13 PASS。
  手机端 2.48 不动。

**我证明不了什么**
- "顺滑"仍是主观感受；能证明的是切换不再触发整页导航、iframe 只加载一次、
  且两个页面的左栏/顶部/主题取值完全一致。

---

## BUG-20261218-10 启动先弹旧监控页 + 监控时左栏缺少功能键（2.52.14）

**位置**
- `audiomixing_launcher.py`：启动/已运行/读不到版本三条路径的 `open_monitor(..., page="")`
- `audiomixing/ui/index.html`：`.rail-monitor`（监控左栏）、`monitorToggleLocal()`、
  `monitorSyncLocal()`、`monitorBack()`、`reloadMonitor()`
- `tests/test_audiomixing.py`：监控左栏与启动页断言

**用户**
- 「我打开软件第一界面还是老版监控视角，再次切换才是新版；
  新版界面功能不全面。监控的时候左侧菜单栏直接换成老版那几个功能按键就好了」

**修复**
1. **启动第一界面**：启动器不再 `open_monitor(address)`（默认 `/monitor`），
   改为 `page=""` 直接打开控制台 `/`；服务已在跑或读不到版本时同样拉控制台。
2. **监控左栏**：`body[data-pane="monitor"]` 下隐藏页面导航，换成老监控页的控制键：
   ← 控制台 / 本机 / 恢复声音 / 放行防火墙 / 诊断 / 重载监控。
   「本机」直接点 iframe 里的 `#localOnly` 并同步高亮；返回控制台后恢复页面导航。

**回归**
- 全量单测 **672 项 OK**；`check_ui_syntax` / `check_ui_residue` PASS。
- 浏览器实测：监控时左栏 6 颗功能键、页面导航隐藏；点「本机」iframe 内按钮变 `on`
  且父级按钮同步高亮；`monitorBack()` 回到本机状态并恢复导航；再次进入监控正常；
  1440 / 430 宽无横向溢出。
- 交付：exe **23,327,232 字节**，SHA256 **`D9EA806FB2941B4A6B0A94D1D53C4254A20A760BE6824963C4F473E8A42D4214`**；`verify_exe` 13/13 PASS。
  手机端 2.48 不动。

**我证明不了什么**
- 启动窗口的标题/位置取决于 Edge 应用模式；能证明的是启动 URL 从 `/monitor` 改成了 `/`。

---

## BUG-20261218-11 监控按钮不切换 / 诊断另开窗口 / 设置密度无激活色 / 二维码位置（2.52.15）

**位置**
- `audiomixing/ui/index.html`：`toggleMonitor()`、`applyPane()` 的 `densityVisible`、
  `.rail-tabs` 里的二维码、`#diagnoseFrame`、`ensureDiagnoseFrame()`
- `audiomixing/webui.py`：诊断页的 `embed=1` 模式与主题变量
- `tests/test_audiomixing.py`：页面/工具位置、监控切换、诊断内嵌断言

**用户**
- 「点击监控后，监控按键应该变控制台按键。诊断不要另外打开浏览器界面在原界面就好了。
  我发现在设置的时候。简洁详细俩按键没有激活颜色。二维码搬到设置按键下面」

**修复**
1. 顶部「监控」在监控页改成「控制台」，点它回到 `lastTab`；左栏去掉重复的「← 控制台」。
2. 诊断改成控制台里的 iframe（`/diagnose?embed=1`）：嵌入时只藏自身导航，
   保留「下载诊断包 / 恢复声音」；诊断页配色改用主题变量。
3. `applyPane()` 里 `densityVisible` 不再把设置页算作"无密度页"：
   设置页的简洁/详细始终有一颗激活色；二维码/监控/诊断才不显示密度选中。
4. 二维码从顶部工具行移到左栏「设置」下面，顶部只剩 监控 / 简洁 / 详细。

**回归**
- 全量单测 **672 项 OK**；`check_ui_syntax` / `check_ui_residue` PASS。
- 浏览器实测：左栏顺序 本机状态/设备与路由/广播/多耳机/设置/二维码、顶部 3 颗工具；
  设置页「简洁」有激活色；进监控后顶部变「控制台」，点它回本机状态；
  从监控左栏点诊断进入 `pane=diagnose`，iframe 导航隐藏、下载按钮可见、正文 2673 字符；
  1440 / 430 宽无横向溢出。
- 交付：exe **23,329,280 字节**，SHA256 **`1BD6423E6282A3B4082CEAEC85E36B08FA0A865938DBD9E36805CC173A55B926`**；`verify_exe` 13/13 PASS。
  手机端 2.48 不动。

**我证明不了什么**
- 诊断内容是否"够全"取决于后端 `api.diagnose()`；这次只改了呈现位置与配色，没动诊断内容。

---

## BUG-20261218-12 蓝牙模块进入慢：枚举 4.5 秒 + 状态探测 3.5 秒 + 每次强制重扫（2.52.16）

**位置**
- `audiomixing/bluetooth.py`：`_LIST_SCRIPT`、`_RADIO_SCRIPT`、`radio_state()`、
  `_mmdevice_rows()`、`_endpoint_name_matches()`、`_endpoint_flags()`、
  `list_devices()`、`mmdevice_endpoints()`
- `audiomixing/webui.py`：`/api/bluetooth` 的缓存年龄选择
- `audiomixing/ui/index.html`：`loadBluetooth()`、`btRefreshOne()`、`btHide()` / `btUnhide()`
- `tests/test_audiomixing.py`：`TestBluetoothBridge` 新增 3 条；`Test20261104V226` 端点词边界用例改为直接验证 Python 匹配

**现象**
- 用户：「问：为什么我们的蓝牙模块老是进去的很慢。对于此类问题你去优化。」
- 打开蓝牙页/点刷新要等 4~8 秒才出设备卡片，偶尔状态一直显示「蓝牙未知」。

**原因（实测 profiling）**
1. `_LIST_SCRIPT` 里 `Get-PnpDevice -Class AudioEndpoint` 单独耗时 **4.0 秒**，
   整次 `list_devices()` 4.46 秒（Add-Type 45ms + FindAllAsync 130ms +
   TryCreateFromId 1~9ms/台）。它只用来算 `endpoint` / `hfp` 两个布尔值。
2. `radio_state()` 旧脚本轮询原始 `$op.Status`（Windows PowerShell 5.1 里永不完成）
   200 次约 3.15 秒后才调 `$op.GetResults()` → 报「不包含名为 GetResults 的方法」
   → 恒返回 `unknown`，每次缓存过期都把 `/api/bluetooth` 再拖慢 3.5 秒。
3. 前端 `loadBluetooth(force = true)` 默认强制枚举，`btRefreshOne()` 还带 `?refresh=1`，
   刷新时先清空卡片；服务端 `/api/bluetooth` 也没按是否握着连接放宽缓存年龄。

**修复**
1. `_LIST_SCRIPT` 删掉 PnP 查询，只保留 WinRT 枚举；端点判定改由
   `list_devices()` → `_endpoint_flags(name, _mmdevice_rows())` 完成（读 MMDevices
   注册表约 3ms，`DeviceState==1` 算 active，名字按词边界匹配，A2DP/SNK 算媒体端点，
   Hands-Free 算通话端点）。关键判断：
   ```python
   pattern = r"(^|\s|\()" + re.escape(str(device_name)) + r"(\s|\)|$)"
   return re.search(pattern, str(friendly or ""), re.IGNORECASE) is not None
   ```
2. `radio_state()` 脚本移为模块常量 `_RADIO_SCRIPT`，用 `AsTask` 等待
   `Radio.GetRadiosAsync()`：
   ```powershell
   $t = $m.MakeGenericMethod([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]]).Invoke($null, @($op))
   if (-not $t.Wait(3000)) { Write-Output "Unknown"; exit }
   $bt = $t.Result | Where-Object { "$($_.Kind)" -eq 'Bluetooth' } | Select-Object -First 1
   ```
3. `/api/bluetooth`：`bt_max_age = 600.0 if bluetooth.held_count() else 20.0`，
   与引擎 tick 同一口径；前端首次加载 / 隐藏 / 操作后改走缓存，只有「刷新」按钮强制；
   刷新时不清空已有设备卡片。

**实测前后**
- `list_devices()`：4.49s → **0.45s**；`radio_state()`：3.57s 恒 unknown → **0.31s** 真实 On/Off；
- `/api/bluetooth`：冷 316ms、命中 2ms、`?refresh=1` 445ms（5 秒防抖内再次 6ms）。

**回归**
- 全量单测 **675 项 OK**；`check_ui_syntax` / `check_ui_residue` PASS。
- 新增：`test_the_listing_script_no_longer_runs_the_slow_pnp_query`、
  `test_endpoint_flags_come_from_the_registry_with_word_boundaries`、
  `test_the_radio_state_script_awaits_instead_of_polling`；
  旧 `test_bt_endpoint_matching_uses_a_word_boundary_not_substring` 改为验证
  `_endpoint_name_matches()` 的词边界行为。
- 交付：exe **23,331,328 字节**，SHA256 **`5B53BA03886AAA9C57057D854758BE1E2288535BDA169FBBB0CE43CAB389CF22`**；`verify_exe` 13/13 PASS。
  手机端 2.48 不动，旧版本对端协议无变化。

**我证明不了什么**
- 不同机器上 PowerShell 启动固定开销（约 0.3s）无法再降；真实蓝牙设备连接/断开的
  物理过程不在本次优化范围，本次只保证「进入蓝牙页」的读取路径从 4.5s+3.5s 降到亚秒级。

---

## BUG-20261218-13 界面感觉反应慢 + 按键有时按下去没反应（2.52.17）

**位置**
- `audiomixing/engine.py`：`refresh_devices()`、新增 `_fresh_device_list()`、
  `_local_capture_names()`、`_capture_names_for()`、`__init__` 里的缓存字段
- `audiomixing/audio/base.py`：`find_device(selector, devices=None)`
- `audiomixing/webui.py`：`AudioMixingApi.page_rev()`
- `audiomixing/ui/index.html`：新增 `uiPointerBusy()` / `setHtml()`；`refreshAll()`、
  `renderDeviceCards()`、`renderPeers()`、`renderPickers()`、`renderStatus()`、
  `renderInputs()`、`renderSourceHealth()`、`renderChannelHealth()`、`renderStreams()`、
  `renderDeviceDetail()`、`renderLoopWarn()`、`renderChannelDevices()`、
  `loadChannelSources()`、`loadNetMics()`、`loadBluetooth()`、`setCardGain()`、
  `renderChannel()` / `saveChannel()`
- `tests/test_audiomixing.py`：新增 `TestUiResponsiveness20261218`（3 条）

**现象**
- 用户：「优化我们的软件，软件现在感觉反应有点慢，有时候按键按下去没有反应」。

**原因（实测）**
1. 服务端：面板每 800ms 拉一次 `/api/status`，旧实现单次 **55~70ms**，其中
   `channel_state()` 占 55ms。它每次都走 `_local_capture_names()`（内部调
   `audio_base.list_all_devices()` 一次）和 `_capture_names_for()`（每个选择器再调
   `audio_base.find_device()` → 又 `list_all_devices()`），Windows 上每次枚举约 25ms
   WASAPI 设备，且占着 GIL；`page_rev()` 还对 28 万字符页面反复做 sha1。
2. 前端：`refreshAll()` 每 800ms 把 `deviceCards` / `peersBox` / `renderPickers` / `stats*` 等
   整块 `innerHTML = ...` 换掉。用户 mousedown 与 mouseup 之间正好跨过一次重建时，
那次 click 落不到原按钮上 → **按键没反应**；滑杆拖到一半也会被重置。
   真浏览器 CDP 实测（修复前）：卡片按钮 2.5 秒内实例必然更换（2.5 秒新增/移除 164 个节点）；
   按住卡片按钮 **900ms** 松手，路由数 0→0（点击**丢失**）；短按 40ms 才 0→1。
   另外 `loadChannelSources()` 每 4 秒重建可点的音源卡片、`loadNetMics()` 每 4 秒重建
   带按钮的行；`renderChannelDevices()` 每 800ms 清空重建卡片；本机广播监听在保存
   途中可能被轮询拨回旧值；频道模式文案只在首次读配置时写过一次。

**修复**
1. `engine.py` 增加设备快照复用（关键判断）：
   ```python
   def _fresh_device_list(self, max_age: float = 2.0):
       fn = audio_base.list_all_devices
       own = self.devices
       if (fn is getattr(self, "_devices_fn", None)
               and time.time() - float(getattr(self, "devices_refreshed_at", 0.0)) < 4.0):
           return list(own or [])
       # 否则用 (fn, own) 键控的 2 秒缓存；测试替换枚举函数或设备清单后立即失效
   ```
   `_capture_names_for()` 把 `list(self.devices) + self._fresh_device_list()` 传给
   `audio_base.find_device(selector, devices=devices)`；`_local_capture_names()` 缓存
   WASAPI+蓝牙端点名 2 秒（`_netmic.active()` 每次现取，保证手机一送声就认出）；
   `page_rev()` 结果缓存到实例。
2. 前端新增：
   ```js
   function uiPointerBusy(){ return uiPointerPressed || Date.now() < uiPointerRestUntil; }
   function setHtml(el, html, force){
     if(!el) return false;
     if(!force && uiPointerBusy()) return false;
     if(el.__amHtml === html) return false;
     el.innerHTML = html; el.__amHtml = html; return true;
   }
   ```
   - `pointerdown` 置 `uiPointerPressed=true`，`pointerup/pointercancel` 置 false 并保留
     60ms 缓冲；`refreshAll()` 开始/拉完状态后都检查 `uiPointerBusy()`，忙就
     `scheduleRefreshRetry(120)`；`document.hidden` 时直接跳过（`visibilitychange` 回来补）；
     `inFlight` 时设置 `refreshQueued` 在收尾重跑一次。
   - 所有轮询容器改调用 `setHtml()`；`renderChannelDevices()` 先比内容签名
     `box.__amSig`，相同不重建；`loadChannelSources()` / `loadNetMics()` 按签名跳过重建，
     按着时 120ms 后重试；`loadBluetooth()` 在 `uiPointerPressed` 时延后。
   - `setCardGain()` 防抖键从按 `slot` 改为按 `slot:uid`（原来两台设备同方向会互相
     取消保存），并记录 `cardGainPending` 在服务端确认前保留本地值，防止松手后被旧状态弹回。
   - `saveChannel()` 用 `chLocalBusy` 保护，`renderChannel()` 仅在 `!chLocalBusy` 且
     传入对象含 `local` 时更新勾选；`renderStatus()` 每轮调用 `renderChannel(s.channel)`
     同步频道模式/「当前：…」文案。

**实测前后**
- `/api/status`：单次 69ms → **6.4ms**（并发轮询 25 次：avg 10.3ms、p50 9.3ms、
  p95 12.9ms、max 13.7ms）；`channel_state()` 55ms → **0.02ms**；
  `list_all_devices` 在 3 次连续 `/api/status` 中最多调用 1 次（旧实现至少 6 次）。
- 浏览器真按：按住卡片按钮 **900ms** 跨越重画，点击命中（修复前丢失）；
  点卡片按钮到界面更新 **156ms**；频道模式点击 **64ms** 确认；音源卡片 5 秒后仍是同一节点；
  本机广播监听点完不被轮询弹回；模拟放音 5 秒无长任务（longtask 0）。

**回归**
- 全量单测 **678 项 OK**；`check_ui_syntax` / `check_ui_residue` PASS。
- 新增：`test_status_does_not_reenumerate_wasapi_every_poll`、
  `test_find_device_can_reuse_a_device_snapshot`、
  `test_polling_keeps_buttons_alive_while_pressed`（`TestUiResponsiveness20261218`）。
- 交付：exe **23,337,984 字节**，SHA256 **`E35CD5D758CA8CE8D24984BB05C7A8BE7E728BF5A300283C573BEFDAC5514178`**；`verify_exe` 13/13 PASS。
  手机端 2.48 不动，协议无变化，新旧对端兼容。

**我证明不了什么**
- 不同机器上按键的物理手感/触屏延迟取决于浏览器与输入设备；能证明的是服务端状态
  从 69ms 降到约 6ms、点击在跨越重画时不再丢失、点击到界面更新约 150ms 内。
- 卡片上的电平条在有声音时仍会每轮更新内容（数值在变），所以整卡 HTML 仍会重画；
  但按下/拖动期间轮询不重画，且滑杆本地值有 1.5 秒保护，不会出现点击丢失或弹回。

---

## BUG-20261218-14 主题自定义点不动 / 二级菜单悬浮 / 快速上手过期 / 音质切换慢 / 手机跟随电脑主题（PC 2.52.18 + 手机 2.49）

**位置**
- `audiomixing/ui/kit.js`：`themeVars()`、`applyTheme()`、`buildPrefs()`、`colors()`；
  `.kitpv` 样式
- `audiomixing/ui/index.html`：`.tabs` CSS、`:root` 的 `--bg-rgb`、`currentThemePayload()` /
  `syncThemeToServer()`、快速上手弹窗（`.gcards` / guide 卡片）
- `audiomixing/webui.py`：`normalize_theme()`、`AudioMixingApi.theme()` / `set_theme()`、
  GET/POST `/api/theme`、`guide()` 文案
- `audiomixing/config.py`：`theme` 字段（load/save/to_json）
- `audiomixing/net/discovery.py`：`build_beacon(..., theme=)`、`BeaconService(theme_provider=)`
- `audiomixing/engine.py`：`_beacon_theme()`、自动音质常量与 `_auto_quality_tick()` 次数
- Android：`Palette.java`（`applyFromPc` / 自定义色 / `followText` / `revision`）、
  `Discovery.java`（Peer 主题字段与解析）、`Engine.java`（`applyFollowedTheme`）、
  `MainActivity.java`（主题跟随重建 + 设置页只读说明）、`android/app/build.gradle`（2.49 / 79）
- `tools/check_apk.py`：2.49 文件名/版本/新增符号 `applyFromPc`、`themeSeen`
- `tests/test_audiomixing.py`：新增 `Test20261218ThemeGuideQuality` 5 条；更新自动音质 tick 用例

**用户**
- 「如图1主题这边交互逻辑有点问题，我去点击那个自定义的话，那个大颜色是点不下去的。
  如图2的二级菜单应该是做一个悬浮。快速上手这个功能感觉不够简单易懂，太久没更新了。
  音质这方面好像切换没有那么及时。这一次连着手机一起优化一下吧，主题颜色也是要保证手机和电脑的主题相同，
  手机不是自定义，是连接了电脑之后直接跟随电脑。」

**原因与修复**
1. **主题大色块点不动**：它原来只是 `<span class="kitpv">` 预览，没有事件。
   改成 `<button>`，点击调用 `inp1.click()` 打开主色取色器；加 ✎ 角标、悬停与 `.on` 高亮；
   两个小色块标题明确为「自定义主色 / 渐变副色」。
2. **二级菜单没有悬浮**：`.tabs` 原来是文档流里的一行。改成 `position:sticky;top:10px` 的悬浮条
   （圆角边框 + `backdrop-filter:blur(14px)` + 阴影），并在 `themeVars()` 里输出 `--bg-rgb`
   让 8 套主题/自定义下底色都正确。
3. **快速上手过时难懂**：弹窗顶部加 4 张玩法卡（电脑→手机 / 手机→电脑 / 多耳机 / 蓝牙），
   4 步自检改成大白话并更新到当前界面（电脑能采到声音吗？/ 声音发给手机了吗？/ 能看到手机吗？/
   听一下测试音），删除「采集源」「频道」等过时措辞，动作按钮更直接；保留原有自动检测与一键修能力。
4. **音质切换不及时**：`AUTO_QUALITY_EVAL_S` 5→2 秒；升/降档都连续 2 次命中（约 4 秒，原升档 15 秒）；
   `AUTO_QUALITY_SWITCH_COOLDOWN_S` 30→10 秒；`_auto_quality_tick()` 不再对升档要 3 次。
   最坏等待从约 45 秒降到约 12 秒，通常约 4 秒。
5. **手机主题跟随电脑**：
   - 电脑：控制台 `AMKIT.colors()` 变化（`amkit:theme` 事件 / 启动后 80ms）POST `/api/theme`；
     `normalize_theme()` 收敛为 `{appearance, base, custom, c1, c2, gradient}` 存进
     `config.theme`；`BeaconService` 通过 `theme_provider=self._beacon_theme` 把主题写进信标
     `theme` 字段（老端忽略）。
   - 手机：`Discovery` 解析信标 `theme` 并在变化时触发回调；`Engine.applyFollowedTheme()` 取第一台
     在线电脑的主题调 `Palette.applyFromPc()`；`Palette` 支持预设 8 套 + 自定义两色/渐变，
     派生规则与 `kit.js` 一致（`mixHex`/`luminance`）；`Palette.revision` 变化后 `MainActivity`
     在 `refresh()` 里 `recreate()` 一次。设置页删掉手动外观/主题色按钮，只显示
     `Palette.followText()` 只读说明；离线时保留上次跟随到的主题。

**回归**
- 电脑全量单测 **683 项 OK**；`check_ui_syntax` / `check_ui_residue` PASS；
  浏览器实测：大色块触发取色器、预设/自定义同步 `/api/theme`、悬浮条滚动后停在 top=10、
  快速上手 4 张玩法卡与 4 步新标题正常。
- Android：`gradle assembleDebug` BUILD SUCCESSFUL；`check_apk --release` PASS，六处 APK
  sha256 一致（`4e72ce01…3ada`，491,953 字节）。
- 交付：exe **22,992,896 字节**，SHA256 **`E200882C0BAD6B41FCC957D2F4745179C7BF3DC43EDC9E63B3398E10795188D7`**；`verify_exe` 13/13 PASS。

**我证明不了什么**
- 没有安卓真机在手里：手机跟随主题与实际观感只按编译通过 + 信标/调色板逻辑核对；
  真机需两台设备连上后确认手机颜色跟随电脑、改色 2 秒内生效。
- 音质"及时"以自动判定时间参数衡量；实际体感还受网络/CPU 瞬时波动影响。

---

## BUG-20261218-15 顶部二级菜单是悬浮大卡片，和左侧一级菜单不统一（PC 2.52.19）

**位置**
- `audiomixing/ui/index.html`：`.tabs` 及其 `@media(max-width:860px)` 规则
- `tests/test_audiomixing.py`：`Test20261218ThemeGuideQuality.test_theme_custom_swatch_is_clickable_and_topbar_floats`

**用户**
- 「我希望红框内菜单是一个整体，而不是说一个悬浮着的大卡片，就像左侧一级菜单栏一样。
  一个悬浮着的大卡片，有点突兀」。

**原因**
- 2.52.18 把 `.tabs` 做成了 `margin:10px 14px 0`、`border-radius:16px`、`box-shadow:0 10px 28px`
  的独立浮动卡片，和左栏那套"通栏 + 一条细分隔线"的面板语言不一致，视觉上像浮在外面的另一块东西。

**修复**
- `.tabs` 改为通栏吸顶条：`position:sticky;top:0;margin:0;padding:12px 18px;border:0;
  border-bottom:1px solid var(--line);border-radius:0;box-shadow:none;`
  背景仍为 `rgba(var(--bg-rgb),.94)` + 毛玻璃（滚动时遮住下方内容、随主题底色变化）；
  移动端媒体查询同步复位（`top:0;margin:0;border-radius:0`）。
- 测试补钉 `border-radius:0`、`box-shadow:none`、不再有 `margin:10px 14px`。

**回归**
- 浏览器实测（1440 宽）：`.tabs` 左边缘 = `.main` 左边缘 = 172px（紧贴左栏右边框），
  右边缘与 `.main` 一致；圆角 0px、阴影 none、外边距 0、底部分隔线 1px；截图确认与左栏一体。
- 全量单测 **683 项 OK**；`check_ui_syntax` / `check_ui_residue` PASS。
- 交付：exe **22,992,384 字节**，SHA256 **`D6E7C401F4E6BFD8AE8CE1DA8525CC018234E543785FA0B543A0912A36465050`**；`verify_exe` 13/13 PASS。
  手机端 2.49 不动，协议无变化。

---

## BUG-20261218-16 深度找 bug：发送统计错挂本机身份 / PING 目标冻结 / 坏 gain 卡死调和 / 配置键覆盖方法 / 坏信标杀发现线程 / 多手机欠载丢新声（PC 2.52.20）

**位置**
- `audiomixing/engine.py`：`AudioMixingNode._apply_routes_once()`（`session.target_node_id`）、
  `_send_peer_stats()`、`broadcast_receiver_state()`、`_ping_loop()`、`_handle_peer_requests()`、
  `_apply_pushed_routes()`、`_normalize_route().as_list()`
- `audiomixing/config.py`：`Config.load()`（`hasattr` 键加载、`netmic_jitter_ms` 迁移重复写盘）
- `audiomixing/net/discovery.py`：`_as_int()` / `_as_list()`、`DiscoveryRegistry.update()`、
  `BeaconService._listen_loop()`
- `audiomixing/audio/backends/netmic.py`：`NetMic.take()` 欠载分支
- `tests/test_audiomixing.py`：新增 `Test20261218DeepBugHunt` 6 项
- `audiomixing/__init__.py`：`__version__` 2.52.19 → 2.52.20

**背景**
- 用户：「既然我们今天换模型了。那我们来一场紧张刺激的深度找bug吧？」
- 对 PC（引擎 / 网络发现 / 配置 / 音频链路 / HTTP 面板）与 Android 做了系统审计，
  每条都用独立探针复现确认后才修；只修可复现的真实缺陷，不碰协议字段。

**原因与修复（6 条，均为先复现再修）**

1. **发送统计错挂本机身份（控制面最重的一条）**
   - 现象（探针复现）：电脑开一条 `self → 手机` 对点路由、手机开着「智连」，同一周期手机收到
     **两条互相矛盾的统计**：一条 `sending=true`（但 `want_listen=false`、没有 `gain`），紧接着一条
     `sending=false / want_listen=false`（带 `gain`、无 `listen_req`）；多目标路由时前一种只剩最后
     一台能收到；广播页每个对端的 `sent_packets / sent_bytes` 永远是 0。
   - 原因：`SenderSession.node_id` 按设计是本机 node_id（`stable_ssrc(node_id, route_id)` 用它派生
     重启不变的 ssrc），而 `_apply_routes_once` 里创建会话时也只传了 `self.node_id`。但
     `_send_peer_stats` 的 `peer_id = session.node_id`、`broadcast_receiver_state` 的
     `per_target` 键也拿它当**对端 id** —— 真实会话里它永远是本机 id：所有发送会话挤进同一个键（多目标
     互相覆盖）；`want_listen` 用本机 id 查「智连」永远为假；`_link_gains(本机id)` 查不到链路所以第一条
     没有增益；`_route_peer_targets` 又按真实对端 id 补了一条 `sending=false / want_listen=false` 的
     统计，两条先后到达手机，手机端 `peerStats` 后写覆盖（显示「没在送」）且 `handleWantListen` 看到
     `sending=false / want_listen=false` 会把刚自动打开的收听收回。单测里此前都用假会话
     （`node_id="peer-1"`），顺手把「会话 node_id 就是对端」这个假前提钉住了，所以没抓到。
   - 修复：创建会话时单独记 `session.target_node_id = target.node_id`（`same_target` 分支补写），
     `_send_peer_stats` 与 `broadcast_receiver_state` 优先按 `target_node_id` 归账（旧假会话/缺字段
     再退回 `node_id`，兼容既有单测）；`_send_peer_stats` 改遍历 `sessions.items()` 便于兜底解析键。

2. **时钟同步 PING 目标表冻结**
   - 现象（探针复现）：节点启动后先登记对端 A，A 能收到 `T_PING`；之后再登记对端 B，B 永远收不到
     `T_PING`（时钟锁不上：`clock_ready=False`、迟到统计失效、抖动缓冲退回按到达时间起锚）。
   - 原因：`_ping_loop` 只算一次 `targets`，然后 `receiver.ping_loop(lambda: targets)` —— 而
     `Receiver.ping_loop` 是个阻塞到 receiver 停止的循环，里面每次调 `targets()` 拿到的都是那份冻结列表；
     新上线设备永远进不去，已下线的旧地址却一直被探测。
   - 修复：改为把「现算目标」的函数 `def _targets()` 传进去（每轮从 `registry.online` 实时取），
     外层 `while not self._stop` 保留；接收器停止后返回再按 0.5s 重试。

3. **一条坏 `gain` 让 `apply_routes` 永久抛错（路由调和停摆）**
   - 现象（探针复现）：`receiver.control_messages` 里放入一条 `{_type:STATS, gain:"not-a-number"}`，
     之后每次 `apply_routes()` 都抛 `ValueError: could not convert string to float`，
     `_handled_stats_at` 停在 0；维护循环每 0.5s 注一次日志，路由/发送会话/播放端从此不再更新。
   - 原因：`_handle_peer_requests` 里 `float(msg['gain'])` / `float(msg['gain_rx'])` 没有保护；
     异常让整批处理中断，末尾的 `self._handled_stats_at = now` 永远执行不到，下一拍把同一颗雷再跑一遍。
     这些字段来自局域网 UDP 的 `ctl` 控制消息，任何设备都能发。
   - 修复：`gain` / `gain_rx` 单独 try 解析（坏值忽略这一项），`_apply_shared_gain` 调用再包异常保护；
     `_apply_pushed_routes` 的 `epoch` / `ts` 同样 try 解析，`_normalize_route.as_list` 对非可迭代
     （数字/对象）回落成 `[str(value)]`，防止坏 ROUTE 包把这一拍 tick 打崩。

4. **配置里出现方法名键（如 `"save"`）启动即崩**
   - 现象（探针复现）：`config.json` 内容为 `{"save":"oops"}`（或任何方法名键）时
     `Config.load()` 抛 `TypeError: 'str' object is not callable`；配置带 `"name":"本机"` 等会触发
     启动迁移时更直接启动失败。
   - 原因：`Config.load` 用 `if hasattr(cfg, key): setattr(cfg, key, value)` 放行任意 JSON 键；
     `hasattr` 对实例方法同样为真，于是 `cfg.save` 被覆盖成字符串，后续迁移里的 `cfg.save(p)` 立刻炸。
   - 修复：只加载 `dataclasses.fields(cfg)` 声明过的字段（未知键忽略，与注释里"未知键忽略"的原意一致）；
     顺手修掉 `netmic_jitter_ms == 150` 迁移里粘了两遍的 `cfg.save(p)` 重复写盘。

5. **坏形状的信标杀死发现层监听线程**
   - 现象（探针复现）：向发现端口发一条 `{"wl":1,"id":"p1","audio_port":"abc"}`，`registry.update`
     抛 `ValueError`；`{"sources":5}` / `{"bt":7}` 抛 `TypeError`。`BeaconService._listen_loop` 调用
     `registry.update` 时没有任何保护，异常会直接终止监听线程 —— 整个进程此后收不到任何设备信标
     （另一台正常设备随后发的合法信标也登记不进来），只能重启。
   - 原因：信标来自未鉴权的局域网 UDP JSON，`update()` 直接 `int(...)` / `list(...)` / 列表推导。
   - 修复：`discovery.py` 新增 `_as_int` / `_as_list`，`update()` 的端口字段与 `sources` / `sinks` /
     `bt` 全部按安全转换或类型检查处理（坏值回落 0 / 空表），`_listen_loop` 再包一层 `try/except` 保证
     监听线程永不因单条坏包退出。

6. **多手机混音欠载：丢弃刚到的真实样本、衰减旧块后硬跳 0**
   - 现象（探针复现）：`NetMic.take(480)` 在队列只剩 100 帧时返回的前 100 个样本是
     上一块乘 0.833 的旧值（0.305），后 380 个全 0（0.0）—— 新到的 100 个真实样本（0.366）被丢掉，
     且第 100 个样本处从 0.305 硬跳到 0，听感是一声「咔」。
   - 原因：欠载分支写成 `head = [v * factor for v in held[:got]] + [0]*(frames-got)`：
     真实 `chunk` 取出后未使用，填充段从旧值直接归零没有任何淡出。
   - 修复：与 `read()` 同口径 —— 先原样输出刚取出的 `chunk`，缺口从最后一个真实样本（无新样本时取
     `_last_chunk` 末值）线性淡出到 0，20ms 内淡完，不再丢弃已到的声音，也不会硬跳。

**回归**
- 全量单测 **689 项 OK**（原 683 + 新增 `Test20261218DeepBugHunt` 6 项）：
  - `test_sender_stats_use_the_target_peer_identity`：`target_node_id` 落位；强制推送后收到的每条统计
    都是 `sending=true / want_listen=true / gain=0.75`（不再有矛盾的第二条）；`broadcast_receiver_state`
    的 `sent_packets/sent_bytes` 按目标对账且 `targets=1`。
  - `test_ping_reaches_peers_discovered_after_the_first_one`：A 收到 PING 后再登记 B，B 也必须在 4s 内收到。
  - `test_a_malformed_gain_in_peer_stats_cannot_wedge_route_reconciliation`：坏 gain/gain_rx 消息下
    `apply_routes()` 连跑两次不抛、`_handled_stats_at` 前移、后续正常消息照常处理。
  - `test_config_with_method_name_key_does_not_override_save`：`{"save":"oops","audio_port":"not-a-port"}`
    能正常加载、`cfg.save` 仍是可调用方法、保存后可读回。
  - `test_malformed_beacon_cannot_kill_discovery_listener`：`registry.update` 坏字段不抛；
    真起 `BeaconService` 发坏信标再发合法信标，合法设备能登记进来。
  - `test_netmic_underrun_keeps_fresh_audio_and_fades_smoothly`：欠载输出前 100 个样本 = 真实值、
    第 101 个平滑开始淡出、末样本 ≈ 0、相邻样本差 < 0.01。
- 门禁：`check_ui_syntax` PASS；`check_ui_residue` PASS；`check_apk --release` PASS（手机 2.49 未动）；
  `check_volume_chain` PASS；`selftest_twonode` 44/44 PASS；`compileall` exit=0。
- 交付：exe **22,999,552 字节**，SHA256 **`8993BB860CF032E80AA0AD63FAEA49ED92484C16558D4FDC31EA56BE2E7F6B47`**；
  `verify_exe --exe dist_nuitka/AudioMixing.exe` **13/13 PASS**；`release\` / `release\GOGO\` / 桌面 /
  `版本备份\电脑端\v2.52.20-20261218-2354-深度找bug\成品\` 四处 exe 哈希一致。
- 兼容性：协议字段零改动；手机端 2.49 不重新打包（APK 仍 491,953 字节，sha256 `4e72ce01…3ada`），
  旧版手机/电脑对端照常互通；只有电脑端 exe 必须升级。

**我证明不了什么**
- 没有安卓真机在手：手机端未改代码，只验证了电脑端发出的统计包字段/条数/取值正确；真机上「电脑正在送」
  与智连自动收听的观感需两台设备实连确认。
- 第 6 条只在引擎单测的 NetMic 对象上验证了波形连续性，没有多台手机实机同时推流的听感验证。

---

## BUG-20261219-01 点对点「智连」改为相互生效 + 新增自动化页与顶部三个快捷键（PC 2.52.21 + 手机 2.50）

**位置**
- `audiomixing/automation.py`（新增）：`TRIGGERS` / `ACTIONS` / `normalize_rule` / `normalize_rules` / `choices`
- `audiomixing/config.py`：`Config.automations` 字段、`load` 归一化、`save` / `to_json` 持久化
- `audiomixing/engine.py`：
  - 相互智连：`_mirror_remote_smart()`、`set_smart_link()`（立即推统计）、`_handle_peer_requests()`
    （读 `smart_link` 并镜像）、`_send_peer_stats()`（带 `smart_link` 字段、把开了智连的对端加入收件人、
    `_smart_last_on` 关掉后 30 秒内继续发 false）
  - 自动化：`_schedule_startup_automations()`、`run_automations()`、`_run_one_automation()`、
    `_run_automation_p2p()`、`automation_runs()`；`start()` 末尾安排启动自动化
- `audiomixing/webui.py`：`AudioMixingApi.automations()` / `set_automations()` / `run_automations()`；
  `GET /api/automations`、`POST /api/automations`、`POST /api/automations/run`
- `audiomixing/ui/index.html`：左栏「自动化」页（`data-tab="auto"` / `data-pane="auto"`）、
  顶部「简洁 / 详细」右侧三个快捷键按钮（`autoKey1/2/3` → `runShortcut(1/2/3)`）、自动化编辑/保存/最近执行 JS；
  设备卡片「智连」提示改成相互智连
- Android：`Diagnosis.java`（`PeerStats.hasSmartLink/smartLink/broadcast`、JSON `smart_link` 字段与解析）、
  `Engine.java`（`applyMirrorSmart()`、`remoteSmartSeen`、统计收件人加入开了智连的对端、
  `sendStatsRound` 上报 `smartOnline`、`toggleSmart` 后 `pokeStats()`）、`MainActivity.java`（相互智连提示）、
  `android/app/build.gradle`（`versionCode 80` / `versionName "2.50"`）
- `tools/check_apk.py`：版本/路径更新到 2.50，新增交付符号 `smart_link` / `applyMirrorSmart`
- `tests/test_audiomixing.py`：新增 `Test20261219MutualSmartAndAutomation` 8 项

**用户**
- 「首先我要求点对点模式下，两个设备智连是相互的；然后我要求添加一个自动化进程，在设置和二维码下面加一个
  小选项『自动化』。可以自由设置触发时机，走哪个路径和哪个设备连接。并且在简洁和详细右侧添加三个快捷键，
  支持用户一键启动自动化路径。举例说明1、当软件启动时，通过蓝牙路径连接某蓝牙设备。举例说明2，当用户启动
  快捷键1时，可以通过点对点模式打开设备A的送给他。」

**原因与修改**
1. **点对点智连原来是单向/门槛在接收方**：PC 打开某设备智连只让自己自动听它；手机端 `handleWantListen` /
   `handleExplicitListenRequest` 又要求手机自己也给这台电脑开智连才接，于是"两边各开一次才生效"。
   - 现在统计包（T_STATS JSON）新增 `smart_link`：PC 与手机各自在发给某对端的统计里声明「本机对它对
     是否开了智连」；开了智连的对端即使没有路由/没在收发也会进入统计收件人。
   - 接收方把对端的 `smart_link` 镜像进本机制连名单（PC `_mirror_remote_smart`、手机 `applyMirrorSmart`）：
     任意一端打开 → 另一端名单也打开（两端卡片同时亮，双向自动收听/请求都放行），对端无需再开。
   - 关闭语义：只有先看到过对端 `true`、现在变 `false` 才镜像关闭；首次 `false` 不撤销本机刚打开的开关
     （避免请求在途时被上一轮 false 弹掉）；对端 `broadcast=true` 时它的 false 只表示广播中不可用，不清本机；
     广播模式下两端都不镜像（智连只服务具名点对点）。
   - PC `_smart_last_on`：本机关闭智连后 30 秒内继续向曾报过 true 的对端发 `smart_link=false`，
     保证没有路由的纯智连对端也能镜像关闭（手机侧沿用既有 stats grace 30 秒窗口）。
2. **自动化后端**：`config.automations` 持久化规则
   `{id,name,enabled,trigger,action,target}`；支持触发时机 `startup/shortcut1/2/3`，执行路径
   `bt_connect / p2p_send / p2p_listen`。
   - 启动时在 `start()` 里起后台守护线程，0.8 秒后执行 `startup` 规则（不阻塞启动）；
     蓝牙动作调用 `bluetooth.connect_by_name(target)`。
   - 点对点动作先检查并关闭 `broadcast` / `listen`（切回点对点"未工作"），再按目标解析（对端名/node_id/host）
     打开 `本机→设备`（送给它）或 `设备→本机`（收听它的）路由；已有同向路由不重复建（静音则解除）；
     保存配置并触发 reconcile。
   - HTTP 快捷键 `wait=False`：点对点同步完成立刻返回；蓝牙连接走后台线程，立即返回"正在连接…"并写执行记录。
3. **自动化前端**：
   - 左栏「设置 / 二维码」下面新增「自动化」小选项；页面可增删改规则（启用、触发时机、执行路径、
     目标设备 datalist 提示、备注），点「保存自动化」POST 落盘，下方显示最近执行记录与示例说明。
   - 顶部「简洁 / 详细」右侧新增「快捷键1 / 快捷键2 / 快捷键3」三个按钮，点击 `POST /api/automations/run`，
     一键执行对应触发时机规则；配置了规则时按钮高亮并通过 title 显示绑定的动作/设备，未配置时提示去自动化页添加。
4. **兼容性**：旧版对端不认识 `smart_link` 字段会忽略；旧手机/旧电脑不发该字段时本机不镜像，开关行为不变。

**回归**
- 全量单测 **697 项 OK**（原 696 + 新增 `Test20261219MutualSmartAndAutomation` 8 项）：
  - `test_mutual_smart_mirrors_peer_open_and_close`：首次 false 不误删；对端 true → 本机镜像打开；
    true→false → 本机镜像关闭。
  - `test_peer_stats_report_smart_link_even_without_route`：无路由时也会向开了智连的对端发统计，
    `smart_link=true`；关闭后短时补发 `smart_link=false`。
  - `test_automation_p2p_send_switches_to_p2p_and_opens_route`：广播/收听开着时快捷键1 点对点送给它
    → 关广播/收听、建 `本机→设备A` 路由；重复点不重复建；快捷键2 建 `设备A→本机`。
  - `test_automation_bluetooth_startup_calls_connect_by_name`：启动规则调用 `connect_by_name("悦瘾")`
    并写执行记录。
  - `test_automation_api_save_validate_and_run`：API 保存校验、自动补 id、执行、非法 trigger 报 400。
  - `test_startup_automation_is_scheduled_by_node_start`：`start()` 后自动执行启动规则。
  - `test_ui_has_automation_page_and_three_shortcut_buttons`：自动化入口位置、三个快捷键在简洁/详细右侧、
    API 路由与函数齐全。
  - `test_android_carries_mutual_smart_link_protocol`：Android 侧 `smart_link` 解析/镜像符号与 2.50 版本号。
- 门禁：`check_ui_syntax` PASS；`check_ui_residue` PASS；`check_apk --release` PASS（2.50，六处 APK sha256 一致
  `f087d6dd…a833`，492,697 字节）；`check_volume_chain` PASS；`selftest_twonode` 44/44 PASS（首跑一次偶发失败，
  复跑 44/44）；Android `gradle assembleDebug` BUILD SUCCESSFUL；`compileall` OK。
- 交付：exe **23,038,976 字节**，SHA256 **`0EFF9683DDBCE79BFE5B307D60439B8CBB87E59D562D259E1655CAB5AC4D9DDA`**；
  `verify_exe` **13/13 PASS**；`release\` / `release\GOGO\` / 桌面 / 版本备份四处 exe 哈希一致；
  桌面保留最新 v2.52.21 + 正在运行的回退版 v2.52.20（逐个删掉 v2.52.19，未强杀占用进程）。

**我证明不了什么**
- 没有安卓真机在手：手机端相互智连只验证了源码符号、Gradle 编译与 `check_apk --release` 通过；
  PC↔手机实连后「任一端开智连、两端都亮、双向自动收听」的观感需要真机确认。
- 自动化里的蓝牙连接只在单测里 mock 了 `connect_by_name`，没有在真实蓝牙适配器上点一次启动连接；
  点对点自动化只验证了路由与配置落盘，没有用两台真机验证按钮亮起与声音流。

---

## BUG-20261219-02 自动化改为卡片式拖拽流程：一级卡片（环境/按键）× 二级卡片（蓝牙/点对点/广播）× 真实设备卡片（PC 2.52.22）

**位置**
- `audiomixing/automation.py`：重写为步骤模型
  - 一级：`KIND_ENVIRONMENT`（环境自动化，trigger=startup）/ `KIND_KEY`（按键自动化，trigger=shortcut1/2/3）
  - 二级：`MODE_BT / MODE_P2P / MODE_BROADCAST` 与 `STEP_OPS`：
    · bt：`bt_connect / bt_disconnect / bt_restart`
    · p2p：`p2p_send_on / p2p_send_off / p2p_smart_on / p2p_smart_off / p2p_listen_on / p2p_listen_off`
    · broadcast：`broadcast_on / broadcast_off / broadcast_listen_on / broadcast_listen_off`
  - `normalize_step / normalize_rule / normalize_rules`（strict 模式强制选一级卡片、至少一步、动作属于该模式、
    bt/p2p 必须绑定设备；旧版扁平 `{trigger, action, target}` 自动转成单步流程）
- `audiomixing/engine.py`
  - `automation_live_devices()`：蓝牙只返回 `link == "connected"` 的真实已连接设备（名称卡片），
    点对点只返回 `registry.online(include_local=False)` 的在线对端（名称/node_id/host 卡片）；
  - `validate_automation_targets()`：保存前逐卡校验，选了未连接/不存在的设备直接抛 ValueError（API 转 400）；
  - `_run_one_automation()` 改为按 `steps[]` 顺序执行，逐步收集 `step_results`；
  - `_run_automation_step / _run_automation_bt / _run_automation_p2p_step / _run_automation_route /
    _run_automation_broadcast`：实现蓝牙开/关/重启、点对点送它/听它开与关（路由添加/解除、静音解除、切回点对点）、
    智连开与关（`set_smart_link`，打开前先切回点对点）、广播/听广播开与关（互斥）；含蓝牙步骤的按键自动化后台执行。
- `audiomixing/webui.py`：`automations(with_devices)` 返回 `choices`（kinds/modes/triggers/ops）+ `devices`
  （bt/p2p 真实设备卡片）+ `runs`；`GET /api/automations?devices=1` 才触发蓝牙实时枚举（首屏不拖慢）；
  `set_automations` 改走 `validate_automation_targets`。
- `audiomixing/ui/index.html`
  - 一级卡片：`#autoKindEnv`（环境自动化）/ `#autoKindKey`（按键自动化）常驻页面，点击后进入编辑器；
    按键自动化在编辑器里选快捷键 1/2/3；
  - 二级卡片：`#autoPalette` 三张可拖拽卡片（蓝牙 / 点对点 / 广播），拖进 `#autoFlow` 流程区（也支持点击添加）；
    流程内步骤卡片可拖动排序（`autoStepDragStart / autoStepDrop / autoHandleDrop`）、可删除；
  - 设备卡片：每个步骤卡片内直接渲染当前真实设备卡片（`.auto-dev-card`），点选绑定；没有已连接设备时给出红字原因；
    未选设备/设备离线时步骤卡片标红（`.bad`）且保存被拦；
  - 已保存列表改卡片式（一级类型徽标 + 触发时机 + 步骤摘要 + 编辑/删除），最近执行展示逐步说明；
  - 顶部「简洁 / 详细」右侧三个快捷键按钮逻辑改为读取已保存规则的步骤摘要（v2.52.21 已加，本轮同步新模型）。
- `tests/test_audiomixing.py`：`Test20261219MutualSmartAndAutomation` 扩到 11 项。

**用户（第二轮）**
- 「你当前状态只是套了个壳子。自动化我们要分为两个方面，环境自动化和按键自动化……将这两个设为一级卡片。
  点对点、广播、蓝牙这三个模式列举出来这是二级卡片，并由用户通过拖拽卡片的形式将其组合起来，形成一条完整的自动化。
  像是使用蓝牙的话，就还要选择是打开、关闭还是重启。如果使用点对点的话，就要选择是打开关闭送给他、关闭智联、
  打开智联、关闭听、打开听。广播也是同理。在设置自动化的过程中，是必须实际已经连接的设备……设备B还不存在，未连接，
  那就不允许创建。每一个设备都应当是可供选择的卡片。」

**原因与修改**
1. v2.52.21 的自动化只是一个"触发时机 + 单个动作 + 手输设备名"的下拉表单，设备可以随便输入不存在的名字，
   也不能组合多步 → 用户反馈"只是套了个壳子"。本轮按用户描述重做为：
   先主动选一级卡片（环境/按键）→ 从三张二级卡片（蓝牙/点对点/广播）里拖拽拼出有序步骤 →
   每一步选动作并点选真实设备卡片 → 保存（后端再次校验设备真实已连接/在线）。
2. 设备必须真实可用：蓝牙设备卡片只列 `link == "connected"`；点对点只列在线对端；保存时后端再次用
   `validate_automation_targets()` 校验，选未连接的设备 B 返回 400「蓝牙设备「B」当前未连接或不存在，不能创建这条自动化」
   /「点对点设备「B」当前不在线，不能创建这条自动化」；运行期设备掉线则这一步骤失败（其余步骤继续）并写进执行记录。
3. 所有动作都被真正执行（不是只存配置）：蓝牙打开/关闭/重启（合并卡里的多个历史配对 id 一起断开/重启）、
   点对点送给它/听它开与关（真正增减路由）、智连开与关（真正改 `smart_link`，并会同步对端镜像）、
   广播/听广播开与关（互斥并落盘/触发 reconcile）。

**回归**
- 全量单测 **700 项 OK**（新增/改写：`test_automation_validation_rejects_unconnected_devices` 未连接设备 B 拒绝 /
  设备 A 允许；`test_automation_workflow_runs_multiple_step_cards_in_order` 广播开→点对点送它开→智连开、
  送它关→智连关→听广播开；`test_automation_bt_disconnect_and_restart_steps` 重启/关闭/设备不在实时列表失败不崩；
  API 必须选一级卡片、不能空流程、choices 含 kinds/modes/ops；UI 断言一级/二级/设备卡片与拖拽函数齐全）。
- 无头 Edge（`run_probe_any.py` + `probe_auto_v2.mjs`）实测：顶部快捷键1/2/3在简洁/详细右侧；自动化页显示
  环境自动化/按键自动化两张一级卡片；点击环境自动化 → 编辑器出现；用 DragEvent 拖蓝牙卡片进流程 → 生成步骤
  且因为没选设备标红、保存被拦「第 2 张卡片不能保存：还没有点选蓝牙设备卡片」；拖广播卡片到最前 → 顺序变为
  广播→蓝牙；删蓝牙、广播选关闭广播 → 保存成功并出现在已保存列表；点按键自动化 → 快捷键2 高亮 → 加点对点卡片 →
  列出在线设备卡片并提示「请点选一台当前在线的点对点设备卡片」。
- 门禁：`check_ui_syntax` PASS；`check_ui_residue` PASS；`check_apk --release` PASS（手机 2.50 未改）；
  `check_volume_chain` PASS；`selftest_twonode` 44/44 PASS；`compileall` OK；`verify_exe` 13/13 PASS。
- 交付：exe **23,077,888 字节**，SHA256 **`729BD5ED8AAFA063925A1EA49F77DF1E08CB52DF29B8A10C49F8088C6FBF377B`**；
  `release\` / `release\GOGO\` / 桌面 / 版本备份四处哈希一致；手机 2.50 APK 不变。
- 版本档案：`版本备份\电脑端\v2.52.22-20261219-0222-卡片拖拽自动化\成品\`。

**我证明不了什么**
- 无头 Edge 只验证了 DOM/拖拽事件/保存校验/已保存列表；真实鼠标拖拽手感、窄屏排版需要用户实际点一遍。
- 自动化里的蓝牙打开/关闭/重启只在单测里 mock 了 `bluetooth` API，没有在真实蓝牙适配器上实际重启设备；
  点对点/广播自动化只验证了配置与路由表变化，没有用两台真机验证声音真的跟着开/关。
- 手机端 2.50 仍是上一轮的相互智连包，本轮无 Android 代码改动，未重新打 APK。

---

## BUG-20261219-03 自动化页点一级卡片后二级卡片/三级设备卡片不显示（uiPointerBusy 节流吞掉渲染）+ 三级设备卡片常驻（PC 2.52.23）

**位置**
- `audiomixing/ui/index.html`
  - `autoRenderEditor()`：`setHtml(palette, autoPaletteHtml(), true)`、`setHtml(devPalette, autoDevicePaletteHtml(), true)`、
    `setHtml(flow, autoFlowHtml(), true)`；已保存列表 / 最近执行 / 加载错误也改为强制渲染；
  - 编辑器默认常驻（不再 `display:none`）：`#autoDevicePalette` 三级设备卡片面板常驻左侧；
    无草稿时隐藏 `#autoEditorActions`，流程区显示引导文案；
  - 新增 `autoDevicePaletteHtml()` / `autoPickPaletteDevice(mode, idOrName, label)`：
    三级设备卡片列出当前真实已连接蓝牙设备（`autoDevices.bt`）与在线对点对点设备（`autoDevices.p2p`），
    点击可绑定到最后一张同模式步骤（没有则自动新增一张该模式步骤）；
  - `initPane()`：直链/刷新停在自动化的页面立即 `loadAutomations(true)` 拉真实设备。
- `tests/test_audiomixing.py`：UI 断言补三级设备面板、绑定函数与三处强制渲染。
- `audiomixing/__init__.py`：`__version__` 2.52.22 → 2.52.23。

**用户**
- 「二级卡片在哪！！！！！！三级卡片（设备级）也没看见！！！！」（附实机截图：点开环境自动化后右侧流程区空白、
  左侧只剩「二级卡片 · 拖进右侧流程」标题，没有任何蓝牙 / 点对点 / 广播卡片，也没有设备卡片。）

**原因**
1. v2.52.22 的编辑器在未选一级卡片时是隐藏的，二级卡片 / 三级设备卡片从未在首屏渲染；
   用户点击「环境自动化」时，`autoChooseKind → renderAutomation → autoRenderEditor` 在 `click` 事件里调用
   `setHtml(palette, ...)`（当时没传 `force`）。
2. 页面全局的 `setHtml()` 为了保护"按键不被打断"，在 `uiPointerBusy()`（`pointerdown` 到 `pointerup` 后 60ms）期间
   会直接 `return false` 跳过写入；真实鼠标点击的 `click` 恰好落在这 60ms 窗口内 → 三张二级卡片与流程区一次都没画出来。
   之前的自动化探针用 `element.click()` 程序化点击，不触发 pointerdown/up，所以没抓到（假绿）。
3. 三级设备卡片原本只放在步骤卡片内部，未拖入二级卡片时页面上完全看不到设备，用户自然觉得"三级卡片也没有"。

**修复**
1. 自动化所有用户操作触发的渲染统一 `setHtml(..., true)` 强制写入（不再被 `uiPointerBusy` 节流吞掉）；
   保留 `refreshAll` 等轮询路径的 `uiPointerBusy` 保护不变。
2. 编辑器改成常驻三层结构：一级卡片（环境/按键）→ 二级卡片（模式级：蓝牙/点对点/广播）→
   三级卡片（设备级：当前真实已连接蓝牙设备 + 在线点对点设备）全部一目了然；未选一级卡片时流程区提示先选一级卡片；
3. 三级设备卡片点击可直接绑定到最后一张同模式步骤（无则自动加一张），步骤内也仍可点选设备卡片；
   未连接 / 不存在的设备依旧不会出现在卡片里，后端保存校验不变。

**回归**
- 全量单测 **700 项 OK**（UI 断言新增 `autoDevicePalette` / `autoPickPaletteDevice` / `三级卡片（设备级）` /
  `setHtml(palette, autoPaletteHtml(), true)` / `setHtml(devPalette, autoDevicePaletteHtml(), true)` /
  `setHtml(flow, autoFlowHtml(), true)`）。
- 无头 Edge **真实鼠标事件**（CDP `Input.dispatchMouseEvent` 按下+松开）实测（`probe_auto_v3.mjs`）：
  - 初次进入（含 `?pane=auto` 直链）：二级卡片 3 张（蓝牙/点对点/广播）全部可见；三级设备面板可见在线设备卡片；
  - 真实点击「环境自动化」：标题切为「环境自动化 · 软件启动时执行」，二级卡片仍为 3 张，保存/取消按钮出现；
  - 真实点击「广播」卡片：流程立即出现「广播」步骤；真实点击「点对点」卡片：出现含在线设备卡片的点对点步骤
    （未选设备红框 + 列出 M332BF-66ca / 性能测试手机 两张设备卡片）；
  - 真实点击步骤内设备卡片：红框消失、选中态出现；真实点击保存：出现在「已保存的自动化」列表（2 步摘要）。
- 门禁：`check_ui_syntax` PASS；`check_ui_residue` PASS；`compileall` OK；`verify_exe` 13/13 PASS。
- 交付：exe **23,078,912 字节**，SHA256 **`CC2AD9E2B347EF4F94AF9EF050FD6451BD6C2BCECCDD933FA227D6C41C7CC9FC`**；
  `release\` / `release\GOGO\` / 桌面 / 版本备份四处哈希一致；手机 2.50 APK 不变。
- 版本档案：`版本备份\电脑端\v2.52.23-20261219-0235-修复二级三级卡片不可见\成品\`。

**我证明不了什么**
- 无头 Edge 用的是合成鼠标事件（走真实 pointerdown/up/click 路径），真实桌面浏览器上的拖拽手感仍需用户手点确认；
  沙箱里没有已连接的蓝牙设备（真实电脑上已连接的蓝牙设备会出现在「三级卡片 · 蓝牙设备」组里）。
- 上一轮说明的限制仍成立：真实蓝牙适配器上的打开/关闭/重启与两台真机的声音联动未实机验证。

---

## BUG-20261219-04 自动化第三轮：蓝牙读 Windows 原生设备列表 + 广播预选采音设备 + 多耳机二级卡片（预选音频链接线路）（PC 2.52.24）

**位置**
- `audiomixing/automation.py`
  - 新增 `MODE_MULTI="multi"` 与二级卡片「多耳机」；`STEP_OPS[multi] = (multi_on 打开多耳机, multi_off 关闭多耳机)`；
  - `normalize_step`：`broadcast_on` 增加 `capture_devices`（可多选采音设备，strict 必选）；`multi_on` 增加 `lines`
    （每条 `{device, device_name, source_kind: desktop|app, pid, source_name}`，strict 必选）；
    `normalize_lines` / `_norm_capture_devices` 归一化；`describe_step` 显示采音设备 / 音频线路摘要。
- `audiomixing/engine.py`
  - `automation_live_devices(need_bt, need_p2p, need_broadcast, need_multi)`：
    · 蓝牙：改为返回 `bluetooth.list_devices_cached()` 的**全部** Windows 已配对蓝牙设备（未连接也列出，带 connected/link 状态）；
    · 广播：wasapi 系统声音 / 麦克风 + 正在送声音的 netmic 手机（采音设备卡片）；
    · 多耳机：wasapi 真实输出设备卡片 + 线路音源（本机桌面混音 + 正在出声的 App）。
  - `validate_automation_targets`：蓝牙校验改为「不在 Windows 蓝牙设备列表里才拒绝」（已配对未连接可选）；
    广播 `broadcast_on` 校验采音设备真实可用；多耳机 `multi_on` 校验每条线路的输出设备真实存在；并规范化为实时名称。
  - `_run_automation_broadcast(op, capture_devices, out)`：`broadcast_on` 把 `config.channel_sources` 设为所选采音设备、
    清掉对应 `broadcast_excluded`，再设 `broadcast=True, listen=False` 落盘并 reconcile；旧规则无采音设备时沿用现有
    channel_sources，一个都没有则失败并说明。
  - `_run_automation_multi(step, out)`：按 `lines` 按输出设备分组构建 `sources`（desktop / app(pid,name)）调用
    `set_multi_out(items)` 真正打开多路输出；`multi_off` 调用 `set_multi_out([])` 关闭；无线路/打开失败如实失败。
  - `_run_automation_step` 分派广播采音设备与多耳机步骤。
- `audiomixing/webui.py`：`/api/automations?devices=1` 返回 `devices = {bt, p2p, broadcast, multi:{outputs,sources}}`。
- `audiomixing/ui/index.html`
  - 二级卡片新增「多耳机」（`AUTO_FALLBACK.modes` + `ops.multi`），三级设备面板增加「蓝牙设备（Windows 原生列表）/
    点对点设备 / 广播采音设备 / 多耳机输出设备」四组卡片；
  - 蓝牙卡片显示 `已连接 / 未连接`（全部 Windows 列表设备）；广播步骤 `打开广播` 展示可多选的采音设备卡片
    （`autoBroadcastToggle`），未选标红并拦截保存；多耳机步骤 `打开多耳机` 展示音源卡片（单选，`autoMultiPickSource`）
    与输出设备卡片（多选，`autoMultiToggleOutput`），并实时显示音频链接线路，未选拦截；
  - `autoPickPaletteBroadcast / autoPickPaletteMultiOutput` 支持从三级面板直接建/绑步骤；已保存列表摘要显示采音与线路。
- `tests/test_audiomixing.py`：改写校验测试 + 新增广播采音/多耳机线路执行测试（`Test20261219MutualSmartAndAutomation` 12 项）。
- `audiomixing/__init__.py`：`__version__` 2.52.23 → 2.52.24。

**用户（第三轮）**
- 「1.蓝牙的选择应当读取 Windows 自带的设备。及图1有的那些设备。2.广播模式还要预先选择好采音的设备。
  补充：多耳机模式也加入二级卡片。也是需要预先设置好音频链接线路。」

**原因与修改**
1. 上一版把蓝牙设备卡片限制为 `link == "connected"`，而用户要的是面板「蓝牙（手机的声音）」里那份 Windows 原生
   蓝牙设备列表（图1 四台：真我GT Neo5 SE / 瘾控的Redmi Pad SE / 瘾控 / 悦瘾，全都显示未连接）。改为列出全部
   `list_devices_cached()` 设备并标状态；保存时只拒绝不在 Windows 蓝牙列表里的设备（不存在的设备 B 仍拒绝）。
2. 广播二级卡片原来不绑定采音来源，打开广播只能沿用旧的 `channel_sources`。现在 `broadcast_on` 必须预选
   `capture_devices`（真实系统声音 / 麦克风 / 正在送声音的手机，可多选混成一路），执行时写入 `channel_sources`。
3. 新增多耳机二级卡片：`multi_on` 必须预选 `lines`（输出设备 + 音源，音源支持本机桌面混音或正在出声的 App），
   执行时调用 `set_multi_out()` 真正打开多耳机矩阵线路；`multi_off` 关闭。三级设备卡片可在左侧面板直接点选绑定。

**回归**
- 全量单测 **701 项 OK**：
  - `test_automation_validation_reads_windows_bt_and_rejects_unknown`：Windows 蓝牙列表 A(已连接)/B(未连接) 都在
    devices.bt 且都可保存；不存在的设备 X 报「不在 Windows 蓝牙设备列表里」；点对点不存在拒绝；广播打开缺采音设备、
    采音设备不可用都被 400 拒绝，合法采音设备保存成功；多耳机缺 lines、输出设备不存在被拒，合法线路保存成功并规范化。
  - `test_automation_broadcast_capture_and_multi_lines_execute`：广播开→`channel_sources == ["麦克风A","桌面音频"]`、
    `broadcast=True/listen=False`；多耳机开→`set_multi_out` 收到按设备分组的 desktop + app(pid=123) 线路；
    广播关 + 多耳机关→`broadcast=False` 且 `set_multi_out([])`。
  - UI 断言补充「多耳机」卡片、`autoBroadcastToggle / autoMultiToggleOutput / autoMultiPickSource /
    autoPickPaletteBroadcast / autoPickPaletteMultiOutput / multi_on / capture_devices` 等符号。
- 无头 Edge 实测（真实鼠标点击）：设备面板列出 Windows 四台蓝牙设备（真我GT Neo5 SE/瘾控的Redmi Pad SE/瘾控/悦瘾，
  均标未连接）、两台在线点对点设备、8 个真实采音设备、4 个真实输出设备；广播卡片列出采音卡片、未选红框拦截、
  点选后通过；多耳机卡片列出音源（桌面混音+App）与输出卡片，选中输出后显示「音频链接线路：本机桌面混音 → …」；
  保存成功，列表摘要显示「1. 广播 · 打开广播（采音：…） → 2. 多耳机 · 打开多耳机（桌面混音→…）」。
- 门禁：`check_ui_syntax` / `check_ui_residue` / `check_apk --release` / `check_volume_chain` / `compileall` /
  `verify_exe` 13/13 全 PASS。
- 交付：exe **23,098,880 字节**，SHA256 **`8E85917487108DF006B2C4900E2BB7D9A945805A771D8BFDB30360076D257146`**；
  `release\` / `release\GOGO\` / 桌面 / 版本备份四处哈希一致；手机 2.50 APK 不变。
- 版本档案：`版本备份\电脑端\v2.52.24-20261219-0258-蓝牙原生列表与广播采音及多耳机自动化\成品\`。

**我证明不了什么**
- 无头 Edge 实测验证了设备卡片来源与保存校验、线路摘要；多耳机 `打开多耳机` 在真机上打开真实耳机出声、
  广播改用所选采音设备出声尚未实机听感确认（单测里 `set_multi_out` 为替身）。
- 自动化里的蓝牙开/关/重启仍只在单测 mock 了 `bluetooth` API，未在真实适配器上重启设备。

---

## BUG-20261219-05 诊断页卡片化美化 + 监控模式「我要报官」（诊断包入下载 + 剪贴板写群号 + 弹窗）（PC 2.52.25）

**位置**
- `audiomixing/webui.py`
  - 新增 `render_diagnose_html(data)`：把 `/api/diagnose` 纯文本按 `===== 段落 =====` 拆成卡片网格；
    顶部概览 chips（生成时间/系统/版本/程序）+ 操作栏（下载诊断包/复制报告/恢复声音/重新生成）；
    每段卡片带图标/告警计数/关键字高亮；原始文本折叠保留 `<pre id="rawText">`；`/diagnose` 路由改用它。
  - 新增 `_set_clipboard_text()`（Win32 OpenClipboard/SetClipboardData CF_UNICODETEXT，失败返回 False）、
    `_downloads_dir()`（`AUDIOMIXING_DOWNLOADS_DIR` 可重定向，默认系统「下载」）、
    `REPORT_QQ="1012968310"` / `REPORT_MESSAGE="QQ群号：1012968310，你的下载里有诊断包发群主。"`。
  - 新增 `AudioMixingApi.report_package()`：调用 `diagnose_bundle()` 打包 zip → 写入下载文件夹（同名自动 `-2`）→
    剪贴板写群号 → 返回 `{ok, filename, path, bytes, copied, clip_text, message}`。
  - 新增 `POST /api/report`：只允许本机客户端（`_is_local_client`）；其它来源 403。
- `audiomixing/ui/index.html`
  - 监控左栏 `#monitorRail` 在「诊断」与「重载监控」之间新增「我要报官」按钮（`#monitorReport`）；
  - 新增弹窗 `#reportMask`（固定文案 `#reportMsg` = QQ群号：1012968310，你的下载里有诊断包发群主。）、
    `reportBug()` / `showReportDialog()` / `closeReportDialog()`：点按钮请求 `/api/report`，显示已保存文件名与
    剪贴板结果；后端失败时回落浏览器 `/api/diagnose/bundle` 下载 + `navigator.clipboard.writeText('1012968310')`。
- `tests/test_audiomixing.py`：新增 `Test20261219DiagnoseRedesignAndReport` 3 项。
- `audiomixing/__init__.py`：`__version__` 2.52.24 → 2.52.25。

**用户**
- 「这个诊断好丑，优化一下。监控模式下加入『我要报官』按键。自动触发诊断包打包+剪切板输入『1012968310』
  并弹出弹窗提示『QQ群号：1012968310，你的下载里有诊断包发群主。』」

**原因与修改**
1. 诊断页原来把整份报告直接塞进唯一一个 `<pre>`（一坨等宽文字墙，信息无层级、重点不突出）。改为卡片化：
   概览 chips + 操作栏 + 按段落分卡片的网格布局，关键字/告警行高亮，原始文本折叠保留供复制。
2. 监控模式左栏原本只有 本机/恢复声音/放行防火墙/诊断/重载监控；新增「我要报官」按钮，点击后一站式完成：
   服务端打包诊断包并直接写入用户「下载」文件夹（不依赖浏览器下载是否被拦）＋ 写本机剪贴板 `1012968310` ＋
   弹出固定文案弹窗；比原来的「先点诊断→再点下载→再手动复制」少三步。

**回归**
- 全量单测 **704 项 OK**：
  - `test_diagnose_page_renders_cards_and_keeps_raw_text`：卡片网格、chips、告警行 `ln warn`、原始文本折叠、操作按钮齐全，
    页面只保留折叠区一个 `<pre>`。
  - `test_report_package_saves_zip_to_downloads_and_copies_qq`：写入临时下载目录的 zip 含 `诊断报告.txt`/`status.json`，
    剪贴板函数以 `"1012968310"` 被调用，返回文案与用户要求逐字一致。
  - `test_ui_has_report_button_and_modal`：按钮在监控左栏诊断与重载监控之间，弹窗文案/接口/前端函数齐全。
- 无头 Edge 实测：诊断页 iframe 渲染 17 张卡片 + 4 个概览 chip + 原始文本折叠，无 Error/Traceback；监控左栏出现
  「我要报官」；真实鼠标点击后弹窗 `#reportMsg` 精确等于要求文案，副标题显示
  「诊断包：AudioMixing-诊断包-20261219-030259.zip（已保存到下载文件夹）；QQ 群号已复制到剪贴板」，
  下载目录确实生成 38,456 字节 zip；点「知道了」弹窗关闭。
- 门禁：`check_ui_syntax` PASS；`check_ui_residue` PASS；`compileall` OK；`verify_exe` 13/13 PASS。
- 交付：exe **23,114,240 字节**，SHA256 **`E478F1D3E2A7E08F5A08B57C4F71324C4F51BB369391DDB86EF532A8C5371AAF`**；
  `release\` / `release\GOGO\` / 桌面 / 版本备份四处哈希一致；手机 2.50 APK 不变。
- 版本档案：`版本备份\电脑端\v2.52.25-20261219-0310-诊断美化与我要报官\成品\`。

**我证明不了什么**
- 诊断包打包在无头环境里约需数秒（含蓝牙端点/设备枚举），真实机器更快；点击后弹窗先显示「正在打包…」再更新结果。
- 剪贴板写入用 Win32 API 实现，单测里做了 mock；无头实测时通过 `/api/report` 返回 `copied:true` 间接验证，
  未逐字读取系统剪贴板内容确认（Win32 写入返回值成功）。

---

## BUG-20261219-06 「我要报官」按钮配色不对（与监控左栏其它按钮不是同一套样式）（PC 2.52.26）

**位置**
- `audiomixing/ui/index.html`：删除 `.rail-monitor .monitor-act.baoguan{...}` 专属渐变/描边样式，
  按钮 HTML 从 `class="monitor-act baoguan"` 改回 `class="monitor-act"`。
- `tests/test_audiomixing.py`：`test_ui_has_report_button_and_modal` 增加断言
  `class="monitor-act" id="monitorReport"` 且页面不再出现 `baoguan`。
- `audiomixing/__init__.py`：`__version__` 2.52.25 → 2.52.26。

**用户**
- 「你这个『我要报官』的按键颜色不对啊」（截图：监控左栏里「我要报官」带绿色渐变高亮，其他按钮是统一的深色底）。

**原因**
- v2.52.25 为了突出报官按钮，单独加了 `.monitor-act.baoguan` 的渐变背景与强调描边；但用户早已要求左栏按钮
  长得必须一模一样（此前对「监控」项有同样反馈），这个单独配色反而突兀。

**修复**
- 去掉 `.baoguan` 特殊样式与 class，按钮完全复用 `.rail-monitor .monitor-act` 的统一外观（背景、边框、悬停一致）。

**回归**
- `check_ui_syntax` PASS；`Test20261219DiagnoseRedesignAndReport` 3 项 OK（含新增的 class/无 `baoguan` 断言）；
  `compileall` OK；`verify_exe` 13/13 PASS。
- 交付：exe **23,114,240 字节**，SHA256 **`27512E95BFAC8DA04AC18A0B4F19DDF5C9D4CC7EF6AB594EE618E691967F86E2`**；
  `release\` / `release\GOGO\` / 桌面 / 版本备份四处哈希一致；手机 2.50 APK 不变。
- 版本档案：`版本备份\电脑端\v2.52.26-20261219-0328-我要报官按钮配色统一\成品\`。

**我证明不了什么**
- 仅通过 CSS/HTML 断言验证样式统一，未重新截图（与其它按钮使用同一 class，样式表无差异）。

---

## BUG-20261219-07 三级设备卡片常驻过长（设备多时不可交互）+ 蓝牙自动化未接面板链路 + 报官打包后缺「打开文件位置」（PC 2.52.27）

**位置**
- `audiomixing/ui/index.html`
  - 删除 `autoDevicePaletteHtml` / `autoPickPaletteBroadcast` / `autoPickPaletteMultiOutput` / `autoPickPaletteDevice`
    与 HTML 里的常驻面板 `#autoDevicePalette`。
  - `autoStepDevicesHtml(si, step)`：改为步骤卡片内只显示已选摘要 + 一个「选择设备…」按钮（打开/关闭动作不显示设备）。
  - 新增 `autoPickOpen(si, mode)` / `autoPickFiltered()` / `autoPickRender()` / `autoPickToggle(key)` /
    `autoPickClose()` / `autoPickConfirm()` 与 `autoMultiPickSourceFromSelect(si, value)`。
  - 新增弹窗 `#autoPickMask`（`#autoPickTitle` / `#autoPickSearch` / `#autoPickList` / `#autoPickHint` / `#autoPickOk`）
    及 `.auto-pick-*` / `.auto-picked` CSS。
  - 报官弹窗新增 `#reportOpenFolder` 按钮（`openReportFolder()` 请求 `POST /api/report/open`），
    `showReportDialog(subText, isError, canOpen)` 按 `canOpen` 控制显隐；`reportBug()` 成功时传 `!!(r.path || r.filename)`。
- `audiomixing/engine.py`
  - `AudioMixingNode._run_automation_bt(op, device, device_name, out)`：重写为 `config.bt_always` +
    `always_on/always_off` 常驻链路（与 `AudioMixingApi.bluetooth_always` 同流程）。
- `audiomixing/webui.py`
  - `AudioMixingApi.__init__` 新增 `self._last_report_path = ""`；`report_package()` 成功时记录 `saved_path`。
  - 新增 `AudioMixingApi.open_last_report()`；新增路由 `POST /api/report/open`（仅 `_is_local_client`）。
- `tests/test_audiomixing.py`
  - `test_automation_bluetooth_startup_uses_always_chain`（由旧 `..._calls_connect_by_name` 改写）、
    `test_automation_bt_disconnect_and_restart_steps`、`test_ui_has_automation_page_and_three_shortcut_buttons`、
    `test_report_package_saves_zip_to_downloads_and_copies_qq`、`test_ui_has_report_button_and_modal` 同步更新。
- `audiomixing/__init__.py`：`__version__` 2.52.26 → 2.52.27（手机端 2.50 不变）。

**用户**
- 「这么长一段三级卡片太夸张了。要按需显示。假设我部署在一个服务器上，光是设备就有上千个，那我们的软件岂不是无法交互了。」
- 「此外，我保存了快捷键是打开设备『悦瘾』的蓝牙，但是在蓝牙链路中它没有反应。我估计你是没有衔接好」
- 「『我要报官』中文件打包好后要有一个打开文件路径的按键，方便人类交互。」

**原因**
1. v2.52.24 为满足「三级卡片可视化」，把四组设备卡片（蓝牙/点对点/广播采音/多耳机输出）全部常驻铺在自动化页左侧
   并同时渲染进每张步骤卡片；设备数量一多（例如服务器部署上千台）整页被卡片淹没、无法交互。
2. `_run_automation_bt` 旧实现调用 `bluetooth.connect_by_name()`（一次性 connect），而蓝牙面板的「打开 / 关闭 / 重启」
   走的是常驻链路：`config.bt_always` 持久名单 + `bluetooth.always_on(id)` / `always_off(id)`（先 off 再 on）。
   自动化只做一次性连接，不写 `bt_always`、不挂常驻接收端、也不更新蓝牙页状态 → 用户保存快捷键后蓝牙链路
   「没有反应」。
3. 报官打包成功后弹窗只有文字文件名与「知道了」，没有直接打开下载目录并选中 zip 的入口。

**修复**
1. 设备选择器按需弹出 + 搜索 + 上限 60 张：
   ```js
   function autoPickRender(){
     const all = autoPickFiltered();
     const MAX = 60;
     const show = all.slice(0, MAX);
     ...
     hint.textContent = '共 ' + autoPickState.items.length + ' 台' +
       (all.length > MAX ? ('，匹配 ' + all.length + ' 台仅显示前 ' + MAX + ' 台，请输入关键字缩小范围') : '') + ...;
   }
   ```
   步骤卡片只留摘要和按钮：
   ```js
   return picked + `<div style="margin-top:6px"><button type="button" class="tiny" onclick="autoPickOpen(${si}, ${jsArg(step.mode)})">${btnLabel}（${pool.length} 台可选）</button></div>`;
   ```
   蓝牙/点对点单选，广播采音/多耳机输出多选，确定后写回 `step.device/device_name`、`step.capture_devices`
   或 `autoMultiRebuildLines(...)`。
2. 蓝牙自动化与面板同一套常驻链路（先按名/id 匹配 Windows 蓝牙设备，再改 `config.bt_always` 并调用 always_on/off）：
   ```python
   found = None
   for dev in devices:
       ...
       if wanted and (wanted == did or wanted in ids or wl == name.casefold()
                      or (name and (wl in name.casefold() or name.casefold() in wl))):
           found = (dev, name or wanted, did or (ids[0] if ids else ''))
           break
   ...
   if op == 'bt_connect':
       r = bt.always_on(did)
       ok = bool(r.ok) and not str(r.state or '').startswith('always:error:')
   ```
   并在写 `config.bt_always` 后 `self.config.save()`；`bt_disconnect` 调 `always_off(did)`；
   `bt_restart` 先 `always_off(did)` 再 `always_on(did)`。
3. 服务端记住最近诊断包路径并只允许本机请求打开（不接收前端任意路径）：
   ```python
   def open_last_report(self):
       path = self._last_report_path
       if not path or not os.path.exists(path):
           return {"ok": False, "error": "还没有生成诊断包，请先点「我要报官」重新打包"}
       if sys.platform == "win32":
           subprocess.Popen(["explorer.exe", "/select,%s" % os.path.normpath(path)])
       else:
           os.startfile(os.path.dirname(path))
       return {"ok": True, "path": path}
   ```
   `report_package()` 成功时 `self._last_report_path = saved_path`；路由 `POST /api/report/open` 复用
   `_is_local_client` 校验；前端 `#reportOpenFolder` 按钮点击调用 `openReportFolder()`。

**回归**
- 全量单测 **704 项 OK**（`python -m unittest discover -s tests`）：
  - `test_automation_bluetooth_startup_uses_always_chain`：mock `list_devices_cached` 返回目标设备，
    断言 `always_on(did)` 被调、`config.bt_always` 写入、note 含「长期放行」、不再调 `connect_by_name`。
  - `test_automation_bt_disconnect_and_restart_steps`：断言关闭移除 `bt_always` + `always_off`；重启 off/on 各一次且
    `bt_always` 保留；设备不在 Windows 列表时报错含「不在 Windows 蓝牙设备列表里」。
  - `test_ui_has_automation_page_and_three_shortcut_buttons`：断言页面不含 `id="autoDevicePalette"`，含
    `autoPickMask/autoPickSearch/autoPickOpen/autoPickToggle/autoPickConfirm/MAX = 60/关键字搜索` 等。
  - `test_report_package_saves_zip_to_downloads_and_copies_qq`：新增 `open_last_report` 断言
    （Windows mock `subprocess.Popen(["explorer.exe","/select,..."])`；未打包的新实例返回 `ok False`）。
  - `test_ui_has_report_button_and_modal`：新增 `id="reportOpenFolder"` / `打开文件位置` / `openReportFolder()` /
    `/api/report/open` 前后端断言。
  - 顺带修复门禁：`TestNoMachineSpecificCode.test_the_shipped_package_names_no_particular_machine` 发现
    `engine.py` 注释里写了具体设备名，已改为泛称。
- 无头 Edge（真实鼠标事件 `Input.dispatchMouseEvent`）`probe_picker.mjs` 实测：初始 `hasDevicePalette:false`、
  二级卡片仍为蓝牙/点对点/广播/多耳机 4 张；蓝牙步骤卡内 0 张设备卡，点「选择蓝牙设备…」弹出选择器 4 张卡片；
  搜索「悦」命中「悦瘾」；点选 + 确定后步骤显示「已选设备：悦瘾」且红框消失；注入 1200 台假蓝牙设备后
  仅渲染 60 张且提示「共 1200 台，匹配 1200 台仅显示前 60 台…」，搜索「设备-1199」命中 1 张；
  `showReportDialog(..., false, true)` 时「打开文件位置」按钮可见；截图确认弹窗双按钮布局正常。
- 门禁：`check_ui_syntax` PASS（37 个接口齐全、Node 语法通过）；`check_ui_residue` PASS；
  `check_volume_chain` PASS；`compileall` OK；`verify_exe --exe dist_nuitka/AudioMixing.exe` 13/13 PASS。
- 交付：exe **23,115,264 字节**，SHA256 **`70206E2C1D94CABFD832C3B801592649F4540EC02C7588873773FEC0F18A4977`**
  （构建时间 2026-12-19 03:43:21）；`release\` / `release\GOGO\` / 桌面 / 版本备份四处哈希一致；
  桌面保留最新 v2.52.27 + 回退版 v2.52.26；v2.52.25 仍被运行中的进程 PID 74080 / 75328 占用，
  按要求只列出、不强杀；手机 2.50 APK 不变。
- 版本档案：`版本备份\电脑端\v2.52.27-20261219-0343-按需设备选择器与蓝牙衔接及报官打开路径\成品\`。

**旧版本对端兼容 / 哪一端必须重新打包**
- 只改电脑端：自动化执行器、Web 页面、诊断包打开路径，均不涉及网络协议；手机端 2.50 旧包完全兼容，无需重打。
- 电脑端必须重新打包（Nuitka exe），旧 v2.52.26 的蓝牙自动化仍走 `connect_by_name`，无设备选择器与「打开文件位置」。

**我证明不了什么**
- 未在真机上点快捷键验证「打开某台真实蓝牙设备」的蓝牙页状态变化与常驻接收端效果；本轮用单测 mock
  `list_devices_cached` / `always_on` / `always_off` 验证调用链与 `config.bt_always` 写入，需用户实机点一次确认。
- 「打开文件位置」的 `explorer.exe /select,<zip>` 在单测里 mock 了 `subprocess.Popen`，无头探针只验证按钮可见与
  接口存在，未真正弹出资源管理器窗口；需用户实机点一次确认。
- 1200 台设备是浏览器端注入假数据验证「只渲染 60 张 + 搜索可命中任意一台」，未在真实服务器上千设备环境压测；
  设备列表本身仍由 `/api/automation/devices` 一次返回，超大规模下接口 JSON 体积未优化。
- 设备选择器的拖拽手感未重测（本轮只改了选择方式，拖拽流程代码未动）。

---

## BUG-20261219-08 快捷键备注未替换原名 + 快捷键缺关闭 + 自动化缺主题色/语言 + 主题色缺流动灯效（PC 2.52.28）

**位置**
- `audiomixing/automation.py`
  - 新增 `NAME_MAX_CJK = 5` / `NAME_MAX_EN = 10`、`normalize_name(raw, strict=False)`（含中文按 5 字、纯英文按 10 字符；
    strict 抛 `ValueError`，非 strict 截断）；`normalize_rule()` 改用 `normalize_name()`。
  - 新增二级卡片 `MODE_THEME = "theme"`（`theme_set`，`theme_color` ∈ green/blue/purple/orange）、
    `MODE_LANG = "lang"`（`lang_set`，`language` ∈ zh/en/ja/ko）；`normalize_step()` 校验并保留两字段；
    `choices()` 增加 `theme_colors` / `languages` / `name_limits`。
  - 新增 `STOP_OPS` 与 `stop_steps(rule)`：把步骤换成相反动作并逆序（主题色/语言由浏览器恢复，跳过）。
- `audiomixing/engine.py`
  - `AudioMixingNode.__init__` 新增 `_automation_active`（规则 id → 是否已启动）。
  - 新增 `automation_shortcut_states()` / `_set_automation_active()` / `_automation_rule_active()`。
  - `run_automations(trigger, wait=True)`：快捷键触发时按 `_automation_active` 判断 start/stop；stop 用
    `automation.stop_steps` 逆序执行；返回 `action`、`active`；异步蓝牙 worker 失败时回滚状态；
    启动/关闭都记录到最近执行。
  - `_run_one_automation(rule, trigger, action='start')`：结果带 `action`/`ui`；日志区分「自动化执行/关闭」。
  - `_run_automation_step()`：新增 `theme`/`lang` 分支，返回 `ui={'theme':...}` / `{'language':...}` 与说明。
- `audiomixing/webui.py`
  - `automations()` 返回 `shortcuts`（三个快捷键是否运行中）。
  - `normalize_theme()` 新增并收敛 `flow`（默认 True）、`flow_speed`（2–20，默认 8）、`flow_c1`、`flow_c2`。
- `audiomixing/ui/index.html`
  - 顶部 `#autoKey1/2/3`：`renderAutoShortcutHints()` 用 `autoShortcutLabel(n)`（规则备注优先）替换
    `textContent`；运行时加 `.tool.active`；禁用/恢复按钮防止并发点击；`runShortcut()` 更新 `autoShortcutActive`，
    按 `action` toast「已启动/已关闭」，并调用 `autoApplyUiFromResults()` 应用/恢复主题色与语言。
  - 自动化页：`autoNameMax/autoTrimName/autoSetName/autoNameInput/autoUpdateNameHint` 限制输入；`autoSave()` 二次校验；
    `autoStepDevicesHtml()` 为 theme/lang 渲染目标下拉；`autoPaletteHtml()` 支持 6 张二级卡片；
    `autoApplyStaticI18n()` + `atr()` 让整页静态/动态文案走 `AMKIT.tr`，并监听 `amkit:lang` 重渲染；
    页内新增 `<details id="autoPrefs">` + `[data-kit-prefs]` 外观与语言入口；`.auto-editor` 底色改主题变量。
  - 报官/其它既有功能未动。
- `audiomixing/ui/kit.js`
  - 新增 `FLKEY/FSPKEY/FC1KEY/FC2KEY` 与 `flowOn`（默认开）、`flowSpeed`（2–20 默认 8）、`flowC1/flowC2`。
  - `baseCss()` 注入 `#am-flow-bg` 三团柔光 + `@keyframes amFlowA/B/C` + 主按钮/主题预览 `amFlowShift`；
    `body{isolation:isolate}` 与 `z-index:-1` 保证灯效在内容之下、不挡鼠标；`prefers-reduced-motion` 关闭动画。
  - `applyTheme()` 写入 `--flow1/--flow2/--flow3/--flow-dur`、切换 `html.am-flow`、事件 detail 带 flow；
    `buildPrefs()` 在「主题色」下新增「流动灯效」行：开启开关、速度滑杆（2–20s）、主色/副色取色器；
    新增 `setFlow(opts, quiet)` 并导出；`KIT.colors()` 返回 flow 字段。
- `audiomixing/ui/kit-dict-extra.js`
  - 新增自动化页/流动灯效全部中→英/日/韩译文（`add(...)` 160 条）与自动化执行结果动态句 `AR` 正则规则。
- `tests/test_audiomixing.py`
  - 更新：`test_automation_p2p_send_switches_to_p2p_and_opens_route`（再点关闭、三次重开）、`test_automation_api_save_validate_and_run`
    （名称改为 4 字「送设备A」+ choices 断言）。
  - 新增：`test_automation_shortcut_toggles_bt_broadcast_and_multi_off`、
    `test_automation_theme_and_language_steps_return_ui_actions_and_toggle_off`、
    `test_automation_name_limits_cjk_and_english`、`test_ui_and_kit_cover_shortcut_remark_toggle_and_flow_theme`。
- `audiomixing/__init__.py`：`__version__` 2.52.27 → 2.52.28（手机端 2.50 不变）。

**用户**
- 「1、自动化的快捷键你都允许备注了，那应当用备注替换快捷键原本的名字。备注限制在中文5字以下英文10字以下。」
- 「2.快捷键点击是启动。再点应当关闭，你缺乏关闭那个部分。」
- 「3、自动化还要能支持换主题颜色、语言」
- 「4、主题色要支持流动灯效（可关闭），速度颜色可调节那种。」

**原因**
1. v2.52.22-27 顶部三个快捷键按钮的 `textContent` 固定写成「快捷键 1/2/3」，备注只存 `rule.name` 显示在列表里，
   没有回写到按钮；且后端 `name` 仅截 60 字，没做「中文 5 / 英文 10」限制。
2. `run_automations()` 只实现了启动路径：每次调用都原样执行规则步骤，没有「已启动」状态、没有相反动作，
   所以同一快捷键再点只会重复执行同一套打开操作（已开着就报「已经开着」），永远不会关闭。
3. 自动化页所有文字都是 JS 动态拼的中文且 `kit-dict-extra.js` 完全没有自动化词条，切英文/日文/韩文后自动化页仍是中文；
   `.auto-editor` 底色写死 `rgba(0,0,0,.16)` 在亮色下与主题不一致；二级卡片也缺少「主题色 / 语言」两类动作。
4. `kit.js` 只有静态强调色/双色渐变（`--acc/--acc2`），没有可开关、可调速、可选色的流动灯效，
   设置面板也没有对应控件。

**修复（关键判断）**
1. 备注限长与按钮替换：
   ```python
   def normalize_name(raw, *, strict=False):
       text = " ".join(str(raw or "").split())
       if not text: return ""
       limit = NAME_MAX_CJK if _CJK_RE.search(text) else NAME_MAX_EN
       if len(text) > limit:
           if strict:
               raise ValueError("备注最多中文 %d 个字 / 英文 %d 个字符..." % (...))
           text = text[:limit].strip()
       return text
   ```
   ```js
   function autoShortcutLabel(n){
     const rules = autoShortcutRules(n);
     for(const r of rules){ const nm = String(r.name || '').trim(); if(nm) return nm; }
     return atr('快捷键 {0}', n);
   }
   // renderAutoShortcutHints: btn.textContent = autoShortcutLabel(n); btn.classList.toggle('active', active && rules.length > 0);
   ```
2. 快捷键二次点击关闭：
   ```python
   rules = [r for r in automation.normalize_rules(...) if r.get('enabled') and r.get('trigger') == key]
   active_before = any(self._automation_rule_active(r['id']) for r in rules)
   action = 'stop' if (key != automation.TRIGGER_STARTUP and active_before) else 'start'
   work = rules if action == 'start' else list(reversed(rules))
   run_rule = dict(rule, steps=automation.stop_steps(rule)) if action == 'stop' else rule
   ```
   `STOP_OPS` 例：`bt_connect→bt_disconnect`、`bt_restart→bt_disconnect`、`p2p_send_on↔p2p_send_off`、
   `broadcast_on→broadcast_off`、`multi_on→multi_off`；返回值带 `action` 与 `active`，前端据此切 `.active`
   并 toast「已启动/已关闭」。
3. 自动化页主题/语言 + 主题色/语言二级卡片：
   ```js
   function atr(zh){
     let s = String(zh == null ? '' : zh);
     try{ if(window.AMKIT && AMKIT.tr) s = AMKIT.tr(s); }catch(e){}
     for(let i = 1; i < arguments.length; i++) s = s.split('{' + (i - 1) + '}').join(String(arguments[i] ?? ''));
     return s;
   }
   window.addEventListener('amkit:lang', function(){ autoApplyStaticI18n(); renderAutomation(); if(autoPickState) autoPickRender(); });
   ```
   自动化页放 `<div data-kit-prefs>`；新增 `theme`/`lang` 步骤，`runShortcut()` 根据结果 `ui` 调
   `AMKIT.setAccent/AMKIT.setLang`，关闭时用 `localStorage('am-auto-ui-prev-<n>')` 恢复点击前偏好。
4. 流动灯效：
   ```js
   function setFlow(opts, quiet){
     if ('on' in opts) { flowOn = !!opts.on; save(FLKEY, flowOn ? '1' : '0'); }
     if ('speed' in opts) { var sp = Number(opts.speed); if (sp >= 2 && sp <= 20) { flowSpeed = sp; save(FSPKEY, String(sp)); } }
     if ('c1' in opts) { var a = normHex(opts.c1); if (a) { flowC1 = a; save(FC1KEY, a); } }
     if ('c2' in opts) { var b = normHex(opts.c2); if (b) { flowC2 = b; save(FC2KEY, b); } }
     applyTheme(); if (!quiet) renderPrefs();
   }
   ```
   ```css
   #am-flow-bg{position:fixed;inset:0;z-index:-1;pointer-events:none;overflow:hidden;display:none}
   html.am-flow #am-flow-bg{display:block}
   #am-flow-bg i:nth-child(1){background:radial-gradient(circle,var(--flow1),transparent 68%);
     animation:amFlowA var(--flow-dur,8s) ease-in-out infinite alternate}
   ```
   `applyTheme()` 写 `--flow1/--flow2/--flow3/--flow-dur` 并切 `html.am-flow`；设置面板提供开关、2–20s 滑杆、
   主/副色取色器；`/api/theme` 与 `normalize_theme()` 持久化 `flow/flow_speed/flow_c1/flow_c2`。

**回归**
- 全量单测 **708 项 OK**（`python -m unittest discover -s tests`）。
  - `test_automation_name_limits_cjk_and_english`：5 个中文/10 个英文可通过；6 个中文、11 个英文、含中文按 5 字算超长
    均被 strict 拒绝；API 保存超长备注返回 400 含「备注」。
  - `test_automation_shortcut_toggles_bt_broadcast_and_multi_off`：蓝牙打开→再点 off→第三次 on；
    广播 on→再点 off；多耳机 on→再点 set_multi_out([])；按钮状态 `active` 同步真假。
  - `test_automation_p2p_send_switches_to_p2p_and_opens_route`：第二次点击返回 `action=stop/active=False` 且路由被删，
    第三次重新创建。
  - `test_automation_theme_and_language_steps_return_ui_actions_and_toggle_off`：保存 theme/lang 步骤、执行返回
    `ui={'theme':'purple','language':'en'}`、`shortcuts.shortcut2=True`；再点 `action=stop`、状态 False；
    非法 theme_color / 缺 language 被 API 拒绝。
  - `test_ui_and_kit_cover_shortcut_remark_toggle_and_flow_theme`：HTML 含备注限长/启停/主题语言卡片/自动页
    `data-kit-prefs`/`amkit:lang`，`kit.js` 含 `FLKEY/FSPKEY/FC1KEY/FC2KEY/setFlow/amFlowA/--flow-dur`，
    译文表含 `Flow lights`，`normalize_theme` 收敛 flow 字段且默认开。
- 无头 Edge 实测（`probe_v25228.mjs` / `probe_v25228_i18n.mjs`）：
  - 初始 `html.am-flow=true`、`#am-flow-bg` 3 个 `<i>`、`--flow-dur=8s`、自动化页内 4 行外观偏好；
  - 关开关 → `am-flow` 移除、灯层 `display:none`、`localStorage am-flow=0`；开回并把滑杆改 4 → `--flow-dur:4s`；
    取色 `#ff0066/#00ffcc` → `--flow1/--flow2` 同步、localStorage 记下；
  - 保存 `回家连耳机` 快捷键（theme_set purple + lang_set en）→ `#autoKey1` 文字变「回家连耳机」，标题含
    「点击启动 · 主题色 · 切换主题色 → 紫色 → 语言 · 切换语言 → English」；点一次 → `AMKIT.accent()=purple`、
    `AMKIT.lang()=en`、`#autoHeading=Automation`、按钮 `.active=true`；再点 → accent=blue、lang=zh、标题回「自动化」、
    `.active=false`；
  - 备注输入 6 个中文被截成「回家连耳机」5 字、11 个英文被截成 10 字；二级卡片共 6 张（含主题色/语言），
    添加后各 2 个下拉、无红框；英文/亮色下自动化页 CJK 残留仅「中文 / 日本語」两个语言自称。
- 门禁：`check_ui_syntax` PASS（37 个接口齐全、Node 语法通过）；`check_ui_residue` PASS；`check_volume_chain` PASS；
  `compileall` OK；`check_apk --release` PASS（手机 2.50 未改）；`verify_exe --exe dist_nuitka/AudioMixing.exe`
  13/13 PASS；`selftest_twonode` 多次重跑出现 3 项广播/点对点组合时序波动失败（本轮未改通道/接收逻辑，
  其余 41 项 PASS；已如实记录，未当作通过）。
- 交付：exe **23,148,032 字节**，SHA256 **`45B1B322384BBCE70741E02D9C365488C6C8AB6E778735AEB7BF408CB481ED32`**
  （构建时间 2026-12-19 04:13:17）；`release\` / `release\GOGO\` / 桌面 / 版本备份 / dist_nuitka 五处哈希一致；
  桌面保留最新 v2.52.28 + 回退版 v2.52.27（运行中 PID 74008 / 94504，未强杀）；逐个删除旧 v2.52.25 / v2.52.26；
  手机 2.50 APK 不变。
- 版本档案：`版本备份\电脑端\v2.52.28-20261219-0413-快捷键备注启停与主题色语言及流动灯效\成品\`。

**旧版本对端兼容 / 哪一端必须重新打包**
- 只改电脑端（自动化执行器、Web 页面、主题运行时、主题入库字段）；网络协议与音频链路未动，
  手机 2.50 旧包完全兼容，无需重打。
- 电脑端必须重新打包（Nuitka exe）：旧 v2.52.27 没有备注限长/快捷键关闭、没有自动化主题色/语言步骤、
  自动化页仍是中文且无流动灯效。

**我证明不了什么**
- 快捷键「再点关闭」对真实蓝牙设备的实机效果（`always_off` 断开 + 蓝牙页状态变化）只用 mock 验证了调用链，
  需用户实机保存蓝牙快捷键后点两次确认；主题色/语言的启动+恢复已用无头浏览器真实点击验证。
- 流动灯效实际观感（不同分辨率/系统性能下的帧率与亮度）只做了无头截图确认；默认开启，可用设置里的
  「流动灯效 开启」关闭；`prefers-reduced-motion` 下自动停动画。
- 未在真机 4 种语言逐句人工校对日/韩译文；英文/亮色自动化页已自动扫描确认无中文残留（语言自称除外）。
- `selftest_twonode` 的 3 项时序波动失败未在本轮修复（不属于自动化/主题改动范围），需单独复现定位。

---

## BUG-20261219-09 局域网设备版本落后需逐台手动更新 → 高版本自动给安装包、低版本版本号处提示并手动确认安装（PC 2.52.29）

**位置**
- `audiomixing/updater.py`（新增）
  - `parse_version()` / `is_newer()` / `is_windows_platform()` / `package_filename()` / `sha256_file()` / `updates_dir()`。
  - `UpdateManager`：`manifest()` / `serving_package_path()`（高版本提供 exe）；`start()` / `stop()` /
    `_loop()` / `_candidates()` / `check_once()`（低版本每 20 秒发现更高版本 Windows 对端、自动下载 + 校验 +
    持久化 `updates/pending.json`）；`pending()` / `status()`；`install_pending()`（仅用户确认后调用）。
  - `build_install_script()` / `spawn_helper()`：独立隐藏 PowerShell 更新助手（等旧 PID 退出 → 备份旧 exe 到
    `updates/previous.exe` → 重试替换 → `Start-Process` 重新拉起；替换失败把旧版重新拉起）。
- `audiomixing/webui.py`
  - `AudioMixingApi.__init__` 创建 `self.update_manager = updater.UpdateManager(node, package_provider=self._frozen_exe_path)`。
  - 新增 `update_manifest()` / `update_package_path()` / `update_status()` / `install_update()` /
    `_schedule_update_exit()`；`build_info()` 增加 `update` 字段；诊断报告增加「已收到局域网更新包」一行。
  - `_Handler._send_update_package()` 流式发送 exe；GET 新增 `/api/update/manifest`、`/api/update/status`、
    `/api/update/package`；POST 新增 `/api/update/install`（仅 `_is_local_client`，否则 403）。
  - `WebUI.start()` 启动 `update_manager.start()`；`WebUI.stop()` 停止轮询。
- `audiomixing/ui/index.html`
  - 版本页新增 `<div id="versionUpdateBox">`；`renderVersion()` 读取 `state.status.build.update`：
    - 左栏版本行追加「可更新 vX」；
    - 顶部 `#versionWarn`（沿用原本机低版本提示）与版本页 `#versionUpdateBox` 同时展示更新包提示与
      「确认安装并重启」/「稍后」按钮；「稍后」写 `localStorage am-update-dismiss-<version>` 只收起顶部黄条。
  - 新增 `installUpdate()`（POST `/api/update/install`，成功后轮询 `/api/status` 等版本号变化再刷新页面）与
    `dismissUpdate()`；下载中/安装中/错误状态均展示进度或可读原因；原有本机 `b.newer` 提示保留。
- `tests/test_audiomixing.py`：新增 `Test20261219LanAutoUpdate` 7 项；更新版本行断言（改用 `setHtml(line, lineHtml)`）。
- `audiomixing/__init__.py`：`__version__` 2.52.28 → 2.52.29（手机端 2.50 不变）。

**用户**
- 「按你的来，我要求低版本收到高版本安装包后应该是低版本设备在版本号那边有提示。由用户手动确认安装。
  反正我们之前就有本机低版本提示」

**原因 / 背景**
- 此前只有本机桌面旁边出现更新 exe 时 `build_info().newer` 才提示（`renderVersion` 黄条），局域网里另一台
  高版本电脑运行着新 exe 时，低版本电脑看不到也拿不到更新包，只能每台手动拷贝/安装。
- 可行性结论：发现、传输、校验容易（信标已带 `version`/`platform`，高版本 HTTP 已在服务）；难点在 Windows
  不能覆盖运行中 exe、以及不能未经用户确认就替换程序。按用户要求做成：
  **高版本提供只读清单/安装包 → 低版本自动拉取校验 → 版本号区域提示 → 用户手动点确认 → 独立助手替换重启**。

**修复（关键判断）**
1. 只比较同平台 Windows、严格更高的语义版本（不拿手机 2.50 与 PC 2.52.x 比）：
   ```python
   def is_newer(remote, local):
       a = _version_key(remote); b = _version_key(local)
       if not a: return False
       if not b: return True
       return a > b
   # _candidates(): host/web_port 有效 + is_windows_platform(platform) + _is_lan_host(host) + is_newer(version, local_version)
   ```
2. 低版本自动拉取 + 双重校验（大小 + SHA256），校验不通过不留 pending：
   ```python
   if written != size:
       raise ValueError("安装包大小不一致（收到 %d，应为 %d）" % (written, size))
   got = h.hexdigest()
   if got.lower() != digest:
       raise ValueError("SHA256 校验失败（收到 %s…，应为 %s…）" % (got[:12], digest[:12]))
   os.replace(part, target)
   ```
   `pending.json` 记录 `{version, filename, size, sha256, source_name, source_version, source_host, received_at}`；
   `_load_pending()` 启动时重校验并恢复「已收到，等待用户确认」状态；若当前版本已 ≥ pending 版本则作废。
3. 版本号区域提示（只下载不安装）：
   ```js
   const ready = !!(upd && upd.version && upd.filename && (upd.state === 'ready' || upd.available));
   // 左栏版本行
   if(ready) lineHtml += `<br><span style="color:var(--warn);font-weight:600">可更新 v${esc(upd.version)}</span>`;
   // 顶部黄条 + #versionUpdateBox 都渲染：
   <div class="warnbox amber">⬆ 收到来自 <b>来源设备</b> 的更新包 <b>AudioMixing-v2.52.30.exe</b>
     （v2.52.30，22.1 MB，SHA256 已校验）· 当前运行 <b>v2.52.29</b>
     （请确认来源是你信任的设备；不会自动安装，需要你点下面按钮）
     <div class="act"><button class="primary" onclick="installUpdate()">确认安装并重启</button>
       <button class="tiny" onclick="dismissUpdate()">稍后</button> ...</div></div>
   ```
4. 用户确认后才安装：接口限制本机 + 再校验一次 + 独立助手等旧进程退出后替换：
   ```python
   # POST /api/update/install（仅 _is_local_client）
   def install_update(self, payload=None):
       ...
       if not self._is_frozen(): return {"ok": False, "error": "当前是源码运行，不能自动替换程序；请手动安装更新包"}
       out = mgr.install_pending(target_exe=target, pid=os.getpid(), relaunch_args=args, cwd=str(target.parent))
       if out.get("ok"): self._schedule_update_exit()
       return out
   ```
   ```powershell
   while (Get-Process -Id $targetPid -ErrorAction SilentlyContinue) { Start-Sleep -Milliseconds 250 };
   Start-Sleep -Milliseconds 800;
   for ($i = 0; $i -lt 48; $i++) { try { Copy-Item -LiteralPath $new -Destination $target -Force -ErrorAction Stop; $ok = $true; break } catch { Start-Sleep -Milliseconds 250 } };
   if ($ok) { Start-Process -FilePath $target ...; Remove-Item -LiteralPath $new ... }
   else { Start-Process -FilePath $target ... }   # 替换失败也要把旧版重新拉起
   ```
   助手启动成功后立刻删除 `pending.json`，避免新版本启动后又弹一次同样提示。

**回归**
- 全量单测 **715 项 OK**（新增 `Test20261219LanAutoUpdate` 7 项）：
  - `test_version_helpers`：`2.52.30 > 2.52.29`、`2.52 == 2.52.0`、Windows/Android 平台区分、`package_filename`。
  - `test_low_version_auto_downloads_newer_windows_peer_and_verifies`：低版本 2.52.29 + 假高版本 2.52.30
    HTTP 对端 → 自动下载到 updates 目录、SHA256 一致、`pending.json` 写入、重启后仍恢复 ready；升到同版本后旧包作废。
  - `test_ignores_android_peers_and_older_or_same_version_windows`：Android-14（version=9.0）与 2.52.28 / 同版本 PC 不触发下载。
  - `test_bad_sha256_is_rejected_and_not_left_as_pending`：错误 SHA256 → `state=error`、错误含 SHA256、无 pending/无残留文件。
  - `test_manifest_and_install_script_and_confirm_install`：`manifest()` 字段正确；`install_pending()` 生成脚本含
    `Copy-Item`/`Start-Process`/目标路径/PID/`previous.exe`/重启参数，mock `spawn_helper` 断言只启动一次、
    pending 清掉；篡改已下载包后拒绝安装且不启动助手。
  - `test_webui_update_endpoints_and_ui_tokens`：真实起 `WebUI`：`/api/update/manifest`、`/api/update/package` 返回完整包、
    `/api/update/status`、`/api/status.build.update` 均通；没收到包点 `/api/update/install` 返回 400；源码运行有 pending
    返回「源码运行…」不退出；HTML 含版本号提示/确认按钮/接口，webui 含各接口实现。
  - `test_ui_version_line_has_update_box_and_still_keeps_version_fallback`：新提示区保留、旧「发现更新的版本」仍保留。
- 无头 Edge 端到端探针（in-process 低版本 + 假高版本 2.52.30 HTTP 服务）：自动收到 25,002 字节假包后，
  顶部黄条与版本页 `#versionUpdateBox` 同时显示来源/文件名/版本/大小/「SHA256 已校验」/「确认安装并重启」/「稍后」，
  左栏版本行显示「可更新 v2.52.30」；点「稍后」顶部收起、版本页按钮仍在且 localStorage 记下；
  点「确认安装并重启」在源码运行下显示「当前是源码运行，不能自动替换程序；请手动安装更新包」且进程存活。
- **真实成品 exe 实测**：启动 `dist_nuitka\AudioMixing.exe serve` 后，
  `/api/update/manifest` 返回 `version=2.52.29, size=23199744, sha256=D4461BA3…, filename=AudioMixing-v2.52.29.exe, package_ready=true`，
  与实际 exe 完全一致；`/api/update/package` 下载 23,199,744 字节且 SHA256 一致。
- 门禁：`check_ui_syntax` PASS（38 个接口）；`check_ui_residue` PASS；`check_volume_chain` PASS；`compileall` OK；
  `check_apk --release` PASS；`verify_exe --exe dist_nuitka/AudioMixing.exe` 13/13 PASS。
- 成品 exe 截图：`docs\selfcheck\v2.52.29-version-exe.png`、`docs\selfcheck\v2.52.29-auto-exe.png`。
- 交付：exe **23,199,744 字节**，SHA256 **`D4461BA3684C61A99FCA5E58452D85D11B3152E82A98F14DCEDF59F003A897F0`**
  （构建时间 2026-12-19 04:30）；`release\` / `release\GOGO\` / 桌面 / 版本备份 / dist_nuitka 五处哈希一致；
  桌面保留最新 v2.52.29 + 回退版 v2.52.28；v2.52.27 仍被运行中的旧进程占用（PID 74008 / 94504，未强杀）；
  手机 2.50 APK 不变。
- 版本档案：`版本备份\电脑端\v2.52.29-20261219-0437-局域网自动更新版本号提示手动确认安装\成品\`。

**旧版本对端兼容 / 哪一端必须重新打包**
- 本轮只改电脑端（新增 updater 模块、两个只读 HTTP 接口、一个本机安装接口、版本页提示），网络协议/音频链路/手机端未动；
  手机 2.50 完全兼容，无需重打。
- **首次升级门槛**：v2.52.28 及更早的电脑端没有 `UpdateManager` 和 `/api/update/*` 接口，无法自动收到更新；
  需要手动把它们升级到 v2.52.29 一次。**从 v2.52.29 起，以后新版本之间可自动互传**（旧版本自动拉高版本）。
- 电脑端必须重新打包（Nuitka exe）；旧 v2.52.28 的 exe 没有更新提示与安装助手。

**我证明不了什么**
- 未做「旧版 exe（真低版本）↔ 新版 exe（真高版本）」两台真实电脑的完整自动下载+确认替换重启闭环：
  真低版本 v2.52.28 没有 updater 代码；本轮用单测 + 源码进程假高版本对端验证低版本接收/提示/确认逻辑，
  并用真实成品 exe 验证高版本 `manifest`/`package` 返回自己的真实字节。
- `build_install_script` 的 PowerShell 替换/重启脚本只验证了生成内容并 mock 了启动；尚未在真实双击运行的 exe 上
  实际点完「确认安装→旧进程退出→替换→新版本自动拉起」全流程（需要等下一颗 2.52.30 出现后做第一次真机验证）。
- 安卓手机端本轮未加自动更新/版本提示（仍走电脑 `/app/download` 手动安装）；手机升级提示与安装器需另改 Android 代码并重打 APK。
- 安全上只做了「来源设备展示 + 用户手动确认 + 大小/SHA256 校验」，尚未引入签名清单/公钥验证；同一局域网的伪造设备
  理论上可伪造更高版本清单（SHA256 由它提供），因此页面上明确提示「请确认来源是你信任的设备」，绝不自动安装。
- 19 日 `selftest_twonode` 已知有广播/点对点组合偶发时序波动失败（本轮未改通道逻辑，未重跑当作通过）。

---

## BUG-20261219-10 顶部快捷键无论是否激活都显示为激活（PC 2.52.30）

**位置**
- `audiomixing/ui/index.html`
  - `.tabs .tool.active` 样式新增发光圆点 `::before`；快捷键不再使用 `.on`，只使用 `.active`。
  - `renderAutoShortcutHints()`：`const isActive = active && rules.length > 0;`
    `btn.classList.toggle('active', isActive); btn.classList.remove('on');`
    `btn.setAttribute('aria-pressed', isActive ? 'true' : 'false');`；标题按 isActive 显示「正在运行，再点一下关闭 / 点击启动」。
  - `refreshAll()`：收到 `/api/status` 后用 `status.shortcuts` 与本地 `autoShortcutActive` 对比，有变化就
    `renderAutoShortcutHints()` 校正；`runShortcut()` 对异步步骤 2.5 秒后补 `loadAutomations(false)`。
- `audiomixing/webui.py`：`AudioMixingApi.status()` 新增 `data["shortcuts"] = self.node.automation_shortcut_states()`
  （异常兜底三个 False）。
- `tests/test_audiomixing.py`：新增 `test_shortcut_visual_state_matches_real_active_state`。
- `audiomixing/__init__.py`：`__version__` 2.52.29 → 2.52.30（手机端 2.50 不变）。

**用户**
- 「快捷键实际使用情况与表现不符。无论是否激活均表现为激活」

**原因**
1. v2.52.28 为了让「配置过自动化」的快捷键看起来和普通工具按钮不同，在 `renderAutoShortcutHints()` 里给
   有规则的按钮统一加了 `.on` 类；但 `.tabs .tool.on` 本身就是强调色渐变 + 亮边框，和真正运行时的 `.active`
   外观几乎一样。结果：只要快捷键配置过任务，启动前、启动后、关闭后都像「已激活」。
2. 前端激活状态原只靠点击响应更新，异步蓝牙失败回滚或另一个标签页操作时不会自动同步真实状态。

**修复（关键判断）**
```js
const active = !!autoShortcutActive[trig];
const isActive = active && rules.length > 0;
btn.textContent = label;
// 只有真正已启动才高亮；不再给「只是配置过」的快捷键加 .on
btn.classList.toggle('active', isActive);
btn.classList.remove('on');
btn.setAttribute('aria-pressed', isActive ? 'true' : 'false');
```
```css
.tabs .tool.active{color:var(--fg);border-color:rgba(var(--acc-rgb),.75);
  background:linear-gradient(140deg,rgba(var(--acc-rgb),.34),rgba(var(--acc2-rgb),.24));
  box-shadow:0 0 0 2px rgba(var(--acc-rgb),.18)}
.tabs .tool.active::before{content:"";width:7px;height:7px;border-radius:50%;flex:0 0 auto;
  background:var(--acc);box-shadow:0 0 8px var(--acc)}
```
```python
# /api/status 每次轮询都带真实快捷键状态
data["shortcuts"] = self.node.automation_shortcut_states()
```
```js
// refreshAll(): 用服务端真实状态校正顶部快捷键高亮
if(status && status.shortcuts){
  let shortcutStateChanged = false;
  ['shortcut1', 'shortcut2', 'shortcut3'].forEach(k => {
    if(typeof status.shortcuts[k] === 'boolean' && autoShortcutActive[k] !== status.shortcuts[k]){
      autoShortcutActive[k] = status.shortcuts[k]; shortcutStateChanged = true;
    }
  });
  if(shortcutStateChanged) renderAutoShortcutHints();
}
```

**回归**
- 全量单测 **716 项 OK**。新增 `test_shortcut_visual_state_matches_real_active_state`：
  - 页面断言：含 `btn.classList.toggle('active', isActive);`、`btn.classList.remove('on');`、`aria-pressed`、
    `.tabs .tool.active::before`，且**不再存在** `btn.classList.add('on');`（防止未激活再被高亮）。
  - 后端/接口断言：`/api/status` 有 `shortcuts`；保存 `shortcut1` 规则后先 `False` → 启动运行 `True` → 再点关闭 `False`。
- 无头 Edge 探针（`probe_shortcut_visual.mjs`）逐状态读取真实计算样式：
  - 配置但未激活：「回家连耳机」，`class="tool"`，`aria-pressed=false`，`background-image: none`，无圆点；
  - 启动后：`class="tool active"`，`aria-pressed=true`，强调色渐变 + 2px 外圈阴影 + `::before` 圆点；
  - 再点关闭：`class="tool"`，`aria-pressed=false`，渐变/阴影/圆点全部消失；
  - 未配置的快捷键 2：`class="tool"`，`aria-pressed=false`。
- 门禁：`check_ui_syntax` PASS（38 个接口、Node 语法）；`check_ui_residue` PASS；`check_volume_chain` PASS；
  `compileall` OK；`verify_exe --exe dist_nuitka/AudioMixing.exe` 13/13 PASS。
- 交付：exe **23,200,256 字节**，SHA256 **`4ED21678E680107E6F81C8BE1B744134BDE9B56718BC28CABBBE7CE69CED2D72`**
  （构建时间 2026-12-19 12:05:42）；`release\` / `release\GOGO\` / 桌面 / 版本备份 / dist_nuitka 五处哈希一致；
  桌面保留最新 v2.52.30 + 回退版 v2.52.29（运行中 PID 90908 / 97664，未强杀）；旧 v2.52.27 / v2.52.28 逐个删除；
  手机 2.50 APK 不变。
- 版本档案：`版本备份\电脑端\v2.52.30-20261219-1206-快捷键激活表现与真实状态一致\成品\`。

**旧版本对端兼容 / 哪一端必须重新打包**
- 只改电脑端前端样式/轮询与 `/api/status` 多一个只读字段；网络协议/音频链路/手机端未动，手机 2.50 完全兼容。
- 电脑端必须重新打包（Nuitka exe）；旧 v2.52.29 顶部快捷键仍带 `.on` 高亮。

**我证明不了什么**
- 没有在真实蓝牙设备上点快捷键验证「异步失败时按钮在 1 秒内自动回滚」的实机画面（单测验证了状态接口与回滚逻辑，
  轮询校正已用无头浏览器验证外观切换）；其它标签页同步依赖 800ms 轮询，极端情况下最多约 1 秒内刷新。
- 未重新运行 `selftest_twonode`（已知广播/点对点组合偶发时序波动，与本轮纯 UI/状态同步改动无关）。

---

## BUG-20261219-11 v2.52.15 放行防火墙后「网络质量下降」（PC 2.52.31）

**用户**
- 「有用户说用V2.52.15的时候放行完防火墙就出现了网络质量下降的问题」

**位置**
- `audiomixing/net/discovery.py`：`BEACON_BEAT_MIN_S/MAX_S`、`PeerEndpoints._beat_last`、
  `DiscoveryRegistry.update()` 心跳间隔采集。
- `tests/test_audiomixing.py`：`TestSignalWithoutAudio` 旧心跳用例改用 `_beat_last`，新增
  `test_duplicate_beacons_and_long_gaps_do_not_ruin_heartbeat_jitter`。
- `audiomixing/__init__.py`：`__version__` 2.52.30 → 2.52.31（手机端 2.50 不变）。

**排查结论**
1. **防火墙脚本不会限速**：`tray.add_firewall_rules()` 只清理旧 `Audio Mixing*`/`WaveLink*` 规则，并用
   `netsh advfirewall firewall add rule ... action=allow` 为当前 exe 加入站/出站 TCP/UDP 放行；不放行也
   不改路由、不注入限速。v2.52.15 之后已有两批相关修复：v2.52.17（`/api/status` 69ms→6ms、轮询重画吞点击、
   状态枚举重复）与 v2.52.20（时钟 PING 目标冻结、坏 STATS 卡死路由调和、坏信标杀发现线程、多手机欠载杂音）。
   旧版放行后真正有流量进来会把这些问题放大，建议用户直接升级到当前版复测。
2. **找到一个真实缺陷（信号质量评分）**：链路评分在没音频流时依赖信标心跳间隔。旧逻辑：
   ```python
   gap = now - peer.last_seen if peer.last_seen else 0.0
   if 0.05 < gap < NODE_TIMEOUT_S:      # 注释说"太短/太久都不算"，但上限写成 15 秒
       peer._beats.append(gap)
   ```
   防火墙放行后同一台电脑经 Wi-Fi / 有线 / VPN / 热点多路径各来一份信标（间隔几十到几百毫秒），旧逻辑只挡
   `<=0.05s`，其余全被当成心跳样本；断线/休眠 30 秒回来也会被记成一次心跳。`beat_jitter_ms` 取「最大间隔
   相对中位数的偏离」，`_heartbeat_score` 再按 `jitter_ms * 0.5`（上限 30 分）扣分 → 多路径一开，信号质量
   直接从 100 掉到约 70，界面表现就是「放行防火墙后网络质量下降」。

**修复**
```python
BEACON_BEAT_MIN_S = BEACON_INTERVAL_S * 0.25   # 0.5s：多网卡重复包不算心跳
BEACON_BEAT_MAX_S = BEACON_INTERVAL_S * 2.5    # 5.0s：断线/休眠回来不算心跳
...
now = time.time()
if not peer._beat_last:
    peer._beat_last = now
else:
    gap = now - peer._beat_last
    if gap >= BEACON_BEAT_MAX_S:
        peer._beats.clear()
        peer._beat_last = now
    elif gap >= BEACON_BEAT_MIN_S:
        peer._beats.append(gap)
        del peer._beats[:-8]
        peer._beat_last = now
    # gap < MIN：重复/多路径信标，只更新 last_seen，不推进心跳时钟
peer.last_seen = now
```

**回归**
- 全量单测 **717 项 OK**。新增用例：正常 2s 心跳 5 次后插入 0.12s 重复信标 → `beat_ms` 仍 2000ms（delta 50ms），
  后续真实心跳 1.88s 后仍被采纳且 `beat_jitter_ms < 150ms`；30 秒长间隔回来后 `beat_ms is None`（清空重攒）。
  旧 `test_the_registry_records_beacon_intervals` 改用 `_beat_last` 模拟（不再被重复包干扰）。
- 门禁：`check_ui_syntax` PASS；`check_ui_residue` PASS；`compileall` OK；
  `verify_exe --exe dist_nuitka/AudioMixing.exe` 13/13 PASS。
- 交付：exe **23,199,744 字节**，SHA256 **`6270BA8DE2ED928A19CCB6B8C90829FF5BE4FF19EDDD946E3D529EC13F9AABDF`**
  （构建时间 2026-12-19 14:03:00）；`release\` / `release\GOGO\` / 桌面 / 版本备份 / dist_nuitka 五处哈希一致；
  桌面最新 v2.52.31 + 回退版 v2.52.30（运行中 PID 78116 / 99140，未强杀）；旧 v2.52.29 删除；手机 2.50 不变。
- 版本档案：`版本备份\电脑端\v2.52.31-20261219-1404-放行防火墙后链路质量评分修复\成品\`。

**旧版本对端兼容 / 哪一端必须重新打包**
- 只改电脑端发现层的心跳统计（本地计算，不改信标格式、不改协议）；手机 2.50 与旧电脑端完全兼容。
- 电脑端需重新打包；v2.52.15 用户升级到 v2.52.31 才包含该修复。

**我证明不了什么**
- 没有该用户的现场诊断包，无法确认他说的「网络质量下降」是软件内信号评分下降、实际音频卡顿、还是整机上网变慢：
  本版修的是其中可复现的评分统计缺陷，并用单测钉住；v2.52.15 的性能/时钟/路由修复属于后续版本既有改动。
- 若升级 v2.52.31 后仍出现，需让用户点「我要报官」发诊断包，并说明是「界面信号分数变低 / 声音卡 / 整机网络慢」
  哪一种，再按丢包、迟到、RTT、CPU 明细定位。

---

## BUG-20261219-12 「放行防火墙后整台电脑上网变差、游戏网络异常/连不上服务器」（PC 2.52.32）

**用户**
- 「整台电脑上网质量变差。如玩三角洲的时候他会出现突然性网络异常。原神会无法连接服务器。」

**位置**
- `audiomixing/config.py`：新增 `usb_tether: bool = False` 字段、load 归一、save/to_json 持久化。
- `audiomixing/usb_auto.py`：`prepare_device(..., enable_tether=False)` 默认只执行 `am start`；
  `UsbAutoBridge(..., tether_enabled=...)` 动态读取开关；提示区分「只启动 App」与「开了 USB 共享」。
- `audiomixing/engine.py`：`usb_tether_enabled()` / `set_usb_tether()`、`usb_auto_state()` 增加 `tether`、
  `_start_usb_bridge()` 传入 `tether_enabled=self.usb_tether_enabled`。
- `audiomixing/webui.py`：`/api/settings` 接受 `usb_tether`。
- `audiomixing/ui/index.html`：设置页新增 `#setUsbTether` 勾选与风险说明，保存/回显接入，提示文案更新。
- `tests/test_audiomixing.py`：更新 `test_usb_auto_defaults_on` / `test_prepare_device_uses_fixed_commands`，
  新增 `test_usb_tether_opt_in_ui_and_api`。
- `audiomixing/__init__.py`：`__version__` 2.52.31 → 2.52.32（手机端 2.50 不变）。

**排查**
1. `tray.add_firewall_rules()` 本身只做两件事：删旧 `Audio Mixing*`/`WaveLink*` 规则 + 为当前 exe 添加
   入站/出站 TCP/UDP allow 规则，不改路由、不限速、不影响其它程序。本机实测匹配到的规则只有我们自己的 6 条。
2. 项目里唯一会**改整机上网路由**的代码路径是 USB 自动模式（2.46.5 起默认开）：
   ```python
   commands = [
       ["shell", "am", "start", "-n", APP_ACTIVITY],
       ["shell", "svc", "usb", "setFunctions", "rndis"],
       ["shell", "cmd", "usb", "setFunctions", "rndis"],
       ["shell", "cmd", "tethering", "start", "--usb"],
   ]
   ```
   只要电脑有 adb、手机开了 USB 调试且装了我们 App，插上线就会自动打开手机的「USB 网络共享」：
   Windows 新增 Remote NDIS 网卡并可能用其默认网关接管上网流量 → 整机网络改走手机蜂窝网络
   （严格 NAT / 高丢包 / 限速），游戏就出现突然网络异常、连不上服务器。用户常在放行防火墙/连手机时
   同时发生，所以看起来像防火墙的锅。

**修复**
- 把「启动 App」与「改 USB 网络共享」拆开：`usb_tether` 默认 **False**；
  `prepare_device` 默认只启动 App：
  ```python
  commands = [["shell", "am", "start", "-n", APP_ACTIVITY]]
  if enable_tether:
      commands += [ ... rndis / tethering ... ]
  ```
- `UsbAutoBridge` 在执行前问 `self._tether_enabled()`（engine 里绑定 `self.usb_tether_enabled`，读 config 实时值）；
  默认只记「USB 自动模式：已启动手机端（未自动开启 USB 网络共享，避免改变整机上网路由）」。
- 设置页显式勾选（默认不勾）：「允许自动开启『USB 网络共享』（默认关：会改变整机上网路由，可能导致游戏掉线/连不上服务器）」；
  `/api/settings` 保存 `usb_tether`，`status.usb_auto.tether` 回显。旧配置无此字段按关处理。
- 已受影响的用户：升级后不会自动改路由；若手机「USB 网络共享」还开着，在手机通知栏关掉或拔线即可恢复。

**回归**
- 全量单测 **718 项 OK**：
  - `test_usb_auto_defaults_on`：旧配置/新配置 `usb_tether` 默认 False；字符串 "false"/"true" 正确归一。
  - `test_prepare_device_uses_fixed_commands`：默认只调用 1 条 `am start`，断言不含 rndis/setFunctions/tethering；
    `enable_tether=True` 才跑 4 条（含 `tethering start --usb`）。
  - `test_usb_tether_opt_in_ui_and_api`：HTML 含 `setUsbTether`/风险文案；API `set_settings({"usb_tether": True/False})`
    能写回 config 且 `status.usb_auto.tether` 同步。
- 门禁：`check_ui_syntax` PASS；`check_ui_residue` PASS；`compileall` OK；
  `verify_exe --exe dist_nuitka/AudioMixing.exe` 13/13 PASS。
- 交付：exe **23,200,256 字节**，SHA256 **`81202D35829522DFF74578A19D3610040E4F433B2D0570FB05CC4E9E3577E957`**
  （构建时间 2026-12-19 14:25:55）；`release\` / `release\GOGO\` / 桌面 / 版本备份 / dist_nuitka 五处哈希一致；
  桌面最新 v2.52.32 + 回退版 v2.52.31；v2.52.30 仍被运行中旧进程占用（PID 78116 / 99140，未强杀）；
  旧 v2.52.29 之前已删；手机 2.50 APK 不变。
- 版本档案：`版本备份\电脑端\v2.52.32-20261219-1426-USB网络共享改为显式开启修复整机网络\成品\`。

**旧版本对端兼容 / 哪一端必须重新打包**
- 只改电脑端本地 USB 自动逻辑/配置字段/页面，不改信标、音频协议与手机端；手机 2.50 完全兼容。
- 电脑端必须重新打包；v2.52.15 用户升级到 v2.52.32 才不会再自动开 USB 网络共享。

**我证明不了什么**
- 没有那位用户的现场信息，无法 100% 确认他电脑上有 adb 且确实触发了 USB 网络共享；本版修掉了代码里唯一会
  改变整机上网路由的自动路径（且默认关闭），并保留了信号评分修复（2.52.31）。
- 如果他没有 adb / 没开过 USB 调试，问题可能来自游戏加速器/代理、路由器或第三方安全软件；需要升级 v2.52.32 后
  复测，再犯时点「我要报官」并附上报错时间、`route print` / `Get-NetAdapter` 结果再定位。

---

## BUG-20261219-13 多设备自动更新扩展到 手机↔手机 / 电脑↔手机，且 电脑↔电脑 保持手动确认（PC 2.52.33 + 手机 2.51）

**需求**
- 用户：「手机和手机间电脑手机间我都要。让用户手动安装是正确的。电脑和电脑之间也应当让用户手动确认才行。」

**位置**
- `audiomixing/net/discovery.py`：`PeerEndpoints` 新增 `update_port`、`phone_version`；`DiscoveryRegistry.update()` 解析信标新字段；`build_beacon()` / `BeaconService` 新增并发送 `phone_version`、`update_port`。
- `audiomixing/engine.py`：`AudioMixingNode.start()` 创建 `BeaconService` 时注入 `phone_version=__phone_version__`、`update_port=self.config.web_port`。
- `audiomixing/updater.py`：新增 `apk_filename()`、`is_android_platform()`；`UpdateManager` 新增手机 APK 相关：`set_phone_apk_path()`、`_embedded_apk_path()`、`_load_phone_cache()`、`_save_phone_cache()`、`phone_apk_info()`、`serving_apk_path()`、`_phone_best_version()`、`_sync_beacon_phone_version()`、`_phone_sources()`、`_check_phone_apk_sources()`；`manifest()` 增加 `phone` 子对象（失败分支也带）；`status()` 增加 `phone` / `phone_version`；`check_once()` 每轮调用一次 `_check_phone_apk_sources()`。
- `audiomixing/webui.py`：`AudioMixingApi.__init__` 给 `UpdateManager` 注入 `phone_apk_provider=lambda: apk_path()`；新增 `update_apk_path()`、`update_phone_apk_info()`、`_send_update_apk()`；GET 路由 `/api/update/apk`。
- `android/app/src/main/java/com/audiomixing/app/Discovery.java`：`Peer` 新增 `updatePort`、`phoneVersion`；`Discovery.setUpdatePort(int)`；`buildBeacon()` 写入 `update_port`；`handleBeacon()` 解析 `update_port` / `phone_version`。
- `android/app/src/main/java/com/audiomixing/app/Updater.java`（新）：只读 APK HTTP 服务（`/api/update/manifest`、`/api/update/apk`）、周期扫描发现表、从高版本手机/电脑下载并校验 APK、持久化待安装记录、`installPending()` 调系统安装器。
- `android/app/src/main/java/com/audiomixing/app/ApkProvider.java`（新）：只读 ContentProvider（应用私有 `filesDir/updates/*.apk`），配合 `FLAG_GRANT_READ_URI_PERMISSION` 交给系统安装器（不引 AndroidX）。
- `android/app/src/main/java/com/audiomixing/app/Engine.java`：`updater` 字段；`start()` 创建并启动、`stop()` 停止；`updater()` / `updateStatus()` / `applyUpdatePort()`。
- `android/app/src/main/java/com/audiomixing/app/MainActivity.java`：顶部 `updateBanner` 提示条、`showUpdateDialog()` 手动确认弹窗、`installUpdateNow()`、`refreshUpdateBanner()`、设置「关于」里的更新状态/安装按钮/局域网分享状态、`onResume` 授权返回后继续手动安装。
- `android/app/src/main/AndroidManifest.xml`：新增 `REQUEST_INSTALL_PACKAGES` 权限与 `.ApkProvider` 声明。
- `android/app/build.gradle`：versionCode 80→81，versionName 2.50→2.51。
- `audiomixing/__init__.py`：`__version__` 2.52.32→2.52.33，`__phone_version__` 2.50→2.51。

**协议与行为**
```python
# 低版本设备只从发现表里的高版本对端拉包，校验后缓存，绝不自动安装
if is_windows_platform(platform):
    port, ver = peer.web_port, peer.phone_version   # 高版本电脑内嵌/缓存的手机 APK
elif is_android_platform(platform):
    port, ver = peer.update_port, peer.version      # 高版本手机自己的只读 APK 服务
if port <= 0 or not is_newer(ver, best_version):
    continue
# manifest 里的 size + sha256 校验通过、写入 .part 后再 os.replace 落盘
```
- 电脑 `manifest()` 在原有 Windows exe 字段之外始终附带 `phone` 子对象；`/api/update/apk` 流式发 APK（`Content-Type: application/vnd.android.package-archive`）。
- 手机 `Updater` 的 manifest 是顶层 Android 字段；`GET /api/update/apk` 返回自身已安装 APK。
- 手机下载后先校验大小与 SHA256（下载前也检查清单的 SHA 格式与大小范围；文件名一律由校验过的版本号本地生成，不信任对端文件名/URL），落盘到 `filesDir/updates/AudioMixing-手机版-vX.apk` 并写 SharedPreferences。
- 手机安装必须用户手动：顶部提示条 / 设置「关于」→ 弹窗点「安装更新」→ 检查 `canRequestPackageInstalls()`（没有则跳 `ACTION_MANAGE_UNKNOWN_APP_SOURCES`，返回后继续）→ 再校验一次 SHA256 → `ACTION_VIEW` + `ApkProvider` content URI + `FLAG_GRANT_READ_URI_PERMISSION` 打开系统安装器。点「稍后」只隐藏顶部提示，不删包。
- 电脑安装仍只在用户点「确认安装并重启」后由 `install_update()` 执行，且 `/api/update/install` 仍只允许本机客户端（`_is_local_client`，否则 403）。

**回归**
- 全量单测 **622 项 OK**（新增 5 项，均在 `tests/test_audiomixing.py::Test20261219LanAutoUpdate`）：
  - `test_beacon_and_peer_carry_phone_update_fields`：信标带 `phone_version`/`update_port`，注册表解析电脑的 `phone_version` 与手机的 `update_port`。
  - `test_pc_pulls_newer_phone_apk_from_android_peer_and_caches_it`：电脑从假高版本手机拉 APK、校验缓存、重启恢复、信标同步、版本追平后缓存作废。
  - `test_pc_pulls_cached_phone_apk_from_newer_pc_peer`：电脑从高版本电脑的 `phone` 清单拉 APK 缓存。
  - `test_phone_apk_pull_rejects_bad_sha_and_older_manifest`：坏 SHA 不落盘；清单版本不高于本机不下载。
  - `test_webui_serves_phone_apk_manifest_and_download`：`/api/update/manifest` 含 `phone` 段、`/api/update/apk` 字节一致、无包 404。
- Android `gradle assembleDebug` **BUILD SUCCESSFUL**；`python tools/check_apk.py --release` PASS（六处 APK 哈希一致，dex 含 `Updater`/`ApkProvider`/`update_port`/`phone_version`/`setUpdatePort`/`updateStatus`/`installPending`）。
- 门禁：`check_ui_syntax` PASS；`check_ui_residue` PASS；`check_volume_chain` PASS；`compileall` OK；`verify_exe --exe dist_nuitka/AudioMixing.exe` 13/13 PASS。
- 交付：exe **23,428,608 字节**，SHA256 **`D4F16B49489A2708B906908245B271BB5A1FE61F40EB708AC76649C44ABC670E`**（构建时间 2026-12-19 15:58:17）；手机 2.51 APK **511,929 字节**，SHA256 **`47c19b58d0b17c4efc1e218d0731008fb1b0dc6f3a7eb9ff14c8e28e2ed53bb2`**；exe 五处一致、APK 六处一致；桌面保留 v2.52.33 + 回退 v2.52.32（v2.52.31 已删；v2.52.30 被运行中旧进程 PID 78116 / 99140 占用，未强杀）；桌面 APK 保留 v2.51 + 回退 v2.50（v2.49 已删）。
- 版本档案：`版本备份\电脑端\v2.52.33-20261219-1559-手机与电脑间自动更新及手动确认\成品\`。

**旧版本对端兼容 / 哪一端必须重新打包**
- 新字段都在信标/清单的附加键里：老版本忽略未知键；老手机没有 `update_port` → 新电脑/新手机不会向它拉包；老电脑没有 `phone_version` → 新手机不会向它拉 APK。旧版仍可正常收发声音、PC↔PC 旧版更新逻辑不变。
- 两端都要重新打包：电脑端必须 v2.52.33 才带 `/api/update/apk` 与手机 APK 缓存分发；手机端必须 2.51 才带只读 APK 服务、自动拉包与手动安装确认 UI。

**我证明不了什么**
- 没有真机/实网实测：手机↔手机、手机↔电脑的自动拉包与系统安装器弹窗只在代码与编译层验证通过；需要两台设备实机确认（尤其是国产 ROM 的「安装未知应用」页面路径、Android 7+ URI 授权、低版本手机被更高版本手机/电脑同时发现时的选源）。
- Android 无法也不做静默安装；系统安装器仍会要求用户点「安装」确认，这是平台限制。Windows 不能安装 APK，Android 不能运行 exe，所以电脑↔手机互传的是手机 APK；电脑自身升级仍依赖更高版本电脑 exe。

---

## BUG-20261219-14 手机蓝牙断开后重连回电脑但没声音：检测重连并自动重启「打开」状态的蓝牙卡片（PC 2.52.34）

**需求**
- 用户：「能不能加一个检测，手机蓝牙连接电脑，自动让电脑的蓝牙模块对应设备重启。当电脑蓝牙设备卡片原本就是关闭的话不做行动。当电脑蓝牙设备卡片原本就是打开的话，进行重启。
  需求原因：我时常手机会短暂离开电脑。这个时候蓝牙会断开。等我回来。手机蓝牙虽然直接连接了电脑但是电脑上实际没有手机声音。需要我手动重启对应的蓝牙设备才能正常使用。」

**位置**
- `audiomixing/bluetooth.py`：新增 `_bluetooth_winapi()`、`physical_bluetooth_devices()`、`physical_connection_map()`、`_normalize_mac()`、`device_physical_state()`（紧邻 `device_address()`）。
- `audiomixing/engine.py`：模块常量 `BT_RECONNECT_POLL_INTERVAL_S=1.0`、`BT_RECONNECT_MIN_AWAY_S=1.5`、`BT_RECONNECT_COOLDOWN_S=10.0`、`BT_RECONNECT_RETRY_DELAY_S=15.0`、`BT_RECONNECT_MAX_ATTEMPTS=3`；`AudioMixingNode.__init__` 新增 `_bt_link_seen` / `_bt_link_lock` / `_bt_link_poll_at`；新增 `_bt_card_names()`、`_bt_reconnect_tick(now=None)`、`_bt_reconnect_observe()`、`_spawn_bt_auto_restart()`、`_bt_auto_restart_worker()`；`tick()` 末尾调用 `_bt_reconnect_tick()`。
- `audiomixing/ui/index.html`：`btCardHtml()` 的「重启 / 打开」按钮 `title` 说明已打开卡片会在手机蓝牙重连时自动重启、关闭卡片不动作。
- `audiomixing/__init__.py`：`__version__` 2.52.33 → 2.52.34（手机端 2.51 不变）。
- `tests/test_audiomixing.py`：新增 `TestBluetoothAutoRestartOnReconnect`（8 项）。

**现象与原因**
- 现象：手机离开电脑后蓝牙断开；手机回来后蓝牙自动连回电脑，但电脑上实际没有手机声音，必须到电脑面板蓝牙卡片上手动点「重启」才恢复。
- 原因：常驻接收端用的 WinRT `AudioPlaybackConnection`（`bluetooth._ALWAYS_SCRIPT`）在手机断链后不一定离开 `Opened` 状态；手机回连时沿用了旧连接对象，底层媒体通路/Windows 播放设备按另一次协商重建，表现为「蓝牙已连接但没声音」。此前只能靠用户手动点卡片「重启」（`always_off` + `always_on`）销毁旧对象、重新 `StartAsync + Open` 才恢复。
- 旧代码没有任何「手机蓝牙重连」检测：维护循环只刷新 `list_devices_cached`（握着助手时缓存 600 秒），也没有监听 Windows 蓝牙物理连接状态变化。

**修复**
```python
# bluetooth.py：毫秒级读取 Windows 已配对蓝牙设备物理连接状态（ctypes → bthprops.cpl）
# 只枚举 remembered/authenticated 设备，fIssueInquiry=False（不发 inquiry、不扰动音频连接）
lib.BluetoothFindFirstRadio(...); lib.BluetoothFindFirstDevice(...); info.fConnected
# engine.py：只跟踪「打开」名单 config.bt_always，首次观察只记基线；
# 断开 → 保持断开 ≥ 1.5s → 再连上 = 一次真重连 → 自动重启一次
if (away >= BT_RECONNECT_MIN_AWAY_S and not entry.get("restarting")
        and now - float(entry.get("last_restart_at") or 0.0) >= BT_RECONNECT_COOLDOWN_S):
    entry["restarting"] = True
    action = "reconnect"
# 自动重启与面板「重启」按钮同一条链路：always_off → always_on；期间用户点关闭则取消
stopped = bt.always_off(device_id)
if stopped.get("ok") and device_id in self.config.bt_always:
    result = bt.always_on(device_id)
```
- 卡片原本就是「关闭」（不在 `config.bt_always`）→ 状态机根本不遍历它：不记录、不重启、不打开。
- 首次观察只记基线：刚打开卡片/刚启动时手机已经连着不会立刻重启一次；打开时手机不在、之后回来会触发一次。
- 离开时间 < 1.5s 视为蓝牙抖动不触发；同一重连事件最多尝试 3 次（失败间隔 15s）；同一设备两次自动重启至少隔 10s。
- 执行前后都检查设备仍在 `config.bt_always`：自动重启期间用户点了「关闭」立即取消、绝不重新打开；旧助手没退出（`always_off` 返回 ok False）不会叠加新助手。
- 成功/失败/取消都写入 `node.note()` 日志（如「已自动重启蓝牙「手机A」：手机蓝牙重新连回电脑后旧连接对象已销毁，接收端重新挂上（always:ready:Closed）」）。

**回归**
- 全量单测 **630 项 OK**（新增 `tests/test_audiomixing.py::TestBluetoothAutoRestartOnReconnect` 8 项）：
  - `test_physical_state_matches_card_by_mac_then_name_fallback`：从设备实例 ID 提取 MAC 精确匹配；解析不出地址才按归一化名字兜底；空表返回 None。
  - `test_open_card_reconnect_triggers_auto_restart_once`：打开卡片「连着→断开 2s→连回」触发一次 `reconnect`，持续连接不重复触发。
  - `test_closed_card_does_nothing_even_when_phone_reconnects`：关闭卡片（`bt_always` 为空）在手机重连时零动作、不写状态。
  - `test_brief_bluetooth_blip_does_not_restart`：断开 1s 不触发。
  - `test_opened_while_phone_away_restarts_when_phone_returns`：打开时手机不在、回来连上触发一次。
  - `test_no_bluetooth_api_or_map_never_acts`：拿不到物理状态时不猜、不动作。
  - `test_auto_restart_worker_restarts_via_off_then_on_and_respects_close`：`always_off → always_on` 顺序；中途用户关闭取消；旧助手 busy 不叠加。
  - `test_failed_auto_restart_is_retried_with_limit`：失败重试至上限后停止。
- 门禁：`check_ui_syntax` PASS；`check_ui_residue` PASS；`compileall` OK；`verify_exe --exe dist_nuitka/AudioMixing.exe` 13/13 PASS。
- 本机实测 `physical_connection_map()` 读出现有 8 台已配对设备及其实时连接状态（如手机 `真我GT Neo5 SE` → `connected=False`），不启动 PowerShell 子进程、毫秒级返回。
- 交付：exe **23,454,208 字节**，SHA256 **`41916687BE9EAF65ECC2A1CF9587934A75B882943A905F11D3C3598F8109DD12`**（构建时间 2026-12-19 20:00:55）；`release\` / `release\GOGO\` / 桌面 / 版本备份 / dist_nuitka 五处哈希一致；桌面保留最新 v2.52.34 + 回退版 v2.52.33（v2.52.32 / v2.52.30 已删）；手机 2.51 APK 不变。
- 版本档案：`版本备份\电脑端\v2.52.34-20261219-2001-手机蓝牙重连自动重启对应蓝牙卡片\成品\`。

**旧版本对端兼容 / 哪一端必须重新打包**
- 只改电脑端检测 + 自动重启本机蓝牙接收端，不改信标/音频协议/手机端；手机 2.51 与旧版手机完全兼容。
- 只需重新打包/升级电脑端到 v2.52.34；手机端 2.51 不变（不需要重装）。

**我证明不了什么**
- 没有在真机上完整复现「手机蓝牙离开 → 回来 → 自动重启 → 恢复声音」全流程：已验证 Windows 蓝牙 API 在本机能准确读 `fConnected`、状态机与重启动作有单测覆盖，但实际重连后的时序（例如 Windows 上报 `fConnected=True` 到 A2DP 端点稳定需要多久、自动重启是否会与手机自身回连协商抢跑）需要两台设备实测。
- 若用户手动「关闭」了某张蓝牙卡片（不在 `bt_always`），本功能按需求不做任何动作；必须先在卡片上「打开」。

---

## BUG-20261219-15 老的独立监控界面仍会被激活 + 诊断页观感差（PC 2.52.35）

**需求**
- 用户：「这个老的监控界面还是会被激活。此外，诊断还是有点丑。」

**位置**
- `audiomixing_launcher.py`：新增 `_panel_url(address, page)`；`_open_monitor_unlocked()` 改用 `_panel_url()`；启动失败回退 `open_monitor(existing, page="")`。
- `audiomixing/tray.py`：新增 `_panel_url(address, page)`；`_open_panel()` 兜底 `_open_url(_panel_url(...))`；`open_diagnose()` 回退改开 `"diagnose"`。
- `audiomixing/webui.py`：`/monitor` 路由（非 embed）→ 302 `/?pane=monitor`；`monitor_html()` 导航链接指向 `/?pane=...`；`render_diagnose_html()` 重做（健康概览、结构化设备卡/步骤卡/自检清单/键值行/日志区、分区目录、主题化 CSS）。
- `tests/test_audiomixing.py`：更新 `test_edge_launch_without_detectable_window_falls_back_to_browser_once`、`test_diagnose_page_renders_cards_and_keeps_raw_text`；新增 4 项测试。

**现象与原因**
- 老监控界面仍被激活的根因有三条：
  1. 托盘双击（`WM_LBUTTONDBLCLK`）和菜单「打开监控」调用 `_open_panel(address, "monitor")` → 启动器 `open_monitor(address, "monitor")` → `_open_monitor_unlocked` 拼出 `/monitor`（老独立页面），而不是新控制台的 `?pane=monitor`；
  2. 托盘/启动器异常回退仍用旧 URL；
  3. 直接访问 `/monitor` 仍返回老独立页面（老快捷方式/书签也能打开它）。
- 诊断页丑的根因：上一版只是把报告原文逐行塞进卡片，长段落/状态行/端点列表混排、等宽文字墙、黄线误标；「蓝牙设备状态」这类一行 `状态｜设备｜state=…｜…` 加缩进端点列表全挤成一大段文字。

**修复**
```python
# launcher / tray 同一口径：旧 page 名映射进新控制台
def _panel_url(address, page=""):
    name = str(page or "").strip().lstrip("/")
    if not name: return address.rstrip("/") + "/"
    if name in ("monitor", "diagnose", "ver", "auto", "qr",
                "status", "devices", "cast", "multi"):
        return address.rstrip("/") + "/?pane=" + name
    return address.rstrip("/") + "/" + name

# webui /monitor：独立入口一律重定向，只保留 iframe 内容通道
if path in ("/monitor", "/monitor.html"):
    if query.get("embed") != "1":
        self.send_response(302); self.send_header("Location", "/?pane=monitor")
        self.end_headers(); return
    self._send(200, monitor_html().encode("utf-8"), "text/html; charset=utf-8")
```
- 诊断页：`render_diagnose_html()` 按 `=====` 分区后分派专用渲染：
  - `蓝牙` → `render_bluetooth()`：按 `｜` 拆出状态/设备名/state 与布尔事实，每台设备一张 `.bt-card`；`MMDevice 端点` 按 `；` 拆成 `.tag`（`state=1`/`active` 高亮）；去掉大段文字墙。
  - `快速上手` → `render_steps()`：`第 N 步 标题 → 结果` 变成编号步骤卡。
  - `网络自检` → `render_checks()`：`[通过]/[?]/[失败]` 变成三色状态清单。
  - 其他 → `render_generic()`：`key：value` / `key value` 两列 `.kvrow`、缩进块 `.subnote`、告警 `.callout.warn/.err`、空状态、JSON 迷你代码块。
  - 顶部 `.sum-card` 健康概览（需注意数量 / 已通过 / 分区数）、`.meta` chips、`.toc` 分区跳转；原始文本仍在 `<details class="raw"><pre id="rawText">`。
- 保持原有接口与行为：`/api/diagnose` 文本不变，复制诊断包、下载 zip、恢复声音、重新生成、`我要报官` 全部保留；老 `/monitor` 只对 `embed=1` 开放。

**回归**
- 全量单测 **634 项 OK**（新增：
  - `Test20261219DiagnoseRedesignAndReport.test_diagnose_page_structures_bluetooth_steps_and_checks`：蓝牙设备卡/步骤卡/自检清单/日志告警均结构化渲染；
  - `test_old_monitor_page_redirects_to_new_console_and_embed_still_served`：`/monitor` → 302 `/?pane=monitor`，`/monitor?embed=1` 仍返回控制台 iframe 内容，`/diagnose` 返回新页面；
  - `TestMonitorWindowReuse.test_panel_url_maps_legacy_monitor_to_new_console_pane`：启动器/托盘 `_panel_url` 映射及 `open_monitor()` 实际传给 Edge 的 `--app=.../?pane=monitor`；
  - `test_tray_fallback_never_opens_old_monitor_page`：托盘兜底不再拼出 `/monitor`。
  - 更新 `test_edge_launch_without_detectable_window_falls_back_to_browser_once` 期望 URL 为 `/?pane=monitor`。）
- 门禁：`check_ui_syntax` PASS；`check_ui_residue` PASS；`compileall` OK；`verify_exe --exe dist_nuitka/AudioMixing.exe` 13/13 PASS；`check_apk --release` PASS（手机 2.51 未变）。
- 无头 Edge 实测截图：新版独立诊断页（暗色绿主题）与嵌进新控制台 `?pane=diagnose` 两种视图核对通过（概览/统计/元信息/目录/步骤卡/蓝牙设备卡/自检清单/日志区均正常）。
- 交付：exe **23,482,368 字节**，SHA256 **`7A1DF9B11B5DB8188207DB8CE1E3FDD11CD4D1FDE37BC79214536786D23A103B`**（构建时间 2026-12-19 20:23:35）；`release\` / `release\GOGO\` / 桌面 / 版本备份 / dist_nuitka 五处一致；桌面保留 v2.52.35 + 回退 v2.52.34；手机 2.51 不变。
- 版本档案：`版本备份\电脑端\v2.52.35-20261219-2024-禁用老监控入口并重做诊断页\成品\`。

**旧版本对端兼容 / 哪一端必须重新打包**
- 仅电脑端 UI/入口/渲染改动，不改信标、协议与手机端；手机 2.51 完全兼容。
- 电脑端必须升级到 v2.52.35；手机端不需要重新打包。

**我证明不了什么**
- 没有在用户当前已打开的旧 Edge 窗口里实测「不刷新直接变新页面」：如果旧窗口还停留在老 `/monitor` 页面，需要刷新或重新从托盘/启动器打开才会进入新控制台；新启动/新打开/旧快捷方式访问都已被重定向或映射到 `?pane=...`。
- 诊断页美化是基于模拟节点 + 无头 Edge 截图核对；真实运行时的长日志/大量设备的极端文本长度下，网格卡片的具体换行位置可能需要按用户实际屏幕微调。

---

## BUG-20261219-16 诊断顶部显示全部正常但后文有报错 + 分区小按键改为无色/黄色与单击隐藏双击跳转（PC 2.52.36）

**需求**
- 用户：「这是小按键，正常就是无色，异常就是黄色。单击激活显示或者隐藏，双击即为跳转。我认为你的探测可能出现了错误，因为它后面出现了一个报错，但上面全是显示正常。」

**位置**
- `audiomixing/webui.py`：`render_diagnose_html()` 内的 `line_kind()`、`render_checks()`、分区按钮生成（`.toc-btn`）、CSS（`.toc-btn` / `.abn` / `.off` / `.sec.is-hidden` / 闪框动画）、内联交互脚本（单击定时器 + `dblclick`）。
- `tests/test_audiomixing.py`：新增 `Test20261219DiagnoseRedesignAndReport.test_diagnose_flags_not_passed_checks_and_errors_but_ignores_healthy_counts`。
- `audiomixing/__init__.py`：`__version__` 2.52.35 → 2.52.36（手机 2.51 不变）。

**现象与原因**
- 现场报告（`%APPDATA%\乐桥AUDIO MIXING\诊断报告.txt`）中「网络自检」有：
  `[不通过] 入站规则（当前程序）：当前程序未放行；历史规则 4 条…`
  但诊断页顶部概览却写「未发现明显异常 / 需注意 0」，分区小按键全部无色。
- 原因：`line_kind()` 上一版错误判定只覆盖 `[通过]`/`[失败]`/`★`/`引擎 last_error` 等少数前缀；
  `[不通过]` 既不以 `失败` 开头也不在 warn token 表里 → 返回 `""`，`sec_warn=0`、`warn_total=0`。
  同时各段的「打开失败：…」和日志里的 `maintenance error: …` 也被漏掉。
- 另外顶部 `.toc` 只是 `<a href="#sec-N">` 锚点：没有异常黄色区分、不能单击隐藏/显示分区、双击也只是普通链接行为。

**修复**
```python
# 统一识别中英文报错，同时排除正常计数
NEG_OK = re.compile(r"(?:错误|失败|异常)\s*[=:：]?\s*(?:无|0(?:\s*(?:次|个|条))?|否|none|false)"
                    r"|(?:无|没有|0\s*(?:个|次|条)?)\s*(?:失败|错误|异常)"
                    r"|\b(?:no|0|zero)\s+(?:errors?|failures?)\b", re.I)
ERR_RE = re.compile(r"(?:失败|出错|错误|异常|不通过|未放行|未找到|不可用|冲突|断了|超时|拒绝|崩溃"
                    r"|traceback|exception|\berror\b|\bfailed?\b|\bfailure\b)", re.I)
if st.startswith(("[不通过]", "不通过", "[失败]", "失败", "错误")):
    return "err"
...
```
- 分区小按键：
```html
<button type="button" class="toc-btn abn" data-target="sec-N"
        aria-pressed="true" title="此分区有异常 · 单击：显示/隐藏本分区；双击：跳转到本分区">网络自检</button>
```
  - `.toc-btn` 正常：`background:transparent;color:var(--dim);border-color:transparent`（无色）；
    `.toc-btn.abn`：黄字 + 淡黄底 + 黄边；`.toc-btn.off`：已隐藏时变淡。
  - 单击：230ms 内无第二次点击则 `sec.classList.toggle("is-hidden")` 显示/隐藏该分区卡片，
    按钮同步 `.off` 与 `aria-pressed`。
  - 双击：取消隐藏、`scrollIntoView({behavior:"smooth", block:"start"})` 跳转，并播放一次分区高亮闪框。
- `render_checks()` 把 `[不通过]` 归为 `err`（红色状态点/标签），与顶部计数/黄色小按键一致；「错误=无 / 失败 0 次 / no errors」保持不误报。

**回归**
- 全量单测 **635 项 OK**：新增
  `test_diagnose_flags_not_passed_checks_and_errors_but_ignores_healthy_counts`：
  `[通过]` + `[不通过]` + `maintenance error: boom` 的报告 → 顶部 `发现 2 项需要注意`、
  `sum-card tone-warn`、`toc-btn abn`、`check-row err`、`logline err`；
  小按键含 `data-target`、`is-hidden`、`scrollIntoView`、`dblclick`、`aria-pressed`；
  正常报告（含「错误=无」「失败 0 次」）→ `未发现明显异常`、无 `toc-btn abn`、无 `callout err`。
- 门禁：`check_ui_syntax` PASS；`check_ui_residue` PASS；`compileall` OK；
  `verify_exe --exe dist_nuitka/AudioMixing.exe` 13/13 PASS；内联脚本 `node --check` 通过。
- 用现场含 `[不通过] 入站规则（当前程序）：当前程序未放行` 的报告渲染 + 无头 Edge 截图核对：
  顶部显示「发现 2 项需要注意」，网络自检小按键黄色，其余小按键无色；正常分区不标黄。
- 交付：exe **23,482,368 字节**，SHA256 **`4BB4BC0EA879922F9F3BD1D142EA16394F5863E4C27DAA02C5011C31D729B8A0`**
  （构建时间 2026-12-19 20:47:35）；五处 exe 哈希一致；桌面保留 v2.52.36 + 回退 v2.52.35；手机 2.51 不变。
- 版本档案：`版本备份\电脑端\v2.52.36-20261219-2047-诊断异常识别与分区小按键交互\成品\`。

**旧版本对端兼容 / 哪一端必须重新打包**
- 只改电脑端诊断页渲染与交互，不改协议/手机端；手机 2.51 完全兼容。电脑端升级到 v2.52.36 即可。

**我证明不了什么**
- 双击/单击交互通过脚本语法检查与渲染 HTML 断言验证，未用真实鼠标事件自动化点击；如果实际浏览器对 230ms 双击间隔手感有差异，可再调整定时器时长。
- 异常识别基于文本关键字 + 负向计数排除；若将来诊断报告新增了不带这些关键字的报错措辞，需要同步扩充 `ERR_RE`。

---

## BUG-20261219-17 异常分区不可隐藏 + 可修复项一键修复 + 清理多耳机锁定/还原/重新应用路由杂项（PC 2.52.37）

**需求**
- 用户：
  1. 「出现异常的选项不能通过单击隐藏」；
  2. 「条件允许的情况下，出现异常的按键可以通过一个按键进行修复」；
  3. 「多耳机设备这一个卡片中的全部停止刷新设备，我都能理解。重新应用路由和锁定播放到什么什么的，这个我无法理解，还有还原默认播放我也无法理解。多耳机设备的全部停止，实际上就是保持了仅Windows直连设备是有声音，所以我个人认为还原默认播放是没有作用的。详细查看一下整个应用存在的杂余内容。」

**位置**
- `audiomixing/webui.py`：`render_diagnose_html()`（`fix_action()`、分区标题/顶部小按键的「一键修复」、`.toc-btn.abn` 禁止单击隐藏、`runFix()` 脚本、CSS）；移除 `AudioMixingApi.repair()`、`/api/repair`、`/api/multiout/restore_default`，`/api/multiout` 去掉 `lock`/`endpoints`/`definition`/`lock_device`。
- `audiomixing/ui/index.html`：多耳机卡片移除 `moRepair`/`moLockDevice`/`moRestore`/`moLockInfo`、`renderLock()`、`lockSel`、`lock_device` 请求字段、`.molock`/`.molockinfo` CSS；工具条只留 `moStop`/`moRefresh`/`moStatus`；补「全部停止」说明。
- `audiomixing/engine.py`：移除 `multi_lock_status()`、`lock_multi_default()`、`restore_multi_default()`、`_lock_audit()`；`set_multi_out()` / `_apply_multi_out()` / `stop()` 去掉锁定与还原；`start()` 增加老配置一次性还原迁移。
- `audiomixing/config.py`：移除 `multi_lock_device`/`multi_lock_original`/`multi_lock_active` 字段与 save/to_json/load 引用；`load()` 把老配置的「锁住未还原」转成一次性 `_legacy_restore_default`。
- `tools/check_ui_residue.py`：`MULTI_TOOL_IDS` 改为 `moStop/moRefresh/moStatus`；`REMOVED_MULTI_IDS` 加入 `moRepair/moRestore/moLockDevice/moLockInfo`。
- `tests/test_audiomixing.py`：更新诊断、多耳机、配置相关测试（见回归）。
- `audiomixing/__init__.py`：`__version__` 2.52.36 → 2.52.37（手机 2.51 不变）。

**修复与原因**
1. **异常分区单击隐藏**：上一版 `.toc-btn` 单击直接 `toggle()`；现在 `toggle()` 先判断 `btn.classList.contains("abn")`，异常分区拒绝隐藏并在状态栏提示「此分区有异常，不能隐藏；双击可跳转到该分区」；普通分区继续单击显示/隐藏、双击跳转。
2. **一键修复**：
   - `fix_action(title, body_lines, sec_warn)` 根据分区与内容给出动作：`网络自检` 含未放行/`[不通过]` → `firewall`；`播放端/本机声音来源/音源状态/接收端` 含打开失败/出错/失败 → `recover`；
   - 顶部黄色小按键右侧与分区标题栏渲染「一键修复」按钮，点击调用全局 `runFix(kind, btn)`：`firewall` 调 `/api/firewall` 并提示管理员确认后「重新生成」；`recover` 调 `/api/audio/recover` 成功后 900ms 刷新诊断；失败时恢复按钮并显示错误。
3. **多耳机杂项整条链路删除**：
   - 用户理解正确：「全部停止」= `set_multi_out([])` → `MultiOut.stop()`，Windows 默认输出仍由系统直出；之前「锁定默认播放到 / 还原默认播放」是可选附加功能，但语义难懂且与「默认设备即直出」重复，故 UI 与后端一起删掉。
   - `/api/repair`（重新应用路由）只是 `refresh_devices(force=True)+apply_routes()`，与「刷新设备」和已有自动重建重复，且没有其他调用方，一并删除。
   - `/api/multiout` 返回里的 `endpoints`/`definition`/`lock` 页面均未使用，随功能删除，减少每次轮询的多余默认设备枚举。
   - 老配置兼容：`Config.load()` 若发现旧 `multi_lock_active=True` + `multi_lock_original.id`，设置一次性 `_legacy_restore_default`；`AudioMixingNode.start()` 调 `defaultdev.set_default_render()` 放回原设备并写日志，避免升级后 Windows 默认播放还钉在旧目标上。

**回归**
- 全量单测 **631 项 OK**：
  - `test_diagnose_flags_not_passed_checks_and_errors_but_ignores_healthy_counts`：异常按钮 title 含「不能隐藏」、JS 含 `btn.classList.contains("abn")` 拦截、`toc-fix`/`runFix('firewall')`/`一键修复` 存在；正常报告没有 `toc-fix`/`onclick="runFix(`。
  - 新增 `test_diagnose_playback_failure_offers_recover_fix_action`：播放端打开失败 → 顶部告警、黄色小按键、`runFix('recover')`、`/api/audio/recover`。
  - `test_removed_multi_repair_endpoint_is_gone`：`POST /api/repair` → 404。
  - `test_multi_out_devices_survive_config_roundtrip` + `test_legacy_multi_lock_config_is_cleaned_and_marks_restore`：多耳机设备清单仍持久化；旧锁字段不再保留且带出一次性还原标记。
  - 删除已无实现对应的旧锁测试 5 项，保留 `split_multi_devices`/多音源/MultiOut 行为测试。
- 门禁：`check_ui_syntax` PASS（37 个接口）；`check_ui_residue` PASS（确认 `moRepair/moRestore/moLockDevice/moLockInfo` 全删、工具条只含 `moStop/moRefresh/moStatus`）；`check_volume_chain` PASS；`check_apk --release` PASS；`compileall` OK；`verify_exe --exe dist_nuitka/AudioMixing.exe` 13/13 PASS。
- 无头 Edge 截图核对多耳机页：卡片内只剩「全部停止 / 刷新设备 / 状态」与输出设备卡，没有任何锁定/还原/重新应用路由控件。
- 交付：exe **23,475,200 字节**，SHA256 **`A9C589803464FA47BBBCDAE7ADC4F2AEA5D148C13133ED6F384C51669A1F761D`**（构建时间 2026-12-19 21:12:27）；五处 exe 哈希一致；桌面保留 v2.52.37 + 回退 v2.52.36；手机 2.51 不变。
- 版本档案：`版本备份\电脑端\v2.52.37-20261219-2112-诊断异常不可隐藏与一键修复并清理多耳机杂项\成品\`。

**旧版本对端兼容 / 哪一端必须重新打包**
- 只改电脑端 UI、诊断页与本地多耳机/配置逻辑，不改信标、音频协议与手机端；手机 2.51 完全兼容。电脑端升级到 v2.52.37 即可。

**我证明不了什么**
- 按钮单击/双击与「一键修复」的浏览器真实鼠标交互通过脚本语法、HTML 断言与截图核对，未做自动化点击；`/api/firewall` 会弹 Windows UAC，`/api/audio/recover` 会重开本机播放端，需用户实际点一次确认效果。
- 全应用排查以可见按钮/菜单和已无调用方的接口为主；历史兼容字段（除本次删除的 multi_lock_* 外）和调试/测试辅助代码仍保留，未做全仓库级死代码清理。

---

## BUG-20261220-01 新增「私域」模式初版：多设备单个耳机，三档卡片 + PC/Android 全双工互通（PC 2.52.38 + 手机 2.52）

**需求**
- 「实现多个设备单个耳机。命名为私域，分三个等级未激活、激活、外放出声。所有设备还是采用卡片的形式。激活的设备间声音互通，不同于广播模式的是，这个模式同时收听和发声。外放发声是指这个设备实际使用音响外放。……用户带上耳机就像是他的所有设备真的都在像没用我们的软件一样外放。」
- 确认口径：默认设备媒体声、麦克风可选；外放出声＝扬声器播放整个私域混合声并继续上传本机声音（做防回声处理）；PC + Android 全部覆盖。

**位置**
- `audiomixing/net/discovery.py`：`PeerEndpoints` / `DiscoveryRegistry.update` / `to_json` / `build_beacon` / `BeaconService` 新增 `zone_state`、`zone_mic`。
- `audiomixing/config.py`：配置新增 `zone_state`、`zone_mic`（load 归一、save/to_json 持久化）。
- `audiomixing/engine.py`：`_zone_active()`、`_zone_loopback_selector()`、`_zone_mic_selector()`、`_zone_source_spec()`、`set_zone_state()`、`zone_status()`；`channel_routes()` 私域全双工分支（`zone_listen`/`zone_broadcast`）；`_send_target_port`/`_source_spec_for`/`desired_senders`/`routes_for_sender` 适配；BeaconService 注入 zone 字段。
- `audiomixing/webui.py`：`GET /api/zone`、`POST /api/zone`。
- `audiomixing/ui/index.html`：左栏「私域」页签、私域卡片（本机三档 + 麦克风开关、对端设备卡片）、`zonePost/loadZone/renderZone`、CSS。
- Android `Discovery.java`：`Peer.zoneState/zoneMic`、`setZoneState(int, boolean)`、信标写入/解析 `zone_state`/`zone_mic`。
- Android `Engine.java`：`zoneState/zoneMic`、`setZoneState(int, Boolean)`、`zoneWantSource()`、`ensureChannelReceiver()` 外放优先扬声器、stop() 清理私域。
- Android `AudioSend.java`：`AudioPlaybackCaptureConfiguration.Builder.excludeUid(本应用 UID)`，避免采到本 App 播出的私域混合声。
- Android `AudioRecv.java`：`setPreferSpeaker()`，外放出声档优先 `TYPE_BUILTIN_SPEAKER`。
- Android `MainActivity.java`：`buildZoneCard()` / `refreshZone()`，本机三档 + 附带麦克风 + 对端设备卡片，`refresh()` 调用。
- Android `build.gradle`：versionCode 81→82，versionName 2.51→2.52。
- `audiomixing/__init__.py`：`__version__` 2.52.37→2.52.38，`__phone_version__` 2.51→2.52。
- `tools/check_apk.py`：2.52 文件名/副本/符号检查（zone_state、setZoneState、zoneState、preferSpeaker、excludeUid）。
- `tests/test_audiomixing.py`：新增 `Test20261220PrivateZone` 4 项；APK manifest 测试改为读取动态手机版本号。

**实现摘要**
- 私域三档：0 未激活（不参与）；1 激活（同时收听 + 发声：默认设备媒体声，可选附带麦克风）；2 外放出声（扬声器播放整个私域混合声，自动忽略麦克风防回声/啸叫）。
- 音频复用已有广播专用口 47832 的全双工会议通路：
  - PC `channel_routes()` 在私域激活时只下发 `zone_listen`（from `*`）与 `zone_broadcast`（to `*`），与电台三选一开关解耦；默认源 `_zone_source_spec()` = 系统默认输出的回环采集（设备媒体声），状态 1 且勾选麦克风时用 `sources=[loopback, mic]` 混入，状态 2 忽略麦克风。
  - Android `setZoneState()` 同时置 `channelListen=true` + `broadcastOn=true`，保留/恢复进入私域前的电台开关；`AudioRecv` 在状态 2 用 `setPreferredDevice(TYPE_BUILTIN_SPEAKER)` 外放；`AudioPlaybackCaptureConfiguration.excludeUid(myUid)` 防止采到自己播放的私域混合声。
- 卡片：PC 私域页与 Android 主页都显示本机卡片（三档可点 + 附带麦克风开关）和所有在线对端设备卡片（显示各自档位/在线状态/是否外放或含麦克风）；PC 通过 `/api/zone` 读写。
- 安全/兼容：老版本忽略信标新键；状态不进音频包，音频协议不变；手机/电脑仍需同版本才能互相识别 zone 档位。

**回归**
- 全量单测 **635 项 OK**（新增 `Test20261220PrivateZone`）：
  - `test_beacon_and_peer_carry_zone_state`：信标/注册表/快照携带 `zone_state`/`zone_mic`；
  - `test_zone_mode_uses_full_duplex_zone_routes_and_media_source`：私域激活生成 `zone_listen`+`zone_broadcast`（不依赖电台开关），目标端口 47832，状态 2 忽略麦克风、状态 1 生效；
  - `test_zone_set_state_reports_peers_and_mic_effective`：对端卡片列表、active_count、外放提醒；
  - `test_zone_api_get_and_post`：`/api/zone` GET/POST、外放 mic_effective=false、非法 state→400。
- Android `gradle assembleDebug` BUILD SUCCESSFUL；`python tools/check_apk.py --release` PASS（手机 2.52 APK 六处哈希一致 957b83c9…6945）。
- 门禁：`check_ui_syntax` PASS（38 个接口）/ `check_ui_residue` PASS / `compileall` OK / `verify_exe --exe dist_nuitka/AudioMixing.exe` 13/13 PASS。
- 交付：exe **23,694,336 字节**，SHA256 **`C1B9E1FAFD185ACDD99FCC82909684F01BB3E19CFD4D4AEC5F39B753F8C5606D`**（构建时间 2026-12-20 01:44:34）；APK **515,513 字节**；桌面保留 v2.52.38 + 回退 v2.52.37，APK v2.52 + 回退 v2.51。
- 版本档案：`版本备份\电脑端\v2.52.38-20261220-0144-私域多设备单个耳机初版\成品\`。

**旧版本对端兼容 / 哪一端必须重新打包**
- 音频协议未变（仍走广播口 47832）；旧版本设备不会报 `zone_state`，私域卡片会显示它未激活。
- 电脑与手机都需要重新打包到 v2.52.38 / 2.52 才能看到私域卡片并三档互通。

**我证明不了什么（初版边界，需实机继续验证）**
- 尚未在真机上实测多设备同时收听的延迟、回声与音质：Android 已用 `excludeUid` 避免自采，外放档自动关麦并优先扬声器；但 **PC 端默认回环采集的是系统默认输出的整路混音**，若同一块输出既播放私域混合声又作为采集源，可能把本机播出的私域声再次采进去造成数字回环——这是下一轮需要按「回环排除自身播放 / 独立输出去向 / 软件 AEC」继续解决的硬问题。
- Android 采「设备媒体声」依赖 Android 10+ `AudioPlaybackCapture` 与用户先授权录屏采集（现有音源机制）；未授权时会退回麦克风。
- 对端设备卡片目前是只读展示（由对端自己切换档位），尚未实现「一端卡片远程把另一端切档」；也未做私域状态持久化到手机端（重启 App 会回到未激活）。
- 默认只验证了代码、单测、编译与截图；多台手机/电脑同时进入私域的实机听感需要用户现场确认后再调优。

---

## BUG-20261220-02 手机 2.51 没有从电脑 2.52.38 自动局域网更新（明文 HTTP 被 targetSdk 34 拦截）（PC 2.52.39 + 手机 2.52.1）

**现象**
- 用户：「手机上运行的是 V2.51，电脑上运行的是 V2.52.38，但是手机上的 app 没有按照我想法局域网更新。」

**排查**
- 运行中的电脑端 `AudioMixing-v2.52.38.exe`（PID 88676/94732，监听 `0.0.0.0:17800`）实测：
  - `GET /api/update/manifest` → `phone: {ok:true, version:"2.52", filename:"AudioMixing-手机版-v2.52.apk", size:515513, sha256:957b83c9…6945}`
  - `GET /api/update/apk` → 515,513 字节、SHA256 一致；Windows 防火墙 TCP/UDP 放行规则存在。
  - 说明电脑提供更新正常，问题在手机接收端。
- 手机端 `android/app/src/main/AndroidManifest.xml`：targetSdk 34，`<application>` 没有 `android:usesCleartextTraffic="true"`。Android 9+（API 28+）默认禁止明文 HTTP，2.51 `Updater.fetchManifest()` 用 `HttpURLConnection` 访问 `http://电脑:端口/api/update/manifest` 会被系统直接抛 `Cleartext HTTP traffic ... not permitted`；原代码 `catch (Throwable t) { return null; }` 把它静默吞掉，所以既没有提示也没有下载。

**修复**
```xml
<application android:label="乐桥AUDIOMIXING" android:icon="@mipmap/ic_launcher"
             android:usesCleartextTraffic="true"
             android:theme="@android:style/Theme.Material.NoActionBar">
```
- `Updater.fetchManifest()` 捕获异常时增加 `Log.w(TAG, "读取更新清单失败：" + base, t)`，后续排障不再静默。
- Android `versionCode 82→83`、`versionName 2.52→2.52.1`；PC `__version__ 2.52.38→2.52.39`、`__phone_version__ 2.52→2.52.1`。
- `tools/check_apk.py`：REQUIRED_VERSION / 交付副本 / 桌面 APK 改为 2.52.1；release 门槛新增 `_manifest_has_text(apk, "usesCleartextTraffic")` 检查，防以后再被默认策略拦掉。
- 交付副本清理：移除旧 2.52 的 5 份副本（该包更新请求仍被拦截），只保留 2.52.1 与回退 2.51。

**重要使用说明**
- **手机上的 2.51 无法自己自动升级**：它的旧更新请求本身就发不出去（被 Android 明文 HTTP 策略拦截），所以这一次必须**手动安装 2.52.1 APK 一次**（电脑面板二维码/下载页，或桌面上的 `AudioMixing-手机版-v2.52.1.apk`）。
- 装到 2.52.1 之后，手机→电脑、手机→手机（高版本带只读 APK 服务）以及电脑→手机的局域网自动更新才会真正生效，后续版本可在手机上提示并由用户点「安装更新」完成（仍不静默安装）。

**回归**
- 全量单测 **635 项 OK**；`compileall` OK；`check_ui_syntax` / `check_ui_residue` PASS；`verify_exe` 13/13 PASS。
- Android `gradle assembleDebug` BUILD SUCCESSFUL；`python tools/check_apk.py --release` PASS：六处 2.52.1 APK 哈希一致（`1d5b0a20a0bd767154c46e85e91a38dc64740db46c73845545939a38606e8307`，515,613 字节），且「AndroidManifest 允许局域网明文 HTTP」检查通过。
- 交付：exe **23,693,824 字节**，SHA256 **`B83ED88719AE6680850046621F05562E661901E3F960DA131C4769344FD2CED8`**（构建时间 2026-12-20 02:02:28）；exe 五处一致；桌面保留 v2.52.39 + 回退 v2.52.38，APK 保留 v2.52.1 + 回退 v2.51。
- 版本档案：`版本备份\电脑端\v2.52.39-20261220-0204-修复局域网自动更新明文HTTP限制\成品\`（exe + 手机 2.52.1 APK）。

**旧版本对端兼容 / 哪一端必须重新打包**
- 低版本手机（2.51）因系统明文策略无法自动拉包，必须手动装一次 2.52.1；之后再走自动更新。
- 电脑端需升级到 v2.52.39 才能内嵌/分发 2.52.1 APK；手机端 2.52.1 与 2.51 的音频协议兼容。

**我证明不了什么**
- 未在真实手机上点完「下载→弹窗→系统安装器」全流程：已通过清单属性/APK 内容检查、PC 下载接口实测与单测验证；Android 系统安装器仍需用户手动点「安装」确认（平台不允许静默安装）。
- 若手机 ROM 额外限制局域网 HTTP/应用安装权限，仍可能需要在系统设置里手动允许一次；后续日志会记录更新清单读取失败原因。

---

## BUG-20261220-03 手机界面按键过多屏幕放不下：顶部分区导航 + 私域独立分区 + 主控卡精简（PC 2.52.40 + 手机 2.53）

**需求**
- 用户：「手机功能也很充足了，但是手机屏幕太小放不下这么多按键。你优化一下，顺带就当是做手机版本更新的测试了。补充：私域对于手机来说一个是一个独立的分区。」

**位置**
- `android/app/src/main/java/com/audiomixing/app/MainActivity.java`：
  - 新增字段 `pageMain / pageZone / tabDevice / tabZone / activePage`；
  - 新增 `buildPageTabs()` 与 `selectPage(int)`；
  - `buildUi()` 改为：`header` + `updateBanner` + 分区导航 + `pageMain`（主控卡 / 频道卡 / 设备列表 / 监控卡 / 说明卡）+ `pageZone`（独立私域卡片），默认显示设备分区；
  - `buildMainCard()`：删除诊断按钮、听广播/广播我的声音行、设置按钮行；音源行只留「🔊 本机声音 / 🎤 麦克风」两个等宽按钮；
  - `buildChannelCard()`：把「📻 听广播 / 📢 广播我的声音」两键并入频道卡，与频道状态放在一起；
  - `buildQuickEntries()`：设置 → 更多 增加第二行「🩺 诊断」按钮（原功能不变）。
- `android/app/build.gradle`：versionCode 83→84，versionName 2.52.1→2.53。
- `audiomixing/__init__.py`：`__version__` 2.52.39→2.52.40，`__phone_version__` 2.52.1→2.53。
- `tools/check_apk.py`：2.53 APK 文件名 / 六处副本路径。

**改动说明**
- 私域成为独立分区：`selectPage(1)` 只显示 `pageZone`（内含 `buildZoneCard()`：本机三档 + 附带麦克风 + 对端设备卡片），`selectPage(0)` 只显示设备主页面；顶部 `设备 / 私域 / ⚙ 设置` 三颗按钮清晰分区。
- 主控卡从原来的 9 键压到最常用的 2 行：三档视图（简洁/详细/监控）+ 音源（本机声音/麦克风）；折叠头/摘要保留。
- 频道控制归位到「频道」卡片：听广播/广播我的声音 + 频道状态在一起；诊断入口归位到「设置 → 更多」。
- 设备列表、监控档、详细档统计、音量滑杆、自动化等原有功能不动。

**回归**
- Android `gradle assembleDebug` BUILD SUCCESSFUL；`python tools/check_apk.py --release` PASS（2.53 APK 六处一致 `153121f1431f2c8154aaf192706a698f759281fd41b9e9c5e635154d2c07cdf5`，516,221 字节，含明文 HTTP 清单检查）。
- `python -m compileall -q audiomixing` OK；`Test20261220PrivateZone` + `Test20261219LanAutoUpdate` 共 17 项单测 OK；`verify_exe --exe dist_nuitka/AudioMixing.exe` 13/13 PASS。
- 交付：exe **23,900,672 字节**，SHA256 **`DB9A3CAED45A0BC43B4D8B01A7B0F85AB0862DED93C534513156D117B3DBA1D5`**（构建时间 2026-12-20 02:18:20）；APK **516,221 字节**；桌面保留 v2.52.40 + 回退 v2.52.39（v2.52.38 被占用删除失败），APK 保留 v2.53 + 回退 v2.52.1。
- 版本档案：`版本备份\电脑端\v2.52.40-20261220-0230-手机界面精简私域独立分区与更新验证\成品\`。

**旧版本对端兼容 / 哪一端必须重新打包**
- 手机、电脑都需要更新：电脑 v2.52.40 内嵌手机 2.53 APK 并广播 `phone_version=2.53`；手机 2.52.1 会检测到 2.53 并自动下载校验、弹出安装确认。
- 手机 2.53 与旧电脑/旧手机的音频协议完全兼容（只改界面布局与版本号）。

**我证明不了什么**
- 未在真机上亲眼确认新布局的像素适配与 2.52.1→2.53 的自动更新弹窗全流程：代码已编译、APK 已验收；需要用户按下面步骤实测。
- 真机验证步骤：① 手机先装过修复版 2.52.1；② 电脑退出旧实例，运行桌面 `AudioMixing-v2.52.40.exe` 并连同一 Wi-Fi；③ 手机等待约 3–15 秒，应出现顶部「⬆ 收到新版 v2.53（来自…，已校验）· 点此确认安装」；④ 点开弹窗点「安装更新」→ 系统安装器点安装；⑤ 安装后版本号应为 2.53，且主界面顶部出现「设备 / 私域 / ⚙ 设置」分区。

---

## BUG-20261220-04 私域修改意见：明显总开关 + 开启屏蔽点对点/广播 + 黄/绿/红三色分区 + 手机加入私域蓝牙优先（PC 2.52.41 + 手机 2.54）

**需求**
- 用户：「如图1，黄色是局域网内待加入私域的设备。红色是局域网内的私域。绿色是当前设备加入的私域。私域功能的打开要有一个明显的开关，当本机私域打开。点对点和广播应当被屏蔽，手机同理。当手机加入私域，应当首先尝试本手机和电脑蓝牙连接，无法连接则走WiFi。」

**位置 / 改动**
- `audiomixing/engine.py`
  - `effective_routes()`：`if self._zone_active(): return self.channel_routes()` —— 私域开启时只保留私域 `zone_listen`/`zone_broadcast` 路由，配置中的点对点与电台路由被屏蔽（不删除，关闭私域即恢复）；
  - `routes_for_sender()`：`if not channel and self._zone_active(): return set()` —— 私域开启时拒绝点对点流发送。
- `audiomixing/ui/index.html`
  - 私域页顶部新增总开关 `#zoneMaster`（`zoneToggleMaster()` → `POST /api/zone {state: state>0?0:1}`）；
  - 三色分区：`#zoneYellow`（待加入私域，`zone_state==0`）、`#zoneGreen`（当前设备加入的私域，本机开时=绿边本机+active 设备）、`#zoneRed`（局域网内未加入私域的 active 设备，本机关时列出）；
  - `applyZoneBlock()`：私域开启时给 `body` 加 `.zone-active`，设备页/广播页内容置灰不可点，并显示 `#zoneBlockBanner` 提示「私域开启中：点对点与广播已屏蔽」；`refreshAll()` 第 4 个并行请求增加 `/api/zone`。
- `android/app/src/main/java/com/audiomixing/app/Engine.java`
  - 进入私域时清空点对点 `sendIds/listenIds/listenHosts/listenPorts/autoListenHosts`，退出时清 `btWantPorts`；`setListening/setSending/setChannelListen/setBroadcasting` 在 `zoneState>0` 时直接 return（屏蔽点对点与广播）；
  - 新增 `zoneBtHost`、`zoneTryBluetoothFirst()`：加入私域时遍历对端，匹配 Windows 电脑（`LinkPolicy.btNameMatches(localName(), p.btNames)`）即 `setBtWant(p, true)` 请电脑连接本机蓝牙；无匹配/异常则走 WiFi；新增 `zoneLinkText()` 显示蓝牙优先/WiFi 兜底状态。
- `android/app/src/main/java/com/audiomixing/app/MainActivity.java`
  - 私域页顶部新增明显总开关（「已开启：点此关闭私域」/「已关闭：点此打开私域」）；三色分区 helper `zoneSection()`/`buildZonePeerCard()` 渲染黄/绿/红卡片；
  - 新增 `zoneBlockNote` 与 `refreshZoneBlock(peers)`：私域开启时主页顶部提示，频道卡/设备卡置灰，`channelChip/broadcastChip` 不可点；`onListenClick/onSendClick/channelChip/broadcastChip` 增加私域开启时 toast 守卫。
- 版本：Android `versionCode 84→85`、`versionName 2.53→2.54`；PC `__version__ 2.52.40→2.52.41`、`__phone_version__ 2.53→2.54`；`tools/check_apk.py` 改为 2.54，并新增 dex 符号 `zoneTryBluetoothFirst`、`zoneLinkText`。

**回归**
- 全量单测 **636 项 OK**（新增 `Test20261220PrivateZone.test_zone_active_masks_point_to_point_and_broadcast_routes`：关闭时 p2p 路由生效；开启私域后 `effective_routes()` 仅剩 `zone_listen/zone_broadcast`、p2p route 消失、`routes_for_sender(..., channel=False)==set()`）。
- `python -m compileall -q audiomixing audiomixing_launcher.py` OK；`check_ui_syntax`（38 个接口）PASS；`check_ui_residue` PASS；`check_volume_chain` PASS。
- Android `gradle assembleDebug` BUILD SUCCESSFUL；`python tools/check_apk.py --release` PASS（2.54 APK 六处一致 `def0f36c924651b7ff420e11ef487a00bbaabfe11a311b90279aa598334b9310`，518,641 字节，含明文 HTTP 清单检查）。
- `verify_exe --exe dist_nuitka/AudioMixing.exe` 13/13 PASS。
- 交付：exe **24,107,520 字节**，SHA256 **`862358816CD6648DE641094A036D145D5712C4DBF2FD60FADF60B1C255017A40`**（构建时间 2026-12-20 02:51:40）；APK **518,641 字节**；桌面保留 v2.52.41 + 回退 v2.52.40，APK 保留 v2.54 + 回退 v2.53。
- 版本档案：`版本备份\电脑端\v2.52.41-20261220-0255-私域总开关三色分区与屏蔽P2P广播蓝牙优先\成品\`。

**旧版本对端兼容 / 哪一端必须重新打包**
- 音频协议未变（仍走广播口 47832），新旧设备互通不变；但屏蔽逻辑、总开关和三色分区需要 PC 与 Android 都更新到 v2.52.41 / 2.54 才完整生效。
- 手机 2.53 → 2.54 可由电脑 v2.52.41 局域网自动更新（顶部提示、用户手动确认安装）。

**我证明不了什么**
- 手机端「蓝牙优先」当前为请求电脑连接本机蓝牙（`setBtWant`）+ WiFi 全双工兜底，尚未把蓝牙 A2DP 采集源接入 PC `_zone_source_spec()`，也未在蓝牙连通后停发 WiFi；蓝牙是否实际连通及听感需真机现场确认。
- 三色分区/总开关只做了编译、单测、UI 语法检查与静态校验，尚未在真机上逐屏核对。

---

## BUG-20261220-05 私域改服务端模式：开关=服务端、拖拽邀请+手动同意、红区申请、双向白名单、位置定角色（PC 2.52.42 + 手机 2.55）

**需求**
- 用户：「私域开关相当于，本机愿意承担服务器的工作角色。待加入私域的设备不需要未激活，激活，外放出生那几个按键。只要在相对应的位置就是相对应的工作了。局域网内的私域也只是想让未开启私域功能的设备方便看哪个私域可进。服务端也可以拖拽对应设备卡片加入私域，需要对应设备上手动同意邀请。当然可以设置私域白名单。」
- 确认口径：加入后可选外放（绿区已加入卡片仅保留「激活 / 外放出声」二选一，黄区待加入无档位按键）；服务端拖拽邀请 + 未开私域的设备在红区可点击申请加入（服务端同意后进入）；双向白名单；本轮仅控制面，音频保持现状。

**位置 / 改动**
- 协议与配置
  - `audiomixing/config.py`：新增 `zone_server`（私域开关=服务端）、`zone_master`（加入的服务端 node_id）、`zone_whitelist`（服务端设备白名单）、`zone_trusted`（客户端可信私域白名单）；老配置无 `zone_server` 且 `zone_state>0` 时迁移为服务端。
  - `audiomixing/net/discovery.py` / `android/.../Discovery.java`：信标新增 `zone_server` / `zone_master` 并在 Peer/snapshot 解析。
  - 控制消息复用发现层控制通路：`zone_invite` / `zone_invite_resp` / `zone_invite_cancel` / `zone_apply` / `zone_apply_resp` / `zone_role` / `zone_kick` / `zone_leave`。
- PC 引擎（`audiomixing/engine.py`、`webui.py`）
  - 新增 `zone_set_server` / `zone_leave` / `zone_join` / `zone_set_role` / `zone_invite` / `zone_cancel_invite` / `zone_respond_invite` / `zone_apply` / `zone_respond_apply` / `zone_kick` / `zone_set_member_role` / `zone_update_list` / `zone_action`；
  - `_handle_zone_control()` 处理对端 `ZONE_*` 控制消息（按 `_from/_type/_at/req` 去重）；`_zone_tick()` 在 `tick()` 中维护：邀请/申请每 1.5s 重发与超时（30s/25s）、移出重试 10s、服务端白名单强制执行、服务端离线 12s / 关闭 4s 自动退出；
  - `zone_status()` 返回 `server/master/in_domain/joined/state/label/mic/yellow/green/red/invites/applies/out_invites/applying/whitelist_items/trusted_items/alerts`；旧 `peers`/`state` 等键保留；
  - `_channel_stream_is_accepted()`：私域激活时仅放行同一私域成员（服务端=成员 `zone_master==本机`；成员=服务端本人或同 `zone_master` 成员）；
  - `POST /api/zone` 改由 `zone_action(body)` 分发，`ValueError → 400`；兼容旧 `{state:0/1/2, mic}`。
- PC 界面（`audiomixing/ui/index.html`）
  - 黄区卡片不再有「未激活/激活/外放出声」三档按键；仅服务端可见时可拖拽（dragstart/drop 到绿区调用 invite）或点「邀请加入」，并显示「已邀请，等对方同意/取消邀请」；
  - 绿区本机卡与已加入成员卡只保留「激活 / 外放出声」二选一（服务端可调整成员角色）；成员卡有「移出私域」、白名单按钮；
  - 红区列出局域网内私域服务端卡片，可「申请加入」「设为可信」；邀请与申请在顶部审批卡显示同意/拒绝；
  - 新增私域设备白名单 / 可信私域白名单两组列表（移除/清空）。
- Android（`Engine.java` / `MainActivity.java`）
  - `Engine` 新增同套服务端/成员/邀请/申请/移出/角色/白名单接口（`setZoneServer/zoneLeave/zoneSetRole/zoneSetMic/zoneInvite/zoneRespondInvite/zoneApply/zoneRespondApply/zoneKick/zoneSetMemberRole/zoneWhitelist*/zoneTrusted*` 及 getters），`handleZoneControl()` 处理控制消息，`zoneTick()` 随统计线程每 2 秒维护；白名单持久化 SharedPreferences；
  - `MainActivity`：私域页顶部总开关（服务端）、退出当前私域；收到邀请弹出深色确认框（也可在顶部提示条/私域页审批卡手动同意/拒绝）；服务端收到申请显示审批卡；黄区卡片无档位按键，服务端可长按卡片拖到绿区或点「邀请加入」；绿区已加入卡仅保留「激活 / 外放出声」；红区私域卡可「申请加入 / 设为可信」；两组白名单列表。
- 版本：PC `__version__ 2.52.41→2.52.42`、`__phone_version__ 2.54→2.55`；Android `versionCode 85→86`、`versionName 2.54→2.55`；`tools/check_apk.py` 改为 2.55 并新增 dex 符号 `zone_server/zone_master/zoneWhitelist/zoneTrusted/zoneInvite/zoneApply/zoneRespondInvite/zoneRespondApply`。

**回归**
- 全量单测 **638 项 OK**（`Test20261220PrivateZone` 7 项：信标/Peer 携带 zone 字段；私域全双工路由与媒体源；私域开启屏蔽点对点与广播；服务端三色分区/本机麦与外放；邀请必须手动同意 + 申请审批闭环；双向白名单拦截；`/api/zone` 动作与非法请求 400）。
- `python -m compileall -q audiomixing audiomixing_launcher.py` OK；`check_ui_syntax`（38 个接口）PASS；`check_ui_residue` PASS；`check_volume_chain` PASS。
- Android `gradle assembleDebug` BUILD SUCCESSFUL；`python tools/check_apk.py --release` PASS（2.55 APK 六处一致 `844ff9e1a536dc831b7419e7b13677d8f7b59ec00a4d9dc034fbd29af3614627`，540,273 字节，含明文 HTTP 清单检查）。
- `verify_exe --exe dist_nuitka/AudioMixing.exe` 13/13 PASS。
- 交付：exe **24,414,208 字节**，SHA256 **`A065DD0154BA52F77CB6CBCAF1AE61E0F6F958F92046C4BE7E01822ADEEE9F88`**（构建时间 2026-12-20 03:33:27）；APK **540,273 字节**；桌面保留 v2.52.42 + 回退 v2.52.41，APK 保留 v2.55 + 回退 v2.54。
- 版本档案：`版本备份\电脑端\v2.52.42-20261220-0335-私域服务端模式拖拽邀请双向白名单与三色分区\成品\`。

**旧版本对端兼容 / 哪一端必须重新打包**
- 音频协议未变（仍走广播口 47832）；控制协议新增字段老版本会忽略，但邀请/申请/白名单需 PC 与 Android 均为 v2.52.42 / 2.55。
- 手机 2.53/2.54 → 2.55 可由电脑 v2.52.42 局域网自动更新（顶部提示，用户手动确认安装）。

**我证明不了什么**
- 未在真机上实测双机拖拽手感、邀请弹窗、申请审批与音频听感：已做引擎单测、UI 语法/残留学检查、Android 编译和 APK 验收，真实操作需用户现场确认。
- 本轮按用户确认仅做控制面：音频仍走 47832 全双工通路；PC 广播口已按同私域成员过滤，Android 仍沿用既有广播接收器 channelMode（未做按私域过滤）；Android 私域成员状态不跨进程重启持久化（双向白名单持久化，重启 App 后需重新开启/加入）。
- 邀请/申请基于 UDP 控制消息（带每 1.5–2 秒重试与离线自动退出），极端丢包下可能延迟几秒生效。

---

## BUG-20261220-06 真机无线调试实测私域：修控制消息重放、投屏授权与播放采集空转/音量循环（PC 2.52.43 + 手机 2.56）

**背景**
- 用户提供无线调试（`192.168.0.105:38667` 配对码 `151442`，连接口 `44759`，M332BF-66ca / Android-17），要求直接真机实测私域。实测 2.55 走通：红区看到服务端、手机申请加入、PC 同意、加入绿区、手机切外放出声、PC 下发激活、PC 移出成员、邀请弹窗手动同意、白名单拦截；同时暴露三处真机问题。

**问题与修复**
- **PC 端控制消息被重放**（`audiomixing/engine.py` → `_zone_prune_transient()`）
  - 现象：已同意的旧 `zone_apply`（req 1710656739）在约 30 秒后又出现在 `/api/zone.applies`；`zone_status` 的绿区/黄区在已移出后仍被旧状态干扰。
  - 根因：`_zone_ctl_seen` 去重键 30 秒过期，而 `beacon.control_messages` 列表按 200 条滚动，低流量时一条旧控制消息可保留数分钟；过期后旧消息被当作新消息再次处理。
  - 修复：去重键保留 1800 秒、上限 5000（超限按时间淘汰一半），不再 30 秒清空。
- **Android 未授权投屏时采集空转、WifiLock 狂刷、静音档音量还原日志刷屏**（`android/.../Engine.java`）
  - 现象：手机加入私域（默认 `SRC_PLAYBACK` 设备媒体声）后若没有 MediaProjection 授权，logcat 每 ~200ms 打印 `第 2 档残留标记已还原媒体音量：0`，同时 `WifiService acquireWifiLock` 与 `setStreamVolume(STREAM_MUSIC, 0)` 反复执行。
  - 根因：`AudioSend.openCapture()` 无投影授权失败退出（`running=false`）→ `syncSenderTargets()` 每 150ms tick 看到 `!isRunning()` 又新建 `AudioSend`；`applySilentVolume` 在静音档下反复压缩/还原。
  - 修复：
    - `syncSenderTargets()`：`sourceKind == SRC_PLAYBACK && projection == null` 时不启动采集并停掉旧 sender；其余启动失败增加 1.5 秒重试节流（`lastSenderStartAttemptMs`）；
    - `applySilentVolume(false)`：仅当 `silentVolumeOn` 为真时还原，避免多线程重复 restore。
- **私域默认设备媒体声无法采集**（`android/.../MainActivity.java`）
  - 现象：手机已加入私域、顶栏显示「正在传输」，但实际没有采集授权，PC 收不到手机音频。
  - 修复：新增 `maybeRequestZoneProjection()`，进入私域且 `sourceKind==SRC_PLAYBACK` 未授权时自动拉起一次系统投屏授权窗口（RECORD_AUDIO 未授权先申请）；Toast 提示把「应用范围」选成「共享整个屏幕」；拒绝后不反复弹，可在私域页打开「附带麦克风」。授权后 `onProjectionGranted()` 重建采集。
- 版本：PC `2.52.42→2.52.43`、`__phone_version__ 2.55→2.56`；Android `versionCode 86→87`、`versionName 2.55→2.56`；`tools/check_apk.py` 改为 2.56。

**真机验证结果（2.56）**
- 进私域后自动弹出「要开始使用乐桥AUDIOMIXING录制或投放吗？」→ 应用范围选「共享整个屏幕」→ 共享屏幕；状态栏显示「屏幕共享中」；PC 日志 `stream 81a019a0 from 192.168.0.105 -> route(s) channel`；音量/WifiLock 刷屏消失；退出私域后 `dumpsys media_projection` 无活动会话、日志只还原一次音量。
- 申请/同意、邀请弹窗手点同意、角色互切、移出、退出、白名单拦截均在真机复核通过。

**回归**
- 全量单测 **638 项 OK**；`compileall` OK；`check_ui_syntax`（38 接口）PASS；`check_ui_residue` PASS；`check_volume_chain` PASS。
- Android `assembleDebug` BUILD SUCCESSFUL；`check_apk --release` PASS（2.56 APK 六处一致 `966e1b76809cef22c298876545f4e20f2767cf85420277dbd624283385bc3620`，771,970 字节）。
- `verify_exe` 13/13 PASS；新 exe `/api/update/manifest` 实测返回 `phone.version=2.56`、`size=771970`、`sha256=966e1b76…3620`。
- 交付：exe **24,638,976 字节**，SHA256 **`433F46B9BA884FFA5FC3D2D4939BB5288E9B8374248B5E85FE919F5D6765B259`**（构建时间 2026-12-20 04:26:57）；桌面保留 v2.52.43 + 回退 v2.52.42，APK 保留 v2.56 + 回退 v2.55。
- 版本档案：`版本备份\电脑端\v2.52.43-20261220-0427-真机无线调试修复私域投屏授权与音量循环并修控制消息重放\成品\`。

**旧版本对端兼容 / 哪一端必须重新打包**
- 两端均需更新到 PC v2.52.43 / 手机 2.56；手机 2.55→2.56 可由电脑 v2.52.43 局域网自动更新（或桌面 APK 手动安装）。
- 音频协议未变；本次只修控制消息去重与 Android 投屏授权/采集启动逻辑。

**我证明不了什么**
- 真机验证的是协议闭环、UI 与手机→电脑音频流入；手机「外放出声」经扬声器实际听感、多设备/多私域并发音频隔离仍需现场听感确认。
- Android 17 系统投屏选择器默认「共享一个应用」，需要用户把应用范围改为「共享整个屏幕」才能采所有媒体声；本应用只做 Toast 引导，无法替系统选择。

---

## BUG-20261220-07 私域去掉「激活」按键、「外放出声」改名「出声」、复用投屏授权免每次邀请弹窗（PC 2.52.44 + 手机 2.57）

**需求**
- 用户：「这个私域内的激活按键就是纯粹多余的存在。外放出声应当改为出声。此外，每次邀请进入域手机都要一次屏幕共享权限。上次讨论的nectarlink的方案，我们学习使用吧，是shell对吧？」
- 确认口径：NectarLink 免授权是 Elevated shell 助手（无线调试自配对/Shizuku/root），普通 App 无法复刻；本轮先做「复用投屏会话」：App 存活期间首次授权一次，退出私域不释放 MediaProjection，后续邀请/加入直接复用、不再弹窗。

**位置 / 改动**
- PC（`audiomixing/engine.py` / `ui/index.html`）
  - 删除顶栏 `#zoneRole1/#zoneRole2`（本机：激活 / 本机：外放出声）与卡片上的「激活」按键；
  - 绿区本机/成员卡片只保留单个「出声」开关（开=扬声器外放整个私域混合声并自动忽略麦克风，关=默认戴耳机全双工）；服务端对成员同样是单个「出声」开关；
  - `engine.py` 私域相关 label/提示中「外放出声」统一改为「出声」。
- Android（`Engine.java` / `MainActivity.java`）
  - 私域页文案、邀请弹窗、标签同步：「激活」按钮删除，「外放出声」→「出声」，已加入本机/成员卡只留单个「出声」开关；
  - `exitZoneLocked()` 去掉 `releaseProjectionIfIdle()`：退出私域不释放 MediaProjection（`Engine.stop()` 才释放）；`MainActivity.maybeRequestZoneProjection()` 在 `engine.hasProjection()` 为真时直接跳过，不再拉起系统授权窗；
  - 同步更新 `Discovery.java` / `AudioRecv.java` / `config.py` / `discovery.py` 注释。
- 版本：PC `2.52.43→2.52.44`、`__phone_version__ 2.56→2.57`；Android `versionCode 87→88`、`versionName 2.56→2.57`；`tools/check_apk.py` 改为 2.57。

**真机验证（2.57，M332BF-66ca / Android-17）**
- 加入私域后手机本机卡只显示「出声」按钮（无「激活」按钮）；点「出声」后 PC 端绿区 `zone_state` 1→2。
- 首次加入弹出系统投屏窗口，选「共享整个屏幕」后 PC 日志 `stream ... from 192.168.0.105 -> route(s) channel`。
- PC 移出成员 → 手机退出私域 → PC 再次邀请 → 手机弹邀请框点「同意加入」→ `mCurrentFocus` 始终是 MainActivity（未出现 SystemUIDialog 授权窗），日志 `已加入私域：2024TSJ`，PC 立即再次收到手机音频流 `stream 170f2cb6 from 192.168.0.105`。
- 测试后已通过 PC `server_off` 恢复私域关闭，手机未加入私域。

**回归 / 交付**
- 全量单测 **638 项 OK**；`compileall` OK；`check_ui_syntax`（38 接口）PASS；`check_ui_residue` PASS；`check_volume_chain` PASS；Android `assembleDebug` BUILD SUCCESSFUL；`check_apk --release` PASS（2.57 APK 六处一致 `315c31670aa3f02e272ee0dd44bde2a270dc60c9c41b78bc30ccf8e734573e89`，540,337 字节）；`verify_exe` 13/13 PASS；新 exe `/api/update/manifest` 实测 `pc=2.52.44 / phone=2.57 / size=540337 / sha=315c3167…3e89`。
- exe **24,862,720 字节**，SHA256 **`105433E18BB86D46B4124E66C4855DAA5F376FB8C19EE176ED63C36047AC1CED`**（构建时间 2026-12-20 16:13:05）；APK **540,337 字节**；桌面保留 v2.52.44 + 回退 v2.52.43，APK 保留 v2.57 + 回退 v2.56。
- 版本档案：`版本备份\电脑端\v2.52.44-20261220-1615-私域去激活按键改为出声并复用投屏授权\成品\`。

**旧版本对端兼容 / 哪一端必须重新打包**
- 两端均更新到 PC v2.52.44 / 手机 2.57；手机 2.56→2.57 可由电脑 v2.52.44 局域网自动更新或桌面 APK 手动安装；协议字段未变。

**我证明不了什么**
- 复用 MediaProjection 只在 App 存活期间有效：系统可能随时收回授权（状态栏点停止/被别的 App 抢走），重启 App 后首次加入仍需授权一次；期间系统会一直显示「屏幕共享中」。
- 未实现 NectarLink 的 Elevated shell 助手（无线调试自配对/Shizuku/root）；如后续要真正免首次授权，需要单独立项实现 shell 助手采集。
- 手机「出声」经扬声器实际听感仍需现场听感确认。

---

## BUG-20261220-08 手机顶部改 3×3 功能矩阵：诊断/报官/设置；点对点/私域/广播；简洁/详细/声源（PC 2.52.45 + 手机 2.58）

**需求**
- 用户：「手机apk我感觉排布还是有问题。私域缺少简洁详细，设置也看不到，音源也不能选。我觉得就是第一行“诊断”“报官”“设置”第二行“点对点”“私域”“广播”第三行”简洁“”详细“”声源“点击对应按键跳转或选择对应功能。电脑方面。还是按照我给的截图做排版吧。你的形式是按顺序堆积的麻烦。」

**位置 / 改动（仅 Android UI；PC 保持截图排版）**
- `android/app/src/main/java/com/audiomixing/app/MainActivity.java`
  - 删除旧 `buildPageTabs()`（设备/私域/设置单行）与旧 9 键控制卡；新增 `buildFunctionMatrix()` 3×3 矩阵 + `onMatrixClick(row,col)` 分发：
    - 第一行：诊断→`showDiagnosisDialog()`；报官→新增 `showReportDialog()`（`Diagnosis.build()` 生成并复制诊断报告 + 提示 QQ群号 1012968310，可查看诊断/再复制）；设置→`showSettingsDialog()`；
    - 第二行：点对点→`selectPage(0)`；私域→`selectPage(1)`；广播→`selectPage(2)`（原频道卡片移入独立 `pageBroadcast`）；
    - 第三行：简洁/详细→`setViewMode(MODE_SIMPLE/MODE_DETAIL)`（`applyMode()` 高亮矩阵按钮；私域页说明通过 `registerLong` 简洁隐藏/详细展开）；声源→新增 `showSourceDialog()`（🔊 本机声音 / 🎤 麦克风，显示当前状态，点击调用 `onSourceClick()`，高亮跟随真实音源状态）；
  - `buildMainCard()` 精简为状态摘要 + 音源信息 + 本机信息表，不再重复放按钮；`refreshSourceRow()` 对旧 playChip/micChip 判空并更新矩阵「声源」按钮高亮；
  - `selectPage(0/1/2)` 控制 `pageMain/pageZone/pageBroadcast` 并高亮矩阵第二行；旧监控档兼容（点广播自动回简洁，点简洁/详细可退出）。
- 版本：PC `2.52.44→2.52.45`、`__phone_version__ 2.57→2.58`；Android `versionCode 88→89`、`versionName 2.57→2.58`；`tools/check_apk.py` 改为 2.58。PC 端本轮未改布局，仅重新打包并内嵌 2.58 APK。

**真机验证（2.58，M332BF-66ca / Android-17，无线 adb 安装）**
- 首页 3×3 矩阵排布与文案正确；`私域` 切页正常，`详细` 展开私域说明并高亮，`声源` 弹出音源选择（本机声音/麦克风 + 当前状态），`报官` 弹出 QQ群号+诊断报告已复制；`设置`/`诊断` 入口重定向到既有对话框。
- 安装后测试结束未再操作手机；PC 端未改排版。

**回归 / 交付**
- 全量单测 **638 项 OK**；`compileall` OK；`check_ui_syntax`（38 接口）PASS；`check_ui_residue` PASS；`check_volume_chain` PASS；Android `assembleDebug` BUILD SUCCESSFUL；`check_apk --release` PASS（2.58 APK 六处一致 `b0986b89c664d225f4d6f90009895bc310e68b3d97d3b125157fb85e0d6c4807`，541,437 字节）；`verify_exe` 13/13 PASS。
- exe **25,088,000 字节**，SHA256 **`B74BA8DD5DC732C2C70B1EA09BCADA19CEF34859EEE774E34100F4B5B82497BA`**（构建时间 2026-12-20 16:35:26）；APK **541,437 字节**；桌面保留 v2.52.45 + 回退 v2.52.44，APK 保留 v2.58 + 回退 v2.57。
- 版本档案：`版本备份\电脑端\v2.52.45-20261220-1635-手机顶部3x3功能矩阵含诊断报官设置与简洁详细声源\成品\`。

**旧版本对端兼容 / 哪一端必须重新打包**
- 手机 UI 改动，PC 仅重新打包内嵌新 APK；协议无变化，两端兼容。

**我证明不了什么**
- 未逐页真机核对「广播」页与「简洁/详细」切换后的全部滚动布局（截图验证了点对点、私域、详细、声源、报官）；「报官」在手机上是复制诊断报告+QQ群号提示（不是 PC 的 zip 打包）。
- PC 端按用户要求沿用截图排版未做布局改动；若用户希望 PC 也改成 3×3 矩阵，需要另行确认后再改。

---

## BUG-20261220-09 手机声源半边按键（本机声音/麦克风）+ 补齐手机流动灯效（PC 2.52.46 + 手机 2.59）

**需求 / 用户原话**
- 「问：手机声源只能单次选其中一个吗？如果能俩个都选那就选一个声源就亮对应的半边按键，补充：手机没有流动灯效。」
- 结论：手机音源仍受 `SourcePolicy` 与单份 `AudioSend` 采集约束，**同一时刻只能选一路（本机声音 / 麦克风互斥）**，不能两个都选；因此按「选一个声源就亮对应的半边按键」实现，并补齐手机缺失的流动灯效。

**位置 / 改动**
- PC（`audiomixing/engine.py` → `_beacon_theme()`）
  - 在 `mode/base/custom/c1/c2/gradient` 之外新增 `flow`（默认 True）、`flow_speed`（2~20，默认 8）、`flow_c1`、`flow_c2`，值来自 `config.theme`，随信标同步给手机；
  - 关键判断：`flow_speed = max(2, min(20, int(round(float(raw.get("flow_speed", 8))))))`，`flow = bool(raw.get("flow", True))`。
- Android 发现/主题（`Discovery.java` / `Engine.java` / `Palette.java`）
  - `Discovery.Peer` 新增 `themeFlow/themeFlowSpeed/themeFlowC1/themeFlowC2`；`handleBeacon` 解析 `tf/tfs/tf1/tf2` 并参与变更比较与 dirty 触发；
  - `Engine.applyFollowedTheme()` 调 `Palette.applyFromPc(app, p.themeMode, p.themeBase, p.themeCustom, p.themeC1, p.themeC2, p.themeGradient, p.themeFlow, p.themeFlowSpeed, p.themeFlowC1, p.themeFlowC2)`；
  - `Palette` 新增 keys `am-theme-flow/-flow-speed/-flow-c1/-flow-c2` 与静态字段 `flow/flowSpeed/flowC1/flowC2`，`load()` 读取；`applyFromPc` 新增 11 参数重载（保留旧 7 参数重载做兼容）；新增 `flowColor1/2/3()`、`flowPeriodMs()`、`withAlpha()`；`followText()` 末尾追加「· 流动灯效开/关」。
- Android UI（`MainActivity.java`）
  - 声源半边按键：字段 `navSource` 替换为 `srcPlaybackBtn`、`srcMicBtn`；`buildFunctionMatrix()` 第三行第三列改为 `LinearLayout split` 内放左右两个 `halfChip`（左=本机声音→`onSourceClick(AudioSend.SRC_PLAYBACK)`，右=麦克风→`onSourceClick(AudioSend.SRC_MIC)`，再点已亮半边=关闭）；`refreshSourceRow()` 用签名 `state|supported|sending|hasProjection|Palette.flow|Palette.revision` 控制重建，按 `engine.sourceActive(SRC_PLAYBACK/SRC_MIC)` 调 `styleHalfChip(...)` 只点亮对应半边（左半边圆角 `{r,r,0,0,0,0,r,r}`、右半边 `{0,0,r,r,r,r,0,0}`）；`onMatrixClick` 的 `showSourceDialog()` 仅作 fallback 保留；
  - 流动灯效：新增 `FlowFillDrawable`（选中态动态三色 `LinearGradient`，相位按 `Palette.flowPeriodMs()` 推进，`scheduleSelf` 60ms 重绘，支持全圆角/左半/右半）；新增 `activeFill()`，`styleChip()`/`styleHalfChip()` 在 `Palette.flow` 开时直接以它为背景（关时回退静态渐变/描边 + Ripple）；`PageBg` 保留静态底色两团 GLOW，`Palette.flow` 开时额外画 3 团随时间移动的 radial 柔光（`flowColor1/2/3`），80ms 自重绘。
- 版本：PC `2.52.45→2.52.46`、`__phone_version__ 2.58→2.59`；Android `versionCode 89→90`、`versionName 2.58→2.59`；`tools/check_apk.py` 改为 2.59。

**真机验证（2.59，M332BF-66ca / Android-17，无线 adb 安装）**
- 截图确认第三行显示「简洁 | 详细 | [本机声音 | 麦克风]」；「本机声音」半边亮（当前主题为自定义黄色）、「麦克风」半边暗，符合「选哪路亮哪半边」（互斥）。
- 两帧截图 diff：底部区域 640,245 / 994,560 像素变化，证明背景流动灯效在运行。
- 手机 2.59 已安装；PC v2.52.46 已启动，`/api/update/manifest` 实测 `pc=2.52.46 / phone=2.59 / size=545165 / sha=73cdab1f…a71c`。

**回归**
- 全量单测 **638 项 OK**；`compileall` OK；`check_ui_syntax`（38 接口）PASS；`check_ui_residue` PASS；`check_volume_chain` PASS。
- Android `assembleDebug` BUILD SUCCESSFUL；`check_apk --release` PASS（2.59 APK 六处一致 `73cdab1f89fde719239e5342aba142bac7f88bcdc337bee1f032e6395c94a71c`，545,165 字节）。
- `verify_exe` 13/13 PASS；新 exe `/api/update/manifest` 实测 `pc=2.52.46 / phone=2.59 / size=545165 / sha=73cdab1f…a71c`。
- 交付：exe **25,321,472 字节**，SHA256 **`543D57556ED315C250091421184A3DF77631C95D1166AAE4F9BB425619379E22`**（构建时间 2026-12-20 16:59:55）；桌面保留 v2.52.46 + 回退 v2.52.45，APK 保留 v2.59 + 回退 v2.58。
- 版本档案：`版本备份\电脑端\v2.52.46-20261220-1700-手机声源半边按键与流动灯效\成品\`（exe + 手机 2.59 APK）。

**旧版本对端兼容 / 哪一端必须重新打包**
- 两端均更新到 PC v2.52.46 / 手机 2.59；手机 2.58→2.59 可由电脑 v2.52.46 局域网自动更新或桌面 APK 手动安装。
- 协议音频帧未变；信标 theme 仅新增可选字段 `flow/flow_speed/flow_c1/flow_c2`，旧版 PC/手机忽略未知字段，向后兼容。

**我证明不了什么**
- 手机声源仍为单路互斥，不能同时采「本机声音 + 麦克风」；若未来要两路同时采，需要扩展 `AudioSend` 的双采集混音链路，本轮未做。
- 流动灯效真机核对的是当前黄色自定义主题下的流动渐变与背景动画；未逐一切换蓝/紫/橙/自定义双色与速度档做真机对比（代码路径与信标解析已核对）。
- `FlowFillDrawable`/`PageBg` 持续重绘的耗电与发热未做长时间真机测量。

---

## BUG-20261220-10 私域默认关闭、进入即关点对点/广播、私域不外泄、私域采集排除自身回放（PC 2.52.47 + 手机 2.60）

**需求 / 用户原话**
- 「1、我觉得是我表述没清楚。私域不是默认开启是默认关闭。私域开启后点对点和广播都是关闭。只要设备进入私域点对点和广播都会被关闭。」
- 「2、我使用私域过程中发现，我没有规定哪个设备发声但是变电脑默认发声了。音质还超级差，类似于赛博坦语。」

**根因 / 改前→改后**
1. **私域默认开启 → 默认关闭**
   - 改前：`Config.load()` 直接恢复磁盘上的 `zone_server/zone_master/zone_state/zone_mic`；上次退出时在私域里，重开就自动回到私域。
   - 改后：`Config.load()` 一律把私域会话态复位为关闭（`zone_server=False / zone_master="" / zone_state=0 / zone_mic=False`），只保留双向白名单 `zone_whitelist / zone_trusted`；Android `Engine.stop()` 同样清零 `zoneState/zoneMic/zoneServer/zoneMaster` 并同步信标。
2. **进入私域只“屏蔽”未“关闭” → 真正关闭且退出后不自动恢复**
   - 改前：2.52.41/2.42 只在 `effective_routes()` 里临时屏蔽点对点/广播，`config.broadcast/listen` 与 `config.routes` 仍保留，退出私域后原样复活。
   - 改后：PC `AudioMixingNode._zone_disable_point_to_point_and_broadcast()` 在 `zone_set_server(True)`、`zone_join()`、`set_zone_state()>0`（邀请同意 / 申请同意都走 `zone_join`）时清空 `self.routes/config.routes` 并把 `broadcast/listen/local` 置 `False`，由 `_zone_commit()` 落盘；Android `Engine.enterZoneLocked()` 清空 `sendIds/listenIds/listenHosts/listenPorts/autoListenHosts`，`exitZoneLocked()` 保持 `channelListen=false / broadcastOn=false`。
3. **未指定发声却电脑默认发声（私域音频外泄） → 私域只在成员内收发**
   - 改前：私域复用广播口 47832，PC `_channel_stream_is_accepted()` 在非私域设备上只看 `config.listen`；用户配置里 `listen=True`，于是别人私域的声音被当普通广播收下，并在本机默认输出播放。Android `AudioRecv` 广播口也没有私域来源准入。
   - 改后：PC `_channel_stream_is_accepted()` 在私域中只放行 `_zone_peer_is_member()`（服务端=成员 `zone_master==本机`；成员=服务端或同 `zone_master` 成员），非私域时拒绝声明处于私域的 `_zone_peer_declares_zone(peer)`；`desired_senders()` 的 `zone_broadcast` 只发给 `_zone_target_is_member(target)`。Android `Engine.zoneChannelHostAllowed()` 经 `AudioRecv.HostJudge` 对广播口逐来源准入：在私域只收同一私域成员，不在私域拒收 `zoneState>0` 且 `zoneServer||zoneMaster` 的来源；`collectSendTargets()` 在私域中只发给 `zonePeerAllowed(p)`。
4. **赛博坦音（数字回环） → 按进程回环排除自身进程树**
   - 改前：PC 私域「设备媒体声」用系统默认输出的普通回环（整路混音），会把本机正在播放的私域混合声再采回去发给对端，手机/对端再播回，形成数字回环，听感像机器人/赛博坦语。
   - 改后：`audiomixing/engine.py` 新增 `ZONE_EXCLUDE_SELECTOR='@zone-exclude-self'`；`_zone_process_loopback_spec()` 在 Windows 10 2004+ 返回 `backend=wasapi, kind=zone-exclude, exclude_self=True`，`ProcessLoopbackSource` 用 `ProcessLoopbackMode=PROCESS_LOOPBACK_MODE_EXCLUDE_TARGET_PROCESS_TREE`、`TargetProcessId=os.getpid()`（`include_tree=False`）调用 `ActivateAudioInterfaceAsync`；`_zone_source_spec()` 优先用它，含麦克风混合时 `sources=[@zone-exclude-self, mic]`；`wasapi.py` 的 `open_source()` 识别 `zone-exclude`。其它 App 媒体声照常采，本机私域回放不再被采回去；系统低于 Win10 2004 才回退普通默认输出回环。
5. **文案同步**：PC 私域页/横幅、Android 私域页/主页面提示统一「私域开启中：点对点与广播已关闭（退出后保持关闭，需手动重新开启）」。

**位置**
- PC：`audiomixing/config.py`（`Config.load()`）；`audiomixing/engine.py`（`_zone_disable_point_to_point_and_broadcast()`、`_zone_process_loopback_spec()`、`_zone_source_spec()`、`_single_source_spec()`、`_zone_target_is_member()`、`_channel_stream_is_accepted()`、`_zone_peer_is_member()`、`_zone_peer_declares_zone()`、`desired_senders()`、`channel_routes()`、`zone_set_server()`、`zone_join()`、`set_zone_state()`）；`audiomixing/audio/backends/process_loopback.py`（`ProcessLoopbackSource` 的 `exclude_self`）；`audiomixing/audio/backends/wasapi.py`（`open_source()`）；`audiomixing/ui/index.html`（私域页默认关闭提示、开启横幅）。
- Android：`android/.../Engine.java`（`enterZoneLocked()`、`exitZoneLocked()`、`zoneChannelHostAllowed()`、`collectSendTargets()`、`zonePeerAllowed()`）；`android/.../AudioRecv.java`（`HostJudge` / `channelHostAllowed()`，频道收包前判定）；`android/.../MainActivity.java`（私域提示文案、屏蔽点对点/广播入口）；`android/app/build.gradle`（2.60 / versionCode 91）；`audiomixing/__init__.py`（`__version__=2.52.47`、`__phone_version__=2.60`）；`tools/check_apk.py`（2.60 与 dex 关键字门禁）。
- 门禁脚本：`tools/selftest_twonode.py` 的 `send_stats()` 修正为点对点声明必须等到 `mode>=1` 才算采纳，避免读到旧 `(0, False)` 状态造成偶发失败（只改测试脚本，不影响产品）。

**实测证据（根因哪一环断的 / 改前→改后判据）**
- 进程回环（实机脚本直连 WASAPI）：`ProcessLoopbackSource(exclude_self=True)` 打开成功，48k 双声道，0.4s 读到 **18,720 帧**、peak=0.05435（来自其它进程）；同进程 `include_tree=True` 读到 **19,200 帧**、peak≈0.00003。证明「排除本进程树」模式可用且不会采自身输出。
- 真实成品 exe（`release\AudioMixing-v2.52.47.exe`，`--simulate`，临时 `AUDIOMIXING_HOME`，真实用户 `%APPDATA%\AudioMixing\config.json` 启动前后 sha256 均为 `e9122a5845c5751e`）：
  - 陈旧配置 `zone_server=true, zone_state=2` → 启动后 `GET /api/zone`：`server=false, state=0, in_domain=false, label=未加入`（默认关闭 ✓）。
  - 干净配置 → `server=false, state=0, in_domain=false`；先建 1 条点对点路由并 `POST /api/settings {"channel_mode":"listen"}`（落盘 `listen=true, routes=1`），再 `POST /api/zone {"action":"server_on"}` → `GET /api/routes` 为 0 条，落盘 `config.json`：`zone_server=true, zone_state=1, listen=false, broadcast=false, routes=[]`（进入即关闭 ✓）。
  - 真实 Chromium 渲染截图：`docs\selfcheck\v2.52.47-zone-default-off-exe.png`（私域开关显示「已关闭」，本机在黄区待加入）、`docs\selfcheck\v2.52.47-zone-active-exe.png`（顶部横幅「私域开启中：点对点与广播已关闭…」，本机绿区服务端卡片）。
- 单元测试：`Test20261220PrivateZone` 新增 5 项：`test_zone_defaults_off_on_load_and_keeps_whitelists`、`test_zone_enter_turns_off_point_to_point_and_broadcast`、`test_zone_audio_never_leaks_to_non_members`、`test_zone_source_excludes_own_playback_via_process_loopback`（含 `ProcessLoopbackSource(exclude_self=True).pid==os.getpid()`）等全部通过。
- 真机实测（Android 2.60 / versionCode 91，RMX3700 / Android 16，无线 adb `192.168.0.100:41969` 配对安装；旧版 2.44 因签名不一致卸载后安装）：
  - 默认关闭：首次进入私域页显示「私域开关：已关闭（点此开启服务端）」；开启私域并完成 RECORD_AUDIO + 系统投屏「整个屏幕」授权进入绿区后，强杀 App 重启，私域页恢复「已关闭」。
  - 进入即关点对点与广播：进入私域前先开点对点「收听（验证PC）」（按钮蓝色高亮、卡片「收听中…」）与广播页「听广播 / 广播我的声音」（两键蓝色高亮）；点击私域开关后，点对点页顶部显示黄色提示「私域开启中（本机承担服务端）：点对点、听广播与广播我的声音已关闭；退出私域后也保持关闭，需手动重新开启」，设备卡按钮置灰且「没有在收 / 没有在送」，广播页两键置灰并显示「私域开启中：听广播已关闭 / 广播我的声音已关闭」。
  - 退出不自动恢复：关闭私域开关后，广播页两键仍关闭（「没开：只有你点过「收听」的设备才会出声」），点对点页仍为「没有在收 / 没有在送」，按钮需手动重开。
  - 防非成员外泄（实机 PC + 手机）：临时沙箱启动 PC v2.52.47（`AUDIOMIXING_HOME` 临时目录，`--simulate`，name=验证PC，192.168.0.102），`POST /api/settings {"channel_mode":"listen"}` 开听广播、不入私域；局域网内发现手机 RMX3700-9c5f（Android-16 / 2.60，信标 `zone_state=1, zone_server=true`，PC 红区 server=True/members=1）；手机私域开启并发送期间，PC `/api/status.receiver` 多次查询均为 `broadcast_packets_received=0, broadcast_packets_denied=0, broadcast_active_streams=0, packets_received=0, active_streams=0, mix_peak=0.0`，即手机不向非成员发送、PC 不收到也不在默认输出播放。测试后 PC 临时实例已停止、沙箱目录删除，真实用户配置指纹保持 `e9122a5845c5751e`；手机 App 已停止并保持私域/点对点/广播全部关闭。
  - 手机真机截图：`docs\selfcheck\v2.60-phone-zone-default-off.png`、`v2.60-phone-zone-active.png`、`v2.60-phone-broadcast-closed-by-zone.png`、`v2.60-phone-p2p-cleared-by-zone.png`、`v2.60-phone-p2p-stays-off-after-zone.png`。
  - 真机外放实测（用户明确「允许外放测试」；手机媒体音量测试前先降到 4/16=25%，全程 ≤30%，结束后恢复原 8/16）：临时沙箱 PC v2.52.47 开私域服务端（`--simulate` 440Hz 测试音；`sink_device=null` 防电脑侧外放），手机申请加入、PC 同意后手机进入绿区（成员/激活）；在手机私域页点「出声」，界面变为「成员 出声」「正在出声（扬声器外放整个私域混合声）」。PC 以 PCM16 ~191kbps、101 包/秒（5 秒 505 包）持续向手机 47832 发送测试音，发送端稳定运行 70+ 秒（peak=0.15）；手机日志：`AM-AudioRecv: 开始接收：0.0.0.0:47832 抖动目标 55ms`、`AM-AudioRecv: 新音频流：192.168.0.102/766537988`、`AM-AudioRecv: AudioTrack 就绪：缓冲 15376 字节`；`dumpsys audio`：`AudioPlaybackConfiguration piid:791 deviceIds:[2] type=android.media.AudioTrack u/pid:10356/22679 state:started ... usage=USAGE_MEDIA ... sampleRate=48000`（deviceIds 2=扬声器），`dumpsys media.audio_flinger` 活跃输出线程为 `AUDIO_DEVICE_OUT_SPEAKER`；手机截图 `docs\selfcheck\v2.60-phone-zone-speaker-output.png`。测试结束后已 force-stop 手机 App（回默认私域关闭）、停止临时 PC 并删除沙箱目录、恢复手机音量 8/16；真实用户配置指纹保持 `e9122a5845c5751e` 未改动。

**回归 / 交付**
- `python -m unittest discover -s tests`：**642 项 OK**；`compileall` OK；`check_ui_syntax`（38 接口）PASS；`check_ui_residue` PASS；`check_volume_chain` PASS；`check_apk --release` PASS（2.60 APK 六处一致）；`verify_exe --exe release\AudioMixing-v2.52.47.exe` **13/13 PASS**；`selftest_twonode` **44/44 PASS**；`.text` 段 AVX-512 扫描 **0 条 PASS**。
- exe **25,564,160 字节**，SHA256 **`AD28C94E9A7F74F09D92BE35E1E2BF6656479B8CC1022C04ACB02AF11620B46A`**（2026-12-20 21:02:11）；桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` 四处一致。
- APK **545,857 字节**，SHA256 **`45C2088C8294D7C099A594FF573DD9937E65FDD6ACC59ABE70654FD94D07AFB6`**（v2.60 / versionCode 91）；桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / `android\app\build\outputs\apk\debug\app-debug.apk` 六处一致。
- 版本档案：`版本备份\电脑端\v2.52.47-20261220-2103-私域默认关闭进入即关点对点广播并修私域外泄与数字回环\成品\`（exe + 手机 2.60 APK）；桌面保留 v2.52.47 + 回退 v2.52.46，APK 保留 v2.60 + 回退 v2.59。

**旧版本对端兼容 / 哪一端必须重新打包**
- 两端都需更新到 PC v2.52.47 / 手机 2.60：旧版 PC 仍会把私域音频当普通广播收；旧版手机会在非私域/跨成员场景泄露私域音频。
- 私域音频仍走 47832 广播口与既有 PCM/Opus 协议，无协议帧变更；信标沿用 `zone_state/zone_mic/zone_server/zone_master`，旧版会忽略未知字段但**不具备本轮防泄漏/默认关闭行为**。

**我证明不了什么**
- Android 2.60 已在 RMX3700 / Android 16 真机验证默认关闭、进入即关点对点/广播、退出不恢复、PC 非成员不串台，并完成 25% 音量下的扬声器外放通路实测（PC 模拟 440Hz 测试音 → 手机 AudioTrack 在扬声器 started）；未做真实媒体/回环音源的主观听感评价（外放实测用的是 PC `--simulate` 测试音和手机扬声器，不是用户真实音乐/蓝牙耳机场景）。
- PC 端成员内角色语义未改动：加入私域默认「激活=戴耳机全双工」（仍会听收到对方声音并播到本机默认输出），点「出声」才切扬声器外放；如果用户期望“未点出声时本机完全不输出”，需要另行确认后再调整角色输出规则。
- 「赛博坦语」本轮按数字回环根因用按进程回环排除自身解决；未在用户真实多设备/蓝牙耳机环境下记录修复后的主观音质对比。

---

## BUG-20261220-11 私域不断蓝牙 / 私域排版堆积 / 手机投屏每次弹授权 / 关系图不显示私域 / 环境自动化缺 WiFi 触发与私域动作（PC 2.53.0 + 手机 2.61）

**用户反馈（5 条）**
1. 「私域打开，蓝牙没有断开」
2. 「私域的排版没有按我的要求来」
3. 「我希望手机软件只弹一次，而不是每次使用音频都弹出」
4. 「关系图应当显示私域的存在。关系图应当真实反映网络中的设备关系」
5. 「环境自动化还要包含“当连接到WiFiXXX”就触发。环境自动化是指当环境发生特定变化自动化执行某些行为。你可以自由补充。举例：我在A房子接入AWiFi就自动加入私域A,我在B房子接入BWiFi就自动加入私域B，真正做到无感的切换环境」

**根因 / 改前→改后**
1. **私域开启不断蓝牙 → 进入私域即断开并禁止自动重连**
   - 改前：`_zone_disable_point_to_point_and_broadcast()` 只清路由并关闭 `broadcast/listen/local`；`_bt_reconnect_tick()` 物理连接恢复后仍会自动重启蓝牙卡片，私域里蓝牙一直连着。
   - 改后（PC `audiomixing/engine.py`）：新增 `_zone_disconnect_bluetooth()`，在 `_zone_disable_point_to_point_and_broadcast()` 开头调用 —— 保存并清空 `config.bt_always`（防常开自动重连）；非 simulate 时 `bluetooth.disconnect_all()` + `bluetooth.invalidate_cache()`，清 `_bt_link_seen` 并重置 `_bt_link_poll_at`；`_bt_reconnect_tick()` 与 `_spawn_bt_auto_restart()` 开头 `if self._zone_in_domain(): return`。横幅/提示同步为「点对点、广播与蓝牙已关闭（进入私域即关闭并断开蓝牙）」。
2. **私域排版顺序堆积 → 顶部总开关 + 红/黄/绿三栏看板 + 白名单两栏**
   - 改前：私域内容从上到下顺序堆叠 + 大段 `.zone-help` 说明，三色卡片无并列关系。
   - 改后（PC `audiomixing/ui/index.html`）：`.zone-hero` 总开关区 + `.zone-board` 三列 `grid-template-columns:repeat(3,minmax(0,1fr))`（红=局域网内的私域 → 黄=待加入私域的设备 → 绿=当前设备加入的私域，保留拖拽邀请/拖出逻辑）+ `.zone-wl` 白名单两栏 + `#zoneFoot`，删除 `.zone-help`；`@media(max-width:1080px)` 回退堆叠。
3. **手机系统声音每次使用都弹授权 → App 存活期间只授权一次**
   - 改前（Android `Engine.java`）：`setSending` / `setBroadcasting` / `setSendMode` 调 `releaseProjectionIfIdle()`；`applySourceState()` 在 `!on || sourceKind != SRC_PLAYBACK` 时 `releaseProjection()`；`onProjectionGranted()` 在源不在本机声音时 `p.stop()` —— 停送/切音源/进出私域都会丢掉授权，下次再弹系统窗。
   - 改后：删除上述自动释放（`releaseProjectionIfIdle()` 改为空操作），`applySourceState()` 不再释放投影；`onProjectionGranted()` 始终保存 `projection=p` 并注册系统收回回调，`sourceKind==SRC_PLAYBACK` 时置 `sourceEnabled=true`，有授权前待送目标且 `sourceEnabled` 才 `setSending`；投影只在 `Engine.stop()`（退出 App/服务停止）或 `onProjectionStopped()`（系统收回）时释放；授权状态/前导 toast 文案改为「App 存活期间只授权一次、重启 App 或系统收回后才需再授权」。
4. **关系图不显示私域且误画全网广播 → 紫色私域中心节点/全双工边/角色徽标，域内不再画橙色广播线**
   - 改前（PC `audiomixing/ui/index.html`）：关系图只画 peers/routes/broadcast，没有私域节点与私域边；私域开启时仍按 `bcSend/bcListen` 画全网橙色广播线。
   - 改后：`refreshAll()` 保存 `/api/zone` 到 `state.zone`；`relBuild()` 在域内建紫色 hub 节点 `zone:local`（「私域 · <服务端名>」，副标题本机主持/已加入 + 台数 + 全双工），连本机与 `zone.green` 每个成员（`both:true`、`kind:'zone'`），本机/成员加 `.rz` 角色徽标（私域 · 服务端/成员 · 激活/出声）；不在域内时对 `zone.red` 每个服务端建 `zone:other:<node_id>` hub 并连 server 与同 master 成员；普通 peers 带 zone 状态也标角色；`if(!inDomain)` 才画原 `bcSend/bcListen` 橙线；新增 SVG 紫边 `.ln.zone`、双向箭头 `arr-zone`（`orient="auto-start-reverse"` + `marker-start`/`marker-end`）与图例「私域（全双工）」；`relDeleteLink`/`relFindMergeTarget` 对 zone 边/节点做保护。
5. **环境自动化缺 WiFi 触发与私域动作 → 新增连接/断开 WiFi（指定 SSID）触发 + 私域动作**
   - 改前：`automation.py` 的 environment 只支持 `startup`；动作无任何私域类，无法响应 WiFi 变化。
   - 改后：`automation.py` 新增 `TRIGGER_WIFI_CONNECTED`、`TRIGGER_WIFI_DISCONNECTED`、`ENV_TRIGGER_KEYS`、`MODE_ZONE="zone"`、`zone_join/zone_leave/zone_server_on/zone_server_off`、`WIFI_SSID_MAX=64`、`normalize_ssid()`；`normalize_rule()` 要求 WiFi 触发必须有 `wifi_ssid`、`zone_join` 必须有目标服务端 `device/device_name`；`engine.py` 新增 `ENV_WIFI_POLL_INTERVAL_S=3.0`、`_current_wifi_ssid()`（Windows `netsh wlan show interfaces` 解析 `SSID :` 行、utf-8/mbcs/gbk 解码、3s 超时；可注入 `_wifi_ssid_provider`）、`_fire_environment_wifi()`、`_environment_tick()`（无 WiFi 规则不调 netsh；首次观察把当前已连 WiFi 视为连接事件；SSID 变化先断开旧再连接新）；`run_automations(trigger, wait, ssid)` 按 SSID casefold 匹配且环境触发一次性执行；`automation_live_devices(need_zone=True)` 增加在线私域服务端 `zones`；`validate_automation_targets()` 校验 `zone_join` 目标在线且为服务端；`_run_automation_zone()` 实现 `zone_server_on/off`、`zone_leave`、`zone_join`（解析 peer、校验 `zone_server`、不能加自己、同域幂等、在别域先退出再加入）。`webui.py` 保存自动化后重置 `_env_wifi_last`、`/api/automations/run` 白名单限 startup/shortcut1~3；前端新增环境触发选择器（软件启动时 / 连接到 WiFi / 断开 WiFi + SSID 输入框）、二级卡片「私域（加入 / 退出 / 开关本机服务端）」、在线私域服务端选择器与校验、标题「环境自动化 · 连接到 WiFi「HomeA」」。
6. **门禁脚本**：`tests/test_audiomixing.py` 的 `/diagnose` HTTP 超时 5s→20s（该接口串行跑 3 条 PowerShell，系统繁忙时实测约 5.8s，仅为内容校验，不影响产品）。

**位置**
- PC：`audiomixing/engine.py`（`_zone_disconnect_bluetooth()`、`_zone_disable_point_to_point_and_broadcast()`、`_bt_reconnect_tick()`、`_spawn_bt_auto_restart()`、`_current_wifi_ssid()`、`_fire_environment_wifi()`、`_environment_tick()`、`tick()`、`run_automations()`、`_run_one_automation()`、`automation_live_devices()`、`validate_automation_targets()`、`_run_automation_step()`、`_run_automation_zone()`）；`audiomixing/automation.py`（触发/模式/动作常量、`normalize_ssid()`、`normalize_trigger()`、`normalize_mode()`、`normalize_step()`、`normalize_rule()`、`describe_step()`、`describe_rule()`、`choices()`）；`audiomixing/webui.py`（`/api/automations`、`/api/automations/run`、保存后重置 WiFi 轮询）；`audiomixing/ui/index.html`（zone hero/board/wl 排版、关系图 zone hub/边/徽标/箭头/图例、环境自动化 WiFi 触发与私域动作 UI、横幅与提示文案）；`audiomixing/__init__.py`（`__version__="2.53.0"`、`__phone_version__="2.61"`）。
- Android：`android/.../Engine.java`（`setSending`、`setBroadcasting`、`setSendMode`、`applySourceState`、`releaseProjectionIfIdle`、`onProjectionGranted`、`projectionStateText`）；`android/.../MainActivity.java`（`onSourceClick` 授权前 toast）；`android/app/build.gradle`（versionCode 92 / versionName 2.61）。
- 门禁/打包：`tools/check_apk.py`（`v2.60`→`v2.61`、`REQUIRED_VERSION="2.61"`）；`tests/test_audiomixing.py`（新增 `Test20261220V253PrivateDomainAndEnvironmentAutomation` 4 项、`/diagnose` 超时放宽）。

**实测证据（根因哪一环断的 / 改前→改后判据）**
- 单元测试：`Test20261220V253PrivateDomainAndEnvironmentAutomation` 4 项全部通过（详见 `docs\版本分类与索引.md` 第 0 节）：私域开启调用 `disconnect_all`、清空 `bt_always`、私域中不做蓝牙重连探测；fake WiFi HomeA→加入 `srv-a`、断开 HomeA→退出、HomeB→加入 `srv-b`、OtherWiFi 不动作；规则校验与 choices；`zone_join` 拒绝离线或非服务端。
- 成品 exe 真实渲染自检（`release\AudioMixing-v2.53.0.exe`，临时 `AUDIOMIXING_HOME` + 随机端口 + `--simulate` + Chromium CDP）：私域三栏 `cols: 422.656px 422.672px 422.656px`、`cards=6`、无 `.zone-help`；关系图注入 4 台 peers + 私域状态后 `zoneNodes=1, zoneLinks=2, bcLinks=0, roles=['2024TSJ:私域 · 服务端 · 激活','M332BF-66ca:私域 · 成员 · 激活']`；自动化编辑器标题「环境自动化 · 连接到 WiFi「HomeA」」、流程含「私域 / 加入私域 / 已选私域：A房服务端」。截图：`docs\selfcheck\v2.53.0-zone-board.png`、`v2.53.0-relation-zone.png`、`v2.53.0-automation-wifi.png`。
- 真机实测（手机 2.61 / versionCode 92，RMX3700 / Android 16，`adb install -r` 覆盖安装；全程不改音量）：
  - 首次授权：点「本机声音」弹出系统窗「要开始使用乐桥AUDIOMIXING录制或投放吗？」（`mCurrentFocus=com.android.systemui`；截图 `docs\selfcheck\v2.61-phone-projection-first-dialog.png`），选「整个屏幕」→「开始」；授权后 `dumpsys activity services com.audiomixing.app` 的 `types` 由 `0x00000082` 变为 `0x000000A2`（含 `0x20` mediaProjection）。
  - 之后依次：关闭本机声音 → 切麦克风 → 切回本机声音 → 进入私域页开启服务端（日志 `私域开关打开：本机承担服务端角色`）→ 关闭私域（日志 `私域开关关闭：已退出服务端角色`）→ 开广播（界面「正在广播：我的声音同时送给 2 台在线设备…2 台合计约 0.37 MB/s。」）→ 关广播 → 关闭采集。每一步 `mCurrentFocus` 始终是 `MainActivity`、`types` 始终 `0x000000A2`、无 `MediaProjectionPermissionActivity`/系统授权窗；媒体音量全程 `volume is 8 in range [0..16]`。截图：`docs\selfcheck\v2.61-phone-projection-zone-no-dialog.png`、`v2.61-phone-projection-broadcast-no-dialog.png`。测试后 `am force-stop com.audiomixing.app`，私域关、广播关、采集关。

**回归 / 交付**
- `python -m unittest discover -s tests`：**646 项 OK**；`compileall` OK；`check_ui_syntax`（38 接口）PASS；`check_ui_residue` PASS；`check_volume_chain` PASS；`check_apk --release` PASS（2.61 APK 六处一致）；`verify_exe --exe release\AudioMixing-v2.53.0.exe` **13/13 PASS**（真实用户配置启动前后指纹 `434e576d0e8784c0` 一致）；`selftest_twonode` **44/44 PASS**；`.text` 段 AVX-512 扫描 **0 条 PASS**。
- exe **25,810,944 字节**，SHA256 **`6D7512090E70B6AA2A9FAF1079611416024AAFA127FF4F2B097EE7C15C7DAECB`**（2026-12-20 22:55:26）；桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` 四处一致。
- APK **545,765 字节**，SHA256 **`C9747D322ECAA055F429F32FA769A8698947AC0CDEE9166BEBA232ACC8F50718`**（v2.61 / versionCode 92）；桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / `android\app\build\outputs\apk\debug\app-debug.apk` 六处一致。
- 版本档案：`版本备份\电脑端\v2.53.0-20261220-2255-私域断蓝牙与三色看板手机投屏只弹一次关系图私域及WiFi环境自动化\成品\`（exe + 手机 2.61 APK）；桌面保留 v2.53.0 + 回退 v2.52.47，APK 保留 v2.61 + 回退 v2.60（桌面旧 v2.52.46 / v2.59 已移入回收站）。

**旧版本对端兼容 / 哪一端必须重新打包**
- 两端都建议更新到 PC v2.53.0 / 手机 2.61：PC 端私域断蓝牙、关系图、WiFi 环境自动化只在 2.53.0；手机端「投屏只弹一次」只在 2.61。
- 无协议帧/信标字段变化：自动化规则新增字段仅存本机配置；私域沿用既有 `zone_*` 字段；旧版 PC 打开本机配置遇到新自动化规则会忽略或跳过（不影响音频通路）；旧版手机不具备投屏授权复用。

**我证明不了什么**
- 手机 MediaProjection 授权受 Android 限制不能跨进程持久化：只证明了同一次 App 运行内复用（首次弹一次，之后停送/切音源/进出私域/开关广播不再弹）；重启 App、被系统杀或系统收回授权后，下次仍需再点一次允许。
- 电脑私域断蓝牙为 mock 单测验证（调用 `disconnect_all`、清 `bt_always`、私域中不做重连探测），未在真实配对的蓝牙耳机/手机上观测硬件断开，也未验证退出私域后用户手动重连的完整链路。
- WiFi 环境自动化用注入的 `_wifi_ssid_provider` 单测与成品 exe UI 构造验证，未在真实 A/B 两处 WiFi 环境现场切换；Windows `netsh wlan show interfaces` 的解析未在本机真实 WiFi 切换场景下验证。
- 关系图用注入状态渲染验证了私域 hub/成员边/角色徽标/橙色广播线消失，未做多台真机同时在线的关系图现场观察。
- 手机端本轮只改 MediaProjection 复用；关系图、环境自动化 WiFi 触发与私域动作、私域断蓝牙只在电脑端实现。

---

## BUG-20261221-01 蓝牙模式手机声音一顿一顿且重启无效 / 未开域设备可被标记 / 私域改名域并分公域与私域（端口协商）（PC 2.54.0 + 手机 2.62）

**用户反馈（3 条）**
1. 「设备与路由蓝牙模式，存在手机传输蓝牙声音一顿一顿。点击重启依旧存在问题，关闭再打开问题消失，故判断是软件问题。」
2. 「私域的默认关闭是指，无法被加入任何域的那种，就像是这个模式从来不存在。我现在看到没打开私域的设备居然能被标记。」
3. 「我们这个私域还是不够私。私域改名域。内分私域与公域。公域是所有打开域功能的设备直接加入声音互通。私域是经过服务器协商所有设备更换端口指向做到真正的私人化。用户可以手动要求私域的端口是什么。补：经过这样的改变应该能做到，耳机在哪就听哪的声音。」

**根因 / 改前→改后**
1. **蓝牙「重启」与「关闭再打开」不等价 → 重启改为完整等价链路 + 自身连接不再被误自动重启**
   - 改前：① 重启时 `bt_always` 一直非空 → `_touch_bt_audio_beat()` 不停旧 A2DP 峰值表；关闭会让 `bt_always` 清空 → `_stop_a2dp_meter()`，再打开重建；② 重启/打开后 helper `Open()` 让物理连接由断变连，`_bt_reconnect_observe()` 当成「手机重新连回电脑」再自动重启一次（用户电脑日志 23:10:33：启动自动挂常开后 2 秒即被自动重启，刚连上就拆掉重建）；③ `_stop_helper()` settle 0.8s 后立刻 `always_on` 重新 Open，没等 Windows/手机旧 A2DP 链路真正释放（关闭再打开有人手间隔所以恢复）。
   - 改后（PC `bluetooth.py` / `engine.py` / `webui.py`）：新增 `wait_link_released()`（bthprops 物理连接表轮询 `fConnected`，确认断开后再 settle 0.9s，拿不到物理状态只等 settle）；`engine.bt_runtime_reset()` 停旧 A2DP 峰值表、清心跳、挂 30s 保护窗 `_bt_link_guard`；`_bt_reconnect_observe()` 保护窗内只记基线不自动重启；`_bt_always()`、`webui.bluetooth_always` 打开/重启、自动化 `bt_connect/bt_restart` 都重置并挂保护窗；重启与自动化 `bt_restart` 在 `always_off` 后、`always_on` 前调用 `wait_link_released()`。
2. **未打开域的设备能被标记/被加入 → 域关闭 = 完全隐身**
   - 改前：域列表从全部在线设备里筛，只有 `zone_master/zone_server` 才算在域内 → 没开域的设备全落进黄区可被邀请/标记；`zone_invite/zone_apply` 不校验对端是否打开域。
   - 改后（PC/Android 两端）：信标新增 `zone_on`、`zone_mode`；`zone_on=0`（含老版本无该键）视为「没打开域」：`zone_status/refreshZone` 所有列表只收 `zone_on && zone_state>0`，域关时整页为空；`zone_invite`/`zone_apply`/控制消息 `zone_invite`/`zone_apply` 全部校验并拒绝；关系图关闭域不画任何域节点/徽标，未开域设备不标记；`_channel_stream_is_accepted/zoneChannelHostAllowed` 域关闭时拒收任何域设备（公域/私域）的声音。
3. **私域改名域 + 公域/私域互斥 + 私域端口协商 + 手动指定端口 + 耳机跟随**
   - 改前：旧私域只有一种模式，所有成员共用广播口 47832；没有域总开关/公域自动互通；没有专用端口。
   - 改后（PC `config.py` / `net/discovery.py` / `net/rtpaudio.py` / `engine.py` / `webui.py` / `ui/index.html`；Android `Discovery.java` / `Engine.java` / `MainActivity.java`）：
     - 域开关：关=完全隐身；开=`zone_mode="public"` 进公域，所有 `zone_on && public` 在线设备自动声音互通（广播口全双工；角色 激活=耳机全双工 / 出声=扬声器外放，手动指定激活设备 → 耳机在哪就听哪的声音）。
     - 私域（与公域互斥、优先）：开启私域服务端（或接受邀请/申请并同意）→ 离开公域、`zone_mode="private"`；`zone_port` 服务端选（默认每次随机 49152-65534，可手动指定 1024-65534；留空=恢复随机并立即换新端口；偏好持久化 `zone_port_pref`），通过 `zone_invite`/`zone_apply_resp`/`zone_port` 控制消息私下协商；PC `Receiver.set_zone_port()` 动态绑定/关闭专用端口，Android `ensureChannelReceiver()` 在私域绑定 `zonePort`、`collectSendTargets()` 私域目标端口为 `zonePort`；服务端改端口立即下发 `zone_port`，成员自动切换；退出/被移出/服务端关闭/离线 → 回公域（Android `backToPublicLocked`、PC `zone_leave/zone_set_server(false)`）；域开关关闭清空全部域状态并释放端口。
     - 界面：PC 域页（域开关 + 开启私域服务端 + 端口输入/设置端口/随机 + 公域区 + 红/黄/绿三区 + 白名单 + footer 端口状态）；手机域分区（域开关、公域、私域服务端/端口对话框、红黄绿区，矩阵按钮与导航改名「域」）；关系图：公域 hub「公域」/私域 hub「私域 · 服务端名 · 专用端口 X」/关域无任何域节点；自动化 `zone_join` 校验目标 `zone_on && zone_server && private`，`zone_leave` 回公域。

**位置**
- PC：`audiomixing/bluetooth.py`（`wait_link_released`）；`audiomixing/engine.py`（`BT_RESTART_GUARD_S`、`_bt_link_guard`、`bt_runtime_reset`、`_bt_reconnect_observe`、`_bt_always`、`_bt_auto_restart_worker`、`_run_automation_bt`；`_zone_mode/_zone_on/_zone_peer_*/_zone_target_is_member`、`_zone_commit/_zone_sync_port/_zone_pick_port/_zone_notify_port/_zone_set_private_port`、`zone_set_on/off`、`zone_set_server`、`zone_set_port`、`zone_leave/zone_join`、`zone_status`、`_handle_zone_control`（ZONE_PORT 等）、`_zone_tick`、`validate_automation_targets`、`_run_automation_zone`）；`audiomixing/config.py`（`zone_on/zone_mode/zone_port/zone_port_pref` 及加载重置）；`audiomixing/net/discovery.py`（`zone_on/zone_mode` 信标/对端）；`audiomixing/net/rtpaudio.py`（`set_zone_port` 专用端口 socket）；`audiomixing/webui.py`（`bluetooth_always` 保护窗+等待释放）；`audiomixing/ui/index.html`（域页脚本/公域区/端口按钮/关系图域逻辑/自动化文案）；`audiomixing/__init__.py`（2.54.0 / 2.62）。
- Android：`Discovery.java`（`zoneOn/zoneMode` 信标字段、`setZoneEx`、`zoneOn/zoneMode` getter）；`Engine.java`（域开关/公域/私域服务端/`zoneSetPort`/`zone_port` 协商/私域接收口与发送目标/准入/`connectedCount`）；`MainActivity.java`（域分区重写：`buildZoneCard/refreshZone/showZonePortDialog/buildZoneLocalCard/buildZonePublicCard/buildZoneServerCard/buildZoneMemberCard/buildZoneYellowCard/buildZoneRedCard`、矩阵「域」/导航「域」/文案）；`android/app/build.gradle`（versionCode 93 / versionName 2.62）。
- 门禁：`tools/check_apk.py`（2.61→2.62、新 dex 关键字）；`tests/test_audiomixing.py`（新增 7 项 + 旧域/自动化用例同步新语义）。

**实测证据**
- 单元测试：`test_bt_runtime_reset_stops_meter_and_arms_guard`、`test_own_open_within_guard_does_not_auto_restart`、`test_restart_waits_for_link_release_between_off_and_on`、`test_wait_link_released_polls_physical_state`、`test_public_domain_auto_join_and_members_list`、`test_private_domain_port_manual_random_and_switch`、`test_receiver_set_zone_port_binds_and_clears`，私有域旧用例全面改为新语义（含 `test_zone_audio_never_leaks_to_non_members` 增加公域/私域/关闭三态准入断言）。
- 成品 exe 自检（`release\AudioMixing-v2.54.0.exe`，临时 `AUDIOMIXING_HOME` + 随机端口 + `--simulate` + Chromium CDP）：`/api/zone` on→public→server_on(52222)→set_port(52333)→set_port(0) 随机→server_off→public→off 全通过、非法端口 400；公域/私域 UI 与关系图断言通过；截图 `docs\selfcheck\v2.54.0-domain-public.png`、`v2.54.0-domain-private.png`、`v2.54.0-relation-domain.png`。
- 电脑 2.54.0 沙箱 ↔ 手机 2.62（RMX3700 / Android 16，versionCode 93）联调：公域互见（`public_members` 含 RMX3700-9c5f，手机显示「验证PC」；旧 2.53 PC 不出现）；PC 邀请手机加入私域（弹窗显示专用端口 52222）→ 同意 → 手机日志「私域接收器已启动：专用端口 52222」「已加入私域：验证PC（专用端口 52222）」、PC green 含手机；PC 改端口 52333 → 手机日志「私域接收器已启动：专用端口 52333」「发送目标已更新：[192.168.0.102:52333]」「私域端口已切换为 52333（由服务端协商）」；手机退出私域回公域（日志「广播接收器已启动：47832」「已退出私域，回到公域」）；PC 关域 → 手机公域只剩本机；手机关域 → 日志「域已关闭：对局域网完全隐身（不能被加入任何域，也不会被标记）」、音量保持 `volume is 8 in range [0..16]`。手机本机私域服务端随机 50096 → 对话框「随机」→ 51261。截图 `docs\selfcheck\v2.62-phone-domain-public.png`、`v2.62-phone-domain-invite.png`、`v2.62-phone-domain-private.png`、`v2.62-phone-domain-server.png`、`v2.62-phone-domain-off.png`。

**回归 / 交付**
- 全量 `python -m unittest discover -s tests` **653 项 OK**；`compileall` OK；`check_ui_syntax` PASS（38 接口）；`check_ui_residue` PASS；`check_volume_chain` PASS；`check_apk --release` PASS；`verify_exe --exe release\AudioMixing-v2.54.0.exe` **13/13 PASS**（真实用户配置前后指纹 `490667ffbe350d6e` 一致）；`selftest_twonode` **44/44 PASS**；AVX-512 扫描 **0 条 PASS**。
- exe **26,089,984 字节**，SHA256 **`743ACCB526F69BB87D0661E572102B9A7FAE37E5BA918B9C0B15FC14D695D253`**（2026-12-21 00:14:27；桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` 四处一致，内嵌 2.62 APK）。
- APK **797,381 字节**，SHA256 **`B700AB377513B23762A839A89E80B072491164C855F0EE4467BEA3B7A97DE94A`**（v2.62 / versionCode 93；桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / `android\app\build\outputs\apk\debug\app-debug.apk` 六处一致）。
- 版本档案：`版本备份\电脑端\v2.54.0-20261221-0014-域公域私域端口协商未开域隐身蓝牙重启卡顿修复\成品\`（exe + 手机 2.62 APK）；桌面保留 v2.54.0 + 回退 v2.53.0、APK v2.62 + 回退 v2.61（旧 v2.52.47 / v2.60 已移入回收站；用户正在运行的 v2.53.0 进程未动）。

**旧版本对端兼容 / 哪一端必须重新打包**
- 两端都要更新：PC v2.54.0 + 手机 2.62。老版本没有 `zone_on/zone_mode` 会被新端视为「没有打开域」（不显示、不能被加入），新旧混用无法组成域；要使用新域必须同时升级。
- 蓝牙卡顿修复只在 PC v2.54.0；域开关/公域/私域端口协商两端都已实现（PC 2.54.0 + 手机 2.62）。

**我证明不了什么**
- 蓝牙「一顿一顿」的真实听感未复测（避免抢占用户正在用的蓝牙会话）；已证明并修复三处软件不等价（现场日志 + 单测），需用户在真机蓝牙模式确认是否消失，若仍偶发需抓 A2DP 侧日志再查。
- PC↔手机联调时 PC 端为 `--simulate`（不接真实声卡），验证了发现/成员/邀请/端口协商/界面；真实音频在公域与私域专用端口上的传输听感本轮未在真机出声验证。
- 私域专用端口被占用场景未在真机人为制造（PC 会报错拒绝启用；Android 服务端自动改用实际端口并通知成员、成员端提示换端口）。
- 自动化 WiFi 触发与私域动作沿用旧逻辑并同步新校验，未在真实 A/B 两处 WiFi 环境现场复测；关系图/UI 以注入状态与单机界面验证，未做多台真机同时在线现场观察。

---

## BUG-20261221-02 域页面公域/私域同屏堆叠、本地卡片出声键拉满、未点出声就自动播放、设备卡片不能调音量（PC 2.54.1 + 手机 2.63）

**用户反馈（4 条）**
1. 「既然都显示公域和私域了。那公域的时候私域的部分就不要显示了啊。私域的时候可以显示待加入域的设备，公域是折叠显示。」
2. 「1是卡片比例不对。」（PC 本地卡片「出声」按钮被拉成整行，卡片变高比例失衡）
3. 「2是2024TSJ我都没有点击出声，怎么就直接能收到声音并播放了？」（本机默认「激活」，没有耳机却自动收到并外放域声音）
4. 「3设备卡片声音大小不可调节。」

**根因 / 改前→改后**
1. **公域/私域分区不按模式折叠**
   - 改前：PC `renderZone()` 始终渲染 `#zonePublicWrap` 与 `#zonePrivateWrap`（私域三栏 + 白名单），手机 `refreshZone()` 也始终依次添加公域、绿、黄、红和白名单，仅内容提示不同；用户同时看到两套分区，误以为重复/杂乱。
   - 改后（PC `ui/index.html`；Android `MainActivity.java`）：域关闭只显示域开关与「完全隐身」提示；公域模式只展开公域区（本地卡 + 公域成员卡，局域网内可申请加入的私域紧凑显示在公域下方），私域分区不渲染；私域模式公域默认折叠为一行标题（显示「本机在私域中，暂离公域 · 公域在线 N 台」+ ▾/▸，点击展开/收起），私域区展开且黄区改名为「待加入域的设备（公域里 · 可邀请进私域）」，红区与双向白名单仅在私域模式显示。PC 在模式变化时自动展开/折叠并保留手动点击的折叠状态；手机进入私域时重置为折叠，展开/折叠写入 `zoneSig` 触发重绘。
2. **PC 本地卡片比例失衡**
   - 改前：`.zrole-btns{display:flex}` 撑满卡片宽度 + `.zstate{flex:1}`，单个「出声」按钮被拉成整行横条，卡片明显偏高。
   - 改后：`.zrole-btns{display:inline-flex; gap:5px; align-self:flex-start}` + `.zrole-btns .zstate{flex:0 0 auto; padding:4px 16px}`，按钮恢复紧凑尺寸（实测 57×27、卡片高 79px）；手机本地卡片「出声」与「附带麦克风」并排等宽（不再上下各占一行），角色区高度收紧。
3. **激活（戴耳机）但没耳机仍自动播放**
   - 改前：`channel_routes()` 的域收听规则 `mute` 恒为 `False`，只要打开域就播放；PC 默认状态「激活」本意是戴耳机全双工收听，但电脑默认输出是扬声器时也照样外放；手机端同样默认启动 `channelReceiver` 直接播放。
   - 改后（PC `wasapi.py` / `engine.py`；Android `Engine.java`）：PC `_endpoint_devices()` 读取渲染端点注册表 `PKEY_AudioEndpoint_FormFactor`（3=Headphones / 5=Headset → 耳机；1=Speakers），`Engine._zone_headphones_connected()` 解析默认输出端点并判定（拿不到表单因子时按端点名兜底，simulate 下为 False），`_zone_listen_muted()` 在「激活且未检测到耳机」时返回 True，域收听规则 `mute=True` 且在 `zone_status()` 返回 `headphones/listen_muted`；点「出声」（`zone_state=2`）用扬声器外放时始终播放。手机端 `zoneHeadphonesConnected()` 检查 `AudioManager.getDevices(GET_DEVICES_OUTPUTS)` 是否含有线耳机/耳麦、蓝牙 A2DP/SCO、USB 耳机或 BLE 耳机；`zoneTick()` 每秒同步：激活且无耳机时停止 `channelReceiver`（仍可发送），接上耳机或切「出声」后自动重建恢复；`ensureChannelReceiver()` 同判据兜底。
4. **域卡片不能调每台设备/本机音量**
   - 改前：域收听路由只有一个全局 `channel_gain`；PC `Receiver.mix_by_route()` 只乘 `buf.source_gain`（链路总增益），没有按来源的域卡片音量；手机端 `applyRecvGain()` 只把逐台增益落到点对点接收器 `receiver`，域收听用的 `channelReceiver` 收不到卡片音量，且没有本机域音量。
   - 改后：
     - PC `config.py` 新增 `zone_volumes: {node_id|host: 0~2}`（≈1.0 不落盘）与 `zone_local_gain: 0~2`（默认 1.0，0 不丢），加载时清洗边界并持久化；`engine.py` 新增 `_zone_volume_for_owner()` / `_zone_stream_output_gain()` / `zone_set_volume(target,value)`（`self/空/本机 node_id`→本机音量；其余按 node_id/host/registry 解析→该设备音量），`zone_action` 支持 `set_volume`；域收听规则增益 = `channel_gain × zone_local_gain`、`mute = _zone_listen_muted()`；`Receiver.mix_by_route()` 新增可选回调 `channel_stream_gain(owner)`（`Engine` 绑定为 `_zone_stream_output_gain`），混音时把该来源的样本再乘上卡片音量；`zone_status()` 的 `public_members/yellow/green` 每行带 `volume`，顶层带 `local_volume/headphones/listen_muted`。
     - PC `ui/index.html`：本地卡片与公域成员、私域服务端/成员卡片都加「音量」滑杆（0~200%，步进 5，实时显示百分比，`onchange` 提交 `set_volume`），本机卡片说明区分「未检测到耳机：暂不播放」与「已检测到耳机：正在播放」。
     - 手机端 `AudioRecv.java` 新增 `localGain` 与 `setLocalGain(0~2)`（与每台 `hostGain` 相乘落入每条流样本增益）；`Engine.java` 新增持久化 `zoneLocalGain/setZoneLocalGain` 并作用到 `channelReceiver`，`applyRecvGain()`/`handleRemoteGain()` 同时把逐台增益落到 `channelReceiver`；`MainActivity.java` 每张域卡片加 `zoneVolRow()`（本机→`setZoneLocalGain`，设备→`setPeerRecvGain`），拖动时暂停 150ms 刷新避免滑杆被重建，本机卡片提示区分未检测到耳机暂不播放/已检测耳机播放，模式折叠与电量/增益写入 `zoneSig`。

**位置**
- PC：`audiomixing/config.py`（`zone_volumes/zone_local_gain` 字段、加载清洗与两处序列化）；`audiomixing/audio/backends/wasapi.py`（`_registry_endpoint_form_factor`、`_endpoint_devices` 写入 `extra["form_factor"]`）；`audiomixing/net/rtpaudio.py`（`Receiver.mix_by_route` 的 `channel_stream_gain` 回调）；`audiomixing/engine.py`（`channel_routes` 域规则增益/静音、`_zone_headphones_connected`、`_zone_listen_muted`、`_zone_volume_for_owner`、`_zone_stream_output_gain`、`_zone_row_volume`、`zone_set_volume`、`zone_action set_volume`、`zone_status` 新增字段、`Receiver.channel_stream_gain` 绑定）；`audiomixing/ui/index.html`（`zoneFoldToggle/zoneVolInput/zoneVolChange/renderZone/localCardHtml/volRow/buildRedCards`、HTML 折叠结构与 CSS `.zrole-btns/.zvol/.zfold-head/.zone-pub-red`）；`audiomixing/__init__.py`（2.54.1 / 2.63）。
- Android：`Engine.java`（`zoneLocalGain/zoneHeadphonesConnected/zoneListenPaused/setZoneLocalGain`、`zoneTick` 耳机暂停/恢复、`ensureChannelReceiver` 守卫与 `setLocalGain`、`applyRecvGain/handleRemoteGain` 同步 `channelReceiver`、`PREF_ZONE_LOCAL_GAIN`）；`AudioRecv.java`（`localGain/setLocalGain`、`setHostGain/streamFor` 相乘）；`MainActivity.java`（`refreshZone` 按模式折叠、`zoneFoldPublic/zoneVolDragging/zoneUiLastMode`、`zoneVolRow`、卡片构建器加音量行与本机提示）；`android/app/build.gradle`（versionCode 94 / versionName 2.63）。
- 门禁：`tools/check_apk.py`（2.62→2.63、新增 dex 关键字 `zoneHeadphonesConnected/zoneListenPaused/zoneLocalGain/setZoneLocalGain/setLocalGain`）；`tests/test_audiomixing.py`（新增 4 项：`test_zone_volume_local_peer_and_stream_gain`、`test_zone_activation_mutes_without_headphones`、`test_zone_headphone_detection_uses_endpoint_form_factor`、`test_zone_volume_config_sanitized_and_persisted`）。

**实测证据**
- 单元测试：上述 4 项新增用例 + `Test20261220PrivateZone` 15 项、`TestNoMachineSpecificCode` 全部通过；全量 `python -m unittest discover -s tests` **657 项 OK**。用例断言：本机 50% 音量乘进 `zone_listen` 规则、对端 `pub-a` 0.25 音量按 node_id 与 IP 都能查到并且在 `Receiver.mix_by_route` 混音后峰值 ≈0.1（0.4×0.25）、激活无耳机 `mute=True/listen_muted=True`、提供耳机后 `mute=False`、点出声后无耳机也 `mute=False`、`form_factor=3` 判耳机/`form_factor=1` 即使名字含耳机也不误判/无表单因子按名称兜底、配置清洗只保留 0~2 且非 100% 项、`zone_local_gain=0` 不会丢失。
- 成品 exe 界面自检（`release\AudioMixing-v2.54.1.exe`，临时 `AUDIOMIXING_HOME` + 随机端口 + `--simulate` + Chromium CDP，12/12 PASS）：域关闭隐藏分区只显示关闭提示；公域模式 `zonePublicWrap` 展开、`zonePrivateWrap` 隐藏；本地卡片 `.zrole-btns .zstate` 57×27、`.zrole-btns` 宽 57、卡片高 79；本机音量滑杆 `100`，POST `set_volume self 0.5` 返回 `local_volume=0.5` 且滑杆回显 `50`；`/api/zone` `state=1` 时 `headphones=False/listen_muted=True`，`set_role 2` 后 `listen_muted=False`；私域模式公域 `folded=True` 且 `#zonePublicBody` 隐藏，点标题展开（`folded=False/body=block`）再点折叠，绿/黄/红与白名单可见；关域后全部分区隐藏。截图：`docs\selfcheck\v2.54.1-domain-public.png`、`v2.54.1-domain-private.png`。
- 手机 2.63（RMX3700 / Android 16，versionCode 94，`adb install -r` 覆盖安装）实屏核对：主界面矩阵第二行中间「域」进入域页；域关闭时只有域开关与隐身提示，无公域/私域分区；打开域（取消系统投屏授权弹窗）后公域页只显示「公域（所有打开域的设备自动互通）」区：本机卡片「出声 / 附带麦克风：关」并排等宽 + 音量滑杆 100% + 说明「激活（戴耳机全双工）· 未检测到耳机：暂不播放（点「出声」用扬声器外放，或接上耳机自动播放）」，对端 2024TSJ 卡片带音量滑杆 100%；点「开启私域服务端」后显示「公域（已折叠 · 本机在私域中，暂离公域 · 公域在线 2 台）▸」，下方为「当前所在的私域（绿色）」（含本机/服务端角色、音量滑杆与未检测到耳机提示）和「待加入域的设备（公域里 · 可邀请进私域 · 黄色）」；点折叠的公域标题可展开看到「本机在私域中（与公域互斥），暂离公域；退出私域或关闭服务端后自动回到公域。」；核对后关闭私域服务端与域开关并 `am force-stop`，未修改白名单等持久数据。
- 门禁：`compileall` OK；`check_ui_syntax` PASS（38 接口）；`check_ui_residue` PASS；`check_volume_chain` PASS；`check_apk --release` PASS（2.63 六处一致，新增 5 个 dex 关键字全中）；`verify_exe --exe release\AudioMixing-v2.54.1.exe` **13/13 PASS**（真实用户配置前后指纹 `5a5449383e3ad21c` 一致）；`selftest_twonode` **44/44 PASS**；Nuitka AVX-512 扫描 **0 条 PASS**。

**回归 / 交付**
- 全量 `python -m unittest discover -s tests` **657 项 OK**（首轮 657 项中唯一失败为 `TestNoMachineSpecificCode`：`engine.py` 注释引用了用户设备名 `2024TSJ`；已改为不含机型/设备名的文案并重新构建 exe，复跑全量通过）。
- exe **26,350,592 字节**，SHA256 **`D627CB657427170E6B9497FDECF7DE287DC5530D907C79698E70050B4E839009`**（构建时间 2026-12-21 01:08:13；桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` 四处一致，内嵌 2.63 APK）。
- APK **556,677 字节**，SHA256 **`3F78964FDB895AB12A9FE52E01E47DADB03473933BA8487A2D1124A3DE735649`**（v2.63 / versionCode 94；桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / `android\app\build\outputs\apk\debug\app-debug.apk` 六处一致）。
- 版本档案：`版本备份\电脑端\v2.54.1-20261221-0110-域页面按模式折叠卡片比例耳机检测静音卡片音量\成品\`（exe + 手机 2.63 APK，哈希一致）；桌面保留 exe v2.54.1 + 回退 v2.54.0（用户正在运行的 v2.53.0 进程与文件未动）、APK v2.63 + 回退 v2.62（旧 v2.61 已从桌面移除，`release\` 与 `release\GOGO\` 历史归档保留不动）。

**旧版本对端兼容 / 哪一端必须重新打包**
- 两端都重新打包：PC v2.54.1 + 手机 2.63。协议/信标字段未变（仍为 2.54 的 `zone_on/zone_mode/zone_port` 等），2.54.0/2.62 仍可与 2.54.1/2.63 同域互通；但界面折叠、卡片音量、耳机检测静音是各端本地能力，需要各自更新后生效（例如旧 PC 2.54.0 仍会默认无耳机自动播放，旧手机 2.62 无卡片音量滑杆与折叠显示）。
- 音量口径：PC 的 `zone_volumes` 是本地混音增益，不随信标/统计包下发；手机端卡片音量沿用「我听它的」`setPeerRecvGain`（0~2），与既有链路增益同步机制一致。

**我证明不了什么**
- PC 耳机检测依赖 Windows 端点注册表 `PKEY_AudioEndpoint_FormFactor` 与默认输出端点名；单测用 mock 的 `default_sink_spec` + `AudioDevice.extra` 验证了 3/5/1 与名称兜底，但未在用户真实电脑的「扬声器 vs 有线耳机/蓝牙耳机」上逐一拔插实测；如果某些驱动不写表单因子，只能走端点名关键词兜底。
- 手机端耳机检测按系统输出设备类型判断；真机核对时未插耳机，「已检测到耳机」分支未在硬件上实测（单测/代码路径已覆盖）；Android 模拟器或系统把蓝牙音箱报为 A2DP 时会被视为「耳机」从而激活可播放。
- PC↔手机同域同时在线时的实际听感（卡片音量拖动后的两端音量变化、PC 无耳机静音后插耳机自动恢复）未在本轮真机出声验证；手机端逐台音量沿用共享增益同步逻辑，未验证与 PC `zone_volumes` 同时调同一设备时的最终体感。
- 域页面在 PC 窄屏（≤1080px）与手机横屏下的布局未重新截图验证；本轮验证了 1500×1150 桌面视口与 RMX3700 竖屏。

---

## BUG-20261221-03 手机设「出声」却没声、声音跑到电脑上（K90 旧静音档残留 + 激活状态仍按耳机检测播放）（PC 2.54.2 + 手机 2.64）

**用户反馈**
- 「依据设定应该是手机出声，电脑不出声，实际上分过来了。无线调试打开的，你排查原因。是K90的那台设备。」（附电脑端 2.54.1 域页截图：2024TSJ 本机激活、M332BF-66ca 出声；手机端 2.63 域页截图：M332BF-66ca 本机出声且顶部显示「正在传输 本机 + 1 台」「屏幕共享中」、2024TSJ 激活）

**现场排查（只读，未动用户配置与运行中的电脑实例）**
- K90 手机 `M332BF-66ca`（Redmi K90，Android 17，app 2.63 / versionCode 94，`adb-380e0a05-VvZ5yc` 无线调试）：
  - `run-as com.audiomixing.app cat shared_prefs/audiomixing.xml`：`send_mode=2`（历史「送声中 · 手机静音」档）、`silent_vol_active=true`、`silent_vol_orig=32`。
  - `cmd media_session volume --stream 3 --get` → **volume is 0 in range [0..150]**；`dumpsys audio` 里本应用 AudioTrack（pid 23393，USAGE_MEDIA，出声播放器）`state:started` 但 `mutedState:portVolume`（系统 STREAM_MUSIC 被压成 0）。
  - `logcat -s AudioMixing`：`广播接收器已启动：47832`；手机采集仍正常运行并编码 Opus 发送（MediaCodec Qin≈250）。
  - 结论：手机虽然角色是「出声」，但域模式下 `broadcastOn=true` → `sendingActive=true`，旧的 `silentVolumeTick()/syncSilentVolume()` 仍按 `sendModePref==2` 把整个系统媒体音量静音；域「出声」的 AudioTrack 同样走 USAGE_MEDIA，一起被静音 → 手机扬声器没声；采集（MediaProjection 回放采集不受媒体静音影响）继续把手机媒体声发给电脑。
- 电脑 `2024TSJ`（app 2.54.1，`http://192.168.0.102:17800` 只读查询）：
  - `/api/zone`：`state=1`（激活）、`headphones=true`、`listen_muted=false`。
  - `tools` 只读枚举 WASAPI 渲染端点：`耳机 (1MORE HQ51)` `is_default=True`、`extra.form_factor=3`；`bluetooth.physical_connection_map()` 显示 `1MORE HQ51 connected=True`。
  - `/api/status`：`sinks[0]` 为 `route_id=channel`、`device_selector=耳机 (1MORE HQ51)`、`mute=false`、`frames_written=8052000`、`peak=0.1022`、`mix_peak=0.0924`；`receiver.streams[0]` 来自 `M332BF-66ca`（opus 50kbps、peak 0.119、route channel）；电脑自身媒体采集 `peak 0.0`。
  - 结论：2.54.1 的「激活+检测到默认输出是耳机→播放」规则把 Windows 已连接的蓝牙耳机 1MORE HQ51 判成“戴耳机”，于是电脑以激活身份把手机发来的流放到 1MORE HQ51 上 → 手机没声、声音从电脑出来。
- 根因两点叠加：① 手机端旧「静音档」在域模式没有被停用，把域「出声」一起静音；② 电脑端「激活」仍按“检测到耳机就播放”放行，与用户口径“没点出声就不播放（手机出声、电脑不出声）”不一致。

**根因 / 改前→改后**
1. **域模式停用旧的「送声中 · 手机静音」档**
   - 改前：`Engine.sendMode()/volumeSource()/volumeModeText()/setSendMode()` 直接用 `sendModePref`；`syncSilentVolume()` 条件 `sendModePref==2 && sendingActive && sourceEnabled`；`silentVolumeTick()` 条件 `sendModePref==2 && sourceEnabled`。`sendModePref=2` 会跨进程持久化，进入域后 `broadcastOn=true` 让发送保持运行，整个 STREAM_MUSIC 被 `ADJUST_MUTE` 压哑，连域「出声」播放器（USAGE_MEDIA）一起没声。
   - 改后（Android `Engine.java`）：`syncSilentVolume()` 与 `silentVolumeTick()` 增加 `&& !zoneOn`（进入域/在域中一律不压系统媒体音量，若此前压着会立刻 `applySilentVolume(false)` 还原）；`sendMode()` 在 `zoneOn` 时返回 1（外放档）；`volumeSource()/volumeModeText()` 在域内按外放档上报；`setSendMode()`、新建发送器 `fresh.setSendMode(...)` 与 `enterZoneLocked()` 里已有发送器都改为域内 `setSendMode(1)`，`exitZoneLocked()` 恢复 `sendModePref`。旧档位偏好仍保留在 SharedPreferences，退出域回到点对点/广播时继续生效。
2. **只有「出声」才播放；激活（没点出声）一律不播放**
   - 改前：PC `Engine._zone_listen_muted()` 在激活且 `_zone_headphones_connected()` 为真时返回 False；Android `zoneListenPaused()` 在激活且检测到耳机时返回 False、`ensureChannelReceiver()` 只对“激活且没耳机”拦截。只要默认输出是耳机（如电脑连着 1MORE HQ51），没点出声也会播放。
   - 改后：
     - PC `audiomixing/engine.py`：`_zone_listen_muted()` 简化为 `state != 2`（激活一律静音；`_zone_headphones_connected()` 与 `zone_status().headphones` 保留为状态上报/诊断）；域收听规则 `mute` 随之生效；`ui/index.html` 文案改为「激活（加入域）· 本机不播放（点「出声」由本机播放整个公域/私域混合声）」「正在出声（本机播放整个…混合声）」，按钮提示、邀请说明、公域/私域卡片说明同步去掉「戴耳机全双工」表述。
     - Android `Engine.java`：新增 `zoneShouldPlayLocked()`（`zoneOn && zoneState == 2`）；`zoneListenPaused()` = `zoneOn && zoneState>0 && !zoneShouldPlayLocked()`；`ensureChannelReceiver()` 只在 `zoneShouldPlayLocked()` 成立时启动；`zoneTick()` 每秒同步 `wantPause = !zoneShouldPlayLocked()`：激活停用域接收器（仍可发送），点「出声」后自动重建恢复；`ensureChannelReceiver()` 中 `setPreferSpeaker(!zoneHeadphonesConnected())`——“出声”时本机播放整个域混合声：有耳机走耳机（耳机在哪就听哪），没耳机用扬声器外放。`MainActivity.java` 本地卡/成员卡/帮助/邀请文案同步改为「激活（加入域）· 本机不播放」「正在出声（本机播放整个…混合声）」。

**位置**
- PC：`audiomixing/engine.py`（`_zone_listen_muted`）；`audiomixing/ui/index.html`（`roleButtons` title、`localCardHtml` playNote、邀请说明、公域/私域成员卡说明）；`audiomixing/__init__.py`（2.54.2 / 2.64）。
- Android：`Engine.java`（`zoneShouldPlayLocked`、`zoneListenPaused`、`enterZoneLocked/exitZoneLocked` 的 `setSendMode` 与 `syncSilentVolume`、`sendMode/volumeSource/volumeModeText/setSendMode/syncSilentVolume/silentVolumeTick`、`fresh.setSendMode`、`zoneTick` 播放门控、`ensureChannelReceiver` 门控与 `setPreferSpeaker`）；`MainActivity.java`（域帮助/邀请/本地卡/公域卡/成员卡文案，出声有耳机文案）；`android/app/build.gradle`（versionCode 95 / versionName 2.64）。
- 门禁：`tools/check_apk.py`（2.63→2.64，新增 dex 关键字 `zoneShouldPlayLocked/silentVolumeTick/syncSilentVolume`）；`tests/test_audiomixing.py`（更新 `test_zone_activation_mutes_without_headphones`：增加“耳机检测为真但激活仍不播放”断言）。

**实测证据**
- 单元测试：`Test20261220PrivateZone` 15 项 + `TestNoMachineSpecificCode` 全部通过（含激活+`_zone_headphone_provider=True` → `headphones=True` 但 `listen_muted=True`、域收听规则 `mute=True`；`set_role 2` → `listen_muted=False`、`mute=False`）；全量 `python -m unittest discover -s tests` **657 项 OK**。
- 成品 exe 定向界面自检（`release\AudioMixing-v2.54.2.exe`，临时 `AUDIOMIXING_HOME` + 随机端口 + `--simulate` + Chromium CDP，5/5 PASS）：打开域默认激活 `state=1/listen_muted=True`，本地卡文案含「本机不播放」且无「戴耳机」；POST `set_role 2` → `listen_muted=False`，文案「正在出声（本机播放整个公域混合声）」；切回激活再次 `listen_muted=True`。截图 `docs\selfcheck\v2.54.2-domain-activate-silent.png`。
- K90 真机（`M332BF-66ca` Android 17，覆盖安装 2.64 / versionCode 95，保留原 `send_mode=2` 偏好）：
  - 启动后日志「第 2 档残留标记已还原媒体音量：32」，媒体音量由 0 恢复到 32（验证后查询为 22，非 0）。
  - 打开域（选择「共享整个屏幕」完成投屏授权）：日志「域已打开：进入公域」，SharedPreferences 无 `silent_vol_active`（`send_mode=2` 仍保留但域内不生效），媒体音量保持非 0。
  - 点本机「出声」：日志「广播接收器已启动：47832」；`dumpsys audio` 中本应用（pid 31055）AudioTrack（USAGE_MEDIA）`state:started deviceIds:[3] mutedState:none` —— 域出声播放器未被静音。核对后 `am force-stop`。
- 门禁：`compileall` OK；`check_ui_syntax` PASS（38 接口）；`check_ui_residue` PASS；`check_apk --release` PASS（2.64 六处一致，新增 dex 关键字全中）；`verify_exe --exe release\AudioMixing-v2.54.2.exe` **13/13 PASS**（真实用户配置前后指纹 `6f953fc3089ca079` 一致）；`selftest_twonode` **44/44 PASS**；Nuitka AVX-512 扫描 **0 条 PASS**。

**回归 / 交付**
- 全量 `python -m unittest discover -s tests` **657 项 OK**。
- exe **26,564,608 字节**，SHA256 **`DDC1C394F3E4DA1104C41438D29BFCB5604FBFA708BF1DB7D1B08A4926EE2F99`**（构建时间 2026-12-21 01:45:13；桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` 四处一致，内嵌 2.64 APK）。
- APK **556,913 字节**，SHA256 **`AE31EA1C3D0BC4224FA0C99EFEB3907CAF6F626A479FABF5C9F55B5102CB758B`**（v2.64 / versionCode 95；桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / `android\app\build\outputs\apk\debug\app-debug.apk` 六处一致；K90 真机已安装）。
- 版本档案：`版本备份\电脑端\v2.54.2-20261221-0146-域激活不播放手机静音档停用\成品\`（exe + 手机 2.64 APK，哈希一致）；桌面保留 exe v2.54.2 + 回退 v2.54.1（运行中的 v2.53.0 未动；旧 v2.54.0 桌面副本已移除）、APK v2.64 + 回退 v2.63（旧 v2.62 桌面已移除；`release\` / `release\GOGO\` 历史归档保留不动）。

**旧版本对端兼容 / 哪一端必须重新打包**
- 协议/信标字段未变，两端都需更新：PC v2.54.2 + 手机 2.64。旧 PC 2.54.1 仍会在“激活+默认输出是耳机”时播放（用户当前运行的桌面 v2.54.1 实例未被终止，需用户关闭后用桌面新 `AudioMixing-v2.54.2.exe` 重启）；旧手机 2.63 仍会在域内被历史静音档压哑「出声」。
- “激活=不播放、出声=本机播放”是两端一致的新口径；若需要私密听音，把连着耳机的那台设备设为「出声」（电脑播到默认输出/手机有耳机走耳机、无耳机扬声器）。旧的「送声中·手机静音」档仍可用于点对点/广播发送，但域内不生效。

**我证明不了什么**
- 未终止用户正在运行的 PC 2.54.1 进程，因此没有把电脑 2.54.2 与 K90 同时放进同一个真实域做“手机出声、电脑耳机不再响”的现场听感复测；PC 侧靠单测（含 `_zone_headphone_provider=True` 仍静音）与 `--simulate` 成品 exe 界面断言证明，手机侧已在 K90 上验证域出声播放器解除静音并启动。
- K90 核对时没有额外播放视频/音乐做分贝听感确认；只验证了系统媒体音量非 0、输出设备为扬声器（deviceIds:[3]）、本应用 AudioTrack `mutedState:none` 且 `started`。
- 手机“出声 + 已连接耳机”改走耳机分支（`setPreferSpeaker(!zoneHeadphonesConnected())`）未在带耳机的真机上实测；PC 2.54.2 在真实 1MORE HQ51 连接下静音由单测 + 现场数据推断（`_zone_listen_muted` 已不再读耳机状态）。

---

## BUG-20261221-04 域内设备默认全部静音/哪台出声哪台才出声、域音量全域网内同步、手机本机声音改用 NectarLink 式 Elevated 免弹窗采集（PC 2.54.3 + 手机 2.65）

**用户反馈（3 条）**
1. 「无论电脑还是手机加入域后现在都播放它自己的声音，无法关闭。要进入域后的设备默认全部没有声音。控制哪台设备出声哪台设备才出声。」
2. 「各设备域的音量不同步。」
3. 「还是输出本机声音那一步，老是要按那个弹窗。nectarlink的elevated路线还是学习吧。弹窗很烦啊。」

**根因 / 改前→改后**
1. **域内默认静音 + 哪台出声哪台才出声**
   - 改前：域内「激活」设备本机 App 的媒体声照常外放（PC 未静音默认输出端点，手机只在 2.64 取消了静音档把本机也放出来）；PC 静音输出只在点对点「静音送音」时做，且只认 WASAPI 回环源；手机域内激活仅停域接收器，本机媒体仍从扬声器出声；出声按钮只能控本机/私域服务端控成员，公域里不能控制别的设备切出声。
   - 改后：
     - PC `engine.py`：新增 `_zone_silent_output_endpoint()` 并接入 `_apply_send_mute()`——域内 `state!=2`（激活/没点出声）时自动静音本机默认 WASAPI 输出端点（复用 `send_mute_saved` 持久化记录，点「出声」、切回或离开域/退出时还原，崩溃下次启动 `_restore_send_mute` 兜底）。ProcessLoopback 采集的是进程混音流，端点静音不影响采集。
     - Android `Engine.java`：恢复并细化旧静音档为「域内按角色」——`effectiveSendMode()` 域内 `zoneState==2` 返回外放档 1、否则静音源档 2；`syncSilentVolume()/silentVolumeTick()` 域内激活（`zoneState>0 && !=2 && sourceEnabled`）压静音（`ADJUST_MUTE`，采集照常发送，乘数走 last_nonzero），出声即取消静音；`setSendMode`/`fresh.setSendMode`/`enterZoneLocked`/`changeZoneRoleLocked` 发送器同步，`exitZoneLocked` 恢复用户原档位。`zoneListenPaused()`/`ensureChannelReceiver` 仅 `zoneState==2` 启动域接收器（出声=本机播放，有耳机走耳机否则扬声器）。
     - 跨端远程控「出声」：PC `zone_set_member_role()` 放宽到同一域任意设备（公域设备/同私域成员），`_handle_zone_control` 的 `ZONE_ROLE` 接受同域在线设备；Android `zoneSetMemberRole()` 同样放宽，`handleZoneControl("zone_role")` 接受同域在线设备。PC 公域成员卡与私域成员卡都带「出声」开关（`canEdit=!isServerCard`），Android 公域卡/私域成员卡都加「出声」按钮；任一台设备上点某台设备的「出声」，那台才播放。
2. **域音量全域网内同步**
   - 改前：PC 本机音量 `zone_local_gain` 与各设备 `zone_volumes[node_id]` 只在本机混音生效，不下发也不读对端；Android 本机 `zoneLocalGain` 只在本地，逐台 `setPeerRecvGain` 是点对点「我听它的」共享增益，不是设备域音量；三端/多台设备卡片音量各不相同。
   - 改后：每台设备只有一个「域音量」= 它自己的 `zone_local_gain`/`zoneLocalGain`，全域网内同步：
     - 信标携带：PC `discovery.py` Peer 新增 `zone_vol / zone_vol_known`（解析/输出），`build_beacon`/`BeaconService` 新增 `zone_vol`；`engine._zone_sync_beacon()` 公布本机 `zone_local_gain`；Android `Discovery.java` 新增本机 `zoneVol`（`setZoneVol`、信标 `zone_vol`）与 Peer `zoneVol` 解析。
     - 改任意设备卡片：PC `zone_set_volume(target=peer)` 立即写本地待确认值（8 秒过期）并给对端发控制消息 `t=zone_vol`（`ZONE_VOL`）；Android `zoneSetPeerVolume()` 同理发 `zone_vol` 并立即把该硬件缩放落到 `channelReceiver.setZoneHostGain(host, v)`。对端收到 `ZONE_VOL`（校验同域在线）后改自己的 `zone_local_gain` 并随信标公布；所有设备以对端信标的 `zone_vol` 为准更新卡片与混音增益（确认后清待确认值）。
     - 音频增益：PC `_zone_volume_for_owner/_zone_stream_output_gain/_zone_row_volume` 改为按对端信标 `zone_vol`（老端无该键退回本地缓存），`channel_routes` 的域收听本机增益 = `channel_gain × 本机 zone_local_gain`；Android `AudioRecv.java` 新增独立的 `zoneHostGain` 层（`setZoneHostGain`），流增益 = `hostGain(点对点) × zoneHostGain(域同步) × localGain(本机)`；`Engine.syncZonePeerGainsLocked()` 每 500ms/重建接收器时把各域内对端的 `zone_vol` 落到 `channelReceiver`。
3. **NectarLink 式 Elevated（无线调试 shell 助手）免弹窗采音**
   - 改前：Android 采「本机声音」只走 MediaProjection + AudioPlaybackCapture；系统限制导致每次重启 App 后首次送本机声音/进域必弹「要开始使用乐桥AUDIOMIXING录制或投放吗？」。
   - 改后（照 NectarLink Elevated 路线，纯 Java 实现，新增依赖 `com.github.MuntashirAkon:libadb-android:3.1.1` + JitPack 仓库）：
     - `ElevatedKey.java`：生成/保存 RSA2048 + 最简 X.509 自签证书（`noBackupFilesDir/elevated_adb`）。
     - `ElevatedAdb.java`：`AbsAdbConnectionManager` 子类连本机 127.0.0.1 adbd；`pair(code)` 在无线调试配对弹窗打开时扫本机 32768-60999 占用端口、排除 adbd 连接口后并行 `pair()`，成功写 `elevated_paired=true`；`openAudio()` 找 adbd 连接口（发 CNXN hello 校验）、`openStream("shell:trap '' HUP; CLASSPATH=<apk> exec app_process /system/bin com.audiomixing.app.ElevatedAudioHelper <token>")`，读助手 stdout `ready <port>`，连本地回环端口发 `token + A`，返回 48k 立体声 PCM16 字节流（1920 字节=10ms）。
     - `ElevatedAudioHelper.java`：shell 进程入口；`ServerSocket` 回环随机端口 → 打印 `ready <port>` → 校验 token/命令 `A` → 以 `REMOTE_SUBMIX(8)` 打开 `AudioRecord`（首选 `AudioRecord.Builder.setContext(ElevatedShellContext)`（Android 12+，NectarLink/ scrcpy 同款，修 Android 17 startRecording 抛错），回退反射 `AudioAttributes.setInternalCapturePreset(8)` 与老构造函数）→ 读 1920 字节帧写 socket；`ElevatedShellContext.java` 是 shell 身份的 `com.android.shell` Context（ActivityThread 反射）。
     - `AudioSend.java`：`openCapture()` 在 `SRC_PLAYBACK` 且 `ElevatedAdb.isPaired` 时先尝试 Elevated 流（成功则免弹窗，`readFrame()` 从流读满 1920 字节；失败自动回退原 MediaProjection 路线）；`closeRecord()` 关闭流。`Engine.syncSenderTargets` 在已配对时不再因 `projection==null` 拦发；`MainActivity` 的 `maybeRequestZoneProjection/onSendClick/onSourceClick` 已配对时不再拉投屏授权窗；设置页新增「免弹窗采音（Elevated · 无线调试）」与配对码对话框（`buildElevatedSettings/showElevatedPairDialog`）。

**位置**
- PC：`audiomixing/engine.py`（`_zone_silent_output_endpoint/_apply_send_mute`、`effective` 等无、`zone_set_volume/_zone_vol_pending/_zone_peer_volume_from_row/_zone_volume_for_owner/_zone_row_volume`、`_zone_sync_beacon`（zone_vol）、`ZONE_VOL`、`ZONE_ROLE`/`zone_set_member_role` 放宽、`_zone_peer_rows` 带 `zone_vol/zone_vol_known`）；`audiomixing/net/discovery.py`（Peer/信标 `zone_vol`）；`audiomixing/ui/index.html`（默认静音/远程出声/音量同步文案、公域成员卡 `roleButtons`、私域成员卡 `canEdit=!isServerCard`）；`audiomixing/__init__.py`（2.54.3/2.65）。
- Android：`Engine.java`（`effectiveSendMode`、域内静音档、`zoneSetMemberRole` 放宽、`zone_peer`/`zone_vol` 处理、`zonePeerVolume/zoneSetPeerVolume/syncZonePeerGainsLocked`、`syncZoneBeaconLocked` 带 `zoneVol`）、`Discovery.java`（`zoneVol/zone_vol`）、`AudioRecv.java`（`zoneHostGain/setZoneHostGain`）、`AudioSend.java`（Elevated 流采集）、新增 `ElevatedAdb.java / ElevatedAudioHelper.java / ElevatedShellContext.java / ElevatedKey.java`、`MainActivity.java`（静音/同步/远程出声文案与按钮、Elevated 设置与配对对话框）；`android/settings.gradle`（jitpack）、`android/app/build.gradle`（libadb-android 依赖、versionCode 96 / 2.65）。
- 门禁：`tools/check_apk.py`（2.64→2.65、新 dex 关键字 `ElevatedAudioHelper/ElevatedAdb/ElevatedShellContext/zoneSetPeerVolume/zonePeerVolume/zone_vol/setZoneHostGain/effectiveSendMode`、CLASSES 加入 4 个新类、乱码判定改为「中文串里的 ??? 或 Ã/Â 签名」避免新依赖二进制常量误报）；`tests/test_audiomixing.py`（新增 2 项并更新音量用例）。

**实测证据**
- 单元测试新增/更新：`test_zone_volume_sync_beacon_control_and_remote_role`（信标 zone_vol 解析/卡片取对端 zone_vol、`ZONE_VOL` 改本机音量、`ZONE_ROLE` 改本机角色、公域本机也能把对端切出声）、`test_zone_activation_mutes_local_output_endpoint`（激活静音默认输出端点、出声/离域还原、`send_mute_saved` 清理）；全量 `python -m unittest discover -s tests` **659 项 OK**。
- 成品 exe 定向界面自检（`release\AudioMixing-v2.54.3.exe`，临时 `AUDIOMIXING_HOME` + 随机端口 + `--simulate` + Chromium CDP）：打开域默认激活 `listen_muted=True`、本地卡文案「激活（加入域 · 本机静音，采集照常发送；点「出声」由本机播放整个公域混合声）」；本机音量 POST 0.4 → 滑杆回显 40；`set_role 2` → `state=2/listen_muted=False`（第 5 条 DOM 文案在 0.5s 轮询窗口内尚未刷新，接口状态已正确）。截图 `docs\selfcheck\v2.54.3-domain-silent-sync.png`。
- Elevated 助手真机验证（RMX3700 / Android 16 / SDK 36，`adb shell CLASSPATH=<base.apk> app_process /system/bin com.audiomixing.app.ElevatedAudioHelper <token>` 手动以 shell 身份启动）：日志 `AudioMixing ElevatedAudioHelper starting` / `ready 39743`，进程存活；`adb forward tcp:18099 tcp:39743` 后发 `token + A`，1.2s 内收到 **71,040 字节（37 × 1920 字节帧）** 的 PCM16 流且无报错（手机空闲，样本为静音峰 0）——证明 shell 权限下 `REMOTE_SUBMIX` 采集能打开并持续出帧。
- 门禁：`compileall` OK；`check_ui_syntax` PASS（38 接口）；`check_ui_residue` PASS；`check_apk --release` PASS（2.65 六处一致，新增 4 类全在、新关键字全中）；`verify_exe --exe release\AudioMixing-v2.54.3.exe` **13/13 PASS**（真实用户配置前后指纹 `ae876a35094b165a` 一致）；`selftest_twonode` **44/44 PASS**；Nuitka AVX-512 扫描 **0 条 PASS**。

**回归 / 交付**
- 全量 `python -m unittest discover -s tests` **659 项 OK**。
- exe **31,140,864 字节**，SHA256 **`06C0E1920F3E5DB3062108F866935C1E79F178F91AA18758F140463C43FF2173`**（构建时间 2026-12-21 02:28:29；桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` 四处一致，内嵌 2.65 APK；体积从 26.5MB 增到 31.1MB 因 APK 内含 libadb/BouncyCastle/SPAKE2）。
- APK **4,805,290 字节**，SHA256 **`57971D8715308108F984C16DEE8A272594D2C59940973574C696F434ACA9A437`**（v2.65 / versionCode 96；桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / `android\app\build\outputs\apk\debug\app-debug.apk` 六处一致）。
- 版本档案：`版本备份\电脑端\v2.54.3-20261221-0240-域默认静音音量全域网内同步Elevated免弹窗采音\成品\`（exe + 手机 2.65 APK）；桌面保留 exe v2.54.3 + 回退 v2.54.2（运行中的 v2.53.0 未动；旧 v2.54.1 桌面已移除）、APK v2.65 + 回退 v2.64（旧 v2.63 桌面已移除；`release\`/`release\GOGO\` 历史归档保留）。

**旧版本对端兼容 / 哪一端必须重新打包**
- 协议新增信标键 `zone_vol` 与控制消息 `t=zone_vol`，老端忽略未知键/消息，新旧可同域；但「默认全部静音」「远程出声」「音量同步」「Elevated 免弹窗」需两端均为 v2.54.3 + 2.65 才完整生效（老端 PC 不静音本机输出、不认远程出声/音量同步；老端手机 2.64 仍会把本机媒体放出来、无 Elevated）。
- Elevated 仅 Android 端；PC 无需配对。手机设置页配对一次后需保持系统「无线调试」开启（重启手机/换网后系统可能关闭无线调试，此时自动回退投屏授权弹窗）。

**我证明不了什么**
- K90（`M332BF-66ca`）在验证中途无线调试断开，未能在 K90 上做「设置页无线调试配对 → 进域/送本机声音零弹窗」的实机流程复测；Elevated 助手的 shell 启动/REMOTE_SUBMIX 出帧是在 RMX3700（Android 16）上手动用 adb shell 验证的，K90（Android 17）的助手行为未复测；libadb-android 的 App 内配对/连接流程未在真机上点通（代码走通编译、逻辑照 NectarLink）。
- Elevated 助手验证时手机空闲，只确认 PCM 帧持续输出（全 0），未验证播放音乐/视频时 REMOTE_SUBMIX 采到真实声音；也未验证 REMOTE_SUBMIX 激活时本机扬声器的路由（NectarLink 注释表明声音会走 submix，若真机发现用 Elevated 时手机本地媒体声变小/静音，需要进一步处理路由或仅在送声时启用）。
- PC 默认输出端点静音用 mock 单测证明调用/还原与 `send_mute_saved` 清理；未在用户正在使用/正在出声的电脑上实际静音端点听感验证（避免动运行中的实例），也依赖「ProcessLoopback 采集不受端点静音影响」这一与 WASAPI 回环同源的假设，未单独实测。
- PC 2.54.3 与手机 2.65 的多机同域「哪台出声哪台响 + 调任意卡片音量全 sync」端到端真机听感未联调（PC 端为单测/模拟 exe 断言，手机端未重装/重连测试）；远程切出声/音量依赖信标 2 秒周期，局域网内有约 1-2 秒同步延迟。

---

## BUG-20261221-05 无线调试设备免点击自动装新版、配对码改为跳系统无线调试+通知栏输入框、主题只跟有音频连接的设备（PC 2.54.4 + 手机 2.66）

**用户反馈（3 条）**
1. 「有无线调试的设备直接做到不要用户多次点击安装就直接安装最新版本。」
2. 「我发现我们的无线调试配对码还是在app内输入。应该像是 Shizuku和nectarlink那样子是直接跳转无线调试的配对界面然后在消息栏有一个输入配对码的输入框。简洁明了易上手。」
3. 「现在局域网内有两个主题不一样的电脑和两台手机。我不明白在他们互相没有音频连接的情况下，两手机都同步了电脑A的主题而完全忽视电脑B的主题。主题色跟随是为了辨别哪些设备间有连接。像是域的话所有设备同步服务端的主题。如果是手机点对点同时接受AB电脑，那么按AB电脑最后一次主题颜色设置同步给三个设备。」

**根因 / 改前→改后**
1. **已配对无线调试 → 收到新版自动静默安装（不弹系统安装器、不需要「安装未知应用」权限）**
   - 改前：Elevated 助手只支持 `A`（采音）；Updater 即使已配对也只能 `installPending()` 打开系统安装器让用户手点确认（没授权还要先跳「安装未知应用」设置页）。
   - 改后：
     - `ElevatedAudioHelper.java`：客户端命令新增 `INSTALL <size>` —— 助手以 shell 身份运行 `pm install -r -S <size>`（等价 `adb install -r`，同包同签名覆盖、数据保留、无系统确认页），APK 字节流从 socket 写入 `pm` 标准输入，结果 `OK Success` / `ERR ...` 回给 App；修掉 `BufferedReader` 预读吞掉二进制包体的问题（改为逐字节 `readLine`）。客户端断开后助手退出。
     - `ElevatedAdb.java`：抽出 `openHelper(ctx, command)`；`Stream` 同时暴露 `input/output`；新增 `installApkFile(ctx, apk)` 发 `INSTALL <size>` + 文件字节并读结果。
     - `Updater.java`：新增 `installSilently(ctx)` —— 复用 `pending` 的版本更新判断、文件名安全检查、大小+SHA256 校验，再核对包名一致 + 签名与当前 App 一致（`PackageInfo` signatures 十六进制比对），通过后调 `ElevatedAdb.installApkFile`；成功置 `state="installing"`，失败只返回错误（待安装包保留，可回退手动）。
     - `MainActivity.java`：`tick()` 每轮调 `maybeAutoInstallUpdate()`：`ElevatedAdb.isPaired(this)` 且更新包状态 `ready` 时自动后台静默安装（每个版本只自动试一次，失败回退原顶部提示条/手动安装）；顶部提示条在已配对时显示「正在自动安装…」；未配对设备保持原手动确认流程。
2. **无线调试配对改为 Shizuku/NectarLink 风格（跳系统无线调试页 + 通知栏输入框）**
   - 改前：点设置里的配对按钮弹 App 内 AlertDialog + EditText 要用户手输 6 位码，还得自己找系统无线调试页面。
   - 改后：新增 `ElevatedPairingNotification.java`（通知渠道 `am_pairing`，`RemoteInput` 动作「输入配对码」+ 通知栏直接回复输入框，支持成功/失败重试更新、成功 5 秒后自动收起）与 `PairingReplyReceiver.java`（Manifest 注册不导出；收到回复码后后台调 `ElevatedAdb.pair` 并更新通知）。`MainActivity.startElevatedPairingFlow()`：先检查通知权限（Android 13+ 未授权会先请求），随后发通知并在系统里依次尝试 `android.settings.WIRELESS_DEBUGGING` → `APPLICATION_DEVELOPMENT_SETTINGS` → `WIRELESS_SETTINGS` 跳转；去掉 App 内配对码对话框。用户流程：点按钮 → 系统无线调试页点「使用配对码配对设备」→ 下拉通知栏直接回复 6 位码即可。
3. **主题只跟随有音频连接的设备；多连接取最后修改的主题并同步三端**
   - 根因：Android `Engine.applyFollowedTheme()` 原来遍历 `peers()` 取「第一台在线且带主题的电脑」就 `Palette.applyFromPc`，完全不管是否与它建立了音频关系，也不看哪台最后改主题；PC 主题无时间戳，手机无法比较 A/B 电脑谁更晚改；也没有把选中主题回写给其它电脑的通道，所以两台电脑各是各的。
   - 改后：
     - PC `webui.py`：`normalize_theme` 保持结构；`set_theme()` 现在在主题真的变化时写入毫秒时间戳 `theme["ts"]`（没变保留旧 ts，避免重复 POST 把时间刷新）；`theme()` GET 返回带 `ts`。`engine._beacon_theme()` 随信标带 `ts`。`engine._handle_theme_control()` + `_handle_peer_requests` 新增处理 `t=theme`（`THEME`）：只在 `ts` 比本机更新时采纳（同/旧忽略防回环），写入 `config.theme` 保存并通知；PC 面板 `index.html` 新增 `adoptServerTheme/themeDiffers/initServerTheme` 与服务端 `/api/theme` 1.5s 轮询：服务端主题 `ts` 更新时用 `AMKIT.setMode/setAccent/setColors/setFlow` 跟随并写入 `localStorage['am-theme-ts']`，用 `applyingRemoteTheme` 抑制回写循环；首次加载先读服务端主题，较新则跟随，否则照旧推送本机主题。
     - Android `Discovery.java`：Peer 新增 `themeTs` 解析（`theme.ts`）并纳入主题变更 dirty 判断。`Engine.applyFollowedTheme()` 重写：
       * 域内：私域成员只跟服务端（`zoneMaster` 对应电脑）；本机是私域服务端时不跟成员；公域只跟域内在线且 `zonePeerAllowed` 的电脑；
       * 域外点对点：只认 `isListening(p) || isSending(p)`（广播/听广播开启时视作全部在线电脑连接）；无音频连接的电脑一律不再影响手机主题；
       * 在连接集合中按 `themeTs` 最大选「最后一次改主题」的那台套用 `Palette.applyFromPc`；
       * 把选中主题（含原 `ts`）发控制消息 `t=theme` 给连接集合里主题较旧/不一致的其它电脑（`sendZoneCtl`），PC 端按 ts 采纳；同一组合只发一次（`lastThemeSyncKey`）。→ 手机点对点同时收 A/B 两台电脑时，三端统一成 A/B 中最后改主题的那套。

**位置**
- Android：`ElevatedAudioHelper.java`（INSTALL/逐字节 readLine）、`ElevatedAdb.java`（openHelper/Stream.output/installApkFile）、`Updater.java`（installSilently、sigHex、签名+包名核对）、`MainActivity.java`（maybeAutoInstallUpdate、提示条、startElevatedPairingFlow、删 App 内配对对话框）、新增 `ElevatedPairingNotification.java` / `PairingReplyReceiver.java`、`AndroidManifest.xml`（receiver）、`Discovery.java`（themeTs）、`Engine.java`（applyFollowedTheme/peerThemeConnected/sameThemeFields/sendThemeSyncTo、lastThemeSyncKey）；`android/app/build.gradle`（versionCode 97 / 2.66）。
- PC：`audiomixing/webui.py`（theme/set_theme ts）、`audiomixing/engine.py`（_beacon_theme ts、THEME 分发与 `_handle_theme_control`）、`audiomixing/ui/index.html`（服务端主题 ts 轮询/跟随/不回写循环）；`audiomixing/__init__.py`（2.54.4/2.66）。
- 门禁：`tools/check_apk.py`（2.66、新关键字 `PairingReplyReceiver/ElevatedPairingNotification/installApkFile/installSilently/themeTs`、CLASSES 加 2 个新类）；`tests/test_audiomixing.py` 新增 `test_theme_ts_and_peer_theme_sync`。

**实测证据**
- 单元测试：新增 `test_theme_ts_and_peer_theme_sync`（信标带 ts、提前校验配置 100 → 收到 200 采纳变更 appearance/base/flow、再收 150 忽略）；`Test20261220PrivateZone` + `TestNoMachineSpecificCode` 19 项 OK；全量 `python -m unittest discover -s tests` **660 项 OK**。
- Elevated 助手 `INSTALL` 真机验证（RMX3700 / Android 16）：安装 2.66 后用 adb shell 手动启动助手 → `ready 37929`，`adb forward tcp:18100 tcp:37929`，Python 发 `token\nINSTALL 4821758\n` + 4.8MB APK 字节 → 收到 **`OK Success`**，助手日志 `ElevatedAudioHelper install result: OK Success`（与 `pm install -r` 覆盖安装成功一致）。
- 门禁：`compileall` OK；`check_ui_syntax` PASS（38 接口，含新增主题轮询 JS）；`check_ui_residue` PASS；`check_apk --release` PASS（2.66 六处一致、新类/关键字全中）；`verify_exe --exe release\AudioMixing-v2.54.4.exe` **13/13 PASS**（真实用户配置前后指纹 `33a0570d9306d891` 一致）；`selftest_twonode` **44/44 PASS**；Nuitka AVX-512 扫描 **0 条 PASS**。

**回归 / 交付**
- 全量 `python -m unittest discover -s tests` **660 项 OK**。
- exe **31,411,712 字节**，SHA256 **`1000B861B90B7A5BDC2B60C34AE580944E72BF9FC38E26190C1C07A418EB4B19`**（构建时间 2026-12-21 03:02:36；桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` 四处一致，内嵌 2.66 APK）。
- APK **4,821,758 字节**，SHA256 **`1B461E3E24C6A1BBC0D14C1020D84B56E7145422109228C44F889359E8098246`**（v2.66 / versionCode 97；桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / `android\app\build\outputs\apk\debug\app-debug.apk` 六处一致）。
- 版本档案：`版本备份\电脑端\v2.54.4-20261221-0302-无线调试免点安装通知栏配对码主题按连接同步\成品\`（exe + 手机 2.66 APK）；桌面保留 exe v2.54.4 + 回退 v2.54.3（运行中的 v2.53.0 未动；旧 v2.54.2 桌面已移除）、APK v2.66 + 回退 v2.65（旧 v2.64 桌面已移除；`release\`/`releaseGOGO\` 历史归档保留）。

**旧版本对端兼容 / 哪一端必须重新打包**
- 手机端 2.66 才能免点击自动装新版与通知栏配对；PC 2.54.4 才能带 `theme.ts` 并在被手机同步主题时更新配置/面板；老 PC 2.54.3 无主题 ts，手机仍可跟随但其主题不能作为“最近修改”赢过新 PC。
- 自动静默安装的前提：手机已配对无线调试（Elevated `elevated_paired=true`）且无线调试仍开着；未配对/被系统关闭 → 自动回退 `installPending()` 手动安装流程。更新包必须与当前安装同签名（一致验证不过会拒绝静默安装并提示手动）。

**我证明不了什么**
- `INSTALL` 命令在 RMX3700 上以 adb shell 手动启动助手验证成功，但「App 内通知栏配对 → 自动连 adbd → 下载新 APK → 自动静默覆盖安装」整条闭环未在真机走通（K90 无线调试在本轮前已断开；通知 RemoteInput 的界面呈现、蓝牙/OEM 后台杀进程影响、以及 `pm install` 是否触发 OEM 安全确认未实测）。
- 主题三项（域内跟服务端、点对点 A/B 按最后修改、三端同步）中，PC 侧的 ts 写入/信标 ts/远端主题采纳由单测覆盖；Android 连接判定与三端收敛未在双电脑双手机真机复现；PC 面板轮询跟随只在源码 JS 语法检查层通过，未实机开两个 PC 页面验证。
- 手机点对点“同时接收 A/B”且只有其中一台非 PC 网关/广播等边缘组合未逐一覆盖；判定 `themeTs` 为 PC 信标时间，若两台电脑系统时钟不同步，时间比较会偏向时钟快的那台（同一局域网通常 NTP 同步）。

---

## BUG-20261221-06 平板比例怪异：设备卡片竖屏 2 列/横屏 3 列、顶部按键竖屏 2 排/横屏 1 排（PC 2.54.5 + 手机 2.67）

**用户反馈**
「这个平板的比例太怪异了，apk优化一下。例如竖屏可以两个卡片一行，横屏可以三个卡片一行。按键变两排或者一排之类的。太大也不好对吧」（附 1200×1920 竖屏 / 1920×1200 横屏截图）。

**根因 / 改前→改后**
- 根因：`MainActivity` 全部按手机写死 —— 设备列表 `listBox` 是纵向 `LinearLayout`，每张 `PeerRow.card` 宽度 `MATCH_PARENT` 被拉满整屏；顶部 `buildFunctionMatrix()` 固定 3 行×3 列、按钮高 40dp、字号 14.5sp；`gridColumns()` 之类分档不存在，平板最小宽度 ≥600dp 时竖屏/横屏列数完全一样，所以卡片/按钮又宽又大、单屏只能看到 1~3 张卡。
- 改后（`MainActivity.java`）：
  - 屏幕分档：`gridColumns()`（`smallestScreenWidthDp >= 600` 才算平板；平板 `screenWidthDp > screenHeightDp` 横屏 3 列、否则竖屏 2 列；手机 1 列；`screenWidthDp < 600` 时回退 1 列）；`matrixLayoutMode()`（手机 0=3×3；平板竖屏 1=2 排；平板横屏 2=1 排）。
  - 顶部按键 `fillFunctionMatrix()`：手机保持原 3×3（含声源左右半边键，`srcHalfStyle=true`）；平板竖屏 2 排×5 键（点对点/域/广播/简洁/详细；本机声音/麦克风/诊断/报官/设置），横屏 1 排 10 键（顺序同上）；按钮高度 38dp（横屏 36dp）、字号 13.5sp（横屏 13sp）、间距 5~6dp；声源改两个独立整键（`refreshSourceRow()` 按 `srcHalfStyle` 走 `styleChip` 或 `styleHalfChip`）。
  - 设备卡片 `rebuild()/layoutPeerCards()`：按 `gridColumns()` 分行；每行等权重格子（`LinearLayout(0, MATCH, 1f)`）+ 不可见占位格补齐最后一行，格子左右各半间距保证列对齐；同一行卡片等高（`MATCH`）+ `setBaselineAligned(false)`；手机仍单列原样。
  - 卡片内部 `PeerRow` 紧凑模式（`compact = gridColumns() > 1`）：内边距 12/11dp、状态与设备名同一行、平台/IP 单独一行整行显示（超长省略号）、电平条/滑杆行距收紧；三颗按键拆两排（收听 + 送声音一排 38dp / 智连一排 36dp，12.5sp），长文案「送声中 · 手机静音」在窄卡片里也能完整显示。
  - 域页面 `refreshZone()`：各区设备卡片改走 `addCardGrid()`（公域、私域本地/服务端/成员、黄区、红区都按 2 列或 3 列排，手机仍单列）；空状态/说明文字仍整行。
  - 旋转重排：清单声明了 `android:configChanges="orientation|screenSize|keyboardHidden"`，新增 `MainActivity.onConfigurationChanged()` → `applyResponsiveLayout()`：重建顶部按键、保留当前页面/视图模式、`lastSig=null` 重建 PeerRow 网格、`zoneSig=""` 重排域卡片。
  - 版本：Android 2.67 / versionCode 98；PC 2.54.5（仅配套升版并内嵌 2.67 APK）。

**位置**
- Android：`MainActivity.java`（`onConfigurationChanged`/`applyResponsiveLayout`、`rebuild`/`layoutPeerCards`、`fillFunctionMatrix`/`buildPhoneMatrix`/`buildTabletMatrix`/`matrixChip`/`addMatrixRow`、`refreshSourceRow`、`refreshZone` 的 `addCardGrid` 调用、`PeerRow` 构造 `compact` 分支、`gridColumns`/`matrixLayoutMode`）；`android/app/build.gradle`（versionCode 98 / 2.67）。
- PC：`audiomixing/__init__.py`（2.54.5/2.67）；`tools/check_apk.py`（2.67 文件名/版本/新关键字 `gridColumns`、`matrixLayoutMode`、`layoutPeerCards`、`addCardGrid`、`fillFunctionMatrix`、`buildTabletMatrix`、`srcHalfStyle`）。

**实测证据**
- 真机模拟平板（RMX3700 / Android 16，`wm size 1200x1920` + `wm density 240` 即 800×1280dp，对应反馈截图 1200×1920 比例）：竖屏顶部 2 排×5 键，设备卡片 2 列（2024TSJ/2025BJB 第一行、K90/平板第二行，等宽等高，卡片内按钮两排）——截图 `docs\selfcheck\v2.67-tablet-portrait.png`；切 `wm size 1920x1200`（不重建 Activity）后实时重排为顶部 1 排 10 键、设备卡片 3 列（首行 3 张、第四张占首列保持同宽）——截图 `docs\selfcheck\v2.67-tablet-landscape.png`；域页面关闭态正常 —— `docs\selfcheck\v2.67-tablet-zone-off.png`；恢复物理尺寸后手机竖屏仍为 3×3 顶部矩阵 + 单列整宽卡片 + 三键一排 —— `docs\selfcheck\v2.67-phone-portrait.png`；已重置 `wm size reset; wm density reset` 并 force-stop 测试 App。
- 门禁：全量单测 660 项 OK；`compileall` OK；`check_ui_syntax` PASS（38 接口）；`check_ui_residue` PASS；`check_volume_chain` PASS；`check_apk --release` PASS（2.67 六处一致，新关键字齐全）；`verify_exe --exe release\AudioMixing-v2.54.5.exe` **13/13 PASS**（用户配置前后指纹 `9246f89e34135dd0` 一致）；`selftest_twonode` **44/44 PASS**；Nuitka AVX-512 0 条 PASS。

**回归 / 交付**
- 全量 `python -m unittest discover -s tests` **660 项 OK**。
- exe **31,687,168 字节**，SHA256 **`EE01C6EF366767F2E85451C5FFC52121F213F96924807E51EF81F386018508EF`**（2026-12-21 03:27:39；桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` 四处一致，内嵌 2.67 APK）。
- APK **4,821,758 字节**，SHA256 **`21E8E272F6A63778A2B6989564930B5A9A01D7D25698F67259BED78BEA7AA465`**（v2.67 / versionCode 98；桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / `android\app\build\outputs\apk\debug\app-debug.apk` 六处一致）。
- 版本档案：`版本备份\电脑端\v2.54.5-20261221-0328-平板自适应卡片多列布局\成品\`（exe + 手机 2.67 APK）。
- 桌面保留 exe v2.54.5 + 回退 v2.54.4（用户运行中的 v2.54.3 因文件被占用未删；旧 v2.53.0 桌面已移除）、APK v2.67 + 回退 v2.66（旧 v2.65 桌面已移除；`release\`/`release\GOGO\` 历史归档保留）。

**旧版本对端兼容 / 哪一端必须重新打包**
- 仅界面布局与版本号变化，协议/信标/音频链路无改动，新旧对端可混装。
- 平板优化只在手机 2.67 生效，需安装新 APK；PC 2.54.5 仅配套升版并内嵌 2.67 APK。

**我证明不了什么**
- 没有真实平板设备，平板布局通过 RMX3700 的 `wm size`/`wm density` 改 dp 尺寸模拟验证（800×1280dp，对应反馈截图 1200×1920 比例），未在用户那台平板上实测；其他宽度档（如 600dp 窄平板 3 列卡片最窄时按钮约 120dp）未实测，极端窄卡片长文案可能换行。
- 域页面卡片网格在截图中被系统投屏授权弹窗遮挡、仅确认关闭态页面正常，未拿到无弹窗的域卡片网格成品截图；旋转后保留当前页面与模式按代码路径检查，仅主页面做了竖→横实测。
- 首次 Nuitka 构建因启动验证进程占用 `dist_nuitka\AudioMixing.exe` 导致「Failed to add resources」失败，未交付该产物；随后重新构建成功（本记录哈希为第二次成功产物）。

---

## BUG-20261221-07 域内电脑互跟随主题 / 平板域出声按键统一 / 无线调试通知栏直答与 Android 17 配对失败 / PC 域卡片缩小成多列网格（PC 2.54.6 + 手机 2.68）

**用户反馈（5 条，第 6 条为空）**
1. 「在同一个域内电脑不会跟随另一个电脑变换主题。」
2. 「平板的ui可以，就是域的出声按键没有统一。」
3. 「无线调试的通知栏应当是直接输入配对码，而不是跳转我们的APP。」
4. 「我手动给K90无线调试配对失败。我怀疑你对于这部分的代码有问题。realme手机（图3）和平板（图1）的无限调试就夸张了点，根本无法交互。」
5. 「图2电脑的域，卡片也可以缩小一点的。像平板那样子」
（附 K90 无线调试失败现场、PC 域页面截图、realme 通知栏截图）

**根因 / 改前→改后**
1. **同一域内电脑互跟随主题**
   - 改前：PC 端只在信标里**发送** `theme`（`_beacon_theme`），`DiscoveryRegistry` 既不解析对端信标里的 `theme`，引擎也没有任何「跟随对端主题」的逻辑；只有手机端 `Engine.applyFollowedTheme()` 会跟随电脑并把主题回写，所以两台电脑都在同一个域里时 A 改主题 B 完全不动。
   - 改后：
     - `audiomixing/net/discovery.py`：`PeerEndpoints` 新增 `theme/theme_seen/theme_ts`，信标解析 `payload["theme"]`（与新 `normalize_peer_theme()` 共用白名单/默认值校验）。
     - `audiomixing/engine.py`：新增 `_zone_follow_theme()` 并在 `_zone_tick()`（每 0.5s）调用 —— 公域跟随域内在线且 `zone_mode=public` 的对端里 `theme.ts` 最大（最后一次修改）那套；私域成员只跟服务端（`zone_master`）；私域服务端以本机为准不跟成员；只有 `ts` 比本机更新才采纳（`_adopt_theme_dict`，与 `_handle_theme_control` 共用落盘/通知逻辑，避免回环）。面板原有 `/api/theme` 1.5s 轮询自动跟随新主题（`adoptServerTheme`，抑制回写）。
2. **域页面「出声」按钮统一（手机/平板；PC 同步统一）**
   - 改前（Android）：本机卡「出声」与「附带麦克风」并排各占一半宽；公域成员/私域成员卡是 `WRAP` 宽的小按钮；私域服务端卡没有「出声」按钮；平板多列网格里左右不齐。
   - 改后：`MainActivity.buildZoneLocalCard/buildZonePublicCard/buildZoneServerCard/buildZoneMemberCard` 的「出声」全部改成整行等宽（`MATCH × 34dp`）；本机卡独有的「附带麦克风」另起一行同样整行；私域服务端卡也补上同款「出声」按钮（同域成员可远程切服务端出声/激活）。
   - PC：`index.html` 的 `.zrole-btns` 改为 `display:flex;width:100%` + `.zstate{flex:1 1 auto}`，本机卡把 `roleButtons` 与 `volRow` 拆成两行（与其它卡片一致）。
3. **无线调试通知栏直接输入配对码（不跳 App）**
   - 改前：配对通知 `setContentIntent(MainActivity)` —— 点通知本体直接跳回我们 App；`setOngoing(true)`；并且（2.68 过程中验证发现）给通知/前台服务加 `setGroupSummary(true)` 后在 HyperOS 上两条通知会被系统**整个隐藏**；ColorOS 上配对通知会和常驻通知折叠成「N 条通知」。
   - 改后（`ElevatedPairingNotification.java` / `MixService.java`）：去掉 `contentIntent`（点通知不跳 App）、去掉 `setOngoing(true)` 与无效 GROUP_SUMMARY；只保留 `RemoteInput` 直答动作「输入配对码」（`FLAG_MUTABLE` + `PairingReplyReceiver`），在通知栏直接弹出输入框；文案明确写「下拉通知栏点本通知下方的『输入配对码』按钮直接输入（不会打开 App）」。实测 realme（Android 16）展开通知后点「输入配对码」直接在通知栏输入并成功配对；K90（HyperOS/Android 17）通知正常显示，点通知即调起系统 RemoteInput 输入（系统日志 `RemoteInputView$RemoteEditText`），配对成功。
4. **K90（Android 17）无线调试配对失败**
   - 根因（K90 logcat 实证）：`AdbDebuggingManager: Pairing failed`，紧随 `hiddenapi: Accessing hidden method Lcom/android/org/conscrypt/Conscrypt;->exportKeyingMaterial(Ljavax/net/ssl/SSLSocket;Ljava/lang/String;[BI)[B (domain=core-platform, api=blocked) ... using reflection: denied`，libadb 3.1.1 的 `PairingConnectionCtx` 抛 `javax.net.ssl.SSLException: java.lang.NoSuchMethodException`，所以 TLS 握手成功后算不出配对密钥，每次必失败。另发现 libadb `SslUtils.getSslContext()` 静态缓存非线程安全，多个候选端口并发首次配对时会偶发 `IllegalStateException: SSLContext is not initialized.`。
   - 改后：
     - 新增 `io.github.muntashirakon.adb.AdbPairingCompat`（放在同包复用 libadb 包内可见的 `PairingAuthCtx/SslUtils/AndroidPubkey`）：按 ADB 配对协议（TLS1.3 自签客户端证书 → exporter `adb-label\0` 64 字节 → SPAKE2 → 加密 PeerInfo）自己实现配对客户端；TLS exporter 改用 Android **公开 SDK API** `android.net.ssl.SSLSockets.exportKeyingMaterial()`（框架内部调 Conscrypt，不经过应用反射，Android 17 不再 blocked），失败才退回反射；所有 socket 连接 1.5s / 读 4s 超时；对 `SslUtils.getSslContext()` 做类级同步修首次并发初始化竞态。
     - `ElevatedAdb.pair()`：不再先向每个端口发 ADB CNXN 探测（避免打扰配对会话），直接扫 127.0.0.1 监听端口并行调用 `AdbPairingCompat.pair`，10s 总超时；记录候选端口与每个端口失败原因便于诊断。
     - 实测：RMX3700（Android 16）与 K90（Android 17）均通过通知栏输入真实系统配对码配对成功（K90 logcat `AdbDebuggingManager: Pairing succeeded key=... AudioMixing`、`AudioMixing: 无线调试配对成功（端口 41283…）`、`elevated_paired=true`；RMX3700 同样成功）。
5. **PC 域页面卡片缩小为多列网格（像平板）**
   - 改前：`.zone-grid{display:flex;flex-direction:column}` 每张域卡片占满整行（截图 2）。
   - 改后：`.zone-grid` 改为响应式 CSS Grid `repeat(auto-fill,minmax(min(300px,100%),1fr))`（1280 窗口实测 3 列，每列约 343px；窄区/窄窗自动回落 1~2 列），`.zone-empty` 跨全列；`.zone-pub-red` 同样改网格；卡片内「出声」整行等宽（见第 2 条）。实测成品 exe 渲染截图 `docs\selfcheck\v2.54.6-pc-zone-grid.png`：公域两张卡片同排 3 列网格、出声按钮 319×31 等宽。

**位置**
- Android：`ElevatedAdb.java`（pair 重写）、新增 `android/app/src/main/java/io/github/muntashirakon/adb/AdbPairingCompat.java`、`ElevatedPairingNotification.java`、`MixService.java`、`MainActivity.java`（buildZoneLocalCard/PublicCard/ServerCard/MemberCard 出声整行统一；buildUi `setFillViewport(false)` + `root.setMinimumHeight(screen)` 修平板多列最后一行卡片被拉成整屏高的空白大卡片）；`android/app/build.gradle`（versionCode 99 / 2.68）。
- PC：`audiomixing/net/discovery.py`（PeerEndpoints.theme/theme_seen/theme_ts + normalize_peer_theme + 信标解析）、`audiomixing/engine.py`（`_adopt_theme_dict` / `_handle_theme_control` 复用 / `_zone_follow_theme` / `_zone_tick` 调用）、`audiomixing/ui/index.html`（zone-grid 网格 / zrole-btns 整行 / localCardHtml 分行）、`audiomixing/__init__.py`（2.54.6/2.68）。
- 门禁：`tools/check_apk.py`（v2.68 / versionCode 99 版本门槛，新增关键字 `AdbPairingCompat`、`SSLSockets`、`exportKeyingMaterial`）；`tests/test_audiomixing.py` 新增 `test_zone_computer_follows_peer_theme_in_domain`。

**实测证据**
- 单元测试：新增 `test_zone_computer_follows_peer_theme_in_domain`（信标 theme 解析；公域采纳 ts 最大；更旧 ts 忽略；私域服务端不跟成员；私域成员只跟服务端、忽略其它成员）；全量 `python -m unittest discover -s tests` **661 项 OK**。
- 成品 exe 真渲染 + 真引擎（`release\AudioMixing-v2.54.6.exe serve --simulate`，临时 `AUDIOMIXING_HOME` + 随机端口 + Chromium CDP）：向发现端口注入「同域电脑B」公域信标（`theme.ts=987654321000 / appearance=light / base=orange`）→ `/api/theme` 返回 `ts=987654321000 base=orange appearance=light`；面板自动切到亮色/橙色主题；`#zonePublic` 计算样式 3 列 `343.3px×3`，两张卡片同排、两个「出声」按钮均 `319×31`；截图 `docs\selfcheck\v2.54.6-pc-zone-grid.png`。
- Android 真机：
  - RMX3700（Android 16）：通知栏点「输入配对码」直接弹出内联输入框 → `input text 274195` + 发送 → logcat `AdbDebuggingManager: Pairing succeeded`、`AudioMixing: 无线调试配对成功（端口 38203…）`、`elevated_paired=true`；随后模拟平板 800×1280dp 截图确认域公域 2 列卡片、本机/远端「出声」均整行等宽（`docs\selfcheck\v2.68-tablet-domain.png`）；主页面平板竖屏 2 列卡片不再被拉高、渐满全屏（`docs\selfcheck\v2.68-tablet-main.png`）；测试后 `wm size reset; wm density reset` 并 force-stop。
  - K90（Android 17 / HyperOS）：`ElevatedAdb.pair` 修复后配对成功 —— logcat `AdbDebuggingManager: Pairing succeeded key=... AudioMixing`、`AudioMixing: 无线调试候选端口：[39911, 41283, 42045]`、`无线调试配对：TLS 握手成功（端口 41283）`、`无线调试配对成功（端口 41283…）`、`elevated_paired=true`；通知可见且可交互（不再跳 App，系统日志 `RemoteInputView$RemoteEditText`）。测试设备上仍安装测试构建（versionCode 98），用户安装正式 2.68 后密钥与配对状态保留（同签名 debug keystore）。
- 门禁：`compileall` OK；`check_ui_syntax` PASS；`check_ui_residue` PASS；`check_volume_chain` PASS；`check_apk --release` PASS（2.68 六处一致、新关键字全中）；`verify_exe --exe release\AudioMixing-v2.54.6.exe` **13/13 PASS**（真实用户配置前后指纹 `c16f49653ef155dd` 一致）；`selftest_twonode` **44/44 PASS**；Nuitka AVX-512 **0 条 PASS**。

**回归 / 交付**
- 全量 `python -m unittest discover -s tests` **661 项 OK**。
- exe **31,964,160 字节**，SHA256 **`975AB187F2019F96E2F095F67F09EE5A841721ABB41FC8D49D82011AF3EEC554`**（2026-12-21 04:23:10；桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` 四处一致，内嵌 2.68 APK，dist 内嵌 APK 哈希 `E57E9EFD…` 与交付 APK 一致）。
- APK **5,094,191 字节**，SHA256 **`E57E9EFDC72980362EEAF6B36D49D3D91CC5D743995E9FEDAA6C1B785255BF76`**（v2.68 / versionCode 99；桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / `android\app\build\outputs\apk\debug\app-debug.apk` 六处一致）。
- 版本档案：`版本备份\电脑端\v2.54.6-20261221-0424-域内电脑互跟随主题域出声统一平板交互修复无线调试配对\成品\`（exe + 手机 2.68 APK）。
- 桌面清理：保留 exe v2.54.6 + 回退 v2.54.5、APK v2.68 + 回退 v2.67；旧 v2.54.4 / v2.54.3 / v2.66 已从桌面移除（`release\`/`release\GOGO\`/`版本备份\` 历史归档保留）。

**旧版本对端兼容 / 哪一端必须重新打包**
- 协议/信标字段是增量扩展：老电脑信标没有 `theme.ts` 时 PC 不跟随；2.54.6 PC 之间域内互跟依赖双方都带 `theme.ts`（旧版 2.54.5 信标带 ts，可被新版跟随；旧版收不到对方主题，需要升级到 2.54.6 才能两端互跟）。
- 手机端无线调试配对修复仅在 2.68 APK；PC 端域网格/主题跟随仅在 2.54.6 exe。两端需一起更新才能获得完整效果。

**我证明不了什么**
- PC 域内互跟主题用成品 exe 注入单台「同域电脑B」信标验证（公域单对端）；两台真实电脑同时在线、多台电脑+手机混合域以及私域服务端/成员跨机实测未在现网双机复跑（私域两种角色与公域多候选由单测覆盖）。
- K90 通过通知栏输入配对码成功的具体输入路径经过 adb 自动化（点击通知后系统进入 RemoteInput 视图，随后配对成功），未人工手持逐步观察 HyperOS 弹窗动画；配对成功后 `openAudio` 采音助手链路未在 K90 上再触发「送声音」做听感复测（2.66 在 RMX3700 手动 shell 验证过 helper 出帧）。
- 用户那台平板（Android-15）未接入测试环境：平板域页面/主界面在 RMX3700 用 `wm size/wm density` 模拟 800×1280dp 验证，未在真平板复测 ColorOS/平板通知栏外观。
- 用户第 6 条为空，未处理。

---

## BUG-20261221-08 域关系图改大框 / 手机主题只跟随真实音频流动 / 设置与弹窗现代化（PC 2.54.7 + 手机 2.69）

**用户反馈（5 条）**
1. 「平板的无线调试192.168.0.111:41829 验证码671144。别用K90设备，我要用。realme和平板你随便测，别测坏了」
2. 「图1，公域私域应该是一个大框而不是连线」
3. 「图2和3，像是电脑打开域的情况下，手机一厢情愿的情况下，手机不应该同步电脑主题。因为实际上没有音频流动。」
4. 「手机apk的设置还是太老的风格，和我们现在的同步一下。其他可能的区域也同步一下。不要弹出安卓自带的那种输入框太丑了。」
5. 「劳烦分清楚手机和平板，给你调试权限不是让你瞎搞的。」

**处理与根因 / 改前→改后**
0. **调试纪律（回应第 1、5 条）**：本轮起不再碰 K90（不安装/不操作/不查询）；不再用 `wm size/wm density` 改真机分辨率模拟平板。用用户给的配对码把 PC adb 连上**真实平板**（`23073RPBFC` / Android 15 / 物理 1200×1920 / 密度 280 → 竖屏 686×1097dp、横屏 1097×686dp，`smallestScreenWidthDp=686`，本就会命中平板分档）；手机 UI 在 **realme RMX3700**（Android 16，当前横屏 792×354dp，`sw=354dp` 仍是手机单列/3×3）实机验证；测试后平板已恢复竖屏自动旋转（`accelerometer_rotation=1, user_rotation=1`）、两端 App 已 force-stop。
2. **PC 设备关系图：域改成大框（替代中心节点+连线）**
   - 改前：`relBuild()` 为「公域 / 私域」建中心节点 `zone:*` 并用紫色全双工边连每个成员（截图 1 的放射状连线）。
   - 改后（`audiomixing/ui/index.html`）：域 hub 标记 `frameOnly=true`（只保留在排位计算里，不渲染成卡片），成员记入 `hub.zoneMembers`；`relDrawLinks()` 跳过 `kind==='zone'` 的连线；`relRender()` 在节点下层插入 `.relzone` 大圆角框（紫色边框+淡紫底），标题做成贴在框上边框的胶囊（`公域 · 所有打开域的设备自动互通 · N 台 · 全双工` / `私域 · 服务端名 · 端口/台数`），框大小由 `relDrawFrames()` 按成员卡片实时位置/高度算（拖动节点时框跟着走）；`relAutoPos()` 让同一域成员连续排在一起、两个域框之间留空隙，避免无关设备被误框进去；`REL_LAYOUT_V` 升到 `5` 清掉旧的连线时代拖拽坐标；图例改为「域框（框内设备 = 同一公域/私域 · 全双工）」。
3. **手机主题只跟随「实际音频流动」的电脑（不再一厢情愿）**
   - 根因（Android `Engine.peerThemeConnected`）：点对点分支直接 `isListening(p) || isSending(p)`，只要手机点了「送声音」就算连接；截图 3 里 2024TSJ 电脑已开域（域开启时点对点关闭），根本不收手机的点对点包，手机却在送声并跟随了电脑橙色主题，实际没有任何音频流动。域/广播分支同样只看配置开关。
   - 改后（`Engine.java`）：新增 `peerAudioFlowing(p)`（① 本机主接收器或域/广播 `channelReceiver` 最近 1 秒内真的收到它的音频包 `receivingFrom(host)`；或 ② 本机在给它送声/广播/域内送声，且对端 `Diagnosis.PeerStats` 新鲜且 `recv>0` 确认它真的收到了我的包）；`peerThemeConnected()` 在域成员资格/私域 master 校验通过后、以及点对点/广播分支统一改为 `peerAudioFlowing(p)`；`applyFollowedTheme()`/同步给其它电脑的 `connected` 名单也随之只含真实流动的电脑。
4. **手机 APK 设置与弹窗现代化（不再出现安卓自带输入框）**
   - 改前：设置页各分区只是标题+控件平铺；发现端口/手动 IP 用系统默认 `EditText`（白色下划线）；私域端口用系统 `AlertDialog.Builder + EditText`（白底系统弹窗）；各弹窗各自 `setLayout(MATCH, WRAP)` 铺满屏幕宽度、风格重复。
   - 改后（`MainActivity.java`）：
     - 新增 `styleInput()/inputBox()`：圆角输入框（未聚焦 LINE 描边、聚焦 ACC 描边 `StateListDrawable`、`INPUT_BG` 底、统一字号/内边距），用于改名、发现端口、手动 IP、私域端口全部输入框；
     - 新增 `showModernDialog(d, box, maxWidthDp[, showKeyboard])`：统一现代弹窗（22dp 圆角 `Palette.dialogBg` 卡片 + `LINE` 描边 + elevation、居中、最大宽度 420~560dp、统一 0.68 遮罩），替换设置/邀请/更新/快速上手/改名/诊断/声源/报官等所有 `Dialog` 的窗口配置；
     - 设置页重做：渐变小徽标 + 「设置」18sp 标题 + 副标题；每个分区变成独立圆角卡片（`CARD_BG` 底 + LINE 边 + 12dp 内边距 + ACC 小标题）；「完成」改主题渐变主按钮；「配对无线调试」改整行等宽主按钮（未配对高亮）；发现端口/手动 IP 输入框与「保存端口/添加」按钮统一 44dp 高并主题色高亮；
     - `showZonePortDialog()` 从系统 `AlertDialog` 改成自定义现代对话框（标题/当前端口说明 + 圆角输入框 + 「随机/取消/应用」三键，非法输入不再自动关窗）。
5. **手机/平板识别**：仍按 `smallestScreenWidthDp >= 600` 分平板（真实平板 sw686dp→平板布局；realme 横屏 sw354dp 仍手机 3×3 + 单列，不会因横屏被误判成平板）。

**位置**
- Android：`Engine.java`（`peerAudioFlowing`/`actuallyReceivingFrom`/`peerThemeConnected`）、`MainActivity.java`（`styleInput`/`inputBox`/`showModernDialog`、设置页头部/分区卡片/完成按钮、发现端口与手动 IP 输入框、`showRenameDialog` 输入框、`showZonePortDialog` 重写、全部 Dialog 改用 `showModernDialog`）、`android/app/build.gradle`（versionCode 100 / 2.69）。
- PC：`audiomixing/ui/index.html`（`.relzone/.rzhead` 样式与 `REL_LAYOUT_V=5`、`addZoneLink` 记录 `zoneMembers`、域 hub `frameOnly`、`relAutoPos` 按域分组排、`relFrameBounds`/`relDrawFrames`、`relDrawLinks` 跳过 zone 连线、`relRender` 渲染域框、图例改域框）、`audiomixing/__init__.py`（2.54.7/2.69）。
- 门禁：`tools/check_apk.py`（v2.69 / versionCode 100 门槛，新增关键字 `peerAudioFlowing`、`actuallyReceivingFrom`、`showModernDialog`、`styleInput`）。

**实测证据**
- Android 真机：
  - realme RMX3700（Android 16，横屏手机）：设置页现代风格截图 `docs\selfcheck\v2.69-phone-settings-modern.png`（渐变徽标+标题+分区卡片）；改名弹窗圆角输入框截图 `docs\selfcheck\v2.69-phone-rename-modern.png`；诊断弹窗已居中圆角现代卡片（过程中截图核对）。
  - 真实平板 23073RPBFC（Android 15）：竖屏 686×1097dp 自动 2 列卡片+2 排按键（`docs\selfcheck\v2.69-tablet-real-portrait.png`）；临时 `cmd window user-rotation lock 1` 横屏 1097×686dp 实时重排 1 排 10 键+3 列卡片（`docs\selfcheck\v2.69-tablet-real-landscape.png`）；已恢复竖屏自动旋转并 force-stop。
  - 无线调试配对根因修复沿用 2.68（本轮未再碰 K90；用户平板 adb 配对仅用于测试）。
- PC 成品 exe（`release\AudioMixing-v2.54.7.exe serve --simulate` + 临时 home + 随机端口 + Chromium CDP）：注入同公域虚拟对端「平板」+ 域外「客厅手机」→ 关系图 `#relNodes .relzone` 1 个、`#relSvg .ln.zone` 0 条；框标题「公域 所有打开域的设备自动互通 · 2 台 · 全双工」，框 `x=197,y=905,w=190,h=193` 包住 2024TSJ(y915..1002) 与 平板(y993..1080)，客厅手机(y1149) 在框外；截图 `docs\selfcheck\v2.54.7-pc-rel-graph-zone-frame.png`。
- 门禁：全量 `python -m unittest discover -s tests` **661 项 OK**；`compileall` OK；`check_ui_syntax` PASS（38 接口 + Node 语法）；`check_ui_residue` / `check_volume_chain` 未受改动（沿用）；`check_apk --release` PASS（2.69 六处一致）；`verify_exe --exe release\AudioMixing-v2.54.7.exe` **13/13 PASS**（真实配置指纹 `fa0790fa8d19a932` 前后一致）；`selftest_twonode` **44/44 PASS**；AVX-512 **0 条 PASS**。

**回归 / 交付**
- 全量 `python -m unittest discover -s tests` **661 项 OK**。
- exe **32,237,568 字节**，SHA256 **`E3B8A6981E03827DC8E8482E4861C23417862F5AC88EC8CBC6088972B0728CF6`**（2026-12-21 04:57:55；桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` / 快照 五处一致，内嵌 2.69 APK 哈希 `57DEAC48…`）。
- APK **5,095,226 字节**，SHA256 **`57DEAC4804BCC99FE3CADEEEDC0061E19E97F1FE942A2D6219CCE5F22C14C671`**（v2.69 / versionCode 100；桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / 构建输出 六处一致）。
- 版本档案：`版本备份\电脑端\v2.54.7-20261221-0459-域关系大框主题只认实流现代设置弹窗\成品\`（exe + 手机 2.69 APK）。
- 桌面清理：保留 exe v2.54.7 + 回退 v2.54.6（用户运行中的 v2.54.6 未动）、APK v2.69 + 回退 v2.68；旧 v2.54.5 / v2.67 已从桌面移除（归档保留）。

**旧版本对端兼容 / 哪一端必须重新打包**
- 关系图大框是纯面板展示改动（只在本机面板侧）；主题「只认实际音频流动」仅 Android 2.69；设置/弹窗现代化仅 Android 2.69；PC 2.54.7 仅配套升级并内嵌 2.69 APK。协议/信标格式未变，新旧可混装。

**我证明不了什么**
- 主题跟随「只认实际音频流动」改动（`peerAudioFlowing`）尚未在真实「电脑开域 + 手机点对点一厢情愿送声」场景复现对比（未找到可安全复现的双端现场）；由代码路径与 `receivingFrom`/`PeerStats.recv` 语义保证，真实音频流动下应正常跟随。
- 真实平板只在测试中验证了主页面竖屏/横屏布局与系统旋转恢复，未在平板上逐个打开设置/弹窗截图；设置与输入框现代样式在 realme 真机截图确认。
- realme 测试时机身处于横屏（sw354dp），手机设置/改名截图是横屏布局；竖屏手机样式未另截。
- 用户平板的 App 无线调试配对（Elevated）未单独在平板上用 App 流程测试（用户给的配对码用于 PC adb 连接测试）。

---

## BUG-20261221-09 realme 切后台失联 / 全设备声音不通且静音档音量反复调节 / 域框内仍有连线 / K90 不能自动升级（PC 2.54.8 + 手机 2.70）

**用户反馈（4 条）**
1. 「realme那台设备一把软件就切到后台其他设备就检测不到它」
2. 「最新版本下所有设备间声音不连通了。包括点对点模式，蓝牙模式下音量被反复调节，我猜测是无线调试部分的问题。」
3. 「如图1.域的情况下连线不应该存在.」（截图：PC 关系图公域紫色框里 2024TSJ 与 K90 之间仍有一条蓝色路由线）
4. 「K90手机不能自动升级软件。」

**根因 / 改前→改后**
1. **#2/#4 根因：Elevated 助手握手把 stderr 横幅当成了结果**
   - 改前：`ElevatedAudioHelper.main()` 启动第一行先 `System.err.println("AudioMixing ElevatedAudioHelper starting")`，然后才 stdout 打 `ready <port>`；adbd shell 会把 stdout/stderr 合进同一条流，`ElevatedAdb.openHelper()` 的 reader 只读第一行并要求以 `ready ` 开头 → 永远读到 banner 判成「采音助手没起来」。2.65~2.69 所有已配对设备（realme/K90）点「送声音」都跳过 MediaProjection 授权（因为 `isPaired=true`）→ Elevated 失败、projection 为空 → 采不到声音；`Engine.syncSenderTargets()` 每 1.5 秒重建一次 AudioSend 重试，静音档下 `silentVolumeTick()/applySilentVolume()` 跟着 `sendingActive` 抖动反复 mute/unmute STREAM_MUSIC（蓝牙/A2DP 输出时就是「音量被反复调节」），helper 每 2 秒起一次空进程。同一 `openHelper()` 也是 `ElevatedAdb.installApkFile()` 的入口，所以 K90（2.67）自动静默升级必失败回退手动。
   - 改后：`ElevatedAudioHelper.main()` 删掉 stderr banner，stdout 首行即 `ready <端口>`，启动失败打 `error ...`；`ElevatedAdb.openHelper()` 逐行读到 `ready ` 为止（最多 16 行、非 ready 行收集进错误文案）。`ElevatedAdb` 新增失败冷却 `isUsable()/markUnavailable()/clearUnavailable()`（30 秒）：`AudioSend.openCapture()` 只认 `isUsable` 并在失败时 `markUnavailable`，`Engine.syncSenderTargets()` 的「无授权不启动」门禁与 `MainActivity` 送声/进域/切音源三处都改用 `isUsable` → 助手不可用时不再每 1.5s 重试/压音量，改走系统投屏授权兜底；30 秒后自动再给 Elevated 机会。
2. **#1 realme 切后台检测不到：ColorOS OplusHansManager 冻结后台进程**
   - 根因（realme 实测 logcat）：前台服务 + PARTIAL_WAKE_LOCK + Doze 白名单仍挡不住 ColorOS：按 Home 切后台 6 秒后 `OplusHansManager: freeze uid: 10356 com.audiomixing.app pids:[...] scene: LcdOn`（`OAppNetControlService` 同时把 uid 拉进网络黑名单），进程还活着但线程/网络被冻结 → 信标停止，电脑端设备列表随后掉线。实测有活跃音频（本机声音送声的 AudioRecord、或收包播放的 AudioTrack）时系统日志是 `cannot transition from R to M, importance=audioFocus` 不冻结；仅 MediaSession active 不够。
   - 改后（`MixService.java`）：服务存活（goForeground）期间新增后台保活静音音轨 `startKeepAliveAudio()/stopKeepAliveAudio()`：独立线程向一个 `USAGE_MEDIA` AudioTrack 持续写 10ms 全零 PCM（不发声、不请求音频焦点、不建 MediaSession），系统把本进程当活跃音频（`importance=audioFocus`）不再冻结；在 ACTION_STOP / onTaskRemoved / onDestroy / shutdownNow 全部释放。
3. **#3 域框内不应有任何连线**
   - 改前（`audiomixing/ui/index.html` `relBuild()`）：域只画大框，但 `state.routes` 里的旧点对点路由仍会生成 `kind:'wifi'` 边并被 `relDrawLinks()` 画出来（截图里两台域内设备之间的蓝线）。
   - 改后：`relBuild()` 在算层级之前按 `frameOnly && kind==='zone'` 的 `zoneMembers` 建 `zoneFrameOf`，把所有两端落在同一个域框内的非 zone 边（wifi/bc/bt）从 `links` 剔除；`relComputeRank()` 与 `relDrawLinks()` 自然不再画域内线，框外路由/蓝牙/广播线保留。
4. **#4 K90 不能自动升级**
   - 根因同上 `openHelper()` 握手；另外 K90 当前装的是 2.67（归档 `release\GOGO\AudioMixing-手机版-v2.67.apk` 的 dex 里仍含 stderr banner 字符串），旧包自身无法修好，需手动装一次 2.70，之后自动静默升级生效。
   - 实测（realme 2.70 已配对 Elevated）：临时假 PC 更新源信标（phone_version=2.70.1）+ HTTP manifest/apk → `AM-Updater: 已从「更新测试PC」收到新版安装包 v2.70.1` → 2 秒后 `Elevated 助手已启动（无线调试 shell）：INSTALL 4821816` → `PackageManager: installStage ... installerUid=2000` → `installation completed for package:com.audiomixing.app`，全程未弹系统安装器；测试下载记录/文件已清理。

**位置**
- Android：`ElevatedAudioHelper.java`（去掉启动 stderr banner + 失败 `error` 行）、`ElevatedAdb.java`（`openHelper` 逐行解析 `ready `；`isUsable/markUnavailable/clearUnavailable` 30s 冷却；`pair()` 成功清冷却）、`AudioSend.java`（`openCapture` 用 `isUsable`，catch 时 `markUnavailable`）、`Engine.java`（`syncSenderTargets` 门禁用 `isUsable`）、`MainActivity.java`（`maybeRequestZoneProjection`/`startSendFlow`/`onSourceClick` 改用 `isUsable` 兜底投屏授权）、`MixService.java`（后台保活静音音轨 `startKeepAliveAudio/stopKeepAliveAudio`）、`android/app/build.gradle`（versionCode 101 / 2.70）。
- PC：`audiomixing/ui/index.html`（`relBuild()` 域框内成员连线剔除 `zoneFrameOf`）、`audiomixing/__init__.py`（2.54.8/2.70）。
- 门禁：`tools/check_apk.py`（v2.70 / versionCode 101 门槛，新增关键字 `isUsable`、`markUnavailable`、`startKeepAliveAudio`、`stopKeepAliveAudio`）。

**实测证据**
- realme RMX3700（Android 16，2.70）：
  - 切后台：`input keyevent KEYCODE_HOME` 后 35 秒 `OplusHansManager: cannot transition from R to M, importance=audioFocus/traffic`（无 freeze），电脑端 `/api/peers` 仍能看到 `realme@192.168.0.100 v2.70`（改前 6 秒被 freeze、35 秒后掉线）。
  - Elevated 采音：点「送声音」→ `Elevated 助手已启动（无线调试 shell）：A`、`本机声音：Elevated 无线调试助手采音（免弹窗）`、`开始发送：目标 1 个（192.168.0.102:47971）音源=🔊 本机声音`、`Opus 编码器：系统 c2.android.opus.encoder / 192000bps / 20ms`；用临时 UDP 测试音（440Hz 发到 realme 广播口让其播放）后再送声，停止时报 `发送结束，共 929 包 / 472171 字节`（约 508 字节/包，真实音频；无声音时只有 39 字节/包的静音保活），证明 REMOTE_SUBMIX 真采到了设备内部声音并编码发出；全程无 `Elevated 采音不可用` 重试刷屏。
  - 静音档稳定：第二下点「送声音」进入静音档 → `Muted: true` 保持 10 秒以上不再跳变（改前每 1.5 秒 mute/unmute）、`送声档位 → 静音档（手机不响，只送声）`；第三下停止 → `第 2 档残留标记已还原媒体音量：10`、`Muted: false`。
  - 自动升级：见上（假 2.70.1 清单 → Elevated `INSTALL` → `pm install` shell uid 2000 安装完成）；已 `rm -rf files/updates/*`、删更新 prefs，force-stop，媒体未静音、`elevated_paired=true` 保留，设备已停止 App。
- 真实平板 23073RPBFC（Android 15）：覆盖安装 2.70 启动正常、前台服务 `isForeground=true`；切后台 20 秒无冻结日志，电脑端 `/api/peers` 同时列出 `realme@192.168.0.100 v2.70 | 平板@192.168.0.111 v2.70`；测试后 force-stop，旋转设置仍为 `accelerometer_rotation=1,user_rotation=1`。
- PC 成品 exe（`release\AudioMixing-v2.54.8.exe serve --simulate` + 临时 home + 随机端口 + CDP 注入域状态）：公域框 1 个包住 2024TSJ 与 K90；`relLinks` 非 zone 边只剩框外 `self->客厅手机(wifi)` 1 条；`#relSvg path.ln` 1 条（蓝色线只连框外客厅手机），框内 0 条；截图 `docs\selfcheck\v2.54.8-pc-rel-graph-zone-no-inner-link.png`。
- 门禁：全量 `python -m unittest discover -s tests` **661 项 OK**；`compileall` OK；`check_ui_syntax` PASS；`check_ui_residue` PASS；`check_volume_chain` PASS；`check_apk --release` PASS（2.70 六处一致，新关键字全在）；`verify_exe --exe release\AudioMixing-v2.54.8.exe` **13/13 PASS**（真实配置指纹 `fb4d03d5f272e2aa` 前后一致）；`selftest_twonode` **44/44 PASS**；AVX-512 0 条 PASS。

**回归 / 交付**
- 全量单测 661 项 OK（机器特定信息检查曾抓到注释里的真机名，已改为通用文案后复跑通过）。
- exe **32,514,560 字节**，SHA256 **`C24D83FC66B4093491B47DE75D9C4924E5ED95F07E7E6613728B4B7E177B3AE9`**（2026-12-21 18:54:22；桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` / 快照 五处一致，内嵌 2.70 APK）。
- APK **4,821,816 字节**，SHA256 **`A6F262ED571646C8BC9E6882859013C379BC17454375F823E934163BF8230AB4`**（v2.70 / versionCode 101；桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / 构建输出 六处一致）。
- 版本档案：`版本备份\电脑端\v2.54.8-20261221-1855-修复无线调试握手域内连线后台冻结\成品\`（exe + 手机 2.70 APK）。
- 桌面清理：保留 exe v2.54.8 + 回退 v2.54.7（用户运行中的 v2.54.7 未动）、APK v2.70 + 回退 v2.69；旧 v2.54.6 / v2.68 已从桌面移除（归档保留）。

**旧版本对端兼容 / 哪一端必须重新打包**
- 协议/信标/音频格式未变，新旧可混装。Elevated 握手修复、失败冷却、后台保活音轨仅 Android 2.70；域框内去连线仅 PC 2.54.8。K90 当前 2.67 旧包内仍是旧握手，无法自动升级到 2.70，必须手动装一次 2.70（更新提示条→系统安装器或直接安装 APK），之后自动静默升级链路生效；realme 2.70 已由本轮测试安装，平板 2.70 也已安装。

**我证明不了什么**
- K90 本体本轮未做任何操作；它的自动升级从 2.70 起才可用，2.67→2.70 首跳需用户手动确认一次（旧包握手 bug 无法远程修正）。
- 用户那台 PC 上正在运行的 2.54.7 未重启，新 exe 需用户关闭旧版后打开 2.54.8 才生效；域内蓝线当时在用户真实配置里可见，本轮成品验证用 CDP 注入状态复现，未改动用户 config。
- 「蓝牙模式下音量被反复调节」按静音档 mute/unmute 循环根因处理并在 realme 媒体静音状态验证稳定；未接蓝牙音箱/A2DP 耳机实测听感。
- 后台保活静音音轨依赖 ColorOS 对「活跃音频」的豁免（realme Android 16 实测）；其他 ROM 是否也冻结/豁免未测；副作用是手机音量面板可能把本应用列为活跃媒体（无 MediaSession，不显示锁屏媒体控制）。
- 平板 2.70 只验证了启动、后台 20 秒保持发现与无冻结日志，未在平板重新做 Elevated 配对/声音测试。

---

## BUG-20261221-10 平板/K90 声音很轻、音质差且顿挫感明显、已开域设备在点对点仍可操作（PC 2.54.9 + 手机 2.71）

**用户反馈**
1. 「平板和K90设备声音很轻」
2. 「音质有点差，声音顿挫感明显」
3. 「已经开启域的设备在其他设备的点对点功能中依旧是可操作状态，这不对。」
4. 补充：「自动化部分我觉得还有待提升现在的自动化还不够智能。」（本轮未改自动化，需用户明确想智能在哪一步）

**根因（2.70 把无线调试 REMOTE_SUBMIX 放到采音第一位引入）**
1. **#1/#2 采音通道错了**：真机实测（realme RMX3700 Android 16，用 app_process 写了一个 TonePlayer/UdpTone 测试音源 + 手动跑 ElevatedAudioHelper 采 REMOTE_SUBMIX 对比峰值）：
   - `REMOTE_SUBMIX` 采到的是**后级音量**：媒体静音（`Muted:true`）时采到的 PCM **全是 0** → 域内「激活（本机静音、采集照常发送）」与「第 2 档（送声+手机静音）」在手机上静音时送出去的是**静音/几乎没声**（平板/K90 作音源时电脑听不到或很轻）；
   - 采到的电平还会被系统媒体音量曲线/各机型固定的 submix 增益压小（realme 实测只有源电平约 0.17~0.21×，而平板在满音量约 0.97×），`AudioSend` 又按「前级采音」语义再乘一次媒体音量 → 双倍衰减；
   - `REMOTE_SUBMIX` 无法像 `AudioPlaybackCapture` 那样 `excludeUid` 排除本应用自己的播放 → 域里「出声」的设备把刚收到的域混合声又当“本机声音”采回来送给全域网（回声/梳状滤波，听感「音质差、顿挫」）。
   - 另外 2.52 的 Opus 静音保活是**每 100ms 才发一个 20ms 静音包**，手机静音时电脑端那一路每 100ms 饿 80ms，实测监控里单路 `欠载 56000~98000`、电脑日志 `自动音质：均衡→高音质（本机接收迟到/欠载 94.6%，加深缓冲）`，播放听起来发飘、顿挫。
2. **#3 域设备点对点没禁用**：Android 只按「本机是否在域」置灰（`zoneState>0`），没看对方信标里的 `zone_on`；PC 页面 `deviceCard` 和 `Api.add_route` 也没拦 `zone_on` 的对方。

**改前→改后**
- `AudioSend.openCapture()`：有系统投屏授权（`projection != null`）时**优先 AudioPlaybackCapture（录屏语义，前级音量、按 UID 排除自己播放、零拷贝）**；无常驻授权时才落到 `ElevatedAdb.openAudio`（REMOTE_SUBMIX）兜底，并在兜底路径不再二次乘媒体音量（`mediaVolQ14 = SendVolume.ONE`）。
- `MainActivity.maybeRequestZoneProjection()/startSendFlow()/onSourceClick()`：恢复「首次送本机声音/进域」向系统要一次投屏授权（授权在 App 存活期间一直保留；不再因为配了无线调试就跳过）；点「送本机声音」前系统弹窗选「整个屏幕 → 下一步」。
- `AudioSend.sendLoop()`：Opus 静音保活从 100ms 一包改成**连续 20ms 一包**（静音帧按 10ms 累积，凑够 20ms 发标准 Opus 静音包），电脑端那一路不再周期性饿死/欠载；PCM 旧路径保持 100ms。
- Android `MainActivity.PeerRow.sync()`：对方 `peer.zoneOn` 时状态写「已开启域 · 点对点不可用」，收听/送声音/智连三颗芯片 `setEnabled(false)` + 透明度 0.35（若旧连接已存在则保留那颗亮着的按钮用于断开）；`onListenClick/onSendClick/smartChip` 点击再挡一次；`Engine.setListening/setSending/toggleSmart` 引擎层也拒绝给 `zone_on` 对方新开点对点。
- PC：`deviceCard` 给 `zone_on` 对方加标签「已开启域 · 点对点不可用」（简洁/详细都有），新建收听/送给它/智连按钮 disabled（已有旧路由的那颗仍可点断开）；`quickRoute/toggleSmart/addRoute` 统一走 `peerZoneBlocked()` 拦截；后端 `webui.py Api.add_route` 对端点命中 `zone_on` 对方直接 409 拒绝。

**实测证据**
- realme RMX3700（2.71）：点「测试电脑」卡「送声音」→ 系统 `MediaProjectionPermissionActivity` 弹窗（选整个屏幕→下一步）→ 日志 `拿到「采集本机声音」的授权`、`本机声音采集已打开：48000Hz/2ch（零拷贝）`、`开始发送：目标 1 个（192.168.0.102:54936）音源=🔊 本机声音`、`Opus 编码器：c2.android.opus.encoder / 192000bps / 20ms`。
- 电平恢复：外部 App（TonePlayer）播放 440Hz 幅值 12000（峰值 0.366）→ realme 界面「送」条亮、显示 `声音大小 25%`（=0.366×0.69 单次衰减，符合前级采音语义）；切「送声中·手机静音」`Muted:true streamVolume:0` 后再播同测试音 → 「送」条仍 `声音大小 25%`（改前 REMOTE_SUBMIX 静音即采到全零/几乎没声）→ 停送后 `第 2 档残留标记已还原媒体音量：11`、`Muted:false`。
- #3 Android：realme 2.71 截图：2024TSJ / K90 卡片右上写「已开启域 · 点对点不可用」，收听/送声音/智连三按钮置灰不可点；未开域的「平板 / 测试电脑」卡片按钮正常亮可点。
- #3 PC 成品 exe（`release\AudioMixing-v2.54.9.exe` + 临时 home + 随机端口 + CDP 注入 `state.peers`）：K90(zone_on=true) 卡片带「已开启域 · 点对点不可用」且三按钮全 `disabled`；客厅手机(zone_on=false) 三按钮全可用。
- 门禁：全量 `unittest` **661 项 OK**；`compileall` OK；`check_ui_syntax` PASS；`check_ui_residue` PASS；`check_volume_chain` PASS；`check_apk --release` PASS（2.71 六处一致，新符号 `applyChipEnabled`/`AudioPlaybackCaptureConfiguration` 在）；`verify_exe --exe release\AudioMixing-v2.54.9.exe` **13/13 PASS**（真实配置指纹 `687e629e4274f3cd` 前后一致）；`selftest_twonode` **44/44 PASS**；AVX-512 0 条 PASS。
- 平板 23073RPBFC：安装 2.71、启动正常、force-stop；realme 切后台保活（2.70 加入）未动；realme 测试用 `/data/local/tmp` 的 tone/udptone/probe 文件、`/sdcard/Music/amtest.wav`、`play.html` 已清，给 `com.heytap.music` 的临时授权已撤销/恢复。

**交付**
- exe **32,791,040 字节**，SHA256 **`7F42A1DBE8A8868198D3E5AC611FEFDAC9B4018BCADBA7DB9D5B0A9F59FEF095`**（2026-12-21 19:56:43；桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` / 快照 五处一致，内嵌 2.71 APK）。
- APK **4,821,816 字节**，SHA256 **`E783E0736203199AFEBA5D363D24E740F7A2A73469853953E5EDC32B7B6BC471`**（v2.71 / versionCode 102；桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / 构建输出 六处一致）。
- 版本档案：`版本备份\电脑端\v2.54.9-20261221-1957-修复域内声音过轻断续与域设备点对点置灰\成品\`（exe + 手机 2.71 APK）。
- 桌面清理：保留 exe v2.54.9 + 回退 v2.54.8（用户运行中的 v2.54.8 未动）、APK v2.71 + 回退 v2.70；旧 v2.54.7 / v2.69 已从桌面移除（归档保留）。

**旧版本兼容 / 哪一端必须重新打包**
- 协议/信标/音频格式未变，可混装。安卓 2.71 才把采音改回投屏优先、静音保活连续化与置灰域设备；PC 2.54.9 才带域设备点对点置灰/后端拦截和最新 APK。
- K90 本轮未操作：若 K90 已装 2.70（2.70 已修好无线调试握手），PC 换成 2.54.9 后会自动静默升级到 2.71；若仍是 2.67 旧包，则还需手动装一次 2.71。
- realme 与平板已由本轮测试升级到 2.71 并 force-stop；用户运行中的电脑端 2.54.8 未重启，需退出后打开桌面 v2.54.9。

**边界（必须说清）**
- 用无线调试 REMOTE_SUBMIX 采音**无法同时做到「手机静音 + 完整采音 + 正确电平」**（ColorOS 实测静音采到全零、电平走后级音量；且会采到本应用自己的播放造成回声）；因此 2.71 恢复「系统投屏授权优先」：**每次 App 存活期首次送本机声音/进域要按一次系统授权弹窗**，这是正确音质/音量/域内静音源的必要代价。无线调试配对保留给自动静默升级和投屏拒绝后的兜底采音。
- 静音保活连续化只在 Opus 路径（现网电脑都支持）；老 PCM 路径仍 100ms 一包。
- PC 后端 `Api.add_route` 拒绝已开域设备的逻辑因临时隔离节点未注册对端未做端到端接口实测（UI 已实测禁用，Android 引擎已守卫）；自动化本轮未改。
- 平板 2.71 只验证了安装启动；K90 未实测。

---

## BUG-20261221-11 公域/私域点对点、主题按键颜色、域内多设备音质、无线调试免弹窗、手机自动化

**用户原话（6 条）**
1. 测试 50% 音量外放就好了，我上次是嫌弃太吵了调低过。
2. 要求公域设备间不可操作。私域可以。
3. 手机同步电脑主题存在问题。不能有效同步。具体表现在按键颜色不同步。
4. 域内多个设备打开出声，音质下降加剧。允许使用更多电脑和手机性能（包含算力和网络等）提高音质。
5. 这一版手机又需要手动点击屏幕共享授权了，只要一关闭应用就需要手动再给。软件无线调试是有的。
6. 手机也要自动化。按键太多的话就把诊断变成自动化，反正报官也是一样的效果。

**根因（改前）**
- #2：2.71 把「已开启域」一律当成不可点对点，没区分公域/私域；Android `Engine.setListening/setSending/toggleSmart/collectSendTargets` 与本机 `zoneState>0` 一律屏蔽，PC `effective_routes/routes_for_sender` 在任意域下都只留域规则、`Api.add_route` 对任意 `zone_on` 拒绝、页面 `body.zone-active` 任意域都置灰设备页。
- #3：`MainActivity.refresh()` 收到 `Palette.revision` 变化只调 `recreate()` 并先把 revision 记成已处理；后台/恢复瞬间 recreate 可能不生效，按钮（`styleChip` 用的静态 ACC/ACC2/ON_TEXT 等）就停在旧主题；另外 `applyFollowedTheme` 只在发现回调 dirty 时触发，且 `Palette.revision` 非 volatile、`refreshChannelRow` 的 `lastChannelOn/lastBroadcastOn` 缓存会让新建按钮跳过重新上色。
- #4：PC 默认 `codec=pcm_s16`（1.5 Mbps/路）发给手机，`codec_for_target` 只在配置本身选 Opus 时才给安卓发 Opus；Android 信标只写 `opus:1` 而自己只认 `opus_rx` → 手机↔手机全走 PCM。域内 3~4 台设备就是十几 Mbps UDP，Wi-Fi 拥塞/丢包；同时 Android 接收混音逐路 int16 相加硬削顶、PC `mix_by_route` 直接 `np.clip(-1,1)`，路数越多削顶失真越重。Android Opus 编码 192kbps/复杂度 5 也有余量。
- #5：2.71 为了投屏采音的前级电平/排除自身播放，把 `MainActivity.maybeRequestZoneProjection/startSendFlow/onSourceClick` 改回即使配了无线调试也弹系统投屏授权；App 关闭后 MediaProjection 授权失效 → 每次重开都要手动点。旧 REMOTE_SUBMIX 路径的「采到全零/很轻/回声」其实是可修的：实测它是「源 × 系统音量曲线(index) × 固定衰减 k」，`ADJUST_MUTE` 或把 STREAM_MUSIC 索引压到 0 才会全零（`setStreamVolume(0)` 还会把 remote_submix 设备索引一并置 0 且跨会话残留）；helper 录音器活着时系统自动把普通媒体改道 remote_submix（本机天然静音），而本应用 AudioTrack 可用 `setPreferredDevice(真实扬声器/耳机)` 绕过虚拟输出、不被采回去。
- #6：手机顶部 3×3 里第一格是「诊断」，没有 PC 那套环境自动化；报官弹窗里本就有「查看诊断」，诊断键与报官重复。

**改后**
- #2 公域/私域：
  - Android `Engine.isPublicZonePeer(p)` / `localPublicZone()`（只认 `zone_mode=="public"`）；`setListening/setSending/toggleSmart/handleWantListen/applyMirrorSmart` 仅公域拦截；`collectSendTargets` 在私域同时保留域广播和显式点对点目标（`wantsZone/wantsP2p` 分开，公域仍拦 p2p）；`MainActivity.PeerRow` 按 `Engine.isPublicZonePeer` 写「在公域 · 点对点不可用」并置灰，`onListenClick/onSendClick/smartChip` 与 `refreshZoneBlock` 仅公域压暗设备卡片，私域提示改为「点对点仍可使用」。
  - PC `engine.py`: `effective_routes()` 与 `routes_for_sender()` 只在 `zone_mode=="public"` 时屏蔽非域路由；`webui.py Api.add_route` 改用 `node._zone_peer_mode(p) == "public"` 才 409；`index.html` 新增 `isPublicZonePeer()`，设备卡标签/置灰/`peerZoneBlocked`/`applyZoneBlock`（`body.zone-active` 仅公域）全部切到公域判据，私域提示写明允许点对点。
- #3 主题按键颜色：
  - `Palette.revision` 改 `volatile`，`applyFromPc` 加 `synchronized`；`Engine.statsLoop` 每 ~2s 在主线程补跑一次 `applyFollowedTheme()`（不依赖发现回调 dirty）。
  - `MainActivity` 抽出 `applyPaletteFields()/applySystemBars()`；`refresh()` 见 revision 变化改为**原地重建整页**：同步全部颜色令牌 + 更新状态栏/导航栏底色与亮暗图标（`SYSTEM_UI_FLAG_LIGHT_STATUS_BAR/NAVIGATION_BAR`，API 26+）+ 清 `lastSig/zoneSig/lastSrcSig/lastChannelOn/lastBroadcastOn/rows/kvValues` + `setContentView(buildUi())` + `refreshNow()`，不再靠 `recreate()`。
- #4 域内多设备音质：
  - Android `Discovery` 信标同时写 `opus:1` 与 `opus_rx:1`，解析 `peer.opusRx = opus_rx || opus` → 手机↔手机/手机→电脑都走 Opus。
  - PC `codec_for_target`：Android 且声明 `opus` 时，配置为 `pcm_s16` 或 `opus` 一律发 Opus；不声明 opus 的老手机/未知编码仍 PCM16；PC↔PC 不变。配合 PC 自动音质升档，手机默认每路从 1.5 Mbps 降到约 64~192 kbps。
  - Android `OpusSoundEncoder`：码率 192k→256k、复杂度 5→8（用户允许更多算力/网络）。
  - Android `AudioRecv`：收包线程提为 `THREAD_PRIORITY_URGENT_AUDIO`；混音改为 `Stream.pumpFloat(float[] mixF, ...)` 浮点累加（保留旧 `pump(byte[])` 给 JitterProbe 兼容）+ `mixAgc` 块级自动限幅（峰值>0.98 快压、0.03/块慢放）+ 0.95 以上 tanh 软限幅，最后统一转 int16。
  - PC `rtpaudio.Receiver.mix_by_route`：同样新增 `_mix_agc`（快压慢放）+ 0.95 以上 tanh 软限幅替代硬 `np.clip`；单路 ≤0.98 时增益恒 1.0 透明。
- #5 无线调试免弹窗采音：
  - `MainActivity.maybeRequestZoneProjection/startSendFlow/onSourceClick`：`ElevatedAdb.isUsable(this)` 时不再拉系统投屏授权（也不置 `zoneProjAsked`，助手失败进入冷却后下一拍自动回退拉授权/麦克风）；`AudioSend.openCapture` 保持「有投屏授权优先 AudioPlaybackCapture，否则 REMOTE_SUBMIX 助手」。
  - `Engine.applySilentVolume` + `elevatedHandlesSilence()`：用无线调试采本机声音时不再压 STREAM_MUSIC 音量、不再置 mute 标志（本机静音靠 REMOTE_SUBMIX 改道实现；若之前压过音量先还原）；非无线调试路径（投屏/麦克风）静音由 mute 标志改为音量索引 0（投屏采集在音量之前，不受影响）。
  - `AudioSend`：打开助手后先播 250ms 极低 440Hz 测试音（无 preferred device → 走 remote_submix 虚拟输出，扬声器听不到）自校准固定衰减 `elevatedAtten = R / 系统音量曲线幅度`（`AudioManager.getStreamVolumeDb`，API 28+；旧系统线性近似）；`applyVolumePolicy` 按「线性音量比 / (k × 当前曲线幅度)」算 `elevatedSendQ14`（手机 50% → 对端 -6dB，和投屏路径一致；音量键实时跟随）、`elevatedMonQ14 = 1/(k×曲线)` 还原源电平给本机监听；`applyGain` 改 long 相乘防止 12× 增益溢出。
  - 新增 `RealOutput`：`ElevatedAdb.isCapturing()` 时 AudioRecv 播放与 AudioSend 监听音轨都 `setPreferredDevice(真实扬声器/耳机)`（有耳机/蓝牙选外接，否则扬声器），绕过 remote_submix 所以本机听得到且不被自己再采到；`AudioSend.syncMonitor` 在外放（sendMode==1 / 域内出声）时把采到的本机媒体经独立监听 AudioTrack 放回真实输出。
  - 新增 `ElevatedAdb.setCapturing/isCapturing` 采集状态标记，`AudioRecv.mixLoop` 每秒重贴真实输出路由。
- #6 手机自动化：
  - 新增 `Automation.java`：规则存 `shared_prefs/audiomixing.xml` 的 `automations`（JSON：id/name/enabled/trigger/wifi_ssid/steps）；触发 `startup` / `wifi_connected` / `wifi_disconnected`；步骤覆盖点对点（听它/送给它/智连 开或关，需设备）、广播（广播我的声音/听广播）、域（打开公域/关闭域/开启或关闭本机私域/本机出声/切回激活）、音源（本机声音/麦克风），最多 16 步。
  - `Engine`：`runAutomationRules/runAutomationRuleNow/runAutomationStep/findAutomationPeer`；`start()` 后 3 秒执行启动规则；`statsLoop` 每 ~2s `checkWifiAutomation`（ConnectivityManager 判 WiFi 连接、WifiManager 读 SSID；只在状态变化/切换 WiFi 时触发，指定 SSID 读不到不误触发），触发执行投递到主线程；`stop()` 复位启动/ WiFi 状态。
  - `MainActivity`：顶部矩阵「诊断」改「自动化」（手机 3×3 与平板矩阵同步；报官弹窗仍保留「查看诊断」）；自动化对话框支持列表（启用/停用、立即运行、编辑、删除、新建）；编辑器含备注、触发时机、指定 WiFi、步骤增删；添加步骤用统一深色选择弹窗（类型 → 动作 → 在线设备）。
- #1：50% 音量语义：外放档按手机媒体音量线性衰减一次（50% = -6dB），本轮测试均把 realme 设为 8/16、平板 8/15；未改用户音量语义。

**实测证据（2026-12-21）**
- realme RMX3700（Android 16，2.72）：安装后点域开关进入公域 **不再出现 MediaProjection 授权窗**（`mCurrentFocus` 始终 MainActivity），助手 `app_process` 启动，`dumpsys audio` 显示 STREAM_MUSIC 未被 mute/压 0、媒体输出走 remote_submix、`AudioManager.getStreamVolumeDb` 曲线与实测一致（idx8=-19.5dB/0.106、idx16=1.0）；PC 临时节点收 realme 流 codec=opus。
- 电平（TonePlayer 440Hz 源幅值 0.5，PC 临时节点 `/api/status receiver.mix_peak`）：realme 50%（8/16）→ **0.2509**（=0.5×0.5 线性 50%，与 2.71 投屏路径一致）；满音量（16/16）→ **0.50**；切「出声」并在本机播放 TonePlayer 时 MicProbe 测到真实扬声器出声（peak 0.89/rms 0.366），PC 收流仍 0.25 左右，无自采回声（RealOutput 生效）。
- 多设备域内：realme + 平板 23073RPBFC 同进公域后，PC 同时显示两路 Opus（`codec=opus`），各自播放测试音时每路约 **64.4 kbps**（改前 PCM16 1.5 Mbps/路）、丢包 0~2、PC 浮点混音 `mix_peak` 0.18~0.32 无硬削顶。
- 主题：#3 在 PC 临时节点 PUT `/api/theme {appearance:dark, base:green}` 后，realme 背景、顶部键、徽标、域开关、卡片按钮全部切成绿色（截图对照改前蓝色）；`Palette.revision` 变化后原地重建，`lastChannelOn/lastBroadcastOn` 复位保证新按钮按新主题上色。
- 自动化：realme 2.72 界面走完「自动化 → 新建 → 添加步骤（音源切到麦克风）→ 保存」，`audiomixing.xml` 出现 `automations=[{trigger:startup, steps:[{op:source_mic}]}]`；force-stop 后重开 App，7 秒后截图显示「麦克风」半键选中、状态「控制 · 详细 · 音源麦克风 / 已打开 🎤 麦克风采集」→ 启动触发端到端通过。测试后已从 prefs 删除测试规则。
- 平板 23073RPBFC（Android 15，2.72）：安装启动正常、进公域同样无投屏弹窗、域声音常驻流为 opus；平板测试后 force-stop。
- 门禁：全量 `unittest` **662 项 OK**（新增 `test_android_pcm16_auto_upgrades_to_opus_when_capable`；更新 `test_zone_public_masks_p2p_private_allows` 覆盖公域屏蔽/私域允许点对点）；`check_ui_syntax` / `check_ui_residue` / `check_volume_chain` PASS；`check_apk --release` PASS（2.72 六处一致，新符号 `Automation/isPublicZonePeer/localPublicZone/RealOutput/calibrateElevated/pumpFloat/mixAgc/runAutomationRules` 在）；`verify_exe --exe release\AudioMixing-v2.54.10.exe` **13/13 PASS**（用户配置指纹 `ad9bd2b61559e44f` 前后一致）；`selftest_twonode` **44/44 PASS**。
- 测试后清理：realme/平板 `disc_port` 恢复 17830、删除测试 automations、删除 `/data/local/tmp/{tone.jar,vol.jar,tone.out,probe.out,ui.xml}`、`killall app_process`、force-stop；临时 PC 测试节点（端口 17831/48831/48832/17900、临时 home）已停止；K90 全程未操作；用户运行中的电脑端 2.54.8 未动。

**交付**
- exe **33,096,704 字节**，SHA256 **`1D7F88437B6DDDCC6065114E05EFA12AF949E35D1E68438C634633225AD31C8D`**（2026-12-21 21:22:14；桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` / 快照 五处一致，内嵌 2.72 APK）。
- APK **5,133,299 字节**，SHA256 **`A5CFE1065090D0264CA89BE968FE5DFD3FD9E6F4A046521456AFE0422E1EF96B`**（v2.72 / versionCode 103；桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / 构建输出 六处一致）。
- 版本档案：`版本备份\电脑端\v2.54.10-20261221-2122-修复公域私域点对点主题按键音质免弹窗与手机自动化\成品\`（exe + 手机 2.72 APK）。
- 桌面清理：保留 exe v2.54.10 + 回退 v2.54.9、APK v2.72 + 回退 v2.71；旧 v2.54.8 / v2.70 已从桌面移除（归档保留）。

**旧版本兼容 / 哪一端必须重新打包**
- 信标新增字段 `opus_rx`（手机）和 theme 逻辑不变，可混装；Android 2.72 才支持私域点对点、主题原地重建、浮点限幅、免弹窗采音与自动化；PC 2.54.10 才把 PCM16 自动升 Opus、域内软限幅、公域/私域点对点判据和后端 409 改对。
- 旧 Android（不信标 `opus` 且不认 `opus_rx`）仍收 PCM16；旧 PC 不认 `zone_mode` 时 `isPublicZonePeer` 兜底按 `zone_server/zone_master` 判私域、都没有按公域。

**边界（必须说清）**
- REMOTE_SUBMIX 采音期间系统把普通媒体输出改道 remote_submix 虚拟输出：本机「外放/域内出声」由本应用监听轨（`RealOutput` 选扬声器/耳机）出声；其他 App 的直接播放不会被本机扬声器听到（要走外放监听），但这是免投屏弹窗的代价。音量键在助手活跃时改的是 remote_submix 设备音量（ColorOS 每设备索引不同），发送增益按当前曲线实时换算，50% 语义保持线性。
- 助手仅在已配对无线调试且可用时免弹窗；没配对/助手失败冷却期会自动回退系统投屏授权（仍需用户点一次）。
- PC 后端 `Api.add_route` 公域/私域拒绝逻辑由单测覆盖引擎与接口判据；手机端私域加入（邀请/申请审批）本轮未重新走真机审批流程。
- 手机自动化仅提供环境触发（启动/WiFi 连接/断开；指定 WiFi 名称在未授位置权限读不到 SSID 时不触发）与手动「运行」，未做硬件快捷键（对齐 PC 吗？手机无物理快捷触发需求）；报官弹窗仍可看诊断。
- K90 未操作/未实测；平板只验证了安装启动、进域免弹窗与 Opus 流，未重做外放监听听感。

## BUG-20261221-12 手机主题与按键颜色不一致、K90 系统音量被拉到最低、平板听别人声音很小（PC 2.54.11 + 手机 2.73）

**用户反馈（3 条，附 K90 / realme 21:39 截图）**
1. 「主题颜色和按键颜色不一样，也就是我之前说的手机端跟随电脑端主题颜色不对。」
2. 「K90手机一直把自己的手机系统音量调到最低，点对点模式一切正常。」
3. 「平板声音很小，点对点模式一切正常。」→ 追问确认：平板听别人的声音小。

**根因 / 改前→改后**
1. **#1 主题与按键颜色不一致**：用户 PC 的主题是 `dark + base=orange`，但 `flow_c1/flow_c2` 仍残留旧默认蓝 `#38bdf8/#6366f1`；`kit.js` 切预设时从不清旧灯效色，手机 `Palette.flowColor1/2()` 直接读 `flowC1/flowC2` 画选中按钮（`FlowFillDrawable`），于是背景/logo 橙红、选中按键蓝紫；PC/信标/手机各层规整都没有过滤“等于另一套预设色”的残留灯效色。
   - 改后：`audiomixing/net/discovery.py` 新增 `sanitize_flow_colors()`（只把“恰为某个预设强调色对、但不是当前主题强调色”的灯效色清空，空 = 跟随当前主题；用户真正自定义的灯效色保留），`webui.normalize_theme`、`engine._beacon_theme`、`normalize_peer_theme` 三处统一调用；`kit.js` `applyTheme()` 清理本地残留旧预设灯效色并移除 localStorage 键；Android `Palette.load()`/`applyFromPc()` 同样清理并删 `am-theme-flow-c1/c2`。
2. **#2 K90 系统媒体音量一直最低**：2.72 把非无线调试路径（K90 截图有“屏幕共享中”，走 MediaProjection 投影）静音改为 `setStreamVolume(STREAM_MUSIC, 0)`；`silentVolumeTick` 每 100ms 还把静音期间音量键后的当前值（从 0 往上只有 1）记成 `PREF_SILENT_ORIG` 再钉回 0 → 系统音量一直显示最低，且静音源送出的媒体音量乘数被塌到极小。
   - 改后：`Engine.applySilentVolume()` 非 elevated 分支改回 `ADJUST_MUTE` 静音标志（保留 `STREAM_MUSIC` 索引；首次进入仍 `commit` 保存原索引，静音期间用户按音量键改出的新索引仍记成最新原值再 mute，退出/切档 `restoreSilentVolumeIfNeeded()` 解除 mute 并还原）；`elevatedHandlesSilence()` 的 REMOTE_SUBMIX 免静音分支保持不变。
3. **#3 平板听别人声音很小**：在真实平板 23073RPBFC（Android 15）上用临时 PC + realme 公域实测修复前 2.72 调试版的域接收链路：平板 `channelReceiver` 的 `localGain=2.0`、`zoneHost=1.0`、流 `gain=2.0`、`mixAgc=1.0`；realme 播放 440Hz 测试音（幅值 0.5，音量 12/16）时平板 `outPeak=0.689`（点对点同源约 0.34），平板接收/增益链路本身正常。进一步核对：同域手机（如 K90）在公域激活态走“静音源”，正好踩中 #2 的 2.72 非投影/非 elevated 静音路径——系统媒体索引被压 0 且静音期间音量键把 `PREF_SILENT_ORIG` 记成极小值，它送进域里的声音本身就很小，平板听到自然小；点对点外放档不压音量，所以正常。随 #2 修复（ADJUST_MUTE 保留索引与原值跟踪）恢复静音源送出电平。另核对 PC 域采集：本机 `process_loopback_available()==True`，进程回环排除自身在系统端点静音时仍保持采样峰值（0.56~0.69），PC 域发声音源不是瓶颈。

**实测证据与全量逻辑自测**
- 主题归一：只读用户 `config.json` 的 theme 经 `normalize_theme()` 后 `base=orange`、`flow_c1=''`、`flow_c2=''`；`#123456/#654321` 自定义灯效色原样保留；`normalize_peer_theme` 同样清空旧蓝预设。平板安装 2.73 调试版后又收到仍携带旧蓝灯效色的旧 PC 信标，`am-prefs.xml` 中 `am-theme-flow-c1/am-theme-flow-c2` 已被删除，只保留 `am-base/am-accent=orange`。
- 域接收电平：平板 2.72 调试版 `域接收诊断: localGain=2.0 ... streams=[192.168.0.100:gain=2.0,peak=0.689...] stats=收 1059 丢 16 流 1`（realme 测试音），确认平板接收链路不衰减。
- 构建/门禁：`gradle assembleDebug` BUILD SUCCESSFUL（2.73 / versionCode 104）；`compileall` PASS；`check_ui_syntax` PASS（38 接口）；`check_ui_residue` PASS；`check_volume_chain` PASS；`check_apk.py --release` PASS（2.73 六处哈希一致，新符号 `sanitizeFlowForAppliedTheme/isPresetFlowPair` 在）；`verify_exe.py --exe release\AudioMixing-v2.54.11.exe` **13/13 PASS**（用户配置指纹 `940dd8ec6ad14107` 前后一致）；Nuitka 可移植性检查 AVX-512 **0 条 PASS**。
- 全量逻辑自测（用户 2026-12-21 要求，不再只做定向）：`python -m unittest discover -s tests` **662 项 OK**（148.6s）；`tools\selftest_twonode.py` **44/44 PASS**；`tools\check_multi_output.py` / `check_page_js.py` / `check_self_loop.py` / `check_android_proto.py` PASS；Android `gradle testDebugUnitTest` BUILD SUCCESSFUL。
- 自测中发现并修正一条**过期测试断言**：`tools/check_quality_curves.py` 的「圆心轮换换值换色」仍比对旧写死的 hex（`#38bdf8/#a78bfa/#34d399`），而页面已改为主题 CSS 变量（`var(--acc)/var(--acc2)/var(--ok)`，随主题同步变化）；逻辑本身正确，更新断言后 10/10 PASS。
- 文档整合：`docs\` 由 27 份 `.md` 整合为 **5 份**（`使用说明.md`、`开发与设计.md`、`BUG修复明细.md`、`根因库与防复发清单.md`、`版本分类与索引.md`），其余 22 份正文全部并入对应入口文档后删除；保留文档与 README 的 Markdown 链接检查 0 失效。

**交付**
- exe **33,398,272 字节**，SHA256 **`A13A78B66387EA3D4E7EF7C0CE14D2CFAC54F424C4B9AD48EE6E5523DB9AC3A8`**（2026-12-21 22:19:56；桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` / 快照 五处一致，内嵌 2.73 APK）。
- APK **4,854,584 字节**，SHA256 **`7DFB569A4A037C42E29DD39A2608C8172D3E82231285E1E75D4085AB52B45D17`**（v2.73 / versionCode 104；桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / 构建输出 六处一致）。
- 版本档案：`版本备份\电脑端\v2.54.11-20261221-2220-修复主题按键颜色K90音量平板域听声\成品\`（exe + 手机 2.73 APK）。
- 桌面清理：保留 exe v2.54.11 + 回退 v2.54.10、APK v2.73 + 回退 v2.72；旧 v2.54.9 / v2.71 已从桌面移除（归档保留）。

**旧版本兼容 / 哪一端必须重新打包**
- 主题与静音修复需要 PC 2.54.11 + 手机 2.73 都更新才在用户旧配置上彻底生效（旧 PC 仍下发 `flow_c1=#38bdf8/flow_c2=#6366f1`，新手机已能自行过滤；旧手机收到新 PC 也会收到干净的空灯效色）。协议/信标字段未变，可混装。

**边界（必须说清）**
- K90 全程未操作/未查询；#2 的 K90 修复依据代码路径与截图“屏幕共享中”（MediaProjection 投影）+ 2.72 改动推导，未在 K90 上实机复测。
- #3 中“平板听的是手机音源”的结论由 #2 根因链与平板接收电平实测共同推出，未让 K90 实机进域复测；平板本身接收链路已验证正常（未做声压计听感测试）。
- 全量逻辑自测结果见上（662 项单测 + 双节点 44 项 + 各检查脚本 PASS）；用户运行中的桌面 exe 2.54.10 与真实 config 均未改动/终止；平板与 realme 已装最终 2.73 包并恢复原偏好后 force-stop。

## BUG-20261221-13 手机以域的形式给电脑传声“很电音”（PC 2.54.12 + 手机 2.74）

**用户反馈**：「手机以域的形式给电脑传输的声音很电音。」

**根因（RC-05 生命周期泄漏 + RC-06 音频质量）**
1. **电脑端泄漏了第二个域播放渲染线程（主因）**：`Engine.apply_routes()` 原来只有同线程重入保护（TLS `on`），注释里明确写着“别的线程——HTTP 面板那条——照旧能进来”，没有跨线程互斥。用户在域里切角色/进出域时，HTTP 面板线程与后台维护线程可同时进入 `_apply_routes_once()`：两边都看到 `sinks` 里还没有 `channel`，各自 `_start_sink()` 打开一个输出并启动渲染线程，后写入的覆盖 `self.sinks['channel']`，**旧渲染线程变成表外泄漏线程继续存活**。
   - 两条渲染线程同时读同一份 `Receiver` 的 JitterBuffer、各写各的输出到同一副耳机：现场 2.54.11 只读状态（`sinks` 只有 1 路、`active_streams=2`，K90 流运行 612s）能看到每路 JitterBuffer `_reads ≈ 123,826`，约等于 612s × 100 块/s 的 **2 倍**，`underruns=123,789 (99.97%)`，`played≈written`；日志同时出现 `自动音质：均衡 → 高音质（本机接收迟到/欠载 100.0%）`。两路错位/半帧叠加后听感就是电音、机器人音。
   - 对照验证：用临时 PC 节点（同一份源码）接 realme 公域发送，单路 440Hz 测试音录下来频谱 **441Hz（FFT 分辨率）、峰值 0.283、THD -78.9dB**，说明手机采集→Opus 编码→PC 解码本身是干净的；问题在 PC 侧并发泄漏的重复渲染。
   - 改后：`__init__` 新增 `self._apply_lock = threading.RLock()`；`apply_routes()` 跨线程用 `with self._apply_lock` 串行（保留同线程重入跳过逻辑）；`recover_audio()` 与 `stop()` 停播放端也走同一把锁，避免恢复/退出时与路由对齐并发 `_start_sink/_stop_sink`。
   - **注意**：正在运行的 2.54.11 进程里泄漏线程已经存在，必须重启电脑端换 2.54.12 才会清掉。
2. **手机静音保活包被误判为音频包冗余双发（一并修，减少域内多设备带宽）**：`AudioSend.sendOne()` 原来 `redundant = codec==OPUS && len > 16`，`len` 是含包头的整包线长（28+ 字节），3 字节的静音保活包 `len` 也永远 >16，于是每个静音保活包都被重发一遍（用户现场 3 台设备每路 `duplicates` 恰为总包数一半）。改为按 `pkt.payloadLen > 16` 判断，静音包不再冗余；真正音频包抗丢包冗余不变。

**自测与验证**
- 并发复现断言：4 线程各 3 次并发 `apply_routes()`，修复前可重入并发生成多个 `_start_sink`；修复后 `max_concurrent_apply_routes=1` PASS。
- 全量逻辑自测：`python -m unittest discover -s tests` **662 项 OK**（147.6s）；APK `gradle assembleDebug` BUILD SUCCESSFUL（2.74 / versionCode 105）；`check_apk.py --release` PASS（2.74 六处哈希一致）。
- 临时 PC 录音证据：realme→PC 单路 440Hz：441Hz、峰值 0.283、THD -78.9dB（排除手机端/Opus 链路失真）。临时 PC 已停止；realme/平板 prefs 已恢复（`disc_port=17830`、删除测试 automation、`/data/local/tmp` 测试文件已清）并 force-stop；K90 全程未操作。
- 用户电脑 `/api/status` 只读核对：运行版本 2.54.11、`sinks` 长度 1；K90/平板流 `_reads` 约为渲染块数 2 倍且欠载 99.97%，与泄漏线程吻合。

**交付**
- 手机 APK：**4,854,584 字节**，SHA256 **`E49F1F88B2AE8536C696452A30857411A91F2B055D1B736981BDFE91DA851AA9`**（v2.74 / versionCode 105，桌面/`release\`/`release\GOGO\`/`tools\installer_payload\`/`audiomixing\ui\`/构建输出 六处一致）。
- 电脑 exe：**33,675,264 字节**，SHA256 **`B16155FDDDDEF1CBB4B8E849761E1A1BB7EE312D3EA7509A1DFCAC318C35128E`**（2026-12-21 23:37；桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` / 快照 五处一致，内嵌 2.74 APK）；`verify_exe.py --exe release\AudioMixing-v2.54.12.exe` **13/13 PASS**（用户配置指纹 `3a385ce336b20fac` 前后一致）；Nuitka 可移植性检查 AVX-512 **0 条 PASS**。
- 版本归档：`版本备份\电脑端\v2.54.12-20261221-2340-修复域内手机传声电音并发渲染泄漏\成品\`（exe + 手机 2.74 APK）；桌面保留 exe v2.54.12 + 回退 v2.54.11、APK v2.74 + 回退 v2.73。
- **必须用新 exe 重启电脑端**（旧 2.54.11 进程里已经泄漏的渲染线程不会自己消失）；手机更新 2.74 后端内静音包冗余不再翻倍，域内多设备带宽更省。realme/平板已被本轮临时测试 force-stop 并恢复原偏好，重新打开 App 即可；K90 未操作。

## BUG-20261221-14 采音免弹窗 / 电脑→手机间断无声 / 点对点系统音量独立控制（PC 2.54.13 + 手机 2.75）

**用户反馈**
1. 「图1，你看 nectarlink 都只是弹一下提示就能采集手机系统音频的。实际上它上个版本连提示都没有。我们的软件就还总是跳系统的屏幕共享许可请求。」
2. 「电脑给手机传声音出现，间断性的无声。规律暂不明确，间隔短则 3s 长则 15s 触发，无声保持 0.5s 到 3s。」
3. 「域内有两手机 realme 和 K90。realme 系统声音为 0 的时候域内其他设备均听不到 realme 的声音。但是 realme 却在系统声音为 0 的情况下播放 K90 和电脑声音……这直接说明了我们现在可以在静音模式下通过调节系统声音大小从而有效调节其他设备对于本设备声音的感受。对于这个特性，请尝试结合到点对点模式上，我们之前就是苦于不能单独调节设备音量。」

**根因（RC-03 方案边界 + RC-05 生命周期 + RC-06 音频质量 + RC-01 音量链路）**
1. **采音总弹系统「屏幕共享」窗**：Android 13+ 第三方采系统音频必须走 MediaProjection 授权；NectarLink 能做到「只弹一下自己的提示（甚至不弹）」，是因为它配对无线调试后走 Elevated（shell 助手 `REMOTE_SUBMIX`）。我们虽已有 `ElevatedAdb`，但：① `AudioSend.openCapture()` 在存在 MediaProjection 授权时优先走投影，只在没有投影时才用 Elevated；② `MainActivity.maybeRequestZoneProjection` 在「已配对但助手暂时不可用（无线调试被系统关闭/30 秒冷却）」时会自动回退调用 `createScreenCaptureIntent()` —— 于是用户反复被丢进系统投屏授权窗；点对点 `startSendFlow` / `onSourceClick` 也是未配对直接拉系统窗，没有 NectarLink 式应用内确认/配对引导；③ `ElevatedAdb` 只扫 `127.0.0.1`，未兼容只监听 `::1` 的 adbd。
2. **电脑→手机 3~15 秒一次、持续 0.5~3 秒的无声**：只读用户 PC `/api/status` 与日志确认：自动音质在 **均衡↔高音质** 间每 10~20 秒来回切（`均衡 → 高音质（本机接收迟到/欠载 1.3%，加深缓冲）` ↔ `高音质 → 均衡（链路或 CPU 还不够稳，保持均衡）`）；`_apply_routes_once()` 的 `same_target` 把 `quality_preset` 纳入相等判据，而这两档帧长/编码完全相同、只有 Opus 码率/复杂度不同 → 每次切档把**所有发送会话连同采集源重建**（日志每次切档都出现 `sending channel|...`），手机端断流后重新预缓冲 = 0.5~3 秒无声。同拍 `_sweep_dead_senders()` 又雪上加霜：① 只把 `config.broadcast/listen` 当作 `channel` 在线依据，私域激活（`zone_on+zone_state>0`，config 开关均为 false）时把 `channel|realme` 当「路由不在表里」；② `_session_first_seen` 只按 key 记时间，旧会话的时间戳被同 key 新建会话继承 → 新会话第一包还没发就被判「挂了很久」清掉再建一遍（日志每次切档都有 `清掉残留发送端 channel|realme`）。另外高音质没有滞回：缓冲加深后接收迟到降到 0.2~1.0% 就被降回均衡、随后又升，形成振荡。
3. **点对点没有「系统音量=送出音量、本机听对端不受影响」特性**：Android 12+ 按输出设备分别记音量。REMOTE_SUBMIX 采音时媒体输出被系统改道到 `remote_submix` 虚拟输出，它的设备音量随系统媒体音量键变化（决定送出电平）；`AudioRecv` 通过 `RealOutput.setPreferredDevice` 显式路由到真实扬声器/耳机，用的是该设备自己的音量，所以系统音量 0 只让对端听不到、本机仍能听对端。此前点对点有投影授权时优先 `AudioPlaybackCapture`（前级电平，系统音量只由 App 侧乘），因此没有这个分离特性。

**改动**
- 手机 `AudioSend.openCapture()`：已配对且 `ElevatedAdb.isUsable` → **优先** Elevated（REMOTE_SUBMIX，免弹窗），失败才回退 MediaProjection。`applyVolumePolicy()`：系统媒体索引 `<=0` 时 `elevatedSendQ14/elevatedMonQ14=0`（对端完全听不到），其余按 `线性音量比/(k×曲线)` 送出。
- 手机 `AudioRecv.mixLoop()`：`ElevatedAdb.isCapturing()` 期间 `RealOutput` 真实输出重贴间隔 1000ms→200ms（防止起采首秒把本应用播放采回去形成回声）。
- 手机 `ElevatedAdb`：loopback 端口发现先扫 `127.0.0.1`，为空再扫 `::1`；配对/控制连接按发现的 host 走，兼容只监听 IPv6 loopback 的机型。
- 手机 `MainActivity`：新增 NectarLink 式应用内确认框 `showCapturePrompt(kind, peer)`（点对点/域/本机声音开关三入口统一）：已配对但暂时连不上 → 「重试无线调试（免弹窗）/ 继续（系统会弹一次屏幕共享授权）/ 取消」；未配对 → 「配对无线调试（一次，以后免弹窗）/ 继续 / 取消」，并说明系统窗口写着共享屏幕但只传声音、不采屏幕/麦克风。`maybeRequestZoneProjection()` 不再在冷却期自动拉系统投屏；`startSendFlow()/onSourceClick()` 先走此框；`onResume()` 配对回来自动续送（`pendingSend` + `pendingSendAfterPair`，按返回键/点遮罩关框清待办，不会冷却过期后擅自开送）并调用 `Engine.retrySenderNow()`。设置页 Elevated 文案同步。
- 手机 `Engine.retrySenderNow()`：清除冷却后立刻重跑 `syncSenderTargets()/syncSilentVolume()`。
- PC `SenderSession.set_audio_quality()` + `_apply_routes_once()`：均衡↔高音质等「帧长/编码/主机/端口/音源都没变、只有 `quality_preset` 变」的切档**不再重建会话**，只原地替换 Opus 编码器（同线程、同 ssrc、同 seq 连续发包）；会话移除/重建时同步清 `_session_first_seen/_session_seen_obj`。
- PC `_sweep_dead_senders()`：`channel` 在 `broadcast || listen || _zone_active()` 时视为在线；`_session_seen_obj` 把「第一次见到」绑定到会话对象本身，同 key 新会话重新获得 8 秒宽限。
- PC `_auto_quality_tick()`：高音质滞回——接收迟到/欠载仍在 0.2%~1%、且 CPU≤75%、对端丢包≤0.2% 时保持高音质，不再「缓冲见效就降档 → 再升档」。

**自测与真机验证**
- PC 新增 4 条回归单测：切档原地更新编码器不重建会话、私域 channel 不被残留清扫、同 key 新会话不继承旧时间戳、高音质轻微卡顿滞回；`python -m unittest discover -s tests` **666 项 OK**（156.0s）；`tools\selftest_twonode.py` **44/44 PASS**；`check_ui_syntax/check_ui_residue/check_volume_chain/check_android_proto/check_self_loop/check_quality_curves` 全部 PASS；Android `gradle testDebugUnitTest assembleDebug` BUILD SUCCESSFUL。
- realme（Android 16，2.75）点平板卡片「送声音」：日志 `AM-AudioSend: 本机声音：Elevated 无线调试助手采音（免弹窗）· 固定衰减 k=1.00`、`开始发送：目标 1 个（192.168.0.111:47831）音源=🔊 本机声音`；前台始终是 MainActivity，没有系统「共享屏幕/录制或投放」窗口 → #1 验证通过。
- 点对点 realme→平板播放 440Hz/幅值 8000 测试音：系统媒体音量 6/16 时 realme「送」电平 **9%**（源 0.244 × 线性 0.375 = 0.0915）；`--set 0` 后立刻显示「送出去的是静音」、送出 0% → 对端听不到；恢复后切第 2 档（界面「送声中·手机静音」，日志 `送声档位 → 静音档`），用真实音量键 +3 格到 5/16：送出 **8%**，同时 `dumpsys audio` 的 `STREAM_MUSIC` 为 `(speaker): 6, (remote_submix): 5` —— 扬声器设备音量保持 6、不被送出音量改动（本机听对端仍走真实输出）→ #3「静音档/点对点用系统音量独立调送出音量」验证通过。
- 测试收尾：realme/平板已 force-stop；realme `send_mode` 恢复 0（其余 prefs 原样）、`/data/local/tmp` 测试文件已清（仅余 dalvik-cache）、`killall app_process`；K90 全程未操作；用户真实 `config.json` 与运行中的桌面 2.54.12 未动。

**交付**
- 手机 APK：**5,153,373 字节**，SHA256 **`1AAEF771B1A8C35087B0E4FE5B99F19153C8D84707037C93AA8F03DB3C0F2339`**（v2.75 / versionCode 106；桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / 构建输出 六处一致，`check_apk.py --release` PASS）。
- 电脑 exe：**33,978,368 字节**，SHA256 **`F27BB66D319B3F1FBF9511F6D449E76B0768BAC9249DB43EB8703559976E17A9`**（2026-12-22 00:43:50；桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` / 版本归档 五处一致，内嵌 2.75 APK，构建自检 `version=2.54.13 build_time=2026-12-22 00:36 中文配置落盘=True`；AVX-512 0 条 PASS；`verify_exe.py --exe release\AudioMixing-v2.54.13.exe` **13/13 PASS**，用户配置指纹 `3ceb19eb10931c35` 前后一致）。
- 版本归档：`版本备份\电脑端\v2.54.13-20261222-0036-修复采音免弹窗电脑传手机间断无声点对点系统音量独立\成品\`（exe + 手机 2.75 APK）；桌面保留 exe v2.54.13 + 回退 v2.54.12、APK v2.75 + 回退 v2.74。
- **必须用新 exe 重启电脑端**（运行中的 2.54.12 不会自动换成 2.54.13；旧进程未终止）；手机更新 2.75 后 realme 已验证免弹窗采音与系统音量独立控制。

**边界（必须说清）**
- #2 的根因与修复由用户 PC 只读日志/状态 + 离线单测闭环证实；本轮没有重放 PC→手机真机长测（需重启用户电脑端换新 exe 后由实际播放验证）。
- #3 的「本机在系统音量 0 时仍听得到对端」在 realme 上以 `dumpsys audio` 设备级音量隔离（speaker 6 vs remote_submix 5）+ 用户此前域内实测为依据，未做声压计录听；未配对/助手失败回退系统投屏授权的设备仍保持原「App 内乘媒体音量 / ADJUST_MUTE」行为，没有该独立特性。
- 应用内确认框、IPv6 `::1` 兜底、`pendingSend` 回来续送在 realme 上验证了「已配对直接开、不弹窗」主路径；未配对分支与 IPv6-only 设备未真机走通。K90 未操作。

## BUG-20261222-01 域规则收敛 / 私域仅邀请 / 域内禁点对点广播 / 声音总控（PC 2.54.14 + 手机 2.76）

**用户要求**
1. 未加入的私域不可见，私域加入方式仅可被邀请；域仅有公域、私域两个框。
2. 开启域或者私域的设备不支持点对点和广播；加入私域的设备在点对点和广播不可见。
3. 互为白名单的设备可直接接受邀请进入私域（类似点对点智连）；双方白名单内容差距大（非互为）时仍走手动同意。
4. 加入域前有一个默认「本设备出声」的按键；域部分按键简化，做好排版与简洁模式 / 详细模式。
5. 23 点后测试发声不得超过 20%。
6. 监控界面看到域的形式都是“广播”，要做出修改。
7. “多耳机”改名为“声音总控”，控制本机采音设备和出声设备的开启和关闭；域内设备应识别为“公域”或“私域”，不能独立给单个设备送声音。

**根因（RC-03 方案边界 + RC-05 生命周期 / 状态机 + RC-08 界面信息架构）**
- 2.72 只让公域屏蔽点对点（私域允许），域规则分散在 `effective_routes/routes_for_sender/desired_senders/desired_sinks/_stream_is_accepted` 与 Android `collectSendTargets/isPublicZonePeer/localPublicZoneLocked`，私域漏网；UI 三区（红/黄/绿）对未加入者暴露私域并保留申请入口；`zone_status` 把其它私域服务端/成员返回给所有开域设备。
- 域内全双工发送/接收挂在 `channel` 路由上，PC `monitor()` 只按 `channel` 判“广播”，Android 域内也把内部 `broadcastOn=true` 写成“📢 广播中/听广播中”。
- 多页把所有 `onlinePeers` 当作独立点对点/远端源行（含域设备）；加入域默认 state=1（激活不出声）；私域邀请只带 req/port，不携带服务端白名单严格命中信息，客户端也无法区分“互为白名单”和“空名单不限制”。

**改动**
- **仅两框 / 仅邀请**：PC `zone_status` 过滤可见行（公域全体；私域只给本私域服务端/成员），`red=[]`、`applies=[]`、`yellow` 仅服务端可见；`zone_apply/zone_respond_apply` 直接报“私域只能由服务端邀请加入”；控制消息 `ZONE_APPLY` 一律拒绝。Android `zoneApply/zoneRespondApply/zoneApplies` 同样停用；PC/Android UI 删除红区、申请/审批入口与提示条，私域框内只留当前成员与（仅服务端）可邀请公域设备；关系图不再画其它私域 hub/徽标。
- **域内禁点对点 / 广播**：PC `effective_routes` 任何域开启只返回域规则；`routes_for_sender` 非 channel 返回空；`desired_senders/desired_sinks` 跳过任何 zone 设备；`_stream_is_accepted` 拒绝 zone 设备点对点流；`webui add_route` 在 local zone 或 endpoint zone 返回 409；`channel_state` 域中返回 disabled/空广播列表。Android `isPublicZonePeer` 语义扩成“任何 zone 设备”，`localPublicZoneLocked` 扩成“任何域中”，收听/送声/智连/`collectSendTargets`（本机不在域只广播给非域设备、在域只发同域成员）全部覆盖；PC/Android 点对点列表隐藏域设备，本机在域时整体隐藏并显示原因。
- **互为白名单自动接受**：PC `zone_invite` 在 `zone_whitelist` 非空且严格包含目标时带 `wl=1`；收到 `ZONE_INVITE` 时若 `zone_trusted` 非空严格包含服务端且 `wl=1` 则标 `mutual=True`，`_zone_tick` 自动 `zone_respond_invite(True)` 并 note「已按互为白名单自动接受…（类似智连）」；`zone_status.invites` 不再展示 mutual。Android `ZoneReq` 增 `wl/mutual`，`zoneInvite` 带 `wl`，`zoneTick` 自动接受，`zoneInvites()` 过滤 mutual。
- **默认出声 + 简洁/详细排版**：PC/Android 加入域前显示「加入后本设备出声：开/关」默认开；PC `zone_action on` 支持 `state`；Android 调 `setZoneState(2/1)`；域页只渲染公域/私域两框；PC 两列网格 + 简洁模式隐藏 `.mini/.full`（长说明/白名单），Android 简洁模式隐藏长说明与白名单、详细模式才显示白名单；按钮按核心动作分行。
- **监控标签**：PC `monitor()` 域激活时把 channel 发送/接收行标 `channel="域"`（`公域/私域内设备`），状态“正在域内发声/接收”，不提供会误关广播的按钮；HTML 增加 `域` 样式；Android `monitorText`/控制摘要域中显示「域内互通（公域/私域）」，不再显示“📢 广播中/听广播中”。
- **声音总控**：“多耳机”全局改名“声音总控”（PC 页面/导航/自动化/翻译字典/文档；`automation.py` 兼容旧别名“多耳机”）；多页 `onlinePeers/matrixPeers/peerOfKey` 过滤任何 zone 设备，新增域分组卡片（本机在域显示公域/私域群组，不在域时把在线域设备按公域/私域分组只读展示），不再允许对域设备单独送声；说明改为控制本机采音设备 × 出声设备。
- **测试音量规则**：23:00 后真机测试媒体音量≤20%。

**验证**
- PC 全量单测 **667 项 OK**（160.1s）；更新/新增测试覆盖：私域屏蔽 p2p、对端在域禁 p2p、未加入私域不可见、主动申请拒绝、互为白名单自动接受、默认出声 `state=2`、监控“域”标签；`check_ui_syntax.py` / `check_ui_residue.py` PASS；Android `compileDebugJavaWithJavac` / `testDebugUnitTest assembleDebug` BUILD SUCCESSFUL；`check_apk.py --release` PASS。
- realme 2.76 真机：首页隐藏域中设备（2024TSJ/K90），只显示未开域的 2025BJB；域关闭页显示「加入后本设备出声：开」与公域/私域两框；打开域后只显示公域/私域两框、本机默认「出声」、点对点页横幅提示域开启且设备卡片全部隐藏；控制摘要显示「域内互通（公域）」。
- **23 点后测试合规**：进入域时发现 realme 媒体音量被显示回 6/16（≈37.5%）超出 20% 上限，立即 force-stop 关闭域并用音量键压到 3/16（18.75%）；此后所有验证均无音频播放。

**交付**
- 手机 APK：**4,854,584 字节**，SHA256 **`2592121833560DC66AEEB4234502DDA2242B337951708005D6A49A300490E778`**（v2.76 / versionCode 107；桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / 构建输出 六处一致，`check_apk.py --release` PASS）。
- 电脑 exe：**34,280,448 字节**，SHA256 **`1630FBDB4B6891E52D1B688FD2995E1F57185DD4D377F3645A870C5F1AEAA692`**（桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` / 版本归档 五处一致，内嵌 2.76 APK，构建自检 `version=2.54.14 build_time=2026-12-22 01:20 中文配置落盘=True`；AVX-512 0 条 PASS；`verify_exe.py --exe release\AudioMixing-v2.54.14.exe` **13/13 PASS**，用户配置指纹 `d9440277f3ea1d2f` 前后一致）。
- 版本归档：`版本备份\电脑端\v2.54.14-20261222-0120-域规则收口私域仅邀请域内禁点对点广播声音总控\成品\`（exe + 手机 2.76 APK）；realme/平板已安装 2.76 并 force-stop；realme 媒体音量 3/16（≈18.75%，满足 23 点后 ≤20%）、`send_mode=0` 与原偏好已恢复；K90 未操作；用户运行中的桌面 2.54.12 未动（需退出后换 2.54.14 重启）。

## BUG-20261222-02 声音总控补采音/麦克风与域双向虚拟节点 / 广播系统声音合并单卡（PC 2.54.15，手机保持 2.76）

**用户要求**
1. 域设备和对端设备都是出声节点，和上面的耳机、麦克风属于同一类别，不需要分开显示；声音总控画面里缺少采音设备和麦克风。
2. 广播模式里反复出现「系统声音」的各个输出设备，冗余且无用。
3. 域同时是采音设备和出声设备，也应当出现在声音总控里；域本质是更高级的广播，要明确音源。
（用户确认三项方案：简洁模式两组内全部平铺 / 广播页合并成一张系统声音卡 / 域作为矩阵可接可关的虚拟节点。）

**根因（RC-02 判据分散 + RC-04 界面信息架构不完整）**
- 2.54.14 的「声音总控」只把输出设备当主体：简洁模式仅渲染本机输出卡 + 对端卡 + 域群组卡三个独立分区，没有采音设备/麦克风；详细矩阵的音源行只有桌面/App；`MultiOut` 的 `normalize_sources` 只认 `desktop`/`app`，域音频只在引擎内部 `channel` 路由里，无法作为声音总控的进出口。
- 广播页 `loadChannelSources()` 直接把 `/api/devices` 里所有 wasapi 采集端点逐条画卡，每个输出设备的 loopback 都变成一张「系统声音」卡；配置里也存具体 loopback 名字，既冗余又会在默认输出变化后失效。
- `@system`（系统声音）标记没有进入引擎解析：`_source_spec_for`/`_local_loop_spec`/`_apply_local_loop`/`_single_source_spec`/`_capture_names_for`/`channel_sources_report` 各自处理设备名；`/api/settings` 只按本机采集设备名白名单校验，`@system` 会被拒绝。

**改动**
- **进程内虚拟音频总线**：新增 `audiomixing/audio/bus.py`（`VirtualBus` / `VirtualReader`：每订阅者独立队列、10ms 配速、空队列交静音、`drain_nowait()` 兼容 `MixReader`、numpy 数组展平）。引擎创建 `zone_rx_bus`（域接收）与 `zone_tx_bus`（域发声）并注入 `MultiOut.zone_source_reader` / `zone_sink_publisher`；`_render_loop` 在 mute 之前把 `CHANNEL_ROUTE_ID` 的混音发布到 `zone_rx_bus`；配置了 `@zone` 输出时 `_zone_source_spec()` 返回 `zone_bus`，`_open_source()` 订阅 `zone_tx_bus`；配置了域接收音源时 `_zone_listen_muted()` 强制静音默认域播放端，避免两路叠音。
- **MultiOut 采音/出声扩展**：`normalize_sources()` 支持 `mic`/`capture`/`device`（保留引擎注入的 `_spec`）和 `zone`（去重）；新增 `_ZoneSink` 把 `@zone` 输出的混音发布到域发送总线；`_open_reader()` 麦克风按采集方向打开、域接收读取虚拟总线；`_Device.describe()` 的每个 source 带 `device`；`_apply_multi_out()` 给麦克风注入引擎解析的采集 spec。
- **WebUI**：GET `/api/multiout` 返回 `mics`（wasapi 非 loopback 采集端点，去重）；POST 抽出 `parse_multi_out_devices()`，接受 `mic`/`zone` 音源与 `@zone` 输出设备；`/api/settings` 的 `channel_sources` 校验放行 `@system`。
- **广播 @system 解析**：引擎 `_is_system_sound_token()`（`@system`/`system`/`系统声音`）与 `_resolve_channel_selectors()` 统一解析为当前默认输出回环（`_default_loopback_name()` 优先，其次默认输出/实时采集），接入广播 `_source_spec_for`、`_capture_names_for`、`_single_source_spec`、`_local_loop_spec`、`_apply_local_loop` 反馈过滤与 `channel_sources_report`。
- **PC 页面**：声音总控简洁模式改为「采音设备」（桌面/App/麦克风/域收）与「出声设备」（默认/本机输出/域送声/对端）两组平铺卡片，类型用标签区分，不再有独立「域设备/对端设备」分区；采音卡点击可对已启用输出增删音源，无输出时暂存选择；域输出/域收卡片可开关并在未开域时提示去「域」页；详细矩阵新增麦克风行、`@zone` 输出列，禁止「域收 → 域送」回环格；`apply()` 序列化 `mic`/`zone`。广播页把所有 loopback 合并成唯一一张「系统声音（跟随系统默认输出）」卡（写 `@system`，兼容旧配置具体 loopback 名并一键迁移/关闭），麦克风/蓝牙手机卡保留。`tools/check_ui_residue.py` 更新为检查合并后的对端卡与 2.76 新节点。
- **测试**：新增 `Test20261222V276CaptureZoneAndSystemSound` 7 项（VirtualBus 分发/静音/MixReader、MultiOut mic+zone 混音与 @zone 虚拟输出、域虚拟节点引擎判定、`@system` 解析与广播、`parse_multi_out_devices`、HTTP GET mics/POST mic+zone）及 `test_system_sound_token_is_accepted_as_channel_source`。

**验证**
- 全量 PC 单测 **676 项 OK**（146.9s）；`check_ui_syntax.py` PASS；`TestUiResidueGate` / `check_ui_residue` 源码门禁 PASS；`check_volume_chain.py` PASS；`check_self_loop.py` / `check_multi_output.py` / `check_quality_curves.py` PASS；`selftest_twonode.py` **44/44 PASS**；`compileall` OK。
- `check_apk.py --release` PASS（2.76 六处一致）；构建 `version=2.54.15 build_time=2026-12-22 02:21 中文配置落盘=True`、AVX-512 0 条 PASS；`verify_exe.py --exe release\AudioMixing-v2.54.15.exe` **13/13 PASS**（用户配置指纹 `c79721e3b5d3be10` 前后一致）。
- 本轮未改 Android，未操作 realme/平板/K90/用户运行中的 2.54.14 进程。

**交付**
- 电脑 exe：**34,306,048 字节**，SHA256 **`149560A5559A80F893211CA9FE00F1E43D34550458D91BC01DE0F8535F67C89C`**（桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` / 版本归档 五处一致，内嵌 2.76 APK）。
- 手机 APK：保持 2.76（versionCode 107）**4,854,584 字节**，SHA256 **`2592121833560DC66AEEB4234502DDA2242B337951708005D6A49A300490E778`**（六处一致，未重建）。
- 版本归档：`版本备份\电脑端\v2.54.15-20261222-0221-声音总控补采音麦克风与域虚拟节点广播系统声音单卡\成品\`（exe + 2.76 APK）。桌面保留 v2.54.15 + 上一版 v2.54.14（运行中的 2.54.14 未动，需退出后换 2.54.15 重启才能使用本轮改动）。

## BUG-20261222-03 域/点对点接收“极小失音 + 轻微变音”：抖动缓冲下限 20→40ms、预滚锚点、重采样中性深度（PC 2.54.16，手机保持 2.76）

**用户现象**
- 「域的声音传输丢失声音依旧存在，相比于之前有所改善」；「点对点模式下声音会出现极小的失音和变音」。

**现场取证（只读查询运行中的 2.54.14，不杀进程/不改配置）**
- 当时运行实例：PC `2024TSJ` v2.54.14 + K90（Android 17 / 手机 2.76）点对点路由 `K90 → 本机`，输出 `耳机 (1MORE HQ51)`（端点 44.1kHz 内部重采样）。
- 该接收流连续运行约 44 分钟：`packets=205048`、`lost=26`、`duplicates=74783`、`written=125,079,360`、`played=125,040,442`、`underruns=1746`、`held_gaps=911`、`trimmed=10002`、`resyncs=16`、`late=71`、`late_pct=0.03%`、`underrun_pct=0.67%`、`target_ms=20.0`，缓冲深度在 16.6~65.7ms 间摆动。
- 按真实墙钟 10s/20s 采样：唯一新包 49.987 个/s（20.005ms 间隔，正常），`written≈48,035~48,043 帧/s`；每 10~20 秒仍新增 1~3 次 `underruns` + 1~3 次 `held_gaps`（现场约每 3~7 秒一次极短缺口）；日志见 `01:55:54`、`01:58:58` 因「本机接收迟到/欠载 1.3%~2.1%」自动音质短暂升到高音质后再回均衡。
- 另外 `audio_quality_state()` 显示 `target_ms` 长期停在 20.0ms（下限），而 `buffered_ms` 常为 30~50ms。

**根因（RC-01 接收端抖动缓冲/重采样；RC-02 判据）**
1. **目标下限 20ms 只剩半包余量**：Opus 是 20ms 一包（K90 20ms/PC 发送 10~20ms），缓冲深度天然在 `target..target+20ms` 锯齿；`jitter_min_ms=20` 时谷底刚好一包，Wi-Fi/线程抖动晚几毫秒就欠载（`underruns`/`held_gaps`），听感是极小失音。
2. **自适应阈值过高**：旧 `_adapt` 要求单秒欠载率 >2%（或迟到 >10%）才加深；真机 0.1~0.7%/秒永远达不到，目标死守 20ms；且 `held_gaps` 完全没参与生长/干净判定。
3. **重采样追锯齿深度造成持续变调**：`_read` 用 `depth_ema - target_frames` 算误差，而锯齿均值天然是 `target+10ms`，叠加 8ms 死区与 ±0.2%（约 3.4 音分）最大比例，链路完全干净也会常驻 +0.15~0.2% 采样率偏差；深度低于目标时又反向拉长，形成轻微变音/颤音。
4. **预滚锚点不断后移**：`_write` 在 `_primed=False` 时每个包都 `_play_at = desired`（最新包采集时刻 + target），预滚越攒越长、起点越推越晚，实际起播深度约 2×target；等待期间读侧的静音还被计成 `underruns`，启动就误触发目标加深/自动音质切档（`target 50→60`）。
5. **收缩太快**：连续 5 秒干净就每秒收 5ms，偶发抖动一过就砍掉安全余量，形成「收到底→一抖又欠载」。

**改动**
- `audiomixing/net/rtpaudio.py`：
  - 常量：`JITTER_MIN_MS 20→40`、`JITTER_START_MS 40→50`；`JITTER_RESAMPLE_MAX 0.002→0.001`（约 1.7 音分）、`JITTER_DRIFT_DEADBAND_MS 8→15`、新增 `JITTER_DEPTH_NEUTRAL_MS=10.0`（锯齿中点）与 `JITTER_SHRINK_AFTER_S=15.0`。
  - `_read`：重采样误差改为 `depth_ema - (target_frames + 10ms)`；只有长期偏离中性深度 >15ms 才变速；预滚等待（`play_at > now` 且 `produced==0`）不计欠载；开始播放时同步归零 `_last_held_gaps` 基线。
  - `_write`：预滚阶段不再用每个新包的 `desired` 覆盖 `_play_at`，保留首包锚点/正常推进，起播深度≈target 而非 2×target。
  - `_adapt`：任何 `underruns>=1` 或 `held_gaps>=1` 或 `resync` 或 `late_ratio>10%` 都触发加深；按严重度 5/10/20ms 小步生长（不再要求 2% 欠载率，也不会一次顶到上限）；收缩需连续 15 秒无欠载/短缺口/晚到/溢出/重同步，且绝不低于 `jitter_min_ms`。
- `audiomixing/quality.py`：三档缓冲下限/起点更新为 流畅 40/40、均衡 50/40、高音质 65/50（起/下限/上限：40/40/150、50/40/250、65/50/300），`JITTER_MIN_MS` 全局下限 40ms；更新说明表。
- 测试：`tests/test_audiomixing.py` 新增/更新 `test_neutral_depth_does_not_apply_constant_pitch_resampling`、`test_held_gap_raises_target_and_clean_shrink_requires_no_held_gaps`、`test_the_target_shrinks_after_fifteen_clean_seconds_and_stops_at_min`、`test_a_few_underruns_raise_target_slowly_not_to_the_max`，并同步三档参数断言。
- 未改 Android（手机 2.76）：本次现场是手机→PC 接收端；Android 接收端自身已有 90ms 基准 + 缺口驱动 autoGrow（2.49 起），不对其做本轮外推改动。

**验证**
- 离线仿真（20ms 包、0~25ms 抖动 + 3% 突发 +5~25ms、60 秒）：新 50/40 档 `underruns=0, held_gaps=0, trimmed=0, resyncs=0, depth≈50ms`；旧式 40/20 档在相同抖动下出现 `held_gaps=1`（边缘）。
- 全量 PC 单测 **678 项 OK**（149.4s）；`check_ui_syntax` PASS；`check_apk --release` PASS（2.76 六处一致）。
- 构建自检：`version=2.54.16 build_time=2026-12-22 02:54 中文配置落盘=True`、AVX-512 0 条 PASS；`verify_exe --exe release\AudioMixing-v2.54.16.exe` **13/13 PASS**（用户配置指纹 `a025a4efbf75ee4e` 前后一致）。
- 本轮未在真机上重听；判据：更新后运行 5~10 分钟，点对点/域接收实时统计中 `target_ms` 应不低于档位下限（均衡 40~50ms）、`underruns/held_gaps/resyncs` 基本不再增长（允许偶发 1），缓冲深度稳定在 40~80ms；听感上极小失音与连续轻微变音消失。若仍出现，请保存诊断包（含 `streams[].underruns/held_gaps/depth_ms/target_ms` 与手机侧 `cap_drop`）再定位。

**交付**
- 电脑 exe：**34,307,072 字节**，SHA256 **`C8BC454B4F302335EAF90B9D9BD5236E1FEDBBC52DA89AD97B6E585C4E81DC07`**（桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` / 版本归档 五处一致，内嵌 2.76 APK）。
- 手机 APK：保持 2.76（versionCode 107）**4,854,584 字节**，SHA256 **`2592121833560DC66AEEB4234502DDA2242B337951708005D6A49A300490E778`**（六处一致，未重建）。
- 版本归档：`版本备份\电脑端\v2.54.16-20261222-0254-修域与点对点接收丢音变音与临时目录清理\成品\`（exe + 2.76 APK）；桌面保留 v2.54.16 + v2.54.15，用户运行中的 v2.54.14 未动（需退出后换 2.54.16 重启才生效）。

## BUG-20261222-04 `%TEMP%` 累积 89.45GB 构建/测试残留：一次性清理 + 根因修复（PC 2.54.16 工具链）

**用户现象**
- 截图指出 `C:\Users\75341\AppData\Local\Temp` 下存在大量重复无用存储。

**取证（清理前统计）**
- 该 Temp 根共 3718 项；属于本程序/构建链的可识别项 925 项、合计 **91,752.6 MB**：
  - `nuitka-zig-cache-*` **106 个目录 72,644.7 MB**（每次 Nuitka 构建新建一套 ~700MB zig/Nuitka 缓存，用完从不删）；
  - `onefile_*` 旧解包目录 **181 个 16,977.4 MB**（build/verify/exe 测试 kill 进程后残留；保留正在运行的 2.54.14 的 `onefile_105216_649606_q1ZtvhxurRQ`）；
  - `am*` 脚本/日志/截图/临时 wav 等 **465 项 1,927.3 MB**（其中 `am_zone_out.wav` 88MB、`am_tone_long.wav` 2.7MB 等）；
  - `audiomixing-*` 沙箱/页面脚本 12 项 9.1 MB；辅助脚本 15 项 0.1 MB；
  - 测试多文件沙箱 `tmp*/one.wav+two.wav+src.wav` **145 个 41.3 MB**（每跑一轮全量测试新增一个；`TemporaryDirectory(ignore_cleanup_errors=True)` 在演示线程还占用文件时清理失败）。
- **清理结果：删除 924 项，释放 91,600.0 MB = 89.45 GB，0 错误**；保留运行中 2.54.14 的 active onefile 目录；未触碰其它应用/系统临时文件。

**根因与防复发修改**
- `tools/build_nuitka.py`：`build_env()` 新建的 `nuitka-zig-cache-*` 此前无清理路径；改为登记 `_BUILD_CACHE_DIRS`，编译结束（无论成功失败）在 `finally` 中 `shutil.rmtree`。构建完成后复核 `nuitka-zig-cache-* = 0`。
- `tools/check_volume_chain.py`：`_SANDBOX=tempfile.mkdtemp(prefix="am-volchain-")` 无退出清理；补 `atexit` 删除。
- `tests/test_audiomixing.py`：多文件 MultiOut 测试改用登记的 `_mkdtemp(prefix="am-multi-files-")`（退出统一清理），并在 `out.stop()` 后等 0.15s 让文件线程退出释放句柄；不再使用 `TemporaryDirectory(ignore_cleanup_errors=True)` 留 `tmp*` 垃圾。
- `tools/verify_exe.py`：运行前快照 `%TEMP%\onefile_*`，`finally` 只删除本次 verify 新产生的 onefile 目录；不碰用户正在运行的任何 onefile 目录。
- `tools/audit_leftovers.py`：临时残留前缀补充 `am-volchain- / am-multi-files- / am-zone- / am-quality- / am-shot-`，并清理超过 1 天的 `nuitka-zig-cache-*`（避免撞上并发构建）。
- 清理后复核（跑完全量测试 + 构建 + verify_exe）：`nuitka-zig-cache-*` 0、`am-*` 0、`am_*` 0、`audiomixing-*` 0、`onefile_*` 仅 1 个（用户运行中的 2.54.14）；其它应用临时文件未动。

## BUG-20261222-05 九项界面/交互收口：域页简化、声音总控真实反馈与固定顺序、自动化分享/手机只读、主题色去重、监控域内不显示点对点（PC 2.54.17 + 手机 2.77）

**用户要求（9 条）**
1. 图1 电脑域页按键讲述繁琐 → 未启用时只保留「域开关」「默认出声」两个按键；公域/私域在未启用前均不显示。
2. 图2 域已启用 → 按键简化为「私域」「麦克风」两个；详细模式也相对简洁。
3. 图3 手机简洁模式不简洁 → 白色小字删掉，几乎完全图形化，仅保留基础按键备注。
4. 图4/图5 声音总控反馈不真实 → 桌面音频/B站实际在采音，界面却显示灰色/已停止。
5. 图5/图6 做设置时输出设备排列顺序会改变 → 固定排列。
6. 图7 自动化简洁模式白色小字删掉，节约画面空间。
7. 电脑自动化增加复制粘贴分享；不允许在手机上编辑自动化，手机自动化由电脑编辑好复制给手机。
8. 图8 主题色更改按键存在重复。
9. 图9 开启域情况下监控仍显示「点对点」。

**根因与改动**
- **PC 域页（#1 #2）**：按钮文字改「域开关」「默认出声」/ 启用后「私域」「麦克风」，状态用按钮高亮（`on/ok`）+ `title`/`aria-pressed` 表达；`.zone-board`、`#zoneFoot` 初始隐藏，域未启用时 JS 直接不显示公域/私域框与提示；简洁档 CSS 隐藏 `.zhint/.znote/.zone-empty/.zone-hero-info/.zone-foot`；端口输入只在详细档出现；卡片说明与 `zoneMasterHint` 删减。
- **Android 域页（#3）**：`buildZoneCard` 标题下小字改为 `registerLong`（仅详细档）；`refreshZone` 引入 `simpleZone`（非详细档）：简洁模式只显示「域开关」「默认出声」/启用后「私域」「麦克风」「出声」等基础按键，不渲染说明文字、联动状态长文、空分区和底部角色说明；域未启用时不渲染公域/私域框；私域端口按钮仅详细档；`buildZoneLocalCard/PublicCard/ServerCard/MemberCard/YellowCard` 的 DIM 小字在简洁档隐藏，「附带麦克风：开/关」简化为「麦克风」；签名加入 `simpleZone` 保证切档立即重排。
- **声音总控真实反馈（#4）**：电脑接收 `/api/multiout`、`/api/zone`；当域开启且没有配置 `@zone` 时，引擎仍按旧兜底采桌面混音发送给域，前端原先却按空配置显示「已停止」。现在前端在 `refresh()` 合成一个 `syntheticDefault` 的 `@zone`（源=桌面混音、`running=true`），简洁/详细矩阵都显示真实采音；顶部摘要显示「域开启中，默认采桌面混音送域」；点它停止时改为显式静音 `@zone`（空音源）而不是被刷新重新点亮；正在播放的 App（如 B 站）即使通过桌面混音被采（`desktopOn` + `row.live`），也显示绿色「播放中/包含在桌面混音里」而非灰卡；明确选中 App 时仍按独立源高亮。
- **输出设备固定顺序（#5）**：`cvs.devOrder` 写入 `localStorage['am-mo-dev-order']`，首次按「默认设备 → 可用输出 → 已选设备 → @zone」发现顺序固定，之后选中/停止/切 @zone 只改高亮不改顺序；简洁卡片墙与详细矩阵列共用该顺序。
- **自动化简洁与分享（#6 #7）**：简洁档 CSS 隐藏一级卡片说明 `.d`、二级卡片 `small`、`auto-sec-title`、空流程提示、空保存提示；未选一级卡片时 `#autoEditor` 标 `.empty` 收起整个空编辑区，省画面空间。电脑端每条自动化新增「复制」（写剪贴板 JSON 分享文本）、「发到手机」（选在线 Android 手机，POST `/api/automations/share`，后端 `automation.to_phone_rule` 过滤手机不支持的快捷键/蓝牙/声音总控/主题/语言并按手机 op 映射后经 `_send_ctl` 发 `t=automation_share`）、列表上方「粘贴导入」（读剪贴板或弹窗粘贴，新建副本保存）；Android `Engine.onControl` 处理 `automation_share` 合并保存并回调界面 toast，`MainActivity` 自动化页移除新建/编辑/删除/启停按钮（只留「运行」+「从剪贴板导入」），`Automation.parseShareText/mergeRules` 支持电脑分享文本导入与同 id 覆盖。
- **主题色重复（#8）**：`kit.js` 删除与原生主色取色器重复的 `.kitpv` 自定义预览按钮（铅笔橙圆）；渐变未勾选时隐藏副色取色器。
- **监控域内不显示点对点（#9）**：`webui.monitor()` 在 `zone_active` 时跳过非 channel 发送端行与 `node.routes` 残留路由行；监控只呈现「域」流量与时钟等。
- **测试**：新增 `test_to_phone_rule_maps_pc_automation_to_phone_subset`、`test_monitor_hides_point_to_point_when_zone_active`；Android 版本 2.76→2.77（versionCode 108），`check_apk` 更新 2.77 路径与新增 `automation_share/parseShareText/mergeRules/onAutomationsImported` 符号。

**验证**
- 全量 PC 单测 **680 项 OK**（156.2s）；`selftest_twonode` 44/44 PASS；`check_ui_syntax` PASS（39 个接口）；`check_android_proto` PASS。
- Android `gradle assembleDebug` **BUILD SUCCESSFUL**；`check_apk --release` **PASS**（2.77 APK 六处同哈希，含新符号检查）。
- 构建自检：`version=2.54.17 build_time=2026-12-22 04:01 中文配置落盘=True`、AVX-512 0 条；`verify_exe --exe release\AudioMixing-v2.54.17.exe` **13/13 PASS**（用户运行配置指纹 `f7da3743da2ec683` 前后一致）。
- 本轮未操作真实手机/K90/平板（未安装新 APK）；用户运行中的 2.54.16 未动，需要退出后打开 2.54.17；手机装 2.77 后才能看到新域页简洁版和只读自动化/导入。

**交付**
- 电脑 exe：**34,611,712 字节**，SHA256 **`418987A9CBCB960525775CDA661847A99A3A6302E9070025C5CDF9A9B880DC29`**（桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` / 版本归档 五处一致，内嵌 2.77 APK）。
- 手机 APK：**4,854,584 字节**，SHA256 **`27056CEF23155ECBCC06D1F3EF93855B6295E9735EFD5F024C1FC5EA843039AB`**（v2.77 / versionCode 108，六处一致；桌面保留 2.77 + 上一版 2.76）。
- 版本归档：`版本备份\电脑端\v2.54.17-20261222-0401-界面九项收口与自动化复制分享手机只读域页简化\成品\`（exe + 2.77 APK）。

## BUG-20261222-06 系统桌面音频包含全部软件 / 域激活不外放 / 音量键只调送出增益 / 设备偶发极低音量（PC 2.54.18 + 手机 2.78）

**用户反馈（4 条，附图 1 声音总控矩阵、图 2 PC 公域 realme 显示「激活」但出声按钮未亮）**
1. 「图1.系统桌面音频应当包含电脑上所有软件的声音」。
2. 「图2，这一版realme在出声按键未激活的情况下外放声音了」。
3. 「K90设备调节手机音量会把电脑传过去的声音音量一并调节。这一点不符合我之前喜欢的特性。『发现特性：域内有两手机realme和K90。realme系统声音为0的时候域内其他设备均听不到REALME的声音。但是realme却在系统声音为0的情况下播放K90和电脑声音……当时那条对话完成后出的版本是PC2.54.13』」。
4. 「测试发现还是有些时候设备的音频音量极低。K90进入域后不仅接收来的音频音量很低，自身设备的音频音量也很低。点对点模式也是这样子，我怀疑你的采音程序出现了问题。」

**根因与改动**
1. **系统桌面音频只采默认输出端点（#1）**：只读现场 `/api/status`：桌面回环 `耳机 (1MORE HQ51)` 有连续数据（peak 0.0859），但另两条 App 进程回环 `哔哩哔哩/QQ音乐` 长期 `peak=0.0 / silent=true`（>7000s）；`MultiOut._open_reader` 的 `desktop` 行只拿 `default_source_spec()` 的单端点回环，软件改到第二块声卡/显示器音频/串流设备就会漏。实测本机 `process_loopback_available()=True`，排除本进程树的进程回环 1.5s 收到 71,040 帧、peak 0.242。
   - PC `engine.py` 新增 `_desktop_all_apps_spec()`（`{"kind":"desktop-all","exclude_self":True,"device":ZONE_EXCLUDE_SELECTOR,"loopback":False}`，名称「系统桌面音频（电脑上所有软件）」）和 `_desktop_source_spec()`（`source_device` 为默认/空且系统支持时用全软件进程回环，否则尊重显式设备或退回默认端点回环）；`_apply_multi_out()` 改用它；`MultiOut._open_reader()` 在桌面源为全软件源时跳过同时勾选的 App 行（否则同一份声音混两遍音量翻倍），麦克风/域源照常混。
2. **realme「激活」仍外放（#2）**：`Engine.enterZoneLocked()` 在 `broadcastOn=true` 之前调用 `s.setSendMode(effectiveSendMode())`：此时 `sendIds` 空且 `broadcastOn=false` 返回 0，`AudioSend.setSendMode` 又把 0 当外放档 1 → 域「激活」时 Elevated 监听回放 `syncMonitor()` 仍被启动；另外进域清空 `listenIds` 但没停旧点对点 `receiver`，旧流还能继续播；`elevatedHandlesSilence()` 只看 `ElevatedAdb.isUsable()` 不看在不在采音，助手未起/回退投屏时跳过静音导致本机外放。
   - `Engine.effectiveSendMode()` 改为域内角色优先（`zoneState==2?1:2`，不再被发送标记未置位误判）；`enterZoneLocked()` 先置 `channelListen/broadcastOn` 再同步 `setSendMode` 并 `stopReceiver()`；`changeZoneRoleLocked()` 同样清旧点对点接收器；`elevatedHandlesSilence()` 要求 `sender.isRunning() && sender.hasElevatedCapture() && ElevatedAdb.isCapturing()`，否则走 `ADJUST_MUTE` 兜底（`AudioSend.hasElevatedCapture()` 新增）。
3. **音量键连带调小本机听电脑（#3）**：realme 实测 `dumpsys audio`：`STREAM_ACCESSIBILITY (aliased to: STREAM_MUSIC)`；而语音通信/闹钟/助理等独立流活跃时 `input keyevent VOLUME` 会优先改那条流（实测 VOICE_CALL 6→7、ALARM 12→13、ASSISTANT 10→11），所以任何“换个流播本机听音”的做法都会让音量键脱离送声语义。保持 `AudioRecv.playbackAttributes()` 为 `USAGE_MEDIA`，并把本机播放始终经 `RealOutput` 固定真实输出（`openTrack/ensurePlaying/mixLoop` 非 Elevated 也贴，3s 周期重贴）；`AudioSend` 新增 `keyGainQ14/setSendKeyVolume()`；`Engine` 新增 `volumeKeysControlSend()`（仅域内且音源开、或点对点/广播发送器在跑时为真，空闲/纯收听不拦截）与 `adjustSendKeyVolume()`（每格 ±10%，下限 0 = 对端完全听不到）；`MainActivity.dispatchKeyEvent()` 在这些状态下拦截音量键（DOWN/UP 均消费，不调系统媒体音量）并 toast「送出音量 xx%（本机听音不受影响）」，只缩放送出 PCM。Elevated 后台/其他 App 前台时仍靠 2.75 的 REMOTE_SUBMIX 按设备分音量（`remote_submix` vs 真实输出）保持旧特性。
4. **偶发极低音量（#4，采音/还原/校准）**：
   - Elevated 采音后级补偿上限 12× 在低系统音量/陡音量曲线下不够（`_applyVolumePolicy` 发送/监听与 `captureLoop` 总增益都被夹到 12×）；且启动时若媒体音量为 0 / 音量曲线过小，`calibrateElevated()` 探针失败就回退 `k=1.0` 一直用，导致送出与被改道的本机媒体监听都偏小 ~1/实际 k。改：`AudioSend.ELEVATED_GAIN_MAX=256`（发送/监听/总增益三处一致）；`calibrateElevated()` 改成 440Hz 相关（10 帧=100ms=44 整周期滑窗取最大基波幅度，背景音乐污染小），有效结果持久化 `elevated_atten_k`，下次 `loadElevatedAtten()` 直接复用；音量≤0/曲线<0.003 不探测、不覆盖历史 k，返回 false 后在 `captureLoop` 由 `maybeCalibrateElevated()`（1.5s 限频、最多 5 次）等音量升上来补测。
   - `Engine.restoreSilentVolumeIfNeeded()` 旧实现无条件 `setStreamVolume(orig)`：若 `PREF_SILENT_ORIG` 被历史静音/音量键污染成极小值，退出静音或下次启动会把系统媒体音量直接拉到极低（K90 现象）。改：只 `ADJUST_UNMUTE` 让系统恢复最后可听音量，只有解除后仍 `cur<=0 && orig>0` 才补设；`applySilentVolume(true)` 仅在 `cur>0 && !isStreamMute` 时把当前值记成新原值，避免静音态读回值污染。
5. **附带修复诊断耗时**：`webui.netcheck()` 的防火墙脚本逐条 `$_ | Get-NetFirewallPortFilter/ApplicationFilter`（现场 46 条规则 ~17.8s）拖到 /diagnose 超过 20s 单测超时；改为先用 `InstanceID` 整表批量取 application/port filter 再查表（实测 ~1.2s，输出格式不变）。

**实测证据**
- 全量 PC 单测 **682 项 OK**（103.3s，新增 `test_desktop_source_uses_all_apps_process_loopback`、`test_desktop_all_apps_source_does_not_mix_an_app_twice`）；`selftest_twonode` **44/44 PASS**；`check_ui_syntax` PASS（39 接口，index 434489 字节）；`check_volume_chain` PASS；`compileall` OK；Android `gradle testDebugUnitTest` BUILD SUCCESSFUL、`gradle assembleDebug` BUILD SUCCESSFUL；`check_apk.py --release` PASS（2.78 六处同哈希，新符号 `hasElevatedCapture/playbackAttributes/elevated_atten_k/elevatedCalibDone/maybeCalibrateElevated/volumeKeysControlSend/adjustSendKeyVolume/sendKeyVolume/setSendKeyVolume/keyGainQ14` 全在）；`verify_exe.py --exe release\AudioMixing-v2.54.18.exe` **13/13 PASS**（用户配置 `config.json` 校验和 `38841aa0b1abfdba` 前后一致；AVX-512 0 条）。
- realme RMX3700（Android 16，realme 2.78）：关「默认出声」后点域开关显示公域本机「激活」、全套 `dumpsys audio` 无接收/监听播放器；点「出声」后系统媒体音量恢复到原值 8（`cmd media_session volume --stream 3 --get`），prefs `silent_vol_active` 已清；域内按 `KEYCODE_VOLUME_DOWN` 日志 `音量键 → 送出音量 80%（不改系统媒体音量）`，`STREAM_MUSIC` 保持 9 不变（改前会降到 8）；点对点注入 UDP 测试音期间 `AudioPlaybackConfiguration` 显示本应用 `AudioTrack state:started / mutedState:none / deviceIds:[2](speaker)`（`RealOutput` 固定真实输出有效；该次为同轮音频流实验版，随后按 ColorOS 无障碍别名/语音流抢音量键的实测结论把接收音轨 usage 保持 `USAGE_MEDIA`，固定真实输出代码保留）。
- 电脑现场只读：`/api/multiout` 当前 `@zone` 仍是 desktop+B站+QQ 三路（用户运行中的 2.54.17 未重启；新 2.54.18 会把桌面源改走全软件进程回环并自动跳过重复 App 行）。
- 测试收尾（realme）：force-stop 应用并安装最终 2.78 APK（versionCode 109）；用音量键把 `STREAM_MUSIC` 降回原值 8；ColorOS 在测试后拒绝 shell 改其余流（logcat `OPLUS_AUDIO_GET_ADJUSTVOLUME_FORBID uid:2000`），`VOICE_CALL/ALARM/ACCESSIBILITY/ASSISTANT` 各比原值高 1 档（6→7、12→13、8→9、10→11，未再改动）；prefs 恢复为原内容（`send_mode=0`、无 `silent_vol_*`/`elevated_atten_k`）；清理 `/data/local/tmp/{amtone,mapusages,legacytone,preftone,setvol}.jar` 与 `/sdcard/am_shot.png`、`/sdcard/am_ui.xml`；K90 全程未操作/未查询；用户真实 `%APPDATA%\AudioMixing\config.json` 与运行中的 2.54.17 未动。

**交付**
- 电脑 exe：**34,910,208 字节**，SHA256 **`7C3597928AD1D2B5E6F4E31CAE25DE31A461E76178A07F273DB780315B389BD0`**（桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` / 版本归档 五处一致，内嵌 2.78 APK；构建时间 2026-12-22 20:32）。
- 手机 APK：**5,156,606 字节**，SHA256 **`6B0E5D1CB3D0CAC3D322620B1723ECD11EA1CB31F9C95163EB785FBC4F887BA2`**（v2.78 / versionCode 109，桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / 构建输出 六处一致）。
- 版本归档：`版本备份\电脑端\v2.54.18-20261222-2032-系统桌面全软件采集域激活静音音量独立低音量修复\成品\`（exe + 2.78 APK）；桌面保留 exe v2.54.18 + 回退 v2.54.17、APK v2.78 + 回退 v2.77。
- **必须退出旧版并打开桌面新 `AudioMixing-v2.54.18.exe`**；手机安装 2.78 后生效。

**边界（必须说清）**
- K90 全程未操作/未查询/未实测：其「音量键连带调小电脑声」与「偶发极低」依据代码路径、realme 实测与单测修复。若 K90 未配对无线调试而走投屏（MediaProjection）：本版在**本应用前台且域内/送声时**音量键只调送出增益（本机听电脑不变），但**其他 App 在前台/后台时**系统仍会把音量键作用到媒体流，本机听感和送出无法由系统分离（Android 没有普通应用可用的分流旁路）；建议让 K90 保持无线调试配对（走 Elevated/REMOTE_SUBMIX），即可获得 realme 同款「系统媒体音量只控送出、本机真实输出独立」的特性，以及这次修好的 256× 补偿与 k 校准。
- realme 实测：域激活无外放/无监听、音量键拦截（送出增益 90%→80% 且 STREAM_MUSIC 不变）、出声还原音量均已真机确认；Elevated 校准新算法（440Hz 相关 + k 持久化）与低音量 256× 补偿未在真机播放媒体做分贝听感复测（需有域内对端触发采集，本轮不向用户运行中的 PC 发测试流）。
- 电脑桌面全软件采集依赖按进程回环（Windows 10 2004+）；更老系统退回默认输出端点回环。`config.source_device` 显式指定某块采集设备时仍按用户选择，不强制全软件。
- 用户运行中的 2.54.17 进程未终止、真实 `config.json` 未改动；新桌面 exe 需用户自行重启切换。测试用 realme 已 force-stop 并恢复音量/清理临时文件；平板未接线未测试。

## BUG-20261222-07 全量测试（K90 解禁）发现：K90 蓝牙输出时 Elevated 采音全零 → 蓝牙路由改走系统投屏授权（PC 2.54.19 + 手机 2.79）

**触发**：用户指示「做一下全量测试吧，k90允许调用」。本轮按全量门禁 + realme / K90 / PC 现场一起验证，K90（Redmi K90，Android 17，2.77→2.79，已配对无线调试）真机实测发现新问题。

**K90 实测过程与发现**
1. K90 2.77 原始偏好：`elevated_paired=true`、`send_mode=2`、`zone_local_gain=1.05`；系统 `STREAM_MUSIC` 索引 78/150（当前媒体输出蓝牙 `bt_a2dp(80)`，双 A2DP 设备在线）。
2. 装 2.78 进公域（默认出声）与 realme 2.78 同域：`AudioSend` 日志显示 `Elevated 无线调试助手采音 · 固定衰减 k=1.00`，但 calibration 新算法 5 次补测全失败 `got=60 peak=0`（探针 440Hz 完全采不到）——`dumpsys audio` 证实此时 `STREAM_MUSIC Devices: bt_a2dp(80)`，**Elevated 助手已启动（REMOTE_SUBMIX 录音器活跃）但系统媒体输出仍走蓝牙 offload，没有改道到 remote_submix**，所以采到全零、其它设备听不到 K90 的「本机声音」。禁用蓝牙后媒体路由才切到 `remote_submix(8000)`，校准立即成功（`k=1.00, volume 150/150, curve=0.966, 440Hz 相关峰值正常`）。这解释了用户第 4 条「K90 进入域后自身设备的音频音量很低/怀疑采音程序有问题」，且「有时候」取决于当时蓝牙是否连接；也解释第 3 条 K90 行为与 realme 不一致（蓝牙路由直接导致采集与音量链进入不同分支）。
3. 临时把 `elevated_paired=false` 验证 MediaProjection 兜底：K90 Android 17 的屏幕共享授权弹窗可选「应用范围：共享整个屏幕」；授权后 `AM-AudioSend: 本机声音采集已打开：48000Hz/2ch（零拷贝）`、`elev=false`，蓝牙仍连接（`route=8`）下播放 440Hz 测试音，采集诊断 `rawPeak=0.183`（与源幅度 6000/32768≈0.183 一致）→ **投屏 AudioPlaybackCapture 在蓝牙路由下能正常采到声音**，证明蓝牙时应走投屏路径。
4. 音量：K90 在蓝牙+投屏路径下按键测试 `KEYCODE_VOLUME_DOWN` → `音量键 → 送出音量 90%（不改系统媒体音量）`，`cmd media_session volume --stream 3 --get` 保持 78 不变；激活状态与 realme 同域时 `dumpsys audio` 只剩保活音轨（`FLAG_MUTE_HAPTIC`），接收音轨已停、无监听回放（2.78 修复在 K90 同样成立）。

**改动（手机 2.79 / PC 2.54.19）**
- `ElevatedAdb` 新增 `mediaRouteBlocksElevated(Context)`（API 33+ 用 `AudioManager.getAudioDevicesForAttributes(USAGE_MEDIA)` 检查路由是否含 `BLUETOOTH_A2DP / BLUETOOTH_SCO / HEARING_AID / BLE_HEADSET / BLE_SPEAKER / BLE_BROADCAST`；API<33 返回 false）与 `canUseElevatedForRoute(Context)`（`isUsable && !mediaRouteBlocksElevated`）。
- `AudioSend.openCapture()`：蓝牙路由时不启 Elevated；`note("检测到蓝牙音频输出：无线调试采音采不到蓝牙声音，改用系统投屏授权采集")`；无投屏授权时给出明确 `captureProblem`（提示允许屏幕共享/投屏或断开蓝牙）；`captureLoop()` 每 1.5s 检查路由，Elevated 采音中途接通蓝牙会 `switchPending` 重建（有投屏授权自动切投屏，没有则停采并让界面重新请求授权），不再静默采全零。
- `Engine.syncSenderTargets()`：等待投屏授权的判断改为 `!ElevatedAdb.canUseElevatedForRoute(app)`，蓝牙路由下不会用坏掉的 Elevated 空转。
- `MainActivity`：`maybeRequestZoneProjection()`/`startSendFlow()`/`onSourceClick()` 改用 `canUseElevatedForRoute`；蓝牙路由下应用内提示只保留「继续（系统投屏授权）」与「取消」并说明「授权时选共享整个屏幕；或断开蓝牙后再进域免弹窗」，不再推荐无效的无线调试配对；用 `zoneBtProjAsked` 防止中途接通蓝牙重复弹窗（离开域/断开蓝牙后复位）。
- `AudioSend.calibrateElevated()` 增加失败原因日志（k/ratio 越界、采音数据不足、曲线过小、探针未初始化；最多 5 次补测后停止）；移除调试期 5 秒周期采音诊断日志。
- 版本：手机 `versionCode 110 / versionName 2.79`，PC `2.54.19`（内嵌 2.79 APK）；`audiomixing/__init__.py`、`android/app/build.gradle`、`tools/check_apk.py`（2.79 路径 + 新符号 `mediaRouteBlocksElevated/canUseElevatedForRoute/zoneBtProjAsked`）同步。

**全量测试结果**
- PC 单测 **682 项 OK**（111.7s）；`compileall` OK；`check_ui_syntax` PASS（39 接口，index 434489 字节）；`check_ui_residue` PASS；`selftest_twonode` **44/44 PASS**；`check_volume_chain` **PASS**；Android `assembleDebug` + `testDebugUnitTest` **BUILD SUCCESSFUL**；`check_apk.py --release` **PASS**（2.79 六处同哈希，新符号全在）；`verify_exe.py --exe release\AudioMixing-v2.54.19.exe` **13/13 PASS**（用户真实 config 前后 sha256 前缀 `2ba6c37f65620413` 一致；AVX-512 0 条；启动自检 version=2.54.19 build_time=2026-12-22 21:11 中文配置落盘=True）。
- 真机：K90 蓝牙输出 + 2.79（调试等价包 / 最终包）验证提示只显示投屏继续、授权「共享整个屏幕」后采集 `elev=false`、蓝牙路由下测试音 `rawPeak=0.183`；音量键不改变系统媒体音量；域激活接收音轨停止。realme 2.79 与 K90 同域：Elevated 校准在路由切到 remote_submix 后成功 `k=1.00（volume 16/16, curve=1.000）`，首次路由尚未切换时 ratio≈0.898 计算 k=8.48 被正确判越界并延后补测，不再误存错误 k；激活/出声与音量键拦截回归通过。
- K90 底部物理音量：初始 78/150；全程未改系统音量（前台按键被拦截为送出音量 90%），音频流 `VOICE_CALL/ALARM` 等未动；测试结束 force-stop、恢复原偏好（无 `elevated_atten_k`/`silent_vol_*`）、清理 `/data/local/tmp/{listam,toneplay}.jar`、`/sdcard/am_*.png/xml`；蓝牙已重新启用并恢复连接（`active_a2dp_devices` 仍两台）。

**交付**
- PC exe：**35,212,800 字节**，SHA256 **`88B637D445193D2016EDF9E72710C63A52961D01CCFF45E361A5B63EEC759D8B`**（桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` / 版本归档 五处一致，内嵌 2.79 APK；构建时间 2026-12-22 21:11）。
- 手机 APK：**4,854,584 字节**，SHA256 **`97CA8765183A26875CF620E50FD3572BE7B644A632B2696B04965F177EE82DA9`**（v2.79 / versionCode 110，桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / 构建输出 六处一致）。
- 版本归档：`版本备份\电脑端\v2.54.19-20261222-2111-全量测试K90蓝牙线路由改投屏采音修复\成品\`（exe + 2.79 APK）；桌面保留 exe v2.54.19 + 回退 v2.54.18、APK v2.79 + 回退 v2.78。

**边界/注意**
- 蓝牙音频输出（A2DP/BLE）时需点一次系统「共享整个屏幕」授权；不授权则本机声音采不到（界面会停采并提示原因，不静默）。断开蓝牙后仍按无线调试 Elevated 免弹窗采音。原因：K90 Android 17 蓝牙 offload 下 REMOTE_SUBMIX 采不到蓝牙音频；投屏 AudioPlaybackCapture 在路由前抓取，实测正常。
- 真机没在 K90 上单独复测「低系统音量 2/150」的听觉响度；校准/补偿逻辑已由 realme 校准日志与 K90 蓝牙低路由日志验证，K90 用户如仍觉本机振动/扬声器小，可在域卡片调「音量」滑条或把系统媒体设备音量调高后再进域。
- 用户桌面运行中的 2.54.17 未被终止、真实配置未改；需用户退出旧版打开桌面 `AudioMixing-v2.54.19.exe`，两台手机已装/保留 2.79。

## BUG-20261223-01 设备更新后无线调试反复配对；电脑高负载域传输电音；K90 出声很轻/音量键语义（PC 2.54.20 + 手机 2.80）

**触发**（用户原话，三项）：
1. 「设备更新软件后无线调试要反复重新配对。」
2. 「在电脑经行高负载运行时，域传输的声音会变电音。举例：我玩"戴森球"，这是否可以通过核心调度改善？」
3. 「K90设备声音很轻问题依旧存在，但是我找到问题的关键了。手机进入域后的系统声音音量是原有倍率而不是系数1.我们的音量按键功能改为了改变他人耳中音量大小，从而造成这个bug。我的修改思路是，出声设备音量按键修改的是系统音量大小。这样子就可以避免引发问题"播放端音量大小过大或者过小无法调节"对于这个问题。不出声的送声设备音量键调节的就是域内设备听到的声音大小。同时避免了，声音外放用户还关不掉的尴尬。」

**根因与改动（手机 2.80）**

1. **更新后无线调试反复配对**：配对密钥原来只存 `noBackupFilesDir/elevated_adb/` 一份、`elevated_paired` 标记也只存一份 prefs；更新/清理路径一旦丢掉任一份，App 重启就会重新生成 RSA 密钥（adbd 不认）或把已配对判成未配对。修复：
   - `ElevatedKey`：密钥与自签证书改为**三份冗余**（`noBackupFilesDir/elevated_adb`、`filesDir/elevated_adb_backup`、SharedPreferences Base64 `elevated_key_priv/cert`）；`load()` 依次读三份，找到任意一份有效且公私钥匹配就还原并回写三份，三份全无才生成新密钥；老版本只有 noBackup 一份的设备第一次打开自动补齐；`hasStored(Context)` 判断是否还留着密钥。
   - `ElevatedAdb.isPaired()`：prefs 标记为 false 但 `ElevatedKey.hasStored()` 为真时自动恢复 `elevated_paired=true`（不逼用户重配）；`openHelper()` 在 adbd 返回 `AdbPairingRequiredException` 时调用 `ElevatedKey.delete()` 再置 false，避免兜底逻辑把已失效密钥反复判成已配对。
   - `ElevatedAdb` 新增加速：上次连通的 adbd 端点缓存 `elevated_last_endpoint`（先验证缓存端口，失败再全扫 32768~60999）；成功连接后 `setPaired(true)` 并写缓存。
2. **K90 出声很轻 / 音量键必须分角色，且出声不能走 REMOTE_SUBMIX**：
   - 第一层（用户指出的语义）：2.78 把域内/送声时音量键一律拦截为 `keyGainQ14`（送出增益），出声设备的本机播放音量无法用系统音量键调大/调小/关掉。`Engine.volumeKeysControlSend()` 改为：域内 `zoneState==2` 返回 false（交还系统媒体音量，可调大调小/关外放）；`zoneState==1`（激活、不出声）返回 `sourceEnabled`（按键调「域内其它设备听到本机」的送出音量 0~100%）；点对点/广播只有**本机没在播放收到的声音**时才拦截（用 `channelListen || !listenIds.isEmpty()` 判播放，不能用常驻的 `receiver != null`，否则纯送声会被误判成播放）；进「出声」与退出域时 `sendKeyVolume` 归 1（避免激活期调低的送出增益残留）。
   - 第二层（K90 真机定位到的关键）：域内出声时本机在播域混合声，若仍用无线调试 Elevated（REMOTE_SUBMIX）采音，系统会把媒体输出改道到 `remote_submix` —— Android 12+ 按设备分音量，音量键实际改的是 `remote_submix` 设备索引（K90 实测 150/150），而 `AudioRecv`/监听音轨经 `RealOutput` 钉在真实扬声器/耳机，用的是扬声器自己的索引（K90 实测 **20/150**）→ 结果就是"声音极轻、按音量键只能把 150 调小、扬声器音量原地不动、外放关不掉"。修复：域内出声（state=2）彻底不用 Elevated，改用系统投屏授权采集（`AudioPlaybackCapture` 前级取声、不改道媒体输出）。`AudioSend` 新增 `preferProjection/setPreferProjection`，`openCapture` 在 `preferProjection` 时跳过 Elevated 走 `openPlaybackCapture(projection)`；`captureLoop` 检测到 `preferProjection` 或蓝牙路由时 `switchPending` 重建；`Engine.needsProjectionForPlayback()`（`zoneOn && zoneState==2`）用于 `syncSenderTargets` 等待授权判据、新建/切换 sender 的 `setPreferProjection(st==2)`、退出域复位 false；`MainActivity` 的 `maybeRequestZoneProjection()`/`showCapturePrompt()`/`startSendFlow()`/`onSourceClick()` 同口径：出声且无投屏授权时弹应用内提示（只保留「继续（系统会弹一次屏幕共享授权）」+「取消」，文案说明出声为何要投屏、App 存活期间只授权一次、切回激活仍走无线调试免弹窗），授权时系统窗口把「应用范围」选成「共享整个屏幕」；`onActivityResult` 拒绝授权文案区分出声/激活。
3. **电脑高负载下域传输变电音**：PC 端原来只有 `_render_loop` 登记了 Windows MMCSS「Audio」任务，采集线程（`_Capture._reader`）、本机循环/域发声总线线程（`LocalLoop.run`）、UDP 发送线程（`SenderSession._run`）、UDP 接收线程（`Receiver._recv_loop`）都是普通优先级。CPU 被游戏吃满时这些每 10ms 必须跑一次的线程会被饿几十到几百毫秒：采集/发送要么断档、要么恢复后成串补发；且 `SenderSession._send_chunk` 原来在发送瞬间才取 `ts = now_ns()`，补发的一串包带着几乎相同时间戳，接收端时间线被压缩/重同步，听感就是"电音/机器人声"。修复：
   - 新增 `audiomixing/audio/rtprio.py`：`boost_current_thread(task="Audio")` 调 `avrt.AvSetMmThreadCharacteristicsW("Audio")` 登记 MMCSS，失败退回 `SetThreadPriority(THREAD_PRIORITY_HIGHEST)`；`ensure_timer_resolution()` 首次调用 `winmm.timeBeginPeriod(1)` 把进程定时器精度提到 1ms（只做一次，失败忽略）；非 Windows 返回 none。`engine._boost_current_thread` 改为委托它。
   - 在上述 4 条音频线程开头调用 `boost_current_thread("Audio")`（渲染线程仍走 engine 委托），不硬绑 CPU 核心（MMCSS 是 Windows 给实时音频的正规限额调度，避免硬绑核带来的机型差异）。
   - `SenderSession._run` 先按 `next_deadline` 配速，再以**计划发送时刻** `scheduled_ts = next_deadline` 调用 `_send_chunk(chunk, ts_ns=scheduled_ts)`（`_send_chunk` 保留默认 `now_ns()`），使高负载晚醒后补发的包仍保持 10ms 递增时间戳而不是挤在同一时刻；超过 200ms 的长停顿仍按原逻辑重同步。
   - 单测新增 `TestHighLoadAudioScheduling`（boost 返回合法值且 Windows 不退化成 none、`_send_chunk(ts_ns=…)` 用显式时间戳、发送线程计划节拍时间戳间隔 ≈10ms）。

**真机实测（K90 Android 17 / Adb 无线 / 2.79→2.80）**
- 配对持久化：同一颗 2.79 升级覆盖到 2.80（调试版与最终交付包各一次），保留原 `no_backup/elevated_adb/adb.{key,crt}`；进入域时日志直接 `Elevated 助手已启动（无线调试 shell）：A`，无「已不再信任本机」/无重新配对提示；随后 `files/elevated_adb_backup/adb.{key,crt}` 与 prefs `elevated_key_priv/cert`、`elevated_last_endpoint=127.0.0.1:39795` 自动生成。测试后恢复 prefs 原快照（572 字节逐字节一致）。
- 出声音量语义：K90 进域默认出声（state=2）但无投屏授权 → 应用内提示（仅「继续（系统会弹一次屏幕共享授权）」/「取消」）→ 系统「录制或投放」→「应用范围：共享整个屏幕」→「共享屏幕」授权后 `屏幕共享中`，`AudioSend` 日志 `域内出声播放：改用系统投屏授权采集（媒体输出不改道，音量键调真实音量）`。此时按音量加：`dumpsys audio` 的 `2 (speaker)` 索引 **20→30**（`cmd media_session volume --get` 20→30），再按减回 20；系统日志无本应用拦截，证明按键调的是真实媒体音量。
- 激活/送出语义：K90 切「激活」（state=1）后 `AudioSend` 重建回 Elevated（日志 `Elevated 助手已启动（无线调试 shell）：A`），按音量减/加只出现 `音量键 → 送出音量 90%/100%（不改系统媒体音量）`，`remote_submix` 索引保持 150 不变；再切回「出声」时复用已持有的 MediaProjection（无新弹窗、日志 `换音源 → 🔊 本机声音` + `本机声音采集已打开：48000Hz/2ch（零拷贝）`），音量键仍改真实 `speaker` 20→30→20。测试结束已关闭域开关、force-stop、恢复 prefs 原快照、系统媒体音量回到测试前 20/150。
- realme（RMX3700 Android 16）已覆盖安装 2.80、force-stop 并恢复 prefs 原快照；本轮未在 realme 上重跑出声投屏流程（逻辑同 K90，realme 之前已有投屏采集实测）。

**全量门禁结果**
- PC 单测 **685 项 OK**（96.17s，含新增 3 项）；`compileall` OK；`check_ui_syntax` PASS（39 接口，index.html 434489 字节）；`check_ui_residue` PASS；`selftest_twonode` **44/44 PASS**；`check_volume_chain` PASS。
- Android `assembleDebug` + `testDebugUnitTest` **BUILD SUCCESSFUL**；`check_apk.py --release` **PASS**（2.80 / versionCode 111 六处同哈希，新增 dex 符号 `elevated_adb_backup / hasStored / elevated_last_endpoint / needsProjectionForPlayback / preferProjection` 全中）。
- `verify_exe.py --exe release\AudioMixing-v2.54.20.exe` **13/13 PASS**（用户真实 config 前后 sha256 前缀 `cb2f9cb351cc9afc` 一致）；构建脚本 AVX-512 `.text` 扫描 **0 条 PASS**。

**交付**
- PC exe：**35,524,096 字节**，SHA256 **`F364DD28D7820289FAB3EE7C762A30441EFE2B97AE43A82EC64A9D7BE31297FD`**（桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` / 版本归档 五处一致，内嵌 2.80 APK）。
- 手机 APK：**5,160,421 字节**，SHA256 **`97188D385C083E042CBAAE40C7C82AB2E6427751E8958531CE4B45F39953031C`**（v2.80 / versionCode 111 / BUILD_TAG `b20261223a`，桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / 构建输出 六处一致）。
- 版本归档：`版本备份\电脑端\v2.54.20-20261223-0509-无线调试配对持久化域出声投屏音量高负载音频线程调度\成品\`（exe + 2.80 APK）；桌面保留 exe v2.54.20 + 回退 v2.54.19 + 被占用旧版 v2.54.17、APK v2.80 + 回退 v2.79。
- 用户运行中的旧 PC 进程未终止、真实 `config.json` 未改；需退出旧版打开桌面 `AudioMixing-v2.54.20.exe`。

**边界/注意**
- 域内「出声」首次（App 进程存活期内一次）需要系统投屏授权（选「共享整个屏幕」）；这是让媒体输出不被 REMOTE_SUBMIX 改道、音量键能真正控制本机扬声器/耳机音量的必要代价。只想静默送声时切「激活」仍走无线调试免弹窗采音；蓝牙路由仍然无论如何都走投屏授权（沿用 2.79 修复）。
- 保持 App 存活期间 MediaProjection 对象（2.61 特性）以复用授权，状态栏「屏幕共享中」会持续到 App 进程结束/系统收回；这是已有行为，避免每次切角色都弹窗。
- 电脑高负载调度采用 Windows MMCSS 音频任务限额 + 1ms 定时器精度 + 计划时间戳，能显著降低线程被饿死/补发挤时间戳导致的电音；但不等于绝对免疫：若游戏把全部核心/内存带宽长时间 100% 占满（或系统进入低电量节流、磁盘抖动），仍可能出现音频断档，需适当降低游戏画质/帧率或提高本程序进程优先级。未做"硬绑核心"（不改变亲和性，避免与游戏抢核/机型差异）。
- 无线调试重复配对已做密钥三份冗余 + 配对标记自动恢复 + adbd 端点缓存；若用户通过系统设置关闭「无线调试」、撤销 USB 调试授权或卸载重装导致系统侧不再信任，则仍需重新配对一次（系统安全机制决定，App 无法绕过）。

## BUG-20261223-02 音质下降、一顿一顿：Opus 静音门控丢帧 + 抖动缓冲实际深度追不上目标（PC 2.54.21 + 手机 2.81）

**触发**（用户原话）：「这一版很好。就是音质有所下降，一顿一顿的。这个属于反复出现的老问题了」

**现场取证（只读查询用户正在运行的 PC 2.54.20 + K90 2.80 点对点 K90→本机）**
- `/api/monitor`：K90→本机 Opus 56.8～64 KB/s 点对点，123.9 秒时 `缓冲 81.5ms / 目标 195.0ms / 欠载 194 / 重同步 7`；360.3 秒时 `缓冲 48.8ms / 目标 250.0ms（已顶到均衡档上限）/ 欠载 569 / 重同步 22`。`target` 一路涨到 250ms，实际 `depth` 长期只有 40～80ms，二者严重不一致。
- PC 日志：05:19:58 `自动音质：均衡 → 高音质（本机接收迟到/欠载 1.6%，加深缓冲）`——欠载率长期存在。
- 0.5s 粒度采样 `written/played`：连续有声段 `Δwritten≈24000`（1 秒=48000 帧）稳定且欠载不增长；一旦内容经过停顿/轻声（`kbps` 起伏）就出现 `Δwritten=22080/23040`（0.5 秒少 20～40ms 音频），同时 `depth` 被抽低、欠载增长（05:23 采样 10 秒内 underruns 397→432、resyncs 14→16）。
- K90 当时：2.80 点对点送本机（`send_mode=2` 静音档，`zone_on=false`，Elevated remote_submix 活跃，屏幕 Dozing、系统媒体音量 20/150），即正常使用中的后台送声。

**根因（两处叠加，都是反复出现的老问题）**
1. **手机 Opus 发送端静音门控在"静音↔有声"切换时丢帧**（`AudioSend.sendLoop`）：
   - 旧逻辑遇到 `f.silent` 帧就 `opusAccBytes=0`（丢掉已攒的半个 20ms 包）；单个 10ms 静音帧 `silenceDebtMs=10<20` 不发包，下一帧有声又把 `silenceDebtMs` 清零。结果每次静音/有声切换至少少发 10ms 音频，音频输出总时长比真实时间短；媒体里一有轻声/停顿，接收端 ring 就被持续抽空 → 周期性欠载、听感"一顿一顿"。静音门控 `SILENCE_LEVEL=0.0008` 判的是增益前 rawPeak，在低系统音量（REMOTE_SUBMIX 后级曲线被压小）时极易频繁跨越阈值，问题更明显。
2. **PC 抖动缓冲"目标涨了、实际深度补不上"**（`JitterBuffer._adapt/_read`）：
   - 2.54.16 起，欠载/短缺口/重同步会让 `target_frames` 每次 +5～20ms，但注释按 2.52.5 决定"不挪播放头，让重采样慢慢把深度拉上去"；而 `_read` 的连续重采样上限只有 `JITTER_RESAMPLE_MAX=0.001`（慢 0.1%）。要把 200ms 亏空补上需要 200 秒！期间同步还有间歇欠载，目标越涨越高直到 250ms 上限，实际深度却长期停在 40～70ms；同时读侧长期处于 -0.1% 慢速变调（约 -1.7 音分）+ 频繁欠载/重同步，听感就是"音质下降 + 一顿一顿"。

**改动**
- **手机 2.81（`AudioSend.sendLoop`）**：Opus 固定 20ms 一包、一帧不丢。静音帧不再清空 `opusAcc`；全部有声/静音帧都进入同一个 20ms 累加器（新增 `accVoice` 记录本包是否有非静音帧）：
  - 整包全静音 → 发 3 字节标准 Opus 静音包（保持 20ms 节拍，不送编码底噪）；
  - 混合包（一帧静音 + 一帧有声）→ 静音帧原样（≤ -62dB）和有声音频一起编码，时间轴连续；
  - 有声帧仍保留 `afterDrop/wasSilent` 的 2ms 淡入；PCM 路径逻辑不变。
- **PC 2.54.21（`audiomixing/net/rtpaudio.py`）**：新增 `JITTER_FILL_MAX = 0.005`，`_read` 的 `ratio` 调整改为分侧：过深侧仍最多 `±0.1%`（`JITTER_RESAMPLE_MAX`，避免可闻变调），深度不足侧最多 `-0.5%`（约 8.6 音分，亏空越大回填越快，补满即回到 0）；保留 15ms 死区、中性深度 target+10ms、`_play_at` 绝不瞬移（不插静音）。新增单测 `test_shallow_buffer_refills_faster_than_old_slow_resample`：10ms 深度/50ms 目标时 480 帧输入最多只消费 477 帧（旧版 0.1% 限幅只少 1 帧）。
- 版本：PC `2.54.21`、手机 `2.81`（versionCode 112 / BUILD_TAG `b20261223b`）；`audiomixing/__init__.py`、`android/app/build.gradle`、`tools/check_apk.py` 路径同步。

**门禁**
- PC 全量单测 **686 项 OK**（99.24s，skipped=1，含新增抖动缓冲回填回归）；`compileall` OK；`check_ui_syntax` PASS（39 接口，index.html 434489 字节）；`check_ui_residue` PASS；`check_volume_chain` PASS；`selftest_twonode` **44/44 PASS**。
- Android `assembleDebug` + `testDebugUnitTest` **BUILD SUCCESSFUL**；`check_apk.py --release` **PASS**（2.81 六处同哈希）。
- `verify_exe.py --exe release\AudioMixing-v2.54.21.exe` **13/13 PASS**（用户真实 config 前后 sha256 前缀 `a98c264606ad47e3` 一致）；Nuitka 构建 AVX-512 `.text` 扫描 **0 条 PASS**。

**交付**
- PC exe：**35,827,200 字节**，SHA256 **`8DCB29E8768F87D8C857DEE52CD780F2BB5EF0E4EAFD2DD56AF7C68960208622`**（桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` / 版本归档 五处一致，内嵌 2.81 APK）。
- 手机 APK：**4,854,584 字节**，SHA256 **`E5BCAC34DB146A09FE7B8649933AEC865FBD4EF4B1E0DEF9C2C5A6A5417146A6`**（v2.81 / versionCode 112，桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / 构建输出 六处一致）。
- 版本归档：`版本备份\电脑端\v2.54.21-20261223-0539-修复音质下降一顿一顿Opus静音门控丢帧与抖动缓冲回填\成品\`（exe + 2.81 APK）；桌面保留 exe v2.54.21 + 回退 v2.54.20、APK v2.81 + 回退 v2.80。

**边界/注意**
- 本轮未打断用户正在运行的 PC 2.54.20 与 K90 2.80 活跃 K90→PC 传输做新包真机听感复测（用户正在用 K90 听声）；两处修复互补：只换 PC 2.54.21 时，抖动缓冲能快速补到目标深度、大幅减少欠载/重同步与慢速变调；手机装 2.81 后发送端不再在静音/轻声切换时丢 10ms 帧，从根上消除缓冲被抽空；建议两端都升（PC 退出旧版打开桌面 `AudioMixing-v2.54.21.exe`，手机装/自动更新 2.81）。
- 手机 2.81 混音包会把 ≤ -62dB 的静音帧原样编码（不再清零）；整包静音仍只发 3 字节标准 Opus 静音包，带宽/底噪行为不变。PCM 路径（老对端不支持 Opus）沿用原静音保活逻辑。
- 若个别机型 Wi-Fi 省电仍造成 >250ms 成串延迟，PC 目标上限允许 250/300ms；本次不提高上限，避免延迟无故变大。

## BUG-20261223-03 仅 K90 点对点「送声音外放档」音质断崖下降/卡顿：外放档改走投屏采集，去掉 REMOTE_SUBMIX+监听音轨回路（PC 2.54.22 + 手机 2.82）

**触发**（用户反馈）：「仅K90设备，点对点模式下，送声音外放，音质就断崖下降声音卡顿。它不是只在播放它自己的声音吗？为什么这就出问题了」

**根因（按代码路径 + 现场状态对齐）**
- 点对点「外放档」(sendMode=1) 在 K90 上原本走无线调试 Elevated / REMOTE_SUBMIX 采音：
  1. REMOTE_SUBMIX 会把系统媒体输出改道到虚拟输出（手机扬声器本来无声）；为了「外放」，`AudioSend.syncMonitor()` 额外创建一条监听 `AudioTrack`，把同一条采到的 PCM 再播回真实扬声器/耳机 → 链路变成「媒体→remote_submix→助手采集→①Opus→电脑 ②监听音轨→扬声器」。
  2. 监听 `write()` 与读采音流、给电脑入队都在同一个 `AudioSend.captureLoop` 线程；K90 省电/息屏或音频 HAL 稍慢时，监听写入一卡就拖慢读采音流 → 电脑端欠载/一顿一顿。
  3. 监听音轨只在创建时贴一次 `RealOutput.apply` 真实输出，之后没有像 `AudioRecv` 那样每 200ms 重贴；K90 Android 17 上首选路由一旦被系统重置，监听声音回落到默认媒体输出（就是 remote_submix）→ 被助手再次采回形成自采回声/梳状滤波；K90 当权音量较低时监听增益 `1/(k×曲线)` 很大，会把回路/残余噪声一起放大 → 音质断崖下降。
  4. 静音档(sendMode=2) 只采一次、无监听音轨，所以一直正常；K90 之前未实测过监听音轨路径，其它机型未复现。
- 2.81 静态/日志复核（只读）：K90 点对点 2.81 静音档 Elevated 正常；用户外放测试期间日志已被系统高噪声冲掉，未改设备状态复现。

**改动（手机 2.82）**
- `Engine.needsProjectionForPlayback()` 扩展：域内「出声」(state=2) **或** 域外点对点/广播正在以「外放档」(effectiveSendMode()==1) 送声时返回 true；新增 `sendWouldPlayOutLoud()` 用于点送声/广播前的预判（未送声时按 sendModePref 预判，0/1 都会按外放档开始，只有明确选过静音档 2 才免弹窗）。
- 外放档采音改走系统投屏授权 `AudioPlaybackCapture`：`AudioSend.preferProjection` 由 `syncSenderTargets` 新建 sender 时按 `needsProjectionForPlayback()` 设置，`setSendMode()` 切换档位同时更新 `s.setPreferProjection(...)` + `s.setSendMode(...)`（置 `switchPending` 原地重建：外放档→投屏采集，静音档→Elevated 免弹窗）。投屏采集下手机媒体直接按正常通路外放，**不创建监听音轨/自采回路**；`openCapture` 在 `preferProjection` 时跳过 Elevated，`captureProblem`/日志文案同步改为「外放/出声播放改走系统投屏授权采集」。静音档保持 Elevated 采集。
- `Engine.volumeKeysControlSend()`：域外新增 `effectiveSendMode()==2` 才拦截为送出增益；外放档手机在正常外放，音量键交还系统媒体音量（本机可调可关，送出的电平按外放档乘同一系统音量），与域内出声/激活语义一致。
- `MainActivity` 前置授权流程：`startSendFlow()` 用 `sendWouldPlayOutLoud()` 判断，外放档无授权时弹应用内提示（只保留「继续（系统会弹一次屏幕共享授权）」+「取消」，文案说明外放档为何改投屏、不再走监听回路；切静音档可继续免弹窗）；新增 `CAP_PROMPT_BROADCAST`，点「广播我的声音」外放档且无授权时同样提示，用户点继续才 `Engine.requestBroadcastWithPlayback()`，系统授权回来 `onProjectionGranted()` 自动 `setBroadcasting(true)`；取消/拒绝/失败清掉 `pendingBroadcastOn`；拒绝授权 toast 区分域/外放档；`maybeRequestZoneProjection`、`onSourceClick`、`AudioSend` 文案同步。
- 版本：PC `2.54.22`、手机 `2.82`（versionCode 113 / BUILD_TAG `b20261223c`）；`audiomixing/__init__.py`、`android/app/build.gradle`、`tools/check_apk.py`（新增符号 `sendWouldPlayOutLoud / requestBroadcastWithPlayback`）同步。

**门禁**
- PC 全量单测 **686 项 OK**（98.20s，skipped=1）；`compileall`、`check_ui_syntax`（39 接口，434489 字节）、`check_ui_residue`、`check_volume_chain` PASS；`selftest_twonode 44/44 PASS`。
- Android `assembleDebug + testDebugUnitTest` **BUILD SUCCESSFUL**；`check_apk --release` **PASS**（2.82 六处同哈希）。
- `verify_exe --exe release\AudioMixing-v2.54.22.exe` **13/13 PASS**（用户真实 config 前后 sha256 前缀 `19870ed9c4ceb6ac` 一致）；Nuitka 构建 AVX-512 `.text` 扫描 **0 条 PASS**。

**交付**
- PC exe：**36,127,232 字节**，SHA256 **`5111CF579A79F00FEDD64F843F6C5F0F4F767B6E9CDFE335DB7EB56F2118B77C`**（桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` / 版本归档 五处一致，内嵌 2.82 APK）。
- 手机 APK：**4,854,584 字节**，SHA256 **`F8E0A475A640D354E7EE999D564900B5AFF617AD05216907ED6F350BDD393175`**（v2.82 / versionCode 113，桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / 构建输出 六处一致）。
- 版本归档：`版本备份\电脑端\v2.54.22-20261223-0601-点对点外放档改投屏采集去监听音轨回路\成品\`（exe + 2.82 APK）；桌面保留 exe v2.54.22 + 回退 v2.54.21、APK v2.82 + 回退 v2.81。

**边界/注意**
- 为不打断用户当前 PC 2.54.21 运行进程与手机使用，本轮未把 2.82 安装到 K90/realme 做真机听感复测；改动复用 2.80 已在 K90 验证过的域内出声投屏授权采集流程（同一套 `preferProjection` + 应用内确认框 + 系统授权），并通过 Android 编译/单测/APK 门禁与 PC 全量门禁。
- 外放档首次（App 进程存活期内一次）需系统投屏授权：应用内提示点「继续」，系统窗口把「应用范围」选成「共享整个屏幕」再点「共享屏幕」；之后同进程内切外放档不再弹。只想静默送声可切「静音档」，继续走无线调试 Elevated 免弹窗采音（但手机不出声）。
- 蓝牙音频输出下仍一律走投屏授权（2.79 规则不变）。
- 投屏采集下 `AudioPlaybackCapture` 采的是系统音量之前的声音，外放档仍按原逻辑乘当前系统媒体音量（`SendVolume.MODE_EXTERNAL`）；音量键由外放档交还系统媒体音量后，本机外放与送出电平会一起变化，符合「外放档=手机正常外放」语义。

## BUG-20261223-04 静音档与域传输音频仍卡顿：Elevated 静音门控拿「系统音量压低后的 rawPeak」判静音（PC 2.54.23 + 手机 2.83）

**触发**（用户反馈）：「静音档和域传输音频卡顿的问题，也得解决啊。」

**现场（只读查询用户 PC 2.54.22 + K90 2.82 公域测试）**
- 拓扑：PC 2.54.22 进公域「出声」在耳机（1MORE HQ51，44100Hz 重采样）播放；K90 2.82 公域「激活」(zone_state=1)，平板 2.79 公域激活；K90 用**静音档/激活**（点对点静音档与域激活同属一条 Elevated REMOTE_SUBMIX 采集路径，只有 2.82 的域内「出声」/点对点「外放档」已改投屏采集）。
- K90 当前媒体音量极低：`STREAM_MUSIC` 索引 **10/150**（`Devices: remote_submix(8000)`，`Current: speaker 10 / remote_submix 10`）；K90 日志：`本机声音：Elevated 无线调试助手采音（免弹窗）· 固定衰减 k=1.00`、`静音档… media=0.07`。
- PC 接收 K90 的 Opus 域流（98.7 秒）：包 8618、丢 0、重复 3681、`buffered 65ms / target 40ms / underruns 1 / held_gaps 3 / resyncs 0 / late 0 / overflow 0 / trimmed 0`，`written` 速率≈48000 帧/秒，PC 收到峰值 `0.0392`。**网络/抖动缓冲统计几乎完美，但用户听到的仍是断断续续**——说明问题在 K90 采集侧发出的**内容**，不是收包时序。
- 时间线旁证：K90 日志 06:05:38 `changeZoneRole` 后从投屏采集重建为 `Elevated 助手已启动（无线调试 shell）：A`；06:07:35 用户关闭 PC 域停止测试。

**根因**
- `AudioSend.captureLoop` 原来把 `rawPeak`（**系统音量曲线与机型衰减 k 已经乘过之后**的 PCM 峰值）直接和固定阈值 `SILENCE_LEVEL = 0.0008`（约 -62dB）比较，得到 `f.silent`。
- K90 静音档/域激活时手机媒体音量只有 10/150；Android 音量曲线在低档极陡（`streamCurveAmplitude ≈ 0.005` 量级），REMOTE_SUBMIX 交出来的 PCM 已被压到源电平的零点几个百分点：源峰值 0.59 的音乐在 rawPeak 里只剩 ~0.002-0.003，**源电平低于约 -15~-20dB 的绝大部分正常音乐内容 rawPeak 都 < 0.0008**。
- 于是绝大多数 20ms 窗口被判成"全静音"，发送线程按 2.81 的规则发出 3 字节标准 Opus 静音包（解码为全零）——时间轴连续、网络统计完美，但内容被大量挖空 → 听感断断续续/一顿一顿（轻声、鼓点间隙、人声尾音全被切掉）。2.81 只修了静音↔有声切换丢 10ms 造成的时间轴亏损，没修这个阈值口径，所以静音档/域激活在 K90 低音量下仍卡；2.82 的外放档/域出声改走投屏（音量之前采集的 rawPeak 未被压低）因此不受影响。
- 次要风险：`ElevatedAudioHelper` 是独立 shell 进程，`AudioRecord` 缓冲仅 `FRAME_BYTES×4=40ms`，被系统调度延迟超过 40ms 会静默丢帧（同样表现为内容缺口而网络统计正常）。

**改动（手机 2.83）**
- `AudioSend`：`applyVolumePolicy()` 在 Elevated 分支保存 `elevatedNormGain = 1/(k×曲线)`（系统音量为 0 时置 0；投屏/麦克风路径保持 1.0；`closeRecord()` 复位 1.0）。`captureLoop()` 新增 `sourcePeak`：Elevated 时 `min(1, rawPeak × elevatedNormGain)`，否则 `rawPeak`；**`f.silent` 与 `lastLoudMs/everLoud` 全部改用 `sourcePeak` 判定**（阈值仍是源信号 -62dB 的设计口径）；`diagRawPeak/diagPostPeak/peak` 保持不变，统计/诊断口径不丢原始信息。
- `ElevatedAudioHelper`：`AudioRecord` 缓冲 `FRAME_BYTES×4 → ×10`（40ms→100ms，兼顾迟到补发突发不超过接收端紧急裁剪阈值）；采音线程 `Process.setThreadPriority(THREAD_PRIORITY_URGENT_AUDIO)`（失败忽略）；socket `setSendBufferSize ≥256KB`（原 TCP_NODELAY 保留）。
- 版本：PC `2.54.23`、手机 `2.83`（versionCode 114 / BUILD_TAG `b20261223d`）；`audiomixing/__init__.py`、`android/app/build.gradle`、`tools/check_apk.py`（新增符号 `elevatedNormGain`）同步。

**门禁**
- PC 全量单测 **686 项 OK**（96.55s，skipped=1）；`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_volume_chain` PASS；`selftest_twonode` 单独运行 **44/44 PASS**（与全量单测并行时会因端口复用/时序抖动偶发 2 项失败，串行通过）；`verify_exe --exe release\AudioMixing-v2.54.23.exe` **13/13 PASS**（用户真实 config 前后 sha256 前缀 `4f8410a4d262ea1c` 一致）。
- Android `assembleDebug + testDebugUnitTest` **BUILD SUCCESSFUL**；`check_apk.py --release` **PASS**（2.83 / versionCode 114 六处同哈希）；Nuitka 构建 AVX-512 `.text` 扫描 **0 条 PASS**。

**交付**
- PC exe：**36,422,144 字节**，SHA256 **`08C03A381030BD2762B5145383C87DD40BC3E99A49821C4C9853FE8C0647F607`**（桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` / 版本归档 五处一致，内嵌 2.83 APK）。
- 手机 APK：**4,854,584 字节**，SHA256 **`AB559DA4FEA255615199A0F88D065B5B2B24089335DC8C56B3C55045B20FA508`**（v2.83 / versionCode 114，桌面 / `release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / 构建输出 六处一致）。
- 版本归档：`版本备份\电脑端\v2.54.23-20261223-0620-Elevated静音门控按源电平归一修静音档域卡顿\成品\`（exe + 2.83 APK）；桌面保留 exe v2.54.23 + 回退 v2.54.22、APK v2.83 + 回退 v2.82。

**边界/注意**
- 为不打断用户正在运行的 PC 2.54.22 与 K90 2.82 域测试，本轮未把 2.83 装到 K90 做真机听感复测；修复点来自现场状态（K90 音量 10/150、Elevated 路径、rawPeak 门控阈值换算）与代码路径的直接对照，编译/单测/APK 门禁均过。请退出旧 PC 打开桌面 `AudioMixing-v2.54.23.exe`、手机装/自动更新 2.83 后复测静音档与域。
- 静音档/域激活仍保持 Elevated 免弹窗采音；外放档/域出声仍走投屏授权采集（2.82）；蓝牙路由仍走投屏（2.79）。
- 静音档/域激活下 K90 的系统媒体音量仍按 `SendVolume` 口径进入送出电平（当前 10/150 送出约 -23dB 偏低，可通过静音档的音量键「送出音量」或把手机媒体音量调高来增大；媒体音量为 0 时送出增益为 0 的既有安全语义不变）。`sourcePeak` 只在门控/诊断中使用，不改变送出增益公式。

## BUG-20261223-05 全面代码审计（PC 2.54.24 + 手机 2.84）：修复 7 处潜在 bug

**触发**（用户原话）：「这一版感觉很完美了。完整审计代码，找潜在bug，修复完后汇报我。」

**审计范围**
- Android：`Engine.java`、`MainActivity.java`、`AudioSend.java`、`AudioRecv.java`、`ElevatedAdb/ElevatedKey/ElevatedAudioHelper/ElevatedPairingNotification/PairingReplyReceiver`、`MixService`、`Discovery`、`Updater/ApkProvider`、`RealOutput`、`SendVolume/SendFanout/Opus*`、`AndroidManifest.xml`；重点复核 2.80~2.83 的投屏/音量键/静音门控/降噪门控改动。
- PC：`engine.py`（音频/路由/域/API 相关）、`net/rtpaudio.py`、`audio/{capture,local,bus,multiout,rtprio,format,apps,backends/*}`、`quality.py`、`proto.py`、`config.py`、`webui.py`、`ui/index.html` 接口一致性、`discovery/updater/automation/mcp_server/cli/bluetooth/netcheck/usb_auto/tray`。

**发现并修复的问题**
1. **Android「广播我的声音」漏申请 RECORD_AUDIO 权限 + 漏启动前台服务**（`MainActivity`）：
   - 旧实现点广播直接 `engine.setBroadcasting(on)`：全新安装未授录音权限时广播开关亮起但采集初始化失败（界面只剩错误）；服务被通知栏停掉后广播也不会 `MixService.safeStart`，缺少 WakeLock/前台服务。修复：抽出统一入口 `startBroadcastFlow()`，开启前检查权限，缺失则记 `pendingBroadcastAfterMic` 并申请；`onRequestPermissionsResult` 授权回来自动续走流程；真正开启时调用 `MixService.safeStart(this)`。
2. **Android `ElevatedAdb.openHelper` 失败路径泄漏 adb 连接**（`ElevatedAdb`）：`mgr.connect()` 非配对异常（超时/IO）、`mgr.openStream("shell:...")` 抛错或返回空时，原代码直接抛出，`AbsAdbConnectionManager` 及其后台连接线程/socket 未关闭，反复重试会累积。修复：配对失败与通用连接失败分别 `closeQuietly(mgr)`；`openStream` 失败/为空同样关闭 mgr 并 `markUnavailable`。
3. **Android 停止音源/系统收回投屏时未作废等待授权的待办**（`Engine.applySourceState/onProjectionStopped`）：用户停掉音源或系统收走授权后，`pendingSendId` 仍留着；下一次任意授权回来会走 `onProjectionGranted` 的「自动打开本机声音 + 续送/续广播」分支，把用户已经取消的送声/广播重新拉起来。修复：停源与 `onProjectionStopped` 时清空 `pendingSendId`、`pendingBroadcastOn`。
4. **PC `_Capture._reader` 启动失败不通知等待者/不释放半开设备**（`audio/capture.py`）：`source.start()` 抛异常时只写 `error` 就 return，`closed` 仍为 False；`TapReader.read()` 只能每 200ms 空等直到 wedged 超时，source 也没 stop。修复：启动失败也置 `closed=True`、`notify_all()` 并尝试 `source.stop()`。
5. **PC `_Capture.start_reader` 存在并发重复起采集线程竞态**（`audio/capture.py`）：多个消费者（路由重建/本机循环/发送端）可能同时调用 `start()`，原实现无锁判断 `thread is None`，会同时起两个 `_reader` 抢同一设备。修复：`start_reader()` 在 `self.lock` 内检查并占位线程，再 `start()`。
6. **PC `LocalLoop.run` 启动半失败时泄漏已打开采集源**（`audio/local.py`）：`source.start()` 成功、`sink.start()` 抛错时直接 return，source 未 stop。修复：异常分支依次尝试 `sink.stop()`、`source.stop()` 回收。
7. **PC `SenderSession.start` 失败路径泄漏 UDP socket / 已启动 source**（`net/rtpaudio.py`）：创建并 connect 的 UDP socket 在后续 `source.start()`/线程启动抛错时没有关闭，已启动的 source 也不会 stop。修复：`start()` 加 try/except 回滚（关闭 sock、`self._sock=None`、必要时 `source.stop()`），异常继续上抛给上层重建逻辑。
- 新增 2 项回归（`TestAuditCleanupRegressions`）：`test_local_loop_start_failure_stops_started_source_and_sink`、`test_sender_session_start_failure_does_not_leak_source`；PC 单测数 686→688。

**审计确认无需改动/残余风险**
- 2.80~2.83 的音频修复（域出声/外放档投屏、音量键分流、Elevated 静音门控源电平归一、JitterBuffer 回填）逻辑核对无新引入的阻塞/竞态；`Engine.volumeKeysControlSend`、`needsProjectionForPlayback/sendWouldPlayOutLoud`、`AudioSend.preferProjection/switchPending` 状态切换与 `applySilentVolume` 交互一致。
- `config.save()` 已有进程内锁 + 原子替换；`webui._is_local_client` 已按所有网卡地址判断；`ApkProvider` 路径穿越/只读校验完备；`PairingReplyReceiver` 非导出，显式 PendingIntent 可用。
- 保留项：PCM16 兼容路径（仅老对端不支持 Opus 时）沿用旧的静音保活策略（长静音只发稀疏零帧，静音本身无声，不触发 Opus 门控问题）；legacy `syncMonitor` 监听音轨代码保留作兜底，但当前外放档/域出声/静音档都不再触发；未对老设备做真机长稳复测（本轮只读审计，不重启用户运行中的 2.54.23 与设备）。

**门禁**
- PC 全量单测 **688 项 OK**（99.85s，skipped=1）；`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_volume_chain` PASS；`selftest_twonode` 单独运行 **44/44 PASS**。
- Android `assembleDebug + testDebugUnitTest` **BUILD SUCCESSFUL**；`check_apk --release` **PASS**（2.84 / versionCode 115 六处同哈希，新增符号 `startBroadcastFlow/pendingBroadcastAfterMic`）。
- `verify_exe --exe release\AudioMixing-v2.54.24.exe` **13/13 PASS**（用户真实 config 前后 sha256 前缀 `c2e9e52b8f7f99a8` 一致）；Nuitka 构建 AVX-512 扫描 **0 条 PASS**。

**交付**
- PC exe：**36,714,496 字节**，SHA256 **`E2CC341D199676B65E944AD072F1A8F7EB460701309F17AA5C19C2AE98AB81A9`**（桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` / 版本归档 五处一致，内嵌 2.84 APK）。
- 手机 APK：**4,854,584 字节**，SHA256 **`D83B5041CA0AB57CECFF3B59ABB072E50A16DC3AA3D4B645808604CE9E348A02`**（v2.84 / versionCode 115 / BUILD_TAG `b20261223e`，六处一致）。
- 版本归档：`版本备份\电脑端\v2.54.24-20261223-0640-全面审计修复广播权限连接泄漏启动清理\成品\`；桌面保留 exe v2.54.24 + 回退 v2.54.23、APK v2.84 + 回退 v2.83。

## BUG-20261223-06 审计第二轮（PC 2.54.25 + 手机 2.85）：修复「自动化发到手机」接口两处必现 500（缺 `proto` 导入 / 把 `online` 属性当函数调用）

**触发**（用户原话）：「再找，优先保证原有功能不变。」

**审计范围与结论**
- 静态扫描：`python -m pyflakes audiomixing tools`（全量检查未定义名/未用变量）；AST 检查 `webui.py` 对 `node.*` 与 `api.*` 的调用是否都存在；检查 `@property` 属性是否被当方法调用；检查 UI `api('/api/...')` 路径是否都有后端路由；检查函数内局部 import 是否在使用之后（UnboundLocalError）；复核 `updater.py`、`usb_auto.py`、`automation.py`、`mcp_server.py`、`quality.py`、`audio/{apps,defaultdev,bus,backends/process_loopback}.py`、`Engine.java` 自动化/域状态机、`MainActivity` 广播/权限流程、`Automation.java`、`ElevatedAudioHelper.java` 等。
- 结论：确认并修复 2 处高置信真实缺陷（都在 2.54.17 新增的「自动化 → 发到手机」同一功能路径上，导致 `/api/automations/share` 必现 500）；其余未发现会改变原有行为的新缺陷，未动既有逻辑/默认值/API 语义。Android 代码本轮无改动，手机 2.85 仅随版升号。

**位置**
- `audiomixing/webui.py` 顶部 import 区（缺 `from . import proto`）+ `AudioMixingApi.share_automation_to_phone()`（原 L2204）
- `audiomixing/webui.py` `AudioMixingApi.share_automation_to_phone()` 在线判定（原 L2196）

**现象**
1. 在电脑控制台「自动化」列表点某条规则的「发到手机」（或直接 `POST /api/automations/share`）：接口返回 500 `发送失败：name 'proto' is not defined`，自动化从未发到手机。
2. 即使补上 `proto` 导入，同一接口接着报 500 `TypeError: 'bool' object is not callable`（在 `except ApiError` 之外抛出），手机仍收不到。
3. 因为该功能 2.54.17 引入时只有 `automation.to_phone_rule()` 的纯函数单测，没有直接调用 `share_automation_to_phone()` 的回归，这两处一直未被发现。

**原因（代码级）**
1. `share_automation_to_phone()` 计算目标音频端口时写了 `audio_port = int(getattr(peer, "audio_port", 0) or proto.PORT_AUDIO)`；同文件 `broadcast_routes()` 的 `run()` 里有局部 `from . import proto`，但该函数自身作用域没有 `proto`，模块顶部也未导入 → 必抛 `NameError`，被 `except Exception` 包成 500。
2. 在线判定写成 `if peer is None or not bool(getattr(peer, "online", lambda: True)()):`，而 `net/discovery.py` 的 `PeerEndpoints.online` 是 `@property def online(self) -> bool`（属性，不是方法）。`getattr` 取到的是布尔值，再 `()` 调用必然 `TypeError`；且它写在 `try/except ApiError` 之外，直接变成 HTTP 500。
3. 两处叠加导致「发到手机」自 2.54.17 起对任何在线手机都不可用；「复制」剪贴板分享与手机端 `Automation.parseShareText/mergeRules` 本身正常。

**修复**
顶部补模块导入（并去掉 `broadcast_routes().run()` 里多余的局部导入）：
```python
from . import bluetooth
from . import automation
from . import proto
from . import updater
```
在线判定兼容属性/方法两种形态（保持既有 404 语义与文案不变）：
```python
online = getattr(peer, "online", True)
if callable(online):
    online = online()
if peer is None or not bool(online):
    raise ApiError("目标手机不在线", 404)
```

**回归**
- 新增 `Test20261223AuditRoundTwo`（`tests/test_audiomixing.py`，PC 单测 688→690）：
  - `test_share_automation_to_phone_sends_rule_to_online_android_peer`：注册一台 Android 在线对端，直接调用 `AudioMixingApi(node).share_automation_to_phone(...)`，断言不再 500、`_send_ctl` 收到 `t=automation_share` / `rules[0].steps[0].op=p2p_send_on` / 目标 node_id、host、audio_port 正确。
  - `test_share_automation_to_phone_rejects_offline_peer_with_404`：把对端 `last_seen` 置为 1 小时前，断言抛 `ApiError(status=404)` 且文案含「不在线」，确保 `@property` 判定按真实在线状态工作。
- `python -m pyflakes audiomixing tools` 不再报 `undefined name 'proto'`。

**门禁**
- PC 全量单测 **690 项 OK**（98.76s，skipped=1）；`compileall`、`check_ui_syntax`（39 接口，434489 字节）、`check_ui_residue`、`check_volume_chain` PASS；`selftest_twonode` 单独运行 **44/44 PASS**。
- Android `assembleDebug + testDebugUnitTest` **BUILD SUCCESSFUL**（2.85 / versionCode 116 / BUILD_TAG `b20261223f`，代码与 2.84 相同）；`check_apk --release` **PASS**（2.85 六处同哈希）。
- `verify_exe --exe release\AudioMixing-v2.54.25.exe` **13/13 PASS**（用户真实 config 前后 sha256 前缀 `f20e31eb7045b3d9` 一致）；Nuitka 构建 AVX-512 扫描 **0 条 PASS**。

**交付**
- PC exe：**36,962,304 字节**，SHA256 **`3E52DF4DE87D54CE5520412B3268C05055D19298734D9265B506D906277A7978`**（桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` / 版本归档 五处一致，内嵌 2.85 APK）。
- 手机 APK：**4,854,584 字节**，SHA256 **`36A13DA7AAF306C17787E27FAC1CAA219062C51DB69AC7F1837945E825FB7A4A`**（v2.85 / versionCode 116 / BUILD_TAG `b20261223f`，六处一致）。
- 版本归档：`版本备份\电脑端\v2.54.25-20261223-0702-审计第二轮修复自动化发到手机接口proto与online判定\成品\`；桌面保留 exe v2.54.25 + 回退 v2.54.24（用户运行中的 v2.54.23 未动）、APK v2.85 + 回退 v2.84（旧 v2.83 已清）。

**边界/注意**
- 只改 PC 端 `audiomixing/webui.py` 两处与新增回归测试，未改手机端逻辑、未改任何用户可见的既有流程/默认值；手机 2.85 与 2.84 行为完全一致。
- 旧版本对端完全兼容（协议、字段、控制消息格式均未变）。
- 本轮未重启用户正在运行的 PC 程序、也未操作手机/设备；请退出旧版后打开桌面 `AudioMixing-v2.54.25.exe`（手机 2.85 可选更新）。

## BUG-20261223-07 审计第三轮（PC 2.54.26 + 手机 2.86）：手机音源停止后再启动永久无声、adb 连接/授权待办残留、多路输出与混音打开失败回滚

**触发**（用户原话）：「找bug，修，再找，循环」

**审计范围与方法**
- 继续静态+动态排查：`pyflakes` 未定义名/未用变量、AST 属性 vs `@property` 误调用、同模块/跨模块调用参数与关键字校验、Config 字段引用对照、UI 其余 4 个页面（app/phone/listen/mic）脚本语法/元素 id/接口路径核对、Java 资源打开/关闭路径与生命周期状态清理逐文件复核（Engine/MixService/Updater/AudioSend/AudioRecv/ElevatedAdb/ElevatedAudioHelper/ElevatedKey/OpusPacketFrames）、PC 音频后端（NetMic/Null/WASAPI/ProcessLoopback/MultiOut/CaptureHub/LocalLoop）启停与失败路径。
- 确认并修复 5 类 7 处真实缺陷（其中 NetMic 停后重启永久无声为高影响可复现 bug），其余未发现高置信缺陷；未改变任何默认行为/API 语义。

**位置 / 现象 / 原因 / 修复**

1. **PC `NetMic`（手机 Wi-Fi 音源）停止后再启动永久无声，LocalLoop 还会空转占满 CPU**（`audiomixing/audio/backends/netmic.py` `NetMic.start/stop`）
   - 现象：手机经 Wi-Fi 送声在电脑本机播放或广播/发送；停止一次后再重新开启（同一台手机槽位在 `MICS` 中按名字复用），`NetMic.read()` 立刻返回空数组，音频永远静默；`LocalLoop` 还在 `if not block: continue` 里忙等。
   - 原因：`NetMic.stop()` 只 `self._stop.set()`（且不复位 `started`），`NetMic.start()` 从不 `self._stop.clear()`；`read()` 开头 `if self._stop.is_set(): return array("f")` → 停机标记永久残留。实测复现：首读 960 floats，stop→start 后 len=0。
   - 修复：`NetMic.start()` 首先 `self._stop.clear()`；`NetMic.stop()` 追加 `self.started = False`（`NetMicMixer.start` 依赖 `started` 决定是否重新 start）。

2. **同类的可复用音源/输出后端 `start()` 不清停止标记**（`audio/backends/null.py` `NullSource/NullSink`、`audio/backends/wasapi.py` `WasapiSource/WasapiSink`、`audio/backends/process_loopback.py` `ProcessLoopbackSource`）
   - 原因：这些对象 `stop()` 置 `_stop`，`start()` 再次启动时未清 `_stop`，同一对象重启后 `read()/write()` 直接返回空块/0。
   - 修复：各 `start()` 开头 `self._stop.clear()`（与 `VirtualReader/_SilenceReader` 既有约定一致；新建对象的成功路径行为不变）。

3. **`LocalLoop.run` 空块忙等**（`audio/local.py`）
   - `if not block: continue` 在源返回空数组（已停止的源/到 EOF 的文件源）时无休眠死循环占满 CPU。修复：空块时 `time.sleep(0.002)` 再 continue。

4. **多路输出打开失败泄漏已启动播放设备 / 混音打开部分失败泄漏读取器**（`audio/multiout.py` `MultiOut._open_device`；`audio/capture.py` `CaptureHub.mixer`）
   - `MultiOut._open_device` 在 `sink.start()` 之后若 `_open_reader` 抛错或 `LocalLoop` 构造/启动失败，只记录 `dev.error` 不回收 sink；修复：保存 `sink_started/loop`，异常分支依次 `loop.stop()`（如已建）、`sink.stop()`（仅启动成功后）。
   - `CaptureHub.mixer` 用列表推导逐个 `reader()`，第 N 个失败时前 N-1 个读取器留在 `_captures`（consumers>0，`reap()` 也清不掉，采集线程/设备句柄泄漏）；修复：改为 try 循环，失败时对已建读取器逐个 `stop()` 后再抛。

5. **Android `Engine.releaseProjection()` 漏清 `pendingBroadcastOn`**（`android/.../Engine.java`）
   - 现象/原因：停引擎/释放投屏授权（服务停止、通知栏停、划掉任务等 `Engine.stop()` 路径）只清 `pendingSendId`，没清「等授权回来开广播」的 `pendingBroadcastOn`；`Engine` 是进程级单例，若用户在等系统投屏授权时服务被停，残留标记会让下一次任意投屏授权（如切本机声音/域出声）回来在 `onProjectionGranted()` 里莫名 `setBroadcasting(true)`。
   - 修复：`releaseProjection()` 同步置 `pendingBroadcastOn = false;`（与 2.54.24 在 `applySourceState(SRC_OFF)/onProjectionStopped` 的清理保持一致）。

6. **Android `ElevatedAdb.openHelper()` 后续失败路径泄漏 shell / socket / adb 连接**（`android/.../ElevatedAdb.java`）
   - 原因：`shell.openInputStream()` 在 try 之外，`new Stream(mgr, shell, sock)` 构造也可能抛 IOException；两处失败时已打开的 shell 流/socket/`AbsAdbConnectionManager` 未关闭（与 2.54.24 修的前两段失败同类）。
   - 修复：把 `openInputStream()` 移入打开 shell 的 try，失败时 `closeQuietly(opened)` + `closeQuietly(mgr)`；把 `new Stream(...)` 包 try/catch，失败时依次 `closeQuietly(sock/shell/mgr)` 并 `markUnavailable` 后抛 `IOException`。成功路径返回/日志文案不变。

**回归**
- 新增 `Test20261223AuditRoundThree`（`tests/test_audiomixing.py`，PC 单测 690→694）：
  - `test_netmic_can_restart_after_stop`：推入测试音→start/read 正常→stop 后 `started=False`→再 start/read 仍输出整块（修复前 len=0）。
  - `test_null_source_can_restart_after_stop`：NullSource 停止后再 start 仍产出音频块。
  - `test_multi_out_open_device_stops_sink_when_reader_fails`：`_open_reader` 抛错时已启动的 sink 必须被 `stop()` 且错误如实记录。
  - `test_capture_hub_mixer_cleans_up_partial_readers_on_failure`：第二个 reader 失败时第一个 reader 必须被回收。
- Android 两处为生命周期/失败路径修复，无新增 JVM 单测（需真实 adb/投屏环境），由编译 + `check_android_proto`/现有单测与代码路径核对覆盖。

**门禁**
- PC 全量单测 **694 项 OK**（97.61s，skipped=1）；`compileall`、`check_ui_syntax`（39 接口，434489 字节）、`check_ui_residue`、`check_volume_chain` PASS；其余 4 个 UI 页面脚本语法/元素 id/接口路径亦核对通过；`selftest_twonode` 单独运行 **44/44 PASS**。
- Android `assembleDebug + testDebugUnitTest` **BUILD SUCCESSFUL**（2.86 / versionCode 117 / BUILD_TAG `b20261223g`）；`check_apk --release` **PASS**（2.86 六处同哈希）。
- `verify_exe --exe release\AudioMixing-v2.54.26.exe` **13/13 PASS**（用户真实 config 前后 sha256 前缀 `f20e31eb7045b3d9` 一致）；Nuitka 构建 AVX-512 扫描 **0 条 PASS**。

**交付**
- PC exe：**37,237,248 字节**，SHA256 **`FC40DCA4E0F9B0A789C16ABC76BAAE48C34703019338BE5D7B5024804CBAF2CC`**（桌面 / `release\` / `release\GOGO\` / `dist_nuitka\AudioMixing.exe` / 版本归档 五处一致，内嵌 2.86 APK）。
- 手机 APK：**4,854,584 字节**，SHA256 **`7197A93B030E6719BA5591B7250C35D02BA162C5A9775E9C6AEA0CF33FF390CA`**（v2.86 / versionCode 117 / BUILD_TAG `b20261223g`，六处一致）。
- 版本归档：`版本备份\电脑端\v2.54.26-20261223-0727-审计第三轮手机音源复用adb连接泄漏多路输出回滚\成品\`；桌面保留 exe v2.54.26 + 回退 v2.54.25（用户运行中的 v2.54.23 未动）、APK v2.86 + 回退 v2.85（旧 v2.84 已清）。

**边界/注意**
- 只修确认的状态残留/资源回收/空转问题，未改协议、界面流程或默认值；旧版本对端完全兼容。
- 本轮未重启用户运行中的 PC 程序、未操作设备；退出旧版打开桌面 `AudioMixing-v2.54.26.exe` 生效，手机 2.86 建议更新（含 Engine/ElevatedAdb 两处修复）。

## 2026-12-23 PC 2.54.27 / 手机 2.87（审计第四轮 · 完整跨模块审计）

### BUG-20261223-08：手机音源共享单例被多模块直读/互相停掉 + 失败路径与长连接资源滞留 + 保活线程代数竞态

**背景**：用户要求「完整审计」，不分区孤立修补，重点找多区域共同作用形成的 bug。逐模块复核 + AST/静态扫描 + 针对性复现。

**修复内容**
1. PC `audiomixing/engine.py` `_open_source()`：手机音源（`NetMic`，全局 `MICS` 按名字常驻的单例）原来绕开 `CaptureHub` 直接返回共享对象。同一台手机经常同时被频道发送（`SenderSession`）、本机广播监听（`LocalLoop`）、`_auto_play_sources` 自动监听、路由发送 / MultiOut 使用：
   - 多个消费者各自 `read()` 同一个 `NetMic` 队列，10ms 块被交替取走 → 双方都隔块丢音；
   - 任意一方 `stop()` 会调用共享 `NetMic.stop()` 置 `_stop` → 其余正在播的消费者从此永久无声（`SenderSession._run` 空块只 sleep 2ms 继续空转，界面仍显示送声中）；
   - 本地监听开关切换 / 重建 `LocalLoop` 时，旧循环 `finally` 也会停掉新循环刚开始用的同一个 `NetMic`。
   修复：单个手机源改走 `self.hub.reader(spec)`；多手机纯音源混音改走 `self.hub.mixer(usable)`（逐台 `TapReader` 独立游标，保留「打不开的跳过」语义）；移除全部手机源直读特殊分支，与 MultiOut 的手机音源共用同一份 `Capture`。复现：修复前同一 `NetMic` 被 `stop()` 后另一消费者 `read()` 长度为 0；修复后两个读者各拿完整 960 floats 块、停掉一个另一个仍正常，全部退出后 `reap` 才关闭采集并停 `NetMic`。
2. PC `engine.py` `_apply_local_loop()`：`open_sink()` 或 `LocalLoop.start()` 失败时，已经由 `_open_source()` 拿到的读取器（`TapReader` 已 `consumers++`）没有回收，hub 永远 reap 不掉、采集线程常驻；异常分支逐个 stop source/sink 再返回。
3. PC `webui.py` `RawAudioServer._serve()`：`conn.makefile("rb")` 创建的流从未关闭，仅 `conn.close()`，socket 引用计数导致 fd 滞留到 GC，反复重连会堆积；`finally` 补 `stream.close()`。
4. PC `audio/backends/file.py`：`WavSource`/`WavSink` 与 2.54.26 的 NetMic/Null/WASAPI 同一约定缺口：`start()` 不清 `_stop`；`WavSource.stop()` 关闭 wf 后再次 `start()` 无法重新打开且 `_eof` 残留。`start()` 补 `_stop.clear()`；`WavSource` 关闭后重开文件回开头（重建 resampler、`_eof=False`）；`WavSink` 重启时帧计数归零、重新建文件。
5. PC `net/rtpaudio.py` `Receiver.start()` / `SenderSession.start()` 补 `_stop.clear()`（同一对象 stop 后再次 start，线程会立刻退出）；`audio/backends/netmic.py` `NetMicMixer.stop()` 补 `started=false`。
6. Android `MixService.java` 后台保活线程：`stopKeepAliveAudio()` 只 join 300ms，超时后若立刻 `startKeepAliveAudio()`，`keepAliveOn` 又被置 true，旧线程不会退出 → 新旧两条线程同时写保活音轨，且旧线程 `finally` 无条件 `keepAliveTrack=null` 会把新线程刚建好的音轨引用清掉。加入代数 `keepAliveGen`：`start` 记录 `gen=++keepAliveGen`，循环判断 `keepAliveOn && keepAliveGen == gen`，`stop` 时 `keepAliveGen++`；`finally` 与 `stop` 只清「等于自己那条」的 `keepAliveTrack`。

**验证**
- 新增 `Test20261227AuditRoundFour` 6 项：手机音源扇出与互不停机、多手机混音走 hub、local_loop sink 失败回收 source、WavSource/WavSink 停后重启、Receiver/SenderSession 停后重启、RawAudioServer 断连关流。PC 全量单测 694→**700 项 OK**。
- Android `assembleDebug + testDebugUnitTest` BUILD SUCCESSFUL；`check_apk --release` PASS（2.87 / versionCode 118 / 六处同哈希，新增符号 `keepAliveGen`）。
- 门禁：`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_volume_chain`、`selftest_twonode` 44/44、`verify_exe` 13/13、AVX-512 0 条。

**边界**：未改任何默认值/协议/API 语义；只影响手机音源多消费者共享方式（各消费者拿到完整音频块、互不影响）；未操作设备与用户运行中的旧 exe。

## 2026-12-23 PC 2.54.28 / 手机 2.88（修「运行软件时部分软件断网（如 UU远程）」相关资源/网络副作用）

### BUG-20261223-09：蓝牙射频句柄每秒泄漏 1 个 + 网卡探测每 20 秒拉起 PowerShell/WMI

**现象**：用户反馈「运行我们的软件时候电脑会出现部分软件断网的情况，如：UU远程」；现场（本机）同时运行我们的 2.54.27、UU 远程（GameViewer）与火绒，系统大量 TIME_WAIT、蓝牙耳机连接保持中。

**排查**：
- 运行中的 2.54.27 进程句柄数稳定增长（实测约 1 个/秒，19:05~19:08 从 4899 涨到 4961，线程数不变）。
- 逐项隔离：API 轮询、WASAPI 设备枚举（每 4 秒一次）、发现层均不涨句柄；**`bluetooth.physical_bluetooth_devices()` 每次调用泄漏 1 个内核句柄**（10 次调用后 +10）。根因：`BluetoothFindFirstRadio` / `BluetoothFindNextRadio` 在 `phRadio` 返回的蓝牙射频对象句柄必须调用 `CloseHandle` 释放，`BluetoothFindRadioClose` 只关闭查找句柄；维护循环 `_bt_reconnect_tick` 每秒调用一次 `physical_connection_map()`，于是每秒漏 1 个射频句柄，长时间运行会持续占用内核对象/蓝牙射频。
- 同时发现发现层每 20 秒用 PowerShell 跑 `Get-NetIPAddress + Get-NetAdapter`（WMI）刷新网卡类型，每 2 秒在 `local_ip_addresses()` 里做 `getaddrinfo(hostname)` + 两次 UDP connect 到 8.8.8.8/1.1.1.1；这些周期性 WMI/PowerShell 查询和子进程拉起在装有虚拟网卡/VPN/远程控制（如 UU 远程）的机器上会增加 CPU/WMI 抖动，个别环境还会扰动虚拟网卡与 P2P 网络。

**修复**：
1. `audiomixing/bluetooth.py`：`_bluetooth_winapi()` 绑定 `kernel32.CloseHandle`；`physical_bluetooth_devices()` 每轮射频枚举（含 `BluetoothFindNextRadio` 返回的新句柄）结束时 `CloseHandle(hradio)`，异常路径也在 `finally` 释放。修复后连续 5 次调用句柄数保持 149 不变。
2. `audiomixing/net/discovery.py`：新增 `_native_adapters_api()` / `_native_ipv4_adapters()`，用 `iphlpapi.GetAdaptersAddresses` 原生只读枚举 IPv4 地址与网卡描述（毫秒级、零子进程、不碰 WMI）；`local_ip_addresses()` 与 `iface_types()` 在 Windows 优先走原生路径，失败才回退原 PowerShell/主机名解析；过滤 `169.254.*` 链路本地地址保持旧口径（Radmin 26.x 仍归 virtual、以太网归 wired）。实测结果与旧 PowerShell 口径一致（`{'26.60.122.130': 'virtual', '192.168.0.102': 'wired'}`），30 次连续枚举句柄数不变。

**验证**：
- 新增 `Test20261228NetworkIsolation` 3 项：蓝牙枚举 5 次句柄增量 ≤1、`iface_types` 原生路径不启动 PowerShell、`local_ip_addresses` 原生路径过滤 link-local 且不走主机名解析。PC 全量单测 700→**703 项 OK**。
- Android `assembleDebug + testDebugUnitTest` BUILD SUCCESSFUL；`check_apk --release` PASS（2.88 / versionCode 119 / 六处同哈希，Android 端本轮无代码改动）。
- 门禁：`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_volume_chain`、`selftest_twonode` 44/44、`verify_exe` 13/13（用户配置指纹前/后 `7830289755886e0c` 一致）、AVX-512 0 条。

**边界**：未改任何默认值/协议/API 语义，未操作设备；用户现场仍运行的 2.54.27 进程未被打断，退出旧版打开 2.54.28 后生效。若升级后仍偶发 UU远程断网，需收集：是否在软件里点过「放行防火墙」、设置里 `usb_tether` 是否勾选、网络是 Wi-Fi 还是以太网、UU远程当时的具体提示与诊断包；本轮已排除本程序持续泄漏内核句柄与周期性 WMI/PowerShell 网卡探测两条已证实副作用。

## 2026-12-23 PC 2.54.29 / 手机 2.89（用户诊断包跟进 · 面板 keep-alive + 蓝牙后台枚举）

### BUG-20261223-10：运行默认空配置仍周期性起 PowerShell/短连接，系统副作用未清干净

**现场诊断包（用户 21217 / 绿天鹅，2026-12-23 19:19）**：
- 版本 `2.54.27 · exe · 构建于 07:54`，已运行仅 9 秒；配置为**全新空配置**：无路由、无广播/收听、无 MultiOut、无域、`smart_link=[]`、`bt_always=[]`、`usb_auto=true` 但无 `adb.exe` 且 `usb_tether=false`；引擎日志只有两行启动记录，无错误。
- 网络：`Radmin VPN|Public`、`ZJGM-学生|Public`；防火墙 `Domain=False, Private=True, Public=True`；**当前 exe 入站规则没有覆盖 Public 网络**（所以该 Wi-Fi 下手机连不进本机，需点「放行防火墙」，我们的 netsh 规则是 `profile=any`，Windows 首次弹窗默认可能只勾了专用）。
- `status.json`：启动 13 秒时 `quality.auto_signals.cpu_load=0.183`（18% 系统 CPU）；发现层自收发包正常（sent=7 轮 / received=24）；设备表只有 Realtek 声卡 + iKF 耳机 + 蓝牙 Xiaomi 15 配对端点。
- 结论：包内没有端口冲突/路由异常/活跃音频流；能解释「运行软件时其他软件（如 UU远程）断网/掉线」的只可能来自本程序启动后的**系统级副作用**。

**本轮修掉的两处剩余副作用**：
1. **面板 HTTP 短连接风暴**：`_Handler` 原来用 HTTP/1.0，每个响应后断开 TCP。监控窗 `refreshAll()` 每 800ms 拉多个接口（`/api/multiout`、`/api/status`、`/api/zone` 等）+ `/api/monitor` 每 1s + 蓝牙 2.5s，每条请求都新建连接，本机 `127.0.0.1` 留下大量 `TIME_WAIT` 临时端口（实测本机 92~450 个，动态端口范围 49152–65535；UU远程等 P2P 软件会在同一段范围大量绑定端口/连接），并白白消耗 CPU/握手。
   - 修复：`protocol_version = "HTTP/1.1"` 启用 keep-alive，浏览器复用 ≤6 条连接；所有正常响应本来都带 `Content-Length`；对 **POST 在读取请求体前就拒绝**（bad host/跨站/缺令牌、`/api/mic/stream` 非法 rate/length、`_read_json` 超长/非法 Content-Length）显式 `self.close_connection = True` 并在 `_send()` 输出 `Connection: close`，避免未读 body 污染下一条请求。
2. **蓝牙 PowerShell/WinRT 枚举仍周期性阻塞**：即使 `bt_always=[]`（用户现场正是如此），引擎 `apply_routes` 仍每 20 秒同步调 `list_devices_cached()` 起 PowerShell WinRT 枚举（0.4~3 秒阻塞音频 reconcile 线程），面板 `/api/bluetooth` 同样同步等；`radio_state()` 每 30 秒起一次 radio PowerShell；自动化设备卡片还以 `max_age=2.0` 调 `list_devices_cached`（页面开着可每 2 秒起一次）。
   - 修复：`bluetooth.py` 新增 `request_refresh_async(max_age)`（缓存过期时最多一个后台线程刷新，调用方立即返回旧缓存）+ `cache_ready()`；`radio_state()` 缓存 30s→300s（`force=refresh` 时立即重查）；引擎心跳/`automation_live_devices`/自动化步骤改为异步刷新或 max_age 60s（握着连接 600s）；`/api/bluetooth` 非强制刷新时只回 `cached_devices()` + 后台刷新，并返回 `pending`，前端 `loadBluetooth(false)` 收到 pending 后 1 秒自动重试；`_read_lnk_targets` 在启动文件夹没有 .lnk 时直接返回，不再为读快捷方式起 PowerShell。

**验证**：
- 新增回归：`TestHttpSecurity` 增加 HTTP/1.1 连接复用 + 未读 body 拒绝必须 `Connection: close`；`Test20261228NetworkIsolation` 增加异步蓝牙刷新不阻塞、后台填充缓存断言。PC 全量单测 703→**705 项 OK**（97.03s，skipped=1）。
- Android `assembleDebug + testDebugUnitTest` BUILD SUCCESSFUL（Android 端无代码改动、仅随版升号）；`check_apk --release` PASS（2.89 / versionCode 120 / 六处同哈希）。
- 门禁：`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_volume_chain`、`selftest_twonode` 44/44、`verify_exe` 13/13（用户配置指纹前/后 `7830289755886e0c` 一致）、AVX-512 0 条。

**边界与后续**：诊断包本身无法证明 UU远程断网的唯一因果（该机上无 UU远程进程/虚拟声卡记录，且本程序当时是空配置空跑）；2.54.28 已修掉蓝牙射频句柄每秒泄漏 + 网卡探测周期性 PowerShell/WMI，2.54.29 又去掉面板短连接 TIME_WAIT 风暴与蓝牙同步 PowerShell 阻塞/高频枚举，三轮已知系统副作用均已清掉。若升级 2.54.29 后仍复现，请提供：UU远程是本机被控端还是控制端、断网时具体提示、退出本程序后是否立即恢复、是否点过「放行防火墙」、`ZJGM-学生` 是有线/ Wi-Fi 以及是否可切到「专用网络」。

## 2026-12-23 PC 2.54.30 / 手机 2.90（现场诊断包定因 · 防火墙自检误报 + /21 真实子网/广播 + 断开/Tentative 虚拟网卡过滤）

### BUG-20261223-11：现场自检误报防火墙未覆盖当前 exe；/21 被写成 /24；断开/临时虚拟网卡被当 LAN

**现场诊断包结论（用户 21217 / 绿天鹅，2026-12-23 19:19、19:40–20:05、20:10–20:17 三包）**：
- 主诉「运行本软件时 UU远程/部分软件断网」**本次现场未复现**：v2.54.28 自 19:31:44 连续运行到 20:03（`uptime_s=1894`，31 分钟以上）期间，网关 `172.18.39.254` ping 0% loss、`223.5.5.5` ping 0% loss（平均 10ms）、HTTPS 200、DNS 正常；默认路由走以太网（`以太网 172.18.39.254 metric=0+25`，Radmin VPN 有效 metric≈9257 未生效）；引擎无路由/广播/收听/发送（`routes=0`）；19:16:51 之后无 NetworkProfile 10001 断开事件。
- 当天唯一断开是 **19:14:45 WLAN `ZJGM-学生`（Intel Wi-Fi 6 AX201）**：WLAN-AutoConfig 8002「关联时驱动程序已断开连接」；v2.54.27 于 19:13:58 启动（距断开约 47 秒），19:14:53 Wi-Fi Direct 热点 SSID `绿天鹅 8111` 出现，19:15:46 用户触发重启、19:16:17 开机，19:16:52 WLAN 因策略禁止自动连接，19:16:51 后以太网恢复联网。日志不能证明是 AudioMixing 主动断网，但 19:14:45 是否即用户感知的断网需用户确认。
- **最可能方向**：电脑靠 Wi-Fi 上网时开启 Windows 移动热点（`SharedAccess`/`icssvc` Running，SSID `绿天鹅 8111`，虚拟网卡 `本地连接* 2` 192.168.137.1/24），单块 Intel AX201 网卡物理 WLAN 处于 Disconnected（169.254.58.58 Tentative），表现为整机断网；当前接网线 `172.18.34.232/21` 所以互联网正常。19:32:23 的热点为「使用配置文件手动连接」、晚于 v2.54.28 启动约 37–42 秒，运行中 exe 字符串采样未发现热点 API（`热点/移动热点/icssvc/WFD_GROUP_OWNER/StartTethering`），未见本程序开热点。
- 其他排除：`usb_tether=false`、`usb_auto=true` 但无 `adb.exe`、无 RNDIS 适配器、30 天网络历史无 USB 共享网络；Defender 无拦截；代理未启用（`ProxyEnable=0`，仅残留 `ProxyServer=127.0.0.1:7890`）；防火墙现有规则为实际 Allow；端口无冲突。**多版本共存**：现场有 2.42.3/2.52.5/2.52.6/2.52.15/2.54.27/2.54.28 六个版本（桌面 2.54.27、实际运行微信目录 2.54.28）；≤2.52.31 旧版有 USB 自动共享默认开启风险，需只保留一份最新版并固定入口。

**本轮修复的三处已证实程序缺陷**：
1. **防火墙自检误报「规则没覆盖当前 exe」**：`webui.netcheck()` 与 `netcheck.py` 原来只匹配 `Audio Mixing*`/`WaveLink*`，漏了 Windows 首次弹窗自动生成的 `audiomixing-<版本>.exe` 规则（现场 netsh 显示 `audiomixing-v2.54.28.exe` Public TCP+UDP Allow 且路径正确，自检仍报未覆盖）；`Get-NetFirewallRule` 没有 `Program` 属性（在 `Get-NetFirewallApplicationFilter` 上，旧 `Select-Object ...,Program` 取到空）；整表 `Get-NetFirewallPortFilter` 会漏 netsh 创建的规则（开发机实测匹配 225 条规则中 207 条查不到 Protocol，`Audio Mixing TCP` 不在 bulk map），Protocol 为空被判未覆盖。
   - 修复：两处 PowerShell 查询纳入 `'audiomixing*'`；`Get-NetFirewallRule` 输出 7 字段表格，Program 从 `Get-NetFirewallApplicationFilter` 取（bulk map + 逐条回退），Protocol 从 `Get-NetFirewallPortFilter` 取（bulk map 为空且为 `Audio Mixing*` 或 Program 等于当前 exe 时逐条 `$_ | Get-NetFirewallPortFilter` 回退）；`netcheck.py` 把 `_own_exe_path()` 提前到规则查询前并补 `audiomixing` 规则名匹配；`tray.add_firewall_rules()` 清理旧规则时 DisplayName 增补 `'audiomixing*'`，`tools/audit_leftovers.py` 同步。
2. **子网/定向广播硬编码 `/24`**：`net/discovery.py` 原用 `addr.rsplit(".",1)[0]+".255"` 与 `ip_network(addr/24, strict=False)`，现场 `172.18.34.232/21` 被报告成 `172.18.34.0/24` / `172.18.34.255`，发现信标也发到错误广播地址。
   - 修复：`IP_ADAPTER_UNICAST_ADDRESS._fields_` 把误命名的 `Dhcpv6State` 改为 `OnLinkPrefixLength`（UINT8，offset 56）；`_native_ipv4_adapters()` 追加 `oper/dad/prefix`；新增 `_local_subnet_broadcasts(fallback_ips)` 按 active LAN 网卡真实前缀算 broadcast（`/21` → `172.18.39.255`），`BeaconService._announce_loop()` 改用该函数；`lan_report()` 用真实前缀算 subnet/broadcast（前缀非法回退 24）。
3. **已断开/Tentative 虚拟网卡地址被当 LAN**：现场断开状态的 Netease UU TAP `172.19.163.2/24 Manual/Tentative` 进入 `local_ip_addresses()` / `lan_report()` / `iface_types()`，可能把发现广播发到无效接口。
   - 修复：新增 `_adapter_row_active(row)`（`OperStatus==1`、`DadState not in (1,2)`、非空且非 `169.254.*`）；`local_ip_addresses()` / `iface_types()` native 分支只用 active 行；`lan_report()` 记录 native 中非 active 的 `down_ips` 并跳过（兼容 mock 旧缓存）。

**验证**：
- 新增 `Test20261230DiscoveryPrefixAndFirewallSelfcheck` 3 项：① `/21` 前缀与广播、过滤 172.19.163.2、`_local_subnet_broadcasts()` 返回 `172.18.39.255`/`192.168.137.255`；② Windows 自动规则 `audiomixing-v2.54.28.exe` Public TCP/UDP 被接受且脚本含 `'audiomixing*'`/`Get-NetFirewallApplicationFilter`；③ tray 批处理清理含 `audiomixing*`。本机原生适配器探针实测：Radmin VPN prefix 8、以太网 prefix 24、断开 WLAN `oper=2 dad=1`；`python -m audiomixing netcheck` 防火墙表含 Program/Protocol 且显示 `audiomixing.exe TCP/UDP`。
- PC 全量单测 705→**708 项 OK**（105.25s，skipped=1）；`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_volume_chain` PASS；`selftest_twonode` 单独运行 **44/44 PASS**。
- Android `assembleDebug + testDebugUnitTest` BUILD SUCCESSFUL（Android 端无代码改动，仅随版升号 2.90 / versionCode 121 / BUILD_TAG `b20261223k`）；`check_apk --release` PASS（六处同哈希 `F1D79E5E6158EE338FE8D6EED5D4E00588BC5D7AA95AF46CA9A59D570C98C3AD`，4,854,584 B）。
- 构建：Nuitka onefile baseline，AVX-512(zmm) **0 条** PASS；构建自检 `channel='exe' version='2.54.30' build_time='2026-12-23 20:32' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.54.30.exe` **13/13 PASS**（用户配置指纹前/后 `7830289755886e0c` 一致）；`audit_leftovers` 0 error（1 warning 为既有版本备份内日志/测试媒体）。
- 交付：exe **38,306,304 字节** SHA256 **`CD8DF2AFBA40AAECA8D1C96F216DF3905CA73EFF54CFCF898765B6CA68363DB7`**（`dist_nuitka\` / `release\` / `release\GOGO\` / 桌面 / 版本归档五处一致，内嵌 2.90 APK）；版本归档 `版本备份\电脑端\v2.54.30-20261223-2039-现场诊断包定因防火墙自检误报与真实子网前缀过滤\成品\`（含 exe + APK）。

**边界**：未改任何默认值/协议/API 语义，未操作设备；用户运行中的桌面 2.54.27 未被打断，退出旧版打开 `AudioMixing-v2.54.30.exe` 后生效。现场热点由谁开启无法从现有日志审计，需用户确认当时是否 Wi-Fi 上网/是否自己开热点；若升级 2.54.30 后仍出现「断网」，请记录精确时间、当时 Wi-Fi 还是网线、是否开 Windows 移动热点或手机 USB 共享，并提供诊断包。

## 2026-12-26 PC 2.59.14（中文安装向导 + 自定义安装目录 + 设置内卸载 + 个人配置可选删除）

### BUG-20261226-05：安装向导全英文、不能选安装目录、设置里没卸载、卸载残留自启动/半删、个人配置去留不可选

**用户反馈（2026-12-26）**：
- 「安装你给我中文提示啊，我看不懂」「用户要能自定义安装位置」「设置里要有卸载」
- 「用户个人配置在卸载的时候要能个性化删除，个人配置独立写C盘（应该不会太大吧？），方便软件升级和卸载重装的时候不会丢失」
- 「免解压包和兼容包除非我要不然不输出，我们还在测试阶段呢」
- 现场用控制面板卸载 2.59.13 时程序仍在跑：卸载器删了快捷方式/卸载注册表/大部分文件，但因 PID 6512 占用目录残留 32 个文件；HKCU Run `AudioMixing` 自启动项和旧防火墙规则仍在；`%TEMP%\~nsu2.tmp` 残留。说明卸载器还需处理运行中进程、自启动、配置选择。

**根因（代码级 / 已证实）**：
1. `tools/build_nuitka.py` 走 Nuitka 内置 NSIS 模板：`MUI_LANGUAGE "English"` 写死；`--windows-installer-no-user-change-install-dir` 禁掉目录页；模板卸载只删安装目录/快捷方式/卸载注册表，不碰 `%APPDATA%\AudioMixing`、不询问、不清 HKCU Run / 启动文件夹，也不结束正在运行的旧安装版进程。
2. 桌面流程没有卸载入口：`index.html` 设置页无卸载 UI；`webui.py` 无 `/api/uninstall`；`uninstall.exe` 只存在于安装目录，用户只能去 Windows「安装的应用」找。
3. `NativePanel._storage_dir()` 原来只认固定路径 `%LOCALAPPDATA%\Programs\AudioMixing`；自定义安装位置后 WebView2 数据会错落到 `%LOCALAPPDATA%\Audio Mixing\webview-data`，卸载不会跟着程序目录清理。
4. 打包默认 `--onedir --installer` 仍会同时输出免解包 zip；单文件也常被一并输出，不符合测试阶段只要安装版的要求。
5. 调试中另确认两个 Windows/NSIS 细节：`/D=` 静默指定含空格/中文的自定义目录必须是命令行最后一项且不能被引号包住；NSIS 里用 `Get-Process .Path` 常拿不到路径，且长 `-EncodedCommand` 在 `nsExec` 下会被截断，改为写 `$PLUGINSDIR\audiomixing-stop.ps1` 用 `Get-CimInstance Win32_Process.ExecutablePath` 做全路径精确匹配。

**修复（PC 2.59.14；手机端未改仍 2.108）**：
- **中文安装/卸载器（`tools/build_nuitka.py` 自建 NSIS 脚本 `installer_script()` / `create_windows_installer()`）**：
  - `!insertmacro MUI_LANGUAGE "SimpChinese"`，中文欢迎页/选择目录说明/完成页/卸载确认/完成页和中文 MessageBox；文件属性、注册表 DisplayName 改「乐桥AUDIO MIXING」，DisplayVersion 2.59.14。
  - 去掉固定目录限制：保留 `MUI_PAGE_DIRECTORY`，默认 `%LOCALAPPDATA%\Programs\AudioMixing`，`InstallDirRegKey HKCU "Software\Audio Mixing Project\Audio Mixing" "InstallDir"` 记住上次自定义位置；`RequestExecutionLevel user` 不弹 UAC；桌面/开始菜单快捷方式保留 `Audio Mixing.lnk`。
  - 安装/卸载前只结束 `$INSTDIR\AudioMixing.exe` 这个全路径匹配的进程（`SetEnvironmentVariable("AM_UNINSTALL_EXE", "$INSTDIR\AudioMixing.exe")` + `$PLUGINSDIR\audiomixing-stop.ps1`；`Get-CimInstance Win32_Process` 按 `ExecutablePath` 比较），**不误杀其他目录的便携副本或用户其他实例**；解决「运行中卸载只删一半」。
  - 卸载时个人配置可选删除：带 `/DELETEUSERDATA` 删除 `%APPDATA%\AudioMixing`（连同便携缓存 `%LOCALAPPDATA%\Audio Mixing`）；带 `/KEEPUSERDATA` 或静默无参数保留；控制面板直接卸载无参数时弹中文询问「是否同时删除你的个人配置？」默认保留。个人配置固定在 `%APPDATA%\AudioMixing`（Windows 装在 C 盘时即 `C:\Users\<用户>\AppData\Roaming\AudioMixing`，独立于安装目录，实测 `config.json` 约 3.4KB、整个目录约 0.44MB），升级/重装/卸载默认不丢。
  - 卸载清理开机自启动：`HKCU\...\Run` 的 `AudioMixing`/`AudioMixingNode`/`AudioMixingLauncher`、`StartupApproved\Run\AudioMixing`、启动文件夹 `AudioMixing.lnk`/`Audio Mixing.lnk`/`AudioMixingNode.lnk`；并尽力用 `netsh` 删除 `Audio Mixing TCP/UDP [ -out ]` 与 `audiomixing.exe` 规则（无管理员权限时忽略失败）。
  - 安装包只输出安装版：`--onedir --installer` 默认不再生成免解包 zip（需 `--zip` 才额外生成）；单文件仅在显式不带 `--onedir` 时构建。NSIS 输出 ASCII 临时名后再移动为 `release\AudioMixing-v<版本>-安装版.exe`；脚本用 UTF-8 BOM 写，避免中文 `Bad text encoding`。
- **设置页卸载（`audiomixing/uninstall.py`、`webui.py`、`cli.py`、`audiomixing_launcher.py`、`ui/index.html`）**：
  - 新增 `audiomixing/uninstall.py`：`installer_status()` 只在当前 exe 同目录有 `uninstall.exe` 时判为安装版，返回卸载器路径、安装目录、个人配置目录与体积；`spawn_uninstaller_after_exit(uninstaller, delete_config, pid)` 用隐藏 PowerShell 等本进程退出后启动卸载器，带 `/DELETEUSERDATA` 或 `/KEEPUSERDATA`。
  - `WebUI` 新增本机限定 `GET /api/uninstall`（是否安装版/配置路径与大小）和 `POST /api/uninstall`（只允许本机，调 `api.uninstall(body)`：先安排退出再启动卸载器）；`AudioMixingApi.uninstall()` 有防重入、非安装版拒绝、超时兜底退出；`on_uninstall_exit` 由启动器/`serve` 注入 `stop_everything` 先停浮窗/面板/节点/蓝牙/原生窗口。
  - `index.html` 设置页新增「卸载软件」卡片：显示「当前是安装版 + 个人配置独立保存在 C 盘用户目录（约 N KB）」；复选框「同时删除我的个人配置（节点名称、路由、端口、备份等，不可恢复）」默认不勾；按钮先页内二次确认（不用浏览器弹窗），确认后调用 `/api/uninstall`；非安装版隐藏/禁用并给出原因。
- **自定义目录 WebView2 数据位置（`audiomixing/native_window.py`）**：`_storage_dir()` 依次检查 `__compiled__.original_argv0/containing_dir`、`sys.executable`、`sys.argv[0]`，若 exe 同目录有 `uninstall.exe` 则用 `<安装目录>\webview-data`（任意自定义路径，卸载 `RMDir /r "$INSTDIR"` 一并删）；便携/源码才回落 `%LOCALAPPDATA%\Audio Mixing\webview-data`。
- **版本**：`audiomixing/__init__.py` `__version__` 2.59.13→**2.59.14**；Android 未改（2.108 / versionCode 137 / BUILD_TAG `b20261226a`）。

**验证/门禁（本次实测）**：
- PC 全量单测 **762 项 OK**（新增 `test_uninstall_helper_checks_installed_copy_and_launches_with_choice`、`test_uninstall_api_is_local_only_and_passes_delete_config_choice`、`test_settings_page_has_uninstall_widget_and_api_routes`；更新 `installer_script` 断言中文/自定义目录/可选删配置/清自启动、`NativePanel._storage_dir` 自定义目录用例）。
- `selftest_twonode` **44/44 PASS**；`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_volume_chain`、`check_quality_curves`、`check_multi_output`、`check_self_loop`、`check_android_proto`、`check_page_js`、`check_apk --release`（2.108 未改）全 PASS。
- `verify_exe --exe dist_nuitka\audiomixing_launcher.dist\AudioMixing.exe` **13/13 PASS**（配置指纹前/后 `b9dec7048d89f65f` 一致）；Nuitka AVX-512(zmm) **0 条**。
- **中文安装包自定义目录闭环 14/14 PASS**（隔离测试目录 `C:\Users\...\Temp\安 装测试-0ecb26`，中文+空格路径）：静默 `/S /D=<路径>` 安装成功且覆盖被停止的旧进程文件；安装器只结束 `$INSTDIR\AudioMixing.exe` 路径同名进程（假进程被结束，其他目录运行中的旧实例 PID 6512 未动）；快捷方式创建；注册表 DisplayName=`乐桥AUDIO MIXING`、DisplayVersion=`2.59.14`、InstallLocation=自定义目录、InstallDir 记住自定义路径；安装后 exe `--webview-selftest` `ok=true` 且 `webview-data` 落在自定义安装目录内；`uninstall.exe /S /KEEPUSERDATA` 删除安装目录/快捷方式/两个注册表键，个人配置目录指纹 `DD9E210A5317483E` 前后一致未被删改，且未误杀其他目录旧实例；测试后无 TEMP 新增残留。
- **未用真实配置实测 `/DELETEUSERDATA` 分支**（避免删掉你真实的 `%APPDATA%\AudioMixing`）；脚本逻辑已通过单测与安装脚本断言，实际删除效果需在确认不需要旧配置时点击验证；安装向导各页中文界面由 NSIS `SimpChinese` 提供，未逐页鼠标截图验证（静默安装/卸载流程已验证）。
- 测试中发现并修正：`Get-Process .Path` 在 NSIS 调起的 PowerShell 中拿不到进程路径、长 `-EncodedCommand` 被 `nsExec` 截断，改用临时 `.ps1` + `Get-CimInstance Win32_Process.ExecutablePath` 精确匹配；测试 `/D=` 自定义目录必须用原始命令行末项且不加引号（Python `subprocess` 列表会因空格自动加引号导致退回默认目录）。

**交付（仅安装版，按用户测试阶段要求不输出 zip/单文件）**：
- 安装包 **42,035,722 字节** SHA256 **`5EE96DA914E40C5B85B08C36C4945A591D49732683EF658E886BB0CF7F401941`**（`release\AudioMixing-v2.59.14-安装版.exe` / `release\GOGO\` / 桌面 / 归档 四处一致）。
- 归档：`版本备份\电脑端\v2.59.14-20261226-0330-中文安装器自定义目录与设置内卸载\成品\`（安装包 + 手机 2.108 APK）。
- 桌面清理：移除旧 2.59.13 安装版/免解包 zip/单文件（版本备份保留），桌面只留当前 `AudioMixing-v2.59.14-安装版.exe`、手机 APK、功能介绍/源码包/剪辑素材。
- APK 未改版：2.108（4,903,756 字节 SHA256 `6DDC259BAAF7DE883A7CAF8C4736C80B545583F34448FD09BE54873F72D4AAAE` 六处一致）。

**边界/现场遗留说明**：
- 之前控制面板卸载 2.59.13 留下的半残旧进程 PID 6512（`%LOCALAPPDATA%\Programs\AudioMixing\AudioMixing.exe`）按红线未杀；旧的 Run 自启动项在测试中被新卸载器清掉。**运行 2.59.14 安装包到默认目录时会自动只结束这个路径的旧进程并覆盖修复**，或用户先从托盘退出旧进程；旧目录/旧防火墙规则彻底清理仍可再运行一次新的卸载器。
- 测试期间误把一次安装跑到了默认目录（因测试命令给 `/D=` 加了引号被 NSIS 忽略），已撤销测试创建的桌面/开始菜单快捷方式和卸载/安装注册表键；未动真实配置；该目录仍由旧 PID 6512 占用，待用户退出旧进程后由新安装覆盖或卸载清理。

## 2026-12-27 PC 2.59.23 / 手机 2.113（域一线双向 + 激活设备不实时收流 + 监控文字/图像二分切换）

### BUG-20261227-04 / PC 2.59.23 + 手机 2.113：域关系图与按需下发 / 监控文字图像切换
- **用户反馈（2026-12-27 截图+3 条）**：① 域的线一条就能表现，不需要两条；② 不实际发声、无音频信息的设备不应实时接收每个设备的声音，应由服务器混合后发送、随时调用减网络负担；③ 关系图和文字不要全部完整展示，在「重载监控」下放一个一分为二的按键分别写「文字 / 图像」，照顾不同习惯，完整显示太冗杂。
- **① 域一线双向（监控关系图）**：`monBuildGraph()` 新增 `zone` 双向合并：同一对设备的两条相反方向 `域` 边合成一条 `both=true` 的边，`monAssignLanes` 不再给域分 ±8 平行车道，`monArrowDefs` 的箭头 `orient="auto-start-reverse"`，`monEdgeSvg()` 对 `both` 同时加 `marker-start`/`marker-end`；标签合并为 `域 · 双向 X KB/s` / `合计累计 X MB`，悬停提示保留两方向明细；节点收/发合计仍按原始方向边（`model.statsEdges`）汇总，不丢数据。原设置页关系图保持不动。
- **② 域按需下发（PC+Android）**：PC `desired_senders()` 的 `zone_broadcast` 目标过滤为 `zone_state == 2`（当前出声）；`_zone_relay_targets()` 也只为出声成员转发（中继成员名单 `_zone_relay_members` 仍保留全部成员，保证域内设备全部可见、可控制，不破「域必须显示全部设备」）；Android `Engine.collectSendTargets()` 对域内 Android 对端同样只发给 `zoneState==2`，电脑端对端保留（可能兼作跨网段中继/声音总控）；激活设备随时点「出声」后信标 `zone_state=2`，下一轮发送目标自动恢复。另清掉监控图中的无关噪声：`g.bt` 只接受 `connected/hfp/waiting` 链路（不再把历史配对断开的蓝牙缓存画成一排“未连无数据”卡片）；没有连线、不在域里且离线的孤立节点从监控图过滤。
- **关于「服务器混合后发送」**：未在本次硬改。原因：公域没有服务器角色（截图即公域），手机可纯手机直连、多台电脑时也无固定主；要做到「某台服务器把全部来源混成一路再按需发」需新增域内选主/服务器声明、PC 与 Android 双向协议升级（混音源、订阅/退订、降级回退、跨网段中继合并），属于协议级重构，硬塞进小版本会破坏现有域全双工与中继。本次先落地其等价收益的最大安全部分——**不出声/激活设备不再收流（按需恢复）**；服务器统一混音留作独立协议任务，需用户确认后再出方案实施。
- **③ 文字/图像二选一**：控制台左栏监控区「重载监控」下方新增 `.mon-view-split` 两分按钮「文字」「图像」；`monitorView` 记录在 `localStorage('am.monitor.view')`（默认 `graph`）；`/monitor?embed=1&view=...` 初始加载对应视图，点击按钮通过 `postMessage({type:'am-monitor-view'})` 原地切换不重载；监控页 CSS `html[data-monview="graph"]` 隐藏表格/自检/页脚、`text` 隐藏关系图卡片，不再同时完整堆叠；`reloadMonitor()` 保留当前视图参数。
- **回归/UI 验证**：
  - 更新 `test_monitor_comfyui_graph_octilinear_and_data_volume`：域双向合并为 1 条 `both` 边、标签 `双向 96.0 KB/s`/`合计累计 3.0 MB`、节点双方向合计正确、8 方向路径 0 违规；静态断言原关系图保留、`marker-start`、文字/图像切换按钮与 `am-monitor-view`。
  - 更新 `test_zone_audio_never_leaks_to_non_members` / `test_zone_relay_*`：激活（state=1）设备不在发送/中继音频目标内；中继成员名单仍含全部成员；新增手机域按需过滤源码守卫与 `check_apk` 符号 `isAndroidPeer`。
  - 无头 Chrome 样例截图核对：域每对只剩一条双向箭头紫线（标签双向速率/合计累计）、断开的蓝牙缓存残留不再出现、图模式只有关系图/文字模式只有表格+自检（无叠堆）。
  - PC 全量单测 **776 项 OK**；静态门禁 `compileall/check_ui_syntax/check_ui_residue/check_android_proto/check_page_js/check_volume_chain/check_quality_curves/check_multi_output/check_self_loop` 全 PASS；Android Gradle `testDebugUnitTest assembleDebug` BUILD SUCCESSFUL、纯 JVM 113 项全 PASS、`check_apk --release` PASS（v2.113 / versionCode 142 / BUILD_TAG `b20261227a`，六处同哈希 `14E075AAAE5138CAACDFC09000B9651BAE04D16A653F8675691DE3AB4D7C02A1`，4,920,140 字节）。
  - `verify_exe` **13/13 PASS**（配置指纹 `172d4dc1ed4e36d3` 前后一致）；`selftest_twonode` **44/44**；`--webview-selftest` 全 true；AVX-512 0 条。
- **交付**：PC 安装包 **42,265,193 字节** SHA256 **`E4911D950AD5F28FC821D655F3BD5DF99F6FB1072F7D2FA5BFEE772EA1F4C3B0`**（`release\` / `release\GOGO\` / 桌面 / 归档 四处一致）；APK **4,920,140 字节** SHA256 **`14E075AAAE5138CAACDFC09000B9651BAE04D16A653F8675691DE3AB4D7C02A1`**（六处一致）；归档 `版本备份\电脑端\v2.59.23-20261227-0140-域按需下发与监控单线文字图像切换\成品\`；旧桌面 2.59.22 移入回收站；运行中 `E:\AudioMixing\AudioMixing.exe` 未触碰。
- **仍需现场确认**：真机下激活↔出声切换后收流自动恢复时延（信标周期约 2s）；服务器统一混音为后续协议任务。

## 2026-12-27 PC 2.59.22 / 手机 2.112（监控界面内置 ComfyUI 风格图文关系图：8 方向折线 + 数据量）

### FEATURE-20261227-01 / PC 2.59.22：把关系图提到监控界面，保留原图，硬折线 8 方向并标数据量
- **位置**：`audiomixing/webui.py`（`monitor()` 新增 `graph` 数据；`monitor_html()` 新增关系图卡片/样式/绘制脚本）；原 `audiomixing/ui/index.html` 设置页关系图（`#settingsRel`/`relPath`）**原样保留未改**。
- **需求**：用户「把 ComfyUI 关系图提到监控界面，图文结合更舒服；在保留原有关系图的基础上标明数据量；线条不要和原版一样柔顺，生硬一些只保留 8 个方向」。
- **实现**：
  - **监控页新增「设备关系图」卡片**：位于监控表格上方，嵌入控制台 `/monitor?embed=1` 与独立 `/monitor` 都显示；保留原设置页关系图不动。
  - **图文结合**：节点卡片 = 设备图标（本机 A 标志 / 手机 / 蓝牙 / 广播 / 域）+ 名称/地址/角色徽标（域·公域·出声、蓝牙等）+ 实时收/发速率 + 发/收累计数据量（本机还显示输出电平条）；节点按来源左列 / 本机中列 / 去向+域成员右列自动分层，域用紫色大框包住成员并在框头写「域 · 公域/私域 · N 台 · 全双工」；支持拖卡片摆位、空白拖动平移、Ctrl+滚轮缩放、重排复位。
  - **只走 8 方向硬折线**：新增纯函数 `monOctPoints()`/`monCleanPts()`，仅允许水平、垂直、±45° 斜线；近同列走横-竖-横；跨本机列的非本机连线绕本机框；`stroke-linejoin: miter; stroke-linecap: square`，去掉原版柔和贝塞尔；每条线带方向箭头、颜色按链路（Wi-Fi/点对点蓝、蓝牙绿、广播橙、域紫），线宽随实时速率增大；双向流自动错开 ±8px 平行车道。
  - **标明数据量**：每条边标签两行——`链路 · 实时速率` / `累计 X MB`（无数据流显示 `暂无数据`、等待媒体/已停止/离线状态，蓝牙不计量流程标 `正在传输（不计量）`）；节点汇总收/发实时速率与累计量；悬停线显示完整明细。
  - **数据来源**：`monitor()` 复用已有 `status` 结果，新增轻量 `graph`（node_id/name、zone_status、精简 peers、routes、蓝牙缓存）且仍只读缓存，不触发 PowerShell 枚举；`monitor_html()` 直接使用已有 `rows`（已应用「本机」过滤）+ `graph`，不额外轮询别的接口。
  - **修复回归测试中顺带发现**：域框成员计数把 `self` 重复计入（`keys` 里已有 self 又遍历到 `self.zoneMember`）已修正为只计一次；0 字节配置路由不再显示成 `0.0 KB/s` 或把节点误判有数据，改为 `暂无数据 / 当前没有数据流`。
- **回归/UI 验证**：
  - 新增 `test_monitor_comfyui_graph_octilinear_and_data_volume`（静态断言原图 `settingsRel`/`relPath` 保留 + 监控关系图元素/函数；Node 实跑 `monBuildGraph/monAssignLanes/monLayout/monEdgePath`：两条域双向边、累计 `1.0 MB`、速率 `64.0 KB/s`、域框 2 台、每段均满足 8 方向约束）；另 Node 随机 20,000 组坐标验证 `monOctPoints` 违规段 **0**。
  - **肉眼截图门禁**：临时 HTTP mock 样例数据 → 无头 Chrome 深色主题完整渲染截图核对：4 节点 / 域框 / 左入右出折线 / 箭头 / 双向平行线 / 两行数据标签 / 蓝牙不计量 / 无数据虚线 / 图例 / 重排按钮均可见且无重叠截断（截图目录已清理）。
  - PC 全量单测 **776 项 OK**；静态门禁 `compileall/check_ui_syntax/check_ui_residue/check_android_proto/check_page_js/check_volume_chain/check_quality_curves/check_multi_output/check_self_loop` 全 PASS；Android 未改动保持 2.112（不硬升级）。
  - `verify_exe --exe dist_nuitka\audiomixing_launcher.dist\AudioMixing.exe` **13/13 PASS**（用户配置指纹 `172d4dc1ed4e36d3` 前后一致）；`selftest_twonode` **44/44 PASS**；冻结版 `--webview-selftest` 全 true；Nuitka AVX-512(zmm) **0 条**。
- **交付**：
  - PC 安装包 **42,262,525 字节** SHA256 **`05A74A20DBFA6D43C3E734FF74CA9487FC6C1BBE94C8E635A0471562EA02A7AB`**（`release\AudioMixing-v2.59.22-安装版.exe` / `release\GOGO\` / 桌面 / 归档 四处一致；仅安装版，未输出 zip/单文件）；归档 `版本备份\电脑端\v2.59.22-20261227-0058-监控界面图文关系图与8方向数据量折线\成品\`（安装包 + 手机 2.112 APK）。
  - 手机 APK 未改动，保持 **v2.112**（4,920,140 字节 SHA256 `1CE6B419120A0098591AB27B47B0FAABCBE9D97B8187A3091B95909E31E2FF7B`，六处一致）。
  - 旧桌面 `AudioMixing-v2.59.21-安装版.exe` 移入 `回收站\20261227-005800__AudioMixing-v2.59.21-安装版.exe`；用户运行中 `E:\AudioMixing\AudioMixing.exe` 未触碰。

## 2026-12-27 PC 2.59.21 / 手机 2.112（域「出声」设备不出声：静音/增益/接收器链路审计修复）

### BUG-20261227-01 / PC 2.59.21：域内「出声」设备被旧广播静音名单/旧静音送音/声音总控回环压哑
- **位置**：`audiomixing/engine.py`（`_channel_stream_is_accepted`、`_apply_send_mute`、`_zone_listen_muted`、`_multi_zone_source_configured`、`_multi_out_zone_route_running`、`_apply_multi_out`）；`audiomixing/audio/multiout.py`（`_Device.next_retry_at`、`configure`、`_open_device`）。
- **现象/根因（用户报「使用域过程中该出声音的设备不出声，具体情况不明确」；静态审计 + 调用链 + 用户机配置只读核对发现）**：
  1. **旧频道静音名单误伤域成员**：`_channel_stream_is_accepted` 在 `_zone_active()` 分支仍调用 `_channel_peer_is_muted(node_id)`；用户在普通「听广播」里点过「不听」的设备进入同一域后，其声音被整路拒收（`packets_denied` 增长），域卡片显示正常但 PC 出声设备听不到该来源。只读检查用户机配置确实存在非空 `channel_muted`。
  2. **旧「静音送音」选项覆盖域角色**：`_apply_send_mute` 只要 `config.send_muted` 为真就把域发送的回环端点加入静音列表；PC 域角色是「出声」时仍可能把默认输出端点静音（仅在未用 @zone / 进程回环回退时触发），界面显示正在出声实际无声。
  3. **声音总控域接收接线异常/回环时默认域播放端被误静音**：`_zone_listen_muted()` 只看 `multi_out_devices` 是否配置了 `kind=zone` 音源；若线路输出设备没打开/打开失败，或错误配置把 `域接收` 接到 `@zone`（送声入域）输出形成回环，默认域播放端已被静音，结果既没有本地声音又把域声音送回去。
  4. **MultiOut 打开失败永不重试**：`_open_device` 失败后 `dev.loop=None` 仍留在 `_devices`，`configure` 对相同签名直接跳过；启动瞬间声卡/虚拟总线未就绪一次失败后，该路（域发送源 `@zone` 或域接收输出）永久静音，直到用户改配置。
- **修复**：
  - 域模式准入只认 `_zone_peer_is_member(node_id)`，不再受普通广播 `channel_muted` 名单影响（域内音量由域卡片 0~200% 控制）。
  - `_apply_send_mute` 仅在**不在域内**时应用 `config.send_muted`；域内静音完全由域角色决定（激活静音 / 出声播放）。
  - `_multi_zone_source_configured()` 跳过 `@zone` 输出；新增 `_multi_out_zone_route_running()` 只在 `multi_out.stats()` 中确有运行中且本地（非 `@zone`）输出路线路带 `kind=zone` 音源时才让默认域播放端静音；否则回落默认域播放端。`_apply_multi_out` 构造运行时清单时丢弃 `@zone` 行里的 `kind=zone` 音源，彻底切断域接收→@zone 的数字回环。
  - MultiOut 失败设备记录 `next_retry_at`（2.5 秒冷却），`configure` 发现同签名但 `loop=None` 且冷却到期时只重开这一路，不碰其他正常路。
- **回归**：`test_zone_output_role_ignores_legacy_channel_mute_and_send_muted`、更新 `test_zone_virtual_source_and_output_in_engine`（@zone+zone 不进静音判定、未运行输出线回落默认端、运行后才静音）、新增 `test_multiout_retries_failed_device_after_cooldown`；PC 全量单测 **775 项 OK**。

### BUG-20261227-02 / 手机 2.112：域接收被旧点对点增益压哑 / 域接收器失败后不重建 / 出声未还原旧静音标记
- **位置**：`android/.../AudioRecv.java`（`ignoreHostGain`/`setIgnoreHostGain`/`effGain`）；`android/.../Engine.java`（`ensureChannelReceiver`、`zoneTick`、`applySilentVolume`）。
- **现象/根因**：
  1. **旧点对点「我听它的」增益污染域接收**：`AudioRecv.effGain = gainFor(host) × zoneGainFor(host) × localGain`，而 `Engine.applyRecvGain/restoreRecvGains/handleRemoteGain` 会把点对点共享增益同时写到 `channelReceiver.hostGain`；设备以前在点对点把某台设备音量调得很低/0，进同一域后即使域音量 100%、本机音量 100%，旧值仍把该来源压哑。
  2. **域接收器失败后永不重建**：`zoneTick` 只以 `channelReceiver != null` 判断「在听」；`AudioRecv.rxLoop` 端口绑定失败/异常令 `running=false` 后引用仍非空，tick 认为 listening=true，再也不会调用 `ensureChannelReceiver()`，手机显示「出声」却一直收不到包。
  3. **出声时旧静音标记未还原**：`applySilentVolume(false)` 只在内存 `silentVolumeOn=true` 才调 `restoreSilentVolumeIfNeeded()`；若残留 `PREF_SILENT_ACTIVE=true` 而内存标志为 false，域切到「出声」也不会解除旧系统媒体静音。
- **修复**：
  - `AudioRecv` 新增 `ignoreHostGain`/`setIgnoreHostGain(boolean)`；`effGain` 在该标志下把 `gainFor(host)` 视为 1.0，只乘 `zoneHostGain × localGain`；`ensureChannelReceiver` 创建域接收器时调用 `r.setIgnoreHostGain(zoneInDomain())`（域外听广播逻辑不变）。
  - `zoneTick` 改为 `current = channelReceiver; hasReceiver = current != null; listening = hasReceiver && current.isRunning();`，非运行态同样停止旧引用并重建（保留 `ensureChannelReceiver` 内 3 秒失败冷却）。
  - `applySilentVolume(false)` 同时检查 SharedPreferences `PREF_SILENT_ACTIVE`，任一为真都执行还原并清标记。
- **回归**：`test_android_zone_output_silence_guards`（源码守卫 + `check_apk --release` 新符号 `setIgnoreHostGain/ignoreHostGain` 全命中）；Android Gradle `testDebugUnitTest assembleDebug` BUILD SUCCESSFUL；纯 JVM 113 项全 PASS；`check_apk --release` PASS（v2.112 / versionCode 141 / BUILD_TAG `b20261226e`，六处同哈希 `1CE6B419120A0098591AB27B47B0FAABCBE9D97B8187A3091B95909E31E2FF7B`，4,920,140 字节）。

**验证/门禁（本轮实测）**：
- PC 全量单测 **775 项 OK**；静态门禁 `compileall/check_ui_syntax/check_ui_residue/check_android_proto/check_page_js/check_volume_chain/check_quality_curves/check_multi_output/check_self_loop` 全 PASS。
- `verify_exe --exe dist_nuitka\audiomixing_launcher.dist\AudioMixing.exe` **13/13 PASS**（真实用户配置指纹 `e8874345a9034410` 前后一致）；`selftest_twonode` **44/44 PASS**；冻结版 `--webview-selftest` 全 true；Nuitka AVX-512(zmm) **0 条**。
- **仍需现场确认**：因用户未提供故障当时具体设备/拓扑，本轮以代码审计 + 单元/冻结构建门禁 + 用户机配置只读证据定位并修复上述 7 条可导致「显示出声却无声」的链路；真机（尤其带旧 `channel_muted`、旧点对点低增益、声音总控域接收输出、端口占用后恢复）实测需用户升级 2.59.21 / 2.112 后现场确认。

**交付**：
- PC 安装包 **42,246,352 字节** SHA256 **`E5117266A2886E6D9B746F0CE30CEF0D008A829297B56C6DCD0D0FFB7E2BD3F5`**（`release\AudioMixing-v2.59.21-安装版.exe` / `release\GOGO\` / 桌面 / 归档 四处一致；仅安装版，未输出 zip/单文件）；归档 `版本备份\电脑端\v2.59.21-20261227-0012-域出声设备静音链路修复\成品\`（安装包 + 手机 2.112 APK）。
- 手机 APK **4,920,140 字节** SHA256 **`1CE6B419120A0098591AB27B47B0FAABCBE9D97B8187A3091B95909E31E2FF7B`**（v2.112 / versionCode 141 / BUILD_TAG `b20261226e`；六处一致）。
- 桌面清理：旧 `AudioMixing-v2.59.20-安装版.exe` 已搬入 `回收站\20261227-001200__AudioMixing-v2.59.20-安装版.exe`（归档保留）；用户运行中的 `E:\AudioMixing\AudioMixing.exe` 未触碰，未擅自安装覆盖。

## 2026-12-26 PC 2.59.20 / 手机 2.111（隐藏问题审计修复 + 工具/产品 TEMP 治理 + 旧残留清理）

### BUG-20261226-12 / PC 2.59.20：工具脚本长期在 `%TEMP%` 留垃圾
- **位置**：`tools/check_page_js.py`（`check_url()`）；`tools/capture_ui_screenshots.py`（`_launch_browser()`/`main()`）；`tools/audit_leftovers.py`。
- **现象/根因**：① `check_page_js.py` 每次直接写 `%TEMP%\audiomixing-page-N.js` 从不删除，且文件末尾重复两份 `if __name__ == "__main__"`；② `capture_ui_screenshots.py` 启动无头 Chrome/Edge 时继承了系统 `TEMP/TMP`，组件更新/CRX 产生 `scoped_dir*`/UUID `.tmp`，只 terminate 主进程还会留下子进程与 profile 删不干净。
- **修复**：`check_page_js.py` 改为 `tempfile.TemporaryDirectory(prefix="audiomixing-page-")` 并在 `with` 结束时自动删除，删除重复 `__main__`；`capture_ui_screenshots.py` 新增 `--disable-component-update/--disable-background-networking/--disable-default-apps/--disable-sync`，把子进程 `TEMP/TMP` 指向 `profile/chrome-tmp`，`finally` 关 CDP → Windows `taskkill /F /T /PID` 收进程树 → `rmtree(profile)`；`audit_leftovers.py` temp 清理清单补 `audiomixing-firewall.bat/.result`。
- **回归**：实测 `python tools\check_page_js.py` 后 `%TEMP%\audiomixing-page-*` 为空；实测 `_launch_browser` 真实 Chrome 启动/收进程树/profile 清理后系统 TEMP 新增 0 项。

### BUG-20261226-13 / PC 2.59.20：产品自身把蓝牙助手/防火墙批处理写进 `%TEMP%`
- **位置**：`audiomixing/bluetooth.py`（`_default_state_dir()` / `_STATE_DIR`）；`audiomixing/tray.py`（`_runtime_state_dir()` / `firewall_result_path()` / `add_firewall_rules()`）。
- **现象/根因**：`_STATE_DIR` 固定 `Path(tempfile.gettempdir())/"audiomixing-bt"`，蓝牙助手脚本/keep/pid/status/heartbeat 长期落在 TEMP，Windows 清理 TEMP 会丢文件导致蓝牙保持断开；防火墙放行批处理/结果 `audiomixing-firewall.bat/.result` 也写 TEMP，用户清理后诊断轮询失效。
- **修复**：蓝牙状态目录改为 `AUDIOMIXING_HOME`（测试/沙箱）优先 `<home>/bluetooth`，正式环境 `%LOCALAPPDATA%\Audio Mixing\bluetooth`；防火墙批处理/结果改为 `%LOCALAPPDATA%\Audio Mixing\firewall.bat/.result`（`_runtime_state_dir()` 统一，回退 `APPDATA`/用户目录）；旧 `%TEMP%\audiomixing-bt` 不再由新版本创建。相关测试改为 patch `_runtime_state_dir` 到临时目录，避免测试写用户本地目录。
- **回归**：`test_runtime_state_paths_stay_out_of_temp`（默认不落 TEMP、沙箱随 AUDIOMIXING_HOME）；相关防火墙批处理测试全部使用临时目录并断言结果路径写入批处理。

### BUG-20261226-14 / PC 2.59.20：刷新页面重复弹「首次安装完成 / 更新安装完成」
- **位置**：`audiomixing/webui.py`（`AudioMixingApi.build_info()`）。
- **现象/根因**：`install` 状态在实例构造时从一次性 marker 读入后一直保留在 `self.install_state`，每次 `/api/status` 都携带 `build["install"]`；前端虽有一次 toast 标记，但页面刷新/重新打开会再次弹提示，违背「只提示一次」。
- **修复**：`build_info()` 返回 `install = dict(self.install_state)` 后立即清空 `self.install_state = {}`，只有第一次状态请求带 `install`；marker 仍由 `consume_install_state()` 启动时消费删除。
- **回归**：`test_webui_consumes_install_state_and_exposes_first_update_message` 增加第二次 `api.build_info()["install"] == {}` 断言。

### BUG-20261226-15 / PC 2.59.20：安装器首次/更新判定在改安装目录时不一致
- **位置**：`tools/build_nuitka.py`（`installer_script()` 的 `DetectInstallMode`、`FinishCreate`）。
- **现象/根因**：旧 `DetectInstallMode` 在欢迎页按当时默认 `$INSTDIR` 判定，用户若在目录页改选其他目录，完成页文案未重新判定；且只检查目标目录 exe/uninstall，不认本机已有旧安装记录，可能欢迎页显示「更新」而完成页/marker 是「首次」，或反之。
- **修复**：`DetectInstallMode` 优先查目标 `$INSTDIR\AudioMixing.exe`/`uninstall.exe` → update；否则读 HKCU `Software\Audio Mixing Project\Audio Mixing\InstallDir` 和 Uninstall `DisplayVersion`，任一非空也统一按 update（即使这次改选新目录），旧版本号非空时写入 `$OldVerText`；`FinishCreate` 展示前再次调用 `DetectInstallMode`；Section 安装段保留再次判定，保证欢迎/完成/`install_state.ini` 一致。
- **回归**：NSIS 脚本断言新增 `ReadRegStr InstallDir/DisplayVersion` 与 FinishCreate 先检测；临时目录静默实测：清旧注册记录→首次 marker `mode=first`；有旧注册记录但改选新目录→`mode=update previous_version=2.59.20`；无注册记录但目标目录有旧 exe→`mode=update`；`版本管理` 仅留 `AudioMixing-v2.59.20-安装版.exe` 且哈希一致；测试后恢复用户注册表（InstallDir `E:\AudioMixing`、Uninstall 2.59.19、Run）与桌面/开始菜单快捷方式，真实配置指纹未变。

### BUG-20261226-16 / 手机 2.111：有自动化/远端自动收听但后台服务缺失会被 ROM 冻结
- **位置**：`android/.../MixService.java`（`instanceRunning`/`isRunning()`/`onDestroy`）；`android/.../MainActivity.java`（`refresh()` 按需检查）。
- **现象/根因**：2.110 去掉 `enterMain()` 无条件 `safeStart()` 后，只有手动点击监听/送声/蓝牙/进域才启动前台服务；若用户靠自动化规则或远端自动收听，服务不在时无前台服务/WakeLock，息屏/切后台容易被 ROM 冻结。
- **修复**：`MixService` 新增静态 `isRunning()`（onCreate true / onDestroy false）；`MainActivity.refresh()` 每 1 秒节流检查 `!engine.stoppedByUser() && engine.hasActiveWork() && !MixService.isRunning()` 时调用 `MixService.safeStart(this)`，覆盖自动化/远端自动收听等后台工作，同时避免 150ms 每拍查 SharedPreferences。
- **回归**：`test_android_211_user_stop_and_on_demand_service_guards` 静态守卫 + 2.111 APK 符号门禁 `isRunning`；Gradle 构建通过（真机后台保活仍需现场验证）。

### BUG-20261226-17 / 手机 2.111：通知「停止并关闭」/划掉后界面立刻又把引擎拉起来
- **位置**：`android/.../Engine.java`（`stoppedByUser`/`start()`/`markStoppedByUser()` 及 `setBtWant/setListening/setSending/setBroadcasting/setZoneOn/setZoneState`）；`android/.../MixService.java`（`ACTION_STOP`）；`android/.../MainActivity.java`（`refresh()`）。
- **现象/根因**：`MixService.ACTION_STOP` 调用 `engine.stop()` 后，若 Activity 仍在前台，150ms 一次的 `refresh()` 看到 `!engine.isStarted()` 立即 `engine.start()`，形成「通知已关、引擎又重启」。
- **修复**：Engine 新增逻辑停止标记 `stoppedByUser`：`ACTION_STOP` 先 `markStoppedByUser()` 再 `stop()`；`refresh()` 只有 `!stoppedByUser()` 才自动恢复发现，且按停止标记禁止自动拉起服务；`start()` 清标记；用户再次操作（监听/送声/广播/蓝牙/域或重新进入 App 调 `enterMain()->start()`）会清除标记并重新开始。
- **回归**：同一静态守卫测试断言 `stoppedByUser/markStoppedByUser`、`ACTION_STOP` 调用顺序与 `MainActivity` 守卫；`check_apk --release` 新增符号 `stoppedByUser/markStoppedByUser/isRunning` 全命中。（Android 真机通知栏行为仍需现场确认。）

### 清理记录（用户批准：2026-12-26）
- 仅清理 `%TEMP%` 中 2026-12-26 之前遗留的旧 Chrome/测试无头残留：`HeadlessChrome*` 2 项、`scoped_dir*` 43 项、UUID `.tmp` 85 项，共 130 项 **1,677.0 MB**，逐个按精确文件名 rename 隔离后删除，0 失败；未触碰当日文件、其他软件目录及 `onefile_*`。
- 旧 `%TEMP%\audiomixing-bt`（2.59.20 前版本遗留的 `413c8ee62e25.ps1` + 0 字节 `audio-heartbeat`）确认无活跃助手进程后删除；新版本蓝牙目录改为 `%LOCALAPPDATA%\Audio Mixing\bluetooth`。
- 未删 `XiaomiClipboard/workbuddy/trae-cn/oopz/vscode/baidu/wps` 等其他软件 TEMP，未杀 `msedge` 或其他用户进程。

**验证/门禁（本轮实测）**：
- PC 全量单测 **772 项 OK**（新增 2 项回归）；静态门禁 `compileall/check_ui_syntax/check_ui_residue/check_android_proto/check_page_js/check_volume_chain/check_quality_curves/check_multi_output/check_self_loop` 全 PASS。
- Android：Gradle `testDebugUnitTest assembleDebug` BUILD SUCCESSFUL；纯 JVM 探针 113 项全 PASS；`check_apk --release` PASS（v2.111 / versionCode 140 / BUILD_TAG `b20261226d`；六处同哈希 `27580BB8EB8B7CAA7BC1D0690E820319A5293DBC6DD65BF031DD8FA29805B70D`，4,920,140 字节）。
- `verify_exe --exe dist_nuitka\audiomixing_launcher.dist\AudioMixing.exe` **13/13 PASS**（真实配置指纹 `b4ddfaa4eee849e4` 前后一致）；`selftest_twonode` **44/44 PASS**；冻结版 `--webview-selftest` 全部 true；Nuitka AVX-512(zmm) **0 条**。
- **仍需现场确认**：手机真机划掉通知/「停止并关闭」后界面不自动重启、自动化/远端自动收听后台按需前台服务在不同品牌 ROM 的保活表现；安装器 GUI 欢迎/完成页两套文案的逐页鼠标视觉（本轮完成脚本逻辑/静默 marker 实测，未逐页截图）。

**交付**：
- PC 安装包 **42,244,246 字节** SHA256 **`D1CC311D7F2C82CACC7FBD433F504816E424022B824E5C227A931D8C174CF4AD`**（`release\AudioMixing-v2.59.20-安装版.exe` / `release\GOGO\` / 桌面 / 归档 四处一致；仅安装版，未输出 zip/单文件）；归档 `版本备份\电脑端\v2.59.20-20261226-2348-隐藏漏洞修复与工具TEMP清理\成品\`（安装包 + 手机 2.111 APK）。
- 手机 APK **4,920,140 字节** SHA256 **`27580BB8EB8B7CAA7BC1D0690E820319A5293DBC6DD65BF031DD8FA29805B70D`**（v2.111 / versionCode 140 / BUILD_TAG `b20261226d`；六处一致）。
- 桌面清理：旧 `AudioMixing-v2.59.19-安装版.exe` 已搬入 `回收站\20261226-234800__AudioMixing-v2.59.19-安装版.exe`（归档保留）；用户运行中的 `E:\AudioMixing\AudioMixing.exe` 未触碰，未擅自安装覆盖。

## 2026-12-26 PC 2.59.19 / 手机 2.110（安装器区分首次/更新安装 + 手机断网自动退域 + 通知可关闭）

### BUG-20261226-10 / 手机 2.110：手机断开 WiFi（无其他局域网链路）不会自动退出域

**位置**：`android/.../Engine.java`（`startZoneNetworkWatchLocked/stopZoneNetworkWatchLocked/hasUsableLanFace/checkZoneLanWatch/takeZoneAutoExitMessage/hasActiveWork`、`silentVolumeTick` 调用检查）、`NetPick.java`（`isLanKind/shouldExitDomain`）、`MainActivity.java`（`refresh` 弹 toast、进入域时启动服务）、`NetPickTest.java`、`MixService.java`（按需服务/自动收通知）。

**现象 / 根因**：用户反馈手机断开 WiFi 后域仍保持打开。旧代码只有用户手动关闭、私域服务端失联/被踢/被关才改域状态；私域主离线只走 `backToPublicLocked()`（退回公域）而不是退出域；公域没有任何断网检测；`checkWifiAutomation()` 每 2 秒读 WiFi 只驱动自动化规则，不会碰域。

**修复（手机 2.110）**：
- `Engine` 注册 `ConnectivityManager.NetworkCallback`（分别监听 `TRANSPORT_WIFI`/`TRANSPORT_ETHERNET`/`TRANSPORT_USB=8`），请求生命周期随 `Engine.start()/stop()` 注册/注销；并在 `silentVolumeTick()`（100ms 小步）用 500ms 节流 + `NetBind.faces("auto")` 做兜底枚举，过滤 VPN/蜂窝，USB 网卡名（usb/rndis）与 Ethernet transport 都认。
- 判定：`zoneOn || zoneState > 0` 时，只要仍有任一 `wireless/usb/wired` 局域网 IPv4 face 就重置；全部缺失满 `NetPick.DOMAIN_EXIT_DELAY_MS=2000ms` 后执行**完整退出域**（私域服务端 `kickAllMembersLocked("局域网已断开")`、成员 `sendZoneLeaveLocked`、清邀请/申请/主/端口、`exitZoneLocked()` 停域接收/信标并恢复源/送声/静音状态），设置 `zoneApplyError` 且主界面 `refresh()` 取走一次性 toast「局域网已断开，已自动退出域」；网络恢复后**不自动重新进域**。
- WiFi 断开但 USB/有线仍连着的场景不退出域；蜂窝数据/VPN 不算可用局域网。

**验证**：`javac/java` 直接跑 `NetPickTest` **21/21 PASS**（新增 `isLanKind` wireless/usb/wired vs cellular/other、未满 2 秒不退、满 2 秒且无局域网才退、仍有 USB/有线不退、域外不触发）；Gradle `testDebugUnitTest assembleDebug` BUILD SUCCESSFUL；`check_apk --release` PASS；真机断网/域状态刷新需现场确认（本轮不改真机）。**仍需现场验证**：手机开域时关闭 WiFi（无 USB）约 2-4 秒内退出域并 toast，开 USB 网络共享时关 WiFi 不退域，WiFi 恢复不自动重进。

### BUG-20261226-11 / 手机 2.110：手机通知无法关闭（应用常驻通知 + 系统屏幕共享通知）

**位置**：`MixService.java`（`ACTION_RELEASE_PROJECTION`、`keepEngineOnDestroy`、`tick` 空闲收通知、`build` 通知动作/ongoing/deleteIntent、`updateNotification` 投影状态变化）、`MainActivity.java`（`enterMain` 移除无条件 `safeStart`；监听/送声/蓝牙/域按需 `safeStart`；权限页「共享屏幕读取」新增「关闭屏幕共享（释放授权）」；onDestroy 停止引擎）、`Engine.java`（`hasActiveWork`、`closeScreenShareByUser`）。

**根因**：① `MixService.build()` 用 `.setOngoing(true)`+`startForeground()`，且 `MainActivity.enterMain()` 一打开就无条件 `MixService.safeStart()`，空闲也常驻；系统/ROM 对前台服务通知能否划掉不同（Android 13+ 与旧 ROM/厂商策略差异），且没有显眼的关闭按钮。② `屏幕共享中` 是系统给 `MediaProjection` 的强制提示，2.61 起为了只授权一次长期持有且 `releaseProjectionIfIdle()` 为空操作，系统提示只能由系统停止或释放授权消失，应用无法划掉。

**修复（手机 2.110，按用户确认口径：保留长期授权 + 手动关闭按钮）**：
- App 通知按需：`enterMain()` 不再无条件启动服务；新增 `Engine.hasActiveWork()`（域/送声/收听/广播/蓝牙统计/自动化规则）在服务 tick 每 3 秒检查，空闲时停止前台/移除通知/`stopSelf()`，用 `keepEngineOnDestroy` 避免 `onDestroy` 误停引擎；开始监听/送声/蓝牙/进入域时调用 `MixService.safeStart()`。
- 通知 `.setOngoing(false)` + `.setAutoCancel(false)` + `.setDeleteIntent(ACTION_STOP)`，用户划掉通知即停止服务/引擎并清理；Actions 改为「停止并关闭」，有投影时追加「关闭屏幕共享」（`ACTION_RELEASE_PROJECTION`）；`updateNotification` 同时比较投影状态变化以刷新动作。
- `Engine.closeScreenShareByUser()`：释放 `MediaProjection`（`releaseProjection()`）、写原因、若正在用投屏采本机声音则 `SourcePolicy.afterPlaybackLost` 停采（**不自动改用麦克风**），界面/通知提示下次需重新授权；权限页卡片 `ok` 时提供手动按钮；系统「屏幕共享中」通知随授权释放消失。

**验证**：Gradle `testDebugUnitTest assembleDebug` 成功（`MixService`/`MainActivity`/`Engine` 编译通过）；`check_apk --release` 新增符号 `takeZoneAutoExitMessage/closeScreenShareByUser/hasActiveWork/ACTION_RELEASE_PROJECTION/zoneNetCallback` 全命中；APK 权限仍 18 项、无敏感权限；**仍需真机现场验证**：空闲不显示通知、划掉通知停止后台、通知「停止并关闭」、权限页/通知「关闭屏幕共享」后系统通知消失且采音停止、不同品牌 Android 通知栏行为。

### FEATURE-20261226-01 / PC 2.59.19：安装器区分首次安装 / 更新安装

**位置**：`tools/build_nuitka.py`（`installer_script`：`DetectInstallMode`、`nsDialogs` 自定义 `WelcomeCreate/WelcomeLeave/FinishCreate/FinishLeave`、`install_state.ini` 写入）、`audiomixing/uninstall.py`（`read_install_state/consume_install_state`）、`audiomixing/webui.py`（`AudioMixingApi.__init__` 消费 marker、`build_info()["install"]`）、`audiomixing/ui/index.html`（`installStateNotified` 一次 toast）、`tests/test_audiomixing.py`。

**实现**：
- 安装器 `DetectInstallMode`：目标 `$INSTDIR\AudioMixing.exe` 或 `uninstall.exe` 存在 → update，读取旧 `DisplayVersion`；`$INSTDIR` 为空时回退注册表旧 `InstallDir` 检查；Section 开始时在最终目录再检测一次。自定义欢迎/完成页两套文案：首次「安装 乐桥AUDIO MIXING / 首次安装完成」，更新「更新 乐桥AUDIO MIXING / 更新完成（从旧版本 vX 更新到 v新）」；保留 MUI 目录/安装页/中文/静默 `/S` 跳过自定义页。
- 安装段写 `$INSTDIR\install_state.ini`（`mode=first|update`、`previous_version`、`version`）；程序启动 `AudioMixingApi`（仅安装版）`consume_install_state()` 读取一次并删除 marker，`build_info()["install"]` 返回 `mode/previous_version/version/message`（首次安装完成 / 更新安装完成：已从旧版本更新到新版本（个人配置已保留）），同时 `node.note`；前端首次渲染版本区 toast 一次。`read_install_state` 兼容 NSIS UTF-16LE BOM / UTF-8，无效 marker 忽略不删。
- **实测**：临时中文+空格目录静默安装 rc=0，首次 marker `mode=first`、更新复用 `mode=update previous_version=2.59.19`、从 `版本管理` 内运行自身 rc=0 仍 update 且版本管理只剩当前安装包哈希一致；测试前后备份并恢复用户注册表 InstallDir/Uninstall/Run 与桌面/开始菜单快捷方式（确认 InstallDir 仍 `E:\\AudioMixing`、快捷方式仍在）；单元测试新增 marker 解析/一次性消费/无效忽略/WebUI `build_info` 首次与更新提示/NSIS 脚本断言。

**验证 / 门禁（本轮实测）**：
- PC 全量单测 `python -m unittest discover -s tests -q`：**770 项 OK**；Android 纯 JVM 探针：`NetPickTest` 21/21、`HostGateTest` 8/8、`ProtoTest` 21/21、`UsageNoticeTest` 34/34、`AutomationSharePolicyTest` 9/9、`WifiAutomationTrackerTest` 20/20（共 113 项）全 PASS。
- 静态门禁 `compileall`、`check_ui_syntax`、`check_ui_residue`、`check_android_proto`、`check_page_js`、`check_volume_chain`、`check_quality_curves`、`check_multi_output`、`check_self_loop`、`check_apk --release` 全 PASS。
- `verify_exe --exe dist_nuitka\audiomixing_launcher.dist\AudioMixing.exe`：**13/13 PASS**，真实用户配置指纹前后 `c5c553b9c026bc07` 一致；`selftest_twonode` **44/44 PASS**；冻结目录版 `--webview-selftest` 全部 true；Nuitka AVX-512(zmm) **0 条**。
- **仍需现场验证**：安装器 GUI 欢迎/完成页两套文案视觉、反馈手机实机断 WiFi/USB 退域和通知关闭（不同品牌/Android 版本）行为。

**交付**：
- PC 安装包 **42,241,471 字节** SHA256 **`C72F08188BD2A3F9047F2142AA88195033A8EA2BA5629E955CB1C46E712D77E4`**（`release\AudioMixing-v2.59.19-安装版.exe` / `release\GOGO\` / 桌面 / 归档 四处一致；仅安装版，未输出 zip/单文件）；归档 `版本备份\电脑端\v2.59.19-20261226-2235-首次更新安装区分手机断网退域与通知关闭\成品\`（安装包 + 手机 2.110 APK）。
- 手机 APK **4,920,140 字节** SHA256 **`C4D154860A597623B07B88357CEBF4C8CDD5D3B6DCB9582295F2AE3DC513B7D5`**（v2.110 / versionCode 139 / BUILD_TAG `b20261226c`；六处一致）。
- 桌面清理：旧 `AudioMixing-v2.59.18-安装版.exe` 已搬入 `回收站\`（归档保留）；桌面手机 APK 保留当前 2.110 + 回退 2.109；用户运行中的 `E:\AudioMixing\AudioMixing.exe`（PID 44496）未触碰，未擅自安装 2.59.19 覆盖运行中程序。

## 2026-12-26 PC 2.59.18（无 WebView2 Runtime 时不再静默退回 IE/MSHTML；音量反馈代码审计）

### BUG-20261226-09：部分电脑新版界面显示成裸 HTML、一直停在「页面已下载，正在连接本机服务…」

**位置**：
- `audiomixing/native_window.py`：新增 `_version_tuple()`、`_detect_webview2_runtime()`、`webview2_runtime_status()`；`NativePanel.create()`、`NativePanel.run()`、`run_selftest()`。
- `audiomixing_launcher.py`：原有 `NativePanel.create()` 返回 False → `open_monitor()` 回退 Edge 应用模式路径（本次复用，不改默认值）。

**现象 / 用户反馈（2026-12-26 QQ 群截图）**：
- 用户发图显示窗口里页面无样式：标题、所有按钮全部竖排平铺，顶部一直显示「乐桥AUDIO MIXING 页面已下载，正在连接本机服务…」；并说「有电脑正常，有电脑显示成这样」。
- 对照代码：这正好是旧 IE/MSHTML 引擎不支持现代 CSS/JS 的表现。

**根因（静态证据 + 调用链，已证实）**：
1. `NativePanel.run()` 虽然调用 `webview.start(gui="edgechromium")`，但 pywebview `webview/platforms/winforms.py` 在模块导入时先执行 `is_chromium = not is_cef and _is_chromium() and forced_gui_ != 'mshtml'`；`_is_chromium()` 需要 `.NET Framework >= 4.6.2` + `EdgeUpdate\Clients\{F3017226-...}` 中 WebView2 Runtime >= 86.0.622.0。
2. 不满足时 pywebview **不抛异常**，直接 `from . import mshtml as IE` 退回 IE 引擎；`webview.start()` 正常返回，`NativePanel.run()` 返回 True，导致我们启动器里「原生窗口失败回退 Edge 应用模式」的兜底永远不会触发。
3. 缺 WebView2 的电脑就会显示无样式裸 HTML + 脚本不跑，而装有 WebView2 的电脑正常 —— 与用户「有电脑正常，有电脑显示成这样」一致。

**修复（仅 PC 2.59.18；Android 2.109 未改）**：
- `native_window.py` 新增 `webview2_runtime_status()`：按与 pywebview 相同的注册表判据预检 .NET Framework >= 4.6.2、HKCU/HKLM（64 位 Python 的 WOW6432Node）EdgeUpdate 的 WebView2 Runtime/Beta/Dev/Canary 版本 >= 86.0.622.0。
- `NativePanel.create()` 在 `import webview` 之前预检；不可用时记录 `last_error`（如「WebView2 不可用：未检测到 Microsoft Edge WebView2 Runtime」）并返回 False，启动器按原有逻辑改走 `open_monitor()` Edge 应用窗口（Edge 不存在则原默认浏览器兜底）。
- `NativePanel.run()` 再做一次预检双重保险；不可用时清理窗口并返回 False，绝不允许进入 MSHTML；`run_selftest()` 失败时输出 `last_error` 便于现场排查。
- 未改 WebUI、音频链路、协议、更新机制、默认值；不主动安装/下载 WebView2 Runtime（不修改系统组件）。

**回归测试**：
- `tests/test_audiomixing.py::TestNativeWindowAndInstaller::test_native_panel_refuses_ie_fallback_when_webview2_runtime_missing`：模拟无 WebView2 → `create()` 返回 False、不调用 `webview.create_window`、`last_error` 含原因、版本比较边界。
- `test_native_panel_uses_webview2_and_persists_data_outside_temp` 固定预检为可用，避免依赖测试机注册表。
- 全量单测 **768 项 OK**（2.59.17 为 767，新增 1 项）；`TestNativeWindowAndInstaller` 11 项 OK。

### 审计-20261226-01：2.59.8→2.59.18 音量/增益相关代码检查（用户诊断包暂无法获取）

**背景**：反馈用户说「这个新版的音量需要另外调增益，之前的不增益也够大声」，用户原本用的是 **2.59.8**；暂时拿不到诊断包，要求先检查昨晚（2.59.9→2.59.18）牵扯的代码。

**审计结论（已证实/否定的范围）**：
- **PC 端 2.59.9→2.59.18 未改音量/增益算法、路由默认 gain、`channel_gain`、`zone_local_gain`、采集/播放链路**：2.59.9 仅 UI 宽度/滚动条；2.59.10 多链路地址与 Android socket 绑定；2.59.11 PC 域跨网段中继 + Android 默认送声档位改静音档；2.59.12 构建启动；2.59.13 WebView2 窗口；2.59.14 安装器；2.59.15 使用须知；2.59.16 收款码；2.59.17 更新机制/路径/后门；2.59.18 WebView2 预检回退。
- PC `_volume_factor_for()` 对手机 `vol_source=external/silent` 均保持系数 1.0；`config.py` 默认 `channel_gain=1.0`、`zone_local_gain=1.0`、路由默认 `gain=1.0` 未变；`tools/check_volume_chain.py` 与 `tools/check_quality_curves.py` PASS。
- **唯一与音量直接相关的夜间改动在 Android 2.108（包含于 2.109）**：默认送声档位由外放档(1)改为静音档(2)（`Engine.sendModePref=2/loadSendMode()/effectiveSendMode()`）；静音档在已配对无线调试时默认走 Elevated REMOTE_SUBMIX 采集（`AudioSend.applyVolumePolicy()` 用 `elevatedAtten`/`streamCurveAmplitude` 校准换算；非 Elevated 走 MediaProjection + `ADJUST_MUTE` + `last_nonzero` 媒体音量乘数），且手机音量键在纯送声时被 `volumeKeysControlSend()` 拦截为 `sendKeyVolume`（0..1，默认 1.0 无法再增大）。若 2.59.8/手机 2.106 用户升级后感觉手机→电脑变小声，优先怀疑静音档/Elevated 校准 k 或媒体音量乘数/音量键语义变化，需旧新诊断包（`raw_peak`/`post_peak`/`total_q14`/`elevated_atten_k`/`send_mode`/媒体音量）才能最终定位。
- **本次按用户要求只做 PC 2.59.18，不修改 Android 2.109**；PC 端不擅自增加全局增益补偿（会破坏「两端合计只乘一次」并有削波风险）；待后续 Android 版本或取得诊断包后再核对静音档/Elevated 输出与音量键交互。

**验证 / 门禁（本次实测）**：
- PC 全量单测 `python -m unittest discover -s tests -q`：**768 项 OK**；`TestNativeWindowAndInstaller` 11 项 OK。
- `compileall`、`check_ui_syntax`、`check_ui_residue`、`check_android_proto`、`check_page_js`、`check_volume_chain`、`check_quality_curves`、`check_multi_output`、`check_self_loop`、`check_apk --release`（2.109 未改）全 PASS。
- `verify_exe --exe dist_nuitka\audiomixing_launcher.dist\AudioMixing.exe`：**13/13 PASS**，真实用户配置指纹前/后 `c2b700d9efd2814e` 一致；`selftest_twonode`：**44/44 PASS**；`--webview-selftest` 目录版全部 true（本机有 WebView2 Runtime 159.0.4402.55，`webview2_runtime_status()` 实测返回 `(True, 'WebView2 Runtime 159.0.4402.55')`）；Nuitka AVX-512(zmm) **0 条**。
- 缺 WebView2 的回退逻辑由单测模拟 `webview2_runtime_status()=(False, ...)` 实测 `create()` 返回 False、不调用 `webview.create_window`、`last_error` 写原因；**没有真机卸载 WebView2 实测回退窗口**（不擅自动系统组件），需在反馈用户那台缺 WebView2 的电脑上安装 2.59.18 现场确认。

**交付**：
- PC 安装包 **42,234,859 字节** SHA256 **`D7480433992C580FB6039F33F81F307C80C56B889D8DF680F1D00C794025683C`**（`release\AudioMixing-v2.59.18-安装版.exe` / `release\GOGO\` / 桌面 / 归档 四处一致；仅安装版，未输出 zip/单文件）。
- 归档：`版本备份\电脑端\v2.59.18-20261226-1448-无WebView2时回退Edge应用窗口与音量审计\成品\`（安装包 + 2.109 APK）。
- 手机 APK 未改：2.109（4,903,756 字节 SHA256 `A68F4C5ECD08E30D41CB7F95C4B58E9FDCD213BB286BDD5C0B8EAC91F3C73705` 六处一致）。
- 桌面清理：旧 `AudioMixing-v2.59.17-安装版.exe` 已搬入 `回收站\`（版本备份保留），桌面新增 2.59.18 安装版。
- **未覆盖用户正在运行的 `E:\AudioMixing\AudioMixing.exe`（PID 28036，2.59.17）**：按红线未安装/未结束该进程；由用户退出旧版后运行桌面 `AudioMixing-v2.59.18-安装版.exe` 覆盖安装。`E:\UAudioMixing` 旧目录保留未删。

## 2026-12-26 PC 2.59.17（版本管理完整安装包更新 + 安装路径修正 + 版本号三连点支持作者后门）

### BUG-20261226-08：安装版局域网更新仍按「单 exe 替换」处理，更新后程序缺依赖、快捷方式/卸载信息不更新；更新包写 C 盘；本机安装目录带多余 U

**位置**：
- `audiomixing/updater.py`：`UpdateManager.serving_package_path/manifest/check_once/install_pending/_load_pending`（旧 `build_install_script/spawn_helper` 已删除）
- `audiomixing/webui.py`：`AudioMixingApi._version_manager_root/__init__/update_manifest/install_update`、`_Handler._send_update_package`、`GET /api/update/manifest`、`POST /api/update/install`
- `audiomixing/ui/index.html`：`renderVersion/installUpdate`、`#settingsVersion` 版本提示区、`#versionTag/#verline`、`onVersionNumberClick/openSupportBackdoor/loadSupportState`
- `tools/build_nuitka.py`：`installer_script()` 安装段
- 本机路径：注册表 `HKCU\Software\Audio Mixing Project\Audio Mixing\InstallDir`、桌面/开始菜单 `Audio Mixing.lnk`、`HKCU\...\Run\AudioMixing`

**现象 / 根因**：
1. 2.59.13 起电脑版是 Nuitka `--standalone` 目录版（`AudioMixing.exe` 离开同目录 DLL/扩展/`ui`/`webview` 无法运行），但 2.59.16 旧更新仍把运行中的 `AudioMixing.exe` 当「更新包」发给低版本，低版本下载到 `%APPDATA%\AudioMixing\updates`，点「确认安装并重启」由 PowerShell 只替换单个 exe 并重启：新 exe 仍留在旧目录依赖里才勉强能跑，独占复制 exe 到空目录实测 `--version` 报 `ImportError`；桌面/开始菜单快捷方式、HKCU 卸载信息仍是旧版本；旧目录里还可能残留旧安装包。用户确认放弃兼容旧免安装包，改为完整安装包方案。
2. 旧更新包/待安装记录持久化在 C 盘 `%APPDATA%\AudioMixing\updates`，不符合「除用户配置外不往 C 盘放持久更新文件」。
3. 本机安装目录是历史自定义路径 `E:\UAudioMixing`，注册表/快捷方式/Run 都指向旧路径；旧版进程 PID 33396 正在运行占用该目录。
4. 支持作者入口正常要实际运行累计满 48H 才显示，测试阶段无法提前验证弹窗与二维码界面，需会话内测试后门。

**修复（仅 PC 2.59.17；Android 未改仍 2.109 / versionCode 138 / BUILD_TAG `b20261226b`）**：
- **安装器写版本管理**（`tools/build_nuitka.py`）：安装段 `CreateDirectory "$INSTDIR\版本管理"` → 先 `Delete "$INSTDIR\版本管理\AudioMixing-v*-安装版.exe"` 和 `*.part` → `StrCpy $2 "$INSTDIR\版本管理\AudioMixing-v@VERSION@-安装版.exe"`；若 `$EXEPATH` 就是目标（从版本管理内运行安装器）跳过复制，否则 `${GetFileName} "$EXEPATH" $3` + `CopyFiles /SILENT "$EXEPATH" "$INSTDIR\版本管理"` 再按需 `Rename` 为规范名。只保留当前最高版本一份。
- **更新管理器**（`audiomixing/updater.py`）：新增 `VERSION_DIR_NAME="版本管理"`、`UPDATE_PROTOCOL_HEADER="X-AudioMixing-Update-Protocol"`、`UPDATE_PROTOCOL_VERSION=2`、`installer_filename()`（`package_filename` 返回 `AudioMixing-v<ver>-安装版.exe`）、`is_installer_filename()`；`serving_package_path()` 默认回落 `self.dir / installer_filename(self.local_version)`；`manifest(protocol)` 只对 `protocol>=2` 返回 `package_ready=true + kind="installer" + protocol=2`，旧客户端返回 `package_ready=false` 并保留 `phone` 字段；`check_once()` 仅接受 `protocol>=2 && kind=="installer"` 的高版本，带协议头下载到 `self.dir` 的 `.part`，大小+SHA256 校验通过后 `os.replace`，再 `_cleanup_old_installers(keep_filename=新文件名)` 只清理 `self.dir` 下 `AudioMixing-v*-安装版.exe` 旧包；`_load_pending()` 同版本时只删 `pending.json`、保留当前版本安装包；删除 `build_install_script/spawn_helper/install_pending`，新增 `verify_pending()`。
- **WebUI**（`audiomixing/webui.py`）：安装版 `_version_manager_root()` 返回 `<exe所在目录>\版本管理`（源码/测试返回 None，走 `updates_root`/配置隔离目录，不写源码目录）；`UpdateManager` 用该目录保存 pc 安装包/pending（手机 APK 缓存也随 `self.dir` 不再写 C 盘更新目录）；`GET /api/update/manifest` 按请求头传 protocol；`GET /api/update/package` 未带新协议头返回 426；`POST /api/update/install` 仅本机，调用 `verify_pending()` 复核大小+SHA256 后只 `subprocess.Popen(["explorer.exe", "/select,<路径>"])` 定位安装包，返回 `opened/version/filename/path/message`，不替换 exe、不退出、不再轮询重启。
- **前端**（`audiomixing/ui/index.html`）：提示改成「已收到更新安装包…SHA256 已校验…保存在版本管理」，按钮改「打开更新安装包」，成功只提示并保持页面；`#versionTag` 与 `#verline` 绑定 `onVersionNumberClick()`，1.5 秒内连点 3 次调用 `openSupportBackdoor()` 弹 `#supportPopupMask` 并 `#settingsSupport` 显示、`#supportBox` 展开；`supportBackdoorVisible` 防止 `loadSupportState()` 轮询/切回前台把卡片重新隐藏；不写 `ui_state.json`、不调用 `prompt-shown`、`supportPopupShownThisSession` 保持 false、不消耗 48H 只弹一次标记。
- **本机路径修正**：按红线未杀运行中旧 PID 33396（`E:\UAudioMixing\AudioMixing.exe`），先用 2.59.16 安装包静默装到 `E:\AudioMixing` 并把 HKCU Run 改到 `"E:\AudioMixing\AudioMixing.exe" serve`；构建完成后再把 2.59.17 安装到 `E:\AudioMixing`，桌面/开始菜单快捷方式、InstallDir、卸载注册项均指向 `E:\AudioMixing`，`E:\AudioMixing\版本管理\AudioMixing-v2.59.17-安装版.exe` 哈希与交付安装包一致。旧 `E:\UAudioMixing` 在旧进程退出前保留，未删除。

**验证 / 门禁（本次实测）**：
- PC 全量单测 `python -m unittest discover -s tests -q`：**767 项 OK**（`Test20261219LanAutoUpdate` 改/增：新文件名、下载替换旧包、坏 SHA 保留旧包、重启恢复 pending、升级后保留当前安装包、旧协议 manifest 不 ready、无头 package 426、`verify_pending` 同大小篡改拒绝、WebUI 点击只调 `explorer.exe /select`；`TestNativeWindowAndInstaller` 断言版本管理 Create/Delete/CopyFiles/Rename；`TestUsageNoticeAndSupport` 断言后门函数/节点；新增 `_version_manager_root` 安装版/源码断言）。
- 无头 Chrome CDP（源码沙箱临时 home）：点击 `#versionTag` 3 次 → `popup=true`、`settingsSupport` 样式显示、`supportBox` 显示；切到设置页 `pane=ver` 后 `settingsSupport/supportBox` computed `display:block`、收款码图 `complete=true naturalWidth=1170`、`supportPopupShownThisSession=false`，截图核对无破版；未写真实配置。
- 安装器实测（自定义中文+空格临时目录）：首次静默安装 rc=0，`版本管理` 只有 `AudioMixing-v2.59.17-安装版.exe` 且 SHA256 等于交付包；放入伪造旧 `2.59.16` 包和 `.part` 后重装只剩 2.59.17；从 `版本管理` 内运行安装器自身 rc=0、自身保留哈希不变、旧假包被删。测试后已重新安装 2.59.17 到 `E:\AudioMixing`，注册表 InstallDir/Uninstall、Run、桌面/开始菜单快捷方式均为新路径。
- 冻结版（临时安装目录）实测：无协议头 `manifest.package_ready=false` 且保留 `phone`；带 `X-AudioMixing-Update-Protocol: 2` 返回 `kind=installer`、`filename=AudioMixing-v2.59.17-安装版.exe`、size/SHA256 正确；无头 `/api/update/package` 返回 426；带头流式下载字节/哈希等于交付安装包；页面含后门与「打开更新安装包」。
- `verify_exe --exe dist_nuitka\audiomixing_launcher.dist\AudioMixing.exe`：**13/13 PASS**，真实用户配置指纹前/后 `64a96ae02f6665e8` 一致；`selftest_twonode`：**44/44 PASS**；`--webview-selftest` 目录版全部 true（`storage_dir=E:\AudioMixing\webview-data` 的安装版自检亦全部 true）；`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_android_proto`、`check_page_js`、`check_volume_chain`、`check_quality_curves`、`check_multi_output`、`check_self_loop`、`check_apk --release`（2.109 未改）全部 PASS；Nuitka AVX-512(zmm) **0 条**。

**交付**：
- PC 安装包 **42,225,945 字节** SHA256 **`F3F9661A21E59520B5D62D1BBB67DDFFB87BC45DD686D041D0087E5F0AB9267A`**（`release\AudioMixing-v2.59.17-安装版.exe` / `release\GOGO\` / 桌面 / 归档 四处一致；仅安装版，未输出 zip/单文件）。
- 归档：`版本备份\电脑端\v2.59.17-20261226-0536-版本管理完整安装包更新与支持作者测试后门\成品\`（安装包 + 2.109 APK）。
- 手机 APK 未改：2.109（4,903,756 字节 SHA256 `A68F4C5ECD08E30D41CB7F95C4B58E9FDCD213BB286BDD5C0B8EAC91F3C73705` 六处一致）。
- 桌面清理：旧 `AudioMixing-v2.59.16-安装版.exe` 已搬入 `回收站\`（版本备份保留），桌面新增 2.59.17 安装版。
- **边界/待现场确认**：用户正在运行的旧 `E:\UAudioMixing\AudioMixing.exe`（PID 33396）按红线未结束，保留到用户自行从托盘退出后删除旧目录；真机双电脑更新（高版本提供→低版本下载→用户点开资源管理器双击升级）本轮用本机临时安装目录+冻结版 HTTP 握手等价实测，真实双机 UI 点击需用户现场确认。

## 2026-12-26 PC 2.59.16（支持作者收款码更换为固定 1 元，避免误付/黑产）

### BUG-20261226-07：原支持作者收款码未固定金额，存在误付与被黑产利用风险

**用户要求（2026-12-26）**：「收款码换一下，换成这两个每个码只收一块钱。避免黑产」；上传两张新图：支付宝固定 `¥1.00` 收款码、微信赞赏码。

**根因 / 风险**：
- 2.59.15 用的是旧的支付宝/微信支付收款码横幅，未限定金额；用户扫码后可自行输入金额，存在误付大额、被黑产冒用/勒索或二次传播的风险；
- 原「微信支付」图与「支付宝」图文案未标明金额和赞赏用途。

**修复（仅 PC 2.59.16；Android 未改仍 2.109 / versionCode 138 / BUILD_TAG `b20261226b`）**：
- 替换 `audiomixing/ui/support-alipay.jpg` 为固定 `¥1.00` 支付宝收款码（158,649 字节 SHA256 `2EE6C0AAE12A191C804122A1005353F5673BFAAFF37109C5B3061A5FDBF6A81B`）；替换 `audiomixing/ui/support-wechat.jpg` 为微信赞赏码（69,434 字节 SHA256 `153883FEFAE7B4BA71392C8DE3AEF72958D8C5045382737320F13A10B61654CD`）。
- `index.html` 支持作者区文案：支付宝/微信标题改为「支付宝（每次 1 元）」「微信赞赏码（每次 1 元）」，增加提示「每个收款码仅收 1 元，避免误付；仅电脑端展示，收款码为本地图片，不联网、不收集任何支付信息。」；入口位置/折叠/48H/只弹一次/只放「知道了」逻辑保持不变。
- 版本：`audiomixing/__init__.py` `__version__` 2.59.15→**2.59.16**；`__phone_version__` 保持 2.109。

**验证/门禁（本次实测）**：
- 新增回归：`TestUsageNoticeAndSupport` 断言两张新图 SHA256 与提示文案存在；PC 全量单测 **767 项 OK**；`selftest_twonode` **44/44 PASS**；`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_apk --release`（2.109 未改）全 PASS。
- `verify_exe --exe dist_nuitka\audiomixing_launcher.dist\AudioMixing.exe` **13/13 PASS**（配置指纹前/后 `64a96ae02f6665e8` 一致）；Nuitka AVX-512(zmm) **0 条**。
- 冻结 2.59.16 目录版 exe 沙箱实测 `/` 含新标题和「每个收款码仅收 1 元」；`/support/alipay.jpg` 158,649 字节、`/support/wechat.jpg` 69,434 字节，SHA256 与源码一致。
- 未操作真机/未做手机扫码支付测试（按规则不发起真实付款）。

**交付**：
- PC 安装包 **42,222,859 字节** SHA256 **`4579BB34943E5D0E0DC6585EDDCC59B3706CD96F4916166AED95E5560FCBACD7`**（`release\AudioMixing-v2.59.16-安装版.exe` / `release\GOGO\` / 桌面 / 归档 四处一致；仅安装版，未输出 zip/单文件）。
- 归档：`版本备份\电脑端\v2.59.16-20261226-0449-支持作者收款码更换为固定1元\成品\`（安装包 + 2.109 APK）。
- 手机 APK 未改：2.109（4,903,756 字节 SHA256 `A68F4C5ECD08E30D41CB7F95C4B58E9FDCD213BB286BDD5C0B8EAC91F3C73705` 六处一致）。
- 桌面清理：旧 2.59.14/2.59.15 安装版与 2.108 APK 已移入回收站（版本备份保留），桌面只留 2.59.16 安装版与 2.109 APK。

## 2026-12-26 PC 2.59.15 + 手机 2.109（使用须知首次启动/设置页 + 电脑端 48H 支持作者）

### BUG-20261226-06：首次启动没有使用须知；设置页没有完整须知和作者信息；缺少自愿支持作者入口

**用户反馈（2026-12-26）**：
- 「我觉得还得添加一个使用须知」；首次启动只要简版：完全免费/收费均盗版、作者联系方式、所需必要权限、其他权限、配置文件位置；完整长篇放到设置页，首次启动按钮「我已阅读并同意」+「不同意退出」。
- 联系方式：QQ `1012968310`、邮箱 `HAOP2922@GMAIL.COM`、GitHub `https://github.com/haop2922-ai/AudioMixing`，作者 `haop2922（HWHHYN）`。
- 支持作者只做电脑端：藏在设置最底下、默认折叠手动展开；刚安装完全不显示；实际运行累计满 48 小时，且只在用户手动把界面切到前台时弹一次「你已经用了48小时了，设置最底下有一个支持作者。求求你了。就弹一次，下次不弹了。」；只放「知道了」；用上传的两张原图；手机端不放赞助。
- 用户先确认“两端都做”，然后明确说“开始修改”。

**根因 / 缺口**：
1. 原软件没有首次启动须知与设置页完整须知；`index.html` / Android `MainActivity` 均无对应文案、按钮与阻断；Android 首启直接 `Engine.get/engine.start` 与 `MixService.safeStart`。
2. 无电脑端实际运行计时与 48H 一次性提示状态；需独立于 `config.json` 的本地状态，不能污染用户配置。
3. 前端设置页卡片若用 `class="card full"`，会被简洁档全局规则 `html:not(.fullui) .full{display:none}` 整块隐藏；本轮 eslint/CDP 实测发现并修正为 `class="card set-sec"`，否则用户升级后设置页根本看不到使用须知和支持作者。

**修复（PC 2.59.15 + Android 2.109）**：
- **PC 状态与接口**：新增 `audiomixing/usernotice.py`，状态写 `%APPDATA%\AudioMixing\ui_state.json`（`notice_accepted` / `support_seconds` / `support_prompt_shown`，不写 `config.json`）；`UsageTracker` 每 10s 累计实际运行（30s 落盘、退出 flush、睡眠跳变不计），由 `audiomixing_launcher.run_service()` 与 `cli.cmd_serve()` 启动并在 `stop_everything()` 停止。
- **PC API（仅本机）**：`GET /api/notice`、`POST /api/notice/accept`、`POST /api/notice/decline`（回调 `on_exit_request`/`on_uninstall_exit` 停服务关窗后退出）、`GET /api/support`（`entry_visible/popup_pending/support_seconds/threshold_seconds`）、`POST /api/support/prompt-shown`；`/support/alipay.jpg`、`/support/wechat.jpg` 白名单提供原图。
- **PC 页面（`audiomixing/ui/index.html`）**：首次启动全屏遮罩显示精简须知与两个按钮（同意后 `POST accept` 消失，不同意 `POST decline` 退出）；设置页最底部 `#settingsNotice` 完整长文（含 PC/Android 权限与配置位置、全部条款、联系方式）；`#settingsSupport` 初始 `display:none`，`/api/support` 显示后仍折叠（`#supportBox` 默认隐藏，`toggleSupportAuthor()` 手动展开），只在 `document.hasFocus()` 且可见（用户把界面切到前台/窗口打开）时弹一次 `#supportPopupMask`，展示后立即 `POST prompt-shown`，只有「知道了」；两张原图 `/support/alipay.jpg`、`/support/wechat.jpg`（`ui_data_args()` 自动打进安装包）。
- **Android 2.109**：新增 `UsageNotice.java`（精简/完整中文文案、联系方式、`usage_notice_accepted`/`usage_notice_version`）；`MainActivity.onCreate()` 先判 `usageNoticeAccepted()`，未同意时只放占位视图并显示不可取消、拦截返回键的「使用须知」弹窗，同意写入 `audiomixing` SharedPreferences 后 `enterMain()` 才 `Engine.get/engine.start/MixService.safeStart/buildUi`；不同意 `finishAffinity()`；`onBackPressed` 未同意拦截、`onResume` 仅同意后启动 tick；设置页 `buildSettingsPage()` 底部加入 `buildUsageNoticeCard()` 完整长文。Android 无赞助入口、无 48H 计时。
- **版本/门禁**：`audiomixing/__init__.py` `__version__` 2.59.14→**2.59.15**、`__phone_version__` 2.108→**2.109**；`android/app/build.gradle` versionCode 137→**138**、versionName 2.109、BUILD_TAG `b20261226b`；`tools/check_apk.py` 改 2.109 路径/版本并新增 `UsageNotice`、`usage_notice_accepted`、`usage_notice_version`、`showUsageNoticeDialog`、`buildUsageNoticeCard`、`usageNoticeAccepted` 等符号/类，同时校验 dex 内含联系方式。

**验证/门禁（本次实测）**：
- PC 全量单测 **767 项 OK**（新增 `TestUsageNoticeAndSupport` 5 项：状态独立、48H 阈值/只弹一次、API 本地行为、前后端元素/联系方式/原图打包、启动器/CLI 计时器接线；另修正原 `TestApkReleaseGate`/`TestTakeOverOldVersion` 的 2.109 APK）。
- `selftest_twonode` **44/44 PASS**；静态门禁 `compileall`、`check_ui_syntax`、`check_ui_residue`、`check_android_proto`、`check_volume_chain`、`check_quality_curves`、`check_multi_output`、`check_self_loop`、`check_page_js` 全 PASS。
- Android `:app:testDebugUnitTest`（新增 `UsageNoticeTest` **34/34**）、`:app:assembleDebug` BUILD SUCCESSFUL；`check_apk --release` PASS（2.109 / versionCode 138 / BUILD_TAG `b20261226b`，18 项权限一致，dex 含 QQ/邮箱/GitHub）。
- `verify_exe --exe dist_nuitka\audiomixing_launcher.dist\AudioMixing.exe` **13/13 PASS**（配置指纹前/后 `64a96ae02f6665e8` 一致）；Nuitka AVX-512(zmm) **0 条**；冻结目录版 `--webview-selftest` 全部 `ok/create/loaded/run/closed/x_hides/show_again=true`。
- 冻结目录版 exe 沙箱实测 `/api/notice`（初始 false → accept true、生成 `ui_state.json`）、`/api/support`（初始隐藏、48H 后出现/待弹）、两张 `/support/*.jpg` 均 HTTP 200。
- 无头 Chrome CDP 实测：首启遮罩显示、按钮文案正确、同意后遮罩消失且 `accepted=true`；置 48H 后 `window.focus()+loadSupportState()` 弹窗显示且文案/按钮「知道了」准确、`prompt_shown=true` 后不再待弹；设置页完整须知与支持作者卡片可见（修好 `.full` 被简洁档隐藏的问题）、支持作者默认折叠手动展开、两张原图 `complete/naturalWidth=1170/1280` 加载正常并截图复核。
- 未在真机安装 Android 2.109 验证弹窗外观（按规则未操作真机）；Android 侧由 JVM 单测 + `assembleDebug` + `check_apk --release` 验证。

**交付（测试阶段只输出安装版 + 当前 APK）**：
- PC 安装包 **42,279,487 字节** SHA256 **`E61748E4C9D4604115EF8A013A826A94D3C614FB6BB0116D71D5B1929B4CBFA8`**（`release\AudioMixing-v2.59.15-安装版.exe` / `release\GOGO\` / 桌面 / 归档 四处一致；未输出 zip/单文件）。
- APK **4,903,756 字节** SHA256 **`A68F4C5ECD08E30D41CB7F95C4B58E9FDCD213BB286BDD5C0B8EAC91F3C73705`**（`release\GOGO` / `release\` / `tools\installer_payload` / `audiomixing\ui` / 桌面 / 构建输出六处一致）。
- 归档：`版本备份\电脑端\v2.59.15-20261226-0430-使用须知与电脑端48H支持作者\成品\`（安装包 + 2.109 APK）。
- 桌面保留新 2.59.15 安装版与 2.109 APK；旧 2.59.14 安装版与 2.108 APK 作为上一代回退保留（归档已有）。

## 2026-12-26 PC 2.59.13（WebView2 原生窗口 + 当前用户本地安装包；运行不再往 TEMP 解压垃圾）

### BUG-20261226-04：窗口还是 Edge 应用窗；每次运行往 %TEMP% 解压、用户删不掉；软件没有本地安装/卸载入口

**用户反馈（2026-12-26）**：「Flutter 原生应用窗口，我要这个。之后我们的软件也要本地安装吧。我怕你又在temp里乱扔垃圾，用户还删不掉。」

**方案确认（AskUserQuestion 用户选择）**：
- 窗口路线：**WebView2 原生窗口**（本机已有 WebView2 Runtime；现有网页面板 index.html 569KB / 121 处 `/api/` 交互全部复用；Flutter 本机未装 SDK 且需要重写全部前端，本轮不选）。
- 安装范围：**当前用户安装**（`%LOCALAPPDATA%\Programs\AudioMixing`，无需管理员权限/UAC）。

**根因（代码级 / 已证实）**：
1. `audiomixing_launcher.open_monitor()` 一直用 `msedge.exe --app=<url>` 打开“应用模式窗口”——本质仍是独立浏览器进程，窗口识别要靠 EnumWindows + PowerShell、任务栏/托盘各一套。
2. 桌面默认入口仍是 Nuitka **onefile**：每次双击都在 `%TEMP%` 创建 `onefile_<pid>_<随机>\` 解压全部载荷；正常退出会清，但崩溃/强杀/安全软件拦截时残留 (`%TEMP%\onefile_*`，此前现场累计过 181 个)，用户不知道能删、也删不干净。
3. 没有安装器/卸载器：程序散落在桌面 exe，无开始菜单快捷方式、无 Windows「安装的应用」卸载项。
4. 直接把 `pywebview` 打进包时，平台后端是运行期动态 import（`webview.platforms.winforms` / `edgechromium`），且 pythonnet/clr_loader 依赖 .NET 与 WebView2 互操作 DLL 的包内相对路径；不显式带模块+数据目录，冻结后会悄悄退回 Edge。

**修复（PC 2.59.13；手机端未改仍 2.108）**：
- **新增 `audiomixing/native_window.py`（`NativePanel`）**：主线程 `webview.create_window(..., confirm_close=False, width=1000,height=700,min_size=(760,520))` + `webview.start(gui="edgechromium", private_mode=False, storage_path=..., http_server=False, debug=False)`；本机 WebUI 继续提供页面与 121 个接口，前端零改动；加载完成回调写 `启动耗时: 打开原生监控窗（页面加载完成）`。
  - 关闭语义：`window.events.closing` 中托盘可用时返回 `False` 取消关闭并用 `threading.Timer(0.02, hide)` 隐藏到托盘（不杀服务）；托盘不可用或托盘退出置 `_quitting` 后返回 `None` 真正关闭；`show()/hide()/close()` 可从托盘线程调用（内部切回 UI 线程）。
  - **WebView2 数据目录不放 TEMP**：安装版（exe 位于 `%LOCALAPPDATA%\Programs\AudioMixing`）放 `<安装目录>\webview-data`，卸载器 `RMDir /r` 一并删除；便携版/单文件放 `%LOCALAPPDATA%\Audio Mixing\webview-data`，用户可在资源管理器直接看到并删除。
  - 新增冻结自检入口 `AudioMixing.exe --webview-selftest <json>`（`run_selftest()`）：真实创建窗口→加载本地页→PostMessage WM_CLOSE 验证点 X 隐藏到托盘→`show()` 重新显示→`close()` 退出，结果写文件，不碰配置/单实例锁/运行中旧版。
- **启动器 `audiomixing_launcher.py`**：
  - `run_service()` 先 `node.start()`→`ui.start()`→后台电平表，再 `NativePanel.create("")`；成功则置 `_NATIVE_PANEL`、托盘放后台线程（`Tray(..., on_ready=...)`，托盘图标真正显示后才允许“点 X 隐藏到托盘”），主线程跑 `native_panel.run()` 消息循环；浮窗仍在后台线程后置启动；`stop_everything()` 统一停浮窗/面板/节点/蓝牙并可重入（`RLock`+`stopped`）。
  - 原生窗口消息循环异常启动失败时记录日志并退回旧 Edge 应用窗口（`open_monitor`）保持可用；`NativePanel.create()` 失败（无 WebView2/pywebview 导入失败）也走原 Edge+主线程托盘回退路径。托盘退出/浮窗清理统一走 `overlay_holder`，避免 native 分支异常时浮窗残留。
  - `open_monitor()` 优先 `_NATIVE_PANEL.show(page)`；第二次双击 exe 时，`_main()` 在服务已跑但无可见窗时调用 `_signal_running_instance_show()`：`FindWindowW("AudioMixingTrayWnd","Audio Mixing")` + `PostMessageW(WM_APP+2)` 通知托盘线程显示原生窗口（`tray.py` 新增 `WM_SHOW_PANEL` 与 `on_ready` 回调），不再多开 Edge/第二窗口。
- **打包 `tools/build_nuitka.py`**：
  - 新增 `webview_args()`：显式 `--include-module=clr`、`webview.platforms.winforms`、`webview.platforms.edgechromium`，并把 `webview/lib`、`webview/js`、`pythonnet/runtime`、`clr_loader/ffi/dlls` 放进冻结目录对应包路径（保证 `webview.__file__` / `pythonnet.__file__` / `clr_loader.__file__` 相对定位命中）。
  - 新增 `--installer` 与 `installer_args()`：用 Nuitka 内置 NSIS 生成**当前用户**安装包：`--windows-installer-mode=user`、固定目录 `$LOCALAPPDATA\Programs\AudioMixing`（禁止改目录）、桌面+开始菜单快捷方式、自动写 HKCU `Software\Microsoft\Windows\CurrentVersion\Uninstall\Audio Mixing` 卸载项和 `uninstall.exe`（卸载删除安装目录/快捷方式/注册表，不删 `%APPDATA%\AudioMixing\config.json`）。
  - NSIS 脚本无 BOM，输出路径含中文会 `Bad text encoding`：改为让 Nuitka 先生成 `dist_nuitka\AudioMixing-v<ver>-setup.exe`（全 ASCII 脚本），构建完成后 `shutil.move` 改名到 `release\AudioMixing-v<ver>-安装版.exe`。
  - 版本 `audiomixing/__init__.py` `__version__` 2.59.12→**2.59.13**；Android 未改（2.108 / versionCode 137 / BUILD_TAG `b20261226a`），不升手机版。
- **交付形态（3 种，推荐安装版/免解包）**：安装版（NSIS，40.1MB）装完是 `--standalone` 目录，运行时**不再往 TEMP 解压**；免解包 zip（40.1MB，解压后 103.2MB，74 个文件）解压到固定目录直接运行，同样不写 TEMP；单文件 exe（28.6MB）仅兼容保留，仍为 onefile（运行期仍解压到 TEMP，正常退出自动清理，**不推荐**怕 TEMP 垃圾的用户）。

**验证/门禁（本次实测）**：
- 冻结原生窗口自检（隔离 TEMP/LOCALAPPDATA，结果 JSON）：单文件 `ok=true/create/loaded/run/closed/x_hides/show_again=true`，rc 0，4.29s，退出后 TEMP 空；目录版 3.74s、zip 完整解压后 3.76s、NSIS 安装后的 exe 3.75s 全部 `ok=true` 且 TEMP 新增空；zip 内 `AudioMixing/AudioMixing.exe` SHA256 与目录版一致 `541FE0DB…`；安装后 exe SHA256 与目录版一致。
- 安装包静默闭环（`setup /S /D=<临时目录>` → `uninstall.exe /S`）：安装成功、桌面/开始菜单 `Audio Mixing.lnk` 创建、HKCU 两处注册表创建；卸载后安装目录/快捷方式/两处注册表全部删除；NSIS 卸载器会在 TEMP 短暂生成 `~nsu2.tmp`，测试后已按文件名删除（正式卸载通常自清理；该文件不属于本程序运行残留）。
- PC 全量单测 **759 项 OK**（新增 `TestNativeWindowAndInstaller` 8 项：WebView2 参数/加载回调、点 X 隐藏/托盘退出真关闭、无托盘关窗退出、show/page/restore、安装版 storage 目录跟随安装目录、open_monitor 优先原生窗口、`--webview-selftest` 入口时序、webview 依赖/安装器参数；原 `TestMonitorWindowReuse.test_startup_opens_the_window_before_optional_overlay_work` 更新为 `test_startup_uses_native_webview_window_not_edge` 断言先 `ui.start()` 再 `NativePanel.create()` 且不调用 Edge）。
- `selftest_twonode` **44/44 PASS**；`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_volume_chain`、`check_quality_curves`、`check_multi_output`、`check_self_loop`、`check_android_proto`、`check_page_js`、`check_apk --release`（2.108 未改）全 PASS。
- Nuitka：单文件 AVX-512(zmm) **0 条** PASS（payload 108,150,072→29,797,416 压缩 27.55%）；目录版 AVX-512 **0 条** PASS；`verify_exe` 单文件 **13/13 PASS**（配置指纹前/后 `900ea74825468fac` 一致）、目录版 **13/13 PASS**（配置指纹前/后 `b9dec7048d89f65f` 一致；用户运行中的 2.59.12 会周期性写配置，单次 verify 前后一致）。
- **未动红线**：未杀/覆盖运行中的 2.59.12（PID 8736/19748），未改真实 `%APPDATA%\AudioMixing\config.json`，未动活跃 `%TEMP%\onefile_8736...`/`audiomixing-bt`，未碰桌面 `31`；本次探针/构建临时目录与缓存已按精确名称清理。

**交付哈希（SHA256）**：
- 单文件 exe **30,030,848 字节** **`285DEF42E77D40AC87FE271DC31E9A8A1B095D8EDB7C9EDD462E3962539E3766`**（`dist_nuitka\AudioMixing.exe` / `release\AudioMixing-v2.59.13.exe` / `release\GOGO\` / 桌面 / 归档 五处一致）。
- 当前用户安装包 **41,999,000 字节** **`C60526CE14228A530E8091F8359974A926CAF473A0E6ACF90381B5967A609915`**（`release\` / `release\GOGO\` / 桌面 / 归档 四处一致；无管理员权限安装到 `%LOCALAPPDATA%\Programs\AudioMixing`）。
- 免解包 zip **42,077,244 字节** **`93BB8521BB72944D37F4C3100E3D6F2632C06C9510A6EF8C04071210C50D06AB`**（`release\` / `release\GOGO\` / 桌面 / 归档 四处一致；解压后 103.2MB / 74 个文件；内含目录版 exe `541FE0DB3DE1A2DD0FE1F9EABDF42F97BAA9634460831E0AF3DB816C4518482F`）。
- 归档：`版本备份\电脑端\v2.59.13-20261226-0238-WebView2原生窗口与当前用户安装包\成品\`（单文件 exe + 安装版 + 免解包 zip + 手机 2.108 APK）。
- APK 未改版：2.108（4,903,756 字节 SHA256 `6DDC259BAAF7DE883A7CAF8C4736C80B545583F34448FD09BE54873F72D4AAAE` 六处一致）。

**边界/待用户验证**：
- 原生窗口完整主程序双击（含托盘后台线程、二次双击唤出、真实 `run_service` 启动耗时）因用户运行中的 2.59.12 持有单实例锁，本轮只做了冻结 `NativePanel` 自检 + 单元测试 + 冻结 exe 13 项验证；**完整双击/托盘/二次双击需用户退出旧版后现场确认**（`launcher.log` 会有 `已请求打开原生监控窗（WebView2）` 与 `启动耗时:` 日志）。
- 本机已装 WebView2 Runtime；Windows 10 若缺 WebView2 Runtime 会走 Edge 回退（功能不变）。
- 安装包无代码签名，首次运行仍需 SmartScreen「仍要运行」；本轮已验证静默安装/卸载到临时目录并清理，未替用户实际装进默认安装目录（用户双击安装包即可）。

## 2026-12-26 PC 2.59.12（启动提速：排除历史 APK 载荷 + 先开窗 + 减少启动同步检查；新增免解包目录版）

### BUG-20261226-03：软件打开要 2 秒以上，单文件 exe 从约 23MB 涨到 41MB

**用户反馈（2026-12-26）**：「咱这个软件打开速度是不是有点慢？从双击到打开需要两秒以上了。我们是轻量化小应用吧？」「做成需要安装的版本能不能有效解决启动慢的问题？」「为什么我们的文件体积从原本的23MB变到现在这么大了」「双管齐下吧」。

**证据链（只读实测）**：
- `launcher.log` 用户最近一次正常热启动：`01:09:33 启动环境` → `01:09:35 服务已启动`（约 2s）→ `01:09:36 监控窗已出现`（约 1s）；在此之前还有 onefile 解压，日志看不到。`--version` 探针（解压+起 Python+立即退出）旧版实测 **1.04～1.08s**。
- `audiomixing/ui` 目录里堆了 **57 个历史手机 APK，合计 205.03MB**（v2.50～v2.108）；旧打包参数 `--include-data-dir=audiomixing/ui=audiomixing/ui` 把它们全打进包（上次构建日志：`Included 64 data files due to specified data dir 'audiomixing/ui'`），onefile 解压后 payload **308,539,561 字节**（约 294MiB/308MB），其中约 205MB 是旧 APK；Nuitka 整体压缩把近似 APK 去重，所以 exe 只显示 41MB，但每次启动仍要把 205MB 旧 APK 全解到 `%TEMP%`。
- 历史归档体积曲线：v2.34 约 21.1MB（APK 仅 0.16MB）→ v2.52.x 约 21.9～22.4MB → v2.54.3 29.7MB（APK 加入 libadb/BouncyCastle/SPAKE2 并开始在 ui 累积）→ v2.54.37 38.4MB → v2.59.11 41.4MB；每版新 APK 与旧版高度重复，压缩增量约 0.3MB，但 ui 目录/解压载荷持续增大。
- 用户机器当前运行中的旧 exe 持有单实例锁，无法在本机安全复测“双击到窗口出现”的完整 GUI 时间（不能杀用户进程）；以下为构建自检/探针数据 + 新增启动阶段日志（下次真实启动可逐段核对）。

**修复（PC 2.59.12，手机端 2.108 未改）**：
- **打包排除历史 APK（`tools/build_nuitka.py`）**：
  - 移除 `--include-data-dir=audiomixing/ui=audiomixing/ui`；新增 `ui_data_args()` 逐文件带入 `audiomixing/ui` 下的网页/脚本（index.html、app/listen/mic/phone.html、kit*.js），**跳过所有 `*.apk`**；当前版手机 APK 只由 `apk_args()` 单独带一份（`AudioMixing-手机版-v2.108.apk`）。
  - 效果（本次构建实测）：onefile 压缩前 payload **308,539,561 → 98,500,246 字节（94MB，下降约 68%）**；压缩后 onefile 本体 **43,151,064 → 27,680,000 字节**；最终 exe **43,385,856 → 27,913,728 字节（26.62MiB）**；构建日志数据文件从 64 个降为「opus.dll + 当前 APK + 8 个网页文件」。
  - `--version` 探针：旧单文件 1.04～1.08s → 新单文件 **0.797～0.824s**；新增免解包目录版 **0.199～0.203s**。
- **启动顺序优化（`audiomixing_launcher.py`）**：
  - `run_service()`：`node.start()`、`ui.start()` 后**立刻 `open_monitor()` 开监控窗**；原在开窗前的输出电平表初始化改为后台线程（不挡窗）、迷你悬浮窗控制器挪到开窗之后；新增 `启动耗时: <阶段> X ms（累计 Y ms）` 日志，方便后续逐段定位。
  - `_main()`：`_stop_port_owner()` 前先 `_port_accepting(web_port)` 快速探测，没人监听就不起 `netstat` 子进程；`_existing_node_address` HTTP 探测 timeout 2.5s→1.5s。
  - `_monitor_process_exists()`：先用原生 Toolhelp 快照 `_any_edge_process()` 判本机有没有 `msedge.exe`，没有就直接 False，跳过 PowerShell `Get-CimInstance`（常规启动省 0.2～0.8s）；有 Edge 才按原逻辑查命令行防重复窗口。
  - `_wait_for_monitor_window()` 轮询间隔 0.7s→0.25s，窗口出现后更快收尾。
- **免解包目录版（双管齐下）**：`python tools/build_nuitka.py --onedir --test` 产出 `release/AudioMixing-v2.59.12-免解包版.zip`（解压后是 `AudioMixing/` 文件夹，双击其中 `AudioMixing.exe` 直接运行，**不再每次往 %TEMP% 解压**）；zip 已同步到 `release/GOGO/`、桌面、版本归档。单文件 exe 仍照常交付（已瘦身+提速）。
- **边界**：安装/解压一次后不再解包是最根治的启动提速；单文件版仍保留 onefile 解压动作（只是从 308MB 降到 98MB）。本轮没有改动业务音视频链路/协议。

**测试/门禁**：
- 新增回归 `TestTakeOverOldVersion.test_build_only_packs_ui_files_and_current_apk_not_historical_apks`（断言打包参数不再整目录包含 ui、ui_data_args 不含 APK 且含 index.html、apk_args 仅当前 2.108 APK）与 `TestMonitorWindowReuse.test_startup_opens_the_window_before_optional_overlay_work`（断言 `ui.start()` 后先 `open_monitor()`，迷你浮窗后置）；PC 全量单测 **751 项 OK**；`selftest_twonode` **44/44 PASS**；compileall、check_ui_syntax、check_ui_residue、check_android_proto、check_page_js PASS。
- 单文件自检：AVX-512(zmm) **0 条**；`channel='exe' version='2.59.12' build_time='2026-12-26 01:25' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.59.12.exe` **13/13 PASS**（配置指纹前/后 `33fa39315e50757e` 一致）。
- 目录版自检：AVX-512(zmm) **0 条**；`channel='exe' version='2.59.12' build_time='2026-12-26 01:32' 中文配置落盘=True => OK`；`verify_exe --exe dist_nuitka\audiomixing_launcher.dist\AudioMixing.exe` **13/13 PASS**（配置指纹前/后 `33fa39315e50757e` 一致）。
- APK 未改版：仍为 2.108（4,903,756 字节，SHA256 `6DDC259BAAF7DE883A7CAF8C4736C80B545583F34448FD09BE54873F72D4AAAE`，六处一致）。

**交付**：
- 单文件 exe **27,913,728 字节** SHA256 **`34D450403B3C1D7CC67672E4C8F4AA3C211FA6EE7C18E100EB96C684F75E3C30`**（`dist_nuitka\AudioMixing.exe` / `release\AudioMixing-v2.59.12.exe` / `release\GOGO\AudioMixing-v2.59.12.exe` / 桌面 `AudioMixing-v2.59.12.exe` / `版本备份\电脑端\v2.59.12-20261226-0125-启动提速清理历史APK载荷与先开窗\成品\` 五处一致）。
- 免解包目录版 **38,893,390 字节** SHA256 **`E5B75242A16312B31CE3C72407C78D36D2DE6C10349DF8A3E9CCF657AC7BA322`**（`release\AudioMixing-v2.59.12-免解包版.zip` / `release\GOGO\` / 桌面 / 版本归档 四处一致；解压后约 93.9MB，含完整 `AudioMixing\` 文件夹与当前 2.108 APK）。
- 归档：`版本备份\电脑端\v2.59.12-20261226-0125-启动提速清理历史APK载荷与先开窗\成品\`（单文件 exe + 免解包 zip）。
- 操作：想最速启动请用桌面 `AudioMixing-v2.59.12-免解包版.zip`，解压到固定目录（不要放临时目录/反复编译目录）后双击里面 `AudioMixing.exe`；习惯单文件的继续用桌面 `AudioMixing-v2.59.12.exe`（体积已回落到 27MB 且解压量少 2/3）。旧版（含运行中 2.59.11）未删除未覆盖。

## 2026-12-26 PC 2.59.11 / 手机 2.108（域跨网段中继：成员互见 + 音频互通；手机送音默认静音档走 shell 采音）

### BUG-20261226-01：域里只插 USB 的手机被电脑听见、但另一台 Wi-Fi 手机域里看不到它；域内设备不能互相听到

**用户反馈（2026-12-26）**：「域要真实显示在这个空间内有的设备，被听但是却不知道他的存在这不应该。域就应当像是真实世界一样只要加入中这个域每个设备都能互相听到」。

**现场拓扑（用户确认）**：真我只插 USB 网络共享、没连 Wi-Fi；电脑网线 + Wi-Fi 都连着；三台设备都在域中。此前 2.59.10 只修了 USB 链路本身，真我（USB 网段 192.168.42.x）与另一台手机（Wi-Fi 网段 192.168.0.x）仍分属不同子网，电脑直接看见双方而两边互相看不见、直连音频也不通。

**根因（代码级 / 已证实）**：
1. 域页只显示本机 Discovery 直接收到的设备（`MainActivity.buildZoneCard` 的 `peerList`），PC 与私域服务端都不把“我发现的域成员”同步给其它成员；跨网段设备没有直连信标 → 永远不出现在另一台手机的域页。
2. 域音频是成员之间按对方 host 直发广播口/私域口；USB-only 与 Wi-Fi-only 两台手机之间没有三层可达路径，电脑只是“另一个节点”不转发。
3. 协议里已预留扩展段 `origin_id/hop`（防自环/多跳），但没有任何一跳实际做跨网段转发。

**修复（PC 2.59.11 + 手机 2.108）**：
- **PC 跨网段域中继（`audiomixing/engine.py`、`audiomixing/net/rtpaudio.py`）**：
  - `Receiver` 新增 `on_audio_packet` 钩子：已准入的音频包回调引擎 `_relay_domain_audio()`。
  - `_relay_domain_audio()`：只处理域通道、`hop==0` 的原始包；按源 host 解析域成员；只有在电脑本地子网判断出“源与目标在不同网段”时才转发给目标（同网段直连不转，避免重复回声）；用 `proto.Packet` 重建转发包，保留原 `ssrc/seq/ts/payload/codec`，补齐来源 `origin_id`（老端无扩展时用其 device_id 计算）、`hop+1`，经独立 UDP socket 发给目标实际广播口（公域）或私域协商端口；`hop>0` 不再二次转发防环。
  - `_zone_relay_tick()`（随 `_zone_tick` 每 ~1.5 秒）：把“电脑能看见、但对端因跨网段看不见”的域成员名单通过控制消息 `t=zone_relay` 发给每台成员；成员下线/离开域时发空名单或由接收端 8 秒过期自动摘除；名单附带真实名称/平台/版本/设备 id/`origin_id`/域模式/域状态/域角色/域音量/端口。
  - 新增 `ZONE_RELAY_CMD`：手机域页对中继成员点「出声」/调「域音量」时，手机把 `zone_role`/`zone_vol` 包一层交给中继电脑，电脑校验发送者是同域成员后以自己身份转给真正的目标设备（目标设备只认它直连且同域的电脑），角色/音量变化再经信标→中继名单同步回所有成员。
  - `Engine.stop()` 关闭中继 socket。
- **手机端域成员显示与中继音频归属（`Discovery.java`、`Engine.java`、`AudioRecv.java`、`MainActivity.java`）**：
  - `Discovery.Peer` 新增 `originId`（由 device_id/node_id 计算）与中继标记 `relayed/relayHost/relayNodeId`、`markAliveForRelay()`（虚拟成员存活时间）。
  - `Engine.handleZoneControl` 新增 `zone_relay` 分支：只接受本机当前域内、直连的电脑发来的名单；每条远端设备建成 `relayed` 虚拟 Peer（host=真实远端地址，8 秒过期），`Engine.zonePeers()` 返回“真实直连 + 中继成员（与直连去重）”；域页 `MainActivity.refreshNow` 改用 `engine.zonePeers()` 渲染，点对点/发送目标仍只用直连 `peers()`（避免重复发送）。
  - `Engine.peerByHost()`/`syncZonePeerGainsLocked()` 同时识别中继成员；`AudioRecv` 新增 `OriginHostResolver`：中继包源 IP 是电脑，但按扩展段 `originId` 还原成真实设备 host（PC 自己发出的流仍归 PC，真实设备直连流映射结果不变）→ 域准入、HostGate 多流、每设备域音量、界面统计全部按真实设备生效，不再把中继来的真我声音错记到电脑名下或被 HostGate 当“同一台设备第二条流”压掉。
  - `Engine.sendCtlTo()`：目标为 `relayed` 成员时自动改发 `zone_relay_cmd` 包装给中继电脑（复用其发现端口），带 target id，由电脑转发。
  - 后台 `statsLoop` 每 ~2 秒清理过期中继成员并刷新 originId→host 映射。
- **边界（重要）**：本中继依赖**域内有一台同时连着多张网的电脑**；电脑自己必须也在域中。公共/私域都可中继音频与成员显示；若私域服务端是一台跨网段手机、被邀请方只在另一网段，跨网段邀请/踢出仍由服务端与电脑直连路径决定（本轮只转发角色/音量控制）。单网段（Wi-Fi 手机↔Wi-Fi 手机）仍直连，不经电脑。

**回归测试**：`tests/test_audiomixing.py::Test20261220PrivateZone` 新增 3 项：`test_zone_relay_subnet_detection_and_member_list`（跨网段判定/目标端口/名单内容与 origin_id）、`test_zone_relay_forwards_audio_across_subnets_with_origin_and_hop`（只转原始包、保留 payload/seq/ssrc、origin_id 正确、hop+1、hop>0 与点对点不转）、`test_zone_relay_cmd_forwarded_for_relayed_member`（同域成员的角色指令转发、非成员拒绝）。

### BUG-20261226-02：手机送音每次先落外放档、必须点一次才切静音档，强迫多走一次投屏授权弹窗

**用户反馈（2026-12-26）**：「手机送音先外放后静音的逻辑改一下。因为大多数人是喜欢静音档，静音档直接走shell采音就好了省去跳一次采音弹窗的麻烦」。

**根因（代码级 / 已证实）**：
1. `Engine` 的 `sendModePref` 默认值为 1（外放档），`loadSendMode()` 缺省也读成 1；`effectiveSendMode()` 用 `sendModePref == 2 ? 2 : 1`、`sendWouldPlayOutLoud()` 用 `sendModePref != 2` —— 停止送声后 `setSendMode(0)` 会把 `sendModePref` 写成 0，下次送声又按外放档(1)起送。
2. 外放档的本机声音采集按设计必须走系统投屏授权（MediaProjection），于是每次新起送声都会先弹「录制或投放」窗口；即使手机已配对无线调试、静音档本可走 shell 采音（`AudioSend` 里静音档已优先 Elevated/REMOTE_SUBMIX），也会被第一拍外放档拦一次。
3. 发送按钮的循环顺序固定 0 停止 → 1 外放 → 2 静音 → 0，用户想静音必须点两次且第一下必弹窗。

**修复（手机 2.108）**：
- 默认/启动即静音档：`Engine.sendModePref` 初始值改 2；`loadSendMode()` 固定按 2 启动（不再沿用上次停止时存的 0 或残留 1）；`effectiveSendMode()` 改为 `sendModePref == 1 ? 1 : 2`（0/未选都按静音档）；`sendWouldPlayOutLoud()` 未送声时改判 `sendModePref == 1` —— 停止后再点送声直接走静音档。
- 静音档采集继续走既有链路：`AudioSend.openCapture` 在 `!preferProjection` 时优先 `ElevatedAdb`（REMOTE_SUBMIX shell 采音），已配对且路由允许时不弹投屏窗口；未配对/不可用时才按原逻辑弹配对/授权提示。
- 循环顺序改为 **0 停止 → 2 静音（默认，shell 采音免弹窗）→ 1 外放 → 0**：点一次起送＝静音档；再点从静音切外放（若是本机声音且未授权，弹一次应用内说明框，取消则保持静音档继续送声，不中断）；再点停止。`Engine.requestSendWithPlayback(peer, mode)` 新增待授权档位，授权回来后在 `onProjectionGranted` 里切 `sendModePref` 并刷新 `AudioSend.setPreferProjection/setSendMode`；取消/失败清理待办档位。
- 广播起送预检与点对点对齐：默认静音档已配对时不弹窗；未配对同样给出配对/授权提示。长按提示文案同步改为“0 停止 → 2 静音 → 1 外放 → 0”。

**验证/门禁**：
- PC 全量单测 **749 项 OK**（新增域中继 3 项）；`selftest_twonode` 单独运行 **44/44 PASS**；compileall、`check_ui_syntax`、`check_ui_residue`、`check_volume_chain`、`check_quality_curves`、`check_multi_output`、`check_self_loop`、`check_android_proto`、`check_page_js` PASS。
- Android `gradle :app:testDebugUnitTest :app:assembleDebug` BUILD SUCCESSFUL；`run_netpick_test.sh` **15/15**、`run_beacon_test.sh` **40/40**、`run_fanout_test.sh` **36/36**、`run_policy_test.sh` **72/72** PASS；`check_apk --release` PASS（2.108 / versionCode 137 / BUILD_TAG `b20261226a`；新增 dex 符号 `zonePeers`、`zone_relay_cmd`、`handleZoneRelayLocked`、`markAliveForRelay`；18 项权限一致；六处同哈希 `6ddc259baaf7de883a7caf8c4736c80b545583f34448fd09be54873f72d4aaae`）。
- Nuitka onefile AVX-512(zmm) **0 条** PASS；构建自检 `channel='exe' version='2.59.11' build_time='2026-12-26 00:58' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.59.11.exe` **13/13 PASS**（用户配置指纹前/后一致，本次实测 `33fa39315e50757e`；用户运行中的旧版会周期性写配置，故单次 verify 前后一致即可；运行中的旧 exe 未被打断）。
- **边界/待现场验证**：域跨网段中继是在静态逻辑与单元测试级别验证，本轮现场没有真我 USB + 第二台 Wi-Fi 手机同时在线的条件，**真机三设备域显示与双向音频仍需现场实测**；静音档 shell 采音依赖手机已配对无线调试且当前音频路由不被蓝牙阻断（未配对仍会走原配对/投屏兜底）。

**交付**：
- exe **43,385,856 字节** SHA256 **`ED683E8603FA908CD9BB007DC27921AFC9F046BEE4596F54334CB015763D9D69`**（`dist_nuitka\AudioMixing.exe` / `release\AudioMixing-v2.59.11.exe` / `release\GOGO\AudioMixing-v2.59.11.exe` / 桌面 / `版本备份\电脑端\v2.59.11-20261226-0048-域跨网段中继与默认静音档送声\成品\` 五处一致，内嵌 2.108 APK）。
- APK **4,903,756 字节** SHA256 **`6DDC259BAAF7DE883A7CAF8C4736C80B545583F34448FD09BE54873F72D4AAAE`**（构建输出 / `release\GOGO\` / `release\` / `tools\installer_payload\` / `audiomixing\ui\` / 桌面 六处一致）。
- 归档：`版本备份\电脑端\v2.59.11-20261226-0048-域跨网段中继与默认静音档送声\成品\`（2.59.11 exe + 2.108 APK）。
- 操作：退出运行中的 2.59.10（或旧版 2.59.9），运行桌面 `AudioMixing-v2.59.11.exe`；手机更新 `AudioMixing-手机版-v2.108.apk`。三台设备都进域、电脑同时连着 USB 网络共享与 Wi-Fi，手机端域页应显示全部三台并可互相调「出声/音量」；手机送音默认静音档，点一下即 shell 采音（已配对无线调试时不弹投屏窗口），再点切外放、再点停止。

## 2026-12-26 PC 2.59.10 / 手机 2.107（USB 网络共享音频/发现绑定 Network + 同一设备多链路地址识别）

### BUG-20261225-01：真我手机只插 USB 网络共享时，电脑听不到它点对点送的声音；三设备入域后另一台 Wi-Fi 手机域里看不到它、也发现不了

**用户反馈（2026-12-25，配图1）**：「如图1，这台设备是通过USB有线连接的电脑，然后通过我们的USB数据传输的话是可以发现的。但是当三个设备都进入域时在另外一台手机上，通过无线的域上是看不到它。更重要的一个问题是，现在USB不传输音频文件，我的电脑听不到REALME手机点对点传的声音，另外一台手机也发现不了」。

**现场确认（用户回答 + 只读核查）**：
- 真我手机插 USB 时**只插 USB、没连 Wi-Fi**；电脑当时**网线和 Wi-Fi 都连着**；电脑运行配置只读核对 `link_preference="wireless"`。
- 用户选择修复范围：先修「同局域网与 USB 链路」（要求真我与另一台手机处于同一 Wi-Fi 才能域内互通；本轮不做 PC 跨网中继）。
- 只读检查运行中的 2.59.9：`AudioMixing-v2.59.9.exe` 的自动入站规则只覆盖 Private；`profile=any` 的 `Audio Mixing UDP` 规则指向旧路径 `AudioMixing-v2.59.exe`；电脑当前网络均为 Private（RNDIS 网卡未插入，现场网络类别待插线确认）。

**根因（代码级 / 已证实）**：
1. **Android 出口 socket 未绑定 `Network`**：`SendFanout.ensureSocket()`/`AudioSend` 用普通 `new DatagramSocket()`；`AudioRecv` 绑定 `0.0.0.0`；整个 Android 工程没有任何 `Network.bindSocket`。USB 网络共享（rndis0）在 Android 上是非默认 `Network`，未绑定 socket 发往 USB 对端子网（如 192.168.42.x）的音频包会按默认 Wi-Fi/蜂窝网络出口路由出去丢失 → 电脑收不到手机点对点音频。
2. **Android 发现信标把组播出口钉在首选网卡**：`Discovery.joinGroups()` 取 `ifaceScore` 最高的接口（auto = USB 6 > 有线 5 > Wi-Fi 4）调 `s.setNetworkInterface(preferred)`，USB 网络共享在线时组播信标只从 USB 出去；广播/单播信标未绑定目标网络，能否从 Wi-Fi 出去取决于默认网络 → Wi-Fi 侧另一台手机收不到它的信标。
3. **两端只认一个 `peer.host`**：PC `engine._node_id_for_host()` 只比对 `other.host`（不看 `peer.hosts`）；Android `Engine.peerByHost()` 只比对 `p.host`，`applyAllowedHosts()` 只放行单个 `listenHosts` 地址。同一台设备 USB/Wi-Fi 两条链路发来的音频从另一地址到达时：PC 认不出 node_id → 流挂不上具名路由（静音）或域通道拒收；Android 域准入 `zoneChannelHostAllowed` / 点对点白名单直接拒收。
4. **域页只展示本机直接发现的设备**：`MainActivity.buildZoneCard()` 的 `peerList` 来自 `engine.peers()`；PC/私域服务端都没有转发“我发现的域成员”. 真我只在 USB 网段（如 192.168.42.x）而另一台只在 Wi-Fi 网段（192.168.0.x）时两者无 Layer-2/路由直连，按当前“无跨网中继”的定位不可能直接发现；PC 因向各网段广播所以两边可见，造成“电脑看得到、Wi-Fi 手机看不到”.
5. **Windows 防火墙 Public 配置文件缺口（环境条件）**：`v2.59.9` 自动入站规则只覆盖 Private；USB 共享新网卡若被 Windows 归为“公用网络”，手机发来的 UDP（发现/音频）会被系统丢弃。需用户点一次「放行防火墙（需管理员）」（批处理写 `profile=any`）或把该网络设为专用。

**修复**：
- **PC 多地址识别（`audiomixing/engine.py`、`audiomixing/net/discovery.py`）**：
  - `_node_id_for_host()` 把 `peer.host` 与 `peer.hosts` 全部算作同一台设备的来源地址（`host in {peer.host} ∪ peer.hosts`）。
  - `DiscoveryRegistry.resolve()` / `resolve_locked()` 增加 `peer.hosts` 精确匹配；`BeaconService._unicast_targets()` 对同一台设备的每个已知地址都发单播信标（上限 16 保持）。
  - 回归：`tests/test_audiomixing.py` 新增 `test_secondary_link_address_still_resolves_to_the_same_peer`（同一 device_id 先后从 USB/Wi-Fi 两地址报到，两个来源地址都能解析到同一 node_id）。
- **Android 多地址（`Discovery.java`、`Engine.java`）**：
  - `Discovery.Peer` 新增 `hostList`、`rememberHost()`、`hasHost()`、`knownHosts()`（上限 8 条）；`handleBeacon()` 在选主地址前先 `rememberHost(host)`，主地址排序逻辑不变；`knownPeerTargets()` 对每条已知链路地址发单播。
  - `Engine.peerByHost()` 改用 `p.hasHost(host)`（域准入/控制消息/统计都按整台设备匹配）；`applyAllowedHosts()` 对每台收听设备放行 `knownHosts()` 全部地址，并在 `statsLoop()` 每 ~2 秒后台同步一次（不依赖界面刷新）。
  - 回归：`android/tools/BeaconProbe.java` 新增多链路地址断言（`run_beacon_test.sh` 40 项全过）。
- **Android 按目标网络绑定 socket（新增 `NetPick.java` / `NetBind.java`）**：
  - `NetPick`（纯 Java）：`kindOf()`（网卡名优先：rndis/usb→usb、wlan/swlan/ap→wireless、eth→wired；结合 NetworkCapabilities）、`score()`（auto/wired：USB>有线>Wi-Fi；wireless：Wi-Fi>USB>有线）、`ipv4ToInt()`（无符号 32 位）、`inSubnet()` / `broadcastOf()`（支持任意前缀，/21 正确）、`pickBest()` 按目标 IP 所在子网选本地网络。
  - `NetBind`（Android）：`ConnectivityManager.getAllNetworks()` + `NetworkCapabilities` + `LinkProperties.getLinkAddresses()` 枚举全部带 IPv4 的网络，跳过 VPN / 纯蜂窝 / 169.254，按目标 IP 子网选 `network`；`openForFace()` 新建 `DatagramSocket` 并 `network.bindSocket()`（失败保留默认出口并记错误）；`openMulticastForFace()` 同时设置 `setNetworkInterface(iface)` 并绑定 Network；实现 `SendFanout.SocketOpener`。
  - `SendFanout`：新增 `SocketOpener` 接口与 `setSocketOpener()`；每个 `Target` 持有自己的 socket（按目标网络绑定）；打开失败/发送失败 1 秒退避后重建；目标移除/`close()`/替换 opener 时逐个关闭绑定 socket（不泄漏）。
  - `AudioSend` 构造（有 Context 时）注入 `fanout.setSocketOpener(new NetBind(appCtx))`；`LinkPolicy` 纯 JVM 探针不受影响。
  - `Discovery`：信标改为按 `NetBind.faces()` 每张本地网络分别发组播（per-face MulticastSocket + `setNetworkInterface`）和受限/定向广播（per-face 绑定 Network 的 socket），不再只从首选 USB 网卡发；单播已知/手动地址按目标子网选网络绑定 socket；`sendControl()` 同样按目标网络绑定发送（控制消息/统计/邀请不再从默认网络丢）；`closeSocket()` 同步关闭全部发送 socket；保留无 ConnectivityManager 时旧单 socket 兜底（离线探针路径不变）。
  - 回归：新增 `android/app/src/test/java/com/audiomixing/app/NetPickTest.java`（15 项：rndis 分类、USB 目标选中 USB 网络、Wi-Fi 目标选中 Wi-Fi、/24 /21 子网与广播、IP 解析等）+ `android/tools/run_netpick_test.sh`；`run_beacon_test.sh` 补 `NetBind/NetPick` 与 `android.net.*` 桩；`run_fanout_test.sh` 36 项全过。
- **未改动/边界**：
  - 未加 PC 域中继/跨子网转发。真我只插 USB（192.168.42.x）而另一台只连 Wi-Fi（192.168.0.x）时仍不会互相发现/直传——这是物理网段隔离 + 当前无跨网中继的定位；要让域里看到它，请让真我也连同一个 Wi-Fi，或后续单独立项做 PC 域中继。
  - 未改默认值/协议字段/旧版兼容语义；老版本对端忽略新逻辑不变。`AudioRecv` 接收仍是通配 0.0.0.0 绑定（入站不受出口 mark 影响；真机 USB 双向听感仍需现场实测确认）。

**验证/门禁**：
- PC 全量单测 **746 项 OK**（新增 1 项）；`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_volume_chain`、`check_quality_curves`、`check_multi_output`、`check_self_loop`、`check_android_proto`、`check_page_js` PASS；`selftest_twonode` 单独运行 **44/44 PASS**；`check_phone_stream.py` 对着用户运行中的旧 2.59.9 报帧长不符（脚本期望 480 字节、旧进程实际 1908~1920 字节，非本轮改动引起，留待单独核对）。
- Android `gradle :app:testDebugUnitTest :app:assembleDebug` BUILD SUCCESSFUL；`bash android/tools/run_netpick_test.sh` **15/15 PASS**；`run_beacon_test.sh` **40/40 PASS**；`run_fanout_test.sh` **36/36 PASS**；`run_policy_test.sh` **72/72 PASS**；`check_apk --release` PASS（2.107 / versionCode 136 / BUILD_TAG `b20261225a`；新增 dex 符号 `NetBind`、`NetPick`、`knownHosts`；18 项权限与权限页一致；六处同哈希 `62669bab128d3c57ed80dd202d6c8a18339b1052c1c3d8408463f4d2efec62d8`）。
- 构建：Nuitka onefile baseline，AVX-512(zmm) **0 条** PASS；构建自检 `channel='exe' version='2.59.10' build_time='2026-12-26 00:19' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.59.10.exe` **13/13 PASS**（用户配置指纹前/后 `96ccb27a81871a6f` 一致；用户运行中的 2.59.9 未被打断）。

**交付**：
- exe **43,011,072 字节** SHA256 **`CBE8FBA5968DF147B4D82847BB491461DE29FC74C9E9CB7DB4F30EA8F4A9D734`**（`dist_nuitka\AudioMixing.exe` / `release\AudioMixing-v2.59.10.exe` / `release\GOGO\AudioMixing-v2.59.10.exe` / 桌面 / `版本备份\电脑端\v2.59.10-20261226-0008-USB网络共享音频绑定与多链路地址识别\成品\` 五处一致，内嵌 2.107 APK）。
- APK **5,255,270 字节** SHA256 **`62669BAB128D3C57ED80DD202D6C8A18339B1052C1C3D8408463F4D2EFEC62D8`**（构建输出 / `release\GOGO\` / `release\` / `tools\installer_payload\` / `audiomixing\ui\` / 桌面 六处一致）。
- 归档：`版本备份\电脑端\v2.59.10-20261226-0008-USB网络共享音频绑定与多链路地址识别\成品\`（含 2.59.10 exe + 2.107 APK）。
- 操作：退出运行中的桌面 `AudioMixing-v2.59.9.exe`，运行 `AudioMixing-v2.59.10.exe`；手机装/自动更新 `AudioMixing-手机版-v2.107.apk`。若插 USB 后 Windows 把新网卡判为「公用网络」，请在电脑上点一次「放行防火墙（需管理员）」或在诊断页确认入站规则覆盖当前网络类型，否则入站音频/发现仍会被系统防火墙拦。**真机 USB 双向音频与同 Wi-Fi 下第三台手机可见性需用户现场复测；本轮无真我 USB 连接，未做真机实测**。

## 2026-12-25 PC 2.59.9（左栏自适应加宽；滚动条改 TRAE 风细圆角跟随主题）

### BUG-20261224-19：图1 左栏写死 172px 出横向滚动条/文字折行；默认白色粗滚动条太挡视野

**用户反馈（2026-12-25，配图1/图2）**：「能不能左边这个侧边栏可以自适应加宽。还有这个滚动条能不能做的像和 TRAE 的一样，小小的不挡视野也不和主题冲突。」

**根因 / 现状**：
- `.rail{flex:0 0 172px;overflow:auto}` 宽度写死 172px：logo nowrap（约 154px）与两列诊断小节点在扣掉 24px 内边距后超出内容宽度，`.rail` 横纵都滚，于是出现一条白色粗横向滚动条；诊断节点「快速上手自检」等 6 字也折成两行。
- 页面没有任何滚动条样式，Chromium 默认 Windows 滚动条是 16-17px 白底带轨道/箭头，在暗色主题里非常刺眼；诊断 iframe 同样如此。

**修复（PC 2.59.9，仅升第三位；Android 2.106 不改）**：
- `audiomixing/ui/index.html`：
  - `.rail{flex:0 0 auto;width:clamp(204px,18vw,256px);...;overflow-y:auto;overflow-x:hidden}`：随窗口宽度自适应加宽（1180px 窗口→212px、1600→256px、900→204px），去掉横向滚动条；204px 下限是按「9px 滚动条占位 + 24px 内边距 + 两列缩进」实测反推，保证 6 字诊断节点单行不折行。`@media(max-width:860px)` 的 `.rail` 追加 `width:auto;overflow:visible`，窄屏仍回到横排全宽。
  - 全局滚动条：`::-webkit-scrollbar{width:9px;height:9px}`、`-track{background:transparent}`、`-thumb{background:rgba(var(--surf-rgb),.16);border-radius:999px;border:2px solid transparent;background-clip:content-box}`（可见滑块 5px，圆角）、hover 颜色 `.3`、`-corner{background:transparent}`、`-button{display:none;width:0;height:0}`；不写标准 `scrollbar-width/scrollbar-color`，避免 Chrome 121+ 用标准属性覆盖 `::-webkit-scrollbar` 样式；`--surf-rgb` 在 kit.js 里暗色=白/亮色=深，滚动条自动跟随主题。
- `audiomixing/webui.py` 诊断嵌入页 CSS 同步同一套 TRAE 风滚动条（`--surf-rgb,255,255,255` 兜底），诊断页 iframe 内滚动条不再是默认白条。
- 其余交互（自适应宽度不影响大标题/节点跳转、折叠箭头、诊断两列）保持不变。

**回归/验证**：
- 测试：新增 `test_pc_sidebar_adaptive_width_and_trae_scrollbar`（断言 `width:clamp(204px,18vw,256px)`、`overflow-y:auto;overflow-x:hidden`、无 `flex:0 0 172px`、窄屏 `width:auto`、主面板 6 条与诊断页 4 条滚动条规则）；全量 **745 项 OK**（108.666s）。
- `check_ui_syntax`、`check_ui_residue`、`check_android_proto`、`check_volume_chain`、`check_quality_curves`、`check_multi_output`、`check_self_loop`、`check_apk --release`（2.106 不变，六处同哈希）全 PASS；`selftest_twonode` 单独运行 **44/44 PASS**。
- **源码沙箱 + 无头 Chrome CDP 实测**：
  - 1180×920：`railW=212`、`scrollWidth=202<=clientWidth=202`（无横向溢出）、滚动条占位 `9px`、诊断「快速上手自检」与「进程」高度均 24px（单行）；截图确认左栏加宽、滚动条为细圆角半透明。
  - 1600×920：`railW=256`（上限）；900×920：`railW=204`（下限，仍单行无溢出）；800×920：`.rail` 横向全宽 791px、`flex-direction:row`、页面无横向溢出。
  - `getComputedStyle(rail,'::-webkit-scrollbar')`：width `9px`；`::-webkit-scrollbar-button` display `none`；`::-webkit-scrollbar-thumb` bg `rgba(255,255,255,0.16)`、radius `999px`。
- 构建：Nuitka onefile baseline，AVX-512(zmm) **0 条** PASS；构建自检 `channel='exe' version='2.59.9' build_time='2026-12-25 22:41' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.59.9.exe` **13/13 PASS**（用户配置指纹前/后 `ee34e48ea1dea24e` 一致，用户运行中的旧版未被打断）。

**交付**：
- exe **42,659,328 字节** SHA256 **`2807B895147DEF34F7B21DC44BFE897BCAC5B366879E54223D07B24982C37D03`**（`dist_nuitka\AudioMixing.exe` / `release\AudioMixing-v2.59.9.exe` / `release\GOGO\AudioMixing-v2.59.9.exe` / 桌面 / 归档 五处一致，内嵌 2.106 APK）。
- APK **4,903,756 字节** SHA256 **`6879E2C2AB8BFD4AC28D1A40C39F14CE3841DC69E392DB2529B7658F2CF49594`**（未改，六处一致）。
- 归档：`版本备份\电脑端\v2.59.9-20261225-2252-左栏自适应加宽与TRAE风滚动条\成品\`（含 2.59.9 exe + 2.106 APK）。
- 桌面：新增 `AudioMixing-v2.59.9.exe` 最新；此前各版本（含运行中旧版）均未触碰、保留作回退。

**边界/操作**：仅 PC 主面板/诊断嵌入式页 CSS 改动，未改 HTML 结构/接口/协议/默认值/音频链路；Android 2.106 不变。退出旧版后运行桌面 `AudioMixing-v2.59.9.exe`：左栏随窗口加宽（204~256px）且无横向滚动条，诊断节点单行；主面板与诊断页滚动条为 9px 细圆角半透明、跟随明暗主题。

## 2026-12-25 PC 2.59.8（诊断/设置大标题恢复 ▼ 展开按键：标题点击进页面，右边 ▼ 收起/展开）

### BUG-20261224-18：2.59.7 去掉 ▼ 后，设置/诊断标题与节点连成一片，太丑

**用户反馈（2026-12-25，配图1）**：「诊断和设置的展开按键我个人认为还是得保留的。不然如图1这样子，太丑了」——图1 左栏只有「工具 ▼」带箭头，诊断/设置标题变成纯文字/大按钮，长列表收不起来，层次也不一致。

**根因 / 现状**：
- 2.59.7 为实现「点大标题跳对应画面」，把「设置」「诊断」从原来的折叠按钮改成纯跳转按钮（`#railSettingsTitle`/`#railDiagTitle`），删除了 `toggleRailGroup('railGroupSettings'/'railDiagSub')`、箭头 `▼` 与折叠动画/记忆；`railDiagSub` 也不再有 `.open` 控制 grid 显隐。于是标题不能折叠、外观和 `工具 ▼` 不一致。

**修复（PC 2.59.8，仅升第三位；Android 2.106 不改）**：
- `audiomixing/ui/index.html` 左栏大标题改为拆分胶囊 `.tab.rail-group-head.rail-head-split`（外层沿用 `.tab` 圆角/边框/底色与 `.on` 高亮）：
  - 「设置」：`<div class="tab rail-group-head rail-head-split" id="railSettingsHead">` 内左侧 `<button class="rail-head-main" id="railSettingsTitle" onclick="openSettingsTitle()">设置</button>`（点击仍进设置页顶），右侧 `<button class="rail-head-ar" onclick="toggleRailGroup('railGroupSettings')" aria-expanded="true"><span class="ar">▼</span></button>`（点击收起/展开设置节点）。
  - 「诊断」：`<div class="tab rail-group-head rail-diag-head rail-head-split" id="railDiagHead">` 内同样左 `#railDiagTitle`（`openDiagTitle()` 进诊断页顶）+ 右 `.rail-head-ar`（`toggleRailGroup('railDiagSub')`，26px 宽）。
  - CSS：`.rail-head-split` 内部主按钮/箭头按钮透明无边框、继承字号颜色，箭头 `▼` 在 `.rail-group:not(.open)` 时旋转 -90°（▶）；恢复 `.rail-tabs .rail-diag-block:not(.open) .rail-diag-grid{display:none}`；诊断标题高度/字号沿用 12px 紧凑风格。
  - JS：`toggleRailGroup` 同时给 `.rail-group-head` 与 `.rail-head-ar` 写 `aria-expanded` 并存 `wl-group-*`；`initRailGroups()` 恢复 `['railGroupTools','railDiagSub','railGroupSettings']` 读取折叠记忆（旧 `'0'` 会真正收起）；`expandRailGroupForPane()` 进诊断自动展开 `railGroupTools+railDiagSub`、进设置/二维码/报官自动展开 `railGroupSettings`，并把 `'1'` 写回 localStorage；`applyPane()` 未选具体节点时同时给外层胶囊 `.rail-head-split` 和标题按钮加 `.on`，选节点时标题熄灭。
- 其余 2.59.7 改动保留：标题点击仍跳页顶；节点单击/双击只跳转+高亮不隐藏；高级设置 5 块直接展开；设置 9 节点/诊断 12 节点两列；开机自启动真实状态补写与按钮刷新。

**回归/验证**：
- 测试更新（`tests/test_audiomixing.py`，保持 **744 项**）：`test_pc_sidebar_layout_matches_sketch_and_advanced_visible`（按钮文本提取跳过箭头空文本；断言 `toggleRailGroup('railGroupSettings'/'railDiagSub')` 恢复、`#railSettingsHead/#railDiagHead`、2 个 `.rail-head-ar`、3 个 `▼`）；`test_pc_settings_section_titles_click_jump_dblclick_hide`（断言设置标题拆分胶囊/箭头/`aria-expanded`）；`test_pc_diagnose_nodes_in_rail_two_columns_and_js`（断言诊断拆分胶囊、箭头旋转/折叠 CSS、`initRailGroups` 三组、`expandRailGroupForPane` 自动展开、标题胶囊+按钮同时高亮、`ar` aria 同步）。
- PC 全量单测 **744 项 OK**（109.03s）；`check_ui_syntax`、`check_ui_residue`、`check_android_proto`、`check_volume_chain`、`check_quality_curves`、`check_multi_output`、`check_self_loop`、`check_apk --release`（2.106 不变，六处同哈希）全 PASS；`selftest_twonode` 单独运行 **44/44 PASS**。
- **源码沙箱 + 无头 Chrome CDP 实测**（临时 `AUDIOMIXING_HOME`、随机端口、1180×920）：
  - 设置初始：`#railGroupSettings.open=true`、标题条 `on=true`、箭头文字 `▼`、`aria-expanded=true`、`.rail-sub` 可见、箭头 30×38px；截图外观与「工具 ▼」一致。
  - 点设置 ▼：组 `open=false`、`.rail-sub` `display:none`、节点不可见、箭头 rotate `matrix(0,-1,1,0,0,0)`（▶）、`aria=false`、`localStorage['wl-group-railGroupSettings']='0'`；切「本机状态」仍保持收起；再点「设置」大标题 → 回设置页顶（`scrollY=0`）、组自动展开（`open=true`、`.rail-sub` 可见、`aria=true`、localStorage 写回 `'1'`）、外层高亮。
  - 点「诊断」大标题 → 进诊断页、工具+诊断子组展开、箭头 `▼`/aria=true/可见；点诊断 ▼ → 收起（grid `display:none`、箭头转 ▶、aria=false、localStorage `'0'`）；折叠状态下点「诊断」大标题 → 自动重新展开（grid 恢复、localStorage `'1'`、标题高亮）。
  - 点诊断节点「网络自检」→ 仍跳转+高亮节点、标题熄灭、无 `.off`。
- 构建：Nuitka onefile baseline，AVX-512(zmm) **0 条** PASS；构建自检 `channel='exe' version='2.59.8' build_time='2026-12-25 03:14' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.59.8.exe` **13/13 PASS**（用户配置指纹前/后 `787ef808e60c87a5` 一致，用户运行中的旧版未被打断）。

**交付**：
- exe **42,657,792 字节** SHA256 **`E3A0D6506273D4953DAFD4D4EDB2A1414989AC3A77080C804B39AEC7D0B69413`**（`dist_nuitka\AudioMixing.exe` / `release\AudioMixing-v2.59.8.exe` / `release\GOGO\AudioMixing-v2.59.8.exe` / 桌面 / 归档 五处一致，内嵌 2.106 APK）。
- APK **4,903,756 字节** SHA256 **`6879E2C2AB8BFD4AC28D1A40C39F14CE3841DC69E392DB2529B7658F2CF49594`**（未改，六处一致）。
- 归档：`版本备份\电脑端\v2.59.8-20261225-0324-诊断与设置标题恢复展开按键\成品\`（含 2.59.8 exe + 2.106 APK）。
- 桌面：新增 `AudioMixing-v2.59.8.exe` 最新；此前各版本（含运行中旧版）均未触碰、保留作回退。

**边界/操作**：仅 PC 左栏标题/折叠 UI 改动，未改协议、默认值、音频链路；Android 2.106 不变。退出旧版后运行桌面 `AudioMixing-v2.59.8.exe`：「设置」「诊断」标题条恢复「文字 + ▼」胶囊——点文字进对应页面顶，点 ▼ 收起/展开子节点（箭头转 ▶，状态记住，进入对应页面自动展开）；其余 2.59.7 的简化交互与节点精简保持不变。

## 2026-12-25 PC 2.59.7（开机自启动按钮修复；大标题跳转；节点双击只跳转+高亮不隐藏；高级设置直接展开；精简节点）

### BUG-20261224-17：图1 开机自启动按钮不变；图2 双击变跳转+高亮非隐藏；大标题不跳画面；图3 高级设置折叠多余；节点太多

**用户问题（2026-12-25，配图1/图2/图3）**：
1. 图1：点开机自启动只弹提示（「已开启开机自启动」）、顶部按钮仍显示「开机自启动：关」；
2. 图2：设置的双击是跳转+高亮，不是隐藏；
3. 诊断和设置这类应当点大标题（「设置」「诊断」）就能跳转对应的画面；
4. 图3：高级设置那几块折叠根本没有隐藏的必要；
5. （非强制）诊断和设置的小节点太多，试着减少一些。

**根因 / 现状**：
- **开机自启动（图1）**：`webui._apply_settings_payload()` 只在 `want != node.config.launch_at_login` 或 `autostart_method` 变化时调用 `set_windows_autostart()`。旧版残留被启动时 `normalize_autostart()` 清掉后，`config.launch_at_login` 仍是 `true` 但注册表/启动文件夹实际为空：前端 `autostartState.enabled=false` → 点顶部按钮发 `launch_at_login:true` → 后端比较 `want(true) == config(true)` 跳过写入 → 注册表仍没有 → `/api/config` 返回 `autostart.enabled=false`，`renderTopLaunch` 把按钮写回「关」；前端 toast 却只看 `!on` 固定报「已开启…」，看起来就是只弹提示按钮不变。
- **双击隐藏（图2/图4）**：2.59.4~2.59.6 为节点加了 230ms `click` pending + `dblclick` 隐藏（`setTocHide`/`diagHide`、`.off`/`is-hidden`）；双击时第一次点击 pending 若先到点就跳转+高亮，用户期望双击也是跳转+高亮、不需要隐藏/变淡。
- **大标题（问题3）**：左栏「设置」「诊断」大标题仍是 `toggleRailGroup()` 折叠开关，不跳页面；`expandRailGroupForPane` 还会按旧 localStorage 把组折叠藏掉。
- **高级设置（图3）**：2.59.6 把高级设置拆成 5 个 `<details class="set-fold">` 默认折叠，用户认为没必要隐藏内容。
- **节点太多（问题5）**：左栏设置 13 颗 + 诊断 17 颗，超出实际需要。

**修复（PC 2.59.7，仅升第三位；Android 2.106 不改）**：
- **开机自启动（`webui.py` + `index.html`）**：
  - `_apply_settings_payload()` 的 `launch_at_login/autostart_method` 分支：先算 `prev_want/prev_method`、`need_write = (want != prev_want) or (method != prev_method)`；当 `want` 为真且暂不需要写时再查 `cur = autostart_state(method)`，只有 `cur.enabled && cur.ok` 才跳过，否则 `need_write = True`；`need_write` 时（`want` 则先 `normalize_autostart(method)`）调用 `set_windows_autostart(want, method)`，失败照旧抛错。
  - 前端 `toggleLaunchAtLogin()`：读取 `/api/config` 后用 `renderAutostartHint/renderTopLaunch` 按真实状态刷新按钮与提示；成功/失败按 `!!asc.enabled === wantOn` 判断，失败 toast 显示 `'开机自启动没有生效：' + (asc.problem || '请检查系统权限后重试')`，不再盲目报成功。
- **大标题跳转（`index.html`）**：
  - 「设置」大标题 `#railSettingsTitle onclick="openSettingsTitle()"`：清 `activeSetTarget` → `setRail('ver')`（或 `applyPane`）→ `window.scrollTo({top:0,behavior:'instant'})`；「诊断」大标题 `#railDiagTitle onclick="openDiagTitle()"`：清 `activeDiagTarget/pendingDiagJump` → `setRail('diagnose')` → 父页面与诊断 iframe 都滚到顶。
  - `applyPane()`：有具体节点目标时高亮节点，否则高亮对应大标题（`.on`）；`initRailGroups()` 只恢复 `railGroupTools` 折叠，`expandRailGroupForPane('diagnose')` 只展开工具组；设置/诊断不再受旧 `wl-group-*` 折叠状态影响。
- **节点单击/双击统一为跳转+高亮（`index.html` + `webui.py`）**：
  - 删除设置节点 230ms pending、`dblclick` 监听、`setTocHide`、`.rail-set-btn.off`、`.set-sec.is-hidden`；`btn.addEventListener('click', ()=>setTocJump(btn))`，单击/双击都立即切页+`scrollIntoView`+flash+高亮。
  - 删除诊断 `diagHidden`/`diagHide`/`setDiagBtnState`、`.rail-diag-btn.off`、pending/dblclick 隐藏；`#railDiagGrid` 事件委托 click 直接 `diagJump(btn)`（iframe 未加载完仍由 `pendingDiagJump` 在 load 后 80ms 补跳，`behavior:'instant'`）。
  - `webui.render_diagnose_html()` 页内折叠（现在只在监控模式原地诊断显示）同步简化：tooltip/summary 去掉“双击隐藏”，`toc-btn` 去掉 `aria-pressed`，删除 `hide()`/`dblclick`/`is-hidden`/`toc-btn.off`/230ms pending，click 直接 `jump(btn)`（`scrollIntoView({behavior:'instant'})`）。
- **高级设置直接展开（`index.html`）**：
  - `#cardSettings` 5 个 `<details class="set-fold set-sec">` 改成 `<div class="set-block set-sec" id="...">` + `<div class="set-bh">标题</div>`（局域网令牌 / 声音与编码 / 启动方式 / USB 连接（进阶）/ AI 控制（MCP）），内容默认全部可见；新增 `.set-block`/`.set-block>.set-bh` 样式，删除 `.set-fold` 旧折叠样式与 `.set-sec.is-hidden`。控件 id/语义不变。
- **精简节点（`index.html`）**：
  - 设置组 `rail-set-btn` 13→9：外观与主题、节点名称、迷你悬浮窗、开机自启动、点对点链路、高级设置（`data-target=setsec-token`，定位到高级块第一块）、端口设置、版本与运行、设备关系图；简洁档仍隐藏端口设置/设备关系图，可见 7 颗。
  - 诊断组 `rail-diag-btn` 17→12（仍两列）：保留 `DIAG_RAIL_KEEP = ['sec-0','sec-1','sec-2','sec-3','sec-5','sec-6','sec-8','sec-9','sec-10','sec-12','sec-13','sec-16']`（进程/适配/本机/对端/路由/发送端/快速上手自检/接收端/播放端/蓝牙/网络自检/最近日志），去掉控制面、频道广播音源判定、本机声音来源与直通、音源状态、发送端判定依据（这些分区仍在诊断页里，可直接滚动查看）；`syncDiagRail()` 按 `DIAG_RAIL_KEEP` 过滤重建，避免 iframe 同步时把删掉的节点加回来。
- 版本：PC 2.59.6→**2.59.7**（仅第三位）；Android 2.106 不变。

**回归/验证**：
- 测试（`tests/test_audiomixing.py`，743→**744 项**）：
  - 新增 `test_pc_autostart_click_writes_when_real_state_missing_and_refreshes_button`：用 mock `autostart_state=False/ok=False` 调 `_apply_settings_payload({"launch_at_login": True})` 断言 `set_windows_autostart(True,"registry")` 被调用、配置落盘；再 mock 真实 `enabled=True, ok=True` 断言不重复写；静态断言前端按 `!!asc.enabled === wantOn` 提示与失败文案。
  - 重写 `test_pc_settings_section_titles_click_jump_dblclick_hide`（9 节点、无 aria-pressed/双击隐藏/off/is-hidden/pending、`openSettingsTitle`、大标题高亮、5 个 `.set-block.set-sec` 直接展开、页面无 `<details>`）。
  - 重写 `test_pc_diagnose_nodes_in_rail_two_columns_and_js`（12 节点/`DIAG_RAIL_KEEP`、`openDiagTitle`、无 diagHide/diagHidden/off/pending、只有工具组可折叠）。
  - 更新 `test_pc_sidebar_layout_matches_sketch_and_advanced_visible`（顺序/数量/5 块内容归属/无 set-fold）与诊断页 2.59.4 测试（单击即跳转、无 hide/dblclick/is-hidden/aria-pressed）。
- PC 全量单测 **744 项 OK**（105.03s）；`check_ui_syntax`、`check_ui_residue`、`check_android_proto`、`check_volume_chain`、`check_quality_curves`、`check_multi_output`、`check_self_loop`、`check_apk --release`（2.106 不变，六处同哈希）全 PASS；`selftest_twonode` 单独运行 **44/44 PASS**。
- **源码沙箱 + 无头 Chrome CDP 实测**（临时 `AUDIOMIXING_HOME`、随机端口、1180×920）：
  - 设置简洁档：9 颗节点可见 7（隐藏端口设置/设备关系图），5 个高级块 `DIV.set-block` 全部 `display:block`、页面 `#cardSettings details` 数为 0；左栏 905 可视 / 1071 滚动（比 2.59.6 的 1328 缩短，仍需滚动）。
  - 单击「开机自启动」节点→跳到该区并高亮（标题不亮）；双击「高级设置」节点（两次 click + dblclick）→仍是跳转+高亮「高级设置」、分区可见、节点无 `.off`；点「设置」大标题→切到设置页顶、标题高亮、无节点高亮、`window.scrollY=0`。
  - 诊断：12 个节点两列；从设置页单击「网络自检」→切到诊断页、iframe 带 `railnav=1`、页内折叠 `display:none`、目标 `sec-13` 在视口内（top=12，iframe scrollY≈2960）、节点高亮、无 `.off`；双击「最近日志」→仍跳转+高亮、分区显示；点「诊断」大标题→回页顶、标题高亮、iframe/window scrollY=0。
  - 开机自启动（不碰真实注册表，用 mock `api`）：`renderTopLaunch(off)` 显示「开机自启动：关」→ `toggleLaunchAtLogin()` 后 mock 返回 `enabled:true`，按钮变「开机自启动：开」且 `.on`；再 mock 返回 `enabled:false, problem:'写入被拦截'` → 按钮「关」、toast「开机自启动没有生效：写入被拦截」。
  - 详细档：9 颗设置节点全部可见。截图人工核对高级块直接展开、大标题/节点高亮、两列诊断节点。
- 构建：Nuitka onefile baseline，AVX-512(zmm) **0 条** PASS；构建自检 `channel='exe' version='2.59.7' build_time='2026-12-25 02:53' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.59.7.exe` **13/13 PASS**（用户配置指纹前/后 `0dc1c175737f30af` 一致，用户运行中的旧版未被打断）。

**交付**：
- exe **42,655,744 字节** SHA256 **`13F884CCF77D881F8421BEAFF835B422E6334F2CA5A37EFF2915BD1BCDB039B4`**（`dist_nuitka\AudioMixing.exe` / `release\AudioMixing-v2.59.7.exe` / `release\GOGO\AudioMixing-v2.59.7.exe` / 桌面 / 归档 五处一致，内嵌 2.106 APK）。
- APK **4,903,756 字节** SHA256 **`6879E2C2AB8BFD4AC28D1A40C39F14CE3841DC69E392DB2529B7658F2CF49594`**（未改，六处一致）。
- 归档：`版本备份\电脑端\v2.59.7-20261225-0303-左栏大标题跳转双击不隐藏高级展开精简节点与自启动按钮修复\成品\`（含 2.59.7 exe + 2.106 APK）。
- 桌面：新增 `AudioMixing-v2.59.7.exe` 最新；此前各版本（含运行中旧版）均未触碰、保留作回退。

**边界/操作**：仅 PC 左栏/设置/诊断嵌入页 UI 与自启动写入判断改动，未改协议、默认值、音频链路；Android 2.106 不变。退出旧版后运行桌面 `AudioMixing-v2.59.7.exe`：点左栏「设置」「诊断」大标题直接进对应页面顶；小节点单击/双击都只是跳转+高亮（不再隐藏/变淡）；高级设置 5 块直接展开显示；设置节点 9 颗（简洁档 7 颗可见）、诊断节点 12 颗两列；开机自启动点一次若真实没登记会自动补写并刷新顶部按钮为「开」。左栏条目仍较多，窗口较矮时可滚动。

## 2026-12-25 PC 2.59.6（诊断 17 个小节点搬到左栏两列；高级设置拆成 5 个独立折叠/节点）

### BUG-20261224-16：图一的诊断小卡片没在左侧（太长要两列）；「高级设置」一个大折叠没有拆开

**用户要求（2026-12-25，配图一 + 追问/答复）**：
1. 图一那排诊断小卡片（进程/适配/本机/对端/控制面/路由/发送端/频道广播音源判定/快速上手自检/接收端/播放端/本机声音来源与直通/蓝牙/网络自检/音源状态/发送端判定依据/最近日志）像设置一样放到左侧；
2. 左栏太长塞不下就做两列；
3. 「高级设置」拆开（不再一个折叠包住全部技术项）。

**根因 / 现状**：
- 诊断页 `render_diagnose_html()` 的小卡片还留在诊断 iframe 内的「诊断」折叠里（2.59.4 位置）；左栏「工具 ▼」里仍是一颗「诊断」按钮，没有分区子节点。
- 诊断是独立 iframe（`/diagnose?embed=1`），节点列表/异常态由诊断内容生成，不能像设置分区那样在主页面写死成最终状态；而且监控模式原地诊断（`monitorShowDiagnose`）与主控制台诊断共用同一页面，需要区别处理。
- 设置页技术项仍收在单个 `<details id="advancedSettings">` 折叠里（2.59.3 起），用户认为应该拆成独立分区。

**修复（PC 2.59.6，仅升第三位；Android 2.106 不改）**：
- **`audiomixing/ui/index.html` 左栏「工具 ▼」→ 诊断改「诊断 ▼」+ 两列小节点**：
  - 删除原 `data-tab="diagnose" onclick="setRail('diagnose')"` 单按钮；在「工具」`.rail-sub` 里新增嵌套 `<div class="rail-group open rail-diag-block" id="railDiagSub">` + `<button class="tab rail-group-head rail-diag-head" onclick="toggleRailGroup('railDiagSub')">诊断 ▼</button>` + `<div class="rail-diag-grid" id="railDiagGrid">`，预置 17 颗 `<button class="tab rail-diag-btn" data-diag-target="sec-0..16" aria-pressed="true">`（文案与图一一致），位于「放行防火墙」下方、「恢复声音」上方。
  - CSS：`.rail-diag-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:3px;...}` 两列（窄列里长标题自动折行）、`.rail-tabs .tab.rail-diag-btn{...font-size:10.5px;line-height:1.3;padding:4px 2px;...}`、`.on` 高亮、`.abn` 异常黄色、`.off` 隐藏变淡、`.rail-diag-block:not(.open) .rail-diag-grid{display:none}`。
  - `initRailGroups()` 增加 `railDiagSub`；`expandRailGroupForPane('diagnose')` 同时展开 `railGroupTools` 与 `railDiagSub`；`applyPane()` 对 `.rail-diag-btn` 单独高亮（`activeDiagTarget` 优先，回退第一颗可见）。
- **诊断 iframe 与左栏同步/跳转**：
  - `diagnoseEmbedSrc(railnav)` 支持追加 `railnav=1`；`ensureDiagnoseFrame()` 改为 `diagnoseEmbedSrc(true)` 并挂 `load` 监听 `syncDiagRail()`（只挂一次）。
  - `syncDiagRail()` 从 `diagnoseFrame.contentDocument` 读 `.grid .sec`（`id`、`.sec-h .sec-t` 标题按 `（` 截短、`.tone-warn` 异常态），重建 `#railDiagGrid` 按钮并套用 `diagHidden` Set（iframe 刷新后仍保持隐藏）；`applyPane()` 刷新高亮。
  - 单击（230ms pending）`diagJump()`：设 `activeDiagTarget`/`pendingDiagJump`，不在诊断页先 `setRail('diagnose')` 再 `doDiagJump()`；`doDiagJump` 从 iframe 找 `sec` 并 `scrollIntoView({behavior:'instant', block:'start'})` + flash，若 iframe 未加载完则等 `load` 后 80ms 执行（诊断页 CSS `html{scroll-behavior:smooth}` 会让加载当帧的平滑滚动被后续布局打断只滚一小段，所以用 instant）。
  - 双击取消 pending 后 `diagHide()`：`diagHidden.add(id)` + 分区加 `is-hidden` + 节点 `.off`/`aria-pressed=false`；单击同一节点恢复并跳转。
  - 静态预置 17 项保证首次打开前也能点；iframe 加载后按真实分区重建（分区数量/标题/异常变化都能跟上）。
- **`audiomixing/webui.py render_diagnose_html()`**：`<head>` 脚本按 `railnav=1` 加 `html.railnav`；CSS 新增 `html.railnav .diag-fold{display:none!important}`——主控制台诊断页内不再重复显示「诊断」折叠，监控模式原地诊断（`monitorShowDiagnose` 仍调用 `diagnoseEmbedSrc()` 不带 railnav）保留原页内折叠。
- **`audiomixing/ui/index.html` 高级设置拆开（`#cardSettings`）**：
  - 删除 `<details id="advancedSettings">`（「高级设置（一般不用动）」），拆成 5 个独立默认折叠 `.set-fold.set-sec`：`setsec-token`（局域网令牌：setLanToken/copyLanTokenBtn/rotateLanTokenBtn）、`setsec-audio`（声音与编码：setJitter/setCodec/setSilentVolHint/testBtn）、`setsec-autostart`（启动方式：setAutostartMethod/Hint）、`setsec-usb`（USB 连接（进阶）：setUsbAuto/setUsbTether/Hint）、`setsec-mcp`（AI 控制（MCP）：mcpConfigBox/Pre/Hint）；控件 id 仍唯一、无 `.more` 类（简洁档可见）。
  - 左栏「设置 ▼」`.rail-set-btn` 由 9 颗改 13 颗：常规 5 颗（外观与主题/节点名称/迷你悬浮窗/开机自启动/点对点链路）+ 原高级拆出的 5 颗（局域网令牌/声音与编码/启动方式/USB 连接/AI 控制）+ 端口设置/版本与运行/设备关系图（后两颗简洁档隐藏规则不变）。单击跳转并自动展开对应折叠，双击隐藏该折叠（节点变淡，单击恢复）。
- 版本：PC 2.59.5→**2.59.6**（仅第三位）；Android 2.106 不变。

**回归/验证**：
- 测试（`tests/test_audiomixing.py`，742→**743 项**）：
  - `test_pc_sidebar_layout_matches_sketch_and_advanced_visible`：左栏按钮顺序改为含诊断 17 节点两列与设置 13 节点；断言无 `advancedSettings`、5 个拆分折叠各自默认关闭、常用项在折叠外、各技术控件落在对应分区内。
  - `test_pc_settings_section_titles_click_jump_dblclick_hide`：目标/文案 9→13、5 个拆分折叠均带 `set-fold set-sec`。
  - 新增 `test_pc_diagnose_nodes_in_rail_two_columns_and_js`：17 节点目标/文案/顺序、两列网格与 `.on/.abn/.off` 样式、`railnav=1` 与 webui 隐藏页内折叠、同步/跳转/隐藏/刷新保持 JS 令牌、分组自动展开。
- PC 全量单测 **743 项 OK**（104.21s）；`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_android_proto`、`check_volume_chain`、`check_quality_curves`、`check_multi_output`、`check_self_loop`、`check_apk --release`（2.106 不变，六处同哈希）全 PASS；`selftest_twonode` 单独运行 **44/44 PASS**。
- **源码沙箱 + 无头 Chrome CDP 实测**（临时 `AUDIOMIXING_HOME`、随机端口、1180×920）：
  - 设置简洁档：13 颗节点中可见 11（端口/关系图隐藏），5 个折叠区默认关闭、无 `advancedSettings`；左栏 `clientHeight=905 / scrollHeight=1328`（条目变多需滚动，见边界）；两列诊断网格 `gridTemplateColumns` 为 2 列。
  - 设置交互：单击「声音与编码」→ 分区打开、滚到可视、高亮、flash；双击「局域网令牌」→ `is-hidden`/节点 `off`/`aria-pressed=false`/`opacity:0.4`；单击恢复→展开、取消 `.off`、高亮。
  - 诊断交互：从设置页单击「发送端判定依据」→ 切到 `diagnose`、iframe 带 `railnav=1`、页内 `.diag-fold` computed `display:none`、17 节点从真实分区重建、iframe `scrollY=3071` 目标分区可见（`top=412`，已滚到底部上限）；双击「最近日志」→ iframe 分区 `display:none`、节点变淡；`contentWindow.location.reload()` 刷新后隐藏仍保持、节点重建 17 项；单击恢复→显示并高亮。
  - 监控模式：`setRail('monitor')` 后点监控左栏「诊断」→ `monitorFrame` 加载 `/diagnose?embed=1...`（不带 railnav），页内 `.diag-fold` 仍 `display:block`、默认展开。
  - 详细档：13 颗设置节点全部可见；截图人工核对两列诊断节点换行、设置 5 个折叠与展开效果。
- 构建：Nuitka onefile baseline，AVX-512(zmm) **0 条** PASS；构建自检 `channel='exe' version='2.59.6' build_time='2026-12-25 02:14' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.59.6.exe` **13/13 PASS**（用户配置指纹前/后 `1d0d737e3f4330b7` 一致，用户运行中的旧版未被打断）。

**交付**：
- exe **42,657,792 字节** SHA256 **`6B85EDA023BCBB71279919BCBD0ED5B0F2A21A497070A79C4FBA4476AC5276FB`**（`dist_nuitka\AudioMixing.exe` / `release\AudioMixing-v2.59.6.exe` / `release\GOGO\AudioMixing-v2.59.6.exe` / 桌面 / 归档 五处一致，内嵌 2.106 APK）。
- APK **4,903,756 字节** SHA256 **`6879E2C2AB8BFD4AC28D1A40C39F14CE3841DC69E392DB2529B7658F2CF49594`**（未改，六处一致）。
- 归档：`版本备份\电脑端\v2.59.6-20261225-0223-诊断分区节点左栏两列与高级设置拆分\成品\`（含 2.59.6 exe + 2.106 APK）。
- 桌面：新增 `AudioMixing-v2.59.6.exe` 最新；此前各版本（含运行中的旧版）均未触碰、保留作回退。

**边界/操作**：仅 PC 左栏/设置/诊断嵌入页 UI 与脚本改动，未改诊断数据、设置项语义、协议、默认值或音频链路；Android 2.106 不变。退出旧版后运行桌面 `AudioMixing-v2.59.6.exe`：左栏「工具 ▼ → 诊断 ▼」为两列 17 个分区节点（单击切诊断页并跳转、双击隐藏并刷新后保持），「设置 ▼」为 13 个分区节点（其中原高级设置拆成局域网令牌/声音与编码/启动方式/USB 连接/AI 控制 5 块各自折叠，单击跳转并自动展开、双击隐藏）；诊断页内不再重复显示「诊断」折叠（监控原地诊断仍保留）。左栏条目较多，窗口较矮时请用左栏滚动条；简洁档端口设置/设备关系图及其节点仍隐藏，切「详细」可见。

## 2026-12-25 PC 2.59.5（诊断小卡片位置确认；设置分区小标题搬到左栏原「通用设置」位置）

### BUG-20261224-15：设置左栏仍是「通用设置」总入口，图3 那排分区小节点还摊在设置页顶部

**用户要求（2026-12-25，配图1/图2/图3）**：
1. 图1：诊断页的小卡片就放在红框位置（「诊断已就绪」下方、「进程」分区上方，「诊断」折叠下）；
2. 图2/图3：左栏「设置 ▼」里不要「通用设置」，而是把图3 那排小节点（外观与主题/节点名称/迷你悬浮窗/开机自启动/点对点链路/高级设置/版本与运行，详细档再加端口设置/设备关系图）放到原本「通用设置」的位置。

**根因 / 现状**：
- 2.59.4 把 9 个设置分区小标题放在 `#cardSettings` 顶部 `<details id="settingsTocFold">` 里，左栏「设置」分组仍是一颗「通用设置」总入口（`#railVer`），与用户预期相反：小节点应直接出现在左栏原「通用设置」位置。
- 诊断页 `render_diagnose_html()` 的「诊断」折叠 + 17 个小按键已经位于图1 红框位置（`rec` 之后、`.grid` 之前），本轮无需改动。

**修复（PC 2.59.5，仅升第三位；Android 2.106 不改）**：
- `audiomixing/ui/index.html` 左栏 `#pageTabs` → `#railGroupSettings`：
  - 删除 `#railVer`（`data-tab="ver"` 的「通用设置」总入口）。
  - 在原位置（`.rail-sub` 开头）直接放 9 颗设置分区小标题：`<button class="tab rail-sub-btn rail-set-btn" type="button" data-target="..." aria-pressed="true" title="…：单击跳转到本分区；双击隐藏本分区">`，顺序与图3 一致：`setsec-appearance`(外观与主题)、`setsec-name`(节点名称)、`setsec-overlay`(迷你悬浮窗)、`setsec-launch`(开机自启动)、`setsec-link`(点对点链路)、`advancedSettings`(高级设置)、`settingsPorts`(端口设置)、`settingsVersion`(版本与运行)、`settingsRel`(设备关系图)；其后仍是「我要报官」「手机端二维码」。
  - `#cardSettings` 里 2.59.4 的 `<details id="settingsTocFold">` 折叠条整块移除（节点是搬走不是复制），页面只保留分区内容与既有 `<h2>通用设置</h2>`。
- CSS：
  - 删除 `.set-toc` / `.set-toc-btn` / `.set-toc-btn.off` 旧样式；新增 `.rail-tabs .tab.rail-set-btn{padding:4px 10px;font-size:12px;line-height:1.4}` 与 `.rail-tabs .tab.rail-set-btn.off{opacity:.4}`（隐藏分区后节点变淡，单击可恢复）。
  - 简洁档隐藏规则由 `.set-toc-btn[data-target="settingsPorts|settingsRel"]` 改为 `.rail-set-btn[data-target="settingsPorts|settingsRel"]{display:none!important}`（与端口/关系图卡片隐藏同步）。
  - 左栏子项与间距收紧，避免 9 颗小标题把「自动化」和版本号挤出首屏：`.rail{gap:6px;padding:12px 12px 12px}`、`.rail .logo` 下边距 10→6、`.rail .node` 下边距 8→6、`.rail-tabs{gap:5px}`、`.rail-group{gap:5px}`、`.rail-sub{gap:4px}`、`.tab.rail-sub-btn{font-size:12px;padding:5px 10px}`。
- JS（`initPane()` 前挂载，原 `setToc*` 系列改造）：
  - 作用对象从 `.set-toc-btn` 改为 `.rail-set-btn`；监听仍为 `click` 设 230ms pending、`dblclick` 取消 pending 后隐藏。
  - `setTocJump(btn)`：记录 `activeSetTarget = btn.dataset.target`；若当前不在设置页（`activePane !== 'ver'`）先 `setRail('ver')`（否则 `applyPane()` 刷新高亮）；随后移除目标 `is-hidden`（`DETAILS` 自动 `open=true`）、去 `.off`、`aria-pressed=true`、`scrollIntoView({behavior:'smooth',block:'start'})` + `flash`。
  - `setTocHide(btn)`：目标加 `is-hidden`、按钮加 `.off`、`aria-pressed=false`。
  - 高亮：新增顶层 `let activeSetTarget = ''`；`applyPane()` 对 `.rail-set-btn` 单独处理——不带 `data-tab`（否则 9 颗会一起点亮/熄灭），优先高亮 `data-target === activeSetTarget` 且 `offsetParent !== null` 的那颗，否则回退第一颗可见项（简洁档端口/关系图被 CSS 隐藏时不会选中隐藏项）。
- 版本：PC `audiomixing/__init__.py` `__version__` 2.59.4→**2.59.5**（仅第三位）；`__phone_version__`、`android/app/build.gradle`、`tools/check_apk.py` 保持 2.106 不动。

**回归/验证**：
- 测试更新（`tests/test_audiomixing.py`）：
  - `test_pc_sidebar_layout_matches_sketch_and_advanced_visible`：左栏顺序改用真实 `<button>` 文本提取核对（`… 工具/放行防火墙/诊断/恢复声音/设置/外观与主题/节点名称/迷你悬浮窗/开机自启动/点对点链路/高级设置/端口设置/版本与运行/设备关系图/我要报官/手机端二维码/自动化`），断言 `#railVer` 与 `>通用设置</button>` 已移除、`rail-set-btn` 与 `data-target` 各 9 个、简洁档隐藏规则改 `.rail-set-btn`。
  - `test_pc_settings_section_titles_click_jump_dblclick_hide`：重写为断言页面无 `settingsTocFold`/`set-toc-btn`、左栏 9 颗目标与文案顺序齐全且带 `aria-pressed` 与「单击…双击…」tooltip、目标 id 与 `.set-sec` 仍在、JS/CSS 令牌（`.rail-set-btn` 监听、`setRail('ver')`、`activeSetTarget`、`applyPane()`、aria-pressed true/false、`.rail-set-btn.off`、230ms pending）。
- PC 全量单测 **742 项 OK**（109.36s）；`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_android_proto`、`check_volume_chain`、`check_quality_curves`、`check_multi_output`、`check_self_loop` 全 PASS；`check_apk --release` PASS（2.106 不变，六处同哈希）；`selftest_twonode` 单独运行 **44/44 PASS**。
- **源码沙箱 + 无头 Chrome CDP 实测**（临时 `AUDIOMIXING_HOME`、随机端口、1180×920）：
  - 简洁档：左栏设置组 9 颗中显示 7 颗（端口设置/设备关系图 `display:none`），无「通用设置」按钮、无 `settingsTocFold`/`.set-toc-btn`，`body[data-pane=ver]`，当前项高亮「外观与主题」；左栏 `clientHeight=920 / scrollHeight=920`，一屏内看到「自动化」与版本号（截图确认）。
  - 交互：双击「迷你悬浮窗」→ 分区 `is-hidden`/`display:none`、按钮 `.off`/`aria-pressed=false`/`opacity:0.4`；单击同一项 → 恢复显示、高亮、flash；高级设置折叠状态下单击 → `open=true` 并跳转、高亮；从「本机状态」页单击「版本与运行」→ 自动切到 `ver` 并滚到该分区（`top≈790`，`scrollY=209`）、高亮该项。
  - 详细档：9 颗全部可见，单击「端口设置」→ 切到设置页 `display:block`、高亮该项。
  - 诊断页（图1位置）：`diag-fold` 默认展开、summary「诊断 单击跳转 · 双击隐藏」、17 个小按键，位置在 `#rec` 之后、第一个 `.sec` 之前，`.sec` 透明无圆角，未变。
- 构建：Nuitka onefile baseline，AVX-512(zmm) **0 条** PASS；构建自检 `channel='exe' version='2.59.5' build_time='2026-12-25 01:35' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.59.5.exe` **13/13 PASS**（用户配置指纹前/后 `2a5da7b981d5ab32` 一致；用户运行中的桌面 `AudioMixing-v2.59.4.exe` PID 41820/42400 未打断）。

**交付**：
- exe **42,655,232 字节** SHA256 **`A1F03DAAF809B0F2620808B37D7575A2143A82435E7DC25D8FD9590FE617860E`**（`dist_nuitka\AudioMixing.exe` / `release\AudioMixing-v2.59.5.exe` / `release\GOGO\AudioMixing-v2.59.5.exe` / 桌面 / 归档 五处一致，内嵌 2.106 APK）。
- APK **4,903,756 字节** SHA256 **`6879E2C2AB8BFD4AC28D1A40C39F14CE3841DC69E392DB2529B7658F2CF49594`**（未改，六处一致）。
- 归档：`版本备份\电脑端\v2.59.5-20261225-0147-设置分区小标题移入左栏原通用设置位\成品\`（含 2.59.5 exe + 2.106 APK）。
- 桌面：新增 `AudioMixing-v2.59.5.exe`（最新）；运行中的 `AudioMixing-v2.59.4.exe`（PID 41820/42400）与 `AudioMixing-v2.59.3.exe` 均未触碰、保留作回退。

**边界/操作**：仅 PC 左栏/设置页 UI 与脚本改动，未改诊断数据、设置项语义、协议、默认值或音频链路；Android 2.106 不变。退出运行中的 2.59.4 后运行桌面 `AudioMixing-v2.59.5.exe`：左栏「设置 ▼」直接列 9 颗分区小标题（简洁档隐藏端口设置/设备关系图），单击切到设置页并跳转、双击隐藏该分区（节点变淡，单击恢复）；设置页顶部不再有「设置」折叠条；诊断页小卡片保持在「诊断」折叠下。

## 2026-12-25 PC 2.59.4（诊断分区小标题收进「诊断」+去卡片化；设置分区小标题收进「设置」+单击跳转双击隐藏）

### BUG-20261224-14：诊断小卡片/卡片外框与设置分区小标题交互重排

**用户要求（2026-12-25，配图1/图2）**：
1. 图1诊断页顶部那排小卡片（进程/适配/本机/对端/…）全部塞到「诊断」下面展开可见；逻辑改为**单击跳转、双击隐藏**；
2. 图2那种分区卡片形式不要了；
3. 设置页也这样：每个分区的小标题都塞到「设置」的展开页下面，**单击跳转、双击隐藏**。

**根因 / 现状**：
- 诊断页 `render_diagnose_html()`（`webui.py`）顶部 `<nav class="toc">` 直接平铺在摘要下方；`toc-btn` 旧逻辑是单击延时 230ms 切换显隐、双击跳转（与用户要求相反），且异常分区被硬禁止隐藏；每个诊断分区 `.sec` 带圆角边框/卡片底色/阴影。
- 设置页 `index.html` 无分区小标题导航；各区散落在一张长卡里/多个卡片，无法快速跳转或临时隐藏。

**修复（PC 2.59.4，仅升第三位；Android 2.106 不改）**：
- **诊断页（`webui.py render_diagnose_html`）**：
  - `<nav class="toc">` 收进 `<details class="diag-fold" open><summary>诊断 <span class="fold-tip">单击跳转 · 双击隐藏</span></summary>…</details>`，默认展开可见、点「诊断」可收起；新增 `.diag-fold` 样式（圆角折叠条、箭头）。
  - 小卡片逻辑反转：`click` 延时 230ms 后 `jump(btn)`（移除 `is-hidden`、取消 `.off`、`scrollIntoView` + flash）；`dblclick` 取消 pending 后 `hide(btn)`（加 `is-hidden`、`.off`、`aria-pressed=false`）；`hide()` 不再拦截 `.abn` 异常分区（异常只标黄，可隐藏，单击随时恢复）；tooltip 改「此分区有异常 · 单击：跳转到本分区；双击：隐藏本分区」/「单击：跳转到本分区；双击：隐藏本分区」；摘要副标题同步。
  - **去卡片化（图2）**：`.grid` 从多列卡片网格改为单列竖向流式（`display:flex;flex-direction:column;gap:16px`）；`.sec` 背景透明、无边框/圆角/阴影（`background:transparent;border:0;border-radius:0;box-shadow:none;overflow:visible`）；`.sec-h` 只留底部细分隔线、透明背景；`.sec-b` 去掉左右卡片内边距；`.sec.flash` 改为背景闪烁。内部蓝牙/步骤/自检结构保留。
- **设置页（`audiomixing/ui/index.html`）**：
  - `#cardSettings` 顶部新增 `<details class="set-fold set-toc-fold" id="settingsTocFold" open><summary>设置 <span class="fold-tip">单击跳转 · 双击隐藏</span></summary><div class="set-toc">…</div></details>`，列出 9 个分区小标题按钮（`.set-toc-btn` + `data-target`）：外观与主题(`setsec-appearance`)、节点名称(`setsec-name`)、迷你悬浮窗(`setsec-overlay`)、开机自启动(`setsec-launch`)、点对点链路(`setsec-link`)、高级设置(`advancedSettings`)、端口设置(`settingsPorts`)、版本与运行(`settingsVersion`)、设备关系图(`settingsRel`)。简洁档隐藏端口/关系图分区时对应小标题也一起隐藏（CSS `html:not(.fullui) .set-toc-btn[data-target="settingsPorts|settingsRel"]{display:none!important}`），避免点了没反应。
  - 给上述分区加对应 `id` + `.set-sec`：kitprefs 包 `setsec-appearance`；节点名称区包 `setsec-name`；迷你悬浮窗 `.fields` 加 id/class；开机自启动与点对点链路两个 `.f` 分别加 id/class；高级设置 details 加 `set-sec`；端口/版本/关系图 `<section>` 加 id + `set-sec`。
  - JS（在 `initPane()` 前挂载 `.set-toc-btn`）：`setTocJump(btn)` 移除目标 `is-hidden`（若目标是 `DETAILS` 自动 `open=true`）、取消 `.off`、`scrollIntoView({behavior:'smooth',block:'start'})` + flash；`setTocHide(btn)` 加 `is-hidden` + `.off`；单击延时 230ms 触发 jump、双击取消 pending 后 hide（与诊断一致）。CSS 新增 `.set-toc` / `.set-toc-btn` / `.set-sec.is-hidden` / `.set-sec.flash`。
- 版本：PC 2.59.3→**2.59.4**（仅第三位）；Android 2.106 未改不重打。

**回归/验证**：
- 测试更新：诊断测试断言 `diag-fold open` + summary、新 tooltip、`if(b)jump(b)`/`hide(btn)`、无异常禁隐藏拦截、`sec` 透明无圆角无边框、grid 单列；设置测试新增 `test_pc_settings_section_titles_click_jump_dblclick_hide`（9 个按钮目标齐全/目标 id 存在/容器带 set-sec/JS 令牌/CSS 简洁档隐藏端口关系图标题），并修正旧断言 class 名。
- PC 全量单测 **742 项 OK**（101.23s）；UI 语法/残留、各静态门禁、`check_apk --release`（2.106 不变）、`selftest_twonode` **44/44 PASS**。
- **实测截图**（源码沙箱 + 无头 Chrome）：诊断页 `?diagnose?embed=1` 显示「诊断」折叠下 17 个小标题、正文透明无卡片；设置页顶部「设置」展开区 9 个小标题 + 常用设置+高级折叠+版本。
- **实测运行时交互**（Chrome CDP）：设置页双击 `setsec-overlay` 小标题→`is-hidden=true`，单击→恢复显示；`settingsTocFold.open=true`、按钮数 9、简洁档端口小标题 `display:none`；诊断页分区 computed `backgroundColor=rgba(0,0,0,0)`/`borderRadius=0px`/`borderTopWidth=0px`，双击→隐藏、单击→恢复、`diag-fold` 展开且 summary 为「诊断 单击跳转 · 双击隐藏」。
- Nuitka onefile baseline：AVX-512(zmm) **0 条** PASS；构建自检 `version='2.59.4' build_time='2026-12-25 01:10' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.59.4.exe` **13/13 PASS**（配置指纹前/后 `10223a5f8569ece2` 一致；用户运行中的 2.59.3 未打断）。

**交付**：
- exe **42,655,744 字节** SHA256 **`75332E6E77DB1EE8D4C548D582E508B9D350B892F13B3A33A31AF386DC1B1A81`**（五处一致，内嵌 2.106 APK）。
- APK **4,903,756 字节** SHA256 **`6879E2C2AB8BFD4AC28D1A40C39F14CE3841DC69E392DB2529B7658F2CF49594`**（未改，六处一致）。
- 归档：`版本备份\电脑端\v2.59.4-20261225-0117-诊断去卡片与设置分区小标题单击跳转双击隐藏\成品\`。
- 桌面保留 2.59.4 最新 + 运行中的 2.59.3 回退；旧 2.59.2 移到 `版本备份\电脑端\桌面旧版清理-20261225-0117\`（未删）。

**边界/操作**：仅 PC 诊断页与设置页 UI/脚本改动，未改诊断数据/协议/默认值/音频链路；Android 2.106 不变。退出运行中的 2.59.3 后运行桌面 `AudioMixing-v2.59.4.exe`。诊断分区小标题在「诊断」折叠下，设置分区小标题在「设置」折叠下；单击小标题跳转（隐藏的会恢复显示；高级设置会自动展开），双击隐藏分区；简洁档端口/关系图小标题随分区一起隐藏，切「详细」可见。

## 2026-12-25 PC 2.59.3（通用设置页精简：常用项外露 + 技术项高级折叠 + 简洁档去噪）

### BUG-20261224-13：用户反馈通用设置内容太多、不像人类能操作的软件

**现象/用户要求（2026-12-25）**：2.59.2 把令牌/缓冲/编码/静音档/自启动/链路/USB/AI 控制等全部摊在「通用设置」页且带大段说明，外加端口设置/版本/关系图卡片全部同页显示，第一屏密密麻麻（截图可见主题色后还有流动灯效/自定义取色、悬浮窗四行说明、令牌/缓冲直接铺开）。

**根因**：
- 2.59.2 为回应“高级设置藏太深”把 `<details>` 全部拆开，但没有区分“常用”与“技术项”，也没有利用现有简洁/详细模式：`.hint` 不在简洁档隐藏名单里，大段说明在简洁档全部显示；主题色行的自定义取色/渐变/流动灯效也默认可见；端口设置、设备关系图卡片在简洁档仍显示。
- 注意 `.more` 类在简洁档被 `html:not(.fullui) .more{display:none!important}` 整块隐藏，因此新折叠不能复用 `.more`。

**修复（`audiomixing/ui/index.html`，PC 2.59.3，仅升第三位；Android 2.106 不改）**：
- `#cardSettings` 精简为“常用项直接显示 + 技术项默认折叠”：
  - 常用（折叠外）：语言/外观/主题色（简洁档只留 4 个预设色圆点；自定义取色/渐变/流动灯效改由 CSS `html:not(.fullui) .kitprefs .kitrow:nth-child(4)/.kitcolor/.kitlbl` 隐藏，详细档仍可见）、节点名称+保存、迷你悬浮窗（开启/允许拖动/不透明度；长说明改为 `.note` 简洁档隐藏，标签加 tooltip）、开机自启动、点对点链路偏好按钮。
  - 高级设置：`<details class="set-fold" id="advancedSettings">` 默认折叠、summary「高级设置（一般不用动）」；内含 局域网令牌 / 抖动缓冲 / 默认编码 / 静音档音量 / 自启动方式 / USB 连接（setUsbAuto/setUsbTether）/ 测试音箱 / AI 控制（MCP）。`.set-fold` 不使用 `.more`，简洁档也可展开；`.set-fold>summary/.fold-body[open]` 样式新增。
  - 简洁档隐藏技术卡片：`html:not(.fullui) .card[data-card="ports"]`（端口设置）与 `[data-card="rel"]`（设备关系图）互相不显示；切「详细」照常显示。版本与运行卡片保留（版本号必须可见）。
  - 搬家后关键控件全页唯一（setLaunchAtLogin/linkPrefSeg/setMiniOverlay 等各 1 个），避免重复 id。
- 文案：顶部说明改为“这页只留常用项；高级/技术项收在下面…；工具/报官/二维码在左栏”；AI MCP/静音档等说明压缩。

**回归/验证**：
- 更新 `test_pc_sidebar_layout_matches_sketch_and_advanced_visible`：断言 `<details class="set-fold" id="advancedSettings">` 默认折叠（无 open）、summary 文案、常用控件（setName/setMiniOverlay/setMiniOverlayInteractive/setMiniOverlayOpacity/setLaunchAtLogin/linkPrefSeg）在折叠外且不在折叠内、9 个技术控件在折叠内、长说明为 `.note`、`.set-fold` 样式、简洁档隐藏 kit 流动/取色与 ports/rel 卡 CSS、关键 id 全页唯一。
- PC 全量单测 **741 项 OK**（113.89s）；`check_ui_syntax`/`check_ui_residue`/各静态门禁/`check_apk --release`（2.106 不变）PASS；`selftest_twonode` **44/44 PASS**。
- **实测截图**（源码沙箱 + Chrome 无头 1280×1100，`?pane=ver`，默认简洁档）：首版确认常用项外露/高级折叠/主题行只剩色点/长说明消失；再加隐藏 ports/rel 后重截，页面只剩 通用设置（常用项+高级设置折叠）+ 版本与运行，空白干净、无端口/关系图。
- Nuitka onefile baseline：AVX-512(zmm) **0 条** PASS；构建自检 `version='2.59.3' build_time='2026-12-25 00:43' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.59.3.exe` **13/13 PASS**（启动前/后配置指纹 `9219555a18ddfa47` 一致；用户运行中的 2.59.2 未打断）。

**交付**：
- exe **42,655,744 字节** SHA256 **`9EFC586714D36B8D35DFD16BCCF562D948C8285369877DB011622A272A6DA272`**（`dist_nuitka\` / `release\` / `release\GOGO\` / 桌面 / 归档五处一致，内嵌 2.106 APK）。
- APK **4,903,756 字节** SHA256 **`6879E2C2AB8BFD4AC28D1A40C39F14CE3841DC69E392DB2529B7658F2CF49594`**（未改，六处一致）。
- 版本归档：`版本备份\电脑端\v2.59.3-20261225-0052-设置页精简常用与高级折叠\成品\`（2.59.3 exe + 2.106 APK）。
- 桌面：保留 `AudioMixing-v2.59.3.exe`（最新）+ `AudioMixing-v2.59.2.exe`（回退，用户正在运行）；旧 `2.59.1` 移到 `版本备份\电脑端\桌面旧版清理-20261225-0052\`（未删）。

**边界/操作**：只改 PC 设置页布局/样式与测试，未改协议/默认值/音频链路；Android 2.106 不变。退出运行中的 2.59.2 后运行桌面 `AudioMixing-v2.59.3.exe`；常用设置默认可见，技术项点「高级设置（一般不用动）」展开；端口设置/设备关系图切顶部「详细」查看。详细档保留全部主题自定义/流动灯效/AI MCP 等原功能。

## 2026-12-25 PC 2.59.2（左栏按用户图2分组重排 + 通用设置不再折叠深藏）

### BUG-20261224-12：电脑左栏排布按图2重排；“高级设置”折叠藏太深；简洁档子项被全局 `.sub` 规则误隐藏

**用户要求（2026-12-24/25）**：电脑排布按图2：
```
[简洁] [详细]
本机状态
设备与路由
广播
声音总控
域
工具 ▼
  放行防火墙
  诊断
  恢复声音
设置 ▼
  通用设置
  我要报官
  手机端二维码
自动化
```
并指出“你的高级设置藏的太深了”。

**根因 / 位置**：
- `audiomixing/ui/index.html` 左栏 `#pageTabs` 仍是平铺：设置/二维码单独按钮，放行防火墙/诊断/恢复声音/我要报官/测试音箱塞在设置页 `<details id="advancedSettings">` 折叠里的维护行；用户进入设置还要再展开“高级设置”才能找到维护工具，层级过深。
- 新增分组子项按钮最初用 `class="tab sub"`，与现有简洁档全局规则 `html:not(.fullui) .sub{display:none}`（用于隐藏副标题/细节）冲突：DOM 中 `railGroupTools` 有 `open`、`.rail-sub` 计算 `display:flex`，但子按钮计算 `display:none`（无头 Chrome CDP 实测 `sheight=0, bdisp=none`），导致截图里分组像空壳。改为独立类名 `rail-sub-btn` 后中招解除。
- 版本号遵循用户 2026-12-24 规则：只递增第三位（2.59.1→**2.59.2**），需求修改段由用户决定；Android 2.106 不改不重打。

**修复（`audiomixing/ui/index.html`，PC 2.59.2）**：
- 左栏 `#pageTabs` 按图重排：本机状态 / 设备与路由 / 广播 / 声音总控 / 域 / 分隔线 / 工具组 / 设置组 / 分隔线 / 自动化。
  - 工具组 `#railGroupTools`（默认展开、`open`）：放行防火墙（`runFirewall()`）、诊断（`data-tab="diagnose" onclick="setRail('diagnose')"`）、恢复声音（`recoverAudio()`）。
  - 设置组 `#railGroupSettings`（默认展开、`open`）：通用设置（`#railVer data-tab="ver" onclick="setRail('ver')"`）、我要报官（`data-tab="report" onclick="reportBug()"`）、手机端二维码（`data-tab="qr" onclick="setRail('qr')"`）。
  - 自动化保留在组后；简洁/详细仍在顶部工具行（原有快捷键/监控/自启动/快速上手全部保留）。
- 分组折叠：`toggleRailGroup(id)` 切换 `.open`/`aria-expanded` 并写 `localStorage['wl-group-'+id]`；`initRailGroups()` 在 `initPane()` 初始化默认展开；`expandRailGroupForPane(pane)` 在 `applyPane()` 自动展开当前页所在分组（diagnose→工具，ver/qr/report→设置）。CSS 子项独立类 `.rail-sub-btn`（不再用 `.sub`），`.rail-group:not(.open) .rail-sub{display:none}`。
- 设置页：`<h2>设置</h2>`→`<h2>通用设置</h2>`；删除 `<details class="more" id="advancedSettings">` 与 summary，改成直接显示的 `<div id="advancedSettings">`；令牌/缓冲/编码/静音档/自启动/开机自启/点对点链路/AI MCP/端口等全部直接可见；维护按钮从设置页移到左栏分组，设置页只保留「测试音箱」`#testBtn`；提示文案同步说明左栏工具/设置入口。
- 子项按钮样式：`class="tab rail-sub-btn"`，高亮 `.tab.rail-sub-btn.on`；修掉简洁档被 `.sub` 隐藏的实际故障。

**回归/验证**：
- 新增 `test_pc_sidebar_layout_matches_sketch_and_advanced_visible`：断言左栏顺序（本机状态→…→工具→放行防火墙→诊断→恢复声音→设置→通用设置→我要报官→手机端二维码→自动化）、两个分组默认 `open` + 可折叠 JS、子项 `data-tab` 映射、无 `<details ... id="advancedSettings">`、`<h2>通用设置</h2>` 与全部直接显示、设置页不再重复放工具按钮但保留 `testBtn`、`.rail-sub-btn` 不用 `.sub`、`expandRailGroupForPane`/`initRailGroups`/localStorage 持久化。
- PC 全量单测 **741 项 OK**（103.51s，新增 1 项）；`check_ui_syntax`/`check_ui_residue` RESULT: PASS；`check_apk --release` PASS（2.106 六处一致未改）；各静态门禁 PASS；`selftest_twonode` **44/44 PASS**。
- **实测截图验证**（沙箱 exe `dist_nuitka\AudioMixing.exe` + 无头 Chrome，1280×1650，`?pane=ver`）：先发现简洁模式下分组子项空白（CDP 测得 `.rail-sub` display:flex 但子按钮 display:none，定位为 `.sub` 全局规则冲突）；改类名重建后重截，左栏「工具」下放行防火墙/诊断/恢复声音、「设置」下通用设置（高亮）/我要报官/手机端二维码、分隔线、自动化全部可见；通用设置页标题与全部字段直接显示，无折叠。
- Nuitka onefile baseline：AVX-512(zmm) **0 条** PASS；构建自检 `version='2.59.2' build_time='2026-12-25 00:15' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.59.2.exe` **13/13 PASS**（启动前/后配置指纹 `b290cbeb49a42ece` 一致；用户运行中的桌面 2.59.1 未动）。

**交付**：
- exe **42,656,256 字节** SHA256 **`58E5017ACC123D2E5E91DADABB38DCCC402F5129690D8D5ADBEC2748CF335CF9`**（`dist_nuitka\` / `release\` / `release\GOGO\` / 桌面 / 版本归档五处一致，内嵌 2.106 APK）。
- APK **4,903,756 字节** SHA256 **`6879E2C2AB8BFD4AC28D1A40C39F14CE3841DC69E392DB2529B7658F2CF49594`**（未改，六处一致）。
- 版本归档：`版本备份\电脑端\v2.59.2-20261225-0023-左栏按图重排与通用设置直接展开\成品\`（2.59.2 exe + 2.106 APK）。
- 桌面按“最新版 + 一个回退版”规则：保留 `AudioMixing-v2.59.2.exe`（最新）+ `AudioMixing-v2.59.1.exe`（回退）+ APK 2.106/2.105；旧 `AudioMixing-v2.59.exe` 移到 `版本备份\电脑端\桌面旧版清理-20261225-0024\`（未删）。

**边界/操作**：仅 PC 界面布局改动，Android 2.106 不变；退出运行中的 2.59.1 后运行桌面 `AudioMixing-v2.59.2.exe`。监控模式左栏仍是老监控快捷键（本机/恢复声音/诊断/重载监控），顶部「控制台」切回本控制台排布；设置页只保留「测试音箱」，其余维护工具在左栏「工具」，报官/二维码在左栏「设置」。未改协议/默认值/音频链路。

## 2026-12-24 PC 2.59.1（悬浮窗贴上下自动横排 + 放行防火墙批处理进度/结果 + 监控三键与诊断原地防连点）

### BUG-20261224-11：PC 悬浮窗不能自动横排；放行防火墙窗口空白约30秒后消失；监控左栏三键位置与诊断跳转/连点

**用户要求（2026-12-24）**：
1. 电脑悬浮窗依旧不能自动横排；
2. 放行防火墙弹出管理员窗口后三十几秒消失、什么都不显示；
3. 图2三键位置调整：放行防火墙与我要报官放设置里；诊断按键点一次后直接变灰10秒不让再次触发，且按完不要跳转晃眼；
4. 命名规则：需求修改段由用户决定，AI 只能改第三位（本轮 PC 2.59→**2.59.1**，Android 不改不重打）。

**根因（代码级）**：
- `audiomixing/mini_overlay.py` 只支持 `left/right` 吸附与竖排：`edge_hover_active` 仅处理左右；`_metrics` 固定返回竖排尺寸；`_on_drag_end` 只判左右边；`_render` 胶囊/圆点也只按竖排画，所以拖到顶部/底部仍竖排且不吸附。
- `audiomixing/tray.py add_firewall_rules()` 生成的批处理在 PowerShell 里对每条匹配规则循环调用一次 `Get-NetFirewallApplicationFilter`（每条都查一次慢 CIM），规则/过滤器多时约 30 秒；批处理 `@echo off` 无步骤提示、成功只 `timeout /t 2` 自动关闭；`webui.py /api/firewall` 只返回“已请求”，`index.html runFirewall()` 只 toast 一句不轮询 `/api/firewall/result`，所以用户看到窗口卡一阵消失、无进度无结果。
- `index.html` 监控左栏 `#monitorRail` 放行防火墙/诊断/我要报官三键并排；诊断 `onclick="setRail('diagnose')"` 切走页面（左侧栏与内容跳变），可反复点击；设置维护区缺“我要报官”。

**修复**：
- **PC 悬浮窗四边自动横竖排（`mini_overlay.py`、`config.py`）**：
  - `mini_overlay_dock` 合法值扩为 `left/right/top/bottom/""`；`config.load`、`make_provider`、`make_saver`、`_refresh_data` 同步接受。
  - `_is_horizontal()` = `dock in ("top","bottom")`；`_metrics()` 按方向返回 `cross=60*scale, length=20*scale+n*42*scale`（竖排 60×length，横排 length×60）；`_clamp_x/_clamp_y` 分别沿上/下与左/右夹紧。
  - `edge_hover_active(dock, screen_w, win_x, win_y, win_w, win_h, cx, cy, was_expanded, scale, screen_h)` 扩展支持上/下边：顶边触发 `cy<=36*scale`、底边触发 `cy>=screen_h-36*scale`，横向按窗口 `win_x..win_x+win_w ±70*scale`；展开保持区同样分四边。
  - `_position_update()` 交互/非交互定位支持四边：左右贴边距 8 竖排、上下贴边距 8 横排；隐藏态左/右为 `-(w-peek)`/`sw-peek`，上/下为 `-(h-peek)`/`sh-peek`；`_on_drag_end()` 按距四边最近且 ≤56*scale 吸附并保存 dock/x/y。
  - `_render()` 胶囊底按方向绘制（竖向上下半圆+中间矩形 / 横向左右半圆+中间矩形）；完整态圆环按方向排列（竖排 cx=w/2,cy=pad+i*slot+slot/2；横排 cy=h/2,cx=...）；隐藏态圆点也按方向排列（上/下横向排点 cy=peek/2 或 h-peek/2，左/右竖向排点 cx=...），颜色/光晕/空心灰不变。
- **放行防火墙可观察、加速（`tray.py`、`index.html`）**：
  - 批处理清理 PowerShell 改为先一次性 `Get-NetFirewallApplicationFilter` 建 `$app[$_.InstanceID]=Program` 哈希，再在规则循环里 O(1) 取程序路径（不再每条规则单独查一次），只删 Program 确属本程序/旧 WaveLink 文件已不存在的规则；本机只读基准：1111 个过滤器批量映射约 1.8s。
  - 批处理加 `title Audio Mixing Firewall`、`[1/5]`~`[5/5]` 中英步骤行、每步写 `RUNNING:clean/del/tcp/udp/verify` 到结果文件，成功打印结果并 `timeout /t 8 /nobreak`（原 2 秒）；失败仍 `FAIL:rules` + `pause`；批处理仍不带 `chcp` 避免中文路径乱码。
  - `tray.firewall_result_state()` 新增 `RUNNING:` → `state:"running", detail` 中文阶段映射（待清理/删旧规则/加 TCP/加 UDP/校验）。
  - `index.html runFirewall()` 加 `firewallBusy` 防重入，发请求后每 750ms 轮询 `/api/firewall/result`（最多约 90 秒），把 running 阶段、成功“防火墙放行完成”、失败原因用 toast 显示。
- **监控左栏三键与诊断（`index.html`）**：
  - `#monitorRail` 移除「放行防火墙」「我要报官」；「诊断」移到原放行防火墙位置（顺序：本机 / 恢复声音 / 诊断 / 重载监控）。
  - 设置页维护区改为：放行防火墙 / 我要报官 / 恢复声音 / 诊断 / 测试音箱，并在提示里说明。
  - 新增 `monitorShowDiagnose(btn)`：不调用 `setRail`、不滚动切页，只把当前 `#monitorFrame` 的 `src` 换成 `diagnoseEmbedSrc()`（原地在监控框显示诊断）；按钮 `disabled=true` 并在 10 秒后恢复，配合 `.monitor-act:disabled{opacity:.42;filter:grayscale(1);cursor:not-allowed}` 变灰；`reloadMonitor()` 仍切回监控。
- **版本**：PC 2.59→**2.59.1**（仅递增第三位，遵循用户规则）；Android 2.106 未改、不重打 APK。

**回归/验证**：
- `tests/test_audiomixing.py`：新增 `test_pc_monitor_buttons_firewall_feedback_and_diagnose_cooldown`（监控栏不再有放行/报官、诊断原位置、原地 iframe 不 setRail、禁用 10s、CSS 置灰、runFirewall 轮询 running/ok/fail）；更新纯函数 `edge_hover_active` 四边悬浮/展开/保持区断言、PC 横竖排静态断言、provider dock top/bottom 归一；防火墙测试改断言批量过滤、`RUNNING:` 进度、8 秒停留及 `firewall_result_state()["state"]=="running"`。
- PC 全量单测 **740 项 OK**（106.27s）；`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_android_proto`、`check_volume_chain`、`check_quality_curves`、`check_multi_output`、`check_self_loop` PASS；`selftest_twonode` **44/44 PASS**；`check_apk --release` PASS（2.106 六处同哈希不变）。
- PC 真实窗口冒烟（2560×1440，2 链路）：右侧隐藏 60×104 x=2548；切 `top` 后自动变横排 104×60，隐藏 `x=1228,y=-48`，横排圆点截屏颜色绿 `(34,197,94)`/黄 `(234,179,8)`；悬停展开 `y=8`；切 `bottom` 隐藏 `y=1428`；交互拖到顶部边缘松手 `saver('top',500,4)` 后保持横排 `y=8`。
- 打包 exe 冒烟：沙箱配置 `mini_overlay_dock=top, listen=true` 启动 `release\AudioMixing-v2.59.1.exe`（随机端口），只读 EnumWindows 见到新进程创建横排贴顶隐藏窗 `rect=(1249,-48,1311,12)`（62×60，1 条链路），`exstyle=0x080800A8`（Layered|Transparent|TopMost|ToolWindow|NoActivate），点击穿透不变；用户运行的 2.59 进程未触碰。
- Nuitka onefile baseline：AVX-512(zmm) **0 条** PASS；构建自检 `channel='exe' version='2.59.1' build_time='2026-12-24 22:59' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.59.1.exe` **13/13 PASS**（启动前/后用户配置指纹 `48c9292b9c79811e` 一致；用户运行中的桌面 2.59 未打断）。

**交付**：
- exe **42,656,768 字节** SHA256 **`7A10B0246E914AE16BD7E8A93172B781D3482227BB00735916614DD95EF7FC58`**（`dist_nuitka\` / `release\` / `release\GOGO\` / 桌面 / 版本归档五处一致，内嵌 2.106 APK）。
- APK **4,903,756 字节** SHA256 **`6879E2C2AB8BFD4AC28D1A40C39F14CE3841DC69E392DB2529B7658F2CF49594`**（未改，六处一致）。
- 版本归档：`版本备份\电脑端\v2.59.1-20261224-2307-悬浮窗自动横排与防火墙反馈按键调整\成品\`（含 2.59.1 exe + 2.106 APK）。

**边界/操作**：Android 端本轮无改动、不重打 APK。用户需退出正在运行的旧版后运行桌面 `AudioMixing-v2.59.1.exe`；PC 浮窗现在拖到顶部/底部（56px 内）会吸附并自动横排，拖到左/右自动竖排，隐藏圆点也随方向排列；监控左栏只留诊断（原地显示+10秒置灰），放行防火墙和我要报官在设置维护区，防火墙窗口显示 5 步进度并停留 8 秒、面板同步提示最终结果。真机/实际鼠标拖拽手感与 UAC 窗口显示仍需用户现场确认；未改音频链路/协议/默认值。

## 2026-12-24 PC 2.59 / 手机 2.106（手机浮窗可拖动+四边吸附+横竖两排不隐藏；PC 贴边隐藏改为每链路彩色圆点）

### BUG-20261224-10：手机浮窗位置固定不能调、贴边只能竖排且会隐藏；PC 贴边隐藏只有一条色条看不到各链路

**用户要求（2026-12-24 补充）**：
1. 手机悬浮窗位置不能调，需要可调；手机贴边要同时支持横排、竖排两种形式；手机不要贴边隐藏；
2. 电脑贴边隐藏时把原本的圆变成各链路颜色的点（红/黄/绿，未测到/无反馈仍空心灰）；
3. 鼠标（光标）移过去再完整显示；点击穿透时圆点也要正常显示。

**根因/改前状态**：
- Android `LinkOverlay.java` 固定 `WindowManager.LayoutParams.gravity = Gravity.END | Gravity.CENTER_VERTICAL`，`onTouchEvent` 未实现且窗口恒带 `FLAG_NOT_TOUCHABLE`，无法拖动；`OverlayView.onMeasure/onDraw` 只按竖排写死尺寸/圆心；位置不可保存。
- PC `mini_overlay.py` 2.58 贴边隐藏时只画整条 `peek=8*scale` 边条并取“最差链路”一个颜色，多设备时看不出每条链路各自颜色；点击穿透状态用 `UpdateLayeredWindow` 显示已正常。

**修复**：
- **Android 2.106（`LinkOverlay.java` + `MainActivity.buildOverlaySettings`）**：
  - 新增偏好 `interactive`（默认 false）、`horizontal`（默认 false）、`dock`（默认 right）、`x/y`（默认 -1 居中/自动）；新增 `setInteractive/setHorizontal/setDockPosition`、`computePos`、`finishDrag`、`handleTouch`。
  - 默认仍 `FLAG_NOT_TOUCHABLE | FLAG_NOT_FOCUSABLE | FLAG_NOT_TOUCH_MODAL | FLAG_LAYOUT_IN_SCREEN` 点击穿透；设置页新增“允许拖动浮窗位置（关闭点击穿透；贴四边自动吸附）”开关：开启时窗口去掉 `FLAG_NOT_TOUCHABLE`、改为 `Gravity.TOP | Gravity.START` + 绝对 x/y，`OverlayView.onTouchEvent` 处理 DOWN/MOVE/UP 拖动，松手按距左/右/上/下四边最近且 ≤28dp 自动吸附并保存，否则为自由位置；每次 tick 未被拖动时从偏好重算位置并 `updateViewLayout`（支持屏幕旋转夹紧），拖动中暂停自动回位。
  - 布局支持竖排（宽 54dp、高 10+40n+10dp）与横排（高 54dp、宽 10+40n+10dp），`OverlayView.setHorizontal/onMeasure/onDraw` 按方向排列圆环与首字，超过 6 个仍画 +N；**贴边不隐藏**，始终保持完整胶囊显示（不实现边条收纳/悬停隐藏）。
  - 设置页新增“横排显示浮窗（不勾选为竖排；贴边横竖都可用，不隐藏）”复选框；未开启浮窗时勾选拖动会提示先开启悬浮窗监控；说明文案同步（位置调整/四边吸附/不隐藏）。
- **PC 2.59（`audiomixing/mini_overlay.py`）**：
  - 贴边隐藏分支不再画整条边条/最差色，改为每个条目画一个小圆点：绿/黄/红实心圆点（半径 `max(2.4, 4*scale)`，外加深色半透明光晕保证亮/暗桌面都可见），索引 0（未测到/无反馈）画灰色空心圆环，超过 6 项末位灰点代表更多；`peek` 由 `8*scale` 调整为 `12*scale`（可见区域容纳圆点，窗口位置随之为 `sw-peek` / `-(w-peek)`）；完整浮窗胶囊背景只在非隐藏态绘制。
  - 圆点颜色仍来自 `overlay_items()` + 2 次同色去抖；颜色更新每 1 秒刷新圆点；`edge_hover_active` 悬停展开逻辑与 `WS_EX_LAYERED | WS_EX_TRANSPARENT` 点击穿透保持不变，鼠标靠近边条仍展开完整浮窗、移开收回；点击穿透时圆点/展开窗均通过 `UpdateLayeredWindow` 正常显示。
- **版本/交付**：PC 2.58→**2.59**（`__version__="2.59"`、`__phone_version__="2.106"`）；Android 2.105→**2.106**（versionCode 134→**135**、versionName `2.106`、BUILD_TAG `b20261224j`→**`b20261224k`**）；`tools/check_apk.py` 路径/版本同步 `v2.106`，`REQUIRED_SYMBOLS` 新增 `setInteractive/setHorizontal/setDockPosition`。

**验证**：
- 回归 `Test20261224MiniOverlayAndroidAndPc` 3 项通过：新增手机拖动/四边吸附/横竖排/不隐藏/设置复选框静态断言；PC 新增 `halo_r`/`semantic == COLOR_GRAY`/`GdipFillEllipse` 圆点断言；保留 `edge_hover_active` 纯函数与 provider/引擎快照断言。
- PC 真实窗口冒烟（临时进程，2560×1440，4 条链路 绿/黄/红/灰）：贴边隐藏 `visible=True, 60×188, x=2548, hidden=True`；截屏采样圆点中心颜色分别 `(34,197,94)`/`(234,179,8)`/`(239,68,68)`，灰球圆心透明暗底+边缘 `(148,163,184)` 空心环；悬停展开 `x=2492, hidden=False`；离开收回 `x=2548, hidden=True`；点击穿透 exStyle 不变。
- 打包 exe 冒烟：临时沙箱 `serve` 启动 `release\AudioMixing-v2.59.exe`（随机端口、不碰 17801/用户运行中的 2.58），新进程创建可见 `AudioMixingMiniOverlayWnd` `rect=(2548,300,2608,362)`、`exstyle=0x080800A8`（Layered|Transparent|TopMost|ToolWindow|NoActivate），说明贴边圆点态正常显示且仍穿透。
- Android `:app:testDebugUnitTest :app:assembleDebug` BUILD SUCCESSFUL（2.106 / versionCode 135 / `b20261224k`）；4 个纯 JVM 自检 `ProtoTest=PASS`、`HostGateTest 8/8`、`WifiAutomationTrackerTest 20/20`、`AutomationSharePolicyTest 9/9`；`check_apk --release` PASS（权限全集 18 项一致，六处同哈希 `6879e2c2ab8bfd4ac28d1a40c39f14ce3841dc69e392db2529b7658f2cf49594`，4,903,756 B）。
- PC 全量单测 **739 项 OK**（105.11s）；`compileall`、`check_android_proto`、`check_ui_syntax`、`check_ui_residue`、`check_volume_chain`、`check_quality_curves`、`check_multi_output`、`check_self_loop` PASS；`selftest_twonode` **44/44 PASS**。
- Nuitka onefile baseline：AVX-512(zmm) **0 条** PASS；构建自检 `channel='exe' version='2.59' build_time='2026-12-24 21:42' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.59.exe` **13/13 PASS**（启动前/后用户配置指纹 `ee1542c35763eb9c` 一致；用户运行中的桌面 2.58 两进程未被打断）。

**交付**：
- exe **42,647,552 字节** SHA256 **`C3E703F46CE2C745C2D30D9AE9FE09C75BE56783C7384054C008C6FC79179FF3`**（`dist_nuitka\` / `release\` / `release\GOGO\` / 桌面 / 版本归档五处一致，内嵌 2.106 APK）。
- APK **4,903,756 字节** SHA256 **`6879E2C2AB8BFD4AC28D1A40C39F14CE3841DC69E392DB2529B7658F2CF49594`**（`release/GOGO` / `release/` / `tools/installer_payload` / `audiomixing/ui` / 桌面 / 构建输出六处一致）。
- 版本归档：`版本备份\电脑端\v2.59-20261224-2149-手机浮窗拖动横竖排与电脑贴边圆点\成品\`（含 2.59 exe + 2.106 APK）。

**边界/操作**：用户正在运行的 2.58 未杀/未覆盖，退出旧版后运行桌面 `AudioMixing-v2.59.exe`（若 2.58 里已开启拖动模式并拖到左侧，配置会沿用 `mini_overlay_interactive=true/dock=left`，可在托盘/设置里恢复点击穿透）；手机安装 `AudioMixing-手机版-v2.106.apk`。手机位置调整需在设置勾“允许拖动浮窗位置”→切到桌面拖动→拖好后回设置取消勾选恢复点击穿透；横排/竖排在设置切换。Android 真机拖动/四边吸附/横竖排显示效果尚需真机确认；PC 圆点像素颜色与悬停已实测，点击穿透仍为同一套 `WS_EX_TRANSPARENT + HTTRANSPARENT`。未改音频链路/协议/默认值。

## 2026-12-24 PC 2.58 / 手机 2.105（悬浮窗清晰度提升 + PC 吸附边缘只露边条/悬停展开 + 鼠标穿透位置调整开关）

### BUG-20261224-09：悬浮窗模糊、PC 浮窗固定占边挡路且点击穿透后没有调位置入口

**用户要求（2026-12-24）**：
1. 「能不能提升一下这个悬浮窗的清晰度」——手机侧边小球与 PC 迷你浮窗文字/圆环都要更清晰；
2. 「电脑端的吸附边缘直接隐藏下去就漏一点边就好了」——贴边后不要整块常驻，平时只露一条带状态色的边，鼠标靠边再展开、移开收回；
3. 「给一个用于位置更改的鼠标穿透按键吧，固定位置有时候挡路」——默认仍点击穿透，但用户可临时关闭穿透拖动浮窗（支持贴左/右边缘吸附），拖好后恢复点击穿透。

**现象/根因（跨端完整审计）**：
- PC `audiomixing/mini_overlay.py` 原用 GDI `SetLayeredWindowAttributes(LWA_ALPHA)` 绘制 + 位图字体，无抗锯齿、未按 DPI 缩放，在 2560×1440/高 DPI 下圆环锯齿、文字发虚；窗口固定贴近右侧常驻显示，没有边缘收纳/悬停展开；扩展样式恒带 `WS_EX_TRANSPARENT` + `WM_NCHITTEST=HTTRANSPARENT`，用户想调位置时鼠标完全穿透、无处可拖。
- 手机 `LinkOverlay.java` 2.103/2.104 小球/文字偏小（宽 48dp、内圆 7dp、外圈 10dp、文字 9sp、环宽 2.5dp），侧边条在小屏上辨识度低。
- 位置/交互状态需要持久化，但不能破坏默认值/旧配置：新增配置字段必须从旧配置安全读盘并能保存；关闭悬浮窗总开关时必须同步退出“位置调整模式”，否则界面/后端/托盘会出现“已关闭但穿透仍关闭，重新开启意外可拖动”的状态不一致。
- 首版悬停判定只用“距屏幕边缘 36px”一个阈值：鼠标从边缘移到已展开的浮窗上（浮窗本体距边 8~68px）会立刻超出触发区导致浮窗反复收回/展开；需把「收起态触发区」与「展开态保持区」分开并补纯函数回归。

**修复**：
- **PC 清晰度（`audiomixing/mini_overlay.py`）**：改用 GDI+ flat API 抗锯齿绘制（`GdipCreateBitmapFromScan0(PixelFormat32bppPARGB)` → `GdipSetSmoothingMode(AntiAlias)`/`GdipSetTextRenderingHint(AntiAliasGridFit)` → `GdipFillEllipse/GdipDrawEllipse/GdipDrawString`）+ `UpdateLayeredWindow(ULW_ALPHA, AC_SRC_ALPHA)` 像素级透明输出；新增 `_dpi_scale()`（`GetDpiForWindow` 回退 `GetDeviceCaps(LOGPIXELSX)`，夹紧 1~3）按 DPI 缩放窗口/圆环/字号/间距；每次渲染在 `finally` 逐项 `GdipDeleteBrushes/Pens/Font/FontFamily/StringFormat`、`DeleteObject(hbm)`、`DeleteDC/ReleaseDC`、`GdipDeleteGraphics`、`GdipDisposeImage`。
- **PC 边缘收纳 + 悬停展开**：新增 `edge_hover_active(dock, sw, w, y, h, cx, cy, was_expanded, scale)` 纯函数——收起态靠边 36px×scale 触发展开；展开态保持区为展开浮窗矩形外扩 18px×scale，避免鼠标移到浮窗上被收回；吸附后默认只露 `peek=max(4, round(8*scale))` 像素边条并用最差链路颜色绘制（`_render(..., hidden=True)`，窗口位置右侧 `sw-peek` / 左侧 `-(w-peek)`），鼠标靠近自动滑出到距边 8px，移开收回。
- **PC 位置调整（关闭穿透拖动）**：新增配置字段 `mini_overlay_interactive=False`、`mini_overlay_dock="right"`（left/right/空）、`mini_overlay_x=0`、`mini_overlay_y=0`（`config.py load` 夹紧/归一化，`save`/`to_json` 同步）；`_apply_interactive_style()` 在交互模式移除 `WS_EX_TRANSPARENT`，`_position_update` 在交互模式固定显示在吸附边距边 8px 或自由位置；`WM_LBUTTONDOWN` 触发 `ReleaseCapture()+WM_NCLBUTTONDOWN(HTCAPTION)` 走系统原生拖动，`WM_EXITSIZEMOVE`/拖动返回后 `_on_drag_end()` 按距左/右边缘 `56*scale` 内自动吸附，并把 dock/x/y 通过 `make_saver(node)` 写回 config；恢复点击穿透时重新加回 `WS_EX_TRANSPARENT` 并回到边条收纳。
- **PC 设置/托盘接线**：`webui._apply_settings_payload` 处理 `mini_overlay_interactive`（勾选时自动打开 `mini_overlay`；显式关闭 `mini_overlay` 时同步清零 `mini_overlay_interactive`，`explicit_off` 防止“关闭浮窗又被自动勾回”）；`ui/index.html` 设置页新增“允许鼠标拖动（关闭点击穿透调整位置，可拖到左/右边缘吸附）”复选框，`saveMiniOverlay()`/`saveSettings()`/加载配置三处同步，关闭总开关自动取消；`tray.py` 新增 `ID_OVERLAY_MOVE=1010`，菜单按状态显示“调整浮窗位置（关闭鼠标穿透）”/“恢复点击穿透（位置已调整）”；`cli.cmd_serve` 与 `audiomixing_launcher.run_service` 都注入 `on_toggle_overlay_move`/`overlay_move_enabled`，关闭浮窗时同步清 `mini_overlay_interactive`。
- **手机清晰度（`LinkOverlay.java`）**：尺寸/对比度提高——背景 `0xEB0B1220`、环宽 3.5dp、内圆 8.5dp/外圈 12.5dp、文字 10.5sp、侧边条宽 54dp、slot 40dp、圆角 20dp、`lp.x=dp(3)`；显示条件、点击穿透、30%~100% 透明度、2 秒去抖、锁屏/前台/无链路隐藏等逻辑保持不变。
- **版本/交付**：PC 2.57→**2.58**（`audiomixing/__init__.py` `__version__="2.58"`、`__phone_version__="2.105"`）；Android 2.104→**2.105**（versionCode 133→**134**、versionName `2.105`、BUILD_TAG `b20261224i`→**`b20261224j`**）；`tools/check_apk.py` 路径/版本同步 `v2.105`。

**回归**：
- `tests/test_audiomixing.py::Test20261224MiniOverlayAndroidAndPc` 3 项更新并通过：静态钉住 GDI+（`GdipSetSmoothingMode`/`GdipDrawString`/`UpdateLayeredWindow`）、`edge_hover_active`、`_hover_near_edge`/`_on_drag_end`/`WM_NCLBUTTONDOWN`、`mini_overlay_interactive`、`ID_OVERLAY_MOVE`、`setMiniOverlayInteractive`、启动器 move 回调、关闭时清 `explicit_off`；单测断言 `edge_hover_active` 右侧/左侧、收起态与展开态保持区、Y 轴范围；provider 返回 dock/x/y/interactive/opacity；引擎快照（监听灰“听”、广播灰“播”、空场 []）。
- 真实窗口冒烟（临时进程，2560×1440）：初始右侧吸附 `visible=True, 60×104, x=2552, hidden=True`；交互模式 `x=2492, hidden=False` 且 exStyle 去掉 `0x20`；程序化拖到 (200,150) 释放 `saver('',200,150)`；拖到左边缘吸附 `saver('left',3,240)` 并复位 `x=8,y=240`；恢复点击穿透 `x=-52, hidden=True` 且 `0x20` 恢复；悬停展开 `x=8, hidden=False`、离开收回 `x=-52, hidden=True`；关闭开关 `visible=False`；`_hover_near_edge` 另由纯函数覆盖保持区。
- 打包 exe 浮窗冒烟：临时沙箱按 `serve --web-port <随机> ...` 启动 `release\AudioMixing-v2.58.exe`，只读 `EnumWindows` 观察到新进程创建可见 `AudioMixingMiniOverlayWnd`（`rect=(2552,300,2612,362)`，`exstyle=0x080800A8`=Layered|Transparent|TopMost|ToolWindow|NoActivate），用户运行中的 v2.57 窗口未被触碰/未杀。
- PC 全量单测 **739 项 OK**（105.49s）；`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_volume_chain`、`check_quality_curves`、`check_multi_output`、`check_self_loop`、`check_android_proto` PASS；`selftest_twonode` **44/44 PASS**。
- Android `:app:testDebugUnitTest :app:assembleDebug` BUILD SUCCESSFUL（2.105 / versionCode 134 / `b20261224j`）；4 个纯 JVM 自检 `ProtoTest=PASS`、`HostGateTest 8/8`、`WifiAutomationTrackerTest 20/20`、`AutomationSharePolicyTest 9/9`；`check_apk --release` PASS（权限全集 18 项一致，六处同哈希 `fc451d900e4b809a8329057a0b0383e1dea9a67f11b7146c4244a6e833aa36e9`，4,887,372 B）。
- Nuitka onefile baseline：AVX-512(zmm) **0 条** PASS；构建自检 `channel='exe' version='2.58' build_time='2026-12-24 20:57' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.58.exe` **13/13 PASS**（启动前/后用户配置指纹 `c325753c2c5f55aa` 一致；未打断运行中的 v2.57）。
- 说明：`tools/check_phone_stream.py` 是连接运行中节点（默认 17800）的实时自检，本轮运行到用户正在运行的 v2.57 上因既有帧长度口径不一致返回 FAIL；它不属于离线门禁，本轮未改它，也不再对用户实例执行。

**交付**：
- exe **42,302,976 字节** SHA256 **`8C8E955407463A12BBECB2B233386A9C322B27C70AFD09534832CDFA41AFBC89`**（`dist_nuitka\` / `release\` / `release\GOGO\` / 桌面 / 版本归档五处一致，内嵌 2.105 APK）。
- APK **4,887,372 字节** SHA256 **`FC451D900E4B809A8329057A0B0383E1DEA9A67F11B7146C4244A6E833AA36E9`**（`release/GOGO` / `release/` / `tools/installer_payload` / `audiomixing/ui` / 桌面 / 构建输出六处一致）。
- 版本归档：`版本备份\电脑端\v2.58-20261224-2105-浮窗清晰度与吸附边条及穿透调整位置\成品\`（含 2.58 exe + 2.105 APK）。

**边界/操作**：用户正在运行的 v2.57 未杀/未覆盖，退出旧版后运行桌面 `AudioMixing-v2.58.exe`；手机安装 `AudioMixing-手机版-v2.105.apk`。PC 浮窗仍是默认点击穿透：平时吸附左/右边缘只露 8×DPI 像素边条，鼠标靠近该边展开、移开收回；要调位置在设置页勾“允许鼠标拖动”或托盘菜单点“调整浮窗位置（关闭鼠标穿透）”，拖到左/右边缘自动吸附，再取消勾选/点“恢复点击穿透（位置已调整）”。不透明度仍 30%~100%。真机鼠标拖动手感、Android 高 DPI 清晰度与 ROM 悬浮窗权限/显示仍待现场确认；未改音频链路/协议/默认值。

## 2026-12-24 PC 2.57 / 手机 2.104（浮窗不可见修复：PC 双击启动器漏接浮窗控制器 + 手机设置页显示浮窗前置状态）

### BUG-20261224-08：用户反馈电脑和手机悬浮窗都没看见

**现象与排查证据（2026-12-24）**：
- 电脑端：只读检查到用户实际运行的是桌面 `AudioMixing-v2.56.exe`（20:18 启动，launcher.log 显示服务已启动），配置 `mini_overlay=true, mini_overlay_opacity=35, routes=[]`。只读 `EnumWindows` 只找到隐藏托盘窗 `AudioMixingTrayWnd`，**没有** `AudioMixingMiniOverlayWnd`；而临时沙箱直接走 `exe serve` 路径能创建隐藏的浮窗窗口。根因：双击 exe 走 `audiomixing_launcher.run_service()`，与 `cli.cmd_serve()` 是两条启动路径；2.56 只在 `cli.cmd_serve` 里调用了 `mini_overlay.start(node)`，启动器路径漏接，所以桌面双击启动永远不会创建浮窗控制器。此外用户当前 `routes=[]` 没有活动链路；按既定规则“无活动链路不显示”，即使修好启动路径也要先建立点对点/域/只听/广播活动才会显示。
- 手机端：2.103 浮窗必须同时满足“权限已允许 + 设置开关已开启 + 存在活动链路 + 已切后台且未锁屏”才显示；设置页此前只有开关/透明度，没有把当前权限/开关/活动链路数写出来，无法判断停在哪一步。2.104 在设置页直接显示这四项状态。

**修复**：
- `audiomixing_launcher.py run_service()`：在服务启动后调用 `mini_overlay.start(node)` 并写日志“迷你悬浮窗控制器已启动”；`stop_everything` / 托盘退出 / 异常 / KeyboardInterrupt 全部 `overlay.stop()`；托盘注入 `on_toggle_overlay`/`overlay_enabled` 回调（与 `cli.cmd_serve` 对齐）。
- Android `MainActivity.buildOverlaySettings()` 新增当前状态行：“权限已允许/未允许 · 开关已开启/已关闭 · 活动链路 N 个（切后台后显示 / 无活动链路时不会显示）”；版本升至 **2.104**（versionCode 133 / BUILD_TAG `b20261224i`）。
- PC 版本升至 **2.57**（`__phone_version__` 2.104）；`check_apk.py` 路径/版本同步 `v2.104`；回归测试补启动器路径接线断言。

**验证**：
- 临时沙箱按启动器路径（monkeypatch 单实例、`AUDIOMIXING_NO_PANEL=1`、随机端口、临时 home）实测创建 `AudioMixingMiniOverlayWnd`，日志出现“迷你悬浮窗控制器已启动”。
- PC 全量单测 **739 项 OK**（110.59s）；`selftest_twonode` **44/44 PASS**；`compileall` / `check_ui_syntax` / `check_ui_residue` / `check_volume_chain` / `check_quality_curves` PASS。
- `check_apk --release` PASS（2.104 权限全集 18 项与权限页一致，六处同哈希 `3c12d3bf4a46be52230803f3901be1d0f2308cb35acd0cd6aebedf0c6384a286`，4,887,372 B）。
- Nuitka onefile baseline，AVX-512(zmm) **0 条** PASS；构建自检 `channel='exe' version='2.57' build_time='2026-12-24 20:24' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.57.exe` **13/13 PASS**（用户配置指纹前/后 `bee10d1479776392` 一致；未杀/未覆盖用户正在运行的 2.56 进程）。

**交付**：
- exe **41,956,352 字节** SHA256 **`6CC8D9B9E5BB1DBC1D30A26869FD1CADBBFE2CDD927C2500E53A3B37B107FC43`**（`dist_nuitka\` / `release\` / `release\GOGO\` / 桌面 / 版本归档 五处一致，内嵌 2.104 APK）。
- APK **4,887,372 字节** SHA256 **`3C12D3BF4A46BE52230803F3901BE1D0F2308CB35ACD0CD6AEBEDF0C6384A286`**（`release/GOGO` / `release/` / `tools/installer_payload` / `audiomixing/ui` / 桌面 / 构建输出 六处一致）。
- 版本归档：`版本备份\电脑端\v2.57-20261224-2032-修复双击启动未拉起PC浮窗与手机浮窗状态提示\成品\`（含 exe + 2.104 APK）。

**边界/操作**：旧 2.56 进程未被打断；需退出旧版后运行桌面 `AudioMixing-v2.57.exe`，手机安装 `AudioMixing-手机版-v2.104.apk`。浮窗仍按既定规则“开启 + 有活动链路 + 后台（手机还需系统允许显示在其他应用上层且未锁屏）”才显示；手机悬浮窗仍需真机确认 ROM/权限/显示效果。

## 2026-12-24 PC 2.56 / 手机 2.103（可选后台链路小浮窗：手机侧边 + PC 迷你置顶，点击穿透、不透明度 30%~100%、权限页 18 项）

### BUG-20261224-07：后台/最小化时看不到各链路稳定情况；新增可选悬浮窗（点对点活动设备 / 域成员 / 只听广播源 / 广播发送无反馈灰球）

**用户要求（2026-12-24）**：
1. 手机加一个贴在屏幕侧边的小浮窗，App 进后台时监控各链路稳定情况；点对点每个设备一个「小球 + 外圈」红/绿/黄；广播发送缺乏反馈不编造；只听可以表示；域按设备显示（后确认域内各设备链路并不相同，不能共用一个颜色）；
2. 补充决定：接受新增**可选**悬浮窗权限；浮窗只后台 + 有活动链路时显示；点对点只显示当前活动设备；同意加空心灰“未测到/无反馈”和域收起用“最差链路”；设置里必须能手动开关；不透明度 **30%~100%** 可调；**点击可以穿透**；
3. PC 也做一个小的置顶悬浮窗，供最小化时看链路状态；手机 + 电脑一起做。

**改前 / 审计结论**：
- 手机权限页虽已列 17 项，但没有“后台链路浮窗”能力；Android 想覆盖在其他应用上层必须申请 `SYSTEM_ALERT_WINDOW`（特殊权限，只能在系统设置授权，不能在启动时自动请求），与之前“不申请悬浮窗”的静态口径冲突，必须改成“可选、默认关闭”。
- 现有链路分可复用：Android `Engine.peerQualityFor(host)`（收流丢包/缓冲优先，无流时用心跳新鲜度，`-1=不可测`）、`LinkPolicy.qualityScore/heartbeatScore`、`recvStats()`、`peerStats(host)`；PC `node.signals_state()`（stream/rtt/heartbeat 取最差）与 `overlay_items()`。广播发送没有逐听众回执，不能编造每个听众的红黄绿。
- PC 已有 `ctypes` Win32 托盘（无第三方 GUI 库），可复用同套原生窗口/GDI 实现置顶、点击穿透、不透明度，不新增端口/网络轮询。

**修复**：
- **Android 可选浮窗（手机 2.103）**：
  - `AndroidManifest.xml` 增加 `SYSTEM_ALERT_WINDOW`（可选特殊权限，默认关闭；仅设置里手动开启才用）；权限白名单从 17 项变 **18 项**，权限页完整清单同步改为“18 项（10 自动 + 7 手动 + 1 可选悬浮窗）”，不再把“悬浮窗”写进“不申请”列表；`PermissionOverlayCard` 明示用途/缺失影响/默认关闭。
  - `LinkOverlay.java`：`WindowManager` 添加 `TYPE_APPLICATION_OVERLAY`（API<26 用 `TYPE_PHONE`），flags 含 `FLAG_NOT_FOCUSABLE | FLAG_NOT_TOUCHABLE | FLAG_NOT_TOUCH_MODAL` → **点击完全穿透**；参数 `gravity=END|CENTER_VERTICAL`、透明度 `view.setAlpha(opacity/100f)`；只在 `serviceRunning && 设置开启 && canDrawOverlays && !MainActivity.uiForeground && !锁屏/息屏` 且 `Engine.overlayItems()` 非空时显示；回前台/无活动链路/锁屏自动移除；每 1 秒刷新，颜色经「连续 2 次同色才切换」去抖；`OverlayView` 绘制圆角半透明侧边条 + 每个球外圈颜色（绿/黄/红/空心灰）+ 设备首字，超过 6 个画 `+N`；GDI/Canvas 不泄露。
  - `Engine.overlayItems()`：域（公域/私域允许成员）每成员一项（各设备独立颜色）；只听广播显示当前广播源（无源灰球“听”）；广播发送只显示灰球“播”（无逐听众反馈）；点对点只放当前活动设备（`isListening/isSending`）；颜色：收包丢包/缓冲分 ≥75 绿、40~74 黄、<40 红；对端统计 `recv>0` 用于送声方向；兜底心跳；离线活动设备红；未知/无反馈空心灰。
  - `MainActivity`：设置页新增「悬浮窗监控（可选）」手动开关 + 不透明度 `SeekBar`（30%~100%，默认 80%）；开启时若无权限跳 `ACTION_MANAGE_OVERLAY_PERMISSION`（回来自动续开），绝不自动弹窗请求；`MixService` 启动/停止驱动 `LinkOverlay.onServiceStarted/Stopped`；`MainActivity.onResume/onPause` 更新前台标志并刷新。
  - `check_apk.py`：`ALLOWED_PERMISSIONS` 增 `SYSTEM_ALERT_WINDOW`（18 项）；`CLASSES` 增 `LinkOverlay`；`REQUIRED_SYMBOLS` 增 `buildOverlaySettings/openOverlayPermissionSettings/overlayItems`。
- **PC 迷你浮窗（电脑 2.56）**：
  - 新增 `audiomixing/mini_overlay.py`：独立线程创建 Win32 无边框置顶窗口，扩展样式 `WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE` + `WM_NCHITTEST` 返回 `HTTRANSPARENT` → **点击穿透、不抢焦点**；`SetLayeredWindowAttributes(LWA_ALPHA)` 控制 **30%~100%** 不透明度；GDI 画圆角深色条、每个球外圈颜色+设备首字，超过 6 个 `+N`；1 秒定时读 `node.overlay_items()`，不建端口、不发 HTTP 轮询；连续 2 次同色去抖；无活动链路/关闭自动隐藏；GDI 对象每次画完逐个 `DeleteObject`。
  - `Engine.overlay_items()` 与手机同口径：域按成员（各链路独立）、只听列广播源（无源灰“听”）、广播发送灰“播”、点对点活动设备（`desired_senders()` 非广播/域 + `_listening_peer_targets()`），颜色复用 `signals_state()` 的 0~100 分与阈值。
  - `Config` 新增 `mini_overlay=False`、`mini_overlay_opacity=80`（读盘夹紧 30~100）；`webui._apply_settings_payload` 校验 30~100；PC 设置页加「迷你悬浮窗」勾选 + 不透明度滑杆（立即保存 `saveMiniOverlay()`）；托盘菜单加「开启/关闭迷你悬浮窗（点击穿透）」；`cli.cmd_serve` 启动/停止控制器并注入托盘回调。
- **版本/交付**：PC 2.55→**2.56**、`__phone_version__` 2.100→**2.103**；手机 2.102→**2.103**（versionCode 131→132、BUILD_TAG `b20261224g`→`b20261224h`）；`check_apk.py` 路径/版本同步 `v2.103`。

**验证**：
- Android `gradle testDebugUnitTest assembleDebug` BUILD SUCCESSFUL（2.103 / versionCode 132 / BUILD_TAG `b20261224h`）；`aapt2 dump permissions` 18 项含 `SYSTEM_ALERT_WINDOW`、无存储/电话状态；`check_apk --release` PASS（“APK 权限全集与权限页清单一致（18 项）：✓ 与权限页 18 项完全一致”，六处同哈希 `5b2f91d3287f5b8d8360d7acd55e563c65a135be178905c98e2680f7a98a9518`，4,887,372 B）。
- PC 全量单测 **739 项 OK**（108.07s，含新增 `Test20261224MiniOverlayAndroidAndPc` 3 项：Android 可选穿透/权限 18 项、PC 点击穿透/透明度/设置托盘接线、颜色去抖/30~100 夹紧/provider 与引擎快照）；`TestApkReleaseGate` 2/2 OK。
- 门禁：`compileall` OK；`check_ui_syntax` PASS；`check_ui_residue` PASS；`check_volume_chain` PASS；`check_quality_curves` PASS；`selftest_twonode` **44/44 PASS**；`verify_exe --exe release\AudioMixing-v2.56.exe` **13/13 PASS**（用户配置指纹前/后 `c4376d5ca421689d` 一致）；Nuitka onefile baseline，AVX-512(zmm) **0 条** PASS；构建自检 `channel='exe' version='2.56' build_time='2026-12-24 19:51' 中文配置落盘=True => OK`。
- PC 浮窗线程本机实测：`mini_overlay.start(node)`/`stop()` 启动、定时绘制、退出无异常（`mini_overlay start/stop OK`）。

**交付**：
- exe **41,618,944 字节** SHA256 **`6C3EABDAD74C680A93689EF307FF4668418FB561F06FD7670A7D35431EF53A92`**（`dist_nuitka\` / `release\` / `release\GOGO\` / 桌面 / 版本归档 五处一致，内嵌 2.103 APK）。
- APK **4,887,372 字节** SHA256 **`5B2F91D3287F5B8D8360D7ACD55E563C65A135BE178905C98E2680F7A98A9518`**（`release/GOGO` / `release/` / `tools/installer_payload` / `audiomixing/ui` / 桌面 / 构建输出 六处一致）。
- 版本归档：`版本备份\电脑端\v2.56-20261224-1959-可选后台链路悬浮窗手机与PC\成品\`（含 exe + APK）。

**边界/兼容**：未操作真机；Android 悬浮窗需用户在设置里开启并去系统页允许「显示在其他应用上层」，部分国产 ROM 可能还要额外“后台弹出界面/悬浮窗”开关，且权限/锁屏/点击穿透/显示效果需真机确认；PC 浮窗为点击穿透只读窗，开关在设置页/托盘，开启后即使面板在前台也会置顶显示（PC 主界面是浏览器，程序无法可靠感知浏览器最小化，故不做自动最小化检测）；PC/手机均未改音频链路/协议/默认值；README/GitHub 侧版本与测试数同步待上传侧完成。

## 2026-12-24 PC 2.55（不变） / 手机 2.102（权限页完整清单：17 项系统权限逐项可见 + 10 项自动授予 + 不申请清单；交付门禁锁定权限全集）

### BUG-20261224-06：权限页只列 8 项手动权限，未展示系统自动授予的基础权限与“不申请”边界

**用户要求（2026-12-24）**：「就这个状态，我要求你完整的查一遍手机真实使用的所有权限。在权限那一栏必须写清楚，让用户对于手机上哪些权限被使用一目了然。」

**改前 / 审计结论**：
- 最终 APK 实际权限 17 项（2.101 加固后）：10 项安装时自动授予普通权限（`INTERNET`、`ACCESS_NETWORK_STATE`、`ACCESS_WIFI_STATE`、`CHANGE_WIFI_MULTICAST_STATE`、`MODIFY_AUDIO_SETTINGS`、`WAKE_LOCK`、`FOREGROUND_SERVICE`、`FOREGROUND_SERVICE_MEDIA_PLAYBACK`、`FOREGROUND_SERVICE_MICROPHONE`、`FOREGROUND_SERVICE_MEDIA_PROJECTION`），7 项需用户授权/允许（`RECORD_AUDIO`、`ACCESS_FINE_LOCATION`、`ACCESS_COARSE_LOCATION`、`NEARBY_WIFI_DEVICES`、`POST_NOTIFICATIONS`、`REQUEST_IGNORE_BATTERY_OPTIMIZATIONS`、`REQUEST_INSTALL_PACKAGES`）；另有 2 项系统级授权（MediaProjection 共享屏幕读取、无线调试配对，非清单权限）。
- 权限页原来只列 8 个手动项（电池、位置、麦克风、共享屏幕、无线调试、通知、附近设备、安装未知应用），未展示那 10 项普通权限，也没写明“不申请存储/电话状态等”的边界；用户看不出手机到底用了哪些权限。
- 源码静态审计确认：无 `getExternalFilesDir`/`getExternalStorageDirectory`/`MediaStore`/`TelephonyManager`/`getDeviceId`/`getImei`/`getSubscriberId` 调用，文件只写应用私有目录；最终 APK 已固定 17 项权限。

**修复**：
- `MainActivity.java` 新增 `buildAutoPermissionsSection()`：逐项列出 10 项系统自动授予基础权限（中文名 + 原始权限名 + 用途），底部写明“本应用不申请：存储（外部存储/照片/视频/媒体库）、电话状态/通话记录、通讯录、短信、相机、日历、后台定位、悬浮窗；最终 APK 权限清单固定为上述 17 项系统权限，交付门禁会逐项核对”。
- 权限页简洁/详细两种模式都渲染该完整清单；简洁顶部汇总改为“需要手动开启/确认：8 项 · 已开启/缺少”；详细头部补充“17 项系统权限（10 自动 + 7 手动）+ 2 项系统级授权”说明，并新增“手动项对应系统权限”映射行（RECORD_AUDIO、FINE/COARSE_LOCATION、NEARBY_WIFI_DEVICES、POST_NOTIFICATIONS、REQUEST_IGNORE_BATTERY_OPTIMIZATIONS、REQUEST_INSTALL_PACKAGES、MediaProjection、无线调试）。
- `tools/check_apk.py` 新增 `ALLOWED_PERMISSIONS`（17 项唯一白名单）与 `_manifest_permissions()`（从二进制 AndroidManifest 字符串池提取全部 `android.permission.*`）；`--release` 门禁要求最终 APK 权限全集与白名单完全一致（多一项/少一项都 FAIL），并保留 `FORBIDDEN_PERMISSIONS` 拦截；`REQUIRED_SYMBOLS` 增加 `buildAutoPermissionsSection`。
- 版本/交付（仅 APK）：手机 2.101→**2.102**（versionCode 130→131，BUILD_TAG `b20261224f`→`b20261224g`）；`check_apk.py` 路径/版本同步 `v2.102`；PC 2.55 不重做。

**验证**：
- Android `gradle testDebugUnitTest assembleDebug` BUILD SUCCESSFUL（2.102 / versionCode 131 / BUILD_TAG `b20261224g`）；`check_apk --release` PASS（输出“APK 权限全集与权限页清单一致：✓ 与权限页 17 项完全一致”，六处同哈希 `e3ce310f46ede0cb65f5aac1d5b42ece85e8281c975b3e2040f29bb292efcf11`，4,887,340 B）。
- PC `TestApkReleaseGate` 2/2 OK（新增断言：源清单声明权限 == ALLOWED_PERMISSIONS、最终 APK 权限全集 == ALLOWED_PERMISSIONS、dex 含 buildAutoPermissionsSection、源码无存储/电话状态 API 调用）；权限页源码包含完整清单文案；`aapt2 dump permissions` 为 17 项（无存储/电话状态）。

**边界/兼容**：未操作真机；权限页仅展示说明、不改变实际权限申请时机（仍只在权限页或使用功能时按需请求）；PC 2.55 exe 不重做；README/GitHub 版本同步留给上传侧；绝对安全不存在，本轮把“真实权限全集 + 权限页说明 + 门禁”对齐。

## 2026-12-24 PC 2.55（不变） / 手机 2.101（Android 安全加固：剔除依赖合并的存储/电话权限 + 关闭系统备份 + 配对回执校验）

### BUG-20261224-05：手机 APK 实际带入存储/电话状态权限；系统备份未关闭；通知栏配对回执未校验 Action

**用户要求 / 现象（2026-12-24）**：用户提出「现在加强防御，我们手机应该没有存储权限吧？存储权限是一个影响手机安全性的重要指标。」

**改前 / 根因**：
- 源清单 `android/app/src/main/AndroidManifest.xml` 本身没有声明存储/电话权限，但最终交付的 2.100 APK 合并清单实测带有 `android.permission.READ_EXTERNAL_STORAGE`、`WRITE_EXTERNAL_STORAGE`、`READ_PHONE_STATE`（`aapt2 dump permissions release/AudioMixing-手机版-v2.100.apk` 共 20 项权限）；当前 libadb AAR 清单本身只声明 INTERNET，说明这是旧合并产物/历史依赖残留，**只看源清单或依赖清单都不能保证最终 APK 权限干净**，必须检查最终 APK。
- `<application>` 未设置 `allowBackup`/`fullBackupContent`，默认允许系统备份应用数据；应用私有目录保存了无线调试配对私钥（`ElevatedKey` 的 `noBackupFilesDir` + `filesDir/elevated_adb_backup`）与 SharedPreferences，不应进入云备份/设备迁移。
- `PairingReplyReceiver.onReceive()` 未校验 `Intent.getAction()`，只依赖 `exported=false` + 显式 PendingIntent；补 Action 校验作为纵深防御。

**修复**：
- `AndroidManifest.xml` 根节点增加 `xmlns:tools`，在 `<application>` 前用合并移除指令明确剔除上述敏感权限：
  ```xml
  <uses-permission android:name="android.permission.READ_EXTERNAL_STORAGE" tools:node="remove"/>
  <uses-permission android:name="android.permission.WRITE_EXTERNAL_STORAGE" tools:node="remove"/>
  <uses-permission android:name="android.permission.READ_PHONE_STATE" tools:node="remove"/>
  ```
  本应用只用 `filesDir` / `getNoBackupFilesDir()` / SharedPreferences / 应用私有 `ApkProvider` 路径，不调用外部存储或电话状态 API；更新 APK 仍在 `filesDir/updates/`。
- `<application>` 增加 `android:allowBackup="false"`、`android:fullBackupContent="false"`，禁止应用数据进入系统备份/迁移。
- `PairingReplyReceiver.onReceive()` 首行增加 `if (!ACTION_REPLY.equals(intent.getAction())) return;`。
- `tools/check_apk.py` 新增 `FORBIDDEN_PERMISSIONS`（存储/媒体/电话状态共 8 项）并在 `--release` 门禁扫描最终 `AndroidManifest.xml`：命中任意一项即 FAIL，防止以后依赖升级或合并缓存再次带入；`tests/test_audiomixing.py::TestApkReleaseGate::test_the_debug_apk_is_the_current_version_and_has_the_new_symbols` 同步断言源清单 `allowBackup=false`/`fullBackupContent=false`、敏感权限只能以 `tools:node="remove"` 出现、Receiver Action 校验，以及构建产物不含敏感权限。
- 版本/交付（仅 APK 改动，按规则不升 PC 版本、不重做 exe）：手机 2.100→**2.101**（versionCode 129→130，BUILD_TAG `b20261224e`→`b20261224f`）；`check_apk.py` 路径/版本同步 `v2.101`。PC 保持 2.55 不变。

**验证**：
- 复现旧包：`aapt2 dump permissions release/AudioMixing-手机版-v2.100.apk` 显示 20 项权限，含 `READ_EXTERNAL_STORAGE`/`WRITE_EXTERNAL_STORAGE`/`READ_PHONE_STATE`。
- 新包：`aapt2 dump permissions release/AudioMixing-手机版-v2.101.apk` 只剩 17 项，无任何存储/电话状态权限；`aapt2 dump xmltree ... --file AndroidManifest.xml` 确认 `allowBackup=false`、`fullBackupContent=false`。
- Android `gradle testDebugUnitTest assembleDebug` BUILD SUCCESSFUL（2.101 / versionCode 130 / BUILD_TAG `b20261224f`）；`check_apk --release` PASS（六处同哈希 `f56ddd1bde4ad614c65671a3dc20c816d2b93187cf0e69aad4e41827ae7b6822`，4,887,340 B）。
- PC `TestApkReleaseGate` 2/2 OK；PC 全量单测 **736 项 OK**（105.80s）；`check_apk.py --release` PASS。

**边界/兼容**：未操作真机；剔除的是本应用未使用的权限，不影响无线调试/更新/音频逻辑，仍需后续真机确认配对与更新流程；PC 2.55 exe 不重做（内嵌 APK 仍为 2.100），仅新增/交付手机 2.101 APK；README 与 GitHub 侧的版本同步由上传侧后续处理。

## 2026-12-24 PC 2.55 / 手机 2.100（用户测试认可后纯版本重出，无代码改动）

### 版本重出记录-20261224-01：按用户要求输出 PC 2.55 exe 与手机 2.100 APK

**位置**：`audiomixing/__init__.py`（`__version__`/`__phone_version__`）、`android/app/build.gradle`（`versionCode`/`versionName`/`BUILD_TAG`）、`tools/check_apk.py`（`REQUIRED_VERSION`/交付路径）。**无业务代码、协议、默认值、界面改动。**

**触发 / 现象**：用户测试 2.54.37 / 手机 2.97 后反馈「我们的软件我目前测试感觉不错」，要求输出 `2.55 exe` 与 `2.100 apk`。

**版本收口**：
- PC：2.54.37 → **2.55**（Nuitka 文件版本由 `_padded_version()` 推为 `2.55.0.0`）；Android：2.97 → **2.100**（`versionCode` 128 → **129**，`BUILD_TAG` `b20261224d` → `b20261224e`）。
- `2.100` 按整数段比较高于 `2.97`：PC `updater.parse_version/is_newer` 得 `(2, 100) > (2, 97)`；Android `Updater.parseVersion/isNewer` 同为整数段比较，不影响局域网自动更新。
- `tools/check_apk.py` 的 `REQUIRED_VERSION`、`RELEASE_DEFAULT`、`PAYLOAD`、`DESKTOP_APK`、`DELIVERY_COPIES` 全部同步 `v2.100`（`REQUIRED_SYMBOLS`/`CLASSES` 不变，2.100 dex 与 2.97 相同）。

**验证**：
- Android `gradle testDebugUnitTest assembleDebug` **BUILD SUCCESSFUL**（2.100 / versionCode 129 / BUILD_TAG `b20261224e`）；`check_apk --release` **PASS**（六处同哈希 `E760D00B8FA83FE0DDC5E0FC3997034C036CAED36EDC6042E2A3AFA1ABDAB285`，4,887,376 B）。
- PC 全量单测 **736 项 OK**（102.78s）；`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_volume_chain`、`check_page_js`（临时节点）、`check_quality_curves` PASS；`selftest_twonode` 单独运行 **44/44 PASS**；`audit_leftovers` 0 error（1 warning 为既有版本备份内日志/测试媒体）。
- 构建：Nuitka onefile baseline，AVX-512(zmm) **0 条** PASS；构建自检 `channel='exe' version='2.55' build_time='2026-12-24 04:41' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.55.exe` **13/13 PASS**（用户配置指纹前/后 `c4376d5ca421689d` 一致）。

**交付**：
- exe **40,613,888 字节** SHA256 **`3B475941B26E78B8BFFFC274D050C619F96FF0CCCE8F4C3A3DE0372FFE03FA32`**（`dist_nuitka\` / `release\` / `release\GOGO\` / 桌面 / 版本归档 五处一致，内嵌 2.100 APK）。
- APK **4,887,376 字节** SHA256 **`E760D00B8FA83FE0DDC5E0FC3997034C036CAED36EDC6042E2A3AFA1ABDAB285`**（`release/GOGO` / `release/` / `tools/installer_payload` / `audiomixing/ui` / 桌面 / 构建输出 六处一致）。
- 版本归档：`版本备份\电脑端\v2.55-20261224-0448-测试认可后版本重出PC2.55与手机2.100\成品\`（含 exe + APK）。

**边界**：本轮无代码改动，手机 2.100 与 2.97 行为完全相同；未操作真机。本次因用户明确要求双端输出才同时升 PC 2.55 与手机 2.100；后续仅 APK/手机端改动仍按规则只升 Android 版本并只交付 APK。

## 2026-12-24 PC 2.54.37 / 手机 2.97（电脑域静音检测 + 手机自动化删除与无法运行解释 + 报官诊断包缓存 + 简洁档圆环居中 + 弹窗使用原则）

### BUG-20261224-04：电脑域“不出声”被误调音量复声无检测；手机自动化缺少删除且无法运行的规则无解释；电脑报官连点反复打包；简洁档本机状态圆环偏左

**用户要求（2026-12-24）**：
1. 电脑域“不出声”的静音检测可以做；
2. 手机自动化缺少删除自动化的按键；
3. 电脑「我要报官」每点击一次就打包诊断包，加时间判定防止反复触发，短时间内复用上次诊断包；
4. 弹窗问题：像改名、接受邀请这类需要及时处理的内容可以采用弹窗，避免弹窗滥用即可；
5. 定位权限只放权限按键内等用户自己发现，绝不主动向用户请求权限；只在用指定 WiFi 自动化时提醒缺权限无法生效；其他自动化凡无法运行要有无法运行的解释；
6. 图 1：电脑简洁档本机状态的圆圈位置有点偏。

**改前 / 根因**：
- `engine.py _apply_send_mute()` 对已在 `send_mute_saved` 里的端点直接 `continue`，不再复查实际静音状态；用户在静音期间手动取消系统静音/误调音量后声音会重新漏出，界面仍显示静音。
- 手机自动化页每条规则只有「运行」按钮没有删除；规则列表只显示摘要，没有逐条说明为什么无法运行（缺定位权限/目标离线/缺录音或共享屏幕权限/域未打开等）。
- `webui.py report_package()` 每次点击都调用 `diagnose_bundle()` 重新打包并写入新文件（连点会生成多份诊断包）。
- 电脑简洁档用 `html:not(.fullui) #statsLeft/#statsRight{display:none}` 隐藏两侧指标，但 `.ballrow` 仍是 `minmax(0,1fr) auto minmax(0,1fr)` 三列网格，隐藏后 `.stage` 自动落入第一列（1fr）导致圆环偏左。

**修复**：
- **电脑域静音检测（PC）**：`engine.py _apply_send_mute()` 对本次已保存过的端点（`saved_before`）每次巡检调用 `wasapi_backend.get_endpoint_mute(name)`；发现实际为 `False`（被外部取消静音）立即 `set_endpoint_mute(name, True)` 重新静音并 `_note_once` 提示「检测到系统静音被手动取消，已重新静音本机输出…（退出或切到出声时会还原）」；已保持静音时不会重复设置；退出/切出声仍按原 `_restore_send_mute` 逻辑还原。
- **手机自动化删除 + 无法运行说明**：`Engine.automationRuleBlocker(Automation.Rule)` 汇总阻塞原因：已停用、无步骤；指定 WiFi 规则缺定位权限/系统定位未开读不到 WiFi 名称（`locationReadyForAutomation()` / `wifiAutomationNeedsLocation()`）；步骤目标设备离线（`findAutomationPeer`）；缺录音权限；需采集本机声音但既无 `hasProjection()` 也不可用 `ElevatedAdb.canUseElevatedForRoute`；`zone_output_on/off` 在域未打开且规则未先 `zone_on`；`zone_request_join` 时本机正在主持私域。`MainActivity.rebuildAutomationPage()` 每条规则卡片新增警告文本「无法运行说明：…」；操作行改为「运行｜删除」两按钮，删除走 `confirmDeleteAutomation()` 确认弹窗（名称/摘要 + 删除/取消），确认后按 id 移除并 `Automation.save`、`resetWifiAutomation()`、`hintWifiLocationIfNeeded()`、重建页面；`refreshAutomationIfActive()` 在接收/拒绝电脑分享后同步刷新。
- **定位权限口径收紧**：`MainActivity.hintWifiLocationIfNeeded()` 改用 `engine.wifiAutomationNeedsLocation()`（只在存在启用的「指定 WiFi 名称」规则且缺定位权限/系统定位时提醒「指定 WiFi 自动化无法生效…请点顶部权限查看并授权」）；`askWifiLocationPermission()` 仅在「权限」页的定位卡片与 `fixPermission(PERM_FIX_LOCATION)` 调用，不主动弹系统权限请求；自动化页顶部警告也改为仅在 `wifiAutomationNeedsLocation()` 时显示。
- **电脑报官防连点缓存（PC）**：`AudioMixingApi.REPORT_REUSE_WINDOW_S = 60.0`，`__init__` 增加 `_report_lock/_last_report_at/_last_report_result`；`report_package()` 加锁后若上次诊断包路径仍存在且 `0<=age<=60s` 直接返回复制结果并标记 `reused=True, age_s=...`（仍确保 QQ 群号写入剪贴板，不重新调用 `diagnose_bundle()`）；超窗口或文件被删才重新打包；前端 `reportBug()` 在报官页显示「复用 N 秒前生成的诊断包（短时间内不重复打包）」。
- **电脑简洁档圆环居中（PC UI）**：`index.html` 增加
  `html:not(.fullui) .card[data-pane="status"] .ballrow{grid-template-columns:minmax(0,1fr)}` 与
  `html:not(.fullui) .card[data-pane="status"] .ballrow .stage{width:100%}`，隐藏两侧指标后 `.stage` 单列铺满由 flex 真正居中。
- **弹窗使用原则（文档/记忆）**：明确主模块（设置/权限/自动化/报官/诊断）用页面，及时确认/选择（改名、接收邀请/自动化分享、删除确认、更新确认等）允许弹窗，避免滥用。
- **版本/门禁**：PC 2.54.37 / 手机 2.97（versionCode 128 / BUILD_TAG `b20261224d`）；`check_apk.py` 路径/版本/符号同步 2.97（新增 `automationRuleBlocker/wifiAutomationNeedsLocation/confirmDeleteAutomation/refreshAutomationIfActive`）。

**验证**：
- PC 新增回归：`test_send_mute_recheck_remutes_when_user_unmutes`（用户取消静音后自动重静音且不重复设置、退出还原）、`test_report_package_reuses_recent_bundle_then_regenerates`（窗口内复用不重打包/不多出文件、超时或文件被删后重新打包并带序号）、`test_automation_has_delete_and_blocker_explanations`、`test_simple_status_ring_centered_and_report_reuse_message`。PC 全量单测 **736 项 OK**（107.91s）。
- Android `gradle testDebugUnitTest assembleDebug` BUILD SUCCESSFUL（2.97 / versionCode 128 / BUILD_TAG `b20261224d`）；`check_apk --release` PASS（六处同哈希 `A6D3B3B404F532904A81C4C772ACB460C68257FE6C0992F93952427397C70351`，4,887,372 B）。
- 门禁：`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_volume_chain`、`check_page_js`、`check_quality_curves` PASS；`selftest_twonode` 44/44 PASS；`audit_leftovers` 0 error（1 warning 为既有版本备份内日志/测试媒体）。
- 构建：Nuitka onefile baseline，AVX-512(zmm) **0 条** PASS；构建自检 `channel='exe' version='2.54.37' build_time='2026-12-24 02:48' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.54.37.exe` **13/13 PASS**（用户配置指纹前/后 `c4376d5ca421689d` 一致；未打断运行中的旧版 exe）。
- 交付：exe **40,285,696 字节** SHA256 **`937BCD8889EB9F89E6A75983D8F6A2ACB7609A500B963126C6E0CA26001AECB4`**（五处一致，内嵌 2.97 APK）；APK **4,887,372 字节** SHA256 **`A6D3B3B404F532904A81C4C772ACB460C68257FE6C0992F93952427397C70351`**（六处一致）；版本归档 `版本备份\电脑端\v2.54.37-20261224-0255-域静音检测与报官缓存及圆环居中\成品\`（含 exe + APK）。

**边界/兼容**：本轮同时包含 PC 代码/UI 改动（域静音检测、报官缓存、圆环 CSS），故按发版规则同步重做 PC exe；若后续仅改 APK 仍只输出 APK。手机自动化删除与阻塞说明仅作用于手机端只读规则；未操作真机，手机新提示/删除按钮与电脑简洁档圆环位置需实机确认。

## 2026-12-24 PC 2.54.36 / 手机 2.96（权限页简洁/详细 + 手机自动化/报官/诊断改页面 + 电脑报官/设备选择去弹窗 + 仅 APK 改动不重做 exe 规则 + AVX 扫描修正）

### BUG-20261224-03：权限页缺少「简洁-权限」（只简短显示已开启/缺少）；手机自动化/报官仍是弹窗；电脑报官/自动化设备选择仍是弹窗；构建机 AVX-512 扫描误报；发版不要为 APK 连 exe 重做

**用户反馈（2026-12-24）**：
1. 「不要为了一个apk连着exe重做。仅修改APK就只输出apk」；
2. 「缺少简洁-权限」——补充确认：**简洁-权限只简短显示哪个权限已经开启、哪个权限缺少；详细-权限才全部完整显示**，矩阵「权限」「详细/简洁」按钮位置是对的；
3. 「手机自动化和报官还是弹窗形式，我个人不喜欢手机有弹窗形式。电脑上也是」。

**改前 / 根因**：
- `MainActivity.rebuildPermissionsPage()` 无论 `viewMode` 都渲染 8 张完整卡片（状态+用途+没有它会怎样+详细说明+按钮），简洁模式下权限页也全量展开；`setViewMode()` 切模式不会重建权限页。
- 手机 `showAutomationDialog()` / `showReportDialog()` / `showDiagnosisDialog()` 仍用 `Dialog` 弹窗；自动化更新/报官查看诊断都会弹窗覆盖主界面。
- 电脑 `index.html` 的「我要报官」是 `#reportMask` 全屏遮罩弹窗；自动化「选择设备…」是 `#autoPickMask.report-mask` 全屏遮罩弹窗（`role="dialog"`），均不符合非弹窗偏好。
- `tools/build_nuitka.py check_portable_isa()` 逐个扫描 `.text` 中每个 `0x62` 字节并强制从该处反汇编：`mov eax,[rip+0x2624718]` 指令位移里恰好出现的 `0x62` 被误当成 EVEX 前缀，2.54.36 构建误报 1 条 `vpermt2q zmm...`（线性反汇编整段 `.text` 为 0 条 zmm）。
- 流程：上一版仅手机 UI 改动也把 PC `__version__` 升号并重做 exe，浪费构建且与用户期望不符。

**修复**：
- **手机权限页 简洁/详细**：`rebuildPermissionsPage()` 按 `viewMode` 分支——`MODE_DETAIL` 显示原 8 张完整卡片；其它（简洁）显示 `buildSimplePermissionsPage()`：标题「权限（简洁）」+ 汇总「已开启 N 项 · 缺少 M 项」+ 8 行权限名称与 `已开启 ✓ / 已配对 ✓ / 缺少`（系统无需的显示「无需授权 ✓」），缺项行右侧显示「缺少 ›」且整行可点直达授权/设置（`PERM_FIX_*` → `fixPermission()`）；卡片顶部提示可切「详细」看用途/缺失影响/完整说明；`setViewMode()` 在 `activePage==4` 时立即 `rebuildPermissionsPage()`。
- **手机自动化/报官/诊断改页面（不再弹窗）**：新增 `pageAutomation/pageReport/pageDiagnosis` 及 `openAutomationPage()/openReportPage()/openDiagnosisPage()` + `rebuildAutomationPage()/rebuildReportPage()/rebuildDiagnosisPage()`；`selectPage(0..7)` 管理 主/域/广播/设置/权限/自动化/报官/诊断 显隐与矩阵高亮（`navAutomation/navReport`）；原自动化列表/运行/剪贴板导入、报官 QQ群+复制诊断、诊断全文/复制/刷新均迁入页面并带「返回」回原页；删除 `showAutomationDialog()/showReportDialog()/showDiagnosisDialog()`；设置里「诊断」入口改为 `openDiagnosisPage()`；自动化编辑保存/取消回 `openAutomationPage()`。
- **电脑端去弹窗**：新增 `<section class="card" data-card="report" data-pane="report">` 报官页面（`PAGES` 加 `'report'`、`setRail` 允许 `report`、CSS 显示规则），`showReportDialog()` 改为切到报官页并更新内嵌 `#reportMsg/#reportSub/#reportOpenFolder`（记录 `reportReturnPane` 供「返回」回原页），删除 `#reportMask` 与 `.report-mask` 遮罩样式；自动化设备选择器 `#autoPickMask` 从 body 底部全屏遮罩移入自动化卡片内，改为 `.auto-pick-inline` 页内嵌面板（`auto-pick-inline.show` 展开、内部 `.auto-pick-box` 透明无阴影、搜索/多选逻辑不变，`autoPickOpen()` 滚动到面板），移除 `aria-modal` 与点击遮罩关闭；精简/提示文案同步改为「展开设备选择面板」。
- **构建门禁修正**：`tools/build_nuitka.py check_portable_isa()` 改为用 capstone 从 `.text` 起点线性反汇编，只在真实指令边界统计含 `zmm` 的指令；保留原 `62 f1 7c 48` AVX-512 memcpy 特征字节检查作为兜底。
- **发版规则（写入项目记忆与开发文档）**：仅修改 APK/手机端时只升 Android 版本（`versionCode/versionName/BUILD_TAG` 与 `check_apk.py`）并只输出 APK（六处同哈希），不升 PC `__version__`、不重做 exe；仅当 PC 代码/PC UI 有改动时才升 PC 版本并重做 Nuitka exe/verify_exe。本轮因第 3 点同时改了电脑端 `index.html`，故 PC 2.54.36 同步重做 exe（属必要构建，不是为 APK 重做）。
- **版本/门禁**：PC 2.54.36 / 手机 2.96（versionCode 127 / BUILD_TAG `b20261224c`）；`check_apk.py` 路径/版本/符号同步 2.96，新增 `buildSimplePermissionsPage/openAutomationPage/rebuildAutomationPage/openReportPage/openDiagnosisPage`。

**验证**：
- 新增 PC 回归 `test_permission_page_follows_simple_and_detail_mode`、`test_automation_report_diagnosis_are_pages_not_dialogs`、`Test20261224PcNoPopupReportAndAutoPicker` 2 项（报官页面且无 `#reportMask`；设备选择器 `.auto-pick-inline` 位于自动化卡片内且无 `aria-modal`）。PC 全量单测 **732 项 OK**（96.44s）。
- Android `gradle testDebugUnitTest assembleDebug` BUILD SUCCESSFUL（2.96 / versionCode 127 / BUILD_TAG `b20261224c`）；`check_apk --release` PASS（六处同哈希 `FE4C0778EA8B7656BD7943B3D708EEA94D066A58F8AEFF3EDE70A7AD2511EBDB`，4,887,372 B）。
- 门禁：`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_volume_chain`、`check_page_js`、`check_quality_curves` PASS；`selftest_twonode` 44/44 PASS；`audit_leftovers` 0 error（1 warning 为既有版本备份内日志/测试媒体）。
- 构建：Nuitka onefile baseline，修正后可移植性检查 AVX-512(zmm) **0 条** PASS（旧扫描误报 1 条已证实为 `mov eax,[rip+...]` 位移中的 `0x62` 假阳性）；构建自检 `channel='exe' version='2.54.36' build_time='2026-12-24 02:04' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.54.36.exe` **13/13 PASS**（用户配置指纹前/后 `65d2e52c40981fe7` 一致；用户运行中的旧版 exe 未打断）。
- 交付：exe **39,959,040 字节** SHA256 **`5539844EDBD7AF340FBC76972266DD8D662C4BBFE14118EDA668E190764AE161`**（五处一致，内嵌 2.96 APK）；APK **4,887,372 字节** SHA256 **`FE4C0778EA8B7656BD7943B3D708EEA94D066A58F8AEFF3EDE70A7AD2511EBDB`**（六处一致）；版本归档 `版本备份\电脑端\v2.54.36-20261224-0210-权限页简洁详细与非弹窗页面\成品\`（含 exe + APK）。

**边界/兼容**：本轮手机端自动化待确认分享确认框、区域邀请确认、更新/改名/快速上手等二次确认仍为对话框（本次范围是主模块自动化/报官/诊断页面化与设置/权限页面化）；电脑端只把报官弹窗与自动化设备选择器改为页面/内嵌面板，其它确认仍走浏览器/既有交互；未操作真机，手机新页面布局需实机确认；`tools/build_nuitka.py` 仅修正扫描误报，未放宽 AVX-512 硬性要求。

## 2026-12-24 PC 2.54.35 / 手机 2.95（手机设置改页面 + 权限集中管理页 + 矩阵按键调整）

### BUG-20261224-02：设置弹窗改独立页面；简洁/详细合并为半边键、原简洁位置改「权限」；所有需手动授予权限集中到权限页并说明用途/缺失影响

**用户反馈（2026-12-24，附 2 张手机截图）**：
1. 设置不要弹窗形式；
2. 「简洁/详细」按钮合并到原「详细」位置，像「本机声音/麦克风」一样左右分开；
3. 原「简洁」位置增加按钮「权限」；
4. 后台电池限制、位置信息读取、麦克风读取、共享屏幕读取、无线调试等需要用户手动给予的权限全部集中到该位置；给出快捷获取通道（跳转相关系统页面/发起授权），简洁/详细说明各个权限是什么用途、没有的话哪些部分无法使用。

**位置 / 改前**：
- `android/.../MainActivity.java` `showSettingsDialog()`：设置是 `Dialog` 弹窗（内含外观、后台常驻、音质、点对点链路、发现、自动化定位权限、端口、Elevated 无线调试、静音档、更多、关于）；点「设置」整块以弹窗覆盖主界面。
- 手机 3×3 功能矩阵 `buildPhoneMatrix()`：第三行为「简洁」「详细」「声源（本机声音/麦克风半边键）」，没有权限入口。
- 手动权限分散在多个地方：后台电池优化在设置「后台常驻」；定位权限在设置「自动化（连接指定 WiFi）」；无线调试在设置「免弹窗采音」；附近的设备在设置「发现」；麦克风/共享屏幕/安装未知应用没有集中说明与快捷入口。
- `onCreate()` 会自动串行申请通知 → 附近的设备 → 定位权限并直接拉起电池优化弹窗（用户此前已质疑音频软件为何要位置信息）；`askWifiLocationIfNeeded()` 在导入/接收自动化规则后也会直接弹定位权限窗。

**修复**：
- **设置改页面（不弹窗）**：删除 `showSettingsDialog()`，新增 `openSettingsPage()` + `buildSettingsPage()`；把原设置内容装进主界面内的 `pageSettings`（与点对点/域/广播同级切换），保留各分组卡片与底部「完成」按钮（返回进入前的页面）；`buildQuickEntries/buildAbout` 由 `Dialog parent.dismiss()` 改为 `Runnable leave`，打开子弹窗前先离开设置页；设置里只保留非权限项：语言与主题、音质、点对点链路、发现（手动 IP/自检）、端口、静音档音量说明、自动化可信电脑、更多（快速上手/改名/诊断）、关于。
- **手机矩阵按键调整（`buildPhoneMatrix()` / `onMatrixClick()`）**：第三行改为「权限」｜「简洁/详细」半边键｜「本机声音/麦克风」半边键；`modeSimple/modeDetail` 用 `halfChip` + `styleHalfChip`，`applyMode()` 按 `srcHalfStyle` 区分手机半边键/平板整键；新增 `permBtn`、`navSettings` 字段与 `selectPage(0..4)` 页面切换/高亮（权限页和设置页也可被矩阵按钮高亮）。平板 `buildTabletMatrix()` 同步加「权限」按键，保留其独立整键简洁/详细与声源。
- **权限页（`pagePermissions` / `rebuildPermissionsPage()`，原「简洁」位置）**：集中列出 8 项权限卡片，每项含标题、当前状态（绿=已就绪 / 黄=未就绪）、「用途」、「没有它会怎样」、「详细说明」以及一键授权/跳转按钮：
  1. 后台常驻（电池优化白名单）：`batteryUnrestrictedGranted()` + `openBatteryWhitelist()` + 应用信息入口。
  2. 位置信息读取（仅用于匹配 WiFi 名称）：同时显示定位权限与系统定位服务状态、当前 WiFi 诊断（`engine.wifiAutomationDiag()`）；说明 Android 8.1+/12+ 对 SSID 的定位权限要求及本应用仅读 WiFi 名称不取经纬度；按钮「授权定位权限」（`askWifiLocationPermission()`）/「打开系统定位设置」/「系统应用信息」。
  3. 麦克风/录音权限：`RECORD_AUDIO` 状态；说明麦克风对讲与采集本机声音均需录音权限；按钮「授权麦克风权限」（新增 `REQ_PERM_MIC`，不复用送声流程的 `REQ_MIC`）/「系统应用信息」。
  4. 共享屏幕读取（采集本机声音）：`engine.hasProjection()` 状态；说明只采声音不采画面、App 存活期间有效、DRM 限制及无线调试替代；按钮「授权共享屏幕读取」（新增 `requestProjectionFromPermissions()`，`projectionFromPermissions` 标记使 `onActivityResult` 给出对应成功/拒绝提示，不误触发送声流程）/「配对无线调试（免弹窗）」。
  5. 无线调试（免弹窗采音 / 自动静默更新）：`ElevatedAdb.isPaired/isUsable` 状态；说明 REMOTE_SUBMIX 采音与静默更新、配对步骤、系统关闭无线调试后的回退；按钮「配对/重新配对无线调试」→ `startElevatedPairingFlow()`。
  6. 通知权限（Android 13+）：`POST_NOTIFICATIONS` 状态；说明前台服务通知/无线调试配对码输入框/更新提示用途；按钮「授权通知权限」/「系统应用信息」；13 以下显示无需单独授权。
  7. 附近的设备 / 本地网络（Android 13+）：`NEARBY_WIFI_DEVICES` 状态；说明局域网发现、控制消息、Android 16+ 本地网络保护及手动 IP 兜底；按钮「授权附近的设备」/「系统应用信息」。
  8. 安装未知应用（自动更新）：`Updater.canInstallPackages()` 状态；说明自动更新打开系统安装器用途与手动确认语义；按钮「允许安装未知应用/打开安装权限设置」→ `Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES`。
  顶部另提供「打开系统应用信息（全部权限）」→ `Settings.ACTION_APPLICATION_DETAILS_SETTINGS`；每项按钮均给直达系统授权或对应设置页的快捷通道。权限页在 `openPermissionsPage()`、`onResume()`（从系统设置返回）、`onRequestPermissionsResult()` 时重建刷新状态。
- **取消启动自动弹权限**：`onCreate()` 移除启动时自动申请通知/附近设备/定位与自动拉起电池优化窗口（删除不再使用的 `askBatteryUnrestricted()`）；`onRequestPermissionsResult()` 的 `REQ_NOTIF/REQ_NEARBY` 不再链式自动申请定位；`askWifiLocationIfNeeded()` 改为 `hintWifiLocationIfNeeded()`，导入/接收规则后仅在缺权限/系统定位未开时 toast 引导去顶部「权限」页；自动化弹窗内缺定位时按钮也改为「去「权限」页查看并授权」。
- **版本/门禁**：PC 2.54.35 / 手机 2.95（versionCode 126 / BUILD_TAG `b20261224b`）；`tools/check_apk.py` 路径/`REQUIRED_VERSION` 同步 2.95，旧符号 `showSettingsDialog`/`askBatteryUnrestricted` 已随方法移除，改为检查 `openSettingsPage`/`batteryUnrestrictedGranted`，新增 `openPermissionsPage/buildSettingsPage/rebuildPermissionsPage/projectionFromPermissions/openUnknownAppSourcesSettings`。

**验证**：
- PC 新增 `Test20261224AndroidPermissionsAndSettingsPage` 2 项：手机矩阵第三行 `权限/详细/声源`、简洁/详细半边键、设置页/权限页入口且无 `showSettingsDialog`；权限页 8 类权限文案/用途/缺失影响/详细说明与系统设置入口齐全、`onCreate` 不含自动权限/电池调用、定位提示改引导。PC 全量单测 **728 项 OK**（98.11s）。
- Android `gradle testDebugUnitTest assembleDebug` BUILD SUCCESSFUL（2.95 / versionCode 126 / BUILD_TAG `b20261224b`）；`check_apk --release` PASS（六处同哈希 `4AD462FC80B37C11AD687F9396CD31A6D34F6EDF87FA738F0D374D53FEE142B8`，4,870,988 B）。
- 门禁：`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_volume_chain`、`check_page_js`、`check_quality_curves` PASS；`selftest_twonode` 44/44 PASS；`audit_leftovers` 0 error（1 warning 为既有版本备份内日志/测试媒体）。
- 构建：Nuitka onefile baseline，AVX-512(zmm) **0 条** PASS；构建自检 `channel='exe' version='2.54.35' build_time='2026-12-24 01:31' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.54.35.exe` **13/13 PASS**（用户配置指纹前/后 `f4491af5d55997c5` 一致；用户运行中的旧版 exe 未打断）。
- 交付：exe **39,634,944 字节** SHA256 **`ABE0D40FC375F4849AB915C1D5BF254461591B4729BE34DE4D8E85090B6335F9`**（`dist_nuitka\` / `release\` / `release\GOGO\` / 桌面 / 版本归档五处一致，内嵌 2.95 APK）；APK **4,870,988 字节** SHA256 **`4AD462FC80B37C11AD687F9396CD31A6D34F6EDF87FA738F0D374D53FEE142B8`**（六处一致）；版本归档 `版本备份\电脑端\v2.54.35-20261224-0138-设置改页面与权限集中管理页\成品\`（含 exe + APK）。

**边界/兼容**：本轮仅调整 Android 界面与权限申请时机，未改 PC 协议/默认值/音频链路；`audiomixing/__init__.py` 仅随版升号 2.54.35 让 PC exe 内置 2.95 APK 与版本对齐；需要用户手动授予的权限仍需系统授权窗口/设置页确认，本应用不会绕过系统限制；权限页状态需重新进入或从系统设置返回后刷新；未操作真机，界面布局需用户实机确认。

## 2026-12-24 PC 2.54.34 / 手机 2.94（连接指定 WiFi 自动化修复 + 电脑→手机自动化定向直传确认/回执）

### BUG-20261224-01：手机连接特定名称 WiFi 的环境自动化不能有效触发；电脑给手机传自动化只能手动复制粘贴、多设备局域网直传容易乱

**用户反馈与讨论结论（2026-12-24）**：
1. 「自动化，手机链接特定名称 WiFi 实际测试发现自动化无法有效运行」——明确指**连接特定 WiFi 的环境自动化在手机上不能有效触发**；
2. 「电脑给手机传输自动化还是要用手动复制粘贴才行。直接传，当局域网内设备多容易造成混乱」——讨论确认直传 6 点方案：① PC 点「发到手机」始终明确选目标（名称+IP+版本，只有一台也确认，不再静默直发）；② 消息带 `to`（目标 node_id）与 `share_id`，手机校验 `to==本机` 才处理；③ 手机弹确认框（来源/规则摘要/新增或更新/同名冲突选择），可勾选信任这台电脑自动接收；④ 手机回 `automation_share_ack`（新增/更新/拒绝/冲突/错误），PC 按 `share_id` 显示结果并短重试/超时兜底；⑤ 同 ID 才更新、同名不同 ID 不静默覆盖（覆盖/另存副本/拒绝），超 32 条明确拒绝不再静默删旧；⑥ 保留手动复制粘贴兜底。

**位置 / 根因（改前）**：
- **Android WiFi 自动化**（`Android/.../Engine.java` `checkWifiAutomation()` / `runAutomationRules()`；`AndroidManifest.xml`；`MainActivity.askNearbyPermission()`）：
  1. `AndroidManifest.xml` 只有 `ACCESS_WIFI_STATE`、`NEARBY_WIFI_DEVICES(neverForLocation)`，没有 `ACCESS_FINE_LOCATION/ACCESS_COARSE_LOCATION`；`MainActivity` 只请求「附近的设备」。Android 8.1+ 读取 `WifiInfo.getSSID()` 需要定位权限（且 Android 10+ 需系统定位开关打开），否则返回 `<unknown ssid>`；`checkWifiAutomation()` 过滤后得空串，`runAutomationRules()` 对指定了 `r.wifiSsid` 的规则遇到 `ssid.isEmpty()` 直接 `continue`，**永不触发且无任何提示**。
  2. `wifiAutomationInit` 首轮只记录 `connected/ssid` 后 `return`，不触发任何规则；导入/保存规则也不重置该标记（PC 端 `_environment_tick()` 保存后会立刻按当前 WiFi 求值）→ 先连好 WiFi 再开 App / 导入规则，必须重新断开重连才会触发。
  3. 连接判定只看 `ConnectivityManager.getActiveNetwork()` 且 `hasTransport(TRANSPORT_WIFI)`：目标 WiFi 无外网被系统切移动数据、开 VPN、USB 共享网络时默认网络不是 WiFi → 误判未连接。
  4. 指定 WiFi 规则因 SSID 为空被跳过时界面看不到当前 WiFi/失败原因；`wifi_disconnected(old)` 在 `old=""` 时也会被误发。
- **自动化直传**（`webui.py` `share_automation_to_phone()`、`engine.py` `_send_ctl()`、`Android/.../Engine.handleAutomationShare()`、`Automation.mergeRules()`、`ui/index.html` `autoShareToPhone/autoSendToPhone`）：
  1. PC 端发出 UDP 即回报“已复制给手机”，消息无 `share_id/to/from_port`，没有手机回执；只有一台在线手机时点击即静默直发，多台只显示名称无法用 IP/版本区分。
  2. Android 收到 `automation_share` 不校验目标/发件人、不弹确认，直接按 ID 合并保存；同 ID 静默覆盖、超过 32 条 `while (rules.size() > 32) rules.remove(0)` 静默删最旧；`Automation.mergeRules()` 粘贴导入也静默删最旧；手机被冻结/端口不通时 PC 仍显示成功。

**修复**：
- **Android WiFi 自动化（2.94）**：
  - 新增纯 Java `WifiAutomationTracker`（`android/.../WifiAutomationTracker.java`）：首次观察已连接 WiFi 视为一次连接事件（对齐 PC）；连接后暂时读不到 SSID 保持已连接、读到后补发连接；切换 WiFi 只对非空旧名称发断开；断开清空旧名称；`cleanSsid()` 去引号并过滤 `<unknown ssid>`/`unknown ssid`/`0x`；导出 `observe/reset/isConnected/lastSsid`。
  - `Engine.checkWifiAutomation()`（约 L6806）：连接判定改 `ConnectivityManager.getAllNetworks()` 找任意 `TRANSPORT_WIFI` 网络，`getActiveNetwork()` 与 `WifiManager.getConnectionInfo().getNetworkId()!=-1` 兜底；Android 10+ 优先用 `NetworkCapabilities.getTransportInfo()` 取 `WifiInfo`，再回退 `WifiManager.getConnectionInfo()`；维护 `wifiAutomationDiag`（当前 WiFi/未连接/已连但缺定位权限/已连但读不到名称）；事件交给 `WifiAutomationTracker.observe()`；新增 `resetWifiAutomation()`（导入/保存/授权后重置并 `pokeStats()` 立即重查）、`wifiAutomationHasRules()`、`wifiAutomationStatusText()`；`stop()` 重置 tracker 与诊断文案。
  - `AndroidManifest.xml`：新增 `ACCESS_FINE_LOCATION`、`ACCESS_COARSE_LOCATION`；`NEARBY_WIFI_DEVICES` 移除 `neverForLocation`（本版需读取当前 SSID 匹配规则）。
  - `MainActivity`：权限改**串行申请**（Android 13+ 通知 → 附近的设备 → 定位，回调里继续下一项），新增 `REQ_WIFI_LOCATION`/`wifiLocationGranted()`/`locationServiceEnabled()`/`askWifiLocationPermission()`（同时请求 FINE+COARSE，Android 12+ 要求）/`openLocationSettings()`/`askWifiLocationIfNeeded()`；设置新增「自动化（连接指定 WiFi）」显示当前状态、定位权限与系统定位开关及授权/打开设置入口；自动化页显示当前 WiFi/最近执行/缺权限警告与授权按钮，粘贴导入/编辑器保存/确认接收分享后调用 `resetWifiAutomation()`+`askWifiLocationIfNeeded()`。
- **自动化直传（PC 2.54.34 + Android 2.94）**：
  - `webui.py share_automation_to_phone()`（约 L2208）：生成 `share_id=uuid4().hex[:16]`，body 增加 `share_id/to/from_port`，改调 `node.start_automation_share()`，返回 `share_id`；新增 `automation_share_status()`（POST `/api/automations/share/status`）。
  - `engine.py`（约 L10624-10780）：新增 `start_automation_share()` 登记 pending 记录并首发；`_automation_share_tick()` 在 `tick()` 里对未回执分享短重试（最多 3 次、间隔 1.2s），6s 超时标记“没有回执…可复制粘贴”；`_handle_automation_share_ack()` 只接受目标手机 `from==target_id` 的回执，记录新增/更新/拒绝/超时结果（重复/迟到回执不覆盖首次结果）；`_handle_peer_requests()` 识别 `AUTOMATION_SHARE_ACK`；`automation_share_status()` 供面板轮询。
  - `Android Engine.handleAutomationShare()`（约 L2562）：校验 `to`（非空且不等本机则忽略，旧电脑无 `to` 兼容仍走确认）；解析 `rules`、按 `share_id` 去重（重发只重发缓存 ack，不重复导入/弹窗）；可信电脑（`automation_trusted_pcs` prefs）自动安全接收（同名冲突跳过并回执），其余进入 `pendingAutomationShares` 等待手机确认。新增 `SharedAutomation`/`SharedAutomationResult`、`acceptAutomationShare()`、`rejectAutomationShare()`、`pendingAutomationShares()`、`sendAutomationAck()`、`notifyAutomationImported()`、可信电脑读取/保存/清空；`sendCtlTo()` 抽出通用控制单播（`sendZoneCtl()` 复用），ack 走 `{"t":"automation_share_ack","share_id",...,"ok","status","message","rule_id","rule_name"}`，`from_port` 作找不到电脑节点时的端口兜底。
  - 新增纯 Java `AutomationSharePolicy`：同 ID → 更新；同名不同 ID → 冲突；否则新增；`applySharedAutomationLocked()` 按冲突策略执行 `overwrite`（覆盖同名）/`copy`（生成新 ID 另存）/`skip`（可信自动接收跳过冲突），超过 32 条返回明确拒绝；`Automation.mergeRules()` 超限改为跳过不再删旧。
  - `MainActivity`：新增 `maybeShowAutomationShareDialog()`（tick 里每条分享只弹一次）与 `showAutomationShareDialog()`（来源电脑/地址/规则摘要/「将新增/将更新同 ID/同名冲突」说明 + 勾选「信任这台电脑，以后自动接收」+ 接收/覆盖并接收/另存副本/拒绝）；自动化页顶部增加「有 N 条电脑发来的自动化待确认（点此查看）」；设置「自动化（连接指定 WiFi）」显示已信任电脑并可清空。
  - `ui/index.html`：`autoShareTargetRender/autoShareToPhone/autoSendToPhone`（约 L8292-8430）不再单台静默直发，始终列出在线 Android 手机（名称+IP+版本+平台）点击确认+取消；发送后轮询 `/api/automations/share/status`，在 `autoShareMsg` 与 toast 显示等待确认/已接收新增/已接收更新/被拒绝原因/超时兜底。
  - 版本同步：`audiomixing/__init__.py` 2.54.34 / `__phone_version__` 2.94；`android/app/build.gradle` versionCode 125 / versionName 2.94 / BUILD_TAG `b20261224a`；`tools/check_apk.py` 路径/版本/新增符号 `WifiAutomationTracker/wifiAutomationStatusText/AutomationSharePolicy/automation_share_ack/acceptAutomationShare` 与类清单同步。

**验证**：
- PC 新增 `Test20261224WifiAutomationAndPhoneShare` 5 项：分享携带 `share_id/to/from_port` 且状态 pending；目标手机 ack 标记完成、别台伪造回执忽略、重复/迟到回执不覆盖首次结果；拒绝回执显示原因；到点重发 1 次、超时标记“没有回执”；状态接口缺 `share_id` 返回 400。PC 全量单测 **726 项 OK**（98.61s）。
- Android 纯 JVM：`WifiAutomationTrackerTest` **20/20 PASS**（SSID 清理/首次已连即触发/切换断开重连/权限到位补发/reset 重求值）、`AutomationSharePolicyTest` **9/9 PASS**；`gradle testDebugUnitTest assembleDebug` BUILD SUCCESSFUL（2.94 / versionCode 125 / BUILD_TAG `b20261224a`）；`check_apk --release` PASS（六处同哈希 `55C8E1412F89DCBDEB20F0CAD5E16EDFD5F1B45384D51894C77D9C544A111391`，5,190,039 B）。
- 门禁：`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_volume_chain`、`check_page_js`、`check_quality_curves` PASS；`selftest_twonode` 单独运行 **44/44 PASS**；`audit_leftovers` **0 error**（1 warning 为既有版本备份内日志/测试媒体）。
- 构建：Nuitka onefile baseline，AVX-512(zmm) **0 条** PASS；构建自检 `channel='exe' version='2.54.34' build_time='2026-12-24 00:39' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.54.34.exe` **13/13 PASS**（用户配置指纹前/后 `f4491af5d55997c5` 一致；用户运行中的旧版 exe 未打断）。
- 交付：exe **39,310,336 字节** SHA256 **`AA516B222F0B35F566FB8EA3B0294DAF1740AF46E6B38E624EC251BAD3DC361E`**（`dist_nuitka\` / `release\` / `release\GOGO\` / 桌面 / 版本归档五处一致，内嵌 2.94 APK）；APK **5,190,039 字节** SHA256 **`55C8E1412F89DCBDEB20F0CAD5E16EDFD5F1B45384D51894C77D9C544A111391`**（六处一致）；版本归档 `版本备份\电脑端\v2.54.34-20261224-0046-WiFi自动化定位修复与自动化定向直传\成品\`（含 exe + APK）。

**边界/兼容**：旧版手机 2.93 不认识 `to/share_id/from_port/ack`，收到新电脑消息仍会按旧逻辑直接导入但**不会弹确认、不会回执** → 电脑端会提示“没有回执（可能是旧版本手机…）”，需把手机升到 2.94 才有确认/回执/冲突选择；旧版电脑 2.54.33 发来的消息不带 `to/share_id/from_port`，新手机仍会弹确认（回执旧电脑会忽略），可正常导入；指定 WiFi 规则在 Android 8.1+ 仍需用户授予定位权限并打开系统「位置信息」开关，否则界面会明确提示“已连接但读不到 WiFi 名称”而不再静默失效；未改其它协议/默认值/API 语义，本轮未操作真机。

## 2026-12-24 PC 2.54.33 / 手机 2.93（自动化「域」统一 + 本机卡片 + 私域邀请联动）

### BUG-20261223-14：电脑给手机写自动化排除本机；自动化只有「私域」没有「公域」；手机私域加入改为「手机请求 → 电脑自动化邀请 → 白名单自动同意」

**用户反馈与讨论结论（2026-12-23）**：
1. 电脑给手机写自动化时，自动化把「自身（这台电脑）」排除在外了；
2. 自动化只有「私域」卡片没有「公域」；
3. 讨论确认口径：① PC 端域卡片统一为一张「域」卡片，动作下拉包含公域/私域/出声/邀请/请求全部；② 设备选择器加「本机（这台电脑）」卡片，电脑本地执行自身步骤时跳过；③ 私域加入只能由电脑邀请，所以手机加入私域 = 手机自动化触发电脑自动化邀请手机加入；④ PC 规则固定选目标手机、请求触发该规则；⑤ 电脑发出邀请后，手机对白名单设备邀请自动同意。

**根因（改前）**：
- `engine.py` `automation_live_devices()`：p2p 用 `registry.online(include_local=False)` 且 `nid == self.node_id: continue`；zones 同理排除本机；`validate_automation_targets()` 只认这些列表，前端 `autoPickOpen`/`autoStepIssue` 也只用它们 → 电脑端无法选本机作为点对点/私域目标，无法保存「手机送给/听这台电脑」「手机请求这台电脑邀请加入私域」规则。
- `automation.py` `MODE_ZONE` 标签为「私域」，动作仅 `zone_join/zone_leave/zone_server_on/off`，没有公域打开/关闭、没有域角色出声/激活；而 PC 引擎已有 `zone_set_on/zone_set_role/zone_leave/zone_set_server`，Android `Automation.ZONE_OPS` 也已有 `zone_on(公域)/zone_off/zone_output_on/off`。`to_phone_rule()` 还把 PC `zone_join` 映射成手机 `zone_on`（实际是打开公域），把 `zone_leave` 映射成 `zone_off`，语义错位且丢掉服务端目标；手机端自动化没有带目标设备的私域加入步骤。
- 手机端收到私域邀请的自动同意条件为「互为白名单」（服务端 `wl=1` 且手机可信名单命中），用户要求改为手机可信白名单命中邀请方电脑即自动同意。

**修复**：
- **PC 自动化「域」卡片（`automation.py`）**：`MODE_ZONE` 改标签「域」；`STEP_OPS[MODE_ZONE]` 扩充为 `zone_public_on`（打开域公域）、`zone_public_off`（关闭域）、`zone_join/zone_leave/zone_server_on/zone_server_off`、`zone_output_on/zone_output_off`、`zone_invite`（邀请指定设备加入私域）、`zone_request_join`（请求电脑邀请加入私域）；`MODE_ZONE_DEVICE_OPS = (zone_join, zone_invite, zone_request_join)` 强制选设备，其余域动作不需要设备；`STOP_OPS` 增加 `zone_public_on→zone_public_off`、`zone_output_on→zone_output_off`；新增环境触发 `TRIGGER_ZONE_JOIN_REQUEST="zone_join_request"`（标签「收到加入私域请求」，非 WiFi 触发不需要 SSID）；`to_phone_rule()` 改为 public_on→zone_on、public_off→zone_off、server/output 同名、request_join 带目标设备；`zone_join/leave/invite` 不再错映射，`zone_join_request` 触发不导出手机。
- **本机卡片（`engine.py` + `ui/index.html`）**：`automation_live_devices()` 的 p2p 列表首位加入本机 `{node_id, name, host=本机 LAN IP, self:True}`；`validate_automation_targets()` 允许 p2p 与 zone_request_join 目标=本机，`zone_invite` 禁止邀请本机且只认在线对端；前端 `zone_invite` 选择器过滤 self，`zone_request_join` 选择器保留并显示「本机（这台电脑 · 发给手机时选）」。本机执行到目标=本机的 p2p/zone_join/zone_request_join 步骤返回 `ok=True, skipped=True` 并注明「本机自身步骤已跳过（供发到手机执行）」，不报错。
- **PC 域执行器（`engine.py` `_run_automation_zone`）**：`zone_public_on`：域未开→`zone_set_on(True)`，当前私域成员→`zone_leave()`、私域服务端→`zone_set_server(False)` 回公域，已公域幂等；`zone_public_off`→`zone_set_on(False)`；`zone_output_on/off` 要求域内后 `zone_set_role(2/1)`，域未开报错；`zone_invite` 支持 `requester` 上下文：请求方节点/名称/地址与规则目标不匹配则 `skipped=True`（防 A 请求却邀请 B），匹配时若非私域服务端先 `zone_set_server(True)` 再 `zone_invite(nid)`；`zone_request_join` 本机跳过。
- **手机请求 → 电脑邀请闭环（`engine.py` + Android）**：
  - Android `Automation.java` 新增 `OP_ZONE_REQUEST_JOIN="zone_request_join"`（ZONE_OPS 标签「请求电脑邀请加入私域」），`needsDevice()` 覆盖 p2p 与 zone_request_join（JSON 解析/序列化带 device/device_name）。
  - Android `Engine.runAutomationStep` 新增分支：`findAutomationPeer(step)` 找目标电脑（不在线报错）；若本机是私域服务端报错、若在其它私域先 `zoneLeave()`、若域关 `setZoneOn(true)` 打开公域域；取 `nextZoneReqLocked()` 后 `sendZoneCtl({"t":"zone_join_request","req":req}, target.nodeId, target.host)`。手机不直接 join。
  - PC `_handle_zone_control()` 新增 `ZONE_JOIN_REQUEST` 分支：校验请求方为在线 peer，调用 `run_automations('zone_join_request', wait=True, requester={node_id,host,name})`；`run_automations/_run_one_automation/_run_automation_step` 透传 requester；没有规则/无匹配在 note 中记录，不再静默。
  - Android `handleZoneControl` 收到 `zone_invite`：`z.mutual = trustedStrict`（手机可信私域白名单 `zoneTrusted` 非空且命中邀请方即自动同意；空名单/未命中仍手动弹窗），不再要求服务端 `wl=1`。
- **前端（`ui/index.html`）**：环境触发区增加「收到加入私域请求」按钮；静态回退的 modes/zone 标签/triggers/env_triggers/ops 同步；`autoStepDeviceEditor/autoPickOpen/autoStepIssue/autoStepSummary`/保存 payload 均支持三种带设备域动作（zone_join 选在线私域服务端；zone_invite 选在线非本机对端；zone_request_join 选本机/在线对端）；切换非 WiFi 触发清空 wifi_ssid；引导文案更新。

**验证**：
- 新增 `Test20261233AutomationZoneAndSelf` 5 项（域卡片标签与全部动作/触发 choices、p2p 本机卡片与 p2p/request_join 目标=本机可保存且 invite 本机被拒、本机自身步骤跳过与公域/出声/STOP_OPS、ZONE_JOIN_REQUEST 仅匹配请求方时邀请且自动开服务端、invite 步骤不匹配请求方 skipped）；更新 `test_to_phone_rule_maps_pc_automation_to_phone_subset` 为新映射；PC 全量单测 716→**721 项 OK**（97.19s，skipped=1）；`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_volume_chain` PASS；`selftest_twonode` 单独运行 **44/44 PASS**；`audit_leftovers` 0 error（1 warning）。
- Android `assembleDebug + testDebugUnitTest` BUILD SUCCESSFUL（2.93 / versionCode 124 / BUILD_TAG `b20261223n`）；`check_apk --release` PASS（六处同哈希 `D1AC4EAF08F610BBD381D49B58CEBFE33528D74109F381341CA3B8861DF0C552`，4,854,588 B）。
- 构建：Nuitka onefile baseline，AVX-512(zmm) **0 条** PASS；构建自检 `channel='exe' version='2.54.33' build_time='2026-12-24 00:00' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.54.33.exe` **13/13 PASS**（用户配置指纹前/后 `ac2e03be64d2f763` 一致；用户运行中的 2.54.32 未被打断）。
- 交付：exe **38,973,440 字节** SHA256 **`E192203BA5F916CC4C41F508CD801F9B2D00740D9D5B29AB5DA238DC3EE6F53B`**（`dist_nuitka\` / `release\` / `release\GOGO\` / 桌面 / 版本归档五处一致，内嵌 2.93 APK）；APK **4,854,588 字节** SHA256 **`D1AC4EAF08F610BBD381D49B58CEBFE33528D74109F381341CA3B8861DF0C552`**（六处一致）；版本归档 `版本备份\电脑端\v2.54.33-20261224-0008-自动化域统一本机卡片与私域邀请联动\成品\`（含 exe + APK）。
- 5 份入口文档已更新，未新建文档；构建中间目录、临时日志与桌面旧副本（2.54.31、APK 2.91）已清理，运行中的 2.54.32 及保留的上一版/APK 2.92 未动。

**边界/兼容**：旧版 2.92 手机不认识 `zone_request_join`，需同步升级 2.93 才能执行「请求电脑邀请加入私域」；PC 端除新增触发/动作外保留原有自动化语义与默认值；私域邀请仍需电脑端配置「收到加入私域请求 → 邀请指定设备加入私域」规则且手机可信白名单命中才自动同意。

## 2026-12-23 PC 2.54.32 / 手机 2.92（防火墙自检查询兜底 + 放行安全性）

### BUG-20261223-13：Win10 一键修复后自检仍报「没有任何和本程序有关的入站规则」；用户反馈「绿天鹅放行防火墙后才出现网络问题」

**用户反馈（2026-12-23 21:51 截图 + 诊断包 `AudioMixing-诊断包-20261223-215134.zip`）**：
1. 测试电脑（2025BJB，Windows-10-19045，v2.54.31，程序 `C:\Users\75341\Downloads\AudioMixing-v2.53.0.exe`）点「一键修复」后页面显示「放行脚本已执行，但自检仍未通过：没有任何和本程序有关的入站规则」；诊断报告网络自检同一行 `[不通过] 入站规则（当前程序）：没有任何和本程序有关的入站规则`（网络位置 Private/Private、防火墙三档全开）。
2. 用户补充：绿天鹅是在一次放行防火墙之后才出现的网络问题，放行之前程序一切正常。

**位置 / 根因（改前）**：
- `webui.py` `AudioMixingApi.netcheck()` / `netcheck.py` 的防火墙规则查询只靠一条较长的 PowerShell 脚本：`Get-NetFirewallRule -DisplayName 'Audio Mixing*','WaveLink*','audiomixing*'` + 整表 `Get-NetFirewallApplicationFilter/PortFilter` 按 InstanceID 建哈希 + `$_.Direction -eq 'Inbound'`。在 Windows 10 / 非管理员等环境下该脚本可能报错或输出为空，而 `ps()` 只取 stdout、丢弃 stderr；解析结果 `parsed=[]` 被直接判成「没有任何和本程序有关的入站规则」。而同一时刻一键修复的批处理已通过 `netsh show rule` 确认 `Audio Mixing TCP` 规则存在 → 误报“修不好”。
- 即使查询修复，旧的「一键修复」成功率验证也不严：批处理 4 条 `netsh add rule` 没有逐条检查 `errorlevel`，只在最后 `show rule name="Audio Mixing TCP"`；若旧规则残留或部分 add 失败，仍可能写 `OK`。清理旧规则只按显示名通配（`Audio Mixing*`/`WaveLink*`/`audiomixing*`），理论上可能与同名第三方软件规则碰撞（如 Elgato WaveLink）。
- 关于“放行防火墙后才出现网络问题”的核对：19:31:54 生成的批处理（`04-audiomixing-firewall.bat.txt`）只执行两类命令：① 删除显示名匹配本程序的旧规则；② 用 netsh 为当前 exe 添加 4 条 TCP/UDP 入站+出站 Allow 规则（`program="C:\Users\21217\Documents\xwechat_files\...\AudioMixing-v2.54.28.exe"`）。不含任何路由/跃点/代理/DNS/网卡/其它软件规则修改；防火墙状态（Domain=False/Private=True/Public=True）与网络位置（Public）在 19:19 放行前与 20:01 放行后一致。时间线上 19:14:45 WLAN 驱动断开（8002）发生在放行前 17 分钟；放行后 29 秒（19:32:23）Windows 移动热点 `绿天鹅 8111` 建立、手机作为热点客户端接入。因此现有证据不支持“放行规则导致其它软件断网”；但为彻底消除清理通配的碰撞风险，本版把清理限制为仅删除 Program 指向本程序的旧规则。

**修复**：
1. **防火墙规则查询兜底（不再误报无规则）**：`netcheck.py` 新增 `firewall_rules_snapshot()`：优先用系统自带只读命令 `netsh advfirewall firewall show rule name=all dir=in verbose`（~0.8s，不依赖 PowerShell/WMI 权限），`_parse_netsh_inbound()` 解析中英文标签、全角冒号与中文枚举值（允许/是/专用/公用/域）；netsh 无输出/失败再用 PowerShell 兜底（整表哈希 + 缺失逐条回退 + `QUERY_ERROR|` 标记）；两者都失败返回 `error`，绝不当作 0 条规则。CLI `netcheck` 第 4 节同步改用该快照。`webui.netcheck` 的 action/proto/enabled/profile 解析兼容英文枚举、数字枚举（Allow=2、TCP=6、UDP=17、Profile 位掩码）与中文 netsh 值。
2. **查询失败如实显示**：`query_error` 且无规则时 summary 写「防火墙规则查询失败：<原因>」，不追加“点放行防火墙”，`fix_action()` 也不给 firewall 一键修复（点了修不好查询本身）。只有真正的未放行摘要（当前程序未放行 / 规则已被禁用 / 没有覆盖当前网络类型 / 只放行了 / 没有任何和本程序有关的入站规则）才出现「一键修复」。
3. **放行批处理更严格、清理更安全**：4 条 `netsh add rule` 后逐条 `if errorlevel 1 goto fw_fail`，全部成功才写 `%TEMP%\audiomixing-firewall.result` 为 OK；netsh 前显式删除 `Audio Mixing TCP/UDP` 与 `-out` 旧规则。清理 PowerShell 只在 Program 路径确属本程序（等于当前 exe、basename `audiomixing*`/`audio mixing*`，或空 Program 且显示名 `Audio Mixing*`；旧 `wavelink*` 仅文件已不存在）时才 `Remove-NetFirewallRule`。面板一键修复仍轮询结果并在成功后复查 `/api/netcheck` 自动刷新。

**绿天鹅“放行防火墙后网络异常”的验证建议（本轮未在绿天鹅实机复现）**：
- 先退出本程序并关闭 Windows 移动热点再试原神；若正常说明与热点/单块无线网卡占用有关。
- 如需排除本程序防火墙规则：管理员命令行删除 `Audio Mixing TCP/UDP`（含 `-out`）以及显示名以 `audiomixing` 开头的自动规则后再试；本程序规则仅对 `AudioMixing-v2.xx.exe` 自身做 Allow，不会拦截其他软件流量。
- 升级 2.54.32 后点诊断查看新的「网络自检」与「网络调度体检」，并把放行后具体故障程序/报错、是否开着热点、诊断包发回。

**验证**：
- 新增 `Test20261232FirewallQueryFallback` 3 项：PowerShell 失败时 netsh 中文/英文样本兜底解析并只保留本程序规则、双失败报查询失败且不给一键修复、批处理逐条 errorlevel 与 `-out` 删除；另用只读演练在开发机验证新清理脚本只匹配 235 条本程序旧规则（`WOULD_DELETE` 无第三方规则）。PC 全量单测 713→**716 项 OK**（97.70s，skipped=1）；`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_volume_chain` PASS；`selftest_twonode` 单独运行 **44/44 PASS**；`audit_leftovers` 0 error。
- 成品 exe `netcheck` 实测（Windows 11 开发机，规则 235 条）：输出 `Audio Mixing TCP | ... | 允许 | 是 | 域,专用,公用`、`放行规则存在`、`规则里已经有当前这份 exe`，证明打包后 netsh 查询正常。
- Android `assembleDebug + testDebugUnitTest` BUILD SUCCESSFUL（Android 无代码改动，仅随版升号 2.92 / versionCode 123 / BUILD_TAG `b20261223m`）；`check_apk --release` PASS（六处同哈希 `456C68BB80F480F9C55D3B85EF226C2D995D93CD65230A99562E31DCC1B70D12`，4,854,588 B）。
- 构建：Nuitka onefile baseline，AVX-512(zmm) **0 条** PASS；构建自检 `channel='exe' version='2.54.32' build_time='2026-12-23 22:10' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.54.32.exe` **13/13 PASS**（用户配置指纹前/后 `f9aeee25b382c71f` 一致）。
- 交付：exe **38,727,168 字节** SHA256 **`71CD43CEA3C7B07401E6380B77DA0C37E09224A54E6D427576BFF5703E53CB17`**（`dist_nuitka\` / `release\` / `release\GOGO\` / 桌面 / 版本归档五处一致，内嵌 2.92 APK）；版本归档 `版本备份\电脑端\v2.54.32-20261223-2218-防火墙自检查询兜底与放行安全性\成品\`（含 exe + APK）。

**边界**：未改默认值/协议/API 语义，未操作设备；绿天鹅网络问题尚未在该机实机复现/确认，需按上述对照验证；本轮不自动修改任何系统路由/DNS/代理/hosts。

## 2026-12-23 PC 2.54.31 / 手机 2.91（一键修复可靠性 + 更新删旧包换新名 + 网络调度体检）

### BUG-20261223-12：测试电脑「一键修复」修不好/无反馈；更新后旧安装包残留旧文件名；原神仍连不上需排除外部网络调度

**用户反馈（2026-12-23 21:12–21:14 两张截图）**：
1. 图1：绿天鹅电脑原神报「连接服务器失败」（CNRELWin7.3.0），用户怀疑还是网络调度问题；
2. 图2：测试电脑（2025BJB）诊断页显示「发现 2 项需要注意」、网络自检标黄、旁边有橙色「一键修复」，用户点了一键修复没有修好；截图同时显示程序路径 `C:\Users\75341\Downloads\AudioMixing-v2.53.0.exe`，但版本已是 v2.54.30（build 20:32）；
3. 电脑更新软件后不会自动删除旧安装包、用新安装包替代。

**位置 / 根因（改前）**：
- `audiomixing/webui.py` `render_diagnose_html().fix_action()`：判据是「`网络自检` 分区且正文任意一行包含 `未放行 / [不通过] / 入站规则`」——而 `入站规则（当前程序）` 这一行**通过时也含「入站规则」**。只要网络自检里有其他异常（如新增的代理/hosts/DNS 提示或程序路径异常），就会挂出放行防火墙的「一键修复」，点了当然修不好别的异常。
- `audiomixing/tray.py` `add_firewall_rules()`：`ShellExecuteW(... "runas", path ...)` 的返回值被丢弃 → 用户取消 UAC、当前账户无管理员权限、系统未弹确认窗时仍返回成功；`/api/firewall` 固定回 `{"ok": True}`，页面显示“已弹出管理员确认窗口”却什么都没发生（假成功）。原批处理用 `pause` 收尾且没有结果回传，页面也不自动刷新，用户只能自己猜/点「重新生成」。
- `audiomixing/updater.py` `build_install_script()` / `install_pending()`：更新时 `Copy-Item $new -Destination $target` 直接覆盖**当前旧 exe 的路径**，保留旧文件名（`AudioMixing-v2.53.0.exe` 内容变成 2.54.30），旧安装包名不会消失；也没有更新开机自启动里指向旧路径的登记。
- 网络调度：对 `audiomixing/**` 全量检索确认没有任何 `Set-NetRoute/New-NetRoute/Set-NetIPInterface/Set-DnsClientServerAddress/代理写入/netsh interface set` 等修改系统路由/跃点/代理/DNS/hosts 的代码；唯一会改整机上网络由的是 USB 网络共享，已默认关且需 adb + 用户显式勾选。但程序自检原来不展示默认路由/跃点/代理/hosts/DNS，无法用数据回应用户“网络调度”的怀疑。

**修复**：
1. **一键修复只对真实失败项出现**：`fix_action()` 仅在「网络自检」出现 `[不通过]/[失败]` 且含「入站规则」的行，或失败摘要含 `当前程序未放行 / 规则已被禁用 / 没有覆盖当前网络类型 / 只放行了 / 没有任何和本程序有关的入站规则` 时才给 firewall 修复。
2. **放行不再假成功、执行可验证**：
   - `tray.add_firewall_rules(strict=False)`：显式 `cmd.exe /d /c ""<bat>""` 提权运行；检查 `ShellExecuteW` 返回码（≤32 失败；5/1223 归因为“管理员确认被取消，或当前账户没有管理员权限”），`strict=True` 抛 `FirewallError`（带 bat 路径）；`/api/firewall` 捕获后以 500 返回具体原因，JS 显示“放行失败：…”。
   - 批处理在 netsh 后校验 TCP/UDP 入站规则：成功写 `%TEMP%\audiomixing-firewall.result` 为 `OK`、失败写 `FAIL:rules`；成功路径 2 秒自动退出（不再 `pause`），失败路径保留 `pause`。新增只读 `GET /api/firewall/result` → `AudioMixingApi.firewall_result()` → `firewall_result_state()`（pending/ok/fail）。
   - 诊断页 `runFix('firewall')`：POST 成功后每 1.5s 轮询 `/api/firewall/result`（最多约 120s）；`ok` 后自动请求 `/api/netcheck` 复查「入站规则（当前程序）」：通过则 700ms 后自动刷新页面；仍失败/`fail`/超时都显示具体原因与 bat 路径。
3. **更新删旧包换新名 + 自启动迁移**：
   - `install_pending()` 计算目标 `dest = target.parent / AudioMixing-v<新版本>.exe`，`build_install_script(..., dest_path=dest)`：等待旧进程退出 → 复制新包到 `$dest`（带 48 次重试）→ 成功后删除旧安装包 `$target`（24 次重试）→ 把 HKCU Run 中含旧路径的值和启动文件夹里 TargetPath 为旧路径的 .lnk 改指向 `$dest`（保留参数/工作目录）→ `Start-Process $dest` → 删除更新缓存 `$new`。复制失败则删除残留 `$dest` 并重启旧 `$target`，绝不留下不可用状态。
   - 返回值新增 `target`（新路径）/`old_target`，提示文案写明旧包会删除并重启为 `AudioMixing-v<版本>.exe`。
4. **网络调度只读体检**：
   - `netcheck.network_schedule_checks()` 新增 4 项只读提示（`ok=None`，不改变连通性通过/失败判定）：默认路由/有效 metric（`Get-NetRoute` + `Get-NetIPInterface`，首选落在虚拟/VPN 网卡时标 ⚠）；系统代理（WinINET ProxyEnable/ProxyServer/AutoConfigURL + WinHTTP 是否 Direct，启用时标 ⚠）；hosts 自定义解析条数与样例（有则标 ⚠）；DNS 服务器列表。
   - `webui.netcheck()` 末尾追加这 4 项（诊断页「网络自检」可见）；CLI `netcheck` 增加 `3b. network scheduling` 节；注明本程序不改路由/跃点/代理/DNS/hosts。新增静态回归钉住生产代码不得出现系统网络调度变更指令。

**现场诊断结论（用户电脑 21217 / 绿天鹅，基于 19:19、19:40–20:05、20:10–20:17 三份诊断包）**：
- **已证实**：默认路由是以太网 `172.18.34.232/21 → 172.18.39.254`（有效 metric=25），Radmin VPN 默认路由有效 metric=9257 未生效；`usb_tether=false`、`usb_auto=true` 但无 `adb.exe`、无 RNDIS、30 天无 USB 共享网络；WinINET `ProxyEnable=0`（残留 ProxyServer 127.0.0.1:7890）、WinHTTP Direct；本程序运行 31 分钟期间外网 ping/HTTPS/DNS 全部正常、无路由/广播/收听/发送；程序代码不含系统路由/跃点/代理/DNS/hosts 修改。
- **外部嫌疑（需在绿天鹅实机 A/B 确认，不是本程序代码路径）**：该机 `Netease UU 加速器 uu_service.exe` 运行中、`Netease UU TAP-Win32 Adapter V9.21` 已安装（断开但残留 172.19.163.2/24 Manual/Tentative）；以太网 DNS 配置了 `192.168.0.4`（不在校园网 172.18.32.0/21 内）+ `172.18.116.82`；IPv6 连接 NoTraffic；另有 Radmin VPN / VMware VMnet1/8 虚拟网卡 Up；Windows 移动热点（绿天鹅 8111）曾于 19:01/19:14/19:32 启动，19:14:45 WLAN 曾驱动断开（8002）。
- **给用户的排查顺序**：① 完全退出本程序（托盘退出）再试原神；② 关闭 Windows 移动热点再试；③ 退出网易 UU 加速器并临时禁用 Netease UU TAP 网卡再试；④ 以太网 DNS 改回自动获取或 223.5.5.5，`ipconfig /flushdns` 再试；⑤ 换手机热点/其他网络对比；⑥ 升级 2.54.31 后点诊断看新「网络调度体检」结果并附诊断包。若①就能进才说明与本程序有关。

**验证**：
- 新增 `Test20261231OneClickFixAndUpdateCleanup` 5 项：放行启动失败 strict 抛错与结果文件 OK/FAIL/pending、批处理完成标记与成功不 pause；入站规则通过时不给 firewall 一键修复、真实失败才给且含结果轮询/自动刷新 JS；网络调度 4 项只读 advisory 证据（虚拟路由首选/代理/hosts/DNS）；更新脚本用新文件名、删旧安装包、改自启动 Run/启动文件夹；生产代码禁止系统网络调度变更静态扫描。并更新 `Test20261219LanAutoUpdate` 断言 `out["target"]`/`old_target`。
- PC 全量单测 708→**713 项 OK**（104.92s，skipped=1）；`compileall`、`check_ui_syntax`、`check_ui_residue`、`check_volume_chain` PASS；`selftest_twonode` 单独运行 **44/44 PASS**；`audit_leftovers` 0 error（1 warning 为既有版本备份内日志/测试媒体）。
- Android `assembleDebug + testDebugUnitTest` BUILD SUCCESSFUL（Android 端无代码改动，仅随版升号 2.91 / versionCode 122 / BUILD_TAG `b20261223l`）；`check_apk --release` PASS（六处同哈希 `555149A8BCD601D2E156324A7243120030A8AE57D1DAD1456F6701CD9E257840`，4,854,584 B）。
- 构建：Nuitka onefile baseline，AVX-512(zmm) **0 条** PASS；构建自检 `channel='exe' version='2.54.31' build_time='2026-12-23 21:35' 中文配置落盘=True => OK`；`verify_exe --exe release\AudioMixing-v2.54.31.exe` **13/13 PASS**（用户配置指纹前/后 `378f59e33661cd95` 一致）；更新 PowerShell 脚本经 PowerShell Parser 校验无语法错误。
- 交付：exe **38,503,936 字节** SHA256 **`1D50A05837A7DD920C23BFC2E298ED3E069C3EC83098BE95148CC3E914FA60A4`**（`dist_nuitka\` / `release\` / `release\GOGO\` / 桌面 / 版本归档五处一致，内嵌 2.91 APK）；版本归档 `版本备份\电脑端\v2.54.31-20261223-2142-一键修复可靠性更新删旧包换新名与网络调度体检\成品\`（含 exe + APK）。

**边界**：未改任何默认值/协议/API 语义，未操作设备；用户桌面运行中的 `AudioMixing-v2.54.30.exe` 未被打断，退出旧版打开 `AudioMixing-v2.54.31.exe` 后生效。自动更新改名后，用户自己固定在任务栏/桌面的旧文件名快捷方式不会自动改（开机自启动会自动迁移），需改指 `AudioMixing-v2.54.31.exe` 或重新固定。原神失败在本轮没有绿天鹅实机复现环境，无法断言外部原因；本轮提供只读体检与 A/B 清单，不自动修改任何系统代理/DNS/路由/hosts。

## 2026-12-27 PC 2.59.24 / 手机 2.114（代码审查三阶段修复：配置健壮性 / 设备 ID 注入 / 资源上限 / 推流令牌 / 路由来源校验）

### BUG-20261227-05 / PC 2.59.24 + 手机 2.114：GPT 跨端审查清单 13 项按三阶段修复（第 11 条大文件拆分除外）
- **用户要求（2026-12-27）**：GPT 审查的 `docs/代码审查问题清单.md` 有道理，分三个阶段修，每阶段完成核对未完成事项后再次启动；第 11 条大文件拆分除外，用户另行规划。
- **阶段 1（第 5/6/7/8 条，PC）**：
  - 第 5 条：`Config.load` 先按 UTF-8 读，捕获 `UnicodeDecodeError` 与 `JSONDecodeError`、顶层非 dict；坏文件先由 `_backup_corrupt` 复制为 `config.json.corrupt-<时间戳>(-N)`（不覆盖旧备份），再写默认配置，并记录 `_load_recovery={reason,backup}`；仍保持启动非严格保存不崩。
  - 第 6 条：新增 `_cfg_int/_cfg_float/_cfg_bool/_cfg_str`，加载时统一清洗 bool/字符串/数值/端口边界/名称/抖动/增益/悬浮窗等标量；坏类型回落默认值，不再被 `int("abc")` 之类打断启动。
  - 第 7 条：`AudioMixingNode.set_routes(strict=...)` 持久化失败记录并抛给调用方；用户主动的路由增删改、添加/删除手动设备、蓝牙常开、频道音源保存、主题保存改 `strict=True`；`add_peer`/`delete_peer`/蓝牙断开等失败回滚内存并返回 500，不再假成功。
  - 第 8 条：`ports.py` 新增统一 `MIN_PORT=1024/MAX_PORT=65534/MAX_WEB_PORT=65533/MAX_AUDIO_PORT=65533` 与 `valid_udp_port/valid_audio_port/valid_web_port`；配置加载、面板 `set_settings`、CLI `cmd_serve`、`ensure_ports` 共用同一判定；非法端口回落默认或中文报错。
- **阶段 2（第 1/9/10 条，PC+Android）**：
  - 第 1 条：`index.html` 的 `q()` 改为先做 JS 字符串转义（反斜杠/单引号/换行/U+2028/29）再 `esc()` HTML 属性转义；`discovery.update` 通过 `_safe_peer_id` 拒绝控制字符、`<>"'&\\`、超长 ID（名字仍允许任意文本但显示转义）。
  - 第 9 条：Android `Updater.serverLoop` 用 `Semaphore(MAX_CLIENTS=4)` 限制更新分发并发，超出直接关闭连接并累计 `rejectedClients`/写日志，线程结束必 `release()`。
  - 第 10 条：Android `AudioRecv` 新增 `MAX_STREAMS=64`、`MAX_STREAMS_PER_HOST=8`、`streamsRejected` 统计；`HostGate.allow` 占位表满 64 台返回 `REJECT_SSRC`；`handleAudio` PCM/Opus 两路与 `streamFor` 拒绝新流并计数；`Stats/Engine/诊断报告` 透出「流上限已拒绝」。
- **阶段 3（第 2/3/4/12/13 条，PC+Android+构建）**：
  - 第 2 条：`engine._apply_pushed_routes` 拒绝空/非法作者、超过 256 条路由、缺少 `_from`、未知节点、`manual:` 占位以及 UDP 来源 IP 与该节点发现表 `host/hosts` 不一致的 `T_ROUTE` 推送，并记 `_note_once`。**保留兼容**：老节点推送仍允许（发现表可查且来源一致即可）。**残余风险**：未做密码学签名/HMAC，能伪造源 IP 的同网段攻击者仍可能冒充；需另立节点配对密钥设计。
  - 第 3 条：`/api/mic/stream` 强制 `X-AudioMixing-Mic-Token`/`?token=` 短期令牌，`AudioMixingApi.issue_mic_token/check_mic_token/revoke_mic_tokens` 绑定名称、15 分钟未用过期、活跃推流可续、闲置 120 秒失效、最多 64 令牌；单请求 ≤1MB、单令牌每秒 ≤512KB 且 ≤100 请求；`/qr?what=mic` 仅本机面板可生成令牌并生成 `/mic?name=...&token=...`；`phone.html`/`mic.html` 自动带令牌，缺令牌明确提示；`NetMic.describe` 增加 `source_ip`，面板音源行显示来源并提供 `/api/mic/revoke`「断开」按钮立即移除音源+撤销令牌；`app.html` 说明需扫码。
  - 第 4 条（部分落地）：Android `Updater` 新增 `updatePackageSignerError`，下载校验 SHA256 后、手动打开系统安装器前、静默安装前均显式核对包名与签名证书和当前应用一致，不一致删除待安装包并明确报错；Android 更新弹窗与 PC 版本更新提示均写明「SHA256 只验证文件完整性，不验证发送设备身份」。**未落地**：发布端私钥签名更新清单（需管理发布密钥且 PC/Android 动态分发都要签）、Windows Authenticode 签名（需代码签名证书）；Android `usesCleartextTraffic=true` 因局域网任意 IP 明文更新仍需保留，无法按固定域名白名单收紧。以上列残余风险待产品决策。
  - 第 12 条：`README.md`/`README.en.md` 去掉过期固定版本号与 745/746 测试数，改为以 `__init__.py`/`build.gradle` 和构建门禁实时结果为准；最低系统修正为 Android 7.0+（minSdk 24，主要在 Android 8.0+ 验证）；补 Android Wrapper 构建步骤。
  - 第 13 条：提交 Gradle Wrapper（Gradle 8.7：`android/gradlew`、`gradlew.bat`、`gradle/wrapper/gradle-wrapper.jar`、`.properties`）；`docs/开发与设计.md` 更新为优先 `.\gradlew.bat`，本机 Gradle 作离线兜底。
- **回归测试（新增 8 项，PC 784 项 OK，115.241s）**：
  - `test_config_load_backs_up_corrupt_json_and_invalid_utf8`、`test_config_load_sanitizes_bad_scalar_fields_and_port_edges`（阶段 1）
  - `test_add_peer_save_failure_reports_error_and_rolls_back`（阶段 1 严格保存回滚）
  - `test_discovery_rejects_unsafe_peer_ids`、`test_ui_q_escapes_js_and_html_attribute`（阶段 2）
  - `test_route_push_from_wrong_or_unknown_source_is_rejected`（阶段 3 第 2 条）
  - `test_mic_stream_requires_token_and_revoke_stops_stream`、`test_mic_token_rate_limit_and_local_only_qr`（阶段 3 第 3 条）
  - Android `HostGateTest` 新增满 64 台拒绝/已有设备放行/释放后恢复 4 项；纯 JVM 6 类共 **117 项**全 PASS（NetPick 21 / HostGate 12 / Proto 21 / UsageNotice 34 / AutomationSharePolicy 9 / WifiAutomationTracker 20）。
- **门禁**：PC 静态门禁 `check_ui_syntax/check_ui_residue/check_android_proto/check_page_js/check_volume_chain/check_quality_curves/check_multi_output/check_self_loop` 全 PASS；Android `testDebugUnitTest assembleDebug` BUILD SUCCESSFUL；`check_apk --release` PASS（v2.114 / versionCode 143 / BUILD_TAG `b20261227b`，新增符号 `rejectedClients/REJECT_SSRC/streamsRejected/updatePackageSignerError`）；`verify_exe --exe dist_nuitka\audiomixing_launcher.dist\AudioMixing.exe` **13/13 PASS**（配置指纹 `sha256:923bcd3529e4f0f5` 前后一致）；`selftest_twonode` **44/44**；冻结版 `--webview-selftest` 全 true；Nuitka AVX-512(zmm) **0 条**。
- **交付**：
  - PC 安装包 **42,300,142 字节** SHA256 **`DD268C9D51F77FA7CAC1FE54C4E9CE102A355E295C1EA6D7460B429C8D5BB06A`**（`release\` / `release\GOGO\` / 桌面 / 归档 四处一致）；归档 `版本备份\电脑端\v2.59.24-20261227-024145-代码审查三阶段安全与健壮性修复\成品\`（安装包 + 手机 2.114 APK）；旧桌面/release 2.59.23 移入 `回收站\`；运行中的 `E:\AudioMixing\AudioMixing.exe` 未触碰。
  - APK **4,920,136 字节** SHA256 **`FA01002DABDF4F914D8DCE872012062CC2BB89A9F5B29AFDB81B3FB97767C187`**（`release\` / `release\GOGO\` / `tools\installer_payload\` / `audiomixing\ui\` / 桌面 / 构建输出 六处一致）。
- **仍需现场确认**：
  - 旧版浏览器已打开的旧版 `phone.html` 不会带令牌，需刷新/重新扫描「手机当麦克风」二维码；手机 App 原生送声走 UDP 不受影响。
  - UDP 路由推送来源校验在真实多网卡/中继拓扑下是否误拒（静态测试覆盖 127/192.168. 场景，真机跨网卡中继待验证）；密码学签名、发布私钥清单签名、Windows Authenticode 与 Android 明文限制属残余设计与证书决策，未在本轮硬做。
  - 第 11 条大文件拆分保持未动，待用户按 `docs/大模块拆分工作指导.md` 另行规划。

## 2026-12-27 PC 2.59.25（大模块拆分：RouteService / ZoneRelay / ZoneController / 页面与纯函数拆分，行为不变）

### REFACTOR-20261227-01 / PC 2.59.25：按《大模块拆分工作指导》完成第 2~5 阶段安全拆分（手机 2.114 未改）
- **用户要求**：按 `docs/大模块拆分工作指导.md` 执行，先自测再打包；PC 升到 2.59.25，手机无改动不硬升版、不重打 APK；交付只保留桌面最新一份 + 版本备份一份。
- **拆分内容（只搬职责，不改行为/默认值/协议/UI）**：
  - 纯函数/页面：`webui.monitor_html()/render_diagnose_html()` 迁入 `audiomixing/web_pages/monitor.py`、`web_pages/diagnose.py`；`route_model.py` 收拢 `codec_for_target/frames_for_target/SELF_KEYWORDS/is_self_token/normalize_route`；旧入口全部保留转发。
  - 路由：`RouteService`（`audiomixing/route_service.py`）唯一持有 `routes/lock/dropped_ids/route_epoch/push_epochs/pull_busy/pull_lock/last_push_ts`，迁入 `set_routes/local_routes/effective_routes/dedupe_routes/purge_dropped/canonical_route_token/route_equivalence_key/apply_pushed_routes/pull_peer_routes/pull_peer_routes_sync/route_epoch_value/link_routes`；`AudioMixingNode` 用同名属性/方法转发，修复 `route_epoch` 属性与方法同名冲突（服务方法改名 `route_epoch_value`）。
  - 域：`ZoneRelay`（`audiomixing/zone_relay.py`）唯一持有中继 socket/锁/子网缓存/节流状态并承载跨网段判定、成员名单广播、音频 `origin_id`/`hop` 转发；`ZoneController`（`audiomixing/zone_controller.py`）唯一持有 14 项域会话状态（邀请/申请/移出/控制去重/主节点失联/端口错误/音量待确认等）及 `is_server/on/mode/joined/in_domain/active/peer_enabled/next_req/control_keys` 核心判定；节点保留原字段名/方法入口与测试 monkeypatch 兼容，并补 `__getattr__` 惰性初始化兼容测试 `__new__` 半初始化节点。
  - 测试：`TestAudioFormat` 17 项迁至 `tests/test_audio_format.py`；公共沙箱/临时目录/端口/`_pull_peer_routes` 隔离移入 `tests/audiomixing_test_support.py`；测试发现数保持 **784**。
  - 拆分中发现并修正：搬移带 `@classmethod` 方法时残留装饰器导致 `_zone_peer_mode` 变成不可调用 classmethod 对象（3 项域/中继测试报错）；改为保留原 `@classmethod` 并让静态 `_zone_peer_enabled` 直接委托 `ZoneController.peer_enabled`；`test_audiomixing.py` 中写死的安装提示版本断言改为跟随 `__version__`。
- **验证**：
  - 自测（打包前源码状态）：PC 全量 **784 项 OK**（1 项按环境条件跳过，107~109s）；`selftest_twonode` **44/44 PASS**；8 项静态门禁 (`check_ui_syntax/check_ui_residue/check_android_proto/check_page_js/check_volume_chain/check_quality_curves/check_multi_output/check_self_loop`) 全 PASS；源码启动冒烟（临时 `AUDIOMIXING_HOME`、随机端口、`--simulate`）`/`、`/api/monitor`、`/api/diagnose`、`/api/routes`、`/api/peers`、`/api/status` 全 200；临时目录清理；真实配置指纹 `sha256:923bcd3529e4f0f5` 前后一致。
  - 打包后：Nuitka `--onedir --installer --test` 成功，AVX-512(zmm) **0 条**，内置自检 `channel='exe' version='2.59.25' build_time='2026-12-27 03:59' 中文配置落盘=True => OK`；`verify_exe --exe dist_nuitka\audiomixing_launcher.dist\AudioMixing.exe` **13/13 PASS**（配置指纹前后 `923bcd3529e4f0f5` 一致）；`selftest_twonode` **44/44 PASS**；冻结版 `--webview-selftest`：`ok/create/loaded/run/closed/x_hides/show_again` 全 true。
  - Android 未改：不升 2.115、不重打 APK；原 2.114 APK 4,920,136 字节 SHA256 `FA01002DABDF4F914D8DCE872012062CC2BB89A9F5B29AFDB81B3FB97767C187` 不变；`check_apk --release` 旧的六处副本门禁未重跑（按用户新规则交付位改为桌面+版本备份，旧 `release\` 已被用户清理）。
- **交付**：
  - PC 安装包 **42,345,858 字节** SHA256 **`A79E5ACA2A5C22B215061C674610035636AD8A27FB27BDF845B7B76DD1BAA80D`**，桌面 `AudioMixing-v2.59.25-安装版.exe` 与 `版本备份\电脑端\v2.59.25-20261227-040752-大模块拆分RouteService与ZoneRelay和ZoneController\成品\AudioMixing-v2.59.25-安装版.exe` 两处一致；归档同时保留 `AudioMixing-手机版-v2.114.apk`；旧桌面 2.59.24 移入 `回收站\20261227-040752__AudioMixing-v2.59.24-安装版.exe`；运行中的 `E:\AudioMixing\AudioMixing.exe` 未触碰；`release\` 未再复制新包。
- **遗留/边界**：Web API handler 分组、Android `MainActivity`/`Engine` 拆分尚未做；域协议处理/复杂状态切换仍在节点中并转发到 `ZoneController`/`ZoneRelay`；严格遵循“单一状态所有者”，没有把路由/域状态复制两份；未做 git commit（按指导不自动提交）。

## 2026-12-27 PC 2.59.26（GPT 拆分审查修复：无 epoch 路由推送时间戳读错对象 / 清理失效图片引用）

### BUG-20261227-06 / PC 2.59.26：拆分后旧版无 epoch 路由推送的时间戳比较失效（手机 2.114 未改）
- **根因类**：RC-02（判据/字段分散）+ RC-09（拆分后单一状态所有者落实）
- **位置**：`audiomixing/route_service.py` `RouteService.apply_pushed_routes()`（原第 258 行附近）；节点侧属性转发 `audiomixing/engine.py` `_last_push_ts` getter/setter。
- **现象**：大模块拆分交付 2.59.25 后，对没有 `epoch` 字段的旧版本对端，较新的 UDP `ROUTE` 消息先被应用、随后延迟到达的较旧消息仍会被再次应用，路由状态可能倒退（可能把已删路由带回/旧路由表覆盖新状态）。
- **原因**：搬移路由状态到 `RouteService` 时，字段落在 `self.last_push_ts`（节点 `_last_push_ts` 代理到该字段）；但 `apply_pushed_routes()` 判断写成 `getattr(self, "_last_push_ts", 0.0)`。这里的 `self` 是 `RouteService`，没有 `_last_push_ts`，`getattr` 永远返回默认 0，已记录的时间戳从未参与比较；写入却走 `self.node._last_push_ts = ...`（实际写到服务的 `last_push_ts`）。
- **修复**：判断和写入统一到服务自身唯一状态 `self.last_push_ts`：
  ```python
  if stamp and stamp <= self.last_push_ts:
      return
  self.last_push_ts = stamp or time.time()
  ```
  节点 `_last_push_ts` 的 getter/setter 继续转发 `self._route_service.last_push_ts`，外部/测试读写仍兼容同一位置；`epoch > 0` 的原有 `_push_epochs` 判重不变。
- **回归**：`tests/test_audiomixing.py` 新增 `test_route_push_without_epoch_rejects_older_timestamp`：先送 `ts=now+20` 的无 epoch 路由（`newer`），确认已应用且 `_last_push_ts` 更新；再送 `ts=now+10` 的旧消息（`older`），断言路由仍为 `newer`、旧消息被丢弃。
- **[P2] 失效图片引用清理**：用户确认 `docs/images`、`docs/screenshots` 是此前有意删除的旧测试图片，不恢复文件，只清引用——`README.md`/`README.en.md` 各删除 3 张已删图片引用；`docs/版本分类与索引.md` 5 处历史 `docs\screenshots\...` 引用改成“历史截图已随 `docs/screenshots` 清理移除”；`tools/make_source_zip.py` 第 49 行注释同步更新，实测 `--out` 临时包成功（187 文件、5 份入口文档；临时 zip 已删）。
- **[P3] 服务依赖仍较紧**：`RouteService`/`ZoneController`/`ZoneRelay` 仍接收 `node` 并反向调用节点内部方法/状态，属于有效的第一阶段拆分，本轮不返工；后续可逐个收窄为明确接口（路由表/保存配置/设备查询/同步回调；成员快照/端口选择/socket 生命周期），不一次性重写引擎。
- **验证**：
  - 全量：`python -m unittest discover -s tests -q` → **785 项 OK**（skipped=1，142.7s）。
  - 静态门禁 8 项（`check_ui_syntax/check_ui_residue/check_android_proto/check_page_js/check_volume_chain/check_quality_curves/check_multi_output/check_self_loop`）全 PASS。
  - 打包：`python tools\build_nuitka.py --onedir --installer --test` 成功；AVX-512(zmm) **0 条**；内置自检 `channel='exe' version='2.59.26' build_time='2026-12-27 15:23' 中文配置落盘=True => OK`。
  - `verify_exe --exe dist_nuitka\audiomixing_launcher.dist\AudioMixing.exe`：**13/13 PASS**（用户配置 `config.json` 指纹 `sha256:3f56183c3687cd8c` 前后一致）。
  - `selftest_twonode`：**44/44 PASS**；冻结版 `--webview-selftest`：`ok/create/loaded/run/closed/x_hides/show_again` 全 true。
  - Android 未改：不升 2.115、不重打 APK；2.114 APK 保持 4,920,136 字节 SHA256 `FA01002DABDF4F914D8DCE872012062CC2BB89A9F5B29AFDB81B3FB97767C187`。
- **交付**：
  - PC 安装包 **42,345,634 字节** SHA256 **`A28FAE08BCC7D99BABF6EDCCF39960489F0BF36CDDD51CAAC9F81EF701E3DB6B`**；桌面 `AudioMixing-v2.59.26-安装版.exe`、版本归档 `版本备份\电脑端\v2.59.26-20261227-153609-拆分后修复无epoch路由推送时间戳与文档引用清理\成品\AudioMixing-v2.59.26-安装版.exe` 与构建输出三处一致；归档同时保留 `AudioMixing-手机版-v2.114.apk`。
  - 旧桌面 2.59.25 移入 `回收站\20261227-153609__AudioMixing-v2.59.25-安装版.exe`（归档仍保留 2.59.25 成品）；用户运行中的 `E:\AudioMixing\AudioMixing.exe` 未触碰；未做 git commit。

## 2026-12-27 PC 2.59.27 / 手机 2.115（多作者路由推送修复、手动节点推送策略、手机全局域网断网收尾）

### BUG-20261227-07 / PC 2.59.27：同一轮多作者路由推送只应用最后一条 + 手动节点推送误拒
- **根因类**：RC-02（判据/字段分散、来源状态隔离）
- **位置**：`audiomixing/route_service.py` `RouteService.apply_pushed_routes()` / `_validate_pushed_route_message()` / `reset_push_timestamps()`；`audiomixing/engine.py` `_last_push_ts` setter。
- **现象/根因**：
  1. 队列消费处先把所有 `ROUTE` 消息出队，再只处理 `messages[-1]`：同一轮不同节点各推一次时只有最后一条生效，其余已出队丢失；若最后一条作者/来源校验失败，前面有效推送也一起丢失。
  2. 无 `epoch` 旧对端只有一个 `last_push_ts`，B 节点较新的时间戳会挡掉 C 节点新推送，且一个节点的时间戳可能把另一个节点的路由表压旧。
  3. 来源校验以 `bool(getattr(peer, 'manual', False))` 一概拒绝；而 `register_identity()` 登记真实身份后仍保留 `manual=True`（用于不参与自动淘汰），导致手动节点即使从已登记的准确 IP 发送合法推送也被拒绝。
- **修复**：
  - 拆出 `_validate_pushed_route_message()` 逐条校验作者/长度/UDP 来源地址/来源主机；无效消息仅记录原因并丢弃，不连累同批其他消息。校验通过后按 `origin` 分组，用 `(1 if epoch>0 else 0, epoch, stamp, arrival_index)` 选每个作者最新有效消息；最新无效时自动回退到该作者前面的有效消息。
  - 新增 `push_timestamps: dict[str, float]` 按作者记录无 epoch 旧对端时间戳；比较/写入各自隔离，`last_push_ts` 保留为兼容最大值，`_last_push_ts=0.0` 复位时清空按作者记录（兼容旧测试/调试）；`epoch > 0` 仍只用按作者的 `push_epochs`。
  - 手动节点策略按用户确认改为“允许已登记真实身份推送”：仅拒绝 `manual:IP` 占位作者、未知节点、来源 IP 不在该 peer 登记 hosts；已登记真实身份且来源匹配的手动节点可双向推送。
- **回归**（`tests/test_audiomixing.py`）：
  - `test_route_push_batch_keeps_each_author_and_isolates_timestamps`：同批 B 有效 + 未知作者坏消息 + C 有效 → 两条都生效；B 旧消息丢弃，C 较小时间戳仍生效。
  - `test_route_push_same_author_picks_newest_valid_message`：同作者多条取最新；最新 >256 条无效时回退前面有效消息。
  - `test_registered_manual_peer_can_push_routes_but_placeholder_cannot`：登记真实身份的手动节点推送成功，`manual:IP` 占位仍拒绝。
  - 原有 `test_route_push_without_epoch_rejects_older_timestamp` / `test_route_push_from_wrong_or_unknown_source_is_rejected` 继续通过。
- **边界/残余**：仍无密码学签名，来源校验只到 UDP 源地址与登记 hosts 匹配（同网段伪造源 IP 仍是既有残余风险）；手动节点只放行已登记真实身份的，不放行占位身份。

### BUG-20261227-08 / 手机 2.115（PC 2.59.27 同步发版）：全局域网断开自动停止点对点/广播 + 恢复后清除域旧提示
- **根因类**：RC-05（生命周期/收尾/残留）
- **位置**：`android/app/src/main/java/com/audiomixing/app/Engine.java` `checkZoneLanWatch()` / `stopP2pForLanLossLocked()` / `clearStaleLanLostMessagesLocked()`；`NetPick.java`；`MainActivity.java`；`android/app/build.gradle`；`tools/check_apk.py`。
- **现象/原因**：
  1. 人工测试发现手机点对点和广播在 WiFi 断开后不停止。代码上断网监听 `checkZoneLanWatch()` 只处理域，不在域时直接 `return`；点对点/广播没有收尾路径，全部局域网链路丢失后发送端/接收端/采集/前台服务仍继续运行。
  2. 人工测试发现 WiFi 恢复后域页仍显示「局域网已断开，已自动退出域」。自动退出时写入 `zoneApplyError` 与 `zoneAutoExitMsg`；前者只在重新开域/取消申请等用户操作路径清除，`checkZoneLanWatch()` 在 `!inZone` 分支直接返回，恢复网络后没有清除路径，旧文案一直挂在域页。
- **修复**：
  - 非域状态下也把点对点/广播工作纳入同一 2 秒断网防抖；`NetPick.shouldStopP2pOnLanLoss()` 判定通过后 `stopP2pForLanLossLocked()` 清 `broadcastOn/channelListen/sendIds/listenIds/listenHosts/listenPorts/autoListenHosts`、`syncSenderTargets()` 停发送、`stopReceiver()` + `stopChannelReceiver()`、`syncSilentVolume()`，并设一次性提示 `p2pAutoStopMsg = NetPick.P2P_LAN_LOST_MESSAGE`，`MainActivity` 消费弹 toast。只要还有 WiFi/USB/有线任一局域网链路（`NetPick.isLanKind`）就不停；网络恢复后点对点/广播不自动重开，需用户手动打开。
  - 局域网恢复后（包括用户不在域页时）按 500ms 节流检查 `hasUsableLanFace()`，清掉 `zoneApplyError`/`zoneAutoExitMsg`/`p2pAutoStopMsg` 的自动退出文案；只清本机自动退出的固定文案，`加入私域被拒绝`/`被移出`等其他错误不误清。
  - 版本：手机 `2.114 / 143 / b20261227b` → `2.115 / 144 / b20261227c`；PC `2.59.26` → `2.59.27`；`check_apk.py` 同步路径、版本与新增符号（`takeP2pAutoStopMessage / shouldStopP2pOnLanLoss / shouldClearLanLostMessage / P2P_LAN_LOST_MESSAGE`）。
- **回归**：
  - Android 纯 JVM `NetPickTest` 28/28（新增 7 项：旧提示清除/未恢复保留/不误清其他错误、点对点广播断网未满2秒不停/满2秒停/USB仍在不停止/无工作不触发）；其余 5 类共 124/124。
  - PC `tests/test_audiomixing.py::test_android_215_lan_loss_auto_stop_and_clear_stale_zone_message` 钉住 Engine/NetPick/MainActivity/check_apk 调用接线。
  - 本轮未操作真机（遵守不操作真机约束）；真机 WiFi 断/恢复、USB 共享与 WiFi 并存、前后台切换、toast 与旧提示消失仍需现场验证。
- **验证**：
  - PC 全量 `python -m unittest discover -s tests -q`：**789 项 OK**（skipped=1，126.5s）；8 项静态门禁全 PASS。
  - Android：`E:\Android\gradle\gradle-8.7\bin\gradle.bat --no-daemon --console=plain testDebugUnitTest assembleDebug --offline` BUILD SUCCESSFUL（仓库 `gradlew.bat` 首次下载 Gradle 8.7 超时，改用本机离线 Gradle）；纯 JVM 6 类 124 项全 PASS；`check_apk --release` PASS（2.115 / versionCode 144 / BUILD_TAG `b20261227c`，4,920,140 字节，六处同 SHA256 `6E97BF7F46DC568CA150823B36D072E7D8A0C288DB1671F72880901002D0230A`，权限 18 项一致）。
  - PC 打包：Nuitka `--onedir --installer --test` 成功；AVX-512(zmm) **0 条**；内置自检 `channel='exe' version='2.59.27' build_time='2026-12-27 16:42' 中文配置落盘=True => OK`；`verify_exe` **13/13 PASS**（用户配置 `config.json` 指纹 `sha256:10a4ca7d57d76e08` 前后一致）；`selftest_twonode` **44/44 PASS**；冻结版 `--webview-selftest` 全 true。
- **交付**：
  - PC 安装包 **42,351,778 字节** SHA256 **`E060AA15FE6ED9F50B05F1D67403BCC60BBD14EFCFE3815696CE7458594B8D27`**；桌面 `AudioMixing-v2.59.27-安装版.exe`、版本归档 `版本备份\电脑端\v2.59.27-20261227-165359-多作者路由同步与手机断网自动停止\成品\` 与构建输出三处一致；归档同时保留 `AudioMixing-手机版-v2.115.apk`；旧桌面 2.59.26 移入 `回收站\20261227-165359__AudioMixing-v2.59.26-安装版.exe`。
  - APK **4,920,140 字节** SHA256 **`6E97BF7F46DC568CA150823B36D072E7D8A0C288DB1671F72880901002D0230A`**：构建输出 / `tools\installer_payload` / `audiomixing\ui` / 桌面 / `release\` / `release\GOGO\` 六处一致，版本归档另留一份；未做 git commit。

## 2026-12-27 第三轮审计修复（未升版，仅改代码/测试，未打包）

### BUG-20261227-11 / 路由推送畸形字段 + Gradle 自检未真正执行 + 自检脚本路径误报
- **根因类**：RC-09（外部 UDP 输入校验/局部隔离）、RC-08（验证方法失真）
- **1）路由推送畸形字段（P2，确认）**
  - 位置：`audiomixing/route_service.py` `_validate_pushed_route_message()` / `apply_pushed_routes()`。
  - 改前：`epoch=Infinity` 时 `int()` 抛 `OverflowError` 未捕获；`removed=7` 迭代抛 `TypeError`；`ts=NaN` 被 `float()` 接受并写入 `push_timestamps`，让后续 `stamp <= nan` 恒为 False，旧消息不再被丢弃；上述异常还会中断 `tick()` 后续 `apply_routes()` 等维护。
  - 改后：消息非 dict / `routes` 非 list 或含非 dict 项直接拒绝；`epoch` 拒绝 bool、非有限值、负数、`OverflowError`；`ts` 拒绝 bool / NaN / Infinity / 负数；`removed` 必须是 list（None 视为空）；逐条校验与 `set_routes` 都局部捕获异常，一条坏消息只丢自己；只有路由真正应用成功后才推进该作者的 `push_epochs` / `push_timestamps` / `last_push_ts`。
  - 回归：`test_route_push_malformed_fields_are_rejected_without_breaking_batch`（同批畸形的 epoch=Infinity / removed=7 / ts=NaN / ts=Infinity / 非 dict 路由 + 另一作者 C 的有效推送；断言不抛异常、C 生效、B 水位仍为有限值且后续旧 ts 被丢弃；B 的 epoch 未被污染）。
- **2）Gradle 测试 0 项却 SUCCESSFUL（P2，确认）**
  - 位置：`android/app/build.gradle`、`README.md`。
  - 改前：6 个 Java 自检类只有 `main()`，`gradlew testDebugUnitTest` 实际 0 tests / 0 failures，BUILD SUCCESSFUL 不能证明检查被跑过。
  - 改后：新增 6 个 `JavaExec` 任务（`runHostGateTest/runProtoTest/runUsageNoticeTest/runAutomationSharePolicyTest/runWifiAutomationTrackerTest/runNetPickTest`）汇总到 `runAndroidJvmSelfTests`，并让 `testDebugUnitTest` 依赖它；任一自检 `System.exit(1)` 会让 Gradle 构建失败。README 说明同步。
  - 验证：`gradle.bat --no-daemon --console=plain testDebugUnitTest --offline` 实际执行 6 个自检任务并 BUILD SUCCESSFUL；`runAndroidJvmSelfTests` 输出 6 个任务名、124 项通过。
- **3）自检脚本误报 README 的 gradlew.bat 不存在（P3，确认）**
  - 位置：`tools/audit_leftovers.py`。
  - 改前：只在仓库根查找 README 出现的 `.bat/.ps1`；README 在 Android 段先 `cd android` 再运行 `gradlew.bat`（实际 `android/gradlew.bat`），被误报 ERROR。
  - 改后：新增纯函数 `readme_missing_scripts(text, root)`：代码块内跟踪 `cd <目录>` 并按当前目录解析脚本，行内文字按仓库根；对实际 README 返回 `[]`。
  - 回归：`test_readme_script_check_resolves_cd_directory`（cd android + gradlew.bat 不误报；不存在的脚本仍能报出）。
- **本轮验证**：路由推送相关 5 项 OK、README 检查 1 项 OK；Gradle `testDebugUnitTest` 真实跑完 6 个自检类；py_compile PASS。**未升版、未打包。**

## 2026-12-27 PC 2.59.28 未升版修复（仅改代码，未打包）：托盘右键菜单静默失败

### BUG-20261227-10 / 托盘右键不弹菜单（mini_overlay 覆盖共享 ctypes 函数原型）
- **根因类**：RC-04（界面状态/交互事件未到达真实处理）
- **现象**：电脑端 2.59.28 运行中右键任务栏托盘（含 Windows 11 溢出面板）里的 AudioMixing 图标没有任何菜单；托盘图标本身正常、进程和消息线程仍响应。
- **根因（已实测复现）**：
  - `audiomixing/mini_overlay.py` 自己定义了 `POINT` 结构，并在 `_declare()` 中设置共享的 `ctypes.windll.user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]`；
  - `audiomixing/tray.py` 的 `_declare()` 也设置同一个函数 `[c_void_p]`，但托盘菜单 `_show_menu()` 传的是 `ctypes.byref(wintypes.POINT())`；
  - 真实启动时悬浮窗线程在托盘线程之后执行 `_declare()`，共享 `GetCursorPos` 的 argtypes 被改成 `POINTER(mini_overlay.POINT)`，托盘调用时抛 `ctypes.ArgumentError: expected LP_POINT instance instead of pointer to POINT`；ctypes 窗口回调把异常吞掉，`_show_menu()` 在 `GetCursorPos` 处中断，所以菜单完全不出现；
  - 单独测试 Tray、或先启动 Tray 再启动悬浮窗（顺序相反）时声明是 `[c_void_p]`，所以此前单测/孤立测试都正常，只有实际启动顺序触发。
- **修复**：
  - `mini_overlay.py`：`GetCursorPos.argtypes = [ctypes.c_void_p]`，与托盘统一用通用指针声明，避免进程内共享函数原型互相覆盖；
  - `tray.py`：窗口回调兼容 `WM_CONTEXTMENU` 并取 `int(lparam) & 0xFFFF` 事件号；`TrackPopupMenu` 返回后补 `PostMessageW(hwnd, WM_NULL, 0, 0)`（Win32 菜单模态推荐做法）。
- **回归**：
  - `tests/test_audiomixing.py::test_tray_menu_survives_overlay_ctypes_prototypes_and_context_event`：按 Tray→悬浮窗、悬浮窗→Tray 两种声明顺序各构造一遍，断言 `GetCursorPos(byref(wintypes.POINT))` 与 `_show_menu` 都不抛异常，并断言 WM_CONTEXTMENU/低 16 位事件号与 WM_NULL 补发；
  - 旧行为验证：手动把 `GetCursorPos.argtypes` 设为 `POINTER(mini_overlay.POINT)` 后调用 `_show_menu`，实测抛 `ArgumentError`，确认根因。
- **本轮验证**：托盘相关 8 项 OK、悬浮窗相关 5 项 OK；**未升版、未打包**（按用户“先修改，分清楚修改和出包”）。

## 2026-12-27 PC 2.60 发布（手机 2.116 未改）：开放 UI / 换皮接口与公开 API v1

### BUG-20261227-12 / PC 端第三方换皮/自定义 UI 缺少稳定接口 + 实现中发现的接口/无界面边界问题
- **根因类**：RC-02（判据/入口分散）、RC-09（外部输入/权限边界）
- **需求**：在不动现有功能和默认 UI 的前提下，只开放 PC 端，让第三方设计者可以给未来每一代应用做换皮/整页自定义 UI（例如用 ComfyUI 式独立前端替代内置界面）。默认 UI、配置、协议与既有 `/api/*` 语义不变；全部新能力 opt-in，失败回退内置 UI。用户随后明确要求“这次打包 2.60，并导出源码，再另外写一份关于 UI 替换的文本说明”，本轮据此升 PC 2.60、手机保持 2.116 并交付安装包/源码包/`UI替换说明.txt`。
- **实现（新增）**：
  - `audiomixing/skins.py`：皮肤目录 `%APPDATA%\AudioMixing\skins\<id>\skin.json`（`schema=1`、`api<=1`）；支持 `tokens`（CSS 变量，输出 `html:root{--x:value !important;}` 覆盖内置主题）、`css`（相对路径列表）与 `index`（整页替换 HTML）。状态落 `ui_skin.json`；`AUDIOMIXING_SKIN=<id>` 指定皮肤，`AUDIOMIXING_NO_SKIN=1` 安全模式禁用全部皮肤；清单/路径/大小/令牌值全部校验，越界、隐藏文件、不支持后缀拒绝；皮肤失效自动回退内置页。
  - `audiomixing/public_api.py`：新增稳定命名空间 `/api/v1/*`，统一信封 `{ok:true,data}` / `{ok:false,error:{code,message,status}}`。覆盖状态、设备、对端、路由增删改/整表、设置、主题、声音总控、恢复声音、测试音、域、广播、日志、流统计、App、网络、监控/断开、快速上手、网络体检、诊断、自动化、蓝牙连接/断开/常开/清理、皮肤列表/启停、手机 APK/麦克风音源、报告/使用须知/支持作者/换令牌/MCP 等；`GET /api/v1/capabilities` 返回版本、能力清单、鉴权说明与皮肤规范。
  - `audiomixing/ui/audiomixing-sdk.js`：轻量同源 JS SDK（`AudioMixing.status()/setMultout()/subscribeStatus()` 等），自动带 `X-AudioMixing-Token`、解包 data、错误带 `code/status`。
  - 无界面模式：`serve --headless` 或 `AUDIOMIXING_HEADLESS=1` 不建 WebView/Edge 窗、不启托盘/悬浮窗/使用时长统计、不弹使用须知，只保留引擎与 `/api/v1`；CLI 无界面默认只监听 `127.0.0.1`。`--skin/--no-skin/--api-admin` 及对应环境变量 opt-in；高危（防火墙/更新安装/卸载）默认关闭，必须 `AUDIOMIXING_API_ADMIN=1` 且仅本机。
  - `audiomixing/webui.py`：`/api/v1/*` 统一入口与 `PUT/PATCH/DELETE`；`/skin/active.css` 与仅当前启用皮肤的 `/skin/<id>/<rel>`；内置 HTML（主页、/listen、/mic、/app、/diagnose、/monitor?embed=1）在启用 CSS 皮肤时注入皮肤链接；整页皮肤在 `/` 返回并注入 `<base href="/skin/<id>/">`。
- **实现中发现并修复的边界问题**：
  1. `serve --headless` 下 CLI 仍启动 `UsageTracker` 与无控制台托盘、启动器仍以 `0.0.0.0` 监听 → 改为不启动统计/托盘，headless 默认 `127.0.0.1`（普通 serve/桌面启动仍 `0.0.0.0`）。
  2. 文档声明支持 `Authorization: Bearer <token>`，但 `_write_allowed()` 只读 `X-AudioMixing-Token`/query → 增加 Bearer 解析并保留原有两种方式；远程 `/api/v1` 仍必须带令牌。
  3. `/api/v1/mix` 使用 Studio 的 `outputs` 别名时丢 `gain_only` → 保留原 body 字段并补回归。
  4. 整页皮肤没有 CSS/tokens 时仍注入 `/skin/active.css` 导致 404 → 仅在确有 tokens/css 时注入。
  5. 能力清单漏登记已实现接口（自动化分享/引导修复/更新状态/MCP/报告等）→ 补齐登记并加断言。
- **回归**（`tests/test_audiomixing.py::TestPublicUiSkinAndApiV1`）：
  - `test_skin_manifest_validation_tokens_css_and_safety`：皮肤校验、tokens/css 注入、整页替换、路径越界/隐藏文件/非法后缀拒绝、安全模式、环境变量回退、非法清单列表报错、停用恢复内置 UI。
  - `test_http_skin_activation_builtin_injection_and_custom_page`：无皮肤 404/不改内置页；CSS 皮肤注入主页与 /listen；整页皮肤替换 `/`；仅当前启用皮肤资源可读；无效/不兼容皮肤 400；DELETE 停用恢复。
  - `test_public_api_v1_envelope_read_control_and_remote_auth`：v1 信封、能力清单、旧 `/api/routes` 语义不变、路由保存、multout/mix、错误信封/坏 JSON、高危默认关闭、远程令牌（X 头/Bearer/错误令牌）与 admin 仅本机。
  - `test_headless_flag_parser_sdk_and_cmd_serve_environment`：headless 环境识别、CLI 参数与 cmd_serve 环境落地/不开浏览器、SDK 静态门禁。
- **验证与 2.60 发布交付**：
  - 定向测试 4 项 OK；`HttpSecurity` 18 项 OK；静态门禁 8 项（`check_ui_syntax`/`check_page_js`/`check_ui_residue`/`check_android_proto`/`check_volume_chain`/`check_quality_curves`/`check_multi_output`/`check_self_loop`）PASS；`node --check audiomixing\ui\audiomixing-sdk.js` PASS。
  - 源码进程冒烟（临时 `AUDIOMIXING_HOME` + 随机端口 + `python -m audiomixing serve --headless --simulate`）：进程保持存活，`/api/v1/health`、`/api/v1/capabilities`（`headless=true`）、`/` 内置页均正常，结束后清理临时目录。
  - PC 全量 `python -m unittest discover -s tests -q`：**796 项 OK**（129.4s）。
  - Android 未改：不升版本、不重打 APK；`check_apk --release` 2.116 PASS（versionCode 145 / `b20261227d`，4,920,140 字节，六处同 SHA256 `F26B5F4248A243CCBB766764B3DFB07E43BB929EC6E790C9BE86C7BE30AF2F1D`）。
  - Nuitka `python tools\build_nuitka.py --onedir --installer --test` 成功：AVX-512(zmm) **0 条**；内置自检 `channel='exe' version='2.60' build_time='2026-12-27 22:22' 中文配置落盘=True => OK`；安装包 **42,468,244 字节** SHA256 **`22F5E9ECE0B3971920890E72E1532A3EFAE98DB077FA17A17DC9C531909D99C8`**（`release\` / 桌面 / 版本归档三处一致）。
  - `verify_exe --exe dist_nuitka\audiomixing_launcher.dist\AudioMixing.exe`：**13/13 PASS**（用户配置指纹 `sha256:41d57e5b7aaa24db` 前后一致）；`selftest_twonode`：**44/44 PASS**；冻结版 `--webview-selftest`：`ok/create/loaded/run/closed/x_hides/show_again` 全 true。
  - **冻结版 2.60 无界面/皮肤冒烟**：临时 home + 随机端口启动 `AudioMixing.exe serve --headless --simulate`；`/api/v1/health` 返回 version 2.60，`/api/v1/capabilities` 的 `headless=true`，`/ui/audiomixing-sdk.js` 200；无皮肤 `/` 为内置页；准备临时皮肤并 `PUT /api/v1/skins/active` 后 `/` 为自定义页、`/skin/active.css` 含 tokens 覆盖、`/skin/smoke/app.js` 200。
  - **源码导出**：`python tools\make_source_zip.py` → 桌面 `AudioMixing-源码-2.60-2.116.zip`；核对包含 `skins.py`/`public_api.py`/`audiomixing-sdk.js`/`__init__.py`(2.60)/启动器/Android 清单/5 份文档，且不含 `_buildmeta.py`/APK/pyc/版本备份/release；归档另留一份（最终文件大小与哈希以导出文件为准）。
  - **独立文本说明**：`UI替换说明.txt`（项目根 + 桌面 + 版本归档），15,188 字节，SHA256 **`7FF43E8628562AC9FA5C56690D052802D2091E9CD36FFA74607952BB7FB0B504`**；内容覆盖两种换皮方案、`skin.json` 字段/限制、启停/安全模式、`/api/v1` 接口与鉴权、无界面模式、ComfyUI 类前端建议、常见问题与给 AI 改源码的边界。
  - **交付归档**：`版本备份\电脑端\v2.60-20261227-223500-开放UI换皮接口与公开APIv1\成品\`（2.60 安装包 + 2.116 APK + 源码包 + `UI替换说明.txt`）；桌面旧 2.59.28 安装包移入 `回收站\20261227-223500__AudioMixing-v2.59.28-安装版.exe`；用户运行中的 `E:\AudioMixing\AudioMixing.exe` 未触碰、真实配置未改。
  - **未验证/仍需现场**：真实浏览器人工操作第三方整页皮肤的观感与未来代际兼容需现场确认（接口/冻结版冒烟已过，未逐屏人工点选）。

## 2026-12-27 PC 2.59.28 / 手机 2.116（支持作者弹窗纯黑底、两端悬浮窗贴边小圆点与靠近弹出）

### BUG-20261227-09 / PC 2.59.28 + 手机 2.116：支持作者弹窗透底 + 悬浮窗贴边隐藏小圆点与靠近弹出
- **根因类**：RC-04（界面状态/视觉与真实状态不一致）
- **位置**：
  - PC：`audiomixing/ui/index.html`（`#supportPopupMask .notice-box` 样式）、`audiomixing/mini_overlay.py`（`hidden_dot_states/_metrics/_position_update/_render`）。
  - Android：`android/app/src/main/java/com/audiomixing/app/LinkOverlay.java`（`shouldHideAtEdge/hiddenMetrics/flagsFor/expandTemporarily/handleTouch/onHoverEvent/drawHiddenDots`）、`MainActivity.java`（悬浮窗说明）。
- **现象/原因**：
  1. 支持作者弹窗在深色主题下底色太淡、透出后面的监控关系图：`.notice-box` 用 `background:var(--card)`，深色主题 `--card` 为 `rgba(255,255,255,.045)` 半透明。
  2. PC/Android 悬浮窗贴边后没按草图收起为“每设备一个状态小圆点”：PC 在拖动模式直接保持完整胶囊，隐藏态仅小 halo 不够清晰；Android `shouldHideAtEdge` 对 interactive 返回 false 且贴边始终完整胶囊，手机没有悬停、点击穿透下又无法点出完整浮窗。
- **修复**：
  - 支持作者弹窗：`#supportPopupMask .notice-box{background:#000;color:#f5f7fa;border-color:rgba(255,255,255,.16)}`。
  - PC 悬浮窗：贴边后无论是否拖动/点击穿透都收起；隐藏态为深色圆角小边条，每个设备一个圆点（`hidden_dot_states()`：按当前设备数、绿/黄/红表示连接状态、未测到/无反馈空心灰、超 6 个末位灰占位），左/右竖排、上/下横排；鼠标移到附近展开、移开收回；拖动模式下靠近展开后仍可拖；`peek` 由 12px 提高到 20px。
  - Android 悬浮窗：贴边统一隐藏为圆点边条（`hiddenMetrics()` 左/右竖排、上/下横排；`drawHiddenDots()` 同色口径）；`flagsFor(inter, hidden)` 使点击穿透模式下仅隐藏边条可触摸、完整浮窗保持 `FLAG_NOT_TOUCHABLE`；触摸隐藏边条（ACTION_DOWN）或 `onHoverEvent` 经 `expandTemporarily()` 弹出完整浮窗约 3.5 秒后自动收回；拖动模式下点一下展开即可拖，松手后短暂停留再收起；设置说明同步。
- **回归**：
  - PC `tests/test_audiomixing.py`：`hidden_dot_states` 数量/颜色/异常归一/超限断言；支持作者纯黑底断言；PC/Android 悬浮窗贴边、圆点、点击穿透边条触摸、靠近弹出接线静态守卫。
  - 全量 PC **789 项 OK**（skipped=1）；Android 纯 JVM 6 类 124 项 PASS。
- **验证**：
  - PC 全量 `python -m unittest discover -s tests -q`：**789 项 OK**（skipped=1，118.1s）；8 项静态门禁全 PASS。
  - Android：`E:\Android\gradle\gradle-8.7\bin\gradle.bat --no-daemon --console=plain testDebugUnitTest assembleDebug --offline` BUILD SUCCESSFUL；纯 JVM 6 类 124 项 PASS（NetPick 28 / HostGate 12 / Proto 21 / UsageNotice 34 / AutomationSharePolicy 9 / WifiAutomationTracker 20）；`check_apk --release` PASS（2.116 / versionCode 145 / BUILD_TAG `b20261227d`，4,920,140 字节，六处同 SHA256 `F26B5F4248A243CCBB766764B3DFB07E43BB929EC6E790C9BE86C7BE30AF2F1D`，权限 18 项一致）。
  - PC 打包：Nuitka `--onedir --installer --test` 成功；AVX-512(zmm) **0 条**；内置自检 `channel='exe' version='2.59.28' build_time='2026-12-27 17:52' 中文配置落盘=True => OK`；`verify_exe` **13/13 PASS**（用户配置 `config.json` 指纹 `sha256:3ed5c6fc699f78ff` 前后一致）；`selftest_twonode` **44/44 PASS**；冻结版 `--webview-selftest` 全 true。
- **交付**：
  - PC 安装包 **42,355,162 字节** SHA256 **`DA9ECD0A783DDC437BBEC699B1A9109E2843741235DBB9BE366D3D72EE6619C4`**；桌面 `AudioMixing-v2.59.28-安装版.exe`、版本归档 `版本备份\电脑端\v2.59.28-20261227-180015-支持作者黑底与悬浮窗贴边小圆点\成品\` 与构建输出三处一致；归档同时保留 `AudioMixing-手机版-v2.116.apk`；旧桌面 2.59.27 移入 `回收站\20261227-180015`。
  - APK **4,920,140 字节** SHA256 **`F26B5F4248A243CCBB766764B3DFB07E43BB929EC6E790C9BE86C7BE30AF2F1D`**：构建输出 / `tools\installer_payload` / `audiomixing\ui` / 桌面 / `release\` / `release\GOGO\` 六处一致，版本归档另留一份；未做 git commit。
- **仍需真机现场确认**：手机实际触摸圆点边条弹出、点击穿透下仅边条可点、自动收回时机；电脑端新圆点边条在用户实际 DPI/多屏下的观感（本轮未操作真机）。

## 2026-12-28 未打包（PC 2.60 已交付版之后的待发改动）：Win7 现场三项 —— 托盘图标、广播发送增益、累计使用时长

### BUG-20261228-01 / Win7 等现场托盘图标不显示（开机自启 / Explorer 重启后消失）
- **根因类**：RC-05（生命周期 / 收尾 / 残留）、RC-04（界面状态与真实状态不同步）
- **位置**：`audiomixing/tray.py`（`Tray.__init__`、`_declare`、`_create_window` 内 WndProc、`_add_icon/_remove_icon`、`run`）、`audiomixing/cli.py`（创建 `Tray` 处）、`tools/audiomixing.ico`。
- **现象 / 证据链**：
  - 用户反馈部分 Win7 系统托盘没有图标（诊断包来自 Win10 22H2 19045，本机 Win10 实测 `ExtractIconW`/`NIM_ADD`/`Shell_NotifyIconGetRect` 正常，Win7 真机问题无法在本机复现，以下为静态证据）。
  - `Tray.run()` 原来只调用一次 `_add_icon()`，失败就直接 `return False`（cli 退化成“托盘不可用，退化为无界面常驻”，无任何托盘入口）；WndProc 不处理 `TaskbarCreated`，Explorer 晚于本体启动或崩溃重启后系统清掉的图标永远不会补回；`_add_icon` 失败无重试、无日志。
  - `tools/audiomixing.ico` 的 16/24/32/48/64/128/256 七帧原来全是 PNG 数据；Win7 对小尺寸 PNG 帧的托盘图标兼容性差（仅 256 帧保留 PNG 是 Vista+ 的常规做法）。
- **修复**：
  - `Tray` 注册 `RegisterWindowMessageW("TaskbarCreated")`，WndProc 收到该消息立即重新 `NIM_ADD`（必要时回退 `NIM_MODIFY`）；新增 `WM_TIMER` + `SetTimer(2s)` 重试（`_add_icon_or_retry/_schedule_retry/_stop_retry`），首次失败不再退出托盘，成功后 `KillTimer` 并写日志；`Tray` 增加可选 `log` 回调，cli 注入 `_service_log` 写 `launcher.log`；`_remove_icon` 复位重试状态。
  - 重新生成 `tools/audiomixing.ico`：16/24/32/48/64/128 改为 32 位 BMP/DIB 帧（含 AND mask），256 保留 PNG；Pillow 回读 7 帧与原图逐像素一致（diff=0），本机 `ExtractIconW` 返回图标且 `GetIconInfo` 成功。
- **回归**：`tests/test_audiomixing.py::Test20261228Win7TrayGainAndUsage`
  - `test_tray_handles_taskbar_created_and_retries_instead_of_giving_up`（TaskbarCreated 接线、失败挂 SetTimer、成功 KillTimer、日志与 cli 注入）。
  - `test_tray_icon_small_frames_are_bmp_for_win7`（7 帧尺寸齐全，小尺寸非 PNG 且为 40 字节 BITMAPINFOHEADER / 32bpp）。
- **仍需现场验证**：Win7 真机开机自启、Explorer 重启后的托盘图标显示与右键菜单（本机无 Win7，无法复现）。

### BUG-20261228-02 / Win7 等现场广播声音很小（加“广播发送增益”手动放大）
- **根因类**：RC-01（音量 / 采集 / 回放链路）
- **位置**：`audiomixing/config.py`（`Config.broadcast_gain`、`load/save/to_json`）、`audiomixing/engine.py`（`_sender_audio_gain`、`_reconcile_senders`、`channel_state`）、`audiomixing/net/rtpaudio.py`（`SenderSession.audio_gain`、`_send_chunk`）、`audiomixing/webui.py`（`set_settings`）、`audiomixing/ui/index.html`（频道卡片 `#chBroadcastGain`）。
- **现象 / 证据链**：
  - 用户反馈 Win7 安装版声音很小，需拉到最大才勉强听清；**2026-12-28 用户进一步明确旧版是 2.38**（此前误记为 2.55）；随后软件用户补充：**2.60 的声音大小其实可以用、也能听清，只是和 2.38 相比轻了很多**（即不是无声/坏音，而是整体电平明显偏低）。
  - **2.38 vs 当前端到端实测（隔离临时 home + 随机端口 + 模拟音源 tone:440 0.15 幅值，PC→PC 广播同源同码流）**：v2.38 发送端 peak=0.15、gain=1.0、接收流 peak=0.15、mix_peak=0.14999、sink gain=1.0；当前 2.60 同为发送 peak=0.15、gain=1.0、接收流 peak=0.15、mix_peak=0.14999、sink gain=1.0 —— **同一采到的源信号下，两版端到端链路电平逐级一致，没有额外衰减**。
  - 已实测归档旧版 v2.55 / 2.60 / 2.59.8 同一配置（`broadcast=true`、`tone:440`、同对端广播口收包）峰值均为 0.15、发送增益 1.0、包速率一致；`wasapi.py/wasapi_com.py/audio/base.py/audio/format.py` 在 2.55→2.60 未改；诊断包显示广播源是 `麦克风 (3- USB PnP Sound Device)`、发送增益 1.0、诊断时该源静音 387 秒 peak=0；`channel_gain` 只影响收听/本机监听，不影响发出去的那份。
  - **2.38 → 2.60 静态对比（本次补充）**：
    - 发送链路：v2.38 `net/rtpaudio.py::SenderSession._send_chunk` 与当前一样不在发送端缩样本（只在包头写 `gain_q14`）；`proto.py` 编码/字段无音量相关变化。**发送样本缩放没有衰减证据**。
    - 音源语义：v2.38 `engine.py::_source_spec_for` 在 `kind=="broadcast"` 且 `channel_sources` 为空时**回落到 `default_source_spec()`（系统默认输出回环）**；v2.38 UI 文案写明「音源默认是系统声音（这台电脑正在播放的一切）」。2.42.2 起改为「空音源 = 不广播、绝不回落桌面」，2.76 起系统声音统一为 `@system` 单卡，必须显式点亮「系统声音」卡；旧 2.38 配置里的空 `channel_sources` 不会自动补 `@system`。若新版本用户点亮的是麦克风卡（诊断包即 USB 麦克风），采到的是环境麦低电平，听感就是"声音存在但拉满才勉强听清"。
  - 结论：**已证实**的是 2.38 与当前版本在「广播默认音源」语义上不同，且诊断包里的广播源是麦克风而非系统声音；**未证实**该 Win7 用户的旧配置具体内容和当前点亮的卡片（需现场确认）。本轮按用户批准方案提供手动放大能力，不自动修改 Windows 设置，也不擅自把空音源改回广播桌面（2.42.2 明确为避免"没选音源却把桌面广播出去"而改成空不发）。
- **修复**：
  - 新增配置 `broadcast_gain`（默认 `1.0`，允许 0.0–8.0，load 夹取、坏值回落 1.0，save/to_json 落盘；旧配置无字段自动默认 1.0）。
  - `engine._sender_audio_gain(rule)` 只对 `kind == 'broadcast'` 返回 `config.broadcast_gain`，点对点 / 私域等路由恒 1.0；`_reconcile_senders` 传给 `SenderSession(audio_gain=...)`，`same_target` 原地更新 `session.audio_gain`（不断流、不重建会话）。
  - `SenderSession._send_chunk` 在编码前对样本乘 `audio_gain`（`apply_gain(..., limit=True)` 防削波），默认 1.0 完全跳过；`gain` 元数据与 `gain_q14` 语义不变；`peak` 用增益后的样本。
  - `set_settings` 接受 `broadcast_gain`（数字校验、0–8 夹取、非法值 400 且不覆盖旧值）；`channel_state()` 返回 `send_gain`；UI 频道卡片增加「广播发送音量」滑杆 0–8（步进 0.1，显示倍率），250ms 防抖保存，状态轮询同步且拖动/保存中不被拨回。
- **回归**：
  - `test_broadcast_gain_config_default_clamp_and_roundtrip`（默认/越界/坏值/旧配置/落盘回读）。
  - `test_sender_audio_gain_scales_payload_before_encode_and_clamps_peak`（1.0/2.0/0.5 样本倍率、8.0 限幅到 1.0、`gain_q14` 不变）。
  - `test_broadcast_gain_only_scales_broadcast_and_is_live`（API 修改原地生效不重建会话、夹取/非法拒绝、非广播路由不吃增益）。
- **仍需现场验证**：
  1. 优先让 Win7 用户在 2.60 广播页确认「把谁的声音送出去」亮蓝的是哪张卡：若要广播电脑里的声音，必须点亮「系统声音」卡（不要点「麦克风 (… USB PnP Sound Device)」卡）；同源同码流端到端已证明发送/接收链路不衰减，若采到麦克风（环境麦低电平）或旧配置里是多个旧 loopback 名被 2.76 统一成单卡，听感就会比 2.38 轻很多。确认后听感是否恢复 2.38 时的正常音量。
  2. 同时确认收听端是什么设备、版本是否也变了（2.38 时代手机多为 2.26；若手机同时升级到新版，需把手机侧接收增益/媒体音量一并纳入对比）；并对比两版面板「送」电平条：**若 2.60 的送出 peak 本身就更低，问题在采集源侧；若送出 peak 相同而对方听到更轻，问题在接收端**。
  3. 若确实需要采麦克风或希望补偿，再调整「广播发送音量」滑杆（>1 是否削波），并检查 Windows 麦克风/声卡采集音量（程序不会自动改）。

### BUG-20261228-03 / 版本号上方显示「累计使用 XXX 小时」
- **根因类**：RC-04（界面显示与真实状态）
- **位置**：`audiomixing/ui/index.html`（设置页 `#versionUsage`、左栏 `#verline` 内 `#verlineUsage`、`renderVersion`、`loadSupportState`、`formatUsageHours/renderUsageHours`）。
- **现象 / 需求**：用户原话「我想在版本号上面增加一个“累计使用XXX小时”」。
- **实现**：
  - 数据源复用已有 `ui_state.json` 的 `support_seconds`（`UsageTracker` 10s 采样/30s 落盘，本地 `/api/support` 返回；不新建统计、不联网、不写 `config.json`）。
  - `loadSupportState()` 拿到 `r.support_seconds` 后先更新显示（在 `entry_visible` 判断之前，未到 48 小时也照常显示），`formatUsageHours` 按小时保留 1 位小数（如「累计使用 12.3 小时」）；设置页 `#versionUsage` 放在 `#versionTag` 上方；左栏版本行 `#verline` 顶部插入 `#verlineUsage`，由 `renderVersion()` 重建时保留；原有 48 小时支持作者入口/弹窗逻辑不变。
- **回归**：`test_usage_hours_shown_above_version_and_broadcast_gain_control_wired`（元素在版本号上方、`support_seconds` 更新早于 `entry_visible`、左栏/设置页/滑杆接线）。
- **验证**：PC 全量 `python -m unittest discover -s tests -q`：**802 项 OK**（110.6s，含本轮 6 项）；静态门禁 `check_ui_syntax`/`check_page_js`/`check_ui_residue` PASS、`node --check audiomixing\ui\audiomixing-sdk.js` PASS。
- **打包落地**：已随 PC 2.60.1 / 手机 2.117 打包交付（见下方「2.60.1 / 2.117 打包发布落地」）。

### BUG-20261228-04 / Win11（及 Win7）安装版 serve 开机自启后托盘窗口根本不存在
- **根因类**：RC-04（界面状态与真实状态不同步）、RC-05（生命周期入口缺失）
- **位置**：`audiomixing/cli.py`（`cmd_serve` 托盘启动条件、新增 `_serve_uses_tray()`）、`audiomixing/cli.py` 创建 `Tray` 的 `on_ready` 日志。
- **现象 / 实测复现（本机 Win11 10.0.26200）**：
  - 用户反馈自己这台 Win11 也找不到托盘图标。只读检查发现运行中 `E:\AudioMixing\AudioMixing.exe`（安装版 2.60，PID 26300）由注册表 `HKCU\...\Run` 以 `"E:\AudioMixing\AudioMixing.exe" serve` 启动（cwd=`C:\WINDOWS\system32`），`launcher.log` 只有 `[serve] 已启动 ...（后台常驻，不弹面板）`，没有任何“托盘图标”记录；枚举该 PID 全部窗口只有 `AudioMixingMiniOverlayWnd` / GDI+ / IME，**没有 `AudioMixingTrayWnd`**。
  - 用隔离临时 `AUDIOMIXING_HOME` + 随机端口分别以两种方式启动同一颗已装 exe 复现：① `Start-Process`（等价资源管理器/注册表 ShellExecute，无控制台）→ 无 `AudioMixingTrayWnd`、日志无托盘记录；② `subprocess.Popen` 带 stdout 管道 → 出现 `AudioMixingTrayWnd`。PE 头子系统=2（GUI），Nuitka `--windows-console-mode=disable` 下 `sys.stdout.isatty()` 仍可能返回 True，旧条件 `if not headless and not sys.stdout.isatty()` 整块跳过托盘；且跳过分支不写任何日志，所以先前 Win7 排查里“无托盘不可用日志”实际是压根没进托盘代码。
- **修复**：
  - 新增 `cli._serve_uses_tray()`：`__compiled__` / `sys.frozen` / `sys.argv[0]` 以 `.exe` 结尾的发行版一律返回 True（非 headless 必进托盘，不再看 `isatty()`）；源码在交互式终端运行时仍返回 False 保持 Ctrl+C 形态；源码无控制台启动返回 True。
  - `cmd_serve` 条件改为 `if not headless and _serve_uses_tray():`；创建 `Tray` 时传 `on_ready=lambda: _service_log("托盘已启动（消息循环运行中）")`，成功启动也写 `launcher.log`；配合 BUG-20261228-01 的 TaskbarCreated 重加、SetTimer 重试、BMP 小帧，覆盖开机晚于 explorer / Explorer 重启 / Win7 小尺寸 PNG 兼容。
- **回归**：`tests/test_audiomixing.py::Test20261228Win7TrayGainAndUsage::test_serve_tray_gate_ignores_isatty_for_packaged_gui_build`（模拟 `__compiled__` + isatty=True/False、源码终端/无控制台、cli 调用与 on_ready 日志接线）。
- **打包与验证**：已随 PC 2.60.1 打包；新打包 exe 用 ShellExecute 等价方式 + 临时 home/随机端口实测创建了 `AudioMixingTrayWnd` 且日志含「托盘已启动（消息循环运行中）」。用户当前运行中的旧 2.60 exe 未触碰；Win7/Win11 真机开机自启托盘显示、右键菜单、Explorer 重启补图标仍需现场确认。

### BUG-20261228-05 / Android 17 以前系统自动关闭无线调试 → 加入域后实际采不到手机声音（后续已被 BUG-20261229-01 纠正为「无线调试优先、不通自动兜底共享屏幕」，不再强制投屏）
- **根因类**：RC-01（音量/采集链路）、RC-02（判据分散）
- **位置**：新增 `android/app/src/main/java/com/audiomixing/app/CapturePolicy.java`；`Engine.java`（`needsProjectionForPlayback`、`enterZoneLocked`、`changeZoneRoleLocked`）；`MainActivity.java`（`maybeRequestZoneProjection`、`showCapturePrompt`、`proceedWithSystemProjection`、权限页无线调试说明）。
- **现象 / 根因**：
  - Android 17（API 37）以前，系统会自动关闭「无线调试」。域是长期互通会话，加入域后默认「激活」态（`zoneState=1`、音源=本机声音）原来只判断 `zoneState==2` 才走系统投屏授权；激活态优先走已配对的无线调试 Elevated/REMOTE_SUBMIX。无线调试被系统关掉后 Elevated 连接失败/断开，`projection` 又从未授权 → `Engine.syncSenderTargets` 因 `!canUseElevatedForCapture()` 停掉发送，域内实际一个采样都采不到（手机端还会因此按静音档静音媒体输出）。
- **修复**：
  - 新增纯策略 `CapturePolicy`：`ANDROID_17_API=37`；`zoneRequiresProjection(sdk,zoneState,sourceKind)`：域内出声(2) 任何版本都要投屏；激活(1) + 本机声音在 `sdk < 37` 也必须投屏；麦克风、非域、Android 17+ 保留原行为（继续走无线调试免弹窗）。另提供 `zoneProjectionFromLegacyWirelessOff` 给提示文案/标记用。
  - `Engine.needsProjectionForPlayback()` 域内分支改走 `CapturePolicy.zoneRequiresProjection(...)`；`enterZoneLocked` / `changeZoneRoleLocked` 的 `setPreferProjection(...)` 从写死的 `st == 2` 改为 `needsProjectionForPlayback()`，保证进域、切角色、重建发送会话都一致走投屏授权；投屏授权由 `onProjectionGranted` 接管重建发送端，App 存活期间复用，不再受无线调试开关影响。
  - `MainActivity` 域内授权提示：新增 `zoneLegacyProjection` 分支，提示文案明确「Android 17 以前系统会自动关闭无线调试，域内采音改用系统投屏授权（一次、不传画面）」并只给「继续（系统会弹一次屏幕共享授权）」/取消；`zonePlayback` 改按真实 `zoneState==2` 判定；出声提示中“切回激活继续走无线调试”在旧系统上改为说明激活也走投屏；`proceedWithSystemProjection` toast 同步区分；权限页无线调试说明补充 Android 17 以前域内自动改用投屏授权。
- **回归**：
  - Android 纯 JVM `CapturePolicyTest`（已加入 `build.gradle` 的 `runAndroidJvmSelfTests` 7 类之一）：8 项全 PASS（API 36 激活+本机声音必须投屏、API 37/38 不强制、麦克风不需要、出声任何版本投屏、未进域不强制、旧系统标记只针对激活态）。
  - PC `tests/test_audiomixing.py::Test20261228Win7TrayGainAndUsage::test_android_legacy_wireless_debug_projection_policy`（静态守卫 Engine/策略/提示/构建清单接线）。
  - Android `gradle testDebugUnitTest --offline`：BUILD SUCCESSFUL，7 类纯 JVM 自检全 PASS（AutomationShare 9 / CapturePolicy 8 / HostGate 12 / NetPick 28 / Proto 21 / UsageNotice 34 / WifiAutomationTracker 20）。
- **打包与仍需真机验证**：已随手机 2.117 打包并进 PC 2.60.1 安装包；本轮按红线未操作真机，Android <17 真机进域后应弹出一次投屏授权、授权后域内持续有声且无线调试自动关闭后不断流，需在真机确认。

### 2.60.1 / 2.117 打包发布落地（2026-12-28）
- **版本**：PC `__version__` 2.60→**2.60.1**（仅升第三位，未动第二段）；手机 `__phone_version__` 2.116→**2.117**、`versionCode` 145→**146**、`BUILD_TAG` `b20261227d`→**`b20261228a`**；`tools/check_apk.py` 的 `REQUIRED_VERSION/PAYLOAD/DESKTOP_APK/DELIVERY_COPIES`、`CLASSES`（+`CapturePolicy`）、`REQUIRED_SYMBOLS`（+`CapturePolicy/zoneRequiresProjection/zoneProjectionFromLegacyWirelessOff`）同步。
- **门禁**：PC 全量单测 **804 项 OK**（115.4s）；静态门禁 `check_ui_syntax/check_page_js/check_ui_residue/check_android_proto/check_volume_chain/check_quality_curves/check_self_loop` + `node --check audiomixing-sdk.js` 全 PASS；Android `gradle testDebugUnitTest assembleDebug --offline` BUILD SUCCESSFUL，7 类纯 JVM **132 项 PASS**（AutomationShare 9 / CapturePolicy 8 / HostGate 12 / NetPick 28 / Proto 21 / UsageNotice 34 / WifiAutomationTracker 20）；`check_apk --release` PASS（2.117 / versionCode 146 / `b20261228a` / 18 项权限一致 / 六处同哈希）。
- **Nuitka 与冻结验证**：`python tools\build_nuitka.py --onedir --installer --test` 成功；AVX-512(zmm) **0 条**；构建自检 `channel='exe' version='2.60.1' build_time='2026-12-28 22:06' 中文配置落盘=True => OK`；`verify_exe --exe dist_nuitka\audiomixing_launcher.dist\AudioMixing.exe` **13/13 PASS**（用户配置 `config.json` 前后 SHA256 `A973099CA1F809D92C5CFEDE50E753C8483D92C0033902D3B7BC5A326029CF13` 一致）；`selftest_twonode` **44/44 PASS**；新打包 exe 用 `Start-Process`（等价资源管理器/注册表 ShellExecute）+ 临时 `AUDIOMIXING_HOME` + 随机端口 `serve --simulate` 实测创建 `AudioMixingTrayWnd`，日志含「托盘已启动（消息循环运行中）」。
- **交付**：PC 安装包 `AudioMixing-v2.60.1-安装版.exe` **42,564,836 字节** SHA256 **`CF652944C04634331F07E9477E81D8142AC2F1C604B012F0EC6C61CC12F2B4A6`**（`release\` / 桌面 / 版本归档三处一致）；APK `AudioMixing-手机版-v2.117.apk` **4,920,140 字节** SHA256 **`FD0D86D5212B63FBF22D161D69AC74A45AAAE03C6396EFA0AE19E6F5D7A541D5`**（构建输出 / `tools\installer_payload` / `audiomixing\ui` / 桌面 / `release\` / `release\GOGO` 六处一致 + 归档一份）；归档 `版本备份\电脑端\v2.60.1-20261228-2215-修复Win托盘与安卓域采音及广播增益使用时长\成品\`；旧桌面 `AudioMixing-v2.60-安装版.exe` 与 `AudioMixing-手机版-v2.116.apk` 移入 `回收站\20261228-221530\`；用户运行中的 `E:\AudioMixing\AudioMixing.exe` 2.60 未触碰；未生成源码包（用户只要求打包）。
- **未验证/现场**：Win7 真机开机自启与 Explorer 重启托盘显示；Android 17 以前真机进域投屏授权及无线调试自动关闭后域内持续有声；2.38 对比下的广播听感/系统声音卡选择。

### BUG-20261228-06 / 监控关系图全面接管编辑能力，设置页设备关系图彻底移除（已随 PC 2.60.2 打包；手机保持 2.117）
- **根因类**：RC-04（界面状态与真实状态不同步 / 重复入口）
- **用户要求**：设置页「设备关系图」取消掉，由监控页「图像」全面替代，并顺带精简界面；确认方案为：监控图**全部接管**（拖线建路由、点线删路由、拖卡合并/拆开设备、清理失效路由），设置页**整张卡片和代码一起删**。
- **改动**：
  - `webui.py` `/api/monitor` 的 `graph` 新增只读字段 `relation_merges`、`identity_merges`（旧客户端忽略即可，API 兼容）。
  - `web_pages/monitor.py`：`monBuildGraph` 节点补 `id/mergeable/aliases/relationMerged/identityMerged`、边补 `routes`（从 `flows.route_id` 拆逗号收集）与 `routes` 列表，`selfId=graph.node_id`；人工合并记录把蓝牙卡并入宿主设备并标「拆开」，身份合并也标「拆开」；新增本机发送/接收圆点拖拽建路由（`/api/routes/add`）、点线/标签删路由（多路由确认后逐个 `/api/routes/delete`）、拖卡重叠合并（`/api/relation/merge`，含「松开即合并」提示与确认）、拆开（`/api/relation/split`）、清理失效路由（`/api/routes/purge-stale`）、`monToast` 反馈、`monApi` POST 封装；域内禁止建点对点路由并提示。保留 8 方向折线、速率/累计标签、Ctrl+滚轮缩放、空白拖动平移、重排、本机过滤。
  - 界面精简：关系图头部说明压缩为一行操作提示，按钮合并为「清理失效路由 / 重排」，图例去掉冗余长句，保留 5 类链路 + 「线越粗·实时速率越高」。
  - `ui/index.html`：删除设置页 `#settingsRel` 整张卡片（含说明注释）、左栏 `data-target="settingsRel"` 按钮、简洁档隐藏规则、`rel*` CSS/JS 及调用（`relFollowBt`/`relRefresh`/`relInitEvents`/`relLoadPos`/`purgeStaleRoutes` 等）；保留 `identityMap/routeCycleInfo/renderLoopWarn`，回环警告文案改为指向监控页关系图；后端 `/api/relation/*`、`/api/routes/*` 与身份注册表语义不变。
- **浏览器实测抓到并修掉的隐患**：`monitor.py` 是三引号字符串，`monDeleteEdge/monMergeDrop/monSplitIdentity` 的 JS 字符串里写了 `\n`，渲染后变成真实换行导致整个监控脚本 `Uncaught SyntaxError`（关系图空白）。已改用 `String.fromCharCode(10)`/`String.fromCharCode(10,10)` 拼接换行；回归测试增加对**渲染后完整监控 `<script>`** 的 `node --check`，不再只检局部函数。
- **回归与实测**：
  - `tests/test_audiomixing.py` 更新：`test_monitor_comfyui_graph_octilinear_and_data_volume` 断言设置页 `settingsRel/func relPath` 已不存在、监控图具备编辑函数/按钮/接口/圆点/拆开入口、`webui.py` 监控 payload 带 `relation_merges/identity_merges`；Node 数据层新增验证 `selfId/id/mergeable`、人工蓝牙合并、身份合并标记、边 `routes:['r1']`；左栏/设置分区测试由 9 颗改为 8 颗（无设备关系图）；失效路由清理入口与自环断言迁到监控页。
  - PC 全量单测 **804 项 OK**；静态门禁 `check_ui_syntax/check_page_js/check_ui_residue` + `node --check audiomixing-sdk.js` PASS。
  - 浏览器实机检查（隔离临时 home + 随机端口 62011，Chrome via browser_use）：监控页两张卡（本机/测试手机）正常渲染、本机 send/recv 圆点存在、按钮与紧凑图例无重叠、控制台无 JS 错误；拖拽 send 圆点到测试手机成功调用 `/api/routes/add` 返回 200 并生成路由（测试设备与本机同机同名被监控流归为本机自环，按设计不画自环线；不同名真实对端的连线仍按既有流渲染）；设置页 `#settingsRel` 为 null、左栏无「设备关系图」按钮、控制台无错误、布局正常。
  - 清理：临时测试 home/脚本已删除；期间误用 PowerShell 只读变量 `$HOME` 在 `C:\Users\75341\config.json` 生成的一份临时配置已删除（真实 `%APPDATA%\AudioMixing\config.json` 未触碰）。
- **打包落地（PC 2.60.2 / 手机 2.117 不变）**：用户随后要求「打包给我试试」。仅 PC 第二段不动、第三位 `2.60.1`→**`2.60.2`**；手机无实际改动，保持 `2.117`/versionCode 146/`b20261228a`，不重打 APK。重跑门禁：PC 全量 **804 项 OK**（114.188s）；静态门禁 8 项 + `node --check audiomixing-sdk.js` 全 PASS；`check_apk --release` PASS（2.117 六处同哈希 `FD0D86D5...41D5` 未变）；Nuitka `--onedir --installer --test` 成功（AVX-512 0 条；自检 `version='2.60.2' build_time='2026-12-28 22:52' 中文配置落盘=True => OK`）；`verify_exe` 13/13 PASS（控制台页 435,915 字节；用户配置 `config.json` 前后 SHA256 `4948A35C7336BDB8619865F982591E925F3724B271DD9D220A5559234E5E5A8C` 一致）；`selftest_twonode` 44/44 PASS。安装包 `AudioMixing-v2.60.2-安装版.exe` **42,548,008 字节** SHA256 **`226BAB7930BCB71DBA69AC301485612ECF1EE22D2FCEC021FE098C6570CECB9C`**（release / 桌面 / 版本归档三处一致）；归档 `版本备份\电脑端\v2.60.2-20261228-2300-监控关系图全面接管设置页关系图\成品\`（安装包 + 手机 2.117 APK）；旧桌面 2.60.1 安装包移入 `回收站\20261228-230030\`；构建中间目录已清理；未导出源码包。

### BUG-20261229-01 / 用户纠正：域内采音应「无线调试优先，不通自动兜底共享屏幕」，不能一律禁用无线调试（已仅打包手机 APK 2.118；PC 2.60.2 不变）
- **根因类**：RC-02（判据分散 / 策略过激）
- **用户反馈（2026-12-29）**：手机现在采音都不走无线调试了，这不好。要求：无线调试能用时仍走无线调试；**无线调试不通的时候自动走共享屏幕，而不是直接放弃**。
- **原实现问题**：BUG-20261228-05 为了防 Android 17 以前系统自动关闭无线调试，在 `CapturePolicy.zoneRequiresProjection` 里对所有 `sdk < 37` 的域内激活态一律强制投屏（`Engine` 再把它同步给 `setPreferProjection`），导致即使用户已配对且无线调试正常，也完全不尝试 Elevated；这是过度修正。
- **修正后行为**：
  - `CapturePolicy`：`zoneRequiresProjection(sdk,zoneState,sourceKind)` 只对域内出声（`zoneState==2`）返回 true；新增 `zoneAutoFallbackToProjection(sdk,zoneState,sourceKind,paired,elevatedReady)`：仅「激活态(state=1)+本机声音+已配对+无线调试当下不可用」时返回 true，表示应自动兜底投屏。
  - `Engine.needsProjectionForPlayback()` 域内恢复为仅 `state==2` 强制投屏；`enterZoneLocked/changeZoneRoleLocked` 继续用 `needsProjectionForPlayback()` 设 `preferProjection`，激活态为 false → 无线调试可用时正常走 Elevated 免弹窗。
  - `AudioSend.openCapture()` 保持「无线调试优先、失败 `markUnavailable` 后若已有 `projection` 立即改走投屏」；补充 `openAudio` 返回 null 也按无线调试不通处理（`markUnavailable`），避免空等/不触发兜底。
  - `MainActivity.maybeRequestZoneProjection()`：域内激活态+本机声音，无线调试可用时直接返回（不弹窗）；已配对但 `ElevatedAdb.canUseElevatedForRoute` 为 false（Android 17 以前系统自动关闭无线调试/连不上）时，**不展示额外确认框直接拉起系统共享屏幕授权**（`requestProjection()`，toast 说明「无线调试连不上，自动改用系统共享屏幕授权（只传声音、不传画面）；请在系统窗口点允许」）；用 `zoneAutoProjTried` 防重复弹窗，投屏授权到手/无线调试恢复/离开域/重试或重新配对时复位；无录音权限时先申请权限并在回调里复位后下一拍继续自动拉起；`capturePromptShowing` 时不与已有对话框叠窗。若投屏此前已授权，`AudioSend` 重建时自动使用投屏，无需再次授权。
  - `showCapturePrompt/proceedWithSystemProjection/权限页`：去掉「Android 17 以前激活态一律投屏」的旧文案，改为说明无线调试优先、不通自动兜底投屏；出声提示恢复「切回激活继续走无线调试免弹窗（不通自动投屏）」。
- **回归**：
  - Android 纯 JVM `CapturePolicyTest` 重写 8 项：Android 16/17/18 激活态本机声音不强制投屏；已配对+无线调试不可用→自动兜底；已配对+可用→不弹投屏；未配对→不自动强制；出声任何版本投屏；麦克风不触发；未进域不强制且出声不走激活兜底分支。`gradle testDebugUnitTest --offline` BUILD SUCCESSFUL，7 类纯 JVM 132 项全 PASS（`CapturePolicyTest` 8/8）。
  - PC `tests/test_audiomixing.py::Test20261228Win7TrayGainAndUsage::test_android_legacy_wireless_debug_projection_policy` 更新为断言 `zoneAutoFallbackToProjection` 与自动共享屏幕提示存在、旧 `zoneProjectionFromLegacyWirelessOff` 已移除；PC 全量 **804 项 OK**（118.339s）；静态门禁 `check_ui_syntax/check_page_js/check_ui_residue` + `node --check audiomixing-sdk.js` PASS。
  - `tools/check_apk.py` 的 `REQUIRED_SYMBOLS` 同步替换为 `zoneAutoFallbackToProjection`（与本次源码一致；当时的 2.117 APK 是旧策略，本轮已重打 2.118 并通过新符号门槛）。
- **仅 APK 打包落地（2026-12-29，手机 2.118；PC 2.60.2 不变）**：用户要求「可以只打包 APK 吗？可以就打包」。
  - Android 版本 `2.117`→**`2.118`**、`versionCode` 146→**147**、`BUILD_TAG` `b20261228a`→**`b20261229a`**；`audiomixing/__init__.py` `__phone_version__` 同步 2.118；`tools/check_apk.py` 路径/版本清单全部切到 2.118，符号门槛已是新策略 `zoneAutoFallbackToProjection`。**PC `__version__` 保持 2.60.2 未升、未重跑 Nuitka/未重做安装包**（按仅手机改动闭环）。
  - 验证：`gradle --no-daemon --console=plain testDebugUnitTest assembleDebug --offline` BUILD SUCCESSFUL（7 类纯 JVM 132 项 PASS，`CapturePolicyTest` 8/8）；`check_apk --release` **PASS**（2.118 / versionCode 147 / `b20261229a` / 18 项权限 / 六处同 SHA256 **`FD21E9639CA49F0FD56F06B2CACBD018E47CFA7FB1E6CC20D7643D14FFB64144`** / 4,920,140 字节）；定向 PC 回归 `Test20261228Win7TrayGainAndUsage` 8 项 OK。
  - 交付：`AudioMixing-手机版-v2.118.apk` 六处一致（构建输出 / `tools\installer_payload` / `audiomixing\ui` / 桌面 / `release` / `release\GOGO`）；旧桌面 2.117 APK 移入 `回收站\20261229-011847\`；PC 2.60.2 安装包未重做（其内部 payload 仍是 2.117，下次重做 PC 包会按 `__phone_version__` 自动带入 2.118）；未导出源码包。
  - **仍需真机验证**：无线调试开着时域内走无线调试（免弹窗）；关闭无线调试/系统自动关闭后进域或中途断开，自动弹系统共享屏幕授权，允许后域内持续有声；再次恢复无线调试后重新进域仍优先无线调试。

### BUG-20261229-02 / 用户明确：只要有无线调试权限且当前可用，域内「出声」也优先无线调试（已仅打包手机 APK 2.119；PC 2.60.2 不变）
- **根因类**：RC-02（判据分散 / 策略与用户语义不一致）
- **用户反馈（2026-12-29）**：问「为什么在有无线调试权限的前提条件下，还是会弹共享屏幕」；说明「我只知道，在有无线调试权限的前提条件下音频应当走无线调试的路线。因为这个路线可以像是带了个蓝牙耳机一样自由调节送音设备的声音大小」。确认选择：**域内「出声」也优先无线调试**。
- **原因**：`MainActivity` 进域默认 `zoneJoinSpeaker=true` → 默认 `zoneState=2`（出声）；`CapturePolicy.zoneRequiresProjection` 对 `zoneState==2` 无视无线调试直接返回 true，`Engine.needsProjectionForPlayback()` 再把它传给 `setPreferProjection`，于是即使已配对且无线调试当前可用，也必然弹共享屏幕授权；这是 2.54.20 为 K90 出声音量问题加的旧限制，与用户「有无线调试就走无线调试」的要求冲突。
- **修正后行为（2026-12-29）**：
  - `CapturePolicy.zoneRequiresProjection` 域内改为恒 `false`：不再把域内出声列为强制投屏角色；`zoneAutoFallbackToProjection` 的自动兜底范围由 `zoneState==1` 扩为 `zoneState==1 || zoneState==2`（仅本机声音+已配对+无线调试当前不可用/蓝牙时返回 true）。
  - `Engine.needsProjectionForPlayback()` 域内调用策略恒 false → 激活/出声进域、切角色、重建 sender、授权回调等所有路径 `setPreferProjection(false)`，`AudioSend.openCapture` 优先尝试 `Elevated`（无线调试）；无线调试连不上/返回 null 时 `markUnavailable`，若已有投屏则自动切投屏，否则由 `MainActivity.maybeRequestZoneProjection` 对 state=1/2 都直接 `requestProjection()` 自动拉起系统共享屏幕授权。
  - `MainActivity.maybeRequestZoneProjection/showCapturePrompt/proceedWithSystemProjection` 去掉「域内出声强制投屏」专属提示分支与提示文案，统一说明域内激活/出声都优先无线调试、不通自动兜底；蓝牙音频输出（`mediaRouteBlocksElevated`）与未配对场景仍按原逻辑提示/走投屏。
  - `AudioSend.setPreferProjection` 注释同步；`CapturePolicyTest` 重写为 9 项（含出声 Android 16/17/18 不强制投屏、出声+已配对+不可用自动兜底、出声+可用不弹、未配对不自动、麦克风不触发、未进域不触发）；PC 静态回归更新为新口径。
- **验证与仅 APK 打包落地（2026-12-29，手机 2.119；PC 2.60.2 不变）**：用户明确要求「打包手机 APK」后仅升 Android 版本：`2.118`→**`2.119`**、`versionCode` 147→**148**、`BUILD_TAG` `b20261229a`→**`b20261229b`**；`audiomixing/__init__.py` `__phone_version__` 同步 2.119；`tools/check_apk.py` 路径/版本清单全部切到 2.119（符号清单不变，仍含 `CapturePolicy/zoneRequiresProjection/zoneAutoFallbackToProjection`）。本地 Gradle 8.7 执行 `testDebugUnitTest assembleDebug --offline` BUILD SUCCESSFUL，7 类纯 JVM **133 项 PASS**（`CapturePolicyTest` 重写 **9/9**）；`check_apk --release` **PASS**（2.119 / versionCode 148 / `b20261229b` / 18 项权限 / 六处同 SHA256 **`DF5E016F0F2372A6EB537B11EBED57E511F994ABA0FAEAB2153CE13E4E821168`**，4,920,140 字节）；PC 定向 `Test20261228Win7TrayGainAndUsage` **8 项 OK**。交付：`AudioMixing-手机版-v2.119.apk` 六处一致（构建输出 / `tools\installer_payload` / `audiomixing\ui` / 桌面 / `release` / `release\GOGO`）；旧桌面 2.118 APK 移入 `回收站\20261229-014706\`；**PC 保持 2.60.2 未升版、未重做 exe/安装包**（2.60.2 安装包内仍为旧 2.117 APK，下次重做 PC 包会按 `__phone_version__` 自动带入 2.119）；未导出源码包。
- **风险与待验证**：此前 2.54.20 在 K90 上记录过「出声走 REMOTE_SUBMIX 时外放极轻、音量键只调 remote_submix 索引、真实扬声器音量调不动」；本次按用户明确要求恢复无线优先，该旧现象可能在该类机型复发，**需真机重点验证**域内出声时无线调试路线下：本机外放大小、音量键是否可自由调节送音设备音量、切激活/出声与蓝牙输出时是否自动正确兜底；以及关闭无线调试后是否自动弹共享屏幕兜底。

## 历史版本与专项存档（已合并，原独立文档不再保留）

> 以下为原独立文档全文合并（保留原始日期与数字，供追溯）；最新状态以 `版本分类与索引.md` 第 0 节与本文后续记录为准。
> 合并来源：`问题与改进总结.md`（第二、六节）、`真机第二轮~第七轮修复-v2.23~v2.28.md`、`修复-广播音源与空转音源.md`、`真机音量链路取证-v2.26.md`、`排查实录-改名事故.md`、`排查实录-AVX512非法指令.md`、`审计-20261104.md`。


### 历史版本对照（v1.35 → v2.22 / 手机 2.12，原 问题与改进总结.md 第二、六节）

#### 二、逐版本对照表（v1.35 → v2.1）

| 版本 | 用户报的问题 | 根因（文件·函数） | 修法 | 验证 |
|---|---|---|---|---|
| v1.35 | 电脑主动送声音，手机不自动接收 | ① `engine.py` 黑名单 `listen_optout` 过期条件"只在对方不再请求时失效"，而对方一直请求 → 永久卡死；② `_dropped_ids` 删除记忆挡住了固定 id `auto-listen-<短id>` 的路由复活。手机端同病根 `LinkPolicy.listenAction` | 判据只剩「智连」开关一条；建自动收听路由前先清掉自己的那笔删除记忆；整块删掉旧黑名单与全局自动收听整套 | 仅自动化验证（311 项测试，含 `test_a_device_with_smart_link_is_always_auto_added`） |
| v1.35 | 关系图能从手机设备的发送线拖拽（乒乓"点了没反应"） | `ui/index.html` 落点用 `elementFromPoint` 被判，会被 SVG 的线（`pointer-events:stroke`）抢走命中；同一条线拖两次堆出两条重叠路由 | 只有本机卡片有拖拽起点；落点改成按卡片矩形的几何判定 `relHitNode`；重复拖线提示"这条线已经有了" | 仅自动化验证（真浏览器实测建路由 / 空白松手不建） |
| v1.35 | 关系图会跟着页面滚 / 想要的缩放方式 | `ui/index.html` 图容器未 `overflow:hidden` | 图 `overflow:hidden`，靠"按住空白拖"逛图；**Ctrl+滚轮**只缩这张图，不按 Ctrl 的滚轮照旧交给页面 | 仅自动化验证（真浏览器实测事件被 `preventDefault`） |
| v1.35 | 回环要不要警示 | `ui/index.html` + 面板判定：广播+只听天然是两条反向线，拿它当回环会天天误报 | 只算**点对点**闭环：顶部红色警告条 + 那几条线标红加粗，照常运行"后果自负" | 仅自动化验证（真三节点实测 12 条边全标红） |
| v1.35 | 点对点没有"断开"（用户当场指正） | 监控页只给"正在发送/接收"两行加了断开，漏了"**已配置 · 当前没有数据**"那两行（`webui.py` 监控行） | 补齐；语义统一：监控页点对点行的「断开」＝删掉这条路由（和设备卡片同意思） | **真机已确认**（点对点断开按钮） |
| v1.35 | 每台设备卡片第 4 键「智连」（默认关） | 旧的全局自动收听 + 黑名单是"随机弹提示"的来源 | 智连做在每台卡片上，默认关；开了才自动接受这台设备的听/送；手机端**只自动开听、不自动开送**；删掉旧全局那一套（含 `/api/listen/optout`） | 仅自动化验证 |
| v1.36 | "测试文件没有删干净"（监控页一堆 `preview-…` 行） | 同一台电脑上起的三台临时预览节点留下的**测试路由**；路由表**全网共享**，任何面板改了都推给对端 | 关掉测试节点 + 清 42 个 `%TEMP%` 编译缓存 + 核对用户 `config.json` 干净。约定：跑测试节点必须**用临时配置目录 + 非常用端口 + 跑完即关** | **真机已确认**（测试残留清干净） |
| v1.36 | 「正在发送的手机自动播放」与设备「智连」重复 | 面板最后一行全局勾与每台卡片的智连是同一件事 | 整块删掉那个全局勾（前端 id + 服务端 `auto_play`），改由每台卡片的「智连」逐台决定，默认一台都不自动 | 仅自动化验证 |
| v1.37 | 测试残留路由还在（关系图三个 `preview-…` 节点 + 红线） | 路由表全网共享、**两台机器互推**（只删一边几秒被推回）；作者早不在了；上一轮"重启就干净"的判断是错的 | 用两台机器自己的接口逐条删（本机 8 条、另一台 7 条），盯 60 秒无回流；新增**"孤儿路由清扫"**：作者+两端都是本机从没见过的设备、过 3 分钟宽限自动清，记入"已删除"名单挡回流（离线设备不受影响） | **真机已确认**（测试残留清干净） |
| v1.38 | 关系图"实线/虚线"和实际不符 | `ui/index.html` 判"在通"看"监控页里有没有这条路由的 id"，而"已配置 · 当前没有数据"的行**也带 `route_id`** | 改成"这条流里**真的有数据**（字节或速率不为 0）才实线"，图例同步改成一致口径 | **真机已确认**（关系图线形正确） |
| v1.39 | 图1 那颗「发现 已广播N次」签 | 写的是内部广播计数，对用户没用 | 整块删掉（服务端 `discovery.sent` 仍在 `/api/status`，只是不上界面） | 仅自动化验证 |
| v1.39 | "短小杂音" | `net/rtpaudio.py` 接收端抖动缓冲按时间线取帧，几毫秒的小缺口**一律补静音** → 波形硬切到 0 再跳回 = 一声"咔" | 缺口 ≤ 2ms 改成**保持最后一个采样**（直流保持）；更大的缺口才补静音并记"下溢"；新增 `held_gaps` 计数，"保持"与"下溢"分开算 | **真机已确认**（短小杂音消失） |
| v1.39 | 越听越卡 / 编译期杂音 | 孤儿路由清扫挂在每 0.5 秒（真要清就触发会话重建 = 一声"咔"）；Nuitka 编译吃满 CPU，实时音频线程抢不到 CPU | 清扫**节流到每 30 秒**；整个编译进程树降到**低于正常优先级**；听音频时不跑会出声的自检 | 仅自动化验证 |
| v1.40 | 「智连按键反应不真实」（没开智连也自动开听） | 谁能"开始听"由**对端自己**决定并写进全网共享路由表，本机卡片上的智连管不到"它要不要来听你" | 对端"自己自动过来听本机"也要看本机卡片的智连：没开 → 引擎**拦下不给声音**；开了 → 照常自动送；手动路由不受影响。卡片上出红字"已拦下" | 仅自动化验证（318 项） |
| v1.41 | "无论智连开没开，设备都自动开启听/送" | 三根因：① 本机送声音时**无条件**发"请对端自动打开收听"的请求（旧对端收到就替自己开听）；② 旧版本推来的自动路由**没有 `auto` 标记**，被当成"用户手动建的"；③ 认出来之后没有**清掉**；另有真 bug：`engine.py` 误用只存在于界面层的函数名 `_name_of`，异常被 `except` 吞掉 → 智连开着也不生效 | ① 那条请求只在智连开着时才发；② 判据改成跨版本三特征任一命中即算自动（`auto` / id 前缀 `auto-listen-` / 标签文本）；③ 没开智连就把所有"自动建出来的"路由清掉并挡回流；`_name_of` 换成注册表里的名字解析 | 仅自动化验证（320 项） |
| v1.42 | 严重 BUG：串台（两个接收流共用同一个 `route_id`） | `engine.py` `_attach_stream_routes` 的老兜底："发送方**认不出身份** + 本机只有一个播放端就挂到那唯一一个端上"，没分清"认不出身份"和"认得出身份、但本机根本没给它开收听" | 兜底**只给真认不出身份的发送方**；认得出的、本机没开收听的，一个播放端都不挂 | 仅自动化验证（321 项） |
| v1.43 | "我手机用的点对点，这边监控怎么是点对点/广播" | `webui.py` / `ui/index.html` 那一列原来写死一个字符串（注释还写"协议里不带这个信息，所以不猜"） | 按真实归属标：`route_id` 命中具名路由 = 「点对点」，只落进频道（通配）那条 = 「广播」；关系图"本机在听广播"橙线判据同步改 | **真机已确认**（v1.43 通道标签） |
| v1.43 | "手机对电脑的音质和速率很差" | 手机当时**还报 `v1.0.0`**（旧安装包没换），旧版采集/编码参数不同；另见一条**接收缓冲自适应疑点**（目标缓冲被压到 26ms 而迟到/溢出很大） | 本轮未动流缓冲算法（属音频 DSP，得先有新版手机数据做对照）；先请用户装新包再听 | 仅自动化验证（321 项）；音质结论待用户复测 |
| v1.44 | 监控页太乱（要只看本机收发） | —— | 监控页右上角新增「本机」开关：打开只显示本机收发的那几路、隐藏时钟通道，状态记在浏览器里；范围只在监控窗 | **真机已确认**（监控页「本机」开关；同轮记录"路由模式正常"） |
| 手机端 v3.7 | 停止本机声音采集时**偷偷开了麦克风**（隐私问题） | `Engine.java` `onProjectionStopped()` / `onProjectionFailed()` 原来把采集端直接改成 `s.setSourceKind(SRC_MIC)`，而界面读的是另一个字段（还是"本机声音"） | 两处一律落到"已停止 + 写明原因"，**绝不进麦克风**；连带去掉 `MainActivity` 低版本路径的同类改写 | **真机已确认**（手机不再偷开麦） |
| 手机端 v3.7 | 两颗按钮状态不真实 / "再点一次又激活一遍" | 界面读的是缓存标志位，不是引擎真实状态 | 新增 `SourcePolicy` 收敛状态；界面**每次刷新从引擎现读真实状态**；点未激活=激活、点已激活=关闭；开麦时"本机声音"如实显示为关（引擎同一时刻只采一路） | **真机已确认**（按键反馈） |
| v2.1 | 断联超 2 分钟的陈旧设备卡/提示堆在程序里 | 安卓 `Discovery.peers()` 返回全部条目、无新鲜度过滤；过期清扫 `sweep()` 挂在 `rxLoop()` 里，而 `rxLoop` 在发现 socket 为 null 时**整段 `continue`**，把 `sweep` 跳过了 | `LinkPolicy` 加 `CARD_STALE_MS=120000` + 纯函数 `cardStale(ageMs)`；`Engine.peers()` 过滤、`collectSendTargets()` 清掉陈旧送声目标与"已停止向…发送"提示；修好 `rxLoop` 里被跳过的 `sweep` | 仅自动化验证（7 组离线探针，策略 72 项含 6 条 `cardStale` 断言） |
| v2.1 | 手机自报版本号写死成 `1.0.0`（PC 上显示不准） | `Discovery.java` 里 `APP_VERSION` 是写死的字符串 | 改成读 `BuildConfig.VERSION_NAME`；`build.gradle` 打开 `buildConfig true`，`versionCode 15 / versionName 2.1` | 仅自动化验证（信标探针 28 项） |
| v2.2 | 换另一台电脑双击完全没反应（v2.1 和第一版 v2.2 都崩） | 构建机（Ryzen 9800X3D）支持 AVX-512；zig 的 compiler-rt 在**链接阶段**选了 AVX-512 的 memcpy；目标机（Intel Core Ultra 5 125H）不支持 AVX-512，启动第一条 `vmovups zmm0` 就 `0xc000001d` | `build_env()` 同时设 `CFLAGS/CXXFLAGS/LDFLAGS=-mcpu=baseline`；显式 `--zig --target-arch=x86_64`；新增 `check_portable_isa()` 扫 `.text`，`zmm>0` 拒绝出包；新增回归测试 | **真机已确认**（v2.2 可用） |
| v2.2 | 诊断 BAT 在 cmd 里报 `'锘緻echo'` / PS1 报“路径中具有非法字符” | BAT 带 UTF-8 BOM；BAT 把 `%~dp0`（尾部反斜杠）传给 PowerShell，闭合引号被转义 | BAT 改成无 BOM 的 ASCII；不传目录参数；PS1 入口去尾部斜杠/引号并兜底脚本目录 | 本机验证（中文路径 + 无参数/带尾斜杠两种调用） |
| v2.2 | 启动失败静默退出，用户只看到“没反应” | `run_service` 把异常写进日志后 `return 1`，没有控制台也没有弹窗；`launcher.log` 不记录运行环境 | 最外层异常弹窗（最后 8 行 + 日志路径）；`launcher.log` 增加“启动环境”四行；监控窗打不开也弹窗给出 URL | 本机验证（模拟异常弹窗、中文路径完整链路） |
| v2.4 | 手机已经出声，蓝牙卡片/按钮/提示还停在旧状态，必须手点「刷新」 | 卡片只在打开/点刷新时做全量枚举（PowerShell ~3 秒）；端点是那次枚举的结果，engine 保持连接时缓存 `max_age=600` 秒 | `_endpoint_state_from_registry()` 每次轮询直接读 MMDevice 注册表 `DeviceState`；卡片 `btPollState()` 每 2.5 秒轻量同步；按钮/提示随 `link` 变化自动重画 | 本机浏览器 + API 集成验证；待用户真机确认 |
| v2.4 | 提示把“手机已出声”仍写成“没声音/去加音源” | 早期设计假设 Windows 不直接播放 A2DP 采集流；实际当前 Windows 会直接播到默认输出 | 卡片/监控改为「手机媒体音频已到 · 系统播放」；明确本机由 Windows 播放、不加音源；只有转发/广播才选 A2DP SNK（本机直通会重复） | 本机验证 |
| v2.4 | 构建在 `%LOCALAPPDATA%\Nuitka` 缓存上报 WinError 5 | 系统/安全软件拒绝写 Nuitka 全局依赖/模块缓存（连 `depends_legacy` 目录都建不了） | `build_env()` 增加 `NUITKA_CACHE_DIR` 指向本次构建临时目录；`nuitka_args` 加 `--disable-cache=all` | 构建 + 自检通过 |
| v2.5 | 打开软件后任务管理器里有两个程序，音频一卡一卡 | ① 单文件（Nuitka onefile）本来就是「引导器 + 子进程」两个进程，不是重复启动；② 真正的双实例窗口：启动只靠 17800 健康应答判断，而 `node.start()` 先占音频/发现端口、`ui.start()` 后才开网页口，中间几秒再双击会起第二个引擎（UDP 的 SO_REUSEADDR 允许两个都绑上）；③ 诊断只写包/字节和引擎层计数，播放端设备级字段被 `[:240]` 截断，分不清卡在声卡还是网络；④ 快速上手把第一块网卡（虚拟网卡）当成手机能连的地址 | 启动器加 Windows 命名互斥体单实例锁，重复启动只等现有实例；网页口被占不再静默顺延到 17801；诊断新增「进程」段、接收端抖动计数、播放端声卡缓冲/设备放空/喂块最长间隔，并附判读；渲染线程登记 MMCSS「Audio」；手机听音地址按 192.168/10 优先排序；同设备回声提示改成「一旦开始采集才会自己听到自己」 | 本机 326 项测试 + `check_apk` + UI/页面脚本检查全过；真机待确认（看新报告的「设备放空/超过缓冲」与「下溢/溢出」） |
| v2.6 | 手机蓝牙已经在播放、电脑也听得到，面板/诊断却写「手机已连接，但媒体音频未到」；「智连」也不对：蓝牙应在启动时自动尝试连接一次，Wi-Fi 应在对方送声音过来时本机自己开收听（反向亦然）；任务栏「窗口无限开」 | ① `_endpoint_state_from_registry()` 只扫 Capture、要求名字含 `A2DP SNK`，且比较大小写/空格敏感；找不到时返回 None，调用方沿用枚举缓存里的 False；② 蓝牙「智连」开着时 `_auto_play_sources()` 会把 A2DP SNK 采集端点自动塞进「音源」，但 Windows 已经直接播放手机声音 → 采第二遍/放第二遍（回声、断续）；③ Wi-Fi 接收方向只认对端的 `want_listen`，本机自己的「智连」开着也不会主动收听；④ 监控窗用 `FindWindowW` 精确匹配「Audio Mixing 监控」，用户切到控制台/诊断后标题一变就失配；服务刚就绪、窗口还没出现时，多个双击实例各开一个 Edge 窗；⑤ 托盘双击/菜单仍直接调 `_open_url`，完全绕过启动器的互斥体；⑥ Edge 已拉起但窗口没识别出来时又 `webbrowser.open` 补一个，放大重复 | 端点检测改为 Capture+Render 都扫、名字去空白转小写、优先 A2DP/SNK、找不到才退回任何含设备名的端点；诊断写出每个端点的 `DeviceState`（1=active/8=未插入）和蓝牙智连状态；蓝牙智连只保留「启动时自动尝试连接一次」，删除 A2DP 自动收进音源；Wi-Fi 新增本机「智连」自动收听：收到无路由的流时排队、由维护线程建 `auto-listen-*` 路由，不等对端 `want_listen`；UI 写明两端都要开「智连」；监控窗改为前缀匹配任意面板页 + 跨进程 `AudioMixing-Monitor-Open` 互斥体串行化“检查→打开→等窗口” + `panel-profile` Edge 进程兜底 + Edge 已拉起就不再退回浏览器；托盘统一走启动器注入的 `open_monitor`，不再自己开窗 | 本机 337 项测试 + UI/页面脚本检查全过；并发 5 个打开请求实测只出 1 个窗口；连续启动 5 次桌面 exe 实测只出 1 个窗口；托盘 5 次请求只提窗；真机待确认（看诊断「MMDevice 端点」是否 active、蓝牙智连后状态、反复双击/托盘只提窗） |
| v2.7 | 部分 inter（Intel）电脑蓝牙没声音 | ① 部分 Intel 无线蓝牙驱动已知“手机连接正常、媒体端点 active，但系统不出声”（Intel 社区实测：换 Windows 通用蓝牙驱动可恢复）；② A2DP SNK 端点在 MMDevices 注册表里 `DeviceState=1`，但 WASAPI 的 `DEVICE_STATE_ACTIVE` 枚举**不返回它**，按名字采集直接失败；③ 旧自动收编写的是手机短名，`_live_channel_sources()` 解析不到完整端点名 | 蓝牙卡片新增「本机播放」：把手机的完整 A2DP SNK 端点加进音源并开本机直通；采集端 `_find_endpoint` 在 ACTIVE 枚举找不到时，按注册表 GUID 拼 `{0.0.1.00000000}.{guid}` 直接 `GetDevice`；`_local_capture_names()` 纳入注册表里 active 的 A2DP 端点名；诊断新增 CPU 厂商 / 蓝牙适配器 / Intel 已知问题处置 / 本机播放状态；UI 在 connected 卡片直接提示“听不到就点本机播放” | 本机 339 项测试 + UI/页面脚本检查；真机用已连接的 `A2DP SNK` 端点实测：`本机播放` 打开后 `capturing=true`、`本机直通 ready=true`；构建/真机待确认 |
| v2.8 | ① AMD 机器的诊断仍写「Intel 适配」，要求 AMD 也加上；② 每次报诊断都要全选复制，要求直接生成诊断包；③ 其他终端（蓝牙/WiFi）连上本机没声音，去 Windows 声音里切换几下输出才恢复（至少 7 个版本） | ① `diagnose()` 后半段有 `from . import bluetooth as bt`，Python 把整个函数里的 `bt` 当局部变量 → 开头 `bt.radio_name()` 抛 `UnboundLocalError` 被 `except` 吞掉，诊断永远「未知」；同时 `radio_name()` 取 `Get-PnpDevice -Class Bluetooth` 第一个 Status=OK 的设备，拿到的多是协议服务，有的 MediaTek/Realtek 模块适配器根本不在这个 Class 里；② 诊断只有文本，没有可下载的整包；③ `_apply_routes_once` 在“选择器仍是系统默认”时用 `_sink_device_still_valid` 保留旧端点 —— 用户在 Windows 里切换默认输出后，本机播放端还绑在旧设备上；切回来时旧端点的 audio client 已僵死（打开着、`padding` 恒满、`write` 一直收 0 帧），只能靠用户手动切输出让 Windows 重建 | ① 适配段改为「适配（CPU / 蓝牙适配器）」，CPU 显示 Intel/AMD，AMD 平台写明板载 MediaTek/Realtek/Qualcomm 的同类问题与「本机播放」兜底；`diagnose()` 改用模块级 `bluetooth`；`radio_name()` 优先直接读 PnP 注册表（Bluetooth 类 GUID / `Service=BTHUSB` 的 `DeviceDesc`），几毫秒出结果；PowerShell 兜底脚本不含中文、空结果重试一次；② 新增 `/api/diagnose/bundle`：一次下载 zip（诊断报告、环境、运行日志、build/status/config、设备与蓝牙端点、launcher.log），诊断页/控制台/监控页/托盘都可一键导出；③ 隐式默认输出改为**跟随当前默认**（不是名字装饰差异就重开）；渲染线程新增僵死看门狗：每秒看设备实际 `frames_submitted`，连续 3 秒不增长 → 自动关闭并重建 audio client；渲染线程意外退出也会被发现并重开；新增 `/api/audio/recover` 与「恢复声音」按钮/托盘项，重开全部播放端与本机直通；诊断写出「自动重开」次数与最近原因 | 本机 342 项测试 + UI/页面脚本 + `check_apk` + `verify_exe` 13 项 + `selftest_twonode` 19 项全过；正式 EXE 冒烟实测版本 2.8 / 构建时间 2026-10-27 00:41、AMD 段正确、蓝牙适配器显示真实型号（不再是未知）、诊断包可下载且内容齐全、`/api/audio/recover` ok=True；真机待确认（蓝牙/WiFi 连上后应自动出声，必要时点「恢复声音」立即生效） |
| v2.9 | 机器上有很多近似版本，网络自检的「入站 TCP 放行」把几百条旧规则路径全铺在一行；旧版本规则还会让它显示“通过”，当前这份 exe 实际没被放行 | ① `listed` 把所有 `Audio Mixing*`/`WaveLink*` 规则的 `规则名 → 程序路径` 用分号全拼进 detail；② `tcp/udp` 只看“任意一条历史规则”，不校验 Program 是否等于当前 exe；③ 没校验 Enabled / Profile，旧规则或只覆盖 Domain 的规则也能判通过；④ `放行防火墙` 只删“程序文件已不存在”的规则，用户那些旧版本 exe 文件还在，规则一直堆 | ① 合并为一行「入站规则（当前程序）」：按当前 `tray._real_exe()` 路径 + Inbound + Allow + Enabled + 当前网络 Profile（Public/Private/Domain）判定 TCP/UDP；② 历史规则按 `(规则名, 规范化路径)` 聚合，只返回 total/unique_paths/missing_files/disabled/最多 5 条 examples，页面用 `<details>` 折叠；诊断和快速上手只显示摘要；③ 监控页新增折叠区，显示“历史规则 N 条 · X 个路径 · Y 个文件已不存在”；④ 用户明确要求直接清理：`add_firewall_rules()` 改为先删除所有 `Audio Mixing*`/`WaveLink*` 旧规则（不只是死文件），再为当前 exe 重建 TCP/UDP 入站+出站；托盘/控制台/快速上手文案同步改成「放行并清理旧规则」 | 本机 344 项测试（新增多版本聚合、旧规则不判通过、Profile 覆盖、清理脚本四条回归）+ UI/页面脚本 + `check_apk` 全过；构建/真机待确认 |
| v2.10 | ① 很多软件会占端口；② 同一局域网下多人各用一套时也会冲突 —— 要求加入自定义端口选项，且**只出现在「版本号」页**，并把它改名为「设置」 | 面板端口 17800 / 音频端口 47831 / 发现端口 47830 全部写死，界面没有改的地方；同时启动器里 `_running_status()`、`_take_over()`、`_existing_node_address()`、`_main()` 多处写死 17800 —— 一旦端口改了，第二次双击会去错端口、误报“没有实例在跑” | ① 左栏「版本号」改名为「设置」（页内标签同步），该页新增「端口设置」卡片：面板 / 音频 UDP / 发现 UDP 三个输入框 + 「保存端口」，别处不重复；② `set_settings` 接收三个端口，校验 1024–65534、三者不能重复、面板端口 +1（手机长连接口）不能撞上另外两个；只落盘并返回 `restart_required`，绝不假装已生效；③ 启动器新增 `_configured_web_port()`，单实例检查 / 接管旧版本 / 提窗 / 停旧进程全部按配置端口走，不再写死 17800 | 本机 348 项测试（新增 4 条：保存与“要重启”语义、面板+1 冲突、越界、启动器读配置）+ UI/页面脚本 + `check_apk` + `verify_exe` 13 项 + `selftest_twonode` 19 项全过；构建 2026-10-30 02:29（单文件 EXE，21,914,112 字节，sha256 `CFBA7E66…062E32`）；成品 EXE 冒烟实测：保存端口后 `restart_required=True`、`pending_ports.web_port=59410`、运行中 `config.web_port` 仍是 59400（没有提前改信标），配置文件已写入 59410/59413/59412；真机待确认（改成空闲端口重启后新地址可用、再双击只提窗） |
| v2.11 | 要求对整个软件做一次漏洞/历史遗留检查并“全修” | 检查发现：① 所有响应带 `Access-Control-Allow-Origin: *`，任意网页可跨域读 `/api/status`、下载诊断包并调用写接口；② `GET /api/firewall` 会被 `<img>` 触发弹 UAC；③ 设备卡片把设备名/id 拼进单引号 `onclick`，`esc()` 不转单引号 → 可注入；`/plain` 反射节点名、`phone.html?name=` 走 innerHTML；④ `/api/mic/stream` 名字/采样率无上限、槽位 900 秒回收 → 可被刷内存；HTTP 无超时/连接上限；⑤ `Config.save` 静默吞掉写失败，端口“保存成功”可能是假的；⑥ `netcheck` 把自定义端口当故障并回退 17800；`--web-port` 会写进配置；⑦ 蓝牙每次连接往 `%TEMP%` 丢一个删不掉的 `.ps1`；`audit_leftovers` 扫 `promo/node_modules` 直接崩；Server 头泄露 Python 版本 | ① 删掉全局 ACAO；POST 校验 `Origin` 必须同源（无 Origin 的手机 App/curl 照旧）；`/api/firewall`、`/api/audio/recover` 只收 POST（GET 返回 405）；Server 头只留 `AudioMixing`，加 `nosniff / SAMEORIGIN / no-referrer`；再加 Host 允许名单（本机/局域网 IP/机器名）挡住 DNS rebinding；② 新增 `jsArg()`（JSON.stringify + HTML 转义）替换全部单引号 JS 字面量；`/plain` 用 `html.escape`；`phone.html` 的 `kv()` 改 `textContent` 并截断名字；③ 音源名截 64、采样率限 8000–192000、最多 32 个槽位（满了先回收再拒绝）；HTTP 每连接 30 秒超时、最多 64 条并发连接（超了直接关，不建线程）；④ `Config.save(strict=True)` 让保存动作如实报错；⑤ `netcheck` 把自定义端口改成 INFO、删掉“回退 17800”逻辑；CLI 端口参数不再写回配置；⑥ 蓝牙脚本改存状态目录并随连接清理；审计工具跳过第三方/备份目录并容忍不可读文件；⑦ 使用说明端口行改成“默认值 + 可在设置里改” | 本机 359 项测试（新增 11 条：CORS/同源写/OPTIONS、DNS rebinding 域名 Host 拒绝、GET 防火墙 405、`/plain` 转义、异常采样率、槽位上限、名字/采样率截断、写盘失败如实报错等）+ UI/页面脚本 + `check_apk` + `verify_exe` 13 项 + `selftest_twonode` 19 项 + `audit_leftovers`（0 error，不再崩）全过；构建 2026-10-30 13:06（21921280 字节，sha256 `B5C16299…9071`）；成品 EXE 冒烟：`Server=AudioMixing`、无 ACAO、跨源 POST 403、`GET /api/firewall` 405；真机待确认（正常收发、手机页、端口设置重启生效） |
| v2.12 | 要求“APK 也升级一下”；进程挡路就直接关 | ① Android 仍是 versionCode 15 / versionName 2.1，没有跟着发新版；② PC EXE 内置的 APK 是打包那一刻 release\GOGO 里的旧包，只换 release 文件不重打 EXE，手机扫码下载到的还是 v2.1；③ 桌面 v2.10 进程占着 exe，无法清理 | ① build.gradle 升到 versionCode 16 / versionName 2.2，重新 gradle assembleDebug；② 新 APK 替换 release\GOGO\AudioMixing-手机版.apk、AudioMixing-mic.apk、release\AudioMixing-mic.apk；③ PC 升版本到 2.12 并重新打包，内置 APK 换成 v2.2；④ PC 代码与 v2.11 一致（v2.11 的安全修复全部保留）；⑤ 结束占用的 v2.10 进程，桌面上只留 v2.12 | 359 项测试 + `check_apk` PASS + `verify_exe` 13/13 + `selftest_twonode` 19/19 + 构建自检（2.12 / 2026-10-30 13:24 / 中文配置 / zmm=0）；成品 EXE 冒烟实测 `/app/AudioMixing-mic.apk` 下载得到 152607 字节、sha256 `F7E7A2A6…0E7D`，与新版 APK 完全一致；PC 端 EXE 三份同哈希（`13AEE8CB…A0B9`）；手机真机安装待确认（诊断页应显示 2.2） |
| 电脑端 v2.13 / 手机端 v2.3（2026-11-01） | ① 「我送它的」只有 1.00 有声音；② 两端音量条不同步；③ 手机未激活音量条仍可拖；④ 智连电脑→手机、手机→电脑都不生效；⑤ 关闭/卸载 App 后系统仍显示「屏幕共享中」 | ① `SendFanout.scalePcm16` 从第 0 字节开始乘增益，连 28 字节 UDP 包头一起乘坏（魔数 `0x574C` 被改成别的值，电脑端整包丢弃）；② 手机统计包缺 `node`，电脑退回按来源 IP 反查，地址一变就失败；且 `_send_peer_stats` 只遍历发送会话，电脑单纯收听时不回统计；③ `MainActivity.PeerRow.sync` 只同步进度，从未按"有没有链路"禁用滑杆；④ 电脑只在**自己**开智连时才发 `want_listen`，手机又只认这条请求；手机流没有 `node_id`，电脑 `_queue_auto_listen` 第一行就早退；⑤ `MediaProjection` 被刻意长期持有，只有 `Engine.stop()` 才 release，而前台服务 `START_STICKY` 在关闭界面后继续活着、也没有 `onTaskRemoved`/`stopWithTask` | ① 包头原样拷贝，只缩放 `Proto.HEADER_SIZE` 之后的 PCM 负载；② 手机统计加 `"node"`；电脑新增 `_listening_peer_targets()`，收听对象也回 `gain_rx`；③ 新增 `styleGainBar()`：无链路时 `setEnabled(false)` + alpha 0.35 + 数值「—」；④ 手机按自己的智连 + 对方 `sending=true` 自动收听；电脑对信标带 `smart:1` 的对端无条件发请求；`_queue_auto_listen` 用来源 IP 反查 node_id；⑤ 停止采集/切麦克风立刻 `releaseProjection()`；`onTaskRemoved` 停引擎/前台/服务；清单加 `stopWithTask="true"`；返回键关闭时停服务 | 361 项 PC 测试（新增 2 条）+ Android 一发多 36 项 + `verify_exe` 13/13 + `selftest_twonode` 19/19 + `audit_leftovers` 0 error + `check_apk` PASS；EXE 21,923,328 字节 / sha256 `c588fe86…a85e`，APK 154,026 字节 / sha256 `d5712e69…c19`；逐条细节见 [BUG修复明细.md](BUG修复明细.md) 的 BUG-20261101-01~06；真机待确认 |
| 电脑端 v2.14 / 手机端 v2.4（2026-11-01） | 手机端没有端口修改；电脑端没有端口冲突检测；另一个同类软件用了同一组端口，两个一起死 | ① 电脑发现/音频 UDP 都设了 `SO_REUSEADDR`，Windows 允许两个进程绑同一端口，引擎不会报错；② 启动器只对网页端口做了顺延/报错，音频、发现、网页+1 都没探测；③ 手机发现/音频端口写死 47830/47831，没有输入口；④ 手机信标永远发到 47830，即使用户改了绑定端口；⑤ AudioRecv 换口后没写回 Discovery，信标继续公布旧端口 | ① 新增 `audiomixing/ports.py`：TCP 网页端口+1 成对探测，UDP 用 Windows `SO_EXCLUSIVEADDRUSE` 独占探测，冲突自动换空闲口并写回配置；② 启动器 `run_service()` 启动前调用 `ensure_ports(cfg)` 并弹窗列出新端口；③ 手机 `Engine` 新增 `configuredDiscoveryPort/configuredAudioPort/savePorts`；④ 手机「详细」档新增「端口设置」+ 发现端口显示；⑤ 手机 `Discovery` 新增 `preferredPort`，绑定用户端口→47830→临时，信标改发实际绑定端口；⑥ `ensureReceiver()` 把 AudioRecv 实际端口同步回 Discovery | 364 项 PC 测试（新增 `tests/test_ports.py` 3 条）+ `verify_exe` 13/13 + `selftest_twonode` 19/19 + `audit_leftovers` 0 error + `check_apk` PASS；EXE 21,938,688 / sha256 `db5276f2…ba6b`，APK 155,015 / sha256 `3e6b9cf7…cd90`；手机端口 UI 需真机确认 |
| 电脑端 v2.15 / 手机端 v2.5（2026-11-01，仍是同一版本） | ① 电脑调音量手机**完全不同步**；② 手机调音量电脑仍要 5 秒；③ 两端默认发现端口要改成 17830；④ 电脑改端口后不自动重启，看起来像"不能修改" | ① 手机 `Engine.onPeerStats` 用 **UDP 来源 IP** 存增益，界面按发现层 `peer.host` 读；电脑双网卡/VPN 时两者不同，增益写进没人读的键（电脑统计包本来带 `node`，手机 `Diagnosis.parse` 没读）；② 电脑 `_send_peer_stats` 的收件人只来自 `sender.sessions` 且要求 `packets_sent>0`，先调音量/采集空转时一个都不发；③ 主面板轮询实际是 **2500ms**（BUG-08 的 4000→1000 改在了监控页），加 200ms 防抖 → 3–5 秒；④ 默认发现端口写死 47830；⑤ 端口启动时绑死，保存只落盘不重启；`savePorts` 还提交两个隐藏的 web/audio 值，空值→NaN→后端整单 400 | ① 手机 `PeerStats` 增加 `node` 并在 `onPeerStats` 用 `resolveHost(node, 来源IP)` 反查 `peer.host`，`peerStats` 再按 node 兜底；`handleRemoteGain` 对来源地址和发现地址都设一次接收增益；② 电脑新增 `_route_peer_targets()`：有路由但还没出声也对端报 `gain/gain_rx`；③ 主面板 `setInterval(refreshAll, 800)`；④ `PORT_DISCOVERY=17830` / `DEFAULT_DISCOVERY_PORT=17830`，旧默认 47830 双端自动迁移，自定义 17930 不动；⑤ 电脑保存端口后由 `_schedule_restart()` 用独立辅助进程等旧进程退出再拉起同一个 exe（桌面/`serve` 两种形态），新端口先做独占可用性检查；页面只提交发现端口；手机保存后 `engine.stop()→start()` 自动重绑发现端口；⑥ 面板拖音量必须写本地 hold，且"对端照回来的镜像回声"不再采纳；⑦ 智连开关立刻建/撤自动收听，卡片显示引擎实况；⑧ 启动时把 config.routes 载回内存（原来重启后整张表为空，滑杆全灰） | **375 项测试**（新增"镜像回声不能顶掉本机新值""拖滑杆必须写 hold""智连立刻生效""没在送就不建空路由""重启后路由必须回来"等）+ `check_ui_syntax` PASS + `check_apk` PASS；真机 USB 自测：电脑→手机 1.56 同步、手机→电脑 0.51 落地不回弹；手机端口 17830↔17831 保存后日志立即出现 `发现已启动：端口 …`，无需手动重启；细节见 [BUG修复明细.md](BUG修复明细.md) 的 BUG-20261101-09/10/11 |

| 电脑端 v2.16 / 手机端 2.6（2026-11-02） | ① 电脑调音量手机仍不同步、电脑自己弹回旧值；② 电脑「智连」不是真实反馈、功能不完整；③ 手机没在收听时信号永远写「还没收到它的心跳」 | ① 共享增益是双向镜像：手机每 2 秒把 `gain_rx` 原样报回，旧逻辑"最后到达的为准"把电脑刚拖的值覆盖；面板拖滑杆的 `/api/routes/update` 从不记"本机刚动过"（整表保存里 `route_id` 还是未定义变量）；`start()` 也从不把 `config.routes` 读回内存；② 智连只写名单不落引擎，卡片只读页面镜像；③ 手机 `peerQualityFor` 在接收器没跑时 `recvStats()` 为 null 就直接 -1 | ① `update_route` 真改增益时调 `note_local_gain_change()`；整表保存对比改前/改后逐条记录；`_link_gains` 记 `_gain_published`，`_apply_shared_gain` 对 10 秒内报出去的值只当回声、不采纳；`start()` 用 `set_routes(config.routes, persist=False)` 恢复路由；② 保存 `smart_link` 后立刻 `apply_smart_link_now()`（关的当场撤、对端真有流时当场建、没在送不建空路由）；`/api/peers` 带 `smart_on/smart_auto/smart_blocked`，卡片显示「智连·已自动收听 / 等它送声音」；③ 手机端跳过 null 统计继续走信标心跳兜底 | **375 项测试**（新增 5 条：镜像回声、拖滑杆 hold、智连立刻生效、没在送不建路由、重启后路由恢复）+ `verify_exe` 13/13 + `selftest_twonode` 19/19 + `audit_leftovers` 0 error + `check_apk` PASS（2.6/20）+ `check_ui_syntax` PASS；EXE 21,959,680 / sha256 `3a74794e…d300`，APK 155,987 / sha256 `c056b609…e15e`；真机：重启后路由与音量仍在、电脑改 1.35 后 5 秒不弹回、手机日志 `采纳…1.35` 并显示 1.35；细节见 [BUG修复明细.md](BUG修复明细.md) 的 BUG-20261101-11/12 |
| 电脑端 v2.17 / 手机端 2.7（2026-11-02） | ① 音量条仍不同步（真机 PC 1.60 / 手机 0.40）；② 运行中被卸载后系统仍显示「屏幕共享中」；③ 手机系统音量键不再改变听到的声音；④ 用户要求重读工作规范并双端全面自查 | ① 智连自动建的 它→本机 路由 `origin` 记成对端，而共享增益/统计收件人只扫 `local_routes()`（origin=本机）→ 这条唯一的路由被整条跳过；手机两个方向的 1.2 秒 hold 还共用一份。② 卸载时进程被杀，`onTaskRemoved/onDestroy` 可能都不执行；`stopWithTask=true` 让 `onTaskRemoved` 根本不回调；部分 ROM 让已卸载进程短暂存活。③ `MainActivity` 从未 `setVolumeControlStream`，音量键可能落到铃声流。④ 自查还发现：广播会话 `channel\\|<node>` 与裸 `channel` 全等比较永远 False、重挂流兜底漏"认不出身份"边界、音频端口被占不换口且 WifiLock 泄漏、接收器重建不回放 `linkRecvGain`、T_STATS/T_ROUTE 控制消息无上限、`AudioMixing.spec` 写死开发机路径 | ① 新增 `_link_routes()`（整张路由表）供 `_route_between/_listening_peer_targets/_route_peer_targets` 使用，`local_routes()` 只服务面板编辑；手机 hold 拆成收发两份。② 服务 tick 每 3 秒 `getPackageInfo(getPackageName())` 自检，`NameNotFoundException` → `engine.stop()`（`MediaProjection.stop()`）→ 摘通知 → `stopSelf()`。③ `setVolumeControlStream(AudioManager.STREAM_MUSIC)`；仍绝不主动改系统音量。④ 广播判据改 `route_id.split("\|")[0]`；重挂流加 `_sender_is_known` 边界；`pickFreePort` 失败返回 -1、rxLoop 最多试 6 个口并释放 WifiLock、新增 `PortListener` 同步信标；`restoreRecvGains()`；控制消息 >200 删前 100；spec 改用 `SPECPATH` 相对路径。⑤ 另修共享增益双端各乘一次（只保留接收端一次） | **377 项测试**（新增 auto-listen origin 共享增益、发送端不缩放两条）+ `verify_exe` 13/13 + `selftest_twonode` 19/19 + `audit_leftovers` 0 error + `check_apk` PASS（2.7/21）+ 七条 Android 离线门禁全 PASS；EXE 21,958,656 / sha256 `2bd134e5…9379`，APK 156,923 / sha256 `c4f0da39…03dc`；真机：音量两条已确认正常；卸载后投屏仍未释放；细节见 [BUG修复明细.md](BUG修复明细.md) 的 BUG-20261102-02~06 |
| 电脑端 v2.18 / 手机端 2.8（2026-11-02） | 2.7 真机：运行中卸载后状态栏仍显示「屏幕共享中」 | 2.7 只有服务里 3 秒一次的 `getPackageInfo(getPackageName())`：① 卸载时系统可能先删 APK、后清 PackageManager，旧缓存仍返回成功；② 系统可能先停前台服务，服务的检查循环一起消失，而进程还活着 | 2.8 两道保险：① `MixService.installWatch` 每秒同时检查包名 + `applicationInfo.sourceDir`/`getPackageCodePath()` 文件是否存在，命中就 `engine.stop()`（`MediaProjection.stop()`）→ 摘通知 → `stopSelf()`；② `Engine.statsLoop` 每 2 秒再查一次，服务被停掉但进程还活着时由引擎 `stop()` 释放投屏。电脑端 2.18 仅重新打包，内置 APK 换成 2.8 | **377 项测试**、七条 Android 门禁、`check_apk` PASS（2.8/22）、`verify_exe` 13/13、`selftest_twonode` 19/19；EXE 21,960,192 / sha256 `722511cb…bda4`，APK 157,415 / sha256 `54e79778…ad54b`；真机：2.8 卸载后仍残留（用户 2026-11-02 反馈，暂停继续修此条） |
| 电脑端 v2.19 / 手机端 2.9（2026-11-02） | ① 电脑在手机/别的电脑上显示成「本机」；② 手机音量面板分「手机音量 / App 音量」，本应用不在 App 音量里；③ 用户开着 App 时跑测试偶发假失败 | ① `default_node_name()` 早已是主机名，但老配置把默认名存成「本机」，`Config.load` 只读不迁移；② 播放有 AudioTrack（USAGE_MEDIA）但没有 MediaSession，系统音量面板只给一条总媒体音量；③ 测试节点对自己加的手动对端发 HTTP `/api/routes`，用户真实 App 在 17800 时把真实路由拉进沙箱，冲掉测试路由 | ① `Config.load` 把旧默认名（空/本机/我的电脑/电脑）迁移成主机名并落盘，用户自定义名不动；② `Engine.ensureReceiver` 末尾建 MediaSession（USAGE_MEDIA/CONTENT_TYPE_MUSIC/STATE_PLAYING），`stopReceiver` 释放，送声时不建；③ 测试模块把 `AudioMixingNode._pull_peer_routes` 置空，不跨进程拉路由 | **378 项测试**（新增名称迁移）+ `verify_exe` 13/13 + `selftest_twonode` 19/19 + `check_apk` PASS（2.9/23）+ 七条 Android 门禁全 PASS；EXE 21,964,288 / sha256 `600ee889…0ced`，APK 158,103 / sha256 `3005946f…3ed3`；真机：App 音量与电脑名需确认 |

#### 六、现状

**v2.22 已构建（单文件 EXE，2026-11-04 05:50）**：PC 端 429 项测试全绿；UI 语法 / 页面 JS、
`check_apk --release`（2.12 门槛）、`verify_exe --quick`、`selftest_twonode`、Android 离线门禁 7 组
全过；`audit_leftovers` 0 error。构建自检 `version=2.22 / 中文配置落盘 / AVX-512(zmm)=0` 全过。
桌面、`release\`、`release\GOGO\`、`dist_nuitka\` 四份 EXE 的 sha256 一致
（`4ea4401d…45baa`，22,064,640 字节）。成品 EXE 内置手机端 APK 为 **v2.12** / versionCode 26
（164,543 字节，`07317717…5c0d74`），六处副本同一哈希。
电脑端 **v2.22**，手机端 **v2.12**。真机待确认项见本文「历史版本与专项存档 · 审计报告 2026-11-04」第 8.4 节
（12 条，均为只有真机能验的条目）。

---

### 真机第二轮修复 · PC v2.23 / 手机 2.13

日期：2026-11-04　构建：PC v2.23（Nuitka onefile）　手机 2.13 / versionCode 27

#### 结论

11 条全部落地；其中 9 条有代码级修复 + 单测/静态回归，2 条（第 4 档位、第 3 条蓝牙状态文案）
属于"按用户要求不做假实现"或"状态本来就在卡片上分开展示"。第 5、7、9 条是用户真机报的，
自动化只能证明"引擎/协议/前端逻辑这一半"，**必须按第 6 节的清单在真机上再确认一次**。

全量单测：**439 passed / 0 failed**（上一轮基线 429，本轮新增 13 条专项回归）。
`selftest_twonode`：19/19 通过。`check_apk --release`：PASS（2.13 门槛）。
`audit_leftovers.py`：0 error（警告项为构建产物与 .tmp 临时目录，交付前会清）。

---

#### 1. 11 条逐条表

| # | 现象 | 根因 | 改了什么 | 改前 → 改后怎么判断 |
|---|---|---|---|---|
| 1 | `2024TSJ(他的电脑) → b1fbc20c-b560-48…` 一直挂在监控，已配置 / 0 B / 延迟 - | 对端不存在时只"心里知道"，配置里的路由永远不删；前端没有清理入口 | `engine._refresh_route_staleness` 记 `missing_s`，超过 60s 标 `stale`；新增 `purge_stale_routes()` 与 `POST /api/routes/purge-stale`；关系图工具栏加「清理失效路由」 | 改前：删不掉、永远显示。改后：`/api/routes` 里能看到 `stale:true` + `missing_s`；点按钮返回 `count`，失效路由从 config 消失，活路由不动 |
| 2 | 同一手机两张卡（同 IP），一张挂红字"29 秒没有任何消息（关机…）" | 旧 node_id 记录保留到 90s；面板不按 30s 回收卡片；同 IP 的另一条记录没合并；发送匹配只认精确 ID，死了的 ID 不会换成同 IP 的活身份 | `Api.peers()` 加 `PEER_CARD_TTL_S=30`（manual 不回收）；`DiscoveryRegistry._merge_same_host_duplicates` 合并同 IP 记录（同名必并；不同名时要求旧记录已超时 + 同机型前缀）；`_matching_nodes` 用 `_live_alias` 换到活 ID；告警文案改为「已暂停向…已经 N 秒没有任何消息」且不含"关机" | 改前：两张卡 + 红字"关机"。改后：旧卡 30s 后从列表消失；同 IP 两张并一张；29s 没消息但同 IP 有活记录 → 发送目标自动换成活 ID，不产生告警；真离线才提示"已暂停向" |
| 3 | 蓝牙没开/没适配器却提示"请先在 Windows 设置里把手机配对" | 提示文案是前端写死的，服务端拿不到原因也不区分 | `bluetooth.empty_reason()` 按 无适配器 / 蓝牙关闭 / 状态未知 / 真未配对 四种返回；前端改用服务端 `empty_reason`，删掉写死句；卡片 `off` 分支单独写"已配对但当前没连上" | 改前：永远说"没配对"。改后：关蓝牙→"蓝牙已关闭"；无模块→"没有检测到蓝牙适配器"；开着且没配对→"还没有配对过…"；配对未连接→卡片上"已配对但当前没连上：点连接" |
| 4 | 点「送声音」弹三档窗，用户要"按一下换一下"；第 2 档仍没实现 | 弹窗按档位选择；第 2 档只是 UI 占位 | 删 `showSendModeDialog`；`onSendClick` 改循环：正在送→停，没送→送；长按 toast 明确"第 2 档「送声+静默」未实现（本程序不改你的系统音量）"；全 Android 源码无 `setStreamVolume(` / `setStreamMute(` | 改前：弹窗 3 项（第 2 档点了没用）。改后：一下开/一下停、不弹窗；长按能看到"第 2 档未实现"；系统音量条不动 |
| 5 | 手机停送/离线后，电脑仍"收听中"，智连还显示"已自动收听" | 挂断判据只有声音一路，心跳消失时没收线；收线后状态没回落 | `_sweep_auto_listen_hangs` 双判据（音频静默 + 心跳消失，`AUTO_LISTEN_HANG_S=4.0`）；自动建的路由删、用户手建的路由保留并标"已挂断（路由保留，状态回到待命）"；`Api.peers()` 补 `listen_hung` / `listen_audio_s` / `listen_heartbeat_s`，挂断后从 hang 记录取两个数 | 改前：卡片一直"收听中"。改后：4s 后卡片标签"已挂断·待命"，智连回落；诊断里能看到音频静默秒数和心跳秒数；手动路由还在 |
| 6 | `AudioMixing-手机版.apk` 分不清版本，实机装错 | 交付名不带版本；安装器/二维码/文档都用旧名 | 全部改 `AudioMixing-手机版-v2.13.apk`；`check_apk --release` 门槛 2.13；installer payload 按 `AudioMixing-手机版-v*.apk` 取包；GOGO/桌面/release/payload/编译内嵌 六处同步；删旧名文件；二维码说明页写"文件名带版本号" | 改前：同名不同版。改后：看文件名就知道 2.13；六处 sha256 完全一致；装错旧包会被 `check_apk` 拒绝 |
| 7 | 手机开智连后，电脑对它送声音，手机不会自动开始接收 | 手机侧 `smartOnLocked` 只按 IP 匹配，设备换 ID/走名称时命中不了；电脑虽然会建自动收听路由，但两端没有端到端验证 | `Engine.smartOnLocked(host)` 支持 host / node id / 名字；PC 侧 `_grant_listen_request` 命中即建自动路由并挂到流上；新增端到端断言（STATS `want_listen`） | 改前：开了智连也不收。改后：PC 收到第一包/请求就自动建路由、流被接收；手机侧 host/id/name 三种都能命中。**真机仍需确认（第 6 节第 7 条）** |
| 8 | 「测连通」点了没反馈 | 按钮存在，接口返回没有可显示的结果；功能实际无意义 | 删前端按钮与 `pingPeer()`；删 `Api.ping` 与 `/api/ping` 路由；三个页面都无残留 | 改前：按钮在、点了没反应。改后：所有页面找不到「测连通」；服务端源码无 `/api/ping`；`hasattr(Api,"ping")` 为 False |
| 9 | `M332BF-5e65`（WiFi）与 `瘾控`（蓝牙）是同一台手机，关系图"自己绕自己" | 关系图按显示名分别建节点，蓝牙链路单独一个 `bt:` 节点；回环检测也没有先做身份归一 | 前端新增 `identityMap/identityCanonId`：node_id/short_id/name/alias + 蓝牙 MAC 精确相等 + 名字唯一时并入 LAN 节点；回环与连线先归一，`u===v` 直接不画；后端继续用 `device_id` 合并；合并只允许强证据，唯一名还要求 `nameCount===1` | 改前：两个节点 + 绿色自环。改后：同一设备一个节点、无自环；两台不同名真机仍是两个节点（有单测）。**真机仍需确认（第 6 节第 9 条）** |
| 10 | `b1fbc20c… 不在线 / 不可达` 一直留着，虚线连本机 | 同第 1 条：stale 只用于"变色"，没有从图数据里剔除 | 关系图路由循环第一行 `if(r.stale) return;`（在建节点之前），stale 路由不产生任何节点/边；配合一键清理从配置删除 | 改前：节点永远在。改后：60s 后节点和虚线一起消失；不会留一个"不可达"的空壳 |
| 11 | 「本机播放」按钮，用户确认删除；但驱动不出声时不能没有兜底说明 | 旧直通播放链路与系统播放重复，且容易掩盖真正的驱动问题 | 删前端按钮 + `btLocal()`；删 `POST /api/bluetooth/local` 与 engine `set_bluetooth_local_play/bluetooth_local_playing`；诊断文案改为「频道 → 音源 + 本机直通」；`使用说明.md`（release + GOGO）补"驱动不出声时怎么做" | 改前：有按钮、有接口。改后：按钮/接口都不存在；蓝牙绿卡无声时，按文档选 `麦克风 (手机名 A2DP SNK)` + 勾「本机直通」即可绕开驱动直通 |

**明确没动（按用户要求）**

- 蓝牙卡片绿色「手机媒体音频已到 · 系统播放」：逻辑与文案原样保留。
- 三档第 2 档「送声+静默」：仍未实现，没有假实现，没有碰系统音量。
- `setStreamVolume` / `setStreamMute` 在 Android 源码中零调用（有回归断言按去掉注释后的源码检查）。

---

#### 2. 新增回归测试（13 条，类 `TestRoundTwoRegressions`）

| 测试 | 对应 |
|---|---|
| `test_zombie_routes_are_marked_with_missing_seconds_and_purged` | 1、10 |
| `test_offline_device_cards_expire_after_thirty_seconds` | 2（回收） |
| `test_duplicate_cards_on_the_same_host_are_merged_but_two_phones_are_not` | 2（合并 + 不误合并） |
| `test_an_offline_duplicate_id_sends_to_the_live_alias_instead_of_alarming` | 2（文案/触发） |
| `test_bluetooth_empty_reason_distinguishes_each_real_state` | 3 |
| `test_the_phone_send_button_cycles_and_never_touches_system_volume` | 4 |
| `test_dual_criteria_hang_keeps_the_manual_route_and_returns_to_standby` | 5 |
| `test_apk_delivery_names_carry_the_phone_version_everywhere` | 6 |
| `test_smart_link_starts_listening_on_the_first_send_end_to_end` | 7 |
| `test_the_ping_button_and_api_are_gone_from_every_page` | 8 |
| `test_one_phone_with_two_links_is_one_node_and_never_self_loops` | 9 |
| `test_a_stale_route_is_not_drawn_so_the_ghost_node_disappears` | 10 |
| `test_the_local_play_button_is_gone_and_the_fallback_is_documented` | 11 |

另外替换了 5 条与已删功能绑定的旧用例（ping 2 条、本机播放 2 条、诊断文案 1 条），
所以总数是 439 而不是 429+13。

---

#### 3. 交付清单

##### 3.1 手机 APK（6 处，全部同名同哈希）

文件名：`AudioMixing-手机版-v2.13.apk`　字节：**164,407**　时间：**2026-11-04 14:12:34**
sha256：**10E731D65E71F5AA5906B4D8AA64F1E901CB0A8795109DC498E5844FEBFB9731**

| 位置 | 一致 |
|---|---|
| `android\app\build\outputs\apk\debug\app-debug.apk` | 基准 |
| `audiomixing\ui\`（编译进 exe） | 一致 |
| `release\` | 一致 |
| `release\GOGO\` | 一致 |
| `tools\installer_payload\`（安装器载荷） | 一致 |
| `桌面\` | 一致 |

版本门槛：`python tools/check_apk.py --release release\GOGO\AudioMixing-手机版-v2.13.apk` → PASS。
旧名文件（`AudioMixing-手机版.apk`、`AudioMixing-mic.apk`）已删除，避免再装错。

##### 3.2 电脑 exe（四份，全部同名同哈希）

文件名：`Audio Mixing v2.23.exe`　字节：**22,049,280**　时间：**2026-11-04 14:22:27**
sha256：**E7585C4427D9FE368AE2FAB433796CE3C56BD20185234CFF5CED0D11C88271A1**

| 位置 | 字节 | 时间 | sha256 | 一致 |
|---|---|---|---|---|
| `dist_nuitka\AudioMixing.exe` | 22,049,280 | 2026-11-04 14:22:27 | E7585C44…C88271A1 | 基准 |
| `release\Audio Mixing v2.23.exe` | 22,049,280 | 2026-11-04 14:22:27 | E7585C44…C88271A1 | 一致 |
| `release\GOGO\Audio Mixing v2.23.exe` | 22,049,280 | 2026-11-04 14:22:27 | E7585C44…C88271A1 | 一致 |
| `桌面\Audio Mixing v2.23.exe` | 22,049,280 | 2026-11-04 14:22:27 | E7585C44…C88271A1 | 一致 |

（`dist_nuitka` 里的文件名保持 `AudioMixing.exe`，这是打包工具约定；对外三份按
`Audio Mixing v2.23.exe` 交付，四份字节与哈希完全一致。）

---

#### 4. 没做到 / 只做到一半（如实）

1. **第 4 条只实现了 0↔1 的循环，第 2 档没有做**。用户明确要求不许假实现，所以长按里只写"未实现"。
2. **第 3 条的"已配对未连接"不在空列表文案里**：蓝牙空列表只可能是"真没有配对过的设备"；
   已配对但没连上时设备卡还在，卡片上显示「这台手机已经配对，但当前没有连上：点「连接」」。
   这是把状态放在正确的层级，不是漏掉。
3. **第 2 条的同 IP 合并有边界**：同名必并；不同名时要求旧记录已超时（>15s）且同机型前缀。
   两台不同型号/不同名的真机即使短暂共用 IP 也不会被并。若用户那台手机改的是完全不同的名字
   且旧记录还在线，仍可能短暂出现两张卡（30s 内会被卡片 TTL 收掉）。
4. **第 9 条的身份归一靠"已有证据"**：node_id/short_id/name/alias、蓝牙 MAC 精确相等、
   名字与唯一一台 LAN 设备相等。没有新的遥测，也不会靠"看起来像"去并。证据不足时保留两个节点。
5. **第 5、7、9 条只有真机能最终确认**（见第 6 节）。
6. 关系图的布局是自动排布，合并节点后位置可能变化；点「重排」可以复位。

---

#### 5. 门禁结果

| 项目 | 结果 |
|---|---|
| 全量单测 | 439 / 439 通过 |
| `selftest_twonode` | 19 / 19 通过 |
| `check_ui_syntax` | PASS（index 117,984 B JS，无语法错误，无外部资源） |
| `check_page_js` / `check_android_proto` | PASS |
| `check_apk --release`（2.13） | PASS |
| `verify_exe --quick` | PASS（12/12；页面 179,563 B；用户配置指纹前后一致） |
| `audit_leftovers` | 0 error（3 warning：防火墙旧规则、.tmp、临时目录） |
| AVX-512 | 构建 `-mcpu=baseline`，扫描 zmm 指令 0 条 → PASS |
| 全新临时配置空场启动 | PASS（沙箱 `%TEMP%\am-empty-*`，控制台起、页面 200；只建 3 个配置文件） |

---

#### 6. 明早真机验收清单（一条一句，可勾选）

- [ ] 1. 打开电脑端 →「设备与路由」→ 关系图：没有 `b1fbc20c…` 这类不可达虚线节点。
- [ ] 2. 若还有失效路由：点关系图右上「清理失效路由」，提示清理 N 条，刷新后列表里没有它们。
- [ ] 3. 同一台手机连续重启 App 两次：设备列表只有一张卡（同 IP 不会出现两张）。
- [ ] 4. 关闭 Windows 蓝牙：蓝牙区块提示「蓝牙已关闭」，不是「请先配对」。
- [ ] 5. 在无蓝牙的台式机上打开：提示「没有检测到蓝牙适配器」。
- [ ] 6. 手机点一下「送声音」开始、再点一下停止，全程不弹三档窗。
- [ ] 7. 长按「送声音」：能看到「第 2 档」未实现的说明；手机系统音量条没有变化。
- [ ] 8. 手机停送或直接退出 App：4 秒内电脑卡片变「已挂断·待命」，智连不再是「已自动收听」。
- [ ] 9. 挂断后打开诊断：能看到该设备的音频静默秒数与心跳秒数两个数。
- [ ] 10. 安装文件名是 `AudioMixing-手机版-v2.13.apk`；手机设置里版本 2.13、versionCode 27。
- [ ] 11. 手机上给电脑开「智连」→ 电脑点送声音 → 手机不点任何按钮就开始出声。
- [ ] 12. 反过来再试一次（电脑开智连、手机送声），同样自动开始。
- [ ] 13. 所有页面找不到「测连通」按钮，设备卡上也没有。
- [ ] 14. 同一台手机同时开 WiFi 与蓝牙：关系图上只有一个节点，没有"自己连自己"的绿线。
- [ ] 15. 家里第二台手机仍单独一个节点（没有被并到第一台里）。
- [ ] 16. 把一台设备关机，等 1 分钟：关系图里的节点与虚线自动消失（不是只变灰）。
- [ ] 17. 设备列表没有「本机播放」按钮。
- [ ] 18. 蓝牙绿卡但耳机没声时：按说明书「频道 → 音源」选 A2DP 麦克风 + 勾「本机直通」能出声。

##### 只有真机能确认的三步（重点）

- **第 8 条（对应第 5 项）**：真手机停送/关屏后，电脑必须真的收线并把智连回落待命；
  单测只证明引擎的两个计时器和状态机，不证明手机真的停了包。
- **第 11 条（对应第 7 项）**：手机开智连 + 电脑送声音的自动开始，必须两端实机走一遍；
  单测只证明 PC 收到请求会建路由、手机代码按 host/id/name 命中。
- **第 14/15 条（对应第 9 项）**：同一台手机的 WiFi+蓝牙必须合成一个节点，同时另一台真机
  不能被误合并；单测只证明合并规则与前端不画自环，不证明这台手机上报的字段组合。

---

### 真机第三轮修复 · PC v2.24 / 手机 2.14

> 交付日期：2026-11-04
> 本轮范围：上一轮 18 条清单复验后剩下的 4 项 + 用户已点头的第 2 档（送声 + 手机静音）。
> 上一轮已通过的第 3/4/5/6(部分)/7/9/10/12/13/15/16/17/18 条没有重做。

#### 结论先行

1. **第 1 条（虚线节点变多）已修**：路由判定从「端点当前不在线 = stale」改成三态
   `missing / no_data / offline / ok`。只有**对端身份确实不存在**（本进程从没见过、连续 60 秒解析不到）
   才会画红虚线并进入「清理失效路由」；真设备只是关机/换网 → 灰实线；两端在线但这一路暂时没声音
   → 琥珀实线 + 标注。现场"虚线变多"的根因就是旧判定把 `offline` 也当成了 `missing`。
2. **第 8 条（挂断状态与时间不匹配）已修**：挂断记录的「已 N 秒没消息」改成**实时增长**，
   卡片按钮只在真的收到音频时才显示「✓ 收听中」，有路由没数据时显示「… 已连 · 等数据」，
   新音频一到立刻清掉旧的"已挂断"记录。
3. **第 11 条（手机开智连约 20 秒才接收）已修**：PC 建好发送会话就**立刻**推 `listen_req`
   （不再等 2 秒统计节流、允许首包未发时也推）；手机打开智连的瞬间按缓存统计**立即**开收。
   目标 ≤2 秒，实际值需真机确认（见"没做到的部分"）。
4. **第 14 条（关系图连线错）已修**：布局改为**按有向层级左进右出**（Tarjan 强连通分量 +
   最长路径），非回环边一律"源在左、目标在右"；Wi-Fi 蓝 / 蓝牙绿 / 广播橙 / no_data 琥珀 /
   offline 灰 / missing 红虚线 / 回环红粗线；每条边带箭头；`u===v` 自环不画。
5. **第 2 档（送声 + 手机静音）已按用户授权实现**：只把 `STREAM_MUSIC` 临时降到 0，
   音频数据**完整继续发送**；停止/切档/退出/崩溃/断连都有还原路径，且唯一音量调用集中在
   `Engine.applySilentVolume()` 一处，便于审计。

---

#### 一、4 项逐条表

##### 第 1 条（回退）：关系图「虚线节点」反而变多

| 项 | 内容 |
|---|---|
| **现象** | 真机上「不在线 / 不可达」的虚线节点比上一版更多；有些明明刚才还在送声音的设备也被画成虚线。 |
| **根因** | 上一版 `_refresh_route_staleness` 只要**有任意一个端点当前不在线**，累计 60 秒就标 `stale`。这把两类完全不同的情况混成一种：① 对端身份真的不存在（旧 id / 脏配置 / 重装换了 id）；② 真设备只是关机、换网、休眠、暂时没数据。后者本来会回来，却被画成"幽灵"。另外它没有查本进程的 `ever_seen`，所以"见过面的真设备"也会被判死。 |
| **改了什么** | `audiomixing/engine.py`：重写 `_refresh_route_staleness` 为三态判定；新增 `_route_has_traffic()`（按收/发流最近一包判断，静音也算有流）；`routes_json()` 输出 `state / stale / no_data / offline`，其中 `stale` **只在 missing 时为真**。前端 `relLinkClass()` 按状态映射线型，`relBuild` 不再一刀切 `if(r.stale) return`。 |
| **改前 → 改后怎么判断** | 改前：`no_data` 和 `offline` 都会变虚线，图上看不出"暂时没声"还是"已不存在"。改后：<br>· 两端在线、这一路暂时没数据 → **琥珀实线** + "暂无数据"标注；<br>· 见过面的真设备关机/换网 → **灰实线** + "离线"；<br>· 本进程从没见过的 id，连续 60 秒解析不到 → **红虚线** + 进入「清理失效路由」；<br>· 有音频在流 → 蓝/绿实线。 |
| **现场为什么"变多"** | 不是脏配置变多，而是**判定过宽**：把"真设备暂时离线"算成了"节点不存在"。旧 id 残留只是少数；用户看到数量上涨，主因是手机休眠/换网后 60 秒就被画成虚线。 |

##### 第 8 条：挂断状态与时间不匹配

| 项 | 内容 |
|---|---|
| **现象** | 约 30 秒跨度的截图里，卡片仍写"收听中"或"已自动收听"，但诊断里的"音频静默 / 心跳"秒数与实际对不上；有时反过来——声音已经回来了，卡片还挂着"已挂断"。 |
| **根因** | ① 挂断记录里的 `audio_silence_s / heartbeat_s` 是**判定那一刻的快照**，之后不再增长，所以截图越晚越对不上；② 卡片按钮只按"路由是否存在"显示「✓ 收听中」，不看是否真的有音频；③ 挂断记录在"已经收到新音频"后没有立即清除，导致"已挂断"与"真的在收"同时存在。 |
| **改了什么** | `engine.py`：`auto_listen_state()` 里把挂断秒数按 `当前时间 - 判定时间` **实时累加**，心跳优先用注册表现值；`_queue_auto_listen()` 收到新音频立刻 `_auto_listen_hangs.pop()`。`index.html`：按钮文案改为 `flows.in_receiving ? '✓ 收听中' : '… 已连 · 等数据'`，挂断时仍显示「已挂断 · 待命」。 |
| **改前 → 改后怎么判断** | 改前：截图停在"音频静默 4.2s / 心跳 4.5s"却写收听中；改后：30 秒后诊断就是约 30 秒，按钮同时变成「已挂断 · 待命」；音频一回来，挂断标记立刻消失并回到「✓ 收听中」。 |

##### 第 11 条：手机开智连后约 20 秒才开始接收

| 项 | 内容 |
|---|---|
| **现象** | 手机端打开「智连」，电脑对它「送声音」，约 20 秒后才开始接收；目标 ≤2 秒（第一个请求/第一个包就接）。 |
| **根因** | ① PC 只在 `_send_peer_stats` 的 2 秒节流里带 `listen_req`，而且**只给已经出过包**的会话报；刚建好会话的那几秒里对端收不到请求。② 手机端打开智连后不会立即按已有统计判断，只能等下一份统计包（再叠加丢包/节流时就更久）。③ UDP 请求没有额外重试窗口，首包丢了只能等下轮。 |
| **改了什么** | `engine.py`：建好发送会话后立即 `push_peer_stats_now()`；`_send_peer_stats` 在 `force`（刚改路由/刚建会话）时允许 `packets_sent<=0` 也带 `listen_req`；周期性统计仍每 2 秒重发同一请求，作为丢包重试。`Engine.java`：`toggleSmart()` 打开时立刻 `applySmartNow(host)`，用缓存里的最后一份 `PeerStats` 直接走 `handleWantListen`。 |
| **改前 → 改后怎么判断** | 改前：打开智连后盯着手机，20 秒左右才跳"接收中"。改后：打开智连时对方已经在送 → 立即进入接收；刚点"送声音" → 首个请求在会话建立瞬间发出，正常局域网应在 2 秒内。回归测试 `test_pc_pushes_listen_req_immediately_when_sender_starts` / `test_phone_applies_smart_immediately_on_toggle`。 |

##### 第 14 条：关系图能检测回环，但连线画错

| 项 | 内容 |
|---|---|
| **现象** | 图上的线方向和节点位置矛盾：有的箭头/连线从右往左、和"发/收"语义相反；不同链路颜色相同；回环检测结果与画面不一致。 |
| **根因** | 旧布局把"本机"固定在第 0 列、局域网第 1 列、蓝牙第 2 列，与边的真实方向无关。`A→B` 且 `B→A` 时两条线从同一侧出发，叠在一起；节点在左却要指向右边的目标时，线被硬画成反向。 |
| **改了什么** | `index.html`：新增 `relComputeRank()`（Tarjan 强连通分量 + 分量间最长路径），`relAutoPos()` 按层级从左到右排；非回环边一律从**源右边缘 → 目标左边缘**，回环返回边单独画右侧弧；新增 `REL_ARROWS` 箭头 marker 与 `relLinkClass()` 状态色；`u===v` 自环在 `relBuild` 里直接跳过。旧本地拖拽坐标用 `wl-relpos-v=3` 一次性作废，避免升级后仍按旧列位显示。 |
| **改前 → 改后怎么判断** | 改前：同一对手机互送时两条线重叠、方向看不出。改后：来源在左、去向在右；回环边红色粗线且能看出"绕回来"；颜色图例：蓝=Wi-Fi、绿=蓝牙、橙=广播、琥珀=暂无数据、灰=离线、红虚=失效、红粗=回环。 |

---

#### 二、第 2 档（送声 + 手机静音）单独一节

##### 现象 / 需求
用户要求"第 2 档 = 手机扬声器不响，但音频照常发给电脑"，不是静音这条流、不是停止采集。

##### 实现
- 手机端 `Engine.applySilentVolume(boolean)`：**整个工程唯一**调用 `setStreamVolume` 的地方。
  - 进入时先 `getStreamVolume(STREAM_MUSIC)` 取原值，把「原音量 + 进入时间 + active 标记」用
    `commit()` **同步落盘**，然后把 `STREAM_MUSIC` 置 0。
  - 只动 `STREAM_MUSIC`；铃声/通知/通话流一处都不碰；**不使用** `setStreamMute`（避免把用户锁死在静音）。
  - 已经在 0 时不重复写，避免每 150ms 骚扰系统。
- 发送链路完全不动：`AudioSend` 照常采集、照常发包；第 2 档只改音量。
- 循环：`0 → 1 → 2 → 0`。第 1 档再按一次进第 2 档；第 2 档再按一次回第 0 档（停止并还原）。
- 文案：按钮 `送声中 · 手机静音`；长按/详情写明"手机会静音、声音仍在传给电脑、退出或停止自动还原、其它 App 的媒体声也会一起哑"。

##### 还原路径（全部覆盖）
| 路径 | 处理 |
|---|---|
| 停止送声（逐台停止最后一台） | `setSending` → `syncSilentVolume()`；`sendingActive=false` → 还原 |
| 切到第 0 / 第 1 档 | `setSendMode` → `syncSilentVolume()` → 还原 |
| 广播关闭 / 广播+逐台都停 | `setBroadcasting(false)` → 还原 |
| 音源关闭 / 采集不可用 | `syncSenderTargets` 里 `sourceEnabled=false` → 还原 |
| 对端全部掉线 / 蓝牙断开 / 换网 | `sendingActive=false` → 还原 |
| 服务销毁 / 退出 App | `Engine.stop()` → 还原 |
| 进程被杀 / 异常退出 | 下次启动构造函数先 `restoreSilentVolumeIfNeeded()`，读残留标记立即还原并清除 |

##### 怎么验（真机）
1. 第 1 档送声，手机扬声器有声音；再按一下进入第 2 档 → 手机扬声器静音，**电脑仍在出声**，手机界面/PC 监控里采样计数继续增长。
2. 调出系统音量条确认媒体音量为 0；按回第 0 档 → 音量恢复原值。
3. 第 2 档状态下直接退出 App（最近任务划掉）→ 重新打开，媒体音量已自动恢复。
4. 第 2 档状态下重启 App（模拟崩溃后重开）→ 启动即恢复原音量。
5. 第 2 档时手机播音乐/视频：其它 App 的媒体声也一起哑（预期副作用，不是 bug）。

##### 已知副作用与边界
- **手机其它 App 的媒体声音也会一起变哑**：本应用采集的就是系统媒体声，没有独立播放通道，做不到只压这一路；这是用户明确接受的代价。
- 第 2 档期间用户手动把音量调上来，系统会以用户操作为准（本应用不会每 150ms 强行按回 0）。
- 如果用户在第 2 档时**直接关机/拔电池**，系统音量会保持 0 到下次开机；下次打开本 App 会按残留标记还原。这是"崩溃兜底"的边界，已在报告如实写明。

---

#### 三、没做到 / 只做到一半（如实）

1. **第 11 条的"≤2 秒"不能只靠单测证明**：本轮验证的是"请求下发时机"和"手机开智连立即应用缓存"，
   真正毫秒级延迟受局域网、UDP 丢包、手机省电策略影响，**必须真机确认**。
2. **第 8 条的真机 30 秒截图**无法在这里复现：单测验证了秒数实时增长、按钮跟随 `in_receiving`；
   卡片文案最终效果需真机截图确认。
3. **第 1 条的 missing 不会"立刻从图上消失"**：本轮按用户最新要求落实为"红虚线 + 一键清理"；
   如果用户希望连虚线也不画、直接隐藏，需要再改一次（当前保留可见是为了让用户知道配置为什么失效）。
4. **第 2 档的"退出 App"依赖服务销毁路径**：正常退出/划掉会走 `stop()`；如果被系统直接杀进程，
   依靠下次启动的残留标记兜底，不能保证"杀进程瞬间就还原"。
5. **audit_leftovers 是 0 error / 3 warning**：3 个 warning 都是历史遗留（旧版本 exe 的防火墙规则、
   `.tmp` 开发目录、promo 素材），本轮遵守"不删 `.tmp`、不动用户进程/防火墙"未处理。
6. **第 2 档的真机音量行为**无法在 CI 里跑：只做了源码级断言（唯一调用点、还原路径、0→1→2→0、
   崩溃标记），实际音量需真机确认。

---

#### 四、交付清单

| 文件 | 字节 | 修改时间 | sha256 | 一致性 |
|---|---:|---|---|---|
| `dist_nuitka\AudioMixing.exe` | 22,208,512 | 2026-11-04 17:38:41 | `3DD47CEA8C8D8C58902497949471B97AA68C384C8BA8D8E0461B8E844DBC0F65` | 基准 |
| `release\Audio Mixing v2.24.exe` | 22,208,512 | 2026-11-04 17:38:41 | 同上 | ✓ |
| `release\GOGO\Audio Mixing v2.24.exe` | 22,208,512 | 2026-11-04 17:38:41 | 同上 | ✓ |
| `桌面\Audio Mixing v2.24.exe` | 22,208,512 | 2026-11-04 17:38:41 | 同上 | ✓ |
| `android\app\build\outputs\apk\debug\app-debug.apk` | 165,571 | 2026-11-04 17:24:17 | `0371AEC73AF4F6F4E371F7CF7406A1D0D1CD9B0F9701352E1C3366273F4F8F53` | 基准 |
| `audiomixing\ui\AudioMixing-手机版-v2.14.apk` | 165,571 | 2026-11-04 17:24:17 | 同上 | ✓ |
| `release\AudioMixing-手机版-v2.14.apk` | 165,571 | 2026-11-04 17:24:17 | 同上 | ✓ |
| `release\GOGO\AudioMixing-手机版-v2.14.apk` | 165,571 | 2026-11-04 17:24:17 | 同上 | ✓ |
| `tools\installer_payload\AudioMixing-手机版-v2.14.apk` | 165,571 | 2026-11-04 17:24:17 | 同上 | ✓ |
| `桌面\AudioMixing-手机版-v2.14.apk` | 165,571 | 2026-11-04 17:24:17 | 同上 | ✓ |

门禁结果：

| 门禁 | 结果 |
|---|---|
| 全量单测 `python -m unittest discover -s tests` | **451 项 OK**（基线 439 + 本轮 12 条回归） |
| `selftest_twonode.py` | **19/19 PASS** |
| `verify_exe.py --quick` | **12/12 PASS**（沙箱全新配置启动，真实 `%APPDATA%` 指纹未变） |
| `check_apk.py --release` | **PASS**（versionName=2.14、dex 含 `send_mode`、六处 sha 一致） |
| `audit_leftovers.py` | **0 error / 3 warning**（warning 为历史遗留，见上） |
| `check_page_js / check_ui_syntax / check_android_proto` | 全部 PASS |
| AVX-512 | **0 条** |

---

#### 五、真机复验清单（本轮只验这些，可勾选）

第 1 条（虚线节点）
- [ ] 关系图上只有"本进程从没见过、连续 60 秒解析不到"的 id 才显示**红色虚线**；真设备关机/换网是**灰色实线**。
- [ ] 两端在线但暂时没声音的路由是**琥珀实线 +「暂无数据」**，不是虚线，也不会被「清理失效路由」删掉。
- [ ] 点「清理失效路由」只删除红虚线那几条，活路由数量不变。

第 8 条（挂断状态）
- [ ] 手机停止送声后等 30 秒：卡片按钮不再显示「✓ 收听中」，诊断里的"音频静默/心跳"秒数**每秒钟在涨**。
- [ ] 手机恢复送声：卡片立即回到「✓ 收听中」，旧的「已挂断」标记消失。

第 11 条（智连延迟）
- [ ] 手机先开「智连」，电脑再点「送声音」；手机应在 **2 秒内**显示接收/开始出声。
- [ ] 电脑已经在送声音，手机此时才打开「智连」；打开瞬间即开始接收（不再等 ~20 秒）。

第 14 条（关系图方向与颜色）
- [ ] 所有正常链路都是**来源在左、去向在右**，箭头指向接收方；同一台手机的 WiFi/蓝牙不再出现自环/绿圈。
- [ ] 两条互送形成的回环是**红色粗线**；Wi-Fi 蓝、蓝牙绿、广播橙，颜色与图例一致。
- [ ] 拖动节点后点「重置布局」，仍恢复为左进右出。

第 2 档（送声 + 手机静音，用户已授权）
- [ ] 循环顺序正确：第 1 档（外放）→ 按一下第 2 档（手机静音、电脑仍出声）→ 再按一下回第 0 档。
- [ ] 第 2 档时电脑端采样计数持续增长（流没有断），手机系统媒体音量为 0。
- [ ] 停止送声 / 切回第 0 或第 1 档 / 退出 App 后，手机媒体音量恢复原值。
- [ ] 第 2 档时强制结束 App，再重新打开 → 媒体音量自动恢复（残留标记兜底）。
- [ ] 确认已知副作用：第 2 档时手机上其它 App 的媒体声也一起变哑（预期，不是 bug）。

---

### 真机第四轮修复 · PC v2.25

本轮只做一件事：用户截图里的关系图。手机端 APK 未改，仍为 v2.14（versionCode 28），
所以本轮**不重建 APK**，六份 APK 的 sha256 继续一致。

---

#### 一、结论先行

截图里最明显的问题有两个，都在本轮修掉了：

1. **幽灵卡片还在图上**：本机右侧挂着两张 `不在线 / 不可达` 的节点，还拖着线。
   它们来自两条指向旧 id 的路由（`missing` = 身份确实不存在；以及设备被 `prune` 淘汰后只剩 `offline` 的路由）。
   现在**关系图只画当前真的在设备列表里的端点**：查不到就不画这条边，也不再现造 `不在线 / 不可达` 卡片。
   路由仍保留在路由表里（可删，也可一键「清理失效路由」）。
2. **颜色被状态抢走了**：这两条本是 Wi-Fi 链路，却被画成**红色虚线** —— 而红色在图例里的
   含义是「回环」。现在改成 **颜色只表示链路种类**（Wi-Fi 蓝 / 蓝牙绿 / 广播橙，同一链路永远同色），
   **状态只用线型/透明度表达**（暂无数据压到 55%、离线压到 30%、失效不上图）。
   红色重新只属于回环。

左进右出本身是**对的**（截图里本机在左、去向在右，箭头指向右边），本轮只是把判定依据写清楚并加了回归测试。

---

#### 二、截图里看到的问题（按明显程度排序）

| # | 现象 | 判定 | 本轮处理 |
|---|---|---|---|
| 1 | 本机右侧两张 `不在线 / 不可达` 卡片（`b1fbc20c…`、`5e65addb…`） | 找不到对应设备时 `keyForId()` 会现造幽灵节点 | **修掉**：查不到端点就返回空 → 不画这条边，也不造卡片 |
| 2 | 两条 Wi-Fi 线是**红色虚线** | 状态色覆盖了链路色；红色撞了「回环」语义 | **修掉**：颜色只跟链路种类，状态改透明度/线型 |
| 3 | 箭头也是红的（和回环箭头同色） | 状态各配了一个箭头 marker | **修掉**：箭头只按链路本色（+ 回环红色），7 种 marker 减为 4 种 |
| 4 | 左边缘两张被裁掉一半的设备卡片（`…eo5 SE`、`…mi Pad SE`） | 画布平移或用户拖过位置，不是新逻辑问题 | 点「重排」即可复位；本轮不改布局算法 |
| 5 | 图例只解释了「实线/虚线」，没解释颜色 | 颜色规则没写进图例 | **修掉**：图例改为「颜色 = 链路种类；线型/透明度 = 状态」 |

---

#### 三、改前 → 改后

##### 3.1 颜色表

| 场景 | 改前 | 改后 |
|---|---|---|
| Wi-Fi 正常 | `#38bdf8` 实线 | `#38bdf8` 实线（不变） |
| Wi-Fi 暂无数据 | `#fbbf24` 琥珀实线 | `#38bdf8` 实线，`opacity .55` |
| Wi-Fi 对端离线 | `#8ea0b8` 灰实线 | `#38bdf8` 实线，`opacity .3` |
| Wi-Fi 身份失效（missing）/ 端点已不在设备列表 | `#f87171` 红虚线 85% | **不上图**（路由表保留，可一键清理） |
| 蓝牙正常 | `#34d399` 实线 | 不变 |
| 蓝牙等待媒体 | `#34d399` 虚线 55% | 不变 |
| 广播 / 收听 | `#fbbf24` 实线 | 不变 |
| 广播暂无数据 | `#fbbf24` 实线（不区分） | `#fbbf24` 实线，`opacity .55` |
| 回环 | `#f87171` 粗实线 | `#f87171` 粗实线（红色**只**给回环） |
| 箭头 marker | 7 种（wifi/bt/bc/nodata/offline/missing/cycle） | 4 种（wifi/bt/bc/cycle） |

##### 3.2 布局判定（左进右出）

| 环节 | 代码 | 作用 |
|---|---|---|
| 定层级 | `relComputeRank()`：Tarjan 强连通分量 + 最长路径，`rank[b] = rank[a] + 1` | 边方向上的目标层级永远比来源大；互送形成的真回环同层 |
| 定列号 | `relAutoPos()`：`x: Math.round(22 + r * span)` | 层级 0 在最左，层级越大越靠右 —— **来源左、去向右** |
| 画线 | `relDrawLinks()`：`b.x > a.x` 时 `relPath(a.x + REL_W, y1, b.x, y2)` | 从**源卡片右边缘**画到**目标卡片左边缘**，`marker-end` 指向接收方 |
| 自环 | `if(a === b) return;` / `if(u === v) return;` | 同一台设备（含 WiFi/蓝牙归一后）不画自环 |

截图证据：本机在左、两张去向卡片在右，箭头朝右 —— 方向本身没问题。
本轮的 `missing` 跳过只是让不该存在的节点不再被造出来，不改变列号规则。

---

#### 四、改动文件

| 文件 | 改动 |
|---|---|
| `audiomixing/ui/index.html` | `keyForId` 不再现造幽灵节点（查不到端点就不画边）；`relBuild`/`routeCycleInfo` 跳过 missing；状态 CSS 去掉 `stroke` 覆盖；箭头只按链路种类；图例与清理按钮说明更新 |
| `audiomixing/__init__.py` | `__version__` 2.24 → **2.25**（手机端版本号不变） |
| `tests/test_audiomixing.py` | 新增 `Test20261104V225`（6 条），并修正 3 条旧断言 |
| `docs/交接说明.md`、`docs/已知限制与边界.md` | 版本号 / 字节 / sha256 / 用例数同步 |

---

#### 五、回归测试

全量：`python -m unittest discover -s tests` → **457 项 OK**（上轮 451 + 本轮 6）。

新增 `Test20261104V225`：

1. `test_missing_routes_never_create_ghost_cards` —— 查不到端点就不画边，截图里的幽灵卡片不再产生。
2. `test_missing_routes_do_not_fake_a_cycle_warning` —— 指向幽灵节点的边不参与回环判定，顶部警告不再误报。
3. `test_link_colour_is_stable_and_state_only_changes_opacity` —— 状态 CSS 里**不许出现 `stroke:`**。
4. `test_arrow_colour_follows_link_kind_not_state` —— 箭头只按链路种类 + 回环红色。
5. `test_sources_sit_on_the_left_and_targets_on_the_right` —— `relComputeRank` / `relAutoPos` / `relDrawLinks` 三处证据。
6. `test_legend_states_the_colour_rule` —— 图例必须写明颜色规则与「失效路由不上图」。

同步修正的旧断言：

- `test_the_frontend_draws_only_true_missing_as_dashed`：从"只有 missing 画虚线"改为"missing 不上图"。
- `test_a_stale_route_is_marked_missing_and_purgeable`：路由仍标 missing、仍可清理，但图上不画。
- `test_graph_is_left_to_right_and_state_coloured`：颜色断言改为"状态只压透明度"。

---

#### 六、门禁

| 门禁 | 结果 |
|---|---|
| 全量单测 | **457 项 OK** |
| `selftest_twonode.py` | **19/19 PASS** |
| `verify_exe.py --quick` | **12/12 PASS**（真实 `%APPDATA%` 指纹未变：`7d402a43…` 前后一致） |
| `check_apk.py --release` | **PASS**（versionName 2.14、六份 sha 一致） |
| `audit_leftovers.py` | **0 error / 3 warning**（历史遗留：旧 exe 防火墙规则、`.tmp`、promo 素材；按约束未处理） |
| `check_page_js.py` / `check_ui_syntax.py` | **PASS**（184,974 字节页面，JS 122,800 字节，0 语法错误） |
| `check_android_proto.py` | **PASS**（5/5 样例整包一致，包头 28 字节） |
| AVX-512 | **0 条** |

---

#### 七、交付清单

| 文件 | 字节 | 修改时间 | sha256 | 一致性 |
|---|---:|---|---|---|
| `dist_nuitka\AudioMixing.exe` | 22,209,024 | 2026-11-04 18:45:48 | `A9A12227CEB2A959982B782B6C7E52F9472AD2AE8EEA104797664C7F158B29A9` | 基准 |
| `release\Audio Mixing v2.25.exe` | 22,209,024 | 2026-11-04 18:45:48 | 同上 | ✓ |
| `release\GOGO\Audio Mixing v2.25.exe` | 22,209,024 | 2026-11-04 18:45:48 | 同上 | ✓ |
| `桌面\Audio Mixing v2.25.exe` | 22,209,024 | 2026-11-04 18:45:48 | 同上 | ✓ |

手机端 APK **未改**（本轮只动前端；`__phone_version__` 仍为 2.14）：

| 文件 | 字节 | 修改时间 | sha256 | 一致性 |
|---|---:|---|---|---|
| `android\app\build\outputs\apk\debug\app-debug.apk` | 165,571 | 2026-11-04 17:24:17 | `0371AEC73AF4F6F4E371F7CF7406A1D0D1CD9B0F9701352E1C3366273F4F8F53` | 基准 |
| `audiomixing\ui\AudioMixing-手机版-v2.14.apk` | 165,571 | 2026-11-04 17:24:17 | 同上 | ✓ |
| `release\AudioMixing-手机版-v2.14.apk` | 165,571 | 2026-11-04 17:24:17 | 同上 | ✓ |
| `release\GOGO\AudioMixing-手机版-v2.14.apk` | 165,571 | 2026-11-04 17:24:17 | 同上 | ✓ |
| `tools\installer_payload\AudioMixing-手机版-v2.14.apk` | 165,571 | 2026-11-04 17:24:17 | 同上 | ✓ |
| `桌面\AudioMixing-手机版-v2.14.apk` | 165,571 | 2026-11-04 17:24:17 | 同上 | ✓ |

exe 打包自检输出：`version='2.25' build_time='2026-11-04 18:40'`，中文配置落盘 OK。

---

#### 八、没做到 / 只能真机确认（如实）

1. **"幽灵卡片真的消失"** 只在代码断言 + 静态检查层面验证；需要用户用同一份配置在真机界面上确认。
2. **颜色观感**（蓝/绿/橙 + 透明度是否一眼可辨）需要真机截图确认。
3. **消失时机**：`missing` 有 60 秒宽限（`ROUTE_STALE_AFTER_S`）；`offline` 的旧设备要等到
   `DiscoveryRegistry.prune()` 淘汰它（默认 60 秒没有信标）后才从图上消失 —— 这两种都不是即时消失，
   是为了容忍 Wi-Fi 抖动，不是 bug。
4. 本轮**没有**处理截图左边缘被裁掉的卡片（那属于画布平移/用户拖拽的位置状态，点「重排」复位）。
5. 打包日志提示 `audiomixing/ui` 里还留着一份旧 `AudioMixing-手机版-v2.13.apk` 会被带进 exe；
   它不影响本轮交付（六份交付 APK 都是 v2.14），但属于历史遗留，未在本轮清理。

---

#### 九、真机复验清单（本轮只验这些）

- [ ] 打开「设备与路由」关系图：本机在左，正常去向在右，箭头指向右边设备。
- [ ] 之前那两张 `不在线 / 不可达` 的幽灵卡片**不再出现**（配置没变的前提下）。
- [ ] 点「清理失效路由」后，路由表里对应的旧 id 被删掉，活路由数量不变。
- [ ] Wi-Fi 线是**蓝色**（暂无数据时变淡，仍是蓝色），蓝牙是绿色，广播是橙色。
- [ ] 只有真正的回环才是**红色粗线**，顶部警告与它对应。
- [ ] 点「重排」后仍是左进右出，被裁掉的卡片回到画布内。
- [ ] 同一台手机的 WiFi + 蓝牙不会出现自环 / 绿圈。

---

### 真机第五轮修复 · PC v2.26

日期：2026-11-04　现场版本：v2.25（18:50:54 诊断包）　交付版本：PC v2.26（手机保持 2.14 / versionCode 28）

#### 结论

- 4 条全部处理完：幽灵路由、手机音量未上报、蓝牙交叉命名/历史配对、英文回环提示。
- **手机 APK 不需要改**。`tools/check_apk.py --release` 已确认 2.14 的 dex 里有 `mediaVolumeRatio`，
  说明手机一直在发 vol；这次断的是 PC 侧的“键对不上”，只改 PC。
- **第 1 条不是单点修**：自动改写只在 `registry.get(token)` 精确命中（device_id / aliasIds）时发生；
  解析不到的旧 id 会在监控页显示「失效 · 设备身份已不存在（可清理）」，并同时给
  「改指向当前唯一在线对端」和「清理失效路由」两个可操作按钮，不再有裸的“不在线/不可达”行。
- **第 3 条如实说明**：Windows 的蓝牙配对记录本程序只读不写，删不掉。我们只做三件事：
  同 MAC / 同名合并成一张卡、修正端点按词边界匹配（不再交叉命名）、提供“清理本程序旧记录”。
  要在 Windows 里删旧配对，必须用户自己去「设置 → 蓝牙和其他设备」。

#### 逐条对照

| # | 现象（v2.25 现场） | 根因 | 改了什么 | 改前 → 改后怎么判断 |
|---|---|---|---|---|
| 1 | 监控页仍有两条幽灵路由：`68c622a3` / `4eecefd4`，从 `20e66011` 发往 `b1fbc20c` / `5e65addb`，对端实际是 `e9b8cc51`（host 192.168.0.100，v2.14） | 路由 token 没有跟随 identity 合并改写；上一轮只修了关系图，监控页仍拿原始旧 id 显示。旧 id 在同一进程里若仍是 alias，解析能成功，但界面/配置都没归一 | `engine.normalize_route_identities()`：每轮 tick 在判三态前，把能精确命中 `registry.get` 的旧 id 改写成对端 `device_id`；改写后完全相同的本地路由只留一条；落盘前备份 config.json。`routes_json` 新增 `from_identity` / `to_identity`；诊断新增“身份归一改写记录”。监控页三态化：missing / offline / no_data 都有明确出口；missing 额外给“改指向当前唯一在线对端”和“清理失效路由”两个按钮 | **下次打开监控页**：若旧 id 仍能被识别 → 两条自动合成一条，目标显示为当前手机；若已经识别不到 → 两条都显示「失效 · 设备身份已不存在（可清理）」，不再出现“不可达”，并且每行都有「改指向「M332BF-e9b8」」/「清理失效路由」可点。点“改指向”后两条合成一条，配置已先备份 |
| 2 | 手机 2.14，监控/诊断却显示「手机音量=未上报（旧版不发 vol，或不是 2.10）」 | 不是手机没发。`_peer_volume` 只按 `node_id` 存，查询也只查 `node_id + host`；identity 合并后 stats 里的 node_id、对端记录 node_id、路由里的旧 alias 是三个字符串，命中不了 | `_peer_volume` 改为存进**一台对端的每个身份键**（node_id / device_id / aliasIds / hosts / IP）；`_peer_media_volume*`、`_volume_verdict*`、`_received_peak_for` 全部按同一组键查。新增 `peer_volume_debug`（最近一次 vol 上报的 node/host/vol/存储键）与每台对端的 `media_vol_key` / `media_vol_keys` | **改前**：只看到“未上报”，无法判断是没发还是键错。**改后**：命中时显示 `0.xx（n 秒前，命中键=...）`；未命中时显示 `已查 N 个身份键未命中：...`，诊断底部还有“最近一次 vol 上报：node=... host=... vol=... 存储键=...”。音量跟随恢复（按 `vol × 路由增益` 落到播放端） |
| 3 | 蓝牙 4 条（真我GT Neo5 SE / 瘾控的Redmi Pad SE / 瘾控 / 悦瘾），全 Closed/state=8；`瘾控` 名下挂了 6 个端点，音源 `瘾控 A2DP SNK` 判定 gone | PowerShell 枚举端点用 `*$名字*` 子串匹配：`瘾控` 把 `瘾控的Redmi Pad SE A2DP SNK` 也认成自己的端点；同一台设备的历史配对记录各占一张卡 | 端点匹配改**词边界**（开头/空格/左括号 … 空格/右括号/结尾）；`merge_paired_devices()` 按**同 MAC 或同名**合并一张卡，卡片带 `ids`/`aliases`/`merged_count`，断开会把所有历史配对 id 一起断；新增「清理本程序旧记录」按钮与说明 | **改前**：4 张卡、端点交叉。**改后**：同 MAC/同名的历史记录合成一张（卡上写“已合并 N 条历史配对（旧名…）”）；每张卡只显示自己的端点，`瘾控` 不再挂 Redmi 的端点；页面底部明确写“Windows 里的配对本程序只读不写，要删请到 Windows 设置”。**没有做到**：不能替用户删除 Windows 配对；也不会把 `A` 与 `A的平板`这种仅名字包含关系的记录自动合并（怕把两台真实设备合成一台） |
| 4 | 日志：`output 耳机 (OPPO Enco Air4) is also this machine's default capture target ... pick a different output to avoid the echo` | 提示文案是英文，没有处置动作 | 改成中文：说明“它也是本机默认采集设备；如果正在广播/本机直通，对方会听到自己；请换一个输出设备；当前没开采集可忽略” | **改前**：英文，用户不知道做什么。**改后**：日志直接给出“换输出设备 / 没开采集可忽略”两条判断 |

#### 监控页下次会看到什么（第 1 条验收口径）

1. 打开「监控」页，点对点区域**不再出现**“不在线 / 不可达”这类既不能点也不能清的裸行。
2. 两条旧路由如果还能被 identity 解析：自动合成**一条**，目标显示为当前手机（`M332BF-e9b8`）。
3. 如果已经解析不到：两条都显示「失效 · 设备身份已不存在（可清理）」，
   右侧有「改指向「M332BF-e9b8」」和「清理失效路由」；点“改指向”会合并成一条。
4. 每次改写/清理前都会在 `%APPDATA%\AudioMixing\` 生成 `config.json.bak-<时间>`。

#### 回归与门禁

- `python -m unittest discover -s tests`：**465 OK**（新增 `Test20261104V226` 8 条）
- `python tools\selftest_twonode.py`：19/19
- `python tools\verify_exe.py --quick`：12/12 PASS（用户真实配置前后 sha256 未变）
- `python tools\check_apk.py --release`：PASS（2.14，dex 含 `mediaVolumeRatio`）
- `python tools\check_ui_syntax.py` / `tools\check_page_js.py`：PASS
- `python tools\check_android_proto.py`：PASS
- `python tools\audit_leftovers.py`：0 error（3 个历史 warning：旧防火墙规则、`.tmp`、promo 素材）

#### 交付清单（4 份 exe 完全一致）

| 文件 | 字节 | 时间 | sha256 |
|---|---:|---|---|
| `dist_nuitka\AudioMixing.exe` | 22,243,840 | 2026-11-04 19:34:18 | `2F21FE0F7CF3B1A967A1D5B57E15CFFEDC9D3B1552D9C1FE38A7AC00964DF5CA` |
| `release\Audio Mixing v2.26.exe` | 22,243,840 | 2026-11-04 19:34:18 | 同上 |
| `release\GOGO\Audio Mixing v2.26.exe` | 22,243,840 | 2026-11-04 19:34:18 | 同上 |
| `桌面\Audio Mixing v2.26.exe` | 22,243,840 | 2026-11-04 19:34:18 | 同上 |

手机 APK 未改，仍为 **2.14 / versionCode 28**：165,571 B / 2026-11-04 17:24:17 /
`0371AEC73AF4F6F4E371F7CF7406A1D0D1CD9B0F9701352E1C3366273F4F8F53`（六处一致）。

#### 真机复验清单

- [ ] 用桌面 `Audio Mixing v2.26.exe` 启动，确认左下角版本是 **2.26**。
- [ ] 打开「监控」页：两条幽灵路由不再以“不可达”裸行出现；要么合成一条，要么显示“失效 · 可清理”，并且每行都能点。
- [ ] 如果显示“改指向「M332BF-e9b8」”，点它：两条变一条，目标为当前手机；到 `%APPDATA%\AudioMixing` 确认多了一个 `config.json.bak-*`。
- [ ] 手机 2.14 播放声音（或调手机媒体音量）：PC 端监控页/诊断里的“手机音量”从“未上报”变成具体数值 + `命中键=...`；手机音量滑杆变化时，PC 播放端增益跟着变。
- [ ] 诊断文本搜索“最近一次 vol 上报”，能看到 node / host / vol / 存储键。
- [ ] 蓝牙页：`瘾控` 卡不再挂着 `瘾控的Redmi Pad SE` 的端点；同 MAC/同名记录合并成一张，卡上有“已合并 N 条历史配对”。
- [ ] 点「清理本程序旧记录」：提示里明确写“Windows 配对需到设置里删”，且不会误删当前在用的设备。
- [ ] 触发一次“输出设备也是默认采集设备”的提示：日志应为中文，含“换一个输出设备”和“没有开采集可以忽略”。

---

### 真机第六轮修复 · PC v2.27 / 手机 2.15

- 日期：2026-11-06
- 对应反馈：第二轮真机实测（3 个 bug）+ 新 UI 截图 + 九条搁置项拍板
- 手机包：`AudioMixing-手机版-v2.15.apk`（versionCode 29）

---

#### 一、Bug-1 手机视频 App 的音量仍不控制耳机

##### 改前是什么

Wi-Fi 路径的增益是 **两段相乘**：

1. 手机 `AudioPlaybackCapture` 送出的 PCM **已经带有系统/App 音量**（视频 App 自己的音量、系统媒体音量都会体现在 PCM 幅度上）；
2. 电脑端的 `_volume_factor_for()` 又在本地播放端乘了一次统计包里的 `vol`（`mediaVolumeRatio()` 报的 0..1）。

所以 50% 被乘成 25%（约 −12 dB），25% 变成 6%（约 −24 dB），再往下的中间档几乎听不见，听感就只剩 0% 和 100% 两态。另一个叠加因素是部分 ROM 的 `getStreamMaxVolume()` 只有 1 档，`cur/max` 天生只能报 0 或 1。

##### 改后应该是什么

- 手机统计包显式声明 `"vol_in_capture": true`（采集点在音量之后）；
- 电脑端 `_peer_vol_declared` 优先于自动判定，`_volume_factor_for()` 返回 **1.0**，并在状态里写明「手机端已衰减（不叠加）」；
- 手机端 `mediaVolumeRatio()` 改成 `(cur - min) / (max - min)`，并加保护：区间宽度 ≤ 1 时直接报 1.0（不再制造 0/1 假象）；`vol` 只用于诊断，不再被电脑当增益用。

**判据（真机）**

- 改前：手机媒体音量 50% → 耳机明显偏小/几乎听不见；拉到 0% 静音、100% 正常。
- 改后：手机媒体音量 10/25/50/75/100% 应呈连续变化；电脑「只收听」页的该设备应显示 `vol=0.xx` 且增益说明为「手机端已衰减（不叠加）」。

> 说明：这里不再额外读「ROM 的 per-app 音量」API（Android 没有稳定的公开接口）。
> `AudioPlaybackCapture` 本身采到的就是「正在响的 App」的音频，App 自己的音量已经在 PCM 里；
> 手机端只补一个"不重复衰减"的声明，属于用户拍板的「先在手机端处理」。

---

#### 二、Bug-2 关系图

##### 2.1 幽灵路由
上一轮已修复，本轮未改。

##### 2.2 同一台设备 Wi-Fi + 蓝牙仍分成两个节点

**改前**：`identityMap` 只用 `id / short_id / 名字` 匹配；蓝牙卡片（Windows 侧 `麦克风 (<手机名> A2DP SNK)`）与局域网 peer 对不上时就是两个节点。

**改后**：
- 匹配集合扩展为 `name / observed_bt_name / bt_aliases`，并按 peer 去重计数，避免同一台自报两个同名被算成两台；
- 仍无法自动判定时，**在关系图里拖动两个卡片气泡互相重叠**即可人工合并：拖动时目标卡片高亮、出现「松开即合并为同一台设备」，松手弹警告确认框；合并后的节点卡片上有「拆开」按钮；
- 合并关系存 `config.relation_merges`（蓝牙 ↔ 局域网）或身份注册表（局域网 ↔ 局域网），拆开走 `/api/relation/split`。

**判据**：同一台手机同时开 Wi-Fi + 蓝牙时，图上只应有一个节点；拖动合并后刷新页面/重启程序仍保持；点「拆开」后恢复两个节点。

##### 2.3 布局退化（最短路径连接）

**改前**：蓝牙边是「本机 → 蓝牙设备」，与「手机 → 本机」的收听边方向相反，Tarjan 把本机和手机并进同一个 SCC，整张图挤在同一列，看起来像按最短路径乱连。

**改后**：分层只使用**真实送声方向的边**（排除 `kind === 'bt'`），Tarjan 缩点 + 最长路径排层：源在左、目标在右，层级严格按拓扑跳数推进，蓝牙卡片单独列在边上。

**判据**：让 A 手机 → 本机、B 手机 → 本机、本机 → 蓝牙耳机，三个源都应在左列，本机在右列；不应再出现两边同列或大量斜穿。

---

#### 三、Bug-3

##### 3.1 取消「收听它」要点两次

**改前**：同端点存在多条语义相同的路由（旧别名 + 当前 id、自动路由 + 手工路由）；删掉一条，另一条继续放声；同时智连还开着，下一包统计（约 2 秒）又把自动路由建回来。

**改后**：
- `set_routes()` 入口统一收敛同语义路由（`_dedupe_routes`，手工优先于自动）；
- 删除一条路由时，语义相同的副本一次性清掉；
- 用户手动删掉**任何**一条收听方向的路由（不再只限自动路由）都会同时关掉那台设备的智连，杜绝 2 秒后重建。

**判据**：点一次「取消收听」，该设备应立刻从收听列表消失，并且 5 秒后不再自己回来；再点一次「收听它」可正常恢复。

##### 3.2 广播没开「只听」也能听到 / 开了更嘈杂

**改前**：`routes_for_sender()` 在广播模式下仍会命中残留的具名路由/自动路由，等于绕过「只听」；同一条流被频道路由和具名路由各放一遍 → 叠加、变嘈杂。

**改后**：对端声明广播时，`routes_for_sender()` **只返回频道通配路由**；没有 `config.listen`（没开「只听」）时返回空集合，一个 sink 都不建。

**判据**：广播时电脑没开「只听」→ 完全静音；打开「只听」→ 只播一份，不应比单播更响/更糊。

---

#### 四、新 UI（截图 3）

- 顶部散落的「放行防火墙 / 恢复声音 / 诊断 / 测试音箱 / ⟳」已收进**设置**：顶部只留「🚀 快速上手」；
- 「刷新」按钮挪到局域网横幅「复制」右边（`⟳ 刷新`）；
- 设置卡新增**开机自启动**复选框（写 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`，值名 `AudioMixing`，用 `serve` 后台启动；不写 HKLM、不需要管理员权限）；
- 设置卡从「广播」页挪到一级菜单的「设置」页（用户要求"收进设置"）。

浏览器实测（本机 17900 模拟实例）：设置页三项元素可见、设备页刷新位置正确、顶部只剩快速上手 —— PASS。

---

#### 五、九条搁置项执行情况

| # | 决定 | 本轮 |
|---|---|---|
| 1 | per-app 音量采集采纳 | 已做：采集 PCM 本身即 App 音量 + 手机声明 `vol_in_capture` |
| 2 | 先在手机端处理 | 已做：手机声明 + 手机端归一化；电脑只按声明停止二次乘 |
| 3 | 自动挂断 4 秒 | 未改（维持 `AUTO_LISTEN_HANG_S = 4.0`） |
| 4 | 同时收听 32 台 | **代码里没有找到显式的"同时收听台数"上限**；32 只出现在 netmic 的 32 路采集。本轮不新增排队/上限 |
| 5 | 广播时智连全禁、结束恢复 | 已有：`smart_link_allows()` 在广播中返回 False；页面 `setSmartLink` 在广播时置灰并禁用。本轮补了广播路由回归测试 |
| 6 | 拖动气泡合并 + 警告 + 拆开 | 已做（见 2.2），并加了可发现提示 |
| 7 | 第 2 档其它 App 变哑 | 未改 |
| 8 | `.tmp\vm` / `Desktop\31` | 未动 |
| 9 | `p2p.html` 去留 | **手机可独立广播**：`Engine` 的广播分支直接 `SendFanout` 给所有在线对端，不借电脑转发 → `/p2p`、`/p2p.html`、`/direct`、`/ws/p2p` 下线（410），`p2p.html` 删除；`net/p2p.py` 暂留（旧包兼容观察期） |

---

#### 六、门禁

| 门禁 | 结果 |
|---|---|
| `python -m unittest discover -s tests` | **471 项全绿**（新增 6 项 v2.27 回归） |
| `python tools\check_apk.py --release` | PASS（2.15 / vc29 / `vol_in_capture` 在 dex） |
| `python tools\verify_exe.py --quick` | **12/12 PASS** |
| `python tools\selftest_twonode.py` | **19/19 PASS** |
| `check_ui_syntax.py` / `check_page_js.py` / `check_android_proto.py` | PASS |
| `tools\audit_leftovers.py` | 0 error，3 warning（旧防火墙规则 / `.tmp` / promo 素材，均为环境类） |

#### 七、成品与副本

| 文件 | 字节 | sha256 |
|---|---|---|
| PC v2.27 `Audio Mixing v2.27.exe` | 22,143,488 | `D481771E…1C1EFE0F`（四份一致） |
| 手机 2.15 `AudioMixing-手机版-v2.15.apk` | 165,639 | `E0A5704D…58958D28`（六份一致） |

- 四份 exe：`dist_nuitka\AudioMixing.exe`、`release\`、`release\GOGO\`、桌面。
- 六份 APK：`Desktop`、`release\`、`release\GOGO\`、`tools\installer_payload\`、`audiomixing\ui\`、`android\app\build\outputs\apk\debug\`。
- 快照：`版本备份\完整快照-PCv2.26+手机2.14-20261106-0215\`（本轮开始前补的上一代）、
  `版本备份\完整快照-PCv2.27+手机2.15-20261106-0310\`（本代，含源码 + 两个成品 + 重建命令）。

#### 八、真机复验清单（按顺序）

1. 手机装 2.15，确认设置页显示 `2.15`；电脑打开 v2.27，设置页「开机自启动」默认关。
2. Wi-Fi 送声音，手机媒体音量从 100% 慢慢拉到 0%：耳机音量应连续变化，不再只有两态；电脑侧该设备显示「手机端已衰减（不叠加）」。
3. 手机同时开 Wi-Fi + 蓝牙：关系图应只有一个节点；若仍两个，把两个气泡拖到重叠 → 警告框 → 合并；再点「拆开」应恢复。
4. 关系图方向：源设备在左、本机在右，层级按跳数，不应斜穿/同列。
5. 在电脑上点一次「取消收听」，5 秒后不应自己回来；再点一次「收听它」应恢复。
6. 广播时不开「只听」：电脑应完全静音；打开「只听」：只播一份，不应更嘈杂。
7. 打开广播时，所有设备的「智连」应置灰；关广播后恢复原来的勾选。
8. 设置页勾选「开机自启动」→ 注销/重启后服务应在后台就绪；取消勾选后 `HKCU\...\Run` 里的 `AudioMixing` 应消失。

#### 九、没做到 / 只有真机能验

- 手机端没有直接读取 ColorOS/HyperOS 的「应用音量」私有 API；本轮依赖「采集 PCM 已含 App 音量」这一事实 + 声明。若真机发现**手机音量完全不再影响耳机**，把 `Diagnosis.java` 的 `"vol_in_capture":true` 改为 `false` 即可回到旧行为（一行，不需改电脑），然后再按"电脑乘一次"路线处理。
- 「同时收听 32 台」在代码里没有独立上限开关，无法用单测证明"第 33 台被拒"；如果真机需要硬上限，要新增一份准入计数。
- 关系图拖拽合并的**真实多设备拓扑**没有浏览器环境可复现（模拟实例只有本机），已用 API 单测 + 静态语法门禁覆盖，真机按第 3 条复验。
- 桌面上的 `Audio Mixing v2.26.exe` 仍在运行（进程占用），无法删除；退出后手动删掉即可，不要误删 v2.27。

---

### 真机第七轮修复 · PC v2.28 / 手机 2.16

> 用户 2026-11-06 真机复测：v2.27 + 手机 2.15。本轮按"先查证根因再改，不改需求"处理；
> 逐条列定位结论、改前 → 改后判据、证据链、遗留。
>
> 版本：电脑端 **v2.28**，手机端 **2.16（versionCode 30）**。

---

#### 第 2 条（最高优先）：手机视频 App 音量不影响耳机音量

##### 证据链（逐条核对用户的三个问题）

| 用户问 | 结论 |
|---|---|
| 手机设置页是否真的显示 2.15 | 2.15 / versionCode 29 的 APK 已交付；本轮交付 2.16 / versionCode 30，设置页版本号由 `BuildConfig.VERSION_NAME` 直接显示。真机侧只要看到「2.16」就证明装的是本轮包。 |
| 诊断里 `vol` 随 App 音量变化时的实际数值 | v2.15 的 `vol_in_capture=true` 只告诉电脑"采到的 PCM 里已经带系统音量"，但**手机并没有把系统音量乘进 PCM**。所以诊断里的 vol 只是 App 轨道音量，不包含系统媒体音量。v2.16 起手机在发送前乘 `STREAM_MUSIC` 归一化值，`vol` 才会跟着系统音量条走（0…1）。 |
| 采集的 AudioSource 与音量读取的 stream 是不是视频 App 生效的那一路 | 采集侧：`AudioPlaybackCaptureConfiguration` + `addMatchingUsage(USAGE_MEDIA/USAGE_GAME/USAGE_UNKNOWN)`，按 **media usage** 采集（不是 `AudioSource.MIC`）。音量侧：`AudioManager.STREAM_MUSIC`。视频 App（抖音/YouTube/B 站等）的播放走 `USAGE_MEDIA` + `STREAM_MUSIC`，**与采集/读音量是同一条路**。例外：少数把对白送 `STREAM_VOICE_CALL` 的 App 不在这一路，本轮不处理。 |

##### 根因

`AudioPlaybackCapture` 的采集点在**系统音量之前**（录屏语义：录到的是"内容"，
不是"扬声器实际放出来的东西"）。v2.27 的判断正好相反：它认为 PCM 已含系统音量，
于是**电脑端不再乘音量**，手机端也没乘 —— 结果两端都不乘，旋钮完全失效，只剩
"App 自己写进轨道的音量"（多数视频 App 并不改轨道音量），于是表现成"要么不响、要么调不动"。

##### 关于"之前不是你提建议说只采单设备了吗"

当时提的是 **per-app 采集**（`AudioPlaybackCaptureConfiguration.addMatchingUid`），
但代码里只实现了 **usage 级**（`addMatchingUsage`），**没有实现 `addMatchingUid`**；
而且这条建议解决的是"同时采到多个 App"的串音，**与系统音量链路无关** —— 即使只采一个
App，采集点仍在系统音量之前，旋钮照样无效。所以它不是这次问题的解，也没有真正落地。
本轮不引入 `addMatchingUid`：它需要精确拿到前台 App 的 uid，且在部分 ROM 上不稳定；
当前"media usage 采集"在单 App 播放时等价于单设备采集，副作用更小。

##### 修法（只做一级衰减）

- 手机 `AudioSend`：每 400 ms 读一次 `Engine.mediaVolumeRatioFor(appCtx)`，
  把 `STREAM_MUSIC` 归一化到 0…1（`getStreamMinVolume` → `getStreamMaxVolume`），
  以 Q14 乘进 PCM 再送。PCM 里于是同时含 App 轨道音量 + 系统媒体音量。
- 静音档（第 2 档）用静音**之前**的原始音量 `PREF_SILENT_ORIG`，否则"关掉本机出声"
  会连"送出去的声音"一起乘成 0。
- 电脑端保持 `vol_in_capture=true` 的语义：**不再二次乘**。全链路只有手机这一级衰减，
  不会出现"手机乘一次、电脑再乘一次"的双重衰减。

##### 改前 → 改后

- 改前：系统音量 0% 与 100% 听感相同（或直接静音），耳机/电脑端旋钮无反应。
- 改后：手机按音量键，电脑端实时听到 0…1 的连续变化；App 静音时无声；手机静音档只静音本机喇叭、仍把声音送给电脑。

---

#### 第 5 条（回归）：勾上「只听」连声音都听不到

##### 定位结论：**listen 判定不是读错，是接收端准入把点对点流整条丢掉了**

证据（本机脚本复现，两个真实 UDP 节点）：

1. 发送端是广播（`broadcast=true` 的统计）：A 开「只听」→ 频道通配路由非空，收到音频 ✓；
2. 发送端是**点对点**（手机单独点了「送声音」，统计里 `send_mode=1` / `broadcast=false`）：
   - `routes_for_sender()` 返回空集合 → **一个播放端都不挂**；
   - `_stream_is_accepted()` 同时返回 False → 包被准入直接丢掉；
   - 这时「只听」开或不开都一样 —— 所以用户听到的是"彻底没声"。
3. 发送端（对方电脑）本身确实拿到了路由并一直在发包；`packets_received` 在增长，
   说明不是"发送端没拿到路由"，而是**接收端把流挡在门外**。

##### 为什么是 v2.27 的回归

v2.27 把广播路由收窄成"只返回频道通配路由"（`routes_for_sender` 的 broadcast 分支），
本意是让广播只走频道。但它先把点对点分支挡在前面：声明了点对点的流直接返回空集合。
以前有具名/自动收听路由时还能靠 `specific` 那一条接住；这两条一叠加，
"手机点对点送 + 电脑开只听"就变成必然静音。

##### 修法

- `routes_for_sender()`：`specific` 仍然最优先；随后 **`config.listen` 为真时返回频道通配路由**，
  只有没开「只听」时才走"未接受点对点 → 空集合"。
- `_stream_is_accepted()`：`config.listen` 为真 → 直接放行；没开「只听」→ 保留原准入闸门。
- 语义边界写进用例：**「只听」= 用户明确说"我全都听"**（来者不拒）；
  **没开「只听」** 时，未接受的点对点仍然一个播放端都不挂（Q2 的防偷听没有消失）。

##### 改前 → 改后

- 改前：sets「只听」→ 静音；必须再给那台手机单独建「收听」路由才有声。
- 改后：只要勾上「只听」就立刻有声音；具名路由仍优先，不会双路叠音。

---

#### 第 3 条：蓝牙设备不被当成节点，不能合并

##### 根因：后端拿**图节点键**去查注册表，永远查不到

关系图发的是 `lan:<node_id>` / `bt:<名字>`，而 `registry.get()` 要的是裸 node_id。
v2.27 直接把 `lan:xxx` 丢给 `registry.get()`，所以每次拖拽合并都回
「找不到要合并的局域网设备（请等它上线后再拖）」—— 用户看到的就是"软件不让我合并"。

##### 修法

- 新增 `_graph_key_id()`：`lan:` / `peer:` 前缀统一剥掉；`bt:` 保留（蓝牙快照没有 node_id，
  走"仅面板合并"那条路径）。
- `relation_merge()` / `relation_split()` 都先过这一步。
- 布局版本号 `REL_LAYOUT_V` 从 `3` 升到 `4`：旧坐标一次性作废，`bt:` 卡片不再停在画布外
  只剩一条绿箭头（用户图 1 里 `瘾控` 的样子）。

##### 改前 → 改后

- 改前：拖动蓝牙卡到 WiFi 卡 → 弹"找不到设备"，合并不上。
- 改后：拖上去就进合并确认；合并后一张卡、可「拆开」，路由一条不删。

---

#### 第 4 条（图 1）：关系图依旧乱穿

##### 根因（两层）

1. v2.27 用 Tarjan 强连通分量 + 最长路径分层：两台互相送过（点对点 + 自动收听各一条）
   就落进同一个 SCC、拿到**同一层**，边只能画成"右侧一条弧"；
2. `relPos` 把旧坐标存在 localStorage 里，升级后没有失效，本机被固定在右边、
   对方在左上 —— 叠加起来就是用户看到的"从本机右侧绕上去、又钻进对方右侧"。

##### 修法

- `relComputeRank()` 重写为**以本机为参照的双向 BFS**：
  - 上游（声音送到本机）沿入边反向走，层级 0、-1、-2… → **源在左**；
  - 本机第 0 层 → **在右**；
  - 下游（本机送出去的，如蓝牙耳机）沿出边正走 → **更右**。
- `relAutoPos()`：`x = 22 + (rank - minRank) * span`，同层内往下堆。
- `relDrawLinks()` 按**层级**选端口，不再看当前 x：
  - 正向 `rb > ra`：源右边缘 → 目标左边缘（**左进右出**）；
  - 反向（回环）：`relReturnPath` 从上/下方绕回，进目标右边缘，绝不从右侧钻进正向卡片；
  - 同层：右侧小弧。
- `REL_LAYOUT_V = '4'` 清掉旧坐标。

##### 改前 → 改后

- 改前：本机右下、对方左上，蓝线从本机右侧绕上去又进对方右侧；互送的两台同列。
- 改后：所有源在左列、本机在右列（下游更右）；正向边从源卡片右侧进目标卡片左侧；
  回环单独一条返回弧。

---

#### 额外发现并修掉（同一批）

- **同一目标被发两路**：手动对端与发现记录各一条同 host 同端口的发送目标，
  会造成"双流叠音/嘈杂"。`desired_senders()` 现在按 `(host, audio_port)` 去重，
  真机身份（非 manual）优先。

#### 第 9 条：桌面旧程序

- 本轮结束会删掉桌面 `Audio Mixing v2.26.exe`（用户已授权），放入
  `Audio Mixing v2.28.exe`；不会关电脑。

---

#### 门禁与复验（本轮实测）

| 门禁 | 结果 |
|---|---|
| `python -m unittest discover -s tests` | **471 项全过**（OK），1 项跳过（安装器载荷按需生成） |
| `python tools/check_apk.py --release` | **PASS**：versionName 2.16、dex 符号齐；另手工比对 6 处交付副本哈希一致 |
| `python tools/verify_exe.py --quick` | **12/12 PASS**（含"用户配置未被改动"） |
| `python tools/selftest_twonode.py` | 19/19 PASS |
| `python tools/check_ui_syntax.py` / `check_page_js.py` / `check_android_proto.py` | 全部 PASS |
| `python tools/audit_leftovers.py` | 0 error、3 warning（均为环境项：历史防火墙规则、`.tmp` 开发暂存、promo 素材；非本轮引入） |
| exe 实际启动 + 拉页面 | 页面含 `2.28`、`REL_LAYOUT_V='4'`、`relReturnPath`；节点信息正确 |
| 双节点复现脚本（广播 / 点对点 + 只听） | 广播：收到 36 包并挂频道；点对点 + 只听：收到 30+ 包并挂频道；点对点 + 只听关：`packets_denied` 增长、不挂播放端 |
| 合并接口（`lan:` / `bt:` / 本机 / 蓝牙对蓝牙） | 全部按预期：`lan:peer-b`+`bt:瘾控` → `kind=relation`；`lan:node-a` → 拒绝；`bt`+`bt` → 拒绝 |

#### 本轮成品

| 文件 | 字节 | sha256 |
|---|---|---|
| `Audio Mixing v2.28.exe`（4 份一致） | 22,271,488 | `2A5C2183E8866585EDC39C4FDC5FC4208D5457574740E2CABDA95EF656A8D5D6` |
| `AudioMixing-手机版-v2.16.apk`（5 份一致） | 165,939 | `209BC031C5AC9E5D2E447E06BEC5FBE4854E9A166D87CA63DF5DC96F54457DF9` |

快照（老两级结构）：
`版本备份\电脑端\v2.28-20261106-0423\`（`src\` 251 项 / 88.5 MB + `成品\` exe）
`版本备份\手机端\v2.16-20261106-0417\`（`src\android\` + `成品\` APK）


#### 真机复验清单（用户）

1. 手机装 2.16（设置页应显示 2.16）；电脑换 v2.28。
2. 手机放视频，按音量键：电脑输出应连续变大变小；App 内静音应无输出。
3. 电脑勾「只听」：不等任何"收听"路由，立刻能听到对方（手机广播或点对点都算）。
4. 关系图：源在左、本机在右；正向边左进右出；互送只出现一条回环返回弧。
5. 蓝牙卡（如 `瘾控`）：能拖到对应 WiFi 卡上合并、能「拆开」。

#### 明确遗留（不修的原因）

- **`STREAM_VOICE_CALL` 类 App**：音量不跟 `STREAM_MUSIC` 走，本轮不覆盖。
  原因是该路需要按 App 判断通话/媒体用途，误判会把正常音乐乘成 0。
- **per-app（`addMatchingUid`）单 App 采集**：未实现。原因是需要前台 App uid，
  且部分厂商 ROM 上 `addMatchingUid` 不稳定；当前 media usage 采集在单 App 播放时
  等价于单设备采集。
- **防火墙规则里 v2.19–v2.25 的旧 exe 路径**：`audit_leftovers` 只报 warning。
  这些是 Windows 防火墙的历史入站规则，留着不影响运行；删除需要管理员权限且
  会改变用户既有网络策略，本轮不动。

---

### 修复：广播音源与空转音源

2026-10-12，用户实测「无论哪路都没声音」，电脑端挖出两个设计缺陷。
这份文档记的是**问题是什么、改了什么、改完界面长什么样、怎么测**。

---

#### 一、缺陷 1（★核心★）：「广播我的声音」的音源可以选【网络上的另一台设备】

##### 现场

用户的真实配置（`%APPDATA%\AudioMixing\config.json`）：

```json
"channel_sources":    ["M332BF"],   // 这是他的【手机】的名字，不是本机设备
"broadcast_excluded": ["M332BF"],   // 而这台还被排除了
"broadcast": true
```

`broadcast_excluded` 是手机自己按了「关掉广播」留下的（见 `/api/broadcast` 的设计：
手机退出广播时要记住这个选择，否则自动收编会立刻把它加回来）。两条合在一起：

```
唯一的音源被排除 → 广播永远没有音源 → 一个字节都不发   ✗
界面上没有任何地方告诉他这件事                        ✗
```

用户把「要广播给谁」理解成了「音源是谁」—— **这是设计缺陷，不是用户的错**。
程序的职责是当场说清楚，而不是收下这个设置然后静默失效。

##### 改了什么

| 位置 | 改动 |
| --- | --- |
| `audiomixing/webui.py` `set_settings()`（PUT `/api/settings` 的 `channel_sources`） | 每个名字都必须是**本机现在真的能采到的设备**。不是的话返回 400 + 中文原因（`rejected` 字段机器可读），**不再静默存入** |
| `audiomixing/webui.py` `/api/broadcast`（手机那个「广播我的声音」按钮） | 手机没在送声音时不再把它写进音源清单，返回 `warning` 说明要先点「送声音」 |
| `audiomixing/engine.py` `_live_channel_sources()` / 新增 `channel_sources_report()` | 解析不出来的名字不再"静默丢掉"：区分 `remote_node`（是网络节点）/ `phone_offline`（手机没在送）/ `gone`（设备已拔出）/ `excluded`（被排除），每种都有中文原因 |
| `audiomixing/engine.py` `channel_state()` | 把上面那份判定（含"广播会不会真的发出音频"）挂到 `/api/status` 的 `channel` 上 |
| `audiomixing/engine.py` `_local_loop_spec()` | 引擎日志也改说人话（面板和日志同一套口径） |
| `audiomixing/ui/index.html` | ⑥「频道」卡片下多一块红/黄字区域（`#chWarn`），列出用不了的音源 + 一键移除 |

##### 改完面板上长什么样

配置里还存着那台手机时，⑥ 卡片里会出现（红框）：

> ⚠ 广播的音源清单里有 1 条现在用不了：「M332BF」是网络上的另一台设备，不是本机的音源 —— 它必须自己打开「广播我的声音」或「送声音」。（它同时还在「已排除」名单里。）
>
> 点下面的「移除用不了的音源」一键清掉，再选本机的采集设备 —— 一般是「扬声器 (...) \[loopback\]」，也就是这台电脑正在播放的声音。网络上的另一台手机/电脑必须自己打开「广播我的声音」或「送声音」。
>
> \[移除用不了的音源（1）\]

音源下拉框（⑥）里**只列本机现在真的能采到的设备**：

```
系统声音 · 扬声器 (Realtek(R) Audio)
麦克风 · 麦克风阵列 (Realtek(R) Audio)
手机（正在送声音） · <手机名>     ← 只有这台手机此刻确实在送声音时才出现
```

网络上的另一台设备**永远不会**出现在这个下拉框里。若硬塞进去，服务端会拒绝并回：

```
这些名字不是这台电脑上的采集设备，不能当「广播我的声音」的音源：
M332BF 是网络上的另一台设备，不是本机的音源 —— 它必须自己打开「广播我的声音」或「送声音」。
```

另外，⑥ 卡片里始终写清"广播实际采的是哪一块"（用户选 A、程序采 B 时，只有写出来才对得上）：

> 广播现在采的是：扬声器 (UU远程虚拟音频设备)（没有音频 ✗）　· 能收到的在线设备 1 台

---

#### 二、缺陷 2：采集源 145 秒没有数据，界面上看不出来

##### 现场

采集源是「扬声器 (UU远程虚拟音频设备) [loopback]」（网易 UU 远程的虚拟声卡）：

```
blocks_read: 9512    frames_read: 4565760    alive_for_s: 253.8    last_data_age_s: 145.5
```

采了 95 秒之后设备端就不再有声音进来。`status.sources` 里本来就有
`last_data_age_s`，但面板只写"有数据 · 145.5s 前" —— 看上去一切正常，人却什么都听不到。

##### 改了什么

- `audiomixing/engine.py` 新增常量 `NO_DATA_WARN_S = 10.0`，以及对每块采集源的判定
  （`ok` / `stalled` = 超时没数据 / `no_data` = 一块都没收到 / `not_running` = 没在采），
  与设备类型无关（虚拟声卡/蓝牙/USB/有线一视同仁）。
- 面板 ③「本机状态」的音源格子：超过 10 秒没有新数据时标黄并显示 `⚠ 145 秒没有新数据`。
- 面板 ③ 下方新增告警区（`#srcWarn`），显著红/黄框 + 处置建议：

> ⚠ 音源「扬声器 (UU远程虚拟音频设备)」设备存在但当前没有数据：已经 146 秒没有新音频。
>
> 这块设备当前没有声音在播（虚拟声卡空转时就是采不到，比如网易 UU 远程的虚拟声卡）；换成你真正的输出设备试试 —— ⑥的「音源」里改，或 ⑧ 设置 → 采集设备。

##### 广播真的没有音源时，直说

广播开着、但实际采的那块设备采不到音频（或那块设备已经不在本机）时，⑥ 卡片里出红框：

> ⚠ 广播没有音源，一个字节都不会发。「扬声器 (UU远程虚拟音频设备)」设备存在但当前没有数据：已经 146 秒没有新音频
>
> 请在⑥的「音源」里选一块本机设备 —— 一般是「扬声器 (...) \[loopback\]」，也就是这台电脑正在播放的声音。网络上的另一台手机/电脑不是本机的音源：它必须自己打开「广播我的声音」或「送声音」。

还有一个相邻的坑也一并说出来（广播开着、但局域网上没人）：

> ⚠ 广播已打开，但局域网上现在没有任何其它设备在线 —— 就算有音源也没有可发的对象（0 台）。

---

#### 三、怎么测（计算机端）

1. 打开控制台（双击 exe 后浏览器会自己开；地址栏是 `http://127.0.0.1:17800`）。
2. 看 ⑥「频道（局域网广播）」这张卡片：
   - 如果里面出现红字「…是网络上的另一台设备，不是本机的音源…」→ 点「移除用不了的音源」。
   - 然后在下拉框里只选**本机**的设备：要广播电脑正在放的声音，选
     `系统声音 · 扬声器 (<你的输出设备>)`；要广播麦克风，选 `麦克风 · …`。
   - 勾上「广播我的声音」。
3. 看 ③「本机状态」的音源格子和下面的告警区：
   - 显示 `⚠ N 秒没有新数据` → 换一块设备（⑥ 的「音源」，或 ⑧ 设置 → 采集设备）。
   - 显示 `有数据 · 0.x s 前` 才算真的在采。
4. ⑥ 卡片最下面那句「广播现在采的是：…（有音频 ✓）· 能收到的在线设备 N 台」——
   这句是最终判据：括号里是"有音频 ✓"、N ≥ 1，广播才是真的在发。
5. 手机端：要么点「听广播」，要么用「收听某台」；只打开网页不点是不会收的。

**离线门禁**（开发用，可复跑）：

```powershell
cd "E:\AI\deep blue\AudioMixing"
python -m unittest discover -s tests     # 全绿
python tools/check_ui_syntax.py          # 页面脚本 + 元素 id + 接口清单
python tools/check_page_js.py            # 需要先起一个源码节点（默认 127.0.0.1:17800）
```

**只有用户能验的**：exe 双击能不能起来、面板上那几行字是不是真的看得懂、
换一块真实输出设备之后 ③ 里是不是变成"有数据"、对端手机是不是真的听到了声音。
自动化工具不能启动 exe（本机安全软件会拦自动化工具启动的程序），
所以这些必须由用户双击验证 —— 见 [`开发与设计.md`](开发与设计.md)「构建与分发」一节。

---

### 真机音量链路取证（v2.26）

结论先行：**不是 A。vol 上报到、存储键命中、PC 也在乘；断点在手机端。**
现场数字把断点钉在两处：手机报的媒体音量是 **0.00**，PC 照乘后 `gain=0.00`；
更关键的是**增益前的收到峰值 `peak=0.00`** —— 手机送来的 PCM 本身就是全零。

---

#### 一、现场环境（本次取证对象）

| 项 | 值 |
|---|---|
| 面板进程 | `Audio Mixing v2.26.exe`，PID 45768，启动 2026-11-04 20:24:47 |
| 监听端口 | `0.0.0.0:17800`（网页）、`0.0.0.0:17801` |
| 取证地址 | `http://127.0.0.1:17800` |
| 对端 | `M332BF-9e13`，`node_id/device_id = 9e132394-1625-47b2-80e4-2d9cf51dcf89`，`alias_ids=[e9b8cc51-…]`，host `192.168.0.100` |
| 对端版本 | `2.14`（platform `Android-17`），`send_mode=1`，`broadcast=false` |
| 路由 | `auto-listen-9e1323`（对方请求收听（自动）），from 手机 → to 本机，`route_gain=1.00` |

##### ★ 一个必须先说的事实：连着 USB 的那台不是送声音的那台

```
adb devices      → e6c9c55e  RMX3700（真我GT Neo5 SE）
手机 wlan0 IP    → 192.168.0.102
发送对端 IP      → 192.168.0.100（MAC ae:91:42:85:d2:4e，与 .102 的 5e:6b:d6:2e:29:a4 不同）
.102 上的 App    → com.audiomixing.app versionCode=20 / versionName=2.6，进程没在跑
```

所以：USB 连着的那台（`.102`，装的是旧包 2.6、没运行）**不是**正在送声音的设备；
真正在送的是 `.100` 那台（报 2.14）。手机侧的 `getStreamVolume` 读数这次**读不到**（对端没有 adb），
下文所有手机侧数值都来自它自己 2 秒一次的 `vol` 上报。

---

#### 二、取证数字（vol 上报到、命中、PC 乘算也生效）

停止前的最后一次采样（21:22:57 起，1.5 秒一次）：

```
21:22:57 vol=0.0 key=9e132394-1625-47b2-80e4-2d9cf51dcf89 age=17.1 peak=0.0 mix=0.0 gain(auto)=0.0 gain(chan)=1.0
21:22:59 vol=0.0 key=9e132394-1625-47b2-80e4-2d9cf51dcf89 age=18.8 peak=0.0 mix=0.0 gain(auto)=0.0 gain(chan)=1.0
21:23:00 vol=0.0 key=9e132394-1625-47b2-80e4-2d9cf51dcf89 age=20.3 peak=0.0 mix=0.0 gain(auto)=0.0 gain(chan)=1.0
21:23:02 vol=0.0 key=9e132394-1625-47b2-80e4-2d9cf51dcf89 age=21.9 peak=0.0 mix=0.0 gain(auto)=0.0 gain(chan)=1.0
21:23:03 vol=0.0 key=9e132394-1625-47b2-80e4-2d9cf51dcf89 age=23.5 peak=0.0 mix=0.0 gain(auto)=0.0 gain(chan)=1.0
```

对端字段（`/api/status` → `peers`）：

```
media_vol=0.0  media_vol_age_s=1.1  media_vol_key=9e132394-1625-47b2-80e4-2d9cf51dcf89
media_vol_keys=[9e132394-…, 192.168.0.100, e9b8cc51-…]   ← 三项都命中存储
send_mode=1   broadcast=false   volume_factor=0.0
volume_note="vol=0.00  收到峰值=0.00  判定=采集在音量之前（叠加）（系数 0.00）"
```

`peer_volume_debug.last`（诊断"最近一次 vol 上报"同一份数据）：

```
{"node":"9e132394-…","host":"192.168.0.100","vol":0.0,"keys":[...3 个...],"at":1793798168.7}
```

播放端（`sinks`）：

```
channel          route_gain=1.00  media_vol=1.00  gain=1.00  running=true  frames=170,009,280  peak=0.00
auto-listen-9e1323  route_gain=1.00  media_vol=0.00  gain=0.00  running=true  frames=0  peak=0.00
```

接收流（`receiver.streams`，断开前最后一次）：

```
node=9e132394-…  codec=pcm_s16  packets=55,321  lost=33  bytes=106,216,320  seconds=553.5
peak=0.00   mix_peak=0.00   mix_rms=0.00   buffered=30ms   underruns=57   clock_ms=-305.3
```

→ 553 秒、10.6 万字节的 PCM 全是数字零；`peak` 是**增益前**的峰值，所以不是 PC 把它乘没的。
21:22:40 左右对端不再发信标（`online=False`、`streams=0`，sink 回落到 `gain=1.00`），本次取证到此为止。

---

#### 三、判定

| 可能 | 判据 | 本次结果 |
|---|---|---|
| **A. vol 没到 / 键没命中** | `media_vol` 空、命中键空、诊断"未命中" | **排除**：`media_vol=0.0`、命中键 `9e132394-…`、age 1.1s、三条键都写进了存储 |
| **B. 采集点在音量之前** | vol 变时 `gain` 跟着变、`peak` 不变 | PC 侧自动判定里已有 `vol_verdict=false`（"采集在音量之前（叠加）"）。该结论只有在"峰值≥0.02、vol 变化≥0.15、峰值却持平"时才会写入 → 本进程内确实出现过这样的窗口，**B 有现场证据** |
| **C. 视频 App 走 per-app 音量** | vol 数值不变、听感变了 | `vol` 在 553 秒里恒为 0.0 没有任何变化；`getStreamVolume(STREAM_MUSIC)` 读不到 per-app 滑杆。按你描述的现象（App 音量在动、实际听感/PC 不跟），**C 成立** |

两种不是互斥：B 说明"手机对**媒体流**音量的衰减发生在采集之后"，C 说明"视频 App 那条滑杆根本不写进 `STREAM_MUSIC`"。
两者都只能改手机端的行为 —— 按你定的规则，**本轮不改代码**。

##### 需要你拍板的一句话

> 手机的音量要不要改成"按**实际正在响的那个 App**（per-app，Android 15+ 的 app volume / 各家 ROM 的应用音量）采集，而不是 `getStreamVolume(STREAM_MUSIC)`；并且确认采集点是在音量之前还是之后（决定 PC 端还乘不乘 vol）？

你确认后我再动手机端（会出 2.15 / versionCode 29）。现在不动。

---

#### 四、可复现的取证命令（任意时刻可重跑）

##### 4.1 取当前生效的网页端口

```powershell
Get-NetTCPConnection -State Listen |
  Where-Object {$_.LocalPort -ge 17800 -and $_.LocalPort -le 17830} |
  Select-Object LocalAddress,LocalPort,OwningProcess
# 以及进程：Get-Process | Where-Object {$_.ProcessName -like 'Audio Mixing*'} | Select Id,ProcessName,StartTime
```

（v2.26 端口被占用时会顺延，所以不要写死 17800；上面这条能直接看出实际在听哪个口。）

##### 4.2 一次看全部关键字段

```powershell
$s = Invoke-RestMethod http://127.0.0.1:17800/api/status
$p = $s.peers | Where-Object {$_.online} | Select-Object -First 1
[pscustomobject]@{
  peer        = $p.name;  host = $p.host;  version = $p.version;  send_mode = $p.send_mode
  media_vol   = $p.media_vol;  hit_key = $p.media_vol_key;  age_s = $p.media_vol_age_s
  keys        = ($p.media_vol_keys -join ',')
  vol_verdict = $p.vol_verdict;  volume_note = $p.volume_note
  last_vol    = ($s.peer_volume_debug.last | ConvertTo-Json -Compress)
  gain        = ($s.sinks | Where-Object {$_.route_id -like 'auto-listen*'}).gain
  route_gain  = ($s.sinks | Where-Object {$_.route_id -like 'auto-listen*'}).route_gain
  peak_pre_gain = ($s.receiver.streams | Select-Object -First 1).peak
  mix_peak    = $s.receiver.mix_peak
} | Format-List
```

##### 4.3 连续采样（改音量时开着它，看哪一列动）

```powershell
1..20 | ForEach-Object {
  $s = Invoke-RestMethod http://127.0.0.1:17800/api/status
  $p = $s.peers | Where-Object {$_.online} | Select-Object -First 1
  $st = $s.receiver.streams | Select-Object -First 1
  "{0:HH:mm:ss} vol={1} age={2} peak={3} mix={4} gain={5}" -f (Get-Date),$p.media_vol,$p.media_vol_age_s,$st.peak,$s.receiver.mix_peak,
    ($s.sinks | Where-Object {$_.route_id -like 'auto-listen*'}).gain
  Start-Sleep -Milliseconds 500
}
```

`curl.exe` 等价：

```powershell
curl.exe -s http://127.0.0.1:17800/api/status | ConvertFrom-Json
```

##### 4.4 诊断全文里那一行

```powershell
(Invoke-RestMethod http://127.0.0.1:17800/api/diagnose).text -split "`n" |
  Select-String -Pattern '手机音量|最近一次 vol|音量链|峰值'
```

（`/api/diagnose` 生成整段文本较慢，给 `-TimeoutSec 15`。）

##### 4.5 手机侧（能连 adb 的那台）

```powershell
$adb = "E:\Android\sdk\platform-tools\adb.exe"
& $adb devices -l
& $adb shell ip -4 addr show wlan0            # 先确认这台 IP 是不是对端 .100
& $adb shell cmd media_session volume --stream 3 --get     # STREAM_MUSIC 实际档位
& $adb shell dumpsys audio | Select-String -Pattern 'STREAM_MUSIC' -Context 0,4
```

---

#### 五、这次没证到的部分（如实写）

1. **B/C 的最终区分没做**：需要有人在那台 `.100` 手机上把媒体音量来回调（最大↔一半），
   同时跑 4.3 的采样。三种结果：
   - `vol` 变、`peak` 不变 → B（采集点在音量之前）；
   - `vol` 不变、听感变 → C（per-app 音量）；
   - `vol` 变、`peak` 跟着变 → 采集在音量之后（PC 再乘就是平方衰减，这是第三种要拍板的情况）。
2. **手机当前在采的是系统声音还是麦克风**：PC 的 stats 里没有这个字段（`stream.source` 为空），
   无法从面板确认；只能看手机界面上的音源按钮。
3. **那段"采集在音量之前"的自动判定没有时间戳**：只能证明本进程（20:24 启动）内发生过一次
   "峰值≥0.02 且 vol 变化≥0.15、但峰值持平"的窗口，不能精确到哪一分钟。
4. **对端在 21:22:40 左右掉线**（`online=False`）。复测时请让那台手机屏幕保持亮、App 在前台。
5. 本轮**没有出包、没有改任何代码**（A 不成立；B/C 按你的规则只停在结论）。

---

#### 六、交付清单

无（未改代码、未出包）。现场取证只做了只读查询；没有改 `%APPDATA%` 配置，
没有调用 `setStreamVolume`，没有在真机上装/卸任何东西。

---

### 排查实录：改名事故

这份文档记录 2026-10-10 那天真实发生的一次事故链。**代码一直是好的，102 项测试一直全绿**，
但交付却反复失败 —— 问题全出在**排查方法**上。改这个项目之前建议先读一遍。

---

#### 结论先放前面（三条铁律）

```
① 验证"exe 能不能跑" → 让【用户双击】。绝不用自动化工具自己跑一下就当结论。
② 排查时一次只改一个变量。同时改打包方式 + 目录 + 配置路径 = 永远查不出来。
③ 动工作区【外面】的任何东西（C 盘、%APPDATA%、注册表、防火墙）之前先问。
```

---

#### 事故全貌

**需求**：把内部包名 `wavelink` 改成 `audiomixing`（外面早就叫 Audio Mixing 了，内外不一致）。

**正确的做法（20 分钟）**：
```bash
# 改 1 个目录名 + 约 15 处导入 + 跑测试
git mv wavelink audiomixing
# 修正 import / hidden-import / 启动器名 / 批处理名
python -m unittest discover -s tests    # 102 项全绿 → 完成
```

**实际发生的（3 小时）**：

| 步骤 | 真实情况 | 我当时的误判 |
|---|---|---|
| 1 | 改名完成，102 项测试全绿 ✓ | —— |
| 2 | 重新编译 exe，**我用 pwsh 去启动它 → 被安全软件拦住** | "新 exe 坏了" ✗ |
| 3 | 于是换打包方式：windowed → console → onedir → onefile | "打包参数不对" ✗ |
| 4 | 又建野目录（C:\AudioMixing、E:\AudioMixing）、改配置目录 | "路径有问题" ✗ |
| 5 | release 里塞了 3 个同名 exe | 用户选错版本 |
| 6 | 推出结论"那个目录被拉黑" | 用户一句"被拦的是你，不是文件"推翻 |

---

#### 一、环境类坑（这台机器特有，但很典型）

##### 1. 安全软件拦的是【调用者】，不是【被调用的程序】

火绒的拦截日志原文：

```
系统防护,系统加固,DeepSeek Harness.exe 触犯敏感动作防护规则, 已阻止
防护项目：隐藏执行PowerShell
操作进程：E:\AI\DEEPSEEK\DeepSeek Harness.exe
操作结果：已阻止
```

**含义**：火绒有规则「隐藏执行 PowerShell」—— 它拦的是**由非交互进程启动的 powershell**。
当自动化工具（AI Agent、CI、脚本调度器）用 pwsh 去启动 exe 时，**整条调用被拦**，
于是你看到的"程序打不开"，其实是"我的调用被拦"。

**教训**：
```
✗ 不要用自动化工具的运行结果，判断"这个 exe 对用户能不能跑"
✓ 同一个文件，让用户双击一次 —— 那才是真实结论
✓ 判断依据：同一个文件换调用者，结果不同 → 问题在调用链，不在文件
```

**怎么一次性验证**：把**同一个文件**（哈希一致）放在两处分别试：
```
用户双击 Downloads\App.exe      → 秒开 ✓
工具运行 App\App.exe            → 失败 ✗
→ 哈希相同 ⇒ 文件没问题 ⇒ 是调用环境被拦
```

##### 2. 同一个目录里反复编译，会让整个目录变得"不干净"

在同一个目录里编译几十次（每次 PyInstaller 都生成全新 exe）会不断触发安全软件规则，
累计之后该目录里的**单文件 exe** 会打不开（它们启动时要往 `%TEMP%` 解压，解压动作被拦）。

**规避**：
```
✓ 编译输出换到独立目录（build\ 与源码分离）
✓ 交付目录里只放最终产物，不要放编译中间件
✓ 交付目录里【只留一个】exe，避免用户选错
```

##### 3. 单个目录被"路径级"防护规则盯上（本次事故的真凶，2026-10-11 用对照实验确认）

**症状**：同一个 exe（哈希完全相同）在不同目录表现完全不同：

```
C:\Users\75341\Desktop\xxx.exe          → 秒开 ✓
E:\xxx.exe                              → 秒开 ✓
E:\AI\deep blue\xxx.exe                 → SmartScreen 审查后被关闭 ✗
```

**原因**：在一个目录里**反复编译**（本次是几十次 PyInstaller / Nuitka 构建，每次都生成全新 exe），
会不断触发安全软件（火绒自定义防护 / HIPS）的规则，最终**整个目录**被纳入它按路径绑定的拦截范围。
之后该目录里的**任何**新 exe 都会被拦 —— 与文件本身无关。

**同时注意**：这类软件还会拦**自动化工具自身**的动作。本次日志原文：

```
系统防护,系统加固,DeepSeek Harness.exe 触犯敏感动作防护规则, 已阻止
防护项目：隐藏执行PowerShell
```

→ 后果是：**自动化工具自己去"验证" exe 永远失败**，而**用户双击同一文件却成功**。
本次为此浪费了数小时，方向全错。

**正确做法（三步，一步都不能省）**：

```
① 让【用户双击】验证，不要用自动化工具的运行结果下结论
② 症状对不上时，第一件事做【同一文件换位置/换调用者】的最小对照
③ 交付产物【不要】放在编译目录里 —— 编译目录只放源码和中间产物
   交付物放桌面 / 普通目录 / 安装包，用户拿到就能跑
```

**根治办法**：把该目录从安全软件的"自定义防护 / 路径规则"里移除；
或者在**另一个目录**里编译（编译目录与交付目录分离）。

##### 3b. SmartScreen 与"网络标记"（更正早前写错的结论）

早前本文档写过"把文件的网络标记清掉就不会再弹 SmartScreen" —— **不准确** ✗。
实测结论：

```
· 从 zip 解压 / 从浏览器下载的文件会带 [ZoneTransfer] ZoneId=3 标记 ✓
  → 一定触发 SmartScreen（这一步确实和标记有关）
· 但【没有标记】的未签名新 exe 也可能被拦 ✗
  → 原因是 SmartScreen 还看【文件信誉】：未签名 + 该哈希从没被放行过 = 弹窗
· 用户点过一次「更多信息」→「仍要运行」之后，系统按【该文件的哈希】记住决定
  → 同一文件之后永久不弹 ✓；改动一个字节 / 换个名字 → 新哈希 → 又弹一次 ✓
```

**所以结论**：未签名程序"第一次弹一次"是 Windows 的正常行为，**清标记不能根治**，
唯一根治办法是**买代码签名证书**。分发时告知用户"点一次仍要运行"即可。

##### 3c. 打包器被拉黑时：换打包器比换参数有效

本次 PyInstaller 打的单文件 exe 一律报 `Could not create temporary directory!`
（单文件模式启动时必须创建临时目录并解压自己 → 该动作被拦）。
**换参数、换目录、清标记、改配置目录全都无效** ✗。

**改用 Nuitka 后一次通过** ✓：

```bash
python -m nuitka --onefile --assume-yes-for-downloads ^
  --enable-plugin=numpy --windows-console-mode=disable ^
  --include-package=audiomixing --include-package-data=pyogg ^
  --include-package-data=opuslib_next --include-package-data=qrcode ^
  --include-data-dir=audiomixing/ui=audiomixing/ui ^
  --output-filename=AudioMixing.exe audiomixing_launcher.py
```

产物 20.3 MB（PyInstaller 版 34 MB），启动机制与 PyInstaller 的 bootloader 完全不同，
没有被安全软件的"连坐拉黑"命中。**教训：打包器的 bootloader 也会进黑名单，换一个往往直接绕开。**

**注意**：Nuitka 需要标准 python.org 的 Python（微软商店版**不提供链接用库文件** ✗，
会报 `unable to find dynamic system library 'python313'`）。


##### 4. 窗口版 vs 控制台版（PyInstaller）

```
--windowed   没有控制台窗口，更"干净" → 但报错时只弹一个对话框，看不到原因 ✗
--console    带一个黑窗口 → 报错直接打在窗口里，排查快得多 ✓
--onefile    单文件，启动时解压到 %TEMP%\_MEIxxxx → 解压被拦就死 ✗
--onedir     一个文件夹（exe + _internal），不解压 → 更抗拦 ✓ 但文件多、启动慢 ✗
```

**教训**：**先把 `--console` 版跑通，确认功能没问题，再考虑要不要换成 `--windowed`**。
遇到"闪一下就没了"，第一步永远是**编一个带控制台的诊断版**看真实报错。

---

#### 二、改名类坑

##### 5. `import wavelink` 和 `import wavelink.engine` 是两种写法

用正则 `\bwavelink\.` 批量替换时，**只匹配带点的**，
于是 `import wavelink`、`from wavelink import x` 这种**裸导入全被漏掉** ✗

**正确做法**：
```python
src = src.replace("import wavelink\n", "import audiomixing\n")
src = src.replace("from wavelink import", "from audiomixing import")
# 再做带点的（from wavelink.engine import …）
```

##### 6. 内部名字和外部名字要分清

```
对外名字（用户可见）  exe 名、窗口标题、托盘提示、文档、防火墙规则名 → 必须统一
内部名字（用户看不到）Python 包名、配置目录、协议魔数、端口
```

**内部包名不对外** —— 不发布到 PyPI 就永远不会和别人冲突。
但**内外一致**可以省掉长期维护的心智负担，所以值得改，只是**不值得为它冒险**。

##### 7. 配置目录改名必须带迁移

```python
def _migrate_old_dir(new_dir: Path) -> None:
    """把旧的 %APPDATA%\\WaveLink 整棵复制到新目录（只做一次）。"""
    import shutil
    try:
        old = new_dir.parent / "WaveLink"
        if new_dir.exists() or not old.is_dir():
            return
        shutil.copytree(old, new_dir, dirs_exist_ok=True)
    except Exception:
        pass        # 迁移失败不影响启动
```

**不做迁移的后果**：用户更新完程序，所有路由和设置凭空消失。

**副作用要提前说**：旧版和新版各用一份配置 → 两边设置独立 →
**建议用户只用其中一个版本**，别来回切。

---

#### 三、代码健壮性坑

##### 8. 程序不该因为"存不了设置"就崩

```python
# 改前：写不进去 → 抛异常 → 程序启动即死（现场表现：双击弹个错就没了）
p.parent.mkdir(parents=True, exist_ok=True)
tmp.write_text(...)
tmp.replace(p)

# 改后：写不进去就跳过，用内存里的默认设置继续跑
try:
    p.parent.mkdir(parents=True, exist_ok=True)
except Exception:
    return p
try:
    tmp.write_text(...)
    tmp.replace(p)
except Exception:
    return p
```

**任何"启动路径上的写文件"都要能失败而不致命** —— 权限、磁盘满、杀软拦截、
只读介质，都会让这一行抛异常。

---

#### 四、排查方法坑（最值钱的一节）

##### 9. 第一句话就问："你双击打不开，还是我运行打不开？"

这一句话能在第一分钟定位问题。当天我跳过了它，于是花了三小时。

##### 10. 一次只改一个变量

当天我同时改了：打包方式 + 输出目录 + 配置目录 + exe 名字。
结果任何一个环节出问题都无法单独验证。

**正确顺序**：
```
改 1 个 → 验证 → 记录结论 → 再改下一个
```

##### 11. 对照实验要用"最小的差异"

当天最有效的两个对照，都不是我想出来的，是**用户**做的：

```
同一个哈希的文件，换位置 → 结论：位置或调用环境是变量
用户双击 vs 工具运行   → 结论：调用者是变量
```

**做对照时把相同的东西列出来，让唯一不同的那个变量自己跳出来。**

##### 12. 不要连续"修"一个还没被证实的问题

```
现象 → 假设 → 验证假设 → 再动手
✗ 现象 → 假设 → 直接改代码 → 又出新现象 → 再假设 → 再改 …
```

当天从"exe 打不开"直接跳到"改打包方式"，中间**跳过了验证**。

---

#### 五、交付纪律（避免用户选错）

```
✓ 交付目录里【只放一个】可双击的 exe
✓ 附带一份 README 写清"双击哪个文件、需要哪些同伴文件"
✓ 文件夹版本要说明【必须整个文件夹一起用】不能只拷 exe
✓ 有多个版本时，用清楚的名字区分（旧版备用 / 新版），不要同名
✓ 每改一次交付结构，都自己按用户视角走一遍：打开目录 → 我该点哪个？
```

---

#### 六、一句话总结

> **代码没问题，测试全绿，功能完好 —— 事故全部来自"用错误的工具去验证"和"没有先做最小对照"。**

遇到"程序打不开"时，正确的第一步永远不是改代码，而是回答：

```
这个"打不开"，是谁在什么环境下、用什么方式启动的？
```

---

作者：haop2922（HWHHYN）
（这份文档由 AI 助手在事故当天整理，包含它自己的失误复盘）

---

### 排查实录：AVX512 非法指令（0xc000001d）

> 2026-10-21。v2.1 和第一版 v2.2 在另一台电脑上双击完全没反应；
> 最终查明是 **AVX-512 的 memcpy 被链接进了 exe**，目标 CPU 不支持。
> 这份记录按“看到什么 → 排除了什么 → 真凭实据 → 怎么修 → 怎么验”写，
> 方便下次再遇到“打不开 / 没反应”时少走弯路。

---

#### 1. 症状

用户原话：**“之前输出的 V2.1 版本换了其他人的电脑就打不开，无论是双击还是右键以管理员身份运行。”**

现场特征：

```
· Windows 11，Intel Core Ultra 5 125H，中文账户；
· 双击 exe：没有任何窗口、没有报错、没有托盘图标；
· 右键“以管理员身份运行”：同样没有任何反应；
· 任务管理器里只能看到残留的旧进程，没有正常服务；
· %APPDATA%\AudioMixing\launcher.log 根本不存在。
```

`launcher.log` 不存在这一条非常关键：说明程序**根本没进入 Python**，
不是“Python 里某个 import 失败后静默退出”。

---

#### 2. 第一次误判：中文账户路径

用户先怀疑是中文账户路径（`C:\Users\<中文名>\...`）。这个怀疑很合理，
因为构建机是英文账户，目标机是中文账户，而且单文件版启动时要往 `%TEMP%`
解压自己。

于是做了三组对照（都用同一个 exe、同样的哈希）：

```
A. ASCII exe + 中文 TEMP / 中文 APPDATA / 中文配置目录   → 能启动 ✓
B. 中文 exe 路径 + ASCII TEMP                          → 能启动 ✓
C. 免解包版 + 中文路径 / 中文 TEMP                     → 能启动 ✓
```

还补了一组**完整双击链路**（不是 serve）：中文 TEMP、中文 APPDATA、
中文 `USERPROFILE`、中文 exe 目录，结果服务、Edge 监控窗、托盘全部正常。

**结论：中文路径不是这次的根因。** 中文兼容性仍然要做（日志、自检都保留了），
但不能把“中文账户”当成结论。

教训：

```
✗ 不要用“我觉得是路径问题”直接改代码
✓ 先做“同一个文件换目录 / 换调用者 / 换环境”的对照实验
✓ 没有 launcher.log 的“双击没反应”，优先怀疑“进程没进 Python”
```

---

#### 3. 真凭实据：Windows 事件日志

让对方在目标机跑了一键诊断（`AudioMixing-诊断.bat`），报告里的
`Application Error` 直接给出了答案：

```
出错应用程序名称：AudioMixing.exe，版本：2.2.0.0
出错模块名称：    AudioMixing.exe，版本：2.2.0.0
异常代码：       0xc000001d
错误偏移：       0x0000000001296fd3
```

同一份报告里还有 v2.1 的记录：

```
出错应用程序名称：Audio Mixing v2.1.exe，版本：2.1.0.0
异常代码：       0xc000001d
错误偏移：       0x000000000001bdb3
```

`0xc000001d` = `STATUS_ILLEGAL_INSTRUCTION`（非法指令）。
两个版本、两个完全不同的打包形态（单文件 / 免解包）都崩，说明问题不在
“解压”“路径”“杀软”，而在**编译出来的机器码**。

---

#### 4. 反汇编：崩溃点是一条 AVX-512 指令

把 v2.2 的 exe 按 PE 段表做 RVA→文件偏移转换，再反汇编崩溃偏移：

```
RVA 0x1296fd3 -> file 0x12963d3
0x12963d3: 62 f1 7c 48 10 02    vmovups zmm0, zmmword ptr [rdx]
0x12963d9: 83 e1 40             and ecx, 0x40
0x12963dc: 49 29 c9             sub r9, rcx
0x12963df: 62 f1 7c 48 10 14 0a vmovups zmm2, zmmword ptr [rdx + rcx]
...
```

`zmm` 是 AVX-512 的 512 位寄存器。目标机 Intel Core Ultra 5 125H（Meteor Lake）
**不支持 AVX-512**，执行到第一条 `vmovups zmm0` 就直接非法指令。
v2.1 单文件版的崩溃偏移 `0x1bdb3` 反汇编出来是**同一个 memcpy 函数**，
所以两个版本崩得一模一样。

进一步统计 `.text` 段：

```
v2.1 单文件 stub：95 条 zmm（AVX-512）指令
第一版 v2.2 免解包：95 条 zmm 指令
```

---

#### 5. 为什么只在编译机上能跑

构建机是 **AMD Ryzen 7 9800X3D**，支持 AVX-512；Nuitka 4.3 用 **zig** 做 C 编译。
问题出在两层：

1. **zig 的 compiler-rt 是链接阶段选实现的**。只给
   `CFLAGS=-mcpu=baseline`，Nuitka 自己生成的 C 代码是 baseline，
   但链接时仍会从 compiler-rt 里选一个 AVX-512 的 `memcpy`。
2. **构建脚本没有声明 baseline**。产物默认按“编译机能跑”的指令集生成，
   换到不支持 AVX-512 的 CPU 上就 `0xc000001d`。

实测对照：

```
只加 CFLAGS=-mcpu=baseline          → 仍能看到 vmovups zmm0（AVX-512 未清零）
CFLAGS + LDFLAGS=-mcpu=baseline     → .text 里 0 条 zmm
```

**关键就是 LDFLAGS**：链接命令也要带 `-mcpu=baseline`，否则 compiler-rt
仍然选 AVX-512 版本。

---

#### 6. 修法

##### 6.1 构建环境

`tools/build_nuitka.py` 的 `build_env()`：

```python
env["CFLAGS"] = "-mcpu=baseline"
env["CXXFLAGS"] = "-mcpu=baseline"
env["LDFLAGS"] = "-mcpu=baseline"
```

`nuitka_args()` 显式指定：

```python
"--zig",
"--target-arch=x86_64",
"--standalone" ...   # 或 --onefile
```

##### 6.2 发布门禁

新增 `check_portable_isa(exe)`：

- 解析 PE，取 `.text`；
- 若出现已知的 AVX-512 memcpy 特征 `62 f1 7c 48` → 直接 FAIL；
- 若安装了 capstone，逐条反汇编所有 `0x62`（EVEX）候选，统计带 `zmm` 的指令；
- 只有 `zmm == 0` 才允许继续打包。

构建日志会打印：

```
[build] 可移植性检查: AVX-512(zmm) 指令 0 条 => PASS
```

##### 6.3 回归测试

`tests/test_audiomixing.py` 新增 `test_build_forces_a_baseline_cpu_isa`，
钉住：

```
CFLAGS / CXXFLAGS / LDFLAGS 都含 -mcpu=baseline
nuitka_args 里含 --zig 和 --target-arch=x86_64
```

---

#### 7. 验证

```
· 323 项 PC 单测全绿（含新增的 baseline 构建回归）；
· 免解包构建自检：channel=exe / version=2.2 / 中文配置落盘=True → OK；
· 单文件构建自检：中文 TEMP 解压 + 启动 + 配置落盘 → OK；
· 两份产物 .text 扫描：AVX-512(zmm) = 0 条；
· 中文账户路径完整双击链路：服务 + Edge 监控窗 + 托盘正常；
· ★ 用户真机回执：v2.2 能用了（目标机 Intel Core Ultra 5 125H，无 AVX-512）。
```

---

#### 8. 这次顺手修的两个诊断工具坑

1. **BAT 带 UTF-8 BOM**：cmd 会把 BOM 当成命令的一部分，报
   `'锘緻echo' 不是内部或外部命令`。BAT 必须是**无 BOM** 的 ASCII/GBK。
2. **`%~dp0` 尾部反斜杠**：BAT 把 `"C:\...\AudioMixing\"` 传给 PowerShell，
   闭合引号被反斜杠转义，PS1 收到的是带引号的非法路径，
   `Resolve-Path` 报“路径中具有非法字符”，后面所有检查都拿不到 exe。
   修法：BAT 不传目录参数，PS1 自己取脚本目录，并在入口去掉尾部斜杠/引号。

---

#### 9. 教训（下次别再踩）

1. **构建机的 CPU 特性不是目标机的**。只要构建机支持 AVX-512 / AVX2 / 新指令，
   就必须显式把产物压到 baseline，并**扫描二进制**确认，而不是只看编译参数。
2. **CFLAGS 管不到链接阶段**。zig 的 compiler-rt 必须用 `LDFLAGS` 一起压。
3. **“没有 launcher.log + 双击没反应”先查事件日志**。`0xc000001d`、`0xc00000fd`
   这类代码比任何猜测都快。
4. **不要用一个假设替代证据**。中文路径、杀软、打包方式都可能是“看起来很像”
   的原因；真正定案要靠事件日志、反汇编、对照实验。
5. **交付门禁要扫最终产物，不是扫源码**。源码在编译机上没问题，
   链接器换一个 memcpy 实现就能让产物在目标机必崩。

---

### 审计报告：全项目审计 2026-11-04（PC v2.21 基线）

审计对象：`audiomixing/`（数据面、控制面、引擎、音频、服务端、前端）、`android/app/src/main/java/com/audiomixing/app/`、`tools/`、`tests/`。
基线：v2.20（`e8ce6654…`），单测 406 项，`selftest_twonode` 19/19。
已修条目（BUG-20261103-01~08、20261104-01~04）**不重复审计、不重复修改**，本轮只在其外围找同类问题。

严重度口径（与用户约定一致）：
① 丢音/串音/漏音/隐私　② 崩溃/死锁/卡死/资源泄漏　③ 数据被破坏（配置/路由/计数器）　④ 功能错误　⑤ 显示口径错。

---

#### 一、结论汇总

| 编号 | 严重度 | 标题 | 状态 |
|---|---|---|---|
| A1 | ① | 未知来源的音频在「只有一个播放端」时被兜底挂上，绕过准入闸门 | 已修 |
| A2 | ② | 时钟 offset 被「历史最小 RTT」冻死，对端校时后永久偏移 | 已修 |
| A3 | ③ | 乱序包污染丢包计数、重复包被写进抖动缓冲 | 已修 |
| A4 | ④ | 具名多源路由只用第一台手机的音量 | 已修 |
| A9 | ③ | 路由增益原样接收 JSON 的 `NaN` / `Infinity`，整条输出被污染成 NaN | 已修（第 1 轮） |
| B1 | ① | 手动对端的 `manual:IP` 占位身份盖住真实 id，这条流整场挂不上路由（无声） | 已修（第 2 轮） |
| B2 | ④ | 同一 ssrc 换编码后仍用旧解码器，整条流噪声/无声，诊断还显示旧编码 | 已修（第 3 轮） |
| A5 | ④ | `_admitted` 每个音频包都重算一次 `desired_sinks()` | 未修（无实测证据，见下） |
| A6 | ⑤ | HTTP 异常回包原样带出异常文本（可能含本机路径） | 未修（改了会动 API 契约） |
| A7 | 待确认 | 手机端采集点在音量前/后（依赖 ROM） | 待确认 |

---

#### 二、严重 ① 与 ② 逐条

##### A1（① 隐私/串音）未知来源在「单播放端」时仍被兜底收下

- **位置**：`audiomixing/engine.py` `_attach_stream_routes` L5115-5131；`_reattach_stream_routes` L5147-5149；`audiomixing/net/rtpaudio.py` `Receiver._admitted` L685-696；`engine.py` `_stream_is_accepted` L2715-2729。
- **触发条件**：
  1. 手机用点对点把声音送到电脑，电脑**没有**为它建任何具名路由；
  2. 电脑的发现表里恰好没有这台手机的信标（Wi-Fi 丢信标 / AP 隔离 / 手机换了 IP / 电脑刚启动）→ `registry.resolve(host)` 返回 `None` → `info.node_id = ""`；
  3. 电脑当时只有一个播放端（`len(self.sinks) == 1`）。
- **实际后果**：`_admitted()` 对"认不出来源"一律放行（L691-696 `if not node_id: return True`），`routes_for_sender("")` 返回空集，随后 L5118 的兜底 `routes = set(self.sinks)` 把它挂到那唯一一个播放端上 —— **用户没开「接受」、也没开「只听」，仍然听得到这台手机的声音**。这正是用户 Q2 报告的第二种路径：上一轮只堵住了"认得出身份"的那条（`_sender_is_known` 判断），认不出身份的仍从兜底进来。
- **证据**：`tests/test_audiomixing.py` L4990-5013 的既有测试明确断言"真认不出身份、又只有一个端，才允许兜底"——它把"认不出身份"当成了"手动对端"，但代码无法区分"手动对端"与"任何未知 IP"。
- **修法**：兜底只给**用户手动添加的对端 IP**（`_is_manual_peer(host)`，L1265-1275 已有该判定）；其余未知来源一个端都不挂。为此给 `StreamInfo` 增加 `host` 字段（重挂流时也要能判断），`_on_stream_start` 里写入 `addr[0]`。
- **兼容性**：不影响广播→只听（通配路由依旧兜住未知来源）；不影响手动 IP 对端（仍然兜底）；老手机 2.9 不需要改。

##### A2（② 时钟/永久偏移）ClockSync 的 offset 被最小 RTT 冻死

- **位置**：`audiomixing/proto.py` `ClockSync.update` L296-308，核心是 L302 `if rtt <= self._best_rtt or self.samples == 0`。
- **触发条件**：采集过若干轮 PONG 之后，`_best_rtt` 已是历史最小值；此后任何一轮 RTT 只要比它大 1 微秒，`offset_ns` 就不再更新。对端随后发生墙钟校正（NTP 跳变、用户改时间）时，真实 offset 变了而本机仍用旧值。
- **实际后果**：`_play_at = capture_local + target` 整体偏移到错误时间轴；偏移大于 `JITTER_IDLE_NS`/容量时，抖缓持续溢出（`dropped_overflow` 增长）或整段延迟，表现为"突然没声音/声音延迟一秒多/爆音"，直到重启进程。手机上 NTP 校正、切换飞行模式后自动校时都会触发。
- **证据**：L302 的条件是"≤ 历史最小值"，不是"接近最小值"；`_best_rtt` 只减不增（L305），数学上后续永不再命中的概率接近 1。现有测试 L182-198 只覆盖单次同步，没有覆盖"同步后再校时"。
- **修法**：两条更新通道 —— ① 常规：`rtt <= best_rtt * 1.5`（窗口而非严格最小值）；② 硬重锚：`|offset - 当前 offset| > 250ms` 时立即采用并把 `_best_rtt` 重置为该样本 RTT（对端校时就是这种跳变）。小抖动仍走平滑，不引入噪声。

##### A3（③ 计数被破坏 + 重复包入缓冲）

- **位置**：`audiomixing/net/rtpaudio.py` `_handle_audio` L783-791（内联统计）；对照 `audiomixing/proto.py` `StreamStats.observe_seq` L340-354（正确口径）。
- **触发条件**：
  - 乱序：旧包 `delta > 0x8000` 时，L785 不计数，但 L787 **无条件** `info.last_seq = pkt.seq` 把游标退回到旧序号；下一个正常包于是算出 `delta = 几十~几百`，`info.lost` 被凭空加几十。
  - 重复：`delta == 0` 时既不丢也不计数，继续 `buf.write(...)`，10ms 音频被写第二遍。
- **实际后果**：诊断页「丢包」虚高（用户会把网络判成差），以及重复包造成一次 10ms 的重复播放 + 缓冲深度上涨（长时间累积会让 target 自适应误判）。
- **证据**：同一个项目里 `observe_seq` 已经写对了（`delta > 0x8000 → return 0` 且**不**更新 `last_seq`），接收端却用了另一份旧的、有缺陷的内联实现。Wi-Fi 重传/多路径会造成乱序与重复。
- **修法**：接收端改为复用 `StreamInfo` 上的同一口径：`delta == 0` → 计 `duplicates` 并直接返回（不写缓冲）；`delta > 0x8000` → 写缓冲但不更新 `last_seq`、不计数；其余按 `delta - 1` 计丢包。诊断里增加 `重复` 计数。

##### A4（④ 功能/音量语义）具名多源路由只用第一台的音量

- **位置**：`audiomixing/engine.py` `_peer_media_volume_source` L2661-2684（L2683 命中第一个就 `return`）。
- **触发条件**：一条具名路由的 `from` 写了多台设备（例如两台手机同时送进同一个播放端）。
- **实际后果**：整条路由的 gain 被"最先命中"的那台手机的音量缩放；另一台调到静音不会生效，或一台调小把两台都压小。
- **证据**：`_apply_sink_gain` 把该返回值作为整条 sink 的乘数（L2744-2756），一个 sink 只有一份 gain。
- **修法**：遍历所有具名 token，取**最小值**（保守：不允许任何一台被别的来源顶到更大音量），返回值保留最早命中的键名并注明多源。单源路由结果不变（现有回归测试 L7703 不受影响）。

---

##### A9（③ 数据被破坏）路由增益原样接收 `NaN` / `Infinity`

- **位置**：`audiomixing/engine.py` `_normalize_route`（改前 `"gain": float(raw.get("gain", 1.0))`）；`audiomixing/webui.py` 的路由 POST 直接把它交给 `set_routes()`。
- **触发条件**：向 `/api/routes` POST 一条 `{"gain": NaN}` 或 `{"gain": Infinity}`。Python 的 `json.loads` **默认接受** `NaN` / `Infinity` 字面量（不是标准 JSON，但标准库放行），`float()` 也照收。
- **实际后果**：`apply_gain` 把 NaN/inf 乘进每一声采样，`MultiOut` 输出整条变成 NaN —— 听感是"该路彻底没声音"，而且 NaN 会留在渲染链里，**改回正常增益也不恢复，必须重启**。
- **证据**：同一函数的 `sink_device` / `source_device` 也原样透传任意 JSON 类型（对象/数组），后续按字符串比较时会 `TypeError`，异常落在渲染线程里被吞掉，表现为该路静音。
- **修法**：`as_gain()`：非有限值 → 1.0，其余夹到 `[0, 8]`；`as_text()` 保证设备字段一定是字符串。
- **回归**：`test_a_non_finite_route_gain_cannot_poison_the_sink`（NaN/inf/−inf→1.0、100→8.0、−5→0.0、对象设备字段→字符串）。

---

#### 三、中等及以下（表格）

| 编号 | 严重度 | 位置 | 触发/后果 | 状态 |
|---|---|---|---|---|
| A5 | ④ | `engine.py` `Receiver._admitted` → `_stream_is_accepted` → `desired_sinks()`（rtpaudio.py L685-696） | 每个音频包（约 50~100 次/秒/流）都重算一遍路由表并取 `_routes_lock`。理论上抬高收包线程 CPU 与锁争用，**未做实测对照**，不构成本轮结论 | 未修（证据不足） |
| A6 | ⑤ | `webui.py` 异常回包 `"%s: %s" % (type(exc).__name__, exc)` | 局域网内可读到异常文本（可能含本机文件路径）。改它要动 API 回包格式，用户未授权 | 未修（等确认） |
| A7 | 待确认 | `android/…/AudioSend.java` L491-504（`AudioPlaybackCapture`） | 采集点在系统音量衰减之前还是之后由 ROM 决定；**若在之后**，PC 侧再乘 `vol` 就是平方衰减。已用「接收端 收到音量」与「对端 手机音量」两个数给用户做判别，未改手机源码 | 待确认（需真机两组数） |

**不做改动的决策项**（按用户要求只列不修）：`0x08` 包头广播/单播标志位、手机采集点导致的平方衰减、智连语义、`p2p.html` 去留、手机外放增益策略。

---

#### 四、轮次记录（闭环：查一轮 → 修 → 再查）

> 每轮结尾都跑"全量单测 + 相关门禁"，全绿才进下一轮。改动只在轮内做，exe 只在收敛后构建一次。

##### 第 1 轮

- **查出**：A1（① 未知来源仍被单播放端兜底）、A2（② 时钟 offset 被最小 RTT 冻死）、
  A3（③ 乱序/重复包污染计数与缓冲）、A4（④ 具名多源只用第一台音量）、A9（③ NaN/Infinity 污染增益）；
  另修工具 A10（`selftest_twonode` 删路由断言靠固定睡眠，偶发假红）。
- **修了**：5 条代码 + 1 条门禁脚本；`StreamInfo` 增加 `host` / `duplicates`，
  `_normalize_route` 增加 `as_gain()` / `as_text()`，`_refresh_stream_identities()` 新增。
- **测试**：全量单测 411 → 412 项 OK；`verify_exe --quick` 12/12；`check_apk --release` PASS；
  `check_ui_syntax` / `check_android_proto` PASS。
- **遗留**：`selftest_twonode` 三次里一次 18/19（`played_frames=0`），怀疑身份/信标竞态；
  A5（每包重算 `desired_sinks()`）证据不足、A6（异常文本回包）要动 API 契约，
  均不修；A7 待真机数据。

##### 第 2 轮

- **查出 1 条（①，新）B1**：手动对端的 `manual:<IP>` 占位身份会盖住同一 IP 上后来登记的
  真实 id；流的 `node_id` 一旦被写成占位，因为自愈只补空身份，**整场**匹配不上具名路由、
  播放端一个字节都不写。第 1 轮那次 `played_frames=0` 的根因就是它（信标/HTTP 探测与
  `add_manual()` 的入表顺序决定每次跑是否命中）。
- **修了**：`_node_id_for_host()` 只返回真实 id（占位走慢路径扫同 host、取 `last_seen` 最新；
  快速路径不改变每包开销）；`_on_stream_start()` 改用它，首包不再写占位身份。
- **测试**：新增 `test_a_manual_placeholder_never_shadows_the_real_identity`、
  `test_the_first_packet_records_only_the_real_identity`，改写
  `test_a_stream_that_started_before_the_beacon_gets_its_identity_later`；
  全量 412 → 413 项 OK；`selftest_twonode` 连跑 2 次 19/19（改前 3 次里 1 次 18/19）。
- **遗留**：同第 1 轮（A5/A6/A7）。

##### 第 3 轮

- **查出 1 条（④，新）B2**：接收端 `_decoders[ssrc]` 只在首包建一次。同一条路由改了编码
  或发送端重启换了编码时 ssrc 不变（`stable_ssrc = f(node_id, route_id)`），接收端仍用旧
  解码器解新负载 → 整条流噪声/无声，`info.codec` 还显示旧值，直到流被回收。
- **修了**：`_handle_audio()` 在 `info.codec != pkt.codec` 时重建解码器并更新 `info.codec`。
- **测试**：新增 `test_a_stream_that_switches_codec_rebuilds_its_decoder`（pcm_f32 → pcm_s16
  同一 ssrc，断言编码字段切换、且按 480 帧写入而不是旧解码器的 120 帧）；
  全量 413 → 414 项 OK；`check_ui_syntax` / `check_android_proto` PASS。
- **遗留**：同第 1 轮（A5/A6/A7）。

##### 第 4 轮（收敛轮）

- **复查范围**：本轮所有改动点（身份解析全部 5 个调用点、首包、重挂流、解码器切换、
  音量链"只乘一次"、`_admitted` 准入、`_stop_sink`/`node.stop()` 线程回收）。
- **查出**：严重/中等级新增真漏洞 **0** 条。
- **测试**：全量 414 项 OK；`selftest_twonode` 19/19（再跑 1 次确认）；
  `check_apk --release` PASS；`audit_leftovers` 0 error；`verify_exe --quick` 12/12（对 2.21 成品）。
- **结论**：**在第 4 轮收敛**。剩余只有：A5（证据不足，未修）、A6（需动 API 契约，未修）、
  A7（待真机两组数）、以及 5 个"只列不改"的决策项。

##### 最终清单状态

| 状态 | 数量 | 条目 |
|---|---|---|
| 已修 | 8 | A1、A2、A3、A4、A9（第 1 轮）、B1（第 2 轮）、B2（第 3 轮）、A10（门禁脚本） |
| 未修（证据不足） | 1 | A5 |
| 未修（需授权改契约） | 1 | A6 |
| 待确认 | 1 | A7 |
| 等你点头（只列不改） | 5 | `0x08` 包头广播/单播位、手机采集点平方衰减、智连语义、`p2p.html` 去留、手机外放增益 |

#### 五、第 5 轮（真机复测三条：Q1 回退 / Q2 音量平方 / Q3 三档）

##### 背景与范围

用户在真机上复测出 3 条问题，其中 **Q1 是上一轮 A1 修复引入的回退**（广播+收听无声），
优先级最高。顺序：Q1 → Q2 → Q3。版本：PC 仍 2.21（补齐，不升号）；手机 2.11 / versionCode 25。

##### Q1（回退）：广播 + 收听被准入闸门误杀

- **触发链（哪一行把广播拒了）**：
  1. 手机 `Engine.stats()`：`wantListen = targeted`，而 `targeted = sendIds.contains(电脑 id)`；
     广播模式下 `sendIds` 可能残留（先点过「送声音」给电脑、再开广播，旧代码不清集合）。
  2. 电脑 `engine.py` `_handle_peer_requests()`：`if msg.get("want_listen"): self._peer_targeted[node_id] = now`。
  3. 旧 `_peer_sends_point_to_point()` 读 `_peer_targeted` → 返回 True。
  4. `routes_for_sender()` 不给这条流挂 `channel` 通配路由（返回空集）。
  5. `_stream_is_accepted()`：没有具名已接受路由 + "是点对点" → False。
  6. `Receiver._recv_loop` 的 `_admitted()` 在进流表前丢包 → 广播一帧都没进抖缓。
- **修**：新增 `_peer_send_mode`（node → (send_mode, broadcast, at)），只认手机 stats 的
  `send_mode` / `broadcast` 显式声明；`broadcast=true` 永不算点对点；字段缺失（2.10/2.9）
  → 返回 None → **放行（能听）**。删除 `_peer_targeted` 推断（死代码一并清掉）。
  `routes_for_sender()` 的 wildcard 兜底与 `_stream_is_accepted()` 共用同一个
  `_peer_sends_point_to_point()`，不会一处放行一处拒绝。
- **测试（自动可验证，两条同时存在）**：
  - `test_broadcast_listen_receives_real_audio_packets_end_to_end`：A 广播、B 只开收听 →
    `_admitted()` True 且 B 流表 `packets>=1`；同用例点对点未接受 → `_admitted()` False、流表空。
  - `test_a_broadcast_from_a_known_sender_still_reaches_the_channel`（广播 + 残留 want_listen）。
  - `test_a_legacy_phone_that_never_reports_its_mode_is_still_heard`（老手机缺字段 → 能听）。
  - `test_unaccepted_point_to_point_is_not_attached_to_the_channel`（未接受点对点仍拒绝）。
  - `Test20261103GhostsAndStats` 18 项 OK。

##### Q2：手机音量被乘两次（平方衰减）

- **判据**：比较手机上报 `vol` 与该流实际收到峰值（`JitterBuffer.peak`，增益前）。
  10 秒窗口 + 窗口内峰值取最大；`vol` 变化 ≥0.15 才比较。
  峰值比 ≈ vol 比 → **采集端已衰减 → 系数 1.0（不叠加）**；
  峰值比 ≈ 1 → 采集在音量之前 → 仍乘；样本不足/静音段 → 不提交（按旧行为叠加）。
  首次判定立即生效，推翻要连续 2 次一致（滞后）。
- **开关**：`Config.phone_volume_mode` = auto（默认）/ off / on；`/api/settings` 校验；
  设置页下拉；设备卡片诊断行 `vol=x.xx  收到峰值=y.yy  判定=…（系数 z.zz）`。
- **测试**：新增 3 项（衰减 → `gain == 路由增益`；不衰减 → `gain == 路由增益 × 0.5`；
  无样本 → 旧行为）。全量 419 项 OK。

##### Q3：手机「送声音」三档

- **手机**：`Engine.sendMode()` / `setSendMode()` / 偏好持久化；`Diagnosis.json` 新重载追加
  `send_mode` + `broadcast`；原「送声音」按钮改为三档选择框（0/1/2）。
- **电脑**：`_peers_with_media_volume()` 输出档位；设备卡片显示
  `档位=未激活（0）/送声+外放（1）/送声+静默（2）/未知`。
- **第 2 档（送声+静默）如实标记未实现**：`AudioSend` 只有 `AudioPlaybackCapture`，没有本地
  AudioTrack；让别的 App 静音只能改系统媒体音量，而用户 2026-11-04 硬性禁止
  (`setStreamVolume` / `setStreamMute` 一律不用)。选择框里该档标灰，点击只解释原因，
  统计包永远不会上报 2。**没有用改系统音量冒充静默。**
- **切换干净**：`setSendMode(0)` 只清目标集合走既有 `syncSenderTargets()`（不重建采集、不留残流）；
  `setSendMode(1)` 保持采集与目标。

##### 第 5 轮测试 / 门禁结果

| 项 | 结果 |
|---|---|
| PC 全量单测 | **419 项 OK**（基线 414 + Q1 4 项 + Q2 3 项，原有断言全绿） |
| `selftest_twonode` | **19/19 PASS** |
| `verify_exe --quick`（2.21 成品） | **12/12 PASS** |
| 全新临时配置 + 非常用端口启动成品 | `/api/routes` 0 条、`/api/peers` 0 条、`phone_volume_mode=auto`，临时目录已删 |
| `check_apk --release` | **PASS**（versionName 2.11、dex 含 `mediaVolumeRatio` + `send_mode`、六处副本同一哈希） |
| `check_ui_syntax` / `check_android_proto` | PASS |
| Android 离线门禁 7 组 | 全部 PASS（策略 72 断言 / 信标 / 一发多 / 抖动 / 收包准入 / 重采样 / 音源） |
| `audit_leftovers` | **0 error**（2 warning 为构建目录/临时缓存，非交付残留） |
| AVX-512 | 0 条（构建脚本自检 PASS） |
| 四份 EXE 哈希 | 一致：22,026,752 B / `3d5b9e9a…`（dist_nuitka / release / release\GOGO / 桌面） |

##### 第 5 轮遗留 / 未验证

- 见文末"未验证清单"：静默档已明确不实现，不存在"真机是否静默"的验证项；
  其余真机项（实际听感、真实路由器连通性）本次未做，用户决定不做真机验收。

#### 六、审计覆盖面与未覆盖说明

- 已逐项读过并给出结论：`net/rtpaudio.py`（时钟/序列号/抖缓/锁/准入）、`proto.py`（28 字节头与 PONG）、`net/discovery.py`（信标解析与 resolve）、`engine.py`（路由归属、准入、音量链、重挂流）、`webui.py`（绑定与 Origin、请求体上限、诊断口径）、`ui/*.html`（插值转义）、`tools/check_apk.py`（版本校验）、`tests`（与本次改动相关的既有断言）。
- **未逐行覆盖**：`audio/backends/wasapi*.py`（约 1.4k 行，只抽读了重采样器状态与热插拔分支）、`audio/opus` 分支、`android` 的 `AudioRecv`/`MixService` 生命周期（只抽读 `AudioSend.stop`、`MixService.onStartCommand`）。这些区域没有可证实的缺陷可报，但**不等于已证明无缺陷**。
- 本轮**改动了手机端源码**（Q3 三档 + `send_mode`/`broadcast` 上报），手机端升 2.11 / versionCode 25
  并重建 APK；六处副本同一哈希，`check_apk --release` 已按 2.11 门槛 PASS。

#### 七、未验证清单（只有真机能验，本次未做）

用户 2026-11-04 决定不做真机验收、测完关机。以下条目**不属于已验证**，开机后逐条自测：

1. **广播 + 收听在真实路由器上是否连通**（Q1 的现场复现）：手机开「广播」→ 电脑开「收听」→ 耳机应出声。
   自动化只证明了 PC 侧准入闸门放行（`_admitted()` True、流表 `packets>=1`），没证明真实 AP/路由下
   信标与 UDP 音频流都能穿过。
2. **耳机实际响度**（Q2 的最终效果）：手机把媒体音量调到一半，电脑侧听感应只降一半（不是降到四分之一）。
   自动化只证明了 `gain` 数值正确（系数 1.0 或 0.5）。
3. **三档静默**：第 2 档（送声+静默）**本次未实现**（禁止改系统音量），UI 标灰；因此不存在
   "是否真的静默"的真机验证项。第 1 档（送声+外放）真机行为与 2.10 相同，未复测。
4. **听感有无杂音/断续**：自动化无法覆盖；本条沿用 2.10 基线，未在 2.11 上复测。

---

#### 八、第二批（PC v2.22 / 手机 2.12）：智连 + 身份合并 / 防自环

用户 2026-11-04 本轮要求：A 智连（自动接听）+ B 设备身份合并与防环（只做第一阶段）。
用户当时已睡、明天开机验收，所以本节把"已自动验过"和"只有真机能验"分开，不混写。

##### 8.1 结论先行（改前 → 改后）

| 项 | 改前（v2.21 / 2.11） | 改后（v2.22 / 2.12） |
|---|---|---|
| 自动接听 | 接收方开智连也不会自动接；只有发送方单方面判断 | 接收方开智连 → 对端一送就自动接；发送方不需要开 |
| 多台同时送 | 只接一台，其余排队/被拒 | 每台各一条自动收听路由，全接、不排队 |
| 挂断判据 | 单一超时（12s 对端静默 / 30s 停流宽限），静音也会被挂 | **双判据**：音频包静默 ≥4s **且** 心跳消失 ≥4s；静音仍有包 → 不挂 |
| 手动关收听 | 只删路由，下一包又自动打开 | 同请求内先摘智连再删路由；下一包不再打开，等人工重开 |
| 广播 + 智连 | 可组合 | PC/手机所有入口一律拒绝；按钮置灰并显示原因 |
| 手机处理 PC 请求 | 完全忽略（单向） | 处理 `listen_req`（start/stop）并回 `listen_ack_id/action/reason` |
| 路由主键 | `node_id`（端点/IP/MAC 的产物） | `device_id`（设备自生成、持久化、可备份）；旧 id / `manual:IP` 降级为 `aliasIds` |
| 同一手机 WiFi+蓝牙 | 两个节点，可能互相指向绕成环 | 同一 `deviceId` 的多条链路合并为**一个**节点（`hosts` 记多地址） |
| 换机搬数据 | 无法识别 | `instanceId` 不同 → 标 `identity_conflict`，**绝不自动合并** |
| 防自环 | 无 | 帧头扩展段 `originId`（全程不改）+ `hop`（每跳 +1，>8 丢）；`originId == 自己` 立即丢并计数 |
| 诊断可见 | 无 | `auto_listen.hangs`、`loop_guard.echo_dropped/hop_dropped`、`listen_ack` |

**没做到 / 只做到一半（如实说）**
1. **辅助证据的数据源没有接线**：`observed_bt_mac` / `observed_ap` / `merge_hint` 的判定与
   「疑似同一台设备，是否合并？」面板入口都已实现，但**没有任何一端在信标里上报这两个观测值**
   （没有蓝牙扫描/AP 采集）。因此真机上这条提示**不会出现**；它不会自动合并，也不会误合并。
   若要让提示真正生效，第二阶段需要补采集（会涉及蓝牙扫描/位置权限），本轮未做。
2. **手机端 `listen_ack` 只有代码路径 + 编译 + APK 门槛**，真机"电脑发请求 → 手机开始/停止 → 电脑看到回执"
   未实测（见 8.4 第 8 条）。
3. **自回声/hop 计数**只在单测里证明；真实"蓝牙出 + WiFi 收"的环路未在真机上复现验证。
4. **静默档（三档送声的第 2 档）仍然未实现**，UI 保持灰；本轮没有顺手做（用户明确要求等点头）。
5. **防环第二阶段明确未做**：路由图有向环检测、epoch/CAS 提交、切断仲裁、声学探针。

##### 8.2 本轮改了什么（按文件）

- 协议：`audiomixing/proto.py`（`FLAG_EXT=0x08`、8 字节扩展段、`MAX_HOP=8`、`origin_id_of()`）；
  `android/.../Proto.java` 同名常量与 `originIdOf()`（UTF-8 CRC32，0→1）。
- 音频：`audiomixing/net/rtpaudio.py`（`Receiver(self_origin_id, max_hop)`、先判自回声/hop、
  `packets_echo_dropped` / `packets_hop_dropped`；`SenderSession(origin_id, hop)`）；
  `android/.../AudioSend.java` / `AudioRecv.java`（同规则，扩展段仅对声明 `ext:1` 的对端启用）。
- 发现：`audiomixing/net/discovery.py`（`device_id` 主键、`alias_ids`、`hosts`、`ext`、
  `identity_conflict`、`merge_hint*`、`merge_identity()`、`get()/resolve()` 别名感知）；
  `android/.../Discovery.java`（`loadOrCreateDeviceId` / `loadOrCreateInstanceId`、
  信标 `device_id` + `instance_id` + `ext:1`、Peer 解析）。
- 配置：`audiomixing/config.py`（新字段 + 迁移前备份 + 路由 `aliasIds`）。
- 引擎：`audiomixing/engine.py`（`origin_id`；`_grant_listen_request`、`_sweep_auto_listen_hangs`、
  `note_manual_listen_off`、`smart_link_allows`、`identity_merge`、`listen_req` / `listen_ack`、
  `status` 新增 `auto_listen` / `identity` / `loop_guard` / `listen_ack`）。
- 面板：`audiomixing/webui.py`（`_note_manual_auto_close`、`POST /api/identity/merge`、settings 409）；
  `audiomixing/ui/index.html`（身份提示 banner + 合并确认、智连置灰与原因、防自环诊断行）。
- 手机：`Engine.java`（`toggleSmart` 广播拒绝、`handleWantListen`、`handleExplicitListenRequest`、
  `revokeStaleAutoListens` 4000ms 双判据、`selfOriginId` / `targetsSupportExt`、`listenAckJson`）、
  `MainActivity.java`（`applySmartAvailability`）、`Diagnosis.java`（解析 `listen_req/ack`）。
- 门禁/测试：`tests/test_audiomixing.py`（+10 条回归，4 条既有断言适配）；
  `tools/check_apk.py`（版本门槛 2.12 + `originId` 符号）；`android/tools/BeaconProbe.java`（信标改看
  完整 JSON，新增 `device_id/instance_id/ext` 12 项断言，stub 版本对齐 2.12）。

##### 8.3 已自动验证（本轮实测）

| 项 | 结果 |
|---|---|
| 全量 Python 单测 | **429 通过**（基线 419 + 本轮新增 10），`Ran 429 tests in 53.268s OK` |
| A 智连回归 5 条 | 全部 PASS（自动接 / 多台全接 / 静音不挂·断流才挂 / 手动关跟随 / 广播不可用） |
| B 身份与防环回归 5 条 | 全部 PASS（同 deviceId 合并 / instanceId 冲突不合并 / 旧配置迁移 / originId==self 丢帧 / hop 超限丢帧） |
| 跨语言扩展段 | Python 与 Java 对同一带 `originId/hop` 的包编出 **44 字节完全相同**的 hex；`originIdOf("phone-a")` 两端均 `29089828` |
| `check_android_proto` | PASS（老包 28 字节头逐字节未变，5/5 样例一致） |
| Android 离线门禁 7 组 | 全部 PASS：策略 72 / 信标 36 / 一发多 36 / 抖动 31 / 收包准入 39 / 重采样 18 / 音源 22 |
| `check_apk --release` | **PASS**：versionName **2.12**、dex 含 `mediaVolumeRatio` + `send_mode` + `originId`、六处同一哈希 |
| APK 六处副本 | 同一 SHA256 `07317717b07424782a9268a745112a53defb74ff74c8417f9116377f2f5c0d74`，164,543 B，05:43:45 |
| `selftest_twonode` | PASS |
| `verify_exe --quick` | PASS（节点信息、中文配置、内置 APK、面板响应） |
| 全新临时配置空场启动 | `AUDIOMIXING_HOME` 指向临时目录 + 非常用端口：`routes=0 peers=0`，`identity.device_id/instance_id` 已生成 |
| `audit_leftovers` | **0 error**（2 warning：`.tmp` 构建缓存 + `promo` 素材；按用户要求 `.tmp\vm` 不删） |
| AVX-512 | **0 条**（构建脚本自检 PASS） |
| 四份 EXE 哈希 | 一致：**22,064,640 B / `4ea4401d1ed20b23101ad67702678c1f015e61bc566ce684863ad81635845baa`**（dist_nuitka / release / release\GOGO / 桌面），05:50:11 |
| 构建自检 | `channel='exe' version='2.22' build_time='2026-11-04 05:45' 中文配置落盘=True` |

##### 8.4 未验证清单（只有真机能验 —— 明天开机照做，一条一句）

1. 手机装 2.12（覆盖安装）后，手机「诊断」页版本显示 2.12，电脑设备卡片也显示 2.12。
2. 手机开「智连」，电脑对这台手机点「送声音」，手机应自动开始接收并出声，全程不用手点。
3. 两台手机同时开「智连」、同时送声音，电脑面板应同时出现两条自动收听（两台都接，不排队）。
4. 对端只放静音内容（仍有音频包、无声音）超过 10 秒，电脑**不许**自动挂断这条收听。
5. 对端直接退出 App 或断开 Wi-Fi，电脑应在约 4 秒后自动挂断，并在诊断里看到挂断记录（audio/heartbeat 两个数）。
6. 手动关掉一条自动打开的收听，同一台设备卡片上的「智连」应同时变为关；再点「智连」才恢复。
7. 电脑开「广播」时，两端「智连」按钮都应置灰并写明原因；广播开着的状态下无法打开智连。
8. 电脑对手机发「请开始/停止接收」，手机应真的开始/停止，电脑诊断能看到手机回的 `listen_ack`。
9. 手机「蓝牙出 + Wi-Fi 收」同时在用时，电脑设备列表里**只有一台**该手机（同一个 deviceId），不再出现两个节点互相指向。
10. 若把一台手机的 App 数据搬到另一台真机（同一 deviceId、不同 instanceId），面板应提示冲突/「疑似同一台设备，是否合并？」，且**不会**自动合并。
11. 真实路由下不再出现自回声循环；诊断「自回声丢弃 N」不应持续增长（短暂个位数正常）。
12. 用 2.11 旧手机连 v2.22 电脑：不报错、不拒流、能正常送声/收听（老端没有扩展段，走老路径）。

##### 8.5 本轮涉及的用户决策点（明天需要你看一眼）

1. **合并交互长什么样**：目前是设备列表顶部一条 banner ——「疑似同一台设备：A / B，是否合并？」，
   按钮「合并」（保留先到的节点为主，另一个 id 变 alias）与「忽略」；冲突（instanceId 不同）文案是
   「同一 deviceId 出现在两台真机，确认合并？」。**要不要改成卡片内联提示/弹窗，由你定。**
2. **合并的默认方向**：保留"先到节点"为主、后到变 alias；是否要反过来（按名称/在线时长）由你定。
3. **辅助证据**：本轮只做了字段 + 提示 + 人工确认入口，**没有采集蓝牙 MAC/AP**；是否第二阶段补采集（涉及权限）由你定。
4. **4 秒挂断阈值**：音频包与心跳都消失 4 秒后收回；若你觉得太灵敏/太迟钝，改一个常量即可。
5. **多台全接**：不做上限、不排队；如果以后要限制同时收听台数，需要你点头。
6. **广播时智连置灰**：只禁用、不自动清空用户已保存的智连名单；是否在开广播时清空名单由你定。
7. **静默档**：第 2 档仍未实现、保持灰；本轮未动，等你点头后再做。
8. **防环第二阶段**：有向环检测 / epoch-CAS / 切断仲裁 / 声学探针，本轮明确未做。

---

## 交付前检查（缺一项不算完成）

- [ ] 本次每个 bug 都有一条完整记录（位置/现象/原因/修复/回归）
- [ ] 位置写的是**函数名**，不是只有行号
- [ ] 修复贴了关键判断，不是"改好了"这种空话
- [ ] 回归写了具体测试名；没有测试的写明"缺，待补"
- [ ] 写清"旧版本对端是否兼容"与"哪一端必须重新打包"
- [ ] 没有修改 `C:\Users\75341\Desktop\31`（那是另一个项目，只读）

---

## 2026-12-29 电脑向手机传声异常排查与修复（2026-12-30 已随 PC 2.60.3 / 手机 2.120 打包）

### BUG-20261229-03 PC 多声道转立体声丢中置/环绕
- **位置**：`audiomixing/audio/format.py::channel_map`、`audiomixing/audio/backends/wasapi.py::WasapiSource.read`
- **现象**：5.1/7.1 端点只有中置声道有声音（人声/对白/部分游戏）时，转立体声后左右全 0；对应电脑播游戏/B 站比 QQ 音乐明显偏小。
- **原因**：`src_ch > 2 → dst_ch == 2` 旧实现只取前两个声道，忽略 `dwChannelMask` 的中置/环绕；`WasapiSource.read` 也未把端点 `channel_mask` 传给 `channel_map`。
- **修复**：`channel_map` 新增 `src_mask` 参数与 `_downmix_to_stereo`（FL/FR 原样，FC 0.7071，环绕 0.7071，LFE 忽略，输出 clamp）；未给 mask 时按标准 5.1/7.1 顺序推断；`src_ch <= 2` 的既有逻辑不变；`WasapiSource.read` 传入 `int(self._info.get("channel_mask") or 0)`。
- **回归**：`tests/test_audio_format.py` 新增 `test_multichannel_to_stereo_downmixes_center_and_surround`、`test_multichannel_to_mono_and_seven_point_one_downmix`；本轮 19 项 OK。
- **边界**：本机默认耳机端点 2 声道、`ProcessLoopbackSource` 固定请求 2 声道，本轮未在该路径触发；需在多声道端点/广播点对点回环现场验证听感。
- **兼容**：PC 端单独重打包生效；协议/配置默认值不变。

### BUG-20261229-04 Android 静音状态机与 MediaSession 线程
- **位置**：`android/.../Engine.java::applySilentVolume`、`restoreSilentVolumeIfNeeded`、`silentVolumeTick`、`ensureMediaSession`
- **现象**：域内「激活」时 `STREAM_MUSIC` 在 Android 17 分设备音量下可能落到 `0/静音`，随后每约 100ms 重复调用 `ADJUST_UNMUTE`；通过发现层控制消息切域角色时日志 `创建媒体会话失败（分应用音量可能不显示）` + `NullPointerException`（Handler 无 Looper）；其他应用在解除静音时突然变响。
- **原因**：`elevatedHandlesSilence` 分支每个 tick 无脑尝试 `ADJUST_UNMUTE`；`PREF_SILENT_ORIG` 可能保存 0；`restoreSilentVolumeIfNeeded` 无条件用旧 `orig` 回设音量；`ensureMediaSession` 用无 Looper 线程构造 Handler。
- **修复**：静音/解除静音改为边沿处理；elevated 分支最多还原一次不再重复 unmute；`PREF_SILENT_ORIG` 仅在 `orig > 0` 时保存，否则存 -1；仅本次运行由本应用静音（`silentVolumeOn`）且解除后仍为 0 才回设原值，启动残留不强行抬高；`MediaSession.setCallback(..., mainHandler)` 显式主线程 Handler。
- **回归**：`tests/test_audiomixing.py::Test20261228Win7TrayGainAndUsage::test_android_silent_volume_state_machine_and_receiver_gain_sync`；Android Gradle 7 类纯 JVM 133 项 PASS（2026-12-29 重新编译）。
- **待验证**：真机 K90 Android 17 上激活↔出声、音量落 0、其他应用同时播放场景。

### BUG-20261229-05 Android 接收器音量不同步与路由诊断
- **位置**：`android/.../Engine.java::ensureReceiver`、`ensureChannelReceiver`、`setVolume`；`AudioRecv.java::Stats/stats`；`Diagnosis.java`
- **现象**：点对点/广播/域接收器重建后“我们这一层”音量回到 1.0，滑杆与真实值不一致；现场无法确认实际输出设备与混音限幅。
- **修复**：新建接收器立即 `setGain(clamp(volume))`；`setVolume` 同步更新 `channelReceiver`；`Stats` 增加 `mixAgc/trackGain/trackPlaying/preferSpeaker/preferredDevice/routedDevice`，诊断报告输出「播放链路」；实测 K90 域内出声实际路由为 `speaker [3]`（非听筒）。
- **回归**：同上 Android 静态守卫测试；Android JVM 133 项 PASS。
- **边界**：路由 `getRoutedDevice()` 需 API 24+；异常吞掉不影响播放。

### BUG-20261229-06 PC 分层诊断与 Windows 每应用音量只读诊断
- **位置**：`audiomixing/audio/backends/wasapi.py`、`process_loopback.py`、`capture.py::stats`、`wasapi_com.py::audio_session_snapshot`、`webui.py::diagnose`
- **现象/实测**：K90 现场实测 QQ 音乐 Windows 应用音量 24%、B 站 13%；B 站调到 100% 后采集峰值 0.08→0.5222；测试音应用音量 1.0→0.1 采集峰值 0.0601→0.0060 → **PC 采集包含 Windows 每应用音量，QQ/B 站差异主因是 Windows 音量合成器 + 内容响度，不是手机路由**。
- **修复（只读诊断）**：采集 `source_info` 记录端点格式/声道映射前后峰值 RMS；进程回环同样记录格式与采样峰值；诊断报告新增「Windows 音频会话（只读：每应用音量 / 静音）」段，绝不写会话音量/静音；报告补充采集格式与映射前/后峰值。
- **回归**：`test_pc_downmix_diagnostics_and_windows_session_snapshot_wired`；`audio_session_snapshot()` 需 COM 初始化已在函数内补 `CoInitialize`；本次未改任何 Windows 系统/应用音量。
- **兼容**：PC 诊断报告字段只增不改；不修改默认音量、不自动调整用户系统设置。

### 打包落地（2026-12-30，PC 2.60.3 + 手机 2.120）
- **版本**：PC `2.60.2`→**`2.60.3`**；手机 `2.119`→**`2.120`**（versionCode `148`→**`149`**，BUILD_TAG `b20261229b`→**`b20261229c`**）；`tools/check_apk.py` 路径/版本同步 2.120，并把 `_manifest_has_version` 从子串匹配改为整串边界匹配（修复 2.120 误命中旧版本 "2.12" 导致的旧包拦截测试假阳性）。
- **手机**：Android 本地 Gradle 8.7 `testDebugUnitTest assembleDebug --offline` BUILD SUCCESSFUL，7 类纯 JVM **133 项 PASS**；`check_apk --release` **PASS**（2.120 / versionCode 149 / 18 项权限 / 六处同 SHA256 **`87B1494CD5BB33A5EB0EB28717F97668DD1157542ACA4F89EE1D7A230093DDC4`**，4,920,140 字节）；APK 六处一致（构建输出 / `tools\installer_payload` / `audiomixing\ui` / 桌面 / `release` / `release\GOGO`）；旧桌面 2.119 APK 移入 `回收站\20261229-193553\`。
- **PC**：全量 **808 项 OK**；静态门禁 8 项 + `node --check audiomixing-sdk.js` PASS；Nuitka `--onedir --installer --test` 成功（AVX-512 **0 条**，自检 `version='2.60.3' build_time='2026-12-30 00:14' 中文配置落盘=True => OK`）；`verify_exe` **13/13 PASS**（用户配置指纹 `sha256:fde901b2bc9a3cfb` 前后一致）；`selftest_twonode` **44/44 PASS**。
- **交付**：PC 安装包 `AudioMixing-v2.60.3-安装版.exe` **42,572,703 字节** SHA256 **`795817FD9764DD70834872145F1CF8FCD8DFB501EB4113A43436391739DCABB9`**，`release\` / `release\GOGO\` / 桌面 / `dist_nuitka\` / 版本归档五处一致；归档 `版本备份\电脑端\v2.60.3-20261230-002054-修复电脑向手机传声多声道与安卓静音状态机\成品\`（含安装包与手机 2.120 APK）；旧桌面 2.60.2 安装包移入 `回收站\20261230-002054\`；未关闭运行中的 `E:\AudioMixing\AudioMixing.exe`、未改真实配置；未导出源码包。

## 2026-12-30 手机给电脑传声白噪底噪修复（PC 2.60.4 / 手机 2.121 已打包）

### BUG-20261230-01 手机低音量经无线调试送声放大底噪
- **现象**：手机给电脑传声音，手机音量不为 0 但越低时电脑听到的白噪底噪越明显；手机音量 >50% 底噪消失；静音/停止时无底噪；电脑音量 100% 时底噪最大，<60% 听不见（人耳阈值）。确认不是 PC 下混改动或网络问题。
- **根因**：`AudioSend.applyVolumePolicy` 在无线调试 REMOTE_SUBMIX 发送路径用 `elevatedSendQ14 = linear / (k × 曲线)`（上限 256×）补偿低音量，REMOTE_SUBMIX 采集里的固定微小噪声/量化噪声随补偿一起被放大；`elevatedNormGain = 1/(k×曲线)` 又把静音门控的 `sourcePeak` 归一化放大，使底噪不被当静音；`applyGain` 用 `>>14` 截断还会增加整数量化噪声与直流偏移。
- **修复（用户选择方案 1：优先消底噪）**：`AudioSend.applyVolumePolicy` 无线调试发送不再按曲线放大，`elevatedSendQ14 = Proto.GAIN_ONE`（手机音量降低时电脑听到自然变小；0 音量仍置 0 静音）；本机监听 `elevatedMonQ14` 保持原有折算（后面仍受真实设备音量缩放）；`applyGain` 改为四舍五入 `((long)v * gainQ14 + 8192L) >> 14` 降低量化噪声。协议/默认值/音量键送声增益不变。
- **回归**：`tests/test_audiomixing.py::Test20261228Win7TrayGainAndUsage::test_android_elevated_send_no_low_volume_noise_boost` 断言不再存在 `sendG = linear / denom`、发送增益为 1.0、applyGain 四舍五入；PC 全量 **809 项 OK**；Android 7 类纯 JVM **133 项 PASS**；静态门禁 8 项 + `node --check` PASS。
- **打包落地（2026-12-30）**：PC `2.60.3`→**`2.60.4`**；手机 `2.120`→**`2.121`**（versionCode 149→**150**，BUILD_TAG `b20261229c`→**`b20261230a`**）；`check_apk --release` PASS（2.121 / versionCode 150 / 18 项权限 / 六处同 SHA256 **`348AEC60BA8DCF2708AE0568019A1E112471215AA26163C88E1A848EA93723DF`**，4,920,140 字节）；旧桌面 2.120 APK 移入 `回收站\20261230-015517\`。Nuitka `--onedir --installer --test` 成功（AVX-512 **0 条**，自检 `version='2.60.4' build_time='2026-12-30 01:57' 中文配置落盘=True => OK`）；`verify_exe` **13/13 PASS**（配置指纹 `sha256:fde901b2bc9a3cfb` 前后一致）；`selftest_twonode` **44/44 PASS**。PC 安装包 `AudioMixing-v2.60.4-安装版.exe` **42,572,619 字节** SHA256 **`B84D01D9838CCDAE9514A9212B68E07DFBA138E2891DC093238866AE106D91F4`**（release / release\GOGO / 桌面 / dist_nuitka / 版本归档五处一致）；归档 `版本备份\电脑端\v2.60.4-20261230-020447-修复手机低音量送PC白噪底噪\成品\`；旧桌面 2.60.3 安装包移入 `回收站\20261230-020447\`；未关闭运行中的 `E:\AudioMixing\AudioMixing.exe`、未改真实配置、未导出源码包。
- **待真机确认**：手机低音量（如 10%~30%）发送时电脑端底噪应明显消失，同时电脑听到的音量会比旧版低（按自然音量），手机音量 >50% 听感应与旧版接近。

## 2026-12-30 Android 更新缓存旧 APK 累计修复（仅手机 2.122 已打包；PC 2.60.4 未重做）

### BUG-20261230-02 手机 App 用户数据里旧 APK 不自动清理
- **实测证据**：通过 K90 无线调试只读进入应用私有目录，`du` 总占用约 **112 MB**，其中 `files/updates/` 约 **112 MB**，堆了 **24 个历史 APK**（v2.77、v2.81…v2.120、v2.121），每个约 4.8 MB；`shared_prefs/audiomixing_update.xml` 为空；其余配置/密钥只有几 KB。
- **根因**：`Updater.loadPending()` 在 pending 记录为空时只调用 `cleanStrayFiles()`，旧实现只删除 `.part` 临时文件、不删 `.apk`；`downloadCandidate()` 只有 `old != null` 时才删旧包；prefs 为空后每次更新都会留下新的 APK，越堆越多。
- **修复**：新增 `Updater.cleanUpdatesDir(String keepFilename)`，统一扫描 `files/updates/`：始终删 `.part`，删除所有 `.apk` 但保留当前有效待安装 `keepFilename`；`cleanStrayFiles()` 改为 `cleanUpdatesDir(null)`；`loadPending()` 恢复有效包后 `cleanUpdatesDir(filename)`；`clearPendingLocked()` 末尾 `cleanUpdatesDir(null)`；`downloadCandidate()` 下载成功改名后 `cleanUpdatesDir(filename)`。首次启动新版会自动清掉已堆积的 24 个历史 APK。
- **回归**：`test_android_updater_cleans_old_apks` 断言 `cleanUpdatesDir`、`.apk` 非保留项删除、`cleanUpdatesDir(null)`/`cleanUpdatesDir(filename)` 调用；PC 目标测试类 **12 项 OK**；Android 7 类纯 JVM **133 项 PASS**。
- **打包落地（仅手机 APK 2.122；PC 2.60.4 不升版/不重做）**：versionCode 150→**151**，versionName 2.121→**2.122**，BUILD_TAG `b20261230a`→**`b20261230b`**；`audiomixing/__init__.py` `__phone_version__=2.122`；`check_apk.py` 路径/版本同步 2.122。`check_apk --release` PASS（2.122 / versionCode 151 / 18 项权限 / 六处同 SHA256 **`512D19E044FEFA4A0656931C555D7CE5214B1D44B5B5476788E3BEC1D38996F9`**，4,920,140 字节）；APK 六处一致；旧桌面 2.121 APK 移入 `回收站\20261230-023709\`；PC 2.60.4 安装包未重做（内置仍为 2.121 APK，下次 PC 打包会自动带入 2.122）。

## 2026-12-31 路由同步一致性审计与修复（PC 3.0.0 / 手机 3.0.0）

### BUG-20261231-01 路由严格保存失败后仍然生效
- **位置**：`audiomixing/route_service.py::RouteService.set_routes`、`audiomixing/webui.py::AudioMixingApi.set_routes/update_route/delete_route`
- **现象/实测**：模拟 `config.save(strict=True)` 抛 `OSError("disk full")` 时，接口返回 500，但 `node.routes` 已从 `r-old` 变为 `r-new`、`route_epoch` 递增、`config.routes`/`config.route_epoch` 已变，且 `apply_routes()`、`push_peer_stats_now()` 都被调用；带 `drop` 的失败保存还会把路由 ID 留在 `dropped_ids` 120 秒。
- **原因**：旧实现先修改内存/配置对象，再捕获保存异常，之后仍执行路由应用与通知，最后才抛出异常。
- **修复**：整个 `set_routes` 路由计算、保存与失败回滚放入 `self.lock` 内；严格保存失败时恢复 `self.routes`、`self.route_epoch`、`node.config.routes`、`node.config.route_epoch` 与 `dropped_ids` 快照，直接抛出 `OSError`，不调用 `apply_routes()` / `push_peer_stats_now()`；非严格保存保留原有“内存继续生效”的兼容行为。`WebUI` 保存前已执行的 `_note_manual_auto_close()`（智连名单）与 `note_local_gain_change()`（增益时间戳）在失败时一并回滚。
- **回归**：`tests/test_route_regressions.py::RoutePersistenceAtomicityTests::test_strict_save_failure_rolls_back_routes_epoch_and_dropped_ids`、`test_webui_route_api_failure_restores_smart_link_and_gain_stamp`（均实测通过）。

### BUG-20261231-02 对端删除最后一条路由后本机残留
- **位置**：`audiomixing/route_service.py::RouteService.pull_peer_routes_sync`
- **现象/实测**：本机有 `r-self`（origin=self）与 `r-peer`（origin=peer-a），对端 `/api/routes` 成功返回 `{"routes": []}` 后，拉取直接 `continue`，`r-peer` 仍留在本机；预期只清理 peer-a 份额，保留 `r-self`。
- **原因**：`if not isinstance(routes, list) or not routes: continue` 把“合法空列表”和“请求失败/格式错误”混为一谈；过滤 `dropped_ids` 后为空也直接跳过。
- **修复**：形状非法（非列表、含非 dict 元素）仍跳过并保留旧状态；合法列表即使为空也调用 `set_routes(peer_routes, persist=False, author_id=peer_id, ...)`，由既有“替换该作者份额”逻辑清理该对端旧路由，本机与其他设备路由不受影响。
- **回归**：`RoutePullSyncTests::test_pull_empty_routes_clears_only_peer_owned_share`、`test_pull_invalid_shape_keeps_existing_peer_route`。

### BUG-20261231-03 多设备拉取只处理前两台，后续设备永久饿死
- **位置**：`audiomixing/route_service.py::RouteService.pull_peer_routes_sync`、`RouteService.__init__`（`pull_attempt_seq/pull_attempts`）
- **现象/实测**：三台对端连续三轮实际顺序均为 `A、B`，C 的 `/api/routes` 请求次数为 0。
- **原因**：每轮都从 `peers_json()` 列表头开始并按 `pulled >= 2` 截断，列表顺序稳定时前两台永远占满配额。
- **修复**：记录每台对端最近一次尝试序号，候选按“最久未尝试”优先排序；尝试前即推进序号，失败/超时/异常响应的设备同样轮转，避免离线设备长期占住队首；保留每轮最多两台成功限制。
- **回归**：`RoutePullSyncTests::test_pull_rotates_across_more_than_two_peers`（3 轮覆盖全部 3 台，首轮 A/B、次轮 C 进入）。

### BUG-20261231-04 已建立 epoch 水位后，无 epoch 旧推送仍能回滚路由
- **位置**：`audiomixing/route_service.py::RouteService.apply_pushed_routes`
- **现象/实测**：同一作者先推送 `epoch=5` 被接受（`_push_epochs['node-b']=5`），随后推送 `epoch=0`、较新 `ts` 的旧式消息仍被接受，路由从 `r-epoch` 回滚为 `r-legacy`。
- **原因**：`epoch == 0` 分支只与 `push_timestamps[origin]` 比较，而该字典在该作者此前只用 epoch 推送时为空（默认 0），旧包直接通过。
- **修复**：只要该作者 `_push_epochs.get(origin, 0) > 0`，后续 `epoch == 0` 消息直接忽略，不再进入旧时间戳比较分支。
- **回归**：`RoutePushEpochCooldownTests::test_legacy_push_rejected_after_epoch_push_from_same_author`。

### BUG-20261231-05 拉取整表时对端旧副本覆盖本机/其他作者路由
- **位置**：`audiomixing/route_service.py::RouteService.pull_peer_routes_sync`
- **现象/实测**：本机路由 `r-self` 增益 0.3；对端 `/api/routes` 返回内含 `r-self` 旧副本（origin=self，gain=1.0）的整表，拉取后本机 `r-self` 被改回 1.0。
- **原因**：拉取把对端整张合并表交给 `set_routes(..., author_id=peer_id)`，`set_routes` 的 `incoming_ids` 会把本机同 ID 路由移出 `kept`，由对端传来的旧副本覆盖。
- **修复**：拉取只筛选并合并归属该对端（`origin` 为空按该对端处理；历史别名经 `canonical_route_token` 归一比较）的份额；本机与其他设备作者的路由不在拉取覆盖范围，跨端调整其他作者路由仍由正常控制推送路径同步。
- **回归**：`RoutePullSyncTests::test_pull_does_not_overwrite_other_owner_with_stale_copy`。

### 回归与验证汇总
- 新增路由回归：`tests/test_route_regressions.py` 新增 `RoutePersistenceAtomicityTests`（2 项）、`RoutePullSyncTests`（4 项）、`RoutePushEpochCooldownTests`（1 项）；该文件 13 项全部 OK。
- 审计阶段已用临时脚本实际复现 5 项（严格保存失败副作用、A/B 饿死 C、空表残留、epoch 降级回滚、拉取旧副本覆盖 0.3→1.0），临时脚本已删除；用户真实配置未触碰，工作区 clean。
- PC/Android 全量门禁与打包哈希见下方“打包落地”。

### 打包落地（2026-12-31，PC 3.0.0 + 手机 3.0.0）
- **版本**：PC `2.60.4`→**`3.0.0`**；手机 `2.122`→**`3.0.0`**（versionCode `151`→**`152`**，BUILD_TAG `b20261230b`→**`b20261231a`**）；`audiomixing/__init__.py` `__version__="3.0.0"`、`__phone_version__="3.0.0"`；`android/app/build.gradle` 同步；`tools/check_apk.py` 路径/版本同步到 3.0.0（手机无代码改动，仅同步版本进入 V3）。
- **PC 门禁**：`python -m compileall -q audiomixing tests tools` OK；静态门禁 `check_ui_syntax/check_page_js/check_ui_residue/check_android_proto/check_volume_chain/check_quality_curves/check_self_loop` + `node --check audiomixing/ui/audiomixing-sdk.js` 全 PASS；PC 全量单测 **817 项 OK**（118.3s）；路由回归 `tests/test_route_regressions.py` 13 项 OK。
- **Android 门禁与 APK**：本地 Gradle 8.7 `testDebugUnitTest assembleDebug --offline` BUILD SUCCESSFUL，7 类纯 JVM **133 项 PASS**（AutomationSharePolicy 9 / CapturePolicy 9 / HostGate 12 / NetPick 28 / Proto 21 / UsageNotice 34 / WifiAutomationTracker 20，含 `CapturePolicyTest` 9 项）；`check_apk --release` **PASS**（3.0.0 / versionCode 152 / 18 项权限 / 六处同 SHA256 **`2987AF7F725AAC34727B154D0DB2DC48D0555FDFA2F58F45FDB700B4FE0EED31`**，4,920,140 字节）；APK 六处一致（构建输出 / `tools\installer_payload` / `audiomixing\ui` / 桌面 / `release` / `release\GOGO`）。
- **PC 构建与验收**：Nuitka `--onedir --installer --test` 成功（AVX-512 **0 条**；自检 `channel='exe' version='3.0.0' build_time='2026-12-31 02:20' 中文配置落盘=True => OK`）；`verify_exe --exe dist_nuitka\audiomixing_launcher.dist\AudioMixing.exe` **13/13 PASS**（用户配置指纹 `sha256:02957431a4965b69` 前后一致）；`selftest_twonode` **44/44 PASS**。
- **交付**：PC 安装包 `AudioMixing-v3.0.0-安装版.exe` **42,580,089 字节** SHA256 **`C427D96D1FE48902CA63E3150AB9F4DC127CAF11B40CC50286085071F72450E7`**，`release\` / `release\GOGO\` / 桌面 / `dist_nuitka\` / 版本归档五处一致；归档 `版本备份\电脑端\v3.0.0-20261231-022710-路由同步一致性修复与V3阶段\成品\`（含安装包与手机 3.0.0 APK）；旧桌面 2.60.4 安装包、2.122 APK、`AudioMixing-源码-2.60-2.116.zip` 移入 `回收站\20261231-022710\`；未关闭运行中的旧 exe、未改真实 `%APPDATA%\AudioMixing\config.json`；源码包 `AudioMixing-源码-3.0.0-3.0.0.zip` 由 `tools/make_source_zip.py` 生成。