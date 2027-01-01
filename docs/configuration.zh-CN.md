# 环境变量

[English](configuration.md) | [简体中文](configuration.zh-CN.md)

| 变量 | 必填 | 默认 | 说明 |
|------|------|------|------|
| `GATEWAY_MASTER_KEY` | 是 | — | base64 32 字节；加密数据源密码、派生会话/脱敏密钥 |
| `GATEWAY_ADMIN_USER` | 首次启动 | — | 管理员用户名，1-64 字符 |
| `GATEWAY_ADMIN_PASSWORD` | 首次启动 | — | 管理员密码，至少 8 字符 |
| `GATEWAY_DB_PATH` | 否 | `data/gateway.db`（容器内 `/data/gateway.db`） | 未配置服务端管理库时使用的 SQLite 文件路径 |
| `GATEWAY_DB_URL` | 否 | — | 完整的 SQLAlchemy 异步 URL（如 `mysql+aiomysql://...`、`postgresql://...`；PostgreSQL 需安装 `asyncpg`）；配置后覆盖下列 MySQL 简写 |
| `GATEWAY_DB_HOST` | 否 | — | 外部 MySQL 管理库主机；配置后必须同时提供账号与密码；与 `GATEWAY_DB_URL` 都留空时使用 SQLite |
| `GATEWAY_DB_PORT` | 否 | `3306` | 管理库端口 |
| `GATEWAY_DB_USER` | 否 | — | 管理库账号 |
| `GATEWAY_DB_PASSWORD` | 否 | — | 管理库密码 |
| `GATEWAY_DB_NAME` | 否 | `db_gateway` | 管理库名 |
| `GATEWAY_COOKIE_SECURE` | 否 | `false` | HTTPS 下设为 `true`；同时启用 `Strict-Transport-Security` 响应头 |
| `GATEWAY_ADMIN_LOGIN_MAX_ATTEMPTS` | 否 | `5` | 同一用户名+客户端 IP 在窗口内允许的登录失败次数，超过后临时锁定（1-100） |
| `GATEWAY_ADMIN_LOGIN_WINDOW_SECONDS` | 否 | `300` | 管理员登录失败计数窗口（10-86400） |
| `GATEWAY_ADMIN_LOGIN_LOCK_SECONDS` | 否 | `900` | 登录失败过多后的临时锁定时长（10-86400）；计数在进程内，多 worker 各自限速 |
| `GATEWAY_ADMIN_SESSION_IDLE_MINUTES` | 否 | `30` | 管理台会话空闲超时（1-1440）分钟；有操作会自动续期，绝对有效期仍为 8 小时 |
| `GATEWAY_ADMIN_MFA_MODE` | 否 | `change` | 绑定认证器后，`off` 跳过二次验证，`always` 每次验证。`change` 仅在有效的受信设备 Cookie、浏览器指纹和 IP 均匹配时跳过验证。信任自通过二次验证起最长 30 天，普通登录不续期。登录记录保存在 `admin_login_event`，清理记录也会移除对应信任。 |
| `GATEWAY_LOG_LEVEL` | 否 | `INFO` | 日志级别 |
| `GATEWAY_LOG_FORMAT` | 否 | `text` | `text` 为人类可读格式；`json` 让应用自身的日志每行输出一个 JSON 对象，含 `ts`、`level`、`logger`、`message`、`request_id`（uvicorn 自己的启动/访问日志仍为纯文本） |
| `GATEWAY_METRICS_ENABLED` | 否 | `false` | 在 `/metrics` 暴露 Prometheus 指标（HTTP、MCP 工具调用、在途调用数、连接池占用）；关闭时该路由不存在 |
| `GATEWAY_AUDIT_RETENTION_DAYS` | 否 | `180` | 首次建库的默认保留天数（1-3650） |
| `GATEWAY_AUDIT_REQUIRE_SERVER_BACKEND` | 否 | `false` | 为 `true` 时管理库使用 SQLite 将拒绝启动。审计写入是 fail-closed，而 SQLite 写操作串行，生产环境建议开启 |
| `GATEWAY_HOST` / `GATEWAY_PORT` | 否 | `0.0.0.0` / `8080` | 代码内配置项；Compose 用 `GATEWAY_PORT` 映射宿主端口 |
| `GATEWAY_DATASOURCE_POOL_SIZE` / `_MAX_OVERFLOW` | 否 | `5` / `5` | 每个业务数据源引擎的连接池大小（1-200 / 0-200）；单数据源最坏情况为两者之和 |
| `GATEWAY_DATASOURCE_POOL_RECYCLE_SECONDS` | 否 | `3600` | 业务连接超过该秒数后重建（0-86400）；`0` 表示不回收 |
| `GATEWAY_DATASOURCE_HEALTH_INTERVAL_SECONDS` | 否 | `60` | 每隔 N 秒对启用中的数据源执行一次探测（0 或 10-86400；`0` 关闭）。仅为首次启动的默认值：在设置页保存过后以数据库值为准。状态只展示在数据源列表，不参与查询与策略判定 |
| `GATEWAY_MYSQL_EXPORT_ENABLED` | 否 | `false` | 开启 MySQL 导出通道（[临时导出账号](export-credential.zh-CN.md)）；关闭时不监听、不加载协议层 |
| `GATEWAY_ALLOW_UNMASKED_EXPORT` | 否 | `false` | 非脱敏导出全局开关。为 `false` 时任何导出凭证都不能绕过脱敏；开启后仍需在签发页勾选或为 Token 授予能力（[非脱敏导出](export-credential.zh-CN.md#69-非脱敏导出)） |
| `GATEWAY_MYSQL_EXPORT_HOST` / `_PORT` | 否 | `0.0.0.0` / `3307` | 容器内监听地址/端口；端口不得与 `GATEWAY_PORT` 相同 |
| `GATEWAY_MYSQL_EXPORT_ALLOW_CIDRS` | 否 | 空 | 导出通道来源白名单的**首次引导值**；设置页保存过则以 DB 为准（[来源 IP 白名单](admin-ui.zh-CN.md#51-来源-ip-白名单)）。两边都空 = 拒绝所有导出连接，进程照常启动 |
| `GATEWAY_MYSQL_EXPORT_MAX_CONCURRENT` / `_MAX_ROWS` / `_MAX_SECONDS` | 否 | `2` / `1000000` / `600` | 并发、行数与时长上限（[配额与中止](export-credential.zh-CN.md#64-配额与中止)） |
| `GATEWAY_MYSQL_EXPORT_QUERY_TIMEOUT_SECONDS` | 否 | `60` | 单条导出语句开始返回行前的执行超时（秒）；`0` 表示不限制 |
| `GATEWAY_LONG_CREDENTIAL_MAX_DAYS` | 否 | `30` | 长期导出凭证的最大有效时长（天，1-3650）；签发时必填且不得超过该值（[签发与连接](export-credential.zh-CN.md#62-签发与连接)） |
| `GATEWAY_MYSQL_EXPORT_FETCH_BATCH` | 否 | `10000` | 每次从上游 `fetchmany` 的行数（100-1000000） |
| `GATEWAY_MYSQL_EXPORT_ADVERTISE_HOST` | 自动签发时必填 | 空 | 客户端可达的导出地址；留空且监听为通配地址时只截断不签发（6.6） |
| `GATEWAY_MYSQL_EXPORT_ADVERTISE_PORT` | 否 | `0` | `0` = 使用 `MYSQL_EXPORT_PORT`；端口映射与监听端口不一致时（如容器 3307、宿主 13307）必须显式配置 |
| `GATEWAY_EXPORT_BIND` | 否 | `127.0.0.1` | 仅 Compose 使用：导出端口绑定的宿主网卡 IP，必须显式填内网 IP |
| `GATEWAY_MCP_LANGUAGE` | 否 | `zh` | Agent 侧服务端语言（`zh` 或 `en`）：MCP 指令与工具描述、MCP 工具错误 `message`/`notice`/`hint` 文案、MySQL 导出通道（`:3307`）错误文本，以及 `/api/exchange` 未传 `?lang=`/`Accept-Language` 时的默认消息语言；管理端语言仍跟随浏览器/Cookie，不受此项影响 |
| `GATEWAY_MCP_RESULT_MAX_ROWS` | 否 | `2000` | MCP `execute_sql` 返回给 AI 的行数软上限，`0` = 不限制（6.6） |
| `GATEWAY_MCP_RESULT_MAX_BYTES` | 否 | `2000000` | MCP 结果的 JSON 序列化 UTF-8 字节上限，`0` = 不限制 |
| `GATEWAY_MCP_QUERY_TIMEOUT_SECONDS` | 否 | `30` | 单条 MCP SQL 的实际执行时限（0-3600 秒，`0` = 不限制）；超时后上游语句被 KILL，连接被丢弃 |
| `GATEWAY_MCP_WRITE_MAX_AFFECTED_ROWS` | 否 | `1000` | UPDATE/DELETE 影响行数超过该值时整体回滚并返回 `WRITE_LIMIT_EXCEEDED`；`0` = 不限制 |
| `GATEWAY_MCP_MAX_CONCURRENT` | 否 | `32` | 网关整体在途 MCP 工具调用上限（1-1000）；超限立即返回 `TOO_MANY_CONCURRENT`，不排队 |
| `GATEWAY_MCP_MAX_CONCURRENT_PER_TOKEN` | 否 | `4` | 单个 Token 的在途 MCP 调用上限（0-1000）；`0` 表示只保留网关全局上限 |
| `GATEWAY_MCP_RATE_LIMIT_PER_MINUTE` | 否 | `120` | 单个 Token 在固定 60 秒窗口内的调用配额（0-100000）；超限返回 `RATE_LIMITED`；`0` 表示关闭 |
| `GATEWAY_MCP_EXPORT_AUTO_ISSUE` | 否 | `true` | 结果超限时自动签发临时导出凭证；导出通道未启用时该项不生效 |
| `GATEWAY_SHORT_CREDENTIAL_TTL_MINUTES` | 否 | `30` | 所有短期凭证的统一有效期（分钟，1-1440）：Agent 自动签发的导出账号、管理端签发的短期导出账号、`sc_` 换发凭证的缺省值；不得超过 `GATEWAY_EXCHANGE_MAX_TTL_MINUTES` |
| `GATEWAY_MCP_EXPORT_MAX_ACTIVE` | 否 | `3` | 同 Token + 数据源的在途自动凭证上限，超出时先撤销最旧的自动凭证；手工签发的凭证不受影响 |
| `GATEWAY_EXCHANGE_MAX_TTL_MINUTES` | 否 | `60` | 换发请求可指定的有效期上限（分钟，1-1440）；不得小于 `GATEWAY_SHORT_CREDENTIAL_TTL_MINUTES` |
| `GATEWAY_MCP_JOIN_ENABLED` | 否 | `false` | 跨实例连表 `join_query` 开关；启动时决定是否注册该工具（关闭时工具清单仍为五个） |
| `GATEWAY_MCP_JOIN_ROUTES` | 否 | `[]` | 有方向的路由 JSON 数组，启用时至少配置一条。见下方[路由示例](#gateway_mcp_join_routes)。 |
| `GATEWAY_MCP_JOIN_MAX_LEFT_ROWS` | 否 | `2000` | 左侧读取与最终输出行数上限；溢出时整个查询失败且不向右侧发批 |
| `GATEWAY_MCP_JOIN_BATCH_SIZE` | 否 | `200` | 右侧每批键数上限，不得大于左侧行数上限；占位符数等于本批实际键数 |
| `GATEWAY_MCP_JOIN_MAX_WORK_BYTES` | 否 | `8000000` | 单次查询按左行、键集合、右表、批缓冲和结果累计的字节预算。超限返回 `JOIN_LIMIT_EXCEEDED`。进程 RSS 还受驱动缓冲与并发影响。 |
| `GATEWAY_MCP_JOIN_MAX_RESULT_BYTES` | 否 | `2000000` | 工具结果 JSON 文本按实际 MCP `TextContent` 序列化后的 UTF-8 字节上限（与 FastMCP 使用同一实现，不是整条 MCP 传输消息） |
| `GATEWAY_MCP_JOIN_TIMEOUT_SECONDS` | 否 | `30` | 从准入到终态审计的总预算（秒），以同一绝对截止时间约束预检、审计意图、等池、元数据、两侧读取、合并、收尾与终态审计；超时后进入独立的短时清理与失败审计路径 |
| `GATEWAY_MCP_JOIN_MAX_CONCURRENT` | 否 | `2` | 单进程关联查询并发上限；另限制每 Token 同时 1 个。四并发超过本地普通查询干扰门槛，详见[验收证据](join-acceptance.zh-CN.md)。 |
| `GATEWAY_MCP_ALLOW_CIDRS` | 否 | 空 | MCP 入口来源白名单的首次引导值；同样在设置页维护。**与导出通道口径相反**：DB 和环境变量都没配过时不限制来源（升级不会挡掉已接入的调用方），配过之后白名单外一律 403 |
| `GATEWAY_TRUSTED_PROXIES` | 否 | 空 | 逗号分隔的代理网段；只有 TCP 对端落在其中才采信 `X-Forwarded-For`，并自右向左取第一个非可信跳。直接对外暴露时留空，否则来源 IP 可被伪造 |

管理库的取值顺序：`GATEWAY_DB_URL` → `GATEWAY_DB_HOST` 等 MySQL 简写 → `GATEWAY_DB_PATH` 指向的 SQLite 文件。SQLite 只适合单实例、低并发；多副本或生产部署请使用外部 MySQL（或 PostgreSQL）。MySQL 管理库启动时按文件名顺序重放 `migrations/*.sql`，账号需要建表权限；其他后端由 ORM 元数据建表。已实测 MySQL 8.0（两种写法）与 PostgreSQL 16 + `asyncpg` 0.32。

`.env` 只放在部署机，权限建议 `chmod 600`，不要提交到 Git。

## GATEWAY_MCP_JOIN_ROUTES

默认保持 `GATEWAY_MCP_JOIN_ENABLED=false` 和 `GATEWAY_MCP_JOIN_ROUTES=[]`。下面的隔离测试示例对应[失败订单关联会员](mcp-tools.zh-CN.md#join_query)，只允许从订单源向会员源传递用户 ID。路由只决定键能否跨源发送，不能替代任一侧的读取授权。

**查找绑定值。** 完成[管理库升级](deployment.zh-CN.md#join_query)后，由管理员在管理库执行以下只读查询。将 `42` 和数据源名称换成实际值，核对 Token 属主及有效期。使用短凭证时绑定签发它的父 Token。不要将管理库开放给 Agent。

```sql
SELECT id, user_name, token_kind, route_subject_id, expires_at
FROM api_token WHERE id = 42 AND enabled = 1;

SELECT id, name, host, port
FROM datasource WHERE name IN ('orders-ro', 'members-ro') AND enabled = 1;
```

**配置示例。** 用查得的值替换示例中的 ID、`route_subject_id` 和地址。在 `.env` 里将 JSON 写在一行。直接设置进程环境变量时，变量值应以 `[` 开头，以 `]` 结尾。

```dotenv
GATEWAY_MCP_JOIN_ENABLED=true
GATEWAY_MCP_JOIN_ROUTES='[{"token_bindings":[{"token_id":42,"route_subject_id":"rs_example_only"}],"left":{"datasource_id":11,"database":"trade","table":"orders","key":"user_id","host":"orders.internal","port":3306},"right":{"datasource_id":23,"database":"crm","table":"members","key":"id","host":"members.internal","port":3306}}]'
```

- 每条路由的 `token_bindings` 至少包含一对 `token_id` 和 `route_subject_id`。删除后重建的 Token 必须重新绑定。只填旧版 `token_ids` 或提供格式错误的 JSON 会导致启动失败，即使开关已关也应清除无效配置。
- 两侧必须使用不同的数据源 ID。库名、表名和主机按配置精确匹配，列名匹配忽略大小写。右侧 `host` 和 `port` 必填，左侧建议同时填写这两项，也可同时省略。省略时，若有人修改左侧地址但保留原数据源 ID、库、表和键，新地址仍可能沿用原路由向右库发送键值。禁止通配符，反向数据流须单独批准。
- 启用时预算和并发上限必须为正数，超时必须有限。批大小不能超过配置的左侧行数上限。左侧行数、结果字节和超时分别取专用值与非零的 `GATEWAY_MCP_RESULT_MAX_ROWS`、`GATEWAY_MCP_RESULT_MAX_BYTES`、`GATEWAY_MCP_QUERY_TIMEOUT_SECONDS` 中的较小值。普通上限为 `0` 时仍执行专用限制。
