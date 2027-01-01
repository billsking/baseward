"""Caller and client IP in the request context."""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass, field

from app.security.actor import Actor
from app.tokens.scope import UNRESTRICTED, TokenScope


@dataclass(frozen=True)
class Principal:
    user_name: str
    token_id: int
    token_prefix: str
    scope: TokenScope = UNRESTRICTED
    actor_policy: str = "ignore"
    token_kind: str = "access"
    # Current token capability; agent-issued export credentials need it to keep plaintext mode.
    allow_unmasked_export: bool = False
    # Set only for short-lived credentials: the actor is bound at exchange time, not per request.
    bound_actor: Actor | None = None
    short_prefix: str | None = None
    # Optimistic-lock version of the normal token at authentication time; join_query compares it
    # before every right batch so a mid-request grant change stops the query.
    scope_version: int = 0
    # Short-lived credential primary key (no prefix lookup needed for join revalidation).
    short_credential_id: int | None = None
    # Non-reusable token identity carried by normal tokens and their short-lived credentials.
    route_subject_id: str = ""
    # The row ID alone may be reused after cleanup on SQLite.
    short_credential_hash: str | None = field(default=None, repr=False, compare=False)
    # Portal grants are always read-only, independent of datasource policy.
    user_bound: bool = False


current_principal: ContextVar[Principal | None] = ContextVar("current_principal", default=None)
current_client_ip: ContextVar[str] = ContextVar("current_client_ip", default="")


def require_principal() -> Principal:
    principal = current_principal.get()
    if principal is None:
        raise RuntimeError("当前请求缺少已认证调用者")
    return principal
