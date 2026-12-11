from __future__ import annotations

from fastapi import APIRouter, Depends

from ...core.engine import BrowserAgentEngine
from ...models.api import TaskSubmitRequest
from ...models.task import TaskStatus
from ..dependencies import get_engine

router = APIRouter(prefix="/api/tasks", tags=["task"])


@router.post("", status_code=202)
def submit_task(payload: TaskSubmitRequest, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    task = engine.submit_task(
        profile_id=payload.profile,
        workflow_id=payload.workflow,
        params=payload.params,
        workflow_version=payload.workflow_version,
        timeout=payload.timeout,
        max_runtime=payload.max_runtime,
    )
    return {"success": True, "task_id": task.id, "status": task.status.value}


@router.get("")
def list_tasks(
    profile: str | None = None,
    workflow: str | None = None,
    status: str | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
    engine: BrowserAgentEngine = Depends(get_engine),
) -> dict:
    if status:
        try:
            TaskStatus(status)
        except ValueError as exc:
            raise ValueError(
                f"status 取值非法: {status}，可选 {[item.value for item in TaskStatus]}"
            ) from exc

    tasks = engine.list_tasks(
        profile_id=profile, workflow_id=workflow, status=status, keyword=q, limit=limit, offset=offset
    )
    return {
        "success": True,
        "total": engine.count_tasks(profile_id=profile, workflow_id=workflow, status=status, keyword=q),
        "limit": limit,
        "offset": offset,
        "items": [task.model_dump(mode="json") for task in tasks],
    }


@router.get("/batches")
def list_task_batches(
    profile: str | None = None,
    workflow: str | None = None,
    status: str | None = None,
    schedule_id: str | None = None,
    q: str | None = None,
    limit: int = 20,
    offset: int = 0,
    engine: BrowserAgentEngine = Depends(get_engine),
) -> dict:
    """任务中心分组视图：一次触发 = 一行，手动提交归入 ungrouped。"""
    if status:
        try:
            TaskStatus(status)
        except ValueError as exc:
            raise ValueError(
                f"status 取值非法: {status}，可选 {[item.value for item in TaskStatus]}"
            ) from exc

    data = engine.list_task_batches(
        profile_id=profile,
        workflow_id=workflow,
        status=status,
        schedule_id=schedule_id,
        keyword=q,
        limit=limit,
        offset=offset,
    )
    items = [
        {**{key: value for key, value in item.items() if key != "tasks"},
         "tasks": [task.model_dump(mode="json") for task in item["tasks"]]}
        for item in data["items"]
    ]
    return {
        "success": True,
        "items": items,
        "total": data["total"],
        "limit": limit,
        "offset": offset,
        "ungrouped": [task.model_dump(mode="json") for task in data["ungrouped"]],
    }


@router.post("/batches/{batch_id:path}/retry")
def retry_batch(batch_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    """一键重试该批次里的失败/超时/取消任务。"""
    result = engine.retry_batch(batch_id)
    return {"success": True, **result}


@router.get("/{task_id}")
def get_task(task_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    return {"success": True, "task": engine.get_task(task_id).model_dump(mode="json")}


@router.post("/{task_id}/cancel")
def cancel_task(task_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    return {"success": True, "task": engine.cancel_task(task_id).model_dump(mode="json")}


@router.post("/{task_id}/retry")
def retry_task(task_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    return {"success": True, "task": engine.retry_task(task_id).model_dump(mode="json")}
