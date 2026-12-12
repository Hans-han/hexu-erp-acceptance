"""Optional MCP resource server. The external issuer owns token issuance and consent."""
import base64
import http.client
import json
import os
import re
import time
from urllib.parse import quote_plus, urlencode, urlsplit

KEYS = ("RESOURCE","ISSUER","INTROSPECTION","CLIENT_ID","CLIENT_SECRET","USERS")
WELL_KNOWN = "/.well-known/oauth-protected-resource/mcp"


def https(value):
    if (not value.startswith("https://") or not value.isascii() or not value.isprintable()
            or any(c in value for c in ' "\\?#')):
        raise ValueError
    url = urlsplit(value)
    if not url.hostname or url.username is not None or url.port == 0:
        raise ValueError
    return url


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def config():
    from server import ResponseError
    cfg = {k:os.getenv("ERP_MCP_OAUTH_"+k,"") for k in KEYS}
    if not any(cfg.values()):
        return None
    try:
        if not all(v.strip() for v in cfg.values()):
            raise ValueError
        if https(cfg["RESOURCE"]).path != "/mcp":
            raise ValueError
        https(cfg["ISSUER"])
        https(cfg["INTROSPECTION"])
        users = json.loads(cfg["USERS"], object_pairs_hook=unique)
        if not isinstance(users,dict) or not users or any(
                not sub.strip() or not isinstance(user,str) or not user.strip() for sub,user in users.items()):
            raise ValueError
        cfg["USERS"] = users
        return cfg
    except (ValueError, RecursionError):
        raise ResponseError(503,"MCP OAuth 配置不完整或无效") from None


def metadata(environ):
    from server import ResponseError, json_bytes
    cfg = config()
    if not cfg:
        raise ResponseError(404,"未启用 MCP OAuth")
    if environ["REQUEST_METHOD"] not in ("GET","HEAD"):
        return 405,b"","application/json",[("Allow","GET, HEAD")]
    scopes = ["mcp:read"]
    if os.getenv("ERP_MCP_EXTENDED") == "1":
        scopes.append("mcp:extended")
    if os.getenv("ERP_MCP_WRITES") == "1":
        scopes.append("mcp:write")
    return 200,json_bytes({"resource":cfg["RESOURCE"], "authorization_servers":[cfg["ISSUER"]],
                           "scopes_supported":scopes, "bearer_methods_supported":["header"]}),"application/json",[]


def inspect_token(cfg, token):
    from server import ResponseError
    target = https(cfg["INTROSPECTION"])
    auth = quote_plus(cfg["CLIENT_ID"]) + ":" + quote_plus(cfg["CLIENT_SECRET"])
    headers = {"Content-Type":"application/x-www-form-urlencoded", "Accept":"application/json",
               "Authorization":"Basic " + base64.b64encode(auth.encode()).decode("ascii")}
    body = urlencode({"token":token,"token_type_hint":"access_token"})
    conn = http.client.HTTPSConnection(target.hostname,target.port,timeout=4)
    try:
        conn.request("POST",target.path or "/",body=body,headers=headers)
        reply = conn.getresponse()
        if reply.status != 200 or reply.headers.get_content_type() != "application/json":
            raise ValueError
        raw = reply.read(65537)
        if len(raw) > 65536:
            raise ValueError
        claims = json.loads(raw,object_pairs_hook=unique)
        if not isinstance(claims,dict):
            raise ValueError
        return claims
    except (OSError,ValueError,http.client.HTTPException,RecursionError):
        raise ResponseError(503,"MCP 令牌验证暂时不可用") from None
    finally:
        conn.close()


def identify(cfg,header):
    match = re.fullmatch(r"(?i:Bearer) ([A-Za-z0-9._~+/-]{1,8192}={0,2})", header)
    if not match or match[1] in (os.getenv("ERP_IMPORT_TOKEN"),os.getenv("ERP_MCP_TOKEN")):
        return None, set()
    claims = inspect_token(cfg,match[1])
    aud = claims.get("aud")
    if isinstance(aud,str):
        aud = [aud]
    scope = claims.get("scope")
    now = time.time()
    if (claims.get("active") is not True or claims.get("iss") != cfg["ISSUER"]
            or not isinstance(aud,list) or not all(isinstance(a,str) for a in aud) or cfg["RESOURCE"] not in aud
            or type(claims.get("exp")) is not int or now >= claims["exp"]
            or type(claims.get("nbf",0)) is not int or now < claims.get("nbf",0)
            or not isinstance(claims.get("sub"),str) or not isinstance(scope,str)
            or str(claims.get("token_type","Bearer")).lower() != "bearer" or "cnf" in claims):
        return None, set()
    return cfg["USERS"].get(claims["sub"]),set(scope.split(" "))
