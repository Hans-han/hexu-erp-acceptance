"""Additional business journeys for the isolated TCP acceptance suite."""
import base64
import contextlib
import secrets
from datetime import timedelta
from urllib.parse import urlencode
from unittest.mock import patch

import fulfillment
import notifications
import server
from test_products import PNG
from test_supplier import bill, csvfile


def exercise(http, case, password, day, mcp_token):
    def read(path, **params):
        return http.call("/api/"+path+("?"+urlencode(params) if params else ""))

    def post(path, **data):
        return http.call("/api/"+path,data)

    def admin():
        post("login",username="acceptance",password=password)

    admin()
    assert {"ads","trade"} <= read("dashboard").keys()
    client="机器客户"
    oid=read("trade/orders",order_no="M-SO")["rows"][0]["id"]

    def cash():
        post("ads/deposits",ref="D1",client=client,amount=1200,received_on=day)
        post("ads/advances",ref="ADV-R",client=client,amount=600,date=day,due=day)
        original=read("trade/orders",order_no="M-SO")["rows"][0]["received_cents"]
        def balance():
            return next(r["remaining"] for r in read("ads/deposits")["rows"] if r["ref"]=="D1")
        for kind,target in [("order",str(oid)),("advance","ADV-R"),("ad_funding","AD-A")]:
            post("ads/deposit-applications",ref=kind,deposit_ref="D1",applied_on=day,
                 target_type=kind,target=target,amount=300)
            assert balance()==900
            if kind=="order":
                assert read("trade/orders",order_no="M-SO")["rows"][0]["received_cents"]==original+300
            if kind=="advance":
                assert next(r for r in read("ads/advances")["rows"] if r["ref"]=="ADV-R")["remaining"]==300
            body=dict(ref="REV-"+kind,kind="reverse",use_ref=kind,deposit_ref="D1",reason="验收撤销",day=day)
            assert not post("ads/deposit-adjustments",**body)["duplicate"]
            assert post("ads/deposit-adjustments",**body)["duplicate"]
            http.call("/api/ads/deposit-adjustments",dict(body,ref="SECOND"),expected=400)
            assert balance()==1200
        post("ads/repayments",ref="BANK-R",advance_ref="ADV-R",date=day,amount=600)
        refund=dict(ref="REFUND1",deposit_ref="D1",kind="refund",amount=1050,day=day,reason="已退银行")
        post("ads/deposit-adjustments",**refund)
        assert post("ads/deposit-adjustments",**refund)["duplicate"]
        http.call("/api/ads/deposit-adjustments",dict(refund,ref="TOO"),expected=400)
        return [balance(),read("trade/orders",order_no="M-SO")["rows"][0]["received_cents"]-original]
    case("P01","三种分配撤销、重复冲正、余额退款与超退回滚",[150,0],cash)

    def staff():
        secret=secrets.token_urlsafe(20)
        post("staff/credentials",operation="create",username="test-clerk",password=secret)
        post("staff",username="test-clerk",role="finance")
        post("login",username="test-clerk",password=secret)
        old=(http.cookie,http.csrf)
        http.call("/api/audit",expected=403)
        admin()
        post("staff/status",username="test-clerk",enabled=False)
        admin_session=(http.cookie,http.csrf)
        http.cookie,http.csrf=old
        assert not read("session")["authenticated"]
        http.call("/api/login",dict(username="test-clerk",password=secret),expected=401)
        http.cookie,http.csrf=admin_session
        post("staff/status",username="test-clerk",enabled=True)
        post("staff/credentials",operation="reset",username="test-clerk",password=secrets.token_urlsafe(20))
        http.call("/api/login",dict(username="test-clerk",password=secret),expected=401)
        post("staff/status",username="wb-ops",enabled=False)
        http.call("/mcp",{"jsonrpc":"2.0","id":71,"method":"tools/list"},bearer=mcp_token,expected=403)
        post("staff/status",username="wb-ops",enabled=True)
        assert any(r["enabled"] for r in read("staff")["rows"] if r["name"]=="test-clerk")
        audit=read("audit",user="acceptance")["rows"]
        return any(r["action"]=="停用 test-clerk" for r in audit)
    case("P02","离职停用、旧会话与 MCP、改密及按人查审计",True,staff)

    def reports():
        post("jobs/schedule",kind="ads",at_time="08:40",enabled=True)
        template=read("jobs/template",kind="accounts")
        assert post("jobs/import",kind="accounts",text=template["text"])["count"]==1
        rid=post("jobs/generate",kind="ads",end=day,start=day,request_id="report-pilot-001")["id"]
        assert read(f"jobs/reports/{rid}/history")["versions"]
        assert post(f"jobs/reports/{rid}/retry")["state"]=="完成"
        # Simulate the worker's ambiguous delivery. No production webhook is contacted.
        with contextlib.closing(server.connect()) as db,db:
            db.execute("UPDATE job_reports SET key=?,issue_day=? WHERE id=?",("ads:"+day,day,rid))
            db.execute("INSERT OR REPLACE INTO notify_control VALUES(1,'已启用',0)")
            stamp=(notifications.now()-timedelta(minutes=4)).isoformat()
            db.execute("INSERT INTO notify_delivery VALUES(?,?,'待确认',1,?,?)",(rid,day,stamp,"mock-batch"))
        assert post("notifications/resolve",report_id=rid,received=False)["status"]=="待重试"
        http.call("/api/notifications/resolve",dict(report_id=rid,received=False),expected=400)
        with contextlib.closing(server.connect()) as db, patch.object(notifications,"config",return_value=("已启用","/fixture","fixture")), patch.object(notifications,"send",return_value="已送达") as send:
            notifications.dispatch(db)
            notifications.dispatch(db)
            assert send.call_count==1
        return read("integrations")["notifications"]["recent"][0]["status"]
    case("P03","报表导入、生成、历史版本、下载任务重试及人工核对后 worker 只补发一次","已送达",reports)

    def ads():
        post("ads/accounts",account_id="QA-B",wallet_id="W-A",client="第二客户",start_date=day)
        post("ads/spend",account_id="QA-B",date=day,spend=200,eligible=100)
        post("ads/wallets",wallet_id="W-A",expected_version=1,date=day,balance=60000,observed_at=day+"T23:59:59+08:00")
        post("ads/limits",client=client,low_balance=100,low_days=2)
        post("ads/allocations",wallet_id="W-A",effective_on=day,reference="确认单",
             shares={client:4000,"第二客户":6000})
        post("ads/policies",policy_id="QA-FY",client=client,name="实测政策",product="千川",start_date=day,
             end_date=day,mode="flat",tiers=[{"min":0,"bps":100}])
        post("ads/confirmations",policy_id="QA-FY",date=day,amount=90)
        assert read("ads/rebates",date=day) and read("ads/policy-list") and read("ads/overview")
        return read("ads/allocation-history",wallet_id="W-A")["rows"][0]["shares"][client]
    case("P04","广告账户、钱包分配比例、政策、实结与预警",4000,ads)

    def products():
        sku="QA-PIC"
        post("products/list",sku=sku,name="模拟商品")
        img=post("products/assets",sku=sku,filename="fixture.png",base64=base64.b64encode(PNG).decode())
        assert base64.b64decode(read("products/asset",id=img["id"])["base64"])==PNG
        post("products/links",sku=sku,title="来源",url="https://example.org/qa")
        with patch("product_web.fetch_one",return_value=(200,{"content-type":"text/html"},b"<title>Test</title><main>Product description</main>")):
            preview=post("products/web-preview",sku=sku,url="https://example.org/qa",include_images=False)
        saved=post("products/web-save",sku=sku,**preview)
        draft=post("products/drafts",sku=sku,title="验收海报",image_id=img["id"],source_id=saved["id"])
        post("products/approve",sku=sku,draft_id=draft["id"])
        return bool(read("products/detail",sku=sku)["drafts"][0]["approved_at"])
    case("P05","素材上传下载、网页预览和保存、海报审核",True,products)

    def suppliers():
        sample=bill(brand="机器品牌",bill_on=day,effective_on=day,lines=[dict(line_id="L1",sku="ACCEPT-T",line_amount="100")])
        assert read("supplier/template")["csv"]
        post("supplier/import",mode="documents",csv=csvfile(sample))
        with contextlib.closing(server.connect()) as db:
            doc_id=db.execute("SELECT id FROM sp_docs WHERE bill='AP01'").fetchone()[0]
        assert read("supplier/candidates",brand="机器品牌")["rows"]
        post("supplier/link",doc_id=doc_id,line_id="L1",order_id=oid,note="原单核对")
        assert read("supplier/bill",id=doc_id) and read("supplier/export") and read("supplier/overview")
        return read("supplier/order",id=oid)["sources"][0]["bill"]
    case("P06","品牌原单导入、候选单、关联、来源与导出","AP01",suppliers)

    def trade_flow():
        item=dict(sku="TEA",name="样品",warehouse="代发仓",kind="代发",cost_cents=50,supply_cents=60)
        post("trade/groups",code="QA-G",name="机制团",client=client,brand="机器品牌",starts_on=day,ends_on=day,items=[item])
        post("trade/items",group_code="QA-G",**dict(item,sku="CUP"))
        post("trade/window",group_code="QA-G",starts_at=day+"T00:00",ends_at=day+"T23:59")
        post("trade/rules",group_code="QA-G",sku="TEA",effective_at=day+"T00:00",
             rules=dict(buy_qty=2,gift_qty=1,gift_sku="CUP",gift_payer="品牌"))
        def order(source):
            return post("trade/orders",source_id=source,order_no=source,line_no="1",group_code="QA-G",
                        sku="TEA",ordered_on=day,qty=2,status="已发货")["id"]
        tea=order("QA-TEA")
        post("trade/order-time",order_id=tea,ordered_at=day+"T10:00")
        post("trade/retail-price",order_id=tea,retail_total_cents=180)
        assert read("trade/order-mechanisms",order_id=tea)["gift_expected"]==1
        post("trade/gifts",order_id=tea,mode="issue",gift_source_id="QA-GIFT",line_no="gift",qty=1,
             ordered_on=day,supply_total_cents=0,cost_total_cents=0)
        post("trade/refunds",order_id=tea,source_id="QA-RET",occurred_on=day,qty=1)
        wrong=order("QA-WRONG")
        post("trade/dispatch-reversals",order_id=wrong,ref="UNDO-QA",occurred_on=day,reason="误标",confirmed_unshipped=True)
        with contextlib.closing(server.connect()) as db,db:
            fulfillment.stage_line(db,dict(source_id="QA-CLAIM",order_no="QA-CLAIM",line_no="1",sku="TEA",warehouse="代发仓",
                ordered_on=day,group_code="",qty=1,status="已发货",_tenant="test",_shop="店",_source_order="QA",_modified=day,_groups=["QA-G"]))
        post("trade/claims",source_id="QA-CLAIM",group_code="QA-G")
        assert read("trade/claims",offset=0,history=1)["rows"]
        for path in ["groups","moves","payments","refunds","dispatch-reversals","client-performance"]:
            assert read("trade/"+path)["rows"],path
        assert read("trade/overview") and read("jobs/state")
        return len(read("trade/rules",group_code="QA-G",sku="TEA")["rows"])
    case("P07","团期、买赠、实付、退货、撤销误发、归团和各账簿",1,trade_flow)
