"""Isolated inventory review and local allocation transactions. No HTTP route or remote writes."""
from contextlib import contextmanager
import secrets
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
import inventory_allocations as alloc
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


def _snapshot_path():
    return Path(os.getenv('ERP_JKY_INVENTORY_FILE', '').strip())


def _snapshot():
    path = _snapshot_path()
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


def _peers(db, group, start, end, stock, now, checks):
    """Check by stable inventory identity, even across SKU/barcode and warehouse aliases."""
    owner, warehouse, sku = catalog.dimension(stock)
    aliases = (stock['skuBarcode'] or sku, sku, stock['warehouseName'], stock['warehouseCode'], warehouse)
    candidates = db.execute("""SELECT i.group_code,i.sku,i.warehouse,g.starts_on,g.ends_on,w.ends_at,
            b.owner_id,b.warehouse_id,b.sku_id,b.quantity_id,b.unit_name,l.capacity
        FROM tr_items i JOIN tr_groups g ON g.code=i.group_code
        LEFT JOIN tr_windows w USING(group_code)
        LEFT JOIN tr_item_jackyun b USING(group_code,sku)
        LEFT JOIN tr_limits l USING(group_code,sku)
        WHERE (b.owner_id=? AND b.warehouse_id=? AND b.sku_id=?)
           OR (b.owner_id IS NULL AND i.sku IN (?,?) AND i.warehouse IN (?,?,?))
        ORDER BY i.group_code,i.sku""", (owner, warehouse, sku, *aliases))
    occupied, peers = 0, []
    for peer in candidates:
        cap = peer['capacity']
        active = not peer['ends_at'] or peer['ends_at'] >= now
        overlap = start <= peer['ends_on'] and peer['starts_on'] <= end
        orders = alloc.movements(db, peer['group_code'], peer['sku'])
        if not orders and (not active or (not overlap and cap is None)):
            continue
        if not peer['owner_id']:
            if orders or (active and cap):
                raise ValueError('同仓商品有未绑定的配额或待发订单，请先核对')
            continue
        _check_binding(db, peer, stock)
        checks.add(peer['group_code'], peer['sku'], orders)
        if peer['group_code'] == group or not active or (not overlap and cap is None):
            continue
        # Separate sales windows do not guarantee replenishment. Count every
        # outstanding quota until its window closes. Drafts only warn on overlap.
        remaining = 0 if cap is None else max(0, cap - fulfillment.used(db, peer['group_code'], peer['sku']))
        peers.append(dict(group_code=peer['group_code'], starts_on=peer['starts_on'], ends_on=peer['ends_on'],
                          remaining=remaining, confirmed=cap is not None, overlaps=overlap))
        occupied += remaining
    return peers, occupied


