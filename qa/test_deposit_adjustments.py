"""Cash balance regressions on isolated, dated transactions."""
import unittest

import prepayments
import sqlite3


class DepositHistory(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        self.db.execute("CREATE TABLE ad_accounts(account_id TEXT PRIMARY KEY,client TEXT)")
        self.db.execute("INSERT INTO ad_accounts VALUES('A','客户')")
        prepayments.init(self.db)
        self.db.execute("INSERT INTO customer_deposits VALUES('D','客户','2026-01-01',100,NULL)")
        self.allocation=dict(ref="U",deposit_ref="D",applied_on="2026-01-02",target_type="ad_funding",target="A",amount=100)
        self.reverse=dict(kind="reverse",ref="R",deposit_ref="D",use_ref="U",reason="错配",day="2026-01-05",_actor="会计")

    def balance(self,day):
        return prepayments.ledger(self.db,day)["rows"][0]["remaining"]

    def test_backdating_cannot_spend_later_reversal(self):
        prepayments.apply(self.db,self.allocation)
        prepayments.adjust(self.db,self.reverse)
        self.assertEqual([self.balance("2026-01-04"),self.balance("2026-01-05")],[0,100])
        for day in ["2026-01-01","2026-01-03"]:
            with self.assertRaisesRegex(ValueError,"余额不足"):
                prepayments.apply(self.db,dict(self.allocation,ref="NEW",applied_on=day))
        prepayments.apply(self.db,dict(self.allocation,ref="NEW",applied_on="2026-01-05"))
        self.assertEqual(self.balance("2026-01-05"),0)

    def test_early_reversal_and_conflicting_replay(self):
        prepayments.apply(self.db,self.allocation)
        with self.assertRaisesRegex(ValueError,"早于"):
            prepayments.adjust(self.db,dict(self.reverse,day="2026-01-01"))
        prepayments.adjust(self.db,self.reverse)
        with self.assertRaisesRegex(ValueError,"冲突"):
            prepayments.adjust(self.db,dict(self.reverse,reason="不同原因"))
        self.assertEqual(len(prepayments.ledger(self.db,"2026-01-05")["adjustments"]),1)
