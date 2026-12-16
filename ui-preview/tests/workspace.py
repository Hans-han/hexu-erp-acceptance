"""Ephemeral local HTTP server for login, real CSRF, write/readback and logout tests."""
from contextlib import closing
import json
import os
from pathlib import Path
import sys
import signal
import tempfile
from wsgiref.simple_server import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from test_live_compact_ads import row
import server

signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    for name in list(os.environ):
        if name.startswith("ERP_"):
            del os.environ[name]
    os.environ.update(ERP_DEMO='0',ERP_DB=str(root/'db'),ERP_ADMIN_USER='tester',
        ERP_ADMIN_PASSWORD=sys.stdin.readline().strip(),ERP_SECURE_COOKIE='0',
        ERP_AGENT_FILE=str(root/'ads'),ERP_AGENT_READER='worker',ERP_GROUP_EDITOR='worker')
    (root/'ads').write_text(json.dumps({'version':1,'agent_id':4,'days':{
        f'2026-12-{d:02d}':[row(amount=10000 if d<=7 else 11000)] for d in range(1,15)}}))
    server.initialize()
    with closing(server.connect()) as db, db:
        db.executemany("INSERT INTO erp_users(name,password_hash,role) SELECT ?,password_hash,'viewer' "
                       "FROM erp_users WHERE name='tester'",[('worker',),('ordinary',)])
    with make_server('127.0.0.1',0,server.application) as httpd:
        print(httpd.server_port,flush=True)
        httpd.serve_forever()
