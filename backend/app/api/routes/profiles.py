from __future__ import annotations

from fastapi import APIRouter, Depends

from ...core.engine import BrowserAgentEngine
from ...models.api import ProfileCreateRequest, ProfileUpdateRequest
from ..dependencies import get_engine

router = APIRouter(prefix="/api/profiles", tags=["profile"])


@router.get("")
def list_profiles(
    limit: int | None = None,
    offset: int = 0,
    q: str | None = None,
    engine: BrowserAgentEngine = Depends(get_engine),
) -> dict:
    """Profile 列表。传 limit 走分页（只探测当前页的状态）；不传返回全部。"""
    if limit is not None and not (1 <= limit <= 500):
        raise ValueError("limit 必须在 1-500 之间")
    if offset < 0:
        raise ValueError("offset 不能为负")
    data = engine.list_profiles_page(limit=limit, offset=offset, keyword=q)
    return {"success": True, "items": data["items"], "total": data["total"], "limit": limit, "offset": offset}


@router.post("", status_code=201)
def create_profile(payload: ProfileCreateRequest, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    profile = engine.create_profile(payload.model_dump())
    return {"success": True, "profile": profile}


@router.get("/{profile_id}")
def get_profile(profile_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    return {"success": True, "profile": engine.get_profile(profile_id)}


@router.put("/{profile_id}")
def update_profile(
    profile_id: str,
    payload: ProfileUpdateRequest,
    engine: BrowserAgentEngine = Depends(get_engine),
) -> dict:
    return {"success": True, "profile": engine.update_profile(profile_id, payload.model_dump(exclude_unset=True))}


@router.post("/{profile_id}/start")
def start_profile(profile_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    return {"success": True, "profile": engine.start_profile(profile_id)}


@router.post("/{profile_id}/stop")
def stop_profile(profile_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    return {"success": True, "profile": engine.stop_profile(profile_id)}


@router.post("/{profile_id}/force-kill")
def force_kill_profile(profile_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    """强制结束浏览器进程：用于关闭卡住、Profile 停在隔离态时。"""
    return {"success": True, "profile": engine.force_kill_profile(profile_id)}


@router.get("/{profile_id}/status")
def get_profile_status(profile_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    return {"success": True, "profile": engine.get_profile_status(profile_id)}
