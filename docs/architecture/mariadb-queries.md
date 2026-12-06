# MariaDB：不良 SQL 的影響路徑

一種寫得不好的查詢在 MariaDB 裡依序碰到哪些元件、每一步哪些 status 計數會動、最後波及誰。圖上方框的位置和[內部元件地圖](mariadb.md)相同；有數字的是這種查詢經過的元件，數字是步驟。

- 每一句話的依據怎麼看：同[內部元件地圖](mariadb.md)開頭的說明。
- 步驟依先後排列；先後沒有被原始碼直接顯示的地方，寫在那種查詢最後的「順序」。
- 「看得到」「看不到」講的是 mysqld_exporter 輸出的 metric。對應的訊號見[監控訊號](../components/mariadb.md#bad-query-table)；怎麼從訊號找到語句、怎麼調見[資料庫使用：MariaDB](../usage/mariadb.md#bad-queries)。

<!-- component-map-queries: mariadb -->
