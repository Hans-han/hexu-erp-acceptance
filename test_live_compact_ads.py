"""Contract checks for the authorized compact ad projection, without customer records."""
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import live_compact_ads as compact


def row(aid="9007199254740993", company="7", amount=123):
    return dict(advertiser_id=aid, advertiser_name="广告户", company_id=company,
                customer="甲公司", cost_cents=amount, bid_cents=888,
                mismatch=False, internal_detail="不得投影")


def report():
    return {"version": 1, "agent_id": 4, "days": {
        "2026-07-01": [row(company="2")],
        "2026-07-02": [],
        "2026-07-03": [row(amount=0), row("3", "8", None)]}}


class CompactAdsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)/"daily.json"
        self.path.write_text(json.dumps(report()), encoding="utf-8")
        env = patch.dict(os.environ, ERP_AGENT_FILE=str(self.path), ERP_AGENT_READER="internal",
                         ERP_REBATE_AGENT_ID="4")
        env.start()
        self.addCleanup(env.stop)

    def test_authorization_checked_before_loading(self):
        with patch.object(compact.agent_read, "load") as loader:
            for role, name, demo, scoped in [
                ("viewer", "other", False, False), ("viewer", "internal", True, False),
                ("admin", "ops", False, True), ("customer", "internal", False, False)]:
                with self.subTest(role=role, demo=demo), self.assertRaises(PermissionError):
                    compact.read(dict(name=name, role=role, ad_scoped=scoped), demo)
            with self.assertRaises(PermissionError):
                compact.read(None, False)
            loader.assert_not_called()

    def test_internal_and_admin_get_minimum_fields_and_date_specific_owners(self):
        expected = {"source":"qianchuan_agent", "days":{
            "2026-07-01":[["9007199254740993","广告户","2","甲公司",123,False]],
            "2026-07-02":[],
            "2026-07-03":[["9007199254740993","广告户","7","甲公司",0,False],
                          ["3","广告户","8","甲公司",None,False]]}}
        for role, name in [("viewer","internal"),("admin","ops")]:
            self.assertEqual(compact.read(dict(role=role, name=name), False), expected)
        with patch.dict(os.environ, ERP_REBATE_AGENT_ID="5"), self.assertRaises(ValueError):
            compact.read(dict(role="admin"), False)

    def test_configured_agency_rejects_unattributed_report(self):
        data = report()
        del data["agent_id"]
        self.path.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ValueError):
            compact.read(dict(role="admin"), False)

    def test_reject_duplicate_or_bad_input_without_disclosing_fields(self):
        for invalid in [
            [row(),row(company="9")], [row(amount=False)], [row(amount=-1)],
            [row(amount=3.2)], [row(amount=2**53)], [row(amount=2**53-1),row("2")],
            [row(company="")], [row("0")], [dict(row(), mismatch="false")],
        ]:
            feed = report()
            feed["days"]["2026-07-01"] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(ValueError) as error:
                compact.project(feed)
            self.assertNotIn("9007199254740993",str(error.exception))
        for day in ("2026-02-29", "20261231", "bad"):
            with self.assertRaises(ValueError):
                compact.project(dict(version=1,days={day:[row()]}))

    def test_explicit_flags_and_missing_values(self):
        feed = report()
        record = feed["days"]["2026-07-01"][0]
        record.update(customer="", mismatch=True)
        del record["cost_cents"]
        before = copy.deepcopy(feed)
        projected = compact.project(feed)
        self.assertEqual(projected["days"]["2026-07-01"][0][3:], ["",None,True])
        self.assertEqual(feed,before)
