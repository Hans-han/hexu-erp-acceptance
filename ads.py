"""Advertising account reporting. Monetary amounts use integer fen, rates use basis points."""
from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import json
import prepayments


SHANGHAI = timezone(timedelta(hours=8))
DAY = timedelta(days=1)
MAX_CENTS = 10 ** 13


def today():
    return datetime.now(SHANGHAI).date()


def required(data, key, label=None):
    value = data.get(key)
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 160:
        raise ValueError(f"请填写有效的{label or key}（最多 160 字）")
    return value.strip()


def asday(value):
    try:
        day = date.fromisoformat(value)
        if day.isoformat() != value or day < date(2000, 1, 1) or day > date(2199, 12, 31):
            raise ValueError
        return day
    except (ValueError, TypeError):
        raise ValueError("日期须为 YYYY-MM-DD（2000 至 2199 年）") from None


def cents(value, label="金额", lower=0, upper=MAX_CENTS):
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"{label}须在允许范围内，以整数分传入")
    return value


def rounded(value):
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS ad_clients (
        client TEXT PRIMARY KEY, low_balance INTEGER NOT NULL DEFAULT 100000,
        low_days INTEGER NOT NULL DEFAULT 3
    );
    CREATE TABLE IF NOT EXISTS ad_accounts (
        account_id TEXT PRIMARY KEY, client TEXT NOT NULL REFERENCES ad_clients(client),
        wallet_id TEXT NOT NULL, product TEXT NOT NULL, start_date TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS ix_ad_wallet ON ad_accounts(wallet_id);
    CREATE TABLE IF NOT EXISTS ad_spend (
        account_id TEXT NOT NULL REFERENCES ad_accounts(account_id), date TEXT NOT NULL,
        spend INTEGER NOT NULL CHECK(spend>=0), eligible INTEGER NOT NULL CHECK(eligible BETWEEN 0 AND spend),
        PRIMARY KEY(account_id,date)
    );
    CREATE INDEX IF NOT EXISTS ix_ad_spend_date ON ad_spend(date);
    CREATE TABLE IF NOT EXISTS ad_wallets (
        wallet_id TEXT NOT NULL, date TEXT NOT NULL, balance INTEGER NOT NULL CHECK(balance>=0),
        observed_at TEXT, PRIMARY KEY(wallet_id,date)
    );
    CREATE TABLE IF NOT EXISTS ad_policies (
        policy_id TEXT PRIMARY KEY, client TEXT NOT NULL REFERENCES ad_clients(client),
        product TEXT NOT NULL, name TEXT NOT NULL, start_date TEXT NOT NULL, end_date TEXT NOT NULL,
        mode TEXT NOT NULL CHECK(mode IN ('flat','progressive')), tiers TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS ad_policy_terms (
        policy_id TEXT PRIMARY KEY REFERENCES ad_policies(policy_id), family_id TEXT NOT NULL, version_no INTEGER NOT NULL,
        previous_id TEXT UNIQUE REFERENCES ad_policies(policy_id), layer TEXT NOT NULL, cycle TEXT NOT NULL,
        combination TEXT NOT NULL, component TEXT NOT NULL, basis TEXT NOT NULL, ratio_bps INTEGER NOT NULL,
        cap INTEGER, reference TEXT NOT NULL, account_ids TEXT NOT NULL, UNIQUE(family_id,version_no)
    );
    CREATE TABLE IF NOT EXISTS ad_policy_criteria (
        policy_id TEXT PRIMARY KEY REFERENCES ad_policies(policy_id),
        pooled_clients TEXT NOT NULL, metric TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS ad_metric_snapshots (
        policy_id TEXT NOT NULL REFERENCES ad_policy_criteria(policy_id),
        date TEXT NOT NULL, value INTEGER NOT NULL CHECK(value>=0), reference TEXT NOT NULL,
        PRIMARY KEY(policy_id,date)
    );
    CREATE TABLE IF NOT EXISTS ad_wallet_allocations(
        wallet_id TEXT NOT NULL, effective_on TEXT NOT NULL, revision INTEGER NOT NULL,
        shares TEXT NOT NULL, reference TEXT NOT NULL,
        PRIMARY KEY(wallet_id,effective_on,revision)
    );
    CREATE TABLE IF NOT EXISTS ad_confirmations (
        policy_id TEXT NOT NULL REFERENCES ad_policies(policy_id), month TEXT NOT NULL, amount INTEGER NOT NULL,
        PRIMARY KEY(policy_id,month)
    );
    CREATE TABLE IF NOT EXISTS ad_advances (
        ref TEXT PRIMARY KEY, client TEXT NOT NULL REFERENCES ad_clients(client), date TEXT NOT NULL,
        due TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount>0), owner TEXT
    );
    CREATE TABLE IF NOT EXISTS ad_repayments (
        ref TEXT PRIMARY KEY, advance_ref TEXT NOT NULL REFERENCES ad_advances(ref),
        date TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount>0)
    );
    CREATE INDEX IF NOT EXISTS ix_ad_repayments ON ad_repayments(advance_ref);
    """)
    if "observed_at" not in {row[1] for row in db.execute("PRAGMA table_info(ad_wallets)")}:
        db.execute("ALTER TABLE ad_wallets ADD COLUMN observed_at TEXT")
    prepayments.init(db)
    if "account_id" not in {r[1] for r in db.execute("PRAGMA table_info(ad_advances)")}:
        db.execute("ALTER TABLE ad_advances ADD COLUMN account_id TEXT REFERENCES ad_accounts(account_id)")
    if "owner" not in {row[1] for row in db.execute("PRAGMA table_info(ad_advances)")}:
        db.execute("ALTER TABLE ad_advances ADD COLUMN owner TEXT")


def ensure_client(db, client):
    if not db.execute("SELECT 1 FROM ad_clients WHERE client=?", (client,)).fetchone():
        raise ValueError("客户尚未登记广告账户")


def insert_once(db, table, columns, values):
    # All table and column names here are internal constants.
    old = db.execute(f"SELECT {','.join(columns)} FROM {table} WHERE {columns[0]}=?",
                     (values[0],)).fetchone()
    if old:
        if tuple(old) != tuple(values):
            raise ValueError("该编号已有不同记录，请核对编号和原数据")
        return {"ok": True, "duplicate": True}
    placeholders = ",".join("?" for _ in columns)
    db.execute(f"INSERT INTO {table} ({','.join(columns)}) VALUES ({placeholders})", values)
    return {"ok": True, "duplicate": False}


def account(db, data):
    key = required(data, "account_id", "广告账户编号")
    client = required(data, "client", "客户名称")
    wallet = required(data, "wallet_id", "钱包编号")
    start = asday(data.get("start_date")).isoformat()
    product = required({"product": data.get("product", "巨量千川")}, "product", "投放产品")
    if product == "*":
        raise ValueError("请填写具体投放产品")
    db.execute("INSERT OR IGNORE INTO ad_clients(client) VALUES (?)", (client,))
    return insert_once(db, "ad_accounts", ["account_id","client","wallet_id","product","start_date"],
                       (key, client, wallet, product, start))


def spend_row(db, data):
    key = required(data, "account_id", "广告账户")
    day = asday(data.get("date")).isoformat()
    amount = cents(data.get("spend"), "消耗")
    eligible = cents(data.get("eligible", amount), "合格消耗", upper=amount)
    active = db.execute("SELECT start_date FROM ad_accounts WHERE account_id=?", (key,)).fetchone()
    if not active or active[0] > day:
        raise ValueError("请核对广告账户及账户启用日期")
    db.execute("""INSERT INTO ad_spend VALUES (?,?,?,?) ON CONFLICT(account_id,date)
                  DO UPDATE SET spend=excluded.spend, eligible=excluded.eligible""",
               (key, day, amount, eligible))
    return {"ok": True}


def wallet_snapshot(db, data):
    wallet = required(data, "wallet_id", "钱包编号")
    day = asday(data.get("date")).isoformat()
    balance = cents(data.get("balance"), "钱包余额")
    if not db.execute("SELECT 1 FROM ad_accounts WHERE wallet_id=? AND start_date<=?", (wallet,day)).fetchone():
        raise ValueError("该日期没有账户绑定此钱包")
    observed = data.get("observed_at")
    if observed is not None:
        try:
            if isinstance(observed, str) and observed.endswith("Z"):
                observed = observed[:-1] + "+00:00"
            timestamp = datetime.fromisoformat(observed)
            if timestamp.tzinfo is None:
                raise ValueError
            timestamp = timestamp.astimezone(SHANGHAI)
            if timestamp.date().isoformat() != day:
                raise ValueError
            observed = timestamp.isoformat(timespec="microseconds")
        except (ValueError, TypeError, OverflowError):
            raise ValueError("快照时间须含时区且与北京时间快照日期一致") from None
    written = db.execute("""INSERT INTO ad_wallets(wallet_id,date,balance,observed_at) VALUES (?,?,?,?)
        ON CONFLICT(wallet_id,date) DO UPDATE SET balance=excluded.balance,observed_at=excluded.observed_at
        WHERE ad_wallets.observed_at IS NULL OR excluded.observed_at>ad_wallets.observed_at""",
        (wallet,day,balance,observed))
    if written.rowcount:
        return {"ok": True, "stale": False}
    current = db.execute("SELECT observed_at,balance FROM ad_wallets WHERE wallet_id=? AND date=?",
                         (wallet, day)).fetchone()
    if current["observed_at"] == observed:
        if current["balance"] != balance:
            raise ValueError("同一钱包同一采集时刻余额冲突，请核对原始凭证")
        return {"ok": True, "stale": False, "duplicate": True}
    return {"ok": True, "stale": True}


def limit_settings(db, data):
    client = required(data, "client", "客户名称")
    ensure_client(db, client)
    floor = cents(data.get("low_balance"), "余额阈值")
    days = data.get("low_days")
    if type(days) is not int or not 0 <= days <= 365:
        raise ValueError("天数阈值应为 0 至 365 的整数")
    db.execute("UPDATE ad_clients SET low_balance=?,low_days=? WHERE client=?", (floor,days,client))
    return {"ok": True}


def total_or_none(values):
    values = list(values)
    return sum(values) if all(x is not None for x in values) else None


def wallet_allocation(db, data):
    wallet = required(data,"wallet_id","钱包编号")
    effective = asday(data.get("effective_on")).isoformat()
    reference = required(data,"reference","分摊依据")
    parts = data.get("shares")
    owners = {r[0] for r in db.execute("SELECT DISTINCT client FROM ad_accounts WHERE wallet_id=? AND start_date<=?",
                                      (wallet,effective))}
    if len(owners)<2:
        raise ValueError("指定日期的钱包须至少有两位关联客户")
    if not isinstance(parts,dict) or set(parts)!=owners:
        raise ValueError("分摊须包含该生效日的所有关联客户")
    for value in parts.values():
        cents(value,"客户分摊比例（万分比）",upper=10000)
    if sum(parts.values())!=10000:
        raise ValueError("各客户分摊比例合计须为 100%")
    encoded=json.dumps(parts,sort_keys=True,ensure_ascii=False,separators=(",",":"))
    record = db.execute("""SELECT revision,shares,reference FROM ad_wallet_allocations
                        WHERE wallet_id=? AND effective_on=? ORDER BY revision DESC LIMIT 1""",(wallet,effective)).fetchone()
    if record and (record["shares"],record["reference"]) == (encoded,reference):
        return {"ok":True,"duplicate":True,"revision":record["revision"]}
    revision = record["revision"] if record else 0
    expected=cents(data.get("previous_revision",0),"上一确认版编号",upper=1000000)
    if revision!=expected:
        raise ValueError("此生效日已有其他确认版，请刷新并核对")
    db.execute("""INSERT INTO ad_wallet_allocations(wallet_id,effective_on,revision,shares,reference)
               VALUES(?,?,?,?,?)""",(wallet,effective,revision+1,encoded,reference))
    return {"ok":True,"revision":revision+1}


def wallet_split(db, wallet, owners, day, balance):
    rule = db.execute("""SELECT effective_on,revision,shares,reference FROM ad_wallet_allocations
              WHERE wallet_id=? AND effective_on<=? ORDER BY effective_on DESC,revision DESC LIMIT 1""",
              (wallet,day)).fetchone()
    if not rule:
        return None, {}
    config=dict(rule)
    shares=json.loads(config["shares"])
    config["shares"]=shares
    config["valid"]=set(shares)==owners
    if not config["valid"] or balance is None:
        return config, {}
    weighted={owner:divmod(balance*rate,10000) for owner,rate in shares.items()}
    split={owner:parts[0] for owner,parts in weighted.items()}
    outstanding = balance - sum(split.values())
    for owner in sorted(split,key=lambda k:(-weighted[k][1],k))[:outstanding]:
        split[owner]+=1
    return config,split


def report(db, cutoff, balance_date):
    if balance_date < cutoff:
        raise ValueError("余额截止日期不能早于消耗日期")
    date_key = cutoff.isoformat()
    week_start = cutoff - 6 * DAY
    month_start = cutoff.replace(day=1)
    first = min(month_start, week_start)
    accounts = [dict(x) for x in db.execute("""
        SELECT a.*,c.low_balance,c.low_days FROM ad_accounts a JOIN ad_clients c USING(client)
        WHERE start_date<=? ORDER BY client,account_id""", (balance_date.isoformat(),))]
    # Wallet ownership follows the balance day. Spend only includes active account-days.
    wallet_clients = defaultdict(set)
    for row in accounts:
        wallet_clients[row["wallet_id"]].add(row["client"])
    wallet_records = {}
    current_wallet_rows = db.execute("""SELECT w.* FROM ad_wallets w JOIN
        (SELECT wallet_id,MAX(date) AS date FROM ad_wallets WHERE date<=? GROUP BY wallet_id) x
        ON w.wallet_id=x.wallet_id AND w.date=x.date""", (balance_date.isoformat(),))
    for row in current_wallet_rows:
        wallet_records[row["wallet_id"]] = dict(row)
    wallet_rows = []
    wallet_values = {}
    needs_allocation = set()
    for wallet, owners in sorted(wallet_clients.items()):
        record = wallet_records.get(wallet, {})
        rule, split = wallet_split(db, wallet, owners, balance_date.isoformat(), record.get("balance")) if len(owners)>1 else (None,{})
        if len(owners)==1:
            wallet_values[wallet] = {next(iter(owners)):record.get("balance")}
        else:
            wallet_values[wallet] = split
            if not rule or not rule["valid"]:
                needs_allocation.add(wallet)
        wallet_rows.append({"wallet_id":wallet,"clients":sorted(owners),"allocation":rule,"allocated":split,
                            "date":record.get("date"),"observed_at":record.get("observed_at"),"balance":record.get("balance")})
    daily = {(r["account_id"],r["date"]):r["spend"] for r in db.execute(
        "SELECT account_id,date,spend FROM ad_spend WHERE date BETWEEN ? AND ?",(first.isoformat(),date_key))}
    days = [first + i*DAY for i in range((cutoff-first).days+1)]
    by_client = defaultdict(list)
    for a in accounts:
        by_client[a["client"]].append(a)
    clients = []
    all_daily = defaultdict(list)
    for client, linked in by_client.items():
        by_day = {}
        for d in days:
            active = [a for a in linked if a["start_date"] <= d.isoformat()]
            val = total_or_none(daily.get((a["account_id"],d.isoformat())) for a in active)
            by_day[d] = val if active else None
            if active:
                all_daily[d].append(val)
        mvalues = [by_day[d] for d in days if d>=month_start and any(a["start_date"]<=d.isoformat() for a in linked)]
        active_since = max(week_start, asday(min(a["start_date"] for a in linked)))
        avg_days = (cutoff - active_since).days + 1
        week_sum = total_or_none(by_day[d] for d in days if d >= active_since)
        average = rounded(Decimal(week_sum)/avg_days) if avg_days > 0 and week_sum is not None else None
        wallet_ids = sorted({a["wallet_id"] for a in linked})
        unallocated = any(w in needs_allocation for w in wallet_ids)
        balance = total_or_none(wallet_values[w].get(client) for w in wallet_ids)
        dates = [wallet_records.get(w,{}).get("date") for w in wallet_ids]
        fresh = all(d == balance_date.isoformat() for d in dates)
        days_left = round(balance * avg_days / week_sum, 1) if balance is not None and week_sum else None
        floor, low_days = linked[0]["low_balance"],linked[0]["low_days"]
        if unallocated: status = "跨客户共享钱包"
        elif balance is None: status = "余额待补"
        elif balance <= floor or (week_sum and balance*avg_days <= week_sum*low_days): status = "余额预警"
        elif not fresh: status = "余额待更新"
        elif avg_days <= 0: status = "消耗日未开户"
        elif average is None: status = "消耗待补"
        elif average == 0: status = "暂无消耗"
        else: status = "正常"
        clients.append({"client":client,"spend":by_day[cutoff],"month_spend":total_or_none(mvalues) if mvalues else None, "active_on_cutoff":avg_days > 0,
                        "known_month_spend":sum(daily.get((a["account_id"],d.isoformat()),0)
                           for a in linked for d in days if d>=month_start and d.isoformat()>=a["start_date"]),
                        "missing_month_days":sum(v is None for v in mvalues),"average":average,"avg_days":avg_days if average is not None else 0,
                        "balance_fresh":fresh,"balance":balance,
                        "wallets":wallet_ids,"balance_date":min(dates) if all(dates) else None,"days_left":days_left,
                        "status":status,"low_balance":floor,"low_days":low_days})
    return {"date":date_key,"balance_date":balance_date.isoformat(),"clients":clients,"wallets":wallet_rows,
            "accounts":[{**a,"spend":daily.get((a["account_id"],date_key))} for a in accounts if a["start_date"]<=date_key],
            "totals":{"spend":total_or_none(c["spend"] for c in clients if c["active_on_cutoff"]),"month_spend":total_or_none(c["month_spend"] for c in clients if c["active_on_cutoff"]),
                      "balance":total_or_none(w["balance"] for w in wallet_rows)},
            "trend":[{"date":d.isoformat(),"spend":total_or_none(all_daily[d])} for d in days if d>=week_start]}


def policy_period(policy, when):
    cycle = policy["cycle"]
    if cycle == "contract":
        return asday(policy["start_date"]), asday(policy["end_date"]), policy["start_date"] + ".." + policy["end_date"]
    first = when.replace(day=1)
    if cycle == "quarterly":
        first = first.replace(month=1 + 3 * ((first.month - 1) // 3))
        last_month = first.month + 2
        last = first.replace(month=last_month, day=monthrange(first.year, last_month)[1])
        return first, last, f"{first.year}-Q{1+(first.month-1)//3}"
    return first, first.replace(day=monthrange(first.year, first.month)[1]), first.isoformat()[:7]


def policy_registry(db, client=None):
    query = """SELECT p.*, COALESCE(v.family_id,p.policy_id) AS family_id,
        COALESCE(v.version_no,1) AS version_no, v.previous_id,
        COALESCE(v.layer,'customer') AS layer, COALESCE(v.cycle,'monthly') AS cycle,
        COALESCE(v.combination,'sole') AS combination, COALESCE(v.component,'') AS component,
        COALESCE(v.basis,'eligible') AS basis, COALESCE(v.ratio_bps,10000) AS ratio_bps,
        v.cap, COALESCE(v.reference,'') AS reference, COALESCE(v.account_ids,'[]') AS account_ids,
        COALESCE(c.pooled_clients,'[]') AS pooled_clients, COALESCE(c.metric,'') AS metric,
        (SELECT MIN(n.start_date) FROM ad_policy_terms t JOIN ad_policies n USING(policy_id)
         WHERE t.previous_id=p.policy_id) AS next_start
        FROM ad_policies p LEFT JOIN ad_policy_terms v USING(policy_id) LEFT JOIN ad_policy_criteria c USING(policy_id)"""
    records = []
    for r in db.execute(query + (" WHERE p.client=?" if client else "") + " ORDER BY p.client,p.name,p.start_date",
                        (client,) if client else ()):
        item = dict(r)
        item["effective_end"] = min(item["end_date"], (asday(item["next_start"])-DAY).isoformat()) if item["next_start"] else item["end_date"]
        item["account_ids"] = json.loads(item["account_ids"])
        item["pooled_clients"] = json.loads(item["pooled_clients"])
        item["tiers"] = json.loads(item["tiers"])
        records.append(item)
    return records


def add_policy(db, data):
    pid = required(data, "policy_id", "政策版本编号")
    client = required(data, "client", "客户名称")
    ensure_client(db, client)
    name = required(data, "name", "政策名称")
    product = required({"p":data.get("product","*")}, "p", "适用投放产品")
    start, end = asday(data.get("start_date")), asday(data.get("end_date"))
    mode, tiers = data.get("mode"), data.get("tiers")
    if start > end or mode not in ("flat","progressive") or not isinstance(tiers,list) or not 1 <= len(tiers) <= 30:
        raise ValueError("请核对政策日期、计提方式和阶梯")
    cleaned = []
    for t in tiers:
        if not isinstance(t, dict):
            raise ValueError("阶梯格式错误")
        minimum = cents(t.get("min"),"起算门槛")
        rate = cents(t.get("bps"), "费率（万分比）", upper=10000)
        if cleaned and minimum <= cleaned[-1]["min"]:
            raise ValueError("门槛须递增")
        cleaned.append({"min":minimum,"bps":rate})
    layer = data.get("layer","customer")
    cycle = data.get("cycle","monthly")
    combination = data.get("combination","sole")
    basis = data.get("basis","eligible")
    for value, options in ((layer,("customer","agency")), (cycle,("monthly","quarterly","contract")),
                           (combination,("sole","stack","highest")), (basis,("eligible","spend"))):
        if value not in options:
            raise ValueError("请核对返点层级、周期、组合方式及消耗口径")
    component = required(data,"component","奖励组") if combination != "sole" else ""
    reference = data.get("reference","")
    if not isinstance(reference,str) or len(reference)>300:
        raise ValueError("政策条款出处最多 300 字")
    reference=reference.strip()
    cap = None if data.get("cap") is None else cents(data["cap"],"单周期封顶")
    ratio = cents(data.get("ratio_bps",10000),"基数计入比例（万分比）",upper=10000)
    pool = data.get("pooled_clients", [])
    if not isinstance(pool, list) or len(pool) > 500 or any(not isinstance(c, str) or not c.strip() for c in pool):
        raise ValueError("请提供最多 500 个合并客户名称")
    pool = sorted({c.strip() for c in pool})
    if pool:
        if layer != "agency" or client not in pool or len(pool) < 2:
            raise ValueError("合并达档仅适用平台返我方，须包括归属客户及至少一名其他客户")
        available_clients = {r[0] for r in db.execute(
            "SELECT DISTINCT client FROM ad_accounts WHERE (?='*' OR product=?) AND start_date<=?",
            (product, product, end.isoformat()))}
        if not set(pool) <= available_clients:
            raise ValueError("合并客户缺少有效的适用账户")
    metric = data.get("metric", "")
    if not isinstance(metric, str) or len(metric.strip()) > 80:
        raise ValueError("考核指标名称最多 80 字")
    metric = metric.strip()
    if metric and mode != "flat":
        raise ValueError("非金额指标只能按达档费率全额计提")
    ids = data.get("account_ids",[])
    if not isinstance(ids,list) or len(ids)>1000 or any(not isinstance(a,str) or not a.strip() for a in ids):
        raise ValueError("账户范围格式无效")
    ids = sorted({a.strip() for a in ids})
    if ids:
        if pool:
            raise ValueError("合并达档按所选客户的适用产品归集，不可另限账户")
        available = {r[0] for r in db.execute("""SELECT account_id FROM ad_accounts
                        WHERE client=? AND (?='*' OR product=?)""",(client,product,product))}
        if not set(ids) <= available:
            raise ValueError("政策含未绑定本客户或投放产品的账户")
    prior = data.get("previous_id") or None
    if prior is not None:
        prior = required({"p":prior},"p","前一版本编号")
    policies = policy_registry(db)
    by_id = {p["policy_id"]:p for p in policies if p["client"] == client}
    details = {"policy_id":pid,"client":client,"name":name,"product":product,"start_date":start.isoformat(),
               "end_date":end.isoformat(),"mode":mode,"tiers":cleaned,"layer":layer,"cycle":cycle,
               "combination":combination,"component":component,"basis":basis,"cap":cap,"reference":reference,
               "ratio_bps":ratio,"account_ids":ids,"previous_id":prior,"pooled_clients":pool,"metric":metric}
    old = by_id.get(pid)
    if old:
        if all(old[k]==value for k,value in details.items()):
            return {"ok":True,"duplicate":True}
        raise ValueError("版本编号已有不同条款，请登记新版本")
    family, version = pid, 1
    if prior:
        prev = by_id.get(prior)
        if not prev or prev["next_start"] or start.isoformat() <= prev["start_date"]:
            raise ValueError("请选择同一客户的最新版本，并填写更晚的生效日")
        if (layer,product)!=(prev["layer"],prev["product"]):
            raise ValueError("变更返点方向或投放产品请单独建立政策")
        if start.isoformat() <= prev["end_date"]:
            old_start, _, _ = policy_period(prev,start)
            if old_start != start or db.execute("SELECT 1 FROM ad_confirmations WHERE policy_id=? AND month>=?",
                  (prior,policy_period(prev,start)[2])).fetchone():
                raise ValueError("旧版已有实结或当期仍在计提，请从未结算的新周期起日切换")
        family, version = prev["family_id"], prev["version_no"] + 1
    for p in policies:
        if set(pool or [client]).isdisjoint(p["pooled_clients"] or [p["client"]]):
            continue
        if p["policy_id"] == prior or p["layer"] != layer or p["effective_end"] < start.isoformat() or p["start_date"] > end.isoformat():
            continue
        if p["product"] != "*" and product != "*" and p["product"] != product:
            continue
        if ids and p["account_ids"] and set(ids).isdisjoint(p["account_ids"]):
            continue
        if "sole" in (combination, p["combination"]):
            raise ValueError("同层独占政策的账户与期间重叠，请核对政策或登记新版本")
        if component != p["component"]:
            continue
        comparable = (combination == p["combination"] == "highest" and product == p["product"]
                      and pool == p["pooled_clients"] and client == p["client"]
                      and ids == p["account_ids"] and cycle == p["cycle"] and start.isoformat() == p["start_date"]
                      and end.isoformat() == p["effective_end"])
        if not comparable:
            raise ValueError("同一奖励组不可重复计提；同组择高须使用相同的账户范围、周期和起止日")
    insert_once(db, "ad_policies",["policy_id","client","product","name","start_date","end_date","mode","tiers"],
                (pid,client,product,name,start.isoformat(),end.isoformat(),mode,
                 json.dumps(cleaned,separators=(",",":"))))
    db.execute("""INSERT INTO ad_policy_terms(policy_id,family_id,version_no,previous_id,layer,cycle,combination,
               component,basis,ratio_bps,cap,reference,account_ids) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
               (pid,family,version,prior,layer,cycle,combination,component,basis,ratio,cap,reference,json.dumps(ids,ensure_ascii=False)))
    if metric or pool:
        db.execute("INSERT INTO ad_policy_criteria(policy_id,pooled_clients,metric) VALUES(?,?,?)",
                   (pid, json.dumps(pool, ensure_ascii=False), metric))
    return {"ok":True,"duplicate":False,"version_no":version}


