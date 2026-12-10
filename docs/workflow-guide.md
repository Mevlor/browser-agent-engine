# Workflow 编写规范

面向 AI 与开发者：照这份规范写，产出的 Workflow 才能被引擎正确加载、执行、超时保护与排查。

## 1. 一个 Workflow 是什么

一个目录，包含契约、代码、可选文档：

```text
workflows/ecommerce/export_orders/
├── manifest.json      # 对外契约（必填）
├── workflow.py        # 入口，定义 execute(tab, params, context)（必填）
└── README.md          # 可选，后台展示用
```

`workflows/<category>/<name>/` 是常见布局，但真正起作用的是 `manifest.json` 里的 `id`。

## 2. manifest.json

```json
{
  "id": "ecommerce/export_orders",
  "name": "订单导出",
  "version": "1.0.0",
  "category": "ecommerce",
  "description": "导出指定日期范围的订单",
  "entry": "workflow.py",
  "function": "execute",
  "timeout": 1800,
  "max_runtime": 7200,
  "params": {
    "url":         {"type": "string", "required": true, "pattern": "^https?://"},
    "start_date":  {"type": "string", "required": true, "pattern": "^\\d{4}-\\d{2}-\\d{2}$"},
    "max_rows":    {"type": "integer", "default": 1000, "minimum": 1, "maximum": 5000},
    "mode":        {"type": "string", "choices": ["fast", "safe"]},
    "note":        {"type": "string", "allow_blank": true}
  }
}
```

| 字段 | 规则 |
|---|---|
| `id` | 小写字母/数字/下划线/中划线，可用 `/` 分层 |
| `name` | 展示名称 |
| `version` | 形如 `1.0.0`；不传版本执行时取最高版本 |
| `category` | 分类，留空取 id 的第一段 |
| `entry` | 目录内的相对路径，禁止 `..` 与绝对路径 |
| `function` | 入口函数名，默认 `execute` |
| `timeout` | 默认空闲超时（秒），心跳可续；`0` 不限制 |
| `max_runtime` | 绝对运行上限（秒），心跳不能突破；`0` 不限制 |
| `params` | 参数定义，见下 |

## 3. 参数（严格模式）

类型：`string` / `integer` / `number` / `boolean` / `array` / `object`。

| 约束 | 说明 |
|---|---|
| `required` | 必填。string 默认拒绝空串与纯空白，允许空值加 `"allow_blank": true` |
| `default` | 非必填且未传时自动补全；必须与声明类型严格一致，否则整个 Workflow 标记为不合法 |
| `pattern` | string 正则（search 语义） |
| `min_length` / `max_length` | string 长度、array 元素数 |
| `minimum` / `maximum` | integer / number 数值范围 |
| `choices` | 取值枚举 |

**严格模式**：缺必填、类型不符（`"5"` 不自动转 5）、多余字段（多半是拼写错误）都会在提交时被拒绝。不要指望自动类型转换。

## 4. execute 契约

```python
def execute(tab, params, context):
    ...
    return {"success": True, "message": "...", "data": {...}, "files": []}
```

- `tab`：DrissionPage 的 ChromiumTab，**只能用它**，不要自己启浏览器
- `params`：已经过校验的参数 dict，类型与 manifest 一致
- `context`：TaskContext，见下
- 返回值：`{"success": bool, "message": str, "data": any, "files": [str]}`；返回 `None` 或非 dict 会被包装成 `{"success": True, "data": ...}`

## 5. TaskContext

| 成员 | 行为 |
|---|---|
| `context.profile_id` | 当前 Profile 的引擎 ID（如 `account_a`） |
| `context.profile_name` | Profile 显示名（可能为空串，仅建议用于日志/产物命名） |
| `context.task_id` / `context.workflow_id` | 当前任务 / Workflow ID |
| `context.log(msg, level="INFO")` | 写任务日志，level 可为 `INFO` / `WARNING` / `ERROR` |
| `context.check_cancelled()` | 任务被取消时抛异常。**循环与长等待里必须定期调用** |
| `context.heartbeat(extend=None)` | 上报“仍在推进”，把超时死线往后推一个窗口。长任务每处理完一批调一次 |
| `context.download_dir` | 产物目录（Path），产物只能写这里 |
| `context.add_file(path)` | 登记产物，路径必须在 `download_dir` 内 |
| `context.screenshot(tab, name="screenshot")` | 保存截图，返回路径 |
| `context.params` | 本次任务的参数 dict（已过校验，与 manifest 类型一致） |

