"""Authenticated MCP endpoint and a local stdio-to-HTTP bridge."""
import contextlib
import hmac
import json
import os
import sqlite3
import sys

import access
import fulfillment
import trade
import mcp_oauth
import source_access
from mcp_oauth import metadata

VERSION = "2025-06-18"
# A tool has a fixed ERP operation and an explicit input schema.
CATALOG = {
    "find_order": ("按原订单号查订单行", "GET", "orders", {"order_no": "string"}),
    "get_stock": ("按 SKU 查仓库实存、占用和可用量", "GET", "stock", {"sku": "string"}),
    "get_settlement": ("按往来单位查应收或应付余额", "GET", "settlements", {"side": "string", "party": "string"}),
    "list_pending_claims": ("列出待认领订单，可按偏移量翻页，每页最多 50 条", "GET", "claims", {"offset": "integer"}),
    "claim_order": ("将待认领来源行归入指定团", "POST", "claims", {"source_id": "string", "group_code": "string"}),
    "set_group_quota": ("设置团的 SKU 硬配额，单位为件", "POST", "quotas", {"group_code": "string", "sku": "string", "capacity": "integer"}),
}


EXTENDED = {
    "get_overview": ("分销经营汇总，金额为分", "GET", "overview", {}),
    "get_ad_report": ("广告消耗与余额，指定消耗日和余额日", "GET", "ads/report",
                      {"date":"string", "balance_date":"string"}),
    "get_rebates": ("查询截至日的返点核算", "GET", "ads/rebates", {"date":"string"}),
    "get_advances": ("查询截至日的垫款回款", "GET", "ads/advances", {"date":"string"}),
    "get_deposits": ("查询截至日的预存流水和分配", "GET", "ads/deposits", {"date":"string"}),
    "get_supplier_bills": ("按品牌分页查询原单对账", "GET", "supplier/overview",
                           {"brand":"string", "as_of":"string", "offset":"integer"}),
    "get_dispatch_review": ("核对误发撤销所需的订单、售后和核销，撤销须在网页办理", "GET",
                            "dispatch-review", {"order_id":"integer"}),
    "list_reports": ("查询最近 80 份报表的编号及生成状态", "GET", "jobs/state", {}),
    "download_report": ("下载已完成的 XLSX 报表，内容为 Base64", "GET", "jobs/download", {"id":"integer"}),
}
CATALOG.update(EXTENDED)
EXTENDED_PATHS = {item[2] for item in EXTENDED.values()}


def authenticate(header):
    from server import ResponseError
    raw = os.getenv("ERP_MCP_USERS", "")
    try:
        accounts = json.loads(raw) if raw else {os.getenv("ERP_MCP_USER", ""): os.getenv("ERP_MCP_TOKEN", "")}
        if not isinstance(accounts, dict) or not accounts:
            raise ValueError
        seen = set()
        match = None
        for username, token in accounts.items():
            if (not username.strip() or not isinstance(token, str) or len(token) < 32 or not token.isascii()
                    or not token.isprintable() or " " in token or token in seen or token == os.getenv("ERP_IMPORT_TOKEN")):
                raise ValueError
            seen.add(token)
            if hmac.compare_digest(header.encode(), ("Bearer " + token).encode()):
                match = username
        return match
    except (ValueError, RecursionError):
        raise ResponseError(503, "MCP 尚未配置或凭证不独立") from None


def schema(fields):
    properties = {}
    for key, kind in fields.items():
        properties[key] = {"type": kind}
        if kind == "integer":
            properties[key]["minimum"] = 0
        else:
            properties[key].update(minLength=1, maxLength=256)
    if "side" in properties:
        properties["side"]["enum"] = ["ar", "ap"]
    return {"type": "object", "properties": properties, "required": [k for k in fields if k != "offset"],
            "additionalProperties": False}


def required_scope(method, endpoint):
    if method == "POST":
        return "mcp:write"
    return "mcp:extended" if endpoint in EXTENDED_PATHS else "mcp:read"


def allowed(role, method, endpoint, scopes=None):
    if scopes is not None and required_scope(method, endpoint) not in scopes:
        return False
    if endpoint in EXTENDED_PATHS and os.getenv("ERP_MCP_EXTENDED") != "1":
        return False
    return method == "GET" or (os.getenv("ERP_MCP_WRITES") == "1" and
        access.permits(role, "/api/trade/" + endpoint, {}))


