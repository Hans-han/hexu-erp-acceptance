"""Regression checks for spend/balance cutoffs, snapshot conflicts and agency terms."""
import sqlite3
import unittest

import ads


class AdReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        ads.init(self.db)
        self.account("A","甲","W1","2026-12-11")
        self.post("/spend",account_id="A",date="2026-12-11",spend=12000,eligible=10000)

    def post(self, path, **data):
        with self.db:
            return ads.api(self.db,"POST",path,data,{})

    def get(self, path, day="2026-12-11", **query):
        return ads.api(self.db,"GET",path,{},dict(query,date=day))

    def account(self, name, client, wallet, day):
        self.post("/accounts",account_id=name,client=client,wallet_id=wallet,start_date=day)

    def test_today_wallet_yesterday_spend(self):
        self.account("B","甲","W2","2026-12-12")
        self.account("C","乙","W3","2026-12-12")
        self.post("/limits",client="甲",low_balance=15000,low_days=0)
        for wallet,balance in (("W1",10000),("W2",20000),("W3",50000)):
            self.post("/wallets",wallet_id=wallet,date="2026-12-12",balance=balance)
        daily = self.get("/report",balance_date="2026-12-12")
        self.assertEqual(daily["totals"],dict(balance=80000,spend=12000,month_spend=12000))
        customers = {r["client"]:r for r in daily["clients"]}
        a,b = customers["甲"],customers["乙"]
        self.assertEqual((a["balance"],a["status"],a["average"]),(30000,"正常",12000))
        self.assertEqual((b["balance"],b["average"],b["avg_days"],b["days_left"]),(50000,None,0,None))
        self.assertEqual([r["account_id"] for r in daily["accounts"]],["A"])
        self.assertEqual(len(self.get("/report")["clients"]),1)

    def test_shared_wallet_new_owner_at_month_end(self):
        self.account("B","乙","W1","2027-01-01")
        self.post("/wallets",wallet_id="W1",date="2027-01-01",balance=555)
        self.post("/allocations",wallet_id="W1",effective_on="2027-01-01",shares={"甲":5000,"乙":5000},reference="合同")
        daily = self.get("/report","2026-12-31",balance_date="2027-01-01")
        self.assertEqual(sorted(c["balance"] for c in daily["clients"]),[277,278])
        self.assertIsNone(daily["totals"]["spend"])

    def test_conflicting_snapshot_at_same_instant(self):
        args = dict(wallet_id="W1",date="2026-12-11",balance=100,observed_at="2026-12-11T12:00:00+08:00")
        self.post("/wallets",**args)
        args["observed_at"]="2026-12-11T04:00:00Z"
        self.assertTrue(self.post("/wallets",**args)["duplicate"])
        with self.assertRaisesRegex(ValueError,"冲突"):
            self.post("/wallets",**dict(args,balance=500))
        self.assertEqual(self.get("/report")["totals"]["balance"],100)

    def policy(self, pid="P", **changes):
        values = dict(policy_id=pid,client="甲",name="平台返我方",layer="agency",
                      start_date="2026-12-11",end_date="2027-04-30",mode="flat",
                      tiers=[{"min":0,"bps":100},{"min":20000,"bps":500}])
        return self.post("/policies",**dict(values,**changes))

    def test_pool_combines_once_and_protects_secondary_client(self):
        self.account("B","乙","W2","2026-12-11")
        self.policy(pooled_clients=["乙","甲"])
        self.assertTrue(self.policy(pooled_clients=["甲","乙"])["duplicate"])
        self.assertIsNone(self.get("/rebates")["rows"][0]["estimated"])
        self.post("/spend",account_id="B",date="2026-12-11",spend=11000,eligible=10000)
        result = self.get("/rebates")
        self.assertEqual([(r["base"],r["estimated"]) for r in result["rows"]],[(20000,1000)])
        self.assertEqual([(r["client"],r["estimated"]) for r in result["totals"]],[("甲",1000)])
        with self.assertRaisesRegex(ValueError,"重叠"):
            self.policy("OTHER",client="乙")
        self.policy("C",client="乙",layer="customer")

    def test_nonmonetary_snapshot_is_as_of_selected_day(self):
        self.policy(metric="新客数",tiers=[{"min":10,"bps":200}])
        row = self.get("/rebates")["rows"][0]
        self.assertIsNone(row["estimated"])
        args = dict(policy_id="P",date="2026-12-11",metric_reference="日报",metric_value=10)
        self.post("/confirmations",**args)
        self.assertTrue(self.post("/confirmations",**args)["duplicate"])
        with self.assertRaisesRegex(ValueError,"冲突"):
            self.post("/confirmations",**dict(args,metric_value=9))
        self.assertEqual(self.get("/rebates")["rows"][0]["estimated"],200)
        self.post("/spend",account_id="A",date="2026-12-12",spend=2000,eligible=2000)
        self.assertIsNone(self.get("/rebates","2026-12-12")["rows"][0]["estimated"])
        self.post("/confirmations",**dict(args,metric_value=0,date="2026-12-12"))
        self.assertEqual(self.get("/rebates","2026-12-12")["rows"][0]["estimated"],0)
        self.assertEqual(self.get("/rebates")["rows"][0]["estimated"],200)

    def test_invalid_terms_rejected(self):
        for changes in (dict(metric="新客数",mode="progressive"),dict(pooled_clients=["甲","未知"]),
                        dict(pooled_clients=["甲"]),dict(pooled_clients="甲"),dict(metric=False)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.policy(**changes)
