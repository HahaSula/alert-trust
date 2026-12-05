// 在 primary 上執行一次（run.sh 在 rs.initiate 之後送進 mongosh）。資料量以千筆計。
// items：5000 筆，k 有 100 種值；k 的 index 在 D7 才建立。
const app = db.getSiblingDB("app");
app.items.insertMany(Array.from({ length: 5000 }, (_, i) => ({ _id: i, k: i % 100, v: i, pad: "x".repeat(50) })));
// tx：D4 的交易寫入的 collection，先建好
app.createCollection("tx");
print("items " + app.items.countDocuments({}));
