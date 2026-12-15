"""Qianchuan monthly reconciliation report & ERP staging precheck export."""
import argparse
import calendar
import contextlib
import datetime as dt
import fcntl
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path

import marketing_oauth as mo
import qc_collect as qc
import qc_report

DEFAULT_POLICIES_PATH = Path("/etc/hexu-qianchuan/policies.json")
_BEIJING_TZ = dt.timezone(dt.timedelta(hours=8))
_MONTH_RE = re.compile(r"^[0-9]{4}-[0-9]{2}$")
_DAY_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_VALID_BASES = frozenset({"cost", "no_grant_cost", "agent_performance_cost"})
_BPS_PER_WHOLE = 10_000
BRAND_BIDDING_TYPE = "千川品牌竞价"


class MonthReportError(ValueError):
    """Safe error without credentials, IDs, or raw payloads."""


def _now():
    return int(qc._now())


def _beijing_today():
    return dt.datetime.fromtimestamp(_now(), tz=_BEIJING_TZ).date()


def _half_up_div(numerator, denominator):
    if type(numerator) is not int or type(denominator) is not int or denominator <= 0:
        raise MonthReportError("整数舍入参数无效")
    if numerator >= 0:
        return (numerator + denominator // 2) // denominator
    return -(((-numerator) + denominator // 2) // denominator)


def _milli_to_fen(milli_fen):
    return _half_up_div(milli_fen, 1000)


def reconcile_account_day_brand(total_bill_mf, brand_bill_mf, bid_stat_fen, bid_roi2_fen):
    """按日、按账户对账公共函数（单位：千分之一分）。

    记 B=品牌商务, T=全部商务, Q=stat_cost*1000, R=roi2_cost*1000：
    - 若 T - B == Q：品牌单独计入，另计品牌=B，竞价已含品牌=0，差额=0；
    - 若 B > 0 且 T == Q 且 T - B == R（即 Q - R == B）：品牌已含在竞价，只计一次，另计品牌=0，竞价已含品牌=B，差额=0；
    - 其余条件不符：保留差额待核，另计品牌=B，差额=T - Q - 另计品牌。
    """
    t_mf = total_bill_mf
    b_mf = brand_bill_mf
    q_mf = bid_stat_fen * 1000
    r_mf = bid_roi2_fen * 1000
    non_brand_mf = t_mf - b_mf
    if non_brand_mf == q_mf:
        included_brand_mf = 0
        extra_brand_mf = b_mf
        diff_mf = 0
        matched = True
        mode = "品牌单计" if b_mf > 0 else "无品牌"
    elif b_mf > 0 and t_mf == q_mf and non_brand_mf == r_mf:
        included_brand_mf = b_mf
        extra_brand_mf = 0
        diff_mf = 0
        matched = True
        mode = "品牌已含于竞价"
    else:
        included_brand_mf = 0
        extra_brand_mf = b_mf
        diff_mf = t_mf - q_mf - extra_brand_mf
        matched = False
        mode = "待核"
    return {
        "total_bill_mf": t_mf,
        "brand_bill_mf": b_mf,
        "non_brand_bill_mf": non_brand_mf,
        "bid_stat_mf": q_mf,
        "bid_roi2_mf": r_mf,
        "brand_included_in_bid_mf": included_brand_mf,
        "brand_extra_mf": extra_brand_mf,
        "diff_mf": diff_mf,
        "matched": matched,
        "mode": mode,
    }


def _validate_month(month):
    if not isinstance(month, str) or not _MONTH_RE.fullmatch(month):
        raise MonthReportError("月份格式无效，应为 YYYY-MM")
    year_s, mon_s = month.split("-")
    year, mon = int(year_s), int(mon_s)
    if not 1 <= mon <= 12:
        raise MonthReportError("月份数值无效")
    return year, mon


def _validate_policies(policies):
    if not isinstance(policies, list):
        raise MonthReportError("策略配置必须为数组")
    validated = []
    for item in policies:
        if not isinstance(item, dict):
            raise MonthReportError("策略条目必须为对象")
        cid = item.get("company_id")
        v_from = item.get("valid_from")
        v_to = item.get("valid_to")
        basis = item.get("basis")
        rate_bps = item.get("rate_bps")
        contract_no = item.get("contract_no")
        if type(cid) is not int or cid <= 0:
            raise MonthReportError("策略公司编号无效")
        if (
            not isinstance(v_from, str)
            or not _DAY_RE.fullmatch(v_from)
            or not isinstance(v_to, str)
            or not _DAY_RE.fullmatch(v_to)
        ):
            raise MonthReportError("策略有效期格式无效")
        try:
            d_from = dt.date.fromisoformat(v_from)
            d_to = dt.date.fromisoformat(v_to)
        except ValueError:
            raise MonthReportError("策略有效期日期无效") from None
        if d_from > d_to:
            raise MonthReportError("策略有效期起止倒置")
        if not isinstance(basis, str) or basis not in _VALID_BASES:
            raise MonthReportError("策略生效口径无效")
        if type(rate_bps) is not int or not 0 <= rate_bps <= _BPS_PER_WHOLE:
            raise MonthReportError("对客返点费率须为 0 至 10000 的整数基点（0% 至 100%）")
        if not isinstance(contract_no, str) or not contract_no.strip():
            raise MonthReportError("策略合同号无效")
        validated.append(
            {
                "company_id": cid,
                "valid_from": v_from,
                "valid_to": v_to,
                "basis": basis,
                "rate_bps": rate_bps,
                "contract_no": contract_no,
            }
        )
    return validated


def _resolve_day_policy(policies, company_id, day):
    matches = [
        p
        for p in policies
        if p["company_id"] == company_id and p["valid_from"] <= day <= p["valid_to"]
    ]
    if not matches:
        return "未配置", None
    if len(matches) > 1:
        return "冲突", None
    return "已确认", matches[0]


def _validate_amounts(row, total, non_grant, extra, label):
    # Recheck the collector's guarantees when loading archived snapshots.
    # Validate each line before any account or day totals can hide discrepancies.
    for field in (total, non_grant, "grant_cost", extra):
        amount = row.get(field)
        if type(amount) is not int or amount < 0:
            raise MonthReportError(f"{label}金额须为非负整数")
    if row[non_grant] + row["grant_cost"] != row[total]:
        raise MonthReportError(f"{label}非赠款与赠款之和不等于总消耗")


def _validate_snapshots_for_month(month, snapshots):
    if not isinstance(snapshots, list):
        raise MonthReportError("快照集合必须为数组")
    today = _beijing_today()
    by_day = {}
    expected_agent_id = None
    seen_bill_keys = set()

    for snap in snapshots:
        if not isinstance(snap, dict):
            raise MonthReportError("快照格式无效")
        day = snap.get("day")
        if not isinstance(day, str) or not _DAY_RE.fullmatch(day) or not day.startswith(f"{month}-"):
            raise MonthReportError("快照日期不属于目标月份")
        try:
            parsed_day = dt.date.fromisoformat(day)
        except ValueError:
            raise MonthReportError("快照日期无效") from None
        if parsed_day >= today:
            raise MonthReportError("包含未结束或未来日期的快照")
        if day in by_day:
            raise MonthReportError("存在重复日期的快照")

        agent_id = snap.get("agent_id")
        if type(agent_id) is not int or agent_id <= 0:
            raise MonthReportError("快照代理商编号无效")
        if expected_agent_id is None:
            expected_agent_id = agent_id
        elif agent_id != expected_agent_id:
            raise MonthReportError("同月快照代理商编号混杂")

        bids = snap.get("bids")
        bills = snap.get("bills")
        if not isinstance(bids, list) or not isinstance(bills, list):
            raise MonthReportError("快照缺少竞价或流水列表")
        if not bids:
            raise MonthReportError("快照竞价账户清单为空")

        seen_adv = set()
        for b in bids:
            if not isinstance(b, dict) or any(
                type(b.get(k)) is not int or b[k] <= 0 for k in ("advertiser_id", "company_id", "agent_id")
            ):
                raise MonthReportError("快照竞价行无效")
            if b.get("agent_id") != agent_id:
                raise MonthReportError("快照竞价行代理商不匹配")
            _validate_amounts(b, "stat_cost", "cash_cost", "roi2_cost", "竞价")
            adv_id = b["advertiser_id"]
            if adv_id in seen_adv:
                raise MonthReportError("同日竞价快照存在重复账户")
            seen_adv.add(adv_id)

        for bl in bills:
            if not isinstance(bl, dict) or any(
                type(bl.get(k)) is not int or bl[k] <= 0 for k in ("adv_id", "company_id", "first_agent_id")
            ):
                raise MonthReportError("快照流水行无效")
            if bl.get("first_agent_id") != agent_id:
                raise MonthReportError("快照流水行代理商不匹配")
            _validate_amounts(bl, "cost", "no_grant_cost", "agent_performance_cost", "商务流水")
            if bl.get("attribution_date") != day:
                raise MonthReportError("快照流水归因日期不匹配")
            uk = bl.get("unique_key")
            if not isinstance(uk, str) or not uk:
                raise MonthReportError("快照流水唯一键无效")
            if uk in seen_bill_keys:
                raise MonthReportError("存在重复流水唯一键")
            seen_bill_keys.add(uk)

        by_day[day] = snap
    return [by_day[d] for d in sorted(by_day)]


def build_month(month, snapshots, policies):
    """Build JSON-serializable Chinese monthly business report."""
    year, mon = _validate_month(month)
    ordered_snaps = _validate_snapshots_for_month(month, snapshots)
    valid_policies = _validate_policies(policies)

    last_dom = calendar.monthrange(year, mon)[1]
    month_start = dt.date(year, mon, 1)
    month_end = dt.date(year, mon, last_dom)
    today = _beijing_today()
    month_finished = today > month_end
    expected_end = month_end if month_finished else min(month_end, today - dt.timedelta(days=1))

    collected_days = {s["day"] for s in ordered_snaps}
    missing_days = []
    if expected_end >= month_start:
        cur = month_start
        while cur <= expected_end:
            ds = cur.isoformat()
            if ds not in collected_days:
                missing_days.append(ds)
            cur += dt.timedelta(days=1)

    company_conflicts = []
    conflicted_company_ids = set()
    mismatched_company_ids = set()
    amount_mismatches = []
    out_of_list_history = []

    account_agg = {}
    company_agg = {}
    company_day_bases = {}
    company_day_totals = {}
    company_day_account_bills = {}
    daily_rows = []

    def _ensure_company(cid, cname):
        if cid not in company_agg:
            company_agg[cid] = {
                "company_id": cid,
                "company_name": cname,
                "account_ids": set(),
                "days": set(),
                "bid_stat_fen": 0,
                "bid_no_grant_fen": 0,
                "bid_grant_fen": 0,
                "bid_roi2_fen": 0,
                "bill_cost_mf": 0,
                "bill_no_grant_mf": 0,
                "bill_grant_mf": 0,
                "bill_perf_mf": 0,
                "brand_cost_mf": 0,
                "non_brand_cost_mf": 0,
                "brand_included_mf": 0,
                "brand_extra_mf": 0,
                "diff_mf": 0,
            }
        elif cname and not company_agg[cid]["company_name"]:
            company_agg[cid]["company_name"] = cname
        return company_agg[cid]

    def _ensure_account(cid, cname, adv_id, adv_name):
        key = (cid, adv_id)
        if key not in account_agg:
            account_agg[key] = {
                "company_id": cid,
                "company_name": cname,
                "advertiser_id": adv_id,
                "advertiser_name": adv_name,
                "days": set(),
                "bid_stat_fen": 0,
                "bid_no_grant_fen": 0,
                "bid_grant_fen": 0,
                "bid_roi2_fen": 0,
                "bill_cost_mf": 0,
                "bill_no_grant_mf": 0,
                "bill_grant_mf": 0,
                "bill_perf_mf": 0,
                "brand_cost_mf": 0,
                "non_brand_cost_mf": 0,
                "brand_included_mf": 0,
                "brand_extra_mf": 0,
                "diff_mf": 0,
            }
        return account_agg[key]

    for snap in ordered_snaps:
        day = snap["day"]
        bids_by_adv = {b["advertiser_id"]: b for b in snap["bids"]}
        bills_by_adv = {}
        for bill in snap["bills"]:
            bills_by_adv.setdefault(bill["adv_id"], []).append(bill)

        day_in_brand_included_mf = 0
        day_in_brand_extra_mf = 0
        day_in_diff_mf = 0

        # 1. Process all accounts in current select/bids list
        for adv_id, bid in sorted(bids_by_adv.items()):
            cid = bid["company_id"]
            cname = bid["company_name"]
            adv_name = bid["advertiser_name"]
            adv_bills = bills_by_adv.get(adv_id, [])

            bill_cids = {bl["company_id"] for bl in adv_bills}
            if bill_cids and bill_cids != {cid}:
                conflicted_company_ids.add(cid)
                conflicted_company_ids.update(bill_cids)
                by_bill_comp = {}
                for bl in adv_bills:
                    bc_key = (bl["company_id"], bl["company_name"])
                    by_bill_comp[bc_key] = by_bill_comp.get(bc_key, 0) + bl["cost"]
                adv_day_bill_mf = sum(bl["cost"] for bl in adv_bills)
                conflict_only_mf = sum(bl["cost"] for bl in adv_bills if bl["company_id"] != cid)
                company_conflicts.append(
                    {
                        "日期": day,
                        "账户ID": adv_id,
                        "账户名称": adv_name,
                        "竞价公司ID": cid,
                        "竞价公司名称": cname,
                        "竞价总消耗_分": bid["stat_cost"],
                        "当日商务总消耗_千分之一分": adv_day_bill_mf,
                        "当日商务总消耗_分": _milli_to_fen(adv_day_bill_mf),
                        "冲突商务金额_千分之一分": conflict_only_mf,
                        "冲突商务金额_分": _milli_to_fen(conflict_only_mf),
                        "流水公司列表": sorted(by_bill_comp.keys(), key=lambda x: x[0]),
                        "流水公司明细": [
                            {
                                "公司ID": bc_id,
                                "公司名称": bc_name,
                                "商务总消耗_千分之一分": bc_mf,
                                "商务总消耗_分": _milli_to_fen(bc_mf),
                            }
                            for (bc_id, bc_name), bc_mf in sorted(by_bill_comp.items(), key=lambda kv: kv[0][0])
                        ],
                        "说明": "同日竞价与商务流水归属公司不一致（保留双方信息与冲突账户当日商务金额，汇总按当前清单不漏不重）",
                    }
                )

            comp = _ensure_company(cid, cname)
            comp["account_ids"].add(adv_id)
            comp["days"].add(day)
            comp["bid_stat_fen"] += bid["stat_cost"]
            comp["bid_no_grant_fen"] += bid["cash_cost"]
            comp["bid_grant_fen"] += bid["grant_cost"]
            comp["bid_roi2_fen"] += bid["roi2_cost"]

            acct = _ensure_account(cid, cname, adv_id, adv_name)
            acct["days"].add(day)
            acct["bid_stat_fen"] += bid["stat_cost"]
            acct["bid_no_grant_fen"] += bid["cash_cost"]
            acct["bid_grant_fen"] += bid["grant_cost"]
            acct["bid_roi2_fen"] += bid["roi2_cost"]

            day_brand_mf = 0
            day_cost_mf = 0
            day_no_grant_mf = 0
            day_perf_mf = 0
            for bl in adv_bills:
                c_mf = bl["cost"]
                ng_mf = bl["no_grant_cost"]
                g_mf = bl["grant_cost"]
                p_mf = bl["agent_performance_cost"]
                day_cost_mf += c_mf
                day_no_grant_mf += ng_mf
                day_perf_mf += p_mf

                comp["bill_cost_mf"] += c_mf
                comp["bill_no_grant_mf"] += ng_mf
                comp["bill_grant_mf"] += g_mf
                comp["bill_perf_mf"] += p_mf

                acct["bill_cost_mf"] += c_mf
                acct["bill_no_grant_mf"] += ng_mf
                acct["bill_grant_mf"] += g_mf
                acct["bill_perf_mf"] += p_mf

                if bl["business_type_name"] == BRAND_BIDDING_TYPE:
                    day_brand_mf += c_mf
                    comp["brand_cost_mf"] += c_mf
                    acct["brand_cost_mf"] += c_mf
                else:
                    comp["non_brand_cost_mf"] += c_mf
                    acct["non_brand_cost_mf"] += c_mf

            rec = reconcile_account_day_brand(
                day_cost_mf, day_brand_mf, bid["stat_cost"], bid["roi2_cost"]
            )
            comp["brand_included_mf"] += rec["brand_included_in_bid_mf"]
            comp["brand_extra_mf"] += rec["brand_extra_mf"]
            comp["diff_mf"] += rec["diff_mf"]
            acct["brand_included_mf"] += rec["brand_included_in_bid_mf"]
            acct["brand_extra_mf"] += rec["brand_extra_mf"]
            acct["diff_mf"] += rec["diff_mf"]
            day_in_brand_included_mf += rec["brand_included_in_bid_mf"]
            day_in_brand_extra_mf += rec["brand_extra_mf"]
            day_in_diff_mf += rec["diff_mf"]

            if not rec["matched"]:
                mismatched_company_ids.add(cid)
                amount_mismatches.append(
                    {
                        "日期": day,
                        "公司ID": cid,
                        "公司名称": cname,
                        "账户ID": adv_id,
                        "账户名称": adv_name,
                        "竞价总消耗_分": bid["stat_cost"],
                        "竞价ROI2消耗_分": bid["roi2_cost"],
                        "全部商务消耗_千分之一分": day_cost_mf,
                        "品牌消耗_千分之一分": day_brand_mf,
                        "非品牌商务消耗_千分之一分": rec["non_brand_bill_mf"],
                        "非品牌商务消耗_分": _milli_to_fen(rec["non_brand_bill_mf"]),
                        "竞价已含品牌_千分之一分": rec["brand_included_in_bid_mf"],
                        "另计品牌_千分之一分": rec["brand_extra_mf"],
                        "差异_千分之一分": rec["diff_mf"],
                    }
                )

            cd_key = (cid, day)
            if cd_key not in company_day_bases:
                company_day_bases[cd_key] = {
                    "cost": 0,
                    "no_grant_cost": 0,
                    "agent_performance_cost": 0,
                }
                company_day_totals[cd_key] = 0
                company_day_account_bills[cd_key] = []
            company_day_bases[cd_key]["cost"] += day_cost_mf
            company_day_bases[cd_key]["no_grant_cost"] += day_no_grant_mf
            company_day_bases[cd_key]["agent_performance_cost"] += day_perf_mf
            company_day_totals[cd_key] += day_cost_mf
            company_day_account_bills[cd_key].extend(adv_bills)

        # 2. Out-of-list bills (清单外历史归属，保留官方公司与名称，单列)
        for adv_id, adv_bills in sorted(bills_by_adv.items()):
            if adv_id in bids_by_adv:
                continue
            cids = {(bl["company_id"], bl["company_name"]) for bl in adv_bills}
            if len(cids) > 1:
                conflicted_company_ids.update(cid for cid, _ in cids)
                by_bill_comp = {}
                for bl in adv_bills:
                    bc_key = (bl["company_id"], bl["company_name"])
                    by_bill_comp[bc_key] = by_bill_comp.get(bc_key, 0) + bl["cost"]
                adv_day_bill_mf = sum(bl["cost"] for bl in adv_bills)
                company_conflicts.append(
                    {
                        "日期": day,
                        "账户ID": adv_id,
                        "账户名称": adv_bills[0]["adv_name"],
                        "竞价公司ID": None,
                        "竞价公司名称": None,
                        "竞价总消耗_分": None,
                        "当日商务总消耗_千分之一分": adv_day_bill_mf,
                        "当日商务总消耗_分": _milli_to_fen(adv_day_bill_mf),
                        "冲突商务金额_千分之一分": adv_day_bill_mf,
                        "冲突商务金额_分": _milli_to_fen(adv_day_bill_mf),
                        "流水公司列表": sorted(cids, key=lambda x: x[0]),
                        "流水公司明细": [
                            {
                                "公司ID": bc_id,
                                "公司名称": bc_name,
                                "商务总消耗_千分之一分": bc_mf,
                                "商务总消耗_分": _milli_to_fen(bc_mf),
                            }
                            for (bc_id, bc_name), bc_mf in sorted(by_bill_comp.items(), key=lambda kv: kv[0][0])
                        ],
                        "说明": "清单外历史账户同日流水存在多个归属公司",
                    }
                )
            for bl in adv_bills:
                out_of_list_history.append(
                    {
                        "日期": day,
                        "官方公司ID": bl["company_id"],
                        "官方公司名称": bl["company_name"],
                        "账户ID": bl["adv_id"],
                        "账户名称": bl["adv_name"],
                        "业务类型": bl["business_type_name"],
                        "唯一键": bl["unique_key"],
                        "总消耗_千分之一分": bl["cost"],
                        "总消耗_分": _milli_to_fen(bl["cost"]),
                        "非赠款消耗_千分之一分": bl["no_grant_cost"],
                        "赠款消耗_千分之一分": bl["grant_cost"],
                        "代理商业绩消耗_千分之一分": bl["agent_performance_cost"],
                        "是否品牌": bl["business_type_name"] == BRAND_BIDDING_TYPE,
                        "说明": "当前授权清单外历史归属流水，待核实，不自动入账",
                    }
                )

        day_bid_fen = sum(b["stat_cost"] for b in bids_by_adv.values())
        day_in_brand_mf = sum(
            bl["cost"]
            for aid in bids_by_adv
            for bl in bills_by_adv.get(aid, [])
            if bl["business_type_name"] == BRAND_BIDDING_TYPE
        )
        day_in_bill_mf = sum(
            bl["cost"] for aid in bids_by_adv for bl in bills_by_adv.get(aid, [])
        )
        day_out_bills = [
            bl for aid, bls in bills_by_adv.items() if aid not in bids_by_adv for bl in bls
        ]
        day_out_bill_mf = sum(bl["cost"] for bl in day_out_bills)
        daily_rows.append(
            {
                "日期": day,
                "清单内竞价消耗_分": day_bid_fen,
                "清单内品牌消耗_千分之一分": day_in_brand_mf,
                "清单内品牌消耗_分": _milli_to_fen(day_in_brand_mf),
                "竞价已含品牌_千分之一分": day_in_brand_included_mf,
                "竞价已含品牌_分": _milli_to_fen(day_in_brand_included_mf),
                "另计品牌_千分之一分": day_in_brand_extra_mf,
                "另计品牌_分": _milli_to_fen(day_in_brand_extra_mf),
                "清单内商务消耗_千分之一分": day_in_bill_mf,
                "清单内商务消耗_分": _milli_to_fen(day_in_bill_mf),
                "清单外商务消耗_千分之一分": day_out_bill_mf,
                "清单外商务消耗_分": _milli_to_fen(day_out_bill_mf),
                "清单外账户数": len({bl["adv_id"] for bl in day_out_bills}),
                "清单外公司数": len({bl["company_id"] for bl in day_out_bills}),
                "全部商务总消耗_千分之一分": day_in_bill_mf + day_out_bill_mf,
                "全部商务总消耗_分": _milli_to_fen(day_in_bill_mf + day_out_bill_mf),
                "竞价与非品牌商务差异_千分之一分": day_in_diff_mf,
                "竞价与非品牌商务差异_分": _milli_to_fen(day_in_diff_mf),
            }
        )

    customer_rows = []
    has_unconfirmed_policy = False
    has_invalid_base = False
    has_policy_conflict = False
    for cid in sorted(company_agg):
        c = company_agg[cid]
        c_days = sorted(c["days"])
        statuses = set()
        matched_policies = []
        for d in c_days:
            st, pol = _resolve_day_policy(valid_policies, cid, d)
            statuses.add(st)
            if pol is not None:
                matched_policies.append((d, pol))

        base_out_of_bounds = False
        if "冲突" not in statuses and "未配置" not in statuses and matched_policies:
            for d, pol in matched_policies:
                d_base_mf = company_day_bases[(cid, d)][pol["basis"]]
                d_tot_mf = company_day_totals[(cid, d)]
                if not (0 <= d_base_mf <= d_tot_mf):
                    base_out_of_bounds = True
                    break
                for acct_bl in company_day_account_bills[(cid, d)]:
                    a_base_mf = acct_bl[pol["basis"]]
                    if not (0 <= a_base_mf <= acct_bl["cost"]):
                        base_out_of_bounds = True
                        break
                if base_out_of_bounds:
                    break

        if cid in conflicted_company_ids or "冲突" in statuses:
            policy_status = "冲突"
            if "冲突" in statuses:
                has_policy_conflict = True
        elif "未配置" in statuses or not matched_policies:
            policy_status = "未配置"
        elif cid in mismatched_company_ids:
            policy_status = "待核(金额不符)"
        elif base_out_of_bounds:
            policy_status = "待核(基数越界)"
            has_invalid_base = True
        else:
            policy_status = "已确认"

        contract_no = None
        basis = None
        rate_bps = None
        base_mf = None
        base_fen = None
        settled_fen = None

        if policy_status == "已确认":
            unique_contracts = {p["contract_no"] for _, p in matched_policies}
            unique_bases = {p["basis"] for _, p in matched_policies}
            unique_rates = {p["rate_bps"] for _, p in matched_policies}
            contract_no = next(iter(unique_contracts)) if len(unique_contracts) == 1 else "/".join(sorted(unique_contracts))
            basis = next(iter(unique_bases)) if len(unique_bases) == 1 else "多口径分段"
            rate_bps = next(iter(unique_rates)) if len(unique_rates) == 1 else None

            total_base_mf = 0
            total_fee_num = 0
            for d, pol in matched_policies:
                d_base_mf = company_day_bases[(cid, d)][pol["basis"]]
                total_base_mf += d_base_mf
                total_fee_num += d_base_mf * pol["rate_bps"]
            base_mf = total_base_mf
            base_fen = _milli_to_fen(total_base_mf)
            settled_fen = _half_up_div(total_fee_num, 1000 * _BPS_PER_WHOLE)
            if not 0 <= settled_fen <= base_fen <= _milli_to_fen(c["bill_cost_mf"]):
                raise MonthReportError("对客返点金额超出计费基数或客户总消耗，暂停月结")
        else:
            has_unconfirmed_policy = True

        diff_mf = c["diff_mf"]
        customer_rows.append(
            {
                "公司ID": cid,
                "公司名称": c["company_name"],
                "账户数": len(c["account_ids"]),
                "有效日数": len(c_days),
                "竞价总消耗_分": c["bid_stat_fen"],
                "竞价非赠款消耗_分": c["bid_no_grant_fen"],
                "竞价赠款消耗_分": c["bid_grant_fen"],
                "竞价ROI2消耗_分": c["bid_roi2_fen"],
                "商务总消耗_千分之一分": c["bill_cost_mf"],
                "商务总消耗_分": _milli_to_fen(c["bill_cost_mf"]),
                "商务非赠款消耗_千分之一分": c["bill_no_grant_mf"],
                "商务非赠款消耗_分": _milli_to_fen(c["bill_no_grant_mf"]),
                "商务赠款消耗_千分之一分": c["bill_grant_mf"],
                "商务赠款消耗_分": _milli_to_fen(c["bill_grant_mf"]),
                "商务代理商业绩消耗_千分之一分": c["bill_perf_mf"],
                "商务代理商业绩消耗_分": _milli_to_fen(c["bill_perf_mf"]),
                "品牌消耗_千分之一分": c["brand_cost_mf"],
                "品牌消耗_分": _milli_to_fen(c["brand_cost_mf"]),
                "竞价已含品牌_千分之一分": c["brand_included_mf"],
                "竞价已含品牌_分": _milli_to_fen(c["brand_included_mf"]),
                "另计品牌_千分之一分": c["brand_extra_mf"],
                "另计品牌_分": _milli_to_fen(c["brand_extra_mf"]),
                "非品牌商务消耗_千分之一分": c["non_brand_cost_mf"],
                "非品牌商务消耗_分": _milli_to_fen(c["non_brand_cost_mf"]),
                "竞价与非品牌商务差异_千分之一分": diff_mf,
                "竞价与非品牌商务差异_分": _milli_to_fen(diff_mf),
                "策略状态": policy_status,
                "合同号": contract_no,
                "生效口径": basis,
                "费率_bps": rate_bps,
                "计费基数_千分之一分": base_mf,
                "计费基数_分": base_fen,
                "结算金额_分": settled_fen,
            }
        )

    account_rows = []
    for key in sorted(account_agg):
        a = account_agg[key]
        diff_mf = a["diff_mf"]
        account_rows.append(
            {
                "公司ID": a["company_id"],
                "公司名称": a["company_name"],
                "账户ID": a["advertiser_id"],
                "账户名称": a["advertiser_name"],
                "归属日数": len(a["days"]),
                "归属日期列表": sorted(a["days"]),
                "竞价总消耗_分": a["bid_stat_fen"],
                "竞价非赠款消耗_分": a["bid_no_grant_fen"],
                "竞价赠款消耗_分": a["bid_grant_fen"],
                "竞价ROI2消耗_分": a["bid_roi2_fen"],
                "商务总消耗_千分之一分": a["bill_cost_mf"],
                "商务总消耗_分": _milli_to_fen(a["bill_cost_mf"]),
                "商务非赠款消耗_千分之一分": a["bill_no_grant_mf"],
                "商务非赠款消耗_分": _milli_to_fen(a["bill_no_grant_mf"]),
                "商务赠款消耗_千分之一分": a["bill_grant_mf"],
                "商务赠款消耗_分": _milli_to_fen(a["bill_grant_mf"]),
                "商务代理商业绩消耗_千分之一分": a["bill_perf_mf"],
                "商务代理商业绩消耗_分": _milli_to_fen(a["bill_perf_mf"]),
                "品牌消耗_千分之一分": a["brand_cost_mf"],
                "品牌消耗_分": _milli_to_fen(a["brand_cost_mf"]),
                "竞价已含品牌_千分之一分": a["brand_included_mf"],
                "竞价已含品牌_分": _milli_to_fen(a["brand_included_mf"]),
                "另计品牌_千分之一分": a["brand_extra_mf"],
                "另计品牌_分": _milli_to_fen(a["brand_extra_mf"]),
                "非品牌商务消耗_千分之一分": a["non_brand_cost_mf"],
                "非品牌商务消耗_分": _milli_to_fen(a["non_brand_cost_mf"]),
                "差异_千分之一分": diff_mf,
                "差异_分": _milli_to_fen(diff_mf),
            }
        )

    tot_bid_stat = sum(c["bid_stat_fen"] for c in company_agg.values())
    tot_bid_no_grant = sum(c["bid_no_grant_fen"] for c in company_agg.values())
    tot_bid_grant = sum(c["bid_grant_fen"] for c in company_agg.values())
    tot_bid_roi2 = sum(c["bid_roi2_fen"] for c in company_agg.values())
    tot_bill_cost_mf = sum(c["bill_cost_mf"] for c in company_agg.values())
    tot_bill_ng_mf = sum(c["bill_no_grant_mf"] for c in company_agg.values())
    tot_bill_g_mf = sum(c["bill_grant_mf"] for c in company_agg.values())
    tot_bill_perf_mf = sum(c["bill_perf_mf"] for c in company_agg.values())
    tot_brand_mf = sum(c["brand_cost_mf"] for c in company_agg.values())
    tot_brand_included_mf = sum(c["brand_included_mf"] for c in company_agg.values())
    tot_brand_extra_mf = sum(c["brand_extra_mf"] for c in company_agg.values())
    tot_non_brand_mf = sum(c["non_brand_cost_mf"] for c in company_agg.values())
    tot_diff_mf = sum(c["diff_mf"] for c in company_agg.values())

    out_list_cost_mf = sum(h["总消耗_千分之一分"] for h in out_of_list_history)
    all_bill_cost_mf = tot_bill_cost_mf + out_list_cost_mf
    out_list_adv_count = len({h["账户ID"] for h in out_of_list_history})
    out_list_comp_count = len({h["官方公司ID"] for h in out_of_list_history})

    block_reasons = []
    if not ordered_snaps:
        block_reasons.append("本月无有效采集快照，不得月结")
    if not month_finished:
        block_reasons.append("本月未完，不得月结")
    if missing_days:
        block_reasons.append("存在缺日，不得月结")
    if company_conflicts:
        block_reasons.append("存在公司归属冲突，未核实不自动入账")
    if amount_mismatches:
        block_reasons.append("存在按日/账户对账金额不符，未核实不自动入账")
    if out_of_list_history:
        block_reasons.append("存在清单外历史归属待核，未核实不自动入账")
    if has_invalid_base:
        block_reasons.append("存在合格策略基数越界（小于0或超出总额），未核实不自动入账")
    if has_unconfirmed_policy:
        block_reasons.append("存在未配置、冲突或待核策略，未核实不自动入账")

    hist_acct_agg = {}
    for h in out_of_list_history:
        hk = (h["官方公司ID"], h["账户ID"])
        if hk not in hist_acct_agg:
            hist_acct_agg[hk] = {
                "官方公司ID": h["官方公司ID"],
                "官方公司名称": h["官方公司名称"],
                "账户ID": h["账户ID"],
                "账户名称": h["账户名称"],
                "first_day": h["日期"],
                "last_day": h["日期"],
                "count": 0,
                "cost_mf": 0,
                "no_grant_mf": 0,
                "grant_mf": 0,
                "perf_mf": 0,
            }
        ha = hist_acct_agg[hk]
        if h["日期"] < ha["first_day"]:
            ha["first_day"] = h["日期"]
        if h["日期"] > ha["last_day"]:
            ha["last_day"] = h["日期"]
        ha["count"] += 1
        ha["cost_mf"] += h["总消耗_千分之一分"]
        ha["no_grant_mf"] += h["非赠款消耗_千分之一分"]
        ha["grant_mf"] += h["赠款消耗_千分之一分"]
        ha["perf_mf"] += h["代理商业绩消耗_千分之一分"]

    history_account_summary = [
        {
            "官方公司ID": ha["官方公司ID"],
            "官方公司名称": ha["官方公司名称"],
            "账户ID": ha["账户ID"],
            "账户名称": ha["账户名称"],
            "首条流水日": ha["first_day"],
            "末条流水日": ha["last_day"],
            "流水条数": ha["count"],
            "累计总消耗_千分之一分": ha["cost_mf"],
            "累计总消耗_分": _milli_to_fen(ha["cost_mf"]),
            "累计非赠款消耗_千分之一分": ha["no_grant_mf"],
            "累计非赠款消耗_分": _milli_to_fen(ha["no_grant_mf"]),
            "累计赠款消耗_千分之一分": ha["grant_mf"],
            "累计赠款消耗_分": _milli_to_fen(ha["grant_mf"]),
            "累计代理商业绩消耗_千分之一分": ha["perf_mf"],
            "累计代理商业绩消耗_分": _milli_to_fen(ha["perf_mf"]),
            "口径说明": "首末流水日仅反映本周期已采集到的实际流水日期，不等于平台账户绑定日期，未核实前不自动入账",
        }
        for ha in (hist_acct_agg[k] for k in sorted(hist_acct_agg))
    ]

    return {
        "月份": month,
        "策略口径声明": "当前固定比例合同策略仅用于对客返点估算，不代表实际平台激励或实际利润；未配置或存在冲突时保持待确认(null)，禁止真实自动入账",
        "金额单位": {
            "竞价": "分",
            "流水": "千分之一分",
            "汇总": "分（千分之一分先合计再四舍五入半入到分）",
        },
        "月结状态": {
            "本月已完结": month_finished,
            "缺失日期": missing_days,
            "存在冲突": bool(company_conflicts or amount_mismatches or has_invalid_base or has_policy_conflict),
            "存在历史待核": bool(out_of_list_history),
            "存在待确认策略": has_unconfirmed_policy,
            "可否月结": not block_reasons,
            "禁止自动入账原因": block_reasons,
        },
        "汇总": {
            "已采集日数": len(ordered_snaps),
            "客户数": len(customer_rows),
            "账户数": len({k[1] for k in account_agg}),
            "竞价总消耗_分": tot_bid_stat,
            "竞价非赠款消耗_分": tot_bid_no_grant,
            "竞价赠款消耗_分": tot_bid_grant,
            "竞价ROI2消耗_分": tot_bid_roi2,
            "商务总消耗_千分之一分": tot_bill_cost_mf,
            "商务总消耗_分": _milli_to_fen(tot_bill_cost_mf),
            "清单外商务总消耗_千分之一分": out_list_cost_mf,
            "清单外商务总消耗_分": _milli_to_fen(out_list_cost_mf),
            "全部商务总消耗_千分之一分": all_bill_cost_mf,
            "全部商务总消耗_分": _milli_to_fen(all_bill_cost_mf),
            "清单外不同账户数": out_list_adv_count,
            "清单外不同公司数": out_list_comp_count,
            "商务非赠款消耗_千分之一分": tot_bill_ng_mf,
            "商务非赠款消耗_分": _milli_to_fen(tot_bill_ng_mf),
            "商务赠款消耗_千分之一分": tot_bill_g_mf,
            "商务赠款消耗_分": _milli_to_fen(tot_bill_g_mf),
            "商务代理商业绩消耗_千分之一分": tot_bill_perf_mf,
            "商务代理商业绩消耗_分": _milli_to_fen(tot_bill_perf_mf),
            "品牌消耗_千分之一分": tot_brand_mf,
            "品牌消耗_分": _milli_to_fen(tot_brand_mf),
            "竞价已含品牌_千分之一分": tot_brand_included_mf,
            "竞价已含品牌_分": _milli_to_fen(tot_brand_included_mf),
            "另计品牌_千分之一分": tot_brand_extra_mf,
            "另计品牌_分": _milli_to_fen(tot_brand_extra_mf),
            "非品牌商务消耗_千分之一分": tot_non_brand_mf,
            "非品牌商务消耗_分": _milli_to_fen(tot_non_brand_mf),
            "竞价与非品牌商务差异_千分之一分": tot_diff_mf,
            "竞价与非品牌商务差异_分": _milli_to_fen(tot_diff_mf),
        },
        "按日汇总": daily_rows,
        "客户汇总": customer_rows,
        "账户明细": account_rows,
        "异常与待核": {
            "公司冲突": company_conflicts,
            "金额不符": amount_mismatches,
            "历史待核清单": out_of_list_history,
            "账户历史汇总": history_account_summary,
        },
    }


def export_erp_staging(month, snapshots, policies):
    """Export ERP staging precheck rows:
    account_id (decimal str), date, spend (int fen), eligible (int fen).
    Rejects missing basis/policy, conflicts, precision loss, or invalid bounds.
    Does not write ERP.
    """
    _validate_month(month)
    ordered_snaps = _validate_snapshots_for_month(month, snapshots)
    if not ordered_snaps:
        raise MonthReportError("无有效日快照依据，拒绝导出")
    valid_policies = _validate_policies(policies)

    adv_company_ids = {}
    rows = []
    for snap in ordered_snaps:
        day = snap["day"]
        bids_by_adv = {b["advertiser_id"]: b for b in snap["bids"]}
        bills_by_adv = {}
        for bl in snap["bills"]:
            bills_by_adv.setdefault(bl["adv_id"], []).append(bl)

        for adv_id in bills_by_adv:
            if adv_id not in bids_by_adv:
                raise MonthReportError("存在清单外历史归属流水，缺乏当前清单依据，拒绝导出")

        for adv_id, bid in sorted(bids_by_adv.items()):
            cid = bid["company_id"]
            adv_bills = bills_by_adv.get(adv_id, [])
            bill_cids = {bl["company_id"] for bl in adv_bills}
            if bill_cids and bill_cids != {cid}:
                raise MonthReportError("存在公司归属冲突，拒绝导出")
            prev_cid = adv_company_ids.get(adv_id)
            if prev_cid is not None and prev_cid != cid:
                raise MonthReportError("存在同账户跨日公司归属变动，请先核对归属再导出")
            adv_company_ids[adv_id] = cid

            st, pol = _resolve_day_policy(valid_policies, cid, day)
            if st != "已确认" or pol is None:
                raise MonthReportError("存在未配置或冲突的结算策略，缺乏依据，拒绝导出")

            total_cost_mf = sum(bl["cost"] for bl in adv_bills)
            brand_mf = sum(
                bl["cost"] for bl in adv_bills if bl["business_type_name"] == BRAND_BIDDING_TYPE
            )
            rec = reconcile_account_day_brand(
                total_cost_mf, brand_mf, bid["stat_cost"], bid["roi2_cost"]
            )
            if not rec["matched"]:
                raise MonthReportError("按日按账户品牌/竞价对账金额不符，拒绝导出")

            eligible_mf = sum(bl[pol["basis"]] for bl in adv_bills)
            if total_cost_mf % 1000 != 0 or eligible_mf % 1000 != 0:
                raise MonthReportError("商务金额存在亚分精度，分单位导出将丢失精度，拒绝导出")

            spend_fen = total_cost_mf // 1000
            eligible_fen = eligible_mf // 1000
            if not (0 <= eligible_fen <= spend_fen) or any(
                not (0 <= bl[pol["basis"]] <= bl["cost"]) for bl in adv_bills
            ):
                raise MonthReportError("合格消耗超出总消耗范围，拒绝导出")

            rows.append(
                {
                    "account_id": str(adv_id),
                    "date": day,
                    "spend": spend_fen,
                    "eligible": eligible_fen,
                }
            )
    return rows


def _load_optional_policies(policies_path):
    path = Path(policies_path)
    try:
        st = path.lstat()
    except FileNotFoundError:
        return []
    except OSError:
        raise MonthReportError("无法读取策略配置文件") from None
    if not stat.S_ISREG(st.st_mode):
        raise MonthReportError("策略配置必须为常规文件")
    if st.st_mode & 0o037:
        raise MonthReportError("策略配置文件权限过宽")
    if st.st_uid not in (0, os.geteuid()):
        raise MonthReportError("策略配置文件属主无效")
    def policy_object(pairs):
        item = dict(pairs)
        if len(item) != len(pairs):
            raise MonthReportError("策略存在重复字段")
        return item

    try:
        raw = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=policy_object)
    except MonthReportError:
        raise
    except (OSError, ValueError, UnicodeDecodeError):
        raise MonthReportError("策略配置格式无效") from None
    return _validate_policies(raw)


def _atomic_write_text(target_path, text):
    parent = target_path.parent
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=str(parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, target_path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


@contextlib.contextmanager
def _reports_lock(state_dir):
    mo._ensure_state_dir(state_dir)
    reports_dir = qc._ensure_private_dir(Path(state_dir) / "reports")
    lock_path = reports_dir / "report.lock"
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(lock_path), flags, 0o600)
    except OSError:
        raise MonthReportError("无法打开月报锁文件") from None
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield reports_dir
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def run_month_report(
    month=None,
    state_dir=None,
    policies_path=DEFAULT_POLICIES_PATH,
    _hold_job_lock=True,
):
    profile = mo._PROFILE
    if profile.name != "qianchuan":
        raise MonthReportError("仅允许在千川模式下生成月报")
    st_dir = Path(state_dir) if state_dir is not None else profile.state_dir
    target_month = month if month is not None else (_beijing_today() - dt.timedelta(days=1)).strftime("%Y-%m")
    _validate_month(target_month)

    def _exec():
        policies = _load_optional_policies(policies_path)
        days_dir = st_dir / "days"
        snapshots = []
        if days_dir.exists():
            for p in sorted(days_dir.glob(f"{target_month}-*.json")):
                data = mo._read_private_json(p)
                if data is None:
                    raise MonthReportError("日快照文件无效")
                if data.get("day") != p.stem:
                    raise MonthReportError("快照日期与文件名不符")
                snapshots.append(data)

        report = build_month(target_month, snapshots, policies)
        html_text = qc_report.render_month_html(report)
        with _reports_lock(st_dir) as reports_dir:
            mo._atomic_write_json(reports_dir / f"{target_month}.json", report)
            _atomic_write_text(reports_dir / f"{target_month}.html", html_text)
        return {
            "month": target_month,
            "days": report["汇总"]["已采集日数"],
            "can_settle": report["月结状态"]["可否月结"],
        }

    if _hold_job_lock:
        with qc._qc_job_lock(st_dir):
            return _exec()
    return _exec()


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="千川月度对账与结算报表")
    parser.add_argument("--month", default=None, help="目标月份 YYYY-MM（默认北京时间昨天所在月）")
    args = parser.parse_args(argv)
    try:
        res = run_month_report(month=args.month)
        print(json.dumps(res, ensure_ascii=False))
        return 0
    except (MonthReportError, qc.CollectError, mo.OAuthError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception:
        print("月报生成失败", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