**`print` 兼容**：Workflow（含其 import 的 helper 模块）里的 `print(...)` 会自动写入任务日志（INFO 级），
不用为了记日志改写代码；需要 WARNING / ERROR 级别时才用 `context.log(msg, level)`。

## 6. Tab 用法与可用命令（DrissionPage 4.1.1.4）

**版本锁定**：引擎固定使用 DrissionPage **4.1.1.4**。下面是从该版本反射出的可用命令清单——
**只能用这些**，表里没有的方法/属性一律不存在。写 Selenium、Playwright 或旧版 DrissionPage 的写法
会直接 `AttributeError`，**不要凭记忆补 API**（本机也可通过 MCP 资源 `workflow://guide` 读到这里）。

`tab` 是 ChromiumTab 实例，`elem` 是 ChromiumElement 实例。

### 6.1 tab 命令

| 命令 | 说明 |
|---|---|
| `get(self, url, show_errmsg=False, retry=None, interval=None, timeout=None)` | 打开网页；**失败返回 False，不抛异常**，必须显式判断 |
| `ele(self, locator, index=1, timeout=None)` | 找第一个匹配元素；**index 从 1 开始**；找不到超时抛异常 |
| `eles(self, locator, timeout=None)` | 找全部匹配元素，返回 list（可能为空） |
| `s_ele(self, locator=None, index=1, timeout=None)` | 同 ele，但找不到**不抛异常**：返回 `NoneElement`（假值）。判断用 `if not ele:`，`is None` 恒为 False |
| `run_js(self, script, *args, as_expr=False, timeout=None)` | 执行 JS；**要返回值必须 as_expr=True** |
| `run_js_loaded(self, script, *args, as_expr=False, timeout=None)` | 等文档加载后执行 JS |
| `get_screenshot(self, path=None, name=None, as_bytes=None, as_base64=None, full_page=False, left_top=None, right_bottom=None)` | 截图；full_page=True 整页 |
| `refresh(self, ignore_cache=False)` | 刷新 |
| `back(self, steps=1)` | 后退 |
| `forward(self, steps=1)` | 前进 |
| `close(self, others=False)` | 关闭当前标签页 |
| `cookies(self, all_domains=False, all_info=False)` | 读 cookies |
| `handle_alert(self, accept=True, send=None, timeout=None, next_one=False)` | 处理 alert / confirm / prompt |
| `wait（属性）` | 等待器对象，见 6.2 |
| `scroll（属性）` | 滚动单位：scroll.down(n) / scroll.to_bottom() 等 |
| `set（属性）` | 设置单位 |
| `states（属性）` | 状态：states.is_loading / is_alive 等 |
| `timeout（属性）` | 元素查找默认超时（秒），可直接赋值 |
| `html（属性）` | 当前页面 HTML 源码（属性） |
| `title（属性）` | 当前页面标题（属性） |
| `url（属性）` | 当前页面 URL（属性） |
| `browser（属性）` | 所属浏览器对象，见 6.4 |

其余可用（不展开）：`tab.active_ele`, `tab.add_ele`, `tab.remove_ele`, `tab.clear_cache`, `tab.stop_loading`, `tab.load_mode`, `tab.get_frame`, `tab.get_frames`, `tab.download`, `tab.download_path`, `tab.json`, `tab.listen`, `tab.console`, `tab.run_cdp`, `tab.run_async_js`, `tab.session_storage`, `tab.local_storage`, `tab.user_agent`, `tab.tab_id`。

### 6.2 tab.wait 等待器

