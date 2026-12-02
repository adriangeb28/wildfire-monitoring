"""Historical baseline: the multi-year reference table and its aggregation.

This module is deliberately free of Spark. The reference table is a few hundred
rows, the arithmetic is the published definition of the indicator, and keeping it
in plain Python means it can be unit-tested without a JVM (see
``tests/test_baseline.py``) and audited next to ``config/indicator.yaml``.

The reference file
------------------
``reference/calendar_baseline.csv``, built by ``tools/build_calendar_baseline.py``,
holds the detections of one calendar window for one sensor across several years:
``region_id, region_name, window_label, sensor, year, detections, precip_mm,
vpd_max_c, temp_max_c, source``.

The aggregation
---------------
For each (region, window): the last year is the observation, every earlier year is
the baseline. From the baseline come the mean and four quantiles; from the
observation's weather comes the ``weather_factor``; and

    expected = max(1, baseline_mean x weather_factor)
    ratio    = observed / expected
    percentile = share of baseline years strictly below the observation

The level is taken from the **percentile** here, and only here, because this is the
one place with a real multi-year distribution to rank against.
"""

from __future__ import annotations

import csv
import math
import statistics
from datetime import datetime
from pathlib import Path

try:  # imported as a package by the pipeline, as a module by the tools
    from . import indicator
except ImportError:  # pragma: no cover
    import indicator  # type: ignore[no-redef]


def project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def reference_dir() -> Path:
    import os

    return Path(os.getenv("REFERENCE_DIR", project_root() / "reference"))


#: Column order and Arrow kind of the published baseline dataset. Kept as plain
#: strings so this module never imports PySpark.
BASELINE_COLUMNS: list[tuple[str, str]] = [
    ("generated_at", "string"),
    ("window_label", "string"),
    ("region_id", "string"),
    ("region_name", "string"),
    ("region_lat", "double"),
    ("region_lon", "double"),
    ("sensor", "string"),
    ("observed_year", "string"),
    ("observed_detections", "double"),
    ("baseline_mean", "double"),
    ("baseline_p10", "double"),
    ("baseline_p25", "double"),
    ("baseline_p75", "double"),
    ("baseline_p90", "double"),
    ("n_baseline_years", "double"),
    ("weather_factor", "double"),
    ("expected_detections", "double"),
    ("baseline_ratio", "double"),
    ("anomaly_ratio", "double"),
    ("anomaly_percentile", "double"),
    ("indicator_level", "string"),
    ("indicator_basis", "string"),
]


# ---------------------------------------------------------------------------
# Reference loading
# ---------------------------------------------------------------------------
def load_region_centroids(directory: Path | None = None) -> dict[str, tuple[str, float, float]]:
    """``region_id -> (name, lat, lon)`` from the committed reference CSV."""
    path = (directory or reference_dir()) / "regions_centroids.csv"
    if not path.exists():
        return {}
    out: dict[str, tuple[str, float, float]] = {}
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            try:
                out[row["region_id"]] = (row["name"], float(row["lat"]), float(row["lon"]))
            except (KeyError, TypeError, ValueError):
                continue
    return out


def load_calendar_baseline(directory: Path | None = None) -> list[dict]:
    """Rows of ``reference/calendar_baseline.csv`` (empty list when the file is absent)."""
    path = (directory or reference_dir()) / "calendar_baseline.csv"
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


# ---------------------------------------------------------------------------
# Small statistics helpers
# ---------------------------------------------------------------------------
def to_float(value: object) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def quantile(ordered: list[float], q: float) -> float:
    """Linear-interpolated quantile of an already sorted list (``q`` in percent)."""
    if not ordered:
        return float("nan")
    if len(ordered) == 1:
        return round(ordered[0], 2)
    pos = (len(ordered) - 1) * (q / 100.0)
    low = int(pos)
    high = min(low + 1, len(ordered) - 1)
    weight = pos - low
    return round(ordered[low] * (1 - weight) + ordered[high] * weight, 2)


