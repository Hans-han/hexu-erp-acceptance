"""readiness.py 单元测试。"""

from collections import OrderedDict
import copy
import unittest

import readiness


class TestReadinessAssess(unittest.TestCase):
    def _all_true(self, **overrides):
        data = {
            "enterprise_verified": True,
            "app_approved": True,
            "read_scope": True,
            "account_authorized": True,
            "token_valid": True,
            "report_reconciled": True,
        }
        data.update(overrides)
        return data

    def test_ready_when_all_true_without_business_code(self):
        result = readiness.assess(self._all_true())
        self.assertEqual(set(result.keys()), {"status", "step", "message"})
        self.assertEqual(result["status"], "ready")
        self.assertIsNone(result["step"])
        self.assertIsInstance(result["message"], str)
        self.assertTrue(len(result["message"]) > 0)

    def test_ready_when_business_code_is_zero_or_none(self):
        for code in (0, None):
            result = readiness.assess(self._all_true(business_code=code))
            self.assertEqual(result["status"], "ready")
            self.assertIsNone(result["step"])

    def test_zero_or_none_business_code_cannot_prove_reconciled(self):
        for code in (0, None):
            result = readiness.assess(
                self._all_true(report_reconciled=None, business_code=code)
            )
            self.assertEqual(result["status"], "unknown")
            self.assertEqual(result["step"], "report_reconciled")

        facts_missing_reconcile = self._all_true(business_code=0)
        del facts_missing_reconcile["report_reconciled"]
        result = readiness.assess(facts_missing_reconcile)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["step"], "report_reconciled")

    def test_empty_dict_returns_first_unknown(self):
        result = readiness.assess({})
        self.assertEqual(set(result.keys()), {"status", "step", "message"})
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["step"], "enterprise_verified")

    def test_sequential_order_first_false_and_first_unknown(self):
        steps = [
            "enterprise_verified",
            "app_approved",
            "read_scope",
            "account_authorized",
            "token_valid",
            "report_reconciled",
        ]
        for idx, step in enumerate(steps):
            facts_blocked = self._all_true()
            facts_blocked[step] = False
            for later in steps[idx + 1 :]:
                facts_blocked[later] = None
            res_blocked = readiness.assess(facts_blocked)
            self.assertEqual(res_blocked["status"], "blocked")
            self.assertEqual(res_blocked["step"], step)

            facts_unknown = self._all_true()
            facts_unknown[step] = None
            for later in steps[idx + 1 :]:
                facts_unknown[later] = False
            res_unknown = readiness.assess(facts_unknown)
            self.assertEqual(res_unknown["status"], "unknown")
            self.assertEqual(res_unknown["step"], step)

    def test_business_code_40104_blocks_token_valid(self):
        result = readiness.assess(self._all_true(business_code=40104))
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["step"], "token_valid")

        result_from_none = readiness.assess(
            self._all_true(token_valid=None, business_code=40104)
        )
        self.assertEqual(result_from_none["status"], "blocked")
        self.assertEqual(result_from_none["step"], "token_valid")

    def test_business_code_40104_does_not_override_earlier_status(self):
        res_blocked = readiness.assess(
            self._all_true(app_approved=False, business_code=40104)
        )
        self.assertEqual(res_blocked["status"], "blocked")
        self.assertEqual(res_blocked["step"], "app_approved")

        res_unknown = readiness.assess(
            self._all_true(account_authorized=None, business_code=40104)
        )
        self.assertEqual(res_unknown["status"], "unknown")
        self.assertEqual(res_unknown["step"], "account_authorized")

    def test_other_nonzero_business_code_blocks_report_reconciled_without_override(self):
        for code in (1, -1, 50001):
            res = readiness.assess(self._all_true(business_code=code))
            self.assertEqual(res["status"], "blocked")
            self.assertEqual(res["step"], "report_reconciled")

            res_earlier = readiness.assess(
                self._all_true(token_valid=None, business_code=code)
            )
            self.assertEqual(res_earlier["status"], "unknown")
            self.assertEqual(res_earlier["step"], "token_valid")

    def test_missing_token_does_not_infer_enterprise_verified(self):
        result = readiness.assess({"token_valid": False})
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["step"], "enterprise_verified")

        result_verified = readiness.assess(
            {
                "enterprise_verified": True,
                "app_approved": True,
                "read_scope": True,
                "account_authorized": True,
                "token_valid": False,
            }
        )
        self.assertEqual(result_verified["status"], "blocked")
        self.assertEqual(result_verified["step"], "token_valid")

    def test_reject_non_dict_and_dict_subclass(self):
        for invalid in (None, [], (), "{}", 123, OrderedDict()):
            with self.assertRaises(ValueError):
                readiness.assess(invalid)

    def test_reject_unknown_keys_even_when_earlier_step_unknown_or_blocked(self):
        with self.assertRaises(ValueError):
            readiness.assess({"enterprise_verified": None, "unknown_key": True})
        with self.assertRaises(ValueError):
            readiness.assess({"enterprise_verified": False, "extra": 1})

    def test_reject_illegal_types_and_validate_all_fields(self):
        illegal_step_values = (0, 1, "true", "false", [], {})
        for bad_val in illegal_step_values:
            with self.assertRaises(ValueError):
                readiness.assess(
                    {
                        "enterprise_verified": None,
                        "report_reconciled": bad_val,
                    }
                )

        illegal_business_codes = (True, False, "40104", 0.0, 40104.0, [], {})
        for bad_code in illegal_business_codes:
            with self.assertRaises(ValueError):
                readiness.assess(
                    {
                        "enterprise_verified": False,
                        "business_code": bad_code,
                    }
                )

    def test_error_message_does_not_echo_input(self):
        secret_key = "secret_key_xyz_991"
        secret_val = "secret_token_abc_882"
        with self.assertRaises(ValueError) as ctx1:
            readiness.assess({secret_key: True})
        self.assertNotIn(secret_key, str(ctx1.exception))

        with self.assertRaises(ValueError) as ctx2:
            readiness.assess({"token_valid": secret_val})
        self.assertNotIn(secret_val, str(ctx2.exception))

        with self.assertRaises(ValueError) as ctx3:
            readiness.assess({"business_code": secret_val})
        self.assertNotIn(secret_val, str(ctx3.exception))

    def test_does_not_mutate_input_dict(self):
        original = self._all_true(business_code=40104)
        snapshot = copy.deepcopy(original)
        readiness.assess(original)
        self.assertEqual(original, snapshot)

        original_other = {"enterprise_verified": True, "business_code": 500}
        snapshot_other = copy.deepcopy(original_other)
        readiness.assess(original_other)
        self.assertEqual(original_other, snapshot_other)

    def test_business_code_40104_message_wording_and_non_inference(self):
        for token_state in (True, False, None):
            result = readiness.assess(
                self._all_true(token_valid=token_state, business_code=40104)
            )
            self.assertEqual(result["status"], "blocked")
            self.assertEqual(result["step"], "token_valid")
            msg = result["message"]
            self.assertIn("40104", msg)
            self.assertIn("传入", msg)
            self.assertIn("有效性", msg)
            self.assertNotIn("过期", msg)
            self.assertNotIn("重新授权", msg)
            self.assertNotIn("企业", msg)
            self.assertNotIn("认证", msg)

    def test_business_code_40104_with_unknown_earlier_preconditions(self):
        res_only_code = readiness.assess({"business_code": 40104})
        self.assertEqual(res_only_code["status"], "unknown")
        self.assertEqual(res_only_code["step"], "enterprise_verified")

        for step in (
            "enterprise_verified",
            "app_approved",
            "read_scope",
            "account_authorized",
        ):
            facts = self._all_true(business_code=40104)
            facts[step] = None
            res = readiness.assess(facts)
            self.assertEqual(res["status"], "unknown")
            self.assertEqual(res["step"], step)

    def test_ready_message_exact_text(self):
        expected = "所填接入条件均已核对通过。"
        for facts in (
            self._all_true(),
            self._all_true(business_code=0),
            self._all_true(business_code=None),
        ):
            result = readiness.assess(facts)
            self.assertEqual(result["status"], "ready")
            self.assertIsNone(result["step"])
            self.assertEqual(result["message"], expected)


if __name__ == "__main__":
    unittest.main()
