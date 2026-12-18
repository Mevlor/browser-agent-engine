"""Task 数据模型。

状态机（只允许以下迁移）：
    PENDING -> QUEUED -> RUNNING -> SUCCESS / FAILED / CANCELLED / TIMEOUT
    PENDING -> CANCELLED / FAILED
    QUEUED  -> CANCELLED / FAILED
    终态    -> QUEUED（仅通过 retry）
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class TaskStatus(str, Enum):
    PENDING = "PENDING"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    TIMEOUT = "TIMEOUT"

    @property
    def is_terminal(self) -> bool:
        return self in (TaskStatus.SUCCESS, TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.TIMEOUT)


#: 合法状态迁移表
ALLOWED_TRANSITIONS: dict[TaskStatus, set[TaskStatus]] = {
    TaskStatus.PENDING: {TaskStatus.QUEUED, TaskStatus.CANCELLED, TaskStatus.FAILED},
    TaskStatus.QUEUED: {TaskStatus.RUNNING, TaskStatus.CANCELLED, TaskStatus.FAILED},
    TaskStatus.RUNNING: {
        TaskStatus.SUCCESS,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
        TaskStatus.TIMEOUT,
    },
    TaskStatus.SUCCESS: set(),
    TaskStatus.FAILED: set(),
    TaskStatus.CANCELLED: set(),
    TaskStatus.TIMEOUT: set(),
}


class TaskInfo(BaseModel):
    id: str
    profile_id: str
    workflow_id: str
    workflow_name: str = ""
    profile_name: str = ""
    workflow_version: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    status: TaskStatus
    result: dict[str, Any] | None = None
    error: str | None = None
    error_type: str | None = None
    attempts: int = 0
    timeout_seconds: int | None = None
    max_runtime_seconds: int | None = None
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_seconds: float | None = None
    #: 批次与触发来源（手动提交时为空）
    batch_id: str | None = None
    schedule_id: str | None = None
    schedule_name: str | None = None
    #: 计划目标的账号标签（同一浏览器多账号时显示，如店铺名）
    target_label: str = ""

    @property
    def is_terminal(self) -> bool:
        return self.status.is_terminal


class TaskLogEntry(BaseModel):
    id: int
    task_id: str
    level: str
    message: str
    created_at: datetime | None = None
