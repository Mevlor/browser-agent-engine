"""MCP Server：以 Streamable HTTP 方式挂载在同一个 FastAPI 进程内。

约定：
- 只调用 BrowserAgentEngine，不持有调度器或浏览器对象；
- 与 REST API 共用同一个 Engine 实例，保证「全系统只有一个调度权威」。
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from ..core.engine import ENGINE_VERSION, BrowserAgentEngine

mcp_server = MCPServer(
    name="browser-agent-engine",
    version=ENGINE_VERSION,
    instructions=(
        "本地多 Profile 浏览器自动化引擎。先用 list_profiles / list_workflows 了解可用资源，"
        "再用 submit_task 提交任务，通过 get_task_status 轮询状态，get_task_result 获取结果与产物。"
        "同一 Profile 的任务会自动排队，不同 Profile 可并发执行。"
    ),
)

_engine: BrowserAgentEngine | None = None


def set_engine(engine: BrowserAgentEngine) -> None:
    global _engine
    _engine = engine


def get_engine_ref() -> BrowserAgentEngine:
    if _engine is None:
        raise RuntimeError("Engine 未初始化，MCP 工具不可用")
    return _engine


# ---------------------------- Profile ----------------------------
@mcp_server.tool()
def list_profiles() -> list[dict[str, Any]]:
    """列出所有浏览器 Profile 及其运行状态（端口、进程、当前任务）。"""
    return get_engine_ref().list_profiles()


@mcp_server.tool()
def get_profile_status(profile_id: str) -> dict[str, Any]:
    """查询单个 Profile 的运行状态。"""
    return get_engine_ref().get_profile_status(profile_id)


@mcp_server.tool()
def start_profile(profile_id: str) -> dict[str, Any]:
    """启动（或接管）指定 Profile 的 Chrome。按需启动，不会启动其他 Profile。"""
    return get_engine_ref().start_profile(profile_id)


@mcp_server.tool()
def stop_profile(profile_id: str) -> dict[str, Any]:
    """关闭指定 Profile 的 Chrome，保留用户数据目录与登录态。"""
    return get_engine_ref().stop_profile(profile_id)


# ---------------------------- 页面检查 ----------------------------
@mcp_server.tool()
def inspect_page(
    profile: str,
    url: str,
    wait_for: str | None = None,
    max_elements: int = 80,
) -> dict[str, Any]:
    """打开页面并返回可交互元素（含推荐的 XPath 与 CSS），用于编写或修复 Workflow。

    XPath 优先按 id/name/data-*/aria-label/文字生成，不使用位置路径；
    哈希 class 不会出现在 CSS 建议里。wait_for 支持 `//...` 这种裸 XPath，
    也支持 `css:...`，页面加载后最多等 20 秒。
    Profile 正在执行任务时会被拒绝，请先换一个空闲 Profile。

    注意：它能打开浏览器可达的任意地址，包括 127.0.0.1 与内网服务，
    调用方必须是可信 Agent，不要把它当成只访问公网的接口。
    """
    return get_engine_ref().inspect_page(
        profile, url, wait_for=wait_for, max_elements=max_elements
    )


# ---------------------------- Workflow ----------------------------
@mcp_server.tool()
def list_workflows(category: str | None = None) -> list[dict[str, Any]]:
    """列出可用 Workflow，可按 category 过滤。"""
    return get_engine_ref().list_workflows(category=category)


@mcp_server.tool()
def get_workflow_info(workflow_id: str, version: str | None = None) -> dict[str, Any]:
    """查看 Workflow 详情：参数定义、版本、README、校验结果。"""
    return get_engine_ref().get_workflow(workflow_id, version)


@mcp_server.tool()
def get_workflow_source(workflow_id: str, version: str | None = None) -> dict[str, Any]:
    """读取 Workflow 的 manifest、入口代码、辅助模块与 README。

    修改代码前必须先读，否则是在盲改。返回的 path 是 Workflow 目录的绝对路径，
    digest 是当前内容指纹，修改时作为 expected_sha256 传入可避免并发覆盖。
    """
    return get_engine_ref().get_workflow_source(workflow_id, version)


@mcp_server.tool()
def create_workflow(
    workflow_id: str,
    name: str,
    code: str,
    category: str = "",
    description: str = "",
    version: str = "1.0.0",
    params: dict[str, Any] | None = None,
    readme: str | None = None,
    timeout: int | None = None,
    max_runtime: int | None = None,
) -> dict[str, Any]:
    """新建 Workflow（写入 workflows/<id>/，校验失败自动撤销）。

    code 必须定义 execute(tab, params, context)，参数按严格类型声明。
    id 已存在时会被拒绝，修改已有 Workflow 请用 update_workflow。
    """
    return get_engine_ref().create_workflow(
        workflow_id,
        name=name,
        code=code,
        category=category,
        description=description,
        version=version,
        params=params,
        readme=readme,
        timeout=timeout,
        max_runtime=max_runtime,
    )


@mcp_server.tool()
def update_workflow(
    workflow_id: str,
    code: str | None = None,
    manifest: dict[str, Any] | None = None,
    readme: str | None = None,
    note: str = "",
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    """修改 Workflow：写入前自动快照，校验失败自动恢复上一版。

    改之前先 get_workflow_source 拿到 digest，作为 expected_sha256 传入；
    指纹不一致说明别的会话已经改过，应重新读取而不是强行覆盖。
    """
    return get_engine_ref().update_workflow(
        workflow_id,
        code=code,
        manifest=manifest,
        readme=readme,
        note=note,
        expected_sha256=expected_sha256,
    )


@mcp_server.tool()
def list_workflow_history(workflow_id: str, limit: int = 20) -> list[dict[str, Any]]:
    """列出 Workflow 的历史快照（时间倒序），用于定位改动与回滚。"""
    return get_engine_ref().list_workflow_history(workflow_id, limit=limit)


@mcp_server.tool()
def rollback_workflow(workflow_id: str, snapshot: str) -> dict[str, Any]:
    """恢复到指定快照。回滚前会先把当前版本存一份，回滚本身也可以再撤回。"""
    return get_engine_ref().rollback_workflow(workflow_id, snapshot)


# ---------------------------- Task ----------------------------
@mcp_server.tool()
def submit_task(
    workflow: str,
    profile: str,
    params: dict[str, Any] | None = None,
    workflow_version: str | None = None,
    timeout: int | None = None,
    max_runtime: int | None = None,
) -> dict[str, Any]:
    """提交任务。参数在提交时按 manifest 校验，返回 task_id 与初始状态。

    timeout 是空闲超时（心跳可延长），max_runtime 是绝对运行上限（心跳不能突破）；
    两者填 0 都表示不限制。
    """
    task = get_engine_ref().submit_task(
        profile_id=profile,
        workflow_id=workflow,
        params=params or {},
        workflow_version=workflow_version,
        timeout=timeout,
        max_runtime=max_runtime,
    )
    return {"success": True, "task_id": task.id, "status": task.status.value}


@mcp_server.tool()
def get_task_status(task_id: str) -> dict[str, Any]:
    """查询任务状态、耗时、错误信息。"""
    task = get_engine_ref().get_task(task_id)
    return {
        "task_id": task.id,
        "workflow": task.workflow_id,
        "workflow_version": task.workflow_version,
        "profile": task.profile_id,
        "status": task.status.value,
        "attempts": task.attempts,
        "duration_seconds": task.duration_seconds,
        "error": task.error,
    }


@mcp_server.tool()
def get_task_result(task_id: str) -> dict[str, Any]:
    """获取任务结果：result 数据、失败信息、截图与下载文件清单。"""
    return get_engine_ref().get_task_result(task_id)


@mcp_server.tool()
def get_failure_context(task_id: str) -> dict[str, Any]:
    """获取失败任务的现场：诊断分类、堆栈、参数、DOM 与截图地址。

    先看 diagnosis.code 再决定是否改代码：
    auth_expired 表示登录态失效，改选择器没有意义；
    只有 selector_not_found 才值得按 dom_url 重新确认页面结构。
    """
    return get_engine_ref().get_failure_context(task_id)


@mcp_server.tool()
def get_task_logs(task_id: str, limit: int = 200, level: str | None = None) -> dict[str, Any]:
    """读取任务日志（按时间正序，最多 limit 条）。

    level 可选 INFO / WARNING / ERROR。排查失败时先看这里，
    通常比 DOM 更能说明「执行到哪一步停下的」。
    """
    logs = get_engine_ref().get_task_logs(task_id, limit=max(1, min(int(limit), 500)))
    if level:
        wanted = level.strip().upper()
        logs = [item for item in logs if str(item.get("level") or "").upper() == wanted]
    return {"task_id": task_id, "total": len(logs), "items": logs}


@mcp_server.tool()
def retry_task(task_id: str) -> dict[str, Any]:
    """重跑失败/超时/取消的任务，复用原参数与运行上限。

    改完 Workflow 后用它验证，不必重新拼一遍参数；已成功的任务会被拒绝。
    """
    task = get_engine_ref().retry_task(task_id)
    return {"success": True, "task_id": task.id, "status": task.status.value}


@mcp_server.tool()
def cancel_task(task_id: str) -> dict[str, Any]:
    """取消任务。排队中的任务立即取消，运行中的任务协作式停止。"""
    task = get_engine_ref().cancel_task(task_id)
    return {"success": True, "task_id": task.id, "status": task.status.value}


@mcp_server.tool()
def list_tasks(
    profile: str | None = None,
    workflow: str | None = None,
    status: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """按条件查询任务列表（最近优先）。"""
    tasks = get_engine_ref().list_tasks(
        profile_id=profile, workflow_id=workflow, status=status, limit=limit
    )
    return [task.model_dump(mode="json") for task in tasks]


@mcp_server.tool()
def get_metrics(days: int = 7, top_errors: int = 5, workflow_limit: int = 20) -> dict[str, Any]:
    """按 Workflow 聚合成功率、P50/P95 与错误 Top，用于判断先修哪个。"""
    return get_engine_ref().get_metrics(
        days=days, top_errors=top_errors, workflow_limit=workflow_limit
    )


#: 挂载到 FastAPI 的子应用（路径前缀由 main.py 的 mount 决定）
mcp_app = mcp_server.streamable_http_app(streamable_http_path="/")
