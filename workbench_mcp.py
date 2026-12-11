"""Stateless Streamable HTTP MCP endpoint for a Workbench service account."""
import contextlib
import hmac
import json
import os
import sqlite3

import access
import trade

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


def allowed(role, method, endpoint):
    return method == "GET" or (os.getenv("ERP_MCP_WRITES") == "1" and
        access.permits(role, "/api/trade/" + endpoint, {}))


def execute(db, who, name, args):
    _, method, endpoint, fields = CATALOG[name]
    if not allowed(who["role"], method, endpoint):
        raise ValueError("当前岗位或 MCP 配置不允许此操作")
    if not isinstance(args, dict) or set(args) - fields.keys() or (fields.keys() - {"offset"}) - args.keys():
        raise ValueError("工具参数与契约不一致")
    for key, value in args.items():
        if fields[key] == "string" and (not isinstance(value, str) or not value.strip() or len(value) > 256):
            raise ValueError("文本字段须为 1 至 256 个字符")
        if fields[key] == "integer" and (type(value) != int or not 0 <= value <= 2**63-1):
            raise ValueError("数量或偏移量须为非负整数")
    if method == "POST":
        result = trade.api(db, method, "/" + endpoint, dict(args, _actor=who["name"]), {})
        db.execute("INSERT INTO erp_audit(user_id,action,created_at) VALUES(?,?,CURRENT_TIMESTAMP)",
                   (who["id"], "MCP " + name))
        return result
    result = trade.api(db, method, "/" + endpoint, {}, args)
    if name == "get_stock":
        return {"rows": [r for r in result["rows"] if r["sku"] == args["sku"]]}
    if name == "get_settlement":
        return {"rows": [r for r in result["rows"] if r["party"] == args["party"]]}
    if name == "list_pending_claims":
        offset = args.get("offset", 0)
        rows = result["rows"]
        return {"rows": rows[offset:offset+50], "next_offset": offset+50 if len(rows)>offset+50 else None}
    return result


def endpoint(environ):
    from server import ResponseError, connect, demo_mode, json_bytes, parse_json, verify_origin
    token, username = os.getenv("ERP_MCP_TOKEN", ""), os.getenv("ERP_MCP_USER", "")
    if len(token) < 32 or not username:
        raise ResponseError(503, "MCP 尚未配置")
    if environ["REQUEST_METHOD"] != "POST":
        return 405, b"", "application/json", [("Allow", "POST")]
    verify_origin(environ)
    if not hmac.compare_digest(environ.get("HTTP_AUTHORIZATION", "").encode(), ("Bearer " + token).encode()):
        return 401, json_bytes({"error":"MCP 凭证无效"}), "application/json", [("WWW-Authenticate", "Bearer")]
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
    with contextlib.closing(connect()) as db, db:
        mode = db.execute("SELECT value FROM erp_settings WHERE key='mode'").fetchone()
        if not mode or mode[0] != ("demo" if demo_mode() else "production"):
            raise ResponseError(503, "数据库模式不匹配")
        call = params.get("name")
        writing = method=="tools/call" and isinstance(call,str) and call in CATALOG and CATALOG[call][1]=="POST"
        db.execute("BEGIN IMMEDIATE" if writing else "BEGIN")
        who = db.execute("""SELECT u.id,u.name,CASE WHEN u.role='editor' THEN COALESCE(j.job,u.role)
            ELSE u.role END AS role FROM erp_users u LEFT JOIN erp_job_roles j ON j.user_id=u.id WHERE u.name=?""",
                         (username,)).fetchone()
        if not who:
            raise ResponseError(403, "MCP 的 ERP 账号不存在")
        if "id" not in message:
            return 202, b"", "application/json", []
        if method == "initialize":
            return reply({"protocolVersion":VERSION,"capabilities":{"tools":{"listChanged":False}},
                          "serverInfo":{"name":"hexu-erp","version":"1.0.0"}})
        if method == "ping":
            return reply({})
        if method == "tools/list":
            return reply({"tools":[{"name":name,"description":desc,"inputSchema":schema(fields),
                "annotations":{"readOnlyHint":verb=="GET"}} for name,(desc,verb,path,fields) in CATALOG.items()
                if allowed(who["role"],verb,path)]})
        if method != "tools/call":
            return reply(error=(-32601, "未知方法"))
        if not isinstance(call,str) or call not in CATALOG:
            return reply(error=(-32602, "未知工具"))
        try:
            result = execute(db, who, call, params.get("arguments", {}))
        except (ValueError, LookupError, sqlite3.IntegrityError) as exc:
            db.rollback()
            return reply({"isError":True,"content":[{"type":"text","text":str(exc)}]})
        return reply({"structuredContent":result,"content":[{"type":"text","text":json.dumps(result,ensure_ascii=False)}]})
