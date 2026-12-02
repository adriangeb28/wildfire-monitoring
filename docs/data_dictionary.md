# Data dictionary

Everything the system stores, in one place: the canonical model of the course, the
hazard-specific tables, the two Silver schemas, the four Gold datasets and the
reference layers. Units are declared per column and never inferred at read time.

Two naming notes apply throughout.

- The course model calls the time column `timestamp`. A reserved word in SQL, so it is
  `observed_at` here, always `TIMESTAMPTZ` in UTC. Mapping: `timestamp == observed_at`.
- The course model calls the grouping table `event_group`. In this domain a group is a
  fire event, so the physical table is `fire_event_member` and `event_group` is a view
  over it that exposes `group_id, event_id`.

---

## 1. Canonical model (`sql/schema.sql`)

### `source` — catalogue of every data source

| Column | Type | Unit / values | Notes |
|---|---|---|---|
| `source_id` | TEXT PK | `firms_archive` \| `firms_nrt_viirs` \| `open_meteo_historical` \| `open_meteo_forecast` | Stable identifier used by every other table |
| `name` | TEXT | — | Human-readable name |
| `url` | TEXT | — | Entry point actually used |
| `format` | TEXT | `csv` \| `json` | Payload format of the response |
| `role` | TEXT | `historical` \| `incremental` | Which ingestion mode feeds it |
| `license` | TEXT | — | NASA EOSDIS open data \| CC BY 4.0 |
| `attribution` | TEXT | — | Citation text the provider requires |
| `status` | TEXT | `active` \| `frozen` \| `retired` | `retired` records the 2026 sensor changes |
| `notes` | TEXT | — | Free text |

### `event` — canonical observation, one row per source record

| Column | Type | Unit | Rule |
|---|---|---|---|
| `event_id` | TEXT PK | — | Deterministic SHA-256 hash of source + position + timestamp. Never a serial |
| `source` | TEXT FK → `source` | — | Provenance |
| `event_type` | TEXT | `fire_detection` | Only type in this project |
| `observed_at` | TIMESTAMPTZ | UTC | Parcel time of the overpass. Naive datetimes are rejected |
| `latitude`, `longitude` | DOUBLE | degrees, WGS84 | Validated against the region polygons |
| `severity` | DOUBLE | MW | Fire Radiative Power |
| `severity_unit` | TEXT | `MW` | Declared, never inferred |
| `raw_reference` | TEXT | — | `source_YYYYMMDD_HHMMSS.ext` + line number |
| `content_hash` | TEXT | — | SHA-256 of the normalised row. A new hash for the same `event_id` means *revised* |
| `ingested_at` | TIMESTAMPTZ | UTC | Default `now()` |
| `updated_at` | TIMESTAMPTZ | UTC | Set when a revision is stored |

### `ingestion_run` — auditable record of each execution

| Column | Type | Unit | Notes |
|---|---|---|---|
| `run_id` | BIGSERIAL PK | — | |
| `source` | TEXT FK | — | |
| `partition` | TEXT | — | e.g. `2019\|VIIRS_NOAA20_SP` |
| `mode` | TEXT | `historical` \| `incremental` | CHECK constraint |
| `status` | TEXT | `started` \| `committed` \| `failed` | CHECK constraint |
| `rows_in`, `rows_new`, `rows_updated`, `rows_rejected` | INTEGER | rows | Counters of the run |
| `watermark_before`, `watermark_after` | TIMESTAMPTZ | UTC | Written only on commit |
| `error_message` | TEXT | — | Filled when `status = failed` |
| `started`, `finished` | TIMESTAMPTZ | UTC | |

### `ingestion_state` — incremental state per source

| Column | Type | Unit | Notes |
|---|---|---|---|
| `source_id` | TEXT PK FK | — | |
| `watermark` | TIMESTAMPTZ | UTC | F3: `max(acq_date + acq_time)`; F4: `max(hourly.time)` |
| `last_success` | TIMESTAMPTZ | UTC | Last committed run |
| `last_run_id` | BIGINT FK | — | |
| `http_etag`, `http_last_modified` | TEXT | — | Kept because FIRMS does not send them: the absence is itself the evidence for the content-hash design |

