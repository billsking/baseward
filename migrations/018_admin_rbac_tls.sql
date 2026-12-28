-- v0.1.0: multi-admin RBAC roles, admin account enable switch, and upstream TLS settings.
-- Replays on every startup and tolerates duplicate-column errno 1060.

ALTER TABLE admin_user ADD COLUMN role VARCHAR(16) NOT NULL DEFAULT 'super_admin';
ALTER TABLE admin_user ADD COLUMN enabled INT NOT NULL DEFAULT 1;
ALTER TABLE datasource ADD COLUMN tls_mode VARCHAR(16) NOT NULL DEFAULT 'disable';
ALTER TABLE datasource ADD COLUMN tls_ca TEXT NULL;
