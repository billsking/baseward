-- Optimistic locking version for token grant editing.
-- Replays on every startup: ADD COLUMN tolerates errno 1060.

ALTER TABLE api_token ADD COLUMN scope_version INT NOT NULL DEFAULT 0;
