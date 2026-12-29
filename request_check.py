"""Check outgoing getBlock and getTransaction requests against a version policy."""
import argparse
import json
import sys
from collections import Counter
from contextlib import nullcontext

from block_impact import need, number, parse

CAP = "maxSupportedTransactionVersion"
ENCODINGS = ("json", "jsonParsed", "base58", "base64", "binary")
METHODS = ("getBlock", "getTransaction")


def classify(call, required, decoder):
    """Return a controlled label. Never copy request IDs, signatures or user text."""
    need(isinstance(call, dict) and call.get("jsonrpc") == "2.0"
         and not {"result", "error"}.intersection(call), "expected a JSON-RPC request")
    method = call.get("method")
    need(isinstance(method, str) and method.strip(), "missing RPC method")
    if method not in METHODS:
        return "ignored"
    args = call.get("params")
    need(isinstance(args, list) and len(args) in (1, 2), "expected target and optional config")
    if method == "getBlock":
        need(number(args[0]), "expected a numeric slot")
    else:
        need(isinstance(args[0], str) and args[0].strip(), "expected a signature string")
    config = args[1] if len(args) == 2 else {}
    if isinstance(config, str):
        need(config in ENCODINGS, "unknown shorthand encoding")
        config = {}
    need(isinstance(config, dict), "expected a config object")
    need(CAP not in call and "transactionDetails" not in call,
         "version and detail settings belong in params[1]")
    need(method == "getBlock" or "transactionDetails" not in config,
         "transactionDetails is only supported for getBlock")
    details = config.get("transactionDetails", "full")
    need(details in ("full", "accounts", "signatures", "none"), "invalid transactionDetails")

    if CAP in config and (type(config[CAP]) is not int or config[CAP] not in (0, 1)):
        return "invalid_cap"
    if details in ("signatures", "none"):
        return "exempt"
    if CAP not in config:
        return "omitted_cap"
    if config[CAP] < required:
        return "below_required"
    if config[CAP] > decoder:
        return "above_decoder"
    return "compatible"


def assess(stream, required=1, decoder=1, limit=20):
    need(type(required) is int and type(decoder) is int and 0 <= required <= decoder <= 1,
         "required version must not exceed the decoder ceiling (0 or 1)")
    need(type(limit) is int and limit >= 0, "invalid finding limit")
    counts = Counter()
    findings = []
    for line_no, line in enumerate(stream, 1):
        if not line.strip():
            continue
        location = f"line {line_no}"
        try:
            data = parse(line)
            batch = data if isinstance(data, list) else [data]
            need(batch, "empty batch")
            for pos, call in enumerate(batch, 1):
                location = f"line {line_no}, item {pos}"
                status = classify(call, required, decoder)
                counts[status] += 1
                if status not in ("compatible", "exempt", "ignored") and len(findings) < limit:
                    findings.append(dict(line=line_no, item=pos, method=call["method"], issue=status))
        except (ValueError, RecursionError) as exc:
            raise ValueError(f"{location}: {exc}") from None
    checked = sum(counts.values()) - counts["ignored"] - counts["exempt"]
    need(checked, "no version-sensitive requests or invalid caps found")
    failed = checked - counts["compatible"]
    return dict(required=required, decoder_max=decoder, requests=sum(counts.values()),
                checked=checked, failed=failed, counts=dict(counts),
                findings=findings, truncated=failed - len(findings))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="JSONL request bodies or - for stdin")
    parser.add_argument("--require-version", type=int, choices=(0, 1), default=1,
                        help="highest version the app needs to read (default 1)")
    parser.add_argument("--decoder-max", type=int, choices=(0, 1), default=1,
                        help="highest version the app can decode (default 1)")
    parser.add_argument("--limit", type=int, default=20, help="maximum findings shown (default 20)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        source = nullcontext(sys.stdin) if args.input == "-" else open(args.input, encoding="utf-8")
        with source as stream:
            report = assess(stream, args.require_version, args.decoder_max, args.limit)
    except (ValueError, OSError) as exc:
        print("UNRESOLVED", str(exc) if isinstance(exc, ValueError) else "input unavailable",
              file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("Requests {requests:,} | Checked {checked:,} | Failed {failed:,} | "
              "Required v{required} | Decoder v{decoder_max}".format(**report))
        for item in report["findings"]:
            print("Line {line}, item {item} | {method} | {issue}".format(**item))
        if report["truncated"]:
            print("Additional findings", report["truncated"])
    return int(report["failed"] > 0)


if __name__ == "__main__":
    sys.exit(main())
