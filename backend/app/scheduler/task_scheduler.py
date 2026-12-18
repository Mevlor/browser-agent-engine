"""Task Scheduler：Profile 队列 + 全局并发 + 超时/取消。

并发模型：
- 每个 Profile 一个 FIFO 队列与一个 worker 线程，保证同一 Profile 串行；
- 不同 Profile 的 worker 可并行，但必须先取得全局信号量（max_concurrent_profiles）；
- 浏览器操作仍由 DrissionPage Executor 投递到 Profile 专属线程执行；
- 超时先协作式取消（Workflow 的 check_cancelled），宽限期后强制终止浏览器进程。

状态只通过 TaskManager 迁移，本模块不直接写数据库状态字段。
"""

from __future__ import annotations

import ctypes
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from loguru import logger

from ..core.config import Settings
from ..executor.drission_executor import DrissionExecutor
from ..managers.profile_manager import ProfileManager
from ..managers.task_manager import RETRYABLE_STATUSES, TaskManager
from ..managers.workflow_registry import WorkflowRegistry
from ..models.task import TaskInfo, TaskStatus
from ..utils.errors import (
    ProfileDisabled,
    SchedulerDegraded,
    SchedulerNotRunning,
    SchedulerPaused,
    TaskCancelled,
    TaskNotFound,
    TaskStateError,
    WorkflowDisabled,
    WorkflowExecutionError,
    WorkflowInvalid,
)
from ..utils.labels import workflow_label
from ..executor.failure_context import mask_text, mask_url
from ..utils.paths import redact_paths


@dataclass
class _RunningTask:
    task_id: str
    profile_id: str
    cancel_event: threading.Event
    cancel_requested: bool = False
    timed_out: bool = False
    force_killed: bool = False
    abandoned: bool = False
    #: 实际执行 Workflow 的 Profile 线程 ident（必须在强杀/会话清理前记下来）
    worker_ident: int | None = None
    #: 当前一次超时窗口（秒，0 表示不限制）
    timeout_slice: int = 0
    #: 绝对运行上限（秒，0 表示不限制），心跳不能突破
    max_runtime: int = 0
    #: 超时原因：timeout（空闲超时）/ max_runtime（绝对上限）
    timeout_reason: str = "timeout"
    #: 绝对死线（time.monotonic()），心跳会把它往后推；None 表示不限制
    deadline: float | None = None
    hard_deadline: float | None = None
    timer: threading.Timer | None = None
    hard_timer: threading.Timer | None = None
    done: threading.Event = field(default_factory=threading.Event)
    #: 终态是否已被某个线程认领：保证「成功 / 超时 / 失败 / 取消」只落一次
    terminal_claimed: bool = False


class ThreadKilled(BaseException):
    """用于打断卡死执行线程的异常。

    故意不继承 Exception：Workflow 与执行器里的 `except Exception` 不应该吞掉它。
    Profile 专属线程的 worker 循环捕获 BaseException 后会继续服务，所以打断单个任务
    不会破坏该 Profile 的执行线程。
    """


_set_async_exc = ctypes.pythonapi.PyThreadState_SetAsyncExc
_set_async_exc.argtypes = (ctypes.c_ulong, ctypes.py_object)
_set_async_exc.restype = ctypes.c_int


