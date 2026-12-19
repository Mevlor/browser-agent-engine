"""Task Manager：任务持久化与状态机。

所有状态变更必须经过本模块；API / MCP / 调度器都不得直接写数据库状态字段。
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger
from sqlalchemy import and_, case, func, or_, select

from ..database.database import Database
from ..database.models import TaskLogRecord, TaskRecord, utcnow
from ..models.task import ALLOWED_TRANSITIONS, TaskInfo, TaskLogEntry, TaskStatus
from ..utils.errors import TaskNotFound, TaskStateError
from ..utils.labels import entity_label

TERMINAL_STATUSES = (
    TaskStatus.SUCCESS,
    TaskStatus.FAILED,
    TaskStatus.CANCELLED,
    TaskStatus.TIMEOUT,
)

#: 只有失败类终态可以重试；SUCCESS 不能重跑，避免有副作用的 Workflow 重复执行
RETRYABLE_STATUSES = (
    TaskStatus.FAILED,
    TaskStatus.TIMEOUT,
    TaskStatus.CANCELLED,
)


class TaskManager:
    def __init__(self, database: Database):
        self.db = database
        self.db.init_schema()
        self._log = logger.bind(module="task_manager")

    # ---------------------------- 创建与查询 ----------------------------
    def create_task(
        self,
        *,
        profile_id: str,
        workflow_id: str,
        params: dict[str, Any] | None = None,
        workflow_version: str = "",
        timeout_seconds: int | None = None,
        max_runtime_seconds: int | None = None,
        workflow_name: str = "",
        profile_name: str = "",
        batch_id: str | None = None,
        schedule_id: str | None = None,
        schedule_name: str | None = None,
        target_label: str = "",
    ) -> TaskInfo:
        task_id = f"task_{uuid.uuid4().hex[:12]}"
        record = TaskRecord(
            id=task_id,
            profile_id=profile_id,
            workflow_id=workflow_id,
            workflow_version=workflow_version,
            params=json.dumps(params or {}, ensure_ascii=False),
            status=TaskStatus.PENDING.value,
            attempts=0,
            timeout_seconds=timeout_seconds,
            max_runtime_seconds=max_runtime_seconds,
            batch_id=batch_id,
            schedule_id=schedule_id,
            schedule_name=schedule_name,
            target_label=target_label or "",
        )
        with self.db.session() as session:
            session.add(record)
            session.flush()
            info = self._to_info(record)
        info.workflow_name = workflow_name or ""
        info.profile_name = profile_name or ""
        wf_label = entity_label(workflow_name, workflow_id)
        pf_label = entity_label(profile_name, profile_id)
        self.append_log(task_id, "INFO", f"任务创建: {wf_label} -> {pf_label}")
        self._log.info(f"创建任务 {task_id}: {workflow_id} -> {profile_id}")
        return info

    def get_task(self, task_id: str) -> TaskInfo:
        with self.db.session() as session:
            record = session.get(TaskRecord, task_id)
            if record is None:
                raise TaskNotFound(task_id)
            return self._to_info(record)

    def list_tasks(
        self,
        *,
        profile_id: str | None = None,
        workflow_id: str | None = None,
        status: TaskStatus | str | None = None,
        keyword: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[TaskInfo]:
        statement = select(TaskRecord)
        for condition in self._filters(profile_id, workflow_id, status):
            statement = statement.where(condition)
        keyword_condition = self._keyword_condition(keyword)
        if keyword_condition is not None:
            statement = statement.where(keyword_condition)
        statement = statement.order_by(TaskRecord.created_at.desc()).limit(max(1, min(limit, 500))).offset(max(0, offset))
        with self.db.session() as session:
            return [self._to_info(r) for r in session.scalars(statement)]

    def list_batches(
        self,
        *,
        profile_id: str | None = None,
        workflow_id: str | None = None,
        status: TaskStatus | str | None = None,
        schedule_id: str | None = None,
        keyword: str | None = None,
        limit: int = 20,
        offset: int = 0,
        tasks_per_batch: int = 50,
        ungrouped_limit: int = 20,
    ) -> dict[str, Any]:
        """按批次聚合：一次触发 = 一行，手动提交（无 batch_id）单独归组。

        过滤条件（profile / workflow / status / schedule）作用于「批次筛选」与「组内任务」，
        但组内状态计数按整批统计——这样筛「失败」时仍能看到同批的成功数。
        """
        limit = max(1, min(limit, 100))
        offset = max(0, int(offset))
        conditions = self._filters(profile_id, workflow_id, status)
        if schedule_id:
            conditions.append(TaskRecord.schedule_id == schedule_id)
        keyword_condition = self._keyword_condition(keyword)
        if keyword_condition is not None:
            conditions.append(keyword_condition)
        created = TaskRecord.created_at

        with self.db.session() as session:
            base = select(
                TaskRecord.batch_id,
                func.min(created).label("first_at"),
                func.max(created).label("last_at"),
                func.count().label("total"),
            ).where(TaskRecord.batch_id.is_not(None))
            for condition in conditions:
                base = base.where(condition)
            # 批次总数（分页用）：与列表同条件去重计数
            count_stmt = select(func.count(func.distinct(TaskRecord.batch_id))).where(
                TaskRecord.batch_id.is_not(None)
            )
            for condition in conditions:
                count_stmt = count_stmt.where(condition)
            batch_total = int(session.scalar(count_stmt) or 0)

            rows = session.execute(
                base.group_by(TaskRecord.batch_id)
                .order_by(func.min(created).desc())
                .limit(limit)
                .offset(offset)
            ).all()
            batch_ids = [row[0] for row in rows]

            counts: dict[str, dict[str, int]] = {}
            tasks_by_batch: dict[str, list[TaskInfo]] = {}
            if batch_ids:
                for batch, task_status, amount in session.execute(
                    select(TaskRecord.batch_id, TaskRecord.status, func.count())
                    .where(TaskRecord.batch_id.in_(batch_ids))
                    .group_by(TaskRecord.batch_id, TaskRecord.status)
                ).all():
                    counts.setdefault(batch, {})[task_status] = int(amount)

                child = select(TaskRecord).where(TaskRecord.batch_id.in_(batch_ids))
                for condition in conditions:
                    child = child.where(condition)
                for record in session.scalars(child.order_by(created.asc())):
                    tasks_by_batch.setdefault(record.batch_id or "", []).append(self._to_info(record))

            items: list[dict[str, Any]] = []
            for batch_id, first_at, last_at, total in rows:
                tasks = tasks_by_batch.get(batch_id, [])[:tasks_per_batch]
                head = tasks[0] if tasks else None
                items.append(
                    {
                        "batch_id": batch_id,
                        "tasks_truncated": int(total) > len(tasks),
                        "trigger_at": _as_utc(first_at),
                        "last_at": _as_utc(last_at),
                        "total": int(total),
                        "counts": counts.get(batch_id, {}),
                        "workflow_id": head.workflow_id if head else None,
                        "workflow_name": head.workflow_name if head else "",
                        "schedule_id": head.schedule_id if head else None,
                        "schedule_name": head.schedule_name if head else None,
                        "tasks": tasks,
                    }
                )

            manual = select(TaskRecord).where(TaskRecord.batch_id.is_(None))
            for condition in conditions:
                manual = manual.where(condition)
            ungrouped = [
                self._to_info(record)
                for record in session.scalars(manual.order_by(created.desc()).limit(ungrouped_limit))
            ]

        return {"items": items, "ungrouped": ungrouped, "total": batch_total}

    def list_batch_retryable(self, batch_id: str) -> list[TaskInfo]:
        """取某批次里处于可重试终态的任务（失败/超时/取消）。"""
        statuses = [status.value for status in RETRYABLE_STATUSES]
        statement = (
            select(TaskRecord)
            .where(TaskRecord.batch_id == batch_id, TaskRecord.status.in_(statuses))
            .order_by(TaskRecord.created_at)
        )
        with self.db.session() as session:
            return [self._to_info(record) for record in session.scalars(statement)]

    def count_tasks(
        self,
        *,
        profile_id: str | None = None,
        workflow_id: str | None = None,
        status: TaskStatus | str | None = None,
        keyword: str | None = None,
    ) -> int:
        statement = select(func.count()).select_from(TaskRecord)
        for condition in self._filters(profile_id, workflow_id, status):
            statement = statement.where(condition)
        keyword_condition = self._keyword_condition(keyword)
        if keyword_condition is not None:
            statement = statement.where(keyword_condition)
        with self.db.session() as session:
            return int(session.scalar(statement) or 0)

    def metrics(self, days: int = 7, top_errors: int = 5, workflow_limit: int = 20) -> dict[str, Any]:
        """按 Workflow 聚合成功率与耗时分布，并给出错误类型 Top N。"""
        days = max(1, int(days))
        since = utcnow() - timedelta(days=days)
        with self.db.session() as session:
            rows = session.execute(
                select(
                    TaskRecord.workflow_id,
                    TaskRecord.status,
                    TaskRecord.error_type,
                    TaskRecord.started_at,
                    TaskRecord.finished_at,
                ).where(TaskRecord.created_at >= since)
            ).all()

        buckets: dict[str, dict[str, Any]] = {}
        errors: dict[str, int] = {}
        for workflow_id, status, error_type, started, finished in rows:
            item = buckets.setdefault(
                workflow_id,
                {
                    "total": 0,
                    "SUCCESS": 0,
                    "FAILED": 0,
                    "CANCELLED": 0,
                    "TIMEOUT": 0,
                    "PENDING": 0,
                    "QUEUED": 0,
                    "RUNNING": 0,
                    "durations": [],
                },
            )
            item["total"] += 1
            item[status] = item.get(status, 0) + 1
            if error_type:
                errors[error_type] = errors.get(error_type, 0) + 1
            duration = _duration(started, finished)
            if duration is not None:
                item["durations"].append(duration)

        items: list[dict[str, Any]] = []
        for workflow_id, item in buckets.items():
            durations = sorted(item.pop("durations"))
            finished = item["SUCCESS"] + item["FAILED"] + item["CANCELLED"] + item["TIMEOUT"]
            item.update(
                {
                    "workflow_id": workflow_id,
                    "finished": finished,
                    "success_rate": round(item["SUCCESS"] / finished, 4) if finished else None,
                    "p50_seconds": _percentile(durations, 50),
                    "p95_seconds": _percentile(durations, 95),
                    "avg_seconds": round(sum(durations) / len(durations), 2) if durations else None,
                }
            )
            items.append(item)
        items.sort(key=lambda x: (-x["total"], x["workflow_id"]))

        return {
            "window_days": days,
            "generated_at": utcnow().isoformat(timespec="seconds"),
            "total": len(rows),
            "workflows": items[: max(1, int(workflow_limit))],
            "errors": [
                {"error_type": key, "count": value}
                for key, value in sorted(errors.items(), key=lambda kv: -kv[1])[: max(1, int(top_errors))]
            ],
        }

    def overview(self, days: int = 14, ranking_limit: int = 10) -> dict[str, Any]:
        """总览统计：累计执行次数/运行时长、近 N 天趋势、Workflow 执行排行。"""
        days = max(1, min(int(days), 800))
        ranking_limit = max(1, min(int(ranking_limit), 50))
        # 运行时长 = finished - started（仅两端都有值且不为负）
        seconds_expr = case(
            (
                and_(
                    TaskRecord.started_at.is_not(None),
                    TaskRecord.finished_at.is_not(None),
                    TaskRecord.finished_at >= TaskRecord.started_at,
                ),
                (func.julianday(TaskRecord.finished_at) - func.julianday(TaskRecord.started_at))
                * 86400.0,
            ),
            else_=0.0,
        )
        success_expr = case((TaskRecord.status == "SUCCESS", 1), else_=0)
        failed_expr = case((TaskRecord.status.in_(("FAILED", "TIMEOUT")), 1), else_=0)
        terminal_expr = case(
            (
                TaskRecord.status.in_(("SUCCESS", "FAILED", "TIMEOUT", "CANCELLED")),
                1,
            ),
            else_=0,
        )

        # 按本机本地日期分桶（用户在中国 UTC+8，凌晨任务不能算到前一天）
        today = datetime.now().astimezone().date()
        start_date = today - timedelta(days=days - 1)
        since_local = datetime(start_date.year, start_date.month, start_date.day).astimezone()
        since = since_local.astimezone(timezone.utc).replace(tzinfo=None)
        day_expr = func.date(TaskRecord.created_at, "localtime")

        with self.db.session() as session:
            total_row = session.execute(
                select(
                    func.count(),
                    func.coalesce(func.sum(seconds_expr), 0.0),
                    func.coalesce(func.sum(success_expr), 0),
                    func.coalesce(func.sum(failed_expr), 0),
                )
            ).one()
            day_rows = session.execute(
                select(
                    day_expr,
                    func.count(),
                    func.coalesce(func.sum(success_expr), 0),
                    func.coalesce(func.sum(failed_expr), 0),
                    func.coalesce(func.sum(seconds_expr), 0.0),
                )
                .where(TaskRecord.created_at >= since)
                .group_by(day_expr)
            ).all()
            rank_rows = session.execute(
                select(
                    TaskRecord.workflow_id,
                    func.count(),
                    func.coalesce(func.sum(success_expr), 0),
                    func.coalesce(func.sum(terminal_expr), 0),
                    func.coalesce(func.sum(seconds_expr), 0.0),
                )
                .group_by(TaskRecord.workflow_id)
                .order_by(func.count().desc(), TaskRecord.workflow_id)
                .limit(ranking_limit)
            ).all()

        by_day = {str(row[0]): row for row in day_rows}
        daily: list[dict[str, Any]] = []
        for offset in range(days):
            day = start_date + timedelta(days=offset)
            key = day.isoformat()
            row = by_day.get(key)
            daily.append(
                {
                    "date": key,
                    "tasks": int(row[1]) if row else 0,
                    "success": int(row[2]) if row else 0,
                    "failed": int(row[3]) if row else 0,
                    "runtime_seconds": round(float(row[4]), 1) if row else 0.0,
                }
            )

        ranking: list[dict[str, Any]] = []
        for workflow_id, total, success, terminal, seconds in rank_rows:
            runtime = round(float(seconds or 0.0), 1)
            ranking.append(
                {
                    "workflow_id": workflow_id,
                    "total": int(total),
                    "success": int(success),
                    "finished": int(terminal),
                    "success_rate": round(int(success) / int(terminal), 4) if terminal else None,
                    "runtime_seconds": runtime,
                    "avg_seconds": round(runtime / int(terminal), 2) if terminal else None,
                }
            )

        return {
            "generated_at": utcnow().isoformat(timespec="seconds"),
            "window_days": days,
            "totals": {
                "tasks": int(total_row[0]),
                "runtime_seconds": round(float(total_row[1] or 0.0), 1),
                "success": int(total_row[2]),
                "failed": int(total_row[3]),
            },
            "daily": daily,
            "ranking": ranking,
        }

    def count_by_status(self) -> dict[str, int]:
        with self.db.session() as session:
            rows = session.execute(select(TaskRecord.status, func.count()).group_by(TaskRecord.status)).all()
        counts = {status.value: 0 for status in TaskStatus}
        counts.update({status: count for status, count in rows})
        return counts

    # ---------------------------- 状态迁移 ----------------------------
    def mark_queued(self, task_id: str) -> TaskInfo:
        return self._set_status(task_id, TaskStatus.QUEUED)

    def mark_running(self, task_id: str) -> TaskInfo:
        with self.db.session() as session:
            record = self._require(session, task_id)
            current = TaskStatus(record.status)
            if TaskStatus.RUNNING not in ALLOWED_TRANSITIONS[current]:
                raise TaskStateError(task_id, f"{current.value} -> RUNNING")
            record.status = TaskStatus.RUNNING.value
            record.started_at = utcnow()
            record.attempts = (record.attempts or 0) + 1
            session.flush()
            return self._to_info(record)

    def mark_success(self, task_id: str, result: dict[str, Any] | None = None) -> TaskInfo:
        return self._set_status(
            task_id,
            TaskStatus.SUCCESS,
            result=json.dumps(result or {}, ensure_ascii=False),
            error=None,
            error_type=None,
            finished_at=utcnow(),
        )

    def mark_failed(
        self, task_id: str, error: str, error_type: str | None = None, result: dict[str, Any] | None = None
    ) -> TaskInfo:
        return self._set_status(
            task_id,
            TaskStatus.FAILED,
            error=error[:8000],
            error_type=(error_type or "Error")[:128],
            result=json.dumps(result, ensure_ascii=False) if result is not None else None,
            finished_at=utcnow(),
        )

    def mark_timeout(self, task_id: str, error: str = "任务执行超时") -> TaskInfo:
        return self._set_status(
            task_id,
            TaskStatus.TIMEOUT,
            error=error[:8000],
            error_type="Timeout",
            finished_at=utcnow(),
        )

    def mark_cancelled(self, task_id: str, error: str = "任务已取消") -> TaskInfo:
        return self._set_status(
            task_id,
            TaskStatus.CANCELLED,
            error=error[:8000],
            error_type="Cancelled",
            finished_at=utcnow(),
        )

    def reset_for_retry(self, task_id: str) -> TaskInfo:
        with self.db.session() as session:
            record = self._require(session, task_id)
            current = TaskStatus(record.status)
            if current not in RETRYABLE_STATUSES:
                raise TaskStateError(
                    task_id,
                    f"只有失败/超时/取消的任务可以重试，当前 {current.value}；"
                    "已成功的任务如需重跑请重新提交",
                )
            record.status = TaskStatus.QUEUED.value
            record.result = None
            record.error = None
            record.error_type = None
            record.started_at = None
            record.finished_at = None
            session.flush()
            info = self._to_info(record)
        self.append_log(task_id, "INFO", f"任务重新入队（第 {info.attempts + 1} 次执行）")
        return info

    def recover_interrupted(self) -> int:
        """服务启动时处理上次未结束的任务。

        只把 RUNNING 标记为 FAILED(Interrupted)：已经开始执行的任务可能有副作用，
        不自动重跑。PENDING / QUEUED 从未开始，保留原状态由调度器重新入队
        （见 list_resumable）。
        """
        running = (TaskStatus.RUNNING.value,)
        with self.db.session() as session:
            records = session.scalars(select(TaskRecord).where(TaskRecord.status.in_(running))).all()
            for record in records:
                previous = record.status
                record.status = TaskStatus.FAILED.value
                record.error = f"服务重启导致任务中断（原状态 {previous}）"
                record.error_type = "Interrupted"
                record.finished_at = utcnow()
                session.add(
                    TaskLogRecord(
                        task_id=record.id,
                        level="ERROR",
                        message=f"服务重启，任务未完成（原状态 {previous}），已标记为 FAILED",
                    )
                )
            count = len(records)
        if count:
            self._log.warning(f"恢复中断任务: {count} 个标记为 FAILED")
        return count

    def list_resumable(self) -> list[TaskInfo]:
        """上次未开始执行的任务（PENDING / QUEUED），重启后应重新入队。"""
        pending = (TaskStatus.PENDING.value, TaskStatus.QUEUED.value)
        with self.db.session() as session:
            records = session.scalars(
                select(TaskRecord).where(TaskRecord.status.in_(pending)).order_by(TaskRecord.created_at)
            ).all()
            return [self._to_info(record) for record in records]

    # ---------------------------- 日志 ----------------------------
    def append_log(self, task_id: str, level: str, message: str) -> None:
        with self.db.session() as session:
            session.add(TaskLogRecord(task_id=task_id, level=level.upper(), message=str(message)[:4000]))

    def delete_logs_before(self, moment: datetime) -> int:
        with self.db.session() as session:
            result = session.query(TaskLogRecord).filter(TaskLogRecord.created_at < moment).delete()
            return int(result or 0)

    def get_logs(
        self,
        task_id: str,
        limit: int | None = None,
        offset: int = 0,
        tail: bool = False,
        level: str | None = None,
    ) -> list[TaskLogEntry]:
        """任务日志查询。

        - limit=None：返回全部；给出上限时按 1..20000 截断
        - offset：跳过前 N 条（从旧到新翻页）
        - tail=True：取最后 limit 条（从最新往回），配合 limit 使用
        - level：在数据库里按级别过滤（INFO / WARNING / ERROR）
        """
        statement = select(TaskLogRecord).where(TaskLogRecord.task_id == task_id)
        if level and level.strip():
            statement = statement.where(TaskLogRecord.level == level.strip().upper())

        if tail and limit is not None:
            statement = (
                statement.order_by(TaskLogRecord.id.desc()).limit(max(1, min(int(limit), 20000)))
            )
            reverse = True
        else:
            statement = statement.order_by(TaskLogRecord.id).offset(max(0, int(offset)))
            if limit is not None:
                statement = statement.limit(max(1, min(int(limit), 20000)))
            reverse = False

        with self.db.session() as session:
            rows = list(session.scalars(statement))
        if reverse:
            rows.reverse()
        return [
            TaskLogEntry(
                id=r.id,
                task_id=r.task_id,
                level=r.level,
                message=r.message,
                created_at=_as_utc(r.created_at),
            )
            for r in rows
        ]

    def count_logs(self, task_id: str, level: str | None = None) -> int:
        statement = select(func.count()).select_from(TaskLogRecord).where(
            TaskLogRecord.task_id == task_id
        )
        if level and level.strip():
            statement = statement.where(TaskLogRecord.level == level.strip().upper())
        with self.db.session() as session:
            return int(session.scalar(statement) or 0)

    @staticmethod
    def _keyword_condition(keyword: str | None):
        """搜索框：按任务 ID / Workflow / Profile 做包含匹配。"""
        text = (keyword or "").strip()
        if not text:
            return None
        pattern = f"%{text}%"
        return or_(
            TaskRecord.id.like(pattern),
            TaskRecord.workflow_id.like(pattern),
            TaskRecord.profile_id.like(pattern),
        )

    @staticmethod
    def _filters(
        profile_id: str | None, workflow_id: str | None, status: TaskStatus | str | None
    ) -> list:
        conditions = []
        if profile_id:
            conditions.append(TaskRecord.profile_id == profile_id)
        if workflow_id:
            conditions.append(TaskRecord.workflow_id == workflow_id)
        if status:
            conditions.append(TaskRecord.status == (status.value if isinstance(status, TaskStatus) else status))
        return conditions

    def _require(self, session, task_id: str) -> TaskRecord:
        record = session.get(TaskRecord, task_id)
        if record is None:
            raise TaskNotFound(task_id)
        return record

    def _set_status(self, task_id: str, new_status: TaskStatus, **fields: Any) -> TaskInfo:
        with self.db.session() as session:
            record = self._require(session, task_id)
            current = TaskStatus(record.status)
            if new_status not in ALLOWED_TRANSITIONS[current]:
                raise TaskStateError(task_id, f"{current.value} -> {new_status.value}")
            record.status = new_status.value
            for key, value in fields.items():
                setattr(record, key, value)
            session.flush()
            info = self._to_info(record)
        self._log.debug(f"任务 {task_id}: {current.value} -> {new_status.value}")
        return info

    def _to_info(self, record: TaskRecord) -> TaskInfo:
        return TaskInfo(
            id=record.id,
            profile_id=record.profile_id,
            workflow_id=record.workflow_id,
            workflow_version=record.workflow_version,
            params=_loads(record.params, {}),
            status=TaskStatus(record.status),
            result=_loads(record.result, None) if record.result else None,
            error=record.error,
            error_type=record.error_type,
            attempts=record.attempts,
            timeout_seconds=record.timeout_seconds,
            max_runtime_seconds=record.max_runtime_seconds,
            created_at=_as_utc(record.created_at),
            started_at=_as_utc(record.started_at),
            finished_at=_as_utc(record.finished_at),
            duration_seconds=_duration(record.started_at, record.finished_at),
            batch_id=record.batch_id,
            schedule_id=record.schedule_id,
            schedule_name=record.schedule_name,
            target_label=getattr(record, "target_label", "") or "",
        )


def _as_utc(value: datetime | None) -> datetime | None:
    """数据库存的是 naive UTC，对外序列化时补上时区，前端才能正确转本地时间。"""
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _loads(value: str | None, fallback):
    if not value:
        return fallback
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return fallback


def _percentile(values: list[float], pct: float) -> float | None:
    """最近秩法分位数，values 需已排序。"""
    if not values:
        return None
    index = int(round((pct / 100.0) * (len(values) - 1)))
    index = max(0, min(len(values) - 1, index))
    return round(values[index], 2)


def _duration(started: datetime | None, finished: datetime | None) -> float | None:
    if not started or not finished:
        return None
    return round((finished - started).total_seconds(), 3)
