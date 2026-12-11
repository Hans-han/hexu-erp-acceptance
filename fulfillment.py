"""Group assignment, sales limits and correction of erroneous dispatches."""
import datetime as dt
import json


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS tr_claims(
        source_id TEXT PRIMARY KEY, tenant TEXT NOT NULL, shop TEXT NOT NULL,
        source_order TEXT NOT NULL, line_no TEXT NOT NULL, payload TEXT NOT NULL,
        allowed_groups TEXT NOT NULL, modified TEXT NOT NULL,
        assigned_group TEXT, actor TEXT, assigned_at TEXT);
    CREATE INDEX IF NOT EXISTS tr_claim_order ON tr_claims(tenant,source_order);
    CREATE INDEX IF NOT EXISTS tr_claims_pending_page ON tr_claims(modified,source_id)
        WHERE assigned_group IS NULL;
    CREATE TABLE IF NOT EXISTS tr_limits(
        group_code TEXT NOT NULL, sku TEXT NOT NULL, capacity INTEGER NOT NULL CHECK(capacity>=0),
        PRIMARY KEY(group_code,sku), FOREIGN KEY(group_code,sku) REFERENCES tr_items(group_code,sku));
    CREATE TABLE IF NOT EXISTS tr_dispatch_errors(
        order_id INTEGER PRIMARY KEY REFERENCES tr_orders(id), ref TEXT NOT NULL UNIQUE,
        occurred_on TEXT NOT NULL, reason TEXT NOT NULL, actor TEXT NOT NULL);
    """)


def candidates(db, row, allowed):
    return [r[0] for r in db.execute("""SELECT i.group_code FROM tr_items i JOIN tr_groups g ON g.code=i.group_code
        WHERE i.sku=? AND i.warehouse=? AND ? BETWEEN g.starts_on AND g.ends_on ORDER BY i.group_code""",
        (row["sku"],row["warehouse"],row["ordered_on"])) if r[0] in allowed]


def stage_line(db, row):
    """Return a routable row or persist a pending one inside the import transaction."""
    prior = db.execute("SELECT * FROM tr_claims WHERE source_id=?", (row["source_id"],)).fetchone()
    if row["group_code"] and not prior:
        return row
    payload = json.dumps(row, ensure_ascii=False, sort_keys=True)
    if prior and row["_modified"] < prior["modified"]:
        return None
    if prior and prior["assigned_group"]:
        if row["group_code"] and row["group_code"] != prior["assigned_group"]:
            raise ValueError("来源团号与人工认领冲突")
        db.execute("UPDATE tr_claims SET modified=? WHERE source_id=?", (row["_modified"],row["source_id"]))
        return dict(row, group_code=prior["assigned_group"])
    if not prior and not row["group_code"]:
        posted = db.execute("SELECT group_code FROM tr_orders WHERE source_id=?", (row["source_id"],)).fetchone()
        if posted:
            return dict(row, group_code=posted[0])
    db.execute("""INSERT INTO tr_claims(source_id,tenant,shop,source_order,line_no,payload,allowed_groups,modified)
        VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(source_id) DO UPDATE SET payload=excluded.payload,
        allowed_groups=excluded.allowed_groups,modified=excluded.modified""",
        (row["source_id"],row["_tenant"],row["_shop"],row["_source_order"],row["line_no"],
         payload,json.dumps(row["_groups"]),row["_modified"]))
    if row["group_code"]:
        db.execute("UPDATE tr_claims SET assigned_group=?,actor='平台映射',assigned_at=CURRENT_TIMESTAMP WHERE source_id=?",
                   (row["group_code"],row["source_id"]))
        return row
    return None


def claim_records(db, entries):
    records = []
    allowed = []
    bindings = []
    for index, entry in enumerate(entries):
        row = json.loads(entry["payload"])
        allowed.append(set(json.loads(entry["allowed_groups"])))
        bindings.extend((index, row["sku"], row["warehouse"], row["ordered_on"]))
        records.append({**{k:entry[k] for k in ("source_id","shop","assigned_group","actor","assigned_at")},
                        **{k:row[k] for k in ("order_no","line_no","sku","qty","ordered_on","warehouse")},
                        "candidates":[]})
    if records:
        values = ",".join(["(?,?,?,?)"] * len(records))
        matches = db.execute(f"""WITH page(n,sku,warehouse,day) AS (VALUES {values})
            SELECT p.n,i.group_code FROM page p CROSS JOIN tr_items i ON i.sku=p.sku AND i.warehouse=p.warehouse
            JOIN tr_groups g ON g.code=i.group_code WHERE p.day BETWEEN g.starts_on AND g.ends_on
            ORDER BY p.n,i.group_code""", bindings)
        for index, group in matches:
            if group in allowed[index]:
                records[index]["candidates"].append(group)
    return records


def pending(db, history=False):
    state = "IS NOT NULL" if history else "IS NULL"
    cursor = db.execute(f"SELECT * FROM tr_claims WHERE assigned_group {state} ORDER BY modified,source_id")
    records = []
    while batch := cursor.fetchmany(100):
        records.extend(claim_records(db, batch))
    return records


def pending_page(db, offset, history=False):
    state="IS NOT NULL" if history else "IS NULL"
    entries = db.execute(f"""SELECT * FROM tr_claims WHERE assigned_group {state}
        ORDER BY modified,source_id LIMIT 51 OFFSET ?""", (offset,)).fetchall()
    return {"rows": claim_records(db, entries[:50]),
            "next_offset": offset + 50 if len(entries) > 50 else None}


def claim(db,data):
    import trade
    group=trade.text_field(data,"group_code","团号")
    entry=trade.dictionary(db.execute("SELECT * FROM tr_claims WHERE source_id=?",(data.get("source_id"),)).fetchone(),"待认领行不存在")
    if entry["assigned_group"]:
        if entry["assigned_group"]!=group:
            raise ValueError("该订单行已归入另一团")
        return {"duplicate":True}
    row=json.loads(entry["payload"])
    if group not in candidates(db,row,json.loads(entry["allowed_groups"])):
        raise ValueError("团号与店铺、日期、SKU 或仓库不匹配")
    result=trade.enter_order(db,dict(row,group_code=group))
    db.execute("UPDATE tr_claims SET assigned_group=?,actor=?,assigned_at=CURRENT_TIMESTAMP WHERE source_id=?",
               (group,data["_actor"],entry["source_id"]))
    return result


def used(db,group,sku):
    return db.execute("""SELECT COALESCE(SUM(o.qty-COALESCE((SELECT SUM(r.restock) FROM tr_refunds r
        WHERE r.order_id=o.id),0)),0) FROM tr_orders o WHERE o.group_code=? AND o.sku=? AND o.rank>=0
        AND NOT EXISTS (SELECT 1 FROM tr_dispatch_errors e WHERE e.order_id=o.id)""",(group,sku)).fetchone()[0]


def check_capacity(db, group, sku, remaining, start, end):
    """At every date in the proposed window compare concurrent allocations to the stock snapshot."""
    import trade
    if remaining <= 0:
        return
    item = trade.get_item(db, group, sku)
    stock = trade.stock_level(db, sku, item["warehouse"], item["owner"])
    if stock["on_hand"] is None:
        return
    peers = db.execute("""SELECT l.group_code,l.capacity,g.starts_on,g.ends_on
        FROM tr_limits l JOIN tr_items i USING(group_code,sku) JOIN tr_groups g ON g.code=l.group_code
        WHERE i.sku=? AND i.warehouse=? AND i.owner=? AND i.group_code<>?
        AND g.starts_on<=? AND g.ends_on>=?""", (sku, item["warehouse"], item["owner"], group, end, start))
    changes = {dt.date.fromisoformat(start).toordinal(): 0}
    for peer in peers:
        quantity = max(0, peer["capacity"] - used(db, peer["group_code"], sku))
        first = dt.date.fromisoformat(max(start, peer["starts_on"])).toordinal()
        until = dt.date.fromisoformat(min(end, peer["ends_on"])).toordinal() + 1
        changes[first] = changes.get(first, 0) + quantity
        changes[until] = changes.get(until, 0) - quantity
    allocated = remaining
    for day in sorted(changes):
        allocated += changes[day]
        if allocated > stock["on_hand"] - stock["reserved"]:
            raise ValueError("重叠团期的未用配额合计超过当前仓可供量")


def set_limit(db,data):
    import trade
    group=trade.text_field(data,"group_code","团号")
    sku=trade.text_field(data,"sku","SKU")
    trade.get_item(db,group,sku)
    cap=trade.integer(data.get("capacity"),"配额",0)
    consumed=used(db,group,sku)
    if cap<consumed:
        raise ValueError("配额小于本团已用件数")
    window = db.execute("SELECT starts_on,ends_on FROM tr_groups WHERE code=?", (group,)).fetchone()
    check_capacity(db, group, sku, cap - consumed, window["starts_on"], window["ends_on"])
    db.execute("""INSERT INTO tr_limits VALUES(?,?,?) ON CONFLICT(group_code,sku)
        DO UPDATE SET capacity=excluded.capacity""",(group,sku,cap))
    return {"ok":True}


def limits(db):
    return [dict(r,remaining=r["capacity"]-used(db,r["group_code"],r["sku"])) for r in db.execute(
        "SELECT * FROM tr_limits ORDER BY group_code,sku")]


def reserve(db,order):
    cap=db.execute("SELECT capacity FROM tr_limits WHERE group_code=? AND sku=?",(order["group_code"],order["sku"])).fetchone()
    if cap and used(db,order["group_code"],order["sku"])+order["qty"]>cap[0]:
        raise ValueError("本团 SKU 可接单配额不足")


def reverse_dispatch(db,data):
    import trade
    oid=trade.integer(data.get("order_id"),"行号",1)
    ref=trade.text_field(data,"ref","撤销编号",100)
    reason=trade.text_field(data,"reason","未实际出库的原因")
    day=trade.date_value(data.get("occurred_on"),"撤销日期")
    old=db.execute("SELECT ref,occurred_on,reason FROM tr_dispatch_errors WHERE order_id=?",(oid,)).fetchone()
    if old:
        if tuple(old)!=(ref,day,reason):
            raise ValueError("该行已有其他撤销记录")
        return {"duplicate":True}
    order=trade.order_line(db, oid)
    if order["rank"]!=1 or not data.get("confirmed_unshipped") is True:
        raise ValueError("仅误标已发货且确认从未实际出库的单据可撤销")
    if db.execute("SELECT 1 FROM tr_payments WHERE order_id=? UNION ALL SELECT 1 FROM tr_refunds WHERE order_id=?",(oid,oid)).fetchone():
        raise ValueError("已有核销或售后，请先由财务核对")
    move=db.execute("SELECT occurred_on,id FROM tr_stock_moves WHERE ref=?",("ship:"+order["source_id"],)).fetchone()
    last=db.execute("SELECT MAX(occurred_on) FROM tr_recognition WHERE order_id=?",(oid,)).fetchone()[0]
    if day<max(order["ordered_on"],last or "",move[0] if move else ""):
        raise ValueError("撤销日期早于原过账日期")
    # Apply a dated credit, keeping the original document and past statements available.
    if db.execute("SELECT 1 FROM tr_refunds WHERE source_id=?",("VOID-"+ref,)).fetchone():
        raise ValueError("撤销编号与已有售后编号冲突")
    result=trade.enter_refund(db,{"source_id":"VOID-"+ref,"order_id":oid,"occurred_on":day,"qty":order["qty"],
                                  "restock":0,"note":"误记出库撤销："+reason})
    if move:
        latest=db.execute("""SELECT MAX(id) FROM tr_stock_moves WHERE sku=? AND warehouse=? AND owner=?
            AND reason='实盘调整'""",(order["sku"],order["warehouse"],order["owner"])).fetchone()[0]
        if latest and latest>move["id"]:
            raise ValueError("原出库后有同日或更新盘点，请核对实物后调整")
        stock=trade.stock_level(db,order["sku"],order["warehouse"],order["owner"])
        trade.stock_move(db,stock,order["qty"],day,"void:"+ref,"撤销误记出库 "+order["order_no"])
    db.execute("INSERT INTO tr_dispatch_errors VALUES(?,?,?,?,?)",(oid,ref,day,reason,data["_actor"]))
    return result
