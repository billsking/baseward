ALTER TABLE admin_user ADD COLUMN totp_setup_owner VARCHAR(64) NULL;
ALTER TABLE admin_user ADD COLUMN totp_setup_until DATETIME(3) NULL;
