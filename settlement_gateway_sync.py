"""Read-only collection of authorized after-sales and allocated bank statements."""
import argparse
import csv
from datetime import date
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener

from erp_cli import Client, NoRedirect
import jobs
from wallet_history_sync import decode, read_file


def check(condition):
    if not condition:
        raise ValueError('网关明细、日期、笔数或凭证合计不符合约定')


def label(value):
    return (isinstance(value,str) and 0 < len(value) <= 120 and value.strip()==value
            and value.isprintable() and value[0] not in '+-=@')


def collect(kind, start, end, endpoint, token, opener=None):
    url = urlsplit(endpoint)
    check(kind in ('payments','refunds') and url.scheme=='https' and url.hostname
          and url.username is None and url.password is None and not url.query and not url.fragment
          and not re.search(r'[\s\\]',endpoint) and re.fullmatch(r'[!-~]{1,8192}',token))
    check(start==date.fromisoformat(start).isoformat() and end==date.fromisoformat(end).isoformat()
          and start<=end<=jobs.now().date().isoformat())
    read = opener or build_opener(NoRedirect()).open
    params = dict(kind=kind,start=start,end=end)
    result, seen = [], set()
    size = 0
    for page in range(1,101):
        request = Request(endpoint+'?'+urlencode(params),headers={'Accept':'application/json',
                                                               'Authorization':'Bearer '+token})
        with read(request,timeout=25) as response:
            check(response.status==200)
            body = response.read(4*1024*1024+1)
        size += len(body)
        check(len(body)<=4*1024*1024 and size<=32*1024*1024)
        data = decode(body)
        check(isinstance(data,dict) and type(data.get('code')) is int and data['code']==0
              and data.get('kind')==kind and data.get('currency')=='CNY' and data.get('unit')=='fen'
              and data.get('start')==start and data.get('end')==end
              and type(data.get('page')) is int and data['page']==page
              and type(data.get('total')) is int and 0<=data['total']<=jobs.ROW_LIMIT
              and label(data.get('snapshot')) and isinstance(data.get('rows'),list)
              and 'next_cursor' in data)
        if page==1:
            total = data['total']
            params['snapshot'] = data['snapshot']
        check(data['total']==total and params['snapshot']==data['snapshot'])
        result.extend(data['rows'])
        check(len(result)<=total)
        cursor = data['next_cursor']
        if cursor is None:
            check(len(result)==total and (total==0 or data['rows']))
            return result
        check(label(cursor) and data['rows'] and cursor not in seen and len(result)<total)
        seen.add(cursor)
        params['cursor'] = cursor
    raise ValueError('网关分页超限，请缩小日期范围')


def batch(kind, start, end, rows):
    check(kind in ('payments','refunds') and 1<=len(rows)<=jobs.ROW_LIMIT)
    fields = set(jobs.FIELDS[kind])
    if kind=='refunds':
        fields.remove('note')  # Never transit free text, card numbers, addresses, etc.
    grouped = {}
    unique = {}
    for row in rows:
        check(isinstance(row,dict) and set(row)==fields)
        for k,v in row.items():
            if k in jobs.INTEGER:
                check(type(v) is int and 0<=v<=10**14)
            else:
                check(label(v))
        day = row['occurred_on' if kind=='refunds' else 'paid_on']
        check(day==date.fromisoformat(day).isoformat() and start<=day<=end)
        if kind=='refunds':
            key = (day,row['source_id'])
            check(row['source_id'] not in grouped and any(row[k] for k in fields & jobs.INTEGER))
            grouped[row['source_id']] = None
        else:
            ref = row['ref']
            check(not ref.startswith('PRE-') and row['direction'] in ('normal','reverse')
                  and row['side'] in ('ar','ap') and row['amount']>0)
            key = (day,ref,row['order_source_id'])
            header = (day,row['party'],row['side'],row['direction'],row['voucher_total'])
            group = grouped.setdefault(ref,[header,0,0])
            check(group[0]==header)
            group[1]+=row['amount']
            group[2]+=1
        check(key not in unique)
        unique[key] = row
    if kind=='payments':
        check(all(total==header[-1] and count<=1000 for header,total,count in grouped.values()))
    out = io.StringIO(newline='')
    writer = csv.DictWriter(out,fieldnames=jobs.FIELDS[kind],lineterminator='\n')
    writer.writeheader()
    writer.writerows(unique[k] for k in sorted(unique))
    raw = out.getvalue()
    check(sum(1 for _ in jobs.normalized_rows(kind,raw))==len(rows))
    return raw


