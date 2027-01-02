# BaseWard（库卫）

**AI 与数据之间的守门人。**

[English](README.md) | [简体中文](README.zh-CN.md)

![License](https://img.shields.io/badge/license-Apache%202.0-blue)
![Python](https://img.shields.io/badge/python-3.12%2B-blue)
![MCP](https://img.shields.io/badge/MCP-streamable%20HTTP-8A2BE2)

BaseWard 是面向 AI 客户端的 MCP 数据库网关。它挡在你的 Agent 和任意 MySQL 协议族数据库之间——MySQL、MariaDB、Percona、Amazon Aurora，以及 TiDB、OceanBase、PolarDB 这些 MySQL 兼容引擎（含国产分布式数据库）——决定 Agent 能看什么、能做什么：按 Token 收敛到列级的授权、基于 SQL AST 的默认拒绝策略、列级脱敏、审计不可用即拒绝，以及给大结果集准备的短期 MySQL 凭证。

面向聊天机器人还能再细一层：配套的 OpenClaw 桥插件给**每个钉钉用户单独发一张短期凭证**，一个机器人就能服务整个组织，而审计里留下的是真正提问的那个人。

- MCP 端点：`POST /mcp`（Streamable HTTP，无状态）
- 管理端：`/admin`
- 健康检查：`/healthz`；就绪检查：`/readyz`；Prometheus 指标：`/metrics`（需显式开启）
- 每个 HTTP 响应都带 `X-Request-ID`，同一个 id 会出现在审计记录和日志行里
- 运行时：Python 3.12+ / Docker

## 为什么需要

把数据库连接串直接交给 Agent，等于让它能读全部表、绕过你的脱敏规定，而且除了数据库自己的日志什么都不留。共享一个只读账号安全一些，但它全有或全无，所有人共用同一把钥匙。

BaseWard 把连接串留在服务端，只给每个 Agent 发一个可随时吊销的 Token。

| 风险 | 直连数据库 | 共享只读账号 | BaseWard |
|---|---|---|---|
| 凭证范围 | 整个实例 | 整个实例 | 数据源 → 库 → 表 → 字段 |
| 可执行语句 | 账号能跑的全部 | 全部只读语句 | AST 默认拒绝；只有显式可写的库才能写 |
| 敏感数据 | 无 | 无 | 自动 + 手动列级脱敏 |
| 审计 | 最多只有数据库日志 | 最多只有数据库日志 | 每次调用记录意图与结果；审计不可用时拒绝执行 |
| 大结果集 | 堆在 Agent 内存里 | 堆在 Agent 内存里 | 返回截断预览 + 短期流式凭证 |
| 吊销 | 改密码 | 所有人一起换 | 停用单个 Token，立即生效 |

## 工作方式

```mermaid
flowchart LR
    A[AI 客户端<br/>Claude · Cursor · 任意 MCP 客户端] -->|MCP + Bearer Token| B[BaseWard]
    B --> C[SQL AST 策略<br/>默认拒绝]
    C --> D[Token 授权<br/>数据源 · 库 · 表 · 字段]
    D --> E[列级脱敏]
    E --> F[(审计)]
    E --> G[(MySQL 协议族<br/>MySQL · MariaDB · TiDB · OceanBase · PolarDB)]
    A -.->|短期 MySQL 凭证| H[导出代理 :3307]
    H --> G
```

## 支持的数据库

BaseWard 说 MySQL 线路协议与 MySQL SQL 方言，因此覆盖的是整个 MySQL 协议族，而不只是某一个产品：MySQL 8.0 / 5.7 / 8.4、MariaDB、Percona Server、Amazon Aurora MySQL 与 RDS MySQL，以及 MySQL 兼容的分布式引擎——PingCAP TiDB、OceanBase、阿里云 PolarDB、腾讯云 TDSQL、中兴 GoldenDB、华为 GaussDB(for MySQL)。

这里刻意区分两种说法：

- **协议兼容**——BaseWard 能连上、能读元数据、能流式回写结果。
- **策略已验证**——默认拒绝、Token 四级授权、脱敏、审计 fail-closed 已经在该引擎上真实跑过并被断言。

目前「已验证」一栏有 MySQL 8.0、MySQL 8.4、MariaDB 11.8、TiDB v8.5、OceanBase CE 4.4，在 0.1.0 代码上各自通过了同一套 288 条集成测试的完整实测（2026-12-28 留档，详见 [docs/compatibility.zh-CN.md](docs/compatibility.zh-CN.md)）。OceanBase 有两个部署前提：连接池在建连时执行 `SET autocommit=0`（它忽略握手里的该标志，不补这一步审计 fail-closed 不成立）；默认 10s 的 `ob_query_timeout` 会掐断大结果集读取，实测时调到 600s。其余引擎属于「预期可用」，逐个引擎要核对哪些差异、用什么命令核对，见同一份文档。

非 MySQL 方言不作为**业务数据源**支持：PostgreSQL、SQL Server、Oracle、ClickHouse，以及 PG 系或 Oracle 兼容的国产引擎（openGauss/GaussDB、达梦、人大金仓）。PostgreSQL 数据源在路线图上。

管理库（BaseWard 自身的元数据库）默认使用本地 SQLite 文件，也可以改用外部 MySQL 或 PostgreSQL（两者均已实测：MySQL 8.0、PostgreSQL 16），配置见 [docs/configuration.zh-CN.md](docs/configuration.zh-CN.md)。

## 快速开始

前提：Docker 与 Compose v2。不需要任何外部数据库：管理库默认是 `gateway-data` 数据卷里的 SQLite 文件。

1. 配置并启动：

```bash
git clone https://github.com/billsking/baseward.git
cd baseward
cp .env.example .env
python scripts/gen_master_key.py   # 输出填入 GATEWAY_MASTER_KEY
# 编辑 .env：填 GATEWAY_ADMIN_PASSWORD（首次启动创建管理员）
docker compose up -d --build
curl http://127.0.0.1:8080/healthz  # {"status":"ok"}
```

首次启动会自动建表，并在管理库还没有管理员时用 `GATEWAY_ADMIN_USER` / `GATEWAY_ADMIN_PASSWORD` 创建管理员。

2. 打开 `http://<服务器IP>:8080/admin`，新建数据源、创建 Token，然后在 MCP 客户端里指向 `http://<服务器IP>:8080/mcp`：

```json
{
  "mcpServers": {
    "baseward": {
      "type": "streamableHttp",
      "url": "http://<服务器IP>:8080/mcp",
      "headers": {"Authorization": "Bearer gw_xxxxxxxx"}
    }
  }
}
```

### 使用外部数据库作为管理库

SQLite 只适合单实例、低并发；多副本或生产部署请改用 MySQL（或 PostgreSQL）。两种等价写法，任选其一：

- `GATEWAY_DB_URL` —— 完整的 SQLAlchemy 异步 URL，例如
  `mysql+aiomysql://dbgw:<密码>@127.0.0.1:3306/db_gateway?charset=utf8mb4`；PostgreSQL 写
  `postgresql://...`（自动升级到 asyncpg 驱动），并需自行安装 `asyncpg`。
- `GATEWAY_DB_HOST` / `GATEWAY_DB_PORT` / `GATEWAY_DB_USER` / `GATEWAY_DB_PASSWORD` / `GATEWAY_DB_NAME` —— MySQL 专用简写。

MySQL 作为管理库时，先建库建账号：

```sql
CREATE DATABASE db_gateway CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'dbgw'@'%' IDENTIFIED BY '<强密码>';
GRANT CREATE, ALTER, INDEX, REFERENCES, SELECT, INSERT, UPDATE, DELETE ON db_gateway.* TO 'dbgw'@'%';
```

启动时会按文件名顺序重放 `migrations/*.sql`，所以账号需要上述 DDL 权限；非 MySQL 后端由 ORM 元数据建表并在升级时同步缺失列、缺失唯一约束（PostgreSQL 另同步 `VARCHAR` 列宽扩长），不重放 MySQL SQL 迁移。

管理库在容器外时，`GATEWAY_DB_HOST` 填 MySQL 地址。MySQL 装在部署机本机时填 `host.docker.internal`（compose 已配 `extra_hosts`，需 Docker 20.10+）——容器里的 `127.0.0.1` 指向容器自己。

### 一键演示（零配置）

不想先配 `.env` 或本机已有 MySQL 占用 3306 时，用独立的演示编排文件：

```bash
docker compose -f docker-compose.demo.yml up -d --build

# 查看自动生成的管理员密码、主密钥与演示 Token（保存在数据卷，重启不变）
docker compose -f docker-compose.demo.yml exec gateway cat /data/demo-secrets.env

# 或直接查看启动横幅（含访问地址、密码、Token 与示例 SQL）
docker compose -f docker-compose.demo.yml logs gateway | grep -A 9 "BaseWard demo"
```

- 打开 `http://127.0.0.1:8080/admin`（默认只绑定宿主机回环地址），用上面的 `admin` 密码登录；演示数据源 `demo-shop`（`demo_shop.customers` / `demo_shop.orders`）和限定在该库的只读 Token 已自动配好，可直接执行 `SELECT * FROM demo_shop.customers LIMIT 5` 观察手机号、姓名、身份证、邮箱的自动脱敏。
- 内置 MySQL 8.0 容器同时承载演示管理库和业务演示库，**不向宿主机映射 3306 端口**；3307 导出通道映射到 `127.0.0.1:13307` 供体验导出凭证。MySQL 演示账号只存在于内部 compose 网络，**请勿把演示配置用于生产**。
- 停止并清空演示数据：`docker compose -f docker-compose.demo.yml down -v`（只删除 `baseward-demo` 项目的卷，不影响正式部署的 `gateway-data`）。

## 能力

| 能力 | 说明 |
|---|---|
| 五个 MCP 工具（可选第六个） | `list_datasources`、`describe_datasource`、`search_objects`、`execute_sql`、`issue_export_credential`；默认关闭的 `join_query` 开启后支持两个不同数据源间的受限单键关联查询 |
| Token 授权 | 数据源 → 库 → 表 → 字段四级。授权不超出数据源的可访问库。已选数据源可以设为「无表权限」。有字段限制时，`SELECT *` 会自动改写为允许的字段。 |
| [保存前核对权限](docs/admin-ui.zh-CN.md) | 预览具体字段，对比新增和移除的授权项，模拟 MCP 策略判断与脱敏结果。模拟不会执行输入的 SQL。 |
| SQL 策略 | AST 默认拒绝：DDL、`GRANT`、`CALL`、多语句、锁读、`INTO OUTFILE`、可执行注释（`/*! ... */`）、无 `WHERE` 写（含恒真条件）；`UPDATE`/`DELETE` 的 JOIN 子查询也会做授权校验 |
| 多库数据源 | 一个数据源暴露同实例多个库；可用库 = 可访问库 ∩ 已授权库；读写按库独立判定 |
| 数据源健康检查 | 按可配置周期用 `SELECT 1` 探测所有启用的数据源；管理端显示健康 / 异常 / 未检查、检查时间与耗时，探测结果只作展示，不影响查询 |
| 上游引擎 | MySQL 协议族：MySQL、MariaDB、Percona、Aurora/RDS MySQL、TiDB、OceanBase、PolarDB、TDSQL——策略在 MySQL 8.0、MySQL 8.4、MariaDB 11.8、TiDB v8.5、OceanBase CE 4.4 上实测通过（各 288/288），OceanBase 的两个部署前提见 [docs/compatibility.zh-CN.md](docs/compatibility.zh-CN.md) |
| 脱敏 | 按列名自动识别 phone/email/身份证/姓名/地址/密码等；支持手动 `mask/hash/null/off` |
| 审计 | 执行前写意图、结束更新状态；审计库不可用时拒绝执行 |
| AI 审计报告 | 按 cron 定时或手动触发大模型生成报告，重点标记大批量导出、危险语句与敏感表访问；SQL 原文不出网关（[详见](#ai-审计报告)） |
| 导出凭证 | MySQL 协议代理，凭证绑定来源 IP；短期凭证有效期固定，长期凭证支持自定义账号名并按天设置有效期；agent 自助签发的凭证只读，后台手动签发的凭证按库级策略可写；导出的每条语句都受超时限制；MCP 结果超限时自动交接 |
| 按钉钉账号分发凭证 | OpenClaw 桥插件把宿主可信的发送者 ID 换发成短期凭证，绑定该行为人与来源 IP；换发令牌本身查不了数据 |
| 双身份审计 | 机器人/代理平台的调用同时记录令牌属主与真实终端用户（`actor_provider` / `actor_id`），管理端可按行为人筛选 |
| 管理端与权限 | 数据源与健康检查、策略、脱敏、Token 授权、审计检索、AI 报告、设置；中英双语（`?lang=`、Cookie 或 `Accept-Language`）；CSRF 校验与 HttpOnly 会话；TOTP MFA + 设备信任（`GATEWAY_ADMIN_MFA_MODE`） |
| 多管理员 RBAC | 三种角色：`super_admin`（全部权限、管理员账号管理、全局设置、审计清理、明文导出授权）、`operator`（日常数据源/Token/凭证/报告操作，不含全局设置与明文导出）、`auditor`（只读查看 + 自助改密/MFA）；停用替代删除以保留登录历史 |
| 上游数据库 TLS | 按数据源配置 `disable`（默认）/ `preferred` / `require` / `verify_ca` / `verify_identity` 与自定义 PEM `tls_ca`；严格模式拒绝明文回退，连接池、导出池、健康检查、库列表探测统一生效 |

### 用户自主申请权限（MVP）

超级管理员在「用户访问」`/admin/access` 创建普通账号，并发布具名只读选项。用户在 `/portal` 选择业务范围，申请 1–30 天权限。获批后可自行生成和撤销个人 MCP Token。启用前参阅[权限方案、025 迁移及验收命令](docs/user-access-mvp.zh-CN.md)。

## MCP 工具

| 工具 | 用途 |
|---|---|
| `list_datasources` | 列出数据源与该 Token 可用的库 |
| `describe_datasource` | 一次拿到表、字段、注释与主键 |
| `search_objects` | 按关键词搜索表名、字段名与注释 |
| `execute_sql` | 在策略、授权与脱敏约束下执行单条 SQL |
| `issue_export_credential` | 用一条 SELECT 换短期 MySQL 只读凭证 |
| [`join_query`](docs/mcp-tools.zh-CN.md#join_query) | 默认关闭。用一条受限的只读查询从两个数据源各取一张表，按单个整数键关联并返回脱敏小结果。 |

同一数据源内跨库关联用 `execute_sql`。跨实例时先在 `tools/list` 中检查 `join_query`，并确认允许向右库发送关联键。单引擎兼容记录不覆盖跨引擎关联，请另查[实测组合和方向](docs/mixed-join.zh-CN.md)。参见[首次调用示例](docs/mcp-tools.zh-CN.md#join_query)和[管理员路由配置](docs/configuration.zh-CN.md#gateway_mcp_join_routes)。

工具参数、授权口径与错误码见 [docs/mcp-tools.zh-CN.md](docs/mcp-tools.zh-CN.md)；导出协议见 [docs/export-credential.zh-CN.md](docs/export-credential.zh-CN.md)。

## AI 审计报告

审计日志会记录每一次调用，但往往要等出了问题才有人去翻。BaseWard 可以让大模型把审计日志写成风险报告，同时不把数据交给模型。

- **重点标记什么。** 大批量导出（单次 `mysql_export` 完成或中断时达到 10,000 行以上）、危险语句（`DROP` / `TRUNCATE` / `ALTER` / `CREATE` / `RENAME` / `GRANT` / `REVOKE`）、大批量写（`UPDATE` / `DELETE` 影响 1,000 行以上），以及命中脱敏规则的表访问。
- **离开网关的是什么。** 只有聚合数据——状态、工具与事件分布、高频用户和数据源、拒绝原因、非工作时段活动——加上风险事件元数据（账号、时间、数据源/库、语句类型、行数）。语句类型与涉及的表在本地解析，**SQL 原文不会发送给模型**。
- **什么时候跑。** 在设置页填入 OpenAI 兼容端点（base URL、模型、API Key，自动追加 `/chat/completions`）并启用后，可按 5 段 cron 表达式定时生成（Asia/Shanghai），也可在 AI 报告页手动触发：定时任务的回看窗口为 1-720 小时（默认 24），手动任务最多可选择 31 天。
- **安全与可靠性。** API Key 用用途派生的子密钥加密，明文不会出现在日志或审计里；系统提示词可编辑（最多 4,000 字符，留空恢复内置中英文默认值），修改只以长度摘要写入审计；每次生成都会落一条 `event_type=ai_report` 审计；`slot_key` 唯一约束让多副本部署下同一时段只生成一次，卡在生成中超过 30 分钟的任务会被标记失败。
- **怎么看结果。** 报告在管理端列表展示，详情页以清洗后的 Markdown 渲染（原始 HTML 转义），原始 Markdown 始终可下载。

完整字段说明与报告格式见 [docs/admin-ui.zh-CN.md](docs/admin-ui.zh-CN.md)（5.6 节）。

## 一个机器人，每个钉钉用户一张凭证

钉钉机器人是全群共用的，但它背后的查询不是——该出现在审计里的，是真正提问的那个人。仓库自带的 OpenClaw 桥插件（[integrations/openclaw-baseward](integrations/openclaw-baseward/README.zh-CN.md)）把宿主可信的发送者 ID 换成只属于该用户的凭证。

```
钉钉用户 → dingtalk-connector → OpenClaw 运行（SenderId = senderStaffId）
      → POST /api/exchange（Bearer 换发令牌 + 行为人身份头）
      → sc_<短期凭证> → 该请求者 MCP 连接的 Authorization
```

- **两类令牌。** 代理主机长期持有的只是 `exchange` 换发令牌，它查不了数据、也碰不到任何 MCP 工具（`403 exchange_only`），只能铸造凭证。每个终端用户拿到的是 `sc_` 短期凭证，绑定该行为人与调用方来源 IP，默认 15 分钟（上限 60）。
- **模型全程看不到凭证。** resolver 读的是宿主可信的 `requesterSenderId`，不是模型输入，因此提示词注入无法改用别人的身份。
- **失败即关闭。** 没有可信发送者的运行（定时任务、子代理、心跳）或来自其他渠道的运行，根本不会建立 BaseWard 连接；换发失败则该轮省略此服务。
- **双身份审计。** 每次调用同时记录机器人运营方（`user_name`）与真实请求者（`actor_id` = 钉钉 `senderStaffId`），以及所用的 `sc_` 凭证。同一行为人最多一张有效凭证——重新换发即吊销上一张——管理端也可提前吊销。

```bash
openclaw plugins install ./integrations/openclaw-baseward --link
```

部署前先清楚边界：行为人身份仍是**自报**（尚无钉钉回调验签），授权走的是**换发令牌的授权范围**而非按用户差异化授权，且换发与使用必须来自**同一出口 IP**。协议、错误码与生命周期见 [docs/exchange-credential.zh-CN.md](docs/exchange-credential.zh-CN.md)；身份契约见 [docs/actor-identity.zh-CN.md](docs/actor-identity.zh-CN.md)；代码级证据见 [SECURITY.zh-CN.md](SECURITY.zh-CN.md)。

## 安全模型

- 数据库账号留在服务端，Agent 手里只有可吊销的 Token。
- 语句、表、字段、库四个维度都是默认拒绝。
- 脱敏在结果离开网关前完成；审计保留 SQL、状态与耗时。
- Fail-closed：审计库不可用时拒绝执行。
- 应用层策略不能替代数据库最小权限，上游账号只授予它真正需要的权限。
- 网关入站只监听 HTTP，生产环境必须在前面用反代终止 TLS；网关到业务库方向可按数据源开启上游 TLS。
- 管理端按 RBAC 角色隔离权限，明文导出授权/签发与审计清理收敛到 `super_admin`；可绑定 TOTP MFA 并设置 `GATEWAY_ADMIN_MFA_MODE=always` 强制已绑定账号二次验证。

已知限制（入站监听与 `:3307` 无内置 TLS、主密钥暂不支持轮换、无行级规则、每用户仅一个未过期的启用 Token、不支持自动轮换、默认 MFA 模式下未绑定账号可仅密码登录）在 [SECURITY.zh-CN.md](SECURITY.zh-CN.md) 中逐条给出代码证据。Token 可设置可选过期时间，MCP 已提供并发与速率限制。

## 路线图

- 引擎兼容性矩阵持续化：`.github/workflows/compat.yml` 已提供 MariaDB、MySQL 8.4、TiDB、OceanBase 的 nightly/手动全量集成运行；让 [docs/compatibility.zh-CN.md](docs/compatibility.zh-CN.md) 中尚无公共可运行镜像的引擎（如 PolarDB 等）通过可复现云实例验证补齐「已验证」记录
- PostgreSQL 支持（以及它前置需要的引擎抽象改造）
- Token 自动轮换、每用户多 Token
- 行级权限、SSO/OIDC（企业版）

## 文档

下面每份文档都有中英两版，页面顶部有语言切换链接。`docs/` 下两份压测报告是 `tests/perf/` 的生成物，只有中文版。

- [docs/configuration.zh-CN.md](docs/configuration.zh-CN.md) — 环境变量
- [docs/admin-ui.zh-CN.md](docs/admin-ui.zh-CN.md) — 管理端功能
- [docs/mcp-tools.zh-CN.md](docs/mcp-tools.zh-CN.md) — MCP 工具与错误码
- [docs/export-credential.zh-CN.md](docs/export-credential.zh-CN.md) — MySQL 导出协议
- [docs/exchange-credential.zh-CN.md](docs/exchange-credential.zh-CN.md) — 短期凭证换发
- [docs/actor-identity.zh-CN.md](docs/actor-identity.zh-CN.md) — 代理平台的终端用户身份契约
- [integrations/openclaw-baseward/README.zh-CN.md](integrations/openclaw-baseward/README.zh-CN.md) — OpenClaw 桥插件（按钉钉账号分发凭证）
- [docs/deployment.zh-CN.md](docs/deployment.zh-CN.md) — 部署要求、验收清单、已知限制
- [docs/compatibility.zh-CN.md](docs/compatibility.zh-CN.md) — 支持哪些引擎、哪些已实测
- [docs/development.zh-CN.md](docs/development.zh-CN.md) — 本机开发与测试
- [docs/architecture.zh-CN.md](docs/architecture.zh-CN.md) — 目录结构
- [SECURITY.zh-CN.md](SECURITY.zh-CN.md) — 威胁模型与已知限制

## 许可证

本项目采用 [Apache License 2.0](LICENSE) 许可。

Copyright 2026 The BaseWard Authors。