`tab.wait.doc_loaded(...)`, `tab.wait.eles_loaded(...)`, `tab.wait.ele_displayed(...)`, `tab.wait.ele_hidden(...)`, `tab.wait.ele_deleted(...)`, `tab.wait.url_change(...)`, `tab.wait.title_change(...)`, `tab.wait.download_begin(...)`, `tab.wait.downloads_done(...)`, `tab.wait.alert_closed(...)`, `tab.wait.load_start(...)`

### 6.3 elem 命令

| 命令 | 说明 |
|---|---|
| `click（属性）` | 点击（属性式调用：elem.click() 可用） |
| `input(self, vals, clear=False, by_js=False)` | 输入文本；**clear 默认 False = 追加**，替换必须 clear=True |
| `clear(self, by_js=False)` | 清空输入框 |
| `hover(self, offset_x=None, offset_y=None)` | 悬停 |
| `drag(self, offset_x=0, offset_y=0, duration=0.5)` | 相对拖动 |
| `drag_to(self, ele_or_loc, duration=0.5)` | 拖到目标元素 |
| `focus(self)` | 聚焦 |
| `check(self, uncheck=False, by_js=False)` | 勾选 / 反选（uncheck=True） |
| `ele(self, locator, index=1, timeout=None)` | 在元素内继续找子元素 |
| `eles(self, locator, timeout=None)` | 在元素内找全部子元素 |
| `parent(self, level_or_loc=1, index=1, timeout=0)` | 定位父级 |
| `child(self, locator='', index=1, timeout=None, ele_only=True)` | 定位子级 |
| `next(self, locator='', index=1, timeout=None, ele_only=True)` | 定位后一个兄弟 |
| `prev(self, locator='', index=1, timeout=None, ele_only=True)` | 定位前一个兄弟 |
| `attr(self, name)` | 取属性值：elem.attr('href') |
| `attrs（属性）` | 全部属性 dict（属性） |
| `text（属性）` | 文本内容（**属性**，不是方法） |
| `texts(self, text_node_only=False)` | 含子节点文本 list |
| `value（属性）` | 表单值（属性） |
| `html（属性）` | 元素 outerHTML（属性） |
| `inner_html（属性）` | 元素 innerHTML（属性） |
| `run_js(self, script, *args, as_expr=False, timeout=None)` | 在该元素上下文执行 JS |
| `get_screenshot(self, path=None, name=None, as_bytes=None, as_base64=None, scroll_to_center=True)` | 元素截图 |
| `scroll（属性）` | 元素滚动单位 |
| `select（属性）` | 下拉框操作：elem.select.by_text / by_value（属性） |
| `states（属性）` | 状态：states.is_displayed / is_enabled / is_checked（**属性，不是方法调用**） |
| `style(self, style, pseudo_ele='')` | 计算样式 |
| `tag（属性）` | 标签名（属性） |
| `rect（属性）` | 位置尺寸（属性） |

其余可用（不展开）：`elem.after`, `elem.before`, `elem.east`, `elem.west`, `elem.north`, `elem.south`, `elem.over`, `elem.sr`, `elem.pseudo`, `elem.src`, `elem.link`, `elem.property`, `elem.css_path`, `elem.xpath`, `elem.offset`, `elem.remove_attr`。

### 6.4 tab.browser（标签页管理）

| 命令 | 说明 |
|---|---|
| `new_tab(self, url=None, new_window=False, background=False, new_context=False)` | 开新标签页：**tab 上没有 new_tab，用 tab.browser.new_tab(url)** |
| `get_tab(self, id_or_num=None, title=None, url=None, tab_type='page')` | 按标题/URL/序号取标签页 |
| `latest_tab（属性）` | 最新标签页（属性） |
| `tabs_count（属性）` | 标签页数量 |
| `close_tabs(self, tabs_or_ids, others=False)` | 批量关闭 |
| `activate_tab(self, id_ind_tab)` | 激活标签 |

**禁止** `tab.browser.quit()` —— 浏览器生命周期由引擎管理。

### 6.5 locator 写法（ele / eles / 等待器统一）