# Dedicated MCP principals only. Shared reports and deposits can span both domains.
AGENTS = {
    'agent-ads': ('禾序广告助手', frozenset({'get_ad_report', 'get_rebates', 'get_advances'}),
                  '仅查询广告消耗、余额、返点和垫款。按查询日期使用生效政策，标明缺报和未实结。分销问题请转分销助手。'),
    'agent-distribution': ('禾序分销助手', frozenset({'find_order', 'get_stock', 'get_settlement',
                            'list_pending_claims', 'get_overview', 'get_supplier_bills', 'get_dispatch_review'}),
                           '仅查询分销订单、库存、认领和上下游对账。区分实存与可用量。广告问题请转广告助手。'),
}


def tool_allowed(who, name, scopes):
    agent = AGENTS.get(who['name'])
    _, method, path, _ = CATALOG[name]
    if agent and (name not in agent[1] or method != 'GET'):
        return False
    return allowed(who['role'], method, path, scopes)


def _card_domain(name, scopes):
    # A legacy bearer has no explicit OAuth grant. It keeps its existing tools only.
    if (os.getenv("ERP_MCP_CARDS") != "1" or os.getenv("ERP_MCP_EXTENDED") != "1"
            or not scopes or "mcp:read" not in scopes or "mcp:extended" not in scopes
            or CATALOG[name][1] != "GET"):
        return None
    for principal, (_, tools, _) in AGENTS.items():
        if name in tools:
            return principal.removeprefix("agent-")
    return None


def _card_filters(who, name):
    from server import demo_mode
    if name == "get_ad_report":
        import agent_read
        if agent_read.allowed(who, demo_mode()):
            return ("start", "q")
    if name == "get_stock" and not demo_mode() and os.getenv("ERP_JKY_INVENTORY_FILE", "").strip():
        return ("warehouse",)
    return ()


def _input_schema(who, name, scopes):
    result = schema(CATALOG[name][3])
    if not _card_domain(name, scopes):
        return result
    props = result["properties"]
    props["format"] = dict(type="string", enum=["card"], description="只读表格和图表，返回 answer 与 detail.card")
    props["page_offset"] = dict(type="integer", minimum=0, maximum=10_000_000, description="卡片起始行，从 0 计")
    filters = _card_filters(who, name)
    for key in filters:
        props[key] = (dict(type="string", format="date", description="含起止日，最长 31 天")
                      if key == "start" else dict(type="string", minLength=1, maxLength=128))
    result["dependentRequired"] = {key: ["format"] for key in ("page_offset", *filters)}
    if "start" in filters:
        # Agent feeds have no wallet balances. Only legacy calls require this field.
        result["required"].remove("balance_date")
        result["anyOf"] = [{"required": ["format"]}, {"required": ["balance_date"]}]
    return result


def execute(db, who, name, args, scopes=None):
    _, method, endpoint, fields = CATALOG[name]
    if not tool_allowed(who, name, scopes):
        raise ValueError("当前岗位或 MCP 配置不允许此操作")
    if isinstance(args, dict) and "format" in args:
        domain = _card_domain(name, scopes)
        if not domain or args["format"] != "card":
            raise ValueError("该工具未获结构化查询授权或格式不支持")
        from server import demo_mode
        import business_query
        values = dict(args)
        del values["format"]
        offset = values.pop("page_offset", 0)
        filters = _card_filters(who, name)
        if "start" in filters and "date" in values:
            values.setdefault("balance_date", values["date"])
        validate_args({**fields, **{k: "string" for k in filters if k in values}}, values)
        answer, detail = business_query.run(db, who, demo_mode(), domain,
                                             dict(tool=name, args=values, offset=offset))
        return dict(answer=answer, detail=detail)
    validate_args(fields,args)
    if method == "POST":
        result = trade.api(db, method, "/" + endpoint, dict(args, _actor=who["name"]), {})
        db.execute("INSERT INTO erp_audit(user_id,action,created_at) VALUES(?,?,CURRENT_TIMESTAMP)",
                   (who["id"], "MCP " + name))
        return result
    return _read(db,name,args,method,endpoint)


def validate_args(fields,args):
    if not isinstance(args, dict) or set(args) - fields.keys() or (fields.keys() - {"offset"}) - args.keys():
        raise ValueError("工具参数与契约不一致")
    for key, value in args.items():
        if fields[key] == "string" and (not isinstance(value, str) or not value.strip() or len(value) > 256):
            raise ValueError("文本字段须为 1 至 256 个字符")
        if fields[key] == "integer" and (type(value) != int or not 0 <= value <= 2**63-1):
            raise ValueError("数量或偏移量须为非负整数")


