"""Silver -> Gold: the analytical layer the dashboards are allowed to read.

Four datasets are published per run, all as Parquet with a timestamped name:

``governance_*``    long format KPI table (one row per KPI observation) plus the
                    indicator definition, so the governance dashboard can draw
                    its threshold table and the storytelling dashboard can quote
                    the indicator rules without hardcoding them.
``storytelling_*``  one row per region and day: detection counts, Fire Radiative
                    Power statistics, the daily weather drivers, the expected
                    value, the indicator ratio, percentile and level, and the
                    coordinates needed to place the region on a map.
``events_*``        one row per ~1.1 km grid cell and day: the individual fire
                    events that the map draws, with their position, size and the
                    sensors that saw them.
``baseline_*``      the historical-versus-current comparison: the observed value
                    of a calendar window against the multi-year archive baseline
                    for the same window and sensor, with the resulting ratio,
                    percentile and level.

Why four and not two
--------------------
The map needs coordinates at event grain and the historical panel needs a
baseline that the near-real-time stream cannot provide, so neither can be a column
of a region-day table without either duplicating rows or inventing values. The
dashboard still reads only Gold files; the split is documented in the report as
an integration adjustment.

Everything here runs on a local Spark session (``local[*]``). The file-scoped
normalisation in ``_read_silver_parquet_spark`` exists because Silver files
written on different days carry different Arrow types (dictionary-encoded
categories, nanosecond timestamps, all-null columns); Spark cannot merge those
schemas, and normalising them here is cheaper than rewriting history.
"""

from __future__ import annotations

import os
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import DoubleType, StringType, StructField, StructType
from pyspark.sql.window import Window

try:  # the module is imported by both the DAG (package) and tools (script)
    from . import baseline, indicator
except ImportError:  # pragma: no cover
    import baseline  # type: ignore[no-redef]
    import indicator  # type: ignore[no-redef]


# ---------------------------------------------------------------------------
# Paths and session
# ---------------------------------------------------------------------------
def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _resolve_datalake_dirs() -> tuple[Path, Path]:
    base_dir = _project_root()
    silver_dir = Path(os.getenv("DATALAKE_SILVER", base_dir / "datalake_silver"))
    gold_dir = Path(os.getenv("DATALAKE_GOLD", base_dir / "datalake_gold"))
    return silver_dir, gold_dir


def _resolve_reference_dir() -> Path:
    return Path(os.getenv("REFERENCE_DIR", _project_root() / "reference"))


