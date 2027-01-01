-- Additive user access portal, legacy admin accounts and tokens remain untouched.
CREATE TABLE IF NOT EXISTS access_user (
  id VARCHAR(36) NOT NULL PRIMARY KEY,
  username VARCHAR(64) NOT NULL UNIQUE,
  password_hash VARCHAR(100) NOT NULL,
  enabled INT NOT NULL,
  session_version INT NOT NULL,
  must_change_password INT NOT NULL,
  created_at DATETIME(3) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS access_catalog (
  datasource_id BIGINT NOT NULL PRIMARY KEY,
  title VARCHAR(128) NOT NULL,
  summary VARCHAR(512) NOT NULL,
  scope_json TEXT NOT NULL,
  enabled INT NOT NULL,
  revision VARCHAR(36) NOT NULL,
  source_version VARCHAR(64) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS access_request (
  id VARCHAR(36) NOT NULL PRIMARY KEY,
  user_id VARCHAR(36) NOT NULL,
  datasource_id BIGINT NOT NULL,
  title VARCHAR(128) NOT NULL,
  purpose VARCHAR(512) NOT NULL,
  scope_json TEXT NOT NULL,
  days INT NOT NULL,
  status VARCHAR(16) NOT NULL,
  reason VARCHAR(512) NULL,
  catalog_revision VARCHAR(36) NOT NULL,
  source_version VARCHAR(64) NOT NULL,
  created_at DATETIME(3) NOT NULL,
  decided_at DATETIME(3) NULL,
  decided_by BIGINT NULL,
  KEY idx_access_request_owner (user_id, status),
  FOREIGN KEY (user_id) REFERENCES access_user(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS access_grant (
  id VARCHAR(36) NOT NULL PRIMARY KEY,
  request_id VARCHAR(36) NOT NULL UNIQUE,
  user_id VARCHAR(36) NOT NULL,
  datasource_id BIGINT NOT NULL,
  title VARCHAR(128) NOT NULL,
  scope_json TEXT NOT NULL,
  source_version VARCHAR(64) NOT NULL,
  approved_by BIGINT NOT NULL,
  created_at DATETIME(3) NOT NULL,
  expires_at DATETIME(3) NOT NULL,
  revoked_at DATETIME(3) NULL,
  KEY idx_access_grant_owner (user_id),
  FOREIGN KEY (user_id) REFERENCES access_user(id),
  FOREIGN KEY (request_id) REFERENCES access_request(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS user_access_token (
  token_id BIGINT UNSIGNED NOT NULL PRIMARY KEY,
  user_id VARCHAR(36) NOT NULL,
  grant_id VARCHAR(36) NOT NULL,
  KEY idx_user_access_token_grant (grant_id),
  FOREIGN KEY (token_id) REFERENCES api_token(id) ON DELETE CASCADE,
  FOREIGN KEY (user_id) REFERENCES access_user(id),
  FOREIGN KEY (grant_id) REFERENCES access_grant(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

