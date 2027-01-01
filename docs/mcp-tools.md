# MCP tools

[English](mcp-tools.md) | [简体中文](mcp-tools.zh-CN.md)

The `datasource` parameter of every tool accepts an **exact name** or a **unique business-description fragment**: the datasource remark (the "Remark" field in the admin console) can serve as an alias, so when the remark is "示例业务库" you can pass `"示例业务库"` directly. When the value matches multiple datasources, the call returns `DATASOURCE_AMBIGUOUS` together with the candidate list.

Recommended call order: `list_datasources` → `describe_datasource` (or `search_objects`) → `execute_sql`, to avoid repeated rounds of probing.

### list_datasources

No parameters. Returns the enabled datasources the current token can access:

```json
{"request_id": "...", "count": 1,
 "datasources": [{"name": "demo", "description": "示例业务库", "default_database": "demo",
                  "is_read_only": true,
                  "databases": [{"name": "demo", "read_only": true}, {"name": "report", "read_only": false, "description": "Monthly financial reports"}]}]}
```

- `list_datasources` and `describe_datasource` return `null` for `default_database` when the token cannot access it.
- `databases[]` is the token's **available databases** on that datasource (accessible ∩ authorized), and `read_only` is the **effective** policy, merged with the datasource master switch; it is `[]` when the token has no available databases on that datasource.
- `list_datasources`, `describe_datasource` and `search_objects` include `databases[].description` only for available databases with a nonempty admin remark (up to 256 characters). Unlike the datasource description, this is a hint for choosing a database, not an alias. Pass `databases[].name` as `database`, e.g. `report` for monthly financial reports. Remarks do not change access or write permissions.
- `is_read_only` is retained but demoted to a **datasource aggregate field** (the master switch is read-only, or all available databases are read-only) and does not vary by token; to tell whether a single database is writable, look at `databases[].read_only`.

### describe_datasource

Returns table schemas in one call, avoiding the two rounds of "look up tables first, then columns":

```json
{"datasource": "示例业务库", "pattern": "批次 卡密", "include_columns": true, "limit": 50}
```

- `pattern` is optional (≤128 characters); space-separated words must all match. It matches table names, table comments, column names and column comments.
- `database` is optional and narrows the search to one database; when omitted, the search runs across **all available databases**. Passing a database that is not exposed returns `DATABASE_NOT_EXPOSED`; passing one that is exposed but for which the token has no authorization at all returns `DATABASE_DENIED` (neither returns an empty result, so it cannot be misread as "this database has no tables").
- `include_columns=false` returns only the table list, which suits large databases.
- `limit` caps the table count at 1-100 (default 50); each table returns at most 100 columns and the total column cap is 3000, with `truncated=true` when exceeded.
- Returns `description`, `default_database`, `is_read_only` (the aggregate field), `databases[]` (available databases with their effective `read_only`) and `tables[]`; each table carries `database/table/comment/columns[]`, and each column carries `name/data_type/nullable/primary_key/comment`.

### search_objects

```json
{"datasource": "demo", "pattern": "order", "object_type": "all", "database": null}
```

