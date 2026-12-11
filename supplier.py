"""Original payable documents and read-only reconciliation against the ERP order ledger."""
import base64
import csv
import hashlib
import io
from itertools import islice
import json
import re
from collections import defaultdict
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation

import jobs
import trade

KINDS = ('财务应付', '采购结算')
HEAD = ('brand', 'kind', 'bill', 'revision', 'bill_on', 'effective_on', 'status', 'amount', 'unpaid')
LINE = ('line_id', 'order_source', 'order_no', 'order_line', 'sku', 'line_amount')
BALANCE = ('brand', 'as_of', 'revision', 'balance')
LABEL = {'brand':'品牌', 'kind':'原单口径', 'bill':'原单号', 'revision':'版本', 'bill_on':'单据日期', 'effective_on':'版本生效日',
         'status':'状态', 'amount':'原单合计元', 'unpaid':'原单未付元', 'line_id':'原单行号', 'order_source':'ERP订单行源ID',
         'order_no':'销售订单号', 'order_line':'销售订单行号', 'sku':'SKU', 'line_amount':'原单行金额元',
         'as_of':'余额截至日', 'balance':'平台应付余额元'}


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS sp_docs (
      id INTEGER PRIMARY KEY, brand TEXT NOT NULL, kind TEXT NOT NULL, bill TEXT NOT NULL, revision INTEGER NOT NULL,
      bill_on TEXT NOT NULL, effective_on TEXT NOT NULL, status TEXT NOT NULL, amount INTEGER NOT NULL, unpaid INTEGER,
      origin TEXT NOT NULL, digest TEXT NOT NULL, UNIQUE(brand,bill,revision));
    CREATE INDEX IF NOT EXISTS sp_doc_date ON sp_docs(brand,effective_on,bill,revision);
    CREATE TABLE IF NOT EXISTS sp_lines (
      doc_id INTEGER NOT NULL REFERENCES sp_docs(id), line_id TEXT NOT NULL, order_source TEXT NOT NULL,
      order_no TEXT NOT NULL, order_line TEXT NOT NULL, sku TEXT NOT NULL, amount INTEGER NOT NULL,
      PRIMARY KEY(doc_id,line_id));
    CREATE TABLE IF NOT EXISTS sp_links (
      doc_id INTEGER NOT NULL, line_id TEXT NOT NULL, order_id INTEGER NOT NULL REFERENCES tr_orders(id), note TEXT NOT NULL,
      PRIMARY KEY(doc_id,line_id), FOREIGN KEY(doc_id,line_id) REFERENCES sp_lines(doc_id,line_id));
    CREATE TABLE IF NOT EXISTS sp_link_events (
      id INTEGER PRIMARY KEY, doc_id INTEGER NOT NULL, line_id TEXT NOT NULL, order_id INTEGER NOT NULL REFERENCES tr_orders(id),
      note TEXT NOT NULL, changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
      FOREIGN KEY(doc_id,line_id) REFERENCES sp_lines(doc_id,line_id));
    CREATE TABLE IF NOT EXISTS sp_balances (
      brand TEXT NOT NULL, as_of TEXT NOT NULL, revision INTEGER NOT NULL, amount INTEGER NOT NULL, origin TEXT NOT NULL,
      PRIMARY KEY(brand,as_of,revision));
    """)


def txt(value, required=True, limit=160):
    if value is None:
        value = ''
    if isinstance(value, bool) or not isinstance(value, (int,str)):
        raise ValueError('原账字段类型无效')
    value = str(value).strip()
    if (required and not value) or len(value)>limit or any(ord(c)<32 for c in value):
        raise ValueError('原账字段缺失、过长或含控制字符')
    return value


def revision(value):
    v = txt(value)
    if not re.fullmatch(r'[1-9][0-9]{0,17}', v):
        raise ValueError('版本须为正整数或连续的数字时间戳')
    return int(v)


def amount(value, unit='yuan'):
    if isinstance(value, bool) or value is None or unit not in ('yuan','fen'):
        raise ValueError('原账金额无效')
    try:
        v = Decimal(str(value))
        if not v.is_finite() or abs(v)>10**14:
            raise ValueError
        v = v * (100 if unit=='yuan' else 1)
        if v!=v.to_integral_value() or abs(v)>10**14:
            raise ValueError
        return int(v)
    except (InvalidOperation, ValueError):
        raise ValueError('金额须为人民币、精确到分') from None


@contextmanager
def atomic(db):
    db.execute('SAVEPOINT supplier_import')
    try:
        yield
    except BaseException:
        db.execute('ROLLBACK TO supplier_import')
        raise
    finally:
        db.execute('RELEASE supplier_import')


def normalize(raw, unit='yuan'):
    head = {k:txt(raw.get(k)) for k in ('brand','kind','bill','status')}
    if head['kind'] not in KINDS or head['status'] not in ('有效','作废'):
        raise ValueError('原单口径或状态无效')
    head['revision'] = revision(raw.get('revision'))
    for k in ('bill_on','effective_on'):
        head[k] = trade.date_value(raw.get(k),LABEL[k])
    if head['effective_on'] < head['bill_on']:
        raise ValueError('版本生效日不能早于单据日期')
    head['amount'] = amount(raw.get('amount'),unit)
    head['unpaid'] = None if raw.get('unpaid') in ('',None) else amount(raw['unpaid'],unit)
    lines = []
    for l in raw.get('lines',[]):
        one = {k:txt(l.get(k),required=k=='line_id') for k in LINE[:-1]}
        one['amount'] = amount(l.get('line_amount'),unit)
        lines.append(one)
    lines.sort(key=lambda r:r['line_id'])
    if not lines or len(lines)!=len({l['line_id'] for l in lines}):
        raise ValueError('须提供完整单据，原单行号必须唯一')
    if sum(l['amount'] for l in lines)!=head['amount']:
        raise ValueError('原单行金额合计与原单合计不符')
    return head,lines


def put_doc(db, raw, origin, unit='yuan'):
    head, lines = normalize(raw,unit)
    digest = hashlib.sha256(json.dumps([head,lines],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    brand,bill,ver = head['brand'],head['bill'],head['revision']
    previous = db.execute('SELECT kind FROM sp_docs WHERE brand=? LIMIT 1',(brand,)).fetchone()
    if previous and previous[0]!=head['kind']:
        raise ValueError('同品牌应沿用同一原单口径，采购结算和财务应付会重复计入')
    same = db.execute('SELECT digest FROM sp_docs WHERE brand=? AND bill=? AND revision=?',(brand,bill,ver)).fetchone()
    if same:
        if same[0]!=digest:
            raise ValueError('同一原单版本内容冲突，请检查源版本')
        return 0
    # Accept late versions while preserving a monotonic effective-date history.
    invalid = db.execute("""SELECT 1 FROM sp_docs WHERE brand=? AND bill=? AND
      ((revision<? AND effective_on>?) OR (revision>? AND effective_on<?)) LIMIT 1""",
      (brand,bill,ver,head['effective_on'],ver,head['effective_on'])).fetchone()
    if invalid:
        raise ValueError('原单生效日期与版本顺序冲突')
    cur = db.execute("""INSERT INTO sp_docs(brand,kind,bill,revision,bill_on,effective_on,status,amount,unpaid,origin,digest)
      VALUES(:brand,:kind,:bill,:revision,:bill_on,:effective_on,:status,:amount,:unpaid,:origin,:digest)""",
      dict(head,origin=txt(origin),digest=digest))
    db.executemany("""INSERT INTO sp_lines(doc_id,line_id,order_source,order_no,order_line,sku,amount)
      VALUES(:doc,:line_id,:order_source,:order_no,:order_line,:sku,:amount)""",[dict(l,doc=cur.lastrowid) for l in lines])
    # Carry a reviewed binding forward only when the original line and its references are unchanged.
    prior = db.execute('SELECT id FROM sp_docs WHERE brand=? AND bill=? AND revision<? ORDER BY revision DESC LIMIT 1',
                       (brand,bill,ver)).fetchone()
    if prior:
        db.execute("""INSERT INTO sp_links(doc_id,line_id,order_id,note)
          SELECT b.doc_id,b.line_id,x.order_id,x.note FROM sp_links x JOIN sp_lines a ON a.doc_id=x.doc_id AND a.line_id=x.line_id
          JOIN sp_lines b ON b.doc_id=? AND b.line_id=a.line_id AND b.order_source=a.order_source AND b.order_no=a.order_no
            AND b.order_line=a.order_line AND b.sku=a.sku WHERE x.doc_id=?""",(cur.lastrowid,prior[0]))
    return 1


def put_balance(db,r,origin,unit='yuan'):
    b,d,v = txt(r.get('brand')),trade.date_value(r.get('as_of'),'余额截至日'),revision(r.get('revision'))
    a = amount(r.get('balance'),unit)
    old = db.execute('SELECT amount FROM sp_balances WHERE brand=? AND as_of=? AND revision=?',(b,d,v)).fetchone()
    if old and old[0]!=a:
        raise ValueError('同一品牌同日余额版本冲突')
    if not old:
        db.execute('INSERT INTO sp_balances VALUES(?,?,?,?,?)',(b,d,v,a,txt(origin)))
    return int(not old)


def template(mode):
    if mode not in ('documents','balances'):
        raise ValueError('未知原账类型')
    return ','.join(LABEL[k] for k in (BALANCE if mode=='balances' else HEAD+LINE))+'\r\n'


def import_csv(db, mode, content):
    expected = template(mode).strip().split(',')
    if not isinstance(content,str) or len(content)>4_000_000:
        raise ValueError('请上传四百万字符以内的 CSV')
    rows = csv.DictReader(io.StringIO(content.lstrip('\ufeff')),strict=True)
    if rows.fieldnames!=expected:
        raise ValueError('表头不匹配，请使用本页相应 CSV 模板')
    columns = BALANCE if mode=='balances' else HEAD+LINE
    documents, balances = {}, []
    try:
        for i,row in enumerate(rows,2):
            if i>50001 or None in row or None in row.values():
                raise ValueError('CSV 行列不完整或超过五万行')
            fields = {k:row[LABEL[k]].strip() for k in columns}
            if mode=='balances':
                balances.append(fields)
                continue
            header = {k:fields[k] for k in HEAD}
            entry = documents.setdefault((fields['brand'],fields['bill'],fields['revision']),dict(header,lines=[]))
            if any(header[k]!=entry[k] for k in HEAD):
                raise ValueError(f'第 {i} 行同单据头信息不一致')
            entry['lines'].append({k:fields[k] for k in LINE})
    except csv.Error:
        raise ValueError('CSV 引号或列格式无效') from None
    if not documents and not balances:
        raise ValueError('文件没有数据行')
    with atomic(db):
        added = sum(put_doc(db,r,'原单 CSV') for r in documents.values()) + sum(put_balance(db,r,'余额 CSV') for r in balances)
    return {'count':added,'duplicate':len(documents)+len(balances)-added}


def report(db,q):
    cutoff = trade.date_value(q.get('as_of') or trade.today().isoformat(),'对账日')
    brand = txt(q.get('brand'),False)
    args = {'d':cutoff,'b':brand}
    brands = [r[0] for r in db.execute("SELECT brand FROM tr_groups UNION SELECT brand FROM sp_docs UNION SELECT brand FROM sp_balances ORDER BY 1")]
    orders = {r['id']:dict(r) for r in db.execute("""
      WITH refunds AS (
        SELECT order_id,SUM(ap_amount) AS amount FROM tr_refunds WHERE occurred_on<=:d GROUP BY order_id),
      payments AS (
        SELECT p.order_id,SUM(p.amount) AS amount FROM tr_payments p JOIN tr_vouchers v ON v.ref=p.voucher
        WHERE v.side='ap' AND v.paid_on<=:d GROUP BY p.order_id)
      SELECT o.id,g.brand,o.order_no,o.line_no,o.source_id,o.sku,i.name AS item_name,o.group_code,
        g.name AS group_name,o.qty,g.client,o.ordered_on,c.occurred_on AS recognized_on,
        CASE WHEN c.occurred_on<=:d THEN COALESCE(o.cost_total_cents,o.qty*o.cost_cents)-COALESCE(f.amount,0) ELSE 0 END AS accrued,
        COALESCE(p.amount,0) AS paid
      FROM tr_orders o JOIN tr_groups g ON g.code=o.group_code JOIN tr_items i ON i.group_code=o.group_code AND i.sku=o.sku
      LEFT JOIN tr_recognition c ON c.order_id=o.id AND c.side='ap'
      LEFT JOIN refunds f ON f.order_id=o.id LEFT JOIN payments p ON p.order_id=o.id
      WHERE o.ordered_on<=:d AND (:b='' OR g.brand=:b) ORDER BY o.order_no,o.line_no,o.id""",args)}
    by_source = {o['source_id']:o for o in orders.values()}
    by_no = defaultdict(list)
    for o in orders.values():
        by_no[o['brand'],o['order_no'],o['line_no']].append(o)
        o.update(source=0,source_lines=0)
    current = """SELECT d.* FROM sp_docs d WHERE effective_on<=:d AND (:b='' OR brand=:b) AND
      NOT EXISTS (SELECT 1 FROM sp_docs n WHERE n.brand=d.brand AND n.bill=d.bill AND n.revision>d.revision AND n.effective_on<=:d)"""
    bills = {r['id']:dict(r) for r in db.execute(current+' ORDER BY bill_on DESC,bill',args)}
    lines = []
    for r in db.execute("""SELECT s.*,x.order_id AS manual,x.note FROM ("""+current+""") d JOIN sp_lines s ON s.doc_id=d.id
                         LEFT JOIN sp_links x ON x.doc_id=s.doc_id AND x.line_id=s.line_id ORDER BY d.bill,s.line_id""",args):
        l = dict(r)
        d = bills[l['doc_id']]
        l.update(brand=d['brand'],bill=d['bill'],revision=d['revision'],status=d['status'])
        if l['manual']:
            order = orders.get(l['manual'])
        elif l['order_source']:
            order = by_source.get(l['order_source'])
        else:
            candidates = by_no.get((d['brand'],l['order_no'],l['order_line']),[])
            if l['sku']:
                candidates = [o for o in candidates if o['sku']==l['sku']]
            order = candidates[0] if len(candidates)==1 else None
        if order and (order['brand']!=d['brand'] or (l['sku'] and order['sku']!=l['sku'])):
            order = None
        if order and l['order_source'] and not l['manual'] and any(l[k] and l[k]!=order[j] for k,j in [('order_no','order_no'),('order_line','line_no')]):
            order = None
        l['order_id'] = order['id'] if order else None
        l['match'] = ('人工关联' if l['manual'] else '自动关联') if order else '待关联'
        if order and d['status']=='有效':
            order['source']+=l['amount']
            order['source_lines']+=1
        lines.append(l)
    summaries = {}
    for name in brands:
        if not brand or brand==name:
            summaries[name] = dict(brand=name,accrued=0,paid=0,source=0,unlinked=0,unlinked_count=0,bills=0,unpaid=0,balance=None,balance_date=None)
    for d in bills.values():
        if d['status']=='有效':
            b=summaries[d['brand']]
            b['source']+=d['amount']
            b['bills']+=1
            b['unpaid']=None if d['unpaid'] is None or b['unpaid'] is None else b['unpaid']+d['unpaid']
    for l in lines:
        if l['order_id'] is None and l['status']=='有效':
            b=summaries[l['brand']]
            b['unlinked']+=l['amount']
            b['unlinked_count']+=1
    detail = []
    for o in orders.values():
        s=summaries[o['brand']]
        s['accrued']+=o['accrued']
        s['paid']+=o['paid']
        o['delta']=o['source']-o['accrued']
        recognized = o['recognized_on'] and o['recognized_on']<=cutoff
        if not recognized:
            o['state']='待确认应付'
        elif not o['source_lines']:
            o['state']='缺原单'
        else:
            o['state']='有差额' if o['delta'] else '一致'
        if recognized or o['source_lines'] or o['paid']:
            detail.append(o)
    for b in summaries.values():
        snap = db.execute('SELECT as_of,amount FROM sp_balances WHERE brand=? AND as_of<=? ORDER BY as_of DESC,revision DESC LIMIT 1',(b['brand'],cutoff)).fetchone()
        if snap:
            b['balance_date'],b['balance'] = snap
        if not b['bills']:
            b['unpaid']=None
        b['outstanding']=b['accrued']-b['paid']
        b['difference']=b['source']-b['accrued']
        b['balance_difference']=b['balance']-b['outstanding'] if b['balance_date']==cutoff else None
    return dict(as_of=cutoff,brands=brands,summary=list(summaries.values()),orders=detail,bills=list(bills.values()),lines=lines)


def overview_page(report,query):
    view=query['view']
    fields={'bills':('brand','bill','kind'),'orders':('brand','order_no','sku','item_name','group_name'),
            'unmatched':('bill','order_no','order_source','sku','brand'),'summary':('brand',)}
    if view not in fields:
        raise ValueError('未知对账视图')
    term=txt(query.get('q'),False).casefold()
    state=query.get('state')
    offset=trade.integer(query.get('offset',0),'偏移量')
    limit=trade.integer(query.get('limit',50),'每页行数',1,200)
    filtered=(r for r in report[view] if (not state or state==r.get('state',r.get('status')))
              and (not term or any(term in str(r[k] or '').casefold() for k in fields[view])))
    page=list(islice(filtered,offset,offset+limit+1))
    return dict(as_of=report['as_of'],brands=report['brands'],summary=report['summary'],rows=page[:limit],
                unmatched_count=len(report['unmatched']),next_offset=offset+limit if len(page)>limit else None)


def seed(db):
    if db.execute('SELECT 1 FROM sp_docs LIMIT 1').fetchone():
        return
    orders = db.execute("SELECT * FROM tr_lines WHERE ap_cents>0 AND source_id LIKE 'DX-%' AND group_code='GR-001' ORDER BY id LIMIT 3").fetchall()
    if not orders:
        return
    day=trade.today().isoformat()
    for i,o in enumerate(orders,1):
        value=o['ap_cents'] + (156 if i==2 else 0)
        put_doc(db,dict(brand=o['brand'],kind='财务应付',bill=f'YS-DEMO-{i:03}',revision=1,bill_on=day,effective_on=day,status='有效',
            amount=value,unpaid=max(0,value-o['paid_cents']),lines=[dict(line_id='1',order_source=o['source_id'],order_no=o['order_no'],
            order_line=o['line_no'],sku=o['sku'],line_amount=value)]),'演示原账','fen')


def document(db,doc_id,q):
    row = db.execute('SELECT * FROM sp_docs WHERE id=?',(doc_id,)).fetchone()
    if not row:
        raise LookupError('原单不存在')
    d=dict(row)
    history=[dict(r) for r in db.execute('SELECT id,revision,effective_on,status,amount,unpaid,origin FROM sp_docs WHERE brand=? AND bill=? ORDER BY revision DESC',(d['brand'],d['bill']))]
    view=report(db,dict(q,brand=d['brand']))
    active=any(x['id']==doc_id for x in view['bills'])
    if active:
        lines=[x for x in view['lines'] if x['doc_id']==doc_id]
        orders={o['id']:o for o in view['orders']}
        for l in lines:
            o=orders.get(l['order_id'])
            l.update(erp_order_no=o['order_no'] if o else '',erp_line=o['line_no'] if o else '',
                     erp_accrued=o['accrued'] if o else None,erp_delta=o['delta'] if o else None)
    else:
        lines=[dict(r) for r in db.execute('SELECT * FROM sp_lines WHERE doc_id=? ORDER BY line_id',(doc_id,))]
    events=trade.rows(db,'''SELECT e.line_id,e.changed_at,e.note,o.order_no,o.line_no FROM sp_link_events e
        JOIN tr_orders o ON o.id=e.order_id WHERE e.doc_id=? ORDER BY e.id DESC''',(doc_id,))
    return dict(doc=d,history=history,lines=lines,active=active,events=events)


def link(db,data):
    doc_id=revision(data.get('doc_id'))
    line_id=txt(data.get('line_id'))
    order_id=revision(data.get('order_id'))
    d=db.execute("""SELECT d.brand,d.bill,d.revision,s.sku,d.status FROM sp_docs d JOIN sp_lines s ON s.doc_id=d.id
        WHERE d.id=? AND s.line_id=?""",(doc_id,line_id)).fetchone()
    o=db.execute('SELECT g.brand,o.sku FROM tr_orders o JOIN tr_groups g ON g.code=o.group_code WHERE o.id=?',(order_id,)).fetchone()
    if not d or not o or d['brand']!=o['brand'] or d['sku'] and d['sku']!=o['sku']:
        raise ValueError('原单行和订单无效，或品牌、SKU 不一致')
    latest=db.execute('SELECT MAX(revision) FROM sp_docs WHERE brand=? AND bill=?',(d['brand'],d['bill'])).fetchone()[0]
    if d['revision']!=latest or d['status']!='有效':
        raise ValueError('只能关联最新有效版本')
    note=txt(data.get('note'),limit=180)
    db.execute('INSERT INTO sp_links VALUES(?,?,?,?) ON CONFLICT(doc_id,line_id) DO UPDATE SET order_id=excluded.order_id,note=excluded.note',(doc_id,line_id,order_id,note))
    db.execute('INSERT INTO sp_link_events(doc_id,line_id,order_id,note) VALUES(?,?,?,?)',(doc_id,line_id,order_id,note))
    return {'ok':True}


def export_report(v):
    heads=['类别','品牌','截至日','原单号','原单版本','原单行','订单号','订单行','SKU','状态','原单应付元','ERP应付发生元','发生差额元','ERP已付元','平台原单未付元','平台应付余额元','平台余额截至日','ERP未付元','余额差额元']
    def yuan(n):
        return None if n is None else n/100
    rows=[]
    for b in v['summary']:
        rows.append(['品牌合计',b['brand'],v['as_of'],'','','','','','','',yuan(b['source']),yuan(b['accrued']),yuan(b['difference']),
                     yuan(b['paid']),yuan(b['unpaid']),yuan(b['balance']),b['balance_date'],yuan(b['outstanding']),yuan(b['balance_difference'])])
    for o in v['orders']:
        rows.append(['订单核对',o['brand'],v['as_of'],'','','',o['order_no'],o['line_no'],o['sku'],o['state'],yuan(o['source']),yuan(o['accrued']),
                     yuan(o['delta']),yuan(o['paid']),None,None,None,yuan(o['accrued']-o['paid'])])
    by_id = {o['id']:o for o in v['orders']}
    for l in v['lines']:
        o=by_id.get(l['order_id'],{})
        rows.append(['原单明细',l['brand'],v['as_of'],l['bill'],str(l['revision']),l['line_id'],o.get('order_no') or l['order_no'],
                     o.get('line_no') or l['order_line'],l['sku'],l['status']+' / '+l['match'],yuan(l['amount'])])
    return {'filename':'品牌原账对账-'+v['as_of']+'.xlsx','base64':base64.b64encode(jobs.xlsx(heads,rows)).decode('ascii')}


def api(db,method,path,data,query):
    if method=='POST' and path=='/import':
        return import_csv(db,data.get('mode'),data.get('csv'))
    if method=='POST' and path=='/link':
        return link(db,data)
    if method=='GET':
        if path=='/template':
            return {'csv':template(query.get('mode','documents'))}
        if path=='/bill':
            return document(db,revision(query.get('id')),query)
        if path=='/candidates':
            brand=txt(query.get('brand'))
            term='%'+txt(query.get('q'),False)+'%'
            return {'rows':trade.rows(db,"""SELECT o.id,o.order_no,o.line_no,o.sku,o.group_code,i.name AS item_name
               FROM tr_orders o JOIN tr_groups g ON g.code=o.group_code JOIN tr_items i ON i.group_code=o.group_code AND i.sku=o.sku
               WHERE g.brand=? AND (?='' OR o.sku=?) AND (o.order_no LIKE ? OR o.source_id LIKE ? OR i.name LIKE ?)
               ORDER BY o.ordered_on DESC,o.id DESC LIMIT 60""",(brand,query.get('sku',''),query.get('sku',''),term,term,term))}
        if path in ('/overview','/order','/export'):
            if path=='/order':
                brand=db.execute("SELECT g.brand FROM tr_orders o JOIN tr_groups g ON g.code=o.group_code WHERE o.id=?",
                                 (revision(query.get('id')),)).fetchone()
                if not brand or (query.get('brand') and query['brand'] != brand[0]):
                    raise LookupError('截至日未找到该应付订单')
                query=dict(query,brand=brand[0])
            v=report(db,query)
            if path=='/overview':
                v['unmatched']=[l for l in v.pop('lines') if l['status']=='有效' and not l['order_id']]
                if query.get('view'):
                    return overview_page(v,query)
                return v
            if path=='/export':
                return export_report(v)
            oid=revision(query.get('id'))
            o=next((o for o in v['orders'] if o['id']==oid),None)
            if not o:
                raise LookupError('截至日未找到该应付订单')
            return {'order':o,'sources':[l for l in v['lines'] if l['order_id']==oid],
                    'refunds':trade.rows(db,'SELECT source_id,occurred_on,qty,ap_amount FROM tr_refunds WHERE order_id=? AND occurred_on<=? ORDER BY occurred_on',(oid,v['as_of'])),
                    'payments':trade.rows(db,"""SELECT v.ref,v.paid_on,p.amount FROM tr_payments p JOIN tr_vouchers v ON v.ref=p.voucher
                       WHERE p.order_id=? AND v.side='ap' AND v.paid_on<=? ORDER BY v.paid_on""",(oid,v['as_of']))}
    raise LookupError('品牌对账接口不存在')
