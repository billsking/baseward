# 目录结构

[English](architecture.md) | [简体中文](architecture.zh-CN.md)

```
app/
  main.py            # 应用组装、生命周期、异常处理（401/403/CSRF/参数错误）
  config.py          # GATEWAY_ 环境变量
  netip.py           # 来源 IP 归一化与白名单文本解析（纯函数）
  netallow.py        # 来源 IP 白名单的运行期真源：DB 优先、env 回落、TTL 缓存
  services.py        # 服务容器
  observability.py   # X-Request-ID 中间件与请求上下文
  metrics.py         # Prometheus 指标（GATEWAY_METRICS_ENABLED 开启）
  db/                # 管理库 ORM（models.py）、连接与跨方言建表/升级同步（schema.py）
  security/          # AES-GCM/HKDF/bcrypt（crypto.py）、管理员会话（admin_auth.py）、
                     # MFA（admin_mfa.py、totp.py）、RBAC（admin_rbac.py）、
                     # 管理员账号管理（admin_accounts.py）、Bearer 认证（mcp_auth.py）、登录限流
  policy/engine.py   # SQL AST 默认拒绝策略引擎
  policy/scope.py    # Token 表/字段授权校验与 SELECT * 改写
  query/pipeline.py  # MCP 与导出通道共用的读路径编排（策略/授权/脱敏/审计一致入口）及写编排
  query/join_plan.py # 跨实例关联：请求/AST 子集、路由、双侧元数据与键/索引校验、不可变计划
  query/join.py      # 跨实例关联：有界流式读取、参数化批次、哈希合并、预算与超时清理
  masking/           # 自动/手动规则、AST 脱敏计划与列血缘追踪
  datasources/       # CRUD、连接测试、连接池（pool.py）与导出池（export_pool.py）、
                     # 上游 TLS（tls.py）、健康检查（health.py）；
                     # databases.py 为可访问库与库级策略的唯一入口
  tokens/            # Token 生命周期与四级授权范围模型
  credentials/       # 导出凭证签发、续期、吊销、IP 绑定与明文导出开关校验
  exchange/          # POST /api/exchange 与短期 sc_ 凭证换发/生命周期
  mysql/             # MySQL 线协议导出代理（握手、会话、流式回写、预处理游标与限额）
  audit/             # 审计写入/查询/保留期清理（fail-closed）
  aireport/          # AI 审计报告：聚合分析、OpenAI 兼容客户端、cron 调度、Markdown 清洗
  mcp/               # FastMCP 工具、执行管线、限流准入（limits.py）、关联适配与审计生命周期（join.py）与元数据检索（introspect.py）
  admin/             # 管理端路由（admins、datasources、tokens、credentials、reports、settings、auth）、
                     # 一次性明文 Cookie（onetime.py）、模板与本地静态资源
migrations/          # 001 初始化 / 002 导出 / 003 来源 IP / 004 设置值长度 / 005 多库 / 006 行为人 /
                     # 007 换发 / 008 Token 生命周期 / 009 凭证类型 / 010 AI 报告 / 011 设置值 4096 /
                     # 012 长期凭证续期天数 / 013 多来源 IP / 014 明文导出 / 015-017 管理员 MFA 与设备信任 /
                     # 018 管理员 RBAC 与数据源 TLS 字段 / 019 库备注 / 020-021 Token 授权历史与并发版本 /
                     # 022 关联审计明细 / 023 Token 路由主体标识 / 024 关联尝试批次数
docker-compose.yml       # 常规部署编排
docker-compose.demo.yml  # 零配置一键演示（独立项目名 baseward-demo，内置 MySQL 8.0 与演示数据）
scripts/
  gen_master_key.py      # 生成主密钥
  demo_init.sql          # 一键演示 MySQL 初始化（管理库账号、demo_shop 库表与示例数据、只读账号）
  demo_payment.sql       # 支付流水样本，新建和已有的演示卷均可加载
  demo_payment.py        # 使用值班、客服两个身份通过 MCP 复现支付排障
  demo_bootstrap.py      # 一键演示首启引导：生成并持久化密钥/密码、建 schema、预置数据源与 Token 后启动 uvicorn
  wait_mysql.py          # CI 兼容矩阵用的 MySQL 协议就绪等待与引擎初始化 SQL 执行工具
  sync_requirements.py   # 由 pyproject.toml 生成并校验 requirements.txt
tests/unit/          # 不依赖外部数据库（含 RBAC、迁移同步、TLS、演示引导等）
tests/integration/   # 需测试 MySQL 协议族实例（marked integration）
tests/browser/       # 真实 Chromium 下的管理端表单/脚本测试（需 Playwright）
tests/management/    # PostgreSQL 管理库后端专项测试（需 TEST_PG_URL）
tests/perf/          # 性能压测脚本
integrations/openclaw-baseward/  # OpenClaw 桥插件（TypeScript，npm test / npm run type-check）
```
