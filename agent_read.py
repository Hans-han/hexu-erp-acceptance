"""Scope-checked, read-only access to daily advertising reports and previews."""
import json
import os
import sqlite3
from datetime import date, timedelta

import ad_profit
import agent_feed
import auto_profit
import ads

_DATE_KEYS = ("ref_start", "ref_end", "start", "end")


def allowed(who, demo):
    if demo or not who or not os.environ.get("ERP_AGENT_FILE", "").strip():
        return False
    keys = set(who.keys())
    role = who["role"] if "role" in keys else None
    if role == "customer" or ("ad_scoped" in keys and who["ad_scoped"]):
        return False
    if role == "admin":
        return True
    reader = os.environ.get("ERP_AGENT_READER", "").strip()
    if role != "viewer" or not reader:
        return False
    name = who["username"] if "username" in keys else (who["name"] if "name" in keys else None)
    return name == reader


def load():
    path = os.environ.get("ERP_AGENT_FILE", "").strip()
    if not path:
        raise ValueError("千川代理商报表未配置")
    try:
        with open(path, "r", encoding="utf-8") as f:
            feed = json.load(f)
    except (OSError,ValueError):
        raise ValueError("千川代理商报表不可用") from None
    if not isinstance(feed, dict):
        raise ValueError("千川代理商报表格式无效")
    days = feed.get("days")
    if (
        type(feed.get("version")) is not int
        or feed.get("version") != 1
        or not isinstance(days, dict)
        or not days
        or not all(isinstance(d, str) and isinstance(rows, list) for d, rows in days.items())
        or not any(days.values())
    ):
        raise ValueError("千川代理商报表格式无效")
    return feed


