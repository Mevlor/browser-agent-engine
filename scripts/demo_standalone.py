"""独立示例脚本：不依赖引擎，直接启动 Chrome 把常用操作跑一遍。

两个用途：
1. 验证环境：DrissionPage 装好没、Chrome 能不能起来、无头参数是否可用；
2. 调选择器：把 --url 和选择器换成业务页面，**先在这里调通，再搬进 workflow**。

用法示例：
    python scripts/demo_standalone.py                      # 默认无头 + 内置夹具页
    python scripts/demo_standalone.py --headed             # 有头，能看到浏览器操作
    python scripts/demo_standalone.py --url https://example.com --headed
    python scripts/demo_standalone.py --full               # 额外演练上传/拖拽/弹窗/动作链
    python scripts/demo_standalone.py --keep-open          # 结束不关浏览器（方便看现场）

退出码：0 成功；1 断言/操作失败；2 环境问题（Chrome 或依赖缺失）。
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path

FIXTURE_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>独立示例夹具</title></head>
<body>
  <h1 id="title">独立示例</h1>
  <form onsubmit="return false">
    <input id="text" placeholder="输入框">
    <input id="file" type="file">
    <input id="cb" type="checkbox">
    <select id="sel"><option value="a">选项 A</option><option value="b">选项 B</option></select>
    <button id="btn" onclick="document.getElementById('out').textContent='clicked:'+document.getElementById('text').value">提交</button>
    <button id="alertBtn" onclick="alert('演示弹窗'); return false;">弹窗</button>
  </form>
  <p id="out">-</p>
  <table id="table"><tbody>
    <tr><td>r1c1</td><td>r1c2</td></tr>
    <tr><td>r2c1</td><td>r2c2</td></tr>
    <tr><td>r3c1</td><td>r3c2</td></tr>
  </tbody></table>
  <iframe id="fr" srcdoc="<p id='inner'>iframe 内部文本</p>"></iframe>
  <div id="hover" style="width:120px;height:32px;border:1px solid #888">hover me</div>
</body></html>
"""


def log(step: str, message: str = "") -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {step:<14} {message}")


