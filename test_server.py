"""Integration checks through the same WSGI entry point as Gunicorn."""
import base64
import contextlib
import io
import json
import os
import secrets
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from pathlib import Path
from unittest.mock import patch
from wsgiref.util import setup_testing_defaults

import server


def set_demo_fixture_password():
    password = secrets.token_urlsafe(24)
    with contextlib.closing(server.connect()) as db, db:
        db.execute("UPDATE erp_users SET password_hash=? WHERE name='demo'", (server.hash_password(password),))
    return password


class Browser:
    def __init__(self):
        self.sid = self.csrf = ""

    def call(self, path, body=None, *, csrf=True, origin=None, bearer=None, peer="127.0.0.1", forwarded=None, host="erp.example.test"):
        env = {}
        setup_testing_defaults(env)
        env["PATH_INFO"], _, env["QUERY_STRING"] = path.partition("?")
        env["HTTP_HOST"] = host
        env["REMOTE_ADDR"] = peer
        if forwarded:
            env["HTTP_X_FORWARDED_FOR"] = forwarded
        if bearer is not None:
            env["HTTP_AUTHORIZATION"]="Bearer "+bearer
        if self.sid:
            env["HTTP_COOKIE"] = self.sid
        if self.csrf and csrf:
            env["HTTP_X_CSRF_TOKEN"] = self.csrf
        if origin:
            env["HTTP_ORIGIN"] = origin
        if body is not None:
            raw = json.dumps(body).encode()
            env.update(REQUEST_METHOD="POST", CONTENT_TYPE="application/json", CONTENT_LENGTH=str(len(raw)))
            env["wsgi.input"] = io.BytesIO(raw)
        receipt = {}
        def capture(line, headers):
            receipt.update(status=int(line[:3]), headers=dict(headers))
        raw = b"".join(server.application(env, capture))
        headers = receipt["headers"]
        if "Set-Cookie" in headers:
            self.sid = headers["Set-Cookie"].split(";")[0]
        parsed = json.loads(raw) if headers["Content-Type"].startswith("application/json") else raw
        if isinstance(parsed,dict) and "csrf" in parsed:
            self.csrf = parsed["csrf"] or ""
        return receipt["status"], parsed


