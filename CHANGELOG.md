# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Admin MFA: an administrator can bind a TOTP authenticator by scanning a QR code on the
  settings page (manual key entry stays available as a fallback) and receives eight one-time
  recovery codes. Every sign-in records the browser fingerprint (hashed from request headers)
  and client IP in the new `admin_login_event` table; when that pair differs from a known
  successful sign-in, the current TOTP or a recovery code is required. A stolen password alone
  therefore cannot sign in from a new device. `GATEWAY_ADMIN_MFA_MODE`
  (`off` / `change` / `always`, default `change`) controls enforcement, and accounts without a
  bound authenticator are allowed through with a risk note in the audit log. TOTP time steps are
  persisted to reject replays (migration `015_admin_mfa.sql`).
- Controlled plaintext export: `GATEWAY_ALLOW_UNMASKED_EXPORT` (default off) plus a per-credential
  `mask_mode`. An admin can check "plaintext export" when issuing a credential, or grant the
  capability to a token so an agent may call `issue_export_credential(..., unmask=true)`; the
  exemption only skips masking for that credential's MySQL connections. MCP calls stay masked,
  authorization/policy/quotas still apply, and every query audit records `mask_mode`
  (migration `014_unmasked_export.sql`).
- AI audit reports: once enabled on the settings page, the gateway calls an OpenAI-compatible
  endpoint on a 5-field cron schedule (Asia/Shanghai) or on demand from the AI reports page, over
  a configurable lookback window (1-720 hours, default 24). The API key is encrypted with a
  purpose-derived subkey and never appears in logs or audits. Reports highlight bulk exports,
  dangerous statements (`DROP` / `TRUNCATE` / `ALTER` / `CREATE`), bulk writes and access to
  masked (sensitive) tables; statement types and touched table names are derived locally, so raw
  SQL never leaves the gateway. Scheduled slots are deduplicated across replicas through a unique
  `slot_key`, stale runs are failed after 30 minutes, and every generation is audited as
  `event_type=ai_report`.
- New `ai_report` table (migration `010_ai_report.sql`).
- The AI report system prompt is editable on the settings page (blank restores the built-in
  default, up to 4,000 characters, with the default viewable inline). The built-in defaults come
  in Chinese and English and switch automatically: manual runs use the UI language at trigger
  time, scheduled runs use the UI language of the last save of the AI settings card, and the
  localized user message follows the same language; a custom prompt overrides both. Prompt
  changes are audited as length summaries instead of full text. `system_setting.setting_value`
  is widened to 4,096 characters (migration `011_setting_value_4096.sql`).
- AI report content is rendered as sanitized Markdown on the detail page (raw HTML stays escaped
  and dangerous link schemes are dropped); the raw Markdown download is unchanged.
- `httpx` is now a direct runtime dependency for the OpenAI-compatible client.

- Datasources get a periodic health check: every enabled datasource is probed with `SELECT 1`
  on a temporary connection, and the datasources page shows its latest status as an icon, with
  the check time and error detail in the hover tooltip. The interval is set on the settings page
  and takes effect without a restart; the
  bootstrap default comes from `GATEWAY_DATASOURCE_HEALTH_INTERVAL_SECONDS` (60 seconds,
  `0` disables). Results are informational only and never gate queries.
- Export credentials are split into short-term and long-term kinds. Short-term credentials
  (agent auto-issue and admin-issued) use a random account name and a lifetime fixed by the new
  `GATEWAY_SHORT_CREDENTIAL_TTL_MINUTES` (minutes, default 30; the same setting is the default
  for `sc_` exchange credentials). Long-term credentials accept a custom account name, keep a
  random password, and require a day-level lifetime capped by the new
  `GATEWAY_LONG_CREDENTIAL_MAX_DAYS` (default 30 days). The admin issue page offers both kinds,
  and the credentials list carries a kind badge.
