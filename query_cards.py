"""Build structured read-only query cards from workbench_mcp.read_tool results."""

PAGE_SIZE = 8
_LAYER_LABELS = {"customer": "我方返客户", "agency": "平台返我方"}
_SIDE_OPTIONS = [["ar", "应收（客户）"], ["ap", "应付（品牌）"]]


def _is_int(value):
    return type(value) is int


def _cents_text(value):
    if value is None or isinstance(value, bool):
        return "未知"
    if not isinstance(value, (int, float)):
        return str(value)
    cents = int(round(value))
    sign = "-" if cents < 0 else ""
    whole, frac = divmod(abs(cents), 100)
    return f"{sign}{whole:,}.{frac:02d} 元"


def _qty_text(value, unit="件"):
    if value is None or isinstance(value, bool):
        return "未知"
    return f"{value:,} {unit}" if isinstance(value, int) else f"{value} {unit}"


def _sum_or_none(values):
    total = 0
    for value in values:
        if value is None or isinstance(value, bool):
            return None
        total += value
    return total


def _str_arg(args, key, fallback=""):
    value = args.get(key)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return str(fallback).strip() if isinstance(fallback, str) and fallback.strip() else ""


def _int_arg(args, key, default=None):
    value = args.get(key)
    if _is_int(value) and value >= 0:
        return value
    if isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
        return int(value.strip())
    return default


def _col(key, label, kind="text"):
    return {"key": key, "label": label, "type": kind}


def _project(columns, rows):
    keys = [c["key"] for c in columns]
    return [{k: r.get(k) for k in keys} for r in rows]


def _paginate(rows, offset, upstream_offset=0, upstream_total=None, has_next=False):
    local_offset = offset - upstream_offset
    if local_offset < 0 or local_offset >= len(rows):
        page_rows = []
    else:
        page_rows = rows[local_offset : local_offset + PAGE_SIZE]
    if _is_int(upstream_total) and upstream_total >= 0:
        total = upstream_total
    elif not has_next:
        total = upstream_offset + len(rows) if (rows or upstream_offset == 0) else None
    else:
        total = None
    return page_rows, total


def _count_label(rows, total, upstream_offset=0, has_next=False, unit="条"):
    if _is_int(total):
        return f"{total:,} {unit}"
    if has_next:
        return f"{upstream_offset + len(rows):,}+ {unit}"
    return "未知"


def _card(title, source, note, tool, clean_args, offset, filters, metrics, columns, page_rows, total, chart=None):
    card = {
        "title": title,
        "source": source,
        "note": note,
        "query": {"tool": tool, "args": clean_args, "offset": offset},
        "filters": filters,
        "metrics": metrics,
        "columns": columns,
        "rows": _project(columns, page_rows),
        "total": total,
        "has_more": bool(page_rows) if total is None else offset + len(page_rows) < total,
        "limit": PAGE_SIZE,
    }
    if chart is not None:
        card["chart"] = chart
    return card


def _build_ad_report(args, result, offset):
    day = _str_arg(args, "date", result.get("date", ""))
    balance_day = _str_arg(args, "balance_date", result.get("balance_date", day))
    clients = result.get("clients") or []
    totals = result.get("totals") or {}
    trend = result.get("trend") or []
    columns = [
        _col("client", "客户"),
        _col("status", "状态"),
        _col("spend", "当日消耗", "cents"),
        _col("month_spend", "当月累计", "cents"),
        _col("average", "近7日日均", "cents"),
        _col("balance", "钱包余额", "cents"),
        _col("balance_date", "余额快照日"),
        _col("days_left", "预计可投天数", "number"),
    ]
    page_rows, total = _paginate(clients, offset)
    metrics = [
        ["当日消耗", _cents_text(totals.get("spend") if clients else None)],
        ["当月累计", _cents_text(totals.get("month_spend") if clients else None)],
        ["钱包余额", _cents_text(totals.get("balance") if clients else None)],
        ["客户数", f"{len(clients)} 家"],
    ]
    chart = (
        {"label": "近7日广告消耗趋势", "unit": "元", "points": [[p["date"], p.get("spend")] for p in trend]}
        if clients and trend
        else None
    )
    note = (
        f"消耗日 {day} · 余额截至 {balance_day}。缺报记为未知。"
        if clients
        else f"{day} 暂无广告账户记录，可调整消耗日期或余额日期重试。"
    )
    return _card(
        "广告消耗与余额",
        "ERP 广告台账",
        note,
        "get_ad_report",
        {"date": day, "balance_date": balance_day},
        offset,
        [
            {"key": "date", "label": "消耗日期", "type": "date", "required": True},
            {"key": "balance_date", "label": "余额日期", "type": "date", "required": True},
        ],
        metrics,
        columns,
        page_rows,
        total,
        chart,
    )


