"""A model may select one read operation. The ERP alone renders business figures."""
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
    if not who or who['role'] != 'admin':
        return False
    if 'ad_scoped' in who.keys() and who['ad_scoped']:
        return False
    return secure_transport(environ)


def options(who, demo, environ=None):
    agents = [k for k in HELP if who['name'] not in wb.AGENTS or who['name'] == 'agent-' + k]
    allowed = byok_allowed(who, demo, environ)
    models = [dict(id='builtin', label='内置查询', configured=True)]
    if demo:
        models.append(dict(id='mock', label='模拟模型（离线）', configured=True))
    for entry in llm_provider.models():
        entry['configured'] = allowed
        models.append(entry)
    return dict(agents=agents, models=models, demo=demo, byok=allowed)


def local(agent, text, today):
    if re.search('修改|删除|更新|写入|入账|核销|撤销|打款|转账', text):
        return {'answer': '助手仅支持查询，没有执行任何修改。'}
    if agent == 'ads':
        explicit = re.findall(r'\d{4}-\d{2}-\d{2}', text)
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
        if '待认领' in text or '未认领' in text:
            return dict(tool='list_pending_claims', args={})
        if re.search('经营|概览|汇总|总览', text):
            return dict(tool='get_overview', args={})
        match = re.search(r'(库存|订单号?|应收|应付|品牌原单)\s*[:：]?\s*([\w.-]{1,128})', text)
        if match:
            cmd, key = match.groups()
            if cmd == '库存' and key.upper() != 'SKU':
                return dict(tool='get_stock', args={'sku': key})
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
        if model == 'mock' and len(questions) > 1 and re.fullmatch(r'(那)?(前天|昨天|今天|上月|上个月)(呢)?[？?]?', question):
            question += re.sub(r'前天|昨天|今天|上月|上个月|\d{4}-\d{2}-\d{2}', '', questions[-2])
        result = local(agent, question, today)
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


def stock_answer(snapshot, args):
    if not isinstance(snapshot, dict) or snapshot.get("kind") != "inventory":
        return "库存快照无效，无法查询。"
    if not isinstance(args, dict) or set(args) != {"sku"} or not isinstance(args["sku"], str):
        return "参数无效：仅允许提供非空字符串 sku。"
    raw_q = args["sku"]
    if len(raw_q) > 128 or any(ord(c) < 32 or ord(c) == 127 for c in raw_q):
        return "参数无效：sku 长度不能超过128且禁止包含控制字符。"
    q = raw_q.strip()
    if not q:
        return "参数无效：sku 不能为空。"
    end = str(snapshot.get("end") or "")
    try:
        end_dt = dt.datetime.strptime(end, "%Y-%m-%d %H:%M:%S").replace(tzinfo=dt.timezone(dt.timedelta(hours=8)))
        stale = (dt.datetime.now(dt.timezone(dt.timedelta(hours=8))) - end_dt).total_seconds() > 14400
    except ValueError:
        stale = True
    rows = snapshot.get("rows") or []
    hits = [r for r in rows if any(r.get(k) is not None and str(r.get(k)).strip() == q for k in ("skuBarcode", "skuId", "goodsNo"))]
    if not hits and any("\u4e00" <= c <= "\u9fff" for c in q):
        hits = [r for r in rows if q in str(r.get("goodsName") or "")]
    if not hits:
        tip = "（提示：快照已超过4小时，数据可能滞后）" if stale else ""
        return f"吉客云库存同步至（北京）{end}{tip}\n未找到与“{q}”匹配的库存记录。"
    def fmt_qty(v):
        if v is None or v == "" or isinstance(v, bool):
            return "未知", False
        try:
            n = float(v)
            return str(v), n < 0
        except (TypeError, ValueError):
            return str(v), False
    lines = [f"吉客云库存同步至（北京）{end}" + ("（提示：已超过4小时，数据可能滞后）" if stale else "")]
    for r in hits[:5]:
        name = str(r.get("goodsName") or "未知商品").strip()
        short_name = name[:18] + "…" if len(name) > 18 else name
        barcode = str(r.get("skuBarcode") or "无")
        wh = str(r.get("warehouseName") or r.get("warehouseCode") or "未知仓库")
        unit = str(r.get("unitName") or "")
        cur_s, cur_neg = fmt_qty(r.get("currentQuantity"))
        use_s, use_neg = fmt_qty(r.get("useQuantity"))
        flags = (["测试仓"] if "测试" in wh else []) + (["负数库存异常"] if (cur_neg or use_neg) else [])
        flag_txt = f" [{'、'.join(flags)}]" if flags else ""
        cur_txt = cur_s if cur_s == "未知" else f"{cur_s}{unit}"
        use_txt = use_s if use_s == "未知" else f"{use_s}{unit}"
        lines.append(f"- {short_name} | 条码 {barcode} | 仓库 {wh} | 当前库存 {cur_txt} | 正品可用 {use_txt}{flag_txt}")
    if len(hits) > 5:
        lines.append(f"共匹配{len(hits)}条，仅显示前5条，请前往库存页查看完整结果。")
    return "\n".join(lines)


