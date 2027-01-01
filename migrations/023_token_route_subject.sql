-- Non-reusable route identity for tokens. Replays tolerate existing column/index errors.
-- Existing tokens receive a fresh random identifier, and deleting a token never reuses this value.

ALTER TABLE api_token ADD COLUMN route_subject_id VARCHAR(64) NULL;
UPDATE api_token SET route_subject_id = CONCAT('rs_', REPLACE(UUID(), '-', '')) WHERE route_subject_id IS NULL OR route_subject_id = '';
ALTER TABLE api_token MODIFY COLUMN route_subject_id VARCHAR(64) NOT NULL;
ALTER TABLE api_token ADD UNIQUE KEY uq_api_token_route_subject (route_subject_id);
