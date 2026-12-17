"""Personal ERP cards. No external recipient, model output or table supplied by the client."""
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import time
import uuid

import business_query
import feishu_sso

SEND = '/api/employee/feishu/send'
MESSAGES = {
    'accepted': '飞书已受理，请在本人和机器人的私聊中查收。',
    'sending': '正在提交给飞书，请稍候。',
    'unknown': '未能确认飞书回执，请先查看本人私聊，避免重复发送。',
    'failed': '本次未发出，请检查应用配置和绑定状态。',
}
LIMIT = 96 * 1024


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS employee_sends(
        request_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, binding_id TEXT NOT NULL,
        issued INTEGER NOT NULL, status TEXT NOT NULL, fingerprint TEXT NOT NULL, original TEXT)""")
    db.execute('CREATE INDEX IF NOT EXISTS employee_sends_user ON employee_sends(user_id,issued)')
    db.execute("INSERT OR IGNORE INTO erp_settings(key,value) VALUES('employee_receipt',?)",
               (secrets.token_hex(32),))


def _bytes(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':')).encode()


def receipt(db, who, agent, card, at=None):
    """Scope the approved view to this session, role, data, filters and page."""
    stamp = int(time.time()) if at is None else at
    key = db.execute("SELECT value FROM erp_settings WHERE key='employee_receipt'").fetchone()[0]
    binding = db.execute('SELECT binding_id FROM employee_feishu_links WHERE user_id=?', (who['id'],)).fetchone()
    body = [who['id'], who['role'], who['csrf'], binding[0] if binding else None, agent, stamp, card]
    return f'{stamp}.' + hmac.digest(key.encode(), _bytes(body), 'sha256').hex()


def verify(db, who, agent, card, token):
    from server import ResponseError
    if isinstance(token, str) and re.fullmatch(r'[0-9]{10}\.[a-f0-9]{64}', token):
        at = int(token[:10])
        if 0 <= time.time() - at <= 600 and hmac.compare_digest(token, receipt(db, who, agent, card, at)):
            return
    raise ResponseError(409, '查询结果已变化或超过十分钟，请刷新表格再确认')


def _rpc(path, payload):
    if not path or not os.path.isabs(path):
        raise ValueError('飞书服务尚未启用')
    raw = _bytes(payload)
    if len(raw) > LIMIT:
        raise ValueError('请缩小查询范围')
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(20)
        sock.connect(path)
        sock.sendall(raw)
        sock.shutdown(socket.SHUT_WR)
        with sock.makefile('rb') as stream:
            reply = stream.read(LIMIT + 1)
        if len(reply) > LIMIT:
            raise ValueError('飞书响应过长')
        value = json.loads(reply)
        if not isinstance(value, dict):
            raise ValueError('飞书响应不可用')
        return value


def _call(body):
    body.update(app_id=os.getenv('ERP_EMPLOYEE_FEISHU_APP_ID'), tenant_key=os.getenv('ERP_EMPLOYEE_FEISHU_TENANT_KEY'))
    return _rpc(os.getenv('ERP_EMPLOYEE_FEISHU_SOCKET'), body)


def exchange(code, verifier):
    try:
        reply = _call(dict(action='exchange', code=code, verifier=verifier))
        if set(reply) == {'tenant_key', 'open_id', 'name'}:
            return reply
    except (TypeError, ValueError, OSError, RecursionError):
        pass
    raise feishu_sso.Denied(502, '飞书身份核对失败，请重新扫码') from None


def enabled():
    return (os.getenv('ERP_EMPLOYEE_FEISHU_SEND') == '1'
            and os.path.isabs(os.getenv('ERP_EMPLOYEE_FEISHU_SOCKET', '')))


def _plain(text):
    return dict(tag='div', text=dict(tag='plain_text', content=text))


def _cell(value, kind):
    if value is None:
        return '未知'
    if kind == 'cents':
        if type(value) is not int:
            return '未知'
        return ('-' if value < 0 else '') + f'¥{abs(value)//100:,}.{abs(value)%100:02d}'
    if isinstance(value, bool):
        return '是' if value else '否'
    text = ' '.join(str(value).split())
    return text if len(text) <= 80 else text[:79] + '…'


def render(card):
    """Only deterministic, server-projected ERP columns, no Markdown or active content."""
    cols = card['columns']
    rows = card['rows']
    if not rows or not cols or len(rows) > 10 or len(cols) > 50:
        raise ValueError('仅能发送有明细的单页表格')
    start = card['query']['offset'] + 1
    metrics = '　'.join(f'{k} {v}' for k, v in card['metrics'][:6])
    elements = [_plain(f"{card['source']} · 第 {start}–{start + len(rows) - 1} 行")]
    if metrics:
        elements.append(_plain(metrics[:450]))
    elements.append(dict(tag='table', page_size=len(rows), row_height='middle',
        columns=[dict(name=f'v{i}', display_name=c['label'], data_type='text') for i,c in enumerate(cols)],
        rows=[{f'v{i}': _cell(r.get(c['key']), c['type']) for i,c in enumerate(cols)} for r in rows]))
    if card.get('note'):
        elements.append(_plain(str(card['note'])[:450]))
    elements.append(_plain('个人查询快照 · 仅供本人核对，更多记录请登录禾序 ERP。'))
    result = dict(schema='2.0', config=dict(enable_forward=False, summary=dict(content='禾序 ERP · 个人查询')),
                  header=dict(template='green', title=dict(tag='plain_text', content=card['title'][:60])),
                  body=dict(elements=elements))
    if len(_bytes(result)) > 26000:
        raise ValueError('本页内容过长，请缩小查询范围后再发')
    return result


def _status(row):
    status = row['status']
    if status == 'sending' and int(time.time()) - row['issued'] > 60:
        status = 'unknown'
    return dict(status=status, message=MESSAGES[status])


def _outbound(db, who, target, request_id, card, env=None):
    """Commit intent first. Never hold the SQLite writer lock during external I/O."""
    from server import ResponseError
    now = int(time.time())
    body = render(card)
    fingerprint = hashlib.sha256(_bytes(body)).hexdigest()
    found = db.execute('SELECT * FROM employee_sends WHERE request_id=?', (request_id,)).fetchone()
    if found:
        if (found['user_id'], found['binding_id'], found['fingerprint']) != (
                who['id'], target['binding_id'], fingerprint):
            raise ResponseError(409, '该发送请求已失效，请重新查询')
        return _status(found)
    db.execute('DELETE FROM employee_sends WHERE issued<?', (now - 7 * 86400,))
    recent = db.execute('''SELECT * FROM employee_sends WHERE user_id=? AND binding_id=? AND fingerprint=?
                           AND issued>=? ORDER BY issued DESC LIMIT 1''',
                        (who['id'], target['binding_id'], fingerprint, now - 60)).fetchone()
    if db.execute('SELECT count(*) FROM employee_sends WHERE user_id=? AND issued>=?',
                  (who['id'], now - 60)).fetchone()[0] >= 10:
        raise ResponseError(429, '发送过于频繁，请稍后再试')
    if recent:
        # A second window/poll has its own request ID. Keep it linked to
        # the first delivery, without prolonging the deduplication interval.
        db.execute('INSERT INTO employee_sends VALUES(?,?,?,?,?,?,?)',
                   (request_id, who['id'], target['binding_id'], recent['issued'], recent['status'],
                    fingerprint, recent['original'] or recent['request_id']))
        return _status(recent)
    db.execute('INSERT INTO employee_sends VALUES(?,?,?,?,?,?,NULL)',
               (request_id, who['id'], target['binding_id'], now, 'sending', fingerprint))
    db.commit()
    # Resolve the target and role again after the durable handoff.
    import employee_feishu
    status = 'failed'
    try:
        db.execute('BEGIN')
        if env is not None:
            import server
            server.assert_same_staff(db, env, who)
        current = employee_feishu.target(db, who)
        db.commit()
        if current == target and enabled():
            status = 'unknown'
            reply = _call(dict(action='send', open_id=target['open_id'], event_id=request_id, card=body))
            if reply.get('status') == 'accepted' and re.fullmatch(r'om_[a-zA-Z0-9_-]{1,128}', str(reply.get('message_id'))):
                status = 'accepted'
            elif reply.get('status') == 'failed':
                status = 'failed'
    except (OSError, ValueError, TypeError, RecursionError, ResponseError):
        db.rollback()
    db.execute('BEGIN IMMEDIATE')
    db.execute('UPDATE employee_sends SET status=? WHERE request_id=? OR original=?', (status, request_id, request_id))
    return dict(status=status, message=MESSAGES[status])


def web(db, who, method, data, env):
    import employee_feishu
    import server
    import audit_log
    cfg = employee_feishu._config()
    if not cfg or env.get('HTTP_HOST','').lower() != cfg['origin'][8:].lower():
        raise server.ResponseError(403, '请从已配置的正式站操作')
    if not enabled() or server.demo_mode():
        raise server.ResponseError(403, '个人飞书推送尚未启用')
    target = employee_feishu.target(db, who)
    event_id = data.get('request_id')
    if not isinstance(event_id, str) or not re.fullmatch('[0-9a-f-]{36}', event_id) or str(uuid.UUID(event_id)) != event_id:
        raise ValueError('发送编号无效')
    if method == 'GET':
        if set(data) != {'request_id'}:
            raise ValueError('只接受发送编号')
        row = db.execute('SELECT * FROM employee_sends WHERE request_id=? AND user_id=? AND binding_id=?',
                         (event_id, who['id'], target['binding_id'])).fetchone()
        if not row:
            raise server.ResponseError(404, '未找到本人发送记录')
        return _status(row)
    if data.keys() - {'_actor'} != {'agent','query','receipt','request_id','confirm'} or data['confirm'] is not True:
        raise ValueError('请先确认将此次查询结果发送到本人飞书')
    if data['agent'] == 'ads' and not server.agent_read.allowed(who,False):
        raise server.ResponseError(403, '当前账号无权查询广告日报')
    _, detail = business_query.run(db, who, False, data['agent'], data['query'])
    verify(db, who, data['agent'], detail['card'], data['receipt'])
    env['erp.info'] = dict(tool=detail['card']['query']['tool'], operation='personal_card')
    result = _outbound(db, who, target, event_id, detail['card'], env)
    if not db.in_transaction:
        db.execute('BEGIN IMMEDIATE')
    audit_log.begin(db, env)
    return result
