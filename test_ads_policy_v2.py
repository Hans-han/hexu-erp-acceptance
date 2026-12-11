import sqlite3
import unittest

import ads


class AdTermsTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        ads.init(self.db)
        self.account("A", "甲")

    def tearDown(self):
        self.db.close()

    def post(self, endpoint, **data):
        with self.db:
            return ads.api(self.db, "POST", endpoint, data, {})

    def get(self, endpoint, day, **query):
        return ads.api(self.db, "GET", endpoint, {}, dict(query, date=day))

    def account(self, key, client, start="2026-03-30"):
        self.post("/accounts", account_id=key, client=client, wallet_id="W", start_date=start)

    def spend(self, day, amount, eligible, account="A"):
        self.post("/spend", account_id=account, date=day, spend=amount, eligible=eligible)

    def policy(self, key, **changes):
        values = dict(policy_id=key, client="甲", name="条款一", product="*",
                      start_date="2026-03-30", end_date="2026-05-31",
                      mode="flat", tiers=[{"min": 0, "bps": 1000}])
        return self.post("/policies", **dict(values, **changes))

    def test_quarterly_cap_reset_and_settlement(self):
        config = {"cycle": "quarterly", "cap": 220,
                  "tiers": [{"min": 0, "bps": 500}, {"min": 2000, "bps": 1500}]}
        self.policy("Q", **config)
        self.assertTrue(self.policy("Q", **config)["duplicate"])
        with self.assertRaises(ValueError):
            self.policy("Q", **dict(config, cap=215))
        self.spend("2026-03-30", 1100, 1100)
        self.spend("2026-03-31", 1200, 1000)
        self.post("/confirmations", policy_id="Q", date="2026-03-31", period="2026-Q1", amount=225)
        row = self.get("/rebates", "2026-03-31")["rows"][0]
        self.assertEqual((row["period"], row["base"], row["gross"], row["estimated"], row["difference"]),
                         ("2026-Q1", 2100, 315, 220, 5))
        self.spend("2026-04-01", 1000, 900)
        next_quarter = self.get("/rebates", "2026-04-01")["rows"][0]
        self.assertEqual((next_quarter["period"], next_quarter["base"], next_quarter["estimated"],
                          next_quarter["actual"]), ("2026-Q2", 900, 45, None))
        incomplete = self.get("/rebates", "2026-04-02")["rows"][0]
        self.assertEqual((incomplete["missing"], incomplete["estimated"]), (1, None))
        with self.assertRaises(ValueError):
            self.post("/confirmations", policy_id="Q", date="2026-03-31", period="2026-Q2", amount=10)

    def test_contract_spend_basis_account_eligibility_and_layer(self):
        self.account("A2", "甲")
        self.account("B", "乙")
        self.spend("2026-03-30", 999, 100)
        self.spend("2026-03-30", 1000, 700, account="A2")
        self.policy("PLATFORM", cycle="contract", basis="spend", account_ids=["A"],
                    ratio_bps=5000, layer="agency", end_date="2026-03-30")
        self.policy("CLIENT")
        rows = self.get("/rebates", "2026-03-30")
        by_id = {r["policy_id"]:r for r in rows["rows"]}
        platform = by_id["PLATFORM"]
        self.assertEqual((platform["period"], platform["raw_base"], platform["base"], platform["estimated"]),
                         ("2026-03-30..2026-03-30", 999, 500, 50))
        self.assertEqual((by_id["CLIENT"]["raw_base"], by_id["CLIENT"]["estimated"]), (800, 80))
        self.assertEqual({(r["layer"],r["estimated"]) for r in rows["totals"]}, {("agency",50),("customer",80)})
        self.assertEqual(len(self.get("/rebates", "2026-03-31")["rows"]), 2)
        def contracts(day):
            return [r for r in self.get("/rebates",day)["rows"] if r["cycle"]=="contract"]
        self.assertEqual(contracts("2026-06-01")[0]["estimated"], 50)
        self.post("/confirmations", policy_id="PLATFORM", date=platform["period_end"], amount=49)
        self.assertEqual(contracts("2026-05-29")[0]["difference"], -1)
        self.assertEqual(contracts("2026-05-30"), [])
        with self.assertRaises(ValueError):
            self.policy("OTHER", layer="agency", account_ids=["B"])
        with self.assertRaises(ValueError):
            self.post("/confirmations", policy_id="PLATFORM", date="2026-04-01", amount=1)

    def test_components_stack_but_rivals_take_highest_capped_amount(self):
        self.spend("2026-03-30", 5000, 4000)
        self.policy("BASE", combination="stack", component="基础")
        rival = {"combination":"highest", "component":"专项"}
        self.policy("TIE-A", **rival)
        self.policy("TIE-B", **rival)
        self.policy("CAPPED", cap=5, tiers=[{"min":0,"bps":9000}], **rival)
        result = self.get("/rebates", "2026-03-30")
        rows = {r["policy_id"]:(r["estimated"],r["decision"]) for r in result["rows"]}
        self.assertEqual(rows, {"BASE":(400,"计入"),"TIE-A":(400,"同组取高"),"TIE-B":(0,"同组未选"),"CAPPED":(0,"同组未选")})
        self.assertEqual(result["totals"][0]["estimated"], 800)
        with self.assertRaises(ValueError): self.policy("SOLE")
        with self.assertRaises(ValueError): self.policy("REPEATED", combination="stack", component="基础")
        with self.assertRaises(ValueError): self.policy("BAD-CYCLE", cycle="quarterly", **rival)
        self.assertIsNone(self.get("/rebates","2026-03-31")["totals"][0]["estimated"])

    def test_sole_account_scopes_can_be_disjoint(self):
        self.account("A2","甲")
        self.policy("X", account_ids=["A"])
        self.policy("Y", account_ids=["A2"])
        with self.assertRaises(ValueError):
            self.policy("Z", account_ids=["A","A2"])

    def test_legacy_version_retained_and_period_cutover_guarded(self):
        with self.db:
            self.db.execute("""INSERT INTO ad_policies VALUES(?,?,?,?,?,?,?,?)""",
                            ("OLD","甲","*","旧条款","2026-03-30","2026-12-31","flat",'[{"min":0,"bps":200}]'))
        with self.assertRaises(ValueError): self.policy("NEW", previous_id="OLD", start_date="2026-04-02")
        self.policy("NEW", previous_id="OLD", start_date="2026-04-01", end_date="2026-12-31")
        self.spend("2026-03-30", 1000, 1000)
        self.spend("2026-03-31", 1000, 1000)
        self.spend("2026-04-01", 1000, 1000)
        march = self.get("/rebates","2026-03-31")["rows"]
        april = self.get("/rebates","2026-04-01")["rows"]
        self.assertEqual([(r["policy_id"],r["estimated"]) for r in march], [("OLD",40)])
        self.assertEqual([(r["policy_id"],r["estimated"]) for r in april], [("NEW",100)])
        versions = {r["policy_id"]:r for r in self.get("/policy-list","2026-04-01")["rows"]}
        self.assertEqual((versions["OLD"]["end_date"],versions["OLD"]["effective_end"]),("2026-12-31","2026-03-31"))
        self.assertEqual((versions["NEW"]["family_id"],versions["NEW"]["version_no"]),("OLD",2))
        with self.assertRaises(ValueError): self.policy("BRANCH",previous_id="OLD",start_date="2026-05-01")
        self.post("/confirmations", policy_id="NEW", month="2026-06", amount=80)
        with self.assertRaises(ValueError):
            self.policy("THIRD",previous_id="NEW",start_date="2026-05-01")

    def test_shared_wallet_confirmation_revision_and_warning(self):
        day = "2026-03-30"
        self.account("B","乙")
        self.account("A2","甲")
        for account in ["A","A2","B"]:
            self.spend(day,0,0,account=account)
        self.post("/wallets",wallet_id="W",date=day,balance=101)
        self.post("/limits",client="甲",low_balance=10,low_days=0)
        self.post("/limits",client="乙",low_balance=60,low_days=0)
        self.assertTrue(all(r["balance"] is None for r in self.get("/report",day)["clients"]))
        config = dict(wallet_id="W",effective_on=day,shares={"甲":5000,"乙":5000},reference="双方确认函")
        for bad in [{"甲":5000},{"甲":4000,"乙":5000},{"甲":5000,"丙":5000},{"甲":5000,"乙":"5000"}]:
            with self.assertRaises(ValueError): self.post("/allocations", **dict(config,shares=bad))
        self.assertEqual(self.post("/allocations", **config)["revision"],1)
        self.assertTrue(self.post("/allocations", **config)["duplicate"])
        rows = self.get("/report",day)
        self.assertEqual(rows["wallets"][0]["allocated"],{"乙":51,"甲":50})
        clients = {r["client"]:r for r in rows["clients"]}
        self.assertEqual((clients["乙"]["status"],clients["甲"]["status"]),("余额预警","暂无消耗"))
        self.assertEqual(sum(r["balance"] for r in clients.values()),rows["totals"]["balance"])
        amended = dict(config,shares={"甲":7000,"乙":3000},reference="补充确认")
        with self.assertRaises(ValueError): self.post("/allocations", **amended)
        self.post("/allocations", previous_revision=1, **amended)
        self.assertEqual(self.get("/report",day)["wallets"][0]["allocated"],{"甲":71,"乙":30})
        self.post("/allocations",**dict(config,effective_on="2026-03-31"))
        self.assertEqual(self.get("/report",day)["wallets"][0]["allocation"]["revision"],2)
        self.assertEqual(len(self.get("/allocation-history",day,wallet_id="W")["rows"]),3)
        self.account("C","丙","2026-04-01")
        future = self.get("/report","2026-04-01")
        self.assertFalse(future["wallets"][0]["allocation"]["valid"])
        self.assertTrue(all(r["balance"] is None for r in future["clients"]))
        self.assertEqual(future["totals"]["balance"],101)
        self.post("/allocations",**dict(config,effective_on="2026-04-01",shares={"甲":10000,"乙":0,"丙":0}))
        self.post("/wallets",wallet_id="W",date="2026-04-01",balance=0)
        self.assertEqual([r["balance"] for r in self.get("/report","2026-04-01")["clients"]],[0,0,0])


if __name__ == "__main__":
    unittest.main()
