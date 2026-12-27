"""★ 2.59.14：安装版卸载辅助（设置页卸载 + 调用 NSIS 卸载器）。

个人配置固定在 `%APPDATA%\\AudioMixing`（Windows 装在 C 盘时即 C 盘用户目录，独立于
安装目录；体积很小，实测 config.json 约 3KB、整个目录不到 1MB），升级或卸载重装不会丢。
卸载时是否删除个人配置由用户选择：
  · 设置页里勾选「同时删除个人配置」→ 传 `/DELETEUSERDATA`；
  · 不勾选 → 传 `/KEEPUSERDATA`；
  · 从控制面板直接卸载且未带参数 → NSIS 卸载器用中文对话框询问，默认保留。
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path


INSTALL_STATE_NAME = "install_state.ini"


def read_install_state(exe_path: str) -> dict:
    """★ 2.59.19：读取安装器写入的一次性安装方式标记（first / update）。

    NSIS Unicode 写出的 INI 可能是 UTF-16LE（带 BOM），也可能是 UTF-8；这里按字节读后
    自动判断。文件不存在/损坏返回空字典，绝不抛异常影响启动。
    """
    out: dict[str, str] = {}
    exe = str(exe_path or "")
    if not exe:
        return {}
    path = Path(exe).with_name(INSTALL_STATE_NAME)
    try:
        if not path.is_file():
            return {}
        raw = path.read_bytes()
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = raw.decode("utf-16", errors="ignore")
        else:
            text = raw.decode("utf-8-sig", errors="ignore")
        for line in text.splitlines():
            s = line.strip()
            if not s or s.startswith("[") or s.startswith(";"):
                continue
            if "=" not in s:
                continue
            key, val = s.split("=", 1)
            out[key.strip().lower()] = val.strip()
    except OSError:
        return {}
    mode = str(out.get("mode") or "").lower()
    if mode not in ("first", "update"):
        return {}
    return {
        "mode": mode,
        "previous_version": str(out.get("previous_version") or ""),
        "version": str(out.get("version") or ""),
    }


def consume_install_state(exe_path: str) -> dict:
    """读取并删除安装方式标记，保证只在安装后第一次启动提示一次。"""
    state = read_install_state(exe_path)
    if not state:
        return {}
    try:
        Path(exe_path).with_name(INSTALL_STATE_NAME).unlink()
    except OSError:
        pass
    return state


def dir_size(path: str) -> int:
    """统计目录内普通文件总字节数（只读；失败按 0 计，不抛异常）。"""
    total = 0
    try:
        root = Path(path)
        if not root.is_dir():
            return 0
        for base, _dirs, files in os.walk(root):
            for name in files:
                try:
                    total += (Path(base) / name).stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def installer_status(exe_path: str, config_dir_path: str = "") -> dict:
    """当前是不是安装版、卸载器在哪、个人配置目录与大小。

    判据：正在运行的 exe 必须叫 `AudioMixing.exe` 且同目录存在 NSIS 生成的
    `uninstall.exe`。便携 zip / 单文件没有 `uninstall.exe`，返回不可用。
    """
    out = {
        "available": False,
        "uninstaller": "",
        "install_dir": "",
        "config_dir": str(config_dir_path or ""),
        "config_bytes": 0,
        "error": "",
    }
    if config_dir_path:
        out["config_bytes"] = dir_size(config_dir_path)
    exe = str(exe_path or "")
    if not exe:
        out["error"] = "当前不是安装版（源码运行或找不到程序路径），无法在设置里卸载"
        return out
    p = Path(exe)
    out["install_dir"] = str(p.parent)
    if p.name.lower() != "audiomixing.exe":
        out["error"] = "当前不是安装版（程序文件名不是 AudioMixing.exe）"
        return out
    uninstaller = p.with_name("uninstall.exe")
    if not uninstaller.is_file():
        out["error"] = "当前不是安装版（程序目录没有 uninstall.exe），便携版直接删除文件夹即可"
        return out
    out["uninstaller"] = str(uninstaller)
    out["available"] = True
    return out


def uninstaller_flag(delete_config: bool) -> str:
    return "/DELETEUSERDATA" if delete_config else "/KEEPUSERDATA"


def spawn_uninstaller_after_exit(uninstaller: str, delete_config: bool = False,
                                 pid: int | None = None) -> None:
    """等当前进程退出后，用独立隐藏 PowerShell 启动 NSIS 卸载器。

    必须先等本进程退出：安装目录里的 exe/dll 正在被本进程占用，边跑边删只会删一半。
    卸载器是 GUI 版（中文页面）；带上 `/DELETEUSERDATA` 或 `/KEEPUSERDATA` 后
    不再重复询问是否删除配置。
    """
    target = str(uninstaller or "")
    if not target or not os.path.isfile(target):
        raise FileNotFoundError("卸载程序不存在：%s" % target)
    target_pid = int(pid if pid is not None else os.getpid())
    flag = uninstaller_flag(delete_config)

    def psq(value: str) -> str:
        return "'" + str(value).replace("'", "''") + "'"

    script = (
        "$targetPid = %d; $n = 0; "
        "while ((Get-Process -Id $targetPid -ErrorAction SilentlyContinue) -and $n -lt 200) "
        "{ Start-Sleep -Milliseconds 250; $n++ }; "
        "Start-Sleep -Milliseconds 300; "
        "Start-Process -FilePath %s -ArgumentList @(%s)"
    ) % (target_pid, psq(target), psq(flag))
    # 与 _schedule_restart 同款：不可以用 DETACHED_PROCESS(0x8)，否则无控制台时
    # PowerShell 会直接退出不执行；CREATE_NEW_PROCESS_GROUP(0x200) 可稳定存活。
    flags = 0x00000200 if os.name == "nt" else 0
    subprocess.Popen(
        ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script],
        creationflags=flags, close_fds=True,
    )
