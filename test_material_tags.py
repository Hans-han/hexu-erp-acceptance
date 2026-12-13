import unittest

from material_tags import calculate


def row(**changes):
    return dict({"day": "2026-12-01", "account_id": "A1", "material_id": "M1",
                 "cost_cents": 100, "quality": False, "first": False}, **changes)


class MaterialTagsTests(unittest.TestCase):
    def test_dual_tag_counts_once_in_spend_twice_in_rewards(self):
        dual = row(cost_cents=10000000, quality=True, first=True)
        rest = row(material_id="M2", cost_cents=90000000)
        self.assertEqual(calculate([dual, rest, dual.copy()], 100000000), dict(
            total_cents=100000000, rows=2, overlap_cents=10000000,
            quality_cents=10000000, first_cents=10000000,
            quality_bps=1000, first_bps=1000, material_cents=500000))

    def test_distinct_accounts_days_and_single_rounding(self):
        rows = [row(quality=True, cost_cents=10),
                row(first=True, cost_cents=10, day="2026-12-02"),
                row(account_id="A2", cost_cents=980)]
        result = calculate(rows, 1000)
        self.assertEqual(result["rows"], 3)
        self.assertEqual(result["overlap_cents"], 0)
        self.assertEqual(result["material_cents"], 1)

    def test_small_spend_share_must_not_erase_rebate(self):
        result = calculate([row(quality=True), row(material_id="M2", cost_cents=9999900)], 10000000)
        self.assertEqual(result["quality_bps"], 0)
        self.assertEqual(result["material_cents"], 3)

    def test_unknown_and_truthy_strings_block_calculation(self):
        for field in ("quality", "first"):
            for value in (None, 0, 1, "", "False", "未知"):
                with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, "标签"):
                    calculate([row(**{field: value})], 100)
            item = row()
            del item[field]
            with self.assertRaisesRegex(ValueError, "标签"):
                calculate([item], 100)

    def test_reject_conflicting_duplicates(self):
        for duplicate in (row(quality=True), row(first=True), row(cost_cents=0)):
            with self.assertRaisesRegex(ValueError, "冲突"):
                calculate([row(), duplicate], 100)

    def test_zero_needs_evidence_and_has_undefined_shares(self):
        result = calculate([row(cost_cents=0)], 0)
        self.assertEqual(result["material_cents"], 0)
        self.assertIsNone(result["quality_bps"])
        self.assertIsNone(result["first_bps"])
        with self.assertRaises(ValueError):
            calculate([], 0)

    def test_reject_incomplete_or_invalid_data(self):
        for item in (None, row(account_id=" "), row(material_id=""), row(day="2026-02-29"),
                     row(cost_cents=True), row(cost_cents=100.0), row(cost_cents=-1)):
            with self.assertRaises(ValueError):
                calculate([item], 100)
        for total in (100.0, True, 99, 101, 200):
            with self.assertRaises(ValueError):
                calculate([row(), row()], total)
