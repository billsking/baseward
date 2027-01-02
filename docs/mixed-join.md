# Mixed-engine join verification

[简体中文](mixed-join.zh-CN.md) · 2027-01-02 · Local development candidate `43ad535` on `5a234ed`. These results do not apply to the published v0.3.0 release.

**Scope.** The ten directions below passed the join suite with synthetic data on the listed versions. Each arrow shows where left-side integer keys may travel. The reverse direction requires separate approval. Defaults remain off with no routes, two concurrent joins per process and one per token. Personal tokens issued through the approval portal are denied even if explicitly bound. These tests do not qualify other releases, clustered configurations or production workloads for rollout.

## Tested directions

Each row covers ten dual-instance integration tests and one real MCP HTTP scenario. L and R identify the side whose business read was blocked. Timings are single end-to-end observations of an interrupted statement and a two-second deadline. The last column identifies the synthetic timeout audit by request ID prefix. With TiDB on the right, the test stalls the left server. Cancellation on TiDB itself remains unverified.

| Direction | Passed | Blocked | Interrupt ms | Timeout ms | Audit ID prefix |
|---|---:|:---:|---:|---:|---|
| MySQL 8.4 → MariaDB | 11/11 | R | 83.41 | 2025.66 | 872a686c |
| MariaDB → MySQL 8.4 | 11/11 | R | 85.95 | 2023.79 | 48a2d9e7 |
| MySQL 8.0 → MariaDB | 11/11 | R | 54.30 | 2015.08 | aeb08dae |
| MariaDB → MySQL 8.0 | 11/11 | R | 53.82 | 2020.52 | 8f9de98e |
| MySQL 8.4 → TiDB | 11/11 | L | 83.15 | 2024.12 | 05ef60c3 |
| TiDB → MySQL 8.4 | 11/11 | R | 81.13 | 2019.27 | 91c92d5f |
| MySQL 8.0 → TiDB | 11/11 | L | 53.99 | 2017.78 | 3dbe6581 |
| TiDB → MySQL 8.0 | 11/11 | R | 115.96 | 2028.80 | 81a096c8 |
| MariaDB → TiDB | 11/11 | L | 97.68 | 2017.71 | 253dc4c4 |
| TiDB → MariaDB | 11/11 | R | 82.69 | 2022.18 | 37437ad6 |

**Environment and identity.** WSL Ubuntu 24.04, internal Podman network, no published ports, Python 3.12.16, SQLAlchemy 2.1.10 and MCP 1.30.0. Four independent containers ran MySQL 8.0.46 (UUID prefix `717bcda8`), 8.4.13 (`6fe13c2a`), MariaDB 11.8.10 (`@@server_uid` prefix `f72UQAkO`) and TiDB v8.5.0 (single-node unistore, container `27a78c2783d0`). TiDB exposes an all-zero compatibility UUID. The fixture requires exactly one TiDB instance in `information_schema.cluster_info` and uses its address. It checks that the right server cannot see the disposable left database and seeds distinct markers in tables with the same name. The physical-instance checks belong to the test fixture. The gateway checks datasource and route identity.

## Coverage

- Real database comparisons covered 100 seeds, left and inner joins, duplicate, null and missing keys, batch boundaries, revocation and disabling joins while waiting for a connection. The two largest unsigned BIGINT values remained distinct. A projection containing Chinese text and an emoji round-tripped.
- Keys require matching integer types and signedness. A unique index does not make text keys eligible. There is no cross-collation conversion. The suite hid and restored indexes using MySQL and TiDB visibility and MariaDB IGNORED flags. Ambiguous index metadata fails closed. The utf8mb4 estimate for `latin1 VARCHAR(17000)` exceeds 64 KiB even for null values. Metadata denials recorded zero attempted batches on both sides.
- An MCP client initialized, discovered tools and made calls to Uvicorn over loopback TCP. Each direction verified an approved personal token could read its single source, then exercised 11 join calls. Checks covered scoped columns, masking, two batches, personal and reverse-route denials, denied columns, writes, row overflow and incompatible keys. While blocked, the main audit and both legs had to be pending. Interrupting the specific test SELECT and waiting for the gateway deadline produced `DB_UNAVAILABLE` and `QUERY_TIMEOUT` respectively, without partial results.
- Independent transactions read terminal audits immediately after each response with no retries. Before unlocking, the original query had to disappear or become idle within one second. Pools returned to zero checkouts. Recovery calls succeeded. Closing the exhausted cursor before invalidating the connection eliminated the driver error observed on row overflow.
- TiDB rejected adding a stored generated column via ALTER and combining a column change with index creation. The tests now declare the generated column at creation and split the index DDL, preserving the assertions. Two concurrent TiDB-left runs each hit error 8028 during management schema setup. Both passed when run separately. No DDL retry was added to the gateway.

## Strict suites and capacity

