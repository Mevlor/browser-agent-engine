from __future__ import annotations

from fastapi import APIRouter, Depends

from ...core.engine import BrowserAgentEngine
from ...models.api import ProfileCreateRequest, ProfileUpdateRequest
from ..dependencies import get_engine

router = APIRouter(prefix="/api/profiles", tags=["profile"])


@router.get("")
def list_profiles(engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    return {"success": True, "items": engine.list_profiles()}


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


@router.get("/{profile_id}/status")
def get_profile_status(profile_id: str, engine: BrowserAgentEngine = Depends(get_engine)) -> dict:
    return {"success": True, "profile": engine.get_profile_status(profile_id)}
