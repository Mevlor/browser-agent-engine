"""日志配置：控制台 + 滚动文件。"""

from __future__ import annotations

import sys

from loguru import logger

from ..core.config import Settings

_configured = False


def configure_logging(settings: Settings, level: str = "INFO") -> None:
    """初始化全局日志。重复调用会重建 sink，便于测试。

    统一为所有日志记录提供 module / task_id 默认值，
    业务代码用 logger.bind(module="profile_manager", task_id=task_id) 追加维度。
    """
    global _configured
    logger.remove()
    logger.configure(extra={"module": "app", "task_id": "-"})
    logger.add(
        sys.stderr,
        level=level,
        format="<green>{time:HH:mm:ss}</green> | <level>{level: <7}</level> | "
        "<cyan>{extra[module]}</cyan> | {message}",
        colorize=True,
    )
    logger.add(
        str(settings.logs_dir / "engine.log"),
        level=level,
        rotation="10 MB",
        retention=f"{settings.storage.log_retention_days} days",
        encoding="utf-8",
        enqueue=True,
        backtrace=True,
        diagnose=False,
        format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <7} | {extra[module]} | "
        "{extra[task_id]} | {message}",
    )
    _configured = True


def is_configured() -> bool:
    return _configured
