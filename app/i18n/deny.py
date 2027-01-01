"""Human-readable labels for audit deny_reason codes.

Audit rows store machine codes (for example ``TABLE_DENIED``) or, for
configuration changes, a raw diff. Known codes get a localized label while the
raw code stays available as a tooltip; anything else is shown verbatim.
"""

from __future__ import annotations

from app.i18n import get_locale

DENY_REASONS: dict[str, dict[str, str]] = {
    "ACTOR_INVALID": {"zh-CN": "终端用户身份头不合法", "en": "Invalid end-user identity header"},
    "ACTOR_MISMATCH": {"zh-CN": "终端用户身份不一致", "en": "End-user identity mismatch"},
    "ACTOR_REQUIRED": {"zh-CN": "缺少终端用户身份头", "en": "Missing end-user identity header"},
    "AUDIT_UNAVAILABLE": {"zh-CN": "审计服务不可用", "en": "Audit service unavailable"},
    "AUTH_INVALID": {"zh-CN": "认证失败", "en": "Authentication failed"},
    "CLIENT_DISCONNECTED": {"zh-CN": "客户端已断开", "en": "Client disconnected"},
    "CREDENTIAL_EXPIRED": {"zh-CN": "凭证已过期", "en": "Credential expired"},
    "CREDENTIAL_IP_MISMATCH": {"zh-CN": "凭证来源 IP 不匹配", "en": "Credential source IP mismatch"},
    "CREDENTIAL_ISSUE_DENIED": {"zh-CN": "凭证签发被拒", "en": "Credential issuance denied"},
    "CREDENTIAL_NOT_FOUND": {"zh-CN": "凭证不存在", "en": "Credential not found"},
    "CREDENTIAL_PASSWORD_INVALID": {"zh-CN": "凭证密码错误", "en": "Invalid credential password"},
    "CREDENTIAL_REVOKED": {"zh-CN": "凭证已撤销", "en": "Credential revoked"},
    "CSRF_FAILED": {"zh-CN": "CSRF 校验失败", "en": "CSRF validation failed"},
    "DATABASE_DENIED": {"zh-CN": "库不在授权范围", "en": "Database outside token scope"},
    "DATABASE_LIST_UNAVAILABLE": {"zh-CN": "无法读取库清单", "en": "Database list unavailable"},
    "DATABASE_NOT_EXPOSED": {"zh-CN": "库未暴露", "en": "Database not exposed"},
    "DATASOURCE_AMBIGUOUS": {"zh-CN": "数据源名称有歧义", "en": "Ambiguous datasource name"},
    "DATASOURCE_DENIED": {"zh-CN": "数据源不在授权范围", "en": "Datasource outside token scope"},
    "DATASOURCE_DISABLED": {"zh-CN": "数据源已停用", "en": "Datasource disabled"},
    "DATASOURCE_MISSING": {"zh-CN": "数据源缺失", "en": "Datasource missing"},
    "DATASOURCE_NOT_FOUND": {"zh-CN": "数据源不存在", "en": "Datasource not found"},
    "DB_ERROR": {"zh-CN": "数据库错误", "en": "Database error"},
    "DB_UNAVAILABLE": {"zh-CN": "数据库不可用", "en": "Database unavailable"},
    "DDL_BLOCKED": {"zh-CN": "禁止执行 DDL", "en": "DDL statements are blocked"},
    "EMPTY_SQL": {"zh-CN": "空 SQL", "en": "Empty SQL"},
    "EXCHANGE_INVALID": {"zh-CN": "交换请求不合法", "en": "Invalid exchange request"},
    "EXCHANGE_ONLY": {"zh-CN": "仅支持交换型 Token", "en": "Exchange tokens only"},
    "EXCHANGE_TOKEN_REQUIRED": {"zh-CN": "需要交换型 Token", "en": "Exchange token required"},
    "EXPORT_BUSY": {"zh-CN": "导出通道繁忙", "en": "Export channel busy"},
    "EXPORT_CONCURRENCY_LIMIT": {"zh-CN": "导出并发超限", "en": "Export concurrency limit reached"},
    "EXPORT_ROW_LIMIT": {"zh-CN": "导出行数超限", "en": "Export row limit reached"},
    "EXPORT_TIME_LIMIT": {"zh-CN": "导出时间超限", "en": "Export time limit reached"},
    "EXPORT_UNAVAILABLE": {"zh-CN": "导出通道不可用", "en": "Export channel unavailable"},
    "FIELDS_REQUIRED": {"zh-CN": "未选择字段", "en": "No columns selected"},
    "FIELD_AMBIGUOUS": {"zh-CN": "字段引用有歧义", "en": "Ambiguous column reference"},
    "FIELD_DENIED": {"zh-CN": "字段不在授权范围", "en": "Column outside token scope"},
    "FIELD_SCOPE_CHECK_FAILED": {"zh-CN": "字段授权校验失败", "en": "Column scope check failed"},
    "INTERNAL_ERROR": {"zh-CN": "网关内部错误", "en": "Gateway internal error"},
    "INVALID_ARGUMENT": {"zh-CN": "参数不正确", "en": "Invalid argument"},
    "INVALID_CREDENTIALS": {"zh-CN": "用户名或密码错误", "en": "Incorrect username or password"},
    "IP_NOT_ALLOWED": {"zh-CN": "来源 IP 不在白名单", "en": "Source IP not in allowlist"},
    "KILL_DENIED": {"zh-CN": "禁止终止会话", "en": "KILL is blocked"},
    "LOCKED_OUT": {"zh-CN": "登录已锁定", "en": "Locked out"},
    "LOCKING_READ": {"zh-CN": "禁止锁定读", "en": "Locking reads are blocked"},
    "METADATA_UNAVAILABLE": {"zh-CN": "元数据不可用", "en": "Metadata unavailable"},
    "MFA_INVALID": {"zh-CN": "二次验证失败", "en": "Second factor failed"},
    "MFA_UNBOUND_DEVICE_CHANGE": {"zh-CN": "新设备登录（未绑定 MFA）", "en": "New-device sign-in without MFA"},
    "MULTI_STATEMENT": {"zh-CN": "不允许多条语句", "en": "Multiple statements are not allowed"},
    "NOT_FOUND": {"zh-CN": "资源不存在", "en": "Not found"},
    "NO_DATABASE_SELECTED": {"zh-CN": "未指定数据库", "en": "No database selected"},
    "NO_WHERE": {"zh-CN": "写操作缺少 WHERE 条件", "en": "Write without a WHERE clause"},
    "PARENT_TOKEN_DISABLED": {"zh-CN": "所属 Token 已停用", "en": "Parent token disabled"},
    "QUERY_TIMEOUT": {"zh-CN": "查询超时", "en": "Query timed out"},
    "RATE_LIMITED": {"zh-CN": "触发限流", "en": "Rate limited"},
    "ROW_LIMIT_EXCEEDED": {"zh-CN": "返回行数超限", "en": "Row limit exceeded"},
    "SHORT_CREDENTIAL_EXPIRED": {"zh-CN": "短期凭证已过期", "en": "Short-lived credential expired"},
    "SHORT_CREDENTIAL_IP_MISMATCH": {"zh-CN": "短期凭证来源 IP 不匹配", "en": "Short-lived credential IP mismatch"},
    "SHORT_CREDENTIAL_REVOKED": {"zh-CN": "短期凭证已撤销", "en": "Short-lived credential revoked"},
    "SQL_PARSE_ERROR": {"zh-CN": "SQL 解析失败", "en": "SQL parse failed"},
    "TABLE_DENIED": {"zh-CN": "表不在授权范围", "en": "Table outside token scope"},
    "TIME_LIMIT_EXCEEDED": {"zh-CN": "执行超时", "en": "Time limit exceeded"},
    "TOKEN_DISABLED": {"zh-CN": "Token 已停用", "en": "Token disabled"},
    "TOO_MANY_CONCURRENT": {"zh-CN": "并发请求超限", "en": "Too many concurrent requests"},
    "UNAUTHORIZED": {"zh-CN": "未登录或会话已过期", "en": "Not signed in or session expired"},
    "UNMASKED_EXPORT_DENIED": {"zh-CN": "非脱敏导出被拒", "en": "Plaintext export denied"},
    "UNSUPPORTED_STATEMENT": {"zh-CN": "不支持的语句类型", "en": "Unsupported statement"},
    "WRITE_LIMIT_EXCEEDED": {"zh-CN": "写入行数超限", "en": "Write row limit exceeded"},
    "WRITE_ON_READONLY": {"zh-CN": "只读库禁止写入", "en": "Write blocked on a read-only database"},
    "INTO_OUTFILE": {"zh-CN": "禁止导出到文件", "en": "SELECT INTO OUTFILE is blocked"},
    "JOIN_ROUTE_DENIED": {"zh-CN": "关联路由未许可", "en": "Join route not permitted"},
    "JOIN_ACCESS_CHANGED": {"zh-CN": "执行中权限或配置发生变化", "en": "Access or configuration changed during execution"},
    "JOIN_KEY_UNSUPPORTED": {"zh-CN": "关联键不受支持", "en": "Unsupported join key"},
    "JOIN_MASKED_PREDICATE": {"zh-CN": "不可按脱敏列筛选或排序", "en": "Masked filter or sort column"},
    "JOIN_RESULT_INVALID": {"zh-CN": "关联右侧结果异常", "en": "Invalid join result"},
    "JOIN_LIMIT_EXCEEDED": {"zh-CN": "关联查询超限", "en": "Join query limit exceeded"},
}


def translate_deny_reason(value: str | None) -> str:
    if not value:
        return ""
    entry = DENY_REASONS.get(value)
    if entry is None:
        return value
    return entry.get(get_locale()) or entry.get("zh-CN") or value
