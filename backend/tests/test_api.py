from __future__ import annotations

import io
import json
import os
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.engine import BrowserAgentEngine
from app.main import create_app
from test_workflows import make_workflow

ECHO_CODE = """
from pathlib import Path

def execute(tab, params, context):
    tab.get("about:blank")
    context.log(f"echo {params['msg']}")
    out = Path(context.download_dir) / "out.txt"
    out.write_text(params["msg"], encoding="utf-8")
    context.add_file(out)
    return {"success": True, "message": params["msg"]}
"""

SLEEP_CODE = """
import time

def execute(tab, params, context):
    deadline = time.monotonic() + float(params.get("seconds", 0))
    while time.monotonic() < deadline:
        context.check_cancelled()
        time.sleep(0.02)
    return {"success": True}
"""

FAIL_CODE = """
def execute(tab, params, context):
    raise RuntimeError("接口测试用失败")
"""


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
        "demo/sleep",
        workflow_id="demo/sleep",
        code=SLEEP_CODE,
        params={"seconds": {"type": "number", "default": 0}},
    )
    make_workflow(tmp_settings.workflows_dir, "demo/fail", workflow_id="demo/fail", code=FAIL_CODE, params={})

    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    app = create_app(tmp_settings, engine=engine, enable_mcp=False)
    with TestClient(app) as test_client:
        yield test_client


def wait_task(client: TestClient, task_id: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = client.get(f"/api/tasks/{task_id}").json()["task"]
        if body["status"] in ("SUCCESS", "FAILED", "CANCELLED", "TIMEOUT"):
            return body
        time.sleep(0.02)
    raise AssertionError(f"任务未在 {timeout}s 内结束: {task_id}")


# ---------------------------- 基础与系统 ----------------------------
def test_health_and_system_status(client) -> None:
    assert client.get("/healthz").json() == {"ok": True}

    status = client.get("/api/system/status").json()
    assert status["success"] is True
    assert status["profiles"]["total"] == 0
    assert status["workflows"]["total"] == 3
    assert status["tasks"]["PENDING"] == 0
    assert status["scheduler"]["max_concurrent_profiles"] == 3


def test_unknown_api_path_returns_json_404(client) -> None:
    resp = client.get("/api/not-exists")
    assert resp.status_code == 404
    assert resp.json()["success"] is False


def test_unknown_api_path_returns_json_404_without_frontend_build(tmp_settings, fake_factory, monkeypatch) -> None:
    """dist/ 不入库：CI 与新克隆在前端构建前，API 404 也必须是统一 JSON 结构。"""
    import app.main as app_main

    monkeypatch.setattr(app_main, "FRONTEND_DIST", tmp_settings.config_path.parent / "no_dist")
    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    application = app_main.create_app(tmp_settings, engine=engine, enable_mcp=False)
    with TestClient(application) as scoped:
        resp = scoped.get("/api/not-exists")
        assert resp.status_code == 404
        body = resp.json()
        assert body["success"] is False
        assert body["error"]["message"]


def test_workflow_and_credential_list_pagination(client) -> None:
    """Workflow/凭据列表分页 + 系统状态明细只带活跃 Profile。"""
    body = client.get("/api/workflows", params={"limit": 2, "offset": 0}).json()
    assert body["total"] == 3
    assert len(body["items"]) == 2
    body = client.get("/api/workflows", params={"limit": 2, "offset": 2}).json()
    assert len(body["items"]) == 1
    assert client.get("/api/workflows", params={"limit": 999}).status_code == 400

    for i in range(3):
        client.put("/api/credentials", json={"alias": f"pg_c{i}", "fields": {"password": "x"}})
    body = client.get("/api/credentials", params={"limit": 2, "offset": 0}).json()
    assert body["total"] == 3
    assert len(body["items"]) == 2

    for i in range(2):
        resp = client.post("/api/profiles", json={"id": f"pg_s{i}", "port": 29500 + i})
        assert resp.status_code == 201
    status = client.get("/api/system/status").json()
    assert status["profiles"]["total"] == 2
    assert status["profiles"]["items"] == [], "STOPPED 的 Profile 不应进系统状态明细"


def test_profile_list_pagination(client) -> None:
    """Profile 列表分页：只返回当前页并带 total；参数越界报错。"""
    for i in range(3):
        resp = client.post(
            "/api/profiles",
            json={"id": f"page_p{i}", "name": f"分页{i}", "port": 29400 + i},
        )
        assert resp.status_code == 201

    body = client.get("/api/profiles", params={"limit": 2, "offset": 0}).json()
    assert body["total"] == 3
    assert len(body["items"]) == 2

    body = client.get("/api/profiles", params={"limit": 2, "offset": 2}).json()
    assert body["total"] == 3
    assert len(body["items"]) == 1

    assert client.get("/api/profiles", params={"limit": 0}).status_code == 400
    assert client.get("/api/profiles", params={"offset": -1}).status_code == 400


def test_lib_modules_api_roundtrip(client) -> None:
    """公共库 REST 通道：列表/读/写，语法错误拒绝。"""
    assert client.get("/api/workflows/lib").json()["items"] == []

    resp = client.put(
        "/api/workflows/lib/module",
        json={"name": "popups.py", "source": "def dismiss(tab):\n    return 1\n"},
    )
    assert resp.status_code == 200
    assert resp.json()["module"]["name"] == "popups.py"

    body = client.get("/api/workflows/lib/module", params={"name": "popups.py"}).json()["module"]
    assert body["source"].startswith("def dismiss")
    assert client.get("/api/workflows/lib").json()["items"][0]["name"] == "popups.py"

    resp = client.put(
        "/api/workflows/lib/module",
        json={"name": "bad.py", "source": "def broken(:\n"},
    )
    assert resp.status_code == 400
    assert "语法错误" in resp.json()["error"]["message"]


def test_lib_write_respects_ai_gate(tmp_settings, fake_factory) -> None:
    """AI（MCP）写公共库受 write_enabled 门禁；管理后台通道不受。"""
    from app.core.engine import BrowserAgentEngine
    from app.utils.errors import WorkflowWriteDisabled

    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    try:
        engine.settings.workflow.write_enabled = False
        with pytest.raises(WorkflowWriteDisabled):
            engine.write_lib_module("x.py", "A = 1\n")
        engine.write_lib_module("x.py", "A = 1\n", check_write_enabled=False)
    finally:
        engine.shutdown()


def test_settings_get_and_update(client) -> None:
    current = client.get("/api/system/settings").json()["settings"]
    assert current["scheduler"]["max_concurrent_profiles"] == 3

    resp = client.put("/api/system/settings", json={"max_concurrent_profiles": 2, "default_timeout": 120})
    assert resp.status_code == 200
    body = resp.json()
    assert body["settings"]["scheduler"]["max_concurrent_profiles"] == 2
    assert body["settings"]["scheduler"]["default_timeout"] == 120
    assert "scheduler.max_concurrent_profiles" in body["applied"]


def test_settings_update_rejected_when_busy(client) -> None:
    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})
    task = client.post(
        "/api/tasks", json={"workflow": "demo/sleep", "profile": "account_a", "params": {"seconds": 2}}
    ).json()

    resp = client.put("/api/system/settings", json={"max_concurrent_profiles": 1})
    assert resp.status_code == 409
    assert "空闲" in resp.json()["error"]["message"]

    wait_task(client, task["task_id"])
    assert client.put("/api/system/settings", json={"max_concurrent_profiles": 1}).status_code == 200


