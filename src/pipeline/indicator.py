"""The wildfire activity indicator: one definition, loaded from configuration.

What the indicator says
-----------------------
For a region and a day, the indicator compares the number of hotspot detections
observed against the number expected, and reports where that comparison falls on
a five-level scale (``Very low`` .. ``Extreme``). It describes how far the day is
from what was expected. It does not forecast, and it does not measure fire
intensity in the sense of area burned.

Why the expected value is built the way it is
---------------------------------------------
Three measured facts from Workshop 1 fix the design, and each one rules out a
simpler indicator:

1. *Seasonality dominates* (``workshop_1/findings.md``: January to April carries
   about 76 % of the year, May to June collapses by an order of magnitude). An
   anomaly against an annual mean is therefore meaningless; the baseline has to
   be built on a calendar window.
2. *The instrument is a level shift, not a shape change.* VIIRS returns 8.8x more
   records than MODIS and the mean FRP differs by 3.57x, while the two VIIRS
   sensors agree within 2.6 %. So the baseline is per sensor, never pooled, and
   NOAA-20 is the baseline sensor.
3. *Weather sets the scale of a normal day.* Vapour pressure deficit correlates
   +0.83 with daily detections and seven-day rainfall -0.69. A raw count
   comparison between two regions with different weather is measuring the
   weather, not an anomaly.

So ``expected = baseline(region, calendar window, sensor) x weather_factor``.

Graceful degradation
--------------------
A multi-year baseline only exists for a window that was profiled from the
archive. For a window with no history (for example the live November 2026
window, whose archive partition is not committed) the indicator falls back to the
median of the region's own detections over the days available in the lake, and
records that choice in ``indicator_basis`` so the dashboard can say so instead of
pretending.

Limitations are listed in ``config/indicator.yaml`` and repeated in the report and
in the dashboard, because an indicator without its limitations is a claim.
"""

from __future__ import annotations

import copy
import logging
import math
import os
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Mapping

try:  # PyYAML is a project dependency; the defaults keep the module importable anyway
    import yaml
except ImportError:  # pragma: no cover
    yaml = None  # type: ignore[assignment]

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = Path(os.getenv("INDICATOR_CONFIG", PROJECT_ROOT / "config" / "indicator.yaml"))

logger = logging.getLogger(__name__)

LEVELS: tuple[str, ...] = ("Very low", "Low", "Normal", "Elevated", "Extreme")

#: Built-in mirror of ``config/indicator.yaml``. The file wins when it is present;
#: these values are what the pipeline uses when it is not, and they are the same
#: values, so a missing file can never change a published number silently.
_DEFAULTS: dict = {
    "version": "final-1.0",
    "ratio_bands": {"Very low": 0.50, "Low": 0.90, "Normal": 1.50, "Elevated": 3.00, "Extreme": None},
    "percentile_bands": {"Very low": 10, "Low": 25, "Normal": 75, "Elevated": 90, "Extreme": 100},
    "weather_model": {
        "temp_ref_c": 28.0, "wind_ref_kmh": 5.0, "precip_ref_mm": 0.0,
        "temp_div": 10.0, "wind_div": 20.0, "precip_div": 5.0, "min_expected": 1.0,
    },
    "sensitivity_bands": {
        "reference": {"Very low": 0.50, "Low": 0.90, "Normal": 1.50, "Elevated": 3.00, "Extreme": None},
        "tight_20pct": {"Very low": 0.40, "Low": 0.72, "Normal": 1.20, "Elevated": 2.40, "Extreme": None},
        "loose_20pct": {"Very low": 0.60, "Low": 1.08, "Normal": 1.80, "Elevated": 3.60, "Extreme": None},
        "half_shifted": {"Very low": 0.25, "Low": 0.45, "Normal": 0.75, "Elevated": 1.50, "Extreme": None},
    },
    "min_baseline_years": 5,
    "limitations": (
        "Detections are 375 m pixel flags, not fires; pixels are counted, not hectares.",
        "The weather term is a dimensionless covariate, not a fitted fire-weather index.",
        "One centroid value per region is not an area average (ERA5 cells are about 28 km).",
        "The percentile scale needs five or more baseline years to be stable.",
        "A region can be quiet overall and still hold one large fire; the aggregate hides it.",
        "The indicator describes anomalous activity relative to expectation. It is not a forecast.",
    ),
}


@lru_cache(maxsize=1)
def config() -> dict:
    """The indicator configuration: the YAML file merged over the built-in defaults.

    A malformed or unreadable file falls back to the defaults instead of raising, so
    a bad edit to ``config/indicator.yaml`` can never take the Gold job down; it only
    means the published numbers stay at the documented defaults.
    """
    data = copy.deepcopy(_DEFAULTS)
    if yaml is not None and CONFIG_PATH.exists():
        try:
            loaded = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")) or {}
        except (OSError, ValueError, yaml.YAMLError) as exc:  # type: ignore[attr-defined]
            logger.warning("could not read %s (%s); using the built-in indicator defaults",
                           CONFIG_PATH, exc)
            loaded = {}
        if isinstance(loaded, dict):
            for key, value in loaded.items():
                if value is not None:
                    data[key] = value
    return data


def version() -> str:
    return str(config().get("version", "unknown"))


def _bands(mapping: Mapping[str, object]) -> tuple[tuple[float, str], ...]:
    """``{level: upper}`` -> ordered ``((upper, level), ...)`` with the open end as infinity."""
    out: list[tuple[float, str]] = []
    for level in LEVELS:
        upper = mapping.get(level)
        out.append((math.inf if upper is None else float(upper), level))
    return tuple(out)


