#!/usr/bin/env python
"""启动 Browser Agent Engine HTTP 服务（REST + MCP 同端口）。

用法：
  python scripts/server.py
  python scripts/server.py --host 127.0.0.1 --port 8000

默认只监听本机，不对外暴露。MCP 端点为 http://<host>:<port>/mcp。
"""

from __future__ import annotations

import argparse
import copy
import logging
import os
import re
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.core.config import load_settings  # noqa: E402


class _SignatureMaskFilter(logging.Filter):
    """访问日志里隐藏签名参数：完整 sig 等同于一张短期通行证。"""

    _PATTERN = re.compile(r"([?&](?:sig|exp)=)[^&]*")

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3:
            values = list(args)
            values[2] = self._PATTERN.sub(r"\1***", str(values[2]))
            record.args = tuple(values)
        return True


def _log_config():
    """在 uvicorn 默认日志配置上挂一个签名遮罩；失败时回退默认配置。"""
    try:
        from uvicorn.config import LOGGING_CONFIG

        config = copy.deepcopy(LOGGING_CONFIG)
        config.setdefault("filters", {})["mask_signature"] = {"()": _SignatureMaskFilter}
        config["handlers"]["access"]["filters"] = ["mask_signature"]
        return config
    except Exception:
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="启动 Browser Agent Engine")
    parser.add_argument("--host", default=None, help="监听地址，默认取配置（127.0.0.1）")
    parser.add_argument("--port", type=int, default=None, help="监听端口，默认取配置（8000）")
    parser.add_argument("--log-level", default="info")
    args = parser.parse_args(argv)

    settings = load_settings()
    host = args.host or settings.server.host
    port = args.port or settings.server.port

    # 安全护栏：无鉴权时只允许监听本机；对外监听必须显式开启并配置令牌
    loopback = {"127.0.0.1", "localhost", "::1"}
    if host not in loopback:
        if not settings.server.allow_remote:
            print(f"[FAIL] 拒绝监听 {host}：服务默认无鉴权，只允许本机访问。")
            print("       确需对外，请在 config/settings.json 设置 server.allow_remote=true 并配置 server.auth_token。")
            return 2
        if not settings.server.auth_token.strip():
            print(f"[FAIL] 拒绝监听 {host}：server.allow_remote=true 但未配置 server.auth_token。")
            return 2
        print(f"[WARN] 正在对外监听 {host}：/api 与 /mcp 需要携带 X-Auth-Token。")

    # 先做一次实例锁预检，避免第二个进程抛出长篇堆栈
    from filelock import FileLock, Timeout

    lock_path = settings.database_path.parent / ".engine.lock"
    probe = FileLock(str(lock_path))
    try:
        probe.acquire(timeout=0)
    except (Timeout, PermissionError):
        print(f"[FAIL] 服务已在运行：{lock_path} 被占用。如需重启，请先停止已有进程。")
        return 1
    finally:
        try:
            probe.release()
        except Exception:
            pass

    import uvicorn

    # 先探测端口能否绑定：Windows 会动态保留端口段（WinError 10013），提前给出明确提示
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    probe = socket.socket(family, socket.SOCK_STREAM)
    try:
        probe.bind((host, port))
    except OSError as exc:
        if getattr(exc, "winerror", None) == 10013:
            hint = "端口落在 Windows 保留段，用 `netsh interface ipv4 show excludedportrange protocol=tcp` 查看，换一个端口"
        else:
            hint = "端口已被其他程序占用"
        print(f"[FAIL] 无法监听 {host}:{port}：{hint}（{exc}）")
        return 2
    finally:
        probe.close()

    # 让 Engine 能把「实际监听地址」回报给前端（命令行覆盖配置文件时尤其需要）
    if args.host:
        os.environ["BA_RUNTIME_HOST"] = host
    else:
        os.environ.pop("BA_RUNTIME_HOST", None)
    if args.port:
        os.environ["BA_RUNTIME_PORT"] = str(port)
    else:
        os.environ.pop("BA_RUNTIME_PORT", None)

    print(f"Browser Agent Engine 启动中: http://{host}:{port}")
    print(f"  REST 文档: http://{host}:{port}/docs")
    print(f"  MCP 端点 : http://{host}:{port}/mcp")
    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        log_level=args.log_level,
        log_config=_log_config(),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
