# Browser Agent Engine

本地单机多 Profile 浏览器自动化引擎。Profile 管身份，Workflow 管能力，Task 管组合，Scheduler 管调度，Executor 管执行。

当前版本：**V1.0 完成**。整体验收已由 `scripts/acceptance.py` 自动化跑通（55/55），覆盖 Profile 独立、并发排队、服务重启恢复、MCP 多客户端、AI 写 Workflow、页面检查等场景。

## 一、进度

| 阶段 | 内容 | 状态 |
|---|---|---|
| 阶段一 | 项目初始化、配置、SQLite、Profile Manager、DrissionPage Executor | 已完成 |
| 阶段二 | Workflow Registry、manifest、参数校验、动态加载、示例 Workflow | 已完成 |
| 阶段三 | Task Manager、Task Scheduler、队列、超时取消 | 已完成 |
| 阶段四 | FastAPI、REST API、MCP Server、Engine Service | 已完成 |
| 阶段五 | Web 管理后台 | 已完成 |
| 阶段六 | 整体联调（`acceptance.py` 自动化验收 + 异常场景） | 已完成（55/55） |

## 二、环境要求

| 项 | 实测环境 |
|---|---|
| 操作系统 | Windows 11 (win32) |
| Python | 3.13.14（要求 3.11+） |
| Chrome | 158.0.8127.89，安装于 `C:\Program Files\Google\Chrome\Application\chrome.exe` |
| Node.js | 20+（仅构建前端需要，运行期不需要） |
| DrissionPage | 4.1.1.4 |

Chrome 路径按「配置 → `CHROME_PATH` 环境变量 → 系统默认安装位置 → PATH」顺序自动查找，找不到时在 `config/settings.json` 的 `browser.executable_path` 显式指定。

## 三、安装

**一键安装（推荐）**：克隆后双击仓库根目录的 `setup.bat`，自动完成虚拟环境创建、Python 依赖安装与前端构建（首次约几分钟）。命令行等价：

```bash
python scripts/setup.py                  # 全量安装
python scripts/setup.py --skip-frontend  # 只装 Python 依赖
```

依赖要求：Python 3.11+；前端构建需要 Node.js——缺失时脚本会跳过并提示，装好后重跑 `setup.bat` 即可补上。

<details>
<summary>手动安装（逐步执行，便于排错）</summary>

```bash
git clone https://github.com/Mevlor/browser-agent-engine.git
cd browser-agent-engine

python -m venv .venv
.venv\Scripts\activate          # PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -U pip    # 旧 pip 在中文 Windows 上会读崩 requirements.txt
pip install -r backend/requirements.txt

cd frontend && npm install && npm run build && cd ..
```
</details>

## 更新

已安装过的机器升级到最新版：双击 `update.bat`（等价于 `git pull` 后重跑安装，
自动补新增依赖、重建前端；本地的 `config/settings.json`、`config/credentials.json`、
任务数据与登录态都不会被覆盖）。命令行手动更新：

```bash
git pull
python scripts/setup.py
```

`config/settings.json` 不入库（默认值见 `config/settings.example.json`），所以 pull
不会和你的本地配置冲突。

## 四、目录结构（当前实际）

```text
Browser Agent Engine/
├── frontend/                           # React + TypeScript + Vite + Ant Design
│   ├── src/
│   │   ├── api/client.ts               # 统一请求封装与错误提取
│   │   ├── components/                 # 状态标签、任务详情抽屉
│   │   ├── layouts/AppLayout.tsx       # 左侧菜单 + 顶栏
│   │   ├── pages/
│   │   │   ├── Dashboard/              # 概览统计 + 系统资源 + 最近任务
│   │   │   ├── Profiles/               # Profile 管理与启停
│   │   │   ├── Workflows/              # 列表/详情/启停/导入
│   │   │   ├── Tasks/                  # 筛选/提交/详情
│   │   │   ├── Logs/                   # 日志与产物
│   │   │   ├── Schedules/              # 计划任务（每天/按间隔自动跑 Workflow）
│   │   │   ├── Credentials/            # 凭据库（写值不回显，Excel 批量导入）
│   │   │   └── Settings/               # 配置热更新
│   │   ├── hooks/usePolling.ts
│   │   ├── App.tsx / main.tsx
│   │   └── types.ts
│   ├── index.html
│   ├── package.json
│   └── vite.config.ts
├── backend/
│   ├── app/
│   │   ├── core/
│   │   │   ├── config.py               # 配置加载与校验
│   │   │   └── engine.py               # Engine Service（唯一业务门面）
│   │   ├── database/                   # SQLAlchemy 连接 + ORM 表
│   │   │   ├── database.py
│   │   │   └── models.py
│   │   ├── managers/
│   │   │   ├── profile_manager.py      # Profile 生命周期（核心）
│   │   │   ├── workflow_registry.py    # Workflow 发现/校验/加载
│   │   │   └── task_manager.py         # 任务持久化与状态机
│   │   ├── scheduler/task_scheduler.py # Profile 队列 + 全局并发 + 超时取消
│   │   ├── executor/drission_executor.py # Tab 交付、按 ID 执行、结果归一化
│   │   ├── api/                        # FastAPI 路由（profiles/workflows/tasks/results/system）
│   │   ├── mcp/server.py               # MCP Server（43 个工具，挂载在 /mcp）
│   │   ├── models/                     # Profile / Workflow / Task / API 数据模型
│   │   ├── main.py                     # FastAPI 入口（lifespan 创建唯一 Engine）
│   │   └── utils/                      # 日志、路径、异常、清理
│   ├── tests/                          # 单元测试 + 真实浏览器测试
│   ├── pytest.ini
│   └── requirements.txt
├── Start-Engine.bat                    # 双击启动托盘（后台服务 + 托盘图标）
├── assets/
│   ├── icon.ico                        # 托盘与快捷方式图标
│   └── icon.png
├── config/
│   ├── settings.example.json           # 配置样例（settings.json 本地生成，不入库）
│   └── profiles.json                   # Profile 初始种子（仅数据库为空时导入；已有数据库不会被覆盖，端口改动需手动迁移）
├── scripts/
│   ├── start.py                        # 启动指定 Profile
│   ├── stop.py                         # 关闭指定 Profile
│   ├── migrate_profile.py              # 迁移已有 Chrome 登录态
│   ├── demo_phase1.py                  # 阶段一验收演示
│   ├── demo_phase2.py                  # 阶段二验收演示
│   ├── demo_phase3.py                  # 阶段三验收演示
│   ├── server.py                       # 启动 HTTP 服务（REST + MCP）
│   ├── tray.py                         # 托盘启动器：图标显示运行状态、菜单启停/复制端点
│   ├── make_icon.py                    # 重新生成 assets/icon.ico
│   ├── install-shortcut.ps1            # 创建桌面快捷方式（带图标）
│   ├── watchdog.py                    # 守护进程（崩溃/僵死/降级自动重启）
│   ├── backup.py                      # 数据库与配置备份
│   ├── run_watchdog.bat / run_backup.bat       # 前台运行入口
│   ├── install_autostart.bat / uninstall_autostart.bat   # 注册/删除计划任务（需管理员）
│   ├── check_mcp.py                    # MCP 连通性自检
│   ├── acceptance.py                   # 整体验收（自动化验收 + 异常场景）
│   └── cli_common.py
├── profiles/                           # 各账号 Chrome 用户数据目录（敏感，已 gitignore）
├── data/browser_agent.db               # SQLite
├── logs/ downloads/ screenshots/       # 运行产物
├── frontend/dist/                      # 前端构建产物（由 FastAPI 直接托管）
├── workflows/                          # Workflow 资产
│   ├── _lib/                           # 公共步骤库（跨 Workflow 复用，非 Workflow）
│   ├── ecommerce/
│   │   ├── export_orders/              # manifest.json + workflow.py + README.md
│   │   └── sync_products/
│   ├── examples/complete_demo/         # 覆盖全部操作的参考实现（离线可跑）
│   └── utility/wait/                   # 调试用：等待/响应取消，验证超时与取消
└── README.md
```

