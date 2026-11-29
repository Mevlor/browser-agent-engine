"""FastAPI 依赖注入。"""

from __future__ import annotations

from fastapi import Request

from ..core.engine import BrowserAgentEngine


def get_engine(request: Request) -> BrowserAgentEngine:
    engine = getattr(request.app.state, "engine", None)
    if engine is None:  # lifespan 未执行（正常不会发生）
        raise RuntimeError("Engine 尚未初始化")
    return engine
