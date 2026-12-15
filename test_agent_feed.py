import unittest

import agent_feed


AGENT_ID = 1001
ADV_1 = "180123456789012345"
ADV_2 = "1709876543210987"
ADV_3 = "1601112223334445"
ADV_OUT = "17555566677788899"
COMP_1 = "280123456789012345"
COMP_2 = "2609876543210987"


def _bid(
    advertiser_id,
    company_id,
    stat_cost,
    roi2_cost,
    cash_cost,
    grant_cost,
    *,
    agent_id=AGENT_ID,
    advertiser_name="Shop A",
    company_name="Customer A",
):
    return {
        "agent_id": agent_id,
        "advertiser_id": int(advertiser_id),
        "advertiser_name": advertiser_name,
        "company_id": int(company_id),
        "company_name": company_name,
        "stat_cost": stat_cost,
        "roi2_cost": roi2_cost,
        "cash_cost": cash_cost,
        "grant_cost": grant_cost,
    }


def _bill(adv_id, company_id, attribution_date, *, first_agent_id=AGENT_ID, **extra):
    row = {
        "adv_id": int(adv_id),
        "company_id": int(company_id),
        "first_agent_id": first_agent_id,
        "attribution_date": attribution_date,
    }
    row.update(extra)
    return row


class TestAgentFeed(unittest.TestCase):
    def test_precision_scope_and_duplicate_guards(self):
        day = "2026-03-01"
        bid = _bid(ADV_1, COMP_1, 210, 180, 200, 10)
        snap = dict(day=day, agent_id=AGENT_ID, bids=[bid, _bid(ADV_2, COMP_2, 0, 0, 0, 0)],
                    bills=[_bill(ADV_1, COMP_2, day), _bill(ADV_OUT, COMP_1, day)])
        data = agent_feed.project([snap], AGENT_ID)
        by_id = {r["advertiser_id"]: r for r in data["days"][day]}
        self.assertEqual(set(by_id), {ADV_1, ADV_2})
        self.assertEqual(by_id[ADV_1], dict(advertiser_id=ADV_1, advertiser_name="Shop A",
            customer="Customer A", company_id=COMP_1, cost_cents=180, bid_cents=210, mismatch=True))
        self.assertEqual(by_id[ADV_2]["cost_cents"], 0)
        self.assertFalse(by_id[ADV_2]["mismatch"])
        for bad in (dict(snap, bids=[bid, bid]), dict(snap, agent_id=9999), dict(snap, bids=[]),
                    dict(snap, bids=[dict(bid, agent_id=9999)]),
                    dict(snap, bills=[_bill(ADV_1, COMP_1, day, first_agent_id=9999)])):
            with self.assertRaises(ValueError):
                agent_feed.project([bad], AGENT_ID)
        for records in ([], [snap, snap]):
            with self.assertRaises(ValueError):
                agent_feed.project(records, AGENT_ID)
        self.assertEqual(agent_feed.daily(data, "2026-03-02")["rows"], [])

    def test_daily_monthly_accumulation_missed_report_and_company_split(self):
        snapshots = [
            {
                "day": "2026-02-28",
                "agent_id": AGENT_ID,
                "bids": [_bid(ADV_1, COMP_1, 1000, 1000, 800, 200, advertiser_name="Alpha", company_name="Cust 1")],
                "bills": [_bill(ADV_1, COMP_1, "2026-02-28")],
            },
            {
                "day": "2026-03-01",
                "agent_id": AGENT_ID,
                "bids": [_bid(ADV_1, COMP_1, 200, 250, 150, 50, advertiser_name="Alpha", company_name="Cust 1")],
                "bills": [_bill(ADV_1, COMP_1, "2026-03-01")],
            },
            {
                "day": "2026-03-02",
                "agent_id": AGENT_ID,
                "bids": [_bid(ADV_1, COMP_2, 500, 500, 500, 0, advertiser_name="Alpha", company_name="Cust 2")],
                "bills": [_bill(ADV_1, COMP_1, "2026-03-02"), _bill(ADV_1, COMP_2, "2026-03-02")],
            },
            {
                "day": "2026-03-05",
                "agent_id": AGENT_ID,
                "bids": [_bid(ADV_1, COMP_1, 300, 300, 200, 100, advertiser_name="Alpha", company_name="Cust 1")],
                "bills": [_bill(ADV_1, COMP_1, "2026-03-05")],
            },
        ]

        feed = agent_feed.project(snapshots, AGENT_ID)

        mid = agent_feed.daily(feed, day="2026-03-01")
        self.assertEqual(mid["source"], "qianchuan_agent")
        self.assertEqual(mid["day"], "2026-03-01")
        self.assertEqual(mid["latest_day"], "2026-03-05")
        self.assertIs(mid["demo"], False)
        self.assertIs(mid["editable"], False)
        self.assertIs(mid["can_post"], False)
        self.assertIs(mid["closed"], False)
        self.assertEqual(len(mid["rows"]), 1)
        self.assertEqual(mid["rows"][0]["month_cost_cents"], 250)
        self.assertEqual(mid["rows"][0]["month_bid_cents"], 200)
        self.assertEqual(mid["rows"][0]["reported_days"], 1)

        day2 = agent_feed.daily(feed, day="2026-03-02")
        self.assertEqual(len(day2["rows"]), 1)
        self.assertEqual(day2["rows"][0]["company_id"], COMP_2)
        self.assertEqual(day2["rows"][0]["month_cost_cents"], 500)
        self.assertEqual(day2["rows"][0]["month_bid_cents"], 500)
        self.assertEqual(day2["rows"][0]["reported_days"], 1)

        latest = agent_feed.daily(feed)
        self.assertEqual(latest["day"], "2026-03-05")
        self.assertEqual(latest["latest_day"], "2026-03-05")
        self.assertEqual(
            latest["rows"],
            [
                {
                    "advertiser_id": ADV_1,
                    "advertiser_name": "Alpha",
                    "company_id": COMP_1,
                    "customer": "Cust 1",
                    "cost_cents": 300,
                    "bid_cents": 300,
                    "mismatch": False,
                    "day": "2026-03-05",
                    "month_cost_cents": 550,
                    "month_bid_cents": 500,
                    "reported_days": 2,
                }
            ],
        )

    def test_directory(self):
        snapshots = [
            {
                "day": "2026-03-01",
                "agent_id": AGENT_ID,
                "bids": [
                    _bid(ADV_1, COMP_1, 100, 100, 100, 0, advertiser_name="Alpha Old", company_name="Cust 1"),
                    _bid(ADV_2, COMP_2, 200, 200, 200, 0, advertiser_name="Beta", company_name="Cust 2"),
                ],
                "bills": [_bill(ADV_1, COMP_1, "2026-03-01"), _bill(ADV_2, COMP_2, "2026-03-01")],
            },
            {
                "day": "2026-03-04",
                "agent_id": AGENT_ID,
                "bids": [_bid(ADV_1, COMP_1, 150, 150, 150, 0, advertiser_name="Alpha New", company_name="Cust 1")],
                "bills": [_bill(ADV_1, COMP_1, "2026-03-04")],
            },
        ]

        feed = agent_feed.project(snapshots, AGENT_ID)
        entries = {e["advertiser_id"]: e for e in agent_feed.directory(feed)}
        self.assertEqual(
            entries,
            {
                ADV_1: {
                    "advertiser_id": ADV_1,
                    "customer": "Cust 1",
                    "company_id": COMP_1,
                    "advertiser_name": "Alpha New",
                    "latest_day": "2026-03-04", "aliases": ["Alpha Old"],
                },
                ADV_2: {
                    "advertiser_id": ADV_2,
                    "customer": "Cust 2",
                    "company_id": COMP_2,
                    "advertiser_name": "Beta",
                    "latest_day": "2026-03-01", "aliases": [],
                },
            },
        )

    def test_rejects_invalid_amounts_with_value_error(self):
        invalid_cases = [
            ("negative_stat", (-100, -100, -100, 0)),
            ("negative_roi2", (100, -1, 100, 0)),
            ("negative_cash", (100, 100, -10, 110)),
            ("negative_grant", (100, 100, 110, -10)),
            ("float_stat", (100.0, 100, 100, 0)),
            ("float_roi2", (100, 100.5, 100, 0)),
            ("float_cash", (100, 100, 50.0, 50)),
            ("float_grant", (100, 100, 50, 50.0)),
            ("bool_true", (True, True, True, False)),
            ("bool_false", (False, False, False, False)),
            ("unclosed", (100, 100, 60, 30)),
        ]
        for label, costs in invalid_cases:
            with self.subTest(label=label):
                snap = [
                    {
                        "day": "2026-03-01",
                        "agent_id": AGENT_ID,
                        "bids": [_bid(ADV_1, COMP_1, *costs)],
                        "bills": [_bill(ADV_1, COMP_1, "2026-03-01")],
                    }
                ]
                with self.assertRaises(ValueError):
                    agent_feed.project(snap, AGENT_ID)


if __name__ == "__main__":
    unittest.main()