# ---------------------------- Profile ----------------------------
def test_profile_crud_and_lifecycle(client) -> None:
    created = client.post("/api/profiles", json={"id": "account_a", "name": "账号A", "port": 29801})
    assert created.status_code == 201
    assert created.json()["profile"]["status"] == "STOPPED"

    duplicate = client.post("/api/profiles", json={"id": "account_a", "name": "x", "port": 29802})
    assert duplicate.status_code == 409

    bad_port = client.post("/api/profiles", json={"id": "bad", "port": 80})
    assert bad_port.status_code == 422

    assert len(client.get("/api/profiles").json()["items"]) == 1
    assert client.get("/api/profiles/account_a").json()["profile"]["port"] == 29801

    started = client.post("/api/profiles/account_a/start")
    assert started.status_code == 200
    assert started.json()["profile"]["status"] == "RUNNING"

    status = client.get("/api/profiles/account_a/status").json()["profile"]
    assert status["connected"] is True
    assert status["pid"] is not None

    stopped = client.post("/api/profiles/account_a/stop")
    assert stopped.json()["profile"]["status"] == "STOPPED"

    assert client.get("/api/profiles/nobody").status_code == 404


# ---------------------------- Workflow ----------------------------
def test_workflow_list_detail_and_toggle(client) -> None:
    items = client.get("/api/workflows").json()["items"]
    assert {w["id"] for w in items} == {"demo/echo", "demo/sleep", "demo/fail"}

    filtered = client.get("/api/workflows", params={"category": "demo"}).json()["items"]
    assert len(filtered) == 3

    detail = client.get("/api/workflows/demo/echo").json()["workflow"]
    assert detail["params"]["msg"]["required"] is True
    assert detail["validation"]["valid"] is True
    assert detail["readme"] is None or isinstance(detail["readme"], str)

    disabled = client.post("/api/workflows/demo/echo/disable").json()["workflow"]
    assert disabled["enabled"] is False
    enabled = client.post("/api/workflows/demo/echo/enable").json()["workflow"]
    assert enabled["enabled"] is True

    assert client.get("/api/workflows/demo/unknown").status_code == 404


def _build_zip(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def test_workflow_import(client) -> None:
    manifest = {
        "id": "imported/hello",
        "name": "导入示例",
        "version": "1.0.0",
        "entry": "workflow.py",
        "function": "execute",
        "params": {"name": {"type": "string", "required": True}},
    }
    payload = _build_zip(
        {
            "myflow/manifest.json": json.dumps(manifest, ensure_ascii=False),
            "myflow/workflow.py": "def execute(tab, params, context):\n    return {'success': True}\n",
            "myflow/README.md": "# 导入示例",
        }
    )
    resp = client.post("/api/workflows/import", files={"file": ("myflow.zip", payload, "application/zip")})
    assert resp.status_code == 201, resp.text
    assert resp.json()["workflow"]["id"] == "imported/hello"
    assert "imported/hello" in {w["id"] for w in client.get("/api/workflows").json()["items"]}

    # 重复导入不能覆盖
    again = client.post("/api/workflows/import", files={"file": ("myflow.zip", payload, "application/zip")})
    assert again.status_code == 400
    assert "已存在" in again.json()["error"]["message"]


def test_workflow_import_rejects_zip_slip(client) -> None:
    payload = _build_zip(
        {
            "manifest.json": json.dumps({"id": "evil/flow", "name": "evil", "version": "1.0.0"}),
            "workflow.py": "def execute(tab, params, context):\n    return {}\n",
            "../../evil.txt": "x",
        }
    )
    resp = client.post("/api/workflows/import", files={"file": ("evil.zip", payload, "application/zip")})
    assert resp.status_code == 400
    assert "非法路径" in resp.json()["error"]["message"]


# ---------------------------- Task ----------------------------
def test_task_submit_poll_result_and_files(client) -> None:
    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})

    resp = client.post(
        "/api/tasks",
        json={"workflow": "demo/echo", "profile": "account_a", "params": {"msg": "hello"}},
    )
    assert resp.status_code == 202
    body = resp.json()
    assert body["success"] is True
    assert body["task_id"].startswith("task_")
    assert body["status"] in ("QUEUED", "RUNNING")

    final = wait_task(client, body["task_id"])
    assert final["status"] == "SUCCESS"
    assert final["attempts"] == 1

    result = client.get(f"/api/tasks/{body['task_id']}/result").json()
    assert result["success"] is True
    assert result["result"]["message"] == "hello"
    assert result["files"][0]["name"] == "out.txt"

    file_url = result["files"][0]["url"]
    assert client.get(file_url).text == "hello"

    logs = client.get(f"/api/tasks/{body['task_id']}/logs").json()
    assert logs["total"] > 0
    assert any("echo hello" in item["message"] for item in logs["items"])

    assert client.get(f"/api/tasks/{body['task_id']}/screenshots").json()["total"] == 0


