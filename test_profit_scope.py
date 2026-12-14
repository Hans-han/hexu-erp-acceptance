"""Account grouping, pending corrections and incentive snapshot validity."""
import sqlite3
import unittest
from unittest.mock import patch

import ad_profit
import ads
import qianchuan_import
import reconciliation


class ProfitScopeTests(unittest.TestCase):
    def setUp(self):
        db = self.db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        ads.init(db)
        self.params = dict(client="甲", ref_start="2026-01-01", ref_end="2026-01-01",
                           start="2026-01-03", end="2026-01-03", quality_bps=1000,
                           first_bps=1000, customer_bps=100)
        for key, client, product, base, actual in [
            ("1","甲","巨量千川",100000,110000), ("2","甲","巨量千川",100000,90000),
            ("3","甲","巨量广告",200000,300000), ("4","乙","巨量千川",100000,100000)
        ]:
            ads.account(db, dict(account_id=key, client=client, product=product,
                                 wallet_id=key, start_date="2026-01-01"))
            for day, yuan in [("2026-01-01",base), ("2026-01-03",actual)]:
                ads.spend_row(db,dict(account_id=key,date=day,spend=yuan*100,eligible=0))

    def estimate(self, **kw):
        return ad_profit.preview(self.db, {**self.params, **kw})

    def record(self, row):
        return ad_profit.save(self.db, dict(row["inputs"], version=row["version"], _actor="财务"))

    def history(self):
        return ad_profit.history(self.db, {"client":"甲"})["rows"]

    def test_product_and_group(self):
        self.assertEqual(self.estimate()["profit"],400000)
        self.assertEqual(self.estimate(product="巨量千川")["profit"],-100000)
        self.assertEqual(self.estimate(account_ids=["2","1"])["profit"],-100000)
        self.assertEqual(self.estimate(account_ids=["1","2"])["version"],
                         self.estimate(account_ids=["2","1"])["version"])
        self.assertEqual(self.estimate(product="巨量千川",account_ids=["1"])["profit"],33333)
        self.assertEqual(self.estimate(product="巨量千川",account_ids=["1"],target_bps=1000)["profit"],70000)
        for changes in (dict(account_ids=[]),dict(account_ids="1"),dict(account_ids=["1","1"]),
                        dict(account_ids=["1","4"]),dict(account_ids=["1"],account_id="1"),
                        dict(account_ids=["3"],product="巨量千川"),dict(product="不存在")):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                self.estimate(**changes)

    def test_pending_only_in_scope_and_disjoint_dates(self):
        reconciliation.init(self.db)
        self.record(self.estimate(account_id="1"))
        qianchuan_import.apply_daily(self.db, [
            dict(advertiser_id="1",day="2026-01-02",cost_cents=50),
            dict(advertiser_id="2",day="2026-01-03",cost_cents=50)])
        self.assertFalse(self.history()[0]["stale"])
        self.assertEqual(self.estimate(account_id="1")["unresolved"],0)
        self.assertEqual(self.estimate()["unresolved"],1)
        with self.assertRaisesRegex(ValueError,"千川"):
            self.record(self.estimate())
        qianchuan_import.apply_daily(self.db,[
            dict(advertiser_id="1",day="2026-01-01",cost_cents=50)])
        reconciliation.correct(self.db,dict(day="2026-01-01",advertiser_id="1",expected_version=0,
                                             cost_cents=10000000,reason="复核",_actor="甲"))
        row=self.estimate(account_id="1")
        self.assertTrue(row["complete"])
        self.assertEqual(row["unresolved"],1)
        self.assertTrue(self.history()[0]["stale"])
        with self.assertRaisesRegex(ValueError,"千川"):
            self.record(row)

    def test_overlap_and_revision_cycle(self):
        for key in ("1","2","3"):
            self.record(self.estimate(account_id=key))
        self.assertFalse(any(r["overlap"] for r in self.history()))
        self.assertTrue(self.record(self.estimate(account_ids=["1","2"]))["overlap"])
        self.assertEqual([r["overlap"] for r in self.history()],[True,False,True,True])
        for amount in (11000001,11000000):
            ads.spend_row(self.db,dict(account_id="1",date="2026-01-03",spend=amount,eligible=0))
        rows=self.history()
        self.assertEqual([r["stale"] for r in rows],[True,False,False,True])
        self.assertFalse(any(r["overlap"] for r in rows))

    def test_history_limit_does_not_hide_conflicts_and_old_snapshot_is_addressable(self):
        first = self.record(self.estimate(account_id="1"))
        for n in range(4, 24):
            day = f"2026-01-{n:02d}"
            ads.spend_row(self.db, dict(account_id="1", date=day, spend=100, eligible=0))
            self.record(self.estimate(account_id="1", start=day, end=day))
        last = self.record(self.estimate(account_id="1", customer_bps=200))
        self.assertTrue(last["overlap"])
        latest = self.history()
        self.assertEqual([r["id"] for r in latest], list(range(22, 2, -1)))
        self.assertEqual([r["id"] for r in latest if r["overlap"]], [last["id"]])
        old = ad_profit.history(self.db, dict(client="甲", snapshot=str(first["id"])))["rows"]
        self.assertEqual(old[:-1], latest)
        self.assertEqual(old[-1]["id"], first["id"])
        self.assertTrue(old[-1]["overlap"])
        self.assertEqual(ad_profit.history(self.db, dict(client="甲", snapshot=last["id"]))["rows"], latest)
        self.assertEqual(len(ad_profit.assessed_snapshots(self.db, client="甲")), 22)

    def test_history_snapshot_must_belong_to_client(self):
        other = self.record(self.estimate(client="乙", account_id="4"))
        self.record(self.estimate(account_id="1"))
        for target in (other["id"], "999", 0, "", "01", " 2", "-1", "2.0", None,
                       True, 2.0, [], str(2**63), "9"*10000):
            with self.subTest(target=str(target)[:30]), self.assertRaises(ValueError):
                ad_profit.history(self.db, dict(client="甲", snapshot=target))
        with self.assertRaisesRegex(ValueError, "分别查询"):
            ad_profit.history(self.db, dict(client="乙", snapshot=other["id"], material_version=other["version"]))

    def test_crossing_snapshot_overlaps_hidden_peer_until_peer_stale(self):
        for day in ("2026-01-02", "2026-01-04"):
            ads.spend_row(self.db, dict(account_id="1", date=day, spend=100, eligible=0))
        hidden = self.record(self.estimate(account_id="1"))
        crossing = self.record(self.estimate(account_id="1", ref_start="2026-01-02",
                                              ref_end="2026-01-02", end="2026-01-04"))
        other = self.record(self.estimate(client="乙", account_id="4"))
        day = "2026-01-04"
        result = ad_profit.assessed_snapshots(self.db, start=day, end=day)
        self.assertEqual([(r["id"], r["overlap"]) for r in result], [(crossing["id"], True)])
        self.assertEqual([r["id"] for r in ad_profit.assessed_snapshots(self.db, end="2026-01-03")],
                         [other["id"], crossing["id"], hidden["id"]])
        self.assertEqual(ad_profit.assessed_snapshots(self.db, client="乙", start=day), [])
        self.assertEqual(ad_profit.assessed_snapshots(self.db, end="2026-01-02"), [])
        with self.assertRaises(ValueError):
            ad_profit.assessed_snapshots(self.db, start=day, end="2026-01-03")
        ads.spend_row(self.db, dict(account_id="1", date="2026-01-01", spend=200, eligible=0))
        remaining = ad_profit.assessed_snapshots(self.db, client="甲", start=day)
        self.assertEqual([(r["stale"], r["overlap"]) for r in remaining], [(False, False)])

    def test_alternatives_share_pending_review_reads_and_ignore_gap(self):
        reconciliation.init(self.db)
        for rate in range(21):
            self.record(self.estimate(account_id="1", customer_bps=rate))
        qianchuan_import.apply_daily(self.db, [
            dict(advertiser_id=key, day=f"2026-01-0{n}", cost_cents=1)
            for key in ("1", "2") for n in (1, 2, 3)])
        with patch.object(reconciliation, "pending_review", wraps=reconciliation.pending_review) as reviews:
            rows = ad_profit.assessed_snapshots(self.db)
        self.assertEqual(len(rows), 21)
        self.assertLessEqual(reviews.call_count, 2)
        self.assertTrue(all(r["stale"] and not r["overlap"] and r["unresolved"] == 2 for r in rows))

    def test_materials_must_belong_to_selected_accounts(self):
        params = {k:v for k,v in self.params.items() if k not in {"quality_bps","first_bps"}}
        rows = [dict(day="2026-01-03",material_id="m",account_id=key,cost_cents=amount,
                     quality=True,first=False) for key,amount in [("1",11000000),("2",9000000)]]
        params.update(product="巨量千川",account_ids=["1","2"],material_rows=rows)
        self.assertEqual(ad_profit.preview(self.db,params)["material"],500000)
        rows[0]["account_id"]="3"
        with self.assertRaisesRegex(ValueError,"超出"):
            ad_profit.preview(self.db,params)

    def test_legacy_snapshots_do_not_block_or_overlap_prorated_v3(self):
        import json
        current = self.estimate(product="巨量千川", account_ids=["1"])
        for idx, rule in enumerate(("threshold_v2", "proportional_v1", None), 1):
            legacy = dict(current, growth=0, growth_rate_pct=0.0, met=False,
                          total=current["total"] - current["growth"],
                          profit=current["profit"] - current["growth"],
                          version=f"legacy-{idx}")
            if rule is None:
                legacy.pop("growth_rule", None)
            else:
                legacy["growth_rule"] = rule
            with self.db:
                self.db.execute(
                    "INSERT INTO ad_profit_snapshots(client,version,actor,created_at,result) VALUES(?,?,?,?,?)",
                    ("甲", legacy["version"], "历史财务", "2026-01-04 09:00:00",
                     json.dumps(legacy, ensure_ascii=False)))
        saved = self.record(current)
        rows = self.history()
        self.assertEqual(rows[0]["id"], saved["id"])
        self.assertFalse(rows[0]["stale"])
        self.assertFalse(rows[0]["overlap"])
        self.assertTrue(all(r["stale"] and not r["overlap"] for r in rows[1:]))
        self.assertEqual([r.get("growth_rule") for r in rows[1:]], [None, "proportional_v1", "threshold_v2"])