def rebate_value(base, mode, tiers, attainment=None):
    units = 0
    for i, tier in enumerate(tiers):
        if (base if attainment is None else attainment) < tier["min"]:
            break
        if mode == "flat":
            units = base * tier["bps"]
        else:
            end = min(base, tiers[i+1]["min"]) if i+1<len(tiers) else base
            units += (end-tier["min"]) * tier["bps"]
    return (units+5000)//10000


def rebates(db, cutoff):
    rows = []
    highest = defaultdict(list)
    registry = policy_registry(db)
    for config in registry:
        r = dict(config)
        first, last, key = policy_period(r,cutoff)
        lower = max(first,asday(r["start_date"]))
        period_end = min(last,asday(r["effective_end"]))
        upper = min(cutoff,period_end)
        if lower > upper:
            continue
        confirmed = db.execute("SELECT amount FROM ad_confirmations WHERE policy_id=? AND month=?",
                               (r["policy_id"],key)).fetchone()
        if r["cycle"] == "contract" and confirmed and (cutoff - period_end).days > 60:
            continue
        clients = r["pooled_clients"] or [r["client"]]
        params = ",".join("?" for _ in clients)
        accounts = list(db.execute(f"""SELECT account_id,start_date FROM ad_accounts WHERE client IN ({params})
                    AND (?='*' OR product=?) AND start_date<=?""",(*clients,r["product"],r["product"],upper.isoformat())))
        if r["account_ids"]:
            scope = set(r["account_ids"])
            accounts = [a for a in accounts if a[0] in scope]
        expected = sum((upper - max(asday(a["start_date"]), lower)).days + 1 for a in accounts)
        count = raw = 0
        for offset in range(0, len(accounts), 500):
            ids = [a["account_id"] for a in accounts[offset:offset+500]]
            placeholders = ",".join(["?"] * len(ids))
            observed, amount = db.execute(f"""
                SELECT COUNT(*), COALESCE(SUM(CASE ? WHEN 'eligible' THEN s.eligible ELSE s.spend END),0)
                FROM ad_accounts a JOIN ad_spend s ON s.account_id=a.account_id
                WHERE a.account_id IN ({placeholders}) AND s.date BETWEEN MAX(a.start_date, ?) AND ?
                """, (r["basis"], *ids, lower.isoformat(), upper.isoformat())).fetchone()
            count += observed
            raw += amount
        base = (raw*r["ratio_bps"]+5000)//10000
        metric_value = None
        if r["metric"]:
            snapshot = db.execute("SELECT value,reference FROM ad_metric_snapshots WHERE policy_id=? AND date=?",
                                  (r["policy_id"],upper.isoformat())).fetchone()
            metric_value = snapshot["value"] if snapshot else None
            r.update(metric_value=metric_value,metric_date=upper.isoformat(),
                     metric_reference=snapshot["reference"] if snapshot else None)
        missing_metric = bool(r["metric"]) and metric_value is None
        known = 0 if missing_metric else rebate_value(base,r["mode"],r["tiers"],metric_value)
        lower_bound = known
        if expected != count and r["mode"] == "flat" and not r["metric"]:
            # A later flat tier may lower the rate on the entire base.
            for tier in r["tiers"]:
                if tier["min"] > base:
                    lower_bound = min(lower_bound,(tier["min"]*tier["bps"]+5000)//10000)
        if r["cap"] is not None:
            lower_bound = min(lower_bound,r["cap"])
        candidate = known if accounts and expected == count and not missing_metric else None
        capped = min(candidate,r["cap"]) if candidate is not None and r["cap"] is not None else candidate
        r.update(raw_base=raw,base=base,missing=expected-count,accounts=len(accounts),
                 gross=candidate,candidate=capped,estimated=capped,lower_bound_estimated=lower_bound,actual=confirmed[0] if confirmed else None,
                 decision="计入" if capped is not None else "待补数据",period=key,period_start=lower.isoformat(),
                 period_end=period_end.isoformat(),closed=cutoff >= period_end)
        rows.append(r)
        if r["combination"]=="highest":
            # Identically scoped rivals may coexist with nonoverlapping sets of accounts carrying the same group name.
            scope=(r["client"],r["layer"],r["component"],key,r["product"],tuple(r["account_ids"]),r["start_date"],r["end_date"])
            highest[scope].append(r)
    for candidates in highest.values():
        if any(r["candidate"] is None for r in candidates):
            for r in candidates:
                r.update(estimated=None,lower_bound_estimated=0,decision="同组待核")
            continue
        winner = min(candidates,key=lambda r:(-r["candidate"],r["policy_id"]))
        for r in candidates:
            r.update(estimated=r["candidate"] if r is winner else 0,lower_bound_estimated=r["candidate"] if r is winner else 0,
                     decision="同组取高" if r is winner else "同组未选")
    summaries = defaultdict(list)
    for r in rows:
        r["difference"] = r["actual"]-r["estimated"] if r["closed"] and r["actual"] is not None and r["estimated"] is not None else None
        summaries[(r["client"],r["layer"],r["period"])].append(r)
    return {"date":cutoff.isoformat(),"month":cutoff.isoformat()[:7],"rows":rows,"versions":registry,
            "totals":[{"client":a,"layer":b,"period":c,"estimated":total_or_none(r["estimated"] for r in values),
                       "lower_bound_estimated":sum(r["lower_bound_estimated"] for r in values)}
                      for (a,b,c),values in sorted(summaries.items())]}


def confirm_rebate(db, data):
    pid = required(data,"policy_id","政策编号")
    p = next((r for r in policy_registry(db) if r["policy_id"] == pid),None)
    if p is None:
        raise ValueError("政策不存在")
    if data.get("date"):
        day = asday(data["date"])
    elif p["cycle"]=="monthly":
        day = asday(required(data,"month","月份")+"-01")
    else:
        raise ValueError("请提供需核销的结算周期内日期")
    start,end,key=policy_period(p,day)
    if ((p["cycle"]=="contract" and not start <= day <= end) or p["start_date"]>end.isoformat()
            or p["effective_end"]<start.isoformat() or data.get("period",key)!=key):
        raise ValueError("该结算期间与此版本的有效期不一致")
    if "metric_value" in data:
        if not p["metric"] or "amount" in data or not data.get("date") or not p["start_date"] <= day.isoformat() <= p["effective_end"]:
            raise ValueError("请单独填报指标及政策生效期间的截止日")
        value = data["metric_value"]
        if type(value) is not int or not 0 <= value <= MAX_CENTS:
            raise ValueError("累计指标须为非负整数且不超过 10 的 13 次方")
        reference = required(data,"metric_reference","指标出处")
        inserted = db.execute("""INSERT INTO ad_metric_snapshots(policy_id,date,value,reference) VALUES(?,?,?,?)
            ON CONFLICT(policy_id,date) DO NOTHING""",(pid,day.isoformat(),value,reference))
        if not inserted.rowcount:
            old = db.execute("SELECT value,reference FROM ad_metric_snapshots WHERE policy_id=? AND date=?",
                             (pid,day.isoformat())).fetchone()
            if tuple(old) != (value,reference):
                raise ValueError("同日指标与已有记录冲突，请核对来源")
        return {"ok":True,"period":key,"duplicate":not inserted.rowcount}
    amount = cents(data.get("amount"),"实结返点")
    db.execute("""INSERT INTO ad_confirmations VALUES (?,?,?) ON CONFLICT(policy_id,month)
                DO UPDATE SET amount=excluded.amount""",(pid,key,amount))
    return {"ok":True,"period":key}


def add_advance(db,data):
    key, client=required(data,"ref","垫款单号"),required(data,"client","客户名称")
    ensure_client(db,client)
    day,due=asday(data.get("date")).isoformat(),asday(data.get("due")).isoformat()
    if due<day: raise ValueError("到期日不能早于垫款日")
    owner = None if data.get("owner") in (None, "") else required(data, "owner", "跟进负责人")
    account_id=data.get("account_id") or None
    if account_id and not db.execute("SELECT 1 FROM ad_accounts WHERE account_id=? AND client=?",(account_id,client)).fetchone():
        raise ValueError("广告账户与垫款客户不匹配")
    return insert_once(db,"ad_advances",["ref","client","date","due","amount","owner","account_id"],
                       (key,client,day,due,cents(data.get("amount"),"垫款本金",1),owner,account_id))


def repay(db,data,internal=False):
    key, advance = required(data,"ref","回款流水号"),required(data,"advance_ref","垫款编号")
    day = asday(data.get("date")).isoformat()
    amount = cents(data.get("amount"),"回款金额",1)
    if not internal and (key.startswith("PRE-") or db.execute("SELECT 1 FROM customer_deposits WHERE ref=?",(key,)).fetchone()):
        raise ValueError("该流水已预存或为系统保留")
    values = (key,advance,day,amount)
    cols = ["ref","advance_ref","date","amount"]
    if db.execute("SELECT 1 FROM ad_repayments WHERE ref=?",(key,)).fetchone():
        return insert_once(db,"ad_repayments",cols,values)
    loan = db.execute("SELECT date,amount FROM ad_advances WHERE ref=?", (advance,)).fetchone()
    if not loan or day < loan["date"]:
        raise ValueError("请核对垫款编号、回款日期及待收本金")
    # Include the proposed posting in its own day's closing balance and every later close.
    daily = db.execute("""SELECT date,SUM(amount) FROM (
        SELECT date,amount FROM effective_repayments WHERE advance_ref=?
        UNION ALL SELECT ?,?) GROUP BY date ORDER BY date""", (advance,day,amount))
    paid = 0
    for closing_day, delta in daily:
        paid += delta
        if closing_day >= day and paid > loan["amount"]:
            raise ValueError("回款金额超过该日或后续日期的待收本金")
    return insert_once(db,"ad_repayments",cols,values)


def advances(db, cutoff):
    payments = defaultdict(list)
    for p in db.execute("""SELECT advance_ref,ref,date,amount FROM effective_repayments
                           WHERE date<=? ORDER BY advance_ref,date,ref""", (cutoff.isoformat(),)):
        payments[p["advance_ref"]].append({k: p[k] for k in ("ref","date","amount")})
    rows = []
    for a in db.execute("SELECT * FROM ad_advances WHERE date<=? ORDER BY due,ref",(cutoff.isoformat(),)):
        r = dict(a)
        r["payments"]=payments[r["ref"]]
        r["paid"]=sum(p["amount"] for p in r["payments"])
        r["remaining"]=r["amount"]-r["paid"]
        r["overdue"]=max(0,(cutoff-asday(r["due"])).days) if r["remaining"] else 0
        rows.append(r)
    return {"date":cutoff.isoformat(),"rows":rows}


def api(db,method,path,data,query):
    writers={"/deposit-adjustments":prepayments.adjust,"/deposits":prepayments.register,"/deposit-applications":prepayments.apply,"/accounts":account,"/spend":spend_row,"/wallets":wallet_snapshot,"/limits":limit_settings,
             "/allocations":wallet_allocation,"/policies":add_policy,"/confirmations":confirm_rebate,"/advances":add_advance,"/repayments":repay}
    if method=="POST" and path in writers:
        return writers[path](db,data)
    if method=="GET":
        now = today()
        default = now if path=="/advances" else now-DAY
        cutoff=asday(query.get("date", default.isoformat()))
        if path in ("/report","/overview"):
            # An explicit historical cutoff stays historical; the live overview uses today's wallet snapshots.
            default_balance = cutoff if "date" in query else now
            result=report(db,cutoff,asday(query.get("balance_date",default_balance.isoformat())))
            if path=="/overview":
                return {**result["totals"],"trend":result["trend"],
                        "alerts":[{"client":c["client"],"message":c["status"],"level":"warn"}
                                  for c in result["clients"] if c["status"] not in ("正常","暂无消耗","消耗日未开户")]}
            return result
        if path=="/policy-list":return {"rows":policy_registry(db)}
        if path=="/allocation-history":
            wallet=required(query,"wallet_id","钱包编号")
            records=[dict(r) for r in db.execute("SELECT * FROM ad_wallet_allocations WHERE wallet_id=? ORDER BY effective_on DESC,revision DESC",(wallet,))]
            for r in records:
                r["shares"]=json.loads(r["shares"])
            return {"rows":records}
        if path=="/rebates":return rebates(db,cutoff)
        if path=="/deposits":return prepayments.ledger(db,query.get("date",now.isoformat()))
        if path=="/advances":return advances(db,cutoff)
        if path=="/accounts":return [dict(r) for r in db.execute("SELECT * FROM ad_accounts ORDER BY client,account_id")]
    raise ValueError("广告操作不存在")


def seed(db):
    if db.execute("SELECT 1 FROM ad_accounts LIMIT 1").fetchone(): return
    d = today()-DAY
    start = min(d.replace(day=1),d-29*DAY)
    settings = [
        ("QC-20168","山野研究所","W-4201",1589000,1700000),
        ("QC-20169","山野研究所","W-4201",430000,1700000),
        ("QC-30816","禾木生活","W-5203",998000,11361000),
        ("QC-41732","有间好物","W-6318",693000,4580000),
    ]
    for n,(acct,client,wallet,base,balance) in enumerate(settings):
        account(db,{"account_id":acct,"client":client,"wallet_id":wallet,"start_date":start.isoformat()})
        for i in range((d-start).days+1):
            day = start+i*DAY
            cost = base*(82+(i*13+n*7)%37)//100
            spend_row(db,{"account_id":acct,"date":day.isoformat(),"spend":cost,"eligible":cost*9//10})
        wallet_snapshot(db,{"wallet_id":wallet,"date":d.isoformat(),"balance":balance})
        now = datetime.now(SHANGHAI)
        wallet_snapshot(db,{"wallet_id":wallet,"date":now.date().isoformat(),
                            "balance":balance,"observed_at":now.isoformat()})
    for i,(client,name) in enumerate([("山野研究所","千川月度规模返点"),("禾木生活","千川月度消耗奖励")]):
        add_policy(db,{"policy_id":f"FY-DEMO-{i+1}","client":client,"name":name,"product":"巨量千川",
                       "start_date":d.replace(day=1).isoformat(),"end_date":d.replace(day=monthrange(d.year,d.month)[1]).isoformat(),
                       "mode":"flat" if i==0 else "progressive",
                       "tiers":[{"min":0,"bps":200},{"min":10000000,"bps":350}]})
    add_policy(db,{"policy_id":"FY-DEMO-AGENCY","client":"山野研究所","name":"季度返点 · 演示条款",
                   "product":"巨量千川","layer":"agency","cycle":"quarterly","cap":800000,
                   "start_date":start.isoformat(),"end_date":d.replace(month=12,day=31).isoformat(),
                   "mode":"flat","tiers":[{"min":0,"bps":250},{"min":40000000,"bps":400}],
                   "reference":"演示数据，仅用于试算"})
    add_advance(db,{"ref":"DK-DEMO-001","client":"山野研究所","date":(d-12*DAY).isoformat(),
                    "due":(d-2*DAY).isoformat(),"amount":1500000})
    repay(db,{"ref":"HK-DEMO-001","advance_ref":"DK-DEMO-001","date":(d-4*DAY).isoformat(),"amount":500000})
