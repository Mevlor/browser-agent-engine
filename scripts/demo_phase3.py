#!/usr/bin/env python
"""阶段三验收演示：任务队列、并发上限、超时、取消。

用法：
  python scripts/demo_phase3.py
  python scripts/demo_phase3.py --keep

流程：
  1. 启动调度器并展示初始状态；
  2. 同一 Profile 连提两个任务 → 第二个必须排队，第一个完成后自动开始；
  3. 不同 Profile 两个任务 → 同时 RUNNING；
  4. 超时任务 → TIMEOUT；
  5. 运行中取消 → CANCELLED；
  6. 打印任务列表与某个任务的落库日志。
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cli_common import bootstrap  # noqa: E402

from app.executor.drission_executor import DrissionExecutor  # noqa: E402
from app.managers.profile_manager import ProfileManager  # noqa: E402
from app.managers.task_manager import TaskManager  # noqa: E402
from app.managers.workflow_registry import WorkflowRegistry  # noqa: E402
from app.models.task import TaskStatus  # noqa: E402
from app.scheduler.task_scheduler import TaskScheduler  # noqa: E402

PAGE = "<!doctype html><html><head><meta charset='utf-8'><title>BA</title></head><body><h1>ok</h1></body></html>"


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        payload = PAGE.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


def step(title: str) -> None:
    print()
    print(f"== {title} " + "=" * max(0, 56 - len(title)))


def _width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def print_tasks(tm: TaskManager, task_ids: list[str]) -> None:
    headers = ("ID", "Profile", "Workflow", "状态", "次数", "耗时(s)")
    rows = []
    for task_id in task_ids:
        task = tm.get_task(task_id)
        rows.append(
            (
                task.id,
                task.profile_id,
                task.workflow_id,
                task.status.value,
                str(task.attempts),
                f"{task.duration_seconds:.2f}" if task.duration_seconds is not None else "-",
            )
        )
    widths = [max(_width(h), *(_width(r[i]) for r in rows)) for i, h in enumerate(headers)]
    header = "  ".join(h + " " * (widths[i] - _width(h)) for i, h in enumerate(headers))
    print(header)
    print("-" * _width(header))
    for row in rows:
        print("  ".join(cell + " " * (widths[i] - _width(cell)) for i, cell in enumerate(row)))


def wait_until(predicate, timeout: float = 20.0, interval: float = 0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="阶段三验收演示")
    parser.add_argument("--keep", action="store_true", help="结束后保留浏览器")
    args = parser.parse_args(argv)

    settings = bootstrap()
    pm = ProfileManager(settings)
    registry = WorkflowRegistry(settings)
    executor = DrissionExecutor(pm, settings, registry=registry)
    tm = TaskManager(pm.db)
    scheduler = TaskScheduler(settings, tm, executor, registry, pm, auto_retry=False, cancel_grace=5)
    recovered = scheduler.start()

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}/"

    failures: list[str] = []
    task_ids: list[str] = []

    try:
        step("1. 调度器状态")
        print(f"启动完成，恢复中断任务 {recovered} 个")
        print(f"初始状态: {scheduler.status()}")

        step("2. 同一 Profile 连续提交 → 第二个排队")
        first = scheduler.submit("account_a", "utility/wait", {"seconds": 2, "url": base})
        second = scheduler.submit("account_a", "utility/wait", {"seconds": 1, "url": base})
        task_ids += [first.id, second.id]

        waiting = wait_until(
            lambda: tm.get_task(first.id).status == TaskStatus.RUNNING
            and tm.get_task(second.id).status == TaskStatus.QUEUED,
            timeout=15,
        )
        print(f"提交后: first={tm.get_task(first.id).status.value}, second={tm.get_task(second.id).status.value}")
        if not waiting:
            failures.append("第一个任务未进入 RUNNING 或第二个任务未排队")

        both_done = wait_until(
            lambda: tm.get_task(first.id).status.is_terminal and tm.get_task(second.id).status.is_terminal,
            timeout=60,
        )
        if not both_done:
            failures.append("同 Profile 的两个任务未在预期时间内完成")
        if tm.get_task(second.id).status != TaskStatus.SUCCESS:
            failures.append(f"第二个任务状态异常: {tm.get_task(second.id).status.value}")

        step("3. 不同 Profile 并发执行")
        print("预热 account_b 浏览器，避免冷启动时间干扰并发测量")
        pm.start_profile("account_b")
        t0 = time.perf_counter()
        a = scheduler.submit("account_a", "utility/wait", {"seconds": 2, "url": base})
        b = scheduler.submit("account_b", "utility/wait", {"seconds": 2, "url": base})
        task_ids += [a.id, b.id]

        overlap = wait_until(
            lambda: tm.get_task(a.id).status == TaskStatus.RUNNING
            and tm.get_task(b.id).status == TaskStatus.RUNNING,
            timeout=30,
        )
        print(f"并发重叠: {'是' if overlap else '否'}")
        if not overlap:
            failures.append("两个 Profile 未同时 RUNNING")

        wait_until(lambda: tm.get_task(a.id).status.is_terminal and tm.get_task(b.id).status.is_terminal, timeout=60)
        elapsed = time.perf_counter() - t0
        print(f"两个 2s 任务总耗时 {elapsed:.2f}s（串行执行约需 4-5s）")
        if elapsed > 10:
            failures.append(f"并发耗时异常: {elapsed:.2f}s")

        step("4. 超时 → TIMEOUT")
        timeout_task = scheduler.submit("account_a", "utility/wait", {"seconds": 30, "url": base}, timeout=2)
        task_ids.append(timeout_task.id)
        wait_until(lambda: tm.get_task(timeout_task.id).status.is_terminal, timeout=30)
        timeout_final = tm.get_task(timeout_task.id)
        print(f"状态={timeout_final.status.value} 耗时={timeout_final.duration_seconds}s 错误={timeout_final.error}")
        if timeout_final.status != TaskStatus.TIMEOUT:
            failures.append(f"超时任务状态异常: {timeout_final.status.value}")

        step("5. 运行中取消 → CANCELLED")
        cancel_task = scheduler.submit("account_b", "utility/wait", {"seconds": 30, "url": base})
        task_ids.append(cancel_task.id)
        wait_until(lambda: tm.get_task(cancel_task.id).status == TaskStatus.RUNNING, timeout=30)
        print(f"当前状态={tm.get_task(cancel_task.id).status.value}，发送取消")
        scheduler.cancel(cancel_task.id)
        wait_until(lambda: tm.get_task(cancel_task.id).status.is_terminal, timeout=30)
        cancel_final = tm.get_task(cancel_task.id)
        print(f"最终状态={cancel_final.status.value} 耗时={cancel_final.duration_seconds}s")
        if cancel_final.status != TaskStatus.CANCELLED:
            failures.append(f"取消任务状态异常: {cancel_final.status.value}")

        step("6. 任务列表")
        print_tasks(tm, task_ids)
        print(f"状态统计: {tm.count_by_status()}")

        step("7. 任务日志（第一个任务）")
        for entry in tm.get_logs(first.id):
            print(f"{entry.level: <7} {entry.message}")

        if any(tm.get_task(t).status == TaskStatus.FAILED for t in task_ids):
            failures.append("存在 FAILED 任务")
    finally:
        step("8. 停止调度器与浏览器")
        scheduler.stop(cancel_running=True, timeout=15)
        if not args.keep:
            for profile_id in ("account_a", "account_b"):
                try:
                    print(f"{profile_id}: {pm.stop_profile(profile_id).status.value}")
                except Exception as exc:
                    print(f"{profile_id}: {exc}")
            pm.shutdown(close_browsers=False)
        server.shutdown()
        server.server_close()

    print()
    if failures:
        print("验收失败:")
        for item in failures:
            print(f"  - {item}")
        return 1
    print("阶段三演示全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
