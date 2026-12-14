"""Atomic data exchange, durable reports and daily schedules. All times are Beijing time."""
import base64
import csv
import hashlib
import io
import json
import os
import re
import sqlite3
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from xml.sax.saxutils import escape

from report_wakeup import after_commit as wake_after_commit

CST = timezone(timedelta(hours=8))
LIMIT = 3 * 1024 * 1024
ROW_LIMIT = 10000
FIELDS = {
    "orders": "source_id order_no line_no group_code sku warehouse ordered_on qty retail_cents supply_cents cost_cents status status_on retail_total_cents supply_total_cents cost_total_cents ordered_at line_role".split(),
    "stock": "ref sku warehouse owner observed_at quantity".split(),
    "retail": "order_source_id retail_total_cents retail_cents refund_amounts".split(),
    "refunds": "source_id order_source_id occurred_on qty retail_amount ar_amount ap_amount restock note".split(),
    "payments": "ref side party paid_on order_source_id amount direction voucher_total".split(),
    "spend": "account_id date spend eligible".split(),
    "wallets": "wallet_id date balance observed_at".split(),
    "accounts": "account_id client wallet_id start_date product".split(),
}
OPTIONAL = {
    "orders":{"warehouse","retail_cents","supply_cents","cost_cents","status","status_on",
              "retail_total_cents","supply_total_cents","cost_total_cents","ordered_at","line_role"},
    "stock":set(), "retail":{"retail_cents","refund_amounts"}, "refunds":{"retail_amount","ar_amount","ap_amount","restock","note"},
    "payments":{"direction","voucher_total"}, "accounts":{"product"}, "spend":set(), "wallets":{"observed_at"},
}
INTEGER = {"qty","quantity","retail_cents","supply_cents","cost_cents","spend","eligible","balance",
           "retail_total_cents","supply_total_cents","cost_total_cents","retail_amount","ar_amount",
           "ap_amount","restock","amount","voucher_total"}
NAMES = {"orders": "分销订单", "spend": "账户日消耗", "wallets": "钱包余额", "accounts": "账户归属", "ads": "广告日报",
         "customer":"客户对账单", "brand":"品牌对账单", "stock":"品牌库存快照","retail":"终端实付补录","refunds":"售后退款","payments":"收付款核销"}
ORDER_EXPORT = [
    ("source_id","来源行号"), ("order_no","订单号"), ("line_no","明细行"), ("group_code","团次"),
    ("client","客户"), ("brand","品牌"), ("sku","商品编码"), ("warehouse","发货仓"),
    ("ordered_on","订单日期"), ("qty","订购件数"), ("refunded_qty","已退件数"),
    ("retail_cents","消费者成交单价（元）"), ("supply_cents","下游约定供货单价（元）"),
    ("cost_cents","品牌约定单价（元）"), ("retail_total_cents","消费者实付行总额（元）"),
    ("supply_total_cents","下游供货行总额（元）"), ("cost_total_cents","品牌结算行总额（元）"), ("net_sales_cents","净销售额（元）"), ("status","状态"),
    ("ordered_at","下单时间（北京）"),("line_role","订单行类型"),("mechanism_version","SKU 机制版本"),
    ("mechanism_summary","生效机制与费用承担"),("mechanism_state","机制核对结果"),
    ("ar_cents","客户已确认应收（元）"),("open_ar_cents","客户未结余额（元）")]
ADS_EXPORT = [
    ("client","客户"), ("spend","当日消耗（元）"), ("month_spend","消耗截止日所属月累计（元）"),
    ("balance","可用余额（元）"), ("average","近七日日均消耗（元）"),
    ("days_left","预计可投天数"), ("status","状态")]
ADS_MONEY = {"spend", "month_spend", "balance", "average"}


def now():
    return datetime.now(CST)


