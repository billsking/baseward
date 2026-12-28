"""Minimal 5-field cron expressions evaluated in Asia/Shanghai.

Supported syntax per field: ``*``, ``n``, ``a-b``, ``*/n``, ``a-b/n`` and comma lists.
No seconds, no names, no @shortcuts. Day-of-month and day-of-week follow the classic
Vixie rule: when both are restricted, a day matches if either one matches.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app.clock import SHANGHAI
from app.i18n import t

MAX_DAYS = 400
FIELD_NAMES = ("分钟", "小时", "日", "月", "周")  # Default zh labels kept for compatibility
FIELD_NAME_KEYS = ("cron.field.minute", "cron.field.hour", "cron.field.day", "cron.field.month", "cron.field.week")


def _parse_field(text: str, label: str, low: int, high: int) -> tuple[frozenset[int], bool]:
    if not text:
        raise ValueError(t("error.cron.field_empty", field=label))
    values: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            raise ValueError(t("error.cron.field_empty_item", field=label))
        step: int | None = None
        base = part
        if "/" in part:
            base, step_text = part.split("/", 1)
            if not step_text.isdigit() or int(step_text) == 0:
                raise ValueError(t("error.cron.field_step_invalid", field=label, part=part))
            step = int(step_text)
        if base == "*":
            start, end = low, high
        elif "-" in base:
            head, tail = base.split("-", 1)
            if not head.isdigit() or not tail.isdigit():
                raise ValueError(t("error.cron.field_range_invalid", field=label, part=part))
            start, end = int(head), int(tail)
        else:
            if not base.isdigit():
                raise ValueError(t("error.cron.field_not_number", field=label, part=part))
            start = int(base)
            end = high if step is not None else start
        if not (low <= start <= high and low <= end <= high and start <= end):
            raise ValueError(t("error.cron.field_out_of_range", field=label, low=low, high=high, part=part))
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
        raise ValueError(t("error.cron.invalid_length"))
    minute, hour, day, month, weekday = (
        _parse_field(fields[0], t(FIELD_NAME_KEYS[0]), 0, 59),
        _parse_field(fields[1], t(FIELD_NAME_KEYS[1]), 0, 23),
        _parse_field(fields[2], t(FIELD_NAME_KEYS[2]), 1, 31),
        _parse_field(fields[3], t(FIELD_NAME_KEYS[3]), 1, 12),
        _parse_field(fields[4], t(FIELD_NAME_KEYS[4]), 0, 7),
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