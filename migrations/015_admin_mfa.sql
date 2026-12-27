-- v1.13: admin MFA (TOTP) and per-sign-in device history.
ALTER TABLE admin_user ADD COLUMN totp_secret_cipher VARCHAR(255) NULL;
ALTER TABLE admin_user ADD COLUMN totp_confirmed_at DATETIME(3) NULL;
ALTER TABLE admin_user ADD COLUMN totp_last_counter BIGINT NULL;
ALTER TABLE admin_user ADD COLUMN mfa_recovery_hashes TEXT NULL;
CREATE TABLE IF NOT EXISTS admin_login_event (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  admin_id BIGINT UNSIGNED NOT NULL,
  client_ip VARCHAR(64) NULL,
  fingerprint VARCHAR(64) NULL,
  user_agent VARCHAR(512) NULL,
  status VARCHAR(16) NOT NULL,
  created_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  KEY idx_admin_login_admin (admin_id, created_at),
  CONSTRAINT fk_admin_login_event_admin FOREIGN KEY (admin_id)
    REFERENCES admin_user(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
