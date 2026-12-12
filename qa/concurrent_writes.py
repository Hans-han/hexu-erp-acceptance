"""Run 20 independent operators over loopback TCP on a disposable SQLite WAL database.

Usage: python3 qa/concurrent_writes.py > /tmp/hexu-concurrent.json
The server gate releases all writers at once. Latencies include waiting at the gate.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import secrets
from socketserver import ThreadingMixIn
import sys
import tempfile
import threading
import time
from unittest.mock import patch
from wsgiref.simple_server import WSGIServer, WSGIRequestHandler, make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server

N = 20
ORDERS = '/api/trade/orders'


class ThreadedServer(ThreadingMixIn, WSGIServer):
    request_queue_size = 64


class QuietHandler(WSGIRequestHandler):
    def log_message(self, *args):
        pass


def run(port, credentials):
    def request(path, body=None, session=None):
        headers = {'Content-Type': 'application/json', **(session or {})}
        payload = json.dumps(body).encode() if body is not None else None
        with closing(HTTPConnection('127.0.0.1', port, timeout=35)) as conn:
            conn.request('POST' if payload else 'GET', path, payload, headers)
            response = conn.getresponse()
            data = json.loads(response.read())
            if path != ORDERS and response.status != 200:
                raise RuntimeError(f'{path} returned HTTP {response.status}')
            if path == '/api/login':
                return {'Cookie': response.getheader('Set-Cookie').split(';')[0], 'X-CSRF-Token': data['csrf']}
            return response.status, data

    sessions = [request('/api/login', account) for account in credentials]
    if len({s['Cookie'] for s in sessions}) != N:
        raise RuntimeError('Expected distinct sessions')
    day = server.trade.today().isoformat()
    item = dict(sku='QA', name='并发样品', warehouse='测试仓', kind='自有',
                cost_cents=100, supply_cents=200, retail_cents=300)
    request('/api/trade/groups', dict(code='LOAD', name='并发验收', brand='测试品牌', client='测试客户',
                                     starts_on=day, ends_on=day, items=[item]), sessions[0])
    request('/api/trade/stock', dict(ref='COUNT', sku='QA', warehouse='测试仓', owner='本公司',
                                    occurred_on=day, quantity=N+2), sessions[0])

    def write(index):
        source = keys[index]
        payload = dict(source_id=source, order_no=source, line_no='1', group_code='LOAD',
                       sku='QA', qty=1, ordered_on=day, status='已发货')
        start = time.monotonic()
        status, result = request(ORDERS, payload, sessions[index])
        return status, result, (time.monotonic()-start)*1000

    cases = []
    with ThreadPoolExecutor(max_workers=N) as pool:
        for case, keys, expected, remaining in [
            ('distinct', [f'NEW-{i}' for i in range(N)], (N, 0, 0), 2),
            ('same_source', ['REPLAY']*N, (1, N-1, 0), 1),
            ('last_unit', [f'LAST-{i}' for i in range(N)], (1, 0, N-1), 0),
        ]:
            start = time.monotonic()
            results = list(pool.map(write, range(N)))
            elapsed = time.monotonic() - start
            times = sorted(round(ms, 2) for _, _, ms in results)
            created = sum(s == 200 and r.get('duplicate') is False for s, r, _ in results)
            duplicate = sum(s == 200 and r.get('duplicate') is True for s, r, _ in results)
            rejected = sum(s == 400 and r.get('error') == '自有仓可用库存不足' for s, r, _ in results)
            ids = {r.get('id') for s, r, _ in results if s == 200}
            stock = request('/api/trade/stock?sku=QA', session=sessions[0])[1]['rows'][0]
            inventory = {k: stock[k] for k in ('on_hand', 'reserved', 'available')}
            passed = ((created, duplicate, rejected) == expected and None not in ids and len(ids) == expected[0]
                      and inventory == dict(on_hand=remaining, reserved=0, available=remaining))
            cases.append(dict(case=case, passed=passed, created=created, duplicate=duplicate,
                              insufficient_stock=rejected, unique_order_ids=len(ids), stock=inventory,
                              http_status=Counter(s for s, _, _ in results), elapsed_ms=round(elapsed*1000, 2),
                              requests_per_second=round(N/elapsed, 2),
                              latency_ms=dict(p50=times[9], p95=times[18], max=times[-1])))
    with closing(server.connect()) as db:
        ledger = dict(db.execute("""SELECT COUNT(*) AS orders, COUNT(DISTINCT source_id) AS sources,
            SUM(qty) AS qty, SUM(ar_cents) AS receivable_fen, SUM(ap_cents) AS payable_fen FROM tr_lines""").fetchone())
        ledger.update(db.execute("""SELECT COUNT(*) AS shipments, -SUM(delta) AS shipped_qty
            FROM tr_stock_moves WHERE ref LIKE 'ship:%'""").fetchone())
        ledger['integrity'] = db.execute('PRAGMA integrity_check').fetchone()[0]
        ledger['foreign_key_errors'] = len(db.execute('PRAGMA foreign_key_check').fetchall())
        ledger['journal_mode'] = db.execute('PRAGMA journal_mode').fetchone()[0]
    amount = N+2
    expected = dict(orders=amount, sources=amount, qty=amount, receivable_fen=amount*200,
                    payable_fen=amount*100, shipments=amount, shipped_qty=amount, integrity='ok',
                    foreign_key_errors=0, journal_mode='wal')
    return dict(passed=ledger == expected and all(c['passed'] for c in cases), transport='loopback TCP HTTP',
                operators=N, concurrency=N, order_posts=N*len(cases), initial_inventory=amount,
                cases=cases, ledger=ledger, expected_ledger=expected)


def main():
    gate = threading.Barrier(N, timeout=15)

    def simultaneous(environ, start_response):
        if environ['PATH_INFO'] == ORDERS and environ['REQUEST_METHOD'] == 'POST':
            gate.wait()
        return server.application(environ, start_response)

    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
        'ERP_DB': str(Path(tmp)/'concurrent.sqlite3'), 'ERP_ADMIN_PASSWORD': secrets.token_urlsafe(30),
        'ERP_SECURE_COOKIE': '0', 'ERP_DEMO': '0'}, clear=True):
        server.initialize()
        users = [dict(username=f'load-{i}', password=secrets.token_urlsafe(24)) for i in range(N)]
        with closing(server.connect()) as db:
            for user in users:
                server.maintain_user(db, user['username'], user['password'], 'operations')
        with make_server('127.0.0.1', 0, simultaneous, ThreadedServer, QuietHandler) as listener:
            thread = threading.Thread(target=listener.serve_forever, daemon=True)
            thread.start()
            try:
                report = run(listener.server_port, users)
            finally:
                listener.shutdown()
                thread.join()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
