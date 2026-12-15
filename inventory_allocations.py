"""Local plans and inventory evidence for the isolated inventory service.

Tables are installed only by an explicit write under the caller's transaction.
A hold reserves unsold pieces. An order replaces (does not add to) that hold.
An order remains unresolved until reconciled against a particular upstream row.
"""
import hashlib
import json
import sqlite3


def install(db):
    # executescript would implicitly commit the caller's write transaction.
    db.execute("""CREATE TABLE IF NOT EXISTS inv_parts(
        group_code TEXT NOT NULL, sku TEXT NOT NULL, qid TEXT NOT NULL,
        owner_id TEXT NOT NULL, warehouse_id TEXT NOT NULL, sku_id TEXT NOT NULL,
        barcode TEXT NOT NULL, unit TEXT NOT NULL,
        capacity INTEGER NOT NULL CHECK(capacity>0), expires TEXT, hold_id TEXT,
        PRIMARY KEY(group_code,sku,qid),
        FOREIGN KEY(group_code,sku) REFERENCES tr_items(group_code,sku))""")
    db.execute('CREATE INDEX IF NOT EXISTS inv_parts_stock ON inv_parts(owner_id,warehouse_id,sku_id)')
    db.execute("""CREATE TABLE IF NOT EXISTS inv_dispatch(
        source_id TEXT PRIMARY KEY, group_code TEXT NOT NULL, sku TEXT NOT NULL, qid TEXT NOT NULL,
        qty INTEGER NOT NULL CHECK(qty>0), status TEXT NOT NULL CHECK(status IN ('待发货','已发货','已取消')),
        FOREIGN KEY(group_code,sku,qid) REFERENCES inv_parts(group_code,sku,qid))""")
    db.execute('CREATE INDEX IF NOT EXISTS inv_dispatch_parts ON inv_dispatch(group_code,sku,qid)')
    db.execute("""CREATE TABLE IF NOT EXISTS inv_closed(
        group_code TEXT NOT NULL, sku TEXT NOT NULL, qid TEXT NOT NULL, request_id TEXT UNIQUE NOT NULL,
        actor_id INTEGER NOT NULL, released INTEGER NOT NULL CHECK(released>=0),
        PRIMARY KEY(group_code,sku,qid),
        FOREIGN KEY(group_code,sku,qid) REFERENCES inv_parts(group_code,sku,qid))""")
    _legacy_guards(db)
    # Protect mixed-mode databases. Legacy orders know nothing about allocation rows.
    # No legacy table is altered. Triggers only match a live hold or confirmed split.
    for table, verb, row in (('tr_limits','UPDATE','OLD'), ('tr_limits','DELETE','OLD'),
                             ('tr_limits','INSERT','NEW'), ('tr_orders','INSERT','NEW')):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS inv_guard_{table}_{verb} BEFORE {verb} ON {table}
            WHEN EXISTS (SELECT 1 FROM inv_parts p WHERE p.group_code={row}.group_code
                AND p.sku={row}.sku AND (p.expires IS NULL
                    OR p.expires>strftime('%Y-%m-%dT%H:%M:%S','now','+8 hours')))
            BEGIN SELECT RAISE(ABORT,'该商品已预占或分仓，禁止使用单仓入口'); END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS inv_source_guard BEFORE INSERT ON tr_orders
        WHEN EXISTS(SELECT 1 FROM inv_dispatch WHERE source_id=NEW.source_id)
        BEGIN SELECT RAISE(ABORT,'来源行已用于分仓履约'); END""")
    db.execute("""CREATE TABLE IF NOT EXISTS inv_evidence(
        token TEXT PRIMARY KEY, included INTEGER NOT NULL CHECK(included IN (0,1)),
        reference TEXT NOT NULL, actor_id INTEGER NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP)""")


def _legacy_guards(db):
    """Bind legacy items to managed stock even when the old screen uses display aliases."""
    db.execute("""CREATE TABLE IF NOT EXISTS inv_dimensions(
        owner_id TEXT, warehouse_id TEXT, sku_id TEXT, barcode TEXT, warehouse_name TEXT,
        warehouse_code TEXT, PRIMARY KEY(owner_id,warehouse_id,sku_id,barcode,warehouse_name,warehouse_code))""")
    db.execute("""CREATE VIEW IF NOT EXISTS inv_managed AS
        SELECT i.group_code,i.sku FROM tr_items i LEFT JOIN tr_item_jackyun b USING(group_code,sku)
        JOIN inv_dimensions d ON (b.owner_id=d.owner_id AND b.warehouse_id=d.warehouse_id AND b.sku_id=d.sku_id)
          OR (b.owner_id IS NULL AND i.sku IN (d.barcode,d.sku_id)
              AND i.warehouse IN (d.warehouse_id,d.warehouse_code,d.warehouse_name))""")
    db.execute("""CREATE TABLE IF NOT EXISTS inv_permit(
        group_code TEXT,sku TEXT,capacity INTEGER,PRIMARY KEY(group_code,sku))""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS inv_limit_only_plan BEFORE INSERT ON tr_limits
        WHEN EXISTS(SELECT 1 FROM inv_managed WHERE group_code=NEW.group_code AND sku=NEW.sku)
          AND NOT EXISTS(SELECT 1 FROM inv_permit WHERE group_code=NEW.group_code
                         AND sku=NEW.sku AND capacity=NEW.capacity)
        BEGIN SELECT RAISE(ABORT,'请通过库存确认设置配额，不能使用单仓入口'); END""")
    for verb in ('UPDATE','DELETE'):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS inv_limit_keep_{verb} BEFORE {verb} ON tr_limits
            WHEN EXISTS(SELECT 1 FROM inv_managed WHERE group_code=OLD.group_code AND sku=OLD.sku)
            BEGIN SELECT RAISE(ABORT,'不能从单仓入口改写已确认配额'); END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS inv_order_quota BEFORE INSERT ON tr_orders
        WHEN NEW.rank>=0 AND EXISTS(SELECT 1 FROM inv_managed WHERE group_code=NEW.group_code AND sku=NEW.sku)
        AND NOT EXISTS(SELECT 1 FROM tr_limits l JOIN tr_windows w USING(group_code)
            WHERE l.group_code=NEW.group_code AND l.sku=NEW.sku AND l.capacity>0
              AND w.ends_at>=strftime('%Y-%m-%dT%H:%M:%S','now','+8 hours'))
        BEGIN SELECT RAISE(ABORT,'请先确认有效库存配额，不能使用单仓入口'); END""")
    for table, key, start, end in (('tr_groups','code','starts_on','ends_on'),
                                   ('tr_windows','group_code','starts_at','ends_at')):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS inv_dates_{table} BEFORE UPDATE OF {start},{end} ON {table}
            WHEN (OLD.{start}!=NEW.{start} OR OLD.{end}!=NEW.{end})
            AND (EXISTS(SELECT 1 FROM inv_parts WHERE group_code=OLD.{key}
                        AND (expires IS NULL OR expires>strftime('%Y-%m-%dT%H:%M:%S','now','+8 hours')))
              OR EXISTS(SELECT 1 FROM tr_limits JOIN inv_managed USING(group_code,sku)
                        WHERE group_code=OLD.{key}))
            BEGIN SELECT RAISE(ABORT,'已有库存预占或确认配额，不能直接调整档期'); END""")


def track(db, stock):
    db.execute('INSERT OR IGNORE INTO inv_dimensions VALUES(?,?,?,?,?,?)',
               tuple(stock[k] for k in ('ownerId','warehouseId','skuId','skuBarcode','warehouseName','warehouseCode')))


def closed(db, group, sku, qid):
    return db.execute('SELECT 1 FROM inv_closed WHERE group_code=? AND sku=? AND qid=?',
                      (group,sku,qid)).fetchone() is not None


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='inv_parts'").fetchone())


def validate_split(parts, capacity, base, stock_by_id):
    def is_pos_int(v):
        return isinstance(v, int) and not isinstance(v, bool) and v > 0

    def check_row(row, name):
        if not isinstance(row, dict):
            raise ValueError(f"{name}必须为字典")
        for k in ("ownerId", "skuId", "warehouseId", "quantityId", "unitName", "skuBarcode"):
            if k not in row or not isinstance(row[k], str) or (k != "skuBarcode" and not row[k]):
                raise ValueError(f"{name}字段{k}无效")

    if not isinstance(parts, list) or not parts:
        raise ValueError("分仓计划必须为非空列表")
    if not is_pos_int(capacity):
        raise ValueError("总计划件数必须为正整数")
    check_row(base, "主仓快照")
    if not isinstance(stock_by_id, dict):
        raise ValueError("库存映射必须为字典")

    base_key = tuple(base[k] for k in ("ownerId", "skuId", "unitName", "skuBarcode"))
    seen_wh, total, result = set(), 0, []
    for item in parts:
        if not isinstance(item, dict) or set(item.keys()) != {"quantity_id", "capacity"}:
            raise ValueError("分仓项必须为仅含quantity_id和capacity的字典")
        qid, cap = item["quantity_id"], item["capacity"]
        if not isinstance(qid, str) or not qid or qid != qid.strip():
            raise ValueError("quantity_id必须为非空且不含首尾空白的字符串")
        if not is_pos_int(cap):
            raise ValueError("分仓计划件数必须为正整数")
        if qid not in stock_by_id:
            raise ValueError(f"分仓{qid}不存在")
        row = stock_by_id[qid]
        check_row(row, f"分仓{qid}快照")
        if row["quantityId"] != qid:
            raise ValueError(f"分仓{qid}与快照quantityId不一致")
        if tuple(row[k] for k in ("ownerId", "skuId", "unitName", "skuBarcode")) != base_key:
            raise ValueError(f"分仓{qid}与主仓SKU属性不一致")
        wh = row["warehouseId"]
        if wh in seen_wh:
            raise ValueError(f"存在重复warehouseId: {wh}")
        seen_wh.add(wh)
        total += cap
        result.append((row, cap))

    if total != capacity:
        raise ValueError("各仓计划件数之和与总计划件数不一致")
    return sorted(result, key=lambda x: x[0]["quantityId"])


def check_part(part, stock):
    if stock is None or any(part[col] != stock[field] for col, field in (
            ('owner_id', 'ownerId'), ('warehouse_id', 'warehouseId'), ('sku_id', 'skuId'),
            ('qid', 'quantityId'), ('barcode', 'skuBarcode'), ('unit', 'unitName'))):
        raise ValueError('分仓货主、仓库、规格、条码或单位已变化，请重新核对')


def save(db, group, sku, parts, expires, hold_id=None):
    for row, capacity in parts:
        db.execute('INSERT INTO inv_parts VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                   (group, sku, row['quantityId'], row['ownerId'], row['warehouseId'], row['skuId'],
                    row['skuBarcode'], row['unitName'], capacity, expires, hold_id))


def parts_of(db, group, sku):
    if not installed(db):
        return []
    return db.execute('SELECT * FROM inv_parts WHERE group_code=? AND sku=? ORDER BY qid',
                      (group, sku)).fetchall()


def movements(db, group, sku, qid=None):
    if qid is not None:
        return db.execute("""SELECT source_id, qty, status FROM inv_dispatch
            WHERE group_code=? AND sku=? AND qid=? AND status!='已取消' ORDER BY source_id""",
            (group,sku,qid)).fetchall()
    return db.execute("""SELECT o.source_id, o.qty-COALESCE((SELECT SUM(r.restock) FROM tr_refunds r
            WHERE r.order_id=o.id),0) AS qty,o.status,o.status_on FROM tr_orders o
            WHERE o.group_code=? AND o.sku=? AND o.rank>=0
            AND NOT EXISTS(SELECT 1 FROM tr_dispatch_errors e WHERE e.order_id=o.id)
            ORDER BY o.source_id""", (group,sku)).fetchall()


class Deductions:
    """Require quantity-level evidence; neither a timestamp nor a stock delta proves inclusion."""
    def __init__(self, db, stock, report):
        self.db = db
        self.snapshot = [report['start'], report['end'], report['observed_at'], stock]
        self.enabled = installed(db)
        self.pending = self.shipped = self.deduct = 0
        self.unresolved = []
        self.proofs = []

    def add(self, group, sku, orders, split=False):
        for row in orders:
            if row['qty'] <= 0:
                continue
            if row['status']=='待发货':
                self.pending += row['qty']
            else:
                self.shipped += row['qty']
            event = dict(row, group_code=group, sku=sku, split=split)
            token = hashlib.sha256(json.dumps([self.snapshot, event], sort_keys=True).encode()).hexdigest()
            proof = self.db.execute('SELECT included FROM inv_evidence WHERE token=?',
                                    (token,)).fetchone() if self.enabled else None
            if proof is None:
                self.unresolved.append(dict(event, token=token))
            else:
                self.proofs.append(token)
                if not proof['included']:
                    self.deduct += row['qty']


def allocated(db, group, stock, now, checks):
    """All live temporary holds and all confirmed splits, including other groups' secondary warehouses."""
    if not checks.enabled:
        return 0, []
    rows = db.execute("""SELECT p.*,w.ends_at,l.capacity AS ceiling FROM inv_parts p
        LEFT JOIN tr_windows w ON w.group_code=p.group_code LEFT JOIN tr_limits l
        ON l.group_code=p.group_code AND l.sku=p.sku
        WHERE p.owner_id=? AND p.warehouse_id=? AND p.sku_id=? ORDER BY p.group_code,p.sku""",
        (stock['ownerId'],stock['warehouseId'],stock['skuId']))
    occupied, peers = 0, []
    for part in rows:
        if part['expires'] is not None and part['expires']<=now:
            continue
        check_part(part,stock)
        if part['expires'] is None and part['ceiling']!=0:
            raise ValueError('分仓计划与旧配额冲突，须核对')
        shipments = movements(db, part['group_code'], part['sku'], part['qid'])
        checks.add(part['group_code'], part['sku'], shipments, split=True)
        if part['group_code']==group or (part['ends_at'] and part['ends_at']<now):
            continue
        remaining = part['capacity'] - sum(r['qty'] for r in shipments)
        if remaining < 0:
            raise ValueError('分仓履约超过计划')
        stopped = closed(db, part['group_code'], part['sku'], part['qid'])
        if stopped:
            remaining = 0
        peers.append(dict(group_code=part['group_code'], remaining=remaining, expires=part['expires'], closed=stopped))
        occupied += remaining
    return occupied, peers



