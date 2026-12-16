"""Versioned machine import contract and inspectable connection status."""
import csv
import hmac
import hashlib
import json
import os

import jobs
import notifications

SOURCES = {
    "jackyun":"吉客云销售订单","supplier":"吉客云应付原单及余额","stock":"吉客云代发库存",
    "spend":"巨量方舟竞价消耗","qianchuan_spend":"千川账户日消耗",
    "wallet":"巨量共享钱包","account_balance":"广告主或千川账户余额",
}


def authorize_feed(environ):
    from server import ResponseError
    secret=os.getenv("ERP_IMPORT_TOKEN","")
    if len(secret)<32:
        raise ResponseError(503,"机器接入尚未配置")
    supplied=environ.get("HTTP_AUTHORIZATION","")
    if not hmac.compare_digest(supplied.encode(),("Bearer "+secret).encode()):
        raise ResponseError(401,"机器凭证无效")


def prepare(data):
    from server import ResponseError
    kind=data.get("kind")
    jobs.check_kind(kind)
    if kind not in os.getenv("ERP_IMPORT_KINDS","").split(","):
        raise ResponseError(403,"该接入未获此数据类型授权")
    rows=data.get("rows")
    if not isinstance(rows,list) or not 1<=len(rows)<=jobs.ROW_LIMIT:
        raise ValueError("rows 须含 1 至 10000 条记录")
    # Retain deployed API/CSV retry fingerprints without materializing or parsing a CSV.
    class Fingerprint:
        size = 0
        def write(self, text):
            self.size += len(text.encode())
            if self.size > jobs.LIMIT:
                raise ValueError("文件过大或格式错误")
            digest.update(text.replace("\r\n","\n").encode())
    digest=hashlib.sha256()
    output=Fingerprint()
    normalized=[]
    writer=csv.DictWriter(output,fieldnames=jobs.FIELDS[kind])
    writer.writeheader()
    required=set(jobs.FIELDS[kind])-jobs.OPTIONAL[kind]
    for line,row in enumerate(rows,2):
        if not isinstance(row,dict) or required-set(row) or set(row)-set(jobs.FIELDS[kind]):
            raise ValueError("字段与该类型接口契约不一致")
        values={}
        for field,value in row.items():
            if field=="refund_amounts" and isinstance(value,dict):
                values[field]=json.dumps(value,sort_keys=True)
            elif field in jobs.INTEGER and value is not None and type(value)!=int:
                raise ValueError("金额和数量字段须为整数")
            elif field not in jobs.INTEGER and value is not None and not isinstance(value,str):
                raise ValueError("字段类型无效")
            else:
                values[field]=value
        writer.writerow(values)
        cleaned={k:str(v).strip() if v is not None else "" for k,v in values.items()}
        normalized.append((line,jobs.normalize_row(kind,cleaned,line)))
    return kind,normalized,digest.hexdigest()


def ingest(db,data,prepared=None):
    kind,normalized,digest=prepared or prepare(data)
    return jobs.import_batch(db,kind,normalized,digest,"机器 API / v1",actor="机器 API / v1",
                             guard=prepared is not None,preview=data.get("preview") is True,
                             preview_token=data.get("preview_token"),
                             revision_id=data.get("revision_id"),revision_reason=data.get("revision_reason"))


