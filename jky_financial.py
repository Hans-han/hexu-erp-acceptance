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
LIVE = 'jackyun.finance.month.v1'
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
            # The sales endpoint accepts a single byte, the supplier endpoint a CSV.
            if kind == 'sales':
                _require(',' not in source and 0 <= int(source) <= 127)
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


def _response_rows(payload):
    """Keep tenant-specific response containers separate from the paging contract."""
    _require(type(payload) is dict and str(payload.get('code'))=='200' and type(payload.get('result')) is dict)
    result=payload['result']
    data=result.get('data')
    containers=[payload,result]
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
    _require(type(rows) is list and len(rows)<=PAGE and all(type(r) is dict for r in rows))
    # Some payable responses put pageInfo on each document instead of the envelope.
    metadata=list(containers)
    for parent in containers+rows:
        if 'pageInfo' in parent:
            _require(type(parent['pageInfo']) is dict)
            metadata.append(parent['pageInfo'])
    return rows,metadata,single


def _page_field(metadata,*keys):
    values=[obj[k] for obj in metadata for k in keys if k in obj]
    if not values:
        return None
    _require(all(type(v) is int and v>=0 and v==values[0] for v in values))
    return values[0]


def _batch(payload,index,requested_size):
    rows,metadata,single=_response_rows(payload)
    total=_page_field(metadata,'total','totalResults')
    size=_page_field(metadata,'pageSize')
    if size is None:
        size=requested_size
    _require(1<=size<=requested_size and (not index or size==requested_size))
    _require(len(rows)<=size and _page_field(metadata,'pageIndex') in (None,index))
    _require(_page_field(metadata,'offset') in (None,index*size))
    _require(total is None or 0<=total<=PAGE*MAX_CALLS)
    if single:
        # A document object without a list cannot prove the end of pagination.
        _require(total==1 and index==0)
    return rows,total,size


def collect(config,fetch):
    """Inject fetch(method, params) from a trusted read-only worker, never from an HTTP handler."""
    company,plans=_requests(config,_now())
    sources={}
    calls=0
    for kind,(request,start,end) in plans.items():
        rows,keys,bills=[],set(),set()
        index,size=0,PAGE
        while True:
            _require(calls<MAX_CALLS)
            calls+=1
            data=fetch(METHODS[kind],dict(request,pageIndex=index,pageSize=size))
            batch,total,size=_batch(data,index,size)
            if not index:
                expected=total
            # A short page followed by more rows may hide a gap. No unseen rows
            # may be inferred from the requested page size or from an empty total.
            _require(not batch or len(rows)==index*size)
            _require(total==expected and (total is None or len(batch)==min(size,total-len(rows))))
            for raw in batch:
                key,item=_extract(raw,kind,company,request,start,end)
                _require(key not in keys and item['bill_no'] not in bills)
                keys.add(key)
                if item['bill_no']:
                    bills.add(item['bill_no'])
                rows.append(item)
            # Without an authoritative count only an empty follow-up proves EOF.
            if len(rows)==total or (total is None and not batch):
                break
            index+=1
        rows.sort(key=lambda r:(r['company'],r['unit'],r['bill_no'] or ''))
        rows.sort(key=lambda r:r['date'],reverse=True)
        sources[kind]=dict(start=start,end=end,rows=rows)
    return dict(format=FORMAT,observed_at=_now().strftime(TIME),sources=sources)


def _write(path,build):
    target=Path(path)
    _require(not target.is_symlink() and target.parent.is_dir())
    def identity():
        if not target.exists():
            return None
        st=target.stat()
        return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns
    previous=identity()
    report=build(target if previous else None)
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
    return report


def refresh(path,config,fetch):
    def build(old):
        if old:
            _require(_load(old)['format']==FORMAT)
        return collect(config,fetch)
    report=_write(path,build)
    return {kind:len(s['rows']) for kind,s in report['sources'].items()}


def _current(config, now):
    _require(type(config) is dict and set(config)=={'companyId','payable','sales'})
    month=now.strftime('%Y-%m')
    sources={k:dict(start=month,end=month) for k in DIMENSIONS}
    for k in ('payable','sales'):
        sources[k]=dict(start=month+'-01 00:00:00', end=now.strftime(TIME), billSource=config[k])
    scope=dict(companyId=config['companyId'],sources=sources)
    _requests(scope,now)
    return scope


def refresh_current(path,config,fetch):
    '''A bad upstream response must not clear another view or silently turn into a zero.'''
    def build(old):
        now=_now()
        scope=_current(config,now)
        sources,failures={},{}
        if old:
            prior=_load(old)
            _require(prior.get('scope')==config)
            sources=prior['sources']
        calls=0
        def bounded(method,params):
            nonlocal calls
            _require(calls<MAX_CALLS)
            calls+=1
            return fetch(method,params)
        for key,opts in scope['sources'].items():
            try:
                single=collect(dict(scope,sources={key:opts}),bounded)
                sources[key]=dict(single['sources'][key],observed_at=single['observed_at'])
            except UpstreamNullError:
                failures[key]='upstream_null'
            except (OSError,subprocess.SubprocessError):
                failures[key]='upstream'
            except (ValueError,TypeError,KeyError,RecursionError,OverflowError):
                failures[key]='validation'
        doc=dict(format=LIVE,scope=config,sources=sources,failures=failures,attempted_at=_now().strftime(TIME))
        _validate(doc)
        return doc
    doc=_write(path,build)
    return {k:doc['failures'][k] if k in doc['failures'] else len(doc['sources'][k]['rows']) for k in METHODS}


