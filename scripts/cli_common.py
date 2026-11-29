"""脚本公共入口：把 backend 加入 sys.path、加载配置、打印状态表。"""

from __future__ import annotations

import sys
import unicodedata
from pathlib import Path
from typing import Iterable

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import load_settings  # noqa: E402
from app.managers.profile_manager import ProfileManager  # noqa: E402
from app.utils.logger import configure_logging  # noqa: E402


def bootstrap() -> "object":
    settings = load_settings()
    configure_logging(settings)
    return settings


def _width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - _width(text))


def print_status_table(pm: ProfileManager, profile_ids: Iterable[str] | None = None) -> None:
    ids = list(profile_ids) if profile_ids else [p.id for p in pm.list_profiles()]
    headers = ("ID", "名称", "状态", "端口", "PID", "当前任务")
    rows = []
    for pid in ids:
        try:
            st = pm.get_profile_status(pid)
        except Exception as exc:
            rows.append((pid, "-", "ERROR", "-", "-", str(exc)[:40]))
            continue
        rows.append(
            (
                st.profile_id,
                st.name,
                st.status.value,
                str(st.port),
                str(st.pid or "-"),
                st.current_task_id or "-",
            )
        )

    widths = [max(_width(h), *(_width(r[i]) for r in rows)) if rows else _width(h) for i, h in enumerate(headers)]
    line = "  ".join(_pad(h, widths[i]) for i, h in enumerate(headers))
    print(line)
    print("-" * _width(line))
    for row in rows:
        print("  ".join(_pad(cell, widths[i]) for i, cell in enumerate(row)))


def resolve_targets(pm: ProfileManager, ids: list[str], all_flag: bool) -> list[str]:
    if all_flag:
        return [p.id for p in pm.list_profiles() if p.enabled]
    return ids
