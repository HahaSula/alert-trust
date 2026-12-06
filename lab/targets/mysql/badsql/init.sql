-- 資料量以千到數萬列計。列用 MariaDB 內建的 Sequence 引擎（seq_1_to_N）產生，內容固定（不用 RAND）。
CREATE DATABASE app;
USE app;
-- t：2 萬列；k、c、b 都沒有 index。b 是 TEXT（B4 的 blob DISTINCT 用），只有 10 種值。
CREATE TABLE t (id INT PRIMARY KEY, k INT NOT NULL, c VARCHAR(40) NOT NULL, b TEXT NOT NULL);
INSERT INTO t SELECT seq, (seq * 7919) % 1000, MD5(seq), REPEAT('b', seq % 10) FROM seq_1_to_20000;
-- j1、j2：各 500 列，join 欄位 x 沒有 index（100 種值）。
CREATE TABLE j1 (id INT PRIMARY KEY, x INT NOT NULL, pad CHAR(20) NOT NULL DEFAULT 'j1');
CREATE TABLE j2 (id INT PRIMARY KEY, x INT NOT NULL, pad CHAR(20) NOT NULL DEFAULT 'j2');
INSERT INTO j1 (id, x) SELECT seq, seq % 100 FROM seq_1_to_500;
INSERT INTO j2 (id, x) SELECT seq, (seq * 3) % 100 FROM seq_1_to_500;
-- hot：B8 的鎖。s：B7、B8 的寫入。
CREATE TABLE hot (id INT PRIMARY KEY, v INT NOT NULL DEFAULT 0);
INSERT INTO hot VALUES (1,0),(2,0),(3,0);
CREATE TABLE s (id INT AUTO_INCREMENT PRIMARY KEY, pad CHAR(100) NOT NULL);
-- exporter 用的帳號；u1 是 B6 的一般帳號（沒有 SUPER、CONNECTION ADMIN）。
CREATE USER 'exporter'@'%' IDENTIFIED BY 'exporterpw' WITH MAX_USER_CONNECTIONS 3;
GRANT PROCESS, REPLICATION CLIENT, SLAVE MONITOR, SELECT ON *.* TO 'exporter'@'%';
CREATE USER 'u1'@'%' IDENTIFIED BY 'u1pw';
GRANT SELECT ON app.* TO 'u1'@'%';
