-- BaseWard demo bootstrap SQL (mounted into MySQL /docker-entrypoint-initdb.d).
-- Demo only: accounts below are reachable only inside the demo compose network because
-- demo-db publishes no host ports. Do not reuse these credentials in production.

-- Force UTF-8 for the mysql CLI session regardless of container locale (latin1/cp1252 default in POSIX locale
-- would double-encode Chinese literals during docker-entrypoint-initdb.d execution).
SET NAMES utf8mb4;

CREATE USER IF NOT EXISTS 'dbgw'@'%' IDENTIFIED BY 'dbgw-demo-local-pw';
GRANT CREATE, ALTER, INDEX, REFERENCES, SELECT, INSERT, UPDATE, DELETE ON db_gateway.* TO 'dbgw'@'%';

CREATE DATABASE IF NOT EXISTS demo_shop CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS 'demo_reader'@'%' IDENTIFIED BY 'demo-reader-local-pw';
GRANT SELECT, SHOW VIEW ON demo_shop.* TO 'demo_reader'@'%';
FLUSH PRIVILEGES;

USE demo_shop;

CREATE TABLE IF NOT EXISTS customers (
  id INT NOT NULL AUTO_INCREMENT,
  customer_no VARCHAR(32) NOT NULL COMMENT '客户编号',
  real_name VARCHAR(64) NOT NULL COMMENT '姓名（real_name 命中内置自动脱敏关键词）',
  phone VARCHAR(32) NULL COMMENT '手机号',
  email VARCHAR(128) NULL COMMENT '邮箱',
  id_card VARCHAR(32) NULL COMMENT '身份证号',
  city VARCHAR(64) NULL COMMENT '城市',
  level VARCHAR(16) NOT NULL DEFAULT 'standard' COMMENT '客户等级',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_demo_customer_no (customer_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='客户信息（含自动脱敏字段）';

CREATE TABLE IF NOT EXISTS orders (
  id INT NOT NULL AUTO_INCREMENT,
  order_no VARCHAR(32) NOT NULL COMMENT '订单号',
  customer_id INT NOT NULL COMMENT '客户ID',
  product_name VARCHAR(128) NOT NULL COMMENT '商品名称',
  amount DECIMAL(10,2) NOT NULL COMMENT '金额',
  status VARCHAR(32) NOT NULL DEFAULT 'paid' COMMENT '订单状态',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_demo_order_no (order_no),
  KEY idx_demo_order_customer (customer_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='订单记录';

INSERT IGNORE INTO customers (id, customer_no, real_name, phone, email, id_card, city, level) VALUES
  (1, 'C-1001', '林晓梅', '13800138001', 'xiaomei.lin@example.com', '11010119910203421X', '北京', 'vip'),
  (2, 'C-1002', '陈志强', '13900139002', 'zhiqiang.chen@example.com', '310104198811126612', '上海', 'standard'),
  (3, 'C-1003', '王思远', '13700137003', 'siyuan.wang@example.com', '440305199505129876', '深圳', 'vip'),
  (4, 'C-1004', '赵雨桐', '13600136004', 'yutong.zhao@example.com', NULL, '杭州', 'standard'),
  (5, 'C-1005', '刘建国', '13500135005', NULL, '510107197612084410', '成都', 'standard'),
  (6, 'C-1006', '黄雅静', '13400134006', 'yajing.huang@example.com', '420106199309177722', '武汉', 'vip'),
  (7, 'C-1007', '周子轩', '13300133007', 'zixuan.zhou@example.com', '320102200001018855', '南京', 'standard'),
  (8, 'C-1008', '吴佳怡', '13200132008', 'jiayi.wu@example.com', '350203199708234466', '厦门', 'standard');

INSERT IGNORE INTO orders (id, order_no, customer_id, product_name, amount, status) VALUES
  (1, 'SO-20261201-001', 1, '机械键盘 Pro', '699.00', 'paid'),
  (2, 'SO-20261201-002', 1, 'USB-C 扩展坞', '329.00', 'paid'),
  (3, 'SO-20261202-003', 2, '27 寸 4K 显示器', '2499.00', 'shipped'),
  (4, 'SO-20261203-004', 3, '降噪耳机', '1899.00', 'paid'),
  (5, 'SO-20261204-005', 4, '人体工学椅', '1599.00', 'paid'),
  (6, 'SO-20261205-006', 5, '移动固态硬盘 1TB', '569.00', 'refunded'),
  (7, 'SO-20261206-007', 6, '智能手表', '1299.00', 'shipped'),
  (8, 'SO-20261207-008', 7, '桌面台灯', '199.00', 'paid'),
  (9, 'SO-20261208-009', 8, '无线鼠标', '129.00', 'paid'),
  (10, 'SO-20261209-010', 3, '笔记本支架', '159.00', 'paid'),
  (11, 'SO-20261210-011', 6, '机械键盘 Pro', '699.00', 'paid'),
  (12, 'SO-20261211-012', 1, '显示器挂灯', '299.00', 'paid');
