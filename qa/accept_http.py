"""Isolated ERP acceptance via HTTP. The default transport starts a private loopback TCP listener."""
import argparse
import base64
import contextlib
import csv
import datetime as dt
import hashlib
import http.client
import io
import json
import os
import platform
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from unittest.mock import patch
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server

SOURCES = {
    "O1":"https://github.com/odoo/odoo/blob/089ea3e3188ca030945a33043bb1f94867ff88dd/addons/stock/tests/test_move.py#L80-L114",
    "O2":"https://github.com/odoo/odoo/blob/089ea3e3188ca030945a33043bb1f94867ff88dd/addons/stock/tests/test_move.py#L210-L256",
    "E1":"https://github.com/frappe/erpnext/blob/835041c951e2b8e33c6c8c7362a16b704d6232ec/erpnext/accounts/doctype/payment_entry/test_payment_entry.py#L846-L874",
    "E2":"https://github.com/frappe/erpnext/blob/835041c951e2b8e33c6c8c7362a16b704d6232ec/erpnext/accounts/doctype/payment_entry/test_payment_entry.py#L819-L845",
}
KINDS = "accounts,spend,wallets,stock,orders,retail,refunds,payments"

class Handler(WSGIRequestHandler):
    def log_message(self, *args):
        pass

class HTTP:
    def __init__(self, transport):
        self.transport = transport
        if transport == "tcp":
            self.srv = make_server("127.0.0.1", 0, server.application, handler_class=Handler)
            self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
            self.thread.start()
        else:
            self.srv = WSGIServer(("127.0.0.1", 0), Handler, bind_and_activate=False)
            self.srv.server_name, self.srv.server_port = "localhost", 80
            self.srv.setup_environ()
            self.srv.set_app(server.application)
        self.cookie = self.csrf = ""
        self.log = []

    def close(self):
        if self.transport == "tcp":
            self.srv.shutdown()
            self.thread.join()
        self.srv.server_close()

    def call(self, path, payload=None, *, bearer=None, use_csrf=True, expected=200):
        method = "GET" if payload is None else "POST"
        port = self.srv.server_port
        client = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        if self.transport == "pair":
            client.sock, other = socket.socketpair()
            client.sock.settimeout(10)
            def serve():
                with other:
                    Handler(other, ("127.0.0.1", 0), self.srv)
            thread = threading.Thread(target=serve)
            thread.start()
        headers = {"Content-Type": "application/json"}
        if path == "/mcp":
            headers.update({"Accept":"application/json, text/event-stream","MCP-Protocol-Version":"2025-06-18"})
        if bearer is not None:
            headers["Authorization"] = "Bearer " + bearer
        elif self.cookie:
            headers["Cookie"] = self.cookie
            if use_csrf:
                headers["X-CSRF-Token"] = self.csrf
        start = time.monotonic()
        try:
            client.request(method, path, json.dumps(payload).encode() if payload is not None else None, headers)
            reply = client.getresponse()
            raw_reply = reply.read()
            result = json.loads(raw_reply) if raw_reply else None
            if reply.getheader("Set-Cookie"):
                self.cookie = reply.getheader("Set-Cookie").split(";",1)[0]
            if isinstance(result,dict) and result.get("csrf"):
                self.csrf = result["csrf"]
            request_data = ({"username":payload.get("username","demo"), "password":"[redacted]"} if path=="/api/login" else {k:("[redacted]" if k in ("password","secret","config","messages","api_key","receipt","match_code","confirmation") else v) for k,v in payload.items()} if isinstance(payload,dict) else payload)
            entry = {"method":method,"path":path,"request_json":request_data,"expected_status":expected,
                     "actual_status":reply.status,"elapsed_ms":round(1000*(time.monotonic()-start),1)}
            if isinstance(result,dict) and "error" in result:
                entry["response_error"] = result["error"]
            self.log.append(entry)
            if reply.status != expected:
                raise ValueError(f"HTTP {reply.status} {result.get('error','')} (expected {expected})")
            return result
        finally:
            client.close()
            if self.transport == "pair":
                thread.join(timeout=10)