def test_submit_task_passes_max_runtime(client) -> None:
    """前端填写的最大运行时间必须落到任务行上，而不是被静默丢弃。"""
    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})

    resp = client.post(
        "/api/tasks",
        json={
            "workflow": "demo/echo",
            "profile": "account_a",
            "params": {"msg": "limited"},
            "max_runtime": 37,
        },
    )
    assert resp.status_code == 202
    task = client.get(f"/api/tasks/{resp.json()['task_id']}").json()["task"]
    assert task["max_runtime_seconds"] == 37

    # 显式 0 表示不限制，不能被 manifest 默认值覆盖
    zero = client.post(
        "/api/tasks",
        json={"workflow": "demo/echo", "profile": "account_a", "params": {"msg": "free"}, "max_runtime": 0},
    )
    assert zero.status_code == 202

    negative = client.post(
        "/api/tasks",
        json={"workflow": "demo/echo", "profile": "account_a", "params": {"msg": "x"}, "max_runtime": -1},
    )
    assert negative.status_code == 422


def test_task_exposes_readable_names(client, tmp_settings) -> None:
    """任务接口以名称为主：workflow_name / profile_name 随任务返回，日志文案同样名称优先。"""
    make_workflow(
        tmp_settings.workflows_dir,
        "demo/named",
        workflow_id="demo/named",
        params={"msg": {"type": "string", "required": True}},
        manifest_extra={"name": "命名测试"},
    )
    assert client.post("/api/workflows/rescan").status_code == 200
    client.post("/api/profiles", json={"id": "account_a", "name": "电商账号 A", "port": 29801})

    resp = client.post(
        "/api/tasks",
        json={"workflow": "demo/named", "profile": "account_a", "params": {"msg": "hi"}},
    )
    assert resp.status_code == 202
    task_id = resp.json()["task_id"]

    final = wait_task(client, task_id)
    assert final["workflow_name"] == "命名测试"
    assert final["profile_name"] == "电商账号 A"

    listed = client.get("/api/tasks").json()["items"]
    row = next(item for item in listed if item["id"] == task_id)
    assert row["workflow_name"] == "命名测试"
    assert row["profile_name"] == "电商账号 A"

    result = client.get(f"/api/tasks/{task_id}/result").json()
    assert result["workflow_name"] == "命名测试"
    assert result["profile_name"] == "电商账号 A"

    # 日志文案：名称优先、id 保留
    logs = client.get(f"/api/tasks/{task_id}/logs").json()["items"]
    create_line = next(item["message"] for item in logs if item["message"].startswith("任务创建"))
    assert "命名测试 (demo/named)" in create_line
    assert "电商账号 A (account_a)" in create_line

    metrics = client.get("/api/system/metrics").json()
    metric_row = next(item for item in metrics["workflows"] if item["workflow_id"] == "demo/named")
    assert metric_row["workflow_name"] == "命名测试"


def test_task_submit_validation_errors(client) -> None:
    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})

    missing = client.post("/api/tasks", json={"workflow": "demo/echo", "profile": "account_a", "params": {}})
    assert missing.status_code == 400
    assert missing.json()["error"]["fields"][0]["field"] == "msg"

    unknown = client.post("/api/tasks", json={"workflow": "demo/none", "profile": "account_a"})
    assert unknown.status_code == 404

    bad_profile = client.post("/api/tasks", json={"workflow": "demo/echo", "profile": "nobody", "params": {"msg": "x"}})
    assert bad_profile.status_code == 404


def test_task_cancel_queued(client) -> None:
    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})

    first = client.post(
        "/api/tasks", json={"workflow": "demo/sleep", "profile": "account_a", "params": {"seconds": 1}}
    ).json()
    second = client.post(
        "/api/tasks", json={"workflow": "demo/sleep", "profile": "account_a", "params": {"seconds": 1}}
    ).json()

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if client.get(f"/api/tasks/{second['task_id']}").json()["task"]["status"] == "QUEUED":
            break
        time.sleep(0.02)

    cancelled = client.post(f"/api/tasks/{second['task_id']}/cancel").json()["task"]
    assert cancelled["status"] == "CANCELLED"

    assert wait_task(client, first["task_id"])["status"] == "SUCCESS"


def test_task_retry_failed(client) -> None:
    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})

    task = client.post("/api/tasks", json={"workflow": "demo/fail", "profile": "account_a"}).json()
    final = wait_task(client, task["task_id"])
    assert final["status"] == "FAILED"
    assert final["error_type"] == "RuntimeError"
    assert "接口测试用失败" in final["error"]

    retried = client.post(f"/api/tasks/{task['task_id']}/retry")
    assert retried.status_code == 200
    assert retried.json()["task"]["status"] in ("QUEUED", "RUNNING")

    second = wait_task(client, task["task_id"])
    assert second["attempts"] == 2
    assert second["status"] == "FAILED"


def test_task_list_filters(client) -> None:
    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})
    task = client.post(
        "/api/tasks", json={"workflow": "demo/echo", "profile": "account_a", "params": {"msg": "x"}}
    ).json()
    wait_task(client, task["task_id"])

    by_profile = client.get("/api/tasks", params={"profile": "account_a"}).json()
    assert by_profile["total"] == 1
    by_status = client.get("/api/tasks", params={"status": "SUCCESS"}).json()
    assert by_status["total"] == 1
    assert client.get("/api/tasks/none").status_code == 404


# ---------------------------- MCP 工具 ----------------------------
def test_mcp_tools_use_same_engine(client) -> None:
    from app.mcp.server import get_profile_status, list_profiles, list_workflows, submit_task

    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})

    assert len(list_profiles()) == 1
    assert get_profile_status("account_a")["status"] == "STOPPED"
    assert len(list_workflows()) == 3

    submitted = submit_task(workflow="demo/echo", profile="account_a", params={"msg": "via mcp"})
    assert submitted["success"] is True

    deadline = time.monotonic() + 10
    status = None
    while time.monotonic() < deadline:
        status = client.get(f"/api/tasks/{submitted['task_id']}").json()["task"]["status"]
        if status in ("SUCCESS", "FAILED"):
            break
        time.sleep(0.02)
    assert status == "SUCCESS"

    # MCP 与 REST 看到的是同一个 Engine / 同一份任务数据
    listed = client.get("/api/tasks").json()["items"]
    assert any(item["id"] == submitted["task_id"] for item in listed)

    # MCP 也必须能传最大运行时间
    limited = submit_task(
        workflow="demo/sleep", profile="account_a", params={"seconds": 0}, max_runtime=11
    )
    limited_task = client.get(f"/api/tasks/{limited['task_id']}").json()["task"]
    assert limited_task["max_runtime_seconds"] == 11


