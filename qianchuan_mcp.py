"""Read-only Qianchuan MCP. Never infer eligible spend or material quality."""
import datetime as dt
import json
import http.client
import io
import subprocess
import sys
import time
import re
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import ads
import platform_auth
import qianchuan_import as stage
from platform_auth import CenterError
from sync_cycle import SHANGHAI

INFO = 'advertiser_public_info_v2'
REPORT = 'qianchuan_report_uni_promotion_get_v1'
URL = 'https://open.oceanengine.com/qianchuan/mcp'
BATCH_SIZE = 50
MAX_BOUND_ACCOUNTS = 200
CONCURRENCY = 3


def validate(cfg):
    ids = cfg.get('account_ids')
    if (set(cfg) != {'channel','account_ids'} or cfg['channel'] != 'qianchuan_mcp'
            or not isinstance(ids, list) or len(ids) > BATCH_SIZE
            or not all(stage._valid_id(i) for i in ids) or len(set(ids)) != len(ids)):
        raise CenterError('请填写最多 50 个不重复的千川投放 ID 字符串，或用空列表选择已绑定账户')


def validate_key(secret):
    if not isinstance(secret, str) or not re.fullmatch('[a-zA-Z0-9._~-]{16,512}', secret):
        raise CenterError('请填写有效的千川 MCP API Key')


class MacHTTPS:
    """System resolver on macOS. Headers including credentials only travel on stdin."""
    def __init__(self, host, timeout):
        if host != 'open.oceanengine.com':
            raise ValueError
        self.timeout = timeout

    def request(self, method, path, body, headers):
        if method != 'POST' or path != '/qianchuan/mcp':
            raise ValueError
        lines = ''.join(f'{name}: {value}\n' for name,value in headers.items())
        result = subprocess.run([
            '/usr/bin/curl', '-q', '-sS', '--max-time', str(self.timeout),
            '--max-filesize', str(platform_auth.LIMIT), '--suppress-connect-headers',
            '-i', '-H', '@-', '--data-binary', body, URL],
            input=lines.encode('ascii'), capture_output=True, timeout=self.timeout+1)
        if result.returncode:
            raise OSError('千川网络请求失败')
        self.response = io.BytesIO(result.stdout)

    def getresponse(self):
        stream = self.response
        stream.status = int(stream.readline().split()[1])
        stream.getheader = http.client.parse_headers(stream).get
        return stream

    def close(self):
        if hasattr(self, 'response'):
            self.response.close()


def connect(secret):
    validate_key(secret)
    config = json.dumps({'url':URL, 'headers':{'Access-Token':secret}})
    return platform_auth.open_session(config, budget=240, request_timeout=25,
                                      transport=MacHTTPS if sys.platform=="darwin" else None)


def read(post, name, args, rpc_id):
    if name not in (INFO, REPORT):
        raise CenterError('未开放此工具')
    for delay in (0, 3, 9):
        if delay:
            time.sleep(delay)
        result = post('tools/call', {'name':name, 'arguments':args}, rpc_id + delay * 100)
        payload = result.get('structuredContent')
        if not isinstance(payload,dict) or payload.get('code') != 40100:
            break
    else:
        raise CenterError('千川接口限流，已延迟重试两次，请稍后重试')
    if result.get('isError'):
        raise CenterError('平台调用失败，请检查千川工具权限')
    obj = result.get('structuredContent')
    if obj is None:
        parts = result.get('content')
        if not isinstance(parts, list) or len(parts)!=1 or parts[0].get('type')!='text':
            raise CenterError('千川报表响应格式异常')
        obj = json.loads(parts[0]['text'], parse_float=Decimal)
    if type(obj.get('code')) is not int or obj['code'] != 0:
        raise CenterError('千川查询失败，请检查广告主 ID、授权范围与调用额度')
    return obj['data']


def companies(post, ids, rpc_id=2):
    data = read(post, INFO, {'advertiser_ids':list(map(int,ids))}, rpc_id)
    if not isinstance(data,list) or len(data)!=len(ids):
        raise CenterError('平台未返回完整账户资料，已停止同步')
    by_id = {str(r['id']):r['company'] for r in data}
    if set(by_id)!=set(ids) or not all(isinstance(c,str) and c.strip() for c in by_id.values()):
        raise CenterError('平台账户或主体缺失，已停止同步')
    return by_id


