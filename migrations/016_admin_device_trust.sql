ALTER TABLE admin_user ADD COLUMN mfa_display_hash VARCHAR(64) NULL;
ALTER TABLE admin_user ADD COLUMN mfa_display_cipher TEXT NULL;
ALTER TABLE admin_user ADD COLUMN mfa_display_until DATETIME(3) NULL;
ALTER TABLE admin_login_event ADD COLUMN trust_hash VARCHAR(64) NULL;
ALTER TABLE admin_login_event ADD COLUMN trust_until DATETIME(3) NULL;
CREATE INDEX idx_admin_login_trust ON admin_login_event (admin_id, trust_hash);
CREATE INDEX idx_admin_login_created ON admin_login_event (created_at);
