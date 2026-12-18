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
        """处理一轮到点计划，返回实际提交的任务数。

        一条计划可绑定多个账号：逐个提交，共享同一个批次号，任务中心据此折成一行。
        单个账号失败不影响其它账号；全部失败才记为「触发失败」并推进。
        """
        fired = 0
        stamp = time.strftime("%Y%m%d%H%M%S")
        for schedule in self._manager.due():
            fired += self._dispatch(schedule, batch_id=f"{schedule['workflow_id']}@{stamp}", advance=True)
        return fired

    def run_now(self, schedule_id: str) -> dict[str, Any]:
        """手动立即运行：提交任务、记录结果，但不改变计划的下次运行时间。"""
        schedule = self._manager.get(schedule_id)
        batch_id = f"{schedule['workflow_id']}@manual-{time.strftime('%Y%m%d%H%M%S')}"
        self._dispatch(schedule, batch_id=batch_id, advance=False)
        detail = self._manager.get(schedule_id)
        return {"task_id": detail.get("last_task_id"), "schedule": detail}

    def _dispatch(self, schedule: dict[str, Any], *, batch_id: str, advance: bool) -> int:
        """把一条计划展开成「每账号一个任务」，返回提交成功的数量。"""
        shared = schedule.get("params") or {}
        submitted: list[Any] = []
        errors: list[str] = []
        deferred = False

        account_param = str(schedule.get("account_param") or "").strip()
        for target in schedule.get("targets") or []:
            params = {**shared, **(target.get("params") or {})}
            # 同一浏览器多账号时，把账号字段的值带进任务，任务中心用来区分行
            label = str(params.get(account_param) or "") if account_param else ""
            try:
                task = self._submit(
                    target["profile_id"],
                    schedule["workflow_id"],
                    params,
                    batch_id=batch_id,
                    schedule_id=schedule["id"],
                    schedule_name=schedule.get("name") or "",
                    target_label=label,
                )
            except (SchedulerPaused, SchedulerDegraded, SchedulerNotRunning) as exc:
                deferred = True
                if schedule["id"] not in self._deferred:
                    self._deferred.add(schedule["id"])
                    self._log.warning(f"计划 {schedule['id']} 到点但调度器不可用（{exc}），恢复后补跑")
                break
            except Exception as exc:  # 业务性失败：该账号失败，其余继续
                errors.append(f"{target['profile_id']}: {type(exc).__name__}: {exc}")
                self._log.warning(f"计划 {schedule['id']} 提交 {target['profile_id']} 失败: {exc}")
            else:
                submitted.append(task)

        if not submitted and deferred:
            return 0  # 调度器不可用：不推进，更不记失败

        if submitted:
            self._deferred.discard(schedule["id"])
            task_ids = [getattr(task, "id", None) for task in submitted]
            self._manager.mark_run(schedule["id"], task_id=task_ids[0], advance=advance)
            self._log.info(
                f"计划触发 {schedule['id']}（{schedule.get('name')}）-> "
                f"{len(task_ids)} 个任务" + (f"，失败 {len(errors)} 个" if errors else "")
            )
        else:
            self._manager.mark_run(
                schedule["id"], error="; ".join(errors) or "没有可提交的目标", advance=advance
            )
        return len(submitted)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as exc:  # 扫描本身异常不能停摆
                self._log.warning(f"计划扫描异常: {exc}")
            self._stop.wait(self.TICK_SECONDS)
