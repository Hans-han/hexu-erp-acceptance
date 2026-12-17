"""ERP-owned query results with optional, explicitly requested model commentary."""
import datetime as dt
import ipaddress
import json
import os
import re
import socket

import feishu_bot as bot
import llm_provider
import trade
import workbench_mcp as wb
from assistant_analysis import summarize

HELP = {
    'ads': '可以查询广告消耗、余额、返点或垫款。例如“昨天的广告消耗是多少？”或“查询 2026-11-30 的返点”。',
    'distribution': '可以查询经营汇总、待认领订单、库存、订单和结算。例如“查询库存 SKU-001”或“应收 客户名称”。',
}
def _contains_secret(obj, secret, depth=0):
    if depth > 20:
        raise ValueError('模型返回内容层级过深，请重试')
    if isinstance(obj, str):
        obj.encode('utf-8')
        return secret is not None and secret in obj
    if isinstance(obj, dict):
        return any(
            not isinstance(k, str) or _contains_secret(k, secret, depth + 1)
            or _contains_secret(v, secret, depth + 1)
            for k, v in obj.items()
        )
    if isinstance(obj, list):
        return any(_contains_secret(v, secret, depth + 1) for v in obj)
    return False


_FORWARDED_HEADERS = (
    'HTTP_FORWARDED',
    'HTTP_X_FORWARDED_FOR',
    'HTTP_X_FORWARDED_HOST',
    'HTTP_X_REAL_IP',
    'HTTP_X_FORWARDED_PROTO',
)


def secure_transport(environ):
    if not environ:
        return False
    if environ.get('wsgi.url_scheme', '').lower() == 'https' or environ.get('HTTPS', '').lower() == 'on':
        return True
    peer = environ.get('REMOTE_ADDR', '')
    proxy = os.getenv('ERP_TRUSTED_PROXY', '')
    proto = environ.get('HTTP_X_FORWARDED_PROTO', '')
    if proxy and peer and proto:
        try:
            addresses = {ipaddress.ip_address(info[4][0]) for info in socket.getaddrinfo(
                proxy, None, type=socket.SOCK_STREAM)}
            if ipaddress.ip_address(peer) in addresses:
                return proto.rsplit(',', 1)[-1].strip().lower() == 'https'
        except (OSError, ValueError):
            pass
    if peer in ('127.0.0.1', '::1'):
        host = environ.get('HTTP_HOST', '')
        local_host = re.fullmatch(r'(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]+)?', host, re.I)
        if local_host and not any(environ.get(h) for h in _FORWARDED_HEADERS):
            return True
    return False


def byok_allowed(who, demo, environ=None):
    if demo or os.getenv('ERP_ASSISTANT_BYOK', '0') != '1':
        return False
    if (not who or 'name' not in who.keys() or not who['name']
            or who['role'] not in ('admin', 'viewer', 'operations', 'editor', 'finance')
            or ('ad_scoped' in who.keys() and who['ad_scoped'])):
        return False
    name = who['name']
    if name in wb.AGENTS or any(name == os.getenv(k, '').strip() for k in
                                ('ERP_AI_READER', 'ERP_FEISHU_ERP_USER', 'ERP_MCP_USER')):
        return False
    try:
        machines = json.loads(os.getenv('ERP_MCP_USERS') or '{}')
    except (ValueError, RecursionError):
        return False
    if not isinstance(machines, dict) or name in machines:
        return False
    reader = os.getenv('ERP_ASSISTANT_READER','').strip()
    if (who['role'] != 'admin' and os.getenv('ERP_EMPLOYEE_BYOK') != '1'
            and not (who['role'] == 'viewer' and name == reader == os.getenv('ERP_AGENT_READER'))):
        return False
    return secure_transport(environ)


def _enabled_provider(provider):
    setting = os.getenv('ERP_EMPLOYEE_PROVIDERS')
    return setting is None or provider in {p.strip() for p in setting.split(',')}


