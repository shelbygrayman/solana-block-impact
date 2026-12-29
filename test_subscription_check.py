import io
import json
import subprocess
import sys
import unittest
from pathlib import Path

from bench_subscription import fixture, message, verify
from subscription_check import assess


V1 = {"UnsupportedTransactionVersion": 1}
STORE = "BlockStoreError"


def run_cli(data, *options):
    script = Path(__file__).with_name("subscription_check.py")
    return subprocess.run([sys.executable, str(script), "-", *options],
                          input=data, text=True, capture_output=True)


class SubscriptionTests(unittest.TestCase):
    def test_version_zero_retry_at_slot_zero(self):
        event = message(0, 0, {"UnsupportedTransactionVersion": 0})
        result = assess(["\n", event, event])
        self.assertEqual(result["retrying_subscriptions"], 1)
        row = result["subscriptions"][0]
        self.assertEqual(row["retry_slot"], 0)
        self.assertEqual(row["delivered"], 0)
        self.assertEqual(row["unresolved"], [
            dict(slot=0, first_line=2, errors=2, store_errors=0, unsupported_versions=[0])])

    def test_separate_ids_and_same_slot_recovery(self):
        result = assess([message(7, 12, V1), message(2, 12, STORE), message(7, 12, V1),
                         message(2, 12, STORE), message(2, 12)])
        self.assertEqual(result["unresolved_slots"], 1)
        recovered, stuck = result["subscriptions"]
        self.assertEqual(recovered["subscription"], 2)
        self.assertEqual(recovered["recovered"], 1)
        self.assertEqual(recovered["unresolved"], [])
        self.assertIsNone(recovered["retry_slot"])
        self.assertEqual(stuck["retry_slot"], 12)
        self.assertEqual(stuck["trailing_errors"], 2)

    def test_later_slot_does_not_repair_earlier_slot(self):
        row = assess([message(1, 4, STORE), message(1, 4, STORE),
                      message(1, 9)])["subscriptions"][0]
        self.assertIsNone(row["retry_slot"])
        self.assertEqual(row["unresolved"][0]["store_errors"], 2)
        self.assertEqual(row["unresolved"][0]["unsupported_versions"], [])
        self.assertEqual(row["highest_slot"], 9)

    def test_late_errors_and_duplicates_are_not_proof_of_a_stall(self):
        row = assess([message(1, 8), message(1, 8), message(1, 2, V1),
                      message(1, 2, STORE)])["subscriptions"][0]
        self.assertEqual(row["delivered"], 2)
        self.assertIsNone(row["retry_slot"])
        self.assertEqual(row["unresolved"][0]["unsupported_versions"], [1])
        self.assertEqual(row["unresolved"][0]["store_errors"], 1)

    def test_different_slot_breaks_streak(self):
        row = assess([message(1, 2, V1), message(1, 3, V1),
                      message(1, 2, V1)])["subscriptions"][0]
        self.assertEqual(row["trailing_errors"], 1)
        self.assertIsNone(row["retry_slot"])
        self.assertEqual(len(row["unresolved"]), 2)

    def test_context_is_not_the_failed_block(self):
        obj = json.loads(message(1, 4, V1))
        obj["params"]["result"]["context"]["slot"] = 99
        report = assess([json.dumps(obj), message(1, 4)])
        self.assertEqual(report["unresolved_slots"], 0)
        self.assertEqual(report["subscriptions"][0]["recovered"], 1)

    def test_invalid_or_ambiguous_evidence(self):
        for invalid in (None, False, -1, 2**64, 1.5, "0"):
            for event in (message(invalid, 1), message(1, invalid),
                          message(1, 0, {"UnsupportedTransactionVersion": invalid})):
                with self.subTest(event=event), self.assertRaises(ValueError):
                    assess([event])
        for err in ({"UnsupportedTransactionVersion": 256}, {"unknown": 1}, {}, "timeout", False):
            with self.subTest(err=err), self.assertRaises(ValueError):
                assess([message(1, 0, err)])
        for bad in ("", "null", "NaN", "[]", '{"x":1,"x":2}', '{"id":1,"result":1}'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                assess(io.StringIO(bad))

    def test_envelope_and_payload_validation(self):
        for level, changes in [
            ("root", {"id": 1}), ("root", {"error": {}}), ("root", {"method": "slotNotification"}),
            ("root", {"jsonrpc": "1.0"}), ("params", {"result": []}),
            ("result", {"context": {"slot": False}}), ("result", {"value": []}),
            ("value", {"block": None}), ("value", {"block": {}}),
            ("value", {"block": {"blockhash": " "}}), ("value", {"err": V1}),
            ("value", {"error": "timeout"}),
        ]:
            obj = json.loads(message(1, 2))
            params = obj["params"]
            result = params["result"]
            target = dict(root=obj, params=params, result=result, value=result["value"])[level]
            target.update(changes)
            with self.subTest(level=level, changes=changes), self.assertRaises(ValueError):
                assess([json.dumps(obj)])

    def test_cli_exit_codes_and_no_payload_output(self):
        ok = run_cli(message(1, 1) + message(1, 9), "--json")
        self.assertEqual(ok.returncode, 0)
        self.assertEqual(json.loads(ok.stdout)["notifications"], 2)
        self.assertNotIn("fixture", ok.stdout)
        failed = run_cli(message(1, 1, STORE))
        self.assertEqual(failed.returncode, 1)
        self.assertIn("Possible stalls 0", failed.stdout)
        bad = run_cli(message(1, 1) + "private content", "--json")
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(bad.stdout, "")
        self.assertIn("line 2", bad.stderr)
        self.assertNotIn("private content", bad.stderr)

    def test_benchmark_outcomes(self):
        verify(assess(fixture()))


if __name__ == "__main__":
    unittest.main()
