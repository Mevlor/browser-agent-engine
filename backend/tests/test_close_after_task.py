"""任务结束关闭浏览器：开关生效、默认不关、人工启动不被关。"""

from __future__ import annotations

import time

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
    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    application = create_app(tmp_settings, engine=engine, enable_mcp=False)
    with TestClient(application) as test_client:
        yield test_client


def _status(client: TestClient, profile_id: str) -> str:
    return client.get(f"/api/profiles/{profile_id}/status").json()["profile"]["status"]


def _submit(client: TestClient, profile_id: str) -> None:
    created = client.post(
        "/api/tasks", json={"workflow": "demo/echo", "profile": profile_id, "params": {"msg": "x"}}
    ).json()
    wait_task(client, created["task_id"])


def test_task_end_closes_browser_when_enabled(client) -> None:
    assert client.post("/api/profiles", json={"id": "p_close", "port": 29661}).status_code == 201
    assert client.put("/api/system/settings", json={"close_after_task": True}).status_code == 200

    _submit(client, "p_close")

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and _status(client, "p_close") != "STOPPED":
        time.sleep(0.05)
    assert _status(client, "p_close") == "STOPPED"


def test_disabled_by_default_keeps_browser(client) -> None:
    assert client.post("/api/profiles", json={"id": "p_keep", "port": 29662}).status_code == 201
    _submit(client, "p_keep")
    assert _status(client, "p_keep") == "RUNNING"


def test_manual_started_browser_is_not_closed(client) -> None:
    assert client.post("/api/profiles", json={"id": "p_manual", "port": 29663}).status_code == 201
    assert client.put("/api/system/settings", json={"close_after_task": True}).status_code == 200
    assert client.post("/api/profiles/p_manual/start").status_code == 200

    _submit(client, "p_manual")
    time.sleep(0.3)
    assert _status(client, "p_manual") == "RUNNING"
