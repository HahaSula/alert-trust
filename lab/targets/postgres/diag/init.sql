-- 兩台共用（資料庫 app 由 POSTGRES_DB 建立）。資料量以千列計。
CREATE TABLE hot (id int PRIMARY KEY, v int NOT NULL DEFAULT 0);
INSERT INTO hot VALUES (1,0),(2,0),(3,0);
CREATE TABLE t2 (id int PRIMARY KEY, v int NOT NULL DEFAULT 0);
INSERT INTO t2 VALUES (1,0),(2,0);
-- big：5000 列，排序 pad 時 work_mem=64kB 會寫暫存檔
CREATE TABLE big (id int PRIMARY KEY, k int NOT NULL, pad text NOT NULL);
INSERT INTO big SELECT g, (g * 7919) % 1000, md5(g::text) || md5((g + 1)::text) FROM generate_series(1, 5000) g;
-- av：2000 列，給 autovacuum 的情境用
CREATE TABLE av (id int PRIMARY KEY, pad text NOT NULL);
INSERT INTO av SELECT g, md5(g::text) FROM generate_series(1, 2000) g;
ALTER TABLE av SET (autovacuum_vacuum_threshold = 10, autovacuum_vacuum_scale_factor = 0);
-- sp：logical decoding 的情境寫入的表
CREATE TABLE sp (id int PRIMARY KEY, pad text NOT NULL);
