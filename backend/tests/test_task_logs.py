"""任务日志不再被 500 条截断：页面看全部，接口传 limit 才截断。"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app.core.engine import BrowserAgentEngine
from app.database.models import TaskLogRecord
from app.main import create_app
from helpers import make_profile
from test_api import ECHO_CODE
from test_workflows import make_workflow


@pytest.fixture
def ctx(tmp_settings, fake_factory):
    make_workflow(
        tmp_settings.workflows_dir,
        "demo/echo",
        workflow_id="demo/echo",
        code=ECHO_CODE,
        params={"msg": {"type": "string", "required": True}},
    )
    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    application = create_app(tmp_settings, engine=engine, enable_mcp=False)
    with TestClient(application) as client:
        yield client, engine


def test_logs_returns_all_beyond_500(ctx) -> None:
    client, engine = ctx
    make_profile(engine.pm, "acc_logs", 29711)
    task = engine.submit_task("acc_logs", "demo/echo", {"msg": "x"})
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if client.get(f"/api/tasks/{task.id}").json()["task"]["status"] in ("SUCCESS", "FAILED"):
            break
        time.sleep(0.02)

    with engine.tm.db.session() as session:
        for index in range(600):
            session.add(
                TaskLogRecord(
                    task_id=task.id, level="INFO", message=f"第 {index + 1} 条日志"
                )
            )
        session.commit()

    all_logs = client.get(f"/api/tasks/{task.id}/logs").json()
    assert all_logs["total"] > 600  # 含任务自身日志，且不再卡在 500
    assert all_logs["total"] == len(all_logs["items"])
    assert all_logs["items"][-1]["message"] == "第 600 条日志"

    capped = client.get(f"/api/tasks/{task.id}/logs", params={"limit": 500}).json()
    assert capped["total"] == all_logs["total"]  # total 是总数，不是本次返回数
    assert len(capped["items"]) == 500

    # 看最新 N 条
    tail = client.get(f"/api/tasks/{task.id}/logs", params={"limit": 5, "tail": True}).json()
    assert [item["message"] for item in tail["items"]] == [
        f"第 {index} 条日志" for index in range(596, 601)
    ]

    # 按 offset 翻页：最后 10 条与 tail=10 一致
    total = all_logs["total"]
    page = client.get(
        f"/api/tasks/{task.id}/logs", params={"limit": 10, "offset": total - 10}
    ).json()
    tail10 = client.get(f"/api/tasks/{task.id}/logs", params={"limit": 10, "tail": True}).json()
    assert [item["id"] for item in page["items"]] == [item["id"] for item in tail10["items"]]

    # 级别过滤：库里生效，total 也是过滤后的数量
    info = client.get(f"/api/tasks/{task.id}/logs", params={"level": "INFO"}).json()
    assert info["total"] == len(info["items"])
    assert all(item["level"] == "INFO" for item in info["items"])
    assert info["total"] >= 600