- Long-term export credentials can be renewed with one click: the expiry restarts from the current
  time using the lifetime configured at issue (or the last renewal), which is now persisted in the
  new `lifetime_days` column (migration `012_credential_lifetime.sql`). Their bound source IP can
  also be edited without rotating the account or password. Short-term credentials keep their fixed
  lifetime and immutable binding.
- Credentials issued or edited in the admin console can bind multiple source IPs (comma or newline
  separated, up to 20), matched entry by entry at handshake; the `source_ip` column is widened to
  1,024 characters (migration `013_credential_source_ips.sql`). MCP auto-issued credentials still
  bind the single requesting IP.
- API tokens accept an optional expiry at creation and expose expiry and last use in the admin
  console. Expired tokens are rejected for MCP authentication, their outstanding short/export
  credentials are rejected, and they cannot issue new derived credentials; `last_used_at` writes
  are coalesced over 60 seconds.
- The compose file and `.env.example` now cover every runtime setting, with a unit test preventing
  future configuration drift.
- `requirements.txt` is generated from `pyproject.toml` by `scripts/sync_requirements.py`; CI checks
  the generated file before running the dependency audit.
- `GATEWAY_AUDIT_REQUIRE_SERVER_BACKEND` refuses to start when the management store (and the
  fail-closed audit log) is SQLite; a prominent warning is logged when SQLite is used.
- Retention cleanup now records its last successful run and performs a startup catch-up when
  overdue, so processes that restart more often than once per day still enforce retention.
- `GATEWAY_MCP_QUERY_TIMEOUT_SECONDS` (default 30) bounds every MCP statement: on expiry the
  upstream query is killed and the connection is discarded.
- `GATEWAY_MCP_WRITE_MAX_AFFECTED_ROWS` (default 1000) rolls back an UPDATE/DELETE that
  affects more rows than the cap and reports `WRITE_LIMIT_EXCEEDED`.
- UPDATE/DELETE whose WHERE clause is always true (`WHERE 1=1`, `WHERE TRUE`) are denied as
  `NO_WHERE`.
- MCP admission control: `GATEWAY_MCP_MAX_CONCURRENT` (default 32) and
  `GATEWAY_MCP_MAX_CONCURRENT_PER_TOKEN` (default 4) cap in-flight tool calls, and
  `GATEWAY_MCP_RATE_LIMIT_PER_MINUTE` (default 120) caps a token's calls per 60-second
  window. Over-limit calls fail fast with `TOO_MANY_CONCURRENT` / `RATE_LIMITED` instead of
  queueing.
- Business datasource pool sizing is configurable via `GATEWAY_DATASOURCE_POOL_SIZE`,
  `GATEWAY_DATASOURCE_POOL_MAX_OVERFLOW` and `GATEWAY_DATASOURCE_POOL_RECYCLE_SECONDS`
  (previously hard-coded to 5/5/3600).
- Every HTTP response carries `X-Request-ID` (inbound ids are validated and reused), and the id
  is attached to log records and reused for the call's audit rows.
- `GATEWAY_LOG_FORMAT=json` emits one JSON object per line for log shippers.
- `/readyz` reports management-store readiness without the export-channel details carried by
  `/healthz`.
- `GATEWAY_METRICS_ENABLED` serves Prometheus metrics at `/metrics`: HTTP count/latency, MCP
  tool outcomes, in-flight calls and datasource pool occupancy. It is off by default.
- Admin sign-in is throttled per username+client IP: `GATEWAY_ADMIN_LOGIN_MAX_ATTEMPTS`
  (default 5) failures inside `GATEWAY_ADMIN_LOGIN_WINDOW_SECONDS` (default 300) lock that
  pair for `GATEWAY_ADMIN_LOGIN_LOCK_SECONDS` (default 900) and return 429. Successful
  sign-ins clear the counter, and every success, failure and locked rejection is audited as
  `admin_login` with the client IP and request id.
- Every HTTP response now carries `X-Content-Type-Options`, `X-Frame-Options`,
  `Referrer-Policy` and a strict `Content-Security-Policy` whose per-request nonce allows the
  admin's single inline script; `Strict-Transport-Security` is added when
  `GATEWAY_COOKIE_SECURE=true`.
