"""Read-only verification summary and drill-down over a local Jackyun sales snapshot."""
from contextlib import closing
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import order_snapshot as snapshot

PAGE_SIZE = snapshot.PAGE_SIZE
JS_MAX_SAFE_INTEGER = (1 << 53) - 1

COMPLETED_STATUS = '9090'
CANCELLED_STATUSES = frozenset(('5010', '5020', '5030'))
ALLOWED_QUERY_KEYS = frozenset(('source', 'view', 'group', 'scope', 'q', 'offset', 'detail', 'until'))
ALLOWED_GROUPS = frozenset(('status', 'product'))
ALLOWED_SCOPES = frozenset(('all', 'completed', 'cancelled', 'other'))

_HEX64_RE = re.compile(r'[0-9a-f]{64}')
_LINE_ID_RE = re.compile(r'JKY-[0-9a-f]{64}')
_STATUS_RE = re.compile(r'[A-Za-z0-9_-]{1,32}')
_DT_RE = re.compile(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}')


def _validate_query(query):
    if not isinstance(query, dict):
        raise ValueError('查询参数必须为字典')
    if set(query) - ALLOWED_QUERY_KEYS:
        raise ValueError('存在未知查询参数')
    if query.get('source') != 'jackyun' or query.get('view') != 'evidence':
        raise ValueError('来源或视图参数无效')

    group = query.get('group', 'status')
    if type(group) is not str or group not in ALLOWED_GROUPS:
        raise ValueError('分组参数无效')

    scope = query.get('scope', 'all')
    if type(scope) is not str or scope not in ALLOWED_SCOPES:
        raise ValueError('状态范围参数无效')

    q = query.get('q', '')
    if type(q) is not str or len(q) > 100 or (q and not q.isprintable()):
        raise ValueError('查询词格式无效')

    offset = query.get('offset', 0)
    if isinstance(offset, str) and re.fullmatch(r'[0-9]{1,6}',offset):
        offset = int(offset)
    if type(offset) is not int or not 0 <= offset <= snapshot.MAX_LINES:
        raise ValueError('分页偏移量无效')

    detail = query.get('detail')
    if detail is not None:
        if type(detail) is not str or not _HEX64_RE.fullmatch(detail):
            raise ValueError('下钻组 ID 格式无效')

    return group, scope, snapshot._fold(q), offset, detail, snapshot.checked_until(query.get('until'))


def _group_id(group, key):
    payload = ['status', key] if group == 'status' else ['product', key[0], key[1]]
    encoded = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def _check_text(value, *, allow_empty=False, max_len=120):
    if type(value) is not str or len(value) > max_len:
        raise ValueError('文本字段格式无效')
    if not value:
        if not allow_empty:
            raise ValueError('文本字段不能为空')
        return
    if value.strip() != value or not value.isprintable():
        raise ValueError('文本字段格式无效')


def _validate_row(row):
    line_id, order_no, sku, goods_name, ordered_at, status, qty, amount_cents, words = row
    if type(line_id) is not str or not _LINE_ID_RE.fullmatch(line_id):
        raise ValueError('明细标识无效')
    _check_text(order_no)
    _check_text(sku, allow_empty=True)
    _check_text(goods_name, allow_empty=True)
    if not sku and not goods_name:
        raise ValueError('商品编码与名称不能同时为空')
    if type(ordered_at) is not str or not _DT_RE.fullmatch(ordered_at):
        raise ValueError('下单时间格式无效')
    dt.datetime.fromisoformat(ordered_at)
    if type(status) is not str or not _STATUS_RE.fullmatch(status):
        raise ValueError('状态码无效')
    if type(qty) is not int or not 1 <= qty <= 999999999:
        raise ValueError('销售件数无效')
    if amount_cents is not None and (type(amount_cents) is not int or not 0 <= amount_cents <= 10**13):
        raise ValueError('行金额无效')
    if type(words) is not str:
        raise ValueError('检索索引无效')


def _scope_matches(scope, status):
    if scope == 'all':
        return True
    if scope == 'completed':
        return status == COMPLETED_STATUS
    if scope == 'cancelled':
        return status in CANCELLED_STATUSES
    return status != COMPLETED_STATUS and status not in CANCELLED_STATUSES


class _Bucket:
    """Accumulator enforcing JS safe integer precision for order-line aggregates."""

    __slots__ = ('orders', 'lines', 'qty', 'amount_cents', 'unknown_amounts')

    def __init__(self):
        self.orders = set()
        self.lines = 0
        self.qty = 0
        self.amount_cents = 0
        self.unknown_amounts = 0

    def add(self, order_no, qty, amount_cents):
        self.orders.add(order_no)
        self.lines += 1
        self.qty += qty
        if self.qty > JS_MAX_SAFE_INTEGER:
            raise ValueError('件数超出 JS 安全精度')
        if amount_cents is None:
            self.unknown_amounts += 1
        else:
            self.amount_cents += amount_cents
            if self.amount_cents > JS_MAX_SAFE_INTEGER:
                raise ValueError('金额超出 JS 安全精度')

    def to_dict(self):
        return {
            'orders': len(self.orders),
            'lines': self.lines,
            'qty': self.qty,
            'amount_cents': None if self.unknown_amounts else self.amount_cents,
            'unknown_amounts': self.unknown_amounts,
        }


