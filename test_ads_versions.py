"""Policy cutovers, wallet statement dates, query bounds and optimistic write versions."""
from datetime import date
import sqlite3
import tempfile
import unittest
from pathlib import Path

import ads


class AdVersionTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=str(Path(folder.name)/"ads.sqlite")
        self.db=self.connect()
        ads.init(self.db)
        self.day="2026-02-01"
        self.key=dict(account_id="A",date=self.day)
        self.wallet=dict(wallet_id="W",date=self.day)
        with self.db:
            ads.account(self.db,dict(account_id="A",client="甲",wallet_id="W",start_date="2026-01-01"))

    def connect(self):
        db=sqlite3.connect(self.path)
        db.row_factory=sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        self.addCleanup(db.close)
        return db

    def version(self):
        return ads.record_version(self.db,"spend","A",self.day)

    def test_cas_and_aba_even_for_raw_sql(self):
        self.assertEqual(self.version(),0)
        with self.db:
            first=ads.spend_row(self.db,dict(self.key,spend=100,eligible=100,expected_version=0))
        self.assertEqual(first["version"],1)
        remote=self.connect()
        with remote:
            remote.execute("UPDATE ad_spend SET eligible=99")
            remote.execute("UPDATE ad_spend SET eligible=100")
        self.assertEqual(self.version(),3)
        for bad in (True,-1,None,1,0):
            with self.assertRaisesRegex(ValueError,"版本"), self.db:
                ads.spend_row(self.db,dict(self.key,spend=200,eligible=200,expected_version=bad))
        self.assertEqual(self.version(),3)
        with self.db:
            self.assertEqual(ads.spend_row(self.db,dict(self.key,spend=100,eligible=100,expected_version=3))["version"],3)
            self.assertEqual(ads.spend_row(self.db,dict(self.key,spend=200,eligible=200,expected_version=3))["version"],4)
        with remote:
            remote.execute("DELETE FROM ad_spend")
        self.assertEqual(self.version(),5)
        with self.assertRaises(ValueError), self.db:
            ads.spend_row(self.db,dict(self.key,spend=200,eligible=200,expected_version=0))
        with self.db:
            ads.spend_row(self.db,dict(self.key,spend=200,eligible=200,expected_version=5))
        self.assertEqual(self.version(),6)
        ads.init(self.db)
        self.assertEqual(self.version(),6)

    def test_legacy_migration_move_and_rollback(self):
        with self.db:
            for event in ("insert","update","move","delete"):
                self.db.execute(f"DROP TRIGGER ad_spend_v_{event}")
            self.db.execute("DROP TABLE ad_record_versions")
            self.db.execute("INSERT INTO ad_spend VALUES('A',?,100,100)",(self.day,))
        ads.init(self.db)
        self.assertEqual(self.version(),1)
        self.db.execute("UPDATE ad_spend SET date='2026-02-02'")
        self.assertEqual(self.version(),2)
        self.assertEqual(ads.record_version(self.db,"spend","A","2026-02-02"),1)
        self.db.rollback()
        self.assertEqual(self.version(),1)
        self.assertEqual(ads.record_version(self.db,"spend","A","2026-02-02"),0)

    def test_snapshot_version_tracks_selected_day_not_prior_balance(self):
        old=dict(self.wallet,balance=300,observed_at="2026-02-01T10:00:00+08:00")
        with self.db:
            self.assertEqual(ads.wallet_snapshot(self.db,dict(old,expected_version=0))["version"],1)
            self.assertEqual(ads.wallet_snapshot(self.db,dict(old,expected_version=1))["version"],1)
            later=dict(old,observed_at="2026-02-01T11:00:00+08:00")
            self.assertEqual(ads.wallet_snapshot(self.db,dict(later,expected_version=1))["version"],2)
        with self.assertRaisesRegex(ValueError,"版本"), self.db:
            ads.wallet_snapshot(self.db,dict(later,balance=900,expected_version=1))
        report=ads.report(self.db,date(2026,2,1),date(2026,2,2))
        self.assertEqual(report["wallets"][0]["version"],0)
        self.assertEqual(report["wallets"][0]["balance"],300)
        self.assertEqual(report["clients"][0]["balance_observed_at"],"2026-02-01T11:00:00.000000+08:00")
        self.assertEqual(report["accounts"][0]["version"],0)

    def test_new_policy_cannot_hide_existing_metric(self):
        terms=dict(client="甲",name="新客奖励",end_date="2026-12-31",mode="flat",
                   tiers=[dict(min=1,bps=100)],metric="新客数")
        with self.db:
            ads.spend_row(self.db,dict(self.key,spend=20000,eligible=20000))
            ads.add_policy(self.db,dict(terms,policy_id="P1",start_date="2026-01-01"))
            ads.confirm_rebate(self.db,dict(policy_id="P1",date=self.day,metric_value=5,metric_reference="日报"))
        with self.assertRaisesRegex(ValueError,"指标"), self.db:
            ads.add_policy(self.db,dict(terms,policy_id="P2",previous_id="P1",start_date=self.day))
        with self.db:
            ads.add_policy(self.db,dict(terms,policy_id="P2",previous_id="P1",start_date="2026-03-01"))
        row=ads.rebates(self.db,date(2026,2,1))["rows"][0]
        self.assertEqual((row["policy_id"],row["metric_value"],row["estimated"]),("P1",5,200))

    def test_sql_count_bounded_for_many_wallets_and_policies(self):
        with self.db:
            for i in range(320):
                client=f"C{i}"
                for j in (0,1):
                    account=f"A{i}-{j}"
                    ads.account(self.db,dict(account_id=account,client=client if j==0 else "甲",
                                             wallet_id=f"W{i}",start_date=self.day))
                    ads.spend_row(self.db,dict(account_id=account,date=self.day,spend=500,eligible=300))
                self.db.execute("INSERT INTO ad_policies VALUES(?,?,?,?,?,?,?,?)",
                                (f"P{i}",client,"*","返点",self.day,"2026-12-31","flat",'[{"min":0,"bps":100}]'))
        queries=[]
        self.db.set_trace_callback(queries.append)
        rows=ads.rebates(self.db,date(2026,2,1))["rows"]
        self.assertEqual([r["estimated"] for r in rows],[3]*320)
        self.assertLessEqual(len(queries),6)
        queries.clear()
        report=ads.report(self.db,date(2026,2,1),date(2026,2,1))
        self.assertEqual(len(report["wallets"]),321)
        self.assertLessEqual(len(queries),4)
