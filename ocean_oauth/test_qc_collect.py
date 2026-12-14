"""Offline unit and security tests for qc_collect.py."""
import datetime as dt
import io
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

import marketing_oauth as mo
import oauth_profile as op
import qc_collect as qc


class FakeResponse(io.BytesIO):
    def __init__(self, body, status=200):
        super().__init__(body)
        self.status = status


def _make_bid(agent_id, adv_id, company_id=10, stat_cost=1000, roi2_cost=400, cash_cost=700, grant_cost=300):
    return {
        "agent_id": agent_id,
        "advertiser_id": adv_id,
        "advertiser_name": f"账户{adv_id}",
        "company_id": company_id,
        "company_name": f"公司{company_id}",
        "stat_cost": stat_cost,
        "roi2_cost": roi2_cost,
        "cash_cost": cash_cost,
        "grant_cost": grant_cost,
        "extra_raw_field": "should_be_stripped",
    }


def _make_bill(
    agent_id,
    day,
    unique_key,
    adv_id,
    company_id=10,
    biz="千川竞价",
    cost=700000,
    no_grant=700000,
    grant=0,
    perf=700000,
):
    return {
        "first_agent_id": agent_id,
        "attribution_date": day,
        "unique_key": unique_key,
        "adv_id": adv_id,
        "company_id": company_id,
        "company_name": f"公司{company_id}",
        "adv_name": f"账户{adv_id}",
        "business_type_name": biz,
        "cost": cost,
        "no_grant_cost": no_grant,
        "grant_cost": grant,
        "agent_performance_cost": perf,
        "ignored_extra": 123,
    }


