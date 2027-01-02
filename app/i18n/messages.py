"""Admin UI and service message catalog (Chinese source, English translation)."""

from __future__ import annotations

MESSAGES: dict[str, dict[str, str]] = {
    # Shared
    "common.save": {"zh-CN": "保存", "en": "Save"},
    "common.cancel": {"zh-CN": "取消", "en": "Cancel"},
    "common.create": {"zh-CN": "创建", "en": "Create"},
    "common.delete": {"zh-CN": "删除", "en": "Delete"},
    "common.copy": {"zh-CN": "复制", "en": "Copy"},
    "common.details": {"zh-CN": "详情", "en": "Details"},
    "common.all": {"zh-CN": "全部", "en": "All"},
    "common.select_all": {"zh-CN": "全选", "en": "Select all"},
    "common.clear": {"zh-CN": "清空", "en": "Clear"},
    "common.readonly": {"zh-CN": "只读", "en": "Read-only"},
    "common.writable": {"zh-CN": "可写", "en": "Writable"},
    "common.enabled": {"zh-CN": "启用", "en": "Enabled"},
    "common.disabled": {"zh-CN": "停用", "en": "Disabled"},
    "common.back_to_list": {"zh-CN": "返回列表", "en": "Back to list"},
    "common.prev": {"zh-CN": "上一页", "en": "Previous"},
    "common.next": {"zh-CN": "下一页", "en": "Next"},
    "common.page_of": {"zh-CN": "第 {page} / {pages} 页", "en": "Page {page} of {pages}"},
    "common.total": {"zh-CN": "共 {n} 条", "en": "{n} total"},
    "common.parenthesized": {"zh-CN": "（{text}）", "en": " ({text})"},
    "common.list_separator": {"zh-CN": "、", "en": ", "},
    "common.time": {"zh-CN": "时间", "en": "Time"},
    "common.user": {"zh-CN": "用户", "en": "User"},
    "common.datasource": {"zh-CN": "数据源", "en": "Datasource"},
    "common.database": {"zh-CN": "库", "en": "Database"},
    "common.tool": {"zh-CN": "工具", "en": "Tool"},
    "common.status": {"zh-CN": "状态", "en": "Status"},
    "common.duration": {"zh-CN": "耗时", "en": "Duration"},
    "common.actions": {"zh-CN": "操作", "en": "Actions"},
    # MCP SQL execution guardrails
    "mcp.query_timeout": {
        "zh-CN": "查询执行超过 {seconds:g} 秒，已被取消",
        "en": "The query exceeded {seconds:g}s and was cancelled",
    },
    "mcp.write_limit_exceeded": {
        "zh-CN": "写操作影响 {rows} 行，超过上限 {limit} 行，事务已回滚",
        "en": "The write affected {rows} rows, exceeding the {limit}-row limit; the transaction was rolled back",
    },
    # Shell
    "app.title": {"zh-CN": "BaseWard", "en": "BaseWard"},
    "nav.dashboard": {"zh-CN": "仪表盘", "en": "Dashboard"},
    "nav.datasources": {"zh-CN": "数据源", "en": "Datasources"},
    "nav.tokens": {"zh-CN": "Token", "en": "Tokens"},
    "nav.credentials": {"zh-CN": "凭证", "en": "Credentials"},
    "nav.short_credentials": {"zh-CN": "短期凭证", "en": "Short credentials"},
    "nav.audit": {"zh-CN": "审计", "en": "Audit"},
    "nav.reports": {"zh-CN": "AI 报告", "en": "AI reports"},
    "nav.settings": {"zh-CN": "设置", "en": "Settings"},
    "nav.logout": {"zh-CN": "退出", "en": "Sign out"},
    "nav.language": {"zh-CN": "语言", "en": "Language"},
    "nav.group_overview": {"zh-CN": "概览", "en": "Overview"},
    "nav.group_access": {"zh-CN": "接入与授权", "en": "Access & grants"},
    "nav.group_security": {"zh-CN": "审计与风险", "en": "Audit & risk"},
    "nav.group_system": {"zh-CN": "系统管理", "en": "System"},
    "nav.menu": {"zh-CN": "菜单", "en": "Menu"},
    "nav.skip": {"zh-CN": "跳至主要内容", "en": "Skip to main content"},
    "nav.main_label": {"zh-CN": "管理导航", "en": "Admin navigation"},
    "shell.posture": {"zh-CN": "默认拒绝 · 审计留痕", "en": "Default deny · Audit trail"},
    "shell.console": {"zh-CN": "管理控制台", "en": "Admin console"},
    "login.console_title": {"zh-CN": "登录管理控制台", "en": "Sign in to your console"},
    "login.hero_title": {"zh-CN": "AI 与数据之间的守门人", "en": "The warden between AI and your data"},
    "login.hero_desc": {
        "zh-CN": "在 Agent 与数据库之间执行最小权限、默认拒绝与全链路审计。",
        "en": "Enforce least privilege, default-deny policy and end-to-end audit between agents and databases.",
    },
    "guardrail.scope_title": {"zh-CN": "四级权限收敛", "en": "Four-level scope"},
    "guardrail.scope_desc": {"zh-CN": "按数据源、库、表、字段收敛访问。", "en": "Narrow access by datasource, database, table and column."},
    "guardrail.deny_title": {"zh-CN": "默认拒绝策略", "en": "Default-deny policy"},
    "guardrail.deny_desc": {"zh-CN": "基于 SQL AST 判定，仅显式授权可写。", "en": "AST-based checks; writes require explicit grants."},
    "guardrail.audit_title": {"zh-CN": "审计失败即阻断", "en": "Fail-closed audit"},
    "guardrail.audit_desc": {"zh-CN": "审计不可用时拒绝执行，不留盲区。", "en": "Queries stop when audit cannot be written."},
    "dashboard.overview_title": {"zh-CN": "今日网关态势", "en": "Today's gateway posture"},
    "dashboard.shortcuts": {"zh-CN": "常用处置入口", "en": "Quick actions"},
    "dashboard.guardrails": {"zh-CN": "防护边界", "en": "Guardrails"},
    "dashboard.caller_source": {"zh-CN": "用户与数据源", "en": "User & datasource"},
    "dashboard.policy_shortcut": {"zh-CN": "数据源与策略", "en": "Datasources & policy"},
    "dashboard.policy_hint": {"zh-CN": "读写策略与字段脱敏", "en": "Read/write policy and masking"},
    "dashboard.token_hint": {"zh-CN": "令牌状态与授权范围", "en": "Token status and scope"},
    "dashboard.credential_hint": {"zh-CN": "导出凭证与有效状态", "en": "Export credentials and status"},
    "dashboard.audit_hint": {"zh-CN": "调用明细与拒绝原因", "en": "Call details and deny reasons"},
    "settings.toc": {"zh-CN": "设置目录", "en": "Settings sections"},
    "settings.toc_allowlist": {"zh-CN": "来源访问控制", "en": "Source access"},
    "settings.group_account": {"zh-CN": "账号安全", "en": "Account security"},
    "settings.group_gateway": {"zh-CN": "网关与审计", "en": "Gateway & audit"},
    "audit.quick_filter": {"zh-CN": "按状态快速筛选", "en": "Quick status filters"},
    "footer.text": {
        "zh-CN": "BaseWard · AI 与数据之间的守门人",
        "en": "BaseWard · The warden between AI and your data",
    },
    # Login
    "login.hint": {"zh-CN": "请使用管理员账号登录", "en": "Sign in with an administrator account"},
    "login.username": {"zh-CN": "用户名", "en": "Username"},
    "login.password": {"zh-CN": "密码", "en": "Password"},
    "login.submit": {"zh-CN": "登录", "en": "Sign in"},
    "login.locked": {"zh-CN": "登录失败次数过多，请在 {seconds} 秒后重试", "en": "Too many failed attempts. Try again in {seconds} seconds."},
    "login.mfa_hint": {
        "zh-CN": "当前设备或 IP 与上次登录不同，请输入认证器中的 6 位验证码；也可使用一个恢复码。",
        "en": "This device or IP differs from your last sign-in. Enter the 6-digit code from your authenticator, or use a recovery code.",
    },
    "login.mfa_code": {
        "zh-CN": "验证码或恢复码",
        "en": "Verification or recovery code",
    },
    "login.mfa_submit": {"zh-CN": "验证", "en": "Verify"},
    "login.back": {"zh-CN": "使用其他账号登录", "en": "Sign in as another account"},
    # Pages
    "page.dashboard": {"zh-CN": "仪表盘", "en": "Dashboard"},
    "page.datasources": {"zh-CN": "数据源", "en": "Datasources"},
    "page.datasource_new": {"zh-CN": "新建数据源", "en": "New datasource"},
    "page.datasource_edit": {"zh-CN": "编辑数据源", "en": "Edit datasource"},
    "page.datasource_edit_named": {"zh-CN": "编辑数据源 · {name}", "en": "Edit datasource · {name}"},
    "page.policy": {"zh-CN": "策略与脱敏 · {name}", "en": "Policy and masking · {name}"},
    "page.tokens": {"zh-CN": "Token", "en": "Tokens"},
    "page.token_edit": {"zh-CN": "编辑 Token 授权", "en": "Edit token scope"},
    "page.credentials": {"zh-CN": "导出凭证", "en": "Export credentials"},
    "page.short_credentials": {"zh-CN": "短期凭证", "en": "Short-lived credentials"},
    "page.credential_new": {"zh-CN": "签发导出凭证", "en": "Issue export credential"},
    "page.credential_issued": {"zh-CN": "凭证已签发", "en": "Credential issued"},
    "page.credential_edit": {"zh-CN": "修改来源 IP", "en": "Edit source IP"},
    "page.audit": {"zh-CN": "审计日志", "en": "Audit log"},
    "page.audit_detail": {"zh-CN": "审计详情", "en": "Audit detail"},
    "page.reports": {"zh-CN": "AI 审计报告", "en": "AI audit reports"},
    "page.report_detail": {"zh-CN": "AI 审计报告详情", "en": "AI audit report"},
    "page.settings": {"zh-CN": "设置", "en": "Settings"},
    "page.mfa_setup": {"zh-CN": "绑定认证器", "en": "Bind authenticator"},
    "page.mfa_codes": {"zh-CN": "恢复码", "en": "Recovery codes"},
    # Flash messages
    "flash.datasource_created": {"zh-CN": "数据源已创建", "en": "Datasource created"},
    "flash.datasource_updated": {"zh-CN": "数据源已保存", "en": "Datasource saved"},
    "flash.datasource_deleted": {"zh-CN": "数据源已删除", "en": "Datasource deleted"},
    "flash.datasource_enabled": {"zh-CN": "数据源已启用", "en": "Datasource enabled"},
    "flash.datasource_disabled": {"zh-CN": "数据源已停用", "en": "Datasource disabled"},
    "flash.connection_ok": {"zh-CN": "连接测试成功", "en": "Connection test succeeded"},
    "flash.policy_saved": {"zh-CN": "读写策略已保存", "en": "Read/write policy saved"},
    "flash.rule_added": {"zh-CN": "脱敏规则已添加", "en": "Masking rule added"},
    "flash.rule_deleted": {"zh-CN": "脱敏规则已删除", "en": "Masking rule deleted"},
    "flash.token_created": {"zh-CN": "Token 已创建", "en": "Token created"},
    "flash.token_scope_updated": {"zh-CN": "Token 授权范围已更新", "en": "Token scope updated"},
    "flash.token_policy_updated": {"zh-CN": "Token 行为人策略已更新", "en": "Token actor policy updated"},
    "form.actor_policy": {"zh-CN": "行为人策略", "en": "Actor policy"},
    "form.actor_policy.ignore": {"zh-CN": "个人（忽略身份头）", "en": "Personal (ignore headers)"},
    "form.actor_policy.require": {"zh-CN": "代理（强制身份头）", "en": "Agent (require headers)"},
    "form.actor_policy.ignore_short": {"zh-CN": "忽略身份头", "en": "Ignore"},
    "form.actor_policy.require_short": {"zh-CN": "强制身份头", "en": "Require"},
    "form.token_kind": {"zh-CN": "令牌类型", "en": "Token kind"},
    "form.token_kind.access": {"zh-CN": "常规（可访问数据源）", "en": "Access (datasource queries)"},
    "form.token_kind.exchange": {"zh-CN": "换发（仅换短期凭证）", "en": "Exchange (mint short credentials only)"},
    "form.token_kind.access_short": {"zh-CN": "常规访问", "en": "Access"},
    "form.token_kind.exchange_short": {"zh-CN": "换发凭证", "en": "Exchange"},
    "token.exchange_hint": {
        "zh-CN": "换发型令牌只能调用 /api/exchange 换发短期凭证，不能查库、不能签发导出凭证；其授权范围即换发出的短期凭证的权限上限，行为人策略固定为 require。",
        "en": "Exchange tokens may only call /api/exchange; they cannot query data or issue export credentials. Their scope is the ceiling for every short credential they mint, and the actor policy is fixed to require.",
    },
    "short_credential.intro": {
        "zh-CN": "由换发型令牌经 /api/exchange 签发，绑定单一行为人与来源 IP，到期自动失效；此处可提前吊销。",
        "en": "Minted by exchange tokens via /api/exchange, bound to one actor and source IP, and expiring automatically; revoke early here.",
    },
    "short_credential.list_title": {"zh-CN": "短期凭证列表", "en": "Short credential list"},
    "short_credential.table.prefix": {"zh-CN": "凭证前缀", "en": "Credential prefix"},
    "short_credential.table.parent": {"zh-CN": "所属换发令牌", "en": "Parent exchange token"},
    "short_credential.confirm_revoke": {
        "zh-CN": "确认吊销该短期凭证？吊销后使用该凭证的请求立即被拒绝。",
        "en": "Revoke this short credential? Requests using it are rejected immediately.",
    },
    "short_credential.empty": {"zh-CN": "暂无短期凭证", "en": "No short credentials yet"},
    "column.actor_policy": {"zh-CN": "策略", "en": "Policy"},
    "column.actor": {"zh-CN": "行为人", "en": "Actor"},
    "token.actor_policy_hint": {
        "zh-CN": "代理型 Token 要求每次调用携带终端用户身份头（X-BaseWard-Actor-*），缺失即拒绝；个人型忽略身份头。",
        "en": "Agent tokens require end-user identity headers (X-BaseWard-Actor-*) on every call and reject missing ones; personal tokens ignore them.",
    },
    "audit.actor_title": {"zh-CN": "行为人", "en": "Actor"},
    "audit.trust.asserted": {"zh-CN": "自报", "en": "Self-asserted"},
    "flash.token_disabled": {"zh-CN": "Token 已停用", "en": "Token disabled"},
    "flash.token_enabled": {"zh-CN": "Token 已启用", "en": "Token enabled"},
    "flash.token_enable_denied": {
        "zh-CN": "无法启用：Token 已过期，或该用户已有其他启用中的 Token",
        "en": "Cannot enable: the token has expired or the user already has another enabled token",
    },
    "flash.token_deleted": {"zh-CN": "Token 已删除", "en": "Token deleted"},
    "flash.credential_revoked": {"zh-CN": "凭证已撤销", "en": "Credential revoked"},
    "flash.credential_renewed": {"zh-CN": "凭证已续期", "en": "Credential renewed"},
    "flash.credential_renew_denied": {
        "zh-CN": "仅未撤销的长期凭证可以续期",
        "en": "Only non-revoked long-term credentials can be renewed",
    },
    "flash.credential_source_ip_updated": {
        "zh-CN": "来源 IP 已更新",
        "en": "Source IP updated",
    },
    "flash.short_credential_revoked": {"zh-CN": "短期凭证已吊销", "en": "Short credential revoked"},
    "flash.password_changed": {
        "zh-CN": "密码已修改，请使用新密码重新登录",
        "en": "Password changed; sign in with the new password",
    },
    "flash.mfa_enabled": {
        "zh-CN": "认证器已绑定，请妥善保存下方的恢复码",
        "en": "Authenticator bound; store the recovery codes below",
    },
    "flash.mfa_disabled": {"zh-CN": "已关闭双因素认证", "en": "Two-factor authentication disabled"},
    "flash.mfa_recovery_regenerated": {
        "zh-CN": "恢复码已重新生成，旧恢复码全部失效",
        "en": "Recovery codes regenerated; all previous codes are now invalid",
    },
    "flash.mfa_setup_missing": {
        "zh-CN": "没有待完成的认证器绑定，请重新发起",
        "en": "No pending authenticator binding; please start again",
    },
    "flash.device_revoked": {
        "zh-CN": "已撤销该设备的信任",
        "en": "Device trust revoked",
    },
    "flash.device_revoke_missing": {
        "zh-CN": "该设备的信任已不存在或已撤销",
        "en": "That device is no longer trusted",
    },
    "flash.unbound_device_change": {
        "zh-CN": "检测到新设备或 IP 登录，当前账号尚未绑定认证器，建议尽快在设置页绑定 MFA",
        "en": "Sign-in from a new device or IP detected. This account has no authenticator yet; bind MFA on the settings page as soon as possible.",
    },
    "flash.retention_saved": {"zh-CN": "审计保留天数已保存", "en": "Audit retention saved"},
    "flash.health_saved": {
        "zh-CN": "数据源健康检查间隔已保存，稍后自动生效",
        "en": "Datasource health check interval saved; it takes effect shortly",
    },
    "flash.ai_report_saved": {"zh-CN": "AI 报告设置已保存", "en": "AI report settings saved"},
    "flash.report_started": {"zh-CN": "报告已开始生成", "en": "Report generation started"},
    "flash.allowlist_saved": {
        "zh-CN": "来源 IP 白名单已保存，立即生效",
        "en": "Source IP allowlist saved and effective immediately",
    },
    "flash.cleanup_done": {"zh-CN": "过期审计已清理", "en": "Expired audit records cleaned up"},
    "flash.connection_ok_extra": {"zh-CN": "耗时 {n} ms", "en": "took {n} ms"},
    "flash.cleanup_done_extra": {
        "zh-CN": "删除 {n} 条过期记录",
        "en": "deleted {n} expired records",
    },
    # Dashboard
    "dashboard.new_datasource": {"zh-CN": "新建数据源", "en": "New datasource"},
    "dashboard.manage_tokens": {"zh-CN": "管理 Token", "en": "Manage tokens"},
    "dashboard.stat_datasources": {"zh-CN": "数据源", "en": "Datasources"},
    "dashboard.stat_datasources_note": {"zh-CN": "启用 {n} 个", "en": "{n} enabled"},
    "dashboard.stat_tokens": {"zh-CN": "启用 Token", "en": "Enabled tokens"},
    "dashboard.stat_tokens_note": {
        "zh-CN": "每个用户最多一个启用 Token",
        "en": "One enabled token per user",
    },
    "dashboard.stat_today_calls": {"zh-CN": "今日调用", "en": "Today's calls"},
    "dashboard.stat_today_note": {
        "zh-CN": "按 Asia/Shanghai 统计",
        "en": "Counted in Asia/Shanghai",
    },
    "dashboard.stat_denied": {"zh-CN": "今日拒绝", "en": "Denied today"},
    "dashboard.stat_denied_note": {
        "zh-CN": "策略或认证拒绝",
        "en": "Policy or authentication denials",
    },
    "dashboard.recent_audit": {"zh-CN": "最近审计", "en": "Recent audit"},
    "dashboard.view_all": {"zh-CN": "查看全部", "en": "View all"},
    "dashboard.empty": {"zh-CN": "暂无审计记录", "en": "No audit records yet"},
    # Datasource list
    "datasource.new": {"zh-CN": "新建数据源", "en": "New datasource"},
    "datasource.table.name": {"zh-CN": "名称", "en": "Name"},
    "datasource.table.databases": {"zh-CN": "可访问库", "en": "Accessible databases"},
    "datasource.table.access": {"zh-CN": "读写", "en": "Access"},
    "datasource.table.health": {"zh-CN": "健康", "en": "Health"},
    "datasource.table.remark": {"zh-CN": "备注", "en": "Remark"},
    "datasource.health.healthy": {"zh-CN": "健康", "en": "Healthy"},
    "datasource.health.unhealthy": {"zh-CN": "异常", "en": "Unhealthy"},
    "datasource.health.unknown": {"zh-CN": "未检查", "en": "Not checked"},
    "datasource.health.checked": {
        "zh-CN": "检查于 {time}，耗时 {ms} ms",
        "en": "Checked {time}, {ms} ms",
    },
    "datasource.flag_default": {"zh-CN": "默认", "en": "default"},
    "datasource.flag_readonly": {"zh-CN": "只读", "en": "read-only"},
    "datasource.flag_writable": {"zh-CN": "可写", "en": "writable"},
    "datasource.summary_all_readonly": {"zh-CN": "全部只读", "en": "All read-only"},
    "datasource.summary_writable": {
        "zh-CN": "可写 {n} 个库",
        "en": "{n} writable databases",
    },
    "datasource.master_readonly": {"zh-CN": "总开关只读", "en": "Master switch: read-only"},
    "datasource.edit": {"zh-CN": "编辑", "en": "Edit"},
    "datasource.policy": {"zh-CN": "策略", "en": "Policy"},
    "datasource.test": {"zh-CN": "测试", "en": "Test"},
    "datasource.enable": {"zh-CN": "启用", "en": "Enable"},
    "datasource.disable": {"zh-CN": "停用", "en": "Disable"},
    "datasource.confirm_disable": {
        "zh-CN": "停用 {name} 后，通过该数据源的查询与导出将不可用。确认继续？",
        "en": "Disabling {name} makes its queries and exports unavailable. Continue?",
    },
    "datasource.confirm_delete": {
        "zh-CN": "确认删除数据源 {name}？其脱敏规则会一并删除。",
        "en": "Delete datasource {name}? Its masking rules will also be removed.",
    },
    "datasource.empty": {
        "zh-CN": "还没有数据源，先创建一个。",
        "en": "No datasources yet. Create one first.",
    },
    # Datasource form
    "datasource.narrowing_title": {
        "zh-CN": "移除可访问库会影响以下对象，确认后才会保存：",
        "en": "Removing accessible databases affects the following objects; save only after confirming:",
    },
    "datasource.narrowing_removed": {
        "zh-CN": "移除的库：{names}",
        "en": "Removed databases: {names}",
    },
    "datasource.narrowing_tokens": {
        "zh-CN": "{n} 个 Token 的授权将失效（配置保留）",
        "en": "{n} token grants will become invalid (configuration kept)",
    },
    "datasource.narrowing_credentials": {
        "zh-CN": "{n} 张有效凭证的目标库将被拒",
        "en": "The target database of {n} active credentials will be denied",
    },
    "datasource.narrowing_databases": {
        "zh-CN": "{n} 个库策略行会删除",
        "en": "{n} database policy rows will be deleted",
    },
    "datasource.narrowing_confirm": {
        "zh-CN": "我已了解影响，确认保存",
        "en": "I understand the impact and want to save",
    },
    "field.name": {"zh-CN": "名称", "en": "Name"},
    "field.host": {"zh-CN": "主机", "en": "Host"},
    "field.port": {"zh-CN": "端口", "en": "Port"},
    "field.username": {"zh-CN": "账号", "en": "Username"},
    "field.password": {"zh-CN": "密码", "en": "Password"},
    "field.default_database": {"zh-CN": "默认库", "en": "Default database"},
    "field.remark": {"zh-CN": "备注", "en": "Remark"},
    "field.database": {"zh-CN": "库", "en": "Database"},
    "field.table": {"zh-CN": "表", "en": "Table"},
    "field.column": {"zh-CN": "列", "en": "Column"},
    "field.strategy": {"zh-CN": "策略", "en": "Strategy"},
    "field.pattern": {"zh-CN": "模式", "en": "Pattern"},
    "datasource.password_keep_hint": {
        "zh-CN": "（留空沿用原密码）",
        "en": "(leave blank to keep the current password)",
    },
    "datasource.password_reenter_hint": {
        "zh-CN": "出于安全考虑，密码不会回填；如需修改密码请重新输入",
        "en": "For security the password is not echoed back; enter it again if you want to change it",
    },
    "datasource.databases_title": {"zh-CN": "可访问库", "en": "Accessible databases"},
    "datasource.databases_hint": {
        "zh-CN": "AI 只能看到勾选的库。新增或重新加入的库默认只读；重新加入会恢复旧授权，但库策略按默认只读重建。",
        "en": (
            "The AI can only see the databases you check. New or re-added databases are read-only "
            "by default; re-adding restores the old grant, but the database policy is rebuilt as read-only."
        ),
    },
    "datasource.read_databases": {"zh-CN": "读取库清单", "en": "Load databases"},
    "datasource.filter_databases": {"zh-CN": "按库名或备注过滤", "en": "Filter by database name or remark"},
    "datasource.invalid_database_remarks": {
        "zh-CN": "数据库备注格式无效，请检查库名及备注内容",
        "en": "Invalid database remarks. Check the database names and remarks.",
    },
    "datasource.narrowing_remarks": {
        "zh-CN": "以下库的备注也将被删除：{names}",
        "en": "Remarks for these databases will also be deleted: {names}",
    },
    "datasource.db_remark": {"zh-CN": "库备注（选填）", "en": "Database remark (optional)"},
    "datasource.db_remark_hint": {
        "zh-CN": "仅保存已选库的备注，每条最多 256 个字符。备注会展示给 AI，请勿填写敏感信息。",
        "en": "Only remarks for selected databases are saved (up to 256 characters each). Remarks are shown to AI. Do not include sensitive information.",
    },
    "datasource.db_view": {"zh-CN": "按备注状态筛选", "en": "Filter by remark status"},
    "datasource.db_all": {"zh-CN": "全部库", "en": "All databases"},
    "datasource.db_selected": {"zh-CN": "仅已选", "en": "Selected only"},
    "datasource.db_missing": {"zh-CN": "已选 · 无备注", "en": "Selected without remarks"},
    "datasource.db_noted": {"zh-CN": "已选 · 有备注", "en": "Selected with remarks"},
    "datasource.db_batch": {"zh-CN": "批量粘贴备注", "en": "Paste remarks in bulk"},
    "datasource.db_batch_hint": {
        "zh-CN": "从表格粘贴两列：库名和备注，以制表符分隔，每行一个库。仅精确匹配已选库，空备注会清空原值。",
        "en": "Paste two tab-separated columns: database name and remark, one database per line. Only exact matches among selected databases apply. A blank remark clears the previous value.",
    },
    "datasource.db_preview": {"zh-CN": "预览匹配", "en": "Preview matches"},
    "datasource.db_apply": {"zh-CN": "确认应用", "en": "Apply changes"},
    "datasource.empty_new": {
        "zh-CN": "先填写上方连接参数，再点「读取库清单」。",
        "en": "Fill in the connection fields above, then click “Load databases”.",
    },
    "datasource.empty_edit": {
        "zh-CN": "尚未配置可访问库。",
        "en": "No accessible databases configured yet.",
    },
    "datasource.read_hint_new": {
        "zh-CN": "读取不到库清单时无法保存（与连接测试失败同口径）。",
        "en": "Saving is blocked until the database list can be read (same rule as a failed connection test).",
    },
    "datasource.read_hint_edit": {
        "zh-CN": "读取库清单会使用上方当前填写的连接参数；读取失败时仍可查看已保存清单。",
        "en": "Loading databases uses the connection settings currently filled in above; if it fails you can still view the saved list.",
    },
    "datasource.default_database_placeholder": {
        "zh-CN": "（先勾选可访问库）",
        "en": "(select accessible databases first)",
    },
    "datasource.remark_hint": {
        "zh-CN": "（会展示给 AI，可写业务别名，如“示例库”）",
        "en": "(shown to the AI; a business alias works well, e.g. “demo”)",
    },
    "datasource.save_hint": {
        "zh-CN": "保存前会先用该配置连接数据库，连接成功才会写入。",
        "en": "The gateway tests the connection before saving; the record is written only on success.",
    },
    # Policy
    "policy.edit_connection": {"zh-CN": "编辑连接", "en": "Edit connection"},
    "policy.readwrite": {"zh-CN": "读写策略", "en": "Read/write policy"},
    "policy.master_switch": {"zh-CN": "总开关：{state}", "en": "Master switch: {state}"},
    "policy.master_hint": {
        "zh-CN": "总开关是上位强制只读：开启后任何库都禁止写。实际可写 = 总开关可写 且 该库可写。",
        "en": (
            "The master switch overrides everything: when read-only, no database can be written. "
            "Effective write access = master switch writable AND the database writable."
        ),
    },
    "policy.preconfigured_warning": {
        "zh-CN": "总开关当前为只读，下方标记为可写的库仅作预配置，实际仍全部禁写。",
        "en": (
            "The master switch is read-only, so databases marked writable below are pre-configured only; "
            "all writes are still denied."
        ),
    },
    "policy.readonly_recommended": {"zh-CN": "只读（推荐）", "en": "Read-only (recommended)"},
    "policy.save_master": {"zh-CN": "保存总开关", "en": "Save master switch"},
    "policy.per_database": {"zh-CN": "按库策略", "en": "Per-database policy"},
    "policy.table.effective": {"zh-CN": "有效策略", "en": "Effective policy"},
    "policy.table.stored": {"zh-CN": "库级配置", "en": "Database setting"},
    "policy.effective_readonly_master": {
        "zh-CN": "只读（总开关）",
        "en": "Read-only (master switch)",
    },
    "policy.confirm_writable": {"zh-CN": "确认改为可写", "en": "Confirm switch to writable"},
    "policy.make_writable": {"zh-CN": "改为可写", "en": "Make writable"},
    "policy.make_readonly": {"zh-CN": "改为只读", "en": "Make read-only"},
    "policy.empty_databases": {"zh-CN": "暂无可访问库。", "en": "No accessible databases."},
    "policy.manual_rules": {"zh-CN": "手动脱敏规则", "en": "Manual masking rules"},
    "policy.manual_hint": {
        "zh-CN": (
            "手动规则优先于自动识别；<code>off</code> 仅关闭该列的自动规则，"
            "<code>null</code> / <code>hash</code> / <code>mask</code> 为实际脱敏。"
        ),
        "en": (
            "Manual rules take precedence over automatic detection; <code>off</code> disables "
            "automatic masking for that column, while <code>null</code>, <code>hash</code>, and "
            "<code>mask</code> actually mask the data."
        ),
    },
    "policy.not_exposed": {"zh-CN": "未暴露", "en": "Not exposed"},
    "policy.strategy.null": {"zh-CN": "置空", "en": "Null"},
    "policy.strategy.hash": {"zh-CN": "哈希", "en": "Hash"},
    "policy.strategy.off": {"zh-CN": "关闭自动", "en": "Disable auto"},
    "policy.strategy.mask": {"zh-CN": "掩码", "en": "Mask"},
    "policy.confirm_delete_rule": {"zh-CN": "确认删除该脱敏规则？", "en": "Delete this masking rule?"},
    "policy.invalid_mode": {
        "zh-CN": "未收到有效的读写策略，请刷新页面后重试。",
        "en": "Missing or invalid access mode. Refresh the page and try again.",
    },
    "policy.confirm_required": {
        "zh-CN": "改为可写需勾选确认",
        "en": "Check the confirmation box before making it writable",
    },
    "policy.empty_rules": {
        "zh-CN": "暂无手动规则，仅按列名自动识别。",
        "en": "No manual rules; columns are detected automatically by name.",
    },
    "policy.add_rule": {"zh-CN": "新增规则", "en": "Add rule"},
    "policy.pattern_empty": {"zh-CN": "（非 mask 留空）", "en": "(leave blank unless mask)"},
    "policy.add_rule_submit": {"zh-CN": "添加规则", "en": "Add rule"},
    "policy.auto_keywords": {"zh-CN": "自动识别关键词", "en": "Automatic detection keywords"},
    "policy.auto_hint": {
        "zh-CN": "按列名子串匹配、大小写不敏感，命中顺序优先。手动规则可覆盖。",
        "en": "Substring match on column names, case-insensitive, in priority order. Manual rules override.",
    },
    "policy.priority": {"zh-CN": "优先级", "en": "Priority"},
    "policy.keywords": {"zh-CN": "关键词", "en": "Keywords"},
    # Tokens
    "token.new_created": {"zh-CN": "新 Token 已创建", "en": "New token created"},
    "token.plaintext_warning": {
        "zh-CN": "明文仅本次展示，关闭页面后无法再次查看，请立即复制并妥善保存。",
        "en": "The plaintext is shown only once. Copy it now and store it safely; it cannot be viewed again.",
    },
    "token.create_title": {"zh-CN": "创建 Token", "en": "Create token"},
    "token.username": {"zh-CN": "用户名", "en": "Username"},
    "token.expires_at": {"zh-CN": "过期时间", "en": "Expires at"},
    "token.expires_hint": {
        "zh-CN": "按北京时间填写，留空表示永不过期；过期后直接认证和派生凭证均失效。",
        "en": "Use Asia/Shanghai time. Leave blank for no expiry; direct and derived credentials stop working on expiry.",
    },
    "token.one_enabled_hint": {
        "zh-CN": "每个用户同时只能有一个未过期的启用 Token；停用或过期后立即失效。",
        "en": "Each user can have one unexpired enabled token at a time; disabling or expiry takes effect immediately.",
    },
    "token.status_expired": {"zh-CN": "已过期", "en": "Expired"},
    "token.list_title": {"zh-CN": "Token 列表", "en": "Tokens"},
    "token.table.prefix": {"zh-CN": "前缀", "en": "Prefix"},
    "token.table.scope": {"zh-CN": "授权范围", "en": "Scope"},
    "token.table.created": {"zh-CN": "创建时间", "en": "Created"},
    "token.table.expires": {"zh-CN": "过期时间", "en": "Expires"},
    "token.table.last_used": {"zh-CN": "最近使用", "en": "Last used"},
    "token.table.disabled": {"zh-CN": "停用时间", "en": "Disabled"},
    "token.unmasked_label": {"zh-CN": "非脱敏导出能力", "en": "Plaintext export capability"},
    "token.unmasked_hint": {
        "zh-CN": "（Agent 申请导出凭证时可显式要求明文，需同时开启网关开关）",
        "en": "(agent-issued credentials may request plaintext; the gateway switch must also be on)",
    },
    "token.unmasked_confirm": {
        "zh-CN": "允许该 Token 的 Agent 导出凭证请求非脱敏数据",
        "en": "Allow agent-issued credentials for this token to request unmasked data",
    },
    "token.unmasked_badge": {"zh-CN": "非脱敏", "en": "Plaintext"},
    "token.scope_tooltip": {
        "zh-CN": "已限制数据源 / 表 / 字段",
        "en": "Restricted by datasource / table / column",
    },
    "token.grant": {"zh-CN": "授权", "en": "Scope"},
    "token.confirm_disable": {
        "zh-CN": "停用后该 Token 立即失效，确认？",
        "en": "Disabling makes this token invalid immediately. Continue?",
    },
    "token.disable_action": {"zh-CN": "停用", "en": "Disable"},
    "token.enable_action": {"zh-CN": "启用", "en": "Enable"},
    "token.confirm_enable": {
        "zh-CN": "重新启用后该 Token 立即恢复访问能力，确认？",
        "en": "Re-enabling restores access for this token immediately. Continue?",
    },
    "token.confirm_delete": {"zh-CN": "确认删除该 Token 记录？", "en": "Delete this token record?"},
    "token.empty": {"zh-CN": "还没有 Token。", "en": "No tokens yet."},
    "token.scope_no_rotate": {
        "zh-CN": "修改授权范围不会轮换 Token 明文，已发放的 Token 继续使用新范围。",
        "en": "Changing the scope does not rotate the token plaintext; issued tokens keep working with the new scope.",
    },
    "token.save_scope": {"zh-CN": "保存授权范围", "en": "Save scope"},
    # Scope picker (server-rendered shell)
    "scope.title": {"zh-CN": "授权范围", "en": "Scope"},
    "scope.conflict_title": {
        "zh-CN": "授权已被其他管理员更新",
        "en": "Scope updated by another administrator",
    },
    "scope.conflict_hint": {
        "zh-CN": "你的本地草稿已保留。请查看下方与最新已保存授权的差异，勾选确认后再保存；再次保存将基于最新版本。",
        "en": "Your local draft has been kept. Review the differences from the latest saved grants below and confirm before saving. Saving again will use the latest version.",
    },
    "scope.conflict_confirm": {
        "zh-CN": "我已核对最新授权差异，确认保存本地草稿",
        "en": "I reviewed the latest grant differences and want to save this draft",
    },
    "scope.hint": {
        "zh-CN": "按数据源、库、表和字段授权。选择「全部」会包含以后新增的对象。",
        "en": (
            "Grant access by datasource, database, table and column. “All” includes future objects."
        ),
    },
    "scope.copy": {"zh-CN": "复制范围", "en": "Copy scope"},
    "scope.noscript": {
        "zh-CN": "授权范围编辑器需要启用 JavaScript；当前浏览器未执行脚本，提交按钮保持禁用。",
        "en": "The scope editor requires JavaScript. Scripts are not running in this browser, so the submit button stays disabled.",
    },
    "scope.database_filter": {"zh-CN": "按数据库筛选", "en": "Filter by database"},
    "scope.match_filter": {"zh-CN": "匹配方式", "en": "Match by"},
    "scope.template": {"zh-CN": "模板", "en": "Templates"},
    "scope.preview": {"zh-CN": "查看预览", "en": "Preview"},
    "scope.simulate": {"zh-CN": "模拟检查 SQL", "en": "Check SQL"},
    "scope.mask_unresolved": {
        "zh-CN": "无法安全确定脱敏字段，请明确列出查询字段。",
        "en": "Cannot safely resolve masking rules. List the selected columns explicitly.",
    },
    "scope.invalid_simulation": {
        "zh-CN": "请检查授权范围、数据库和 SQL，SQL 不能为空或超过 65536 个字符。",
        "en": "Check the scope and database, and enter 1 to 65,536 characters of SQL.",
    },
    "scope.simulation_failed": {
        "zh-CN": "无法完成检查，请确认数据源连接和字段元数据可用后重试。",
        "en": "Check failed. Verify the datasource connection and column metadata, then retry.",
    },
    "scope.reset": {"zh-CN": "重置为全部", "en": "Reset to all"},
    "scope.datasource_scope": {"zh-CN": "数据源范围", "en": "Datasource scope"},
    "scope.all_datasources": {"zh-CN": "全部数据源", "en": "All datasources"},
    "scope.all_datasources_hint": {
        "zh-CN": "含以后新增，最高权限",
        "en": "Includes future datasources; maximum access",
    },
    "scope.specified_datasources": {"zh-CN": "指定数据源", "en": "Selected datasources"},
    "scope.specified_datasources_hint": {
        "zh-CN": "只授权当前勾选的数据源",
        "en": "Only the datasources selected now",
    },
    "scope.loading": {"zh-CN": "正在读取授权范围…", "en": "Loading scope…"},
    "scope.all_note": {
        "zh-CN": "当前为「全部数据源」：该 Token 可访问所有数据源、全部表与字段，包括以后新增的对象。",
        "en": (
            "Currently “all datasources”: this token can access every datasource, table, and column, "
            "including objects added later."
        ),
    },
    "scope.switch_to_specified": {
        "zh-CN": "改为指定数据源",
        "en": "Switch to selected datasources",
    },
    "scope.bulk_label": {"zh-CN": "数据源批量：", "en": "Datasource actions:"},
    "scope.select_all_datasources": {"zh-CN": "全选数据源", "en": "Select all datasources"},
    "scope.invert_datasources": {"zh-CN": "反选数据源", "en": "Invert datasource selection"},
    "scope.clear_datasources": {"zh-CN": "清空数据源", "en": "Clear datasources"},
    "scope.all_tables": {"zh-CN": "全部表", "en": "All tables"},
    "scope.pick_tables": {"zh-CN": "选择表", "en": "Select tables"},
    "scope.import_list": {"zh-CN": "清单导入", "en": "Import list"},
    "scope.empty_datasources": {"zh-CN": "尚未配置数据源。", "en": "No datasources configured yet."},
    # Credentials
    "credential.issue_new": {"zh-CN": "签发新凭证", "en": "Issue credential"},
    "credential.export_disabled": {
        "zh-CN": "导出通道未启用，签发的凭证在通道启用前无法使用。",
        "en": "The export channel is disabled; issued credentials cannot be used until it is enabled.",
    },
    "credential.list_title": {"zh-CN": "凭证列表", "en": "Credentials"},
    "credential.table.account": {"zh-CN": "账号", "en": "Account"},
    "credential.table.kind": {"zh-CN": "类型", "en": "Kind"},
    "credential.table.mask": {"zh-CN": "脱敏", "en": "Masking"},
    "credential.table.database": {"zh-CN": "目标库", "en": "Target database"},
    "credential.table.issuer": {"zh-CN": "签发人", "en": "Issued by"},
    "credential.table.source_ip": {"zh-CN": "来源 IP", "en": "Source IP"},
    "credential.table.expires": {"zh-CN": "过期时间", "en": "Expires"},
    "credential.table.last_used": {"zh-CN": "最后使用", "en": "Last used"},
    "credentials.search": {"zh-CN": "账号、用户名、数据源或库名", "en": "Account, user, datasource or database"},
    "short_credentials.search": {"zh-CN": "凭证前缀、用户名或行为人", "en": "Credential prefix, user or actor"},
    "token.search": {"zh-CN": "用户名或 Token 前缀", "en": "Username or token prefix"},
    "error.exchange.invalid_parent": {"zh-CN": "换发令牌已失效", "en": "Exchange token unavailable"},
    "credential.status.token_disabled": {"zh-CN": "所属 Token 已停用", "en": "Parent token disabled"},
    "credential.status.token_expired": {"zh-CN": "所属 Token 已过期", "en": "Parent token expired"},
    "credential.status.datasource_disabled": {"zh-CN": "数据源不可用", "en": "Datasource unavailable"},
    "credential.status.active": {"zh-CN": "有效", "en": "Active"},
    "credential.status.expired": {"zh-CN": "已过期", "en": "Expired"},
    "credential.status.revoked": {"zh-CN": "已撤销", "en": "Revoked"},
    "credential.confirm_revoke": {
        "zh-CN": "撤销后该凭证立即无法再建立新连接，确认？",
        "en": "After revocation this credential can no longer open new connections. Continue?",
    },
    "credential.revoke": {"zh-CN": "撤销", "en": "Revoke"},
    "credential.edit_source_ip": {"zh-CN": "修改来源 IP", "en": "Edit source IP"},
    "credential.renew": {"zh-CN": "续期", "en": "Renew"},
    "credential.confirm_renew": {
        "zh-CN": "将按最近一次配置的 {days} 天续期，并从当前时间重新计算到期时间，确认？",
        "en": "Renew for the last configured {days} days, restarting the expiry from now?",
    },
    "credential.edit_meta": {
        "zh-CN": "数据源 {datasource} · 目标库 {database} · 有效期 {days} 天 · 当前到期 {expires}",
        "en": "Datasource {datasource} · target database {database} · lifetime {days} days · currently expires {expires}",
    },
    "credential.empty": {
        "zh-CN": "还没有导出凭证。",
        "en": "No export credentials yet.",
    },
    "credential.no_db_for_token": {
        "zh-CN": "该 Token 在此数据源下没有可用库，请先调整授权。",
        "en": "This token has no available database on this datasource; adjust its scope first.",
    },
    "credential.token_user": {"zh-CN": "Token 用户", "en": "Token user"},
    "credential.datasource_filtered": {
        "zh-CN": "（按 Token 授权过滤）",
        "en": "(filtered by token scope)",
    },
    "credential.target_db_hint": {
        "zh-CN": "（可访问 ∩ 该 Token 已授权）",
        "en": "(accessible ∩ granted to this token)",
    },
    "credential.kind_label": {"zh-CN": "凭证类型", "en": "Credential kind"},
    "credential.kind.short_option": {
        "zh-CN": "短期凭证（{minutes} 分钟）",
        "en": "Short-term ({minutes} minutes)",
    },
    "credential.kind.long_option": {
        "zh-CN": "长期凭证（最长 {max} 天）",
        "en": "Long-term (up to {max} days)",
    },
    "credential.kind.short_badge": {"zh-CN": "短期", "en": "Short-term"},
    "credential.kind.long_badge": {"zh-CN": "长期", "en": "Long-term"},
    "credential.username": {"zh-CN": "用户名", "en": "Username"},
    "credential.username_hint": {
        "zh-CN": "（允许自定义，最长 32 位）",
        "en": "(custom; up to 32 characters)",
    },
    "credential.ttl_days": {"zh-CN": "有效期（天）", "en": "Lifetime (days)"},
    "credential.ttl_days_hint": {
        "zh-CN": "（必填，1-{max} 天）",
        "en": "(required, 1-{max} days)",
    },
    "credential.ttl_short": {"zh-CN": "有效期", "en": "Lifetime"},
    "credential.ttl_short_value": {
        "zh-CN": "{minutes} 分钟",
        "en": "{minutes} minutes",
    },
    "credential.ttl_short_hint": {
        "zh-CN": "（由 GATEWAY_SHORT_CREDENTIAL_TTL_MINUTES 统一配置）",
        "en": "(fixed by GATEWAY_SHORT_CREDENTIAL_TTL_MINUTES)",
    },
    "credential.mask.off": {"zh-CN": "非脱敏", "en": "Plaintext"},
    "credential.mask.inherit": {"zh-CN": "继承规则", "en": "Inherit rules"},
    "credential.unmask_label": {"zh-CN": "非脱敏导出", "en": "Plaintext export"},
    "credential.unmask_hint": {
        "zh-CN": "（仅对该凭证生效，MCP 调用仍脱敏）",
        "en": "(this credential only; MCP calls stay masked)",
    },
    "credential.unmask_confirm": {
        "zh-CN": "允许该凭证导出未脱敏的原始数据",
        "en": "Allow this credential to export unmasked raw data",
    },
    "credential.mask.off_warning": {
        "zh-CN": "该凭证已开启非脱敏导出：通过 MySQL 协议取到的是原始数据，请仅在明确授权的场景使用，并妥善保管导出文件。",
        "en": "This credential exports plaintext: rows fetched over the MySQL protocol are unmasked. Use it only in explicitly authorized cases and protect the exported files.",
    },
    "credential.mask_edit_note": {
        "zh-CN": "脱敏模式在签发时固化，如需切换请撤销后重新签发：",
        "en": "The masking mode is fixed at issue time; revoke and reissue to change it:",
    },
    "credential.source_ip_label": {"zh-CN": "允许来源 IP", "en": "Allowed source IP"},
    "credential.source_ip_hint": {
        "zh-CN": "（多个 IP 用逗号或换行分隔）",
        "en": "(separate multiple IPs with commas or newlines)",
    },
    "credential.help": {
        "zh-CN": (
            "凭证继承所选 Token 的授权范围，目标库签发即固化（要换库就撤销重签）；"
            "同一数据源下的其他可用库可在连接后 USE。短期凭证的有效期统一为 {minutes} 分钟，"
            "账号与密码随机生成；长期凭证可自定义用户名，有效期按天填写（1-{max} 天）。"
            "手动签发的凭证在可写库上可以执行 DML；密码由系统随机生成，仅在签发结果页展示一次。"
        ),
        "en": (
            "The credential inherits the selected token's scope; the target database is fixed at issue "
            "time (revoke and reissue to change it). Other available databases on the same datasource "
            "can be selected with USE after connecting. Short-term credentials live {minutes} minutes and "
            "get a random username and password; long-term credentials take a custom username and a "
            "lifetime in days (1-{max}). Manually issued credentials may run DML on writable "
            "databases; the password is randomly generated and shown once on the result page."
        ),
    },
    "credential.ip_bind_help": {
        "zh-CN": (
            "凭证按「允许来源 IP」绑定：只有从这些地址发起的 MySQL 连接才能使用，"
            "多个 IP 用逗号或换行分隔。签发给别的机器上的脚本时，"
            "改成那台机器访问网关的出口 IP（不是网关地址）。"
        ),
        "en": (
            "Credentials are bound to the allowed source IPs: only MySQL connections from these "
            "addresses can use them, with multiple IPs separated by commas or newlines. When issuing "
            "for a script on another machine, use that machine's egress IP towards the gateway (not "
            "the gateway address)."
        ),
    },
    "credential.issue": {"zh-CN": "签发", "en": "Issue"},
    "credential.no_tokens": {
        "zh-CN": "没有可签发凭证的 Token，请到 {link} 页面创建无需行为人身份的访问令牌。",
        "en": "Create an active access token without a required actor on the {link} page.",
    },
    "credential.password_warning": {
        "zh-CN": "密码仅本次展示，离开本页后不可再查看，遗失只能重新签发。",
        "en": "The password is shown only once. If lost, issue a new credential.",
    },
    "credential.database_notice": {
        "zh-CN": (
            "本凭证的默认落点已固定为库 {db}；"
            "同一数据源下的其他可用库可在连接后 USE，其他数据源需分别签发。"
        ),
        "en": (
            "This credential defaults to database {db}; other available databases on the same "
            "datasource can be selected with USE after connecting, and other datasources need separate credentials."
        ),
    },
    "credential.ip_bind_note": {
        "zh-CN": "只有从「允许来源 IP」发起的 MySQL 连接才能使用该凭证，来源不一致会在握手阶段被拒。",
        "en": (
            "Only MySQL connections from the allowed source IP can use this credential; a different "
            "source is rejected during the handshake."
        ),
    },
    "credential.plaintext_password": {"zh-CN": "明文密码", "en": "Plaintext password"},
    "credential.copy_immediately": {
        "zh-CN": "请立即复制并通过安全渠道交付给使用方。",
        "en": "Copy it now and deliver it to the consumer over a secure channel.",
    },
    "credential.mysql_client": {"zh-CN": "MySQL 客户端", "en": "MySQL client"},
    "credential.gateway_placeholder": {"zh-CN": "<网关地址>", "en": "<gateway-host>"},
    # Audit
    "audit.from": {"zh-CN": "开始时间（本地）", "en": "From (local)"},
    "audit.to": {"zh-CN": "结束时间（本地）", "en": "To (local)"},
    "audit.keyword": {"zh-CN": "关键词", "en": "Keyword"},
    "audit.keyword_placeholder": {
        "zh-CN": "SQL / 用户 / 数据源 / 凭证账号 / 客户端 IP / 拒绝原因",
        "en": "SQL / user / datasource / credential account / client IP / deny reason",
    },
    "audit.filter": {"zh-CN": "筛选", "en": "Filter"},
    "audit.reset": {"zh-CN": "重置", "en": "Reset"},
    "audit.table.event": {"zh-CN": "事件", "en": "Event"},
    "audit.table.credential": {"zh-CN": "凭证账号", "en": "Credential account"},
    "audit.table.deny": {"zh-CN": "拒绝原因", "en": "Deny reason"},
    "audit.table.rows": {"zh-CN": "行数", "en": "Rows"},
    "audit.empty": {
        "zh-CN": "没有符合条件的审计记录。",
        "en": "No audit records match the filters.",
    },
    "audit.detail.request_info": {"zh-CN": "请求信息", "en": "Request information"},
    "audit.detail.event_type": {"zh-CN": "事件类型", "en": "Event type"},
    "audit.detail.token_prefix": {"zh-CN": "Token 前缀", "en": "Token prefix"},
    "audit.detail.client_ip": {"zh-CN": "客户端 IP", "en": "Client IP"},
    "audit.detail.started": {"zh-CN": "开始时间", "en": "Started"},
    "audit.detail.finished": {"zh-CN": "结束时间", "en": "Finished"},
    "audit.detail.rows": {"zh-CN": "影响/返回行数", "en": "Affected/returned rows"},
    "audit.detail.datasource_id": {"zh-CN": "（ID {id}）", "en": "(ID {id})"},
    "audit.detail.mask_mode": {"zh-CN": "脱敏模式", "en": "Masking mode"},
    "audit.detail.no_sql": {"zh-CN": "本次调用没有 SQL。", "en": "This call had no SQL."},
    "audit.detail.error": {"zh-CN": "错误详情", "en": "Error details"},
    "audit.status.pending": {"zh-CN": "执行中", "en": "Running"},
    "audit.status.running": {"zh-CN": "生成中", "en": "Generating"},
    "audit.status.success": {"zh-CN": "成功", "en": "Success"},
    "audit.status.denied": {"zh-CN": "已拒绝", "en": "Denied"},
    "audit.status.error": {"zh-CN": "失败", "en": "Failed"},
    "audit.status.failed": {"zh-CN": "生成失败", "en": "Failed"},
    "audit.status.interrupted": {"zh-CN": "已中断", "en": "Interrupted"},
    "audit.status.skipped": {"zh-CN": "已跳过", "en": "Skipped"},
    "audit.event.mcp_tool": {"zh-CN": "MCP 调用", "en": "MCP call"},
    "audit.event.auth_failure": {"zh-CN": "认证失败", "en": "Authentication failure"},
    "audit.event.mysql_export": {"zh-CN": "MySQL 导出", "en": "MySQL export"},
    "audit.event.mysql_auth": {"zh-CN": "导出认证", "en": "Export authentication"},
    "audit.event.credential_lifecycle": {"zh-CN": "凭证生命周期", "en": "Credential lifecycle"},
    "audit.event.exchange": {"zh-CN": "凭证换发", "en": "Credential exchange"},
    "audit.event.token_issued": {
        "zh-CN": "Token 签发",
        "en": "Token issued",
    },
    "audit.event.token_scope_changed": {
        "zh-CN": "Token 授权调整",
        "en": "Token grants changed",
    },
    "history.title": {
        "zh-CN": "授权历史",
        "en": "Grant history",
    },
    "history.reason": {
        "zh-CN": "变更原因",
        "en": "Reason for change",
    },
    "history.hint": {
        "zh-CN": "选填，最多 256 字。请勿填写令牌、密码等敏感信息。",
        "en": "Optional, up to 256 characters. Keep tokens, passwords and other secrets out.",
    },
    "history.admin": {
        "zh-CN": "操作人",
        "en": "Changed by",
    },
    "history.since": {
        "zh-CN": "最早可查记录为 {time}（上海时间）。",
        "en": "The earliest retained record is from {time} (Shanghai time).",
    },
    "history.partial": {
        "zh-CN": "缺少签发记录，更早的变更可能发生在升级前或已超出审计保留期。",
        "en": "The issuance record is unavailable. Earlier changes may predate the upgrade or have expired under audit retention.",
    },
    "history.empty": {
        "zh-CN": "暂无可查记录。升级前的授权不会补录，超出审计保留期的记录会被清理。可从下一次授权变更开始追溯。",
        "en": "No retained history. Grants predating the upgrade are not backfilled and old records expire with audit retention. Tracking resumes with the next grant change.",
    },
    "history.diff": {
        "zh-CN": "授权差异",
        "en": "Grant changes",
    },
    "history.unknown": {
        "zh-CN": "变更前范围不可用，无法比较",
        "en": "Previous grants unavailable for comparison",
    },
    "history.added": {
        "zh-CN": "新增",
        "en": "Added",
    },
    "history.removed": {
        "zh-CN": "移除",
        "en": "Removed",
    },
    "history.before": {
        "zh-CN": "变更前",
        "en": "Before",
    },
    "history.after": {
        "zh-CN": "变更后",
        "en": "After",
    },
    "history.expanded": {
        "zh-CN": "范围扩大",
        "en": "Access expanded",
    },
    "history.all": {
        "zh-CN": "全部数据源",
        "en": "All datasources",
    },
    "history.all_tables": {
        "zh-CN": "全部库表",
        "en": "All databases and tables",
    },
    "history.database": {
        "zh-CN": "整库",
        "en": "Entire database",
    },
    "history.table": {
        "zh-CN": "整表",
        "en": "Entire table",
    },
    "history.source": {
        "zh-CN": "选中数据源",
        "en": "Selected datasource",
    },
    "history.column": {
        "zh-CN": "字段",
        "en": "Column",
    },
    "history.level": {
        "zh-CN": "授权项",
        "en": "Grant",
    },
    "history.path": {
        "zh-CN": "资源路径",
        "en": "Resource path",
    },
    "history.explain": {
        "zh-CN": "按保存的授权项对比。选中数据源与授予库表权限分开计数。",
        "en": "Comparison uses saved grants. Datasource selection is counted separately from database and table grants.",
    },
    "history.no_items": {
        "zh-CN": "此项无记录",
        "en": "No grants in this view",
    },
    "history.unavailable": {
        "zh-CN": "授权快照不可用。",
        "en": "Grant snapshots unavailable.",
    },
    "history.invalid_reason": {
        "zh-CN": "变更原因限 256 字，不能包含控制字符。",
        "en": "Use up to 256 characters without control characters for the reason.",
    },
    "history.secret": {
        "zh-CN": "请移除授权信息中的令牌明文。",
        "en": "Remove plaintext tokens from the grant information.",
    },
    "history.write_failed": {
        "zh-CN": "授权审计写入失败，变更未保存。",
        "en": "Could not write the grant audit. No changes were saved.",
    },
    "audit.event.setting_change": {"zh-CN": "设置变更", "en": "Setting change"},
    "audit.event.policy_change": {"zh-CN": "策略变更", "en": "Policy change"},
    "audit.event.admin_login": {"zh-CN": "管理员登录", "en": "Admin sign-in"},
    "audit.event.ai_report": {"zh-CN": "AI 报告", "en": "AI report"},
    # AI reports
    "reports.run_title": {"zh-CN": "手动生成", "en": "Generate now"},
    "reports.run_hint": {
        "zh-CN": "选择统计窗口后手动触发一次生成；窗口最长 31 天，留空则使用最近的回看窗口。",
        "en": "Pick a window and generate a report now; up to 31 days. Leave blank to use the configured lookback window.",
    },
    "reports.period_start": {"zh-CN": "开始时间", "en": "Start"},
    "reports.period_end": {"zh-CN": "结束时间", "en": "End"},
    "reports.run_submit": {"zh-CN": "立即生成", "en": "Generate"},
    "reports.not_configured": {
        "zh-CN": "AI 报告尚未配置完成，请先在设置页填写接口地址、模型与 API Key。",
        "en": "AI reports are not configured yet. Fill in the API URL, model and API key on the settings page first.",
    },
    "reports.schedule_enabled": {
        "zh-CN": "定时生成已开启：{cron}（Asia/Shanghai）",
        "en": "Scheduled generation on: {cron} (Asia/Shanghai)",
    },
    "reports.disabled": {"zh-CN": "定时生成未开启", "en": "Scheduled generation is off"},
    "reports.next_run": {"zh-CN": "下次运行：{time}", "en": "Next run: {time}"},
    "reports.privacy_note": {
        "zh-CN": "发给大模型的只有聚合统计与风险事件元数据；SQL 原文不会离开网关。",
        "en": "Only aggregates and risk-event metadata are sent to the model; raw SQL never leaves the gateway.",
    },
    "reports.trigger": {"zh-CN": "触发方式", "en": "Trigger"},
    "reports.trigger.scheduled": {"zh-CN": "定时", "en": "Scheduled"},
    "reports.trigger.manual": {"zh-CN": "手动", "en": "Manual"},
    "reports.period": {"zh-CN": "统计窗口", "en": "Period"},
    "reports.model": {"zh-CN": "模型", "en": "Model"},
    "reports.requested_by": {"zh-CN": "发起人", "en": "Requested by"},
    "reports.view": {"zh-CN": "查看", "en": "View"},
    "reports.empty": {
        "zh-CN": "暂无 AI 报告。开启定时生成，或在上方手动触发一次。",
        "en": "No AI reports yet. Enable scheduled generation or trigger one above.",
    },
    "reports.refresh_stopped": {"zh-CN": "已停止自动刷新，请稍后手动刷新查看任务状态。", "en": "Automatic refresh has stopped. Reload later for an update."},
    "reports.refresh": {"zh-CN": "刷新状态", "en": "Refresh status"},
    "reports.go_settings": {"zh-CN": "前往设置", "en": "Open settings"},
    "reports.running_hint": {
        "zh-CN": "报告生成中，页面会自动刷新。",
        "en": "Report is generating; this page refreshes automatically.",
    },
    "reports.tokens": {"zh-CN": "Token 用量（输入 / 输出）", "en": "Tokens (prompt / completion)"},
    "reports.download": {"zh-CN": "下载 Markdown", "en": "Download Markdown"},
    "reports.finished_at": {"zh-CN": "完成时间", "en": "Finished"},
    # Settings
    "settings.change_password": {"zh-CN": "修改密码", "en": "Change password"},
    "settings.current_password": {"zh-CN": "当前密码", "en": "Current password"},
    "settings.new_password": {
        "zh-CN": "新密码（至少 8 字符）",
        "en": "New password (at least 8 characters)",
    },
    "settings.confirm_password": {"zh-CN": "确认新密码", "en": "Confirm new password"},
    "settings.password_hint": {
        "zh-CN": "修改成功后所有已登录会话立即失效，需要重新登录。",
        "en": "After a successful change every signed-in session is invalidated and must sign in again.",
    },
    "settings.change_password_submit": {"zh-CN": "修改密码", "en": "Change password"},
    "settings.mfa_title": {"zh-CN": "双因素认证（MFA）", "en": "Two-factor authentication (MFA)"},
    "settings.mfa_copy_secret": {"zh-CN": "复制密钥", "en": "Copy secret"},
    "settings.mfa_copy_uri": {"zh-CN": "复制配置 URI", "en": "Copy setup URI"},
    "settings.mfa_download_codes": {"zh-CN": "下载恢复码", "en": "Download recovery codes"},
    "login.use_recovery": {"zh-CN": "使用恢复码登录", "en": "Use a recovery code"},
    "login.use_totp": {"zh-CN": "使用动态验证码登录", "en": "Use an authenticator code"},
    "settings.devices": {"zh-CN": "受信任的设备", "en": "Trusted devices"},
    "settings.device_expiry": {"zh-CN": "信任至 {time}", "en": "Trusted until {time}"},
    "settings.forget_device": {"zh-CN": "撤销信任", "en": "Revoke trust"},
    "settings.confirm_revoke_device": {
        "zh-CN": "撤销 {ip} 的信任后，该浏览器下次登录需重新验证。确认继续？",
        "en": "Revoking trust for {ip} means that browser must verify again at the next sign-in. Continue?",
    },
    "settings.confirm_regenerate_recovery": {
        "zh-CN": "重新生成恢复码后，旧恢复码将全部失效。确认继续？",
        "en": "Regenerating recovery codes invalidates all previous codes. Continue?",
    },
    "settings.confirm_disable_mfa": {
        "zh-CN": "关闭双因素认证会降低账号安全性，并使其他已登录会话失效。确认继续？",
        "en": "Disabling two-factor authentication lowers account security and signs out other sessions. Continue?",
    },
    "settings.mfa_hint": {
        "zh-CN": "在设备变化验证模式下，通过二次验证的浏览器最多受信任 30 天。浏览器指纹或 IP 改变、清除 Cookie 或撤销信任后，下次登录需重新验证。",
        "en": "In change mode, a verified browser is trusted for up to 30 days. A fingerprint or IP change, cleared cookies or revoked trust requires verification at the next login.",
    },
    "settings.mfa_mode_off": {
        "zh-CN": "当前已通过 GATEWAY_ADMIN_MFA_MODE=off 关闭双因素校验，绑定信息会保留但不会生效。",
        "en": "Two-factor enforcement is disabled via GATEWAY_ADMIN_MFA_MODE=off; the binding is kept but not enforced.",
    },
    "settings.mfa_enabled": {
        "zh-CN": "已启用：绑定时间 {time}",
        "en": "Enabled; bound at {time}",
    },
    "settings.mfa_recovery_left": {
        "zh-CN": "剩余恢复码：{count} 个",
        "en": "Recovery codes left: {count}",
    },
    "settings.mfa_bind": {"zh-CN": "绑定认证器", "en": "Bind authenticator"},
    "settings.mfa_bind_hint": {
        "zh-CN": "开始绑定前需再次输入当前密码确认身份。",
        "en": "Confirm your identity with the current password before starting setup.",
    },
    "settings.mfa_rebind_hint": {
        "zh-CN": "如需更换认证器，请先关闭双因素认证再重新绑定。",
        "en": "To replace the authenticator, disable two-factor authentication first, then bind again.",
    },
    "settings.mfa_regenerate": {"zh-CN": "重新生成恢复码", "en": "Regenerate recovery codes"},
    "settings.mfa_regenerate_hint": {
        "zh-CN": "重新生成后旧恢复码立即失效，需输入当前密码确认。",
        "en": "Regenerating invalidates every previous code; confirm with the current password.",
    },
    "settings.mfa_disable": {"zh-CN": "关闭双因素认证", "en": "Disable two-factor authentication"},
    "settings.mfa_disable_hint": {
        "zh-CN": "关闭后登录将不再要求动态验证码，需输入当前密码和验证码确认。",
        "en": "Disabling removes the one-time code requirement at sign-in; confirm with the current password and a code.",
    },
    "settings.mfa_code": {"zh-CN": "验证码或恢复码", "en": "Verification or recovery code"},
    "settings.mfa_submit_recovery": {"zh-CN": "生成新恢复码", "en": "Generate new codes"},
    "settings.mfa_submit_disable": {"zh-CN": "确认关闭", "en": "Confirm disable"},
    "settings.mfa_setup_hint": {
        "zh-CN": "请在当前会话中于 5 分钟内完成绑定。使用认证器 App 扫描下方二维码，然后输入 App 显示的 6 位验证码。",
        "en": "Complete setup in this session within 5 minutes. Scan the QR code with your authenticator app and enter the 6-digit code.",
    },
    "settings.mfa_manual_toggle": {
        "zh-CN": "无法扫码？手动输入密钥",
        "en": "Cannot scan? Enter the key manually",
    },
    "settings.mfa_secret": {"zh-CN": "密钥", "en": "Secret"},
    "settings.mfa_uri": {"zh-CN": "otpauth 链接", "en": "otpauth link"},
    "settings.mfa_confirm": {"zh-CN": "完成绑定", "en": "Finish binding"},
    "settings.mfa_codes_title": {"zh-CN": "恢复码（仅显示一次）", "en": "Recovery codes (shown once)"},
    "settings.mfa_codes_hint": {
        "zh-CN": "请将恢复码保存在安全位置。每个恢复码只能使用一次，认证器丢失时可替代动态验证码登录。",
        "en": "Store these codes somewhere safe. Each code works once and can replace the one-time code if you lose the authenticator.",
    },
    "settings.audit_retention": {"zh-CN": "审计保留", "en": "Audit retention"},
    "settings.retention_hint": {
        "zh-CN": "每日 03:00（Asia/Shanghai）自动清理；也可立即手动清理。",
        "en": "Cleaned automatically every day at 03:00 Asia/Shanghai; you can also clean up now.",
    },
    "settings.retention_days": {"zh-CN": "保留天数（1-3650）", "en": "Retention days (1-3650)"},
    "settings.save_retention": {"zh-CN": "保存保留天数", "en": "Save retention days"},
    "settings.health_check": {"zh-CN": "数据源健康检查", "en": "Datasource health checks"},
    "settings.health_check_hint": {
        "zh-CN": "按下方间隔对所有启用中的数据源执行 SELECT 1，结果显示在数据源列表；状态仅作运维参考，不影响查询与访问策略。",
        "en": "Runs SELECT 1 against every enabled datasource at the interval below; the result shows on the datasources page. Status is informational only and never affects queries or access policy.",
    },
    "settings.health_interval": {
        "zh-CN": "检查间隔（秒，0 关闭，最小 10）",
        "en": "Check interval (seconds; 0 disables, minimum 10)",
    },
    "settings.save_health": {"zh-CN": "保存健康检查设置", "en": "Save health check settings"},
    "settings.confirm_cleanup": {
        "zh-CN": "将立即删除超过保留期的审计记录，确认？",
        "en": "Audit records past the retention period will be deleted now. Continue?",
    },
    "settings.cleanup_now": {
        "zh-CN": "立即清理过期审计",
        "en": "Clean up expired audit records now",
    },
    "settings.allowlist": {"zh-CN": "来源 IP 白名单", "en": "Source IP allowlist"},
    "settings.allowlist_hint": {
        "zh-CN": (
            "每行一个 IP 或 CIDR（例：192.0.2.0/24、192.168.1.20），最多 50 条；"
            "保存后立即生效，不用改环境变量也不用重启。"
        ),
        "en": (
            "One IP or CIDR per line (for example 192.0.2.0/24 or 192.168.1.20), up to 50 entries. "
            "Changes take effect immediately; no environment change or restart is needed."
        ),
    },
    "settings.export_disabled_allowlist": {
        "zh-CN": "MySQL 导出通道当前未开启（GATEWAY_MYSQL_EXPORT_ENABLED=false），白名单在开启后生效。",
        "en": (
            "The MySQL export channel is disabled (GATEWAY_MYSQL_EXPORT_ENABLED=false); the allowlist "
            "takes effect once it is enabled."
        ),
    },
    "settings.allowlist_empty_note": {
        "zh-CN": "；在此留空并保存会改为全部拒绝",
        "en": "; saving an empty list here changes it to deny all",
    },
    "settings.source_ip_hint": {
        "zh-CN": (
            "判定来源：只有来自 GATEWAY_TRUSTED_PROXIES 网段的连接才采信 X-Forwarded-For，"
            "其余一律取 TCP 对端地址；导出通道始终取 TCP 对端地址，不可伪造。"
        ),
        "en": (
            "Source resolution: X-Forwarded-For is trusted only for connections from "
            "GATEWAY_TRUSTED_PROXIES networks; otherwise the TCP peer address is used. The export "
            "channel always uses the TCP peer address and cannot be spoofed."
        ),
    },
    "settings.save_allowlist": {"zh-CN": "保存白名单", "en": "Save allowlist"},
    "settings.allowlist_missing": {
        "zh-CN": "缺少白名单字段：{fields}",
        "en": "Missing allowlist fields: {fields}",
    },
    "settings.ai_report": {"zh-CN": "AI 审计报告", "en": "AI audit reports"},
    "settings.ai_report_hint": {
        "zh-CN": (
            "开启后按 cron 表达式定时调用大模型生成审计报告（时区 Asia/Shanghai），"
            "统计最近的回看窗口；也可以随时在 AI 报告页手动触发。报告重点分析大批量导出、"
            "危险语句、敏感表访问等高风险行为。"
        ),
        "en": (
            "When enabled, the gateway generates audit reports on a cron schedule (Asia/Shanghai) "
            "over the configured lookback window. Reports can also be triggered manually. Reports "
            "focus on bulk exports, dangerous statements and access to masked (sensitive) tables."
        ),
    },
    "settings.ai_report_enabled": {"zh-CN": "启用定时生成", "en": "Enable scheduled generation"},
    "settings.ai_report_cron": {"zh-CN": "Cron 表达式", "en": "Cron expression"},
    "settings.ai_report_cron_hint": {
        "zh-CN": "5 段格式：分 时 日 月 周，如 0 9 * * * 表示每天 09:00。",
        "en": "Five fields: minute hour day month weekday, e.g. 0 9 * * * means 09:00 daily.",
    },
    "settings.ai_report_lookback": {"zh-CN": "回看窗口（小时，1-720）", "en": "Lookback window (hours, 1-720)"},
    "settings.ai_report_base_url": {"zh-CN": "接口地址", "en": "API base URL"},
    "settings.ai_report_base_url_hint": {
        "zh-CN": "OpenAI 兼容接口，如 https://host/v1（自动追加 /chat/completions）。",
        "en": "OpenAI-compatible API, e.g. https://host/v1 (/chat/completions is appended).",
    },
    "settings.ai_report_model": {"zh-CN": "模型名称", "en": "Model"},
    "settings.ai_report_api_key": {"zh-CN": "API Key", "en": "API key"},
    "settings.ai_report_api_key_set": {
        "zh-CN": "已配置，留空保持不变",
        "en": "Configured; leave blank to keep it",
    },
    "settings.ai_report_api_key_unset": {"zh-CN": "未配置", "en": "Not configured"},
    "settings.ai_report_api_key_reenter": {
        "zh-CN": "出于安全考虑，API Key 不会回填，请重新输入",
        "en": "For security the API key is not echoed back; enter it again",
    },
    "settings.ai_report_clear_key": {
        "zh-CN": "清除已保存的 API Key",
        "en": "Clear the stored API key",
    },
    "settings.ai_report_save": {"zh-CN": "保存 AI 报告设置", "en": "Save AI report settings"},
    "settings.ai_report_prompt": {"zh-CN": "系统提示词（可选）", "en": "System prompt (optional)"},
    "settings.ai_report_prompt_hint": {
        "zh-CN": "留空使用内置默认提示词；最长 4000 字符。用户消息中的统计摘要由系统固定注入。",
        "en": "Leave blank to use the built-in default; up to 4,000 characters. The statistics digest is always injected by the system.",
    },
    "settings.ai_report_prompt_empty": {
        "zh-CN": "留空使用内置默认提示词",
        "en": "Leave blank to use the built-in default prompt",
    },
    "settings.ai_report_prompt_default": {
        "zh-CN": "查看内置默认提示词",
        "en": "Show the built-in default prompt",
    },
    "settings.ai_report_language_hint": {
        "zh-CN": "定时报告的内置提示词语言：{language}（跟随最近一次保存本卡片时的界面语言；自定义提示词不受影响）。",
        "en": "Built-in prompt language for scheduled reports: {language} (follows the UI language used when this card was last saved; a custom prompt overrides it).",
    },
    "settings.ai_report_language_zh": {"zh-CN": "中文", "en": "Chinese"},
    "settings.ai_report_language_en": {"zh-CN": "English", "en": "English"},
    # Error pages
    "error.not_found": {"zh-CN": "未找到", "en": "Not found"},
    "error.request_rejected": {"zh-CN": "请求被拒绝", "en": "Request rejected"},
    "error.bad_parameters": {"zh-CN": "参数不正确", "en": "Invalid parameters"},
    "error.bad_parameters_message": {
        "zh-CN": "请检查表单内容后重试。",
        "en": "Check the form and try again.",
    },
    "error.request_failed": {"zh-CN": "请求失败", "en": "Request failed"},
    "error.page_not_found": {"zh-CN": "页面不存在", "en": "Page not found"},
    "error.page_not_found_message": {
        "zh-CN": "请求的页面不存在。",
        "en": "The requested page does not exist.",
    },
    "error.service_error": {"zh-CN": "服务异常", "en": "Service error"},
    "error.internal_message": {
        "zh-CN": "网关内部错误，请联系管理员。",
        "en": "Gateway internal error; contact the administrator.",
    },
    "error.back_dashboard": {"zh-CN": "返回仪表盘", "en": "Back to dashboard"},
    "error.go_login": {"zh-CN": "前往登录", "en": "Go to sign-in"},
    # Parameterised service errors
    "error.field.required": {
        "zh-CN": "{field}不能为空且长度不超过 {limit}",
        "en": "{field} is required and must be at most {limit} characters",
    },
    "error.field.required_spaced": {
        "zh-CN": "{field} 不能为空且长度不超过 {limit}",
        "en": "{field} is required and must be at most {limit} characters",
    },
    "error.field.invalid": {"zh-CN": "{field}格式错误", "en": "Invalid {field}"},
    "error.datasource.changed_during_probe": {
        "zh-CN": "连接检查期间数据源已变更，请重新加载并核对后再保存。",
        "en": "The datasource changed during the connection test. Reload and review it before saving.",
    },
    "error.datasource.database_list_changed": {
        "zh-CN": "可访问库清单已变更，请重新核对要移除的库后再保存。",
        "en": "The accessible databases changed. Review the databases to remove before saving again.",
    },
    "error.datasource.database_remark_too_long": {
        "zh-CN": "库备注长度不能超过 {limit} 个字符",
        "en": "Database remarks cannot exceed {limit} characters.",
    },
    "error.datasource.invalid_database_remark": {
        "zh-CN": "库备注必须为可访问库对应的文本",
        "en": "Each database remark must be text for an accessible database.",
    },
    "error.datasource.database_name_too_long": {
        "zh-CN": "库名 {name}… 长度不能超过 {limit}",
        "en": "Database name {name}… exceeds {limit} characters",
    },
    "error.datasource.duplicate_database": {
        "zh-CN": "可访问库清单包含重复项：{name}",
        "en": "Duplicate database in the accessible list: {name}",
    },
    "error.datasource.connection_failed": {
        "zh-CN": "连接失败{detail}，请检查地址、账号与网络",
        "en": "Connection failed{detail}; check the host, credentials, and network",
    },
    "error.datasource.error_code": {
        "zh-CN": "（错误码 {errno}）",
        "en": " (error code {errno})",
    },
    "error.datasource.list_failed": {
        "zh-CN": "读取库清单失败{detail}，请检查地址、账号与网络",
        "en": "Failed to read the database list{detail}; check the host, credentials, and network",
    },
    "error.masking.database_outside": {
        "zh-CN": "库 {database} 不在可访问库内",
        "en": "Database {database} is not in the accessible list",
    },
    "error.scope.whole_database_limit": {
        "zh-CN": "库级「全部表」不能超过 {limit} 个，请改用数据源级「全部表」",
        "en": (
            "At most {limit} whole-database grants are allowed; use whole-datasource grants instead"
        ),
    },
    "error.scope.datasource_limit": {
        "zh-CN": "数据源选择不能超过 {limit} 个",
        "en": "At most {limit} datasources can be selected",
    },
    "error.scope.table_limit": {
        "zh-CN": "表选择不能超过 {limit} 张",
        "en": "At most {limit} tables can be selected",
    },
    "error.scope.column_limit": {
        "zh-CN": "字段选择不能超过 {limit} 个",
        "en": "At most {limit} columns can be selected",
    },
    "error.scope.version_conflict": {
        "zh-CN": "授权范围已被其他管理员修改，请核对最新配置后重新确认",
        "en": "The scope was changed by another administrator; review the latest grants and confirm before retrying",
    },
    "error.scope.version_invalid": {
        "zh-CN": "授权版本无效，请刷新页面后重试",
        "en": "Invalid scope version; reload the page and try again",
    },
    "error.scope.confirm_required": {
        "zh-CN": "请先确认最新授权差异后再保存",
        "en": "Review and confirm the latest grant differences before saving",
    },
    "error.auth.ip_not_allowed": {
        "zh-CN": "请求来源 IP 不在允许列表中",
        "en": "The requesting source IP is not in the allowlist",
    },
    "error.auth.missing_token": {
        "zh-CN": "缺少 Bearer Token",
        "en": "Missing bearer token",
    },
    "error.auth.invalid_token": {
        "zh-CN": "Token 无效、已停用或已过期",
        "en": "The token is invalid, disabled, or expired",
    },
    "error.auth.auth_unavailable": {
        "zh-CN": "认证服务暂时不可用，请稍后重试",
        "en": "Authentication is temporarily unavailable; please try again later",
    },
    "error.token.username_required": {
        "zh-CN": "用户名不能为空且长度不超过 {limit}",
        "en": "Username is required and must be at most {limit} characters",
    },
    "error.token.expiry_invalid": {
        "zh-CN": "过期时间格式不正确",
        "en": "The expiration time format is invalid",
    },
    "error.token.expiry_past": {
        "zh-CN": "过期时间必须晚于当前时间",
        "en": "The expiration time must be in the future",
    },
    "error.token.actor_policy_invalid": {
        "zh-CN": "actor_policy 必须是 ignore/require 之一",
        "en": "actor_policy must be one of ignore or require",
    },
    "error.token.missing_datasources": {
        "zh-CN": "授权范围包含不存在的数据源：{ids}",
        "en": "Scope includes datasources that do not exist: {ids}",
    },
    "error.token.kind_invalid": {
        "zh-CN": "token_kind 必须是 access/exchange 之一",
        "en": "token_kind must be one of access or exchange",
    },
    "error.token.exchange_policy_locked": {
        "zh-CN": "换发型 Token 的行为人策略固定为 require，不可改为 ignore",
        "en": "Exchange tokens always require an actor assertion; the policy cannot be set to ignore",
    },
    "error.exchange.ttl_range": {
        "zh-CN": "有效期必须为 1-{max} 分钟",
        "en": "Lifetime must be between 1 and {max} minutes",
    },
    "error.exchange.source_ip_required": {
        "zh-CN": "无法确定申请来源 IP，拒绝签发未绑定来源的短期凭证",
        "en": "Cannot determine the requesting source IP; refusing to issue an unbound short credential",
    },
    "error.exchange.token_required": {
        "zh-CN": "换发端点只接受换发型 Token（token_kind=exchange）",
        "en": "The exchange endpoint only accepts exchange tokens (token_kind=exchange)",
    },
    "error.exchange.access_denied": {
        "zh-CN": "换发型 Token 只能用于换发短期凭证，不能访问数据源",
        "en": "Exchange tokens may only mint short credentials; they cannot access datasources",
    },
    "error.actor.mismatch": {
        "zh-CN": "身份头与短期凭证绑定的行为人不一致",
        "en": "Identity headers do not match the actor bound to this short credential",
    },
    "error.actor.required": {
        "zh-CN": "缺少终端用户身份头（X-BaseWard-Actor-*），代理型 Token 必须携带",
        "en": "Missing end-user identity headers (X-BaseWard-Actor-*); agent tokens must carry them",
    },
    "error.actor.invalid": {
        "zh-CN": "终端用户身份头非法：{field}",
        "en": "Invalid end-user identity header: {field}",
    },
    "error.credential.source_ip_invalid": {
        "zh-CN": "来源 IP 不合法：{value}",
        "en": "Invalid source IP: {value}",
    },
    "error.credential.source_ip_required": {
        "zh-CN": "请填写来源 IP",
        "en": "A source IP is required",
    },
    "error.credential.source_ip_too_many": {
        "zh-CN": "来源 IP 最多 {max} 个",
        "en": "At most {max} source IPs are allowed",
    },
    "error.credential.long_only": {
        "zh-CN": "仅长期凭证支持该操作",
        "en": "This operation is only available for long-term credentials",
    },
    "error.credential.revoked": {
        "zh-CN": "凭证已撤销，无法操作",
        "en": "The credential is revoked and can no longer be changed",
    },
    "error.credential.kind_invalid": {
        "zh-CN": "凭证类型不合法",
        "en": "Invalid credential kind",
    },
    "error.credential.username_required": {
        "zh-CN": "请填写长期凭证的用户名",
        "en": "A username is required for a long-term credential",
    },
    "error.credential.username_invalid": {
        "zh-CN": "用户名只能包含字母、数字、下划线、点和短横线，且以字母、数字或下划线开头，最长 32 位",
        "en": "Username may contain letters, digits, underscores, dots and hyphens, must start with a letter, digit or underscore, and is at most 32 characters",
    },
    "error.credential.username_taken": {
        "zh-CN": "用户名 {name} 已被使用，请更换",
        "en": "Username {name} is already in use; choose another one",
    },
    "error.credential.ttl_days_required": {
        "zh-CN": "长期凭证必须填写有效期（天）",
        "en": "A long-term credential requires a lifetime in days",
    },
    "error.credential.ttl_days_invalid": {
        "zh-CN": "有效期必须是正整数（天）",
        "en": "Lifetime must be a positive integer (days)",
    },
    "error.credential.ttl_days_range": {
        "zh-CN": "有效期必须为 1-{max} 天",
        "en": "Lifetime must be between 1 and {max} days",
    },
    "error.credential.agent_token_no_export": {
        "zh-CN": "代理型 Token（actor_policy=require）不支持签发导出凭证",
        "en": "Agent tokens (actor_policy=require) cannot issue export credentials",
    },
    "error.credential.unmask_disabled": {
        "zh-CN": "非脱敏导出未启用，请先由管理员开启网关开关",
        "en": "Plaintext export is disabled; an administrator must enable the gateway switch first",
    },
    "error.credential.unmask_token_denied": {
        "zh-CN": "当前 Token 未获得非脱敏导出能力",
        "en": "This token has not been granted the plaintext export capability",
    },
    "error.allowlist.invalid": {
        "zh-CN": (
            "白名单条目非法：{entries}；每行一个 IP 或 CIDR，例如 192.0.2.0/24 或 192.168.1.20"
        ),
        "en": (
            "Invalid allowlist entries: {entries}; use one IP or CIDR per line, for example "
            "192.0.2.0/24 or 192.168.1.20"
        ),
    },
    "error.allowlist.too_many": {
        "zh-CN": "{label}白名单最多 {limit} 条，当前 {count} 条",
        "en": "The {label} allowlist accepts at most {limit} entries; currently {count}",
    },
    "error.allowlist.too_long": {
        "zh-CN": "{label}白名单规范化后 {length} 字符，超出 {limit} 上限，请合并网段",
        "en": (
            "The normalized {label} allowlist is {length} characters, over the {limit} limit; "
            "merge networks to shorten it"
        ),
    },
    "error.allowlist.host_bits": {
        "zh-CN": "{item}（网段含主机位，请写起始地址）",
        "en": "{item} (network has host bits; write the network address)",
    },
    "error.allowlist.more_items": {
        "zh-CN": "等 {n} 项",
        "en": "and {n} more",
    },
    # AI audit reports
    "error.aireport.cron_invalid": {
        "zh-CN": "Cron 表达式不合法：{error}",
        "en": "Invalid cron expression: {error}",
    },
    "error.aireport.cron_never_fires": {
        "zh-CN": "Cron 表达式在未来一年内不会触发，请检查日期/月份组合",
        "en": "The cron expression will not fire within the next year; check the date and month fields",
    },
    "error.aireport.lookback_range": {
        "zh-CN": "回看窗口必须为 1-{max} 小时",
        "en": "Lookback window must be between 1 and {max} hours",
    },
    "error.aireport.base_url_too_long": {
        "zh-CN": "接口地址不能超过 {limit} 字符",
        "en": "API base URL cannot exceed {limit} characters",
    },
    "error.aireport.base_url_invalid": {
        "zh-CN": "接口地址必须是 http(s) URL",
        "en": "API base URL must be an http(s) URL",
    },
    "error.aireport.model_too_long": {
        "zh-CN": "模型名称不能超过 {limit} 字符",
        "en": "Model name cannot exceed {limit} characters",
    },
    "error.aireport.api_key_too_long": {
        "zh-CN": "API Key 不能超过 {limit} 字符",
        "en": "API key cannot exceed {limit} characters",
    },
    "error.aireport.prompt_too_long": {
        "zh-CN": "自定义提示词不能超过 {limit} 字符",
        "en": "Custom prompt cannot exceed {limit} characters",
    },
    "error.aireport.incomplete": {
        "zh-CN": "启用定时生成前，请先完整填写接口地址、模型与 API Key",
        "en": "Fill in the API base URL, model, and API key before enabling scheduled generation",
    },
    "error.aireport.period_order": {
        "zh-CN": "开始时间必须早于结束时间",
        "en": "The start time must be earlier than the end time",
    },
    "error.aireport.period_range": {
        "zh-CN": "手动报告的统计窗口最长 {days} 天",
        "en": "Manual report windows are limited to {days} days",
    },
    "error.aireport.not_configured": {
        "zh-CN": "AI 报告尚未配置完成，请先在设置页填写接口地址、模型与 API Key",
        "en": "AI reports are not configured yet; fill in the API base URL, model, and API key on the settings page first",
    },
    "error.aireport.not_found": {
        "zh-CN": "报告不存在",
        "en": "Report not found",
    },
    "error.aireport.content_missing": {
        "zh-CN": "报告内容不存在",
        "en": "Report content not found",
    },
    # Scope summaries (also consumed by MCP responses)
    "scope.summary.broken": {
        "zh-CN": "配置异常（拒绝全部）",
        "en": "Misconfigured (deny all)",
    },
    "scope.summary.all": {"zh-CN": "全部", "en": "All"},
    "scope.summary.datasources": {"zh-CN": "数据源 {n}", "en": "Datasources {n}"},
    "scope.summary.datasources_all": {"zh-CN": "数据源 全部", "en": "Datasources: all"},
    "scope.summary.tables_all_datasources": {
        "zh-CN": "表 全部({n} 个数据源)",
        "en": "Tables: all ({n} datasources)",
    },
    "scope.summary.tables_all_and_explicit": {
        "zh-CN": "表 全部({n} 个数据源) + 指定 {m}",
        "en": "Tables: all ({n} datasources) + {m} selected",
    },
    "scope.summary.tables": {"zh-CN": "表 {n}", "en": "Tables {n}"},
    "scope.summary.tables_all": {"zh-CN": "表 全部", "en": "Tables: all"},
    "scope.summary.whole_databases": {
        "zh-CN": "整库 {n} 个",
        "en": "Whole databases: {n}",
    },
    "scope.summary.columns": {"zh-CN": "字段 {n}", "en": "Columns {n}"},
    "scope.summary.columns_all": {"zh-CN": "字段 全部", "en": "Columns: all"},
    # Allowlist descriptions
    "allowlist.source_db_entries": {
        "zh-CN": "当前生效：本页已保存的 {n} 条（{saved}）",
        "en": "Active: {n} entries saved on this page ({saved})",
    },
    "allowlist.source_db_empty": {
        "zh-CN": "本页已保存过且为空（{saved}）；当前拒绝所有连接",
        "en": "Saved as empty on this page ({saved}); all connections are currently denied",
    },
    "allowlist.source_env_entries": {
        "zh-CN": "当前生效：环境变量 {env} 的 {n} 条；本页保存后改按本页的值",
        "en": "Active: {n} entries from environment variable {env}; saving this page switches to its value",
    },
    "allowlist.source_allow_all": {
        "zh-CN": "当前不限制来源 IP（{env} 也为空）",
        "en": "Source IP is currently unrestricted ({env} is also empty)",
    },
    "allowlist.source_deny_all": {
        "zh-CN": "当前拒绝所有连接（{env} 也为空）",
        "en": "All connections are currently denied ({env} is also empty)",
    },
    # Dynamic JS text
    "js.copy_done": {"zh-CN": "已复制", "en": "Copied"},
    "js.copy_failed": {
        "zh-CN": "复制失败，请手动复制：",
        "en": "Copy failed; copy manually:",
    },
    "js.db_count": {
        "zh-CN": "显示 {visible}/{total} · 已选 {selected} · 有备注 {noted} · 无备注 {missing}",
        "en": "Showing {visible}/{total} · Selected {selected} · With remarks {noted} · Without remarks {missing}",
    },
    "js.db_bad_row": {
        "zh-CN": "格式错误或备注超过 256 个字符",
        "en": "Invalid format or remark exceeds 256 characters",
    },
    "js.db_duplicate_row": {"zh-CN": "库名重复，已跳过", "en": "Duplicate database name; skipped"},
    "js.db_not_selected": {"zh-CN": "未匹配已选库", "en": "No matching selected database"},
    "js.db_erase": {"zh-CN": "清空备注", "en": "Clear remark"},
    "js.db_preview_count": {
        "zh-CN": "可应用 {n} 条，跳过 {skipped} 条",
        "en": "Ready to apply: {n} · Skipped: {skipped}",
    },
    "js.db_applied": {
        "zh-CN": "已应用 {n} 条，请保存表单。",
        "en": "Applied {n} remarks. Save the form to finish.",
    },
    "js.db_loading": {"zh-CN": "正在读取…", "en": "Loading…"},
    "js.db_loaded": {"zh-CN": "已读取 {n} 个库", "en": "Loaded {n} databases"},
    "js.db_unavailable": {"zh-CN": "本次未读到", "en": "Missing from refresh"},
    "js.db_retained": {
        "zh-CN": "另有 {n} 个已选库本次未读到，已保留勾选和备注，请核对",
        "en": "Kept {n} selected databases missing from this refresh. Review their selections and remarks.",
    },
    "js.db_refresh_changed": {
        "zh-CN": "连接参数已更改，请重新读取库清单",
        "en": "Connection settings changed. Load the database list again.",
    },
    "js.db_load_failed": {
        "zh-CN": "读取库清单失败，请检查网络或连接参数",
        "en": "Failed to load databases; check the network or connection settings",
    },
    "js.db_select_first": {"zh-CN": "至少选择一个可访问库", "en": "Select at least one accessible database"},
    "js.db_default_required": {"zh-CN": "请选择默认库", "en": "Select a default database"},
    "js.db_placeholder": {
        "zh-CN": "（先勾选可访问库）",
        "en": "(select accessible databases first)",
    },
    "js.suggest_truncated": {
        "zh-CN": "匹配较多，仅显示前 50 条，请输入更精确的关键词。",
        "en": "Too many matches; showing the first 50. Enter a more specific keyword.",
    },
    "js.suggest_empty_table": {
        "zh-CN": "没有匹配的表名，可直接手动输入。",
        "en": "No matching table names; type one manually.",
    },
    "js.suggest_empty_column": {
        "zh-CN": "没有匹配的字段名，可直接手动输入。",
        "en": "No matching column names; type one manually.",
    },
    "js.suggest_need_database": {
        "zh-CN": "请先填写库名后再选择字段。",
        "en": "Enter a database name before selecting columns.",
    },
    "js.suggest_need_table": {
        "zh-CN": "请先填写表名后再选择字段。",
        "en": "Enter a table name before selecting columns.",
    },
    "js.suggest_loading": {"zh-CN": "正在加载…", "en": "Loading…"},
    "js.suggest_failed": {
        "zh-CN": "元数据加载失败，可直接手动输入。",
        "en": "Failed to load metadata; type values manually.",
    },
    "js.list_separator": {"zh-CN": "、", "en": ", "},
    "js.db_load_failed_short": {
        "zh-CN": "读取库清单失败",
        "en": "Failed to load the database list",
    },
    # Scope picker (token edit / new token)
    "js.scope.close": {"zh-CN": "关闭", "en": "Close"},
    "js.scope.apply": {"zh-CN": "应用", "en": "Apply"},
    "js.scope.cancel": {"zh-CN": "取消", "en": "Cancel"},
    "js.scope.delete": {"zh-CN": "删除", "en": "Delete"},
    "js.scope.copy": {"zh-CN": "复制", "en": "Copy"},
    "js.scope.prev": {"zh-CN": "上一页", "en": "Previous"},
    "js.scope.next": {"zh-CN": "下一页", "en": "Next"},
    "js.scope.search": {"zh-CN": "搜索", "en": "Search"},
    "js.scope.verify": {"zh-CN": "校验", "en": "Validate"},
    "js.scope.loading": {"zh-CN": "正在加载…", "en": "Loading…"},
    "js.scope.load_more": {"zh-CN": "加载更多", "en": "Load more"},
    "js.scope.show_more_selected": {
        "zh-CN": "显示更多已选",
        "en": "Show more selected",
    },
    "js.scope.pick_current": {"zh-CN": "选择当前结果", "en": "Select current results"},
    "js.scope.unpick_current": {
        "zh-CN": "取消当前结果",
        "en": "Deselect current results",
    },
    "js.scope.invert_current": {
        "zh-CN": "反选当前结果",
        "en": "Invert current results",
    },
    "js.scope.clear_selected": {"zh-CN": "清空已选", "en": "Clear selection"},
    "js.scope.grant_all_tables": {"zh-CN": "改为全部表", "en": "Switch to all tables"},
    "js.scope.results_tab": {"zh-CN": "搜索结果", "en": "Search results"},
    "js.scope.selected_tab": {"zh-CN": "已选 ({n})", "en": "Selected ({n})"},
    "js.scope.selected_tables": {"zh-CN": "已选 {n} 张表", "en": "{n} tables selected"},
    "js.scope.selected_columns": {
        "zh-CN": "已选 {n} 个字段",
        "en": "{n} columns selected",
    },
    "js.scope.datasource_number": {
        "zh-CN": "数据源 #{id}",
        "en": "Datasource #{id}",
    },
    "js.scope.missing_meta": {
        "zh-CN": "已不存在或配置异常",
        "en": "Missing or misconfigured",
    },
    "js.scope.needs_attention": {"zh-CN": "需处理", "en": "Needs attention"},
    "js.scope.missing_note": {
        "zh-CN": "该数据源已不存在，请取消勾选后保存。",
        "en": "This datasource no longer exists; uncheck it before saving.",
    },
    "js.scope.missing_mode": {"zh-CN": "已不存在", "en": "Missing"},
    "js.scope.mode_unselected": {"zh-CN": "未选择", "en": "Not selected"},
    "js.scope.mode_all_tables": {"zh-CN": "全部表", "en": "All tables"},
    "js.scope.mode_all_tables_note": {
        "zh-CN": "包含以后新增的表；不能再单独限制字段。",
        "en": "Includes tables added later; columns cannot be restricted separately.",
    },
    "js.scope.mode_no_tables": {"zh-CN": "无表权限", "en": "No table access"},
    "js.scope.mode_no_tables_note": {
        "zh-CN": "该数据源下所有表都会被拒绝，仅保留数据源授权。",
        "en": "All tables on this datasource are denied; only the datasource grant remains.",
    },
    "js.scope.whole_and_list": {
        "zh-CN": "整库 {db} 个库 · 指定 {tables} 张表",
        "en": "Whole databases: {db} · tables: {tables}",
    },
    "js.scope.list_only": {"zh-CN": "指定 {tables} 张表", "en": "Tables: {tables}"},
    "js.scope.whole_list_note": {
        "zh-CN": "整库放行的库包含以后新增的表；另有 {tables} 张指定表限制了字段。",
        "en": (
            "Whole-database grants include tables added later; "
            "{tables} selected tables have column restrictions."
        ),
    },
    "js.scope.field_note": {
        "zh-CN": "其中 {tables} 张表限制了字段。",
        "en": "{tables} of these tables have column restrictions.",
    },
    "js.scope.fields_open_note": {
        "zh-CN": "未限制字段的表默认开放全部字段。",
        "en": "Tables without column restrictions expose all columns.",
    },
    "js.scope.summary_all": {
        "zh-CN": "全部数据源 · 全部表 · 全部字段",
        "en": "All datasources · all tables · all columns",
    },
    "js.scope.summary_all_note": {
        "zh-CN": "包含以后新增的数据源、表与字段，权限最大。",
        "en": "Includes datasources, tables, and columns added later; widest access.",
    },
    "js.scope.summary_selected": {
        "zh-CN": "已选择 {n} 个数据源",
        "en": "{n} datasources selected",
    },
    "js.scope.summary_none": {
        "zh-CN": "尚未选择数据源",
        "en": "No datasource selected",
    },
    "js.scope.counts": {
        "zh-CN": (
            "表：全部 {all} 个数据源 · 整库 {dbs} 个库 · 指定 {tables} 张（{list_ds} 个数据源）"
            " · 无权限 {none} 个；字段：指定 {cols} 个（涉及 {field_tables} 张表）"
        ),
        "en": (
            "Tables: all {all} datasources · whole databases {dbs} · selected {tables} "
            "({list_ds} datasources) · no access {none}; columns: {cols} selected "
            "({field_tables} tables)"
        ),
    },
    "js.scope.warn_no_ds": {
        "zh-CN": "指定模式下至少需要选择一个数据源，否则无法保存。",
        "en": "Select at least one datasource in specified mode; otherwise the scope cannot be saved.",
    },
    "js.scope.warn_none": {
        "zh-CN": "有 {n} 个数据源设为无表权限，其下所有查询都会被拒绝。",
        "en": "{n} datasources have no table access; all queries on them will be denied.",
    },
    "js.scope.warn_missing": {
        "zh-CN": "有 {n} 个已选数据源已不存在，请取消勾选后保存。",
        "en": "{n} selected datasources no longer exist; uncheck them before saving.",
    },
    "js.scope.limits": {
        "zh-CN": "上限：数据源 {ds} · 表 {tables} · 字段 {columns}",
        "en": "Limits: {ds} datasources · {tables} tables · {columns} columns",
    },
    "js.scope.limits_current": {
        "zh-CN": "（当前已选 {tables} 张表、{columns} 个字段）",
        "en": " (currently {tables} tables, {columns} columns selected)",
    },
    "js.scope.validate_no_ds": {
        "zh-CN": "请至少选择一个数据源，或改为「全部数据源」。",
        "en": 'Select at least one datasource, or switch to "all datasources".',
    },
    "js.scope.validate_ds_limit": {
        "zh-CN": "数据源选择不能超过 {limit} 个。",
        "en": "At most {limit} datasources can be selected.",
    },
    "js.scope.validate_table_limit": {
        "zh-CN": "表选择不能超过 {limit} 张。",
        "en": "At most {limit} tables can be selected.",
    },
    "js.scope.validate_column_limit": {
        "zh-CN": "字段选择不能超过 {limit} 个。",
        "en": "At most {limit} columns can be selected.",
    },
    "js.scope.validate_payload": {
        "zh-CN": "授权范围过大，请减少表或字段选择。",
        "en": "Scope is too large; select fewer tables or columns.",
    },
    "js.scope.confirm_all": {
        "zh-CN": "改为「全部数据源」会放开当前所有限制，并包含以后新增的数据源、表与字段。确认继续？",
        "en": (
            'Switching to "all datasources" removes all current restrictions and includes '
            "datasources, tables, and columns added later. Continue?"
        ),
    },
    "js.scope.confirm_unselect": {
        "zh-CN": "取消选择「{name}」会清除该数据源下的整库、表与字段选择。确认继续？",
        "en": 'Unchecking "{name}" clears its whole-database, table, and column selections. Continue?',
    },
    "js.scope.confirm_all_tables": {
        "zh-CN": "改为「全部表」会清除该数据源下已选的 {n} 张表、整库授权与字段限制。确认继续？",
        "en": (
            'Switching to "all tables" clears {n} selected tables, whole-database grants, '
            "and column restrictions on this datasource. Continue?"
        ),
    },
    "js.scope.confirm_invert": {
        "zh-CN": "反选数据源会清除被取消勾选的数据源下的整库、表与字段选择。确认继续？",
        "en": (
            "Inverting datasources clears whole-database, table, and column selections "
            "on the unchecked datasources. Continue?"
        ),
    },
    "js.scope.confirm_clear": {
        "zh-CN": "清空后会取消所有已选数据源及其整库、表、字段选择。确认继续？",
        "en": (
            "Clearing removes all selected datasources and their whole-database, table, "
            "and column selections. Continue?"
        ),
    },
    "js.scope.table_picker_title": {
        "zh-CN": "选择表 · {name}",
        "en": "Select tables · {name}",
    },
    "js.scope.table_picker_subtitle": {
        "zh-CN": "默认库：{db}；支持按表名或字段名搜索。",
        "en": "Default database: {db}; search by table or column name.",
    },
    "js.scope.not_set": {"zh-CN": "未设置", "en": "not set"},
    "js.scope.mode_all_tables_short": {
        "zh-CN": "含以后新增，不能再限制字段",
        "en": "Includes future tables; columns cannot be restricted",
    },
    "js.scope.mode_list_tables": {"zh-CN": "指定表", "en": "Selected tables"},
    "js.scope.mode_list_tables_short": {
        "zh-CN": "逐张选择，可再限制字段",
        "en": "Pick tables individually; columns can be restricted",
    },
    "js.scope.search_tables_placeholder": {
        "zh-CN": "搜索表名 / 注释 / 字段名",
        "en": "Search table name / comment / column name",
    },
    "js.scope.match_table": {"zh-CN": "仅匹配表名", "en": "Match table names only"},
    "js.scope.match_column": {
        "zh-CN": "表名或字段名",
        "en": "Table or column names",
    },
    "js.scope.badge_columns": {"zh-CN": "字段 {n}", "en": "Columns {n}"},
    "js.scope.field_button": {"zh-CN": "字段", "en": "Columns"},
    "js.scope.no_matching_tables": {
        "zh-CN": "没有匹配的表。",
        "en": "No matching tables.",
    },
    "js.scope.no_tables": {
        "zh-CN": "该数据源下没有可授权的表。",
        "en": "This datasource has no grantable tables.",
    },
    "js.scope.total_tables": {"zh-CN": "共 {total} 张表", "en": "{total} tables"},
    "js.scope.total_tables_loaded": {
        "zh-CN": "共 {total} 张表，已加载 {loaded}",
        "en": "{total} tables, {loaded} loaded",
    },
    "js.scope.none_selected_tables": {
        "zh-CN": "尚未选择任何表。",
        "en": "No tables selected.",
    },
    "js.scope.all_databases": {"zh-CN": "全部库", "en": "All databases"},
    "js.scope.load_failed": {
        "zh-CN": "加载失败：{error}",
        "en": "Load failed: {error}",
    },
    "js.scope.confirm_draft_all": {
        "zh-CN": "改为「全部表」会清除当前已选的 {n} 张表及字段限制。确认继续？",
        "en": (
            'Switching to "all tables" clears {n} selected tables and their column '
            "restrictions. Continue?"
        ),
    },
    "js.scope.draft_all_note": {
        "zh-CN": "该数据源授权全部表（含以后新增），不能单独限制字段。",
        "en": (
            "This datasource grants all tables (including future ones); "
            "columns cannot be restricted separately."
        ),
    },
    "js.scope.draft_apply_all": {
        "zh-CN": "改为「全部表」会清除该数据源已选的 {n} 张表、整库授权及字段限制。确认继续？",
        "en": (
            'Switching to "all tables" clears {n} selected tables, whole-database grants, '
            "and column restrictions on this datasource. Continue?"
        ),
    },
    "js.scope.confirm_no_tables": {
        "zh-CN": "未选择任何表，该数据源将保存为「无表权限」，其下所有查询都会被拒绝。确认继续？",
        "en": (
            'No tables selected: this datasource will be saved with "no table access", '
            "and all queries on it will be denied. Continue?"
        ),
    },
    "js.scope.confirm_narrow_dbs": {
        "zh-CN": "库 {dbs} 已整库放行，改为指定表会把该库收窄到所选表。确认继续？",
        "en": (
            "Databases {dbs} are granted whole; switching to selected tables narrows them "
            "to the selected tables. Continue?"
        ),
    },
    "js.scope.confirm_clear_draft": {
        "zh-CN": "清空已选的 {n} 张表及字段限制？",
        "en": "Clear the {n} selected tables and their column restrictions?",
    },
    "js.scope.field_picker_title": {
        "zh-CN": "选择字段 · {target}",
        "en": "Select columns · {target}",
    },
    "js.scope.field_picker_subtitle": {
        "zh-CN": "数据源：{name}",
        "en": "Datasource: {name}",
    },
    "js.scope.all_columns": {"zh-CN": "全部字段", "en": "All columns"},
    "js.scope.all_columns_short": {
        "zh-CN": "默认，含以后新增字段",
        "en": "Default; includes future columns",
    },
    "js.scope.list_columns": {"zh-CN": "指定字段", "en": "Selected columns"},
    "js.scope.list_columns_short": {
        "zh-CN": "仅授权勾选的字段",
        "en": "Only checked columns are granted",
    },
    "js.scope.search_columns_placeholder": {
        "zh-CN": "搜索字段名 / 注释",
        "en": "Search column name / comment",
    },
    "js.scope.no_matching_columns": {
        "zh-CN": "没有匹配的字段。",
        "en": "No matching columns.",
    },
    "js.scope.no_columns": {
        "zh-CN": "该表没有可读取的字段。",
        "en": "This table has no readable columns.",
    },
    "js.scope.sensitive": {"zh-CN": "敏感", "en": "Sensitive"},
    "js.scope.total_columns": {"zh-CN": "共 {total} 个字段", "en": "{total} columns"},
    "js.scope.total_columns_loaded": {
        "zh-CN": "共 {total} 个字段，已加载 {loaded}",
        "en": "{total} columns, {loaded} loaded",
    },
    "js.scope.require_one_column": {
        "zh-CN": "指定字段时至少需要选择 1 个字段，或改为「全部字段」。",
        "en": 'When selecting columns, choose at least one, or switch to "all columns".',
    },
    "js.scope.confirm_clear_columns": {
        "zh-CN": "清空已选的 {n} 个字段？",
        "en": "Clear the {n} selected columns?",
    },
    "js.scope.import_title": {
        "zh-CN": "清单导入 · {name}",
        "en": "Import list · {name}",
    },
    "js.scope.import_subtitle": {
        "zh-CN": "每行一条：库.表、库.表.字段，或只写表名（使用默认库）。最多 {limit} 行。",
        "en": (
            "One entry per line: database.table, database.table.column, or just a table name "
            "(uses the default database). Up to {limit} lines."
        ),
    },
    "js.scope.import_placeholder": {
        "zh-CN": "例如：\n{lines}",
        "en": "Example:\n{lines}",
    },
    "js.scope.import_invalid_lines": {
        "zh-CN": "第 {lines} 行格式不正确。",
        "en": "Invalid format on line(s) {lines}.",
    },
    "js.scope.import_empty": {
        "zh-CN": "没有可导入的条目。",
        "en": "Nothing to import.",
    },
    "js.scope.import_too_many": {
        "zh-CN": "条目超过 {limit} 条，请分批导入。",
        "en": "More than {limit} entries; import in batches.",
    },
    "js.scope.import_validating": {
        "zh-CN": "正在校验 {n} 条…",
        "en": "Validating {n} entries…",
    },
    "js.scope.import_ok": {
        "zh-CN": "校验通过 {n} 条，已加入本次选择。",
        "en": "{n} entries validated and added to this selection.",
    },
    "js.scope.import_missing": {
        "zh-CN": "以下 {n} 条在数据源中不存在：",
        "en": "The following {n} entries do not exist in the datasource:",
    },
    "js.scope.show_first_50": {
        "zh-CN": "仅显示前 50 条。",
        "en": "Showing the first 50.",
    },
    "js.scope.import_failed": {
        "zh-CN": "校验失败：{error}",
        "en": "Validation failed: {error}",
    },
    "js.scope.confirm_import_narrow": {
        "zh-CN": "导入后该数据源将从「全部表 / 整库放行」改为「指定 {n} 张表」。确认继续？",
        "en": (
            'After import this datasource switches from "all tables / whole-database" '
            "to {n} selected tables. Continue?"
        ),
    },
    "js.scope.copied_applied": {
        "zh-CN": "已应用：{label}。请确认预览后保存。",
        "en": "Applied {label}. Review the preview, then save.",
    },
    "js.scope.copy_title": {
        "zh-CN": "复制已有 Token 的授权范围",
        "en": "Copy scope from an existing token",
    },
    "js.scope.copy_subtitle": {
        "zh-CN": "选择一个 Token，把它的范围复制到当前编辑器（不会修改被复制的 Token）。",
        "en": (
            "Choose a token to copy its scope into this editor "
            "(the copied token is not modified)."
        ),
    },
    "js.scope.copy_loading": {
        "zh-CN": "正在加载 Token 列表…",
        "en": "Loading tokens…",
    },
    "js.scope.copy_empty": {
        "zh-CN": "暂无可复制的 Token。",
        "en": "No token to copy.",
    },
    "js.scope.enabled": {"zh-CN": "启用", "en": "Enabled"},
    "js.scope.disabled": {"zh-CN": "停用", "en": "Disabled"},
    "js.scope.current_token": {"zh-CN": "当前 Token", "en": "Current token"},
    "js.scope.confirm_copy_token": {
        "zh-CN": "用「{name}」的范围替换当前选择？",
        "en": 'Replace the current selection with the scope of "{name}"?',
    },
    "js.scope.copy_failed": {
        "zh-CN": "复制失败：{error}",
        "en": "Copy failed: {error}",
    },
    "js.scope.storage_failed": {
        "zh-CN": "保存模板失败：浏览器本地存储不可用。",
        "en": "Failed to save the template: browser local storage is unavailable.",
    },
    "js.scope.template_title": {"zh-CN": "授权范围模板", "en": "Scope templates"},
    "js.scope.template_subtitle": {
        "zh-CN": "模板保存在本机浏览器，只用于快速填充，不会上传。",
        "en": "Templates are stored in this browser for quick filling only and are never uploaded.",
    },
    "js.scope.template_name_placeholder": {
        "zh-CN": "模板名称",
        "en": "Template name",
    },
    "js.scope.template_save": {
        "zh-CN": "保存当前范围",
        "en": "Save current scope",
    },
    "js.scope.template_empty": {"zh-CN": "暂无模板。", "en": "No templates yet."},
    "js.scope.untitled": {"zh-CN": "未命名", "en": "Untitled"},
    "js.scope.template_stats": {
        "zh-CN": "数据源 {ds} · 表 {tables} · 字段 {columns}",
        "en": "Datasources {ds} · tables {tables} · columns {columns}",
    },
    "js.scope.confirm_template_apply": {
        "zh-CN": "用模板「{name}」替换当前选择？",
        "en": 'Replace the current selection with template "{name}"?',
    },
    "js.scope.template_label": {"zh-CN": "模板「{name}」", "en": 'Template "{name}"'},
    "js.scope.confirm_template_delete": {
        "zh-CN": "删除模板「{name}」？",
        "en": 'Delete template "{name}"?',
    },
    "js.scope.template_name_required": {
        "zh-CN": "请填写模板名称。",
        "en": "Enter a template name.",
    },
    "js.scope.preview_all_tables": {
        "zh-CN": "全部表（含以后新增）",
        "en": "All tables (including future ones)",
    },
    "js.scope.preview_whole": {
        "zh-CN": "整库放行 {n} 个库（含以后新增）",
        "en": "{n} whole databases (including future tables)",
    },
    "js.scope.preview_list": {"zh-CN": "指定 {n} 张表", "en": "{n} selected tables"},
    "js.scope.preview_title": {"zh-CN": "授权范围预览", "en": "Scope preview"},
    "js.scope.check": {"zh-CN": "模拟检查 SQL", "en": "Check SQL"},
    "js.scope.check_error": {"zh-CN": "模拟检查失败，请重试。", "en": "Check failed. Please retry."},
    "js.scope.no_source": {"zh-CN": "没有已启用的数据源。", "en": "No enabled datasources."},
    "js.scope.check_hint": {
        "zh-CN": "按当前草稿模拟有效访问凭证的 MCP 查询。只检查网关策略和脱敏规则，必要时读取字段元数据，不执行输入的 SQL。",
        "en": "Check gateway policies and masking for an authenticated MCP query using this draft. May read column metadata. Your SQL is never executed.",
    },
    "js.scope.source": {"zh-CN": "数据源", "en": "Datasource"},
    "js.scope.database": {"zh-CN": "数据库", "en": "Database"},
    "js.scope.allowed": {"zh-CN": "网关策略允许", "en": "Allowed by gateway policy"},
    "js.scope.denied": {"zh-CN": "网关策略拒绝", "en": "Denied by gateway policy"},
    "js.scope.rewritten": {"zh-CN": "已按授权范围改写通配符。", "en": "Wildcards rewritten to match the scope."},
    "js.scope.masked": {"zh-CN": "预计脱敏字段", "en": "Expected masked columns"},
    "js.scope.no_mask": {"zh-CN": "未命中脱敏规则。", "en": "No masking rules matched."},
    "js.scope.unknown_mask": {
        "zh-CN": "无法确定完整的输出字段，请明确列出字段后重新检查脱敏规则。",
        "en": "Output columns are uncertain. List columns explicitly to check masking.",
    },
    "js.scope.strategy_mask": {"zh-CN": "掩码", "en": "Mask"},
    "js.scope.strategy_null": {"zh-CN": "置空", "en": "Null"},
    "js.scope.strategy_hash": {"zh-CN": "哈希", "en": "Hash"},
    "js.scope.diff": {"zh-CN": "与已保存的授权配置对比", "en": "Changes to saved grants"},
    "js.scope.conflict_diff": {
        "zh-CN": "最新已保存授权与本地草稿的差异",
        "en": "Differences between the latest saved grants and your draft",
    },
    "js.scope.conflict_same": {
        "zh-CN": "本地草稿与最新已保存授权一致。",
        "en": "Your draft matches the latest saved grants.",
    },
    "js.scope.conflict_required": {
        "zh-CN": "请先确认最新授权差异后再保存。",
        "en": "Review and confirm the latest grant differences before saving.",
    },
    "js.scope.added": {"zh-CN": "新增授权项（{n}）", "en": "Added grants ({n})"},
    "js.scope.removed": {"zh-CN": "移除授权项（{n}）", "en": "Removed grants ({n})"},
    "js.scope.global": {"zh-CN": "全部数据源 · 全部库表和字段", "en": "All datasources, databases, tables and columns"},
    "js.scope.none": {"zh-CN": "未授权任何表", "en": "No tables granted"},
    "js.scope.broken": {"zh-CN": "授权配置异常，拒绝全部访问", "en": "Invalid scope, all access denied"},
    "js.scope.invalid_snapshot": {
        "zh-CN": "授权数据不完整或格式错误，无法应用。请重新加载或选择其他授权。",
        "en": "Incomplete or invalid grants. Reload the page or select a different scope.",
    },
    "js.scope.widening": {"zh-CN": "保存后将扩大访问范围", "en": "Saving will expand access"},
    "js.scope.more_rows": {"zh-CN": "继续显示（剩余 {n} 项）", "en": "Show more ({n} left)"},
    "js.scope.preview_subtitle": {
        "zh-CN": "以下为当前授权草稿。实际访问还受数据源状态、开放库和查询策略限制。",
        "en": "Draft grants are subject to datasource availability, exposed databases and query policies.",
    },
    "js.scope.preview_all": {
        "zh-CN": "全部数据源 · 全部开放库 · 全部表 · 全部字段（包含以后新增的对象）。",
        "en": "All datasources, exposed databases, tables and columns, including future objects.",
    },
    "js.scope.preview_no_ds": {
        "zh-CN": "尚未选择任何数据源。",
        "en": "No datasource selected.",
    },
    "js.scope.whole_db_suffix": {
        "zh-CN": "{db}.*（整库）",
        "en": "{db}.* (whole database)",
    },
    "js.scope.column_suffix": {
        "zh-CN": "（字段 {n} 个）",
        "en": " ({n} columns)",
    },
    "js.scope.show_first_100": {
        "zh-CN": "仅显示前 100 张表。",
        "en": "Showing the first 100 tables.",
    },
    "js.scope.confirm_reset": {
        "zh-CN": "将放弃当前所有限制，改为「全部数据源 · 全部表 · 全部字段」。确认继续？",
        "en": (
            'This discards all current restrictions and switches to "all datasources · '
            'all tables · all columns". Continue?'
        ),
    },
    "js.scope.confirm_expand": {
        "zh-CN": "本次保存相比原范围会新增访问权限（数据源 / 表 / 字段）。确认保存？",
        "en": "Compared with the current scope, this save adds access (datasources / tables / columns). Save anyway?",
    },
    "js.scope.confirm_save_none": {
        "zh-CN": "有 {n} 个数据源保存为「无表权限」，其下所有查询都会被拒绝。确认保存？",
        "en": (
            '{n} datasources will be saved with "no table access"; '
            "all queries on them will be denied. Save anyway?"
        ),
    },
    # Admin RBAC and account management
    "nav.access": {"zh-CN": "用户访问", "en": "User access"},
    "nav.admins": {"zh-CN": "管理员", "en": "Admins"},
    "page.admins": {"zh-CN": "管理员", "en": "Administrators"},
    "admin.role.super_admin": {"zh-CN": "超级管理员", "en": "Super admin"},
    "admin.role.operator": {"zh-CN": "操作员", "en": "Operator"},
    "admin.role.auditor": {"zh-CN": "审计员", "en": "Auditor"},
    "admin.create_title": {"zh-CN": "新建管理员", "en": "Create administrator"},
    "admin.create_hint": {
        "zh-CN": "超级管理员拥有全部权限并可授权明文导出；操作员管理数据源、Token、凭证、脱敏与手动报告；审计员只读查看列表、审计与报表，并可自助改密和绑定 MFA。",
        "en": "Super admins have full access and can grant plaintext export. Operators manage datasources, tokens, credentials, masking and manual reports. Auditors have read-only access to lists, audit logs and reports, plus self-service password and MFA.",
    },
    "admin.username": {"zh-CN": "用户名", "en": "Username"},
    "admin.role": {"zh-CN": "角色", "en": "Role"},
    "admin.initial_password": {"zh-CN": "初始密码", "en": "Initial password"},
    "admin.confirm_password": {"zh-CN": "确认密码", "en": "Confirm password"},
    "admin.new_password": {"zh-CN": "新密码", "en": "New password"},
    "admin.list_title": {"zh-CN": "账号列表", "en": "Accounts"},
    "admin.lifecycle_hint": {
        "zh-CN": "停用账号立即吊销其全部会话并保留登录与审计记录（不提供删除，避免级联抹去登录痕迹）。角色、密码与启停变更都会使旧会话立即失效。",
        "en": "Disabling an account ends its sessions immediately while keeping login and audit records (no hard delete, which would erase login history). Role, password and status changes invalidate existing sessions.",
    },
    "admin.self_badge": {"zh-CN": "当前账号", "en": "You"},
    "admin.reset_password": {"zh-CN": "重置密码", "en": "Reset password"},
    "admin.reset_password_hint": {
        "zh-CN": "重置后该账号所有会话与已信任设备立即失效，需重新登录；已绑定的认证器保留。",
        "en": "All sessions and trusted devices of this account are revoked immediately. Bound authenticators are kept.",
    },
    "admin.self_change_hint": {
        "zh-CN": "为避免误锁，不能在管理页修改自己的角色或停用自己，也不能移除最后一个启用的超级管理员；请由另一名超级管理员操作。",
        "en": "To prevent lockout, you cannot change your own role or disable yourself here, nor remove the last enabled super admin. Ask another super administrator.",
    },
    "admin.confirm_disable": {
        "zh-CN": "确定停用管理员「{username}」？其当前会话将立即失效。",
        "en": 'Disable administrator "{username}"? Active sessions will end immediately.',
    },
    "flash.admin_created": {"zh-CN": "管理员已创建", "en": "Administrator created"},
    "flash.admin_role_updated": {
        "zh-CN": "管理员角色已更新",
        "en": "Administrator role updated",
    },
    "flash.admin_password_reset": {
        "zh-CN": "管理员密码已重置",
        "en": "Administrator password reset",
    },
    "flash.admin_status_updated": {
        "zh-CN": "管理员状态已更新",
        "en": "Administrator status updated",
    },
    "audit.event.portal_security": {"zh-CN": "普通用户安全事件", "en": "User portal security"},
    "audit.event.admin_account": {
        "zh-CN": "管理员与权限",
        "en": "Admin accounts & access",
    },
    "error.admin_forbidden": {
        "zh-CN": "当前角色无权执行此操作",
        "en": "Your role cannot perform this action",
    },
    "error.forbidden_title": {"zh-CN": "无权限", "en": "Forbidden"},
    "error.admin.username_length": {
        "zh-CN": "用户名长度必须为 1-{limit} 个字符",
        "en": "Username must be 1-{limit} characters",
    },
    "error.admin.username_invalid": {
        "zh-CN": "用户名不能包含控制字符",
        "en": "Username must not contain control characters",
    },
    "error.admin.username_taken": {
        "zh-CN": "管理员用户名已存在",
        "en": "An administrator with this username already exists",
    },
    "error.admin.role_invalid": {
        "zh-CN": "管理员角色不合法",
        "en": "Invalid administrator role",
    },
    "error.admin.password_length": {
        "zh-CN": "密码至少 {min} 个字符",
        "en": "Password must be at least {min} characters",
    },
    "error.admin.password_placeholder": {
        "zh-CN": "不能使用模板占位密码，请设置真实密码",
        "en": "Placeholder password is not allowed; choose a real password",
    },
    "error.admin.password_mismatch": {
        "zh-CN": "两次输入的密码不一致",
        "en": "The two passwords do not match",
    },
    "error.admin.last_super_admin": {
        "zh-CN": "必须至少保留一个启用的超级管理员",
        "en": "At least one enabled super administrator must remain",
    },
    "error.admin.self_role_change": {
        "zh-CN": "不能修改自己的角色，请由另一名超级管理员操作",
        "en": "You cannot change your own role; ask another super administrator",
    },
    "error.admin.self_disable": {
        "zh-CN": "不能停用自己的账号，请由另一名超级管理员操作",
        "en": "You cannot disable your own account; ask another super administrator",
    },
    "error.admin.unmask_super_only": {
        "zh-CN": "仅超级管理员可授予或签发非脱敏（明文）导出权限",
        "en": "Only super administrators can grant or issue plaintext export",
    },
    # Upstream datasource TLS
    "datasource.tls_mode": {
        "zh-CN": "上游 TLS 加密",
        "en": "Upstream TLS mode",
    },
    "datasource.tls_mode_hint": {
        "zh-CN": "作用于网关到业务库的连接（含健康检查、库列表与导出）。require 及以上模式在服务端不支持 SSL 时直接拒绝连接，不会退回明文。",
        "en": "Applies to gateway-to-database connections (pools, health checks, database lists and exports). require and above refuse plaintext fallback.",
    },
    "datasource.tls_mode.disable": {
        "zh-CN": "关闭（默认，明文连接）",
        "en": "Disabled (default, plaintext)",
    },
    "datasource.tls_mode.preferred": {
        "zh-CN": "优先（服务端支持则用 TLS）",
        "en": "Preferred (TLS when supported)",
    },
    "datasource.tls_mode.require": {
        "zh-CN": "强制加密（不校验证书链）",
        "en": "Require encryption (no CA check)",
    },
    "datasource.tls_mode.verify_ca": {
        "zh-CN": "校验 CA 证书",
        "en": "Verify CA certificate",
    },
    "datasource.tls_mode.verify_identity": {
        "zh-CN": "校验 CA 与主机名",
        "en": "Verify CA and hostname",
    },
    "datasource.tls_ca": {
        "zh-CN": "自定义 CA 证书（PEM，可选）",
        "en": "Custom CA certificate (PEM, optional)",
    },
    "datasource.tls_ca_hint": {
        "zh-CN": "仅在校验 CA / 校验 CA 与主机名模式下使用；留空则使用系统信任根证书。CA 证书属于公开信息，不是密码。",
        "en": "Used only in verify CA / verify identity modes. Leave blank to use system trust roots. A CA certificate is public, not a password.",
    },
    "error.datasource.tls_mode_invalid": {
        "zh-CN": "上游 TLS 模式不合法",
        "en": "Invalid upstream TLS mode",
    },
    "error.datasource.tls_ca_invalid": {
        "zh-CN": "CA 证书内容无效，请填写 PEM 格式的证书",
        "en": "Invalid CA certificate; provide PEM-encoded text",
    },
    "error.datasource.tls_ca_mode_mismatch": {
        "zh-CN": "自定义 CA 证书仅在「校验 CA 证书」或「校验 CA 与主机名」模式下生效",
        "en": "A custom CA certificate requires a verify CA or verify identity TLS mode",
    },
    "error.datasource.tls_not_established": {
        "zh-CN": "上游未建立 TLS 加密会话：服务端可能不支持 SSL，或证书握手失败；已按 TLS 模式拒绝明文连接",
        "en": "Upstream TLS session was not established (server may not support SSL or certificate handshake failed); plaintext refused by TLS mode",
    },
}


