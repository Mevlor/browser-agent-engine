#!/usr/bin/env python
"""数据库与配置备份。

用法：
  python scripts/backup.py                  # 备份到 data/backups/，保留最近 14 份
  python scripts/backup.py --keep 30        # 保留最近 30 份
  python scripts/backup.py --dir D:/backup  # 指定备份目录
  python scripts/backup.py --no-prune       # 只备份，不清理历史

每次备份生成一个目录：
  data/backups/backup_20261129_103000/
  ├── browser_agent.db
  └── settings.json

SQLite 使用在线备份 API（不会锁住正在运行的服务），备份后做一次 integrity_check。
恢复方式：停服务 → 用备份目录里的 browser_agent.db 覆盖 data/browser_agent.db → 启动。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.config import load_settings  # noqa: E402


def _backup_db(source: Path, target: Path) -> None:
    src = sqlite3.connect(str(source))
    try:
        dst = sqlite3.connect(str(target))
        try:
            with dst:
                src.backup(dst)
            result = dst.execute("PRAGMA integrity_check").fetchone()
        finally:
            dst.close()
    finally:
        src.close()
    if not result or result[0] != "ok":
        raise RuntimeError(f"备份完整性校验失败: {result}")
    # 与源库保持一致的 WAL 模式，避免恢复后行为不同
    conn = sqlite3.connect(str(target))
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    finally:
        conn.close()


def _prune(target_dir: Path, keep: int) -> list[Path]:
    folders = sorted(
        (p for p in target_dir.iterdir() if p.is_dir() and p.name.startswith("backup_")),
        key=lambda p: p.name,
    )
    removed = folders[: max(0, len(folders) - keep)]
    for folder in removed:
        shutil.rmtree(folder, ignore_errors=True)
    return removed


def main(argv: list[str] | None = None) -> int:
    settings = load_settings(create_dirs=False)

    parser = argparse.ArgumentParser(description="备份 Browser Agent Engine 数据库")
    parser.add_argument("--dir", default=str(ROOT / "data" / "backups"), help="备份根目录")
    parser.add_argument("--keep", type=int, default=14, help="保留最近 N 份，默认 14")
    parser.add_argument("--no-prune", action="store_true", help="不清理历史备份")
    args = parser.parse_args(argv)

    source = Path(settings.database_path)
    if not source.is_file():
        print(f"[FAIL] 数据库不存在: {source}")
        return 1

    target_dir = Path(args.dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    folder = target_dir / f"backup_{stamp}"
    if folder.exists():
        print(f"[FAIL] 备份目录已存在: {folder}")
        return 1
    folder.mkdir(parents=True)

    try:
        _backup_db(source, folder / "browser_agent.db")
        config_path = settings.config_path
        if config_path and Path(config_path).is_file():
            shutil.copy2(config_path, folder / "settings.json")
        else:
            (folder / "settings.json").write_text(
                json.dumps(settings.to_json(), ensure_ascii=False, indent=2), encoding="utf-8"
            )
        # 凭据库：与 settings.json 同目录，存在就一起备份（含明文密码，备份目录勿外传）
        if config_path:
            credentials_path = Path(config_path).parent / "credentials.json"
            if credentials_path.is_file():
                shutil.copy2(credentials_path, folder / "credentials.json")
    except Exception as exc:
        shutil.rmtree(folder, ignore_errors=True)
        print(f"[FAIL] 备份失败: {exc}")
        return 1

    size_mb = sum(p.stat().st_size for p in folder.rglob("*") if p.is_file()) / 1024 / 1024
    print(f"[OK] 备份完成: {folder}（{size_mb:.1f} MB）")

    if not args.no_prune:
        removed = _prune(target_dir, max(1, args.keep))
        if removed:
            print(f"[OK] 清理旧备份 {len(removed)} 份")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