def _build_rebates(args, result, offset):
    day = _str_arg(args, "date", result.get("date", ""))
    raw_rows = result.get("rows") or []
    projected = [
        {
            "client": r.get("client"),
            "name": r.get("name"),
            "layer": _LAYER_LABELS.get(r.get("layer"), r.get("layer")),
            "period": r.get("period"),
            "base": r.get("base"),
            "estimated": r.get("estimated"),
            "actual": r.get("actual"),
            "difference": r.get("difference"),
            "decision": r.get("decision"),
            "missing": r.get("missing"),
        }
        for r in raw_rows
    ]
    columns = [
        _col("client", "客户"),
        _col("name", "政策名称"),
        _col("layer", "返点方向"),
        _col("period", "结算周期"),
        _col("base", "计提基数", "cents"),
        _col("estimated", "预估返点", "cents"),
        _col("actual", "实结返点", "cents"),
        _col("difference", "实预差额", "cents"),
        _col("decision", "核算状态"),
        _col("missing", "缺报天数", "number"),
    ]
    page_rows, total = _paginate(projected, offset)
    confirmed = sum(1 for r in raw_rows if r.get("actual") is not None)
    metrics = [["政策条数", f"{len(raw_rows)} 条"], ["已实结", f"{confirmed} 条"]]
    for layer, label in _LAYER_LABELS.items():
        values = [r.get("estimated") for r in raw_rows if r.get("layer") == layer]
        metrics.append([label + "预估", _cents_text(_sum_or_none(values)) if values else "未知"])
    note = (
        f"截至 {day} 返点核算；缺报或待复核条目预估为未知，不折算为零。"
        if raw_rows
        else f"截至 {day} 暂无生效返点政策记录，可调整核算截止日重试。"
    )
    return _card(
        "广告返点核算",
        "ERP 广告台账",
        note,
        "get_rebates",
        {"date": day},
        offset,
        [{"key": "date", "label": "核算截止日", "type": "date", "required": True}],
        metrics,
        columns,
        page_rows,
        total,
    )


def _build_advances(args, result, offset):
    day = _str_arg(args, "date", result.get("date", ""))
    raw_rows = result.get("rows") or []
    columns = [
        _col("ref", "垫款单号"),
        _col("client", "客户"),
        _col("date", "垫款日"),
        _col("due", "到期日"),
        _col("amount", "垫款本金", "cents"),
        _col("paid", "已回款", "cents"),
        _col("remaining", "未回款", "cents"),
        _col("overdue", "逾期天数", "number"),
    ]
    page_rows, total = _paginate(raw_rows, offset)
    principal = _sum_or_none(r.get("amount") for r in raw_rows) if raw_rows else None
    remaining = _sum_or_none(r.get("remaining") for r in raw_rows) if raw_rows else None
    overdue_cnt = sum(1 for r in raw_rows if (r.get("overdue") or 0) > 0)
    metrics = [
        ["垫款笔数", f"{len(raw_rows)} 笔"],
        ["垫款本金", _cents_text(principal)],
        ["未回款总额", _cents_text(remaining)],
        ["逾期笔数", f"{overdue_cnt} 笔"],
    ]
    note = (
        f"截至 {day} 垫款与回款台账；到期未结清自动计逾期天数。"
        if raw_rows
        else f"截至 {day} 暂无垫款记录，可调整截止日期重试。"
    )
    return _card(
        "广告垫款与回款",
        "ERP 广告台账",
        note,
        "get_advances",
        {"date": day},
        offset,
        [{"key": "date", "label": "截止日期", "type": "date", "required": True}],
        metrics,
        columns,
        page_rows,
        total,
    )


