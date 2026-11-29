"""Profile 数据模型（对外契约）。

Profile 只描述浏览器身份：ID、端口、用户数据目录、启用状态。
运行状态（进程、连接、当前任务）属于运行时数据，见 ProfileRuntimeStatus。
"""

from __future__ import annotations

import re
from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field, field_validator

PROFILE_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")


class ProfileStatus(str, Enum):
    STOPPED = "STOPPED"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    ERROR = "ERROR"


class ProfileCreate(BaseModel):
    id: str
    name: str = ""
    port: int
    user_data_path: str | None = None
    enabled: bool = True

    @field_validator("id")
    @classmethod
    def _check_id(cls, v: str) -> str:
        if not PROFILE_ID_PATTERN.match(v):
            raise ValueError("profile id 只能包含字母、数字、下划线和中划线，且不能以符号开头（最长 64）")
        return v

    @field_validator("port")
    @classmethod
    def _check_port(cls, v: int) -> int:
        if not 1024 <= v <= 65535:
            raise ValueError("port 必须在 1024-65535 之间")
        return v


class ProfileConfig(BaseModel):
    id: str
    name: str = ""
    port: int
    user_data_path: str
    enabled: bool = True
    created_at: datetime | None = None


class ProfileRuntimeStatus(BaseModel):
    profile_id: str
    name: str = ""
    status: ProfileStatus = ProfileStatus.STOPPED
    port: int
    user_data_path: str
    pid: int | None = None
    connected: bool = False
    current_task_id: str | None = None
    last_error: str | None = None
    debug_url: str = Field(default="")

    @property
    def is_running(self) -> bool:
        return self.status == ProfileStatus.RUNNING and self.connected