def stage(feed,kind,raw):
    check(kind in ('payments','refunds'))
    folder = Path(feed)
    check(folder.is_dir() and not folder.is_symlink())
    for part in ('review',kind):
        folder /= part
        folder.mkdir(mode=0o700,exist_ok=True)
        check(not folder.is_symlink() and not (folder.stat().st_mode & 0o077))
    blob = raw.encode('utf8')
    target = folder / (hashlib.sha256(blob).hexdigest()+'.csv')
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        staged = Path(tmp)/'data'
        with staged.open('xb') as stream:
            os.fchmod(stream.fileno(),0o600)
            stream.write(blob)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(staged,target)
        except FileExistsError:
            check(not target.is_symlink() and target.is_file() and read_file(target,jobs.LIMIT)==blob)
    return target


def submit(client,user,password,kind,target):
    receipt = target.with_suffix('.submitted')
    if receipt.exists():
        check(not receipt.is_symlink() and receipt.is_file())
        return int(read_file(receipt,32))
    check(user and password and kind in ('payments','refunds'))
    with client.session(user,password=password) as identity:
        check(identity.get('role')=='finance')
        check(client.request('/api/finance-control').get('dual')==1)
        check(not target.is_symlink())
        content = read_file(target,jobs.LIMIT)
        check(hashlib.sha256(content).hexdigest()==target.stem)
        result = client.request('/api/jobs/import',headers={'X-CSRF-Token':identity['csrf']},
                                data={'kind':kind,'text':content.decode('utf8'),
                                      'filename':target.name,'review_only':True})
        rid = result.get('pending_approval')
        check(type(rid) is int and rid>0)
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            local = Path(tmp)/'receipt'
            local.write_text(str(rid))
            local.chmod(0o600)
            try:
                os.link(local,receipt)
            except FileExistsError:
                check(not receipt.is_symlink() and read_file(receipt,32)==str(rid).encode())
        return rid


def secret(name):
    path = Path(os.environ[name])
    check(not path.is_symlink() and path.is_file() and not (path.stat().st_mode & 0o077))
    return read_file(path,8192).decode('utf8').rstrip('\r\n')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind',choices=('payments','refunds'))
    parser.add_argument('--start',required=True)
    parser.add_argument('--end',required=True)
    parser.add_argument('--feed')
    parser.add_argument('--submit',action='store_true')
    args = parser.parse_args(argv)
    if args.submit and not args.feed:
        parser.error('--submit 需要指定 --feed')
    try:
        endpoint = os.environ['ERP_SETTLEMENT_GATEWAY_URL']
        rows = collect(args.kind,args.start,args.end,endpoint,secret('ERP_SETTLEMENT_TOKEN_FILE'))
        result = dict(kind=args.kind,count=len(rows),staged=False)
        if rows:
            raw = batch(args.kind,args.start,args.end,rows)
            if args.feed:
                target = stage(args.feed,args.kind,raw)
                result.update(staged=True,sha256=target.stem)
                if args.submit:
                    client = Client(os.environ['ERP_URL'])
                    check(urlsplit(client.base).hostname!=urlsplit(endpoint).hostname)
                    result['submitted_id'] = submit(client,os.environ['ERP_REVIEW_USER'],
                        secret('ERP_REVIEW_PASSWORD_FILE'),args.kind,target)
        print(json.dumps(result))
        return 0
    except Exception:
        # Upstream exceptions may contain full URLs, statements or credentials.
        print('采集或送审未确认，请核对授权、网关分页和金额、待审目录及 ERP 审批记录。',file=sys.stderr)
        return 1


if __name__=='__main__':
    raise SystemExit(main())
