"""Bounded, read-only Jackyun finance views. No ledger writes or payment inference.

Run separately from inventory/sales. A trusted config has a single companyId and
a sources object keyed by selected KINDS. Each contains start/end (YYYY-MM for
balances, Beijing YYYY-MM-DD HH:MM:SS for documents), plus an explicitly agreed
billSource for each document method. Each refresh replaces exactly this set.
Subscription, source codes and real tenant response shape must be confirmed
before scheduling. Never log CLI responses or pass request fields from HTTP.
"""
import argparse
import jackyun_api
import datetime as dt
from decimal import Decimal
import hashlib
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
PAGE, MAX_CALLS, MAX_BYTES = 50, 20, 8_000_000
# The worker's per-run call budget is separate from the per-kind snapshot limit.
MAX_SOURCE_ROWS = 4000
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
        value = dt.datetime.fromisoformat(s) if fmt==TIME else dt.datetime.strptime(s, fmt)
    except ValueError:
        raise ValueError('财务查询日期无效') from None
    _require((value.isoformat(' ') if fmt==TIME else value.strftime(fmt)) == s)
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
    _require(total is None or 0<=total<=MAX_SOURCE_ROWS)
    if single:
        # A document object without a list cannot prove the end of pagination.
        _require(total==1 and index==0)
    return rows,total,size


class BudgetReached(Exception):
    progress = None