def daily(post, account, day, rpc_id):
    data = read(post, REPORT, dict(advertiser_id=int(account), start_date=day+' 00:00:00',
                end_date=day+' 23:59:59', fields=['stat_cost']), rpc_id)
    raw = str(data.get('stat_cost'))
    if not re.fullmatch(r'[0-9]{1,12}(?:\.[0-9]{1,2})?', raw):
        raise CenterError('千川全域金额缺失或精度异常，未按零填充')
    amount = ads.cents(int(Decimal(raw)*100))
    return dict(advertiser_id=account, day=day, cost_cents=amount)


def run(db, config, secret, action, day):
    validate(config)
    if (db.in_transaction or action not in ('test','preview','sync')
            or ads.asday(day) >= dt.datetime.now(SHANGHAI).date()):
        raise CenterError('请选择已结束的北京时间自然日，并在事务外请求')
    ids = config['account_ids'] or stage.mapped_ids(db, day)
    if not ids:
        raise CenterError('请先绑定有效的巨量千川账户')
    if len(ids) > MAX_BOUND_ACCOUNTS:
        raise CenterError(f'全部已绑定账户超过 {MAX_BOUND_ACCOUNTS} 户，请指定投放账户分次查询')
    batches = [ids[i:i+BATCH_SIZE] for i in range(0, len(ids), BATCH_SIZE)]
    clients = {}
    for i in ids:
        try:
            clients[i] = stage.validate_mapping(db,i,day)
        except ValueError as exc:
            if action != 'test':
                raise CenterError(str(exc)) from None
    # One session and deadline for the whole job. Check every owner before the
    # first spend request. RPC IDs 2..205 leave room for retry offsets 300/900.
    context = '建立千川连接'
    try:
        post = connect(secret)
        remote = {}
        for index, batch in enumerate(batches):
            context = f'第 {index+1}/{len(batches)} 批主体核对'
            remote.update(companies(post, batch, 2 + index))
            if action != 'test':
                for i in batch:
                    if remote[i].strip() != clients[i].strip():
                        raise CenterError(f'尾号 {i[-4:]} 开户主体与 ERP 客户不一致，请核实回款主体，未自动改绑')
        if action == 'test':
            matches = [dict(advertiser_id=i, company=remote[i], customer=clients.get(i),
                            matched=remote[i].strip()==clients.get(i,'').strip()) for i in ids]
            return dict(accounts=len(ids), pending=sum(not m['matched'] for m in matches), matches=matches)
        rows = []
        with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
            for index, batch in enumerate(batches):
                # Queue only one wave so failure cannot dispatch the remaining accounts.
                for offset in range(0, len(batch), CONCURRENCY):
                    wave = batch[offset:offset+CONCURRENCY]
                    jobs = [pool.submit(daily, post, account, day, 2 + len(batches) + len(rows) + n)
                            for n, account in enumerate(wave)]
                    for account, job in zip(wave, jobs):
                        context = f'第 {index+1}/{len(batches)} 批日耗，尾号 {account[-4:]}'
                        rows.append(job.result())
    except CenterError as exc:
        raise CenterError(f'{context}：{exc}') from None
    except Exception:
        raise CenterError(f'{context}：千川请求未完整返回，请检查网络、授权及返回格式') from None
    if sum(r['cost_cents'] for r in rows) > 2**53 - 1:
        raise CenterError('全域消耗合计超出网页安全整数范围，请缩小查询范围')
    if action == 'preview':
        return dict(rows=len(rows), accounts=len(ids), cost_cents=sum(r['cost_cents'] for r in rows))
    try:
        db.execute('BEGIN IMMEDIATE')
        with db:
            if ((not config['account_ids'] and stage.mapped_ids(db, day) != ids)
                    or any(stage.validate_mapping(db,i,day)!=clients[i] for i in ids)):
                raise CenterError('客户映射已变化，请重新预览')
            return stage.apply_daily(db,rows)
    except ValueError as exc:
        raise CenterError(str(exc)) from None