# ---------------------------- AI 管理面：源码与失败现场 ----------------------------
def test_get_workflow_source_returns_code_and_manifest(client) -> None:
    from app.mcp.server import get_workflow_source

    source = get_workflow_source("demo/echo")

    assert source["id"] == "demo/echo"
    assert source["valid"] is True
    assert "def execute" in source["code"]
    assert json.loads(source["manifest"])["id"] == "demo/echo"
    assert "manifest.json" in source["files"]
    assert Path(source["path"]).is_dir()


def test_get_failure_context_for_business_error(client) -> None:
    from app.mcp.server import get_failure_context

    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})
    submitted = client.post(
        "/api/tasks", json={"workflow": "demo/fail", "profile": "account_a"}
    ).json()
    final = wait_task(client, submitted["task_id"])

    assert final["status"] == "FAILED"
    assert "诊断: business_error" in final["error"]

    context = get_failure_context(submitted["task_id"])
    assert context["available"] is True
    assert context["diagnosis"]["code"] == "business_error"
    assert context["dom_file"] is None
    assert context["screenshot"]
    assert context["screenshot_url"].startswith("/files/screenshots/")
    assert context["context_url"].startswith("/files/screenshots/")


def test_get_failure_context_when_nothing_captured(client) -> None:
    from app.mcp.server import get_failure_context

    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})
    submitted = client.post(
        "/api/tasks",
        json={"workflow": "demo/echo", "profile": "account_a", "params": {"msg": "ok"}},
    ).json()
    wait_task(client, submitted["task_id"])

    context = get_failure_context(submitted["task_id"])
    assert context["available"] is False


AI_WORKFLOW_CODE = """
def execute(tab, params, context):
    return {"success": True, "data": {"v": 1}}
"""

AI_WORKFLOW_V2 = """
def execute(tab, params, context):
    return {"success": True, "data": {"v": 2}}
"""


def test_mcp_workflow_editing_tools(client, tmp_settings) -> None:
    from app.mcp.server import (
        create_workflow,
        get_workflow_source,
        list_workflow_history,
        rollback_workflow,
        update_workflow,
    )

    created = create_workflow("demo/ai_new", name="AI 新建", code=AI_WORKFLOW_CODE)
    assert created["validation"]["valid"] is True
    assert (Path(tmp_settings.workflows_dir) / "demo" / "ai_new" / "workflow.py").is_file()

    source = get_workflow_source("demo/ai_new")
    updated = update_workflow(
        "demo/ai_new", code=AI_WORKFLOW_V2, note="升级到 v2", expected_sha256=source["digest"]
    )
    assert updated["diff"]["added"] > 0
    assert get_workflow_source("demo/ai_new")["code"].strip() == AI_WORKFLOW_V2.strip()

    history = list_workflow_history("demo/ai_new")
    assert history[0]["snapshot"] == updated["snapshot"]

    rollback_workflow("demo/ai_new", updated["snapshot"])
    assert get_workflow_source("demo/ai_new")["code"].strip() == AI_WORKFLOW_CODE.strip()


def test_mcp_task_logs_retry_and_metrics(client) -> None:
    from app.mcp.server import get_metrics, get_task_logs, retry_task

    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})
    submitted = client.post(
        "/api/tasks", json={"workflow": "demo/fail", "profile": "account_a"}
    ).json()
    wait_task(client, submitted["task_id"])

    logs = get_task_logs(submitted["task_id"], limit=100)
    assert logs["total"] > 0
    assert any(item["level"] == "ERROR" for item in logs["items"])

    errors_only = get_task_logs(submitted["task_id"], level="ERROR")
    assert all(item["level"] == "ERROR" for item in errors_only["items"])

    retried = retry_task(submitted["task_id"])
    assert retried["status"] in ("PENDING", "QUEUED", "RUNNING")

    metrics = get_metrics(days=7)
    assert "workflows" in metrics


def test_rest_rollback_endpoint(client) -> None:
    from app.mcp.server import create_workflow, get_workflow_source, update_workflow

    create_workflow("demo/rb", name="回滚入口", code=AI_WORKFLOW_CODE)
    updated = update_workflow("demo/rb", code=AI_WORKFLOW_V2)

    resp = client.post(
        "/api/workflows/demo/rb/rollback", json={"snapshot": updated["snapshot"]}
    )
    assert resp.status_code == 200
    assert resp.json()["success"] is True
    assert get_workflow_source("demo/rb")["code"].strip() == AI_WORKFLOW_CODE.strip()

    bad = client.post("/api/workflows/demo/rb/rollback", json={"snapshot": "not-exists"})
    assert bad.status_code == 400


def test_scheduler_pause_clear_and_resume(client) -> None:
    from app.mcp.server import (
        clear_task_queue,
        get_system_status,
        pause_scheduler,
        resume_scheduler,
    )

    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})

    paused = pause_scheduler()
    assert paused["paused"] is True
    assert get_system_status()["scheduler"]["paused"] is True

    # 暂停期间新提交被拒
    denied = client.post(
        "/api/tasks",
        json={"workflow": "demo/sleep", "profile": "account_a", "params": {"seconds": 1}},
    )
    assert denied.status_code == 503

    resume_scheduler()
    # 第一个任务占住 Profile 的 worker，第二个排队；清队列只应命中排队的那个
    first = client.post(
        "/api/tasks",
        json={"workflow": "demo/sleep", "profile": "account_a", "params": {"seconds": 3}},
    ).json()
    queued = client.post(
        "/api/tasks",
        json={"workflow": "demo/sleep", "profile": "account_a", "params": {"seconds": 30}},
    ).json()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if client.get(f"/api/tasks/{first['task_id']}").json()["task"]["status"] == "RUNNING":
            break
        time.sleep(0.05)
    pause_scheduler()

    cleared = clear_task_queue()
    assert cleared["cancelled"] == 1
    assert queued["task_id"] in cleared["task_ids"]
    assert client.get(f"/api/tasks/{queued['task_id']}").json()["task"]["status"] == "CANCELLED"
    assert client.get(f"/api/tasks/{first['task_id']}").json()["task"]["status"] != "CANCELLED"

    # 恢复后调度恢复正常
    resume_scheduler()
    assert get_system_status()["scheduler"]["paused"] is False
    assert wait_task(client, first["task_id"])["status"] == "SUCCESS"


