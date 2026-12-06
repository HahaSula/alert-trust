-- 不需要資料表。只建 exporter 用的帳號（不設帳號層級的連線上限；S5 另建一個有上限的帳號）。
CREATE USER 'exporter'@'%' IDENTIFIED BY 'exporterpw';
GRANT PROCESS, REPLICATION CLIENT, SLAVE MONITOR, SELECT ON *.* TO 'exporter'@'%';