## 五、快速开始

```bash
# 1. 查看 Profile 状态（此时全部 STOPPED，不会启动任何浏览器）
python scripts/start.py --list

# 2. 按需启动一个 Profile，并打开页面
python scripts/start.py account_a --url https://example.com

# 3. 再启动第二个（端口 29323、独立目录）
python scripts/start.py account_b

# 4. 关闭（只关进程，不删用户数据目录）
python scripts/stop.py account_a
python scripts/stop.py --all
```

验收演示（都会真实启动 Chrome，结束后自动关闭）：

```bash
python scripts/demo_phase1.py          # 阶段一：两个 Profile 并发、Workflow 复用
python scripts/demo_phase2.py          # 阶段二：Workflow 清单、参数校验、示例 Workflow 产物
python scripts/demo_phase2.py --keep   # 保留浏览器便于人工查看
python scripts/demo_phase3.py          # 阶段三：排队、并发、超时、取消

# 构建前端（首次需要，约 1 分钟；已用 setup.bat 一键安装则跳过）
cd frontend && npm install && npm run build && cd ..

# 启动 HTTP 服务（REST + MCP + 管理后台 同端口）
python scripts/server.py
# 管理后台 http://127.0.0.1:9000/   API 文档 http://127.0.0.1:9000/docs

# 或者双击 Start-Engine.bat：以托盘方式启动，图标右下角绿点=服务运行中
# 托盘菜单：打开后台/文档/日志、复制 MCP 端点、启动/停止/重启、退出
# 要桌面快捷方式（带图标）执行一次：
#   powershell -ExecutionPolicy Bypass -File scripts\install-shortcut.ps1
```

一键整体验收（会真实启动 Chrome、MCP 客户端与临时服务进程，约 2 分钟）：

```bash
python scripts/acceptance.py
```

前端开发模式（热更新，需先启动后端）：

```bash
cd frontend && npm run dev     # http://127.0.0.1:5173，/api 已代理到 9000
```

提交任务给调度器（阶段三核心能力，提交即返回 task_id）：

```python
from app.core.config import load_settings
from app.managers.profile_manager import ProfileManager
from app.managers.task_manager import TaskManager
from app.managers.workflow_registry import WorkflowRegistry
from app.executor.drission_executor import DrissionExecutor
from app.scheduler.task_scheduler import TaskScheduler

settings = load_settings()
pm = ProfileManager(settings)
registry = WorkflowRegistry(settings)
executor = DrissionExecutor(pm, settings, registry=registry)
tm = TaskManager(pm.db)
scheduler = TaskScheduler(settings, tm, executor, registry, pm)
scheduler.start()

task = scheduler.submit("account_a", "ecommerce/export_orders",
                        {"url": "https://example.com/orders", "start_date": "2026-11-01", "end_date": "2026-11-30"})
print(task.id, task.status)        # task_xxx QUEUED
# 后续用 tm.get_task(task.id) / tm.get_logs(task.id) 查询
```

按 Workflow ID 执行任务（阶段二的核心能力）：

```python
from app.core.config import load_settings
from app.managers.profile_manager import ProfileManager
from app.managers.workflow_registry import WorkflowRegistry
from app.executor.drission_executor import DrissionExecutor

settings = load_settings()
pm = ProfileManager(settings)
registry = WorkflowRegistry(settings)
executor = DrissionExecutor(pm, settings, registry=registry)

result = executor.execute(
    "account_a",
    "ecommerce/export_orders",                      # 走 Registry：加载 + 参数校验
    {"url": "https://example.com/orders", "start_date": "2026-11-01", "end_date": "2026-11-30"},
)
print(result["success"], result["files"])
```

## 六、配置

`config/settings.json`：

| 字段 | 说明 |
|---|---|
| `server.host` / `server.port` | HTTP 服务监听地址，默认只允许本机（改端口需重启） |
| `server.auth_token` | 访问令牌；配置后 `/api/*` 与 `/mcp` 需携带 `X-Auth-Token` 或 `Authorization: Bearer` |
| `server.allow_remote` | 允许监听非回环地址；必须同时配置 `auth_token`，否则启动直接被拒绝 |
| `scheduler.max_concurrent_profiles` | 同时运行的 Profile 数量上限（不由 Profile 总数决定） |
| `scheduler.default_timeout` | 任务默认超时秒数（submit 时可用 `timeout` 覆盖） |
| `scheduler.retry_times` | 自动重试次数上限 |
| `scheduler.auto_retry` | 失败是否自动重试，默认 false（有副作用的 Workflow 慎开） |
| `browser.executable_path` | 留空则自动查找 Chrome |
| `browser.headless` | 默认 false（有头模式） |
| `browser.keep_alive` | true：任务/引擎退出后浏览器继续运行，保留登录态 |
| `browser.launch_timeout` | 启动等待秒数 |
| `browser.extra_args` | 追加 Chrome 启动参数 |
| `storage.*` | 数据库、日志、下载、截图、Profile 根目录、Workflow 根目录（相对项目根解析） |
| `storage.log_retention_days` | 引擎日志保留天数 |
| `storage.artifact_retention_days` | 下载文件、截图与任务日志保留天数，默认 30 |

`config/profiles.json` 只是**初始种子**：仅当数据库 `profiles` 表为空时导入一次，之后以数据库为准。

## 七、核心约束与实现对照

| 约束 | 实现 |
|---|---|
| 不预启动任何浏览器 | 只有 `start_profile()` / `get_browser()` 被调用时才启动；`list_profiles()` 只读数据库 |
| 每个 Profile 独立端口 + 独立用户目录 | `ChromiumOptions.set_local_port()` + `set_user_data_path()`，端口冲突在创建时即拒绝 |
| 同一 Profile 不重复启动 | 启动动作在 Profile 专属线程串行执行；已 RUNNING 且存活则直接返回 |
| 引擎重启后接管旧浏览器 | 端口有监听 → 扫描 Chrome 进程的 `--user-data-dir` 匹配本 Profile → 连接接管，不重复拉起 |
| 不允许两个引擎管同一目录 | 启动时对 `<profile_dir>/.engine.lock` 加独占文件锁，抢不到抛 `ProfileInUse`；进程崩溃时锁由系统释放 |
| 端口被别的程序占用 | 抛 `PortAlreadyInUse` 并释放锁，绝不盲目连接 |
| 浏览器操作串行化 | 每个 Profile 一个专属 `ThreadPoolExecutor(max_workers=1)`，浏览器对象只在该线程创建与操作 |
| 同一 Profile 同时只跑一个任务 | `task_slot()` 提供 Profile 级独占（阻塞等待，可设超时） |
| 关闭浏览器不清数据 | `quit(del_data=False)`，只释放进程与锁，目录与 Cookie 保留 |
| 异常退出可恢复 | 状态查询会动态校验进程/端口，RUNNING 但进程已死则标记 ERROR |
| 单机单引擎 | `Engine.start()` 在数据库同目录抢 `.engine.lock`，第二个实例直接拒绝启动 |
| 强杀顺序 | 先置 `STOPPING` 并保留会话/目录锁 → 按 pid 终止进程树 → 确认进程退出 → 释放锁，避免新 Chrome 与正在退出的进程抢同一 `user_data_path` |
| 磁盘不无限增长 | 启动时与每 6 小时按保留天数清理下载/截图目录与任务日志 |

