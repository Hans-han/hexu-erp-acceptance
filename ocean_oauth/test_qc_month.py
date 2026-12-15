"""Offline unit tests for qc_month.py."""
import calendar
import datetime as dt
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import marketing_oauth as mo
import oauth_profile as op
import qc_month as qm


def _bid(adv_id, cid, stat_cost, cash_cost, grant_cost, roi2_cost=0, agent_id=800001):
    return {
        "agent_id": agent_id,
        "advertiser_id": adv_id,
        "advertiser_name": f"账户{adv_id}",
        "company_id": cid,
        "company_name": f"公司{cid}",
        "stat_cost": stat_cost,
        "roi2_cost": roi2_cost,
        "cash_cost": cash_cost,
        "grant_cost": grant_cost,
    }


def _bill(day, uk, adv_id, cid, biz, cost_mf, no_grant_mf, grant_mf, perf_mf, agent_id=800001):
    return {
        "first_agent_id": agent_id,
        "attribution_date": day,
        "unique_key": uk,
        "adv_id": adv_id,
        "company_id": cid,
        "company_name": f"公司{cid}",
        "adv_name": f"账户{adv_id}",
        "business_type_name": biz,
        "cost": cost_mf,
        "no_grant_cost": no_grant_mf,
        "grant_cost": grant_mf,
        "agent_performance_cost": perf_mf,
    }


def _full_month_snapshots(year, month, per_day_fn):
    last_dom = calendar.monthrange(year, month)[1]
    snaps = []
    for d in range(1, last_dom + 1):
        day = f"{year:04d}-{month:02d}-{d:02d}"
        bids, bills = per_day_fn(day, d)
        snaps.append({"day": day, "agent_id": 800001, "bids": bids, "bills": bills})
    return snaps


