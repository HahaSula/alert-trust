-- 只有 MariaDB：SHOW ALL SLAVES STATUS 要 SLAVE MONITOR；R2 撐住連線用的帳號 load（只能連線，沒有其他權限）。
GRANT SLAVE MONITOR ON *.* TO 'exporter'@'%';
CREATE USER 'load'@'%' IDENTIFIED BY 'loadpass';