class TaskScheduler:
    def __init__(
        self,
        settings: Settings,
        task_manager: TaskManager,
        executor: DrissionExecutor,
        registry: WorkflowRegistry,
        profile_manager: ProfileManager,
        *,
        auto_retry: bool | None = None,
        cancel_grace: float = 10.0,
        abandon_after: float = 20.0,
        max_orphans: int = 5,
    ):
        self._settings = settings
        self._tm = task_manager
        self._executor = executor
        self._registry = registry
        self._pm = profile_manager
        self._log = logger.bind(module="scheduler")

        # 默认不自动重跑失败任务：很多 Workflow 带副作用（下单、同步），重跑需人工确认
        self._auto_retry = settings.scheduler.auto_retry if auto_retry is None else bool(auto_retry)
        self._retry_times = settings.scheduler.retry_times
        self._default_timeout = int(settings.scheduler.default_timeout)
        self._cancel_grace = float(cancel_grace)
        #: 强杀浏览器后仍无响应多久就放弃该执行线程（秒）
        self._abandon_after = max(0.0, float(abandon_after))
        #: 允许的孤立线程上限，超过后调度器降级
        self._max_orphans = max(1, int(max_orphans))
        self._orphaned = 0
        self._degraded = False

        self._semaphore = threading.BoundedSemaphore(max(1, settings.scheduler.max_concurrent_profiles))
        self._queues: dict[str, deque[str]] = {}
        self._workers: dict[str, threading.Thread] = {}
        self._running: dict[str, _RunningTask] = {}
        self._inflight = 0  # 已出队但尚未进入 _running 的任务，用于并发配置的忙碌判断
        self._inflight_ids: dict[str, str] = {}  # task_id -> profile_id，清队列时要一并处理
        self._lock = threading.RLock()
        self._started = False
        self._stopping = False
        #: 暂停后不再出队、也不再接受新提交；正在执行的任务不受影响
        self._paused = False

    # ---------------------------- 生命周期 ----------------------------
    def start(self) -> int:
        """启动调度器，返回被标记为中断的历史任务数。"""
        with self._lock:
            if self._started:
                return 0
            self._started = True
            self._stopping = False
        recovered = self._tm.recover_interrupted()
        # 未开始执行的任务（PENDING/QUEUED）不受重启影响，按原顺序重新入队
        resumable = self._tm.list_resumable()
        for task in resumable:
            self._enqueue(task.id, task.profile_id)
        self._log.info(
            f"调度器启动（max_concurrent_profiles={self._settings.scheduler.max_concurrent_profiles}，"
            f"auto_retry={self._auto_retry}，中断任务 {recovered} 个，恢复排队任务 {len(resumable)} 个）"
        )
        return recovered

    def stop(
        self, cancel_running: bool = True, timeout: float = 20.0, preserve_queued: bool = True
    ) -> None:
        """停止调度器。

        preserve_queued=True（默认）时，排队中的任务保持 QUEUED，下次启动会重新入队；
        它们从未执行过，不会产生副作用，这样重启（含守护进程的降级重启）对其他 Profile
        的排队任务是无感的。
        """
        with self._lock:
            if not self._started:
                return
            self._stopping = True
            running = list(self._running.values())
            queued = {pid: list(q) for pid, q in self._queues.items()}
            self._queues.clear()

        for item in running:
            if cancel_running:
                item.cancel_requested = True
                item.cancel_event.set()
        if not preserve_queued:
            for task_ids in queued.values():
                for task_id in task_ids:
                    try:
                        self._tm.mark_cancelled(task_id, "调度器停止，排队任务取消")
                    except Exception:
                        pass

        deadline = time.monotonic() + timeout
        for item in running:
            remaining = max(0.0, deadline - time.monotonic())
            if not item.done.wait(timeout=remaining):
                self._log.warning(f"任务 {item.task_id} 未能按时停止，强制终止浏览器")
                try:
                    self._pm.force_kill(item.profile_id)
                except Exception as exc:
                    self._log.error(f"强制终止 {item.profile_id} 失败: {exc}")

        with self._lock:
            self._started = False
        self._log.info("调度器已停止")

    # ---------------------------- 提交 / 取消 / 重试 ----------------------------
    def submit(
        self,
        profile_id: str,
        workflow_id: str,
        params: dict | None = None,
        workflow_version: str | None = None,
        timeout: int | None = None,
        max_runtime: int | None = None,
        batch_id: str | None = None,
        schedule_id: str | None = None,
        schedule_name: str | None = None,
        target_label: str = "",
    ) -> TaskInfo:
        with self._lock:
            if not self._started or self._stopping:
                raise SchedulerNotRunning()
            if self._paused:
                raise SchedulerPaused()
            if self._degraded:
                raise SchedulerDegraded(self._orphaned)

        profile = self._pm.get_profile(profile_id)
        if not profile.enabled:
            raise ProfileDisabled(profile_id)

        info = self._registry.get_workflow(workflow_id, workflow_version)
        if not info.enabled:
            raise WorkflowDisabled(info.id)
        if not info.valid:
            raise WorkflowInvalid(info.id, info.error or "定义非法")

        # 提交时就校验参数，避免把错误参数丢进队列
        validated = self._registry.validate_params(info.id, params or {}, info.version)

        # 超时优先级：提交时显式指定 > Workflow manifest > 系统默认
        explicit = None if timeout is None else int(timeout)
        if explicit is not None and explicit < 0:
            raise ValueError("timeout 不能为负；0 表示不限制")
        effective = explicit if explicit is not None else info.timeout
        if effective is None:
            effective = self._default_timeout

        # 绝对上限：提交参数 > manifest > 0（不限制）
        hard_limit = None if max_runtime is None else int(max_runtime)
        if hard_limit is not None and hard_limit < 0:
            raise ValueError("max_runtime 不能为负；0 表示不限制")
        if hard_limit is None:
            hard_limit = int(info.max_runtime or 0)

        task = self._tm.create_task(
            profile_id=profile.id,
            workflow_id=info.id,
            workflow_version=info.version,
            params=validated,
            timeout_seconds=int(effective),
            max_runtime_seconds=int(hard_limit),
            workflow_name=info.name or "",
            profile_name=profile.name or "",
            batch_id=batch_id,
            schedule_id=schedule_id,
            schedule_name=schedule_name,
            target_label=target_label,
        )
        self._enqueue(task.id, profile.id)
        return self._tm.get_task(task.id)

    def cancel(self, task_id: str) -> TaskInfo:
        task = self._tm.get_task(task_id)

        if task.status in (TaskStatus.PENDING, TaskStatus.QUEUED):
            with self._lock:
                self._remove_queued(task_id)
            try:
                return self._tm.mark_cancelled(task_id, "任务在排队阶段被取消")
            except TaskStateError:
                # 竞态：出队后已转 RUNNING。补发运行中取消，不能静默丢请求
                latest = self._tm.get_task(task_id)
                if latest.status == TaskStatus.RUNNING:
                    return self._cancel_running(task_id)
                return latest

        if task.status == TaskStatus.RUNNING:
            return self._cancel_running(task_id)

        raise TaskStateError(task_id, f"任务已结束（{task.status.value}），无需取消")

    def _cancel_running(self, task_id: str) -> TaskInfo:
        with self._lock:
            running = self._running.get(task_id)
            if running is not None and not running.cancel_requested:
                running.cancel_requested = True
                running.cancel_event.set()
        self._safe_log(task_id, "WARNING", "收到取消请求，等待 Workflow 响应")
        self._schedule_force_kill(task_id)
        return self._tm.get_task(task_id)

    def retry(self, task_id: str) -> TaskInfo:
        with self._lock:
            if not self._started or self._stopping:
                raise SchedulerNotRunning()
        task = self._tm.get_task(task_id)
        if task.status not in RETRYABLE_STATUSES:
            raise TaskStateError(
                task_id,
                f"只有失败/超时/取消的任务可以重试，当前 {task.status.value}；"
                "已成功的任务如需重跑请重新提交",
            )
        self._tm.reset_for_retry(task_id)
        self._enqueue(task_id, task.profile_id)
        return self._tm.get_task(task_id)

    def status(self) -> dict:
        with self._lock:
            return {
                "running": [
                    {"task_id": item.task_id, "profile_id": item.profile_id}
                    for item in self._running.values()
                ],
                "queued": {profile_id: len(queue) for profile_id, queue in self._queues.items()},
                "queued_total": sum(len(queue) for queue in self._queues.values()),
                "max_concurrent_profiles": self._settings.scheduler.max_concurrent_profiles,
                "started": self._started,
                "paused": self._paused,
                "orphaned_threads": self._orphaned,
                "degraded": self._degraded,
            }

    # ---------------------------- 暂停 / 恢复 / 清队列 ----------------------------
    def pause(self) -> dict:
        """暂停调度：队列停止出队，也不再接受新提交；正在执行的任务跑完为止。"""
        with self._lock:
            if not self._started or self._stopping:
                raise SchedulerNotRunning()
            self._paused = True
            queued = sum(len(queue) for queue in self._queues.values())
            running = len(self._running)
        self._log.warning(f"调度器已暂停（排队 {queued} 个，运行中 {running} 个继续执行）")
        return {"paused": True, "queued": queued, "running": running}

    def resume(self) -> dict:
        """恢复调度，为仍有排队任务的 Profile 重建 worker。"""
        with self._lock:
            if not self._started or self._stopping:
                raise SchedulerNotRunning()
            self._paused = False
            for profile_id, queue in self._queues.items():
                if queue:
                    self._ensure_worker(profile_id)
            queued = sum(len(queue) for queue in self._queues.values())
        self._log.warning(f"调度器已恢复（待执行 {queued} 个）")
        return {"paused": False, "queued": queued}

    def clear_queue(self) -> dict:
        """清空排队任务，只动 QUEUED 状态；正在执行的不受影响。"""
        with self._lock:
            if not self._started or self._stopping:
                raise SchedulerNotRunning()
            pending = {profile_id: list(queue) for profile_id, queue in self._queues.items() if queue}
            self._queues.clear()
            # 已出队、尚未开跑的任务同样属于排队，不能漏
            inflight = list(self._inflight_ids)

        cancelled: list[str] = []

        def _cancel_one(task_id: str) -> bool:
            try:
                task = self._tm.get_task(task_id)
            except TaskNotFound:
                return False
            if task.status != TaskStatus.QUEUED:
                return False  # 已开跑的不受影响
            try:
                self._tm.mark_cancelled(task_id, "排队任务已被手动清空")
            except TaskStateError:
                return False
            return True

        # 已出队未开跑的：与启动门闩共用一把锁串行，避免任务恰好开跑又被取消
        with self._lock:
            for task_id in inflight:
                if _cancel_one(task_id):
                    cancelled.append(task_id)
        for task_ids in pending.values():
            for task_id in task_ids:
                if _cancel_one(task_id):
                    cancelled.append(task_id)
        self._log.warning(f"清空排队任务: {len(cancelled)} 个")
        return {"cancelled": len(cancelled), "task_ids": cancelled[:50]}

    # ---------------------------- 配置热更新 ----------------------------
    def set_max_concurrency(self, limit: int) -> bool:
        """调整全局并发上限。存在运行中/排队任务时拒绝，返回 False。"""
        limit = max(1, int(limit))
        with self._lock:
            if self._running or self._inflight or any(self._queues.values()):
                return False
            self._settings.scheduler.max_concurrent_profiles = limit
            self._semaphore = threading.BoundedSemaphore(limit)
        self._log.info(f"并发上限调整为 {limit}")
        return True

    def set_default_timeout(self, seconds: int) -> None:
        self._default_timeout = max(1, int(seconds))
        self._settings.scheduler.default_timeout = self._default_timeout

    def set_retry_times(self, times: int) -> None:
        self._retry_times = max(0, int(times))

    def set_auto_retry(self, enabled: bool) -> None:
        self._auto_retry = bool(enabled)

    # ---------------------------- 队列与 worker ----------------------------
    def _enqueue(self, task_id: str, profile_id: str) -> None:
        with self._lock:
            queue = self._queues.setdefault(profile_id, deque())
            if task_id not in queue:
                queue.append(task_id)
            try:
                self._tm.mark_queued(task_id)
            except TaskStateError:
                pass
            self._ensure_worker(profile_id)

    def _ensure_worker(self, profile_id: str) -> None:
        """确保该 Profile 有 worker 在跑（暂停期间不启动）。调用方需持有 _lock。"""
        if self._paused or self._stopping:
            return
        worker = self._workers.get(profile_id)
        if worker is not None and worker.is_alive():
            return
        thread = threading.Thread(
            target=self._worker, args=(profile_id,), name=f"scheduler-{profile_id}", daemon=True
        )
        self._workers[profile_id] = thread
        thread.start()

    def _worker(self, profile_id: str) -> None:
        while True:
            with self._lock:
                if self._paused:
                    # 暂停：不碰队列，直接退出线程；resume 时重建
                    self._workers.pop(profile_id, None)
                    return
                queue = self._queues.get(profile_id)
                if self._stopping or not queue:
                    if queue is not None and not queue:
                        self._queues.pop(profile_id, None)
                    self._workers.pop(profile_id, None)
                    return
                task_id = queue.popleft()
                # 出队即计入 inflight，避免「已出队未开跑」时被误判为空闲
                self._inflight += 1
                self._inflight_ids[task_id] = profile_id

            acquired = False
            try:
                try:
                    task = self._tm.get_task(task_id)
                except TaskNotFound:
                    continue
                if task.status != TaskStatus.QUEUED:
                    continue

                outcome = self._acquire_slot()
                if outcome == "paused":
                    # 等并发许可期间被暂停：放回队首，恢复后按原顺序继续
                    with self._lock:
                        self._queues.setdefault(profile_id, deque()).appendleft(task_id)
                    continue
                if outcome != "ok":
                    # 调度器正在停止：不要回队，否则任务会永远停在 QUEUED
                    try:
                        self._tm.mark_cancelled(task_id, "调度器停止，任务未执行")
                    except TaskStateError:
                        pass
                    return
                acquired = True

                # 启动门闩：暂停/停止检查与 mark_running 必须在同一把锁内完成。
                # 只查任务状态不够——pause 可以插在「拿到并发许可」与「正式开跑」之间，
                # 门闩把「确认可开跑」和「正式转 RUNNING」变成原子决策。
                with self._lock:
                    if self._paused:
                        self._queues.setdefault(profile_id, deque()).appendleft(task_id)
                        continue
                    if self._stopping:
                        try:
                            self._tm.mark_cancelled(task_id, "调度器停止，任务未执行")
                        except TaskStateError:
                            pass
                        return
                    try:
                        task = self._tm.get_task(task_id)
                    except TaskNotFound:
                        continue
                    if task.status != TaskStatus.QUEUED:
                        continue  # 等待许可期间已被清队列
                    try:
                        self._tm.mark_running(task_id)
                    except TaskStateError:
                        continue
                    # 登记必须与 mark_running 同锁：stop() 只认 _running 里的任务，
                    # 若先放锁再登记，停止流程会漏掉刚开跑的任务
                    running = _RunningTask(task.id, task.profile_id, threading.Event())
                    self._running[task.id] = running

                try:
                    self._run_task(task, running)
                except Exception as exc:  # 队列线程绝不能因单个任务异常退出
                    self._log.error(f"任务 {task.id} 调度异常: {exc}")
                    with self._lock:
                        self._running.pop(task.id, None)
                    try:
                        self._tm.mark_failed(task.id, f"调度器内部异常: {exc}")
                    except Exception:
                        pass
            finally:
                with self._lock:
                    self._inflight -= 1
                    self._inflight_ids.pop(task_id, None)
                if acquired:
                    self._semaphore.release()
                # 任务结束（无论成败）后按配置关闭浏览器；不占并发许可，避免拖慢其它 Profile
                try:
                    self._pm.close_after_task(profile_id)
                except Exception as exc:  # 关闭失败只记日志，不能让队列线程退出
                    self._log.warning(f"任务结束关闭 Profile {profile_id} 失败: {exc}")

    def _acquire_slot(self) -> str:
        """等待并发许可。返回 ok / paused / stopping，让调用方区分暂停与停止。"""
        while True:
            if self._stopping:
                return "stopping"
            if self._paused:
                return "paused"
            if self._semaphore.acquire(timeout=0.2):
                return "ok"

    # ---------------------------- 执行单个任务 ----------------------------
    def _run_task(self, task: TaskInfo, running: _RunningTask) -> None:
        """监督者：Workflow 在独立线程执行，卡死时可以放弃它而不阻塞队列。

        running 已在启动门闩登记进 _running，stop() 从门闩放锁起随时能看到本任务。
        """
        try:
            # timeout_seconds: None 用系统默认；0 表示不限制（只能用取消/停止结束）
            # 注意：这里只记录窗口大小，真正计时从 Workflow 开始执行时开始（见 _on_started），
            # 否则浏览器冷启动的几秒会吃掉任务预算，长任务的心跳也来不及生效。
            timeout = task.timeout_seconds if task.timeout_seconds is not None else self._default_timeout
            timeout = int(timeout)
            running.max_runtime = int(task.max_runtime_seconds or 0)
            if timeout > 0:
                running.timeout_slice = timeout
            else:
                self._safe_log(task.id, "WARNING", "任务未设置超时（timeout=0），只能手动取消或停止服务")

            body = threading.Thread(
                target=self._execute_body, args=(task, running), name=f"task-{task.id}", daemon=True
            )
            body.start()

            # 等待结束；心跳会把 deadline 往后推，所以这里循环判断而不是一次等到死
            finished = self._wait_finished(running)
            for handle in (running.timer, running.hard_timer):
                if handle is not None:
                    handle.cancel()
            running.timer = None
            running.hard_timer = None

            if not finished:
                self._abandon(task, running, running.timeout_slice or 0)
        finally:
            with self._lock:
                self._running.pop(task.id, None)
            running.done.set()
        self._maybe_auto_retry(task.id)

    def _wait_finished(self, running: _RunningTask) -> bool:
        """等任务结束；有超时时按「死线 + 宽限 + 放弃」窗口计算，心跳可延长死线。"""
        while True:
            candidates = [d for d in (running.deadline, running.hard_deadline) if d is not None]
            if not candidates:  # 不限制超时
                if running.done.wait(timeout=1.0):
                    return True
                if self._stopping and not running.done.is_set():
                    return False
                continue

            deadline = min(candidates)
            hard_deadline = deadline + self._cancel_grace + self._abandon_after
            remaining = hard_deadline - time.monotonic()
            if remaining <= 0:
                return running.done.is_set()
            if running.done.wait(timeout=min(remaining, 1.0)):
                return True

    def _arm_timeout(self, task_id: str, seconds: int) -> None:
        timer = threading.Timer(max(1, int(seconds)), self._on_timeout, args=(task_id,))
        timer.daemon = True
        with self._lock:
            running = self._running.get(task_id)
            if running is None or running.terminal_claimed:
                return
            previous = running.timer
            running.timer = timer
        if previous is not None:
            previous.cancel()
        timer.start()

    def _on_started(self, task_id: str) -> None:
        """Workflow 真正开始执行：从此刻起算超时窗口与绝对运行上限。"""
        now = time.monotonic()
        with self._lock:
            running = self._running.get(task_id)
            if running is None or running.timed_out or running.deadline is not None:
                return
            if running.timeout_slice > 0:
                running.deadline = now + running.timeout_slice
            if running.max_runtime > 0:
                running.hard_deadline = now + running.max_runtime
            slice_seconds = running.timeout_slice
            hard_seconds = running.max_runtime

        if slice_seconds > 0:
            self._arm_timeout(task_id, slice_seconds)
        if hard_seconds > 0:
            self._arm_hard_timeout(task_id, hard_seconds)

    def _arm_hard_timeout(self, task_id: str, seconds: int) -> None:
        timer = threading.Timer(max(1, int(seconds)), self._on_hard_timeout, args=(task_id,))
        timer.daemon = True
        with self._lock:
            running = self._running.get(task_id)
            if running is None or running.terminal_claimed:
                return
            previous = running.hard_timer
            running.hard_timer = timer
        if previous is not None:
            previous.cancel()
        timer.start()

    def _on_hard_timeout(self, task_id: str) -> None:
        """绝对上限：无论心跳如何续期，到这里都必须结束。"""
        with self._lock:
            running = self._running.get(task_id)
            if running is None or running.timed_out or running.terminal_claimed:
                return
            running.timed_out = True
            running.timeout_reason = "max_runtime"
            running.worker_ident = self._pm.execution_thread_id(running.profile_id)
            max_runtime = running.max_runtime
        self._safe_log(task_id, "ERROR", f"任务达到最大运行时间（{max_runtime}s），请求取消")
        running.cancel_event.set()
        self._schedule_force_kill(task_id)

    def _on_heartbeat(self, task_id: str, extend: int | None = None) -> None:
        """Workflow 上报进度：把死线从当前时刻再推一个窗口。"""
        with self._lock:
            running = self._running.get(task_id)
            if running is None or running.timed_out or running.deadline is None:
                return
            seconds = int(extend) if extend and int(extend) > 0 else running.timeout_slice
            if seconds <= 0:
                return
            running.timeout_slice = seconds
            deadline = time.monotonic() + seconds
            if running.hard_deadline is not None:
                deadline = min(deadline, running.hard_deadline)
            running.deadline = deadline
            timer = running.timer
            running.timer = None

        if timer is not None:
            timer.cancel()
        self._arm_timeout(task_id, seconds)

    def _abandon(self, task: TaskInfo, running: _RunningTask, limit_seconds: float) -> None:
        """执行线程彻底无响应：优先用异步异常打断，失败才计入孤立线程。"""
        running.abandoned = True
        if running.timeout_reason == "max_runtime":
            limit_text = f"最大运行时间 {running.max_runtime}s"
        else:
            limit_text = f"{limit_seconds:.0f}s" if limit_seconds else "未设超时"

        if self._interrupt_workflow(task.profile_id, running, wait=3.0):
            self._safe_log(
                task.id, "WARNING", "执行线程已通过异步异常终止，Profile 线程可继续接任务"
            )
            self._verify_browser_after_interrupt(task.id, task.profile_id)
            self._finish_as_timeout(task.id, f"任务执行超时（{limit_text}），卡死线程已终止")
            return

        # 异步异常送不到（线程卡在单个 C 调用里）：退化为强杀浏览器 + 短暂等待
        if not running.force_killed:
            try:
                self._pm.force_kill(task.profile_id)
            except Exception as exc:
                self._log.error(f"放弃任务 {task.id} 时终止 {task.profile_id} 失败: {exc}")
            running.force_killed = True
            if running.done.wait(timeout=5.0):
                self._safe_log(task.id, "WARNING", "强制终止浏览器后执行线程已返回")
                self._finish_as_timeout(task.id, f"任务执行超时（{limit_text}），已强制终止")
                return

        with self._lock:
            self._orphaned += 1
            orphaned = self._orphaned
            if orphaned >= self._max_orphans:
                self._degraded = True

        self._safe_log(
            task.id,
            "ERROR",
            f"执行线程超过 {limit_text} 未结束且无法打断，已放弃；彻底释放需重启服务",
        )
        self._finish_as_timeout(
            task.id,
            "执行线程无响应，已放弃；该线程可能仍在后台阻塞，彻底释放需重启服务",
        )

        self._log.error(f"任务 {task.id} 的执行线程无响应（孤立线程累计 {orphaned} 个）")
        if self._degraded:
            self._log.error("孤立线程达到上限，调度器进入降级状态：拒绝新任务，请重启服务")

    def _verify_browser_after_interrupt(self, task_id: str, profile_id: str) -> None:
        """异步终止后确认浏览器仍可用；不可用就重启该 Profile 的浏览器。"""
        try:
            healthy = self._pm.probe_session(profile_id)
        except Exception as exc:
            self._log.warning(f"终止后探活失败: {exc}")
            healthy = False
        if healthy:
            return

        self._safe_log(task_id, "WARNING", "终止执行线程后浏览器无响应，正在重启该 Profile 的浏览器")
        try:
            self._pm.force_kill(profile_id)
        except Exception as exc:
            self._log.error(f"重启 {profile_id} 的浏览器失败: {exc}")

    def _timeout_text(self, running: _RunningTask, timeout: int, *, killed: bool = False) -> str:
        if running.timeout_reason == "max_runtime":
            base = f"任务超过最大运行时间（{running.max_runtime}s）"
        else:
            base = f"任务执行超时（{timeout}s）"
        return f"{base}，执行线程已被终止" if killed else f"{base}，已中止"

    def _finish_as_timeout(self, task_id: str, message: str) -> None:
        running = self._running.get(task_id)
        if running is not None and not self._claim_terminal(running):
            return  # 执行线程已写终态，避免重复覆盖
        try:
            if self._tm.get_task(task_id).status == TaskStatus.RUNNING:
                self._tm.mark_timeout(task_id, message)
                self._tm.append_log(task_id, "ERROR", message)
        except Exception:
            pass

    def _interrupt_workflow(self, profile_id: str, running: _RunningTask, wait: float = 3.0) -> bool:
        """向 Profile 专属线程注入 ThreadKilled，并确认卡死调用真的被打断。

        使用 CPython 的 PyThreadState_SetAsyncExc：异常会在该线程的下一个字节码边界抛出。
        对于纯 Python 循环（含 sleep 循环）立即生效；卡在单个无超时 C 调用里时不会送达，
        此时返回 False，由调用方走强杀 + 放弃流程。
        """
        if running.done.is_set():
            return True

        # ident 必须在强杀/会话清理之前拿到；这里优先用任务执行期间记录的值
        ident = running.worker_ident or self._pm.execution_thread_id(profile_id)
        if not ident:
            return False
        running.worker_ident = ident

        if not self._thread_alive(ident):
            return False

        try:
            affected = _set_async_exc(ctypes.c_ulong(ident), ctypes.py_object(ThreadKilled))
        except Exception as exc:
            self._log.warning(f"异步终止线程失败: {exc}")
            return False
        if affected != 1:
            # 0 = 线程已退出；>1 理论不会发生（ident 唯一），都按失败处理
            self._log.warning(f"异步终止线程返回 {affected}，按放弃处理")
            return False

        return running.done.wait(timeout=wait)

    @staticmethod
    def _thread_alive(ident: int) -> bool:
        return any(thread.ident == ident and thread.is_alive() for thread in threading.enumerate())

    def _execute_body(self, task: TaskInfo, running: _RunningTask) -> None:
        timeout = task.timeout_seconds or self._default_timeout
        try:
            # 状态已在启动门闩转为 RUNNING；这里只兜底「门闩之后被改状态」的极端情况
            current = self._tm.get_task(task.id)
            if current.status != TaskStatus.RUNNING:
                self._safe_log(task.id, "WARNING", f"任务状态已变化，跳过执行: {current.status.value}")
                return

            context = self._executor.create_context(task.id, task.profile_id, task.params, task.workflow_id)
            context.cancel_event = running.cancel_event
            context.log_sink = lambda level, message: self._safe_log(task.id, level, message)
            context.heartbeat_sink = lambda extend=None: self._on_heartbeat(task.id, extend)
            context.started_sink = lambda: self._on_started(task.id)
            context.log(
                f"开始执行 {workflow_label(self._registry, task.workflow_id, task.workflow_version)}"
                f"@{task.workflow_version}（超时 {timeout}s）"
            )

            result = self._executor.execute(task.profile_id, task.workflow_id, task.params, context=context)
            if running.abandoned:
                return

            if running.timed_out:
                self._mark_timeout(running, task.id, timeout)
                self._tm.append_log(task.id, "ERROR", "任务超时，已标记 TIMEOUT")
            elif self._claim_terminal(running):
                self._safe_mark(self._tm.mark_success, task.id, result)
                self._tm.append_log(task.id, "INFO", "任务执行成功")
        except TaskCancelled:
            if running.abandoned:
                return
            if running.timed_out:
                self._mark_timeout(running, task.id, timeout, killed=False, message="任务超时并已中止")
            elif self._claim_terminal(running):
                self._safe_mark(self._tm.mark_cancelled, task.id, "任务在执行中被取消")
                self._tm.append_log(task.id, "WARNING", "任务已取消")
        except WorkflowExecutionError as exc:
            if running.abandoned:
                return
            # 超时强杀会以执行异常的形式返回（Workflow 未协作取消），必须仍判 TIMEOUT
            if running.timed_out:
                self._mark_timeout(running, task.id, timeout, killed=True)
            elif self._claim_terminal(running):
                self._record_failure(task.id, exc)
        except ThreadKilled:
            # 调度器为了打断卡死调用而终止线程；这里补齐终态（_abandon 场景由它自己处理）
            if not running.abandoned:
                if running.timed_out:
                    self._mark_timeout(running, task.id, timeout, killed=True)
                elif self._claim_terminal(running):
                    self._safe_mark(self._tm.mark_cancelled, task.id, "任务被取消，执行线程已被终止")
                    self._tm.append_log(task.id, "WARNING", "任务已取消，执行线程已终止")
            return
        except Exception as exc:  # 兜底，避免线程静默退出
            if running.abandoned:
                return
            if running.timed_out:
                self._mark_timeout(running, task.id, timeout, killed=True)
            elif self._claim_terminal(running):
                self._record_failure(task.id, exc)
        finally:
            running.done.set()

    def _mark_timeout(
        self,
        running: _RunningTask,
        task_id: str,
        timeout: int,
        *,
        killed: bool = False,
        message: str | None = None,
    ) -> None:
        """统一的超时落库入口：只有认领到终态写权限的线程才写。"""
        if not self._claim_terminal(running):
            return
        text = message or self._timeout_text(running, timeout, killed=killed)
        self._safe_mark(self._tm.mark_timeout, task_id, text)
        self._tm.append_log(task_id, "ERROR", text)

    def _claim_terminal(self, running: _RunningTask) -> bool:
        """认领终态写权限；返回 False 表示别的线程已经写过终态（如超时监督者抢先）。"""
        with self._lock:
            if running.terminal_claimed:
                return False
            running.terminal_claimed = True
            return True

    @staticmethod
    def _safe_mark(method, *args, **kwargs):
        """状态已被监督者改写时（如已标记 TIMEOUT），忽略终态迁移冲突。"""
        try:
            return method(*args, **kwargs)
        except TaskStateError:
            return None

    def _record_failure(self, task_id: str, exc: Exception) -> None:
        """对外只保留可读摘要；完整堆栈与本机路径只写进任务日志。"""
        if isinstance(exc, WorkflowExecutionError):
            error_type = exc.error_type
            first_line = str(exc).strip().splitlines()[0] if str(exc).strip() else error_type
            first_line = mask_text(redact_paths(first_line)).rstrip(":： ").strip() or error_type
            details = [first_line[:500]]
            if exc.url:
                # 与失败现场同一口径：URL 查询参数里的令牌一律打码
                details.append(f"URL: {mask_url(redact_paths(exc.url))}")
            if exc.screenshot:
                details.append(f"失败截图: {Path(exc.screenshot).name}")
            diagnosis = (exc.details or {}).get("diagnosis") or {}
            if diagnosis.get("code"):
                details.append(f"诊断: {diagnosis['code']}")
            message = "\n".join(details)
            trace = exc.traceback_text
        else:
            error_type = type(exc).__name__
            message = mask_text(redact_paths(f"{error_type}: {exc}"))[:500]
            trace = None

        try:
            self._tm.mark_failed(task_id, message, error_type=error_type)
        except TaskStateError:
            pass

        if trace:
            # 堆栈只进日志（脱敏后仍保留文件与行号），不进 task.error
            self._safe_log(task_id, "ERROR", "完整堆栈:\n" + redact_paths(trace)[:8000])
        self._safe_log(task_id, "ERROR", f"任务失败: {error_type}")

    def _maybe_auto_retry(self, task_id: str) -> None:
        if not self._auto_retry or self._stopping:
            return
        try:
            task = self._tm.get_task(task_id)
        except TaskNotFound:
            return
        if task.status != TaskStatus.FAILED or task.attempts > self._retry_times:
            return
        self._safe_log(task_id, "WARNING", f"自动重试（已完成 {task.attempts} 次）")
        try:
            self._tm.reset_for_retry(task_id)
            self._enqueue(task_id, task.profile_id)
        except Exception as exc:
            self._log.warning(f"自动重试 {task_id} 失败: {exc}")

    # ---------------------------- 超时与取消 ----------------------------
    def _on_timeout(self, task_id: str) -> None:
        with self._lock:
            running = self._running.get(task_id)
            if running is None or running.timed_out or running.terminal_claimed:
                return
            running.timed_out = True
        self._safe_log(task_id, "ERROR", "任务超时，请求协作式取消")
        # 趁会话还在，记下真正执行 Workflow 的线程，宽限期后可能要用它做异步终止
        running.worker_ident = self._pm.execution_thread_id(running.profile_id)
        running.cancel_event.set()
        self._schedule_force_kill(task_id)

    def _schedule_force_kill(self, task_id: str) -> None:
        timer = threading.Timer(self._cancel_grace, self._force_kill_if_running, args=(task_id,))
        timer.daemon = True
        timer.start()

    def _force_kill_if_running(self, task_id: str) -> None:
        with self._lock:
            running = self._running.get(task_id)
            if running is None or running.done.is_set():
                return
            profile_id = running.profile_id

        # 宽限期结束仍未退出：先尝试异步打断，只影响这一个任务，不动其他 Profile
        if self._interrupt_workflow(profile_id, running, wait=3.0):
            self._safe_log(
                task_id,
                "WARNING",
                "协作式取消未生效，已用异步异常终止执行线程（不影响其他 Profile）",
            )
            self._verify_browser_after_interrupt(task_id, profile_id)
            return

        with self._lock:
            running.force_killed = True
        self._safe_log(task_id, "ERROR", "执行线程无法打断，强制终止该 Profile 的浏览器进程")
        try:
            self._pm.force_kill(profile_id)
        except Exception as exc:
            self._log.error(f"强制终止 {profile_id} 失败: {exc}")

    # ---------------------------- 工具 ----------------------------
    def _remove_queued(self, task_id: str) -> None:
        for profile_id, queue in list(self._queues.items()):
            try:
                queue.remove(task_id)
            except ValueError:
                continue
            if not queue:
                self._queues.pop(profile_id, None)

    def _safe_log(self, task_id: str, level: str, message: str) -> None:
        try:
            self._tm.append_log(task_id, level, message)
        except Exception:
            pass
