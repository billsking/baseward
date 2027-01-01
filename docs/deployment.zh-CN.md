# 部署与安全

[English](deployment.md) | [简体中文](deployment.zh-CN.md)

- **业务库账号最小权限**：只读数据源使用只有 `SELECT/SHOW` 的账号；可写源也只授予必要表的 DML。策略引擎不是数据库权限的替代品。
- **生产必须上 HTTPS**：网关自身只监听 HTTP，前面用内网反向代理终止 TLS，并设置 `GATEWAY_COOKIE_SECURE=true`。Token 与 SQL 会经过网络，明文 HTTP 只允许在隔离的内网调试环境。
- **时钟同步**：Token 和导出凭证的有效期按应用节点的 UTC 时间判断。多实例部署时，请让各节点和数据库主机使用可靠的时间同步服务（如 NTP），并监控时钟偏差，避免同一凭证在不同节点提前或延迟过期。
- **主密钥备份**：`GATEWAY_MASTER_KEY` 丢失后已保存的数据源密码不可恢复；不要与数据库备份放在同一位置。
- **审计含完整 SQL 字面量**：审计库属于敏感数据，需限制数据库访问、加密备份。审计保留期默认 180 天，每日 03:00（Asia/Shanghai）自动清理，也可在管理端手动清理。
- **日志**：应用日志不记录 Authorization、Token 明文、密码、解密后的数据源密码与查询结果值；数据库原始错误只写入仅管理员可见的审计详情。
- **单进程**：MCP 与管理端共享一个 uvicorn 进程；连接池按数据源隔离。池大小、溢出与回收时间默认分别为 5、5、3600 秒，可通过 `GATEWAY_DATASOURCE_POOL_SIZE`、`GATEWAY_DATASOURCE_POOL_MAX_OVERFLOW`、`GATEWAY_DATASOURCE_POOL_RECYCLE_SECONDS` 调整。
- **容器最小权限**：compose 以非 root 用户运行，根文件系统只读（仅 `/data` 卷与 `/tmp` 可写），启用 `no-new-privileges` 并丢弃全部 Linux capabilities。
- **来源白名单的强度不一样**：导出通道取 TCP 对端地址，不可伪造；MCP 入口取 `X-Forwarded-For` 首个地址，网关直接对外时该头由调用方自己写、可伪造，只有在「客户端只能经反代访问」时才成立。两端白名单都可在设置页维护（[来源 IP 白名单](admin-ui.zh-CN.md#51-来源-ip-白名单)），`/admin` 不受限——所以配错一定能改回来。
- **威胁模型、安全边界与已知限制**：见 [SECURITY.zh-CN.md](../SECURITY.zh-CN.md)。

## 首次部署验收

1. `docker compose up -d --build`，网关容器正常运行（默认使用容器内 SQLite 管理库；生产环境应改用外部 MySQL，见[环境变量](configuration.zh-CN.md)）。
2. `curl http://127.0.0.1:8080/healthz` 返回 `{"status":"ok"}`。
3. 管理端登录成功；错误密码被拒绝且不建立会话。
4. 新建一个测试数据源（连接成功才保存）。
5. 创建 Token，用 MCP 客户端执行 `search_objects` 与 `SELECT 1`。
6. 对只读源执行 `INSERT`，确认被拒绝且审计状态为 `denied`。
7. 对含 `phone` 列的表执行查询，确认结果已脱敏；审计中可查到该请求。

## 自动发布到 Docker Hub

[Docker Hub 工作流](../.github/workflows/dockerhub.yml)构建 Linux amd64 运行镜像，以 UID 10001 启动容器，使用临时存储并隔离外部网络。容器通过 `/healthz` 检查后才登录 Docker Hub。修改工作流、Dockerfile、构建排除规则或运行依赖的 PR 只构建并测试镜像，不登录或推送。

1. 在 Docker Hub 创建目标仓库。进入 GitHub 仓库的 **Settings → Secrets and variables → Actions**，添加仓库密钥 `DOCKERHUB_USERNAME` 和 `DOCKERHUB_TOKEN`，令牌需有读写权限。默认镜像名为 `<用户名>/baseward`。如需指定其他仓库，设置仓库变量 `DOCKERHUB_REPOSITORY`，格式为 `命名空间/仓库名`。
2. 当前 `main` 的推送 CI 通过后更新 `edge` 和 `sha-<完整提交哈希>`。未配置凭据时仍会构建和测试，随后给出警告。发布 GitHub 正式版时，标签必须指向已在 `main` 通过推送 CI 的提交。例如 `v0.3.0` 发布 `v0.3.0` 和 `0.3.0` 两个镜像标签，只有 GitHub 当前最新正式版更新 `latest`。
3. 补发或重试时，在 **Actions → Docker Hub → Run workflow** 选择 `main` 并输入已发布的标签。默认勾选 `dry_run`，只构建和测试。取消勾选后才会推送，此时必须已配置两个密钥。仅推送 Git 标签不会触发正式版镜像发布。

使用 Compose 时，可在 Compose 环境中设置 `APP_IMAGE=docker.io/<命名空间>/baseward` 和 `IMAGE_TAG=0.3.0`，按实际仓库名调整。执行 `docker compose pull` 后运行 `docker compose up -d --no-build` 使用已发布的镜像。

## join_query

**升级。** 默认关闭跨实例关联。请先备份管理库，保留 `GATEWAY_MCP_JOIN_ENABLED=false` 与 `GATEWAY_MCP_JOIN_ROUTES=[]`，再启动新版本。即使工具关闭，MySQL 管理库也会执行迁移 `022–024`，建立 `audit_join_leg`、补齐 `api_token.route_subject_id` 和唯一索引、添加 `attempted_batch_count`。确认管理库账号具有建表、改表、创建索引和更新权限。SQLite 和 PostgreSQL 由 ORM 升级。核对已有 Token 的标识均非空，原五个 MCP 工具可用。

**在隔离环境验收**

1. 准备两个独立的 MySQL 8 实例，用 `SELECT @@server_uuid` 分别核对。两个数据源 ID 只能区分配置，不能证明数据库实例独立。以合成数据、专用只读账号和最小列授权测试。检查左侧键可以传到右库并可能记录在其日志中。
2. 只配置[示例方向与测试 Token](configuration.zh-CN.md#gateway_mcp_join_routes)，在测试环境打开开关，重新加载环境变量并重建网关进程，再让客户端重新连接。确认 `tools/list` 有六项，按[调用示例](mcp-tools.zh-CN.md#join_query)验证右库独有的标记、脱敏、空匹配、写拒绝和未授权字段拒绝。
3. 用 `request_id` 核对审计。预检通过后，网关先写一条 `mcp_tool` 主记录和左右两条明细，再访问上游元数据。按任一源可找到同一主记录。核对各侧状态、行数、已尝试与已完成批次、每批键数和失败阶段。预检拒绝仅尝试写主记录，限流不写审计。
4. 若启用了 `GATEWAY_METRICS_ENABLED`，在受保护的 `/metrics` 查看 `baseward_mcp_join_failures_total` 的阶段和错误码、`baseward_mcp_join_stage_duration_seconds` 的耗时及 `baseward_mcp_tool_calls_total{tool="join_query",outcome="throttled"}` 的限流数。单独测量普通查询基线，再比较四并发关联混跑时的普通查询 P95。原 [Windows 容量测试](perf-report-join.md)的增量超过 100 ms 目标。[双 MySQL 复测](join-query-candidate.zh-CN.md)中四并发最高增量为 97.1 ms，建议从两并发开始验收，目标环境通过前保持关闭。若后续批准试点，建议限定为一个方向、一对表和一个 Token，观察至少 48 小时再决定是否扩量。

**功能回退。** 将开关设回 `false`，路由设为 `[]`，重建所有网关进程并让客户端重新连接。确认工具恢复五项、旧客户端调用失败且没有新增业务读取。保留表、字段和历史审计。直接降级旧程序可能使新建 Token 缺少必填标识。

## 已知限制

- `execute_sql` 受 `GATEWAY_MCP_QUERY_TIMEOUT_SECONDS`（默认 30 秒）限制，UPDATE/DELETE 超过 `GATEWAY_MCP_WRITE_MAX_AFFECTED_ROWS`（默认 1000）会回滚。`execute_sql` 截断超限结果，不注入 `LIMIT`。`join_query` 给左查询添加 `LIMIT L+1` 检测溢出。两者都不能限定上游扫描量，建议配置业务库查询时限并监控 `duration_ms`、`row_count`。
- 脱敏会沿嵌套派生表、CTE、`UNION` 分支、别名以及命名列与 `*` 混合投影追踪列血缘。支持范围之外的表达式仍使用保守规则合并或自动关键词兜底，可能过度脱敏。
- 不解析存储过程/函数内部逻辑；数据库账号权限仍是最后一道边界。
- 每个用户同时只能有一个未过期的启用 Token。创建时可设置可选过期时间；过期 Token 及其派生凭证都会被拒绝。停用立即生效，管理端列表展示过期时间与最近使用时间。不支持自动轮换或同一用户并行使用多个有效 Token。
- Token 授权是数据源/库/表/列白名单，不做行级权限；字段受限时无法解析归属的 SQL 会被拒绝（宁可拒绝，不放宽）。
- 一个数据源对应一台主机和一套连接账号。跨实例请按实例拆分数据源，按需授权 `join_query`。网关不支持任意跨源 SQL。
- 授权选择器的表清单上限 2000、字段清单上限 5000；超出时只展示前 N 项（接口返回 `truncated=true`），可直接在编辑页保留原本已选对象。
- 管理端会话空闲 30 分钟自动失效（`GATEWAY_ADMIN_SESSION_IDLE_MINUTES` 可调），绝对有效期 8 小时；改密、改角色、重置密码或停用账号都会立即使旧会话失效。
- 多管理员 RBAC：`super_admin` 才能管理管理员账号、修改全局设置、手动清理审计、授予或签发明文导出；`operator` 负责日常数据源/Token/凭证管理；`auditor` 只读。停用替代删除以保留登录事件记录。默认 MFA 模式下未绑定 TOTP 的账号仍可仅凭密码登录，生产建议绑定并设 `GATEWAY_ADMIN_MFA_MODE=always`。
- 网关到业务库默认仍为明文（`tls_mode=disable`）：跨网段或不完全可信链路请在数据源编辑页开启 `require` / `verify_ca` / `verify_identity`。网关入站与 `:3307` 导出通道本身仍不提供 TLS。
- 主密钥一期不支持轮换。
- 默认 SQLite 管理库只适合单实例、低并发：写入串行化，多副本会各自持有一份数据；生产环境请切换到外部 MySQL 或 PostgreSQL。非 MySQL 管理库由 ORM 元数据建表并在升级时补缺失列与命名唯一约束（PostgreSQL 同时把 `VARCHAR` 列宽向模型值扩宽，SQLite 本身不限制 VARCHAR 长度），不重放 MySQL SQL 迁移。