def main() -> int:
    parser = argparse.ArgumentParser(description="DrissionPage 独立操作示例")
    parser.add_argument("--url", default="", help="目标页面；留空则用内置夹具页")
    parser.add_argument("--headed", action="store_true", help="有头模式（默认无头）")
    parser.add_argument("--port", type=int, default=29880, help="调试端口（>20000 更稳）")
    parser.add_argument("--profile-dir", default="", help="用户数据目录；留空用临时目录")
    parser.add_argument("--full", action="store_true", help="额外演练上传/拖拽/弹窗/动作链")
    parser.add_argument("--keep-open", action="store_true", help="结束时保留浏览器")
    parser.add_argument("--chrome", default="", help="Chrome 可执行文件路径（默认自动查找）")
    args = parser.parse_args()

    try:
        from DrissionPage import Chromium, ChromiumOptions
    except ImportError:
        print("缺少 DrissionPage：pip install DrissionPage", file=sys.stderr)
        return 2

    work = Path(args.profile_dir) if args.profile_dir else Path(tempfile.mkdtemp(prefix="dp_demo_"))
    fixture = work / "fixture.html"
    fixture.write_text(FIXTURE_HTML, encoding="utf-8")
    target = args.url or fixture.as_uri()

    options = ChromiumOptions()
    if args.chrome:
        options.set_browser_path(args.chrome)
    options.set_user_data_path(str(work / "profile"))
    options.set_local_port(args.port)
    options.headless(not args.headed)

    browser = None
    started = time.monotonic()
    try:
        log("启动浏览器", f"port={args.port} headless={not args.headed}")
        browser = Chromium(options)
    except Exception as exc:  # Chrome 不存在 / 端口被占 / 依赖缺失
        print(f"浏览器启动失败: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    try:
        tab = browser.latest_tab

        log("打开页面", target)
        if tab.get(target) is False:
            print(f"页面打开失败: {target}", file=sys.stderr)
            return 1
        tab.wait.doc_loaded(timeout=15)

        log("页面信息", f"{tab.title} | {tab.url} | ready={tab.states.ready_state}")

        tab.wait.ele_displayed("#text", timeout=10)
        tab.wait.eles_loaded("tag:tr", timeout=10)
        log("等待器", "ele_displayed + eles_loaded 通过")

        text_input = tab.ele("#text", timeout=5)
        first_row = tab.ele("tag:tr", index=1)
        # s_ele 找不到时返回 NoneElement（假值）：用 not 判断，is None 恒为 False
        log("查找元素", f"首行={first_row.text.strip()!r} s_ele 为空={not tab.s_ele('#nope', timeout=1)}")

        text_input.input("第一段")
        text_input.input("追加")
        appended = text_input.value
        text_input.clear()
        text_input.input("最终值", clear=True)
        log("输入", f"追加后={appended!r} 最终={text_input.value!r}")

        tab.ele("#btn").click()
        tab.wait.ele_displayed("#out", timeout=5)
        checkbox = tab.ele("#cb")
        checkbox.check()
        tab.ele("#sel").select.by_text("选项 B")
        tab.ele("#hover").hover()
        log("表单", f"out={tab.ele('#out').text.strip()!r} checked={checkbox.states.is_checked} sel={tab.ele('#sel').value}")

        rows = [r.eles("tag:td") for r in tab.ele("#table").eles("tag:tr")]
        log("读表格", f"{len(rows)} 行，首行={[c.text.strip() for c in rows[0]]}")

        tab.scroll.down(120)
        tab.scroll.to_top()
        log("滚动", "down 120 + to_top")

        # as_expr=True 时脚本是表达式；写 return 必须 as_expr=False
        count = tab.run_js("document.querySelectorAll('tr').length", as_expr=True)
        title = tab.run_js("return document.getElementById('title').textContent")
        log("执行 JS", f"tr 数量={count} 标题={title!r}")

        frame = tab.get_frame("#fr")
        log("iframe", frame.ele("tag:p").text.strip())

        shot = work / "page.png"
        tab.get_screenshot(path=str(shot), full_page=True)
        log("截图", str(shot))

        log("标签页", f"当前 {browser.tabs_count} 个标签")
        side = browser.new_tab(fixture.as_uri())
        side.wait.doc_loaded(timeout=10)
        browser.activate_tab(tab.tab_id)
        side.close()
        log("标签页", f"新开再关闭后 {browser.tabs_count} 个")

        if args.full:
            try:
                tab.actions.move_to(tab.ele("#hover")).wait(0.2)
                log("动作链", "ok")
            except Exception as exc:
                log("动作链", f"跳过 {type(exc).__name__}")

            try:
                tab.ele("#alertBtn").click()
                tab.handle_alert(accept=True)
                log("弹窗", "ok")
            except Exception as exc:
                log("弹窗", f"跳过 {type(exc).__name__}")

            try:
                upload_file = work / "upload.txt"
                upload_file.write_text("上传演示", encoding="utf-8")
                tab.set.upload_files([str(upload_file)])
                tab.ele("#file").click()
                tab.wait.upload_paths_inputted()
                log("上传", "ok")
            except Exception as exc:
                log("上传", f"跳过 {type(exc).__name__}")

            try:
                tab.ele("#hover").drag_to(tab.ele("#title"), duration=0.3)
                log("拖拽", "ok")
            except Exception as exc:
                log("拖拽", f"跳过 {type(exc).__name__}")

        log("完成", f"用时 {time.monotonic() - started:.1f}s")
        return 0
    except Exception as exc:
        print(f"执行失败: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        if browser is not None and not args.keep_open:
            try:
                browser.quit()
            except Exception:
                pass


if __name__ == "__main__":
    sys.exit(main())
