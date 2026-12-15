"""Validate private daily snapshots and project only account-level observations."""
from datetime import date
import json
import os
import re
import stat
import sys
from typing import Any, Dict, Iterable, List, Optional, Tuple

AGENT_CONFIG_PATH = "/etc/hexu-qianchuan/agent.json"
DAYS_DIR = "/var/lib/hexu-qianchuan/days"
MAX_SAFE_INT = (1 << 53) - 1
_DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)


def _validate_day(value: Any) -> str:
    if not isinstance(value, str) or not _DAY_RE.fullmatch(value):
        raise ValueError("日期格式应为 YYYY-MM-DD")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("日期格式应为 YYYY-MM-DD") from exc
    return value


def _require_pos_int(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"invalid {label}")
    return value


def _require_safe_cents(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > MAX_SAFE_INT:
        raise ValueError(f"invalid {label}")
    return value


def _require_str(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"invalid {label}")
    return value


def _iter_items(value: Any, label: str) -> List[Dict[str, Any]]:
    if isinstance(value, (dict, str, bytes)) or not isinstance(value, Iterable):
        raise ValueError(f"invalid {label}")
    items = list(value)
    for item in items:
        if not isinstance(item, dict):
            raise ValueError(f"invalid {label} item")
    return items


def project(snapshots: Iterable[Dict[str, Any]], agent_id: int) -> Dict[str, Any]:
    auth_agent = _require_pos_int(agent_id, "agent_id")
    if isinstance(snapshots, (dict, str, bytes)) or not isinstance(snapshots, Iterable):
        raise ValueError("invalid snapshots")

    days_out: Dict[str, List[Dict[str, Any]]] = {}

    for snap in snapshots:
        if not isinstance(snap, dict):
            raise ValueError("invalid snapshot")
        day = _validate_day(snap.get("day"))
        if day in days_out:
            raise ValueError("duplicate day")
        snap_agent = _require_pos_int(snap.get("agent_id"), "agent_id")
        if snap_agent != auth_agent:
            raise ValueError("agent mismatch")

        bids = _iter_items(snap.get("bids"), "bids")
        if not bids:
            raise ValueError("empty bids")
        bills = _iter_items(snap.get("bills"), "bills")

        same_day_bills: Dict[int, List[Tuple[int, int]]] = {}
        for bill in bills:
            adv_id = _require_pos_int(bill.get("adv_id"), "adv_id")
            bill_company = _require_pos_int(bill.get("company_id"), "company_id")
            first_agent = _require_pos_int(bill.get("first_agent_id"), "first_agent_id")
            attr_date = _validate_day(bill.get("attribution_date"))
            if attr_date != day or first_agent != auth_agent:
                raise ValueError("bill outside snapshot scope")
            same_day_bills.setdefault(adv_id, []).append((first_agent, bill_company))

        seen_advs = set()
        rows: List[Dict[str, Any]] = []
        for bid in bids:
            bid_agent = _require_pos_int(bid.get("agent_id"), "agent_id")
            if bid_agent != auth_agent:
                raise ValueError("agent mismatch")
            adv_id = _require_pos_int(bid.get("advertiser_id"), "advertiser_id")
            if adv_id in seen_advs:
                raise ValueError("duplicate advertiser")
            seen_advs.add(adv_id)

            adv_name = _require_str(bid.get("advertiser_name"), "advertiser_name")
            company_id = _require_pos_int(bid.get("company_id"), "company_id")
            company_name = _require_str(bid.get("company_name"), "company_name")

            stat_cost = _require_safe_cents(bid.get("stat_cost"), "stat_cost")
            roi2_cost = _require_safe_cents(bid.get("roi2_cost"), "roi2_cost")
            cash_cost = _require_safe_cents(bid.get("cash_cost"), "cash_cost")
            grant_cost = _require_safe_cents(bid.get("grant_cost"), "grant_cost")
            if stat_cost != cash_cost + grant_cost:
                raise ValueError("cost mismatch")

            mismatch = any(
                fa != auth_agent or bc != company_id
                for fa, bc in same_day_bills.get(adv_id, ())
            )
            rows.append(
                {
                    "advertiser_id": str(adv_id),
                    "advertiser_name": adv_name,
                    "company_id": str(company_id),
                    "customer": company_name,
                    "cost_cents": roi2_cost,
                    "bid_cents": stat_cost,
                    "mismatch": mismatch,
                }
            )

        rows.sort(key=lambda r: (r["customer"], r["advertiser_id"]))
        days_out[day] = rows

    if not days_out:
        raise ValueError("empty snapshot set")
    sorted_days = {d: days_out[d] for d in sorted(days_out)}
    return {"version": 1, "agent_id": auth_agent, "days": sorted_days}


def _validate_feed(feed: Any) -> Dict[str, List[Dict[str, Any]]]:
    if not isinstance(feed, dict) or feed.get("version") != 1:
        raise ValueError("invalid feed")
    if "agent_id" in feed and feed["agent_id"] is not None:
        _require_pos_int(feed["agent_id"], "agent_id")
    days = feed.get("days")
    if not isinstance(days, dict):
        raise ValueError("invalid feed days")
    for d, rows in days.items():
        _validate_day(d)
        if not isinstance(rows, list):
            raise ValueError("invalid feed rows")
    return days


def daily(feed: Dict[str, Any], day: Optional[str] = None) -> Dict[str, Any]:
    days = _validate_feed(feed)
    latest_day = max(days) if days else None
    target_day = latest_day if day is None else _validate_day(day)

    rows_out: List[Dict[str, Any]] = []
    if target_day is not None and target_day in days:
        month_prefix = target_day[:7]
        month_cost: Dict[Tuple[str, str], int] = {}
        month_bid: Dict[Tuple[str, str], int] = {}
        reported: Dict[Tuple[str, str], int] = {}

        for d in sorted(days):
            if d[:7] != month_prefix or d > target_day:
                continue
            for r in days[d]:
                key = (r["advertiser_id"], r["company_id"])
                month_cost[key] = month_cost.get(key, 0) + r["cost_cents"]
                month_bid[key] = month_bid.get(key, 0) + r["bid_cents"]
                reported[key] = reported.get(key, 0) + 1

        for r in sorted(days[target_day], key=lambda item: (item["customer"], item["advertiser_id"])):
            key = (r["advertiser_id"], r["company_id"])
            rows_out.append(
                {
                    "advertiser_id": r["advertiser_id"],
                    "advertiser_name": r["advertiser_name"],
                    "company_id": r["company_id"],
                    "customer": r["customer"],
                    "cost_cents": r["cost_cents"],
                    "bid_cents": r["bid_cents"],
                    "mismatch": bool(r["mismatch"]),
                    "day": target_day,
                    "month_cost_cents": month_cost[key],
                    "month_bid_cents": month_bid[key],
                    "reported_days": reported[key],
                }
            )

    return {
        "source": "qianchuan_agent",
        "day": target_day,
        "latest_day": latest_day,
        "demo": False,
        "editable": False,
        "can_post": False,
        "closed": False,
        "rows": rows_out,
    }


def directory(feed: Dict[str, Any]) -> List[Dict[str, Any]]:
    days = _validate_feed(feed)
    records: Dict[str, Dict[str, Any]] = {}
    name_history: Dict[str, List[str]] = {}

    for d in sorted(days):
        for r in days[d]:
            adv_id = r["advertiser_id"]
            adv_name = r["advertiser_name"]
            hist = name_history.setdefault(adv_id, [])
            if adv_name not in hist:
                hist.append(adv_name)
            records[adv_id] = {
                "advertiser_id": adv_id,
                "customer": r["customer"],
                "company_id": r["company_id"],
                "advertiser_name": adv_name,
                "latest_day": d,
            }

    result: List[Dict[str, Any]] = []
    for adv_id, rec in records.items():
        current_name = rec["advertiser_name"]
        rec["aliases"] = [n for n in name_history[adv_id] if n != current_name]
        result.append(rec)

    result.sort(key=lambda r: (r["customer"], r["advertiser_id"]))
    return result


def historical_directory(
    feed: Dict[str, Any],
    start_day: Optional[str] = None,
    end_day: Optional[str] = None,
) -> List[Dict[str, Any]]:
    days = _validate_feed(feed)
    start_s = _validate_day(start_day) if start_day is not None else None
    end_s = _validate_day(end_day) if end_day is not None else None
    if start_s is not None and end_s is not None and start_s > end_s:
        raise ValueError("开始日期不能晚于结束日期")

    latest_owner: Dict[str, Tuple[str, str]] = {}
    for d in sorted(days):
        for r in days[d]:
            latest_owner[r["advertiser_id"]] = (r["company_id"], r["customer"])

    records: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    name_history: Dict[Tuple[str, str, str], List[str]] = {}

    for d in sorted(days):
        if start_s is not None and d < start_s:
            continue
        if end_s is not None and d > end_s:
            continue
        for r in days[d]:
            adv_id = r["advertiser_id"]
            company_id = r["company_id"]
            customer = r["customer"]
            adv_name = r["advertiser_name"]
            key = (adv_id, company_id, customer)
            hist = name_history.setdefault(key, [])
            if adv_name not in hist:
                hist.append(adv_name)
            prev = records.get(key)
            first_day = prev["first_day"] if prev is not None else d
            reported_days = (prev["reported_days"] if prev is not None else 0) + 1
            records[key] = {
                "advertiser_id": adv_id,
                "customer": customer,
                "company_id": company_id,
                "advertiser_name": adv_name,
                "first_day": first_day,
                "latest_day": d,
                "reported_days": reported_days,
                "is_current": latest_owner.get(adv_id) == (company_id, customer),
            }

    result: List[Dict[str, Any]] = []
    for key, rec in records.items():
        current_name = rec["advertiser_name"]
        rec["aliases"] = [n for n in name_history[key] if n != current_name]
        result.append(rec)

    result.sort(key=lambda r: (r["customer"], r["advertiser_id"], r["first_day"], r["company_id"]))
    return result


def _read_regular_json(path: str) -> Any:
    if os.path.islink(path) or os.path.islink(os.path.dirname(path)):
        raise ValueError("symlink rejected")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("not regular file")
    except Exception:
        os.close(fd)
        raise
    with os.fdopen(fd, "r", encoding="utf-8") as fh:
        return json.load(fh)


def main() -> int:
    try:
        cfg = _read_regular_json(AGENT_CONFIG_PATH)
        if not isinstance(cfg, dict):
            raise ValueError("invalid agent config")
        agent_id = _require_pos_int(cfg.get("agent_id"), "agent_id")

        if os.path.islink(DAYS_DIR) or os.path.islink(os.path.dirname(DAYS_DIR)):
            raise ValueError("symlink rejected")
        dir_st = os.lstat(DAYS_DIR)
        if not stat.S_ISDIR(dir_st.st_mode):
            raise ValueError("invalid days dir")

        snapshots: List[Dict[str, Any]] = []
        for entry in sorted(os.listdir(DAYS_DIR)):
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\.json", entry):
                continue
            day_str = _validate_day(entry[:-5])
            snap = _read_regular_json(os.path.join(DAYS_DIR, entry))
            if not isinstance(snap, dict) or snap.get("day") != day_str:
                raise ValueError("day mismatch")
            snapshots.append(snap)

        feed = project(snapshots, agent_id)
        sys.stdout.write(json.dumps(feed, ensure_ascii=False, separators=(",", ":")) + "\n")
        return 0
    except ValueError:
        sys.stderr.write("invalid agency report or configuration\n")
        return 1
    except OSError:
        sys.stderr.write("error: io failure\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