def close_part(db, group, sku, qid, capacity, used, request_id, actor_id):
    for name, value in (
        ("group", group),
        ("sku", sku),
        ("qid", qid),
        ("request_id", request_id),
    ):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} 必须为非空字符串")

    if isinstance(actor_id, bool) or not isinstance(actor_id, int):
        raise ValueError("actor_id 必须为整数")

    if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 0:
        raise ValueError("capacity 必须为非负整数")

    if isinstance(used, bool) or not isinstance(used, int) or used < 0:
        raise ValueError("used 必须为非负整数")

    if used > capacity:
        raise ValueError("used 不能大于 capacity")

    released = capacity - used

    def _check_existing():
        by_req = db.execute(
            "SELECT group_code, sku, qid, request_id, actor_id, released "
            "FROM inv_closed WHERE request_id = ?",
            (request_id,),
        ).fetchone()
        if by_req is not None:
            if (
                by_req["group_code"] != group
                or by_req["sku"] != sku
                or by_req["qid"] != qid
            ):
                raise ValueError("该请求号已用于其他分配")
            if by_req["actor_id"] != actor_id:
                raise ValueError("重复请求的 actor_id 与原记录不一致")
            return {"released": by_req["released"], "duplicate": True}

        by_key = db.execute(
            "SELECT request_id FROM inv_closed "
            "WHERE group_code = ? AND sku = ? AND qid = ?",
            (group, sku, qid),
        ).fetchone()
        if by_key is not None:
            raise ValueError("该分配已由其他请求关闭")

        return None

    existing = _check_existing()
    if existing is not None:
        return existing

    try:
        db.execute(
            "INSERT INTO inv_closed "
            "(group_code, sku, qid, request_id, actor_id, released) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (group, sku, qid, request_id, actor_id, released),
        )
    except sqlite3.IntegrityError:
        existing = _check_existing()
        if existing is not None:
            return existing
        raise ValueError("关闭记录写入冲突")

    return {"released": released, "duplicate": False}