def render(db, tool, args, detail):
    if not tool:
        return args
    result = wb.read_tool(db, tool, args)
    if tool in ('get_ad_report', 'get_rebates', 'get_advances'):
        detail['date'] = result['date']
    amount = bot.amount
    rows = result.get('rows', [])
    if tool == 'get_overview':
        return bot.report_text('经营汇总', result)
    if tool == 'list_pending_claims':
        return bot.report_text('待认领', result)
    if tool in ('find_order', 'get_stock'):
        cmd = '订单 ' + args['order_no'] if tool == 'find_order' else '库存 ' + args['sku']
        return bot.answer(cmd, lambda *_: result)
    if tool == 'get_ad_report':
        totals = result['totals']
        lines = [f"{result['date']} 广告日报", f"当日消耗 {amount(totals['spend'])} · 当月累计 {amount(totals['month_spend'])}",
                 f"截至 {result['balance_date']} 钱包余额 {amount(totals['balance'])}"]
        rows = result['clients']
        if not rows:
            return result['date'] + ' 暂无广告账户记录。'
        detail.update(balance_date=result['balance_date'],
                      metrics=[['当日消耗', amount(totals['spend'])], ['当月累计', amount(totals['month_spend'])],
                               ['钱包余额', amount(totals['balance'])]],
                      clients=[dict(name=r['client'], state=r['status'], spend=amount(r['spend']),
                                    balance=amount(r['balance']), as_of=r['balance_date']) for r in rows[:6]],
                      count=len(rows))
        for r in rows[:6]:
            lines.append(f"{r['client']} · 消耗 {amount(r['spend'])} · 余额 {amount(r['balance'])} · {r['status']}")
    elif tool == 'get_dispatch_review':
        return f"订单行 {args['order_id']} · 售后 {len(result['refunds'])} 条 · 核销 {len(result['payments'])} 条。请在订单页复核。"
    else:
        lines = [wb.CATALOG[tool][0].split('，')[0] + ' ' + str(args.get('date', args.get('as_of', '')))]
        if not rows:
            return lines[0] + ' 暂无匹配记录。'
        for r in rows[:6]:
            if tool == 'get_rebates':
                lines.append(f"{r['client']} · {r['period']} · 预估 {amount(r['estimated'])} · 实结 {amount(r['actual'])} · {r['decision']}")
            elif tool == 'get_advances':
                lines.append(f"{r['client']} · 未回款 {amount(r['remaining'])} · 到期 {r['due']} · 逾期 {r['overdue']} 天")
            elif tool == 'get_settlement':
                lines.append(f"{r['party']} · {'应收' if args['side'] == 'ar' else '应付'}余额 {amount(r['balance'])}")
            elif tool == 'get_supplier_bills':
                lines.append(f"{r['brand']} · {r['bill']} · {r['kind']}")
    if len(rows) > 6 or result.get('next_offset') is not None:
        lines.append('仅展示前 6 条，更多记录请查看明细。')
    return '\n'.join(lines)[:3900]
