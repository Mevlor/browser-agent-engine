"""BrowserAgentEngine：所有入口的统一业务门面。

REST API 与 MCP Server 都只调用这一个对象，禁止各自实现调度逻辑。
一个进程内只应存在一个 Engine 实例（由 FastAPI lifespan 创建）。
"""

from __future__ import annotations

import base64
import json
import os
import platform
import re
import shutil
import threading
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

import psutil
from filelock import FileLock
from filelock import Timeout as FileLockTimeout
from loguru import logger

from ..database.database import Database
from ..executor.drission_executor import DrissionExecutor
from ..executor.inspection import inspect_page as _inspect_page
from ..managers.profile_manager import ProfileManager
from ..managers.schedule_manager import ScheduleManager
from ..managers.task_manager import TaskManager
from ..managers import knowledge
from ..managers.credential_store import CredentialStore
from ..managers.workflow_package import export_workflow_zip, import_workflow_zip
from ..managers.workflow_editor import (
    HISTORY_DIR,
    STAGING_DIR,
    count_diff,
    list_history,
    prune_history,
    restore,
    snapshot,
    snapshot_dir,
    workflow_digest,
    write_atomic,
)
from ..managers.workflow_registry import WorkflowRegistry
from ..models.profile import ProfileConfig, ProfileCreate, ProfileRuntimeStatus
from ..models.task import TaskInfo, TaskStatus
from ..models.workflow import WorkflowInfo, WorkflowManifest
from ..scheduler.schedule_runner import ScheduleRunner
from ..scheduler.task_scheduler import TaskScheduler
from ..utils.cleanup import cleanup_artifacts
from ..utils.errors import (
    BrowserAgentError,
    EngineAlreadyRunning,
    InspectError,
    ProfileDisabled,
    ScheduleInvalid,
    TaskStateError,
    WorkflowConflict,
    WorkflowImportError,
    WorkflowNotFound,
    WorkflowWriteDisabled,
    WorkflowWriteError,
)
from ..utils.paths import CONFIG_DIR, ensure_dir, is_plain_filename, is_within
from .config import Settings, is_loopback_host, load_settings, save_settings
from .signing import sign_path

ENGINE_VERSION = "0.1.0"
#: 产物与任务日志的定时清理间隔（小时）
CLEANUP_INTERVAL_HOURS = 6


