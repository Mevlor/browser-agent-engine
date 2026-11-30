#!/usr/bin/env python
"""MCP 连通性自检。

用法：
  python scripts/check_mcp.py                                # 只读检查（工具清单 + 查询）
  python scripts/check_mcp.py --submit --profile account_a   # 额外提交一个 2 秒任务并轮询结果

默认连接 http://127.0.0.1:9000/mcp（可用 --url 覆盖）。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

EXPECTED_TOOLS = {
    "list_profiles",
    "get_profile_status",
    "start_profile",
    "stop_profile",
    "inspect_page",
    "list_workflows",
    "get_workflow_info",
    "get_workflow_source",
    "create_workflow",
    "update_workflow",
    "list_workflow_history",
    "rollback_workflow",
    "submit_task",
    "get_task_status",
    "get_task_result",
    "get_task_logs",
    "retry_task",
    "get_failure_context",
    "cancel_task",
    "list_tasks",
    "get_metrics",
}


def _payload(result) -> dict | list:
    """优先读结构化返回；列表型工具的结构化结果是 {"result": [...]}。"""
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        if isinstance(structured, dict) and set(structured) == {"result"}:
            return structured["result"]
        return structured

    blocks = result.content or []
    values = []
    for block in blocks:
        text = getattr(block, "text", "")
        try:
            values.append(json.loads(text))
        except json.JSONDecodeError:
            values.append(text)
    if len(values) == 1:
        return values[0]
    return values


async def run(url: str, profile: str, submit: bool) -> int:
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with streamable_http_client(url) as streams:
        async with ClientSession(streams[0], streams[1]) as session:
            info = await session.initialize()
            print(f"已连接: {info.server_info.name} v{info.server_info.version}")

            tools = {tool.name for tool in (await session.list_tools()).tools}
            missing = EXPECTED_TOOLS - tools
            print(f"工具 {len(tools)} 个，缺失: {sorted(missing) if missing else '无'}")
            if missing:
                return 1

            resources = [str(item.uri) for item in (await session.list_resources()).resources]
            print(f"资源 {len(resources)} 个: {resources if resources else '无'}")
            if "workflow://guide" not in resources:
                print("[FAIL] 缺少 workflow://guide（Workflow 编写规范）")
                return 1

            profiles = _payload(await session.call_tool("list_profiles", {}))
            print(f"Profile 数量: {len(profiles)}")
            for item in profiles:
                print(f"  - {item['id']}: {item['status']} (port={item['port']})")

            workflows = _payload(await session.call_tool("list_workflows", {}))
            print(f"Workflow 数量: {len(workflows)}")
            for item in workflows:
                print(f"  - {item['id']}@{item['version']} enabled={item['enabled']}")

            if not submit:
                return 0

            submitted = _payload(
                await session.call_tool(
                    "submit_task",
                    {"workflow": "utility/wait", "profile": profile, "params": {"seconds": 2}},
                )
            )
            task_id = submitted["task_id"]
            print(f"已提交任务: {task_id} ({submitted['status']})")

            deadline = time.monotonic() + 60
            status = submitted["status"]
            while time.monotonic() < deadline:
                status = _payload(await session.call_tool("get_task_status", {"task_id": task_id}))["status"]
                if status in ("SUCCESS", "FAILED", "CANCELLED", "TIMEOUT"):
                    break
                time.sleep(0.5)

            print(f"任务最终状态: {status}")
            result = _payload(await session.call_tool("get_task_result", {"task_id": task_id}))
            print("结果:", json.dumps(result.get("result"), ensure_ascii=False))
            return 0 if status == "SUCCESS" else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MCP 连通性自检")
    parser.add_argument("--url", default="http://127.0.0.1:9000/mcp")
    parser.add_argument("--profile", default="account_a")
    parser.add_argument("--submit", action="store_true", help="提交一个真实任务验证执行链路")
    args = parser.parse_args(argv)

    import anyio

    return anyio.run(run, args.url, args.profile, args.submit)


if __name__ == "__main__":
    raise SystemExit(main())
