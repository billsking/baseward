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

## Docker Hub publishing

The [Docker Hub workflow](../.github/workflows/dockerhub.yml) builds the Linux amd64 runtime image and starts it as UID 10001 with temporary storage and no external network. It checks `/healthz` before login. Pull requests that change the workflow, Dockerfile, build context exclusions or runtime dependencies run the same smoke test without publishing.

1. Create the target Docker Hub repository. In GitHub **Settings → Secrets and variables → Actions**, set repository secrets `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN`. Use a token with read and write access. The default image is `<username>/baseward`. Set the repository variable `DOCKERHUB_REPOSITORY` to `namespace/repository` to override it.
2. Successful push CI on the current `main` updates `edge` and `sha-<full commit>`. Without credentials, this build runs the smoke test and reports a warning. A published stable release such as `v0.3.0` must point to a commit on `main` with successful push CI. It publishes `v0.3.0` and `0.3.0`. Only the current latest GitHub release updates `latest`.
3. To backfill or retry, open **Actions → Docker Hub → Run workflow** on `main`, enter the published tag and clear **dry_run** to push. The default dry run only builds and tests. Publishing a tag requires both secrets. A Git tag alone does not trigger release publishing.

For Compose, set `APP_IMAGE=docker.io/<namespace>/baseward` and `IMAGE_TAG=0.3.0` in the Compose environment, adjusting the image name if overridden. Use `docker compose pull` followed by `docker compose up -d --no-build` to use the published image.

## join_query

**Upgrade.** Back up the management database and start the new version with `GATEWAY_MCP_JOIN_ENABLED=false` and `GATEWAY_MCP_JOIN_ROUTES=[]`. Even with the tool off, the MySQL management store runs migrations `022–024` to create `audit_join_leg`, backfill `api_token.route_subject_id`, create its unique index and add `attempted_batch_count`. Check that the account can create and alter tables, create indexes and update rows. SQLite and PostgreSQL use the ORM upgrade path. Verify that existing tokens have nonempty subjects and that the original five MCP tools still work.

**Verify in isolation**

1. Use two MySQL 8 instances and compare `SELECT @@server_uuid` on each. Distinct datasource IDs alone cannot establish that two servers are independent. Use synthetic data and dedicated read-only users with minimal column grants. Confirm that sending left keys to the right server and potentially its logs is acceptable.
2. Configure only the [sample direction and test token](configuration.md#gateway_mcp_join_routes), enable the tool in the test environment, restart the gateway with the new environment and reconnect clients. Check for six tools in `tools/list`. Use the [first call](mcp-tools.md#join_query) to verify a marker present only on the right instance, masking, unmatched rows, denied writes and denied columns.
3. Follow `request_id` in audit. After preflight the gateway writes a parent `mcp_tool` row and both legs before fetching upstream metadata. Filtering by either source should find the same parent. Check each leg's status, rows, attempted and completed batches, keys per batch and failure stage. Preflight rejection attempts only a parent record. Throttling skips audit writes.
4. With `GATEWAY_METRICS_ENABLED`, check the protected `/metrics` endpoint for `baseward_mcp_join_failures_total` by stage and code, `baseward_mcp_join_stage_duration_seconds` for latency and `baseward_mcp_tool_calls_total{tool="join_query",outcome="throttled"}` for throttling. Compare ordinary query P95 in isolation and during four concurrent joins. The earlier [Windows benchmark](perf-report-join.md) exceeded the 100 ms increase target. The [dual-MySQL retest (Chinese)](join-query-candidate.zh-CN.md) measured an increase of up to 97.1 ms at four concurrent joins. Start verification with two concurrent joins. Keep the feature disabled pending verification in the target environment. If a pilot is later approved, limit it to one direction, one table pair and one token for at least 48 hours before considering expansion.

**Feature rollback.** Set the switch to `false` and routes to `[]`. Restart every gateway with the new environment and reconnect clients. Verify that the five tools remain and stale join calls fail without new business reads. Keep the tables, columns and historical audit. An older binary may omit the required subject when creating new tokens.

## Known limitations

- `execute_sql` uses `GATEWAY_MCP_QUERY_TIMEOUT_SECONDS` (default 30 seconds) and rolls back UPDATE/DELETE above `GATEWAY_MCP_WRITE_MAX_AFFECTED_ROWS` (default 1000). It truncates oversized results without adding `LIMIT`. `join_query` adds `LIMIT L+1` to the left query to detect overflow. Neither bounds upstream scans, so set database statement timeouts and monitor `duration_ms` and `row_count`.
- Masking follows column lineage through nested derived tables, CTEs, `UNION` branches, aliases and mixed named/`*` projections. Expressions outside the supported lineage rules still use conservative rule merging or automatic keyword detection and may be over-masked.
- The internal logic of stored procedures/functions is not parsed; database account privileges remain the last boundary.
- Each user can have only one non-expired enabled token at a time. An optional expiry can be set at creation; expired tokens and their derived credentials are rejected. Disabling takes effect immediately, and the admin list shows expiry and last use. Automatic rotation and multiple concurrently active tokens per user are not supported.
- Token authorization is a datasource/database/table/column allowlist, not row-level permissions; when columns are restricted, SQL whose column ownership cannot be resolved is denied (deny rather than relax).
- Each datasource has one host and one set of credentials. Use separate datasources for distinct instances and authorize `join_query` as needed. Arbitrary cross-instance SQL is unsupported.
- The authorization selector caps the table list at 2000 and the column list at 5000; beyond that only the first N items are shown (the API returns `truncated=true`), and the objects already selected can be kept directly on the edit page.
- Admin console sessions idle out after 30 minutes (`GATEWAY_ADMIN_SESSION_IDLE_MINUTES`) with an 8-hour absolute lifetime; password changes, role changes, password resets and disabling an account immediately invalidate old sessions.
- Multi-admin RBAC: only `super_admin` can manage admin accounts, change global settings, purge audit manually or grant/issue plaintext export; `operator` handles daily datasource/token/credential work; `auditor` is read-only. Accounts are disabled rather than deleted so login-event history is kept. Under the default MFA mode, accounts without TOTP bound can still sign in with password alone; in production bind TOTP and set `GATEWAY_ADMIN_MFA_MODE=always`.
- Gateway-to-database links default to plaintext (`tls_mode=disable`): enable `require` / `verify_ca` / `verify_identity` on the datasource edit page for cross-subnet or untrusted links. Inbound gateway HTTP and the `:3307` export channel itself still do not provide TLS.
- Master key rotation is not supported in this first release.
- The default SQLite management database only suits single-instance, low-concurrency use: writes are serialized and multiple replicas would each hold their own copy of the data; switch to an external MySQL or PostgreSQL in production. Non-MySQL management databases build tables from ORM metadata and add missing columns and named unique constraints on upgrade (PostgreSQL also widens `VARCHAR` columns toward the ORM length; SQLite does not enforce VARCHAR lengths); they do not replay the MySQL SQL migrations.
