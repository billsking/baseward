# BaseWard

**English** · [简体中文](README.zh-CN.md) · [Try the demo](#payment-demo) · [Connect your database](#connect) · [Deployment](docs/deployment.md) · [Security model](SECURITY.md)

![License](https://img.shields.io/badge/license-Apache%202.0-blue)
![Python](https://img.shields.io/badge/python-3.12%2B-blue)
![MCP](https://img.shields.io/badge/MCP-streamable%20HTTP-8A2BE2)

BaseWard is an open-source MCP gateway for AI agents querying MySQL and compatible databases. Keep connection strings on the server, grant each agent access down to individual columns, mask results and trace queries by request ID.

**One query, two roles.** An on-call agent asking for a phone number gets `FIELD_DENIED`. A support agent running the same query gets `138****1002`. Try both in a local payment incident.

<a id="payment-demo"></a>

## Zero-config one-click demo

A monitor reports **six failed payment attempts**. How many orders need follow-up? Customers can retry or switch payment channels. Nine synthetic records show why the answer changes.

You need Git and Docker Compose v2 with `--wait` support. The demo includes MySQL 8.0 and an MCP client. You can skip the `.env` file, model API keys and external databases. Already in the repository? Start at the third line.

```bash
git clone https://github.com/billsking/baseward.git
cd baseward
docker compose -f docker-compose.demo.yml up -d --build --wait
docker compose -f docker-compose.demo.yml exec -T gateway python scripts/demo_payment.py --lang en
```

The [demo script](scripts/demo_payment.py) makes seven MCP calls to the local gateway using two read-only roles. It checks each result and exits with a nonzero status on a mismatch. Run just the last line to replay it.

| Check | Expected result |
| --- | --- |
| Count failures from 10:00 to 10:10 (UTC+8) | 6 failed attempts across 4 orders |
| Exclude orders that succeeded on any channel before 10:15 | `P002` and `P004` still need follow-up |
| Move only the success cutoff to 10:16 | Only `P004` remains. P002 succeeded at 10:15:00, exactly at the first cutoff |
| Request the phone number as `pay-oncall` | `FIELD_DENIED` is the expected policy decision |
| Run the same SQL as `pay-support` | `138****1002`. Only the masked value reaches the client |

The sample shows no success for `P004` in that window. Confirm its final state with the payment provider before taking action. [Sample data](scripts/demo_payment.sql) · [Original walkthrough with SQL and screenshots (Chinese)](docs/articles/baseward-payment-triage/README.md)

### Inspect the denial

Run the following command in a private terminal to see only the local demo admin password. Sign in to the [admin console](http://127.0.0.1:8080/admin) as `admin`, then open the audit link printed at the end of the replay. Check the caller, SQL and denial reason. Keep credentials out of screenshots and issue reports.

```bash
docker compose -f docker-compose.demo.yml exec -T gateway grep "^GATEWAY_ADMIN_PASSWORD=" /data/demo-secrets.env
```

<details>
<summary>Optional · Ask a different question in your own MCP client</summary>

Use Streamable HTTP at `http://127.0.0.1:8080/mcp`. Run this command locally and enter the value after the equals sign in the client's Bearer token setting. Keep tokens out of prompts.

```bash
docker compose -f docker-compose.demo.yml exec -T gateway grep "^GATEWAY_DEMO_ONCALL_TOKEN=" /data/demo-secrets.env
```

> On demo-shop, query demo_shop.pay_attempt for orders with failed attempts on 2026-12-15 between 10:00 and 10:10 UTC+8. Exclude orders with a success on any channel between 10:00 and 10:16. Include each start time and exclude each end time. Which orders need follow-up, and why?

Try moving the success cutoff to 10:15. Replace the variable name in the command with `GATEWAY_DEMO_SUPPORT_TOKEN` to switch to support. Compare the response to this query under each role.

```sql
SELECT DISTINCT order_no, phone FROM pay_attempt WHERE order_no = 'P002';
```

The on-call role can read order number, channel, status and time. Support can read the order number and masked phone. These are column permissions. The `WHERE` clause does not enforce per-order access. The original `GATEWAY_DEMO_TOKEN` has read access to the whole sample database. Use it for `SELECT * FROM demo_shop.customers LIMIT 5`, outside the role comparison.

</details>

<details>
<summary>Ports, upgrades and cleanup</summary>

- The demo keeps MySQL port 3306 inside Compose. HTTP and MySQL export bind to `127.0.0.1` on 8080 and 13307 by default. Set `DEMO_HTTP_PORT` or `DEMO_EXPORT_PORT` before startup to resolve conflicts and adjust the URLs accordingly. Keep this setup local and use synthetic data only.
- Upgrading an existing demo? Update the source and repeat the startup command. It adds the sample and roles to the existing volumes. If you edited data or permissions, compare them with the [fixture](scripts/demo_payment.sql) and role descriptions. For startup failures, check `docker compose -f docker-compose.demo.yml ps`.
- Run `docker compose -f docker-compose.demo.yml down` to stop and keep the data. Add `-v` only if you intend to delete the demo data and generated credentials.

</details>

[Share demo feedback](https://github.com/billsking/baseward/issues/new?template=demo_feedback.yml) with the version, failing step and a redacted error. Please [report security issues privately](SECURITY.md).

## Why BaseWard

When agents share a database account, the database sees the same identity. BaseWard lets you grant and revoke access per use case while keeping the underlying account narrowly scoped.

- **Limit queries.** Grant access by datasource, database, table and column. Check SQL syntax trees before execution and mask results before they leave the gateway.
- **Trace requests.** Look up the caller and outcome by request ID. If the gateway cannot record the audit intent, it blocks execution. The [OpenClaw bridge](integrations/openclaw-baseward/README.md) can also identify the person behind a chat bot request.
- **Handle large results.** Return a bounded preview and stream the full result with [short-lived credentials](docs/export-credential.md) when needed.

## How it works

```mermaid
flowchart LR
    A[AI agent<br/>Claude · Cursor · any MCP client] -->|MCP + Bearer token| B[BaseWard]
    B --> C[SQL AST policy<br/>default deny]
    C --> D[Token scope<br/>datasource · db · table · column]
    D --> E[Column masking]
    E --> F[(Audit)]
    E --> G[(MySQL family<br/>MySQL · MariaDB · TiDB · OceanBase · PolarDB)]
    A -.->|short-lived MySQL credential| H[Export proxy :3307]
    H --> G
```

## Supported databases

BaseWard speaks the MySQL wire protocol and the MySQL SQL dialect, so the whole MySQL family is in
scope rather than one product: MySQL 8.0 / 5.7 / 8.4, MariaDB, Percona Server, Amazon Aurora MySQL
and RDS MySQL, plus the MySQL-compatible distributed engines — PingCAP TiDB, OceanBase, Alibaba
PolarDB, Tencent TDSQL, ZTE GoldenDB and Huawei GaussDB(for MySQL).

Two claims are deliberately kept apart:

- **Protocol compatibility** — BaseWard can connect, read metadata and stream results.
- **Policy verification** — default-deny, token scopes, masking and fail-closed audit have been
  executed against that engine and asserted in tests.

MySQL 8.0, MySQL 8.4, MariaDB 11.8, TiDB v8.5 and OceanBase CE 4.4 are in the verified column today,
each backed by a full 288-test pass on 0.1.0 code (recorded 2026-12-28; see [docs/compatibility.md](docs/compatibility.md)).
OceanBase comes with two deployment conditions: the pool issues `SET autocommit=0` at connect time
because the engine ignores the handshake flag, and its 10 s default `ob_query_timeout` has to be
raised for large reads. The remaining engines are expected to work, and that document lists exactly
which deltas to check per engine and the command that checks them.

Non-MySQL dialects are not supported as datasources: PostgreSQL, SQL Server, Oracle, ClickHouse, and
the PG-derived or Oracle-compatible domestic engines (openGauss/GaussDB, Dameng, KingBase).
PostgreSQL datasources are on the roadmap.

The management database — BaseWard's own metadata store — defaults to a local SQLite file. You can
instead point it at an external MySQL or PostgreSQL instance (both are tested: MySQL 8.0 and
PostgreSQL 16); see [docs/configuration.md](docs/configuration.md).

<a id="connect"></a>

## Quick start

### Connect your database

Stop the demo first if you plan to reuse port 8080. In a fresh checkout, start with a test database and a read-only account. The default management store is SQLite in the `gateway-data` volume. Run the following from the repository root (Docker Compose v2 and local Python 3).

```bash
cp .env.example .env
python scripts/gen_master_key.py   # paste the output into GATEWAY_MASTER_KEY
# edit .env: fill GATEWAY_ADMIN_PASSWORD (the first admin is created on first start)
docker compose up -d --build
curl http://127.0.0.1:8080/healthz  # {"status":"ok"}
```

On first start the schema is created automatically, and an admin account is seeded from
`GATEWAY_ADMIN_USER` / `GATEWAY_ADMIN_PASSWORD` while the management store has no admin yet.

Open the [admin console](http://127.0.0.1:8080/admin), add a datasource and create a scoped token. Configure your MCP client to use the local endpoint.

```json
{
  "mcpServers": {
    "baseward": {
      "type": "streamableHttp",
      "url": "http://127.0.0.1:8080/mcp",
      "headers": {"Authorization": "Bearer gw_xxxxxxxx"}
    }
  }
}
```

Use a token you created for this database. Adapt the JSON to your client. For non-local deployments, [configure HTTPS](docs/deployment.md) first. The gateway exposes `/healthz`, `/readyz` and optional `/metrics`.

### Using an external management database

SQLite fits single-instance, low-concurrency deployments. For multiple replicas or production, use
MySQL (or PostgreSQL) with either setting:

- `GATEWAY_DB_URL` — a full async SQLAlchemy URL, for example
  `mysql+aiomysql://dbgw:<password>@127.0.0.1:3306/db_gateway?charset=utf8mb4`. PostgreSQL accepts
  `postgresql://...` (upgraded to the asyncpg driver) and additionally needs `asyncpg` installed.
- `GATEWAY_DB_HOST` / `GATEWAY_DB_PORT` / `GATEWAY_DB_USER` / `GATEWAY_DB_PASSWORD` /
  `GATEWAY_DB_NAME` — the MySQL shorthand.

For a MySQL management database, create it and the account first:

```sql
CREATE DATABASE db_gateway CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'dbgw'@'%' IDENTIFIED BY '<strong-password>';
GRANT CREATE, ALTER, INDEX, REFERENCES, SELECT, INSERT, UPDATE, DELETE ON db_gateway.* TO 'dbgw'@'%';
```

The DDL grants are required because `migrations/*.sql` are replayed at startup. Other backends build
their schema from the ORM metadata and sync missing columns and unique constraints on upgrade (plus
`VARCHAR` widening on PostgreSQL) instead of replaying the MySQL SQL migrations.

When MySQL is on the same host, set `GATEWAY_DB_HOST=host.docker.internal` (compose already maps it;
Docker 20.10+ is required). `127.0.0.1` inside the container points at the container itself.

## Capabilities

| Capability | What it does |
|---|---|
| Five MCP tools (optional sixth) | `list_datasources`, `describe_datasource`, `search_objects`, `execute_sql`, `issue_export_credential`; the opt-in `join_query` adds restricted single-key joins across two datasources |
| Token scopes | Datasource → database → table → column. Grants stay within exposed databases. A selected datasource can have no table access. Column restrictions rewrite `SELECT *` to allowed fields. |
| [Review grants before saving](docs/admin-ui.md) | Preview columns, compare added and removed grants, and simulate MCP policy decisions and masking without executing the submitted SQL. |
| SQL policy | AST default deny: DDL, `GRANT`, `CALL`, multi-statement, locking reads, `INTO OUTFILE`, executable comments (`/*! ... */`), and writes without `WHERE` (always-true predicates included); subqueries in `UPDATE`/`DELETE` join predicates are scope-checked |
| Multi-database | one datasource exposes several schemas; usable = exposed ∩ authorized; read/write is decided per database |
| Datasource health | every enabled datasource is probed with `SELECT 1` on a configurable interval; the admin console shows healthy / unhealthy / not checked with the check time and latency, and a failure never gates queries |
| Upstream engines | the MySQL protocol family: MySQL, MariaDB, Percona, Aurora/RDS MySQL, TiDB, OceanBase, PolarDB, TDSQL — policy verified on MySQL 8.0, MySQL 8.4, MariaDB 11.8, TiDB v8.5 and OceanBase CE 4.4 (288/288 each), see [docs/compatibility.md](docs/compatibility.md) |
| Masking | automatic keyword detection (phone, email, ID card, name, address, password) plus manual `mask/hash/null/off` rules |
| Audit | intent is written before execution and updated afterwards; execution is blocked when the audit store is unavailable |
| AI audit reports | cron-scheduled or manually triggered LLM reports that highlight bulk exports, dangerous statements and access to masked tables; raw SQL never leaves the gateway ([details](#ai-audit-reports)) |
| Export credentials | MySQL-protocol proxy bound to the source IP; short-term accounts have a fixed TTL, long-term accounts take a custom name and a day-level lifetime; agent-issued credentials are read-only, admin-issued ones follow the per-database write policy; each exported statement has a timeout; oversized MCP results hand off automatically |
| Per-DingTalk-user credentials | OpenClaw bridge plugin exchanges the host-trusted sender id for a short-lived credential bound to that actor and source IP; the exchange token itself cannot query data |
| Dual-identity audit | bot/agent calls record both the token owner and the real end user (`actor_provider` / `actor_id`), filterable in the admin console |
| Admin console | datasources and health checks, policies, masking rules, token scopes, audit search, AI reports, settings; Chinese/English UI chosen from `?lang=`, a cookie or `Accept-Language`; CSRF protection and HttpOnly sessions; TOTP MFA + trusted devices (`GATEWAY_ADMIN_MFA_MODE`) |
| Multi-admin RBAC | Three roles: `super_admin` (everything, admin accounts, global settings, audit cleanup, plaintext export grants), `operator` (day-to-day datasource/token/credential/report work, no global settings or plaintext export), `auditor` (read-only views plus self-service password/MFA); accounts are disabled rather than deleted so login history is kept |
| Upstream database TLS | Per-datasource `disable` (default) / `preferred` / `require` / `verify_ca` / `verify_identity` and custom PEM `tls_ca`; strict modes refuse plaintext fallback and apply to pools, export pool, health probes and database-list reads |

### User access requests (MVP)

Super administrators open **User access** at `/admin/access` to invite users and publish named read-only options. At `/portal`, users choose an option and request 1–30 days. Approval enables revocable personal MCP tokens. Review [the access decision, migration 025 and test commands](docs/user-access-mvp.md) before enabling this workflow.

## MCP tools

| Tool | Purpose |
|---|---|
| `list_datasources` | List datasources and the databases each token can use |
| `describe_datasource` | Tables, columns, comments and primary keys in one call |
| `search_objects` | Keyword search over table/column names and comments |
| `execute_sql` | Run a single statement under policy, scope and masking |
| `issue_export_credential` | Exchange a `SELECT` for a short-lived MySQL credential |
| [`join_query`](docs/mcp-tools.md#join_query) | Off by default. Join one table per datasource on one integer key in a read-only call and return a small masked result. |

For joins across databases on one datasource, use `execute_sql`. Across instances, check `tools/list` for `join_query` and confirm that the right database may receive the keys. Check the [tested engine pairs and directions](docs/mixed-join.md) separately from single-engine compatibility. See the [first call](docs/mcp-tools.md#join_query) and [admin route configuration](docs/configuration.md#gateway_mcp_join_routes).

Tool schemas, authorization rules and error codes: [docs/mcp-tools.md](docs/mcp-tools.md). Export protocol: [docs/export-credential.md](docs/export-credential.md).

## AI audit reports

The audit log records every call, but nobody reads it until something goes wrong. BaseWard can turn
it into a risk report written by an LLM, without handing the model your data.

- **What is highlighted.** Bulk exports (a single `mysql_export` that completed or was interrupted
  at 10,000+ rows), dangerous statements (`DROP` / `TRUNCATE` / `ALTER` / `CREATE` / `RENAME` /
  `GRANT` / `REVOKE`), bulk writes (`UPDATE` / `DELETE` affecting 1,000+ rows) and access to tables
  covered by masking rules.
- **What leaves the gateway.** Only aggregates — status, tool and event distributions, top users
  and datasources, denial reasons, off-hours activity — plus risk-event metadata (account, time,
  datasource/database, statement type, row counts). Statement types and touched tables are parsed
  locally; raw SQL is never sent to the model.
- **When it runs.** Enable it on the settings page with an OpenAI-compatible endpoint (base URL,
  model, API key; `/chat/completions` is appended), then generate on a 5-field cron schedule
  (Asia/Shanghai) or on demand from the AI reports page — over a 1-720 hour lookback window for
  scheduled runs (default 24), or a window of up to 31 days for manual runs.
- **Operational safety.** The API key is encrypted with a purpose-derived subkey and never appears
  in logs or audits; the system prompt is editable (up to 4,000 characters, blank restores the
  built-in Chinese/English default) and changes are audited as length summaries only; every
  generation is audited as `event_type=ai_report`; a unique `slot_key` deduplicates scheduled runs
  across replicas, and runs stuck for 30 minutes are marked failed.
- **Reading the result.** Reports are listed in the admin console, rendered as sanitized Markdown
  (raw HTML escaped), and the raw Markdown stays downloadable.

The full field reference and generated report format are in
[docs/admin-ui.md](docs/admin-ui.md) (section 5.6).

## One bot, one credential per DingTalk user

A DingTalk bot is shared by a whole group, but the queries behind it are not — the person who asked
is the one who should appear in the audit. The bundled OpenClaw bridge plugin
([integrations/openclaw-baseward](integrations/openclaw-baseward/README.md)) turns the host's trusted
sender id into a credential for that user alone.

```
DingTalk user → dingtalk-connector → OpenClaw run (SenderId = senderStaffId)
      → POST /api/exchange  (Bearer exchange token + actor headers)
      → sc_<short credential>  → Authorization of that requester's MCP connection
```

- **Two token kinds.** The agent host holds only an `exchange` token, which cannot query data or
  reach any MCP tool (`403 exchange_only`) — it can only mint credentials. Each end user gets an
  `sc_` credential bound to that actor and the caller's source IP, 15 minutes by default (60 max).
- **The model never sees a credential.** The resolver reads the host-trusted `requesterSenderId`,
  not model input, so prompt injection cannot switch whose identity is used.
- **Fail closed.** A run with no trusted sender (cron, subagent, heartbeat) or from another channel
  gets no BaseWard connection at all; a failed exchange omits the server for that run.
- **Dual-identity audit.** Every call records the bot operator (`user_name`) and the real requester
  (`actor_id` = DingTalk `senderStaffId`), plus the `sc_` credential used. Each actor has at most one
  active credential — re-exchanging revokes the previous one — and the admin console can revoke early.

```bash
openclaw plugins install ./integrations/openclaw-baseward --link
```

Know the boundaries before deploying: the actor is **self-asserted** (no DingTalk callback
verification yet), authorization follows the **exchange token's scope** rather than per-user grants,
and exchange and use must come from the **same egress IP**. Protocol, error codes and lifecycle:
[docs/exchange-credential.md](docs/exchange-credential.md); identity contract:
[docs/actor-identity.md](docs/actor-identity.md); code-level evidence: [SECURITY.md](SECURITY.md).

## Security model

- The database account stays on the server; agents only ever hold a revocable token.
- Default deny for statements, tables, columns and databases.
- Masking happens before results leave the gateway; the audit record keeps the SQL, status and timing.
- Fail-closed: when the audit store is unavailable, queries are denied.
- Application policy is not a replacement for database least privilege — grant the upstream account only what it needs.
- Inbound listeners speak HTTP; terminate TLS in a reverse proxy in front of the gateway. Upstream connections to business databases can enable TLS per datasource.
- The admin console isolates permissions with RBAC roles, restricts plaintext export grants/issuance and audit cleanup to `super_admin`, and supports TOTP MFA (`GATEWAY_ADMIN_MFA_MODE=always` enforces challenges for bound accounts).

Known limitations — no built-in TLS on inbound listeners or `:3307`, the master key cannot be rotated yet, no row-level rules, one non-expired enabled token per user, no automatic token rotation, and password-only sign-in for MFA-unbound accounts under the default mode — are listed with code evidence in [SECURITY.md](SECURITY.md). Tokens can have an optional expiry, and MCP has concurrency and rate limits.

## Roadmap

- Continuous engine compatibility runs: `.github/workflows/compat.yml` already runs nightly/manual full integration suites on MariaDB, MySQL 8.4, TiDB and OceanBase; extend verified records in [docs/compatibility.md](docs/compatibility.md) to engines without public runnable images (such as PolarDB) via reproducible cloud-instance runs
- PostgreSQL support (and the engine abstraction it needs first)
- Automatic token rotation and multiple tokens per user
- Row-level rules, SSO/OIDC (enterprise)

## Documentation

Every document below exists in both English and Chinese; each page carries a language switcher at
the top. The two benchmark reports under `docs/` are generated by `tests/perf/` and stay
Chinese-only.

- [docs/configuration.md](docs/configuration.md) — environment variables
- [docs/admin-ui.md](docs/admin-ui.md) — admin console
- [docs/mcp-tools.md](docs/mcp-tools.md) — tool schemas and error codes
- [docs/export-credential.md](docs/export-credential.md) — MySQL export protocol
- [docs/exchange-credential.md](docs/exchange-credential.md) — short-lived credential exchange
- [docs/actor-identity.md](docs/actor-identity.md) — end-user identity contract for agent platforms
- [integrations/openclaw-baseward/README.md](integrations/openclaw-baseward/README.md) — OpenClaw bridge plugin (per-DingTalk-user credentials)
- [docs/deployment.md](docs/deployment.md) — deployment, acceptance checklist, limitations
- [docs/compatibility.md](docs/compatibility.md) — engines in scope, and which ones are actually verified
- [docs/development.md](docs/development.md) — local development and tests
- [docs/architecture.md](docs/architecture.md) — source layout
- [SECURITY.md](SECURITY.md) — threat model and known limitations

## License

Apache License 2.0 — see [LICENSE](LICENSE).

Copyright 2026 The BaseWard Authors.
