# MCP 工具

[English](mcp-tools.md) | [简体中文](mcp-tools.zh-CN.md)

所有工具的 `datasource` 参数都支持**精确名称**或**唯一业务描述片段**：数据源备注（管理端「备注」）可作为别名，例如备注为“示例业务库”时可直接传 `"示例业务库"`；匹配到多个数据源时返回 `DATASOURCE_AMBIGUOUS` 和候选清单。

先用 `list_datasources` 确认数据源和库，再用 `describe_datasource` 或 `search_objects` 核对表与列。同一数据源内的查询（含跨库关联）用 `execute_sql`。两个数据源之间的小结果关联请先检查 [`join_query`](#join_query) 是否可用。

### list_datasources

无参数，返回当前 Token 可访问的启用数据源：

```json
{"request_id": "...", "count": 1,
 "datasources": [{"name": "demo", "description": "示例业务库", "default_database": "demo",
                  "is_read_only": true,
                  "databases": [{"name": "demo", "read_only": true}, {"name": "report", "read_only": false, "description": "财务月报"}]}]}
```

- 当 Token 无权访问默认库时，`list_datasources` 和 `describe_datasource` 的 `default_database` 返回 `null`。
- `databases[]` 是该 Token 在该数据源下的**可用库**（可访问 ∩ 已授权），`read_only` 为合并了数据源总开关的**有效**策略；Token 在该数据源下无任何可用库时为 `[]`。
- `list_datasources`、`describe_datasource` 和 `search_objects` 仅对有非空备注的可用库返回 `databases[].description`（管理员填写，最多 256 个字符）。与数据源描述不同，库备注只用于辅助选库，不能作为别名。`database` 参数应传 `databases[].name`，例如查询财务月报时传 `report`。备注不改变访问或读写权限。
- `is_read_only` 保留但降级为**数据源聚合字段**（总开关只读，或全部可用库都只读），不随 Token 变化；判断单个库能否写请看 `databases[].read_only`。

### describe_datasource

一次返回表结构，避免“先查表、再查字段”两轮：

```json
{"datasource": "示例业务库", "pattern": "批次 卡密", "include_columns": true, "limit": 50}
```

- `pattern` 可选（≤128 字符），空格分隔多词时需同时满足，匹配表名、表注释、列名、列注释。
- `database` 可选，限定库名；不传时在**全部可用库**内检索。传了未暴露的库返回 `DATABASE_NOT_EXPOSED`，已暴露但该 Token 无任何授权返回 `DATABASE_DENIED`（两者都不返回空结果，避免误判为「这个库没有表」）。
- `include_columns=false` 只返回表清单，适合大库。
- `limit` 表数量上限 1-100（默认 50）；每表最多返回 100 个字段，总字段上限 3000，超出时 `truncated=true`。
- 返回 `description`、`default_database`、`is_read_only`（聚合字段）、`databases[]`（可用库与有效 `read_only`）与 `tables[]`；每张表含 `database/table/comment/columns[]`，字段含 `name/data_type/nullable/primary_key/comment`。

### search_objects

```json
{"datasource": "demo", "pattern": "order", "object_type": "all", "database": null}
```

- `pattern` 1-128 字符，空格分隔多词时需同时满足；匹配表名、列名、表注释与列注释（`% _ \` 已转义）。
- `object_type` 取 `all/table/column`。
- `database` 可选，语义与拒绝口径同 `describe_datasource`：不传检索全部可用库，未暴露/未授权分别返回 `DATABASE_NOT_EXPOSED` / `DATABASE_DENIED`。响应回显 `database` 与 `databases[]`。
- 结果带 `comment`，按相关度排序（名称完全匹配 > 前缀 > 子串 > 注释），最多 200 条，超出时 `truncated=true`。

### execute_sql

```json
{"datasource": "demo", "sql": "SELECT id, phone FROM users WHERE id = 1", "database": "report"}
```

- `database` 可选：本次执行的**有效默认库**，只决定未写库名的表落在哪个库，**不扩大授权范围**；不传时用数据源默认库。SQL 里出现的每个 `库.表` 仍逐一通过暴露与授权校验。
- 传了未暴露的库返回 `DATABASE_NOT_EXPOSED`，已暴露但该 Token 无该库授权返回 `DATABASE_DENIED`；两者消息只含库名，不出现表结构。
- 上游返回 1146（表不存在）且 SQL 有未限定库名的表时，网关在其他已授权可用库里查找同名表，并在错误消息末尾追加候选库名，**不会自动切换库**。

返回行是数组的数组（避免重名列丢失）：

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

写操作返回 `columns=[]`、`rows=[]`，`row_count` 为受影响行数，同样带 `truncated=false` 等四个字段；结果超限时的截断、`hint` 与 `export` 见 6.6。

错误以 MCP `isError=true` 返回，文本为 JSON：

```json
{"error": {"code": "WRITE_ON_READONLY", "message": "数据源 demo 的库 report 为只读，禁止写操作；跨库写语句的任一目标库只读即拒绝", "request_id": "..."}}
```

工具执行、准入控制和缺失身份错误都以 MCP `isError=true` 响应携带这段 JSON。HTTP 鉴权拒绝与 `/api/exchange` 错误也使用相同的 `{"error": {"code", "message", "request_id"}}` 响应体，并返回相应的 HTTP 状态码。`request_id` 通常与 HTTP 响应的 `X-Request-ID`、该次调用的审计记录、日志行里的 `request_id` 完全一致，一次失败的 Agent 调用可以端到端串联。也可以自行传入 `X-Request-ID`（字母、数字、`.`、`_`、`:`、`-`，最长 128 字符）以延续上游链路 id。

### issue_export_credential

```json
{"datasource": "demo", "sql": "SELECT id, phone FROM users WHERE ...", "reason": "导出某商户 2026-10 订单", "database": "report"}
```

已知结果集会超过返回上限、或 `execute_sql` 会超时时，在跑脚本前直接换一张短期 MySQL 只读凭证：

```json
{
  "request_id": "9c1e...",
  "protocol": "mysql",
  "host": "192.0.2.12",
  "port": 3307,
  "user": "exp_9f3a1c7b2d85",
  "password": "<只在本响应中出现一次>",
  "database": "demo",
  "source_ip": "192.168.1.20",
  "expires_at": "2026-10-28T07:30:00Z",
  "sql": "SELECT id, phone FROM users WHERE ...",
  "mask_mode": "inherit",
  "notice": "该凭证仅用于本次导出...",
  "sample_code": "import csv\nimport os\n..."
}
```

- `sql` 必填：签发前按该 Token 的授权范围与只读策略预检，但不执行；写语句、DDL、越权直接拒绝。
- `reason` 必填（≤200 字符）：写入审计，用于区分主动申请和截断兜底。
- `database` 可选：凭证的**目标库**，不传时取数据源默认库；返回的 `database` 是实际生效的目标库，凭证签发即固化。
- `unmask` 可选，默认 `false` 保持脱敏：仅在用户明确要求原始数据、且当前 Token 已被管理员授予「非脱敏导出能力」时传 `true`；还需网关 `GATEWAY_ALLOW_UNMASKED_EXPORT=true`，否则直接拒绝。
- 返回的 `mask_mode` 为 `inherit` 或 `off`；`off` 表示该凭证通过 MySQL 协议取到的是明文，`notice` 也会给出对应提示。
- 有效期固定为 `GATEWAY_SHORT_CREDENTIAL_TTL_MINUTES`（分钟）；同一 Token + 数据源的活跃凭证受 `GATEWAY_MCP_EXPORT_MAX_ACTIVE` 限制。
- `source_ip` 是本次 MCP 请求被网关看到的来源 IP，取数脚本必须从同一地址连接（6.7）；MCP 侧不允许调用方指定绑定值。
- 不要把返回的密码写进代码或配置文件；脚本从 `GATEWAY_EXPORT_PASSWORD` 环境变量读取（见 `sample_code`）。
- 通道未启用或未配置 `ADVERTISE_HOST` 时返回 `EXPORT_UNAVAILABLE`；参数非法返回 `INVALID_ARGUMENT`。

### join_query

门户签发的个人 MCP Token 不允许调用此工具，即使工具可见也会拒绝。只有管理员签发且满足路由绑定的 Token 或符合条件的短凭据才可使用，原有路由和权限检查保持不变。

**首次调用。** 例如，要为失败订单补充会员等级和脱敏手机号，请先确认这条从订单源到会员源的数据流已经获准。右库会收到涉及的用户 ID，即使结果中不显示 ID。

1. 读取 `initialize` 的说明，检查 `tools/list` 中 `join_query` 的 `inputSchema`。默认只有原来的五个工具。若没有第六个工具，重新连接后仍缺失，请让管理员核对[开关和路由](configuration.zh-CN.md#gateway_mcp_join_routes)。不要改用两次查询手动传递键值。
2. 分别查看两个数据源的结构，核对实际库名、表和字段。工具可见不代表当前 Token 有权使用具体路由。示例需要左侧 `trade.orders` 的 `id, status, user_id` 和右侧 `crm.members` 的 `id, tier, phone` 的读取权限，包括筛选列与两个隐藏键。
3. 用 `tools/call` 调用 `join_query`，将下面的对象作为 `arguments`。只在左侧写 SQL，右侧列出需要补充的字段。

```json
{
  "left": {"datasource": "orders-ro", "database": "trade",
           "sql": "SELECT id FROM orders WHERE status = 'failed' ORDER BY id"},
  "right": {"datasource": "members-ro", "database": "crm",
            "table": "members", "columns": ["tier", "phone"]},
  "join": {"type": "left", "left_key": "user_id", "right_key": "id"}
}
```

**合成结果。** 两笔订单属于同一会员，第三笔没有匹配的会员。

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

`left` 保留左侧每一行，键为 NULL 或未匹配时右侧补空。改成 `inner` 后示例只剩前两行。结果按左侧读取顺序排列，可用 `ORDER BY` 指定稳定顺序。左右列名带来源前缀，只有显式选择的键才会出现在结果里。空结果仍有 `columns` 和 `masked_columns`。`best_effort` 表示双侧和各批之间没有统一快照，数据可能变化。

**混合引擎。** 先核对[实测版本和方向](mixed-join.zh-CN.md)。可用 `describe_datasource` 查找候选列，单凭主键标记无法判断符号属性或确认完整可见的单列唯一索引。网关会在读取业务行前核验。即使排序规则相同，也不接受字符键。筛选和排序遵循左端语义。路由拒绝后禁止手动传键或交换左右端。

**适用范围**

- 仅接受示例中的三个对象和已列出的字段。两侧 `database` 均可省略，默认库仍需授权。每侧一张物理表，最多 32 个不重复的输出列。虚拟生成列和存储生成列均不可用于输出、筛选、排序或关联键。拒绝写入、明文模式、导出、自定批大小和右侧 SQL。
- 左侧为单条、不超过 16 KiB 的 `SELECT`。可以按物理列排序，`WHERE` 支持列与字面量比较、`IS [NOT] NULL`、最多 200 个字面量的 `IN`、`AND/OR` 与括号。拒绝星号、别名、表达式投影、函数、子查询、JOIN、CTE、集合运算、聚合、窗口、锁、注释、提示、`LIMIT/OFFSET` 与多语句。禁止用脱敏列筛选或排序。
- 单键等值关联只接受两侧同为 `INT` 或同为 `BIGINT`、符号属性一致的物理列。键名不加表前缀。脱敏键和自动识别的敏感键均不可用，后者即使手动设为 `off` 也会拒绝。
- 右侧关联键需要完整的单列主键或唯一索引，复合、前缀和表达式索引均不符合要求。网关须从 `information_schema.statistics` 确认 `IS_VISIBLE='YES'`。若引擎缺少该字段，则检查 `IGNORED='NO'`。无法确认可见性时拒绝关联。
- 网关为左侧加 `LIMIT L+1` 检查溢出，去重非空键后按首次出现顺序分批发送给右侧。无键时跳过右侧业务查询，仍校验权限和元数据。默认上限为 2,000 行、每批 200 个键。单侧投影行宽上限为 64 KiB，包含隐藏键和行列开销。即使源列为单字节编码，也按 utf8mb4 连接为声明的每个字符至少预留 4 字节。投影包含 `TEXT`、`BLOB`、`JSON` 等大字段、未知类型或宽度无法核实时返回 `JOIN_LIMIT_EXCEEDED`。这种情况下须移除相关列，缩小行数无效。[预算与总时限](configuration.zh-CN.md#gateway_mcp_join_routes)涵盖整次请求。

建议每次关联调用使用唯一且不超过 36 个字符的 `X-Request-ID`。更长的合法链路 ID 会保留在 HTTP 响应头中，工具为审计另生成 UUID 并在 `request_id` 中返回。若写入意图时 ID 已被占用，网关会在访问上游前停止，尝试用新 UUID 单独记录失败，写入成功时返回该 UUID。查审计时请使用工具返回的 ID。

**失败处理。** MCP 工具失败时检查 `isError` 和错误中的 `error.code`、`error.message`、`error.request_id`。不会返回部分结果或导出凭证。

| 错误码 | 下一步 |
|---|---|
| `INVALID_ARGUMENT`、`SQL_PARSE_ERROR` | 对照 `inputSchema`，只传示例中的字段，简化左侧 SQL。 |
| `JOIN_ROUTE_DENIED`、`JOIN_ACCESS_CHANGED` | 停止调用，请管理员核对 Token、方向、端点、授权和规则。不要自动交换左右两侧。 |
| `DATABASE_NOT_EXPOSED`、`DATABASE_DENIED`、`TABLE_DENIED`、`FIELD_DENIED` | 检查两侧可用库与最小授权，包括隐藏键、筛选和排序列。 |
| `FIELD_SCOPE_CHECK_FAILED` | 检查两侧表和列的元数据，移除生成列，改选已授权的普通列。 |
| `JOIN_MASKED_PREDICATE`、`JOIN_KEY_UNSUPPORTED` | 移除敏感列上的条件或排序，核对已批准的非敏感键、类型和右侧唯一索引的可见性。 |
| `JOIN_LIMIT_EXCEEDED`、`QUERY_TIMEOUT` | 缩小左侧筛选范围、减少输出列或检查索引。不要添加 `LIMIT`。 |
| `JOIN_RESULT_INVALID`、`AUDIT_UNAVAILABLE`、`DB_UNAVAILABLE`、`DB_ERROR` | 保留请求 ID，交由管理员核对上游结果、连接和审计状态。 |

### 并发与限流

五个工具（包括元数据类工具；开启 `join_query` 时为六个）都经过同一套准入控制，关联查询再额外占用专用并发名额：

- `GATEWAY_MCP_MAX_CONCURRENT` 限制网关整体的在途工具调用数。
- `GATEWAY_MCP_MAX_CONCURRENT_PER_TOKEN` 限制单个 Token 的在途调用数；`0` 表示不限制单 Token，只保留全局上限。
- `GATEWAY_MCP_RATE_LIMIT_PER_MINUTE` 限制单个 Token 在固定 60 秒窗口内的调用次数；`0` 表示关闭。

超过上限的调用立即返回 `TOO_MANY_CONCURRENT` 或 `RATE_LIMITED`，不会排队等待，避免一个慢查询把后续请求全部堵在网关里。被限流的调用只记日志、不写审计：为每次拒绝写一行审计，反而会放大限流本来要卸载的负载。

### Token 授权范围

- **四级白名单**：数据源 → 库 → 表 → 字段。任一层留空表示该层不限制；选下级必须包含上级；表被选中但未勾选字段时，该表字段不受限。
- 任何一层的「全部」都不越过该数据源的可访问库；数据源级「全部表」等价于所有可访问库都设为「全部表」。
- 库层有三种状态：全部表 / 指定表 / 不允许。库级「全部表」条目上限 512，超出时提示改用数据源级「全部表」。
- 字段受限时，`execute_sql` 会校验投影、`WHERE/JOIN/GROUP BY/HAVING/ORDER BY` 以及写语句的 `SET/WHERE/INSERT` 列；`SELECT *` / `t.*` 自动展开为允许字段后再执行。无法确定字段归属或读取表结构失败时直接拒绝，不放过。
- `search_objects` / `describe_datasource` 只返回该 Token 可用库内的表与字段。
- 编辑授权范围立即生效且不轮换 Token 明文；停用、删除 Token 的行为不变。
- 授权只做数据源/库/表/列白名单，不做行级过滤（不会自动注入 WHERE 条件）。

### 错误码

`missing_token` / `invalid_token`（HTTP 401）、`auth_unavailable`（HTTP 503）、`INVALID_ARGUMENT`、`DATABASE_NOT_EXPOSED`、`DATABASE_DENIED`、`DATASOURCE_NOT_FOUND`、`DATASOURCE_AMBIGUOUS`、`DATASOURCE_DISABLED`、`DATASOURCE_DENIED`、`TABLE_DENIED`、`FIELD_DENIED`、`FIELDS_REQUIRED`、`FIELD_SCOPE_CHECK_FAILED`、`EMPTY_SQL`、`SQL_PARSE_ERROR`、`MULTI_STATEMENT`、`DDL_BLOCKED`、`UNSUPPORTED_STATEMENT`、`LOCKING_READ`、`INTO_OUTFILE`、`WRITE_ON_READONLY`、`NO_WHERE`、`QUERY_TIMEOUT`、`WRITE_LIMIT_EXCEEDED`、`RATE_LIMITED`、`TOO_MANY_CONCURRENT`、`EXPORT_UNAVAILABLE`、`JOIN_ROUTE_DENIED`、`JOIN_ACCESS_CHANGED`、`JOIN_KEY_UNSUPPORTED`、`JOIN_MASKED_PREDICATE`、`JOIN_RESULT_INVALID`、`JOIN_LIMIT_EXCEEDED`、`CREDENTIAL_ISSUE_DENIED`、`AUDIT_UNAVAILABLE`、`DB_UNAVAILABLE`、`DB_ERROR`、`INTERNAL_ERROR`。

`NO_WHERE` 同时覆盖 WHERE 恒真的 UPDATE/DELETE（如 `WHERE 1=1`、`WHERE TRUE`）。`QUERY_TIMEOUT` 表示 `execute_sql` 语句超时或 `join_query` 超过总时限，网关会尝试中止正在执行的业务查询；`WRITE_LIMIT_EXCEEDED` 表示 UPDATE/DELETE 影响行数超过 `GATEWAY_MCP_WRITE_MAX_AFFECTED_ROWS`，事务已回滚。`RATE_LIMITED` 表示当前 Token 用完了每分钟配额，`TOO_MANY_CONCURRENT` 表示网关或该 Token 的在途调用已达上限；两者都是瞬时错误，短暂等待后重试即可。

`DATABASE_NOT_EXPOSED` 与 `DATABASE_DENIED` 的消息只含库名、不含表结构：前者说明该库没被管理员勾进数据源的可访问库，后者说明库已暴露但 Token 没有该库授权。

`WRITE_ON_READONLY` 的消息同时给出数据源名与库名（同名库可能挂在多个数据源下）。agent 自动签发的导出凭证恒只读，写语句被拒时会说明这是凭证类型限制、该库本身是否可写；管理端手动签发的凭证在可写库上允许 DML。
