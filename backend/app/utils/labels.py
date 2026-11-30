"""名称优先的展示格式化。

workflow/profile 的名称分散在 manifest 与 profiles 表里，
解析可能失败（已删除、传入非法 id），一律回退到 id 本身。
"""

from __future__ import annotations

from typing import Any


def entity_label(name: str | None, entity_id: str) -> str:
    """日志/展示用标签：有名称时显示「名称 (id)」，否则退回 id。"""
    clean = (name or "").strip()
    return f"{clean} ({entity_id})" if clean and clean != entity_id else entity_id


def workflow_label(registry: Any, workflow_id: str, version: str | None = None) -> str:
    """「Workflow 名称 (id)」；id 为空返回空串，找不到名称返回 id。"""
    if not workflow_id:
        return ""
    name = ""
    try:
        name = registry.get_workflow(workflow_id, version or None).name or ""
    except Exception:
        pass
    return entity_label(name, workflow_id)


def profile_label(pm: Any, profile_id: str) -> str:
    """「Profile 名称 (id)」；找不到名称返回 id。"""
    if not profile_id:
        return ""
    name = ""
    try:
        name = pm.get_profile(profile_id).name or ""
    except Exception:
        pass
    return entity_label(name, profile_id)
