-- Distinguish attempted right-side batches from completed batches on join legs.

ALTER TABLE audit_join_leg ADD COLUMN attempted_batch_count INT NOT NULL DEFAULT 0;
