"""Preview and confirm spend and wallet files over real loopback TCP in a disposable DB.

Run: python3 qa/import_burst.py > /tmp/hexu-import-burst.json
Wire timings include the server barrier. No external platform credentials are used.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
import json
import math
import os
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import time
from unittest.mock import patch
from urllib.parse import urlencode
from wsgiref.simple_server import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ads
import server
from qa.concurrent_writes import QuietHandler, ThreadedServer

IMPORT = '/api/jobs/import'
N = 20
DAY = '2026-05-01'
KINDS = ('spend', 'wallets')
FIELDS = {'spend': ('account_id', 'spend', 'ad_spend'),
          'wallets': ('wallet_id', 'balance', 'ad_wallets')}


def waves():
    for kind in KINDS:
        for mode in ('same_file', 'same_record', 'distinct'):
            yield kind+'_'+mode, mode, [kind]*N
    yield 'peak_60', 'distinct', list(KINDS)*30


def entries(label, mode, kinds):
    return [(kind, f'{label}-{i if mode=="distinct" else 0}',
             10000+(0 if mode=='same_file' else i)) for i,kind in enumerate(kinds)]


def file_body(kind, key, amount):
    id_col, value_col, _ = FIELDS[kind]
    header, row = f'{id_col},date,{value_col}', f'{key},{DAY},{amount}'
    if kind == 'spend':
        header += ',eligible'
        row += f',{amount}'
    return dict(kind=kind,filename=f'{key}-{amount}.csv',text=f'{header}\n{row}\n')


def setup(db):
    for label, mode, kinds in waves():
        for kind,key in dict.fromkeys((k,r) for k,r,_ in entries(label,mode,kinds)):
            ads.account(db,dict(account_id=key,wallet_id=key,client='验收客户',start_date=DAY))
            if mode=='same_record':
                if kind=='spend':
                    ads.spend_row(db,dict(account_id=key,date=DAY,spend=100,eligible=100))
                else:
                    ads.wallet_snapshot(db,dict(wallet_id=key,date=DAY,balance=100))


def ledger():
    with closing(server.connect()) as db:
        rows = {}
        for kind,(identifier,amount,table) in FIELDS.items():
            for key,value in db.execute(f'SELECT {identifier},{amount} FROM {table} WHERE date=?',(DAY,)):
                rows[kind,key] = (value,ads.record_version(db,kind,key,DAY))
        batches = db.execute('SELECT COUNT(*) FROM job_imports').fetchone()[0]
        return rows,batches


def run(port, users, admin, gates):
    def call(path, body=None, session=None, wave=None):
        headers = {'Content-Type':'application/json',**(session or {})}
        if wave:
            headers['X-QA-Wave'] = wave
        payload = json.dumps(body).encode() if body is not None else None
        with closing(HTTPConnection('127.0.0.1',port,timeout=45)) as conn:
            conn.request('POST' if payload else 'GET',path,payload,headers)
            response = conn.getresponse()
            result = json.loads(response.read())
            if path=='/api/login':
                if response.status!=200:
                    raise RuntimeError(f'Login failed: HTTP {response.status}')
                return {'Cookie':response.getheader('Set-Cookie').split(';')[0],
                        'X-CSRF-Token':result['csrf']}
            return response.status,result

    sessions = [call('/api/login',account) for account in users]
    reviewer = call('/api/login',admin)
    if len({s['Cookie'] for s in sessions}) != N:
        raise RuntimeError('Expected independent operator sessions')
    cases = []
    expected_events = {name:Counter() for name in ('preview','ok','duplicate','conflict')}
    with ThreadPoolExecutor(max_workers=60) as pool:
        for label,mode,kinds in waves():
            records = entries(label,mode,kinds)
            n = len(records)
            bodies = [file_body(*r) for r in records]
            before,batches = ledger()

            def preview(i):
                return call(IMPORT,dict(bodies[i],preview=True),sessions[i%N])

            previews = list(pool.map(preview,range(n)))
            valid = sum(status==200 and bool(p.get('preview_token')) and p.get('count')==1
                        and p.get('duplicate') is False and p.get('conflicts')==int(mode=='same_record')
                        and isinstance(p.get('examples'),list) and (mode!='same_record' or p['examples']!=[])
                        for status,p in previews)
            unchanged = ledger()==(before,batches)
            if valid!=n or not unchanged:
                cases.append(dict(case=label,passed=False,preview_ok=valid,preview_unchanged=unchanged,
                                  preview_http=Counter(s for s,_ in previews)))
                continue

            gates[label] = threading.Barrier(n,timeout=20)
            def confirm(i):
                payload = dict(bodies[i],preview_token=previews[i][1]['preview_token'])
                start = time.monotonic()
                status,data = call(IMPORT,payload,sessions[i%N],label)
                return status,data,(time.monotonic()-start)*1000

            start = time.monotonic()
            results = list(pool.map(confirm,range(n)))
            duration = time.monotonic()-start
            times = sorted(round(ms,2) for _,_,ms in results)
            winners = [i for i,(s,r,_) in enumerate(results) if s==200 and r.get('duplicate') is False]
            duplicates = [i for i,(s,r,_) in enumerate(results) if s==200 and r.get('duplicate') is True]
            conflicts = [i for i,(s,_,_) in enumerate(results) if s==409]
            for event,indices in [('preview',range(n)),('ok',winners),('duplicate',duplicates),('conflict',conflicts)]:
                expected_events[event].update(users[i%N]['username'] for i in indices)
            expected = {'distinct':(n,0,0),'same_file':(1,n-1,0),'same_record':(1,0,n-1)}[mode]
            batch_ids = {r.get('id') for s,r,_ in results if s==200}
            expected_rows = before.copy()
            for i in winners:
                kind,key,amount = records[i]
                expected_rows[kind,key] = (amount,before.get((kind,key),(0,0))[1]+1)
            after,batch_count = ledger()
            ledger_ok = after==expected_rows and batch_count-batches==expected[0]
            counts = (len(winners),len(duplicates),len(conflicts))
            passed = counts==expected and len(batch_ids)==expected[0] and None not in batch_ids and ledger_ok
            cases.append(dict(case=label,passed=passed,concurrency=n,preview_ok=valid,preview_unchanged=unchanged,
                              committed=counts[0],duplicate=counts[1],conflict=counts[2],ledger_ok=ledger_ok,
                              http_status=Counter(s for s,_,_ in results),elapsed_ms=round(duration*1000,2),
                              requests_per_second=round(n/duration,2),
                              latency_ms=dict(p50=times[math.ceil(n*.50)-1],p95=times[math.ceil(n*.95)-1],max=times[-1])))

    traces = {}
    all_requests = set()
    for result,expected in expected_events.items():
        params = dict(q=IMPORT,result=result)
        events=[]
        for _ in range(5):
            status,page = call('/api/trace?'+urlencode(params),session=reviewer)
            if status!=200:
                break
            events.extend(page['rows'])
            if not page.get('next_before'):
                break
            params['before'] = page['next_before']
        actors = Counter(row.get('name') for row in events)
        requests = {row.get('request_id') for row in events}
        passed = (status==200 and len(events)==sum(expected.values()) and actors==expected and
                  all_requests.isdisjoint(requests) and
                  len(requests)==len(events) and all(requests) and
                  all(row.get('result')==result and IMPORT in row.get('action','') for row in events))
        all_requests.update(requests)
        traces[result] = dict(passed=passed,http=status,count=len(events),unique_requests=len(requests),
                              actors_match=actors==expected)
    with closing(server.connect()) as db:
        integrity = db.execute('PRAGMA integrity_check').fetchone()[0]
        fk = len(db.execute('PRAGMA foreign_key_check').fetchall())
    rows,batches = ledger()
    passed = (all(c['passed'] for c in cases) and all(t['passed'] for t in traces.values())
              and integrity=='ok' and fk==0 and len(all_requests)==360)
    return dict(passed=passed,transport='loopback TCP HTTP',operators=N,peak_concurrency=60,
                previews=sum(len(kinds) for _,_,kinds in waves()),
                confirmations=sum(c.get('concurrency',0) for c in cases),cases=cases,trace=traces,
                ledger=dict(records=len(rows),batches=batches,integrity=integrity,foreign_key_errors=fk))


def main():
    gates = {}
    def simultaneous(environ,start_response):
        wave = environ.get('HTTP_X_QA_WAVE')
        if wave and environ['PATH_INFO']==IMPORT:
            gates[wave].wait()
        return server.application(environ,start_response)

    admin = dict(username='qa-admin',password=secrets.token_urlsafe(30))
    users = [dict(username=f'qa-operator-{i}',password=secrets.token_urlsafe(24)) for i in range(N)]
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{
            'ERP_DB':str(Path(tmp)/'burst.sqlite3'),'ERP_DEMO':'0','ERP_SECURE_COOKIE':'0',
            'ERP_ADMIN_PASSWORD':admin['password'],'ERP_ADMIN_USER':admin['username']},clear=True):
        server.initialize()
        with closing(server.connect()) as db:
            for user in users:
                server.maintain_user(db,user['username'],user['password'],'operations')
            with db:
                setup(db)
        with make_server('127.0.0.1',0,simultaneous,ThreadedServer,QuietHandler) as listener:
            thread = threading.Thread(target=listener.serve_forever,daemon=True)
            thread.start()
            try:
                report = run(listener.server_port,users,admin,gates)
            finally:
                listener.shutdown()
                thread.join()
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return 0 if report['passed'] else 1


if __name__=='__main__':
    raise SystemExit(main())
