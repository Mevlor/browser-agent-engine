"""百度搜索 Workflow。

契约：execute(tab, params, context) -> dict
- 只使用传入的 tab，不接触 Profile / 浏览器生命周期；
- 产物写入 context.download_dir，并通过 context.add_file() 登记；
- 长操作（等待、翻页）中定期调用 context.check_cancelled() 响应取消。
"""

from __future__ import annotations

import csv
from pathlib import Path

from DrissionPage._functions.keys import Keys

# 百度搜索结果：标题与链接包在 h3 > a 中
RESULT_SELECTOR = "div#content_left h3 a"
INPUT_SELECTOR = "input#kw"
SEARCH_BUTTON_SELECTOR = "input#su"


def execute(tab, params, context):
    keyword = str(params["keyword"]).strip()
    if not keyword:
        raise ValueError("keyword 不能为空")

    home_url = str(params.get("home_url") or "https://www.baidu.com")
    max_results = int(params.get("max_results") or 10)
    save_csv = bool(params.get("save_csv") or False)

    context.log(f"打开百度首页: {home_url}")
    # get() 加载失败返回 False 而不抛异常，必须显式判断
    if tab.get(home_url) is False:
        raise RuntimeError(f"首页打开失败（域名无法解析、连接被拒绝或证书错误）: {home_url}")
    tab.wait.doc_loaded(timeout=30)

    # 定位搜索框，输入关键词
    try:
        input_box = tab.ele(f"css:{INPUT_SELECTOR}", timeout=15)
    except Exception as exc:
        raise RuntimeError(f"未找到搜索输入框（{INPUT_SELECTOR}）: {exc}") from exc

    input_box.clear()
    input_box.input(keyword)
    context.log(f"已输入关键词: {keyword}")

    # 优先按 Enter 提交（联想起浮层可能遮挡搜索按钮，Enter 不依赖按钮可见区域）；
    # 失败则回退到点击搜索按钮。
    input_box.input(Keys.ENTER)
    context.log("已按 Enter 提交搜索")
    try:
        tab.wait.eles_loaded(f"css:{RESULT_SELECTOR}", timeout=30)
    except Exception:
        context.log("按 Enter 后未出现结果容器，回退点击搜索按钮", "WARNING")
        button = tab.ele(f"css:{SEARCH_BUTTON_SELECTOR}", timeout=10)
        button.click()
        tab.wait.eles_loaded(f"css:{RESULT_SELECTOR}", timeout=30)
    context.check_cancelled()

    # 读取结果：优先 h3 内的链接，取标题与 href
    results: list[dict[str, str]] = []
    seen: set[str] = set()
    for link in tab.eles(f"css:{RESULT_SELECTOR}", timeout=15):
        title = link.text.strip()
        href = link.attr("href") or ""
        if not title or not href:
            continue
        if href in seen:
            continue
        seen.add(href)
        results.append({"title": title, "url": href})
        if len(results) >= max_results:
            break

    context.log(f"搜索「{keyword}」完成，共 {len(results)} 条结果")

    data: dict = {"keyword": keyword, "count": len(results), "results": results}

    files: list[str] = []
    if save_csv:
        output = Path(context.download_dir) / f"baidu_{keyword}.csv"
        with output.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=["title", "url"])
            writer.writeheader()
            writer.writerows(results)
        context.add_file(output)
        files.append(str(output))
        context.log(f"结果已写入 CSV: {output.name}")

    return {
        "success": True,
        "message": f"搜索「{keyword}」返回 {len(results)} 条结果",
        "data": data,
        "files": files,
    }
