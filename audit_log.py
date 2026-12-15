"""Transactional change journal. Only explicitly selected business fields are logged."""
import csv
import datetime as dt
import io
import json
import logging
import secrets
import sqlite3

CN=dt.timezone(dt.timedelta(hours=8))
FIELDS="""id customer_bps void_at ref source_id sku order_id order_no group_code status qty warehouse owner client
starts_on ends_on starts_at ends_at
brand name account_id wallet_id date spend eligible balance observed_at amount side paid_on
retail_total_cents cost_total_cents supply_total_cents retail_cents cost_cents supply_cents
restock ar_amount ap_amount retail_amount occurred_on ending delta voucher deposit_ref
target_type target applied_on role user_id job state checker maker policy_id bps revision version
capacity assigned_group enabled code revision_no version_no draft_id reason_code low_balance low_days expires_on day_amount observed at_time effective_on observed_at metric_value start_date end_date product event_type posted_on due start_date received_on day action operation kind client_id
revision_id limit_cents restricted month expected_revision rebate_batch batch_id pending_approval count summary expected_version report_id through username export filename""".split()
TABLES="""tr_orders tr_refunds tr_vouchers tr_payments tr_stock_moves tr_groups tr_items tr_claims tr_limits tr_dispatch_errors tr_rules tr_windows tr_gift_links
ad_limits ad_wallet_allocations ad_accounts ad_spend ad_wallets ad_advances ad_repayments ad_policies ad_confirmations
ad_credit_limits staff_ad_scopes staff_ad_grants agency_statements ad_rebate_contracts ad_rebate_tasks ad_rebate_proofs
ad_metric_snapshots customer_deposits deposit_uses deposit_adjustments fin_requests
erp_users erp_job_roles erp_disabled_users portal_users product_library product_sources product_drafts product_draft_reviews job_reports job_schedules job_group_schedules sp_docs sp_links""".split()

def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec='milliseconds').replace('+00:00','Z')

