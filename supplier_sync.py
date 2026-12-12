"""Read original supplier documents and dated balances through an authorized local jky-cli."""
import argparse
import json
import re
import sqlite3
import subprocess
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

import jackyun_sync as jack
import supplier

BALANCE_METHOD='fin-fbs.unitbalance.get'
DOC_FIELDS={'brand','bill','revision','bill_on','effective_on','status','amount','lines','line_count'}
BAL_FIELDS={'brand','as_of','revision','balance'}
LINE_FIELDS={'line_id','line_amount'}
FIELD_NAME=re.compile(r'[a-zA-Z_][a-zA-Z0-9_]*')
# Allow positive read verbs only in the terminal segment of an AP-specific method.
READ_VERB=re.compile(r'(?:get|query|list|search|detail|page|info|byid|all|full|data|bill|settle|settlement|payable|purch|finance|v[1-9])+')


def validate_document_method(s):
    method=supplier.txt(s.get('method'))
    if method != s['method']:
        raise ValueError('原单方法名称无效')
    u=urlsplit(supplier.txt(s.get('official_doc'),limit=500))
    if u.scheme!='https' or u.hostname not in ('open.jackyun.com','www.jackyun.com') or u.path in ('','/'):
        raise ValueError('请提供租户方法的吉客云官方文档地址')
    if not re.fullmatch(r'(?:fin(?:-fbs)?|erp|scm)\.[a-z0-9.-]{2,95}',method) or '..' in method:
        raise ValueError('接口方法须为财务或采购业务的官方只读方法')
    term=method.rsplit('.',1)[-1]
    if not READ_VERB.fullmatch(term) or not any(v in term for v in ('get','list','query','search','detail','page')):
        raise ValueError('接口方法需明确使用只读查询动作')
    if not any(v in method for v in ('payable','settle','yfd')) or re.search(r'add|create|update|delete|remove|edit|audit|apply|save|confirm|receivepayment',method):
        raise ValueError('该方法不属于采购结算或财务应付明细只读查询')


def validate_detail(detail):
    if not isinstance(detail,dict):
        raise ValueError('原单独立明细配置无效')
    validate_document_method(detail)
    req=detail.get('request')
    if not isinstance(req,dict) or not isinstance(req.get('bind'),dict) or not req['bind']:
        raise ValueError('须配置原单明细请求与单头的关联参数')
    dynamic=[req.get('page'),req.get('size'),*req['bind']]
    fixed=req.get('fixed',{})
    if (not all(isinstance(k,str) and FIELD_NAME.fullmatch(k) for k in dynamic)
            or len(set(dynamic))!=len(dynamic) or req.get('first_page',1) not in (0,1)
            or not isinstance(fixed,dict) or set(fixed).intersection(dynamic)):
        raise ValueError('明细分页或关联参数冲突')
    for path in req['bind'].values():
        jack.field({},path,optional=True)
    rs=detail.get('response')
    if not isinstance(rs,dict) or not {'code','success','total','records'}<=set(rs):
        raise ValueError('缺少明细分页回执映射')
    match=detail.get('match')
    if not isinstance(match,dict) or not {'brand','bill','revision'}<=set(match):
        raise ValueError('须逐行核对明细的供应商、单号和版本')
    for path in (rs['code'],rs['total'],rs['records'],*match.values()):
        jack.field({},path,optional=True)


