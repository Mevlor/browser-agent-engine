"""列表排序：最新创建（修改）的排最前面，而不是按 ID 首字母。"""

from __future__ import annotations

import os
import time

from app.core.engine import BrowserAgentEngine
from test_workflows import make_workflow

CODE = "def execute(tab, params, context):\n    return {'success': True}\n"


def _touch(path, ts: float) -> None:
    os.utime(path, (ts, ts))


def test_workflows_and_lib_sort_by_mtime_desc(tmp_settings, fake_factory) -> None:
    root = tmp_settings.workflows_dir
    make_workflow(root, "demo/aaa_old", workflow_id="demo/aaa_old", code=CODE, params={})
    make_workflow(root, "demo/zzz_new", workflow_id="demo/zzz_new", code=CODE, params={})

    now = time.time()
    _touch(root / "demo/aaa_old", now - 600)
    _touch(root / "demo/zzz_new", now)

    lib = root / "_lib"
    lib.mkdir(parents=True, exist_ok=True)
    (lib / "aaa.py").write_text("VALUE = 1\n", encoding="utf-8")
    (lib / "zzz.py").write_text("VALUE = 2\n", encoding="utf-8")
    _touch(lib / "aaa.py", now - 600)
    _touch(lib / "zzz.py", now)

    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    try:
        workflows = [item["id"] for item in engine.list_workflows()]
        modules = [item["name"] for item in engine.list_lib_modules()]
    finally:
        engine.shutdown()

    assert workflows[0] == "demo/zzz_new", "新建的 Workflow 应排在最前"
    assert modules[0] == "zzz.py", "新建的公共库模块应排在最前"
