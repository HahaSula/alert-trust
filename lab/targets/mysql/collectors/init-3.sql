-- 第三輪 A、B 環境（compose-3.yml）多的帳號與物件；init.sql、init-mariadb.sql 照第二輪先跑。
-- work：撐鎖與更新迴圈用的帳號（對 lk.* 有全部權限）。
-- lk.t：1000 列，給撐鎖用（R11：每條連線 BEGIN 後 UPDATE 自己編號的那一列，不 commit）。
-- lk.w：1000 列，給更新迴圈 lk.spin(n) 用：n 次 UPDATE，每次各自 commit（autocommit）。
CREATE USER 'work'@'%' IDENTIFIED BY 'workpass';
CREATE DATABASE lk;
GRANT ALL PRIVILEGES ON lk.* TO 'work'@'%';
USE lk;
CREATE TABLE lk.t (id INT PRIMARY KEY, v INT) ENGINE=InnoDB;
INSERT INTO lk.t SELECT seq, 0 FROM seq_1_to_1000;
CREATE TABLE lk.w (id INT PRIMARY KEY, v INT) ENGINE=InnoDB;
INSERT INTO lk.w SELECT seq, 0 FROM seq_1_to_1000;
DELIMITER //
CREATE PROCEDURE lk.spin(n INT)
BEGIN
  DECLARE i INT DEFAULT 0;
  WHILE i < n DO
    UPDATE lk.w SET v = v + 1 WHERE id = 1 + (i MOD 1000);
    SET i = i + 1;
  END WHILE;
END//
DELIMITER ;
