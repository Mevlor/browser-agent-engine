"""公共库被引用统计：为「改这个模块会影响哪些流程」提供依据。"""

from __future__ import annotations

from app.core.engine import BrowserAgentEngine
from test_workflows import make_workflow

CODE = '''from _lib.helpers import ping


def execute(tab, params, context):
    return {"success": True, "message": ping()}
'''


def test_lib_module_reports_workflow_references(tmp_settings, fake_factory) -> None:
    lib_dir = tmp_settings.workflows_dir / "_lib"
    lib_dir.mkdir(parents=True, exist_ok=True)
    (lib_dir / "helpers.py").write_text("def ping():\n    return 'pong'\n", encoding="utf-8")
    (lib_dir / "unused.py").write_text("VALUE = 1\n", encoding="utf-8")

    make_workflow(tmp_settings.workflows_dir, "demo/uses_lib", workflow_id="demo/uses_lib", code=CODE, params={})

    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    try:
        items = {item["name"]: item for item in engine.list_lib_modules()}
    finally:
        engine.shutdown()

    assert items["helpers.py"]["ref_count"] == 1
    assert items["helpers.py"]["used_by"] == ["demo/uses_lib"]
    # tooltip 用「名称（ID）」，名称取自 manifest 的 name 字段
    assert items["helpers.py"]["used_by_labels"][0].endswith("（demo/uses_lib）")
    assert items["helpers.py"]["references"][0]["id"] == "demo/uses_lib"
    # tooltip 用「名称（ID）」，名称取自 manifest 的 name 字段
    assert items["helpers.py"]["used_by_labels"][0].endswith("（demo/uses_lib）")
    assert items["unused.py"]["ref_count"] == 0
    assert items["unused.py"]["used_by"] == []
