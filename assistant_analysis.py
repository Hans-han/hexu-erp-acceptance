"""Bounded data egress for one server-generated ERP card. No tools or DB access."""
from datetime import date
import json
import re

import llm_provider
from query_cards import PAGE_SIZE


# Both the labels and the permitted fields belong to the ERP, never to the model
# or the upstream API. Free text, identifiers, totals outside this page, and raw
# query parameters must stay on the server. Amounts in this map are integer fen.
_SUBJECT = {
    'get_ad_report': '广告消耗。全域和竞价分别看，不相加。缺报不能按零算。',
    'get_rebates': '返点核算。预估和实结分开看，未实结不等于零。',
    'get_advances': '垫款回款。广告消耗不是垫款依据。',
    'get_overview': '分销团次。留意缺少零售价的订单行。',
    'get_stock': '库存。区分分仓可用和现存，单位不同不可合计，不能据此断言实物短缺。',
    'find_order': '订单明细。销售、分摊后和终端金额分别看，不相加，均非收款凭证。',
    'get_settlement': '往来结算余额。',
    'list_pending_claims': '待认领订单。',
    'get_supplier_bills': '品牌原单。',
    'get_dispatch_review': '订单与售后复核。不同类型记录不可相加。',
}
_CENTS = dict(
    spend='当日消耗', month_spend='当月累计', average='近七日日均', balance='余额',
    cost_cents='全域消耗', bid_cents='竞价消耗', estimated='预估返点', actual='实结返点',
    base='计提基数', difference='实预差额', amount='金额', paid='已结金额',
    remaining='未回款', sales='净销售额', net_sales_cents='净销售额', ar_cents='应收',
    ap_cents='应付', sale_cents='商品销售金额', allocated_cents='分摊后金额',
    amount_cents='终端销售金额', total='总金额', unpaid='原单未付',
)
_COUNTS = dict(
    days_left='预计可投天数', reported_days='已报天数', missing='缺报天数',
    overdue='逾期天数', orders='订单数', missing_retail='缺零售价行数',
    on_hand='实存', reserved='占用', available='可用', useQuantity='正品可用',
    currentQuantity='现存', qty='数量', refunded_qty='已退件数', groups='涉及团数',
)
_DATES = dict(date='日期', start='开始日', as_of='截至日', balance_date='余额快照日',
              due='到期日', ordered_on='下单日', effective_on='生效日', bill_on='单据日')
_UNITS = frozenset('个 只 台 对 套 组 件 箱 瓶 包 盒 张 片 双 支 条 袋 罐 桶 克 千克 毫升 升 g kg ml L'.split())


def _date(value):
    if isinstance(value, str) and re.fullmatch('[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            pass
    return None


def _numeric(key, value):
    if type(value) is int and abs(value) < 2**53:
        if key in _CENTS:
            yuan, fen = divmod(abs(value), 100)
            return ('-' if value < 0 else '') + f'{yuan}.{fen:02d}'
        return value
    # Raw stock quantities may be exact decimal strings. Other string fields
    # (including identifiers that happen to look numeric) never pass through.
    if (key in ('currentQuantity', 'useQuantity') and isinstance(value, str)
            and re.fullmatch(r'-?[0-9]{1,16}(?:\.[0-9]{1,16})?', value)):
        return value
    return None


def _projection(card, expected_tool):
    query = card['query']
    tool = query['tool']
    if tool != expected_tool or tool not in _SUBJECT:
        raise ValueError('表格与所选业务不匹配，请重新查询')
    rows = card['rows']
    if not isinstance(rows, list) or not 1 <= len(rows) <= PAGE_SIZE:
        raise ValueError('请先查询有明细的单页表格，未调用模型')
    visible = {column['key'] for column in card['columns']}
    names = {key: label + '（元）' for key, label in _CENTS.items() if key in visible}
    names.update({key: label for key, label in _COUNTS.items() if key in visible})
    if not names:
        raise ValueError('本页没有可分析的数值，未调用模型')

    aliases = {}
    records = []
    for i, row in enumerate(rows, 1):
        record = {'本页行号': i}
        for key, label in names.items():
            record[label] = _numeric(key, row.get(key))
        for key, label in _DATES.items():
            if key in visible and _date(row.get(key)):
                record[label] = row[key]
        # Aliases exist for this single call only, so related rows can be
        # compared without sending actual names, account numbers or barcodes.
        for key, label in (('client', '客户'), ('customer', '客户'), ('skuId', '商品'),
                           ('sku', '商品'), ('warehouse', '分仓')):
            val = row.get(key)
            if key in visible and isinstance(val, str) and val:
                table = aliases.setdefault(label, {})
                record[label] = table.setdefault(val, len(table) + 1)
        if 'unitName' in visible:
            unit = row.get('unitName')
            record['单位'] = unit if isinstance(unit, str) and unit in _UNITS else None
        if 'mismatch' in visible and row.get('mismatch') == '异常':
            record['归属异常'] = True
        if 'layer' in visible and row.get('layer') in ('我方返客户', '平台返我方'):
            record['返点方向'] = row['layer']
        if 'kind' in visible and row.get('kind') in ('原订单行', '售后记录', '核销凭证'):
            record['记录类型'] = row['kind']
        records.append(record)
    if not any(r[label] is not None for r in records for label in names.values()):
        raise ValueError('本页数值均未知，未调用模型')
    args = query['args']
    filters = {label: args[k] for k, label in _DATES.items() if _date(args.get(k))}
    if tool == 'get_settlement':
        filters['方向'] = '应收' if args.get('side') == 'ar' else '应付'
    return {'业务': _SUBJECT[tool], '筛选': filters, '本页明细': records,
            '仅部分记录': bool(card.get('has_more') or query.get('offset')),
            '快照过期': any(s in card.get('note', '') for s in ('超过4小时', '快照已过期'))}


def summarize(data, card):
    """Use the fixed provider for text only. Never interpret its answer as an ERP action."""
    question = data['messages'][0]['content'].strip()
    body = _projection(card, data['query']['tool'])
    system = ('你是只读经营分析员。只分析本次提供的表格，客户、商品和分仓编号仅为本页匿名代号。'
              '用本页行号定位，数值为 null 表示未知，不按零算。不要从部分记录推断全部合计。'
              '快照过期时先提醒核实。仅用简短中文纯文本列出观察依据和下一步核对建议。'
              '不执行操作，不调用任何工具，不推断身份，不索取凭证，不输出链接。')
    prompt = json.dumps({'问题': question, '表格': body}, ensure_ascii=False, separators=(',', ':'))
    reply = llm_provider.complete(data['model'], data['model_id'], data['api_key'],
                                  [dict(role='system', content=system), dict(role='user', content=prompt)])
    if (not isinstance(reply, str) or not reply.strip() or data['api_key'] in reply
            or llm_provider._CTRL_RE.search(reply)):
        raise ValueError('模型未返回有效的分析文本')
    if len(reply.strip()) > 4000:
        raise ValueError('分析结果超过 4000 字，请缩小问题范围或请模型简要回答')
    return reply.strip()
