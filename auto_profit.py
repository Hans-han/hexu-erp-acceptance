"""Read-only 2026 comparisons. The server determines the ledger mode and permitted evidence."""
from datetime import date, timedelta

import ad_profit
import ads
import rebate_source

_ALLOWED_KEYS = frozenset({
    "algorithm",
    "as_of",
    "client",
    "product",
    "account_id",
    "ref_start",
    "ref_end",
    "start",
    "end",
    "supplement_customer_bps",
    "rebate_basis",
    "_actor",
})
_ROLES = frozenset({"admin", "finance", "editor", "operations", "viewer"})
_DATE_KEYS = ("ref_start", "ref_end", "start", "end")
_DEMO_PARAMS = {
    "山野研究所": (1500, 2000, 25),
    "禾木生活": (800, 400, 180),
    "有间好物": (1200, 900, 40),
}
_YEAR_START = date(2026, 1, 1)


def _fmt_pct(bps):
    return f"{bps / 100:g}%"


def _tier_bps(tiers):
    if not isinstance(tiers, list) or len(tiers) != 1 or not isinstance(tiers[0], dict):
        return None
    tier = tiers[0]
    if type(tier.get("min")) is not int or tier.get("min") != 0:
        return None
    bps = tier.get("bps")
    return bps if type(bps) is int and 0 <= bps <= 10000 else None


def _resolve_customer_policy(db, client, product, scope_ids, start_s, end_s):
    overlapping = []
    for p in ads.policy_registry(db):
        if p.get("layer") != "customer" or p.get("product") not in (product, "*"):
            continue
        if p["client"] != client and client not in (p.get("pooled_clients") or []):
            continue
        if p["effective_end"] < p["start_date"] or p["effective_end"] < start_s or p["start_date"] > end_s:
            continue
        p_accounts = set(p.get("account_ids") or [])
        if p_accounts and p_accounts.isdisjoint(scope_ids):
            continue
        overlapping.append(p)

    if not overlapping:
        msg = "未匹配到适用的对客条款"
        return False, None, msg, msg
    if len(overlapping) > 1:
        msg = "所选范围涉及多条对客条款，请按合同分别核算"
        return False, None, msg, msg

    p = overlapping[0]
    p_accounts = set(p.get("account_ids") or [])
    if not (p["start_date"] <= start_s and end_s <= p["effective_end"]):
        msg = "对客条款仅部分覆盖所选日期，不能作为单一合同"
        return False, None, msg, msg
    if p_accounts and (not scope_ids or not scope_ids.issubset(p_accounts)):
        msg = "对客条款仅部分覆盖所选账户，不能作为单一合同"
        return False, None, msg, msg
    if p.get("pooled_clients") or p["client"] != client:
        msg = "选定客户组合条款不能作为单一客户合同核算"
        return False, None, msg, msg

    bps = _tier_bps(p.get("tiers"))
    if (
        p.get("combination") != "sole"
        or p.get("mode") != "flat"
        or p.get("basis") != "spend"
        or p.get("ratio_bps") != 10000
        or p.get("cap") is not None
        or p.get("metric")
        or not str(p.get("reference") or "").strip()
        or bps is None
    ):
        msg = "需有依据、按总消耗计提的单一固定费率合同。其他条款请按政策台账复核。"
        return False, None, msg, msg

    scope_label = "全产品通用" if p.get("product") == "*" else f"{product}适用"
    return True, bps, f"对客合同 {p['policy_id']}（{scope_label}）", None


def _resolve_material_task(db, base, client, start_s, end_s, role, customer_bps):
    if role not in ("admin", "finance"):
        msg = "当前权限不可读取正式素材批次"
        return False, None, msg, msg

    rows = db.execute(
        """SELECT id FROM ad_rebate_tasks
           WHERE client = ? AND state = 'ready'
             AND CASE WHEN json_valid(summary) THEN
                 json_type(summary, '$.start') = 'text'
                 AND json_type(summary, '$.end') = 'text'
                 AND json_extract(summary, '$.start') <= ?
                 AND json_extract(summary, '$.end') >= ?
             ELSE 0 END
           ORDER BY id
           LIMIT 2""",
        (client, start_s, end_s),
    ).fetchall()
    if not rows:
        msg = "未找到覆盖激励期的已就绪正式素材批次"
        return False, None, msg, msg
    if len(rows) > 1:
        msg = "存在多个覆盖激励期的正式素材批次，无法自动选用"
        return False, None, msg, msg

    tid = rows[0][0]
    payload = dict(base, rebate_batch=tid, customer_bps=0 if customer_bps is None else customer_bps)
    try:
        res = rebate_source.profit(db, payload, save=False)
    except ValueError as exc:
        msg = f"正式素材批次 #{tid} 不可用：{exc}"
        return False, None, msg, msg

    q_bps = res["inputs"].get("quality_bps")
    f_bps = res["inputs"].get("first_bps")
    if q_bps is not None and f_bps is not None:
        src = f"正式素材批次 #{tid}：优质素材 {_fmt_pct(q_bps)}、首发素材 {_fmt_pct(f_bps)}"
    else:
        src = f"正式素材批次 #{tid}"
    return True, res, src, None


