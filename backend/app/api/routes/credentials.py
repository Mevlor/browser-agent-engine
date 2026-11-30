"""凭据库 API。写值不回显：只回代号/字段名，任何端点都不返回字段值。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ...managers.credential_store import CredentialStore

router = APIRouter(prefix="/api/credentials", tags=["credentials"])


def get_store(request: Request) -> CredentialStore:
    store = getattr(request.app.state, "credential_store", None)
    if store is None:  # lifespan 未执行（正常不会发生）
        raise RuntimeError("CredentialStore 尚未初始化")
    return store


class CredentialUpsertRequest(BaseModel):
    alias: str
    fields: dict[str, str] = Field(default_factory=dict)
    remove_fields: list[str] = Field(default_factory=list)


class ImportConfirmRequest(BaseModel):
    import_id: str
    overwrite: bool = False


@router.get("")
def list_credentials(store: CredentialStore = Depends(get_store)) -> dict:
    """条目元信息（代号 + 字段名），不含任何字段值。"""
    return {"success": True, "items": store.list_meta()}


@router.put("")
def upsert_credential(
    payload: CredentialUpsertRequest, store: CredentialStore = Depends(get_store)
) -> dict:
    meta = store.upsert(payload.alias, payload.fields, remove_fields=payload.remove_fields)
    return {"success": True, "credential": meta}


@router.delete("/{alias}")
def delete_credential(alias: str, store: CredentialStore = Depends(get_store)) -> dict:
    deleted = store.delete(alias)
    return {"success": True, "deleted": deleted}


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
    rows = store.parse_rows(file.filename or "", data)
    return {"success": True, **store.stage(rows)}


@router.post("/import/confirm")
def import_confirm(payload: ImportConfirmRequest, store: CredentialStore = Depends(get_store)) -> dict:
    result = store.apply_staged(payload.import_id, overwrite=payload.overwrite)
    return {"success": True, **result}
