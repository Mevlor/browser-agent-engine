from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from app.executor.drission_executor import DrissionExecutor
from app.managers.task_manager import TaskManager
from app.managers.workflow_registry import WorkflowRegistry
from app.models.task import TaskStatus
from app.scheduler.task_scheduler import TaskScheduler
from app.utils.errors import (
    ProfileDisabled,
    SchedulerDegraded,
    TaskStateError,
    WorkflowDisabled,
    WorkflowNotFound,
    WorkflowParamError,
)
from helpers import make_profile
from test_workflows import make_workflow

SLEEP_CODE = """
import time

def execute(tab, params, context):
    tab.get(params.get("url", "about:blank"))
    seconds = float(params.get("seconds", 0))
    if params.get("ignore_cancel"):
        time.sleep(seconds)
    else:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            context.check_cancelled()
            time.sleep(0.02)
    if params.get("fail"):
        raise ValueError("故意失败")
    return {"success": True, "profile": context.profile_id}
"""

HANG_CODE = """
import time

def execute(tab, params, context):
    while True:
        time.sleep(0.2)
"""

BLOCKED_CODE = """
import threading

def execute(tab, params, context):
    # 无限等待属于单个 C 调用，异步异常送达不了，只能靠强杀 + 放弃
    threading.Event().wait()
"""

FAIL_ONCE_CODE = """
_state = {"n": 0}

def execute(tab, params, context):
    _state["n"] += 1
    if _state["n"] == 1:
        raise ValueError("第一次失败")
    return {"success": True, "attempt": _state["n"]}
"""

WF_PARAMS = {
    "seconds": {"type": "number", "default": 0},
    "ignore_cancel": {"type": "boolean", "default": False},
    "fail": {"type": "boolean", "default": False},
    "url": {"type": "string"},
}


