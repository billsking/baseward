# Admin console features

[English](admin-ui.md) | [简体中文](admin-ui.zh-CN.md)

- **Dashboard**: datasource count / enabled count, enabled token count, today's calls and denials, the 10 most recent audit records.
- **Datasources**: create / edit / delete, connection test; the connection must succeed before saving. **(v1.8)** Fill in the default database, then "Load databases" and check the accessible databases among the non-system schemas actually visible upstream (5.2). **(0.1.0)** Upstream TLS mode and custom CA certificate are configurable per datasource (5.8).
- **Policy and masking**: datasource master switch plus per-database read/write switches (5.3); manual rules (database / table / column + `mask/hash/null/off`), where the database is a dropdown of that datasource's accessible databases and the table and column inputs support dropdown autocomplete and fuzzy search; notes on the automatic keywords.
- **Tokens**: create (kind: access or exchange; optional expiry; can be narrowed to datasource / database / table / column, plaintext shown only once), inspect expiry and last use, edit the granted scope (no plaintext rotation, effective immediately), grant or revoke the "plaintext export capability", disable (effective immediately), delete. Expired tokens and their derived credentials are rejected.
- **Short credentials**: inspect the short credentials minted by exchange tokens (actor, source IP, expiry, last use) and revoke them early (5.4).
- **Export credentials**: issue and revoke MySQL-protocol accounts. Pick the kind when issuing: short-term (random username/password, lifetime fixed by `GATEWAY_SHORT_CREDENTIAL_TTL_MINUTES`) or long-term (custom username, random password, lifetime in days is required and capped by `GATEWAY_LONG_CREDENTIAL_MAX_DAYS`); the list distinguishes them with a kind badge. When `GATEWAY_ALLOW_UNMASKED_EXPORT` is enabled, an admin can check "plaintext export" for one credential; it only affects that credential's MySQL connections (6.9).
- **Audit**: filter by time (entered in Asia/Shanghai), user, datasource, status and keyword, 50 entries per page; the list and the detail view carry a "Database" and a "Client IP" column (`—` when nothing was recorded), and the keyword also matches the client IP and the denial reason (denial codes such as `MULTI_STATEMENT` included), so a denied source can be located and added to the allowlist; the detail view carries the full SQL, the error, the denial reason and the masking mode (`mask_mode=off` means that query was not masked).
- **AI reports**: after configuring an OpenAI-compatible endpoint, generate audit reports on a cron schedule or on demand; reports focus on bulk exports, dangerous statements and access to masked tables, and can be viewed and downloaded as Markdown (5.6).
- **Admins** (visible and accessible only to `super_admin`): create admin accounts, assign the three roles, reset passwords, enable/disable accounts (5.7).
- **Settings**: every role can change its own password and manage its own TOTP MFA and trusted devices here (password changes invalidate all old sessions). Audit retention days, datasource health-check interval (5.5), AI reports (5.6), manual audit purge and source IP allowlists (5.1) are visible and editable only by `super_admin`.
- **Language**: Chinese and English. The first visit selects a language from the browser's `Accept-Language`; the "中文 / EN" switch in the top right remembers the choice (cookie `gw_admin_lang`), and `?lang=en` switches explicitly. The MCP-side language is decided by `GATEWAY_MCP_LANGUAGE`.

Every logged-in POST is CSRF-checked; the session cookie is `HttpOnly`, `SameSite=Lax`, `Path=/admin`, valid for 8 hours.

Token forms become available after the scope picker loads. Choose “All datasources” explicitly
for full access. Revalidate an edited import list. Only the latest result is merged into the
selection you had when the dialog opened. Exchange snapshots the scope after locking the parent token.

**Select all datasources** preserves the table restrictions on already selected sources, including
**No table access**. To save a template in **Selected datasources** mode, select at least one
source. If an older template has an empty selection, applying it leaves your draft unchanged.
The same applies if a template is damaged or you close the copy dialog before the request
finishes. If a token's saved grant lists are malformed, authentication fails until an editor
repairs the scope. Review the replacement carefully before saving.

