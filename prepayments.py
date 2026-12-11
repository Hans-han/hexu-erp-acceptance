"""Customer cash receipts and their dated applications, in integer fen."""
import hashlib
import json

import trade


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS customer_deposits(
            ref TEXT PRIMARY KEY, client TEXT NOT NULL, received_on TEXT NOT NULL,
            amount INTEGER NOT NULL CHECK(amount>0), account_id TEXT REFERENCES ad_accounts(account_id));
        CREATE TABLE IF NOT EXISTS deposit_uses(
            ref TEXT PRIMARY KEY, deposit_ref TEXT NOT NULL REFERENCES customer_deposits(ref),
            applied_on TEXT NOT NULL, target_type TEXT NOT NULL, target TEXT NOT NULL,
            amount INTEGER NOT NULL CHECK(amount>0), posting_ref TEXT NOT NULL UNIQUE);
    """)

    # Either module can be initialized on its own. Install the shared invariant once both exist.
    cash_tables = db.execute("""SELECT count(*) FROM sqlite_master WHERE type='table'
                                AND name IN ('tr_vouchers','ad_repayments')""").fetchone()[0]
    if cash_tables == 2:
        db.executescript("""
            CREATE TRIGGER IF NOT EXISTS trade_payment_unique_bank_ref BEFORE INSERT ON tr_vouchers
            WHEN EXISTS (SELECT 1 FROM ad_repayments WHERE ref=NEW.ref)
            BEGIN SELECT RAISE(ABORT,'银行流水已用于垫款回款'); END;
            CREATE TRIGGER IF NOT EXISTS ad_repayment_unique_bank_ref BEFORE INSERT ON ad_repayments
            WHEN EXISTS (SELECT 1 FROM tr_vouchers WHERE ref=NEW.ref)
            BEGIN SELECT RAISE(ABORT,'银行流水已用于订单收付'); END;
        """)


def register(db,data):
    import ads
    ref=trade.text_field(data,"ref","银行流水")
    client=trade.text_field(data,"client","客户")
    day=trade.date_value(data.get("received_on"),"到账日期")
    amount=trade.integer(data.get("amount"),"金额（分）",1,10**14)
    account=data.get("account_id") or None
    if not db.execute("SELECT client FROM tr_groups WHERE client=? UNION SELECT client FROM ad_clients WHERE client=?",(client,client)).fetchone():
        raise ValueError("客户尚未建档")
    if account and not db.execute("SELECT 1 FROM ad_accounts WHERE account_id=? AND client=?",(account,client)).fetchone():
        raise ValueError("广告账户与预存客户不匹配")
    if ref.startswith("PRE-") or db.execute("SELECT ref FROM tr_vouchers WHERE ref=? UNION SELECT ref FROM ad_repayments WHERE ref=?",(ref,ref)).fetchone():
        raise ValueError("流水编号已用于资金核销或为系统保留")
    return ads.insert_once(db,"customer_deposits",["ref","client","received_on","amount","account_id"],(ref,client,day,amount,account))


def apply(db,data):
    import ads
    ref=trade.text_field(data,"ref","分配流水")
    deposit=trade.text_field(data,"deposit_ref","预存流水")
    day=trade.date_value(data.get("applied_on"),"分配日期")
    amount=trade.integer(data.get("amount"),"本次分配金额（分）",1,10**13)
    kind=data.get("target_type")
    if kind not in ("order","advance","ad_funding"):
        raise ValueError("请选择订单、垫款或广告账户充值")
    target=trade.text_field(data,"target","对象编号")
    posting="PRE-"+hashlib.sha256(ref.encode()).hexdigest()
    old=db.execute("SELECT deposit_ref,applied_on,target_type,target,amount FROM deposit_uses WHERE ref=?",(ref,)).fetchone()
    if old:
        if tuple(old)!=(deposit,day,kind,target,amount):
            raise ValueError("分配编号已使用且内容不一致")
        return {"duplicate":True,"posting_ref":posting}
    cash=trade.dictionary(db.execute("SELECT * FROM customer_deposits WHERE ref=?",(deposit,)).fetchone(),"预存流水不存在")
    used=db.execute("SELECT COALESCE(SUM(amount),0) FROM deposit_uses WHERE deposit_ref=?",(deposit,)).fetchone()[0]
    if day<cash["received_on"] or amount>cash["amount"]-used:
        raise ValueError("分配日期早于到账或可用预存余额不足")
    if kind=="order":
        oid=trade.integer(target,"订单行号",1)
        row=db.execute("SELECT client FROM tr_lines WHERE id=?",(oid,)).fetchone()
        if not row or row[0]!=cash["client"] or cash["account_id"]:
            raise ValueError("客户或预存用途与订单不匹配")
        trade.enter_payment(db,dict(ref=posting,paid_on=day,side="ar",order_id=oid,amount=amount),internal=True)
    elif kind=="advance":
        row=db.execute("SELECT client,account_id FROM ad_advances WHERE ref=?",(target,)).fetchone()
        if not row or row[0]!=cash["client"] or (cash["account_id"] and cash["account_id"]!=row[1]):
            raise ValueError("垫款与客户或广告账户不匹配")
        ads.repay(db,dict(ref=posting,advance_ref=target,date=day,amount=amount),internal=True)
    else:
        if not db.execute("SELECT 1 FROM ad_accounts WHERE account_id=? AND client=?",(target,cash["client"])).fetchone() or (cash["account_id"] and cash["account_id"]!=target):
            raise ValueError("充值账户与预存用途不匹配")
    db.execute("INSERT INTO deposit_uses VALUES(?,?,?,?,?,?,?)",(ref,deposit,day,kind,target,amount,posting))
    return {"duplicate":False,"posting_ref":posting}


def ledger(db,day):
    cutoff=trade.date_value(day,"截至日期")
    entries=[dict(r) for r in db.execute("""SELECT d.*,d.amount-COALESCE(SUM(u.amount),0) AS remaining
        FROM customer_deposits d LEFT JOIN deposit_uses u ON d.ref=u.deposit_ref AND u.applied_on<=?
        WHERE d.received_on<=? GROUP BY d.ref ORDER BY d.received_on DESC,d.ref""",(cutoff,cutoff))]
    uses=[dict(r) for r in db.execute("SELECT * FROM deposit_uses WHERE applied_on<=? ORDER BY applied_on DESC,ref",(cutoff,))]
    return {"rows":entries,"applications":uses}
