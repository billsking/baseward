CREATE TABLE IF NOT EXISTS token_scope_history (
  audit_id BIGINT UNSIGNED NOT NULL,
  token_id BIGINT UNSIGNED NULL,
  reason VARCHAR(256) NOT NULL,
  before_json MEDIUMTEXT NULL,
  after_json MEDIUMTEXT NOT NULL,
  added_count INT NOT NULL,
  removed_count INT NOT NULL,
  expanded TINYINT(1) NOT NULL,
  PRIMARY KEY (audit_id),
  KEY idx_history_token (token_id, audit_id),
  CONSTRAINT fk_history_audit FOREIGN KEY (audit_id) REFERENCES audit_log(id) ON DELETE CASCADE,
  CONSTRAINT fk_history_token FOREIGN KEY (token_id) REFERENCES api_token(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
