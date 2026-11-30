#!/usr/bin/env python
"""整体验收脚本（对应设计文档第十九章）。

真实拉起 HTTP 服务子进程 + Chrome + MCP 客户端，覆盖：
  1. Profile 独立性
  2. Workflow 解耦（同一 Workflow 多 Profile）
  3. 不同 Profile 并发
  4. 相同 Profile 排队
  5. 服务重启（记录保留 / 不重复执行 / 浏览器接管 / 崩溃任务恢复）
  6. 多 AI 客户端（3 个 MCP 会话提交任务，同一调度队列）
  7. Web 后台可访问
  8. 异常场景（参数校验、未知 Workflow、停用 Workflow、超时、取消、浏览器崩溃恢复）

用法：
  python scripts/acceptance.py                 # 全部执行
  python scripts/acceptance.py --keep-browser  # 结束后保留浏览器

注意：会使用真实 Chrome 与 config/settings.json 中的 Profile（account_a/b/c），
      运行前请确保 29322-29324 端口空闲。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import psutil  # noqa: E402
import requests  # noqa: E402

def _free_port() -> int:
    """自动挑一个空闲端口，避免落到 Windows 保留端口段（WinError 10013）。"""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


PORT = int(os.environ.get("BA_ACCEPT_PORT") or _free_port())
BASE = f"http://127.0.0.1:{PORT}"
SERVER_LOG = ROOT / "logs" / "acceptance_server.log"

RESULTS: list[tuple[str, bool, str]] = []


# ---------------------------- 断言与小工具 ----------------------------
def step(title: str) -> None:
    print()
    print(f"== {title} " + "=" * max(0, 60 - len(title)))


def record(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, ok, detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" - {detail}" if detail else ""))
    return ok


def check(condition: bool, name: str, detail: str = "") -> bool:
    return record(name, bool(condition), detail)


def wait_until(predicate, timeout: float = 30.0, interval: float = 0.1):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    return None


def width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


# ---------------------------- HTTP ----------------------------
_session = requests.Session()
_session.trust_env = False


def request(method: str, path: str, *, expect: int | tuple[int, ...] = 200, **kwargs) -> requests.Response:
    url = path if path.startswith("http") else f"{BASE}{path}"
    response = _session.request(method, url, timeout=180, **kwargs)
    expected = (expect,) if isinstance(expect, int) else expect
    if response.status_code not in expected:
        raise AssertionError(f"{method} {path} -> {response.status_code}: {response.text[:400]}")
    return response


def get_json(path: str, **kwargs):
    return request("GET", path, **kwargs).json()


def post_json(path: str, payload: dict | None = None, expect: int | tuple[int, ...] = 200, **kwargs):
    return request("POST", path, json=payload or {}, expect=expect, **kwargs).json()


# ---------------------------- 服务进程 ----------------------------
class Server:
    def __init__(self) -> None:
        self.process: subprocess.Popen | None = None
        self.log_handle = None

    def start(self, timeout: float = 60.0) -> None:
        SERVER_LOG.parent.mkdir(parents=True, exist_ok=True)
        self.log_handle = SERVER_LOG.open("a", encoding="utf-8")
        self.log_handle.write(f"\n\n===== start {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
        self.log_handle.flush()
        self.process = subprocess.Popen(
            [sys.executable, str(ROOT / "scripts" / "server.py"), "--port", str(PORT)],
            cwd=str(ROOT),
            stdout=self.log_handle,
            stderr=subprocess.STDOUT,
        )
        ok = wait_until(self._healthy, timeout=timeout, interval=0.5)
        if not ok:
            raise RuntimeError(f"服务启动超时，见日志 {SERVER_LOG}")

    def _healthy(self) -> bool:
        try:
            return _session.get(f"{BASE}/healthz", timeout=2).status_code == 200
        except Exception:
            return False

    def stop(self) -> None:
        """优雅停止（触发 Engine shutdown）。"""
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=10)
        self.process = None
        if self.log_handle:
            self.log_handle.close()
            self.log_handle = None

    def kill(self) -> None:
        """硬杀进程（模拟服务崩溃，用于验证中断任务恢复）。"""
        if self.process and self.process.poll() is None:
            self.process.kill()
            self.process.wait(timeout=10)
        self.process = None
        if self.log_handle:
            self.log_handle.close()
            self.log_handle = None


# ---------------------------- Mock 站点 ----------------------------
ORDERS_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>订单管理</title></head><body>
<div>
  <input id="kw" name="q" placeholder="订单号">
  <button id="export-btn">导出订单</button>
</div>
<table>
  <thead><tr><th>日期</th><th>订单号</th><th>金额</th></tr></thead>
  <tbody>
    <tr><td>2026-11-25</td><td>ORD-1001</td><td>99.00</td></tr>
    <tr><td>2026-11-26</td><td>ORD-1002</td><td>128.50</td></tr>
    <tr><td>2026-11-27</td><td>ORD-1003</td><td>56.80</td></tr>
    <tr><td>2026-11-28</td><td>ORD-1004</td><td>310.00</td></tr>
  </tbody>
</table></body></html>"""

