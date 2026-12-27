# AudioMixing

[中文](README.md) | [English](README.en.md)

> Two people, two headsets, one game or one movie — together.

LAN only. No server, no account.

**Requirements**: Windows 10/11 x64 (portable exe / installer) · Android 7.0+ (APK, minSdk 24; mainly validated on Android 8.0+ devices).

[⬇️ Download for Windows](https://github.com/haop2922-ai/AudioMixing/releases) · [⬇️ Download for Android](https://github.com/haop2922-ai/AudioMixing/releases)

✅ The build gate runs the current test set (unit tests + 44 two-node checks + 13 exe acceptance checks) and refuses to produce an exe if any fail

## How it differs from other audio forwarding tools

Most tools in this space work like a radio station: one computer broadcasts, every
other device is a receiver. That is a one-way star. AudioMixing is **symmetric**:

- Every computer can be both a source and a speaker;
- The routing table is shared across the LAN — change it on any machine and every
  machine picks it up;
- Each route has its own mute and volume;
- Audio coming in over Bluetooth from a phone can be used as a source and forwarded
  to another room;
- One computer can play to several headsets at once (useful for local co-op);
- Broadcast and listen-only are mutually exclusive — either you talk or you listen,
  so a loop cannot form by construction;
- Phones can act as speakers in two ways: a web page (scan a QR code, install
  nothing) or the native app (lower latency).

## Feature overview (version numbers: see `audiomixing/__init__.py` and `android/app/build.gradle`)

- **Point-to-point**: bidirectional routes between two devices; per-route mute and volume; "Smart connect" (智连) auto-accepts incoming listen requests;
- **Broadcast / listen-only**: one-to-many, one-way; mutually exclusive with listen-only to prevent loops; system audio, a specific app or a microphone can be the source;
- **Phone as speaker / phone as source**: web listener from a QR code (Saver / Balanced / Quality tiers) or the native app; phone mic or system audio can also be sent to the PC;
- **Zones (public / private)**: several devices form one sound space with automatic full-duplex audio; private zones are invite-only via a server device plus a two-way allow-list;
- **Sound Control (formerly "Multi-headphone") and multi-output**: one PC feeds several headsets / speakers at once; whole-desktop capture and per-app capture;
- **Automation and triggers**: triggered by Wi-Fi connect / disconnect, hotkeys or app start; rules are edited on the PC and can be pushed to a phone for read-only execution;
- **Audio quality and adaptive link**: Opus encoding (phone→PC), automatic quality tiers, adaptive jitter buffer (40 ms floor), loss-recovery redundancy;
- **Wireless-debugging Elevated capture (no prompt)**: pair wireless debugging once, then capture internal audio via REMOTE_SUBMUX (Android);
- **LAN auto-update**: devices advertise new versions, verify size and SHA256, then update; phones with paired wireless debugging can install silently;
- **Languages / themes / permission hub**: Chinese, English, Japanese, Korean; light/dark × 4 accent colours (8 themes); a complete 18-permission guide on Android (including the optional, off-by-default floating monitor);
- **Optional link monitor overlay**: a click-through, 30–100% opacity widget on Android (background + active links only: active point-to-point devices, zone members, listen-only broadcast sources, gray "no feedback" for broadcast sending; larger, crisper rings/text in 2.105; in 2.106 a settings toggle temporarily disables click-through so you can drag it anywhere and snap to the left/right/top/bottom edge, plus horizontal/vertical layouts — it stays fully visible at edges instead of hiding) and a click-through always-on-top mini window on PC (2.58 GDI+ anti-aliasing + DPI scaling; in 2.59 when docked to the left/right edge each ring collapses to a colored dot — green/yellow/red filled, hollow gray for unknown/no feedback; 2.59.1 also snaps to the top/bottom edge with an automatic horizontal layout and horizontal dot row — expanding to the full window on hover and collapsing when the mouse leaves, dots stay visible while click-through; a settings checkbox / tray item temporarily disables click-through so you can drag it and snap to any edge; left sidebar width adapts to the window (204px–256px instead of a fixed 172px, with no horizontal scrollbar) and all scrollbars use a TRAE-style thin rounded translucent theme-aware thumb (9px, no track/arrows, consistent in the main panel and the embedded Diagnose page); the sidebar is grouped per user sketch: Tools▼ (Allow firewall / Diagnose with 12 section nodes in two columns / Recover sound) and Settings▼ (9 section titles — Appearance & theme / Node name / Mini overlay / Launch at login / Link preference / Advanced settings / Ports / Version & run / Device map — followed by Report a bug / Phone QR); clicking the "Settings" / "Diagnose" big titles opens the corresponding page at the top (the matching title highlights), and each title keeps a ▼ expand/collapse button on its right (collapsing rotates the arrow to ▶, the state is remembered and re-expands when entering the page); clicking or double-clicking a section node switches to the page and jumps to that section with highlight (sections are no longer hidden/dimmed); the settings page keeps only common items (appearance, preset theme colors, name, mini overlay, autostart, link preference) while technical options (LAN token / Audio & codec / Start method / USB connection (advanced) / AI control (MCP)) are shown directly in 5 expanded blocks without folds; long explanations and the ports/relationship cards only appear in Detailed mode; the Diagnose nodes cover 12 key sections (Processes / Adapter / This PC / Peers / Routes / Sender / Quick-start self-check / Receiver / Player / Bluetooth / Network self-check / Recent logs; abnormal sections marked yellow); the in-page Diagnose fold is kept only for the in-place diagnose view in Monitor mode; diagnose sections are plain vertical blocks without card chrome; the sidebar scrolls when the window is not tall enough; the monitor rail's Diagnose opens in place without page jumps and grays out for 10 s; settings / tray toggle);
- **Monitoring / diagnostics / network self-check / reporting**: monitor page, one-click diagnostic zip, network self-check, report page;
- **Local MCP interface**: a local stdio MCP server so AI clients can read device / routing state and adjust volume (optional).
- **UI skins / public API v1 / headless mode (v2.60)**: drop-in skin folder for light theming or a full replacement front-end; `/api/v1` public API + JS SDK; `--headless` runs only the engine and API.

> Zones, automation, silent upgrades and auto-update require **both ends on a recent version**; old peers fall back by field and cannot use the new features.

## Who this is NOT for

- You only need "PC audio to my phone" — a dedicated tool for that is less effort;
- You need to cross networks or use a relay — this project is LAN-only on purpose;
- You need macOS, Linux or iOS — Windows + Android only;
- You need lossless, guaranteed-glitch-free professional audio — ordinary Wi-Fi
  cannot promise that, and this is not an audio interface.

## Known limits and boundaries

- **Windows 10/11 x64 + Android 7.0+ (minSdk 24) only** — no macOS, Linux or iOS;
- **LAN only**: no cross-network, NAT traversal, relay server or account sync;
- Audio quality depends on Wi-Fi, router, device performance and system power saving; "lossless" and "never stutters" are not promised; this is not a professional audio interface;
- Phone system-audio capture needs screen-cast consent or paired wireless debugging; behaviour differs by model / ROM;
- The app **never changes** system firewall / routes / DNS / proxy / hosts, and never turns on USB tethering or hotspot; firewall allow-listing is triggered manually by the user and needs admin confirmation;
- Phone automation is read-only (edited on the PC, executed on the phone); without paired wireless debugging, capture / silent upgrades still need system consent or user confirmation;
- Auto-update: phones without paired wireless debugging still need to confirm in the system installer; PC updates require user confirmation — never silent;

## Quick start

### Scenario 1: two computers

```text
1. Run AudioMixing on both machines (the exe or start.bat)
2. Right-click the tray icon → "Allow through firewall" (admin) → Yes
3. The console opens at http://127.0.0.1:17800
4. On the machine that wants to listen, add a route: [the other PC] → [this PC]
```

### Scenario 2: phone as a speaker

```text
1. Turn on "Broadcast my sound" on the PC
2. Scan the QR code on the console → open the listener page → tap Start
   or: install the APK → tap "🔊 Speaker"
3. Web listeners can pick one of three quality tiers: Saver / Balanced / Quality
```

### Scenario 3: one PC, two headsets

```text
Console → "Sound Control" (formerly Multi-headphone) → tap cards in Simple view, or cells in the matrix
(The system default device plays directly and is never duplicated)
```

### Scenario 4: zones (public / private)

```text
1. Turn on "Zone" on each device → they join the public zone (automatic full-duplex within the zone)
2. For isolation: one device hosts a private zone → invite the others (two-way allow-list)
3. Zone members are mute-send by default; tap "Play" (出声) on the device that should speak
```

Full instructions and known limits: [docs/使用说明.md](docs/使用说明.md) (Chinese). Docs are consolidated into 5 entry files; see the navigation block at the top of each.

## Firewall and ports

Allow these on first run (LAN only, not exposed to the internet):

| Port | Protocol | Purpose |
|---|---|---|
| 17830 | UDP | LAN device discovery (must match on both ends) |
| 47831 | UDP | Point-to-point audio |
| 47832 | UDP | Broadcast audio |

> To open the console or the listener page from a phone or another PC, also allow
> **TCP 17800** (the panel port). The tray item "Allow through firewall" creates all
> of these rules at once.

### Windows steps

1. Windows Security → Firewall & network protection → Advanced settings;
2. Inbound Rules → New Rule → Port → UDP;
3. Specific local ports: `17830, 47831, 47832` → Allow the connection;
4. Tick "Private networks" only → name it `AudioMixing`;
5. Repeat for TCP `17800` if phones should open the panel.

### Troubleshooting

If devices cannot find each other, check in this order:

1. Both devices are on the **same subnet** (e.g. both `192.168.1.x`);
2. The router does not have **AP isolation / guest network** enabled;
3. The three UDP ports above are allowed;
4. Still nothing? Enter the PC's IP manually under "Settings → Discovery" on the phone.

## Design trade-offs

- **Point-to-point and broadcast are two separate mechanisms.** Routes are
  bidirectional and need no cooperation from the peer; broadcast is one-way and only
  plays on devices that enabled listen-only.
- **One writer per sound card.** Multiple routes to the same output device are mixed
  and written once; two independent renderers would step on each other and destroy
  audio quality.
- **Broadcast and listen-only are mutually exclusive.** Listen-only stops only the
  broadcast sender; normal routes keep working.
- **Bitrate tiers on the phone side.** Web listeners choose between three tiers:

  | Tier | Sample rate / channels | Approx. bitrate | Good for |
  |---|---|---|---|
  | Saver | 24 kHz mono | 47 KB/s | Game footsteps, weak Wi-Fi, long sessions |
  | Balanced (default) | 48 kHz mono | 94 KB/s | Video, meetings, everyday use |
  | Quality | 48 kHz stereo | 188 KB/s | Music, strong Wi-Fi |

  > The native Android listener uses point-to-point RTP at 48 kHz stereo and is not
  > affected by these tiers. If the web listener stutters, switch to Saver first,
  > then check router signal and interference.

## Monitoring and diagnostics

- The monitor page shows channel, source, target, bytes, latency, buffer, packet
  loss, clock drift, and the web listener's current tier and real bitrate;
- The "Diagnostics" page downloads a zip bundle with logs, config, device list and
  network self-checks;
- The "Report" page generates and copies diagnostic information locally (includes the diagnostic bundle; reuses the last one within 60 s);
- Every fix is documented (location / cause / change / regression test) in
  [docs/BUG修复明细.md](docs/BUG修复明细.md) (Chinese).

## MCP interface (let AI drive Audio Mixing)

A built-in MCP server (standard library only, local stdio, no third-party dependencies)
lets AI clients read device/routing state and control volume.

```bash
python tools/audiomixing_mcp.py --print-config   # print mcpServers config for your AI client
python tools/audiomixing_mcp.py --selftest       # self-test (Audio Mixing must be running)
```

Code: audiomixing/mcp_server.py, tools/audiomixing_mcp.py.
Docs: `docs/开发与设计.md` §6.4 (Chinese).

## UI skins, public API v1 and headless mode (v2.60)

- **Light theming**: drop a skin folder into `%APPDATA%\AudioMixing\skins\<id>\` and use `tokens` / `css` in `skin.json` to override colours and styles; built-in pages pick it up automatically (`/skin/active.css`).
- **Full page replacement**: add `"index": "index.html"` to `skin.json` and `/` serves your own page (control the PC via `/ui/audiomixing-sdk.js` and `/api/v1/*`).
- **Enable**: `AudioMixing.exe serve --skin <id>` or env `AUDIOMIXING_SKIN=<id>`; invalid / incompatible skins fall back to the built-in UI; safe mode `--no-skin` (`AUDIOMIXING_NO_SKIN=1`).
- **Public API v1**: `GET /api/v1/health`, `GET /api/v1/capabilities`; local calls need no token; remote calls use `X-AudioMixing-Token` or `Bearer`; writes are same-origin + token protected.
- **Headless mode**: `AudioMixing.exe serve --headless` (or `AUDIOMIXING_HEADLESS=1`) runs only the engine + HTTP API; listens on `127.0.0.1` by default.
- Opt-in for third-party designers / developers; without a skin the default UI, features, config and protocol are unchanged.
  Full guide: the UI replacement guide attached to the release and [docs/开发与设计.md](docs/开发与设计.md).

## Building it yourself

```bash
# Windows + Python 3.11+
python -m pip install nuitka numpy pyogg opuslib_next qrcode pillow
python tools/build_nuitka.py          # output: dist_nuitka\AudioMixing.exe (~40 MB, one file)
```

**Why Nuitka instead of PyInstaller:** PyInstaller's one-file mode extracts itself
into a temp directory at startup. Some security tools (Huorong HIPS, game overlays)
block that and the app dies with `Could not create temporary directory!`. Switching
packagers avoids the interception entirely.

⚠️ Use the **python.org** build of Python. The Microsoft Store build lacks linkable
library files and Nuitka cannot compile against it.

⚠️ Do not run the delivered exe from a directory that is rebuilt constantly — some
security tools block that path. See [docs/开发与设计.md](docs/开发与设计.md) and
[docs/BUG修复明细.md](docs/BUG修复明细.md) (Chinese).

Code layout:

```text
audiomixing/
  engine.py          core: devices, routes, sinks, passthrough, multi-output
  net/rtpaudio.py    RTP send/receive, jitter buffer, clock alignment
  net/discovery.py   LAN discovery (UDP 17830; audio ports come from the beacon)
  audio/             WASAPI capture/render, Opus, capture sharing, multi-output
  webui.py           console, monitor, diagnostics over HTTP
  ui/                front-end pages
  bluetooth.py       the Bluetooth (A2DP sink) input path
audiomixing_launcher.py  launcher (tray, monitor window, single instance)
tools/               build, self-check and maintenance tools
```

## Tests and build gates

```bash
# Full unit test suite
python -m unittest discover -s tests

# Build gate: syntax check / full tests / page script check; aborts without an exe
python tools/build_nuitka.py --test
```

Test counts change between releases and are not hard-coded here; the build gate runs
the current test set: full unit tests, a two-node self-test (44 checks), exe acceptance
(13 checks), APK delivery checks (version / symbols / six identical copies) and static
UI gates.

Android build from a clean environment (JDK 17 + Android SDK Platform 34 / Build-Tools):

```bat
cd android
gradlew.bat testDebugUnitTest assembleDebug
```

The repository ships a Gradle Wrapper pinned to Gradle 8.7, so no global Gradle
installation is required.

## License

Apache License 2.0 — see [LICENSE](LICENSE).

Commercial use, modification, distribution and private use are permitted; keep the
copyright notice and the LICENSE file. The license history is documented in
[docs/使用说明.md](docs/使用说明.md) (Chinese).

## About AI involvement

The author independently defined the requirements, designed the architecture and did
all of the validation. AI was used to assist with coding.

The author is responsible for:

- All product positioning and feature trade-offs (symmetric routing, shared routing
  table, Sound Control multi-output, zones (public / private), automation, browser speaker);
- All architecture decisions (module boundaries, RTP transport, discovery design);
- All key trade-offs (single-writer mixing per sound card, broadcast/listen-only
  mutual exclusion to prevent loops, choosing Nuitka over PyInstaller to avoid
  security-tool interception);
- All validation (unit tests, pre-build gates, real-device regression);
- All issue/fix records (see [docs/BUG修复明细.md](docs/BUG修复明细.md)) and root-cause / recurrence-prevention checklists (see [docs/根因库与防复发清单.md](docs/根因库与防复发清单.md)) (Chinese).

AI assisted with: parts of the boilerplate code and some documentation wording.
Every AI-generated change was read, modified and tested by the author before merging.

## Author: haop2922 (HWHHYN)
