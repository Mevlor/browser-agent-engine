#!/usr/bin/env python
"""关闭指定 Profile 的浏览器。

用法：
  python scripts/stop.py account_a
  python scripts/stop.py --all
  python scripts/stop.py --list
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cli_common import bootstrap, print_status_table, resolve_targets  # noqa: E402

from app.managers.profile_manager import ProfileManager  # noqa: E402
from app.utils.errors import BrowserNotRunning  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="关闭 Profile 浏览器（不删除用户数据目录）")
    parser.add_argument("profiles", nargs="*", help="Profile ID，可传多个")
    parser.add_argument("--all", action="store_true", help="关闭所有 Profile")
    parser.add_argument("--list", action="store_true", help="只打印状态")
    args = parser.parse_args(argv)

    settings = bootstrap()
    pm = ProfileManager(settings)

    targets = resolve_targets(pm, args.profiles, args.all)
    if args.list or not targets:
        print_status_table(pm)
        return 0

    failed = 0
    for profile_id in targets:
        try:
            status = pm.stop_profile(profile_id)
            print(f"[OK] {profile_id} -> {status.status.value}")
        except BrowserNotRunning:
            print(f"[SKIP] {profile_id} 未在运行")
        except Exception as exc:
            failed += 1
            print(f"[FAIL] {profile_id}: {exc}")

    print()
    print_status_table(pm, targets)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
