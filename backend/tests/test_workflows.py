from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.executor.drission_executor import DrissionExecutor
from app.managers.workflow_registry import WorkflowRegistry
from app.utils.errors import (
    WorkflowDisabled,
    WorkflowInvalid,
    WorkflowLoadError,
    WorkflowNotFound,
    WorkflowParamError,
)
from helpers import make_profile

DEFAULT_CODE = """
def execute(tab, params, context):
    tab.get(params.get("url", "about:blank"))
    return {"success": True, "url": tab.url, "profile": context.profile_id}
"""


def make_workflow(
    root: Path,
    folder: str,
    *,
    workflow_id: str | None = None,
    version: str = "1.0.0",
    params: dict | None = None,
    code: str | None = None,
    manifest_extra: dict | None = None,
    readme: str | None = None,
) -> Path:
    directory = root / folder
    directory.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": workflow_id or folder,
        "name": folder,
        "version": version,
        "entry": "workflow.py",
        "function": "execute",
        "params": params or {},
    }
    manifest.update(manifest_extra or {})
    (directory / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    (directory / "workflow.py").write_text(code or DEFAULT_CODE, encoding="utf-8")
    if readme is not None:
        (directory / "README.md").write_text(readme, encoding="utf-8")
    return directory


@pytest.fixture
def registry(tmp_settings) -> WorkflowRegistry:
    return WorkflowRegistry(tmp_settings)


def test_scan_discovers_workflows(tmp_settings, registry) -> None:
    root = tmp_settings.workflows_dir
    make_workflow(root, "ecommerce/export_orders", workflow_id="ecommerce/export_orders")
    make_workflow(root, "social/publish_post", workflow_id="social/publish_post")

    infos = registry.scan_workflows()
    assert [i.id for i in infos] == ["ecommerce/export_orders", "social/publish_post"]
    assert {i.category for i in infos} == {"ecommerce", "social"}
    assert all(i.valid and i.enabled for i in infos)
    assert registry.list_errors() == []


def test_manifest_json_error_is_reported(tmp_settings, registry) -> None:
    root = tmp_settings.workflows_dir
    bad = root / "broken"
    bad.mkdir(parents=True)
    (bad / "manifest.json").write_text("{not json", encoding="utf-8")

    assert registry.scan_workflows() == []
    assert any("manifest 解析失败" in e or "broken" in e for e in registry.list_errors())


def test_missing_entry_marks_invalid(tmp_settings, registry) -> None:
    root = tmp_settings.workflows_dir
    directory = make_workflow(root, "ecommerce/no_entry", workflow_id="ecommerce/no_entry")
    (directory / "workflow.py").unlink()

    registry.scan_workflows()
    infos = registry.list_workflows()
    assert len(infos) == 1
    assert infos[0].valid is False
    assert "入口文件不存在" in (infos[0].error or "")

    result = registry.validate_workflow("ecommerce/no_entry")
    assert result.valid is False
    assert any("入口文件不存在" in e for e in result.errors)

    with pytest.raises(WorkflowInvalid):
        registry.resolve_runnable("ecommerce/no_entry")


def test_entry_path_traversal_rejected(tmp_settings, registry) -> None:
    root = tmp_settings.workflows_dir
    make_workflow(root, "evil", manifest_extra={"entry": "../outside.py"})
    registry.scan_workflows()
    assert registry.list_workflows() == []
    assert registry.list_errors()


def test_duplicate_id_version_keeps_first(tmp_settings, registry) -> None:
    root = tmp_settings.workflows_dir
    make_workflow(root, "a/dup", workflow_id="dup/workflow")
    make_workflow(root, "b/dup", workflow_id="dup/workflow")

    registry.scan_workflows()
    infos = registry.list_workflows()
    assert len(infos) == 1
    assert any("重复" in e for e in registry.list_errors())


def test_version_selection(tmp_settings, registry) -> None:
    root = tmp_settings.workflows_dir
    make_workflow(root, "export_v1", workflow_id="ecommerce/export", version="1.0.0")
    make_workflow(root, "export_v2", workflow_id="ecommerce/export", version="2.1.0")

    registry.scan_workflows()
    latest = registry.get_workflow("ecommerce/export")
    assert latest.version == "2.1.0"
    assert registry.get_workflow("ecommerce/export", "1.0.0").version == "1.0.0"
    assert [i.version for i in registry.list_workflows()] == ["1.0.0", "2.1.0"]

    with pytest.raises(WorkflowNotFound):
        registry.get_workflow("ecommerce/export", "9.9.9")


def test_param_validation_defaults_and_types(tmp_settings, registry) -> None:
    root = tmp_settings.workflows_dir
    make_workflow(
        root,
        "ecommerce/params",
        params={
            "url": {"type": "string", "required": True},
            "days": {"type": "integer", "default": 7},
            "ratio": {"type": "number"},
            "dry_run": {"type": "boolean", "default": True},
            "mode": {"type": "string", "choices": ["fast", "safe"]},
            "tags": {"type": "array"},
        },
    )

    registry.scan_workflows()
    validated = registry.validate_params("ecommerce/params", {"url": "http://x", "days": 3})
    assert validated["url"] == "http://x"
    assert validated["days"] == 3
    assert validated["dry_run"] is True
    assert validated["ratio"] is None
    assert validated["mode"] is None

    # 严格模式：字符串数字不再被静默转换，必须由调用方给出正确类型
    with pytest.raises(WorkflowParamError) as exc:
        registry.validate_params("ecommerce/params", {"url": "http://x", "days": "3"})
    assert any(e["field"] == "days" for e in exc.value.errors)

    with pytest.raises(WorkflowParamError) as exc:
        registry.validate_params("ecommerce/params", {"url": "http://x", "dry_run": "true"})
    assert any(e["field"] == "dry_run" for e in exc.value.errors)

    with pytest.raises(WorkflowParamError) as exc:
        registry.validate_params("ecommerce/params", {"days": 1})
    assert any(e["field"] == "url" for e in exc.value.errors)

    with pytest.raises(WorkflowParamError) as exc:
        registry.validate_params("ecommerce/params", {"url": "http://x", "typo": 1})
    assert any(e["field"] == "typo" for e in exc.value.errors)

    with pytest.raises(WorkflowParamError) as exc:
        registry.validate_params("ecommerce/params", {"url": "http://x", "mode": "turbo"})
    assert any(e["field"] == "mode" for e in exc.value.errors)

    with pytest.raises(WorkflowParamError):
        registry.validate_params("ecommerce/params", {"url": "http://x", "days": "abc"})


def test_enable_disable_persists(tmp_settings, registry) -> None:
    root = tmp_settings.workflows_dir
    make_workflow(root, "ecommerce/toggle", workflow_id="ecommerce/toggle")

    registry.scan_workflows()
    disabled = registry.set_enabled("ecommerce/toggle", False)
    assert disabled.enabled is False
    with pytest.raises(WorkflowDisabled):
        registry.resolve_runnable("ecommerce/toggle")

    reopened = WorkflowRegistry(tmp_settings)
    assert reopened.get_workflow("ecommerce/toggle").enabled is False

    reopened.set_enabled("ecommerce/toggle", True)
    assert reopened.resolve_runnable("ecommerce/toggle").info.enabled is True


def test_rescan_removes_deleted_workflow(tmp_settings, registry) -> None:
    root = tmp_settings.workflows_dir
    directory = make_workflow(root, "ecommerce/gone", workflow_id="ecommerce/gone")
    registry.scan_workflows()
    assert len(registry.list_workflows()) == 1

    import shutil

    shutil.rmtree(directory)
    assert registry.scan_workflows() == []
    assert WorkflowRegistry(tmp_settings).list_workflows() == []


def test_dynamic_load_supports_sibling_module(tmp_settings, registry) -> None:
    root = tmp_settings.workflows_dir
    directory = make_workflow(root, "ecommerce/helper")
    (directory / "helper.py").write_text("VALUE = 42\n", encoding="utf-8")
    (directory / "workflow.py").write_text(
        "from helper import VALUE\n\n"
        "def execute(tab, params, context):\n"
        "    return {'success': True, 'value': VALUE}\n",
        encoding="utf-8",
    )

    registry.scan_workflows()
    runnable = registry.resolve_runnable("ecommerce/helper")
    assert runnable.callable.__name__ == "execute"

    import sys

    assert all("ecommerce/helper" not in p for p in sys.path if p)


# ---------------------------- _lib 公共步骤库 ----------------------------
def test_lib_shared_module_is_importable(tmp_settings, registry) -> None:
    root = tmp_settings.workflows_dir
    lib = root / "_lib"
    lib.mkdir(parents=True)
    (lib / "greet.py").write_text("def shout():\n    return 'hi'\n", encoding="utf-8")
    directory = make_workflow(root, "demo/uses_lib", workflow_id="demo/uses_lib")
    (directory / "workflow.py").write_text(
        "from _lib.greet import shout\n\n"
        "def execute(tab, params, context):\n"
        "    return {'success': True, 'v': shout()}\n",
        encoding="utf-8",
    )

    registry.scan_workflows()
    runnable = registry.resolve_runnable("demo/uses_lib")
    assert runnable.callable(None, {}, None)["v"] == "hi"

    import sys

    # 隔离约定不变：workflow 目录与仓库根都不留在 sys.path
    assert all(str(root) != p for p in sys.path)
    assert all("demo/uses_lib" not in p for p in sys.path if p)


def test_lib_dir_is_not_registered_as_workflow(tmp_settings, registry) -> None:
    root = tmp_settings.workflows_dir
    lib = root / "_lib"
    lib.mkdir(parents=True)
    (lib / "greet.py").write_text("X = 1\n", encoding="utf-8")
    (lib / "manifest.json").write_text("{}", encoding="utf-8")  # 误放也不注册
    make_workflow(root, "demo/only", workflow_id="demo/only")

    registry.scan_workflows()
    assert [item.id for item in registry.list_workflows()] == ["demo/only"]


def test_lib_module_change_reloads_dependent_workflows(tmp_settings, pm) -> None:
    import os
    import time

    root = tmp_settings.workflows_dir
    lib = root / "_lib"
    lib.mkdir(parents=True)
    greet = lib / "greet.py"
    greet.write_text("def shout():\n    return 'v1'\n", encoding="utf-8")
    directory = make_workflow(root, "demo/lib_hot", workflow_id="demo/lib_hot")
    (directory / "workflow.py").write_text(
        "from _lib.greet import shout\n\n"
        "def execute(tab, params, context):\n"
        "    return {'success': True, 'v': shout()}\n",
        encoding="utf-8",
    )
    registry = WorkflowRegistry(tmp_settings)
    executor = DrissionExecutor(pm, tmp_settings, registry=registry, lock_timeout=5)
    make_profile(pm, "account_a", 29701)

    assert executor.execute("account_a", "demo/lib_hot", {})["v"] == "v1"

    greet.write_text("def shout():\n    return 'v2'\n", encoding="utf-8")
    future = time.time() + 2
    os.utime(greet, (future, future))

    assert executor.execute("account_a", "demo/lib_hot", {})["v"] == "v2"


def test_lib_change_with_older_mtime_still_reloads(tmp_settings, pm, monkeypatch) -> None:
    """指纹不能只看最大 mtime：改动文件时间戳比别的文件旧时也必须触发重载。

    场景：备份还原 / cp -p / 跨机同步会把 mtime 覆盖成旧值。
    同时强制写字节码：等长改写 + 旧 mtime 会让旧 .pyc 被误判有效（本机默认不写 pyc，CI 写）。
    """
    import os
    import sys
    import time

    monkeypatch.setattr(sys, "dont_write_bytecode", False)

    root = tmp_settings.workflows_dir
    lib = root / "_lib"
    lib.mkdir(parents=True)
    greet = lib / "greet.py"
    other = lib / "other.py"
    past = time.time() - 3600

    greet.write_text("def shout():\n    return 'v1'\n", encoding="utf-8")
    os.utime(greet, (past, past))  # greet 时间戳旧
    other.write_text("VALUE = 1\n", encoding="utf-8")  # other 时间戳最新

    directory = make_workflow(root, "demo/lib_old_mtime", workflow_id="demo/lib_old_mtime")
    (directory / "workflow.py").write_text(
        "from _lib.greet import shout\n\n"
        "def execute(tab, params, context):\n"
        "    return {'success': True, 'v': shout()}\n",
        encoding="utf-8",
    )
    registry = WorkflowRegistry(tmp_settings)
    executor = DrissionExecutor(pm, tmp_settings, registry=registry, lock_timeout=5)
    make_profile(pm, "account_a", 29701)

    assert executor.execute("account_a", "demo/lib_old_mtime", {})["v"] == "v1"

    # 改 greet，但时间戳仍压回旧值——最大 mtime 指纹会漏掉这个改动
    greet.write_text("def shout():\n    return 'v2'\n", encoding="utf-8")
    os.utime(greet, (past, past))

    assert executor.execute("account_a", "demo/lib_old_mtime", {})["v"] == "v2"


def test_load_error_for_broken_syntax(tmp_settings, registry) -> None:
    root = tmp_settings.workflows_dir
    make_workflow(root, "ecommerce/broken", code="def execute(:\n    pass\n")
    registry.scan_workflows()

    with pytest.raises(WorkflowLoadError):
        registry.resolve_runnable("ecommerce/broken")


def test_readme_read(tmp_settings, registry) -> None:
    root = tmp_settings.workflows_dir
    make_workflow(root, "ecommerce/doc", readme="# 说明\n示例")
    registry.scan_workflows()
    assert registry.read_readme("ecommerce/doc").startswith("# 说明")
    make_workflow(root, "ecommerce/nodoc")
    registry.scan_workflows()
    assert registry.read_readme("ecommerce/nodoc") is None


def test_executor_runs_workflow_by_id_on_two_profiles(pm, tmp_settings) -> None:
    root = tmp_settings.workflows_dir
    make_workflow(
        root,
        "ecommerce/by_id",
        params={"url": {"type": "string", "required": True}},
    )
    registry = WorkflowRegistry(tmp_settings)
    executor = DrissionExecutor(pm, tmp_settings, registry=registry, lock_timeout=5)

    make_profile(pm, "account_a", 29601)
    make_profile(pm, "account_b", 29602)

    result_a = executor.execute("account_a", "ecommerce/by_id", {"url": "https://a.test"})
    result_b = executor.execute("account_b", "ecommerce/by_id", {"url": "https://b.test"})

    assert result_a["profile"] == "account_a"
    assert result_b["profile"] == "account_b"
    assert result_a["url"] == "https://a.test"
    assert result_b["url"] == "https://b.test"


def test_executor_applies_param_validation_and_defaults(pm, tmp_settings) -> None:
    root = tmp_settings.workflows_dir
    make_workflow(root, "ecommerce/echo", params={"flag": {"type": "boolean", "default": True}})
    registry = WorkflowRegistry(tmp_settings)
    executor = DrissionExecutor(pm, tmp_settings, registry=registry, lock_timeout=5)
    make_profile(pm, "account_a", 29601)

    ctx = executor.create_context("t_echo", "account_a", {})
    result = executor.execute("account_a", "ecommerce/echo", {}, context=ctx)

    assert ctx.workflow_id == "ecommerce/echo"
    assert result["success"] is True
    with pytest.raises(WorkflowParamError):
        executor.execute("account_a", "ecommerce/echo", {"unknown": 1})


def test_executor_requires_registry_for_workflow_id(pm, tmp_settings) -> None:
    executor = DrissionExecutor(pm, tmp_settings, lock_timeout=5)
    make_profile(pm, "account_a", 29601)
    with pytest.raises(WorkflowLoadError):
        executor.execute("account_a", "ecommerce/whatever", {})


# ---------------------------- 热加载 ----------------------------
def test_manifest_change_triggers_auto_reload(tmp_settings, registry) -> None:
    root = tmp_settings.workflows_dir
    directory = make_workflow(root, "demo/hot", workflow_id="demo/hot", params={})
    registry.scan_workflows()
    assert "note" not in registry.get_workflow("demo/hot").params

    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    manifest["params"]["note"] = {"type": "string", "default": "x"}
    (directory / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    registry._last_signature_check = 0.0  # 绕过 1 秒节流，模拟时间已过
    assert "note" in registry.get_workflow("demo/hot").params


def test_new_workflow_dir_detected_without_restart(tmp_settings, registry) -> None:
    registry.scan_workflows()
    make_workflow(tmp_settings.workflows_dir, "demo/added", workflow_id="demo/added")

    registry._last_signature_check = 0.0
    assert "demo/added" in {item.id for item in registry.list_workflows()}


def test_entry_code_hot_reload(tmp_settings, pm) -> None:
    import os
    import time

    make_workflow(
        tmp_settings.workflows_dir,
        "demo/code",
        workflow_id="demo/code",
        code="def execute(tab, params, context):\n    return {'success': True, 'v': 1}\n",
    )
    registry = WorkflowRegistry(tmp_settings)
    executor = DrissionExecutor(pm, tmp_settings, registry=registry, lock_timeout=5)
    make_profile(pm, "account_a", 29701)

    assert executor.execute("account_a", "demo/code", {})["v"] == 1

    path = tmp_settings.workflows_dir / "demo/code/workflow.py"
    path.write_text(
        "def execute(tab, params, context):\n    return {'success': True, 'v': 2}\n", encoding="utf-8"
    )
    future = time.time() + 2
    os.utime(path, (future, future))

    assert executor.execute("account_a", "demo/code", {})["v"] == 2


def test_helper_module_hot_reload(tmp_settings, pm) -> None:
    import os
    import time

    directory = make_workflow(tmp_settings.workflows_dir, "demo/helper_hot", workflow_id="demo/helper_hot")
    (directory / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")
    (directory / "workflow.py").write_text(
        "from helper import VALUE\n\ndef execute(tab, params, context):\n    return {'success': True, 'v': VALUE}\n",
        encoding="utf-8",
    )
    registry = WorkflowRegistry(tmp_settings)
    executor = DrissionExecutor(pm, tmp_settings, registry=registry, lock_timeout=5)
    make_profile(pm, "account_a", 29701)

    assert executor.execute("account_a", "demo/helper_hot", {})["v"] == 1

    entry = directory / "workflow.py"
    entry_mtime = entry.stat().st_mtime_ns
    helper = directory / "helper.py"
    helper.write_text("VALUE = 2\n", encoding="utf-8")
    future = time.time() + 2
    os.utime(helper, (future, future))
    # 关键：只改 helper，入口文件保持原样
    assert entry.stat().st_mtime_ns == entry_mtime

    assert executor.execute("account_a", "demo/helper_hot", {})["v"] == 2


# ---------------------------- 参数内容约束与严格类型 ----------------------------
def test_required_string_rejects_blank(tmp_settings, registry) -> None:
    root = tmp_settings.workflows_dir
    make_workflow(
        root,
        "demo/blank",
        params={
            "keyword": {"type": "string", "required": True},
            "note": {"type": "string", "required": True, "allow_blank": True},
            "code": {"type": "string", "required": True, "min_length": 3, "max_length": 6},
            "url": {"type": "string", "required": True, "pattern": r"^https?://"},
            "tags": {"type": "array", "required": True, "min_length": 1, "max_length": 2},
        },
    )
    registry.scan_workflows()

    base = {"keyword": "x", "note": "", "code": "abc", "url": "http://x", "tags": ["a"]}
    validated = registry.validate_params("demo/blank", base)
    assert validated["note"] == ""  # allow_blank 明确允许空串

    bad_cases = [
        {"keyword": ""},
        {"keyword": "   "},
        {"code": "ab"},
        {"code": "abcdefg"},
        {"url": "ftp://x"},
        {"tags": []},
        {"tags": ["a", "b", "c"]},
    ]
    for patch in bad_cases:
        with pytest.raises(WorkflowParamError) as exc:
            registry.validate_params("demo/blank", {**base, **patch})
        assert exc.value.errors, patch


def test_manifest_default_must_match_type(tmp_settings, registry) -> None:
    root = tmp_settings.workflows_dir
    make_workflow(root, "demo/bad_default", params={"days": {"type": "integer", "default": "7"}})
    registry.scan_workflows()

    info = registry.get_workflow("demo/bad_default")
    assert info.valid is False
    result = registry.validate_workflow("demo/bad_default")
    assert any("default" in message for message in result.errors)


# ---------------------------- 重试语义 / 导航失败 / 指标与设置 ----------------------------
def test_wait_workflow_fails_on_unreachable_url(tmp_settings, pm) -> None:
    """导航失败必须报错，不能静默成功（DrissionPage 的 get 返回 False）。"""
    from app.core.config import PROJECT_ROOT
    from app.utils.errors import WorkflowExecutionError

    registry = WorkflowRegistry(tmp_settings, workflows_root=PROJECT_ROOT / "workflows")
    executor = DrissionExecutor(pm, tmp_settings, registry=registry, lock_timeout=5)
    make_profile(pm, "account_a", 29701)

    with pytest.raises(WorkflowExecutionError) as exc:
        executor.execute("account_a", "utility/wait", {"seconds": 0, "url": "http://invalid.invalid"})
    assert "打开失败" in str(exc.value)


# ---------------------------- 参数数值范围 ----------------------------
def test_numeric_bounds(tmp_settings, registry) -> None:
    make_workflow(
        tmp_settings.workflows_dir,
        "demo/bounds",
        params={
            "count": {"type": "integer", "required": True, "minimum": 1, "maximum": 5},
            "ratio": {"type": "number", "minimum": 0, "maximum": 1},
        },
    )
    registry.scan_workflows()

    ok = registry.validate_params("demo/bounds", {"count": 3, "ratio": 0.5})
    assert ok["count"] == 3 and ok["ratio"] == 0.5

    for patch in ({"count": 0}, {"count": 6}, {"ratio": 1.5}):
        with pytest.raises(WorkflowParamError):
            registry.validate_params("demo/bounds", {"count": 3, **patch})


def test_numeric_bounds_rejected_on_non_numeric_type(tmp_settings) -> None:
    from pydantic import ValidationError

    from app.models.workflow import ParamSpec

    with pytest.raises(ValidationError):
        ParamSpec(type="string", minimum=1)
