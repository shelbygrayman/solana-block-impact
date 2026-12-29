"""Find unresolved blockSubscribe errors and repeated retries in a JSONL capture."""
import argparse
import json
import sys
from collections import defaultdict
from contextlib import nullcontext
from dataclasses import dataclass, field

from block_impact import need, number, parse


def update(row):
    need(isinstance(row, dict) and row.get("jsonrpc") == "2.0"
         and row.get("method") == "blockNotification"
         and not {"id", "error", "result"}.intersection(row), "expected a blockNotification")
    params = row.get("params")
    need(isinstance(params, dict) and "error" not in params
         and number(params.get("subscription")), "invalid subscription")
    result = params.get("result")
    need(isinstance(result, dict) and "error" not in result, "invalid result")
    context = result.get("context")
    need(isinstance(context, dict) and number(context.get("slot")), "invalid context slot")
    value = result.get("value")
    need(isinstance(value, dict) and number(value.get("slot"))
         and "error" not in value and "block" in value and "err" in value, "incomplete block update")
    block, err = value["block"], value["err"]
    if err is None:
        need(isinstance(block, dict) and isinstance(block.get("blockhash"), str)
             and block["blockhash"].strip(), "success requires a block with a blockhash")
    else:
        need(block is None, "conflicting block and error")
        if err != "BlockStoreError":
            need(isinstance(err, dict) and set(err) == {"UnsupportedTransactionVersion"},
                 "unknown block error")
            version = err["UnsupportedTransactionVersion"]
            need(number(version) and version <= 255, "invalid unsupported version")
    return params["subscription"], value["slot"], err


@dataclass
class Failure:
    first_line: int
    errors: int = 0
    store_errors: int = 0
    versions: set = field(default_factory=set)

    def record(self, error):
        self.errors += 1
        if error == "BlockStoreError":
            self.store_errors += 1
        else:
            self.versions.add(error["UnsupportedTransactionVersion"])


@dataclass
class Subscription:
    delivered: int = 0
    highest_slot: int | None = None
    errors: int = 0
    recovered: int = 0
    pending: dict = field(default_factory=dict)
    tail_slot: int | None = None
    tail_count: int = 0

    def observe(self, slot, error, line):
        if error is None:
            self.delivered += 1
            if self.highest_slot is None or slot > self.highest_slot:
                self.highest_slot = slot
            if self.pending.pop(slot, None) is not None:
                self.recovered += 1
            self.tail_slot, self.tail_count = None, 0
            return

        self.errors += 1
        if slot not in self.pending:
            self.pending[slot] = Failure(line)
        self.pending[slot].record(error)
        self.tail_count = self.tail_count + 1 if slot == self.tail_slot else 1
        self.tail_slot = slot

    def report(self, sid):
        # Two consecutive failures at the end are a signal, not proof of a permanent stall.
        retrying = self.tail_count >= 2 and (
            self.highest_slot is None or self.tail_slot > self.highest_slot)
        unresolved = [
            dict(slot=slot, first_line=f.first_line, errors=f.errors,
                 store_errors=f.store_errors, unsupported_versions=sorted(f.versions))
            for slot, f in sorted(self.pending.items())
        ]
        return dict(subscription=sid, delivered=self.delivered, highest_slot=self.highest_slot,
                    errors=self.errors, recovered=self.recovered, unresolved=unresolved,
                    retry_slot=self.tail_slot if retrying else None,
                    trailing_errors=self.tail_count)


def assess(stream):
    subscriptions = defaultdict(Subscription)
    for line_number, line in enumerate(stream, 1):
        if not line.strip():
            continue
        try:
            sid, slot, err = update(parse(line))
        except (ValueError, RecursionError) as exc:
            raise ValueError(f"line {line_number}: {exc}") from None
        subscriptions[sid].observe(slot, err, line_number)
    need(subscriptions, "no block notifications")
    rows = [s.report(sid) for sid, s in sorted(subscriptions.items())]
    return dict(notifications=sum(s.delivered + s.errors for s in subscriptions.values()),
                unresolved_slots=sum(len(s.pending) for s in subscriptions.values()),
                retrying_subscriptions=sum(r["retry_slot"] is not None for r in rows),
                subscriptions=rows)


def render(report):
    print("Notifications {notifications:,} | Unresolved pairs {unresolved_slots:,}"
          " | Possible stalls {retrying_subscriptions:,}".format(**report))
    for row in report["subscriptions"]:
        print("Subscription {subscription} | {delivered} delivered | {errors} errors | "
              "{recovered} recovered".format(**row))
        if row["retry_slot"] is not None:
            print("  Possible stall at slot {retry_slot} after {trailing_errors} consecutive errors"
                  .format(**row))
        for failure in row["unresolved"]:
            print("  Slot {slot} (line {first_line}) | Errors {errors} | "
                  "Storage errors {store_errors} | Unsupported versions {unsupported_versions}"
                  .format(**failure))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="one connection's block notifications in JSONL, or - for stdin")
    parser.add_argument("--json", action="store_true", help="print a machine-readable report")
    args = parser.parse_args(argv)
    try:
        source = nullcontext(sys.stdin) if args.input == "-" else open(args.input, encoding="utf-8")
        with source as stream:
            report = assess(stream)
    except (ValueError, OSError) as exc:
        print("UNRESOLVED", str(exc) if isinstance(exc, ValueError) else "input unavailable",
              file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        render(report)
    return int(bool(report["unresolved_slots"]))


if __name__ == "__main__":
    sys.exit(main())