def _digest(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def _plan(prior, month):
    if prior and (prior.get("attempted_at") or "")[:7] == month:
        prior_failures = prior.get("failures") or {}
        pending = [kind for kind in METHODS if prior_failures.get(kind) == "pending"]
        if pending:
            failures = {
                kind: code
                for kind, code in prior_failures.items()
                if code != "pending"
            }
            return pending, failures
    return list(METHODS), {}


def _bounded_fetch(fetch):
    def limited(method, params):
        if not limited.remaining:
            raise BudgetReached()
        limited.remaining -= 1
        return fetch(method, params)

    limited.remaining = MAX_CALLS
    return limited


def _collect_one(kind, company, plan, fetch, progress=None):
    request, start, end = plan

    window = _digest((kind, company, start, end, request))

    if progress is None:
        index, size, expected = 0, PAGE, None
        rows, key_list, key_set, bills = [], [], set(), set()
    else:
        _require(isinstance(progress, dict) and progress.get('window') == window)
        index = progress.get('index')
        size = progress.get('size')
        expected = progress.get('total')
        rows = list(progress.get('rows', ()))
        key_list = list(progress.get('keys', ()))
        _require(type(index) is int and 1 <= index <= MAX_SOURCE_ROWS)
        _require(type(size) is int and 1 <= size <= PAGE)
        _require(expected is None or (type(expected) is int and len(rows) < expected <= MAX_SOURCE_ROWS))
        _require(len(rows) == len(key_list))
        _require((index - 1) * size < len(rows) <= min(index * size, MAX_SOURCE_ROWS))
        _require(all(type(k) is str and re.fullmatch('[0-9a-f]{64}', k) for k in key_list))
        key_set = set(key_list)
        _require(len(key_set) == len(key_list))
        bills = set()
        for item in rows:
            _checked(kind, item, start, end)
            bill_no = item['bill_no']
            if bill_no:
                _require(bill_no not in bills)
                bills.add(bill_no)

    def _snapshot():
        return {
            'window': window,
            'index': index,
            'size': size,
            'total': expected,
            'keys': list(key_list),
            'rows': list(rows),
        }

    def _fetch_page(page_index, page_size):
        try:
            data = fetch(METHODS[kind], dict(request, pageIndex=page_index, pageSize=page_size))
        except BudgetReached as exc:
            # A smaller category can simply rotate to the front next run.
            if index and (expected is None or expected > size * MAX_CALLS):
                exc.progress = _snapshot()
            raise
        return _batch(data, page_index, page_size)

    if index > 0:
        for check_index in ([0] if index == 1 else [0, index - 1]):
            batch, total, got_size = _fetch_page(check_index, size)
            _require(total == expected and got_size == size)
            offset = check_index * size
            expected_rows = rows[offset:offset + size]
            expected_keys = key_list[offset:offset + size]
            _require(len(batch) == len(expected_rows))
            for i, raw in enumerate(batch):
                key, item = _extract(raw, kind, company, request, start, end)
                _require(_digest(key) == expected_keys[i] and item == expected_rows[i])

    while True:
        batch, total, size = _fetch_page(index, size)
        if index == 0:
            expected = total
        _require(len(rows) + len(batch) <= MAX_SOURCE_ROWS)
        _require(not batch or len(rows) == index * size)
        _require(total == expected and (total is None or len(batch) == min(size, total - len(rows))))
        for raw in batch:
            key, item = _extract(raw, kind, company, request, start, end)
            key_hash = _digest(key)
            _require(key_hash not in key_set and item['bill_no'] not in bills)
            key_set.add(key_hash)
            key_list.append(key_hash)
            if item['bill_no']:
                bills.add(item['bill_no'])
            rows.append(item)
        if len(rows) == total or (total is None and not batch):
            break
        index += 1

    rows.sort(key=lambda r: (r['company'], r['unit'], r['bill_no'] or ''))
    rows.sort(key=lambda r: r['date'], reverse=True)
    return dict(start=start, end=end, rows=rows)


def collect(config,fetch):
    """A one-shot export still requires the entire result in the current budget."""
    company,plans=_requests(config,_now())
    bounded=_bounded_fetch(fetch)
    try:
        sources={k:_collect_one(k,company,plan,bounded) for k,plan in plans.items()}
    except BudgetReached:
        raise ValueError('财务导出超过本轮查询上限，请缩小范围') from None
    return dict(format=FORMAT,observed_at=_now().strftime(TIME),sources=sources)


def _encode(report):
    return json.dumps(report,ensure_ascii=False,separators=(',',':')).encode('utf-8')


def _write(path,build,*,mode=0o640):
    target=Path(path)
    _require(not target.is_symlink() and target.parent.is_dir())
    def identity():
        if not target.exists():
            return None
        st=target.stat()
        return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns
    previous=identity()
    report=build(target if previous else None)
    raw=_encode(report)
    _require(len(raw)<=MAX_BYTES)
    fd,name=tempfile.mkstemp(dir=target.parent,prefix='.finance-')
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(name,mode)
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


def _continuation(path,prior):
    # The web reader never opens this private file. Bind it to the exact published
    # snapshot so that an interrupted or overlapping run cannot splice batches.
    if not path.exists():
        return None
    state=_read_json(path)
    _require(type(state) is dict and state.pop('checksum',None)==_digest(state))
    if state.get('base')!=_digest(prior):
        return None
    _require(set(state)=={'base','cutoff','progress'})
    return state


def refresh_current(path,config,fetch):
    '''Publish only complete categories. Old records retain their own observation times.'''
    target=Path(path)
    continuation=target.with_name('.'+target.name+'.pending')
    def build(old):
        now=_now()
        company,plans=_requests(_current(config,now),now)
        prior=_load(old) if old else None
        _require(not prior or prior.get('scope')==config)
        sources=dict(prior['sources']) if prior else {}
        attempts=dict(prior.get('attempts',dict.fromkeys(METHODS,prior['attempted_at']))) if prior else {}
        queue,failures=_plan(prior,now.strftime('%Y-%m'))
        bounded=_bounded_fetch(fetch)
        checkpoint=None
        for idx,key in enumerate(queue):
            if not bounded.remaining:
                failures.update(dict.fromkeys(queue[idx:],'pending'))
                break
            try:
                cutoff=now
                attempts[key]=_now().strftime(TIME)
                plan=plans[key]
                progress=None
                if not idx and prior and prior['failures'].get(key)=='pending' and prior['attempted_at'][:7]==now.strftime('%Y-%m'):
                    state=_continuation(continuation,prior)
                    if state:
                        cutoff=_time(state['cutoff'])
                        _require(cutoff<=now and cutoff.strftime('%Y-%m')==now.strftime('%Y-%m'))
                        progress=state['progress']
                        plan=_requests(_current(config,cutoff),now)[1][key]
                source=_collect_one(key,company,plan,bounded,progress)
                # Finishing a multi-day read cannot move the original data cutoff.
                source['observed_at']=cutoff.strftime(TIME)
                # An unusually large category must not prevent publishing the others.
                candidate=dict(sources,**{key:source})
                _require(len(_encode(candidate))<=MAX_BYTES-4096)
                sources=candidate
            except BudgetReached as exc:
                failures.update(dict.fromkeys(queue[idx:],'pending'))
                if exc.progress:
                    checkpoint=dict(cutoff=cutoff.strftime(TIME),progress=exc.progress)
                break
            except UpstreamNullError:
                failures[key]='upstream_null'
            except (OSError,subprocess.SubprocessError):
                failures[key]='upstream'
            except (ValueError,TypeError,KeyError,RecursionError,OverflowError):
                failures[key]='validation'
        doc=dict(format=LIVE,scope=config,sources=sources,failures=failures,attempts=attempts,
                 attempted_at=_now().strftime(TIME))
        _validate(doc)
        if checkpoint:
            checkpoint['base']=_digest(doc)
            checkpoint['checksum']=_digest(checkpoint)
            try:
                _write(continuation,lambda _:checkpoint,mode=0o600)
            except (OSError,ValueError):
                failures[key]='validation'
        elif not continuation.is_symlink() and continuation.is_file():
            continuation.unlink(missing_ok=True)
        return doc
    doc=_write(path,build)
    return {k:doc['failures'][k] if k in doc['failures'] else len(doc['sources'][k]['rows']) for k in METHODS}


def _validate(doc):
    _require(type(doc) is dict)
    live=doc.get('format')==LIVE
    now=_now()
    if live:
        _require(set(doc)-{'attempts'}=={'format','scope','attempted_at','failures','sources'})
        stamp=_time(doc['attempted_at'])
        _current(doc['scope'],stamp)
        failed=doc['failures']
        _require(type(failed) is dict and all(v in ('upstream','upstream_null','validation','pending') for v in failed.values()))
        if 'attempts' in doc:
            attempts=doc['attempts']
            _require(type(attempts) is dict and set(attempts)<=KINDS)
            _require(all(_time(value)<=stamp for value in attempts.values()))
            _require(all(k in attempts or failed.get(k)=='pending' for k in KINDS))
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
        if live and 'attempts' in doc:
            _require(key in attempts and observed<=_time(attempts[key]))
        _window(key,source['start'],source['end'],observed)
        rows=source['rows']
        _require(type(rows) is list and len(rows)<=(MAX_SOURCE_ROWS if live else remaining))
        if not live:
            remaining-=len(rows)
        for item in rows:
            _checked(key,item,source['start'],source['end'])
    return doc


def _read_json(file):
    _require(file.is_file() and not file.is_symlink())
    with file.open('rb') as stream:
        raw=stream.read(MAX_BYTES+1)
    _require(len(raw)<=MAX_BYTES)
    return json.loads(raw)


def _load(file):
    return _validate(_read_json(file))


def _fold(s):
    return unicodedata.normalize('NFKC',s).strip().casefold()


def pull_plan(times, until, now, attempted_at):
    """Beijing wall-clock plan. Only an actual new batch counts as a run."""
    if not isinstance(times, str) or not times or not until:
        return None
    labels = times.split(',')
    if len(labels) > 8 or labels != sorted(set(labels)) or not all(
            re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', t) for t in labels):
        return None
    try:
        expiry = _time(until)
        attempted = _time(attempted_at) if attempted_at is not None else None
    except ValueError:
        return None
    # Include yesterday's evening run before the morning one, and tomorrow
    # after the final run. Allow the timer and a bounded sync 15 minutes.
    slots = [dt.datetime.combine(now.date() + dt.timedelta(days=delta), dt.time.fromisoformat(t))
             for delta in (-1, 0, 1) for t in labels]
    upcoming = next((t for t in slots if now < t <= expiry), None)
    due = next((t for t in reversed(slots) if t <= now - dt.timedelta(minutes=15)), None)
    return dict(times=labels, until=until, next_at=upcoming.strftime(TIME) if upcoming else None,
                expired=now > expiry,
                overdue=now <= expiry and due is not None and (not attempted or attempted < due))


def read(path, query):
    page = _read_page(path, query)
    if path:
        plan = pull_plan(os.getenv('ERP_JKY_FINANCE_TIMES'), os.getenv('ERP_JKY_FINANCE_UNTIL'),
                         _now(), page.get('batch_attempted_at'))
        if plan:
            page['pull_plan'] = plan
    return page


def _read_page(path,query):
    """Page through a previously normalized local file. The caller enforces identity and roles."""
    if (type(query) is not dict or set(query)-{'source','view','kind','q','offset','exact_unit'} or
        query.get('source','jackyun')!='jackyun' or query.get('view','finance')!='finance' or
        type(query.get('kind')) is not str or query['kind'] not in KINDS):
        raise ValueError('财务查询参数无效')
    kind,q,offset=query['kind'],query.get('q',''),query.get('offset',0)
    exact_unit=query.get('exact_unit')
    if 'exact_unit' in query and (type(exact_unit) is not str or not exact_unit.strip() or
                                  len(exact_unit)>100 or not exact_unit.isprintable()):
        raise ValueError('请提供完整往来单位名称')
    if (type(q) is not str or len(q)>100 or (q and not q.isprintable()) or
        type(offset) not in (int,str) or not re.fullmatch('[0-9]{1,6}',str(offset)) or int(offset)>MAX_SOURCE_ROWS):
        raise ValueError('财务关键词或分页超限')
    if exact_unit is not None and kind in DIMENSIONS and q.strip():
        raise ValueError('限定往来单位时余额不支持单号查询')
    offset=int(offset)
    out=dict(source='jackyun',kind=kind,exact_unit=exact_unit,state='unconfigured',available_kinds=[],start=None,end=None,
             observed_at=None,total=None,source_total=None,offset=offset,limit=PAGE,next_offset=None,rows=[])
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
            attempted=doc['attempts'].get(kind) if 'attempts' in doc else doc['attempted_at']
            out.update(attempted_at=attempted,batch_attempted_at=doc['attempted_at'],failed_kinds=sorted(doc['failures']),
                       pending_kinds=sorted(k for k,v in doc['failures'].items() if v=='pending'),
                       sync_error=error,bill_source=doc['scope'].get(kind))
            if error:
                out['state']='error'
        out['available_kinds']=[k for k in METHODS if k in doc['sources']]
        # One read describes all category watermarks, including older completed
        # windows retained when a different category finishes its continuation.
        out['observed_by_kind']={k:source.get('observed_at') or doc.get('observed_at')
                                 for k,source in doc['sources'].items()}
        if kind not in doc['sources']:
            return out
        source=doc['sources'][kind]
        rows=source['rows']
        term=_fold(q)
        if exact_unit is not None:
            matches=[row for row in rows if row['unit']==exact_unit and
                     (not term or (row['bill_no'] and term in _fold(row['bill_no'])))]
        else:
            matches=[row for row in rows if not term or
                     any(term in _fold(row[k]) for k in ('company','unit','bill_no') if row[k])]
        now=_now()
        observed=source.get('observed_at') or doc['observed_at']
        stamp=_time(observed)
        total=len(matches)
        out.update(state='stale' if now-stamp>dt.timedelta(hours=24) else 'ready',start=source['start'],end=source['end'],
                   observed_at=observed,total=total,source_total=len(rows),rows=matches[offset:offset+PAGE],
                   next_offset=offset+PAGE if offset+PAGE<total else None)
    except (OSError,ValueError,TypeError,RecursionError,OverflowError):
        out['state']='error'
    return out


UpstreamNullError = jackyun_api.UpstreamNullError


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
    _require(env['JKY_APP_KEY'] and env['JKY_APP_SECRET'] and (not args.cli or os.path.isabs(args.cli)))

    def fetch(method,params):
        _require(method in METHODS.values() and _now()<=expiry)
        if not args.cli:
            return jackyun_api.call(method, params, app, timeout=45)
        result=subprocess.run([args.cli,'api','call','--method',method,'--json',json.dumps(params)],
            env=env,stdin=subprocess.DEVNULL,capture_output=True,timeout=45)
        return _cli_payload(result)
    update=refresh_current if args.current_month else refresh
    print('finance counts',update(args.output,config,fetch))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--current-month',action='store_true')
    parser.add_argument('--cli',help='显式选择 CLI，默认通过 HTTPS API 读取')
    for option in ('config','output','until'):
        parser.add_argument('--'+option,required=True)
    try:
        run(parser.parse_args())
    except (OSError,ValueError,TypeError,KeyError,RecursionError,OverflowError,subprocess.SubprocessError):
        parser.exit(1,'财务采集失败，请检查订阅、范围或分页，未发布不完整结果。\n')
