"""Build the calendar-baseline reference layer used by the indicator.

Why a reference layer and not a join against Silver
---------------------------------------------------
The multi-year baseline comes from the FIRMS archive, not from the near-real-time
stream that the lakehouse ingests. The archive partitions are large and are not
committed (``data/raw/`` is git-ignored; see ``docs/downloading.md``), so the
baseline is materialised once into a small, versioned CSV under ``reference/`` --
the same treatment the administrative boundaries already get. Gold then joins the
current data to it by region and calendar window, and the dashboard still reads
only Gold Parquet.

Inputs (both committed)
-----------------------
``workshop_1/indicator_panel_by_year.csv``
    Detections per department for the 1-31 January window, 2019-2024, VIIRS
    NOAA-20 standard processing. Produced by ``tools/validate_indicator.py``.
``workshop_1/indicator_validation_2024.csv``
    The same 2024 window with the weather covariates, so the observed year keeps
    its weather readings and the indicator can weather-condition the baseline.

Output
------
``reference/calendar_baseline.csv`` with one row per (region, window, year):
``region_id, region_name, window_label, sensor, year, detections, precip_mm,
vpd_max_c, temp_max_c, source``.

Usage
-----
    python tools/build_calendar_baseline.py
    python tools/build_calendar_baseline.py --window-label "Jan 1-31"

To add another window (for example November), extend the panel with the same
columns and pass a different ``--window-label``; nothing else changes, because
Gold discovers the windows present in the file.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CENTROIDS = ROOT / "reference" / "regions_centroids.csv"
PANEL = ROOT / "workshop_1" / "indicator_panel_by_year.csv"
VALIDATION = ROOT / "workshop_1" / "indicator_validation_2024.csv"
OUT = ROOT / "reference" / "calendar_baseline.csv"

OBSERVED_YEAR = 2024
SENSOR = "VIIRS_NOAA20"
FIELDS = ["region_id", "region_name", "window_label", "sensor", "year",
          "detections", "precip_mm", "vpd_max_c", "temp_max_c", "window_days", "source"]


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build reference/calendar_baseline.csv")
    parser.add_argument("--window-label", default="Jan 1-31",
                        help="label stored per row; must match the archive window used")
    parser.add_argument("--window-days", type=int, default=31,
                        help="length of the window; precip_mm is an accumulation over it")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)

    centroids = {row["name"]: row for row in read_csv(CENTROIDS)}
    panel = read_csv(PANEL)
    validation = {row["region_name"]: row for row in read_csv(VALIDATION)} if VALIDATION.exists() else {}

    years = sorted({key for row in panel for key in row if key.isdigit()})
    if not years:
        print("no year columns found in the panel", file=sys.stderr)
        return 1

    rows: list[dict[str, object]] = []
    missing: list[str] = []
    for entry in panel:
        name = entry["region_name"]
        region = centroids.get(name)
        if region is None:
            missing.append(name)
            continue
        weather = validation.get(name, {})
        for year in years:
            raw = (entry.get(year) or "").strip()
            if not raw:
                continue
            rows.append({
                "region_id": region["region_id"],
                "region_name": name,
                "window_label": args.window_label,
                "sensor": SENSOR,
                "year": int(year),
                "detections": int(float(raw)),
                "precip_mm": (weather.get("precip_mm") or "") if int(year) == OBSERVED_YEAR else "",
                "vpd_max_c": (weather.get("vpd_max_c") or "") if int(year) == OBSERVED_YEAR else "",
                "temp_max_c": (weather.get("temp_max_c") or "") if int(year) == OBSERVED_YEAR else "",
                "window_days": args.window_days,
                "source": "firms_archive",
            })

    rows.sort(key=lambda r: (r["window_label"], r["region_id"], r["year"]))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    regions = len({r["region_id"] for r in rows})
    print(f"wrote {args.out.relative_to(ROOT)}: {len(rows)} rows, "
          f"{regions} regions, years {years[0]}-{years[-1]}, window '{args.window_label}'")
    if missing:
        print(f"regions in the panel with no centroid (skipped): {missing}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
