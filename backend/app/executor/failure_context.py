"""失败现场采集与诊断。

失败时最有价值的不是截图，而是「哪一类错误」。登录态失效的页面上同样找不到
导出按钮，如果直接按「元素找不到」处理，AI 会去改一个本来正确的选择器。
所以诊断顺序固定为：登录态 → 元素 → 导航 → 浏览器 → 业务 → 未知。

DOM 只在「元素找不到」时保存：其余场景要么页面是登录页/错误页，要么根本抓不到。
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

if TYPE_CHECKING:  # 避免与 drission_executor 循环导入
    from .drission_executor import TaskContext

#: 诊断分类
AUTH_EXPIRED = "auth_expired"
SELECTOR_NOT_FOUND = "selector_not_found"
NAVIGATION_FAILED = "navigation_failed"
BROWSER_ERROR = "browser_error"
BUSINESS_ERROR = "business_error"
UNKNOWN = "unknown"

#: 单个 DOM 文件上限，超出截断（完整页面通常几百 KB，超过这个值说明异常）
DOM_LIMIT = 2 * 1024 * 1024

_LOGIN_URL_HINTS = ("login", "passport", "signin", "sign-in", "sso", "auth")
#: 注意不要放裸「登录」：任何未登录页面右上角都有登录按钮，会把普通业务页误判成登录页
_LOGIN_TEXT_HINTS = ("请登录", "请先登录", "登录已过期", "登录失效", "重新登录", "扫码登录", "账号登录")
_SELECTOR_HINTS = (
    "nosuchelement",
    "elementnotfound",
    "element not found",
    "未找到",
    "找不到",
    "not found",
    "selector",
    "选择器",
    "元素",
)
_NAVIGATION_HINTS = (
    "页面打开失败",
    "域名无法解析",
    "连接被拒绝",
    "证书",
    "net::",
    "err_",
    "navigation",
    "timeout waiting for page",
)
_BROWSER_HINTS = (
    "cdp",
    "websocket",
    "target closed",
    "browser",
    "连接已断开",
    "devtools",
    "session id",
)

_ADVICE = {
    AUTH_EXPIRED: "登录态已失效，不要改代码；先让用户在该 Profile 中重新登录。",
    SELECTOR_NOT_FOUND: "先用 inspect_page 重新抓取页面结构，确认元素改名或换位置后再修改选择器。",
    NAVIGATION_FAILED: "先核对 URL、网络与目标站点可用性，不要改选择器。",
    BROWSER_ERROR: "浏览器或调试连接异常，先重启该 Profile 再重试。",
    BUSINESS_ERROR: "Workflow 主动抛出的业务异常，先核对参数与业务规则，不要改选择器。",
    UNKNOWN: "原因无法判断，先人工确认，不要自动修改代码。",
}

_SENSITIVE_KEYS = ("password", "passwd", "pwd", "token", "secret", "cookie", "authorization")
_SENSITIVE_QUERY = (
    "token",
    "access_token",
    "refresh_token",
    "id_token",
    "csrf_token",
    "auth_token",
    "auth",
    "sig",
    "signature",
    "key",
    "api_key",
    "apikey",
    "x-api-key",
    "password",
    "passwd",
    "pwd",
    "secret",
    "client_secret",
    "app_secret",
    "session",
    "sessionid",
    "session_id",
    "cookie",
)
#: `Cookie: a=1; token=2` 整行都是凭证，按行吃掉，避免只脱敏第一项
_COOKIE_LINE = re.compile(r"(?i)\b(set-cookie|cookie)\s*:\s*[^\r\n]+")
#: `token=xxx`、`X-Auth-Token: xxx`、`Password: xxx` 这类赋值形态
#: 值长度不设下限：短凭证同样不该出现在失败现场里
_ASSIGNMENT = re.compile(
    r"(?i)\b("
    r"x-auth-token|access_token|refresh_token|id_token|csrf_token|"
    r"set-cookie|authorization|client_secret|app_secret|x-api-key|api_key|apikey|"
    r"cookie|secret|token|sig|signature|password|passwd|pwd"
    r")\b\s*[=:]\s*((?:bearer\s+)?[^\s,;&'\"\]}]+)"
)
_BEARER = re.compile(r"(?i)\bbearer\s+[a-z0-9._\-]{8,}")


def _mask(value: Any) -> Any:
    """参数里常见的口令字段打码，避免失败现场被随手转发出去。"""
    if isinstance(value, dict):
        return {
            key: "***" if any(word in str(key).lower() for word in _SENSITIVE_KEYS) else _mask(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_mask(item) for item in value]
    return value


def mask_url(url: str | None) -> str | None:
    """脱敏 URL 查询参数：签名、令牌、口令一律替换为 ***。"""
    if not url:
        return url
    try:
        parts = urlsplit(url)
        if not parts.query:
            return url
        pairs = [
            (key, "***" if key.lower() in _SENSITIVE_QUERY else value)
            for key, value in parse_qsl(parts.query, keep_blank_values=True)
        ]
        return urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(pairs, doseq=True), parts.fragment)
        )
    except Exception:
        return url


def mask_text(text: str | None) -> str:
    """脱敏异常信息与堆栈里的令牌形态；堆栈本身保留，AI 排查还要用。"""
    if not text:
        return text
    masked = _COOKIE_LINE.sub(lambda match: f"{match.group(1)}=***", text)
    masked = _ASSIGNMENT.sub(lambda match: f"{match.group(1)}=***", masked)
    return _BEARER.sub("Bearer ***", masked)


_PAGE_HINT_JS = """(() => {
  const password = document.querySelector('input[type="password"]');
  const visible = password && password.getBoundingClientRect().width > 0;
  return JSON.stringify({
    text: document.body ? String(document.body.innerText).slice(0, 1200) : '',
    has_password: Boolean(visible),
  });
})()"""


def _page_hint(tab: Any) -> tuple[str | None, str, str, bool]:
    """尽量在不阻塞的前提下拿到当前 URL、标题、可见文本与密码框线索。"""
    url: str | None = None
    title = ""
    text = ""
    has_password = False
    try:
        url = tab.url
    except Exception:
        pass
    try:
        title = str(tab.title or "")
    except Exception:
        pass
    try:
        raw = tab.run_js(_PAGE_HINT_JS, as_expr=True)
        if isinstance(raw, str):
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, dict):
                text = str(parsed.get("text") or "")
                has_password = bool(parsed.get("has_password"))
            else:
                text = raw
    except Exception:
        try:
            text = str(tab.html or "")[:4000]
        except Exception:
            pass
    return url, title, text, has_password


def _matches(haystack: str, needles: tuple[str, ...]) -> bool:
    return any(needle in haystack for needle in needles)


def diagnose(tab: Any, exc: Exception) -> dict[str, Any]:
    """判断失败原因，返回 code / confidence / hint。"""
    url, title, text, has_password = _page_hint(tab)
    message = f"{type(exc).__name__}: {exc}"
    lowered = message.lower()

    url_hit = bool(url) and _matches(str(url).lower(), _LOGIN_URL_HINTS)
    text_hit = _matches(f"{title} {text}", _LOGIN_TEXT_HINTS)
    # 只有「密码框 + 登录字样」同时出现才算登录页，避免普通页面右上角的登录按钮误判
    form_hit = has_password and "登录" in f"{title} {text}"
    if url_hit or text_hit or form_hit:
        confidence = "high" if url_hit else "medium"
        return {
            "code": AUTH_EXPIRED,
            "confidence": confidence,
            "hint": f"当前页面看起来是登录页（url={url}），不是在目标业务页。",
            "url": url,
            "title": title,
        }

    if _matches(lowered, _SELECTOR_HINTS):
        return {
            "code": SELECTOR_NOT_FOUND,
            "confidence": "high",
            "hint": f"页面结构里找不到目标元素，异常信息：{message[:200]}",
            "url": url,
            "title": title,
        }

    if _matches(lowered, _NAVIGATION_HINTS):
        return {
            "code": NAVIGATION_FAILED,
            "confidence": "medium",
            "hint": f"页面没有正常打开，异常信息：{message[:200]}",
            "url": url,
            "title": title,
        }

    if _matches(lowered, _BROWSER_HINTS):
        return {
            "code": BROWSER_ERROR,
            "confidence": "medium",
            "hint": f"浏览器连接异常，异常信息：{message[:200]}",
            "url": url,
            "title": title,
        }

    if not message.strip() or message.strip() == f"{type(exc).__name__}:":
        return {
            "code": UNKNOWN,
            "confidence": "low",
            "hint": "异常没有任何可读信息。",
            "url": url,
            "title": title,
        }

    return {
        "code": BUSINESS_ERROR,
        "confidence": "medium",
        "hint": f"Workflow 主动抛出的异常：{message[:200]}",
        "url": url,
        "title": title,
    }


def _capture_dom(tab: Any) -> tuple[str | None, bool, int]:
    """读取渲染后的 DOM；超过上限时按字节截断。"""
    try:
        html = tab.html
    except Exception:
        return None, False, 0
    if not isinstance(html, str) or not html:
        return None, False, 0
    raw = html.encode("utf-8", errors="ignore")
    if len(raw) <= DOM_LIMIT:
        return html, False, len(raw)
    return raw[:DOM_LIMIT].decode("utf-8", errors="ignore"), True, len(raw)


def capture_failure(
    context: "TaskContext",
    tab: Any,
    exc: Exception,
    *,
    screenshot: str | None = None,
    traceback_text: str | None = None,
) -> dict[str, Any]:
    """落盘失败现场，返回给 WorkflowExecutionError 的摘要。

    产出与截图同名的 `.json`（必需）和 `.html`（仅元素类错误）。
    """
    diagnosis = diagnose(tab, exc)
    directory = Path(context.screenshot_dir)
    directory.mkdir(parents=True, exist_ok=True)

    if screenshot:
        base = Path(screenshot).stem
    else:
        base = f"failure_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')[:-3]}"

    dom_file: str | None = None
    dom_truncated = False
    dom_bytes = 0
    if diagnosis["code"] == SELECTOR_NOT_FOUND:
        html, dom_truncated, dom_bytes = _capture_dom(tab)
        if html:
            dom_file = f"{base}.html"
            (directory / dom_file).write_text(html, encoding="utf-8")

    payload = {
        "task_id": context.task_id,
        "profile_id": context.profile_id,
        "workflow": context.workflow_id,
        "captured_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "url": mask_url(diagnosis.get("url")),
        "title": mask_text(diagnosis.get("title")),
        "error": {
            "type": type(exc).__name__,
            "message": mask_text(str(exc)),
            # 堆栈保留（含本机路径），只脱敏其中的令牌形态
            "traceback": mask_text(traceback_text or ""),
        },
        "params": _mask(context.params),
        "diagnosis": {
            "code": diagnosis["code"],
            "confidence": diagnosis["confidence"],
            "hint": mask_text(diagnosis["hint"]),
            "advice": _ADVICE.get(diagnosis["code"], _ADVICE[UNKNOWN]),
        },
        "screenshot": Path(screenshot).name if screenshot else None,
        "dom_file": dom_file,
        "dom_bytes": dom_bytes,
        "dom_truncated": dom_truncated,
    }
    context_file = f"{base}.json"
    (directory / context_file).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return {
        "diagnosis": payload["diagnosis"],
        "context_file": context_file,
        "dom_file": dom_file,
        "url": payload["url"],
    }
