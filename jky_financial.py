"""Bounded, read-only Jackyun finance views. No ledger writes or payment inference.

Run separately from inventory/sales. A trusted config has a single companyId and
a sources object keyed by selected KINDS. Each contains start/end (YYYY-MM for
balances, Beijing YYYY-MM-DD HH:MM:SS for documents), plus an explicitly agreed
billSource for each document method. Each refresh replaces exactly this set.
Subscription, source codes and real tenant response shape must be confirmed
before scheduling. Never log CLI responses or pass request fields from HTTP.
"""
import argparse
import datetime as dt
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unicodedata

FORMAT = 'jackyun.finance.v1'
DIMENSIONS = {'customer_balance': 4, 'supplier_balance': 5}
METHODS = {**dict.fromkeys(DIMENSIONS, 'fin-fbs.unitbalance.get'),
           'payable': 'fin-fbs.billinfo.allpayablelist',
           'sales': 'fin-fbs.billtranssale.listreceivablespay'}
KINDS = frozenset(METHODS)
STATUS = {'1': '草稿', '2': '待审核', '3': '已审核', '4': '待修改', '5': '已创建凭证'}
WRITEOFF = {'0': '未核销', '1': '部分核销', '2': '完全核销'}
TIME = '%Y-%m-%d %H:%M:%S'
PAGE, MAX_CALLS, MAX_BYTES = 50, 20, 2_000_000
FIELDS = {'company','unit','bill_no','date','status','writeoff',
          'amount_cents','available_cents','income_cents','outgo_cents'}


def _now():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).replace(tzinfo=None, microsecond=0)


def _require(ok):
    if not ok:
        raise ValueError('吉客云财务范围、响应或分页不完整，请核对配置与订阅')


def _time(s, fmt=TIME):
    _require(type(s) is str and len(s) <= 19)
    try:
        value = dt.datetime.strptime(s, fmt)
    except ValueError:
        raise ValueError('财务查询日期无效') from None
    _require(value.strftime(fmt) == s)
    return value


def _window(kind, start, end, observed):
    balance = kind in DIMENSIONS
    fmt = '%Y-%m' if balance else TIME
    left, right = _time(start, fmt), _time(end, fmt)
    _require(left <= right <= observed and right-left <= dt.timedelta(days=366 if balance else 31))


def _id(value):
    _require(type(value) in (int,str) and re.fullmatch(r'[1-9][0-9]{0,30}', str(value)))
    return str(value)


def _text(value):
    _require(type(value) is str and 1 <= len(value) <= 120 and value.isprintable() and value == value.strip())
    return value


def _cents(value):
    if value is None or value == '':
        return None
    _require(type(value) in (int, str, float, Decimal) and re.fullmatch(r'-?[0-9]{1,12}(?:\.[0-9]{1,14})?', str(value)))
    cents = Decimal(str(value)) * 100
    _require(abs(cents) <= 10**13 and cents == int(cents))
    return int(cents)


def _requests(config, now):
    _require(type(config) is dict and set(config) == {'companyId','sources'})
    company, sources = _id(config['companyId']), config['sources']
    _require(type(sources) is dict and sources and set(sources) <= KINDS)
    plans = {}
    for kind, options in sources.items():
        balance = kind in DIMENSIONS
        _require(type(options) is dict and set(options) == ({'start','end'} if balance else {'start','end','billSource'}))
        start, end = options['start'], options['end']
        _window(kind, start, end, now)
        if balance:
            request = dict(countDim=DIMENSIONS[kind], companyIds=company, fcCode='CNY',
                           startYearMonth=start, endYearMonth=end)
        else:
            source = _text(options['billSource'])
            _require(re.fullmatch(r'[0-9]{1,8}(?:,[0-9]{1,8}){0,15}',source))
            request = dict(companyId=company, billSource=source)
            if kind == 'payable':
                request.update(startBillDate=start, endBillDate=end, unitType='2', fcCode='CNY')
            else:
                request.update(startCreateDate=start, endCreateDate=end)
        plans[kind] = (request, start, end)
    return company, plans


def _checked(kind, item, start, end):
    _require(type(item) is dict and set(item)==FIELDS)
    _text(item['company'])
    _text(item['unit'])
    allowed = {'income_cents','outgo_cents'} if kind=='payable' else {'amount_cents'}
    if kind in DIMENSIONS:
        allowed.add('available_cents')
        _require(item['date']==end and all(item[k] is None for k in ('status','writeoff','bill_no')))
    else:
        _text(item['bill_no'])
        _time(item['date'])
        if kind=='payable':
            _require(start<=item['date']<=end)
        _require(item['status'] is None or (kind=='payable' and item['status'] in STATUS.values()))
        _require(item['writeoff'] is None or item['writeoff'] in WRITEOFF.values())
    for k in FIELDS:
        if k.endswith('_cents') and item[k] is not None:
            _require(k in allowed and type(item[k]) is int and abs(item[k])<=10**13)
    return item