def options(who, demo, environ=None):
    agents = [k for k in HELP if who['name'] not in wb.AGENTS or who['name'] == 'agent-' + k]
    allowed = byok_allowed(who, demo, environ)
    models = [dict(id='builtin', label='内置查询', configured=True)]
    if demo:
        models.append(dict(id='mock', label='模拟模型（离线）', configured=True))
    for entry in llm_provider.models():
        if not _enabled_provider(entry['id']):
            continue
        if ((os.getenv('ERP_LLM_SOCKET') or os.getenv('ERP_EMPLOYEE_BYOK') == '1')
                and entry['id'] not in ('deepseek','openai')):
            continue
        entry['configured'] = allowed
        models.append(entry)
    import agent_read
    tools = {a: sorted(wb.AGENTS['agent-' + a][1]) for a in agents}
    return dict(agents=agents, models=models, demo=demo, byok=allowed, queries=tools, card_version=1,
                analysis=allowed and os.getenv('ERP_EMPLOYEE_BYOK') == '1',
                ad_range='ads' in agents and agent_read.allowed(who, demo))


def validate_analysis(data, who, demo, env):
    """Validate the paid analysis request before reading a card or logging any input."""
    import business_query
    if os.getenv('ERP_EMPLOYEE_BYOK') != '1' or not byok_allowed(who, demo, env):
        raise ValueError('当前环境或账号未开通云端表格分析')
    fields = {'agent', 'model', 'model_id', 'api_key', 'query', 'messages',
              'confirm_self_pay', 'confirm_analysis'}
    if not isinstance(data, dict) or data.keys() - {'_actor'} != fields:
        raise ValueError('请从当前查询结果发起分析，不能上传表格或附加字段')
    if data['confirm_self_pay'] is not True or data['confirm_analysis'] is not True:
        raise ValueError('请确认自付模型费用，并允许发送本次问题与本页脱敏数据')
    if data['model'] not in ('deepseek', 'openai') or not _enabled_provider(data['model']):
        raise ValueError('请选择已支持的表格分析服务商')
    key, messages = data['api_key'], data['messages']
    llm_provider.validate_credentials(data['model'], data['model_id'], key)
    if (not isinstance(messages, list) or len(messages) != 1 or not isinstance(messages[0], dict)
            or messages[0].keys() != {'role', 'content'} or messages[0]['role'] != 'user'
            or not isinstance(messages[0]['content'], str)
            or not messages[0]['content'].strip() or len(messages[0]['content']) > 4000
            or llm_provider._CTRL_RE.search(messages[0]['content'])):
        raise ValueError('仅接受一条不超过 4000 字的分析问题')
    try:
        if _contains_secret([messages, data['query']], key):
            raise ValueError('提问和查询条件不能包含 API Key')
    except UnicodeEncodeError:
        raise ValueError('输入文本包含无效字符') from None
    tool, _, _ = business_query.validate(who, data['agent'], data['query'])
    env['erp.info'] = dict(agent=data['agent'], provider=data['model'], tool=tool, analysis=True)


def analyze(data, who, demo, env, detail):
    """Caller supplies a fresh business_query result after validating its receipt."""
    validate_analysis(data, who, demo, env)
    return summarize(data, detail['card'])


