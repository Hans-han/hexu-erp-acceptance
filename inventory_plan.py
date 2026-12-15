"""Offline service for confirming local group quotas. No HTTP route or remote writes.

The caller supplies an authenticated ERP user id (never a form field) and a
dedicated connection. A draft is a read-only projection. A confirmation adds
tr_limits rows, never another reservation ledger or an adjustment to tr_stock.
Before enabling, route quota edits and window changes through the same checks.
"""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path

import access
import audit_log
import finance_control
import fulfillment
import inventory_catalog as catalog
import jackyun_report
import trade


def _actor(db, actor_id, *, write):
    row = db.execute("""SELECT u.name, COALESCE(j.job, u.role) AS role
        FROM erp_users u LEFT JOIN erp_job_roles j ON j.user_id=u.id AND u.role='editor'
        WHERE u.id=? AND u.id NOT IN (SELECT user_id FROM erp_disabled_users)
        AND u.id NOT IN (SELECT user_id FROM portal_users)
        AND u.id NOT IN (SELECT user_id FROM staff_ad_scopes WHERE restricted=1)""",
        (actor_id,)).fetchone()
    if type(actor_id) is not int or not row or (write and not access.permits(row['role'], '/api/trade/quotas', {})):
        raise PermissionError('当前账号无权操作库存计划')
    mode = db.execute("SELECT value FROM erp_settings WHERE key='mode'").fetchone()
    if not mode or mode[0] != 'production':
        raise ValueError('库存确认仅使用正式账套的吉客云快照')
    return row


def _version(path):
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _snapshot():
    path = Path(os.getenv('ERP_JKY_INVENTORY_FILE', '').strip())
    try:
        version = _version(path)
        report = jackyun_report.load_report(path)
    except (OSError, ValueError, RecursionError):
        raise ValueError('吉客云完整库存快照不可用，请先检查同步') from None
    if report.get('kind') != 'inventory':
        raise ValueError('需要吉客云完整库存快照')
    # Same cutoff as live_sources. A fresh download of an old watermark is stale.
    if catalog.now() - catalog.ts(report['end']) > dt.timedelta(hours=4):
        raise ValueError('吉客云库存超过 4 小时未更新，不能确认')
    return path, version, report


def _check_binding(db, line, stock):
    if not stock:
        raise ValueError('请先核对团商品的吉客云库存绑定')
    binding = {key: line[col] for key, col in (
        ('ownerId', 'owner_id'), ('warehouseId', 'warehouse_id'), ('skuId', 'sku_id'),
        ('quantityId', 'quantity_id'), ('unitName', 'unit_name'))}
    trade.verify_jackyun_binding(db, {'jackyun_binding': binding}, line['sku'], line['warehouse'], [stock])


def _peers(db, group, start, end, stock, now):
    """Check by stable inventory identity, even across SKU/barcode and warehouse aliases."""
    owner, warehouse, sku = catalog.dimension(stock)
    aliases = (stock['skuBarcode'] or sku, sku, stock['warehouseName'], stock['warehouseCode'], warehouse)
    candidates = db.execute("""SELECT i.group_code,i.sku,i.warehouse,g.starts_on,g.ends_on,w.ends_at,
            b.owner_id,b.warehouse_id,b.sku_id,b.quantity_id,b.unit_name,l.capacity,
            (SELECT COALESCE(SUM(o.qty),0) FROM tr_orders o
             WHERE o.group_code=i.group_code AND o.sku=i.sku AND o.rank=0) AS pending
        FROM tr_items i JOIN tr_groups g ON g.code=i.group_code
        LEFT JOIN tr_windows w USING(group_code)
        LEFT JOIN tr_item_jackyun b USING(group_code,sku)
        LEFT JOIN tr_limits l USING(group_code,sku)
        WHERE (b.owner_id=? AND b.warehouse_id=? AND b.sku_id=?)
           OR (b.owner_id IS NULL AND i.sku IN (?,?) AND i.warehouse IN (?,?,?))
        ORDER BY i.group_code,i.sku""", (owner, warehouse, sku, *aliases))
    occupied, pending, peers = 0, 0, []
    for peer in candidates:
        cap = peer['capacity']
        active = not peer['ends_at'] or peer['ends_at'] >= now
        overlap = start <= peer['ends_on'] and peer['starts_on'] <= end
        if not peer['pending'] and (not active or (not overlap and cap is None)):
            continue
        if not peer['owner_id']:
            if peer['pending'] or (active and cap):
                raise ValueError('同仓商品有未绑定的配额或待发订单，请先核对')
            continue
        _check_binding(db, peer, stock)
        # used() includes pending orders. Count them once, even outside the
        # sales window, because pending units have not shipped yet.
        pending += peer['pending']
        if peer['group_code'] == group or not active or (not overlap and cap is None):
            continue
        # Separate sales windows do not guarantee replenishment. Count every
        # outstanding quota until its window closes. Drafts only warn on overlap.
        remaining = 0 if cap is None else max(0, cap - fulfillment.used(db, peer['group_code'], peer['sku']))
        peers.append(dict(group_code=peer['group_code'], starts_on=peer['starts_on'], ends_on=peer['ends_on'],
                          remaining=remaining, confirmed=cap is not None, overlaps=overlap))
        occupied += remaining
    return peers, occupied, pending


