from __future__ import annotations

from fastapi import APIRouter, Depends, File, Response, UploadFile

from ...core.engine import BrowserAgentEngine
from ..dependencies import get_engine

router = APIRouter(prefix="/api/workflows", tags=["workflow"])


@router.get("")
def list_workflows(
    category: str | None = None, engine: BrowserAgentEngine = Depends(get_engine)
) -> dict:
    return {"success": True, "items": engine.list_workflows(category=category)}


# 必须声明在 /{workflow_id:path} 之前，否则会被路径参数吞掉
@router.post("/import", status_code=201)
async def import_workflow(
    file: UploadFile = File(...), engine: BrowserAgentEngine = Depends(get_engine)
) -> dict:
    data = await file.read()
    workflow = engine.import_workflow(data, file.filename or "")
    return {"success": True, "workflow": workflow}


@router.post("/rescan")
def rescan_workflows(engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    items = engine.rescan_workflows()
    return {"success": True, "total": len(items), "items": items}


@router.get("/export")
def export_workflow(
    workflow_id: str, version: str | None = None, engine: BrowserAgentEngine = Depends(get_engine)
) -> Response:
    filename, data = engine.export_workflow(workflow_id, version)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{workflow_id:path}")
def get_workflow(
    workflow_id: str, version: str | None = None, engine: BrowserAgentEngine = Depends(get_engine)
) -> dict:
    return {"success": True, "workflow": engine.get_workflow(workflow_id, version)}


@router.post("/{workflow_id:path}/enable")
def enable_workflow(workflow_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    return {"success": True, "workflow": engine.set_workflow_enabled(workflow_id, True)}


@router.post("/{workflow_id:path}/disable")
def disable_workflow(workflow_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    return {"success": True, "workflow": engine.set_workflow_enabled(workflow_id, False)}
