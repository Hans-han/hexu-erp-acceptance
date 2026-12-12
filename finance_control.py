"""Optional maker/checker posting and monotonic period close. Caller owns transaction."""
import datetime as dt
import hashlib
import json
import sqlite3
import access

# These operations may also originate in CSV, integration or scheduled feeds.
# Persistent SQLite triggers enforce the same restrictions on every connection.
PROTECTED = {
    'tr_vouchers', 'tr_payments', 'tr_refunds', 'tr_dispatch_errors',
    'ad_advances', 'ad_repayments', 'customer_deposits', 'deposit_uses',
    'deposit_adjustments', 'ad_confirmations', 'ad_metric_snapshots',
}
DATES = {
    'tr_orders': 'ordered_on', 'tr_recognition': 'occurred_on',
    'tr_refunds': 'occurred_on', 'tr_dispatch_errors': 'occurred_on',
    'tr_vouchers': 'paid_on', 'tr_stock_moves': 'occurred_on',
    'ad_spend': 'date', 'ad_wallets': 'date', 'ad_advances': 'date',
    'ad_repayments': 'date', 'ad_wallet_allocations': 'effective_on',
    'ad_accounts': 'start_date', 'ad_policies': 'start_date', 'ad_metric_snapshots': 'date',
    'customer_deposits': 'received_on', 'deposit_uses': 'applied_on',
    'deposit_adjustments': 'day', 'sp_docs': 'effective_on', 'sp_balances': 'as_of',
}
EXPRS = {table: '{row}.' + column for table, column in DATES.items()}
EXPRS.update({
    'tr_payments': '(SELECT paid_on FROM tr_vouchers WHERE ref={row}.voucher)',
    'ad_policy_criteria': '(SELECT start_date FROM ad_policies WHERE policy_id={row}.policy_id)',
    'ad_policy_terms': '(SELECT start_date FROM ad_policies WHERE policy_id={row}.policy_id)',
    'sp_links': '(SELECT effective_on FROM sp_docs WHERE id={row}.doc_id)',
    'sp_lines': '(SELECT effective_on FROM sp_docs WHERE id={row}.doc_id)',
    # Rebate business date is the period end (monthly, quarterly, contract).
    'ad_confirmations': """CASE WHEN instr({row}.month,'..') THEN substr({row}.month,-10)
        WHEN instr({row}.month,'Q') THEN date(printf('%s-%02d-01',substr({row}.month,1,4),
            3*substr({row}.month,-1)), '+1 month','-1 day')
        ELSE date({row}.month || '-01','+1 month','-1 day') END""",
})
ROUTES = {
    '/api/trade/payments', '/api/trade/refunds', '/api/trade/dispatch-reversals',
    '/api/trade/retail-price',
    '/api/ads/deposits', '/api/ads/deposit-applications', '/api/ads/deposit-adjustments',
    '/api/ads/advances', '/api/ads/repayments', '/api/ads/confirmations',
}


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS fin_control(
        id INTEGER PRIMARY KEY CHECK(id=1), dual INTEGER NOT NULL DEFAULT 0,
        closed_through TEXT NOT NULL DEFAULT '');
    INSERT OR IGNORE INTO fin_control(id) VALUES(1);
    CREATE TABLE IF NOT EXISTS fin_requests(
        id INTEGER PRIMARY KEY, path TEXT NOT NULL, payload TEXT NOT NULL,
        digest TEXT NOT NULL, maker INTEGER NOT NULL REFERENCES erp_users(id),
        created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, state TEXT NOT NULL DEFAULT 'pending',
        checker INTEGER REFERENCES erp_users(id), checked TEXT, reason TEXT,
        CHECK(checker IS NULL OR checker != maker));
    CREATE UNIQUE INDEX IF NOT EXISTS fin_pending ON fin_requests(digest) WHERE state='pending';
    CREATE INDEX IF NOT EXISTS fin_state ON fin_requests(state,id);
    """)
    # Completing a missing retail amount can also rewrite historic refund values.
    # Protect the whole operation, including the first UPDATE and feed imports.
    db.execute("""CREATE TRIGGER IF NOT EXISTS fin_retail_completion
        BEFORE UPDATE OF retail_cents,retail_total_cents ON tr_orders
        WHEN (SELECT dual FROM fin_control WHERE id=1)
          AND NOT EXISTS(SELECT 1 FROM fin_requests WHERE state='posting')
        BEGIN SELECT RAISE(ABORT,'须经双人审批'); END""")
    for table, expression in EXPRS.items():
        for event, aliases in [('INSERT', ['NEW']), ('UPDATE', ['OLD', 'NEW']), ('DELETE', ['OLD'])]:
            dates = [expression.format(row=a) for a in aliases]
            closed = ' OR '.join(f"({day}) <= closed_through" for day in dates)
            # Fulfilment can continue next month. Its own recognition/stock entries
            # have independent business dates, while order prices remain frozen.
            change = event
            if table == 'tr_orders' and event == 'UPDATE':
                change += (' OF ordered_on,group_code,sku,qty,retail_cents,supply_cents,cost_cents,'
                           'retail_total_cents,supply_total_cents,cost_total_cents')
            approval = ""
            if table in PROTECTED:
                approval = """SELECT RAISE(ABORT,'须经双人审批')
                    WHERE (SELECT dual FROM fin_control WHERE id=1)
                    AND NOT EXISTS(SELECT 1 FROM fin_requests WHERE state='posting');"""
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS fin_{table}_{event} AFTER {change} ON {table}
                BEGIN
                  SELECT RAISE(ABORT,'会计期间已关闭') WHERE EXISTS(
                    SELECT 1 FROM fin_control WHERE id=1 AND closed_through!='' AND ({closed}));
                  {approval}
                END""")


