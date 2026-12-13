"""A model may select one read operation. The ERP alone renders business figures."""
import datetime as dt
import json
import re

import feishu_bot as bot
import llm_provider
import trade
import workbench_mcp as wb

HELP = {
    'ads': '可以查询广告消耗、余额、返点或垫款。例如“昨天的广告消耗是多少？”或“查询 2026-11-30 的返点”。',
    'distribution': '可以查询经营汇总、待认领订单、库存、订单和结算。例如“查询库存 SKU-001”或“应收 客户名称”。',
}


def options(who, demo):
    agents = [k for k in HELP if who['name'] not in wb.AGENTS or who['name']=='agent-'+k]
    models = [dict(id='builtin',label='内置查询',configured=True)]
    if demo:
        models.append(dict(id='mock',label='模拟模型（离线）',configured=True))
    for entry in llm_provider.models():
        if demo or who['role']!='admin':
            entry['configured'] = False
            entry['label'] = entry['label'].split(' · ')[0]
        models.append(entry)
    return dict(agents=agents,models=models,demo=demo)


def local(agent, text, today):
    if re.search('修改|删除|更新|写入|入账|核销|撤销|打款|转账', text):
        return {'answer':'助手仅支持查询，没有执行任何修改。'}
    if agent=='ads':
        explicit = re.findall(r'\d{4}-\d{2}-\d{2}', text)
        if len(explicit)>1 or re.search('上周|本周|季度|过去|最近|近[0-9一二三七]', text):
            return {'answer':'请指定单个查询日。返点按该日期所属的政策周期核算。'}
        if explicit:
            day = trade.date_value(explicit[0], '查询日期')
        elif '上月' in text or '上个月' in text:
            day = (today.replace(day=1)-dt.timedelta(days=1)).isoformat()
        else:
            delta = 2 if '前天' in text else int('昨' in text)
            day = (today-dt.timedelta(days=delta)).isoformat()
        args = dict(date=day)
        if re.search('返点|返利',text):
            return dict(tool='get_rebates',args=args)
        if re.search('垫款|回款|逾期',text):
            return dict(tool='get_advances',args=args)
        if re.search('消耗|余额|花费|花了|可投',text):
            return dict(tool='get_ad_report',args=dict(args,balance_date=day))
    else:
        if '待认领' in text or '未认领' in text:
            return dict(tool='list_pending_claims',args={})
        if re.search('经营|概览|汇总|总览',text):
            return dict(tool='get_overview',args={})
        match = re.search(r'(库存|订单号?|应收|应付|品牌原单)\s*[:：]?\s*([\w.-]{1,128})',text)
        if match:
            cmd, key = match.groups()
            if cmd=='库存' and key.upper()!='SKU':
                return dict(tool='get_stock',args={'sku':key})
            if cmd.startswith('订单'):
                return dict(tool='find_order',args={'order_no':key})
            if cmd in ('应收','应付'):
                return dict(tool='get_settlement',args=dict(side='ar' if cmd=='应收' else 'ap',party=key))
            if cmd=='品牌原单':
                return dict(tool='get_supplier_bills',args=dict(brand=key,as_of=today.isoformat()))
    return {'answer':HELP[agent]}


