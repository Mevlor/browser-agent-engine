"""Workflow ZIP 包导入。

安全约束（对应设计文档第十八章）：
- 限制压缩包大小、解压总大小与文件数量；
- 拒绝绝对路径、`..` 路径穿越与符号链接；
- 目标目录已存在则拒绝覆盖；
- 只接受带 manifest.json 的目录，导入完成后由 Registry 统一重新扫描。
"""

from __future__ import annotations

import json
import shutil
import stat
import uuid
import zipfile
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from ..models.workflow import WorkflowManifest
from ..utils.errors import WorkflowExportError, WorkflowImportError
from ..utils.paths import ensure_dir, is_within

MAX_ARCHIVE_BYTES = 20 * 1024 * 1024
EXPORT_IGNORE_PARTS = {"__pycache__", ".git"}
MAX_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
MAX_MEMBERS = 2000


@dataclass
class ImportedWorkflow:
    manifest: WorkflowManifest
    path: Path


def import_workflow_zip(data: bytes, workflows_root: Path, filename: str = "") -> ImportedWorkflow:
    label = filename or "workflow.zip"
    if not data:
        raise WorkflowImportError(f"压缩包为空: {label}")
    if len(data) > MAX_ARCHIVE_BYTES:
        raise WorkflowImportError(f"压缩包超过 {MAX_ARCHIVE_BYTES // 1024 // 1024}MB 限制: {label}")

    try:
        archive = zipfile.ZipFile(BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise WorkflowImportError(f"不是合法的 ZIP 文件: {label}") from exc

    with archive:
        members = archive.infolist()
        if len(members) > MAX_MEMBERS:
            raise WorkflowImportError(f"压缩包文件数超过 {MAX_MEMBERS} 个限制")

        total = 0
        for member in members:
            _validate_member(member)
            total += max(0, member.file_size)
        if total > MAX_UNCOMPRESSED_BYTES:
            raise WorkflowImportError("解压后总大小超过限制")

        root = ensure_dir(workflows_root)
        temp_dir = root / f".import_{uuid.uuid4().hex[:8]}"
        ensure_dir(temp_dir)
        try:
            archive.extractall(temp_dir)
            base_dir, manifest = _locate_manifest(temp_dir)

            target = root.joinpath(*manifest.id.split("/"))
            if not is_within(target, root):
                raise WorkflowImportError(f"Workflow id 解析出的目录越界: {manifest.id}")
            if target.exists():
                raise WorkflowImportError(f"目标目录已存在，拒绝覆盖: {target}")

            ensure_dir(target.parent)
            moved = False
            try:
                if base_dir == temp_dir:
                    # 压缩包根目录就是 Workflow 目录：整体移动
                    shutil.move(str(temp_dir), str(target))
                else:
                    shutil.move(str(base_dir), str(target))
                moved = True
                _validate_entry(target, manifest)
            except Exception:
                if moved:
                    shutil.rmtree(target, ignore_errors=True)
                raise
            return ImportedWorkflow(manifest=manifest, path=target)
        finally:
            if temp_dir.exists():
                shutil.rmtree(temp_dir, ignore_errors=True)


def export_workflow_zip(directory: Path, filename: str = "") -> tuple[str, bytes]:
    """把 Workflow 目录打包成 ZIP，返回 (文件名, 内容)。"""
    directory = Path(directory)
    if not directory.is_dir():
        raise WorkflowExportError(f"Workflow 目录不存在: {directory}")

    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(directory.rglob("*")):
            if not path.is_file():
                continue
            relative = path.relative_to(directory)
            if any(part in EXPORT_IGNORE_PARTS for part in relative.parts):
                continue
            if path.suffix == ".pyc":
                continue
            archive.write(path, relative.as_posix())

    safe_name = filename or f"{directory.name}.zip"
    if not safe_name.endswith(".zip"):
        safe_name += ".zip"
    return safe_name, buffer.getvalue()


def _validate_member(member: zipfile.ZipInfo) -> None:
    name = member.filename.replace("\\", "/")
    if name.startswith("/") or ".." in name.split("/"):
        raise WorkflowImportError(f"压缩包包含非法路径: {member.filename}")
    mode = member.external_attr >> 16
    if mode and stat.S_ISLNK(mode):
        raise WorkflowImportError(f"压缩包包含符号链接，已拒绝: {member.filename}")


def _locate_manifest(temp_dir: Path) -> tuple[Path, WorkflowManifest]:
    candidates = list(temp_dir.rglob("manifest.json"))
    if not candidates:
        raise WorkflowImportError("压缩包内没有找到 manifest.json")
    if len(candidates) > 1:
        raise WorkflowImportError(
            "压缩包内存在多个 manifest.json，请只打包一个 Workflow: "
            + ", ".join(str(p.relative_to(temp_dir)) for p in candidates)
        )

    manifest_path = candidates[0]
    base_dir = manifest_path.parent
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest = WorkflowManifest(**raw)
    except Exception as exc:
        raise WorkflowImportError(f"manifest.json 解析失败: {exc}") from exc

    entry = (base_dir / manifest.entry).resolve()
    if not is_within(entry, base_dir):
        raise WorkflowImportError(f"entry 指向 Workflow 目录之外: {manifest.entry}")
    if not entry.is_file():
        raise WorkflowImportError(f"入口文件不存在: {manifest.entry}")
    return base_dir, manifest


def _validate_entry(target: Path, manifest: WorkflowManifest) -> None:
    entry = (target / manifest.entry).resolve()
    if not is_within(entry, target) or not entry.is_file():
        raise WorkflowImportError("导入后入口文件校验失败")
