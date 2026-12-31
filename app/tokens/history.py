"""Token grant snapshots and comparisons, independent of live datasource metadata."""

from __future__ import annotations

import re
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.clock import utcnow
from app.db.models import AuditLog, TokenScopeHistory
from app.errors import ValidationError
from app.i18n import t
from app.tokens.scope import BROKEN_SCOPE, TokenScope

# No user-provided text in an audit snapshot should carry a pasted gateway credential.
_SECRET = re.compile(r"(?:gw|sc)_[A-Za-z0-9_-]{43}")


@dataclass(frozen=True, order=True)
class Grant:
    source: int = 0
    database: str = ""
    table: str = ""
    column: str = ""
    selected: bool = False

    @property
    def kind(self) -> str:
        if self.selected:
            return "source"
        if self.column:
            return "column"
        if self.table:
            return "table"
        if self.database:
            return "database"
        return "all_tables" if self.source else "all"

    def covered_by(self, grants: set[Grant]) -> bool:
        """Check ancestors in constant time, including unrestricted tables and columns."""
        if self in grants or Grant() in grants:
            return True
        if self.selected or not self.source:
            return False
        return (
            Grant(self.source) in grants
            or Grant(self.source, self.database) in grants
            or Grant(self.source, self.database, self.table) in grants
        )


def grants(scope: TokenScope | None) -> set[Grant]:
    if scope is None or scope == BROKEN_SCOPE:
        return set()
    if not scope.restricted:
        return {Grant()}
    result = {Grant(ds, selected=True) for ds in scope.datasources}
    whole = scope.unrestricted_tables or ()
    # Legacy payloads with neither selector nor explicit tables grant all tables.
    if scope.unrestricted_tables is None and scope.unrestricted_databases is None and not scope.tables:
        whole = scope.datasources
    result.update(Grant(ds) for ds in whole)
    result.update(Grant(ds, db) for ds, db in scope.unrestricted_databases or ())
    limited = {(c.datasource_id, c.database, c.table) for c in scope.columns}
    for ref in scope.tables:
        key = (ref.datasource_id, ref.database, ref.table)
        if key not in limited:
            result.add(Grant(*key))
    result.update(Grant(c.datasource_id, c.database, c.table, c.column.lower()) for c in scope.columns)
    return result


def validate_reason(reason: str) -> str:
    reason = reason.strip()
    if len(reason) > 256 or any(ord(c) < 32 for c in reason):
        raise ValidationError(t("history.invalid_reason"))
    if _SECRET.search(reason):
        raise ValidationError(t("history.secret"))
    return reason


async def record_scope(
    session: AsyncSession, token_id: int, before: TokenScope | None, after: TokenScope,
    admin_username: str, client_ip: str, reason: str,
) -> None:
    """Flush both rows inside the caller's transaction. Never commit independently."""
    reason = validate_reason(reason)
    old_json = before.to_json() if before is not None and before != BROKEN_SCOPE else None
    new_json = after.to_json()
    if any(_SECRET.search(value) for value in (admin_username, new_json)):
        raise ValidationError(t("history.secret"))
    if old_json and _SECRET.search(old_json):
        # Allow removal of a secret pasted into a legacy grant without persisting it again.
        old_json = None
    old = grants(before if old_json else None)
    new = grants(after)
    comparable = before is None or old_json is not None
    added = new - old if comparable else set()
    now = utcnow()
    audit = AuditLog(
        request_id=str(uuid4()), token_id=token_id,
        event_type="token_issued" if before is None else "token_scope_changed",
        user_name=admin_username, client_ip=client_ip or None,
        status="success", created_at=now, finished_at=now,
    )
    try:
        session.add(audit)
        await session.flush()
        session.add(TokenScopeHistory(
            audit_id=audit.id, token_id=token_id, reason=reason,
            before_json=old_json, after_json=new_json,
            added_count=len(added), removed_count=len(old - new),
            expanded=int(bool(old_json) and any(not item.covered_by(old) for item in added)),
        ))
        await session.flush()
    except SQLAlchemyError as exc:
        raise ValidationError(t("history.write_failed")) from exc
