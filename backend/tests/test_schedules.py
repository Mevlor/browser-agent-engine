from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.managers.schedule_manager import ScheduleManager
from app.utils.cron import CronError, describe_cron, next_cron_time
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


# ---------------------------- cron 引擎 ----------------------------
def _to_local(utc_naive: datetime) -> datetime:
    return utc_naive.replace(tzinfo=timezone.utc).astimezone()


def test_cron_next_time_patterns() -> None:
    now = datetime(2026, 12, 4, 8, 15, 0)  # 本地参考时刻
    # 每 5 分钟：下一个整 5 分
    assert next_cron_time("*/5 * * * *", now) == datetime(2026, 12, 4, 8, 20)
    # 每 2 小时第 10 分
    assert next_cron_time("10 */2 * * *", now) == datetime(2026, 12, 4, 10, 10)
    # 每天 09:30：今天还没到
    assert next_cron_time("30 9 * * *", now) == datetime(2026, 12, 4, 9, 30)
    # 每天 07:30：今天已过，明天
    assert next_cron_time("30 7 * * *", now) == datetime(2026, 12, 5, 7, 30)
    # 每周一三五 0 点：2026-12-04 是周五 -> 当天 0 点已过，下一个是周一
    monday = next_cron_time("0 0 * * 1,3,5", now)
    assert (monday.weekday(), monday.hour, monday.minute) == (0, 0, 0)
    # 月份模式：每年 1 月 1 日 0 点
    assert next_cron_time("0 0 1 1 *", now) == datetime(2027, 1, 1, 0, 0)


def test_cron_validation() -> None:
    with pytest.raises(CronError):
        next_cron_time("* * *", datetime(2026, 12, 4, 8, 0))
    with pytest.raises(CronError):
        next_cron_time("60 * * * *", datetime(2026, 12, 4, 8, 0))
    with pytest.raises(CronError):
        next_cron_time("*/0 * * * *", datetime(2026, 12, 4, 8, 0))
    with pytest.raises(CronError):
        next_cron_time("0 0 30 2 *", datetime(2026, 12, 4, 8, 0))  # 2 月 30 日不存在


def test_describe_cron() -> None:
    assert describe_cron("*/5 * * * *") == "每 5 分钟"
    assert describe_cron("10 */2 * * *") == "每 2 小时第 10 分"
    assert describe_cron("30 9 * * *") == "每天 09:30"
    assert describe_cron("30 9 * * 1,3") == "周一、周三 09:30"
    assert describe_cron("0 0 * 1 *") == "1 月每天 00:00"
    assert describe_cron("bad expr") == "bad expr"


# ---------------------------- 管理器 ----------------------------
@pytest.fixture
def manager(pm, tmp_settings):
    return ScheduleManager(pm.db)


def test_create_interval_computes_next_run(manager) -> None:
    schedule = manager.create(
        {"workflow_id": "demo/a", "targets": [{"profile_id": "p1"}], "schedule_type": "interval", "interval_minutes": 30}
    )
    assert schedule["cron"] == "*/30 * * * *"
    assert schedule["mode"] == "minutely"
    next_run = datetime.fromisoformat(schedule["next_run_at"].rstrip("Z"))
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    assert timedelta(0) < next_run - now <= timedelta(minutes=31)
    assert next_run.minute % 30 == 0  # 对齐到 00/30 分
    assert schedule["name"]  # 没填名称自动生成
    assert schedule["enabled"] is True


def test_create_with_cron_mode(manager) -> None:
    schedule = manager.create(
        {"workflow_id": "demo/a", "targets": [{"profile_id": "p1"}], "mode": "weekly", "cron": "30 9 * * 1,3"}
    )
    assert schedule["cron"] == "30 9 * * 1,3"
    assert schedule["mode"] == "weekly"
    local_next = _to_local(datetime.fromisoformat(schedule["next_run_at"].rstrip("Z")))
    assert local_next.weekday() in (0, 2)  # 周一或周三
    assert (local_next.hour, local_next.minute) == (9, 30)

    with pytest.raises(ScheduleInvalid):
        manager.create({"workflow_id": "a", "targets": [{"profile_id": "p1"}], "mode": "weekly", "cron": "bad"})