def _evaluate(db, group_code, items, actor_id, report):
    group = trade.text_field({'code': group_code}, 'code', '团号')
    window = db.execute("""SELECT g.starts_on,g.ends_on,w.starts_at,w.ends_at,g.client
        FROM tr_groups g JOIN tr_windows w ON w.group_code=g.code WHERE g.code=?""", (group,)).fetchone()
    if not window or window[0] != window[2][:10] or window[1] != window[3][:10]:
        raise ValueError('团次不存在或档期不一致')
    if not (window['client'] or '').strip():
        raise ValueError('请先选择下游客户')
    if not db.execute('SELECT 1 FROM fin_control WHERE id=1').fetchone():
        raise ValueError('缺少关账状态')
    finance_control.ensure_open_day(db, window[0])
    now = catalog.now().replace(tzinfo=None).isoformat()
    if window[3] < now:
        raise ValueError('团期已结束，不能确认库存')
    if not isinstance(items, list) or not items:
        raise ValueError('请先添加团商品及计划件数')
    stock_by_id = {row['quantityId']: row for row in report['rows']}
    check = report.get('hot_check')
    verified = set(check['verified_ids']) if check else set()
    lines, seen, skus = [], set(), set()
    for item in items:
        if not isinstance(item, dict) or set(item)-{'sku','capacity','parts'}:
            raise ValueError('只接受团商品 SKU、计划总件数和分仓计划')
        sku = trade.text_field(item, 'sku', 'SKU')
        if sku in skus:
            raise ValueError('同一商品不可重复，请合并分仓行')
        skus.add(sku)
        capacity = trade.integer(item.get('capacity'), '计划总件数', 1)
        line = db.execute("""SELECT i.warehouse,b.*,l.capacity FROM tr_items i
            JOIN tr_item_jackyun b USING(group_code,sku) LEFT JOIN tr_limits l USING(group_code,sku)
            WHERE i.group_code=? AND i.sku=?""", (group, sku)).fetchone()
        base = stock_by_id.get(line['quantity_id']) if line else None
        _check_binding(db, line, base)
        split = 'parts' in item
        parts = alloc.validate_split(item['parts'], capacity, base, stock_by_id) if split else [(base, capacity)]
        existing = alloc.parts_of(db,group,sku)
        committed = [r for r in existing if r['expires'] is None]
        for row in committed:
            alloc.check_part(row, stock_by_id.get(row['qid']))
        if committed and (not split or line['capacity']!=0 or
                          [(p['qid'],p['capacity']) for p in committed] !=
                          [(r['quantityId'],n) for r,n in parts]):
            raise ValueError('已有不同分仓配额，不能覆盖原计划')
        if split and ((not committed and line['capacity'] is not None) or fulfillment.used(db,group,sku)):
            raise ValueError('已存在单仓配额或订单，不可改为分仓')
        if not split and line['capacity'] not in (None, capacity):
            raise ValueError('已有不同配额，不能覆盖原计划')
        for stock, qty in parts:
            qid = stock['quantityId']
            if qid in seen:
                raise ValueError('同一库存不可重复确认')
            seen.add(qid)
            consumed = (sum(r['qty'] for r in alloc.movements(db,group,sku,qid)) if committed else
                        fulfillment.used(db, group, sku))
            if qty < consumed:
                raise ValueError('计划小于本团已用件数')
            stopped = bool(committed and alloc.closed(db, group, sku, qid))
            remaining = 0 if stopped else qty-consumed
            checks = alloc.Deductions(db, stock, report)
            peers, occupied = _peers(db, group, window[0], window[1], stock, now, checks)
            reserved, allocations = alloc.allocated(db, group, stock, now, checks)
            occupied += reserved
            blocked = None
            if not check:
                blocked = '该快照缺少锁定量复核记录，请先同步库存'
            elif qid not in verified:
                blocked = ('吉客云可用量复核失败，请重试' if check['state'] == 'failed'
                           else '本轮未核实该仓商品的可用量，请等待下轮复核')
            elif checks.unresolved:
                blocked = '未核实该仓订单是否已从吉客云可用量中扣除'
            available = None if blocked else stock['useQuantity']-checks.deduct-occupied
            if not split:
                fulfillment.check_capacity(db, group, sku, remaining, window[0], window[1])
            elif db.execute("""SELECT 1 FROM tr_stock WHERE sku=? AND warehouse IN (?,?,?)
                              AND on_hand IS NOT NULL""",(sku, stock['warehouseId'], stock['warehouseCode'],
                                                        stock['warehouseName'])).fetchone():
                raise ValueError('分仓涉及本地库存上限，需先核对')
            lines.append(dict(sku=sku, capacity=qty, quantity_id=qid, split=split,
                              warehouse_id=stock['warehouseId'], unit=stock['unitName'],
                              consumed=consumed, remaining=remaining, closed=stopped,
                              snapshot_available=stock['useQuantity'], pending=checks.pending,
                              shipped=checks.shipped, unresolved=checks.unresolved, proofs=checks.proofs,
                              blocked_reason=blocked,
                              unreflected=checks.deduct, reserved_other=occupied, available=available,
                              shortage=None if available is None else max(0,remaining-available),
                              peers=peers, allocations=allocations))
    if len(skus) != db.execute('SELECT COUNT(*) FROM tr_items WHERE group_code=?', (group,)).fetchone()[0]:
        raise ValueError('团商品已变化或计划不完整，请核对全部商品')
    hold = _active_hold(db,group)
    result = dict(group_code=group, **dict(window), as_of=report['end'], hold=hold,
                  items=sorted(lines, key=lambda line: (line['sku'],line['quantity_id'])),
                  can_confirm=all(line['shortage']==0 and not line['closed'] for line in lines))
    if check:
        result['checked_at'] = check['attempted_at']
    digest = hashlib.sha256(json.dumps([actor_id, result], sort_keys=True).encode()).hexdigest()
    return dict(result, revision=digest)


def preview(db, group_code, items, *, actor_id):
    """No writes. A missing evidence match makes available unknown, even on a fresh snapshot."""
    who = _actor(db, actor_id, write=False)
    _, _, report = _snapshot()
    review = _evaluate(db, group_code, items, actor_id, report)
    review['can_confirm'] &= access.permits(who['role'], '/api/trade/quotas', {})
    return review


def _active_hold(db, group):
    if not alloc.installed(db):
        return None
    now = catalog.now().replace(tzinfo=None).isoformat()
    row = db.execute("""SELECT hold_id,expires FROM inv_parts
        WHERE group_code=? AND expires>? LIMIT 1""", (group,now)).fetchone()
    return dict(row) if row else None


