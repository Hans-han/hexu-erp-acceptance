"""Keep observations immutable. Only explicit, versioned reviews post to the ledger."""
from datetime import datetime

import ads
import finance_control
import qianchuan_import


def init(db):
    qianchuan_import.init(db)
    db.execute("""CREATE INDEX IF NOT EXISTS ix_qc_account_customer_day
                  ON qianchuan_daily(advertiser_id,customer,day)""")
    db.execute("""CREATE TABLE IF NOT EXISTS qianchuan_corrections (
        day TEXT NOT NULL, advertiser_id TEXT NOT NULL,
        version INTEGER NOT NULL CHECK(version>0),
        before_cents INTEGER NOT NULL CHECK(before_cents>=0),
        after_cents INTEGER NOT NULL CHECK(after_cents>=0 AND after_cents!=before_cents),
        reason TEXT NOT NULL, actor TEXT NOT NULL, changed_at TEXT NOT NULL,
        PRIMARY KEY(day,advertiser_id,version),
        FOREIGN KEY(day,advertiser_id) REFERENCES qianchuan_daily(day,advertiser_id)
    )""")

    db.execute("""CREATE TABLE IF NOT EXISTS qianchuan_postings (
        day TEXT NOT NULL, advertiser_id TEXT NOT NULL,
        version INTEGER NOT NULL CHECK(version>=0),
        ledger_version INTEGER NOT NULL CHECK(ledger_version>0),
        before_cents INTEGER, before_eligible_cents INTEGER,
        cost_cents INTEGER NOT NULL CHECK(cost_cents>=0),
        eligible_cents INTEGER NOT NULL CHECK(eligible_cents BETWEEN 0 AND cost_cents),
        reason TEXT NOT NULL, actor TEXT NOT NULL, posted_at TEXT NOT NULL,
        PRIMARY KEY(day,advertiser_id,version,ledger_version),
        FOREIGN KEY(day,advertiser_id) REFERENCES qianchuan_daily(day,advertiser_id)
    )""")


def _has_source(db):
    return bool(db.execute("""SELECT 1 FROM sqlite_master
        WHERE type='table' AND name='qianchuan_daily'""").fetchone())


# Use the same effective amount and approval rule for the review screen and close.
# A manual correction that happens to match the ledger still requires sign-off.
_OBSERVATIONS = """
    SELECT q.day,q.advertiser_id,q.customer,q.cost_cents,q.recorded_utc,
           s.spend AS ledger_cents,s.eligible AS eligible_cents,
           COALESCE(v.version,0) AS ledger_version,
           COALESCE(c.version,0) AS version,COALESCE(c.after_cents,q.cost_cents) AS effective_cents,
           COALESCE(c.after_cents,q.cost_cents)-s.spend AS difference_cents,
           s.spend IS NOT COALESCE(c.after_cents,q.cost_cents)
             OR (c.after_cents IS NOT NULL AND c.after_cents!=q.cost_cents AND p.version IS NULL)
             AS needs_review
    FROM qianchuan_daily q
    LEFT JOIN ad_spend s ON s.account_id=q.advertiser_id AND s.date=q.day
    LEFT JOIN ad_record_versions v ON v.kind='spend' AND v.record_key=q.advertiser_id AND v.date=q.day
    LEFT JOIN qianchuan_corrections c ON c.day=q.day AND c.advertiser_id=q.advertiser_id
        AND c.version=(SELECT MAX(cc.version) FROM qianchuan_corrections cc
                       WHERE cc.day=q.day AND cc.advertiser_id=q.advertiser_id)
    LEFT JOIN qianchuan_postings p ON p.day=q.day AND p.advertiser_id=q.advertiser_id
        AND p.version=c.version AND p.ledger_version=v.version
"""


def _observation_sql(db):
    # Standalone importers may only have staged observations. Keep reads read-only
    # while treating absent correction / sign-off tables as empty.
    tables = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('qianchuan_corrections','qianchuan_postings')")}
    missing = []
    if 'qianchuan_corrections' not in tables:
        missing.append("""qianchuan_corrections(day,advertiser_id,version,after_cents)
                          AS (SELECT NULL,NULL,NULL,NULL WHERE 0)""")
    if 'qianchuan_postings' not in tables:
        missing.append("""qianchuan_postings(day,advertiser_id,version,ledger_version)
                          AS (SELECT NULL,NULL,NULL,NULL WHERE 0)""")
    return (('WITH ' + ', '.join(missing)) if missing else '') + _OBSERVATIONS, tables