## 八、模块接口

```python
ProfileManager(settings, database=None, browser_factory=None, seed_path=None)
    list_profiles() -> list[ProfileConfig]
    get_profile(profile_id) -> ProfileConfig
    create_profile(config) -> ProfileConfig
    start_profile(profile_id) -> ProfileRuntimeStatus
    stop_profile(profile_id) -> ProfileRuntimeStatus
    get_profile_status(profile_id) -> ProfileRuntimeStatus
    get_browser(profile_id) -> Chromium            # 仅限 Profile 线程内调用
    open_url(profile_id, url, new_tab=True) -> dict
    run_in_profile_thread(profile_id, func, *args) -> Any
    task_slot(profile_id, timeout=None, task_id=None)  # with 语句
    shutdown(close_browsers=None)

WorkflowRegistry(settings, database=None, workflows_root=None, scan_on_init=True)
    scan_workflows() -> list[WorkflowInfo]        # 重新扫描磁盘并同步数据库
    list_workflows(category=None, enabled_only=False) -> list[WorkflowInfo]
    get_workflow(workflow_id, version=None) -> WorkflowInfo   # 不传 version 取最高版本
    get_workflow_manifest(workflow_id, version=None) -> WorkflowManifest
    validate_workflow(workflow_id, version=None) -> WorkflowValidationResult
    validate_params(workflow_id, params, version=None) -> dict   # 应用默认值 + 类型校验
    resolve_runnable(workflow_id, version=None) -> RunnableWorkflow
    set_enabled(workflow_id, enabled, version=None) -> WorkflowInfo
    read_readme(workflow_id, version=None) -> str | None
    list_errors() -> list[str]

TaskManager(database)
    create_task(profile_id, workflow_id, params, workflow_version="", timeout_seconds=None) -> TaskInfo
    get_task(task_id) / list_tasks(profile_id=..., workflow_id=..., status=..., limit, offset)
    mark_queued / mark_running / mark_success / mark_failed / mark_cancelled / mark_timeout
    reset_for_retry(task_id) / recover_interrupted() -> int
    append_log(task_id, level, message) / get_logs(task_id, limit=None 全部)
    count_by_status() -> dict

TaskScheduler(settings, task_manager, executor, registry, profile_manager,
              auto_retry=None, cancel_grace=10.0,
              abandon_after=20.0, max_orphans=5)
    start() -> int                     # 启动并恢复中断任务，返回被标记的数量
    submit(profile_id, workflow_id, params=None, workflow_version=None, timeout=None) -> TaskInfo
    cancel(task_id) -> TaskInfo
    retry(task_id) -> TaskInfo
    status() -> dict                   # 运行中任务、队列长度、孤立线程数、是否降级
    stop(cancel_running=True, timeout=20)

DrissionExecutor(profile_manager, settings, registry=None, lock_timeout=None)
    create_context(task_id, profile_id, params, workflow_id=None) -> TaskContext
    execute(profile_id, workflow, params, context=None, workflow_id=None) -> dict
        # workflow 可以是 workflow_id 字符串（走 Registry 加载 + 参数校验）
        # 也可以是可调用对象（本地调试用，跳过校验）
```

`TaskContext` 提供：`log()`、`check_cancelled()`、`download_dir`、`screenshot(tab)`、`add_file(path)`（限制在任务下载目录内，防路径穿越）。

### Workflow 编写规范

一个 Workflow 就是一个目录：

```text
workflows/ecommerce/export_orders/
├── manifest.json      # 对外契约
├── workflow.py        # 入口，必须定义 execute(tab, params, context)
└── README.md          # 可选，后台展示用
```

`manifest.json`：

```json
{
  "id": "ecommerce/export_orders",
  "name": "订单导出",
  "version": "1.0.0",
  "category": "ecommerce",
  "description": "导出指定日期范围的订单",
  "entry": "workflow.py",
  "function": "execute",
  "timeout": 1800,
  "max_runtime": 7200,
  "params": {
    "url":            {"type": "string", "required": true, "pattern": "^https?://"},
    "start_date":     {"type": "string", "required": true, "pattern": "^\\d{4}-\\d{2}-\\d{2}$"},
    "end_date":       {"type": "string", "required": true},
    "table_selector": {"type": "string", "default": "table"},
    "max_rows":       {"type": "integer", "default": 1000, "minimum": 1, "maximum": 5000},
    "mode":           {"type": "string", "choices": ["fast", "safe"]},
    "note":           {"type": "string", "allow_blank": true}
  }
}
```

| 规则 | 说明 |
|---|---|
| `id` | 小写字母/数字/下划线/中划线，可用 `/` 分层；同一 `id` 可有多版本目录，`version` 区分 |
| `version` | 必须形如 `1.0.0`；`get_workflow(id)` 不传版本时取最高版本 |
| `entry` | 必须指向 Workflow 目录内的相对路径，禁止 `..` 与绝对路径（防路径穿越） |
| 参数类型 | `string` / `integer` / `number` / `boolean` / `array` / `object` |
| 参数校验 | **严格模式**：缺必填、类型不符（`"5"` / `"true"` 不再自动转换）、多余字段（多半是拼写错误）都会拒绝执行 |
| 空值校验 | `required` 的 string 默认拒绝空串与纯空白；确实允许空值时写 `"allow_blank": true` |
| 内容约束 | `min_length` / `max_length`（string 长度、array 元素数）、`pattern`（string 正则，search 语义）、`minimum` / `maximum`（integer / number 数值范围） |
| 默认值 | 非必填且未给 `default` 时按 `None` 处理；给了 `default` 会自动补全，且必须与声明类型严格一致，否则该 Workflow 直接标记为不合法 |
| 加载方式 | 按文件路径动态导入，按 `mtime` 缓存；修改代码后下一次执行自动重载，`manifest.json` 变更 1 秒内自动重扫 |
| 同目录辅助模块 | 导入期间会把 Workflow 目录临时加入 `sys.path`，可 `from helper import xxx`；不同 Workflow 的同名 `helper` 互不污染 |
| 安全边界 | Workflow 是本地可信 Python 代码，**不要**引入来源不明的脚本；Workflow 内不得操作 Profile / 浏览器生命周期 |
| 依赖注入 | 只用传入的 `tab`、`params`、`context`；产物必须写入 `context.download_dir` 并 `context.add_file()` |
| 响应取消 | 循环/长任务里必须定期调用 `context.check_cancelled()`，否则超时后只能强杀浏览器，任务状态可能停在 RUNNING |
| 页面导航 | `tab.get(url)` 加载失败时**返回 False 而不抛异常**，必须写 `if tab.get(url) is False: raise ...`，否则失败会被当成成功 |
| 长任务超时 | manifest 的 `timeout` 作为该 Workflow 的默认超时（秒）；提交时传 `timeout` 可覆盖，`0` 表示不限制 |
| 最大运行时间 | manifest 的 `max_runtime`（秒）是绝对上限，**心跳也不能突破**；缺省或 `0` 表示不限制 |
| 心跳续期 | 长任务在每处理完一批后调用 `context.heartbeat()`，超时死线从当前时刻再顺延一个窗口；只要还在推进就不会被杀 |

