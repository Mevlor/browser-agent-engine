# 百度搜索（web/search_baidu）

Workflow：打开百度首页，输入关键词搜索，返回结果标题与链接。

## 参数

| 参数 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `keyword` | string | 是 | - | 要搜索的关键词 |
| `home_url` | string | 否 | `https://www.baidu.com` | 百度首页地址 |
| `max_results` | integer | 否 | `10` | 最多返回的结果条数 |
| `save_csv` | boolean | 否 | `false` | `true` 则将结果写入 CSV 并登记为产物 |

## 行为

1. 打开百度首页并等待文档加载；
2. 定位搜索框 `#kw`，输入关键词；
3. 点击搜索按钮 `#su`，等待结果容器出现；
4. 读取 `#content_left h3 a` 中的标题与链接（去重），最多 `max_results` 条；
5. 若 `save_csv=true`，写入 `downloads/<task_id>/baidu_<keyword>.csv`（UTF-8 BOM），并通过 `context.add_file()` 登记。

## 调用示例

提交任务（MCP 工具 `submit_task`）：

```
workflow: web/search_baidu
profile: <你的 Profile ID>
params: { "keyword": "商汤科技", "max_results": 10, "save_csv": true }
```

## 说明

- 选择器针对百度 PC 版（`#kw` / `#su` / `#content_left h3 a`）设计；若百度改版导致定位失败，调整 `workflow.py` 中的三个选择器常量即可。
- 返回 `data.results` 为 `[{title, url}, ...]`。
