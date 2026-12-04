"""计划任务触发器：定时扫描到点的计划并提交 Workflow。

单线程串行：触发一条 → 记录结果并推进下一次 → 再处理下一条，
异常也推进，避免坏计划每轮重试刷屏。
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from loguru import logger

from ..managers.schedule_manager import ScheduleManager


class ScheduleRunner:
    #: 扫描间隔（秒）：够快发现到点计划，也不至于空转
    TICK_SECONDS = 15

    def __init__(self, manager: ScheduleManager, submit: Callable[..., Any]):
        self._manager = manager
        self._submit = submit
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._log = logger.bind(module="schedule")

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
        """处理一轮到点计划，返回触发条数。"""
        fired = 0
        for schedule in self._manager.due():
            try:
                task = self._submit(schedule["profile_id"], schedule["workflow_id"], schedule["params"])
                self._manager.mark_run(schedule["id"], task_id=getattr(task, "id", None))
                self._log.info(f"计划触发 {schedule['id']}（{schedule['name']}）-> 任务 {getattr(task, 'id', None)}")
            except Exception as exc:
                self._manager.mark_run(schedule["id"], error=f"{type(exc).__name__}: {exc}")
                self._log.warning(f"计划触发失败 {schedule['id']}: {exc}")
            fired += 1
        return fired

    def run_now(self, schedule_id: str) -> dict[str, Any]:
        """手动立即运行：提交任务、记录结果，但不改变计划的下次运行时间。"""
        schedule = self._manager.get(schedule_id)
        task = self._submit(schedule["profile_id"], schedule["workflow_id"], schedule["params"])
        self._manager.mark_run(schedule_id, task_id=getattr(task, "id", None), advance=False)
        return {"task_id": getattr(task, "id", None), "schedule": self._manager.get(schedule_id)}

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as exc:  # 扫描本身异常不能停摆
                self._log.warning(f"计划扫描异常: {exc}")
            self._stop.wait(self.TICK_SECONDS)
