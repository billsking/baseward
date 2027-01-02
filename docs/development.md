# Local development and testing

[English](development.md) | [简体中文](development.zh-CN.md)

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
python scripts/gen_master_key.py
copy .env.example .env
# edit .env: fill in the master key and the admin password; the management database defaults to ./data/gateway.db (SQLite)
uvicorn app.main:app --host 0.0.0.0 --port 8080
```

With no database settings configured, the management database is `data/gateway.db`; to use MySQL, fill in `GATEWAY_DB_*` or `GATEWAY_DB_URL`.

## Testing

### Unit tests (no MySQL required)

```bash
pytest -q -m "not integration"
```

Covers the policy engine, masking rules and AST mapping, encryption/sessions, fail-closed orchestration, admin console template rendering, and more.

### Integration tests (a dedicated test MySQL is required)

```bash
cp .env.test.example .env.test
# fill in TEST_DB_* (the account needs CREATE/DROP DATABASE privileges)
pytest -q -m integration
```

The fixtures create a `dbgw_test_<random>` management database and upstream database for each test and drop them afterwards; they never connect to or modify other databases. Multi-database cases create a second upstream database and add it to the datasource's accessible-databases list.

For `tests/integration/test_join_query.py`, also configure `TEST_JOIN_DB_*` for an independent test instance with permission to create and drop temporary databases. The [mixed-engine test guide](mixed-join.md) lists the identity checks, tested pairs and separate real HTTP commands. Local runs skip this suite if the second endpoint is missing. The dual-instance CI job requires both endpoints. See the [join acceptance report](join-acceptance.zh-CN.md) for test scope and capacity measurements.

Pytest and the export benchmark mask `GATEWAY_DB_URL` from the process and `.env` before
importing the application. This also covers mixed-case names. The MySQL fixture and benchmark
use the temporary management database on the test instance. PostgreSQL management tests
still require a separate `TEST_PG_URL`.

The fixture tracks successful creates and attempts every drop in reverse order. Ordinary pytest
logs drop failures for the main management and business database pair. To treat these as
errors during a targeted run, add `-o strict_database_cleanup=true`. The compatibility
command enables this automatically. Additional database and engine disposal failures remain
fatal in both modes.

### Browser form tests (real Chromium)

`tests/browser/` uses Playwright to render the admin templates and run `app/static/*.js` in real Chromium (no MySQL needed; tests skip silently without the `playwright` package or browser binary, so CI has a dedicated `browser-tests` job that installs Chromium and runs them):

```bash
pip install -r requirements-dev.txt
python -m playwright install chromium   # on Linux CI: python -m playwright install --with-deps chromium
pytest tests/browser -q
```

Set `CHROMIUM_EXECUTABLE_PATH` to use a system-installed Chrome/Chromium binary instead.

### PostgreSQL management-store tests

`tests/management/` verifies PostgreSQL column widening, unique-constraint sync, RBAC account lifecycle, and full application boot and admin sign-in on a PostgreSQL management store:

```bash
pip install -r requirements-dev.txt    # includes asyncpg and playwright (dev dependencies)
export TEST_PG_URL="postgresql://postgres:pg-test-123@127.0.0.1:5432/baseward_mgmt_test"
pytest tests/management -q
```

Skipped when `TEST_PG_URL` is unset. The tests recreate the `public` schema in the target database — **point them only at a disposable test database**. CI's `pg-management-tests` job runs them against a `postgres:16` service container.

### OpenClaw bridge tests

```bash
cd integrations/openclaw-baseward
npm ci
npm run type-check   # tsc --noEmit
npm test             # vitest run
```

CI's `openclaw-bridge` job runs the same three commands on every push and pull request.

### Engine compatibility matrix (scheduled and manual CI)

PR and push CI run MySQL 8.0. The nightly and manual [Engine Compatibility Matrix](../.github/workflows/compat.yml)
runs MariaDB 11.8, MySQL 8.4, TiDB v8.5.0 (unistore single node) and OceanBase CE 4.4.2.1
(`MODE=mini`) on separate runners. It sets up the test credentials and OceanBase
`ob_query_timeout` before running `python scripts/verify_compat.py`. The MySQL 8.4 job adds a second MySQL
8.0 server; the other jobs pass `--single-instance`, excluding only the dedicated dual-instance
join module before collection. Use this
[strict check](compatibility.md#how-to-verify-an-engine) when recording compatibility results.
For day-to-day development the pytest commands above still allow skips.

On manual dispatch, leave `engine_filter` blank for all four engines or enter exactly
`mariadb-11.8`, `mysql-8.4`, `tidb-v8.5.0` or `oceanbase-ce-4.4.2.1`. Unknown names fail
before any containers start.

### Performance

Once both the gateway and the test MySQL are available:

```bash
python tests/perf/bench_gateway.py --base-url http://127.0.0.1:8080 \
  --token gw_xxx --datasource demo --direct-host 127.0.0.1 --direct-port 3306 \
  --direct-user reader --direct-password '***' --direct-database testdb
```

The script reports P95 over 10 concurrent x 200 `SELECT 1` calls; the P95 difference between the direct connection and the gateway should be ≤100ms. Results are written to `docs/perf-report.md`.

Memory for a 1-million-row export through the export channel, performance interference during exports, and concurrent throughput are all measured in one run (temporary databases are created and dropped automatically, the server starts its own uvicorn, and the client runs in a separate process):

```bash
python tests/perf/bench_export.py            # defaults: 1 million rows, 3 concurrent, 10 concurrent x 200 requests
python tests/perf/bench_export.py --rows 100000 --ac12-requests 50   # quick smoke test
```

Results are written to `docs/perf-report-export.md`.
