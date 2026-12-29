"""Compare modeled getBlock results with three fixed slots on public Solana mainnet."""
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from block_impact import assess, inventory, need, parse, read

RPC = "https://api.mainnet.solana.com"
SAMPLE = Path(__file__).with_name("mainnet.jsonl")
HASHES = {
    487294674: "ncs66iTF4xwbSgwZdGoa7tMnrWMsHpY3UtuHkgU8o27",
    487294675: "2otKqef3KSh3UF2yBvB9FF421Br1qE3GUWh7vrhZMLdn",
    487294676: "3t1jm9gGTTyRfkAoAoPkditxeXS8qy4XKKCyKJ46ygJV",
}
MAX_BYTES = 32 * 1024 * 1024
SIGNATURE = re.compile(r"[1-9A-HJ-NP-Za-km-z]{64,88}")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(params):
    data = json.dumps(dict(jsonrpc="2.0", method="getBlock", id=1, params=params)).encode()
    req = Request(RPC, data, {"Content-Type": "application/json"})
    for delay in (0, 5, 12):
        time.sleep(delay)
        try:
            with build_opener(NoRedirect).open(req, timeout=15) as response:
                raw = response.read(MAX_BYTES + 1)
        except HTTPError as exc:
            if exc.code == 429 and delay != 12:
                continue
            raise ValueError(f"HTTP {exc.code}") from None
        need(len(raw) <= MAX_BYTES, "response too large")
        return parse(raw)


def request(call, slot, cap, details):
    config = dict(commitment="finalized", encoding="json", transactionDetails=details,
                  maxSupportedTransactionVersion=cap, rewards=False)
    reply = call([slot, config])
    need(isinstance(reply, dict) and reply.get("jsonrpc") == "2.0"
         and type(reply.get("id")) is int and reply["id"] == 1
         and ("error" in reply) != ("result" in reply), "invalid RPC envelope")
    if "error" in reply:
        code = reply["error"]["code"]
        need(type(code) is int, "invalid RPC error")
        need(code == -32015, f"RPC {code} at slot {slot}")
        return None
    block = reply["result"]
    need(isinstance(block, dict) and block.get("blockhash") == HASHES[slot],
         f"missing or different block at {slot}")
    return block


def ids(values):
    need(isinstance(values, list) and values and all(
        isinstance(s, str) and SIGNATURE.fullmatch(s) for s in values), "invalid signatures")
    need(len(set(values)) == len(values), "duplicate signature")
    return values


def check_full(slot, block, counts):
    _, found = inventory(dict(slot=slot, result=block))
    need(all(found[k] == v for k, v in counts.items()), f"sample differs at {slot}")
    signatures = []
    for entry in block["transactions"]:
        tx = entry["transaction"]
        need(isinstance(tx.get("message"), dict), "expected a full JSON transaction")
        signatures.append(ids(tx["signatures"])[0])
    return ids(signatures)


def compare(call=fetch):
    lines = SAMPLE.read_text(encoding="utf-8").splitlines()
    model = assess(lines, cap=0)
    expected = {r["slot"] for r in model["rejected"]}
    samples = dict(read(lines))
    need(samples.keys() == HASHES.keys(), "expected the pinned mainnet sample")
    rows = []
    for slot, counts in samples.items():
        reference = request(call, slot, 1, "full")
        need(reference is not None, f"v1 reference unavailable at {slot}")
        signatures = check_full(slot, reference, counts)
        control = request(call, slot, 0, "signatures")
        control_ok = control is not None
        if control_ok:
            need(ids(control["signatures"]) == signatures, f"signature mismatch at {slot}")
        lower = request(call, slot, 0, "full")
        if lower is not None:
            need(check_full(slot, lower, counts) == signatures, f"payload ID mismatch at {slot}")
        rejected = lower is None
        rows.append(dict(slot=slot, total=len(signatures), v1=counts["1"],
                         control=control_ok, rejected=rejected,
                         agrees=control_ok and rejected == (slot in expected)))
    return rows


def report(rows):
    matches = sum(r["agrees"] for r in rows)
    lines = ["## Solana Block Impact", "",
             f"**{matches}/{len(rows)} predictions matched both controls** · "
             f"{sum(r['total'] for r in rows):,} transactions · finalized mainnet blocks", "",
             "| Slot | v1 transactions | Full cap 1 | IDs only cap 0 | Full cap 0 |",
             "| ---: | ---: | ---: | ---: | ---: |"]
    for r in rows:
        control = r["total"] if r["control"] else "-32015"
        lower = "-32015" if r["rejected"] else r["total"]
        lines.append(f"| {r['slot']} | {r['v1']} | {r['total']} | {control} | {lower} |")
    blocked = sum(r["total"] for r in rows if r["rejected"])
    older = sum(r["total"] - r["v1"] for r in rows if r["rejected"])
    lines.extend(["", f"**{blocked:,} transactions in rejected full v0 reads**, "
                  f"including {older:,} legacy or v0 transactions.", "",
                  "Cells show returned row counts or RPC error codes. "
                  "One public endpoint, three fixed slots. No writes."])
    return "\n".join(lines)


def main():
    try:
        rows = compare()
        summary = report(rows)
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
                print(summary, file=f)
    except (ValueError, OSError, TypeError, KeyError, RecursionError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else "invalid or unavailable evidence"
        print("UNRESOLVED", reason, file=sys.stderr)
        return 2
    print(summary)
    return int(not all(r["agrees"] for r in rows))


if __name__ == "__main__":
    sys.exit(main())
