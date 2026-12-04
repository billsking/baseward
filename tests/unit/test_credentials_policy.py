"""Credential-origin write policy and manual TTL unit conversion."""

import pytest

from app.credentials.service import is_agent_issued, ttl_hours_from
from app.errors import ValidationError


def test_agent_issued_marker_matches_auto_credentials_only() -> None:
    assert is_agent_issued("mcp:gw_abcdefghij")
    assert not is_agent_issued("admin")
    assert not is_agent_issued("mcp:alice")
    assert not is_agent_issued("")


@pytest.mark.parametrize(
    ("value", "unit", "hours"),
    [
        (8, "hours", 8),
        (1, "days", 24),
        (2, "weeks", 336),
        (1, "months", 720),
        (1, " Days ", 24),
    ],
)
def test_manual_ttl_units_convert_to_hours(value: int, unit: str, hours: int) -> None:
    assert ttl_hours_from(value, unit) == hours


def test_manual_ttl_rejects_unknown_unit_and_non_positive_value() -> None:
    with pytest.raises(ValidationError):
        ttl_hours_from(1, "years")
    with pytest.raises(ValidationError):
        ttl_hours_from(0, "days")
    with pytest.raises(ValidationError):
        ttl_hours_from(-1, "hours")
    with pytest.raises(ValidationError):
        ttl_hours_from("abc", "hours")  # type: ignore[arg-type]