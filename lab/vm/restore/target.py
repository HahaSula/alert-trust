"""假 target：三個 gauge（lab_a、lab_b、lab_k），值可以在執行中改。

GET /metrics                  Prometheus 文字格式
GET /set?name=lab_b&value=0   改一個值，回傳目前三個值（JSON）
GET /values                   目前三個值（JSON）
起始值來自環境變數 LAB_INIT（例如 lab_a=0,lab_b=0,lab_k=1）。只用標準函式庫。
"""
import json
import os
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

NAMES = ("lab_a", "lab_b", "lab_k")
VALS = {n: 0.0 for n in NAMES}
for kv in os.environ.get("LAB_INIT", "").split(","):
    if "=" in kv:
        k, v = kv.split("=", 1)
        if k.strip() in VALS:
            VALS[k.strip()] = float(v)
LOCK = threading.Lock()


class H(BaseHTTPRequestHandler):
    def reply(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path == "/metrics":
            with LOCK:
                body = "".join(f"{n} {VALS[n]:g}\n" for n in NAMES)
            return self.reply(200, body, "text/plain")
        if u.path == "/set":
            name, value = q.get("name", [""])[0], q.get("value", [""])[0]
            if name not in VALS:
                return self.reply(400, "unknown name\n", "text/plain")
            try:
                v = float(value)
            except ValueError:
                return self.reply(400, "bad value\n", "text/plain")
            with LOCK:
                VALS[name] = v
        if u.path in ("/set", "/values"):
            with LOCK:
                body = json.dumps(VALS)
            return self.reply(200, body, "application/json")
        return self.reply(404, "not found\n", "text/plain")

    def log_message(self, *a):
        pass


ThreadingHTTPServer(("", 8000), H).serve_forever()
