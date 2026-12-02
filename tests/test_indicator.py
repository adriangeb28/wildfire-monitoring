"""Tests for the indicator definition (`config/indicator.yaml` + `pipeline.indicator`).

Written with `unittest` on purpose: the indicator is plain arithmetic, so these run
with the standard library alone (`python -m unittest tests.test_indicator`) and are
still collected by pytest in the container. They pin the numbers the report, the
poster and the dashboard quote, which is the only way a threshold change in the YAML
cannot silently rewrite the documents.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pipeline import indicator  # noqa: E402


class IndicatorTest(unittest.TestCase):
    def setUp(self):
        # The config is cached; every test starts from the file on disk.
        indicator.config.cache_clear()

    def tearDown(self):
        indicator.config.cache_clear()

    # ------------------------------------------------------------ bands
    def test_bands_keep_the_documented_order(self):
        bands = indicator.ratio_bands()
        self.assertEqual([level for _, level in bands], list(indicator.LEVELS))
        self.assertEqual(bands[0], (0.5, "Very low"))
        self.assertEqual(bands[-1][0], math.inf)

    def test_classification_uses_the_upper_bound_inclusively(self):
        self.assertEqual(indicator.classify_ratio(0.5), "Very low")
        self.assertEqual(indicator.classify_ratio(0.51), "Low")
        self.assertEqual(indicator.classify_ratio(0.9), "Low")
        self.assertEqual(indicator.classify_ratio(1.5), "Normal")
        self.assertEqual(indicator.classify_ratio(3.0), "Elevated")
        self.assertEqual(indicator.classify_ratio(3.01), "Extreme")
        self.assertEqual(indicator.classify_ratio(71.8), "Extreme")

    def test_unknown_values_are_labelled_unknown(self):
        self.assertEqual(indicator.classify_ratio(None), "Unknown")
        self.assertEqual(indicator.classify_ratio(float("nan")), "Unknown")

    def test_percentile_bands_are_bounded(self):
        self.assertEqual(indicator.classify_percentile(100.0), "Extreme")
        self.assertEqual(indicator.classify_percentile(0.0), "Very low")

    # ------------------------------------------------------------ weather
    def test_weather_factor_is_one_at_the_reference_conditions(self):
        model = indicator.weather_model()
        factor = indicator.weather_factor(
            model["temp_ref_c"], model["wind_ref_kmh"], model["precip_ref_mm"]
        )
        self.assertAlmostEqual(factor, 1.0, places=9)

    def test_weather_factor_moves_in_the_documented_directions(self):
        reference = indicator.weather_factor(28.0, 5.0, 0.0)
        self.assertGreater(indicator.weather_factor(32.0, 5.0, 0.0), reference)
        self.assertGreater(indicator.weather_factor(28.0, 20.0, 0.0), reference)
        self.assertLess(indicator.weather_factor(28.0, 5.0, 40.0), reference)

    def test_missing_weather_falls_back_to_the_reference(self):
        self.assertAlmostEqual(indicator.weather_factor(None, None, None), 1.0, places=9)

    def test_expected_detections_never_drops_below_the_floor(self):
        floor = indicator.weather_model()["min_expected"]
        self.assertEqual(indicator.expected_detections(0.0, 1.0), floor)
        self.assertEqual(indicator.expected_detections(None, 1.0), floor)
        self.assertAlmostEqual(indicator.expected_detections(10.0, 2.0), 20.0, places=9)

    # ------------------------------------------------------------ level gating
    def test_percentile_drives_the_level_only_when_the_caller_says_so(self):
        """A ratio of 5 is Extreme; a percentile of 5 is Very low. The gate decides."""
        self.assertEqual(indicator.level(5.0, 5.0, use_percentile=True), "Very low")
        self.assertEqual(indicator.level(5.0, 5.0, use_percentile=False), "Extreme")

    def test_missing_percentile_falls_back_to_the_ratio(self):
        self.assertEqual(indicator.level(4.0, None, use_percentile=True), "Extreme")

    # ------------------------------------------------------------ publication
    def test_definition_rows_describe_every_level(self):
        rows = indicator.definition_rows()
        names = {row["kpi_name"] for row in rows}
        self.assertIn("indicator_band_upper_ratio", names)
        self.assertIn("indicator_band_upper_percentile", names)
        ratio_levels = {
            row["dimension"] for row in rows
            if row["kpi_name"] == "indicator_band_upper_ratio"
        }
        self.assertEqual(ratio_levels, set(indicator.LEVELS))

    def test_limitations_state_the_claim_boundary(self):
        text = " ".join(indicator.limitations()).lower()
        self.assertGreaterEqual(len(indicator.limitations()), 5)
        self.assertIn("not a forecast", text)

    def test_sensitivity_sets_repeat_the_reference_bands(self):
        sets = indicator.sensitivity_sets()
        self.assertLessEqual({"reference", "tight_20pct", "loose_20pct"}, set(sets))
        self.assertEqual(sets["reference"], indicator.ratio_bands())
        self.assertLess(sets["tight_20pct"][0][0], sets["reference"][0][0])

    # ------------------------------------------------------------ config handling
    def test_missing_config_falls_back_to_identical_defaults(self):
        original = indicator.CONFIG_PATH
        indicator.config.cache_clear()
        try:
            indicator.CONFIG_PATH = Path("definitely/not/here.yaml")
            self.assertEqual(indicator.ratio_bands()[0], (0.5, "Very low"))
            self.assertEqual(indicator.version(), "final-1.0")
            self.assertGreaterEqual(len(indicator.limitations()), 5)
        finally:
            indicator.CONFIG_PATH = original
            indicator.config.cache_clear()

    def test_the_yaml_file_agrees_with_the_builtin_defaults(self):
        """Skipped when PyYAML is absent, which is the case on a bare interpreter."""
        if indicator.yaml is None:
            self.skipTest("PyYAML is not installed")
        indicator.config.cache_clear()
        loaded = indicator.config()
        self.assertEqual(loaded["ratio_bands"], indicator._DEFAULTS["ratio_bands"])
        self.assertEqual(loaded["percentile_bands"], indicator._DEFAULTS["percentile_bands"])
        self.assertEqual(loaded["weather_model"], indicator._DEFAULTS["weather_model"])
        self.assertEqual(loaded["min_baseline_years"], indicator._DEFAULTS["min_baseline_years"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
