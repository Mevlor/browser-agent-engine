"""订单导出示例 Workflow。

契约：execute(tab, params, context) -> dict
- 只使用传入的 tab，不接触 Profile / 浏览器生命周期；
- 产物写入 context.download_dir，并通过 context.add_file() 登记。
"""

from __future__ import annotations

import csv
from datetime import date, datetime
from pathlib import Path

DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S")
DATE_HEADER_HINTS = ("日期", "时间", "date", "time")


def _parse_date(value: str) -> date | None:
    text = (value or "").strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _find_date_column(headers: list[str]) -> int | None:
    for index, title in enumerate(headers):
        lowered = title.lower()
        if any(hint in lowered for hint in DATE_HEADER_HINTS):
            return index
    return None


def execute(tab, params, context):
    url = params["url"]
    start = date.fromisoformat(params["start_date"])
    end = date.fromisoformat(params["end_date"])
    selector = params.get("table_selector") or "table"
    max_rows = int(params.get("max_rows") or 1000)

    if start > end:
        raise ValueError(f"start_date({start}) 不能晚于 end_date({end})")

    context.log(f"打开订单页: {url}")
    # get() 加载失败返回 False 而不抛异常，必须显式判断
    if tab.get(url) is False:
        raise RuntimeError(f"订单页打开失败（域名无法解析、连接被拒绝或证书错误）: {url}")
    tab.wait.doc_loaded(timeout=30)
    context.check_cancelled()

    try:
        table = tab.ele(f"css:{selector}", timeout=15)
    except Exception as exc:
        raise RuntimeError(f"未找到订单表格（选择器 {selector}）: {exc}") from exc

    headers = [th.text.strip() for th in table.eles("css:th")]
    body_rows = table.eles("css:tbody tr") or table.eles("css:tr")
    rows: list[list[str]] = []
    for tr in body_rows:
        cells = [td.text.strip() for td in tr.eles("css:td")]
        if cells:
            rows.append(cells)

    date_column = _find_date_column(headers)
    filtered = rows
    if date_column is not None and rows:
        parsed = [_parse_date(row[date_column]) if date_column < len(row) else None for row in rows]
        valid = [d for d in parsed if d is not None]
        if len(valid) >= len(rows) / 2:
            filtered = [
                row for row, d in zip(rows, parsed, strict=False) if d is not None and start <= d <= end
            ]
            context.log(f"按「{headers[date_column]}」过滤: {len(rows)} -> {len(filtered)} 行")
        else:
            context.log(f"列「{headers[date_column]}」日期解析率过低，改为导出全部行", "WARNING")

    if len(filtered) > max_rows:
        context.log(f"超过 max_rows={max_rows}，截断导出", "WARNING")
        filtered = filtered[:max_rows]

    output = Path(context.download_dir) / f"orders_{start}_{end}.csv"
    with output.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        if headers:
            writer.writerow(headers)
        writer.writerows(filtered)
    context.add_file(output)
    context.log(f"导出 {len(filtered)} 行 -> {output.name}")

    return {
        "success": True,
        "message": f"导出 {len(filtered)} 行订单",
        "data": {
            "rows": len(filtered),
            "total_rows": len(rows),
            "headers": headers,
            "start_date": str(start),
            "end_date": str(end),
            "file": output.name,
        },
        "files": [str(output)],
    }
