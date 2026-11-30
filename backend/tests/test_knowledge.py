"""经验库：条目解析、检索、追加与自动匹配。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.managers import knowledge
from app.utils.errors import KnowledgeError


def test_parse_scope_rejects_paths() -> None:
    assert knowledge.parse_scope("platform-gwjy") == "platform-gwjy"
    assert knowledge.parse_scope("platform-gwjy.md") == "platform-gwjy"
    for bad in ("../escape", "a/b", "a\\b", "", "..", ".hidden"):
        with pytest.raises(KnowledgeError):
            knowledge.parse_scope(bad)


def test_remember_creates_and_updates(tmp_path: Path) -> None:
    created = knowledge.remember(
        tmp_path, "my-habits", "汇报避免绝对化表述", title="措辞习惯", tags=["沟通"]
    )
    assert created["action"] == "created"
    entries = knowledge.read_scope(tmp_path, "my-habits")
    assert len(entries) == 1
    assert entries[0]["title"] == "措辞习惯"
    assert entries[0]["tags"] == ["沟通"]
    assert "汇报避免绝对化表述" in entries[0]["content"]

    updated = knowledge.remember(tmp_path, "my-habits", "改成客观口径", title="措辞习惯")
    assert updated["action"] == "updated"
    entries = knowledge.read_scope(tmp_path, "my-habits")
    assert len(entries) == 1
    assert "改成客观口径" in entries[0]["content"]


def test_search_by_keywords_and_scope(tmp_path: Path) -> None:
    knowledge.remember(tmp_path, "platform-a", "导出按钮在 iframe 里", title="iframe 导出", tags=["iframe"])
    knowledge.remember(tmp_path, "my-habits", "XPath 优先，不用绝对路径", title="选择器习惯", tags=["xpath"])

    hits = knowledge.search(tmp_path, "iframe")
    assert [item["title"] for item in hits] == ["iframe 导出"]

    scoped = knowledge.search(tmp_path, "选择器", scope="my-habits")
    assert [item["title"] for item in scoped] == ["选择器习惯"]


def test_search_long_chinese_query(tmp_path: Path) -> None:
    knowledge.remember(tmp_path, "pitfalls", "订单导出按钮被遮挡，需要滚动后再点", title="导出按钮遮挡")
    hits = knowledge.search(tmp_path, "订单导出按钮被遮挡怎么办")
    assert hits and hits[0]["title"] == "导出按钮遮挡"


def test_hints_match_title_or_tags(tmp_path: Path) -> None:
    knowledge.remember(tmp_path, "platform-a", "iframe 内要先切 frame", title="导出按钮在 iframe 里", tags=["iframe"])

    hints = knowledge.hints_for(tmp_path, "未找到导出按钮 //button")
    assert hints and hints[0]["title"] == "导出按钮在 iframe 里"
    assert knowledge.hints_for(tmp_path, "页面打开失败") == []


def test_underscore_and_readme_not_searched(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("## 说明\n不要检索我", encoding="utf-8")
    (tmp_path / "_example.md").write_text("## 假数据\n不要检索我", encoding="utf-8")
    assert knowledge.list_entries(tmp_path) == []
    assert knowledge.search(tmp_path, "检索") == []


def test_remember_concurrent_writes_are_not_lost(tmp_path: Path) -> None:
    """多个 MCP 会话同时 remember 同一个 scope，不能互相覆盖。"""
    import threading

    def write(index: int) -> None:
        knowledge.remember(tmp_path, "concurrent", f"条目 {index} 的内容", title=f"条目{index}")

    threads = [threading.Thread(target=write, args=(i,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    entries = knowledge.list_entries(tmp_path)
    assert len(entries) == 8, "并发写入丢条目"
    assert {entry["title"] for entry in entries} == {f"条目{i}" for i in range(8)}