### `rejected_record` — quarantine

| Column | Type | Unit | Notes |
|---|---|---|---|
| `rejected_id` | BIGSERIAL PK | — | |
| `run_id` | BIGINT FK | — | Which run rejected it |
| `source` | TEXT FK | — | |
| `reason` | TEXT | enumerated | `frp_nonpositive`, `missing_frp`, `bad_acq_time`, `outside_colombia`, `lat_out_of_range`, `lon_out_of_range`, `in_the_future`, `bright_ti4_implausible`, … |
| `payload` | JSONB | — | The original row, unmodified |
| `raw_reference` | TEXT | — | |
| `rejected_at` | TIMESTAMPTZ | UTC | |

### `event_group` — view over `fire_event_member`

| Column | Type | Notes |
|---|---|---|
| `group_id` | TEXT | Equals `fire_event_id` |
| `event_id` | TEXT | Member detection |

---

## 2. Hazard-specific tables

### `fire_detection` — attributes of a hotspot detection

| Column | Type | Unit | Rule |
|---|---|---|---|
| `event_id` | TEXT PK FK → `event` | — | 1:1 with the canonical row |
| `region_id` | TEXT FK → `region` | — | Point-in-polygon assignment |
| `brightness` | DOUBLE | K | MODIS channel |
| `bright_ti4`, `bright_ti5` | DOUBLE | K | VIIRS channels. Outside 200–400 K the value is nulled and flagged |
| `frp` | DOUBLE | MW | Severity measure |
| `confidence_raw` | TEXT | `l`\|`n`\|`h` (VIIRS), 0–100 (MODIS) | Kept verbatim so the mapping can be re-derived |
| `confidence_norm` | SMALLINT | 0–100 | Harmonised scale |
| `satellite` | TEXT | `N`, `1`, `20`, `21` | |
| `instrument` | TEXT | `MODIS` \| `VIIRS` | |
| `scan`, `track` | DOUBLE | 1 | Pixel geometry as delivered |
| `daynight` | TEXT | `D` \| `N` | |
| `product_version` | TEXT | `NRT` \| `SP` | NRT records are replaced by SP with a ~5-month lag |

### `fire_event` — detections grouped in space and time

| Column | Type | Unit | Rule |
|---|---|---|---|
| `fire_event_id` | TEXT PK | — | Hash of rounded centroid + `first_seen` |
| `region_id` | TEXT FK | — | |
| `first_seen`, `last_seen` | TIMESTAMPTZ | UTC | |
| `centroid_lat`, `centroid_lon` | DOUBLE | degrees, WGS84 | |
| `n_detections` | INTEGER | count | |
| `frp_sum`, `frp_max` | DOUBLE | MW | |
| `sensor_set` | TEXT[] | — | Which sensors contributed |
| `cluster_params` | JSONB | — | `eps_space_km`, `eps_time_h`, `method`. **Declared** parameters; the delivered grouping is the grid-cell heuristic, see §4 |

### `weather_observation` — continuous field, not an event

| Column | Type | Unit | Rule |
|---|---|---|---|
| `region_id` | TEXT FK | — | Composite PK part |
| `observed_at` | TIMESTAMPTZ | UTC | Composite PK part |
| `variable` | TEXT | `temperature_2m` \| `relative_humidity_2m` \| `precipitation` \| `wind_speed_10m` \| `vapour_pressure_deficit` | Long format: one row per variable |
| `value` | DOUBLE | see `unit` | |
| `unit` | TEXT | `°C`, `%`, `mm`, `km/h`, `kPa` | |
| `source` | TEXT | `open_meteo_historical` \| `open_meteo_forecast` | |
| `model` | TEXT | `era5` \| `era5_land` \| `ifs` | F2 and F4 do not share a model |
| `grid_resolution_deg` | DOUBLE | degrees | ERA5 is 0.25° (~28 km) |
| `raw_reference` | TEXT | — | |

