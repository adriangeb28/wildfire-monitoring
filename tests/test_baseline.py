"""Tests for the historical baseline (`pipeline.baseline`), no Spark required.

Written with `unittest` so they run with the standard library alone
(`python -m unittest tests.test_baseline`) and are still collected by pytest.

The baseline is where the indicator meets the archive, so the arithmetic is tested
directly instead of through a Spark job: a six-year fixture is enough to pin the
split between the observation and the baseline years, the percentile rank and the
level the observation earns.
"""

from __future__ import annotations

import math
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pipeline import baseline  # noqa: E402

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def make_rows(years, detections, window="Jan 1-31", region_id="CO-TST"):
    return [
        {
            "region_id": region_id,
            "region_name": "Test",
            "window_label": window,
            "sensor": "VIIRS_NOAA20",
            "year": str(year),
            "detections": str(value),
            "precip_mm": "",
            "vpd_max_c": "",
            "temp_max_c": "",
        }
        for year, value in zip(years, detections)
    ]


class BaselineHelpersTest(unittest.TestCase):
    def test_quantile_interpolates_and_handles_a_single_value(self):
        self.assertEqual(baseline.quantile([10.0, 20.0], 50), 15.0)
        self.assertEqual(baseline.quantile([5.0], 90), 5.0)
        self.assertTrue(math.isnan(baseline.quantile([], 50)))

    def test_percentile_rank_counts_baseline_years_below_the_observation(self):
        self.assertEqual(baseline.percentile_rank([1.0, 2.0, 3.0, 4.0], 5.0), 100.0)
        self.assertEqual(baseline.percentile_rank([1.0, 2.0, 3.0, 4.0], 0.5), 0.0)
        self.assertEqual(baseline.percentile_rank([10.0, 20.0, 30.0, 40.0], 25.0), 50.0)

    def test_to_tuple_follows_the_declared_column_order(self):
        row = {name: "x" for name, _ in baseline.BASELINE_COLUMNS}
        row["baseline_mean"] = "not a number"
        values = baseline.to_tuple(row)
        self.assertEqual(len(values), len(baseline.BASELINE_COLUMNS))
        index = [name for name, _ in baseline.BASELINE_COLUMNS].index("baseline_mean")
        self.assertTrue(math.isnan(values[index]))


class BaselineAggregationTest(unittest.TestCase):
    def test_last_year_is_the_observation_and_earlier_years_are_the_baseline(self):
        rows = make_rows([2019, 2020, 2021, 2022, 2023, 2024], [10, 10, 10, 10, 10, 40])
        out = baseline.build_baseline_rows(rows, NOW)
        self.assertEqual(len(out), 1)
        row = out[0]
        self.assertEqual(row["observed_year"], 2024)
        self.assertEqual(row["observed_detections"], 40.0)
        self.assertEqual(row["baseline_mean"], 10.0)
        self.assertEqual(row["n_baseline_years"], 5)
        self.assertEqual(row["anomaly_percentile"], 100.0)
        self.assertAlmostEqual(row["anomaly_ratio"], 4.0, places=4)
        self.assertEqual(row["indicator_basis"], "historical_window")
        self.assertEqual(row["indicator_level"], "Extreme")

    def test_a_single_year_is_not_a_baseline(self):
        self.assertEqual(baseline.build_baseline_rows(make_rows([2024], [5]), NOW), [])

    def test_weather_conditioning_moves_the_expected_value(self):
        """A wet, cool observation lowers the expectation, so the same count scores higher."""
        dry = make_rows([2019, 2020, 2024], [100, 100, 150])
        wet = make_rows([2019, 2020, 2024], [100, 100, 150])
        for row in wet:
            if row["year"] == "2024":
                row["precip_mm"] = "120"
                row["temp_max_c"] = "22"
        dry_out = baseline.build_baseline_rows(dry, NOW)[0]
        wet_out = baseline.build_baseline_rows(wet, NOW)[0]
        # No weather in the reference row means the documented reference fallback.
        self.assertAlmostEqual(dry_out["weather_factor"], 1.0, places=9)
        self.assertLess(wet_out["weather_factor"], 1.0)
        self.assertGreater(wet_out["anomaly_ratio"], dry_out["anomaly_ratio"])

    def test_the_level_comes_from_the_percentile_when_a_baseline_exists(self):
        """Ratio is exactly 1.5 (Normal) but the year beats every baseline year."""
        rows = make_rows([2019, 2020, 2021, 2022, 2023, 2024], [100, 100, 100, 100, 100, 150])
        row = baseline.build_baseline_rows(rows, NOW)[0]
        self.assertAlmostEqual(row["anomaly_ratio"], 1.5, places=4)
        self.assertEqual(row["anomaly_percentile"], 100.0)
        self.assertEqual(row["indicator_level"], "Extreme")

    def test_regions_are_kept_separate(self):
        rows = make_rows([2019, 2020, 2024], [10, 10, 20], region_id="CO-AAA")
        rows += make_rows([2019, 2020, 2024], [50, 50, 10], region_id="CO-BBB")
        out = baseline.build_baseline_rows(rows, NOW)
        self.assertEqual({row["region_id"] for row in out}, {"CO-AAA", "CO-BBB"})
        self.assertEqual(len(out), 2)

    def test_unknown_region_falls_back_to_its_id_and_nan_coordinates(self):
        row = baseline.build_baseline_rows(make_rows([2019, 2020, 2024], [10, 10, 10]), NOW)[0]
        self.assertEqual(row["region_name"], "CO-TST")
        self.assertTrue(math.isnan(row["region_lat"]))


class ReferenceLoadingTest(unittest.TestCase):
    def test_missing_reference_file_is_not_an_error(self):
        missing = ROOT / "reference" / "___absent___"
        self.assertEqual(baseline.load_calendar_baseline(missing), [])
        self.assertEqual(baseline.load_region_centroids(missing), {})

    def test_centroids_are_loaded_from_the_committed_reference(self):
        centroids = baseline.load_region_centroids()
        self.assertEqual(len(centroids), 33)
        self.assertEqual(centroids["CO-DC"][0], "Bogota Capital District")


if __name__ == "__main__":
    unittest.main(verbosity=2)
