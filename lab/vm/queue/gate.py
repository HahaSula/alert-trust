"""被測 vmagent 與 vm 之間的小轉送器。只用標準函式庫。

模式（GET /mode?set=<模式>；GET /mode 讀目前的模式）：
  ok        把請求（方法、路徑與 query、body、Host 以外的 header）原樣轉給 vm，回 vm 的狀態碼與 body
  503／400／409   直接回那個狀態碼，不轉送
GET /stats：各模式收到幾個寫入請求（不含 /mode、/stats），另外依 Content-Encoding 分開數。
"""
import http.client
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

UPSTREAM = os.environ.get("GATE_UPSTREAM", "vm:8428")
MODES = ("ok", "503", "400", "409")
STATE = {"mode": os.environ.get("GATE_MODE", "ok")}
STATS = {}
LOCK = threading.Lock()
SKIP = {"host", "content-length", "connection", "transfer-encoding"}


def count(mode, enc, code):
    with LOCK:
        d = STATS.setdefault(mode, {"requests": 0, "by_encoding": {}, "by_status": {}})
        d["requests"] += 1
        d["by_encoding"][enc] = d["by_encoding"].get(enc, 0) + 1
        d["by_status"][str(code)] = d["by_status"].get(str(code), 0) + 1


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def reply(self, code, body=b"", ctype="text/plain"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def control(self):
        u = urlparse(self.path)
        if u.path == "/mode":
            q = parse_qs(u.query)
            if "set" in q:
                m = q["set"][0]
                if m not in MODES:
                    return self.reply(400, f"unknown mode {m}\n".encode()), True
                with LOCK:
                    STATE["mode"] = m
            with LOCK:
                body = json.dumps({"mode": STATE["mode"]}).encode()
            return self.reply(200, body, "application/json"), True
        if u.path == "/stats":
            with LOCK:
                body = json.dumps({"mode": STATE["mode"], "stats": STATS}).encode()
            return self.reply(200, body, "application/json"), True
        return None, False

    def handle_any(self):
        if self.command == "GET":
            _, done = self.control()
            if done:
                return
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        with LOCK:
            mode = STATE["mode"]
        enc = self.headers.get("Content-Encoding") or "none"
        if mode != "ok":
            code = int(mode)
            count(mode, enc, code)
            return self.reply(code, f"gate mode {mode}\n".encode())
        hdrs = {k: v for k, v in self.headers.items() if k.lower() not in SKIP}
        try:
            c = http.client.HTTPConnection(UPSTREAM, timeout=30)
            c.request(self.command, self.path, body=body, headers=hdrs)
            r = c.getresponse()
            data = r.read()
            code = r.status
            ctype = r.getheader("Content-Type") or "text/plain"
            c.close()
        except Exception as e:  # vm 連不上：回 502
            code, data, ctype = 502, f"gate upstream error: {e}\n".encode(), "text/plain"
        count(mode, enc, code)
        self.reply(code, data, ctype)

    do_GET = do_POST = do_PUT = handle_any


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), H).serve_forever()