def ratio_bands() -> tuple[tuple[float, str], ...]:
    return _bands(config()["ratio_bands"])


def percentile_bands() -> tuple[tuple[float, str], ...]:
    return _bands(config()["percentile_bands"])


def sensitivity_sets() -> dict[str, tuple[tuple[float, str], ...]]:
    return {name: _bands(bands) for name, bands in config()["sensitivity_bands"].items()}


def weather_model() -> dict[str, float]:
    return {k: float(v) for k, v in config()["weather_model"].items()}


def limitations() -> tuple[str, ...]:
    return tuple(config().get("limitations", _DEFAULTS["limitations"]))


def min_baseline_years() -> int:
    return int(config().get("min_baseline_years", 5))


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------
def _classify(value: float | None, bands: Iterable[tuple[float, str]]) -> str:
    if value is None:
        return "Unknown"
    try:
        if math.isnan(float(value)):
            return "Unknown"
    except (TypeError, ValueError):
        return "Unknown"
    for upper, level in bands:
        if float(value) <= upper:
            return level
    return "Extreme"


def classify_ratio(ratio: float | None,
                   bands: Iterable[tuple[float, str]] | None = None) -> str:
    return _classify(ratio, ratio_bands() if bands is None else bands)


def classify_percentile(percentile: float | None,
                        bands: Iterable[tuple[float, str]] | None = None) -> str:
    return _classify(percentile, percentile_bands() if bands is None else bands)


def level(ratio: float | None, percentile: float | None, *, use_percentile: bool = True) -> str:
    """Prefer the percentile when a real historical distribution exists.

    A percentile is bounded by construction, so it cannot produce the absurd ratios
    a short baseline produces; the ratio stays published as the magnitude.

    ``use_percentile=False`` is required whenever the percentile is not a historical
    distribution but only a rank among the few days present in the lake: a rank over
    three days (0 / 50 / 100) would label every region-day wrongly. The caller states
    which case it is instead of the function guessing from the values.
    """
    if use_percentile and percentile is not None:
        try:
            if not math.isnan(float(percentile)):
                return classify_percentile(percentile)
        except (TypeError, ValueError):
            pass
    return classify_ratio(ratio)


# ---------------------------------------------------------------------------
# Expected value
# ---------------------------------------------------------------------------
def _numeric(value: float | None, fallback: float) -> float:
    if value is None:
        return fallback
    try:
        value = float(value)
    except (TypeError, ValueError):
        return fallback
    return fallback if math.isnan(value) else value


def weather_factor(temp_max_c: float | None,
                   wind_max_kmh: float | None,
                   precip_daily_mm: float | None) -> float:
    """Dimensionless multiplier that is 1.0 at the reference weather conditions.

    Hot, windy and dry raises the expectation; wet lowers it. The form is
    deliberately simple and monotonic; the constants are national means, not
    fitted coefficients, and the report says so.
    """
    w = weather_model()

    def raw(t: float, v: float, p: float) -> float:
        return (max(t, 0.0) / w["temp_div"]) * (1.0 + max(v, 0.0) / w["wind_div"]) / (
            1.0 + max(p, 0.0) / w["precip_div"])

    reference = raw(w["temp_ref_c"], w["wind_ref_kmh"], w["precip_ref_mm"])
    if reference <= 0:
        return 1.0
    current = raw(
        _numeric(temp_max_c, w["temp_ref_c"]),
        _numeric(wind_max_kmh, w["wind_ref_kmh"]),
        _numeric(precip_daily_mm, w["precip_ref_mm"]),
    )
    return current / reference


def expected_detections(baseline: float | None, factor: float) -> float:
    """``baseline x weather factor``, floored so a quiet region can still be compared."""
    floor = weather_model()["min_expected"]
    base = _numeric(baseline, 0.0) if baseline is not None else 0.0
    return max(floor, base * float(factor))


# ---------------------------------------------------------------------------
# Publication helpers
# ---------------------------------------------------------------------------
def definition_rows() -> list[dict[str, object]]:
    """The indicator definition as rows, so the dashboard reads it from Gold.

    The dashboard is required to read only Gold Parquet files, so the bands and
    the model constants travel inside the governance dataset as ``dimension`` /
    ``kpi_name`` / ``kpi_value`` rows instead of being duplicated in the app.
    """
    rows: list[dict[str, object]] = [
        {"dimension": "indicator", "kpi_name": "indicator_version",
         "kpi_value": 0.0, "unit": version()},
    ]
    for upper, lvl in ratio_bands():
        rows.append({"dimension": lvl, "kpi_name": "indicator_band_upper_ratio",
                     "kpi_value": 999.0 if math.isinf(upper) else float(upper), "unit": "ratio"})
    for upper, lvl in percentile_bands():
        rows.append({"dimension": lvl, "kpi_name": "indicator_band_upper_percentile",
                     "kpi_value": float(upper), "unit": "percentile"})
    for key, value in weather_model().items():
        rows.append({"dimension": "weather_model", "kpi_name": f"indicator_{key}",
                     "kpi_value": float(value), "unit": "constant"})
    rows.append({"dimension": "indicator", "kpi_name": "indicator_min_baseline_years",
                 "kpi_value": float(min_baseline_years()), "unit": "years"})
    return rows


BASIS_NOTES: dict[str, str] = {
    "historical_window": "Baseline: multi-year archive, same calendar window, per sensor.",
    "recent_window": "Baseline: median of the days present in the lake (no archive history for this window).",
    "weather_only": "Baseline: weather model only, no history available. Treat the ratio as indicative.",
}