**Review a draft before saving.** Super admins and operators can use **Preview** to inspect the
selected databases, tables and columns. On the edit page, added and removed grants are compared
with the saved scope loaded by the page. Switching from a whole database to a few tables replaces
one broad grant with narrower entries. An additional warning identifies changes that expand access.

Choose **Check SQL** and enter one statement. The dialog prefers an enabled datasource with a
table grant and a database covered by the draft. You can select another source or database to
check a denial. The check assumes
a valid MCP access credential with the draft scope, including a credential derived from an exchange
token. It reports gateway denials, wildcard rewrites and expected masking by output position.
It may read column metadata but never executes the submitted statement or issues a token.
If a wildcard cannot be resolved reliably, list the columns explicitly and check again.
Passing the check does not verify login, source IP, upstream permissions or SQL execution.

**Review saved grants.** Super admins and operators can add an optional reason of up to 256
characters when issuing a token or changing its scope. Use a ticket reference and keep secrets
out of this field. The gateway saves the change and its audit record in one transaction.
Saving the same scope again creates no additional event.

**Concurrent editing.** The edit page and scope snapshot carry the token's grant version, and a
save checks that version atomically before changing the scope. If another administrator saved a
change in the meantime, the gateway keeps your local draft, shows its differences from the latest
saved grants and requires explicit confirmation before saving on top of the new version. If the
scope changes again before you confirm, the same review repeats with the newer version. Rejected
conflicts create no audit or grant history records. The management store adds an integer
`api_token.scope_version` column on startup.

Open **Tokens → Grant history** from a token row or the grant editor. Auditors can read
history and audit details, while editing requires an operator or super admin. The list shows
20 events per page, newest first, with Shanghai time, administrator and reason. Automated
changes use the name `system`. Select **Details** for added and removed grants and the saved
snapshots, 100 grants per page. Issuance has only an initial snapshot. Datasource IDs identify
sources even after a rename. Selecting a datasource and granting its database objects count
separately. For example, replacing an entire database with two tables adds two entries and
removes one. **Access expanded** appears only when the new scope reaches beyond the old one.

The list identifies the earliest retained event. Grants from before the upgrade have no
synthetic issuance record. If a damaged scope is repaired, the previous grants may be unavailable.
Deleting a token leaves its events in **Audit**. Audit retention applies to snapshots as well.

Complete authenticator setup in the session that started it within five minutes. Start a new
setup if you had an unfinished enrollment before upgrading.

- **Administrator sign-in and recovery codes.** Revoke individual trusted devices in Settings. Sign-ins recorded before the upgrade cannot skip MFA. Password changes and authenticator removal or replacement invalidate trust and pending sign-ins. The issuing session can view recovery codes once within five minutes. The browser cookie holds a random identifier, and the server encrypts the temporary copy. Select recovery mode on the verification page to type a recovery code.
- **Lists and filters.** Tokens, export credentials and short credentials support pagination, search and status filters. Credential status indicates a disabled or expired parent token. Export credentials also show disabled datasources. Changing the token or datasource refreshes database choices while preserving other form entries.
- **Policy changes.** An update to actor policy and unmasked export permission commits together with its audit records.

## 5.1 Source IP allowlist

Changing the allowlist no longer requires editing environment variables and restarting. The settings page gives each of the two entry points its own text box (one IP or CIDR per line, comma-separated values are also accepted); saving replaces the whole block and takes effect on new connections within 5 seconds:

| Entry point | Where the value comes from | When neither is configured | Behavior outside the allowlist |
| --- | --- | --- | --- |
| MySQL export channel | The TCP peer address, **cannot be forged** | Deny all connections | Disconnected before the handshake, audited as `IP_NOT_ALLOWED` |
| MCP entry point (`/mcp`) | The first address in `X-Forwarded-For`, forgeable when the gateway is exposed directly | No source restriction | 403 `ip_not_allowed`, and **before** token validation |

