"""产物与日志清理。

保留策略由 `storage.artifact_retention_days` 控制（默认 30 天）：
- 删除过期的 downloads/<task_id> 与 screenshots/<task_id> 目录；
- 删除过期的 task_logs 记录；
- 任务记录本身保留，避免历史查询断裂。
"""

from __future__ import annotations

import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from ..core.config import Settings
from ..utils.errors import TaskNotFound

if TYPE_CHECKING:  # pragma: no cover
    from ..managers.task_manager import TaskManager


def cleanup_artifacts(settings: Settings, task_manager: "TaskManager") -> dict:
    days = max(1, int(settings.storage.artifact_retention_days))
    # 统一用带时区的 UTC 比较：TaskInfo.finished_at 是 aware，目录 mtime 也需要补时区
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    removed_dirs: list[str] = []
    for base in (settings.downloads_dir, settings.screenshots_dir):
        if not Path(base).is_dir():
            continue
        for child in Path(base).iterdir():
            if not child.is_dir():
                continue
            finished = None
            try:
                task = task_manager.get_task(child.name)
                finished = task.finished_at
            except TaskNotFound:
                finished = None

            moment = finished or datetime.fromtimestamp(child.stat().st_mtime, tz=timezone.utc)
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            if moment < cutoff:
                shutil.rmtree(child, ignore_errors=True)
                removed_dirs.append(child.name)

    # task_logs 入库的是 naive UTC，过滤时去掉时区
    removed_logs = task_manager.delete_logs_before(cutoff.replace(tzinfo=None))
    return {
        "retention_days": days,
        "cutoff": cutoff.isoformat(timespec="seconds"),
        "removed_artifact_dirs": len(removed_dirs),
        "removed_logs": removed_logs,
    }