def validate_source(s):
    mode=s.get('mode')
    method=supplier.txt(s.get('method'))
    if mode=='balances':
        if method!=BALANCE_METHOD:
            raise ValueError('余额只支持已核实的应收应付余额表查询接口')
    elif mode=='documents':
        validate_document_method(s)
        if s.get('kind') not in supplier.KINDS or not isinstance(s.get('statuses'),dict) or not s['statuses'] or not set(s['statuses'].values())<={'有效','作废'}:
            raise ValueError('请明确原单口径，并配置有效及作废源状态')
        line=s.get('line',{})
        if not LINE_FIELDS<=set(line) or not ('order_source' in line or {'order_no','order_line'}<=set(line) or {'native_order_id','native_order_line'}<=set(line)):
            raise ValueError('原单行须配置稳定行号、行金额及销售订单行关联字段')
        if ('native_order_id' in line)!=('native_order_line' in line):
            raise ValueError('原生订单 ID 与行 ID 需成对配置')
        for path in line.values():
            jack.field({},path,optional=True)
    else:
        raise ValueError('来源类型须为 documents 或 balances')
    if s.get('unit') not in ('yuan','fen'):
        raise ValueError('须明确来源金额单位 yuan 或 fen')
    needed=set(DOC_FIELDS if mode=='documents' else BAL_FIELDS)
    if 'detail' in s:
        if mode!='documents' or 'lines' in s.get('fields',{}):
            raise ValueError('独立明细仅适用于原单，不能同时配置单头内嵌明细')
        validate_detail(s['detail'])
        needed.remove('lines')
    if mode=='balances':
        for k in ('as_of','revision'):
            if s.get(k+'_source')=='requested_end':
                needed.discard(k)
                if k in s.get('fields',{}):
                    raise ValueError('余额日期或版本不能同时取自响应和请求')
    if s.get('sign',1) not in (1,-1):
        raise ValueError('金额方向 sign 仅可取 1 或 -1')
    if not needed<=set(s.get('fields',{})):
        raise ValueError('缺少来源业务字段映射')
    for path in s['fields'].values():
        jack.field({},path,optional=True)
    cur=s.get('currency')
    if cur!={'fixed':'CNY'}:
        if not isinstance(cur,dict) or set(cur)!={'field'}:
            raise ValueError('须明确仅人民币账套或映射币种')
        jack.field({},cur['field'],optional=True)
    scope=s.get('scope')
    if not isinstance(scope,dict) or not scope:
        raise ValueError('配置原记录范围字段与取值，以确认应付方向及已审核单据范围')
    for path,choices in scope.items():
        jack.field({},path,optional=True)
        if not isinstance(choices,list) or not choices or any(not isinstance(c,str) or not c for c in choices):
            raise ValueError('来源记录范围须为字符串数组')
    req=s.get('request',{})
    keys=['end','page','size']+(['start'] if mode=='documents' else [])
    if not isinstance(req,dict) or not all(isinstance(req.get(k),str) and FIELD_NAME.fullmatch(req[k]) for k in keys):
        raise ValueError('须配置真实请求的日期、页码及分页大小字段')
    if 'start' in req and (not isinstance(req['start'],str) or not FIELD_NAME.fullmatch(req['start'])):
        raise ValueError('开始日期请求参数无效')
    dynamic=[req[k] for k in ('start','end','page','size') if k in req]
    if len(set(dynamic))!=len(dynamic) or req.get('first_page',1) not in (0,1):
        raise ValueError('分页或请求字段配置冲突')
    if req.get('date_format','datetime') not in ('date','datetime'):
        raise ValueError('日期格式无效')
    fixed=req.get('fixed',{})
    if not isinstance(fixed,dict) or set(fixed)&set(dynamic):
        raise ValueError('固定请求参数与窗口或分页冲突')
    rs=s.get('response',{})
    if not isinstance(rs,dict) or not {'code','success','total','records'}<=set(rs):
        raise ValueError('须配置成功标记、总数及列表路径')
    for k in ('code','total','records'):
        jack.field({},rs[k],optional=True)
    if not isinstance(s.get('brands'),dict) or not s['brands']:
        raise ValueError('须提供源品牌账户标识到 ERP 品牌的对应表')
    if len(set(s['brands'].values()))!=len(s['brands']):
        raise ValueError('同一来源不支持多个供应商余额账户合并至同一 ERP 品牌')


def read_page(cli,method,request):
    try:
        p=subprocess.run([cli,'api','call','--method',method,'--json',json.dumps(request,ensure_ascii=False)],
                         check=False,capture_output=True,timeout=90)
    except (OSError,subprocess.TimeoutExpired):
        raise ValueError('官方 CLI 无法启动或超时，请检查网络和授权') from None
    if p.returncode or len(p.stdout)>24*1024*1024:
        raise ValueError('官方 CLI 读取失败或单页响应过大')
    try:
        return json.loads(p.stdout,parse_float=Decimal)
    except (ValueError,UnicodeError,RecursionError):
        raise ValueError('CLI 响应不是有效 JSON') from None


