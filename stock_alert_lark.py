"""Lark CLI adapter for the dedicated inventory bot. Never log CLI responses."""
import json
import os
import re
import subprocess


PROFILE = 'km-stock'
MAX_PAGES = 10


def _require_id(value, pattern, label):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError(f'飞书{label}格式错误')


def _check_chat_id(chat_id):
    _require_id(chat_id, r'oc_[a-zA-Z0-9]{32}', '群 ID')


def _cli(step, *args, payload=''):
    # No inherited ERP secrets, proxy overrides, CLI auth or alternate profile directories.
    env = {k: os.environ[k] for k in ('PATH', 'HOME', 'LANG') if k in os.environ}
    env.update(LARKSUITE_CLI_NO_UPDATE_NOTIFIER='1', LARKSUITE_CLI_NO_SKILLS_NOTIFIER='1')
    try:
        result = subprocess.run(
            ['lark-cli', '--profile', PROFILE, *args], input=payload, encoding='utf-8',
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, timeout=20,
        )
    except subprocess.TimeoutExpired:
        raise ValueError(f'飞书{step}超时，请先核实结果') from None
    except FileNotFoundError:
        raise ValueError('找不到飞书 CLI，请检查安装和运行路径') from None
    except (OSError, ValueError):
        raise ValueError(f'飞书{step}执行异常') from None
    if result.returncode != 0:
        raise ValueError(f'飞书{step}失败，请检查配置和权限')
    try:
        reply = json.loads(result.stdout)
    except (ValueError, TypeError, RecursionError):
        raise ValueError(f'飞书{step}返回格式异常') from None
    if not isinstance(reply, dict) or reply.get('error') is not None:
        raise ValueError(f'飞书{step}返回异常')
    return reply


def _data(reply, *, dry_run=False):
    data = reply.get('data')
    if (reply.get('ok') is not True or reply.get('dry_run', False) is not dry_run
            or reply.get('identity', 'bot') != 'bot' or not isinstance(data, dict)):
        raise ValueError('飞书未返回有效的机器人执行结果')
    return data


def preflight(app_id, chat_id):
    """Verify the pinned bot and its membership of an active internal group."""
    _require_id(app_id, r'cli_[a-zA-Z0-9]{8,64}', '应用 ID')
    _check_chat_id(chat_id)
    # whoami returns top-level fields, unlike im shortcuts' {ok, data} envelope.
    who = _cli('身份核验', 'whoami', '--as', 'bot', '--json')
    if (who.get('profile') != PROFILE or who.get('appId') != app_id or who.get('brand') != 'feishu'
            or who.get('identity') != 'bot' or who.get('available') is not True
            or who.get('ok', True) is not True):
        raise ValueError('飞书机器人身份或应用配置不符')

    seen = set()
    cursor = []
    for _ in range(MAX_PAGES):
        page = _data(_cli('群核验', 'im', '+chat-list', '--as', 'bot',
                          '--page-size', '100', '--format', 'json', *cursor))
        chats = page.get('chats')
        if not isinstance(chats, list) or not all(isinstance(c, dict) for c in chats):
            raise ValueError('飞书群列表格式异常')
        matches = [c for c in chats if c.get('chat_id') == chat_id]
        if matches:
            if (len(matches) != 1 or matches[0].get('external') is not False
                    or matches[0].get('chat_status') != 'normal'):
                raise ValueError('飞书目标群未确认是正常内部群')
            return
        if page.get('has_more') is False:
            raise ValueError('飞书机器人未加入指定群，请核对群 ID')
        token = page.get('page_token')
        if (page.get('has_more') is not True or not isinstance(token, str) or not token
                or len(token) > 4096 or not token.isprintable() or token in seen):
            raise ValueError('飞书群列表分页异常')
        seen.add(token)
        cursor = ['--page-token', token]
    raise ValueError('飞书群列表超出核验页数上限')


def _preview_matches(data, body):
    calls = data.get('api')
    if not isinstance(calls, list) or len(calls) != 1 or not isinstance(calls[0], dict):
        return False
    call = calls[0]
    return (call.get('method') == 'POST' and call.get('url') == '/open-apis/im/v1/messages'
            and call.get('params') == {'receive_id_type': 'chat_id'} and call.get('body') == body)


def send_card(chat_id, card, event_id, *, dry_run=False):
    """Send once after preflight. A verified dry run returns None, never a message ID."""
    _check_chat_id(chat_id)
    _require_id(event_id, r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,49}', '事件 ID')
    if not isinstance(dry_run, bool) or not isinstance(card, dict) or not card:
        raise ValueError('飞书卡片或预览参数无效')
    try:
        payload = json.dumps(card, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
        body = {'receive_id': chat_id, 'msg_type': 'interactive', 'content': payload, 'uuid': event_id}
        size = len(json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
    except (ValueError, TypeError, RecursionError):
        raise ValueError('飞书卡片无法编码') from None
    if size > 30 * 1024:
        raise ValueError('飞书卡片超过消息大小限制')
    args = ['im', '+messages-send', '--as', 'bot', '--chat-id', chat_id, '--msg-type', 'interactive',
            '--content', '-', '--idempotency-key', event_id, '--json']
    if dry_run:
        args.append('--dry-run')
    result = _cli('卡片预览' if dry_run else '卡片发送', *args, payload=payload)
    data = _data(result, dry_run=dry_run)
    if dry_run:
        if not _preview_matches(data, body):
            raise ValueError('飞书预览与发送请求不符')
        return None
    if data.get('chat_id') != chat_id:
        raise ValueError('飞书回执群 ID 不符，请先核实结果')
    message_id = data.get('message_id')
    _require_id(message_id, r'om_[a-zA-Z0-9_-]{1,128}', '回执消息 ID')
    return message_id
