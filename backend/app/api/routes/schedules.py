"""计划任务 API：按间隔/每天定时自动提交 Workflow。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ...core.engine import BrowserAgentEngine
from ...utils.errors import ScheduleNotFound
from ..dependencies import get_engine

router = APIRouter(prefix="/api/schedules", tags=["schedule"])


class ScheduleTarget(BaseModel):
    profile_id: str = Field(..., description="执行账号（Profile）")
    params: dict[str, Any] = Field(default_factory=dict, description="该账号的参数覆盖，留空用公共参数")


class ScheduleCreateRequest(BaseModel):
    name: str | None = None
    workflow_id: str = Field(..., description="Workflow ID")
    targets: list[ScheduleTarget] = Field(..., min_length=1, description="执行账号列表")
    params: dict[str, Any] = Field(default_factory=dict, description="所有账号共用的参数")
    account_param: str = Field(
        default="", description="账号字段（如 shop）：同一浏览器多账号时用它区分；空表示一个浏览器一条目标"
    )
    #: 编辑器模式：minutely/hourly/daily/weekly/monthly/cron（只影响回显）
    mode: str | None = None
    #: cron 表达式（5 字段：分 时 日 月 周），优先于旧的 interval/daily 字段
    cron: str | None = None
    schedule_type: str = Field(default="interval", description="旧字段：interval 或 daily")
    interval_minutes: int = Field(default=60, ge=1, le=10080)
    time_of_day: str = Field(default="09:00", description="旧字段：每天 HH:MM（本地时间）")
    enabled: bool = True


class ScheduleUpdateRequest(BaseModel):
    name: str | None = None
    workflow_id: str | None = None
    targets: list[ScheduleTarget] | None = None
    params: dict[str, Any] | None = None
    account_param: str | None = None
    mode: str | None = None
    cron: str | None = None
    schedule_type: str | None = None
    interval_minutes: int | None = Field(default=None, ge=1, le=10080)
    time_of_day: str | None = None
    enabled: bool | None = None


@router.get("")
def list_schedules(engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    items = engine.list_schedules()
    return {"success": True, "items": items, "total": len(items)}


@router.post("", status_code=201)
def create_schedule(
    payload: ScheduleCreateRequest, engine: BrowserAgentEngine = Depends(get_engine)
) -> dict:
    schedule = engine.create_schedule(payload.model_dump())
    return {"success": True, "schedule": schedule}


@router.put("/{schedule_id}")
def update_schedule(
    schedule_id: str,
    payload: ScheduleUpdateRequest,
    engine: BrowserAgentEngine = Depends(get_engine),
) -> dict:
    schedule = engine.update_schedule(schedule_id, payload.model_dump(exclude_unset=True))
    return {"success": True, "schedule": schedule}


@router.delete("/{schedule_id}")
def delete_schedule(schedule_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    if not engine.delete_schedule(schedule_id):
        raise ScheduleNotFound(schedule_id)
    return {"success": True, "deleted": True}


@router.post("/{schedule_id}/run")
def run_schedule(schedule_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    """立即运行一次：提交任务但不改变计划的下次运行时间。"""
    return {"success": True, **engine.run_schedule(schedule_id)}
