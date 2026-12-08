"""Cron expression parsing and next-fire computation for AI reports."""

from __future__ import annotations

from datetime import datetime

import pytest

from app.aireport.cron import parse_cron
from app.clock import SHANGHAI


def local(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=SHANGHAI)


def test_every_fifteen_minutes() -> None:
    schedule = parse_cron("*/15 * * * *")
    assert schedule.next_fire(local(2026, 12, 8, 10, 7)) == local(2026, 12, 8, 10, 15)
    assert schedule.next_fire(local(2026, 12, 8, 10, 45)) == local(2026, 12, 8, 11, 0)


def test_daily_at_nine() -> None:
    schedule = parse_cron("0 9 * * *")
    assert schedule.next_fire(local(2026, 12, 8, 8, 59)) == local(2026, 12, 8, 9, 0)
    assert schedule.next_fire(local(2026, 12, 8, 9, 0)) == local(2026, 12, 9, 9, 0)


def test_first_of_month() -> None:
    schedule = parse_cron("0 0 1 * *")
    assert schedule.next_fire(local(2026, 12, 8)) == local(2027, 1, 1, 0, 0)


def test_day_of_month_or_weekday() -> None:
    schedule = parse_cron("0 0 1 * 1")
    # 2026-12-08 is Tuesday; the next match is Monday 2026-12-14 (day-of-month OR weekday).
    assert schedule.next_fire(local(2026, 12, 8)) == local(2026, 12, 14, 0, 0)


def test_sunday_seven_is_normalized() -> None:
    schedule = parse_cron("0 12 * * 7")
    assert schedule.next_fire(local(2026, 12, 8)) == local(2026, 12, 13, 12, 0)


def test_step_from_value() -> None:
    schedule = parse_cron("5/20 * * * *")
    assert schedule.next_fire(local(2026, 12, 8, 10, 6)) == local(2026, 12, 8, 10, 25)


def test_never_fires_returns_none() -> None:
    schedule = parse_cron("0 0 30 2 *")
    assert schedule.next_fire(local(2026, 1, 1)) is None


@pytest.mark.parametrize(
    "expression",
    [
        "",
        "* * *",
        "* * * * * *",
        "60 * * * *",
        "* 24 * * *",
        "*/0 * * * *",
        "5-1 * * * *",
        "a * * * *",
        "* * 0 * *",
        "* * * 13 *",
        "* * * * 8",
        "1,,2 * * * *",
    ],
)
def test_invalid_expressions(expression: str) -> None:
    with pytest.raises(ValueError):
        parse_cron(expression)