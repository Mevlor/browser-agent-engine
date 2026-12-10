"""完整示例 Workflow：尽量覆盖 Context / tab / 元素 / 等待器 / iframe / 动作链 / 上传 / 监听 / 截图 / 产物。

设计说明：
- 默认**离线可跑**：自己生成一个夹具页面，用 file:// 打开，不依赖外网和真实账号；
- 需要真实站点时，看每节注释里标「真实站点」的写法，把 url 换成业务地址、选择器换成实际元素；
- 可选动作（拖拽、监听、控制台、上传）都用 try 包起来，失败不影响主流程，日志里留一行 WARNING。

契约：execute(tab, params, context) -> {"success": ..., "message": ..., "data": ..., "files": [...]}
"""

from __future__ import annotations

import time
from pathlib import Path

from _lib.demo_helpers import (
    dismiss_popups,
    read_table,
    retry,
    save_json,
    try_credentials,
)

# 夹具页面：把要演示的交互元素都放进来，避免示例依赖外网
FIXTURE_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>Demo 夹具页</title></head>
<body>
  <h1 id="title">完整示例夹具</h1>
  <form onsubmit="return false">
    <input id="text" placeholder="输入框">
    <input id="file" type="file">
    <input id="cb" type="checkbox">
    <select id="sel">
      <option value="a">选项 A</option>
      <option value="b">选项 B</option>
    </select>
    <button id="btn" onclick="document.getElementById('out').textContent = 'clicked:' + document.getElementById('text').value">提交</button>
    <button id="alertBtn" onclick="alert('演示弹窗'); return false;">弹窗</button>
    <button id="promptBtn" onclick="prompt('输入内容', '默认值'); return false;">输入框弹窗</button>
  </form>
  <p id="out">-</p>
  <table id="table">
    <tbody>
      <tr><td>r1c1</td><td>r1c2</td></tr>
      <tr><td>r2c1</td><td>r2c2</td></tr>
      <tr><td>r3c1</td><td>r3c2</td></tr>
    </tbody>
  </table>
  <iframe id="fr" srcdoc="<p id='inner'>iframe 内部文本</p>"></iframe>
  <div id="hover" style="width:120px;height:32px;border:1px solid #888">hover me</div>
  <div id="popup" style="display:none">弹窗占位</div>
