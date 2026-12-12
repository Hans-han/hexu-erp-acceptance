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
    role=data.get("role")
    if role not in ("viewer","editor","finance","operations"):
        raise ValueError("岗位无效")
    target=db.execute("SELECT id,role FROM erp_users WHERE name=?",(data.get("username"),)).fetchone()
    if not target or target["role"]=="admin":
        raise ValueError("请选择已有的非管理员账号")
    db.execute("DELETE FROM erp_job_roles WHERE user_id=?",(target["id"],))
    db.execute("UPDATE erp_users SET role=? WHERE id=?",("viewer" if role=="viewer" else "editor",target["id"]))
    if role in ("finance","operations"):
        db.execute("INSERT INTO erp_job_roles VALUES(?,?)",(target["id"],role))
    db.execute("DELETE FROM erp_sessions WHERE user_id=?",(target["id"],))
    db.execute("INSERT INTO erp_audit(user_id,action,created_at) VALUES(?,?,CURRENT_TIMESTAMP)",
               (admin_id,"岗位 "+data["username"]+" "+role))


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
        "trade/claims":"get post","trade/quotas":"get post","trade/dispatch-reversals":"get post",
        "jobs/group-schedules":"get post","jobs/generate":"post","ads/deposits":"get post",
        "finance-control":"get post","audit":"get","staff/status":"post","staff/credentials":"post","notifications/resolve":"post","ads/deposit-adjustments":"post","ads/deposit-applications":"post","ads/advances":"get post","staff":"get post","integrations":"get"
    }.items():
        paths["/api/"+path]={m:{**operation(path),"security":[{"session":[],"csrf":[]} if m=="post" else {"session":[]}]} for m in methods.split()}
    # The pilot routes are used by the same forms in the internal workbench.
    examples={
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
        "staff":{"username":"","role":"finance"}}
    optional={"finance-control":{"id"},"jobs/generate":{"start","group_code","request_id"},"ads/advances":{"owner","account_id"},
              "ads/deposits":{"account_id"},"jobs/group-schedules":{"enabled","cadence"}}
    for name,example in examples.items():
        properties={k:{"type":("boolean" if type(v)==bool else "integer" if type(v)==int else "string")} for k,v in example.items()}
        if name=="finance-control":
            properties["through"]={"type":"string","format":"date","description":"close 时必填，已结束的月末"}
            properties["action"]["enum"]=["enable","approve","reject","close"]
        if name=="staff/credentials":
            properties["kind"]={"type":"string","enum":["internal","customer"]}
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
        "parties":["kind","q","id","offset","limit"],"trade/orders":["group_code","client","brand","sku","order_no","status","start","end","q"],
        "trade/groups":[],"trade/stock":["sku"],"trade/settlements":["side"],"trade/payments":[],"trade/refunds":["order_id"],
        "ads/report":["date","balance_date"],"ads/rebates":["date"],"ads/accounts":[],"jobs/state":[],
        "jobs/template":["kind"],"jobs/import-changes":["id"],"supplier/overview":["brand","as_of","view","q","state","offset","limit"],"products/list":["q","offset","limit"],
        "audit":["user","before"],"trade/claims":["history","offset"],"ads/deposits":["date"],"ads/advances":["date"]}.items():
        op=paths.setdefault("/api/"+name,{}).setdefault("get",{**operation(name),"security":[{"session":[]}]})
        op["parameters"]=[{"name":k,"in":"query","required":False,"schema":{"type":"string"}} for k in params]
    paths["/api/jobs/import-changes"]["get"]["parameters"][0]["required"]=True
    order_list = paths["/api/trade/orders"]["get"]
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
