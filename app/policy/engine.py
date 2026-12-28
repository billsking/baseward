"""SQL security policy over the sqlglot AST.

Principles: default deny plus a type allowlist. Every decision is AST-based; no keyword regexes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError
from app.i18n import t

# Error codes (matching spec 6.3)
EMPTY_SQL = "EMPTY_SQL"
SQL_PARSE_ERROR = "SQL_PARSE_ERROR"
MULTI_STATEMENT = "MULTI_STATEMENT"
DDL_BLOCKED = "DDL_BLOCKED"
UNSUPPORTED_STATEMENT = "UNSUPPORTED_STATEMENT"
LOCKING_READ = "LOCKING_READ"
INTO_OUTFILE = "INTO_OUTFILE"
WRITE_ON_READONLY = "WRITE_ON_READONLY"
NO_WHERE = "NO_WHERE"

PARSE_MESSAGE_LIMIT = 200

# MySQL, MariaDB and TiDB execute the body of /*!...*/, /*M!...*/ and /*T!...*/ comments,
# but sqlglot discards them as ordinary comments; the AST would then disagree with the text we execute.
_EXECUTABLE_COMMENT = re.compile(r"/\*(?:!|[MmTt]!)")

_FORBIDDEN_NODES: tuple[tuple[type[exp.Expression], str, str], ...] = (
    (exp.Create, DDL_BLOCKED, "error.policy.ddl_blocked"),
    (exp.Alter, DDL_BLOCKED, "error.policy.ddl_blocked"),
    (exp.Drop, DDL_BLOCKED, "error.policy.ddl_blocked"),
    (exp.TruncateTable, DDL_BLOCKED, "error.policy.ddl_blocked"),
    (exp.Command, UNSUPPORTED_STATEMENT, "error.policy.unsupported_statement"),
    (exp.Into, INTO_OUTFILE, "error.policy.into_outfile"),
    (exp.Lock, LOCKING_READ, "error.policy.locking_read"),
)


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    code: str
    message: str
    statement_type: str | None = None
    is_write: bool = False
    ast: exp.Expression | None = None
    database: str | None = None


def _deny(
    code: str,
    message: str,
    statement_type: str | None = None,
    database: str | None = None,
) -> PolicyDecision:
    return PolicyDecision(
        allowed=False,
        code=code,
        message=message,
        statement_type=statement_type,
        database=database,
    )


def _reparse_replace(stmt: exp.Expression) -> tuple[exp.Expression | None, str | None]:
    """Re-parse a REPLACE that degraded into a sqlglot Command as a controlled INSERT.

    Return (statement, failure reason). A non-empty reason means reject.
    """
    expression = stmt.args.get("expression")
    if not isinstance(expression, exp.Literal) or not isinstance(expression.this, str):
        return None, t("error.policy.replace_reparse_failed")
    tail = expression.this.strip()
    if not tail or ";" in tail:
        return None, t("error.policy.replace_semicolon")
    try:
        reparsed = sqlglot.parse_one("INSERT " + tail, read="mysql")
    except ParseError:
        return None, t("error.policy.replace_reparse_failed")
    if not isinstance(reparsed, exp.Insert):
        return None, t("error.policy.replace_reparse_failed")
    return reparsed, None


def _write_target_databases(stmt: exp.Expression, default_database: str) -> list[str]:
    """Collect write-target databases in AST order, deduplicated, preserving order.

    Insert counts only the written table; UPDATE and ordinary DELETE conservatively
    include every joined target. DELETE USING resolves named targets against the
    actual table sources, leaving read-only sources that are only joined out of the set.
    """
    ordered: list[str] = []
    seen: set[str] = set()

    def add(table: exp.Table) -> None:
        database = table.db or default_database
        if database not in seen:
            seen.add(database)
            ordered.append(database)

    for node in stmt.walk():
        if isinstance(node, exp.Insert):
            target = node.this
            if isinstance(target, exp.Schema):
                target = target.this
            if isinstance(target, exp.Table):
                add(target)
        elif isinstance(node, exp.Delete) and node.args.get("using"):
            using = node.args["using"]
            sources = [
                table
                for root in (using if isinstance(using, list) else [using])
                for table in root.find_all(exp.Table)
                if isinstance(table.this, exp.Identifier)
                and table.find_ancestor(exp.Select) is None
            ]
            targets = list(node.this.find_all(exp.Table))
            for target in targets:
                matches = [
                    table for table in sources
                    if table.alias_or_name.lower() == target.name.lower()
                    and (not target.db or target.db == (table.db or default_database))
                ]
                if len(matches) != 1:
                    raise ValueError("DELETE target cannot be resolved uniquely")
                add(matches[0])
        elif isinstance(node, (exp.Update, exp.Delete)):
            if isinstance(node.this, exp.Table):
                for table in node.this.find_all(exp.Table):
                    add(table)

    if ordered:
        return ordered

    # The target cannot be parsed into a physical table (malformed): fall back to every database appearing in the statement.
    for table in stmt.find_all(exp.Table):
        add(table)
    return ordered


def evaluate(
    sql: str,
    *,
    default_database: str,
    read_only_for: Callable[[str], bool],
) -> PolicyDecision:
    """Decide whether a SQL statement may run; write permission is decided per write-target database."""
    if not sql or not sql.strip():
        return _deny(EMPTY_SQL, t("error.policy.empty_sql"))

    if _EXECUTABLE_COMMENT.search(sql):
        return _deny(UNSUPPORTED_STATEMENT, t("error.policy.executable_comment"))

    try:
        statements = [stmt for stmt in sqlglot.parse(sql, read="mysql") if stmt is not None]
    except ParseError as exc:
        message = str(exc)[:PARSE_MESSAGE_LIMIT]
        return _deny(SQL_PARSE_ERROR, t("error.policy.sql_parse_failed", detail=message))

    if len(statements) != 1:
        return _deny(MULTI_STATEMENT, t("error.policy.multi_statement"))

    stmt = statements[0]
    statement_type = type(stmt).__name__

    if isinstance(stmt, exp.Command) and str(stmt.args.get("this", "")).upper() == "REPLACE":
        reparsed, failure = _reparse_replace(stmt)
        if failure or reparsed is None:
            return _deny(UNSUPPORTED_STATEMENT, failure or t("error.policy.replace_reparse_failed"), "REPLACE")
        stmt = reparsed
        statement_type = "REPLACE"

    for node in stmt.walk():
        for node_type, code, message_key in _FORBIDDEN_NODES:
            if isinstance(node, node_type):
                return _deny(code, t(message_key), statement_type)

    is_read = isinstance(stmt, (exp.Select, exp.Union))
    is_describe_table = isinstance(stmt, exp.Describe) and isinstance(stmt.args.get("this"), exp.Table)
    is_write = isinstance(stmt, (exp.Insert, exp.Update, exp.Delete))

    if not (is_read or is_describe_table or is_write):
        return _deny(UNSUPPORTED_STATEMENT, t("error.policy.unsupported_statement"), statement_type)

    if is_read:
        if stmt.args.get("locks"):
            return _deny(LOCKING_READ, t("error.policy.locking_read"), statement_type)
        if stmt.args.get("into"):
            return _deny(INTO_OUTFILE, t("error.policy.into_outfile"), statement_type)
        return PolicyDecision(
            allowed=True,
            code="",
            message="",
            statement_type=statement_type,
            is_write=False,
            ast=stmt,
        )

    if is_describe_table:
        return PolicyDecision(
            allowed=True,
            code="",
            message="",
            statement_type=statement_type,
            is_write=False,
            ast=stmt,
        )

    try:
        write_databases = _write_target_databases(stmt, default_database)
    except ValueError:
        return _deny(UNSUPPORTED_STATEMENT, "DELETE target cannot be resolved uniquely", statement_type)
    for database in write_databases:
        if read_only_for(database):
            return _deny(
                WRITE_ON_READONLY,
                t("error.policy.write_on_readonly_db", database=database),
                statement_type,
                database,
            )
    if isinstance(stmt, (exp.Update, exp.Delete)):
        where = stmt.args.get("where")
        if where is None:
            return _deny(NO_WHERE, t("error.policy.no_where"), statement_type)
        if not where.find(exp.Column):
            # WHERE 1=1 / WHERE TRUE and similar constant predicates cannot limit the write.
            return _deny(
                NO_WHERE,
                t("error.policy.no_where_const"),
                statement_type,
            )
    return PolicyDecision(
        allowed=True,
        code="",
        message="",
        statement_type=statement_type,
        is_write=True,
        ast=stmt,
    )
