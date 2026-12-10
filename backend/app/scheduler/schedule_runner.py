"""计划任务触发器：定时扫描到点的计划并提交 Workflow。

单线程串行：触发一条 → 记录结果并推进下一次 → 再处理下一条，
异常也推进，避免坏计划每轮重试刷屏。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from loguru import logger

from ..managers.schedule_manager import ScheduleManager
from ..utils.errors import SchedulerDegraded, SchedulerNotRunning, SchedulerPaused


class ScheduleRunner:
    #: 扫描间隔（秒）：够快发现到点计划，也不至于空转
    TICK_SECONDS = 15

    def __init__(self, manager: ScheduleManager, submit: Callable[..., Any]):
        self._manager = manager
        self._submit = submit
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._log = logger.bind(module="schedule")
        #: 调度器临时不可用导致跳过的计划（只打一条日志，恢复后自动补跑）
        self._deferred: set[str] = set()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="schedule-runner", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)
            self._thread = None

    def tick(self) -> int:
        """处理一轮到点计划，返回触发条数。

        同一轮里同一 Workflow 的任务共享一个批次号：任务中心据此把「一次触发的多账号」
        折成一行，展开才看每个 Profile 的明细。
        """
        fired = 0
        stamp = time.strftime("%Y%m%d%H%M%S")
        for schedule in self._manager.due():
            batch_id = f"{schedule['workflow_id']}@{stamp}"
            try:
                task = self._submit(
                    schedule["profile_id"],
                    schedule["workflow_id"],
                    schedule["params"],
                    batch_id=batch_id,
                    schedule_id=schedule["id"],
                    schedule_name=schedule.get("name") or "",
                )
                self._manager.mark_run(schedule["id"], task_id=getattr(task, "id", None))
                self._deferred.discard(schedule["id"])
                self._log.info(f"计划触发 {schedule['id']}（{schedule['name']}）-> 任务 {getattr(task, 'id', None)}")
            except (SchedulerPaused, SchedulerDegraded, SchedulerNotRunning) as exc:
                # 调度器临时不可用（暂停/降级/重启窗口）：不推进下次时间，恢复后补跑
                if schedule["id"] not in self._deferred:
                    self._deferred.add(schedule["id"])
                    self._log.warning(f"计划 {schedule['id']} 到点但调度器不可用（{exc}），恢复后补跑")
                continue
            except Exception as exc:
                # 业务性失败（Workflow/Profile 不存在、参数非法）：记录并推进，避免每轮重试
                self._manager.mark_run(schedule["id"], error=f"{type(exc).__name__}: {exc}")
                self._log.warning(f"计划触发失败 {schedule['id']}: {exc}")
            fired += 1
        return fired

    def run_now(self, schedule_id: str) -> dict[str, Any]:
        """手动立即运行：提交任务、记录结果，但不改变计划的下次运行时间。"""
        schedule = self._manager.get(schedule_id)
        batch_id = f"{schedule['workflow_id']}@manual-{time.strftime('%Y%m%d%H%M%S')}"
        task = self._submit(
            schedule["profile_id"],
            schedule["workflow_id"],
            schedule["params"],
            batch_id=batch_id,
            schedule_id=schedule["id"],
            schedule_name=schedule.get("name") or "",
        )
        self._manager.mark_run(schedule_id, task_id=getattr(task, "id", None), advance=False)
        return {"task_id": getattr(task, "id", None), "schedule": self._manager.get(schedule_id)}

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as exc:  # 扫描本身异常不能停摆
                self._log.warning(f"计划扫描异常: {exc}")
            self._stop.wait(self.TICK_SECONDS)
