# User access and approval MVP

Decision: evolve the existing permission engine rather than replace it. Ordinary
users have a real account distinct from admin identities and legacy token labels.
Administrators create accounts and explicitly publish a safe requestable catalog;
users request a bounded read-only permission template with a purpose and lifetime.
Approval creates a time-limited grant, from which the account can issue or revoke
its personal MCP token. The existing administrator-issued tokens remain supported.

The portal must not expose source connection details or internal remarks, and
a newly issued user token never receives a write, exchange, SQL export credential
or unmasked export capability. The current user, grant, token and source identity
are checked at authentication. Revocation prevents subsequent authenticated
requests; it cannot magically cancel a database statement already dispatched.
Do not claim that an unintegrated concurrent cross-source query feature has been
verified. That feature needs grant revalidation before each batch when integrated.

Legacy token labels are not account identifiers; do not automatically link same-name
tokens. The additive 025 migration uses the model-based schema path for SQLite
and PostgreSQL, and SQL migration for MySQL. Existing catalog items are hidden
until an administrator enables discovery. Do not expose the portal publicly before
configuration and security acceptance. Rolling back to a binary that does not
recognize the new token binding requires first disabling all user-bound tokens and
confirming no old instance can authenticate them. No production migration is
performed by this candidate; validate upgrades on representative isolated databases.

See [Chinese product and architecture decision](user-access-mvp.zh-CN.md)
for scope, alternatives and acceptance matrix.

## Product requirements and decisions

1. A super administrator opens **User access** at `/admin/access`, creates an account and delivers the temporary password through a secure channel. Users follow **Ordinary user portal** on the sign-in page or visit `/portal`. First sign-in requires a different password and another login. Passwords require at least 12 characters, up to 72 UTF-8 bytes. Public registration is out of scope.
2. Enter a public name and summary, then explicitly enable discovery. Use one line per table, such as `Order totals | sales | orders | id, amount`. Repeat a label to group tables. Different labels can expose different subsets of one table. Three-field lines without labels or complete TokenScope JSON publish a single choice. Blank columns mean the entire table including future columns. Prefer explicit columns. Empty scopes, whole databases and wildcards are blocked. Review public labels, descriptions and decision reasons for accidental disclosures.
3. The user chooses one option, supplies a purpose and requests 1–30 days. The browser identifies the scope by source ID, revision and option index. The server resolves it under lock. Only one pending request per user, source and revision is allowed. Editing a catalog invalidates prior pending requests, which may still be rejected. Hiding a listing blocks new approvals. Revoke existing grants separately.
4. Only a currently enabled super administrator can approve. Review the original scope, optionally remove tables, narrow columns or shorten the term. Time starts at approval. The conditional decision update, unique grant and audit commit together. Repeat decisions return a form error and create no additional grant. Rejection issues nothing. Each grant supports one active token. The issuing response displays the secret once. Revoke and reissue if lost. The portal indicates when an approval narrowed the scope or duration, with counts of approved tables and selected columns (no physical names) and the administrator's public decision note.
5. Sign-out invalidates all portal sessions for that user and leaves MCP tokens alone. Admin password reset invalidates sessions and tokens. After changing the password, the user may reissue against an unexpired grant. Disabling also rejects pending requests and revokes grants. Re-enabling does not restore them. Source changes or deletion invalidate snapshots. Personal bindings are read-only in legacy token management. Admins revoke from the grant page. Ordinary identities inherit no same-name legacy or administrator privileges.

## Enforcement and operations

Portal cookies have separate key derivation, purpose, audience and path, with HttpOnly and SameSite Strict. The login form lasts ten minutes and a session lasts eight hours. Five failures within a fixed 300-second window lock a username, IP or pair for 300 seconds per process. Multi-worker deployments need shared throttling. Security events record login success/denial/lock, password verification failures and forbidden access; the audit contains only fixed event codes, verified actor IDs (no guessed usernames) and normalized trusted-proxy-aware client IPs. Denied security events have a fixed per-process budget of 100 writes per category per minute and one overflow marker. Verified sign-ins have a separate limit of 20 attempts per account and 10 per account/source IP each minute; the map expires each minute and tracks only verified administrator-created accounts and at most 20 source entries per account, so an individual user cannot exhaust others' login audit budget. A sign-in is not successful if its audit cannot be recorded; denied overflow remains denied. Successful lifecycle writes and their audit rows remain atomic. Check HTTPS, secure cookies and trusted proxies before rollout.

New personal tokens start with `gw_p.` and fail closed if the binding disappears. Authentication and dispatch recheck the account, original decision, grant, lifetime, token, source digest and database exposure. Portal pages omit physical scope. Authorized MCP tools use the granted source, database, table and column identifiers. Internal notes, table and column comments and connection secrets are excluded. Personal SQL is limited to SELECT / UNION. Use scoped metadata tools instead of raw DESCRIBE. Session variables, certain identity functions and functions unknown to the parser are blocked. Use least-privileged upstream accounts. Personal tokens explicitly cannot use `join_query`, even if a route is configured. The integrated cross-instance feature remains available only to administrator-issued route-bound tokens and their eligible short credentials. Dispatch checks and upstream execution do not share a transaction, so in-flight statements may finish.

Migration 025 adds five tables. SQLite and PostgreSQL use additive ORM updates. MySQL replays idempotent SQL. Back up and isolate older instances before upgrading. Before rollback disable every personal token and verify older instances cannot accept them. The source digest changed since the experimental WIP. Republish synthetic WIP catalogs and submit fresh requests. Production rollback remains unverified.

## Isolated review

Run from the repository root with installed Python 3.12+, project dependencies and Playwright. Adjust the browser executable for the host.

```powershell
python -I -X utf8 scripts/access_qa.py unit
python -I -X utf8 scripts/access_qa.py browser --chromium "C:/Program Files/Google/Chrome/Application/chrome.exe" --screenshots "access-screenshots"
python -I -X utf8 scripts/access_qa.py sqlite
python -I -X utf8 scripts/access_qa.py mysql
python -I -X utf8 scripts/access_qa.py postgres
python -I -X utf8 scripts/access_qa.py upstream
ruff check .
git diff --check 8e7da87 HEAD
```

The runner clears inherited gateway and test variables before importing the app in a fresh temporary directory. It accepts no external database address. The unit selection is targeted. Browser coverage includes one live two-role loopback HTTP flow and two template layout checks. Only the live flow saves screenshots. Browser upstream is synthetic and executes no business query. The separate upstream suite uses an isolated local MySQL container, synthetic rows, a SQLite management store and actual portal/MCP HTTP calls. It verifies pre-approval denial, a permitted SELECT, denied column/table/write queries, revocation and unchanged upstream data. Management tests seed a legacy schema and token, upgrade repeatedly, race decisions and issuance, then test authentication and revocation. Server runs require local Docker and an existing `mysql:8.4.13` or `postgres:16.16` image. Pulling is disabled. Ports bind only to loopback. Data lives on tmpfs. Cleanup removes the exact container ID and anonymous volumes. Missing tools, images or drivers and cleanup errors do not count as passes. Check both the scenario result and zero process exit. Full regression, live upstream and rollback rehearsals remain separate gates.
