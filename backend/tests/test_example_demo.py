"""示例 Workflow / 公共库 / 计划脚本的守护测试。

目的：examples/complete_demo 是给人和 AI 抄的模板，一旦 manifest 校验不过、
参数类型缺失或 lib 无法导入，这里会先失败，避免"文档里的示例其实跑不起来"。
"""

from __future__ import annotations

import importlib
import importlib.util
import json

from app.managers.workflow_registry import WorkflowRegistry
from app.utils.paths import PROJECT_ROOT

DEMO_DIR = PROJECT_ROOT / "workflows" / "examples" / "complete_demo"


def test_complete_demo_passes_registry_validation(tmp_settings) -> None:
    # 指向仓库真实 workflows 目录（其余路径仍走临时目录）
    tmp_settings.storage.workflows = str(PROJECT_ROOT / "workflows")
    registry = WorkflowRegistry(tmp_settings)
    infos = {info.id: info for info in registry.scan_workflows()}
    info = infos.get("examples/complete_demo")
    assert info is not None, "示例 Workflow 未被扫描到"
    assert info.valid, info.error


def test_complete_demo_covers_all_param_types() -> None:
    manifest = json.loads((DEMO_DIR / "manifest.json").read_text(encoding="utf-8"))
    types = {spec["type"] for spec in manifest["params"].values()}
    assert {"string", "integer", "number", "boolean", "array", "object"} <= types


def test_complete_demo_lib_is_importable(monkeypatch) -> None:
    monkeypatch.syspath_prepend(str(PROJECT_ROOT / "workflows"))
    module = importlib.import_module("_lib.demo_helpers")
    for name in ("read_table", "save_json", "try_credentials", "retry", "dismiss_popups"):
        assert callable(getattr(module, name))


def test_schedule_script_coerces_cli_params() -> None:
    path = PROJECT_ROOT / "scripts" / "create_demo_schedule.py"
    spec = importlib.util.spec_from_file_location("create_demo_schedule", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module._coerce({"a": "true", "b": "3", "c": "x", "d": '["t"]'}) == {
        "a": True,
        "b": 3,
        "c": "x",
        "d": ["t"],
    }