# Policy, scope, MCP, query, export and LLM error/hint messages (locale-aware via t()).
MESSAGES.update({
    "error.policy.ddl_blocked": {
        "zh-CN": "禁止执行 DDL 语句（CREATE/ALTER/DROP/TRUNCATE/RENAME）",
        "en": "DDL statements (CREATE/ALTER/DROP/TRUNCATE/RENAME) are not allowed",
    },
    "error.policy.unsupported_statement": {
        "zh-CN": "不支持的 SQL 语句类型",
        "en": "Unsupported SQL statement type",
    },
    "error.policy.into_outfile": {
        "zh-CN": "禁止 SELECT ... INTO OUTFILE/DUMPFILE",
        "en": "SELECT ... INTO OUTFILE/DUMPFILE is not allowed",
    },
    "error.policy.locking_read": {
        "zh-CN": "禁止锁定读（FOR UPDATE / LOCK IN SHARE MODE）",
        "en": "Locking reads (FOR UPDATE / LOCK IN SHARE MODE) are not allowed",
    },
    "error.policy.replace_reparse_failed": {
        "zh-CN": "REPLACE 语句无法安全重解析",
        "en": "REPLACE statement cannot be safely re-parsed",
    },
    "error.policy.replace_semicolon": {
        "zh-CN": "REPLACE 语句包含无法校验的分号",
        "en": "REPLACE statement contains an unverifiable semicolon",
    },
    "error.policy.empty_sql": {
        "zh-CN": "SQL 不能为空",
        "en": "SQL must not be empty",
    },
    "error.policy.executable_comment": {
        "zh-CN": "禁止使用可执行注释（/*! ... */）",
        "en": "Executable comments (/*! ... */) are not allowed",
    },
    "error.policy.sql_parse_failed": {
        "zh-CN": "SQL 解析失败：{detail}",
        "en": "SQL parse failed: {detail}",
    },
    "error.policy.multi_statement": {
        "zh-CN": "仅允许单条 SQL 语句",
        "en": "Only a single SQL statement is allowed",
    },
    "error.policy.write_on_readonly_db": {
        "zh-CN": "库 {database} 为只读，禁止写操作；跨库写语句的任一目标库只读即拒绝",
        "en": "Database {database} is read-only and writes are not allowed; a cross-database write is rejected if any target database is read-only",
    },
    "error.policy.no_where": {
        "zh-CN": "禁止执行无 WHERE 条件的 UPDATE/DELETE",
        "en": "UPDATE/DELETE without a WHERE clause is not allowed",
    },
    "error.policy.no_where_const": {
        "zh-CN": "禁止执行条件恒真的 UPDATE/DELETE：WHERE 必须引用至少一个列",
        "en": "UPDATE/DELETE with an always-true condition is not allowed: WHERE must reference at least one column",
    },
    "error.scope.db_outside_datasource": {
        "zh-CN": "数据库 {database} 未在数据源 {datasource} 的可访问范围内",
        "en": "Database {database} is not in the accessible databases of datasource {datasource}",
    },
    "error.scope.db_outside_accessible": {
        "zh-CN": "数据库 {database} 未在可访问范围内",
        "en": "Database {database} is not in the accessible range",
    },
    "error.scope.db_denied": {
        "zh-CN": "当前 Token 无权访问库：{database}",
        "en": "Current token cannot access database: {database}",
    },
    "error.scope.table_denied": {
        "zh-CN": "当前 Token 无权访问表：{table}",
        "en": "Current token cannot access table: {table}",
    },
    "error.scope.field_owner_unknown": {
        "zh-CN": "无法确定字段所属表：{column}",
        "en": "Cannot determine which table a column belongs to: {column}",
    },
    "error.scope.subquery_fields_unknown": {
        "zh-CN": "无法确定子查询的输出字段，查询已阻断",
        "en": "Cannot determine output columns of a subquery; query blocked",
    },
    "error.scope.wildcard_position": {
        "zh-CN": "该语句位置禁止使用通配符",
        "en": "Wildcard is not allowed at this position in the statement",
    },
    "error.scope.field_metadata_failed": {
        "zh-CN": "无法读取表结构，字段 {field} 的授权无法校验",
        "en": "Cannot read table schema to verify column grant for field {field}",
    },
    "error.scope.field_denied": {
        "zh-CN": "当前 Token 无权访问字段：{field}",
        "en": "Current token cannot access column: {field}",
    },
    "error.scope.insert_target_unknown": {
        "zh-CN": "无法解析 INSERT 目标表",
        "en": "Cannot resolve INSERT target table",
    },
    "error.scope.insert_fields_required": {
        "zh-CN": "表 {table} 的字段授权不完整，INSERT 必须显式指定允许字段",
        "en": "Column grants for table {table} are incomplete; INSERT must explicitly list allowed columns",
    },
    "error.scope.field_write_denied": {
        "zh-CN": "当前 Token 无权写入字段：{field}",
        "en": "Current token cannot write column: {field}",
    },
    "error.scope.describe_fields_required": {
        "zh-CN": "DESCRIBE 需要表 {table} 的全部字段权限",
        "en": "DESCRIBE requires full column permissions on table {table}",
    },
    "error.scope.table_metadata_failed": {
        "zh-CN": "无法读取表结构，查询已按字段授权阻断",
        "en": "Cannot read table schema; query blocked by column authorization",
    },
    "error.query.datasource_param_required": {
        "zh-CN": "datasource 参数不能为空",
        "en": "datasource parameter must not be empty",
    },
    "error.query.unknown_channel": {
        "zh-CN": "未知通道：{channel}",
        "en": "Unknown channel: {channel}",
    },
    "error.query.database_invalid": {
        "zh-CN": "库名不合法：长度不能超过 128，且不能包含反引号或空字符",
        "en": "Invalid database name: maximum 128 characters, and must not contain backticks or null bytes",
    },
    "error.query.database_not_exposed": {
        "zh-CN": "库 {database} 未在数据源 {datasource} 的可访问库中",
        "en": "Database {database} is not among the accessible databases of datasource {datasource}",
    },
    "error.query.available_dbs_suffix": {
        "zh-CN": "；可用库：{databases}",
        "en": "; available databases: {databases}",
    },
    "error.query.datasource_not_found": {
        "zh-CN": "数据源不存在：{name}",
        "en": "Datasource not found: {name}",
    },
    "error.query.available_datasources_suffix": {
        "zh-CN": "；可用数据源：{datasources}",
        "en": "; available datasources: {datasources}",
    },
    "error.query.datasource_ambiguous": {
        "zh-CN": "数据源名称有歧义：{name}；候选：{candidates}。请改用精确名称",
        "en": "Ambiguous datasource name: {name}; candidates: {candidates}. Please use an exact name",
    },
    "error.query.datasource_disabled": {
        "zh-CN": "数据源已停用：{name}",
        "en": "Datasource is disabled: {name}",
    },
    "error.query.datasource_denied": {
        "zh-CN": "当前 Token 无权访问数据源：{name}",
        "en": "Current token cannot access datasource: {name}",
    },
    "label.name_remark": {
        "zh-CN": "{name}（{remark}）",
        "en": "{name} ({remark})",
    },
    "label.disabled_tag": {
        "zh-CN": "[已停用]",
        "en": "[disabled]",
    },
    "label.list_sep": {
        "zh-CN": "、",
        "en": ", ",
    },
    "label.comma_sep": {
        "zh-CN": ", ",
        "en": ", ",
    },
    "label.none_short": {
        "zh-CN": "无",
        "en": "none",
    },
    "error.query.unmask_export_channel_only": {
        "zh-CN": "非脱敏导出仅适用于 MySQL 导出通道",
        "en": "Plaintext export is only supported on the MySQL export channel",
    },
    "error.query.unmask_not_enabled": {
        "zh-CN": "非脱敏导出未启用，查询已阻断",
        "en": "Plaintext export is disabled; query blocked",
    },
    "error.query.unmask_credential_denied": {
        "zh-CN": "该导出凭证未获得非脱敏导出能力，查询已阻断",
        "en": "This export credential is not authorized for plaintext export; query blocked",
    },
    "error.query.audit_unavailable_block": {
        "zh-CN": "审计服务不可用，查询已阻断",
        "en": "Audit service is unavailable; query blocked",
    },
    "error.audit.update_failed": {
        "zh-CN": "审计结果更新失败",
        "en": "Failed to update audit result",
    },
    "error.query.db_unavailable_audit": {
        "zh-CN": "数据库连接失败，详情见审计日志",
        "en": "Database connection failed; see audit log for details",
    },
    "error.query.internal_error": {
        "zh-CN": "网关内部错误，请联系管理员（{request_id}）",
        "en": "Gateway internal error; please contact an administrator ({request_id})",
    },
    "error.query.write_denied_readonly_state": {
        "zh-CN": "数据源 {datasource} 的库 {database} 本身也配置为只读",
        "en": "Database {database} of datasource {datasource} is itself configured as read-only",
    },
    "error.query.write_denied_export_state": {
        "zh-CN": "数据源 {datasource} 的库 {database} 配置为可写，本次拒绝来自导出通道而非库级策略",
        "en": "Database {database} of datasource {datasource} is configured writable; this rejection comes from the export channel rather than database policy",
    },
    "error.query.write_denied_export_cred": {
        "zh-CN": "导出凭证只接受只读语句，不执行写操作：{state}；如需写入请由管理员手动签发凭证，或改用 MCP execute_sql",
        "en": "Export credentials only allow read-only statements and do not execute writes: {state}; for writes, ask an administrator to issue a credential manually or use MCP execute_sql",
    },
    "error.query.write_denied_auto_cred": {
        "zh-CN": "agent 自动签发的导出凭证恒为只读，不执行写操作：{state}；如需写入，请由管理员在后台手动签发凭证，或使用 MCP execute_sql",
        "en": "Agent-issued export credentials are strictly read-only and do not execute writes: {state}; for writes, ask an administrator to issue a credential manually in the admin console or use MCP execute_sql",
    },
    "error.query.write_denied_db_readonly": {
        "zh-CN": "数据源 {datasource} 的库 {database} 为只读，禁止写操作；跨库写语句的任一目标库只读即拒绝",
        "en": "Database {database} of datasource {datasource} is read-only and writes are not allowed; a cross-database write is rejected if any target database is read-only",
    },
    "mcp.handoff_hint_issued": {
        "zh-CN": "结果已截断，请用下方 export 凭证通过 MySQL 协议取全量数据。",
        "en": "Result truncated; fetch the full data via the MySQL protocol using the export credential below.",
    },
    "mcp.handoff_notice": {
        "zh-CN": "该凭证仅用于本次导出，请勿写入代码仓库或配置文件；凭证绑定 source_ip（本次 MCP 请求被网关看到的来源 IP），取数脚本要从同一来源地址连接，否则握手会被拒绝；取数完成后可忽略，到期自动失效。",
        "en": "This credential is for this export only; do not write it into code repositories or configuration files. It is bound to source_ip (the source IP the gateway saw for this MCP request); fetch scripts must connect from the same source address or the handshake will be rejected. You can ignore it once fetching is done; it expires automatically.",
    },
    "mcp.unmasked_notice": {
        "zh-CN": "本次凭证获准导出非脱敏数据，返回值为明文，请仅在明确授权下使用；凭证同样绑定 source_ip 且到期自动失效，请勿写入代码仓库或配置文件。",
        "en": "This credential is allowed to export plaintext data without masking; use it only under explicit authorization. It is also bound to source_ip, expires automatically, and must not be written into code repositories or configuration files.",
    },
    "mcp.truncation_no_auto_issue": {
        "zh-CN": "结果已截断（{limit}）。如需全量数据，请联系管理员签发临时导出凭证，或缩小查询范围（加 WHERE / 调小 LIMIT）。",
        "en": "Result truncated ({limit}). For full data, ask an administrator to issue an export credential, or narrow the query (add WHERE / reduce LIMIT).",
    },
    "mcp.truncation_export_disabled": {
        "zh-CN": "结果已截断。导出通道未启用，请缩小查询范围后重试，或联系管理员。",
        "en": "Result truncated. Export channel is disabled; narrow the query and retry, or contact an administrator.",
    },
    "mcp.truncation_no_advertise_host": {
        "zh-CN": "结果已截断。导出通道地址未配置，请缩小查询范围后重试，或联系管理员。",
        "en": "Result truncated. Export channel address is not configured; narrow the query and retry, or contact an administrator.",
    },
    "mcp.truncation_issue_failed": {
        "zh-CN": "结果已截断。自动签发导出凭证失败（{reason}），请缩小查询范围后重试，或联系管理员。",
        "en": "Result truncated. Automatic export credential issuance failed ({reason}); narrow the query and retry, or contact an administrator.",
    },
    "unit.row_count": {
        "zh-CN": "{count} 行",
        "en": "{count} rows",
    },
    "unit.byte_count": {
        "zh-CN": "{count} 字节",
        "en": "{count} bytes",
    },
    "mcp.arg_pattern_required": {
        "zh-CN": "pattern 不能为空且长度不超过 {limit}",
        "en": "pattern must not be empty and must be at most {limit} characters",
    },
    "mcp.arg_object_type": {
        "zh-CN": "object_type 必须是 all/table/column 之一",
        "en": "object_type must be one of all, table, or column",
    },
    "mcp.arg_database_length": {
        "zh-CN": "database 长度不能超过 {limit}",
        "en": "database must not exceed {limit} characters",
    },
    "mcp.arg_pattern_length": {
        "zh-CN": "pattern 长度不能超过 {limit}",
        "en": "pattern must not exceed {limit} characters",
    },
    "mcp.arg_limit_range": {
        "zh-CN": "limit 必须在 1-{max} 之间",
        "en": "limit must be between 1 and {max}",
    },
    "mcp.arg_reason_required": {
        "zh-CN": "reason 不能为空",
        "en": "reason must not be empty",
    },
    "mcp.arg_reason_length": {
        "zh-CN": "reason 不能超过 {limit} 字符",
        "en": "reason must not exceed {limit} characters",
    },
    "mcp.arg_reason_too_long": {
        "zh-CN": "reason 过长",
        "en": "reason is too long",
    },
    "mcp.export_disabled_short": {
        "zh-CN": "导出通道未启用",
        "en": "Export channel is disabled",
    },
    "mcp.export_no_host_short": {
        "zh-CN": "导出通道地址未配置",
        "en": "Export channel address is not configured",
    },
    "mcp.export_disabled": {
        "zh-CN": "导出通道未启用，无法签发临时凭证",
        "en": "Export channel is disabled; cannot issue a temporary credential",
    },
    "mcp.export_no_host": {
        "zh-CN": "导出通道地址未配置，无法签发临时凭证",
        "en": "Export channel address is not configured; cannot issue a temporary credential",
    },
    "mcp.unmask_disabled_reason": {
        "zh-CN": "非脱敏导出未启用",
        "en": "Plaintext export is disabled",
    },
    "mcp.unmask_export_disabled": {
        "zh-CN": "非脱敏导出未启用，无法签发该凭证",
        "en": "Plaintext export is disabled; cannot issue this credential",
    },
    "mcp.unmask_not_granted_reason": {
        "zh-CN": "当前 Token 未授予非脱敏导出能力",
        "en": "Current token is not granted plaintext export",
    },
    "mcp.unmask_not_granted": {
        "zh-CN": "当前 Token 未授予非脱敏导出能力，请联系管理员授权",
        "en": "Current token is not granted plaintext export; please ask an administrator to grant it",
    },
    "mcp.credential_denied_generic": {
        "zh-CN": "导出凭证签发被拒：数据源或授权范围不满足",
        "en": "Export credential issuance denied: datasource or authorization scope not satisfied",
    },
    "mcp.credential_issue_failed": {
        "zh-CN": "导出凭证签发失败，详情见审计日志",
        "en": "Export credential issuance failed; see audit log for details",
    },
    "mcp.table_not_found_suggestion": {
        "zh-CN": "；表 `{table}` 不在库 `{database}`；已授权的其他库中存在同名表：{candidates}",
        "en": "; table `{table}` is not in database `{database}`; the same table name exists in other authorized databases: {candidates}",
    },
    "error.db.exec_failed_errno": {
        "zh-CN": "数据库执行失败（错误码 {errno}），详情见审计日志",
        "en": "Database execution failed (error code {errno}); see audit log for details",
    },
    "error.db.exec_failed_generic": {
        "zh-CN": "数据库执行失败，详情见审计日志",
        "en": "Database execution failed; see audit log for details",
    },
    "export.db_not_exposed": {
        "zh-CN": "库 {database} 未在数据源 {datasource} 的可访问库中；可用库：{databases}",
        "en": "Database {database} is not among the accessible databases of datasource {datasource}; available databases: {databases}",
    },
    "export.multi_statement": {
        "zh-CN": "导出通道不支持多语句",
        "en": "Multi-statement queries are not supported by the export channel",
    },
    "export.sql_unparseable": {
        "zh-CN": "SQL 无法解析",
        "en": "SQL could not be parsed",
    },
    "export.concurrent_busy": {
        "zh-CN": "导出通道并发已满，请稍后重试",
        "en": "Export channel concurrency limit reached; please retry later",
    },
    "export.auth_expired": {
        "zh-CN": "认证已失效",
        "en": "Authentication expired",
    },
    "export.auth_expired_retry": {
        "zh-CN": "认证已失效，请重新获取凭证",
        "en": "Authentication expired; please obtain a new credential",
    },
    "export.limit_rows_reached": {
        "zh-CN": "导出结果行数达到上限",
        "en": "Export row limit reached",
    },
    "export.limit_time_reached": {
        "zh-CN": "导出耗时达到上限",
        "en": "Export time limit reached",
    },
    "export.client_disconnected": {
        "zh-CN": "客户端已断开",
        "en": "Client disconnected",
    },
    "export.limit_sent": {
        "zh-CN": "{reason}（已发送 {sent} 行）",
        "en": "{reason} ({sent} rows sent)",
    },
    "cron.field.minute": {
        "zh-CN": "分钟",
        "en": "minute",
    },
    "cron.field.hour": {
        "zh-CN": "小时",
        "en": "hour",
    },
    "cron.field.day": {
        "zh-CN": "日",
        "en": "day",
    },
    "cron.field.month": {
        "zh-CN": "月",
        "en": "month",
    },
    "cron.field.week": {
        "zh-CN": "周",
        "en": "week",
    },
    "error.cron.field_empty": {
        "zh-CN": "{field}字段不能为空",
        "en": "{field} field must not be empty",
    },
    "error.cron.field_empty_item": {
        "zh-CN": "{field}字段含空项",
        "en": "{field} field contains an empty item",
    },
    "error.cron.field_step_invalid": {
        "zh-CN": "{field}字段步长必须为正整数：{part}",
        "en": "{field} field step must be a positive integer: {part}",
    },
    "error.cron.field_range_invalid": {
        "zh-CN": "{field}字段范围不合法：{part}",
        "en": "{field} field range is invalid: {part}",
    },
    "error.cron.field_not_number": {
        "zh-CN": "{field}字段不是合法数字：{part}",
        "en": "{field} field is not a valid number: {part}",
    },
    "error.cron.field_out_of_range": {
        "zh-CN": "{field}字段超出范围 {low}-{high}：{part}",
        "en": "{field} field out of range {low}-{high}: {part}",
    },
    "error.cron.invalid_length": {
        "zh-CN": "Cron 表达式必须是 5 段：分 时 日 月 周",
        "en": "Cron expression must have 5 fields: minute hour day month weekday",
    },
    "error.aireport.api_key_decrypt_failed": {
        "zh-CN": "API Key 解密失败，请在设置页重新保存",
        "en": "Failed to decrypt API key; re-save it on the settings page",
    },
    "error.aireport.missing_llm_config": {
        "zh-CN": "AI 报告配置不完整：缺少接口地址、模型或 API Key",
        "en": "AI report configuration is incomplete: missing endpoint URL, model, or API key",
    },
    "error.aireport.stale_interrupted": {
        "zh-CN": "任务超时或进程重启中断",
        "en": "Task timed out or was interrupted by a process restart",
    },
    "error.aireport.unknown_error": {
        "zh-CN": "未知错误",
        "en": "Unknown error",
    },
    "aireport.audit_default": {
        "zh-CN": "默认",
        "en": "default",
    },
    "aireport.audit_custom": {
        "zh-CN": "自定义（{count} 字符）",
        "en": "custom ({count} chars)",
    },
    "aireport.audit_configured": {
        "zh-CN": "已配置",
        "en": "configured",
    },
    "aireport.audit_not_configured": {
        "zh-CN": "未配置",
        "en": "not configured",
    },
    "error.llm.timeout": {
        "zh-CN": "大模型接口请求超时",
        "en": "LLM endpoint request timed out",
    },
    "error.llm.connect_failed": {
        "zh-CN": "无法连接大模型接口：{error_type}",
        "en": "Cannot connect to LLM endpoint: {error_type}",
    },
    "error.llm.retry_exhausted": {
        "zh-CN": "{failure}（已重试 {count} 次）",
        "en": "{failure} (retried {count} times)",
    },
    "error.llm.http_status": {
        "zh-CN": "大模型接口返回 HTTP {status}：{detail}",
        "en": "LLM endpoint returned HTTP {status}: {detail}",
    },
    "error.llm.invalid_json": {
        "zh-CN": "大模型接口响应不是合法 JSON",
        "en": "LLM endpoint response is not valid JSON",
    },
    "error.llm.invalid_shape": {
        "zh-CN": "大模型接口响应格式异常",
        "en": "LLM endpoint response has an unexpected format",
    },
    "error.llm.api_error": {
        "zh-CN": "大模型接口返回错误：{detail}",
        "en": "LLM endpoint returned an error: {detail}",
    },
    "error.llm.missing_choices": {
        "zh-CN": "大模型接口响应缺少 choices",
        "en": "LLM endpoint response is missing choices",
    },
    "error.llm.empty_content": {
        "zh-CN": "大模型返回了空内容",
        "en": "LLM returned empty content",
    },
    "error.llm.budget_exhausted": {
        "zh-CN": "大模型输出预算耗尽（finish_reason=length）且未返回正文，请缩短回看窗口或自定义提示词后重试",
        "en": "LLM output budget exhausted (finish_reason=length) without a final response; shorten the lookback window or customize the prompt and retry",
    },
    "error.llm.only_reasoning": {
        "zh-CN": "大模型只返回了推理过程，未返回报告正文",
        "en": "LLM returned reasoning only without report content",
    },
    "error.retention_days_range": {
        "zh-CN": "审计保留天数必须在 1-3650 之间",
        "en": "Audit retention days must be between 1 and 3650",
    },
    "error.join.disabled": {
        "zh-CN": "跨实例连表查询未启用",
        "en": "Cross-instance join queries are not enabled",
    },
    "error.join.invalid_argument": {
        "zh-CN": "关联查询参数不合法：请检查 left、right、join 三个对象及字段",
        "en": "Invalid join query arguments: check the left, right, and join objects and fields",
    },
    "error.join.same_source": {
        "zh-CN": "跨实例连表要求两侧使用不同数据源；同源关联请改用 execute_sql",
        "en": "Cross-instance join requires two different datasources; use execute_sql for same-source joins",
    },
    "error.join.sql_too_long": {
        "zh-CN": "左侧 SQL 超过 16 KiB 上限，请缩小查询范围",
        "en": "Left SQL exceeds the 16 KiB limit; narrow the query",
    },
    "error.join.sql_parse_error": {
        "zh-CN": "左侧 SQL 无法解析，请检查语法与引号配对",
        "en": "Left SQL could not be parsed; check syntax and quote pairing",
    },
    "error.join.unsupported_sql": {
        "zh-CN": "左侧 SQL 只能是一条单表 SELECT：仅支持物理列、受限 WHERE、物理列 ORDER BY；禁止星号、别名、函数、子查询、JOIN、CTE、集合运算、聚合、窗口、锁、注释提示、LIMIT/OFFSET 与多语句",
        "en": "Left SQL must be one single-table SELECT with physical columns, restricted WHERE, and physical-column ORDER BY only; stars, aliases, functions, subqueries, joins, CTEs, set operations, aggregates, windows, locks, comments/hints, LIMIT/OFFSET, and multiple statements are rejected",
    },
    "error.join.identifier_invalid": {
        "zh-CN": "表名、列名或键名不合法，请使用物理列名",
        "en": "Invalid table, column, or key name; use physical column names",
    },
    "error.join.unknown_object": {
        "zh-CN": "无法在已核对的上游元数据中找到指定的表或列",
        "en": "The requested table or column could not be verified in upstream metadata",
    },
    "error.join.metadata_unavailable": {
        "zh-CN": "无法读取或核对上游表结构元数据，查询已拒绝",
        "en": "Upstream metadata could not be read or verified; the query was rejected",
    },
    "error.join.route_denied": {
        "zh-CN": "当前 Token、方向或目标的关联路由未获许可",
        "en": "This token, direction, or target is not permitted by any join route",
    },
    "error.join.access_changed": {
        "zh-CN": "执行期间凭证、授权、路由或脱敏规则发生变化，查询已停止",
        "en": "Credentials, grants, route, or masking rules changed during execution; the query was stopped",
    },
    "error.join.key_unsupported": {
        "zh-CN": "关联键不受支持：两侧必须是同种有符号性一致的 INT 或 BIGINT 物理列，未被脱敏且已授权，右侧键必须是完整的单列唯一索引",
        "en": "Unsupported join key: both sides must be physical INT or BIGINT columns of the same signedness, unmasked and authorized, and the right key must have a complete single-column unique index",
    },
    "error.join.masked_predicate": {
        "zh-CN": "左侧 WHERE 和 ORDER BY 不允许引用脱敏列，请改用已授权的非敏感列",
        "en": "Left WHERE and ORDER BY cannot use masked columns. Use an authorized non-sensitive column.",
    },
    "error.join.key_masked": {
        "zh-CN": "关联键被脱敏或自动识别为敏感列。请使用已授权的非敏感整数键，关闭脱敏无法解除敏感键限制",
        "en": "The key is masked or automatically detected as sensitive. Use an authorized non-sensitive integer key. Disabling masking cannot allow sensitive keys.",
    },
    "error.join.key_type": {
        "zh-CN": "两侧关联键类型不兼容：必须是同种 INT 或同种 BIGINT，且符号属性一致",
        "en": "Join key types are incompatible: both must be the same INT or BIGINT type with the same signedness",
    },
    "error.join.key_unique": {
        "zh-CN": "无法确认右键具有可见、完整的单列唯一索引。请核对索引及其可见性元数据",
        "en": "Cannot verify a visible, full single-column unique index on the right key. Check the index and its visibility metadata.",
    },
    "error.join.result_invalid": {
        "zh-CN": "右侧返回的键或列结构异常（重复键、批外键或列数不符），整次关联已失败",
        "en": "The right side returned an unexpected key or column structure (duplicate key, out-of-batch key, or column mismatch); the join failed",
    },
    "error.join.limit_rows": {
        "zh-CN": "结果行数超过上限 {limit}；请缩小时间范围、增加过滤条件或减少字段",
        "en": "Result rows exceed the limit of {limit}; narrow the time range, filter more, or select fewer columns",
    },
    "error.join.limit_budget": {
        "zh-CN": "本次关联处理的中间数据超过内存预算；请缩小查询范围、减少字段或行数",
        "en": "Intermediate join data exceeded the work budget; narrow the query, select fewer columns, or reduce rows",
    },
    "error.join.limit_result": {
        "zh-CN": "最终响应超过 UTF-8 字节预算；请减少字段或行数",
        "en": "The final response exceeds the UTF-8 byte budget; select fewer columns or rows",
    },
    "error.join.limit_width": {
        "zh-CN": "单侧投影行宽估算超过 64 KiB，或无法核实列类型及宽度。请减少字段或改用有界类型",
        "en": "A projected row exceeds the 64 KiB estimate per side or its column types or widths cannot be verified. Select fewer columns with known bounds.",
    },
    "error.join.timeout": {
        "zh-CN": "关联查询超过总时限（{seconds} 秒），已停止后续读取",
        "en": "The join query exceeded its total time budget ({seconds} seconds); further reads were stopped",
    },
    "error.join.db_unavailable": {
        "zh-CN": "上游数据库暂时不可用，关联查询已失败",
        "en": "An upstream database is unavailable; the join query failed",
    },
    "error.join.db_error": {
        "zh-CN": "上游数据库执行关联读取失败",
        "en": "An upstream database failed while reading join data",
    },
    "error.join.audit_unavailable": {
        "zh-CN": "审计服务不可用，无法确认关联查询结果，已阻止返回",
        "en": "The audit service is unavailable and the join result cannot be confirmed; returning data is blocked",
    },
    "error.join.internal_error": {
        "zh-CN": "关联查询内部错误（请求 ID {request_id}）",
        "en": "Internal join query error (request ID {request_id})",
    },
    "error.join.interrupted": {
        "zh-CN": "关联查询已取消或客户端断开",
        "en": "The join query was cancelled or the client disconnected",
    },
    "error.too_many_concurrent_join": {
        "zh-CN": "网关关联查询并发已达上限（{limit}），请稍后重试。",
        "en": "The gateway join query concurrency limit is reached ({limit}); retry later.",
    },
    "error.too_many_concurrent_join_token": {
        "zh-CN": "当前 Token 同时只能执行一个关联查询（上限 {limit}），请稍后重试。",
        "en": "This token may run only one join query at a time (limit {limit}); retry later.",
    },
    "audit.join.title": {
        "zh-CN": "关联两侧",
        "en": "Join sides",
    },
    "audit.join.left": {
        "zh-CN": "左侧",
        "en": "Left",
    },
    "audit.join.right": {
        "zh-CN": "右侧",
        "en": "Right",
    },
    "audit.join.type": {
        "zh-CN": "关联类型",
        "en": "Join type",
    },
    "audit.join.datasource": {
        "zh-CN": "数据源",
        "en": "Datasource",
    },
    "audit.join.database": {
        "zh-CN": "库",
        "en": "Database",
    },
    "audit.join.table": {
        "zh-CN": "表",
        "en": "Table",
    },
    "audit.join.key": {
        "zh-CN": "键列",
        "en": "Key column",
    },
    "audit.join.sql_template": {
        "zh-CN": "SQL 模板",
        "en": "SQL template",
    },
    "audit.join.rows": {
        "zh-CN": "处理行数",
        "en": "Processed rows",
    },
    "audit.join.batches": {
        "zh-CN": "完成批次",
        "en": "Completed batches",
    },
    "audit.join.attempted_batches": {
        "zh-CN": "尝试批次",
        "en": "Attempted batches",
    },
    "audit.join.batch_keys": {
        "zh-CN": "每批键数量",
        "en": "Keys per batch",
    },
    "audit.join.duration": {
        "zh-CN": "耗时",
        "en": "Duration",
    },
    "audit.join.status": {
        "zh-CN": "状态",
        "en": "Status",
    },
    "audit.join.failed_stage": {
        "zh-CN": "失败阶段",
        "en": "Failed stage",
    },
})
