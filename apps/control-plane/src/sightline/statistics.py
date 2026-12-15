"""Paired, deterministic quality checks. No scientific runtime required in the API."""

from collections import defaultdict
from decimal import Decimal
from math import comb, sqrt


def wilson(successes, n):
    """Two-sided 95% Wilson score interval for a single binary accuracy."""
    z = 1.959963984540054
    p = successes / n
    center = p + z * z / (2 * n)
    radius = z * sqrt((p * (1 - p) + z * z / (4 * n)) / n)
    scale = 1 + z * z / n
    return [max(0.0, (center - radius) / scale), min(1.0, (center + radius) / scale)]


def mcnemar(lost, gained):
    """Two-sided exact conditional binomial test on discordant pairs."""
    n = lost + gained
    if lost == gained:
        return 1.0
    k = min(lost, gained)
    term = comb(n, k)
    tail = term
    for i in range(k, 0, -1):
        term = term * i // (n - i + 1)
        tail += term
    return min(1.0, (2 * tail) / (1 << n))


def metrics(pairs):
    n = len(pairs)
    old = sum(Decimal(str(a)) for a, _ in pairs) / n
    new = sum(Decimal(str(b)) for _, b in pairs) / n
    result = {
        "n": n,
        "baseline": float(old),
        "candidate": float(new),
        "delta": float(new - old),
        "relative_loss": float((old - new) / old) if old else None,
    }
    if all(a in (0, 1) and b in (0, 1) for a, b in pairs):
        lost = sum(a > b for a, b in pairs)
        gained = sum(a < b for a, b in pairs)
        result.update(
            baseline_ci95=wilson(sum(a for a, _ in pairs), n),
            candidate_ci95=wilson(sum(b for _, b in pairs), n),
            lost=lost,
            gained=gained,
            mcnemar_p=mcnemar(lost, gained),
        )
    return result


def quality(before, after, limits):
    groups = defaultdict(list)
    pairs = []
    for a, b in zip(before, after, strict=True):
        if a["case_id"] != b["case_id"] or a.get("cohort") != b.get("cohort"):
            return None, "cohort_mismatch"
        pair = (a["quality"], b["quality"])
        pairs.append(pair)
        groups[a.get("cohort")].append(pair)
    if len(groups) > 64 or (None in groups and len(groups) > 1):
        return None, "invalid_cohort_coverage"
    groups.pop(None, None)
    if set(limits["required_cohorts"]) - groups.keys():
        return None, "missing_required_cohort"
    overall = metrics(pairs)
    rows = []
    for name, values in sorted(groups.items()):
        row = metrics(values)
        if "mcnemar_p" in row:
            row["adjusted_p"] = min(1.0, row["mcnemar_p"] * len(groups))
        row.update(
            cohort=name,
            sufficient=len(values) >= limits["min_cohort_samples"],
            regressed=row["delta"] < -limits["max_cohort_drop"],
        )
        rows.append(row)
    report = {"overall": overall, "cohorts": rows}
    if any(not row["sufficient"] for row in rows):
        return report, "insufficient_cohort_samples"
    return report, None
