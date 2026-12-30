"""API 请求模型。响应直接使用 engine 返回的 dict，避免重复建模。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from .profile import ProfileCreate


class ProfileCreateRequest(ProfileCreate):
    """复用 ProfileCreate 的 id/port 校验，非法值由 FastAPI 直接返回 422。"""


class ProfileUpdateRequest(BaseModel):
    name: str | None = None
    port: int | None = Field(default=None, ge=1024, le=65535)
    enabled: bool | None = None


class TaskSubmitRequest(BaseModel):
    workflow: str = Field(..., description="Workflow ID，如 ecommerce/export_orders")
    profile: str = Field(..., description="Profile ID，如 account_a")
    params: dict[str, Any] = Field(default_factory=dict)
    workflow_version: str | None = None
    timeout: int | None = Field(
        default=None, ge=0, description="任务超时秒数；0 表示不限制，缺省用 Workflow 或系统默认"
    )
    max_runtime: int | None = Field(
        default=None, ge=0, description="绝对运行上限（秒），心跳不能突破；0 表示不限制"
    )


class SettingsUpdateRequest(BaseModel):
    max_concurrent_profiles: int | None = None
    default_timeout: int | None = None
    retry_times: int | None = None
    keep_alive: bool | None = None
    close_after_task: bool | None = None
    headless: bool | None = None
    downloads: str | None = None
    screenshots: str | None = None
    log_retention_days: int | None = None
    artifact_retention_days: int | None = None
    auto_retry: bool | None = None
    server_host: str | None = None
    server_port: int | None = None
    #: 允许监听非回环地址（对外访问）；必须同时配置访问令牌，否则保存/启动都会被拒
    allow_remote: bool | None = None
    auth_token: str | None = None
    #: 是否允许 AI 通过 MCP 新建/修改 Workflow（读能力不受影响）
    workflow_write_enabled: bool | None = None