def assign_role(db,data,admin_id):
    target=db.execute("SELECT id,role FROM erp_users WHERE name=?",(data.get("username"),)).fetchone()
    if not target or target["role"]=="admin" or target["id"]==admin_id:
        raise ValueError("请选择已有的非管理员账号")
    has_role="role" in data and data.get("role") is not None
    has_name="display_name" in data
    if not has_role and not has_name:
        raise ValueError("请指定要修改的岗位或显示名")
    if has_role:
        if db.execute("SELECT 1 FROM portal_users WHERE user_id=?",(target["id"],)).fetchone():
            raise ValueError("外部客户账号不可授予内部岗位")
        role=data.get("role")
        if role not in ("viewer","editor","finance","operations"):
            raise ValueError("岗位无效")
        db.execute("DELETE FROM erp_job_roles WHERE user_id=?",(target["id"],))
        db.execute("UPDATE erp_users SET role=? WHERE id=?",("viewer" if role=="viewer" else "editor",target["id"]))
        if role in ("finance","operations"):
            db.execute("INSERT INTO erp_job_roles VALUES(?,?)",(target["id"],role))
        db.execute("DELETE FROM erp_sessions WHERE user_id=?",(target["id"],))
        db.execute("INSERT INTO erp_audit(user_id,action,created_at) VALUES(?,?,CURRENT_TIMESTAMP)",
                   (admin_id,"岗位 "+data["username"]+" "+role))
    if has_name:
        from server import check_display_name
        display_name=check_display_name(data.get("display_name"))
        db.execute("""INSERT INTO erp_user_profiles(user_id,display_name) VALUES(?,?)
            ON CONFLICT(user_id) DO UPDATE SET display_name=excluded.display_name""",(target["id"],display_name))
        db.execute("INSERT INTO erp_audit(user_id,action,created_at) VALUES(?,?,CURRENT_TIMESTAMP)",
                   (admin_id,"显示名 "+data["username"]+" "+(display_name or "清空")))