</body></html>
"""


@retry(times=1, delay=0.3)
def _click_submit(tab):
    """lib 里的重试装饰器用法：页面抖动时允许重试一次。"""
    tab.ele("#btn").click()


def execute(tab, params, context):
    log = context.log
    who = context.profile_name or context.profile_id
    started = time.monotonic()
    report: dict = {"steps": []}

    def step(name: str, **data):
        report["steps"].append({"name": name, **data})
        if params.get("verbose", True):
            log(f"步骤完成: {name}")

    # ---------------------------------------------------------------- 1. 参数
    # 6 种类型都能从 params 直接取到已校验的值，不需要自己转换
    title = params["title"]
    max_rows = params["rows"]
    ratio = params["ratio"]
    tags = params["tags"]
    options = params["options"]
    log(f"[{who}] 开始：{title}；rows={max_rows} ratio={ratio} tags={tags} options={options}")

    # 凭据：值只在这里读，绝不进 params / 日志
    creds = try_credentials(params.get("credential_alias", ""))
    report["credential_fields"] = sorted(creds.keys())

    # ---------------------------------------------------------------- 2. 产物目录与下载路径
    work_dir = Path(context.download_dir)
    tab.set.download_path(str(work_dir))  # 真实下载会落到这里，再用 add_file 登记

    # ---------------------------------------------------------------- 3. 打开页面
    fixture = work_dir / "fixture.html"
    fixture.write_text(FIXTURE_HTML, encoding="utf-8")

    # tab.get 失败返回 False，不抛异常——必须显式判断
    if tab.get(fixture.as_uri()) is False:
        raise RuntimeError(f"页面打开失败: {fixture.as_uri()}")
    # 真实站点：tab.get("https://example.com/orders") 之后同样等 doc_loaded
    tab.wait.doc_loaded(timeout=15)
    step("open", url=tab.url)

    # ---------------------------------------------------------------- 4. 页面信息（属性）
    info = {
        "title": tab.title,
        "url": tab.url,
        "tab_id": tab.tab_id,
        "html_len": len(tab.html),
        "ready_state": tab.states.ready_state,
        "rect": {"w": tab.rect.size[0], "h": tab.rect.size[1]},
        "cookies": len(tab.cookies(all_info=True)),
    }
    report["page"] = info
    step("page_info", title=info["title"])

    # ---------------------------------------------------------------- 5. 等待器
    tab.wait.ele_displayed("#text", timeout=10)
    tab.wait.eles_loaded("tag:tr", timeout=10)
    step("waits")

    # ---------------------------------------------------------------- 6. 查找元素
    text_input = tab.ele("#text", timeout=5)          # 找不到会抛异常
    first_row = tab.ele("tag:tr", index=1)            # index 从 1 开始
    safe = tab.s_ele("#not-exists", timeout=1)        # 找不到返回 NoneElement（假值）
    rows_all = tab.eles("tag:tr")                     # 可能为空列表
    xpath_row = tab.ele("xpath://tr[2]/td[1]")
    css_cell = tab.ele("css:#table tbody tr:nth-child(2) td:nth-child(1)")
    report["elements"] = {
        "first_row_text": first_row.text.strip(),
        "safe_is_falsy": not safe,                    # 注意：不能写 safe is None
        "row_count": len(rows_all),
        "xpath_cell": xpath_row.text.strip(),
        "css_cell": css_cell.text.strip(),
    }
    step("find", rows=len(rows_all))

    # ---------------------------------------------------------------- 7. 输入与清空
    text_input.input("第一段")
    text_input.input("追加")                     # 默认 clear=False：追加
    appended = text_input.value
    text_input.clear()                           # 单独清空
    text_input.input("最终值", clear=True)        # 或一步写入
    report["input"] = {"appended": appended, "final": text_input.value}
    step("input", final=text_input.value)

    # ---------------------------------------------------------------- 8. 点击 / 复选框 / 下拉 / 悬停
    _click_submit(tab)                            # 走 lib 的重试装饰器
    tab.wait.ele_displayed("#out", timeout=5)
    checkbox = tab.ele("#cb")
    if not checkbox.states.is_checked:
        checkbox.check()                          # 勾选；check(True) 取消
    select = tab.ele("#sel")
    select.select.by_text("选项 B")               # 也可 by_value("b")
    hover = tab.ele("#hover")
    hover.hover()                                  # 悬停
    hover.focus()                                  # 聚焦
    report["form"] = {
        "out": tab.ele("#out").text.strip(),
        "checked": checkbox.states.is_checked,
        "selected": select.value,
    }
    step("form", selected=report["form"]["selected"])

    # ---------------------------------------------------------------- 9. 读表格（走 lib）
    table = read_table(tab, "#table", max_rows=max_rows)
    report["table"] = table
    step("table", rows=len(table))

    # ---------------------------------------------------------------- 10. 元素信息
    cell = first_row.ele("tag:td")
    report["node"] = {
        "tag": cell.tag,
        "text": cell.text.strip(),
        "html": cell.html.strip(),
        "inner_html": cell.inner_html.strip(),
        "style_attr": cell.attr("style") or "",
        "attrs": dict(cell.attrs),
        "parent_tag": cell.parent().tag,
    }
    step("node_info")

    # ---------------------------------------------------------------- 11. 滚动
    tab.scroll.down(120)
    tab.scroll.to_top()
    step("scroll")

    # ---------------------------------------------------------------- 12. 执行 JS
    # 要拿返回值：as_expr=True，脚本写成**表达式**（不能再带 return，否则 Illegal return statement）
    js_result = tab.run_js("document.querySelectorAll('tr').length", as_expr=True)
    # 需要多行语句时：as_expr=False + 脚本里显式 return（返回值可用）
    js_title = tab.run_js("return document.getElementById('title').textContent")
    report["js_rows"] = js_result
    report["js_title"] = js_title
    step("js", rows=js_result)

    # ---------------------------------------------------------------- 13. iframe
    frame = tab.get_frame("#fr")                  # 也可 tab.get_frame("tag:iframe")
    report["iframe_text"] = frame.ele("tag:p").text.strip()
    step("iframe", text=report["iframe_text"])

    # ---------------------------------------------------------------- 14. 动作链（鼠标链）
    try:
        tab.actions.move_to(hover).wait(0.2).click(select).wait(0.2)
        report["actions"] = "ok"
    except Exception as exc:                      # 无头环境可能不支持，不影响主流程
        log(f"动作链演示跳过: {type(exc).__name__}", "WARNING")
        report["actions"] = "skipped"

    # ---------------------------------------------------------------- 15. 弹窗（alert / prompt）
    try:
        tab.ele("#alertBtn").click()
        tab.handle_alert(accept=True)              # alert：接受即可
        tab.ele("#promptBtn").click()
        tab.handle_alert(accept=True, send="我填的内容")  # prompt：可带输入
        report["alerts"] = "ok"
    except Exception as exc:
        log(f"弹窗演示跳过: {type(exc).__name__}", "WARNING")
        report["alerts"] = "skipped"

    # ---------------------------------------------------------------- 16. 上传文件
    try:
        upload_file = work_dir / "upload.txt"
        upload_file.write_text("上传演示", encoding="utf-8")
        tab.set.upload_files([str(upload_file)])   # 先告诉浏览器要传哪些文件
        tab.ele("#file").click()                   # 再触发文件框
        tab.wait.upload_paths_inputted()           # 等路径真正写进 input（无参数）
        report["upload"] = "ok"
    except Exception as exc:
        log(f"上传演示跳过: {type(exc).__name__}", "WARNING")
        report["upload"] = "skipped"

    # ---------------------------------------------------------------- 17. 拖拽（可选）
    try:
        tab.ele("#hover").drag_to(tab.ele("#title"), duration=0.3)
        report["drag"] = "ok"
    except Exception as exc:
        log(f"拖拽演示跳过: {type(exc).__name__}", "WARNING")
        report["drag"] = "skipped"

    # ---------------------------------------------------------------- 18. 截图
    tab_shot = tab.get_screenshot(path=str(work_dir / "page.png"), full_page=True)
    elem_shot = hover.get_screenshot(path=str(work_dir / "hover.png"))
    context.add_file(tab_shot)
    context.add_file(elem_shot)
    report["screenshots"] = [Path(tab_shot).name, Path(elem_shot).name]
    step("screenshot")

    # ---------------------------------------------------------------- 19. 标签页管理
    browser = tab.browser                        # tab.browser 就是引擎启动的浏览器
    tabs_before = browser.tabs_count
    side = browser.new_tab(fixture.as_uri())     # 新开一个标签页
    side.wait.doc_loaded(timeout=10)
    side_title = side.title
    browser.activate_tab(tab.tab_id)             # 切回任务页
    side.close()                                 # 只关自己开的
    report["tabs"] = {"before": tabs_before, "after": browser.tabs_count, "side_title": side_title}
    step("tabs", before=tabs_before)

    # ---------------------------------------------------------------- 20. 监听网络 / 控制台（可选）
    if params.get("enable_network_demo", False):
        try:
            tab.listen.start("example.com")      # 只收匹配 URL 的请求
            tab.get("https://example.com")
            tab.listen.wait(count=1, timeout=8)
            report["network_hits"] = len(tab.listen.steps)
            tab.console.start()
            tab.get("https://example.com")
            report["console_messages"] = len(tab.console.messages)
        except Exception as exc:
            log(f"网络/控制台演示跳过: {type(exc).__name__}", "WARNING")
        finally:
            try:
                tab.listen.stop()
                tab.console.stop()
            except Exception:
                pass
        # 回到夹具页，后续步骤仍在同一页面
        tab.get(fixture.as_uri())
        tab.wait.doc_loaded(timeout=10)

    # ---------------------------------------------------------------- 21. 关闭常见弹窗（lib）
    report["popups_closed"] = dismiss_popups(tab)

    # ---------------------------------------------------------------- 22. 长任务：取消与心跳
    # 真实的长循环（逐页翻页、逐条下载）必须这样写：每批检查取消 + 上报心跳
    batches = max(1, min(3, max_rows))
    for _ in range(batches):
        context.check_cancelled()                # 被取消会抛异常，不要吞
        time.sleep(0.05)                         # 占位：真实场景这里是翻页/下载
        context.heartbeat()                      # 把超时死线往后推一个窗口
    report["batches"] = batches

    # ---------------------------------------------------------------- 23. 产物登记
    detail = save_json(context, "report.json", report)   # lib：写文件 + add_file
    csv_rows = "\n".join(",".join(cells) for cells in table)
    csv_path = work_dir / "table.csv"
    csv_path.write_text(csv_rows, encoding="utf-8")
    context.add_file(csv_path)

    # ---------------------------------------------------------------- 24. 返回
    elapsed = round(time.monotonic() - started, 2)
    log(f"完成：{len(table)} 行表格，用时 {elapsed}s，产物 {detail.name} / {csv_path.name}")
    return {
        "success": True,
        "message": f"{title} 完成，读取 {len(table)} 行",
        "data": {
            "elapsed_seconds": elapsed,
            "rows": len(table),
            "iframe_text": report["iframe_text"],
            "js_rows": report["js_rows"],
            "skipped": [k for k in ("actions", "alerts", "upload", "drag") if report.get(k) == "skipped"],
        },
        "files": [str(detail), str(csv_path)],
    }
