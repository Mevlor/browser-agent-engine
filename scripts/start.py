#!/usr/bin/env python
"""按需启动 Profile 浏览器。

用法：
  python scripts/start.py --list
  python scripts/start.py account_a
  python scripts/start.py account_a account_b --url https://example.com
  python scripts/start.py --all

注意：只有显式指定的 Profile 才会启动，系统不会预启动全部 Profile。
脚本退出后浏览器保持运行（受 browser.keep_alive 影响），可用 stop.py 关闭。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cli_common import bootstrap, print_status_table, resolve_targets  # noqa: E402

from app.managers.profile_manager import ProfileManager  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="启动 Browser Agent Engine 的指定 Profile")
    parser.add_argument("profiles", nargs="*", help="Profile ID，可传多个")
    parser.add_argument("--all", action="store_true", help="启动所有已启用的 Profile")
    parser.add_argument("--url", default="", help="启动后在每个 Profile 中打开的页面")
    parser.add_argument("--list", action="store_true", help="只打印状态，不启动")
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
            status = pm.start_profile(profile_id)
            print(f"[OK] {profile_id} -> {status.status.value} (port={status.port}, pid={status.pid})")
            if args.url:
                page = pm.open_url(profile_id, args.url)
                print(f"     {page['url']} | {page['title']}")
        except Exception as exc:
            failed += 1
            print(f"[FAIL] {profile_id}: {exc}")

    print()
    print_status_table(pm, targets)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
