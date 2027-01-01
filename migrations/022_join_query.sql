-- Cross-instance join query legs: one main audit row plus one row per side.
CREATE TABLE IF NOT EXISTS audit_join_leg (
  audit_id BIGINT UNSIGNED NOT NULL,
  side VARCHAR(8) NOT NULL,
  join_type VARCHAR(8) NOT NULL,
  datasource_id BIGINT UNSIGNED NULL,
  datasource_name VARCHAR(64) NULL,
  database_name VARCHAR(128) NULL,
  table_name VARCHAR(128) NULL,
  key_column VARCHAR(128) NULL,
  sql_template MEDIUMTEXT NULL,
  row_count BIGINT NULL,
  batch_count INT NOT NULL DEFAULT 0,
  batch_key_counts MEDIUMTEXT NULL,
  duration_ms INT NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'pending',
  failed_stage VARCHAR(32) NULL,
  PRIMARY KEY (audit_id, side),
  KEY idx_join_leg_ds (datasource_name, audit_id),
  CONSTRAINT fk_join_leg_audit FOREIGN KEY (audit_id) REFERENCES audit_log(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
