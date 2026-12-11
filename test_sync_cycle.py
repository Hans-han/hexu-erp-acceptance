from datetime import datetime, timedelta
import fcntl
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import sync_cycle as sync


class SyncCycleTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.dbpath = Path(self.directory.name)/"erp.sqlite3"
        with sqlite3.connect(self.dbpath) as db:
            db.execute("CREATE TABLE erp_settings(key TEXT,value TEXT)")
            db.execute("INSERT INTO erp_settings VALUES('mode','production')")
        self.day=datetime(2026,5,10,8,0,tzinfo=sync.SHANGHAI)
        self.config={"enabled":True,"providers":{
            "jackyun":{"mapping":"/config/j.json","initial_start":"2026-05-10 00:00:00",
                       "max_windows":1,"window_hours":2,"overlap_minutes":5},
            "spend":{"revision_days":1,"max_days":2},
            "wallet":{"config":"/config/w.json","feed":"/exchange"}}}
        self.calls=[]
        self.env=patch.dict(os.environ,{"ERP_DEMO":"0"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def run_cycle(self,**kw):
        return sync.cycle(self.config,self.dbpath,self.day,kw.pop("run",self.record),**kw)

    def record(self,argv,timeout):
        self.calls.append(list(argv))
        self.assertTrue(all(isinstance(v,str) for v in argv))
        self.assertGreater(timeout,0)

    def value(self,provider):
        with sqlite3.connect(self.dbpath) as db:
            return sync.read_watermark(db,provider)

    def test_bounded_order_watermark_and_overlapping_retry(self):
        self.run_cycle(only="jackyun")
        self.assertEqual(self.value("jackyun"),"2026-05-10 02:00:00")
        self.assertIn("--apply",self.calls[-1])
        self.run_cycle(only="jackyun")
        self.assertEqual(self.calls[-1][-4:],["--start","2026-05-10 01:55:00","--end","2026-05-10 03:55:00"])
        before=self.value("jackyun")
        def fail(argv,timeout): raise ValueError("模拟授权失败")
        self.assertEqual(self.run_cycle(only="jackyun",run=fail)["jackyun"][0],"failed")
        self.assertEqual(self.value("jackyun"),before)
        self.run_cycle(only="jackyun",replay=["2026-04-01 01:00:00","2026-04-01 02:00:00"])
        self.assertEqual(self.value("jackyun"),before)

    def test_per_source_isolation_and_wallet_handoff(self):
        def partial(cmd,timeout):
            self.record(cmd,timeout)
            if "jackyun_sync.py" in cmd[1]:
                raise ValueError("模拟读取失败")
        result=self.run_cycle(run=partial)
        self.assertEqual([r[0] for r in result.values()],["failed","success","success"])
        self.assertEqual(self.value("spend"),"2026-05-09")
        spend=[cmd for cmd in self.calls if "oceanengine_sync" in cmd[1]]
        self.assertEqual([cmd[-2] for cmd in spend],["2026-05-08","2026-05-09"])
        self.assertTrue(all(cmd[-1]=="--apply" for cmd in spend))
        self.assertEqual(self.calls[-1][-4:],["--config","/config/w.json","--feed","/exchange"])

    def test_spend_backlog_uses_registered_days_without_advancing_over_failure(self):
        self.config["providers"]["spend"]={"initial_date":"2026-05-01","max_days":2}
        result=self.run_cycle(only="spend")
        self.assertIn("上限",result["spend"][1])
        self.assertEqual(self.value("spend"),"2026-05-02")
        def fail_on_fourth(cmd,timeout):
            if "2026-05-04" in cmd: raise ValueError("模拟第四日未返回")
        self.run_cycle(only="spend",run=fail_on_fourth)
        self.assertEqual(self.value("spend"),"2026-05-03")
        self.run_cycle(only="spend")
        self.assertEqual(self.value("spend"),"2026-05-05")

    def test_disjoint_locks_and_production_validation(self):
        with open(str(self.dbpath)+".sync-spend.lock","a") as lease:
            fcntl.flock(lease,fcntl.LOCK_EX|fcntl.LOCK_NB)
            result=self.run_cycle()
            self.assertEqual(result["spend"][0],"busy")
            self.assertEqual(result["wallet"][0],"success")
        with patch.dict(os.environ,{"ERP_DEMO":"1"}),self.assertRaises(ValueError):
            self.run_cycle()
        self.config["enabled"]=False
        with self.assertRaises(ValueError): self.run_cycle()
        self.config["enabled"]=True
        with sqlite3.connect(self.dbpath) as db:
            db.execute("UPDATE erp_settings SET value='demo'")
        with self.assertRaises(ValueError): self.run_cycle()

    def test_forbidden_replay_never_calls_adapter(self):
        with self.assertRaises(ValueError):
            self.run_cycle(only="spend",replay=["2026-01-01 00:00:00","2026-01-02 00:00:00"])
        result=self.run_cycle(only="jackyun",replay=["2026-05-01 00:00:00","2026-05-02 00:00:00"])
        self.assertEqual(result["jackyun"][0],"failed")
        self.assertFalse(self.calls)

    def test_four_extended_sources_keep_independent_cursors(self):
        self.config["providers"].update(
            supplier={**self.config["providers"]["jackyun"],"mapping":"/sync/originals.json"},
            stock={"config":"/sync/stock.json","cli":"/sync/bin/jky-cli"},
            qianchuan_spend={"config":"/sync/ads.json","max_days":3,"revision_days":2},
            account_balance={"config":"/sync/ads.json"})
        result=self.run_cycle()
        self.assertEqual(set(k for k,v in result.items() if v[0]=="success"),set(sync.PROVIDERS))
        base=[Path(cmd[1]).name for cmd in self.calls]
        self.assertIn("supplier_sync.py",base)
        self.assertIn("stock_sync.py",base)
        self.assertEqual(base.count("advertiser_sync.py"),4)
        self.assertEqual(self.value("supplier"),self.value("jackyun"))
        self.assertEqual(self.value("qianchuan_spend"),"2026-05-09")
        self.run_cycle(only="supplier")
        self.assertNotEqual(self.value("supplier"),self.value("jackyun"))


if __name__=="__main__":
    unittest.main()
