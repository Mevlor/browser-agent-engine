from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.executor.drission_executor import DrissionExecutor
from app.utils.errors import TaskCancelled, WorkflowExecutionError
from helpers import make_profile


@pytest.fixture
def executor(pm, tmp_settings) -> DrissionExecutor:
    return DrissionExecutor(pm, tmp_settings, lock_timeout=5)


def test_execute_success(pm, executor, tmp_settings) -> None:
    make_profile(pm, "account_a", 9501)
    ctx = executor.create_context("task_1", "account_a", {"url": "https://example.test"}, "demo/visit")

    def workflow(tab, params, context):
        tab.get(params["url"])
        context.log("visited")
        return {"success": True, "url": tab.url, "title": tab.title}

    result = executor.execute("account_a", workflow, {"url": "https://example.test"}, context=ctx)
    assert result["success"] is True
    assert result["url"] == "https://example.test"
    assert result["title"] == "title:https://example.test"
    assert ctx.download_dir.is_dir()
    assert any("任务完成" in line for line in ctx.log_lines)
    # 任务 Tab 结束后应被关闭
    assert all(tab.closed for tab in pm._sessions["account_a"].browser.tabs) or not pm._sessions[
        "account_a"
    ].browser.tabs


def test_context_carries_profile_name(pm, executor) -> None:
    """Workflow 通过 context 能拿到 Profile 显示名（供日志/产物命名）。"""
    make_profile(pm, "account_a", 9501, name="店铺A主账号")
    ctx = executor.create_context("task_name", "account_a", {}, "demo/x")
    assert ctx.profile_id == "account_a"
    assert ctx.profile_name == "店铺A主账号"

    # Profile 不存在时不应拦住任务创建，名称为空串
    missing = executor.create_context("task_missing", "no_such_profile", {}, "demo/x")
    assert missing.profile_name == ""


def test_workflow_print_goes_to_task_log(pm, executor) -> None:
    """Workflow 里的 print 应进任务日志，而不是丢在服务端 stdout。"""
    make_profile(pm, "account_a", 9501)

    def workflow(tab, params, context):
        print("导出开始", params["n"])
        print("共", params["n"], "行", sep=" ")
        context.log("context 也照常可用")
        return {"success": True}

    ctx = executor.create_context("task_print", "account_a", {"n": 12}, "demo/print")
    executor.execute("account_a", workflow, {"n": 12}, context=ctx)
    assert any("导出开始 12" in line for line in ctx.log_lines)
    assert any("共 12 行" in line for line in ctx.log_lines)
    assert any("context 也照常可用" in line for line in ctx.log_lines)


def test_print_with_file_kwarg_writes_file_not_log(pm, executor, tmp_path) -> None:
    """print(x, file=f) 必须真的写文件，不能被静默改成任务日志。"""
    make_profile(pm, "account_a", 29603)
    target = tmp_path / "out.txt"

    def workflow(tab, params, context):
        with open(target, "w", encoding="utf-8") as handle:
            print("写进文件", file=handle)
        return {"success": True}

    ctx = executor.create_context("task_print_file", "account_a", {}, "demo/print_file")
    executor.execute("account_a", workflow, {}, context=ctx)
    assert target.read_text(encoding="utf-8").strip() == "写进文件"
    assert all("写进文件" not in line for line in ctx.log_lines)


def test_print_outside_workflow_still_goes_to_stdout(pm, executor, capsys) -> None:
    """未绑定任务的线程（服务自身 / pytest）print 行为不变。"""
    make_profile(pm, "account_a", 9501)
    ctx = executor.create_context("task_outside", "account_a", {}, "demo/outside")

    print("outside-call")
    assert "outside-call" in capsys.readouterr().out
    assert all("outside-call" not in line for line in ctx.log_lines)


def test_print_binding_is_thread_local() -> None:
    """print 归属按线程隔离：别的线程的 print 不能串进当前任务的日志。"""
    import threading

    from app.executor.print_route import bind, unbind

    captured: list[str] = []
    bind(captured.append)
    try:
        worker = threading.Thread(target=lambda: print("from-worker"))
        worker.start()
        worker.join()
    finally:
        unbind()
    assert captured == []


