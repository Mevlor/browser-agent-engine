"""公共步骤库示例：给 Workflow 复用的工具函数。

放在 workflows/_lib/ 下，Workflow 里在**模块顶部**导入：
    from _lib.demo_helpers import read_table, save_json

注意：
- 这里不启动浏览器、不碰 Profile，只做纯计算或轻量页面操作；
- 改本文件后，引用它的 Workflow 会自动重载，无需重启服务。
"""

from __future__ import annotations

import functools
import json
import time
from pathlib import Path
from typing import Any, Callable

from _lib.credentials import load as load_credentials


def read_table(tab, locator: str = "table", max_rows: int = 100) -> list[list[str]]:
    """把表格读成二维文本；整表找不到时返回空列表（不抛异常）。

    注意：s_ele 找不到时返回的是 NoneElement（假值），必须用 `if not table` 判断；
    写 `is None` 永远不成立，后面取属性会抛 ElementNotFoundError。
    """
    table = tab.s_ele(locator, timeout=5)
    if not table:
        return []
    rows: list[list[str]] = []
    for index, tr in enumerate(table.eles("tag:tr"), start=1):
        if index > max_rows:
            break
        cells = [cell.text.strip() for cell in tr.eles("tag:td") or tr.eles("tag:th")]
        rows.append(cells)
    return rows


def save_json(context, name: str, payload: Any) -> Path:
    """把结果写成 JSON 进产物目录，并登记为任务产物。"""
    target = Path(context.download_dir) / name
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    context.add_file(target)
    return target


def try_credentials(alias: str) -> dict[str, Any]:
    """按代号取凭据；代号为空或不存在时返回空字典，不打断流程。

    真实密码、API key 只能这样取——不要放进任务参数（参数会落库并进日志）。
    """
    if not alias:
        return {}
    try:
        return load_credentials(alias)
    except Exception:
        return {}


def retry(times: int = 2, delay: float = 0.5) -> Callable:
    """轻量重试装饰器：只重试普通异常，取消/超时异常必须原样冒泡。"""

    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            last: Exception | None = None
            for attempt in range(times + 1):
                try:
                    return func(*args, **kwargs)
                except (KeyboardInterrupt, SystemExit):
                    raise
                except Exception as exc:  # 页面抖动类错误允许重试
                    last = exc
                    if attempt < times:
                        time.sleep(delay)
            raise last  # type: ignore[misc]

        return wrapper

    return decorator


def dismiss_popups(tab, locators: tuple[str, ...] = (".modal-close", "[aria-label=关闭]", "#close")) -> int:
    """尝试关掉常见弹窗；返回关掉的数量。真实站点把选择器配得更贴切即可。"""
    closed = 0
    for locator in locators:
        for element in tab.eles(locator):
            if element.states.is_displayed:
                element.click()
                closed += 1
    return closed