返回值约定：`{"success": bool, "message": str, "data": any, "files": [str]}`；返回 `None` 或非 dict 会被执行器归一化包装。

### 热加载范围

| 改动内容 | 生效方式 |
|---|---|
| `workflow.py` 代码 | 下一次任务自动生效（按文件修改时间判断） |
| 同目录 `helper.py` 等辅助模块 | 下一次任务自动生效，同名模块不会串到其他 Workflow |
| `manifest.json`（参数、名称、版本、入口） | 1 秒内自动重扫，不必重启 |
| 新增 / 删除 Workflow 目录 | 1 秒内自动发现，也可点「重新扫描」或调 `POST /api/workflows/rescan` |
| 调度参数（并发、超时、自动重试、保留天数） | 设置页保存后即时生效（并发上限需无运行/排队任务） |
| 引擎代码、Python 依赖、`config/settings.json` 的端口 | 需要重启服务 |

### 热加载范围

| 改动内容 | 生效方式 |
|---|---|
| `workflow.py` 代码 | 下一次任务自动生效（按文件修改时间判断） |
| 同目录 `helper.py` 等辅助模块 | 下一次任务自动生效，同名模块不会串到其他 Workflow |
| `manifest.json`（参数、名称、版本、入口） | 1 秒内自动重扫，不必重启 |
| 新增 / 删除 Workflow 目录 | 1 秒内自动发现，也可点「重新扫描」或调 `POST /api/workflows/rescan` |
| 调度参数（并发、超时、自动重试、保留天数） | 设置页保存后即时生效（并发上限需无运行/排队任务） |
| 引擎代码、Python 依赖、`config/settings.json` 的端口 | 需要重启服务 |

## 九、任务调度与状态机

### 状态

```text
PENDING ──▶ QUEUED ──▶ RUNNING ──▶ SUCCESS / FAILED / CANCELLED / TIMEOUT
   │           │
   └───────────┴────▶ CANCELLED / FAILED
终态 ──(retry)──▶ QUEUED
```

状态只能通过 `TaskManager` 迁移，API / 调度器都不直接写状态字段；非法迁移抛 `TaskStateError`。

### 调度规则

| 场景 | 行为 |
|---|---|
| 同一 Profile 连续提交 | 第二个 `QUEUED`，第一个结束后按 FIFO 自动开始 |
| 不同 Profile | 并行执行 |
| 达到 `max_concurrent_profiles` | 后到的 Profile worker 阻塞在全局信号量上，任务保持 `QUEUED` |
| 提交时校验 | Workflow 不存在 / 已停用 / 参数不合法 → 直接拒绝，不创建任务记录 |
| 任务超时 | **从 Workflow 真正开始执行时计时**（不含浏览器启动）；到点置取消标记，宽限期（默认 10s）后先尝试异步终止执行线程，失败才强制终止浏览器。心跳会把死线往后推，`timeout=0` 表示不限制 |
| 取消排队任务 | 立即 `CANCELLED` 并移出队列，永不执行 |
| 取消运行任务 | 置取消标记，Workflow 响应后 `CANCELLED`；宽限期后强制终止 |
| 服务重启 | `RUNNING` 标记 `FAILED`（`Interrupted`，可能有副作用，不重跑）；`PENDING` / `QUEUED` 保持原状态并**自动重新入队**，不丢任务 |
| 失败重试 | 默认关闭自动重试；可在「系统设置」开启，失败后最多重试 `retry_times` 次。手动 `retry()` 只接受 `FAILED / TIMEOUT / CANCELLED`，对 `SUCCESS` 返回 409（防止有副作用的 Workflow 重复执行） |

### 并发模型

```text
submit() ──▶ TaskManager(PENDING → QUEUED) ──▶ Profile 队列(deque)
                                                     │
                                        Profile worker 线程（每 Profile 一个）
                                                     │  取得全局信号量
                                                     ▼
                                    DrissionExecutor ──▶ Profile 专属线程 ──▶ Chrome
```

- **同 Profile 串行**：一个 worker 顺序消费队列，天然 FIFO，无需额外锁；
- **跨 Profile 并行**：worker 之间靠 `BoundedSemaphore(max_concurrent_profiles)` 限流；
- **浏览器线程安全**：实际浏览器操作仍在 `ProfileManager` 的专属线程内执行；
- **超时看护**：`threading.Timer` 触发协作式取消；宽限期后先向执行线程注入异步异常（只影响该任务），无法送达时才 `force_kill()` 结束进程树并释放锁；
- **日志落库**：`TaskContext.log()` 通过注入的 `log_sink` 写入 `task_logs`。

## 十、REST API 与 MCP

```bash
python scripts/server.py                 # 默认 http://127.0.0.1:9000
python scripts/server.py --port 8010     # 换端口
```

- Swagger 文档：`/docs`
- MCP 端点：`http://127.0.0.1:9000/mcp`（Streamable HTTP）
- 产物下载：`/files/downloads/<task_id>/...`、`/files/screenshots/<task_id>/...`

**同一进程内只有一个 `BrowserAgentEngine` 实例**，REST 与 MCP 都调用它，因此任务、队列、Profile 状态完全一致。

### REST 接口

| 分类 | 方法 & 路径 | 说明 |
|---|---|---|
| Profile | `GET /api/profiles` | 列表（含运行状态） |
| | `GET /api/profiles/{id}` | 详情 |
| | `POST /api/profiles` | 创建（id/port 校验，重复返回 409） |
| | `PUT /api/profiles/{id}` | 编辑名称/端口/启用（改端口需先停浏览器） |
| | `POST /api/profiles/{id}/start` \| `/stop` | 启动 / 关闭浏览器 |
| | `GET /api/profiles/{id}/status` | 运行状态 |
| Workflow | `GET /api/workflows?category=` | 列表 |
| | `GET /api/workflows/{id}` | 详情（参数定义、README、校验结果） |
| | `POST /api/workflows/import` | 上传 ZIP 导入（分块读取、超 20MB 立即拒绝、防路径穿越、不覆盖已有） |
| | `POST /api/workflows/rescan` | 立即重新扫描 Workflow 目录 |
| `POST /api/workflows/rescan` | 立即重新扫描 Workflow 目录 |
| `GET /api/workflows/export?workflow_id=` | 导出 Workflow ZIP |
| | `POST /api/workflows/{id}/enable` \| `/disable` | 启停 |
| | `POST /api/workflows/{id}/rollback` | 恢复到指定快照（body: `{"snapshot": "..."}`），回滚前自动备份当前版本 |
| Task | `POST /api/tasks` | 提交任务，返回 `task_id` 与初始状态；`timeout` 缺省用 Workflow/系统默认，`max_runtime` 为绝对运行上限（心跳不能突破），两者填 `0` 都表示不限制 |
| | `GET /api/tasks?profile=&workflow=&status=&limit=&offset=` | 列表（`total` 为真实总数，支持翻页） |
| | `GET /api/tasks/batches?profile=&workflow=&status=&schedule_id=&limit=` | 按批次分组：一次计划触发 = 一行（含各状态计数与子任务），手动提交归 `ungrouped` |
| | `POST /api/tasks/batches/{batch}/retry` | 一键重试该批次里失败/超时/取消的任务（逐个返回，单个失败不影响其它） |
| | `GET /api/tasks/{id}` | 详情 |
| | `POST /api/tasks/{id}/cancel` \| `/retry` | 取消 / 重试 |
| Result | `GET /api/tasks/{id}/result` | 结果 + 截图/文件清单 |
| | `GET /api/tasks/{id}/logs` | 任务日志 |
| | `GET /api/tasks/{id}/screenshots` \| `/files` | 产物列表（带下载 URL） |
| | `GET /api/tasks/{id}/archive` | 打包下载全部产物（含 task.json） |
| System | `GET /api/system/status` | Profile/任务/Workflow 统计 + CPU/内存 + 清理状态 |
| | `GET /api/system/metrics?days=7` | 按 Workflow 聚合成功率、P50/P95 耗时、错误类型 Top N；已删除的 Workflow 保留历史并标记 `exists=false` |
| | `GET/PUT /api/system/settings` | 读取 / 热更新配置；返回 `runtime` 实际监听地址，`auth_token` 以 `***` 掩码 |
| | `POST /api/system/cleanup` | 立即按保留策略清理产物与日志 |

