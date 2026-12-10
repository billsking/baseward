"""Credential origin policy plus short/long kind, account-name and lifetime validation."""

from types import SimpleNamespace

import pytest

from app.credentials.service import (
    _resolve_mask_mode,
    _validate_kind,
    _validate_long_account,
    _validate_ttl_days,
    is_agent_issued,
)
from app.errors import ValidationError
from app.masking.rules import MASK_MODE_INHERIT, MASK_MODE_OFF


def test_mask_mode_defaults_to_inherit() -> None:
    settings = SimpleNamespace(allow_unmasked_export=False)
    assert _resolve_mask_mode(False, settings) == MASK_MODE_INHERIT


def test_admin_can_request_plaintext_when_global_switch_is_on() -> None:
    settings = SimpleNamespace(allow_unmasked_export=True)
    assert _resolve_mask_mode(True, settings) == MASK_MODE_OFF


def test_plaintext_requires_the_global_switch() -> None:
    settings = SimpleNamespace(allow_unmasked_export=False)
    with pytest.raises(ValidationError):
        _resolve_mask_mode(True, settings)


def test_agent_plaintext_requires_the_token_capability() -> None:
    settings = SimpleNamespace(allow_unmasked_export=True)
    with pytest.raises(ValidationError):
        _resolve_mask_mode(True, settings, SimpleNamespace(allow_unmasked_export=0))
    assert (
        _resolve_mask_mode(True, settings, SimpleNamespace(allow_unmasked_export=1))
        == MASK_MODE_OFF
    )


def test_agent_issued_marker_matches_auto_credentials_only() -> None:
    assert is_agent_issued("mcp:gw_abcdefghij")
    assert not is_agent_issued("admin")
    assert not is_agent_issued("mcp:alice")
    assert not is_agent_issued("")


@pytest.mark.parametrize("kind", ["short", "long", " Short ", "LONG"])
def test_kind_is_normalized(kind: str) -> None:
    assert _validate_kind(kind) == kind.strip().lower()


@pytest.mark.parametrize("kind", ["", "permanent", "forever"])
def test_kind_rejects_unknown_values(kind: str) -> None:
    with pytest.raises(ValidationError):
        _validate_kind(kind)


@pytest.mark.parametrize(
    "username",
    ["reader", "report_reader", "a.b-c_1", "A" * 32],
)
def test_long_account_accepts_safe_names(username: str) -> None:
    assert _validate_long_account(username) == username


@pytest.mark.parametrize(
    "username",
    [None, "", "   ", "has space", "-leading", ".leading", "with@at", "九", "A" * 33],
)
def test_long_account_rejects_unsafe_names(username) -> None:
    with pytest.raises(ValidationError):
        _validate_long_account(username)


@pytest.mark.parametrize(("value", "days"), [(1, 1), ("7", 7), (30, 30), (" 30 ", 30)])
def test_ttl_days_accepts_in_range(value, days: int) -> None:
    assert _validate_ttl_days(value, 30) == days


@pytest.mark.parametrize("value", [None, "", "abc", "1.5"])
def test_ttl_days_requires_a_positive_integer(value) -> None:
    with pytest.raises(ValidationError):
        _validate_ttl_days(value, 30)


@pytest.mark.parametrize("value", [0, -1, 31, 3651])
def test_ttl_days_rejects_out_of_range(value: int) -> None:
    with pytest.raises(ValidationError):
        _validate_ttl_days(value, 30)