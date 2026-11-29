"""商品同步示例 Workflow。

契约：execute(tab, params, context) -> dict
演示布尔参数、默认值、产物登记与 dry_run 语义。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path


def execute(tab, params, context):
    url = params["url"]
    selector = params.get("item_selector") or "li"
    dry_run = bool(params.get("dry_run", True))

    context.log(f"打开商品列表: {url}（dry_run={dry_run}）")
    # get() 加载失败返回 False 而不抛异常，必须显式判断
    if tab.get(url) is False:
        raise RuntimeError(f"商品页打开失败（域名无法解析、连接被拒绝或证书错误）: {url}")
    tab.wait.doc_loaded(timeout=30)
    context.check_cancelled()

    try:
        elements = tab.eles(f"css:{selector}", timeout=15)
    except Exception as exc:
        raise RuntimeError(f"未找到商品条目（选择器 {selector}）: {exc}") from exc

    items: list[str] = []
    for element in elements:
        text = (element.text or "").strip().replace("\n", " ")
        if text:
            items.append(text)

    if not items:
        raise RuntimeError(f"选择器 {selector} 未匹配到任何商品文本")

    report = {
        "url": tab.url,
        "selector": selector,
        "dry_run": dry_run,
        "count": len(items),
        "items": items,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
    output = Path(context.download_dir) / "products_sync.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    context.add_file(output)

    if dry_run:
        context.log(f"dry_run 模式：仅生成清单，共 {len(items)} 个商品")
    else:
        # 真实场景在这里调用后台接口写入；示例只记录日志，避免误操作
        context.log(f"非 dry_run：应向业务系统写入 {len(items)} 个商品（示例未实现）", "WARNING")

    return {
        "success": True,
        "message": f"{'预演' if dry_run else '同步'}完成，共 {len(items)} 个商品",
        "data": {"count": len(items), "dry_run": dry_run, "items": items[:20], "file": output.name},
        "files": [str(output)],
    }
