"""Offline unit tests for qc_schedule.py."""
import datetime as dt
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import marketing_oauth as mo
import oauth_profile as op
import qc_collect as qc
import qc_schedule as qs


class QcScheduleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state_dir = self.root / "state"
        self.days_dir = self.state_dir / "days"
        self.days_dir.mkdir(parents=True, mode=0o700)
        os.chmod(self.state_dir, 0o700)
        self.start_day_path = self.root / "start-day"
        self.qc_profile = op.get_profile("qianchuan")
        self.prof_patch = patch.object(mo, "_PROFILE", self.qc_profile)
        self.prof_patch.start()
        self.addCleanup(self.prof_patch.stop)

    def _write_start_day(self, text, mode=0o600):
        self.start_day_path.write_text(text, encoding="utf-8")
        os.chmod(self.start_day_path, mode)

    def test_missing_start_day_runs_only_yesterday(self):
        with patch("qc_collect._beijing_today", return_value=dt.date(2026, 12, 14)), patch(
            "qc_collect.run_collect", return_value={"status": "created"}
        ) as mock_collect:
            res = qs.run_schedule(
                state_dir=self.state_dir,
                start_day_path=self.root / "nonexistent-start-day",
                min_request_interval=0,
            )
        self.assertEqual(res["yesterday"], "2026-12-13")
        self.assertEqual(res["backfilled"], [])
        mock_collect.assert_called_once()
        self.assertEqual(mock_collect.call_args.kwargs["day"], "2026-12-13")

    def test_backfill_most_recent_max_two_cross_month_and_respects_start_day(self):
        # Today 2026-12-02 -> yesterday is 2026-12-01.
        # start-day = 2026-11-28. 2026-11-30 already exists.
        # Missing within window >= start-day: 2026-11-29, 2026-11-28 (max 2).
        self._write_start_day("2026-11-28\n")
        (self.days_dir / "2026-11-30.json").write_text("{}", encoding="utf-8")
        called_days = []

        def fake_collect(**kwargs):
            called_days.append(kwargs["day"])
            return {"status": "created"}

        with patch("qc_collect._beijing_today", return_value=dt.date(2026, 12, 2)), patch(
            "qc_collect.run_collect", side_effect=fake_collect
        ):
            res = qs.run_schedule(
                state_dir=self.state_dir,
                start_day_path=self.start_day_path,
                min_request_interval=0,
            )
        self.assertEqual(called_days, ["2026-12-01", "2026-11-29", "2026-11-28"])
        self.assertEqual(
            res["backfilled"],
            [{"day": "2026-11-29", "status": "created"}, {"day": "2026-11-28", "status": "created"}],
        )

    def test_backfill_stops_at_start_day_and_max_two_limit(self):
        # Today 2026-12-14 -> yesterday 2026-12-13.
        # All 6 prior days missing, start-day = 2026-12-12 -> only 2026-12-12 backfilled (never 2026-12-11)
        self._write_start_day("2026-12-12")
        called_days = []

        def fake_collect(**kwargs):
            called_days.append(kwargs["day"])
            return {"status": "created"}

        with patch("qc_collect._beijing_today", return_value=dt.date(2026, 12, 14)), patch(
            "qc_collect.run_collect", side_effect=fake_collect
        ):
            qs.run_schedule(
                state_dir=self.state_dir,
                start_day_path=self.start_day_path,
                min_request_interval=0,
            )
        self.assertEqual(called_days, ["2026-12-13", "2026-12-12"])

        # With start-day earlier (2026-12-01), still capped at max 2 extra (12-12, 12-11)
        self._write_start_day("2026-12-01")
        called_days.clear()
        with patch("qc_collect._beijing_today", return_value=dt.date(2026, 12, 14)), patch(
            "qc_collect.run_collect", side_effect=fake_collect
        ):
            qs.run_schedule(
                state_dir=self.state_dir,
                start_day_path=self.start_day_path,
                min_request_interval=0,
            )
        self.assertEqual(called_days, ["2026-12-13", "2026-12-12", "2026-12-11"])

    def test_error_stops_immediately_without_further_calls(self):
        self._write_start_day("2026-12-01")
        called_days = []

        def fail_on_second(**kwargs):
            called_days.append(kwargs["day"])
            if len(called_days) == 2:
                raise qc.CollectError("上游限流")
            return {"status": "created"}

        with patch("qc_collect._beijing_today", return_value=dt.date(2026, 12, 14)), patch(
            "qc_collect.run_collect", side_effect=fail_on_second
        ):
            with self.assertRaises(qc.CollectError):
                qs.run_schedule(
                    state_dir=self.state_dir,
                    start_day_path=self.start_day_path,
                    min_request_interval=0,
                )
        self.assertEqual(called_days, ["2026-12-13", "2026-12-12"])

        # Yesterday failure does not attempt any backfill
        called_days.clear()
        with patch("qc_collect._beijing_today", return_value=dt.date(2026, 12, 14)), patch(
            "qc_collect.run_collect", side_effect=qc.CollectError("昨天失败")
        ) as mock_y:
            with self.assertRaises(qc.CollectError):
                qs.run_schedule(
                    state_dir=self.state_dir,
                    start_day_path=self.start_day_path,
                    min_request_interval=0,
                )
            mock_y.assert_called_once()

    def test_invalid_start_day_permissions_or_format_rejected(self):
        self._write_start_day("2026-12-01", mode=0o644)
        with patch("qc_collect._beijing_today", return_value=dt.date(2026, 12, 14)), patch(
            "qc_collect.run_collect", return_value={"status": "created"}
        ):
            with self.assertRaises(qs.ScheduleError):
                qs.run_schedule(state_dir=self.state_dir, start_day_path=self.start_day_path, min_request_interval=0)

        self._write_start_day("not-a-date", mode=0o600)
        with patch("qc_collect._beijing_today", return_value=dt.date(2026, 12, 14)), patch(
            "qc_collect.run_collect", return_value={"status": "created"}
        ):
            with self.assertRaises(qs.ScheduleError):
                qs.run_schedule(state_dir=self.state_dir, start_day_path=self.start_day_path, min_request_interval=0)


if __name__ == "__main__":
    unittest.main()
