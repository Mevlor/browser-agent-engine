"""SQLAlchemy ORM 表定义。

注意：本文件只描述存储结构，业务状态流转必须经过 Manager 层。
第一版仅包含 profiles / settings 两张表，任务相关表在调度阶段（阶段三）加入。
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Index, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    """统一使用无时区 UTC 时间入库，避免 SQLite 时区混乱。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class ProfileRecord(Base):
    __tablename__ = "profiles"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), default="")
    port: Mapped[int] = mapped_column(Integer, unique=True, nullable=False)
    user_data_path: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class SettingRecord(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="", nullable=False)


class WorkflowRecord(Base):
    """Workflow 的启用状态与磁盘位置。

    同一 id 可存在多个版本，因此主键为 (id, version)。
    名称、描述等展示信息以 manifest 为准，这里只保存持久化所需字段。
    """

    __tablename__ = "workflows"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    version: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class TaskRecord(Base):
    """任务记录。状态只允许通过 TaskManager 迁移。"""

    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workflow_id: Mapped[str] = mapped_column(String(128), nullable=False)
    workflow_version: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    profile_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    params: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    result: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    timeout_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: 绝对运行上限（秒），0/NULL 表示不限制；心跳不能突破
    max_runtime_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    #: 一次触发的批次：同一时刻由同一批计划发起的任务共享，用于任务中心分组
    batch_id: Mapped[str | None] = mapped_column(String(96), nullable=True, index=True)
    #: 触发来源：计划 ID 与名称快照（手动提交为空）
    schedule_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    schedule_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    #: 计划目标的账号标签（同一浏览器多账号时用于区分，如店铺名）
    target_label: Mapped[str] = mapped_column(String(128), default="", nullable=False)

    __table_args__ = (Index("ix_tasks_created_at", "created_at"),)


class TaskLogRecord(Base):
    __tablename__ = "task_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    level: Mapped[str] = mapped_column(String(16), default="INFO", nullable=False)
    message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class ScheduleRecord(Base):
    """计划任务：按间隔或每天固定时刻自动提交 Workflow。

    next_run_at 由 ScheduleManager 计算并落库（UTC 无时区），
    ScheduleRunner 到点触发后立即推进下一次，避免重复触发。
    """

    __tablename__ = "schedules"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    workflow_id: Mapped[str] = mapped_column(String(128), nullable=False)
    #: 执行目标：JSON 数组 [{"profile_id": "acc_a", "params": {...可选覆盖}}]
    #: 同一 profile_id 可出现多次，用 account_param 指定的参数值区分账号
    targets: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    #: 账号字段名（如 shop）：同一浏览器多账号时区分用；空表示一个浏览器一条目标
    account_param: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    params: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    #: interval（每 N 分钟）或 daily（每天 HH:MM）——历史字段，展示与兼容用
    schedule_type: Mapped[str] = mapped_column(String(16), default="interval", nullable=False)
    interval_minutes: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    time_of_day: Mapped[str] = mapped_column(String(5), default="09:00", nullable=False)
    #: 频率模式（minutely/hourly/daily/weekly/monthly/cron）与 cron 表达式（真实调度来源）
    mode: Mapped[str] = mapped_column(String(16), default="daily", nullable=False)
    cron: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    next_run_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    __table_args__ = (Index("ix_schedules_next_run", "next_run_at"),)
