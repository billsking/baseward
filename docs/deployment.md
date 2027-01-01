# Deployment and security

[English](deployment.md) | [简体中文](deployment.zh-CN.md)

- **Least privilege for upstream database accounts**: read-only datasources use an account with only `SELECT/SHOW`; writable sources are granted DML only on the tables that need it. The policy engine is not a substitute for database privileges.
- **HTTPS is mandatory in production**: the gateway itself only listens on HTTP, so terminate TLS in a reverse proxy on the internal network in front of it and set `GATEWAY_COOKIE_SECURE=true`. Tokens and SQL cross the network; plaintext HTTP is only acceptable in an isolated internal-network debugging environment.
- **Clock synchronization**: token and export credential expiry checks use the application node's UTC clock. For multiple instances, synchronize all nodes and database hosts with a reliable time source (such as NTP) and monitor clock skew to avoid early or late expiry across nodes.
- **Master key backup**: once `GATEWAY_MASTER_KEY` is lost, the stored datasource passwords cannot be recovered; do not keep it in the same place as the database backups.
- **Audit records contain full SQL literals**: the audit database is sensitive data, so restrict database access and encrypt backups. Audit retention defaults to 180 days and is cleaned up automatically every day at 03:00 (Asia/Shanghai); cleanup can also be run manually in the admin console.
- **Logs**: application logs do not record Authorization, plaintext tokens, passwords, decrypted datasource passwords or query result values; raw database errors are written only to the audit detail, which is visible to admins only.
- **Single process**: MCP and the admin console share one uvicorn process; connection pools are isolated per datasource. Pool size, overflow and recycle time default to 5 + 5 + 3600 seconds and are configurable through `GATEWAY_DATASOURCE_POOL_SIZE`, `GATEWAY_DATASOURCE_POOL_MAX_OVERFLOW` and `GATEWAY_DATASOURCE_POOL_RECYCLE_SECONDS`.
- **Least-privilege container**: compose runs as a non-root user with a read-only root filesystem (only the `/data` volume and `/tmp` are writable), `no-new-privileges`, and all Linux capabilities dropped.
- **The source allowlists are not equally strong**: the export channel takes the TCP peer address, which cannot be spoofed; the MCP entry takes the first `X-Forwarded-For` address, and when the gateway is directly exposed that header is written by the caller itself and can be spoofed. It only holds when clients can reach the gateway exclusively through the reverse proxy. Both allowlists can be maintained on the settings page ([Source IP allowlist](admin-ui.md#51-source-ip-allowlist)); `/admin` is not allowlist-restricted, so a misconfiguration can always be corrected.
- **Threat model, security boundaries and known limitations**: see [SECURITY.md](../SECURITY.md).

## First-deployment acceptance

1. `docker compose up -d --build`, and the gateway container runs normally (by default it uses the in-container SQLite management database; production should switch to an external MySQL, see [Environment variables](configuration.md)).
2. `curl http://127.0.0.1:8080/healthz` returns `{"status":"ok"}`.
3. Admin console login succeeds; a wrong password is rejected and no session is created.
4. Create a test datasource (it is saved only when the connection succeeds).
5. Create a token and run `search_objects` and `SELECT 1` with an MCP client.
6. Run an `INSERT` against a read-only source and confirm it is denied and the audit status is `denied`.
7. Query a table that has a `phone` column and confirm the results are masked; the request can be found in the audit records.

## Cross-instance join query (opt-in)

`join_query` is disabled by default. Before enabling `GATEWAY_MCP_JOIN_ENABLED=true`, configure at least one explicit route in `GATEWAY_MCP_JOIN_ROUTES` (each `token_bindings` entry binds the token ID together with the non-reusable `route_subject_id`, plus both datasource IDs, databases, tables, keys and the right target host/port; legacy `token_ids`-only routes fail startup and must be rebound); empty routes, non-positive budgets, a batch size above the left row limit or malformed structure fail startup. Pilot one direction, one database/table pair and one test token for at least 48 hours before widening. To roll back, disable the switch and remove pilot routes; the tool list returns to five and the `audit_join_leg` table plus historical audit rows are retained without destructive downgrade. Cross-instance key values appear in right-side database logs, so confirm the data-flow direction satisfies compliance requirements.

## Known limitations

- MCP statements time out after `GATEWAY_MCP_QUERY_TIMEOUT_SECONDS` (default 30 seconds), and UPDATE/DELETE statements affecting more than `GATEWAY_MCP_WRITE_MAX_AFFECTED_ROWS` (default 1000) are rolled back. Result row/byte caps truncate oversized responses, but **SELECT has no hard upstream row cap**: the gateway does not inject a `LIMIT`, so setting `max_execution_time` / `max_statement_time` on the upstream database is still recommended, along with monitoring the audit fields `duration_ms` and `row_count`.
- Masking follows column lineage through nested derived tables, CTEs, `UNION` branches, aliases and mixed named/`*` projections. Expressions outside the supported lineage rules still use conservative rule merging or automatic keyword detection and may be over-masked.
- The internal logic of stored procedures/functions is not parsed; database account privileges remain the last boundary.
- Each user can have only one non-expired enabled token at a time. An optional expiry can be set at creation; expired tokens and their derived credentials are rejected. Disabling takes effect immediately, and the admin list shows expiry and last use. Automatic rotation and multiple concurrently active tokens per user are not supported.
- Token authorization is a datasource/database/table/column allowlist, not row-level permissions; when columns are restricted, SQL whose column ownership cannot be resolved is denied (deny rather than relax).
- One datasource still maps to one host plus one set of connection credentials; multiple databases are expressed through the accessible-databases list. There is no logical aggregation across instances (split cross-instance access into multiple datasources; a token can be authorized for several at once).
- The authorization selector caps the table list at 2000 and the column list at 5000; beyond that only the first N items are shown (the API returns `truncated=true`), and the objects already selected can be kept directly on the edit page.
- Admin console sessions idle out after 30 minutes (`GATEWAY_ADMIN_SESSION_IDLE_MINUTES`) with an 8-hour absolute lifetime; password changes, role changes, password resets and disabling an account immediately invalidate old sessions.
- Multi-admin RBAC: only `super_admin` can manage admin accounts, change global settings, purge audit manually or grant/issue plaintext export; `operator` handles daily datasource/token/credential work; `auditor` is read-only. Accounts are disabled rather than deleted so login-event history is kept. Under the default MFA mode, accounts without TOTP bound can still sign in with password alone; in production bind TOTP and set `GATEWAY_ADMIN_MFA_MODE=always`.
- Gateway-to-database links default to plaintext (`tls_mode=disable`): enable `require` / `verify_ca` / `verify_identity` on the datasource edit page for cross-subnet or untrusted links. Inbound gateway HTTP and the `:3307` export channel itself still do not provide TLS.
- Master key rotation is not supported in this first release.
- The default SQLite management database only suits single-instance, low-concurrency use: writes are serialized and multiple replicas would each hold their own copy of the data; switch to an external MySQL or PostgreSQL in production. Non-MySQL management databases build tables from ORM metadata and add missing columns and named unique constraints on upgrade (PostgreSQL also widens `VARCHAR` columns toward the ORM length; SQLite does not enforce VARCHAR lengths); they do not replay the MySQL SQL migrations.