def _validate(doc):
    _require(type(doc) is dict)
    live=doc.get('format')==LIVE
    now=_now()
    if live:
        _require(set(doc)=={'format','scope','attempted_at','failures','sources'})
        stamp=_time(doc['attempted_at'])
        _current(doc['scope'],stamp)
        failed=doc['failures']
        _require(type(failed) is dict and all(v in ('upstream','upstream_null','validation') for v in failed.values()))
    else:
        _require(set(doc)=={'format','observed_at','sources'} and doc['format']==FORMAT)
        stamp=_time(doc['observed_at'])
    sources=doc['sources']
    _require(stamp<=now and type(sources) is dict and set(sources)<=KINDS)
    _require((set(sources)|set(failed))==KINDS if live else bool(sources))
    remaining=PAGE*MAX_CALLS
    for key,source in sources.items():
        fields={'start','end','rows'}
        if live:
            fields.add('observed_at')
        _require(type(source) is dict and set(source)==fields)
        observed=_time(source['observed_at']) if live else stamp
        _require(observed<=stamp)
        _window(key,source['start'],source['end'],observed)
        rows=source['rows']
        _require(type(rows) is list and len(rows)<=remaining)
        remaining-=len(rows)
        for item in rows:
            _checked(key,item,source['start'],source['end'])
    return doc


def _load(file):
    _require(file.is_file() and not file.is_symlink())
    with file.open('rb') as stream:
        raw=stream.read(MAX_BYTES+1)
    _require(len(raw)<=MAX_BYTES)
    return _validate(json.loads(raw))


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
        doc=_load(file)
        if doc['format']==LIVE:
            error=doc['failures'].get(kind)
            out.update(attempted_at=doc['attempted_at'],failed_kinds=sorted(doc['failures']),
                       sync_error=error,bill_source=doc['scope'].get(kind))
            if error:
                out['state']='error'
        out['available_kinds']=[k for k in METHODS if k in doc['sources']]
        if kind not in doc['sources']:
            return out
        source=doc['sources'][kind]
        term=_fold(q)
        matches=[row for row in source['rows'] if not term or
                 any(term in _fold(row[k]) for k in ('company','unit','bill_no') if row[k])]
        now=_now()
        observed=source.get('observed_at') or doc['observed_at']
        stamp=_time(observed)
        total=len(matches)
        out.update(state='stale' if now-stamp>dt.timedelta(hours=24) else 'ready',start=source['start'],end=source['end'],
                   observed_at=observed,total=total,rows=matches[offset:offset+PAGE],
                   next_offset=offset+PAGE if offset+PAGE<total else None)
    except (OSError,ValueError,TypeError,RecursionError,OverflowError):
        out['state']='error'
    return out


class UpstreamNullError(OSError):
    pass


def _cli_payload(result):
    max_success_bytes = 8_000_000
    max_error_bytes = 65_536

    def _reject_constant(_value):
        raise ValueError("invalid payload")

    def _is_upstream_null(raw):
        # The CLI can surround a JSON response with its own diagnostic text.
        # Retain only a fixed category, never messages or request identifiers.
        if type(raw) is not bytes or not 0 < len(raw) <= max_error_bytes:
            return False
        text = raw.decode('utf-8', errors='replace')
        return '空指针' in text and bool(re.search(r'"subCode"\s*:\s*"0030099009"', text))

    stdout, stderr = result.stdout, result.stderr

    if result.returncode != 0:
        if _is_upstream_null(stdout) or _is_upstream_null(stderr):
            raise UpstreamNullError("upstream null error")
        raise OSError("upstream")

    _require(type(stdout) is bytes and len(stdout) <= max_success_bytes)

    try:
        payload = json.loads(
            stdout.decode("utf-8"),
            parse_float=Decimal,
            parse_constant=_reject_constant,
        )
    except (UnicodeDecodeError, ValueError, RecursionError, ArithmeticError):
        payload = None

    if not isinstance(payload, dict):
        raise ValueError("invalid payload")

    if str(payload.get('code')) == '200':
        return payload

    if _is_upstream_null(stdout) or _is_upstream_null(stderr):
        raise UpstreamNullError("upstream null error")
    raise OSError("upstream")


def run(args):
    expiry=_time(args.until)
    _require(_now()<=expiry)
    config=json.loads(Path(args.config).read_text(encoding='utf-8'))
    if args.current_month:
        _current(config,_now())
    else:
        _requests(config,_now())
    app=json.loads((Path(os.environ['CREDENTIALS_DIRECTORY'])/'app.json').read_text(encoding='utf-8'))
    env=dict(HOME='/nonexistent',LANG='C.UTF-8',PATH='/usr/bin:/bin',
             JKY_APP_KEY=app['app_key'],JKY_APP_SECRET=app['app_secret'])
    _require(env['JKY_APP_KEY'] and env['JKY_APP_SECRET'] and os.path.isabs(args.cli))

    def fetch(method,params):
        _require(method in METHODS.values() and _now()<=expiry)
        result=subprocess.run([args.cli,'api','call','--method',method,'--json',json.dumps(params)],
            env=env,stdin=subprocess.DEVNULL,capture_output=True,timeout=45)
        return _cli_payload(result)
    update=refresh_current if args.current_month else refresh
    print('finance counts',update(args.output,config,fetch))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--current-month',action='store_true')
    for option in ('cli','config','output','until'):
        parser.add_argument('--'+option,required=True)
    try:
        run(parser.parse_args())
    except (OSError,ValueError,TypeError,KeyError,RecursionError,OverflowError,subprocess.SubprocessError):
        parser.exit(1,'财务采集失败，请检查订阅、范围或分页，未发布不完整结果。\n')
