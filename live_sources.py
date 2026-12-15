"""Health of independently published read-only feeds. Never contact upstream here."""
from datetime import datetime, timedelta, timezone
import os
import agent_read
import jackyun_report
import query_feeds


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

    def stock():
        report = jackyun_report.load_report(os.environ["ERP_JKY_INVENTORY_FILE"])
        stamp = datetime.strptime(report["end"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=now.tzinfo)
        if stamp > now or report.get("kind") != "inventory":
            raise ValueError
        return report["end"], len(report["rows"]), now-stamp > timedelta(hours=4)

    def daily():
        days = query_feeds.validate_feed(agent_read.load())["days"]
        day = max(k for k,v in days.items() if v)
        stamp = datetime.strptime(day, "%Y-%m-%d").date()
        if stamp > now.date():
            raise ValueError
        return day, len(days[day]), stamp < now.date()-timedelta(days=1)

    if os.getenv("ERP_JKY_INVENTORY_FILE","").strip():
        check("stock","吉客云库存","条库存记录", stock)
    def orders():
        import order_snapshot
        page = order_snapshot.page(os.environ["ERP_JKY_ORDERS_FILE"])
        if page["state"] not in ("ready", "stale"):
            raise ValueError
        return page["end"], page["total"], page["state"]=="stale"

    if os.getenv("ERP_JKY_ORDERS_FILE","") and (who["role"]=="admin" or agent_read.allowed(who,demo)):
        check("jackyun","吉客云销售单","条商品明细",orders)
    if os.getenv("ERP_JKY_FINANCE_FILE","") and (who["role"] in ("admin","finance") or agent_read.allowed(who,demo)):
        def finance():
            import jky_financial
            report=jky_financial.read(os.environ["ERP_JKY_FINANCE_FILE"],{"kind":"customer_balance"})
            if not report["available_kinds"]:
                raise ValueError
            if report["state"]=="unconfigured":
                report=jky_financial.read(os.environ["ERP_JKY_FINANCE_FILE"],{"kind":report["available_kinds"][0]})
            if report["state"] not in ("ready","stale"):
                raise ValueError
            return report["observed_at"],len(report["available_kinds"]),report["state"]=="stale"
        check("supplier","吉客云财务"," 类已同步资料",finance)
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