def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS erp_trace(
      id INTEGER PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL,
      action TEXT NOT NULL, object TEXT NOT NULL, result TEXT NOT NULL,
      details TEXT NOT NULL, request_id TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS trace_name ON erp_trace(name,id);
    CREATE INDEX IF NOT EXISTS trace_time ON erp_trace(created_at);
    CREATE INDEX IF NOT EXISTS trace_request ON erp_trace(request_id);
    CREATE INDEX IF NOT EXISTS trace_result ON erp_trace(result,id);
    CREATE TABLE IF NOT EXISTS erp_trace_context(id INTEGER PRIMARY KEY,name TEXT,request_id TEXT);
    CREATE TRIGGER IF NOT EXISTS trace_no_edit BEFORE UPDATE ON erp_trace
      BEGIN SELECT RAISE(ABORT,'日志不能更改'); END;
    CREATE TRIGGER IF NOT EXISTS trace_no_remove BEFORE DELETE ON erp_trace
      BEGIN SELECT RAISE(ABORT,'日志不能删除'); END;
    """)
    with db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM erp_settings WHERE key='trace_migrated'").fetchone():
            db.execute("""INSERT INTO erp_trace(name,created_at,action,object,result,details,request_id)
                SELECT COALESCE(u.name,'主机 UID '||a.host_uid),strftime('%Y-%m-%dT%H:%M:%fZ',a.created_at),
                a.action,'历史日志','ok','','legacy-'||a.id FROM erp_audit a LEFT JOIN erp_users u
                ON u.id=a.user_id ORDER BY a.id""")
            db.execute("INSERT INTO erp_settings VALUES('trace_migrated','1')")
        # IF NOT EXISTS alone would retain old field lists on upgrades. Refresh
        # only changed journal definitions, atomically with the write lock.
        installed = dict(db.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger' AND name GLOB 'log_*'"))
        for table in TABLES:
            columns=[r[1] for r in db.execute('PRAGMA table_info('+table+')') if r[1] in FIELDS]
            if not columns:
                continue
            def image(alias):
                return 'json_object('+','.join(f"'{c}',{alias}.{c}" for c in columns)+')'
            for op in ('INSERT','UPDATE','DELETE'):
                old='NULL' if op=='INSERT' else image('OLD')
                new='NULL' if op=='DELETE' else image('NEW')
                changed='WHEN '+' OR '.join(f'OLD.{c} IS NOT NEW.{c}' for c in columns) if op=='UPDATE' else ''
                name = f"log_{table}_{op}"
                definition = f"""CREATE TRIGGER {name} AFTER {op} ON {table} {changed}
                  BEGIN INSERT INTO erp_trace(name,created_at,action,object,result,details,request_id)
                  VALUES(COALESCE((SELECT name FROM erp_trace_context WHERE id=1),'后台任务'),
                  strftime('%Y-%m-%dT%H:%M:%fZ','now'),'{op} {table}','{table}','ok',
                  json_object('before',{old},'after',{new}),
                  COALESCE((SELECT request_id FROM erp_trace_context WHERE id=1),lower(hex(randomblob(16)))));
                  END"""
                if installed.get(name) != definition:
                    if name in installed:
                        db.execute(f"DROP TRIGGER {name}")
                    db.execute(definition)

def identify(env,name):
    env['erp.actor']=name
    if 'erp.request' not in env:
        env['erp.request']=secrets.token_hex(16)

def begin(db,env):
    # SQLite serializes writers. Context is installed and removed in that same
    # transaction; neither other connections nor a rollback can inherit it.
    if not db.in_transaction:
        raise RuntimeError('日志上下文缺少事务')
    db.execute('INSERT INTO erp_trace_context VALUES(1,?,?)',(env['erp.actor'],env['erp.request']))

def safe(data):
    return {k:str(v)[:150] for k,v in data.items()
            if k in FIELDS and isinstance(v,(str,int))}

def event(db,env,result,output=None):
    action=env.get('erp.action',env['PATH_INFO'])
    info=env.get('erp.info',{})
    response=safe(output) if isinstance(output,dict) else {}
    if isinstance(output,dict) and isinstance(output.get('summary'),dict):
        response['summary']=safe_counts(output['summary'])
    obj=' '.join(f'{k}={v}' for k,v in info.items() if k in ('kind','ref','sku','order_id','id','account_id','wallet_id','username'))
    db.execute("""INSERT INTO erp_trace(name,created_at,action,object,result,details,request_id)
                  VALUES(?,?,?,?,?,?,?)""",(env['erp.actor'],now(),action[:200],obj[:320],result,
                  json.dumps(dict(input=info,output=response),ensure_ascii=False),env['erp.request']))

def safe_counts(summary):
    return {k:v for k,v in summary.items() if type(v)==int}

def finish(db,env,value):
    result='ok'
    if isinstance(value,dict):
        if value.get('preview_token'): result='preview'
        elif value.get('duplicate'): result='duplicate'
        elif value.get('pending_approval'): result='pending'
    event(db,env,result,value)
    db.execute('DELETE FROM erp_trace_context WHERE id=1')
    env['erp.logged']=True

def record_failure(env,status):
    if not env.get('erp.actor'):
        return
    from server import connect
    from contextlib import closing
    try:
        with closing(connect()) as db, db:
            db.execute('PRAGMA busy_timeout=750')
            event(db,env,'conflict' if status==409 else 'error' if status>=500 else 'rejected',{'status':status})
    except sqlite3.Error:
        logging.error('审计写入失败 request=%s HTTP=%s',env.get('erp.request'),status)

def cell(value):
    s=str(value).replace('\r',' ').replace('\n',' ').replace('\t',' ')
    return "'"+s if s.lstrip().startswith(('=','+','-','@')) else s

def query(db,args):
    export=args.get('export')=='csv'
    size=1000 if export else 100
    before=int(args.get('before',2**63-1))
    if not 0<before<2**63: raise ValueError('游标无效')
    where=['id<?']
    params=[before]
    for key,col in [('user','name'),('result','result')]:
        if args.get(key):
            where.append(col+'=?')
            params.append(args[key])
    if args.get('q'):
        where.append("instr(action||' '||object||' '||details||' '||request_id,?)>0")
        params.append(args['q'])
    first,last=args.get('start'),args.get('end')
    if first and last and first>last: raise ValueError('结束日不能早于起始日')
    for raw,op,delta in [(first,'>=',0),(last,'<',1)]:
        if raw:
            d=dt.date.fromisoformat(raw)
            if not 1900<=d.year<=9998: raise ValueError('日期超出范围')
            t=dt.datetime.combine(d+dt.timedelta(days=delta),dt.time(),CN)
            where.append('created_at'+op+'?')
            params.append(t.astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z'))
    sql='SELECT * FROM erp_trace WHERE '+' AND '.join(where)+' ORDER BY id DESC LIMIT ?'
    rows=[dict(r) for r in db.execute(sql,(*params,size+1))]
    cursor=rows[size-1]['id'] if len(rows)>size else None
    if not export: return dict(rows=rows[:size],next_before=cursor)
    f=io.StringIO(newline='')
    writer=csv.writer(f)
    writer.writerow(['序号','操作人','北京时间','动作','对象','结果','内容（金额单位分）','请求编号'])
    for row in rows[:size]:
        row['created_at']=dt.datetime.fromisoformat(row['created_at'].replace('Z','+00:00')).astimezone(CN).isoformat()
        writer.writerow([cell(row[k]) for k in ('id','name','created_at','action','object','result','details','request_id')])
    return dict(csv=f.getvalue(),count=min(size,len(rows)),next_before=cursor)
