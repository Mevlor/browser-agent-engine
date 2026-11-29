from __future__ import annotations

from fastapi import APIRouter, Depends, Response

from ...core.engine import BrowserAgentEngine
from ..dependencies import get_engine

router = APIRouter(prefix="/api/tasks", tags=["result"])


@router.get("/{task_id}/result")
def get_task_result(task_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    return {"success": True, **engine.get_task_result(task_id)}


@router.get("/{task_id}/logs")
def get_task_logs(
    task_id: str, limit: int = 500, engine: BrowserAgentEngine = Depends(get_engine)
) -> dict:
    logs = engine.get_task_logs(task_id, limit=limit)
    return {"success": True, "total": len(logs), "items": logs}


@router.get("/{task_id}/archive")
def download_task_archive(task_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> Response:
    filename, data = engine.build_task_archive(task_id)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{task_id}/screenshots")
def get_task_screenshots(task_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    engine.get_task(task_id)  # 任务不存在时 404
    items = engine.list_task_screenshots(task_id)
    return {"success": True, "total": len(items), "items": items}


@router.get("/{task_id}/files")
def get_task_files(task_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    engine.get_task(task_id)
    items = engine.list_task_files(task_id)
    return {"success": True, "total": len(items), "items": items}
