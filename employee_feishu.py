"""Pair one personal ERP account with its Feishu app identity, without granting a login."""
import base64
from contextlib import closing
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

import feishu_sso as sso
from feishu_sso import Denied

API = '/api/employee/feishu'
START, CALLBACK = PATHS = ('/auth/employee/feishu/start', '/auth/employee/feishu/callback')
COOKIE = '__Host-erp_employee_scan'
TTL = 300
_TOKEN = re.compile('[A-Za-z0-9_-]{43}')
_OPEN_ID = re.compile('ou_[A-Za-z0-9_-]{1,128}')


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS employee_feishu_links(
          user_id INTEGER PRIMARY KEY REFERENCES erp_users(id) ON DELETE CASCADE,
          app_id TEXT NOT NULL, tenant_key TEXT NOT NULL, open_id TEXT NOT NULL,
          masked_name TEXT NOT NULL, binding_id TEXT NOT NULL UNIQUE, linked_at INTEGER NOT NULL,
          UNIQUE(app_id,tenant_key,open_id));
        CREATE TABLE IF NOT EXISTS employee_feishu_scans(
          user_id INTEGER PRIMARY KEY REFERENCES erp_users(id) ON DELETE CASCADE,
          session_hash TEXT NOT NULL REFERENCES erp_sessions(token_hash) ON DELETE CASCADE,
          config_hash TEXT NOT NULL, ticket_hash TEXT NOT NULL UNIQUE, expires INTEGER NOT NULL,
          stage TEXT NOT NULL, state_hash TEXT UNIQUE, proof TEXT,
          open_id TEXT, masked_name TEXT, confirmation TEXT, match_hash TEXT);
        CREATE INDEX IF NOT EXISTS employee_feishu_expiry ON employee_feishu_scans(expires);
        CREATE TRIGGER IF NOT EXISTS revoke_employee_feishu_disabled AFTER INSERT ON erp_disabled_users
          BEGIN DELETE FROM employee_feishu_links WHERE user_id=NEW.user_id;
                DELETE FROM employee_feishu_scans WHERE user_id=NEW.user_id; END;
        CREATE TRIGGER IF NOT EXISTS revoke_employee_feishu_account AFTER UPDATE OF name,password_hash ON erp_users
          WHEN OLD.password_hash<>NEW.password_hash OR OLD.name<>NEW.name
          BEGIN DELETE FROM employee_feishu_links WHERE user_id=OLD.id;
                DELETE FROM employee_feishu_scans WHERE user_id=OLD.id; END;
    """)


def _config():
    if os.getenv('ERP_DEMO', '0') != '0' or os.getenv('ERP_SECURE_COOKIE', '1') != '1':
        return None
    cfg = {k: os.getenv('ERP_EMPLOYEE_FEISHU_' + k.upper(), '').strip()
           for k in ('app_id', 'tenant_key', 'origin', 'app_secret')}
    cfg['origin'] = cfg['origin'].rstrip('/')
    if (not re.fullmatch(r'https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?', cfg['origin'])
            or not re.fullmatch('cli_[A-Za-z0-9_-]{1,128}', cfg['app_id'])
            or not re.fullmatch('[A-Za-z0-9_-]{1,128}', cfg['tenant_key'])
            or not (cfg['app_secret'] or os.getenv('ERP_EMPLOYEE_FEISHU_SOCKET'))):
        return None
    return cfg


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _scope(cfg):
    return _digest(json.dumps(cfg, sort_keys=True))


def _production(db):
    return bool(db.execute("SELECT 1 FROM erp_settings WHERE key='mode' AND value='production'").fetchone())


def _personal(name):
    import workbench_mcp as wb
    if (name.casefold() == 'preview' or name in wb.AGENTS
            or any(name == os.getenv(key, '').strip()
                   for key in ('ERP_AI_READER', 'ERP_FEISHU_ERP_USER', 'ERP_MCP_USER'))):
        return False
    try:
        machines = json.loads(os.getenv('ERP_MCP_USERS') or '{}')
    except (ValueError, RecursionError):
        return False
    return isinstance(machines, dict) and name not in machines


def _employee(db, uid):
    """Read effective job, restrictions and account state anew on every use."""
    import server
    user = db.execute("""SELECT u.id, u.name,
        CASE WHEN u.role='editor' THEN COALESCE(j.job,u.role) ELSE u.role END AS role,
        EXISTS(SELECT 1 FROM staff_ad_scopes WHERE user_id=u.id AND restricted=1) AS ad_scoped
        FROM erp_users u LEFT JOIN erp_job_roles j ON j.user_id=u.id
        WHERE u.id=? AND NOT EXISTS(SELECT 1 FROM portal_users WHERE user_id=u.id)
        AND NOT EXISTS(SELECT 1 FROM erp_disabled_users WHERE user_id=u.id)""", (uid,)).fetchone()
    if user and server.internal_workspace(user) and _personal(user['name']) and _production(db):
        return user
    return None


def target(db, who):
    """A private DM can target only the principal of the authenticated ERP request."""
    import server
    cfg = _config()
    user = _employee(db, who['id']) if cfg and who else None
    if user and all(key not in who.keys() or who[key] == user[key] for key in ('name', 'role', 'ad_scoped')):
        row = db.execute("""SELECT app_id,tenant_key,open_id,binding_id FROM employee_feishu_links
            WHERE user_id=? AND app_id=? AND tenant_key=?""",
                         (who['id'], cfg['app_id'], cfg['tenant_key'])).fetchone()
        if row and _OPEN_ID.fullmatch(row['open_id']):
            return dict(row)
    raise server.ResponseError(403, '请用个人账号重新绑定飞书')


def resolve(db, app_id, tenant_key, open_id, chat_type='p2p'):
    """Accept only trusted bot events. Returned user still needs per-query authorization."""
    import server
    cfg = _config()
    if (cfg and chat_type == 'p2p' and app_id == cfg['app_id'] and tenant_key == cfg['tenant_key']
            and isinstance(open_id, str) and _OPEN_ID.fullmatch(open_id)):
        row = db.execute("""SELECT user_id FROM employee_feishu_links
            WHERE app_id=? AND tenant_key=? AND open_id=?""", (app_id, tenant_key, open_id)).fetchone()
        user = _employee(db, row[0]) if row else None
        if user:
            return user
    raise server.ResponseError(403, '飞书身份未绑定可用的个人账号')


def _failed(db, uid):
    db.execute("""UPDATE employee_feishu_scans SET stage='failed',state_hash=NULL,proof=NULL,
        open_id=NULL,masked_name=NULL,confirmation=NULL,match_hash=NULL WHERE user_id=?""", (uid,))


def manage(db, who, method, data, environ):
    """Called inside server.route's authenticated transaction after its CSRF checks."""
    import server
    cfg = _config()
    now = int(time.time())
    uid = who['id']
    sid = server.fingerprint(server.cookie_value(environ))
    current = server.session(db, environ)
    if not current or current['id'] != uid:
        raise server.ResponseError(401, '请在原登录窗口重新操作')
    eligible = bool(_employee(db, uid))
    same_site = cfg and environ.get('HTTP_HOST', '').lower() == cfg['origin'][8:].lower()
    result = dict(enabled=bool(same_site), eligible=eligible, bound=False, name='', stage='idle',
                  expires_at=0, expires_in=0, url='', confirmation='', message='')
    action = data.get('action') if method == 'POST' else None
    environ['erp.info'] = {}
    if method == 'POST':
        fields = {'action', '_actor'} | ({'confirmation', 'match_code'} if action == 'confirm' else set())
        if action not in ('start', 'cancel', 'confirm', 'unbind') or data.keys() - fields:
            raise server.ResponseError(400, '飞书绑定参数无效')
        environ['erp.info'] = dict(action=action)
    if not eligible:
        if method == 'POST':
            raise server.ResponseError(403, '请使用正式个人员工账号')
        return dict(result, message='请使用个人员工账号，公共账号不支持绑定')
    if action == 'unbind':
        db.execute('DELETE FROM employee_feishu_links WHERE user_id=?', (uid,))
        db.execute('DELETE FROM employee_feishu_scans WHERE user_id=?', (uid,))
        return dict(result, message='已解除飞书绑定')
    link = db.execute('SELECT * FROM employee_feishu_links WHERE user_id=?', (uid,)).fetchone()
    if link:
        if method == 'POST':
            raise server.ResponseError(409, '请先解除原绑定')
        if not same_site or (link['app_id'], link['tenant_key']) != (cfg['app_id'], cfg['tenant_key']):
            return dict(result, enabled=False, bound=True, stage='bound', message='应用配置已变化，原绑定不可用，请解绑')
        return dict(result, bound=True, name=link['masked_name'], stage='bound', message='已绑定本人的飞书')
    if not same_site:
        if method == 'POST':
            raise server.ResponseError(503, '请先完成企业飞书配置，再从正式站绑定')
        return dict(result, message='请管理员配置企业飞书应用')
    scope = _scope(cfg)
    if action == 'cancel':
        db.execute('DELETE FROM employee_feishu_scans WHERE user_id=? AND session_hash=?', (uid, sid))
        return dict(result, message='已取消本轮扫码')
    if action == 'start':
        ticket = secrets.token_urlsafe(32)
        db.execute('DELETE FROM employee_feishu_scans WHERE user_id=? OR expires<=?', (uid, now))
        db.execute("""INSERT INTO employee_feishu_scans(user_id,session_hash,config_hash,ticket_hash,expires,stage)
                      VALUES(?,?,?,?,?,'waiting')""", (uid, sid, scope, _digest(ticket), now + TTL))
        result['url'] = cfg['origin'] + START + '?ticket=' + ticket
    row = db.execute("""SELECT * FROM employee_feishu_scans
        WHERE user_id=? AND session_hash=? AND config_hash=? AND expires>?""", (uid, sid, scope, now)).fetchone()
    if action == 'confirm':
        if (not row or row['stage'] != 'confirm' or data.get('confirmation') != row['confirmation']
                or not _OPEN_ID.fullmatch(row['open_id'])):
            raise server.ResponseError(409, '请从原登录窗口重新扫码')
        code = data.get('match_code')
        if (not isinstance(code, str) or not re.fullmatch('[0-9]{6}', code)
                or not hmac.compare_digest(row['match_hash'], _digest(row['confirmation'] + code))):
            # A mismatch invalidates the attempt. Return normally so the update commits.
            _failed(db, uid)
            return dict(result, stage='failed', message='核对码不符，已取消本次绑定，请重新扫码')
        if db.execute("""SELECT 1 FROM employee_feishu_links WHERE app_id=? AND tenant_key=? AND open_id=?""",
                      (cfg['app_id'], cfg['tenant_key'], row['open_id'])).fetchone():
            _failed(db, uid)
            return dict(result, stage='failed', message='此飞书已绑定其他员工，请联系管理员')
        db.execute('INSERT INTO employee_feishu_links VALUES(?,?,?,?,?,?,?)',
                   (uid, cfg['app_id'], cfg['tenant_key'], row['open_id'], row['masked_name'],
                    secrets.token_urlsafe(32), now))
        db.execute('DELETE FROM employee_feishu_scans WHERE user_id=?', (uid,))
        return dict(result, bound=True, stage='bound', name=row['masked_name'], message='已绑定本人的飞书')
    if not row:
        return result
    message = {'waiting': '请用本人飞书扫码', 'scanning': '请在手机完成飞书授权',
               'confirm': '核对飞书身份，输入手机显示的六位核对码', 'failed': '绑定未完成，请重新扫码'}[row['stage']]
    return dict(result, stage=row['stage'], name=row['masked_name'] or '', confirmation=row['confirmation'] or '',
                message=message, expires_at=row['expires'], expires_in=row['expires'] - now)