def _evaluate(db, group_code, items, actor_id, report):
    group = trade.text_field({'code': group_code}, 'code', '团号')
    window = db.execute("""SELECT g.starts_on,g.ends_on,w.starts_at,w.ends_at
        FROM tr_groups g JOIN tr_windows w ON w.group_code=g.code WHERE g.code=?""", (group,)).fetchone()
    if not window or window[0] != window[2][:10] or window[1] != window[3][:10]:
        raise ValueError('团次不存在或档期不一致')
    if not db.execute('SELECT 1 FROM fin_control WHERE id=1').fetchone():
        raise ValueError('缺少关账状态')
    finance_control.ensure_open_day(db, window[0])
    now = catalog.now().replace(tzinfo=None).isoformat()
    if window[3] < now:
        raise ValueError('团期已结束，不能确认库存')
    if not isinstance(items, list) or not items:
        raise ValueError('请先添加团商品及计划件数')
    stock_by_id = {row['quantityId']: row for row in report['rows']}
    lines, seen = [], set()
    for item in items:
        if not isinstance(item, dict) or set(item) != {'sku', 'capacity'}:
            raise ValueError('只接受团商品 SKU 和计划总件数')
        sku = trade.text_field(item, 'sku', 'SKU')
        capacity = trade.integer(item['capacity'], '计划总件数', 1)
        line = db.execute("""SELECT i.warehouse,b.*,l.capacity FROM tr_items i
            JOIN tr_item_jackyun b USING(group_code,sku) LEFT JOIN tr_limits l USING(group_code,sku)
            WHERE i.group_code=? AND i.sku=?""", (group, sku)).fetchone()
        stock = stock_by_id.get(line['quantity_id']) if line else None
        _check_binding(db, line, stock)
        if stock['quantityId'] in seen:
            raise ValueError('同一库存不可重复确认')
        seen.add(stock['quantityId'])
        if line['capacity'] not in (None, capacity):
            raise ValueError('已有不同配额，不能覆盖原计划')
        consumed = fulfillment.used(db, group, sku)
        if capacity < consumed:
            raise ValueError('计划小于本团已用件数')
        remaining = capacity - consumed
        peers, occupied, pending = _peers(db, group, window[0], window[1], stock, now)
        available = stock['useQuantity'] - pending - occupied
        # Also respect independent local stock/contract ceilings when configured.
        fulfillment.check_capacity(db, group, sku, remaining, window[0], window[1])
        lines.append(dict(sku=sku, capacity=capacity, quantity_id=stock['quantityId'],
                          unit=stock['unitName'], consumed=consumed, remaining=remaining,
                          snapshot_available=stock['useQuantity'], pending=pending,
                          reserved_other=occupied, available=available, shortage=max(0, remaining-available),
                          peers=peers))
    if len(lines) != db.execute('SELECT COUNT(*) FROM tr_items WHERE group_code=?', (group,)).fetchone()[0]:
        raise ValueError('团商品已变化或计划不完整，请核对全部商品')
    result = dict(group_code=group, **dict(window), as_of=report['end'],
                  items=sorted(lines, key=lambda line: line['sku']),
                  can_confirm=not any(line['shortage'] for line in lines))
    # Fingerprint detects a changed review, not a permission or authentication token.
    digest = hashlib.sha256(json.dumps([actor_id, result], sort_keys=True).encode()).hexdigest()
    return dict(result, revision=digest)


def preview(db, group_code, items, *, actor_id):
    """No writes. Unconfirmed overlapping groups warn but consume no capacity."""
    who = _actor(db, actor_id, write=False)
    _, _, report = _snapshot()
    review = _evaluate(db, group_code, items, actor_id, report)
    review['can_confirm'] &= access.permits(who['role'], '/api/trade/quotas', {})
    return review


def confirm(db, group_code, items, *, actor_id, revision):
    """Own the entire transaction. Re-read inventory, role, period and quotas under the write lock."""
    if db.in_transaction:
        raise RuntimeError('确认需使用独立数据库连接')
    with db:
        db.execute('BEGIN IMMEDIATE')
        who = _actor(db, actor_id, write=True)
        path, version, report = _snapshot()
        review = _evaluate(db, group_code, items, actor_id, report)
        if not review['can_confirm']:
            raise ValueError('可用库存不足，请调整计划并重新核对')
        if revision != review['revision']:
            raise ValueError('档期、配额或库存已变化，请重新核对')
        group = review['group_code']
        env = {'PATH_INFO': 'inventory_plan.confirm', 'erp.info': {
            'group_code': group, 'observed_at': report['end'], 'revision': revision}}
        audit_log.identify(env, who['name'])
        audit_log.begin(db, env)
        created = 0
        for line in review['items']:
            if not db.execute('SELECT 1 FROM tr_limits WHERE group_code=? AND sku=?',
                              (group, line['sku'])).fetchone():
                fulfillment.set_limit(db, dict(group_code=group, sku=line['sku'], capacity=line['capacity']))
                created += 1
        response = dict(group_code=group, count=created, duplicate=not created, revision=revision)
        audit_log.finish(db, env, response)
        if _version(path) != version:
            raise ValueError('吉客云快照已切换，请重新核对')
        return response
