"""Optional Feishu web login. No user provisioning or storage of OAuth tokens."""
import base64
from contextlib import closing
import datetime
import hashlib
import hmac
import http.client
from http.cookies import CookieError, SimpleCookie
import json
import os
import re
import secrets
import time
from urllib.parse import parse_qs, urlencode

import audit_log

START, CALLBACK = PATHS = ("/auth/feishu/start", "/auth/feishu/callback")
AUTHORIZE = "https://accounts.feishu.cn/open-apis/authen/v1/authorize"
VIEWS = frozenset("mobile dashboard ads rebates advances cashdesk groups inventory orders supplier settlements fulfillment products".split())
COOKIE = "__Host-erp_feishu"
TTL = 300


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS erp_feishu_states(
        state_hash TEXT PRIMARY KEY, binding TEXT NOT NULL, destination TEXT NOT NULL,
        expires INTEGER NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS erp_feishu_expiry ON erp_feishu_states(expires)")


def _unique_users(items):
    users = dict(items)
    if len(users) != len(items):
        raise ValueError
    return users


def _config():
    if os.getenv("ERP_DEMO", "0") != "0" or os.getenv("ERP_SECURE_COOKIE", "1") != "1":
        return None
    cfg = {key: os.getenv("ERP_FEISHU_SSO_" + key.upper(), "").strip()
           for key in ("origin", "app_id", "app_secret", "tenant_key", "users")}
    cfg["origin"] = cfg["origin"].rstrip("/")
    if not all(cfg.values()) or not re.fullmatch(r"https://[a-zA-Z0-9.-]+(:[0-9]{1,5})?", cfg["origin"]):
        return None
    try:
        users = json.loads(cfg["users"], object_pairs_hook=_unique_users)
    except (ValueError, RecursionError):
        return None
    if not isinstance(users, dict) or not users or not all(
            re.fullmatch(r"ou_[A-Za-z0-9_-]+", uid) and isinstance(name, str)
            and name.strip() and name == name.strip() for uid, name in users.items()):
        return None
    if len(set(users.values())) != len(users):
        return None
    cfg["users"] = users
    cfg["key"] = hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).digest()
    return cfg


def enabled():
    return _config() is not None


def _sign(cfg, data):
    return hmac.digest(cfg["key"], data.encode(), "sha256").hex()


def session_valid(sid):
    """Changing the tenant or whitelist invalidates outstanding SSO sessions."""
    if not sid.startswith("fs."):
        return True
    cfg = _config()
    if cfg is None or not re.fullmatch(r"fs\.[A-Za-z0-9_-]{43}\.[0-9a-f]{64}", sid):
        return False
    prefix, signature = sid.rsplit(".", 1)
    return hmac.compare_digest(signature, _sign(cfg, prefix))


class Denied(Exception):
    pass


def _destination(query):
    view = query.get("view", "mobile")
    if view not in VIEWS:
        raise Denied(400, "工作台页面无效")
    dates = {}
    for key in ("date", "balance_date"):
        if key in query:
            try:
                if datetime.date.fromisoformat(query[key]).isoformat() != query[key]:
                    raise ValueError
            except ValueError:
                raise Denied(400, "日期无效") from None
            dates[key] = query[key]
    return "/#" + view + ("?" + urlencode(dates) if dates else "")


def _digest(value):
    return hashlib.sha256(value.encode()).digest()


def _cookie(verifier=""):
    return ("Set-Cookie", f"{COOKIE}={verifier}; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age={TTL if verifier else 0}")


def _start(db, cfg, query):
    destination = _destination(query)
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(_digest(verifier)).decode().rstrip("=")
    params = dict(client_id=cfg["app_id"], response_type="code", redirect_uri=cfg["origin"] + CALLBACK,
                  state=state, target_tenant=cfg["tenant_key"], code_challenge=challenge,
                  code_challenge_method="S256")
    now = int(time.time())
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM erp_feishu_states WHERE expires<=?", (now,))
        if db.execute("SELECT 1 FROM erp_feishu_states LIMIT 1 OFFSET 4095").fetchone():
            raise Denied(429, "登录请求较多，请稍后重试")
        db.execute("INSERT INTO erp_feishu_states VALUES(?,?,?,?)",
                   (_digest(state).hex(), _sign(cfg, state + verifier), destination, now + TTL))
    return 303, b"", "text/plain", [("Location", AUTHORIZE + "?" + urlencode(params)), _cookie(verifier)]


