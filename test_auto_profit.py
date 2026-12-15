"""Synthetic unit tests for 2026 automatic profit preview."""
from datetime import date, timedelta
import sqlite3
import unittest

import ads
import auto_profit
import qianchuan_import
import rebate_source as source
import reconciliation
import server
import test_rebate_source


DEMO_CLIENTS = [
    ("山野研究所", "A1", 1500, 2000, 25),
    ("禾木生活", "A2", 800, 400, 180),
    ("有间好物", "A3", 1200, 900, 40),
]


def _new_db(mode):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(server.AUTH_SCHEMA)
    ads.init(db)
    source.init(db)
    with db:
        db.execute("INSERT INTO erp_settings VALUES('mode',?)", (mode,))
    return db


def _fill(db, account_id, start_day, amounts):
    base = date.fromisoformat(start_day)
    with db:
        for i, amount in enumerate(amounts):
            if amount is not None:
                day = (base + timedelta(days=i)).isoformat()
                ads.spend_row(db, dict(account_id=account_id, date=day, spend=amount, eligible=0))


class DemoAutoProfitTests(unittest.TestCase):
    def setUp(self):
        self.db = _new_db("demo")
        self.addCleanup(self.db.close)
        with self.db:
            for client, aid, *_ in DEMO_CLIENTS:
                ads.account(self.db, dict(client=client, account_id=aid, wallet_id="W" + aid,
                                          product="巨量千川", start_date="2025-12-01"))

    def _snapshots(self):
        return self.db.execute("SELECT count(*) FROM ad_profit_snapshots").fetchone()[0]

    def test_demo_as_of_rollback_and_three_clients(self):
        _fill(self.db, "A1", "2026-11-28", [120000] * 7 + [132000] * 7)
        _fill(self.db, "A2", "2026-11-28", [100000] * 14)
        _fill(self.db, "A3", "2026-11-28", [100000] * 14)
        for client, _, q_bps, f_bps, c_bps in DEMO_CLIENTS:
            res = auto_profit.preview(self.db, dict(
                algorithm="auto_2026", as_of="2026-12-15", client=client,
                product="巨量千川", account_id="",
            ), demo=True, role="finance")
            self.assertEqual(res["algorithm"], "auto_2026")
            self.assertTrue(res["demo"])
            self.assertIsNone(res["version"])
            self.assertEqual((res["inputs"]["ref_start"], res["inputs"]["ref_end"],
                              res["inputs"]["start"], res["inputs"]["end"]),
                             ("2026-11-28", "2026-12-04", "2026-12-05", "2026-12-11"))
            self.assertEqual((res["inputs"]["quality_bps"], res["inputs"]["first_bps"],
                              res["inputs"]["customer_bps"]), (q_bps, f_bps, c_bps))
            self.assertTrue(res["material_source"] and res["customer_source"])
            self.assertIsInstance(res["issues"], list)
        self.assertEqual(self._snapshots(), 0)

    def test_inputs_cannot_override_rates_or_environment(self):
        _fill(self.db, "A1", "2026-11-28", [120000] * 14)
        data = dict(algorithm="auto_2026", as_of="2026-12-11", client="山野研究所")
        for key in ("quality_bps", "first_bps", "material_rows", "rebate_batch", "demo",
                    "target_bps", "version", "customer_bps", "customer_amount", "role"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                auto_profit.preview(self.db, dict(data, **{key: 0}), demo=True, role="viewer")
        with self.assertRaises(ValueError):
            auto_profit.preview(self.db, data, demo=False, role="finance")
        with self.assertRaises(ValueError):
            auto_profit.preview(self.db, data, demo=True, role="customer")

    def test_explicit_10pct_growth(self):
        _fill(self.db, "A1", "2026-11-28", [120000] * 7 + [132000] * 7)
        res = auto_profit.preview(self.db, dict(
            algorithm="auto_2026", as_of="2026-12-15", client="山野研究所",
            product="巨量千川", account_id="A1",
            ref_start="2026-11-28", ref_end="2026-12-04",
            start="2026-12-05", end="2026-12-11",
        ), demo=True, role="finance")
        self.assertIsNone(res["version"])
        self.assertEqual((res["inputs"]["quality_bps"], res["inputs"]["first_bps"],
                          res["inputs"]["customer_bps"]), (1500, 2000, 25))
        self.assertEqual(res["reference"], {"accounts": 1, "spend": 840000, "days": 7, "average": 120000, "missing": 0})
        self.assertEqual(res["period"], {"accounts": 1, "spend": 924000, "days": 7, "average": 132000, "missing": 0})
        self.assertAlmostEqual(res["growth_pct"], 10.0, places=2)
        self.assertAlmostEqual(res["growth_rate_pct"], 2 / 3, places=2)
        self.assertEqual(res["growth"], 6160)
        self.assertEqual(res["customer"], 2310)
        self.assertEqual(res["total"], res["material"] + res["growth"] + res["increment"])
        self.assertEqual(res["known_platform_cents"], res["total"])
        self.assertEqual(res["profit"], res["total"] - res["customer"])
        self.assertEqual(self._snapshots(), 0)
        no_roll = auto_profit.preview(self.db, dict(
            algorithm="auto_2026", as_of="2026-12-15", client="山野研究所",
            product="巨量千川", account_id="",
            ref_start="2026-12-02", ref_end="2026-12-08",
            start="2026-12-09", end="2026-12-15",
        ), demo=True, role="finance")
        self.assertEqual(no_roll["inputs"]["end"], "2026-12-15")
        self.assertEqual(no_roll["period"]["missing"], 4)
        self.assertIsNone(no_roll["profit"])

    def test_missing_true_zero_scope_and_unauthorized(self):
        _fill(self.db, "A1", "2026-11-28", [100000] * 7 + [100000] * 6 + [None])
        miss = auto_profit.preview(self.db, dict(
            algorithm="auto_2026", as_of="2026-12-11", client="山野研究所",
            product="巨量千川", account_id="A1",
            ref_start="2026-11-28", ref_end="2026-12-04",
            start="2026-12-05", end="2026-12-11",
        ), demo=True, role="finance")
        self.assertEqual(miss["period"]["spend"], 600000)
        self.assertEqual(miss["period"]["missing"], 1)
        self.assertIsNone(miss["profit"])
        self.assertIsNone(miss["known_platform_cents"])
        self.assertTrue(miss["issues"])

        _fill(self.db, "A2", "2026-11-28", [0] * 7 + [100000] * 7)
        zero = auto_profit.preview(self.db, dict(
            algorithm="auto_2026", as_of="2026-12-11", client="禾木生活",
            product="巨量千川", account_id="A2",
            ref_start="2026-11-28", ref_end="2026-12-04",
            start="2026-12-05", end="2026-12-11",
        ), demo=True, role="finance")
        self.assertEqual(zero["reference"], {"accounts": 1, "spend": 0, "days": 7, "average": 0, "missing": 0})
        self.assertTrue(zero["policy_pending"])
        self.assertIsNone(zero["profit"])
        self.assertEqual([case["profit"] for case in zero["scenarios"]], [-3780, 1120])

        _fill(self.db, "A3", "2025-12-25", [100000] * 14)
        cross = auto_profit.preview(self.db, dict(
            algorithm="auto_2026", as_of="2026-01-07", client="有间好物",
            product="巨量千川", account_id="A3",
            ref_start="2025-12-25", ref_end="2025-12-31",
            start="2026-01-01", end="2026-01-07",
        ), demo=True, role="finance")
        self.assertEqual(cross["inputs"]["start"], "2026-01-01")
        self.assertIsNotNone(cross["profit"])

        for bad_start, bad_end in [("2025-12-29", "2026-01-04"), ("2027-01-01", "2027-01-07")]:
            try:
                out = auto_profit.preview(self.db, dict(
                    algorithm="auto_2026", as_of=bad_end, client="有间好物",
                    product="巨量千川", account_id="A3",
                    ref_start="2025-12-22", ref_end="2025-12-28",
                    start=bad_start, end=bad_end,
                ), demo=True, role="finance")
            except ValueError:
                pass
            else:
                self.assertIsNone(out["profit"])
                self.assertTrue(out["issues"])

        with self.assertRaises((ValueError, PermissionError)):
            auto_profit.preview(self.db, dict(
                algorithm="auto_2026", as_of="2026-12-11", client="山野研究所",
                product="巨量千川", account_id="A2",
            ), demo=True, role="finance")


class ProductionAutoProfitTests(unittest.TestCase):
    def test_agent_partial_rewards_and_discount_are_not_profit(self):
        db = _new_db("production")
        self.addCleanup(db.close)
        with db:
            ads.account(db, dict(client="甲", account_id="111", wallet_id="111",
                                 product="巨量千川", start_date="2026-01-01"))
        _fill(db, "111", "2026-01-01", [1000000,1100000,500000,0,100000000])
        def calc(day):
            start = f"2026-01-{day:02d}"
            ref = f"2026-01-{day-1:02d}"
            row = auto_profit.preview(db, dict(algorithm="auto_2026", client="甲",
                product="巨量千川", account_id="111", ref_start=ref, ref_end=ref, start=start, end=start),
                demo=False, role="viewer", observation_only=True)
            for k in ("material","customer","total","profit","version"):
                self.assertIsNone(row[k])
            return row
        up = calc(2)
        self.assertEqual((up["growth"],up["increment"],up["known_platform_cents"]),(7333,1500,8833))
        self.assertEqual(calc(3)["known_platform_cents"],0)
        pending = calc(5)
        self.assertIsNone(pending["known_platform_cents"])
        self.assertEqual(pending["known_scenarios"], [
            {"growth":0,"known_platform_cents":1050000},
            {"growth":1000000,"known_platform_cents":1750000}])
        self.assertIsNone(calc(6)["known_platform_cents"])

    def test_production_pending_without_sources(self):
        db = _new_db("production")
        self.addCleanup(db.close)
        with db:
            ads.account(db, dict(client="甲", account_id="111", wallet_id="111",
                                 product="巨量千川", start_date="2026-01-01"))
        _fill(db, "111", "2026-01-01", [2000, 2000])
        res = auto_profit.preview(db, dict(
            algorithm="auto_2026", as_of="2026-01-02", client="甲",
            product="巨量千川", account_id="111",
            ref_start="2026-01-01", ref_end="2026-01-01",
            start="2026-01-02", end="2026-01-02",
        ), demo=False, role="finance")
        self.assertFalse(res["demo"])
        self.assertIsNone(res["version"])
        self.assertIsNone(res["material"])
        self.assertIsNone(res["customer"])
        self.assertIsNone(res["total"])
        self.assertIsNone(res["profit"])
        self.assertTrue(res["issues"])

    def test_production_single_policy_and_batch_finance_vs_viewer(self):
        src = test_rebate_source.RebateSourceTests()
        src.setUp()
        self.addCleanup(src.doCleanups)
        src.run_job()
        prod = src.db.execute("SELECT product FROM ad_accounts WHERE account_id='111'").fetchone()[0] or "*"
        with src.db:
            ads.add_policy(src.db, dict(
                policy_id="P-2026-1", client="甲", name="甲固定合同", product=prod,
                start_date="2026-01-01", end_date="2026-12-31", mode="flat",
                tiers=[{"min": 0, "bps": 100}], layer="customer", basis="spend",
                reference="合同第 3 版",
            ))
        payload = dict(
            algorithm="auto_2026", as_of="2026-01-03", client="甲",
            product=prod, account_id="111",
            ref_start="2026-01-01", ref_end="2026-01-01",
            start="2026-01-02", end="2026-01-02",
        )
        fin = auto_profit.preview(src.db, payload, demo=False, role="finance")
        self.assertEqual((fin["material"], fin["growth"], fin["increment"],
                          fin["customer"], fin["total"], fin["profit"]), (50, 0, 0, 20, 50, 30))
        self.assertEqual(fin["inputs"]["customer_bps"], 100)
        self.assertEqual(fin["unresolved"], 0)
        self.assertFalse(fin["demo"])
        self.assertIsNone(fin["version"])
        self.assertTrue(fin["material_source"] and fin["customer_source"])
        self.assertEqual(src.db.execute("SELECT count(*) FROM ad_profit_snapshots").fetchone()[0], 0)

        view = auto_profit.preview(src.db, payload, demo=False, role="viewer")
        self.assertIsNone(view["version"])
        self.assertIsNone(view["material"])
        # The ordinary policy register is visible to this role. Official materials are not.
        self.assertEqual(view["customer"], 20)
        self.assertIsNone(view["total"])
        self.assertIsNone(view["profit"])
        self.assertTrue(view["issues"])
        self.assertNotIn("material_summary", view)
        self.assertNotIn("rebate_source", view)
        self.assertNotIn("合同第 3 版", str(fin))

        reconciliation.init(src.db)
        qianchuan_import.apply_daily(src.db, [dict(advertiser_id="111", day="2026-01-02", cost_cents=2001)])
        pending = auto_profit.preview(src.db, payload, demo=False, role="finance")
        self.assertEqual(pending["unresolved"], 1)
        self.assertIsNone(pending["profit"])
        self.assertIsNone(pending["total"])
        self.assertTrue(any("复核" in issue for issue in pending["issues"]))

    def test_partial_contract_and_duplicate_sources_stay_pending(self):
        src = test_rebate_source.RebateSourceTests()
        src.setUp()
        self.addCleanup(src.doCleanups)
        src.run_job()
        payload = dict(algorithm="auto_2026", client="甲", product="巨量千川", account_id="111",
                       ref_start="2026-01-01", ref_end="2026-01-01", start="2026-01-02", end="2026-01-02")
        with src.db:
            ads.add_policy(src.db, dict(policy_id="P", client="甲", name="阶梯合同", product="*",
                start_date="2026-01-01", end_date="2026-12-31", mode="flat", basis="spend",
                reference="测试", tiers=[{"min": 0, "bps": 10}, {"min": 1000, "bps": 50}]))
        one = auto_profit.preview(src.db, payload, demo=False, role="finance")
        self.assertEqual((one["material"], one["total"]), (50, 50))
        self.assertIsNone(one["customer"])
        self.assertIsNone(one["profit"])
        src.run_job(task_id="other")
        ambiguous = auto_profit.preview(src.db, payload, demo=False, role="finance")
        self.assertIsNone(ambiguous["material"])
        self.assertIsNone(ambiguous["profit"])
        self.assertTrue(any("多个" in issue for issue in ambiguous["issues"]))


if __name__ == "__main__":
    unittest.main()
