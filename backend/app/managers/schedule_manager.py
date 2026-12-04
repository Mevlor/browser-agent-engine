"""计划任务：按间隔或每天固定时刻自动提交 Workflow。

时间口径：库里统一存 UTC 无时区（与任务表一致），对外序列化带 Z 后缀，
前端按本地时区展示；「每天 HH:MM」按本机本地时区解释。
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select

from ..database.database import Database
from ..database.models import ScheduleRecord, utcnow
from ..utils.errors import ScheduleInvalid, ScheduleNotFound

SCHEDULE_TYPES = ("interval", "daily")


def utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _iso(value: datetime | None) -> str | None:
    """UTC 无时区值 -> 带 Z 的 ISO 字符串（前端按本地时区展示）。"""
    return value.isoformat(timespec="seconds") + "Z" if value is not None else None


def _parse_hhmm(text: str) -> tuple[int, int]:
    try:
        hh, mm = text.strip().split(":")
        hour, minute = int(hh), int(mm)
    except (ValueError, AttributeError) as exc:
        raise ScheduleInvalid(f"时间格式必须是 HH:MM: {text}") from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ScheduleInvalid(f"时间超出范围: {text}")
    return hour, minute


def next_daily_utc(time_of_day: str, now_local: datetime | None = None) -> datetime:
    """下一个 HH:MM（本地时区）对应的 UTC 无时区值，严格晚于当前时刻。"""
    hour, minute = _parse_hhmm(time_of_day)
    now = now_local or datetime.now()
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= now:
        candidate += timedelta(days=1)
    return candidate.astimezone(timezone.utc).replace(tzinfo=None)


def _to_dict(record: ScheduleRecord) -> dict[str, Any]:
    return {
        "id": record.id,
        "name": record.name,
        "workflow_id": record.workflow_id,
        "profile_id": record.profile_id,
        "params": json.loads(record.params or "{}"),
        "schedule_type": record.schedule_type,
        "interval_minutes": record.interval_minutes,
        "time_of_day": record.time_of_day,
        "enabled": record.enabled,
        "next_run_at": _iso(record.next_run_at),
        "last_run_at": _iso(record.last_run_at),
        "last_task_id": record.last_task_id,
        "last_error": record.last_error,
    }


class ScheduleManager:
    def __init__(self, db: Database):
        self.db = db

    # ---------------------------- 查询 ----------------------------
    def list(self) -> list[dict[str, Any]]:
        with self.db.session() as session:
            records = session.scalars(select(ScheduleRecord).order_by(ScheduleRecord.created_at)).all()
            return [_to_dict(r) for r in records]

    def get(self, schedule_id: str) -> dict[str, Any]:
        with self.db.session() as session:
            record = session.get(ScheduleRecord, schedule_id)
            if record is None:
                raise ScheduleNotFound(schedule_id)
            return _to_dict(record)

    def due(self, now_utc: datetime | None = None) -> list[dict[str, Any]]:
        """到点的启用计划（供触发线程使用）。"""
        now = now_utc or utcnow_naive()
        with self.db.session() as session:
            records = session.scalars(
                select(ScheduleRecord)
                .where(ScheduleRecord.enabled.is_(True), ScheduleRecord.next_run_at <= now)
                .order_by(ScheduleRecord.next_run_at)
            ).all()
            return [_to_dict(r) for r in records]

    # ---------------------------- 写入 ----------------------------
    @staticmethod
    def _validate(payload: dict[str, Any]) -> None:
        if not str(payload.get("workflow_id") or "").strip():
            raise ScheduleInvalid("workflow_id 不能为空")
        if not str(payload.get("profile_id") or "").strip():
            raise ScheduleInvalid("profile_id 不能为空")
        schedule_type = payload.get("schedule_type") or "interval"
        if schedule_type not in SCHEDULE_TYPES:
            raise ScheduleInvalid(f"schedule_type 必须是 {'/'.join(SCHEDULE_TYPES)}")
        if schedule_type == "interval":
            minutes = int(payload.get("interval_minutes") or 0)
            if not (1 <= minutes <= 10080):
                raise ScheduleInvalid("interval_minutes 必须在 1-10080 之间（最长 7 天）")
        else:
            _parse_hhmm(payload.get("time_of_day") or "")
        params = payload.get("params")
        if params is not None and not isinstance(params, dict):
            raise ScheduleInvalid("params 必须是对象")

    @staticmethod
    def _compute_next(payload: dict[str, Any], base: datetime | None = None) -> datetime:
        if (payload.get("schedule_type") or "interval") == "daily":
            return next_daily_utc(payload.get("time_of_day") or "09:00")
        minutes = int(payload.get("interval_minutes") or 60)
        return (base or utcnow_naive()) + timedelta(minutes=minutes)

    def create(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._validate(payload)
        schedule_type = payload.get("schedule_type") or "interval"
        record = ScheduleRecord(
            id=f"sch_{uuid.uuid4().hex[:10]}",
            name=str(payload.get("name") or "").strip() or f"{payload['profile_id']} · {payload['workflow_id']}",
            workflow_id=str(payload["workflow_id"]).strip(),
            profile_id=str(payload["profile_id"]).strip(),
            params=json.dumps(payload.get("params") or {}, ensure_ascii=False),
            schedule_type=schedule_type,
            interval_minutes=int(payload.get("interval_minutes") or 60),
            time_of_day=str(payload.get("time_of_day") or "09:00"),
            enabled=bool(payload.get("enabled", True)),
            next_run_at=self._compute_next(payload),
        )
        with self.db.session() as session:
            session.add(record)
            session.commit()
            session.refresh(record)
            return _to_dict(record)

    def update(self, schedule_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        with self.db.session() as session:
            record = session.get(ScheduleRecord, schedule_id)
            if record is None:
                raise ScheduleNotFound(schedule_id)
            merged = _to_dict(record)
            merged.update({k: v for k, v in patch.items() if v is not None})
            self._validate(merged)
            schedule_changed = any(
                patch.get(key) is not None
                for key in ("schedule_type", "interval_minutes", "time_of_day")
            )
            was_enabled = record.enabled
            for key in ("name", "workflow_id", "profile_id", "schedule_type", "interval_minutes", "time_of_day"):
                if patch.get(key) is not None:
                    setattr(record, key, patch[key])
            if patch.get("params") is not None:
                record.params = json.dumps(patch["params"], ensure_ascii=False)
            if patch.get("enabled") is not None:
                record.enabled = bool(patch["enabled"])
            if schedule_changed or (patch.get("enabled") and not was_enabled):
                # 频率变了或重新启用：从现在起重新计算下一次，避免补跑一堆历史
                record.next_run_at = self._compute_next(_to_dict(record))
            record.updated_at = utcnow()
            session.commit()
            session.refresh(record)
            return _to_dict(record)

    def delete(self, schedule_id: str) -> bool:
        with self.db.session() as session:
            record = session.get(ScheduleRecord, schedule_id)
            if record is None:
                return False
            session.delete(record)
            session.commit()
            return True

    def mark_run(
        self,
        schedule_id: str,
        *,
        task_id: str | None = None,
        error: str | None = None,
        advance: bool = True,
    ) -> None:
        """记录一次触发并推进下一次；失败也推进（避免坏计划每 15 秒重试）。"""
        with self.db.session() as session:
            record = session.get(ScheduleRecord, schedule_id)
            if record is None:
                return
            record.last_run_at = utcnow_naive()
            record.last_task_id = task_id
            record.last_error = error
            if advance:
                record.next_run_at = self._compute_next(_to_dict(record), base=record.last_run_at)
            record.updated_at = utcnow()
            session.commit()
