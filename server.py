"""TracePilot local single-process incident workbench."""
import json
import logging
import os
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from engine import investigate, summarize, validate
from lab import FAULTS, simulate

ROOT = Path(__file__).resolve().parent
DB = os.getenv("TRACEPILOT_DB", "incidents.sqlite3")
PORT = int(os.getenv("PORT", "8765"))
TOKEN = os.getenv("TRACEPILOT_TOKEN", "")
LLM = os.getenv("TRACEPILOT_LLM") == "1"


@contextmanager
def db():
    conn = sqlite3.connect(DB, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init():
    with db() as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("""CREATE TABLE IF NOT EXISTS incidents(
            id INTEGER PRIMARY KEY, created INTEGER, title TEXT, state TEXT,
            payload TEXT, report TEXT, attempts INTEGER DEFAULT 0, idem TEXT UNIQUE)""")
        con.execute("UPDATE incidents SET state='queued' WHERE state='running'")


        con.execute("""CREATE TABLE IF NOT EXISTS reviews(
            incident INTEGER PRIMARY KEY, decision TEXT, reviewed INTEGER)""")


def review(data):
    if not isinstance(data, dict) or type(data.get("id")) is not int or data.get("decision") not in ("accepted", "rejected"):
        raise ValueError()
    with db() as con:
        changed = con.execute("""INSERT OR IGNORE INTO reviews
            SELECT id,?,? FROM incidents WHERE id=? AND state='ready'""",
            (data["decision"], int(time.time()), data["id"]))
        if changed.rowcount != 1:
            raise ValueError()


def submit(alert, key=None):
    payload = json.dumps(validate(alert), sort_keys=True, allow_nan=False)
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        if key:
            row = con.execute("SELECT id,payload FROM incidents WHERE idem=?", (key,)).fetchone()
            if row:
                if row["payload"] != payload:
                    raise ValueError("Key already used for a different alert")
                return row["id"]
        return con.execute("""INSERT INTO incidents(created,title,state,payload,idem)
            VALUES(?,?,'queued',?,?)""", (int(time.time()), alert["title"], payload, key)).lastrowid


def step():
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        job = con.execute("SELECT * FROM incidents WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
        if not job:
            return False
        con.execute("UPDATE incidents SET state='running', attempts=attempts+1 WHERE id=?", (job["id"],))
    start = time.monotonic()
    try:
        report = investigate(json.loads(job["payload"]))
        if LLM:
            try:
                report["summary"] = summarize(report)
            except Exception:
                report["summary"] = "Local model unavailable. Evidence ranking is still available."
        report["elapsed_ms"] = round((time.monotonic() - start) * 1000, 2)
        state = "ready"
    except Exception:
        logging.exception("Investigation failed for %s", job["id"])
        state = "failed" if job["attempts"] >= 2 else "queued"
        report = {"error": "Investigation failed"}
    with db() as con:
        con.execute("UPDATE incidents SET state=?, report=? WHERE id=?",
                    (state, json.dumps(report), job["id"]))
    return True


def worker():
    while True:
        try:
            if not step():
                time.sleep(.25)
        except sqlite3.Error:
            logging.exception("Queue storage unavailable")
            time.sleep(2)


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, obj, mime="application/json"):
        data = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
        self.end_headers()
        self.wfile.write(data)

    def authorized(self):
        host = self.headers.get("Host")
        port = self.server.server_port
        if host not in (f"localhost:{port}", f"127.0.0.1:{port}"):
            return False
        if self.headers.get("Origin") not in (None, "http://" + host):
            return False
        if TOKEN and self.path.startswith("/api/"):
            return secrets.compare_digest(self.headers.get("Authorization", "").encode(),
                                          ("Bearer " + TOKEN).encode())
        return True

    def do_GET(self):
        if not self.authorized():
            return self.respond(403, {"error": "Access denied"})
        if self.path in ("/", "/app.js", "/style.css"):
            name, mime = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
                          "/style.css": ("style.css", "text/css")}[self.path]
            return self.respond(200, (ROOT / name).read_bytes(), mime)
        with db() as con:
            if self.path == "/health":
                con.execute("SELECT 1")
                return self.respond(200, {"status": "ok"})
            if self.path == "/api/incidents":
                rows = con.execute("SELECT id,title,state,created FROM incidents ORDER BY id DESC LIMIT 100")
                return self.respond(200, [dict(r) for r in rows])
            prefix = "/api/incidents/"
            if self.path.startswith(prefix) and self.path[len(prefix):].isdigit():
                row = con.execute("SELECT * FROM incidents WHERE id=?", (self.path[len(prefix):],)).fetchone()
                if row:
                    result = dict(row)
                    record = con.execute("SELECT decision FROM reviews WHERE incident=?", (row["id"],)).fetchone()
                    result["decision"] = record[0] if record else None
                    del result["idem"]
                    for field in ("payload", "report"):
                        result[field] = json.loads(result[field] or "null")
                    return self.respond(200, result)
        self.respond(404, {"error": "Not found"})

    def do_POST(self):
        if not self.authorized():
            return self.respond(403, {"error": "Access denied"})
        if self.path not in ("/api/incidents", "/api/demo", "/api/review"):
            return self.respond(404, {"error": "Not found"})
        if self.headers.get_content_type() != "application/json":
            return self.respond(415, {"error": "JSON required"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 131072:
                return self.respond(413, {"error": "Invalid body size"})
            data = json.loads(self.rfile.read(size))
            if self.path == "/api/review":
                review(data)
                return self.respond(200, {"id": data["id"]})
            if self.path == "/api/demo":
                data = simulate(secrets.choice(list(FAULTS)), secrets.randbelow(10))
            key = self.headers.get("Idempotency-Key")
            if key is not None and not 1 <= len(key) <= 128:
                raise ValueError("Invalid key")
            ident = submit(data, key if self.path != "/api/demo" else None)
        except (ValueError, RecursionError):
            return self.respond(400, {"error": "Invalid alert or reused key. Check the example schema."})
        self.respond(202, {"id": ident})


if __name__ == "__main__":
    os.umask(0o077)
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    init()
    threading.Thread(target=worker, daemon=True).start()
    print(f"TracePilot running at http://127.0.0.1:{PORT}", flush=True)
    server.serve_forever()
