from __future__ import annotations

from fastapi import APIRouter, Depends

from ...core.engine import BrowserAgentEngine
from ...models.api import SettingsUpdateRequest
from ..dependencies import get_engine

router = APIRouter(prefix="/api/system", tags=["system"])


@router.get("/status")
def system_status(engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    return {"success": True, **engine.get_system_status()}


@router.post("/cleanup")
def run_cleanup(engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    return {"success": True, **engine.run_cleanup()}


@router.get("/metrics")
def metrics(
    days: int = 7,
    top_errors: int = 5,
    workflow_limit: int = 20,
    engine: BrowserAgentEngine = Depends(get_engine),
) -> dict:
    """按 Workflow 聚合成功率与耗时分布（默认近 7 天）。"""
    if days < 1 or days > 365:
        raise ValueError("days 必须在 1-365 之间")
    data = engine.get_metrics(days=days, top_errors=top_errors, workflow_limit=workflow_limit)
    return {"success": True, **data}


@router.get("/overview")
def overview(
    days: int = 14,
    ranking_limit: int = 10,
    engine: BrowserAgentEngine = Depends(get_engine),
) -> dict:
    """总览：累计执行次数/运行时长、近 N 天每日趋势、Workflow 执行排行。"""
    if days < 1 or days > 800:
        raise ValueError("days 必须在 1-800 之间")
    return {"success": True, **engine.get_overview(days=days, ranking_limit=ranking_limit)}


@router.get("/settings")
def get_settings(engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    return {"success": True, "settings": engine.get_settings()}


@router.put("/settings")
def update_settings(
    payload: SettingsUpdateRequest, engine: BrowserAgentEngine = Depends(get_engine)
) -> dict:
    data = payload.model_dump(exclude_unset=True)
    return {"success": True, **engine.update_settings(data)}
