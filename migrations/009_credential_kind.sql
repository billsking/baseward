-- v1.9: export credentials are split into short-term (minutes) and long-term (days, custom account name).
ALTER TABLE export_credential ADD COLUMN kind VARCHAR(8) NOT NULL DEFAULT 'short';