"""MCP Server：以 Streamable HTTP 方式挂载在同一个 FastAPI 进程内。

约定：
- 只调用 BrowserAgentEngine，不持有调度器或浏览器对象；
- 与 REST API 共用同一个 Engine 实例，保证「全系统只有一个调度权威」。
"""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from pydantic import Field

from ..core.engine import ENGINE_VERSION, BrowserAgentEngine
from ..utils.paths import PROJECT_ROOT

mcp_server = MCPServer(
    name="browser-agent-engine",
    version=ENGINE_VERSION,
    instructions=(
        "本地多 Profile 浏览器自动化引擎，一个进程内只有一套调度，REST 与本 MCP 共用同一份数据。\n"
        "\n"
        "基本用法：list_profiles / list_workflows 了解资源 → submit_task 提交（返回 task_id）→ "
        "get_task_status 轮询到终态 → get_task_result 取结果、截图与产物。"
        "同一 Profile 的任务串行排队，不同 Profile 可并发。\n"
        "\n"
        "排查失败：get_task_logs 看执行到哪一步 → get_failure_context 看诊断。"
        "先看 diagnosis.code：auth_expired 表示登录态失效，改选择器没有意义；"
        "只有 selector_not_found 才值得按 dom_url 重新确认页面结构。"
        "get_metrics 用来看哪个 Workflow 失败率最高。\n"
        "\n"
        "编写或修复 Workflow：inspect_page 打开真实页面拿元素与推荐 XPath（每次最多 80 个元素）→ "
        "get_workflow_source 读现有代码与 digest → create_workflow / update_workflow（把 digest 作为 "
        "expected_sha256 传入，防止和别的会话互相覆盖）→ submit_task 或 retry_task 验证 → "
        "仍失败就 rollback_workflow 回到上一版。每次写入都会自动快照，保留 20 份。\n"
        "\n"
        "调度控制：准备改一批代码前用 pause_scheduler 暂停（正在跑的任务会跑完），改完 resume_scheduler；"
        "clear_task_queue 只清 QUEUED，不动运行中的任务；get_system_status 看队列、暂停与降级状态。\n"
        "\n"
        "写或改 Workflow 前，先读资源 workflow://guide（manifest 字段、参数规则、execute 契约、"
        "Tab 可用命令白名单、常见坑），不要靠猜或从示例反推；客户端不展示资源时调用 "
        "get_workflow_guide 工具（section='6' 只看 Tab API）。"
        "create_workflow / update_workflow 会自动校验，失败会返回具体原因。\n"
        "\n"
        "知识库（list_knowledge / get_knowledge / remember）存放使用者的个人习惯、平台经验与踩过的坑，"
        "内容由使用者在使用中沉淀。部分工具的返回值会自动附上匹配到的经验条目（knowledge_hints），"
        "供参考，不强制使用。remember 只在使用者明确要求「记住」或确认过之后才调用，"
        "也不要写入账号密码、token 等凭证。"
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


@mcp_server.tool()
def create_profile(
    profile_id: Annotated[
        str, Field(description="Profile ID：小写字母/数字/下划线/中划线，如 account_d")
    ],
    port: Annotated[int, Field(description="Chrome 调试端口，1024-65535，每个 Profile 必须不同")],
    name: Annotated[str, Field(description="展示名称，留空时用 profile_id")] = "",
    user_data_path: Annotated[
        str | None,
        Field(description="用户数据目录；不填用 profiles/<profile_id>，指向已有目录会接管登录态"),
    ] = None,
) -> dict[str, Any]:
    """新建 Profile（一个独立的 Chrome 用户数据目录）。

    port 是调试端口，1024-65535，每个 Profile 必须不同。
    user_data_path 不填则用 `profiles/<profile_id>`；指向已有目录时会接管其中的登录态。
    """
    return get_engine_ref().create_profile(
        {"id": profile_id, "name": name, "port": port, "user_data_path": user_data_path}
    )


@mcp_server.tool()
def update_profile(
    profile_id: Annotated[str, Field(description="要修改的 Profile ID，ID 本身不可改")],
    name: Annotated[str | None, Field(description="新名称；不传表示不改")] = None,
    port: Annotated[
        int | None, Field(description="新调试端口；浏览器运行中会被拒绝，需要先 stop_profile")
    ] = None,
    enabled: Annotated[
        bool | None, Field(description="是否启用；停用后提交任务会被拒绝")
    ] = None,
) -> dict[str, Any]:
    """修改 Profile 的名称 / 端口 / 启用状态。ID 不可改；改端口前必须先关闭浏览器。"""
    payload = {key: value for key, value in (("name", name), ("port", port), ("enabled", enabled)) if value is not None}
    return get_engine_ref().update_profile(profile_id, payload)


@mcp_server.tool()
def delete_profile(profile_id: str) -> dict[str, Any]:
    """删除 Profile 记录。**用户数据目录会保留**，避免误删登录态；需要清理请手动处理目录。

    浏览器处于运行/启动/停止中时会被拒绝，请先调用 stop_profile。
    """
    return get_engine_ref().delete_profile(profile_id)


# ---------------------------- 页面检查 ----------------------------
@mcp_server.tool()
def inspect_page(
    profile: Annotated[str, Field(description="用哪个 Profile 的浏览器打开；该 Profile 正在跑任务时会被拒绝")],
    url: Annotated[str, Field(description="http/https 地址；也能打开本机与内网服务")],
    wait_for: Annotated[
        str | None,
        Field(description="等某个元素出现再抓取，支持裸 XPath（//div）或 css: 前缀；最多等 20 秒"),
    ] = None,
    max_elements: Annotated[
        int, Field(description="返回的元素上限（1-200），默认 80；超出会截断并标记 truncated")
    ] = 80,
) -> dict[str, Any]:
    """打开页面并返回可交互元素（含推荐的 XPath 与 CSS），用于编写或修复 Workflow。

    XPath 优先按 id/name/data-*/aria-label/文字生成，不使用位置路径；
    哈希 class 不会出现在 CSS 建议里。wait_for 支持 `//...` 这种裸 XPath，
    也支持 `css:...`，页面加载后最多等 20 秒。
    Profile 正在执行任务时会被拒绝，请先换一个空闲 Profile。

    注意：它能打开浏览器可达的任意地址，包括 127.0.0.1 与内网服务，
    调用方必须是可信 Agent，不要把它当成只访问公网的接口。
    """
    result = get_engine_ref().inspect_page(
        profile, url, wait_for=wait_for, max_elements=max_elements
    )
    return _with_hints(result, f"{url} {result.get('title', '')} {profile}")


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
    result = get_engine_ref().get_workflow_source(workflow_id, version)
    return _with_hints(result, f"{workflow_id} {version or ''} {result.get('description', '')}")


@mcp_server.tool()
def create_workflow(
    workflow_id: Annotated[
        str, Field(description="小写字母/数字/下划线/中划线，可用 / 分层，如 ecommerce/export_orders_v2")
    ],
    name: Annotated[str, Field(description="展示名称；留空时用 workflow_id")],
    code: Annotated[
        str,
        Field(
            description=(
                "workflow.py 的内容，必须定义 execute(tab, params, context)；"
                "tab.get(url) 失败返回 False 不抛异常，要显式判断；长循环里调 context.check_cancelled()"
            )
        ),
    ],
    category: Annotated[str, Field(description="分类，留空时取 id 的第一段")] = "",
    description: Annotated[str, Field(description="一句话说明，后台列表会展示")] = "",
    version: Annotated[str, Field(description="形如 1.0.0")] = "1.0.0",
    params: Annotated[
        dict[str, Any] | None,
        Field(
            description=(
                '参数定义，形如 {"start_date": {"type": "string", "required": true}}；'
                "type 取值 string/integer/number/boolean/array/object，"
                "可用 required/default/pattern/minimum/maximum/choices/min_length/max_length"
            )
        ),
    ] = None,
    readme: Annotated[str | None, Field(description="README.md 内容，可选")] = None,
    timeout: Annotated[
        int | None, Field(description="默认空闲超时（秒），心跳可续；不填用系统默认")
    ] = None,
    max_runtime: Annotated[
        int | None, Field(description="绝对运行上限（秒），心跳不能突破；不填表示不限制")
    ] = None,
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
    workflow_id: Annotated[str, Field(description="要修改的 Workflow ID")],
    code: Annotated[str | None, Field(description="新的 workflow.py 全文；不传表示不改代码")] = None,
    manifest: Annotated[
        dict[str, Any] | None,
        Field(description="新的 manifest 对象（不是字符串）；不传表示不改参数定义与版本"),
    ] = None,
    readme: Annotated[str | None, Field(description="新的 README 内容；不传表示不改")] = None,
    note: Annotated[str, Field(description="改动说明，会写进快照 meta，方便以后回溯")] = "",
    expected_sha256: Annotated[
        str | None,
        Field(
            description=(
                "get_workflow_source 返回的 digest。传入后若磁盘内容已变会返回 409，"
                "需要重新读取再改；不传则直接覆盖"
            )
        ),
    ] = None,
) -> dict[str, Any]:
    """修改 Workflow：写入前自动快照，校验失败自动恢复上一版。

    改之前先 get_workflow_source 拿到 digest，作为 expected_sha256 传入；
    指纹不一致说明别的会话已经改过，应重新读取而不是强行覆盖。
    """
    result = get_engine_ref().update_workflow(
        workflow_id,
        code=code,
        manifest=manifest,
        readme=readme,
        note=note,
        expected_sha256=expected_sha256,
    )
    return _with_hints(result, f"{workflow_id} {note}")


@mcp_server.tool()
def list_workflow_history(workflow_id: str, limit: int = 20) -> list[dict[str, Any]]:
    """列出 Workflow 的历史快照（时间倒序），用于定位改动与回滚。"""
    return get_engine_ref().list_workflow_history(workflow_id, limit=limit)


@mcp_server.tool()
def rollback_workflow(workflow_id: str, snapshot: str) -> dict[str, Any]:
    """恢复到指定快照。回滚前会先把当前版本存一份，回滚本身也可以再撤回。"""
    return get_engine_ref().rollback_workflow(workflow_id, snapshot)


@mcp_server.tool()
def list_lib_modules() -> list[dict[str, Any]]:
    """列出公共步骤库（workflows/_lib/）的模块。

    多个 Workflow 会用到的公共代码（弹窗处理、验证码客户端、站点适配……）放这里，
    Workflow 里用 `from _lib.模块名 import 函数` 引用。
    """
    return get_engine_ref().list_lib_modules()


@mcp_server.tool()
def get_lib_module(
    name: Annotated[str, Field(description="模块名，形如 popups.py 或 sites/jd.py")],
) -> dict[str, Any]:
    """读取公共库模块的源码。"""
    return get_engine_ref().get_lib_module(name)


@mcp_server.tool()
def write_lib_module(
    name: Annotated[str, Field(description="模块名，形如 popups.py 或 sites/jd.py")],
    source: Annotated[str, Field(description="完整 Python 源码")],
) -> dict[str, Any]:
    """创建/更新公共库模块（受 workflow 写权限开关约束）。

    语法校验后原子写入，改动即时热重载引用它的 Workflow。
    公共逻辑只写一份放这里，不要在每个 Workflow 里复制。
    """
    return get_engine_ref().write_lib_module(name, source)


@mcp_server.tool()
def describe_credentials() -> list[dict[str, Any]]:
    """凭据契约视图：有哪些凭据代号、各含哪些字段名——**值永远不提供**。

    编写需要账号密码的 Workflow 时用它了解可用代号与字段名；
    运行时由 `_lib.credentials.load(代号)` 在本机取值，密码等不出本机。
    任务参数只传代号，不要传密码。
    """
    return get_engine_ref().describe_credentials()


@mcp_server.tool()
def list_schedules() -> list[dict[str, Any]]:
    """列出计划任务（定时自动提交的 Workflow），含下次/上次运行时间。"""
    return get_engine_ref().list_schedules()


@mcp_server.tool()
def create_schedule(
    workflow_id: Annotated[str, Field(description="要运行的 Workflow ID")],
    targets: Annotated[
        list[dict[str, Any]],
        Field(
            description=(
                "执行账号列表，每个账号产生一个子任务："
                "[{'profile_id': 'acc_a'}, {'profile_id': 'acc_b', 'params': {'shop': 'b'}}]；"
                "第二个元素的 params 只覆盖它自己"
            )
        ),
    ],
    cron: Annotated[
        str | None,
        Field(description="cron 表达式（5 字段：分 时 日 月 周），如 '0 9 * * *' 每天 9 点"),
    ] = None,
    mode: Annotated[
        str | None,
        Field(description="频率模式（minutely/hourly/daily/weekly/monthly/cron），仅回显用"),
    ] = None,
    schedule_type: Annotated[str, Field(description="旧参数：interval（每 N 分钟）或 daily（每天 HH:MM）")] = "daily",
    interval_minutes: Annotated[int, Field(description="interval 模式：间隔分钟数（1-10080）")] = 60,
    time_of_day: Annotated[str, Field(description="daily 模式：本地时间 HH:MM")] = "09:00",
    params: Annotated[dict[str, Any] | None, Field(description="任务参数")] = None,
    name: Annotated[str | None, Field(description="计划名称，不填自动生成")] = None,
) -> dict[str, Any]:
    """创建计划任务：到点给 targets 里的每个账号各提交一次任务（共享批次）。

    优先用 cron 表达复杂周期；不传 cron 时按 interval/daily 旧参数换算。
    """
    schedule = get_engine_ref().create_schedule(
        {
            "workflow_id": workflow_id,
            "targets": targets,
            "cron": cron,
            "mode": mode,
            "schedule_type": schedule_type,
            "interval_minutes": interval_minutes,
            "time_of_day": time_of_day,
            "params": params or {},
            "name": name,
        }
    )
    return {"success": True, "schedule": schedule}


@mcp_server.tool()
def update_schedule(
    schedule_id: Annotated[str, Field(description="计划任务 ID")],
    enabled: Annotated[bool | None, Field(description="启用/停用")] = None,
    params: Annotated[dict[str, Any] | None, Field(description="新的公共参数")] = None,
    targets: Annotated[
        list[dict[str, Any]] | None,
        Field(description="新的执行账号列表，形如 [{'profile_id': 'acc_a'}, {'profile_id': 'acc_b'}]"),
    ] = None,
    cron: Annotated[str | None, Field(description="新的 cron 表达式（5 字段）")] = None,
    mode: Annotated[str | None, Field(description="频率模式（minutely/hourly/daily/weekly/monthly/cron）")] = None,
    schedule_type: Annotated[str | None, Field(description="旧参数：interval 或 daily")] = None,
    interval_minutes: Annotated[int | None, Field(description="interval 模式间隔分钟数")] = None,
    time_of_day: Annotated[str | None, Field(description="daily 模式 HH:MM")] = None,
    name: Annotated[str | None, Field(description="计划名称")] = None,
) -> dict[str, Any]:
    """修改计划任务（启停、频率、参数、名称）。"""
    patch = {
        key: value
        for key, value in {
            "enabled": enabled,
            "params": params,
            "targets": targets,
            "cron": cron,
            "mode": mode,
            "schedule_type": schedule_type,
            "interval_minutes": interval_minutes,
            "time_of_day": time_of_day,
            "name": name,
        }.items()
        if value is not None
    }
    if not patch:
        return {"success": False, "error": "没有要修改的字段"}
    return {"success": True, "schedule": get_engine_ref().update_schedule(schedule_id, patch)}


@mcp_server.tool()
def delete_schedule(schedule_id: str) -> dict[str, Any]:
    """删除计划任务（不影响已提交的任务）。"""
    return {"success": True, "deleted": get_engine_ref().delete_schedule(schedule_id)}


@mcp_server.tool()
def run_schedule_now(schedule_id: str) -> dict[str, Any]:
    """立即运行一次计划任务（不改变计划的下次运行时间）。"""
    return {"success": True, **get_engine_ref().run_schedule(schedule_id)}


@mcp_server.tool()
def export_workflow_archive(
    workflow_id: Annotated[str, Field(description="要导出的 Workflow ID")],
    version: Annotated[
        str | None, Field(description="指定版本；不传导出最高版本")
    ] = None,
) -> dict[str, Any]:
    """把 Workflow 导出成 ZIP，返回文件名、字节数与 base64 内容。

    内容可以直接存盘或转给另一个实例导入；不传 version 时导出最高版本。
    """
    return get_engine_ref().export_workflow_archive(workflow_id, version)


@mcp_server.tool()
def import_workflow_archive(
    filename: Annotated[str, Field(description="文件名，需以 .zip 结尾，仅用于提示与解压校验")],
    content_base64: Annotated[
        str, Field(description="ZIP 文件的 base64 内容，解码后不超过 20MB")
    ],
) -> dict[str, Any]:
    """从 base64 编码的 ZIP 内容导入 Workflow。

    filename 只用于报错提示，需以 .zip 结尾；压缩包内必须包含 manifest.json，
    体积上限与 REST 导入一致（20MB）。
    """
    return get_engine_ref().import_workflow_archive(filename, content_base64)


# ---------------------------- Task ----------------------------
@mcp_server.tool()
def submit_task(
    workflow: Annotated[str, Field(description="Workflow ID，如 ecommerce/export_orders")],
    profile: Annotated[str, Field(description="Profile ID，如 account_a；该 Profile 上的任务串行执行")],
    params: Annotated[
        dict[str, Any] | None,
        Field(description="按 Workflow manifest 的 params 严格校验：缺必填、类型不符、多余字段都会被拒"),
    ] = None,
    workflow_version: Annotated[
        str | None, Field(description="留空时取版本号最高的那个版本")
    ] = None,
    timeout: Annotated[
        int | None, Field(description="空闲超时（秒）：心跳可以把它往后推，0 表示不限制")
    ] = None,
    max_runtime: Annotated[
        int | None, Field(description="绝对运行上限（秒）：心跳也不能突破，0 表示不限制")
    ] = None,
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
def get_task_status(
    task_id: Annotated[str, Field(description="任务 ID，submit_task 返回的 task_id")],
) -> dict[str, Any]:
    """查询任务状态、耗时、错误信息。

    返回 task_id / workflow / workflow_name / workflow_version / profile /
    profile_name / status / attempts / duration_seconds / error。名称字段是可读名称
    （如「订单导出」「电商账号 A」），Workflow/Profile 已删除时可能为空。
    status 取值：PENDING、QUEUED、RUNNING、SUCCESS、
    FAILED、CANCELLED、TIMEOUT；后四种是终态。
    """
    task = get_engine_ref().get_task(task_id)
    return {
        "task_id": task.id,
        "workflow": task.workflow_id,
        "workflow_name": task.workflow_name,
        "workflow_version": task.workflow_version,
        "profile": task.profile_id,
        "profile_name": task.profile_name,
        "status": task.status.value,
        "attempts": task.attempts,
        "duration_seconds": task.duration_seconds,
        "error": task.error,
    }


@mcp_server.tool()
def get_task_result(
    task_id: Annotated[str, Field(description="任务 ID")],
) -> dict[str, Any]:
    """获取任务结果：result 数据、失败信息、截图与下载文件清单。

    返回 task_id / status / success / result（Workflow 的返回值，含 data 与 files）/
    error（失败摘要，多行：消息、URL、截图文件名、诊断）/ error_type / duration_seconds /
    screenshots 与 files（都是带 url 的清单，url 里已带短期签名，可直接下载）。
    """
    return get_engine_ref().get_task_result(task_id)


@mcp_server.tool()
def get_failure_context(
    task_id: Annotated[str, Field(description="失败任务的 ID")],
) -> dict[str, Any]:
    """获取失败任务的现场：诊断分类、堆栈、参数、DOM 与截图地址。

    返回 available / url / title / error（type、message、traceback）/ params（口令字段已打码）/
    diagnosis（code、confidence、hint、advice）/ screenshot 与 screenshot_url / dom_file 与 dom_url
    （只在元素类错误时存在）。

    diagnosis.code 六种取值，先看它再决定动不动手：
    - selector_not_found：选择器失效，值得用 inspect_page 重新看页面
    - auth_expired：登录态失效，改代码没用，让用户重新登录
    - navigation_failed：页面没打开，先核对 URL 与网络
    - business_error：Workflow 自己抛的业务异常，先核对参数
    - browser_error：浏览器连接异常，先重启 Profile
    - unknown：原因不明，不要自动改代码
    """
    result = get_engine_ref().get_failure_context(task_id)
    diagnosis = result.get("diagnosis") or {}
    error = result.get("error") or {}
    return _with_hints(result, f"{task_id} {error.get('message', '')} {diagnosis.get('hint', '')}")


@mcp_server.tool()
def get_task_logs(
    task_id: Annotated[str, Field(description="任务 ID")],
    limit: Annotated[int, Field(description="本次返回多少条（1-2000）")] = 200,
    offset: Annotated[int, Field(description="跳过前多少条（从旧到新翻页），默认 0")] = 0,
    tail: Annotated[
        bool, Field(description="true=取最后 limit 条（看最近发生了什么）；false=从头按 offset 取")
    ] = False,
    level: Annotated[
        str | None, Field(description="只看某个级别：INFO / WARNING / ERROR，不填返回全部")
    ] = None,
) -> dict[str, Any]:
    """读取任务日志（始终按时间正序返回条目）。超长日志自由翻页：

    - 默认：从旧到新取前 limit 条；
    - 看最新：tail=true + limit=N，拿最后 N 条；
    - 翻页：offset=200、limit=200 依次往后；返回值里的 total 是总条数；
    - 过滤：level 在库里生效，返回的 total 也是过滤后的数量。
    """
    logs = get_engine_ref().get_task_logs(
        task_id,
        limit=max(1, min(int(limit), 2000)),
        offset=max(0, int(offset)),
        tail=bool(tail),
        level=level,
    )
    total = get_engine_ref().count_task_logs(task_id, level=level)
    return {
        "task_id": task_id,
        "total": total,
        "count": len(logs),
        "offset": offset,
        "tail": bool(tail),
        "items": logs,
    }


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
    profile: Annotated[str | None, Field(description="按 Profile 过滤")] = None,
    workflow: Annotated[str | None, Field(description="按 Workflow ID 过滤")] = None,
    status: Annotated[
        str | None,
        Field(description="按状态过滤：PENDING/QUEUED/RUNNING/SUCCESS/FAILED/CANCELLED/TIMEOUT"),
    ] = None,
    limit: Annotated[int, Field(description="最多返回多少条（最近优先）")] = 20,
) -> list[dict[str, Any]]:
    """按条件查询任务列表（最近优先）。"""
    tasks = get_engine_ref().list_tasks(
        profile_id=profile, workflow_id=workflow, status=status, limit=limit
    )
    return [task.model_dump(mode="json") for task in tasks]


# ---------------------------- 调度控制 ----------------------------
@mcp_server.tool()
def pause_scheduler() -> dict[str, Any]:
    """暂停调度：队列停止出队，新任务提交会被拒绝，正在执行的任务跑完为止。

    用于「先停一下，我把 Workflow 改完再放行」。暂停后队列里的任务仍是 QUEUED，
    恢复后按原顺序继续执行，不会丢。
    """
    return get_engine_ref().set_scheduler_paused(True)


@mcp_server.tool()
def resume_scheduler() -> dict[str, Any]:
    """恢复调度，排队任务继续执行。"""
    return get_engine_ref().set_scheduler_paused(False)


@mcp_server.tool()
def clear_task_queue() -> dict[str, Any]:
    """清空排队任务：只取消 QUEUED 状态的任务，正在执行的不受影响。

    返回被取消的数量与 task_id 列表（最多 50 个）。这是不可撤销操作。
    """
    return get_engine_ref().clear_task_queue()


@mcp_server.tool()
def get_metrics(
    days: Annotated[int, Field(description="统计最近多少天（1-365）")] = 7,
    top_errors: Annotated[int, Field(description="每个 Workflow 返回前 N 个错误类型")] = 5,
    workflow_limit: Annotated[int, Field(description="最多返回多少个 Workflow")] = 20,
) -> dict[str, Any]:
    """按 Workflow 聚合成功率、P50/P95 与错误 Top，用于判断先修哪个。"""
    return get_engine_ref().get_metrics(
        days=days, top_errors=top_errors, workflow_limit=workflow_limit
    )


# ---------------------------- 经验库 ----------------------------
@mcp_server.tool()
def list_knowledge() -> list[dict[str, Any]]:
    """列出经验库全部条目（scope、标题、标签）。内容由使用者沉淀，不预填。"""
    return get_engine_ref().list_knowledge()


@mcp_server.tool()
def get_knowledge(
    scope: Annotated[str | None, Field(description="主题文件名，如 platform-gwjy；不填表示不限主题")] = None,
    query: Annotated[
        str | None,
        Field(description="关键词，命中标题/标签/正文就返回；不填表示读取该主题全部条目"),
    ] = None,
    limit: Annotated[int, Field(description="最多返回多少条")] = 10,
) -> list[dict[str, Any]]:
    """读取或检索经验。查找已知经验、惯例、踩过的坑时使用。

    返回条目：scope / title / tags / content。scope 与 query 都不填时返回全部条目。
    """
    return get_engine_ref().get_knowledge(scope=scope, query=query, limit=limit)


@mcp_server.tool()
def remember(
    scope: Annotated[str, Field(description="主题文件名（不含 .md），如 my-conventions、debug-pitfalls")],
    content: Annotated[str, Field(description="经验正文，1-3 句即可；写清什么场景下发现的")],
    title: Annotated[str | None, Field(description="条目标题；不填时用正文首行")] = None,
    tags: Annotated[list[str] | None, Field(description="标签，用于检索")] = None,
) -> dict[str, Any]:
    """把一条经验写进知识库。同标题会被更新，不会重复堆积。

    **只在使用者明确要求「记住」或确认过之后才调用**，不要自行决定写入。
    不要写入账号密码、token 等凭证。
    """
    return get_engine_ref().remember_knowledge(scope, content, title=title, tags=tags)


def _with_hints(payload: dict[str, Any], text: str) -> dict[str, Any]:
    """在返回值里附上匹配到的经验条目，供调用方参考。"""
    if not isinstance(payload, dict):
        return payload
    try:
        hints = get_engine_ref().knowledge_hints(text)
    except Exception:
        hints = []
    if hints:
        payload["knowledge_hints"] = hints
    return payload


# ---------------------------- 系统 ----------------------------
@mcp_server.tool()
def get_system_status() -> dict[str, Any]:
    """系统体检：调度器队列/暂停/降级/孤立线程、Profile 概况、Workflow 统计、任务计数、CPU 与内存、鉴权是否开启。

    排查「任务一直排队」「提交被拒」这类问题时先看这里：
    paused 为真表示调度暂停，degraded 为真表示孤立线程超限。
    """
    return get_engine_ref().get_system_status()


# ---------------------------- 资源（只读文档） ----------------------------
_GUIDE_PATH = PROJECT_ROOT / "docs" / "workflow-guide.md"


@mcp_server.resource(
    "workflow://guide",
    name="workflow-guide",
    title="Workflow 编写规范",
    description="manifest 字段、参数规则、execute 契约、TaskContext API、Tab 用法与常见坑",
    mime_type="text/markdown",
)
def workflow_guide() -> str:
    """Workflow 编写规范：写或改 Workflow 前先读这份，避免靠猜。"""
    try:
        return _GUIDE_PATH.read_text(encoding="utf-8")
    except OSError as exc:
        return f"（规范文件缺失，无法读取 {_GUIDE_PATH}: {exc}）"


@mcp_server.tool()
def get_workflow_guide(
    section: Annotated[
        str | None,
        Field(description="可选：只看某一章，传章节号如 '6'（Tab API 白名单）；不传返回全文"),
    ] = None,
) -> str:
    """读取 Workflow 编写规范：manifest 字段、参数规则、execute 契约、TaskContext、
    Tab 可用命令白名单（DrissionPage 版本锁定）、locator 语法、常见坑。

    写或改 Workflow 之前必须先读；客户端不展示 MCP 资源时，用这个工具获取与
    workflow://guide 相同的正文。只关心写页面操作时传 section='6' 看 Tab API。
    """
    text = workflow_guide()
    if not section:
        return text
    marker = f"\n## {section}."
    index = text.find(marker)
    if index < 0:
        titles = [line[3:] for line in text.splitlines() if line.startswith("## ")]
        return f"没有第 {section} 章。可用章节：\n- " + "\n- ".join(titles)
    end = text.find("\n## ", index + len(marker))
    return text[index + 1 : end if end > 0 else len(text)]


#: 挂载到 FastAPI 的子应用（路径前缀由 main.py 的 mount 决定）
mcp_app = mcp_server.streamable_http_app(streamable_http_path="/")
