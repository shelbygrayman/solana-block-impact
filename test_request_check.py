import io
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import live_compare

from bench_requests import body, verify
from request_check import CAP, assess


def request(*config, method="getTransaction", target="private-signature"):
    return dict(jsonrpc="2.0", id="private-id", method=method, params=[target, *config])


def cli(text, *options):
    return subprocess.run([sys.executable, str(Path(__file__).with_name("request_check.py")),
                           "-", *options], input=text, capture_output=True, text=True)


class RequestCheckTests(unittest.TestCase):
    def test_mixed_batch_and_physical_lines(self):
        batch = [request({CAP: 1}), request({CAP: 0}), request("jsonParsed"), request()]
        report = assess(["\n", json.dumps(batch), json.dumps(request({CAP: 1}))])
        self.assertEqual(report["requests"], 5)
        self.assertEqual(report["failed"], 3)
        self.assertEqual([(r["line"], r["item"], r["issue"]) for r in report["findings"]],
                         [(2, 2, "below_required"), (2, 3, "omitted_cap"), (2, 4, "omitted_cap")])

    def test_exact_json_integer_required(self):
        for value in ("1", 1.0, False, True, None, -1, 2, [], {}):
            with self.subTest(value=value):
                result = assess([json.dumps(request({CAP: value}))])
                self.assertEqual(result["counts"], {"invalid_cap": 1})

    def test_version_policy_matrix(self):
        for required, decoder, expected in [
            (0, 0, ["omitted_cap", "compatible", "above_decoder"]),
            (0, 1, ["omitted_cap", "compatible", "compatible"]),
            (1, 1, ["omitted_cap", "below_required", "compatible"]),
        ]:
            for params, outcome in zip([{}, {CAP: 0}, {CAP: 1}], expected):
                report = assess([json.dumps(request(params))], required, decoder)
                self.assertEqual(report["counts"], {outcome: 1})
        for args in ((1, 0), (-1, 1), (0, True), (0, 1, -1)):
            with self.assertRaises(ValueError):
                assess([body(0)], *args)

    def test_block_details_and_shorthand(self):
        calls = [request({"transactionDetails": d}, method="getBlock", target=0)
                 for d in ("full", "accounts", "signatures", "none")]
        calls += [request("base64", method="getBlock", target=4),
                  request({"transactionDetails": "none", CAP: False}, method="getBlock", target=3)]
        result = assess([json.dumps(calls)])
        self.assertEqual(result["counts"], {"omitted_cap": 3, "exempt": 2, "invalid_cap": 1})
        self.assertEqual(result["failed"], 4)

    def test_no_green_result_for_irrelevant_capture(self):
        for raw in ("", "\n", json.dumps(request(method="getSlot")),
                    json.dumps(request({"transactionDetails": "signatures"},
                                       method="getBlock", target=8))):
            with self.assertRaises(ValueError):
                assess([raw])

    def test_invalid_envelopes_and_config(self):
        cases = [[], [None], {}, None, request(None), request("bad"), request({}, {}),
                 request(method="getBlock", target=True), request(target=" "),
                 request({"transactionDetails": "none"}), request() | {CAP: 1},
                 request() | {"result": {}}, request() | {"error": {}},
                 request({"transactionDetails": 0}, method="getBlock", target=0)]
        for invalid in cases:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                assess([body(1), json.dumps(invalid)])
        for invalid in ('{"a":1,"a":2}', 'NaN', '[[{}]]', '{'):
            with self.assertRaises(ValueError):
                assess([body(1), invalid])

    def test_benchmark_counts_and_bounded_examples(self):
        report = assess((body(i) for i in range(50)), limit=3)
        verify(report, 50)
        self.assertEqual(len(report["findings"]), 3)
        self.assertEqual(report["truncated"], 197)
        self.assertEqual(assess([body(0)], limit=0)["failed"], 4)

    def test_serialized_probe_requests_without_network(self):
        captured = []

        def respond(req, timeout):
            captured.append(req.data.decode())
            reply = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32015}}
            return io.BytesIO(json.dumps(reply).encode())

        with patch("live_compare.build_opener") as factory:
            factory.return_value.open.side_effect = respond
            for slot in live_compare.HASHES:
                for cap, details in [(1, "full"), (0, "signatures"), (0, "full")]:
                    live_compare.request(live_compare.fetch, slot, cap, details)
        report = assess(captured)
        self.assertEqual(report["counts"], {"compatible": 3, "exempt": 3, "below_required": 3})
        self.assertEqual([r["line"] for r in report["findings"]], [3, 6, 9])

    def test_cli_exit_codes_no_payload_or_partial_report(self):
        good = cli(json.dumps(request({CAP: 0})), "--require-version", "0", "--decoder-max", "0")
        self.assertEqual(good.returncode, 0, good.stderr)
        failed = cli(json.dumps(request()), "--json")
        self.assertEqual(failed.returncode, 1)
        self.assertEqual(json.loads(failed.stdout)["failed"], 1)
        self.assertNotIn("private", failed.stdout + failed.stderr)
        bad = cli(body(1) + "\n" + json.dumps([request(), request("private")]), "--json")
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(bad.stdout, "")
        self.assertIn("line 2, item 2", bad.stderr)
        self.assertNotIn("private", bad.stderr)


if __name__ == "__main__":
    unittest.main()