@contextmanager
def _write(db, actor_id, action, group, **info):
    if db.in_transaction:
        raise RuntimeError('确认需使用独立数据库连接')
    with db:
        db.execute('BEGIN IMMEDIATE')
        who = _actor(db, actor_id, write=True)
        env = {'PATH_INFO': 'inventory_plan.'+action, 'erp.info':dict(info,group_code=group)}
        audit_log.identify(env, who['name'])
        audit_log.begin(db, env)
        alloc.install(db)
        response = {}
        yield who, response
        audit_log.finish(db, env, response)


def _unchanged(path, version):
    if _version(path) != version:
        raise ValueError('吉客云快照已切换，请重新核对')


def reconcile(db, group_code, items, *, actor_id, token, included, reference):
    """Bind an administrator's documentary evidence to one exact snapshot and order-line state."""
    if type(included) is not bool:
        raise ValueError('请明确库存是否已扣除该行')
    ref = trade.text_field({'ref':reference}, 'ref', '库存核对依据编号')
    with _write(db, actor_id, 'reconcile', group_code, reference=ref, included=included, token=token) as (who, response):
        if who['role']!='admin':
            raise PermissionError('仅管理员可核实库存扣减依据')
        path, version, report = _snapshot()
        review = _evaluate(db, group_code, items, actor_id, report)
        if not any(event['token']==token for line in review['items'] for event in line['unresolved']):
            raise ValueError('库存或订单状态已变化，请重新核对依据')
        db.execute('INSERT INTO inv_evidence(token,included,reference,actor_id) VALUES(?,?,?,?)',
                   (token, int(included), ref, actor_id))
        response['count']=1
        _unchanged(path,version)
    return response


def _commit(db, group_code, items, actor_id, revision, duration=None):
    action = 'hold' if duration else 'confirm'
    with catalog.snapshot_lock(_snapshot_path()), _write(db, actor_id, action, group_code, revision=revision) as (_,response):
        path, version, report = _snapshot()
        review = _evaluate(db, group_code, items, actor_id, report)
        if any(line['unresolved'] for line in review['items']):
            raise ValueError('尚未核实上游是否已扣订单库存，请按仓和订单行核对')
        for line in review['items']:
            if line['blocked_reason']:
                raise ValueError(line['blocked_reason'])
        if any(line['closed'] for line in review['items']):
            raise ValueError('已取消剩余分仓配额，不可重新启用')
        if not review['can_confirm']:
            raise ValueError('可用库存不足，请调整计划并重新核对')
        if revision != review['revision']:
            raise ValueError('档期、配额或库存已变化，请重新核对')
        group = review['group_code']
        expires = hold_id = None
        if review['hold'] and not duration:
            held = db.execute('SELECT sku,qid,capacity FROM inv_parts WHERE group_code=? AND hold_id=?',
                              (group, review['hold']['hold_id']))
            if {tuple(row) for row in held} != {(line['sku'], line['quantity_id'], line['capacity'])
                                                for line in review['items']}:
                raise ValueError('请先释放原预占，再调整数量或分仓')
        if duration:
            if review['hold'] or db.execute('SELECT 1 FROM tr_limits WHERE group_code=?',(group,)).fetchone():
                raise ValueError('已有预占或确认配额')
            expires = min(review['ends_at'],(catalog.now().replace(tzinfo=None)+dt.timedelta(minutes=duration)).isoformat())
            hold_id = secrets.token_hex(16)
            response.update(expires=expires, hold_id=hold_id)
        db.execute('DELETE FROM inv_parts WHERE group_code=? AND expires IS NOT NULL',(group,))
        stock_by_id = {row['quantityId']:row for row in report['rows']}
        by_sku = {}
        for line in review['items']:
            alloc.track(db, stock_by_id[line['quantity_id']])
            by_sku.setdefault(line['sku'],[]).append((stock_by_id[line['quantity_id']],line['capacity']))
        created = 0
        for item in items:
            sku = item['sku'].strip()
            if duration:
                alloc.save(db,group,sku,by_sku[sku],expires,hold_id)
            else:
                if db.execute('SELECT 1 FROM tr_limits WHERE group_code=? AND sku=?',(group,sku)).fetchone():
                    continue
                # Explicit split plans cannot be filled via the legacy single-warehouse path.
                split = 'parts' in item
                capacity = 0 if split else by_sku[sku][0][1]
                db.execute('INSERT INTO inv_permit VALUES(?,?,?)', (group,sku,capacity))
                fulfillment.set_limit(db,dict(group_code=group,sku=sku,capacity=capacity))
                db.execute('DELETE FROM inv_permit WHERE group_code=? AND sku=?', (group,sku))
                if split:
                    alloc.save(db,group,sku,by_sku[sku],None)
            created += 1
        response.update(group_code=group, count=created, duplicate=not created, revision=revision)
        _unchanged(path,version)
    return response