def _scan_snapshot(db, group, scope, term, offset, detail, cutoff):
    metas = db.execute(
        'SELECT format, start, end, observed_at, size, excluded FROM snapshot'
    ).fetchmany(2)
    if len(metas) != 1:
        raise ValueError('快照元信息缺失或不唯一')
    meta = metas[0]
    fmt, start, end_str, observed_at, expected_size, excluded = meta
    if fmt != snapshot.FORMAT:
        raise ValueError('快照格式不匹配')
    if type(excluded) is not int or not 0 <= excluded <= snapshot.MAX_ORDERS:
        raise ValueError('排除订单数无效')
    if type(expected_size) is not int or not 0 <= expected_size <= snapshot.MAX_LINES:
        raise ValueError('快照行数无效')
    _, end_dt = snapshot._window(start, end_str, observed_at)

    summary = _Bucket()
    completed = _Bucket()
    cancelled = _Bucket()
    groups = {}
    selected = None
    skipped = set()
    rows = []
    seen_rows = 0

    # The latest index keeps drill-down pagination stable without buffering every line.
    ordering = ' ORDER BY ordered_at DESC,order_no,line_id' if detail else ''
    cursor = db.execute('SELECT ' + ','.join(snapshot.COLUMNS) + ',words FROM lines' + ordering)
    for row in cursor:
        seen_rows += 1
        if seen_rows > expected_size:
            raise ValueError('快照明细行数与元信息不一致')
        _validate_row(row)
        line_id, order_no, sku, goods_name, ordered_at, status, qty, amount_cents, words = row

        if cutoff and ordered_at > cutoff:
            continue
        if term and term not in words:
            continue

        if status == COMPLETED_STATUS:
            completed.add(order_no, qty, amount_cents)
        elif status in CANCELLED_STATUSES:
            cancelled.add(order_no, qty, amount_cents)

        if not _scope_matches(scope, status):
            continue

        key = status if group == 'status' else (sku, goods_name)
        if detail:
            if selected is None and key not in skipped:
                if _group_id(group, key) == detail:
                    selected = key
                else:
                    skipped.add(key)
            if key != selected:
                continue
            if offset <= summary.lines < offset + PAGE_SIZE:
                rows.append(dict(zip(snapshot.COLUMNS[1:],row[1:-1])))
        else:
            if key not in groups:
                groups[key] = _Bucket()
            groups[key].add(order_no, qty, amount_cents)
        summary.add(order_no, qty, amount_cents)

    if seen_rows != expected_size:
        raise ValueError('快照明细行数与元信息不一致')

    if detail:
        total = summary.lines
    else:
        total = len(groups)
        keys = sorted(groups, key=lambda k: (-groups[k].qty, k))
        for key in keys[offset:offset + PAGE_SIZE]:
            entry = {'status':key} if group == 'status' else {'sku':key[0], 'goods_name':key[1]}
            rows.append(dict(entry, id=_group_id(group,key), **groups[key].to_dict()))

    return {
        'state': 'stale' if snapshot._now() - end_dt > snapshot.STALE_AFTER else 'ready',
        'start': start,
        'end': end_str,
        'observed_at': observed_at,
        'excluded_orders': excluded,
        'summary': summary.to_dict(),
        'completed': completed.to_dict(),
        'cancelled': cancelled.to_dict(),
        'rows': rows,
        'total': total,
        'next_offset': offset + PAGE_SIZE if offset + PAGE_SIZE < total else None,
    }


def read(path, query):
    """Read and aggregate verified Jackyun sales evidence from a local immutable sqlite3 snapshot."""
    group, scope, term, offset, detail, cutoff = _validate_query(query)
    out = {
        'source': 'jackyun',
        'state': 'unavailable',
        'start': None,
        'end': None,
        'observed_at': None,
        'excluded_orders': None,
        'summary': None,
        'completed': None,
        'cancelled': None,
        'rows': [],
        'total': None,
        'offset': offset,
        'limit': PAGE_SIZE,
        'next_offset': None,
    }
    if path is None or path == '':
        return out
    try:
        target = Path(path)
        if target.is_symlink():
            raise ValueError('无效快照路径')
        if not target.exists():
            return out
        if not target.is_file():
            raise ValueError('快照路径不是文件')
        uri = target.absolute().as_uri() + '?mode=ro&immutable=1'
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            out.update(_scan_snapshot(db, group, scope, term, offset, detail, cutoff))
    except (sqlite3.Error, OSError, ValueError, TypeError, OverflowError):
        out['state'] = 'error'
    return out
