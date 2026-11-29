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
        profile_id=profile, workflow_id=workflow, status=status, limit=limit, offset=offset
    )
    return {
        "success": True,
        "total": engine.count_tasks(profile_id=profile, workflow_id=workflow, status=status),
        "limit": limit,
        "offset": offset,
        "items": [task.model_dump(mode="json") for task in tasks],
    }


@router.get("/{task_id}")
def get_task(task_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    return {"success": True, "task": engine.get_task(task_id).model_dump(mode="json")}


@router.post("/{task_id}/cancel")
def cancel_task(task_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    return {"success": True, "task": engine.cancel_task(task_id).model_dump(mode="json")}


@router.post("/{task_id}/retry")
def retry_task(task_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    return {"success": True, "task": engine.retry_task(task_id).model_dump(mode="json")}
