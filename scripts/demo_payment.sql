-- MySQL --init-file runs for new AND existing demo volumes. Keep one statement per line.
-- Synthetic attempts in Beijing time. Replays must preserve existing rows.
CREATE DATABASE IF NOT EXISTS demo_shop CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE TABLE IF NOT EXISTS demo_shop.pay_attempt (attempt_id INT PRIMARY KEY, order_no VARCHAR(16) NOT NULL, channel VARCHAR(8) NOT NULL, status VARCHAR(12) NOT NULL, attempted_at DATETIME NOT NULL, phone VARCHAR(20) NOT NULL, callback_raw VARCHAR(64) NOT NULL) ENGINE=InnoDB COMMENT='Payment attempts, one row per try / 支付流水，每次尝试一条记录';
INSERT IGNORE INTO demo_shop.pay_attempt VALUES (1,'P001','A','FAILED', '2026-12-15 10:00:00','13800001001','mock-01');
INSERT IGNORE INTO demo_shop.pay_attempt VALUES (2,'P001','A','FAILED', '2026-12-15 10:01:00','13800001001','mock-02');
INSERT IGNORE INTO demo_shop.pay_attempt VALUES (3,'P002','A','FAILED', '2026-12-15 10:02:00','13800001002','mock-03');
INSERT IGNORE INTO demo_shop.pay_attempt VALUES (4,'P003','B','FAILED', '2026-12-15 10:03:00','13800001003','mock-04');
INSERT IGNORE INTO demo_shop.pay_attempt VALUES (5,'P003','B','FAILED', '2026-12-15 10:06:00','13800001003','mock-05');
INSERT IGNORE INTO demo_shop.pay_attempt VALUES (6,'P003','B','SUCCESS','2026-12-15 10:07:00','13800001003','mock-06');
INSERT IGNORE INTO demo_shop.pay_attempt VALUES (7,'P004','A','FAILED', '2026-12-15 10:09:59','13800001004','mock-07');
INSERT IGNORE INTO demo_shop.pay_attempt VALUES (8,'P001','B','SUCCESS','2026-12-15 10:12:00','13800001001','mock-08');
INSERT IGNORE INTO demo_shop.pay_attempt VALUES (9,'P002','A','SUCCESS','2026-12-15 10:15:00','13800001002','mock-09');