class QcMonthTests(unittest.TestCase):
    def setUp(self):
        self.today_patch = patch("qc_month._beijing_today", return_value=dt.date(2026, 12, 14))
        self.today_patch.start()
        self.addCleanup(self.today_patch.stop)

    @staticmethod
    def _rate_case():
        def per_day(day, d):
            # 10,000 yuan across 30 days, preserving the original review fixture.
            fen = 33_343 if d == 1 else 33_333
            mf = fen * 1000
            return ([_bid(101, 10, fen, fen, 0)],
                    [_bill(day, "k-" + day, 101, 10, "千川竞价", mf, mf, 0, mf)])

        policy = dict(company_id=10, valid_from="2026-11-01", valid_to="2026-11-30",
                      basis="no_grant_cost", rate_bps=500, contract_no="SYNTHETIC")
        return _full_month_snapshots(2026, 11, per_day), policy

    def test_rate_limits_are_shared_by_report_and_erp_staging(self):
        snaps, policy = self._rate_case()
        for rate in (0, 1, 500, 9999, 10_000):
            with self.subTest(rate=rate):
                policies = [dict(policy, rate_bps=rate)]
                report = qm.build_month("2026-11", snaps, policies)
                client = report["客户汇总"][0]
                self.assertTrue(report["月结状态"]["可否月结"])
                self.assertIn("禁止真实自动入账", report["策略口径声明"])
                self.assertEqual(client["计费基数_分"], 1_000_000)
                self.assertEqual(client["结算金额_分"], rate * 100)
                staging = qm.export_erp_staging("2026-11", snaps, policies)
                self.assertEqual(sum(r["eligible"] for r in staging), 1_000_000)
        for rate in (-1, 10_001, 50_000, 100_000, True, False, 500.0, 0.5, "500", None):
            with self.subTest(rate=rate):
                policies = [policy, dict(policy, company_id=20, rate_bps=rate)]
                for reader in (qm.build_month, qm.export_erp_staging):
                    with self.assertRaisesRegex(qm.MonthReportError, "整数基点"):
                        reader("2026-11", snaps, policies)

    def test_segmented_rates_do_not_stack_or_round_daily(self):
        snaps, policy = self._rate_case()
        first = dict(policy, valid_to="2026-11-15", rate_bps=500)
        second = dict(policy, valid_from="2026-11-16", rate_bps=10_000)
        report = qm.build_month("2026-11", snaps, [first, second])
        self.assertTrue(report["月结状态"]["可否月结"])
        # 500,005 fen at 5% plus 499,995 fen at 100%, rounded once to fen.
        self.assertEqual(report["客户汇总"][0]["结算金额_分"], 524_995)
        overlap = [first, dict(second, valid_from=first["valid_to"])]
        report = qm.build_month("2026-11", snaps, overlap)
        self.assertFalse(report["月结状态"]["可否月结"])
        self.assertIsNone(report["客户汇总"][0]["结算金额_分"])
        with self.assertRaisesRegex(qm.MonthReportError, "冲突"):
            qm.export_erp_staging("2026-11", snaps, overlap)

    def test_corrupt_snapshot_amounts_cannot_be_netted_to_pass_reconciliation(self):
        for section, field, value in (("bids", "stat_cost", True), ("bids", "cash_cost", -1),
                                      ("bills", "grant_cost", 0.0), ("bills", "cost", "33343000"),
                                      ("bills", "company_id", 10.0), ("bids", "advertiser_id", -1)):
            with self.subTest(section=section, field=field, value=value):
                snaps, policy = self._rate_case()
                snaps[0][section][0][field] = value
                for reader in (qm.build_month, qm.export_erp_staging):
                    with self.assertRaises(qm.MonthReportError):
                        reader("2026-11", snaps, [policy])
        for section, field in (("bids", "cash_cost"), ("bills", "no_grant_cost")):
            snaps, policy = self._rate_case()
            snaps[0][section][0][field] += 1
            snaps[1][section][0][field] -= 1
            for reader in (qm.build_month, qm.export_erp_staging):
                with self.assertRaisesRegex(qm.MonthReportError, "非赠款与赠款"):
                    reader("2026-11", snaps, [dict(policy, basis="cost")])

    def test_policy_file_rejects_excess_rate_and_duplicate_fields_before_publication(self):
        snaps, policy = self._rate_case()
        with tempfile.TemporaryDirectory() as tmp, patch.object(mo, "_PROFILE", op.get_profile("qianchuan")):
            root = Path(tmp)
            (root / "days").mkdir(mode=0o700)
            for day in snaps:
                mo._atomic_write_json(root / "days" / (day["day"] + ".json"), day)
            path = root / "policies.json"
            mo._atomic_write_json(path, [policy])
            result = qm.run_month_report("2026-11", root, path)
            self.assertTrue(result["can_settle"])
            reports = [root / "reports" / ("2026-11." + ext) for ext in ("json", "html")]
            before = [f.read_bytes() for f in reports]
            self.assertEqual(json.loads(before[0])["客户汇总"][0]["结算金额_分"], 50_000)
            invalid = json.dumps([dict(policy, rate_bps=50_000)])
            for body in (invalid, invalid.replace("50000", '50000, "rate_bps": 500')):
                path.write_text(body, encoding="utf-8")
                with self.assertRaises(qm.MonthReportError):
                    qm.run_month_report("2026-11", root, path)
                self.assertEqual([f.read_bytes() for f in reports], before)

    def test_complete_month_aggregation_brand_split_and_half_up_rounding(self):
        def per_day(day, d):
            bids = [
                _bid(101, 10, stat_cost=100, cash_cost=70, grant_cost=30, roi2_cost=40),
                _bid(102, 10, stat_cost=200, cash_cost=200, grant_cost=0, roi2_cost=0),
            ]
            bills = [
                _bill(day, f"k1-{d}", 101, 10, "千川竞价", 100000, 70000, 30000, 70000),
                _bill(day, f"k1b-{d}", 101, 10, "千川品牌竞价", 50000, 50000, 0, 50000),
                _bill(day, f"k2-{d}", 102, 10, "千川竞价", 200000, 200000, 0, 200000),
            ]
            return bids, bills

        snaps = _full_month_snapshots(2026, 11, per_day)
        policies = [
            {
                "company_id": 10,
                "valid_from": "2026-11-01",
                "valid_to": "2026-11-30",
                "basis": "no_grant_cost",
                "rate_bps": 500,
                "contract_no": "HT-2026-001",
            }
        ]
        report = qm.build_month("2026-11", snaps, policies)
        encoded = json.dumps(report, ensure_ascii=False)
        self.assertIn("2026-11", encoded)
        self.assertNotIn("现金", encoded)

        self.assertTrue(report["月结状态"]["本月已完结"])
        self.assertEqual(report["月结状态"]["缺失日期"], [])
        self.assertTrue(report["月结状态"]["可否月结"])

        summary = report["汇总"]
        self.assertEqual(summary["已采集日数"], 30)
        self.assertEqual(summary["客户数"], 1)
        self.assertEqual(summary["账户数"], 2)
        self.assertEqual(summary["竞价总消耗_分"], 300 * 30)
        self.assertEqual(summary["竞价非赠款消耗_分"], 270 * 30)
        self.assertEqual(summary["竞价ROI2消耗_分"], 40 * 30)
        self.assertEqual(summary["品牌消耗_分"], 50 * 30)
        self.assertEqual(summary["非品牌商务消耗_分"], 300 * 30)
        self.assertEqual(summary["商务总消耗_分"], 350 * 30)
        self.assertEqual(summary["清单外商务总消耗_分"], 0)
        self.assertEqual(summary["全部商务总消耗_分"], 350 * 30)
        self.assertEqual(summary["清单外不同账户数"], 0)
        self.assertEqual(summary["清单外不同公司数"], 0)

        cust = report["客户汇总"][0]
        self.assertEqual(cust["策略状态"], "已确认")
        self.assertEqual(cust["合同号"], "HT-2026-001")
        self.assertEqual(cust["生效口径"], "no_grant_cost")
        self.assertEqual(cust["费率_bps"], 500)
        self.assertEqual(cust["计费基数_分"], 9600)
        self.assertEqual(cust["结算金额_分"], 480)

    def test_cross_day_account_transfer(self):
        def per_day(day, d):
            cid = 10 if d <= 15 else 20
            return (
                [_bid(101, cid, stat_cost=100, cash_cost=100, grant_cost=0)],
                [_bill(day, f"k-{d}", 101, cid, "千川竞价", 100000, 100000, 0, 100000)],
            )

        snaps = _full_month_snapshots(2026, 11, per_day)
        policies = [
            {"company_id": 10, "valid_from": "2026-11-01", "valid_to": "2026-11-30", "basis": "cost", "rate_bps": 100, "contract_no": "C10"},
            {"company_id": 20, "valid_from": "2026-11-01", "valid_to": "2026-11-30", "basis": "cost", "rate_bps": 200, "contract_no": "C20"},
        ]
        report = qm.build_month("2026-11", snaps, policies)
        self.assertTrue(report["月结状态"]["可否月结"])
        self.assertEqual(len(report["客户汇总"]), 2)
        c10, c20 = report["客户汇总"]
        self.assertEqual(c10["公司ID"], 10)
        self.assertEqual(c10["有效日数"], 15)
        self.assertEqual(c10["竞价总消耗_分"], 1500)
        self.assertEqual(c20["公司ID"], 20)
        self.assertEqual(c20["有效日数"], 15)
        self.assertEqual(c20["竞价总消耗_分"], 1500)
        self.assertEqual(len(report["账户明细"]), 2)
        with self.assertRaisesRegex(qm.MonthReportError, "先核对归属再导出"):
            qm.export_erp_staging("2026-11", snaps, policies)

    def test_conflict_company_blocks_confirmed_rebate_even_with_valid_policy(self):
        snaps = [
            {
                "day": "2026-11-01",
                "agent_id": 800001,
                "bids": [_bid(101, 10, 100, 100, 0)],
                "bills": [_bill("2026-11-01", "k1", 101, 20, "千川竞价", 100000, 100000, 0, 100000)],
            }
        ]
        policies = [
            {"company_id": 10, "valid_from": "2026-11-01", "valid_to": "2026-11-30", "basis": "cost", "rate_bps": 500, "contract_no": "C10"}
        ]
        report = qm.build_month("2026-11", snaps, policies)
        self.assertFalse(report["月结状态"]["可否月结"])
        c10 = report["客户汇总"][0]
        self.assertEqual(c10["策略状态"], "冲突")
        self.assertIsNone(c10["费率_bps"])
        self.assertIsNone(c10["结算金额_分"])

    def test_empty_month_cannot_settle_and_snapshot_validations(self):
        # Empty month must NOT allow settlement even for past month
        empty_report = qm.build_month("2026-11", [], [])
        self.assertFalse(empty_report["月结状态"]["可否月结"])
        self.assertIn("本月无有效采集快照，不得月结", empty_report["月结状态"]["禁止自动入账原因"])

        # Future snapshot rejected
        with self.assertRaises(qm.MonthReportError):
            qm.build_month(
                "2026-12",
                [{"day": "2026-12-14", "agent_id": 800001, "bids": [_bid(1, 10, 0, 0, 0)], "bills": []}],
                [],
            )

        # Mixed agent_id rejected
        with self.assertRaises(qm.MonthReportError):
            qm.build_month(
                "2026-11",
                [
                    {"day": "2026-11-01", "agent_id": 800001, "bids": [_bid(1, 10, 0, 0, 0, agent_id=800001)], "bills": []},
                    {"day": "2026-11-02", "agent_id": 800002, "bids": [_bid(1, 10, 0, 0, 0, agent_id=800002)], "bills": []},
                ],
                [],
            )

        # Empty bids rejected
        with self.assertRaises(qm.MonthReportError):
            qm.build_month("2026-11", [{"day": "2026-11-01", "agent_id": 800001, "bids": [], "bills": []}], [])

        # Duplicate unique_key across month rejected
        with self.assertRaises(qm.MonthReportError):
            qm.build_month(
                "2026-11",
                [
                    {"day": "2026-11-01", "agent_id": 800001, "bids": [_bid(1, 10, 100, 100, 0)], "bills": [_bill("2026-11-01", "dup", 1, 10, "千川竞价", 100000, 100000, 0, 100000)]},
                    {"day": "2026-11-02", "agent_id": 800001, "bids": [_bid(1, 10, 100, 100, 0)], "bills": [_bill("2026-11-02", "dup", 1, 10, "千川竞价", 100000, 100000, 0, 100000)]},
                ],
                [],
            )

    def test_out_of_list_summary_totals_and_counts(self):
        snaps = [
            {
                "day": "2026-12-01",
                "agent_id": 800001,
                "bids": [_bid(101, 10, 100, 100, 0)],
                "bills": [
                    _bill("2026-12-01", "k1", 101, 10, "千川竞价", 100000, 100000, 0, 100000),
                    _bill("2026-12-01", "k-out-1", 991, 88, "千川品牌竞价", 25000, 25000, 0, 25000),
                    _bill("2026-12-01", "k-out-2", 992, 88, "千川竞价", 15000, 15000, 0, 15000),
                    _bill("2026-12-01", "k-out-3", 993, 89, "千川竞价", 10000, 10000, 0, 10000),
                ],
            }
        ]
        report = qm.build_month("2026-12", snaps, [])
        s = report["汇总"]
        self.assertEqual(s["商务总消耗_分"], 100)
        self.assertEqual(s["清单外商务总消耗_分"], 50)
        self.assertEqual(s["全部商务总消耗_分"], 150)
        self.assertEqual(s["清单外不同账户数"], 3)
        self.assertEqual(s["清单外不同公司数"], 2)

    def test_erp_staging_export_int_fen_and_rejections(self):
        policies = [
            {"company_id": 10, "valid_from": "2026-11-01", "valid_to": "2026-11-30", "basis": "no_grant_cost", "rate_bps": 500, "contract_no": "HT-1"}
        ]
        ok_snap = [
            {
                "day": "2026-11-01",
                "agent_id": 800001,
                "bids": [_bid(101, 10, 100, 70, 30)],
                "bills": [
                    _bill("2026-11-01", "k1", 101, 10, "千川竞价", 100000, 70000, 30000, 70000),
                    _bill("2026-11-01", "k1b", 101, 10, "千川品牌竞价", 50000, 50000, 0, 50000),
                ],
            }
        ]
        rows = qm.export_erp_staging("2026-11", ok_snap, policies)
        self.assertEqual(rows, [{"account_id": "101", "date": "2026-11-01", "spend": 150, "eligible": 120}])
        self.assertIs(type(rows[0]["account_id"]), str)
        self.assertIs(type(rows[0]["spend"]), int)
        self.assertIs(type(rows[0]["eligible"]), int)

        # Missing policy -> rejected
        with self.assertRaises(qm.MonthReportError):
            qm.export_erp_staging("2026-11", ok_snap, [])

        # Sub-fen precision loss on spend/eligible -> rejected
        loss_snap = [
            {
                "day": "2026-11-01",
                "agent_id": 800001,
                "bids": [_bid(101, 10, 100, 70, 30)],
                "bills": [
                    _bill("2026-11-01", "k1", 101, 10, "千川竞价", 100000, 70000, 30000, 70000),
                    _bill("2026-11-01", "k2", 101, 10, "千川品牌竞价", 500, 500, 0, 500),
                ],
            }
        ]
        with self.assertRaises(qm.MonthReportError):
            qm.export_erp_staging("2026-11", loss_snap, policies)

        # eligible > spend (e.g. agent_performance_cost > cost) -> rejected
        bad_bound_snap = [
            {
                "day": "2026-11-01",
                "agent_id": 800001,
                "bids": [_bid(101, 10, 100, 100, 0)],
                "bills": [_bill("2026-11-01", "k1", 101, 10, "千川竞价", 100000, 100000, 0, 120000)],
            }
        ]
        perf_policies = [
            {"company_id": 10, "valid_from": "2026-11-01", "valid_to": "2026-11-30", "basis": "agent_performance_cost", "rate_bps": 500, "contract_no": "HT-1"}
        ]
        with self.assertRaises(qm.MonthReportError):
            qm.export_erp_staging("2026-11", bad_bound_snap, perf_policies)

    def test_per_bill_basis_bounds_and_overlapping_policy_conflict(self):
        def per_day(day, d):
            bids = [_bid(101, 10, stat_cost=200, cash_cost=200, grant_cost=0)]
            bills = [
                _bill(day, f"k1-{d}", 101, 10, "千川竞价", 100000, 100000, 0, 120000),
                _bill(day, f"k2-{d}", 101, 10, "千川竞价", 100000, 100000, 0, 70000),
            ]
            return bids, bills

        snaps = _full_month_snapshots(2026, 11, per_day)
        perf_policies = [
            {
                "company_id": 10,
                "valid_from": "2026-11-01",
                "valid_to": "2026-11-30",
                "basis": "agent_performance_cost",
                "rate_bps": 500,
                "contract_no": "HT-PERF",
            }
        ]
        perf_report = qm.build_month("2026-11", snaps, perf_policies)
        self.assertEqual(perf_report["客户汇总"][0]["策略状态"], "待核(基数越界)")
        self.assertTrue(perf_report["月结状态"]["存在冲突"])
        self.assertFalse(perf_report["月结状态"]["可否月结"])
        with self.assertRaisesRegex(qm.MonthReportError, "合格消耗超出总消耗范围，拒绝导出"):
            qm.export_erp_staging("2026-11", snaps, perf_policies)

        cost_policies = [
            {
                "company_id": 10,
                "valid_from": "2026-11-01",
                "valid_to": "2026-11-30",
                "basis": "cost",
                "rate_bps": 500,
                "contract_no": "HT-COST",
            }
        ]
        cost_report = qm.build_month("2026-11", snaps, cost_policies)
        self.assertEqual(cost_report["客户汇总"][0]["策略状态"], "已确认")
        self.assertFalse(cost_report["月结状态"]["存在冲突"])
        self.assertTrue(cost_report["月结状态"]["可否月结"])
        rows = qm.export_erp_staging("2026-11", snaps, cost_policies)
        self.assertEqual(len(rows), 30)
        self.assertEqual(rows[0]["spend"], 200)
        self.assertEqual(rows[0]["eligible"], 200)

        overlap_policies = [
            {
                "company_id": 10,
                "valid_from": "2026-11-01",
                "valid_to": "2026-11-30",
                "basis": "cost",
                "rate_bps": 500,
                "contract_no": "HT-1",
            },
            {
                "company_id": 10,
                "valid_from": "2026-11-15",
                "valid_to": "2026-11-30",
                "basis": "cost",
                "rate_bps": 600,
                "contract_no": "HT-2",
            },
        ]
        overlap_report = qm.build_month("2026-11", snaps, overlap_policies)
        self.assertEqual(overlap_report["客户汇总"][0]["策略状态"], "冲突")
        self.assertTrue(overlap_report["月结状态"]["存在冲突"])
        self.assertFalse(overlap_report["月结状态"]["可否月结"])

        unconf_report = qm.build_month("2026-11", snaps, [])
        self.assertEqual(unconf_report["客户汇总"][0]["策略状态"], "未配置")
        self.assertFalse(unconf_report["月结状态"]["存在冲突"])
        self.assertFalse(unconf_report["月结状态"]["可否月结"])

    def test_cli_run_month_report_filename_mismatch_and_html_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            days_dir = state_dir / "days"
            days_dir.mkdir(parents=True, mode=0o700)
            os.chmod(state_dir, 0o700)
            snap_file = days_dir / "2026-11-01.json"
            snap_file.write_text(
                json.dumps(
                    {
                        "day": "2026-11-01",
                        "agent_id": 800001,
                        "bids": [_bid(101, 10, 100, 100, 0)],
                        "bills": [_bill("2026-11-01", "k1", 101, 10, "千川竞价", 100000, 100000, 0, 100000)],
                    }
                ),
                encoding="utf-8",
            )
            os.chmod(snap_file, 0o600)

            qc_prof = op.get_profile("qianchuan")
            with patch.object(mo, "_PROFILE", qc_prof):
                res = qm.run_month_report(
                    month="2026-11",
                    state_dir=state_dir,
                    policies_path=Path(tmp) / "nonexistent-policies.json",
                )
            self.assertEqual(res["month"], "2026-11")
            self.assertFalse(res["can_settle"])
            rep_json = state_dir / "reports" / "2026-11.json"
            rep_html = state_dir / "reports" / "2026-11.html"
            self.assertTrue(rep_json.exists())
            self.assertTrue(rep_html.exists())
            self.assertEqual(stat.S_IMODE(rep_html.lstat().st_mode), 0o600)

            # Filename mismatch with day field -> rejected
            bad_file = days_dir / "2026-11-02.json"
            bad_file.write_text(
                json.dumps(
                    {
                        "day": "2026-11-03",
                        "agent_id": 800001,
                        "bids": [_bid(101, 10, 100, 100, 0)],
                        "bills": [],
                    }
                ),
                encoding="utf-8",
            )
            os.chmod(bad_file, 0o600)
            with patch.object(mo, "_PROFILE", qc_prof):
                with self.assertRaises(qm.MonthReportError):
                    qm.run_month_report(month="2026-11", state_dir=state_dir, policies_path=Path(tmp) / "none.json")

        for bad_flag in ("--state-dir", "--policies"):
            with self.assertRaises(SystemExit) as cm:
                qm.main([bad_flag, "/tmp/x"])
            self.assertNotEqual(cm.exception.code, 0)

    def test_daily_summary_history_account_summary_and_policy_disclaimer(self):
        snaps = [
            {
                "day": "2026-12-01",
                "agent_id": 800001,
                "bids": [_bid(101, 10, 100, 100, 0)],
                "bills": [
                    _bill("2026-12-01", "k1", 101, 10, "千川竞价", 100000, 100000, 0, 100000),
                    _bill("2026-12-01", "kb1", 101, 10, "千川品牌竞价", 20000, 20000, 0, 20000),
                    _bill("2026-12-01", "ko1", 991, 88, "千川竞价", 30000, 20000, 10000, 20000),
                ],
            },
            {
                "day": "2026-12-03",
                "agent_id": 800001,
                "bids": [_bid(101, 10, 200, 200, 0)],
                "bills": [
                    _bill("2026-12-03", "k2", 101, 10, "千川竞价", 200000, 200000, 0, 200000),
                    _bill("2026-12-03", "ko2", 991, 88, "千川品牌竞价", 50000, 50000, 0, 50000),
                ],
            },
        ]
        report = qm.build_month("2026-12", snaps, [])
        self.assertIn("对客返点估算", report["策略口径声明"])
        self.assertIn("不代表实际平台激励或实际利润", report["策略口径声明"])
        self.assertIn("禁止真实自动入账", report["策略口径声明"])

        daily = report["按日汇总"]
        self.assertEqual([r["日期"] for r in daily], ["2026-12-01", "2026-12-03"])
        self.assertEqual(daily[0]["清单内竞价消耗_分"], 100)
        self.assertEqual(daily[0]["清单内品牌消耗_分"], 20)
        self.assertEqual(daily[0]["清单内商务消耗_分"], 120)
        self.assertEqual(daily[0]["清单外商务消耗_分"], 30)
        self.assertEqual(daily[0]["清单外账户数"], 1)
        self.assertEqual(daily[0]["清单外公司数"], 1)
        self.assertEqual(daily[0]["全部商务总消耗_分"], 150)
        self.assertEqual(daily[0]["竞价与非品牌商务差异_分"], 0)

        hist_acct = report["异常与待核"]["账户历史汇总"]
        self.assertEqual(len(hist_acct), 1)
        ha = hist_acct[0]
        self.assertEqual(ha["官方公司ID"], 88)
        self.assertEqual(ha["账户ID"], 991)
        self.assertEqual(ha["首条流水日"], "2026-12-01")
        self.assertEqual(ha["末条流水日"], "2026-12-03")
        self.assertEqual(ha["流水条数"], 2)
        self.assertEqual(ha["累计总消耗_分"], 80)
        self.assertEqual(ha["累计非赠款消耗_分"], 70)
        self.assertEqual(ha["累计赠款消耗_分"], 10)
        self.assertIn("不等于平台账户绑定日期", ha["口径说明"])

    def test_brand_dual_caliber_reconciliation_and_no_netting_off(self):
        # 1) 商务总120元, 品牌20元, 竞价120元, 全域100元 -> 品牌已含
        r_inc = qm.reconcile_account_day_brand(12_000_000, 2_000_000, 12000, 10000)
        self.assertTrue(r_inc["matched"])
        self.assertEqual(r_inc["mode"], "品牌已含于竞价")
        self.assertEqual(r_inc["brand_included_in_bid_mf"], 2_000_000)
        self.assertEqual(r_inc["brand_extra_mf"], 0)
        self.assertEqual(r_inc["diff_mf"], 0)

        # 2) 竞价100元, 全域100元 -> 另计20元
        r_ext = qm.reconcile_account_day_brand(12_000_000, 2_000_000, 10000, 10000)
        self.assertTrue(r_ext["matched"])
        self.assertEqual(r_ext["mode"], "品牌单计")
        self.assertEqual(r_ext["brand_included_in_bid_mf"], 0)
        self.assertEqual(r_ext["brand_extra_mf"], 2_000_000)
        self.assertEqual(r_ext["diff_mf"], 0)

        # 3) 竞价120元, 全域120元 -> 待核
        r_bad = qm.reconcile_account_day_brand(12_000_000, 2_000_000, 12000, 12000)
        self.assertFalse(r_bad["matched"])
        self.assertEqual(r_bad["mode"], "待核")
        self.assertEqual(r_bad["brand_included_in_bid_mf"], 0)
        self.assertEqual(r_bad["brand_extra_mf"], 2_000_000)
        self.assertEqual(r_bad["diff_mf"], -2_000_000)

        # End-to-end: 1) & 2) pass export_erp_staging and build_month with 0 diff
        policies = [
            {"company_id": 10, "valid_from": "2026-11-01", "valid_to": "2026-11-30", "basis": "cost", "rate_bps": 500, "contract_no": "HT-B"}
        ]
        snaps_ok = [
            {
                "day": "2026-11-01",
                "agent_id": 800001,
                "bids": [
                    _bid(101, 10, stat_cost=12000, cash_cost=12000, grant_cost=0, roi2_cost=10000),
                    _bid(102, 10, stat_cost=10000, cash_cost=10000, grant_cost=0, roi2_cost=10000),
                ],
                "bills": [
                    _bill("2026-11-01", "k1a", 101, 10, "千川竞价", 10_000_000, 10_000_000, 0, 10_000_000),
                    _bill("2026-11-01", "k1b", 101, 10, "千川品牌竞价", 2_000_000, 2_000_000, 0, 2_000_000),
                    _bill("2026-11-01", "k2a", 102, 10, "千川竞价", 10_000_000, 10_000_000, 0, 10_000_000),
                    _bill("2026-11-01", "k2b", 102, 10, "千川品牌竞价", 2_000_000, 2_000_000, 0, 2_000_000),
                ],
            }
        ]
        rep_ok = qm.build_month("2026-11", snaps_ok, policies)
        self.assertEqual(rep_ok["汇总"]["品牌消耗_分"], 4000)
        self.assertEqual(rep_ok["汇总"]["竞价已含品牌_分"], 2000)
        self.assertEqual(rep_ok["汇总"]["另计品牌_分"], 2000)
        self.assertEqual(rep_ok["汇总"]["竞价与非品牌商务差异_分"], 0)
        self.assertEqual(rep_ok["异常与待核"]["金额不符"], [])
        staging = qm.export_erp_staging("2026-11", snaps_ok, policies)
        self.assertEqual(len(staging), 2)

        # 3) Case 3 (Q=120, R=120) -> mismatch blocks settlement & nulls rebate
        snaps_bad = [
            {
                "day": "2026-11-01",
                "agent_id": 800001,
                "bids": [_bid(101, 10, stat_cost=12000, cash_cost=12000, grant_cost=0, roi2_cost=12000)],
                "bills": [
                    _bill("2026-11-01", "k1a", 101, 10, "千川竞价", 10_000_000, 10_000_000, 0, 10_000_000),
                    _bill("2026-11-01", "k1b", 101, 10, "千川品牌竞价", 2_000_000, 2_000_000, 0, 2_000_000),
                ],
            }
        ]
        rep_bad = qm.build_month("2026-11", snaps_bad, policies)
        self.assertFalse(rep_bad["月结状态"]["可否月结"])
        self.assertIsNone(rep_bad["客户汇总"][0]["结算金额_分"])
        self.assertEqual(rep_bad["客户汇总"][0]["策略状态"], "待核(金额不符)")
        with self.assertRaises(qm.MonthReportError):
            qm.export_erp_staging("2026-11", snaps_bad, policies)

        # Cannot net off +10 and -10 across accounts
        snaps_net_zero = [
            {
                "day": "2026-11-01",
                "agent_id": 800001,
                "bids": [
                    _bid(101, 10, stat_cost=100, cash_cost=100, grant_cost=0),
                    _bid(102, 10, stat_cost=100, cash_cost=100, grant_cost=0),
                ],
                "bills": [
                    _bill("2026-11-01", "k1", 101, 10, "千川竞价", 110000, 110000, 0, 110000),
                    _bill("2026-11-01", "k2", 102, 10, "千川竞价", 90000, 90000, 0, 90000),
                ],
            }
        ]
        rep_net = qm.build_month("2026-11", snaps_net_zero, policies)
        self.assertEqual(rep_net["汇总"]["竞价与非品牌商务差异_分"], 0)
        self.assertEqual(len(rep_net["异常与待核"]["金额不符"]), 2)
        self.assertFalse(rep_net["月结状态"]["可否月结"])
        self.assertIsNone(rep_net["客户汇总"][0]["结算金额_分"])
        with self.assertRaises(qm.MonthReportError):
            qm.export_erp_staging("2026-11", snaps_net_zero, policies)

    def test_28_day_eligible_exceeds_spend_blocks_settlement_and_nulls_rebate(self):
        # 完整28天（2026-02）、商务100分、业绩200分、按业绩口径5%，月结不可通过
        snaps = _full_month_snapshots(
            2026,
            2,
            lambda day, d: (
                [_bid(101, 10, stat_cost=100, cash_cost=100, grant_cost=0)],
                [_bill(day, f"k-{d}", 101, 10, "千川竞价", 100000, 100000, 0, 200000)],
            ),
        )
        policies = [
            {
                "company_id": 10,
                "valid_from": "2026-02-01",
                "valid_to": "2026-02-28",
                "basis": "agent_performance_cost",
                "rate_bps": 500,
                "contract_no": "HT-28D",
            }
        ]
        report = qm.build_month("2026-02", snaps, policies)
        self.assertTrue(report["月结状态"]["本月已完结"])
        self.assertEqual(report["月结状态"]["缺失日期"], [])
        self.assertFalse(report["月结状态"]["可否月结"])
        self.assertTrue(any("越界" in r for r in report["月结状态"]["禁止自动入账原因"]))
        cust = report["客户汇总"][0]
        self.assertEqual(cust["策略状态"], "待核(基数越界)")
        self.assertIsNone(cust["结算金额_分"])
        with self.assertRaises(qm.MonthReportError):
            qm.export_erp_staging("2026-02", snaps, policies)

    def test_company_conflict_even_when_amount_matches_preserves_both_parties_and_no_double_count(self):
        snaps = [
            {
                "day": "2026-11-01",
                "agent_id": 800001,
                "bids": [_bid(101, 10, stat_cost=100, cash_cost=100, grant_cost=0)],
                "bills": [_bill("2026-11-01", "k1", 101, 20, "千川竞价", 100000, 100000, 0, 100000)],
            }
        ]
        policies = [
            {"company_id": 10, "valid_from": "2026-11-01", "valid_to": "2026-11-30", "basis": "cost", "rate_bps": 500, "contract_no": "C10"}
        ]
        report = qm.build_month("2026-11", snaps, policies)
        self.assertFalse(report["月结状态"]["可否月结"])
        self.assertEqual(report["汇总"]["商务总消耗_分"], 100)
        self.assertEqual(report["汇总"]["全部商务总消耗_分"], 100)
        self.assertEqual(report["汇总"]["清单外商务总消耗_分"], 0)
        conflicts = report["异常与待核"]["公司冲突"]
        self.assertEqual(len(conflicts), 1)
        cf = conflicts[0]
        self.assertEqual(cf["日期"], "2026-11-01")
        self.assertEqual(cf["竞价公司ID"], 10)
        self.assertEqual(cf["竞价公司名称"], "公司10")
        self.assertEqual(cf["当日商务总消耗_分"], 100)
        self.assertEqual(cf["冲突商务金额_分"], 100)
        self.assertEqual(cf["流水公司明细"][0]["公司ID"], 20)
        self.assertEqual(cf["流水公司明细"][0]["公司名称"], "公司20")
        self.assertEqual(cf["流水公司明细"][0]["商务总消耗_分"], 100)


if __name__ == "__main__":
    unittest.main()