def test_profile_delete_keeps_data_dir(client) -> None:
    from pathlib import Path

    from app.mcp.server import create_profile, delete_profile, get_profile_status

    create_profile("account_z", 29899, name="待删除")
    assert get_profile_status("account_z")["status"] == "STOPPED"

    result = delete_profile("account_z")
    assert result["kept_data_dir"] is True
    assert Path(result["user_data_path"]).is_dir()
    assert client.get("/api/profiles/account_z").status_code == 404


def test_workflow_import_export_via_mcp(client, tmp_settings) -> None:
    import shutil

    from app.mcp.server import export_workflow_archive, import_workflow_archive

    exported = export_workflow_archive("demo/echo")
    assert exported["filename"].endswith(".zip")
    assert exported["size"] > 0

    # 导入不覆盖已有目录，先把目标目录删掉再导回
    shutil.rmtree(Path(tmp_settings.workflows_dir) / "demo" / "echo")
    client.post("/api/workflows/rescan")

    imported = import_workflow_archive("demo_echo.zip", exported["content_base64"])
    assert imported["id"] == "demo/echo"
    assert client.get("/api/workflows/demo/echo").status_code == 200


def test_workflow_guide_resource() -> None:
    from app.mcp.server import workflow_guide

    text = workflow_guide()
    assert "execute(tab, params, context)" in text
    assert "manifest" in text
    assert "as_expr=True" in text  # run_js 的坑必须写进去
    assert "check_cancelled" in text


def test_knowledge_tools_and_hints(client) -> None:
    from app.mcp.server import (
        get_knowledge,
        get_workflow_source,
        list_knowledge,
        remember,
    )

    assert list_knowledge() == []
    saved = remember(
        "my-habits", "XPath 优先，不用绝对路径", title="选择器习惯", tags=["xpath"]
    )
    assert saved["action"] == "created"
    assert get_knowledge(scope="my-habits")[0]["title"] == "选择器习惯"
    assert get_knowledge(query="绝对路径")[0]["scope"] == "my-habits"

    # 没有相关经验时不应附带
    assert "knowledge_hints" not in get_workflow_source("demo/echo")

    remember("debug-pitfalls", "demo/echo 的 msg 参数必须非空", title="demo/echo 参数坑")
    source = get_workflow_source("demo/echo")
    assert source["knowledge_hints"][0]["title"] == "demo/echo 参数坑"


def test_rest_rollback_path_edges(client) -> None:
    from app.mcp.server import create_workflow, update_workflow

    unknown = client.post("/api/workflows/demo/none/rollback", json={"snapshot": "x"})
    assert unknown.status_code == 404

    create_workflow("demo/rb2", name="回滚边界", code=AI_WORKFLOW_CODE)
    missing = client.post("/api/workflows/demo/rb2/rollback", json={})
    assert missing.status_code == 422
    empty = client.post("/api/workflows/demo/rb2/rollback", json={"snapshot": ""})
    assert empty.status_code == 400

    updated = update_workflow("demo/rb2", code=AI_WORKFLOW_V2)
    client.put("/api/system/settings", json={"workflow_write_enabled": False})
    blocked = client.post(
        "/api/workflows/demo/rb2/rollback", json={"snapshot": updated["snapshot"]}
    )
    assert blocked.status_code == 403


def test_failure_context_rejects_path_traversal(client) -> None:
    """任务 id 先校验再用，不能拼出截图目录之外的路径。"""
    from app.mcp.server import get_failure_context
    from app.utils.errors import TaskNotFound

    with pytest.raises(TaskNotFound):
        get_failure_context("../../etc/passwd")


# ---------------------------- 新增能力：导出 / 编辑 / 分页 / 打包 / 清理 ----------------------------def test_workflow_export(client) -> None:
    resp = client.get("/api/workflows/export", params={"workflow_id": "demo/echo"})
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(resp.content)) as archive:
        names = archive.namelist()
    assert "manifest.json" in names
    assert "workflow.py" in names

    assert client.get("/api/workflows/export", params={"workflow_id": "demo/none"}).status_code == 404


def test_profile_update(client) -> None:
    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})

    renamed = client.put("/api/profiles/account_a", json={"name": "账号A-改"})
    assert renamed.status_code == 200
    assert renamed.json()["profile"]["name"] == "账号A-改"

    client.post("/api/profiles", json={"id": "account_b", "name": "B", "port": 29802})
    conflict = client.put("/api/profiles/account_a", json={"port": 29802})
    assert conflict.status_code == 409
    assert "29802" in conflict.json()["error"]["message"]

    client.post("/api/profiles/account_a/start")
    running = client.put("/api/profiles/account_a", json={"port": 29811})
    assert running.status_code == 409
    assert "关闭" in running.json()["error"]["message"]

    client.post("/api/profiles/account_a/stop")
    moved = client.put("/api/profiles/account_a", json={"port": 29811, "enabled": False})
    assert moved.status_code == 200
    assert moved.json()["profile"]["port"] == 29811
    assert moved.json()["profile"]["enabled"] is False


def test_tasks_pagination_returns_real_total(client) -> None:
    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})
    ids = [
        client.post(
            "/api/tasks",
            json={"workflow": "demo/sleep", "profile": "account_a", "params": {"seconds": 0}},
        ).json()["task_id"]
        for _ in range(4)
    ]
    for task_id in ids:
        wait_task(client, task_id)

    page = client.get("/api/tasks", params={"limit": 2, "offset": 0}).json()
    assert page["total"] >= 3
    assert len(page["items"]) == 2
    assert page["limit"] == 2 and page["offset"] == 0

    page2 = client.get("/api/tasks", params={"limit": 2, "offset": 2}).json()
    assert len(page2["items"]) == 2
    assert {item["id"] for item in page["items"]}.isdisjoint({item["id"] for item in page2["items"]})


def test_task_archive(client) -> None:
    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})
    task = client.post(
        "/api/tasks", json={"workflow": "demo/echo", "profile": "account_a", "params": {"msg": "pack"}}
    ).json()
    wait_task(client, task["task_id"])

    resp = client.get(f"/api/tasks/{task['task_id']}/archive")
    assert resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(resp.content)) as archive:
        names = archive.namelist()
        assert "files/out.txt" in names
        meta = json.loads(archive.read("task.json"))
    assert meta["task_id"] == task["task_id"]
    assert meta["status"] == "SUCCESS"