def _build_overview(_args, result, offset):
    groups = result.get("groups") or []
    trend = result.get("trend") or []
    columns = [
        _col("code", "团号"),
        _col("name", "团名"),
        _col("client", "客户"),
        _col("status", "状态"),
        _col("orders", "订单数", "number"),
        _col("sales", "净销售额", "cents"),
        _col("missing_retail", "缺零售价行数", "number"),
    ]
    page_rows, total = _paginate(groups, offset)
    metrics = [
        ["累计订单", _qty_text(result.get("order_count"), "单")],
        ["净销售额", _cents_text(result.get("net_sales"))],
        ["应收余额", _cents_text(result.get("receivable"))],
        ["应付余额", _cents_text(result.get("payable"))],
        ["缺零售价", _qty_text(result.get("missing_retail"), "行")],
    ]
    chart = (
        {"label": "近30日净销售趋势", "unit": "元", "points": [[p["date"], p.get("sales")] for p in trend]}
        if groups and trend
        else None
    )
    note = (
        "分销全期累计经营汇总；净销售额仅统计已录入零售价的订单行。"
        if groups
        else "暂无团购经营汇总记录。"
    )
    return _card(
        "分销经营汇总",
        "ERP 分销台账",
        note,
        "get_overview",
        {},
        offset,
        [],
        metrics,
        columns,
        page_rows,
        total,
        chart,
    )


def _build_stock(args, result, offset):
    sku = _str_arg(args, "sku")
    raw_rows = result.get("rows") or []
    columns = [
        _col("sku", "SKU"),
        _col("name", "商品名称"),
        _col("warehouse", "仓库"),
        _col("owner", "货主"),
        _col("kind", "库存类型"),
        _col("on_hand", "实存", "number"),
        _col("reserved", "占用", "number"),
        _col("available", "可用", "number"),
        _col("updated_on", "更新日期"),
    ]
    page_rows, total = _paginate(raw_rows, offset)
    on_hand = _sum_or_none(r.get("on_hand") for r in raw_rows) if raw_rows else None
    reserved = _sum_or_none(r.get("reserved") for r in raw_rows) if raw_rows else None
    available = _sum_or_none(r.get("available") for r in raw_rows) if raw_rows else None
    metrics = [
        ["仓库记录", f"{len(raw_rows)} 条"],
        ["实存合计", _qty_text(on_hand)],
        ["占用合计", _qty_text(reserved)],
        ["可用合计", _qty_text(available)],
    ]
    note = (
        f"SKU {sku} 当前仓库库存；未初始化库存实存/可用显示未知。"
        if raw_rows
        else f"未找到 SKU“{sku}”的库存记录，请核对精确 SKU 后重试。"
    )
    return _card(
        "仓库库存查询",
        "ERP 分销台账",
        note,
        "get_stock",
        {"sku": sku},
        offset,
        [{"key": "sku", "label": "SKU", "type": "text", "required": True}],
        metrics,
        columns,
        page_rows,
        total,
    )


def _build_find_order(args, result, offset):
    order_no = _str_arg(args, "order_no")
    raw_rows = result.get("rows") or []
    upstream_offset = _int_arg(args, "offset", 0)
    has_next = result.get("next_offset") is not None
    columns = [
        _col("order_no", "订单号"),
        _col("line_no", "行号"),
        _col("group_code", "团号"),
        _col("client", "客户"),
        _col("sku", "SKU"),
        _col("item_name", "商品名称"),
        _col("ordered_on", "下单日期"),
        _col("status", "状态"),
        _col("qty", "件数", "number"),
        _col("refunded_qty", "已退件数", "number"),
        _col("net_sales_cents", "净销售", "cents"),
        _col("ar_cents", "应收", "cents"),
        _col("ap_cents", "应付", "cents"),
    ]
    page_rows, total = _paginate(raw_rows, offset, upstream_offset, result.get("total"), has_next)
    qty_sum = _sum_or_none(r.get("qty") for r in raw_rows) if raw_rows else None
    sales_sum = _sum_or_none(r.get("net_sales_cents") for r in raw_rows) if raw_rows else None
    metrics = [
        ["订单行数", _count_label(raw_rows, total, upstream_offset, has_next, "行")],
        ["本页件数", _qty_text(qty_sum)],
        ["本页净销售", _cents_text(sales_sum)],
    ]
    note = (
        f"原订单号 {order_no} 明细；缺零售价行净销售为未知。"
        if raw_rows
        else f"未找到订单号“{order_no}”的订单记录，请核对订单号后重试。"
    )
    return _card(
        "订单明细查询",
        "ERP 分销台账",
        note,
        "find_order",
        {"order_no": order_no},
        offset,
        [{"key": "order_no", "label": "订单号", "type": "text", "required": True}],
        metrics,
        columns,
        page_rows,
        total,
    )


