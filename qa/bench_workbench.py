"""Compare authenticated MCP reads on deterministic, disk-backed SQLite data."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import statistics
import sys
import tempfile
import time
from contextlib import closing
from unittest.mock import patch


def seed(db, count):
    groups = [f"G{i:03}" for i in range(100)]
    db.executemany("INSERT INTO tr_groups VALUES(?,?,'Client','Brand','2026-01-01','2026-12-31','',1,1)",
                   [(g,g) for g in groups])
    db.executemany("INSERT INTO tr_stock(sku,warehouse,owner,kind,on_hand,updated_on) VALUES(?,'W','O','自有',100,'2026-01-01')",
                   [(f"S{i:06}",) for i in range(count)])
    db.executemany("INSERT INTO tr_items VALUES(?,?,?,200,150,100,'W','O')",
                   [(groups[i%100], f"S{i:06}", f"商品{i}") for i in range(count)])
    db.executemany("""INSERT INTO tr_orders(source_id,order_no,line_no,group_code,sku,warehouse,owner,
                   ordered_on,qty,supply_cents,cost_cents,status,rank,initial_rank)
                   VALUES(?,?,'1',?,?,'W','O','2026-01-02',1,150,100,'待发货',0,0)""",
                   [(str(i),str(i),groups[i%100],f"S{i:06}") for i in range(count)])
    def claims():
        for i in range(count):
            key=f"C{i:06}"
            row=dict(order_no=key,line_no="1",sku=f"S{i:06}",qty=1,ordered_on="2026-01-02",warehouse="W")
            yield key,key,json.dumps(row),json.dumps([groups[i%100]])
    db.executemany("""INSERT INTO tr_claims(source_id,tenant,shop,source_order,line_no,payload,
                   allowed_groups,modified) VALUES(?,'T','Shop',?,'1',?,?,'2026-01-02')""", claims())
    db.execute("ANALYZE")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout",type=Path,default=Path(__file__).resolve().parents[1])
    parser.add_argument("--size",type=int,default=20000)
    parser.add_argument("--runs",type=int,default=5)
    args=parser.parse_args()
    if args.size < 51 or args.runs < 1:
        parser.error("size must be at least 51 and runs at least 1")
    sys.path.insert(0,str(args.checkout.resolve()))
    import server
    from qa.accept_http import HTTP
    token=secrets.token_urlsafe(32)
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,dict(
            ERP_DB=str(Path(tmp)/"bench.sqlite3"),ERP_DEMO="0",ERP_ADMIN_USER="bench",
            ERP_ADMIN_PASSWORD=secrets.token_urlsafe(32),ERP_MCP_USER="bench",ERP_MCP_TOKEN=token)):
        server.initialize()
        with closing(server.connect()) as db, db:
            seed(db,args.size)
        with closing(HTTP("pair")) as browser:
            for name,params in (("get_stock",{"sku":f"S{args.size//2:06}"}),("list_pending_claims",{"offset":0})):
                message=dict(jsonrpc="2.0",id=1,method="tools/call",params=dict(name=name,arguments=params))
                samples=[]
                for i in range(args.runs+1):
                    start=time.perf_counter()
                    body=browser.call("/mcp",message,bearer=token)
                    elapsed=(time.perf_counter()-start)*1000
                    if body["result"].get("isError"):
                        raise RuntimeError("MCP read failed")
                    result=body["result"]["structuredContent"]
                    if name=="get_stock":
                        assert len(result["rows"])==1 and result["rows"][0]["available"]==99
                    else:
                        assert result["next_offset"]==50 and len(result["rows"])==50
                        assert all(r["candidates"]==[f"G{j:03}"] for j,r in enumerate(result["rows"]))
                    if i:
                        samples.append(elapsed)
                digest=hashlib.sha256(json.dumps(result,sort_keys=True).encode()).hexdigest()
                print(json.dumps(dict(tool=name,rows_per_table=args.size,sqlite=sqlite3.sqlite_version,
                      transport="HTTP socketpair",milliseconds=samples,median_ms=statistics.median(samples),
                      result_sha256=digest)),flush=True)


if __name__=="__main__":
    main()
