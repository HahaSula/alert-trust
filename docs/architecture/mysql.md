# MySQL 內部元件地圖

MySQL 8.4.7 行程裡有哪些元件、每個元件對到這張卡的哪些訊號。這是第一版：**只畫了監控查詢會讀到的 19 個元件**，方框依層排成列；還沒有畫元件之間的線、沒有分主題的圖，方框上也沒有 status 計數。依據是 MySQL 8.4.7 的原始碼。

- **每一句話都有依據**：標「讀碼」的，註腳連到 MySQL 8.4.7 原始碼的那一行；標「實測」的，連到本機小實驗的假設與結果；寫「同…」的，是這張卡某個機制或失效模式的重述，依據看那一項；標「推論」的沒有直接依據，後面寫了缺什麼。
- 點方框跳到[每個元件](#map-parts)的說明。每個元件的「讀這裡的監控查詢」連到[監控查詢讀哪裡](mysql-monitoring.md)那一筆的那一步。
- 只畫了讀過原始碼的元件；沒畫出來的不代表不存在。

相關頁面：[關聯式資料庫共通的架構](db-relational.md)｜[監控查詢讀哪裡](mysql-monitoring.md)｜[怎麼用、怎麼調](../usage/mysql.md)｜[監控訊號](../components/mysql.md)｜[MySQL 各版本的監控差異](../targets/versions/mysql.md)

## 元件 {#map}

<!-- component-map: mysql -->

## 每個元件 {#map-parts}

<!-- component-map-parts: mysql -->