def _cookie(verifier=''):
    return ('Set-Cookie', f'{COOKIE}={verifier}; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age={TTL if verifier else 0}')


def _identity(cfg, code, verifier):
    """Exchange only with fixed Feishu TLS hosts. No refresh scope, redirects or token persistence."""
    if (not cfg.get('app_secret') or not isinstance(code, str) or not 0 < len(code) <= 2048
            or not isinstance(verifier, str) or not _TOKEN.fullmatch(verifier)):
        raise Denied(403, '飞书授权参数无效')
    form = urlencode(dict(client_id=cfg['app_id'], client_secret=cfg['app_secret'],
                          redirect_uri=cfg['origin'] + CALLBACK, grant_type='authorization_code',
                          code=code, code_verifier=verifier)).encode()
    try:
        with closing(http.client.HTTPSConnection('accounts.feishu.cn', timeout=6)) as conn:
            conn.request('POST', '/oauth/v3/token', body=form,
                         headers={'Content-Type': 'application/x-www-form-urlencoded'})
            response = conn.getresponse()
            if response.status != 200:
                raise ValueError
            raw = response.read(65537)
            if len(raw) > 65536:
                raise ValueError
            payload = json.loads(raw)
            if not isinstance(payload, dict) or payload.get('code', 0) != 0 or 'error' in payload:
                raise ValueError
            token = payload.get('access_token')
            if not isinstance(token, str) or not re.fullmatch('[!-~]{1,8192}', token):
                raise ValueError
    except (ValueError, OSError, http.client.HTTPException, RecursionError):
        raise Denied(502, '飞书授权未完成') from None
    user = sso._request('GET', '/open-apis/authen/v1/user_info', {'Authorization': 'Bearer ' + token}).get('data')
    if (not isinstance(user, dict) or user.get('tenant_key') != cfg['tenant_key']
            or not isinstance(user.get('open_id'), str) or not _OPEN_ID.fullmatch(user['open_id'])):
        raise Denied(403, '请使用本企业的飞书账号')
    return dict(open_id=user['open_id'], tenant_key=user['tenant_key'], name=user.get('name'))