- **The DB wins**: once a value has been saved on the settings page, that entry point reads only the DB value and the environment variable of the same name no longer applies. Below each text box the currently effective source and entry count are shown (saved on this page / environment variable `GATEWAY_*` / unrestricted or deny all), and `/healthz` exposes the same state through `allowlist_source` (`db` / `env` / `unset`) and `allowlist_entries`.
- **`/admin` is not restricted by the allowlist**: if you get it wrong you can still reach the settings page and change it back; this is the only manual fallback path.
- **An empty list means "deny", not "unrestricted"** (export channel): clearing it and saving = every export connection is denied, while the process keeps running as normal. There is therefore no longer a startup gate that "refuses to start when export is enabled with an empty allowlist", because a crash loop would lock operators out of the very page meant to fix it.
- **Saving validates against the strict contract**: a value with host bits set, such as `192.168.1.5/24`, is rejected with a prompt to rewrite it as the start address (historically the environment variables used a lenient contract that silently expanded the host bits to the whole /24, which quietly widened access). Invalid entries, more than 50 entries, or a single entry longer than 64 characters likewise block the save.
- **Every change is audited**: `event_type=setting_change`, with `deny_reason` recording `old ⇒ new`; re-saving a value exactly identical to the current one writes nothing to the DB and produces no audit record.
- When reading the DB fails, the last successfully loaded value is kept (deny if there is no cache), so "a database hiccup empties the allowlist" cannot happen.

## 5.2 Multi-database datasources and accessible databases (v1.8)

A datasource still corresponds to one host plus one connection account, but it can expose several databases on the same instance:

1. When creating or editing a datasource, fill in the **default database** first and click "Load databases": the gateway lists only databases that actually exist upstream and are not in the system-schema list. That list is `mysql` / `information_schema` / `performance_schema` / `sys` / `metrics_schema` / `oceanbase`, compared case-insensitively (TiDB uses uppercase database names, OceanBase has system schemas of its own); engine-internal databases outside the list still appear, and the per-engine differences are in [compatibility.md](compatibility.md).
2. Check the **accessible databases** and save. The default database must be among the accessible databases; there is no upper limit on the number of accessible databases, and the list supports filtering by database name or remark and select all / clear.
   - Add an optional business remark (up to 256 characters) to each selected database, for example “Monthly financial reports”. Refreshing the database list preserves your edits. MCP exposes remarks to tokens authorized for the corresponding database, so omit sensitive information.
   - For bulk edits, paste two spreadsheet columns as TSV (`database name<Tab>remark` per line), preview the changes, then apply and save. Only checked databases are updated. All rows with a duplicate name are skipped. A blank second column clears the remark. Preview again after changing a selection or a remark.
   - The token scope picker and simulator display remarks next to database names. Grants and queries always use the actual names. Table and column lookups and import validation only consider exposed databases.
   - Unchecking a database and confirming removal deletes its remark. Selecting it again will not restore the remark. If the set of databases to remove changes, review and confirm it again.
3. The edit page displays the saved list even when the upstream is offline. A refresh flags selected databases missing from the response and preserves their selections and remarks. Check upstream access before unchecking a database and saving to remove it.

**Semantics**

- **Accessible databases are a gateway-level exposure surface**: an unchecked database is neither returned nor executed by the gateway even if the database account has privileges on it. Metadata, `execute_sql`, the export channel, masking rules and admin-console autocomplete are all invisible (fail-closed).
- **Usable databases = accessible databases ∩ databases authorized for the token**, computed by the same function; `databases[]` in `list_datasources` / `describe_datasource` / `search_objects`, the candidate databases on the issue page and the error messages all share this result.
- **Upgrade compatibility**: datasources that already existed before the upgrade and have no database list written yet are treated as "expose the default database only", with the same behavior as v1.7; saving the list once in the admin console moves them into multi-database mode.
- When loading the database list fails, the create form cannot be saved, and there is no entry point for typing database names by hand (so typos are not carried into the configuration).
- Removing a database from the accessible databases takes effect immediately: the token's grant configuration for that database is kept but becomes invalid at once, an export credential whose target database is that database is denied on its next statement, and the database-level policy row is deleted along with the database; re-adding that database defaults to read-only and does not inherit the historical policy.

