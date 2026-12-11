import sqlite3
import unittest
from datetime import date, timedelta
from ads import api, init, seed

class AdvertisingTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.db.row_factory=sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        init(self.db)
        self.add_account("A","甲","W1","2026-05-01")

    def tearDown(self):
        self.db.close()

    def post(self,path,**data):
        with self.db:
            return api(self.db,"POST",path,data,{})

    def get(self,path,day="2026-05-07",**args):
        return api(self.db,"GET",path,{},dict(date=day,**args))

    def add_account(self,key,client,wallet,day):
        self.post("/accounts",account_id=key,client=client,wallet_id=wallet,start_date=day)

    def spend(self,key,day,amount,eligible=None):
        payload=dict(account_id=key,date=day,spend=amount)
        if eligible is not None: payload["eligible"]=eligible
        self.post("/spend",**payload)

    def fill(self,key,amount,n=7,eligible=None):
        for i in range(n):
            self.spend(key,(date(2026,5,1)+timedelta(days=i)).isoformat(),amount,eligible)

    def test_complete_report_updates_and_revision(self):
        self.fill("A",10000)
        self.spend("A","2026-05-07",0)
        self.spend("A","2026-05-07",0)
        self.post("/wallets",wallet_id="W1",date="2026-05-07",balance=20000)
        self.post("/wallets",wallet_id="W1",date="2026-05-08",balance=920000)
        row=self.get("/report")["clients"][0]
        self.assertEqual((row["spend"],row["month_spend"],row["average"],row["days_left"]),
                         (0,60000,8571,2.3))
        self.assertEqual((row["balance_date"],row["balance"],row["status"]),("2026-05-07",20000,"余额预警"))
        self.assertEqual(self.get("/report",balance_date="2026-05-08")["totals"]["balance"],920000)

    def test_shared_wallet_deduplicated(self):
        self.add_account("A2","甲","W1","2026-05-01")
        self.fill("A",100)
        self.fill("A2",200)
        self.post("/wallets",wallet_id="W1",date="2026-05-07",balance=123456)
        rpt=self.get("/report")
        self.assertEqual((rpt["totals"]["spend"],rpt["totals"]["balance"],rpt["clients"][0]["balance"]),(300,123456,123456))
        self.add_account("B","乙","W1","2026-05-07")
        rpt=self.get("/report")
        self.assertIsNone(rpt["totals"]["spend"])
        self.assertEqual(rpt["totals"]["balance"],123456)
        self.assertTrue(all(c["balance"] is None for c in rpt["clients"]))
        self.assertEqual(rpt["wallets"][0]["clients"],sorted(["甲","乙"]))

    def test_missing_zero_and_snapshot_dates(self):
        self.fill("A",0,6)
        self.post("/wallets",wallet_id="W1",date="2026-05-06",balance=1000000)
        c=self.get("/report")["clients"][0]
        self.assertIsNone(c["average"])
        self.assertIsNone(c["month_spend"])
        self.assertIsNone(c["spend"])
        self.assertEqual((c["status"],c["missing_month_days"]),("余额待更新",1))
        self.spend("A","2026-05-07",0)
        self.post("/wallets",wallet_id="W1",date="2026-05-07",balance=1000000)
        c=self.get("/report")["clients"][0]
        self.assertEqual((c["average"],c["days_left"],c["status"]),(0,None,"暂无消耗"))

    def test_older_capture_never_overwrites_newer_wallet(self):
        values = dict(wallet_id="W1",date="2026-05-07",balance=6000)
        self.post("/wallets",**values,observed_at="2026-05-07T12:05:00+08:00")
        old = self.post("/wallets",**dict(values,balance=100),observed_at="2026-05-07T03:00:00+00:00")
        self.assertTrue(old["stale"])
        self.assertTrue(self.post("/wallets",**dict(values,balance=110))["stale"])
        with self.assertRaises(ValueError):
            self.post("/wallets",**values,observed_at="2026-05-08T00:00:00+08:00")
        row = self.get("/report")["wallets"][0]
        self.assertEqual(row["balance"],6000)
        self.assertEqual(row["observed_at"],"2026-05-07T12:05:00.000000+08:00")

    def test_new_account_does_not_fabricate_days(self):
        self.add_account("B","乙","W2","2026-05-07")
        self.spend("B","2026-05-07",123)
        c=next(c for c in self.get("/report")["clients"] if c["client"]=="乙")
        self.assertEqual((c["average"], c["avg_days"]), (123, 1))
        self.assertEqual((c["month_spend"],c["missing_month_days"]),(123,0))

    def test_short_history_and_stale_zero_balance_raise_warnings(self):
        self.fill("A",500000,3)
        self.post("/wallets",wallet_id="W1",date="2026-05-03",balance=150000)
        row=self.get("/report","2026-05-03")["clients"][0]
        self.assertEqual((row["avg_days"],row["average"],row["days_left"],row["status"]),
                         (3,500000,0.3,"余额预警"))
        self.post("/wallets",wallet_id="W1",date="2026-05-04",balance=0)
        stale=self.get("/report","2026-05-05")["clients"][0]
        self.assertEqual((stale["balance_fresh"],stale["average"],stale["status"]),(False,None,"余额预警"))

    def test_invalid_dates_amounts_ownership(self):
        for bad in ["2026-02-31","2026-2-3",None]:
            with self.assertRaises(ValueError): self.get("/report",bad)
        for cost in [-1,1.1,True,"5"]:
            with self.assertRaises(ValueError): self.spend("A","2026-05-01",cost)
        with self.assertRaises(ValueError): self.spend("A","2026-04-30",100)
        with self.assertRaises(ValueError): self.spend("A","2026-05-01",100,101)
        with self.assertRaises(ValueError): self.post("/wallets",wallet_id="missing",date="2026-05-01",balance=100)
        with self.assertRaises(ValueError): self.add_account("A","乙","W1","2026-05-01")
        self.assertIsNone(self.db.execute("SELECT 1 FROM ad_clients WHERE client='乙'").fetchone())

    def policy(self,key="P",mode="flat",**extra):
        data=dict(policy_id=key,client="甲",name="测试",product="*",start_date="2026-05-01",
                  end_date="2026-05-31",mode=mode,tiers=[{"min":0,"bps":200},{"min":30000,"bps":500}])
        self.post("/policies",**dict(data,**extra))

    def test_flat_tier_qualified_threshold_and_actual(self):
        self.policy()
        self.fill("A",10000,3,eligible=10000)
        res=self.get("/rebates","2026-05-03")["rows"][0]
        self.assertEqual((res["base"],res["estimated"]),(30000,1500))
        self.post("/confirmations",policy_id="P",month="2026-05",amount=1300)
        self.fill("A",10000,31,eligible=10000)
        row=self.get("/rebates","2026-05-31")["rows"][0]
        self.assertEqual(row["difference"],1300-15500)
        with self.assertRaises(ValueError): self.policy(key="P2")
        with self.assertRaises(ValueError): self.post("/confirmations",policy_id="P",month="2026-06",amount=0)

    def test_progressive_and_missing_rows(self):
        self.policy(mode="progressive")
        self.fill("A",20000,4,eligible=10000)
        row=self.get("/rebates","2026-05-04")["rows"][0]
        self.assertEqual((row["base"],row["estimated"]),(40000,1100))
        row=self.get("/rebates","2026-05-05")["rows"][0]
        self.assertEqual((row["base"],row["estimated"],row["missing"],row["lower_bound_estimated"]),(40000,None,1,1100))

    def test_rebate_round_half_up_and_month_reset(self):
        self.policy(start_date="2026-05-31",end_date="2026-06-30",tiers=[{"min":0,"bps":5000}])
        self.spend("A","2026-05-31",9999)
        self.spend("A","2026-06-01",1)
        self.assertEqual(self.get("/rebates","2026-06-01")["rows"][0]["estimated"],1)

    def test_partial_repayment_and_historical_aging(self):
        data=dict(ref="A01",client="甲",date="2026-05-01",due="2026-05-03",amount=100000)
        self.post("/advances",**data)
        self.assertTrue(self.post("/advances",**data)["duplicate"])
        p=dict(ref="R01",advance_ref="A01",date="2026-05-04",amount=40000)
        self.post("/repayments",**p)
        self.assertTrue(self.post("/repayments",**p)["duplicate"])
        row=self.get("/advances","2026-05-03")["rows"][0]
        self.assertEqual((row["paid"],row["remaining"],row["overdue"]),(0,100000,0))
        row=self.get("/advances")["rows"][0]
        self.assertEqual((row["paid"],row["remaining"],row["overdue"]),(40000,60000,4))
        with self.assertRaises(ValueError): self.post("/repayments",**dict(p,ref="R02",amount=60001))
        with self.assertRaises(ValueError): self.post("/repayments",**dict(p,amount=39999))
        self.post("/repayments",**dict(p,ref="R02",amount=60000,date="2026-05-07"))
        row=self.get("/advances")["rows"][0]
        self.assertEqual((row["remaining"],row["overdue"],len(row["payments"])),(0,0,2))

    def test_advance_owner_survives_upgrade_and_replay(self):
        self.db.execute("DROP TABLE ad_advances")
        self.db.execute("""CREATE TABLE ad_advances (
            ref TEXT PRIMARY KEY, client TEXT NOT NULL, date TEXT NOT NULL,
            due TEXT NOT NULL, amount INTEGER NOT NULL)""")
        data = dict(ref="A02", client="甲", date="2026-05-01", due="2026-05-03", amount=900)
        self.db.execute("INSERT INTO ad_advances VALUES (:ref,:client,:date,:due,:amount)", data)
        init(self.db)
        init(self.db)
        self.assertTrue(self.post("/advances", **data)["duplicate"])
        self.assertIsNone(self.get("/advances")["rows"][0]["owner"])
        new = dict(data, ref="A03", owner=" 陈敏 ")
        self.post("/advances", **new)
        self.assertTrue(self.post("/advances", **new)["duplicate"])
        with self.assertRaises(ValueError):
            self.post("/advances", **dict(new, owner="林彦"))
        row = next(r for r in self.get("/advances")["rows"] if r["ref"] == "A03")
        self.assertEqual((row["owner"], row["remaining"]), ("陈敏", 900))

    def test_seed_repeatable(self):
        self.db.execute("DELETE FROM ad_accounts")
        seed(self.db)
        before=self.db.execute("SELECT count(*) FROM ad_spend").fetchone()[0]
        seed(self.db)
        self.assertEqual(before,self.db.execute("SELECT count(*) FROM ad_spend").fetchone()[0])
        self.assertGreater(before,20)
        overview=api(self.db,"GET","/overview",{},{})
        self.assertGreater(overview["spend"],0)
        self.assertEqual(len(overview["trend"]),7)

if __name__=="__main__":
    unittest.main()
