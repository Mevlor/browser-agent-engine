"""凭据库读取：load(代号) -> 字段字典。

凭据存于 config/credentials.json，写入口是管理后台「凭据库」页面（支持 Excel 批量导入）。
值只在本机 workflow 执行时读取——AI / MCP 接口不回显值，因此密码、API key 等
**不要走任务参数**，让 workflow 在这里取。

用法：
    from _lib.credentials import load

    creds = load("shop_pdd")
    user, pwd = creds["username"], creds["password"]
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def default_path() -> Path:
    """凭据文件位置：优先跟随 settings 的配置目录，回退项目根 config/。"""
    try:
        from app.core.config import load_settings

        settings = load_settings(create_dirs=False)
        if settings.config_path:
            return Path(settings.config_path).parent / "credentials.json"
    except Exception:
        pass
    return Path(__file__).resolve().parents[2] / "config" / "credentials.json"


def load(alias: str, *, path: Path | str | None = None) -> dict[str, Any]:
    """读取一条凭据的字段字典；不存在时抛 KeyError 风格的 RuntimeError。"""
    target = Path(path) if path else default_path()
    if not target.is_file():
        raise RuntimeError(f"凭据文件不存在: {target}")
    data = json.loads(target.read_text(encoding="utf-8"))
    entry = data.get(alias)
    if entry is None:
        raise RuntimeError(f"凭据不存在: {alias}")
    return dict(entry.get("fields") or {})


def names(*, path: Path | str | None = None) -> list[str]:
    """本机配置了哪些凭据代号（供 workflow 校验，不要展示给外部）。"""
    target = Path(path) if path else default_path()
    if not target.is_file():
        return []
    return sorted(json.loads(target.read_text(encoding="utf-8")).keys())
