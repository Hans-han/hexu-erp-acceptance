"""Review imported Qianchuan observations without rewriting source or ledger."""
from datetime import datetime

import ads
import finance_control
import qianchuan_import


def init(db):
    qianchuan_import.init(db)
    db.execute("""CREATE TABLE IF NOT EXISTS qianchuan_corrections (
        day TEXT NOT NULL, advertiser_id TEXT NOT NULL,
        version INTEGER NOT NULL CHECK(version>0),
        before_cents INTEGER NOT NULL CHECK(before_cents>=0),
        after_cents INTEGER NOT NULL CHECK(after_cents>=0 AND after_cents!=before_cents),
        reason TEXT NOT NULL, actor TEXT NOT NULL, changed_at TEXT NOT NULL,
        PRIMARY KEY(day,advertiser_id,version),
        FOREIGN KEY(day,advertiser_id) REFERENCES qianchuan_daily(day,advertiser_id)
    )""")


def _has_source(db):
    return bool(db.execute("""SELECT 1 FROM sqlite_master
        WHERE type='table' AND name='qianchuan_daily'""").fetchone())


def read(db, day=None, demo=False):
    if day is None:
        if demo:
            day = db.execute("""SELECT MAX(s.date) FROM ad_spend s JOIN ad_accounts a
                ON a.account_id=s.account_id WHERE a.product='巨量千川'""").fetchone()[0]
        elif _has_source(db):
            day = db.execute("SELECT MAX(day) FROM qianchuan_daily").fetchone()[0]
        day = day or (ads.today()-ads.DAY).isoformat()
    ads.asday(day)
    if demo:
        rows = [dict(day=day, advertiser_id=key, customer=client, cost_cents=amount,
                     ledger_cents=amount, difference_cents=0)
                for key, client, amount in db.execute("""SELECT a.account_id,a.client,s.spend
                FROM ad_spend s JOIN ad_accounts a ON a.account_id=s.account_id
                WHERE s.date=? AND a.product='巨量千川' ORDER BY a.client,a.account_id""", (day,))]
    else:
        rows = qianchuan_import.list_daily(db, day)
    by_id = {}
    for row in rows:
        row.update(version=0, effective_cents=row['cost_cents'], history=[])
        by_id[row['advertiser_id']] = row
    if not demo and rows:
        for key, version, before, after, reason, actor, stamp in db.execute("""
            SELECT advertiser_id,version,before_cents,after_cents,reason,actor,changed_at
            FROM qianchuan_corrections WHERE day=? ORDER BY advertiser_id,version DESC""", (day,)):
            row = by_id[key]
            if not row['history']:
                ledger = row['ledger_cents']
                row.update(version=version, effective_cents=after,
                           difference_cents=None if ledger is None else after-ledger)
            row['history'].append(dict(version=version, before_cents=before, after_cents=after,
                                       reason=reason, actor=actor, time=stamp))
    return dict(day=day, rows=rows)


def correct(db, data):
    """Caller authenticates the operator and holds BEGIN IMMEDIATE through audit."""
    if not db.in_transaction:
        raise RuntimeError("更正操作需要写事务")
    day = ads.asday(data.get('day')).isoformat()
    key = data.get('advertiser_id')
    reason = ads.required(data, 'reason', '更正原因')
    actor = ads.required(data, '_actor', '经办人')
    amount = ads.cents(data.get('cost_cents'), '更正金额')
    expected = ads.expected_version(data)
    if expected is None:
        raise ValueError("缺少预期版本，请刷新后再试")
    finance_control.ensure_open_day(db, day)
    client = qianchuan_import.validate_mapping(db, key, day)
    if not _has_source(db):
        raise ValueError("尚未同步千川日耗")
    source = db.execute("""SELECT customer,cost_cents FROM qianchuan_daily
        WHERE day=? AND advertiser_id=?""", (day,key)).fetchone()
    if not source or source[0]!=client:
        raise ValueError("未找到该日原始数据或客户映射已变化，请核实")
    last = db.execute("""SELECT version,after_cents FROM qianchuan_corrections
        WHERE day=? AND advertiser_id=? ORDER BY version DESC LIMIT 1""", (day,key)).fetchone()
    version, before = last or (0, source[1])
    if version!=expected:
        raise ValueError("千川日耗版本已变化，请刷新后重新核对")
    if before==amount:
        raise ValueError("更正金额与当前金额相同")
    stamp = datetime.now(ads.SHANGHAI).isoformat(timespec="seconds")
    db.execute("""INSERT INTO qianchuan_corrections
        (day,advertiser_id,version,before_cents,after_cents,reason,actor,changed_at)
        VALUES(?,?,?,?,?,?,?,?)""",
        (day,key,version+1,before,amount,reason,actor,stamp))
    change = dict(version=version+1, before_cents=before, after_cents=amount,
                  reason=reason, actor=actor, time=stamp)
    return dict(ok=True, version=version+1, before_cents=before, after_cents=amount, change=change)
