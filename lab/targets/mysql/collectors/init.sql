-- 兩種資料庫共用：exporter 帳號、可以控制慢多久的 heartbeat。
-- heartbeat collector 送 SELECT UNIX_TIMESTAMP(ts), UNIX_TIMESTAMP(NOW(6)), server_id FROM `heartbeat`.`heartbeat`（沒有 WHERE）。
-- 這裡把 heartbeat.heartbeat 做成 view：ts 的算式裡有 SLEEP(秒數)，秒數放在一列的 heartbeat.ctl；
-- runner 改 ctl 那一列就能讓這個 collector 慢幾秒，不用重啟。view 裡不能用 @@server_id，所以 server_id 也放在 ctl（值 1）。
-- 第二輪加了 mode 與 n 兩欄：mode='bench' 時改用 BENCHMARK(n, MD5(n))（純計算，不睡），給 R5d 用；mode='sleep' 與第一輪相同。
CREATE USER 'exporter'@'%' IDENTIFIED BY 'exporterpass';
GRANT PROCESS, REPLICATION CLIENT, SELECT ON *.* TO 'exporter'@'%';
CREATE DATABASE heartbeat;
CREATE TABLE heartbeat.ctl (id INT PRIMARY KEY, secs DOUBLE NOT NULL, server_id INT UNSIGNED NOT NULL,
                            mode VARCHAR(8) NOT NULL DEFAULT 'sleep', n BIGINT NOT NULL DEFAULT 0);
INSERT INTO heartbeat.ctl (id, secs, server_id) VALUES (1, 0, 1);
CREATE VIEW heartbeat.heartbeat AS
  SELECT IF(c.mode = 'bench',
            IF(BENCHMARK(c.n, MD5(c.n)) = 0, NOW(6), NULL),
            IF(SLEEP(c.secs) = 0, NOW(6), NULL)) AS ts,
         c.server_id AS server_id
  FROM heartbeat.ctl c;
