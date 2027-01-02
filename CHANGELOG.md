# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Demo

- Run `scripts/demo_payment.py` in the demo gateway to replay a payment alert via MCP.
  The demo seeds nine synthetic attempts and two column-scoped roles on new and existing
  demo volumes. Startup logs no longer print the admin password or demo token.

### Added

- Clarify directional key transfer, personal-token restrictions and visible index requirements
  during MCP discovery. Add [mixed-engine join verification](docs/mixed-join.md) for
  independent MySQL, MariaDB and standalone TiDB instances.
- Introduce an opt-in user access portal, scoped read-only requests, super-admin approval,
  time-limited grants and revocable personal MCP tokens. Existing admin-issued tokens retain
  their existing permissions. User-bound tokens cannot issue exchange or SQL export credentials.
  Users select public business labels. Reviewers can reduce columns and days. Access checks
  cover session invalidation, the original decision, source changes and metadata dispatch.
  See [migration 025, rollback limits and isolated QA](docs/user-access-mvp.md) before rollout.
  Personal tokens cannot use `join_query`; administrator-issued tokens retain route checks.

### Changed

- Group admin navigation by task, add a mobile drawer and show recent audit activity
  on the dashboard. Align filters, improve narrow forms and wide tables, clarify
  token and role controls, and keep password reset and MFA actions within reach.
- Require a complete integration run for the engine compatibility matrix. Run
  `python scripts/verify_compat.py` locally to apply the same checks. Selected jobs
  report scope and test counts; non-MySQL matrix legs select the explicit
  single-instance scope, and an unknown manual engine filter now fails the workflow.
  Failed temporary database cleanup blocks verification. Fixtures track successful
  creates. Pytest and export benchmarks ignore ambient `GATEWAY_DB_URL` overrides.
  The export benchmark now sets a matching exchange limit for its test credentials.
  Strict verification isolates third-party plugins and checks that the same tests
  were collected, selected and completed.

### Fixed

- Reject ambiguous unique-index metadata and unverified or oversized projections before
  reading business rows. Account for utf8mb4 expansion on narrow source encodings.
  Close the exhausted left cursor before invalidating its connection on row overflow.
- Guard both join audit legs against conflicting terminal updates. A failed intent
  can no longer finalize another call that used the same trace ID. Long trace IDs
  and conflicting failure records use a separate audit UUID.
- Show at least the completed batch count for join attempts recorded before
  migration 024, preserving the original audit rows.
- Run the MySQL 8.4 compatibility job with an independent MySQL 8.0 right endpoint.
- Lower default join concurrency to 2 after the independent local capacity check;
  four concurrent joins exceeded the ordinary-query P95 interference gate. The
  feature remains disabled by default.

## [0.3.0] - 2027-01-01

Agents can now join read-only results across two MySQL instances on an explicitly
approved route. The tool stays off by default. Administrators can also review
grant history, resolve conflicting edits and add database remarks.

### Changed

- Raise the minimum SQLAlchemy version to 2.0.59. Verify pooled MySQL connections
  on reuse and check that replacements start with autocommit disabled.


### Added

