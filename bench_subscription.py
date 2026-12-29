"""Synthetic blockNotification benchmark. No network or transaction data."""
import json
import platform
import statistics
import time

from subscription_check import assess


def message(sid, slot, err=None):
    block = {"blockhash": f"fixture{slot}"} if err is None else None
    value = dict(slot=slot, block=block, err=err)
    result = dict(context=dict(slot=slot), value=value)
    return json.dumps(dict(jsonrpc="2.0", method="blockNotification",
                           params=dict(subscription=sid, result=result))) + "\n"


def fixture():
    # Every subscription emits 100 messages, even the ones that stop advancing.
    version_error = {"UnsupportedTransactionVersion": 1}
    for i in range(100):
        for sid in range(100):
            if sid < 25 and i >= 50:
                yield message(sid, 50, version_error)
            elif sid < 50 and i in (50, 51, 52):
                yield message(sid, 50, version_error if i < 52 else None)
            elif 50 <= sid < 75 and i == 99:
                yield message(sid, i, "BlockStoreError")
            else:
                yield message(sid, i)


def verify(report):
    rows = report["subscriptions"]
    assert len(rows) == 100 and report["notifications"] == 10_000
    assert report["unresolved_slots"] == 50 and report["retrying_subscriptions"] == 25
    for row in rows:
        sid = row["subscription"]
        assert row["delivered"] + row["errors"] == 100
        assert row["retry_slot"] == (50 if sid < 25 else None)
        assert row["recovered"] == int(25 <= sid < 50)
        assert [item["slot"] for item in row["unresolved"]] == (
            [50] if sid < 25 else [99] if 50 <= sid < 75 else [])


def main():
    lines = list(fixture())
    verify(assess(lines))
    times = []
    for _ in range(7):
        start = time.perf_counter()
        report = assess(lines)
        times.append(round((time.perf_counter() - start) * 1000, 3))
        verify(report)
    print(json.dumps(dict(python=platform.python_version(), notifications=len(lines),
                          unresolved_slots=report["unresolved_slots"],
                          retrying_subscriptions=report["retrying_subscriptions"],
                          median_ms=statistics.median(times), runs_ms=times), indent=2))


if __name__ == "__main__":
    main()