错误统一返回：`{"success": false, "error": {"type": "...", "message": "...", "fields": [...]}}`；状态码 400/404/409/422/503 对应参数错误、不存在、状态冲突、校验失败、调度器未运行。

示例：

```bash
curl -X POST http://127.0.0.1:9000/api/tasks   -H "Content-Type: application/json"   -d '{"workflow":"ecommerce/export_orders","profile":"account_a",
       "params":{"url":"https://example.com/orders","start_date":"2026-11-01","end_date":"2026-11-30"}}'
# {"success":true,"task_id":"task_271b17cb79cf","status":"QUEUED"}

curl http://127.0.0.1:9000/api/tasks/task_271b17cb79cf/result
```

### MCP 工具

| 工具 | 参数 | 作用 |
|---|---|---|
| `list_profiles` | - | 列出 Profile 与运行状态 |
| `get_profile_status` | `profile_id` | 单个状态 |
| `start_profile` / `stop_profile` | `profile_id` | 启停浏览器 |
| `list_workflows` | `category?` | Workflow 列表 |
| `get_workflow_info` | `workflow_id`, `version?` | 参数定义 / README / 校验结果 |
| `submit_task` | `workflow`, `profile`, `params?`, `workflow_version?`, `timeout?` | 提交任务 |
| `get_task_status` | `task_id` | 状态 / 耗时 / 错误 |
| `get_task_result` | `task_id` | 结果 + 产物清单 |
| `cancel_task` | `task_id` | 取消 |
| `list_tasks` | `profile?`, `workflow?`, `status?`, `limit?` | 任务列表 |

### MCP 客户端配置

通用 HTTP 配置（Codex / Trae / 其他支持 Streamable HTTP 的客户端）：

```json
{
  "mcpServers": {
    "browser-agent": {
      "type": "http",
      "url": "http://127.0.0.1:9000/mcp"
    }
  }
}
```

Codex CLI（`~/.codex/config.toml`）：

```toml
[mcp_servers.browser-agent]
url = "http://127.0.0.1:9000/mcp"
```

多个客户端连接同一个 URL，服务端仍是同一个调度实例，不会出现多套浏览器管理。

自检（会验证 MCP 工具是否齐全，可选真实提交一个任务）：

```bash
python scripts/check_mcp.py
python scripts/check_mcp.py --submit --profile account_a
```

> 说明：列表型工具返回结构化内容 `{"result": [...]}`；单个对象的工具直接返回对象。MCP 2.x SDK 已把 `FastMCP` 更名为 `MCPServer`，本项目的用法见 `backend/app/mcp/server.py`。

### 给 AI 的操作、失败现场与编辑能力

| 工具 | 用途 |
|---|---|
| `inspect_page` | 在指定 Profile 打开页面，返回可交互元素（a/button/input/select/textarea/`[role]`）与推荐的 **XPath + CSS**，附带可见文本、iframe、截断标记 |
| `get_workflow_source` | 只读返回 manifest、入口代码、辅助模块、README 与内容指纹 `digest`。改代码前先读，避免盲改 |
| `get_failure_context` | 返回失败任务最近一次的诊断、堆栈、参数、DOM 与截图地址 |
| `create_workflow` | 新建 Workflow：写暂存目录 → 校验 → 整体落位，校验失败自动撤销 |
| `update_workflow` | 修改 Workflow：先快照 → 原子写入 → 校验，失败自动恢复上一版；`expected_sha256` 用于并发保护 |
| `list_workflow_history` / `rollback_workflow` | 查看历史快照与回滚；回滚前也会把当前版本存一份 |
| `import_workflow_archive` / `export_workflow_archive` | 以 base64 的 ZIP 导入 / 导出 Workflow，便于迁移与备份 |
| `create_profile` / `update_profile` / `delete_profile` | 新建 / 修改 / 删除 Profile；删除只删记录，**用户数据目录保留** |
| `get_task_logs` / `retry_task` / `get_metrics` | 读日志（limit / offset 翻页、tail 取最后 N 条、level 级别过滤，返回 total 总数）、复用原参数重跑、按 Workflow 看成功率与错误 Top |
| `pause_scheduler` / `resume_scheduler` / `clear_task_queue` | 暂停调度（拒新任务、队列停止出队）、恢复、清空排队任务（不动运行中） |
| `get_system_status` | 调度器队列 / 暂停 / 降级 / 孤立线程、Profile 概况、CPU 与内存、鉴权状态 |
| `list_knowledge` / `get_knowledge` / `remember` | 经验库读写：个人习惯、平台知识、踩过的坑；部分工具返回值会自动附 `knowledge_hints` |

工具总数 43 个，签名里的参数都带 `description`，MCP 客户端会直接展示。

另有只读资源 `workflow://guide`（Workflow 编写规范：manifest 字段、参数规则、execute 契约、TaskContext API、Tab 用法与常见坑），内容来自 `docs/workflow-guide.md`，AI 写代码前应先读。

### 经验库（knowledge/）

存放**使用者自己的**经验：个人习惯、平台知识、调试教训、业务规则。内容由使用过程中沉淀，不预填；项目的技术约定写在本 README，不放进去。

- 格式：每个主题一个 `.md`（scope 即文件名），条目用 `## 标题` 分段，可选一行 `tags: [...]`，详见 `knowledge/README.md`
- 读写：`list_knowledge` / `get_knowledge(scope?, query?)` / `remember(scope, content, title?, tags?)`；同标题会被更新
- 自动附带：`get_failure_context`、`inspect_page`、`get_workflow_source`、`update_workflow` 的返回值会带 `knowledge_hints`（按上下文匹配到的相关条目），供参考、不强制使用
- 隐私：`knowledge/*.md` 不进 git（只有 `README.md` 与 `_example.md` 提交），个人经验不会随公开仓库外泄；跨机器迁移时手动拷贝该目录

`inspect_page` 的选择器规则：`id` > `name` > `data-*` > `aria-label` > 精确文字；不使用 `//div[3]/div[2]` 这类位置路径，也不会把哈希 class（`css-xxx`、`sc-xxx`、长随机串）放进 CSS 建议。单次最多返回 80 个元素，整页文本截断到 1500 字。

失败现场与截图同名，落在 `screenshots/<task_id>/`：

- `failure_xxx.json`：诊断、错误类型与堆栈、参数（口令字段打码）、URL/标题、DOM 与截图文件名
- `failure_xxx.html`：**只在「元素找不到」时保存**，完整渲染后的 DOM，上限 2MB
- `failure_xxx.png`：截图

