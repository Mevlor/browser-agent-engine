"""DrissionPage Executor：把浏览器 Tab 交给 Workflow 执行。

职责边界：
- 只操作 Task 指定的 Profile，不决定任务该用哪个 Profile；
- 负责获取 Profile 独占、打开任务 Tab、调用 Workflow 入口、归一化结果、收集失败现场；
- 浏览器对象的创建与使用全部发生在 Profile 专属线程内。
"""

from __future__ import annotations

import threading
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from loguru import logger

from ..core.config import Settings
from ..managers.profile_manager import ProfileManager
from ..managers.workflow_registry import WorkflowRegistry
from ..utils.errors import TaskCancelled, WorkflowExecutionError, WorkflowLoadError
from ..utils.labels import profile_label, workflow_label
from ..utils.paths import ensure_dir, is_within
from .failure_context import capture_failure
from .print_route import bind as bind_print
from .print_route import install as install_print_route
from .print_route import unbind as unbind_print

WorkflowCallable = Callable[[Any, dict[str, Any], "TaskContext"], Any]


@dataclass
class TaskContext:
    """传给 Workflow 的运行时上下文。

    Workflow 只能通过它写日志、取目录、检查取消，不能借此操作 Profile 生命周期。
    """

    task_id: str
    profile_id: str
    params: dict[str, Any]
    download_dir: Path
    screenshot_dir: Path
    #: Profile 显示名称（取自引擎配置，仅供日志/产物命名；缺失时为空串）
    profile_name: str = ""
    workflow_id: str | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event)
    files: list[str] = field(default_factory=list)
    log_lines: list[str] = field(default_factory=list)
    #: 日志落库回调（由调度器注入），签名为 (level, message)
    log_sink: Callable[[str, str], None] | None = None
    #: 心跳回调（由调度器注入），签名为 (extend_seconds | None)
    heartbeat_sink: Callable[[int | None], None] | None = None
    #: 任务真正开始执行的回调（由调度器注入，用于把超时起点从"提交"改为"开始执行"）
    started_sink: Callable[[], None] | None = None

    # ---- 心跳 / 开始 ----
    def mark_started(self) -> None:
        """通知调度器 Workflow 已真正开始执行，超时从这里起算。"""
        if self.started_sink is not None:
            try:
                self.started_sink()
            except Exception:
                pass

    def heartbeat(self, extend: int | None = None) -> None:
        """上报"任务仍在推进"，把超时死线从当前时刻往后推。

        长任务（分页导出、批量同步）应在每处理完一批后调用一次；
        不传 extend 时按该任务当前的一次超时窗口顺延。
        没有配置超时（timeout=0）时调用无副作用。
        """
        if self.heartbeat_sink is not None:
            try:
                self.heartbeat_sink(extend)
            except Exception:  # 心跳失败不能影响任务执行
                pass

    # ---- 日志 ----
    def log(self, message: str, level: str = "INFO") -> None:
        level = level.upper()
        self.log_lines.append(f"[{datetime.now().isoformat(timespec='seconds')}] {level} {message}")
        logger.bind(module="workflow", task_id=self.task_id).log(level, message)
        if self.log_sink is not None:
            try:
                self.log_sink(level, message)
            except Exception:
                pass

    # ---- 取消 ----
    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def cancel(self) -> None:
        self.cancel_event.set()

    def check_cancelled(self) -> None:
        if self.cancelled:
            raise TaskCancelled(self.task_id)

    # ---- 产物 ----
    def add_file(self, path: str | Path) -> str:
        """登记任务产物，路径必须位于任务下载目录内（防路径穿越）。"""
        p = Path(path).resolve()
        if not is_within(p, self.download_dir):
            raise ValueError(f"产物必须位于任务下载目录 {self.download_dir} 内: {p}")
        if not p.exists():
            raise FileNotFoundError(f"产物不存在: {p}")
        entry = str(p)
        if entry not in self.files:
            self.files.append(entry)
        return entry

    def screenshot(self, tab: Any, name: str = "screenshot") -> str | None:
        """保存截图，失败不阻断主流程。"""
        try:
            ensure_dir(self.screenshot_dir)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
            path = Path(self.screenshot_dir) / f"{name}_{stamp}.png"
            tab.get_screenshot(path=str(path))
            return str(path)
        except Exception as exc:
            logger.bind(module="workflow", task_id=self.task_id).warning(f"截图失败: {exc}")
            return None