def run_cases(http, password, token, day, mcp_token):
    checks = []
    context = {}
    def case(code,title,expected,run,source=None):
        first=len(http.log)
        try:
            actual=run()
            state="PASS" if actual==expected else "FAIL"
        except Exception as e:
            actual={"error":str(e)}
            state="ERROR"
        checks.append(dict(id=code,title=title,source=source or "本项目接口契约",status=state,
                           expected=expected,actual=actual,requests=http.log[first:]))
    get=http.call
    def login():
        data=get("/api/login",dict(username="acceptance",password=password))
        return [data["authenticated"],bool(http.cookie),bool(data["csrf"])]
    def stock():
        row=next(r for r in get("/api/trade/stock")["rows"] if r["sku"]=="ACCEPT-T")
        return [row[k] for k in ("on_hand","reserved","available")]
    def balance(side):
        party="验收客户" if side=="ar" else "验收品牌"
        r=next(r for r in get("/api/trade/settlements?side="+side)["rows"] if r["party"]==party)
        return [r[k] for k in ("total","paid","balance")]
    def group():
        body=dict(code="ACCEPT",name="验收团",brand="验收品牌",client="验收客户",starts_on=day,ends_on=day,
                  items=[dict(sku="ACCEPT-T",name="测试商品",warehouse="测试仓",kind="自有",cost_cents=100,supply_cents=200,retail_cents=300)])
        return get("/api/trade/groups",body)["code"]
    case("H01","健康检查","ok",lambda:get("/healthz")["status"])
    case("H02","匿名访问内部仪表盘应被拒绝",401,lambda:(get("/api/dashboard",expected=401),http.log[-1]["actual_status"])[1])
    case("H03","登录并获取会话及写入校验字段",[True,True,True],login)
    case("H04","建立独立验收团","ACCEPT",group)
    def receive():
        get("/api/trade/stock",dict(ref="COUNT-A",sku="ACCEPT-T",warehouse="测试仓",owner="本公司",occurred_on=day,quantity=100))
        return stock()
    case("O01","登记仓库实存 100 件，核对实存、占用、可用",[100,0,100],receive,"O1")
    def read_cards():
        choices=get("/api/assistant")
        body=dict(agent="distribution",query=dict(tool="get_stock",args=dict(sku="ACCEPT-T")))
        data=get("/api/assistant",body)
        card=data["detail"]["card"]
        return [choices["card_version"],"get_stock" in choices["queries"]["distribution"],
                data["model"],card["rows"][0]["available"],stock()]
    case("QC01","无模型库存查询与原台账一致且不影响占用",[1,True,"builtin",100,[100,0,100]],read_cards)
    def reserve():
        rec=get("/api/trade/orders",dict(source_id="SO-A",order_no="SO-A",line_no="1",group_code="ACCEPT",sku="ACCEPT-T",qty=100,ordered_on=day,status="待发货"))
        context["oid"]=rec["id"]
        return stock()
    case("O02","待发订单预留全部 100 件",[100,100,0],reserve,"O2")
    def ship():
        get("/api/trade/status",dict(order_id=context["oid"],status="已发货",occurred_on=day))
        return stock()
    case("O03","发货后实存、占用和可用均为零",[0,0,0],ship,"O2")
    def pay(side,amount):
        get("/api/trade/payments",dict(order_id=context["oid"],side=side,ref="BANK-"+side,amount=amount,paid_on=day))
        return balance(side)
    case("E01","客户收款核销（分）",[20000,20000,0],lambda:pay("ar",20000),"E1")
    case("E02","品牌付款核销（分）",[10000,10000,0],lambda:pay("ap",10000),"E2")
    def no_csrf():
        get("/api/trade/stock",{},use_csrf=False,expected=403)
        return stock()
    case("H05","缺少写入校验字段，库存仍为零",[0,0,0],no_csrf)
    def report():
        job=get("/api/jobs/generate",dict(kind="orders",group_code="ACCEPT",start=day,end=day,request_id="http-acceptance-001"))
        item=get("/api/jobs/reports/%d/download"%job["id"])
        import xml.etree.ElementTree as ET
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(item["content"]))) as f:
            cells=[x.text for x in ET.fromstring(f.read("xl/worksheets/sheet1.xml")).iter() if x.tag.endswith("}t")]
            return [job["state"],f.testzip() is None, "SO-A" in cells]
    case("H06","按团导出并下载 Excel，核实单号",["完成",True,True],report)
    def docs():
        active=get("/api/openapi.json")
        packaged=json.loads((ROOT/"openapi.json").read_text())
        return [active==packaged,len(active["paths"]),sum(len(ops) for ops in active["paths"].values())]
    case("H07","运行时接口契约与发行包一致",[True,96,121],docs)
    sku="ACCEPT-T"
    get("/api/trade/groups",dict(code="M-G",name="导入验收",client="机器客户",brand="机器品牌",starts_on=day,ends_on=day,
        items=[dict(sku=sku,name="测试品",warehouse="代发仓",kind="代发",cost_cents=1500,supply_cents=2500)]))
    rows={
        "accounts":dict(account_id="AD-A",client="机器客户",wallet_id="W-A",start_date=day),
        "spend":dict(account_id="AD-A",date=day,spend=12000,eligible=9000),
        "wallets":dict(wallet_id="W-A",date=day,balance=50000,observed_at=day+"T00:00:00+08:00"),
        "stock":dict(ref="WH-A",sku=sku,owner="机器品牌",warehouse="代发仓",quantity=50,observed_at=day+"T00:00:00+08:00"),
        "orders":dict(source_id="M-SO",order_no="M-SO",line_no="1",group_code="M-G",sku=sku,ordered_on=day,qty=2,status="已发货"),
        "retail":dict(order_source_id="M-SO",retail_total_cents=7900),
        "refunds":dict(source_id="M-R",order_source_id="M-SO",occurred_on=day,qty=1),
        "payments":dict(ref="M-P",side="ar",party="机器客户",paid_on=day,order_source_id="M-SO",amount=1000)}
    for i,(kind,row) in enumerate(rows.items(),1):
        def ingest(kind=kind,row=row):
            data=dict(kind=kind,rows=[row])
            one=get("/api/v1/import",data,bearer=token)
            context[kind]=one["id"]
            two=get("/api/v1/import",data,bearer=token)
            return [one["count"],one["duplicate"],two["duplicate"],one["id"]==two["id"]]
        case("M%02d"%i,kind+" 首次导入及重投去重",[1,False,True,True],ingest)
    def reconcile():
        r=get("/api/trade/orders?order_no=M-SO")["rows"][0]
        return [r[k] for k in ("net_sales_cents","ar_cents","received_cents","ap_cents","refunded_qty")]
    case("H08","导入两件、退一件并收款后回读订单",[3950,2500,1000,1500,1],reconcile)
    def rollback():
        first=dict(rows["orders"],source_id="BAD-BATCH",order_no="BAD-BATCH")
        get("/api/v1/import",dict(kind="orders",rows=[first,dict(first,source_id="BAD2",order_no="BAD2",group_code="unknown")]),bearer=token,expected=400)
        return len(get("/api/trade/orders?order_no=BAD-BATCH")["rows"])
    case("H09","批内第二条无效，第一条也不入账",0,rollback)
    def advertising():
        row=next(c for c in get("/api/ads/report?date="+day+"&balance_date="+day)["clients"] if c["client"]=="机器客户")
        return [row["spend"],row["month_spend"],row["balance"],row["status"]]
    case("A01","广告账户日消耗、月累计、钱包与预警",[12000,12000,50000,"余额预警"],advertising)
    def deposits():
        get("/api/ads/advances",dict(ref="CA-ADV",client="机器客户",date=day,due=day,amount=4000,account_id="AD-A"))
        get("/api/ads/deposits",dict(ref="CA-DEP",client="机器客户",received_on=day,amount=7000,account_id="AD-A"))
        get("/api/ads/deposit-applications",dict(ref="CA-USE",deposit_ref="CA-DEP",applied_on=day,target_type="advance",target="CA-ADV",amount=4000))
        return [get("/api/ads/deposits")["rows"][0]["remaining"],get("/api/ads/advances?date="+day)["rows"][0]["remaining"]]
    case("A02","70 元预存核销 40 元广告垫款，回读两本账（分）",[3000,0],deposits)
    def product():
        get("/api/products/list",dict(sku="ACCEPT-T",name="验收商品",brand="测试品牌"))
        get("/api/products/notes",dict(sku="ACCEPT-T",title="包装要求",content="packing-note-29"))
        detail=get("/api/products/detail?sku=ACCEPT-T")
        return [detail["sources"][0]["content"],get("/api/products/list?q=packing-note-29")["rows"][0]["sku"]]
    case("P01","保存 SKU 笔记后回读，并按笔记内容检索",["packing-note-29","ACCEPT-T"],product)
    def edit_product():
        path = "/api/products/detail?sku=ACCEPT-T"
        revision = get(path)["product"]["revision"]
        change = dict(sku="ACCEPT-T", name="改名验收商品", brand="更新品牌", expected_revision=revision)
        get("/api/products/edit", change)
        get("/api/products/edit", dict(change, name="过期修改"), expected=409)
        detail = get(path)
        return [detail["product"]["name"], detail["product"]["revision"]-revision, len(detail["changes"])]
    case("P02","商品改名后拒绝覆盖旧版本，保留一次修订",["改名验收商品",1,1],edit_product)
    def quotas():
        get("/api/trade/quotas",dict(group_code="M-G",sku=sku,capacity=5))
        q=get("/api/trade/quotas")["rows"][0]
        return [q["capacity"],q["remaining"]]
    case("T01","代发团配额扣除已接件数，退货未实际补库存",[5,3],quotas)
    def schedule():
        setup=dict(group_code="M-G",first_day=day,period_days=7,at_time="09:15",cadence="days",enabled=True)
        get("/api/jobs/group-schedules",setup)
        get("/api/jobs/group-schedules",setup)
        tasks=get("/api/jobs/group-schedules")["rows"]
        return [len(tasks),tasks[0]["period_days"],tasks[0]["at_time"]]
    case("J01","重复保存同一分团账期任务只产生一个计划",[1,7,"09:15"],schedule)
    def sources():
        info=get("/api/integrations")
        return [info["machine_import"],sorted(info["kinds"]),all(r["state"]=="无运行记录" for r in info["sources"])]
    case("I01","机器接口配置可见，未联调的平台显示无运行记录",[True,sorted(KINDS.split(",")),True],sources)
    def invalid_key():
        get("/api/v1/import",dict(kind="accounts",rows=[rows["accounts"]]),bearer="invalid-test-key",expected=401)
        return len(get("/api/ads/accounts"))
    case("I02","无效机器凭证被拒，原账户数不变",1,invalid_key)
    def rpc(method, params=None, expected=200, notify=False, credential=None):
        packet = {"jsonrpc":"2.0","method":method,"params":params or {}}
        if not notify:
            packet["id"] = 1
        return get("/mcp",packet,bearer=mcp_token if credential is None else credential,expected=expected)
    def tools():
        return [t["name"] for t in rpc("tools/list")["result"]["tools"]]
    def tool(name, args):
        return rpc("tools/call", {"name":name,"arguments":args})["result"]
    def handshake():
        r = rpc("initialize",{"protocolVersion":"2025-06-18","capabilities":{},
            "clientInfo":{"name":"acceptance","version":"1"}})["result"]
        rpc("notifications/initialized", notify=True, expected=202)
        return [r["serverInfo"]["name"],r["protocolVersion"]]
    case("W01","MCP 握手和初始化通知",["hexu-erp","2025-06-18"],handshake)
    case("W02","运营账号可发现四个只读与两个管理工具",6,lambda:len(tools()))
    case("W03","通过 MCP 查询已核销订单的收款金额（分）",20000,
         lambda:tool("find_order",{"order_no":"SO-A"})["structuredContent"]["rows"][0]["received_cents"])
    def update_quota():
        value=tool("set_group_quota",{"group_code":"M-G","sku":sku,"capacity":6})
        assert not value.get("isError"),value
        return get("/api/trade/quotas")["rows"][0]["capacity"]
    case("W04","通过 MCP 更改团配额，并从原 ERP 接口核实",6,update_quota)
    def readonly():
        with patch.dict(os.environ,{"ERP_MCP_USER":"wb-viewer"}):
            denied=tool("set_group_quota",{"group_code":"M-G","sku":sku,"capacity":8})
            return [len(tools()),denied["isError"],get("/api/trade/quotas")["rows"][0]["capacity"]]
    case("W05","只读岗位看不到写工具，直接调用也不能改变业务数据",[4,True,6],readonly)
    def disabled_writes():
        with patch.dict(os.environ,{"ERP_MCP_WRITES":"0"}):
            return [len(tools()),tool("set_group_quota",{"group_code":"M-G","sku":sku,"capacity":8})["isError"]]
    case("W06","关闭写入后运营岗位仅有读权限",[4,True],disabled_writes)
    case("W07","机器导入凭证不能用于 MCP",401,
         lambda:(rpc("tools/list",credential=token,expected=401),http.log[-1]["actual_status"])[1])
    def inspect_ledger():
        return tool("get_settlement",{"party":"验收客户","side":"ar"})["structuredContent"]["rows"][0]["balance"]
    case("W08","通过 MCP 回读往来余额（分）",0,inspect_ledger)
    def stock_lookup():
        rows=tool("get_stock",{"sku":sku})["structuredContent"]["rows"]
        return sorted([r["warehouse"],r["on_hand"]] for r in rows)
    case("W09","按 SKU 分别核对自仓和代发仓库存",[["代发仓",50],["测试仓",0]],stock_lookup)
    def claim():
        import fulfillment
        with contextlib.closing(server.connect()) as db, db:
            fulfillment.stage_line(db,dict(source_id="WB-P",order_no="WB-P",line_no="1",sku=sku,
                warehouse="代发仓",ordered_on=day,group_code="",qty=1,status="已发货",_tenant="sandbox",
                _shop="SHOP",_source_order="WB-P",_modified=day,_groups=["M-G"]))
        pending=tool("list_pending_claims",{})["structuredContent"]["rows"]
        args={"source_id":pending[0]["source_id"],"group_code":"M-G"}
        first=tool("claim_order",args)["structuredContent"]
        replay=tool("claim_order",args)["structuredContent"]
        history=get("/api/trade/claims?history=1")["rows"]
        return [pending[0]["candidates"],first["duplicate"],replay["duplicate"],history[0]["actor"]]
    case("W10","待认领样本归团，重复提交后核对经办人",[["M-G"],False,True,"wb-ops"],claim)
    def logoff():
        get("/api/logout",{})
        return get("/api/session")["authenticated"]
    case("H10","退出后会话失效",False,logoff)
    from qa.pilot_http import exercise
    exercise(http,case,password,day,mcp_token)
    def controls():
        login()
        org=get("/api/parties?kind=customer")["rows"]
        cid=next(r["id"] for r in org if r["name"]=="机器客户")
        changes=get("/api/jobs/import-changes?id="+str(context["spend"]))["rows"]
        csv=get("/api/trade/orders?snapshot=csv&order_no=M-SO")
        user={"username":"qa-external","password":secrets.token_urlsafe(24)}
        get("/api/staff/credentials",dict(user,operation="create",kind="customer",client=cid))
        get("/api/login",user)
        mine=get("/api/portal?start="+day+"&end="+day)
        get("/api/dashboard",expected=403)
        get("/api/portal?client=other",expected=400)
        login()
        return [mine["client"],mine["client_id"]==cid,csv["count"],len(changes)]
    case("C01","客户本人门户、隔离与快照",["机器客户",True,1,1],controls)
    def closing():
        login()
        through="2000-01-31"
        get("/api/finance-control",dict(action="close",reason="独立测试库月结",through=through))
        return get("/api/finance-control")["closed_through"]
    case("C02","隔离测试库关账与回读","2000-01-31",closing)
    def audit_export():
        login()
        exported=get("/api/trace?export=csv&q=finance-control")
        logs=get("/api/trace?q=trace")
        return [exported["count"]>0, "finance-control" in exported["csv"], any(r["action"]=="/api/trace" for r in logs["rows"])]
    case("C03","管理员导出日志并追溯导出行为",[True,True,True],audit_export)
    return checks

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transport",choices=["tcp","pair"],default="tcp")
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=True)
    unit=subprocess.run([sys.executable,"-m","unittest","discover","-v"],cwd=ROOT,capture_output=True,text=True)
    log=unit.stdout+unit.stderr
    (args.out/"regression.log").write_text(log)
    import re
    count=re.search(r"Ran (\d+) tests?", log)
    regression={"run":int(count.group(1)) if count else None,"status":"PASS" if unit.returncode==0 else "FAIL","exit_code":unit.returncode}
    regression["cases"]=[{"name":m.group(1),"result":m.group(2)}
        for m in re.finditer(r"^(.+? \(.+?\)) \.\.\. (?:(?:DEBUG|INFO|WARNING|ERROR|CRITICAL):[^\n]*\n)*(ok|FAIL|ERROR|skipped.*)$",log,re.M)]
    if (not regression["run"] or regression["run"] < 127 or len(regression["cases"]) != regression["run"]
            or any(c["result"] != "ok" for c in regression["cases"])):
        regression["status"]="FAIL"
    password=secrets.token_urlsafe(26)
    token=secrets.token_urlsafe(38)
    mcp_token=secrets.token_urlsafe(38)
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
        "ERP_DEMO":"0","ERP_DB":str(Path(tmp)/"acceptance.db"),"ERP_ADMIN_USER":"acceptance",
        "ERP_ADMIN_PASSWORD":password,"ERP_IMPORT_TOKEN":token,"ERP_IMPORT_KINDS":KINDS,"ERP_SECURE_COOKIE":"0","ERP_MCP_TOKEN":mcp_token,"ERP_MCP_USER":"wb-ops","ERP_MCP_WRITES":"1"}):
        server.initialize()
        with contextlib.closing(server.connect()) as db, db:
            for name,role in (("wb-ops","editor"),("wb-viewer","viewer")):
                db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES(?,?,?)",(name,"disabled",role))
            db.execute("INSERT INTO erp_job_roles SELECT id,'operations' FROM erp_users WHERE name='wb-ops'")
        http=HTTP(args.transport)
        try:
            day=dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat()
            suite=run_cases(http,password,token,day,mcp_token)
        finally:
            http.close()
    paths=set()
    for req in http.log:
        name=re.sub(r"/reports/\d+/", "/reports/{id}/",req["path"].split("?")[0])
        paths.add((req["method"],name))
    declared=json.loads((ROOT/"openapi.json").read_text())["paths"]
    coverage=sorted(f"{method} {name}" for method,name in paths if method.lower() in declared.get(name,{}))
    result={"executed_at":dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(timespec="seconds"),
        "app_release":"2026-12-15 业务助手结构化只读查询","os":platform.platform(),"python":platform.python_version(),
        "sqlite":sqlite3.sqlite_version,"cloud_status":"NOT_RUN" if args.transport=="pair" else "VERIFY_HOST_SEPARATELY","transport":args.transport,"server":"wsgiref","database":"独立空库，正式模式",
        "regression":regression,"http_summary":{"cases":len(suite),"passed":sum(c["status"]=="PASS" for c in suite),
        "requests":len(http.log),"documented_operations_exercised":len(coverage),"documented_total":sum(len(x) for x in declared.values())},
        "target_cloud":{"status":"NOT_RUN" if args.transport=="pair" else "VERIFY_HOST_SEPARATELY",
        "transport_detail":"本机 Unix socketpair，真实 HTTP 报文经标准 WSGI 服务处理，无 TCP 监听" if args.transport=="pair" else "IPv4 环回 TCP 监听，不代表公网入口"},
        "upstream_scope":{"O1":"比较 100 件入库后的仓内可用量。禾序通过实盘登记实现。","O2":"比较全量预留后的可用量和发货后的实存。",
                          "E1":"只比较单币种收款核销后余额为零。未覆盖上游外币和作废分支。","E2":"只比较付款核销应付。未覆盖上游总账分录与汇兑。"},
        "operations_exercised":coverage,"operations_not_exercised":sorted({f"{m.upper()} {p}" for p, methods in declared.items() for m in methods} - set(coverage)),"sources":SOURCES,"cases":suite,
        "all_requests":http.log,"not_tested":["Docker/Gunicorn/Caddy/HTTPS","吉客云、巨量、千川真实租户和飞书送达","并发负载和主机故障恢复"]}
    (args.out/"acceptance.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    with (args.out/"cases.csv").open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f);w.writerow(["编号","用例","来源","结果","预期","实际","HTTP请求数"])
        for c in suite:
            w.writerow([c["id"],c["title"],SOURCES.get(c["source"],c["source"]),c["status"],
                        json.dumps(c["expected"],ensure_ascii=False),json.dumps(c["actual"],ensure_ascii=False),len(c["requests"])])
    print(json.dumps([regression["status"],result["http_summary"],[(c["id"],c["actual"]) for c in suite if c["status"]!="PASS"]],ensure_ascii=False))
    return int(regression["status"]!="PASS" or any(c["status"]!="PASS" for c in suite))

if __name__=="__main__":
    raise SystemExit(main())
