"""Ocean Engine incentive estimates. Integer fen and exact daily-average comparisons."""
import material_tags
import hashlib
import json
from datetime import date, datetime
from fractions import Fraction


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS ad_profit_snapshots (
            id INTEGER PRIMARY KEY, client TEXT NOT NULL REFERENCES ad_clients(client),
            version TEXT NOT NULL UNIQUE, actor TEXT NOT NULL, created_at TEXT NOT NULL,
            result TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS ad_profit_materials (
            version TEXT PRIMARY KEY REFERENCES ad_profit_snapshots(version),
            evidence TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS ix_profit_client ON ad_profit_snapshots(client,id);
    """)


def _bps(value, label, limit=10000):
    if type(value) is not int or not 0 <= value <= limit:
        raise ValueError(f"{label}应为 0 至 {limit/100:g}%（最多两位小数）")
    return value


def _round(amount):
    # All rounded components are nonnegative. Round once, at the fen boundary.
    return (2 * amount.numerator + amount.denominator) // (2 * amount.denominator)


def _period(db, client, account, start, end):
    days = (end - start).days + 1
    lo, hi = start.isoformat(), end.isoformat()
    scope = " AND a.account_id=:account" if account else ""
    rows = db.execute("""
        SELECT a.account_id, a.start_date, COUNT(s.date), COALESCE(SUM(s.spend),0)
        FROM ad_accounts a LEFT JOIN ad_spend s ON s.account_id=a.account_id
          AND s.date BETWEEN MAX(a.start_date,:lo) AND :hi
        WHERE a.client=:client AND a.start_date<=:hi""" + scope + """
        GROUP BY a.account_id ORDER BY a.account_id""",
        dict(client=client, account=account, lo=lo, hi=hi))
    totals = []
    missing = spend = 0
    for key, opened, recorded, amount in rows:
        active = (end - max(start, date.fromisoformat(opened))).days + 1
        missing += active - recorded
        spend += amount
        totals.append((key, opened, recorded, amount))
    if not totals:
        raise ValueError(f"{lo} 至 {hi} 没有已启用的所选广告账户，请检查客户、账号和日期")
    if spend > 2**53 - 1:
        raise ValueError("汇总金额超出安全显示范围，请缩小核算范围")
    return dict(days=days, spend=spend, average=None if missing else _round(Fraction(spend, days)),
                missing=missing, accounts=len(totals)), totals


def _evidence(db, inputs, rows, total):
    if not isinstance(rows,list) or not 1 <= len(rows) <= 30000:
        raise ValueError("请提供 1 至 30000 行素材明细")
    summary = material_tags.calculate(rows,total)
    ledger = {(a,d):v for a,d,v in db.execute("""
        SELECT s.account_id,s.date,s.spend FROM ad_spend s
        JOIN ad_accounts a ON a.account_id=s.account_id
        WHERE a.client=:client AND (:account_id='' OR a.account_id=:account_id)
        AND s.date BETWEEN MAX(:start,a.start_date) AND :end""", inputs)}
    unique = {}
    for r in rows:
        key = (r["account_id"].strip(),r["day"],r["material_id"].strip())
        if key in unique:
            continue  # conflicting duplicates already rejected by calculate
        pair = key[:2]
        if pair not in ledger:
            raise ValueError("素材明细超出所选客户、账户、激励期或缺少当日账本")
        ledger[pair] -= r["cost_cents"]
        unique[key] = dict(account_id=key[0],day=key[1],material_id=key[2],
                           cost_cents=r["cost_cents"],quality=r["quality"],first=r["first"])
    for (account,day),gap in ledger.items():
        if gap:
            raise ValueError(f"{day} 账户尾号 {account[-4:]} 素材与账本不一致，差额 {gap} 分")
    evidence = json.dumps([unique[key] for key in sorted(unique)],ensure_ascii=False,separators=(",",":"))
    summary.update(source="import",sha256=hashlib.sha256(evidence.encode()).hexdigest())
    return summary,evidence


def preview(db, data, *, capture=None):
    from ads import asday, cents, required
    client = required(data, "client", "客户")
    account = required(data, "account_id", "广告账户") if data.get("account_id", "") != "" else ""
    ref_start, ref_end, start, end = (asday(data.get(k)) for k in ("ref_start","ref_end","start","end"))
    if not ref_start <= ref_end < start <= end:
        raise ValueError("起始日不能晚于结束日，参照期须在激励期之前且不能重叠")
    tagged = "material_rows" in data
    if tagged:
        if "quality_bps" in data or "first_bps" in data:
            raise ValueError("素材明细与手填占比不能混用")
        quality = first = None
    else:
        # A spend-only report cannot establish that either material ratio is zero.
        missing = [label for key, label in (("quality_bps", "优质素材消耗占比"),
                                            ("first_bps", "首发素材消耗占比"))
                   if data.get(key) in (None, "")]
        if missing:
            raise ValueError(f"缺少{'、'.join(missing)}，请补录后再核算利润。确认占比为零时请填 0。")
        quality = _bps(data["quality_bps"], "优质素材消耗占比")
        first = _bps(data["first_bps"], "首发素材消耗占比")
    target = _bps(data.get("target_bps", 1500), "增速封顶值", 1500)
    if target == 0:
        raise ValueError("增速封顶值须大于 0")
    inputs = dict(client=client, account_id=account, start=start.isoformat(), end=end.isoformat(),
                  ref_start=ref_start.isoformat(), ref_end=ref_end.isoformat(),
                  quality_bps=quality, first_bps=first, target_bps=target)
    if ("customer_amount" in data) == ("customer_bps" in data):
        raise ValueError("对客返点须选择金额或比例其中一种")
    if "customer_amount" in data:
        inputs["customer_amount"] = cents(data["customer_amount"], "对客返点")
    else:
        inputs["customer_bps"] = _bps(data["customer_bps"], "对客返点比例")

    period, actual = _period(db, client, account, start, end)
    reference, base = _period(db, client, account, ref_start, ref_end)
    complete = not (period["missing"] or reference["missing"])
    result = dict(inputs=inputs, period=period, reference=reference, complete=complete,
                  growth_rule="proportional_v1", growth_pct=None, growth_rate_pct=None, met=False, material_pct=None if tagged else (quality+first)/4000,
                  material=None, growth=None, increment=None, customer=None,
                  total=None, profit=None, version=None)
    if not complete:
        return result
    spend = period["spend"]
    # Normalize the reference total to the incentive period length, without rounding.
    equivalent = Fraction(reference["spend"] * period["days"], reference["days"])
    delta = spend - equivalent
    ratio = delta / equivalent if equivalent else None
    # The completion fraction only affects this award, never the incremental spend.
    completion = min(Fraction(1), max(Fraction(0), ratio or 0) * 10000 / target)
    if tagged:
        summary,evidence = _evidence(db,inputs,data["material_rows"],spend)
        result["material_summary"] = summary
        inputs.update(quality_bps=summary["quality_bps"],first_bps=summary["first_bps"])
        result["material_pct"] = ((summary["quality_cents"]+summary["first_cents"])*2.5/spend if spend else None)
        material = summary["material_cents"]
        if capture is not None:
            capture.append(evidence)
    else:
        material = _round(Fraction(spend * (quality + first), 400000))
    growth = _round(Fraction(spend, 100) * completion)
    increment = _round(max(0, delta) * Fraction(15, 1000))
    customer = (inputs["customer_amount"] if "customer_amount" in inputs else
                _round(Fraction(spend * inputs["customer_bps"], 10000)))
    total = material + growth + increment
    result.update(growth_pct=float(ratio * 100) if ratio is not None else None,
                  growth_rate_pct=float(completion), met=completion == 1,
                  material=material, growth=growth, increment=increment, customer=customer,
                  total=total, profit=total-customer)
    canonical = json.dumps([result, actual, base], sort_keys=True, separators=(",", ":"))
    result["version"] = hashlib.sha256(canonical.encode()).hexdigest()
    return result


def _snapshot(row):
    return dict(json.loads(row["result"]), id=row["id"], actor=row["actor"], created_at=row["created_at"])


def save(db, data):
    from ads import SHANGHAI, required
    capture = []
    result = preview(db, data, capture=capture)
    if not result["complete"]:
        raise ValueError("消耗数据不完整，请补齐后重新试算")
    if data.get("version") != result["version"]:
        raise ValueError("核算版本已变化，请重新试算后再保存")
    db.execute("""INSERT INTO ad_profit_snapshots(client,version,actor,created_at,result)
                  VALUES(?,?,?,?,?) ON CONFLICT(version) DO NOTHING""",
               (result["inputs"]["client"], result["version"], required(data, "_actor", "操作人"),
                datetime.now(SHANGHAI).strftime("%Y-%m-%d %H:%M:%S"),
                json.dumps(result, ensure_ascii=False)))
    if capture:
        db.execute("INSERT INTO ad_profit_materials VALUES (?,?) ON CONFLICT(version) DO NOTHING",
                   (result["version"],capture[0]))
    return _snapshot(db.execute("SELECT * FROM ad_profit_snapshots WHERE version=?",
                                (result["version"],)).fetchone())


def history(db, query):
    from ads import required
    if "material_version" in query:
        row = db.execute("""SELECT e.evidence FROM ad_profit_materials e JOIN ad_profit_snapshots p
            ON p.version=e.version WHERE p.client=? AND p.version=?""",
            (required(query,"client","客户"),required(query,"material_version","素材版本"))).fetchone()
        if not row:
            raise ValueError("未找到该客户的素材明细")
        return {"rows":json.loads(row[0])}
    return {"rows": [_snapshot(row) for row in db.execute(
        "SELECT * FROM ad_profit_snapshots WHERE client=? ORDER BY id DESC LIMIT 20",
        (required(query, "client", "客户"),))]}