class QcCollectPureTests(unittest.TestCase):
    def setUp(self):
        self.today_patch = patch("qc_collect._beijing_today", return_value=dt.date(2026, 12, 14))
        self.today_patch.start()
        self.addCleanup(self.today_patch.stop)
        self.agent_id = 800001
        self.day = "2026-12-13"

    def test_day_validation(self):
        for bad_day in ("2026-12-14", "2026-12-15", "2026/12/13", "2026-13-01", "not-a-date", 20261213):
            with self.assertRaises(qc.CollectError):
                qc.fetch_day(bad_day, self.agent_id, lambda p, q: {})

    def test_fetch_day_pagination_batching_int_has_more_and_out_of_list_bill(self):
        adv_ids = list(range(101, 206))  # 105 accounts -> 2 select pages, 2 bid batches

        def fake_api(path, params):
            if path == "2/agent/advertiser/select":
                page = params["page"]
                if page == 1:
                    return {
                        "advertiser_ids": adv_ids[:100],
                        "page_info": {"page": 1, "total_number": 105, "total_page": 2},
                    }
                return {
                    "advertiser_ids": adv_ids[100:],
                    "page_info": {"page": 2, "total_number": 105, "total_page": 2},
                }
            if path == "2/agent/adv/bidding/list/query":
                batch = json.loads(params["filtering"])["advertiser_ids"]
                cursor = params["cursor"]
                if len(batch) == 100:
                    if cursor == 0:
                        return {
                            "data": [_make_bid(self.agent_id, aid, stat_cost=0, roi2_cost=0, cash_cost=0, grant_cost=0) for aid in batch[:60]],
                            "page_info": {"count": 60, "has_more": 1, "cursor": 60},
                        }
                    return {
                        "data": [_make_bid(self.agent_id, aid) for aid in batch[60:]],
                        "page_info": {"count": 40, "has_more": 0, "cursor": 0},
                    }
                return {
                    "data": [_make_bid(self.agent_id, aid) for aid in batch],
                    "page_info": {"count": len(batch), "has_more": 0, "cursor": 0},
                }
            if path == "2/agent/adv/cost_report/list/query":
                return {
                    "page_info": {"page": 1, "total_number": 2},
                    "list": [
                        _make_bill(self.agent_id, self.day, "k-brand", 999999, company_id=20, biz="千川品牌竞价", cost=123456, no_grant=123456, grant=0, perf=123456),
                        _make_bill(self.agent_id, self.day, "k-bid", 101, company_id=10, biz="千川竞价", cost=0, no_grant=0, grant=0, perf=0),
                    ],
                }
            raise AssertionError(f"unexpected path {path}")

        res = qc.fetch_day(self.day, self.agent_id, fake_api)
        self.assertEqual(res["day"], self.day)
        self.assertEqual(res["agent_id"], self.agent_id)
        self.assertEqual(len(res["bids"]), 105)
        self.assertEqual(res["bids"][0]["stat_cost"], 0)
        self.assertNotIn("extra_raw_field", res["bids"][0])
        self.assertEqual(len(res["bills"]), 2)
        bill_advs = {b["adv_id"] for b in res["bills"]}
        self.assertIn(999999, bill_advs)
        self.assertNotIn("ignored_extra", res["bills"][0])

    def test_fetch_day_rejects_bid_anomalies_and_bad_has_more_count(self):
        base_select = {
            "advertiser_ids": [1, 2],
            "page_info": {"page": 1, "total_number": 2, "total_page": 1},
        }

        def run_with_bids(bid_rows, page_info=None):
            def api(path, params):
                if path == "2/agent/advertiser/select":
                    return base_select
                if path == "2/agent/adv/bidding/list/query":
                    pi = page_info or {"count": len(bid_rows), "has_more": 0, "cursor": 0}
                    return {"data": bid_rows, "page_info": pi}
                return {"page_info": {"page": 1, "total_number": 0}, "list": []}

            return qc.fetch_day(self.day, self.agent_id, api)

        with self.assertRaises(qc.CollectError):
            run_with_bids([_make_bid(self.agent_id, 1)])
        with self.assertRaises(qc.CollectError):
            run_with_bids([_make_bid(self.agent_id, 1), _make_bid(self.agent_id, 1)])
        with self.assertRaises(qc.CollectError):
            run_with_bids([_make_bid(self.agent_id, 1), _make_bid(self.agent_id, 3)])
        with self.assertRaises(qc.CollectError):
            run_with_bids([_make_bid(self.agent_id, 1), _make_bid(999999, 2)])
        with self.assertRaises(qc.CollectError):
            run_with_bids([_make_bid(self.agent_id, 1, stat_cost=1000, cash_cost=600, grant_cost=300), _make_bid(self.agent_id, 2)])
        # Bad has_more (2 or "0")
        with self.assertRaises(qc.CollectError):
            run_with_bids([_make_bid(self.agent_id, 1), _make_bid(self.agent_id, 2)], {"count": 2, "has_more": 2, "cursor": 0})
        with self.assertRaises(qc.CollectError):
            run_with_bids([_make_bid(self.agent_id, 1), _make_bid(self.agent_id, 2)], {"count": 2, "has_more": "0", "cursor": 0})
        # count mismatch
        with self.assertRaises(qc.CollectError):
            run_with_bids([_make_bid(self.agent_id, 1), _make_bid(self.agent_id, 2)], {"count": 1, "has_more": 0, "cursor": 0})
        # Empty page with has_more=1
        with self.assertRaises(qc.CollectError):
            run_with_bids([], {"count": 0, "has_more": 1, "cursor": 10})

    def test_fetch_day_rejects_bill_anomalies(self):
        def run_with_bills(bill_rows):
            def api(path, params):
                if path == "2/agent/advertiser/select":
                    return {"advertiser_ids": [1], "page_info": {"page": 1, "total_number": 1, "total_page": 1}}
                if path == "2/agent/adv/bidding/list/query":
                    return {"data": [_make_bid(self.agent_id, 1)], "page_info": {"count": 1, "has_more": 0, "cursor": 0}}
                return {"page_info": {"page": 1, "total_number": len(bill_rows)}, "list": bill_rows}

            return qc.fetch_day(self.day, self.agent_id, api)

        with self.assertRaises(qc.CollectError):
            run_with_bills([_make_bill(999999, self.day, "k1", 1)])
        with self.assertRaises(qc.CollectError):
            run_with_bills([_make_bill(self.agent_id, "2026-12-12", "k1", 1)])
        with self.assertRaises(qc.CollectError):
            run_with_bills([_make_bill(self.agent_id, self.day, "k1", 1), _make_bill(self.agent_id, self.day, "k1", 1)])
        with self.assertRaises(qc.CollectError):
            run_with_bills([_make_bill(self.agent_id, self.day, "k1", 1, cost=100.5)])
        # cost != no_grant_cost + grant_cost
        with self.assertRaises(qc.CollectError):
            run_with_bills([_make_bill(self.agent_id, self.day, "k1", 1, cost=700000, no_grant=600000, grant=0)])


class QcCollectCliAndStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config_path = self.root / "app.json"
        self.agent_path = self.root / "agent.json"
        self.state_dir = self.root / "state"
        self.state_dir.mkdir(mode=0o700)
        self.app_id = 11223344
        self.secret = "SECRET_SENTINEL_XYZ"
        self.agent_id = 88001122
        self.access_token = "ACCESS_TOKEN_SENTINEL_123"
        self.refresh_token = "REFRESH_TOKEN_SENTINEL_456"

        self.config_path.write_text(json.dumps({"app_id": self.app_id, "secret": self.secret}), encoding="utf-8")
        os.chmod(self.config_path, 0o600)
        self.agent_path.write_text(json.dumps({"agent_id": self.agent_id}), encoding="utf-8")
        os.chmod(self.agent_path, 0o600)

        self.now = 1_797_292_800  # 2026-12-15T00:00:00Z -> 2026-12-15 08:00:00 CST
        self._write_tokens(self.access_token, self.refresh_token, self.now + 36000)

        self.qc_profile = op.get_profile("qianchuan")
        self.prof_patch = patch.object(mo, "_PROFILE", self.qc_profile)
        self.prof_patch.start()
        self.addCleanup(self.prof_patch.stop)

        self.now_patch = patch("qc_collect._now", side_effect=lambda: self.now)
        self.now_patch.start()
        self.addCleanup(self.now_patch.stop)

        self.mo_now_patch = patch("marketing_oauth._now", side_effect=lambda: self.now)
        self.mo_now_patch.start()
        self.addCleanup(self.mo_now_patch.stop)

        self.sleep_patch = patch("qc_collect.time.sleep")
        self.sleep_mock = self.sleep_patch.start()
        self.addCleanup(self.sleep_patch.stop)

    def _write_tokens(self, acc, ref, acc_exp):
        tok_path = self.state_dir / "tokens.json"
        tok_path.write_text(
            json.dumps(
                {
                    "app_id": self.app_id,
                    "access_token": acc,
                    "refresh_token": ref,
                    "access_expires_at": acc_exp,
                    "refresh_expires_at": self.now + 86400 * 30,
                    "updated_at": "2026-12-14T00:00:00Z",
                }
            ),
            encoding="utf-8",
        )
        os.chmod(tok_path, 0o600)

    def test_profile_must_be_qianchuan_and_cli_rejects_path_overrides(self):
        mkt = op.get_profile("marketing")
        with patch.object(mo, "_PROFILE", mkt):
            with self.assertRaises(qc.CollectError):
                qc.run_collect(
                    day="2026-12-14",
                    config_path=self.config_path,
                    state_dir=self.state_dir,
                    agent_config_path=self.agent_path,
                    min_request_interval=0,
                )
        for bad_flag in ("--config", "--state-dir", "--agent-config"):
            with self.assertRaises(SystemExit) as cm:
                qc.main([bad_flag, "/tmp/x"])
            self.assertNotEqual(cm.exception.code, 0)

    def test_end_to_end_collect_triggers_month_report_and_html(self):
        day = "2026-12-14"
        day_file = self.state_dir / "days" / f"{day}.json"
        rep_json = self.state_dir / "reports" / "2026-12.json"
        rep_html = self.state_dir / "reports" / "2026-12.html"

        def make_responses(stat_cost=1000, cash_cost=700, reverse_order=False):
            bids = [
                _make_bid(self.agent_id, 1001, stat_cost=stat_cost, cash_cost=cash_cost, grant_cost=300),
                _make_bid(self.agent_id, 1002, stat_cost=0, roi2_cost=0, cash_cost=0, grant_cost=0),
            ]
            if reverse_order:
                bids = list(reversed(bids))
            return [
                FakeResponse(
                    json.dumps(
                        {
                            "code": 0,
                            "data": {
                                "list": [
                                    {
                                        "account_id": self.agent_id,
                                        "account_type": "PLATFORM_ROLE_QIANCHUAN_AGENT",
                                        "is_valid": True,
                                    }
                                ]
                            },
                        }
                    ).encode("utf-8")
                ),
                FakeResponse(
                    json.dumps(
                        {
                            "code": 0,
                            "data": {
                                "advertiser_ids": [1002, 1001] if reverse_order else [1001, 1002],
                                "page_info": {"page": 1, "total_number": 2, "total_page": 1},
                            },
                        }
                    ).encode("utf-8")
                ),
                FakeResponse(
                    json.dumps(
                        {
                            "code": 0,
                            "data": {
                                "data": bids,
                                "page_info": {"count": 2, "has_more": 0, "cursor": 0},
                            },
                        }
                    ).encode("utf-8")
                ),
                FakeResponse(
                    json.dumps(
                        {
                            "code": 0,
                            "data": {
                                "page_info": {"page": 1, "total_number": 1},
                                "list": [_make_bill(self.agent_id, day, "uk-1", 1001, cost=1000000, no_grant=700000, grant=300000, perf=700000)],
                            },
                        }
                    ).encode("utf-8")
                ),
            ]

        with patch("qc_collect.http.client.HTTPSConnection") as https_cls:
            conn = https_cls.return_value
            conn.getresponse.side_effect = make_responses()
            res1 = qc.run_collect(
                day=day,
                config_path=self.config_path,
                state_dir=self.state_dir,
                agent_config_path=self.agent_path,
                min_request_interval=0,
            )
            self.assertEqual(res1["status"], "created")
            self.assertEqual(res1["month"], "2026-12")
            self.assertTrue(day_file.exists())
            self.assertTrue(rep_json.exists())
            self.assertTrue(rep_html.exists())
            self.assertEqual(stat.S_IMODE(day_file.lstat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(rep_json.lstat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(rep_html.lstat().st_mode), 0o600)

            # Reordered same semantic content -> idempotent unchanged, still updates report
            conn.getresponse.side_effect = make_responses(reverse_order=True)
            res2 = qc.run_collect(
                day=day,
                config_path=self.config_path,
                state_dir=self.state_dir,
                agent_config_path=self.agent_path,
                min_request_interval=0,
            )
            self.assertEqual(res2["status"], "unchanged")
            self.assertFalse((self.state_dir / "days" / "history").exists())

            # Corrected data -> updated, old snapshot preserved in history
            conn.getresponse.side_effect = make_responses(stat_cost=1200, cash_cost=900)
            res3 = qc.run_collect(
                day=day,
                config_path=self.config_path,
                state_dir=self.state_dir,
                agent_config_path=self.agent_path,
                min_request_interval=0,
            )
            self.assertEqual(res3["status"], "updated")
            hist_files = list((self.state_dir / "days" / "history").glob(f"{day}.*.json"))
            self.assertEqual(len(hist_files), 1)

            # Subsequent failure must NOT corrupt existing snapshot
            conn.getresponse.side_effect = [FakeResponse(b"", status=302)]
            with self.assertRaises(qc.CollectError):
                qc.run_collect(
                    day=day,
                    config_path=self.config_path,
                    state_dir=self.state_dir,
                    agent_config_path=self.agent_path,
                    min_request_interval=0,
                )
            still_intact = json.loads(day_file.read_text(encoding="utf-8"))
            self.assertEqual(still_intact["bids"][0]["stat_cost"], 1200)

    def test_account_role_rejected_only_account_type_accepted(self):
        with patch("qc_collect.http.client.HTTPSConnection") as https_cls:
            https_cls.return_value.getresponse.return_value = FakeResponse(
                json.dumps(
                    {
                        "code": 0,
                        "data": {
                            "list": [
                                {
                                    "account_id": self.agent_id,
                                    "account_role": "PLATFORM_ROLE_QIANCHUAN_AGENT",
                                    "is_valid": True,
                                }
                            ]
                        },
                    }
                ).encode("utf-8")
            )
            with self.assertRaises(qc.CollectError):
                qc.run_collect(
                    day="2026-12-14",
                    config_path=self.config_path,
                    state_dir=self.state_dir,
                    agent_config_path=self.agent_path,
                    min_request_interval=0,
                )

    def test_rate_limit_two_bounded_backoffs_20_65_and_pacing(self):
        self._write_tokens(self.access_token, self.refresh_token, self.now + 3600)
        new_acc = "NEW_ACCESS_TOKEN_789"
        new_ref = "NEW_REFRESH_TOKEN_012"

        with patch("http.client.HTTPSConnection") as https_cls, patch(
            "qc_collect.time.monotonic", side_effect=[100.0, 100.0, 100.2, 100.2, 102.0, 102.0, 104.0, 104.0, 106.0, 106.0, 108.0, 108.0]
        ):
            https_cls.return_value.getresponse.side_effect = [
                FakeResponse(
                    json.dumps(
                        {
                            "code": 0,
                            "data": {
                                "access_token": new_acc,
                                "refresh_token": new_ref,
                                "expires_in": 86400,
                                "refresh_token_expires_in": 2592000,
                            },
                        }
                    ).encode("utf-8")
                ),
                # Two 40100/429 rate limits -> backoff 20s, then 65s, then 3rd attempt succeeds
                FakeResponse(json.dumps({"code": 40100, "message": "rate limit"}).encode("utf-8")),
                FakeResponse(b"rate-limited", status=429),
                FakeResponse(
                    json.dumps(
                        {
                            "code": 0,
                            "data": {
                                "list": [
                                    {
                                        "account_id": self.agent_id,
                                        "account_type": "PLATFORM_ROLE_QIANCHUAN_AGENT",
                                        "is_valid": True,
                                    }
                                ]
                            },
                        }
                    ).encode("utf-8")
                ),
                FakeResponse(
                    json.dumps(
                        {
                            "code": 0,
                            "data": {
                                "advertiser_ids": [1001],
                                "page_info": {"page": 1, "total_number": 1, "total_page": 1},
                            },
                        }
                    ).encode("utf-8")
                ),
                FakeResponse(
                    json.dumps(
                        {
                            "code": 0,
                            "data": {
                                "data": [_make_bid(self.agent_id, 1001)],
                                "page_info": {"count": 1, "has_more": 0, "cursor": 0},
                            },
                        }
                    ).encode("utf-8")
                ),
                FakeResponse(
                    json.dumps(
                        {"code": 0, "data": {"page_info": {"page": 1, "total_number": 0}, "list": []}}
                    ).encode("utf-8")
                ),
            ]
            res = qc.run_collect(
                day="2026-12-14",
                config_path=self.config_path,
                state_dir=self.state_dir,
                agent_config_path=self.agent_path,
                min_request_interval=1.2,
            )
            self.assertEqual(res["status"], "created")
            sleep_calls = [c.args[0] for c in self.sleep_mock.call_args_list]
            self.assertIn(20, sleep_calls)
            self.assertIn(65, sleep_calls)
            self.assertTrue(any(abs(x - 1.0) < 1e-6 for x in sleep_calls))

    def test_refresh_if_due_mode(self):
        # > 6h remaining -> no refresh
        res_skip = qc.refresh_if_due(config_path=self.config_path, state_dir=self.state_dir)
        self.assertFalse(res_skip["refreshed"])

        # < 6h remaining -> refresh once
        self._write_tokens(self.access_token, self.refresh_token, self.now + 1000)
        with patch("http.client.HTTPSConnection") as https_cls:
            https_cls.return_value.getresponse.return_value = FakeResponse(
                json.dumps(
                    {
                        "code": 0,
                        "data": {
                            "access_token": "REFRESHED_ACC",
                            "refresh_token": "REFRESHED_REF",
                            "expires_in": 86400,
                            "refresh_token_expires_in": 2592000,
                        },
                    }
                ).encode("utf-8")
            )
            res_do = qc.refresh_if_due(config_path=self.config_path, state_dir=self.state_dir)
            self.assertTrue(res_do["refreshed"])
            https_cls.return_value.request.assert_called_once()

    def test_no_secret_or_id_leak_on_error(self):
        with patch("qc_collect.http.client.HTTPSConnection") as qc_https:
            qc_https.return_value.getresponse.return_value = FakeResponse(
                json.dumps({"code": 40001, "message": f"{self.secret} {self.access_token} {self.agent_id}"}).encode(
                    "utf-8"
                )
            )
            with self.assertRaises(qc.CollectError) as ctx:
                qc.run_collect(
                    day="2026-12-14",
                    config_path=self.config_path,
                    state_dir=self.state_dir,
                    agent_config_path=self.agent_path,
                    min_request_interval=0,
                )
            msg = str(ctx.exception)
            self.assertNotIn(self.secret, msg)
            self.assertNotIn(self.access_token, msg)
            self.assertNotIn(str(self.agent_id), msg)


if __name__ == "__main__":
    unittest.main()
