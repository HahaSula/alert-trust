-- 兩張小表：hot（row lock 用，2 列）、big（T4 的 INSERT 用，開始時 0 列）。
CREATE DATABASE app;
USE app;
CREATE TABLE hot (id INT PRIMARY KEY, v INT NOT NULL DEFAULT 0);
INSERT INTO hot VALUES (1,0),(2,0);
CREATE TABLE big (id INT AUTO_INCREMENT PRIMARY KEY, pad TEXT NOT NULL);
-- exporter：一般帳號（沒有 CONNECTION ADMIN、沒有 SUPER）。
CREATE USER 'exporter'@'%' IDENTIFIED BY 'exporterpw';
GRANT PROCESS, REPLICATION CLIENT, SLAVE MONITOR, SELECT ON *.* TO 'exporter'@'%';
-- app：一般帳號。adm：CONNECTION ADMIN（用 max_connections 之外的額外名額、KILL）與 PROCESS（看別人的 processlist）。
CREATE USER 'app'@'%' IDENTIFIED BY 'apppw';
GRANT SELECT, INSERT, UPDATE, DELETE ON app.* TO 'app'@'%';
CREATE USER 'adm'@'%' IDENTIFIED BY 'admpw';
GRANT CONNECTION ADMIN, PROCESS ON *.* TO 'adm'@'%';
