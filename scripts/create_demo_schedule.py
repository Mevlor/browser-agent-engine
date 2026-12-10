"""给「完整示例」建一条计划：一次触发覆盖多个账号，公共参数共用、账号可单独覆盖。

用法（先启动引擎；若配置了访问令牌，用环境变量 BAE_TOKEN 传入）：

    python scripts/create_demo_schedule.py ^
        --profile acc_a --profile acc_b ^
        --cron "*/30 * * * *" ^
        --param title=定时冒烟 --param rows=2

    # 只看会提交什么，不真的创建
    python scripts/create_demo_schedule.py --profile acc_a --cron "0 9 * * *" --dry-run

可选：给某个账号单独覆盖参数（其余账号用 --param 的公共值）

    --profile-param acc_b.title=店铺B定时
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

DEFAULT_BASE = "http://127.0.0.1:9000"
DEFAULT_WORKFLOW = "examples/complete_demo"
DEFAULT_CRON = "*/30 * * * *"


def _parse_pairs(items: list[str] | None) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in items or []:
        key, _, value = item.partition("=")
        if not key or not _:
            raise SystemExit(f"参数格式应为 key=value，收到: {item}")
        result[key.strip()] = value.strip()
    return result


def _coerce(params: dict[str, str]) -> dict[str, Any]:
    """把命令行字符串转成 manifest 需要的类型（只处理常见几种）。"""
    out: dict[str, Any] = {}
    for key, raw in params.items():
        lowered = raw.lower()
        if lowered in ("true", "false"):
            out[key] = lowered == "true"
        elif raw.lstrip("-").isdigit():
            out[key] = int(raw)
        elif raw.startswith(("[", "{")):
            out[key] = json.loads(raw)
        else:
            out[key] = raw
    return out


def _post(base: str, path: str, payload: dict[str, Any], token: str) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        f"{base.rstrip('/')}{path}",
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    if token:
        request.add_header("X-Auth-Token", token)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise SystemExit(f"创建失败（HTTP {exc.code}）: {detail}") from exc


def main() -> int:
    parser = argparse.ArgumentParser(description="为完整示例批量创建计划任务")
    parser.add_argument("--base-url", default=os.environ.get("BAE_BASE_URL", DEFAULT_BASE))
    parser.add_argument("--workflow", default=DEFAULT_WORKFLOW)
    parser.add_argument("--cron", default=DEFAULT_CRON, help="5 字段 cron：分 时 日 月 周")
    parser.add_argument("--profile", action="append", required=True, help="可重复：每个 Profile 一条计划")
    parser.add_argument("--name", default="完整示例·定时", help="计划名称前缀")
    parser.add_argument("--param", action="append", help="全局参数 key=value，可重复")
    parser.add_argument(
        "--profile-param", action="append", help="按 Profile 覆盖参数，形如 acc_b.title=xxx"
    )
    parser.add_argument("--disabled", action="store_true", help="创建但先不启用")
    parser.add_argument("--dry-run", action="store_true", help="只打印将提交的内容")
    args = parser.parse_args()

    base_params = _coerce(_parse_pairs(args.param))
    overrides: dict[str, dict[str, str]] = {}
    for item in args.profile_param or []:
        head, _, rest = item.partition(".")
        key, _, value = rest.partition("=")
        if not head or not key:
            raise SystemExit(f"--profile-param 格式应为 profile.key=value，收到: {item}")
        overrides.setdefault(head, {})[key] = value

    token = os.environ.get("BAE_TOKEN", "").strip()

    # 一条计划绑定多个账号：公共参数放 params，账号差异放 targets[].params
    targets: list[dict[str, Any]] = []
    for profile_id in args.profile:
        override = _coerce(overrides.get(profile_id, {}))
        target: dict[str, Any] = {"profile_id": profile_id}
        if override:
            target["params"] = override
        targets.append(target)

    payload = {
        "name": args.name,
        "workflow_id": args.workflow,
        "targets": targets,
        "params": base_params,
        "mode": "cron",
        "cron": args.cron,
        "enabled": not args.disabled,
    }
    if args.dry_run:
        print(f"[dry-run] POST /api/schedules\n{json.dumps(payload, ensure_ascii=False, indent=2)}\n")
        return 0

    result = _post(args.base_url, "/api/schedules", payload, token)
    schedule = result.get("schedule") or {}
    print(
        f"[OK] 计划 {schedule.get('id')} 绑定 {len(targets)} 个账号 "
        f"cron={schedule.get('cron')} 下次 {schedule.get('next_run_at')}"
    )
    print("到点后任务会在「任务中心」出现（一行批次，展开看各账号），日志在「日志」页。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