- `pattern` is 1-128 characters; space-separated words must all match. It matches table names, column names, table comments and column comments (`% _ \` are escaped).
- `object_type` takes `all/table/column`.
- `database` is optional, with the same semantics and denial contract as `describe_datasource`: when omitted, all available databases are searched; not exposed / not authorized return `DATABASE_NOT_EXPOSED` / `DATABASE_DENIED` respectively. The response echoes `database` and `databases[]`.
- Results carry `comment` and are sorted by relevance (exact name match > prefix > substring > comment), at most 200 entries, with `truncated=true` when there are more.

### execute_sql

```json
{"datasource": "demo", "sql": "SELECT id, phone FROM users WHERE id = 1", "database": "report"}
```

- `database` is optional: the **effective default database** for this execution. It only decides which database a table written without a database name lands in, and it **does not widen the authorization scope**; when omitted, the datasource default database is used. Every `db.table` appearing in the SQL still passes the exposure and authorization checks one by one.
- Passing a database that is not exposed returns `DATABASE_NOT_EXPOSED`; passing one that is exposed but not authorized for this token returns `DATABASE_DENIED`. Both messages contain only the database name, never table schemas.
- When the upstream returns 1146 (table does not exist) and the SQL contains a table without a database qualifier, the gateway looks for a table of the same name in the other authorized available databases and appends the candidate database names to the end of the error message; it **does not switch databases automatically**.

Rows are returned as an array of arrays (so duplicate column names are not lost):

```json
{
  "request_id": "1b2d...",
  "datasource": "demo",
  "database": "report",
  "statement_type": "Select",
  "columns": ["id", "phone"],
  "rows": [[1, "138****1234"]],
  "row_count": 1,
  "duration_ms": 12,
  "masked_columns": ["phone"],
  "truncated": false,
  "truncated_reason": null,
  "hint": null,
  "export": null
}
```

Write operations return `columns=[]` and `rows=[]`, `row_count` is the number of affected rows, and the same four fields such as `truncated=false` are included; for truncation when results exceed the limit, and for `hint` and `export`, see 6.6.

Errors are returned with MCP `isError=true`, and the text is JSON:

```json
{"error": {"code": "WRITE_ON_READONLY", "message": "数据源 demo 的库 report 为只读，禁止写操作；跨库写语句的任一目标库只读即拒绝", "request_id": "..."}}
```

Tool execution, admission-control and missing-principal errors use this JSON inside MCP `isError=true` responses. HTTP authentication rejections and `/api/exchange` errors use the same `{"error": {"code", "message", "request_id"}}` body with the appropriate HTTP status. `request_id` equals the HTTP response's `X-Request-ID`, the audit row for that call, and the `request_id` field on log lines, so one failing agent call can be traced end to end. Send your own `X-Request-ID` (letters, digits, `.`, `_`, `:`, `-`, up to 128 characters) to keep an upstream trace id.

### issue_export_credential

```json
{"datasource": "demo", "sql": "SELECT id, phone FROM users WHERE ...", "reason": "导出某商户 2026-10 订单", "database": "report"}
```

When you already know the result set will exceed the return limit, or that `execute_sql` will time out, exchange it for a short-lived read-only MySQL credential before running the script:

```json
{
  "request_id": "9c1e...",
  "protocol": "mysql",
  "host": "192.0.2.12",
  "port": 3307,
  "user": "exp_9f3a1c7b2d85",
  "password": "<shown only once in this response>",
  "database": "demo",
  "source_ip": "192.168.1.20",
  "expires_at": "2026-10-28T07:30:00Z",
  "sql": "SELECT id, phone FROM users WHERE ...",
  "mask_mode": "inherit",
  "notice": "该凭证仅用于本次导出...",
  "sample_code": "import csv\nimport os\n..."
}
```

- `sql` is required: before issuance it is pre-checked against the token's authorization scope and read-only policy, but not executed; write statements, DDL and out-of-scope access are rejected outright.
- `reason` is required (≤200 characters): written to the audit, and used to distinguish a deliberate request from the truncation fallback.
- `database` is optional: the credential's **target database**, taken from the datasource default database when omitted; the returned `database` is the target database actually in effect, fixed once the credential is issued.
- `unmask` is optional and defaults to `false` (masked). Set it to `true` only when the user explicitly asks for raw data and an administrator has granted the token the "plaintext export" capability; `GATEWAY_ALLOW_UNMASKED_EXPORT=true` is also required, otherwise the call is rejected.
- The returned `mask_mode` is `inherit` or `off`; `off` means rows fetched through the MySQL protocol are plaintext, and `notice` carries the corresponding warning.
- The lifetime is fixed at `GATEWAY_SHORT_CREDENTIAL_TTL_MINUTES` (minutes); active credentials for the same token + datasource are limited by `GATEWAY_MCP_EXPORT_MAX_ACTIVE`.
- `source_ip` is the source IP the gateway sees for this MCP request, and the fetching script must connect from that same address (6.7); the MCP side does not allow the caller to specify the bound value.
- Do not write the returned password into code or configuration files; the script reads it from the `GATEWAY_EXPORT_PASSWORD` environment variable (see `sample_code`).
- When the channel is not enabled or `ADVERTISE_HOST` is not configured, the call returns `EXPORT_UNAVAILABLE`; invalid parameters return `INVALID_ARGUMENT`.

### join_query (cross-instance join, opt-in)

When `GATEWAY_MCP_JOIN_ENABLED=true` and at least one route is configured in `GATEWAY_MCP_JOIN_ROUTES`, the tool list gains a sixth tool, `join_query`; when disabled the original five tools and contracts are unchanged. One call reads one physical table from each of two different datasources, joins on a single equality key, and returns the complete masked small result. Writes, plaintext mode, export credentials, custom right SQL, and client batch sizes are rejected. Routes bind both token ID and the non-reusable `route_subject_id` via `token_bindings`, so deleting and recreating a token never inherits an old route; legacy `token_ids`-only routes fail startup and must be rebound.

```json
{
  "left": {"datasource": "orders-ro", "database": "trade",
           "sql": "SELECT id FROM orders WHERE status = 'failed' ORDER BY id"},
  "right": {"datasource": "members-ro", "database": "crm",
            "table": "members", "columns": ["tier", "phone"]},
  "join": {"type": "left", "left_key": "user_id", "right_key": "id"}
}
```

- Exactly `left`, `right`, and `join` with no unknown fields; `database` defaults to the datasource default database and still requires authorization. Left SQL is at most 16 KiB and one single-table `SELECT` with distinct physical columns, a restricted `WHERE` (column-literal comparisons, `IS [NOT] NULL`, literal `IN` up to 200 items, `AND/OR`, parentheses), and physical-column `ORDER BY`; stars, aliases, expressions, functions, subqueries, joins, CTEs, set operations, aggregates, windows, locks, comment hints, `LIMIT/OFFSET`, and multiple statements are rejected. Each side allows at most 32 output columns.
- `type` is `left` or `inner`; keys are physical columns of the same `INT` or `BIGINT` type with matching signedness, not covered by masking rules; the right key needs a complete single-column unique index (composite leading columns, prefix indexes, expression indexes and MySQL 8.0 invisible indexes are excluded; engines without `IS_VISIBLE` metadata fall back to the legacy semantics). An unprojected key is added as an internal projection and removed from the output by position; output columns are always left side first with `left.` / `right.` prefixes.
- The gateway appends `LIMIT L+1` to the left query and streams 32 rows per batch; it drops NULLs, deduplicates keys in first-appearance order, and sends right batches with exactly B driver placeholders bound as parameters — key values never enter SQL text. An empty key set skips the right business SELECT while keeping both sides' authorization and audit. Unbounded large columns, a single row projected over 64 KiB, and row/work/result byte overflow fail with `JOIN_LIMIT_EXCEEDED` and return no partial rows or export credential. Right batches are streamed in small budget-aware chunks and charged immediately, stopping when the next row no longer fits; the work-byte budget is an accounting cap, not a strict process RSS limit. `MAX_RESULT_BYTES` limits the actual tool-result JSON text (the same indented serialization FastMCP sends), not the whole MCP transport message.
- Consistency is `best_effort` (no cross-instance snapshot; batches may change between reads). Credentials, route targets, source enabled state, database exposure, grants, and masking rules are re-validated before every right batch, after the right connection is acquired and its session is initialized (`USE`), immediately before each batch's business SQL, and before returning; changes fail with `JOIN_ACCESS_CHANGED` and stop later batches. A residual concurrent-change window between a successful check and statement commit cannot be fully eliminated. All stages share one absolute total deadline (preflight, audit intent, pool waits, metadata, reads, merge, finalization and terminal audit); timeout enters a separate short cleanup/failure-audit path. Left key values are sent as query parameters to the right database.
- Success responses contain `request_id/datasources/join_type/consistency/columns/rows/row_count/masked_columns/duration_ms/truncated/export`; an empty result still carries columns and `masked_columns`. Errors use `{"error":{"code","message","request_id"}}`; new codes are `JOIN_ROUTE_DENIED`, `JOIN_ACCESS_CHANGED`, `JOIN_KEY_UNSUPPORTED`, `JOIN_RESULT_INVALID`, and `JOIN_LIMIT_EXCEEDED`; parser failures map to `SQL_PARSE_ERROR`, management-store failures map to whitelisted codes, and no raw driver or parser text is exposed.
- Audit uses one main row plus two legs: the main row records `event_type=mcp_tool`, `tool=join_query`, with single-source fields cleared; `audit_join_leg` has composite key `(audit_id, side)` with cascade cleanup and stores both sources, databases, tables, keys, SQL templates, row counts, completed batch counts, attempted batch counts, per-batch key counts, duration, per-side status, and failed stage; a later failure on one side does not erase a completed side's success status. The right leg stores only the parameterized template and per-batch key counts, never key values or returned data.

### Concurrency and rate limits

All five tools go through the same admission control, including the metadata tools; when `join_query` is enabled it takes an additional dedicated join slot:

- `GATEWAY_MCP_MAX_CONCURRENT` caps in-flight tool calls across the gateway.
- `GATEWAY_MCP_MAX_CONCURRENT_PER_TOKEN` caps in-flight calls per token; `0` disables the per-token cap and leaves only the global one.
- `GATEWAY_MCP_RATE_LIMIT_PER_MINUTE` caps a token's tool calls per fixed 60-second window; `0` disables it.

A call over a cap is rejected immediately with `TOO_MANY_CONCURRENT` or `RATE_LIMITED`; it is never queued, so a slow query cannot pile up requests behind it. Throttled calls are logged but not written to the audit log — auditing every rejection would amplify the very load the limiter sheds.

### Token scopes

- **Four-level allowlist**: datasource → database → table → column. An empty level means no restriction at that level; selecting a lower level must include its parent; when a table is selected but no columns are checked, that table's columns are unrestricted.
- "All" at any level never goes beyond the datasource's accessible databases; datasource-level "all tables" is equivalent to setting "all tables" on every accessible database.
- The database level has three states: all tables / specified tables / not allowed. Database-level "all tables" entries are capped at 512; beyond that, a prompt suggests using datasource-level "all tables" instead.
- When columns are restricted, `execute_sql` checks the projection, `WHERE/JOIN/GROUP BY/HAVING/ORDER BY`, and the `SET/WHERE/INSERT` columns of write statements; `SELECT *` / `t.*` are automatically expanded to the allowed columns before execution. When column ownership cannot be determined or reading the table schema fails, the statement is rejected outright, not let through.
- `search_objects` / `describe_datasource` return only tables and columns within the token's available databases.
- Editing the authorization scope takes effect immediately and does not rotate the token plaintext; the behavior of disabling or deleting a token is unchanged.
- Authorization is only a datasource/database/table/column allowlist, with no row-level filtering (no WHERE condition is injected automatically).

### Error codes

`missing_token` / `invalid_token` (HTTP 401), `auth_unavailable` (HTTP 503), `INVALID_ARGUMENT`, `DATABASE_NOT_EXPOSED`, `DATABASE_DENIED`, `DATASOURCE_NOT_FOUND`, `DATASOURCE_AMBIGUOUS`, `DATASOURCE_DISABLED`, `DATASOURCE_DENIED`, `TABLE_DENIED`, `FIELD_DENIED`, `FIELDS_REQUIRED`, `FIELD_SCOPE_CHECK_FAILED`, `EMPTY_SQL`, `SQL_PARSE_ERROR`, `MULTI_STATEMENT`, `DDL_BLOCKED`, `UNSUPPORTED_STATEMENT`, `LOCKING_READ`, `INTO_OUTFILE`, `WRITE_ON_READONLY`, `NO_WHERE`, `QUERY_TIMEOUT`, `WRITE_LIMIT_EXCEEDED`, `RATE_LIMITED`, `TOO_MANY_CONCURRENT`, `EXPORT_UNAVAILABLE`, `JOIN_ROUTE_DENIED`, `JOIN_ACCESS_CHANGED`, `JOIN_KEY_UNSUPPORTED`, `JOIN_RESULT_INVALID`, `JOIN_LIMIT_EXCEEDED`, `CREDENTIAL_ISSUE_DENIED`, `AUDIT_UNAVAILABLE`, `DB_UNAVAILABLE`, `DB_ERROR`, `INTERNAL_ERROR`.

`NO_WHERE` also covers UPDATE/DELETE whose `WHERE` is always true (for example `WHERE 1=1` or `WHERE TRUE`). `QUERY_TIMEOUT` means the statement exceeded `GATEWAY_MCP_QUERY_TIMEOUT_SECONDS` and was killed upstream. `WRITE_LIMIT_EXCEEDED` means the UPDATE/DELETE touched more than `GATEWAY_MCP_WRITE_MAX_AFFECTED_ROWS` rows and was rolled back. `RATE_LIMITED` means the token spent its per-minute budget, and `TOO_MANY_CONCURRENT` means the gateway or the token already has the maximum number of calls in flight; both are transient and safe to retry after a short delay.

The messages of `DATABASE_NOT_EXPOSED` and `DATABASE_DENIED` contain only the database name, not table schemas: the former says an admin has not checked that database into the datasource's accessible databases, the latter says the database is exposed but the token has no authorization for it.

The `WRITE_ON_READONLY` message now names both the datasource and the database (the same database name can be exposed by several datasources). Credentials auto-issued by an agent are always read-only; a rejected write says so and whether the database itself is writable. Credentials issued manually in the admin console may run DML on writable databases.
