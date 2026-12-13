"""Reconcile material spend using explicit, independent platform labels."""


def calculate(rows, total_cents):
    """Calculate one period. Rounded basis points are for display only.

    A dual-labelled row contributes once to total spend and once to each
    reward base. A confirmed zero-spend period has no defined spend shares.
    """
    from ads import asday, cents, required

    cents(total_cents, "考核总消耗", upper=2**53 - 1)
    if not isinstance(rows, list) or not rows:
        raise ValueError("缺少素材明细，不能按零消耗核算")
    seen = {}
    spend = quality = first = overlap = 0
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"第 {index} 条素材明细格式无效")
        key = (asday(row.get("day")), required(row, "account_id", "广告账户"),
               required(row, "material_id", "素材 ID"))
        amount = cents(row.get("cost_cents"), "素材消耗")
        good, debut = row.get("quality"), row.get("first")
        for flag, label in ((good, "优质"), (debut, "首发")):
            if type(flag) is not bool:
                raise ValueError(f"第 {index} 条素材的{label}标签尚未确认，请核对平台认定结果")
        record = (amount, good, debut)
        if key in seen:
            if seen[key] != record:
                raise ValueError(f"第 {index} 条与同日同账户的同一素材消耗或标签冲突")
            continue
        seen[key] = record
        spend += amount
        if good:
            quality += amount
        if debut:
            first += amount
        if good and debut:
            overlap += amount

    if spend != total_cents:
        raise ValueError(f"素材消耗合计 {spend} 分与考核总消耗 {total_cents} 分不一致，请核对范围")

    def share(amount):
        return (amount * 10000 + spend // 2) // spend if spend else None

    # 2.5% = 1/40. Add both bases before rounding half up to whole fen.
    return dict(total_cents=spend, rows=len(seen), overlap_cents=overlap,
                quality_cents=quality, first_cents=first,
                quality_bps=share(quality), first_bps=share(first),
                material_cents=(quality + first + 20) // 40)