def _build_settlement(args, result, offset):
    side = _str_arg(args, "side", "ar")
    if side not in ("ar", "ap"):
        side = "ar"
    party = _str_arg(args, "party")
    is_ar = side == "ar"
    total_label = "应收总额" if is_ar else "应付总额"
    paid_label = "已收金额" if is_ar else "已付金额"
    bal_label = "应收余额" if is_ar else "应付余额"
    raw_rows = result.get("rows") or []
    columns = [
        _col("party", "往来单位"),
        _col("groups", "涉及团数", "number"),
        _col("total", total_label, "cents"),
        _col("paid", paid_label, "cents"),
        _col("balance", bal_label, "cents"),
    ]
    page_rows, total = _paginate(raw_rows, offset)
    due_sum = _sum_or_none(r.get("total") for r in raw_rows) if raw_rows else None
    paid_sum = _sum_or_none(r.get("paid") for r in raw_rows) if raw_rows else None
    bal_sum = _sum_or_none(r.get("balance") for r in raw_rows) if raw_rows else None
    metrics = [
        [total_label, _cents_text(due_sum)],
        [paid_label, _cents_text(paid_sum)],
        [bal_label, _cents_text(bal_sum)],
    ]
    note = (
        f"{'客户应收' if is_ar else '品牌应付'}结算余额汇总（按已达结算节点订单行计算）。"
        if raw_rows
        else f"未找到往来单位“{party}”的{'应收' if is_ar else '应付'}记录，可调整条件重试。"
    )
    return _card(
        "往来结算余额",
        "ERP 分销台账",
        note,
        "get_settlement",
        {"side": side, "party": party},
        offset,
        [
            {"key": "side", "label": "结算方向", "type": "select", "options": _SIDE_OPTIONS, "required": True},
            {"key": "party", "label": "往来单位", "type": "text", "required": True},
        ],
        metrics,
        columns,
        page_rows,
        total,
    )


def _build_pending_claims(args, result, offset):
    raw_rows = result.get("rows") or []
    upstream_offset = _int_arg(args, "offset", 0)
    has_next = result.get("next_offset") is not None
    projected = [
        {
            "order_no": r.get("order_no"),
            "line_no": r.get("line_no"),
            "shop": r.get("shop"),
            "sku": r.get("sku"),
            "qty": r.get("qty"),
            "ordered_on": r.get("ordered_on"),
            "warehouse": r.get("warehouse"),
            "candidates": "、".join(r.get("candidates") or []) or "无",
        }
        for r in raw_rows
    ]
    columns = [
        _col("order_no", "订单号"),
        _col("line_no", "行号"),
        _col("shop", "店铺"),
        _col("sku", "SKU"),
        _col("qty", "件数", "number"),
        _col("ordered_on", "下单日期"),
        _col("warehouse", "仓库"),
        _col("candidates", "候选团号"),
    ]
    page_rows, total = _paginate(projected, offset, upstream_offset, result.get("total"), has_next)
    qty_sum = _sum_or_none(r.get("qty") for r in raw_rows) if raw_rows else None
    metrics = [
        ["待认领行数", _count_label(raw_rows, total, upstream_offset, has_next, "行")],
        ["本页件数", _qty_text(qty_sum)],
    ]
    note = (
        "待人工归入团的来源订单行；归属操作请在工作台办理。"
        if page_rows
        else "当前页暂无待认领订单。"
    )
    return _card(
        "待认领订单",
        "ERP 分销台账",
        note,
        "list_pending_claims",
        {},
        offset,
        [],
        metrics,
        columns,
        page_rows,
        total,
    )


def _build_supplier_bills(args, result, offset):
    brand = _str_arg(args, "brand")
    as_of = _str_arg(args, "as_of", result.get("as_of", ""))
    raw_rows = result.get("rows") or []
    summary = result.get("summary") or []
    upstream_offset = _int_arg(args, "offset", 0)
    has_next = result.get("next_offset") is not None
    columns = [
        _col("brand", "品牌"),
        _col("bill", "原单号"),
        _col("kind", "原单口径"),
        _col("revision", "版本", "number"),
        _col("bill_on", "单据日期"),
        _col("effective_on", "生效日期"),
        _col("status", "状态"),
        _col("amount", "原单合计", "cents"),
        _col("unpaid", "原单未付", "cents"),
    ]
    page_rows, total = _paginate(raw_rows, offset, upstream_offset, result.get("total"), has_next)
    accrued = _sum_or_none(s.get("accrued") for s in summary) if summary else None
    source_sum = _sum_or_none(s.get("source") for s in summary) if summary else None
    outstanding = _sum_or_none(s.get("outstanding") for s in summary) if summary else None
    unmatched = result.get("unmatched_count")
    metrics = [
        ["原单数", _count_label(raw_rows, total, upstream_offset, has_next, "张")],
        ["原单有效合计", _cents_text(source_sum)],
        ["ERP应付发生", _cents_text(accrued)],
        ["ERP应付未付", _cents_text(outstanding)],
        ["待关联原单行", _qty_text(unmatched, "行")],
    ]
    note = (
        f"品牌 {brand} 截至 {as_of} 原单对账；仅有效原单计入金额汇总。"
        if page_rows
        else f"品牌“{brand}”截至 {as_of} 暂无原单记录，可调整品牌或日期重试。"
    )
    return _card(
        "品牌原单对账",
        "ERP 品牌对账台账",
        note,
        "get_supplier_bills",
        {"brand": brand, "as_of": as_of},
        offset,
        [
            {"key": "brand", "label": "品牌", "type": "text", "required": True},
            {"key": "as_of", "label": "对账截至日", "type": "date", "required": True},
        ],
        metrics,
        columns,
        page_rows,
        total,
    )