### `region` — 33 administrative units

| Column | Type | Unit | Rule |
|---|---|---|---|
| `region_id` | TEXT PK | `CO-XXX` | geoBoundaries `shapeISO` |
| `name` | TEXT | — | |
| `level` | TEXT | `department` | 32 departments + Bogotá D.C. |
| `centroid_lat`, `centroid_lon` | DOUBLE | degrees | Used for the weather call; a centroid is not an area average |
| `geometry` | GEOMETRY(MULTIPOLYGON, 4326) | — | Point-in-polygon target |
| `source` | TEXT | — | geoBoundaries `gbOpen/COL/ADM1`, ODbL 1.0 |

---

## 3. Silver — `datalake_silver/*.parquet`

### `fire_detections` (28 columns)

| Column | Type | Unit | Rule |
|---|---|---|---|
| `event_id` | string | — | Deterministic hash; also the registry key |
| `source`, `product` | string | — | |
| `satellite`, `instrument` | category | — | |
| `observed_at` | datetime64[ns, UTC] | UTC | Built from `acq_date` + zero-padded `acq_time` |
| `acq_date` | datetime64[ns] | date | Kept as delivered |
| `latitude`, `longitude` | float64 | degrees | |
| `region_id`, `region_name` | string | — | Point-in-polygon |
| `frp` | float64 | MW | |
| `bright_ti4`, `bright_ti5` | float64 | K | Implausible values nulled + flagged |
| `scan`, `track` | float64 | 1 | |
| `confidence_raw` | string | code | |
| `confidence_level` | category (ordered) | `unknown < low < nominal < high` | |
| `daynight` | category | `D` \| `N` | |
| `product_version` | string | `NRT` \| `SP` | |
| `frp_outlier` | bool | — | IQR fence on `log10(frp)` per satellite; flagged, **never deleted** |
| `frp_log_z` | float64 | σ | Secondary z-score, stored for inspection |
| `quality_flags` | string | `;`-separated | e.g. `bright_ti4_implausible` |
| `content_hash` | string | — | SHA-256 of the normalised row; drives new/revised/duplicate |
| `record_status` | string | `new` \| `revised` | `duplicate` rows are dropped, not stored |
| `bronze_file`, `bronze_row` | string / int64 | — | Lineage: the exact raw file and CSV line |
| `processed_at` | datetime64[ns, UTC] | UTC | |

Required (a null rejects the row): `event_id`, `source`, `satellite`, `observed_at`,
`latitude`, `longitude`, `region_id`, `frp`, `content_hash`, `bronze_file`.

### `weather_hourly` (15 columns)

| Column | Type | Unit | Rule |
|---|---|---|---|
| `weather_key` | string | — | Registry key: region + time + variable + source |
| `source` | string | — | |
| `region_id` | string | — | |
| `observed_at` | datetime64[ns, UTC] | UTC | `timezone=UTC` forced on every request |
| `variable` | category | — | |
| `value` | float64 | see `unit` | |
| `unit` | string | — | |
| `is_forecast` | bool | — | Past days vs forecast days |
| `lead_hours` | float64 | h | 0 or negative for the past |
| `imputed` | bool | — | Gaps ≤ 3 h are linearly interpolated and flagged; longer gaps stay null |
| `quality_flags` | string | — | e.g. `out_of_range`, `zscore_gt4` |
| `content_hash` | string | — | |
| `record_status` | string | — | |
| `bronze_file` | string | — | |
| `processed_at` | datetime64[ns, UTC] | UTC | |

---

## 4. Gold — `datalake_gold/*.parquet`

Four datasets per run. The dashboards read **only** these files.

### `governance_*` — long format, seven columns

| Column | Type | Unit | Notes |
|---|---|---|---|
| `generated_at` | string | ISO-8601 UTC | Run time |
| `metric_date` | string | date | Observation date, or the run date for point-in-time KPIs |
| `source` | string | — | `firms_nrt` \| `open_meteo` \| `indicator` \| `pipeline` |
| `dimension` | string | — | Satellite, field, region, level or reason the KPI is about |
| `kpi_name` | string | — | See the list below |
| `kpi_value` | double | see `unit` | |
| `unit` | string | `records`, `percent`, `hours`, `partition`, `region_days`, `ratio`, `percentile`, `constant`, or the indicator version string |

