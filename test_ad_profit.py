"""Ocean Engine incentive periods, profit arithmetic and frozen calculations."""
import json
import sqlite3
import unittest
from datetime import date, timedelta

import access
import ads


class IncentiveProfitTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        ads.init(self.db)
        self.account("A", "甲")
        self.params = dict(client="甲", account_id="", ref_start="2024-02-28",
                           ref_end="2024-02-29", start="2024-03-01", end="2024-03-03",
                           quality_bps=1000, first_bps=1000, target_bps=1500,
                           customer_bps=200)

    def post(self, path, **payload):
        with self.db:
            return ads.api(self.db, "POST", path, payload, {})

    def account(self, key, client, start="2024-01-01"):
        self.post("/accounts", account_id=key, client=client, wallet_id="W" + key,
                  start_date=start)

    def fill(self, amounts=(10000, 10000, 11500, 11500, 11500), key="A", start="2024-02-28"):
        for i, amount in enumerate(amounts):
            day = date.fromisoformat(start) + timedelta(days=i)
            # The agreed base is gross spend, independent of the legacy eligible column.
            self.post("/spend", account_id=key, date=day.isoformat(), spend=amount, eligible=0)

    def test_tag_evidence_replay_and_client_scope(self):
        self.fill()
        rows = [dict(day=f"2024-03-0{i}",account_id="A",material_id="1234567890123456789",
                     cost_cents=11500,quality=i==1,first=i!=2) for i in range(1,4)]
        params = {k:v for k,v in self.params.items() if k not in ("quality_bps","first_bps")}
        params.update(material_rows=rows)
        result = self.post("/profit-preview",**params)
        self.assertEqual(result["material"], 863)
        self.assertEqual(result["material_summary"]["overlap_cents"],11500)
        params.update(version=result["version"],_actor="财务")
        rows.append(rows[0])
        saved = self.post("/profits",**params)
        self.assertEqual(saved["material_summary"]["rows"],3)
        import ad_profit
        self.assertEqual(ad_profit.history(self.db,dict(client="甲",material_version=saved["version"]))["rows"],rows[:3])
        with self.assertRaises(ValueError):
            ad_profit.history(self.db,dict(client="乙",material_version=saved["version"]))
        rows[0]["material_id"]="different"
        with self.assertRaisesRegex(ValueError,"版本"):
            self.post("/profits",**params)
        rows[1]["cost_cents"]+=1
        rows[2]["cost_cents"]-=1
        with self.assertRaisesRegex(ValueError,"账本"):
            self.post("/profit-preview",**params)
        rows[1]["account_id"]="other"
        with self.assertRaisesRegex(ValueError,"超出"):
            self.post("/profit-preview",**params)
        with self.assertRaisesRegex(ValueError,"混用"):
            self.post("/profit-preview",**params,first_bps=0)

    def preview(self, **changes):
        return self.post("/profit-preview", **{**self.params, **changes})

    def save(self, result, **changes):
        return self.post("/profits", **{**result["inputs"], "version": result["version"],
                                         "_actor": "财务甲", **changes})

    def history(self, client="甲"):
        return ads.api(self.db, "GET", "/profits", {}, {"client": client})["rows"]

    def test_inclusive_leap_day_unequal_windows_exact_target_and_negative_profit(self):
        self.fill()
        result = self.preview()
        self.assertTrue(result["complete"])
        for key, expected in [("reference", (2, 20000, 10000)), ("period", (3, 34500, 11500))]:
            row = result[key]
            self.assertEqual((row["days"], row["spend"], row["average"]), expected)
        self.assertEqual(result["growth_rule"], "prorated_v3")
        self.assertEqual(result["growth_pct"], 15)
        self.assertEqual(result["growth_rate_pct"], 1.0)
        self.assertTrue(result["met"])
        self.assertEqual(result["material_pct"], 0.5)
        # Both 172.5 and 67.5 fen round up separately.
        self.assertEqual([result[k] for k in ("material", "growth", "increment", "total",
                                               "customer", "profit")],
                         [173, 345, 68, 586, 690, -104])

    def test_ten_percent_growth_prorated_until_target_met(self):
        self.fill([10000000, 10000000, 11000000, 11000000, 11000000])
        result = self.preview()
        self.assertEqual(result["growth_rule"], "prorated_v3")
        self.assertEqual(result["growth_pct"], 10)
        self.assertAlmostEqual(result["growth_rate_pct"], 2 / 3, places=12)
        self.assertFalse(result["met"])
        self.assertEqual(result["growth"], 220000)
        self.assertEqual(result["increment"], 45000)
        self.assertEqual(result["profit"], -230000)
        self.save(result)
        self.assertEqual(self.history()[0]["growth"], 220000)
        mid = self.preview(target_bps=1250)
        self.assertFalse(mid["met"])
        self.assertAlmostEqual(mid["growth_rate_pct"], 0.8, places=12)
        self.assertEqual(mid["growth"], 264000)
        met = self.preview(target_bps=1000)
        self.assertTrue(met["met"])
        self.assertEqual(met["growth_rate_pct"], 1.0)
        self.assertEqual(met["growth"], 330000)
        almost = self.preview(target_bps=1001)
        self.assertFalse(almost["met"])
        self.assertEqual(almost["growth"], 329670)

    def test_flat_spend_does_not_earn_growth(self):
        self.fill([10000] * 5)
        result = self.preview()
        self.assertFalse(result["met"])
        self.assertEqual((result["growth_pct"], result["growth_rate_pct"], result["growth"]), (0, 0, 0))

    def test_single_days_threshold_uses_unrounded_fraction_and_custom_target(self):
        self.fill([1000000, 1149999], start="2024-02-29")
        self.params.update(ref_start="2024-02-29", end="2024-03-01")
        result = self.preview()
        self.assertFalse(result["met"])
        self.assertAlmostEqual(result["growth_pct"], 14.9999)
        self.assertAlmostEqual(result["growth_rate_pct"], 149999 / 150000, places=12)
        self.assertEqual(result["growth"], 11500)
        self.assertEqual(result["increment"], 2250)
        met = self.preview(target_bps=1499)
        self.assertTrue(met["met"])
        self.assertEqual(met["growth_rate_pct"], 1.0)
        self.assertEqual(met["growth"], 11500)

    def test_increment_is_computed_before_rounding_daily_averages(self):
        self.fill([100, 100, 101, 116, 117])
        result = self.preview(ref_end="2024-03-01", start="2024-03-02")
        # (233 - 301 * 2/3) * 1.5% = 0.485 fen, premature rounding gives 0.51.
        self.assertEqual(result["increment"], 0)

    def test_fixed_customer_rebate_and_contraction(self):
        self.fill([20000, 20000, 10000, 10000, 10000])
        del self.params["customer_bps"]
        result = self.preview(customer_amount=123)
        self.assertEqual(result["growth_pct"], -50)
        self.assertEqual((result["growth"], result["increment"]), (0, 0))
        self.assertEqual((result["customer"], result["profit"]), (123, 27))

    def test_true_zero_reference_is_not_missing_or_infinite_growth(self):
        self.fill([0, 0, 10000, 10000, 10000])
        result = self.preview()
        self.assertTrue(result["complete"])
        self.assertTrue(result["policy_pending"])
        self.assertFalse(result["met"])
        self.assertIsNone(result["growth_pct"])
        self.assertIsNone(result["growth_rate_pct"])
        self.assertIsNone(result["growth"])
        self.assertIsNone(result["total"])
        self.assertIsNone(result["profit"])
        self.assertIsNone(result["version"])
        self.assertEqual((result["material"], result["increment"], result["customer"]), (150, 450, 600))
        self.assertEqual(result["scenarios"], [
            dict(growth=0, subtotal=600, total=420, profit=-180),
            dict(growth=300, subtotal=900, total=630, profit=30),
        ])
        for version in (None, "forged"):
            with self.assertRaisesRegex(ValueError, "参照期零消耗，政策待确认，仅可试算"):
                self.save(result, version=version)
        with self.assertRaisesRegex(ValueError, "参照期零消耗，政策待确认，仅可试算"):
            self.post("/profits", **result["inputs"], _actor="财务甲")

        self.fill([0, 0, 120, 0, 0])
        rounded = self.preview()
        self.assertEqual((rounded["material"], rounded["increment"], rounded["customer"]), (1, 2, 2))
        self.assertEqual(rounded["scenarios"], [
            dict(growth=0, subtotal=3, total=2, profit=0),
            dict(growth=1, subtotal=4, total=3, profit=1),
        ])

        legacy = {k: v for k, v in rounded.items() if k not in ("policy_pending", "scenarios")}
        legacy.update(growth=0, growth_rate_pct=0.0, total=3, profit=1, version="legacy-zero")
        with self.db:
            self.db.execute(
                "INSERT INTO ad_profit_snapshots(client,version,actor,created_at,result) VALUES(?,?,?,?,?)",
                ("甲", "legacy-zero", "旧操作", "2024-03-04 00:00:00", json.dumps(legacy)),
            )
        row = self.history()[0]
        self.assertTrue(row["stale"])
        self.assertTrue(row["policy_pending"])
        self.assertEqual((row["total"], row["profit"]), (3, 1))

    def test_missing_material_shares_cannot_be_saved_as_confirmed_zero(self):
        self.fill()
        confirmed = self.preview(quality_bps=0, first_bps=0)
        self.assertTrue(confirmed["complete"])
        self.assertEqual(confirmed["material"], 0)
        for key, label in (("quality_bps", "优质"), ("first_bps", "首发")):
            params = confirmed["inputs"].copy()
            del params[key]
            for change in ({}, {key: None}, {key: ""}):
                payload = {**params, **change}
                with self.subTest(key=key, change=change):
                    with self.assertRaisesRegex(ValueError, label):
                        self.post("/profit-preview", **payload)
                    with self.assertRaisesRegex(ValueError, label):
                        self.post("/profits", **payload, version=confirmed["version"], _actor="财务甲")
        self.assertEqual(self.history(), [])
        self.assertEqual(self.save(confirmed)["material"], 0)

    def test_missing_account_days_block_profit_and_save_until_backfilled(self):
        self.fill()
        self.account("B", "甲", "2024-03-02")
        result = self.preview()
        self.assertFalse(result["complete"])
        self.assertEqual(result["reference"]["missing"], 0)
        self.assertEqual(result["period"]["missing"], 2)
        self.assertIsNone(result["profit"])
        with self.assertRaises(ValueError):
            self.post("/profits", **self.params, version=result.get("version"), _actor="财务甲")
        self.assertTrue(self.preview(account_id="A")["complete"])
        self.fill([0, 100], "B", "2024-03-02")
        combined = self.preview()
        self.assertTrue(combined["complete"])
        self.assertEqual(combined["period"]["spend"], 34600)
        self.assertEqual(self.preview(account_id="A")["period"]["spend"], 34500)

    def test_disjoint_ranges_cross_year_ignore_gap_and_other_clients(self):
        self.account("B", "乙")
        self.fill([10000, 999999, 12000], start="2024-12-31")
        self.fill([20000, 20000, 20000], "B", "2024-12-31")
        self.params.update(ref_start="2024-12-31", ref_end="2024-12-31",
                           start="2025-01-02", end="2025-01-02")
        result = self.preview()
        self.assertTrue(result["complete"])
        self.assertEqual(result["period"]["spend"], 12000)
        self.assertEqual(result["reference"]["spend"], 10000)
        with self.assertRaises(ValueError):
            self.preview(account_id="B")

    def test_bad_ranges_invalid_rates_and_conflicting_customer_modes(self):
        self.fill()
        for change in [dict(start="2024-03-04"), dict(ref_start="2024-03-01"),
                       dict(ref_end="2024-03-01"), dict(ref_start="2024-03-04", ref_end="2024-03-05"),
                       dict(start="2024-02-30"), dict(quality_bps=-1), dict(first_bps=10001),
                       dict(target_bps=1501), dict(target_bps=0), dict(target_bps=-1), dict(customer_bps=True),
                       dict(quality_bps=1.5), dict(customer_amount=100), dict(account_id="不存在")]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.preview(**change)

    def test_save_is_idempotent_and_old_snapshot_survives_spend_revision(self):
        self.fill()
        preview = self.preview()
        self.assertEqual(self.history(), [])
        saved = self.save(preview)
        self.assertEqual(saved["actor"], "财务甲")
        self.assertTrue(saved["created_at"])
        self.assertEqual(self.save(preview)["id"], saved["id"])
        self.assertEqual(len(self.history()), 1)
        self.fill([15000], start="2024-03-03")
        with self.assertRaises(ValueError):
            self.save(preview)
        fresh = self.preview()
        self.assertNotEqual(fresh["version"], preview["version"])
        self.assertNotEqual(fresh["profit"], preview["profit"])
        new = self.save(fresh)
        self.assertEqual([r["id"] for r in self.history()], [new["id"], saved["id"]])
        self.assertEqual(self.history()[1]["profit"], preview["profit"])
        self.account("B", "乙")
        self.assertEqual(self.history("乙"), [])

    def test_changed_parameters_and_unversioned_requests_must_preview_again(self):
        self.fill()
        result = self.preview()
        with self.assertRaises(ValueError):
            self.save(result, customer_bps=500)
        with self.assertRaises(ValueError):
            self.post("/profits", **self.params, _actor="财务甲")
        self.assertEqual(self.history(), [])

    def test_preview_and_save_roles(self):
        for role in ("admin", "editor", "finance", "operations", "viewer", "customer"):
            with self.subTest(role=role):
                self.assertEqual(access.permits(role, "/api/ads/profit-preview", {}),
                                 role != "customer")
                self.assertEqual(access.permits(role, "/api/ads/profits", {}),
                                 role in ("finance", "admin", "editor"))

    def test_default_target_no_double_cap_and_each_ratio_is_independent(self):
        self.fill([100, 100, 150, 150, 150])
        del self.params["target_bps"]
        result = self.preview(quality_bps=10000, first_bps=10000, customer_bps=100)
        self.assertEqual(result["inputs"]["target_bps"], 1500)
        self.assertEqual(result["growth_pct"], 50)
        self.assertEqual(result["growth_rate_pct"], 1)
        self.assertTrue(result["met"])
        self.assertEqual(result["material_pct"], 5)
        self.assertEqual((result["material"], result["growth"], result["increment"],
                          result["customer"], result["profit"]), (23, 5, 2, 5, 25))

    def test_missing_reference_does_not_treat_absent_spend_as_zero(self):
        self.fill([0, 10000, 10000, 10000], start="2024-02-29")
        result = self.preview()
        self.assertFalse(result["complete"])
        self.assertEqual(result["reference"]["missing"], 1)
        self.assertIsNone(result["reference"]["average"])
        self.assertIsNone(result["profit"])

    def test_history_returns_latest_twenty_and_preserves_first_author(self):
        self.fill()
        for bps in range(21):
            preview = self.preview(customer_bps=bps)
            self.save(preview)
        self.assertEqual(self.save(preview, _actor="财务乙")["actor"], "财务甲")
        self.assertEqual([r["inputs"]["customer_bps"] for r in self.history()],
                         list(range(20, 0, -1)))

    def test_legacy_snapshots_retained_and_marked_stale_without_overlap(self):
        import json
        self.fill([10000000, 10000000, 11000000, 11000000, 11000000])
        current = self.preview()
        legacy_prop = dict(current, growth_rule="proportional_v1", growth=220000,
                           growth_rate_pct=2 / 3, total=430000, profit=-230000,
                           version="legacy-prop-v1")
        legacy_thresh = dict(current, growth_rule="threshold_v2", growth=0,
                             growth_rate_pct=0.0, total=210000, profit=-450000,
                             version="legacy-thresh-v2")
        legacy_unver = dict(current, growth=0, growth_rate_pct=0.0,
                            total=210000, profit=-450000, version="legacy-unver")
        legacy_unver.pop("growth_rule")
        with self.db:
            for ver, payload in (("legacy-prop-v1", legacy_prop),
                                 ("legacy-thresh-v2", legacy_thresh),
                                 ("legacy-unver", legacy_unver)):
                self.db.execute(
                    "INSERT INTO ad_profit_snapshots(client,version,actor,created_at,result) VALUES(?,?,?,?,?)",
                    ("甲", ver, "历史财务", "2024-03-04 09:00:00",
                     json.dumps(payload, ensure_ascii=False)))
        saved = self.save(current)
        rows = self.history()
        self.assertEqual([r.get("growth_rule") for r in rows],
                         ["prorated_v3", None, "threshold_v2", "proportional_v1"])
        self.assertFalse(rows[0]["stale"])
        self.assertFalse(rows[0]["overlap"])
        self.assertTrue(all(r["stale"] and not r["overlap"] for r in rows[1:]))
        self.assertEqual((rows[1]["growth"], rows[1]["profit"]), (0, -450000))
        self.assertEqual((rows[2]["growth"], rows[2]["profit"]), (0, -450000))
        self.assertEqual((rows[3]["growth"], rows[3]["profit"]), (220000, -230000))
        self.assertEqual(saved["profit"], -230000)

    def test_exact_fraction_comparison_for_unequal_windows(self):
        self.fill([100, 100, 100, 115, 115], start="2024-02-27")
        self.params.update(ref_start="2024-02-27", ref_end="2024-02-29",
                           start="2024-03-01", end="2024-03-02",
                           quality_bps=0, first_bps=0, customer_bps=0)
        exact = self.preview()
        self.assertTrue(exact["met"])
        self.assertEqual(exact["growth"], 2)
        self.fill([114], start="2024-03-02")
        below = self.preview()
        self.assertFalse(below["met"])
        self.assertAlmostEqual(below["growth_rate_pct"], 29 / 30, places=12)
        self.assertEqual(below["growth"], 2)

    def test_prorated_single_day_and_exact_fraction_rounding(self):
        self.fill([10000000, 11000000], start="2024-02-29")
        self.params.update(ref_start="2024-02-29", ref_end="2024-02-29",
                           start="2024-03-01", end="2024-03-01")
        single = self.preview()
        self.assertEqual(single["growth_rule"], "prorated_v3")
        self.assertFalse(single["met"])
        self.assertAlmostEqual(single["growth_pct"], 10)
        self.assertAlmostEqual(single["growth_rate_pct"], 2 / 3, places=12)
        # 11000000 * 1% * (2/3) = 73333.333... -> 73333 fen (733.33 yuan)
        self.assertEqual(single["growth"], 73333)

    def test_prorated_boundaries_zero_ref_negative_and_above_cap(self):
        self.fill([0, 0, 1000000, 1000000, 1000000])
        zero_ref = self.preview()
        self.assertIsNone(zero_ref["growth_pct"])
        self.assertIsNone(zero_ref["growth_rate_pct"])
        self.assertFalse(zero_ref["met"])
        self.assertIsNone(zero_ref["growth"])
        self.assertTrue(zero_ref["policy_pending"])
        self.assertEqual(zero_ref["scenarios"], [
            dict(growth=0, subtotal=60000, total=42000, profit=-18000),
            dict(growth=30000, subtotal=90000, total=63000, profit=3000),
        ])

        self.fill([2000000, 2000000, 1000000, 1000000, 1000000])
        neg = self.preview()
        self.assertEqual(neg["growth_pct"], -50)
        self.assertEqual(neg["growth_rate_pct"], 0.0)
        self.assertFalse(neg["met"])
        self.assertEqual(neg["growth"], 0)

        self.fill([1000000, 1000000, 1300000, 1300000, 1300000])
        capped = self.preview()
        self.assertEqual(capped["growth_pct"], 30)
        self.assertEqual(capped["growth_rate_pct"], 1.0)
        self.assertTrue(capped["met"])
        self.assertEqual(capped["growth"], 39000)
