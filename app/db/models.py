"""Management ORM models, kept in sync with migrations/001_init.sql."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.mysql import MEDIUMTEXT
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.security.crypto import generate_route_subject_id


class Base(DeclarativeBase):
    pass


# SQLite only auto-increments INTEGER PRIMARY KEY, and BIGINT is not treated as one.
AutoId = BigInteger().with_variant(Integer, "sqlite")


class AdminUser(Base):
    __tablename__ = "admin_user"

    id: Mapped[int] = mapped_column(AutoId, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(100), nullable=False)
    # RBAC role (super_admin / operator / auditor); pre-0.1.0 installs default to super_admin on upgrade.
    role: Mapped[str] = mapped_column(
        String(16), nullable=False, default="super_admin", server_default="super_admin"
    )
    enabled: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    session_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # TOTP secret encrypted with a purpose-derived subkey; a pending binding has no confirmed_at yet.
    totp_secret_cipher: Mapped[str | None] = mapped_column(String(255), nullable=True)
    totp_setup_owner: Mapped[str | None] = mapped_column(String(64), nullable=True)
    totp_setup_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    totp_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Highest accepted TOTP time step, so a captured code cannot be replayed.
    totp_last_counter: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    mfa_display_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    mfa_display_cipher: Mapped[str | None] = mapped_column(Text, nullable=True)
    mfa_display_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # JSON array of SHA-256 recovery-code digests; used codes are removed on success.
    mfa_recovery_hashes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class AdminLoginEvent(Base):
    """One admin sign-in attempt; the browser fingerprint and IP drive change detection."""

    __tablename__ = "admin_login_event"
    __table_args__ = (
        Index("idx_admin_login_admin", "admin_id", "created_at"),
        Index("idx_admin_login_trust", "admin_id", "trust_hash"),
        Index("idx_admin_login_created", "created_at"),
    )

    trust_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    trust_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    id: Mapped[int] = mapped_column(AutoId, primary_key=True, autoincrement=True)
    admin_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("admin_user.id", ondelete="CASCADE"), nullable=False
    )
    client_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(512), nullable=True)
    # "success" marks a completed sign-in (the only status used for device matching);
    # "mfa_challenge" and "mfa_failed" keep an audit trail of interrupted attempts.
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class DataSource(Base):
    __tablename__ = "datasource"

    id: Mapped[int] = mapped_column(AutoId, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    host: Mapped[str] = mapped_column(String(255), nullable=False)
    port: Mapped[int] = mapped_column(Integer, nullable=False, default=3306)
    username: Mapped[str] = mapped_column(String(128), nullable=False)
    password_cipher: Mapped[str] = mapped_column(Text, nullable=False)
    default_database: Mapped[str] = mapped_column(String(128), nullable=False)
    is_read_only: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    enabled: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # Upstream TLS: disable / preferred / require / verify_ca / verify_identity; tls_ca holds optional PEM text.
    tls_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="disable", server_default="disable"
    )
    tls_ca: Mapped[str | None] = mapped_column(Text, nullable=True)
    remark: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class DataSourceDatabase(Base):
    __tablename__ = "datasource_database"
    __table_args__ = (
        UniqueConstraint("datasource_id", "name", name="uq_datasource_database"),
    )

    id: Mapped[int] = mapped_column(AutoId, primary_key=True, autoincrement=True)
    datasource_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("datasource.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    is_read_only: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    remark: Mapped[str | None] = mapped_column(String(256), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class MaskingRule(Base):
    __tablename__ = "masking_rule"
    __table_args__ = (
        UniqueConstraint(
            "datasource_id", "database_name", "table_name", "column_name",
            name="uq_masking_rule",
        ),
        Index("idx_masking_ds", "datasource_id"),
    )

    id: Mapped[int] = mapped_column(AutoId, primary_key=True, autoincrement=True)
    datasource_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("datasource.id", ondelete="CASCADE"), nullable=False
    )
    database_name: Mapped[str] = mapped_column(String(128), nullable=False)
    table_name: Mapped[str] = mapped_column(String(128), nullable=False)
    column_name: Mapped[str] = mapped_column(String(128), nullable=False)
    strategy: Mapped[str] = mapped_column(String(16), nullable=False)
    mask_pattern: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class ApiToken(Base):
    __tablename__ = "api_token"
    __table_args__ = (
        Index("idx_token_user", "user_name", "enabled"),
        UniqueConstraint("route_subject_id", name="uq_api_token_route_subject"),
    )

    id: Mapped[int] = mapped_column(AutoId, primary_key=True, autoincrement=True)
    user_name: Mapped[str] = mapped_column(String(64), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    token_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    # Non-reusable identity bound by join routes; SQLite can reuse row ids after delete.
    route_subject_id: Mapped[str] = mapped_column(
        String(64), nullable=False, default=generate_route_subject_id
    )
    actor_policy: Mapped[str] = mapped_column(String(16), nullable=False, default="ignore")
    token_kind: Mapped[str] = mapped_column(String(16), nullable=False, default="access")
    # Lets agent-issued export credentials request plaintext export when the global switch is on.
    allow_unmasked_export: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    # Monotonic optimistic-lock version checked when an administrator saves a scope change.
    scope_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    enabled: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class TokenScopeRow(Base):
    __tablename__ = "token_scope"

    token_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("api_token.id", ondelete="CASCADE"), primary_key=True
    )
    scope_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_log"
    __table_args__ = (
        Index("idx_audit_created", "created_at", "id"),
        Index("idx_audit_user", "user_name", "created_at"),
        Index("idx_audit_ds", "datasource_name", "created_at"),
        Index("idx_audit_status", "status", "created_at"),
        Index("idx_audit_actor", "actor_provider", "actor_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(AutoId, primary_key=True, autoincrement=True)
    request_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    # "inherit" (normal masking) or "off" (this export credential requested plaintext).
    mask_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    user_name: Mapped[str] = mapped_column(String(64), nullable=False)
    token_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    token_prefix: Mapped[str | None] = mapped_column(String(16), nullable=True)
    credential_account: Mapped[str | None] = mapped_column(String(64), nullable=True)
    actor_provider: Mapped[str | None] = mapped_column(String(32), nullable=True)
    actor_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    actor_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    actor_trust: Mapped[str | None] = mapped_column(String(16), nullable=True)
    datasource_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    datasource_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    database_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    tool: Mapped[str | None] = mapped_column(String(32), nullable=True)
    sql_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    deny_reason: Mapped[str | None] = mapped_column(String(512), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    row_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    client_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AuditJoinLeg(Base):
    """Per-side detail for a cross-instance join MCP call (owned by one main audit row)."""

    __tablename__ = "audit_join_leg"
    __table_args__ = (
        Index("idx_join_leg_ds", "datasource_name", "audit_id"),
    )

    audit_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("audit_log.id", ondelete="CASCADE"), primary_key=True
    )
    side: Mapped[str] = mapped_column(String(8), primary_key=True)
    join_type: Mapped[str] = mapped_column(String(8), nullable=False, default="left")
    datasource_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    datasource_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    database_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    table_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    key_column: Mapped[str | None] = mapped_column(String(128), nullable=True)
    sql_template: Mapped[str | None] = mapped_column(
        Text().with_variant(MEDIUMTEXT(), "mysql"), nullable=True
    )
    row_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    batch_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    attempted_batch_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    batch_key_counts: Mapped[str | None] = mapped_column(
        Text().with_variant(MEDIUMTEXT(), "mysql"), nullable=True
    )
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", server_default="pending")
    failed_stage: Mapped[str | None] = mapped_column(String(32), nullable=True)


class TokenScopeHistory(Base):
    """Audit-owned snapshots. Deleting a token unlinks it, retention removes the snapshots."""

    __tablename__ = "token_scope_history"
    __table_args__ = (Index("idx_history_token", "token_id", "audit_id"),)

    audit_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("audit_log.id", ondelete="CASCADE"), primary_key=True
    )
    token_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("api_token.id", ondelete="SET NULL"), nullable=True
    )
    reason: Mapped[str] = mapped_column(String(256))
    before_json: Mapped[str | None] = mapped_column(Text().with_variant(MEDIUMTEXT(), "mysql"))
    after_json: Mapped[str] = mapped_column(Text().with_variant(MEDIUMTEXT(), "mysql"))
    added_count: Mapped[int] = mapped_column(Integer)
    removed_count: Mapped[int] = mapped_column(Integer)
    expanded: Mapped[int] = mapped_column(Integer)


class SystemSetting(Base):
    __tablename__ = "system_setting"

    setting_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    # Keys such as the source-IP allowlist must hold a whole CIDR list; a missing row means "never saved",
    # while an existing but empty row means "configured to deny all". The two differ, so a seed row cannot represent both.
    # 4096 also fits a custom AI report system prompt (migrations/011_setting_value_4096.sql).
    setting_value: Mapped[str] = mapped_column(String(4096), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class AiReport(Base):
    """One AI audit report run; slot_key is set for scheduled runs and dedupes replicas."""

    __tablename__ = "ai_report"
    __table_args__ = (
        UniqueConstraint("slot_key", name="uq_ai_report_slot"),
        Index("idx_ai_report_created", "created_at"),
    )

    id: Mapped[int] = mapped_column(AutoId, primary_key=True, autoincrement=True)
    trigger_type: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    slot_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    requested_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    period_start: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    content: Mapped[str | None] = mapped_column(
        Text().with_variant(MEDIUMTEXT(), "mysql"), nullable=True
    )
    stats_json: Mapped[str | None] = mapped_column(
        Text().with_variant(MEDIUMTEXT(), "mysql"), nullable=True
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ExportCredential(Base):
    __tablename__ = "export_credential"
    __table_args__ = (
        Index("idx_export_token", "token_id"),
        Index("idx_export_expires", "expires_at"),
    )

    id: Mapped[int] = mapped_column(AutoId, primary_key=True, autoincrement=True)
    account_name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    auth_string: Mapped[str] = mapped_column(String(40), nullable=False)
    # "short" (minutes, random account) or "long" (days, custom account); legacy rows are short-lived exports.
    kind: Mapped[str] = mapped_column(
        String(8), nullable=False, default="short", server_default="short"
    )
    # Long-term credentials remember the admin's day-level choice so renewal reuses it; NULL for short-term rows.
    lifetime_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    token_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("api_token.id", ondelete="CASCADE"), nullable=False
    )
    datasource_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("datasource.id", ondelete="CASCADE"), nullable=False
    )
    default_database: Mapped[str] = mapped_column(String(128), nullable=False)
    # "inherit" keeps datasource masking rules; "off" exports plaintext through this credential only.
    mask_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="inherit", server_default="inherit"
    )
    issued_by: Mapped[str] = mapped_column(String(64), nullable=False)
    # Bound source IPs (comma separated, one or more); NULL is a legacy credential and is not source-checked.
    source_ip: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class ShortCredential(Base):
    """Short-lived MCP credential exchanged from an exchange-kind token and bound to one actor."""

    __tablename__ = "short_credential"
    __table_args__ = (
        Index("idx_short_parent", "parent_token_id"),
        Index("idx_short_expires", "expires_at"),
        Index("idx_short_actor", "actor_provider", "actor_id"),
    )

    id: Mapped[int] = mapped_column(AutoId, primary_key=True, autoincrement=True)
    credential_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    credential_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    parent_token_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("api_token.id", ondelete="CASCADE"), nullable=False
    )
    actor_provider: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    actor_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Snapshot of the parent token's scope at issue time; NULL means unrestricted, like token_scope.
    scope_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)



class AccessUser(Base):
    """Independent ordinary identity; never a member of the administrative realm."""

    __tablename__ = "access_user"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(100), nullable=False)
    enabled: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    session_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    must_change_password: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class AccessCatalog(Base):
    """Opt-in public summary and administrator-defined maximum request scope."""

    __tablename__ = "access_catalog"
    datasource_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    title: Mapped[str] = mapped_column(String(128), nullable=False)
    summary: Mapped[str] = mapped_column(String(512), nullable=False)
    scope_json: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[int] = mapped_column(Integer, nullable=False)
    revision: Mapped[str] = mapped_column(String(36), nullable=False)
    source_version: Mapped[str] = mapped_column(String(64), nullable=False)


class AccessRequest(Base):
    __tablename__ = "access_request"
    __table_args__ = (Index("idx_access_request_owner", "user_id", "status"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("access_user.id"), nullable=False)
    datasource_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    title: Mapped[str] = mapped_column(String(128), nullable=False)
    purpose: Mapped[str] = mapped_column(String(512), nullable=False)
    scope_json: Mapped[str] = mapped_column(Text, nullable=False)
    days: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(512), nullable=True)
    catalog_revision: Mapped[str] = mapped_column(String(36), nullable=False)
    source_version: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decided_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class AccessGrant(Base):
    __tablename__ = "access_grant"
    __table_args__ = (Index("idx_access_grant_owner", "user_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    request_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("access_request.id"), unique=True, nullable=False
    )
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("access_user.id"), nullable=False)
    datasource_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    title: Mapped[str] = mapped_column(String(128), nullable=False)
    scope_json: Mapped[str] = mapped_column(Text, nullable=False)
    source_version: Mapped[str] = mapped_column(String(64), nullable=False)
    approved_by: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class UserAccessToken(Base):
    """Persistent binding: historic usernames cannot claim an existing token."""

    __tablename__ = "user_access_token"
    __table_args__ = (Index("idx_user_access_token_grant", "grant_id"),)
    token_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("api_token.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("access_user.id"), nullable=False)
    grant_id: Mapped[str] = mapped_column(String(36), ForeignKey("access_grant.id"), nullable=False)
