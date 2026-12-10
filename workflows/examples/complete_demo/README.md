# 完整示例：覆盖全部操作

一个**离线可跑**的 Workflow，用本地夹具页面把常用的 DrissionPage 操作跑一遍，作为写真实流程时的参照。

## 覆盖清单

| 分区 | 覆盖到的能力 |
|---|---|
| 参数 | 6 种类型（string / integer / number / boolean / array / object）、默认值、可选空串 |
| 上下文 | `log`、`check_cancelled`、`heartbeat`、`download_dir`、`add_file`、`screenshot`、`profile_name` |
| 页面 | `get`（返回 False）、`title`、`url`、`html`、`tab_id`、`rect`、`states.ready_state`、`cookies` |
| 等待器 | `doc_loaded`、`ele_displayed`、`eles_loaded`、`elem.wait.clickable`（注释示例） |
| 查找元素 | `ele`、`eles`、`s_ele`（返回 NoneElement，用 `if not ele` 判空）、`index` 从 1、xpath / css / `#id` / `tag:` |
| 元素操作 | `input`（追加与 clear=True）、`clear`、`click`、`check`、`select.by_text`、`hover`、`focus`、`drag_to` |
| 元素信息 | `text`、`html`、`inner_html`、`tag`、`attrs`、`attr()`、`parent()`、`states.is_checked`、`value` |
| 滚动 | `scroll.down`、`scroll.to_top` |
| JS | `run_js(..., as_expr=True)` 取返回值 |
| iframe | `get_frame` + 框内 `ele` |
| 动作链 | `actions.move_to(...).wait(...).click(...)` |
| 弹窗 | `handle_alert(accept=True)`、`handle_alert(accept=True, send=...)` |
| 上传 | `set.upload_files([...])` + 点击 + `wait.upload_paths_inputted()` |
| 标签页 | `tab.browser.tabs_count`、`new_tab`、`latest_tab`、`activate_tab`、`close` |
| 网络/控制台 | `listen.start / wait / steps`、`console.start / messages`（默认关闭） |
| 产物 | 截图（整页 + 元素）、写 CSV/JSON、`add_file` 登记 |

## 怎么跑

三种方式任选：

```bash
# 1) 后台「任务」页 → 提交任务 → 选 examples/complete_demo
# 2) MCP 工具
#    submit_task(profile_id="demo", workflow_id="examples/complete_demo", params={"title": "冒烟"})
# 3) REST
#    POST /api/tasks {"workflow":"examples/complete_demo","profile":"demo","params":{"title":"冒烟"}}
```

**脱离引擎先调通操作**：`python scripts/demo_standalone.py --headed --url <业务页面>`
（单文件、无引擎、无 Profile，适合先验选择器，通了再搬进 workflow）

必需参数只有一个 `title`，其余都有默认值。

## 建计划任务

见仓库 `scripts/create_demo_schedule.py`（给多个 Profile 各建一条，参数可不同）：

```bash
python scripts/create_demo_schedule.py --profile acc_a --profile acc_b --cron "*/30 * * * *" --param title=定时冒烟
```

对应的 MCP 调用：

```python
create_schedule(
    profile_id="acc_a",
    workflow_id="examples/complete_demo",
    cron="*/30 * * * *",
    params={"title": "定时冒烟"},
)
```

## 改成真实站点的检查清单

1. `tab.get(fixture.as_uri())` → 换成业务 URL；失败仍要判 `is False`
2. `#text` / `#table` 等选择器 → 换成实际元素（可用 `inspect_page` 抓推荐 XPath）
3. 删掉夹具 HTML 与「弹窗 / 上传 / 拖拽」这些演示段落
4. 登录相关：不要写死账号密码，用 `_lib.credentials.load(代号)` 取
5. 翻页/批量：保留 `context.check_cancelled()` 与 `context.heartbeat()` 的写法
6. 产物：一律写 `context.download_dir` 并 `context.add_file()` 登记，否则任务里看不到

## 注意

- 示例里的「跳过」都是 try 包起来的可选动作，失败只记 WARNING，不影响任务成功；
- 无头环境下动作链、拖拽可能被站点拒绝，属正常；
- **`run_js` 两种写法要分清**：`as_expr=True` 时脚本是表达式（**不能写 `return`**）；写 `return` 时必须 `as_expr=False`（默认）；
- 全流程无头跑完约 40 秒，主要耗在弹窗/上传/拖拽这几段演示动作上，真实流程不会这么慢；
- 这个目录可以随时删除，不影响引擎。