诊断顺序固定为 **登录态 → 元素 → 导航 → 浏览器 → 业务 → 未知**：登录失效的页面上同样找不到目标按钮，先判元素会把 AI 引向错误的选择器。分类为 `auth_expired`、`selector_not_found`、`navigation_failed`、`browser_error`、`business_error`、`unknown`，每类都带一句 `advice` 说明该不该改代码。

**写入规则**：

- 每次写入前把整个目录复制到 `workflows/.history/<id>/<时间戳>-<短UUID>/`，每个 Workflow 保留最近 20 份，超出自动删除最旧的（按数量裁剪，不参与 `artifact_retention_days` 的按天清理）；快照里的 `manifest.json` 不会被 Registry 当成新 Workflow 扫到
- 写入走「临时文件 + `os.replace`」，避免 Registry 的每秒扫描读到半截文件
- 校验不通过（entry 不存在、参数模型非法等）会**恢复上一版并返回错误**，不留坏文件；恢复本身失败时会保留快照并在错误信息里给出快照名，需要人工处理
- 内容指纹覆盖 `manifest.json`、`README.md` 与全部 `.py`，返回完整 SHA256；修改时传入旧指纹会被拒绝（409）
- `workflow.write_enabled=false` 时，创建/修改/回滚直接拒绝，读能力不受影响；可改 `config/settings.json`，也可调 `PUT /api/system/settings {"workflow_write_enabled": false}` 即时关闭

> 写权限只在 MCP 暴露；前端仍为只读，REST 只提供 `POST /api/workflows/{id}/rollback` 一个写入口。

**权限边界**：开启写权限意味着 AI 能在本机 `workflows/` 下写入可执行 Python，等同于给它本机代码执行能力。服务默认只监听 `127.0.0.1`，对外监听必须同时配置 `auth_token`（`scripts/server.py` 会直接拒绝）。只接可信的 MCP 客户端；`inspect_page` 能打开浏览器可达的任意地址，包括内网与本机服务，不要把它当成只访问公网的检查接口。

## 十一、Web 管理后台

构建后由 FastAPI 直接托管：`http://127.0.0.1:9000/`。开发模式见「五、快速开始」。

| 页面 | 内容 |
|---|---|
| Dashboard | 概览统计、CPU/内存、产物清理状态、近 7 天运行指标（按 Workflow 的成功率 / P50 / P95 / 失败 Top）、最近任务 |
| Profile 管理 | 列表、运行状态、PID、当前任务、调试地址、启动/关闭、新建 Profile |
| Workflow 资产 | 列表（按新建时间倒序）、参数数量、有效性、启停开关、详情弹窗（概览 / README 渲染 / 只读代码）、ZIP 导入 |
| 公共步骤库（独立页） | `_lib` 模块列表、被哪些 Workflow 引用、在线编辑；保存后引用方热重载（不在快照范围） |
| 列表搜索 | Profile / Workflow / 任务 / 计划 / 公共库 / 日志六处统一搜索框（同款样式，任务与流程走服务端过滤） |
| 计划任务 | 一条计划绑定多个账号（公共参数 + 账号级覆盖），到点各提交一个任务、共享批次；同一浏览器可配多行账号（用账号字段如 shop 区分，排队串行）；支持立即运行与任务记录 |
| Task 任务中心 | 双视图：按批次分组（一次计划触发 = 一行，展开看各账号）或平铺；支持筛选、提交、取消、重试、详情弹窗（概览 / 日志 / 结果与产物） |
| 日志与结果 | 已从侧边栏移除（日志/下载/截图并入任务详情弹窗）；直链 /logs 仍可访问 |
| 系统设置 | 并发上限、默认超时、重试次数、保活/无头、**任务结束关闭浏览器（省内存）**、下载与截图目录、日志保留天数、访问令牌（保存/测试/清除） |

交互约定：

- **轮询而非 WebSocket**：Dashboard 3s、Profile 4s、任务列表 4s、任务详情 2s；页面隐藏时暂停请求。
- **提交任务动态表单**：选择 Workflow 后按 manifest 的 `params` 生成控件（string / integer / number / boolean / array / object / choices），提交前由后端再次校验。
- **状态配色**：RUNNING 蓝、SUCCESS 绿、QUEUED 金、FAILED 红、TIMEOUT 橙、STOPPED 灰。
- **任务详情抽屉**：概览（含错误堆栈、参数）/ 日志 / 结果与产物（文件下载、截图预览），运行中自动刷新。
- 仅适配桌面浏览器，未做移动端。

构建产物托管规则：`frontend/dist` 存在时挂载到 `/`，未知前端路由回落到 `index.html`；`/api/*` 与 `/files/*` 的 404 仍返回 JSON，不会被前端页面吞掉。

## 十二、登录态迁移

```bash
python scripts/migrate_profile.py \
  --source "C:\Users\Admin\AppData\Local\Google\Chrome\User Data" \
  --profile account_d --port 9225 --name "账号 D"
```

脚本会：检测该目录是否仍被 Chrome 占用（占用则拒绝）→ 复制到 `profiles/account_d`（跳过缓存与单实例锁）→ 创建 Profile 记录。原始目录不会被修改或删除。迁移后建议 `python scripts/start.py account_d --url <目标站点>` 人工确认登录状态。

## 十三、测试

```bash
cd backend

# 单元测试（不需要 Chrome，使用 FakeBrowser 替身）
python -m pytest -q

# 真实浏览器集成测试（会真的启动两个 Chrome）
BROWSER_AGENT_LIVE=1 python -m pytest tests/test_live_profiles.py -v
```

实测结果（2026-11-29）：

| 项 | 结果 |
|---|---|
| 单元测试 | 294 passed, 9 skipped（含审查修复回归、示例 Workflow 守护、任务中心批次分组、一条计划多账号扇出等） |
| 真实浏览器测试 | 9 passed（profiles 6 + scheduler 3） |
| HTTP / MCP 联调 | REST 提交真实任务 → SUCCESS；MCP 43 个工具齐全，`inspect_page` 在真实百度页面返回 89 个候选元素与 XPath/CSS 建议，`create/update/rollback` 全链路可用，`submit_task` 真实执行成功 |
| 前端构建 | `tsc -b && vite build` 通过（JS 1.28MB / gzip 410KB） |
| 前端实机验证 | 无头 Chrome 加载 4 个页面；通过界面提交 `utility/wait` → SUCCESS，抽屉显示 6 条日志与参数 |
| 整体验收脚本 | `scripts/acceptance.py` 55/55 通过（含 MCP 三客户端、页面检查、AI 写 Workflow、硬杀进程恢复） |
| 本轮加固 | 空参/严格类型拦截、错误摘要脱敏、helper 热加载补全、指标聚合、清理状态可见、时间字段带时区 |
| 阶段一演示 | 全部通过；两个 Profile 并发启动 1.47s；两个任务并发 2.35s |
| 阶段二演示 | 全部通过；同一 `export_orders` 在 account_a/account_b 并发执行，日期过滤 4→2 行 |
| 阶段三演示 | 全部通过；同 Profile 第二个任务 QUEUED；跨 Profile 重叠执行（两个 2s 任务 2.67s）；超时 2.19s 置 TIMEOUT；取消 0.12s 置 CANCELLED |

`tests/test_workflows.py` 覆盖：manifest 解析与非法定义、entry 路径穿越拦截、重复 id+version、版本选择、参数默认值/严格类型/多余字段/choices/空串/长度/正则校验、非法 default 标记为不合法、启停持久化、磁盘删除后同步清理、动态加载（含同目录辅助模块热加载）、语法错误报错、按 ID 在两个 Profile 上执行。