def local(agent, text, today, *, feed=False):
    if re.search('修改|删除|更新|写入|入账|核销|撤销|打款|转账', text):
        return {'answer': '助手仅支持查询，没有执行任何修改。'}
    if agent == 'ads':
        explicit = re.findall(r'\d{4}-\d{2}-\d{2}', text)
        if feed and re.search('消耗|余额|花费|花了|可投', text) and not re.search('返点|返利|垫款|回款|逾期', text):
            if len(explicit)>2 or re.search('上周|本周|季度|上月|上个月', text):
                return {'answer': '请用两个具体日期查询消耗，最多连续 31 天。'}
            span = re.search(r'(?:近|过去)\s*(\d{1,3}|七)\s*[天日]', text)
            if explicit:
                end = dt.date.fromisoformat(trade.date_value(explicit[-1], '截止日期'))
            else:
                end = today - dt.timedelta(days=2 if '前天' in text else int('昨' in text or bool(span)))
            args = dict(date=end.isoformat(), balance_date=end.isoformat())
            if len(explicit)==2:
                args['start'] = explicit[0]
            elif span:
                n = 7 if span[1]=='七' else int(span[1])
                if not 1 <= n <= 31 or end.toordinal() < n:
                    return {'answer': '请选择 1 至 31 天。'}
                args['start'] = (end - dt.timedelta(days=n-1)).isoformat()
            match = re.search(r'(?:账户|账号|客户)\s*[:：]?\s*([^，,\s？?]+)',text)
            if match:
                keyword = re.sub('(?:的)?(?:广告|千川|全域|竞价)?(?:消耗|花费|余额).*$','',match[1])
                if keyword:
                    args['q'] = keyword
            return dict(tool='get_ad_report', args=args)
        if len(explicit) > 1 or re.search('上周|本周|季度|过去|最近|近[0-9一二三七]', text):
            return {'answer': '请指定单个查询日。返点按该日期所属的政策周期核算。'}
        if explicit:
            day = trade.date_value(explicit[0], '查询日期')
        elif '上月' in text or '上个月' in text:
            day = (today.replace(day=1) - dt.timedelta(days=1)).isoformat()
        else:
            delta = 2 if '前天' in text else int('昨' in text)
            day = (today - dt.timedelta(days=delta)).isoformat()
        args = dict(date=day)
        if re.search('返点|返利', text):
            return dict(tool='get_rebates', args=args)
        if re.search('垫款|回款|逾期', text):
            return dict(tool='get_advances', args=args)
        if re.search('消耗|余额|花费|花了|可投', text):
            return dict(tool='get_ad_report', args=dict(args, balance_date=day))
    else:
        review = re.search(r'(?:误发复核|发货复核)\s*[:：]?\s*([0-9]{1,16})', text)
        if review:
            return dict(tool='get_dispatch_review', args={'order_id':int(review[1])})
        if '待认领' in text or '未认领' in text:
            return dict(tool='list_pending_claims', args={})
        if re.search('经营|概览|汇总|总览', text):
            return dict(tool='get_overview', args={})
        stock = re.search(r'(?:库存\s*(?:条码|货号)?|条码|货号)\s*[:：]?\s*([^\s，,？?]+)', text)
        if stock:
            code = re.sub(r'(?:还有多少|有多少|还剩多少|剩多少|是多少|多少)(?:件|个|箱)?$', '', stock[1])
            if code and code.upper() != 'SKU':
                return dict(tool='get_stock', args={'sku':code})
        match = re.search(r'(订单号?|应收|应付|品牌原单)\s*[:：]?\s*([\w.-]{1,128})', text)
        if match:
            cmd, key = match.groups()
            if cmd.startswith('订单'):
                return dict(tool='find_order', args={'order_no': key})
            if cmd in ('应收', '应付'):
                return dict(tool='get_settlement', args=dict(side='ar' if cmd == '应收' else 'ap', party=key))
            if cmd == '品牌原单':
                return dict(tool='get_supplier_bills', args=dict(brand=key, as_of=today.isoformat()))
    return {'answer': HELP[agent]}


