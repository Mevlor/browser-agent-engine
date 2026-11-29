"""Workflow 文件编辑：指纹、快照、原子写入与恢复。

约定：
- 写入前先把整个目录复制到 `<workflows>/.history/<id>/<时间戳>/`，回滚就是复制回来；
- 写入用「临时文件 + os.replace」，避免 Registry 的每秒扫描读到半截文件；
- `.history` 与 `.staging` 都以点开头，Registry 扫描时会跳过，不会被当成 Workflow。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from ..utils.paths import ensure_dir
from ..utils.errors import WorkflowWriteError

HISTORY_DIR = ".history"
STAGING_DIR = ".staging"
#: 每个 Workflow 保留的快照份数
DEFAULT_HISTORY_KEEP = 20
#: 这些目录不参与指纹与快照
_SKIP_PARTS = {"__pycache__", ".pytest_cache", ".mypy_cache"}


def _skip(relative: Path) -> bool:
    return any(part.startswith(".") or part in _SKIP_PARTS for part in relative.parts)


def workflow_key(workflow_id: str) -> str:
    """id 里的 `/` 会变成目录嵌套，这里压平，避免 history 路径过深。"""
    return workflow_id.replace("/", "__")


def workflow_digest(root: Path) -> str:
    """manifest、README 与全部 .py 的内容指纹。

    每段都带长度前缀，避免「文件名 + 内容」拼接出相同输入序列；
    返回完整 SHA256，不做截断。
    """
    root = Path(root).resolve()
    digest = hashlib.sha256()
    candidates = [root / "manifest.json", root / "README.md", *sorted(root.rglob("*.py"))]
    seen: set[str] = set()
    for path in candidates:
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if _skip(relative):
            continue
        name = relative.as_posix()
        if name in seen:
            continue
        seen.add(name)
        encoded = name.encode("utf-8")
        content = path.read_bytes()
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)
        digest.update(len(content).to_bytes(8, "big"))
        digest.update(content)
    return digest.hexdigest()


def write_atomic(path: Path, content: str) -> None:
    """先写同目录临时文件再替换，保证读者只会看到完整内容。"""
    ensure_dir(path.parent)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    temporary.write_text(content, encoding="utf-8")
    os.replace(temporary, path)


def snapshot(
    history_root: Path,
    workflow_id: str,
    root: Path,
    *,
    note: str,
    source: str,
    prune: bool = True,
) -> str:
    """把当前目录复制到 history，返回快照名。

    `prune=False` 用于回滚前的备份：此时源快照还在使用，不能按数量裁剪。
    """
    root = Path(root).resolve()
    stamp = _stamp()
    target = ensure_dir(Path(history_root) / workflow_key(workflow_id) / stamp)
    files: list[str] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if _skip(relative):
            continue
        destination = target / relative
        ensure_dir(destination.parent)
        shutil.copy2(path, destination)
        files.append(relative.as_posix())

    meta = {
        "snapshot": stamp,
        "workflow_id": workflow_id,
        "created_at": _now(),
        "source": source,
        "note": note,
        "digest": workflow_digest(root),
        "files": files,
    }
    write_atomic(target / "meta.json", json.dumps(meta, ensure_ascii=False, indent=2))
    if prune:
        prune_history(history_root, workflow_id)
    return stamp


def prune_history(
    history_root: Path, workflow_id: str, keep: int | None = None
) -> int:
    """只保留最近 keep 份快照，返回删除数量。"""
    limit = DEFAULT_HISTORY_KEEP if keep is None else keep
    base = Path(history_root) / workflow_key(workflow_id)
    if not base.is_dir():
        return 0
    entries = sorted(
        (entry for entry in base.iterdir() if entry.is_dir() and (entry / "meta.json").is_file()),
        reverse=True,
    )
    removed = 0
    for entry in entries[max(1, int(limit)) :]:
        shutil.rmtree(entry, ignore_errors=True)
        removed += 1
    return removed


def list_history(history_root: Path, workflow_id: str) -> list[dict[str, Any]]:
    base = Path(history_root) / workflow_key(workflow_id)
    if not base.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for entry in sorted(base.iterdir(), reverse=True):
        meta_path = entry / "meta.json"
        if not entry.is_dir() or not meta_path.is_file():
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            meta = {}
        meta["snapshot"] = entry.name
        items.append(meta)
    return items


def snapshot_dir(history_root: Path, workflow_id: str, name: str) -> Path:
    """解析快照目录，拒绝路径穿越。"""
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        raise WorkflowWriteError(f"快照名非法: {name}")
    base = (Path(history_root) / workflow_key(workflow_id)).resolve()
    target = (base / name).resolve()
    if base not in target.parents or not target.is_dir():
        raise WorkflowWriteError(f"快照不存在: {name}")
    return target


def restore(snapshot_path: Path, root: Path) -> list[str]:
    """用快照覆盖 Workflow 目录：补齐缺失文件、删除快照里没有的文件。"""
    snapshot_path = Path(snapshot_path).resolve()
    root = Path(root).resolve()
    restored: list[str] = []
    keep: set[str] = set()

    for source in sorted(snapshot_path.rglob("*")):
        if not source.is_file() or source.name == "meta.json":
            continue
        relative = source.relative_to(snapshot_path)
        keep.add(relative.as_posix())
        destination = root / relative
        ensure_dir(destination.parent)
        shutil.copy2(source, destination)
        restored.append(relative.as_posix())

    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if _skip(relative):
            continue
        if relative.as_posix() not in keep:
            path.unlink()
    return restored


def count_diff(old: str | None, new: str | None) -> dict[str, int]:
    """统计增删行数，不返回全文。"""
    if old is None or new is None or old == new:
        return {"added": 0, "removed": 0}
    import difflib

    added = removed = 0
    for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm=""):
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    return {"added": added, "removed": removed}


def _stamp() -> str:
    # 毫秒时间戳 + 短 UUID：同一毫秒内连续创建快照也不会撞目录
    return f"{datetime.now().strftime('%Y%m%d-%H%M%S-%f')[:-3]}-{uuid.uuid4().hex[:4]}"


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")
