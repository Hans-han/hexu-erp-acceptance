"""One-way Feishu inventory alerts. No ERP session, Jackyun credentials or AI."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
import uuid

from feishu_cards import button
from inventory_catalog import ts
from jackyun_report import _write_atomic, load_report
from stock_alert_rules import evaluate
from stock_refresh import _read_receipt, _receipt, RUN_TIMEOUT

MAX_AGE = 4 * 3600
RANK = {'unknown': 0, 'normal': 0, 'low': 1, 'out': 2, 'deficit': 3}
LABEL = {'unknown': '合计未知', 'normal': '分仓异常', 'low': '库存偏低', 'out': '可用耗尽', 'deficit': '合计为负'}
SOURCE = '库存同步未完成或已超过 4 小时。请查 ERP 同步记录，暂不更新库存预警。'
PREFIX = 'ERP_STOCK_FEISHU_'


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def snapshot(path, owner, now):
    """Fence the read with the local collector's receipts. Never run the collector."""
    receipt = _receipt(path)
    try:
        first = _read_receipt(receipt)
        if not first or first['at'] > now:
            return 'unavailable'
        state = first['state']
        if state == 'running' and 0 <= now - first['start'] <= RUN_TIMEOUT * 10**9:
            return 'busy'
        if state not in ('complete', 'recent'):
            return 'unavailable'
        report = load_report(path)
        if _read_receipt(receipt) != first:
            return 'busy'
        hot = report.get('hot_check', {})
        if report.get('kind') != 'inventory' or hot.get('state') != 'complete':
            return 'unavailable'
        end, seen, verified = [int(ts(t).timestamp()) for t in
                               (report['end'], report['observed_at'], hot['attempted_at'])]
        if (not now // 10**9 - MAX_AGE <= end <= seen <= verified <= first['at'] // 10**9
                or (state == 'complete' and seen < first['start'] // 10**9)):
            return 'unavailable'
        owners = {row['ownerId'] for row in report['rows']}
        if len(owners) != 1 or (owner and digest(owners.pop()) != owner):
            return 'unavailable'
        return report
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return 'unavailable'


def plain(content):
    return dict(tag='div', text=dict(tag='plain_text', content=content))


def card(origin, title, color, lines):
    url = origin + '/#stock-alerts'
    return {'schema': '2.0',
            'config': {'enable_forward': False, 'width_mode': 'default',
                       'summary': {'content': '禾序 ERP · ' + title}},
            'header': {'template': color, 'title': {'tag': 'plain_text', 'content': '禾序 · ' + title}},
            'body': {'elements': [*(plain(line) for line in lines),
                                  dict(tag='column_set', flex_mode='none',
                                       columns=[button('查看库存预警', url, True)])]}}


def example(origin):
    return card(origin, '联调测试', 'orange', ['通道测试 · 不含业务数据，无需处理。',
        '正式提醒会列出库存变化、核对时间和最多 4 款商品。'])


def details(label, item):
    name = item['name'][:24] or '未命名商品'
    ident = item['goods_no'] or item['barcode']
    spec = item['spec'][:14] if item['spec'] != '默认规格' else ''
    text = f"{label} · {name} {spec}  {ident[:24]}"
    qty = item['available']
    text += '\n合计可用 ' + (f"{qty:,} {item['unit'][:6]}" if type(qty) is int else '未知')
    if item['issues']:
        wh = item['issues'][0]
        value = wh['available'] if wh['available'] is not None else '未知'
        text += f" ｜ {wh['warehouse'][:16]} 可用 {value} · {wh['reason']}"
        if len(item['issues']) > 1:
            text += f" 等 {len(item['issues'])} 仓"
    return text


def project(previous, report, origin):
    """Return prospective baseline + one card, without mutating committed state."""
    if report == 'busy':
        return previous, None
    if report == 'unavailable' or ('end' in previous and ts(report['end']) < ts(previous['end'])):
        if previous.get('interrupted'):
            return previous, None
        return dict(previous, interrupted=True, confirming=[]), card(origin, '请检查库存同步', 'orange', [SOURCE])
    view = evaluate(report)
    active = previous.get('active', {}).copy()
    new, worse, resolved, changes = 0, 0, 0, []
    for key, row in view['alerts'].items():
        token = digest(key)
        prior = active.get(token)
        rank = RANK[row['status']]
        issues = sorted(i['warehouse_id'] for i in row['issues'])
        if not prior or rank > prior['rank'] or set(issues).difference(prior['issues']):
            if prior:
                worse += 1
            else:
                new += 1
            changes.append((rank, details(LABEL[row['status']], row)))
        if prior:
            rank = max(rank, prior['rank'])
            issues = sorted(set(issues).union(prior['issues']))
        warehouses = set(row['warehouses'])
        if prior:
            warehouses.update(prior['warehouses'])
        active[token] = dict(rank=rank, issues=issues, warehouses=sorted(warehouses))
    confirming = []
    for key, row in view['recovered_candidates'].items():
        token = digest(key)
        if token in active and set(active[token]['warehouses']).issubset(row['warehouses']):
            # Require two distinct consecutive readings. Polling one file again
            # cannot turn a transient rise above the threshold into a recovery.
            if token not in previous.get('confirming', ()) or previous.get('end') == report['end']:
                confirming.append(token)
                continue
            del active[token]
            resolved += 1
            changes.append((-1, details('已恢复', row)))

    after = dict(active=active, end=report['end'], confirming=confirming)
    restored = previous.get('interrupted')
    if not changes and not restored:
        return after, None
    if new or worse:
        title = '库存预警'
        color = 'red' if max(i[0] for i in changes) >= 2 else 'orange'
    else:
        title = '库存同步恢复' if restored else '库存恢复提醒'
        color = 'green'
    stats = view['stats']
    lines = [('同步恢复 · ' if restored else '') +
             f'新增 {new} 款　升级 {worse} 款　恢复 {resolved} 款',
             f"当前预警 {stats['alerts']} 款 · 合计负数 {stats['deficit']} · 耗尽 {stats['out']} · "
             f"偏低 {stats['low']} · 分仓异常 {stats['negative']}（可重叠）"]
    changes.sort(key=lambda entry: -entry[0])
    lines.extend(line for _, line in changes[:4])
    hot = report['hot_check']
    lines.append(f"北京时间 {hot['attempted_at']} · 复核活跃条码 {hot['checked_barcodes']} 个\n"
                 "低库存为可用 1 至 10。非全量实时盘点，点击查看最新快照。")
    return after, card(origin, title, color, lines)


def save(file, record):
    _write_atomic(file, json.dumps(record, separators=(',', ':')).encode())
    fd = os.open(file.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def settings():
    app, chat, origin, owner = [os.getenv(PREFIX + k, '') for k in ('APP_ID', 'CHAT_ID', 'ORIGIN', 'OWNER_SHA256')]
    if (not re.fullmatch(r'cli_[a-zA-Z0-9]{8,64}', app)
            or not re.fullmatch(r'oc_[a-zA-Z0-9]{32}', chat)
            or not re.fullmatch(r'https://[a-zA-Z0-9][a-zA-Z0-9.-]*[a-zA-Z0-9]', origin)
            or not re.fullmatch('[0-9a-f]{64}', owner)):
        raise ValueError('请核对应用、群、ERP 站点与库存货主配置')
    return app, chat, origin, owner


def run(args):
    if args.example:
        return example('https://example.invalid')
    path = os.getenv('ERP_JKY_INVENTORY_FILE', '')
    if args.preview:
        data = snapshot(path, '', time.time_ns())
        if not isinstance(data, dict):
            raise ValueError('快照未就绪，无法预览')
        return dict(owner_sha256=digest(data['rows'][0]['ownerId']), stats=evaluate(data)['stats'],
                    observed=data['observed_at'])
    app, chat, origin, owner = settings()
    from stock_alert_lark import preflight, send_card
    if args.check:
        preflight(app, chat)
        send_card(chat, example(origin), str(uuid.uuid4()), dry_run=True)
        return dict(status='dry-run')
    root = Path(os.environ.get(PREFIX + 'STATE', str(Path.home() / '.local/state/hexu-stock')))
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink() or root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
        raise ValueError('预警状态目录应为专用账号所有且权限为 0700')
    file = root / (digest('|'.join([app, chat, owner])) + '.json')
    with file.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        record = json.loads(file.read_text()) if file.exists() else dict(baseline={})
        pending = record.get('pending')
        if args.status:
            return dict(pending=pending and pending['id'], last=record.get('last'),
                        interrupted=bool(record['baseline'].get('interrupted')), end=record['baseline'].get('end'))
        if args.resolve:
            if not pending or pending['id'] != args.event_id:
                raise ValueError('没有匹配的待核消息')
            if args.resolve == 'received':
                record.update(baseline=pending['after'], last=dict(id=pending['id'], result='manual'))
            del record['pending']
            save(file, record)
            return dict(status='resolved', decision=args.resolve)
        if os.getenv(PREFIX + 'ENABLED') != '1' or os.getenv('ERP_DEMO', '0') != '0' or not path:
            raise ValueError('正式预警尚未启用或未设置库存路径')
        if pending:
            raise ValueError('有消息未确认，先核对接收群和 --status')
        data = snapshot(path, owner, time.time_ns())
        after, message = project(record['baseline'], data, origin)
        if not message:
            if after != record['baseline']:
                save(file, dict(record, baseline=after))
            return dict(status='busy' if data == 'busy' else 'quiet')
        preflight(app, chat)
        # Membership checks may span several pages while the catalog rotates.
        if snapshot(path, owner, time.time_ns()) != data:
            return dict(status='busy')
        event_id = str(uuid.uuid4())
        # Once the bot call could have left the host, only a receipt or a human
        # check can advance the baseline. Never retry an ambiguous delivery.
        save(file, dict(record, pending=dict(id=event_id, after=after)))
        mid = send_card(chat, message, event_id)
        save(file, dict(baseline=after, last=dict(id=event_id, message_id=mid, at=int(time.time()))))
        return dict(status='accepted', event=event_id)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    for name in ('example', 'check', 'preview', 'once', 'status'):
        group.add_argument('--' + name, action='store_true')
    group.add_argument('--resolve', choices=['received', 'not-received'])
    parser.add_argument('--event-id')
    args = parser.parse_args()
    try:
        print(json.dumps(run(args), ensure_ascii=False))
    except (OSError, ValueError, TypeError, LookupError, RecursionError):
        print('预警任务未完成，请核对专用配置、库存快照和 --status，再运行 --check。', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
