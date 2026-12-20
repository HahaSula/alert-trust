-- 第四輪（compose-4.yml）多的程序；init.sql、init-mariadb.sql、init-3.sql 照第三輪先跑（帳號 work、lk.t、lk.w、lk.spin）。
-- lk.spin2(n)：和 lk.spin(n) 相同的 n 次 UPDATE lk.w（每次各自 commit），每一次前後各讀一次 SYSDATE(6)
-- （NOW(6) 在 routine 裡不會前進），算出這一次花了幾微秒 d，累計到分桶。
-- 分桶是半開區間 [下界, 上界)：<10、10–20、20–30、30–40、40–50、50–75、75–100、100–150、150–200、200–500、500–1000、1000–2000、2000–5000、5000–10000、10000–20000、20000–50000，最後一桶是 50000–500000（含 500000），共 17 桶。
-- 每一桶記筆數與微秒總和（區域變數）。
-- d < 0 或 d > 500000 是牆上時鐘跳動，另外算筆數、不進分桶，也不算進最大值與最慢的 20 筆；這種值記在暫存表（最多 100 筆）。
-- 最慢的 20 筆記在 MEMORY 引擎的暫存表：每一次迭代只多做一次比較（d 大於目前第 20 名才寫暫存表），
-- 寫暫存表的那幾次發生在量完那一次更新之後，不在量的區間裡；不碰 InnoDB 的表。
-- 結束時回傳一個結果集（一列）：n、c1..c17、s1..s17、neg、ov、mx、top20（由大到小，逗號分隔）、jumps（逗號分隔）。
USE lk;
DELIMITER //
CREATE PROCEDURE lk.spin2(n INT)
BEGIN
  DECLARE i INT DEFAULT 0;
  DECLARE t0, t1 DATETIME(6);
  DECLARE d BIGINT;
  DECLARE c1, c2, c3, c4, c5, c6, c7, c8, c9, c10, c11, c12, c13, c14, c15, c16, c17 BIGINT DEFAULT 0;
  DECLARE s1, s2, s3, s4, s5, s6, s7, s8, s9, s10, s11, s12, s13, s14, s15, s16, s17 BIGINT DEFAULT 0;
  DECLARE neg, ov, mx, tn, jn BIGINT DEFAULT 0;
  DECLARE thr BIGINT DEFAULT -1;
  DROP TEMPORARY TABLE IF EXISTS lk_spin2_x;
  CREATE TEMPORARY TABLE lk_spin2_x (k CHAR(1) NOT NULL, v BIGINT NOT NULL) ENGINE=MEMORY;
  WHILE i < n DO
    SET t0 = SYSDATE(6);
    UPDATE lk.w SET v = v + 1 WHERE id = 1 + (i MOD 1000);
    SET t1 = SYSDATE(6);
    SET d = TIMESTAMPDIFF(MICROSECOND, t0, t1);
    IF d < 0 OR d > 500000 THEN
      IF d < 0 THEN SET neg = neg + 1; ELSE SET ov = ov + 1; END IF;
      IF jn < 100 THEN INSERT INTO lk_spin2_x VALUES ('J', d); SET jn = jn + 1; END IF;
    ELSE
      IF d < 10 THEN SET c1 = c1 + 1, s1 = s1 + d;
      ELSEIF d < 20 THEN SET c2 = c2 + 1, s2 = s2 + d;
      ELSEIF d < 30 THEN SET c3 = c3 + 1, s3 = s3 + d;
      ELSEIF d < 40 THEN SET c4 = c4 + 1, s4 = s4 + d;
      ELSEIF d < 50 THEN SET c5 = c5 + 1, s5 = s5 + d;
      ELSEIF d < 75 THEN SET c6 = c6 + 1, s6 = s6 + d;
      ELSEIF d < 100 THEN SET c7 = c7 + 1, s7 = s7 + d;
      ELSEIF d < 150 THEN SET c8 = c8 + 1, s8 = s8 + d;
      ELSEIF d < 200 THEN SET c9 = c9 + 1, s9 = s9 + d;
      ELSEIF d < 500 THEN SET c10 = c10 + 1, s10 = s10 + d;
      ELSEIF d < 1000 THEN SET c11 = c11 + 1, s11 = s11 + d;
      ELSEIF d < 2000 THEN SET c12 = c12 + 1, s12 = s12 + d;
      ELSEIF d < 5000 THEN SET c13 = c13 + 1, s13 = s13 + d;
      ELSEIF d < 10000 THEN SET c14 = c14 + 1, s14 = s14 + d;
      ELSEIF d < 20000 THEN SET c15 = c15 + 1, s15 = s15 + d;
      ELSEIF d < 50000 THEN SET c16 = c16 + 1, s16 = s16 + d;
      ELSE SET c17 = c17 + 1, s17 = s17 + d;
      END IF;
      IF d > mx THEN SET mx = d; END IF;
      IF d > thr THEN
        INSERT INTO lk_spin2_x VALUES ('T', d);
        IF tn < 20 THEN
          SET tn = tn + 1;
          IF tn = 20 THEN SELECT MIN(v) INTO thr FROM lk_spin2_x WHERE k = 'T'; END IF;
        ELSE
          DELETE FROM lk_spin2_x WHERE k = 'T' ORDER BY v LIMIT 1;
          SELECT MIN(v) INTO thr FROM lk_spin2_x WHERE k = 'T';
        END IF;
      END IF;
    END IF;
    SET i = i + 1;
  END WHILE;
  SELECT n, c1, c2, c3, c4, c5, c6, c7, c8, c9, c10, c11, c12, c13, c14, c15, c16, c17, s1, s2, s3, s4, s5, s6, s7, s8, s9, s10, s11, s12, s13, s14, s15, s16, s17, neg, ov, mx,
         (SELECT GROUP_CONCAT(v ORDER BY v DESC) FROM lk_spin2_x WHERE k = 'T') AS top20,
         (SELECT GROUP_CONCAT(v) FROM lk_spin2_x WHERE k = 'J') AS jumps;
  DROP TEMPORARY TABLE lk_spin2_x;
END//
DELIMITER ;
