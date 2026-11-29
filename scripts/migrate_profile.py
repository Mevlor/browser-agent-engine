#!/usr/bin/env python
"""把现有 Chrome 用户数据目录迁移（复制）为自动化专用 Profile。

用法：
  python scripts/migrate_profile.py \
      --source "C:\\Users\\Admin\\AppData\\Local\\Google\\Chrome\\User Data" \
      --profile account_d --port 9225 --name "账号 D"

规则（对应设计文档 6.3）：
  1. 迁移前必须关闭正在使用该目录的 Chrome，脚本会检测并拒绝执行；
  2. 只复制、不移动，原始目录完整保留；
  3. 目标目录已存在则中止，不覆盖任何数据；
  4. 不复制缓存目录与浏览器单实例锁文件。
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cli_common import bootstrap  # noqa: E402

import psutil  # noqa: E402

from app.managers.profile_manager import ProfileManager  # noqa: E402

IGNORE_PATTERNS = (
    "Cache",
    "Code Cache",
    "GPUCache",
    "ShaderCache",
    "GrShaderCache",
    "DawnGraphiteCache",
    "DawnWebGPUCache",
    "SingletonLock",
    "SingletonCookie",
    "SingletonSocket",
    "lockfile",
)


def chrome_using(source: Path) -> list[int]:
    target = os.path.normcase(os.path.abspath(source))
    pids: list[int] = []
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            if (proc.info.get("name") or "").lower() not in ("chrome.exe", "chrome"):
                continue
            for arg in proc.info.get("cmdline") or []:
                if arg.startswith("--user-data-dir="):
                    path = os.path.normcase(os.path.abspath(arg.split("=", 1)[1].strip('"')))
                    if path == target or path.startswith(target + os.sep):
                        pids.append(proc.info["pid"])
                    break
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return pids


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="迁移已有 Chrome 登录状态到自动化 Profile")
    parser.add_argument("--source", required=True, help="Chrome 的 User Data 目录（含 Default 子目录）")
    parser.add_argument("--profile", required=True, help="新 Profile ID，例如 account_d")
    parser.add_argument("--port", required=True, type=int, help="独立调试端口")
    parser.add_argument("--name", default="", help="显示名称")
    args = parser.parse_args(argv)

    source = Path(args.source).expanduser().resolve()
    if not (source / "Default").is_dir():
        print(f"[FAIL] {source} 下没有 Default 目录，请确认这是 Chrome 的 User Data 目录")
        return 1

    running = chrome_using(source)
    if running:
        print(f"[FAIL] 仍有 Chrome 在使用该目录（PID: {running}），请先完全退出 Chrome 后重试")
        return 1

    settings = bootstrap()
    target = settings.profiles_dir / args.profile
    if target.exists() and any(target.iterdir()):
        print(f"[FAIL] 目标目录已存在且非空，拒绝覆盖: {target}")
        return 1

    pm = ProfileManager(settings)
    if any(p.id == args.profile for p in pm.list_profiles()):
        print(f"[FAIL] Profile ID 已存在: {args.profile}")
        return 1

    print(f"复制 {source} -> {target}（缓存目录已跳过，原始目录不受影响）...")
    target.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        source,
        target,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns(*IGNORE_PATTERNS),
    )

    profile = pm.create_profile(
        {
            "id": args.profile,
            "name": args.name or args.profile,
            "port": args.port,
            "user_data_path": str(target),
        }
    )
    print(f"[OK] 已创建 Profile: {profile.id} (port={profile.port}, dir={profile.user_data_path})")
    print("下一步：python scripts/start.py %s --url https://example.com 然后人工确认登录状态" % profile.id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