def _start(db, cfg, query):
    ticket = query.get('ticket', '')
    if query.keys() != {'ticket'} or not _TOKEN.fullmatch(ticket):
        raise Denied(400, '二维码无效，请从 ERP 重新发起')
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    with db:
        db.execute('BEGIN IMMEDIATE')
        row = _active(db, cfg, 'ticket_hash', _digest(ticket), 'waiting')
        db.execute("""UPDATE employee_feishu_scans SET stage='scanning',state_hash=?,proof=? WHERE user_id=?""",
                   (_digest(state), _digest(state + verifier), row['user_id']))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    params = dict(client_id=cfg['app_id'], response_type='code', redirect_uri=cfg['origin'] + CALLBACK,
                  state=state, prompt='consent', code_challenge=challenge, code_challenge_method='S256')
    return 303, b'', 'text/plain', [('Location', sso.AUTHORIZE + '?' + urlencode(params)), _cookie(verifier)]


def _active(db, cfg, field, key, stage):
    if field not in ('ticket_hash', 'state_hash'):
        raise ValueError
    now = int(time.time())
    row = db.execute(f"""SELECT r.* FROM employee_feishu_scans r JOIN erp_sessions s
        ON s.token_hash=r.session_hash AND r.user_id=s.user_id WHERE r.{field}=? AND r.stage=?
        AND r.config_hash=? AND r.expires>? AND s.expires>?""", (key, stage, _scope(cfg), now, now)).fetchone()
    if not row or not _employee(db, row['user_id']):
        raise Denied(403, '本次扫码已失效，请回 ERP 重新发起')
    return row