def read_tool(db,name,args):
    _,method,endpoint,fields=CATALOG[name]
    if method!="GET":
        raise ValueError("仅支持只读查询")
    validate_args(fields,args)
    return _read(db,name,args,method,endpoint)


def _read(db,name,args,method,endpoint):
    if endpoint.startswith("ads/"):
        import ads
        return ads.api(db, method, endpoint[3:], {}, args)
    if name == "get_supplier_bills":
        import supplier
        return supplier.api(db, method, "/overview", {}, dict(args, view="bills"))
    if name == "get_dispatch_review":
        oid = args["order_id"]
        return {"order": trade.order_line(db, oid),
                "refunds": trade.api(db, "GET", "/refunds", {}, args)["rows"],
                "payments": trade.rows(db, "SELECT voucher,amount FROM tr_payments WHERE order_id=?", (oid,))}
    if name == "list_reports":
        import jobs
        return {"rows": jobs.state(db)["reports"]}
    if name == "download_report":
        import jobs
        return jobs.api(db, method, "/reports/%d/download" % args["id"], {}, {})
    if name == "get_stock":
        return {"rows": trade.stocks(db, sku=args["sku"])}
    if name == "list_pending_claims":
        return fulfillment.pending_page(db, args.get("offset", 0))
    result = trade.api(db, method, "/" + endpoint, {}, args)
    if name == "get_settlement":
        return {"rows": [r for r in result["rows"] if r["party"] == args["party"]]}
    return result


def endpoint(environ):
    from server import ResponseError, connect, demo_mode, json_bytes, parse_json, verify_origin
    if environ["REQUEST_METHOD"] != "POST":
        return 405, b"", "application/json", [("Allow", "POST")]
    verify_origin(environ)
    header = environ.get("HTTP_AUTHORIZATION", "")
    cfg = mcp_oauth.config()
    challenge = "Bearer"
    if cfg:
        challenge += ' resource_metadata="' + cfg["RESOURCE"][:-4] + mcp_oauth.WELL_KNOWN + '"'
        username, scopes = mcp_oauth.identify(cfg, header)
    else:
        username, scopes = authenticate(header), None
    if username is None:
        return 401, json_bytes({"error":"MCP 凭证无效"}), "application/json", [("WWW-Authenticate", challenge)]
    message = parse_json(environ)
    if message.get("method") != "initialize" and environ.get("HTTP_MCP_PROTOCOL_VERSION", VERSION) != VERSION:
        raise ResponseError(400, "不支持的 MCP 协议版本")
    req_id = message.get("id")
    def reply(result=None, error=None):
        body = {"jsonrpc":"2.0", "id":req_id}
        if error:
            body["error"] = {"code":error[0], "message":error[1]}
        else:
            body["result"] = result
        return 200, json_bytes(body), "application/json", []
    method = message.get("method")
    if message.get("jsonrpc") != "2.0" or not isinstance(method, str) or ("id" in message and type(req_id) not in (int,str)):
        return reply(error=(-32600, "无效 JSON-RPC 请求"))
    params = message.get("params", {})
    if not isinstance(params, dict):
        return reply(error=(-32602, "params 须为对象"))
    call = params.get("name")
    arguments = params.get("arguments", {})
    card = isinstance(arguments, dict) and arguments.get("format") == "card"
    if scopes is not None:
        needed = "mcp:read"
        if "mcp:read" in scopes and method == "tools/call" and isinstance(call,str) and call in CATALOG:
            needed = required_scope(*CATALOG[call][1:3])
            if card and needed == "mcp:read":
                needed = "mcp:extended"
        if needed not in scopes:
            challenge += ', error="insufficient_scope", scope="' + needed + '"'
            return 403, json_bytes({"error":"MCP 授权范围不足"}), "application/json", [("WWW-Authenticate", challenge)]
    with contextlib.closing(connect()) as db, db:
        mode = db.execute("SELECT value FROM erp_settings WHERE key='mode'").fetchone()
        if not mode or mode[0] != ("demo" if demo_mode() else "production"):
            raise ResponseError(503, "数据库模式不匹配")
        writing = method=="tools/call" and isinstance(call,str) and call in CATALOG and CATALOG[call][1]=="POST"
        db.execute("BEGIN IMMEDIATE" if writing else "BEGIN")
        who = db.execute("""SELECT u.id,u.name,CASE WHEN u.role='editor' THEN COALESCE(j.job,u.role)
            ELSE u.role END AS role FROM erp_users u LEFT JOIN erp_job_roles j ON j.user_id=u.id WHERE u.name=? AND u.id NOT IN (SELECT user_id FROM erp_disabled_users)""",
                         (username,)).fetchone()
        if who and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='staff_ad_scopes'").fetchone():
            import staff_scope
            if staff_scope.active(db,who["id"]):
                raise ResponseError(403, "限定客户范围的账号不可调用内部 MCP")
        if who and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='portal_users'").fetchone():
            if db.execute("SELECT 1 FROM portal_users WHERE user_id=?", (who["id"],)).fetchone():
                raise ResponseError(403, "客户账号不能调用内部 MCP")
        if not who:
            raise ResponseError(403, "MCP 的 ERP 账号不存在")
        if source_access.reserved(who):
            raise ResponseError(403, "专用只读数据账号不可访问通用 MCP 工具")
        if "id" not in message:
            return 202, b"", "application/json", []
        if method == "initialize":
            info = {"protocolVersion":VERSION,"capabilities":{"tools":{"listChanged":False}},
                    "serverInfo":{"name":"hexu-erp","version":"1.0.0"}}
            agent = AGENTS.get(who["name"])
            if agent:
                info["serverInfo"]["name"] = "hexu-" + who["name"]
                info["instructions"] = agent[0] + "。" + agent[2] + "只读。金额单位为分，缺少数据时不可推算成零。"
            return reply(info)
        if method == "ping":
            return reply({})
        if method == "tools/list":
            return reply({"tools":[{"name":name,"description":desc,"inputSchema":_input_schema(who, name, scopes),
                "annotations":{"readOnlyHint":verb=="GET"}} for name,(desc,verb,_,_) in CATALOG.items()
                if tool_allowed(who, name, scopes)]})
        if method != "tools/call":
            return reply(error=(-32601, "未知方法"))
        if not isinstance(call,str) or call not in CATALOG:
            return reply(error=(-32602, "未知工具"))
        import audit_log
        audit_log.identify(environ,who['name'])
        environ['erp.action']='MCP '+call
        # Record read operation, principal and outcome, never raw search terms.
        environ['erp.info'] = audit_log.safe(arguments) if writing and isinstance(arguments, dict) else {}
        if writing:
            audit_log.begin(db,environ)
        try:
            result = execute(db, who, call, arguments, scopes)
        except (ValueError, LookupError, sqlite3.IntegrityError) as exc:
            db.rollback()
            audit_log.event(db,environ,'rejected')
            return reply({"isError":True,"content":[{"type":"text","text":str(exc)}]})
        if not writing:
            db.commit()
        audit_log.finish(db,environ,result)
        summary = result["answer"] if card else json.dumps(result,ensure_ascii=False)
        return reply({"structuredContent":result,"content":[{"type":"text","text":summary}]})


