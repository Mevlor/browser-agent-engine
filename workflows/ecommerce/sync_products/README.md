# 商品同步（ecommerce/sync_products）

示例 Workflow：读取商品列表页，生成同步清单 JSON。默认 `dry_run=true`，只读不写。

## 参数

| 参数 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `url` | string | 是 | - | 商品列表页地址 |
| `item_selector` | string | 否 | `li` | 商品条目 CSS 选择器 |
| `dry_run` | boolean | 否 | `true` | true 仅生成清单；false 表示执行真实写入 |

## 行为

1. 打开 `url` 并等待文档加载；
2. 按 `item_selector` 抓取条目文本；
3. 写入 `downloads/<task_id>/products_sync.json`；
4. `dry_run=false` 时只记录告警日志，不执行任何真实写操作（示例有意留空，避免误改生产数据）。

## 调用示例

```python
result = executor.execute(
    "account_b",
    "ecommerce/sync_products",
    {"url": "https://example.com/products", "item_selector": "li", "dry_run": True},
)
```

## 改造提示

真实同步一般包含：登录检查 → 获取后台商品列表 → 与本地数据比对 → 调用新增/更新接口 → 记录差异。
建议保留 `dry_run` 开关，先用只读模式验证选择器与字段映射，再切换到真实写入。
