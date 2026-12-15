"""One complete, read-only Jackyun sales modification window. No CLI or ledger writes."""
from contextlib import closing
import datetime as dt
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import unicodedata

from jackyun_sync import (MAX_LINES, MAX_ORDERS, METHOD, TIME_FORMAT, date_time,
                          id_text, source_key, whole)
from sales_amounts import line_amounts, validate_amounts, MONEY_FIELDS


BJ = dt.timezone(dt.timedelta(hours=8))
STALE_AFTER = dt.timedelta(hours=24)
PAGE_SIZE = 50
# Only the following fields are requested. Headers and raw identifiers never reach the snapshot.
FIELDS = ('tradeId', 'tradeNo', 'tradeTime', 'gmtModified', 'tradeStatus', 'isDelete',
          'chargeCurrencyCode', 'goodsDetail.subTradeId', 'goodsDetail.goodsNo',
          'goodsDetail.goodsName', 'goodsDetail.sellCount',
          *('goodsDetail.' + key for key in MONEY_FIELDS.values()),
          'goodsDetail.isGift', 'goodsDetail.isPlatGift', 'scrollId')
LEGACY_COLUMNS = ('line_id', 'order_no', 'sku', 'goods_name', 'ordered_at', 'status', 'qty', 'amount_cents')
COLUMNS = LEGACY_COLUMNS + ('sale_cents', 'allocated_cents', 'gift')
LEGACY_FORMAT = 'jackyun.sales.window.v1'
FORMAT = 'jackyun.sales.window.v2'


def line_columns(version):
    # Old snapshots cannot establish new line amounts. Do not copy customerTotal.
    if version == LEGACY_FORMAT:
        return ','.join(LEGACY_COLUMNS) + ',NULL AS sale_cents,NULL AS allocated_cents,NULL AS gift'
    if version == FORMAT:
        return ','.join(COLUMNS)
    raise ValueError('销售单快照格式无效')


def _now():
    return dt.datetime.now(BJ).replace(tzinfo=None, microsecond=0)


def _window(start, end, observed_at):
    lower, upper, observed = map(date_time, (start, end, observed_at))
    if not lower <= upper <= observed <= _now() or upper - lower > dt.timedelta(days=7):
        raise ValueError('销售单修改时间须在采集前，跨度不超过 7 天')
    return lower, upper


def _text(value, size=120):
    value = id_text(value)
    if not value.isprintable() or len(value) > size:
        raise ValueError('销售单字段格式不符')
    return value


def _checked_row(row):
    if type(row) is not dict or set(row) != set(COLUMNS):
        raise ValueError('销售单字段不在允许范围内')
    if not isinstance(row['line_id'], str) or not re.fullmatch(r'JKY-[0-9a-f]{64}', row['line_id']):
        raise ValueError('明细标识无效')
    for k in ('order_no', 'sku', 'goods_name', 'status'):
        if k in ('sku','goods_name') and row[k] == '' and (row['sku'] or row['goods_name']):
            continue
        if _text(row[k]) != row[k]:
            raise ValueError('销售单字段格式不符')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', row['status']):
        raise ValueError('销售单状态码无效')
    date_time(row['ordered_at'])
    if type(row['qty']) is not int or not 1 <= row['qty'] <= 999999999:
        raise ValueError('销售件数须为正整数')
    validate_amounts(row)
    return row


def _line(order, item, reference):
    if not isinstance(item, dict):
        raise ValueError('商品行格式无效')
    return _checked_row(dict(
        line_id=source_key(METHOD, reference, _text(item.get('subTradeId'))),
        order_no=_text(order.get('tradeNo')), sku=_text(item['goodsNo']) if item.get('goodsNo') else '',
        goods_name='' if item.get('goodsName') in (None, '') else _text(item['goodsName']),
        ordered_at=order.get('tradeTime'), status=_text(order.get('tradeStatus'), 32),
        qty=whole(item.get('sellCount')),
        **line_amounts(order.get('chargeCurrencyCode'), item)))


