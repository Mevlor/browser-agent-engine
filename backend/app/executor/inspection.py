"""页面结构检查：给 AI 准备「可交互元素 + 选择器建议」。

只由 `Engine.inspect_page` 调用，运行在 Profile 专属线程内。
返回体刻意做小：整页 outerHTML 既贵又容易让模型丢重点，
所以只保留可交互元素（最多 80 个）与截断后的可见文本。
"""

from __future__ import annotations

import json
from typing import Any

from ..utils.errors import InspectError

#: 需要阅读的元素类型：能点的、能填的、有角色语义的
_INSPECT_JS = r"""
(() => {
  const MAX = __MAX__;
  const MAX_TEXT = 1500;
  const selector = 'a[href],button,input,select,textarea,[role],[onclick],[contenteditable="true"]';
  const nodes = Array.from(document.querySelectorAll(selector));

  const isVisible = (el) => {
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return false;
    const style = getComputedStyle(el);
    return style.display !== 'none' && style.visibility !== 'hidden' && style.opacity !== '0';
  };

  const textOf = (el) => {
    const raw = el.innerText || el.value || el.getAttribute('placeholder') || '';
    return String(raw).replace(/\s+/g, ' ').trim().slice(0, 60);
  };

  const attr = (el, name) => String(el.getAttribute(name) || '').trim();

  // XPath 只走稳定特征：id > name > data-* > aria-label > 精确文字 > 父级 id 锚点
  const xpathOf = (el) => {
    const tag = el.tagName.toLowerCase();
    if (el.id) return '//*[@id=' + JSON.stringify(el.id) + ']';
    const name = attr(el, 'name');
    if (name) return '//' + tag + '[@name=' + JSON.stringify(name) + ']';
    for (const a of el.attributes) {
      if (a.name.startsWith('data-') && a.value && a.value.length < 40) {
        return '//' + tag + '[@' + a.name + '=' + JSON.stringify(a.value) + ']';
      }
    }
    const aria = attr(el, 'aria-label');
    if (aria) return '//' + tag + '[@aria-label=' + JSON.stringify(aria) + ']';
    const text = textOf(el);
    if (text && ['button', 'a'].includes(tag) && !text.includes('"')) {
      return '//' + tag + '[normalize-space()=' + JSON.stringify(text) + ']';
    }
    let parent = el.parentElement;
    let depth = 0;
    while (parent && depth < 4) {
      if (parent.id) {
        const same = Array.from(parent.querySelectorAll(tag));
        return '//*[@id=' + JSON.stringify(parent.id) + ']//' + tag + '[' + (same.indexOf(el) + 1) + ']';
      }
      parent = parent.parentElement;
      depth += 1;
    }
    const all = Array.from(document.querySelectorAll(tag));
    return '//' + tag + '[' + (all.indexOf(el) + 1) + ']';
  };

  // CSS 只保留稳定的 class，哈希 class（css-xxx / sc-xxx / 长随机串）直接跳过
  const unstable = (name) => {
    if (name.length > 24) return true;
    if (/^(css|sc|jsx)-[a-z0-9]+/i.test(name)) return true;
    if (/^[a-z0-9]{8,}$/i.test(name)) return true;
    return /_[a-z0-9]{6,}$/i.test(name);
  };

  const cssOf = (el) => {
    const tag = el.tagName.toLowerCase();
    if (el.id) return '#' + el.id;
    const name = attr(el, 'name');
    if (name) return tag + '[name="' + name + '"]';
    const classes = Array.from(el.classList).filter((c) => !unstable(c));
    if (classes.length) return tag + '.' + classes[0];
    return tag;
  };

  const items = nodes.map((el) => ({
    tag: el.tagName.toLowerCase(),
    text: textOf(el),
    id: el.id || '',
    name: attr(el, 'name'),
    type: attr(el, 'type'),
    role: attr(el, 'role'),
    aria_label: attr(el, 'aria-label'),
    placeholder: attr(el, 'placeholder'),
    href: attr(el, 'href').slice(0, 200),
    classes: Array.from(el.classList).slice(0, 3),
    visible: isVisible(el),
    disabled: Boolean(el.disabled) || el.getAttribute('aria-disabled') === 'true',
    xpath: xpathOf(el),
    css: cssOf(el),
  }));

  const order = { button: 0, input: 1, select: 2, textarea: 3, a: 4 };
  items.sort((a, b) => {
    if (a.visible !== b.visible) return a.visible ? -1 : 1;
    const oa = order[a.tag] === undefined ? 9 : order[a.tag];
    const ob = order[b.tag] === undefined ? 9 : order[b.tag];
    return oa - ob;
  });

  const bodyText = document.body ? String(document.body.innerText || '') : '';
  return JSON.stringify({
    url: location.href,
    title: document.title,
    ready_state: document.readyState,
    text: bodyText.replace(/\n{3,}/g, '\n\n').slice(0, MAX_TEXT),
    text_truncated: bodyText.length > MAX_TEXT,
    total_candidates: items.length,
    elements: items.slice(0, MAX),
    returned: Math.min(items.length, MAX),
    truncated: items.length > MAX,
    iframes: Array.from(document.querySelectorAll('iframe'))
      .map((f) => f.src || (f.getAttribute('srcdoc') ? 'srcdoc' : ''))
      .filter(Boolean)
      .slice(0, 10),
  });
})()
"""


def _normalize_locator(locator: str) -> str:
    """兼容裸 XPath：`//div` 补成 `xpath://div`，其余原样交给 DrissionPage。"""
    value = locator.strip()
    if value.startswith(("//", "(", "xpath:", "css:", "tag:", "text:", "id:", "class:")):
        return value if not value.startswith("//") else f"xpath:{value}"
    return value


def inspect_page(
    browser: Any,
    url: str,
    *,
    wait_for: str | None = None,
    max_elements: int = 80,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """在新标签页打开 url，返回页面摘要与可交互元素。"""
    if not url.startswith(("http://", "https://")):
        raise InspectError(f"只支持 http/https 页面: {url}")
    limit = max(1, min(int(max_elements), 200))
    tab = browser.new_tab()
    try:
        loaded = tab.get(url)
        if loaded is False:
            raise InspectError(f"页面打开失败（域名无法解析、连接被拒绝或证书错误）: {url}")
        try:
            tab.wait.doc_loaded(timeout=timeout)
        except Exception:
            pass  # 页面可能一直有长连接，继续尝试读取当前状态

        wait_found = True
        if wait_for:
            try:
                found = tab.wait.eles_loaded(_normalize_locator(wait_for), timeout=timeout)
                # DrissionPage 找不到时返回 False，而不是抛异常
                wait_found = True if found is None else bool(found)
            except Exception:
                wait_found = False

        # as_expr=True：DrissionPage 默认会把脚本包成 function(){} 且不 return，导致拿到 None
        raw = tab.run_js(_INSPECT_JS.replace("__MAX__", str(limit)), as_expr=True)
        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
        except json.JSONDecodeError as exc:
            raise InspectError(f"页面结构解析失败: {exc}") from exc
        if not isinstance(data, dict):
            raise InspectError(
                f"页面结构解析失败：脚本返回 {type(raw).__name__}（{str(raw)[:200]}）"
            )
        data["wait_for"] = wait_for
        data["wait_for_found"] = wait_found
        data["requested_url"] = url
        return data
    finally:
        try:
            tab.close()
        except Exception:
            pass
