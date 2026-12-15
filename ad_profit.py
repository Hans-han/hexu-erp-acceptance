"""Ocean Engine incentive estimates. Integer fen and exact daily-average comparisons."""
import material_tags
import hashlib
import json
import re
from bisect import bisect_left, bisect_right
from datetime import date, datetime, timedelta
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


def _scope(data):
    from ads import required
    scope = {}
    if data.get("product", "") != "":
        scope["product"] = required(data, "product", "投放产品")
    if "account_ids" in data:
        ids = data["account_ids"]
        if data.get("account_id") or not isinstance(ids, list) or not ids:
            raise ValueError("请选择账户组合，不能与单账户同时指定")
        keys = [required({"key": k}, "key", "组合账户") for k in ids]
        if len(keys) != len(set(keys)):
            raise ValueError("组合账户不能重复")
        scope["account_ids"] = sorted(keys)
    return scope


def _period(db, inputs, start, end):
    # Sum monotonically increasing record versions per account as well as
    # amounts, so offsetting edits within the same period invalidate the quote.
    days = (end - start).days + 1
    lo, hi = start.isoformat(), end.isoformat()
    selected = set(inputs.get("account_ids", []))
    rows = db.execute("""
        SELECT a.account_id, a.start_date, COUNT(s.date), COALESCE(SUM(s.spend),0),
               COALESCE(SUM(v.version),0), a.product
        FROM ad_accounts a LEFT JOIN ad_spend s ON s.account_id=a.account_id
          AND s.date BETWEEN MAX(a.start_date,:lo) AND :hi
        LEFT JOIN ad_record_versions v ON v.kind='spend' AND v.record_key=a.account_id AND v.date=s.date
        WHERE a.client=:client AND a.start_date<=:hi
          AND (:account='' OR a.account_id=:account) AND (:product='' OR a.product=:product)
        GROUP BY a.account_id ORDER BY a.account_id""",
        dict(client=inputs["client"], account=inputs["account_id"],
             product=inputs.get("product",""), lo=lo, hi=hi))
    totals = []
    missing = spend = 0
    for key, opened, recorded, amount, revision, product in rows:
        if selected and key not in selected:
            continue
        active = (end - max(start, date.fromisoformat(opened))).days + 1
        missing += active - recorded
        spend += amount
        totals.append((key, opened, recorded, amount, revision, product))
    if selected and hi == inputs["end"] and len(totals) != len(selected):
        raise ValueError("组合中有未启用、不属于该客户或产品的账户")
    if not totals:
        raise ValueError(f"{lo} 至 {hi} 没有已启用的所选广告账户，请检查客户、账号和日期")
    if spend > 2**53 - 1:
        raise ValueError("汇总金额超出安全显示范围，请缩小核算范围")
    return dict(days=days, spend=spend, average=None if missing else _round(Fraction(spend, days)),
                missing=missing, accounts=len(totals)), totals


def _review_index(db, scopes):
    """Read each relevant day at most once, even for many versions of a quote."""
    from reconciliation import pending_review
    windows = sorted({(date.fromisoformat(p[prefix+"start"]), date.fromisoformat(p[prefix+"end"]))
                      for p in scopes for prefix in ("ref_", "")})
    merged = []
    for start, end in windows:
        if merged and (start - merged[-1][1]).days <= 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    days = {}
    for start, end in merged:
        after = (start - timedelta(days=1)).isoformat() if start > date.min else ""
        for row in pending_review(db, end.isoformat(), after):
            days.setdefault(row["advertiser_id"], []).append(row["day"])
    return days


def _source(db, inputs, review_index=None):
    period, actual = _period(db, inputs, date.fromisoformat(inputs["start"]), date.fromisoformat(inputs["end"]))
    reference, base = _period(db, inputs, date.fromisoformat(inputs["ref_start"]), date.fromisoformat(inputs["ref_end"]))
    ids = [r[0] for r in actual]
    if review_index is None:
        review_index = _review_index(db, [inputs])
    unresolved = 0
    for key in ids:
        days = review_index.get(key, ())
        for prefix in ("ref_", ""):
            unresolved += (bisect_right(days, inputs[prefix+"end"])
                           - bisect_left(days, inputs[prefix+"start"]))
    digest = hashlib.sha256(json.dumps([actual,base],separators=(",",":")).encode()).hexdigest()
    return dict(period=period, reference=reference, scope_ids=ids,
                scope_products=sorted({r[-1] for r in actual}), source_hash=digest,
                unresolved=unresolved)