def version(v):
    if isinstance(v,str) and re.fullmatch(r'\d{4}-\d\d-\d\d \d\d:\d\d:\d\d',v):
        return int(jack.date_time(v).strftime('%Y%m%d%H%M%S'))
    return supplier.revision(v)


def detail_rows(record,source,reader,page_size,expected):
    detail=source['detail']
    req,rs,match=detail['request'],detail['response'],detail['match']
    params=dict(req.get('fixed',{}))
    for key,path in req['bind'].items():
        value=jack.field(record,path)
        supplier.txt(value)  # Preserve the upstream ID type (number or string).
        params[key]=value
    header=source['fields']
    brand=supplier.txt(jack.field(record,header['brand']))
    bill=supplier.txt(jack.field(record,header['bill']))
    revision=version(jack.field(record,header['revision']))
    page=req.get('first_page',1)
    result=[]
    seen=set()
    while len(result)<expected:
        reply=reader(detail['method'],{**params,req['page']:page,req['size']:page_size})
        if str(jack.field(reply,rs['code']))!=str(rs['success']):
            raise ValueError('原单明细读取失败，本窗口未提交')
        batch=jack.field(reply,rs['records'])
        if (jack.whole(jack.field(reply,rs['total']))!=expected or not isinstance(batch,list)
                or not batch or len(batch)>page_size or len(result)+len(batch)>expected):
            raise ValueError('原单明细分页不完整或总数与单头不一致')
        for row in batch:
            if (supplier.txt(jack.field(row,match['brand']))!=brand
                    or supplier.txt(jack.field(row,match['bill']))!=bill
                    or version(jack.field(row,match['revision']))!=revision):
                raise ValueError('明细供应商、单号或版本与单头不符')
            if 'currency' in match and jack.field(row,match['currency'])!='CNY':
                raise ValueError('原单明细币种不是人民币')
            key=supplier.txt(jack.field(row,source['line']['line_id']))
            if key in seen:
                raise ValueError('原单明细分页返回重复行号')
            seen.add(key)
            result.append(row)
        page+=1
    return result


def mapped(record,s,tenant,end,*,reader=None,page_size=100,remaining=100000):
    for path,choices in s['scope'].items():
        if str(jack.field(record,path)) not in choices:
            raise ValueError('来源返回超出已声明应付范围的记录，请核对筛选条件')
    if 'field' in s['currency'] and jack.field(record,s['currency']['field'])!='CNY':
        raise ValueError('源单不是人民币，请分账读取')
    fields={k:jack.field(record,path,optional=k=='unpaid') for k,path in s['fields'].items()}
    brand=s['brands'].get(str(fields['brand']))
    if brand is None:
        raise ValueError('源供应商尚未映射至 ERP 品牌')
    if s['mode']=='balances':
        if s.get('as_of_source')=='requested_end':
            fields['as_of']=end[:10]
        if s.get('revision_source')=='requested_end':
            fields['revision']=end
    fields.update(brand=brand,revision=version(fields['revision']))
    def signed(value):
        return supplier.amount(value,s['unit'])*s.get('sign',1)
    if s['mode']=='balances':
        fields['balance']=signed(fields['balance'])
        return fields
    fields['amount']=signed(fields['amount'])
    if fields.get('unpaid') not in ('',None):
        fields['unpaid']=signed(fields['unpaid'])
    fields.update(kind=s['kind'],status=s['statuses'].get(str(fields['status'])))
    if fields['status'] is None:
        raise ValueError('出现未知原单状态')
    expected=jack.whole(fields.pop('line_count'))
    if expected>remaining:
        raise ValueError('原单行超过十万行，请缩小窗口')
    items=detail_rows(record,s,reader,page_size,expected) if 'detail' in s else fields['lines']
    if not isinstance(items,list) or not items or len(items)!=expected:
        raise ValueError('原单明细须完整返回，原单行数与列表长度不符')
    lines=[]
    for item in items:
        l={k:jack.field(item,path,optional=k not in LINE_FIELDS) for k,path in s['line'].items()}
        if 'native_order_id' in l and l['native_order_id'] is not None and l['native_order_line'] is not None:
            l['order_source']=jack.source_key(tenant,jack.id_text(l['native_order_id']),jack.id_text(l['native_order_line']))
        l['line_amount']=signed(l['line_amount'])
        lines.append(l)
    fields['lines']=lines
    if 'detail' in s:
        supplier.normalize(fields,'fen')  # Verify signed totals before the write transaction.
    return fields


