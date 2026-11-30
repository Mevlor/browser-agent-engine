"""经验库：markdown 主题文件 + 条目解析。

约定：
- `knowledge/` 下每个 .md 是一个主题，scope 即文件名（不含扩展名）；
- 文件内每条经验用 `## 标题` 分段，可选一行 `tags: [a, b]`；
- 只存使用者自己的经验（习惯、平台知识、踩过的坑），项目技术约定写在 README；
- 内容由使用者在使用过程中沉淀，不预填；`_` 开头与 README.md 不参与检索。
"""

from __future__ import annotations

import os
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from ..utils.errors import KnowledgeError
from ..utils.paths import ensure_dir

#: 同一进程内多个 MCP 会话可能同时 remember，读改写必须串行
_WRITE_LOCK = threading.Lock()

_TAGS_RE = re.compile(r"^tags:\s*\[(.*)\]\s*$", re.IGNORECASE)
_SCOPE_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]*$", re.IGNORECASE)
_HEADING_RE = re.compile(r"^##[ \t]+(.*?)[ \t]*$", re.MULTILINE)


def parse_scope(scope: str) -> str:
    """scope 是文件名（不含扩展名），拒绝路径与非法字符。"""
    name = (scope or "").strip()
    if name.lower().endswith(".md"):
        name = name[:-3]
    if not _SCOPE_RE.match(name):
        raise KnowledgeError(f"scope 非法: {scope}（只允许字母/数字/下划线/中划线）")
    return name


def _parse_entries(text: str) -> list[dict[str, Any]]:
    """按 `## ` 分段解析条目。"""
    entries: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in text.splitlines():
        if line.startswith("## "):
            if current is not None:
                entries.append(current)
            current = {"title": line[3:].strip(), "tags": [], "content": ""}
        elif current is not None:
            tags_match = _TAGS_RE.match(line)
            if tags_match and not current["content"].strip():
                current["tags"] = [
                    item.strip() for item in tags_match.group(1).split(",") if item.strip()
                ]
            else:
                current["content"] += line + "\n"
    if current is not None:
        entries.append(current)
    for entry in entries:
        entry["content"] = entry["content"].strip()
    return [entry for entry in entries if entry["title"]]


def _render_entry(entry: dict[str, Any]) -> str:
    lines = [f"## {entry['title']}"]
    if entry.get("tags"):
        lines.append(f"tags: [{', '.join(entry['tags'])}]")
    body = (entry.get("content") or "").strip()
    if body:
        lines.append(body)
    return "\n".join(lines).strip()


def _iter_files(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(
        path
        for path in root.glob("*.md")
        if path.is_file() and not path.name.startswith("_") and path.name != "README.md"
    )


def list_entries(root: Path) -> list[dict[str, Any]]:
    """列出全部条目，带上来源文件名。"""
    items: list[dict[str, Any]] = []
    for path in _iter_files(root):
        for entry in _parse_entries(path.read_text(encoding="utf-8", errors="replace")):
            items.append({**entry, "scope": path.stem})
    return items


def _keywords(query: str) -> list[str]:
    return [item.lower() for item in query.split() if item.strip()]


def _gram_ratio(needle: str, haystack: str) -> float:
    """长中文查询的 2-gram 命中比例（0-1）。"""
    grams = [needle[index : index + 2] for index in range(len(needle) - 1)]
    if not grams:
        return 0.0
    hits = sum(1 for gram in grams if gram in haystack)
    return hits / len(grams)


def _matches(entry: dict[str, Any], query: str) -> bool:
    """短词任一命中；长中文查询用 2-gram 命中比例。"""
    haystack = f"{entry['title']} {' '.join(entry['tags'])} {entry['content']}".lower()
    words = _keywords(query)
    short = [word for word in words if len(word) <= 4]
    if any(word in haystack for word in short):
        return True
    long_text = " ".join(words) if words else (query or "").strip().lower()
    if len(long_text) < 4:
        return False
    return _gram_ratio(long_text, haystack) >= 0.5


def search(root: Path, query: str, scope: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
    """按关键词搜条目；可限定 scope。"""
    results: list[dict[str, Any]] = []
    for path in _iter_files(root):
        if scope and path.stem != parse_scope(scope):
            continue
        for entry in _parse_entries(path.read_text(encoding="utf-8", errors="replace")):
            if _matches(entry, query):
                results.append({**entry, "scope": path.stem})
    return results[: max(1, int(limit))]


def read_scope(root: Path, scope: str) -> list[dict[str, Any]]:
    """读取某个主题的全部条目。"""
    name = parse_scope(scope)
    path = Path(root) / f"{name}.md"
    if not path.is_file():
        raise KnowledgeError(f"经验库中没有这个主题: {name}")
    return [{**entry, "scope": name} for entry in _parse_entries(path.read_text(encoding="utf-8"))]


def _probe_score(probe: str, haystack: str) -> int:
    """条目标题/标签与上下文的匹配分：整串 > 空格词 > 2-gram。"""
    probe_text = (probe or "").strip().lower()
    if not probe_text:
        return 0
    if probe_text in haystack:
        return 10
    words = [word for word in probe_text.split() if word]
    if words and any(word in haystack for word in words):
        return 5
    grams = [probe_text[index : index + 2] for index in range(len(probe_text) - 1)]
    return sum(1 for gram in grams if gram in haystack)


def hints_for(root: Path, text: str, limit: int = 3) -> list[dict[str, Any]]:
    """根据上下文找相关经验：条目的标题或标签与文本有重叠就算命中。"""
    haystack = (text or "").lower()
    if not haystack.strip():
        return []
    hits: list[dict[str, Any]] = []
    for entry in list_entries(root):
        probes = [entry["title"], *entry["tags"]]
        scored = [(_probe_score(probe, haystack), probe) for probe in probes]
        best = max(scored, key=lambda item: item[0]) if scored else (0, "")
        if best[0] > 0:
            hits.append({**entry, "matched": best[1], "score": best[0]})
    hits.sort(key=lambda item: -item["score"])
    return [
        {
            "scope": item["scope"],
            "title": item["title"],
            "tags": item["tags"],
            "matched": item["matched"],
            "content": item["content"][:300],
        }
        for item in hits[: max(1, int(limit))]
    ]


def remember(
    root: Path,
    scope: str,
    content: str,
    *,
    title: str | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """追加或更新一条经验。同标题视为更新，避免同一条反复堆积。"""
    name = parse_scope(scope)
    body = (content or "").strip()
    if not body:
        raise KnowledgeError("content 不能为空")
    title_text = (title or body.splitlines()[0])[:60].strip()
    if not title_text:
        raise KnowledgeError("标题为空")

    ensure_dir(root)
    path = Path(root) / f"{name}.md"
    entry = {
        "title": title_text,
        "tags": [item.strip() for item in (tags or []) if item and item.strip()],
        "content": f"{datetime.now().strftime('%Y-%m-%d')} · 记录\n{body}",
    }
    block = _render_entry(entry)

    with _WRITE_LOCK:
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            pattern = re.compile(
                rf"^##[ \t]+{re.escape(title_text)}[ \t]*$.*?(?=^##[ \t]|\Z)",
                re.MULTILINE | re.DOTALL,
            )
            if pattern.search(text):
                text = pattern.sub(block + "\n\n", text, count=1)
                action = "updated"
            else:
                text = text.rstrip() + "\n\n" + block + "\n"
                action = "created"
        else:
            text = block + "\n"
            action = "created"

        # 临时文件 + 原子替换，避免写一半被读到
        tmp = path.with_suffix(".md.tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    return {"scope": name, "title": title_text, "action": action, "path": str(path)}
