"""Evaluate a draft MCP scope without executing SQL or creating a query audit."""

from sqlglot import exp

from app.i18n import t
from app.masking import engine as masking
from app.masking.rules import STRATEGY_OFF
from app.policy import scope as scope_policy
from app.query import pipeline
from app.tokens.scope import TokenScope

MAX_PREVIEW_COLUMNS = 4096


async def _output_names(ast, engine, database: str) -> list[str] | None:
    """Only expand a remaining star when a single physical source defines its order."""
    if not isinstance(ast, (exp.Select, exp.Union)):
        return []
    stars = [item for item in ast.selects if item.is_star]
    names = ()
    if stars:
        source = ast.args.get("from_")
        table = source.this if source else None
        if (
            not isinstance(table, exp.Table)
            or not isinstance(table.this, exp.Identifier)
            or ast.args.get("joins")
            or ast.args.get("with_")
            or any(item.table and item.table != table.alias_or_name for item in stars if isinstance(item, exp.Column))
        ):
            return None
        db = table.db or database
        metadata = await scope_policy.load_columns(engine, {(db, table.name)}, visible_only=True)
        names = metadata.get((db.lower(), table.name.lower()))
        if not names or len(names) * len(stars) + len(ast.selects) - len(stars) > MAX_PREVIEW_COLUMNS:
            return None
    outputs = []
    for item in ast.selects:
        if item.is_star:
            outputs.extend(names)
        else:
            outputs.append(item.alias or (item.name if isinstance(item, exp.Column) else ""))
    return outputs


async def simulate(services, datasource, scope: TokenScope, database: str, sql: str) -> dict:
    database = database.strip() or datasource.default_database
    try:
        pipeline.check_datasource(datasource, scope)
        exposed, decision = await pipeline.check_sql_policy(
            services, datasource, scope, database, sql, channel="mcp", force_read_only=False,
        )
        engine = await services.pool.get(datasource)
        rewritten = await scope_policy.enforce(
            decision.ast, scope, datasource.id, database, engine,
            exposed_databases=exposed, datasource_name=datasource.name,
        )
        plan = masking.build_plan(
            decision.ast, datasource.id, database, await services.masking.list_rules(datasource.id),
        )
    except (pipeline.GatewayError, scope_policy.ScopeViolation) as exc:
        return {"allowed": False, "code": exc.code, "message": exc.message}
    except masking.MaskingPlanUnresolved:
        return {
            "allowed": False,
            "code": scope_policy.FIELD_SCOPE_CHECK_FAILED,
            "message": t("scope.mask_unresolved"),
        }

    names = await _output_names(decision.ast, engine, database)
    masked = []
    if names:
        for index, rule in enumerate(masking.column_rules(plan, names)):
            if rule and rule.strategy != STRATEGY_OFF:
                masked.append({"position": index + 1, "name": names[index], "strategy": rule.strategy})
    return {
        "allowed": True,
        "rewritten": rewritten,
        "masked": masked,
        "masking_complete": names is not None,
    }
