"""失败现场：诊断分类与落盘行为。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.executor.drission_executor import TaskContext
from app.executor.failure_context import (
    AUTH_EXPIRED,
    BROWSER_ERROR,
    BUSINESS_ERROR,
    NAVIGATION_FAILED,
    SELECTOR_NOT_FOUND,
    UNKNOWN,
    capture_failure,
    diagnose,
)
from fakes import FakeTab


def make_tab(url: str = "https://shop.example.com/orders", text: str = "") -> FakeTab:
    tab = FakeTab(None)
    tab.url = url
    tab.title = "订单列表"
    tab.js_result = text
    return tab


def make_context(tmp_path: Path, params: dict | None = None) -> TaskContext:
    return TaskContext(
        task_id="task_demo",
        profile_id="account_a",
        params=params or {"keyword": "订单"},
        download_dir=tmp_path / "downloads",
        screenshot_dir=tmp_path / "screenshots",
        workflow_id="ecommerce/export_orders",
    )


# ---------------------------- 诊断分类 ----------------------------
def test_login_page_wins_over_selector_error() -> None:
    """登录页上同样找不到导出按钮，必须先判登录，否则会误改选择器。"""
    tab = make_tab(url="https://shop.example.com/login?redirect=/orders")
    result = diagnose(tab, RuntimeError("未找到元素 //button[normalize-space()='导出']"))

    assert result["code"] == AUTH_EXPIRED
    assert result["confidence"] == "high"


def test_login_text_detected_without_login_url() -> None:
    tab = make_tab(text="登录已过期，请重新登录")
    result = diagnose(tab, RuntimeError("未找到导出按钮"))

    assert result["code"] == AUTH_EXPIRED
    assert result["confidence"] == "medium"


def test_plain_page_with_login_button_is_not_auth_expired() -> None:
    """普通业务页右上角也有「登录」按钮，不能据此判成登录失效。"""
    tab = make_tab(text="新闻 地图 贴吧 登录 百度一下")
    result = diagnose(tab, RuntimeError("未找到元素 //button[normalize-space()='导出']"))

    assert result["code"] == SELECTOR_NOT_FOUND


def test_password_box_with_login_text_is_auth_expired() -> None:
    tab = make_tab(text="扫码登录 账号登录")
    tab.js_result = json.dumps({"text": "扫码登录 账号登录", "has_password": True})

    result = diagnose(tab, RuntimeError("未找到元素 //button"))

    assert result["code"] == AUTH_EXPIRED
    assert result["confidence"] == "medium"


@pytest.mark.parametrize(
    "message",
    [
        "NoSuchElementException: 找不到元素",
        "未找到元素 //div[@id='table']",
        "element not found: .export",
        "等待选择器超时",
    ],
)
def test_selector_errors(message: str) -> None:
    result = diagnose(make_tab(), RuntimeError(message))
    assert result["code"] == SELECTOR_NOT_FOUND


@pytest.mark.parametrize(
    "message",
    ["页面打开失败（域名无法解析）", "net::ERR_CONNECTION_REFUSED", "证书错误"],
)
def test_navigation_errors(message: str) -> None:
    result = diagnose(make_tab(), RuntimeError(message))
    assert result["code"] == NAVIGATION_FAILED


def test_browser_error() -> None:
    result = diagnose(make_tab(), RuntimeError("websocket 连接已断开（target closed）"))
    assert result["code"] == BROWSER_ERROR


def test_business_error() -> None:
    result = diagnose(make_tab(), ValueError("订单数量为 0，无法导出"))
    assert result["code"] == BUSINESS_ERROR


def test_unknown_when_message_empty() -> None:
    result = diagnose(make_tab(), RuntimeError(""))
    assert result["code"] == UNKNOWN


# ---------------------------- 落盘 ----------------------------
def test_capture_writes_context_and_dom_for_selector_error(tmp_path: Path) -> None:
    tab = make_tab()
    tab.html = "<html><body><button>导出明细</button></body></html>"
    context = make_context(tmp_path, params={"keyword": "订单", "password": "secret"})

    snapshot = capture_failure(context, tab, RuntimeError("未找到元素 //button[normalize-space()='导出']"))

    assert snapshot["diagnosis"]["code"] == SELECTOR_NOT_FOUND
    assert snapshot["dom_file"].endswith(".html")
    directory = tmp_path / "screenshots"
    payload = json.loads((directory / snapshot["context_file"]).read_text(encoding="utf-8"))
    assert payload["diagnosis"]["code"] == SELECTOR_NOT_FOUND
    assert "inspect_page" in payload["diagnosis"]["advice"]
    assert payload["params"]["password"] == "***"
    assert payload["params"]["keyword"] == "订单"
    assert (directory / payload["dom_file"]).read_text(encoding="utf-8").startswith("<html>")


def test_capture_skips_dom_for_business_error(tmp_path: Path) -> None:
    tab = make_tab()
    context = make_context(tmp_path)

    snapshot = capture_failure(context, tab, ValueError("订单数量为 0"))

    assert snapshot["diagnosis"]["code"] == BUSINESS_ERROR
    assert snapshot["dom_file"] is None
    payload = json.loads(
        (tmp_path / "screenshots" / snapshot["context_file"]).read_text(encoding="utf-8")
    )
    assert payload["dom_file"] is None
    assert "不要改选择器" in payload["diagnosis"]["advice"]


def test_mask_text_handles_multiple_cookie_items_and_short_values() -> None:
    """同一行多个 Cookie 项、以及很短的凭证值都不能漏。"""
    from app.executor.failure_context import mask_text

    text = (
        "Cookie: session=abc; token=b; theme=dark\n"
        "Set-Cookie: sid=xyz; Path=/; HttpOnly\n"
        "pwd=123\n"
        "passwd=abc\n"
        "Password: 12\n"
    )
    masked = mask_text(text)

    for leaked in ("session=abc", "token=b", "theme=dark", "sid=xyz", "pwd=123", "passwd=abc", "12"):
        assert leaked not in masked
    assert "cookie=***" in masked.lower()
    assert "pwd=***" in masked


def test_mask_url_covers_oauth_fields_without_touching_business_params() -> None:
    from app.executor.failure_context import mask_url

    url = (
        "https://shop.example.com/callback"
        "?refresh_token=rt123456&client_secret=cs123456&code=ORDER-1&page=2&X-Api-Key=k123456"
    )
    masked = mask_url(url)

    assert "rt123456" not in masked
    assert "cs123456" not in masked
    assert "k123456" not in masked
    # 业务参数不能误伤
    assert "code=ORDER-1" in masked
    assert "page=2" in masked


def test_mask_text_keeps_plain_business_text() -> None:
    from app.executor.failure_context import mask_text

    assert mask_text("订单数量为 0，无法导出") == "订单数量为 0，无法导出"


def test_capture_masks_nested_secrets(tmp_path: Path) -> None:
    context = make_context(tmp_path, params={"auth": {"token": "abc", "user": "u1"}})
    snapshot = capture_failure(context, make_tab(), ValueError("失败"))

    payload = json.loads(
        (tmp_path / "screenshots" / snapshot["context_file"]).read_text(encoding="utf-8")
    )
    assert payload["params"]["auth"]["token"] == "***"
    assert payload["params"]["auth"]["user"] == "u1"


def test_capture_masks_url_query_and_traceback_tokens(tmp_path: Path) -> None:
    tab = make_tab(url="https://shop.example.com/orders?token=abc123456&page=2&sig=deadbeef99")
    context = make_context(tmp_path)
    traceback_text = (
        "requests.HTTPError: 401 Unauthorized\n"
        "X-Auth-Token: supersecret123\n"
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload\n"
        "Cookie: sessionid=abcdef123456\n"
        "X-Api-Key: key-abcdef123456\n"
    )

    snapshot = capture_failure(
        context, tab, RuntimeError("请求被拒绝"), traceback_text=traceback_text
    )
    payload = json.loads(
        (tmp_path / "screenshots" / snapshot["context_file"]).read_text(encoding="utf-8")
    )

    assert "abc123456" not in payload["url"]
    assert "deadbeef99" not in payload["url"]
    assert "page=2" in payload["url"]

    trace = payload["error"]["traceback"]
    assert "supersecret123" not in trace
    assert "eyJhbGciOiJIUzI1NiJ9" not in trace
    assert "abcdef123456" not in trace
    assert "X-Auth-Token=***" in trace
    # 堆栈本身保留，只是令牌被替换
    assert "requests.HTTPError" in trace