def parse_day(value):
    try:
        parsed = date.fromisoformat(value)
    except (ValueError, TypeError):
        raise ValueError("日期须为 YYYY-MM-DD") from None
    if parsed.isoformat() != value:
        raise ValueError("日期须为 YYYY-MM-DD")
    return parsed


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS job_schedules (
            kind TEXT PRIMARY KEY, at_time TEXT NOT NULL, enabled INTEGER NOT NULL, next_day TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS job_imports (
            id INTEGER PRIMARY KEY, kind TEXT NOT NULL, digest TEXT NOT NULL,
            source TEXT NOT NULL, stamp TEXT NOT NULL, count INTEGER NOT NULL, UNIQUE(kind,digest));
        CREATE TABLE IF NOT EXISTS job_import_details (
            import_id INTEGER PRIMARY KEY REFERENCES job_imports(id), actor TEXT NOT NULL,
            revision_id TEXT UNIQUE, reason TEXT NOT NULL, summary TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS job_spend_changes (
            import_id INTEGER NOT NULL REFERENCES job_imports(id), line INTEGER NOT NULL,
            account_id TEXT NOT NULL, day TEXT NOT NULL, old_spend INTEGER, old_eligible INTEGER,
            spend INTEGER NOT NULL, eligible INTEGER NOT NULL, PRIMARY KEY(import_id,line));
        CREATE TABLE IF NOT EXISTS job_reports (
            id INTEGER PRIMARY KEY, kind TEXT NOT NULL, start_day TEXT NOT NULL, end_day TEXT NOT NULL,
            key TEXT UNIQUE, state TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', stamp TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 1, count INTEGER NOT NULL DEFAULT 0, payload BLOB);
        CREATE TABLE IF NOT EXISTS job_feed_failures (
            kind TEXT NOT NULL, filename TEXT NOT NULL, digest TEXT NOT NULL,
            stamp TEXT NOT NULL, reason TEXT NOT NULL, PRIMARY KEY(kind,filename));
        CREATE TABLE IF NOT EXISTS job_feed_seen (
            kind TEXT NOT NULL, filename TEXT NOT NULL, mtime_ns INTEGER NOT NULL, bytes INTEGER NOT NULL,
            PRIMARY KEY(kind,filename));
        CREATE TABLE IF NOT EXISTS job_stock_snapshots (
            ref TEXT PRIMARY KEY, sku TEXT NOT NULL, warehouse TEXT NOT NULL, owner TEXT NOT NULL,
            observed_at TEXT NOT NULL, quantity INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS job_stock_time ON job_stock_snapshots(sku,warehouse,owner,observed_at);
        CREATE TABLE IF NOT EXISTS job_group_schedules(
            id INTEGER PRIMARY KEY, group_code TEXT NOT NULL, first_day TEXT NOT NULL,
            period_days INTEGER NOT NULL, at_time TEXT NOT NULL, next_start TEXT NOT NULL,
            cadence TEXT NOT NULL DEFAULT 'days', enabled INTEGER NOT NULL DEFAULT 1,
            UNIQUE(group_code,first_day,period_days,cadence));
        CREATE TABLE IF NOT EXISTS job_worker (id INTEGER PRIMARY KEY, heartbeat TEXT NOT NULL);
    """)
    if "party" not in {r["name"] for r in db.execute("PRAGMA table_info(job_reports)")}:
        db.execute("ALTER TABLE job_reports ADD COLUMN party TEXT NOT NULL DEFAULT ''")
    db.execute("SAVEPOINT report_schema")
    try:
        migrate_revisions(db)
    except Exception:
        db.execute("ROLLBACK TO report_schema")
        raise
    finally:
        db.execute("RELEASE report_schema")
    import notifications
    notifications.init(db)
    for kind in ("orders", "ads"):
        db.execute("INSERT OR IGNORE INTO job_schedules(kind,at_time,enabled,next_day) VALUES (?, '09:00', 1, ?)",
                   (kind, now().date().isoformat()))


def migrate_revisions(db):
    columns = {r[1] for r in db.execute("PRAGMA table_info(job_reports)")}
    migrate_existing = "issue_day" not in columns
    for name, definition in (("issue_day", "TEXT"), ("origin_id", "INTEGER REFERENCES job_reports(id)"),
                             ("revision", "INTEGER NOT NULL DEFAULT 1"), ("content_hash","TEXT")):
        if name not in columns:
            db.execute(f"ALTER TABLE job_reports ADD COLUMN {name} {definition}")
    if "lag_days" not in {r[1] for r in db.execute("PRAGMA table_info(job_schedules)")}:
        db.execute("ALTER TABLE job_schedules ADD COLUMN lag_days INTEGER NOT NULL DEFAULT 1")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS job_report_version ON job_reports(origin_id,revision)")
    db.execute("CREATE INDEX IF NOT EXISTS job_report_issue ON job_reports(issue_day,end_day) WHERE kind='ads' AND origin_id IS NULL")
    db.execute("""CREATE TABLE IF NOT EXISTS job_report_dirty(
        report_id INTEGER PRIMARY KEY REFERENCES job_reports(id), reason TEXT NOT NULL,
        retry_at TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '')""")
    if migrate_existing:
        db.execute("""UPDATE job_reports SET issue_day=substr(key,5)
            WHERE kind='ads' AND key GLOB 'ads:????-??-??'""")
        db.execute("""INSERT OR IGNORE INTO job_report_dirty(report_id,reason)
            SELECT id,'升级后核对原始日报' FROM job_reports WHERE issue_day IS NOT NULL AND state='完成'""")

    # Originating API calls, manual data entry and file/native imports share these tables.
    # A data change and its invalidations commit or roll back in the same transaction.
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table, label in (("ad_spend","账户日消耗修订"), ("ad_wallets","钱包快照修订"),
                         ("ad_accounts","账户归属补录"), ("ad_wallet_allocations","钱包分摊修订")):
        if table not in tables:
            continue
        for op in ("INSERT","UPDATE","DELETE"):
            alias = "OLD" if op=="DELETE" else "NEW"
            guard = ""
            if table=="ad_spend":
                # A source day affects every later MTD on that month, and the next six 7-day averages.
                affected = f"""r.end_day>={alias}.date AND (
                    r.end_day<=date({alias}.date,'+6 days') OR substr(r.end_day,1,7)=substr({alias}.date,1,7))"""
                if op=="UPDATE":
                    guard = "WHEN OLD.spend IS NOT NEW.spend"
            elif table=="ad_wallets":
                # Only snapshots that are still the latest on the report's wallet cutoff matter.
                affected = f"""r.issue_day>={alias}.date AND NOT EXISTS(
                    SELECT 1 FROM ad_wallets w WHERE w.wallet_id={alias}.wallet_id AND
                    w.date>{alias}.date AND w.date<=r.issue_day)"""
                if op=="UPDATE":
                    guard = "WHEN OLD.balance IS NOT NEW.balance OR OLD.observed_at IS NOT NEW.observed_at"
            elif table=="ad_accounts":
                affected = f"r.issue_day>={alias}.start_date"
            else:
                affected = f"r.issue_day>={alias}.effective_on"
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS job_watch_{table}_{op.lower()}
                AFTER {op} ON {table} {guard} BEGIN
                  INSERT INTO job_report_dirty(report_id,reason)
                  SELECT r.id,'{label}' FROM job_reports r WHERE r.kind='ads' AND r.origin_id IS NULL
                  AND r.issue_day IS NOT NULL AND r.state='完成' AND {affected}
                  ON CONFLICT(report_id) DO UPDATE SET reason=excluded.reason;
                END""")


def seed(db):
    pass


def template(kind):
    check_kind(kind)
    sample = {
        "orders": ["EXAMPLE-ORDER-1","EXAMPLE-ORDER","1","GR-001","TEA-001","品牌代发仓",now().date(),1,9900,7000,5000,"已发货",now().date(),9900,7000,5000,now().isoformat(timespec="seconds"),"sale"],
        "stock": ["EX-STOCK-001","TEA-001","品牌代发仓","岚山茶事",now().isoformat(timespec="seconds"),300],
        "retail": ["EXAMPLE-ORDER-1",9900,9900,""],
        "refunds": ["EX-RETURN-001-1","DX-11002-1",now().date(),1,9900,7000,5000,0,"退回一盒"],
        "payments": ["EX-BANK-001","ar","青禾优选",now().date(),"DX-11002-1",100,"normal",300],
        "accounts": ["示例账户","示例客户","示例钱包",now().date(),"巨量千川"],
        "spend": ["示例账户",now().date(),12000,10000],
        "wallets": ["示例钱包",now().date(),90000,now().isoformat(timespec="seconds")],
    }
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(FIELDS[kind])
    writer.writerow(sample[kind])
    if kind=="payments":
        writer.writerow(["EX-BANK-001","ar","青禾优选",now().date(),"DX-11003-1",200,"normal",300])
    return {"filename": NAMES[kind] + "导入模板.csv", "text": buf.getvalue()}


def check_kind(kind):
    if not isinstance(kind,str) or kind not in FIELDS:
        raise ValueError("请选择有效的导入类型")


def normalized_rows(kind, raw):
    if not isinstance(raw, str) or not raw or len(raw.encode("utf-8")) > LIMIT:
        raise ValueError("CSV 必须为 UTF-8 文本，文件上限 3 MiB")
    text = raw.lstrip("\ufeff").replace("\r\n", "\n")
    reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    header = reader.fieldnames or []
    expected = set(FIELDS[kind])
    optional = OPTIONAL[kind]
    if not set(header) <= expected or expected - optional - set(header) or len(header) != len(set(header)):
        raise ValueError("表头与模板不符。必填列：" + "、".join(k for k in FIELDS[kind] if k not in optional))
    count = 0
    for row in reader:
        if len(row) != len(header) or None in row or any(v is None for v in row.values()):
            raise ValueError("第 %d 行列数与表头不一致" % reader.line_num)
        values = {k:v.strip() for k,v in row.items()}
        if not any(values.values()):
            continue
        count += 1
        if count > ROW_LIMIT:
            raise ValueError("单个文件最多 10000 行，请分批导入")
        yield reader.line_num, normalize_row(kind, values, reader.line_num)
    if count == 0:
        raise ValueError("文件只有表头，没有数据行")


def normalize_row(kind, values, line):
    data = {}
    for key, value in values.items():
        if not value and key in OPTIONAL[kind]:
            continue
        if not value:
            raise ValueError("第 %d 行缺少 %s" % (line, key))
        if key in INTEGER:
            if not re.fullmatch(r"[0-9]{1,15}", value):
                raise ValueError("第 %d 行 %s 需要非负整数，金额单位为分" % (line,key))
            value = int(value)
        data[key] = value
    if kind == "spend":
        if "eligible" not in data:
            raise ValueError(f"第 {line} 行缺少合格消耗 eligible，确认没有合格消耗请填 0")
        if data["eligible"] > data["spend"]:
            raise ValueError(f"第 {line} 行合格消耗不能超过当日消耗")
    return data


def partner_stock(db, data):
    import trade
    try:
        observed = datetime.fromisoformat(data["observed_at"].replace("Z","+00:00"))
    except ValueError:
        raise ValueError("库存快照时间须为带时区的 ISO 8601 时间") from None
    if observed.utcoffset() is None:
        raise ValueError("库存快照时间必须包含时区，例如 +08:00")
    if observed>now()+timedelta(minutes=5):
        raise ValueError("库存快照时间不能晚于当前时间")
    ts = observed.astimezone(CST).isoformat(timespec="microseconds")
    key = tuple(data[k] for k in ("sku","warehouse","owner"))
    qty, ref = data["quantity"], data["ref"]
    fingerprint = (*key,ts,qty)
    old = db.execute("SELECT sku,warehouse,owner,observed_at,quantity FROM job_stock_snapshots WHERE ref=?",(ref,)).fetchone()
    if old:
        if tuple(old)!=fingerprint:
            raise ValueError("库存快照编号已使用且内容不同")
        return {"duplicate": True}
    stock = trade.stock_level(db,*key)
    if stock["kind"]!="代发":
        raise ValueError("品牌库存快照需匹配已建档的代发货主、仓库与 SKU")
    latest = db.execute("""SELECT observed_at,quantity FROM job_stock_snapshots
                           WHERE sku=? AND warehouse=? AND owner=? ORDER BY observed_at DESC LIMIT 1""",key).fetchone()
    if latest and ts<latest["observed_at"]:
        raise ValueError("库存快照时间早于已接收的快照")
    if latest and ts==latest["observed_at"]:
        if qty!=latest["quantity"]:
            raise ValueError("同一货主、仓库和 SKU 的同一时点存在数量冲突")
    else:
        trade.sync_stock(db,{**data,"ref":"feed/"+ref,"occurred_on":ts[:10]})
    db.execute("INSERT INTO job_stock_snapshots VALUES(?,?,?,?,?,?)",(ref,*fingerprint))


def import_retail(db, data):
    import trade
    order=db.execute("SELECT id,retail_total_cents,retail_cents FROM tr_lines WHERE source_id=?",
                     (data["order_source_id"],)).fetchone()
    if not order:
        raise ValueError("原始订单行号不存在，请先导入对应订单")
    refunds={}
    matched=[]
    if "refund_amounts" in data:
        supplied=json.loads(data["refund_amounts"])
        matched=db.execute("SELECT id,source_id,retail_amount FROM tr_refunds WHERE order_id=?",(order["id"],)).fetchall()
        if (not isinstance(supplied,dict) or set(supplied)!={r["source_id"] for r in matched}
                or any(type(v)!=int or v<0 for v in supplied.values())):
            raise ValueError("refund_amounts 须按该订单的全部售后来源单号填写实际退款分数")
        refunds={str(r["id"]):supplied[r["source_id"]] for r in matched}
    if order["retail_total_cents"] is not None:
        if (order["retail_total_cents"]!=data["retail_total_cents"]
                or data.get("retail_cents",order["retail_cents"])!=order["retail_cents"]
                or any(refunds[str(r["id"])]!=r["retail_amount"] for r in matched)):
            raise ValueError("订单已有成交额，导入金额与现存记录不同")
        return {"duplicate": True}
    trade.complete_retail(db,{**data,"order_id":order["id"],"refund_amounts":refunds})
    return {"updated": True}


def apply_rows(db, kind, rows, batch_id, correcting=False):
    import ads
    import trade
    summary = dict(inserted=0, updated=0, duplicate=0, stale=0, conflict=0, failed=0)
    vouchers = {}
    spend_seen = {}

    def record(result, amount=1):
        result = result or {}
        outcome = next((k for k in ("stale","duplicate","updated") if result.get(k)), "inserted")
        summary[outcome] += amount

    for line, data in rows:
        try:
            if kind=="stock":
                record(partner_stock(db,data))
            elif kind=="retail":
                record(import_retail(db,data))
            elif kind in ("refunds","payments"):
                order = db.execute("""SELECT o.id,g.client,g.brand FROM tr_orders o JOIN tr_groups g ON g.code=o.group_code
                                      WHERE o.source_id=?""",(data.pop("order_source_id"),)).fetchone()
                if not order:
                    raise ValueError("原始订单行号不存在，请先导入对应订单")
                if kind=="refunds":
                    record(trade.enter_refund(db,{**data,"order_id":order["id"]}))
                else:
                    side = data["side"]
                    if side not in ("ar","ap") or data["party"]!=order["client" if side=="ar" else "brand"]:
                        raise ValueError("收付款方向或往来单位与订单不符")
                    header = (side,data["party"],data["paid_on"],data.get("direction","normal"),data.get("voucher_total"))
                    voucher = vouchers.setdefault(data["ref"],{"line":line,"header":header,"allocations":[]})
                    if header!=voucher["header"]:
                        raise ValueError("同一流水的方向、单位、日期或总额不一致")
                    voucher["allocations"].append({"order_id":order["id"],"amount":data["amount"]})
            elif kind=="spend":
                key = (data["account_id"], data["date"])
                old = db.execute("SELECT spend,eligible FROM ad_spend WHERE account_id=? AND date=?",key).fetchone()
                if correcting and not old:
                    raise ValueError("修订仅适用于已有消耗记录")
                if data.get("eligible") is None:
                    raise ValueError("合格消耗 eligible 必填，确认没有合格消耗请填 0")
                amounts = (data["spend"],data["eligible"])
                if spend_seen.setdefault(key,amounts)!=amounts:
                    raise ValueError("同批同一账户日期的消耗金额冲突")
                if old and tuple(old)==amounts:
                    record({"duplicate": True})
                    continue
                ads.api(db,"POST","/spend",data,{})
                before = tuple(old) if old else (None,None)
                db.execute("INSERT INTO job_spend_changes VALUES(?,?,?,?,?,?,?,?)",
                           (batch_id,line,*key,*before,*amounts))
                record({"updated": old is not None})
            elif kind=="wallets":
                key = (data["wallet_id"], data["date"])
                old = db.execute("SELECT balance,observed_at FROM ad_wallets WHERE wallet_id=? AND date=?",key).fetchone()
                result = ads.api(db,"POST","/wallets",data,{})
                if old and not old["observed_at"] and not data.get("observed_at") and old["balance"]==data["balance"]:
                    result["duplicate"] = True
                record({**result, "updated": old is not None})
            else:
                handler = trade.api if kind=="orders" else ads.api
                record(handler(db,"POST","/"+kind,data,{}))
        except (ValueError,KeyError,sqlite3.IntegrityError) as err:
            raise ValueError("第 %d 行：%s" % (line,err)) from None
    for ref, voucher in vouchers.items():
        side,_,day,direction,total = voucher["header"]
        try:
            if total is not None and sum(a["amount"] for a in voucher["allocations"])!=total:
                raise ValueError("各订单行分摊合计与凭证总额不符")
            result = trade.enter_payment(db,{"ref":ref,"side":side,"paid_on":day,"direction":direction,
                                    "allocations":voucher["allocations"]})
            record(result,len(voucher["allocations"]))
        except (ValueError,KeyError,sqlite3.IntegrityError) as err:
            raise ValueError("第 %d 行起的流水：%s" % (voucher["line"],err)) from None
    return summary


def prepare_csv(kind,raw):
    """Normalize at most 10,000 rows before taking the SQLite writer slot."""
    check_kind(kind)
    try:
        return list(normalized_rows(kind,raw))
    except csv.Error:
        raise ValueError("CSV 格式无效，请检查引号和分隔符") from None


def import_rows(db, kind, raw, source="手工导入", *, prepared=None, **options):
    check_kind(kind)
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > LIMIT:
        raise ValueError("文件过大或格式错误")
    digest = hashlib.sha256(raw.lstrip("\ufeff").replace("\r\n","\n").encode()).hexdigest()
    return import_batch(db,kind,prepared if prepared is not None else prepare_csv(kind,raw),digest,source,**options)


def import_batch(db,kind,rows,digest,source,*,revision_id=None,revision_reason=None,actor="系统",guard=False,preview=False,preview_token=None):
    correcting = revision_id is not None or revision_reason is not None
    reason = ""
    if correcting:
        if kind!="spend" or not isinstance(revision_id,str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,100}",revision_id):
            raise ValueError("仅支持消耗修订，请提供 8 至 100 位英文、数字、下划线或短横线的修订编号")
        if not isinstance(revision_reason,str) or not 1<=len(revision_reason.strip())<=200:
            raise ValueError("请填写修订原因，最多 200 字")
        reason = revision_reason.strip()
        digest = hashlib.sha256(json.dumps([revision_id,reason,actor,digest]).encode()).hexdigest()
    previous = db.execute("SELECT id,count FROM job_imports WHERE kind=? AND digest=?", (kind,digest)).fetchone()
    if preview or (not previous and (guard or preview_token is not None)):
        import batch_guard
        rows=list(rows)
        view=batch_guard.signature(db,kind,rows,digest,actor,revision_id,reason)
        if preview:
            return dict(view,duplicate=bool(previous))
        batch_guard.verify(view,preview_token,kind)
    if previous:
        return {"id": previous["id"], "count": previous["count"], "duplicate": True,
                "summary": dict(inserted=0,updated=0,duplicate=previous["count"],stale=0,conflict=0,failed=0)}
    if correcting and db.execute("SELECT 1 FROM job_import_details WHERE revision_id=?",(revision_id,)).fetchone():
        raise ValueError("修订编号已用于其他内容")
    db.execute("SAVEPOINT csv_rows")
    try:
        rec = db.execute("INSERT INTO job_imports(kind,digest,source,stamp,count) VALUES (?,?,?,?,0)",
                         (kind,digest,source,now().isoformat(timespec="seconds")))
        batch_id = rec.lastrowid
        summary = apply_rows(db,kind,rows,batch_id,correcting)
        count = sum(summary.values())
        db.execute("UPDATE job_imports SET count=? WHERE id=?",(count,batch_id))
        db.execute("INSERT INTO job_import_details VALUES(?,?,?,?,?)",
                   (batch_id,actor,revision_id,reason,json.dumps(summary)))
        result = {"id": batch_id, "count": count, "duplicate": False, "summary": summary}
    except Exception as err:
        db.execute("ROLLBACK TO csv_rows")
        db.execute("RELEASE csv_rows")
        if isinstance(err,csv.Error):
            raise ValueError("CSV 格式无效，请检查引号和分隔符") from None
        raise
    db.execute("RELEASE csv_rows")
    return result


def excel_column(number):
    letters = ""
    while number:
        number, digit = divmod(number - 1, 26)
        letters = chr(ord("A") + digit) + letters
    return letters


def xlsx(headers, rows):
    """Minimal OpenXML workbook. User text is always inlineStr, never an Excel formula."""
    columns = [excel_column(i + 1) for i in range(len(headers))]
    out = io.BytesIO()
    content_types = '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>'
    rel_base = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    ss_ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    def rel(kind, target):
        return '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="%s/%s" Target="%s"/></Relationships>' % (rel_base,kind,target)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as book:
        book.writestr("[Content_Types].xml", content_types)
        book.writestr("_rels/.rels", rel("officeDocument","xl/workbook.xml"))
        book.writestr("xl/workbook.xml", '<workbook xmlns="%s" xmlns:r="%s"><sheets><sheet name="明细" sheetId="1" r:id="rId1"/></sheets></workbook>' % (ss_ns,rel_base))
        book.writestr("xl/_rels/workbook.xml.rels", rel("worksheet","worksheets/sheet1.xml"))
        with book.open("xl/worksheets/sheet1.xml","w") as sheet:
            sheet.write(('<worksheet xmlns="%s"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols><col min="1" max="%d" width="22" customWidth="1"/></cols><sheetData>' % (ss_ns,len(headers))).encode())
            from itertools import chain
            for index, row in enumerate(chain([headers], rows),1):
                cells = []
                for col, value in enumerate(row):
                    ref = columns[col] + str(index)
                    if value is None:
                        cells.append('<c r="%s"/>' % ref)
                    elif type(value) in (int,float):
                        cells.append('<c r="%s"><v>%s</v></c>' % (ref,value))
                    else:
                        clean = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", str(value))[:32767]
                        cells.append('<c r="%s" t="inlineStr"><is><t xml:space="preserve">%s</t></is></c>' % (ref,escape(clean)))
                sheet.write(('<row r="%d">%s</row>' % (index,"".join(cells))).encode())
            sheet.write(b"</sheetData></worksheet>")
    return out.getvalue()


def party_statement(db, kind, party, start, end):
    """Build one counterparty's ledger at its own price and recognition date."""
    is_customer = kind == "customer"
    party_field = "client" if is_customer else "brand"
    price = "supply_cents" if is_customer else "cost_cents"
    total = "supply_total_cents" if is_customer else "cost_total_cents"
    refund = "ar_amount" if is_customer else "ap_amount"
    side = "ar" if is_customer else "ap"
    incurred = "客户应付" if is_customer else "我方应付"
    paid = "客户已付" if is_customer else "我方已付"
    # All interpolated identifiers above are a fixed whitelist. Party and dates remain bound values.
    sql = f"""
        WITH tx AS (
          SELECT c.occurred_on AS day, 0 AS sequence, '订单结算' AS kind, o.order_no, o.line_no,
                 o.group_code,o.sku,o.qty,o.{price} AS unit,COALESCE(o.{total},o.qty*o.{price}) AS amount,0 AS payment,
                 o.source_id AS ref
            FROM tr_recognition c JOIN tr_orders o ON o.id=c.order_id JOIN tr_groups g ON g.code=o.group_code
            WHERE c.side=:side AND g.{party_field}=:party
          UNION ALL
          SELECT MAX(c.occurred_on,r.occurred_on),1,'售后冲减',o.order_no,o.line_no,o.group_code,
                 o.sku,-r.qty,o.{price},-r.{refund},0,r.source_id
            FROM tr_refunds r JOIN tr_orders o ON o.id=r.order_id JOIN tr_groups g ON g.code=o.group_code
            JOIN tr_recognition c ON c.order_id=o.id AND c.side=:side
            WHERE g.{party_field}=:party
          UNION ALL
          SELECT v.paid_on,2,'款项核销',o.order_no,o.line_no,o.group_code,o.sku,NULL,NULL,0,a.amount,v.ref
            FROM tr_payments a JOIN tr_vouchers v ON v.ref=a.voucher JOIN tr_orders o ON o.id=a.order_id
            JOIN tr_groups g ON g.code=o.group_code WHERE v.side=:side AND v.party=:party AND g.{party_field}=:party
        )
    """
    params = {"party":party,"side":side,"start":start,"end":end}
    opening = db.execute(sql + "SELECT COALESCE(SUM(amount-payment),0) FROM tx WHERE day < :start",params).fetchone()[0]
    events = db.execute(sql + """SELECT * FROM tx WHERE day BETWEEN :start AND :end
                                  ORDER BY day,sequence,order_no,line_no,ref""",params)
    headers = ["单位","业务日期","类型","订单号","明细行","团次","SKU","件数",
               "约定供货单价（元）" if is_customer else "品牌约定结算单价（元）",
               incurred+"发生额（元）",paid+"（元）","未结余额（元）","来源单号"]
    rows = [[party,start,"期初余额",None,None,None,None,None,None,None,None,opening/100,None]]
    balance, charges, payments = opening,0,0
    for event in events:
        charges += event["amount"]
        payments += event["payment"]
        balance += event["amount"]-event["payment"]
        rows.append([party,event["day"],event["kind"],event["order_no"],event["line_no"],event["group_code"],
                     event["sku"],event["qty"],None if event["unit"] is None else event["unit"]/100,
                     event["amount"]/100,event["payment"]/100,balance/100,event["ref"]])
    count = len(rows)-1
    rows.append([party,end,"本期合计 / 期末余额",None,None,None,None,None,None,charges/100,payments/100,balance/100,None])
    return xlsx(headers,rows),count


def report_data(db, kind, start, end, balance_cutoff=None, party=None):
    import ads
    import trade
    if kind in ("customer","brand"):
        return party_statement(db,kind,party,start,end)
    if kind == "orders":
        records = trade.list_orders(db,{"start": start,"end": end,"group_code":party})
        for row in records:
            row["open_ar_cents"]=row["ar_cents"]-row["received_cents"]
            row["line_role"]={"sale":"销售","gift":"赠品"}.get(row.get("line_role"),row.get("line_role"))
        fields = ORDER_EXPORT
        monetary = {k for k,_ in fields if k.endswith("_cents")}
    elif kind == "ads":
        balance_cutoff = balance_cutoff or end
        report = ads.api(db,"GET","/report",{},{"date": end, "balance_date":balance_cutoff})
        records = report["clients"]
        fields = [("report_date","消耗截止日"),("balance_cutoff","余额查询截止日"),
                  ("balance_date","钱包最早快照日"),("asof_month_spend","报表查询月已完成日累计（元）")] + ADS_EXPORT + [("balance_observed_at","钱包最早采集时点（北京）")]
        records = [dict(r,report_date=end,balance_cutoff=balance_cutoff,
                        asof_month_spend=r["month_spend"] if balance_cutoff[:7]==end[:7] else 0) for r in records]
        monetary = ADS_MONEY | {"asof_month_spend"}
    else:
        raise ValueError("未知报表")
    rows = ([r.get(k) / 100 if k in monetary and r.get(k) is not None else r.get(k) for k,_ in fields] for r in records)
    return xlsx([label for _,label in fields],rows), len(records)


def content_hash(blob):
    # ZIP creation timestamps need not be stable. Compare data cells, not the ZIP container.
    with zipfile.ZipFile(io.BytesIO(blob)) as book:
        return hashlib.sha256(book.read("xl/worksheets/sheet1.xml")).hexdigest()


def revise_dirty(db, moment, limit=12, *, split=False):
    """Append a new immutable workbook only when user-visible cells changed."""
    revised = []
    stamp = moment.isoformat(timespec="seconds")
    queue = db.execute("""SELECT r.id,r.start_day,r.end_day,r.issue_day,d.reason
        FROM job_report_dirty d JOIN job_reports r ON r.id=d.report_id
        WHERE d.retry_at<=? ORDER BY r.issue_day DESC,r.id DESC LIMIT ?""",(stamp,limit)).fetchall()
    for item in queue:
        root = item["id"]
        if split:
            db.commit()
            db.execute("BEGIN")
            version = db.execute("PRAGMA data_version").fetchone()[0]
            if not db.execute("SELECT 1 FROM job_report_dirty WHERE report_id=?",(root,)).fetchone():
                continue
        latest = db.execute("""SELECT id,revision,content_hash FROM job_reports
            WHERE id=? OR origin_id=? ORDER BY revision DESC LIMIT 1""",(root,root)).fetchone()
        try:
            payload, count = report_data(db,"ads",item["start_day"],item["end_day"],item["issue_day"])
            new_hash = content_hash(payload)
            previous_hash = latest["content_hash"]
            backfill = previous_hash is None
            if backfill:
                old = db.execute("SELECT payload FROM job_reports WHERE id=?",(latest["id"],)).fetchone()
                previous_hash = content_hash(old[0])
            if split:
                db.commit()
                db.execute("BEGIN IMMEDIATE")
                # Never remove a pending correction if another writer committed during rendering.
                if db.execute("PRAGMA data_version").fetchone()[0] != version:
                    continue
            if backfill:
                db.execute("UPDATE job_reports SET content_hash=? WHERE id=?",(previous_hash,latest["id"]))
        except (ValueError, sqlite3.Error, KeyError, zipfile.BadZipFile) as err:
            if split:
                db.rollback()
                db.execute("BEGIN IMMEDIATE")
                if db.execute("PRAGMA data_version").fetchone()[0] != version:
                    continue
            retry_at = (moment+timedelta(minutes=5)).isoformat(timespec="seconds")
            db.execute("UPDATE job_report_dirty SET retry_at=?,error=? WHERE report_id=?",
                       (retry_at,str(err)[:250],root))
            continue
        if previous_hash != new_hash:
            rec = db.execute("""INSERT INTO job_reports
                (kind,start_day,end_day,issue_day,origin_id,revision,content_hash,state,reason,stamp,count,payload)
                VALUES('ads',?,?,?,?,?,?,'完成',?,?,?,?)""",
                (item["start_day"],item["end_day"],item["issue_day"],root,latest["revision"]+1,new_hash,
                 item["reason"],stamp,count,payload))
            revised.append(rec.lastrowid)
        db.execute("DELETE FROM job_report_dirty WHERE report_id=?",(root,))
    return revised


def generate(db, kind, start, end, key=None, balance_cutoff=None, party=None, *, start_write=None, retry_id=None):
    if kind not in ("orders","ads","customer","brand"):
        raise ValueError("未知报表")
    if parse_day(end) < parse_day(start):
        raise ValueError("结束日期应晚于或等于开始日期")
    if kind in ("customer","brand"):
        field = "client" if kind == "customer" else "brand"
        if not isinstance(party,str) or not db.execute(f"SELECT 1 FROM tr_groups WHERE {field}=?",(party,)).fetchone():
            raise ValueError("请选择一个已建档的往来单位")
    elif kind == "orders" and party:
        if not db.execute("SELECT 1 FROM tr_groups WHERE code=?",(party,)).fetchone():
            raise ValueError("所选团号不存在")
    else:
        party = ""
    if kind == "ads":
        start = end
    stamp = now().isoformat(timespec="seconds")
    def existing_report():
        if retry_id is not None:
            return db.execute("SELECT id,state,start_day,end_day FROM job_reports WHERE id=?",(retry_id,)).fetchone()
        if key:
            return db.execute("SELECT id,state,start_day,end_day FROM job_reports WHERE key=?",(key,)).fetchone()
    existing = existing_report()
    if existing and existing["state"] == "完成":
        return existing["id"]
    if existing:
        start, end = existing["start_day"], existing["end_day"]
    issue = key[4:] if kind=="ads" and key and re.fullmatch(r"ads:\d{4}-\d{2}-\d{2}",key) else None
    error = None
    try:
        blob,count = report_data(db,kind,start,end,balance_cutoff,party)
        digest = content_hash(blob) if issue else None
    except Exception as err:
        error = str(err)[:300]
    if start_write:
        start_write()
        existing = existing_report()
        if existing and existing["state"] == "完成":
            return existing["id"]
    if existing:
        report_id = existing["id"]
        db.execute("UPDATE job_reports SET key=COALESCE(key,?),attempts=attempts+1,stamp=? WHERE id=?",
                   (key,stamp,report_id))
    else:
        rec = db.execute("INSERT INTO job_reports(kind,start_day,end_day,key,state,stamp,party) VALUES(?,?,?,?,?,?,?)",
                         (kind,start,end,key,"生成中",stamp,party))
        report_id = rec.lastrowid
    if error is not None:
        db.execute("UPDATE job_reports SET state='失败',reason=?,payload=NULL WHERE id=?",(error,report_id))
    else:
        db.execute("""UPDATE job_reports SET state='完成',reason='',count=?,payload=?,issue_day=?,content_hash=?
            WHERE id=?""",(count,blob,issue,digest,report_id))
        if issue and start_write:
            # Corrections committed during the read snapshot must reach the daily revision worker.
            db.execute("INSERT OR IGNORE INTO job_report_dirty(report_id,reason) VALUES(?,?)",
                       (report_id,"重试后核对日报"))
    return report_id


def execute_due(db, moment=None, *, split=False):
    """Process oldest ungenerated reports first; a stopped worker catches up on restart."""
    moment = (moment or now()).astimezone(CST)
    db.execute("INSERT INTO job_worker VALUES(1,?) ON CONFLICT(id) DO UPDATE SET heartbeat=excluded.heartbeat",
               (moment.isoformat(timespec="seconds"),))
    def scheduled(*args, **kwargs):
        if not split:
            return generate(db,*args,**kwargs)
        db.commit()
        db.execute("BEGIN")
        writing = False

        def start_write():
            nonlocal writing
            if not writing:
                db.commit()
                db.execute("BEGIN IMMEDIATE")
                writing = True

        report_id = generate(db,*args,**kwargs,start_write=start_write)
        start_write()  # The completed-report fast path bypasses the callback.
        return report_id

    completed = []
    for task in db.execute("SELECT * FROM job_schedules WHERE enabled=1").fetchall():
        day = parse_day(task["next_day"])
        last = moment.date() if moment.strftime("%H:%M") >= task["at_time"] else moment.date()-timedelta(days=1)
        for _ in range(7):
            if day > last:
                break
            cutoff = (day-timedelta(days=task["lag_days"])).isoformat()
            key = "%s:%s" % (task["kind"],day)
            existing = db.execute("SELECT stamp,state FROM job_reports WHERE key=?", (key,)).fetchone()
            if existing and existing["state"] == "失败":
                attempted = datetime.fromisoformat(existing["stamp"])
                if moment - attempted < timedelta(minutes=5):
                    break
            report_id = scheduled(task["kind"],cutoff,cutoff,key,day.isoformat())
            state = db.execute("SELECT state FROM job_reports WHERE id=?",(report_id,)).fetchone()[0]
            if state != "完成":
                break
            completed.append(report_id)
            day += timedelta(days=1)
            updated = db.execute("""UPDATE job_schedules SET next_day=? WHERE kind=? AND enabled=1
                AND next_day=? AND lag_days=? AND at_time=?""",
                (day.isoformat(),task["kind"],(day-timedelta(days=1)).isoformat(),task["lag_days"],task["at_time"]))
            if not updated.rowcount:
                break
    for task in db.execute("SELECT * FROM job_group_schedules WHERE enabled=1 ORDER BY id").fetchall():
        start=parse_day(task["next_start"])
        for _ in range(7):
            if task["cadence"] == "month":
                next_start = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
            else:
                next_start = start + timedelta(days=task["period_days"])
            if (next_start.isoformat(),task["at_time"])>(moment.date().isoformat(),moment.strftime("%H:%M")):
                break
            key="group:%s:%s" % (task["id"],start)
            rid=scheduled("orders",start.isoformat(),(next_start-timedelta(days=1)).isoformat(),key,party=task["group_code"])
            if db.execute("SELECT state FROM job_reports WHERE id=?",(rid,)).fetchone()[0]!="完成":
                break
            completed.append(rid)
            if task["cadence"] == "once":
                db.execute("UPDATE job_group_schedules SET enabled=0 WHERE id=?", (task["id"],))
                break
            updated = db.execute("""UPDATE job_group_schedules SET next_start=? WHERE id=? AND next_start=?
                AND enabled=1 AND at_time=?""",(next_start.isoformat(),task["id"],start.isoformat(),task["at_time"]))
            if not updated.rowcount:
                break
            start=next_start
    if split:
        db.commit()
    return completed + revise_dirty(db,moment,split=split)


def scan_feed(db, folder, *, split=False):
    """Read immutable UTF-8 CSV drops from a server-managed, explicitly configured directory."""
    import audit_log
    tracing=split and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='erp_trace'").fetchone()
    directory = Path(folder)
    if not directory.is_dir():
        raise ValueError("接入目录不可用")
    for kind in ("accounts","stock","orders","retail","refunds","payments","spend","wallets"):
        source = directory / kind
        if not source.is_dir() or source.is_symlink():
            continue
        pending = 0
        for file in sorted(source.glob("*.csv")):
            if not file.is_file() or file.is_symlink():
                continue
            fingerprint = ""
            context={"PATH_INFO":"worker/import","erp.info":{"kind":kind,"filename":file.name[:120]}}
            audit_log.identify(context,"后台文件任务")
            try:
                stat = file.stat()
                fingerprint = f"{stat.st_mtime_ns}:{stat.st_size}"
                seen = db.execute("SELECT mtime_ns,bytes FROM job_feed_seen WHERE kind=? AND filename=?",
                                  (kind,file.name)).fetchone()
                if seen and tuple(seen)==(stat.st_mtime_ns,stat.st_size):
                    continue
                failure = db.execute("SELECT digest,stamp FROM job_feed_failures WHERE kind=? AND filename=?",
                                     (kind,file.name)).fetchone()
                if (failure and failure["digest"]==fingerprint
                    and now()-datetime.fromisoformat(failure["stamp"])<timedelta(minutes=5)):
                    continue
                if pending >= 10:
                    break
                pending += 1
                if stat.st_size > LIMIT:
                    raise ValueError("文件超过 3 MiB")
                raw = file.read_text(encoding="utf-8-sig")
                prepared=prepare_csv(kind,raw)
                context["erp.info"]["sha256"]=hashlib.sha256(raw.encode()).hexdigest()
                if split:
                    db.execute("BEGIN IMMEDIATE")
                if tracing:
                    audit_log.begin(db,context)
                # Timestamped wallet feeds have their own chronological conflict checks.
                guarded=kind=="spend" or (kind=="wallets" and any(not r.get("observed_at") for _,r in prepared))
                receipt=import_rows(db,kind,raw,"目录 / " + file.name[:120],
                                    guard=guarded,prepared=prepared,actor="后台文件任务")
                if tracing:
                    audit_log.finish(db,context,receipt)
                db.execute("""INSERT INTO job_feed_seen VALUES(?,?,?,?) ON CONFLICT(kind,filename)
                              DO UPDATE SET mtime_ns=excluded.mtime_ns,bytes=excluded.bytes""",
                           (kind,file.name,stat.st_mtime_ns,stat.st_size))
                db.execute("DELETE FROM job_feed_failures WHERE kind=? AND filename=?", (kind,file.name))
            except (ValueError,UnicodeError,OSError) as err:
                if split:
                    db.rollback()
                if tracing:
                    import batch_guard
                    audit_log.event(db,context,"conflict" if isinstance(err,batch_guard.Conflict) else "rejected")
                db.execute("""INSERT INTO job_feed_failures VALUES(?,?,?,?,?) ON CONFLICT(kind,filename)
                              DO UPDATE SET digest=excluded.digest,stamp=excluded.stamp,reason=excluded.reason""",
                           (kind,file.name,fingerprint,now().isoformat(timespec="seconds"),str(err)[:300]))
            if split:
                db.commit()


def state(db):
    import notifications
    listing = lambda sql: [dict(row) for row in db.execute(sql)]
    worker = db.execute("SELECT heartbeat FROM job_worker WHERE id=1").fetchone()
    heartbeat = worker[0] if worker else None
    recent = bool(worker and now()-datetime.fromisoformat(heartbeat)<timedelta(minutes=3))
    imports = listing("""SELECT i.id,i.kind,i.source,i.stamp,i.count,d.summary,d.actor,d.reason,d.revision_id
        FROM job_imports i LEFT JOIN job_import_details d ON d.import_id=i.id ORDER BY i.id DESC LIMIT 50""")
    for batch in imports:
        if batch["summary"]:
            batch["summary"] = json.loads(batch["summary"])
    return {"schedules":listing("SELECT * FROM job_schedules ORDER BY kind"),
            "reports":listing("""SELECT r.id,r.kind,r.start_day,r.end_day,r.state,r.reason,r.stamp,r.attempts,
                r.count,r.party,r.issue_day,r.origin_id,r.revision FROM job_reports r
                WHERE NOT EXISTS (SELECT 1 FROM job_reports n WHERE n.origin_id=COALESCE(r.origin_id,r.id)
                AND n.revision>r.revision) ORDER BY r.id DESC LIMIT 80"""),
            "pending_revisions":db.execute("SELECT COUNT(*) FROM job_report_dirty").fetchone()[0],
            "revision_errors":listing("SELECT report_id,error FROM job_report_dirty WHERE error<>'' ORDER BY report_id DESC LIMIT 10"),
            "parties":{"customer":[r[0] for r in db.execute("SELECT DISTINCT client FROM tr_groups ORDER BY client")],
                       "brand":[r[0] for r in db.execute("SELECT DISTINCT brand FROM tr_groups ORDER BY brand")]},
            "groups":[r[0] for r in db.execute("SELECT code FROM tr_groups ORDER BY code")],
            "imports":imports,
            "failures":listing("SELECT kind,filename,stamp,reason FROM job_feed_failures ORDER BY stamp DESC LIMIT 10"),
            "worker_online": recent,"heartbeat": heartbeat,
            "notifications":notifications.status(db),
            "feed_configured":bool(os.getenv("ERP_FEED_DIR")),"today":now().date().isoformat()}


def api(db, method, path, data, query, *, start_write=None, prepared=None):
    if method == "GET":
        if path in ("/","/state",""):
            return state(db)
        if path == "/import-changes":
            batch_id = query.get("id")
            if not isinstance(batch_id,str) or not re.fullmatch("[0-9]{1,18}",batch_id):
                raise ValueError("请指定导入批次编号")
            return {"rows":[dict(r) for r in db.execute("""SELECT line,account_id,day,old_spend,old_eligible,spend,eligible
                FROM job_spend_changes WHERE import_id=? ORDER BY line""",(int(batch_id),))]}
        if path == "/group-schedules":
            return {"rows":[dict(r) for r in db.execute("SELECT * FROM job_group_schedules ORDER BY id")]}
        if path == "/template":
            return template(query.get("kind"))
        history = re.fullmatch(r"/reports/(\d+)/history",path)
        if history:
            origin = db.execute("SELECT COALESCE(origin_id,id) FROM job_reports WHERE id=?",
                                (history[1],)).fetchone()
            if not origin:
                raise ValueError("报表不存在")
            return {"versions":[dict(r) for r in db.execute("""SELECT id,revision,stamp,count,reason,state,
                issue_day,end_day FROM job_reports WHERE id=? OR origin_id=? ORDER BY revision DESC""",
                (origin[0],origin[0]))]}
        match = re.fullmatch(r"/reports/(\d+)/download",path)
        if match:
            row = db.execute("SELECT * FROM job_reports WHERE id=?", (match[1],)).fetchone()
            if not row or row["state"] != "完成":
                raise ValueError("未找到可下载的报表")
            label = "内部订单明细" if row["kind"]=="orders" else NAMES[row["kind"]]
            if row["party"]:
                label += "_" + re.sub(r'[^一-鿿\w.-]', "_", row["party"])[:60]
            suffix = "_V%d" % row["revision"] if row["issue_day"] else ""
            name = "%s_%s_%s%s.xlsx" % (label,row["start_day"],row["end_day"],suffix)
            return {"filename":name,"content":base64.b64encode(row["payload"]).decode("ascii")}
    if method == "POST":
        retry = re.fullmatch(r"/reports/(\d+)/retry",path)
        if retry:
            row = db.execute("SELECT id,state,key,kind,start_day,end_day,party FROM job_reports WHERE id=?", (retry[1],)).fetchone()
            if not row:
                raise ValueError("找不到报表")
            if row["state"]=="完成":
                return {"id":row["id"],"state":"完成","reason":""}
            key = row["key"] or "retry:%s" % row["id"]
            cutoff = key[4:] if re.fullmatch(r"ads:\d{4}-\d{2}-\d{2}",key) else None
            rid = generate(db,row["kind"],row["start_day"],row["end_day"],key,cutoff,row["party"],start_write=start_write,retry_id=row["id"])
            state_row = db.execute("SELECT id,state,reason FROM job_reports WHERE id=?", (rid,)).fetchone()
            return dict(state_row)
        if path == "/import":
            return import_rows(db,data.get("kind"),data.get("text"),"手工 / " + str(data.get("filename") or "粘贴文本")[:100],
                               actor=data.get("_actor","手工导入"), revision_id=data.get("revision_id"),
                               revision_reason=data.get("revision_reason"),guard=bool(data.get("_guard")),prepared=prepared,
                               preview=data.get("preview") is True,preview_token=data.get("preview_token"))
        if path == "/generate":
            kind = data.get("kind")
            start = data.get("start") or data.get("end")
            key = data.get("request_id")
            if key and (not isinstance(key,str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,100}",key)):
                raise ValueError("请求编号无效")
            if kind=="orders" and data.get("group_code"):
                data=dict(data,party=data["group_code"])
            key = ("manual:%s:%s:%s:%s:%s" % (kind,data.get("party") or "",start,data.get("end"),key)) if key else None
            rid = generate(db, kind, start, data.get("end"), key, party=data.get("party"),start_write=start_write)
            rec = db.execute("SELECT state,reason FROM job_reports WHERE id=?", (rid,)).fetchone()
            return {"id":rid,**dict(rec)}
        if path == "/group-schedules":
            group=data.get("group_code")
            if not db.execute("SELECT 1 FROM tr_groups WHERE code=?",(group,)).fetchone():
                raise ValueError("团号不存在")
            first=parse_day(data.get("first_day")).isoformat()
            cadence = data.get("cadence", "days")
            if cadence not in ("month", "days", "once"):
                raise ValueError("未知账期周期")
            if cadence == "month" and parse_day(first).day != 1:
                raise ValueError("自然月账期须从月初开始")
            days = 1 if cadence == "month" else data.get("period_days")
            clock=data.get("at_time")
            enabled=data.get("enabled",True)
            if type(days)!=int or not 1<=days<=366 or type(enabled)!=bool or not isinstance(clock,str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]",clock):
                raise ValueError("账期为 1 至 366 天，时间为 HH:MM，启用值为布尔型")
            db.execute("""INSERT INTO job_group_schedules(group_code,first_day,period_days,at_time,next_start,enabled,cadence)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(group_code,first_day,period_days,cadence) DO UPDATE SET
                at_time=excluded.at_time,enabled=excluded.enabled""",(group,first,days,clock,first,enabled,cadence))
            return {"ok":True}
        if path == "/schedule":
            kind = data.get("kind")
            when = data.get("at_time")
            enabled = data.get("enabled")
            if kind not in ("orders","ads") or not isinstance(when,str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]",when) or type(enabled) != bool:
                raise ValueError("定时参数无效")
            old = db.execute("SELECT enabled,lag_days FROM job_schedules WHERE kind=?", (kind,)).fetchone()
            lag = data.get("lag_days",old["lag_days"])
            if type(lag)!=int or lag not in (1,2) or (kind=="orders" and lag!=1):
                raise ValueError("广告消耗截止日期可选昨日或前天")
            if not old[0] and enabled:
                db.execute("UPDATE job_schedules SET next_day=? WHERE kind=?", (now().date().isoformat(),kind))
            db.execute("UPDATE job_schedules SET at_time=?,enabled=?,lag_days=? WHERE kind=?",
                       (when,int(enabled),lag,kind))
            return {"saved":True}
    raise ValueError("未知的数据任务请求")