class BrowserAgentEngine:
    def __init__(
        self,
        settings: Settings | None = None,
        browser_factory=None,
        *,
        auto_retry: bool | None = None,
    ):
        self.settings = settings or load_settings()
        # 访问令牌属于需要重启的配置：签名密钥固定用启动时的值，
        # 否则改令牌但未重启时，新链接会用新密钥签名、旧中间件却用旧密钥校验，直接 401。
        self._runtime_auth_token = (self.settings.server.auth_token or "").strip()
        self._log = logger.bind(module="engine")
        self._started = False
        self._started_at: datetime | None = None
        self._instance_lock: FileLock | None = None
        self._cleanup_stop = threading.Event()
        self._cleanup_thread: threading.Thread | None = None
        self._cleanup_lock = threading.Lock()
        self._schedule_runner: "ScheduleRunner | None" = None
        #: Workflow 写入串行化：快照/写入/回滚不能交错
        self._workflow_write_lock = threading.Lock()
        config_dir = settings.config_path.parent if settings.config_path else CONFIG_DIR
        self.credential_store = CredentialStore(config_dir / "credentials.json")
        self._cleanup_meta: dict[str, Any] = {
            "last_run": None,
            "trigger": None,
            "retention_days": self.settings.storage.artifact_retention_days,
            "removed_artifact_dirs": 0,
            "removed_logs": 0,
            "next_run": None,
            "ok": None,
        }

        self.db = Database(self.settings.database_path)
        self.db.init_schema()
        self.schedule_manager = ScheduleManager(self.db)
        self.pm = ProfileManager(self.settings, database=self.db, browser_factory=browser_factory)
        self.registry = WorkflowRegistry(self.settings, database=self.db)
        self.tm = TaskManager(self.db)
        self.executor = DrissionExecutor(self.pm, self.settings, registry=self.registry)
        self.scheduler = TaskScheduler(
            self.settings,
            self.tm,
            self.executor,
            self.registry,
            self.pm,
            auto_retry=auto_retry,
        )

    # ---------------------------- 生命周期 ----------------------------
    def start(self) -> None:
        if self._started:
            return

        # 同一数据库目录只允许一个引擎实例（Profile 目录锁之外的整机保护）
        lock_path = self.settings.database_path.parent / ".engine.lock"
        lock = FileLock(str(lock_path))
        try:
            lock.acquire(timeout=0)
        except (FileLockTimeout, OSError) as exc:
            # Windows 下锁文件被其他进程独占时抛 PermissionError(WinError 5)
            raise EngineAlreadyRunning(str(lock_path)) from exc
        self._instance_lock = lock

        try:
            recovered = self.scheduler.start()
            self._started = True
            self._started_at = datetime.now(timezone.utc).replace(tzinfo=None)

            try:
                result = self._cleanup_once("startup")
                if result["removed_artifact_dirs"] or result["removed_logs"]:
                    self._log.info(
                        f"清理过期产物: 目录 {result['removed_artifact_dirs']} 个，日志 {result['removed_logs']} 条"
                    )
            except Exception as exc:
                self._log.warning(f"启动清理失败: {exc}")

            self._cleanup_stop.clear()
            self._cleanup_thread = threading.Thread(
                target=self._cleanup_loop, name="artifact-cleanup", daemon=True
            )
            self._cleanup_thread.start()

            # 计划任务触发器：到点自动提交；stop 在 scheduler 之前，避免关停期间新任务
            self._schedule_runner = ScheduleRunner(self.schedule_manager, self._run_scheduled_workflow)
            self._schedule_runner.start()
        except Exception:
            # 启动失败必须释放实例锁，否则同机无法重新启动服务
            try:
                self.scheduler.stop(cancel_running=True, timeout=5)
            except Exception:
                pass
            try:
                if self._schedule_runner is not None:
                    self._schedule_runner.stop()
                    self._schedule_runner = None
                self._cleanup_stop.set()
                if self._cleanup_thread is not None:
                    self._cleanup_thread.join(timeout=3)
                    self._cleanup_thread = None
            except Exception:
                pass
            try:
                lock.release()
            except Exception:
                pass
            self._instance_lock = None
            self._started = False
            raise

        self._log.info(
            f"Engine 启动完成（profiles={len(self.pm.list_profiles())}，"
            f"workflows={len(self.registry.list_workflows())}，恢复中断任务 {recovered}）"
        )

    def shutdown(self) -> None:
        if not self._started:
            return
        self._log.info("Engine 正在关闭")
        self._cleanup_stop.set()
        if self._schedule_runner is not None:
            self._schedule_runner.stop()
            self._schedule_runner = None
        if self._cleanup_thread is not None:
            self._cleanup_thread.join(timeout=3)
            self._cleanup_thread = None
        self.scheduler.stop(cancel_running=True, timeout=15)
        self.pm.shutdown()
        self.db.dispose()
        if self._instance_lock is not None:
            try:
                self._instance_lock.release()
            except Exception:
                pass
            self._instance_lock = None
        self._started = False
        self._log.info("Engine 已关闭")

    def _cleanup_loop(self) -> None:
        # 每 6 小时清理一次，服务长期运行时也能控制磁盘增长
        while not self._cleanup_stop.wait(CLEANUP_INTERVAL_HOURS * 3600):
            try:
                self._cleanup_once("scheduled")
            except Exception as exc:
                self._log.warning(f"定时清理失败: {exc}")

    def _cleanup_once(self, trigger: str) -> dict[str, Any]:
        """执行一次清理并记录结果，便于在系统状态里看到「上次/下次清理」。"""
        with self._cleanup_lock:
            return self._cleanup_once_locked(trigger)

    def _cleanup_once_locked(self, trigger: str) -> dict[str, Any]:
        started = datetime.now(timezone.utc)
        try:
            result = cleanup_artifacts(self.settings, self.tm)
        except Exception as exc:
            self._cleanup_meta = {
                **self._cleanup_meta,
                "last_run": started.isoformat(timespec="seconds"),
                "trigger": trigger,
                "ok": False,
                "error": str(exc),
            }
            raise

        self._cleanup_meta = {
            "last_run": started.isoformat(timespec="seconds"),
            "trigger": trigger,
            "retention_days": result["retention_days"],
            "removed_artifact_dirs": result["removed_artifact_dirs"],
            "removed_logs": result["removed_logs"],
            "next_run": (
                datetime.now(timezone.utc) + timedelta(hours=CLEANUP_INTERVAL_HOURS)
            ).isoformat(timespec="seconds"),
            "ok": True,
        }
        return result

    @property
    def started(self) -> bool:
        return self._started

    # ---------------------------- Profile ----------------------------
    def list_profiles(self) -> list[dict[str, Any]]:
        result = []
        for config in self.pm.list_profiles():
            status = self.pm.get_profile_status(config.id, quick=True)
            result.append(self._profile_dict(config, status))
        return result

    def list_profiles_page(
        self, limit: int | None = None, offset: int = 0, keyword: str | None = None
    ) -> dict[str, Any]:
        """分页列表：只为当前页探测状态，列表规模不再拖垮接口。

        keyword 按 id / 名称 / 备注做包含匹配（搜索框用）。
        """
        configs = self.pm.list_profiles()
        text = (keyword or "").strip().lower()
        if text:
            configs = [
                config
                for config in configs
                if text in config.id.lower()
                or text in (config.name or "").lower()
                or text in (getattr(config, "note", "") or "").lower()
            ]
        total = len(configs)
        if limit is not None:
            start = max(0, offset)
            configs = configs[start : start + limit]
        items = [self._profile_dict(config, self.pm.get_profile_status(config.id, quick=True)) for config in configs]
        return {"items": items, "total": total}

    def get_profile(self, profile_id: str) -> dict[str, Any]:
        config = self.pm.get_profile(profile_id)
        return self._profile_dict(config, self.pm.get_profile_status(profile_id))

    def create_profile(self, payload: ProfileCreate | dict[str, Any]) -> dict[str, Any]:
        config = self.pm.create_profile(payload)
        return self._profile_dict(config, self.pm.get_profile_status(config.id))

    def update_profile(self, profile_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        config = self.pm.update_profile(
            profile_id,
            name=payload.get("name"),
            port=payload.get("port"),
            enabled=payload.get("enabled"),
        )
        return self._profile_dict(config, self.pm.get_profile_status(config.id))

    def start_profile(self, profile_id: str) -> dict[str, Any]:
        return self._profile_dict(
            self.pm.get_profile(profile_id), self.pm.start_profile(profile_id, manual=True)
        )

    def stop_profile(self, profile_id: str) -> dict[str, Any]:
        return self._profile_dict(self.pm.get_profile(profile_id), self.pm.stop_profile(profile_id))

    def force_kill_profile(self, profile_id: str) -> dict[str, Any]:
        """强制结束该 Profile 的浏览器进程（关闭卡住时的兜底）。"""
        status = self.pm.force_kill(profile_id)
        return self._profile_dict(self.pm.get_profile(profile_id), status)

    def get_profile_status(self, profile_id: str) -> dict[str, Any]:
        return self._profile_dict(self.pm.get_profile(profile_id), self.pm.get_profile_status(profile_id))

    # ---------------------------- Workflow ----------------------------
    @staticmethod
    def _workflow_mtime(item: dict[str, Any]) -> float:
        try:
            return Path(item["path"]).stat().st_mtime
        except OSError:
            return 0.0

    def list_workflows(self, category: str | None = None, keyword: str | None = None) -> list[dict[str, Any]]:
        items = [self._workflow_dict(w) for w in self.registry.list_workflows(category=category)]
        # 最新创建的排最上：manifest 没有创建时间，用目录修改时间近似（新建/更新都会刷新）
        items.sort(key=self._workflow_mtime, reverse=True)
        text = (keyword or "").strip().lower()
        if not text:
            return items
        return [
            item
            for item in items
            if text in str(item.get("id", "")).lower()
            or text in str(item.get("name", "")).lower()
            or text in str(item.get("description", "")).lower()
            or text in str(item.get("category", "")).lower()
        ]

    def get_workflow(self, workflow_id: str, version: str | None = None) -> dict[str, Any]:
        info = self.registry.get_workflow(workflow_id, version)
        data = self._workflow_dict(info)
        data["readme"] = self.registry.read_readme(info.id, info.version)
        data["validation"] = self.registry.validate_workflow(info.id, info.version).model_dump()
        return data

    def set_workflow_enabled(self, workflow_id: str, enabled: bool) -> dict[str, Any]:
        return self._workflow_dict(self.registry.set_enabled(workflow_id, enabled))

    def import_workflow(
        self, data: bytes, filename: str = "", *, check_write_enabled: bool = True
    ) -> dict[str, Any]:
        """导入 ZIP。导入即落盘可执行代码，MCP（AI）通道必须过写门禁；管理后台放行。"""
        with self._workflow_write_lock:
            if check_write_enabled:
                self._ensure_write_enabled()
            target = import_workflow_zip(data, self.registry.root, filename=filename)
            self.registry.scan_workflows()
        info = self.registry.get_workflow(target.manifest.id, target.manifest.version)
        self._log.info(f"导入 Workflow: {info.id}@{info.version} -> {info.path}")
        return self._workflow_dict(info)

    def rescan_workflows(self) -> list[dict[str, Any]]:
        with self._workflow_write_lock:
            infos = self.registry.scan_workflows()
        self._log.info(f"重新扫描 Workflow: {len(infos)} 个")
        return [self._workflow_dict(info) for info in infos]

    def export_workflow(self, workflow_id: str, version: str | None = None) -> tuple[str, bytes]:
        info = self.registry.get_workflow(workflow_id, version)
        filename = f"{info.id.replace('/', '_')}-{info.version}.zip"
        return export_workflow_zip(Path(info.path), filename)

    def get_workflow_source(self, workflow_id: str, version: str | None = None) -> dict[str, Any]:
        """读取 Workflow 源码，供 AI 修改前确认现状。

        只读 Workflow 目录内的文件；辅助模块按目录递归读取并限制总大小。
        """
        info = self.registry.get_workflow(workflow_id, version)
        root = Path(info.path).resolve()

        def read(relative: str, limit: int) -> str | None:
            path = (root / relative).resolve()
            if not is_within(path, root) or not path.is_file():
                return None
            return path.read_text(encoding="utf-8", errors="replace")[:limit]

        entry_path = (root / info.entry).resolve()
        extras: dict[str, str] = {}
        budget = 400_000
        for path in sorted(root.rglob("*.py")):
            resolved = path.resolve()
            if resolved == entry_path or not is_within(resolved, root):
                continue
            relative = resolved.relative_to(root).as_posix()
            content = read(relative, 120_000)
            if content is None:
                continue
            if len(content) > budget:
                break
            extras[relative] = content
            budget -= len(content)

        return {
            "id": info.id,
            "version": info.version,
            "path": str(root),
            "valid": info.valid,
            "error": info.error,
            "manifest": read("manifest.json", 200_000),
            "entry": info.entry,
            "code": read(info.entry, 400_000),
            "readme": read("README.md", 100_000),
            "extra_files": extras,
            "digest": workflow_digest(root),
            "files": sorted(
                path.relative_to(root).as_posix()
                for path in root.rglob("*")
                if path.is_file() and is_within(path, root)
            ),
        }

    # ---------------------------- Workflow 编辑（AI 管理面） ----------------------------
    def _history_root(self) -> Path:
        return Path(self.settings.workflows_dir) / HISTORY_DIR

    def _ensure_write_enabled(self) -> None:
        if not self.settings.workflow.write_enabled:
            raise WorkflowWriteDisabled()

    @staticmethod
    def _manifest_version(root: Path, fallback: str) -> str:
        try:
            raw = json.loads((Path(root) / "manifest.json").read_text(encoding="utf-8"))
            return str(raw.get("version") or fallback)
        except Exception:
            return fallback

    def _restore_safely(self, snapshot_path: Path, root: Path) -> bool:
        """用快照覆盖目录并重扫；失败只记严重日志，不掩盖原始异常。"""
        try:
            restore(snapshot_path, root)
            self.registry.scan_workflows()
            return True
        except Exception as exc:
            self._log.error(
                f"恢复快照失败，需要人工处理：{exc}（快照保留在 {snapshot_path}）"
            )
            return False

    def create_workflow(
        self,
        workflow_id: str,
        *,
        name: str,
        code: str,
        category: str = "",
        description: str = "",
        version: str = "1.0.0",
        params: dict[str, Any] | None = None,
        readme: str | None = None,
        timeout: int | None = None,
        max_runtime: int | None = None,
    ) -> dict[str, Any]:
        """新建 Workflow：先写暂存目录，校验通过后整体落位，失败自动清理。"""
        with self._workflow_write_lock:
            self._ensure_write_enabled()
            try:
                self.registry.get_workflow(workflow_id)
            except WorkflowNotFound:
                pass
            else:
                raise WorkflowWriteError(
                    f"Workflow 已存在: {workflow_id}；修改已有 Workflow 请用 update_workflow"
                )

            manifest_raw: dict[str, Any] = {
                "id": workflow_id,
                "name": name or workflow_id,
                "version": version,
                "category": category,
                "description": description,
                "entry": "workflow.py",
                "function": "execute",
                "params": params or {},
            }
            if timeout is not None:
                manifest_raw["timeout"] = timeout
            if max_runtime is not None:
                manifest_raw["max_runtime"] = max_runtime

            try:
                WorkflowManifest(**manifest_raw)
                compile(code, "workflow.py", "exec")
            except SyntaxError as exc:
                raise WorkflowWriteError(f"代码语法错误（第 {exc.lineno} 行）: {exc.msg}") from exc
            except Exception as exc:
                raise WorkflowWriteError(f"定义非法: {exc}") from exc

            base = Path(self.settings.workflows_dir).resolve()
            target = (base / workflow_id).resolve()
            if target == base or not is_within(target, base):
                raise WorkflowWriteError(f"Workflow 路径越界: {workflow_id}")

            staging = Path(base) / STAGING_DIR / uuid.uuid4().hex
            try:
                staging.mkdir(parents=True, exist_ok=True)
                (staging / "workflow.py").write_text(code, encoding="utf-8")
                (staging / "manifest.json").write_text(
                    json.dumps(manifest_raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
                if readme:
                    (staging / "README.md").write_text(readme, encoding="utf-8")
                ensure_dir(target.parent)
                shutil.move(str(staging), str(target))
            except WorkflowWriteError:
                raise
            except Exception as exc:
                raise WorkflowWriteError(f"落盘失败: {exc}") from exc
            finally:
                shutil.rmtree(staging, ignore_errors=True)

            self.registry.scan_workflows()
            info = self.registry.get_workflow(workflow_id, version)
            if not info.valid:
                shutil.rmtree(target, ignore_errors=True)
                self.registry.scan_workflows()
                raise WorkflowWriteError(f"校验未通过，已撤销创建: {info.error}")

            self._log.warning(f"创建 Workflow: {workflow_id}@{version} -> {target}")
            return {
                "success": True,
                "workflow_id": workflow_id,
                "version": version,
                "path": str(target),
                "digest": workflow_digest(target),
                "validation": {"valid": True, "errors": []},
            }

    def update_workflow(
        self,
        workflow_id: str,
        *,
        code: str | None = None,
        manifest: str | dict[str, Any] | None = None,
        readme: str | None = None,
        note: str = "",
        expected_sha256: str | None = None,
    ) -> dict[str, Any]:
        """修改 Workflow：写入前快照，校验失败自动恢复上一版。"""
        if code is None and manifest is None and readme is None:
            raise WorkflowWriteError("至少提供 code / manifest / readme 之一")

        with self._workflow_write_lock:
            self._ensure_write_enabled()
            info = self.registry.get_workflow(workflow_id)
            root = Path(info.path).resolve()
            current_digest = workflow_digest(root)
            if expected_sha256 and expected_sha256 != current_digest:
                raise WorkflowConflict(workflow_id, current_digest)

            if code is not None:
                try:
                    compile(code, f"{workflow_id}/{info.entry}", "exec")
                except SyntaxError as exc:
                    raise WorkflowWriteError(
                        f"代码语法错误（第 {exc.lineno} 行）: {exc.msg}"
                    ) from exc

            manifest_raw: dict[str, Any] | None = None
            if manifest is not None:
                try:
                    manifest_raw = (
                        json.loads(manifest) if isinstance(manifest, str) else dict(manifest)
                    )
                    WorkflowManifest(**manifest_raw)
                except Exception as exc:
                    raise WorkflowWriteError(f"manifest 非法: {exc}") from exc

            old_code = None
            if code is not None:
                try:
                    old_code = (root / info.entry).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    old_code = None

            target_version = (
                str(manifest_raw.get("version") or info.version) if manifest_raw else info.version
            )
            snap = snapshot(
                self._history_root(),
                workflow_id,
                root,
                note=note or "更新前自动快照",
                source="update",
            )
            try:
                if code is not None:
                    write_atomic(root / info.entry, code)
                if manifest_raw is not None:
                    write_atomic(
                        root / "manifest.json",
                        json.dumps(manifest_raw, ensure_ascii=False, indent=2) + "\n",
                    )
                if readme is not None:
                    write_atomic(root / "README.md", readme)
                self.registry.scan_workflows()
                check = self.registry.validate_workflow(workflow_id, target_version)
                if not check.valid:
                    raise WorkflowWriteError(
                        "校验未通过，已恢复上一版：" + "；".join(check.errors or ["未知错误"])
                    )
            except Exception as exc:
                ok = self._restore_safely(
                    snapshot_dir(self._history_root(), workflow_id, snap), root
                )
                if not ok:
                    raise WorkflowWriteError(
                        f"写入失败且无法自动恢复，请人工处理：{exc}；"
                        f"更新前快照保留在 {snap}"
                    ) from exc
                if isinstance(exc, WorkflowWriteError):
                    raise
                raise WorkflowWriteError(f"写入失败，已恢复上一版: {exc}") from exc

            changed = [
                name
                for name, value in (("code", code), ("manifest", manifest_raw), ("readme", readme))
                if value is not None
            ]
            self._log.warning(f"更新 Workflow: {workflow_id}@{target_version}（快照 {snap}）")
            return {
                "success": True,
                "workflow_id": workflow_id,
                "version": target_version,
                "changed": changed,
                "diff": count_diff(old_code, code),
                "snapshot": snap,
                "digest": workflow_digest(root),
                "validation": {"valid": True, "errors": []},
            }

    def list_workflow_history(self, workflow_id: str, limit: int = 20) -> list[dict[str, Any]]:
        """列出快照，按时间倒序。"""
        self.registry.get_workflow(workflow_id)
        return list_history(self._history_root(), workflow_id)[: max(1, min(int(limit), 100))]

    def rollback_workflow(self, workflow_id: str, snapshot_name: str) -> dict[str, Any]:
        """恢复到指定快照；回滚前会先把当前版本存一份。"""
        with self._workflow_write_lock:
            self._ensure_write_enabled()
            info = self.registry.get_workflow(workflow_id)
            root = Path(info.path).resolve()
            source = snapshot_dir(self._history_root(), workflow_id, snapshot_name)

            backup = snapshot(
                self._history_root(),
                workflow_id,
                root,
                note=f"回滚前备份（目标 {snapshot_name}）",
                source="rollback-backup",
                prune=False,
            )
            version = info.version
            try:
                restore(source, root)
                self.registry.scan_workflows()
                version = self._manifest_version(root, info.version)
                check = self.registry.validate_workflow(workflow_id, version)
                if not check.valid:
                    raise WorkflowWriteError(
                        "快照校验失败：" + "；".join(check.errors or ["未知错误"])
                    )
            except Exception as exc:
                ok = self._restore_safely(
                    snapshot_dir(self._history_root(), workflow_id, backup), root
                )
                if not ok:
                    raise WorkflowWriteError(
                        f"回滚失败且无法自动恢复，请人工处理：{exc}；"
                        f"回滚前备份保留在 {backup}"
                    ) from exc
                if isinstance(exc, WorkflowWriteError):
                    raise
                raise WorkflowWriteError(f"回滚失败，已恢复回滚前状态: {exc}") from exc

            # 回滚完成后再裁剪，避免删掉本次正在使用的源快照
            prune_history(self._history_root(), workflow_id)
            self._log.warning(f"回滚 Workflow: {workflow_id} -> {snapshot_name}")
            return {
                "success": True,
                "workflow_id": workflow_id,
                "version": version,
                "snapshot": snapshot_name,
                "backup": backup,
                "digest": workflow_digest(root),
                "validation": {"valid": True, "errors": []},
            }

    # ---------------------------- _lib 公共步骤库 ----------------------------
    def _lib_root(self) -> Path:
        return Path(self.registry.root) / "_lib"

    @staticmethod
    def _check_lib_name(name: str) -> str:
        cleaned = (name or "").strip().replace("\\", "/")
        if not cleaned or not cleaned.endswith(".py"):
            raise WorkflowWriteError("模块名必须以 .py 结尾，如 popups.py 或 sites/jd.py")
        parts = cleaned.split("/")
        if any(part in ("", ".", "..") for part in parts):
            raise WorkflowWriteError(f"模块名非法: {name}")
        return cleaned

    def list_lib_modules(self) -> list[dict[str, Any]]:
        """公共库模块清单（名称 + 大小 + 修改时间 + 被哪些 Workflow 引用）。

        引用关系靠静态扫描 Workflow 源码里的 `from _lib.x import ...` 得出，
        用于提示「改这个模块会影响哪几个流程」——改动会热重载，且不在快照范围内。
        """
        root = self._lib_root()
        items: list[dict[str, Any]] = []
        if not root.is_dir():
            return items
        usage, names = self._lib_usage_map()
        # 最新修改的排前面：新建的模块立刻能在第一行看到
        candidates = sorted(root.rglob("*.py"), key=lambda item: item.stat().st_mtime, reverse=True)
        for path in candidates:
            stat = path.stat()
            relative = path.relative_to(root).as_posix()
            module_id = relative[:-3].replace("/", ".")
            used_by = sorted(
                workflow_id
                for workflow_id, imported in usage.items()
                if any(name == module_id or name.startswith(module_id + ".") for name in imported)
            )
            used_by_labels = [
                f"{names[workflow_id]}（{workflow_id}）" if names.get(workflow_id) else workflow_id
                for workflow_id in used_by
            ]
            references = [{"id": workflow_id, "name": names.get(workflow_id, "")} for workflow_id in used_by]
            items.append(
                {
                    "name": relative,
                    "size": stat.st_size,
                    "updated_at": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
                    "ref_count": len(used_by),
                    "used_by": used_by,
                    "used_by_labels": used_by_labels,
                    "references": references,
                }
            )
        return items

    def _lib_usage_map(self) -> tuple[dict[str, set[str]], dict[str, str]]:
        """返回 (workflow_id -> 引用到的 _lib 模块集合, workflow_id -> 名称)。"""
        pattern = re.compile(
            r"^\s*(?:from\s+_lib\.([\w.]+)\s+import|import\s+_lib\.([\w.]+))", re.MULTILINE
        )
        usage: dict[str, set[str]] = {}
        names: dict[str, str] = {}
        for info in self.registry.list_workflows():
            entry = Path(info.path)
            directory = entry.parent if entry.suffix else entry
            imported: set[str] = set()
            try:
                sources = list(directory.rglob("*.py"))
            except OSError:
                sources = []
            for source in sources:
                try:
                    if source.stat().st_size > 512 * 1024:  # 跳过异常大文件，避免拖慢页面
                        continue
                    text = source.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                for match in pattern.finditer(text):
                    imported.add(match.group(1) or match.group(2))
            names[info.id] = (info.name or "").strip()
            if imported:
                usage[info.id] = imported
        return usage, names

    def get_lib_module(self, name: str) -> dict[str, Any]:
        """读取公共库模块源码。"""
        rel = self._check_lib_name(name)
        path = self._lib_root() / rel
        if not path.is_file() or not is_within(path.resolve(), self._lib_root().resolve()):
            raise WorkflowWriteError(f"模块不存在: {name}")
        return {"name": rel, "source": path.read_text(encoding="utf-8", errors="replace")}

    def write_lib_module(
        self, name: str, source: str, *, check_write_enabled: bool = True
    ) -> dict[str, Any]:
        """创建/更新公共库模块。语法校验 + 原子写；改动由指纹机制自动热重载。

        check_write_enabled：MCP（AI）写入受 workflow.write_enabled 门禁；
        管理后台是人操作，不检查。
        """
        with self._workflow_write_lock:
            if check_write_enabled:
                self._ensure_write_enabled()
            rel = self._check_lib_name(name)
            text = source or ""
            if not text.strip():
                raise WorkflowWriteError("源码不能为空")
            try:
                compile(text, rel, "exec")
            except SyntaxError as exc:
                raise WorkflowWriteError(f"代码语法错误（第 {exc.lineno} 行）: {exc.msg}") from exc
            root = self._lib_root()
            path = root / rel
            if not is_within(path.resolve() if path.exists() else path, root.resolve()):
                raise WorkflowWriteError(f"模块名非法: {name}")
            ensure_dir(path.parent)
            write_atomic(path, text)
            self._log.info(f"公共库模块已写入: {rel}")
            return {"name": rel, "size": len(text.encode("utf-8"))}

    def describe_credentials(self) -> list[dict[str, Any]]:
        """凭据契约视图：代号 + 字段名清单。值永远不提供（见 credential_store）。"""
        return self.credential_store.list_meta()

    # ---------------------------- 计划任务 ----------------------------
    def _run_scheduled_workflow(
        self,
        profile_id: str,
        workflow_id: str,
        params: dict[str, Any],
        *,
        batch_id: str | None = None,
        schedule_id: str | None = None,
        schedule_name: str | None = None,
        target_label: str = "",
    ):
        return self.submit_task(
            profile_id=profile_id,
            workflow_id=workflow_id,
            params=params,
            batch_id=batch_id,
            schedule_id=schedule_id,
            schedule_name=schedule_name,
            target_label=target_label,
        )

    def list_schedules(self) -> list[dict[str, Any]]:
        return self.schedule_manager.list()

    def create_schedule(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._check_schedule_targets(
            str(payload.get("workflow_id") or ""),
            payload.get("targets"),
            payload.get("params"),
            payload.get("account_param"),
        )
        return self.schedule_manager.create(payload)

    def update_schedule(self, schedule_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        if patch.get("workflow_id") is not None and not str(patch["workflow_id"]).strip():
            raise ScheduleInvalid("Workflow 不能为空")
        current = self.schedule_manager.get(schedule_id)
        workflow_id = str(patch.get("workflow_id") or current["workflow_id"])
        if patch.get("workflow_id"):
            self.registry.get_workflow(workflow_id)
        # 只改参数/账号时也要按「合并后的目标」重新校验，避免计划建好后才在触发时出错
        self._check_schedule_targets(
            workflow_id,
            patch.get("targets", current.get("targets")),
            patch.get("params", current.get("params")),
            patch.get("account_param", current.get("account_param")),
        )
        return self.schedule_manager.update(schedule_id, patch)

    def _check_schedule_targets(
        self,
        workflow_id: str,
        targets: Any,
        params: dict[str, Any] | None,
        account_param: Any = None,
    ) -> None:
        """计划落库前逐个账号做存在性与参数校验，错误指向具体账号。

        account_param 是「账号字段」（如 shop）：同一浏览器可配多个账号目标，
        用该字段的取值区分；要求每个目标的生效参数里都有值且同浏览器下不重复。
        """
        info = self.registry.get_workflow(workflow_id)
        shared = params or {}
        account_key = str(account_param or "").strip()
        if account_key:
            spec = info.params.get(account_key)
            if spec is None:
                raise ScheduleInvalid(f"账号字段 {account_key} 不在 Workflow 参数定义中")
            if spec.type not in ("string", "integer"):
                raise ScheduleInvalid(f"账号字段 {account_key} 必须是字符串或整数类型")
        seen_accounts: set[tuple[str, str]] = set()
        for target in targets or []:
            profile_id = str(target.get("profile_id") or "")
            profile = self.pm.get_profile(profile_id)
            if not profile.enabled:
                raise ProfileDisabled(profile_id)
            merged = {**shared, **(target.get("params") or {})}
            try:
                self.registry.validate_params(info.id, merged, info.version)
            except Exception as exc:
                raise ScheduleInvalid(f"账号 {profile_id} 的参数不合法: {exc}") from exc
            if account_key:
                value = str(merged.get(account_key) or "").strip()
                if not value:
                    raise ScheduleInvalid(f"账号 {profile_id} 缺少账号字段 {account_key} 的值")
                key = (profile_id, value)
                if key in seen_accounts:
                    raise ScheduleInvalid(
                        f"同一浏览器下账号重复: {profile_id} / {account_key}={value}"
                    )
                seen_accounts.add(key)

    def delete_schedule(self, schedule_id: str) -> bool:
        return self.schedule_manager.delete(schedule_id)

    def run_schedule(self, schedule_id: str) -> dict[str, Any]:
        if self._schedule_runner is None:
            raise ScheduleInvalid("调度器尚未启动")
        return self._schedule_runner.run_now(schedule_id)

    # ---------------------------- Task ----------------------------
    def submit_task(
        self,
        profile_id: str,
        workflow_id: str,
        params: dict[str, Any] | None = None,
        workflow_version: str | None = None,
        timeout: int | None = None,
        max_runtime: int | None = None,
        *,
        batch_id: str | None = None,
        schedule_id: str | None = None,
        schedule_name: str | None = None,
        target_label: str = "",
    ) -> TaskInfo:
        return self._annotate_task(
            self.scheduler.submit(
                profile_id=profile_id,
                workflow_id=workflow_id,
                params=params or {},
                workflow_version=workflow_version,
                timeout=timeout,
                max_runtime=max_runtime,
                batch_id=batch_id,
                schedule_id=schedule_id,
                schedule_name=schedule_name,
                target_label=target_label,
            )
        )

    def list_task_batches(
        self,
        *,
        profile_id: str | None = None,
        workflow_id: str | None = None,
        status: TaskStatus | str | None = None,
        schedule_id: str | None = None,
        keyword: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        """任务中心分组视图：一次触发一行，手动提交归入 ungrouped。

        命名映射只取一次：20 个批次各跑一次 _name_maps 会扫描 registry + Profile 表，
        是之前列表卡顿的主因。
        """
        result = self.tm.list_batches(
            profile_id=profile_id,
            workflow_id=workflow_id,
            status=status,
            schedule_id=schedule_id,
            keyword=keyword,
            limit=limit,
            offset=offset,
        )
        workflows, profiles = self._name_maps()

        def annotate(tasks: list[TaskInfo]) -> None:
            for task in tasks:
                task.workflow_name = workflows.get(task.workflow_id, "") or task.workflow_name
                task.profile_name = profiles.get(task.profile_id, "") or task.profile_name

        for item in result["items"]:
            annotate(item["tasks"])
            head = item["tasks"][0] if item["tasks"] else None
            if head is not None:
                item["workflow_name"] = head.workflow_name
        annotate(result["ungrouped"])
        return result

    def get_task(self, task_id: str) -> TaskInfo:
        return self._annotate_task(self.tm.get_task(task_id))

    def _name_maps(self) -> tuple[dict[str, str], dict[str, str]]:
        """workflow_id / profile_id -> 名称；已删除的对象查不到，保留任务里的历史名称。"""
        workflows: dict[str, str] = {}
        for info in self.registry.list_workflows(include_invalid=True):
            workflows.setdefault(info.id, (info.name or "").strip())
        profiles = {p.id: (p.name or "").strip() for p in self.pm.list_profiles()}
        return workflows, profiles

    def _annotate_tasks(self, tasks: list[TaskInfo]) -> list[TaskInfo]:
        workflows, profiles = self._name_maps()
        for task in tasks:
            task.workflow_name = workflows.get(task.workflow_id, "") or task.workflow_name
            task.profile_name = profiles.get(task.profile_id, "") or task.profile_name
        return tasks

    def _annotate_task(self, task: TaskInfo) -> TaskInfo:
        return self._annotate_tasks([task])[0]

    def list_tasks(
        self,
        *,
        profile_id: str | None = None,
        workflow_id: str | None = None,
        status: TaskStatus | str | None = None,
        keyword: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[TaskInfo]:
        return self._annotate_tasks(
            self.tm.list_tasks(
                profile_id=profile_id,
                workflow_id=workflow_id,
                status=status,
                keyword=keyword,
                limit=limit,
                offset=offset,
            )
        )

    def count_tasks(
        self,
        *,
        profile_id: str | None = None,
        workflow_id: str | None = None,
        status: TaskStatus | str | None = None,
        keyword: str | None = None,
    ) -> int:
        return self.tm.count_tasks(
            profile_id=profile_id, workflow_id=workflow_id, status=status, keyword=keyword
        )

    def cancel_task(self, task_id: str) -> TaskInfo:
        return self._annotate_task(self.scheduler.cancel(task_id))

    def delete_profile(self, profile_id: str) -> dict[str, Any]:
        """删除 Profile 记录，保留用户数据目录（登录态不随之删除）。"""
        profile = self.pm.delete_profile(profile_id)
        return {
            "success": True,
            "profile_id": profile.id,
            "user_data_path": profile.user_data_path,
            "kept_data_dir": True,
        }

    def import_workflow_archive(self, filename: str, content_base64: str) -> dict[str, Any]:
        """从 base64 内容导入 Workflow ZIP。"""
        try:
            data = base64.b64decode(content_base64, validate=True)
        except Exception as exc:
            raise WorkflowImportError(f"content_base64 不是合法的 base64: {exc}") from exc
        return self.import_workflow(data, filename)

    def export_workflow_archive(
        self, workflow_id: str, version: str | None = None
    ) -> dict[str, Any]:
        """把 Workflow 导出为 ZIP，返回文件名与 base64 内容。"""
        filename, data = self.export_workflow(workflow_id, version)
        return {
            "filename": filename,
            "size": len(data),
            "content_base64": base64.b64encode(data).decode("ascii"),
        }

    def set_scheduler_paused(self, paused: bool) -> dict[str, Any]:
        """暂停或恢复调度。暂停期间不接受新任务、队列不出队，正在跑的跑完为止。"""
        result = self.scheduler.pause() if paused else self.scheduler.resume()
        self._log.warning(f"调度器{'暂停' if paused else '恢复'}: {result}")
        return result

    def clear_task_queue(self) -> dict[str, Any]:
        """清空排队任务，只取消 QUEUED，正在执行的不动。"""
        return self.scheduler.clear_queue()

    def retry_task(self, task_id: str) -> TaskInfo:
        return self._annotate_task(self.scheduler.retry(task_id))

    def retry_batch(self, batch_id: str) -> dict[str, Any]:
        """一键重试：把该批次里失败/超时/取消的任务全部重新入队。

        单个任务重试失败（例如 Workflow 已被停用）不影响其它任务，逐个返回原因。
        """
        targets = self.tm.list_batch_retryable(batch_id)
        if not targets:
            raise ValueError("这个批次里没有可重试的任务（只有失败/超时/取消可以重试）")
        retried: list[str] = []
        failed: list[dict[str, str]] = []
        for task in targets:
            try:
                self.scheduler.retry(task.id)
                retried.append(task.id)
            except Exception as exc:
                failed.append({"task_id": task.id, "reason": str(exc)})
        return {"batch_id": batch_id, "retried": retried, "failed": failed}

    def get_task_logs(
        self,
        task_id: str,
        limit: int | None = None,
        offset: int = 0,
        tail: bool = False,
        level: str | None = None,
    ) -> list[dict[str, Any]]:
        """任务日志。limit=None 全部；tail=True 取最后 limit 条；level 按级别过滤。"""
        self.tm.get_task(task_id)  # 不存在时抛 TaskNotFound
        entries = self.tm.get_logs(task_id, limit=limit, offset=offset, tail=tail, level=level)
        return [entry.model_dump(mode="json") for entry in entries]

    def count_task_logs(self, task_id: str, level: str | None = None) -> int:
        self.tm.get_task(task_id)
        return self.tm.count_logs(task_id, level=level)

    def get_task_result(self, task_id: str) -> dict[str, Any]:
        task = self.get_task(task_id)
        return {
            "task_id": task.id,
            "workflow": task.workflow_id,
            "workflow_name": task.workflow_name,
            "profile": task.profile_id,
            "profile_name": task.profile_name,
            "status": task.status.value,
            "success": task.status == TaskStatus.SUCCESS,
            "result": task.result,
            "error": task.error,
            "error_type": task.error_type,
            "duration_seconds": task.duration_seconds,
            "screenshots": self.list_task_screenshots(task_id),
            "files": self.list_task_files(task_id),
        }

    def build_task_archive(self, task_id: str) -> tuple[str, bytes]:
        """把任务的下载文件与截图打包成 ZIP。"""
        task = self.tm.get_task(task_id)
        buffer = BytesIO()
        added = 0
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for base, prefix in (
                (self.settings.downloads_dir, "files"),
                (self.settings.screenshots_dir, "screenshots"),
            ):
                directory = Path(base) / task_id
                if not directory.is_dir():
                    continue
                for path in sorted(directory.rglob("*")):
                    if path.is_file():
                        archive.write(path, f"{prefix}/{path.relative_to(directory).as_posix()}")
                        added += 1
            archive.writestr(
                "task.json",
                json.dumps(
                    {
                        "task_id": task.id,
                        "workflow": task.workflow_id,
                        "workflow_version": task.workflow_version,
                        "profile": task.profile_id,
                        "status": task.status.value,
                        "params": task.params,
                        "result": task.result,
                        "error": task.error,
                        "created_at": task.created_at.isoformat() if task.created_at else None,
                        "finished_at": task.finished_at.isoformat() if task.finished_at else None,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
            )
        if added == 0:
            raise BrowserAgentError("该任务没有可打包的产物")
        return f"{task_id}.zip", buffer.getvalue()

    def list_task_screenshots(self, task_id: str) -> list[dict[str, Any]]:
        return self._list_artifacts(self.settings.screenshots_dir / task_id, f"/files/screenshots/{task_id}")

    def list_task_files(self, task_id: str) -> list[dict[str, Any]]:
        return self._list_artifacts(self.settings.downloads_dir / task_id, f"/files/downloads/{task_id}")

    def get_failure_context(self, task_id: str) -> dict[str, Any]:
        """读取任务最近一次失败现场：诊断、堆栈、参数、DOM 与截图地址。

        先确认任务存在，再用任务记录里的 id 拼目录并做 is_within 校验：
        调用方传入的字符串不直接参与路径拼接。
        """
        task = self.tm.get_task(task_id)
        root = Path(self.settings.screenshots_dir).resolve()
        directory = (root / task.id).resolve()
        if directory == root or not is_within(directory, root):
            raise BrowserAgentError(f"非法任务目录: {task_id}")

        candidates = sorted(
            directory.glob("failure_*.json"),
            key=lambda path: path.stat().st_mtime_ns,
        )
        if not candidates:
            return {
                "task_id": task.id,
                "available": False,
                "message": "该任务没有保存失败现场（成功、取消、超时，或失败时未开启采集）",
            }

        latest = candidates[-1]
        try:
            data = json.loads(latest.read_text(encoding="utf-8"))
        except Exception as exc:
            raise BrowserAgentError(f"失败现场文件无法解析: {latest.name}（{exc}）") from exc

        data["available"] = True
        data["context_file"] = latest.name
        data["context_url"] = sign_path(
            f"/files/screenshots/{task.id}/{latest.name}", self._runtime_auth_token
        )
        for field, url_field in (("dom_file", "dom_url"), ("screenshot", "screenshot_url")):
            name = data.get(field)
            if is_plain_filename(name):
                data[url_field] = sign_path(
                    f"/files/screenshots/{task.id}/{name}", self._runtime_auth_token
                )
            elif name:
                # 篡改过的现场文件不能拿来拼 URL
                data.pop(field, None)
        return data

    # ---------------------------- 经验库 ----------------------------
    def list_knowledge(self) -> list[dict[str, Any]]:
        """列出经验库全部条目（标题、标签、来源主题）。"""
        return knowledge.list_entries(self.settings.knowledge_dir)

    def get_knowledge(
        self, scope: str | None = None, query: str | None = None, limit: int = 10
    ) -> list[dict[str, Any]]:
        """按主题读全文，或按关键词搜条目。"""
        root = self.settings.knowledge_dir
        if query:
            return knowledge.search(root, query, scope=scope, limit=limit)
        if scope:
            return knowledge.read_scope(root, scope)
        return knowledge.list_entries(root)

    def remember_knowledge(
        self,
        scope: str,
        content: str,
        title: str | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """追加或更新一条经验。同标题视为更新。"""
        return knowledge.remember(
            self.settings.knowledge_dir, scope, content, title=title, tags=tags
        )

    def knowledge_hints(self, text: str, limit: int = 3) -> list[dict[str, Any]]:
        """根据上下文文本匹配经验条目。"""
        return knowledge.hints_for(self.settings.knowledge_dir, text, limit=limit)

    # ---------------------------- 页面检查 ----------------------------
    def inspect_page(
        self,
        profile_id: str,
        url: str,
        *,
        wait_for: str | None = None,
        max_elements: int = 80,
    ) -> dict[str, Any]:
        """在指定 Profile 里打开页面，返回可交互元素与选择器建议。

        用于 AI 编写/修复 Workflow 前确认页面结构。Profile 正在执行任务时直接拒绝，
        避免把检查排到任务后面等几分钟。
        """
        status = self.pm.get_profile_status(profile_id)
        if status.current_task_id:
            raise InspectError(
                f"Profile {profile_id} 正在执行任务 {status.current_task_id}，"
                "请换一个空闲 Profile，或等任务结束后再检查页面"
            )
        self.pm.start_profile(profile_id)
        return self.pm.run_in_profile_thread(
            profile_id, self._inspect_in_thread, profile_id, url, wait_for, max_elements
        )

    def _inspect_in_thread(
        self, profile_id: str, url: str, wait_for: str | None, max_elements: int
    ) -> dict[str, Any]:
        browser = self.pm.get_browser(profile_id)
        return _inspect_page(browser, url, wait_for=wait_for, max_elements=max_elements)

    # ---------------------------- 系统 ----------------------------
    def get_system_status(self) -> dict[str, Any]:
        profiles = self.pm.list_profiles()
        items: list[dict[str, Any]] = []
        running_count = 0
        for profile in profiles:
            status = self.pm.get_profile_status(profile.id, quick=True)
            if status.status.value == "RUNNING":
                running_count += 1
            # 明细只带活跃（非 STOPPED）的：总览只需要计数和异常，不放大载荷
            if status.status.value != "STOPPED":
                items.append(
                    {
                        "id": profile.id,
                        "name": profile.name,
                        "port": profile.port,
                        "status": status.status.value,
                        "pid": status.pid,
                    }
                )

        workflows = self.registry.list_workflows()
        memory = psutil.virtual_memory()
        return {
            "version": ENGINE_VERSION,
            "started": self._started,
            "server": self.runtime_server(),
            "started_at": (
                self._started_at.replace(tzinfo=timezone.utc).isoformat(timespec="seconds")
                if self._started_at
                else None
            ),
            "uptime_seconds": (
                round((datetime.now(timezone.utc).replace(tzinfo=None) - self._started_at).total_seconds(), 1)
                if self._started_at
                else None
            ),
            "profiles": {
                "total": len(profiles),
                "running": running_count,
                "items": items,
            },
            "workflows": {
                "total": len(workflows),
                "enabled": sum(1 for w in workflows if w.enabled),
                "invalid": sum(1 for w in workflows if not w.valid),
            },
            "tasks": self.tm.count_by_status(),
            "scheduler": self.scheduler.status(),
            "auth": {"token_required": bool(self._runtime_auth_token)},
            "cleanup": dict(self._cleanup_meta),
            "system": {
                "cpu_percent": psutil.cpu_percent(interval=None),
                "memory_percent": memory.percent,
                "memory_used_mb": round(memory.used / 1024 / 1024, 1),
                "python": platform.python_version(),
                "platform": platform.platform(),
            },
        }

    def run_cleanup(self) -> dict[str, Any]:
        result = self._cleanup_once("manual")
        self._log.info(f"手动清理完成: {result}")
        return result

    def get_metrics(self, days: int = 7, top_errors: int = 5, workflow_limit: int = 20) -> dict[str, Any]:
        data = self.tm.metrics(days=days, top_errors=top_errors, workflow_limit=workflow_limit)
        # 历史任务保留，但标明对应 Workflow 是否还存在（已删除的目录），并带上可读名称
        names: dict[str, str] = {}
        for info in self.registry.list_workflows(include_invalid=True):
            names.setdefault(info.id, (info.name or "").strip())
        for item in data["workflows"]:
            item["exists"] = item["workflow_id"] in names
            item["workflow_name"] = names.get(item["workflow_id"], "")
        return data

    def get_overview(self, days: int = 14, ranking_limit: int = 10) -> dict[str, Any]:
        """总览页数据：累计指标、近 N 天趋势、Workflow 执行排行（带名称与是否存在）。"""
        data = self.tm.overview(days=days, ranking_limit=ranking_limit)
        names: dict[str, str] = {}
        for info in self.registry.list_workflows(include_invalid=True):
            names.setdefault(info.id, (info.name or "").strip())
        for item in data["ranking"]:
            item["exists"] = item["workflow_id"] in names
            item["workflow_name"] = names.get(item["workflow_id"], "")
        return data

    def runtime_server(self) -> dict[str, Any]:
        """实际监听地址。命令行 --host/--port 会覆盖配置文件，这里以运行时为准。"""
        host = os.environ.get("BA_RUNTIME_HOST") or self.settings.server.host
        raw_port = os.environ.get("BA_RUNTIME_PORT", "")
        port = int(raw_port) if raw_port.isdigit() else self.settings.server.port
        return {"host": host, "port": port, "source": "cli" if raw_port else "config"}

    def get_settings(self) -> dict[str, Any]:
        data = self.settings.to_json(mask_secrets=True)
        data["runtime"] = self.runtime_server()
        return data

    def update_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        """运行时更新配置。部分字段需要重启或空闲状态才生效。"""
        applied: list[str] = []          # 立即生效
        requires_restart: list[str] = []  # 已落盘，重启后生效
        requires_idle: list[str] = []
        changed: list[str] = []           # 所有被修改的字段（决定是否落盘）

        # 先整体校验，避免中途报错留下「内存已改、文件未存」的半套配置
        numeric_rules = {
            "max_concurrent_profiles": (1, "max_concurrent_profiles 必须 >= 1"),
            "default_timeout": (1, "default_timeout 必须 > 0"),
            "retry_times": (0, "retry_times 不能为负"),
            "artifact_retention_days": (1, "artifact_retention_days 必须 >= 1"),
        }
        for field, (minimum, message) in numeric_rules.items():
            value = payload.get(field)
            if value is None:
                continue
            if field == "default_timeout" and int(value) <= 0:
                raise ValueError(message)
            if field != "default_timeout" and int(value) < minimum:
                raise ValueError(message)

        # 监听与远程访问：先按「改完之后」的有效值校验，避免存下无法启动的配置
        server = self.settings.server
        cur_host = (server.host or "").strip()
        new_host = cur_host
        if payload.get("server_host") is not None:
            new_host = str(payload["server_host"]).strip()
            if not new_host:
                raise ValueError("监听地址不能为空；仅本机访问请填 127.0.0.1")
            if "://" in new_host or "/" in new_host or any(ch.isspace() for ch in new_host):
                raise ValueError(
                    "监听地址只填 IP 或主机名（如 127.0.0.1、0.0.0.0），不要带 http://、端口或路径"
                )
        new_port = server.port
        if payload.get("server_port") is not None:
            new_port = int(payload["server_port"])
            if not 1 <= new_port <= 65535:
                raise ValueError("server_port 必须在 1-65535 之间")
        new_allow_remote = server.allow_remote
        if payload.get("allow_remote") is not None:
            new_allow_remote = bool(payload["allow_remote"])
        new_token = server.auth_token
        token = payload.get("auth_token")
        if token is not None and token != "***":
            new_token = str(token).strip()
        if not is_loopback_host(new_host):
            if not new_allow_remote:
                raise ValueError(
                    f"监听地址 {new_host} 不是本机回环地址：请同时开启「允许远程访问」"
                )
            if not new_token:
                raise ValueError(f"对外监听 {new_host} 必须先配置访问令牌（请先保存访问令牌）")

        if payload.get("max_concurrent_profiles") is not None:
            if not self.scheduler.set_max_concurrency(int(payload["max_concurrent_profiles"])):
                raise TaskStateError("-", "存在运行中或排队任务，请等待空闲后再调整并发上限")
            applied.append("scheduler.max_concurrent_profiles")
            changed.append("scheduler.max_concurrent_profiles")

        if payload.get("default_timeout") is not None:
            self.scheduler.set_default_timeout(int(payload["default_timeout"]))
            applied.append("scheduler.default_timeout")
            changed.append("scheduler.default_timeout")

        if payload.get("retry_times") is not None:
            self.settings.scheduler.retry_times = int(payload["retry_times"])
            self.scheduler.set_retry_times(int(payload["retry_times"]))
            applied.append("scheduler.retry_times")
            changed.append("scheduler.retry_times")

        if payload.get("auto_retry") is not None:
            self.settings.scheduler.auto_retry = bool(payload["auto_retry"])
            self.scheduler.set_auto_retry(self.settings.scheduler.auto_retry)
            applied.append("scheduler.auto_retry")
            changed.append("scheduler.auto_retry")

        if payload.get("artifact_retention_days") is not None:
            self.settings.storage.artifact_retention_days = int(payload["artifact_retention_days"])
            applied.append("storage.artifact_retention_days")
            changed.append("storage.artifact_retention_days")

        if "keep_alive" in payload and payload["keep_alive"] is not None:
            self.settings.browser.keep_alive = bool(payload["keep_alive"])
            applied.append("browser.keep_alive")
            changed.append("browser.keep_alive")

        if "close_after_task" in payload and payload["close_after_task"] is not None:
            self.settings.browser.close_after_task = bool(payload["close_after_task"])
            applied.append("browser.close_after_task")
            changed.append("browser.close_after_task")

        if "headless" in payload and payload["headless"] is not None:
            self.settings.browser.headless = bool(payload["headless"])
            applied.append("browser.headless（下次启动浏览器生效）")
            changed.append("browser.headless")

        for field_name in ("downloads", "screenshots"):
            if payload.get(field_name):
                setattr(self.settings.storage, field_name, str(payload[field_name]))
                applied.append(f"storage.{field_name}")
                changed.append(f"storage.{field_name}")

        if payload.get("log_retention_days") is not None:
            self.settings.storage.log_retention_days = int(payload["log_retention_days"])
            changed.append("storage.log_retention_days")
            requires_restart.append("storage.log_retention_days（已保存，重启后生效）")

        # 监听地址 / 端口 / 远程开关 / 令牌：写入配置但必须重启才生效；
        # 只有值确实变化时才标记，避免每次保存都提示「需要重启」
        if new_host != cur_host:
            server.host = new_host
            changed.append("server.host")
            requires_restart.append("server.host（已保存，重启后生效）")
        if new_port != server.port:
            server.port = new_port
            changed.append("server.port")
            requires_restart.append("server.port（已保存，重启后生效）")
        if new_allow_remote != server.allow_remote:
            server.allow_remote = new_allow_remote
            changed.append("server.allow_remote")
            requires_restart.append("server.allow_remote（已保存，重启后生效）")
        if new_token != server.auth_token:
            # 只写配置，不动运行时令牌：签名密钥与鉴权中间件都还是启动时的值
            server.auth_token = new_token
            changed.append("server.auth_token")
            requires_restart.append("server.auth_token（已保存，重启后生效）")
            self._log.info("访问令牌已写入配置，运行时继续使用启动时的令牌")

        write_enabled = payload.get("workflow_write_enabled")
        if write_enabled is not None and bool(write_enabled) != self.settings.workflow.write_enabled:
            self.settings.workflow.write_enabled = bool(write_enabled)
            applied.append("workflow.write_enabled")
            changed.append("workflow.write_enabled")

        # 只要有字段变更就落盘：requires_restart 的配置同样必须持久化
        if changed:
            save_settings(self.settings)
        self._log.info(f"配置更新: changed={changed} applied={applied} restart={requires_restart}")
        return {
            "settings": self.get_settings(),
            "applied": applied,
            "changed": changed,
            "requires_restart": requires_restart,
            "requires_idle": requires_idle,
        }

    # ---------------------------- 内部 ----------------------------
    def _profile_dict(self, config: ProfileConfig, status: ProfileRuntimeStatus) -> dict[str, Any]:
        return {
            "id": config.id,
            "name": config.name,
            "port": config.port,
            "user_data_path": config.user_data_path,
            "enabled": config.enabled,
            "status": status.status.value,
            "connected": status.connected,
            "pid": status.pid,
            "current_task_id": status.current_task_id,
            "last_error": status.last_error,
            "debug_url": status.debug_url,
        }

    def _workflow_dict(self, info: WorkflowInfo) -> dict[str, Any]:
        data = info.model_dump(mode="json")
        data["params"] = {name: spec.model_dump(mode="json") for name, spec in info.params.items()}
        return data

    def _list_artifacts(self, directory: Path, url_prefix: str) -> list[dict[str, Any]]:
        directory = Path(directory)
        if not directory.is_dir():
            return []
        result = []
        for path in sorted(directory.rglob("*")):
            if not path.is_file():
                continue
            if not is_within(path, directory):
                continue
            stat = path.stat()
            relative = path.relative_to(directory).as_posix()
            result.append(
                {
                    "name": relative,
                    "size": stat.st_size,
                    "modified_at": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
                    "url": sign_path(
                        f"{url_prefix}/{relative}", self._runtime_auth_token
                    ),
                }
            )
        return result
