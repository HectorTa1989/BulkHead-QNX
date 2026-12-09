# SPDX-License-Identifier: Apache-2.0
"""Exact percentiles and the SLO method: deadline = 3 x p99.9 of a quiet baseline, rounded up to 100 us (floor 500)."""
import math


def percentile(sorted_vals, q):
    """Nearest-rank percentile of an ascending list; q in [0, 100]."""
    if not sorted_vals:
        return None
    k = max(1, math.ceil(round(q * len(sorted_vals) / 100.0, 9)))  # round: 99.9/100*1000 is 999.0000000000001
    return sorted_vals[k - 1]


def baseline_stats(samples, duration_s):
    s = sorted(samples)
    return {"duration_s": duration_s, "n": len(s), "p50_us": percentile(s, 50), "p99_us": percentile(s, 99),
            "p999_us": percentile(s, 99.9), "max_us": s[-1] if s else None}


def deadline_from(stats):
    if not stats["n"]:
        raise ValueError("empty baseline")
    return max(500, int(math.ceil(3 * stats["p999_us"] / 100.0)) * 100)


def histogram(samples, bins=24):
    """Log-spaced histogram [{lo_us, hi_us, count}]."""
    if not samples:
        return []
    lo, hi = max(1, min(samples)), max(samples)
    if hi <= lo:
        return [{"lo_us": lo, "hi_us": hi + 1, "count": len(samples)}]
    f = (hi / lo) ** (1.0 / bins)
    edges = [lo * f ** i for i in range(bins + 1)]
    counts = [0] * bins
    for v in samples:
        i = min(bins - 1, int(math.log(max(v, lo) / lo, f)))
        counts[i] += 1
    return [{"lo_us": round(edges[i], 1), "hi_us": round(edges[i + 1], 1), "count": counts[i]} for i in range(bins)]
