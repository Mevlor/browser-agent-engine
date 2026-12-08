"""凭据库 API。写值不回显：只回代号/字段名，任何端点都不返回字段值。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ...managers.credential_store import CredentialStore
from ...utils.errors import CredentialError, CredentialNotFound
from ..dependencies import get_engine

router = APIRouter(prefix="/api/credentials", tags=["credentials"])

#: 导入文件上限：防止大文件全量读入内存
MAX_IMPORT_BYTES = 5 * 1024 * 1024


def get_store(request: Request) -> CredentialStore:
    return get_engine(request).credential_store


class CredentialUpsertRequest(BaseModel):
    alias: str
    fields: dict[str, str] = Field(default_factory=dict)
    remove_fields: list[str] = Field(default_factory=list)


class ImportConfirmRequest(BaseModel):
    import_id: str
    overwrite: bool = False


@router.get("")
def list_credentials(
    limit: int | None = None,
    offset: int = 0,
    store: CredentialStore = Depends(get_store),
) -> dict:
    """条目元信息（代号 + 字段名），不含任何字段值。传 limit 走分页。"""
    if limit is not None and not (1 <= limit <= 500):
        raise ValueError("limit 必须在 1-500 之间")
    if offset < 0:
        raise ValueError("offset 不能为负")
    items = store.list_meta()
    total = len(items)
    if limit is not None:
        items = items[max(0, offset) : max(0, offset) + limit]
    return {"success": True, "items": items, "total": total, "limit": limit, "offset": offset}


@router.put("")
def upsert_credential(
    payload: CredentialUpsertRequest, store: CredentialStore = Depends(get_store)
) -> dict:
    meta = store.upsert(payload.alias, payload.fields, remove_fields=payload.remove_fields)
    return {"success": True, "credential": meta}


@router.delete("/{alias}")
def delete_credential(alias: str, store: CredentialStore = Depends(get_store)) -> dict:
    if not store.delete(alias):
        raise CredentialNotFound(alias)
    return {"success": True, "deleted": True}


@router.get("/template")
def download_template(store: CredentialStore = Depends(get_store)) -> Response:
    """Excel 导入模板下载。"""
    data = store.build_template()
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="credentials-template.xlsx"'},
    )


@router.post("/import/preview")
async def import_preview(file: UploadFile = File(...), store: CredentialStore = Depends(get_store)) -> dict:
    """解析上传的 Excel/CSV，暂存并返回掩码预览（值不回显）。"""
    data = await file.read()
    if len(data) > MAX_IMPORT_BYTES:
        raise CredentialError(f"导入文件过大（上限 {MAX_IMPORT_BYTES // (1024 * 1024)}MB）")
    rows = store.parse_rows(file.filename or "", data)
    return {"success": True, **store.stage(rows)}


@router.post("/import/confirm")
def import_confirm(payload: ImportConfirmRequest, store: CredentialStore = Depends(get_store)) -> dict:
    result = store.apply_staged(payload.import_id, overwrite=payload.overwrite)
    return {"success": True, **result}
