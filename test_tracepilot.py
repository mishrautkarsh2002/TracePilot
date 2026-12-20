import tempfile
import unittest
import threading
import json
from unittest.mock import patch
from http.client import HTTPConnection
import server as s
from lab import simulate, FAULTS
from engine import investigate, SERVICES


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = patch.multiple(s, DB=tmp.name + "/test.db", LLM=False, TOKEN="")
        p.start()
        self.addCleanup(p.stop)
        s.init()

    def test_rank_and_refs(self):
        for cause in FAULTS:
            for i in range(10):
                a = simulate(cause, i)
                result = investigate(a)
                h = result["ranked"][0]
                self.assertEqual((h["cause"], h["service"]), (cause, SERVICES[i % 5]))
                for n in h["evidence"]:
                    event = a["events"][n-1]
                    self.assertEqual(event["service"], h["service"])
                    self.assertLessEqual(event["age_s"], 900)

    def test_uncertain(self):
        a = simulate("cpu")
        a["events"] = a["events"][:2]
        self.assertFalse(investigate(a)["ranked"])
        a["events"] = simulate("cpu")["events"][4:6] + simulate("cpu", 2)["events"][4:6]
        self.assertEqual(investigate(a)["verdict"], "Needs investigation")

    def test_recovery(self):
        a = simulate("pool")
        self.assertEqual(s.submit(a, "one"), s.submit(a, "one"))
        with self.assertRaises(ValueError):
            s.submit(simulate("disk"), "one")
        with s.db() as c:
            c.execute("UPDATE incidents SET state='running'")
        s.init()
        self.assertTrue(s.step())
        self.assertFalse(s.step())
        with s.db() as c:
            self.assertEqual(c.execute("SELECT state FROM incidents").fetchone()[0], "ready")

    def test_retries(self):
        s.submit(simulate("cache"))
        with patch.object(s, "investigate", side_effect=RuntimeError), patch.object(s.logging, "exception"):
            for _ in range(3):
                self.assertTrue(s.step())
            self.assertFalse(s.step())
        with s.db() as c:
            self.assertEqual(c.execute("SELECT state FROM incidents").fetchone()[0], "failed")

    def test_invalid(self):
        for value in [float("nan"), -1, 101, True]:
            a = simulate("cpu")
            a["events"][4]["value"] = value
            with self.assertRaises(ValueError):
                s.submit(a)

    def test_http(self):
        with s.ThreadingHTTPServer(("127.0.0.1", 0), s.Handler) as srv:
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                def request(method, path, body=None, **headers):
                    conn = HTTPConnection("127.0.0.1", srv.server_port, timeout=3)
                    conn.request(method, path, body, {"Content-Type": "application/json", **headers})
                    res = conn.getresponse()
                    return res.status, res.read()
                self.assertEqual(request("GET", "/")[0], 200)
                self.assertEqual(request("GET", "/server.py")[0], 404)
                self.assertEqual(request("POST", "/api/demo", "{}", Origin="https://example.org")[0], 403)
                with patch.object(s, "TOKEN", "test"):
                    self.assertEqual(request("GET", "/api/incidents")[0], 403)
                status, data = request("POST", "/api/incidents", json.dumps(simulate("cpu")))
                self.assertEqual(status, 202)
                s.step()
                report = request("GET", "/api/incidents/" + str(json.loads(data)["id"]))
                self.assertEqual(json.loads(report[1])["report"]["ranked"][0]["cause"], "cpu")
            finally:
                srv.shutdown()

    def test_review_and_mcp(self):
        import mcp_stdio as m
        ident = s.submit(simulate("cpu"))
        s.step()
        with patch.object(m, "DB", s.DB):
            report = m.query({"name": "diagnosis", "arguments": {"id": ident}})
            self.assertEqual(report["ranked"][0]["cause"], "cpu")
            self.assertNotIn("payload", report)
        s.review({"id": ident, "decision": "accepted"})
        with self.assertRaises(ValueError):
            s.review({"id": ident, "decision": "rejected"})