## 5.3 Per-database read/write policy (v1.8)

- The datasource master switch `is_read_only` is kept as an **overriding forced read-only**: when the master switch is read-only, no database can be written. **Effective write access = master switch writable AND database-level writable**.
- Each accessible database is set to read-only or writable on its own; newly created, newly added or re-added databases default to read-only.
- Read-only databases forbid INSERT/UPDATE/DELETE/REPLACE; when a write statement has several target databases, it is denied if any of them is read-only, and the message names the first read-only target database. Reading from a read-only database (such as `INSERT ... SELECT`) is unaffected: the read/write policy constrains only **write targets**.
- Changing any database or the master switch from read-only to writable requires ticking a second confirmation and takes effect immediately after saving; tightening to read-only needs no confirmation.
- Every actual change writes one `policy_change` audit record, with multi-database changes merged into one, in the form `总开关：只读 ⇒ 可写；report：只读 ⇒ 可写`; re-saving unchanged values writes nothing to the DB and produces no audit record.
- The badge in the datasource list shows "All read-only" or "N writable databases"; when the master switch is read-only, a database-level writable setting is still saved (as pre-configuration) and the page shows "Read-only (master switch)".

## 5.4 Token kinds and short credentials

- **Token kind**: choose "Access (datasource queries)" or "Exchange (mint short credentials only)" when creating a token. The kind cannot be changed afterwards; the list and edit pages show a kind badge.
- **Exchange constraints**: the actor policy is fixed to `require` — choosing ignore at creation is overridden, and changing it back to ignore on the edit page is rejected with a message. Exchange tokens cannot query data or issue export credentials; their scope is the ceiling for every short credential they mint.
- **Short credentials page**: lists the credential prefix, parent exchange token, actor (id / nickname / provider), source IP, expiry, last use and status (active, expired, revoked, parent disabled or parent expired). Early revocation takes effect immediately and is audited.
- **Automatic supersede and cleanup**: exchanging again for the same exchange token + actor immediately revokes the previous active credential; expired rows are purged daily at 03:00 alongside audit cleanup.
- See [credential exchange](exchange-credential.md) for the contract and endpoint details.

## 5.5 Datasource health checks

- Every enabled datasource is probed with `SELECT 1` on a temporary connection (the same contract as the "Test" button), one at a time; disabled datasources are not probed and show `—`.
- The interval is set on the settings page (0 or 10-86400 seconds; `0` disables the checks) and takes effect within about 15 seconds without a restart. `GATEWAY_DATASOURCE_HEALTH_INTERVAL_SECONDS` (default 60) is only the bootstrap default — once saved from the page, the DB value wins.
- The datasources page shows each enabled datasource's health as an icon — a green check when healthy, a red exclamation when unhealthy, a grey question mark when not yet checked; hovering reveals the check time and latency, plus the concrete error on failure.
- **Informational only**: the result never disables a datasource, changes policy or gates queries. A flapping upstream cannot take the datasource out of service; query failures are still reported per call as before.
- The latest result is in-memory, so a restart starts from "not checked" until the first round completes (immediately at startup).
- Every actual change of the interval is audited as `setting_change` (`old ⇒ new`); saving an identical value writes nothing.

## 5.6 AI audit reports (v1.10)