def test_settings_auto_retry_and_retention(client) -> None:
    resp = client.put("/api/system/settings", json={"auto_retry": True, "artifact_retention_days": 7})
    assert resp.status_code == 200
    body = resp.json()
    assert body["settings"]["scheduler"]["auto_retry"] is True
    assert body["settings"]["storage"]["artifact_retention_days"] == 7
    assert "scheduler.auto_retry" in body["applied"]

    bad = client.put("/api/system/settings", json={"artifact_retention_days": 0})
    assert bad.status_code == 400


def test_engine_single_instance(client, tmp_settings, fake_factory) -> None:
    from app.core.engine import BrowserAgentEngine
    from app.utils.errors import EngineAlreadyRunning

    second = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory)
    try:
        with pytest.raises(EngineAlreadyRunning):
            second.start()
    finally:
        second.db.dispose()


def test_cleanup_removes_expired_artifacts(client, tmp_settings) -> None:
    engine = client.app.state.engine
    old_dir = tmp_settings.downloads_dir / "task_old"
    new_dir = tmp_settings.downloads_dir / "task_new"
    old_dir.mkdir(parents=True, exist_ok=True)
    new_dir.mkdir(parents=True, exist_ok=True)
    (old_dir / "a.txt").write_text("x", encoding="utf-8")
    (new_dir / "b.txt").write_text("x", encoding="utf-8")

    month_ago = time.time() - 40 * 86400
    os.utime(old_dir, (month_ago, month_ago))

    result = engine.run_cleanup()
    assert result["removed_artifact_dirs"] >= 1
    assert not old_dir.exists()
    assert new_dir.exists()


# ---------------------------- 审查修复的回归测试 ----------------------------
def test_settings_update_is_atomic(client) -> None:
    before = client.get("/api/system/settings").json()["settings"]["scheduler"]["auto_retry"]
    resp = client.put(
        "/api/system/settings", json={"auto_retry": True, "artifact_retention_days": 0}
    )
    assert resp.status_code == 400
    after = client.get("/api/system/settings").json()["settings"]["scheduler"]["auto_retry"]
    assert after == before, "校验失败时不应部分应用配置"


def test_submit_timeout_semantics(client) -> None:
    """缺省用系统默认；0 表示不限制；负数被拒绝。"""
    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})

    default = client.post(
        "/api/tasks",
        json={"workflow": "demo/sleep", "profile": "account_a", "params": {"seconds": 0}},
    ).json()
    assert client.get(f"/api/tasks/{default['task_id']}").json()["task"]["timeout_seconds"] == 300

    unlimited = client.post(
        "/api/tasks",
        json={"workflow": "demo/sleep", "profile": "account_a", "params": {"seconds": 0}, "timeout": 0},
    ).json()
    assert client.get(f"/api/tasks/{unlimited['task_id']}").json()["task"]["timeout_seconds"] == 0

    negative = client.post(
        "/api/tasks",
        json={"workflow": "demo/sleep", "profile": "account_a", "params": {"seconds": 0}, "timeout": -1},
    )
    assert negative.status_code == 422

    wait_task(client, default["task_id"])
    wait_task(client, unlimited["task_id"])


def test_engine_start_failure_releases_lock(tmp_settings, fake_factory, monkeypatch) -> None:
    from app.core.engine import BrowserAgentEngine

    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory)

    def boom() -> None:
        raise RuntimeError("模拟调度器启动失败")

    monkeypatch.setattr(engine.scheduler, "start", boom)
    try:
        with pytest.raises(RuntimeError):
            engine.start()
    finally:
        engine.db.dispose()

    # 失败后实例锁必须释放，否则同机无法再次启动
    second = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory)
    second.start()
    second.shutdown()


# ---------------------------- Workflow 热加载 ----------------------------
def test_workflow_rescan_api(client, tmp_settings) -> None:
    from test_workflows import make_workflow

    make_workflow(tmp_settings.workflows_dir, "demo/live", workflow_id="demo/live")
    resp = client.post("/api/workflows/rescan")
    assert resp.status_code == 200
    assert "demo/live" in {item["id"] for item in resp.json()["items"]}


def test_workflow_auto_detects_new_dir(client, tmp_settings) -> None:
    from test_workflows import make_workflow

    make_workflow(tmp_settings.workflows_dir, "demo/auto", workflow_id="demo/auto")
    # 绕过节流，模拟过了 1 秒
    client.app.state.engine.registry._last_signature_check = 0.0
    items = client.get("/api/workflows").json()["items"]
    assert "demo/auto" in {item["id"] for item in items}


# ---------------------------- 参数内容约束 / 错误脱敏 / 指标 ----------------------------
def test_blank_required_param_rejected(client) -> None:
    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})

    for blank in ("", "   "):
        resp = client.post(
            "/api/tasks",
            json={"workflow": "demo/echo", "profile": "account_a", "params": {"msg": blank}},
        )
        assert resp.status_code == 400, resp.text
        fields = resp.json()["error"].get("fields") or []
        assert any(item["field"] == "msg" for item in fields)

    # 类型也必须严格匹配
    strict = client.post(
        "/api/tasks",
        json={"workflow": "demo/sleep", "profile": "account_a", "params": {"seconds": "1"}},
    )
    assert strict.status_code == 400
    assert any(item["field"] == "seconds" for item in strict.json()["error"]["fields"])


def test_task_error_is_summary_and_traceback_only_in_logs(client) -> None:
    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})
    task = client.post("/api/tasks", json={"workflow": "demo/fail", "profile": "account_a"}).json()
    final = wait_task(client, task["task_id"])

    assert final["status"] == "FAILED"
    # 对外只给摘要行（含失败分类），不含堆栈与本机绝对路径
    assert "Traceback" not in final["error"]
    assert "File \"" not in final["error"]
    assert "AI项目" not in final["error"]
    lines = final["error"].splitlines()
    assert len(lines) <= 5
    assert any(line.startswith("诊断: ") for line in lines)

    logs = client.get(f"/api/tasks/{task['task_id']}/logs").json()["items"]
    text = "\n".join(item["message"] for item in logs)
    assert "完整堆栈" in text
    assert "RuntimeError" in text
    assert "AI项目" not in text  # 日志同样脱敏