class ServerSuite(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        env = patch.dict(os.environ, {"ERP_DEMO":"1","ERP_DB":str(Path(self.root.name)/"test.sqlite3")})
        env.start()
        self.addCleanup(env.stop)
        server.initialize()
        self.b = Browser()
        self.demo_password = set_demo_fixture_password()

    def login(self):
        self.assertEqual(self.b.call("/api/login", {"username":"demo","password":self.demo_password})[0], 200)

    def test_profit_http_preview_and_concurrent_save(self):
        from ads import today, DAY
        self.login()
        d = today()
        body = dict(client="山野研究所", quality_bps=1000, first_bps=1000, customer_bps=100,
                    ref_start=str(d-14*DAY), ref_end=str(d-8*DAY), start=str(d-7*DAY), end=str(d-DAY))
        path = "/api/ads/profit-preview"
        self.assertEqual(Browser().call(path, body)[0], 401)
        self.assertEqual(self.b.call(path, body, csrf=False)[0], 403)
        status, result = self.b.call(path, body)
        self.assertEqual(status, 200, result)
        self.assertTrue(result["complete"])
        self.assertEqual(result["material_pct"], 0.5)
        body.update(version=result["version"], _actor="伪造")
        barrier = Barrier(2)

        def save():
            browser = Browser()
            browser.sid, browser.csrf = self.b.sid, self.b.csrf
            barrier.wait(timeout=5)
            return browser.call("/api/ads/profits", body)

        with ThreadPoolExecutor(2) as pool:
            requests = [pool.submit(save) for _ in range(2)]
            records = [f.result() for f in requests]
        self.assertEqual([s for s,_ in records], [200,200], records)
        self.assertEqual(records[0][1]["id"], records[1][1]["id"])
        self.assertEqual(records[0][1]["actor"], "demo")
        self.assertEqual(self.b.call("/api/ads/profits", dict(body, quality_bps=900))[0], 409)
        status, history = self.b.call("/api/ads/profits?client=山野研究所")
        self.assertEqual(status, 200)
        self.assertEqual(history["rows"], [records[0][1]])

    def test_demo_quick_login_is_confined_to_local_demo(self):
        self.assertEqual(self.b.call("/api/login", {"demo":True},host="localhost")[1]["username"], "demo")
        self.assertEqual(self.b.call("/api/login", {"demo":True,"username":"other"},host="localhost")[0],400)
        for route in ({"host":"localhost","peer":"192.0.2.8"},{"host":"localhost","forwarded":"192.0.2.8"},{"host":"erp.example.test"}):
            self.assertEqual(self.b.call("/api/login", {"demo":True}, **route)[0],400)

    def test_login_verification_leaves_writer_free_and_rechecks_password(self):
        replacement = secrets.token_urlsafe(24)
        original_matches = server.matches

        def rotate_during_check(password, encoded):
            valid = original_matches(password, encoded)
            with contextlib.closing(server.connect()) as other, other:
                other.execute("PRAGMA busy_timeout=0")
                other.execute("UPDATE erp_users SET password_hash=? WHERE name='demo'",
                              (server.hash_password(replacement),))
            return valid

        with patch.object(server, "matches", side_effect=rotate_during_check):
            status, _ = self.b.call("/api/login", {"username":"demo", "password":self.demo_password})
        self.assertEqual(status, 401)
        with contextlib.closing(server.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM erp_sessions").fetchone()[0], 0)
        self.assertEqual(self.b.call("/api/login", {"username":"demo", "password":replacement})[0], 200)

    def test_session_access_controls(self):
        self.assertEqual(self.b.call("/api/dashboard")[0],401)
        self.assertEqual(self.b.call("/healthz")[0],200)
        self.assertEqual(self.b.call("/api/session")[1]["authenticated"], False)
        self.assertEqual(self.b.call("/api/login", {"username":"demo","password":"wrong"})[0],401)
        self.login()
        self.assertTrue(self.b.call("/api/session")[1]["authenticated"])
        self.assertEqual(self.b.call("/api/products", {"sku":"new"},csrf=False)[0],403)
        self.assertEqual(self.b.call("/api/products", {"sku":"new"},origin="https://other.example.test")[0],403)
        self.assertEqual(self.b.call("/api/logout", {})[0],200)
        self.assertEqual(self.b.call("/api/dashboard")[0],401)

    def test_proxy_identity_and_static_revalidation(self):
        env={"REMOTE_ADDR":"127.0.0.1","HTTP_X_FORWARDED_FOR":"192.0.2.3, 192.0.2.9"}
        with patch.dict(os.environ,{"ERP_TRUSTED_PROXY":"127.0.0.1"}):
            self.assertEqual(server.login_peer(env),"192.0.2.9")
            self.assertEqual(server.login_peer(dict(env,REMOTE_ADDR="192.0.2.5")),"192.0.2.5")
            self.assertEqual(server.login_peer(dict(env,HTTP_X_FORWARDED_FOR="unknown")),"127.0.0.1")
        static={"PATH_INFO":"/static/app.js","REQUEST_METHOD":"GET"}
        status,body,_,headers=server.route(static)
        self.assertEqual(status,200)
        self.assertTrue(body)
        tag=dict(headers)["ETag"]
        self.assertEqual(server.route(dict(static,HTTP_IF_NONE_MATCH=tag))[:2],(304,b""))

    def test_report_packing_allows_another_writer(self):
        self.login()
        original=server.jobs.xlsx
        def pack(*args):
            with contextlib.closing(server.connect()) as other, other:
                other.execute("PRAGMA busy_timeout=0")
                other.execute("BEGIN IMMEDIATE")
            return original(*args)
        body=dict(kind="orders",start="2026-01-01",end="2026-12-31",request_id="audit-lock-test")
        with patch.object(server.jobs,"xlsx",side_effect=pack):
            status,report=self.b.call("/api/jobs/generate",body)
        self.assertEqual((status,report["state"]),(200,"完成"))
        self.assertEqual(self.b.call("/api/jobs/generate",body)[1]["id"],report["id"])

    def test_viewer_and_static_route(self):
        with contextlib.closing(server.connect()) as db, db:
            db.execute("UPDATE erp_users SET role='viewer' WHERE name='demo'")
        self.login()
        self.assertEqual(self.b.call("/api/products")[0],200)
        self.assertEqual(self.b.call("/api/jobs/generate", {})[0],403)
        self.assertEqual(self.b.call("/static/../server.py")[0],404)
        self.assertEqual(self.b.call("/")[0],200)
        for asset in ("app.js","ads.js","products.js","jobs.js","trade.js","style.css"):
            self.assertEqual(self.b.call("/static/"+asset)[0],200,asset)

    def test_demo_and_production_are_separate(self):
        before = server.connect()
        with contextlib.closing(before):
            count = before.execute("SELECT COUNT(*) FROM tr_orders").fetchone()[0]
        server.initialize()
        with contextlib.closing(server.connect()) as db:
            self.assertEqual(count,db.execute("SELECT COUNT(*) FROM tr_orders").fetchone()[0])
        with patch.dict(os.environ, {"ERP_DEMO":"0"}):
            with self.assertRaises(RuntimeError):
                server.initialize()
            self.assertEqual(self.b.call("/healthz")[0],503)
        production_password = secrets.token_urlsafe(24)
        with patch.dict(os.environ, {"ERP_DEMO":"0","ERP_DB":str(Path(self.root.name)/"production.sqlite3"),
                                    "ERP_ADMIN_USER":"alice","ERP_ADMIN_PASSWORD":production_password}):
            server.initialize()
            self.assertFalse(self.b.call("/api/session")[1]["demo"])
            self.assertEqual(self.b.call("/api/login", {"demo": True},host="localhost")[0],400)
            self.assertEqual(self.b.call("/api/login", {"username":"demo","password":self.demo_password})[0],401)
            self.assertEqual(self.b.call("/api/login", {"username":"alice","password":production_password})[0],200)
            view = self.b.call("/api/dashboard")[1]
            self.assertEqual(view["trade"]["order_count"],0)

    def test_concurrent_repayments_cannot_double_clear_an_order(self):
        self.login()
        target = next(row for row in self.b.call("/api/trade/orders")[1]["rows"]
                      if row["ar_cents"] > row["received_cents"])
        amount = target["ar_cents"] - target["received_cents"]
        barrier = Barrier(2)
        sid, token = self.b.sid, self.b.csrf
        def submit(ref):
            b = Browser()
            b.sid, b.csrf = sid, token
            barrier.wait(timeout=5)
            return b.call("/api/trade/payments", {"order_id":target["id"],"amount":amount,
                          "paid_on":target["ordered_on"],"side":"ar","ref":ref})[0]
        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(submit, ["concurrent-A","concurrent-B"]))
        self.assertEqual(sorted(statuses),[200,400])
        with contextlib.closing(server.connect()) as db:
            row = db.execute("SELECT ar_cents,received_cents FROM tr_lines WHERE id=?",
                             (target["id"],)).fetchone()
            self.assertEqual(row[0],row[1])
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")

    def test_one_group_order_to_money_and_export(self):
        self.login()
        def post(path, payload):
            code, result = self.b.call(path, payload)
            self.assertEqual(code,200,result)
            return result
        group = {"code":"QA-T","name":"验收团","client":"独立客户","brand":"独立品牌",
                 "starts_on":"2026-01-01","ends_on":"2026-01-31","mechanism":"标准价",
                 "items":[{"sku":"QA-SKU","name":"验收品","kind":"代发","warehouse":"品牌仓",
                           "retail_cents":9900,"supply_cents":7000,"cost_cents":5000}]}
        post("/api/trade/groups",group)
        order = {"source_id":"QA-R","order_no":"QA-N","line_no":"1","qty":10,"group_code":"QA-T",
                 "sku":"QA-SKU","ordered_on":"2026-01-06","retail_cents":9900,"status":"已发货"}
        line_id = post("/api/trade/orders", order)["id"]
        self.assertTrue(post("/api/trade/orders",order)["duplicate"])
        post("/api/trade/refunds",{"source_id":"QA-F","order_id":line_id,"occurred_on":"2026-02-02","qty":2})
        for side, amount in (("ar",30000),("ap",20000)):
            post("/api/trade/payments",{"order_id":line_id,"side":side,"amount":amount,
                                        "ref":"QA-"+side,"paid_on":"2026-02-03"})
        line = self.b.call("/api/trade/orders?group_code=QA-T")[1]["rows"][0]
        self.assertEqual((line["net_sales_cents"],line["ar_cents"]-line["received_cents"],
                          line["ap_cents"]-line["paid_cents"]), (79200,26000,20000))
        self.assertEqual(self.b.call("/api/trade/refunds",{"source_id":"QA-too-many","order_id":line_id,
                                                               "occurred_on":"2026-02-05","qty":9})[0],400)
        report = post("/api/jobs/generate",{"kind":"orders","start":"2026-01-06","end":"2026-01-06"})
        excel = self.b.call(f"/api/jobs/reports/{report['id']}/download")[1]
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(excel["content"]))) as xlsx:
            self.assertIsNone(xlsx.testzip())
            self.assertIn("QA-N",xlsx.read("xl/worksheets/sheet1.xml").decode())
        with contextlib.closing(server.connect()) as db:
            self.assertGreater(db.execute("SELECT COUNT(*) FROM erp_audit").fetchone()[0], 3)

if __name__ == "__main__":
    unittest.main()
