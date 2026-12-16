"""Pure read-only query formatters for agent advertising feeds and inventory snapshots."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
import re
from typing import Any, Dict, List, Tuple

PAGE_SIZE = 8
MAX_AD_DAYS = 31
MAX_QUERY_LEN = 128
STALE_SECONDS = 4 * 3600
_BJ_TZ = dt.timezone(dt.timedelta(hours=8))
_DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)

_AD_ALLOWED_ARGS = frozenset({"date", "start", "q", "balance_date"})
_INV_ALLOWED_ARGS = frozenset({"sku", "warehouse"})

_AD_COLUMNS = [
    {"key": "customer", "label": "客户", "type": "text"},
    {"key": "cost_cents", "label": "全域消耗", "type": "cents"},
    {"key": "bid_cents", "label": "竞价消耗", "type": "cents"},
    {"key": "advertiser_id", "label": "账户ID", "type": "text"},
    {"key": "advertiser_name", "label": "账户名", "type": "text"},
    {"key": "reported_days", "label": "已报天数", "type": "number"},
    {"key": "mismatch", "label": "归属异常", "type": "text"},
    {"key": "company_id", "label": "公司ID", "type": "text"},
]

_AD_FILTERS = [
    {"key": "start", "label": "开始日期", "type": "date", "required": False},
    {"key": "date", "label": "截止日期", "type": "date", "required": True},
    {"key": "q", "label": "客户/账户", "type": "text", "required": False},
]

_INV_COLUMNS = [
    {"key": "goodsName", "label": "商品名", "type": "text"},
    {"key": "useQuantity", "label": "正品可用", "type": "number"},
    {"key": "currentQuantity", "label": "当前", "type": "number"},
    {"key": "unitName", "label": "单位", "type": "text"},
    {"key": "warehouse", "label": "仓", "type": "text"},
    {"key": "skuName", "label": "规格", "type": "text"},
    {"key": "skuBarcode", "label": "条码", "type": "text"},
    {"key": "goodsNo", "label": "货号", "type": "text"},
    {"key": "skuId", "label": "SKU ID", "type": "text"},
    {"key": "warnings", "label": "警告", "type": "text"},
]

_INV_FILTERS = [
    {"key": "sku", "label": "条码、货号或商品名", "type": "text", "required": True},
    {"key": "warehouse", "label": "仓名或仓码", "type": "text", "required": False},
]


def _validate_offset(offset: Any) -> int:
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("offset 必须为非负整数")
    return offset


def _validate_args_dict(args: Any, allowed: frozenset[str]) -> Dict[str, Any]:
    if not isinstance(args, dict):
        raise ValueError("参数必须为对象")
    extra = set(args) - allowed
    if extra:
        raise ValueError(f"不支持的参数: {', '.join(sorted(extra))}")
    return args


def _validate_day(value: Any, label: str = "日期") -> dt.date:
    if not isinstance(value, str) or not _DAY_RE.fullmatch(value):
        raise ValueError(f"{label}格式应为 YYYY-MM-DD")
    try:
        parsed = dt.date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{label}格式应为 YYYY-MM-DD") from exc
    if parsed.isoformat() != value:
        raise ValueError(f"{label}格式应为 YYYY-MM-DD")
    return parsed


def _validate_text(value: Any, label: str, *, required: bool = False) -> str:
    if value is None:
        if required:
            raise ValueError(f"缺少必填参数 {label}")
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{label}必须为字符串")
    if len(value) > MAX_QUERY_LEN or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError(f"{label}长度不能超过{MAX_QUERY_LEN}且禁止包含控制字符")
    cleaned = value.strip()
    if required and not cleaned:
        raise ValueError(f"{label}不能为空")
    return cleaned


def _fmt_cents(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    whole, frac = divmod(abs(cents), 100)
    return f"{sign}{whole:,}.{frac:02d}元"


def validate_feed(feed: Any) -> Dict[str, Any]:
    if not isinstance(feed, dict) or feed.get("version") != 1:
        raise ValueError("广告数据源格式无效")
    days = feed.get("days")
    if not isinstance(days, dict):
        raise ValueError("广告数据源 days 无效")
    for day_str, rows in days.items():
        _validate_day(day_str, "报表日期")
        if not isinstance(rows, list):
            raise ValueError("广告报表行格式无效")
        seen = set()
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("广告报表记录无效")
            for k in ("advertiser_id", "advertiser_name", "company_id", "customer"):
                if not isinstance(row.get(k), str):
                    raise ValueError(f"广告报表字段 {k} 无效")
            if not row["advertiser_id"] or row["advertiser_id"] in seen:
                raise ValueError("日报账户重复或缺失")
            seen.add(row["advertiser_id"])
            for k in ("cost_cents", "bid_cents"):
                v = row.get(k)
                if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                    raise ValueError(f"广告报表字段 {k} 无效")
            if not isinstance(row.get("mismatch"), bool):
                raise ValueError("广告报表字段 mismatch 无效")
    return feed


def advertising(
    feed: Dict[str, Any],
    args: Dict[str, Any],
    offset: int = 0,
) -> Tuple[str, Dict[str, Any]]:
    """Query read-only agent advertising feed across a 1..31 day inclusive range."""
    off = _validate_offset(offset)
    days = feed["days"]  # Validated once per published file by business_query.
    clean_args = _validate_args_dict(args, _AD_ALLOWED_ARGS)

    if "date" not in clean_args:
        raise ValueError("缺少必填参数 date")
    end_date = _validate_day(clean_args["date"], "截止日期")

    raw_start = clean_args.get("start")
    if raw_start is None or raw_start == "":
        start_date = end_date
    else:
        start_date = _validate_day(raw_start, "开始日期")
    if start_date > end_date:
        raise ValueError("开始日期不能晚于截止日期")
    total_days = (end_date - start_date).days + 1
    if total_days > MAX_AD_DAYS:
        raise ValueError(f"查询日期跨度最多 {MAX_AD_DAYS} 天")

    raw_bal = clean_args.get("balance_date")
    if raw_bal is not None and raw_bal != "":
        _validate_day(raw_bal, "余额日期")

    q = _validate_text(clean_args.get("q"), "q", required=False)
    q_lower = q.lower()

    start_str = start_date.isoformat()
    end_str = end_date.isoformat()
    day_list = [(start_date + dt.timedelta(days=i)).isoformat() for i in range(total_days)]
    latest_day = max((d for d, rows in days.items() if rows), default=None)

    grouped: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    chart_points: List[List[Any]] = []
    reported_days = 0
    total_cost = 0
    total_bid = 0

    for d in day_list:
        day_rows = days.get(d)
        if not day_rows:
            chart_points.append([d, None])
            continue
        matched = False
        day_cost = 0
        for r in day_rows:
            if q_lower and not (
                q_lower in r["customer"].lower()
                or q_lower in r["advertiser_name"].lower()
                or q_lower in r["advertiser_id"].lower()
            ):
                continue
            matched = True
            cost = r["cost_cents"]
            bid = r["bid_cents"]
            day_cost += cost
            total_cost += cost
            total_bid += bid

            gkey = (r["customer"], r["company_id"], r["advertiser_id"])
            acc = grouped.get(gkey)
            if acc is None:
                grouped[gkey] = {
                    "customer": r["customer"],
                    "company_id": r["company_id"],
                    "advertiser_name": r["advertiser_name"],
                    "advertiser_id": r["advertiser_id"],
                    "cost_cents": cost,
                    "bid_cents": bid,
                    "reported_days": 1,
                    "_mismatch": r["mismatch"],
                }
            else:
                acc["advertiser_name"] = r["advertiser_name"]
                acc["cost_cents"] += cost
                acc["bid_cents"] += bid
                acc["reported_days"] += 1
                if r["mismatch"]:
                    acc["_mismatch"] = True
        reported_days += int(matched)
        chart_points.append([d, day_cost if matched else None])
    if max(total_bid, total_cost) > 2**53 - 1:
        raise ValueError("合计金额过大，请缩短查询日期范围")

    ranked = sorted(
        grouped.values(),
        key=lambda x: (-x["cost_cents"], -x["bid_cents"], x["customer"], x["company_id"], x["advertiser_id"]),
    )
    rows_out = [
        {
            "customer": item["customer"],
            "company_id": item["company_id"],
            "advertiser_name": item["advertiser_name"],
            "advertiser_id": item["advertiser_id"],
            "cost_cents": item["cost_cents"],
            "bid_cents": item["bid_cents"],
            "reported_days": item["reported_days"],
            "mismatch": "异常" if item["_mismatch"] else "",
        }
        for item in ranked[off : off + PAGE_SIZE]
    ]

    total_accounts = len({r["advertiser_id"] for r in ranked})
    query_args = {"start": start_str, "date": end_str}
    if q:
        query_args["q"] = q
    period = end_str if start_str == end_str else f"{start_str} 至 {end_str}"
    title = "千川消耗"
    metrics = [
        ["全域消耗", _fmt_cents(total_cost) if ranked else "未知"],
        ["竞价消耗", _fmt_cents(total_bid) if ranked else "未知"],
        ["账户数", str(total_accounts)],
        ["有记录天数", f"{reported_days}/{total_days} 天"],
    ]
    note = period + " · "
    if not ranked:
        note += "无匹配的账户记录。" if q else "暂无日报。"
        if latest_day:
            note += f"最近报表 {latest_day}。"
    else:
        note += "仅汇总已报记录，空缺不计零。"
        if any(r["_mismatch"] for r in ranked):
            note += "存在归属异常，请核对。"
    note += "代理日报未提供钱包余额。"
    ans_lines = [f"{title} · {note}", " · ".join(k + " " + v for k, v in metrics)]
    for r in rows_out:
        ans_lines.append(f"{r['customer']} ({r['advertiser_id']}) · 全域 {_fmt_cents(r['cost_cents'])} · 竞价 {_fmt_cents(r['bid_cents'])}")
    card: Dict[str, Any] = {
        "title": title,
        "source": "千川代理日报",
        "note": note,
        "query": {"tool": "get_ad_report", "args": query_args, "offset": off},
        "filters": [dict(f) for f in _AD_FILTERS],
        "metrics": metrics,
        "columns": [dict(c) for c in _AD_COLUMNS],
        "rows": rows_out,
        "total": len(ranked),
        "limit": PAGE_SIZE,
        "chart": {"label": "全域消耗", "unit": "元", "points": chart_points},
    }
    card["has_more"] = off + PAGE_SIZE < len(ranked)
    if latest_day is not None:
        card["latest"] = latest_day
    return "\n".join(ans_lines), card


def _wh_label(row: Dict[str, Any]) -> str:
    name = str(row.get("warehouseName") or "").strip()
    code = str(row.get("warehouseCode") or "").strip()
    if name and code and code not in name:
        return f"{name} ({code})"
    return name or code or "未知仓库"


def inventory(
    snapshot: Dict[str, Any],
    args: Dict[str, Any],
    offset: int = 0,
) -> Tuple[str, Dict[str, Any]]:
    """Query the latest read-only inventory snapshot by SKU/barcode/goodsNo/Chinese goodsName."""
    off = _validate_offset(offset)
    if not isinstance(snapshot, dict) or snapshot.get("kind") != "inventory" or not isinstance(snapshot.get("rows"), list):
        raise ValueError("库存快照无效")
    clean_args = _validate_args_dict(args, _INV_ALLOWED_ARGS)
    if "sku" not in clean_args:
        raise ValueError("缺少必填参数 sku")
    sku = _validate_text(clean_args["sku"], "sku", required=True)
    wh_filter = _validate_text(clean_args.get("warehouse"), "warehouse", required=False)

    end = str(snapshot.get("end") or "").strip()
    try:
        end_dt = dt.datetime.strptime(end, "%Y-%m-%d %H:%M:%S").replace(tzinfo=_BJ_TZ)
        stale = (dt.datetime.now(_BJ_TZ) - end_dt).total_seconds() > STALE_SECONDS
    except ValueError:
        stale = True

    all_rows = snapshot["rows"]
    hits = [
        r for r in all_rows
        if sku in (r.get("skuBarcode"), r.get("skuId"), r.get("goodsNo"))
    ]
    if not hits and any(ch.isalpha() for ch in sku) and not any(ch.isdigit() for ch in sku):
        hits = [
            r for r in all_rows
            if sku.casefold() in (r.get("goodsName") or "").casefold()
        ]
    if wh_filter:
        hits = [
            r for r in hits
            if str(r.get("warehouseName") or "").strip() == wh_filter
            or str(r.get("warehouseCode") or "").strip() == wh_filter
        ]

    # The inventory loader normalizes fractional quantities to decimal strings.
    # Keep them exact and only project the requested page.
    total = len(hits)
    query_args = {"sku": sku}
    if wh_filter:
        query_args["warehouse"] = wh_filter
    notes = ["同步至 " + end + "（北京）"]
    if stale:
        notes.append("快照已超过4小时，请复核")
    units, warehouses, flags = set(), set(), set()
    rows_out = []
    for index, item in enumerate(hits):
        wh = _wh_label(item)
        warehouses.add(wh)
        unit = item.get("displayUnit") or item.get("unitName") or ""
        units.add(unit)
        warnings = []
        if "测试" in wh or "test" in wh.lower():
            warnings.append("测试仓")
        if any(str(item.get(k)).startswith("-") for k in ("useQuantity", "currentQuantity")):
            warnings.append("负数库存")
        flags.update(warnings)
        if off <= index < off + PAGE_SIZE:
            row = {c["key"]: item.get(c["key"]) for c in _INV_COLUMNS}
            if item.get("displayUnit"):
                row.update(unitName=unit, skuName=item["displaySpec"])
            row.update(warehouse=wh, warnings="、".join(warnings), skuId=str(item.get("skuId") or ""))
            rows_out.append(row)

    metrics = [["匹配记录", str(total)], ["涉及仓库", str(len(warehouses))]]
    notes.extend(sorted(flags))
    chart = None
    if total and len(units) == 1 and "" not in units:
        unit = next(iter(units))
        if not flags:
            for key, label in (("useQuantity", "正品可用合计"), ("currentQuantity", "当前库存合计")):
                values = [r.get(key) for r in hits]
                value = "未知" if None in values else format(sum(map(Decimal, values)), "f") + unit
                metrics.append([label, value])
        else:
            notes.append("异常记录按仓列出，暂不合计")
        if rows_out:
            points = [[r["warehouse"] + " · " + str(r["skuName"] or r["skuId"]), r["useQuantity"]] for r in rows_out]
            chart = {"label": "本页正品可用", "unit": unit, "points": points}
    elif total:
        notes.append("单位不同或缺失，按明细查看")
    else:
        notes.append("未找到匹配的库存")
    note = " · ".join(notes)
    lines = [f"吉客云库存 · {note}"]
    for r in rows_out:
        def qty(k):
            return str(r[k]) + (r["unitName"] or "") if r[k] is not None else "未知"
        lines.append(f"{r['goodsName']} · {r['warehouse']} · 当前 {qty('currentQuantity')} · 正品可用 {qty('useQuantity')}")
    answer = "\n".join(lines)
    card: Dict[str, Any] = {
        "title": "库存查询",
        "source": "吉客云库存快照",
        "note": note,
        "query": {"tool": "get_stock", "args": query_args, "offset": off},
        "filters": [dict(f) for f in _INV_FILTERS],
        "metrics": metrics,
        "columns": [dict(c) for c in _INV_COLUMNS],
        "rows": rows_out,
        "total": total,
        "limit": PAGE_SIZE,
    }
    card["has_more"] = off + PAGE_SIZE < total
    if chart is not None:
        card["chart"] = chart
    return answer, card
