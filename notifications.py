"""Signed internal Feishu notification of an immutable, completed scheduled ad report."""
import argparse
import base64
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import http.client
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from xml.etree import ElementTree as ET
import zipfile

ZONE = timezone(timedelta(hours=8))
HOOK = re.compile(r'https://open\.feishu\.cn(/open-apis/bot/v2/hook/[A-Za-z0-9_-]{16,100})')
SHEET = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
MAX_CLIENTS = 18


def now():
    return datetime.now(ZONE)


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS notify_control(
        id INTEGER PRIMARY KEY CHECK(id=1), state TEXT NOT NULL, floor_id INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS notify_delivery(
        report_id INTEGER PRIMARY KEY REFERENCES job_reports(id), day TEXT NOT NULL,
        status TEXT NOT NULL, attempts INTEGER NOT NULL, updated TEXT NOT NULL)""")
    if "batch" not in {r[1] for r in db.execute("PRAGMA table_info(notify_delivery)")}:
        db.execute("ALTER TABLE notify_delivery ADD COLUMN batch TEXT")


def status(db):
    current=db.execute('SELECT state FROM notify_control WHERE id=1').fetchone()
    events=db.execute("""SELECT n.report_id,n.day,n.status,n.attempts,n.updated,r.revision
        FROM notify_delivery n JOIN job_reports r ON r.id=n.report_id ORDER BY n.updated DESC,n.report_id DESC LIMIT 20""")
    return {'state':current[0] if current else '未启用','recent':[dict(e) for e in events]}


def config(db):
    if os.getenv('ERP_DEMO')=='1' or os.getenv('ERP_FEISHU_ENABLED','0')!='1':
        return '未启用',None,None
    row=db.execute("SELECT value FROM erp_settings WHERE key='mode'").fetchone()
    if not row or row[0]!='production':
        return '未启用',None,None
    hook=HOOK.fullmatch(os.getenv('ERP_FEISHU_WEBHOOK',''))
    secret=os.getenv('ERP_FEISHU_SECRET','')
    if not hook or not secret.strip() or len(secret)>256:
        return '配置待完善',None,None
    return '已启用',hook.group(1),secret


def money(value):
    if value in ('',None):
        return '待补'
    try:
        amount=Decimal(value)
        if not amount.is_finite():
            raise InvalidOperation
        return format(amount,',.2f')
    except (InvalidOperation,ValueError,TypeError):
        return '待补'


def plain(value,size=36):
    # Prevent multiline business names or mention markup from altering the group message.
    value=' '.join(''.join(' ' if ord(c)<32 or c in '<>' else c for c in str(value or '')).split())
    return value if len(value)<=size else value[:size-1]+'…'


def sheet_rows(payload):
    with zipfile.ZipFile(io.BytesIO(payload)) as book:
        info=book.getinfo('xl/worksheets/sheet1.xml')
        if info.file_size > 96*1024*1024:
            raise ValueError('日报超出可播报大小')
        with book.open(info) as stream:
            headers=None
            for _,elem in ET.iterparse(stream,events=('end',)):
                if elem.tag!=SHEET+'row':
                    continue
                values=[]
                for cell in elem.findall(SHEET+'c'):
                    node=cell.find(SHEET+'v')
                    values.append(node.text if node is not None else ''.join(c.text or '' for c in cell.iter(SHEET+'t')))
                if headers is None:
                    headers=values
                    required={'客户','当日消耗（元）','报表查询月已完成日累计（元）','近七日日均消耗（元）',
                              '可用余额（元）','钱包最早快照日','状态'}
                    if not required.issubset(headers):
                        raise ValueError('日报格式不匹配')
                else:
                    yield dict(zip(headers,values))
                elem.clear()


def render(payload, report_id, day, cutoff, revision=1):
    alert_lines=[]
    normal_lines=[]
    count=alerts=0
    for row in sheet_rows(payload):
        count+=1
        label=plain(row['客户'])
        state=plain(row['状态'],25)
        warning=state not in ('正常','暂无消耗')
        if warning:
            alerts+=1
        target=alert_lines if warning else normal_lines
        if len(target)>=MAX_CLIENTS:
            continue
        if day[:7]!=cutoff[:7]:
            monthly = '上月截至 '+cutoff+' 累计 '+money(row.get('消耗截止日所属月累计（元）'))+'｜本月尚无完整投放日'
        else:
            monthly = '本月 '+money(row['报表查询月已完成日累计（元）'])
        observed = row.get('钱包最早采集时点（北京）')
        if observed:
            snapshot = plain(observed[:19],19).replace('T',' ')+' 北京时间'
        elif row['钱包最早快照日']:
            snapshot = plain(row['钱包最早快照日'],16)+'，时点待补'
        else:
            snapshot = '待补'
        target.append('%s · %s\n当日 %s｜%s｜7 日均 %s｜余额 %s（最早快照 %s）'%(
            label,state,money(row['当日消耗（元）']),monthly,
            money(row['近七日日均消耗（元）']),money(row['可用余额（元）']),snapshot))
    display=(alert_lines+normal_lines)[:MAX_CLIENTS]
    prefix='广告经营日报 · %s\n消耗截止 %s，金额单位为元。共 %d 位客户，%d 位需关注。'%(day,cutoff,count,alerts)
    if revision>1:
        prefix=f'修订版 V{revision} · '+prefix
    if not count and day[:7]!=cutoff[:7]:
        prefix+='\n截至本报消耗日期，本月尚无完整投放日。'
    suffix='\n完整明细见 ERP 报表中心 #%d。'%report_id
    if count>len(display):
        suffix='\n其余 %d 位客户见明细。'%(count-len(display))+suffix
    return prefix+'\n\n'+'\n\n'.join(display)+suffix


def candidates(db, floor, day):
    """Prefer today's up-to-date snapshot. Only previously delivered series can produce historical corrections."""
    rows = db.execute("""SELECT r.id,r.end_day,r.revision,r.content_hash,r.payload,n.status,
        COALESCE(n.attempts,0) AS attempt,COALESCE(r.origin_id,r.id) AS root,
        substr(base.key,5) AS issue,
        (SELECT MAX(p.revision) FROM job_reports p JOIN notify_delivery sent ON sent.report_id=p.id
         WHERE COALESCE(p.origin_id,p.id)=base.id AND sent.status='已送达') AS sent_revision
        FROM job_reports r JOIN job_reports base ON base.id=COALESCE(r.origin_id,r.id)
        LEFT JOIN notify_delivery n ON n.report_id=r.id
        WHERE base.id>? AND base.key GLOB 'ads:????-??-??' AND r.kind='ads' AND r.state='完成'
        AND substr(base.key,5)<=? AND (n.status IS NULL OR n.status='待重试')
        AND NOT EXISTS(SELECT 1 FROM job_reports newer WHERE newer.origin_id=base.id
                       AND newer.revision>r.revision)
        AND NOT EXISTS(SELECT 1 FROM job_reports older JOIN notify_delivery prior ON prior.report_id=older.id
                       WHERE COALESCE(older.origin_id,older.id)=base.id AND older.revision<r.revision
                       AND prior.status='待确认')
        AND (base.key=? OR n.status='待重试' OR EXISTS (SELECT 1 FROM job_reports prev JOIN notify_delivery delivered
            ON delivered.report_id=prev.id WHERE COALESCE(prev.origin_id,prev.id)=base.id
            AND prev.revision<r.revision AND delivered.status IN ('已送达','待重试')))
        ORDER BY issue DESC LIMIT 12""",(floor,day,'ads:'+day)).fetchall()
    initial = next((r for r in rows if r["sent_revision"] is None),None)
    if initial is not None:
        return [initial]
    return rows


def correction_message(db,reports):
    """Group revisions from one late import, with exact changed values for the latest affected days."""
    lines = ['广告经营日报修订 · %d 份报表'%len(reports)]
    fields = [('当日消耗（元）','消耗'),('消耗截止日所属月累计（元）','截止月累计'),
              ('近七日日均消耗（元）','7日均耗'),('可用余额（元）','余额'),('钱包最早快照日','快照'),
              ('钱包最早采集时点（北京）','最早采集时间（北京）'),('预计可投天数','可投天数'),('状态','状态')]
    shown = 0
    for item in reports:
        lines.append(f"\n{item['issue']} 出报 · 消耗截至 {item['end_day']} · V{item['revision']} · #{item['id']}")
        if shown >= 18:
            continue
        previous = db.execute("""SELECT payload FROM job_reports
            WHERE COALESCE(origin_id,id)=? AND revision=?""",(item['root'],item['sent_revision'])).fetchone()
        old = {r['客户']:r for r in sheet_rows(previous[0])} if previous else {}
        for row in sheet_rows(item['payload']):
            name = row['客户']
            before = old.pop(name,None) or {}
            changes = []
            for key,title in fields:
                if key in row and before.get(key)!=row[key]:
                    value=money(row[key]) if key.endswith('（元）') else plain((row[key] or '待补')[:19],19)
                    changes.append(title+' '+value)
            if changes:
                lines.append(plain(name)+ '　'+'｜'.join(changes))
                shown+=1
            if shown>=18:
                break
        if shown<18 and old:
            lines.append('已移出统计：'+'、'.join(plain(name,25) for name in list(old)[:4]))
    lines.append('\n以上金额单位为元。全部修订数据和原版见 ERP 报表中心。')
    return '\n'.join(lines)


def signed_payload(message, secret, epoch):
    timestamp=str(epoch)
    key=(timestamp+'\n'+secret).encode('utf-8')
    sig=base64.b64encode(hmac.new(key,b'',hashlib.sha256).digest()).decode('ascii')
    return {'timestamp':timestamp,'sign':sig,'msg_type':'text','content':{'text':message}}


def send(path, payload):
    """POST directly to the official host. No redirect handling, URL logging or automatic retries."""
    conn=http.client.HTTPSConnection('open.feishu.cn',timeout=10)
    try:
        conn.request('POST',path,body=json.dumps(payload,ensure_ascii=False).encode('utf-8'),
                     headers={'Content-Type':'application/json; charset=utf-8'})
        reply=conn.getresponse()
        raw=reply.read(32769)
        if not 200<=reply.status<300 or len(raw)>32768:
            return '待确认'
        obj=json.loads(raw)
        if not isinstance(obj,dict):
            return '待确认'
        code=obj.get('code',obj.get('StatusCode'))
        if code is None:
            return '待确认'
        return '已送达' if str(code)=='0' else '平台拒收'
    except (OSError,ValueError,http.client.HTTPException):
        return '待确认'
    finally:
        conn.close()


def register_activation(db, state):
    control=db.execute('SELECT state,floor_id FROM notify_control WHERE id=1').fetchone()
    if control and control['state']==state:
        return control['floor_id']
    floor=db.execute('SELECT COALESCE(MAX(id),0) FROM job_reports').fetchone()[0]
    db.execute("""INSERT INTO notify_control VALUES(1,?,?) ON CONFLICT(id)
                  DO UPDATE SET state=excluded.state,floor_id=excluded.floor_id""",(state,floor))
    return floor


def dispatch(db):
    """Called only outside the jobs transaction. A claim is committed before any network I/O."""
    if db.in_transaction:
        raise ValueError('通知分发需要独立事务')
    moment=now()
    day=moment.date().isoformat()
    state,path,secret=config(db)
    with db:
        db.execute('BEGIN IMMEDIATE')
        floor=register_activation(db,state)
        if state!='已启用':
            return
        reports=[]
        for report in candidates(db,floor,day):
            if report['sent_revision'] is not None and report['content_hash']:
                prior=db.execute("""SELECT content_hash FROM job_reports
                        WHERE COALESCE(origin_id,id)=? AND revision=?""",
                        (report['root'],report['sent_revision'])).fetchone()
                if prior[0]==report['content_hash']:
                    # A later change reverted before an intermediate version was sent.
                    db.execute("""INSERT INTO notify_delivery(report_id,day,status,attempts,updated)
                        VALUES(?,?,'内容一致',0,?) ON CONFLICT(report_id) DO UPDATE SET status='内容一致',
                        updated=excluded.updated""",(report['id'],report['issue'],moment.isoformat(timespec='seconds')))
                    continue
            reports.append(report)
        if not reports:
            return
        before=moment.isoformat(timespec='seconds')
        batch=os.urandom(16).hex()
        for report in reports:
            db.execute("""INSERT INTO notify_delivery(report_id,day,status,attempts,updated,batch)
                VALUES(?,?,'待确认',?,?,?) ON CONFLICT(report_id) DO UPDATE SET status='待确认',
                attempts=excluded.attempts,updated=excluded.updated,batch=excluded.batch""",
                (report['id'],report['issue'],report['attempt']+1,before,batch))
    # No SQLite write lock remains while we build the message and call the platform.
    try:
        if reports[0]['sent_revision'] is not None:
            message=correction_message(db,reports)
        else:
            report=reports[0]
            message=render(report['payload'],report['id'],report['issue'],report['end_day'],report['revision'])
    except (ValueError,TypeError,ET.ParseError,zipfile.BadZipFile,KeyError,OSError):
        result='报表不可读'
    else:
        try:
            result=send(path,signed_payload(message,secret,int(time.time())))
        except (OSError,ValueError,http.client.HTTPException):
            result='待确认'
    with db:
        db.execute("UPDATE notify_delivery SET status=?,updated=? WHERE batch=? AND status='待确认'",
                   (result,now().isoformat(timespec='seconds'),batch))
    return result


def retry(db, report_id, received=False):
    """Resolve all versions claimed for the same external message after checking the actual group."""
    with db:
        db.execute('BEGIN IMMEDIATE')
        if config(db)[0]!='已启用':
            raise ValueError('飞书通知未启用')
        resolve(db,report_id,received)


def resolve(db,report_id,received):
    current=now()
    # Web reads the worker's persisted state. Web never needs the webhook secret.
    control=db.execute("SELECT state FROM notify_control WHERE id=1").fetchone()
    if not control or control[0]!='已启用':
        raise ValueError("飞书通知未启用")
    row=db.execute('SELECT * FROM notify_delivery WHERE report_id=?',(report_id,)).fetchone()
    if (not row or row['status'] not in ('待确认','平台拒收','报表不可读')
            or current-datetime.fromisoformat(row['updated'])<timedelta(minutes=3)):
        raise ValueError('仅可处理启用中、至少三分钟前且尚未确认送达的日报')
    outcome='已送达' if received else '待重试'
    db.execute("""UPDATE notify_delivery SET status=?,updated=? WHERE report_id=? OR batch=?""",
               (outcome,current.isoformat(timespec='seconds'),report_id,row['batch']))


def main():
    parser=argparse.ArgumentParser(description='查看飞书内部日报账本，或在已人工核实未送达后登记单份重试。')
    parser.add_argument('--db',type=Path,required=True)
    parser.add_argument('--retry',type=int)
    parser.add_argument('--confirm-not-delivered',action='store_true')
    parser.add_argument('--confirm-delivered',action='store_true')
    args=parser.parse_args()
    if not args.db.is_file():
        parser.error('数据库不存在')
    if int(args.confirm_delivered)+int(args.confirm_not_delivered)!=int(args.retry is not None):
        parser.error('人工处理须指定日报 ID，并选择 --confirm-delivered 或 --confirm-not-delivered')
    db=sqlite3.connect(args.db.resolve().as_uri()+'?mode=rw',uri=True,timeout=15)
    db.row_factory=sqlite3.Row
    try:
        if args.retry is not None:
            retry(db,args.retry,args.confirm_delivered)
        print(json.dumps(status(db),ensure_ascii=False,indent=2))
    finally:
        db.close()


if __name__=='__main__':
    main()
