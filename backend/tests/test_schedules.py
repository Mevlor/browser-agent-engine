from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.managers.schedule_manager import ScheduleManager, next_daily_utc
from app.scheduler.schedule_runner import ScheduleRunner
from app.utils.errors import ScheduleInvalid, ScheduleNotFound


def _add_workflow(root: Path, workflow_id: str) -> None:
    directory = root / workflow_id
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "manifest.json").write_text(
        json.dumps(
            {
                "id": workflow_id,
                "name": "调度演示",
                "version": "1.0.0",
                "entry": "workflow.py",
                "function": "execute",
                "params": {},
            }
        ),
        encoding="utf-8",
    )
    (directory / "workflow.py").write_text(
        "def execute(tab, params, context):\n    return {'success': True}\n",
        encoding="utf-8",
    )


# ---------------------------- 时间计算 ----------------------------
def _to_local(utc_naive: datetime) -> datetime:
    return utc_naive.replace(tzinfo=timezone.utc).astimezone()


def test_next_daily_utc_same_day_and_next_day() -> None:
    """与时区无关：本地 08:00 传入，09:00 应是当天，07:30 应是次日。"""
    now_local = datetime(2026, 12, 4, 8, 0, 0)

    same_day = _to_local(next_daily_utc("09:00", now_local))
    assert (same_day.hour, same_day.minute) == (9, 0)
    assert same_day.date() == now_local.date()

    after = _to_local(next_daily_utc("07:30", now_local))
    assert (after.hour, after.minute) == (7, 30)
    assert (after.date() - now_local.date()).days == 1

    with pytest.raises(ScheduleInvalid):
        next_daily_utc("25:00", now_local)
    with pytest.raises(ScheduleInvalid):
        next_daily_utc("abc", now_local)


# ---------------------------- 管理器 ----------------------------
@pytest.fixture
def manager(pm, tmp_settings):
    return ScheduleManager(pm.db)


def test_create_interval_computes_next_run(manager) -> None:
    schedule = manager.create(
        {"workflow_id": "demo/a", "profile_id": "p1", "schedule_type": "interval", "interval_minutes": 30}
    )
    next_run = datetime.fromisoformat(schedule["next_run_at"].rstrip("Z"))
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    assert timedelta(minutes=29) <= next_run - now <= timedelta(minutes=31)
    assert schedule["name"]  # 没填名称自动生成
    assert schedule["enabled"] is True


def test_validation_and_not_found(manager) -> None:
    with pytest.raises(ScheduleInvalid):
        manager.create({"workflow_id": "", "profile_id": "p1"})
    with pytest.raises(ScheduleInvalid):
        manager.create({"workflow_id": "a", "profile_id": "p1", "schedule_type": "cron"})
    with pytest.raises(ScheduleInvalid):
        manager.create({"workflow_id": "a", "profile_id": "p1", "schedule_type": "interval", "interval_minutes": 0})
    with pytest.raises(ScheduleNotFound):
        manager.get("sch_missing")
    assert manager.delete("sch_missing") is False


def test_update_recomputes_next_run(manager) -> None:
    schedule = manager.create(
        {"workflow_id": "demo/a", "profile_id": "p1", "schedule_type": "daily", "time_of_day": "09:00"}
    )
    daily_next = schedule["next_run_at"]

    updated = manager.update(schedule["id"], {"schedule_type": "interval", "interval_minutes": 5})
    assert updated["schedule_type"] == "interval"
    assert updated["next_run_at"] != daily_next

    disabled = manager.update(schedule["id"], {"enabled": False})
    assert disabled["enabled"] is False
    same_next = manager.update(schedule["id"], {"enabled": False})["next_run_at"]
    assert same_next == disabled["next_run_at"]  # 停用不重算


# ---------------------------- 触发线程 ----------------------------
def test_runner_fires_once_and_advances(manager, pm) -> None:
    fired: list[tuple[str, str, dict]] = []

    def submit(profile_id, workflow_id, params):
        fired.append((profile_id, workflow_id, params))
        return SimpleNamespace(id=f"task_{len(fired)}")

    runner = ScheduleRunner(manager, submit)
    schedule = manager.create(
        {"workflow_id": "demo/a", "profile_id": "p1", "schedule_type": "interval", "interval_minutes": 60}
    )

    # 手工把下次运行拨到过去，模拟到点
    from app.database.models import ScheduleRecord

    with pm.db.session() as session:
        record = session.get(ScheduleRecord, schedule["id"])
        record.next_run_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
        session.commit()

    assert runner.tick() == 1
    assert fired and fired[0][1] == "demo/a"
    assert runner.tick() == 0  # 已推进，不会重复触发

    detail = manager.get(schedule["id"])
    assert detail["last_task_id"] == "task_1"


def test_runner_records_error_and_advances(manager, pm) -> None:
    def submit(profile_id, workflow_id, params):
        raise ValueError("profile 不可用")

    runner = ScheduleRunner(manager, submit)
    schedule = manager.create(
        {"workflow_id": "demo/a", "profile_id": "p1", "schedule_type": "interval", "interval_minutes": 60}
    )
    from app.database.models import ScheduleRecord

    with pm.db.session() as session:
        record = session.get(ScheduleRecord, schedule["id"])
        record.next_run_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
        session.commit()

    assert runner.tick() == 1
    detail = manager.get(schedule["id"])
    assert "profile 不可用" in (detail["last_error"] or "")
    assert runner.tick() == 0  # 失败也推进，不会每轮重试


# ---------------------------- API ----------------------------
@pytest.fixture
def client(tmp_settings, fake_factory):
    from fastapi.testclient import TestClient

    from app.core.engine import BrowserAgentEngine
    from app.main import create_app

    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    application = create_app(tmp_settings, engine=engine, enable_mcp=False)
    with TestClient(application) as test_client:
        yield test_client


def test_schedule_api_roundtrip(client, tmp_settings) -> None:
    _add_workflow(tmp_settings.workflows_dir, "demo/sched")
    assert client.post("/api/workflows/rescan").status_code == 200
    assert client.post("/api/profiles", json={"id": "sched_p", "port": 29600}).status_code == 201

    resp = client.post(
        "/api/schedules",
        json={
            "name": "每天九点",
            "workflow_id": "demo/sched",
            "profile_id": "sched_p",
            "params": {},
            "schedule_type": "daily",
            "time_of_day": "09:00",
        },
    )
    assert resp.status_code == 201
    schedule = resp.json()["schedule"]
    assert schedule["next_run_at"].endswith("Z")
    schedule_id = schedule["id"]

    body = client.get("/api/schedules").json()
    assert body["total"] == 1

    assert client.put(f"/api/schedules/{schedule_id}", json={"enabled": False}).json()["schedule"]["enabled"] is False

    resp = client.post(f"/api/schedules/{schedule_id}/run")
    assert resp.status_code == 200
    task_id = resp.json()["task_id"]
    assert client.get(f"/api/tasks/{task_id}").status_code == 200

    assert client.delete(f"/api/schedules/{schedule_id}").json()["deleted"] is True
    assert client.get("/api/schedules").json()["total"] == 0

    # 未知 Workflow 提前拒绝；未知计划 404
    assert client.post(
        "/api/schedules", json={"workflow_id": "no/such", "profile_id": "sched_p"}
    ).status_code == 404
    assert client.put("/api/schedules/sch_nope", json={"enabled": True}).status_code == 404
