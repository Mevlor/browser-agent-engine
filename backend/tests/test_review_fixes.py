"""审查修复的回归测试：写门禁、422 信封、404/409 语义、计划补跑、状态继承等。"""

from __future__ import annotations

import time
from datetime import datetime, timezone

import pytest

from app.managers.schedule_manager import ScheduleManager
from app.scheduler.schedule_runner import ScheduleRunner
from app.utils.errors import SchedulerPaused, WorkflowWriteDisabled
from test_workflows import make_workflow


@pytest.fixture
def client(tmp_settings, fake_factory):
    from fastapi.testclient import TestClient

    from app.core.engine import BrowserAgentEngine
    from app.main import create_app

    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    application = create_app(tmp_settings, engine=engine, enable_mcp=False)
    with TestClient(application) as test_client:
        yield test_client


# ---------------------------- 写门禁 ----------------------------
def test_import_workflow_blocked_by_write_gate(tmp_settings, fake_factory) -> None:
    """AI（MCP）通道导入 ZIP 必须受 write_enabled 约束，否则等于任意代码执行入口。"""
    from app.core.engine import BrowserAgentEngine

    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    engine.settings.workflow.write_enabled = False
    try:
        with pytest.raises(WorkflowWriteDisabled):
            engine.import_workflow(b"not-a-zip")  # 门禁在解析前就该拦截
    finally:
        engine.db.dispose()


# ---------------------------- 统一错误信封 ----------------------------
def test_request_validation_error_uses_envelope(client) -> None:
    """FastAPI 自身 422 也要走 {"success": false, "error": {...}} 信封。"""
    response = client.post("/api/tasks", json={"profile": "account_a"})  # 缺 workflow
    assert response.status_code == 422
    body = response.json()
    assert body["success"] is False
    assert body["error"]["message"].startswith("请求数据校验失败")
    assert body["error"]["fields"]


# ---------------------------- 404 / 409 语义 ----------------------------
def test_delete_missing_resources_return_404(client) -> None:
    assert client.delete("/api/schedules/sch_nope").status_code == 404
    assert client.delete("/api/credentials/no_such_alias").status_code == 404


def test_cancel_finished_task_returns_409(client, tmp_settings) -> None:
    make_workflow(
        tmp_settings.workflows_dir,
        "demo/fast",
        workflow_id="demo/fast",
        code="def execute(tab, params, context):\n    return {'success': True}\n",
    )
    assert client.post("/api/workflows/rescan").status_code == 200
    assert client.post("/api/profiles", json={"id": "p_cancel", "port": 29850}).status_code == 201

    created = client.post(
        "/api/tasks", json={"workflow": "demo/fast", "profile": "p_cancel", "params": {}}
    ).json()
    task_id = created["task_id"]


    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        status = client.get(f"/api/tasks/{task_id}").json()["task"]["status"]
        if status in ("SUCCESS", "FAILED", "TIMEOUT", "CANCELLED"):
            break
        time.sleep(0.1)

    assert client.post(f"/api/tasks/{task_id}/cancel").status_code == 409


def test_result_success_no_longer_masks_task_failure(client, tmp_settings) -> None:
    """接口层 success 恒为 true（调用成功），任务成败在 task_success。"""
    make_workflow(
        tmp_settings.workflows_dir,
        "demo/fail",
        workflow_id="demo/fail",
        code="def execute(tab, params, context):\n    raise RuntimeError('boom')\n",
    )
    assert client.post("/api/workflows/rescan").status_code == 200
    assert client.post("/api/profiles", json={"id": "p_res", "port": 29851}).status_code == 201
    created = client.post(
        "/api/tasks", json={"workflow": "demo/fail", "profile": "p_res", "params": {}}
    ).json()


    task_id = created["task_id"]
    deadline = time.monotonic() + 20
    status = ""
    while time.monotonic() < deadline:
        status = client.get(f"/api/tasks/{task_id}").json()["task"]["status"]
        if status in ("SUCCESS", "FAILED", "TIMEOUT", "CANCELLED"):
            break
        time.sleep(0.1)

    body = client.get(f"/api/tasks/{task_id}/result").json()
    assert body["success"] is True
    assert body["task_success"] is False


# ---------------------------- 计划任务 ----------------------------
def test_schedule_runner_defers_when_scheduler_paused(pm) -> None:
    """调度器暂停时到点的计划不能被当成失败跳过：next_run 必须保持不动。"""
    manager = ScheduleManager(pm.db)
    schedule = manager.create(
        {"workflow_id": "demo/a", "targets": [{"profile_id": "p1"}], "schedule_type": "interval", "interval_minutes": 60}
    )
    # 把 next_run 拨到过去，模拟到点
    from app.database.models import ScheduleRecord

    past = datetime.now(timezone.utc).replace(tzinfo=None)
    with pm.db.session() as session:
        record = session.get(ScheduleRecord, schedule["id"])
        record.next_run_at = past
        session.commit()

    def submit(profile_id, workflow_id, params, **kwargs):
        raise SchedulerPaused()

    runner = ScheduleRunner(manager, submit)
    assert runner.tick() == 0
    detail = manager.get(schedule["id"])
    # 未推进、也未记成失败
    assert datetime.fromisoformat(detail["next_run_at"].rstrip("Z")) == past.replace(microsecond=0)
    assert detail["last_error"] is None


def test_schedule_update_legacy_fields_on_cron_mode(pm) -> None:
    """cron 模式的计划改「间隔」字段不能报 ScheduleInvalid。"""
    manager = ScheduleManager(pm.db)
    schedule = manager.create(
        {"workflow_id": "demo/a", "targets": [{"profile_id": "p1"}], "mode": "weekly", "cron": "30 9 * * 1,3"}
    )
    updated = manager.update(schedule["id"], {"interval_minutes": 15})
    assert updated["cron"] == "*/15 * * * *"
    assert updated["mode"] == "minutely"


def test_schedule_missing_delete_raises_not_found(pm) -> None:
    manager = ScheduleManager(pm.db)
    assert manager.delete("sch_missing") is False  # 管理器层返回 False，路由层转 404


# ---------------------------- Workflow 版本继承 ----------------------------
def test_version_bump_keeps_disabled_state(tmp_settings) -> None:
    """停用的 Workflow 升版本后不能自动复活（否则计划任务会重新开始跑）。"""
    from app.managers.workflow_registry import WorkflowRegistry

    make_workflow(tmp_settings.workflows_dir, "demo/v", workflow_id="demo/v", version="1.0.0")
    registry = WorkflowRegistry(tmp_settings)
    registry.scan_workflows()
    registry.set_enabled("demo/v", False, version="1.0.0")

    make_workflow(tmp_settings.workflows_dir, "demo/v2", workflow_id="demo/v", version="1.1.0")
    registry.scan_workflows()
    assert registry.get_workflow("demo/v", "1.1.0").enabled is False


# ---------------------------- 凭据暂存上限 ----------------------------
def test_credential_staging_is_bounded(tmp_settings) -> None:
    from app.managers.credential_store import CredentialStore
    from app.utils.errors import CredentialError

    store = CredentialStore(tmp_settings.config_path.parent / "creds.json")
    rows = [{"alias": "a", "fields": {"user": "u", "pass": "p"}}]
    ids = [store.stage(rows)["import_id"] for _ in range(CredentialStore.MAX_STAGED + 1)]
    # 最旧的一份已被挤掉
    with pytest.raises(CredentialError):
        store.apply_staged(ids[0], overwrite=True)
