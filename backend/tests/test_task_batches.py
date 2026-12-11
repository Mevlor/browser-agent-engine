"""任务中心「按批次分组」的回归测试。

场景：一次计划触发并行多个账号 → 任务中心应折成一行（批次），展开才看每个账号；
手动提交没有批次，单独归入 ungrouped。
"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app.core.engine import BrowserAgentEngine
from app.main import create_app
from app.managers.schedule_manager import ScheduleManager
from helpers import make_profile
from test_api import ECHO_CODE, FAIL_CODE
from test_workflows import make_workflow


@pytest.fixture
def manager(pm):
    return ScheduleManager(pm.db)


@pytest.fixture
def ctx(tmp_settings, fake_factory):
    make_workflow(
        tmp_settings.workflows_dir,
        "demo/echo",
        workflow_id="demo/echo",
        code=ECHO_CODE,
        params={"msg": {"type": "string", "required": True}},
    )
    make_workflow(
        tmp_settings.workflows_dir,
        "demo/fail",
        workflow_id="demo/fail",
        code=FAIL_CODE,
        params={},
    )
    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    application = create_app(tmp_settings, engine=engine, enable_mcp=False)
    with TestClient(application) as client:
        yield client, engine


def _wait(client: TestClient, task_id: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        task = client.get(f"/api/tasks/{task_id}").json()["task"]
        if task["status"] in ("SUCCESS", "FAILED", "CANCELLED", "TIMEOUT"):
            return task
        time.sleep(0.02)
    raise AssertionError(f"任务未结束: {task_id}")


def test_batches_group_scheduled_tasks_and_keep_manual_separate(ctx) -> None:
    client, engine = ctx
    make_profile(engine.pm, "acc_a", 29611)
    make_profile(engine.pm, "acc_b", 29612)
    engine.registry.scan_workflows()

    batch = "demo/echo@20261210093000"
    first = engine.submit_task(
        "acc_a", "demo/echo", {"msg": "a"}, batch_id=batch, schedule_id="sch_1", schedule_name="每日回声"
    )
    second = engine.submit_task(
        "acc_b", "demo/echo", {"msg": "b"}, batch_id=batch, schedule_id="sch_1", schedule_name="每日回声"
    )
    manual = engine.submit_task("acc_a", "demo/echo", {"msg": "手动"})
    for task in (first, second, manual):
        _wait(client, task.id)

    body = client.get("/api/tasks/batches").json()
    assert body["success"] is True
    assert body["total"] == 1
    item = body["items"][0]
    assert item["batch_id"] == batch
    assert item["total"] == 2
    assert item["counts"] == {"SUCCESS": 2}
    assert item["schedule_id"] == "sch_1"
    assert item["schedule_name"] == "每日回声"
    assert {task["profile_id"] for task in item["tasks"]} == {"acc_a", "acc_b"}

    # 手动任务不进批次
    assert [task["id"] for task in body["ungrouped"]] == [manual.id]
    assert manual.id not in {task["id"] for task in item["tasks"]}


def test_batches_filter_by_schedule_and_status(ctx) -> None:
    client, engine = ctx
    make_profile(engine.pm, "acc_a", 29613)
    engine.registry.scan_workflows()

    task = engine.submit_task(
        "acc_a", "demo/echo", {"msg": "x"}, batch_id="demo/echo@batch_a", schedule_id="sch_a", schedule_name="A"
    )
    _wait(client, task.id)

    by_schedule = client.get("/api/tasks/batches", params={"schedule_id": "sch_a"}).json()
    assert by_schedule["total"] == 1

    by_other = client.get("/api/tasks/batches", params={"schedule_id": "sch_none"}).json()
    assert by_other["total"] == 0


def test_runner_shares_batch_within_one_tick(manager, pm) -> None:
    """同一轮触发的同一 Workflow 共享批次号；不同 Workflow 分开。"""
    from app.scheduler.schedule_runner import ScheduleRunner

    calls: list[dict] = []

    def submit(profile_id, workflow_id, params, **kwargs):
        calls.append({"profile": profile_id, "workflow": workflow_id, **kwargs})
        return type("Task", (), {"id": f"task_{len(calls)}"})()

    runner = ScheduleRunner(manager, submit)
    schedules = [
        manager.create({"workflow_id": "demo/a", "targets": [{"profile_id": "p1"}], "cron": "*/5 * * * *"}),
        manager.create({"workflow_id": "demo/a", "targets": [{"profile_id": "p2"}], "cron": "*/5 * * * *"}),
        manager.create({"workflow_id": "demo/b", "targets": [{"profile_id": "p3"}], "cron": "*/5 * * * *"}),
    ]
    from datetime import datetime, timezone

    past = datetime.now(timezone.utc).replace(tzinfo=None)
    from app.database.models import ScheduleRecord

    with pm.db.session() as session:
        for schedule in schedules:
            record = session.get(ScheduleRecord, schedule["id"])
            record.next_run_at = past
        session.commit()

    assert runner.tick() == 3
    a_batches = {call["batch_id"] for call in calls if call["workflow"] == "demo/a"}
    b_batches = {call["batch_id"] for call in calls if call["workflow"] == "demo/b"}
    assert len(a_batches) == 1, "同一 Workflow 的并发任务应共用一个批次"
    assert a_batches != b_batches
    assert all(call["schedule_id"] in {s["id"] for s in schedules} for call in calls)


def test_schedule_fanout_creates_one_batch(ctx) -> None:
    """一条计划带两个账号：立即运行后产生 2 个任务、1 个批次，参数各自覆盖。"""
    client, engine = ctx
    make_profile(engine.pm, "acc_a", 29621)
    make_profile(engine.pm, "acc_b", 29622)
    engine.registry.scan_workflows()

    created = client.post(
        "/api/schedules",
        json={
            "name": "并发回声",
            "workflow_id": "demo/echo",
            "targets": [
                {"profile_id": "acc_a"},
                {"profile_id": "acc_b", "params": {"msg": "b"}},
            ],
            "params": {"msg": "a"},
            "cron": "0 9 * * *",
        },
    )
    assert created.status_code == 201, created.text
    schedule = created.json()["schedule"]
    assert schedule["profile_ids"] == ["acc_a", "acc_b"]

    assert client.post(f"/api/schedules/{schedule['id']}/run").status_code == 200

    body = client.get("/api/tasks/batches", params={"schedule_id": schedule["id"]}).json()
    assert body["total"] == 1
    batch = body["items"][0]
    assert batch["total"] == 2
    assert {task["profile_id"] for task in batch["tasks"]} == {"acc_a", "acc_b"}

    by_profile = {task["profile_id"]: task for task in batch["tasks"]}
    assert by_profile["acc_a"]["params"]["msg"] == "a"
    assert by_profile["acc_b"]["params"]["msg"] == "b"
    for task_id in by_profile:
        _wait(client, by_profile[task_id]["id"])


def test_retry_batch_requeues_failed_tasks(ctx) -> None:
    """一键重试：批次里失败的任务全部重新入队并真的再跑一遍。"""
    client, engine = ctx
    make_profile(engine.pm, "acc_a", 29631)
    engine.registry.scan_workflows()

    batch = "demo/fail@batch_retry"
    ids = [
        engine.submit_task("acc_a", "demo/fail", {}, batch_id=batch).id
        for _ in range(2)
    ]
    for task_id in ids:
        assert _wait(client, task_id)["status"] == "FAILED"

    # 前端用 encodeURIComponent 编码批次号（含 / 会变成 %2F），这里按同样形式请求
    from urllib.parse import quote

    response = client.post(f"/api/tasks/batches/{quote(batch, safe='')}/retry")
    assert response.status_code == 200, response.text
    assert sorted(response.json()["retried"]) == sorted(ids)

    # 重试后确实又跑了一遍（workflow 本身报错，所以仍是 FAILED）
    for task_id in ids:
        assert _wait(client, task_id)["status"] == "FAILED"


def test_retry_batch_without_retryable_tasks_returns_400(ctx) -> None:
    client, engine = ctx
    make_profile(engine.pm, "acc_a", 29632)
    engine.registry.scan_workflows()
    assert client.post("/api/tasks/batches/demo/echo@none/retry").status_code == 400


def test_batches_support_pagination(ctx) -> None:
    """批次列表分页：total 是去重后的批次总数，limit/offset 生效。"""
    client, engine = ctx
    make_profile(engine.pm, "acc_a", 29641)
    engine.registry.scan_workflows()

    ids = []
    for index in range(3):
        batch = f"demo/echo@batch_page_{index}"
        ids.append(engine.submit_task("acc_a", "demo/echo", {"msg": "x"}, batch_id=batch).id)
    for task_id in ids:
        _wait(client, task_id)

    first = client.get("/api/tasks/batches", params={"limit": 2, "offset": 0}).json()
    assert first["total"] == 3
    assert len(first["items"]) == 2

    second = client.get("/api/tasks/batches", params={"limit": 2, "offset": 2}).json()
    assert second["total"] == 3
    assert len(second["items"]) == 1