def test_validation_and_not_found(manager) -> None:
    with pytest.raises(ScheduleInvalid):
        manager.create({"workflow_id": "", "targets": [{"profile_id": "p1"}]})
    with pytest.raises(ScheduleInvalid):
        manager.create({"workflow_id": "a", "targets": [{"profile_id": "p1"}], "schedule_type": "cron"})
    with pytest.raises(ScheduleInvalid):
        manager.create({"workflow_id": "a", "targets": [{"profile_id": "p1"}], "schedule_type": "interval", "interval_minutes": 0})
    with pytest.raises(ScheduleInvalid):
        manager.create({"workflow_id": "a", "targets": [{"profile_id": "p1"}], "mode": "bogus", "cron": "0 9 * * *"})
    with pytest.raises(ScheduleNotFound):
        manager.get("sch_missing")
    assert manager.delete("sch_missing") is False


def test_update_recomputes_next_run(manager) -> None:
    schedule = manager.create(
        {"workflow_id": "demo/a", "targets": [{"profile_id": "p1"}], "schedule_type": "daily", "time_of_day": "09:00"}
    )
    daily_next = schedule["next_run_at"]

    updated = manager.update(schedule["id"], {"schedule_type": "interval", "interval_minutes": 5})
    assert updated["schedule_type"] == "interval"
    assert updated["next_run_at"] != daily_next

    disabled = manager.update(schedule["id"], {"enabled": False})
    assert disabled["enabled"] is False
    same_next = manager.update(schedule["id"], {"enabled": False})["next_run_at"]
    assert same_next == disabled["next_run_at"]  # 停用不重算


# ---------------------------- 旧库迁移 ----------------------------
def test_legacy_schedule_rows_backfill_cron(tmp_path) -> None:
    """旧版本库（无 cron/mode 列）升级后要能回填出可用的 cron。"""
    from sqlalchemy import create_engine

    from app.database.database import Database

    db_path = tmp_path / "legacy.db"
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE schedules ("
            "id TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', workflow_id TEXT NOT NULL, "
            "profile_id TEXT NOT NULL, params TEXT NOT NULL DEFAULT '{}', "
            "schedule_type TEXT NOT NULL DEFAULT 'interval', interval_minutes INTEGER NOT NULL DEFAULT 60, "
            "time_of_day TEXT NOT NULL DEFAULT '09:00', enabled INTEGER NOT NULL DEFAULT 1, "
            "next_run_at DATETIME NOT NULL, last_run_at DATETIME, last_task_id TEXT, last_error TEXT, "
            "created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL)"
        )
        for row_id, kind, minutes, hhmm in (
            ("sch_a", "interval", 15, "09:00"),
            ("sch_b", "daily", 60, "09:30"),
        ):
            conn.exec_driver_sql(
                "INSERT INTO schedules (id, workflow_id, profile_id, params, schedule_type, "
                "interval_minutes, time_of_day, enabled, next_run_at, created_at, updated_at) VALUES "
                f"('{row_id}', 'demo/a', 'p1', '{{}}', '{kind}', {minutes}, '{hhmm}', 1, "
                "'2026-12-04 00:00:00', '2026-12-04 00:00:00', '2026-12-04 00:00:00')"
            )
    engine.dispose()

    db = Database(db_path)
    db.init_schema()
    try:
        schedules = {item["id"]: item for item in ScheduleManager(db).list()}
    finally:
        db.dispose()
    assert schedules["sch_a"]["cron"] == "*/15 * * * *"
    assert schedules["sch_a"]["mode"] == "minutely"
    assert schedules["sch_b"]["cron"] == "30 9 * * *"
    assert schedules["sch_b"]["mode"] == "daily"


