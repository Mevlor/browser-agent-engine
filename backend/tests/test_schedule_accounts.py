"""一个浏览器多个账号（同一 Profile 多目标，用账号字段区分）的回归测试。"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app.core.engine import BrowserAgentEngine
from app.main import create_app
from helpers import make_profile
from test_api import ECHO_CODE
from test_workflows import make_workflow


@pytest.fixture
def ctx(tmp_settings, fake_factory):
    make_workflow(
        tmp_settings.workflows_dir,
        "demo/shop",
        workflow_id="demo/shop",
        code=ECHO_CODE,
        params={"shop": {"type": "string", "required": True}, "msg": {"type": "string"}},
    )
    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    application = create_app(tmp_settings, engine=engine, enable_mcp=False)
    with TestClient(application) as client:
        yield client, engine


def _payload(targets):
    return {
        "workflow_id": "demo/shop",
        "account_param": "shop",
        "targets": targets,
        "params": {"msg": "hi"},
        "mode": "daily",
        "cron": "0 9 * * *",
    }


def test_same_profile_multiple_accounts_run_in_one_batch(ctx) -> None:
    client, engine = ctx
    make_profile(engine.pm, "pdd_main", 29721)

    targets = [
        {"profile_id": "pdd_main", "params": {"shop": "店铺A"}},
        {"profile_id": "pdd_main", "params": {"shop": "店铺B"}},
        {"profile_id": "pdd_main", "params": {"shop": "店铺C"}},
    ]
    created = client.post("/api/schedules", json=_payload(targets))
    assert created.status_code == 201, created.text
    schedule = created.json()["schedule"]
    assert schedule["account_param"] == "shop"
    assert len(schedule["targets"]) == 3

    # 立即运行 → 3 个任务同一批次，target_label 带账号值，同一 Profile 串行跑完
    run = client.post(f"/api/schedules/{schedule['id']}/run")
    assert run.status_code == 200, run.text
    deadline = time.monotonic() + 15
    tasks: list[dict] = []
    while time.monotonic() < deadline:
        tasks = client.get("/api/tasks", params={"schedule_id": schedule["id"], "limit": 10}).json()["items"]
        if len(tasks) == 3 and all(t["status"] in ("SUCCESS", "FAILED") for t in tasks):
            break
        time.sleep(0.05)
    assert len(tasks) == 3
    assert all(t["status"] == "SUCCESS" for t in tasks)
    assert {t["target_label"] for t in tasks} == {"店铺A", "店铺B", "店铺C"}
    assert len({t["batch_id"] for t in tasks}) == 1


def test_account_validation_errors(ctx) -> None:
    client, engine = ctx
    make_profile(engine.pm, "pdd_main", 29722)

    dup = client.post(
        "/api/schedules",
        json=_payload(
            [
                {"profile_id": "pdd_main", "params": {"shop": "店铺A"}},
                {"profile_id": "pdd_main", "params": {"shop": "店铺A"}},
            ]
        ),
    )
    assert dup.status_code == 400

    missing = client.post(
        "/api/schedules",
        json=_payload([{"profile_id": "pdd_main", "params": {"msg": "x"}}]),
    )
    assert missing.status_code == 400 and "shop" in missing.text

    bad_field = _payload([{"profile_id": "pdd_main", "params": {"shop": "A"}}])
    bad_field["account_param"] = "not_a_param"
    assert client.post("/api/schedules", json=bad_field).status_code == 400

    # 不指定账号字段时，同一浏览器参数完全相同的两行仍视为重复
    plain = _payload([{"profile_id": "pdd_main"}, {"profile_id": "pdd_main"}])
    plain["account_param"] = ""
    assert client.post("/api/schedules", json=plain).status_code == 400
