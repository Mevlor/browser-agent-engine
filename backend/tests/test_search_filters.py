"""列表搜索框的服务端过滤：任务 / Workflow / Profile 三处关键字。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.engine import BrowserAgentEngine
from app.main import create_app
from test_api import ECHO_CODE, wait_task
from test_workflows import make_workflow


@pytest.fixture
def client(tmp_settings, fake_factory):
    make_workflow(
        tmp_settings.workflows_dir,
        "demo/echo",
        workflow_id="demo/echo",
        code=ECHO_CODE,
        params={"msg": {"type": "string", "required": True}},
    )
    make_workflow(
        tmp_settings.workflows_dir,
        "demo/quiet",
        workflow_id="demo/quiet",
        code=ECHO_CODE,
        params={"msg": {"type": "string", "required": True}},
    )
    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    application = create_app(tmp_settings, engine=engine, enable_mcp=False)
    with TestClient(application) as test_client:
        yield test_client


def test_workflow_keyword_filter(client) -> None:
    assert client.get("/api/workflows", params={"q": "quiet"}).json()["total"] == 1
    assert client.get("/api/workflows", params={"q": "不存在的"}).json()["total"] == 0
    # 不带 q 时不过滤
    assert client.get("/api/workflows").json()["total"] == 2


def test_profile_keyword_filter(client) -> None:
    client.post("/api/profiles", json={"id": "acc_shop_a", "port": 29671})
    client.post("/api/profiles", json={"id": "acc_shop_b", "port": 29672})
    assert client.get("/api/profiles", params={"q": "shop_a"}).json()["total"] == 1
    assert client.get("/api/profiles", params={"q": "nope"}).json()["total"] == 0


def test_task_keyword_filter(client) -> None:
    client.post("/api/profiles", json={"id": "p_q", "port": 29673})
    created = client.post(
        "/api/tasks", json={"workflow": "demo/echo", "profile": "p_q", "params": {"msg": "x"}}
    ).json()
    wait_task(client, created["task_id"])

    hit = client.get("/api/tasks", params={"q": created["task_id"]}).json()
    assert hit["total"] == 1
    assert hit["items"][0]["id"] == created["task_id"]
    assert client.get("/api/tasks", params={"q": "查无此项"}).json()["total"] == 0