| 写法 | 含义 |
|---|---|
| `"xpath://button[text()='导出']"` / `"xpath=..."` | XPath |
| `"css:table tr"` / `"css=..."` | CSS 选择器 |
| `"tag:tr"` / `"t:tr"` | 标签名 |
| `"text=订单导出"` | 精确文本 |
| `"text:导出"` / `"text^=导出"` / `"text$=导出"` | 包含 / 开头 / 结尾 |
| `"@id=submit"` / `"@class:btn"` / `"@@id=form@@class=main"` | 属性匹配（多属性用 `@@`） |
| `"#app"` / `".list-item"` | id / class 简写 |

### 6.6 不存在的方法（写了必报错）

`locator`、`find_element`、`find_elements`、`query_selector`、`query_selector_all`、
`wait_for_selector`、`wait_for_load_state`、`text_content`、`inner_text`、`send_keys`、
`is_displayed()`、`is_enabled()`、`is_checked()`（用 `elem.states.is_displayed` 等**属性**）、
`implicitly_wait`、`execute_script`（用 `run_js`）、`switch_to`、`window_handles`、
`tab.new_tab`（用 `tab.browser.new_tab`）。

### 6.7 必须遵守

1. **`tab.get(url)` 失败返回 False**，必须显式判断并 raise，否则失败会被当成成功。
2. **`s_ele` 的空值是 `NoneElement` 不是 `None`**：`tab.s_ele("#x") is None` 永远是 `False`，
   必须写 `if not tab.s_ele("#x"):`（或 `== None`）。踩了这一条会得到"看似有元素、一取属性就抛
   `ElementNotFoundError`"的怪现象。
3. **`run_js` 的 `as_expr` 决定脚本形态**：`as_expr=True` 时脚本是**表达式**，不能再写 `return`
   （写 `return` 会报 `SyntaxError: Illegal return statement`）；`as_expr=False`（默认）时脚本按语句执行，
   可以写 `return` 拿返回值。三种写法对照：

   ```python
   tab.run_js("document.title", as_expr=True)                  # 表达式，直接给值
   tab.run_js("return document.title")                         # 语句 + return，也给值
   tab.run_js("document.body.style.zoom = 0.9")                # 纯副作用，不取值
   ```
4. **`ele(locator, index=1)` 的 index 从 1 开始**，不是 0。
5. **`elem.input(vals, clear=False)` 默认追加**，要替换先 `clear=True`。
6. **`elem.text` / `elem.value` / `elem.html` 是属性**，不要加括号。
7. **选择器**：优先 `id` / `name` / `data-*` / `aria-label` / 文字定位；禁止 `//div[3]/div[2]` 这类位置路径；哈希 class（`css-xxx`、`sc-xxx`、长随机串）不能全等匹配。
8. **iframe 里的元素**找不到时，先切 frame 再定位。
9. 弹窗、遮挡会让点击失败：点击前确认元素可见可点，必要时先滚动。
10. 同目录可以放 `helper.py` 等辅助模块，`from helper import xxx` 可用；不同 Workflow 的同名模块互不污染。

## 7. 时间与取消

- `timeout`：空闲超时，`context.heartbeat()` 能续期；`0` 不限制
- `max_runtime`：绝对上限，心跳也救不了；`0` 不限制
- 提交时可覆盖 manifest 的值
- 被取消时 `check_cancelled()` 抛异常，**不要吞掉**，让它冒泡

## 8. 公共步骤库（`_lib`）

多个 Workflow 会用到的公共代码（弹窗处理、验证码客户端、表格解析……）放
`workflows/_lib/` 目录，按模块组织。下划线开头的目录不是 Workflow，注册表会跳过。

```text
workflows/
├── _lib/
│   ├── popups.py     # 例：dismiss(tab) 关闭页面弹窗
│   └── captcha.py    # 例：solve(image_bytes) 调验证码后台
└── ecommerce/export_orders/workflow.py
```

规则：

- Workflow 里在**模块顶部**导入：`from _lib.popups import dismiss`（执行中途的惰性导入不生效）
- 同一动作的站点差异也收进 `_lib`（如 `_lib/sites/jd.py`），Workflow 只做编排骨架，
  不要在每个 Workflow 里复制同一段逻辑
