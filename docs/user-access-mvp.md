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
