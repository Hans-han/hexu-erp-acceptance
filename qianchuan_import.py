"""Immutable MCP full-domain spend observations for reconciliation.

stat_cost does not establish policy eligibility or the scope of total spend.
Never create customers, change a ledger, or update confirmed rebates here.
"""
import re

import ads


def _valid_id(value):
    return (isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,18}", value)
            and int(value) < 2**63)


def mapped_ids(db, day):
    ads.asday(day)
    return [key for (key,) in db.execute("""
        SELECT account_id FROM ad_accounts
        WHERE product='巨量千川' AND start_date<=? ORDER BY account_id""", (day,))
        if _valid_id(key)]


def validate_mapping(db, advertiser_id, day):
    ads.asday(day)
    if not _valid_id(advertiser_id):
        raise ValueError("请提供千川投放账户的数字 ID 字符串")
    row = db.execute("""SELECT client FROM ad_accounts WHERE account_id=?
                      AND product='巨量千川' AND start_date<=?""", (advertiser_id, day)).fetchone()
    if not row:
        raise ValueError("未找到当日有效的巨量千川账户映射，请先核对客户、产品和启用日期")
    return row[0]


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS qianchuan_daily (
        day TEXT NOT NULL, advertiser_id TEXT NOT NULL REFERENCES ad_accounts(account_id),
        customer TEXT NOT NULL REFERENCES ad_clients(client),
        cost_cents INTEGER NOT NULL CHECK(cost_cents>=0),
        recorded_utc TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(day,advertiser_id))""")


def apply_daily(db, rows):
    """Stage one atomic batch. Totals include replays but count each account/day once."""
    if not isinstance(rows, list) or not rows:
        raise ValueError("未收到千川日耗记录，不能按零处理")
    # Reserve the writer before reading mappings, avoiding a stale WAL snapshot on upgrade.
    nested = db.in_transaction
    db.execute("SAVEPOINT qianchuan_stage" if nested else "BEGIN IMMEDIATE")
    try:
        init(db)
        inserted = 0
        costs = {}
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("千川日耗记录格式无效")
            key, day = row.get("advertiser_id"), row.get("day")
            amount = ads.cents(row.get("cost_cents"), "全域消耗")
            customer = validate_mapping(db, key, day)
            result = db.execute("""INSERT INTO qianchuan_daily(day,advertiser_id,customer,cost_cents)
                VALUES (?,?,?,?) ON CONFLICT(day,advertiser_id) DO NOTHING""",
                (day, key, customer, amount))
            if result.rowcount:
                inserted += 1
            else:
                existing = db.execute("""SELECT customer,cost_cents FROM qianchuan_daily
                    WHERE day=? AND advertiser_id=?""", (day, key)).fetchone()
                if tuple(existing) != (customer, amount):
                    raise ValueError(f"{day} 千川账户尾号 {key[-4:]} 的全域消耗或客户与暂存记录冲突，请人工复核")
            costs[key, day] = amount
        total = sum(costs.values())
        if total > 2**53 - 1:
            raise ValueError("全域消耗合计超出网页安全整数范围，请缩小查询范围")
        db.execute("RELEASE qianchuan_stage" if nested else "COMMIT")
    except BaseException:
        if nested and db.in_transaction:
            db.execute("ROLLBACK TO qianchuan_stage")
            db.execute("RELEASE qianchuan_stage")
        elif db.in_transaction:
            db.rollback()
        raise
    return dict(ok=True, inserted=inserted, duplicates=len(rows)-inserted,
                accounts=len({key for key, _ in costs}), cost_cents=total)


def list_daily(db, day):
    ads.asday(day)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='qianchuan_daily'").fetchone():
        return []
    rows = db.execute("""SELECT q.advertiser_id, q.day, q.cost_cents, q.customer,
            s.spend AS ledger_cents, q.cost_cents-s.spend AS difference_cents, q.recorded_utc
        FROM qianchuan_daily q LEFT JOIN ad_spend s
            ON s.account_id=q.advertiser_id AND s.date=q.day
        WHERE q.day=? ORDER BY q.customer,q.advertiser_id""", (day,))
    columns = [column[0] for column in rows.description]
    return [dict(zip(columns, row)) for row in rows]