def collect(config,start,end,page_size,reader):
    begin,finish=jack.date_time(start),jack.date_time(end)
    if finish<begin or (finish-begin).total_seconds()>31*86400 or not 1<=page_size<=500:
        raise ValueError('时间窗口须在 31 天内，分页大小为 1 至 500')
    tenant=jack.id_text(config.get('tenant'))
    sources=config.get('sources')
    if not isinstance(sources,list) or not sources or len(sources)>12:
        raise ValueError('须配置一至十二个品牌原账数据源')
    result=[]
    ids=set()
    for s in sources:
        validate_source(s)
        req,rs=s['request'],s['response']
        start_value,end_value=start,end
        if req.get('date_format')=='date':
            start_value,end_value=start[:10],end[:10]
        page=req.get('first_page',1)
        count,total,lines=0,None,0
        while True:
            params=dict(req.get('fixed',{}))
            if 'start' in req:
                params[req['start']]=start_value
            params.update({req['end']:end_value,req['page']:page,req['size']:page_size})
            reply=reader(s['method'],params)
            if str(jack.field(reply,rs['code']))!=str(rs['success']):
                raise ValueError('上游未返回成功标志，本窗口未提交')
            found=jack.whole(jack.field(reply,rs['total']))
            batch=jack.field(reply,rs['records'])
            if found>20000 or total is not None and total!=found or not isinstance(batch,list) or len(batch)>page_size or count+len(batch)>found or not batch and found>count:
                raise ValueError('上游分页不完整、总数变化或超限，请缩短窗口重试')
            total=found
            for rec in batch:
                value=mapped(rec,s,tenant,end,reader=reader,page_size=page_size,remaining=100000-lines)
                if s['mode']=='balances' and value['as_of']!=end[:10]:
                    raise ValueError('余额快照日期与查询截止日不一致')
                key=(s['mode'],value['brand'],value.get('bill',value.get('as_of')),value['revision'])
                if key in ids:
                    raise ValueError('上游重复返回同一原单或余额版本，请检查分页和范围')
                ids.add(key)
                lines+=len(value.get('lines',[]))
                if lines>100000:
                    raise ValueError('原单行超过十万行，请缩小窗口')
                result.append((s['mode'],s['method'],'fen',value))
            count+=len(batch)
            if count==total:
                break
            page+=1
    return result


def import_window(db, batch, apply):
    db.execute('BEGIN IMMEDIATE')
    try:
        added=0
        for mode,method,unit,r in batch:
            write=supplier.put_doc if mode=='documents' else supplier.put_balance
            added+=write(db,r,'吉客云 '+method,unit)
        if apply:
            db.commit()
        else:
            db.rollback()
        return {'read':len(batch),'new_versions':added,'duplicates':len(batch)-added,'applied':apply}
    except BaseException:
        db.rollback()
        raise


def main(argv=None):
    p=argparse.ArgumentParser(description='按北京时间窗口读取吉客云品牌原账并核验对账。')
    p.add_argument('--db',required=True,type=Path)
    p.add_argument('--mapping',required=True,type=Path)
    p.add_argument('--start',required=True)
    p.add_argument('--end',required=True)
    p.add_argument('--page-size',type=int,default=100)
    p.add_argument('--cli',default='jky-cli')
    p.add_argument('--apply',action='store_true')
    a=p.parse_args(argv)
    try:
        cfg=json.loads(a.mapping.read_text(encoding='utf-8'))
        if not a.db.is_file():
            raise ValueError('目标须为已初始化的 ERP 数据库')
        batch=collect(cfg,a.start,a.end,a.page_size,lambda m,r:read_page(a.cli,m,r))
        db=sqlite3.connect(a.db.resolve().as_uri()+'?mode=rw',uri=True,timeout=20)
        try:
            db.row_factory=sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            print(json.dumps(import_window(db,batch,a.apply),ensure_ascii=False))
        finally:
            db.close()
    except (OSError,sqlite3.Error,KeyError,TypeError,ValueError) as exc:
        p.exit(1,(str(exc) if isinstance(exc,ValueError) else '配置、CLI 或目标数据库不可用')+'\n')


if __name__=='__main__':
    main()
