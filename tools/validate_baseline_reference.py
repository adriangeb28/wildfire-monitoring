"""Check the calendar baseline against the committed Workshop 1 validation.

Two independent paths must agree:

* ``tools/validate_indicator.py`` computed the January 2024 anomaly with a
  region-fixed-effects weather model and wrote ``workshop_1/indicator_validation_2024.csv``;
* ``pipeline.baseline`` recomputes the same comparison from
  ``reference/calendar_baseline.csv`` for the product, using the documented
  percentile scale.

This tool prints both side by side, so the report can state that the indicator the
dashboard draws is the one Workshop 1 validated, and not a second, unrelated formula.

It needs the standard library only, so it also runs on a machine without pandas or
PySpark.

Usage:
    python tools/validate_baseline_reference.py
    python tools/validate_baseline_reference.py --json workshop_1/baseline_check.json
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pipeline import baseline  # noqa: E402

W1_VALIDATION = ROOT / "workshop_1" / "indicator_validation_2024.csv"
LEVEL_ORDER = ("Very low", "Low", "Normal", "Elevated", "Extreme")


def read_w1() -> dict[str, dict[str, str]]:
    if not W1_VALIDATION.exists():
        return {}
    with W1_VALIDATION.open(encoding="utf-8", newline="") as handle:
        return {row["region_name"]: row for row in csv.DictReader(handle)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate the baseline against Workshop 1")
    parser.add_argument("--json", type=Path, default=None, help="write the summary as JSON")
    args = parser.parse_args(argv)

    rows = baseline.load_calendar_baseline()
    if not rows:
        print("reference/calendar_baseline.csv is missing: run tools/build_calendar_baseline.py",
              file=sys.stderr)
        return 1

    centroids = baseline.load_region_centroids()
    built = baseline.build_baseline_rows(rows, datetime(2026, 11, 30, tzinfo=timezone.utc), centroids)
    if not built:
        print("the baseline produced no rows", file=sys.stderr)
        return 1

    w1 = read_w1()
    levels = Counter(row["indicator_level"] for row in built)
    observed_total = sum(row["observed_detections"] for row in built)
    baseline_total = sum(row["baseline_mean"] for row in built)

    print(f"window            {built[0]['window_label']}   sensor {built[0]['sensor']}")
    print(f"observed year     {built[0]['observed_year']}   baseline years {built[0]['n_baseline_years']}")
    print(f"regions           {len(built)}")
    print(f"observed total    {observed_total:,.0f} detections")
    print(f"baseline total    {baseline_total:,.1f} detections (mean of the earlier years)")
    print(f"national ratio    {observed_total / baseline_total:.2f}")
    print()
    print("level distribution")
    for level in LEVEL_ORDER:
        if levels.get(level):
            print(f"  {level:<10} {levels[level]:>3} regions")
    print()

    # Cross-check the percentile against the Workshop 1 column of the same name.
    # Two things can differ legitimately: the number of baseline years (the Workshop 1
    # tool dropped a year when the archive had no data for it, this one counts a year
    # with no detections as a real zero) and therefore the percentile. Those are
    # reported apart from a true mismatch.
    agree = compared = differing_length = 0
    known: list[tuple[str, float, float, int, int]] = []
    if w1:
        print("percentile agreement with workshop_1/indicator_validation_2024.csv")
        for row in built:
            reference = w1.get(row["region_name"])
            if not reference or not reference.get("percentile"):
                continue
            try:
                expected = float(reference["percentile"])
            except ValueError:
                continue
            w1_years = int(float(reference.get("n_years") or 0))
            if w1_years and w1_years != int(row["n_baseline_years"]):
                differing_length += 1
                known.append((row["region_name"], expected, float(row["anomaly_percentile"]),
                              w1_years, int(row["n_baseline_years"])))
                continue
            compared += 1
            if abs(expected - float(row["anomaly_percentile"])) < 0.51:
                agree += 1
            else:
                print(f"  MISMATCH {row['region_name']:<24} w1={expected:>6.1f} "
                      f"baseline={row['anomaly_percentile']:>6.1f}")
        print(f"  {agree}/{compared} regions with the same baseline length agree")
        if known:
            print(f"  {differing_length} region(s) use a different baseline length (documented difference):")
            for name, w1_pct, our_pct, w1_years, our_years in known:
                print(f"    {name:<24} percentile w1={w1_pct:>6.1f} ({w1_years} years) "
                      f"-> baseline={our_pct:>6.1f} ({our_years} years)")
    else:
        print("workshop_1/indicator_validation_2024.csv not found: percentile cross-check skipped")

    top = sorted(built, key=lambda r: -r["baseline_ratio"])[:8]
    print()
    print("highest baseline ratios (observed / 5-year mean, before the weather term)")
    print(f"  {'region':<26}{'observed':>9}{'baseline':>10}{'ratio':>8}{'pct':>7}  level")
    for row in top:
        print(f"  {row['region_name']:<26}{row['observed_detections']:>9,.0f}"
              f"{row['baseline_mean']:>10,.1f}{row['baseline_ratio']:>8.2f}"
              f"{row['anomaly_percentile']:>7.1f}  {row['indicator_level']}")

    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps({
            "window": built[0]["window_label"],
            "sensor": built[0]["sensor"],
            "observed_year": built[0]["observed_year"],
            "baseline_years": built[0]["n_baseline_years"],
            "regions": len(built),
            "observed_total": observed_total,
            "baseline_total": baseline_total,
            "national_ratio": round(observed_total / baseline_total, 4),
            "level_counts": dict(levels),
            "percentile_agreement": {"agree": agree, "compared": compared},
            "top_ratios": [
                {k: row[k] for k in ("region_id", "region_name", "observed_detections",
                                     "baseline_mean", "anomaly_ratio", "anomaly_percentile",
                                     "indicator_level")}
                for row in top
            ],
        }, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nwrote {args.json}")

    return 0 if (not compared or agree == compared) else 2


if __name__ == "__main__":
    raise SystemExit(main())
