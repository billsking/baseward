# Security policy

[English](SECURITY.md) | [简体中文](SECURITY.zh-CN.md)

This document describes BaseWard's security model, the controls implemented today, its **known limitations**, and how to report a vulnerability.

If you are about to point the gateway at real data, read section 4 "Known limitations" and section 5 "Secure deployment baseline" first. Several of these limitations are design trade-offs, not defects waiting to be fixed; treating them as safe by default will cause problems.

## 1. Supported versions

| Version | Security updates |
| --- | --- |
| [Latest released minor version](https://github.com/billsking/baseward/releases/latest) and its patches | Supported |
| Earlier minor versions | Upgrade to receive security fixes. No separate backports. |

Before `1.0.0` the project is in early public `0.x` development: minor upgrades can carry breaking changes such as environment variable renames. Read the Upgrade notes for the target release in `CHANGELOG.md` before upgrading.

The gateway is a stateful service (management database + master key). Before upgrading, read the upgrade and migration notes in the README and back up the management database.

## 2. Reporting a vulnerability

- Report privately through the repository's **Security → Advisories → Report a vulnerability**; do not open a public issue and do not post exploit details in a Discussion.
- If GitHub private reporting is unavailable, email **billsking@qq.com** with the subject prefix `[BaseWard security]`; the same discretion applies — no public issues, no exploit details in Discussions.
- Please include: affected versions, reproduction steps, impact (whether reads/writes can cross datasources or tokens, whether masking or audit can be bypassed), and the deployment shape you used to verify it.
- Maintainer targets: acknowledge receipt within 5 business days, and provide a fix or mitigation within 30 days. Once the fix ships you are credited in the advisory (unless you ask to remain anonymous).

## 3. Threat model

### 3.1 Protected assets

- Upstream datasource passwords (encrypted at rest)
- MCP tokens and their four-level authorization scopes
- Export credentials (short-lived MySQL accounts)
- Audit logs (including full SQL literals and request origin)
- Admin sessions

### 3.2 Trust boundaries

| Boundary | Notes |
| --- | --- |
| AI client → `POST /mcp` | Bearer token authentication; the caller is treated as "possibly manipulated, possibly compromised" |
| Gateway → upstream database | Uses the datasource's own account; the gateway is not a replacement for database privileges |
| Gateway → management database | Stores encrypted credentials, token hashes and audit records |
| Browser → `/admin` | Admin session + CSRF |
| Export client → `:3307` | MySQL protocol + short-lived credentials; source IP allowlist |

### 3.3 Assumed attackers

- A client holding a valid but restricted token, trying to read unauthorized databases/tables/columns;
- An AI client controlled by prompt injection or a malicious plugin, trying to run writes, DDL or bulk exports;
- A host on the same network segment that can reach the gateway's ports but holds no token;
- A client that obtained an export credential and tries to widen the usable databases or extend its validity.

### 3.4 Explicitly out of scope

- The upstream database, management database, host machine or master key itself is already compromised;
- A DBA with database superuser privileges bypassing the gateway to read data directly;
- An admin deliberately exporting or leaking data (audit only leaves a trace, it does not prevent it);
- Gateway policy being bypassed because the upstream account itself is over-privileged;
- Side channels, supply-chain poisoning, physical access.

## 4. Known limitations (with code evidence)

The entries below list, one by one, the capabilities the **current version genuinely does not have**, the code evidence, and workable mitigations. The basis for each judgement is the code itself, not a documentation guarantee.

### L1. The gateway's inbound listeners do not provide TLS

- **Status**: MCP and the HTTP admin console are served by uvicorn over plaintext HTTP; there is no certificate or inbound TLS listener configuration in the repository. The export channel `:3307` likewise does not serve TLS, and client examples pass `useSSL=false` / `ssl_disabled=True`. **Upstream (gateway → business database) TLS is supported per datasource since 0.1.0**: `tls_mode` is `disable` (default), `preferred`, `require`, `verify_ca` or `verify_identity`, with optional PEM `tls_ca` (`app/datasources/tls.py`). Strict modes verify that the session actually negotiated TLS and never fall back to plaintext silently.
- **Impact**: Inbound tokens, SQL, query results and admin session cookies still cross untrusted links in plaintext unless a proxy terminates TLS; on the upstream side, leaving the default `disable` means cross-subnet database traffic is also plaintext.
- **Mitigation**: Terminate TLS in a reverse proxy in front of the gateway with `GATEWAY_COOKIE_SECURE=true`; bind the export port to a private interface only and restrict sources; enable `require` / `verify_ca` / `verify_identity` on datasources whose links cross untrusted network segments.
- **Not currently planned**: built-in HTTPS termination inside the gateway process or server-side TLS on `:3307` (terminate inbound TLS at the reverse proxy and restrict export links at the network layer).

### L2. The master key cannot be rotated

- **Status**: `GATEWAY_MASTER_KEY` encrypts datasource passwords with AES-256-GCM and derives masking and session subkeys through HKDF-SHA256 (`app/security/crypto.py`, `app/services.py:53`). There is no code path for re-encrypting or switching the master key; the README's "Known limitations" also states that rotation is not supported in the first phase.
- **Impact**: Once the master key leaks, every stored datasource password must be treated as leaked; recovery means resetting the master key and re-entering every datasource, which also invalidates all sessions and export credentials. If the master key is lost, the stored passwords are unrecoverable.
- **Mitigation**: Keep it offline, separate from database backups, and distribute it to the smallest possible number of people; periodically verify that the backup can be restored.
- **Fix direction**: introduce a key version number and lazy re-encryption (not implemented yet).

### L3. Application-layer policy is not a replacement for database least privilege

- **Status**: The SQL policy engine is AST-based default deny (`app/policy/engine.py`), but the upstream database is still accessed with the datasource's own account.
- **Impact**: If the datasource account holds `DROP`/`GRANT`/cross-database privileges, any policy bypass (a parser defect, syntax not covered) lands directly on those real privileges.
- **Mitigation**: Use an account with only `SELECT/SHOW` for read-only sources; grant DML on the necessary tables only for writable sources; do not connect with a high-privilege account.

### L4. Masking lineage is limited to parsed query structure

- **Status**: Masking follows column lineage through nested derived tables, CTEs, `UNION` branches, aliases and mixed named/`*` projections (`app/masking/engine.py`). It does not parse the internal logic of stored procedures or functions; expressions outside the supported lineage rules still rely on conservative rule merging or automatic keywords. UNION branches are matched by output position; when a branch has an unresolved wildcard, the gateway blocks that query rather than guessing the column layout. Use explicit projection columns.
- **Impact**: Complex expression semantics can produce unexpected rule selection, and conservative fallback may over-mask. The gateway does not replace controls inside database routines.
- **Mitigation**: For sensitive tables, prefer the double safety net of "automatic keywords + manual rules"; regression-test with real SQL before going live and keep database privileges least-privileged.

### L5. No row-level permissions

- **Status**: Token authorization is a four-level allowlist over datasource/database/table/column (`app/tokens/`, `app/policy/scope.py`); there is no row-level filtering.
- **Impact**: Table access means access to every row in that table; isolation by tenant or region cannot be expressed at the gateway layer.
- **Mitigation**: Create views or separate datasource accounts for different groups; implement row-level security on the upstream database where needed.

### L6. One non-expired enabled token per user, with no automatic rotation

- **Status**: Tokens are stored as SHA-256 hashes and disabling one takes effect immediately. An optional `expires_at` can be set at creation; expired tokens are rejected, and their short and export credentials are rejected as well. The admin list shows expiry and `last_used_at` (writes are coalesced over 60 seconds). Tokens without an expiry remain valid indefinitely, and there is no automatic rotation or multiple concurrently active tokens for one user.
- **Impact**: A leaked token without an expiry stays valid until it is disabled or deleted; you cannot issue several tokens for different purposes to the same user in parallel.
- **Mitigation**: Set an expiry appropriate to the token's purpose, manage tokens like passwords, and disable and recreate immediately on suspected leakage; never write them into the code repository or logs.

### L7. Rate limiting does not cover every authentication path

- **Status**: Admin sign-in is throttled and temporarily locked per username + client IP after repeated failures. MCP has global/per-token concurrency caps and a per-token fixed-window rate limit; the export channel has connection, query and concurrency quotas. There is no separate failed-login lockout for MCP bearer authentication or export MySQL authentication.
- **Impact**: Those authentication paths can still receive online guessing attempts, and fixed-window MCP limits are not a distributed rate limiter across multiple processes.
- **Mitigation**: Keep source IP allowlists enabled, apply additional IP rate limiting at the reverse proxy/network layer for internet-adjacent deployments, and use the audit fields `duration_ms` and `row_count` for anomaly alerting.

### L8. HSTS depends on deployment configuration

- **Status**: Responses include `Content-Security-Policy` (with a per-request nonce), `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy` and `Permissions-Policy`; admin HTML also disables caching. `Strict-Transport-Security` is emitted only when `GATEWAY_COOKIE_SECURE=true`, and the gateway itself still provides no TLS listener.
- **Impact**: Deployments that terminate HTTPS but leave `GATEWAY_COOKIE_SECURE=false` do not receive HSTS from the gateway and cannot safely use Secure admin cookies.
- **Mitigation**: Terminate TLS at a trusted reverse proxy and set `GATEWAY_COOKIE_SECURE=true`; expose the admin console only to trusted networks.

### L9. The export password is shown only once

- **Status**: The export credential password is 192 random bits and appears only once, in the issuance response; the server keeps only the hexadecimal `SHA1(SHA1(password))` used by `mysql_native_password` (`app/security/crypto.py:101`, `app/credentials/service.py:400`).
- **Impact**: A lost password cannot be recovered; the only option is to revoke and reissue. Sessions already connected continue until the credential expires or is revoked.
- **Mitigation**: Write it into the caller's secret management immediately after issuance; do not let connection strings end up in logs or tickets.

### L10. Export credentials bind to an exact source IP

- **Status**: A credential can be bound to a source IP, and the comparison is an exact match (`app/credentials/`).
- **Impact**: Authentication fails when the client goes through NAT or its egress IP changes.
- **Mitigation**: Bind the client's fixed egress IP, or leave the binding empty and rely on a network-layer allowlist.

### L11. Each datasource maps to one instance

- **Status**: One datasource maps to one host plus one set of credentials; multiple databases are expressed through the accessible-databases list (`app/datasources/databases.py`).
- **Impact**: `execute_sql` can join databases on one datasource. Distinct instances require separate datasources.
- **Mitigation**: Authorize `join_query` only for specific tokens and approved directions of key transfer. See section 5.1.

### L12. MCP cannot bound upstream rows scanned

- **Status**: MCP statements have a wall-clock timeout (`GATEWAY_MCP_QUERY_TIMEOUT_SECONDS`, default 30 seconds), and oversized UPDATE/DELETE statements are rolled back (`GATEWAY_MCP_WRITE_MAX_AFFECTED_ROWS`, default 1000). `execute_sql` results are truncated at row/byte caps and can hand off to an export credential (`GATEWAY_MCP_RESULT_MAX_ROWS`, `GATEWAY_MCP_RESULT_MAX_BYTES`); the export channel has row, time and concurrency quotas. `execute_sql` does not inject a `LIMIT`. `join_query` uses `LIMIT L+1` to detect left overflow, but the server may scan more rows.
- **Impact**: A large SELECT can still make the upstream database perform substantial work before rows arrive, and write row limits are enforced only after the statement reports its affected-row count. Setting either MCP limit to `0` removes that protection.
- **Mitigation**: Keep the MCP timeout and write cap enabled, set `max_execution_time`/`max_statement_time` on the upstream database where supported, monitor the audit fields, and retain separate export quotas.

### L13. Audit records can be purged by a super admin

- **Status**: Audit records are kept for 180 days by default and purged automatically every day. Since 0.1.0, manual purge and retention changes in the console are restricted to the `super_admin` role (`operator` and `auditor` are rejected by RBAC and audited as `admin_account`). Admin accounts cannot be hard-deleted from the console (disabling replaces deletion) so `admin_login_event` history is not cascade-deleted. A `super_admin` can still purge audit records from the UI or modify the management database directly.
- **Impact**: A super administrator can still delete traces, including records of their own actions; gateway audit rows live in the management database and are not WORM storage.
- **Mitigation**: Grant `super_admin` to very few people (use `operator` for daily operations and `auditor` for read-only review); ship audit logs to separate append-only storage and restrict direct access to the management database.

### L14. MFA is optional, and unbound accounts can still sign in with password only under the default mode

- **Status**: Admins can bind a TOTP authenticator in Settings (QR code or manual secret) and receive 8 one-time recovery codes. Sign-ins record browser fingerprint and IP for known-device checks; `GATEWAY_ADMIN_MFA_MODE` (`off` / `change` / `always`, default `change`) controls enforcement. Under default `change`, accounts with TOTP bound must pass a second factor on unrecognized devices/IPs, but **accounts without a bound authenticator can still sign in with password alone** (with a risk note in audit); even `always` challenges only accounts that have bound TOTP. The console supports multiple admins and three RBAC roles (`super_admin` / `operator` / `auditor`). Sessions have an 8-hour absolute lifetime and 30-minute default idle timeout; password changes, role changes, disabling and password resets bump `session_version` to invalidate old sessions immediately.
- **Impact**: If `GATEWAY_ADMIN_MFA_MODE` is left at `change` and an admin has not bound TOTP, a stolen password alone can sign in. RBAC does not protect a `super_admin` account against credential theft itself.
- **Mitigation**: Bind TOTP for every admin in production and set `GATEWAY_ADMIN_MFA_MODE=always` as part of deployment acceptance (or enforce a second factor via an SSO reverse proxy); give each team member their own `operator` / `auditor` account rather than sharing `super_admin`.

### L15. Single process, no built-in high availability

- **Status**: MCP, the admin console and the export channel share one uvicorn process; connection pools are isolated per datasource.
- **Impact**: A process crash or a misconfigured master key affects all channels at once; multi-replica deployments need extra thought about the export port and audit writes.
- **Mitigation**: Let the orchestration system handle restarts and health checks; back up the management database before upgrading.

### L16. Policy behavior across the MySQL protocol family has been measured on only some engines

- **Status**: SQL parsing is pinned to the MySQL dialect (`app/policy/engine.py`); the system-schema exclusion list is a single lowercase set `mysql` / `information_schema` / `performance_schema` / `sys` / `metrics_schema` / `oceanbase` (`app/datasources/databases.py`), and every information_schema read goes through `exclude_system_schemas()` for a case-insensitive comparison. Default deny is **fail-closed**: unparseable SQL and statements degrading to `exp.Command` are always denied. On current 0.1.0 code, the full integration suite passed in full on 2026-12-28 on MySQL 8.0.46, MySQL 8.4.13, MariaDB 11.8.10, TiDB v8.5.0 and OceanBase CE 4.4.2.1 (**288/288 each**; per-engine environments and commands in [docs/compatibility.md](docs/compatibility.md)). OceanBase's two deployment prerequisites are in L17 below; MySQL 5.7, Percona, Aurora/RDS, PolarDB, TDSQL, GoldenDB and GaussDB(for MySQL) are still unmeasured.
- **Impact**: On measured engines the risk runs toward **narrowed functionality** (vendor-specific statements denied) and **metadata noise**, not policy bypass. Uppercase system schemas on TiDB (`INFORMATION_SCHEMA` etc.) and OceanBase's own schemas (`oceanbase` etc.) previously appeared in object lists as metadata noise rather than privilege leaks (token scopes still applied). The list now includes those engines' system schemas with case-insensitive comparison: direct assertions for the list and predicate live in `tests/unit/test_system_schemas.py`, and since 2026-12-28 the 288-test integration suite containing that fix has also re-run green on all five engines (assertions that `metrics_schema`/`oceanbase` names never appear remain at the unit level). Engine-internal schemas outside the list (such as `__recycle_bin__`) are still not excluded. Unmeasured engines must be checked per the compatibility document; unverified does not mean verified.
- **Mitigation**: Before connecting a non-reference engine, point the integration suite at the target engine and run it once (needs `CREATE/DROP DATABASE` privileges; `.github/workflows/compat.yml` also provides nightly/manual runs for MariaDB, MySQL 8.4, TiDB and OceanBase), check the checklist in [docs/compatibility.md](docs/compatibility.md), and record passes in its status table. Grant upstream accounts least privilege according to what the datasource actually needs.

### L17. OceanBase ignores the autocommit-off flag in the handshake (fixed in the connection pool)

- **Status**: Writes run inside `async with engine.begin()` (`app/mcp/pipeline.py:258-263`); when the audit write fails, the exception escaping that block is what rolls back the upstream write. Connected sessions on MySQL 8.0.46, MariaDB 11.8.9 and TiDB v8.5.0 report `@@autocommit = 0` (the client requests autocommit-off during the handshake), so the rollback works; OceanBase CE 4.4.2.1 was measured at `@@autocommit = 1`: it does not accept that flag in the handshake, each statement commits as soon as it finishes, and `ROLLBACK` becomes a no-op. In the before-fix comparison experiment running the same `UPDATE` plus a forced rollback, MySQL and TiDB still held the original value while OceanBase already held the new one.
- **Impact**: Before the fix, if the audit result update failed on OceanBase, the caller received `AUDIT_UNAVAILABLE` and the audit row status was `error`, **but the write had already landed in the upstream database**. The policy decision itself was not bypassed (the statement still went through parsing, scoping and masking); what failed was the guarantee that "if audit is unavailable, the write does not take effect". After the fix, that guarantee holds again on OceanBase.
- **Mitigation**: The connection pool runs `SET autocommit=0` at connect time (the `init_command` in `app/datasources/pool.py`), which is a no-op on the other three engines. Regression coverage is `tests/integration/test_pipeline_failclosed.py::test_pool_session_has_autocommit_off` and `tests/unit/test_datasource_pool.py`; after the fix, the full integration suite was re-run on OceanBase with 243 passed. The second prerequisite is OceanBase's default 10s `ob_query_timeout`: large result-set reads are cut off by it, so raise it per datasource when connecting (it was 600s for the measured run; see [docs/compatibility.md](docs/compatibility.md)).

### L18. End-user (actor) identity is self-asserted, not verified

- **Status**: P1 actor identity comes from the `X-BaseWard-Actor-*` request headers parsed at the MCP edge (`app/security/mcp_auth.py`); the trust level is fixed to `asserted` (`app/security/actor.py:23,31`). There is no signature and no DingTalk callback verification. Short-lived credential exchange (`app/exchange/`) binds an asserted actor to a credential, but binding is not verification.
- **Impact**: The credential holder (for example the bot operator) can assert any end-user identity, including someone else's; the audit records who the platform *claimed*, not a cryptographically verified actor. A `require` token guarantees an actor is *present*, not that it is *true*. A personal (`ignore`) token pasted into a bot platform without integration is indistinguishable from the owner's own use.
- **Mitigation**: Issue `require` tokens only to trusted intermediary platforms, and treat `asserted` audit rows as accountable-to-the-platform rather than non-repudiable. Prefer `exchange` tokens for bot platforms so the host holds no permanent data-access credential (see L20). Verified identity (registered-agent HMAC or DingTalk callback signature) is planned for P2/P3 and is not implemented here. See [docs/actor-identity.md](docs/actor-identity.md) and [docs/exchange-credential.md](docs/exchange-credential.md).

### L19. Actor identity is audit-only; authorization still uses the credential owner's scope

- **Status**: Every policy decision evaluates `principal.scope` (`app/mcp/pipeline.py:117`); the actor is written to the audit but never participates in authorization, and `Principal` carries no per-actor permissions (`app/security/principal.py`).
- **Impact**: An end user behind a bot effectively exercises the credential owner's data permissions. The audit can answer "who queried", but cannot prevent "Li Si querying data that Zhang San may access but Li Si should not".
- **Mitigation**: Scope the credential owner's token to the minimum data the bot should expose to all of its users. Per-actor authorization (actor-to-user mapping with scope intersection) is a P3 item and is not implemented here. Short-lived credentials inherit the exchange token's scope snapshot, so they narrow lifetime and exposure but do not differentiate permissions per actor.

### L20. An exchange token can mint credentials for any actor

- **Status**: `POST /api/exchange` accepts any valid actor assertion from the holder of an `exchange` token and mints a short credential bound to that actor (`app/exchange/routes.py`, `app/exchange/service.py`). The exchange token itself is rejected at the MCP edge (`403 exchange_only`) and cannot issue export credentials.
- **Impact**: Whoever holds the exchange token can impersonate any end user in the audit and obtain that user's short credential. The data reachable is still capped by the exchange token's scope, so this is an audit-integrity and credential-proliferation risk rather than a privilege escalation beyond that scope.
- **Mitigation**: Each short credential is bound to the exchange caller's source IP and to one actor, inherits a scope snapshot, expires (default 15 minutes, max 60), and is superseded when the same actor exchanges again; expired rows are purged daily. Keep the exchange token on the trusted agent host only, enforce the MCP IP allowlist, and monitor `exchange_issue` volume in the admin audit. Revoking, disabling or expiring the exchange token immediately invalidates its outstanding short credentials (`PARENT_TOKEN_DISABLED`).

## 5. Secure deployment baseline

Minimum requirements:

1. **Network**: Keep the gateway, management database and upstream databases in a controlled private network; do not expose the admin console to the public internet; bind the export port to a private interface only (`GATEWAY_EXPORT_BIND`) and do not publish it as `0.0.0.0:3307`.
2. **TLS**: TLS termination (a reverse proxy) in front of the gateway is mandatory; set `GATEWAY_COOKIE_SECURE=true`.
3. **Credentials**: Inject `GATEWAY_MASTER_KEY` and `GATEWAY_ADMIN_PASSWORD` from secret management; do not use default values and do not write them into images or the repository; keep an offline backup of the master key.
4. **Database accounts**: Grant the upstream account least privilege; grant the management database account access to the `db_gateway` schema only.
5. **Source restrictions**: Configure source IP allowlists for MCP and export; when the gateway faces the internet directly, do not rely on `X-Forwarded-For` unless you have confirmed that only a controlled reverse proxy can set that header.
6. **Audit**: Treat the audit store as sensitive data, restrict access and encrypt backups; set the retention period to your compliance requirements.
7. **Upgrades**: Back up the management database before upgrading; after upgrading, check the migration version and `healthz`.

## 5.1 Cross-instance join query (opt-in, disabled by default)

- **Authorization and direction.** The tool is off by default. Only an [explicit route](docs/configuration.md#gateway_mcp_join_routes) permits keys to flow to a right database. It binds a token ID and non-reusable `route_subject_id`, both datasource IDs, databases, tables, keys and the right endpoint. Pin the left host and port as well to prevent a replacement source inheriting the route. A hostname alone cannot establish server identity. Withdraw and review routes before changing endpoints, DNS mappings or upstream accounts. Use `verify_identity` across networks.
- **Exposure.** The right database sees distinct non-null keys even when results omit them. Its logs may retain these values. The gateway binds driver parameters and records the right SQL template and per-batch key counts without bound values or result rows. Left audit records contain the original SQL and literals. Restrict access to database logs on both sides, the management store, audit details and backups.
- **Least privilege.** A route grants no reads and cannot prevent a client with independent read access from moving data itself. Restrict both upstream accounts and the token to required databases, tables and columns, including hidden keys, filters and sort columns. Masked columns cannot filter or order the left query. Virtual and stored generated columns are excluded on both sides to avoid indirect access to restricted fields. Automatically detected sensitive keys are rejected even with an `off` override. Name-based detection can miss sensitive business identifiers, so review the meaning and actual data of every proposed key. Both keys must have the same `INT` or `BIGINT` type and signedness. The right key needs a complete single-column unique index with visibility confirmed through `IS_VISIBLE` or `IGNORED`.
- **Revocation.** The gateway rechecks credentials, routes, datasource configuration, database exposure, grants and masking rules after left checkout, before each right batch, after right checkout and before returning. Normal tokens use current grants. Short credentials retain their issue-time scope. Revoke an existing short credential or disable its parent to stop it. A failed recheck returns `JOIN_ACCESS_CHANGED`. Changes can still race with sending a query, and already transmitted keys cannot be recalled.
- **Failures.** Admission through success audit shares one deadline, with separate bounded cleanup and failure auditing. Timeout or cancellation stops further batches and triggers a best-effort abort of an active business query. The work-byte budget cannot strictly cap process RSS. Failed audit intent blocks upstream reads. Unconfirmed success audit blocks result delivery. Failures return no partial results or export credential.

## 6. Security invariants

Breaking any of the following behaviors is treated as a security vulnerability:

- Data from unauthorized databases/tables/columns must never appear in MCP responses or export results;
- `SELECT *` must be rewritten to the set of columns the token allows;
- SQL that cannot be parsed, or whose ownership cannot be determined, must be denied rather than allowed through;
- When the audit write fails, the query must be blocked (`AUDIT_UNAVAILABLE`); "execute first, backfill the audit later" is not allowed;
- Plaintext tokens, datasource passwords and export passwords must never appear in application logs;
- Once an export credential expires or is revoked, new connections must be rejected immediately.
- An `exchange` token must never reach a datasource query or an export issuance;
- Once a short credential expires, is revoked, is used from a different source IP, or loses its parent token, requests must be rejected immediately.

## 7. Testing and scanning status

- Tests are split into five parts: `tests/unit` (no external database needed, covering policy, four-level scopes, masking lineage, RBAC, schema sync and TLS settings), `tests/integration` (requires a test MySQL-family server, including MySQL management migrations and ORM column parity checks), `tests/browser` (admin form serialization and script behavior in real Chromium), `tests/management` (management-store upgrade and access tests against a disposable PostgreSQL when `TEST_PG_URL` is set), plus TypeScript type checking and `vitest` for the OpenClaw bridge plugin.
- PR/push CI covers Ruff, `pip-audit --strict` and generated-file drift checks, Python 3.12/3.13 unit tests (75% coverage gate), Chromium browser tests, OpenClaw type-check and tests, PostgreSQL 16 management-store tests and MySQL 8.0 integration tests. `.github/workflows/compat.yml` (nightly schedule and manual dispatch) additionally runs the integration suite against MariaDB 11.8, MySQL 8.4, TiDB v8.5.0 and OceanBase CE 4.4.2.1.
- There is currently **no** SAST, fuzzing or independent penetration test report configured; tests and dependency scanning do not amount to a completed security audit.
- The export channel depends on `mysql-mimic==3.0.5` and carries two protocol-layer patches; the related behavior has dedicated tests (see `tests/integration/test_export_*.py`).

## 8. Disclosure policy

- Coordinated disclosure: details are published after the fixed version ships; the reporter gets 90 days by default, extendable by agreement between both sides.
- If a vulnerability is already exploited in the wild, or its impact covers all deployments (an authentication bypass, for example), the maintainers will release mitigations as soon as possible and announce them ahead of time.
- Do not publish PoCs, scan results or affected customer information before the fix is released.