def _rows(cursor):
    names = [col[0] for col in cursor.description]
    for record in cursor:
        row = dict(zip(names, record))
        row['needs_review'] = bool(row['needs_review'])
        yield row


def pending_review(db, through, after='', *, first_only=False):
    if not _has_source(db):
        return []
    sql, _ = _observation_sql(db)
    sql += ' WHERE q.day>? AND q.day<=? AND needs_review ORDER BY q.day,q.advertiser_id'
    if first_only:
        sql += ' LIMIT 1'
    return list(_rows(db.execute(sql, (after, through))))


def directory(db, *, demo=False, uid=None):
    """Only visible accounts. A missing observation date is distinct from zero spend."""
    if uid is not None:
        import staff_scope
        if demo:
            raise ValueError("演示环境不支持个人授权")
        where = f"{staff_scope.VISIBLE} AND a.product='巨量千川'"
        params = {"uid": uid}
    else:
        where = "a.product='巨量千川'"
        params = {}
    if demo:
        sql = f"""SELECT a.account_id, a.client, MAX(s.date)
            FROM ad_accounts a
            LEFT JOIN ad_spend s ON s.account_id=a.account_id AND s.date>=a.start_date
            WHERE {where}
            GROUP BY a.account_id, a.client
            ORDER BY a.client, a.account_id"""
    elif _has_source(db):
        sql = f"""SELECT a.account_id, a.client, MAX(q.day)
            FROM ad_accounts a
            LEFT JOIN qianchuan_daily q ON q.advertiser_id=a.account_id
                AND q.customer=a.client AND q.day>=a.start_date
            WHERE {where}
            GROUP BY a.account_id, a.client
            ORDER BY a.client, a.account_id"""
    else:
        sql = f"""SELECT a.account_id, a.client, NULL
            FROM ad_accounts a
            WHERE {where}
            ORDER BY a.client, a.account_id"""
    return [
        {"advertiser_id": advertiser_id, "customer": customer, "latest_day": latest_day}
        for advertiser_id, customer, latest_day in db.execute(sql, params)
    ]


def read(db, day=None, demo=False, *, uid=None):
    where, params = "", {}
    if uid is not None:
        import staff_scope
        if demo:
            raise ValueError("演示环境不支持个人授权")
        where = f""" AND EXISTS (SELECT 1 FROM ad_accounts a WHERE a.account_id=q.advertiser_id
            AND a.client=q.customer AND a.start_date<=q.day AND {staff_scope.VISIBLE})"""
        params["uid"] = uid
    if day is None:
        if demo:
            day = db.execute("""SELECT MAX(s.date) FROM ad_spend s JOIN ad_accounts a
                ON a.account_id=s.account_id WHERE a.product='巨量千川'""").fetchone()[0]
        elif _has_source(db):
            day = db.execute("SELECT MAX(q.day) FROM qianchuan_daily q WHERE 1"+where, params).fetchone()[0]
        day = day or (ads.today()-ads.DAY).isoformat()
    ads.asday(day)
    tables = set()
    if demo:
        rows = [dict(day=day, advertiser_id=key, customer=client, cost_cents=amount,
                     ledger_cents=amount, difference_cents=0)
                for key, client, amount in db.execute("""SELECT a.account_id,a.client,s.spend
                FROM ad_spend s JOIN ad_accounts a ON a.account_id=s.account_id
                WHERE s.date=? AND a.product='巨量千川' ORDER BY a.client,a.account_id""", (day,))]
    elif _has_source(db):
        sql, tables = _observation_sql(db)
        rows = list(_rows(db.execute(sql + ' WHERE q.day=:day' + where +
                         ' ORDER BY q.customer,q.advertiser_id', dict(params,day=day))))
    else:
        rows = []
    pending = {} if demo else finance_control.pending_postings(db, day)
    by_id = {}
    for row in rows:
        if demo:
            row.update(version=0, ledger_version=0, eligible_cents=None,
                       effective_cents=row['cost_cents'], needs_review=False)
        row.update(history=[], postings=[], pending_approval=pending.get(row['advertiser_id']))
        by_id[row['advertiser_id']] = row
    if rows and 'qianchuan_corrections' in tables:
        for key, version, before, after, reason, actor, stamp in db.execute("""
            SELECT advertiser_id,version,before_cents,after_cents,reason,actor,changed_at
            FROM qianchuan_corrections WHERE day=? ORDER BY advertiser_id,version DESC""", (day,)):
            if key not in by_id:
                continue
            by_id[key]['history'].append(dict(version=version, before_cents=before, after_cents=after,
                                              reason=reason, actor=actor, time=stamp))
    if rows and 'qianchuan_postings' in tables:
        for key, version, ledger, before, old_eligible, amount, eligible, reason, actor, stamp in db.execute("""
            SELECT advertiser_id,version,ledger_version,before_cents,before_eligible_cents,
                   cost_cents,eligible_cents,reason,actor,posted_at
            FROM qianchuan_postings WHERE day=? ORDER BY advertiser_id,version DESC,ledger_version DESC""", (day,)):
            if key not in by_id:
                continue
            by_id[key]['postings'].append(dict(version=version, ledger_version=ledger, before_cents=before,
                                               before_eligible_cents=old_eligible, cost_cents=amount,
                                               eligible_cents=eligible, reason=reason, actor=actor, time=stamp))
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


