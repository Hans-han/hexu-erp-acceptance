"""Versioned SKU offers and fulfilment trace. Business timestamps use Beijing local time."""
import datetime as dt
import json
import re

TZ = dt.timezone(dt.timedelta(hours=8))
PAYERS = ("品牌", "本公司", "下游客户")
TIME_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2})?$")


def local_time(value, label):
    if not isinstance(value, str) or not TIME_PATTERN.fullmatch(value):
        raise ValueError(label + "须包含日期及小时分钟")
    try:
        moment = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if moment.tzinfo:
            moment = moment.astimezone(TZ).replace(tzinfo=None)
        return moment.isoformat(timespec="seconds")
    except (ValueError, OverflowError):
        raise ValueError(label + "无效") from None


def now():
    return dt.datetime.now(TZ).replace(tzinfo=None).isoformat(timespec="seconds")


def window(data):
    import trade
    values = []
    for stamp, day, suffix in (("starts_at","starts_on","00:00:00"),("ends_at","ends_on","23:59:59")):
        if data.get(stamp):
            value = local_time(data[stamp], "团期")
            if data.get(day) and value[:10] != data[day]:
                raise ValueError("团期日期与北京时间不一致")
        else:
            value = trade.date_value(data.get(day),"团期日期") + "T" + suffix
        values.append(value)
    if values[1] < values[0]:
        raise ValueError("截团时间不能早于开团时间")
    return tuple(values)


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS tr_windows(
      group_code TEXT PRIMARY KEY REFERENCES tr_groups(code), starts_at TEXT NOT NULL, ends_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS tr_rules(
      id INTEGER PRIMARY KEY, group_code TEXT NOT NULL, sku TEXT NOT NULL, version INTEGER NOT NULL,
      effective_at TEXT NOT NULL, spec TEXT NOT NULL, summary TEXT NOT NULL, created_at TEXT NOT NULL,
      UNIQUE(group_code,sku,version), UNIQUE(group_code,sku,effective_at),
      FOREIGN KEY(group_code,sku) REFERENCES tr_items(group_code,sku)
    );
    CREATE TABLE IF NOT EXISTS tr_promo_orders(
      order_id INTEGER PRIMARY KEY REFERENCES tr_orders(id), ordered_at TEXT,
      rule_id INTEGER REFERENCES tr_rules(id), state TEXT NOT NULL,
      role TEXT NOT NULL CHECK(role IN ('sale','gift'))
    );
    CREATE TABLE IF NOT EXISTS tr_gift_links(
      gift_order_id INTEGER PRIMARY KEY REFERENCES tr_orders(id), rule_id INTEGER NOT NULL REFERENCES tr_rules(id),
      trigger_order_no TEXT NOT NULL, trigger_group TEXT NOT NULL, created_at TEXT NOT NULL,
      trigger_id INTEGER NOT NULL REFERENCES tr_orders(id)
    );
    CREATE INDEX IF NOT EXISTS tr_gift_trigger ON tr_gift_links(rule_id,trigger_group,trigger_order_no);
    INSERT OR IGNORE INTO tr_windows SELECT code,starts_on||'T00:00:00',ends_on||'T23:59:59' FROM tr_groups;
    INSERT OR IGNORE INTO tr_promo_orders(order_id,state,role) SELECT id,'历史未留存','sale' FROM tr_orders;
    """)


def update_window(db, data):
    import finance_control
    import trade
    code = trade.text_field(data, "group_code", "团号")
    start,end = window(data)
    previous = db.execute("""SELECT g.starts_on, substr(w.starts_at,1,10)
                             FROM tr_groups g LEFT JOIN tr_windows w ON w.group_code=g.code
                             WHERE g.code=?""", (code,)).fetchone()
    if not previous:
        raise ValueError("团号不存在")
    # A cutoff is inclusive. Check both schedules before running capacity
    # checks or updating either table, including time-only adjustments.
    finance_control.ensure_open_day(db, min(start[:10], previous[0], previous[1] or previous[0]))
    import fulfillment
    for limit in db.execute("SELECT sku,capacity FROM tr_limits WHERE group_code=?", (code,)):
        remaining = limit["capacity"] - fulfillment.used(db, code, limit["sku"])
        fulfillment.check_capacity(db, code, limit["sku"], remaining, start[:10], end[:10])
    db.execute("UPDATE tr_groups SET starts_on=?,ends_on=? WHERE code=?",(start[:10],end[:10],code))
    db.execute("""INSERT INTO tr_windows VALUES(?,?,?) ON CONFLICT(group_code) DO UPDATE SET
                  starts_at=excluded.starts_at, ends_at=excluded.ends_at""",(code,start,end))
    return {"starts_at": start, "ends_at": end}


def amount_text(value):
    return str(value // 100) if value % 100 == 0 else f"{value // 100}.{value % 100:02d}"


def normalize(db, group, data):
    import trade
    raw = data.get("rules")
    if not isinstance(raw,dict):
        raise ValueError("请填写 SKU 的规则")
    keys = {"buy_qty","gift_qty","gift_sku","spend_threshold_cents","discount_cents",
            "bundle_qty","bundle_price_cents","bundle_payer","free_ship_qty","free_ship_cents","gift_payer","discount_payer","shipping_payer","note"}
    if set(raw)-keys:
        raise ValueError("存在无法识别的规则字段")
    rule = {}
    for name in ("buy_qty","gift_qty","spend_threshold_cents","discount_cents","bundle_qty","bundle_price_cents","free_ship_qty","free_ship_cents"):
        rule[name] = trade.integer(raw.get(name) or 0, "规则数量或金额")
    for name in ("gift_payer","discount_payer","shipping_payer","bundle_payer"):
        rule[name] = raw.get(name) or "品牌"
        if rule[name] not in PAYERS:
            raise ValueError("费用承担方须为品牌、本公司或下游客户")
    rule["note"] = raw.get("note") or ""
    rule["gift_sku"] = raw.get("gift_sku") or ""
    if not isinstance(rule["note"],str) or len(rule["note"])>300:
        raise ValueError("SKU 说明最多 300 字")
    if not isinstance(rule["gift_sku"],str) or len(rule["gift_sku"])>120:
        raise ValueError("赠品 SKU 无效")
    gift = [bool(rule[k]) for k in ("buy_qty","gift_qty","gift_sku")]
    if any(gift) and not all(gift):
        raise ValueError("买赠需填写每买件数、赠送件数和赠品 SKU")
    if all(gift):
        trade.get_item(db,group,rule["gift_sku"])
    threshold,discount = rule["spend_threshold_cents"],rule["discount_cents"]
    if bool(threshold)!=bool(discount) or discount>threshold:
        raise ValueError("满减门槛和优惠需一起填写，减免金额不能超过门槛")
    if bool(rule["bundle_qty"])!=bool(rule["bundle_price_cents"]):
        raise ValueError("组合价需填写每组件数和每组金额")
    if rule["free_ship_qty"] and rule["free_ship_cents"]:
        raise ValueError("包邮请选择件数或金额门槛之一")
    return rule, describe(rule, internal=True)


def describe(rule, internal=False):
    labels=[]
    def add(label,payer):
        labels.append(label+(f"（{rule[payer]}承担）" if internal else ""))
    if rule["buy_qty"]:
        add(f"每买{rule['buy_qty']}件赠{rule['gift_qty']}件 {rule['gift_sku']}","gift_payer")
    if rule.get("bundle_qty"):
        add(f"同款每{rule['bundle_qty']}件组合价{amount_text(rule['bundle_price_cents'])}元","bundle_payer")
    if rule["spend_threshold_cents"]:
        add(f"标价满{amount_text(rule['spend_threshold_cents'])}元减{amount_text(rule['discount_cents'])}元，每单一次","discount_payer")
    if rule["free_ship_qty"] or rule["free_ship_cents"]:
        trigger = f"{rule['free_ship_qty']}件" if rule["free_ship_qty"] else f"{amount_text(rule['free_ship_cents'])}元"
        add(f"满{trigger}包邮","shipping_payer")
    if internal and rule["note"]:
        labels.append(rule["note"])
    return "；".join(labels) or "无促销"


def publish(db, data):
    import trade
    group=trade.text_field(data,"group_code","团号")
    sku=trade.text_field(data,"sku","SKU")
    trade.get_item(db,group,sku)
    effective=local_time(data.get("effective_at"),"生效时间")
    spec, summary=normalize(db,group,data)
    saved=json.dumps(spec,ensure_ascii=False,sort_keys=True)
    existing=db.execute("SELECT * FROM tr_rules WHERE group_code=? AND sku=? AND effective_at=?",
                        (group,sku,effective)).fetchone()
    if existing:
        if existing["spec"]!=saved:
            raise ValueError("同一生效时间已有另一个版本，请另设生效时间")
        return public(existing)
    last=db.execute("SELECT MAX(version),MAX(effective_at) FROM tr_rules WHERE group_code=? AND sku=?",
                    (group,sku)).fetchone()
    if last[1] and effective<=last[1]:
        raise ValueError("新版本的生效时间须晚于上一版本")
    cur=db.execute("INSERT INTO tr_rules(group_code,sku,version,effective_at,spec,summary,created_at) VALUES(?,?,?,?,?,?,?)",
                   (group,sku,(last[0] or 0)+1,effective,saved,summary,now()))
    return public(db.execute("SELECT * FROM tr_rules WHERE id=?",(cur.lastrowid,)).fetchone())


def public(record):
    if record is None:
        return None
    out=dict(record)
    out["rules"]=json.loads(out.pop("spec"))
    out["public_summary"]=describe(out["rules"])
    return out


def rules(db, group, sku):
    return [public(r) for r in db.execute(
        "SELECT * FROM tr_rules WHERE group_code=? AND sku=? ORDER BY effective_at DESC", (group,sku))]


def bind(db, order_id, data, order):
    stamp = local_time(data["ordered_at"],"下单时间") if data.get("ordered_at") else None
    if stamp and stamp[:10] != order["ordered_on"]:
        raise ValueError("下单日期与北京时间不一致")
    role=data.get("line_role") or "sale"
    if role not in ("sale","gift"):
        raise ValueError("订单行属性须为 sale 或 gift")
    if role=="gift":
        total=db.execute("SELECT retail_total_cents FROM tr_lines WHERE id=?",(order_id,)).fetchone()[0]
        if total!=0:
            raise ValueError("赠品订单行的消费者实付合计须明确为零")
    dates=db.execute("SELECT starts_at,ends_at FROM tr_windows WHERE group_code=?",(order["group_code"],)).fetchone()
    low = stamp or order["ordered_on"]+"T00:00:00"
    high = stamp or order["ordered_on"]+"T23:59:59"
    args=(order["group_code"],order["sku"])
    active=db.execute("""SELECT id FROM tr_rules WHERE group_code=? AND sku=? AND effective_at<=?
        ORDER BY effective_at DESC LIMIT 1""",(*args,low)).fetchone()
    crossing=not stamp and db.execute("""SELECT 1 FROM tr_rules WHERE group_code=? AND sku=?
        AND effective_at>? AND effective_at<=? LIMIT 1""",(*args,low,high)).fetchone()
    rule_id=None
    if role=="gift": state="赠品行"
    elif high<dates[0] or low>dates[1]: state="团期外"
    elif low<dates[0] or high>dates[1] or crossing: state="待补下单时分"
    elif active: state,rule_id="已匹配",active["id"]
    else: state="未配置"
    db.execute("""INSERT INTO tr_promo_orders VALUES(?,?,?,?,?) ON CONFLICT(order_id)
        DO UPDATE SET ordered_at=excluded.ordered_at,rule_id=excluded.rule_id,state=excluded.state,role=excluded.role""",
        (order_id,stamp,rule_id,state,role))


def check_replay(db, order, data):
    binding=db.execute("SELECT * FROM tr_promo_orders WHERE order_id=?",(order["id"],)).fetchone()
    if data.get("line_role") and binding["role"]!=data["line_role"]:
        raise ValueError("来源行的赠品属性与原记录不一致")
    if data.get("ordered_at"):
        stamp=local_time(data["ordered_at"],"下单时间")
        if stamp[:10]!=order["ordered_on"] or (binding["ordered_at"] and stamp!=binding["ordered_at"]):
            raise ValueError("来源行的下单时间与原记录不一致")
        if not binding["ordered_at"] and binding["state"]=="待补下单时分":
            bind(db,order["id"],{**data,"line_role":binding["role"]},order)
        else:
            db.execute("UPDATE tr_promo_orders SET ordered_at=COALESCE(ordered_at,?) WHERE order_id=?",
                       (stamp,order["id"]))


def complete_time(db,data):
    import trade
    order_id=trade.integer(data.get("order_id"),"订单行号",1)
    order=trade.dictionary(db.execute("SELECT * FROM tr_orders WHERE id=?",(order_id,)).fetchone(),"订单行不存在")
    stamp=local_time(data.get("ordered_at"),"下单时间")
    check_replay(db,order,{"ordered_at":stamp})
    return evaluate(db,order_id)


def evaluate(db, order_id):
    from trade import dictionary, integer
    order_id=integer(order_id,"订单行号",1)
    base=dictionary(db.execute("""SELECT o.order_no,o.group_code,o.sku,o.ordered_on,p.rule_id,p.state,p.role
        FROM tr_orders o JOIN tr_promo_orders p ON o.id=p.order_id WHERE o.id=?""",(order_id,)).fetchone(),"订单行不存在")
    result={**base,"offer":None,"gifts":[]}
    if base["role"]=="gift":
        link=db.execute("SELECT trigger_id FROM tr_gift_links WHERE gift_order_id=?",(order_id,)).fetchone()
        result["trigger_id"]=link[0] if link else None
    if base["rule_id"] is None: return result
    row=db.execute("SELECT * FROM tr_rules WHERE id=?",(base["rule_id"],)).fetchone()
    offer=public(row)
    result["offer"]=offer
    spec=offer["rules"]
    # Combine paid rows of the same source order, SKU and immutable rule version. Cancellations
    # do not qualify; subsequent returns remain visible separately from the checkout offer.
    aggregate=db.execute("""SELECT COALESCE(SUM(o.qty),0),COALESCE(SUM(o.refunded_qty),0),
        SUM(o.retail_total_cents),COUNT(*)-COUNT(o.retail_total_cents),i.retail_cents
        FROM tr_lines o JOIN tr_promo_orders p ON p.order_id=o.id JOIN tr_items i
        ON i.group_code=o.group_code AND i.sku=o.sku WHERE o.group_code=? AND o.order_no=?
        AND o.sku=? AND p.rule_id=? AND o.rank>=0 AND p.role='sale'""",
        (base["group_code"],base["order_no"],base["sku"],base["rule_id"])).fetchone()
    qty,returned,actual,missing,price=tuple(aggregate)
    gross=(None if qty else 0) if price is None else qty*price
    bundle_discount=0
    if spec.get("bundle_qty") and qty>=spec["bundle_qty"]:
        packs=qty//spec["bundle_qty"]
        bundle_discount=None if price is None else packs*max(0,price*spec["bundle_qty"]-spec["bundle_price_cents"])
    discount=0
    if spec["spend_threshold_cents"]:
        discount=None if gross is None else (spec["discount_cents"] if gross>=spec["spend_threshold_cents"] else 0)
    shipping=None
    if spec["free_ship_qty"]: shipping=qty>=spec["free_ship_qty"]
    if spec["free_ship_cents"] and gross is not None: shipping=gross>=spec["free_ship_cents"]
    expected=(qty//spec["buy_qty"])*spec["gift_qty"] if spec["buy_qty"] else 0
    unresolved=db.execute("""SELECT count(*) FROM tr_orders o JOIN tr_promo_orders p ON p.order_id=o.id
        WHERE o.group_code=? AND o.order_no=? AND o.sku=? AND o.rank>=0 AND p.state='待补下单时分'""",
        (base["group_code"],base["order_no"],base["sku"])).fetchone()[0]
    gifts=[dict(x) for x in db.execute("""SELECT o.id,o.source_id,o.line_no,o.qty,o.sku,o.status,o.warehouse,
        o.refunded_qty,l.trigger_id FROM tr_gift_links l JOIN tr_lines o ON o.id=l.gift_order_id
        WHERE l.rule_id=? AND l.trigger_group=? AND l.trigger_order_no=? ORDER BY o.id""",
        (base["rule_id"],base["group_code"],base["order_no"]))]
    linked=sum(x["qty"] for x in gifts if x["status"]!="已取消")
    if gross is not None:
        discount=min(discount,gross-bundle_discount)
    quoted=gross-bundle_discount-discount if gross is not None else None
    result.update(bundle_discount=bundle_discount,qty=qty,returned_qty=returned,listed_total=gross,discount=discount,quoted=quoted,
                  actual=None if missing else (actual or 0),free_shipping=shipping,gift_expected=expected,
                  gift_linked=linked,gift_remaining=max(0,expected-linked),gift_excess=max(0,linked-expected),
                  unresolved_lines=unresolved,gifts=gifts)
    return result


def fulfil(db,data):
    import trade
    trigger=trade.integer(data.get("order_id"),"触发订单行",1)
    actual_source=trade.text_field(data,"gift_source_id","赠品来源行号")
    quote=evaluate(db,trigger)
    if not quote.get("offer") or not quote["offer"]["rules"]["gift_sku"]:
        raise ValueError("该订单未匹配买赠机制")
    sku=quote["offer"]["rules"]["gift_sku"]
    action=data.get("mode","link")
    if action not in ("link","issue"):
        raise ValueError("选择关联赠品或登记出库")
    if action=="issue":
        # Use the ordinary order and stock paths. Replaying this gift is harmless and
        # upstream gifts are linked by their original IDs instead of making a second shipment.
        trade.enter_order(db,{"group_code":quote["group_code"],"order_no":quote["order_no"],
            "source_id":actual_source,"line_no":trade.text_field(data,"line_no","赠品原单行号"),
            "ordered_on":trade.date_value(data.get("ordered_on"),"赠品登记日"),"status":"已发货",
            "qty":trade.integer(data.get("qty"),"赠品件数",1,1000000),"sku":sku,"line_role":"gift",
            "retail_total_cents":0,
            "supply_total_cents":trade.integer(data.get("supply_total_cents"),"已确认的供货行总额",0,10**14),
            "cost_total_cents":trade.integer(data.get("cost_total_cents"),"已确认的品牌行总额",0,10**14)})
    gift=trade.dictionary(db.execute("""SELECT o.*,p.role FROM tr_lines o JOIN tr_promo_orders p
        ON p.order_id=o.id WHERE o.source_id=?""",(actual_source,)).fetchone(),"找不到已登记的赠品来源行")
    if gift["group_code"]!=quote["group_code"] or gift["order_no"]!=quote["order_no"] or gift["sku"]!=sku:
        raise ValueError("赠品来源须属于同一团、同一原单和规则指定 SKU")
    if gift["ordered_on"]<quote["ordered_on"]:
        raise ValueError("赠品日期早于触发订单下单日")
    if gift["retail_total_cents"]!=0 or gift["rank"]<1 or gift["id"]==trigger:
        raise ValueError("赠品行须已发货，且消费者实付为零")
    prior=db.execute("SELECT * FROM tr_gift_links WHERE gift_order_id=?",(gift["id"],)).fetchone()
    if prior:
        if prior["rule_id"]!=quote["rule_id"] or prior["trigger_order_no"]!=quote["order_no"] or prior["trigger_group"]!=quote["group_code"]:
            raise ValueError("赠品原单行已经核销其他活动")
        return {"id":gift["id"],"duplicate":True}
    if gift["role"]!="gift":
        # Imported zero-charge lines can be explicitly identified by the operator.
        if db.execute("SELECT 1 FROM tr_gift_links WHERE trigger_id=?",(gift["id"],)).fetchone():
            raise ValueError("该订单行已用作赠品触发行")
        db.execute("UPDATE tr_promo_orders SET role='gift',rule_id=NULL,state='赠品行' WHERE order_id=?",(gift["id"],))
        quote=evaluate(db,trigger)
    if quote["unresolved_lines"]:
        raise ValueError("同一原单仍有销售行待补下单时分，请先核对")
    if gift["qty"]>quote["gift_remaining"]:
        raise ValueError("赠品件数超过当前订单可核销数量")
    db.execute("INSERT INTO tr_gift_links VALUES(?,?,?,?,?,?)",
               (gift["id"],quote["rule_id"],quote["order_no"],quote["group_code"],now(),trigger))
    return {"id":gift["id"],"duplicate":False}