def plan(data, who, demo, env):
    agent, model, messages = (data.get(k) for k in ('agent','model','messages'))
    choices = options(who,demo)
    if agent not in choices['agents'] or model not in [m['id'] for m in choices['models'] if m['configured']]:
        raise ValueError('该助手或模型未启用')
    if not isinstance(messages,list) or not 1<=len(messages)<=11 or len(messages)%2==0:
        raise ValueError('请发送有效的对话')
    for i,m in enumerate(messages):
        if (not isinstance(m,dict) or m.get('role')!=('assistant' if i%2 else 'user')
                or not isinstance(m.get('content'),str) or not m['content'].strip() or len(m['content'])>4000):
            raise ValueError('对话仅支持每条 1 至 4000 字的文本')
    env['erp.info'] = dict(agent=agent,model=model)
    today = trade.today()
    questions = [m['content'].strip() for m in messages[::2]]
    question = questions[-1]
    allowed = wb.AGENTS['agent-'+agent][1]
    if model in ('builtin','mock'):
        if model=='mock' and len(questions)>1 and re.fullmatch(r'(那)?(前天|昨天|今天|上月|上个月)(呢)?[？?]?',question):
            question += re.sub(r'前天|昨天|今天|上月|上个月|\d{4}-\d{2}-\d{2}', '', questions[-2])
        result = local(agent,question,today)
    else:
        tools = {k:[wb.CATALOG[k][0],wb.CATALOG[k][3]] for k in sorted(allowed)}
        system = (wb.AGENTS['agent-'+agent][2]+' 北京日期 '+today.isoformat()+
                  '。仅输出一个 JSON 对象 {"tool":"工具名","args":{参数}}。日期格式 YYYY-MM-DD，offset 可省略。'
                  '参数不足或不支持时返回 {"answer":"简短说明或追问"}。禁止编造业务数据或声称执行修改。'
                  '工具清单 '+json.dumps(tools,ensure_ascii=False))
        output = llm_provider.complete(model,[dict(role='system',content=system),
            dict(role='user',content=json.dumps(dict(历史提问=questions[:-1],本次提问=question),ensure_ascii=False))])
        try:
            result = json.loads(output.removeprefix('```json').removesuffix('```').strip())
        except (ValueError,RecursionError):
            raise ValueError('模型没有返回可验证的查询，请换个问法') from None
    if not isinstance(result,dict):
        raise ValueError('查询格式不正确')
    if set(result)=={'answer'} and isinstance(result['answer'],str) and result['answer'].strip():
        return None, result['answer'][:1200]
    tool = result.get('tool')
    if not isinstance(tool,str) or tool not in allowed or wb.CATALOG[tool][1]!='GET':
        raise ValueError('助手不能跨业务查询或执行写入')
    env['erp.info']['tool']=tool
    return tool, result.get('args',{})


def render(db, tool, args, detail):
    if not tool:
        return args
    result = wb.read_tool(db,tool,args)
    if tool in ('get_ad_report','get_rebates','get_advances'):
        detail['date'] = result['date']
    amount = bot.amount
    rows = result.get('rows',[])
    if tool=='get_overview':
        return bot.report_text('经营汇总',result)
    if tool=='list_pending_claims':
        return bot.report_text('待认领',result)
    if tool in ('find_order','get_stock'):
        cmd = '订单 '+args['order_no'] if tool=='find_order' else '库存 '+args['sku']
        return bot.answer(cmd,lambda *_:result)
    if tool=='get_ad_report':
        totals = result['totals']
        lines = [f"{result['date']} 广告日报",f"当日消耗 {amount(totals['spend'])} · 当月累计 {amount(totals['month_spend'])}",
                 f"截至 {result['balance_date']} 钱包余额 {amount(totals['balance'])}"]
        rows = result['clients']
        if not rows:
            return result['date']+' 暂无广告账户记录。'
        detail.update(balance_date=result['balance_date'],
            metrics=[['当日消耗',amount(totals['spend'])],['当月累计',amount(totals['month_spend'])],
                     ['钱包余额',amount(totals['balance'])]],
            clients=[dict(name=r['client'],state=r['status'],spend=amount(r['spend']),
                          balance=amount(r['balance']),as_of=r['balance_date']) for r in rows[:6]],
            count=len(rows))
        for r in rows[:6]:
            lines.append(f"{r['client']} · 消耗 {amount(r['spend'])} · 余额 {amount(r['balance'])} · {r['status']}")
    elif tool=='get_dispatch_review':
        return f"订单行 {args['order_id']} · 售后 {len(result['refunds'])} 条 · 核销 {len(result['payments'])} 条。请在订单页复核。"
    else:
        lines = [wb.CATALOG[tool][0].split('，')[0]+' '+str(args.get('date',args.get('as_of','')))]
        if not rows:
            return lines[0]+' 暂无匹配记录。'
        for r in rows[:6]:
            if tool=='get_rebates':
                lines.append(f"{r['client']} · {r['period']} · 预估 {amount(r['estimated'])} · 实结 {amount(r['actual'])} · {r['decision']}")
            elif tool=='get_advances':
                lines.append(f"{r['client']} · 未回款 {amount(r['remaining'])} · 到期 {r['due']} · 逾期 {r['overdue']} 天")
            elif tool=='get_settlement':
                lines.append(f"{r['party']} · {'应收' if args['side']=='ar' else '应付'}余额 {amount(r['balance'])}")
            elif tool=='get_supplier_bills':
                lines.append(f"{r['brand']} · {r['bill']} · {r['kind']}")
    if len(rows)>6 or result.get('next_offset') is not None:
        lines.append('仅展示前 6 条，更多记录请查看明细。')
    return '\n'.join(lines)[:3900]
