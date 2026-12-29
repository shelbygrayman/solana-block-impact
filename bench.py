"""Same 1,000 v1 transactions, two distributions, opposite rollout risks."""
import io
import json
import platform
import statistics
import time

from block_impact import assess


def run(clustered):
    data = []
    for n in range(1000):
        ones = (100 if n < 10 else 0) if clustered else 1
        versions = [1] * ones + [0] * (100 - ones)
        data.append(json.dumps({"slot": n, "transactions": [{"version": i} for i in versions]}))
    raw = "\n".join(data)
    times = []
    for i in range(8):
        start = time.perf_counter()
        report = assess(io.StringIO(raw))
        elapsed = (time.perf_counter() - start) * 1000
        if i:
            times.append(round(elapsed, 3))
        found = (report["above_cap"], report["rejected_blocks"], report["blocked_transactions"])
        if found != ((1000, 10, 1000) if clustered else (1000, 1000, 100000)):
            raise RuntimeError("incorrect version impact")
    return dict(above_cap=found[0], rejected=found[1], blocked=found[2],
                median_ms=statistics.median(times), runs_ms=times)


if __name__ == "__main__":
    print(json.dumps(dict(python=platform.python_version(), os=platform.system(),
                          arch=platform.machine(), blocks=1000, transactions=100000,
                          clustered=run(True), spread=run(False)), indent=2))
