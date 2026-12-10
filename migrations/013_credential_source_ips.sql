-- v1.11: a credential may bind several source IPs (comma separated), so widen the column.

ALTER TABLE export_credential
  MODIFY COLUMN source_ip VARCHAR(1024) NULL;
