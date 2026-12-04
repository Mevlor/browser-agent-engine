"""5 字段 cron 解析与「下一次触发时间」计算（本地时间，无外部依赖）。

支持：`*`、`*/n`、`a`、`a,b,c`、`a-b`、`a-b/n`；字段顺序为 分 时 日 月 周，
周取值 0/7=周日、1=周一。日与周同时受限时按标准 cron 语义取「或」。
无依赖是有意为之：fork 出来的机器更新只需 git pull，不必再装包。
"""

from __future__ import annotations

from datetime import datetime, timedelta

_FIELD_RANGES = {
    "minute": (0, 59),
    "hour": (0, 23),
    "day": (1, 31),
    "month": (1, 12),
    "weekday": (0, 6),
}


class CronError(ValueError):
    """cron 表达式非法或不可满足。"""


def _parse_field(text: str, name: str) -> set[int]:
    lo, hi = _FIELD_RANGES[name]
    values: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            raise CronError(f"「{name}」字段为空")
        step = 1
        if "/" in part:
            part, step_text = part.split("/", 1)
            if not step_text.isdigit() or int(step_text) < 1:
                raise CronError(f"「{name}」步长非法: {text}")
            step = int(step_text)
        if part == "*":
            start, end = lo, hi
        elif "-" in part:
            a, b = part.split("-", 1)
            if not (a.isdigit() and b.isdigit()):
                raise CronError(f"「{name}」区间非法: {text}")
            start, end = int(a), int(b)
        elif part.isdigit():
            value = int(part)
            if name == "weekday" and value == 7:
                value = 0
            start = end = value
        else:
            raise CronError(f"「{name}」取值非法: {text}")
        if not (lo <= start <= end <= hi):
            raise CronError(f"「{name}」超出范围 {lo}-{hi}: {text}")
        values.update(range(start, end + 1, step))
    return values


def parse_cron(expr: str) -> tuple[set[int], set[int], set[int], set[int], set[int]]:
    fields = (expr or "").split()
    if len(fields) != 5:
        raise CronError(f"cron 需要 5 个字段（分 时 日 月 周）: {expr!r}")
    minute, hour, day, month, weekday = (
        _parse_field(fields[0], "minute"),
        _parse_field(fields[1], "hour"),
        _parse_field(fields[2], "day"),
        _parse_field(fields[3], "month"),
        _parse_field(fields[4], "weekday"),
    )
    return minute, hour, day, month, weekday


def _day_matches(current: datetime, days: set[int], weekdays: set[int]) -> bool:
    dom_ok = current.day in days
    dow_ok = ((current.weekday() + 1) % 7) in weekdays  # Python 周一=0 -> cron 周日=0
    dom_all = len(days) == 31
    dow_all = len(weekdays) == 7
    if dom_all and dow_all:
        return True
    if dom_all:
        return dow_ok
    if dow_all:
        return dom_ok
    return dom_ok or dow_ok


def next_cron_time(expr: str, base: datetime | None = None) -> datetime:
    """严格晚于 base 的下一次触发时间（base 按本地时区理解，返回同口径 naive）。"""
    minutes, hours, days, months, weekdays = parse_cron(expr)
    current = (base or datetime.now()).replace(second=0, microsecond=0) + timedelta(minutes=1)
    # 最多向后找 4 年：任意可满足的表达式都能命中（含 2 月 29 日）
    limit = 4 * 366 * 24 * 60
    year_cap = current.year + 4
    for _ in range(limit):
        if current.year > year_cap:
            break
        if current.month not in months:
            year, month = (current.year + 1, 1) if current.month == 12 else (current.year, current.month + 1)
            current = datetime(year, month, 1, 0, 0)
            continue
        if not _day_matches(current, days, weekdays):
            current = (current + timedelta(days=1)).replace(hour=0, minute=0)
            continue
        if current.hour not in hours:
            current = (current + timedelta(hours=1)).replace(minute=0)
            continue
        if current.minute not in minutes:
            current += timedelta(minutes=1)
            continue
        return current
    raise CronError(f"4 年内找不到下次触发时间，表达式可能不可满足: {expr}")


def describe_cron(expr: str) -> str:
    """给常见模式一句人话描述；不认识的返回原文。"""
    parts = (expr or "").split()
    if len(parts) != 5:
        return expr
    minute, hour, dom, month, dow = parts

    def _n(text: str) -> int | None:
        return int(text) if text.isdigit() else None

    m, h = _n(minute), _n(hour)
    if minute.startswith("*/") and hour == dom == month == dow == "*":
        return f"每 {minute[2:]} 分钟"
    if minute.isdigit() and hour.startswith("*/") and dom == month == dow == "*":
        return f"每 {hour[2:]} 小时第 {m} 分"
    if m is not None and h is not None and dom == "*" and month == "*":
        if dow == "*":
            return f"每天 {h:02d}:{m:02d}"
        names = ["日", "一", "二", "三", "四", "五", "六"]
        try:
            days = "、".join(f"周{names[int(d) % 7]}" for d in dow.split(","))
        except (ValueError, IndexError):
            return expr
        return f"{days} {h:02d}:{m:02d}"
    if m is not None and h is not None and dom == "*" and month.isdigit() and dow == "*":
        return f"{month} 月每天 {h:02d}:{m:02d}"
    return expr
