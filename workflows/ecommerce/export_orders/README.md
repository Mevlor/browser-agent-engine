# 订单导出（ecommerce/export_orders）

示例 Workflow：打开订单列表页，把表格按日期范围导出为 CSV。

## 参数

| 参数 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `url` | string | 是 | - | 订单列表页地址 |
| `start_date` | string | 是 | - | 开始日期 `YYYY-MM-DD` |
| `end_date` | string | 是 | - | 结束日期 `YYYY-MM-DD` |
| `table_selector` | string | 否 | `table` | 订单表格 CSS 选择器 |
| `max_rows` | integer | 否 | `1000` | 最多导出行数 |

## 行为

1. 打开 `url` 并等待文档加载；
2. 读取表格表头与数据行；
3. 若表头包含「日期 / 时间 / date / time」且该列可解析为日期，按 `[start_date, end_date]` 过滤（解析率不足一半时导出全部并在日志中告警）；
4. 写入 `downloads/<task_id>/orders_<start>_<end>.csv`（UTF-8 BOM，Excel 可直接打开）；
5. 通过 `context.add_file()` 登记产物，返回值中带 `files`。

## 调用示例

```python
from app.core.config import load_settings
from app.managers.profile_manager import ProfileManager
from app.managers.workflow_registry import WorkflowRegistry
from app.executor.drission_executor import DrissionExecutor

settings = load_settings()
pm = ProfileManager(settings)
registry = WorkflowRegistry(settings)
executor = DrissionExecutor(pm, settings, registry=registry)

result = executor.execute(
    "account_a",
    "ecommerce/export_orders",
    {"url": "https://example.com/orders", "start_date": "2026-11-01", "end_date": "2026-11-30"},
)
```

## 改造提示

真实站点通常需要：登录态检查、分页循环、导出按钮点击、异步下载等待。
把站点专属的选择器与翻页逻辑写在 `execute()` 内部即可，不要在这里操作 Profile 或启动浏览器。
