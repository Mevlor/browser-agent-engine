"""guide 的 tab 白名单必须与安装的 DrissionPage 保持一致。

文档里写死的命令清单是给 AI 的「唯一可用 API」，一旦库升级导致命令漂移，
这里会失败提醒同步文档——避免 AI 照着过期清单写出 AttributeError。
"""

from __future__ import annotations

import re
from pathlib import Path

import DrissionPage
from DrissionPage import Chromium
from DrissionPage._elements.chromium_element import ChromiumElement
from DrissionPage._pages.chromium_tab import ChromiumTab

GUIDE = Path(__file__).resolve().parents[2] / "docs" / "workflow-guide.md"


def _between(text: str, start: str, end: str) -> str:
    begin = text.index(start)
    finish = text.index(end) if end in text else len(text)
    return text[begin:finish]


def _names(chunk: str) -> set[str]:
    """取表格首列的命令名，以及行内 `tab.xxx` / `elem.xxx` 形式的引用。"""
    names: set[str] = set()
    for line in chunk.splitlines():
        match = re.match(r"\|\s*`([a-z_][a-z0-9_]*)\s*[\(（]", line)
        if match:
            names.add(match.group(1))
        for name in re.findall(r"`(?:tab|elem)(?:\.browser)?\.([a-z_][a-z0-9_]*)", line):
            names.add(name)
    return names


def test_guide_tab_whitelist_matches_installed_drissionpage() -> None:
    text = GUIDE.read_text(encoding="utf-8")
    section = _between(text, "## 6. Tab 用法", "## 7. 时间与取消")

    assert DrissionPage.__version__ in section, (
        f"guide 的版本号与安装的 DrissionPage {DrissionPage.__version__} 不一致，请更新 §6"
    )

    tab_missing = sorted(n for n in _names(_between(section, "### 6.1", "### 6.2")) if not hasattr(ChromiumTab, n))
    assert not tab_missing, f"§6.1 列出但 ChromiumTab 上不存在: {tab_missing}"

    elem_missing = sorted(
        n for n in _names(_between(section, "### 6.3", "### 6.4")) if not hasattr(ChromiumElement, n)
    )
    assert not elem_missing, f"§6.3 列出但 ChromiumElement 上不存在: {elem_missing}"

    browser_missing = sorted(n for n in _names(_between(section, "### 6.4", "### 6.5")) if not hasattr(Chromium, n))
    assert not browser_missing, f"§6.4 列出但 Chromium 上不存在: {browser_missing}"


def test_guide_warns_against_hallucinated_api() -> None:
    """Selenium/Playwright 常见写法必须在「不存在」清单里点名。"""
    text = GUIDE.read_text(encoding="utf-8")
    section = _between(text, "### 6.6", "### 6.7")
    for banned in ("locator", "find_element", "query_selector", "wait_for_selector", "send_keys", "text_content"):
        assert banned in section, f"§6.6 未点名 {banned}"


def test_mcp_guide_tool_exposes_whitelist() -> None:
    """客户端不支持 MCP 资源时，get_workflow_guide 工具要能拿到同一份规范。"""
    from app.mcp.server import get_workflow_guide

    full = get_workflow_guide()
    assert "DrissionPage" in full and "### 6.1" in full and "### 6.6" in full

    section = get_workflow_guide("6")
    assert "### 6.1" in section and "### 6.7" in section
    assert "## 7." not in section  # 只返回本章

    missing = get_workflow_guide("99")
    assert "没有第 99 章" in missing and "Tab 用法" in missing
