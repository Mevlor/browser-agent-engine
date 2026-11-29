"""页面检查：返回体组装、定位符归一化与失败处理。"""

from __future__ import annotations

import pytest

from app.executor.inspection import inspect_page
from app.utils.errors import InspectError
from fakes import FakeBrowser


def test_inspect_normalizes_bare_xpath_and_returns_payload() -> None:
    browser = FakeBrowser()
    browser.js_result = {
        "url": "https://shop.example.com/orders",
        "title": "订单列表",
        "elements": [{"tag": "button", "text": "导出", "xpath": "//button[normalize-space()='导出']"}],
        "total_candidates": 1,
        "returned": 1,
        "truncated": False,
    }

    data = inspect_page(browser, "https://shop.example.com/orders", wait_for="//button")

    assert data["wait_for_found"] is True
    assert data["requested_url"] == "https://shop.example.com/orders"
    assert data["elements"][0]["xpath"].startswith("//button")
    tab = browser.last_tab
    assert tab is not None
    assert tab.wait_locators == ["xpath://button"]
    assert tab.closed is True


def test_inspect_keeps_explicit_locator_prefix() -> None:
    browser = FakeBrowser()
    browser.js_result = {"elements": []}

    inspect_page(browser, "https://example.com", wait_for="css:#content_left")

    assert browser.last_tab.wait_locators == ["css:#content_left"]


def test_inspect_marks_missing_wait_target() -> None:
    browser = FakeBrowser()
    browser.wait_for_ok = False
    browser.js_result = {"elements": []}

    data = inspect_page(browser, "https://example.com", wait_for="//div[@id='none']")

    assert data["wait_for_found"] is False


def test_inspect_rejects_non_http_url() -> None:
    browser = FakeBrowser()
    with pytest.raises(InspectError):
        inspect_page(browser, "file:///etc/passwd")


def test_inspect_raises_when_page_cannot_open() -> None:
    browser = FakeBrowser()
    with pytest.raises(InspectError) as exc:
        inspect_page(browser, "https://invalid.invalid/orders")

    assert "打开失败" in str(exc.value)
    assert browser.last_tab.closed is True


def test_inspect_rejects_non_object_result() -> None:
    browser = FakeBrowser()
    browser.js_result = "not-a-json-object"
    with pytest.raises(InspectError):
        inspect_page(browser, "https://example.com")