def test_metrics_aggregation(client) -> None:
    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})
    ok = client.post(
        "/api/tasks", json={"workflow": "demo/echo", "profile": "account_a", "params": {"msg": "m"}}
    ).json()
    wait_task(client, ok["task_id"])
    bad = client.post("/api/tasks", json={"workflow": "demo/fail", "profile": "account_a"}).json()
    wait_task(client, bad["task_id"])

    data = client.get("/api/system/metrics", params={"days": 7}).json()
    assert data["success"] is True
    assert data["total"] >= 2

    by_id = {item["workflow_id"]: item for item in data["workflows"]}
    assert by_id["demo/echo"]["SUCCESS"] >= 1
    assert by_id["demo/echo"]["success_rate"] == 1.0
    assert by_id["demo/echo"]["p95_seconds"] is not None
    assert by_id["demo/fail"]["FAILED"] >= 1
    assert any(item["error_type"] == "RuntimeError" for item in data["errors"])

    assert client.get("/api/system/metrics", params={"days": 0}).status_code == 400


def test_token_auth_when_configured(tmp_settings, fake_factory) -> None:
    from app.core.engine import BrowserAgentEngine
    from app.main import create_app

    tmp_settings.server.auth_token = "secret-token"
    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    app = create_app(tmp_settings, engine=engine, enable_mcp=False)
    with TestClient(app) as client:
        assert client.get("/api/system/status").status_code == 401
        assert client.get("/healthz").status_code == 200
        assert client.get("/api/system/status", headers={"X-Auth-Token": "wrong"}).status_code == 401
        assert client.get("/api/system/status", headers={"X-Auth-Token": "secret-token"}).status_code == 200
        assert (
            client.get("/api/system/status", headers={"Authorization": "Bearer secret-token"}).status_code
            == 200
        )


def test_timestamps_are_utc_aware(client) -> None:
    """时间字段必须带时区，否则前端按本地解析会偏 8 小时。"""
    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})
    task = client.post(
        "/api/tasks", json={"workflow": "demo/echo", "profile": "account_a", "params": {"msg": "t"}}
    ).json()
    final = wait_task(client, task["task_id"])

    def aware(value: str | None) -> bool:
        return bool(value) and value.endswith(("Z", "+00:00"))

    assert aware(final["created_at"])
    assert aware(final["finished_at"])

    logs = client.get(f"/api/tasks/{task['task_id']}/logs").json()["items"]
    assert logs and aware(logs[0]["created_at"])

    status = client.get("/api/system/status").json()
    assert aware(status["started_at"])
    assert status["cleanup"]["last_run"] is None or aware(status["cleanup"]["last_run"])


def test_cleanup_handles_aware_task_times(client, tmp_settings) -> None:
    """任务完成时间带时区时，清理不能因 naive/aware 混用而失败。"""
    from datetime import datetime, timedelta
    from pathlib import Path

    from app.database.models import TaskRecord

    engine = client.app.state.engine
    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})
    task = client.post(
        "/api/tasks", json={"workflow": "demo/echo", "profile": "account_a", "params": {"msg": "old"}}
    ).json()
    wait_task(client, task["task_id"])

    directory = Path(tmp_settings.downloads_dir) / task["task_id"]
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "old.txt").write_text("x", encoding="utf-8")

    with engine.tm.db.session() as session:
        record = session.get(TaskRecord, task["task_id"])
        record.finished_at = datetime.utcnow() - timedelta(days=40)
        record.created_at = datetime.utcnow() - timedelta(days=40)

    result = engine.run_cleanup()
    assert result["removed_artifact_dirs"] >= 1
    assert not directory.exists()
    assert engine.get_system_status()["cleanup"]["ok"] is True


# ---------------------------- 重试语义 / 导航失败 / 指标与设置 ----------------------------
def test_retry_rejects_success_task(client) -> None:
    """已成功的任务不能重跑，避免有副作用的 Workflow 重复执行。"""
    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})
    task = client.post(
        "/api/tasks", json={"workflow": "demo/echo", "profile": "account_a", "params": {"msg": "ok"}}
    ).json()
    final = wait_task(client, task["task_id"])
    assert final["status"] == "SUCCESS"
    attempts = final["attempts"]

    resp = client.post(f"/api/tasks/{task['task_id']}/retry")
    assert resp.status_code == 409
    assert "已成功" in resp.json()["error"]["message"]

    after = client.get(f"/api/tasks/{task['task_id']}").json()["task"]
    assert after["status"] == "SUCCESS"
    assert after["attempts"] == attempts


def test_metrics_marks_deleted_workflow(client, tmp_settings) -> None:
    import shutil

    client.post("/api/profiles", json={"id": "account_a", "name": "A", "port": 29801})
    task = client.post(
        "/api/tasks", json={"workflow": "demo/echo", "profile": "account_a", "params": {"msg": "m"}}
    ).json()
    wait_task(client, task["task_id"])

    shutil.rmtree(tmp_settings.workflows_dir / "demo/echo")
    assert client.post("/api/workflows/rescan").status_code == 200

    data = client.get("/api/system/metrics").json()
    item = next(w for w in data["workflows"] if w["workflow_id"] == "demo/echo")
    assert item["exists"] is False


def test_settings_report_runtime_and_mask_token(client, tmp_settings) -> None:
    tmp_settings.server.auth_token = "secret-token"
    data = client.get("/api/system/settings").json()["settings"]
    assert data["server"]["auth_token"] == "***"
    assert data["server"]["auth_token_set"] is True
    assert data["runtime"]["port"] == tmp_settings.server.port

    # 传掩码值不应覆盖真实令牌
    client.put("/api/system/settings", json={"auth_token": "***"})
    assert tmp_settings.server.auth_token == "secret-token"

    client.put("/api/system/settings", json={"auth_token": "new-token"})
    assert tmp_settings.server.auth_token == "new-token"


