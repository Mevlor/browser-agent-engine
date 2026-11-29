"""Workflow 数据模型：manifest 定义、运行时信息、校验结果。

manifest.json 是 Workflow 的对外契约，Registry 据此做发现、参数校验与启用管理。
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

WORKFLOW_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*(/[a-z0-9][a-z0-9_-]*)*$")
VERSION_PATTERN = re.compile(r"^\d+\.\d+\.\d+$")

ParamType = Literal["string", "integer", "number", "boolean", "array", "object"]


class ParamSpec(BaseModel):
    """单个参数定义。

    除类型与必填外，还支持内容约束：required 只保证字段存在，
    要拒绝空串/纯空白需依赖 allow_blank=False（string 的默认行为）。
    """

    type: ParamType = "string"
    required: bool = False
    default: Any = None
    description: str = ""
    choices: list[Any] | None = None
    #: string 为最小长度，array 为最少元素个数
    min_length: int | None = None
    #: string 为最大长度，array 为最多元素个数
    max_length: int | None = None
    #: 仅 string：正则（search 语义）
    pattern: str | None = None
    #: 仅 string：是否允许空串与纯空白，默认不允许（required 字段强制非空）
    allow_blank: bool = False
    #: 仅 integer / number：最小值（含）
    minimum: float | None = None
    #: 仅 integer / number：最大值（含）
    maximum: float | None = None

    @field_validator("min_length", "max_length")
    @classmethod
    def _check_length(cls, v: int | None) -> int | None:
        if v is not None and v < 0:
            raise ValueError("min_length / max_length 不能为负")
        return v

    @field_validator("pattern")
    @classmethod
    def _check_pattern(cls, v: str | None) -> str | None:
        if v:
            try:
                re.compile(v)
            except re.error as exc:
                raise ValueError(f"pattern 不是合法正则: {exc}") from exc
        return v

    @model_validator(mode="after")
    def _check_consistency(self) -> ParamSpec:
        if (
            self.min_length is not None
            and self.max_length is not None
            and self.min_length > self.max_length
        ):
            raise ValueError("min_length 不能大于 max_length")
        if self.pattern and self.type != "string":
            raise ValueError("pattern 只能用于 string 类型")
        if (self.min_length is not None or self.max_length is not None) and self.type not in (
            "string",
            "array",
        ):
            raise ValueError("min_length / max_length 只能用于 string 或 array 类型")
        if self.allow_blank and self.type != "string":
            raise ValueError("allow_blank 只能用于 string 类型")
        if (self.minimum is not None or self.maximum is not None) and self.type not in (
            "integer",
            "number",
        ):
            raise ValueError("minimum / maximum 只能用于 integer 或 number 类型")
        if (
            self.minimum is not None
            and self.maximum is not None
            and self.minimum > self.maximum
        ):
            raise ValueError("minimum 不能大于 maximum")
        return self


class WorkflowManifest(BaseModel):
    id: str
    name: str
    version: str = "1.0.0"
    description: str = ""
    category: str = ""
    entry: str = "workflow.py"
    function: str = "execute"
    #: 该 Workflow 的默认超时秒数；0 表示不限制，缺省用系统配置
    timeout: int | None = None
    #: 绝对运行上限（秒），心跳不能突破；0/缺省表示不限制
    max_runtime: int | None = None
    params: dict[str, ParamSpec] = Field(default_factory=dict)

    @field_validator("timeout", "max_runtime")
    @classmethod
    def _check_timeout(cls, v: int | None) -> int | None:
        if v is not None and v < 0:
            raise ValueError("timeout / max_runtime 不能为负；0 表示不限制")
        return v

    @field_validator("id")
    @classmethod
    def _check_id(cls, v: str) -> str:
        if not WORKFLOW_ID_PATTERN.match(v):
            raise ValueError("id 只能由小写字母、数字、下划线、中划线组成，可用 / 分层，如 ecommerce/export_orders")
        return v

    @field_validator("version")
    @classmethod
    def _check_version(cls, v: str) -> str:
        if not VERSION_PATTERN.match(v):
            raise ValueError("version 必须形如 1.0.0")
        return v

    @field_validator("entry")
    @classmethod
    def _check_entry(cls, v: str) -> str:
        if not v or v.startswith(("/", "\\")) or ".." in v.replace("\\", "/").split("/"):
            raise ValueError("entry 必须是 Workflow 目录内的相对路径，禁止路径穿越")
        return v

    @property
    def resolved_category(self) -> str:
        if self.category:
            return self.category
        return self.id.split("/")[0] if "/" in self.id else "default"

    def version_tuple(self) -> tuple[int, int, int]:
        major, minor, patch = self.version.split(".")
        return int(major), int(minor), int(patch)


class WorkflowInfo(BaseModel):
    """Registry 对外返回的 Workflow 视图。"""

    id: str
    name: str
    version: str
    description: str = ""
    category: str = ""
    entry: str
    function: str
    path: str
    enabled: bool = True
    params: dict[str, ParamSpec] = Field(default_factory=dict)
    timeout: int | None = None
    max_runtime: int | None = None
    valid: bool = True
    error: str | None = None


class WorkflowValidationResult(BaseModel):
    id: str
    version: str | None = None
    valid: bool
    errors: list[str] = Field(default_factory=list)


class RunnableWorkflow(BaseModel):
    """已加载、可直接执行的 Workflow。"""

    info: WorkflowInfo
    callable: Any = Field(exclude=True)

    model_config = {"arbitrary_types_allowed": True}
