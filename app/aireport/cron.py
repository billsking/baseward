"""Minimal 5-field cron expressions evaluated in Asia/Shanghai.

Supported syntax per field: ``*``, ``n``, ``a-b``, ``*/n``, ``a-b/n`` and comma lists.
No seconds, no names, no @shortcuts. Day-of-month and day-of-week follow the classic
Vixie rule: when both are restricted, a day matches if either one matches.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app.clock import SHANGHAI

MAX_DAYS = 400
FIELD_NAMES = ("分钟", "小时", "日", "月", "周")


def _parse_field(text: str, label: str, low: int, high: int) -> tuple[frozenset[int], bool]:
    if not text:
        raise ValueError(f"{label}字段不能为空")
    values: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            raise ValueError(f"{label}字段含空项")
        step: int | None = None
        base = part
        if "/" in part:
            base, step_text = part.split("/", 1)
            if not step_text.isdigit() or int(step_text) == 0:
                raise ValueError(f"{label}字段步长必须为正整数：{part}")
            step = int(step_text)
        if base == "*":
            start, end = low, high
        elif "-" in base:
            head, tail = base.split("-", 1)
            if not head.isdigit() or not tail.isdigit():
                raise ValueError(f"{label}字段范围不合法：{part}")
            start, end = int(head), int(tail)
        else:
            if not base.isdigit():
                raise ValueError(f"{label}字段不是合法数字：{part}")
            start = int(base)
            end = high if step is not None else start
        if not (low <= start <= high and low <= end <= high and start <= end):
            raise ValueError(f"{label}字段超出范围 {low}-{high}：{part}")
        values.update(range(start, end + 1, step or 1))
    return frozenset(values), text.strip() == "*"


@dataclass(frozen=True)
class CronSchedule:
    minutes: frozenset[int]
    hours: frozenset[int]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]
    dom_wildcard: bool
    dow_wildcard: bool
    expression: str

    def _day_matches(self, day: date) -> bool:
        dom_match = day.day in self.days
        dow_match = ((day.weekday() + 1) % 7) in self.weekdays
        if self.dom_wildcard and self.dow_wildcard:
            return True
        if self.dom_wildcard:
            return dow_match
        if self.dow_wildcard:
            return dom_match
        return dom_match or dow_match

    def next_fire(self, after: datetime) -> datetime | None:
        """First matching minute strictly after ``after``; None when nothing fires within a year."""
        local_after = (
            after.astimezone(SHANGHAI) if after.tzinfo is not None else after.replace(tzinfo=SHANGHAI)
        )
        start = (local_after + timedelta(minutes=1)).replace(second=0, microsecond=0)
        for offset in range(MAX_DAYS + 1):
            day = start.date() + timedelta(days=offset)
            if day.month not in self.months or not self._day_matches(day):
                continue
            for hour in sorted(self.hours):
                if offset == 0 and hour < start.hour:
                    continue
                for minute in sorted(self.minutes):
                    if offset == 0 and hour == start.hour and minute < start.minute:
                        continue
                    return datetime(
                        day.year, day.month, day.day, hour, minute, tzinfo=SHANGHAI
                    )
        return None


def parse_cron(expression: str) -> CronSchedule:
    """Parse a standard 5-field expression; ValueError on any invalid field."""
    fields = (expression or "").split()
    if len(fields) != 5:
        raise ValueError("Cron 表达式必须是 5 段：分 时 日 月 周")
    minute, hour, day, month, weekday = (
        _parse_field(fields[0], FIELD_NAMES[0], 0, 59),
        _parse_field(fields[1], FIELD_NAMES[1], 0, 23),
        _parse_field(fields[2], FIELD_NAMES[2], 1, 31),
        _parse_field(fields[3], FIELD_NAMES[3], 1, 12),
        _parse_field(fields[4], FIELD_NAMES[4], 0, 7),
    )
    minutes, _ = minute
    hours, _ = hour
    days, dom_wildcard = day
    months, _ = month
    weekdays, dow_wildcard = weekday
    # 0 and 7 both mean Sunday.
    normalized = frozenset(0 if value == 7 else value for value in weekdays)
    return CronSchedule(
        minutes=minutes,
        hours=hours,
        days=days,
        months=months,
        weekdays=normalized,
        dom_wildcard=dom_wildcard,
        dow_wildcard=dow_wildcard,
        expression=" ".join(fields),
    )