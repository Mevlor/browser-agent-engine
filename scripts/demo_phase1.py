#!/usr/bin/env python
"""阶段一验收演示：两个独立 Profile 的启动、连接、Workflow 复用与关闭。

用法：
  python scripts/demo_phase1.py                 # 跑完自动关闭浏览器
  python scripts/demo_phase1.py --keep          # 保留浏览器，方便人工查看
  python scripts/demo_phase1.py --url https://example.com

验证点：
  1. 初始化时没有任何浏览器被预启动；
  2. 两个 Profile 并发启动，端口/用户数据目录/进程互相独立；
  3. 同一份 Workflow 代码不加修改即可在两个 Profile 上运行；
  4. 不同 Profile 可并发执行任务；
  5. 关闭浏览器后用户数据目录仍保留。
"""

from __future__ import annotations

import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cli_common import bootstrap, print_status_table  # noqa: E402

from app.executor.drission_executor import DrissionExecutor  # noqa: E402
from app.managers.profile_manager import ProfileManager  # noqa: E402
from app.models.profile import ProfileStatus  # noqa: E402

PROFILE_IDS = ("account_a", "account_b")


def sample_workflow(tab, params, context):
    """示例 Workflow：打开页面并读取标题。

    同一个函数会被两个 Profile 分别调用，代码零改动。
    """
    url = params["url"]
    context.log(f"[{context.profile_id}] 打开 {url}")
    tab.get(url)
    if params.get("hold_seconds"):
        time.sleep(float(params["hold_seconds"]))
    context.check_cancelled()
    heading = ""
    try:
        # 显式 1 秒超时：DrissionPage 元素查找默认要等 10 秒，Workflow 应自己控制
        heading = tab.ele("css:h1", timeout=1).text or ""
    except Exception:
        heading = ""
    return {
        "success": True,
        "profile": context.profile_id,
        "task_id": context.task_id,
        "url": tab.url,
        "title": tab.title,
        "heading": heading,
    }


def step(title: str) -> None:
    print()
    print(f"== {title} " + "=" * max(0, 60 - len(title)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="阶段一验收演示")
    parser.add_argument("--url", default="https://example.com", help="打开的页面")
    parser.add_argument("--keep", action="store_true", help="结束后保留浏览器")
    args = parser.parse_args(argv)

    settings = bootstrap()
    pm = ProfileManager(settings)
    executor = DrissionExecutor(pm, settings)
    failures: list[str] = []

    try:
        step("1. 初始化状态：不应有任何浏览器被预启动")
        print_status_table(pm)
        for pid in PROFILE_IDS:
            if pm.get_profile_status(pid).status != ProfileStatus.STOPPED:
                failures.append(f"{pid} 在启动前不是 STOPPED")

        step("2. 并发启动两个 Profile")
        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(pm.start_profile, PROFILE_IDS))
        elapsed = time.perf_counter() - t0
        for st in statuses:
            print(f"{st.profile_id}: {st.status.value} port={st.port} pid={st.pid} dir={st.user_data_path}")
        print(f"耗时 {elapsed:.2f}s")

        ports = {st.port for st in statuses}
        dirs = {str(Path(st.user_data_path).resolve()).lower() for st in statuses}
        pids = {st.pid for st in statuses}
        if len(ports) != 2:
            failures.append("两个 Profile 端口不独立")
        if len(dirs) != 2:
            failures.append("两个 Profile 用户数据目录不独立")
        if len(pids) != 2:
            failures.append("两个 Profile 进程不独立")
        for st in statuses:
            if not Path(st.user_data_path).is_dir():
                failures.append(f"{st.profile_id} 用户数据目录不存在")

        step("3. 重复启动同一 Profile（应复用，不重复拉起进程）")
        again = pm.start_profile("account_a")
        print(f"account_a 再次 start -> {again.status.value} pid={again.pid}")
        if again.pid != statuses[0].pid:
            failures.append("重复启动导致进程变化")

        step("4. 分别打开页面")
        for pid in PROFILE_IDS:
            page = pm.open_url(pid, args.url)
            print(f"{pid}: {page['url']} | {page['title']}")

        step("5. 同一 Workflow 在两个 Profile 上复用")
        for pid in PROFILE_IDS:
            ctx = executor.create_context(f"demo_single_{pid}", pid, {"url": args.url}, "demo/sample")
            result = executor.execute(pid, sample_workflow, {"url": args.url}, context=ctx, workflow_id="demo/sample")
            print(f"{pid}: success={result.get('success')} profile={result.get('profile')} title={result.get('title')}")

        step("6. 不同 Profile 并发执行任务")
        t0 = time.perf_counter()

        def run(pid: str):
            ctx = executor.create_context(f"demo_parallel_{pid}", pid, {"url": args.url}, "demo/sample")
            return executor.execute(
                pid, sample_workflow, {"url": args.url, "hold_seconds": 1.5}, context=ctx, workflow_id="demo/sample"
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(run, PROFILE_IDS))
        elapsed = time.perf_counter() - t0
        for r in results:
            print(f"{r['profile']}: success={r['success']} task={r['task_id']}")
        print(f"两个任务并发耗时 {elapsed:.2f}s（串行应约 5s 以上）")
        if elapsed > 4.5:
            failures.append(f"并发执行耗时异常: {elapsed:.2f}s")

        step("7. 最终状态")
        print_status_table(pm)
    finally:
        if not args.keep:
            step("8. 关闭浏览器（保留用户数据目录）")
            for pid in PROFILE_IDS:
                try:
                    st = pm.stop_profile(pid)
                    print(f"{pid}: {st.status.value} dir_exists={Path(st.user_data_path).is_dir()}")
                except Exception as exc:
                    print(f"{pid}: 关闭失败 {exc}")
            pm.shutdown(close_browsers=False)
        else:
            print("\n保留浏览器运行，可用 scripts/stop.py 关闭")

    print()
    if failures:
        print("验收失败:")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("阶段一演示全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
