// 一條寫入連線。參數從環境變數讀：W（編號）、N（次數）、START（epoch 毫秒）、MODE（same／own）、TXN（1＝用 transaction）。
// 等到 P.start（epoch 毫秒）才開始，讓幾條連線同時打；每次 updateOne 一份文件的 $inc。
//   mode same：都打 _id 1；mode own：各打自己的 _id（100 + w）
//   txn true：每次更新包在自己的 transaction 裡（startTransaction → updateOne → commitTransaction），出錯不重試
// 結束時印一行 JSON：成功次數、錯誤（codeName → 次數）、帶 TransientTransactionError 標籤的錯誤次數。
const P = { w: +process.env.W, n: +process.env.N, start: +process.env.START, mode: process.env.MODE, txn: process.env.TXN === "1" };
const id = P.mode === "same" ? 1 : 100 + P.w;
const coll = db.getSiblingDB("app").hot;
let ok = 0, transient = 0;
const err = {};
if (P.start > Date.now()) sleep(P.start - Date.now());  // 等同一個起跑時間（sleep，不空轉）
for (let i = 0; i < P.n; i++) {
  let s = null;
  try {
    if (P.txn) {
      s = db.getMongo().startSession();
      s.startTransaction();
      s.getDatabase("app").hot.updateOne({ _id: id }, { $inc: { n: 1 } });
      s.commitTransaction();
    } else {
      coll.updateOne({ _id: id }, { $inc: { n: 1 } });
    }
    ok++;
  } catch (e) {
    const k = e.codeName || String(e.message).slice(0, 40);
    err[k] = (err[k] || 0) + 1;
    if (e.errorLabels && e.errorLabels.includes("TransientTransactionError")) transient++;
    if (s) { try { s.abortTransaction(); } catch (_) { /* 已經結束 */ } }
  } finally {
    if (s) s.endSession();
  }
}
print(JSON.stringify({ w: P.w, mode: P.mode, txn: P.txn, ok: ok, err: err, transientLabel: transient }));