def _consume(db, cfg, query, env):
    cookies = SimpleCookie()
    try:
        cookies.load(env.get("HTTP_COOKIE", ""))
    except CookieError:
        raise Denied(403, "浏览器登录凭证无效") from None
    verifier = cookies[COOKIE].value if COOKIE in cookies else ""
    state = query.get("state", "")
    if not all(re.fullmatch(r"[A-Za-z0-9_-]{43}", token) for token in (state, verifier)):
        raise Denied(403, "请在原浏览器重新发起飞书登录")
    # Commit the one-time state before any external request or credential exchange.
    with db:
        db.execute("BEGIN IMMEDIATE")
        key = _digest(state).hex()
        row = db.execute("""SELECT destination FROM erp_feishu_states
                            WHERE state_hash=? AND binding=? AND expires>?""",
                         (key, _sign(cfg, state + verifier), int(time.time()))).fetchone()
        if not row:
            raise Denied(403, "登录已过期或已使用，请重新发起")
        db.execute("DELETE FROM erp_feishu_states WHERE state_hash=?", (key,))
    return row[0], verifier


def _request(method, path, headers, body=None):
    # A fixed TLS host and no redirects prevent credentials leaving Feishu.
    try:
        with closing(http.client.HTTPSConnection("open.feishu.cn", timeout=6)) as conn:
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            if response.status != 200:
                raise ValueError
            raw = response.read(65537)
            if len(raw) > 65536:
                raise ValueError
            data = json.loads(raw)
            if not isinstance(data, dict) or data.get("code") != 0:
                raise ValueError
            return data
    except (ValueError, OSError, http.client.HTTPException, RecursionError):
        raise Denied(502, "飞书身份验证失败，请重新发起登录") from None


def _identity(cfg, code, verifier):
    payload = dict(client_id=cfg["app_id"], client_secret=cfg["app_secret"],
                   grant_type="authorization_code", code=code, code_verifier=verifier,
                   redirect_uri=cfg["origin"] + CALLBACK)
    token = _request("POST", "/open-apis/authen/v2/oauth/token", {"Content-Type": "application/json"},
                     json.dumps(payload).encode()).get("access_token")
    if not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,8192}", token):
        raise Denied(502, "飞书授权未完成")
    data = _request("GET", "/open-apis/authen/v1/user_info", {"Authorization": "Bearer " + token}).get("data")
    if isinstance(data, dict) and data.get("tenant_key") == cfg["tenant_key"] and isinstance(data.get("open_id"), str):
        return cfg["users"].get(data["open_id"])
    return None


def _login(db, env, cfg, name, destination):
    import server
    with db:
        db.execute("BEGIN IMMEDIATE")
        user = db.execute("""SELECT id FROM erp_users WHERE name=? AND role IN ('editor','viewer')
                           AND id NOT IN (SELECT user_id FROM portal_users)
                           AND id NOT IN (SELECT user_id FROM erp_disabled_users)""", (name,)).fetchone()
        if not user:
            raise Denied(403, "该飞书身份未绑定可用的内部账号，请联系管理员")
        audit_log.identify(env, name)
        nonce = "fs." + secrets.token_urlsafe(32)
        sid = nonce + "." + _sign(cfg, nonce)
        now = int(time.time())
        db.execute("DELETE FROM erp_sessions WHERE expires<=? OR token_hash=?",
                   (now, server.fingerprint(server.cookie_value(env))))
        db.execute("INSERT INTO erp_sessions VALUES(?,?,?,?)",
                   (server.fingerprint(sid), user[0], secrets.token_urlsafe(32), now + server.SESSION_SECONDS))
        audit_log.event(db, env, "ok")
    return 303, b"", "text/plain", [("Location", destination), server.session_cookie(sid, server.SESSION_SECONDS), _cookie()]


def endpoint(environ):
    import server
    try:
        if environ["REQUEST_METHOD"] != "GET":
            raise Denied(405, "仅允许 GET 请求")
        cfg = _config()
        if cfg is None:
            raise Denied(503, "尚未启用飞书登录")
        if environ.get("HTTP_HOST", "").lower() != cfg["origin"][8:].lower():
            raise Denied(403, "请从正式工作台入口登录")
        try:
            values = parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=True, max_num_fields=12)
            if any(len(v) != 1 for v in values.values()):
                raise ValueError
        except ValueError:
            raise Denied(400, "登录参数无效") from None
        query = {k: v[0] for k, v in values.items()}
        with closing(server.connect()) as db:
            if not db.execute("SELECT 1 FROM erp_settings WHERE key='mode' AND value='production'").fetchone():
                raise Denied(503, "该环境不支持飞书登录")
            if environ["PATH_INFO"] == START:
                return _start(db, cfg, query)
            audit_log.identify(environ, "飞书登录")
            environ["erp.action"] = "飞书工作台登录"
            destination, verifier = _consume(db, cfg, query, environ)
            if "error" in query or not 0 < len(query.get("code", "")) <= 2048:
                raise Denied(403, "飞书登录已取消，请重新发起")
            name = _identity(cfg, query["code"], verifier)
            return _login(db, environ, cfg, name, destination)
    except Denied as exc:
        status, message = exc.args
        audit_log.record_failure(environ, status)
        return status, message.encode(), "text/plain", []
