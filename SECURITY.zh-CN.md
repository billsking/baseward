# 安全策略

[English](SECURITY.md) | [简体中文](SECURITY.zh-CN.md)

本文档说明 BaseWard（库卫）的安全模型、当前已实现的控制、**已知限制**，以及漏洞报告方式。

如果你准备把网关接上真实数据，请先读完第 4 节「已知限制」和第 5 节「安全部署基线」。其中若干限制是设计取舍，不是待修复的缺陷；把它们当成默认安全来用会出问题。

## 1. 支持版本

| 版本 | 安全更新 |
| --- | --- |
| [最新已发布的小版本](https://github.com/billsking/baseward/releases/latest)及其补丁版本 | 支持 |
| 更早的小版本 | 不单独回补，请升级以获取安全修复 |

项目在 `1.0.0` 之前处于公开早期阶段（`0.x`），小版本升级可能包含配置变量更名等破坏性变更；升级前请阅读 `CHANGELOG.md` 对应版本的 Upgrade notes。

网关是有状态服务（管理库 + 主密钥），升级前请阅读 README 的升级与迁移说明并备份管理库。

## 2. 报告漏洞

- 请通过仓库 **Security → Advisories → Report a vulnerability** 私密提交；不要开公开 Issue、不要在 Discussion 里贴利用细节。
- 若无法使用 GitHub 私密报告，可发送邮件至 **billsking@qq.com**，主题加前缀 `[BaseWard security]`；同样不要开公开 Issue、不要在 Discussion 里贴利用细节。
- 报告请包含：受影响版本、复现步骤、影响面（能否跨数据源/跨 Token 读写、能否绕过脱敏或审计）、以及你验证时使用的部署形态。
- 维护者目标：5 个工作日内确认收到，30 天内给出修复或缓解方案。修复发布后会在 Advisory 中致谢（除非你要求匿名）。

## 3. 威胁模型

### 3.1 受保护资产

- 业务库数据源密码（静态加密存储）
- MCP Token 与其四级授权范围
- 导出凭证（短时 MySQL 账号）
- 审计日志（含完整 SQL 字面量与请求来源）
- 管理员会话

### 3.2 信任边界

| 边界 | 说明 |
| --- | --- |
| AI 客户端 → `POST /mcp` | Bearer Token 认证；请求方被视为「可能被诱导、可能被攻陷」 |
| 网关 → 业务库 | 使用数据源自身账号；网关不是数据库权限的替代品 |
| 网关 → 管理库 | 存放加密后的凭证、Token 哈希、审计 |
| 浏览器 → `/admin` | 管理员会话 + CSRF |
| 导出客户端 → `:3307` | MySQL 协议 + 短时凭证；来源 IP 白名单 |

### 3.3 假定攻击者

- 持有合法但受限 Token 的客户端，试图越权读未授权库/表/列；
- 被提示注入或恶意插件控制的 AI 客户端，试图执行写操作、DDL 或批量导出；
- 能访问网关端口但没有 Token 的同网段主机；
- 拿到导出凭证、试图扩大可用库或延长有效期的客户端。

### 3.4 明确不在防护范围

- 业务库、管理库、宿主机或主密钥本身已被攻陷；
- 拥有数据库超级权限的 DBA 绕过网关直接取数；
- 管理员主动导出/泄露数据（审计只留痕，不阻止）；
- 业务库账号本身权限过大导致网关策略被绕过；
- 侧信道、供应链投毒、物理访问。

## 4. 已知限制（自证）

下表逐条列出**当前版本确实没有**的能力、代码证据与可行的缓解方式。判断依据是代码本身，不是文档承诺。

### L1. 网关入站监听自身不提供 TLS

- **现状**：MCP 与 HTTP 管理端由 uvicorn 以明文 HTTP 监听；仓库没有证书与入站 TLS 监听配置。导出通道 `:3307` 同样不提供 TLS，客户端连接示例使用 `useSSL=false` / `ssl_disabled=True`。**上游方向（网关 → 业务库）自 0.1.0 起支持按数据源配置 TLS**：`tls_mode` 为 `disable`（默认）/ `preferred` / `require` / `verify_ca` / `verify_identity`，可配置自定义 PEM `tls_ca`（`app/datasources/tls.py`）。严格模式会校验会话确实完成 TLS 握手，不会静默退回明文。
- **影响**：入站侧 Token、SQL、查询结果、管理员会话 Cookie 若在不可信链路上传输仍是明文；上游方向若保持默认 `disable`，跨网段连接业务库同样为明文。
- **缓解**：在网关前用反向代理终止 HTTPS 并设置 `GATEWAY_COOKIE_SECURE=true`；导出端口只绑定私有网卡并限制来源；跨网段或不完全可信链路上的业务库在数据源编辑页开启 `require` / `verify_ca` / `verify_identity`。
- **不在当前计划**：网关进程内置 HTTPS 终止与 `:3307` 服务端 TLS（入站交由反向代理，大结果跨网段分发也可由业务库侧最小权限配合私网控制）。

### L2. 主密钥不支持轮换

- **现状**：`GATEWAY_MASTER_KEY` 用于 AES-256-GCM 加密数据源密码，并通过 HKDF-SHA256 派生脱敏与会话子密钥（`app/security/crypto.py`、`app/services.py:53`）。代码中没有重新加密/切换主密钥的路径；README「已知限制」也写明一期不支持轮换。
- **影响**：主密钥一旦泄露，所有已存数据源密码都应视为已泄露；恢复只能重置主密钥并重新录入所有数据源，同时所有会话与导出凭证失效。主密钥丢失则已存密码不可恢复。
- **缓解**：离线保管、与数据库备份分离、按最小人数分发；定期验证备份可恢复。
- **修复方向**：引入密钥版本号与惰性重加密（尚未实现）。

### L3. 应用层策略不能替代数据库最小权限

- **现状**：SQL 策略引擎基于 AST 默认拒绝（`app/policy/engine.py`），但业务库仍使用数据源自己的账号。
- **影响**：如果数据源账号有 `DROP`/`GRANT`/跨库权限，任何策略绕过（解析器缺陷、未覆盖语法）都会直接落到真实权限上。
- **缓解**：只读源使用仅 `SELECT/SHOW` 的账号；可写源只授予必要表的 DML；不要用高权限账号接入。

### L4. 脱敏血缘仅限已解析的查询结构

- **现状**：脱敏会沿嵌套派生表、CTE、`UNION` 分支、别名以及命名列与 `*` 混合投影追踪列血缘（`app/masking/engine.py`）。它不解析存储过程或函数的内部逻辑；支持范围之外的表达式仍依赖保守规则合并或自动关键词。 UNION 按输出列位置合并血缘；无法确定通配符列位置时拒绝查询，须改用显式投影列。
- **影响**：复杂表达式语义可能导致规则选择不符合预期，保守兜底也可能过度脱敏；网关不能替代数据库例程内部的控制。
- **缓解**：对敏感表优先使用「自动关键词 + 手动规则」双保险；上线前用真实 SQL 回归验证，并保持数据库账号最小权限。

### L5. 无行级权限

- **现状**：Token 授权是数据源/库/表/列四级白名单（`app/tokens/`、`app/policy/scope.py`），没有行级过滤。
- **影响**：有表权限即可读取该表全部行；需要按租户/区域隔离时，网关层面无法表达。
- **缓解**：为不同人群建视图或独立数据源账号；必要时在业务库侧做行级安全。

### L6. 每个用户仅一个未过期的启用 Token，且不支持自动轮换

- **现状**：Token 以 SHA-256 存储，停用立即生效。创建时可设置可选的 `expires_at`；过期 Token 会被拒绝，其短期凭证与导出凭证也会被拒绝。管理端列表展示过期时间与 `last_used_at`（写入按 60 秒合并）。未设置过期时间的 Token 会长期有效，且不支持自动轮换或同一用户并行使用多个有效 Token。
- **影响**：未设置过期时间的 Token 泄露后，在停用或删除前一直有效；无法为同一用户并行签发多个用途的 Token。
- **缓解**：按用途设置合理的过期时间，把 Token 当作密码管理；怀疑泄露立即停用并重建；不要写进代码仓库或日志。

### L7. 限流未覆盖所有认证路径

- **现状**：管理端登录按用户名 + 客户端 IP 统计连续失败并临时锁定。MCP 有全局/单 Token 并发上限和单 Token 固定窗口限流；导出通道有连接、查询与并发配额。MCP Bearer 认证与导出 MySQL 认证没有独立的失败登录锁定。
- **影响**：这些认证路径仍可能遭到在线猜测；MCP 固定窗口限流也不是跨多进程的分布式限流器。
- **缓解**：保持来源 IP 白名单启用，面向公网的相邻链路在反向代理/网络层增加 IP 限流，并用审计的 `duration_ms`、`row_count` 做异常告警。

### L8. HSTS 取决于部署配置

- **现状**：响应已包含带每请求 nonce 的 `Content-Security-Policy`、`X-Frame-Options`、`X-Content-Type-Options`、`Referrer-Policy` 与 `Permissions-Policy`；管理端 HTML 也禁用缓存。只有 `GATEWAY_COOKIE_SECURE=true` 时才发送 `Strict-Transport-Security`，且网关自身仍不提供 TLS 监听。
- **影响**：已经终止 HTTPS 但仍设置 `GATEWAY_COOKIE_SECURE=false` 的部署不会从网关获得 HSTS，也无法安全使用 Secure 管理端 Cookie。
- **缓解**：在可信反向代理终止 TLS 并设置 `GATEWAY_COOKIE_SECURE=true`；管理端只对可信网络开放。

### L9. 导出密码只显示一次

- **现状**：导出凭证密码 192 位随机，只在签发响应中出现一次；服务端仅保存 `mysql_native_password` 的 `SHA1(SHA1(password))` 十六进制（`app/security/crypto.py:101`、`app/credentials/service.py:400`）。
- **影响**：密码丢失后无法找回，只能吊销并重新签发；已连接的会话在凭证过期/吊销前仍可继续。
- **缓解**：签发后立即写入调用方的密钥管理；不要把连接串落到日志或工单。

### L10. 导出凭证绑定精确来源 IP

- **现状**：凭证可绑定来源 IP，比对为精确匹配（`app/credentials/`）。
- **影响**：客户端经 NAT 或出口 IP 变化时会认证失败。
- **缓解**：绑定客户端固定出口 IP，或留空绑定并依赖网络层白名单。

### L11. 每个数据源仅对应一台实例

- **现状**：一个数据源对应一台主机 + 一套账号，多库靠可访问库清单表达（`app/datasources/databases.py`）。
- **影响**：`execute_sql` 的跨库查询限于一个数据源。不同实例需要分别配置数据源。
- **缓解**：仅在批准键值流向后，才为需要的 Token 配置 `join_query` 路由，见第 5.1 节。

### L12. MCP 不能限定上游扫描行数

- **现状**：MCP 语句有墙钟超时（`GATEWAY_MCP_QUERY_TIMEOUT_SECONDS`，默认 30 秒），超限的 UPDATE/DELETE 会回滚（`GATEWAY_MCP_WRITE_MAX_AFFECTED_ROWS`，默认 1000）。`execute_sql` 结果按行数/字节上限截断并可转导出凭证（`GATEWAY_MCP_RESULT_MAX_ROWS`、`GATEWAY_MCP_RESULT_MAX_BYTES`）；导出通道有行数、时长与并发配额。`execute_sql` 不注入 `LIMIT`。`join_query` 对左侧使用 `LIMIT L+1` 检查溢出，但仍可能扫描更多行。
- **影响**：大 SELECT 仍可能让业务库在返回首批行前完成大量工作；写行数上限也只能在语句返回受影响行数后判定。任一 MCP 上限设为 `0` 都会关闭对应保护。
- **缓解**：保持 MCP 超时与写行数上限启用，在支持的引擎上设置 `max_execution_time`/`max_statement_time`，监控审计字段，并保留独立的导出配额。

### L13. 审计可被超级管理员清理

- **现状**：审计默认保留 180 天，每日自动清理。自 0.1.0 起，管理端「立即清理」与保留期设置仅 `super_admin` 角色可用（`operator` / `auditor` 调用会被 RBAC 拒绝并写 `admin_account` 审计）。管理端不提供删除管理员账号功能（停用代替删除），避免级联删除 `admin_login_event` 登录历史；但拥有超级管理员权限的人仍可在后台清理审计，或绕过网关直接修改管理库。
- **影响**：超级管理员仍可删除痕迹（包括自己的操作记录）；管理端审计记录本身保存在业务方管理库中，不是 WORM。
- **缓解**：只给极少数人授予 `super_admin`（日常操作使用 `operator`、只读审计使用 `auditor`）；把审计库日志同步到独立的只追加存储，并限制管理库直连权限。

### L14. MFA 可选绑定，默认模式下未绑定账号仍可仅凭密码登录

- **现状**：管理员可在设置页绑定 TOTP 认证器（二维码或手动密钥）并获得 8 个一次性恢复码。每次登录记录浏览器指纹与 IP，判断是否已知设备；`GATEWAY_ADMIN_MFA_MODE`（`off` / `change` / `always`，默认 `change`）决定强制策略：默认 `change` 模式下，已绑定账号在陌生设备/IP 登录需二次验证，但**未绑定认证器的账号仍可仅凭密码登录**（仅在审计中记风险备注）；`always` 也只对已绑定认证器的账号触发挑战。管理端支持多管理员与三种 RBAC 角色，会话绝对有效期 8 小时、默认空闲 30 分钟失效，改密、改角色、停用或重置密码会递增 `session_version` 立即使旧会话失效。
- **影响**：若未开启 `always` 且管理员未绑定 TOTP，泄露的管理员密码仍可登录；RBAC 不能防止 `super_admin` 账号本身被凭据泄露攻破。
- **缓解**：生产环境为所有管理员绑定 TOTP，并将 `GATEWAY_ADMIN_MFA_MODE=always` 纳入上线验收（或在外层用 SSO 反代强制二次认证）；团队成员使用各自的 `operator` / `auditor` 账号，不共用 `super_admin`。

### L15. 单进程、无内置高可用

- **现状**：MCP、管理端、导出通道共享一个 uvicorn 进程；连接池按数据源隔离。
- **影响**：进程崩溃或主密钥配置错误会同时影响所有通道；多副本部署需要额外考虑导出端口与审计写入。
- **缓解**：由编排系统负责重启与健康检查；升级前做管理库备份。

### L16. MySQL 协议族的策略行为只在部分引擎上实测过

- **现状**：SQL 解析固定为 MySQL 方言（`app/policy/engine.py`），系统库排除清单是单一小写集合 `mysql` / `information_schema` / `performance_schema` / `sys` / `metrics_schema` / `oceanbase`（`app/datasources/databases.py`），所有 information_schema 读取都经 `exclude_system_schemas()` 做大小写不敏感比较，元数据查询依赖 `information_schema` 与 `table_comment` / `column_comment`。默认拒绝是 **fail-closed 的**：无法解析与退化成原始命令（`exp.Command`）的语句一律拒绝。在 0.1.0 当前代码上，完整集成套件已于 2026-12-28 在 MySQL 8.0.46、MySQL 8.4.13、MariaDB 11.8.10、TiDB v8.5.0、OceanBase CE 4.4.2.1 上分别全量通过（各 288/288，逐条环境与命令见 [docs/compatibility.zh-CN.md](docs/compatibility.zh-CN.md) 的实测记录）。OceanBase 的两项部署前提见下面 L17；MySQL 5.7、Percona、Aurora·RDS、PolarDB、TDSQL、GoldenDB、GaussDB(for MySQL) 仍未实测。
- **影响**：已实测引擎上的风险方向是**功能收窄**（厂商专有语句被拒）与**元数据噪音**，不是策略绕过。TiDB 大写系统库（`INFORMATION_SCHEMA` 等）与 OceanBase 自有库（`oceanbase` 等）曾被列进对象搜索属于元数据暴露噪音而非越权（Token 作用域仍生效）；清单已纳入这两个引擎自有系统库并改为大小写不敏感，直接针对该清单与谓词的回归断言在 `tests/unit/test_system_schemas.py`，2026-12-28 起包含该修复的 288 条集成套件也已在这五个引擎上全量重跑通过（针对 `metrics_schema`/`oceanbase` 名称本身不再出现的断言仍在单测层）。清单之外的引擎内部库（如 `__recycle_bin__`）仍不排除。未实测引擎的逐条差异要按 compatibility 文档自证，未验证不等于已验证。
- **缓解**：接入非主参考引擎前，先把集成套件指向目标引擎跑一遍（需 `CREATE/DROP DATABASE` 权限，CI 可用 `.github/workflows/compat.yml` 定时/手动矩阵跑 MariaDB、MySQL 8.4、TiDB、OceanBase），并按 [docs/compatibility.zh-CN.md](docs/compatibility.zh-CN.md) 的检查清单逐条核对，通过后写进该文档的状态表。业务库账号仍按最小权限授予。

### L17. OceanBase 忽略握手里的 autocommit 关闭标志（已由连接池修复）

- **现状**：写入走 `async with engine.begin()`（`app/mcp/pipeline.py:258-263`），审计落库失败时靠这个块抛异常回滚上游写入。MySQL 8.0.46、MariaDB 11.8.9、TiDB v8.5.0 的连接会话 `@@autocommit = 0`（客户端在握手阶段请求关闭自动提交），回滚有效；OceanBase CE 4.4.2.1 实测 `@@autocommit = 1`——它不接受握手里的该标志，语句执行完即提交，`ROLLBACK` 成为空操作。修复前同一条 `UPDATE` + 强制回滚的对照实验里，MySQL 与 TiDB 结果仍是原值，OceanBase 已是新值。
- **影响**：修复前，在 OceanBase 上若审计结果更新失败，调用方会拿到 `AUDIT_UNAVAILABLE`、审计行状态为 `error`，**但写入已经落到业务库**。策略判定本身没有被绕过（语句仍经过解析、作用域与脱敏），失效的是「审计不可用则写入不生效」这条承诺。修复后该承诺在 OceanBase 上恢复。
- **缓解**：连接池在建连时执行 `SET autocommit=0`（`app/datasources/pool.py` 的 `init_command`），对其余三个引擎是无操作。回归覆盖是 `tests/integration/test_pipeline_failclosed.py::test_pool_session_has_autocommit_off` 与 `tests/unit/test_datasource_pool.py`；修复后 OceanBase 重跑完整集成套件 243 passed。第二项前提是 OceanBase 默认 10s 的 `ob_query_timeout`：大结果集读取会被它掐断，接入时需按数据源调高（实测时为 600s，见 [docs/compatibility.zh-CN.md](docs/compatibility.zh-CN.md)）。

### L18. 终端用户（行为人）身份为自报，未经核验

- **现状**：P1 的行为人身份来自 MCP 入口解析的 `X-BaseWard-Actor-*` 请求头（`app/security/mcp_auth.py`），信任级别固定为 `asserted`（`app/security/actor.py:23,31`）。没有签名，也没有钉钉回调验签。短期凭证换发（`app/exchange/`）会把自报的行为人绑定到凭证上，但绑定不等于核验。
- **影响**：凭证持有者（如机器人运营者）可以声称任意终端用户身份（包括他人）；审计记录的是平台*声称*的人，而非密码学核验的行为人。`require` 型凭证只保证行为人*存在*，不保证*真实*。个人（`ignore`）型凭证被贴进机器人平台且不做对接时，与属主本人使用无法区分。
- **缓解**：只向可信中间平台签发 `require` 型凭证；把 `asserted` 审计行视为"可追溯到平台"而非"不可抵赖"。机器人平台优先用 `exchange` 型令牌，使主机不长期持有可查库凭证（见 L20）。可核验身份（注册代理 HMAC、钉钉回调验签）规划在 P2/P3，本期未实现。见 [docs/actor-identity.zh-CN.md](docs/actor-identity.zh-CN.md) 与 [docs/exchange-credential.zh-CN.md](docs/exchange-credential.zh-CN.md)。

### L19. 行为人身份仅用于审计；授权仍按凭证属主的授权范围

- **现状**：所有策略判定都评估 `principal.scope`（`app/mcp/pipeline.py:117`）；行为人只写入审计、不参与授权，`Principal` 不携带任何按行为人的权限（`app/security/principal.py`）。
- **影响**：机器人背后的终端用户实际行使的是凭证属主的数据权限。审计能回答"谁查的"，但无法阻止"李四查了张三能查、但李四不该查的数据"。
- **缓解**：把凭证属主的 Token 授权范围收敛到机器人应对所有用户暴露的最小数据集。按行为人授权（行为人→用户映射 + 授权交集）是 P3 事项，本期未实现。短期凭证继承换发令牌的 scope 快照，只收敛有效期与暴露面，不按行为人差异化授权。

### L20. 换发令牌可为任意行为人铸造凭证

- **现状**：`POST /api/exchange` 接受换发令牌持有者提交的任意合法行为人断言，并铸造绑定该行为人的短期凭证（`app/exchange/routes.py`、`app/exchange/service.py`）。换发令牌本身在 MCP 入口被拒（`403 exchange_only`），也不能签发导出凭证。
- **影响**：持有换发令牌者可以在审计里冒充任意终端用户，并取得该用户的短期凭证。可达数据仍被换发令牌的 scope 封顶，因此这是审计完整性与凭证扩散风险，而非超出该 scope 的提权。
- **缓解**：每个短期凭证绑定换发来源 IP 与单一行为人、继承 scope 快照、到期失效（默认 15 分钟、上限 60 分钟），同一行为人再次换发时旧凭证立即被取代；过期行每日清理。换发令牌只放在可信代理主机上，启用 MCP 来源 IP 白名单，并在管理端审计里监控 `exchange_issue` 频率。停用、删除或过期换发令牌会立即使其在途短期凭证失效（`PARENT_TOKEN_DISABLED`）。

## 5. 安全部署基线

最低要求：

1. **网络**：网关、管理库、业务库位于受控私有网络；管理端不对公网开放；导出端口只绑定私有网卡（`GATEWAY_EXPORT_BIND`），不要发布为 `0.0.0.0:3307`。
2. **TLS**：网关前必须有 TLS 终止（反向代理），并设置 `GATEWAY_COOKIE_SECURE=true`。
3. **凭据**：`GATEWAY_MASTER_KEY` 与 `GATEWAY_ADMIN_PASSWORD` 通过密钥管理注入，不使用默认值、不写进镜像与仓库；主密钥离线备份。
4. **数据库账号**：业务库账号按最小权限授予；管理库账号只授权 `db_gateway` 库。
5. **来源限制**：配置 MCP 与导出的来源 IP 白名单；网关直接对外时不要依赖 `X-Forwarded-For`，除非确认只有受控反代能写该头。
6. **审计**：审计库视为敏感数据，限制访问并加密备份；保留期按合规要求设置。
7. **升级**：升级前备份管理库；升级后核对迁移版本与 `healthz`。

## 5.1 跨实例关联查询（可选，默认关闭）

- **授权与流向。** 默认关闭，只有[显式路由](docs/configuration.zh-CN.md#gateway_mcp_join_routes)允许向指定右库发送键。绑定 Token ID 与不可复用的 `route_subject_id`、两侧数据源 ID、库、表、键和右侧地址。建议同时固定左侧主机与端口，避免更换源后沿用原方向。主机名不能证明实例身份。更换端点、DNS 解析或上游账号前应撤下路由并重新审核，跨网传输使用 `verify_identity`。
- **数据暴露。** 即使关联键不在输出中，右库仍能看到去重后的非空键，其日志也可能保留这些值。网关通过驱动绑定参数，右侧审计记录 SQL 模板和每批键数，不记录绑定值和结果行。左侧审计保留原始 SQL 及字面量。限制两端数据库日志、管理库、审计详情与备份的访问。
- **最小权限。** 路由不会授予读取权限，也无法阻止已获独立查询权限的客户端自行搬运数据。为两侧上游账号和 Token 限定库、表与必需列，包括隐藏键和筛选排序列。禁止脱敏列参与左侧筛选或排序。禁止两侧使用虚拟或存储生成列，避免间接读取未授权字段。自动识别出的敏感键即使配置了 `off` 仍拒绝。列名识别可能漏掉业务敏感标识，请逐条审核键的含义与实际数据。两侧键须为同种、符号属性一致的 `INT` 或 `BIGINT`，右侧关联键需可见的完整单列唯一索引。网关通过 `IS_VISIBLE` 或 `IGNORED` 核对可见性，无法确认时拒绝。
- **撤权。** 取得左侧连接后、每批右侧读取前及取得右侧连接后、返回结果前，网关会复核凭证、路由、数据源配置、可访问库、授权与脱敏规则。普通 Token 复核当前授权，短凭证沿用签发时的授权快照。要终止现有短凭证，请撤销该凭证或停用父 Token。复核失败返回 `JOIN_ACCESS_CHANGED`。复核与发送之间仍可能发生并发变更，已经发送的键无法撤回。
- **失败处理。** 从准入到成功审计共用总时限，另有限时清理和失败审计。超时或取消时停止后续批次，尝试中止正在执行的业务查询。工作字节预算无法严格限制进程 RSS。审计意图落库失败时不读取上游，成功审计未确认时不返回数据。失败不返回部分结果或导出凭证。

## 6. 安全不变量

以下行为如果被破坏，按安全漏洞处理：

- 未授权库/表/列的数据不得出现在 MCP 响应或导出结果中；
- `SELECT *` 必须被改写为 Token 允许的列集合；
- 无法解析或无法确定归属的 SQL 必须拒绝，而不是放行；
- 审计写入失败时查询必须被阻断（`AUDIT_UNAVAILABLE`），不得「先执行后补审计」；
- Token、数据源密码、导出密码明文不得出现在应用日志中；
- 导出凭证过期或吊销后，新连接必须立即被拒绝。
- 换发型令牌不得到达任何数据源查询或导出签发；
- 短期凭证过期、吊销、来源 IP 变化或所属换发令牌失效后，请求必须立即被拒绝。

## 7. 测试与扫描现状

- 测试分为五部分：`tests/unit`（不依赖外部数据库，含策略、四级授权、脱敏血缘、RBAC、迁移同步与 TLS 参数）、`tests/integration`（需测试 MySQL 协议族实例，含 MySQL 管理库迁移与 ORM 列一致性校验）、`tests/browser`（真实 Chromium 下的管理端表单序列化与脚本行为）、`tests/management`（`TEST_PG_URL` 指向临时 PostgreSQL 时的管理库升级与权限测试），以及 OpenClaw 桥插件的 TypeScript 类型检查与 `vitest`。
- PR/push CI 覆盖 Ruff、`pip-audit --strict` 与生成文件漂移校验、Python 3.12/3.13 单测（覆盖率门槛 75%）、Chromium 浏览器测试、OpenClaw 类型检查与测试、PostgreSQL 16 管理库测试和 MySQL 8.0 集成测试。`.github/workflows/compat.yml`（nightly 定时与手动触发）额外在 MariaDB 11.8、MySQL 8.4、TiDB v8.5.0 与 OceanBase CE 4.4.2.1 上跑同一套集成测试。
- 当前仍**没有**配置 SAST、模糊测试或独立渗透测试报告；测试与依赖扫描不代表完成安全审计。
- 导出通道依赖 `mysql-mimic==3.0.5` 并带有两处协议层补丁，相关行为有专项测试（见 `tests/integration/test_export_*.py`）。

## 8. 披露政策

- 采用协调披露：修复版本发布后公开细节；默认给报告者 90 天，双方可协商延长。
- 若漏洞已被在野利用，或影响面覆盖所有部署（例如认证绕过），维护者会尽快发布缓解措施并提前公告。
- 请勿在修复发布前公开 PoC、扫描结果或受影响的客户信息。