def confirm(db, group_code, items, *, actor_id, revision):
    return _commit(db,group_code,items,actor_id,revision)


def hold(db, group_code, items, *, actor_id, revision, minutes=15):
    return _commit(db,group_code,items,actor_id,revision,trade.integer(minutes,'预占分钟数',1,1440))


def release(db, group_code, *, actor_id, hold_id):
    """Remove just the current temporary hold. Confirmed allocations cannot be silently undone."""
    with _write(db,actor_id,'release',group_code) as (_,response):
        hold = _active_hold(db, group_code)
        if not hold or hold['hold_id'] != hold_id:
            raise ValueError('预占已变化、到期或已经确认')
        start = db.execute('SELECT starts_on FROM tr_groups WHERE code=?',(group_code,)).fetchone()
        finance_control.ensure_open_day(db,start[0])
        response['count'] = db.execute('DELETE FROM inv_parts WHERE group_code=? AND hold_id=?',
                                      (group_code,hold_id)).rowcount
    return response


def _open_part(db, group_code, sku, quantity_id):
    part = db.execute("""SELECT p.*,w.starts_at,w.ends_at,l.capacity AS ceiling FROM inv_parts p
        JOIN tr_windows w ON w.group_code=p.group_code
        JOIN tr_limits l ON l.group_code=p.group_code AND l.sku=p.sku
        WHERE p.group_code=? AND p.sku=? AND p.qid=? AND p.expires IS NULL""",
        (group_code,sku,quantity_id)).fetchone()
    if not part or part['ceiling']!=0:
        raise ValueError('无有效分仓配额')
    now = catalog.now().replace(tzinfo=None).isoformat()
    finance_control.ensure_open_day(db, part['starts_at'][:10])
    finance_control.ensure_open_day(db, now[:10])
    return part, now


def cancel_remaining(db, group_code, sku, quantity_id, *, actor_id, request_id):
    """Stop new orders in one confirmed split without cancelling existing fulfilment."""
    ref = trade.text_field({'ref':request_id}, 'ref', '取消请求号')
    with _write(db, actor_id, 'cancel_remaining', group_code, sku=sku,
                warehouse=quantity_id, ref=ref) as (_, response):
        part, _ = _open_part(db, group_code, sku, quantity_id)
        used = sum(r['qty'] for r in alloc.movements(db, group_code, sku, quantity_id))
        response.update(alloc.close_part(db, group_code, sku, quantity_id,
                                         part['capacity'], used, ref, actor_id))
        response['count'] = 0 if response['duplicate'] else 1
        response['qty'] = 0 if response['duplicate'] else response['released']
    return response


def dispatch(db, group_code, sku, quantity_id, *, source_id, qty, status, actor_id):
    """Record local fulfilment by allocation. No external dispatch or settlement is generated."""
    source = trade.text_field({'source':source_id},'source','分仓履约行号')
    qty = trade.integer(qty,'履约件数',1)
    if status not in ('待发货','已发货','已取消'):
        raise ValueError('不支持该履约状态')
    with _write(db, actor_id, 'dispatch',group_code,sku=sku,source_id=source,
                quantity_id=quantity_id,qty=qty,status=status) as (_,response):
        part, now = _open_part(db,group_code,sku,quantity_id)
        if db.execute('SELECT 1 FROM tr_orders WHERE source_id=?', (source,)).fetchone():
            raise ValueError('来源行已用于原订单，撤销后也不能复用')
        existing=db.execute('SELECT * FROM inv_dispatch WHERE source_id=?',(source,)).fetchone()
        if existing:
            if tuple(existing)[1:5]!=(group_code,sku,quantity_id,qty):
                raise ValueError('履约行与原分配不一致')
            if existing['status']==status:
                response['duplicate']=True
            elif existing['status']=='待发货':
                db.execute('UPDATE inv_dispatch SET status=? WHERE source_id=?',(status,source))
            else:
                raise ValueError('已发货或已取消的分配不能直接改写')
        else:
            if alloc.closed(db, group_code, sku, quantity_id):
                raise ValueError('已取消剩余分仓配额，不能新增履约')
            if status=='已取消' or not part['starts_at']<=now<=part['ends_at']:
                raise ValueError('履约状态或档期不符')
            used=sum(r['qty'] for r in alloc.movements(db,group_code,sku,quantity_id))
            if qty+used>part['capacity']:
                raise ValueError('剩余分仓配额不足')
            db.execute('INSERT INTO inv_dispatch VALUES(?,?,?,?,?,?)',
                       (source, group_code, sku, quantity_id, qty, status))
        response['count']=0 if response.get('duplicate') else 1
    return response