- Admin HTML pages are sent with `Cache-Control: no-store`, `Pragma: no-cache` and
  `Cross-Origin-Opener-Policy: same-origin`, and every response carries a restrictive
  `Permissions-Policy`. Admin sessions now idle out after
  `GATEWAY_ADMIN_SESSION_IDLE_MINUTES` (default 30) without activity; browser activity
  silently renews the signed cookie, while the absolute lifetime stays 8 hours. Cookies
  issued before this change lack the activity timestamp and are invalidated once, so
  admins sign in again after upgrading.
- The compose deployment now runs with a read-only root filesystem (only `/data` and `/tmp`
  are writable), `no-new-privileges`, all Linux capabilities dropped, `init`, and a 30-second
  graceful shutdown. The runtime image no longer installs `curl`; its healthcheck uses the
  bundled Python, shrinking the image and its vulnerability surface.
- Manual export credentials issued in the admin console now follow the per-database read/write
  policy: writable databases accept INSERT/UPDATE/DELETE subject to the existing WHERE, row-cap
  and timeout rules, while agent-issued credentials stay read-only. The admin issuance form
  accepts lifetimes in hours, days, weeks or months (a month is 30 days) and
  `GATEWAY_MYSQL_EXPORT_MAX_TTL_HOURS` now defaults to 720.
- The audit list carries a Client IP column, and the keyword filter now also matches `client_ip`,
  so entries denied by the IP allowlist can be found by address instead of opening each detail page
  to read it.

### Security

- `aiomysql` is now required at `>=0.3` (fixes PYSEC-2026-1110, where a malicious MySQL
  server could read arbitrary files from the gateway host) and `cryptography` at `>=50`
  (PKCS#7 oracle, certificate path-building and bundled OpenSSL fixes).
- CI runs `pip-audit --strict -r requirements.txt`, so a known vulnerability in a runtime
  dependency blocks merges instead of waiting for the next manual review.

### Changed

- MCP authentication and admission-control errors and `/api/exchange` errors now use the same
  `{"error": {"code", "message", "request_id"}}` structure as tool errors, reusing the inbound or
  generated `X-Request-ID` instead of returning inconsistent payloads or blank request ids.
- The datasources list drops the address column; connection details stay available on the edit page.
- `GATEWAY_MYSQL_EXPORT_MAX_TTL_HOURS`, `GATEWAY_MCP_EXPORT_TTL_SECONDS` and
  `GATEWAY_EXCHANGE_TTL_MINUTES` are replaced by `GATEWAY_SHORT_CREDENTIAL_TTL_MINUTES` (shared by
  all short-lived credentials) and `GATEWAY_LONG_CREDENTIAL_MAX_DAYS`; the admin issue form no
  longer accepts hours/weeks/months.

### Fixed

- The audit keyword filter now also matches the denial reason, so a denial code such as
  `MULTI_STATEMENT` can be searched from the audit page.

- Loading the database list on the datasource edit page now probes with the connection values
  currently entered in the form (a blank password keeps the stored one), so a datasource saved
  with a broken connection can be repaired and re-read before saving; a failed read no longer
  disables the button and blocks the retry.

- Masking rules now follow column lineage through derived tables, CTEs and `UNION`
  branches, so aliasing a sensitive column (for example
  `SELECT * FROM (SELECT phone AS p FROM users) x`) no longer bypasses masking.
  Mixing a named projection with `*` (`SELECT phone AS p, * FROM users`) is covered
  as well.

- AI audit reports no longer fail because of a transient model response: the completion budget
  is raised to 8,192 tokens (thinking models draw reasoning tokens from the same budget and a
  3,000-token cap left the report body empty), responses whose `content` arrives as text parts
  are parsed, and transport errors, `408`/`409`/`425`/`429`/`5xx` replies and empty bodies are
  retried up to three times with backoff (honouring `Retry-After`). A budget that is still
  exhausted now reports `finish_reason=length` instead of "empty content".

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