def collect(start, end, fetch, *, shop_ids=(), page_size=100):
    """Fetch via an injected reader. Fail closed on partial pages, duplicate IDs or scope drift."""
    lower, upper = _window(start, end, _now().strftime(TIME_FORMAT))
    if type(page_size) is not int or not 1 <= page_size <= 200 or isinstance(shop_ids, (str, bytes)):
        raise ValueError('销售单分页或店铺范围无效')
    shops = {_text(shop) for shop in shop_ids}
    if any(not re.fullmatch(r'[A-Za-z0-9_-]+', shop) for shop in shops):
        raise ValueError('店铺编号格式无效')
    fields = ','.join(FIELDS + (('shopId',) if shops else ()))
    rows, orders, seen = [], set(), set()
    index, cursor, expected, excluded = 0, '', None, 0
    while True:
        request = dict(startModified=start, endModified=end, pageIndex=index, pageSize=page_size,
                       hasTotal=1, fields=fields, scrollId=cursor)
        if shops:
            request['shopIds'] = ','.join(sorted(shops))
        payload = fetch(request)
        if not isinstance(payload, dict) or str(payload.get('code')) != '200':
            raise ValueError('销售单查询失败')
        result = payload.get('result')
        data = result.get('data') if isinstance(result, dict) else None
        if not isinstance(data, dict):
            raise ValueError('销售单响应结构不正确')
        total = whole(data['totalResults']) if 'totalResults' in data else None
        batch = data.get('trades')
        if (total is not None and total > MAX_ORDERS) or (index and expected != total):
            raise ValueError('销售单总数超限或分页过程中发生变化')
        expected = total
        if (not isinstance(batch, list) or len(batch) > page_size or len(orders)+len(batch) > MAX_ORDERS
                or (total is not None and len(batch) != min(page_size, total - len(orders)))):
            raise ValueError('销售单分页不完整')
        for order in batch:
            if not isinstance(order, dict):
                raise ValueError('销售单格式无效')
            if shops and _text(order.get('shopId')) not in shops:
                raise ValueError('销售单店铺超出允许范围')
            reference = _text(order.get('tradeId'))
            modified = date_time(order.get('gmtModified'))
            if reference in orders or not lower <= modified <= upper:
                raise ValueError('订单重复或修改时间超出窗口')
            orders.add(reference)
            if str(order.get('isDelete')).lower() not in ('0', 'false', '否'):
                excluded += 1
                continue
            details = order.get('goodsDetail')
            if not details:
                excluded += 1
                continue
            if not isinstance(details, list) or len(rows) + len(details) > MAX_LINES:
                raise ValueError('销售单明细为空或超限')
            try:
                group = [_line(order, item, reference) for item in details]
            except ValueError:
                excluded += 1
                continue
            for row in group:
                if row['line_id'] in seen:
                    raise ValueError('同一订单存在重复明细')
                seen.add(row['line_id'])
                rows.append(row)
        # Some Jackyun tenants ignore hasTotal. A full page then requires another
        # cursor read, including at MAX_ORDERS. The same cursor may yield new rows.
        if len(orders) == total or (total is None and len(batch) < page_size):
            break
        cursor = data.get('scrollId')
        if not isinstance(cursor, str) or not cursor.strip() or len(cursor) > 4096:
            raise ValueError('销售单缺少下一页游标')
        index += 1
    return dict(start=start, end=end, observed_at=_now().strftime(TIME_FORMAT),
                excluded_orders=excluded, rows=rows)


def _fold(value):
    return unicodedata.normalize('NFKC', value).strip().casefold()


def _values(rows):
    for row in rows:
        _checked_row(row)
        words = '\n'.join(_fold(row[k]) for k in ('order_no', 'sku', 'goods_name'))
        yield (*(row[k] for k in COLUMNS), words)


def publish(path, report, *, group_read=False):
    """Build a disposable database next to the destination. Only a full commit becomes visible."""
    target = Path(path)
    if not str(path).strip() or target.is_symlink():
        raise ValueError('销售单快照路径无效')
    if not isinstance(report, dict) or set(report) - {'excluded_orders'} != {'start', 'end', 'observed_at', 'rows'}:
        raise ValueError('销售单快照字段不符')
    excluded = report.get('excluded_orders', 0)
    if type(excluded) is not int or not 0 <= excluded <= MAX_ORDERS:
        raise ValueError('销售单快照排除行数无效')
    _window(report['start'], report['end'], report['observed_at'])
    rows = report['rows']
    if not isinstance(rows, list) or len(rows) > MAX_LINES:
        raise ValueError('销售单快照明细无效')
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.orders-', suffix='.tmp', dir=target.parent)
    os.close(fd)
    try:
        with closing(sqlite3.connect(name)) as db, db:
            db.execute('CREATE TABLE snapshot (format TEXT, start TEXT, end TEXT, observed_at TEXT, size INTEGER, excluded INTEGER)')
            db.execute('INSERT INTO snapshot VALUES (?,?,?,?,?,?)',
                       (FORMAT, report['start'], report['end'], report['observed_at'], len(rows), excluded))
            db.execute('''CREATE TABLE lines (
                line_id TEXT PRIMARY KEY, order_no TEXT, sku TEXT, goods_name TEXT,
                ordered_at TEXT, status TEXT, qty INTEGER, amount_cents INTEGER,
                sale_cents INTEGER, allocated_cents INTEGER, gift INTEGER, words TEXT)''')
            db.executemany('INSERT INTO lines VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', _values(rows))
            db.execute('CREATE INDEX latest ON lines(ordered_at DESC, order_no, line_id)')
        os.chmod(name, 0o640 if group_read else 0o600)
        os.replace(name, target)
    except sqlite3.IntegrityError:
        raise ValueError('销售单快照中存在重复明细') from None
    finally:
        Path(name).unlink(missing_ok=True)
    return True