def get_spark(app_name: str = "wildfire_silver_to_gold") -> SparkSession:
    spark = (
        SparkSession.builder
        .master("local[*]")
        .appName(app_name)
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.driver.memory", "2g")
        .config("spark.sql.parquet.mergeSchema", "true")
        .config("spark.sql.parquet.int96AsTimestamp", "false")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("ERROR")
    return spark


def _read_silver_parquet_spark(
    spark: SparkSession,
    files: list[Path],
    staging_dir: Path,
    prefix: str,
) -> DataFrame:
    stage_subdir = staging_dir / prefix
    stage_subdir.mkdir(parents=True, exist_ok=True)
    for idx, fpath in enumerate(files):
        table = pq.read_table(fpath)
        new_fields = []
        new_cols = []
        for field, col in zip(table.schema, table.columns):
            if pa.types.is_dictionary(field.type):
                val_type = field.type.value_type
                col = col.cast(val_type)
                field = pa.field(field.name, val_type, nullable=field.nullable)
            if pa.types.is_timestamp(field.type):
                target_type = pa.timestamp("us", tz=field.type.tz)
                new_fields.append(pa.field(field.name, target_type, nullable=field.nullable))
                new_cols.append(col.cast(target_type, safe=False))
            elif pa.types.is_null(field.type):
                new_fields.append(pa.field(field.name, pa.string(), nullable=True))
                new_cols.append(col.cast(pa.string()))
            else:
                new_fields.append(field)
                new_cols.append(col)
        norm_table = pa.Table.from_arrays(new_cols, schema=pa.schema(new_fields))
        pq.write_table(
            norm_table,
            stage_subdir / f"part_{idx:03d}.parquet",
            coerce_timestamps="us",
            allow_truncated_timestamps=True,
        )
    return spark.read.parquet(str(stage_subdir / "part_*.parquet"))


# ---------------------------------------------------------------------------
# Reference layers (implemented in `baseline`, re-exported here)
# ---------------------------------------------------------------------------
load_region_centroids = baseline.load_region_centroids
load_calendar_baseline = baseline.load_calendar_baseline
build_baseline_rows = baseline.build_baseline_rows
BASELINE_COLUMNS = baseline.BASELINE_COLUMNS

#: Spark schema of the published baseline dataset, derived from the single column
#: list in `baseline` so the Parquet file and the pure-Python row builder cannot drift.
BASELINE_SCHEMA = [
    (name, DoubleType() if kind == "double" else StringType())
    for name, kind in BASELINE_COLUMNS
]




# ---------------------------------------------------------------------------
# Storytelling dataset
# ---------------------------------------------------------------------------
def build_storytelling_df(
    spark: SparkSession,
    df_fires: DataFrame,
    df_weather: DataFrame,
    run_ts: datetime,
    centroids: dict[str, tuple[str, float, float]] | None = None,
) -> DataFrame:
    """Region-day table: what happened, what was expected, and where it is."""
    ts_str = run_ts.strftime("%Y-%m-%dT%H:%M:%SZ")
    centroids = centroids or {}

    grid = F.concat_ws("_", F.round("latitude", 2), F.round("longitude", 2))
    fire_daily = (
        df_fires.withColumn("metric_date", F.to_date("observed_at"))
        .withColumn("grid_cell", grid)
        .groupBy("metric_date", "region_id", "region_name")
        .agg(
            F.count("*").alias("detection_count"),
            F.countDistinct("grid_cell").alias("fire_event_count"),
            F.round(F.sum("frp"), 2).alias("total_frp_mw"),
            F.round(F.avg("frp"), 2).alias("mean_frp_mw"),
            F.round(F.max("frp"), 2).alias("max_frp_mw"),
            F.sum(F.when(F.col("confidence_level") == "high", 1).otherwise(0)).alias("high_conf_count"),
            F.sum(F.when(F.col("confidence_level") == "nominal", 1).otherwise(0)).alias("nominal_conf_count"),
            F.sum(F.when(F.col("daynight") == "D", 1).otherwise(0)).alias("day_count"),
            F.sum(F.when(F.col("daynight") == "N", 1).otherwise(0)).alias("night_count"),
            F.sum(F.when(F.col("satellite") == "N20", 1).otherwise(0)).alias("noaa20_count"),
            F.sum(F.when(F.col("satellite") == "N21", 1).otherwise(0)).alias("noaa21_count"),
            F.max("observed_at").alias("last_observed_at"),
            # Where the activity actually is: the mean position of the day's detections.
            F.round(F.avg("latitude"), 4).alias("centroid_lat"),
            F.round(F.avg("longitude"), 4).alias("centroid_lon"),
            # The FRP-weighted position is an aggregate over an aggregate, which the
            # analyser refuses inside a single agg(); the sums are collected here and
            # the division happens one step later.
            F.sum(F.col("frp") * F.col("latitude")).alias("_frp_lat_sum"),
            F.sum(F.col("frp") * F.col("longitude")).alias("_frp_lon_sum"),
            F.sum("frp").alias("_frp_sum"),
        )
        .withColumn(
            "frp_weighted_lat",
            F.round(F.col("_frp_lat_sum") / F.greatest(F.col("_frp_sum"), F.lit(1e-9)), 4),
        )
        .withColumn(
            "frp_weighted_lon",
            F.round(F.col("_frp_lon_sum") / F.greatest(F.col("_frp_sum"), F.lit(1e-9)), 4),
        )
        .drop("_frp_lat_sum", "_frp_lon_sum", "_frp_sum")
    )

    weather_daily = (
        df_weather.withColumn("metric_date", F.to_date("observed_at"))
        .groupBy("metric_date", "region_id")
        .agg(
            F.round(F.max(F.when(F.col("variable") == "temperature_2m", F.col("value"))), 2).alias("temp_max_c"),
            F.round(F.min(F.when(F.col("variable") == "relative_humidity_2m", F.col("value"))), 2).alias("rh_min_pct"),
            F.round(F.sum(F.when(F.col("variable") == "precipitation", F.col("value"))), 2).alias("precip_daily_mm"),
            F.round(F.max(F.when(F.col("variable") == "wind_speed_10m", F.col("value"))), 2).alias("wind_max_kmh"),
        )
    )

    joined = fire_daily.join(weather_daily, on=["metric_date", "region_id"], how="left")

    # Fallback baseline: the region's own median over the days present in the lake.
    # It is the honest choice when no archive baseline exists for this window, and
    # it is labelled as such in `indicator_basis`.
    region_median = (
        joined.groupBy("region_id")
        .agg(F.expr("percentile_approx(detection_count, 0.5)").cast("double").alias("recent_median"))
    )
    joined = joined.join(region_median, on="region_id", how="left")

    region_rows = [(rid, name, lat, lon) for rid, (name, lat, lon) in centroids.items()]
    region_schema = StructType([
        StructField("region_id", StringType(), False),
        StructField("region_name_ref", StringType(), True),
        StructField("region_lat", DoubleType(), True),
        StructField("region_lon", DoubleType(), True),
    ])
    if region_rows:
        joined = joined.join(spark.createDataFrame(region_rows, region_schema), on="region_id", how="left")
    else:
        joined = (joined.withColumn("region_name_ref", F.lit(None).cast("string"))
                  .withColumn("region_lat", F.lit(None).cast("double"))
                  .withColumn("region_lon", F.lit(None).cast("double")))

    factor_udf = F.udf(indicator.weather_factor, DoubleType())
    # The percentile below is only a rank among the few days present in the lake, not
    # a historical distribution, so the level is classified from the ratio alone. The
    # percentile-aware path is reserved for `build_baseline_rows`, which has 5+ years.
    level_udf = F.udf(indicator.classify_ratio, StringType())

    w_rank = Window.partitionBy("metric_date").orderBy(F.desc("anomaly_ratio"), F.desc("total_frp_mw"))

    with_expected = (
        joined
        .withColumn("weather_factor", F.round(factor_udf("temp_max_c", "wind_max_kmh", "precip_daily_mm"), 4))
        .withColumn("baseline_detections", F.col("recent_median").cast("double"))
        .withColumn("indicator_basis", F.lit("recent_window"))
        .withColumn(
            "expected_detections",
            F.round(F.greatest(
                F.lit(indicator.weather_model()["min_expected"]),
                F.col("baseline_detections") * F.col("weather_factor"),
            ), 4),
        )
        .withColumn("anomaly_ratio", F.round(F.col("detection_count") / F.col("expected_detections"), 4))
    )

    pct_window = Window.partitionBy("region_id").orderBy("detection_count")
    return (
        with_expected
        # Rank of this region-day among the days of the same region present in the
        # lake. Reported for context only: it never drives `indicator_level`, because
        # a rank over three days is not a historical distribution.
        .withColumn("anomaly_percentile",
                    F.round(100.0 * F.percent_rank().over(pct_window), 2))
        .withColumn("indicator_level", level_udf("anomaly_ratio"))
        # `anomaly_level` is kept as the historical name so dashboards and reports
        # written before this change keep working; it is the same column.
        .withColumn("anomaly_level", F.col("indicator_level"))
        .withColumn("daily_severity_rank", F.dense_rank().over(w_rank))
        .withColumn("generated_at", F.lit(ts_str))
        .drop("recent_median", "region_name_ref")
    )


# ---------------------------------------------------------------------------
# Events dataset (map grain)
# ---------------------------------------------------------------------------
def build_events_df(df_fires: DataFrame, df_story: DataFrame, run_ts: datetime) -> DataFrame:
    """One row per grid cell and day: the dots the map draws."""
    ts_str = run_ts.strftime("%Y-%m-%dT%H:%M:%SZ")
    gridded = (
        df_fires.withColumn("metric_date", F.to_date("observed_at"))
        .withColumn("grid_cell", F.concat_ws("_", F.round("latitude", 2), F.round("longitude", 2)))
    )
    events = (
        gridded.groupBy("metric_date", "grid_cell", "region_id", "region_name")
        .agg(
            F.round(F.avg("latitude"), 4).alias("latitude"),
            F.round(F.avg("longitude"), 4).alias("longitude"),
            F.count("*").alias("detection_count"),
            F.round(F.max("frp"), 2).alias("frp_max_mw"),
            F.round(F.sum("frp"), 2).alias("frp_sum_mw"),
            F.max("confidence_level").alias("confidence_top"),
            F.concat_ws(",", F.sort_array(F.collect_set("satellite"))).alias("sensors"),
            F.sum(F.when(F.col("daynight") == "N", 1).otherwise(0)).alias("night_count"),
            F.max("observed_at").alias("last_observed_at"),
        )
    )
    levels = df_story.select("metric_date", "region_id", "indicator_level", "anomaly_ratio")
    return (
        events.join(levels, on=["metric_date", "region_id"], how="left")
        .withColumn("generated_at", F.lit(ts_str))
    )


# ---------------------------------------------------------------------------
# Governance dataset
# ---------------------------------------------------------------------------
def build_governance_df(
    spark: SparkSession,
    df_fires: DataFrame,
    df_weather: DataFrame,
    df_quarantine: DataFrame | None,
    df_story: DataFrame,
    run_ts: datetime,
    silver_partitions: int = 0,
) -> DataFrame:
    ts_str = run_ts.strftime("%Y-%m-%dT%H:%M:%SZ")
    today_str = run_ts.strftime("%Y-%m-%d")
    rows: list[tuple[str, str, str, str, str, float, str]] = []

    fire_cols = set(df_fires.columns)
    outlier_expr = (
        F.when(F.col("frp_outlier").cast("boolean") == F.lit(True), 1).otherwise(0)
        if "frp_outlier" in fire_cols
        else F.lit(0)
    )
    revised_expr = (
        F.when(F.col("record_status") == "revised", 1).otherwise(0)
        if "record_status" in fire_cols
        else F.lit(0)
    )
    flagged_expr = (
        F.when(F.coalesce(F.col("quality_flags").cast("string"), F.lit("")) != "", 1).otherwise(0)
        if "quality_flags" in fire_cols
        else F.lit(0)
    )

    if "processed_at" in fire_cols and "observed_at" in fire_cols:
        latency_expr = F.expr(
            "percentile_approx((unix_timestamp(processed_at) - unix_timestamp(observed_at)) / 3600.0, 0.5)"
        )
    elif "ingested_at" in fire_cols and "observed_at" in fire_cols:
        latency_expr = F.expr(
            "percentile_approx((unix_timestamp(ingested_at) - unix_timestamp(observed_at)) / 3600.0, 0.5)"
        )
    else:
        latency_expr = F.lit(0.0)

    fire_vol = (
        df_fires.withColumn("metric_date", F.to_date("observed_at"))
        .groupBy("metric_date", "satellite")
        .agg(
            F.count("*").cast("double").alias("kpi_value"),
            F.sum(outlier_expr).cast("double").alias("outlier_cnt"),
            F.sum(revised_expr).cast("double").alias("revised_cnt"),
            F.sum(flagged_expr).cast("double").alias("flagged_cnt"),
            latency_expr.cast("double").alias("median_latency_hours"),
        )
        .collect()
    )

    for r in fire_vol:
        mdate = str(r["metric_date"])
        sat = str(r["satellite"])
        total = float(r["kpi_value"] or 0.0)
        denom = total if total > 0 else 1.0
        rows.append((ts_str, mdate, "firms_nrt", sat, "valid_ingestion_volume", total, "records"))
        rows.append((ts_str, mdate, "firms_nrt", sat, "frp_outlier_rate_pct",
                     round(100.0 * float(r["outlier_cnt"] or 0.0) / denom, 4), "percent"))
        rows.append((ts_str, mdate, "firms_nrt", sat, "revision_rate_pct",
                     round(100.0 * float(r["revised_cnt"] or 0.0) / denom, 4), "percent"))
        rows.append((ts_str, mdate, "firms_nrt", sat, "schema_compliance_rate_pct",
                     round(100.0 * (total - float(r["flagged_cnt"] or 0.0)) / denom, 4), "percent"))
        rows.append((ts_str, mdate, "firms_nrt", sat, "flagged_records_rate_pct",
                     round(100.0 * float(r["flagged_cnt"] or 0.0) / denom, 4), "percent"))
        rows.append((ts_str, mdate, "firms_nrt", sat, "median_ingestion_latency_h",
                     round(float(r["median_latency_hours"] or 0.0), 2), "hours"))

    # Quarantine: the count and the reason mix, which is what a reviewer checks first.
    if df_quarantine is not None and df_quarantine.head(1):
        q_df = df_quarantine
        if "source" not in q_df.columns:
            q_df = q_df.withColumn("source", F.lit("firms_nrt"))
        q_counts = q_df.groupBy("source", "reason").count().collect()
        total_valid = df_fires.count()
        total_rej = sum(int(r["count"]) for r in q_counts)
        denom = float(max(total_valid + total_rej, 1))
        rows.append((ts_str, today_str, "firms_nrt", "all", "rejected_records_n",
                     float(total_rej), "records"))
        for r in q_counts:
            rows.append((
                ts_str, today_str, str(r["source"]), str(r["reason"]),
                "quarantine_rejection_rate_pct",
                round(100.0 * float(r["count"]) / denom, 4), "percent",
            ))

    # Data health: how fresh the data is and how much of it is a repeat of itself.
    fire_total = float(max(df_fires.count(), 1))
    for col_name in sorted(fire_cols):
        if col_name in {"latitude", "longitude"}:
            continue
        null_cnt = df_fires.filter(F.col(col_name).isNull()).count()
        rows.append((ts_str, today_str, "firms_nrt", col_name, "null_rate_pct",
                     round(100.0 * float(null_cnt) / fire_total, 4), "percent"))

    cell_stats = (
        df_fires.withColumn("metric_date", F.to_date("observed_at"))
        .withColumn("grid_cell", F.concat_ws("_", F.round("latitude", 2), F.round("longitude", 2)))
        .agg(F.count("*").alias("n"), F.countDistinct("grid_cell", "metric_date").alias("cells"))
        .collect()[0]
    )
    cell_denom = float(max(int(cell_stats["n"]), 1))
    rows.append((ts_str, today_str, "firms_nrt", "all", "near_duplicate_cell_rate_pct",
                 round(100.0 * (cell_denom - float(cell_stats["cells"])) / cell_denom, 4), "percent"))
    rows.append((ts_str, today_str, "firms_nrt", "all", "distinct_event_cells",
                 float(cell_stats["cells"]), "cells"))

    latest = df_fires.agg(F.max("observed_at").alias("latest")).collect()[0]["latest"]
    if latest is not None:
        age_h = (run_ts - latest.replace(tzinfo=timezone.utc)).total_seconds() / 3600.0
        rows.append((ts_str, today_str, "firms_nrt", "all", "watermark_age_h",
                     round(age_h, 2), "hours"))
        rows.append((ts_str, today_str, "firms_nrt", "all", "latest_observation",
                     float(latest.timestamp()), "epoch_seconds"))
    rows.append((ts_str, today_str, "pipeline", "all", "silver_partition_count",
                 float(silver_partitions), "partitions"))

    # Weather KPIs.
    weather_cols = set(df_weather.columns)
    imp_expr = (
        F.when(F.col("imputed").cast("boolean") == F.lit(True), 1).otherwise(0)
        if "imputed" in weather_cols
        else F.lit(0)
    )
    z_expr = (
        F.when(F.coalesce(F.col("quality_flags").cast("string"), F.lit("")).contains("zscore_gt4"), 1).otherwise(0)
        if "quality_flags" in weather_cols
        else F.lit(0)
    )
    weather_stats = (
        df_weather.groupBy("variable")
        .agg(
            F.count("*").alias("n"),
            F.sum(F.when(F.col("value").isNull(), 1).otherwise(0)).alias("null_n"),
            F.sum(imp_expr).alias("imp_n"),
            F.sum(z_expr).alias("z_n"),
        )
        .collect()
    )
    for r in weather_stats:
        var = str(r["variable"])
        n = float(max(int(r["n"]), 1))
        rows.append((ts_str, today_str, "open_meteo", var, "null_rate_pct",
                     round(100.0 * float(r["null_n"] or 0.0) / n, 4), "percent"))
        rows.append((ts_str, today_str, "open_meteo", var, "imputation_rate_pct",
                     round(100.0 * float(r["imp_n"] or 0.0) / n, 4), "percent"))
        rows.append((ts_str, today_str, "open_meteo", var, "extreme_zscore_rate_pct",
                     round(100.0 * float(r["z_n"] or 0.0) / n, 4), "percent"))

    # Indicator health and sensitivity: how much the published level depends on the bands.
    story_rows = df_story.select("anomaly_ratio", "indicator_level").collect()
    ratios = [(float(r["anomaly_ratio"]), str(r["indicator_level"]))
              for r in story_rows if r["anomaly_ratio"] is not None]
    if ratios:
        for name, bands in indicator.sensitivity_sets().items():
            changed = sum(1 for ratio, level in ratios
                          if indicator.classify_ratio(ratio, bands) != level)
            rows.append((ts_str, today_str, "indicator", name, "indicator_sensitivity_changed_pct",
                         round(100.0 * changed / len(ratios), 4), "percent"))
        rows.append((ts_str, today_str, "indicator", "all", "region_days_observed",
                     float(len(ratios)), "region_days"))
        level_counts = df_story.groupBy("indicator_level").count().collect()
        for r in level_counts:
            rows.append((ts_str, today_str, "indicator", str(r["indicator_level"]),
                         "region_days_at_level", float(r["count"]), "region_days"))

    for definition in indicator.definition_rows():
        rows.append((ts_str, today_str, "indicator", str(definition["dimension"]),
                     str(definition["kpi_name"]), float(definition["kpi_value"]),
                     str(definition["unit"])))

    gov_schema = StructType([
        StructField("generated_at", StringType(), False),
        StructField("metric_date", StringType(), False),
        StructField("source", StringType(), False),
        StructField("dimension", StringType(), False),
        StructField("kpi_name", StringType(), False),
        StructField("kpi_value", DoubleType(), False),
        StructField("unit", StringType(), False),
    ])
    return spark.createDataFrame(rows, schema=gov_schema)


LONG_SCHEMA = StructType([
    StructField("generated_at", StringType(), False),
    StructField("metric_date", StringType(), False),
    StructField("source", StringType(), False),
    StructField("dimension", StringType(), False),
    StructField("kpi_name", StringType(), False),
    StructField("kpi_value", DoubleType(), False),
    StructField("unit", StringType(), False),
])


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
def run_gold_pipeline(run_ts: datetime | None = None) -> dict:
    run_ts = run_ts or datetime.now(timezone.utc)
    stamp = run_ts.strftime("%Y%m%d_%H%M%S")
    silver_dir, gold_dir = _resolve_datalake_dirs()
    gold_dir.mkdir(parents=True, exist_ok=True)

    fire_files = sorted(silver_dir.glob("fire_detections_*.parquet"))
    weather_files = sorted(silver_dir.glob("weather_hourly_*.parquet"))
    quarantine_files = sorted((silver_dir / "_quarantine").glob("rejected_*.parquet"))
    if not fire_files:
        raise FileNotFoundError(f"no Silver fire partitions under {silver_dir}")

    centroids = load_region_centroids()
    baseline_rows = load_calendar_baseline()

    spark = get_spark()
    try:
        with tempfile.TemporaryDirectory(prefix="spark_silver_stage_") as tmp:
            stage_path = Path(tmp)
            df_fires = _read_silver_parquet_spark(spark, fire_files, stage_path, "fires")
            df_weather = _read_silver_parquet_spark(spark, weather_files, stage_path, "weather")
            df_quarantine = (
                _read_silver_parquet_spark(spark, quarantine_files, stage_path, "quarantine")
                if quarantine_files
                else None
            )

            story_df = build_storytelling_df(spark, df_fires, df_weather, run_ts, centroids)
            events_df = build_events_df(df_fires, story_df, run_ts)
            gov_df = build_governance_df(
                spark, df_fires, df_weather, df_quarantine, story_df, run_ts,
                silver_partitions=len(fire_files),
            )
            baseline_df = None
            if baseline_rows:
                baseline_payload = build_baseline_rows(baseline_rows, run_ts, centroids)
                if baseline_payload:
                    baseline_df = spark.createDataFrame(
                        [baseline.to_tuple(row) for row in baseline_payload],
                        schema=StructType([StructField(name, dtype, True) for name, dtype in BASELINE_SCHEMA]),
                    )

            outputs = {
                "governance": gold_dir / f"governance_{stamp}.parquet",
                "storytelling": gold_dir / f"storytelling_{stamp}.parquet",
                "events": gold_dir / f"events_{stamp}.parquet",
                "baseline": gold_dir / f"baseline_{stamp}.parquet",
            }
            frames = {
                "governance": gov_df,
                "storytelling": story_df,
                "events": events_df,
                "baseline": baseline_df,
            }
            written: dict[str, int] = {}
            for name, frame in frames.items():
                if frame is None:
                    continue
                pdf = frame.toPandas()
                pdf.to_parquet(outputs[name], index=False,
                               coerce_timestamps="us", allow_truncated_timestamps=True)
                written[name] = int(len(pdf))
            return {
                "status": "committed",
                "run_ts": run_ts.isoformat(),
                **{f"{name}_file": path.name for name, path in outputs.items() if name in written},
                **{f"{name}_rows": rows for name, rows in written.items()},
            }
    finally:
        spark.stop()
