#!/usr/bin/env python3
"""publish_release.py — 用 GitHub REST API 创建 Release 并上传附件

用法:
    GH_TOK=<token> python tools/publish_release.py

只做三件事：建 release（tag 已存在则复用/更新正文）→ 上传附件 → 回读校验。
token 仅从环境变量读取，不落盘、不打印。
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

REPO = "haop2922-ai/AudioMixing"
TAG = "v2.47.0"
NAME = "Audio Mixing v2.47.0（PC）+ 手机端 v2.32"
TARGET = "main"
ASSETS = [
    (r"release\AudioMixing-v2.47.0.exe", "AudioMixing-v2.47.0.exe"),
    (r"release\GOGO\AudioMixing-手机版-v2.32.apk", "AudioMixing-手机版-v2.32.apk"),
]
BODY = """## 下载

| 文件 | 平台 | 说明 |
|---|---|---|
| **AudioMixing-v2.47.0.exe** | Windows 10/11 x64 | 单文件，双击即用，无需安装 |
| **AudioMixing-手机版-v2.32.apk** | Android 8.0+ | 手机端（versionCode 62） |

## 版本

- 电脑端 **v2.47.0**（`audiomixing/__init__.py: __version__ = "2.47.0"`）
- 手机端 **v2.32**（`versionName 2.32` / `versionCode 62`）

## 这一版改了什么

- 收口 2.46.27–30：多网卡本机令牌、旧 `listen` 兼容、静音统计/身份、
  设置事务与待重启端口、广播收听证据、同 IP 反查、蓝牙重启释放旧 A2DP。
- 2.47 基线核对：三档性能预算、按 App 采音、USB 自动触发、MCP 本地工具层、
  默认播放设备锁、Android HostGate / Opus FEC/PLC。
- 手机端 2.32 只有版本号/BUILD_TAG 变化，协议与音频行为不变。

## 怎么用（纯局域网，无账号）

1. 同一个 Wi-Fi 下，双击 exe → 面板地址形如 `http://<本机IP>:17800`
2. 手机装 APK（或用浏览器打开同一网址）→ 两端自动出现在彼此设备列表
3. 点设备卡上的「收听 / 送声音」互传声音；「广播我的声音」= 一台电脑喂多副耳机
4. 「多耳机」可同时选多块输出设备，并给每副单独调音量

## 校验（sha256）

```
7AEEF9D529CD404FB524F8F5D87EE3D9F5DFD7108837451008D19ED94FFCA8F9  AudioMixing-v2.47.0.exe        (22,887,424 B)
1D13ECD7074E8C519358E3FB50FCF66B0B9A315B55350FF05113D72B6CDB6496  AudioMixing-手机版-v2.32.apk  (460,853 B)
```

## 说明

- 本仓库只包含**源码**；可执行文件以本 Release 附件形式提供
- 无代码签名：首次运行 SmartScreen 点“更多信息 → 仍要运行”
- 蓝牙“播放中无声→重启恢复”的听感仍需真机确认
"""


def api(method: str, url: str, token: str, payload: dict | None = None,
        data: bytes | None = None, ctype: str = "application/json") -> tuple[int, dict]:
    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "audiomixing-release-script",
    }
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if data is not None:
        headers["Content-Type"] = ctype
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return r.status, json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw[:400]}


def main() -> int:
    token = os.environ.get("GH_TOK", "").strip()
    if not token:
        print("✗ 缺少 GH_TOK 环境变量")
        return 2

    # 1) 已存在则复用，否则新建
    code, rel = api("GET", f"https://api.github.com/repos/{REPO}/releases/tags/{TAG}", token)
    if code == 200:
        print(f"  · Release {TAG} 已存在（id={rel['id']}），更新正文")
        code, rel = api("PATCH", f"https://api.github.com/repos/{REPO}/releases/{rel['id']}",
                        token, {"name": NAME, "body": BODY})
        if code != 200:
            print("  ✗ 更新失败:", code, rel); return 1
    else:
        print(f"  · 创建 Release {TAG}")
        code, rel = api("POST", f"https://api.github.com/repos/{REPO}/releases", token, {
            "tag_name": TAG, "target_commitish": TARGET, "name": NAME,
            "body": BODY, "draft": False, "prerelease": False,
        })
        if code not in (200, 201):
            print("  ✗ 创建失败:", code, rel); return 1
    rid = rel["id"]
    print(f"  ✓ Release id={rid}  {rel.get('html_url')}")

    # 2) 上传附件（已存在同名则先删）
    code, existing = api("GET", f"https://api.github.com/repos/{REPO}/releases/{rid}/assets", token)
    have = {a["name"]: a["id"] for a in (existing if isinstance(existing, list) else [])}
    ok = 0
    for path, name in ASSETS:
        if not os.path.isfile(path):
            print(f"  ✗ 文件不存在: {path}"); continue
        size = os.path.getsize(path)
        if name in have:
            api("DELETE", f"https://api.github.com/repos/{REPO}/releases/assets/{have[name]}", token)
        print(f"  ↑ 上传 {name}（{size/1048576:.2f} MB）…")
        with open(path, "rb") as f:
            blob = f.read()
        url = (f"https://uploads.github.com/repos/{REPO}/releases/{rid}/assets"
               f"?name={urllib.parse.quote(name)}")
        c, res = api("POST", url, token, data=blob, ctype="application/octet-stream")
        if c in (200, 201):
            print(f"    ✓ {res.get('name')}  {res.get('size')} B  state={res.get('state')}")
            ok += 1
        else:
            print(f"    ✗ 上传失败 {c}: {str(res)[:300]}")

    # 3) 回读校验
    code, rel2 = api("GET", f"https://api.github.com/repos/{REPO}/releases/{rid}", token)
    print("\n=== 回读校验 ===")
    print(f"  tag: {rel2.get('tag_name')}  name: {rel2.get('name')}")
    print(f"  draft={rel2.get('draft')} prerelease={rel2.get('prerelease')} 页面: {rel2.get('html_url')}")
    for a in rel2.get("assets", []):
        print(f"  · {a['name']}  {a['size']} B  ↓ {a['browser_download_url']}")
    return 0 if ok == len(ASSETS) else 1


if __name__ == "__main__":
    sys.exit(main())
