#!/usr/bin/env python
"""服务守护进程：崩溃重启 + 健康检查 + 调度器降级后自动重启。

用法：
  python scripts/watchdog.py                     # 守护配置文件里的端口
  python scripts/watchdog.py --port 8010 --degraded-restart
  python scripts/watchdog.py --max-restarts 10   # 连续重启超过上限则退出

设计说明：
- **崩溃重启**：子进程退出（崩溃、被系统杀掉）后按指数退避重启（1s→2s→4s…上限 60s）；
- **僵死检测**：/healthz 连续失败且超过启动宽限期，判定僵死并重启；
- **降级重启**：scheduler.degraded=True 表示累计出现 max_orphans 个无法回收的执行线程，
  此时在**没有运行中任务**的前提下重启进程——这是释放卡死线程的唯一可靠方式
  （Python 无法安全强杀线程，只有进程退出能回收）；
- **退出**：Ctrl+C / SIGTERM 会先尝试停止子进程再退出，不会留下孤儿服务。

日志：logs/watchdog.log（5MB × 3 滚动）
"""

from __future__ import annotations

import argparse
import json
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from loguru import logger

ROOT = Path(__file__).resolve().parents[1]
SERVER_SCRIPT = ROOT / "scripts" / "server.py"
LOG_DIR = ROOT / "logs"


def _http_json(url: str, timeout: float = 3.0) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 - 只访问本机
        return json.loads(response.read().decode("utf-8"))


class Watchdog:
    def __init__(
        self,
        port: int,
        *,
        host: str = "127.0.0.1",
        interval: float = 3.0,
        startup_timeout: float = 60.0,
        degraded_restart: bool = True,
        max_restarts: int = 0,
    ):
        self.host = host
        self.port = port
        self.base = f"http://{host}:{port}"
        self.interval = max(1.0, float(interval))
        self.startup_timeout = max(10.0, float(startup_timeout))
        self.degraded_restart = degraded_restart
        self.max_restarts = max(0, int(max_restarts))
        self._proc: subprocess.Popen | None = None
        self._stopping = False

    # ---------------------------- 子进程 ----------------------------
    def _spawn(self) -> None:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        output = (LOG_DIR / "server.out.log").open("a", encoding="utf-8")
        self._proc = subprocess.Popen(
            [sys.executable, str(SERVER_SCRIPT), "--port", str(self.port)],
            cwd=str(ROOT),
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        logger.info(f"启动服务进程 pid={self._proc.pid} port={self.port}")

    def _stop_child(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None or proc.poll() is not None:
            return
        logger.info(f"停止服务进程 pid={proc.pid}")
        proc.terminate()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            logger.warning("服务进程 30s 未退出，强制结束")
            proc.kill()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass

    # ---------------------------- 巡检 ----------------------------
    def _status(self) -> dict | None:
        try:
            return _http_json(f"{self.base}/api/system/status", timeout=10)
        except Exception:
            return None

    def _supervise(self) -> str:
        """返回本次退出的原因：exit / hang / degraded。"""
        deadline = time.monotonic() + self.startup_timeout
        failures = 0
        while not self._stopping:
            assert self._proc is not None
            if self._proc.poll() is not None:
                return "exit"

            try:
                _http_json(f"{self.base}/healthz", timeout=3)
                failures = 0
            except Exception:
                failures += 1
                if time.monotonic() > deadline and failures >= 3:
                    logger.error("健康检查连续失败，判定服务僵死")
                    self._stop_child()
                    return "hang"

            if failures == 0 and self.degraded_restart:
                status = self._status()
                if status and status.get("scheduler", {}).get("degraded"):
                    running = status["scheduler"].get("running") or []
                    if running:
                        logger.warning(
                            f"调度器已降级，但仍有 {len(running)} 个任务在运行，等待空闲后再重启"
                        )
                    else:
                        logger.error("调度器已降级且无运行中任务，重启进程以释放孤立线程")
                        self._stop_child()
                        return "degraded"

            if self._sleep(self.interval):
                return "stop"
        return "stop"

    def _sleep(self, seconds: float) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self._stopping:
                return True
            time.sleep(min(0.5, max(0.05, end - time.monotonic())))
        return False

    # ---------------------------- 主循环 ----------------------------
    def run(self) -> int:
        restarts = 0
        while not self._stopping:
            started = time.monotonic()
            self._spawn()
            reason = self._supervise()
            if self._stopping:
                break

            uptime = time.monotonic() - started
            if uptime > 300:  # 稳定运行 5 分钟后重新计数
                restarts = 0
            restarts += 1

            if self.max_restarts and restarts > self.max_restarts:
                logger.error(f"重启次数超过上限（{self.max_restarts}），守护进程退出")
                return 1

            delay = min(60, 2 ** min(restarts, 6))
            logger.info(f"服务将重启（原因={reason}，第 {restarts} 次，{delay}s 后）")
            if self._sleep(delay):
                break

        self._stop_child()
        logger.info("守护进程已退出")
        return 0

    def stop(self, *_args) -> None:
        logger.info("收到退出信号，正在停止…")
        self._stopping = True


def main(argv: list[str] | None = None) -> int:
    sys.path.insert(0, str(ROOT / "backend"))
    from app.core.config import load_settings

    settings = load_settings(create_dirs=False)

    parser = argparse.ArgumentParser(description="Browser Agent Engine 守护进程")
    parser.add_argument("--port", type=int, default=settings.server.port)
    parser.add_argument("--host", default=settings.server.host)
    parser.add_argument("--interval", type=float, default=3.0, help="巡检间隔（秒）")
    parser.add_argument("--startup-timeout", type=float, default=60.0, help="启动宽限期（秒）")
    parser.add_argument(
        "--no-degraded-restart",
        action="store_true",
        help="调度器降级时不自动重启（默认会重启）",
    )
    parser.add_argument("--max-restarts", type=int, default=0, help="连续重启上限，0 表示不限制")
    args = parser.parse_args(argv)

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger.add(
        LOG_DIR / "watchdog.log",
        rotation="5 MB",
        retention=3,
        encoding="utf-8",
        enqueue=True,
        format="{time:YYYY-MM-DD HH:mm:ss} | {level: <7} | {message}",
    )

    watchdog = Watchdog(
        args.port,
        host=args.host,
        interval=args.interval,
        startup_timeout=args.startup_timeout,
        degraded_restart=not args.no_degraded_restart,
        max_restarts=args.max_restarts,
    )
    signal.signal(signal.SIGINT, watchdog.stop)
    try:
        signal.signal(signal.SIGTERM, watchdog.stop)
    except (AttributeError, ValueError):  # pragma: no cover - 某些平台不支持
        pass

    logger.info(f"守护启动：{watchdog.base}（降级重启={watchdog.degraded_restart}）")
    return watchdog.run()


if __name__ == "__main__":
    raise SystemExit(main())