def wait_for(predicate, timeout: float = 6.0, interval: float = 0.02, message: str = "等待条件超时"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError(message)


@pytest.fixture
def build_env(tmp_settings, pm):
    schedulers: list[TaskScheduler] = []

    def _build(
        *,
        max_concurrent: int = 3,
        grace: float = 0.3,
        auto_retry: bool = False,
        abandon_after: float = 1.0,
        max_orphans: int = 5,
    ):
        tmp_settings.scheduler.max_concurrent_profiles = max_concurrent
        registry = WorkflowRegistry(tmp_settings)
        executor = DrissionExecutor(pm, tmp_settings, registry=registry, lock_timeout=5)
        task_manager = TaskManager(pm.db)
        scheduler = TaskScheduler(
            tmp_settings,
            task_manager,
            executor,
            registry,
            pm,
            auto_retry=auto_retry,
            cancel_grace=grace,
            abandon_after=abandon_after,
            max_orphans=max_orphans,
        )
        scheduler.start()
        schedulers.append(scheduler)
        return SimpleNamespace(
            scheduler=scheduler,
            tm=task_manager,
            registry=registry,
            executor=executor,
            pm=pm,
            settings=tmp_settings,
        )

    yield _build

    for scheduler in schedulers:
        try:
            scheduler.stop(cancel_running=True, timeout=5)
        except Exception:
            pass


@pytest.fixture
def demo_workflow(tmp_settings):
    make_workflow(tmp_settings.workflows_dir, "demo/sleep", workflow_id="demo/sleep", code=SLEEP_CODE, params=WF_PARAMS)


# ---------------------------- 提交校验 ----------------------------
def test_submit_rejects_unknown_workflow(demo_workflow, build_env, pm) -> None:
    make_profile(pm, "account_a", 29701)
    env = build_env()
    with pytest.raises(WorkflowNotFound):
        env.scheduler.submit("account_a", "demo/not_exist", {})
    assert env.tm.list_tasks() == []


def test_submit_rejects_invalid_params(demo_workflow, build_env, pm) -> None:
    make_profile(pm, "account_a", 29701)
    env = build_env()
    with pytest.raises(WorkflowParamError):
        env.scheduler.submit("account_a", "demo/sleep", {"typo": 1})
    assert env.tm.list_tasks() == []


def test_submit_rejects_disabled_profile(demo_workflow, build_env, pm) -> None:
    make_profile(pm, "account_a", 29701, enabled=False)
    env = build_env()
    with pytest.raises(ProfileDisabled):
        env.scheduler.submit("account_a", "demo/sleep", {})


def test_submit_rejects_disabled_workflow(demo_workflow, build_env, pm, tmp_settings) -> None:
    make_profile(pm, "account_a", 29701)
    env = build_env()
    env.registry.set_enabled("demo/sleep", False)
    with pytest.raises(WorkflowDisabled):
        env.scheduler.submit("account_a", "demo/sleep", {})


# ---------------------------- 基本执行 ----------------------------
def test_task_runs_to_success(demo_workflow, build_env, pm) -> None:
    make_profile(pm, "account_a", 29701)
    env = build_env()

    task = env.scheduler.submit("account_a", "demo/sleep", {"seconds": 0})
    final = wait_for(lambda: _terminal(env, task.id), message="任务未结束")

    assert final.status == TaskStatus.SUCCESS
    assert final.attempts == 1
    assert final.result["success"] is True
    assert final.duration_seconds is not None
    assert final.started_at and final.finished_at


def _terminal(env, task_id: str):
    task = env.tm.get_task(task_id)
    return task if task.status.is_terminal else None


def test_task_logs_persisted(demo_workflow, build_env, pm) -> None:
    make_profile(pm, "account_a", 29701)
    env = build_env()
    task = env.scheduler.submit("account_a", "demo/sleep", {"seconds": 0})
    wait_for(lambda: _terminal(env, task.id))
    # 状态先落库、日志紧随其后，等成功日志出现再断言，避免偶发竞态
    wait_for(
        lambda: any("任务执行成功" in entry.message for entry in env.tm.get_logs(task.id)),
        timeout=5,
        message="成功日志未落库",
    )

    logs = env.tm.get_logs(task.id)
    messages = " ".join(entry.message for entry in logs)
    assert "任务创建" in messages
    assert "开始执行" in messages
    assert "任务执行成功" in messages


# ---------------------------- 排队与并发 ----------------------------
def test_same_profile_tasks_are_queued(demo_workflow, build_env, pm) -> None:
    make_profile(pm, "account_a", 29701)
    env = build_env()

    first = env.scheduler.submit("account_a", "demo/sleep", {"seconds": 0.5})
    second = env.scheduler.submit("account_a", "demo/sleep", {"seconds": 0.1})

    wait_for(lambda: env.tm.get_task(second.id).status == TaskStatus.QUEUED, timeout=2)
    assert env.tm.get_task(first.id).status in (TaskStatus.QUEUED, TaskStatus.RUNNING)
    assert env.tm.get_task(second.id).status != TaskStatus.RUNNING

    wait_for(lambda: _terminal(env, first.id) and _terminal(env, second.id))
    assert env.tm.get_task(first.id).status == TaskStatus.SUCCESS
    assert env.tm.get_task(second.id).status == TaskStatus.SUCCESS
    # 先提交先执行
    assert env.tm.get_task(first.id).started_at <= env.tm.get_task(second.id).started_at


def test_different_profiles_run_concurrently(demo_workflow, build_env, pm) -> None:
    make_profile(pm, "account_a", 29701)
    make_profile(pm, "account_b", 29702)
    env = build_env(max_concurrent=3)

    a = env.scheduler.submit("account_a", "demo/sleep", {"seconds": 0.6})
    b = env.scheduler.submit("account_b", "demo/sleep", {"seconds": 0.6})

    def both_running() -> bool:
        return (
            env.tm.get_task(a.id).status == TaskStatus.RUNNING
            and env.tm.get_task(b.id).status == TaskStatus.RUNNING
        )

    wait_for(both_running, timeout=3, message="两个 Profile 未同时进入 RUNNING")
    wait_for(lambda: _terminal(env, a.id) and _terminal(env, b.id))


def test_global_concurrency_limit(demo_workflow, build_env, pm) -> None:
    make_profile(pm, "account_a", 29701)
    make_profile(pm, "account_b", 29702)
    env = build_env(max_concurrent=1)

    a = env.scheduler.submit("account_a", "demo/sleep", {"seconds": 0.4})
    b = env.scheduler.submit("account_b", "demo/sleep", {"seconds": 0.4})

    peak = {"value": 0}
    start = time.monotonic()
    while time.monotonic() - start < 2.0:
        running = sum(
            1
            for task_id in (a.id, b.id)
            if env.tm.get_task(task_id).status == TaskStatus.RUNNING
        )
        peak["value"] = max(peak["value"], running)
        if _terminal(env, a.id) and _terminal(env, b.id):
            break
        time.sleep(0.01)

    assert peak["value"] == 1, "全局并发上限未生效"
    assert _terminal(env, a.id) and _terminal(env, b.id)


def test_pause_requeues_task_waiting_for_slot(demo_workflow, build_env, pm) -> None:
    """暂停发生在「已出队、等并发许可」阶段：任务必须回队，不得照跑。"""
    make_profile(pm, "account_a", 29701)
    make_profile(pm, "account_b", 29702)
    env = build_env(max_concurrent=1)

    # 先让 holder 稳稳占住唯一的并发许可，再投 waiter，保证它卡在 _acquire_slot
    holder = env.scheduler.submit("account_a", "demo/sleep", {"seconds": 0.8})
    wait_for(lambda: env.tm.get_task(holder.id).status == TaskStatus.RUNNING, timeout=3)
    waiter = env.scheduler.submit("account_b", "demo/sleep", {"seconds": 0.1})
    wait_for(lambda: waiter.id in env.scheduler._inflight_ids, timeout=3)

    env.scheduler.pause()
    wait_for(lambda: _terminal(env, holder.id), timeout=5)
    time.sleep(0.5)  # 给 waiter 冲过线的机会；它不该跑
    assert env.tm.get_task(waiter.id).status == TaskStatus.QUEUED, "暂停后已出队任务被误执行"
    assert waiter.id in list(env.scheduler._queues.get("account_b", [])), "任务没有放回队列"

    env.scheduler.resume()
    wait_for(lambda: _terminal(env, waiter.id), timeout=5)
    assert env.tm.get_task(waiter.id).status == TaskStatus.SUCCESS


def test_pause_after_slot_granted_does_not_start(demo_workflow, build_env, pm, monkeypatch) -> None:
    """暂停插在「拿到并发许可」与「正式开跑」之间：启动门闩必须拦住，任务回队不执行。"""
    make_profile(pm, "account_a", 29701)
    env = build_env(max_concurrent=1)

    original = env.scheduler._acquire_slot
    fired = {"done": False}

    def acquire_then_pause() -> str:
        outcome = original()
        if outcome == "ok" and not fired["done"]:
            fired["done"] = True
            env.scheduler.pause()
        return outcome

    monkeypatch.setattr(env.scheduler, "_acquire_slot", acquire_then_pause)

    task = env.scheduler.submit("account_a", "demo/sleep", {"seconds": 0.1})
    wait_for(lambda: fired["done"], timeout=3)
    time.sleep(0.5)  # 给它冲过线的机会；门闩应当拦住
    current = env.tm.get_task(task.id)
    assert current.status == TaskStatus.QUEUED, "拿到许可后的暂停没有拦住任务"
    assert current.started_at is None
    assert task.id in list(env.scheduler._queues.get("account_a", [])), "任务没有放回队列"

    env.scheduler.resume()
    wait_for(lambda: _terminal(env, task.id), timeout=5)
    assert env.tm.get_task(task.id).status == TaskStatus.SUCCESS


def test_stop_after_gate_tracks_running_task(demo_workflow, build_env, pm, monkeypatch) -> None:
    """stop() 插在门闩之后、执行体启动之前：登记必须已就位，停止流程要等住该任务。

    mark_running 与 _running 登记必须原子，否则 stop() 的快照里没有这个任务，
    会直接返回，让任务在调度器已停止后继续执行。
    """
    make_profile(pm, "account_a", 29701)
    env = build_env(max_concurrent=1)

    original_run = env.scheduler._run_task
    probe: dict = {}

    def run_with_stop(task, *args, **kwargs):
        # 门闩刚放锁、执行体还没启动——此刻登记必须已经完成
        probe["registered"] = task.id in env.scheduler._running

        def _stop():
            env.scheduler.stop(timeout=8)
            probe["status_after_stop"] = env.tm.get_task(task.id).status

        stopper = threading.Thread(target=_stop, daemon=True)
        stopper.start()
        probe["stopper"] = stopper
        return original_run(task, *args, **kwargs)

    monkeypatch.setattr(env.scheduler, "_run_task", run_with_stop)

    task = env.scheduler.submit("account_a", "demo/sleep", {"seconds": 2.0})
    wait_for(lambda: _terminal(env, task.id), timeout=10)

    assert probe["registered"] is True, "mark_running 与 _running 登记不是原子的"

    probe["stopper"].join(timeout=10)
    assert not probe["stopper"].is_alive(), "stop() 卡死"
    status = probe["status_after_stop"]
    assert status in (
        TaskStatus.SUCCESS,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
        TaskStatus.TIMEOUT,
    ), f"stop() 返回时任务仍在执行: {status}"


def test_clear_queue_cancels_dequeued_task(demo_workflow, build_env, pm) -> None:
    """清队列必须覆盖已出队、尚未开跑的任务，不能只扫 _queues。"""
    make_profile(pm, "account_a", 29701)
    make_profile(pm, "account_b", 29702)
    env = build_env(max_concurrent=1)

    holder = env.scheduler.submit("account_a", "demo/sleep", {"seconds": 0.8})
    wait_for(lambda: env.tm.get_task(holder.id).status == TaskStatus.RUNNING, timeout=3)
    waiter = env.scheduler.submit("account_b", "demo/sleep", {"seconds": 0.1})
    wait_for(lambda: waiter.id in env.scheduler._inflight_ids, timeout=3)

    cleared = env.scheduler.clear_queue()
    assert waiter.id in cleared["task_ids"], "已出队未开跑的任务没被清掉"

    wait_for(lambda: _terminal(env, holder.id), timeout=5)
    time.sleep(0.4)
    assert env.tm.get_task(waiter.id).status == TaskStatus.CANCELLED
    assert env.tm.get_task(holder.id).status == TaskStatus.SUCCESS  # 运行中的不受影响


# ---------------------------- 取消与超时 ----------------------------
def test_cancel_queued_task(demo_workflow, build_env, pm) -> None:
    make_profile(pm, "account_a", 29701)
    env = build_env()

    first = env.scheduler.submit("account_a", "demo/sleep", {"seconds": 0.5})
    second = env.scheduler.submit("account_a", "demo/sleep", {"seconds": 0.1})
    wait_for(lambda: env.tm.get_task(second.id).status == TaskStatus.QUEUED, timeout=2)

    cancelled = env.scheduler.cancel(second.id)
    assert cancelled.status == TaskStatus.CANCELLED

    wait_for(lambda: _terminal(env, first.id))
    assert env.tm.get_task(first.id).status == TaskStatus.SUCCESS
    assert env.tm.get_task(second.id).status == TaskStatus.CANCELLED


def test_cancel_running_task(demo_workflow, build_env, pm) -> None:
    make_profile(pm, "account_a", 29701)
    env = build_env()

    task = env.scheduler.submit("account_a", "demo/sleep", {"seconds": 5})
    wait_for(lambda: env.tm.get_task(task.id).status == TaskStatus.RUNNING, timeout=3)

    env.scheduler.cancel(task.id)
    final = wait_for(
        lambda: _terminal(env, task.id), timeout=3, message="取消后任务未及时结束"
    )
    assert final.status == TaskStatus.CANCELLED


def test_timeout_marks_timeout(demo_workflow, build_env, pm) -> None:
    make_profile(pm, "account_a", 29701)
    env = build_env(grace=0.2)

    task = env.scheduler.submit("account_a", "demo/sleep", {"seconds": 10}, timeout=1)
    final = wait_for(
        lambda: _terminal(env, task.id), timeout=5, message="超时后任务未结束"
    )
    assert final.status == TaskStatus.TIMEOUT
    assert "超时" in (final.error or "")


def test_python_loop_hang_is_interrupted_without_restart(
    demo_workflow, build_env, pm, monkeypatch
) -> None:
    """忽略取消的纯 Python 循环应被异步异常打断，不需要强杀浏览器。"""
    make_profile(pm, "account_a", 29701)
    env = build_env(grace=0.2)
    calls: list[str] = []
    monkeypatch.setattr(pm, "force_kill", lambda profile_id: calls.append(profile_id))

    task = env.scheduler.submit(
        "account_a", "demo/sleep", {"seconds": 3, "ignore_cancel": True}, timeout=1
    )
    final = wait_for(lambda: _terminal(env, task.id), timeout=15)
    assert final.status == TaskStatus.TIMEOUT
    assert calls == [], "能被异步异常打断时不应强杀浏览器"
    assert env.scheduler.status()["orphaned_threads"] == 0
    assert env.scheduler.status()["degraded"] is False

    # Profile 线程存活，可继续接任务
    follow_up = env.scheduler.submit("account_a", "demo/sleep", {"seconds": 0.1})
    assert wait_for(lambda: _terminal(env, follow_up.id), timeout=15).status == TaskStatus.SUCCESS


# ---------------------------- 重试与恢复 ----------------------------
def test_retry_terminal_task(tmp_settings, build_env, pm) -> None:
    make_workflow(
        tmp_settings.workflows_dir, "demo/flaky", workflow_id="demo/flaky", code=FAIL_ONCE_CODE, params={}
    )
    make_profile(pm, "account_a", 29701)
    env = build_env()

    task = env.scheduler.submit("account_a", "demo/flaky", {})
    first = wait_for(lambda: _terminal(env, task.id))
    assert first.status == TaskStatus.FAILED
    assert first.attempts == 1

    env.scheduler.retry(task.id)
    second = wait_for(lambda: _terminal(env, task.id))
    assert second.status == TaskStatus.SUCCESS
    assert second.attempts == 2


def test_retry_rejects_running_task(demo_workflow, build_env, pm) -> None:
    make_profile(pm, "account_a", 29701)
    env = build_env()
    task = env.scheduler.submit("account_a", "demo/sleep", {"seconds": 0.5})
    with pytest.raises(TaskStateError):
        env.scheduler.retry(task.id)
    wait_for(lambda: _terminal(env, task.id))


def test_recover_interrupted_tasks(demo_workflow, build_env, pm, tmp_settings) -> None:
    make_profile(pm, "account_a", 29701)
    env = build_env()

    running = env.tm.create_task(profile_id="account_a", workflow_id="demo/sleep", params={})
    env.tm.mark_queued(running.id)
    env.tm.mark_running(running.id)

    queued = env.tm.create_task(profile_id="account_a", workflow_id="demo/sleep", params={})
    env.tm.mark_queued(queued.id)

    recovered = env.tm.recover_interrupted()
    assert recovered == 1  # 只有 RUNNING 被标记为失败

    failed = env.tm.get_task(running.id)
    assert failed.status == TaskStatus.FAILED
    assert "服务重启" in (failed.error or "")
    assert failed.error_type == "Interrupted"

    # 没开始执行的任务保留 QUEUED，等待重新入队
    assert env.tm.get_task(queued.id).status == TaskStatus.QUEUED
    assert [item.id for item in env.tm.list_resumable()] == [queued.id]


# ---------------------------- 状态机 ----------------------------
def test_state_machine_rejects_invalid_transition(demo_workflow, build_env, pm) -> None:
    make_profile(pm, "account_a", 29701)
    env = build_env()
    task = env.tm.create_task(profile_id="account_a", workflow_id="demo/sleep", params={})

    with pytest.raises(TaskStateError):
        env.tm.mark_success(task.id)

    env.tm.mark_queued(task.id)
    env.tm.mark_running(task.id)
    with pytest.raises(TaskStateError):
        env.tm.mark_running(task.id)


def test_list_tasks_filters(demo_workflow, build_env, pm) -> None:
    make_profile(pm, "account_a", 29701)
    make_profile(pm, "account_b", 29702)
    env = build_env()

    a = env.scheduler.submit("account_a", "demo/sleep", {"seconds": 0})
    b = env.scheduler.submit("account_b", "demo/sleep", {"seconds": 0})
    wait_for(lambda: _terminal(env, a.id) and _terminal(env, b.id))

    by_profile = env.tm.list_tasks(profile_id="account_a")
    assert {t.id for t in by_profile} == {a.id}
    by_status = env.tm.list_tasks(status=TaskStatus.SUCCESS)
    assert {t.id for t in by_status} == {a.id, b.id}
    by_workflow = env.tm.list_tasks(workflow_id="demo/sleep")
    assert len(by_workflow) == 2


# ---------------------------- 卡死线程的放弃与降级 ----------------------------
def test_hung_workflow_is_interrupted(tmp_settings, build_env, pm) -> None:
    make_workflow(tmp_settings.workflows_dir, "demo/hang", workflow_id="demo/hang", code=HANG_CODE, params={})
    make_workflow(
        tmp_settings.workflows_dir, "demo/sleep", workflow_id="demo/sleep", code=SLEEP_CODE, params=WF_PARAMS
    )
    make_profile(pm, "account_a", 29701)
    env = build_env(grace=0.2, abandon_after=0.5, max_orphans=5)

    task = env.scheduler.submit("account_a", "demo/hang", {}, timeout=1)
    final = wait_for(lambda: _terminal(env, task.id), timeout=20, message="卡死任务未被放弃")
    assert final.status == TaskStatus.TIMEOUT
    assert "终止" in (final.error or "")
    # 异步异常已打断线程，不产生孤立线程
    status = env.scheduler.status()
    assert status["orphaned_threads"] == 0
    assert status["degraded"] is False

    # 关键：该 Profile 的队列没有被永久占住，新任务仍能执行
    follow_up = env.scheduler.submit("account_a", "demo/sleep", {"seconds": 0.1})
    assert wait_for(lambda: _terminal(env, follow_up.id), timeout=20).status == TaskStatus.SUCCESS


def test_scheduler_degrades_after_orphan_limit(tmp_settings, build_env, pm) -> None:
    make_workflow(
        tmp_settings.workflows_dir, "demo/blocked", workflow_id="demo/blocked", code=BLOCKED_CODE, params={}
    )
    make_profile(pm, "account_a", 29701)
    env = build_env(grace=0.2, abandon_after=0.3, max_orphans=1)

    task = env.scheduler.submit("account_a", "demo/blocked", {}, timeout=1)
    wait_for(lambda: _terminal(env, task.id), timeout=20)
    assert env.scheduler.status()["degraded"] is True

    with pytest.raises(SchedulerDegraded):
        env.scheduler.submit("account_a", "demo/blocked", {})

def test_stop_preserves_queued_and_resumes(tmp_settings, build_env, pm) -> None:
    """停止时排队任务保持 QUEUED，重启后自动继续，不影响其他 Profile。"""
    make_workflow(
        tmp_settings.workflows_dir, "demo/sleep", workflow_id="demo/sleep", code=SLEEP_CODE, params=WF_PARAMS
    )
    make_profile(pm, "account_a", 29701)
    env = build_env(grace=0.3)

    first = env.scheduler.submit("account_a", "demo/sleep", {"seconds": 3})
    second = env.scheduler.submit("account_a", "demo/sleep", {"seconds": 0.1})
    wait_for(lambda: env.tm.get_task(first.id).status == TaskStatus.RUNNING, timeout=5)
    wait_for(lambda: env.tm.get_task(second.id).status == TaskStatus.QUEUED, timeout=3)

    env.scheduler.stop(cancel_running=True, timeout=5)
    assert env.tm.get_task(second.id).status == TaskStatus.QUEUED

    resumed = TaskScheduler(tmp_settings, env.tm, env.executor, env.registry, pm)
    try:
        resumed.start()
        final = wait_for(lambda: _terminal(env, second.id), timeout=15, message="排队任务未在重启后继续")
        assert final.status == TaskStatus.SUCCESS
    finally:
        resumed.stop(cancel_running=True, timeout=5)


# ---------------------------- 超时：心跳 / 不限制 / manifest 默认 ----------------------------
HEARTBEAT_CODE = """
import time

def execute(tab, params, context):
    for _ in range(int(params["iterations"])):
        time.sleep(float(params["interval"]))
        context.heartbeat()
    return {"success": True}
"""


def test_heartbeat_extends_timeout(tmp_settings, build_env, pm) -> None:
    """每次心跳把死线往后推，总时长超过单次超时窗口也应当成功。"""
    make_workflow(
        tmp_settings.workflows_dir,
        "demo/heartbeat",
        workflow_id="demo/heartbeat",
        code=HEARTBEAT_CODE,
        params={
            "iterations": {"type": "integer", "required": True},
            "interval": {"type": "number", "required": True},
        },
    )
    make_profile(pm, "account_a", 29701)
    env = build_env(grace=0.2)

    # 单次窗口 1s，总耗时约 2.4s；每 0.4s 心跳一次
    task = env.scheduler.submit(
        "account_a", "demo/heartbeat", {"iterations": 6, "interval": 0.4}, timeout=1
    )
    final = wait_for(lambda: _terminal(env, task.id), timeout=15, message="心跳任务未结束")
    assert final.status == TaskStatus.SUCCESS
    assert final.duration_seconds and final.duration_seconds > 1.0


def test_zero_timeout_disables_limit(tmp_settings, build_env, pm) -> None:
    """timeout=0 表示不限制，长任务不会被超时终止。"""
    make_workflow(
        tmp_settings.workflows_dir, "demo/sleep", workflow_id="demo/sleep", code=SLEEP_CODE, params=WF_PARAMS
    )
    make_profile(pm, "account_a", 29701)
    env = build_env(grace=0.2)

    task = env.scheduler.submit("account_a", "demo/sleep", {"seconds": 2.2}, timeout=0)
    assert task.timeout_seconds == 0
    final = wait_for(lambda: _terminal(env, task.id), timeout=15)
    assert final.status == TaskStatus.SUCCESS
    assert final.duration_seconds and final.duration_seconds >= 2.0


def test_workflow_manifest_timeout_used(tmp_settings, build_env, pm) -> None:
    """未显式传 timeout 时用 manifest 的默认值；显式值优先。"""
    make_workflow(
        tmp_settings.workflows_dir,
        "demo/slow",
        workflow_id="demo/slow",
        code=SLEEP_CODE,
        params=WF_PARAMS,
        manifest_extra={"timeout": 120},
    )
    make_profile(pm, "account_a", 29701)
    env = build_env()

    from_manifest = env.scheduler.submit("account_a", "demo/slow", {"seconds": 0})
    assert from_manifest.timeout_seconds == 120

    explicit = env.scheduler.submit("account_a", "demo/slow", {"seconds": 0}, timeout=5)
    assert explicit.timeout_seconds == 5

    wait_for(lambda: _terminal(env, from_manifest.id) and _terminal(env, explicit.id), timeout=10)


# ---------------------------- P1：最大运行时间 / 终止后探活 ----------------------------
def test_max_runtime_caps_heartbeat(tmp_settings, build_env, pm) -> None:
    """心跳可以延长空闲超时，但不能突破 max_runtime 绝对上限。"""
    make_workflow(
        tmp_settings.workflows_dir,
        "demo/heartbeat",
        workflow_id="demo/heartbeat",
        code=HEARTBEAT_CODE,
        params={
            "iterations": {"type": "integer", "required": True},
            "interval": {"type": "number", "required": True},
        },
    )
    make_profile(pm, "account_a", 29701)
    env = build_env(grace=0.2)

    # 空闲超时给 60s，但绝对上限 2s；每 0.3s 心跳一次
    task = env.scheduler.submit(
        "account_a",
        "demo/heartbeat",
        {"iterations": 20, "interval": 0.3},
        timeout=60,
        max_runtime=2,
    )
    assert task.max_runtime_seconds == 2

    final = wait_for(lambda: _terminal(env, task.id), timeout=15, message="最大运行时间未生效")
    assert final.status == TaskStatus.TIMEOUT
    assert "最大运行时间" in (final.error or "")
    assert final.duration_seconds is not None and final.duration_seconds < 8


def test_manifest_max_runtime_applies(tmp_settings, build_env, pm) -> None:
    make_workflow(
        tmp_settings.workflows_dir,
        "demo/slow",
        workflow_id="demo/slow",
        code=SLEEP_CODE,
        params=WF_PARAMS,
        manifest_extra={"max_runtime": 42},
    )
    make_profile(pm, "account_a", 29701)
    env = build_env()

    from_manifest = env.scheduler.submit("account_a", "demo/slow", {"seconds": 0})
    assert from_manifest.max_runtime_seconds == 42

    explicit = env.scheduler.submit("account_a", "demo/slow", {"seconds": 0}, max_runtime=5)
    assert explicit.max_runtime_seconds == 5

    wait_for(lambda: _terminal(env, from_manifest.id) and _terminal(env, explicit.id), timeout=10)


def test_timeout_error_path_marks_timeout_not_failure(build_env, pm, monkeypatch) -> None:
    """非协作式超时：执行体以异常退出时也必须判 TIMEOUT，不能被记成 FAILED 触发重跑。"""
    from app.utils.errors import WorkflowExecutionError

    env = build_env(grace=5.0, abandon_after=5.0)
    make_profile(pm, "account_a", 29701)
    make_workflow(
        env.settings.workflows_dir,
        "demo/any",
        workflow_id="demo/any",
        code="def execute(tab, params, context):\n    return {'success': True}\n",
    )
    env.registry.scan_workflows()

    def fake_execute(profile_id, workflow_id, params, context=None):
        # 模拟：Timer 已判定超时，随后浏览器被强杀、执行体抛异常返回
        env.scheduler._running[context.task_id].timed_out = True
        raise WorkflowExecutionError("浏览器连接已断开", error_type="TargetClosed")

    monkeypatch.setattr(env.executor, "execute", fake_execute)
    task = env.scheduler.submit("account_a", "demo/any", {}, timeout=30)
    final = wait_for(lambda: _terminal(env, task.id), timeout=10)
    assert final.status == TaskStatus.TIMEOUT


def test_cancel_finished_task_raises_state_error(build_env, pm) -> None:
    """取消已结束的任务必须报状态错误（API 409），不能静默返回 200。"""
    env = build_env()
    make_profile(pm, "account_a", 29702)
    make_workflow(
        env.settings.workflows_dir,
        "demo/instant",
        workflow_id="demo/instant",
        code="def execute(tab, params, context):\n    return {'success': True}\n",
    )
    env.registry.scan_workflows()
    task = env.scheduler.submit("account_a", "demo/instant", {}, timeout=10)
    wait_for(lambda: _terminal(env, task.id), timeout=10)

    with pytest.raises(TaskStateError):
        env.scheduler.cancel(task.id)


def test_force_restart_browser_when_probe_fails(
    tmp_settings, build_env, pm, monkeypatch
) -> None:
    """异步终止后探活失败时，应重启该 Profile 的浏览器。"""
    make_workflow(tmp_settings.workflows_dir, "demo/hang", workflow_id="demo/hang", code=HANG_CODE, params={})
    make_profile(pm, "account_a", 29701)
    env = build_env(grace=0.2, abandon_after=0.5)

    calls: list[str] = []
    monkeypatch.setattr(pm, "probe_session", lambda profile_id, timeout=3.0: False)
    monkeypatch.setattr(pm, "force_kill", lambda profile_id: calls.append(profile_id))

    task = env.scheduler.submit("account_a", "demo/hang", {}, timeout=3)
    final = wait_for(lambda: _terminal(env, task.id), timeout=20)
    assert final.status == TaskStatus.TIMEOUT
    # 强杀是超时后的异步动作，慢机器上要等它落定再断言
    wait_for(lambda: calls, timeout=10, message="等待异步强杀未发生")
    assert calls == ["account_a"]
