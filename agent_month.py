"""Read-only month-to-date account history, isolated from the daily listing and settlement ledger."""
from collections import defaultdict
import re

import agent_feed
import query_feeds


def read(feed, day=None):
    days = query_feeds.validate_feed(feed)["days"]
    latest = max((d for d, records in days.items() if records), default=None)
    end = agent_feed._validate_day(day) if day is not None else latest
    calendar = [end[:8] + f"{n:02}" for n in range(1, int(end[-2:])+1)] if end else []
    groups, observed = {}, defaultdict(set)
    grand = dict(cost_cents=0, bid_cents=0)
    for date in calendar:
        for raw in days.get(date, ()):
            adv, company = raw["advertiser_id"], raw["company_id"]
            if not all(re.fullmatch(r"[1-9][0-9]*", k) for k in (adv, company)):
                raise ValueError("客户或账户编号无效")
            observed[adv].add(date)
            key = company, adv
            if key not in groups:
                groups[key] = dict(company_id=company, advertiser_id=adv, entries=[],
                                   aliases=[], cost_cents=0, bid_cents=0, mismatch=False)
            group = groups[key]
            for field in ("advertiser_name", "customer"):
                if field in group and group[field] != raw[field] and group[field] not in group["aliases"]:
                    group["aliases"].append(group[field])
                group[field] = raw[field]
            group["mismatch"] |= raw["mismatch"]
            for field in grand:
                grand[field] = agent_feed._require_safe_cents(grand[field]+raw[field],field)
                group[field] += raw[field]
            group["entries"].append(dict(day=date, cost_cents=raw["cost_cents"],
                                         bid_cents=raw["bid_cents"], mismatch=raw["mismatch"]))
    for group in groups.values():
        active = observed[group["advertiser_id"]]
        group["other_days"] = len(active)-len(group["entries"])
        group["unreported"] = [date for date in calendar if date not in active]
    return dict(source="qianchuan_agent", view="month", day=end, latest_day=latest, demo=False,
                editable=False, can_post=False, missing_days=[d for d in calendar if not days.get(d)],
                rows=sorted(groups.values(),key=lambda r: -r["cost_cents"]))
