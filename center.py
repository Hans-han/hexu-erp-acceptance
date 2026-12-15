"""Operator-managed connections. Only the worker contacts upstream systems."""
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import time

import audit_log
import platform_auth
from integration_api import SOURCES as BUSINESS_SOURCES
from sync_cycle import SHANGHAI

SOURCES = {**BUSINESS_SOURCES, **platform_auth.CHANNELS, 'qianchuan_mcp':'千川 MCP 全域日耗'}
JK = {'jackyun','stock','supplier'}
SPEND = {'spend','qianchuan_spend','qianchuan_mcp'}
LIVE = {'account_balance','wallet','stock'}
ACTIVE = "state IN ('queued','running')"


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS platform_config(
      channel TEXT PRIMARY KEY,version INTEGER NOT NULL,config TEXT,credential TEXT,
      interval INTEGER NOT NULL DEFAULT 0,due INTEGER NOT NULL DEFAULT 0,closed_day TEXT);
    CREATE TABLE IF NOT EXISTS qianchuan_check(
      run_id INTEGER PRIMARY KEY, result TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS platform_runs(
      id INTEGER PRIMARY KEY,channel TEXT NOT NULL,version INTEGER NOT NULL,actor TEXT NOT NULL,
      action TEXT NOT NULL,day TEXT NOT NULL,state TEXT NOT NULL,message TEXT NOT NULL,
      created_at TEXT NOT NULL,finished_at TEXT,automatic INTEGER NOT NULL DEFAULT 0);
    CREATE UNIQUE INDEX IF NOT EXISTS platform_active ON platform_runs(channel)
      WHERE state IN ('queued','running');
    CREATE INDEX IF NOT EXISTS platform_preview ON platform_runs(channel,version,action,day,id);
    CREATE INDEX IF NOT EXISTS platform_queue ON platform_runs(state,id);
    """)


def now():
    return dt.datetime.now(SHANGHAI).replace(microsecond=0)


def path(db):
    return Path(db.execute('PRAGMA database_list').fetchone()[2])


def credential_file(db,key):
    if not re.fullmatch('[a-f0-9]{48}',key):
        raise ValueError('凭证标识异常')
    return Path(str(path(db))+'.credentials') / key


def put_secret(db,secret):
    key=secrets.token_hex(24)
    dest=credential_file(db,key)
    dest.parent.mkdir(mode=0o700,exist_ok=True)
    if dest.parent.is_symlink() or dest.parent.stat().st_mode & 0o077:
        raise ValueError('凭证目录必须为服务账号私有')
    with os.fdopen(os.open(dest,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w') as out:
        out.write(secret)
        out.flush()
        os.fsync(out.fileno())
    return key


def adapter(channel):
    if channel == 'qianchuan_mcp':
        import qianchuan_mcp
        return qianchuan_mcp
    if channel in platform_auth.CHANNELS:
        return platform_auth
    if channel in JK:
        import jackyun_center as module
    else:
        import ocean_center as module
    return module


# A later failed preview invalidates earlier approval for that date.
PREVIEWS = """SELECT day FROM platform_runs WHERE channel=? AND version=? AND action='preview'
              GROUP BY day HAVING max(id)=max(CASE WHEN state='success' THEN id END)"""


def stock_status(db):
    """Only the active mapping version counts. A successful probe never implies a stock sync."""
    row = db.execute("SELECT version,config IS NOT NULL AND config!='' FROM platform_config WHERE channel='stock'").fetchone()
    if not row or not row[1]:
        return {"configured": False}
    params = ("stock", row[0])
    runs = " FROM platform_runs WHERE channel=? AND version=?"
    busy = db.execute("SELECT 1"+runs+" AND "+ACTIVE+" LIMIT 1", params).fetchone()
    last = db.execute("SELECT state"+runs+" AND action='sync' ORDER BY id DESC LIMIT 1", params).fetchone()
    done = db.execute("SELECT finished_at"+runs+" AND action='sync' AND state='success' ORDER BY id DESC LIMIT 1", params).fetchone()
    return dict(configured=True, busy=bool(busy), last_failed=bool(last and last[0]=='failed'),
                last_sync=done[0] if done else None, previewed=bool(db.execute(PREVIEWS, params).fetchone()))


def status(db,admin,demo):
    channels=[]
    for key,name in SOURCES.items():
        row=db.execute("SELECT * FROM platform_config WHERE channel=?",(key,)).fetchone()
        version=row['version'] if row else 0
        days=[r[0] for r in db.execute(PREVIEWS+' ORDER BY day DESC',(key,version))]
        busy=db.execute(f"SELECT 1 FROM platform_runs WHERE channel=? AND {ACTIVE}",(key,)).fetchone()
        channels.append(dict(channel=key,name=name,version=version,
            config=json.loads(row['config']) if row and row['config'] and admin else None,
            configured=bool(row and row['config']),has_secret=bool(row and row['credential']),
            interval=row['interval'] if row else 0,previewed=bool(days),preview_days=days,busy=bool(busy)))
    runs=[dict(r) for r in db.execute("SELECT * FROM platform_runs ORDER BY id DESC LIMIT 50")]
    result=dict(channels=channels,runs=runs,today=now().date().isoformat(),demo=demo)
    if admin and not demo:
        item=db.execute('''SELECT r.day, c.result FROM platform_runs r
            JOIN platform_config p ON p.channel=r.channel AND p.version=r.version
            JOIN qianchuan_check c ON c.run_id=r.id WHERE r.state='success'
            AND r.channel='qianchuan_mcp' AND r.action='test' ORDER BY r.id DESC LIMIT 1''').fetchone()
        if item:
            result['qianchuan_check']=dict(day=item[0],rows=json.loads(item[1]))
    return result


def enqueue(db,row,actor,action,day,automatic=False):
    return db.execute("""INSERT INTO platform_runs(channel,version,actor,action,day,state,message,created_at,automatic)
      VALUES(?,?,?,?,?,'queued','等待后台采集',?,?)""",
      (row['channel'],row['version'],actor,action,day,now().isoformat(),automatic)).lastrowid


def interval_value(data):
    value=data.get('interval')
    if type(value)!=int or value not in (0,15,60,360,1440):
        raise ValueError('请选择有效频率')
    return value


def safe_config(obj):
    if isinstance(obj,dict):
        for k,v in obj.items():
            if re.search('secret|password|token|app_?key|authorization|base_?url|private_?key',k,re.I):
                raise ValueError('凭证只能在授权区域填写')
            safe_config(v)
    elif isinstance(obj,list):
        for v in obj:
            safe_config(v)


def submit(db,data,env):
    key=data.get('channel')
    action=data.get('action')
    if not isinstance(key,str) or key not in SOURCES or action not in ('save','clear','schedule','preview','test','sync'):
        raise ValueError('未知的采集通道或操作')
    auth = key in platform_auth.CHANNELS
    if auth and action not in ('save','clear','test'):
        raise ValueError('授权通道只支持保存、清除和手动测试')
    env['erp.action']='平台连接中心 / '+SOURCES[key]+' / '+action
    row=db.execute("SELECT * FROM platform_config WHERE channel=?",(key,)).fetchone()
    version=row['version'] if row else 0
    if type(data.get('version'))!=int or data['version']!=version:
        raise ValueError('配置已更新，请刷新后再操作')
    if db.execute(f"SELECT 1 FROM platform_runs WHERE channel=? AND {ACTIVE}",(key,)).fetchone():
        raise ValueError('该通道正在采集或排队，请等待完成')
    if key=='qianchuan_mcp' and action in ('save','clear','test'):
        db.execute('DELETE FROM qianchuan_check')
    if action in ('save','clear'):
        if key=='jackyun_auth':
            # Old previews must never authorize imports from a different tenant.
            for child in JK:
                if db.execute(f"SELECT 1 FROM platform_runs WHERE channel=? AND {ACTIVE}",(child,)).fetchone():
                    raise ValueError('请等待吉客云任务结束后更新共享授权')
            db.execute("""UPDATE platform_config SET version=version+1,interval=0,due=0,closed_day=NULL
                          WHERE channel IN ('jackyun','stock','supplier') AND credential IS NULL AND config IS NOT NULL""")
        previous=row['credential'] if row else None
        new=encoded=None
        if action=='save':
            cfg=data.get('config')
            if not isinstance(cfg,dict) or cfg.get('channel')!=key:
                raise ValueError('配置与采集通道不符')
            secret=data.get('secret','')
            if auth and isinstance(secret,str) and secret:
                try:
                    secret=json.dumps(json.loads(secret),separators=(',',':'))
                except (ValueError,RecursionError):
                    raise ValueError('请填写有效的授权 JSON') from None
            if not isinstance(secret,str) or len(secret)>8192 or any(ord(c)<32 for c in secret):
                raise ValueError('授权格式无效')
            encoded=json.dumps(cfg,ensure_ascii=False,allow_nan=False)
            if len(encoded)>250000 or secret and secret in encoded:
                raise ValueError('映射过大或包含授权内容')
            safe_config(cfg)
            mod=adapter(key)
            try:
                mod.validate(cfg)
                if auth and secret:
                    mod.validate_secret(key,secret)
                if key=='qianchuan_mcp' and secret:
                    mod.validate_key(secret)
                if key in JK and secret:
                    mod.validate_secret(secret)
            except (KeyError,TypeError,ValueError,AttributeError,IndexError,RecursionError):
                raise ValueError('配置校验失败，请核对映射字段、账号及授权格式') from None
            if not auth and key not in JK and secret and not re.fullmatch(r'[!-~]{1,5000}',secret):
                raise ValueError('巨量令牌格式无效')
            if key not in JK and not secret and not previous:
                raise ValueError('首次配置需要授权凭证')
            new=put_secret(db,secret) if secret else previous
        if previous and new!=previous:
            env['center.retire']=credential_file(db,previous)
        db.execute("""INSERT INTO platform_config(channel,version,config,credential) VALUES(?,?,?,?)
          ON CONFLICT(channel) DO UPDATE SET version=excluded.version,config=excluded.config,
          credential=excluded.credential,interval=0,due=0,closed_day=NULL""",(key,version+1,encoded,new))
        return dict(version=version+1)
    if not row or not row['config']:
        raise ValueError('请先保存通道配置')
    preview="SELECT 1 FROM ("+PREVIEWS+") WHERE 1=1"
    if action=='schedule':
        interval=interval_value(data)
        if interval and not db.execute(preview,(key,version)).fetchone():
            raise ValueError('开启定时采集前请先成功预检')
        db.execute('UPDATE platform_config SET interval=?,due=? WHERE channel=?',
                   (interval,int(time.time())+60*interval,key))
        return dict(interval=interval,version=version)
    today=now().date()
    day=data.get('day')
    try:
        selected=dt.date.fromisoformat(day)
    except (TypeError,ValueError):
        raise ValueError('请选择有效日期') from None
    if (selected.isoformat()!=day or selected>today or key in LIVE and selected!=today
            or key in SPEND and selected>=today):
        raise ValueError('库存和余额仅限今日，日消耗最晚选昨天，订单与应付不能选未来日期')
    if action=='sync' and not db.execute(preview+' AND day=?',(key,version,day)).fetchone():
        raise ValueError('请先使用当前配置预检所选日期')
    return dict(id=enqueue(db,row,data['_actor'],action,day))


def schedule(db,at):
    for row in db.execute('SELECT * FROM platform_config WHERE interval>0 AND due<=?',(int(at.timestamp()),)).fetchall():
        key=row['channel']
        if db.execute(f'SELECT 1 FROM platform_runs WHERE channel=? AND {ACTIVE}',(key,)).fetchone():
            continue
        day=at.date()-dt.timedelta(days=int(key in SPEND))
        if key in ('jackyun','supplier'):
            yesterday=at.date()-dt.timedelta(days=1)
            if row['closed_day']!=yesterday.isoformat():
                day=yesterday
        enqueue(db,row,'定时采集','sync',day.isoformat(),automatic=True)
        db.execute("UPDATE platform_config SET due=? WHERE channel=?",
                   (int(at.timestamp())+row['interval']*60,key))


def execute_job(db,job):
    key=job['channel']
    cfg=db.execute('SELECT * FROM platform_config WHERE channel=? AND version=?',
                   (key,job['version'])).fetchone()
    if not cfg or not cfg['config']:
        return 'failed','配置已变更'
    if not job['automatic'] and not db.execute("""SELECT 1 FROM erp_users u
        WHERE name=? AND role='admin' AND NOT EXISTS(SELECT 1 FROM erp_disabled_users d WHERE d.user_id=u.id)""",
        (job['actor'],)).fetchone():
        return 'failed','提交账号已停用或权限变更'
    try:
        ref=cfg['credential']
        if key in JK and not ref:
            shared=db.execute("SELECT credential FROM platform_config WHERE channel='jackyun_auth'").fetchone()
            if shared and not shared[0]:
                return 'failed','共享授权已清除，请重新配置'
            ref=shared[0] if shared else None
        secret=credential_file(db,ref).read_text() if ref else ''
    except OSError:
        return 'failed','凭证文件不可用，请重新保存授权'
    mod=adapter(key)
    with open(str(path(db))+'.sync-'+key+'.lock','a') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            return 'failed','同一通道的外部采集任务正在运行'
        try:
            counts=mod.run(db,json.loads(cfg['config']),secret,job['action'],job['day'])
        except mod.CenterError as exc:
            return 'failed',str(exc)[:180]
    if key=='qianchuan_mcp' and job['action']=='test':
        with db:
            db.execute('INSERT INTO qianchuan_check VALUES (?,?)',(job['id'],json.dumps(counts['matches'])))
    labels={'duplicates':'重复','accounts':'已核对账户','tools':'发现工具（首批，未核实业务账户）','rows':'记录','authorized_accounts':'授权账户','read':'读取','inserted':'新增','updated':'更新',
            'unchanged':'无变化','pending':'待认领','requests':'请求','duplicate':'重复','stale':'过期'}
    return 'success',' · '.join(f'{label} {counts[k]}' for k,label in labels.items()
                                 if type(counts.get(k))==int) or '执行成功'


def finish(db,job,state,message):
    db.execute('UPDATE platform_runs SET state=?,message=?,finished_at=? WHERE id=?',
               (state,message,now().isoformat(),job['id']))
    env={'PATH_INFO':'平台采集 / '+SOURCES[job['channel']]+' / '+job['action'],
         'erp.info':dict(id=job['id'],day=job['day'],version=job['version'])}
    audit_log.identify(env,job['actor'])
    audit_log.event(db,env,'ok' if state=='success' else 'error')


def process_one(db):
    # One worker owns the file lock across upstream I/O, never a SQLite write lock.
    # After a crash, an interrupted write needs reconciliation, not a blind retry.
    with open(str(path(db))+'.center.lock','a') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        at=now()
        if not db.execute("SELECT 1 FROM erp_settings WHERE key='mode' AND value='production'").fetchone():
            return False
        if not db.execute(f"SELECT 1 FROM platform_runs WHERE {ACTIVE} UNION ALL SELECT 1 FROM platform_config WHERE interval>0 AND due<=? LIMIT 1",(int(at.timestamp()),)).fetchone():
            return False
        with db:
            db.execute("BEGIN IMMEDIATE")
            for old in db.execute("SELECT * FROM platform_runs WHERE state='running'").fetchall():
                finish(db,old,'failed','上次执行中断，重试前请核对入账结果')
                db.execute('UPDATE platform_config SET interval=0 WHERE channel=?',(old['channel'],))
            schedule(db,at)
            job=db.execute("SELECT * FROM platform_runs WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
            if not job:
                return False
            db.execute("UPDATE platform_runs SET state='running',message='正在采集' WHERE id=?",(job['id'],))
        try:
            state,msg=execute_job(db,job)
        except Exception:
            state,msg='failed','采集失败，请检查网络、授权、映射或业务冲突'
        finally:
            db.rollback()
        with db:
            finish(db,job,state,msg)
            if (job['automatic'] and job['channel'] in ('jackyun','supplier')
                    and job['day']<at.date().isoformat() and state=='success'):
                # Refresh today's partial window right after closing yesterday.
                db.execute('UPDATE platform_config SET closed_day=?,due=0 WHERE channel=?',
                           (job['day'],job['channel']))
        return True
