"""Minimal authenticated projection for the internal ERP. Never expose the underlying feed."""
import os
import re

import agent_feed
import agent_read
import source_access

_ID_RE = re.compile(r"[1-9][0-9]*")


def _validate_positive_id(value):
    if not isinstance(value, str) or _ID_RE.fullmatch(value) is None:
        raise ValueError("千川日报账户或公司编号无效")
    return value


def project(feed):
    if not isinstance(feed, dict) or type(feed.get("version")) is not int or feed["version"] != 1:
        raise ValueError("千川日报格式无效")
    raw_days = feed.get("days")
    if not isinstance(raw_days, dict):
        raise ValueError("千川日报日期列表无效")
    projected_days = {}
    total_cost_cents = 0

    for raw_day, raw_rows in raw_days.items():
        day = agent_feed._validate_day(raw_day)
        if not isinstance(raw_rows, list):
            raise ValueError("千川日报行列表无效")

        seen_advertisers = set()
        projected_rows = []

        for row in raw_rows:
            if not isinstance(row, dict):
                raise ValueError("千川日报行格式无效")
            advertiser_id = _validate_positive_id(row.get("advertiser_id"))
            if advertiser_id in seen_advertisers:
                raise ValueError("千川日报同日重复账户")
            seen_advertisers.add(advertiser_id)

            advertiser_name = row.get("advertiser_name")
            company_id = _validate_positive_id(row.get("company_id"))
            customer = row.get("customer")
            cost_cents = row.get("cost_cents")
            mismatch = row.get("mismatch")
            if not isinstance(advertiser_name, str) or not isinstance(customer, str) or type(mismatch) is not bool:
                raise ValueError("千川日报名称或归属标记无效")

            if cost_cents is not None:
                if type(cost_cents) is not int or not 0 <= cost_cents <= agent_feed.MAX_SAFE_INT:
                    raise ValueError("千川日报金额无效")
                total_cost_cents += cost_cents
                if total_cost_cents > agent_feed.MAX_SAFE_INT:
                    raise ValueError("千川日报合计超出可精确核算范围")

            projected_rows.append([advertiser_id, advertiser_name, company_id, customer, cost_cents, mismatch])
        projected_days[day] = projected_rows
    return {"source": "qianchuan_agent", "days": projected_days}


def read(who, demo):
    if not (agent_read.allowed(who, demo) or (not demo and source_access.designated(who))):
        raise PermissionError("仅限获授权的内部账号")
    feed = agent_read.load()
    if os.environ.get('ERP_REBATE_AGENT_ID', '').strip() and feed.get('agent_id') is None and feed.get('agent') is None:
        raise ValueError("日报缺少代理商归属")
    return project(feed)