- 外部服务地址（验证码后台等）写 `config/settings.json` 的 `services` 节
  （`{"captcha": "http://127.0.0.1:9900"}`），库代码用 `load_settings()` 读取，
  **不要**做成任务参数——它是环境配置不是任务输入
- 改 `_lib` 后引用它的 Workflow 自动重载，无需重启；但 `_lib` 的变更不在
  Workflow 快照/回滚范围内，需要版本追溯时提交 git
- AI 可通过 MCP 工具 `list_lib_modules` / `get_lib_module` / `write_lib_module`
  读写公共库（写受 workflow 写权限开关约束）；管理后台「Workflow 管理 → 公共库」也可管理

### 凭据（账号密码、API key、cookie……）

凭据存 `config/credentials.json`，写入口是管理后台「凭据库」页面（支持 Excel 批量导入）。
**值只进不出**：接口只回代号和字段名，AI / MCP 永远拿不到值。因此：

- Workflow 需要密码等敏感值时，用 `_lib.credentials.load(代号)` 在执行期读取
- **禁止**把密码放进任务参数（params 会落库、进日志，外部智能体也会拒绝传递）
- Workflow 需要哪些凭据字段，在它的 manifest description 或 README 里写明
  （如「读取凭据 shop_pdd 的 username/password/api_key」），保持字段契约有据可查

```python
from _lib.credentials import load

def execute(tab, params, context):
    creds = load(params["account"])   # account 是代号，不是密码
    ...
```

AI 侧的认知通道：MCP 工具 `describe_credentials` 返回**代号 + 字段名清单**（值永远
不提供），AI 据此知道有哪些凭据、怎么取字段；登录类 Workflow 的 manifest 建议用
`choices` 列出可用代号，提交任务时就不会填错。

## 定时运行

需要「每天 9 点」「每 5 分钟」这类周期时，用 MCP 的 `create_schedule` 建计划任务
（不必自己写循环）。频率用 5 字段 cron：`分 时 日 月 周`，按本机本地时区。

一条计划可绑定多个账号：`targets=[{"profile_id": "acc_a"}, {"profile_id": "acc_b"}]`，
到点每个账号各产生一个任务（共享同一批次，任务中心折成一行）；`params` 是所有账号
共用的参数，某个账号需要不同值时写在该账号的 `targets[].params` 里，只覆盖它自己。

| 需求 | cron |
|---|---|
| 每 5 分钟 | `*/5 * * * *` |
| 每 2 小时第 10 分 | `10 */2 * * *` |
| 每天 09:30 | `30 9 * * *` |
| 每周一、三 09:30 | `30 9 * * 1,3` |
| 每月 1 号 08:00 | `0 8 1 * *` |

计划触发得到的是普通任务，排队/并发/超时约束与手动提交一致；`run_schedule_now`
可立即验证一次而不影响排期。

## 9. 最小可用示例

```python
from pathlib import Path

def execute(tab, params, context):
    url = str(params["url"])
    context.log(f"打开 {url}")
    if tab.get(url) is False:
        raise RuntimeError(f"页面打开失败: {url}")
    tab.wait.doc_loaded(timeout=30)
    context.check_cancelled()

    rows = tab.eles("css:table tbody tr", timeout=15)
    out = Path(context.download_dir) / "rows.csv"
    out.write_text("\n".join(r.text for r in rows), encoding="utf-8")
    context.add_file(out)
    context.log(f"导出 {len(rows)} 行")

    return {"success": True, "message": f"共 {len(rows)} 行", "data": {"count": len(rows)}}
```

## 10. 安全边界

- Workflow 是本地可信 Python 代码，不要引入来源不明的脚本
- 不要操作 Profile / 浏览器生命周期（启动、关闭、换端口都不允许）
- 不要在 Workflow 里读写 `workflows/`、`knowledge/` 以外的敏感路径
- 凭证（账号密码、token）不要硬编码在代码里，用参数传入或走登录态