- Add [`join_query`](docs/mcp-tools.md#join_query), an optional sixth MCP tool. It is disabled
  by default. When enabled, initialization explains when to use it and `tools/list` describes
  the nested input schema. A restricted left `SELECT` can join one table on another datasource
  by a single unmasked integer key with a visible unique index on the right.
- Require [directional routes](docs/configuration.md#gateway_mcp_join_routes) bound to a token ID
  and non-reusable `route_subject_id`. The right endpoint is required and the left can be pinned.
  Replace legacy `token_ids` entries before startup. Both sides retain normal read grants and masking.
- Bound join rows, bytes, concurrency and total runtime. Send distinct non-null keys in parameterized
  batches. Audit both sides under one request, including attempted and completed batches. Filter by
  either source and count the request once in reports. MySQL management store migrations 022–024 run even
  when the tool is disabled. See [upgrade and rollback](docs/deployment.md#join_query).
- Protect token grant editing with an optimistic version check. Conflicting saves preserve the
  local draft, show the latest grant differences and require confirmation before saving on top of
  the newer version. Scope updates, the version bump and audit history still commit in one
  transaction. The management store adds an integer `api_token.scope_version` column on startup.
- Record token issuance and grant changes atomically with the audit log. Grant history
  shows the administrator, reason, saved scopes and access expansions. The new
  `token_scope_history` table follows audit retention.
- Add business remarks to individual databases or paste two-column TSV updates with a preview.
  Token grant and simulation pickers display the remarks. MCP clients receive descriptions
  only for databases available to the token. The management store adds a nullable
  `datasource_database.remark` column on startup.

### Fixed

- Recheck join access after connection checkout on both sides and before returning results.
  Reject reused short credential identities, masked filters and ordering, and auto-detected
  sensitive join keys even with a manual masking override. Bound cleanup after timeouts and
  keep driver and parser details out of tool errors.
- Reject virtual and stored generated columns in join projections, filters, ordering and keys.
  Require positive right index visibility evidence through `IS_VISIBLE` or `IGNORED`.
- Mask short phone, ID and bank card values whose lengths exactly match the visible segments.
- Fix join benchmark worker counts, bypass system proxies by default and measure sustained
  `SELECT 1` traffic during joins using persistent MCP sessions.
- Restrict table and column pickers and grant import checks to exposed databases.
  Preserve the write policy of a legacy default database when saving its first remark.

### Upgrade notes (0.2.0 → 0.3.0)

- Back up the management database and retain the master key. Allow MySQL migrations
  019–024 to run at startup. SQLite and PostgreSQL use the ORM upgrade path.
- Start with `GATEWAY_MCP_JOIN_ENABLED=false` and `GATEWAY_MCP_JOIN_ROUTES=[]`.
  Verify the original five tools before testing joins in isolation.
- To disable joins, clear the routes, turn off the switch, restart every gateway
  and reconnect clients. Keep the audit records and schema. Older versions may
  fail to create tokens after the upgrade. See the [rollback guide](docs/deployment.md#join_query).

## [0.2.0] - 2026-12-29

Review a token's permissions before saving. Super admins and operators can inspect
the draft, compare it with the saved grants and check a sample MCP query. Changes
take effect only after a successful save.

### Added

- Token scope previews list individual columns. Editors can compare a draft with the saved
  grants and check SQL against MCP gateway policies before issuing or changing a token.
  Simulation reports denials, wildcard rewrites and expected masking without running the SQL.

### Fixed

- Scope expansion prompts now cover switching a table from selected columns to all columns.
  Narrowing a datasource-wide grant to selected databases or tables no longer triggers a
  spurious expansion warning.
- Selecting all datasources preserves existing no-table restrictions. Empty selections
  can no longer be saved or applied as full-access templates.
- Malformed grant lists now fail validation. Incomplete scope copies and responses that
  arrive after closing the copy dialog leave the current draft unchanged.
- SQL simulation accounts for MySQL invisible columns when reporting mask positions for
  wildcard projections. It prefers a datasource with table access in the draft.
- Shutdown gives in-flight background work up to one second to finish before cancellation,
  preventing SQLite handles from being abandoned during normal rapid shutdown. Failed
  startup also releases the management database when the export port is occupied.

### Upgrade notes (0.1.0 → 0.2.0)

- Back up the management database and keep the same master key. No schema migration,
  environment variable changes or token rotation are required.
- Valid legacy scopes with omitted lists still work. Explicitly malformed lists, including
  `null` in place of an array, now block authentication. Check affected tokens in the
  admin console and repair their grants before retrying. Recreate invalid browser templates.
- Simulation may read upstream column metadata. A policy pass does not verify the
  caller's credentials, source IP, upstream privileges or successful SQL execution.
- To roll back, restore the 0.1.0 application with the same database and key. Saved
  changes persist. Repair or disable malformed scopes first because the older version
  may interpret them more broadly.

## [0.1.0] - 2026-12-28

First minor release after the initial open-source release (`0.0.1`). Packages the credential,
reporting, export and MFA work that accumulated on main and hardens release, schema, CI and
management-access foundations. Read **Upgrade notes (0.0.1 → 0.1.0)** below before upgrading.

### Added

- Token forms require explicit full access. Rechecking an edited import discards earlier
  results, including late responses. Pending MFA enrollment belongs to one session for five
  minutes. Credential exchange snapshots scope under the parent lock. UNION masking follows
  output positions. Short credentials ignore inactive long-term form fields.

- Multi-admin RBAC: administrators now carry a `role` (`super_admin`, `operator`, `auditor`) and
  an `enabled` switch (migration `018_admin_rbac_tls.sql`). Existing admins become `super_admin`.
  - `super_admin`: full access, admin account management (`/admin/admins`), global settings
    (retention, health interval, allowlists, AI report settings), manual audit cleanup, and
    granting or issuing plaintext (`unmask`) export.
  - `operator`: manage datasources (including TLS and masking policies), tokens (scope and
    policy, but not `allow_unmasked_export`), export and short credentials, and manual AI
    reports; read-only views of audit and lists. Cannot change global settings or touch admin
    accounts.
  - `auditor`: read-only views of lists, audit logs and AI reports, plus self-service password
    change and MFA management. Cannot create/edit resources or view credential issuance forms.
  - Accounts are disabled rather than hard-deleted so `admin_login_event` history is never
    cascade-deleted. Role, password and enable/disable changes bump `session_version`
    immediately; password reset and disable also revoke trusted devices. Self-demotion, self-disable
    and removing/disabling the last enabled `super_admin` are blocked. RBAC denials are audited as
    `event_type=admin_account` (status `denied`) and return JSON 403 on JSON endpoints.
  - Non-super-admins never see the `allow_unmasked_export` / `unmask` checkboxes, and editing a
    token's policy as an operator preserves an existing plaintext-export grant instead of
    stripping it. Both read and write paths enforce the role rules server-side via a router-level
    dependency on every `/admin` route; unrecognized future `/admin` write paths default to
    `super_admin` only (fail closed).
- Upstream MySQL TLS for datasources: `tls_mode` (`disable` default, `preferred`, `require`,
  `verify_ca`, `verify_identity`) and optional PEM `tls_ca` stored on the datasource. Because
  `aiomysql` otherwise proceeds in plaintext when a server does not advertise SSL, `require`,
  `verify_ca` and `verify_identity` verify that TLS was actually negotiated (`_secure`) and
  refuse to run SQL on unencrypted sessions (checked in pools via a checkout guard, on test and
  health connections before `SELECT 1`, on export pool sessions and metadata cursors, and on
  database-list probes). Pool signatures include TLS settings so edits rebuild connections.
  Custom CA PEM is accepted only in `verify_ca`/`verify_identity` modes.
- Zero-configuration one-click demo: `docker-compose.demo.yml` (isolated project `baseward-demo`),
  `scripts/demo_init.sql` and `scripts/demo_bootstrap.py`. Starts a bundled MySQL 8.0 with a
  read-only demo database (`demo_shop.customers` / `demo_shop.orders`, containing synthetic phone,
  ID-card, name and email values to demonstrate masking), persists auto-generated `GATEWAY_MASTER_KEY`
  and admin password to `/data/demo-secrets.env` (mode `0600`, reused across restarts), registers the
  read-only datasource `demo-shop` and a least-privilege token scoped only to `demo_shop`, prints
  the login URL/password/Token banner, and execs uvicorn. Host ports bind `127.0.0.1` by default;
  the demo MySQL port is never published to the host.
- Admin MFA: an administrator can bind a TOTP authenticator by scanning a QR code on the
  settings page (manual key entry stays available as a fallback) and receives eight one-time
  recovery codes. Every sign-in records the browser fingerprint (hashed from request headers)
  and client IP in the new `admin_login_event` table; when that pair differs from a known
  successful sign-in, the current TOTP or a recovery code is required. `GATEWAY_ADMIN_MFA_MODE`
  (`off` / `change` / `always`, default `change`) controls enforcement, and accounts without a
  bound authenticator are allowed through with a risk note in the audit log. TOTP time steps are
  persisted to reject replays (`015_admin_mfa.sql`, device trust in `016_admin_device_trust.sql`,
  setup binding fields in `017_admin_mfa_setup.sql`).
- Controlled plaintext export: `GATEWAY_ALLOW_UNMASKED_EXPORT` (default off) plus a per-credential
  `mask_mode`. An admin can check "plaintext export" when issuing a credential, or grant the
  capability to a token so an agent may call `issue_export_credential(..., unmask=true)`; the
  exemption only skips masking for that credential's MySQL connections. MCP calls stay masked,
  authorization/policy/quotas still apply, and every query audit records `mask_mode`
  (migration `014_unmasked_export.sql`). Granting or issuing it is restricted to `super_admin`.
- AI audit reports: once enabled on the settings page, the gateway calls an OpenAI-compatible
  endpoint on a 5-field cron schedule (Asia/Shanghai) or on demand from the AI reports page, over
  a configurable lookback window (1-720 hours, default 24). The API key is encrypted with a
  purpose-derived subkey and never appears in logs or audits. Reports highlight bulk exports,
  dangerous statements (`DROP` / `TRUNCATE` / `ALTER` / `CREATE`), bulk writes and access to
  masked (sensitive) tables; statement types and touched table names are derived locally, so raw
  SQL never leaves the gateway. Scheduled slots are deduplicated across replicas through a unique
  `slot_key`, stale runs are failed after 30 minutes, and every generation is audited as
  `event_type=ai_report`. The system prompt is editable (max 4,000 characters, blank restores
  the built-in Chinese or English default following the UI language), changes are audited as
  length summaries, and report content is rendered as sanitized Markdown with raw download kept
  (migrations `010_ai_report.sql`, `011_setting_value_4096.sql`). Model calls retry transient
  errors and `408`/`409`/`425`/`429`/`5xx` replies with backoff (honouring `Retry-After`) and use
  an 8,192-token completion budget. `httpx` is now a direct runtime dependency.
- Datasources get a periodic health check: every enabled datasource is probed with `SELECT 1`
  on a temporary connection, and the datasources page shows its latest status, check time and
  latency. The interval is set on the settings page (or `GATEWAY_DATASOURCE_HEALTH_INTERVAL_SECONDS`,
  default 60s, `0` disables). Results are informational only and never gate queries.
- Export credentials are split into short-term and long-term kinds. Short-term credentials use a
  random account name and a lifetime fixed by `GATEWAY_SHORT_CREDENTIAL_TTL_MINUTES` (default 30
  minutes; also the default for `sc_` exchange credentials). Long-term credentials accept a
  custom account name, keep a random password, and require a day-level lifetime capped by
  `GATEWAY_LONG_CREDENTIAL_MAX_DAYS` (default 30 days).
- Long-term export credentials can be renewed with one click: the expiry restarts from the current
  time using the persisted `lifetime_days` (migration `012_credential_lifetime.sql`), and their
  bound source IPs can be edited. Short-term credentials keep fixed lifetime and immutable binding.
- Admin-issued export credentials can bind up to 20 source IPs (`source_ip` widened to 1,024
  characters, migration `013_credential_source_ips.sql`). MCP auto-issued credentials still bind
  the single requesting IP.
- Manual export credentials issued in the admin console follow per-database read/write policy:
  writable databases accept INSERT/UPDATE/DELETE subject to WHERE, row-cap and timeout rules,
  while agent-issued credentials stay read-only.
- API tokens accept an optional expiry at creation and expose expiry and last use in the admin
  console. Expired tokens are rejected for MCP authentication, their outstanding short/export
  credentials are rejected, and they cannot issue new derived credentials; `last_used_at` writes
  are coalesced over 60 seconds.
- Admin security and reliability:
  - Sign-in is throttled per username+client IP (`GATEWAY_ADMIN_LOGIN_MAX_ATTEMPTS` default 5 in
    `GATEWAY_ADMIN_LOGIN_WINDOW_SECONDS` default 300, lock `GATEWAY_ADMIN_LOGIN_LOCK_SECONDS`
    default 900, HTTP 429, audited as `admin_login`).
  - Session cookies idle out after `GATEWAY_ADMIN_SESSION_IDLE_MINUTES` (default 30) without
    activity while keeping the 8-hour absolute lifetime; password changes invalidate all old sessions.
  - Strict CSP with per-request script nonce plus `X-Content-Type-Options`, `X-Frame-Options`,
    `Referrer-Policy`, `Permissions-Policy`, `Cache-Control: no-store` and `COOP`; HSTS is sent when
    `GATEWAY_COOKIE_SECURE=true`.
  - One-time plaintext token / credential values are carried across POST→redirect→GET in short-lived,
    encrypted HttpOnly cookies instead of long-lived query parameters.
- MCP guardrails and admission control:
  - `GATEWAY_MCP_QUERY_TIMEOUT_SECONDS` (default 30) kills and discards timed-out upstream queries.
  - `GATEWAY_MCP_WRITE_MAX_AFFECTED_ROWS` (default 1000) rolls back larger UPDATE/DELETE batches
    with `WRITE_LIMIT_EXCEEDED`; UPDATE/DELETE whose WHERE is constant-true without column reference
    (`WHERE 1=1`, `WHERE TRUE`) are denied as `NO_WHERE`.
  - Concurrency caps `GATEWAY_MCP_MAX_CONCURRENT` (default 32) and
    `GATEWAY_MCP_MAX_CONCURRENT_PER_TOKEN` (default 4) and per-token fixed-window rate limit
    `GATEWAY_MCP_RATE_LIMIT_PER_MINUTE` (default 120) fail fast with `TOO_MANY_CONCURRENT` / `RATE_LIMITED`.
  - Business pool sizing is configurable via `GATEWAY_DATASOURCE_POOL_SIZE`,
    `GATEWAY_DATASOURCE_POOL_MAX_OVERFLOW` and `GATEWAY_DATASOURCE_POOL_RECYCLE_SECONDS`.
- Observability and operations:
  - Every HTTP response carries `X-Request-ID` (inbound ids validated and reused), attached to logs
    and audit rows; MCP and `/api/exchange` auth/limit errors return a consistent
    `{"error": {"code", "message", "request_id"}}` structure.
  - `GATEWAY_LOG_FORMAT=json` emits one JSON object per line.
  - `/readyz` reports management-store readiness cleanly.
  - `GATEWAY_METRICS_ENABLED` serves Prometheus metrics at `/metrics` (off by default).
  - `GATEWAY_AUDIT_REQUIRE_SERVER_BACKEND` refuses to start on SQLite; retention cleanup tracks its
    last success and catches up after frequent restarts.
- Compose runs with a read-only root filesystem (only `/data` and `/tmp` writable),
  `no-new-privileges`, all Linux capabilities dropped, `init`, and a 30-second graceful shutdown.
  The runtime image no longer installs `curl` (healthcheck uses bundled Python).
- CI and verification:
  - `requirements.txt` is generated from `pyproject.toml` by `scripts/sync_requirements.py` and CI
    verifies no drift before `pip-audit --strict`.
  - CI runs Chromium browser form tests (`tests/browser`, Playwright now in dev dependencies),
    OpenClaw bridge `tsc --noEmit` and `vitest`, and PostgreSQL 16 management-store tests
    (`tests/management`) alongside existing unit tests (coverage gate raised from 60% to 75%) and
    MySQL 8.0 integration tests (which now also assert ORM ↔ migrated-schema column parity).
  - New `.github/workflows/compat.yml` ("Engine Compatibility Matrix", nightly and manual via
    `workflow_dispatch`) runs the full integration suite against MariaDB 11.8, MySQL 8.4, TiDB v8.5.0
    and OceanBase CE 4.4.2.1 (`4.4.2.1-101000022026050611` tag) on independent runners
    (`scripts/wait_mysql.py` handles readiness and engine-specific setup: root password env vars,
    `docker_args` vs post-image `image_cmd` separation, TiDB root password, OceanBase literal-user
    strong password policy and `ob_query_timeout`), with per-leg summaries and logs. All five verified
    engines (MySQL 8.0.46, MySQL 8.4.13, MariaDB 11.8.10, TiDB v8.5.0, OceanBase CE 4.4.2.1) scored
    288/288 on the same final code snapshot on 2026-12-28 (Podman 4.9.3 on WSL2; MySQL 8.4 moved to
    the verified column in `docs/compatibility.md`).

### Security

- `aiomysql>=0.3` (fixes PYSEC-2026-1110) and `cryptography>=50` required; CI blocks known vulnerable runtime dependencies via `pip-audit`.
- Executable comments (`/*! ... */`) are blocked and JOIN subqueries in UPDATE/DELETE are scope-checked.

### Changed

- Replaced export/exchange TTL variables: `GATEWAY_MYSQL_EXPORT_MAX_TTL_HOURS`,
  `GATEWAY_MCP_EXPORT_TTL_SECONDS` and `GATEWAY_EXCHANGE_TTL_MINUTES` are removed and replaced by
  `GATEWAY_SHORT_CREDENTIAL_TTL_MINUTES` (minutes, shared by short-term export and exchange
  credentials, default 30) and `GATEWAY_LONG_CREDENTIAL_MAX_DAYS` (days, default 30). The admin
  issue form no longer accepts hours/weeks/months.

### Fixed

- Non-MySQL management stores (SQLite and PostgreSQL) previously only added missing columns and
  indexes, so VARCHAR length widening (`011` `setting_value` → 4096, `013` `source_ip` → 1024) and
  named `UniqueConstraint`s added after table creation were never applied on upgrades. Schema
  sync now widens PostgreSQL `VARCHAR` columns with `ALTER COLUMN ... TYPE` (never narrows) and
  creates missing named unique constraints as uniquely named `UNIQUE INDEX`es without table rebuilds.
  MySQL keeps idempotent replay of `migrations/*.sql` (errno 1050/1060/1061 tolerated) so existing
  repair and backfill behavior is unchanged.
- Masking rules follow column lineage through derived tables, CTEs, `UNION` branches, aliases and
  `SELECT` mixing named projections with `*`, including `*` provenance inside derived columns.
- Audit keyword filter also matches denial codes such as `MULTI_STATEMENT`, and `client_ip`.
- Loading databases on the datasource edit page probes with the connection values currently
  entered in the form (blank password keeps the stored one) and can be retried after failures.
- Admin session expiry on form pages returns to the originating page after re-login, and JSON
  admin endpoints receive JSON 401 responses instead of HTML login pages.
- `SECURITY` documents MFA and multi-admin RBAC accurately instead of stating they do not exist.
- In-flight manual AI report tasks (`AiReportService.close()`) are now cancelled and awaited before the
  management engine is disposed during shutdown, so report tasks cannot outlive `Services.close()`
  and keep issuing queries on disposed pools or closed event loops.
- Management-store `mysql` connections now apply `init_command="SET autocommit=0"` (matching the
  business `DataSourcePool`): on MySQL-protocol engines that ignore the handshake `autocommit=0`
  flag (notably OceanBase when used as a disposable test management store), ORM transactions and
  `SAVEPOINT` release in credential issuance no longer fail with `1305 savepoint does not exist`.
- Demo initialization SQL (`scripts/demo_init.sql`) begins with `SET NAMES utf8mb4` so the MySQL
  client does not double-encode Chinese sample rows under a POSIX/cp1252 default character set,
  and its customer name column is `real_name` so the built-in name masking rule (`real_name` /
  `full_name`) masks it automatically.
- Bilingual (zh-CN / en) runtime consistency fixes verified by black-box crawls and permanent
  regression tests:
  - MCP tool error `message`, handoff `notice` and truncation `hint` strings now honor
    `GATEWAY_MCP_LANGUAGE`: policy, scope, datasource/database resolution, argument validation,
    export issuance and DB-driver mapping errors use `t(...)` keys instead of raw `exc.message` or
    module-level Chinese constants (`app/mcp/pipeline.py` `_tool_error` also applies
    `translate_error` as a fallback).
  - AI report cron validation inner messages (previously producing mixed text such as
    `Invalid cron expression: 分钟字段超出范围...`) and AI report / LLM client error messages now use
    localized `t(...)` keys; background runs and stale-run messages resolve the report's locale
    explicitly via `using_locale(...)`.
  - Datasource health check tooltip errors (`HealthState.error` cached by a background loop) are
    now translated at render time for the viewer's locale via `translate_health_error` / Jinja
    global `health_error` instead of displaying cached Chinese text on English pages.
  - MySQL export wire (`:3307`) error packets and limit-abort reasons use localized messages under
    explicit `mcp_language` locale context (non-HTTP sessions otherwise default to `zh-CN`), and
    audit error messages for gateway-generated denials follow the actor's locale.
  - `/api/exchange` message language now follows `GATEWAY_MCP_LANGUAGE` by default when a bot sends
    neither `?lang=` nor `Accept-Language`; explicit `?lang=` or `Accept-Language` overrides it and
    no `gw_admin_lang` cookie is set on `/api/` requests.
  - `tests/unit/test_i18n.py` adds real MCP `en` / `zh` runtime error/notice/scope tests, policy /
    cron / LLM / export-session locale tests, `/api/exchange` locale precedence tests, health
    tooltip translation tests, and an English zero-CJK crawl over admin pages and invalid POSTs.

### Upgrade notes (0.0.1 → 0.1.0)

- **Back up the management database before upgrading.** On MySQL management stores, startup replays
  `migrations/001`–`018` idempotently (including `015`–`018` for MFA, device trust and RBAC/TLS columns).
- **Environment variable renames (breaking for `.env` files from 0.0.1):** replace
  `GATEWAY_MYSQL_EXPORT_MAX_TTL_HOURS`, `GATEWAY_MCP_EXPORT_TTL_SECONDS` and `GATEWAY_EXCHANGE_TTL_MINUTES`
  with `GATEWAY_SHORT_CREDENTIAL_TTL_MINUTES` (minutes) and `GATEWAY_LONG_CREDENTIAL_MAX_DAYS` (days).
  Old variables are ignored (`extra="ignore"`), so leaving them set silently falls back to the new
  defaults (30 minutes / 30 days). `.env.example` and `docker-compose.yml` already use the new names.
- **Admin sessions and MFA:** cookies issued before the idle-timeout change are invalidated once and
  require re-login. `GATEWAY_ADMIN_MFA_MODE` defaults to `change`: accounts without a TOTP binding can
  still sign in with password only (logged with a risk note). To force MFA for bound accounts on every
  sign-in set `GATEWAY_ADMIN_MFA_MODE=always`; `off` disables challenges.
- **Roles after upgrade:** every pre-existing admin becomes `super_admin`, so current automation and
  logins keep working. Use `/admin/admins` to create separate `operator` and `auditor` accounts for the
  team instead of sharing the super-admin login. `GATEWAY_ADMIN_USER` / `GATEWAY_ADMIN_PASSWORD` are
  still only used to create the very first admin when `admin_user` is empty.
- **Upstream TLS:** defaults to `disable` for all existing datasources — upgrading does not change
  connection behavior. Enable `require`/`verify_ca`/`verify_identity` explicitly per datasource on
  links crossing untrusted networks; test the connection in the admin UI after enabling.
- **Plaintext export:** `GATEWAY_ALLOW_UNMASKED_EXPORT` stays off by default. If you enable it,
  note that only `super_admin` can now grant token capability or issue plaintext credentials.
- **PostgreSQL management store:** if you run the management store on PostgreSQL with `asyncpg`
  installed, upgrade syncs widened column lengths and named unique constraints automatically; on
  upgrade check logs for `扩宽列` / `补齐唯一约束` counts. Duplicate data violating a newly added
  unique constraint would fail startup visibly rather than being ignored.
- **Rollback to 0.0.1:** rolling back the binary after `015`–`018` is schema-safe (added columns are
  ignored by 0.0.1), but 0.0.1 has no RBAC and treats every admin account as a full admin, so roles and
  disabled flags added in 0.1.0 would no longer be enforced after rollback.

## [0.0.1] - 2026-11-14

Initial open-source release.

### Added

- MCP-native database gateway (Streamable HTTP, stateless) with five tools:
  `list_datasources`, `describe_datasource`, `search_objects`, `execute_sql`,
  `issue_export_credential`.
- Four-level token scopes (datasource → database → table → column); `SELECT *` is
  rewritten to the allowed columns.
- AST-based default-deny SQL policy: DDL, `GRANT`, `CALL`, multi-statement, locking
  reads, `INTO OUTFILE` and writes without `WHERE` are blocked.
- Column masking: automatic keyword detection plus manual `mask/hash/null/off` rules.
- Fail-closed audit: intent is recorded before execution and queries are denied when
  the audit store is unavailable.
- MySQL wire-protocol export channel with short-lived, source-IP-bound credentials and
  automatic handoff for oversized MCP results.
- Dual-identity audit (principal + self-asserted actor) for agent platforms, with
  per-token actor policy.
- Short-lived credential exchange and an OpenClaw bridge plugin
  (`integrations/openclaw-baseward`).
- Bilingual (English / Chinese) admin console, MCP texts and documentation.
- SQLite management store by default; external MySQL or PostgreSQL optional.
- Docker Compose deployment with a non-root container image.
