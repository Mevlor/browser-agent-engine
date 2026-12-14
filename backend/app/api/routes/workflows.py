from __future__ import annotations

from fastapi import APIRouter, Depends, File, Request, Response, UploadFile
from pydantic import BaseModel

from ...core.engine import BrowserAgentEngine
from ...managers.workflow_package import MAX_ARCHIVE_BYTES
from ...utils.errors import WorkflowImportError
from ..dependencies import get_engine

#: 分块读取大小，避免一次性把超大文件读进内存
UPLOAD_CHUNK = 1024 * 1024

router = APIRouter(prefix="/api/workflows", tags=["workflow"])


@router.get("")
def list_workflows(
    category: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    q: str | None = None,
    engine: BrowserAgentEngine = Depends(get_engine),
) -> dict:
    """Workflow 列表。传 limit 走分页；不传返回全部（下拉选择等场景用）。"""
    if limit is not None and not (1 <= limit <= 500):
        raise ValueError("limit 必须在 1-500 之间")
    if offset < 0:
        raise ValueError("offset 不能为负")
    items = engine.list_workflows(category=category, keyword=q)
    total = len(items)
    if limit is not None:
        items = items[max(0, offset) : max(0, offset) + limit]
    return {"success": True, "items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/{workflow_id:path}/source")
def get_workflow_source(
    workflow_id: str, version: str | None = None, engine: BrowserAgentEngine = Depends(get_engine)
) -> dict:
    """只读源码：详情页「代码」标签查看用，不提供写入。"""
    data = engine.get_workflow_source(workflow_id, version)
    return {
        "success": True,
        "source": {
            "entry": data["entry"],
            "code": data["code"],
            "manifest": data["manifest"],
            "extra_files": data["extra_files"],
            "files": data["files"],
        },
    }


# 必须声明在 /{workflow_id:path} 之前，否则会被路径参数吞掉
@router.post("/import", status_code=201)
async def import_workflow(
    request: Request,
    file: UploadFile = File(...),
    engine: BrowserAgentEngine = Depends(get_engine),
) -> dict:
    limit_mb = MAX_ARCHIVE_BYTES // 1024 // 1024

    # 先看 Content-Length，超限直接拒绝，不读 body
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_ARCHIVE_BYTES + 64 * 1024:
        raise WorkflowImportError(f"压缩包超过 {limit_mb}MB 限制")

    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(UPLOAD_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_ARCHIVE_BYTES:
            raise WorkflowImportError(f"压缩包超过 {limit_mb}MB 限制")
        chunks.append(chunk)

    data = b"".join(chunks)
    workflow = engine.import_workflow(data, file.filename or "", check_write_enabled=False)
    return {"success": True, "workflow": workflow}


@router.post("/rescan")
def rescan_workflows(engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    items = engine.rescan_workflows()
    return {"success": True, "total": len(items), "items": items}


class LibModuleWrite(BaseModel):
    name: str
    source: str


@router.get("/lib")
def list_lib_modules(engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    """公共步骤库模块清单（名称/大小/修改时间）。"""
    return {"success": True, "items": engine.list_lib_modules()}


@router.get("/lib/module")
def get_lib_module(name: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    return {"success": True, "module": engine.get_lib_module(name)}


@router.put("/lib/module")
def write_lib_module(
    payload: LibModuleWrite, engine: BrowserAgentEngine = Depends(get_engine)
) -> dict:
    """管理后台是人操作，不检查 AI 写权限开关（MCP 侧才检查）。"""
    module = engine.write_lib_module(payload.name, payload.source, check_write_enabled=False)
    return {"success": True, "module": module}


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


class RollbackRequest(BaseModel):
    snapshot: str


@router.post("/{workflow_id:path}/rollback")
def rollback_workflow(
    workflow_id: str,
    payload: RollbackRequest,
    engine: BrowserAgentEngine = Depends(get_engine),
) -> dict:
    """恢复到指定快照。回滚前会把当前版本存一份，回滚本身也可以再撤回。"""
    return engine.rollback_workflow(workflow_id, payload.snapshot)
