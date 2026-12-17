"""Offline-by-default, single-tenant Feishu CLI adapter for employee direct messages.

Run --relay under a restricted Unix socket. Only the dedicated app worker has
network access. --listen is optional and uses the same pinned bot profile.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import threading
import uuid

import employee_feishu as links
import employee_delivery as delivery

PROFILE = 'hx-employee'
EVENT = 'im.message.receive_v1'


def _env():
    base = {k: os.environ[k] for k in ('HOME','PATH','LANG') if k in os.environ}
    return dict(base, LARKSUITE_CLI_NO_UPDATE_NOTIFIER='1', LARKSUITE_CLI_NO_SKILLS_NOTIFIER='1')


def _cli(args, body=''):
    result = subprocess.run(['lark-cli','--profile',PROFILE,*args], input=body, capture_output=True,
                            encoding='utf-8', timeout=8, env=_env(), check=True)
    output = json.loads(result.stdout)
    if not isinstance(output, dict) or output.get('error'):
        raise ValueError
    return output


def _bot(cfg):
    identity = _cli(['whoami','--as','bot','--json'])
    if (identity.get('profile') != PROFILE or identity.get('brand') != 'feishu'
            or identity.get('appId') != cfg['app_id'] or identity.get('available') is not True
            or identity.get('identity') != 'bot'):
        raise ValueError('个人机器人身份不符')


def _safe_card(body):
    if (not isinstance(body, dict) or body.get('schema') != '2.0'
            or body.get('config', {}).get('enable_forward') is not False
            or len(delivery._bytes(body)) > 26000):
        return False
    # Reject extra actions, images, Markdown or open links on the relay.
    def valid(value):
        if isinstance(value, list):
            return all(map(valid, value))
        if not isinstance(value, dict):
            return True
        return (not value.keys() & {'actions', 'behaviors', 'href', 'url', 'card_link', 'i18n_elements'}
                and value.get('tag', 'div') in ('div', 'plain_text', 'table')
                and value.get('data_type', 'text') == 'text' and all(map(valid, value.values())))
    return valid(body)


def dispatch(data):
    cfg = links._config()
    if not cfg or data.get('app_id') != cfg['app_id'] or data.get('tenant_key') != cfg['tenant_key']:
        raise ValueError
    fields = data.keys() - {'action','app_id','tenant_key'}
    if data['action'] == 'exchange' and fields == {'code','verifier'}:
        return links._identity(cfg, data['code'], data['verifier'])
    if (os.getenv('ERP_EMPLOYEE_FEISHU_SEND') != '1' or data['action'] != 'send'
            or fields != {'card','event_id','open_id'} or not links._OPEN_ID.fullmatch(data['open_id'])
            or str(uuid.UUID(data['event_id'])) != data['event_id'] or not _safe_card(data['card'])):
        raise ValueError
    _bot(cfg)
    args = ['im','+messages-send','--as','bot','--user-id',data['open_id'],
            '--msg-type','interactive','--content','-','--idempotency-key',data['event_id'],'--json']
    try:
        response = _cli(args, delivery._bytes(data['card']).decode())
        mid = response.get('data', {}).get('message_id')
        if (response.get('ok') is True and response.get('identity') == 'bot' and not response.get('dry_run')
                and isinstance(mid, str) and re.fullmatch(r'om_[a-zA-Z0-9_-]{1,128}', mid)):
            return dict(status='accepted', message_id=mid)
    except (ValueError, OSError, AttributeError, TypeError, subprocess.SubprocessError, RecursionError):
        pass
    return dict(status='unknown')


def envelope(cfg, event):
    """Only the locally authenticated CLI stream can reach the private inbox socket."""
    if (not isinstance(event, dict) or event.get('type') != EVENT
            or event.get('message_type') != 'text' or event.get('chat_type') != 'p2p'
            or event.get('sender_type') != 'user'
            or not isinstance(event.get('content'), str) or not 1 <= len(event['content']) <= 300
            or not event['content'].strip().isprintable()):
        raise ValueError
    for key, pattern in [('sender_id', links._OPEN_ID), ('message_id',r'om_[A-Za-z0-9_-]{1,128}'),
                         ('create_time',r'[0-9]{13}')]:
        if not isinstance(event.get(key), str) or not re.fullmatch(pattern, event[key]):
            raise ValueError
    if not -30 <= time.time() - int(event['create_time']) / 1000 <= 300:
        raise ValueError
    return dict(app_id=cfg['app_id'],tenant_key=cfg['tenant_key'],
                event={k:event[k] for k in ('type','chat_type','message_type','sender_type','sender_id',
                                            'message_id','content','create_time')})


def _signals(stream):
    # CLI stderr may contain identifiers. Preserve only service health signals.
    for raw in stream:
        if b'[event] ready' in raw:
            print('飞书个人消息已就绪', file=sys.stderr, flush=True)
        elif b'drop' in raw.lower():
            print('飞书消息有遗漏，请核对并重新查询', file=sys.stderr, flush=True)


def listen():
    cfg = links._config()
    path = os.getenv('ERP_EMPLOYEE_FEISHU_INBOX')
    if not cfg or not path or not os.path.isabs(path) or os.getenv('ERP_EMPLOYEE_FEISHU_SEND') != '1':
        raise ValueError
    _bot(cfg)
    command = ['lark-cli','--profile',PROFILE,'event','consume',EVENT,'--as','bot']
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=_env()) as cli:
        threading.Thread(target=_signals, args=(cli.stderr,), daemon=True).start()
        try:
            for raw in cli.stdout:
                try:
                    if len(raw) > delivery.LIMIT:
                        continue
                    event = json.loads(raw)
                    payload = envelope(cfg,event)
                except (TypeError, ValueError, RecursionError):
                    continue
                # Do not log event content or open IDs. No shared ERP user or password.
                try:
                    result = delivery._rpc(path,payload)
                    if result.get('status') != 'accepted':
                        print('个人飞书查询未确认，请核对应用与绑定状态',file=sys.stderr)
                except (ValueError, OSError, RecursionError):
                    print('个人飞书查询服务不可用',file=sys.stderr)
        finally:
            cli.stdin.close()
            if cli.poll() is None:
                cli.terminate()
    return 1


def inbox(data):
    """Runs as a network-isolated ERP worker, never under the bot's system account."""
    import server
    import assistant
    import agent_read
    import audit_log
    import business_query
    import trade
    from contextlib import closing
    cfg = links._config()
    if not cfg or not delivery.enabled() or data != envelope(cfg,data['event']):
        raise ValueError
    event = data['event']
    with closing(server.connect()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        who = links.resolve(db,cfg['app_id'],cfg['tenant_key'],event['sender_id'],event['chat_type'])
        target = links.target(db,who)
        # Never replay a message sent before this binding existed.
        linked = db.execute('SELECT linked_at FROM employee_feishu_links WHERE binding_id=?',
                            (target['binding_id'],)).fetchone()[0]
        if int(event['create_time']) // 1000 <= linked:
            raise ValueError
        text = event['content'].strip()
        agent = 'ads' if re.search('广告|消耗|千川|返点|垫款|余额|花费', text) else 'distribution'
        if text.startswith(('订单','库存','货号','应收','应付','条码','经营')):
            agent = 'distribution'
        if agent == 'ads' and not agent_read.allowed(who, False):
            raise server.ResponseError(403, '当前账号无权查询广告日报')
        result = assistant.local(agent, text, trade.today(), feed=agent_read.allowed(who,False))
        if not result.get('tool'):
            card = _notice('查询方法',assistant.HELP[agent])
        else:
            _, detail = business_query.run(db,who,False,agent,result)
            card = detail['card']
            if not card['rows']:
                card = _notice(card['title'], card.get('note') or '没有匹配记录，请调整条件后再查。')
        event_id = str(uuid.uuid5(uuid.NAMESPACE_OID,cfg['app_id'] + '/' + event['message_id']))
        status = delivery._outbound(db,who,target,event_id,card)
        env = {'PATH_INFO':'feishu/direct', 'erp.info': {'agent':agent,'tool':result.get('tool','help')}}
        audit_log.identify(env,who['name'])
        audit_log.event(db,env,status['status'])
        return {'status':status['status']}


def _notice(title, note):
    return dict(title=title,source='禾序 ERP',query={'offset':0},metrics=[],note='',
                columns=[dict(key='notice',label='说明',type='text')],rows=[{'notice':note}])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    for key in ('relay','inbox','listen'):
        action.add_argument('--'+key,action='store_true')
    options = parser.parse_args()
    try:
        if options.listen:
            return listen()
        raw = sys.stdin.buffer.read(delivery.LIMIT+1)
        if len(raw) > delivery.LIMIT:
            raise ValueError
        value = json.loads(raw)
        response = inbox(value) if options.inbox else dispatch(value)
    except Exception:
        # Fail closed. The caller never receives provider output, secrets or stack traces.
        if options.listen:
            return 1
        response = {'status':'failed'}
    sys.stdout.buffer.write(delivery._bytes(response))
    return 0


if __name__ == '__main__':
    sys.exit(main())
