"""Workflow Registry：发现、校验、加载与管理 Workflow。

职责边界：
- 只读取 workflows/ 下的 manifest.json 与入口文件，不启动浏览器、不接触 Profile；
- 负责 manifest 规范性、入口路径安全、参数 schema 构建；
- 启用状态持久化到 SQLite，磁盘上的 manifest 是名称/版本/参数的唯一来源。
"""

from __future__ import annotations

import ast
import hashlib
import os
import importlib.util
import json
import shutil
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Annotated, Any

from loguru import logger
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, create_model
from sqlalchemy import select

from ..core.config import Settings
from ..database.database import Database
from ..database.models import WorkflowRecord
from ..models.workflow import (
    RunnableWorkflow,
    WorkflowInfo,
    WorkflowManifest,
    WorkflowValidationResult,
)
from ..utils.errors import (
    WorkflowDisabled,
    WorkflowInvalid,
    WorkflowLoadError,
    WorkflowNotFound,
    WorkflowParamError,
)
from ..utils.paths import is_within

TYPE_MAP: dict[str, type] = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
    "array": list,
    "object": dict,
}


def _reject_blank(value: str) -> str:
    """required 的 string 不接受空串与纯空白（不去除原始内容，只做拒绝）。"""
    if not value.strip():
        raise ValueError("不能为空或纯空白")
    return value


def _check_default(manifest: WorkflowManifest, name: str, spec: Any, annotation: Any) -> None:
    """manifest 里的 default 必须与声明类型一致，否则严格校验会把运行时坑提前暴露。"""
    try:
        TypeAdapter(annotation, config=ConfigDict(strict=True)).validate_python(spec.default)
    except ValidationError as exc:
        raise WorkflowLoadError(
            manifest.id,
            f"参数 {name} 的 default={spec.default!r} 与声明类型 {spec.type} 不匹配（严格模式）",
        ) from exc


def _dir_signature(directory: Path) -> str:
    """目录内所有 .py 的内容指纹（相对路径 + 文件内容摘要）。

    不能只用「最大 mtime」：文件被旧时间戳覆盖（备份还原、cp -p、跨机同步）时
    最大 mtime 可能不变，会漏掉更新。
    """
    digest = hashlib.md5()
    try:
        paths = sorted(directory.rglob("*.py"))
    except OSError:
        return "0"
    for path in paths:
        try:
            digest.update(str(path.relative_to(directory)).replace("\\", "/").encode("utf-8"))
            digest.update(path.read_bytes())
        except OSError:
            continue
    return digest.hexdigest()


def _version_key(version: str) -> tuple[int, int, int]:
    try:
        major, minor, patch = (int(x) for x in version.split("."))
        return major, minor, patch
    except ValueError:
        return 0, 0, 0


@dataclass
class _Entry:
    directory: Path
    manifest: WorkflowManifest
    error: str | None = None

    @property
    def key(self) -> tuple[str, str]:
        return self.manifest.id, self.manifest.version