PRODUCTS_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>商品管理</title></head><body>
<ul><li>极简马克杯 - 39.00</li><li>极简帆布袋 - 59.00</li><li>极简笔记本 - 29.00</li></ul>
</body></html>"""


class _MockHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = PRODUCTS_HTML if self.path.startswith("/products") else ORDERS_HTML
        payload = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


# ---------------------------- 任务工具 ----------------------------
TERMINAL = {"SUCCESS", "FAILED", "CANCELLED", "TIMEOUT"}


def task(task_id: str) -> dict:
    return get_json(f"/api/tasks/{task_id}")["task"]


def wait_terminal(task_id: str, timeout: float = 180.0) -> dict:
    def done():
        current = task(task_id)
        return current if current["status"] in TERMINAL else None

    return wait_until(done, timeout=timeout, interval=0.2) or task(task_id)


def submit(workflow: str, profile: str, params: dict | None = None, timeout: int | None = None) -> str:
    payload = {"workflow": workflow, "profile": profile, "params": params or {}}
    if timeout:
        payload["timeout"] = timeout
    return post_json("/api/tasks", payload, expect=202)["task_id"]


def stop_all_profiles() -> None:
    for profile in get_json("/api/profiles")["items"]:
        if profile["status"] != "STOPPED":
            try:
                request("POST", f"/api/profiles/{profile['id']}/stop")
            except Exception:
                pass


def chrome_pids(data_dir: str) -> list[int]:
    target = os.path.normcase(os.path.abspath(data_dir))
    pids = []
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            if (proc.info.get("name") or "").lower() != "chrome.exe":
                continue
            for arg in proc.info.get("cmdline") or []:
                if arg.startswith("--user-data-dir="):
                    path = os.path.normcase(os.path.abspath(arg.split("=", 1)[1].strip('"')))
                    if path == target:
                        pids.append(proc.info["pid"])
                    break
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return pids


def kill_tree(pid: int) -> None:
    try:
        proc = psutil.Process(pid)
    except psutil.Error:
        return
    try:
        children = proc.children(recursive=True)
    except psutil.Error:
        children = []
    for child in children:
        try:
            child.kill()
        except psutil.Error:
            pass
    try:
        proc.kill()
    except psutil.Error:
        pass


# ---------------------------- MCP 客户端 ----------------------------
async def mcp_client_job(index: int, profile: str, seconds: int) -> dict:
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with streamable_http_client(f"{BASE}/mcp") as streams:
        async with ClientSession(streams[0], streams[1]) as session:
            info = await session.initialize()
            tools = {tool.name for tool in (await session.list_tools()).tools}
            submitted = await session.call_tool(
                "submit_task",
                {"workflow": "utility/wait", "profile": profile, "params": {"seconds": seconds}},
            )
            payload = json.loads(submitted.content[0].text)
            task_id = payload["task_id"]

            deadline = time.monotonic() + 120
            status = payload["status"]
            while time.monotonic() < deadline:
                result = await session.call_tool("get_task_status", {"task_id": task_id})
                status = json.loads(result.content[0].text)["status"]
                if status in TERMINAL:
                    break
                await asyncio.sleep(0.4)

            return {
                "client": index,
                "server": info.server_info.name,
                "tools": len(tools),
                "tool_names": sorted(tools),
                "task_id": task_id,
                "status": status,
            }


async def run_mcp_clients(count: int, profile: str, seconds: int) -> list[dict]:
    return await asyncio.gather(*(mcp_client_job(i, profile, seconds) for i in range(count)))


async def mcp_call(tool: str, arguments: dict) -> Any:
    """调用一次 MCP 工具并解析返回。"""
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with streamable_http_client(f"{BASE}/mcp") as streams:
        async with ClientSession(streams[0], streams[1]) as session:
            await session.initialize()
            result = await session.call_tool(tool, arguments)
            structured = getattr(result, "structured_content", None)
            if isinstance(structured, dict):
                if set(structured) == {"result"}:
                    return structured["result"]
                return structured
            return json.loads(result.content[0].text)


async def inspect_via_mcp(profile: str, url: str) -> dict:
    return await mcp_call("inspect_page", {"profile": profile, "url": url, "max_elements": 30})


# ---------------------------- 验收步骤 ----------------------------
def test_profiles_and_workflows(mock_url: str) -> dict:
    """1. Profile 独立性 + 2. Workflow 解耦 + 3. 跨 Profile 并发。"""
    step("1. Profile 独立性")
    started = {}
    errors: list[str] = []

    def start(profile_id: str):
        try:
            started[profile_id] = post_json(f"/api/profiles/{profile_id}/start")["profile"]
        except Exception as exc:
            errors.append(f"{profile_id}: {exc}")

    threads = [threading.Thread(target=start, args=(pid,)) for pid in ("account_a", "account_b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    check(not errors, "两个 Profile 并发启动成功", "; ".join(errors))
    a, b = started.get("account_a", {}), started.get("account_b", {})
    check(a.get("status") == "RUNNING" and b.get("status") == "RUNNING", "两个 Profile 均 RUNNING")
    check(a.get("port") != b.get("port"), "调试端口不同", f"{a.get('port')} / {b.get('port')}")
    check(a.get("user_data_path") != b.get("user_data_path"), "用户数据目录不同")
    check(a.get("pid") != b.get("pid"), "浏览器进程不同", f"{a.get('pid')} / {b.get('pid')}")

    step("2. 同一 Workflow 在两个 Profile 上复用")
    params = {"url": f"{mock_url}orders", "start_date": "2026-11-26", "end_date": "2026-11-27"}
    results = {}
    for profile_id in ("account_a", "account_b"):
        task_id = submit("ecommerce/export_orders", profile_id, params)
        results[profile_id] = wait_terminal(task_id)
    for profile_id, final in results.items():
        detail = get_json(f"/api/tasks/{final['id']}/result")
        ok = (
            final["status"] == "SUCCESS"
            and final["result"].get("success") is True
            and final["result"]["data"]["rows"] == 2
            and len(detail["files"]) == 1
        )
        check(ok, f"{profile_id} 订单导出行数=2 且产物存在", f"status={final['status']}")

    step("3. 不同 Profile 并发执行")
    t0 = time.perf_counter()
    task_a = submit("utility/wait", "account_a", {"seconds": 2, "url": f"{mock_url}"})
    task_b = submit("utility/wait", "account_b", {"seconds": 2, "url": f"{mock_url}"})
    overlap = wait_until(
        lambda: task(task_a)["status"] == "RUNNING" and task(task_b)["status"] == "RUNNING",
        timeout=30,
    )
    check(bool(overlap), "两个 Profile 同时处于 RUNNING")
    final_a, final_b = wait_terminal(task_a), wait_terminal(task_b)
    elapsed = time.perf_counter() - t0
    check(
        final_a["status"] == "SUCCESS" and final_b["status"] == "SUCCESS" and elapsed < 8,
        "两个 2s 任务并发完成",
        f"耗时 {elapsed:.2f}s",
    )
    return results


def test_queue() -> None:
    step("4. 相同 Profile 排队")
    first = submit("utility/wait", "account_c", {"seconds": 2})
    second = submit("utility/wait", "account_c", {"seconds": 1})
    queued = wait_until(
        lambda: task(first)["status"] == "RUNNING" and task(second)["status"] == "QUEUED",
        timeout=30,
    )
    check(bool(queued), "第二个任务保持 QUEUED")
    final_first, final_second = wait_terminal(first, 120), wait_terminal(second, 120)
    check(final_first["status"] == "SUCCESS" and final_second["status"] == "SUCCESS", "两个任务依次成功")
    started_first = final_first["started_at"] or ""
    started_second = final_second["started_at"] or ""
    check(started_first <= started_second, "按提交顺序执行 (FIFO)")


def test_restart(server: Server) -> None:
    step("5. 服务重启")
    marker = submit("utility/wait", "account_a", {"seconds": 1})
    done = wait_terminal(marker)
    check(done["status"] == "SUCCESS", "重启前完成一个任务")

    before_profiles = {p["id"]: p for p in get_json("/api/profiles")["items"]}
    before_task = task(marker)
    before_total = get_json("/api/tasks?limit=500")["total"]

    server.stop()
    time.sleep(1)
    server.start()

    after_profiles = {p["id"]: p for p in get_json("/api/profiles")["items"]}
    for profile_id in ("account_a", "account_b"):
        check(
            after_profiles[profile_id]["status"] == "RUNNING",
            f"重启后 {profile_id} 仍为 RUNNING（可接管）",
            after_profiles[profile_id]["status"],
        )
    check(
        Path(before_profiles["account_a"]["user_data_path"]).is_dir(),
        "重启后用户数据目录仍存在",
    )

    after_task = task(marker)
    check(
        after_task["status"] == "SUCCESS" and after_task["attempts"] == before_task["attempts"],
        "已完成任务不被重复执行",
        f"attempts={after_task['attempts']}",
    )
    check(get_json("/api/tasks?limit=500")["total"] == before_total, "重启不产生额外任务")

    resumed = submit("utility/wait", "account_a", {"seconds": 1})
    check(wait_terminal(resumed)["status"] == "SUCCESS", "重启后新任务可正常执行（浏览器复用）")

    # 5b. 服务崩溃 + 运行中任务恢复
    step("5b. 服务崩溃后的中断任务恢复")
    running = submit("utility/wait", "account_c", {"seconds": 30})
    wait_until(lambda: task(running)["status"] == "RUNNING", timeout=30)
    server.kill()
    time.sleep(1)
    server.start()
    recovered = wait_terminal(running, timeout=30)
    check(
        recovered["status"] == "FAILED" and "服务重启" in (recovered["error"] or ""),
        "中断任务标记为 FAILED(Interrupted)",
        f"status={recovered['status']}",
    )


def test_multi_client() -> None:
    step("6. 多个 AI 客户端（3 个 MCP 会话）")
    t0 = time.perf_counter()
    results = asyncio.run(run_mcp_clients(3, "account_a", 1))
    elapsed = time.perf_counter() - t0

    for item in results:
        check(item["status"] == "SUCCESS", f"客户端 {item['client']} 任务成功", item["task_id"])
    check(len({item["task_id"] for item in results}) == 3, "三个客户端任务互不相同")
    check(all(item["server"] == "browser-agent-engine" for item in results), "连接同一个 MCP 服务")
    check(all(item["tools"] == results[0]["tools"] for item in results), f"MCP 工具数量一致（{results[0]['tools']} 个）")
    expected = {
        "inspect_page",
        "get_workflow_source",
        "create_workflow",
        "update_workflow",
        "rollback_workflow",
        "get_failure_context",
        "submit_task",
        "get_task_result",
        "get_task_logs",
        "retry_task",
        "get_metrics",
        "cancel_task",
        "get_system_status",
        "pause_scheduler",
        "resume_scheduler",
        "clear_task_queue",
        "delete_profile",
        "import_workflow_archive",
        "export_workflow_archive",
        "list_knowledge",
        "get_knowledge",
        "remember",
    }
    missing = sorted(expected - set(results[0]["tool_names"]))
    check(not missing, "MCP 关键工具齐全", f"缺少 {missing}" if missing else "")
    check(elapsed >= 2.5, "同一 Profile 的任务被串行调度", f"耗时 {elapsed:.2f}s")


def test_web() -> None:
    step("7. Web 管理后台")
    index = request("GET", "/")
    check(index.status_code == 200 and "id=\"root\"" in index.text, "首页可访问")
    check(request("GET", "/tasks").status_code == 200, "SPA 路由直接访问可用")
    check(request("GET", "/docs").status_code == 200, "API 文档可访问")
    assets = [line for line in index.text.split('"') if line.startswith("/assets/")]
    check(bool(assets), "静态资源已加载", str(assets[:1]))
    if assets:
        check(request("GET", assets[0]).status_code == 200, "静态资源可下载", assets[0])


def test_errors(mock_url: str) -> None:
    step("8. 异常场景")
    bad = request(
        "POST",
        "/api/tasks",
        json={"workflow": "ecommerce/export_orders", "profile": "account_a", "params": {"url": "x"}},
        expect=400,
    )
    check("fields" in bad.json()["error"], "参数缺失被拒绝并返回字段明细")

    request("POST", "/api/tasks", json={"workflow": "demo/none", "profile": "account_a"}, expect=404)
    check(True, "未知 Workflow 返回 404")

    request("POST", "/api/workflows/utility/wait/disable")
    try:
        blocked = request(
            "POST",
            "/api/tasks",
            json={"workflow": "utility/wait", "profile": "account_a", "params": {"seconds": 1}},
            expect=409,
        )
        check("停用" in blocked.json()["error"]["message"], "停用 Workflow 被拒绝")
    finally:
        request("POST", "/api/workflows/utility/wait/enable")

    timeout_task = submit("utility/wait", "account_a", {"seconds": 30}, timeout=2)
    timed_out = wait_terminal(timeout_task, 60)
    check(timed_out["status"] == "TIMEOUT" and "超时" in (timed_out["error"] or ""), "超时任务标记 TIMEOUT")

    cancel_task = submit("utility/wait", "account_b", {"seconds": 30})
    wait_until(lambda: task(cancel_task)["status"] == "RUNNING", timeout=30)
    request("POST", f"/api/tasks/{cancel_task}/cancel")
    cancelled = wait_terminal(cancel_task, 60)
    check(cancelled["status"] == "CANCELLED", "运行中任务取消成功")

    # 导航失败必须暴露为任务失败（DrissionPage 的 get 失败只返回 False）
    bad_nav = submit(
        "utility/wait", "account_b", {"seconds": 0, "url": "http://invalid.invalid/"}
    )
    bad_final = wait_terminal(bad_nav, 120)
    check(
        bad_final["status"] == "FAILED" and "打开失败" in (bad_final["error"] or ""),
        "无效 URL 任务失败",
        f"{bad_final['status']} {bad_final['error'] or ''}",
    )

    # 已成功的任务不允许重试，避免有副作用的 Workflow 重复执行
    ok_task = submit("utility/wait", "account_b", {"seconds": 0})
    ok_final = wait_terminal(ok_task, 60)
    if ok_final["status"] == "SUCCESS":
        rejected = request("POST", f"/api/tasks/{ok_task}/retry", expect=409)
        check("已成功" in rejected.json()["error"]["message"], "成功任务重试被拒绝")
    else:
        record("成功任务重试被拒绝", False, ok_final["status"])

    # 浏览器崩溃：杀进程后 Profile 应被识别异常，且新任务能重新拉起浏览器
    profile = get_json("/api/profiles/account_c")["profile"]
    pids = chrome_pids(profile["user_data_path"])
    if not pids:
        record("浏览器崩溃恢复", False, "未找到 account_c 的 Chrome 进程")
    else:
        for pid in pids:
            kill_tree(pid)
        after = wait_until(
            lambda: (
                lambda current: current if current["status"] in ("ERROR", "STOPPED") else None
            )(get_json("/api/profiles/account_c")["profile"]),
            timeout=15,
        ) or get_json("/api/profiles/account_c")["profile"]
        check(after["status"] in ("ERROR", "STOPPED"), "崩溃后状态被识别", after["status"])
        revived = submit("utility/wait", "account_c", {"seconds": 1})
        revived_final = wait_terminal(revived, 90)
        check(revived_final["status"] == "SUCCESS", "崩溃后可重新拉起浏览器执行任务")


def test_inspect_page(mock_url: str) -> None:
    step("9. 页面检查（给 AI 的选择器）")
    data = asyncio.run(inspect_via_mcp("account_a", mock_url))
    check(bool((data.get("url") or "").strip()), "打开目标页面", data.get("url") or "")

    elements = data.get("elements") or []
    check(len(elements) >= 2, "返回可交互元素", f"{len(elements)} 个")

    button = next((e for e in elements if (e.get("text") or "").strip() == "导出订单"), None)
    check(button is not None, "识别按钮文字")
    if button:
        xpath = button.get("xpath") or ""
        stable = any(
            mark in xpath
            for mark in ("@id=", "@name=", "@data-", "@aria-label=", "normalize-space()")
        )
        check(stable, "按钮 XPath 使用稳定特征", xpath)

    field = next((e for e in elements if e.get("id") == "kw"), None)
    check(field is not None, "识别输入框")
    if field:
        check(field.get("xpath") == '//*[@id="kw"]', "输入框 XPath 优先用 id", field.get("xpath") or "")

    text = data.get("text") or ""
    check("订单管理" in text or "ORD-1001" in text, "返回可见文本")


def test_ai_workflow_editing() -> None:
    step("10. AI 写 Workflow（创建 / 修改 / 回滚）")
    probe_id = "acceptance/ai_probe"
    code_v1 = 'def execute(tab, params, context):\n    return {"success": True, "data": {"v": 1}}\n'
    code_v2 = 'def execute(tab, params, context):\n    return {"success": True, "data": {"v": 2}}\n'
    probe_dir = ROOT / "workflows" / "acceptance" / "ai_probe"
    history_dir = ROOT / "workflows" / ".history" / "acceptance__ai_probe"
    try:
        created = asyncio.run(
            mcp_call(
                "create_workflow",
                {"workflow_id": probe_id, "name": "验收探针", "code": code_v1},
            )
        )
        check(
            bool(created.get("validation", {}).get("valid")),
            "创建并校验通过",
            str(created.get("path") or ""),
        )

        updated = asyncio.run(
            mcp_call(
                "update_workflow",
                {
                    "workflow_id": probe_id,
                    "code": code_v2,
                    "note": "验收修改",
                    "expected_sha256": created.get("digest"),
                },
            )
        )
        check(bool(updated.get("snapshot")), "修改生成快照", str(updated.get("snapshot") or ""))
        check(
            int((updated.get("diff") or {}).get("added") or 0) > 0,
            "返回改动统计",
            str(updated.get("diff")),
        )

        source = asyncio.run(mcp_call("get_workflow_source", {"workflow_id": probe_id}))
        check('"v": 2' in (source.get("code") or ""), "修改已生效")

        history = asyncio.run(mcp_call("list_workflow_history", {"workflow_id": probe_id}))
        check(len(history) >= 1, "历史快照可查", f"{len(history)} 条")

        asyncio.run(
            mcp_call(
                "rollback_workflow",
                {"workflow_id": probe_id, "snapshot": updated["snapshot"]},
            )
        )
        after = asyncio.run(mcp_call("get_workflow_source", {"workflow_id": probe_id}))
        check('"v": 1' in (after.get("code") or ""), "回滚后内容恢复")
    finally:
        shutil.rmtree(probe_dir, ignore_errors=True)
        shutil.rmtree(history_dir, ignore_errors=True)
        try:
            (ROOT / "workflows" / "acceptance").rmdir()
        except OSError:
            pass
        try:
            request("POST", "/api/workflows/rescan")
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Browser Agent Engine 整体验收")
    parser.add_argument("--keep-browser", action="store_true", help="结束后保留浏览器")
    args = parser.parse_args(argv)

    server = Server()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    mock_url = f"http://127.0.0.1:{httpd.server_address[1]}/"

    print(f"验收开始，服务端口 {PORT}，模拟站点 {mock_url}")
    try:
        server.start()
        stop_all_profiles()
        test_profiles_and_workflows(mock_url)
        test_queue()
        test_restart(server)
        test_multi_client()
        test_web()
        test_errors(mock_url)
        test_inspect_page(mock_url)
        test_ai_workflow_editing()
    except Exception as exc:
        record("验收执行", False, f"{type(exc).__name__}: {exc}")
        import traceback

        traceback.print_exc()
    finally:
        try:
            if not args.keep_browser:
                stop_all_profiles()
        finally:
            server.stop()
            httpd.shutdown()
            httpd.server_close()

    print()
    print("=" * 70)
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = [(name, detail) for name, ok, detail in RESULTS if not ok]
    print(f"验收结果: {passed}/{len(RESULTS)} 通过")
    for name, detail in failed:
        print(f"  FAIL {name} {('- ' + detail) if detail else ''}")
    print("=" * 70)
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