- **Configuration**: the "AI audit reports" card on the settings page takes an OpenAI-compatible endpoint (base URL, model, API key; `/chat/completions` is appended automatically). Once enabled, set a 5-field cron expression (minute hour day month weekday, Asia/Shanghai, e.g. `0 9 * * *` for 09:00 daily) and a lookback window (1-720 hours, default 24). The API key is encrypted with a purpose-derived subkey and stored in the database; the page only shows "configured / not configured", and plaintext never appears in logs or audits. Scheduled generation cannot be enabled until the URL, model and API key are all present.
- **Editable prompt**: the system prompt is edited in the same card; blank restores the built-in default, up to 4,000 characters. "Show the built-in default prompt" expands the default in the current UI language (Chinese or English) for copying. The built-in default switches language automatically: **manual reports** use the UI language at trigger time, **scheduled reports** use the UI language of the last save of this card (the effective language is shown under the card), and the user message plus statistics digest follow the same language. **A custom prompt overrides both built-in versions and ignores the language switch.** The statistics digest in the user message is always injected by the system, so a custom prompt cannot change the data scope. Prompt changes are audited as a `setting_change` with a length summary ("default / custom (N chars)"), never the full text.
- **Manual trigger**: the AI reports page generates a report on demand for a chosen window (up to 31 days; blank uses the lookback window). Generation runs as a background task; the detail page refreshes every 4 seconds for up to 30 minutes and displays any failure reason. A background check runs every minute and marks runs older than 30 minutes as failed, including runs interrupted by restarts. The report is rendered as Markdown (server-side, raw HTML escaped), and the raw Markdown remains downloadable.
- **Report content**: aggregates from the audit log (totals, status/event/tool distribution, top users and datasources, denial reasons, authentication failures, off-hours activity), plus statement types and touched tables parsed locally. The digest highlights:
  - bulk exports: a single `mysql_export` that completed or was interrupted at ≥ 10,000 rows;
  - dangerous statements: `DROP`, `TRUNCATE`, `ALTER`, `CREATE`, `RENAME`, `GRANT`, `REVOKE`;
  - bulk writes: `UPDATE/DELETE` affecting ≥ 1,000 rows;
  - sensitive-table access: SQL touching tables registered in the masking rules (matched locally).
  The gateway scans candidates across the full window in batches and parses up to 2,000 characters per SQL statement. Each risk category includes up to 20 examples. Counts cover all matching records.
  **Raw SQL and database exception text stay out of the model prompt.** The digest includes aggregates and risk-event metadata such as account, time, datasource/database, statement type and row counts. Only known denial codes are included. Other reasons appear as `UNKNOWN`.
- **Reliability**: a scheduled run writes a unique `slot_key` into `ai_report`, so with several replicas only one instance generates per slot; a new slot is skipped while the previous scheduled report is still running; runs stuck in "generating" for more than 30 minutes after a restart are marked failed so they cannot block later triggers forever. Slots missed while the process was down are not backfilled; the report language follows the effective prompt (the built-in defaults switch as described above, while a custom prompt decides its own language).
- **Auditing**: every generation (scheduled or manual) writes one `event_type=ai_report` audit row (success/failure, duration, requester); configuration changes write one `setting_change` row per key, and the API key only records masked diffs such as "configured ⇒ not configured".

## 5.7 Admin accounts and roles (RBAC, v0.1.0)

Permission boundaries for the three roles (enforced both in the UI and server-side on every `/admin` request; new unclassified non-GET paths default to `super_admin` only):

| Capability | `super_admin` | `operator` | `auditor` |
|---|---|---|---|
| Dashboard, lists (datasources/tokens/credentials/short credentials), audit search & detail, report list/detail/download | Yes | Yes | Yes (read-only) |
| Create/edit/delete/test/enable/disable datasources, database policies and masking rules | Yes | Yes | Denied |
| Create/edit scope/change policy/enable/disable/delete tokens | Yes (including `allow_unmasked_export`) | Yes (cannot change `allow_unmasked_export`) | Denied |
| Issue/renew/rebind IP/revoke export credentials, revoke short credentials | Yes (including plaintext `unmask`) | Yes (no plaintext `unmask` checkbox) | Denied (also denied credential issue & one-time secret pages) |
| Trigger AI report manually | Yes | Yes | Denied |
| Change own password, bind/unbind own TOTP, view/revoke own trusted devices | Yes | Yes | Yes |
| `/admin/admins` account management, global settings (retention, health interval, allowlists, AI report settings), manual audit cleanup | Yes | Denied (403) | Denied (403) |