def _build_dispatch_review(args, result, offset):
    order = result.get("order") or {}
    refunds = result.get("refunds") or []
    payments = result.get("payments") or []
    order_id = _int_arg(args, "order_id", order.get("id"))
    all_rows = []
    if order:
        all_rows.append({
            "kind": "原订单行",
            "ref": f"{order.get('order_no', '')}#{order.get('line_no', '')}",
            "date": order.get("ordered_on"),
            "status": f"{order.get('status', '')} · {order.get('sku', '')} · {order.get('item_name', '')}".strip(" ·"),
            "qty": order.get("qty"),
            "amount": order.get("net_sales_cents"),
        })
    for r in refunds:
        desc = f"入库 {r.get('restock', 0)} 件"
        if r.get("note"):
            desc += f" · {r['note']}"
        all_rows.append({
            "kind": "售后记录",
            "ref": r.get("source_id"),
            "date": r.get("occurred_on"),
            "status": desc,
            "qty": r.get("qty"),
            "amount": r.get("retail_amount"),
        })
    for p in payments:
        all_rows.append({
            "kind": "核销凭证",
            "ref": p.get("voucher"),
            "date": None,
            "status": "已核销付款/收款",
            "qty": None,
            "amount": p.get("amount"),
        })
    columns = [
        _col("kind", "记录类型"),
        _col("ref", "单据/凭证号"),
        _col("date", "日期"),
        _col("status", "状态/说明"),
        _col("qty", "件数", "number"),
        _col("amount", "金额", "cents"),
    ]
    page_rows, total = _paginate(all_rows, offset)
    metrics = [
        ["订单状态", str(order.get("status") or "未知")],
        ["订单件数", _qty_text(order.get("qty"))],
        ["售后记录", f"{len(refunds)} 条"],
        ["核销记录", f"{len(payments)} 条"],
        ["净销售额", _cents_text(order.get("net_sales_cents"))],
    ]
    note = "仅误标已发货且无售后、无核销时可在订单页办理误发撤销。"
    if not all_rows:
        note = "未找到对应订单行复核记录，可调整订单行ID重试。"
    clean_args = {"order_id": order_id} if _is_int(order_id) else {}
    return _card(
        "误发撤销复核",
        "ERP 分销台账",
        note,
        "get_dispatch_review",
        clean_args,
        offset,
        [{"key": "order_id", "label": "订单行ID", "type": "text", "required": True}],
        metrics,
        columns,
        page_rows,
        total,
    )


_BUILDERS = {
    "get_ad_report": _build_ad_report,
    "get_rebates": _build_rebates,
    "get_advances": _build_advances,
    "get_overview": _build_overview,
    "get_stock": _build_stock,
    "find_order": _build_find_order,
    "get_settlement": _build_settlement,
    "list_pending_claims": _build_pending_claims,
    "get_supplier_bills": _build_supplier_bills,
    "get_dispatch_review": _build_dispatch_review,
}


def build(tool, args, result, offset=0):
    """Build a unified read-only query card from a single wb.read_tool result."""
    builder = _BUILDERS.get(tool)
    if builder is None:
        raise ValueError(f"不支持的查询卡片工具：{tool}")
    if not _is_int(offset) or offset < 0:
        raise ValueError("偏移量须为非负整数")
    safe_args = args if isinstance(args, dict) else {}
    safe_result = result if isinstance(result, dict) else {}
    upstream_offset = _int_arg(safe_args, "offset", 0)
    effective_offset = upstream_offset if offset == 0 and upstream_offset else offset
    return builder(safe_args, safe_result, effective_offset)
