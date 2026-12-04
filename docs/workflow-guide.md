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
| `context.log(msg, level="INFO")` | 写任务日志，level 可为 `INFO` / `WARNING` / `ERROR` |
| `context.check_cancelled()` | 任务被取消时抛异常。**循环与长等待里必须定期调用** |
| `context.heartbeat(extend=None)` | 上报“仍在推进”，把超时死线往后推一个窗口。长任务每处理完一批调一次 |
| `context.download_dir` | 产物目录（Path），产物只能写这里 |
| `context.add_file(path)` | 登记产物，路径必须在 `download_dir` 内 |
| `context.screenshot(tab, name="screenshot")` | 保存截图，返回路径 |
| `context.params` / `context.task_id` / `context.profile_id` | 上下文信息 |

## 6. Tab 用法与常见坑

```python
tab.get(url)                      # 返回 False 表示加载失败，**不抛异常**
tab.ele("xpath://button", timeout=15)     # 找元素，超时抛异常
tab.eles("css:table tr")                  # 找多个
tab.wait.doc_loaded(timeout=30)           # 等文档加载
tab.wait.eles_loaded("xpath://table", timeout=30)
tab.run_js(script, as_expr=True)          # 必须 as_expr=True 才有返回值
tab.get_screenshot(path=...)
```

必须遵守：

1. **`tab.get(url)` 失败返回 False**，必须显式判断并 raise，否则失败会被当成成功。
2. **`run_js` 必须传 `as_expr=True`**，否则脚本被包成 `function(){}` 且没有 return，永远拿到 `None`。
3. **选择器**：优先 `id` / `name` / `data-*` / `aria-label` / 文字定位；禁止 `//div[3]/div[2]` 这类位置路径；哈希 class（`css-xxx`、`sc-xxx`、长随机串）不能全等匹配。
4. **iframe 里的元素**找不到时，先切 frame 再定位。
5. 弹窗、遮挡会让点击失败：点击前确认元素可见可点，必要时先滚动。
6. 同目录可以放 `helper.py` 等辅助模块，`from helper import xxx` 可用；不同 Workflow 的同名模块互不污染。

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