`tests/test_scheduler.py` 覆盖：提交校验（未知 Workflow / 非法参数 / 停用 Profile / 停用 Workflow）、同 Profile FIFO 排队、跨 Profile 并发、全局并发上限、排队与运行中取消、超时、忽略取消时强制终止、手动重试、重启中断恢复、非法状态迁移、日志落库、列表筛选。

`tests/test_api.py` 覆盖：系统状态/配置热更新（忙时拒绝）、Profile 增查与启停、Workflow 列表/详情/启停、ZIP 导入与路径穿越拦截、任务提交/轮询/结果/日志/产物下载、参数校验错误映射、排队取消、失败重试、MCP 工具与 REST 共用同一 Engine、空参与严格类型被 400 拒绝、错误摘要不含堆栈与本机路径（堆栈仅进日志）、指标聚合、令牌鉴权。

`tests/test_inspection.py` 覆盖：页面检查返回体组装、裸 XPath 自动补 `xpath:` 前缀、等待目标缺失时标记 `wait_for_found=false`、非 http 地址拒绝、页面打不开与脚本返回异常。

`tests/test_failure_context.py` 覆盖：六类诊断判定与顺序（登录页优先于元素缺失）、普通页面右上角「登录」按钮不误判、密码框 + 登录字样才判登录失效、仅元素类错误保存 DOM、参数口令字段打码。

`tests/test_workflow_editing.py` 覆盖：创建后落盘与扫描、重复 id 拒绝、语法错误不落盘、校验失败撤销创建、更新生成快照与 diff、校验失败恢复上一版、过期指纹被拒绝、回滚恢复内容与回滚前备份、快照 manifest 不被当成新 Workflow、写权限关闭后只读仍可用。

`tests/test_paths.py` 覆盖：单层文件名接受与拒绝（路径分隔符、`.`/`..`、前后空格、结尾点、Windows 保留设备名），以及目录包含判断。

`tests/test_live_scheduler.py` 覆盖：真实 Chrome 下的同 Profile 排队、跨 Profile 重叠执行、执行超时。

`tests/test_live_profiles.py` 覆盖：两个独立 Profile 并发启动、端口/目录/进程互不相同、同一 Workflow 在两个 Profile 上复用、localStorage 关闭重启后保留、关闭后进程回收、引擎重启接管同一浏览器进程、真实示例 Workflow 产物正确。

### 自动化验收结果

`python scripts/acceptance.py` 实测 **55/55 通过**（2026-11-30）：

| 验收项 | 结果与关键数据 |
|---|---|
| 1. Profile 独立性 | 通过：29322/29323 端口、目录、进程均不同 |
| 2. Workflow 解耦 | 通过：同一 `export_orders` 在 A/B 上各导出 2 行，产物齐全 |
| 3. 不同 Profile 并发 | 通过：两个 2s 任务重叠执行，总耗时 3.16s |
| 4. 相同 Profile 排队 | 通过：第二个 QUEUED，按 FIFO 依次成功 |
| 5. 服务重启 | 通过：记录保留、attempts 不变、目录存在、重启后仍 RUNNING 且新任务可跑；排队任务重启后自动继续 |
| 5b. 崩溃恢复（硬杀进程） | 通过：运行中任务标记 `FAILED(Interrupted)`，错误信息含「服务重启」 |
| 6. 多个 AI 客户端 | 通过：3 个 MCP 会话并发提交、43 个工具一致、任务同队列串行 |
| 7. Web 后台 | 通过：首页/SPA 路由/文档/静态资源均可访问 |
| 8. 异常场景 | 通过：参数校验 400、未知 Workflow 404、停用 Workflow 409、超时 TIMEOUT、取消 CANCELLED、浏览器被杀后状态识别并可重新拉起 |

## 十四、故障排查

| 现象 | 原因与处理 |
|---|---|
| `端口 29322 已被占用` | 该端口有其他程序（或另一个 Chrome）在监听。换端口或先关闭占用进程；引擎不会盲目接管非本 Profile 的浏览器 |
| 浏览器启动报「用户文件夹没有和已打开的浏览器冲突」 | 多半不是目录问题：调试端口被其他程序的临时连接抢占时，Chrome 会静默放弃调试端口，之后只报连接失败。把 Profile 端口改到系统动态端口范围之外（`netsh int ipv4 show dynamicport tcp` 查看范围，Windows 默认 49152 起，但被某些工具改小过），或稍后重试 |
| `Profile 目录已被其他引擎实例锁定` | 另一个引擎正在管理该 Profile。确认没有第二个引擎在运行；引擎崩溃后锁会由操作系统自动释放，残留的 `.engine.lock` 文件本身无害 |
| `未找到 Chrome` | 在 `config/settings.json` 填 `browser.executable_path`，或设置 `CHROME_PATH` |
| 首次启动某个新 Profile 较慢 | 全新用户数据目录需要初始化，通常 3–5 秒；后续启动与任务复用会快很多 |
| 脚本退出后浏览器也退出了 | 若在 IDE/终端的受限作业（job object）中运行，子进程可能随作业结束被回收；在普通命令行终端运行即可保活 |
| 元素查找卡 10 秒后报 `ElementNotFoundError` | DrissionPage 默认元素等待 10 秒。Workflow 中显式传 `timeout=1` 之类的短超时，或用 `run_js` 直接取值 |
| `tab.get()` 后马上取元素为空 | 用 `tab.wait.doc_loaded()` 等待文档加载完成 |
| `Workflow 参数校验失败: ... Field required` | 必填参数缺失；`WorkflowParamError.errors` 里有字段级明细 |
| `Workflow 参数校验失败: ... 不能为空或纯空白` | required 的 string 传了空串；确实需要空值请在 manifest 加 `"allow_blank": true` |
| `Workflow 参数校验失败: ... Input should be a valid integer` | 严格模式不接受 `"5"` 这类字符串数字，请按 JSON 类型传 `5` |
| 任务 `error` 只有一行摘要 | 有意为之：完整堆栈在任务日志里（已脱敏，项目路径显示为 `<project>/`） |
| `retry` 返回 409 且提示已成功 | 成功任务不允许重试；确需再跑请重新提交任务 |
| 任务跑很久没有输出 | 用 `context.heartbeat()` 续期；没有心跳且超过 `timeout` 会被当作无进展终止 |
| `Workflow 参数校验失败: ... Extra inputs are not permitted` | 传了 manifest 未定义的参数（多为拼写错误），严格模式直接拒绝 |
| `Workflow 不存在或未通过校验` | 检查 `workflow_id` 拼写、`manifest.json` 是否合法、`entry` 文件是否存在；`registry.list_errors()` 与 `validate_workflow()` 可定位 |
| `Workflow 已停用` | 该 Workflow 被 `set_enabled(false)` 停用，启用后即可执行 |
| 改了 `workflow.py` 但行为没变 | 执行器按 `mtime` 缓存模块；确认修改已保存，或调用 `registry.scan_workflows()` 强制重扫 |
| 任务一直 `QUEUED` | 该 Profile 有任务在执行，或已达到 `max_concurrent_profiles`；`scheduler.status()` 可看到排队长度 |
| 任务 `TIMEOUT` 但浏览器还在 | 宽限期内 Workflow 未响应取消，调度器已强制结束进程树（日志有「强制终止」记录），下一次任务会重新拉起浏览器 |
| 服务重启后任务变成 `FAILED` | 属于预期：`RUNNING` 的任务标记 `Interrupted`（可能已有副作用，不自动重跑）；`PENDING` / `QUEUED` 会保留并在启动后自动重新入队 |
| 启动服务报端口被占用（9000） | `python scripts/server.py --port 8010`，或改 `config/settings.json` 的 `server.port` |
| MCP 客户端连不上 `/mcp` | 确认服务已启动且地址带 `/mcp`；先用 `python scripts/check_mcp.py` 自检；客户端需支持 Streamable HTTP |
| MCP 工具返回的是 `{"result": [...]}` | 列表型工具的结构化返回格式，取 `result` 字段即可 |
| PUT `/api/system/settings` 返回 409 | 调整并发上限时存在运行中/排队任务，等空闲后重试（其他配置不受影响） |
| 打开 `/` 返回一段 JSON 而不是后台页面 | 前端未构建：`cd frontend && npm install && npm run build`，然后重启服务 |
| 后台页面空白或样式错乱 | 浏览器控制台看资源 404；确认 `frontend/dist` 是最新构建，强刷（Ctrl+F5） |
| 后台一直显示「引擎未连接」 | 后端未启动或端口不一致；开发模式确认 Vite 代理指向 `127.0.0.1:9000` |
| 改了前端代码刷新没变化 | 生产模式需重新 `npm run build`；开发请用 `npm run dev` |
| 任务失败想复现 | 失败截图在 `screenshots/<task_id>/`，异常堆栈与 URL 记录在 `WorkflowExecutionError` 与 `logs/engine.log` |