def test_non_dict_result_is_wrapped(pm, executor) -> None:
    make_profile(pm, "account_a", 9501)

    def workflow(tab, params, context):
        return [1, 2, 3]

    result = executor.execute("account_a", workflow, {})
    assert result["success"] is True
    assert result["data"] == [1, 2, 3]


def test_workflow_failure_captures_context(pm, executor) -> None:
    make_profile(pm, "account_a", 9501)

    def workflow(tab, params, context):
        tab.get("https://fail.test/page")
        raise ValueError("业务校验失败")

    with pytest.raises(WorkflowExecutionError) as exc_info:
        executor.execute("account_a", workflow, {})

    err = exc_info.value
    assert err.error_type == "ValueError"
    assert "业务校验失败" in str(err)
    assert err.url == "https://fail.test/page"
    assert err.screenshot and Path(err.screenshot).is_file()
    assert err.traceback_text and "ValueError" in err.traceback_text


def test_cancel_before_execution_does_not_start_browser(pm, executor, fake_factory) -> None:
    make_profile(pm, "account_a", 9501)
    ctx = executor.create_context("task_cancel", "account_a", {})
    ctx.cancel()

    with pytest.raises(TaskCancelled):
        executor.execute("account_a", lambda *a: {"success": True}, {}, context=ctx)
    assert fake_factory.calls == []


def test_workflow_can_cooperatively_cancel(pm, executor) -> None:
    make_profile(pm, "account_a", 9501)
    ctx = executor.create_context("task_cancel_2", "account_a", {})

    def workflow(tab, params, context):
        context.cancel()
        context.check_cancelled()
        return {"success": True}

    with pytest.raises(TaskCancelled):
        executor.execute("account_a", workflow, {}, context=ctx)


def test_add_file_blocks_path_traversal(pm, executor, tmp_path: Path) -> None:
    make_profile(pm, "account_a", 9501)
    ctx = executor.create_context("task_file", "account_a", {})
    outside = tmp_path / "secret.txt"
    outside.write_text("x", encoding="utf-8")

    with pytest.raises(ValueError):
        ctx.add_file(outside)


def test_add_file_collects_result_files(pm, executor) -> None:
    make_profile(pm, "account_a", 9501)
    ctx = executor.create_context("task_file_ok", "account_a", {})

    def workflow(tab, params, context):
        target = Path(context.download_dir) / "orders.xlsx"
        target.write_text("data", encoding="utf-8")
        context.add_file(target)
        return {"success": True}

    result = executor.execute("account_a", workflow, {}, context=ctx)
    assert len(result["files"]) == 1
    assert Path(result["files"][0]).name == "orders.xlsx"


def test_same_profile_tasks_are_serialized(pm, executor) -> None:
    make_profile(pm, "account_a", 9501)
    lock = threading.Lock()
    state = {"active": 0, "peak": 0}

    def workflow(tab, params, context):
        with lock:
            state["active"] += 1
            state["peak"] = max(state["peak"], state["active"])
        time.sleep(0.25)
        with lock:
            state["active"] -= 1
        return {"success": True}

    def run(task_id: str):
        ctx = executor.create_context(task_id, "account_a", {})
        return executor.execute("account_a", workflow, {}, context=ctx)

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, ["s1", "s2"]))
    elapsed = time.perf_counter() - t0

    assert all(r["success"] for r in results)
    assert state["peak"] == 1, "同一 Profile 不允许并发执行任务"
    assert elapsed >= 0.45


def test_different_profiles_run_concurrently(pm, executor) -> None:
    make_profile(pm, "account_a", 9501)
    make_profile(pm, "account_b", 9502)
    barrier = threading.Barrier(2, timeout=5)

    def workflow(tab, params, context):
        barrier.wait()  # 两个 Profile 必须同时到达，否则抛 BrokenBarrierError
        return {"success": True, "profile": context.profile_id}

    def run(profile_id: str):
        ctx = executor.create_context(f"parallel_{profile_id}", profile_id, {})
        return executor.execute(profile_id, workflow, {}, context=ctx)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, ["account_a", "account_b"]))

    assert {r["profile"] for r in results} == {"account_a", "account_b"}
