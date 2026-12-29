"""Compare request-level version checks with looking for a key in each HTTP body."""
import json
import platform
from statistics import median
from time import perf_counter

from request_check import CAP, assess


def body(i):
    def rpc(item, method, target, *options):
        return dict(jsonrpc="2.0", id=item, method=method, params=[target, *options])

    return json.dumps([
        rpc(1, "getTransaction", "redacted"),
        rpc(2, "getTransaction", "redacted", {CAP: 0}),
        rpc(3, "getBlock", i, {CAP: "1"}),
        rpc(4, "getBlock", i, {"transactionDetails": "accounts", CAP: 1}),
        rpc(5, "getBlock", i, {"transactionDetails": "signatures"}),
        rpc(6, "getTransaction", "redacted", {CAP: 1}),
        rpc(7, "getBlock", i, "json"),
        rpc(8, "getSlot", {}),
    ])


def verify(report, size):
    assert report["checked"] == size * 6 and report["failed"] == size * 4
    assert report["counts"] == dict(omitted_cap=2 * size, below_required=size, invalid_cap=size,
                                    compatible=2 * size, exempt=size, ignored=size)


def main():
    lines = [body(i) for i in range(2500)]
    missing_key = sum(CAP not in line for line in lines)
    assert missing_key == 0
    verify(assess(lines), len(lines))
    times = []
    for _ in range(7):
        start = perf_counter()
        report = assess(lines)
        times.append(round(1000 * (perf_counter() - start), 3))
        verify(report, len(lines))
    print(json.dumps(dict(python=platform.python_version(), batches=len(lines),
                          batches_without_key=missing_key, requests=report["requests"],
                          failed=report["failed"], counts=report["counts"],
                          median_ms=median(times), runs_ms=times), indent=2))


if __name__ == "__main__":
    main()