def preview(db, data, *, demo, role, observation_only=False, contract_db=None, company_id=None):
    if not isinstance(data, dict):
        raise ValueError("请求参数格式错误")
    extra = set(data) - _ALLOWED_KEYS
    if extra:
        raise ValueError(f"包含不允许的参数: {', '.join(sorted(extra))}")
    if data.get("algorithm") != "auto_2026":
        raise ValueError("不支持的核算口径")
    if type(demo) is not bool:
        raise ValueError("运行模式参数无效")
    if role not in _ROLES:
        raise ValueError("当前用户角色无权执行核算")

    two_part = data.get("rebate_basis") == "growth_increment"
    if "rebate_basis" in data and (not two_part or not observation_only):
        raise ValueError("该试算口径仅适用于 2026 年代理商日报")
    supplement_customer_bps = data.get("supplement_customer_bps")
    if "supplement_customer_bps" in data:
        if not observation_only:
            raise ValueError("仅代理商官方明细支持补充费率试算")
        if type(supplement_customer_bps) is not int or not (0 <= supplement_customer_bps <= 10000):
            raise ValueError("补充对客费率须为 0 至 10000 的整数基点")

    mode_row = db.execute("SELECT value FROM erp_settings WHERE key='mode'").fetchone()
    if (mode_row[0] if mode_row else None) != ("demo" if demo else "production"):
        raise ValueError("服务端运行模式与数据库设置不一致")

    client = ads.required(data, "client", "客户")
    raw_product = data.get("product")
    product = "巨量千川" if raw_product in (None, "") else ads.required(data, "product", "投放产品")
    raw_account = data.get("account_id")
    account_id = "" if raw_account in (None, "") else ads.required(data, "account_id", "广告账户")

    acc = None
    if account_id:
        acc = db.execute(
            "SELECT client, product, start_date FROM ad_accounts WHERE account_id=?",
            (account_id,),
        ).fetchone()
        if not acc or acc[0] != client or acc[1] != product:
            raise ValueError("指定账户不属于当前客户或投放产品")

    raw_as_of = data.get("as_of")
    as_of = ads.today() if raw_as_of in (None, "") else ads.asday(raw_as_of)

    provided = [k for k in _DATE_KEYS if data.get(k) not in (None, "")]
    if len(provided) not in (0, 4):
        raise ValueError("参照期和激励期的四个日期须同时提供或同时留空")

    if len(provided) == 4:
        ref_start, ref_end, start, end = (ads.asday(data[k]) for k in _DATE_KEYS)
    else:
        if as_of.year != 2026:
            raise ValueError("请选择 2026 年的激励期")
        anchor = as_of
        if demo:
            if account_id:
                latest = db.execute(
                    "SELECT MAX(date) FROM ad_spend WHERE account_id = ? AND date <= ?",
                    (account_id, as_of.isoformat()),
                ).fetchone()
            else:
                latest = db.execute(
                    """SELECT MAX(s.date) FROM ad_spend s
                       JOIN ad_accounts a ON a.account_id = s.account_id
                       WHERE a.client = ? AND a.product = ? AND s.date <= ?""",
                    (client, product, as_of.isoformat()),
                ).fetchone()
            if latest and latest[0]:
                anchor = ads.asday(latest[0])
        if anchor.year != 2026:
            raise ValueError("仅支持激励期完全位于 2026 年的核算")
        end = anchor
        start = max(_YEAR_START, end - timedelta(days=6))
        ref_end = start - timedelta(days=1)
        ref_start = ref_end - (end - start)

    if not ref_start <= ref_end < start <= end:
        raise ValueError("起始日不能晚于结束日，参照期须在激励期之前且不能重叠")
    if start.year != 2026 or end.year != 2026:
        raise ValueError("仅支持激励期完全位于 2026 年的核算")

    start_s, end_s = start.isoformat(), end.isoformat()
    if acc is not None and acc[2] > end_s:
        raise ValueError("指定账户在激励期尚未启用")

    base = dict(
        client=client,
        product=product,
        account_id=account_id,
        ref_start=ref_start.isoformat(),
        ref_end=ref_end.isoformat(),
        start=start_s,
        end=end_s,
    )
    issues = []

    if observation_only:
        if demo:
            raise ValueError("演示环境不能读取代理商报表")
        import material_feed
        import rebate_contracts

        scope_ids = {r[0] for r in db.execute(
            "SELECT account_id FROM ad_accounts WHERE client=? AND product=? AND start_date<=?",
            (client, product, end_s))}
        if account_id:
            scope_ids = {account_id}
        customer_ok, customer_bps = False, None
        customer_source = cust_issue = "未提供该客户的合同返点比例"
        if contract_db is not None and company_id:
            customer_ok, customer_bps, customer_source, cust_issue = rebate_contracts.resolve(
                contract_db, client, company_id, product, scope_ids, start_s, end_s)
        if not customer_ok and supplement_customer_bps is not None:
            if contract_db is not None and cust_issue != rebate_contracts.NO_CONTRACT:
                raise ValueError(cust_issue or "请先核对对客合同范围")
            customer_ok = True
            customer_bps = supplement_customer_bps
            customer_source = f"试算补充对客费率 {_fmt_pct(supplement_customer_bps)}"
            cust_issue = None
        elif customer_ok and supplement_customer_bps is not None:
            issues.append("当前范围已有生效对客合同，已按合同返点核算，未采用补充对客费率")
        if cust_issue and not (two_part and cust_issue in (rebate_contracts.NO_CONTRACT, "未提供该客户的合同返点比例")):
            issues.append(cust_issue)
        if two_part:
            rows, material_source = None, "按增速与增量合计，素材不重复计奖"
        else:
            rows, material_source = material_feed.resolve(db, base)
        material_ok = bool(rows)
        if not material_ok and not two_part:
            issues.append(material_source)
        params = dict(base, customer_bps=customer_bps if customer_ok else 0)
        if material_ok:
            result = ad_profit.preview(db, dict(params, material_rows=rows))
        else:
            result = ad_profit.preview(db, dict(params, quality_bps=0, first_bps=0))
    elif demo:
        if client in _DEMO_PARAMS and product == "巨量千川":
            quality_bps, first_bps, customer_bps = _DEMO_PARAMS[client]
            material_ok = customer_ok = True
            material_source = "演示素材占比"
            customer_source = "模拟对客条款"
            result = ad_profit.preview(
                db, dict(base, quality_bps=quality_bps, first_bps=first_bps, customer_bps=customer_bps)
            )
        else:
            material_ok = customer_ok = False
            material_source = "演示仅提供山野研究所、禾木生活、有间好物在巨量千川的素材参数"
            customer_source = "演示仅提供山野研究所、禾木生活、有间好物在巨量千川的对客比例"
            issues.extend(["当前客户或产品无演示素材参数", "当前客户或产品无演示对客比例"])
            result = ad_profit.preview(db, dict(base, quality_bps=0, first_bps=0, customer_bps=0))
    else:
        if account_id:
            scope_ids = {account_id}
        else:
            rows = db.execute(
                "SELECT account_id FROM ad_accounts WHERE client=? AND product=? AND start_date<=?",
                (client, product, end_s),
            ).fetchall()
            scope_ids = {r[0] for r in rows}

        customer_ok, customer_bps, customer_source, cust_issue = _resolve_customer_policy(
            db, client, product, scope_ids, start_s, end_s
        )
        if cust_issue:
            issues.append(cust_issue)

        material_ok, result, material_source, mat_issue = _resolve_material_task(
            db, base, client, start_s, end_s, role, customer_bps
        )
        if mat_issue:
            issues.append(mat_issue)

        if result is None:
            result = ad_profit.preview(
                db, dict(base, quality_bps=0, first_bps=0, customer_bps=0 if customer_bps is None else customer_bps)
            )

    result.pop("rebate_source", None)
    if result["period"]["missing"] > 0:
        issues.append(f"激励期缺少 {result['period']['missing']} 个账户日的消耗记录")
    if result["reference"]["missing"] > 0:
        issues.append(f"参照期缺少 {result['reference']['missing']} 个账户日的消耗记录")

    # The shared calculator needs numeric operands. Discard every field dependent
    # on a missing source; a missing proportion is never a confirmed zero.
    if two_part:
        result["rebate_basis"] = "growth_increment"
        result["inputs"].update(quality_bps=None, first_bps=None)
        result.update(material=None, material_pct=None)
    elif not material_ok:
        result["inputs"]["quality_bps"] = None
        result["inputs"]["first_bps"] = None
        result["material_pct"] = None
        result["material"] = None
        result["total"] = None
        result["profit"] = None
        result.pop("material_summary", None)
        # Only show discounted comparisons of the available components, never a
        # full reward or profit based on the calculator's internal zero placeholders.
        scenarios = result.pop("scenarios", None)
        if scenarios and not result["unresolved"]:
            result["known_scenarios"] = [
                {"growth": s["growth"], "known_platform_cents": s["total"]} for s in scenarios
            ]

    if not customer_ok:
        result["inputs"]["customer_bps"] = None
        result["customer"] = None
        result["profit"] = None
        for item in result.get("scenarios") or ():
            item["profit"] = None

    unresolved = result["unresolved"]
    if unresolved > 0:
        result["total"] = None
        result["profit"] = None
        for item in result.get("scenarios") or ():
            item["total"] = None
            item["profit"] = None
        issues.append(f"存在 {unresolved} 项待复核数据，暂不显示总激励与利润")

    result["known_platform_cents"] = None
    if result["complete"] and not unresolved and not result.get("policy_pending"):
        components = [result[k] for k in ("growth", "increment", "material") if result[k] is not None]
        if components:
            result["known_platform_cents"] = sum(components)
    result["algorithm"] = "auto_2026"
    result["demo"] = demo
    result["material_source"] = material_source
    result["customer_source"] = customer_source
    result["issues"] = issues
    result["version"] = None
    return result
