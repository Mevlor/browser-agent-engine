"""SQLite 连接管理。

约定：
- 开启 WAL，允许读写并发；
- 每次操作使用短事务，写操作失败自动回滚；
- 数据库文件路径来自 settings.storage.database。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from ..utils.paths import ensure_dir
from .models import Base


def _apply_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=10000")
    finally:
        cursor.close()


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        ensure_dir(self.path.parent)
        # SQLite 允许多线程访问，具体串行化由 session 作用域控制
        self.engine = create_engine(
            f"sqlite:///{self.path.as_posix()}",
            connect_args={"check_same_thread": False, "timeout": 15},
            future=True,
        )
        event.listen(self.engine, "connect", _apply_sqlite_pragmas)
        self._session_factory = sessionmaker(bind=self.engine, expire_on_commit=False, future=True)

    def init_schema(self) -> None:
        Base.metadata.create_all(self.engine)
        self._apply_migrations()

    def _apply_migrations(self) -> None:
        """SQLite 轻量迁移：给已存在的表补齐新增列（只加列，不改不删）。"""
        with self.engine.begin() as conn:
            columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(tasks)")}
            if columns and "max_runtime_seconds" not in columns:
                conn.exec_driver_sql("ALTER TABLE tasks ADD COLUMN max_runtime_seconds INTEGER")

            # tasks：批次与触发来源（任务中心按批次分组）
            if columns and "batch_id" not in columns:
                conn.exec_driver_sql("ALTER TABLE tasks ADD COLUMN batch_id VARCHAR(96)")
                conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_tasks_batch_id ON tasks(batch_id)")
            if columns and "schedule_id" not in columns:
                conn.exec_driver_sql("ALTER TABLE tasks ADD COLUMN schedule_id VARCHAR(64)")
                conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_tasks_schedule_id ON tasks(schedule_id)")
            if columns and "schedule_name" not in columns:
                conn.exec_driver_sql("ALTER TABLE tasks ADD COLUMN schedule_name VARCHAR(128)")
            if columns and "target_label" not in columns:
                conn.exec_driver_sql(
                    "ALTER TABLE tasks ADD COLUMN target_label VARCHAR(128) NOT NULL DEFAULT ''"
                )

            # schedules：升级为 cron 驱动（mode + cron），旧数据回填
            sched_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(schedules)")}
            if sched_cols and "cron" not in sched_cols:
                conn.exec_driver_sql("ALTER TABLE schedules ADD COLUMN cron TEXT NOT NULL DEFAULT ''")
            if sched_cols and "mode" not in sched_cols:
                conn.exec_driver_sql("ALTER TABLE schedules ADD COLUMN mode TEXT NOT NULL DEFAULT 'daily'")
            if sched_cols and "account_param" not in sched_cols:
                conn.exec_driver_sql(
                    "ALTER TABLE schedules ADD COLUMN account_param VARCHAR(64) NOT NULL DEFAULT ''"
                )
            if sched_cols:
                conn.exec_driver_sql(
                    "UPDATE schedules SET cron = '*/' || interval_minutes || ' * * * *', "
                    "mode = 'minutely' WHERE schedule_type = 'interval' AND cron = ''"
                )
                conn.exec_driver_sql(
                    "UPDATE schedules SET "
                    "cron = CAST(substr(time_of_day, 4, 2) AS INTEGER) || ' ' || "
                    "CAST(substr(time_of_day, 1, 2) AS INTEGER) || ' * * *', "
                    "mode = 'daily' WHERE schedule_type = 'daily' AND cron = ''"
                )

            # schedules：一条计划绑定多个账号（targets 列表），去掉单账号 profile_id
            if sched_cols and "targets" not in sched_cols:
                conn.exec_driver_sql("ALTER TABLE schedules RENAME TO schedules_old")
                conn.exec_driver_sql("DROP INDEX IF EXISTS ix_schedules_next_run")
                Base.metadata.tables["schedules"].create(conn)
                conn.exec_driver_sql(
                    "INSERT INTO schedules (id, name, workflow_id, targets, params, "
                    "schedule_type, interval_minutes, time_of_day, mode, cron, enabled, "
                    "account_param, next_run_at, last_run_at, last_task_id, last_error, "
                    "created_at, updated_at) "
                    "SELECT id, name, workflow_id, "
                    "'[{\"profile_id\":\"' || profile_id || '\"}]', "
                    "params, schedule_type, interval_minutes, time_of_day, mode, cron, enabled, "
                    "'', next_run_at, last_run_at, last_task_id, last_error, created_at, updated_at "
                    "FROM schedules_old"
                )
                conn.exec_driver_sql("DROP TABLE schedules_old")

    @contextmanager
    def session(self) -> Iterator[Session]:
        session = self._session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def dispose(self) -> None:
        self.engine.dispose()
