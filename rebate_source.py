"""Read-only Ocean Engine rebate task downloads. No ad changes or ledger writes."""
import csv
from contextlib import closing
from datetime import datetime
import hashlib
import http.client
import io
import json
import os
import re
import time
from urllib.parse import urlencode
import zipfile

import ad_profit
import ads
import material_tags

HOST = "api.oceanengine.com"
PATH = "/open_api/2/file/rebate/common_download/download_file/"
LIMIT = 4 * 1024 * 1024
FIELDS = ("day", "account_id", "material_id", "cost", "quality", "first")


class InvalidReport(ValueError):
    """Only these controlled messages may be shown in job history."""


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS ad_rebate_files (
            digest TEXT PRIMARY KEY, evidence TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS ad_rebate_tasks (
            id INTEGER PRIMARY KEY, client TEXT NOT NULL REFERENCES ad_clients(client),
            agent_id TEXT NOT NULL, task_id TEXT NOT NULL, reference TEXT NOT NULL,
            actor TEXT NOT NULL, mapping TEXT NOT NULL, created_at TEXT NOT NULL,
            state TEXT NOT NULL, started INTEGER, finished_at TEXT, error TEXT,
            file_hash TEXT, digest TEXT REFERENCES ad_rebate_files(digest), summary TEXT
        );
        CREATE INDEX IF NOT EXISTS ix_rebate_client ON ad_rebate_tasks(client,id);
        CREATE INDEX IF NOT EXISTS ix_rebate_queue ON ad_rebate_tasks(state,id);
        CREATE TABLE IF NOT EXISTS ad_rebate_proofs (
            version TEXT NOT NULL REFERENCES ad_profit_snapshots(version),
            batch_id INTEGER NOT NULL REFERENCES ad_rebate_tasks(id),
            actor TEXT NOT NULL, created_at TEXT NOT NULL,
            PRIMARY KEY(version,batch_id)
        );
    """)


def _stamp():
    return datetime.now(ads.SHANGHAI).isoformat(timespec="seconds")


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _hash(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def _config():
    # No defaults for report-specific fields. Only the operator can confirm this contract.
    agent = os.getenv("ERP_REBATE_AGENT_ID", "")
    if not re.fullmatch("[1-9][0-9]{0,29}", agent):
        raise InvalidReport("服务端尚未配置返点代理商 ID")
    try:
        cfg = json.loads(os.getenv("ERP_REBATE_MAPPING", ""))
        cols = cfg["columns"]
        if (set(cfg) != {"columns", "unit", "quality", "first", "encoding"} or
                cfg["unit"] not in ("yuan", "fen") or cfg["encoding"] not in ("utf-8-sig", "gb18030") or
                not isinstance(cols, dict) or set(cols) != set(FIELDS) or
                len(set(cols.values())) != len(FIELDS)):
            raise ValueError
        values = list(cols.values())
        for flag in ("quality", "first"):
            labels = cfg[flag]
            if not isinstance(labels, dict) or set(labels) != {"yes", "no"} or labels["yes"] == labels["no"]:
                raise ValueError
            values.extend(labels.values())
        for item in values:
            if (not isinstance(item, str) or not item.strip() or item != item.strip() or len(item)>100 or
                    re.search(r"[\x00-\x1f]|前测|画风|未知|待确认|未确认|待定|未认定|unknown|pending|diagnosis", item, re.I) or
                    item.casefold() in ("null","n/a","none","-","--","待核实")):
                raise ValueError
    except (KeyError, TypeError, ValueError, RecursionError):
        raise InvalidReport("请先按返点任务原件核实列名、金额单位及两个标签的明确取值，并配置服务端映射") from None
    return agent, cfg


def _download(agent, task):
    token = os.getenv("ERP_REBATE_ACCESS_TOKEN", "")
    if not re.fullmatch(r"[!-~]{1,8192}", token):
        raise InvalidReport("Worker 未配置有效的返点授权")
    # HTTPSConnection never follows redirects or reads proxy settings. No URL from input.
    with closing(http.client.HTTPSConnection(HOST, timeout=15)) as conn:
        conn.request("GET", PATH+"?"+urlencode({"agent_id":agent, "task_id":task}),
                     headers={"Access-Token": token, "Accept-Encoding": "identity"})
        with closing(conn.getresponse()) as response:
            if response.status != 200:
                raise InvalidReport(f"下载失败，HTTP {response.status}。请核实授权与任务状态")
            if response.getheader("Content-Encoding", "identity").lower() != "identity":
                raise InvalidReport("响应传输编码不支持，请核对文件格式")
            raw = response.read(LIMIT+1)
            if len(raw)>LIMIT or not raw:
                raise InvalidReport("文件为空或超过 4 MiB")
            if "json" in response.getheader("Content-Type", "").lower() or raw.lstrip().startswith((b"{",b"[")):
                raise InvalidReport("平台返回 JSON，未取得明细文件。请核实权限、任务完成状态及结果格式")
            return raw


def _csv(raw, cfg):
    if raw.startswith(b"PK"):
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                entries = z.infolist()
                if (len(entries)!=1 or not entries[0].filename.lower().endswith(".csv")
                        or entries[0].file_size>LIMIT or entries[0].flag_bits & 1
                        or entries[0].compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                    raise InvalidReport("仅支持单个未加密 CSV 的 ZIP，解压后最多 4 MiB")
                with z.open(entries[0]) as stream:
                    raw = stream.read(LIMIT+1)
        except (zipfile.BadZipFile, EOFError, RuntimeError):
            raise InvalidReport("无法读取返点 ZIP 文件") from None
    if not raw or len(raw)>LIMIT or b"\x00" in raw:
        raise InvalidReport("仅支持非空 CSV 文件，最多 4 MiB")
    try:
        text = raw.decode(cfg["encoding"])
    except UnicodeError:
        raise InvalidReport("文件与已核对的编码不符") from None
    return csv.reader(io.StringIO(text, newline=""), strict=True)


def _amount(text, unit):
    if not re.fullmatch(r"[0-9]{1,14}" + (r"(?:\.[0-9]{1,2})?" if unit=="yuan" else ""), text):
        raise InvalidReport("素材消耗金额格式与配置单位不符")
    major, _, minor = text.partition(".")
    amount = int(major) if unit=="fen" else int(major)*100+int(minor.ljust(2,"0"))
    if amount>ads.MAX_CENTS:
        raise InvalidReport("素材消耗金额超限")
    return amount


def _label(text, mapping):
    if text == mapping["yes"]:
        return True
    if text == mapping["no"]:
        return False
    raise InvalidReport("优质或首发标签未明确认定，请核实返点任务原件")


def parse(raw, cfg):
    reader = _csv(raw, cfg)
    try:
        columns = next(reader, [])
        titles = cfg["columns"]
        if (not columns or len(columns)>200 or len(set(columns))!=len(columns) or
                not set(titles.values()).issubset(columns) or
                any(re.search("前测|画风|diagnosis", c, re.I) for c in columns)):
            raise InvalidReport("表头与映射不符、存在重名列或前测字段，请核对正式返点文件")
        indices = [columns.index(titles[k]) for k in FIELDS]
        unique = {}
        count = 0
        for record in reader:
            if not record:
                continue
            count += 1
            if len(record)!=len(columns) or count>30000:
                raise InvalidReport("明细列数不一致或超过 30000 行")
            day, account, material, cost, quality, first = [record[n].strip() for n in indices]
            try:
                ads.asday(day)
            except ValueError:
                raise InvalidReport("文件日期须为 YYYY-MM-DD") from None
            if not all(re.fullmatch("[0-9]{1,40}", x) for x in (account, material)):
                raise InvalidReport("账户与素材 ID 须为完整数字文本，不能使用科学计数法")
            key = (account, day, material)
            row = dict(account_id=account, day=day, material_id=material,
                       cost_cents=_amount(cost, cfg["unit"]), quality=_label(quality,cfg["quality"]),
                       first=_label(first,cfg["first"]))
            if unique.setdefault(key, row)!=row:
                raise InvalidReport("同日同账户的一份素材记录存在不同金额或标签")
    except csv.Error:
        raise InvalidReport("CSV 格式错误") from None
    if not unique:
        raise InvalidReport("任务没有可用明细，请勿当作零消耗")
    return [unique[k] for k in sorted(unique)], count-len(unique)


def _production(db):
    return os.getenv("ERP_DEMO")!="1" and bool(db.execute(
        "SELECT 1 FROM erp_settings WHERE key='mode' AND value='production'").fetchone())


def _list(db, client, version):
    # Never return the file, access token, agent ID, or the complete field mapping.
    sql = """SELECT t.id,t.task_id,t.reference,t.actor,t.created_at,t.state,t.finished_at,
                    t.error,t.file_hash,t.digest,t.summary FROM ad_rebate_tasks t """
    if version is not None:
        if not isinstance(version,str) or not re.fullmatch("[0-9a-f]{64}",version):
            raise ValueError("核算版本格式有误")
        rows = db.execute(sql+"""JOIN ad_rebate_proofs p ON p.batch_id=t.id
            WHERE t.client=? AND p.version=? ORDER BY t.id DESC""", (client,version))
    else:
        rows = db.execute(sql+"WHERE t.client=? ORDER BY t.id DESC LIMIT 50", (client,))
    result = []
    for item in rows:
        r = dict(item)
        if r["summary"]:
            r["summary"] = json.loads(r["summary"])
        result.append(r)
    return result


def api(db, method, data, who):
    if not _production(db) or who["role"] not in ("admin","finance") or (method=="POST" and who["role"]!="admin"):
        from server import ResponseError
        raise ResponseError(403, "无权使用返点采集通道")
    client = ads.required(data,"client","客户")
    if not db.execute("SELECT 1 FROM ad_accounts WHERE client=?", (client,)).fetchone():
        raise ValueError("该客户尚未登记广告账户")
    if method=="GET":
        reason = ""
        try:
            _config()
        except InvalidReport as err:
            reason = str(err)
        return dict(configured=not reason, message=reason, rows=_list(db,client,data.get("version")))
    if method!="POST" or set(data)-{"client","task_id","reference","confirmed","_actor"}:
        raise ValueError("仅接受已核对的返点任务编号、客户和依据")
    if data.get("confirmed") is not True:
        raise ValueError("请确认任务为正式返点激励明细，且已核实考核口径")
    task = ads.required(data,"task_id","任务 ID")
    ref = ads.required(data,"reference","政策或任务依据")
    if not re.fullmatch("[A-Za-z0-9_-]{1,160}", task) or re.search("前测|画风|diagnosis",ref,re.I):
        raise ValueError("请核对正式返点任务 ID 和政策依据，不能使用前测结果")
    agent, cfg = _config()
    old = db.execute("""SELECT id,reference,state FROM ad_rebate_tasks
        WHERE client=? AND agent_id=? AND task_id=? AND state!='failed' ORDER BY id DESC LIMIT 1""",
        (client,agent,task)).fetchone()
    if old:
        if old["reference"]!=ref:
            raise ValueError("相同任务已有不同依据，请核实原任务")
        return dict(id=old["id"],state=old["state"],duplicate=True)
    rid = db.execute("""INSERT INTO ad_rebate_tasks(client,agent_id,task_id,reference,actor,mapping,created_at,state)
        VALUES(?,?,?,?,?,?,?,'queued')""", (client,agent,task,ref,who["name"],_json(cfg),_stamp())).lastrowid
    return dict(id=rid,state="queued",duplicate=False)


def _stage(db, job, rows, duplicates, raw):
    # A single agent report may include multiple clients. Persist only explicitly selected accounts.
    accounts = dict(db.execute("SELECT account_id,start_date FROM ad_accounts WHERE client=?", (job["client"],)))
    selected = [r for r in rows if r["account_id"] in accounts]
    if not selected or any(r["day"] < accounts[r["account_id"]] for r in selected):
        raise InvalidReport("该客户没有匹配的明细，或素材日期早于账户启用日")
    total = sum(r["cost_cents"] for r in selected)
    if total>2**53-1:
        raise InvalidReport("汇总金额超过安全范围，请缩小文件范围")
    summary = material_tags.calculate(selected,total)
    days = [r["day"] for r in selected]
    summary.update(start=min(days),end=max(days),accounts=len({r["account_id"] for r in selected}),
                   excluded=len(rows)-len(selected),duplicates=duplicates)
    content = _json(selected)
    digest = _hash(content)
    db.execute("INSERT OR IGNORE INTO ad_rebate_files VALUES(?,?)",(digest,content))
    db.execute("""UPDATE ad_rebate_tasks SET state='ready',finished_at=?,file_hash=?,digest=?,summary=?
                  WHERE id=?""", (_stamp(),_hash(raw),digest,_json(summary),job["id"]))


def _authorized(db, job):
    return bool(db.execute("""SELECT 1 FROM erp_users u LEFT JOIN erp_disabled_users d ON u.id=d.user_id
        WHERE u.name=? AND u.role='admin' AND d.user_id IS NULL""", (job["actor"],)).fetchone())


def process_one(db):
    if not _production(db):
        return False
    if not db.execute("""SELECT 1 FROM ad_rebate_tasks
        WHERE state='queued' OR (state='running' AND started<?) LIMIT 1""",(int(time.time())-180,)).fetchone():
        return False
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""UPDATE ad_rebate_tasks SET state='failed',finished_at=?,error='下载中断，请核实任务后重试'
                      WHERE state='running' AND started<?""",(_stamp(),int(time.time())-180))
        job = db.execute("SELECT * FROM ad_rebate_tasks WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
        if not job:
            return False
        db.execute("UPDATE ad_rebate_tasks SET state='running',started=? WHERE id=?",(int(time.time()),job["id"]))
    try:
        agent, cfg = _config()
        if agent!=job["agent_id"] or _json(cfg)!=job["mapping"] or not _authorized(db,job):
            raise InvalidReport("提交人权限、代理商或映射已变更，请重新核对")
        raw = _download(agent,job["task_id"])
        rows, duplicates = parse(raw,cfg)
        with db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM ad_rebate_tasks WHERE id=? AND state='running'", (job["id"],)).fetchone():
                return True
            if not _authorized(db,job) or not _production(db):
                raise InvalidReport("提交人权限或环境已变更，请重新核对")
            _stage(db,job,rows,duplicates,raw)
        return True
    except InvalidReport as err:
        message = str(err)
    except Exception:
        # Do not expose URLs, headers, credentials or upstream response contents.
        message = "下载或校验未完成，请核实网络、授权及任务格式"
    with db:
        db.execute("""UPDATE ad_rebate_tasks SET state='failed',error=?,finished_at=?
                      WHERE id=? AND state='running'""", (message,_stamp(),job["id"]))
    return True


def run_once():
    import server
    if server.demo_mode():
        return False
    with closing(server.connect()) as db:
        return process_one(db)


def profit(db, data, *, save=False):
    """Bind this preview to a frozen task and recheck against the live ledger on save."""
    if not _production(db) or any(k in data for k in ("material_rows","quality_bps","first_bps")):
        raise ValueError("正式返点批次不能混用其他来源的素材数据")
    batch = ads.cents(data.get("rebate_batch"),"批次编号",1,2**53-1)
    client = ads.required(data,"client","客户")
    job = db.execute("""SELECT t.*,f.evidence FROM ad_rebate_tasks t
        JOIN ad_rebate_files f ON f.digest=t.digest WHERE t.id=? AND t.client=? AND t.state='ready'""",
        (batch,client)).fetchone()
    if not job or _hash(job["evidence"])!=job["digest"]:
        raise ValueError("返点批次不可用，请核对客户、批次状态与明细摘要")
    start,end = (ads.asday(data.get(k)).isoformat() for k in ("start","end"))
    keys = set(ad_profit._scope(data).get("account_ids",[]))
    if data.get("account_id"):
        keys = {ads.required(data,"account_id")}
    product = data.get("product","")
    ids = {key for key, name in db.execute("""SELECT account_id,product FROM ad_accounts
        WHERE client=? AND start_date<=?""", (client,end))
        if (not keys or key in keys) and (not product or product==name)}
    rows = [r for r in json.loads(job["evidence"]) if r["account_id"] in ids and start<=r["day"]<=end]
    if not rows:
        raise ValueError("所选日期和账户没有返点明细")
    pairs = {(r["account_id"],r["day"]) for r in rows}
    for account, day in db.execute("""SELECT s.account_id,s.date FROM ad_spend s JOIN ad_accounts a
           ON s.account_id=a.account_id WHERE a.client=? AND s.date BETWEEN ? AND ?""", (client,start,end)):
        if account in ids and (account,day) not in pairs:
            raise ValueError(f"{day} 账户尾号 {account[-4:]} 缺少明细，即使零消耗也须有明确来源")
    payload = dict(data,material_rows=rows)
    result = ad_profit.preview(db,payload)
    # Bind even two tasks with identical material totals to separate approval requests.
    if result["version"]:
        token = _hash(_json([result["version"],batch,job["digest"]]))
        if save:
            if token!=data.get("version"):
                raise ValueError("核算版本已变化，请重新试算后再保存")
            result = ad_profit.save(db,dict(payload,version=result["version"]))
            db.execute("""INSERT OR IGNORE INTO ad_rebate_proofs VALUES(?,?,?,?)""",
                       (result["version"],batch,data["_actor"],_stamp()))
        else:
            result["version"] = token
    elif save:
        if result.get("policy_pending"):
            raise ValueError("参照期零消耗，政策待确认，仅可试算")
        raise ValueError("账本明细不完整，请补齐后再试算")
    result["rebate_source"] = dict(id=batch,task_id=job["task_id"],reference=job["reference"],
                                   digest=job["digest"],file_hash=job["file_hash"])
    return result