def profit(feed, data, *, contract_db=None):
    if not isinstance(feed, dict) or not isinstance(feed.get("days"), dict):
        raise ValueError("千川代理商报表格式无效")
    if not isinstance(data, dict):
        raise ValueError("请求参数格式错误")
    if ("algorithm" in data and data["algorithm"] != "auto_2026") or "rebate_batch" in data:
        raise ValueError("当前查询不支持该算法或素材批次")
    if data.get("save"):
        raise ValueError("代理商报表仅可试算")
    client = data.get("client").strip() if isinstance(data.get("client"), str) else ""
    if not client:
        raise ValueError("缺少客户")

    days = feed["days"]
    raw_acc = data.get("account_id")
    has_acc = raw_acc not in (None, "")
    has_ids = "account_ids" in data and data["account_ids"] is not None
    selected = None
    if has_ids:
        raw_ids = data["account_ids"]
        if has_acc or not isinstance(raw_ids, list) or not raw_ids:
            raise ValueError("请选择账户组合，不能与单账户同时指定")
        selected = {str(x).strip() for x in raw_ids if str(x).strip()}
    elif has_acc:
        selected = {str(raw_acc).strip()}

    all_rows = [(d, r) for d, rows in days.items() for r in rows if r.get("advertiser_id")]
    if selected is not None:
        in_scope_aids = selected
    else:
        in_scope_aids = {r["advertiser_id"] for _, r in all_rows if r.get("customer") == client}

    call_data = dict(data)
    is_auto = call_data.get("algorithm") == "auto_2026"
    provided = [k for k in _DATE_KEYS if call_data.get(k) not in (None, "")]
    ref_start_s = end_s = None
    if is_auto and len(provided) == 0:
        anchor_s = max(days)
        if call_data.get("as_of") not in (None, ""):
            anchor_s = min(anchor_s, ads.asday(call_data["as_of"]).isoformat())
        call_data["as_of"] = anchor_s
        end_d = date.fromisoformat(anchor_s)
        start_d = max(date(end_d.year, 1, 1), end_d - timedelta(days=6))
        ref_start_s = (start_d - timedelta(days=1) - (end_d - start_d)).isoformat()
        end_s = end_d.isoformat()
    elif len(provided) == 4:
        ref_start_s = ads.asday(call_data["ref_start"]).isoformat()
        end_s = ads.asday(call_data["end"]).isoformat()

    else:
        raise ValueError("请指定完整的两期日期")
    if ref_start_s > end_s:
        raise ValueError("参照期必须早于激励期")
    by_aid = {}
    for d, r in all_rows:
        aid = r["advertiser_id"]
        if aid in in_scope_aids:
            by_aid.setdefault(aid, []).append((d, r))

    client_companies = set()
    accounts = []
    spends = []
    for aid, entries in sorted(by_aid.items()):
        period_entries = [(d, r) for d, r in entries if ref_start_s is None or ref_start_s <= d <= end_s]
        if any(r.get("mismatch") for _, r in period_entries):
            raise ValueError("该账户在所选期间的竞价与商务归属不一致，请先核对归属")
        if len({r.get("customer") for _, r in period_entries}) > 1:
            raise ValueError("同一核算期存在归属冲突的账户")
        client_entries = [(d, r) for d, r in entries if r.get("customer") == client]
        if not client_entries or any(r["customer"] != client for _, r in period_entries):
            raise ValueError("账户不属于所选客户或存在归属变更，请按账户和日期分别核对")
        companies = {r.get("company_id") for _, r in (period_entries or client_entries)}
        if None in companies or "" in companies:
            raise ValueError("缺少公司归属")
        client_companies.update(companies)
        if len(client_companies) > 1:
            raise ValueError("不允许跨公司合计同名")
        first_day = min(d for d, _ in client_entries)
        start_date = min(ref_start_s, first_day) if ref_start_s else first_day
        accounts.append((aid, client, "巨量千川", start_date))
        for d, r in client_entries:
            if r.get("cost_cents") is not None:
                spends.append((aid, d, int(r["cost_cents"])))

    if not accounts or (selected and selected != {r[0] for r in accounts}):
        raise ValueError("未找到所选客户或账户")
    # The period start is a conservative coverage bound, never an asserted opening date.
    # Only real reported rows are available to the calculator. No writes to the ledger.
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    try:
        db.executescript(
            "CREATE TABLE erp_settings (key TEXT PRIMARY KEY, value TEXT);"
            "INSERT INTO erp_settings VALUES ('mode', 'production');"
            "CREATE TABLE ad_accounts (account_id TEXT PRIMARY KEY, client TEXT, product TEXT, start_date TEXT);"
            "CREATE TABLE ad_spend (account_id TEXT, date TEXT, spend INTEGER);"
            "CREATE TABLE ad_record_versions (kind TEXT, record_key TEXT, date TEXT, version INTEGER);"
        )
        db.executemany("INSERT INTO ad_accounts VALUES (?, ?, ?, ?)", accounts)
        db.executemany("INSERT INTO ad_spend VALUES (?, ?, ?)", spends)
        if is_auto:
            res = auto_profit.preview(
                db, call_data, demo=False, role="viewer", observation_only=True,
                contract_db=contract_db, company_id=next(iter(client_companies)),
            )
        else:
            res = ad_profit.preview(db, call_data)
    finally:
        db.close()
    res["version"] = None
    res["source"] = "qianchuan_agent"
    return res


def _fmt_cents(cents):
    sign = "-" if cents < 0 else ""
    v = abs(cents)
    return f"{sign}{v // 100}.{v % 100:02d} 元"


def assistant_answer(feed, args):
    req_day = args.get("date") if isinstance(args, dict) else None
    report = agent_feed.daily(feed, req_day)
    day, rows = report["day"], report["rows"]
    if not rows:
        return f"{day or req_day or '指定日期'}暂无千川代理日报数据。钱包余额尚未接入。"
    costs = [r["cost_cents"] for r in rows if r.get("cost_cents") is not None]
    bids = [r["bid_cents"] for r in rows if r.get("bid_cents") is not None]
    cost_txt = _fmt_cents(sum(costs)) if costs else "空(未采集)"
    if costs and len(costs) < len(rows):
        cost_txt += f"(缺{len(rows) - len(costs)}户)"
    bid_txt = _fmt_cents(sum(bids)) if bids else "空(未采集)"
    if bids and len(bids) < len(rows):
        bid_txt += f"(缺{len(rows) - len(bids)}户)"
    mismatches = sum(1 for r in rows if r.get("mismatch"))
    tail = f"，异常标记{mismatches}户" if mismatches else ""
    return f"{day} 千川代理日报 · 全部账户合计 ({len(rows)}户) 全域消耗 {cost_txt}，竞价消耗 {bid_txt}{tail}。钱包余额尚未接入。"
