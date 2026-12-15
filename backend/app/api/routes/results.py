from __future__ import annotations

from fastapi import APIRouter, Depends, Response

from ...core.engine import BrowserAgentEngine
from ..dependencies import get_engine

router = APIRouter(prefix="/api/tasks", tags=["result"])


@router.get("/{task_id}/result")
def get_task_result(task_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    # 任务结果里的 success 描述「任务是否成功」，与接口层 success（调用是否成功）语义不同，改名避免覆盖
    payload = engine.get_task_result(task_id)
    task_success = payload.pop("success", None)
    return {"success": True, "task_success": task_success, **payload}


@router.get("/{task_id}/logs")
def get_task_logs(
    task_id: str,
    limit: int | None = None,
    offset: int = 0,
    tail: bool = False,
    level: str | None = None,
    engine: BrowserAgentEngine = Depends(get_engine),
) -> dict:
    """任务日志。不传 limit 返回全部（页面查看用）；total 为过滤后的总条数。"""
    logs = engine.get_task_logs(task_id, limit=limit, offset=offset, tail=tail, level=level)
    total = engine.count_task_logs(task_id, level=level)
    return {"success": True, "total": total, "count": len(logs), "items": logs}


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
