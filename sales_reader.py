"""Bounded, read-only Jackyun sales feed. No raw responses, credential files or ledger imports."""
import argparse
import jackyun_api
from datetime import datetime, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import sys
import order_snapshot as snap


def refresh(path, fetch, end, hours=24):
    start = end - timedelta(hours=hours) + timedelta(seconds=1)
    result = snap.collect(start.strftime(snap.TIME_FORMAT),end.strftime(snap.TIME_FORMAT),fetch,page_size=200)
    if result["excluded_orders"] and not result["rows"]:
        raise ValueError("没有可展示的销售单")
    prior = snap.page(path)
    if prior["end"] and prior["end"] > result["end"]:
        raise ValueError("不允许回退到更早的销售单快照")
    snap.publish(path,result,group_read=True)
    stored = snap.page(path)
    if (stored["state"] not in ("ready","stale") or stored["total"] != len(result["rows"])
            or stored["end"] != result["end"]):
        raise ValueError("销售单快照回读失败")
    return stored


def run(args):
    expiry=datetime.strptime(args.until,snap.TIME_FORMAT)
    if snap._now()>expiry:
        print("已到查询截止时间，保留上次销售单快照")
        return
    app=json.loads((Path(os.environ["CREDENTIALS_DIRECTORY"])/"app.json").read_text())
    env=dict(HOME="/nonexistent",LANG="C.UTF-8",PATH="/usr/bin:/bin",
             JKY_APP_KEY=app["app_key"],JKY_APP_SECRET=app["app_secret"])
    if not env["JKY_APP_KEY"] or not env["JKY_APP_SECRET"]:
        raise ValueError("缺少销售单凭证")
    calls = 0
    def fetch(params):
        nonlocal calls
        if snap._now()>expiry or calls>=20:
            raise ValueError("达到本轮查询上限，保留上次完整销售单快照")
        calls+=1
        if not args.cli:
            return jackyun_api.call(snap.METHOD, params, app, timeout=45)
        p=subprocess.run([args.cli,"api","call","--method",snap.METHOD,"--json",json.dumps(params)],
                         env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=45)
        if p.returncode or len(p.stdout)>24000000:
            raise ValueError("销售单请求失败或单页数据过大")
        return json.loads(p.stdout,parse_float=Decimal)
    result=refresh(args.output,fetch,snap._now()-timedelta(minutes=2),args.hours)
    print("sales window",result["start"],result["end"],"pages",calls,"lines",result["total"],
          "excluded",result["excluded_orders"],"checked rows",len(result["rows"]),
          "amounts available",sum(row["amount_cents"] is not None for row in result["rows"]))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--cli", help="显式选择 CLI，默认通过 HTTPS API 读取")
    parser.add_argument("--output",required=True)
    parser.add_argument("--until",required=True)
    parser.add_argument("--hours",type=int,choices=range(1,169),default=24)
    try:
        run(parser.parse_args())
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError, RecursionError) as exc:
        # upstream exceptions may contain personal data or credentials
        tb=exc.__traceback__
        while tb.tb_next:
            tb=tb.tb_next
        print("sales sync failed",type(exc).__name__,Path(tb.tb_frame.f_code.co_filename).name,tb.tb_lineno,file=sys.stderr)
        sys.exit(1)