KPI names published:

*Volume and quality:* `valid_ingestion_volume`, `frp_outlier_rate_pct`,
`revision_rate_pct`, `schema_compliance_rate_pct`, `flagged_records_rate_pct`,
`median_ingestion_latency_h`, `null_rate_pct` (every fire and weather column),
`imputation_rate_pct`, `extreme_zscore_rate_pct`, `quarantine_rejection_rate_pct`,
`rejected_records_n`, `near_duplicate_cell_rate_pct`, `distinct_event_cells`.

*Data health:* `latest_observation` (epoch seconds), `watermark_age_h`,
`silver_partition_count`.

*Indicator:* `region_days_observed`, `region_days_at_level`,
`indicator_sensitivity_changed_pct` (one per band set), `indicator_version`,
`indicator_band_upper_ratio`, `indicator_band_upper_percentile`,
`indicator_<weather constant>`, `indicator_min_baseline_years`.

### `storytelling_*` — region × day

| Column | Type | Unit | Notes |
|---|---|---|---|
| `metric_date` | date | date | |
| `region_id`, `region_name` | string | — | |
| `detection_count` | long | detections | |
| `fire_event_count` | long | events | Distinct ~1.1 km grid cells that day |
| `total_frp_mw`, `mean_frp_mw`, `max_frp_mw` | double | MW | |
| `high_conf_count`, `nominal_conf_count` | long | detections | |
| `day_count`, `night_count` | long | detections | |
| `noaa20_count`, `noaa21_count` | long | detections | Per-sensor context |
| `last_observed_at` | timestamp | UTC | Recency of the region's data |
| `centroid_lat`, `centroid_lon` | double | degrees | Mean position of the day's detections |
| `frp_weighted_lat`, `frp_weighted_lon` | double | degrees | FRP-weighted position |
| `region_lat`, `region_lon` | double | degrees | Region centroid from `reference/` |
| `temp_max_c`, `rh_min_pct`, `precip_daily_mm`, `wind_max_kmh` | double | °C, %, mm, km/h | Daily weather drivers |
| `weather_factor` | double | 1 | Dimensionless; 1.0 at reference conditions |
| `baseline_detections` | double | detections | The fallback baseline (median of the region over the days in the lake) |
| `expected_detections` | double | detections | `max(1, baseline × weather_factor)` |
| `anomaly_ratio` | double | ratio | `detection_count / expected_detections` |
| `anomaly_percentile` | double | % | Rank among the days of the same region present in the lake. **Never drives the level** |
| `indicator_level` | string | — | `Very low` … `Extreme` (plus `Unknown`) |
| `indicator_basis` | string | — | `recent_window` here; see §5 |
| `anomaly_level` | string | — | Alias of `indicator_level`, kept for the Workshop 4 reports |
| `daily_severity_rank` | int | — | Dense rank of the day across all regions |
| `generated_at` | string | ISO-8601 UTC | |

### `events_*` — grid cell × day, the map grain

| Column | Type | Unit | Notes |
|---|---|---|---|
| `metric_date` | date | date | |
| `grid_cell` | string | — | `round(lat,2)_round(lon,2)`; 0.01° ≈ 1.1 km |
| `region_id`, `region_name` | string | — | |
| `latitude`, `longitude` | double | degrees | Mean position inside the cell |
| `detection_count` | long | detections | |
| `frp_max_mw`, `frp_sum_mw` | double | MW | |
| `confidence_top` | string | — | Highest confidence code in the cell |
| `sensors` | string | — | Comma-separated satellites that saw it |
| `night_count` | long | detections | |
| `last_observed_at` | timestamp | UTC | |
| `indicator_level`, `anomaly_ratio` | string / double | — | The region-day level, for colouring |
| `generated_at` | string | ISO-8601 UTC | |

