# 本机开发与测试

[English](development.md) | [简体中文](development.zh-CN.md)

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
python scripts/gen_master_key.py
copy .env.example .env
# 编辑 .env：填写主密钥与管理员密码即可；管理库默认落到 ./data/gateway.db（SQLite）
uvicorn app.main:app --host 0.0.0.0 --port 8080
```

不配置任何数据库项时，管理库就是 `data/gateway.db`；想用 MySQL 再填 `GATEWAY_DB_*` 或 `GATEWAY_DB_URL`。

## 测试

### 单元测试（无需 MySQL）

```bash
pytest -q -m "not integration"
```

覆盖策略引擎、脱敏规则与 AST 映射、加密/会话、fail-closed 编排、管理端模板渲染等。

### 集成测试（需专用测试 MySQL）

```bash
cp .env.test.example .env.test
# 填写 TEST_DB_*（账号需 CREATE/DROP DATABASE 权限）
pytest -q -m integration
```

夹具会为每个测试创建 `dbgw_test_<随机>` 管理库和业务库，结束后删除；不会连接或修改其他库。多库用例另建第二个业务库，并把它加入数据源的可访问库清单。

执行 `tests/integration/test_join_query.py` 时，还要配置 `TEST_JOIN_DB_*`，指向另一个 `@@server_uuid` 不同的 MySQL 8 实例，账号也需具备临时库建删权限。本地未配置第二端时跳过关联专项，双实例 CI 缺少任一端时失败。测试范围与容量数据见[关联查询验收记录](join-acceptance.zh-CN.md)。

### 浏览器表单测试（真实 Chromium）

`tests/browser/` 使用 Playwright 驱动真实 Chromium 渲染本地模板并执行 `app/static/*.js`（不需要 MySQL，但缺 `playwright` 包或浏览器二进制时会被跳过，因此 CI 单独设有 `browser-tests` 任务强制安装并执行）：

```bash
pip install -r requirements-dev.txt
python -m playwright install chromium   # Linux CI 用 python -m playwright install --with-deps chromium
pytest tests/browser -q
```

如使用系统已装的 Chrome/Chromium，可设环境变量 `CHROMIUM_EXECUTABLE_PATH` 指定可执行文件路径。

### PostgreSQL 管理库测试

`tests/management/` 验证 PostgreSQL 管理库的列宽扩长、唯一约束补齐、RBAC 账号生命周期以及完整应用启动与后台登录：

```bash
pip install -r requirements-dev.txt    # 已包含 asyncpg 与 playwright（dev 依赖）
export TEST_PG_URL="postgresql://postgres:pg-test-123@127.0.0.1:5432/baseward_mgmt_test"
pytest tests/management -q
```

未设置 `TEST_PG_URL` 时自动跳过。测试会在目标库重建 `public` schema，**只能指向一次性的测试库**。CI 的 `pg-management-tests` 任务用 `postgres:16` 容器自动执行。

### OpenClaw 桥插件测试

```bash
cd integrations/openclaw-baseward
npm ci
npm run type-check   # tsc --noEmit
npm test             # vitest run
```

CI 的 `openclaw-bridge` 任务在每次 push/PR 上执行同样三步。

### 引擎兼容性矩阵（CI 定时与手动）

PR/push CI 只跑 MySQL 8.0；`.github/workflows/compat.yml`（GitHub Actions 名称 **Engine Compatibility Matrix**）每天定时并支持 `workflow_dispatch` 手动触发，在独立 runner 上分别启动 MariaDB 11.8、MySQL 8.4、TiDB v8.5.0（unistore 单机）与 OceanBase CE 4.4.2.1（`MODE=mini`）容器，自动初始化测试账号、`ob_query_timeout` 并运行集成套件。MySQL 8.4 作业另起 MySQL 8.0 作为右端。其余三个作业只跑单实例用例，排除要求两个 MySQL 服务器 UUID 的 `test_join_query.py`。手动触发时可传 `engine_filter`（如 `mariadb-11.8`、`mysql-8.4`、`tidb-v8.5.0`、`oceanbase-ce-4.4.2.1`）只跑单个引擎。

### 性能

在网关与测试 MySQL 均可用后：

```bash
python tests/perf/bench_gateway.py --base-url http://127.0.0.1:8080 \
  --token gw_xxx --datasource demo --direct-host 127.0.0.1 --direct-port 3306 \
  --direct-user reader --direct-password '***' --direct-database testdb
```

脚本对 10 并发 × 200 次 `SELECT 1` 统计 P95，直连与经网关的 P95 差值应 ≤100ms；结果写入 `docs/perf-report.md`。

导出通道的 100 万行内存、导出期间的性能干扰与并发吞吐一次跑完（自动建删临时库、服务端自起 uvicorn、客户端独立进程）：

```bash
python tests/perf/bench_export.py            # 默认 100 万行、3 并发、10 并发 × 200 次
python tests/perf/bench_export.py --rows 100000 --ac12-requests 50   # 快速冒烟
```

结果写入 `docs/perf-report-export.md`。