def _extract(raw, kind, company, request, start, end):
    _require(type(raw) is dict and _id(raw.get('companyId'))==company)
    for key in ('fc_code','fcCode'):
        if key in raw:
            _require(raw[key]=='CNY')
    item = dict.fromkeys(FIELDS)
    item.update(company=_text(raw.get('companyName')), unit=_text(raw.get('unitName')))
    if kind in DIMENSIONS:
        _require(raw.get('fc_code',raw.get('fcCode'))=='CNY')
        _require(str(raw.get('countDim',DIMENSIONS[kind]))==str(DIMENSIONS[kind]))
        _require(str(raw.get('unitType','1' if kind=='customer_balance' else '2'))==
                 ('1' if kind=='customer_balance' else '2'))
        key = _id(raw.get('unitId'))
        item.update(date=end, amount_cents=_cents(raw.get('endPeriodBalance')),
                    available_cents=_cents(raw.get('availableBalance')))
    else:
        _require(str(raw.get('billSource')) in request['billSource'].split(','))
        _require(str(raw.get('billType'))!='140' and str(raw.get('unitType'))!='4')
        key = _id(raw.get('id' if kind=='payable' else 'billId'))
        item.update(bill_no=_text(raw.get('billNum')), date=_text(raw.get('billDate')),
                    writeoff=WRITEOFF.get(str(raw.get('wfSign'))))
        if kind=='payable':
            # The payable API filters by fcCode but can omit currency on the header.
            _require(str(raw.get('unitType','2'))=='2')
            lines = raw.get('paymentDetailList', [])
            if type(lines) is dict:
                lines = [lines]
            _require(type(lines) is list and all(type(d) is dict and d.get('fcCode','CNY')=='CNY'
                     and d.get('fcName','人民币') in ('人民币','人民币元','CNY') for d in lines))
            item.update(income_cents=_cents(raw.get('recInTrValue')), outgo_cents=_cents(raw.get('payOutTrValue')),
                        status=STATUS.get(str(raw.get('status'))))
        else:
            _require(raw.get('fcCode')=='CNY' and str(raw.get('billType')) in ('40','44'))
            created=raw.get('createDate')
            _time(created)
            _require(start<=created<=end)
            item.update(amount_cents=_cents(raw.get('trValue')))
    return key, _checked(kind,item,start,end)


def _batch(payload,index,offset):
    _require(type(payload) is dict and str(payload.get('code'))=='200' and type(payload.get('result')) is dict)
    result=payload['result']
    data=result.get('data')
    containers=[result]
    single=False
    if type(data) is list:
        rows=data
    else:
        _require(type(data) is dict)
        containers.append(data)
        names=[k for k in ('records','rows','list') if k in data]
        if not names and 'companyId' in data:
            rows, single=[data], True
        else:
            _require(len(names)==1)
            rows=data[names[0]]
    _require(type(rows) is list and len(rows)<=PAGE)
    totals=set()
    for parent in containers:
        info=parent.get('pageInfo',{})
        _require(type(info) is dict and info.get('pageIndex',index)==index and info.get('offset',offset)==offset)
        for source in (info,parent):
            for name in ('total','totalResults'):
                if name in source:
                    count=source[name]
                    _require(type(count) is int and 0<=count<=PAGE*MAX_CALLS)
                    totals.add(count)
    _require(len(totals)<=1)
    if single:
        # A document object without a list cannot prove the end of pagination.
        _require(totals=={1} and index==0)
    return rows, next(iter(totals),None)


def collect(config,fetch):
    """Inject fetch(method, params) from a trusted read-only worker, never from an HTTP handler."""
    company,plans=_requests(config,_now())
    sources={}
    calls=0
    for kind,(request,start,end) in plans.items():
        rows,keys,bills=[],set(),set()
        index=0
        while True:
            _require(calls<MAX_CALLS)
            calls+=1
            data=fetch(METHODS[kind],dict(request,pageIndex=index,pageSize=PAGE))
            batch,total=_batch(data,index,len(rows))
            if not index:
                expected=total
            _require(total==expected and (total is None or len(batch)==min(PAGE,total-len(rows))))
            for raw in batch:
                key,item=_extract(raw,kind,company,request,start,end)
                _require(key not in keys and item['bill_no'] not in bills)
                keys.add(key)
                if item['bill_no']:
                    bills.add(item['bill_no'])
                rows.append(item)
            if len(rows)==total or (total is None and len(batch)<PAGE):
                break
            index+=1
        rows.sort(key=lambda r:(r['company'],r['unit'],r['bill_no'] or ''))
        rows.sort(key=lambda r:r['date'],reverse=True)
        sources[kind]=dict(start=start,end=end,rows=rows)
    return dict(format=FORMAT,observed_at=_now().strftime(TIME),sources=sources)