def _evidence(db, inputs, rows, total, ids):
    if not isinstance(rows,list) or not 1 <= len(rows) <= 30000:
        raise ValueError("请提供 1 至 30000 行素材明细")
    summary = material_tags.calculate(rows,total)
    ledger = {(a,d):v for a,d,v in db.execute("""
        SELECT s.account_id,s.date,s.spend FROM ad_spend s
        JOIN ad_accounts a ON a.account_id=s.account_id
        WHERE a.client=:client AND (:account_id='' OR a.account_id=:account_id)
        AND s.date BETWEEN MAX(:start,a.start_date) AND :end""", inputs) if a in ids}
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
    target = _bps(data.get("target_bps", 1500), "增速封顶目标", 1500)
    if target == 0:
        raise ValueError("增速封顶目标须大于 0")
    inputs = dict(client=client, account_id=account, start=start.isoformat(), end=end.isoformat(),
                  ref_start=ref_start.isoformat(), ref_end=ref_end.isoformat(),
                  quality_bps=quality, first_bps=first, target_bps=target, **_scope(data))
    if ("customer_amount" in data) == ("customer_bps" in data):
        raise ValueError("对客返点须选择金额或比例其中一种")
    if "customer_amount" in data:
        inputs["customer_amount"] = cents(data["customer_amount"], "对客返点")
    else:
        inputs["customer_bps"] = _bps(data["customer_bps"], "对客返点比例")

    source = _source(db,inputs)
    period, reference = source["period"], source["reference"]
    complete = not (period["missing"] or reference["missing"])
    result = dict(inputs=inputs, **source, complete=complete,
                  growth_rule="prorated_v3", growth_pct=None, growth_rate_pct=None, met=False, material_pct=None if tagged else (quality+first)/4000,
                  material=None, growth=None, increment=None, customer=None,
                  total=None, profit=None, version=None)
    if period["missing"]:
        return result
    spend = period["spend"]
    if tagged:
        summary,evidence = _evidence(db,inputs,data["material_rows"],spend,set(source["scope_ids"]))
        result["material_summary"] = summary
        inputs.update(quality_bps=summary["quality_bps"],first_bps=summary["first_bps"])
        result["material_pct"] = ((summary["quality_cents"]+summary["first_cents"])*2.5/spend if spend else None)
        material = summary["material_cents"]
        if capture is not None:
            capture.append(evidence)
    else:
        material = _round(Fraction(spend * (quality + first), 400000))
    customer = (inputs["customer_amount"] if "customer_amount" in inputs else
                _round(Fraction(spend * inputs["customer_bps"], 10000)))
    if reference["missing"]:
        # These two components depend solely on the complete incentive period.
        # A partial reference never determines growth, discounts or net profit.
        result.update(material=material, customer=customer)
        return result
    # Normalize the reference total to the incentive period length, without rounding.
    equivalent = Fraction(reference["spend"] * period["days"], reference["days"])
    delta = spend - equivalent
    ratio = delta / equivalent if equivalent else None
    completion = (min(Fraction(1), max(Fraction(0), ratio / Fraction(target, 10000)))
                  if ratio is not None else Fraction(0))
    met = ratio is not None and ratio >= Fraction(target, 10000)
    growth = _round(Fraction(spend, 100) * completion)
    increment = _round(max(0, delta) * Fraction(15, 1000))
    if reference["spend"] == 0:
        scenarios = []
        for g in (0, _round(Fraction(spend, 100))):
            sub = material + increment + g
            discounted = _round(Fraction(sub * 7, 10))
            scenarios.append(dict(growth=g, subtotal=sub, total=discounted, profit=discounted - customer))
        result.update(material=material, increment=increment, customer=customer,
                      policy_pending=True, scenarios=scenarios)
        return result
    total = material + growth + increment
    result.update(growth_pct=float(ratio * 100) if ratio is not None else None,
                  growth_rate_pct=float(completion), met=met,
                  material=material, growth=growth, increment=increment, customer=customer,
                  total=total, profit=total-customer)
    canonical = json.dumps(result, sort_keys=True, separators=(",", ":"))
    result["version"] = hashlib.sha256(canonical.encode()).hexdigest()
    return result


def _snapshot(row):
    return dict(json.loads(row["result"]), id=row["id"], actor=row["actor"], created_at=row["created_at"])


def _assess(db, snapshot, review_index, sources):
    """Retain historical results unchanged. Legacy rows require a fresh calculation."""
    p = snapshot["inputs"]
    key = (p["client"], p["account_id"], tuple(p.get("account_ids", [])), p.get("product", ""),
           p["start"], p["end"], p["ref_start"], p["ref_end"])
    if key not in sources:
        try:
            sources[key] = _source(db, p, review_index)
        except ValueError:
            sources[key] = None
    live = sources[key]
    zero_ref = snapshot.get("reference", {}).get("spend") == 0
    if live is None:
        snapshot.update(stale=True, unresolved=0, overlap=False)
        snapshot.setdefault("scope_ids", [])
        if zero_ref:
            snapshot["policy_pending"] = True
        return snapshot
    zero_ref = zero_ref or (not live["reference"]["missing"] and live["reference"]["spend"] == 0)
    pending = live["unresolved"]
    snapshot.setdefault("scope_ids", live["scope_ids"])
    snapshot.update(unresolved=pending, overlap=False,
                    stale=bool(pending or zero_ref or snapshot.get("source_hash") != live["source_hash"]
                               or snapshot.get("growth_rule") != "prorated_v3"))
    if zero_ref:
        snapshot["policy_pending"] = True
    return snapshot


