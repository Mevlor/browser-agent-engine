"""调度器真实浏览器集成测试（默认跳过）。

运行：
    cd backend
    BROWSER_AGENT_LIVE=1 python -m pytest tests/test_live_scheduler.py -v

覆盖：真实 Chrome 下的同 Profile 排队、跨 Profile 并发、执行超时。
"""

from __future__ import annotations

import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.executor.drission_executor import DrissionExecutor
from app.managers.profile_manager import ProfileManager
from app.managers.task_manager import TaskManager
from app.managers.workflow_registry import WorkflowRegistry
from app.models.task import TaskStatus
from app.scheduler.task_scheduler import TaskScheduler

pytestmark = pytest.mark.skipif(
    os.environ.get("BROWSER_AGENT_LIVE") != "1",
    reason="需要真实 Chrome：设置 BROWSER_AGENT_LIVE=1 后运行",
)


@pytest.fixture(scope="module")
def server():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            payload = b"<html><head><title>BA</title></head><body>ok</body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}/"
    finally:
        httpd.shutdown()
        httpd.server_close()


@pytest.fixture(scope="module")
def env(tmp_path_factory, server):
    base = tmp_path_factory.mktemp("scheduler")
    settings = Settings()
    settings.storage.database = str(base / "data" / "sched.db")
    settings.storage.logs = str(base / "logs")
    settings.storage.downloads = str(base / "downloads")
    settings.storage.screenshots = str(base / "screenshots")
    settings.storage.profiles = str(base / "profiles")
    settings.browser.headless = os.environ.get("BROWSER_AGENT_LIVE_HEADLESS") == "1"
    settings.scheduler.max_concurrent_profiles = 2
    settings.ensure_directories()

    pm = ProfileManager(settings, seed_path=base / "no_seed.json")
    pm.create_profile({"id": "sched_a", "name": "A", "port": int(os.environ.get("BA_SCHED_PORT_A", "9311"))})
    pm.create_profile({"id": "sched_b", "name": "B", "port": int(os.environ.get("BA_SCHED_PORT_B", "9312"))})

    registry = WorkflowRegistry(settings)
    executor = DrissionExecutor(pm, settings, registry=registry, lock_timeout=30)
    task_manager = TaskManager(pm.db)
    scheduler = TaskScheduler(
        settings, task_manager, executor, registry, pm, auto_retry=False, cancel_grace=2
    )
    scheduler.start()

    ctx = SimpleNamespace(
        pm=pm,
        scheduler=scheduler,
        tm=task_manager,
        registry=registry,
        url=server,
    )
    try:
        yield ctx
    finally:
        scheduler.stop(cancel_running=True, timeout=15)
        pm.shutdown(close_browsers=True)


def wait_until(predicate, timeout: float = 60.0, interval: float = 0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    return None


def test_same_profile_queues_and_runs(env) -> None:
    first = env.scheduler.submit("sched_a", "utility/wait", {"seconds": 2, "url": env.url})
    second = env.scheduler.submit("sched_a", "utility/wait", {"seconds": 1, "url": env.url})

    assert wait_until(
        lambda: env.tm.get_task(first.id).status == TaskStatus.RUNNING
        and env.tm.get_task(second.id).status == TaskStatus.QUEUED,
        timeout=30,
    ), "第二个任务未排队"

    assert wait_until(
        lambda: env.tm.get_task(first.id).status.is_terminal
        and env.tm.get_task(second.id).status.is_terminal,
        timeout=90,
    )
    assert env.tm.get_task(first.id).status == TaskStatus.SUCCESS
    assert env.tm.get_task(second.id).status == TaskStatus.SUCCESS


def test_different_profiles_overlap(env) -> None:
    env.pm.start_profile("sched_a")
    env.pm.start_profile("sched_b")

    a = env.scheduler.submit("sched_a", "utility/wait", {"seconds": 2, "url": env.url})
    b = env.scheduler.submit("sched_b", "utility/wait", {"seconds": 2, "url": env.url})

    assert wait_until(
        lambda: env.tm.get_task(a.id).status == TaskStatus.RUNNING
        and env.tm.get_task(b.id).status == TaskStatus.RUNNING,
        timeout=30,
    ), "两个 Profile 未同时执行"

    assert wait_until(
        lambda: env.tm.get_task(a.id).status.is_terminal and env.tm.get_task(b.id).status.is_terminal,
        timeout=60,
    )


def test_task_timeout(env) -> None:
    task = env.scheduler.submit("sched_a", "utility/wait", {"seconds": 30, "url": env.url}, timeout=2)
    final = wait_until(
        lambda: env.tm.get_task(task.id).status.is_terminal and env.tm.get_task(task.id),
        timeout=60,
    )
    assert final.status == TaskStatus.TIMEOUT
    assert "超时" in (final.error or "")