def checked_until(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("截止日期须为 YYYY-MM-DD 格式")
    match = re.fullmatch(r"([0-9]{4})-([0-9]{2})-([0-9]{2})", value)
    if match is None:
        raise ValueError("截止日期须为 YYYY-MM-DD 格式")
    year, month, day = (int(part) for part in match.groups())
    try:
        date = dt.date(year, month, day)
    except ValueError:
        raise ValueError("截止日期不是合法日期") from None
    return f"{date.isoformat()} 23:59:59"


def _selection(db, q, cutoff, size, version):
    needle = _fold(q or "")
    clauses = []
    params = []
    if needle:
        clauses.append("instr(words, ?) > 0")
        params.append(needle)
    if cutoff:
        clauses.append("ordered_at <= ?")
        params.append(cutoff)
    clause = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    args = tuple(params)
    if not cutoff and not needle:
        return clause, args, size, None, None
    counts = ['count(*)']
    if cutoff:
        counts.append('count(distinct order_no)')
    # Count after search/date filtering, before pagination. Keep the three meanings independent.
    coverage = None
    if version == FORMAT:
        counts.extend((
            'count(case when sale_cents=0 then 1 end)',
            'count(*) - count(sale_cents)',
            'count(case when amount_cents=0 and sale_cents>0 then 1 end)',
            'count(case when sale_cents=0 and gift=1 then 1 end)',
            'count(*) - count(allocated_cents)',
        ))
    result = db.execute('SELECT ' + ','.join(counts) + ' FROM lines' + clause, args).fetchone()
    if version == FORMAT:
        coverage = dict(zip(('zero_sales', 'unknown_sales', 'terminal_zero_with_sale',
                             'zero_gifts', 'unknown_allocated'), result[-5:]))
    return clause, args, result[0], result[1] if cutoff else None, coverage


def page(path, q='', offset=0, *, until=None):
    """Page over a single immutable file, even while a publisher atomically replaces it."""
    cutoff = checked_until(until)
    if not isinstance(q, str) or len(q) > 100 or (q and not q.isprintable()):
        raise ValueError('订单查询词最多为 100 个可显示字符')
    if isinstance(offset, bool) or not isinstance(offset, (str, int)) or not re.fullmatch(r'[0-9]{1,6}', str(offset)):
        raise ValueError('订单起始行无效')
    offset = int(offset)
    if offset > MAX_LINES:
        raise ValueError('订单起始行超限')
    out = dict(source='jackyun', state='unavailable', start=None, end=None, observed_at=None,
               rows=[], offset=offset, total=None, limit=PAGE_SIZE, next_offset=None)
    if cutoff:
        out.update(until=until, order_count=None)
    if not path:
        return out
    try:
        target = Path(path)
        if target.is_symlink():
            raise ValueError
        if not target.exists():
            return out
        if not target.is_file():
            raise ValueError
        uri = target.absolute().as_uri() + '?mode=ro&immutable=1'
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            db.row_factory = sqlite3.Row
            meta = db.execute('SELECT format,start,end,observed_at,size,excluded FROM snapshot').fetchone()
            if not meta or not 0 <= meta['excluded'] <= MAX_ORDERS:
                raise ValueError
            _, end = _window(meta['start'], meta['end'], meta['observed_at'])
            size = db.execute('SELECT count(*) FROM lines').fetchone()[0]
            if size != meta['size'] or size > MAX_LINES:
                raise ValueError
            clause, args, total, distinct, coverage = _selection(db, q, cutoff, size, meta['format'])
            records = db.execute('SELECT ' + line_columns(meta['format']) + ' FROM lines' + clause +
                                 ' ORDER BY ordered_at DESC,order_no,line_id LIMIT ? OFFSET ?', (*args, PAGE_SIZE, offset))
            rows = [_checked_row(dict(row)) for row in records]
            out['sales_coverage'] = coverage
            out['legacy_amounts'] = meta['format'] == LEGACY_FORMAT
        out.update(state='stale' if _now()-end > STALE_AFTER else 'ready',
                   start=meta['start'], end=meta['end'], observed_at=meta['observed_at'], total=total, rows=rows,
                   excluded_orders=meta['excluded'], next_offset=offset + PAGE_SIZE if offset + PAGE_SIZE < total else None)
        if cutoff:
            out['order_count'] = distinct
    except (sqlite3.Error, OSError, ValueError, TypeError, OverflowError):
        out['state'] = 'error'
    return out
