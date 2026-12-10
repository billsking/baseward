-- v1.12: controlled plaintext export.
-- Tokens may be granted the capability for agent-issued credentials, while each export credential
-- records whether it inherits masking rules or bypasses them for its own connection.
ALTER TABLE api_token ADD COLUMN allow_unmasked_export TINYINT NOT NULL DEFAULT 0;
ALTER TABLE export_credential ADD COLUMN mask_mode VARCHAR(16) NOT NULL DEFAULT 'inherit';
ALTER TABLE audit_log ADD COLUMN mask_mode VARCHAR(16) NULL;