def status(db):
    exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='native_sync_state'").fetchone()
    observed={r["provider"]:dict(r) for r in db.execute("SELECT provider,state,watermark,last_attempt,last_success FROM native_sync_state")} if exists else {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='platform_runs'").fetchone():
        for key in SOURCES:
            run=db.execute("""SELECT state,created_at FROM platform_runs WHERE channel=?
                            AND action='sync' ORDER BY id DESC LIMIT 1""",(key,)).fetchone()
            if not run:
                continue
            previous=observed.setdefault(key,dict(watermark=None,last_success=None))
            if run['created_at'] >= (previous.get('last_attempt') or ''):
                previous.update(state=run['state'],last_attempt=run['created_at'])
            done=db.execute("""SELECT day,finished_at FROM platform_runs WHERE channel=? AND action='sync'
                                AND state='success' ORDER BY id DESC LIMIT 1""",(key,)).fetchone()
            if done and done['finished_at'] >= (previous['last_success'] or ''):
                previous.update(last_success=done['finished_at'],watermark='最近同步日 '+done['day'])
    return {"sources":[{"provider":k,"name":v,**observed.get(k,{"state":"无运行记录"})} for k,v in SOURCES.items()],
            "notifications":notifications.status(db),"machine_import":len(os.getenv("ERP_IMPORT_TOKEN",""))>=32,
            "kinds":sorted(set(os.getenv("ERP_IMPORT_KINDS","").split(",")) & set(jobs.FIELDS))}


def spec():
    preview_fields={"preview":{"type":"boolean","description":"仅读取业务版本，返回 preview_token，不入账"},
        "preview_token":{"type":"string","description":"提交预览时的令牌；若版本不一致则整批返回 409，重新预览后人工确认"}}
    revision_fields={
        "revision_id":{"type":"string","pattern":"^[A-Za-z0-9_-]{8,100}$","description":"仅 spend 修订，与 revision_reason 成对填写。同编号同内容重试幂等。"},
        "revision_reason":{"type":"string","minLength":1,"maxLength":200,"description":"修订原因"}}
    variants=[]
    for kind,fields in jobs.FIELDS.items():
        props={f:{"type":"integer" if f in jobs.INTEGER else "string"} for f in fields}
        if "refund_amounts" in props:
            props["refund_amounts"]={"type":"object","additionalProperties":{"type":"integer"}}
        row={"type":"object","properties":props,"additionalProperties":False,
             "required":[f for f in fields if f not in jobs.OPTIONAL[kind]]}
        variants.append({"type":"object","required":["kind","rows"],"properties":{
            "kind":{"type":"string","enum":[kind]},"rows":{"type":"array","minItems":1,
            "maxItems":jobs.ROW_LIMIT,"items":row}}})
        variants[-1]["properties"].update(preview_fields)
        if kind=="spend":
            variants[-1]["properties"].update(revision_fields)
    def operation(title):
        return {"summary":title,"responses":{k:{"description":v} for k,v in
                (("200","成功"),("400","字段或业务规则不符"),("401","身份无效"),("403","权限不足"),("409","记录冲突"),("503","服务未就绪"))}}
    machine=operation("批量导入（金额为整数分，整批提交，同内容重试去重）")
    machine.update(security=[{"bearer":[]}],requestBody={"required":True,"content":{"application/json":{"schema":{"oneOf":variants}}}})
    paths={"/api/v1/import":{"post":machine}}
    for path,methods in {
        "staff/ad-scope":"get post","my-ads":"get","credit":"get post",
        "agency-statements":"get post","rebate-source":"get post","rebate-contracts":"get post",
        "agency-overview":"get","reconcile":"get post","reconcile/post-review":"post",
        "ad-check":"get post","ad-readiness":"get",
        "ads/profit-preview":"post","ads/profits":"get post",
        "trade/claims":"get post","trade/quotas":"get post","trade/dispatch-reversals":"get post",
        "jobs/group-schedules":"get post","jobs/generate":"post","ads/deposits":"get post",
        "finance-control":"get post","audit":"get","staff/status":"post","staff/credentials":"post","notifications/resolve":"post","ads/deposit-adjustments":"post","ads/deposit-applications":"post","ads/advances":"get post","staff":"get post","integrations":"get"
    }.items():
        paths["/api/"+path]={m:{**operation(path),"security":[{"session":[],"csrf":[]} if m=="post" else {"session":[]}]} for m in methods.split()}
    # The pilot routes are used by the same forms in the internal workbench.
    examples={
        "staff/ad-scope":{"username":"staff","expected_version":0,"restricted":True,"grants":[],"reason":"客户交接"},
        "credit":{"client":"样例客户","limit_cents":120000,"effective_on":"2026-12-01","expected_version":0,"reason":"额度审批"},
        "agency-statements":{"client":"样例客户","month":"2026-11","digest":"预览摘要","expected_revision":0},
        "rebate-source":{"client":"样例客户","task_id":"平台任务编号","reference":"正式返点明细依据","confirmed":True},
        "trade/claims":{"source_id":"JKY-…","group_code":"GR-001"},
        "trade/quotas":{"group_code":"GR-001","sku":"TEA-001","capacity":60},
        "trade/dispatch-reversals":{"order_id":1,"ref":"REV-001","occurred_on":"2026-12-11","reason":"复核确认未实际出库","confirmed_unshipped":True},
        "jobs/group-schedules":{"group_code":"GR-001","first_day":"2026-12-01","period_days":7,"cadence":"days","at_time":"09:00","enabled":True},
        "jobs/generate":{"kind":"orders","start":"2026-12-01","end":"2026-12-07","group_code":"GR-001","request_id":"report-test-001"},
        "ads/deposits":{"ref":"BANK-001","client":"客户甲","received_on":"2026-12-11","amount":30000,"account_id":"A001"},
        "ads/deposit-applications":{"ref":"ALLOC-001","deposit_ref":"BANK-001","applied_on":"2026-12-11","target_type":"advance","target":"ADV-001","amount":10000},
        "ads/advances":{"ref":"ADV-001","client":"客户甲","date":"2026-12-01","due":"2026-12-31","amount":10000,"owner":"张敏","account_id":"A001"},
        "ads/deposit-adjustments":{"ref":"REV-001","deposit_ref":"BANK-001","kind":"reverse","use_ref":"ALLOC-001","day":"2026-12-11","reason":"分配对象错误"},
        "finance-control":{"action":"approve","reason":"与银行流水核对一致","id":1},
        "staff/status":{"username":"","enabled":False},
        "staff/credentials":{"operation":"create","username":"","password":""},
        "notifications/resolve":{"report_id":1,"received":False},
        "staff":{"username":"","role":"finance"},
        "ad-check":{"client":"样例客户","start":"2026-12-01","end":"2026-12-01","csv":"日期,账户ID,消耗(元)\n2026-12-01,QC-001,100.00"}}
    optional={"finance-control":{"id"},"jobs/generate":{"start","group_code","request_id"},"ads/advances":{"owner","account_id"},
              "ads/deposits":{"account_id"},"jobs/group-schedules":{"enabled","cadence"}}
    for name,example in examples.items():
        properties={k:{"type":("boolean" if type(v)==bool else "integer" if type(v)==int else "string")} for k,v in example.items()}
        if name=="finance-control":
            properties["through"]={"type":"string","format":"date","description":"close 时必填，已结束的月末"}
            properties["action"]["enum"]=["enable","approve","reject","close"]
        if name=="staff/ad-scope":
            properties["grants"]={"type":"array","description":"空数组表示不分配客户。单项 accounts 为空表示该客户全部当前及未来账户。",
                "items":{"type":"object","required":["client","accounts"],"properties":{
                    "client":{"type":"string"},"accounts":{"type":"array","items":{"type":"string"}}}}}
        if name=="staff/credentials":
            properties["kind"]={"type":"string","enum":["internal","customer","ad_scoped"]}
            properties["client"]={"type":"integer","description":"新建客户账号时必填，取自 staff.clients"}
        if name=="jobs/generate":
            properties["party"]={"type":"string","description":"客户或品牌对账单必填"}
        schema={"type":"object","properties":properties,"required":[k for k in example if k not in optional.get(name,set())]}
        media={"schema":schema}
        if not name.startswith("staff"):
            media["example"]=example
        if "password" in properties:
            properties["password"].update(format="password",writeOnly=True)
        paths["/api/"+name]["post"]["requestBody"]={"required":True,"content":{"application/json":media}}
    adjustment=paths["/api/ads/deposit-adjustments"]["post"]["requestBody"]["content"]["application/json"]["schema"]
    adjustment["required"].remove("use_ref")
    adjustment["properties"]["amount"]={"type":"integer","minimum":1,"description":"退款金额（分）"}
    adjustment["oneOf"]=[{"properties":{"kind":{"enum":["reverse"]}},"required":["use_ref"]},
                         {"properties":{"kind":{"enum":["refund"]}},"required":["amount"]}]
    for name,params in {"trace":["user","start","end","q","result","before","export"],"portal":["start","end","offset","download"],"finance-control":["id"],
        "credit":["date"], "agency-statements":["client","month","revision","download"],
        "rebate-source":["client","version"],"rebate-contracts":["client","product","directory"],
        "parties":["kind","q","id","offset","limit"],"trade/orders":["group_code","client","brand","sku","order_no","status","start","end","q"],
        "trade/groups":[],"trade/stock":["sku","include_jackyun"],"trade/settlements":["side"],"trade/payments":[],"trade/refunds":["order_id"],
        "ads/report":["date","balance_date"],"ads/rebates":["date"],"ads/accounts":[],"jobs/state":[],
        "jobs/template":["kind"],"jobs/import-changes":["id"],"supplier/overview":["brand","as_of","view","q","state","offset","limit"],"products/list":["q","offset","limit"],
        "audit":["user","before"],"trade/claims":["history","offset"],"ads/deposits":["date"],"ads/advances":["date"],
        "ad-check":["sample","client","start","end"],
        "ad-readiness":["enterprise_verified","app_approved","read_scope","account_authorized","token_valid","report_reconciled","business_code"]}.items():
        op=paths.setdefault("/api/"+name,{}).setdefault("get",{**operation(name),"security":[{"session":[]}]})
        op["parameters"]=[{"name":k,"in":"query","required":False,"schema":{"type":"string"}} for k in params]
    paths["/api/jobs/import-changes"]["get"]["parameters"][0]["required"]=True
    order_list = paths["/api/trade/orders"]["get"]
    order_list["parameters"].append({"name":"source","in":"query","schema":{"type":"string","enum":["jackyun"]},
        "description":"授权内部会话只读查看吉客云，默认按销售单行查询，q 关键词搜索，offset 分页。独立于 ERP 账本。"})
    for name, choices, help_text in (
        ("view",["evidence","finance"],"销售单核对或独立财务快照。须传 source=jackyun，每页最多 50 行。"),
        ("scope",["all","completed","cancelled","other"],"销售单核对状态范围。"),
        ("group",["status","product"],"销售单核对分组。不同商品的订单数不可相加。"),
        ("kind",["customer_balance","supplier_balance","payable","sales"],"财务快照查询必填。财务单与销售价分开核对。")):
        order_list["parameters"].append(dict(name=name, schema={"type":"string","enum":choices},
                                             description=help_text, **{"in":"query"}))
    order_list["parameters"].append({"name":"exact_unit","in":"query","schema":{"type":"string","minLength":1,"maxLength":100},
        "description":"仅用于已授权的吉客云财务视图。先按往来单位全名精确匹配，再按单号 q 筛选并分页。使用此参数查询余额时请勿传入单号。"})
    order_list["parameters"].append({"name":"detail","in":"query","schema":{"type":"string","pattern":"^[a-f0-9]{64}$"},
        "description":"销售单核对返回的组 ID，按原筛选条件查看对应商品行。"})
    order_list["parameters"].append({"name":"snapshot","in":"query","schema":{"type":"string","enum":["csv","ar","ap"]},
        "description":"快照不可与分页混用，ar 指定 client，ap 指定 brand。"})
    order_list["description"] = "按下单日、行号倒序。next_offset 为空表示已到末页；导出当前筛选结果使用 snapshot=csv。"
    for key, schema in (("offset",{"minimum":0,"default":0}), ("limit",{"minimum":1,"maximum":200,"default":50})):
        order_list["parameters"].append({"name":key,"in":"query","required":False,"schema":{"type":"integer",**schema}})
    paths["/api/login"]={"post":{**operation("登录并取得会话 Cookie 和 csrf 字段"),"requestBody":{"required":True,
        "content":{"application/json":{"schema":{"type":"object","required":["username","password"],
        "properties":{"username":{"type":"string"},"password":{"type":"string","format":"password"}}}}}}}}
    paths["/api/jobs/reports/{id}/download"]={"get":{**operation("下载生成的 Excel，content 为 Base64"),
        "security":[{"session":[]}],"parameters":[{"name":"id","in":"path","required":True,"schema":{"type":"integer"}}]}}
    # Include the rest of the workbench so integrators can discover every business operation.
    catalog = {
        "trade": {
            "get": "rules order-mechanisms overview client-performance moves",
            "post": "rules window gifts order-time groups orders stock refunds payments retail-price items status"},
        "ads": {"get": "overview policy-list allocation-history",
                "post": "accounts spend wallets limits allocations policies confirmations repayments"},
        "supplier": {"get": "template bill candidates order export", "post": "import link"},
        "products": {"get": "asset detail", "post": "list edit notes links assets drafts web-preview web-save approve"},
        "jobs": {"get": "reports/{id}/history", "post": "reports/{id}/retry import schedule"},
    }
    for module, methods in catalog.items():
        for method, names in methods.items():
            for name in names.split():
                route = "/api/" + module + "/" + name
                op = operation(route)
                op["security"] = [{"session": [], "csrf": []} if method == "post" else {"session": []}]
                if "{id}" in name:
                    op["parameters"] = [{"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}]
                elif method == "post":
                    op["requestBody"] = {"required": True, "description": "工作台 JSON，调用样例见对应模块的 test_*.py",
                                         "content": {"application/json": {"schema": {"type": "object"}}}}
                paths.setdefault(route, {})[method] = op
    paths["/api/ads/policies"]["post"]["description"]="pooled_clients 为含归属客户的合并客户名数组，metric 指定非金额考核指标。"
    paths["/api/ads/confirmations"]["post"]["description"]="指标填报传 metric_value、metric_reference、date，整数累计值须提供依据。"
    paths["/api/trace"]["get"]["description"]="仅管理员。起止日期均为北京时间。export=csv 分页返回 csv、count、next_before。"
    for route in ("spend","wallets"):
        op=paths["/api/ads/"+route]["post"]
        op["description"]="修改现有数据必须传所选业务日的 expected_version，版本冲突返回 409。新增默认版本 0。"
        op["requestBody"]["content"]["application/json"]["schema"]["properties"]={"expected_version":{"type":"integer","minimum":0}}
    paths["/api/staff/ad-scope"]["post"]["description"]="管理员按版本调整客户范围并注销旧会话。恢复原岗位权限须传 restricted=false 和空 grants。"
    paths["/api/my-ads"]["get"]["description"]="仅已限定范围的内部员工。只返回授权的账户与日、月已报消耗及缺报天数。"
    paths["/api/credit"]["post"]["description"]="额度单位分，0 暂停新增垫款。启用双人审批时先送审。"
    paths["/api/agency-statements"]["get"]["description"]="无参数返回客户和默认账月。传客户和账月预览。指定 revision 可读存档，附 download=customer 或 internal 下载。"
    contracts=paths["/api/rebate-contracts"]
    contracts["get"]["description"]="正式站管理员或财务按客户和产品查历史合同，directory=1 时仅返回账户目录。"
    contracts["post"]["description"]="新增或作废试算合同，保留变更记录。费率使用整数基点，不修改财务账本。"
    create={"action":{"enum":["create"]},"client":{"type":"string"},"product":{"enum":["巨量千川"]},
            "account_id":{"type":"string","description":"空串代表该客户全部账户"},
            "start_date":{"type":"string","format":"date"},"end_date":{"type":"string","format":"date"},
            "customer_bps":{"type":"integer","minimum":0,"maximum":10000},"reference":{"type":"string"}}
    void={"action":{"enum":["void"]},"id":{"type":"integer","minimum":1},"reason":{"type":"string"}}
    contracts["post"]["requestBody"]={"required":True,"content":{"application/json":{"schema":{"oneOf":[
        {"type":"object","additionalProperties":False,"required":list(fields),"properties":fields}
        for fields in (create,void)]}}}}
    paths["/api/rebate-source"]["get"]["parameters"][0]["required"]=True
    paths["/api/rebate-source"]["post"]["description"]="仅正式环境管理员可按客户提交官方既有任务，后台只读下载。"
    for name in ("agency-overview","reconcile","my-ads"):
        paths["/api/"+name]["get"]["parameters"]=[dict(name="day",required=False,
            schema={"type":"string","format":"date"},**{"in":"query"})]
    overview=paths["/api/agency-overview"]["get"]
    overview["summary"]="代理经营汇总，正式环境限管理员和财务"
    overview["description"]=("按北京时间经营日回看当前账本，默认今天。金额单位分。known 为当日已报，"
        "spend 仅在全部启用账户已报时有值。month 同理，posted 和 expected 按账户日计数。"
        "profit 只计入月内完整有效、不重叠的快照，covered 为这些快照覆盖的消耗。"
        "customers 逐客户列账户、缺报日、钱包及未回本金。aging 按逾期天数列未回本金。")
    paths["/api/finance-control"]["get"]["parameters"].append(
        {"name":"through","in":"query","required":False,"schema":{"type":"string","format":"date"},
         "description":"已结束的自然月末。返回 preflight，区分账本缺报、当期待复核和已关账的历史差异。请勿与 id 同用。"})
    paths["/api/finance-control"]["post"]["description"] = (
        "关账时请传回预检返回的 preflight.preflight_hash，写入前会再次核对账户及日耗版本。"
        "未传此字段的旧客户端仍兼容，但无法检测预检后的变更。")
    paths["/api/ads/profits"]["get"]["parameters"]=[
        {"name":"client","in":"query","required":True,"schema":{"type":"string"}},
        {"name":"snapshot","in":"query","required":False,"schema":{"type":"integer","minimum":1},
         "description":"在该客户最近 20 条之外额外读取指定的快照。"},
        {"name":"material_version","in":"query","required":False,"schema":{"type":"string"},
         "description":"仅查询该客户的素材明细，优先于 snapshot。"}]
    paths["/api/reconcile"]["get"]["parameters"].append(
        {"name":"directory","in":"query","required":False,"schema":{"type":"string","enum":["1","profit"]},
         "description":"授权代理商可单独传 profit 查看分期归属目录。单独传 1 读取授权范围内的千川账户目录。返回 demo 与 accounts，含 advertiser_id、customer 和 latest_day（未报为 null），不含金额。"})
    paths["/api/reconcile"]["get"]["parameters"].append(
        {"name":"view","in":"query","required":False,"schema":{"type":"string","enum":["month"]},
         "description":"指定代理商读者可传 month，按日报原归属汇总月初至 day 的消耗，默认截至最近有数据日。entries 为逐日金额，缺报不补零，只读不入账。"})
    paths["/api/reconcile"]["get"]["description"]="closed 为真时只供核对，已关闭期间禁止更正或过账。指定代理商读者另返回 source=qianchuan_agent。cost_cents 为当日全域，bid_cents 为当日竞价，均以分计，不能相加，且不可过账。"
    paths["/api/ads/rebates"]["get"]["description"]="review 返回政策范围内一笔待复核千川记录，存在时暂不计提，复核后重新查询。"
    paths["/api/ads/confirmations"]["post"]["description"]+=" 更正实结须提供 expected_version 和 reason。政策适用期间和账户范围内有未核千川差异时禁止实结入账。"
    schema=paths["/api/ads/spend"]["post"]["requestBody"]["content"]["application/json"]["schema"]
    schema["required"]=["account_id","date","spend","eligible"]
    schema["properties"]["eligible"]={"type":"integer","minimum":0,"description":"合格消耗（分），不可留空"}
    for name in ("reconcile","reconcile/post-review"):
        fields=["advertiser_id","day","expected_version","cost_cents","reason"]
        if name.endswith("post-review"):
            fields+=["ledger_version","eligible_cents"]
        props={k:({"type":"string"} if k in ("advertiser_id","day","reason") else
                  {"type":"integer","minimum":0}) for k in fields}
        paths["/api/"+name]["post"]["requestBody"]={"required":True,"content":{"application/json":{
            "schema":{"type":"object","required":fields,"properties":props}}}}
    for name in ("ads/profit-preview","ads/profits"):
        paths["/api/"+name]["post"]["description"]=(
            "按产品 product 和账户组合 account_ids 限定范围。未复核差额禁止保存。"
            "参照期消耗确认为 0 时 policy_pending 为真，scenarios 提供两种七折试算，"
            "正式利润及版本为空，政策确认前不可保存。")
    paths["/api/ads/profit-preview"]["post"]["description"] += (
        "传入 algorithm=auto_2026、client、product、account_id（可为空）和 as_of 即可自动试算。"
        "自选周期需一并提供 ref_start、ref_end、start、end。仅适用于 2026 年激励期。"
        "代理商传 rebate_basis=growth_increment 仅计增速及增量，不另加素材。"
        "对客扣点可选 supplement_customer_bps（整数基点 0 至 10000），有效合同优先。"
        "缺项以 null 和 issues 说明。自动结果不提供可保存版本。")
    paths["/api/trade/stock"]["get"]["description"]="不指定 sku 时传 include_jackyun=1 可读取已配置的库存快照。"
    for endpoint in ("groups","items"):
        paths["/api/trade/"+endpoint]["post"]["description"]=(
            "选用库存时在商品上提交 jackyun_binding 对象，ownerId、warehouseId、skuId、quantityId、unitName "
            "均为快照原始字符串。手工录入不自动匹配库存。")
    edit = paths["/api/products/edit"]["post"]
    edit["summary"] = "按版本修改商品资料，保留 SKU 和修改记录"
    edit["requestBody"]["content"]["application/json"]["schema"] = {
        "type": "object", "required": ["sku", "name", "brand", "expected_revision"],
        "properties": {"sku": {"type":"string"}, "name": {"type":"string"},
                       "brand": {"type":"string"}, "expected_revision":{"type":"integer","minimum":0}}}
    edit["responses"]["409"] = {"description":"商品资料已更新，请重读并核对修改"}
    for name, method in (("dashboard", "get"), ("session", "get"), ("logout", "post"), ("openapi.json", "get")):
        op = operation(name)
        if name in ("dashboard", "logout"):
            op["security"] = [{"session": [], "csrf": []} if method == "post" else {"session": []}]
        paths["/api/" + name] = {method: op}
    import workbench_mcp as wb
    catalog = sorted(set().union(*(entry[1] for entry in wb.AGENTS.values())))
    domain = {"type":"string","enum":["ads","distribution"]}
    read = operation("业务助手 · 查询条件与结构化结果")
    read["security"] = [{"session":[],"csrf":[]}]
    read["description"] = ("使用 agent 和 query 直接重查，无需模型和密钥。也兼容既有对话请求。"
        "每次按当前会话、业务范围和已配置数据源鉴权。千川按北京时间含首尾两日，最多 31 天。")
    query = {"type":"object","required":["tool","args"],"additionalProperties":False,
             "properties":{"tool":{"type":"string","enum":catalog},
                           "args":{"type":"object","additionalProperties":True,
                                   "description":"按工具校验。千川 date、start、q，吉客云 sku、warehouse。"},
                           "offset":{"type":"integer","minimum":0,"maximum":10000000,"default":0}}}
    direct = {"type":"object","required":["agent","query"],"additionalProperties":False,
              "properties":{"agent":domain,"query":query},
              "example":{"agent":"ads","query":{"tool":"get_ad_report","args":{"date":"2026-12-14","balance_date":"2026-12-14"}}}}
    chat = {"type":"object","required":["agent","model","messages"],
            "properties":{"agent":domain,"model":{"type":"string"},
                          "messages":{"type":"array","items":{"type":"object","required":["role","content"],
                              "properties":{"role":{"type":"string","enum":["user","assistant"]},"content":{"type":"string"}}}}}}
    read["requestBody"] = {"required":True,"content":{"application/json":{"schema":{"oneOf":[direct,chat]}}}}
    card = {"type":"object","description":"分值列为整数分。图表单位为元时数值亦为分。未知值为 null。",
            "properties":{"version":{"type":"integer","enum":[1]},"title":{"type":"string"},"source":{"type":"string"},
                          "query":query,"total":{"type":"integer","nullable":True},"limit":{"type":"integer"},
                          "has_more":{"type":"boolean"},"chart":{"type":"object"},
                          **{key:{"type":"array","items":{"type":"object"}} for key in ("filters","columns","rows")},
                          "metrics":{"type":"array","items":{"type":"array","items":{"type":"string"}}}}}
    read["responses"]["200"]["content"] = {"application/json":{"schema":{"type":"object","properties":{
        "answer":{"type":"string"},"model":{"type":"string"},"detail":{"type":"object","properties":{"card":card}}}}}}
    paths["/api/assistant"] = {"get":{**operation("列出会话可用的助手和只读查询"),"security":[{"session":[]}]},
                               "post":read}
    manual=paths["/api/jobs/import"]["post"]
    manual["requestBody"]["content"]["application/json"]["schema"]={
        "type":"object","required":["kind","text"],"properties":{
            "kind":{"type":"string","enum":list(jobs.FIELDS)},"text":{"type":"string"},
            "filename":{"type":"string"},"review_only":{"type":"boolean","description":"必须进入待复核，否则拒绝"},**revision_fields,**preview_fields}}
    for op in (machine,manual):
        op["responses"]["200"]["content"]={"application/json":{"schema":{"type":"object","properties":{
            "preview_token":{"type":"string"},"conflicts":{"type":"integer"},"examples":{"type":"array","items":{"type":"string"}},"id":{"type":"integer"},"count":{"type":"integer","description":"文件数据行数，包含跳过行"},
            "duplicate":{"type":"boolean"},"summary":{"type":"object","description":"按行统计。冲突或失败整批回滚并返回错误。",
                "properties":{name:{"type":"integer","minimum":0} for name in
                              ("inserted","updated","duplicate","stale","conflict","failed")}}}}}}
    return {"x-import-preview":True,"openapi":"3.0.3","info":{"title":"禾序 ERP 机器导入及试点业务接口","version":"1.0.0"},
            "paths":paths,"components":{"securitySchemes":{"bearer":{"type":"http","scheme":"bearer"},
            "session":{"type":"apiKey","in":"cookie","name":"erp_sid"},"csrf":{"type":"apiKey","in":"header","name":"X-CSRF-Token"}}}}
