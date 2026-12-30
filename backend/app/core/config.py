"""配置管理。

配置来源优先级：显式传入路径 > 环境变量 BROWSER_AGENT_CONFIG > config/settings.json > 代码默认值。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_validator

from ..utils.errors import ConfigError
from ..utils.paths import CONFIG_DIR, PROJECT_ROOT, ensure_dir, resolve_path

DEFAULT_SETTINGS_PATH = CONFIG_DIR / "settings.json"
ENV_CONFIG_PATH = "BROWSER_AGENT_CONFIG"

#: 视为「仅本机」的监听地址；其余地址视为对外监听，必须显式开启 allow_remote 并配置令牌
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def is_loopback_host(host: str | None) -> bool:
    return (host or "").strip().lower() in LOOPBACK_HOSTS


class ServerSettings(BaseModel):
    host: str = "127.0.0.1"
    port: int = 9000
    #: 访问令牌。配置后 /api/* 与 /mcp 需要携带 X-Auth-Token（或 Authorization: Bearer）
    auth_token: str = ""
    #: 是否允许监听非回环地址；必须同时配置 auth_token，否则启动直接拒绝
    allow_remote: bool = False

    @field_validator("port")
    @classmethod
    def _check_port(cls, v: int) -> int:
        if not 1 <= v <= 65535:
            raise ValueError("server.port 必须在 1-65535 之间")
        return v


class SchedulerSettings(BaseModel):
    max_concurrent_profiles: int = 3
    default_timeout: int = 300
    retry_times: int = 1
    #: 失败后是否自动重试。默认关闭：很多 Workflow 有副作用，重跑需人工确认
    auto_retry: bool = False

    @field_validator("max_concurrent_profiles")
    @classmethod
    def _check_concurrency(cls, v: int) -> int:
        if v < 1:
            raise ValueError("scheduler.max_concurrent_profiles 必须 >= 1")
        return v

    @field_validator("default_timeout")
    @classmethod
    def _check_timeout(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("scheduler.default_timeout 必须 > 0")
        return v

    @field_validator("retry_times")
    @classmethod
    def _check_retry(cls, v: int) -> int:
        if v < 0:
            raise ValueError("scheduler.retry_times 不能为负")
        return v


class BrowserSettings(BaseModel):
    executable_path: str = ""
    headless: bool = False
    keep_alive: bool = True
    #: 任务执行完就关闭该 Profile 的浏览器（释放内存；人工启动的会话不受影响）
    close_after_task: bool = False
    launch_timeout: int = 30
    extra_args: list[str] = Field(default_factory=list)


class WorkflowSettings(BaseModel):
    """Workflow 写权限：只影响 MCP 的创建/修改/回滚，读能力不受影响。"""

    write_enabled: bool = True


class StorageSettings(BaseModel):
    database: str = "./data/browser_agent.db"
    logs: str = "./logs"
    downloads: str = "./downloads"
    screenshots: str = "./screenshots"
    profiles: str = "./profiles"
    workflows: str = "./workflows"
    #: 使用者经验库（markdown 主题文件），由 MCP 的 remember 追加
    knowledge: str = "./knowledge"
    log_retention_days: int = 14
    #: 任务产物（下载/截图）与任务日志在数据库中的保留天数
    artifact_retention_days: int = 30


class Settings(BaseModel):
    server: ServerSettings = Field(default_factory=ServerSettings)
    scheduler: SchedulerSettings = Field(default_factory=SchedulerSettings)
    browser: BrowserSettings = Field(default_factory=BrowserSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)
    workflow: WorkflowSettings = Field(default_factory=WorkflowSettings)
    #: 外部服务地址（如验证码后台）：名称 -> URL。属于环境配置，不走任务参数
    services: dict[str, str] = Field(default_factory=dict)
    config_path: Path | None = Field(default=None, exclude=True)

    # ---- 解析后的绝对路径 ----
    @property
    def database_path(self) -> Path:
        return resolve_path(self.storage.database)

    @property
    def logs_dir(self) -> Path:
        return resolve_path(self.storage.logs)

    @property
    def downloads_dir(self) -> Path:
        return resolve_path(self.storage.downloads)

    @property
    def screenshots_dir(self) -> Path:
        return resolve_path(self.storage.screenshots)

    @property
    def profiles_dir(self) -> Path:
        return resolve_path(self.storage.profiles)

    @property
    def workflows_dir(self) -> Path:
        return resolve_path(self.storage.workflows)

    @property
    def knowledge_dir(self) -> Path:
        return resolve_path(self.storage.knowledge)

    def ensure_directories(self) -> None:
        for p in (
            self.database_path.parent,
            self.logs_dir,
            self.downloads_dir,
            self.screenshots_dir,
            self.profiles_dir,
            self.workflows_dir,
        ):
            ensure_dir(p)

    def to_json(self, *, mask_secrets: bool = False) -> dict[str, Any]:
        data = self.model_dump(mode="json", exclude={"config_path"})
        server = data.get("server")
        if mask_secrets and isinstance(server, dict):
            # 只在展示时回显「是否已配置」，不把令牌本身发给调用方，也不写进配置文件
            token = str(server.get("auth_token") or "")
            server["auth_token_set"] = bool(token)
            if token:
                server["auth_token"] = "***"
        return data


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _default_dict() -> dict[str, Any]:
    return Settings().model_dump(mode="json", exclude={"config_path"})


def load_settings(path: str | Path | None = None, *, create_dirs: bool = True) -> Settings:
    """加载配置。显式指定的路径不存在时直接报错，避免静默使用默认值。"""
    explicit = path is not None
    raw_path = path or os.environ.get(ENV_CONFIG_PATH) or DEFAULT_SETTINGS_PATH
    config_path = Path(raw_path)
    if not config_path.is_absolute():
        config_path = (PROJECT_ROOT / config_path).resolve()

    data: dict[str, Any] = {}
    if config_path.is_file():
        try:
            with config_path.open("r", encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"配置文件不是合法 JSON: {config_path} ({exc})") from exc
        if not isinstance(data, dict):
            raise ConfigError(f"配置文件根节点必须是对象: {config_path}")
    elif explicit:
        raise ConfigError(f"配置文件不存在: {config_path}")

    try:
        settings = Settings(**_deep_merge(_default_dict(), data))
    except Exception as exc:  # pydantic ValidationError
        raise ConfigError(f"配置内容非法: {config_path} ({exc})") from exc

    settings.config_path = config_path
    if create_dirs:
        settings.ensure_directories()
    return settings


def save_settings(settings: Settings, path: str | Path | None = None) -> Path:
    """把配置写回 JSON（供后续设置页面使用）。"""
    target = Path(path) if path else (settings.config_path or DEFAULT_SETTINGS_PATH)
    ensure_dir(target.parent)
    with target.open("w", encoding="utf-8") as f:
        json.dump(settings.to_json(), f, ensure_ascii=False, indent=2)
        f.write("\n")
    return target