class WorkflowRegistry:
    def __init__(
        self,
        settings: Settings,
        database: Database | None = None,
        workflows_root: str | Path | None = None,
        scan_on_init: bool = True,
    ):
        self.settings = settings
        self.db = database or Database(settings.database_path)
        self.db.init_schema()
        self.root = Path(workflows_root) if workflows_root else settings.workflows_dir
        self._log = logger.bind(module="workflow_registry")

        self._entries: dict[tuple[str, str], _Entry] = {}
        self._enabled: dict[tuple[str, str], bool] = {}
        self._errors: list[str] = []
        self._module_cache: dict[tuple[str, str, str], ModuleType] = {}
        self._models: dict[tuple[str, str], type[BaseModel]] = {}
        self._scan_signature: tuple = ()
        self._last_signature_check = 0.0
        self._lock = threading.RLock()
        #: 模块导入专用锁：sys.path / sys.modules / 模块缓存的并发窗口全靠它串行
        self._import_lock = threading.Lock()

        if scan_on_init:
            self.scan_workflows()

    # ---------------------------- 扫描 ----------------------------
    def scan_workflows(self) -> list[WorkflowInfo]:
        with self._lock:
            self._entries.clear()
            self._errors.clear()
            if not self.root.is_dir():
                self._log.warning(f"Workflow 目录不存在: {self.root}")
                return []

            for manifest_path in self._manifest_files():
                self._read_manifest(manifest_path)

            result = self._sync_db()
            self._scan_signature = self._signature()
            self._last_signature_check = time.monotonic()
            return result

    def _manifest_files(self) -> list[Path]:
        """所有 Workflow 的 manifest；跳过 `.history`/`.staging` 等点目录和 `_lib` 等下划线目录。

        编辑快照里同样保存了 manifest.json，不跳过会被当成重复版本扫进来；
        下划线目录是公共步骤库（`_lib/`），不是 Workflow。
        """
        if not self.root.is_dir():
            return []
        result: list[Path] = []
        for path in sorted(self.root.rglob("manifest.json")):
            relative = path.relative_to(self.root)
            if any(part.startswith((".", "_")) for part in relative.parts):
                continue
            result.append(path)
        return result

    def _signature(self) -> tuple:
        """manifest 文件指纹，用于判断是否需要重扫。"""
        signature = []
        for manifest_path in self._manifest_files():
            try:
                stat = manifest_path.stat()
            except OSError:
                continue
            signature.append((str(manifest_path), stat.st_mtime_ns, stat.st_size))
        return tuple(signature)

    def _maybe_reload(self) -> None:
        """检测到 manifest 变化就自动重扫（最多每秒一次），实现 Workflow 热加载。"""
        now = time.monotonic()
        if now - self._last_signature_check < 1.0:
            return
        self._last_signature_check = now
        if self._signature() != self._scan_signature:
            self._log.info("检测到 Workflow 变更，自动重新扫描")
            self.scan_workflows()

    def _read_manifest(self, manifest_path: Path) -> None:
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("manifest 根节点必须是对象")
            manifest = WorkflowManifest(**raw)
        except Exception as exc:
            self._errors.append(f"{manifest_path}: {exc}")
            self._log.warning(f"manifest 解析失败: {manifest_path} ({exc})")
            return

        directory = manifest_path.parent
        entry_path = (directory / manifest.entry).resolve()
        error: str | None = None
        if not is_within(entry_path, directory):
            error = f"entry 指向 Workflow 目录之外: {manifest.entry}"
        elif not entry_path.is_file():
            error = f"入口文件不存在: {manifest.entry}"
        else:
            # 扫描阶段就构建参数模型，把非法 default / pattern 等问题提前暴露
            try:
                self._param_model(manifest)
            except Exception as exc:
                error = str(exc)

        entry = _Entry(directory=directory, manifest=manifest, error=error)
        if entry.key in self._entries:
            self._errors.append(f"{manifest_path}: 重复的 Workflow {manifest.id}@{manifest.version}")
            self._log.warning(f"重复的 Workflow 定义，已忽略: {manifest.id}@{manifest.version} ({manifest_path})")
            return
        self._entries[entry.key] = entry
        if error:
            self._log.warning(f"Workflow {manifest.id} 定义异常: {error}")

    def _sync_db(self) -> list[WorkflowInfo]:
        infos: list[WorkflowInfo] = []
        with self.db.session() as session:
            existing = {(r.id, r.version): r for r in session.scalars(select(WorkflowRecord))}
            # 同一 id 的停用状态跨版本继承：升版本不能让用户停用的 Workflow 复活
            enabled_by_id: dict[str, bool] = {}
            for (wid, _version), record in existing.items():
                enabled_by_id[wid] = enabled_by_id.get(wid, True) and record.enabled
            seen: set[tuple[str, str]] = set()

            for key, entry in self._entries.items():
                manifest = entry.manifest
                seen.add(key)
                record = existing.get(key)
                if record is None:
                    record = WorkflowRecord(
                        id=manifest.id,
                        version=manifest.version,
                        name=manifest.name,
                        path=str(entry.directory),
                        enabled=enabled_by_id.get(manifest.id, True),
                    )
                    session.add(record)
                    session.flush()
                else:
                    record.name = manifest.name
                    record.path = str(entry.directory)
                self._enabled[key] = record.enabled
                infos.append(self._to_info(entry))

            # 磁盘上已删除的 Workflow 同步移除记录
            for key, record in existing.items():
                if key not in seen:
                    session.delete(record)
                    self._enabled.pop(key, None)

        self._module_cache.clear()
        self._models.clear()
        infos.sort(key=lambda i: (i.id, _version_key(i.version)))
        return infos

    # ---------------------------- 查询 ----------------------------
    def list_workflows(
        self, category: str | None = None, enabled_only: bool = False, include_invalid: bool = True
    ) -> list[WorkflowInfo]:
        self._maybe_reload()
        with self._lock:
            result = []
            for entry in self._entries.values():
                info = self._to_info(entry)
                if category and info.category != category:
                    continue
                if enabled_only and not info.enabled:
                    continue
                if not include_invalid and not info.valid:
                    continue
                result.append(info)
            result.sort(key=lambda i: (i.id, i.version))
            return result

    def get_workflow(self, workflow_id: str, version: str | None = None) -> WorkflowInfo:
        self._maybe_reload()
        entry = self._pick_entry(workflow_id, version)
        return self._to_info(entry)

    def get_workflow_manifest(self, workflow_id: str, version: str | None = None) -> WorkflowManifest:
        return self._pick_entry(workflow_id, version).manifest

    def read_readme(self, workflow_id: str, version: str | None = None) -> str | None:
        self._maybe_reload()
        entry = self._pick_entry(workflow_id, version)
        readme = entry.directory / "README.md"
        return readme.read_text(encoding="utf-8") if readme.is_file() else None

    def list_errors(self) -> list[str]:
        return list(self._errors)

    def validate_workflow(self, workflow_id: str, version: str | None = None) -> WorkflowValidationResult:
        self._maybe_reload()
        try:
            entry = self._pick_entry(workflow_id, version)
        except WorkflowNotFound as exc:
            return WorkflowValidationResult(id=workflow_id, version=version, valid=False, errors=[str(exc)])

        errors: list[str] = []
        if entry.error:
            errors.append(entry.error)

        entry_path = (entry.directory / entry.manifest.entry).resolve()
        if is_within(entry_path, entry.directory) and entry_path.is_file():
            try:
                tree = ast.parse(entry_path.read_text(encoding="utf-8"))
                names = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
                if entry.manifest.function not in names:
                    errors.append(f"入口文件中没有定义函数 {entry.manifest.function}()")
            except SyntaxError as exc:
                errors.append(f"入口文件语法错误: {exc}")

        try:
            self._param_model(entry.manifest)
        except Exception as exc:
            errors.append(f"参数定义无法构建校验模型: {exc}")

        return WorkflowValidationResult(
            id=entry.manifest.id,
            version=entry.manifest.version,
            valid=not errors,
            errors=errors,
        )

    # ---------------------------- 启用 / 停用 ----------------------------
    def set_enabled(self, workflow_id: str, enabled: bool, version: str | None = None) -> WorkflowInfo:
        self._maybe_reload()
        entry = self._pick_entry(workflow_id, version)
        with self.db.session() as session:
            record = session.get(WorkflowRecord, entry.key)
            if record is None:
                raise WorkflowNotFound(workflow_id, version)
            record.enabled = enabled
        self._enabled[entry.key] = enabled
        self._log.info(f"{'启用' if enabled else '停用'} Workflow: {workflow_id}@{entry.manifest.version}")
        return self._to_info(entry)

    # ---------------------------- 加载与参数校验 ----------------------------
    def resolve_runnable(self, workflow_id: str, version: str | None = None) -> RunnableWorkflow:
        self._maybe_reload()
        info = self.get_workflow(workflow_id, version)
        if not info.enabled:
            raise WorkflowDisabled(info.id)
        if not info.valid:
            raise WorkflowInvalid(info.id, info.error or "定义非法")
        entry = self._pick_entry(info.id, info.version)
        return RunnableWorkflow(info=info, callable=self._load_callable(entry))

    def validate_params(
        self, workflow_id: str, params: dict[str, Any] | None = None, version: str | None = None
    ) -> dict[str, Any]:
        info = self.get_workflow(workflow_id, version)
        model = self._param_model(self._pick_entry(info.id, info.version).manifest)
        params = dict(params or {})
        try:
            validated = model(**params)
        except ValidationError as exc:
            errors = [
                {"field": ".".join(str(p) for p in item["loc"]) or "(root)", "message": item["msg"]}
                for item in exc.errors()
            ]
            raise WorkflowParamError(info.id, errors) from exc

        data = validated.model_dump()
        for name, spec in info.params.items():
            if spec.choices is not None and data.get(name) is not None and data[name] not in spec.choices:
                raise WorkflowParamError(
                    info.id, [{"field": name, "message": f"取值必须是 {spec.choices} 之一，实际为 {data[name]!r}"}]
                )
        return data

    # ---------------------------- 内部实现 ----------------------------
    def _pick_entry(self, workflow_id: str, version: str | None) -> _Entry:
        with self._lock:
            candidates = [
                entry
                for entry in self._entries.values()
                if entry.manifest.id == workflow_id and (version is None or entry.manifest.version == version)
            ]
        if not candidates:
            raise WorkflowNotFound(workflow_id, version)
        return max(candidates, key=lambda e: e.manifest.version_tuple())

    def _to_info(self, entry: _Entry) -> WorkflowInfo:
        manifest = entry.manifest
        return WorkflowInfo(
            id=manifest.id,
            name=manifest.name,
            version=manifest.version,
            description=manifest.description,
            category=manifest.resolved_category,
            entry=manifest.entry,
            function=manifest.function,
            path=str(entry.directory),
            enabled=self._enabled.get(entry.key, True),
            params=manifest.params,
            timeout=manifest.timeout,
            max_runtime=manifest.max_runtime,
            valid=entry.error is None,
            error=entry.error,
        )

    def _param_model(self, manifest: WorkflowManifest) -> type[BaseModel]:
        key = (manifest.id, manifest.version)
        cached = self._models.get(key)
        if cached is not None:
            return cached

        fields: dict[str, tuple[Any, Any]] = {}
        for name, spec in manifest.params.items():
            annotation: Any = TYPE_MAP.get(spec.type, str)

            # required 只保证字段存在；非空的 string 必须显式拒绝空串与纯空白
            if spec.type == "string" and spec.required and not spec.allow_blank:
                annotation = Annotated[annotation, AfterValidator(_reject_blank)]

            constraints: dict[str, Any] = {}
            if spec.min_length is not None:
                constraints["min_length"] = spec.min_length
            if spec.max_length is not None:
                constraints["max_length"] = spec.max_length
            if spec.pattern:
                constraints["pattern"] = spec.pattern
            if spec.minimum is not None:
                constraints["ge"] = spec.minimum
            if spec.maximum is not None:
                constraints["le"] = spec.maximum

            if spec.required:
                default = Field(..., description=spec.description, **constraints)
            elif spec.default is None:
                annotation = annotation | None
                default = Field(None, description=spec.description, **constraints)
            else:
                _check_default(manifest, name, spec, annotation)
                default = Field(spec.default, description=spec.description, **constraints)
            fields[name] = (annotation, default)

        model = create_model(  # type: ignore[call-overload]
            f"WorkflowParams_{manifest.id.replace('/', '_')}_{manifest.version.replace('.', '_')}",
            # 严格模式：不做 "5" -> 5、"true" -> True 之类的静默转换
            __config__=ConfigDict(extra="forbid", strict=True),
            **fields,
        )
        self._models[key] = model
        return model

    def _load_callable(self, entry: _Entry):
        manifest = entry.manifest
        entry_path = (entry.directory / manifest.entry).resolve()
        if not is_within(entry_path, entry.directory):
            raise WorkflowLoadError(manifest.id, "entry 指向 Workflow 目录之外")
        if not entry_path.is_file():
            raise WorkflowLoadError(manifest.id, f"入口文件不存在: {manifest.entry}")

        # 缓存键 = 入口路径 + 目录内容指纹 + _lib 公共库指纹：
        # 只改同目录 helper 或只改公共库，都会触发重新导入。
        cache_key = (
            str(entry_path),
            _dir_signature(entry_path.parent),
            _dir_signature(self.root / "_lib"),
        )
        # 导入全程持有专用锁：sys.path 增删、sys.modules 清理、缓存读写必须串行，
        # 否则并发加载时同名 helper 会跨 Workflow 污染
        with self._import_lock:
            module = self._module_cache.get(cache_key)
            if module is None:
                module = self._import_module(manifest.id, entry_path)
                self._module_cache = {k: v for k, v in self._module_cache.items() if k[0] != str(entry_path)}
                self._module_cache[cache_key] = module

        func = getattr(module, manifest.function, None)
        if not callable(func):
            raise WorkflowLoadError(manifest.id, f"入口文件中没有可调用函数 {manifest.function}()")
        return func

    def _import_module(self, workflow_id: str, entry_path: Path) -> ModuleType:
        """加载 Workflow 入口模块。必须在 _import_lock 下调用。"""
        directory = str(entry_path.parent)
        # 同目录辅助模块也参与热加载，且不同 Workflow 的同名 helper 不能互相污染；
        # _lib 公共库同理，清掉缓存保证改动后拿到新代码
        self._drop_workflow_modules(directory)
        self._drop_lib_modules()
        self._clear_bytecode_cache(Path(directory), self.root / "_lib")
        importlib.invalidate_caches()

        module_name = "ba_workflow_" + hashlib.md5(str(entry_path).encode("utf-8")).hexdigest()[:12]
        spec = importlib.util.spec_from_file_location(module_name, entry_path)
        if spec is None or spec.loader is None:
            raise WorkflowLoadError(workflow_id, f"无法加载模块: {entry_path}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module

        # 允许 Workflow 目录内的同目录辅助模块互相 import；
        # 仓库根临时进路径，支持 `from _lib.xxx import yyy` 公共步骤库。
        # 两者都在加载后移除，不污染全局路径。
        sys.path.insert(0, directory)
        sys.path.insert(1, str(self.root))
        try:
            spec.loader.exec_module(module)
        except Exception as exc:
            sys.modules.pop(module_name, None)
            raise WorkflowLoadError(workflow_id, f"导入失败: {type(exc).__name__}: {exc}") from exc
        finally:
            for candidate in (str(self.root), directory):
                try:
                    sys.path.remove(candidate)
                except ValueError:
                    pass
        return module

    def _drop_workflow_modules(self, directory: str) -> None:
        """清理 Workflow 相关模块缓存。

        覆盖两种情况：
        1. 模块文件位于当前 Workflow 目录内（辅助模块改动后可重新加载）；
        2. 模块名与当前目录下的 .py 同名（避免另一个 Workflow 的 helper 抢占）。
        已经在运行的任务持有模块对象引用，从 sys.modules 移除不会影响它们。
        """
        local_names = {path.stem for path in Path(directory).glob("*.py")}
        target = os.path.normcase(os.path.abspath(directory))
        for name, module in list(sys.modules.items()):
            if name in local_names:
                sys.modules.pop(name, None)
                continue
            file = getattr(module, "__file__", None)
            if not file:
                continue
            try:
                path = os.path.normcase(os.path.abspath(file))
            except (OSError, ValueError):
                continue
            if path.startswith(target + os.sep):
                sys.modules.pop(name, None)

    def _drop_lib_modules(self) -> None:
        """清理 `_lib` 公共步骤库的模块缓存，改动后重新导入才能拿到新代码。"""
        for name in list(sys.modules):
            if name == "_lib" or name.startswith("_lib."):
                sys.modules.pop(name, None)

    @staticmethod
    def _clear_bytecode_cache(*roots: Path) -> None:
        """清掉 __pycache__。

        源文件「等长改写 + mtime 压回旧值」时（备份还原/cp -p/跨机同步），
        时间戳式 .pyc 校验（mtime+大小）会误判旧字节码有效——必须删掉重编译。
        """
        for root in roots:
            if not root.is_dir():
                continue
            for cache in root.rglob("__pycache__"):
                shutil.rmtree(cache, ignore_errors=True)