- **Account safeguards**: there is no delete button — hard-deleting an admin would cascade-delete their `admin_login_event` rows via foreign key. Use "disable" instead. Role changes, password resets and enable/disable changes bump `session_version`, immediately invalidating every existing session cookie (401 on next request); password resets and disabling also revoke trusted devices. To prevent lockout you cannot change your own role or disable yourself here, nor disable/demote the last enabled `super_admin`.
- **Plaintext export restriction**: both token-level `allow_unmasked_export` and the credential issue form's `unmask` checkbox are restricted to `super_admin`. When an operator edits a token's actor policy, any existing plaintext-export flag is preserved (hiding the checkbox never clears it). The existing `GATEWAY_ALLOW_UNMASKED_EXPORT` plus token flag checks on the MCP side are unchanged.
- **Upgrade compatibility**: admins existing before 0.1.0 default to `super_admin`, so existing logins and automation keep working. Create separate `operator` and `auditor` accounts for the team instead of sharing the super-admin login.
- **Auditing**: account creation, role change, password reset, enable/disable (`tool` = `admin_create` / `admin_role` / `admin_password` / `admin_enable` / `admin_disable`) and RBAC denials (`tool=rbac_denied`) are written as `event_type=admin_account` audit rows.

## 5.8 Datasource upstream TLS (v0.1.0)

The datasource create/edit form provides "Upstream TLS mode" and "Custom CA certificate (PEM, optional)". They govern **every gateway-to-database connection path**: the MCP execution pool, the upstream pool used by the MySQL export proxy, connection tests, periodic health checks and "Load databases" probes.

| `tls_mode` | Behavior | Typical use |
|---|---|---|
| `disable` (default) | Never request TLS (preserves 0.0.1 behavior) | Loopback or fully isolated trusted networks |
| `preferred` | Use TLS when the server advertises SSL, otherwise fall back to plaintext | Transitioning legacy instances that do not enable SSL yet |
| `require` | Require TLS encryption without verifying the certificate chain | Prevent passive sniffing across subnets with self-signed/no internal CA |
| `verify_ca` | Require TLS and verify the server certificate chain (custom `tls_ca` if set, otherwise system roots) | Internal CA or pinned root CA where hostname does not match SAN/CN |
| `verify_identity` | `verify_ca` plus hostname verification against certificate SAN/CN | Cloud endpoints by DNS name (e.g. RDS/Aurora/TiDB Cloud) and highest-assurance internal links |

- **No silent plaintext fallback**: `aiomysql` continues in plaintext even when given an `SSLContext` if the server handshake does not advertise SSL. Strict modes (`require`, `verify_ca`, `verify_identity`) check actual driver TLS state on every pool checkout and after opening test/probe connections — refusing the session before `SELECT 1` runs, never sending SQL over plaintext first.
- **Validation rules**: a custom `tls_ca` is accepted only with `verify_ca` or `verify_identity` (entering one in other modes fails validation so you never assume verification that is off); minimum TLS version is 1.2; PEM text is parsed before saving. TLS settings participate in pool signatures, so saving rebuilds old pools with the new TLS parameters.
- **Scope boundary**: upstream TLS protects the "gateway → business database" leg only. Browser/MCP traffic to the gateway still needs HTTPS terminated at a reverse proxy (with `GATEWAY_COOKIE_SECURE=true`), and client-to-gateway traffic on `:3307` still has no TLS — bind it to a private NIC behind an allowlist.
