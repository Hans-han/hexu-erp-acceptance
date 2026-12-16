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
        hot = report.get("hot_check")
        if hot:
            # Only aggregate verification evidence belongs in connection health.
            stock_totals["hot_check"] = {k: hot[k] for k in (
                "state", "attempted_at", "last_success_at", "total_barcodes",
                "checked_barcodes", "checked_rows", "reason"
            )}
        return report["end"], len(report["rows"]), now-stamp > timedelta(hours=4)

    def daily():
        days = query_feeds.validate_feed(agent_read.load())["days"]
        day = max(k for k,v in days.items() if v)
        stamp = datetime.strptime(day, "%Y-%m-%d").date()
        if stamp > now.date():
            raise ValueError
        return day, len(days[day]), stamp < now.date()-timedelta(days=1)

    if os.getenv("ERP_JKY_INVENTORY_FILE","").strip():
        item = check("stock","吉客云库存","条库存记录", stock)
        if item["ok"]:
            item.update(stock_totals)
            hot = item.get("hot_check")
            if not hot or hot["state"] != "complete":
                label = "未提供锁定量复核记录"
                if hot:
                    label = ("锁定量复核失败" if hot["state"] == "failed" else
                             f"锁定量部分复核 {hot['checked_barcodes']}/{hot['total_barcodes']}")
                prefix = "增量延迟 · " if item["state"] == "更新延迟" else ""
                item.update(ok=False, state=prefix+label)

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
            if report.get('pull_plan'):
                details['pull_plan'] = report['pull_plan']
            available=report["available_kinds"]
            failed=set(report.get("failed_kinds",[]))
            pending=set(report.get("pending_kinds",[]))
            if not pending <= failed or not (set(available)|failed)<=labels.keys():
                raise ValueError
            def batch_attempt(r):
                return r.get("batch_attempted_at") or r.get("attempted_at")
            if batch_attempt(report):
                details["attempted_at"]=datetime.strptime(batch_attempt(report),"%Y-%m-%d %H:%M:%S").strftime("%Y-%m-%d %H:%M:%S")
            def issue_text():
                names=lambda keys: "、".join(label for kind,label in labels.items() if kind in keys)
                return " · ".join(filter(None,(
                    names(failed-pending)+"失败" if failed-pending else "",
                    names(pending)+"待续采" if pending else "")))
            if not available:
                if pending:
                    details.update(ok=False,state=issue_text(),unit=" 类可查资料")
                raise ValueError
            # Failed refreshes may retain an older, readable snapshot. Its date
            # must not replace a current success or be reported as a new sync.
            succeeded=[kind for kind in available if kind not in failed]
            readable=succeeded or available
            times=report.get("observed_by_kind")
            if times:
                # The oldest successful cutoff governs freshness. A completed retry
                # cannot refresh the date on the other categories in the same file.
                as_of=min(times[k] for k in readable)
                stamp=datetime.strptime(as_of,"%Y-%m-%d %H:%M:%S").replace(tzinfo=now.tzinfo)
                if stamp>now:
                    raise ValueError
                stale=now-stamp>timedelta(hours=24)
            else:
                chosen=readable[0]
                if chosen!="customer_balance":
                    original=report
                    report=jky_financial.read(path,{"kind":chosen})
                    if (batch_attempt(report)!=batch_attempt(original) or
                        report["available_kinds"]!=available or set(report.get("failed_kinds",[]))!=failed or
                        set(report.get("pending_kinds",[]))!=pending):
                        raise ValueError
                if report["state"] not in ("ready","stale"):
                    raise ValueError
                stale=report["state"]=="stale"
                as_of=report["observed_at"]
            if failed:
                state=("部分成功 · "+issue_text() if succeeded else
                       (issue_text() if pending else "同步失败")+" · 保留上次快照")
                details.update(ok=False,state=state+(" · 更新延迟" if stale else ""),unit=" 类可查资料")
            return as_of,len(available),stale
        item=check("supplier","吉客云财务"," 类已同步资料",finance)
        item.update(details)
        plan = details.get('pull_plan') or {}
        if plan.get('expired') or plan.get('overdue'):
            reason = '定时采集已到期' if plan.get('expired') else '未按计划更新'
            item.update(ok=False, state=reason if item['state']=='已同步' else reason+' · '+item['state'])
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
