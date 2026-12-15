"""Health of independently published read-only feeds. Never contact upstream here."""
from datetime import datetime, timedelta, timezone
import os
import agent_read
import jackyun_report
import query_feeds


def stock_counts(rows):
    if isinstance(rows, (str, bytes, dict)):
        raise ValueError("rows must be an iterable of dicts")
    try:
        iterator = iter(rows)
    except TypeError as exc:
        raise ValueError("rows must be an iterable of dicts") from exc

    max_safe = 9007199254740991
    positive_rows = 0
    negative_rows = 0
    zero_rows = 0
    test_positive_rows = 0

    for row in iterator:
        if not isinstance(row, dict):
            raise ValueError("each row must be a dict")
        if "useQuantity" not in row or "warehouseName" not in row:
            raise ValueError("missing required field")

        qty = row["useQuantity"]
        warehouse = row["warehouseName"]

        if isinstance(qty, bool) or not isinstance(qty, int) or abs(qty) > max_safe:
            raise ValueError("invalid useQuantity")
        if not isinstance(warehouse, str):
            raise ValueError("invalid warehouseName")

        if qty > 0:
            positive_rows += 1
            if "测试" in warehouse:
                test_positive_rows += 1
        elif qty < 0:
            negative_rows += 1
        else:
            zero_rows += 1

    return {
        "positive_rows": positive_rows,
        "negative_rows": negative_rows,
        "zero_rows": zero_rows,
        "test_positive_rows": test_positive_rows,
    }


def status(who, demo, *, now=None):
    if demo or not who or who["role"] == "customer" or ("ad_scoped" in who.keys() and who["ad_scoped"]):
        return []
    now = now or datetime.now(timezone(timedelta(hours=8)))
    sources = []

    def check(key, title, unit, read):
        item = dict(channel=key, name=title, unit=unit, checked_at=now.strftime("%Y-%m-%d %H:%M:%S"))
        try:
            end, count, stale = read()
            item.update(ok=True, state="更新延迟" if stale else "已同步", as_of=end, count=count)
        except (KeyError, OSError, ValueError, TypeError, RecursionError, OverflowError):
            item.update(ok=False, state="读取失败", as_of=None, count=None)
        sources.append(item)
        return item

    stock_totals = {}
    def stock():
        report = jackyun_report.load_report(os.environ["ERP_JKY_INVENTORY_FILE"])
        stamp = datetime.strptime(report["end"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=now.tzinfo)
        if stamp > now or report.get("kind") != "inventory":
            raise ValueError
        if who["role"]=="admin" or agent_read.allowed(who,demo):
            stock_totals.update(stock_counts(report["rows"]))
        return report["end"], len(report["rows"]), now-stamp > timedelta(hours=4)

    def daily():
        days = query_feeds.validate_feed(agent_read.load())["days"]
        day = max(k for k,v in days.items() if v)
        stamp = datetime.strptime(day, "%Y-%m-%d").date()
        if stamp > now.date():
            raise ValueError
        return day, len(days[day]), stamp < now.date()-timedelta(days=1)

    if os.getenv("ERP_JKY_INVENTORY_FILE","").strip():
        check("stock","吉客云库存","条库存记录", stock).update(stock_totals)
    def orders():
        import order_snapshot
        page = order_snapshot.page(os.environ["ERP_JKY_ORDERS_FILE"])
        if page["state"] not in ("ready", "stale"):
            raise ValueError
        return page["end"], page["total"], page["state"]=="stale"

    if os.getenv("ERP_JKY_ORDERS_FILE","") and (who["role"]=="admin" or agent_read.allowed(who,demo)):
        check("jackyun","吉客云销售单","条商品明细",orders)
    if os.getenv("ERP_JKY_FINANCE_FILE","") and (who["role"] in ("admin","finance") or agent_read.allowed(who,demo)):
        labels={"customer_balance":"客户余额","supplier_balance":"供应商余额","payable":"应付单","sales":"销售财务单"}
        details={}
        def finance():
            import jky_financial
            path=os.environ["ERP_JKY_FINANCE_FILE"]
            report=jky_financial.read(path,{"kind":"customer_balance"})
            available=report["available_kinds"]
            failed=set(report.get("failed_kinds",[]))
            if not (set(available)|failed)<=labels.keys():
                raise ValueError
            if report.get("attempted_at"):
                details["attempted_at"]=datetime.strptime(report["attempted_at"],"%Y-%m-%d %H:%M:%S").strftime("%Y-%m-%d %H:%M:%S")
            if not available:
                raise ValueError
            # Failed refreshes may retain an older, readable snapshot. Its date
            # must not replace a current success or be reported as a new sync.
            succeeded=[kind for kind in available if kind not in failed]
            chosen=(succeeded or available)[0]
            if chosen!="customer_balance":
                original=report
                report=jky_financial.read(path,{"kind":chosen})
                if (report.get("attempted_at")!=original.get("attempted_at") or
                    report["available_kinds"]!=available or set(report.get("failed_kinds",[]))!=failed):
                    raise ValueError
            if report["state"] not in ("ready","stale"):
                raise ValueError
            stale=report["state"]=="stale"
            if failed:
                names="、".join(label for kind,label in labels.items() if kind in failed)
                state=("部分成功 · "+names+"失败" if succeeded else "同步失败 · 保留上次快照")
                details.update(ok=False,state=state+(" · 更新延迟" if stale else ""),unit=" 类可查资料")
            return report["observed_at"],len(available),stale
        item=check("supplier","吉客云财务"," 类已同步资料",finance)
        item.update(details)
    if agent_read.allowed(who, demo):
        check("qianchuan_spend","千川代理商日报","个账户",daily)
    return sources


def attach(value, who, demo):
    live = status(who, demo)
    if live:
        value["live_sources"] = live
    for record in value.get("sources", []):
        for item in live:
            if item["channel"] == record["provider"]:
                record.update(name=item["name"], state=item["state"], last_success=item["as_of"],
                              watermark=(str(item["count"]) + " " + item["unit"]) if item["ok"] else None)
    return value
