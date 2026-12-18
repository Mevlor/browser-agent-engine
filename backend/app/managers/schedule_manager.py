"""计划任务：按 cron 表达式自动提交 Workflow。

频率的「真实来源」是 cron 表达式（mode 只决定编辑器回显哪种表单）；
旧的 interval/daily 入参与字段保留兼容（MCP 老调用方、历史数据）。

时间口径：库里统一存 UTC 无时区（与任务表一致），对外序列化带 Z 后缀，
前端按本地时区展示；cron 按本机本地时区解释。
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from ..database.database import Database
from ..database.models import ScheduleRecord, utcnow
from ..utils.cron import CronError, describe_cron, next_cron_time
from ..utils.errors import ScheduleInvalid, ScheduleNotFound

MODES = ("minutely", "hourly", "daily", "weekly", "monthly", "cron")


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


def _parse_targets(raw: str) -> list[dict[str, Any]]:
    """targets 是 JSON 数组：[{"profile_id": ..., "params": {...可选}}]。"""
    try:
        data = json.loads(raw or "[]")
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict) and item.get("profile_id")]


def _to_dict(record: ScheduleRecord) -> dict[str, Any]:
    targets = _parse_targets(record.targets)
    return {
        "id": record.id,
        "name": record.name,
        "workflow_id": record.workflow_id,
        "targets": targets,
        "profile_ids": [target["profile_id"] for target in targets],
        "account_param": getattr(record, "account_param", "") or "",
        "params": json.loads(record.params or "{}"),
        "mode": record.mode,
        "cron": record.cron,
        "description": describe_cron(record.cron),
        # 历史字段：与 cron 同步，供旧客户端/旧脚本使用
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

    # ---------------------------- 频率解析 ----------------------------
    @staticmethod
    def _cron_from_legacy(payload: dict[str, Any]) -> tuple[str, str]:
        legacy_type = payload.get("schedule_type") or "interval"
        if legacy_type not in ("interval", "daily"):
            raise ScheduleInvalid("schedule_type 必须是 interval 或 daily；复杂周期请用 cron")
        if legacy_type == "daily":
            hour, minute = _parse_hhmm(payload.get("time_of_day") or "09:00")
            return "daily", f"{minute} {hour} * * *"
        minutes_raw = payload.get("interval_minutes")
        minutes = 60 if minutes_raw is None else int(minutes_raw)
        if not (1 <= minutes <= 10080):
            raise ScheduleInvalid("interval_minutes 必须在 1-10080 之间（最长 7 天）")
        return "minutely", f"*/{minutes} * * * *"

    @classmethod
    def _resolve_frequency(cls, payload: dict[str, Any]) -> tuple[str, str]:
        """返回 (mode, cron)：显式 cron 优先，否则兼容旧的 interval/daily。"""
        cron = str(payload.get("cron") or "").strip()
        mode = str(payload.get("mode") or "").strip()
        if cron:
            if mode and mode not in MODES:
                raise ScheduleInvalid(f"mode 必须是 {'/'.join(MODES)}")
            return mode or "cron", cron
        legacy_mode, legacy_cron = cls._cron_from_legacy(payload)
        return mode or legacy_mode, legacy_cron

    @staticmethod
    def _compute_next(cron: str) -> datetime:
        try:
            local_next = next_cron_time(cron)
        except CronError as exc:
            raise ScheduleInvalid(str(exc)) from exc
        return local_next.astimezone(timezone.utc).replace(tzinfo=None)

    @staticmethod
    def _sync_legacy(record: ScheduleRecord, cron: str, mode: str) -> None:
        """把历史字段同步成与 cron 一致，旧客户端读 schedule_type 不懵。"""
        if mode == "minutely" and cron.startswith("*/"):
            step = cron.split()[0][2:]
            record.schedule_type = "interval"
            record.interval_minutes = int(step) if step.isdigit() else 60
        elif mode == "daily":
            parts = cron.split()
            if len(parts) == 5 and parts[0].isdigit() and parts[1].isdigit():
                record.schedule_type = "daily"
                record.time_of_day = f"{int(parts[1]):02d}:{int(parts[0]):02d}"
            else:
                record.schedule_type = "cron"
        else:
            record.schedule_type = "cron"

    @staticmethod
    def _normalize_targets(payload: dict[str, Any]) -> list[dict[str, Any]]:
        """校验并归一化执行目标：非空、去重、每个目标可带 params 覆盖。"""
        raw = payload.get("targets")
        if not isinstance(raw, list) or not raw:
            raise ScheduleInvalid("targets 不能为空：至少选择一个执行账号")

        targets: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for item in raw:
            if not isinstance(item, dict):
                raise ScheduleInvalid("targets 的每一项必须是对象")
            profile_id = str(item.get("profile_id") or "").strip()
            if not profile_id:
                raise ScheduleInvalid("targets 里的 profile_id 不能为空")
            override = item.get("params") or {}
            if not isinstance(override, dict):
                raise ScheduleInvalid(f"{profile_id} 的 params 覆盖必须是对象")
            # 同一浏览器允许多个目标（靠账号字段区分），但「浏览器 + 参数」完全相同视为重复
            signature = (profile_id, json.dumps(override, ensure_ascii=False, sort_keys=True))
            if signature in seen:
                raise ScheduleInvalid(f"执行目标重复: {profile_id}（同一浏览器且参数完全相同）")
            seen.add(signature)
            target: dict[str, Any] = {"profile_id": profile_id}
            if override:
                target["params"] = override
            targets.append(target)
        return targets

    @classmethod
    def _validate(cls, payload: dict[str, Any]) -> None:
        if not str(payload.get("workflow_id") or "").strip():
            raise ScheduleInvalid("workflow_id 不能为空")
        cls._normalize_targets(payload)
        params = payload.get("params")
        if params is not None and not isinstance(params, dict):
            raise ScheduleInvalid("params 必须是对象")

    # ---------------------------- 写入 ----------------------------
    def create(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._validate(payload)
        mode, cron = self._resolve_frequency(payload)
        targets = self._normalize_targets(payload)
        default_name = f"{payload['workflow_id']} · {len(targets)} 个账号"
        record = ScheduleRecord(
            id=f"sch_{uuid.uuid4().hex[:10]}",
            name=str(payload.get("name") or "").strip() or default_name,
            workflow_id=str(payload["workflow_id"]).strip(),
            targets=json.dumps(targets, ensure_ascii=False),
            params=json.dumps(payload.get("params") or {}, ensure_ascii=False),
            account_param=str(payload.get("account_param") or "").strip(),
            mode=mode,
            cron=cron,
            enabled=bool(payload.get("enabled", True)),
            next_run_at=self._compute_next(cron),
        )
        self._sync_legacy(record, cron, mode)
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
            legacy_keys = {"schedule_type", "interval_minutes", "time_of_day"}
            if patch.get("cron"):
                mode = patch.get("mode") or record.mode or "cron"
                cron = str(patch["cron"]).strip()
            elif legacy_keys & set(patch):
                # 用「补丁 + 记录缺省值」显式翻译，不能拿整条记录的 schedule_type：
                # cron/monthly 等模式的 schedule_type 是 "cron"，会被旧解析器拒绝
                if patch.get("schedule_type") in ("interval", "daily"):
                    legacy_type = patch["schedule_type"]
                elif patch.get("time_of_day") is not None and patch.get("interval_minutes") is None:
                    legacy_type = "daily"
                else:
                    legacy_type = "interval"
                mode, cron = self._cron_from_legacy(
                    {
                        "schedule_type": legacy_type,
                        "interval_minutes": patch.get("interval_minutes", record.interval_minutes),
                        "time_of_day": patch.get("time_of_day") or record.time_of_day,
                    }
                )
            else:
                mode, cron = record.mode, record.cron
            if mode not in MODES:
                raise ScheduleInvalid(f"mode 必须是 {'/'.join(MODES)}")

            was_enabled = record.enabled
            for key in ("name", "workflow_id"):
                if patch.get(key) is not None:
                    setattr(record, key, patch[key])
            if patch.get("targets") is not None:
                record.targets = json.dumps(self._normalize_targets(patch), ensure_ascii=False)
            if patch.get("params") is not None:
                record.params = json.dumps(patch["params"], ensure_ascii=False)
            if patch.get("account_param") is not None:
                record.account_param = str(patch.get("account_param") or "").strip()
            if patch.get("enabled") is not None:
                record.enabled = bool(patch["enabled"])
            frequency_changed = cron != record.cron
            record.mode = mode
            record.cron = cron
            self._sync_legacy(record, cron, mode)
            if frequency_changed or (patch.get("enabled") and not was_enabled):
                # 频率变了或重新启用：从现在起重新计算下一次，避免补跑一堆历史
                record.next_run_at = self._compute_next(cron)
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
                record.next_run_at = self._compute_next(record.cron)
            record.updated_at = utcnow()
            session.commit()
