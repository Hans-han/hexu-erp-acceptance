"""Read-only customer surface. Never trust a browser-supplied party or report ID."""
import base64
from datetime import date

import ads
import jobs
import trade


def init(db):
    # Legacy trading and advertising records use an exact customer name as their key.
    # Keep a single immutable mapping for existing records and subsequent ingestion.
    db.executescript("""
        CREATE TABLE IF NOT EXISTS portal_clients(
            id INTEGER PRIMARY KEY, client TEXT NOT NULL UNIQUE);
        CREATE TABLE IF NOT EXISTS portal_users(
            user_id INTEGER PRIMARY KEY REFERENCES erp_users(id),
            client_id INTEGER NOT NULL REFERENCES portal_clients(id));
        INSERT OR IGNORE INTO portal_clients(client)
            SELECT client FROM tr_groups UNION SELECT client FROM ad_clients;
        CREATE TRIGGER IF NOT EXISTS portal_trade_client AFTER INSERT ON tr_groups BEGIN
            INSERT INTO portal_clients(client) VALUES(NEW.client) ON CONFLICT(client) DO NOTHING;
        END;
        CREATE TRIGGER IF NOT EXISTS portal_ads_client AFTER INSERT ON ad_clients BEGIN
            INSERT INTO portal_clients(client) VALUES(NEW.client) ON CONFLICT(client) DO NOTHING;
        END;
        CREATE TRIGGER IF NOT EXISTS portal_block_promotion BEFORE UPDATE OF role ON erp_users
            WHEN NEW.role!='viewer' AND EXISTS(SELECT 1 FROM portal_users WHERE user_id=OLD.id)
            BEGIN SELECT RAISE(ABORT,'客户账号不可授予内部岗位'); END;
        CREATE TRIGGER IF NOT EXISTS portal_fixed_binding BEFORE UPDATE ON portal_users
            BEGIN SELECT RAISE(ABORT,'客户账号不可转让'); END;
        CREATE TRIGGER IF NOT EXISTS portal_fixed_identity BEFORE UPDATE ON portal_clients
            BEGIN SELECT RAISE(ABORT,'客户标识不可转让'); END;
    """)


def clients(db):
    return [dict(r) for r in db.execute("SELECT id,client FROM portal_clients ORDER BY client")]


def bind(db, username, client, admin_id):
    """Called inside admin create-account transaction, before credentials become usable."""
    client_id = trade.integer(client, "客户编号", 1)
    customer = db.execute("SELECT client FROM portal_clients WHERE id=?", (client_id,)).fetchone()
    if not customer:
        raise ValueError("须选择已有客户")
    target = db.execute("SELECT id FROM erp_users WHERE name=? AND role='viewer'", (username,)).fetchone()
    if not target:
        raise ValueError("请选择新建的客户账号")
    db.execute("INSERT INTO portal_users(user_id,client_id) VALUES(?,?)", (target[0], client_id))
    db.execute("INSERT INTO erp_audit(user_id,action,created_at) VALUES(?,?,CURRENT_TIMESTAMP)",
               (admin_id, f"绑定客户账号 {username} 至 #{client_id} {customer[0]}"))


def read(db, user_id, query):
    if set(query) - {"start", "end", "offset", "download"}:
        raise ValueError("客户门户只接受日期、分页与账单下载选项")
    bound = db.execute("""SELECT c.id,c.client FROM portal_users p
        JOIN portal_clients c ON c.id=p.client_id WHERE p.user_id=?""", (user_id,)).fetchone()
    if not bound:
        raise ValueError("未绑定客户")
    client = bound["client"]
    today = trade.today()
    end = date.fromisoformat(query.get("end", today.isoformat()))
    start = date.fromisoformat(query.get("start", end.replace(day=1).isoformat()))
    if not start <= end <= today or (end-start).days > 365 or start.year < 1900:
        raise ValueError("请选择截至今天、跨度不超过 366 天的有效日期")
    offset = trade.integer(query.get("offset", 0), "偏移量")
    if query.get("download", "0") not in ("0", "1"):
        raise ValueError("无效的下载选项")
    if query.get("download") == "1":
        payload, count = jobs.party_statement(db, "customer", client, start.isoformat(), end.isoformat())
        return {"filename": f"statement-{bound['id']}-{start}-{end}.xlsx",
                "content": base64.b64encode(payload).decode("ascii"), "count": count}

    # Explicit projection deliberately excludes purchase costs, supplier and settlement internals.
    rows = [dict(row) for row in db.execute("""
        WITH wanted(id) AS (
            SELECT o.id FROM tr_orders o JOIN tr_groups g ON g.code=o.group_code
            WHERE g.client=? AND o.ordered_on BETWEEN ? AND ?
            ORDER BY o.ordered_on DESC,o.id DESC LIMIT 51 OFFSET ?
        ), scoped AS (""" + trade.SCOPED_LINES + """)
        SELECT ordered_on,order_no,line_no,sku,item_name,qty,refunded_qty,status,ar_cents,received_cents
        FROM scoped WHERE client=? ORDER BY ordered_on DESC,id DESC""",
        (client, start.isoformat(), end.isoformat(), offset, client))]
    deposit = db.execute("""SELECT COALESCE(SUM(d.amount + COALESCE((
        SELECT SUM(delta) FROM deposit_events e WHERE e.deposit_ref=d.ref AND e.day<=?
    ),0)),0) FROM customer_deposits d WHERE d.client=? AND d.received_on<=?""",
        (end.isoformat(), client, end.isoformat())).fetchone()[0]
    wallet = None
    if db.execute("SELECT 1 FROM ad_accounts WHERE client=? AND start_date<=?", (client, end.isoformat())).fetchone():
        # Use the shared allocator, never return raw wallet or other owners' amounts.
        summary = next(c for c in ads.report(db, end, end)["clients"] if c["client"] == client)
        wallet = {k: summary[k] for k in ("balance", "balance_date", "balance_fresh", "spend")}
    return {"client": client, "client_id": bound["id"], "start": start.isoformat(), "end": end.isoformat(),
            "rows": rows[:50], "next_offset": offset+50 if len(rows)>50 else None, "wallet": wallet,
            "unallocated_deposit": deposit}