### `baseline_*` — region × calendar window, historical comparison

| Column | Type | Unit | Notes |
|---|---|---|---|
| `generated_at` | string | ISO-8601 UTC | |
| `window_label` | string | — | e.g. `Jan 1-31` |
| `region_id`, `region_name` | string | — | |
| `region_lat`, `region_lon` | double | degrees | |
| `sensor` | string | — | `VIIRS_NOAA20` (the baseline sensor) |
| `observed_year` | string | year | The last year in the reference table |
| `observed_detections` | double | detections | |
| `baseline_mean` | double | detections | Mean of the earlier years |
| `baseline_p10/p25/p75/p90` | double | detections | Distribution of the baseline years |
| `n_baseline_years` | double | years | 5 here; the percentile scale needs ≥ 5 |
| `weather_factor` | double | 1 | From the observed year's weather |
| `expected_detections` | double | detections | `max(1, baseline_mean × weather_factor)` |
| `baseline_ratio` | double | ratio | `observed / baseline_mean`, before the weather term |
| `anomaly_ratio` | double | ratio | `observed / expected`, after the weather term |
| `anomaly_percentile` | double | % | Share of baseline years the observation exceeds |
| `indicator_level` | string | — | From the **percentile** here, because a real distribution exists |
| `indicator_basis` | string | — | `historical_window` |

---

## 5. `indicator_basis` — which baseline produced the row

| Value | Meaning | Where |
|---|---|---|
| `historical_window` | Multi-year archive baseline for the same calendar window and sensor | `baseline_*` |
| `recent_window` | Median of the region over the days present in the lake; used when no archive history exists for the window | `storytelling_*` |
| `weather_only` | Weather model only. Last resort, and the dashboard must flag it | reserved |

Consequence, stated in the report and in the dashboard: the November 2026 live rows are
`recent_window`, so their level is classified from the ratio; the January 2024 rows are
`historical_window`, so their level is classified from the percentile. Mixing the two
would be comparing a rank over three days with a rank over five years.

---

## 6. Reference layers — `reference/`

| File | Grain | Columns | Purpose |
|---|---|---|---|
| `regions_centroids.csv` | region | `region_id, name, lat, lon, n_parts` | Weather call points, map anchors |
| `regions_col_adm1.geojson` | region geometry | `shapeName`, `shapeISO` | Point-in-polygon, choropleth |
| `calendar_baseline.csv` | region × window × year | `region_id, region_name, window_label, sensor, year, detections, precip_mm, vpd_max_c, temp_max_c, window_days, source` | The multi-year baseline behind `baseline_*` |

`calendar_baseline.csv` is a **reference layer**, not a data lake: the FIRMS archive
partitions are git-ignored (see `docs/downloading.md`), so the baseline is materialised
once from the committed Workshop 1 panel by `tools/build_calendar_baseline.py`. Two
unit traps are recorded in the file itself rather than in someone's memory:
`precip_mm` is an accumulation over `window_days` (÷ 31 before it reaches the daily
weather model), and `detections` is per sensor (VIIRS NOAA-20 only, because pooling
sensors invents an 8.8× anomaly).

---

## 7. Units that are enforced, not assumed

| Quantity | Stored as | Conversion point |
|---|---|---|
| All timestamps | UTC (`TIMESTAMPTZ` / `datetime64[ns, UTC]` / ISO-8601 `Z`) | Request time: `timezone=UTC` on every Open-Meteo call |
| Coordinates | WGS84 decimal degrees | Point-in-polygon against `region.geometry` |
| Fire Radiative Power | MW | As delivered by FIRMS |
| Brightness temperature | K | Plausible range 200–400 K; outside → null + flag |
| Precipitation (hourly) | mm per hour | Summed to `precip_daily_mm` |
| Precipitation (window) | mm per `window_days` | Divided before the daily weather factor |
| Latent aggregation | ~1.1 km grid cell (0.01°) | Maps to `fire_event_count` and to `events_*` |
