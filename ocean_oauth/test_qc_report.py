"""Offline tests for qc_report.py HTML reconciliation report."""
import datetime as dt
import unittest
from unittest.mock import patch

import qc_month as qm
import qc_report


class QcReportTests(unittest.TestCase):
    def setUp(self):
        self.today_patch = patch("qc_month._beijing_today", return_value=dt.date(2026, 12, 14))
        self.today_patch.start()
        self.addCleanup(self.today_patch.stop)

    def test_html_escapes_untrusted_text_displays_yuan_and_has_no_external_resources(self):
        xss_company = '<script>alert("xss")</script>公司'
        xss_adv = '<img src=x onerror=alert(1)>账户'
        snaps = [
            {
                "day": "2026-12-01",
                "agent_id": 800001,
                "bids": [
                    {
                        "agent_id": 800001,
                        "advertiser_id": 101,
                        "advertiser_name": xss_adv,
                        "company_id": 10,
                        "company_name": xss_company,
                        "stat_cost": 12345,  # 123.45 yuan
                        "roi2_cost": 0,
                        "cash_cost": 12345,
                        "grant_cost": 0,
                    }
                ],
                "bills": [
                    {
                        "first_agent_id": 800001,
                        "attribution_date": "2026-12-01",
                        "unique_key": "k1",
                        "adv_id": 101,
                        "company_id": 10,
                        "company_name": xss_company,
                        "adv_name": xss_adv,
                        "business_type_name": "千川竞价",
                        "cost": 12345000,
                        "no_grant_cost": 12345000,
                        "grant_cost": 0,
                        "agent_performance_cost": 12345000,
                    },
                    {
                        "first_agent_id": 800001,
                        "attribution_date": "2026-12-01",
                        "unique_key": "k-hist",
                        "adv_id": 999,
                        "company_id": 88,
                        "company_name": "历史<公司>",
                        "adv_name": "历史账户",
                        "business_type_name": "千川品牌竞价",
                        "cost": 50500,  # 0.51 yuan rounded half-up from 50.5 fen
                        "no_grant_cost": 50500,
                        "grant_cost": 0,
                        "agent_performance_cost": 50500,
                    },
                ],
            }
        ]
        report = qm.build_month("2026-12", snaps, [])
        html_out = qc_report.render_month_html(report)

        self.assertIn("千川月度对账报告（2026-12）", html_out)
        self.assertIn("123.45", html_out)
        self.assertIn("0.51", html_out)
        self.assertIn("&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;公司", html_out)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;账户", html_out)
        self.assertNotIn('<script>alert("xss")</script>', html_out)
        self.assertNotIn("<img src=x", html_out)
        self.assertNotIn("http://", html_out)
        self.assertNotIn("https://", html_out)
        self.assertIn("filterTable", html_out)

    def test_daily_table_collapsible_history_account_summary_and_rebate_wording(self):
        snaps = [
            {
                "day": "2026-12-01",
                "agent_id": 800001,
                "bids": [
                    {
                        "agent_id": 800001,
                        "advertiser_id": 101,
                        "advertiser_name": "账户101",
                        "company_id": 10,
                        "company_name": "公司10",
                        "stat_cost": 1000,
                        "roi2_cost": 0,
                        "cash_cost": 1000,
                        "grant_cost": 0,
                    }
                ],
                "bills": [
                    {
                        "first_agent_id": 800001,
                        "attribution_date": "2026-12-01",
                        "unique_key": "k1",
                        "adv_id": 101,
                        "company_id": 10,
                        "company_name": "公司10",
                        "adv_name": "账户101",
                        "business_type_name": "千川竞价",
                        "cost": 1000000,
                        "no_grant_cost": 1000000,
                        "grant_cost": 0,
                        "agent_performance_cost": 1000000,
                    },
                    {
                        "first_agent_id": 800001,
                        "attribution_date": "2026-12-01",
                        "unique_key": "k-out",
                        "adv_id": 991,
                        "company_id": 88,
                        "company_name": "历史公司88",
                        "adv_name": "历史账户991",
                        "business_type_name": "千川竞价",
                        "cost": 250000,
                        "no_grant_cost": 200000,
                        "grant_cost": 50000,
                        "agent_performance_cost": 200000,
                    },
                ],
            }
        ]
        report = qm.build_month("2026-12", snaps, [])
        html_out = qc_report.render_month_html(report)
        self.assertIn('id="tbl-daily"', html_out)
        self.assertIn("按日汇总（单位：元）", html_out)
        self.assertIn('id="tbl-hist-acct"', html_out)
        self.assertIn("不等于平台账户绑定日期", html_out)
        self.assertIn("<details", html_out)
        self.assertIn('id="tbl-hist"', html_out)
        self.assertIn("对客返点估算", html_out)
        self.assertIn("不代表实际平台激励或实际利润", html_out)

    def test_brand_dual_caliber_columns_view_disclaimer_and_conflict_table(self):
        snaps = [
            {
                "day": "2026-12-01",
                "agent_id": 800001,
                "bids": [
                    {
                        "agent_id": 800001,
                        "advertiser_id": 101,
                        "advertiser_name": "账户101",
                        "company_id": 10,
                        "company_name": "公司10",
                        "stat_cost": 12000,
                        "roi2_cost": 10000,
                        "cash_cost": 12000,
                        "grant_cost": 0,
                    }
                ],
                "bills": [
                    {
                        "first_agent_id": 800001,
                        "attribution_date": "2026-12-01",
                        "unique_key": "k1",
                        "adv_id": 101,
                        "company_id": 20,
                        "company_name": "公司20",
                        "adv_name": "账户101",
                        "business_type_name": "千川竞价",
                        "cost": 10000000,
                        "no_grant_cost": 10000000,
                        "grant_cost": 0,
                        "agent_performance_cost": 10000000,
                    },
                    {
                        "first_agent_id": 800001,
                        "attribution_date": "2026-12-01",
                        "unique_key": "k2",
                        "adv_id": 101,
                        "company_id": 20,
                        "company_name": "公司20",
                        "adv_name": "账户101",
                        "business_type_name": "千川品牌竞价",
                        "cost": 2000000,
                        "no_grant_cost": 2000000,
                        "grant_cost": 0,
                        "agent_performance_cost": 2000000,
                    },
                ],
            }
        ]
        report = qm.build_month("2026-12", snaps, [])
        html_out = qc_report.render_month_html(report)
        self.assertIn("竞价已含品牌", html_out)
        self.assertIn("另计品牌", html_out)
        self.assertIn("本表按当前授权清单公司聚合，仅供核对参考，不能直接当作历史归属", html_out)
        self.assertIn("待核冲突：公司归属冲突", html_out)
        self.assertIn("冲突账户当日商务金额(元)", html_out)
        self.assertIn("待核冲突：对账金额不符", html_out)


if __name__ == "__main__":
    unittest.main()