def validate_review(db, data, *, submitting=False):
    """Validate again at approval, so stale requests cannot overwrite newer data."""
    if not db.in_transaction:
        raise RuntimeError('复核过账需要写事务')
    day = ads.asday(data.get('day')).isoformat()
    key = data.get('advertiser_id')
    actor = ads.required(data, '_actor', '复核人')
    reason = ads.required(data, 'reason', '过账依据')
    amount = ads.cents(data.get('cost_cents'), '确认金额')
    eligible = ads.cents(data.get('eligible_cents'), '合格消耗', upper=amount)
    version = ads.expected_version(data)
    ledger = ads.expected_version({'expected_version': data.get('ledger_version')})
    if version is None:
        raise ValueError('缺少千川日耗版本，请刷新后再试')
    finance_control.ensure_open_day(db, day)
    client = qianchuan_import.validate_mapping(db, key, day)
    row = next(_rows(db.execute(_OBSERVATIONS + ' WHERE q.day=? AND q.advertiser_id=?', (day, key))), None)
    if not row or row['customer'] != client:
        raise ValueError('未找到当日千川数据或客户映射已变化')
    if (row['version'], row['ledger_version'], row['effective_cents']) != (version, ledger, amount):
        raise ValueError('千川日耗或账本版本已变化，请刷新后重新核对')
    if not row['needs_review']:
        raise ValueError('当前记录已核对一致，无需重复过账')
    if not submitting and version and db.execute("""
        SELECT 1 FROM qianchuan_corrections
        WHERE day=? AND advertiser_id=? AND version=? AND actor=?""", (day, key, version, actor)).fetchone():
        raise ValueError('不能复核自己的千川日耗更正，请由其他财务人员复核')
    row.update(actor=actor, reason=reason, reviewed_eligible=eligible)
    return row


def post_review(db, data):
    """Caller checks role, supplies the actual reviewer and owns the transaction."""
    row = validate_review(db, data)
    if finance_control.requires_review(db, finance_control.REVIEW_PATH, data) and not db.execute(
            "SELECT 1 FROM fin_requests WHERE path=? AND state='posting'", (finance_control.REVIEW_PATH,)).fetchone():
        raise ValueError('须经双人审批')
    amount, eligible = row['effective_cents'], row['reviewed_eligible']
    key, day = row['advertiser_id'], row['day']
    posted = ads.spend_row(db, dict(account_id=key, date=day, spend=amount, eligible=eligible,
                                    expected_version=row['ledger_version']))
    db.execute("""INSERT INTO qianchuan_postings
        (day,advertiser_id,version,ledger_version,before_cents,before_eligible_cents,
         cost_cents,eligible_cents,reason,actor,posted_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (day,key,row['version'],posted['version'],row['ledger_cents'],row['eligible_cents'],
         amount,eligible,row['reason'],row['actor'],datetime.now(ads.SHANGHAI).isoformat(timespec='seconds')))
    return dict(ok=True, version=row['version'], ledger_version=posted['version'],
                cost_cents=amount, eligible_cents=eligible)