def stdio(source, output):
    """One JSON-RPC message per line. The ERP server owns all permissions."""
    from urllib.request import Request
    from erp_cli import Client
    client = Client(os.environ["ERP_URL"])
    token = os.environ["ERP_MCP_TOKEN"]
    for line in source:
        try:
            message = json.loads(line)
        except (ValueError, RecursionError):
            message = None
        if not isinstance(message, dict):
            response = {"jsonrpc":"2.0", "id":None, "error":{"code":-32700,"message":"无效请求"}}
        else:
            request = Request(client.base + "/mcp", data=line.encode("utf8"), headers={
                "Content-Type":"application/json", "MCP-Protocol-Version":VERSION,
                "Accept":"application/json, text/event-stream", "Authorization":"Bearer " + token})
            try:
                with client.http.open(request, timeout=30) as remote:
                    if remote.status == 202:
                        continue
                    response = json.load(remote)
            except (OSError, ValueError, RecursionError):
                if "id" not in message:
                    continue
                response = {"jsonrpc":"2.0", "id":message.get("id"),
                            "error":{"code":-32000, "message":"MCP 请求失败，检查连接和授权"}}
        print(json.dumps(response, ensure_ascii=False), file=output, flush=True)


if __name__ == "__main__":
    if sys.argv[1:] != ["--stdio"]:
        sys.exit("使用 python3 workbench_mcp.py --stdio")
    if not os.getenv("ERP_URL") or not os.getenv("ERP_MCP_TOKEN"):
        sys.exit("请设置 ERP_URL 与 ERP_MCP_TOKEN")
    stdio(sys.stdin, sys.stdout)
