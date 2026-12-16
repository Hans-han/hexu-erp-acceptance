"""Apply verified piece-count labels only to an ERP view of a stock snapshot."""
import json
import os
import re
import stat

_FIELDS = {'ownerId', 'skuId', 'goodsNo', 'skuBarcode', 'capacityMl'}
_ML_TOKEN_RE = re.compile(r"(\d+(?:\.\d+)?)\s*ml", re.IGNORECASE)
_PRE_INVALID_RE = re.compile(r"(?:[0-9A-Za-z.]|\d\s*[*×xX]\s*)$")
_POST_INVALID_RE = re.compile(r"^(?:[0-9A-Za-z]|\s*[*×xX]\s*\d)")
_MAX_BYTES = 64 * 1024


def _rules(path):
    meta = os.stat(path, follow_symlinks=False)
    if not stat.S_ISREG(meta.st_mode) or meta.st_size > _MAX_BYTES:
        return {}
    with open(path, 'rb') as stream:
        raw = stream.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        return {}
    rules = json.loads(raw.decode('utf-8'))
    if not isinstance(rules, list):
        return {}
    result = {}
    for rule in rules:
        if (not isinstance(rule, dict) or rule.keys() != _FIELDS
                or not all(isinstance(v, str) and v and v.strip() == v for v in rule.values())
                or rule['capacityMl'] not in ('10', '120')):
            return {}
        key = rule['ownerId'], rule['skuId']
        # A duplicate is ambiguous even if one rule matches the barcode.
        result[key] = rule if key not in result else None
    return result


def _matches_goods_name(goods_name, capacity_ml: str) -> bool:
    """校验商品标题中仅存在一个与规则一致且独立的 10ml/120ml 标注。"""
    if not isinstance(goods_name, str) or not goods_name:
        return False
    matches = list(_ML_TOKEN_RE.finditer(goods_name))
    if len(matches) != 1:
        return False
    match = matches[0]
    if match.group(1) != capacity_ml:
        return False
    start, end = match.span()
    if _PRE_INVALID_RE.search(goods_name[:start]):
        return False
    if _POST_INVALID_RE.search(goods_name[end:]):
        return False
    return True


def _matches(row, rule):
    return (row.get('unitName') == 'ml' and row.get('skuName') == '默认规格'
            and row.get('goodsNo') == rule['goodsNo'] and row.get('skuBarcode') == rule['skuBarcode']
            and _matches_goods_name(row.get('goodsName'), rule['capacityMl'])
            and row.get('useQuantity') is not None
            and all(v is None or re.fullmatch(r'-?[0-9]+(?:\.0+)?', str(v))
                    for v in (row.get('useQuantity'), row.get('currentQuantity'), row.get('lockedQuantity'))))


def with_display_units(snapshot):
    """Keep raw quantities, identity and units untouched for binding and stock checks."""
    path = os.environ.get('ERP_JKY_DISPLAY_UNITS_FILE')
    if not path or snapshot.get('kind') != 'inventory':
        return snapshot
    try:
        rules = _rules(path)
    except (OSError, ValueError, RecursionError):
        return snapshot
    if not rules:
        return snapshot

    # Check the complete SKU before any warehouse filter or pagination.
    rows = snapshot['rows']
    matches = {}
    for index, row in enumerate(rows):
        key = str(row.get('ownerId')), str(row.get('skuId'))
        rule = rules.get(key)
        if rule:
            if not _matches(row, rule):
                rules.pop(key)
                matches.pop(key, None)
            else:
                matches.setdefault(key, []).append(index)
    if not matches:
        return snapshot
    view = list(rows)
    for key, indices in matches.items():
        spec = rules[key]['capacityMl'] + ' ml'
        for i in indices:
            view[i] = dict(rows[i], displayUnit='个', displaySpec=spec)
    return dict(snapshot, rows=view)