def refresh(path,config,fetch):
    target=Path(path)
    _require(not target.is_symlink() and target.parent.is_dir())
    def identity():
        if not target.exists():
            return None
        st=target.stat()
        return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns
    previous=identity()
    if previous:
        # Never overwrite an inventory, sales, credential or unrelated file.
        _require(read(target,{'kind':'customer_balance'})['available_kinds'])
    report=collect(config,fetch)
    raw=json.dumps(report,ensure_ascii=False,separators=(',',':')).encode('utf-8')
    _require(len(raw)<=MAX_BYTES)
    fd,name=tempfile.mkstemp(dir=target.parent,prefix='.finance-')
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(name,0o640)
        _require(not target.is_symlink() and previous==identity())
        os.replace(name,target)
    finally:
        Path(name).unlink(missing_ok=True)
    return {kind:len(s['rows']) for kind,s in report['sources'].items()}


def _fold(s):
    return unicodedata.normalize('NFKC',s).strip().casefold()


def read(path,query):
    """Page through a previously normalized local file. The caller enforces identity and roles."""
    if (type(query) is not dict or set(query)-{'source','view','kind','q','offset'} or
        query.get('source','jackyun')!='jackyun' or query.get('view','finance')!='finance' or
        type(query.get('kind')) is not str or query['kind'] not in KINDS):
        raise ValueError('财务查询参数无效')
    kind,q,offset=query['kind'],query.get('q',''),query.get('offset',0)
    if (type(q) is not str or len(q)>100 or (q and not q.isprintable()) or
        type(offset) not in (int,str) or not re.fullmatch('[0-9]{1,6}',str(offset)) or int(offset)>PAGE*MAX_CALLS):
        raise ValueError('财务关键词或分页超限')
    offset=int(offset)
    out=dict(source='jackyun',kind=kind,state='unconfigured',available_kinds=[],start=None,end=None,observed_at=None,
             total=None,offset=offset,limit=PAGE,next_offset=None,rows=[])
    if not path:
        return out
    try:
        file=Path(path)
        _require(not file.is_symlink())
        if not file.exists():
            return out
        _require(file.is_file())
        with file.open('rb') as stream:
            raw=stream.read(MAX_BYTES+1)
        _require(len(raw)<=MAX_BYTES)
        doc=json.loads(raw)
        _require(type(doc) is dict and set(doc)=={'format','observed_at','sources'} and doc['format']==FORMAT)
        now,stamp=_now(),_time(doc['observed_at'])
        _require(stamp<=now and type(doc['sources']) is dict and doc['sources'] and set(doc['sources'])<=KINDS)
        remaining=PAGE*MAX_CALLS
        matches=[]
        term=_fold(q)
        for key,source in doc['sources'].items():
            _require(type(source) is dict and set(source)=={'start','end','rows'})
            _window(key,source['start'],source['end'],stamp)
            rows=source['rows']
            _require(type(rows) is list and len(rows)<=remaining)
            remaining-=len(rows)
            for item in rows:
                _checked(key,item,source['start'],source['end'])
                if key==kind and (not term or any(term in _fold(item[k]) for k in ('company','unit','bill_no') if item[k])):
                    matches.append(item)
        out['available_kinds']=[k for k in METHODS if k in doc['sources']]
        if kind not in doc['sources']:
            return out
        source=doc['sources'][kind]
        total=len(matches)
        out.update(state='stale' if now-stamp>dt.timedelta(hours=24) else 'ready',start=source['start'],end=source['end'],
                   observed_at=doc['observed_at'],total=total,rows=matches[offset:offset+PAGE],
                   next_offset=offset+PAGE if offset+PAGE<total else None)
    except (OSError,ValueError,TypeError,RecursionError,OverflowError):
        out['state']='error'
    return out


def run(args):
    expiry=_time(args.until)
    _require(_now()<=expiry)
    config=json.loads(Path(args.config).read_text(encoding='utf-8'))
    _requests(config,_now())
    app=json.loads((Path(os.environ['CREDENTIALS_DIRECTORY'])/'app.json').read_text(encoding='utf-8'))
    env=dict(HOME='/nonexistent',LANG='C.UTF-8',PATH='/usr/bin:/bin',
             JKY_APP_KEY=app['app_key'],JKY_APP_SECRET=app['app_secret'])
    _require(env['JKY_APP_KEY'] and env['JKY_APP_SECRET'] and os.path.isabs(args.cli))

    def fetch(method,params):
        _require(method in METHODS.values() and _now()<=expiry)
        result=subprocess.run([args.cli,'api','call','--method',method,'--json',json.dumps(params)],
            env=env,stdin=subprocess.DEVNULL,capture_output=True,timeout=45)
        _require(not result.returncode and len(result.stdout)<=8_000_000)
        return json.loads(result.stdout,parse_float=Decimal)
    print('finance counts',refresh(args.output,config,fetch))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for option in ('cli','config','output','until'):
        parser.add_argument('--'+option,required=True)
    try:
        run(parser.parse_args())
    except (OSError,ValueError,TypeError,KeyError,RecursionError,OverflowError,subprocess.SubprocessError):
        parser.exit(1,'财务采集失败，请检查订阅、范围或分页，未发布不完整结果。\n')
