"""Distribution management. All monetary values are integer fen, all dates are Beijing business dates."""
import csv
import datetime as dt
import os
import io
import json
import re

import fulfillment
import promotions

TZ = dt.timezone(dt.timedelta(hours=8))
STAGES = {"待发货": 0, "已发货": 1, "已签收": 2, "已确认": 3, "已取消": -1}


def today():
    return dt.datetime.now(TZ).date()


def date_value(value, label):
    try:
        parsed = dt.date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError()
        return value
    except (TypeError, ValueError):
        raise ValueError(label + "需为有效日期 YYYY-MM-DD")


def text_field(obj, key, label, limit=120):
    v = obj.get(key)
    if not isinstance(v, str) or not v.strip() or len(v.strip()) > limit:
        raise ValueError(f"请填写{label}（最多 {limit} 字）")
    if any(ord(ch) < 32 for ch in v.strip()):
        raise ValueError(label + "包含不可用字符")
    return v.strip()


def integer(value, label, minimum=0, maximum=100_000_000):
    if isinstance(value, str) and value.isascii() and value.isdigit():
        value = int(value)
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{label}须为 {minimum} 至 {maximum} 之间的整数")
    return value


def nullable_price(value):
    return None if value in (None, "") else integer(value, "消费者实付单价（分）")


def stage(value):
    if not isinstance(value,str) or value not in STAGES:
        raise ValueError("未知订单状态")
    return STAGES[value]


def dictionary(row, message):
    if row is None:
        raise ValueError(message)
    return dict(row)


def rows(db, sql, args=()):
    return [dict(r) for r in db.execute(sql, args)]


LINE_SELECT = """
    SELECT o.id,o.source_id,o.order_no,o.line_no,o.group_code,o.sku,o.warehouse,o.owner,
      o.ordered_on,o.qty,o.retail_cents,o.supply_cents,o.cost_cents,o.status,o.rank,o.initial_rank,
      COALESCE(o.retail_total_cents,o.qty*o.retail_cents) AS retail_total_cents,
      COALESCE(o.supply_total_cents,o.qty*o.supply_cents) AS supply_total_cents,
      COALESCE(o.cost_total_cents,o.qty*o.cost_cents) AS cost_total_cents,
      COALESCE(f.retail_refund,0) AS retail_refunded_cents,COALESCE(f.ar_refund,0) AS ar_refunded_cents,
      COALESCE(f.ap_refund,0) AS ap_refunded_cents,
      g.client,g.brand,g.name AS group_name,i.name AS item_name,
      COALESCE(f.refunded_qty,0) AS refunded_qty,
      CASE WHEN o.rank<0 THEN 0 ELSE COALESCE(o.retail_total_cents,o.qty*o.retail_cents)-COALESCE(f.retail_refund,0) END AS net_sales_cents,
      CASE WHEN o.rank>=g.ar_node THEN COALESCE(o.supply_total_cents,o.qty*o.supply_cents)-COALESCE(f.ar_refund,0) ELSE 0 END AS ar_cents,
      CASE WHEN o.rank>=g.ap_node THEN COALESCE(o.cost_total_cents,o.qty*o.cost_cents)-COALESCE(f.ap_refund,0) ELSE 0 END AS ap_cents,
      COALESCE(p.received,0) AS received_cents,COALESCE(p.paid,0) AS paid_cents
    FROM tr_orders o JOIN tr_groups g ON g.code=o.group_code
    JOIN tr_items i ON i.group_code=o.group_code AND i.sku=o.sku
    LEFT JOIN (SELECT order_id,SUM(qty) AS refunded_qty,SUM(retail_amount) AS retail_refund,
                 SUM(ar_amount) AS ar_refund,SUM(ap_amount) AS ap_refund
               FROM tr_refunds {refund_filter} GROUP BY order_id) f ON o.id=f.order_id
    LEFT JOIN (SELECT a.order_id,
                SUM(CASE WHEN v.side='ar' THEN a.amount ELSE 0 END) AS received,
                SUM(CASE WHEN v.side='ap' THEN a.amount ELSE 0 END) AS paid
               FROM tr_payments a JOIN tr_vouchers v ON v.ref=a.voucher {payment_filter} GROUP BY a.order_id) p ON o.id=p.order_id
    {order_filter}"""


LINE_VIEW = "CREATE VIEW tr_lines AS " + LINE_SELECT.format(refund_filter="", payment_filter="", order_filter="").strip()

# Scope each aggregate before grouping. Keep the arithmetic shared with the reporting view.
SCOPED_LINES = LINE_SELECT.format(
    refund_filter="WHERE order_id IN (SELECT id FROM wanted)",
    payment_filter="WHERE a.order_id IN (SELECT id FROM wanted)",
    order_filter="WHERE o.id IN (SELECT id FROM wanted)",
)


def selected_lines(db, order_ids, recognition_side=None):
    ids = list(order_ids)
    result = {}
    # Leave room below SQLite's historical 999-variable ceiling.
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        values = ",".join(["(?)"] * len(batch))
        sql = f"WITH wanted(id) AS (VALUES {values}) " + SCOPED_LINES
        if recognition_side is not None:
            sql = f"""WITH wanted(id) AS (VALUES {values})
                SELECT line.*, c.occurred_on AS confirmed_on FROM ({SCOPED_LINES}) line
                LEFT JOIN tr_recognition c ON c.order_id=line.id AND c.side=?"""
            batch = [*batch, recognition_side]
        for line in db.execute(sql, batch):
            result[line["id"]] = line
    return result