def assess(db, row):
    return _assess(db, _snapshot(row), None, {})


def mark_overlaps(rows):
    """An account-day contributing to two current estimates prevents summation."""
    windows = {}
    for row in rows:
        row["overlap"] = False
        if not row["stale"]:
            for key in row["scope_ids"]:
                windows.setdefault((row["inputs"]["client"],key),[]).append(row)
    for group in windows.values():
        rightmost = None
        for row in sorted(group,key=lambda r:r["inputs"]["start"]):
            if rightmost and row["inputs"]["start"] <= rightmost["inputs"]["end"]:
                row["overlap"] = rightmost["overlap"] = True
            if not rightmost or row["inputs"]["end"] > rightmost["inputs"]["end"]:
                rightmost = row
    return rows


def _assessed_rows(db, visible_sql, params):
    # A period crossing the requested boundary may overlap an entirely hidden
    # quote. Include peers spanning any visible incentive day before filtering.
    rows = db.execute(f"""
        WITH visible AS ({visible_sql}), bounds AS (
            SELECT s.client, MIN(json_extract(s.result,'$.inputs.start')) AS lo,
                   MAX(json_extract(s.result,'$.inputs.end')) AS hi
            FROM visible v JOIN ad_profit_snapshots s ON s.id=v.id GROUP BY s.client
        )
        SELECT s.*, v.id IS NOT NULL AS visible
        FROM bounds b JOIN ad_profit_snapshots s ON s.client=b.client
        LEFT JOIN visible v ON s.id=v.id
        WHERE json_extract(s.result,'$.inputs.end') >= b.lo
          AND json_extract(s.result,'$.inputs.start') <= b.hi
        ORDER BY s.id DESC""", params)
    snapshots, visible = [], set()
    for row in rows:
        snapshots.append(_snapshot(row))
        if row["visible"]:
            visible.add(row["id"])
    review_index = _review_index(db, (s["inputs"] for s in snapshots))
    sources = {}
    for snapshot in snapshots:
        _assess(db, snapshot, review_index, sources)
    return [s for s in mark_overlaps(snapshots) if s["id"] in visible]


def assessed_snapshots(db, *, client=None, start=None, end=None):
    """Latest id first, with inclusive incentive dates and all live overlaps."""
    from ads import asday
    if start is not None:
        asday(start)
    if end is not None:
        asday(end)
    if start and end and start > end:
        raise ValueError("起始日不能晚于结束日")
    return _assessed_rows(db, """
        SELECT id FROM ad_profit_snapshots
        WHERE (:client IS NULL OR client=:client)
          AND (:start IS NULL OR json_extract(result,'$.inputs.end')>=:start)
          AND (:end IS NULL OR json_extract(result,'$.inputs.start')<=:end)
        """, dict(client=client, start=start, end=end))


def save(db, data):
    from ads import SHANGHAI, required
    capture = []
    result = preview(db, data, capture=capture)
    if result["unresolved"]:
        raise ValueError("千川存在未入账或未清差额，请先完成日耗核对再保存")
    if not result["complete"]:
        raise ValueError("消耗数据不完整，请补齐后重新试算")
    if result.get("policy_pending"):
        raise ValueError("参照期零消耗，政策待确认，仅可试算")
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
    return _assessed_rows(db, "SELECT id FROM ad_profit_snapshots WHERE version=?",
                          (result["version"],))[0]


def history(db, query):
    from ads import required
    client = required(query, "client", "客户")
    if "material_version" in query:
        if "snapshot" in query:
            raise ValueError("请分别查询利润快照和素材明细")
        row = db.execute("""SELECT e.evidence FROM ad_profit_materials e JOIN ad_profit_snapshots p
            ON p.version=e.version WHERE p.client=? AND p.version=?""",
            (client, required(query,"material_version","素材版本"))).fetchone()
        if not row:
            raise ValueError("未找到该客户的素材明细")
        return {"rows":json.loads(row[0])}
    target = None
    if "snapshot" in query:
        target = query["snapshot"]
        if isinstance(target, str) and re.fullmatch(r"[1-9][0-9]{0,18}", target):
            target = int(target)
        if type(target) is not int or not 0 < target < 2**63:
            raise ValueError("快照编号须为正整数")
    snapshots = _assessed_rows(db, """
        SELECT id FROM (SELECT id FROM ad_profit_snapshots WHERE client=:client ORDER BY id DESC LIMIT 20)
        UNION SELECT id FROM ad_profit_snapshots WHERE client=:client AND id=:target
        """, dict(client=client, target=target))
    if target is not None and not any(s["id"] == target for s in snapshots):
        raise ValueError("未找到该客户的利润快照")
    return {"rows": snapshots}
