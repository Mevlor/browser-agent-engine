"""Workflow 写入：创建、更新、快照回滚与并发保护。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.engine import BrowserAgentEngine
from app.utils.errors import (
    WorkflowConflict,
    WorkflowWriteDisabled,
    WorkflowWriteError,
)
from test_workflows import make_workflow

GOOD_CODE = """
def execute(tab, params, context):
    context.log("ok")
    return {"success": True}
"""

UPDATED_CODE = """
def execute(tab, params, context):
    context.log("v2")
    return {"success": True, "data": {"version": 2}}
"""


@pytest.fixture
def engine(tmp_settings):
    return BrowserAgentEngine(tmp_settings, auto_retry=False)


def seed(engine: BrowserAgentEngine, tmp_settings, code: str = GOOD_CODE) -> None:
    """建一个已有 Workflow 并立即重扫（registry 的自动重扫有 1 秒节流）。"""
    make_workflow(tmp_settings.workflows_dir, "demo/echo", workflow_id="demo/echo", code=code)
    engine.registry.scan_workflows()


def read_code(engine: BrowserAgentEngine, workflow_id: str) -> str:
    info = engine.registry.get_workflow(workflow_id)
    return (Path(info.path) / info.entry).read_text(encoding="utf-8")


# ---------------------------- 新建 ----------------------------
def test_create_workflow_persists_and_is_scanned(engine, tmp_settings) -> None:
    result = engine.create_workflow(
        "demo/created",
        name="新建示例",
        code=GOOD_CODE,
        params={"msg": {"type": "string", "default": "hi"}},
    )

    assert result["success"] is True
    assert result["validation"]["valid"] is True
    target = Path(tmp_settings.workflows_dir) / "demo" / "created"
    assert (target / "manifest.json").is_file()
    assert (target / "workflow.py").is_file()

    info = engine.registry.get_workflow("demo/created")
    assert info.valid is True
    assert info.params["msg"].default == "hi"
    assert result["digest"] == engine.get_workflow_source("demo/created")["digest"]


def test_create_workflow_rejects_duplicate(engine, tmp_settings) -> None:
    seed(engine, tmp_settings)

    with pytest.raises(WorkflowWriteError):
        engine.create_workflow("demo/echo", name="重复", code=GOOD_CODE)


def test_create_workflow_rejects_syntax_error(engine, tmp_settings) -> None:
    with pytest.raises(WorkflowWriteError):
        engine.create_workflow("demo/broken", name="坏代码", code="def execute(:\n")

    assert not (Path(tmp_settings.workflows_dir) / "demo" / "broken").exists()
    assert not list((Path(tmp_settings.workflows_dir) / ".staging").glob("*"))


def test_create_workflow_cleans_up_when_validation_fails(engine, tmp_settings) -> None:
    """参数默认值与类型不符：落盘后会被 registry 判为非法，必须撤销。"""
    with pytest.raises(WorkflowWriteError):
        engine.create_workflow(
            "demo/bad_default",
            name="非法默认值",
            code=GOOD_CODE,
            params={"count": {"type": "integer", "default": "not-a-number"}},
        )

    assert not (Path(tmp_settings.workflows_dir) / "demo" / "bad_default").exists()
    assert "demo/bad_default" not in {item.id for item in engine.registry.list_workflows()}


# ---------------------------- 更新 ----------------------------
def test_update_workflow_writes_snapshot_and_new_code(engine, tmp_settings) -> None:
    seed(engine, tmp_settings)
    before = engine.get_workflow_source("demo/echo")["digest"]

    result = engine.update_workflow(
        "demo/echo", code=UPDATED_CODE, note="改成 v2", expected_sha256=before
    )

    assert result["success"] is True
    assert "code" in result["changed"]
    assert result["diff"]["added"] > 0
    assert result["snapshot"]
    assert "v2" in read_code(engine, "demo/echo")
    assert result["digest"] != before

    history = engine.list_workflow_history("demo/echo")
    assert history[0]["snapshot"] == result["snapshot"]
    assert history[0]["note"] == "改成 v2"


def test_update_workflow_restores_when_validation_fails(engine, tmp_settings) -> None:
    seed(engine, tmp_settings)
    original = read_code(engine, "demo/echo")

    with pytest.raises(WorkflowWriteError):
        engine.update_workflow("demo/echo", manifest={"entry": "missing.py"})

    assert read_code(engine, "demo/echo") == original
    assert json.loads(
        (Path(engine.registry.get_workflow("demo/echo").path) / "manifest.json").read_text(
            encoding="utf-8"
        )
    )["entry"] == "workflow.py"


def test_update_workflow_rejects_stale_digest(engine, tmp_settings) -> None:
    seed(engine, tmp_settings)
    original = read_code(engine, "demo/echo")

    with pytest.raises(WorkflowConflict):
        engine.update_workflow("demo/echo", code=UPDATED_CODE, expected_sha256="stale")

    assert read_code(engine, "demo/echo") == original


# ---------------------------- 回滚 ----------------------------
def test_rollback_restores_snapshot(engine, tmp_settings) -> None:
    seed(engine, tmp_settings)
    original = read_code(engine, "demo/echo")
    updated = engine.update_workflow("demo/echo", code=UPDATED_CODE)
    assert "v2" in read_code(engine, "demo/echo")

    result = engine.rollback_workflow("demo/echo", updated["snapshot"])

    assert result["success"] is True
    assert read_code(engine, "demo/echo") == original
    # 回滚前也会留一份备份
    history = engine.list_workflow_history("demo/echo")
    assert any(item["source"] == "rollback-backup" for item in history)


def test_rollback_rejects_unknown_snapshot(engine, tmp_settings) -> None:
    seed(engine, tmp_settings)

    with pytest.raises(WorkflowWriteError):
        engine.rollback_workflow("demo/echo", "../escape")


def test_history_ignores_snapshot_manifests(engine, tmp_settings) -> None:
    """快照里的 manifest.json 不能被当成新 Workflow 扫进来。"""
    seed(engine, tmp_settings)
    engine.update_workflow("demo/echo", code=UPDATED_CODE)

    ids = {item.id for item in engine.registry.list_workflows()}
    assert ids == {"demo/echo"}


# ---------------------------- 指纹与快照清理 ----------------------------
def test_digest_is_full_sha256(engine, tmp_settings) -> None:
    seed(engine, tmp_settings)
    assert len(engine.get_workflow_source("demo/echo")["digest"]) == 64


def test_digest_covers_readme_change(engine, tmp_settings) -> None:
    """只改 README 也必须改变指纹，否则并发保护会漏掉这类修改。"""
    seed(engine, tmp_settings)
    before = engine.get_workflow_source("demo/echo")["digest"]

    engine.update_workflow("demo/echo", readme="# 说明\n改了一行\n")

    after = engine.get_workflow_source("demo/echo")["digest"]
    assert after != before
    with pytest.raises(WorkflowConflict):
        engine.update_workflow("demo/echo", code=UPDATED_CODE, expected_sha256=before)


def test_snapshot_prunes_old_entries(engine, tmp_settings, monkeypatch) -> None:
    import app.managers.workflow_editor as editor

    monkeypatch.setattr(editor, "DEFAULT_HISTORY_KEEP", 3)
    seed(engine, tmp_settings)

    history_root = Path(tmp_settings.workflows_dir) / ".history"
    base = history_root / "demo__echo"
    for index in range(5):
        entry = base / f"20260101-00000{index}-000"
        entry.mkdir(parents=True, exist_ok=True)
        (entry / "meta.json").write_text("{}", encoding="utf-8")
        (entry / "workflow.py").write_text("x", encoding="utf-8")

    engine.update_workflow("demo/echo", code=UPDATED_CODE)

    remaining = [path for path in base.iterdir() if path.is_dir()]
    assert len(remaining) == 3
    assert any(path.name > "20260101" for path in remaining)


def test_rollback_restores_previous_state_on_restore_error(
    engine, tmp_settings, monkeypatch
) -> None:
    """回滚中途磁盘出错时，要把回滚前状态恢复回来，而不是停在半新半旧。"""
    import app.core.engine as engine_module

    seed(engine, tmp_settings)
    updated = engine.update_workflow("demo/echo", code=UPDATED_CODE)
    assert "v2" in read_code(engine, "demo/echo")

    real_restore = engine_module.restore
    calls = {"count": 0}

    def flaky(source, root):
        calls["count"] += 1
        if calls["count"] == 1:
            raise OSError("模拟磁盘错误")
        return real_restore(source, root)

    monkeypatch.setattr(engine_module, "restore", flaky)

    with pytest.raises(WorkflowWriteError):
        engine.rollback_workflow("demo/echo", updated["snapshot"])

    assert "v2" in read_code(engine, "demo/echo")
    assert calls["count"] == 2  # 第一次还原失败 → 第二次恢复回滚前备份


def test_snapshot_names_do_not_collide_when_clock_is_frozen(
    engine, tmp_settings, monkeypatch
) -> None:
    """同一毫秒连续建快照也不能撞目录。"""
    from datetime import datetime as real_datetime
    from types import SimpleNamespace

    import app.managers.workflow_editor as editor

    frozen = real_datetime(2026, 1, 1, 0, 0, 0, 0)
    monkeypatch.setattr(editor, "datetime", SimpleNamespace(now=lambda: frozen))
    seed(engine, tmp_settings)

    info = engine.registry.get_workflow("demo/echo")
    root = Path(info.path)
    history_root = Path(tmp_settings.workflows_dir) / ".history"

    first = editor.snapshot(history_root, "demo/echo", root, note="a", source="test")
    second = editor.snapshot(history_root, "demo/echo", root, note="b", source="test")

    assert first != second
    assert (history_root / "demo__echo" / first).is_dir()
    assert (history_root / "demo__echo" / second).is_dir()


# ---------------------------- 写权限 ----------------------------
def test_write_disabled_blocks_mutations(engine, tmp_settings) -> None:
    seed(engine, tmp_settings)
    tmp_settings.workflow.write_enabled = False

    with pytest.raises(WorkflowWriteDisabled):
        engine.create_workflow("demo/new", name="x", code=GOOD_CODE)
    with pytest.raises(WorkflowWriteDisabled):
        engine.update_workflow("demo/echo", code=UPDATED_CODE)
    with pytest.raises(WorkflowWriteDisabled):
        engine.rollback_workflow("demo/echo", "any")

    # 读能力不受影响
    assert engine.get_workflow_source("demo/echo")["id"] == "demo/echo"
