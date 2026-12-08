"""凭据库：config/credentials.json，代号 -> 任意键值字段。

定位：存「不想让 AI 接触、不想进任务记录」的账号绑定信息（密码、API key、cookie……）。
值只进不出——对外只暴露条目元信息（代号/字段名），任何接口都不回显值，
读取只发生在本机 workflow 执行时（见 workflows/_lib/credentials.py）。
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from ..utils.errors import CredentialError
from ..utils.paths import ensure_dir

_ALIAS_RE = re.compile(r"^[\w\-]{1,64}$", re.UNICODE)
MASK = "•••"


def mask_value(value: Any) -> str:
    """预览用：有值一律掩码，空值标空。"""
    return MASK if value not in (None, "") else ""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class CredentialStore:
    """凭据存取（写值不回显）。文件结构：{alias: {"updated_at": ..., "fields": {...}}}"""

    #: 导入预览暂存上限：同时最多保留 3 份，10 分钟未确认自动失效（内存里是明文，不能无限驻留）
    MAX_STAGED = 3
    STAGE_TTL_SECONDS = 600

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._staged: dict[str, list[dict]] = {}  # 导入预览暂存：import_id -> rows
        self._staged_at: dict[str, float] = {}  # import_id -> monotonic 时间戳

    # ---------------------------- 文件读写 ----------------------------
    def _read(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CredentialError(f"凭据文件损坏: {exc}") from exc
        if not isinstance(data, dict):
            raise CredentialError("凭据文件格式错误：顶层必须是对象")
        return data

    def _write(self, data: dict[str, Any]) -> None:
        ensure_dir(self.path.parent)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    @staticmethod
    def _check_alias(alias: str) -> str:
        alias = (alias or "").strip()
        if not _ALIAS_RE.match(alias):
            raise CredentialError("代号只能包含字母/数字/下划线/连字符，1-64 位")
        return alias

    @staticmethod
    def _meta(alias: str, entry: dict) -> dict:
        return {
            "alias": alias,
            "fields": sorted((entry.get("fields") or {}).keys()),
            "updated_at": entry.get("updated_at"),
        }

    # ---------------------------- 元信息（不含值） ----------------------------
    def list_meta(self) -> list[dict]:
        with self._lock:
            data = self._read()
        return [self._meta(alias, entry) for alias, entry in sorted(data.items())]

    # ---------------------------- 值（仅本机 workflow 读） ----------------------------
    def load(self, alias: str) -> dict[str, Any]:
        with self._lock:
            entry = self._read().get(alias)
        if entry is None:
            raise CredentialError(f"凭据不存在: {alias}")
        return dict(entry.get("fields") or {})

    def upsert(
        self,
        alias: str,
        fields: dict[str, Any] | None = None,
        *,
        remove_fields: list[str] | None = None,
    ) -> dict:
        """合并写入：fields 覆盖同名字段，remove_fields 删除字段。返回条目元信息。"""
        alias = self._check_alias(alias)
        fields = dict(fields or {})
        remove = [str(name) for name in (remove_fields or [])]
        for name in [*fields, *remove]:
            if not str(name).strip():
                raise CredentialError("字段名不能为空")
        with self._lock:
            data = self._read()
            entry = data.setdefault(alias, {"fields": {}})
            store = entry.setdefault("fields", {})
            for name, value in fields.items():
                store[str(name)] = value
            for name in remove:
                store.pop(name, None)
            entry["updated_at"] = _now()
            self._write(data)
            return self._meta(alias, entry)

    def delete(self, alias: str) -> bool:
        with self._lock:
            data = self._read()
            if alias not in data:
                return False
            data.pop(alias)
            self._write(data)
            return True

    # ---------------------------- 批量导入 ----------------------------
    def parse_rows(self, filename: str, data: bytes) -> list[dict]:
        """Excel/CSV -> [{"alias", "fields"}]。首列代号，表头即字段名，一行一条凭据。"""
        rows = self._read_table(filename, data)
        if not rows:
            raise CredentialError("文件是空的")
        header = [str(cell).strip() if cell is not None else "" for cell in rows[0]]
        # 第一列必须是代号列：防止把「username,password」这种没有代号的表整列错位导入
        if len(header) < 2 or header[0].lower() not in ("代号", "alias"):
            raise CredentialError("表头第一列必须是「代号」（alias），其后各列是字段名")
        field_names = header[1:]
        if any(not name for name in field_names):
            raise CredentialError("表头字段名不能为空")

        seen: set[str] = set()
        result: list[dict] = []
        for row in rows[1:]:
            cells = (list(row) + [None] * (len(field_names) + 1 - len(row)))[: len(field_names) + 1]
            raw = cells[0]
            alias = str(raw).strip() if raw is not None else ""
            if not alias:
                continue
            alias = self._check_alias(alias)
            if alias in seen:
                raise CredentialError(f"文件里代号重复: {alias}")
            seen.add(alias)
            fields: dict[str, str] = {}
            for name, cell in zip(field_names, cells[1:], strict=True):
                if cell is None or str(cell).strip() == "":
                    continue
                fields[name] = str(cell)
            result.append({"alias": alias, "fields": fields})
        if not result:
            raise CredentialError("没有可导入的数据行")
        return result

    @staticmethod
    def _read_table(filename: str, data: bytes) -> list[list]:
        name = (filename or "").lower()
        if name.endswith(".csv"):
            text = data.decode("utf-8-sig", errors="replace")
            return [row for row in csv.reader(io.StringIO(text))]
        try:
            import openpyxl
        except ImportError as exc:  # pragma: no cover
            raise CredentialError("服务器缺少 openpyxl，无法解析 Excel") from exc
        try:
            workbook = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as exc:
            raise CredentialError(f"Excel 解析失败: {exc}") from exc
        try:
            sheet = workbook.active
            return [list(row) for row in sheet.iter_rows(values_only=True)]
        finally:
            workbook.close()

    def stage(self, rows: list[dict]) -> dict:
        """暂存解析结果并生成掩码预览。值不进预览。"""
        import_id = uuid.uuid4().hex[:12]
        with self._lock:
            self._purge_staged()
            while len(self._staged) >= self.MAX_STAGED:
                oldest = min(self._staged_at, key=self._staged_at.get)
                self._staged.pop(oldest, None)
                self._staged_at.pop(oldest, None)
            self._staged[import_id] = rows
            self._staged_at[import_id] = time.monotonic()
            existing = set(self._read().keys())
            preview = [
                {
                    "alias": row["alias"],
                    "fields": sorted(row["fields"].keys()),
                    "masked": {name: mask_value(value) for name, value in row["fields"].items()},
                    "will_overwrite": row["alias"] in existing,
                }
                for row in rows
            ]
        return {"import_id": import_id, "rows": preview, "total": len(rows)}

    def _purge_staged(self) -> None:
        """清掉过期暂存（调用方需持锁）。"""
        now = time.monotonic()
        expired = [
            import_id
            for import_id, created in self._staged_at.items()
            if now - created > self.STAGE_TTL_SECONDS
        ]
        for import_id in expired:
            self._staged.pop(import_id, None)
            self._staged_at.pop(import_id, None)

    def apply_staged(self, import_id: str, *, overwrite: bool) -> dict:
        """落库导入。同名代号：overwrite=True 整条覆盖，否则跳过。"""
        with self._lock:
            self._purge_staged()
            rows = self._staged.pop(import_id, None)
            self._staged_at.pop(import_id, None)
            if rows is None:
                raise CredentialError("导入已过期，请重新上传")
            data = self._read()
            imported: list[str] = []
            skipped: list[str] = []
            for row in rows:
                alias = row["alias"]
                if alias in data and not overwrite:
                    skipped.append(alias)
                    continue
                entry = data.setdefault(alias, {"fields": {}})
                entry["fields"] = dict(row["fields"])
                entry["updated_at"] = _now()
                imported.append(alias)
            self._write(data)
        return {"imported": imported, "skipped": skipped}

    @staticmethod
    def build_template() -> bytes:
        """导入模板：首列代号，表头即字段名。"""
        import openpyxl

        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.title = "credentials"
        sheet.append(["代号", "username", "password", "api_key"])
        sheet.append(["shop_example", "账号", "密码", "不需要的列请整列删除"])
        buffer = io.BytesIO()
        workbook.save(buffer)
        return buffer.getvalue()
