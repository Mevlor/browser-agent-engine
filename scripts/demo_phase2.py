#!/usr/bin/env python
"""阶段二验收演示：Workflow Registry + 示例 Workflow 真实执行。

用法：
  python scripts/demo_phase2.py
  python scripts/demo_phase2.py --keep     # 保留浏览器

流程：
  1. 扫描 workflows/，打印 Workflow 清单与参数定义；
  2. manifest 校验；
  3. 启动本地模拟页面（订单表格 / 商品列表）；
  4. 同一个 ecommerce/export_orders 在 account_a、account_b 上并发执行；
  5. ecommerce/sync_products 执行（dry_run）；
  6. 展示参数校验失败时的报错；
  7. 校验产物文件，关闭浏览器。
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cli_common import bootstrap  # noqa: E402

from app.executor.drission_executor import DrissionExecutor  # noqa: E402
from app.managers.profile_manager import ProfileManager  # noqa: E402
from app.managers.workflow_registry import WorkflowRegistry  # noqa: E402

ORDERS_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>订单管理</title></head><body>
<h1>订单列表</h1>
<table>
  <thead><tr><th>日期</th><th>订单号</th><th>金额</th></tr></thead>
  <tbody>
    <tr><td>2026-11-25</td><td>ORD-1001</td><td>99.00</td></tr>
    <tr><td>2026-11-26</td><td>ORD-1002</td><td>128.50</td></tr>
    <tr><td>2026-11-27</td><td>ORD-1003</td><td>56.80</td></tr>
    <tr><td>2026-11-28</td><td>ORD-1004</td><td>310.00</td></tr>
  </tbody>
</table>
</body></html>"""

PRODUCTS_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>商品管理</title></head><body>
<h1>商品列表</h1>
<ul>
  <li>极简马克杯 - 39.00</li>
  <li>极简帆布袋 - 59.00</li>
  <li>极简笔记本 - 29.00</li>
</ul>
</body></html>"""


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = PRODUCTS_HTML if self.path.startswith("/products") else ORDERS_HTML
        payload = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


def step(title: str) -> None:
    print()
    print(f"== {title} " + "=" * max(0, 58 - len(title)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="阶段二验收演示")
    parser.add_argument("--keep", action="store_true", help="结束后保留浏览器")
    args = parser.parse_args(argv)

    settings = bootstrap()
    pm = ProfileManager(settings)
    registry = WorkflowRegistry(settings)
    executor = DrissionExecutor(pm, settings, registry=registry)
    failures: list[str] = []

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    try:
        step("1. 扫描 Workflow")
        workflows = registry.list_workflows()
        for info in workflows:
            flags = "OK" if info.valid else f"INVALID({info.error})"
            print(f"{info.id}@{info.version}  [{info.category}]  enabled={info.enabled}  {flags}")
            for name, spec in info.params.items():
                mark = "必填" if spec.required else f"默认={spec.default!r}"
                print(f"    - {name}: {spec.type} ({mark})")
        if not workflows:
            failures.append("未扫描到任何 Workflow")
        if registry.list_errors():
            print("扫描告警:", registry.list_errors())

        step("2. 校验 Workflow 定义")
        for info in workflows:
            result = registry.validate_workflow(info.id, info.version)
            print(f"{info.id}@{info.version}: valid={result.valid} errors={result.errors}")
            if not result.valid:
                failures.append(f"{info.id} 校验失败")

        step("3. 参数校验失败示例（缺少 end_date）")
        try:
            registry.validate_params(
                "ecommerce/export_orders", {"url": f"{base}/orders", "start_date": "2026-11-26"}
            )
            failures.append("参数校验未拦截缺失字段")
        except Exception as exc:
            print(f"已拦截: {exc}")

        step("4. 同一 Workflow 在两个 Profile 上并发执行")
        targets = ["account_a", "account_b"]

        def run_export(profile_id: str):
            return executor.execute(
                profile_id,
                "ecommerce/export_orders",
                {
                    "url": f"{base}/orders",
                    "start_date": "2026-11-26",
                    "end_date": "2026-11-27",
                },
                workflow_id="ecommerce/export_orders",
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(run_export, targets))
        for profile_id, result in zip(targets, results, strict=False):
            print(f"{profile_id}: success={result['success']} 行数={result['data']['rows']} 文件={result['data']['file']}")

        step("5. sync_products（dry_run）")
        sync_result = executor.execute(
            "account_a",
            "ecommerce/sync_products",
            {"url": f"{base}/products", "item_selector": "li", "dry_run": True},
        )
        print(f"success={sync_result['success']} 商品数={sync_result['data']['count']} 文件={sync_result['data']['file']}")

        step("6. 产物检查")
        for result in results:
            path = Path(result["files"][0])
            lines = path.read_text(encoding="utf-8-sig").strip().splitlines()
            print(f"{path.name}: {len(lines) - 1} 行数据, 表头={lines[0]}")
            print("   ", lines[1] if len(lines) > 1 else "(空)")
            if len(lines) - 1 != 2:
                failures.append(f"{path.name} 行数应为 2，实际 {len(lines) - 1}")
        sync_path = Path(sync_result["files"][0])
        payload = json.loads(sync_path.read_text(encoding="utf-8"))
        print(f"{sync_path.name}: count={payload['count']} dry_run={payload['dry_run']}")
        if payload["count"] != 3:
            failures.append(f"商品数量应为 3，实际 {payload['count']}")
    finally:
        if not args.keep:
            step("7. 关闭浏览器")
            for profile_id in ("account_a", "account_b"):
                try:
                    print(f"{profile_id}: {pm.stop_profile(profile_id).status.value}")
                except Exception as exc:
                    print(f"{profile_id}: {exc}")
            pm.shutdown(close_browsers=False)
        server.shutdown()
        server.server_close()

    print()
    if failures:
        print("验收失败:")
        for item in failures:
            print(f"  - {item}")
        return 1
    print("阶段二演示全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