def order_line(db, order_id):
    return dictionary(selected_lines(db, [order_id]).get(order_id), "订单不存在")


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS tr_groups(
        code TEXT PRIMARY KEY, name TEXT NOT NULL, client TEXT NOT NULL, brand TEXT NOT NULL,
        starts_on TEXT NOT NULL, ends_on TEXT NOT NULL, mechanism TEXT NOT NULL,
        ar_node INTEGER NOT NULL, ap_node INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS tr_stock(
        sku TEXT NOT NULL, warehouse TEXT NOT NULL, owner TEXT NOT NULL, kind TEXT NOT NULL,
        on_hand INTEGER, updated_on TEXT, PRIMARY KEY(sku,warehouse,owner)
    );
    CREATE TABLE IF NOT EXISTS tr_items(
        group_code TEXT NOT NULL REFERENCES tr_groups(code), sku TEXT NOT NULL, name TEXT NOT NULL,
        retail_cents INTEGER, supply_cents INTEGER NOT NULL, cost_cents INTEGER NOT NULL,
        warehouse TEXT NOT NULL, owner TEXT NOT NULL,
        PRIMARY KEY(group_code,sku),
        FOREIGN KEY(sku,warehouse,owner) REFERENCES tr_stock(sku,warehouse,owner)
    );
    CREATE TABLE IF NOT EXISTS tr_item_jackyun(
        group_code TEXT NOT NULL,
        sku TEXT NOT NULL,
        owner_id TEXT NOT NULL,
        warehouse_id TEXT NOT NULL,
        sku_id TEXT NOT NULL,
        quantity_id TEXT NOT NULL,
        unit_name TEXT NOT NULL,
        PRIMARY KEY(group_code, sku),
        FOREIGN KEY(group_code, sku) REFERENCES tr_items(group_code, sku)
    );
    CREATE TABLE IF NOT EXISTS tr_orders(
        id INTEGER PRIMARY KEY, source_id TEXT NOT NULL UNIQUE, order_no TEXT NOT NULL, line_no TEXT NOT NULL,
        group_code TEXT NOT NULL, sku TEXT NOT NULL, warehouse TEXT NOT NULL, owner TEXT NOT NULL,
        ordered_on TEXT NOT NULL, qty INTEGER NOT NULL, retail_cents INTEGER,
        supply_cents INTEGER NOT NULL, cost_cents INTEGER NOT NULL, status TEXT NOT NULL,
        rank INTEGER NOT NULL, initial_rank INTEGER NOT NULL,
        UNIQUE(group_code,order_no,line_no),
        FOREIGN KEY(group_code,sku) REFERENCES tr_items(group_code,sku)
    );
    CREATE TABLE IF NOT EXISTS tr_recognition(
        order_id INTEGER NOT NULL REFERENCES tr_orders(id), side TEXT NOT NULL,
        occurred_on TEXT NOT NULL, PRIMARY KEY(order_id,side)
    );
    CREATE INDEX IF NOT EXISTS tr_items_stock_key ON tr_items(sku,warehouse,owner);
    CREATE INDEX IF NOT EXISTS tr_orders_group_date ON tr_orders(group_code,ordered_on,id);
    CREATE INDEX IF NOT EXISTS tr_order_board ON tr_orders(status,ordered_on,id);
    CREATE INDEX IF NOT EXISTS tr_order_date ON tr_orders(ordered_on);
    CREATE TABLE IF NOT EXISTS tr_refunds(
        id INTEGER PRIMARY KEY, source_id TEXT NOT NULL UNIQUE, order_id INTEGER NOT NULL REFERENCES tr_orders(id),
        occurred_on TEXT NOT NULL, qty INTEGER NOT NULL, retail_amount INTEGER, ar_amount INTEGER NOT NULL,
        ap_amount INTEGER NOT NULL, restock INTEGER NOT NULL, note TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS tr_vouchers(
        ref TEXT PRIMARY KEY, side TEXT NOT NULL, party TEXT NOT NULL, paid_on TEXT NOT NULL,
        amount INTEGER NOT NULL, fingerprint TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS tr_payments(
        voucher TEXT NOT NULL REFERENCES tr_vouchers(ref), order_id INTEGER NOT NULL REFERENCES tr_orders(id),
        amount INTEGER NOT NULL, PRIMARY KEY(voucher,order_id)
    );
    CREATE TABLE IF NOT EXISTS tr_stock_moves(
        id INTEGER PRIMARY KEY, ref TEXT NOT NULL UNIQUE, sku TEXT NOT NULL, warehouse TEXT NOT NULL, owner TEXT NOT NULL,
        occurred_on TEXT NOT NULL, delta INTEGER NOT NULL, ending INTEGER NOT NULL, reason TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS tr_refunds_by_order ON tr_refunds(order_id, occurred_on);
    CREATE INDEX IF NOT EXISTS tr_payments_by_order ON tr_payments(order_id);
    CREATE INDEX IF NOT EXISTS tr_orders_reserved ON tr_orders(sku, warehouse, owner) WHERE rank=0;
    CREATE INDEX IF NOT EXISTS tr_orders_group_sku ON tr_orders(group_code, sku, rank);
    CREATE INDEX IF NOT EXISTS tr_stock_moves_days ON tr_stock_moves(sku, warehouse, owner, occurred_on, delta);
    CREATE INDEX IF NOT EXISTS tr_stock_moves_lookup ON tr_stock_moves(sku, warehouse, owner, reason, occurred_on);
    """)
    fields={r[1] for r in db.execute("PRAGMA table_info(tr_orders)")}
    db.execute("SAVEPOINT migrate_trade_amounts")
    try:
        # A SUM of all pending lines on each reservation made large batches quadratic.
        # Backfill once, then keep this counter atomic with the source order change.
        if "reserved" not in {r[1] for r in db.execute("PRAGMA table_info(tr_stock)")}:
            db.execute("ALTER TABLE tr_stock ADD COLUMN reserved INTEGER NOT NULL DEFAULT 0")
            db.execute("""UPDATE tr_stock SET reserved=(SELECT COALESCE(SUM(qty),0) FROM tr_orders
                WHERE rank=0 AND sku=tr_stock.sku AND warehouse=tr_stock.warehouse AND owner=tr_stock.owner)
                WHERE kind='自有'""")
        for event, changes in (("INSERT", [("NEW", "+")]), ("DELETE", [("OLD", "-")]),
                               ("UPDATE OF rank,qty,sku,warehouse,owner", [("OLD", "-"), ("NEW", "+")])):
            updates = "".join(f"""UPDATE tr_stock SET reserved=reserved{sign}{row}.qty
                WHERE {row}.rank=0 AND kind='自有' AND sku={row}.sku
                AND warehouse={row}.warehouse AND owner={row}.owner;""" for row, sign in changes)
            condition = " OR ".join(f"{row}.rank=0" for row, _ in changes)
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS tr_reserved_{event.split()[0]} AFTER {event}
                ON tr_orders WHEN {condition} BEGIN {updates} END""")
        if "status_on" not in fields:
            # Older rows have no reliable status timestamp. Do not fabricate one.
            db.execute("ALTER TABLE tr_orders ADD COLUMN status_on TEXT")
        for name in ("retail_total_cents","supply_total_cents","cost_total_cents"):
            if name not in fields:
                db.execute(f"ALTER TABLE tr_orders ADD COLUMN {name} INTEGER")
        old_view=db.execute("SELECT sql FROM sqlite_master WHERE type='view' AND name='tr_lines'").fetchone()
        if old_view is None or old_view[0]!=LINE_VIEW:
            db.execute("DROP VIEW IF EXISTS tr_lines")
            db.execute(LINE_VIEW)
    except Exception:
        db.execute("ROLLBACK TO migrate_trade_amounts")
        raise
    finally:
        db.execute("RELEASE migrate_trade_amounts")
    promotions.init(db)
    fulfillment.init(db)
    import prepayments
    prepayments.init(db)
    # Older installations only recorded the initial and current ranks.
    for side, node in (("ar","ar_node"),("ap","ap_node")):
        db.execute(f"""INSERT OR IGNORE INTO tr_recognition(order_id,side,occurred_on)
            SELECT o.id,?,CASE WHEN o.initial_rank>=g.{node} THEN o.ordered_on ELSE ? END
            FROM tr_orders o JOIN tr_groups g ON g.code=o.group_code WHERE o.rank>=g.{node}""",
            (side,today().isoformat()))

def record_recognition(db,order_id,effective_on):
    order = db.execute("""SELECT o.rank,g.ar_node,g.ap_node FROM tr_orders o
        JOIN tr_groups g ON g.code=o.group_code WHERE o.id=?""",(order_id,)).fetchone()
    for side,node in (("ar","ar_node"),("ap","ap_node")):
        if order["rank"]>=order[node]:
            db.execute("INSERT OR IGNORE INTO tr_recognition(order_id,side,occurred_on) VALUES(?,?,?)",
                       (order_id,side,effective_on))


def _norm_jky_str(value):
    if value is None or isinstance(value, bool):
        return ""
    return str(value).strip()


def _jky_id(value, label):
    text = value.strip() if isinstance(value, str) else ""
    if not text or len(text) > 120 or any(ord(ch) < 32 for ch in text):
        raise ValueError(f"{label}缺失或无效")
    return text


def _load_jackyun_snapshot(db):
    from jackyun_report import load_report
    path = os.getenv("ERP_JKY_INVENTORY_FILE", "").strip()
    mode = db.execute("SELECT value FROM erp_settings WHERE key='mode'").fetchone()
    if not path or not mode or mode[0] != "production":
        raise ValueError("未配置正式吉客云库存，无法绑定")
    try:
        snapshot = load_report(path)
    except (ValueError, OSError, RecursionError):
        raise ValueError("吉客云库存快照暂不可用，请刷新后再选") from None
    if snapshot.get("kind") != "inventory":
        raise ValueError("吉客云库存快照类型有误")
    return snapshot["rows"]


def verify_jackyun_binding(db, data, sku, warehouse, jackyun_rows=None):
    binding = data.get("jackyun_binding")
    if binding is None:
        return None
    if not isinstance(binding, dict):
        raise ValueError("吉客云绑定信息格式有误")
    owner_id = _jky_id(binding.get("ownerId"), "吉客云货主 ID")
    warehouse_id = _jky_id(binding.get("warehouseId"), "吉客云仓库 ID")
    sku_id = _jky_id(binding.get("skuId"), "吉客云规格 ID")
    req_quantity_id = _jky_id(binding.get("quantityId"), "吉客云库存标识")
    req_unit_name = _jky_id(binding.get("unitName"), "吉客云库存单位")
    rows_data = _load_jackyun_snapshot(db) if jackyun_rows is None else jackyun_rows
    matches = [
        r for r in rows_data
        if isinstance(r, dict)
        and _norm_jky_str(r.get("ownerId")) == owner_id
        and _norm_jky_str(r.get("warehouseId")) == warehouse_id
        and _norm_jky_str(r.get("skuId")) == sku_id
    ]
    if not matches:
        raise ValueError("吉客云库存快照中未找到对应的货主、仓库与规格记录")
    if len(matches) > 1:
        raise ValueError("吉客云库存快照存在多条匹配或单位歧义，不可自动绑定")
    snap = matches[0]
    snap_quantity_id = _jky_id(snap.get("quantityId"), "快照库存标识")
    snap_unit_name = _jky_id(snap.get("unitName"), "快照库存单位")
    if req_quantity_id != snap_quantity_id:
        raise ValueError("吉客云库存记录标识已变化，请重新选择")
    if req_unit_name != snap_unit_name:
        raise ValueError("吉客云库存单位已变化，请重新核对")
    valid_skus = {v for v in (_norm_jky_str(snap.get("skuBarcode")), _norm_jky_str(snap.get("skuId"))) if v}
    valid_whs = {v for v in (_norm_jky_str(snap.get("warehouseName")), _norm_jky_str(snap.get("warehouseCode")), _norm_jky_str(snap.get("warehouseId"))) if v}
    if sku not in valid_skus:
        raise ValueError("商品 SKU 与所选吉客云库存记录不一致")
    if warehouse not in valid_whs:
        raise ValueError("履约仓与所选吉客云库存记录不一致")
    return {
        "owner_id": owner_id,
        "warehouse_id": warehouse_id,
        "sku_id": sku_id,
        "quantity_id": snap_quantity_id,
        "unit_name": snap_unit_name,
    }


def group_item(db, data, code, brand, jackyun_rows=None):
    sku = text_field(data, "sku", "SKU")
    name = text_field(data, "name", "商品名")
    kind = data.get("kind", "代发")
    if kind not in ("代发", "自有"):
        raise ValueError("库存类型须为代发或自有")
    warehouse = text_field(data, "warehouse", "仓库")
    owner = brand if kind == "代发" else "本公司"
    retail = nullable_price(data.get("retail_cents"))
    supply = integer(data.get("supply_cents"), "供货单价（分）")
    cost = integer(data.get("cost_cents"), "品牌单价（分）")
    if db.execute("SELECT 1 FROM tr_items WHERE group_code=? AND sku=?", (code,sku)).fetchone():
        raise ValueError("该团已配置此 SKU")
    stock = db.execute("SELECT kind FROM tr_stock WHERE sku=? AND warehouse=? AND owner=?", (sku,warehouse,owner)).fetchone()
    if stock and stock["kind"] != kind:
        raise ValueError("仓库货主和库存类型冲突")
    verified = verify_jackyun_binding(db, data, sku, warehouse, jackyun_rows=jackyun_rows)
    if verified and db.execute(
        "SELECT 1 FROM tr_item_jackyun WHERE group_code=? AND owner_id=? AND warehouse_id=? AND sku_id=?",
        (code, verified["owner_id"], verified["warehouse_id"], verified["sku_id"]),
    ).fetchone():
        raise ValueError("该团已绑定此吉客云商品，请核对原商品条码")
    db.execute("INSERT OR IGNORE INTO tr_stock(sku,warehouse,owner,kind) VALUES(?,?,?,?)", (sku,warehouse,owner,kind))
    db.execute("INSERT INTO tr_items VALUES(?,?,?,?,?,?,?,?)",
               (code,sku,name,retail,supply,cost,warehouse,owner))
    if verified:
        db.execute(
            """INSERT INTO tr_item_jackyun(group_code,sku,owner_id,warehouse_id,sku_id,quantity_id,unit_name)
               VALUES(?,?,?,?,?,?,?)""",
            (code, sku, verified["owner_id"], verified["warehouse_id"], verified["sku_id"],
             verified["quantity_id"], verified["unit_name"]),
        )
    return {"sku":sku}


def create_group(db,data):
    code = text_field(data,"code","团号")
    name = text_field(data,"name","团名")
    client = text_field(data,"client","下游客户")
    brand = text_field(data,"brand","上游品牌")
    start_at,end_at = promotions.window(data)
    start,end = start_at[:10],end_at[:10]
    mechanism = str(data.get("mechanism","")).strip()
    if len(mechanism)>4000:
        raise ValueError("活动机制最多 4000 字")
    ar = stage(data.get("ar_node","已发货"))
    ap = stage(data.get("ap_node","已发货"))
    if min(ar,ap)<1:
        raise ValueError("结算节点须为发货、签收或确认")
    if db.execute("SELECT 1 FROM tr_groups WHERE code=?", (code,)).fetchone():
        raise ValueError("该团号已存在")
    items = data.get("items",[])
    if not isinstance(items,list) or len(items)>100:
        raise ValueError("单次最多登记 100 个商品")
    db.execute("INSERT INTO tr_groups VALUES(?,?,?,?,?,?,?,?,?)",(code,name,client,brand,start,end,mechanism,ar,ap))
    db.execute("INSERT INTO tr_windows VALUES(?,?,?)",(code,start_at,end_at))
    jackyun_rows = None
    for item in items:
        if not isinstance(item,dict):
            raise ValueError("团商品格式有误")
        if item.get("jackyun_binding") is not None and jackyun_rows is None:
            jackyun_rows = _load_jackyun_snapshot(db)
        group_item(db,item,code,brand,jackyun_rows=jackyun_rows)
    return {"code":code}


def get_item(db,code,sku):
    return dictionary(db.execute("SELECT * FROM tr_items WHERE group_code=? AND sku=?", (code,sku)).fetchone(),
                      "请先在该团配置此 SKU 的品牌结算价和供货价")


def stock_level(db,sku,warehouse,owner):
    return dictionary(db.execute("SELECT * FROM tr_stock WHERE sku=? AND warehouse=? AND owner=?",
                                 (sku,warehouse,owner)).fetchone(),"库存记录不存在")


def check_historical_stock(db, stock, day, quantity):
    # Walk backwards from today's physical count. A backdated shipment reduces
    # every intervening daily closing balance, not just the balance on its date.
    if not stock["updated_on"] or day >= stock["updated_on"]:
        return
    remaining = stock["on_hand"] - quantity
    for delta, in db.execute("""SELECT SUM(delta) FROM tr_stock_moves
            WHERE sku=? AND warehouse=? AND owner=? AND occurred_on>?
            GROUP BY occurred_on ORDER BY occurred_on DESC""",
            (stock["sku"], stock["warehouse"], stock["owner"], day)):
        remaining -= delta
        if remaining < 0:
            raise ValueError("补录出库将导致历史库存不足")


def stock_move(db,stock,qty,date,ref,reason):
    ending = (stock["on_hand"] or 0)+qty
    updated_on=max(date,stock["updated_on"] or date)
    db.execute("UPDATE tr_stock SET on_hand=?,updated_on=? WHERE sku=? AND warehouse=? AND owner=?",
               (ending,updated_on,stock["sku"],stock["warehouse"],stock["owner"]))
    db.execute("INSERT INTO tr_stock_moves(ref,sku,warehouse,owner,occurred_on,delta,ending,reason) VALUES(?,?,?,?,?,?,?,?)",
               (ref,stock["sku"],stock["warehouse"],stock["owner"],date,qty,ending,reason))


def sync_stock(db,data):
    ref = "stock:"+text_field(data,"ref","库存操作编号")
    sku = text_field(data,"sku","SKU")
    warehouse = text_field(data,"warehouse","仓库")
    owner = text_field(data,"owner","货主")
    date = date_value(data.get("occurred_on"),"库存日期")
    quantity = integer(data.get("quantity"),"库存数量",0,10_000_000)
    existing = db.execute("SELECT * FROM tr_stock_moves WHERE ref=?", (ref,)).fetchone()
    if existing:
        if (sku,warehouse,owner,date,quantity) != tuple(existing[k] for k in ("sku","warehouse","owner","occurred_on","ending")):
            raise ValueError("库存操作编号已由另一条记录使用")
        return {"duplicate":True}
    stock = stock_level(db,sku,warehouse,owner)
    if stock["updated_on"] and date < stock["updated_on"]:
        raise ValueError("库存快照早于当前更新时间")
    if quantity < stock["reserved"]:
        raise ValueError("自有实物库存不能少于待发货占用量")
    stock_move(db,stock,quantity-(stock["on_hand"] or 0),date,ref,"品牌可供量快照" if stock["kind"]=="代发" else "实盘调整")
    return {"duplicate":False}


def transition(db,order,new_status,effective_on):
    old_rank = order.get("rank")
    new_rank = stage(new_status)
    if effective_on<order["ordered_on"]:
        raise ValueError("订单状态日期不能早于下单日")
    if old_rank is not None:
        existing=db.execute("SELECT MAX(occurred_on) FROM tr_recognition WHERE order_id=?",(order["id"],)).fetchone()[0]
        if existing and effective_on<existing:
            raise ValueError("状态日期早于上一结算节点")
        previous = order.get("status_on")
        if not previous and old_rank > 0:
            # A legacy shipment can precede both contractual settlement nodes.
            dispatch = db.execute("SELECT occurred_on FROM tr_stock_moves WHERE ref=?",
                                  ("ship:"+order["source_id"],)).fetchone()
            previous = dispatch[0] if dispatch else None
        if previous and effective_on < previous:
            raise ValueError(f"状态日期早于上一状态生效日 {previous}")
    if order.get("id") and db.execute("SELECT 1 FROM tr_dispatch_errors WHERE order_id=?",(order["id"],)).fetchone():
        raise ValueError("该发货记录已撤销")
    if new_rank == old_rank:
        return False
    if old_rank is not None and (old_rank<0 or (new_rank<0 and old_rank>0) or (0<=new_rank<old_rank)):
        raise ValueError("该状态变更无效；已发订单请登记售后")
    if old_rank is not None:
        import finance_control
        finance_control.ensure_open_day(db, effective_on)
    if old_rank not in (None, 0) or new_rank<0:
        return True
    stock = stock_level(db,order["sku"],order["warehouse"],order["owner"])
    if stock["kind"] == "自有":
        # A dated physical count already includes older shipments imported later.
        snapshot=db.execute("SELECT MAX(occurred_on) FROM tr_stock_moves WHERE sku=? AND warehouse=? AND owner=? AND reason='实盘调整'",
                            (order["sku"],order["warehouse"],order["owner"])).fetchone()[0]
        if new_rank>0 and snapshot and effective_on<snapshot:
            return True
        if stock["on_hand"] is None:
            raise ValueError("请先登记自有仓实物库存")
        reserved_other = stock["reserved"]-(order["qty"] if old_rank==0 else 0)
        if stock["on_hand"]-reserved_other < order["qty"]:
            raise ValueError("自有仓可用库存不足")
        if new_rank>0:
            check_historical_stock(db,stock,effective_on,order["qty"])
            stock_move(db,stock,-order["qty"],effective_on,
                       "ship:"+order["source_id"],"订单发货 "+order["order_no"])
    return True


def update_status(db, order, status, effective_on):
    if not transition(db, order, status, effective_on):
        return False
    db.execute("UPDATE tr_orders SET status=?,rank=?,status_on=? WHERE id=?",
               (status, stage(status), effective_on, order["id"]))
    record_recognition(db, order["id"], effective_on)
    return True


def enter_order(db,data):
    source = text_field(data,"source_id","来源行号")
    number = text_field(data,"order_no","原订单号")
    line = str(data.get("line_no","1")).strip()
    if not line or len(line)>80:
        raise ValueError("订单行号无效")
    code = text_field(data,"group_code","团号")
    sku = text_field(data,"sku","SKU")
    item = get_item(db,code,sku)
    order_time = promotions.local_time(data["ordered_at"],"下单时间") if data.get("ordered_at") else None
    date = date_value(data.get("ordered_on") or (order_time and order_time[:10]),"下单日")
    qty = integer(data.get("qty"),"商品数量",1,1_000_000)
    totals = {}
    rates = {}
    for kind in ("retail","supply","cost"):
        total_key=kind+"_total_cents"
        totals[kind]=None if data.get(total_key) in (None,"") else integer(data[total_key],"订单行总额（分）",0,10**14)
        supplied=data.get(kind+"_cents")
        if supplied not in (None,""):
            rates[kind]=integer(supplied,"单价（分）")
        elif totals[kind] is not None and totals[kind]%qty==0 and totals[kind]//qty<=100_000_000:
            rates[kind]=totals[kind]//qty
        else:
            rates[kind]=None if kind=="retail" else item[kind+"_cents"]
    retail,supply,cost=(rates[k] for k in ("retail","supply","cost"))
    warehouse = data.get("warehouse") or item["warehouse"]
    if warehouse != item["warehouse"]:
        raise ValueError("仓库与该团商品的履约仓不符")
    status = data.get("status","已发货")
    rank = stage(status)
    args = (source,number,line,code,sku,warehouse,item["owner"],date,qty,retail,supply,cost)
    fields = ("source_id","order_no","line_no","group_code","sku","warehouse","owner","ordered_on","qty","retail_cents","supply_cents","cost_cents")
    existing = db.execute("SELECT * FROM tr_orders WHERE source_id=? OR (group_code=? AND order_no=? AND line_no=?)",
                          (source,code,number,line)).fetchone()
    if existing:
        match=dict(zip(fields,args))
        if retail is None:
            match["retail_cents"]=existing["retail_cents"]
        total_changed=False
        for kind in ("retail","supply","cost"):
            unit_key=kind+"_cents"
            total_key=kind+"_total_cents"
            previous_total=existing[total_key]
            if previous_total is None and existing[unit_key] is not None:
                previous_total=existing[unit_key]*existing["qty"]
            incoming_total=totals[kind]
            if incoming_total is None and rates[kind] is not None:
                incoming_total=rates[kind]*qty
            # An unavailable retail figure from the feed may have been completed locally.
            if incoming_total is not None and previous_total!=incoming_total:
                total_changed=True
            if data.get(unit_key) in (None,"") and totals[kind] is not None:
                match[unit_key]=existing[unit_key]
        if total_changed or any(existing[k]!=match[k] for k in fields):
            raise ValueError("来源行或原订单行已存在且内容不一致，请核对原单")
        if rank<0 and existing["rank"]>0:
            raise ValueError("已发货订单应通过售后单冲销，不能直接取消")
        promotions.check_replay(db,existing,data)
        updated = False
        if existing["rank"]>=0 and (rank>existing["rank"] or (rank<0 and existing["rank"]==0)):
            effective_on=date_value(data.get("status_on",today().isoformat()),"状态日期")
            updated = update_status(db,dict(existing),status,effective_on)
        return {"id":existing["id"],"duplicate":not updated,"updated":updated}
    order = dict(zip(fields,args))
    effective_on=date_value(data.get("status_on",date),"状态日期")
    if rank >= 0:
        fulfillment.reserve(db,order)
    transition(db,order,status,effective_on)
    cur = db.execute("""INSERT INTO tr_orders(source_id,order_no,line_no,group_code,sku,warehouse,owner,
                          ordered_on,qty,retail_cents,supply_cents,cost_cents,status,rank,initial_rank,
                          retail_total_cents,supply_total_cents,cost_total_cents,status_on)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                     args+(status,rank,rank,totals["retail"],totals["supply"],totals["cost"],effective_on))
    promotions.bind(db,cur.lastrowid,data,order)
    record_recognition(db,cur.lastrowid,effective_on)
    return {"id":cur.lastrowid,"duplicate":False,"updated":False}


def complete_retail(db,data):
    order_id=integer(data.get("order_id"),"订单行号",1)
    order=order_line(db, order_id)
    if order["retail_total_cents"] is not None:
        raise ValueError("此订单已有实际成交额")
    price=nullable_price(data.get("retail_cents"))
    total=data.get("retail_total_cents")
    if total in (None,""):
        if price is None:
            raise ValueError("请填写消费者实际支付的行总额或单价")
        total=order["qty"]*price
    else:
        total=integer(total,"消费者实付总额（分）",0,10**14)
    if price is None and total%order["qty"]==0 and total//order["qty"]<=100_000_000:
        price=total//order["qty"]
    refunds=rows(db,"SELECT id FROM tr_refunds WHERE order_id=?",(order_id,))
    reported=data.get("refund_amounts",{})
    if not isinstance(reported,dict) or set(reported)!={str(r["id"]) for r in refunds}:
        raise ValueError("请同步填写每笔历史售后实际退给消费者的金额")
    amounts={int(k):integer(v,"实际退款金额",0,10**14) for k,v in reported.items()}
    if sum(amounts.values())>total:
        raise ValueError("累计消费者退款超过订单实付")
    db.execute("UPDATE tr_orders SET retail_cents=?,retail_total_cents=? WHERE id=?",(price,total,order_id))
    db.executemany("UPDATE tr_refunds SET retail_amount=? WHERE id=?",[(v,k) for k,v in amounts.items()])
    return {"id":order_id,"retail_cents":price,"retail_total_cents":total}


def enter_refund(db,data):
    source = text_field(data,"source_id","售后单号")
    order_id = integer(data.get("order_id"),"订单行号",1)
    order = order_line(db, order_id)
    if order["rank"]<1:
        raise ValueError("仅已发货的订单可登记售后")
    if db.execute("SELECT 1 FROM tr_dispatch_errors WHERE order_id=?",(order_id,)).fetchone():
        raise ValueError("误记出库已撤销，无需重复退货或验收入库")
    date = date_value(data.get("occurred_on"),"售后日期")
    if date<order["ordered_on"]:
        raise ValueError("售后日期不能早于订单日期")
    qty = integer(data.get("qty",0),"退货件数",0,order["qty"])
    restock = integer(data.get("restock",0),"验收入库件数",0,order["qty"])
    note = str(data.get("note","")).strip()[:500]
    existing = db.execute("SELECT * FROM tr_refunds WHERE source_id=?", (source,)).fetchone()
    if existing:
        same = (order_id,date,qty,restock,note)==tuple(existing[k] for k in ("order_id","occurred_on","qty","restock","note"))
        for key in ("retail_amount","ar_amount","ap_amount"):
            if key in data:
                explicit=None if data[key] is None else integer(data[key],"退款金额（分）",0,10**14)
                same = same and explicit==existing[key]
        if not same:
            raise ValueError("售后单号已使用且内容不一致")
        return {"id":existing["id"],"duplicate":True}
    already=order["refunded_qty"]
    total_qty=order["qty"]
    if already+qty>total_qty:
        raise ValueError("累计退货超过原单件数")
    amounts={}
    for key,total_col,prior_col in (("retail_amount","retail_total_cents","retail_refunded_cents"),
                                   ("ar_amount","supply_total_cents","ar_refunded_cents"),
                                   ("ap_amount","cost_total_cents","ap_refunded_cents")):
        total=order[total_col]
        prior=order[prior_col]
        if total is None:
            if data.get(key) is not None:
                raise ValueError("原单消费者实付待补，无法核对退款金额")
            amounts[key]=None
        elif key in data:
            amounts[key]=integer(data[key],"退款金额（分）",0,10**14)
        else:
            # Round each cumulative amount once so the final return absorbs the last fen.
            nominal=(2*total*(already+qty)+total_qty)//(2*total_qty)
            amounts[key]=max(0,nominal-prior) if qty else 0
        if total is not None and prior+(amounts[key] or 0)>total:
            raise ValueError("累计退款超过原单行金额")
    if restock>qty:
        # A separate acceptance may consume earlier unstocked returns only.
        # Reserve enough for already posted acceptances on later dates too.
        pending = 0
        for day, delta in db.execute("""SELECT occurred_on,SUM(qty-restock) FROM tr_refunds
                WHERE order_id=? GROUP BY occurred_on ORDER BY occurred_on""",(order_id,)):
            if day>date and pending<restock-qty:
                raise ValueError("验收入库不能使用未来日期的退货")
            pending += delta
        if pending<restock-qty:
            raise ValueError("累计验收入库件数超过已退件数")
    if not any((qty,restock,*amounts.values())):
        raise ValueError("请输入退货件数、验收入库件数或退款金额")
    args=(source,order_id,date,qty,amounts["retail_amount"],amounts["ar_amount"],amounts["ap_amount"],restock,note)
    if restock:
        stock = stock_level(db,order["sku"],order["warehouse"],order["owner"])
        if stock["kind"]!="自有":
            raise ValueError("代发仓的可供量请按品牌快照更新")
        departure = db.execute("SELECT occurred_on FROM tr_stock_moves WHERE ref=?",
                               ("ship:" + order["source_id"],)).fetchone()
        if departure and date < departure["occurred_on"]:
            raise ValueError("退货验收入库日期不能早于该订单的出库日期")
        snapshot=db.execute("SELECT MAX(occurred_on) FROM tr_stock_moves WHERE sku=? AND warehouse=? AND owner=? AND reason='实盘调整'",
                            (order["sku"],order["warehouse"],order["owner"])).fetchone()[0]
        if not snapshot or date>=snapshot:
            stock_move(db,stock,restock,date,"return:"+source,"退货验收入库 "+order["order_no"])
    cur=db.execute("""INSERT INTO tr_refunds(source_id,order_id,occurred_on,qty,retail_amount,ar_amount,ap_amount,restock,note)
        VALUES(?,?,?,?,?,?,?,?,?)""",args)
    return {"id":cur.lastrowid,"duplicate":False}


def check_reverse_dates(db, records, lines, side, paid_on):
    # Only reverse vouchers need this check. Starting from current overpayment,
    # undo future receipts and credits in reverse date order for each order.
    # Bind one group at a time, never query once per allocated line.
    ids = list(records)
    refund = "ar_amount" if side=="ar" else "ap_amount"
    due, paid = ("ar_cents","received_cents") if side=="ar" else ("ap_cents","paid_cents")
    for start in range(0, len(ids), 500):
        batch = ids[start:start+500]
        values = ",".join(["(?)"]*len(batch))
        changes = db.execute(f"""WITH wanted(id) AS (VALUES {values}), changes AS (
            SELECT r.order_id,r.occurred_on AS day,r.{refund} AS amount FROM tr_refunds r
             WHERE r.order_id IN (SELECT id FROM wanted) AND r.occurred_on>?
            UNION ALL
            SELECT a.order_id,v.paid_on,a.amount FROM tr_payments a JOIN tr_vouchers v ON a.voucher=v.ref
             WHERE a.order_id IN (SELECT id FROM wanted) AND v.side=? AND v.paid_on>?)
            SELECT order_id,day,SUM(amount) FROM changes GROUP BY order_id,day ORDER BY order_id,day DESC""",
            (*batch,paid_on,side,paid_on))
        margin = {k: lines[k][paid]-lines[k][due]+records[k] for k in batch}
        for k, _, delta in changes:
            margin[k] -= delta
            if margin[k]<0:
                raise ValueError("退款核销不能使用未来日期的收付款或售后冲减")


def enter_payment(db,data,internal=False):
    side = data.get("side")
    if side not in ("ar","ap"):
        raise ValueError("选择客户收款或品牌付款")
    direction=data.get("direction","normal")
    if direction not in ("normal","reverse"):
        raise ValueError("请选择正向核销或退款核销")
    sign=-1 if direction=="reverse" else 1
    ref = text_field(data,"ref","收付款流水号")
    if not internal and (ref.startswith("PRE-") or db.execute("SELECT 1 FROM customer_deposits WHERE ref=?",(ref,)).fetchone()):
        raise ValueError("该流水已预存或为系统保留")
    paid_on = date_value(data.get("paid_on"),"收付日期")
    allocations = data.get("allocations")
    if allocations is None:
        allocations = [{"order_id":data.get("order_id"),"amount":data.get("amount")}]
    if not isinstance(allocations,list) or not 1<=len(allocations)<=1000:
        raise ValueError("核销明细须包含 1 至 1000 行")
    records = {}
    for allocation in allocations:
        if not isinstance(allocation,dict):
            raise ValueError("核销明细无效")
        k = integer(allocation.get("order_id"),"订单行号",1)
        if k in records:
            raise ValueError("同一笔流水的核销行重复")
        records[k] = sign*integer(allocation.get("amount"),"核销金额（分）",1,10**14)
    fp = json.dumps([side,paid_on,sorted(records.items())])
    old = db.execute("SELECT fingerprint FROM tr_vouchers WHERE ref=?", (ref,)).fetchone()
    if old:
        if old["fingerprint"] != fp:
            raise ValueError("流水号已登记且金额、日期或核销对象不同")
        return {"duplicate":True}
    lines = selected_lines(db, records, side)
    party = None
    for k,amt in records.items():
        line = dictionary(lines.get(k), "核销订单不存在")
        if line["confirmed_on"] and paid_on < line["confirmed_on"]:
            raise ValueError("核销日期不能早于当前订单的结算确认日期")
        current_party = line["client" if side=="ar" else "brand"]
        if party is not None and current_party != party:
            raise ValueError("同一笔收付款只能核销同一往来单位")
        party = current_party
        if paid_on < line["ordered_on"]:
            raise ValueError("核销日期不能早于订单日期")
        outstanding = (line["ar_cents"]-line["received_cents"] if side=="ar" else line["ap_cents"]-line["paid_cents"])
        if sign*amt>sign*outstanding:
            raise ValueError("核销金额超过该订单行当前余额")
    if sign<0:
        check_reverse_dates(db,records,lines,side,paid_on)
    db.execute("INSERT INTO tr_vouchers VALUES(?,?,?,?,?,?)",(ref,side,party,paid_on,sum(records.values()),fp))
    db.executemany("INSERT INTO tr_payments VALUES(?,?,?)",[(ref,k,v) for k,v in records.items()])
    return {"duplicate":False,"amount":sum(records.values())}


LIVE_LINE = "NOT EXISTS (SELECT 1 FROM tr_dispatch_errors e WHERE e.order_id=o.id)"


def work_board(db):
    """Counts and card previews share the HTTP request's SQLite snapshot."""
    claims = db.execute("""SELECT * FROM tr_claims WHERE assigned_group IS NULL
                            ORDER BY modified,source_id LIMIT 8""").fetchall()
    result = {"claims": {
        "total": db.execute("SELECT count(*) FROM tr_claims WHERE assigned_group IS NULL").fetchone()[0],
        "rows": fulfillment.claim_records(db, claims),
    }}
    for key, status in (("pending","待发货"), ("shipped","已发货")):
        where = "o.status=? AND " + LIVE_LINE
        total = db.execute(f"SELECT count(*) FROM tr_orders o WHERE {where}", (status,)).fetchone()[0]
        cards = rows(db, f"""SELECT o.id,o.order_no,o.line_no,o.sku,o.qty,o.warehouse,
                            o.ordered_on,o.group_code,g.client,o.status
                        FROM tr_orders o JOIN tr_groups g ON g.code=o.group_code
                        WHERE {where} ORDER BY o.ordered_on DESC,o.id DESC LIMIT 8""", (status,))
        result[key] = {"total": total, "rows": cards}
    return result


def list_orders(db, query, limit=None, offset=0):
    return [dict(row) for row in order_cursor(db, query, limit, offset)]


def order_cursor(db, query, limit=None, offset=0):
    filters = []
    args = []
    if query.get("active_only") == "1":
        filters.append(LIVE_LINE)
    for field in ("group_code", "client", "brand", "sku", "order_no", "status"):
        if query.get(field):
            table = "g" if field in ("client", "brand") else "o"
            filters.append(f"{table}.{field}=?")
            args.append(query[field])
    for key, expr in (("start","o.ordered_on>=?"),("end","o.ordered_on<=?")):
        if query.get(key):
            filters.append(expr)
            args.append(date_value(query[key],"查询日期"))
    if query.get("q"):
        search = text_field(query, "q", "搜索词")
        columns = ("o.order_no", "o.sku", "o.group_code", "g.client", "g.brand")
        filters.append("(" + " OR ".join(f"instr(lower({col}),lower(?))>0" for col in columns) + ")")
        args.extend([search] * len(columns))
    where = " WHERE " + " AND ".join(filters) if filters else ""
    page = ""
    if limit is not None:
        page = " LIMIT ? OFFSET ?"
        args.extend([limit,offset])
    return db.execute(f"""WITH wanted(id) AS (
            SELECT o.id FROM tr_orders o JOIN tr_groups g ON g.code=o.group_code
            JOIN tr_promo_orders promo ON promo.order_id=o.id {where}
            ORDER BY o.ordered_on DESC,o.id DESC {page})
        SELECT line.*,e.ref AS dispatch_reversal,p.ordered_at,p.role AS line_role,
            p.state AS mechanism_state,r.version AS mechanism_version,r.summary AS mechanism_summary
        FROM ({SCOPED_LINES}) line JOIN tr_promo_orders p ON p.order_id=line.id
        LEFT JOIN tr_rules r ON r.id=p.rule_id LEFT JOIN tr_dispatch_errors e ON e.order_id=line.id
        ORDER BY line.ordered_on DESC,line.id DESC""", args)


ORDER_CSV = (
    ("source_id","来源行号"), ("order_no","原订单号"), ("line_no","订单行"), ("group_code","团号"),
    ("client","客户"), ("brand","品牌"), ("sku","SKU"), ("warehouse","仓库"), ("ordered_on","日期"),
    ("status","状态"), ("qty","件数"), ("refunded_qty","已退件数"), ("retail_cents","消费者实付单价（元）"),
    ("supply_cents","供货单价（元）"), ("cost_cents","品牌单价（元）"), ("retail_total_cents","消费者实付行总额（元）"),
    ("supply_total_cents","供货行总额（元）"), ("cost_total_cents","品牌行总额（元）"), ("net_sales_cents","净销售（元）"),
    ("ar_cents","应收（元）"), ("ap_cents","应付（元）"), ("ordered_at","下单时刻（北京时间）"),
    ("line_role","订单行属性"), ("mechanism_state","机制状态"), ("mechanism_version","机制版本"),
    ("mechanism_summary","机制摘要"),
)


def csv_cell(key, value):
    if value is None:
        return ""
    if key.endswith("_cents"):
        return ("-" if value < 0 else "") + f"{abs(value)//100}.{abs(value)%100:02d}"
    if key == "line_role":
        return "赠品" if value == "gift" else "销售商品"
    if key == "ordered_at":
        value = value.replace("T", " ", 1)
    # Quoting alone does not prevent spreadsheet formulas in user-supplied text.
    if isinstance(value, str) and re.match(r"^[\s\x00-\x1f\ufeff]*[=+@-]", value):
        return "'" + value
    return value


def order_snapshot(db, query):
    """A single SELECT pins the same SQLite snapshot for all lines and totals."""
    if "limit" in query or "offset" in query:
        raise ValueError("订单快照不支持分页参数")
    mode = query["snapshot"]
    if mode == "csv":
        output = io.StringIO(newline="")
        writer = csv.writer(output, quoting=csv.QUOTE_ALL)
        writer.writerow(label for _, label in ORDER_CSV)
        count = 0
        for row in order_cursor(db, query):
            writer.writerow(csv_cell(key, row[key]) for key, _ in ORDER_CSV)
            count += 1
        return {"csv": output.getvalue(), "count": count}
    if mode not in ("ar", "ap"):
        raise ValueError("订单快照类型无效")
    party, due_key, paid_key = (("client", "ar_cents", "received_cents") if mode == "ar"
                                else ("brand", "ap_cents", "paid_cents"))
    text_field(query, party, "往来单位")
    keys = ("id", "order_no", "line_no", "item_name", "group_code", "sku", "ordered_on", due_key, paid_key)
    lines = []
    total = paid = 0
    for row in order_cursor(db, query):
        lines.append({k: row[k] for k in keys})
        total += row[due_key]
        paid += row[paid_key]
    return {"rows": lines, "total": total, "paid": paid, "balance": total - paid}


def group_summary(db):
    # Revenue uses actual order lines. Gift quantities are separately identified for fulfilment.
    result = rows(db,"""SELECT g.*,w.starts_at,w.ends_at,COALESCE(t.sales,0) AS sales,COALESCE(t.orders,0) AS orders,
         COALESCE(t.qty,0) AS qty,COALESCE(t.missing_retail,0) AS missing_retail
         FROM tr_groups g JOIN tr_windows w ON w.group_code=g.code LEFT JOIN (
         SELECT o.group_code,SUM(o.net_sales_cents) AS sales,
         COUNT(DISTINCT CASE WHEN p.role='sale' THEN o.order_no END) AS orders,
         SUM(CASE WHEN p.role='sale' THEN o.qty-o.refunded_qty ELSE 0 END) AS qty,
         SUM(o.retail_total_cents IS NULL) AS missing_retail FROM tr_lines o
         JOIN tr_promo_orders p ON p.order_id=o.id WHERE o.rank>=0 GROUP BY o.group_code
         ) t ON t.group_code=g.code ORDER BY w.starts_at DESC,g.code""")
    current=promotions.now()
    for g in result:
        g["status"]="待开团" if current<g["starts_at"] else ("已结束" if current>g["ends_at"] else "进行中")
    return result


def groups(db):
    result = group_summary(db)
    by_code = {g["code"]: g for g in result}
    for group in result:
        group["items"] = []
    current = promotions.now()
    active={}
    for rule in db.execute("SELECT * FROM tr_rules ORDER BY effective_at DESC"):
        group=by_code[rule["group_code"]]
        when=max(group["starts_at"],min(current,group["ends_at"]))
        key=(rule["group_code"],rule["sku"])
        if key not in active and rule["effective_at"]<=when:
            active[key]=promotions.public(rule)
    bindings = {
        (r["group_code"], r["sku"]): {
            "ownerId": r["owner_id"],
            "warehouseId": r["warehouse_id"],
            "skuId": r["sku_id"],
            "quantityId": r["quantity_id"],
            "unitName": r["unit_name"],
        }
        for r in db.execute(
            "SELECT group_code,sku,owner_id,warehouse_id,sku_id,quantity_id,unit_name FROM tr_item_jackyun"
        )
    }
    for item in rows(db,"""SELECT i.*,COALESCE(q.orders,0) AS orders,COALESCE(q.qty,0) AS qty,
        COALESCE(q.gift_qty,0) AS gift_qty,COALESCE(q.refunded_qty,0) AS refunded_qty,
        COALESCE(q.sales,0) AS sales,COALESCE(q.missing_retail,0) AS missing_retail
        FROM tr_items i LEFT JOIN (SELECT o.group_code,o.sku,
        COUNT(DISTINCT CASE WHEN p.role='sale' THEN o.order_no END) AS orders,
        SUM(CASE WHEN p.role='sale' THEN o.qty ELSE 0 END) AS qty,
        SUM(CASE WHEN p.role='gift' THEN o.qty-o.refunded_qty ELSE 0 END) AS gift_qty,
        SUM(CASE WHEN p.role='sale' THEN o.refunded_qty ELSE 0 END) AS refunded_qty,
        SUM(o.net_sales_cents) AS sales,SUM(o.retail_total_cents IS NULL) AS missing_retail
        FROM tr_lines o JOIN tr_promo_orders p ON p.order_id=o.id WHERE o.rank>=0 GROUP BY o.group_code,o.sku
        ) q ON q.group_code=i.group_code AND q.sku=i.sku ORDER BY i.sku"""):
        item["mechanism_rule"]=active.get((item["group_code"],item["sku"]))
        item["jackyun_binding"]=bindings.get((item["group_code"],item["sku"]))
        by_code[item["group_code"]]["items"].append(item)
    return result


def client_performance(db):
    balances={row["party"]:row["balance"] for row in settlement(db,"ar")}
    clients={}
    for group in groups(db):
        client=group["client"]
        record=clients.setdefault(client,{"client":client,"groups":0,"orders":0,"sales":0,
            "missing_retail":0,"net_qty":0,"balance":balances.get(client,0),"items":{},"campaigns":[]})
        record["groups"]+=1
        record["net_qty"]+=group["qty"]
        for key in ("orders","sales","missing_retail"):
            record[key]+=group[key]
        record["campaigns"].append({key:group[key] for key in ("code","name","starts_at","ends_at","orders","sales","status")})
        for item in group["items"]:
            # Brand identity is part of this key because brands can use the same SKU code.
            key=(group["brand"],item["sku"])
            amounts=record["items"].setdefault(key,{"brand":key[0],"sku":key[1],"name":item["name"],
                "groups":0,"orders":0,"qty":0,"refunded_qty":0,"gift_qty":0,"sales":0,"missing_retail":0})
            amounts["groups"]+=1
            for field in ("orders","qty","refunded_qty","gift_qty","sales","missing_retail"):
                amounts[field]+=item[field]
    for row in clients.values():
        row["items"]=sorted(row["items"].values(),key=lambda item:(-item["sales"],item["brand"],item["sku"]))
    return sorted(clients.values(),key=lambda row:(-row["sales"],row["client"]))


def stocks(db, sku=None):
    stock_filter = "WHERE s.sku=?" if sku is not None else ""
    params = (sku,) if sku is not None else ()
    all_rows=rows(db,f"""SELECT s.*,COALESCE((SELECT name FROM tr_items i WHERE i.sku=s.sku
        AND i.warehouse=s.warehouse AND i.owner=s.owner ORDER BY i.rowid LIMIT 1),s.sku) AS name
        FROM tr_stock s {stock_filter} ORDER BY s.sku,s.warehouse,s.owner""", params)
    for row in all_rows:
        row["available"]=None if row["on_hand"] is None else row["on_hand"]-row["reserved"]
    return all_rows


def settlement(db,side):
    is_ar=side=="ar"
    if not is_ar and side!="ap":
        raise ValueError("结算方向无效")
    party="client" if is_ar else "brand"
    total="ar_cents" if is_ar else "ap_cents"
    paid="received_cents" if is_ar else "paid_cents"
    return rows(db,f"""SELECT {party} AS party,COUNT(DISTINCT group_code) AS groups,
        SUM({total}) AS total,SUM({paid}) AS paid,SUM({total}-{paid}) AS balance FROM tr_lines
        GROUP BY {party} ORDER BY balance DESC,{party}""")


def overview(db):
    stat=dict(db.execute("""SELECT COALESCE(SUM(net_sales_cents),0) AS net_sales,
        COALESCE(SUM(ar_cents-received_cents),0) AS receivable,COALESCE(SUM(ap_cents-paid_cents),0) AS payable,
        COALESCE(SUM(CASE WHEN rank>=0 AND retail_total_cents IS NULL THEN 1 ELSE 0 END),0) AS missing_retail
        FROM tr_lines""").fetchone())
    stat["order_count"]=db.execute("""SELECT COUNT(*) FROM (SELECT DISTINCT o.group_code,o.order_no FROM tr_orders o
        JOIN tr_promo_orders p ON p.order_id=o.id WHERE o.rank>=0 AND p.role='sale')""").fetchone()[0]
    start=(today()-dt.timedelta(days=29)).isoformat()
    sales={r["date"]:r["sales"] for r in db.execute("""SELECT date,SUM(amount) AS sales FROM (
            SELECT ordered_on AS date,COALESCE(retail_total_cents,qty*retail_cents) AS amount FROM tr_orders WHERE rank>=0 AND ordered_on>=?
            UNION ALL SELECT occurred_on,-retail_amount FROM tr_refunds WHERE occurred_on>=?) GROUP BY date""",(start,start))}
    stat["trend"]=[{"date":(today()-dt.timedelta(days=i)).isoformat(),
                   "sales":sales.get((today()-dt.timedelta(days=i)).isoformat()) or 0} for i in reversed(range(30))]
    stat["groups"]=[{k:g[k] for k in ("code","name","client","sales","orders","status","missing_retail")} for g in group_summary(db)]
    return stat


def api(db,method,path,data,query):
    if method=="GET":
        if path=="/claims":
            if "offset" in query:
                history = query.get("history") == "1"
                page = fulfillment.pending_page(db, integer(query["offset"], "起始位置"), history)
                state = "IS NOT NULL" if history else "IS NULL"
                page["total"] = db.execute(f"SELECT COUNT(*) FROM tr_claims WHERE assigned_group {state}").fetchone()[0]
                return page
            return {"rows":fulfillment.pending(db,query.get("history")=="1")}
        if path=="/quotas":
            return {"rows":fulfillment.limits(db)}
        if path=="/dispatch-reversals":
            return {"rows":rows(db,"SELECT * FROM tr_dispatch_errors ORDER BY occurred_on DESC,order_id")}
        if path=="/rules":
            return {"rows":promotions.rules(db,query.get("group_code"),query.get("sku"))}
        if path=="/order-mechanisms":
            return promotions.evaluate(db,query.get("order_id"))
        if path=="/overview":
            return overview(db)
        if path=="/orders":
            if query.get("board") == "1":
                return work_board(db)
            if "snapshot" in query:
                return order_snapshot(db, query)
            limit = integer(query.get("limit",50),"每页行数",1,200)
            offset = integer(query.get("offset",0),"偏移量")
            page = list_orders(db,query,limit+1,offset)
            return {"rows":page[:limit],"next_offset":offset+limit if len(page)>limit else None}
        if path=="/groups":
            return {"rows":groups(db)}
        if path=="/client-performance":
            return {"rows":client_performance(db)}
        if path=="/stock":
            return {"rows":stocks(db, query.get("sku") or None)}
        if path=="/moves":
            return {"rows":rows(db,"SELECT * FROM tr_stock_moves ORDER BY id DESC")}
        if path=="/settlements":
            return {"rows":settlement(db,query.get("side","ar"))}
        if path=="/refunds":
            order_id = query.get("order_id")
            where = " WHERE r.order_id=?" if order_id is not None else ""
            args = [integer(order_id,"订单行号",1)] if where else []
            return {"rows":rows(db,"""SELECT r.*,o.order_no,o.line_no,o.sku FROM tr_refunds r JOIN tr_orders o
                ON o.id=r.order_id""" + where + " ORDER BY r.occurred_on DESC,r.id DESC",args)}
        if path=="/payments":
            return {"rows":rows(db,"""SELECT v.ref,v.side,v.party,v.paid_on,p.amount,p.order_id,o.order_no,o.line_no
                FROM tr_vouchers v JOIN tr_payments p ON v.ref=p.voucher JOIN tr_orders o ON o.id=p.order_id
                ORDER BY v.paid_on DESC,v.ref,p.order_id""")}
    if method=="POST":
        handlers={"/claims":fulfillment.claim,"/quotas":fulfillment.set_limit,"/dispatch-reversals":fulfillment.reverse_dispatch,
                  "/rules":promotions.publish,"/window":promotions.update_window,"/gifts":promotions.fulfil,
                  "/order-time":promotions.complete_time,"/groups":create_group,"/orders":enter_order,"/stock":sync_stock,
                  "/refunds":enter_refund,"/payments":enter_payment,"/retail-price":complete_retail}
        if path in handlers:
            return handlers[path](db,data)
        if path=="/items":
            code=text_field(data,"group_code","团号")
            group=dictionary(db.execute("SELECT brand FROM tr_groups WHERE code=?",(code,)).fetchone(),"团号不存在")
            return group_item(db,data,code,group["brand"])
        if path=="/status":
            order_id=integer(data.get("order_id"),"订单行号",1)
            order=dictionary(db.execute("SELECT * FROM tr_orders WHERE id=?",(order_id,)).fetchone(),"订单不存在")
            status=data.get("status")
            effective_on=date_value(data.get("occurred_on",today().isoformat()),"状态日期")
            return {"updated":update_status(db, order, status, effective_on)}
    raise ValueError("分销接口或请求方式不存在")


def seed(db):
    if db.execute("SELECT 1 FROM tr_groups LIMIT 1").fetchone():
        return
    def day(offset):
        return (today()+dt.timedelta(days=offset)).isoformat()
    samples=[
       ("GR-001","冷萃茶周末团","青禾优选","岚山茶事","TEA-001","冷萃茉莉茶",9900,7000,5000,12,3),
       ("GR-002","早餐谷物尝新团","拾光生活社","原野食品","OAT-001","原味燕麦脆",4990,3650,2800,9,-1),
       ("GR-003","手冲咖啡分享团","松间好物","泊岸咖啡","COF-001","挂耳咖啡",6900,5100,3950,7,4),
       ("GR-004","冬日护理专场","青禾优选","素植研社","SKN-001","山茶护手霜",5900,4300,3200,4,6)]
    for idx,(code,name,client,brand,sku,item,retail,supply,cost,ago,end) in enumerate(samples):
        wh="自有仓" if idx==2 else "品牌代发仓"
        owner="本公司" if idx==2 else brand
        create_group(db,{"code":code,"name":name,"client":client,"brand":brand,"starts_on":day(-ago),
            "ends_on":day(end),"mechanism":["开团价 99 元/盒，含 10 袋。两盒包邮。","开团价 49.9 元/袋，三袋包邮。","每盒 10 包，满两盒包邮。","单支开团价 59 元，两支免运费。"][idx],
            "items":[{"sku":sku,"name":item,"retail_cents":retail,"supply_cents":supply,"cost_cents":cost,"warehouse":wh,
                      "kind":"自有" if idx==2 else "代发"}]})
        promotions.publish(db,{"group_code":code,"sku":sku,"effective_at":day(-ago)+"T00:00",
            "rules":{"free_ship_qty":[2,3,2,2][idx],"shipping_payer":"品牌"}})
        sync_stock(db,{"sku":sku,"warehouse":wh,"owner":owner,"occurred_on":day(-ago),"quantity":[320,48,500,19][idx],"ref":"DEMO-INIT-"+sku})
        for i in range(ago+min(end,0)+1):
            qty=[4,8,6,11,5,9,7][(i+idx)%7]
            num=f"DX-{idx+1}{1000+i}"
            order=enter_order(db,{"source_id":num+"-1","order_no":num,"line_no":"1","group_code":code,"sku":sku,
                            "ordered_on":day(i-ago),"ordered_at":day(i-ago)+"T10:30","qty":qty,"retail_cents":retail,"status":"已发货"})
            if i==0:
                enter_refund(db,{"source_id":"TH-"+num,"order_id":order["id"],"occurred_on":day(i-ago+1),"qty":1,
                                 "note":"客户退回一件","restock":1 if idx==2 else 0})
            if i%3==1:
                for side,price in (("ar",supply),("ap",cost)):
                    enter_payment(db,{"side":side,"ref":side.upper()+"-"+num,"paid_on":day(i-ago),"order_id":order["id"],"amount":qty*price})
