"""Exercise the live probe entirely offline."""
import io
import tempfile
import unittest
from pathlib import Path
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch
from urllib.error import HTTPError

import live_compare as live
from block_impact import read


class Probe(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.samples = dict(read(live.SAMPLE.read_text().splitlines()))

    def rpc(self, params):
        n, opts = params
        self.assertEqual(opts["commitment"], "finalized")
        cap, detail = opts["maxSupportedTransactionVersion"], opts["transactionDetails"]
        self.calls.append((n, cap, detail))
        env = dict(jsonrpc="2.0", id=1)
        if detail == "full" and cap == 0:
            return dict(env, error={"code": -32015})
        versions = [v for v, count in self.samples[n].items() for _ in range(count)]
        # Use a fixed width identifier with an unambiguous decimal suffix.
        sigs = ["2" * 80 + str(i).translate(str.maketrans("0123456789","ABCDEFGHJK")).rjust(8,"1")
                for i in range(len(versions))]
        block = dict(blockhash=live.HASHES[n])
        if detail == "signatures":
            block["signatures"] = sigs
        else:
            block["transactions"] = [dict(version=v if v == "legacy" else int(v),
                                         transaction=dict(message={}, signatures=[sig]))
                                     for v, sig in zip(versions, sigs)]
        return dict(env, result=block)

    def test_nine_calls(self):
        rows = live.compare(self.rpc)
        self.assertTrue(all(r["agrees"] for r in rows))
        self.assertEqual(len(self.calls), 9)
        self.assertEqual(sum(r["total"] for r in rows), 1004)
        self.assertIn("367 legacy or v0", live.report(rows))

    def test_success_at_lower_cap_is_a_disagreement(self):
        def accepts(params):
            n, cfg = params
            if cfg["transactionDetails"] == "full":
                cfg["maxSupportedTransactionVersion"] = 1
            return self.rpc([n, cfg])
        rows = live.compare(accepts)
        self.assertTrue(all(not r["agrees"] and not r["rejected"] for r in rows))

    def test_errors_do_not_count_as_version_rejections(self):
        for kwargs in (dict(result=None), dict(error={"code": -32009}),
                       dict(error={"code": 429}), dict(error={"code": "-32015"}),
                       dict(error={"code": -32015}, result=None), dict(result={}),
                       dict(id=True, error={"code": -32015})):
            env = dict(jsonrpc="2.0", id=1)
            env.update(kwargs)
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                live.request(lambda _: env, 487294674, 0, "full")

    def test_control_missing_or_reordered(self):
        def changed(params):
            msg = self.rpc(params)
            if params[1]["transactionDetails"] == "signatures":
                msg["result"]["signatures"].reverse()
            return msg
        with self.assertRaisesRegex(ValueError, "signature mismatch"):
            live.compare(changed)
        with self.assertRaisesRegex(ValueError, "v1 reference"):
            live.compare(lambda _: dict(jsonrpc="2.0", id=1, error={"code": -32015}))

    def test_duplicate_ids(self):
        with self.assertRaises(ValueError):
            live.ids(["2"*88]*2)

    def test_wrong_hash(self):
        def changed(params):
            msg = self.rpc(params)
            msg["result"]["blockhash"] = "wrong"
            return msg
        with self.assertRaisesRegex(ValueError, "different block"):
            live.compare(changed)

    def test_wrong_versions(self):
        def changed(params):
            msg = self.rpc(params)
            msg["result"]["transactions"][0]["version"] = 1
            return msg
        with self.assertRaisesRegex(ValueError, "sample differs"):
            live.compare(changed)

    def test_unresolved_cli_has_no_summary(self):
        with patch.object(live, "compare", side_effect=ValueError("unavailable")), \
             redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
            self.assertEqual(live.main(), 2)
            self.assertEqual(out.getvalue(), "")

    def test_signatures_control_rejected(self):
        def changed(params):
            if params[1]["transactionDetails"] == "signatures":
                return dict(jsonrpc="2.0", id=1, error={"code": -32015})
            return self.rpc(params)
        rows = live.compare(changed)
        self.assertTrue(all(not r["agrees"] and not r["control"] for r in rows))

    def test_manual_summary_and_disagreement_exit(self):
        rows = live.compare(self.rpc)
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "summary.md"
            for code in (0, 1):
                rows[0]["agrees"] = code == 0
                with patch.dict(live.os.environ, GITHUB_STEP_SUMMARY=str(output)), \
                     patch.object(live, "compare", return_value=rows), redirect_stdout(io.StringIO()):
                    self.assertEqual(live.main(), code)
                self.assertIn(f"{3-code}/3 predictions", output.read_text())

    def test_transport_rejects_oversized_responses(self):
        with patch.object(live, "build_opener") as opener, patch.object(live, "MAX_BYTES", 10):
            response = opener.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b"a" * 11
            with self.assertRaisesRegex(ValueError, "too large"):
                live.fetch([])

    def test_429_retries_are_bounded(self):
        with patch.object(live, "build_opener") as opener, patch.object(live.time, "sleep"):
            opener.return_value.open.side_effect = HTTPError(live.RPC, 429, "slow", {}, None)
            with self.assertRaisesRegex(ValueError, "429"):
                live.fetch([])
            self.assertEqual(opener.return_value.open.call_count, 3)


if __name__ == "__main__":
    unittest.main()
