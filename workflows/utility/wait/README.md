# 等待与健康检查（utility/wait）

调试用 Workflow：打开页面（可选）后等待指定秒数，等待期间每 0.2 秒检查一次取消状态。

## 参数

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `seconds` | integer | 是 | 等待秒数 |
| `url` | string | 否 | 先打开该页面再等待 |

## 用途

- 验证调度器的**超时**：`timeout=2` + `seconds=30` → 任务应进入 `TIMEOUT`；
- 验证**取消**：运行中调用 `cancel_task` → 应进入 `CANCELLED`；
- 验证**同 Profile 排队**：连续提交两个 `seconds=3` 的任务，第二个应保持 `QUEUED`。

## 示例

```python
task = scheduler.submit("account_a", "utility/wait", {"seconds": 30}, timeout=2)
```
