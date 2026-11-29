"""调试用 Workflow：等待指定秒数，期间持续响应取消。

用于验证调度器的超时、取消与强制终止逻辑，也可作为新环境的连通性自检。
"""

from __future__ import annotations

import time


def execute(tab, params, context):
    seconds = int(params["seconds"])
    url = params.get("url")

    if url:
        context.log(f"打开 {url}")
        # DrissionPage 的 get() 加载失败时返回 False 而不抛异常，必须显式判断
        if tab.get(url) is False:
            raise RuntimeError(f"页面打开失败（域名无法解析、连接被拒绝或证书错误）: {url}")
        tab.wait.doc_loaded(timeout=30)
        context.check_cancelled()

    deadline = time.monotonic() + seconds
    context.log(f"开始等待 {seconds}s")
    while time.monotonic() < deadline:
        context.check_cancelled()
        time.sleep(min(0.2, max(0.01, deadline - time.monotonic())))

    return {
        "success": True,
        "message": f"等待 {seconds}s 完成",
        "data": {"waited": seconds, "url": url},
    }