def ensure_open_day(db, day):
    """Status-only changes on existing orders can have no dated ledger entry."""
    try:
        cutoff = db.execute("SELECT closed_through FROM fin_control WHERE id=1").fetchone()
    except sqlite3.OperationalError as error:
        # The standalone trade module can run without the ERP control schema.
        if str(error) == 'no such table: fin_control':
            return
        raise
    if not cutoff or day <= cutoff[0]:
        raise sqlite3.IntegrityError('会计期间已关闭')


def requires_review(db, path, data):
    supported = path in ROUTES or (path == '/api/jobs/import' and data.get('kind') in ('payments','refunds','retail'))
    return supported and bool(db.execute('SELECT dual FROM fin_control WHERE id=1').fetchone()[0])


def audit(db, who, message):
    db.execute("INSERT INTO erp_audit(user_id,action,created_at) VALUES(?,?,CURRENT_TIMESTAMP)",
               (who['id'], message))


def submit(db, path, data, who):
    if not requires_review(db, path, data) or not access.permits(who['role'], path, data):
        raise ValueError('当前岗位或操作不支持送审')
    payload = json.dumps(dict(data, _actor=who['name']), ensure_ascii=False, sort_keys=True, allow_nan=False)
    digest = hashlib.sha256((path + payload).encode()).hexdigest()
    row = db.execute("SELECT id FROM fin_requests WHERE digest=? AND state='pending'", (digest,)).fetchone()
    if row:
        return {'pending_approval': row[0], 'duplicate': True}
    rid = db.execute('INSERT INTO fin_requests(path,payload,digest,maker) VALUES(?,?,?,?)',
                     (path,payload,digest,who['id'])).lastrowid
    audit(db,who,f'财务送审 #{rid} {path}')
    return {'pending_approval': rid, 'duplicate': False}


def _post(db, row, modules):
    data = json.loads(row['payload'])
    path = row['path']
    author = db.execute("""SELECT COALESCE(j.job,u.role) FROM erp_users u
        LEFT JOIN erp_job_roles j ON j.user_id=u.id WHERE u.id=? AND
        NOT EXISTS(SELECT 1 FROM erp_disabled_users WHERE user_id=u.id)""",(row['maker'],)).fetchone()
    if not author or not access.permits(author[0],path,data) or not requires_review(db,path,data):
        raise ValueError('送审人已停用或岗位权限已失效，请驳回后重提')
    _,_,module,action = path.split('/',3)
    modules[module].api(db,'POST','/'+action,data,{})