class DrissionExecutor:
    def __init__(
        self,
        profile_manager: ProfileManager,
        settings: Settings,
        registry: WorkflowRegistry | None = None,
        lock_timeout: float | None = None,
    ):
        self._pm = profile_manager
        self._settings = settings
        self._registry = registry
        self._lock_timeout = (
            float(lock_timeout) if lock_timeout is not None else float(settings.scheduler.default_timeout)
        )
        self._log = logger.bind(module="executor")
        # Workflow 的 print 默认进任务日志：进程内包装一次，线程级归属
        install_print_route()

    def create_context(
        self,
        task_id: str,
        profile_id: str,
        params: dict[str, Any],
        workflow_id: str | None = None,
    ) -> TaskContext:
        try:
            profile_name = self._pm.get_profile(profile_id).name
        except Exception:  # 配置缺失不能拦住任务创建，名称只是展示用
            profile_name = ""
        return TaskContext(
            task_id=task_id,
            profile_id=profile_id,
            params=dict(params),
            download_dir=ensure_dir(self._settings.downloads_dir / task_id),
            screenshot_dir=ensure_dir(self._settings.screenshots_dir / task_id),
            profile_name=profile_name,
            workflow_id=workflow_id,
        )

    def execute(
        self,
        profile_id: str,
        workflow: WorkflowCallable | str,
        params: dict[str, Any] | None = None,
        context: TaskContext | None = None,
        workflow_id: str | None = None,
    ) -> dict[str, Any]:
        """执行 Workflow。

        workflow 既可以是可调用对象（便于本地调试），
        也可以是 workflow_id 字符串（走 Registry 加载 + 参数校验）。
        """
        params = dict(params or {})

        if isinstance(workflow, str):
            if self._registry is None:
                raise WorkflowLoadError(workflow, "执行器未配置 WorkflowRegistry，无法按 ID 解析")
            runnable = self._registry.resolve_runnable(workflow)
            workflow_id = runnable.info.id
            params = self._registry.validate_params(runnable.info.id, params, runnable.info.version)
            target: WorkflowCallable = runnable.callable
            self._log.info(f"加载 Workflow {runnable.info.id}@{runnable.info.version}")
        elif callable(workflow):
            target = workflow
        else:
            raise TypeError("workflow 必须是可调用对象或 workflow_id 字符串")

        if context is None:
            task_id = f"adhoc_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')[:-3]}"
            context = self.create_context(task_id, profile_id, params, workflow_id)
        elif workflow_id:
            context.workflow_id = workflow_id

        context.check_cancelled()
        # 按需启动：只有真正要跑任务时才拉起浏览器
        self._pm.start_profile(profile_id)

        with self._pm.task_slot(profile_id, timeout=self._lock_timeout, task_id=context.task_id):
            return self._pm.run_in_profile_thread(
                profile_id, self._execute_in_thread, profile_id, target, params, context
            )

    # ---------------------------- 内部实现 ----------------------------
    def _execute_in_thread(
        self,
        profile_id: str,
        workflow: WorkflowCallable,
        params: dict[str, Any],
        context: TaskContext,
    ) -> dict[str, Any]:
        browser = self._pm.get_browser(profile_id)
        tab = browser.new_tab()
        context.log(
            f"任务开始: workflow={workflow_label(self._registry, context.workflow_id) or '-'} "
            f"profile={profile_label(self._pm, profile_id)}"
        )
        # 到这里浏览器与 tab 都就绪，超时从此刻起算（不含启动时间）
        context.mark_started()

        try:
            context.check_cancelled()
            # Workflow（含其 import 的 helper 模块）里的 print 进任务日志
            bind_print(lambda message: context.log(message))
            try:
                result = workflow(tab, params, context)
            finally:
                unbind_print()
            context.check_cancelled()
        except TaskCancelled:
            context.log("任务被取消", "WARNING")
            raise
        except Exception as exc:
            raise self._wrap_failure(tab, context, exc) from exc
        finally:
            self._close_tab(tab)

        normalized = self._normalize(result, context)
        context.log(f"任务完成: success={normalized.get('success')}")
        return normalized

    def _wrap_failure(self, tab: Any, context: TaskContext, exc: Exception) -> WorkflowExecutionError:
        url = None
        try:
            url = tab.url
        except Exception:
            pass

        screenshot = context.screenshot(tab, "failure")
        tb = traceback.format_exc()
        message = f"{type(exc).__name__}: {exc}"
        context.log(f"任务失败: {message} (url={url})", "ERROR")
        self._log.error(f"任务 {context.task_id} 执行失败: {message}")

        # 采集失败现场：诊断 + （仅元素类错误）DOM，采集失败不能盖过原始异常
        snapshot: dict[str, Any] = {}
        try:
            snapshot = capture_failure(
                context, tab, exc, screenshot=screenshot, traceback_text=tb
            )
            diagnosis = snapshot.get("diagnosis") or {}
            context.log(
                f"失败诊断: {diagnosis.get('code', '-')}（{diagnosis.get('confidence', '-')}）",
                "WARNING",
            )
        except Exception as capture_exc:
            self._log.warning(f"任务 {context.task_id} 失败现场采集失败: {capture_exc}")

        return WorkflowExecutionError(
            message,
            error_type=type(exc).__name__,
            url=url,
            screenshot=screenshot,
            traceback_text=tb,
            details={
                "task_id": context.task_id,
                "profile_id": context.profile_id,
                "workflow_id": context.workflow_id,
                "url": url,
                "screenshot": screenshot,
                "diagnosis": snapshot.get("diagnosis"),
                "context_file": snapshot.get("context_file"),
                "dom_file": snapshot.get("dom_file"),
            },
        )

    def _normalize(self, result: Any, context: TaskContext) -> dict[str, Any]:
        if result is None:
            normalized: dict[str, Any] = {"success": True}
        elif isinstance(result, dict):
            normalized = dict(result)
        else:
            normalized = {"success": True, "data": result}

        normalized.setdefault("success", True)
        if context.files:
            existing = normalized.get("files") or []
            normalized["files"] = list(dict.fromkeys([*existing, *context.files]))
        return normalized

    def _close_tab(self, tab: Any) -> None:
        try:
            tab.close()
        except Exception:
            pass