def _consume(db, cfg, env, query):
    cookies = SimpleCookie()
    try:
        cookies.load(env.get('HTTP_COOKIE', ''))
    except CookieError:
        raise Denied(403, '请在原扫码窗口完成授权') from None
    verifier = cookies[COOKIE].value if COOKIE in cookies else ''
    state = query.get('state', '')
    if not _TOKEN.fullmatch(state) or not _TOKEN.fullmatch(verifier):
        raise Denied(403, '请在原扫码窗口完成授权')
    # Consume before contacting the OAuth provider. A replay never exchanges the same code.
    with db:
        db.execute('BEGIN IMMEDIATE')
        row = _active(db, cfg, 'state_hash', _digest(state), 'scanning')
        if not hmac.compare_digest(row['proof'], _digest(state + verifier)):
            raise Denied(403, '请在原扫码窗口完成授权')
        db.execute('UPDATE employee_feishu_scans SET state_hash=NULL,proof=NULL WHERE user_id=?', (row['user_id'],))
    return row['ticket_hash'], verifier


def _callback(db, cfg, env, query):
    ticket_hash, verifier = _consume(db, cfg, env, query)
    try:
        code = query.get('code', '')
        if 'error' in query or not 0 < len(code) <= 2048:
            raise Denied(403, '授权已取消，请回 ERP 重新发起')
        if os.getenv('ERP_EMPLOYEE_FEISHU_SOCKET'):
            from employee_delivery import exchange
            identity = exchange(code, verifier)
        else:
            identity = _identity(cfg, code, verifier)
        if (not isinstance(identity, dict) or identity.get('tenant_key') != cfg['tenant_key']
                or not isinstance(identity.get('open_id'), str) or not _OPEN_ID.fullmatch(identity['open_id'])):
            raise Denied(403, '请使用本企业的飞书账号')
        name = identity.get('name')
        masked = name.strip()[:1] + '***' if isinstance(name, str) and name.isprintable() and name.strip() else '企业成员'
        numeric = f'{secrets.randbelow(1000000):06d}'
        confirmation = secrets.token_urlsafe(32)
        with db:
            db.execute('BEGIN IMMEDIATE')
            row = _active(db, cfg, 'ticket_hash', ticket_hash, 'scanning')
            db.execute("""UPDATE employee_feishu_scans SET stage='confirm',open_id=?,masked_name=?,
                          confirmation=?,match_hash=? WHERE user_id=?""",
                       (identity['open_id'], masked, confirmation, _digest(confirmation + numeric), row['user_id']))
    except Denied:
        with db:
            db.execute('BEGIN IMMEDIATE')
            failed = db.execute('SELECT user_id FROM employee_feishu_scans WHERE ticket_hash=?', (ticket_hash,)).fetchone()
            if failed:
                _failed(db, failed[0])
        raise
    # No employee data or erp_sid is returned to the phone.
    html = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
      <meta name="viewport" content="width=device-width,initial-scale=1">
      <title>禾序 ERP · 飞书绑定</title>
      <body style="font:17px/1.6 sans-serif;background:#f0f6f3;color:#123c34;text-align:center;padding:13vh 4vw">
      <h2>禾序 ERP · 核对码</h2>
      <strong style="font:600 38px monospace;letter-spacing:.12em">{numeric}</strong>
      <p>请在本人刚才登录的 ERP 窗口中输入此码，完成绑定。</p>
      <p>请勿转发或告诉他人。如非本人操作，直接关闭此页。</p></body></html>"""
    return 200, html.encode(), 'text/html', [_cookie()]


def endpoint(environ):
    import server
    try:
        if environ['REQUEST_METHOD'] != 'GET':
            raise Denied(405, '仅支持 GET')
        cfg = _config()
        if not cfg:
            raise Denied(503, '尚未启用飞书扫码')
        if environ.get('HTTP_HOST', '').lower() != cfg['origin'][8:].lower():
            raise Denied(403, '请从正式 ERP 入口扫码')
        try:
            fields = parse_qs(environ.get('QUERY_STRING', ''), keep_blank_values=True, max_num_fields=12)
            if any(len(v) != 1 for v in fields.values()):
                raise ValueError
        except ValueError:
            raise Denied(400, '扫码参数无效') from None
        query = {k: v[0] for k, v in fields.items()}
        with closing(server.connect()) as db:
            if not _production(db):
                raise Denied(503, '该环境不支持飞书扫码')
            if environ['PATH_INFO'] == START:
                return _start(db, cfg, query)
            return _callback(db, cfg, environ, query)
    except Denied as exc:
        status, message = exc.args
        return status, message.encode(), 'text/plain', []