def api(db, method, data, who, modules):
    if who['role'] not in ('admin','finance'):
        raise ValueError('仅财务和管理员可复核')
    if method == 'GET':
        result = dict(db.execute('SELECT dual,closed_through FROM fin_control WHERE id=1').fetchone())
        columns = """SELECT r.id,r.path,r.state,r.created,u.name AS maker,r.reason,r.checked,
            c.name AS checker FROM fin_requests r JOIN erp_users u ON u.id=r.maker
            LEFT JOIN erp_users c ON c.id=r.checker"""
        if 'id' in data:
            row = db.execute('SELECT payload FROM fin_requests WHERE id=?',(data['id'],)).fetchone()
            if not row:
                raise ValueError('审批编号不存在')
            return {'payload':json.loads(row[0])}
        result['pending'] = [dict(r) for r in db.execute(columns + " WHERE r.state='pending' ORDER BY r.id")]
        result['history'] = [dict(r) for r in db.execute(columns + " WHERE r.state!='pending' ORDER BY r.checked DESC,r.id DESC LIMIT 50")]
        return result
    if method != 'POST' or not db.in_transaction:
        raise ValueError('请在写事务中提交审批')
    action = data.get('action')
    reason = data.get('reason')
    if not isinstance(reason,str) or not 1 <= len(reason.strip()) <= 200:
        raise ValueError('请填写 1 到 200 字的操作原因')
    if action in ('enable','close'):
        if who['role'] != 'admin':
            raise ValueError('仅管理员可启用复核或关账')
        if action == 'enable':
            if not db.execute("""SELECT 1 FROM erp_users u LEFT JOIN erp_job_roles j ON j.user_id=u.id
                WHERE u.id!=? AND COALESCE(j.job,u.role) IN ('admin','finance')
                AND NOT EXISTS(SELECT 1 FROM erp_disabled_users WHERE user_id=u.id)""",(who['id'],)).fetchone():
                raise ValueError('请先配置另一位可用的财务或管理员')
            db.execute('UPDATE fin_control SET dual=1 WHERE id=1')
            audit(db,who,'启用双人审批 '+reason)
        else:
            raw = data.get('through')
            try:
                end = dt.date.fromisoformat(raw)
            except (TypeError,ValueError):
                raise ValueError('请指定关账月末日期') from None
            today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date()
            if end>=today or (end+dt.timedelta(days=1)).day!=1:
                raise ValueError('只能关闭已结束的自然月')
            if db.execute("SELECT 1 FROM fin_requests WHERE state='pending'").fetchone():
                raise ValueError('请先处理待审批单据')
            day = end.isoformat()
            if not db.execute("UPDATE fin_control SET closed_through=? WHERE id=1 AND closed_through<?",(day,day)).rowcount:
                raise ValueError('不能重复关账或回退关账日期')
            audit(db,who,'关账至 '+day+' '+reason)
        return {'ok': True}
    rid = data.get('id')
    if action not in ('approve','reject') or type(rid)!=int or not 0 < rid < 2**63:
        raise ValueError('请指定审批编号和处理方式')
    row = db.execute("SELECT * FROM fin_requests WHERE id=? AND state='pending'",(rid,)).fetchone()
    if not row or row['maker']==who['id']:
        raise ValueError('单据已处理或不能自审')
    db.execute('SAVEPOINT finance_review')
    try:
        if action == 'approve':
            if not db.execute("UPDATE fin_requests SET state='posting' WHERE id=? AND state='pending'",(rid,)).rowcount:
                raise ValueError('单据已处理')
            _post(db,row,modules)
        state = 'approved' if action=='approve' else 'rejected'
        db.execute("""UPDATE fin_requests SET state=?,checker=?,checked=CURRENT_TIMESTAMP,reason=?
                      WHERE id=?""",(state,who['id'],reason,rid))
        audit(db,who,f'财务复核 #{rid} {state} {row["path"]} {reason}')
    except Exception:
        db.execute('ROLLBACK TO finance_review')
        raise
    finally:
        db.execute('RELEASE finance_review')
    return {'id':rid,'state':state}
