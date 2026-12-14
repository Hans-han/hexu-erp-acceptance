"""Customer advertising credit limits. Amounts are integer fen, dates are Beijing days."""
from collections import defaultdict
from datetime import datetime

import ads
import finance_control


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS ad_credit_limits (
        client TEXT NOT NULL REFERENCES ad_clients(client),
        version INTEGER NOT NULL CHECK(version>0),
        effective_on TEXT NOT NULL,
        limit_cents INTEGER NOT NULL CHECK(limit_cents>=0),
        reason TEXT NOT NULL, actor TEXT NOT NULL, recorded_at TEXT NOT NULL,
        PRIMARY KEY(client,version))""")
    db.execute("""CREATE INDEX IF NOT EXISTS ix_ad_credit_dates
                  ON ad_credit_limits(client,effective_on,version)""")
    db.execute("CREATE INDEX IF NOT EXISTS ix_ad_advance_client ON ad_advances(client,date)")


def validate(db, data):
    """Used at submission and again inside the approval transaction."""
    client = ads.required(data, 'client', '客户')
    ads.ensure_client(db, client)
    day = ads.asday(data.get('effective_on')).isoformat()
    limit = ads.cents(data.get('limit_cents'), '授信额度')
    reason = ads.required(data, 'reason', '授信依据')
    actor = ads.required(data, '_actor', '经办人')
    expected = ads.expected_version(data)
    if expected is None:
        raise ValueError('缺少授信预期版本，请刷新后再试')
    latest = db.execute('SELECT COALESCE(MAX(version),0) FROM ad_credit_limits WHERE client=?',
                        (client,)).fetchone()[0]
    duplicate = expected < latest
    if duplicate:
        prior = db.execute("""SELECT effective_on,limit_cents,reason,actor FROM ad_credit_limits
                              WHERE client=? AND version=?""", (client, expected + 1)).fetchone()
        if not prior or tuple(prior) != (day, limit, reason, actor):
            raise ValueError('授信版本已变化，请刷新并核对最新额度')
    elif expected != latest:
        raise ValueError('授信版本已变化，请刷新并核对最新额度')
    else:
        finance_control.ensure_open_day(db, day)
    return dict(client=client, version=expected+1, effective_on=day, limit_cents=limit,
                reason=reason, actor=actor, duplicate=duplicate)


def save(db, data):
    entry = validate(db, data)
    if not entry['duplicate']:
        entry['recorded_at'] = datetime.now(ads.SHANGHAI).isoformat(timespec='seconds')
        # A concurrent registration cannot overwrite the credit seen by this operator.
        created = db.execute("""INSERT INTO ad_credit_limits
            (client,version,effective_on,limit_cents,reason,actor,recorded_at)
            VALUES(:client,:version,:effective_on,:limit_cents,:reason,:actor,:recorded_at)
            ON CONFLICT(client,version) DO NOTHING""", entry)
        if not created.rowcount:
            raise ValueError('授信版本已变化，请刷新并核对最新额度')
    return dict(ok=True, version=entry['version'], duplicate=entry['duplicate'])


def check_advance(db, client, since):
    """Called after a new insert under its write lock. Check every affected daily close."""
    # Standalone ads.init() and previously created training stores may have no credit setup.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ad_credit_limits'").fetchone():
        return
    limits = dict(db.execute("""SELECT effective_on,limit_cents FROM ad_credit_limits
                                WHERE client=? ORDER BY effective_on,version""", (client,)))
    if not limits:
        return
    # Due dates never release credit. Include actual repayments, deposit applications
    # and dated reversals. No calendar expansion or lookahead to unposted receipts.
    changes = defaultdict(int)
    for day, delta in db.execute("""
            SELECT date,amount FROM ad_advances WHERE client=?
            UNION ALL
            SELECT p.date,-p.amount FROM effective_repayments p
            JOIN ad_advances a ON a.ref=p.advance_ref WHERE a.client=?""", (client, client)):
        changes[day] += delta
    used, cap = 0, None
    for day in sorted(limits.keys() | changes.keys()):
        cap = limits.get(day, cap)
        used += changes.get(day, 0)
        if day >= since and cap is not None and used > cap:
            raise ValueError(f'新增垫款会使 {day} 的未收本金超过客户授信额度 {cap//100}.{cap%100:02d} 元，请核对垫款和回款日期')


def overview(db, cutoff):
    day = cutoff.isoformat()
    history, open_loans = defaultdict(list), defaultdict(list)
    for item in db.execute('SELECT * FROM ad_credit_limits ORDER BY client,version DESC'):
        history[item['client']].append(dict(item))
    for loan in ads.advances(db, cutoff)['rows']:
        if loan['remaining']:
            open_loans[loan['client']].append({k: loan[k] for k in (
                'ref', 'date', 'account_id', 'owner', 'due', 'amount', 'paid', 'remaining', 'overdue')})
    rows = []
    for client, in db.execute('SELECT client FROM ad_clients ORDER BY client'):
        versions, loans = history[client], open_loans[client]
        # Latest registration protects edits. Effective version governs the selected date.
        active = max((row for row in versions if row['effective_on'] <= day),
                     key=lambda r: (r['effective_on'], r['version']), default={})
        cap = active.get('limit_cents')
        used = sum(loan['remaining'] for loan in loans)
        overdue = [loan for loan in loans if loan['overdue']]
        rows.append(dict(client=client, version=versions[0]['version'] if versions else 0,
                         current_version=active.get('version'), effective_on=active.get('effective_on'),
                         limit_cents=cap, used_cents=used,
                         available_cents=None if cap is None else max(0, cap-used),
                         over_limit_cents=None if cap is None else max(0, used-cap),
                         overdue_cents=sum(loan['remaining'] for loan in overdue),
                         overdue_count=len(overdue), history=versions, advances=loans))
    return dict(date=day, rows=rows)


def api(db, method, data, query, who):
    if who['role'] not in ('admin', 'finance'):
        raise ValueError('仅管理员和财务可访问客户授信')
    if method == 'GET':
        return overview(db, ads.asday(query['date']) if 'date' in query else ads.today())
    if method == 'POST':
        return save(db, dict(data, _actor=who['name']))
    raise ValueError('授信接口请求方式无效')
