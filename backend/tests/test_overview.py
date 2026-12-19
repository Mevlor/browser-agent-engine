"""总览页统计：累计执行次数/运行时长、每日趋势、Workflow 执行排行。"""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.engine import BrowserAgentEngine
from app.database.models import TaskRecord, utcnow
from app.main import create_app
from test_api import ECHO_CODE
from test_workflows import make_workflow


@pytest.fixture
def ctx(tmp_settings, fake_factory):
    for workflow_id in ("demo/a", "demo/b"):
        make_workflow(
            tmp_settings.workflows_dir, workflow_id, workflow_id=workflow_id, code=ECHO_CODE, params={}
        )
    engine = BrowserAgentEngine(tmp_settings, browser_factory=fake_factory, auto_retry=False)
    application = create_app(tmp_settings, engine=engine, enable_mcp=False)
    with TestClient(application) as client:
        yield client, engine


def _add_task(engine, task_id, workflow_id, status, created, duration, **extra) -> None:
    started = created if duration is not None else None
    finished = created + timedelta(seconds=duration) if duration is not None else None
    with engine.tm.db.session() as session:
        session.add(
            TaskRecord(
                id=task_id,
                workflow_id=workflow_id,
                workflow_version="1.0.0",
                profile_id="acc_a",
                params="{}",
                status=status,
                attempts=1,
                created_at=created,
                started_at=started,
                finished_at=finished,
            )
        )
        session.commit()


def test_overview_totals_daily_and_ranking(ctx) -> None:
    client, engine = ctx
    from datetime import datetime

    now = utcnow()
    local_today = datetime.now().date()
    yesterday_key = (local_today - timedelta(days=1)).isoformat()
    today = now
    yesterday = now - timedelta(days=1)

    _add_task(engine, "t_a1", "demo/a", "SUCCESS", today, 10)
    _add_task(engine, "t_a2", "demo/a", "SUCCESS", today, 20)
    _add_task(engine, "t_a3", "demo/a", "FAILED", today, 5)
    _add_task(engine, "t_b1", "demo/b", "SUCCESS", yesterday, 100)
    _add_task(engine, "t_run", "demo/b", "RUNNING", today, None)

    data = client.get("/api/system/overview", params={"days": 14, "ranking_limit": 5}).json()
    assert data["success"] is True

    totals = data["totals"]
    assert totals["tasks"] == 5
    assert totals["success"] == 3
    assert totals["failed"] == 1
    assert abs(totals["runtime_seconds"] - 135.0) < 0.01

    daily = data["daily"]
    assert len(daily) == 14
    by_date = {item["date"]: item for item in daily}
    today_key = local_today.isoformat()
    assert by_date[today_key]["tasks"] == 4
    assert by_date[today_key]["success"] == 2
    assert by_date[today_key]["failed"] == 1
    assert by_date[yesterday_key]["tasks"] == 1
    assert abs(by_date[yesterday_key]["runtime_seconds"] - 100.0) < 0.01
    assert daily[-1]["date"] == today_key

    # 热力图用：支持近一年（366 天）
    year = client.get("/api/system/overview", params={"days": 365}).json()
    assert len(year["daily"]) == 365
    assert year["daily"][-1]["date"] == today_key
    assert year["daily"][-1]["tasks"] == 4

    ranking = data["ranking"]
    assert [item["workflow_id"] for item in ranking] == ["demo/a", "demo/b"]
    first = ranking[0]
    assert first["total"] == 3 and first["success"] == 2
    assert abs(first["success_rate"] - 0.6667) < 0.001
    assert abs(first["runtime_seconds"] - 35.0) < 0.01
    assert first["exists"] is True
    assert first["workflow_name"]
