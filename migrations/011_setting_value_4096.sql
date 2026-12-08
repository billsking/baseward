-- v1.11: the AI report system prompt is a system setting, and 1024 chars is too small for it.
-- Replays on every startup: MODIFY COLUMN is idempotent.

ALTER TABLE system_setting
  MODIFY COLUMN setting_value VARCHAR(4096) NOT NULL;