"""把 Workflow 里的 print() 接进任务日志。

不重定向 sys.stdout：stdout 是进程级的，多 Profile 并发执行会串台。
这里一次性包装 builtins.print，用线程局部上下文判断归属：

- 当前线程绑定了 TaskContext → 输出写进该任务的日志；
- 其他线程（服务自身日志、pytest 的 capsys）→ 原样转给原始 print，行为不变。

这样 Workflow 以及它 import 的 helper 模块里的 print 都能落进任务日志，
不用改用户已有的代码。
"""

from __future__ import annotations

import builtins
import threading
from collections.abc import Callable

_local = threading.local()
_original_print: Callable[..., None] | None = None


def _routed_print(*args: object, **kwargs: object) -> None:
    sink = getattr(_local, "sink", None)
    # 显式 file= 表示用户要写文件：必须原样放行，否则文件内容会静默丢失
    if sink is None or kwargs.get("file") is not None:
        if _original_print is not None:
            _original_print(*args, **kwargs)
        return
    sep = kwargs.get("sep", " ")
    message = sep.join(str(arg) for arg in args) if args else ""
    sink(message)


def install() -> None:
    """进程内只包装一次；重复调用无副作用。"""
    global _original_print
    if _original_print is not None:
        return
    _original_print = builtins.print
    builtins.print = _routed_print


def bind(sink: Callable[[str], None]) -> None:
    """当前线程的 print 转到 sink（通常是 context.log）。"""
    install()
    _local.sink = sink


def unbind() -> None:
    _local.sink = None
