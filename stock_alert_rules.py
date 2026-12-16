"""Inventory exceptions for the full catalog, mirroring ui-preview/src/stockSummary.js."""
from collections import defaultdict
from decimal import Decimal, localcontext
import json
import re

from inventory_display import with_display_units


def _text(value):
    if isinstance(value, str):
        return value.strip()
    return str(value) if type(value) is int and abs(value) < 2**53 else ''


def _quantity(value, *, available=False):
    """The catalog stores usable quantities as integers, current and locked can be decimal."""
    if type(value) is int:
        return value if abs(value) < 2**53 else None
    if not isinstance(value, (str, float, Decimal)):
        return None
    text = str(value).strip()
    if available and isinstance(value, str) and not re.fullmatch('-?[0-9]+', text):
        return None
    if not re.fullmatch(r'-?[0-9]{1,16}(?:\.[0-9]{1,16})?', text):
        return None
    n = Decimal(text)
    if available:
        return int(n) if n == int(n) and abs(n) < 2**53 else None
    return n


def _display(n):
    if n is None:
        return None
    if n == int(n):
        return int(n) if abs(n) < 2**53 else str(int(n))
    return format(n, 'f').rstrip('0').rstrip('.')


def _reason(available, current, locked):
    if current is not None and current < 0:
        return '现存为负'
    if current is None or locked is None:
        return '现存或锁定未提供'
    if locked < 0 or current - locked != available:
        return '请核对可用量'
    return '现存为零，仍有锁定' if current == 0 else '锁定超过现存'


def _classify(rows, threshold, incomplete, verified_ids):
    issues = []
    warehouses = set()
    verified_rows = set()
    active = invalid_lock = False
    totals = [0, 0, 0]
    for row in rows:
        wh = _text(row.get('warehouseId'))
        if wh:
            warehouses.add(wh)
        available = _quantity(row.get('useQuantity'), available=True)
        current = _quantity(row.get('currentQuantity'))
        locked = _quantity(row.get('lockedQuantity'))
        qid = _text(row.get('quantityId'))
        if (qid and qid in verified_ids and _text(row.get('skuBarcode'))
                and all(n is not None and n >= 0 for n in (available, current, locked))
                and current - locked == available):
            verified_rows.add(qid)
        if (available is not None and available < 0) or (current is not None and current < 0):
            issues.append(dict(warehouse=_text(row.get('warehouseName')) or _text(row.get('warehouseCode')) or wh,
                               warehouse_id=wh, available=_display(available), current=_display(current),
                               locked=_display(locked), reason=_reason(available, current, locked)))
        if locked is not None and locked < 0:
            invalid_lock = True
        for i, value in enumerate((available, current, locked)):
            if value is not None and value > 0:
                active = True
            if value is None:
                totals[i] = None
            elif totals[i] is not None:
                totals[i] += value

    if incomplete or len(warehouses) != len(rows):
        totals = [None, None, None]
    net = totals[0]
    if net is None:
        status = 'unknown'
    elif net < 0:
        status = 'deficit'
    elif invalid_lock:
        status = 'unknown'
    elif net == 0:
        status = 'out' if active or issues else 'empty'
    else:
        status = 'low' if net <= threshold else 'normal'
    recoverable = status == 'normal' and net > 10 and not issues and len(verified_rows) == len(rows)
    return status, totals, issues, sorted(warehouses), recoverable


def _labels(row):
    name = _text(row.get('goodsName'))
    if row.get('displayUnit') == '个':
        spec = row['displaySpec']
        name = re.sub(spec.split()[0] + r'\s*ml\b', '', name, flags=re.I | re.ASCII).strip()
        return name, spec, '个'
    return name, _text(row.get('skuName')), _text(row.get('unitName'))


def evaluate(report, threshold=10):
    """Project the loaded inventory catalog to a JSON-safe, per-SKU alert snapshot.

    A negative warehouse is independent of the net status. Unknown keys can have
    warehouse issues and must never be interpreted as confirmed recoveries.
    Candidates require all warehouses verified in this run. Callers must still
    match the previous alert and its warehouse set before announcing recovery.
    """
    if (not isinstance(report, dict) or report.get('kind') != 'inventory'
            or not isinstance(report.get('rows'), list) or not report['rows']
            or not all(isinstance(row, dict) for row in report['rows'])):
        raise ValueError('预警需要完整的库存快照')
    if type(threshold) not in (int, str) or not re.fullmatch('[0-9]{1,9}', str(threshold)):
        threshold = 10
    threshold = int(threshold)
    # Never take display-unit overrides from the source, only from the ERP configuration.
    rows = [row if 'displayUnit' not in row and 'displaySpec' not in row else
            {k: v for k, v in row.items() if k not in ('displayUnit', 'displaySpec')}
            for row in report['rows']]
    groups = defaultdict(list)
    for index, row in enumerate(with_display_units(dict(report, rows=rows))['rows']):
        identity = [_text(row.get(k)) for k in ('ownerId', 'skuId', 'unitName')]
        if all(identity):
            key = json.dumps(identity, ensure_ascii=False, separators=(',', ':'))
        else:
            quantity_id = _text(row.get('quantityId'))
            key = 'unresolved-id-' + quantity_id if quantity_id else 'unresolved-' + str(index)
            if key in groups:
                key = 'unresolved-' + str(index)
        groups[key].append(row)
    stats = dict(total=len(groups), positive=0, alerts=0, deficit=0, negative=0,
                 out=0, low=0, unknown=0, empty=0, normal=0)
    check = report.get('hot_check')
    ids = check.get('verified_ids') if isinstance(check, dict) and check.get('state') == 'complete' else None
    verified_ids = {_text(qid) for qid in ids} if isinstance(ids, list) else set()
    unknown, alerts, recovered_candidates = [], {}, {}
    with localcontext() as context:
        context.prec = 40  # 16 integral and 16 decimal places, across up to 15,000 rows.
        for key, group in sorted(groups.items()):
            status, totals, issues, warehouses, recoverable = _classify(
                group, threshold, key.startswith('unresolved-'), verified_ids)
            stats[status] += 1
            if status == 'unknown':
                unknown.append(key)
            if totals[0] is not None and totals[0] > 0:
                stats['positive'] += 1
            if issues:
                stats['negative'] += 1
            if issues or status in ('deficit', 'low', 'out'):
                bucket = alerts
            elif recoverable:
                bucket = recovered_candidates
            else:
                continue
            first = group[0]
            name, spec, unit = _labels(first)
            bucket[key] = dict(goods_no=_text(first.get('goodsNo')), name=name, spec=spec,
                               barcode=_text(first.get('skuBarcode')), unit=unit, status=status,
                               available=_display(totals[0]), current=_display(totals[1]),
                               locked=_display(totals[2]), warehouses=warehouses,
                               issues=sorted(issues, key=lambda i: i['warehouse_id']))
    stats['alerts'] = len(alerts)
    return dict(stats=stats, alerts=alerts, recovered_candidates=recovered_candidates,
                unknown=unknown, keys=sorted(groups))