def plan(data, who, demo, env):
    if not isinstance(data, dict):
        raise ValueError('请求格式无效')
    agent, model, messages = (data.get(k) for k in ('agent', 'model', 'messages'))
    choices = options(who, demo, env)
    if agent not in choices['agents'] or model not in [m['id'] for m in choices['models'] if m['configured']]:
        raise ValueError('该助手或模型未启用')
    supplied = set(data.keys()) - {'_actor'}
    api_key = None
    model_id = None
    if model in ('builtin', 'mock'):
        if supplied != {'agent', 'model', 'messages'}:
            raise ValueError('内置或模拟模式不接受额外字段或密钥')
    else:
        if not choices['byok']:
            raise ValueError('当前环境或账号未启用自带密钥模式')
        if supplied != {'agent', 'model', 'messages', 'model_id', 'api_key', 'confirm_self_pay'}:
            raise ValueError('请求参数无效或包含不支持的字段')
        if data.get('confirm_self_pay') is not True:
            raise ValueError('请先确认使用自己的 Key 并由该 Key 对应账户承担费用')
        model_id = data.get('model_id')
        api_key = data.get('api_key')
        llm_provider.validate_credentials(model, model_id, api_key)
    if not isinstance(messages, list) or not 1 <= len(messages) <= 11 or len(messages) % 2 == 0:
        raise ValueError('请发送有效的对话')
    for i, m in enumerate(messages):
        if (not isinstance(m, dict) or set(m) != {'role', 'content'}
                or m.get('role') != ('assistant' if i % 2 else 'user')
                or not isinstance(m.get('content'), str) or not m['content'].strip()
                or len(m['content']) > 4000 or llm_provider._CTRL_RE.search(m['content'])):
            raise ValueError('对话仅支持每条 1 至 4000 字的文本')
        if api_key is not None and api_key in m['content']:
            raise ValueError('请勿在提问内容中包含 API Key')
    env['erp.info'] = dict(agent=agent, provider=model)
    today = trade.today()
    questions = [m['content'].strip() for m in messages[::2]]
    question = questions[-1]
    allowed = wb.AGENTS['agent-' + agent][1]
    if model in ('builtin', 'mock'):
        if len(questions) > 1 and re.fullmatch(r'(那)?(前天|昨天|今天|上月|上个月)(呢)?[？?]?', question):
            question += re.sub(r'前天|昨天|今天|上月|上个月|\d{4}-\d{2}-\d{2}', '', questions[-2])
        import agent_read
        result = local(agent, question, today, feed=agent_read.allowed(who,demo))
    else:
        tools = {k: [wb.CATALOG[k][0], wb.CATALOG[k][3]] for k in sorted(allowed)}
        system = (wb.AGENTS['agent-' + agent][2] + ' 北京日期 ' + today.isoformat() +
                  '。仅输出一个 JSON 对象 {"tool":"工具名","args":{参数}}。日期格式 YYYY-MM-DD，offset 可省略。'
                  '参数不足或不支持时返回 {"answer":"简短说明或追问"}。禁止编造业务数据或声称执行修改。'
                  '工具清单 ' + json.dumps(tools, ensure_ascii=False))
        output = llm_provider.complete(
            model, model_id, api_key,
            [dict(role='system', content=system),
             dict(role='user', content=json.dumps(dict(历史提问=questions[:-1], 本次提问=question), ensure_ascii=False))])
        try:
            result = json.loads(output.removeprefix('```json').removesuffix('```').strip())
        except (ValueError, RecursionError):
            raise ValueError('模型没有返回可验证的查询，请换个问法') from None
    if not isinstance(result, dict):
        raise ValueError('查询格式不正确')
    try:
        if _contains_secret(result, api_key):
            raise ValueError('模型返回内容异常，请重试')
    except UnicodeEncodeError:
        raise ValueError('模型返回内容包含无效字符，请重试') from None
    if set(result) == {'answer'} and isinstance(result['answer'], str) and result['answer'].strip():
        env['erp.info']['tool'] = 'none'
        return None, result['answer'][:1200]
    if not set(result) <= {'tool', 'args'}:
        raise ValueError('查询格式不正确')
    tool = result.get('tool')
    if not isinstance(tool, str) or tool not in allowed or wb.CATALOG[tool][1] != 'GET':
        raise ValueError('助手不能跨业务查询或执行写入')
    tool_args = result.get('args', {})
    if not isinstance(tool_args, dict):
        raise ValueError('查询参数格式不正确')
    env['erp.info']['tool'] = tool
    return tool, tool_args


