"""Maintain a single-owner read-only inventory snapshot from complete pages.

There is deliberately no unbounded network query here. An operator supplies
the verified initialization once. Incremental scans never replace the catalog
with a single page or interpret a missing row as a deletion.
"""
import argparse
import datetime as dt
import json
from decimal import Decimal
import os
from pathlib import Path
import re
import subprocess
import sys
from jackyun_report import BJ_TZ, METHOD, TIME_FORMAT, TEXT_KEYS, _parse_qty, load_report, publish

PAGE_SIZE = 100
MAX_PAGES = 20
MAX_ITEMS = 15000


def now():
    return dt.datetime.now(BJ_TZ).replace(microsecond=0)


def ts(value):
    if not isinstance(value, str) or len(value) != 19:
        raise ValueError('需要北京时间')
    return dt.datetime.strptime(value, TIME_FORMAT).replace(tzinfo=BJ_TZ)


def normalize(raw):
    if not isinstance(raw, dict):
        raise ValueError('明细格式无效')
    row = {}
    for key in ('quantityId', 'ownerId', 'warehouseId', 'skuId'):
        v = raw.get(key)
        if type(v) not in (int, str) or not re.fullmatch('[0-9]{1,32}', str(v)):
            raise ValueError('缺少稳定的库存或归属编号')
        row[key] = str(v)
    for key in (*TEXT_KEYS, 'unitName', 'ownerName'):
        v = raw.get(key)
        if v is None:
            v = ''
        if not isinstance(v, str) or len(v) > 512:
            raise ValueError('库存文字无效')
        row[key] = ''.join(c if c.isprintable() else ' ' for c in v).strip()
    if not row['ownerName'] or raw.get('useQuantity') is None:
        raise ValueError('缺少货主或正品可用量')
    row['useQuantity'] = _parse_qty(raw['useQuantity'])
    current = raw.get('currentQuantity')
    if isinstance(current, str):
        current = current.strip() or None
    if current is not None:
        if not re.fullmatch(r'-?[0-9]{1,16}(?:[.][0-9]{1,16})?', str(current)):
            raise ValueError('当前库存格式无效')
        value = Decimal(str(current))
        current = _parse_qty(value) if value == value.to_integral_value() else format(value, 'f')
    row['currentQuantity'] = current
    return row


def dimension(row):
    return row['ownerId'], row['warehouseId'], row['skuId']


def validate_catalog(obj):
    if not isinstance(obj, dict) or obj.get('kind') != 'inventory':
        raise ValueError('库存快照类型无效')
    start, end, observed = (ts(obj.get(k)) for k in ('start', 'end', 'observed_at'))
    items, changed = obj.get('rows'), obj.get('changed')
    if not start <= end <= observed <= now() or not isinstance(items, list) or not 0 < len(items) <= MAX_ITEMS:
        raise ValueError('快照时间或记录数量无效')
    if type(changed) != int or not 0 <= changed <= len(items):
        raise ValueError('变动数无效')
    rows = [normalize(r) for r in items]
    if len({(r['ownerId'], r['ownerName']) for r in rows}) != 1:
        raise ValueError('货主不一致')
    if len({r['quantityId'] for r in rows}) != len(rows) or len({dimension(r) for r in rows}) != len(rows):
        raise ValueError('发现重复库存记录')
    return dict(kind='inventory', start=obj['start'], end=obj['end'], observed_at=obj['observed_at'],
                changed=changed, rows=rows)


def merge_snapshot(previous, batch):
    start, end = batch['start'], batch['end']
    if previous is None:
        if start != end:
            raise ValueError('初始水位应为初始化开始时间')
        init_start, merged = start, {}
    else:
        prev = validate_catalog(previous)
        if not ts(prev['start']) <= ts(start) <= ts(prev['end']) < ts(end) <= ts(start) + dt.timedelta(days=1):
            raise ValueError('增量时间不连续或超出范围')
        init_start = prev['start']
        merged = {r['quantityId']: r for r in prev['rows']}
    seen, changed = set(), 0
    for raw in batch['rows']:
        row = normalize(raw)
        key = row['quantityId']
        if key in seen:
            raise ValueError('批次内主键重复')
        seen.add(key)
        old = merged.get(key)
        if old and (dimension(row) != dimension(old) or row['ownerName'] != old['ownerName']
                    or (old['unitName'] and row['unitName'] != old['unitName'])):
            raise ValueError('同一记录的归属或单位变化')
        if old != row:
            merged[key] = row
            changed += 1
    return validate_catalog(dict(kind='inventory', start=init_start, end=end, observed_at=batch['observed_at'],
                                 rows=list(merged.values()), changed=changed))


def refresh(previous, fetch):
    prev = validate_catalog(previous)
    # Overlap the last successful interval to handle timestamp boundaries.
    last = ts(prev['end'])
    start = max(ts(prev['start']), last - dt.timedelta(minutes=2))
    end = min(now() - dt.timedelta(seconds=60), start + dt.timedelta(hours=23))
    if end <= last:
        return prev
    batch = dict(start=start.strftime(TIME_FORMAT), end=end.strftime(TIME_FORMAT), rows=[])
    for index in range(MAX_PAGES):
        reply = fetch(dict(gmtModifiedStart=batch['start'], gmtModifiedEnd=batch['end'],
                           pageIndex=index, pageSize=PAGE_SIZE))
        if not isinstance(reply, dict) or str(reply.get('code')) != '200':
            raise ValueError('库存查询未成功')
        rows = reply['result']['data']['goodsStockQuantity']
        if not isinstance(rows, list) or len(rows) > PAGE_SIZE:
            raise ValueError('库存列表格式无效')
        batch['rows'].extend(rows)
        if len(rows) < PAGE_SIZE:
            batch['observed_at'] = now().strftime(TIME_FORMAT)
            return merge_snapshot(prev, batch)
    raise ValueError('增量分页未完成，保留原快照')


def run(args):
    expiry = ts(args.until)
    if now() > expiry:
        print('库存查询授权期已结束，保留上次快照')
        return
    path = Path(args.catalog)
    prev = load_report(path)
    credentials = json.loads((Path(os.environ['CREDENTIALS_DIRECTORY']) / 'app.json').read_text())
    env = dict(HOME='/nonexistent', LANG='C.UTF-8', PATH='/usr/bin:/bin',
               JKY_APP_KEY=credentials['app_key'], JKY_APP_SECRET=credentials['app_secret'])
    if not env['JKY_APP_KEY'] or not env['JKY_APP_SECRET']:
        raise ValueError('缺少库存凭证')

    def fetch(params):
        if now() > expiry:
            raise ValueError('已到截止时间')
        p = subprocess.run([args.cli, 'api', 'call', '--method', METHOD, '--json', json.dumps(params)],
                           env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=35, check=True)
        if len(p.stdout) > 24000000:
            raise ValueError('响应过大')
        return json.loads(p.stdout, parse_float=Decimal)

    result = refresh(prev, fetch)
    if result['end'] != prev['end']:
        publish(path, result, group_read=True)
    print('inventory through', result['end'], 'rows', len(result['rows']), 'changed', result['changed'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='仅增量查询库存。需已有本账套的完整初始快照。')
    parser.add_argument('--catalog', required=True)
    parser.add_argument('--cli', required=True)
    parser.add_argument('--until', required=True)
    try:
        run(parser.parse_args())
    except Exception as exc:
        print('库存增量未发布，请检查调用额度、授权和数据完整性', type(exc).__name__, file=sys.stderr)
        raise SystemExit(1)
