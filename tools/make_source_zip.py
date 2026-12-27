# -*- coding: utf-8 -*-
"""打源码包：电脑端 + 手机端 + 文档。

    python tools/make_source_zip.py
    python tools/make_source_zip.py --out D:\\某处\\AudioMixing-源码.zip

★ 为什么要有这个脚本：以前手工挑文件，漏过根目录的 `audiomixing_launcher.py`，
于是源码包里的 `start.bat` 第三级回退（没有 exe 时 `python audiomixing_launcher.py`）
必然失败。这里把"根文件清单"写死，并用一条自检保证启动器和 start.bat 都在包里。

结构与排除清单见 `docs/开发与设计.md`。
"""

from __future__ import annotations

import argparse
import fnmatch
import pathlib
import re
import sys
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
INIT = ROOT / "audiomixing" / "__init__.py"

# 根目录必须进包的文件（★ 少一个都可能在"源码直接运行"时炸）
ROOT_FILES = (
    "README.md",
    "README.en.md",
    "LICENSE",
    "NOTICE",
    "start.bat",
    "audiomixing_launcher.py",   # ★ start.bat 第三级回退靠它
    ".gitignore",
)

EXCLUDE_DIRS = {
    "release", "dist_nuitka", "dist", "版本备份", "Mac版交接", "promo", "dev",
    ".tmp", ".git", ".trae", ".screenshots", ".vscode", "__pycache__", "build",
    ".gradle", "out", "selfcheck", "screenshots", "node_modules", ".idea",
    "testmedia", "adb-logs", "installer_payload",
}
EXCLUDE_FILES = (
    "*.apk", "*.pyc", "*.pyo", "*.exe", "*.dll", "*.log", "*.zip",
    "local.properties", "_buildmeta.py", "*.idsig", "*.jks", "*.keystore",
    "audiomixing_mcp.README.md", "更新说明-*.md",
)

# 文档只收 docs/ 下 5 份入口 md（旧 docs/images 已清理，缺失时自动跳过）；其余散文件不再进包。
DOC_FILES = (
    "使用说明.md",
    "开发与设计.md",
    "BUG修复明细.md",
    "根因库与防复发清单.md",
    "版本分类与索引.md",
)


def version() -> tuple[str, str]:
    text = INIT.read_text(encoding="utf-8")
    pc = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    phone = re.search(r'__phone_version__\s*=\s*"([^"]+)"', text)
    return (pc.group(1) if pc else "0.0.0", phone.group(1) if phone else "0.0.0")


def skipped(rel: pathlib.PurePath) -> bool:
    if set(rel.parts) & EXCLUDE_DIRS:
        return True
    return any(fnmatch.fnmatch(rel.name, pat) for pat in EXCLUDE_FILES)


def add_tree(zf: zipfile.ZipFile, src: pathlib.Path, arc_root: str,
             only_suffixes: set[str] | None = None) -> int:
    count = 0
    for path in src.rglob("*"):
        if path.is_dir():
            continue
        rel = path.relative_to(ROOT)
        if skipped(rel):
            continue
        if only_suffixes and path.suffix.lower() not in only_suffixes:
            continue
        arc = pathlib.PurePosixPath(arc_root) / pathlib.PurePosixPath(*path.relative_to(src).parts)
        zf.write(path, str(arc))
        count += 1
    return count


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    pc, phone = version()
    out = pathlib.Path(args.out) if args.out else (
        pathlib.Path.home() / "Desktop" / ("AudioMixing-源码-%s-%s.zip" % (pc, phone)))

    missing = [name for name in ROOT_FILES if not (ROOT / name).is_file()]
    if missing:
        print("缺少根文件：%s" % ", ".join(missing))
        return 1

    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for name in ROOT_FILES:
            zf.write(ROOT / name, "电脑端/" + name)
        add_tree(zf, ROOT / "audiomixing", "电脑端/audiomixing")
        add_tree(zf, ROOT / "tests", "电脑端/tests")
        add_tree(zf, ROOT / "tools", "电脑端/tools")
        add_tree(zf, ROOT / "android", "手机端")
        for name in DOC_FILES:
            zf.write(ROOT / "docs" / name, "文档/" + name)
        add_tree(zf, ROOT / "docs" / "images", "文档/images", {".gif", ".png", ".jpg", ".jpeg", ".svg"})

    # 自检：start.bat 的三级回退所需的启动器必须在包里
    with zipfile.ZipFile(out) as zf:
        names = set(zf.namelist())
        need = {"电脑端/audiomixing_launcher.py", "电脑端/start.bat",
                "电脑端/audiomixing/ui/kit.js", "手机端/app/src/main/AndroidManifest.xml"}
        lost = sorted(need - names)
    if lost:
        print("自检失败，包里缺少：%s" % lost)
        return 1

    print("已生成 %s（%d 个文件，共 %.1f MB）" % (
        out, len(names), out.stat().st_size / 1048576.0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
