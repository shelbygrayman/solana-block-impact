"""Model version-related getBlock failures from saved Solana block details."""
import argparse
import json
import sys
from collections import Counter
from contextlib import nullcontext

VERSIONS = ("legacy", "0", "1", "2")


def need(ok, message):
    if not ok:
        raise ValueError(message)


def fields(pairs):
    obj = dict(pairs)
    need(len(obj) == len(pairs), "duplicate JSON field")
    return obj


def reject_constant(_):
    raise ValueError("invalid JSON number")


def parse(line):
    return json.loads(line, object_pairs_hook=fields, parse_constant=reject_constant)


def number(x):
    return type(x) is int and 0 <= x < 2**64


def inventory(row):
    """One explicit slot and either a version histogram or a versioned block."""
    need(isinstance(row, dict) and number(row.get("slot")), "invalid or absent slot")
    need("error" not in row and "err" not in row and sum(k in row for k in ("counts", "result", "transactions")) == 1,
         "expected exactly one block source and no RPC error")
    if "counts" in row:
        counts = row["counts"]
        need(isinstance(counts, dict) and set(counts) == set(VERSIONS),
             "expected counts for legacy, 0, 1 and 2")
        need(all(number(n) for n in counts.values()), "invalid count")
        need(number(row.get("total")) and sum(counts.values()) == row["total"],
             "version counts do not sum to total")
        return row["slot"], counts

    block = row.get("result", row)
    need(isinstance(block, dict) and "error" not in block and "err" not in block,
         "missing block or RPC error")
    if "slot" in block:
        need(number(block["slot"]) and block["slot"] == row["slot"], "conflicting slots")
    txs = block.get("transactions")
    need(isinstance(txs, list), "need a full or accounts block containing transactions")
    counts = Counter()
    for tx in txs:
        need(isinstance(tx, dict), "invalid transaction entry")
        v = tx.get("version")
        need(v == "legacy" or (type(v) is int and v in (0, 1, 2)),
             "missing or unsupported transaction version")
        counts[str(v)] += 1
    return row["slot"], counts


def read(stream):
    for line_num, line in enumerate(stream, 1):
        if line.strip():
            try:
                yield inventory(parse(line))
            except (ValueError, RecursionError) as e:
                raise ValueError(f"line {line_num}: {e}") from None


def assess(stream, cap=0, details="full"):
    need(cap is None or (type(cap) is int and cap in (0, 1, 2)), "invalid version ceiling")
    need(details in ("full", "accounts", "signatures", "none"), "invalid details")
    limited = details in ("full", "accounts")
    ceiling = -1 if cap is None else cap
    totals = Counter(dict.fromkeys(VERSIONS, 0))
    seen = set()
    rejected = []
    blocked = unsupported = 0
    for n, counts in read(stream):
        need(n not in seen, f"duplicate slot {n}")
        seen.add(n)
        totals.update(counts)
        bad = sum(counts.get(str(i), 0) for i in range(ceiling + 1, 3)) if limited else 0
        if bad:
            size = sum(counts.values())
            rejected.append(dict(slot=n, above_cap=bad, blocked=size, otherwise_readable=size-bad))
            unsupported += bad
            blocked += size
    need(seen, "no block evidence")
    rejected.sort(key=lambda row: row["slot"])
    return dict(version_cap="omitted" if cap is None else cap, details=details,
                v2_scenario=bool(totals["2"] or cap == 2), versions=dict(totals),
                sampled_blocks=len(seen), transactions=sum(totals.values()),
                rejected_blocks=len(rejected), blocked_transactions=blocked,
                above_cap=unsupported, otherwise_readable=blocked-unsupported,
                first_rejected_slot=rejected[0]["slot"] if rejected else None, rejected=rejected)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", help="JSONL path or - for stdin")
    p.add_argument("--max-version", choices=["omitted", "0", "1", "2"], default="0",
                   help="reader ceiling (default 0). Version 2 is hypothetical.")
    p.add_argument("--details", choices=["accounts", "full", "signatures", "none"], default="full")
    p.add_argument("--json", action="store_true", help="emit the per-slot evidence")
    args = p.parse_args(argv)
    cap = None if args.max_version == "omitted" else int(args.max_version)
    try:
        with (nullcontext(sys.stdin) if args.input == "-" else open(args.input, encoding="utf-8")) as f:
            r = assess(f, cap, args.details)
    except (ValueError, OSError, RecursionError) as exc:
        print("UNRESOLVED", str(exc) if isinstance(exc, ValueError) else "input unavailable",
              file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(r, indent=2))
    else:
        print("getBlock {details} | version cap {version_cap} | {transactions:,} transactions".format(**r))
        if r["v2_scenario"]:
            print("Hypothetical v2 model. Provider and SDK support are untested.")
        print("{rejected_blocks} of {sampled_blocks} blocks rejected by version".format(**r))
        print("{blocked_transactions:,} blocked | {above_cap:,} above cap | "
              "{otherwise_readable:,} otherwise readable".format(**r))
        if r["rejected"]:
            print("First rejected slot", r["first_rejected_slot"])
        if args.details in ("none", "signatures"):
            print("This mode does not return full transaction payloads.")
    return int(bool(r["rejected"]))


if __name__ == "__main__":
    sys.exit(main())
