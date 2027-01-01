# Cross-instance join acceptance (2027-01-01, local candidate)

**Release gate: disabled by default; no production rollout.** The candidate retains all authorization, masking, auditing, per-token limit, row/byte budgets and overall deadline checks. The default process-wide join concurrency is now 2 (previously 4); the feature flag remains `false` and routes remain empty. Four concurrent joins exceeded the local ordinary-query interference gate; two concurrent joins met it. This is a WSL/Podman synthetic acceptance result, not a production SLA or approval for deployment.

[简体中文](join-acceptance.zh-CN.md)

## Provenance and review

The interrupted candidate was based on `7024e15` and preserved in independent checkpoint `f65808a`. `62fa0bd` added the independently reviewed unconfirmed-audit-ID fix, migration field preservation regression, and test documentation fix. `9bab00c` changed the default concurrency and matching configuration/examples/tests and recorded capacity evidence. An older parallel strict-engine branch overlaps seven paths; it was not silently merged. No existing product checkout, release, remote branch or production configuration was modified.

## Local gates

| Phase | Evidence |
|---|---|
| P1 contract | Historical candidate bilingual tool discovery, strict arguments, deterministic dual-instance native JOIN comparisons and fixed schema/test data; current full regression follows below. |
| P2 audit/migration | Latest 62fa0bd: 8/8 targeted collision, timeout, and SQLite/MySQL/PostgreSQL join migration tests. Raw pre-024 audit rows are not rewritten. |
| P3 planning/permissions | Historical candidate runtime and tests unchanged apart from audit failure handling; authorization, masking, key metadata, access change tests are maintained. |
| P4 execution/merge | Historical dual MySQL integration and random comparison/overflow/cancellation coverage; current dual endpoint regression follows below. |
| P5 MCP/admin | Historical candidate 32 Chromium tests; latest audit boundary tests and final full regression. |
| P6 compatibility/capacity | Prior candidate 1053 unit/PG management, 314 MySQL 8.0→8.4 integration, 9 reverse join; 305 applicable MariaDB single-instance integration. Four concurrency interference above gate; new two concurrency acceptance below. |
| P7 documentation/rollback | Feature remains off by default; historical rollback tests preserve audit and reject new calls. Production target environment verification, 48-hour observation and 30 comparable user tasks have not been run. |

See the [Chinese acceptance record](join-acceptance.zh-CN.md) for detailed provenance and review decisions. Historical test groups overlap; their counts must not be added as a single pass total.

## Two-concurrency capacity at 62fa0bd

WSL Ubuntu 24.04, isolated Podman network and synthetic data; MySQL left 8.0.46, right 8.4.13, one million right-side primary-key rows. No real user or production database data were accessed. Python 3.12.16, SQLAlchemy 2.1.10, MCP 1.30.0 and aiomysql 0.3.2. Four 200-request groups, plus ten 20-request wide-row rounds, succeeded 1000/1000 with no unexpected errors. No other test workloads ran in the measurement window.

| Group | Join P95 (ms) | Ordinary query P95 delta (ms) |
|---|---:|---:|
| dup100 | 72.91 | 18.42 |
| uniq100 | 106.13 | 26.92 |
| dup2000 | 172.69 | 39.75 |
| uniq2000 | 297.25 | 37.54 |

Wide-row P95 82.22–111.26ms, RSS baseline 126.91MiB, peak 136.07MiB, end 127.46MiB; pool checked-out returned to 0 per group. Shared-token test: 5 of 40 succeeded, 35 returned expected `TOO_MANY_CONCURRENT`, no other errors. Four concurrent joins measured a maximum P95 interference delta of 126.64ms; the local gate is 100ms. Therefore the candidate defaults to two, keeps the feature off, and does not assert four-concurrency capacity.

## Final regression

Final runtime checkpoint `9bab00c1d5806da322be158dddf471d343f5c852`: all 1,056 unit and PostgreSQL management tests passed (102.19s, exit 0, no skips); actual MySQL 8.0.46→8.4.13 join suite 9/9 (13.45s), reverse 8.4.13→8.0.46 join suite 9/9 (13.32s), both exit 0 with no skips. Prior full MySQL/MariaDB integration results belong to the preceding f65808a-equivalent snapshot; do not claim a final-version full integration rerun. Final report-only changes do not change the tested runtime. No production or GitHub workflow was triggered; TiDB/OceanBase and production-like host/network load remain unverified in this takeover. The candidate is not a deployed release and no main-branch merge is implied.
