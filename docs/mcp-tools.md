# MCP tools

[English](mcp-tools.md) | [简体中文](mcp-tools.zh-CN.md)

The `datasource` parameter of every tool accepts an **exact name** or a **unique business-description fragment**: the datasource remark (the "Remark" field in the admin console) can serve as an alias, so when the remark is "示例业务库" you can pass `"示例业务库"` directly. When the value matches multiple datasources, the call returns `DATASOURCE_AMBIGUOUS` together with the candidate list.

Use `list_datasources` to find databases, then `describe_datasource` or `search_objects` to check tables and columns. Use `execute_sql` within one datasource, including joins across its databases. For small joins across two datasources, check for [`join_query`](#join_query).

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

Tool execution, admission-control and missing-principal errors use this JSON inside MCP `isError=true` responses. HTTP authentication rejections and `/api/exchange` errors use the same `{"error": {"code", "message", "request_id"}}` body with the appropriate HTTP status. `request_id` normally equals the HTTP response's `X-Request-ID`, the audit row for that call, and the `request_id` field on log lines, so one failing agent call can be traced end to end. Send your own `X-Request-ID` (letters, digits, `.`, `_`, `:`, `-`, up to 128 characters) to keep an upstream trace id.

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

### join_query

Portal-issued personal MCP tokens cannot call this tool, even when it is visible. Only administrator-issued route-bound tokens and eligible short credentials may use it; all normal route and scope checks still apply.

**First call.** To enrich failed orders with a membership tier and a masked phone number, first confirm that the flow from orders to members is approved. The members database receives the relevant user IDs even if the result omits them.

1. Read the `initialize` instructions and check the `join_query` `inputSchema` in `tools/list`. Only the five original tools appear by default. If the sixth tool is still missing after reconnecting, ask the administrator to check the [switch and routes](configuration.md#gateway_mcp_join_routes). Do not transfer keys manually between two queries.
2. Inspect both schemas for actual database, table and column names. Seeing the tool does not grant access to a route. The example needs read access to `id, status, user_id` on `trade.orders` and `id, tier, phone` on `crm.members`, including the filter and both hidden keys.
3. Call `join_query` via `tools/call` with the following `arguments`. Write SQL only on the left. On the right, list the fields to add.

```json
{
  "left": {"datasource": "orders-ro", "database": "trade",
           "sql": "SELECT id FROM orders WHERE status = 'failed' ORDER BY id"},
  "right": {"datasource": "members-ro", "database": "crm",
            "table": "members", "columns": ["tier", "phone"]},
  "join": {"type": "left", "left_key": "user_id", "right_key": "id"}
}
```

**Synthetic result.** Two orders belong to the same member. The third has no matching member.

```json
{
  "request_id": "example-42",
  "datasources": ["orders-ro", "members-ro"],
  "join_type": "left",
  "consistency": "best_effort",
  "columns": ["left.id", "right.tier", "right.phone"],
  "rows": [[501, "gold", "138****1234"], [502, "gold", "138****1234"], [503, null, null]],
  "row_count": 3,
  "masked_columns": ["right.phone"],
  "duration_ms": 42,
  "truncated": false,
  "export": null
}
```

`left` retains every left row, filling the right columns with nulls for missing matches or NULL keys. Switching to `inner` keeps only the first two rows in this example. Results follow the left read order. Use `ORDER BY` for a stable order. Output columns carry source prefixes and include only explicitly selected keys. Empty results retain `columns` and `masked_columns`. With `best_effort` consistency there is no common snapshot. Data can change between reads or batches.

**Mixed engines.** Check the [versions and directions tested together](mixed-join.md). Use `describe_datasource` to find candidate columns. Its primary-key flag alone cannot establish signedness or a visible, single-column unique index. The gateway checks both before reading business rows. Text keys are rejected even if both collations match. Filtering and ordering use the left server’s semantics. Never copy keys to a second query or reverse a denied route.

**Supported queries**

- Pass exactly the three objects shown above, with no unknown fields. Either `database` can be omitted if the default is authorized. Each side uses one physical table and up to 32 distinct output columns. Virtual and stored generated columns are excluded from projections, filters, ordering and join keys. Writes, unmasking, exports, custom batch sizes and right-side SQL are rejected.
- The left side accepts a single `SELECT` up to 16 KiB. Order by physical columns. `WHERE` allows column-to-literal comparisons, `IS [NOT] NULL`, `IN` with up to 200 literals, `AND/OR` and parentheses. Stars, aliases, computed projections, functions, subqueries, joins, CTEs, set operations, aggregates, windows, locks, comments, hints, `LIMIT/OFFSET` and multiple statements are rejected. Masked columns cannot filter or order the result.
- Use one unqualified physical key per side for equality. Both must be `INT` or both `BIGINT` with matching signedness. Masked keys and automatically detected sensitive keys are rejected, even with a manual `off` override for the latter.
- The right key needs a full single-column primary or unique index. Composite, prefix and expression indexes do not qualify. The gateway checks `information_schema.statistics` for `IS_VISIBLE='YES'`. If that field is unavailable, it checks for `IGNORED='NO'` instead. Unverified visibility blocks the join.
- The gateway adds `LIMIT L+1` on the left to detect overflow. It batches distinct non-null keys in first-seen order. No keys means no right business query, though authorization and metadata checks still apply. Defaults are 2,000 left rows and 200 keys per batch. The 64 KiB row limit per side includes hidden keys and overhead. The estimate reserves at least four bytes per declared text character for the utf8mb4 connection, even for single-byte source encodings. Large types such as `TEXT`, `BLOB` and `JSON`, unknown projection types and unverifiable widths fail with `JOIN_LIMIT_EXCEEDED`. Remove those columns even if the query returns few rows. [Budgets and the deadline](configuration.md#gateway_mcp_join_routes) cover the whole request.

Use a unique `X-Request-ID` of at most 36 characters to correlate a join with its audit row. The HTTP header can carry a longer trace ID, but the tool assigns a UUID for the audit row and returns it as `request_id`. If the supplied ID is already in use, the gateway blocks the join before upstream access. It tries to record the failure under a fresh UUID and returns that ID if the insert succeeds. Use the tool result ID for audit lookup.

**Handling failures.** Check MCP `isError` and the error's `error.code`, `error.message` and `error.request_id`. Failures return no partial rows or export credential.

| Error code | Next step |
|---|---|
| `INVALID_ARGUMENT`, `SQL_PARSE_ERROR` | Check `inputSchema` for allowed fields and simplify the left SQL. |
| `JOIN_ROUTE_DENIED`, `JOIN_ACCESS_CHANGED` | Stop and ask the administrator to check token identity, direction, endpoints, grants and rules. Do not reverse the join automatically. |
| `DATABASE_NOT_EXPOSED`, `DATABASE_DENIED`, `TABLE_DENIED`, `FIELD_DENIED` | Check exposure and grants on both sides, including hidden keys, filter and sort columns. |
| `FIELD_SCOPE_CHECK_FAILED` | Check table and column metadata on both sides. Replace generated columns with authorized base columns. |
| `JOIN_MASKED_PREDICATE`, `JOIN_KEY_UNSUPPORTED` | Remove filters or ordering on masked columns. Verify approved non-sensitive keys, types and visibility of the right unique index. |
| `JOIN_LIMIT_EXCEEDED`, `QUERY_TIMEOUT` | Narrow the left filter, project fewer columns or check indexes. Do not add `LIMIT`. |
| `JOIN_RESULT_INVALID`, `AUDIT_UNAVAILABLE`, `DB_UNAVAILABLE`, `DB_ERROR` | Keep the request ID for an administrator to check upstream results, connectivity and audit status. |

### Concurrency and rate limits

All tools share admission control. `join_query` also takes one dedicated join slot.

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

`missing_token` / `invalid_token` (HTTP 401), `auth_unavailable` (HTTP 503), `INVALID_ARGUMENT`, `DATABASE_NOT_EXPOSED`, `DATABASE_DENIED`, `DATASOURCE_NOT_FOUND`, `DATASOURCE_AMBIGUOUS`, `DATASOURCE_DISABLED`, `DATASOURCE_DENIED`, `TABLE_DENIED`, `FIELD_DENIED`, `FIELDS_REQUIRED`, `FIELD_SCOPE_CHECK_FAILED`, `EMPTY_SQL`, `SQL_PARSE_ERROR`, `MULTI_STATEMENT`, `DDL_BLOCKED`, `UNSUPPORTED_STATEMENT`, `LOCKING_READ`, `INTO_OUTFILE`, `WRITE_ON_READONLY`, `NO_WHERE`, `QUERY_TIMEOUT`, `WRITE_LIMIT_EXCEEDED`, `RATE_LIMITED`, `TOO_MANY_CONCURRENT`, `EXPORT_UNAVAILABLE`, `JOIN_ROUTE_DENIED`, `JOIN_ACCESS_CHANGED`, `JOIN_KEY_UNSUPPORTED`, `JOIN_MASKED_PREDICATE`, `JOIN_RESULT_INVALID`, `JOIN_LIMIT_EXCEEDED`, `CREDENTIAL_ISSUE_DENIED`, `AUDIT_UNAVAILABLE`, `DB_UNAVAILABLE`, `DB_ERROR`, `INTERNAL_ERROR`.

`NO_WHERE` also covers UPDATE/DELETE whose `WHERE` is always true (for example `WHERE 1=1` or `WHERE TRUE`). `QUERY_TIMEOUT` covers an `execute_sql` statement timeout or the overall `join_query` deadline. The gateway attempts to cancel an active business query. `WRITE_LIMIT_EXCEEDED` means the UPDATE/DELETE touched more than `GATEWAY_MCP_WRITE_MAX_AFFECTED_ROWS` rows and was rolled back. `RATE_LIMITED` means the token spent its per-minute budget, and `TOO_MANY_CONCURRENT` means the gateway or the token already has the maximum number of calls in flight; both are transient and safe to retry after a short delay.

The messages of `DATABASE_NOT_EXPOSED` and `DATABASE_DENIED` contain only the database name, not table schemas: the former says an admin has not checked that database into the datasource's accessible databases, the latter says the database is exposed but the token has no authorization for it.

The `WRITE_ON_READONLY` message now names both the datasource and the database (the same database name can be exposed by several datasources). Credentials auto-issued by an agent are always read-only; a rejected write says so and whether the database itself is writable. Credentials issued manually in the admin console may run DML on writable databases.