# ---------------------------- P0：配置持久化 / 文件签名 / 上传限制 ----------------------------
def test_restart_settings_are_persisted(client, tmp_settings) -> None:
    """需要重启的配置也必须先落盘，不能只回一句"需重启"。"""
    from app.core.config import load_settings

    resp = client.put(
        "/api/system/settings", json={"log_retention_days": 3, "server_port": 8123}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert "storage.log_retention_days" in body["changed"]
    assert any(item.startswith("server.port") for item in body["requires_restart"])

    fresh = load_settings(tmp_settings.config_path, create_dirs=False)
    assert fresh.storage.log_retention_days == 3
    assert fresh.server.port == 8123

    # 展示用的字段不能落进配置文件
    raw = json.loads(tmp_settings.config_path.read_text(encoding="utf-8"))
    assert "auth_token_set" not in raw["server"]

    # 展示用的字段不能落进配置文件
    raw = json.loads(tmp_settings.config_path.read_text(encoding="utf-8"))
    assert "auth_token_set" not in raw["server"]


def test_remote_listen_settings_are_guarded_and_persisted(client, tmp_settings) -> None:
    """监听地址/端口/远程开关可在设置页修改：对外监听必须同时有 allow_remote 与令牌。"""
    from app.core.config import load_settings

    # 非回环地址 + 未开远程：拒绝，且不能留下半套配置
    resp = client.put("/api/system/settings", json={"server_host": "0.0.0.0"})
    assert resp.status_code == 400
    assert "允许远程访问" in resp.json()["error"]["message"]
    assert tmp_settings.server.host == "127.0.0.1"

    # 带协议的地址直接拒绝
    resp = client.put("/api/system/settings", json={"server_host": "http://0.0.0.0:9000"})
    assert resp.status_code == 400

    # 开了远程但没有令牌：拒绝
    resp = client.put(
        "/api/system/settings", json={"server_host": "0.0.0.0", "allow_remote": True}
    )
    assert resp.status_code == 400
    assert "访问令牌" in resp.json()["error"]["message"]

    # 先存令牌（重启生效，但校验读的是改完后的值），再保存对外监听：通过
    assert client.put("/api/system/settings", json={"auth_token": "secret-token"}).status_code == 200
    resp = client.put(
        "/api/system/settings",
        json={"server_host": "0.0.0.0", "server_port": 9100, "allow_remote": True},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert "server.host" in body["changed"] and "server.port" in body["changed"]
    assert any(item.startswith("server.allow_remote") for item in body["requires_restart"])
    fresh = load_settings(tmp_settings.config_path, create_dirs=False)
    assert (fresh.server.host, fresh.server.port, fresh.server.allow_remote) == ("0.0.0.0", 9100, True)
    assert fresh.server.auth_token == "secret-token"

    # 对外监听状态下清空令牌：拒绝，避免重启后启动失败
    resp = client.put("/api/system/settings", json={"auth_token": ""})
    assert resp.status_code == 400

    # 关掉远程开关（地址仍是 0.0.0.0）：同样拒绝
    resp = client.put("/api/system/settings", json={"allow_remote": False})
    assert resp.status_code == 400

    # 改回本机 + 关闭远程 + 清空令牌：允许
    resp = client.put(
        "/api/system/settings",
        json={"server_host": "127.0.0.1", "allow_remote": False, "auth_token": ""},
    )
    assert resp.status_code == 200
    fresh = load_settings(tmp_settings.config_path, create_dirs=False)
    assert (fresh.server.host, fresh.server.allow_remote, fresh.server.auth_token) == (
        "127.0.0.1",
        False,
        "",
    )


def test_unchanged_listen_settings_are_not_marked_for_restart(client, tmp_settings) -> None:
    """表单每次都带上监听字段：值没变就不能提示「需重启」或触发落盘标记。"""
    resp = client.put(
        "/api/system/settings",
        json={
            "server_host": tmp_settings.server.host,
            "server_port": tmp_settings.server.port,
            "allow_remote": tmp_settings.server.allow_remote,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["changed"] == []
    assert body["requires_restart"] == []


def test_files_require_signature_when_token_set(tmp_settings, fake_factory) -> None:
    from pathlib import Path

    from app.core.engine import BrowserAgentEngine
    from app.core.signing import sign_path
    from app.main import create_app

    tmp_settings.server.auth_token = "secret-token"
    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    app = create_app(tmp_settings, engine=engine, enable_mcp=False)
    with TestClient(app) as scoped:
        target = Path(tmp_settings.downloads_dir) / "task_demo"
        target.mkdir(parents=True, exist_ok=True)
        (target / "a.txt").write_text("x", encoding="utf-8")

        assert scoped.get("/files/downloads/task_demo/a.txt").status_code == 401

        signed = sign_path("/files/downloads/task_demo/a.txt", "secret-token")
        response = scoped.get(signed)
        assert response.status_code == 200
        # 签名链接不能进缓存，也不能通过 Referer 带出去
        assert response.headers["cache-control"] == "private, no-store"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert scoped.get("/files/downloads/task_demo/a.txt?exp=1&sig=bad").status_code == 401

        # 脚本下载可以直接带 header
        assert (
            scoped.get(
                "/files/downloads/task_demo/a.txt", headers={"X-Auth-Token": "secret-token"}
            ).status_code
            == 200
        )


def test_signature_key_stays_stable_until_restart(tmp_settings, fake_factory) -> None:
    """改令牌但未重启时：产物链接继续用启动时的密钥签名，不会 401。"""
    from pathlib import Path

    from app.core.engine import BrowserAgentEngine
    from app.core.signing import sign_path
    from app.main import create_app

    tmp_settings.server.auth_token = "old-token"
    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    app = create_app(tmp_settings, engine=engine, enable_mcp=False)
    with TestClient(app) as scoped:
        target = Path(tmp_settings.downloads_dir) / "task_demo"
        target.mkdir(parents=True, exist_ok=True)
        (target / "a.txt").write_text("x", encoding="utf-8")

        result = engine.update_settings({"auth_token": "new-token"})
        assert "server.auth_token" not in result["applied"]
        assert any("重启" in item for item in result["requires_restart"])

        # 运行时仍是旧令牌：新生成的链接必须能直接打开
        files = engine.list_task_files("task_demo")
        assert scoped.get(files[0]["url"]).status_code == 200

        # 若错误地用新令牌签名，会被当前中间件拒绝
        stale = sign_path("/files/downloads/task_demo/a.txt", "new-token")
        assert scoped.get(stale).status_code == 401

        assert (
            scoped.get("/api/system/status", headers={"X-Auth-Token": "old-token"})
            .json()["auth"]["token_required"]
            is True
        )


def test_workflow_import_rejects_oversized(client, monkeypatch) -> None:
    import app.api.routes.workflows as workflow_routes

    monkeypatch.setattr(workflow_routes, "MAX_ARCHIVE_BYTES", 1024)
    resp = client.post(
        "/api/workflows/import",
        files={"file": ("big.zip", b"x" * 4096, "application/zip")},
    )
    assert resp.status_code == 400
    assert "限制" in resp.json()["error"]["message"]