# ---------------------------- 触发线程 ----------------------------
def test_runner_fires_once_and_advances(manager, pm) -> None:
    fired: list[tuple[str, str, dict]] = []

    def submit(profile_id, workflow_id, params, **kwargs):
        fired.append((profile_id, workflow_id, params))
        return SimpleNamespace(id=f"task_{len(fired)}")

    runner = ScheduleRunner(manager, submit)
    schedule = manager.create(
        {"workflow_id": "demo/a", "targets": [{"profile_id": "p1"}], "schedule_type": "interval", "interval_minutes": 60}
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
    def submit(profile_id, workflow_id, params, **kwargs):
        raise ValueError("profile 不可用")

    runner = ScheduleRunner(manager, submit)
    schedule = manager.create(
        {"workflow_id": "demo/a", "targets": [{"profile_id": "p1"}], "schedule_type": "interval", "interval_minutes": 60}
    )
    from app.database.models import ScheduleRecord

    with pm.db.session() as session:
        record = session.get(ScheduleRecord, schedule["id"])
        record.next_run_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
        session.commit()

    assert runner.tick() == 0  # 没有账号提交成功
    detail = manager.get(schedule["id"])
    assert "profile 不可用" in (detail["last_error"] or "")
    assert runner.tick() == 0  # 失败也推进，不会每轮重试


def test_runner_fans_out_to_each_target_with_override(manager, pm) -> None:
    """一条计划带多个账号：逐个提交、共享批次、账号级参数覆盖公共参数。"""
    calls: list[dict] = []

    def submit(profile_id, workflow_id, params, **kwargs):
        calls.append({"profile": profile_id, "params": params, **kwargs})
        return SimpleNamespace(id=f"task_{len(calls)}")

    runner = ScheduleRunner(manager, submit)
    schedule = manager.create(
        {
            "workflow_id": "demo/a",
            "params": {"start_date": "2026-12-01"},
            "targets": [
                {"profile_id": "p1"},
                {"profile_id": "p2", "params": {"shop": "b"}},
            ],
            "cron": "0 9 * * *",
        }
    )
    from app.database.models import ScheduleRecord

    with pm.db.session() as session:
        record = session.get(ScheduleRecord, schedule["id"])
        record.next_run_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
        session.commit()

    assert runner.tick() == 2
    assert [call["profile"] for call in calls] == ["p1", "p2"]
    assert calls[0]["params"] == {"start_date": "2026-12-01"}
    assert calls[1]["params"] == {"start_date": "2026-12-01", "shop": "b"}
    assert len({call["batch_id"] for call in calls}) == 1, "同一批次的账号应共享 batch_id"
    detail = manager.get(schedule["id"])
    assert detail["last_task_id"] == "task_1"
    assert detail["profile_ids"] == ["p1", "p2"]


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
            "targets": [{"profile_id": "sched_p"}],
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

    # cron 模式创建 + 非法 cron 400
    resp = client.post(
        "/api/schedules",
        json={"workflow_id": "demo/sched", "targets": [{"profile_id": "sched_p"}], "mode": "weekly", "cron": "30 9 * * 1,3"},
    )
    assert resp.status_code == 201
    weekly_id = resp.json()["schedule"]["id"]
    assert resp.json()["schedule"]["cron"] == "30 9 * * 1,3"
    assert resp.json()["schedule"]["mode"] == "weekly"
    bad = client.post(
        "/api/schedules",
        json={"workflow_id": "demo/sched", "targets": [{"profile_id": "sched_p"}], "cron": "not a cron"},
    )
    assert bad.status_code == 400
    assert "cron" in bad.json()["error"]["message"]
    assert client.delete(f"/api/schedules/{weekly_id}").json()["deleted"] is True

    assert client.delete(f"/api/schedules/{schedule_id}").json()["deleted"] is True
    assert client.get("/api/schedules").json()["total"] == 0

    # 未知 Workflow 提前拒绝；未知计划 404
    assert client.post(
        "/api/schedules", json={"workflow_id": "no/such", "targets": [{"profile_id": "sched_p"}]}
    ).status_code == 404
    assert client.put("/api/schedules/sch_nope", json={"enabled": True}).status_code == 404


def test_workflow_source_endpoint(client, tmp_settings) -> None:
    """详情页「代码」标签：只读源码接口。"""
    _add_workflow(tmp_settings.workflows_dir, "demo/src")
    assert client.post("/api/workflows/rescan").status_code == 200

    body = client.get("/api/workflows/demo/src/source").json()
    assert body["success"] is True
    source = body["source"]
    assert source["entry"] == "workflow.py"
    assert "def execute" in (source["code"] or "")
    assert "manifest.json" in source["files"]
    assert client.get("/api/workflows/no/such/source").status_code == 404