def percentile_rank(values: list[float], observed: float) -> float:
    """Share of baseline years strictly below the observation, as a percentage."""
    if not values:
        return float("nan")
    below = sum(1 for v in values if v < observed)
    return round(100.0 * below / len(values), 2)


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------
def build_baseline_rows(
    rows: list[dict],
    run_ts: datetime,
    centroids: dict[str, tuple[str, float, float]] | None = None,
) -> list[dict]:
    """Collapse the multi-year reference table into one row per region and window."""
    centroids = centroids or {}
    ts_str = run_ts.strftime("%Y-%m-%dT%H:%M:%SZ")
    grouped: dict[tuple[str, str], dict[int, dict]] = {}
    for row in rows:
        try:
            window = str(row["window_label"])
            region_id = str(row["region_id"])
            year = int(row["year"])
            detections = float(row["detections"])
        except (KeyError, TypeError, ValueError):
            continue
        grouped.setdefault((window, region_id), {})[year] = {
            "detections": detections,
            "precip_mm": to_float(row.get("precip_mm")),
            "temp_max_c": to_float(row.get("temp_max_c")),
            "window_days": to_float(row.get("window_days")),
            "sensor": row.get("sensor") or "",
        }

    out: list[dict] = []
    for (window, region_id), by_year in sorted(grouped.items()):
        years = sorted(by_year)
        if len(years) < 2:            # one year is not a baseline
            continue
        observed_year = years[-1]
        observed = by_year[observed_year]
        baseline_values = [by_year[y]["detections"] for y in years[:-1]]
        if not baseline_values:
            continue
        mean = statistics.fmean(baseline_values)
        ordered = sorted(baseline_values)
        # `precip_mm` in the reference table is the accumulation over the whole window
        # (up to ~1 500 mm for a January on the Pacific coast). The weather model is
        # calibrated on a *daily* amount, so the accumulation is converted before it is
        # used; skipping this step made every ratio collapse onto the floor.
        precip_daily = observed["precip_mm"]
        if precip_daily is not None and observed["window_days"]:
            precip_daily = precip_daily / observed["window_days"]
        # Wind is not in the reference table (the archive panel carries temperature,
        # precipitation and VPD), so the weather factor for the observed year uses the
        # reference wind speed. Documented as a limitation of the offline validation.
        factor = indicator.weather_factor(observed["temp_max_c"], None, precip_daily)
        expected = indicator.expected_detections(mean, factor)
        ratio = round(observed["detections"] / expected, 4) if expected else float("nan")
        percentile = percentile_rank(baseline_values, observed["detections"])
        name, lat, lon = centroids.get(region_id, (region_id, float("nan"), float("nan")))
        out.append({
            "generated_at": ts_str,
            "window_label": window,
            "region_id": region_id,
            "region_name": name,
            "region_lat": lat,
            "region_lon": lon,
            "sensor": observed["sensor"] or "VIIRS_NOAA20",
            "observed_year": observed_year,
            "observed_detections": observed["detections"],
            "baseline_mean": round(mean, 2),
            "baseline_p10": quantile(ordered, 10),
            "baseline_p25": quantile(ordered, 25),
            "baseline_p75": quantile(ordered, 75),
            "baseline_p90": quantile(ordered, 90),
            "n_baseline_years": len(baseline_values),
            "weather_factor": round(factor, 4),
            "expected_detections": round(expected, 4),
            # Two ratios, on purpose: `baseline_ratio` is the plain observed/baseline
            # comparison, and `anomaly_ratio` adds the weather term. Publishing both
            # keeps the weather adjustment auditable instead of hiding it in one number.
            "baseline_ratio": round(observed["detections"] / mean, 4) if mean else float("nan"),
            "anomaly_ratio": ratio,
            "anomaly_percentile": percentile,
            "indicator_level": indicator.level(ratio, percentile, use_percentile=True),
            "indicator_basis": "historical_window",
        })
    return out


def to_tuple(row: dict) -> tuple:
    """Order a baseline dict by ``BASELINE_COLUMNS`` and coerce to the declared kinds."""
    values: list[object] = []
    for name, kind in BASELINE_COLUMNS:
        value = row.get(name)
        if kind == "double":
            try:
                values.append(float(value))  # type: ignore[arg-type]
            except (TypeError, ValueError):
                values.append(float("nan"))
        else:
            values.append(None if value is None else str(value))
    return tuple(values)


def is_finite(value: object) -> bool:
    try:
        return not math.isnan(float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
