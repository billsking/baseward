# Directory structure

[English](architecture.md) | [简体中文](architecture.zh-CN.md)

```
app/
  main.py            # app assembly, lifecycle, exception handlers (401/403/CSRF/validation)
  config.py          # GATEWAY_ environment variables
  netip.py           # source IP normalization and allowlist text parsing (pure functions)
  netallow.py        # runtime source of truth for the source IP allowlist: DB first, env fallback, TTL cache
  services.py        # service container
  observability.py   # X-Request-ID middleware and request context
  metrics.py         # Prometheus metrics (enabled via GATEWAY_METRICS_ENABLED)
  db/                # management store ORM (models.py), engine and cross-dialect schema sync (schema.py)
  security/          # AES-GCM/HKDF/bcrypt (crypto.py), admin sessions (admin_auth.py),
                     # MFA (admin_mfa.py, totp.py), RBAC (admin_rbac.py),
                     # admin account management (admin_accounts.py), Bearer auth (mcp_auth.py), login guard
  policy/engine.py   # SQL AST default-deny policy engine
  policy/scope.py    # token table/column authorization checks and SELECT * rewriting
  query/join_plan.py
  query/join.py
  mcp/join.py
  query/pipeline.py  # read orchestration shared by MCP and the export channel (policy/scope/masking/audit)
                     # plus write orchestration
  masking/           # automatic/manual rules, AST masking plan and column lineage
  datasources/       # CRUD, connection tests, pools (pool.py) and export pool (export_pool.py),
                     # upstream TLS (tls.py), health checks (health.py);
                     # databases.py is the single entry point for exposed databases and per-database policy
  tokens/            # token lifecycle and the four-level scope model
  credentials/       # export credential issuance, renewal, revocation, IP binding and unmask rules
  exchange/          # POST /api/exchange and short-lived sc_ credential exchange/lifecycle
  mysql/             # MySQL wire-protocol export proxy (handshake, sessions, streaming, prepared cursors, quotas)
  audit/             # audit write/query/retention cleanup (fail-closed)
  aireport/          # AI audit reports: local aggregation, OpenAI-compatible client, cron schedule, Markdown sanitization
  mcp/               # FastMCP tools, execution pipeline, admission limits (limits.py),
                     # cross-instance join adapter and audit lifecycle (join.py), metadata search (introspect.py)
  admin/             # admin routes (admins, datasources, tokens, credentials, reports, settings, auth),
                     # one-time plaintext cookies (onetime.py), templates and local static assets
migrations/          # 001 init / 002 export / 003 source IP / 004 setting length / 005 multi-DB / 006 actor /
                     # 007 exchange / 008 token lifecycle / 009 credential kind / 010 AI report / 011 setting 4096 /
                     # 012 credential lifetime / 013 multiple source IPs / 014 unmasked export / 015-017 admin MFA & device trust /
                     # 018 admin RBAC and datasource TLS columns, 019 database remarks,
                     # 020-021 token scope history/version, 022 join audit legs,
                     # 023 token route subject, 024 join attempted batches
docker-compose.yml       # standard deployment compose file
docker-compose.demo.yml  # zero-config one-click demo (project name baseward-demo, bundled MySQL 8.0 + sample data)
scripts/
  gen_master_key.py      # generate a master key
  demo_init.sql          # demo MySQL init (management DB grants, demo_shop schema/data, least-privilege reader)
  demo_payment.sql       # synthetic payment attempts, seeded also on existing MySQL demo volumes
  demo_payment.py        # payment triage via MCP with on-call and support tokens
  demo_bootstrap.py      # demo first-run bootstrap: persist secrets, migrate schema, seed datasource/token, exec uvicorn
  wait_mysql.py          # readiness probe and engine setup SQL runner used by CI compatibility jobs
  sync_requirements.py   # generate and verify requirements.txt from pyproject.toml
tests/unit/          # no external database required (includes RBAC, schema sync, TLS, demo bootstrap)
tests/integration/   # requires a test MySQL-family instance (marked integration)
tests/browser/       # admin form/script tests in real Chromium (requires Playwright)
tests/management/    # PostgreSQL management-store tests (requires TEST_PG_URL)
tests/perf/          # performance benchmark scripts
integrations/openclaw-baseward/  # OpenClaw bridge plugin (TypeScript: npm test / npm run type-check)
```
