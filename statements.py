"""Month-by-month agency statements. Amounts are integer fen; archives never post cash."""
import base64
import calendar
from collections import defaultdict
from datetime import datetime
import hashlib
import json
import re

import ads
import agency_overview
import jobs
import reconciliation


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS agency_statements (
        id INTEGER PRIMARY KEY, client TEXT NOT NULL REFERENCES ad_clients(client),
        month TEXT NOT NULL, revision INTEGER NOT NULL, digest TEXT NOT NULL,
        actor TEXT NOT NULL, created_at TEXT NOT NULL, payload TEXT NOT NULL,
        customer_xlsx BLOB NOT NULL, internal_xlsx BLOB NOT NULL,
        UNIQUE(client, month, revision))""")


def _spend(db, client, start, end):
    ledger = {(r["account_id"], r["date"]): r for r in db.execute("""
        SELECT s.account_id,s.date,s.spend,s.eligible,v.version
        FROM ad_spend s JOIN ad_accounts a USING(account_id)
        LEFT JOIN ad_record_versions v ON v.kind='spend' AND v.record_key=s.account_id AND v.date=s.date
        WHERE a.client=? AND s.date BETWEEN ? AND ?""", (client, start, end))}
    reviews = {(r["advertiser_id"], r["day"]): r for r in
               reconciliation.pending_review(db, end, (ads.asday(start)-ads.DAY).isoformat())
               if r["customer"] == client}
    rows = []
    for key, product, opened in db.execute("""SELECT account_id,product,start_date FROM ad_accounts
            WHERE client=? AND start_date<=? ORDER BY account_id""", (client, end)):
        day = ads.asday(max(start, opened))
        while day.isoformat() <= end:
            date = day.isoformat()
            r = ledger.get((key, date))
            review = reviews.get((key, date))
            rows.append(dict(day=date, account=key, product=product, amount=r["spend"] if r else None,
                             eligible=r["eligible"] if r else None, version=r["version"] if r else None,
                             review_amount=review["effective_cents"] if review else None))
            day += ads.DAY
    reported = [r["amount"] for r in rows if r["amount"] is not None]
    missing = len(rows)-len(reported)
    return dict(rows=rows, expected=len(rows), posted=len(reported), missing=missing,
                pending=sum(r["review_amount"] is not None for r in rows),
                known=sum(reported) if reported else None,
                amount=sum(reported) if reported and not missing else None)


def _deposits(db, client, start, end):
    # All customer cash, including unrestricted receipts applied to trade orders.
    # The movement signs match deposit_events and include prior-period reversals.
    balances = {}
    events = []
    for ref, day, amount, account, prior in db.execute("""
            SELECT d.ref,d.received_on,d.amount,d.account_id,
                   COALESCE((SELECT SUM(e.delta) FROM deposit_events e
                             WHERE e.deposit_ref=d.ref AND e.day<?),0)
            FROM customer_deposits d WHERE d.client=? AND d.received_on<=?
            ORDER BY d.received_on,d.ref""", (start, client, end)):
        opening = amount + prior if day < start else 0
        balances[ref] = dict(ref=ref, day=day, account=account, opening=opening, closing=opening)
        if day >= start:
            events.append(dict(day=day, kind="到账", ref=ref, deposit_ref=ref, amount=amount, target=None))
    labels = {"advance": "归还垫款", "ad_funding": "广告充值", "order": "订单核销"}
    for ref, original, day, amount, kind, target in db.execute("""
            SELECT u.ref,u.deposit_ref,u.applied_on,u.amount,u.target_type,u.target FROM deposit_uses u
            JOIN customer_deposits d ON d.ref=u.deposit_ref
            WHERE d.client=? AND u.applied_on BETWEEN ? AND ?""", (client, start, end)):
        events.append(dict(day=day, kind=labels[kind], ref=ref, deposit_ref=original,
                           amount=-amount, target=target))
    for ref, original, day, amount, use in db.execute("""
            SELECT a.ref,a.deposit_ref,a.day,a.amount,a.use_ref FROM deposit_adjustments a
            JOIN customer_deposits d ON d.ref=a.deposit_ref
            WHERE d.client=? AND a.day BETWEEN ? AND ?""", (client, start, end)):
        events.append(dict(day=day, kind="核销冲正" if use else "退款", ref=ref, deposit_ref=original,
                           amount=amount, target=use))
    events.sort(key=lambda e: (e["day"], e["kind"], e["ref"]))
    totals = defaultdict(int)
    for event in events:
        balances[event["deposit_ref"]]["closing"] += event["amount"]
        totals[event["kind"]] += event["amount"]
    touched = {e["deposit_ref"] for e in events}
    lots = [r for r in balances.values() if r["opening"] or r["ref"] in touched]
    return dict(opening=sum(r["opening"] for r in lots), receipts=totals["到账"],
                applied=-sum(totals[label] for label in labels.values()),
                reversed=totals["核销冲正"], refunded=-totals["退款"],
                closing=sum(r["closing"] for r in lots), lots=lots, events=events)


def _advances(db, client, start, end):
    payments = defaultdict(list)
    for ref, loan, day, amount in db.execute("""
            SELECT p.ref,p.advance_ref,p.date,p.amount FROM effective_repayments p
            JOIN ad_advances a ON a.ref=p.advance_ref
            WHERE a.client=? AND p.date<=? ORDER BY p.date,p.ref""", (client, end)):
        kind = "预存冲正" if amount < 0 else "预存抵还" if ref.startswith("PRE-") else "直接回款"
        payments[loan].append(dict(day=day, ref=ref, kind=kind, amount=amount))
    rows = []
    for row in db.execute("""SELECT ref,date,due,amount,owner,account_id FROM ad_advances
            WHERE client=? AND date<=? ORDER BY date,ref""", (client, end)):
        r = dict(row)
        previous = r["date"] < start
        paid_before = sum(p["amount"] for p in payments[r["ref"]] if p["day"] < start)
        events = [p for p in payments[r["ref"]] if p["day"] >= start]
        opening = r["amount"]-paid_before if previous else 0
        if previous and not opening and not events:
            continue
        principal = 0 if previous else r["amount"]
        repaid = sum(p["amount"] for p in events)
        closing = opening+principal-repaid
        rows.append(dict(**r, opening=opening, principal=principal, repaid=repaid, closing=closing,
                         payments=events, overdue=closing if r["due"] < end else 0))
    totals = {k:sum(r[k] for r in rows) for k in ("opening","principal","repaid","closing","overdue")}
    return dict(**totals, rows=rows)


def _rebates(db, client, start, end):
    # Count actual receipts only in the month containing the effective period
    # end. Multi-client awards have no customer allocation; never prorate them.
    rows = []
    for r in ads.rebates(db, ads.asday(end))["rows"]:
        if r["client"] != client and client not in r["pooled_clients"]:
            continue
        if r["period_end"] < start or r["period_start"] > end:
            continue
        actual = r["actual"] if r["closed"] else None
        if r["pooled_clients"]:
            status = "合并客户未分摊"
        elif not r["closed"]:
            status = "未到结算日"
        elif r["decision"] == "同组未选":
            status = "同组未选"
        elif r["estimated"] is None:
            status = r["decision"]
        else:
            status = "计入" if actual is not None else "待实结"
        record = {k:r[k] for k in ("policy_id","name","period","period_start","period_end","layer",
                                    "basis","base","estimated","decision","difference")}
        record.update(actual=actual, version=r["confirmation_version"] if r["closed"] else 0, status=status)
        rows.append(record)
    result = dict(rows=rows)
    for layer in ("customer","agency"):
        due = [r for r in rows if r["layer"] == layer and r["status"] not in
               ("合并客户未分摊","未到结算日","同组未选")]
        values = [r["actual"] for r in due if r["status"] == "计入"]
        result[layer] = dict(known=sum(values) if values else None, pending=len(due)-len(values),
                             amount=sum(values) if values and len(values)==len(due) else None)
    return result


def _build(db, client, month, today):
    begin = ads.asday(month+"-01")
    last = begin.replace(day=calendar.monthrange(begin.year, begin.month)[1])
    if begin > today:
        raise ValueError("不能选择未来账月")
    start, end = begin.isoformat(), min(last, today).isoformat()
    spend = _spend(db, client, start, end)
    rebates = _rebates(db, client, start, end)
    snapshots = agency_overview._profits(db, start, end, client=client)
    included = [r for r in snapshots if r["status"] == "计入"]
    warnings = []
    if last >= today:
        warnings.append("账月尚未结束")
    if not spend["expected"]:
        warnings.append("无启用账户")
    if spend["missing"]:
        warnings.append(f"缺报 {spend['missing']} 个账户日")
    if spend["pending"]:
        warnings.append(f"待复核 {spend['pending']} 个账户日")
    if rebates["customer"]["pending"]:
        warnings.append(f"对客返点待核 {rebates['customer']['pending']} 项")
    return dict(client=client, month=month, start=start, end=end, warnings=warnings, spend=spend,
                deposits=_deposits(db, client, start, end), advances=_advances(db, client, start, end),
                rebates=rebates, snapshots=snapshots, included=len(included),
                profit=sum(r["profit"] for r in included) if included else None)


def _yuan(fen):
    if fen is None:
        return None
    if abs(fen) > 999999999999999:
        # Excel stores only 15 significant numeric digits.
        return ("-" if fen < 0 else "") + f"{abs(fen)//100}.{abs(fen)%100:02d}"
    return fen / 100


def _customer_rows(s):
    """Explicit export allowlist. No staff, source references, platform terms or estimates."""
    spend, deposits, advances = s["spend"], s["deposits"], s["advances"]
    yield ("消耗", "已报金额", s["month"], None, _yuan(spend["known"]),
           f"已报 {spend['posted']} / {spend['expected']} 个账户日")
    yield ("消耗", "整期账本", s["month"], None, _yuan(spend["amount"]),
           "缺报留空，待复核金额以最终核对为准")
    customer = s["rebates"]["customer"]
    yield ("对客返点", "本期实结", s["month"], None, _yuan(customer["amount"]),
           "尚有待核项目" if customer["pending"] else "金额为空表示没有可汇总的实结")
    for key, label in (("opening","期初余额"),("receipts","本期到账"),("applied","本期核销"),
                       ("reversed","核销冲正"),("refunded","本期退款"),("closing","期末余额")):
        yield ("预存汇总", label, s["month"], None, _yuan(deposits[key]), "含客户通用预存及订单核销")
    for key, label in (("opening","期初未回"),("principal","新增本金"),("repaid","净回款"),
                       ("closing","期末未回"),("overdue","其中逾期")):
        yield ("垫款汇总", label, s["month"], None, _yuan(advances[key]), "净回款已含预存抵还及冲正")
    for r in s["rebates"]["rows"]:
        if r["layer"] == "customer" and r["status"] not in ("同组未选", "未到结算日"):
            ok = r["status"] == "计入"
            yield ("对客返点明细", "实结" if ok else "待核", r["period"], None,
                   _yuan(r["actual"]) if ok else None, "结算日 "+r["period_end"])
    for i, r in enumerate(advances["rows"], 1):
        label = f"垫款 {i}"
        yield (label, "期初未回", s["start"], r["account_id"], _yuan(r["opening"]), "到期 "+r["due"])
        if r["principal"]:
            yield (label, "新增本金", r["date"], r["account_id"], _yuan(r["principal"]), None)
        for p in r["payments"]:
            yield (label, p["kind"], p["day"], r["account_id"], _yuan(p["amount"]), "正数减少未回本金")
        yield (label, "期末未回", s["end"], r["account_id"], _yuan(r["closing"]), "到期 "+r["due"])
    for r in deposits["events"]:
        yield ("预存明细", r["kind"], r["day"], None, _yuan(r["amount"]), "正数增加余额，负数减少余额")
    for r in spend["rows"]:
        note = "缺报" if r["amount"] is None else "已报"
        if r["review_amount"] is not None:
            note += " · 待复核"
        yield ("账户日耗", "账本消耗", r["day"], r["account"], _yuan(r["amount"]), note)


def _internal_rows(s):
    for r in s["spend"]["rows"]:
        yield ("合格消耗", r["product"], r["day"], r["account"], _yuan(r["eligible"]),
               f"账本版本 {r['version']}" if r["version"] else "缺报")
        if r["review_amount"] is not None:
            yield ("千川待复核", "待核金额", r["day"], r["account"], _yuan(r["review_amount"]), "未并入账本")
    for r in s["deposits"]["events"]:
        yield ("预存凭证", r["ref"], r["day"], None, _yuan(r["amount"]),
               r["kind"]+" · 原预存 "+r["deposit_ref"]+" · "+(r["target"] or ""))
    for i, r in enumerate(s["advances"]["rows"], 1):
        yield (f"垫款 {i}", r["ref"], r["date"], r["account_id"], _yuan(r["amount"]), r["owner"])
        for p in r["payments"]:
            yield ("回款凭证", p["ref"], p["day"], r["account_id"], _yuan(p["amount"]), r["ref"])
    yield ("平台返点", "本期实结", s["month"], None, _yuan(s["rebates"]["agency"]["amount"]), "不含未分摊合并政策")
    for r in s["rebates"]["rows"]:
        layer = "平台" if r["layer"] == "agency" else "对客"
        yield (layer+"政策", r["policy_id"], r["period"], None, _yuan(r["actual"]),
               f"{r['status']} · 实结 V{r['version']} · {r['name']}")
        yield (layer+"试算", r["policy_id"], r["period"], None, _yuan(r["estimated"]), r["decision"])
    yield ("返点利润", "计入试算", s["month"], None, _yuan(s["profit"]), "仅含有效、无重叠、月内完整快照")
    for r in s["snapshots"]:
        yield ("利润试算", f"#{r['id']}", r["start"]+" 至 "+r["end"], None, _yuan(r["profit"]),
               r["status"]+" · "+r["actor"]+" · "+", ".join(r["accounts"]))


def _workbook(s, revision, internal):
    title = "内部版 · 请勿外发" if internal else "客户核对版"
    rows = [("广告月度对账单", s["client"], s["month"], f"V{revision}", None, title),
            ("核对范围", "北京时间", s["start"]+" 至 "+s["end"], None, None,
             "、".join(s["warnings"]) or "请核对账本与实际收付"),
            ("口径", "分项核对", None, None, None, "各项独立列示，汇总与明细不重复相加")]
    rows.extend(_customer_rows(s))
    if internal:
        rows.extend(_internal_rows(s))
    if len(rows) > 1048575:
        raise ValueError("账单超过单张工作表行数限制")
    return jobs.xlsx(["项目","内容","日期或周期","广告账户","金额（元）","备注"], rows)


def _revision(value):
    if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,18}", value):
        value = int(value)
    if type(value) is not int or not 0 < value < 2**63:
        raise ValueError("请提供有效的账单版本号")
    return value


def api(db, method, data, query, who):
    who = dict(who)
    demo = who.get("demo") is True
    if demo and (method != "GET" or "download" in query):
        raise ValueError("演示环境仅供浏览")
    if who["role"] == "customer" or (not demo and who["role"] not in ("admin","finance")):
        raise ValueError("仅管理员和财务可查月度对账单")
    if method not in ("GET","POST"):
        raise ValueError("请使用 GET 或 POST")
    if method == "POST" and (query or set(data)-{"client","month","digest","expected_revision","_actor"}):
        raise ValueError("存档只支持指定客户、账月、预览摘要及预期版本")
    if method == "GET" and set(query)-{"client","month","revision","download"}:
        raise ValueError("不支持的对账单查询参数")
    today = ads.today()
    if method == "GET" and not query:
        return dict(clients=[r[0] for r in db.execute("SELECT client FROM ad_clients ORDER BY client")],
                    month=(today.replace(day=1)-ads.DAY).isoformat()[:7], current=today.isoformat()[:7])
    args = data if method == "POST" else query
    client = ads.required(args, "client", "客户")
    ads.ensure_client(db, client)
    month = ads.required(args, "month", "账月")
    ads.asday(month+"-01")
    key = (client, month)
    if method == "GET" and "download" in query:
        kind = query["download"]
        if kind not in ("customer", "internal"):
            raise ValueError("请选择客户版或内部版")
        revision = _revision(query.get("revision"))
        row = db.execute(f"""SELECT {kind}_xlsx FROM agency_statements
            WHERE client=? AND month=? AND revision=?""", (*key, revision)).fetchone()
        if not row:
            raise ValueError("找不到指定客户和账月的账单版本")
        title = "客户核对版" if kind == "customer" else "内部版勿外发"
        safe = re.sub(r'[^\w.-]', '_', client)[:45]
        return dict(filename=f"广告对账单_{safe}_{month}_V{revision}_{title}.xlsx",
                    content=base64.b64encode(row[0]).decode("ascii"))
    history = [dict(r) for r in db.execute("""SELECT revision,digest,actor,created_at FROM agency_statements
        WHERE client=? AND month=? ORDER BY revision DESC""", key)]
    latest = history[0]["revision"] if history else 0
    if method == "GET" and "revision" in query:
        revision = _revision(query["revision"])
        row = db.execute("""SELECT payload,digest FROM agency_statements
            WHERE client=? AND month=? AND revision=?""", (*key, revision)).fetchone()
        if not row:
            raise ValueError("找不到指定客户和账月的账单版本")
        return dict(statement=json.loads(row["payload"]), digest=row["digest"], revision=revision,
                    latest_revision=latest, history=history)
    statement = _build(db, client, month, today)
    payload = json.dumps(statement, sort_keys=True, ensure_ascii=False, separators=(",",":"))
    digest = hashlib.sha256(payload.encode()).hexdigest()
    if method == "GET":
        return dict(statement=statement, digest=digest, revision=None, latest_revision=latest, history=history)
    if not db.in_transaction:
        raise RuntimeError("存档须在写事务内完成")
    expected = ads.expected_version({"expected_version": data.get("expected_revision")})
    if digest != data.get("digest"):
        raise ValueError("账单依据版本已变化，请重新预览并核对")
    if latest and digest == history[0]["digest"] and expected in (latest, latest-1):
        return dict(revision=latest, digest=digest, duplicate=True)
    if latest != expected:
        raise ValueError("账单版本已变化，请刷新后重新预览")
    revision = latest+1
    actor = ads.required(who, "name", "存档人")
    stamp = datetime.now(ads.SHANGHAI).isoformat(timespec="seconds")
    db.execute("""INSERT INTO agency_statements
        (client,month,revision,digest,actor,created_at,payload,customer_xlsx,internal_xlsx)
        VALUES(?,?,?,?,?,?,?,?,?)""",
        (*key, revision, digest, actor, stamp, payload, _workbook(statement, revision, False),
         _workbook(statement, revision, True)))
    return dict(revision=revision, digest=digest, duplicate=False)
