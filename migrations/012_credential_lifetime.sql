-- v1.10: long-term export credentials remember their configured lifetime so renewal can reuse it.

ALTER TABLE export_credential
  ADD COLUMN lifetime_days INT NULL AFTER kind;

UPDATE export_credential
  SET lifetime_days = DATEDIFF(expires_at, created_at)
  WHERE kind = 'long' AND lifetime_days IS NULL;