## 十五、运维（守护 / 自启 / 备份 / CI）

### 守护进程

```bash
python scripts/watchdog.py                  # 守护配置文件里的端口
python scripts/watchdog.py --port 8010      # 守护指定端口
python scripts/watchdog.py --max-restarts 10
```

守护进程把 `server.py` 当子进程管理，三种情况会重启：

| 情况 | 判定 | 行为 |
|---|---|---|
| 崩溃 | 子进程退出 | 指数退避重启（1s→2s→4s…上限 60s），稳定运行 5 分钟后重新计数 |
| 僵死 | `/healthz` 连续 3 次失败且超过启动宽限期（60s） | 结束进程并重启 |
| 调度器降级 | `scheduler.degraded=true` **且没有运行中任务** | 重启进程，释放卡死的执行线程 |

> 降级重启会等到没有运行中任务才执行，所以不会打断正在跑的 Profile；**排队中的任务会保持 `QUEUED` 并在重启后自动继续**，前端无需重新提交。

日志：`logs/watchdog.log`（5MB × 3 滚动），服务输出在 `logs/server.out.log`。前台运行用 `scripts\run_watchdog.bat`，关掉窗口即同时停止服务。

### 开机自启

以**管理员**身份运行一次：

```text
scripts\install_autostart.bat     # 注册 BrowserAgentEngine（登录时启动守护）+ BrowserAgentBackup（每天 03:00 备份）
scripts\uninstall_autostart.bat   # 删除这两个计划任务
```

默认守护配置文件里的端口（`config/settings.json` 的 `server.port`）。两个脚本只用相对路径，可放在任意目录。

### 数据库备份与恢复

```bash
python scripts/backup.py                 # 备份到 data/backups/，保留最近 14 份
python scripts/backup.py --keep 30 --dir ./backups
```

- 使用 SQLite 在线备份 API，**服务运行中也能备份**，备份后自动做 `integrity_check`；
- 每份备份是一个目录：`browser_agent.db` + `settings.json`；
- 恢复：停服务 → 用备份目录里的文件覆盖 `data/browser_agent.db` → 启动。

### 持续集成

`.github/workflows/ci.yml`（项目当前不是 git 仓库，推送到 GitHub 后生效）：

- Backend（windows-latest）：安装依赖 → `ruff check` → `pytest`（真实浏览器用例默认跳过）；
- Frontend（ubuntu-latest）：`npm ci` → `npm run build`。

本地等价命令：

```bash
ruff check backend/app backend/tests scripts --select E,F,W,B --ignore E501,B008
cd backend && python -m pytest -o addopts="" -q
cd frontend && npm run build
```

## 十六、已知限制

| 限制 | 说明 |
|---|---|
| 鉴权是可选的最小实现 | 默认无令牌、只监听 `127.0.0.1`；对外监听必须显式开启 `allow_remote` 并配置 `auth_token`。`/api/*`、`/mcp` 走 `X-Auth-Token`，`/files/*` 走 10 分钟有效的签名链接（API 返回的 URL 已带 `exp`/`sig`）。令牌是单一共享密钥，没有用户体系与权限分级 |
| 卡死线程优先异步终止，极端情况才放弃 | 超时后先协作取消；宽限期结束仍未退出时，向**该任务的执行线程**注入异步异常（`PyThreadState_SetAsyncExc`），只影响这一个任务，Profile 线程与其他 Profile 不受影响，任务标 `TIMEOUT`。仅当线程卡在单个无超时的 C 调用里（如裸 `socket.recv`、无超时锁）时异常送不到，才退回「强杀浏览器 → 宽限 `abandon_after` 后放弃」，此时计入 `orphaned_threads`；累计 `max_orphans`（默认 5）后调度器降级，由 `scripts/watchdog.py` 在空闲时重启释放。**这是最后的应急手段**：异步异常只是请求，若 Workflow 自己 `except BaseException` 吞掉或正持有锁做多步写入，无法保证业务操作没有半成品 |
| 强杀失败时 Profile 进入隔离态 | 强制终止后必须确认进程真正退出才释放目录锁。10 秒内未退出时 Profile 停在 `STOPPING`，保留锁与 `pid`、拒绝新任务（409），直到重试强杀成功或进程自行退出；进程消失后下一次启动自动解除隔离。不复用「杀不掉还放行」的行为，避免两个 Chrome 同时写同一个 `user_data_path` |
| 单实例锁按数据库目录 | 同一数据库只允许一个引擎实例；换端口不能绕过，也不支持多机共享同一数据库 |
| 任务记录不做清理 | 产物与日志按保留天数清理，但 `tasks` 表长期保留（用于历史查询） |

## 十七、后续可选增强

第一版功能已闭环，以下按优先级排列，可按需实施：

1. **真实业务适配**：把示例 Workflow 的选择器替换成实际店铺后台，用真实账号跑一轮「导出订单 + 同步商品」，确认登录态、下载与失败截图符合预期。这是唯一还没用真实站点验证的部分。
2. **真实三客户端联调**：验收脚本已模拟 3 个 MCP 会话；把同一个 `http://127.0.0.1:9000/mcp` 配到 Codex / Trae / WorkBuddy 再跑一遍更稳妥。
3. **Workflow 子进程隔离（v1.1）**：把 Workflow 执行搬到独立子进程，卡死时直接 `terminate()`，不再依赖线程异步异常。代价是 `browser` 不能跨进程传递（子进程自行连 CDP）、日志/产物/心跳走 IPC、每任务多一次进程启动开销。
4. **稳定性打磨**：超时任务的浏览器回收时机、Chrome 异常退出后的自动重连策略、SQLite 与日志的长期增长清理。
5. **可选增强**：任务日志 SSE 推送（当前 2s 轮询已够用）、Workflow 选择器的可视化调试、任务执行录屏。

> 已完成的功能补齐：Workflow 导出 ZIP、`launch_timeout` 生效、服务单实例锁、产物/日志按 30 天清理（可配置）、Profile 编辑、任务真实分页、产物打包下载。
