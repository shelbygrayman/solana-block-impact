import io
import json
import random
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from block_impact import assess, main


def block(n, versions):
    return {"slot": n, "transactions": [{"version": v} for v in versions]}


def scan(blocks, *args):
    return assess(map(json.dumps, blocks), *args)


class Impact(unittest.TestCase):
    def test_mainnet_counts(self):
        with Path(__file__).with_name("mainnet.jsonl").open() as f:
            r = assess(f)
        self.assertEqual((r["transactions"], r["above_cap"], r["otherwise_readable"]),
                         (1004, 637, 367))
        self.assertEqual(r["rejected_blocks"], 3)
        self.assertFalse(r["v2_scenario"])

    def test_nested_result_and_empty(self):
        rows = [{"slot": 7, "result": block(7, [0, 0, 1])}, block(6, [])]
        self.assertEqual(scan(rows)["first_rejected_slot"], 7)
        self.assertEqual(scan(rows, 1)["rejected_blocks"], 0)

    def test_order_and_versions(self):
        rows = [block(11, [2]), block(7, ["legacy", 0]), block(9, [0, 1])]
        self.assertEqual(scan(rows, None)["first_rejected_slot"], 7)
        self.assertEqual(scan(rows)["first_rejected_slot"], 9)
        self.assertEqual(scan(rows, 1)["first_rejected_slot"], 11)
        self.assertEqual(scan(rows, 2)["blocked_transactions"], 0)
        self.assertTrue(scan(rows, 2)["v2_scenario"])

    def test_modes(self):
        for detail in ("full", "accounts", "none", "signatures"):
            r = scan([block(5, [0, 1])], 0, detail)
            self.assertEqual(r["blocked_transactions"], 2 if detail in ("full", "accounts") else 0)

    def test_bad_inputs(self):
        for rows in ([], [block(1, []), block(1, [0])], [block(True, [1])],
                     [{"slot": 4, "result": None}], [{"slot": 1, "transactions": [{}]}],
                     [{"slot": 1, "result": block(2, [])}], [{"slot": 1, "signatures": []}],
                     [dict(block(1, [1]), error={"code": -32015})],
                     [dict(block(2, []), result=block(2, []))],
                     [{"slot": 2, "counts": {"legacy": 1, "0": 2, "1": 0, "2": 0}, "total": 4}]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                scan(rows)
        for v in ("1", 1.0, True, None, 3, {}, -1):
            with self.assertRaises(ValueError):
                scan([block(1, [v])])

    def test_cli_no_partial_report(self):
        one = json.dumps(block(1, [1]))
        for data, expected in [(one, 1), (json.dumps(block(2, [0])), 0),
                               (one+'\n{"slot":3,"slot":1,"transactions":[]}', 2),
                               (one+'\nnot json', 2)]:
            out = io.StringIO()
            with patch("sys.stdin", io.StringIO(data)), redirect_stdout(out), redirect_stderr(io.StringIO()):
                self.assertEqual(main(["-", "--json"]), expected)
            self.assertEqual(bool(out.getvalue()), expected != 2)

    def test_randomized_reference(self):
        rng = random.Random(29)
        for _ in range(200):
            versions = [[rng.choice(["legacy", 0, 1, 2]) for _ in range(rng.randrange(9))]
                        for _ in range(12)]
            cap = rng.choice([None, 0, 1, 2])
            supported = ["legacy"] + ([] if cap is None else list(range(cap+1)))
            bad = [idx for idx, vs in enumerate(versions) if any(v not in supported for v in vs)]
            r = scan([block(i, vs) for i, vs in enumerate(versions)], cap)
            self.assertEqual([item["slot"] for item in r["rejected"]], bad)
            self.assertEqual(r["otherwise_readable"],
                             sum(v in supported for i in bad for v in versions[i]))


if __name__ == "__main__":
    unittest.main()