def render(db, tool, args, detail, *, offset=0):
    if not tool:
        return args
    import query_cards
    if tool in ('find_order', 'list_pending_claims', 'get_supplier_bills'):
        wb.validate_args(wb.CATALOG[tool][3], args)
        if 'offset' in args and offset and offset != args['offset']:
            raise ValueError('分页参数不一致')
        offset = offset or args.get('offset', 0)
        if offset > 10_000_000:
            raise ValueError('分页位置无效')
        args = dict(args, offset=offset)
        if tool == 'find_order':
            result = trade.api(db, 'GET', '/orders', {}, dict(args, limit=query_cards.PAGE_SIZE))
        else:
            result = wb.read_tool(db, tool, args)
        if len(result['rows']) > query_cards.PAGE_SIZE:
            result = dict(result, rows=result['rows'][:query_cards.PAGE_SIZE],
                          next_offset=offset + query_cards.PAGE_SIZE)
    else:
        result = wb.read_tool(db, tool, args)
    detail['card'] = query_cards.build(tool, args, result, offset)
    if tool in ('get_ad_report', 'get_rebates', 'get_advances'):
        detail['date'] = result['date']
    amount = bot.amount
    card = detail['card']
    rows = card['rows']
    if tool == 'get_overview':
        return bot.report_text('经营汇总', result)
    if tool == 'list_pending_claims':
        return bot.report_text('待认领', result)
    if tool in ('find_order', 'get_stock'):
        cmd = '订单 ' + args['order_no'] if tool == 'find_order' else '库存 ' + args['sku']
        return bot.answer(cmd, lambda *_: dict(rows=rows, next_offset=offset+len(rows) if card['has_more'] else None))
    if tool == 'get_ad_report':
        totals = result['totals']
        lines = [f"{result['date']} 广告日报", f"当日消耗 {amount(totals['spend'])} · 当月累计 {amount(totals['month_spend'])}",
                 f"截至 {result['balance_date']} 钱包余额 {amount(totals['balance'])}"]
        if not rows:
            return result['date'] + ' 暂无广告账户记录。'
        detail.update(balance_date=result['balance_date'],
                      metrics=[['当日消耗', amount(totals['spend'])], ['当月累计', amount(totals['month_spend'])],
                               ['钱包余额', amount(totals['balance'])]],
                      clients=[dict(name=r['client'], state=r['status'], spend=amount(r['spend']),
                                    balance=amount(r['balance']), as_of=r['balance_date']) for r in rows],
                      count=card["total"])
        for r in rows:
            lines.append(f"{r['client']} · 消耗 {amount(r['spend'])} · 余额 {amount(r['balance'])} · {r['status']}")
    elif tool == 'get_dispatch_review':
        return f"订单行 {args['order_id']} · 售后 {len(result['refunds'])} 条 · 核销 {len(result['payments'])} 条。请在订单页复核。"
    else:
        lines = [wb.CATALOG[tool][0].split('，')[0] + ' ' + str(args.get('date', args.get('as_of', '')))]
        if not rows:
            return lines[0] + ' 暂无匹配记录。'
        for r in rows:
            if tool == 'get_rebates':
                lines.append(f"{r['client']} · {r['period']} · 预估 {amount(r['estimated'])} · 实结 {amount(r['actual'])} · {r['decision']}")
            elif tool == 'get_advances':
                lines.append(f"{r['client']} · 未回款 {amount(r['remaining'])} · 到期 {r['due']} · 逾期 {r['overdue']} 天")
            elif tool == 'get_settlement':
                lines.append(f"{r['party']} · {'应收' if args['side'] == 'ar' else '应付'}余额 {amount(r['balance'])}")
            elif tool == 'get_supplier_bills':
                lines.append(f"{r['brand']} · {r['bill']} · {r['kind']}")
    if card['has_more']:
        lines.append('还有更多记录，请翻页查看。')
    return '\n'.join(lines)[:3900]