All three strict runs passed 315 tests each, with zero failures, errors, skips, unexpected passes or deselections. The two same-engine MySQL runs covered the ten join tests each. The strict runs already include the join module. Windows join unit tests passed 114/114. Ruff and diff checks passed.

| Scope | Passed | Seconds |
|---|---:|---:|
| Unit + PostgreSQL 16 | 1156/1156 | 170.96 |
| MySQL 8.4 → MariaDB | 315/315 | 1105.68 |
| MariaDB → MySQL 8.4 | 315/315 | 747.26 |
| TiDB → MySQL 8.0 | 315/315 | 553.89 |
| MySQL 8.0 → 8.4 | 10/10 | 81.14 |
| MySQL 8.4 → 8.0 | 10/10 | 107.42 |

**Run notes.** The first cursor-order assertion tracked the right-side fake result. The full unit rerun passed after instrumenting the fake used on the left. A temporary outer shell wrapper reported an unset background-job variable after some serial jobs finished. The results above use the individual pytest summaries and strict verifier counts. All four business servers were checked for leftover test databases. None remained.

### Bidirectional HTTP capacity

Each direction completed 800/800 timed joins and 400/400 ordinary calls. All groups passed the interference gate. Times are in milliseconds.

| Direction | Group | Ordinary baseline P95 | Ordinary mixed P95 | Increase | Join P95 |
|---|---|---:|---:|---:|---:|
| MySQL 8.4 → MariaDB | dup100 | 18.03 | 51.09 | 33.06 | 99.54 |
| MySQL 8.4 → MariaDB | uniq100 | 32.99 | 40.85 | 7.86 | 75.53 |
| MySQL 8.4 → MariaDB | dup2000 | 21.23 | 39.48 | 18.24 | 115.86 |
| MySQL 8.4 → MariaDB | uniq2000 | 21.60 | 49.87 | 28.27 | 242.72 |
| MariaDB → MySQL 8.4 | dup100 | 19.98 | 39.47 | 19.49 | 69.78 |
| MariaDB → MySQL 8.4 | uniq100 | 17.79 | 50.88 | 33.09 | 87.27 |
| MariaDB → MySQL 8.4 | dup2000 | 18.62 | 52.63 | 34.01 | 106.92 |
| MariaDB → MySQL 8.4 | uniq2000 | 22.08 | 50.22 | 28.14 | 227.65 |

Capacity runs use separate measurement windows and one million right-side rows. Two authorized tokens each perform one warm-up and 100 timed joins per group. A third token runs 50 standalone `SELECT 1` calls and 50 more during joins, after completions 1, 5, …, 197. The gate requires a nearest-rank ordinary-query P95 increase of at most 100 ms per group and zero final pool checkouts. Duplicate groups use ten distinct keys. Gateway and client share one process and event loop. Timings include HTTP and client decoding. Keep these measurements separate from earlier continuous probes and wide-row runs.

## Follow-up on cursor cleanup

On candidate `56ccc95`, exceeding the join work budget could produce the expected `JOIN_LIMIT_EXCEEDED` response and still log `Error closing cursor`. Commit `19e5824` closes a live stream before discarding the connection. Cancellation goes straight to the existing query interruption and connection cleanup path.

We reran MySQL 8.4 ↔ MariaDB 11.8 in both directions on `e1c5d5b`. Work budgets of 100 and 450 bytes exercised left and right reads respectively. The default 8,000,000-byte budget also failed on each side with 1,000 synthetic rows and an 8,500-character column. All eight requests failed at the expected stage without partial data or cursor errors. No connections remained checked out, and all follow-up queries succeeded.

The [batch boundary test](../tests/integration/test_join_query.py) checks both small budgets, audit stages, pool use, recovery, and cursor logs. Keep the logs when rerunning the test because the driver may report cleanup failures separately from the query result.

## Reproduction

Use fresh, isolated test servers only. Follow `.env.test.example` for both endpoints, unique test prefixes and explicit ports. Both accounts need temporary database creation and removal. TiDB requires access to cluster information. The HTTP failure test also requires table locks and permission to observe and interrupt the test account’s query on the non-TiDB side. Run one direction at a time, then swap both sets of settings. The commands below run the strict suite, the join and HTTP scenarios, and the capacity gate respectively. The `mixed_join_*.py` modules require explicit invocation.

```bash
python scripts/verify_compat.py
CI=1 python -m pytest -qs -o strict_database_cleanup=true tests/integration/test_join_query.py tests/integration/mixed_join_http.py
CI=1 python -m pytest -qs -o strict_database_cleanup=true tests/integration/mixed_join_capacity.py
```

See the [MCP contract and errors](mcp-tools.md#join_query) and use the request ID to find the audit. Verify permissions and capacity separately in the target environment. The [rollout and rollback steps](deployment.md#join_query) still apply.
