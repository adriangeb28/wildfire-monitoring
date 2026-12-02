from __future__ import annotations

import os

import dash_bootstrap_components as dbc
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from dash import Dash, Input, Output, dcc, html

from dashboard.utils import (
    ANOMALY_COLORS,
    PALETTE,
    apply_standard_layout,
    build_header,
    load_gold_or_none,
    load_latest_gold,
    load_region_geojson,
)

SEVERITY_ORDER = ["Very low", "Low", "Normal", "Elevated", "Extreme"]

LEVEL_RANK = {level: index for index, level in enumerate(SEVERITY_ORDER)}

#: The limitations of the indicator, repeated in the dashboard on purpose: an
#: indicator shown without its limits reads as a claim about the future.
INDICATOR_LIMITATIONS = (
    "Detections are 375 m pixel flags, not fires; the dashboard counts pixels, not hectares.",
    "The weather term is a dimensionless covariate, not a fitted fire-weather index.",
    "One centroid weather value per department is not an area average (ERA5 cells are about 28 km).",
    "The percentile scale needs five or more baseline years; the live rows use a recent-window baseline.",
    "A department can be quiet overall and still hold one large fire.",
    "The indicator describes anomalous activity relative to expectation. It is not a forecast.",
)


def _kpi_card(title: str, value: str, subtitle: str, accent_color: str) -> dbc.Card:
    return dbc.Card(
        dbc.CardBody(
            [
                html.Div(title, className="text-muted small fw-semibold text-uppercase"),
                html.H3(value, className="fw-bold my-1", style={"color": accent_color}),
                html.Div(subtitle, className="text-secondary small"),
            ]
        ),
        className="shadow-sm border-0 h-100",
        style={"borderTop": f"4px solid {accent_color}"},
    )


def _build_severity_donut(df: pd.DataFrame) -> go.Figure:
    """Severity distribution as a ranked bar, not a pie.

    The dashboard guideline is explicit: use a bar, not a pie, once there are more
    than three categories. The indicator has five, and a bar also lets the levels keep
    their natural order instead of starting wherever the slice happens to be.
    """
    counts = (
        df["anomaly_level"]
        .value_counts()
        .reindex(SEVERITY_ORDER, fill_value=0)
        .reset_index()
    )
    counts.columns = ["anomaly_level", "region_days"]
    counts = counts[counts["region_days"] > 0]
    total = int(counts["region_days"].sum())

    fig = go.Figure(
        go.Bar(
            x=counts["region_days"],
            y=counts["anomaly_level"],
            orientation="h",
            marker_color=[ANOMALY_COLORS.get(level, PALETTE["grey"])
                          for level in counts["anomaly_level"]],
            text=[f"{int(v):,} ({100.0 * v / total:.0f}%)" if total else f"{int(v):,}"
                  for v in counts["region_days"]],
            textposition="outside",
            hovertemplate=("<b>%{y}</b><br>Department-days: %{x:,}<extra></extra>"),
        )
    )
    fig.update_yaxes(categoryorder="array", categoryarray=list(reversed(SEVERITY_ORDER)))
    return apply_standard_layout(
        fig,
        title="Wildfire Alert Severity Distribution (Department-Days)",
        xaxis_title="Department-days",
        yaxis_title="",
        source_note="Source: Gold Layer Storytelling Parquet (Weather-Conditioned Anomaly Classification)",
        show_legend=False,
    )


def _build_top_departments_bar(df: pd.DataFrame) -> go.Figure:
    rank_map = {lvl: idx for idx, lvl in enumerate(SEVERITY_ORDER)}
    df_tmp = df.copy()
    df_tmp["sev_num"] = df_tmp["anomaly_level"].map(rank_map).fillna(0)

    agg = (
        df_tmp.groupby("region_name", as_index=False)
        .agg(
            total_frp_mw=("total_frp_mw", "sum"),
            fire_event_count=("fire_event_count", "sum"),
            detection_count=("detection_count", "sum"),
            max_sev_num=("sev_num", "max"),
        )
        .sort_values("total_frp_mw", ascending=True)
        .tail(10)
    )
    inv_map = {idx: lvl for lvl, idx in rank_map.items()}
    agg["peak_severity"] = agg["max_sev_num"].map(inv_map)

    fig = px.bar(
        agg,
        x="total_frp_mw",
        y="region_name",
        color="peak_severity",
        orientation="h",
        color_discrete_map=ANOMALY_COLORS,
        category_orders={"peak_severity": SEVERITY_ORDER},
        custom_data=["fire_event_count", "detection_count"],
        labels={
            "total_frp_mw": "Cumulative Fire Radiative Power (MW)",
            "region_name": "Department",
            "peak_severity": "Peak Severity",
        },
    )
    fig.update_traces(
        texttemplate="%{x:,.0f} MW",
        textposition="outside",
        hovertemplate=(
            "<b>%{y}</b><br>"
            "Total Radiative Power: %{x:,.2f} MW<br>"
            "Consolidated Fire Events (~1 km²): %{customdata[0]:,}<br>"
            "Raw Satellite Hotspots: %{customdata[1]:,}<extra></extra>"
        ),
    )
    max_x = float(agg["total_frp_mw"].max()) * 1.25 if not agg.empty else 100
    fig.update_xaxes(range=[0, max_x])
    return apply_standard_layout(
        fig,
        title="Top 10 Most Affected Departments by Cumulative Fire Intensity (MW)",
        xaxis_title="Cumulative Fire Radiative Power (MW)",
        yaxis_title="Colombian Department",
        source_note="Source: Gold Layer Storytelling Parquet (Aggregated Across Selected Dates)",
        show_legend=True,
    )


def _build_temporal_trend_fig(df: pd.DataFrame) -> go.Figure:
    daily = (
        df.groupby("metric_date", as_index=False)
        .agg(
            detection_count=("detection_count", "sum"),
            fire_event_count=("fire_event_count", "sum"),
            expected_detections=("expected_detections", "sum"),
        )
        .sort_values("metric_date")
    )

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=daily["metric_date"],
            y=daily["detection_count"],
            mode="lines+markers+text",
            name="Observed Hotspot Pixels",
            text=daily["detection_count"].map(lambda v: f"{v:,}"),
            textposition="top center",
            line=dict(color=PALETTE["vermilion"], width=3),
            marker=dict(size=9),
        )
    )
    fig.add_trace(
        go.Scatter(
            x=daily["metric_date"],
            y=daily["fire_event_count"],
            mode="lines+markers+text",
            name="Distinct Fire Events (~1 km²)",
            text=daily["fire_event_count"].map(lambda v: f"{v:,}"),
            textposition="bottom center",
            line=dict(color=PALETTE["blue"], width=3),
            marker=dict(size=9),
        )
    )
    fig.add_trace(
        go.Scatter(
            x=daily["metric_date"],
            y=daily["expected_detections"],
            mode="lines+markers",
            name="Weather-Expected Baseline",
            line=dict(color=PALETTE["grey"], width=2, dash="dash"),
            marker=dict(size=7),
        )
    )
    fig.update_xaxes(type="category")
    max_y = float(daily["detection_count"].max()) * 1.22 if not daily.empty else 100
    fig.update_yaxes(range=[0, max_y])
    return apply_standard_layout(
        fig,
        title="Daily Wildfire Activity Trend: Observed vs. Weather-Expected Baseline",
        xaxis_title="Observation Date (UTC)",
        yaxis_title="Count (Detections / Events)",
        source_note="Source: Gold Layer Storytelling Parquet (Spatial Grid Clustering & Open-Meteo Baseline)",
        show_legend=True,
    )


def _build_source_comparison_fig(df: pd.DataFrame) -> go.Figure:
    by_date = (
        df.groupby("metric_date", as_index=False)
        .agg(
            noaa20_count=("noaa20_count", "sum"),
            noaa21_count=("noaa21_count", "sum"),
            day_count=("day_count", "sum"),
            night_count=("night_count", "sum"),
        )
        .sort_values("metric_date")
    )

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            x=by_date["metric_date"],
            y=by_date["noaa20_count"],
            name="NOAA-20 Satellite",
            marker_color=PALETTE["blue"],
            text=by_date["noaa20_count"],
            textposition="outside",
        )
    )
    fig.add_trace(
        go.Bar(
            x=by_date["metric_date"],
            y=by_date["noaa21_count"],
            name="NOAA-21 Satellite",
            marker_color=PALETTE["green"],
            text=by_date["noaa21_count"],
            textposition="outside",
        )
    )
    fig.add_trace(
        go.Bar(
            x=by_date["metric_date"],
            y=by_date["day_count"],
            name="Daytime Overpasses",
            marker_color=PALETTE["orange"],
            text=by_date["day_count"],
            textposition="outside",
        )
    )
    fig.add_trace(
        go.Bar(
            x=by_date["metric_date"],
            y=by_date["night_count"],
            name="Nighttime Overpasses",
            marker_color=PALETTE["purple"],
            text=by_date["night_count"],
            textposition="outside",
        )
    )
    fig.update_layout(barmode="group")
    fig.update_xaxes(type="category")
    max_val = max(
        float(by_date[["noaa20_count", "noaa21_count", "day_count", "night_count"]].max().max()) * 1.22,
        10,
    ) if not by_date.empty else 100
    fig.update_yaxes(range=[0, max_val])
    return apply_standard_layout(
        fig,
        title="Detection Breakdown by Satellite Sensor & Diurnal Cycle",
        xaxis_title="Observation Date (UTC)",
        yaxis_title="Valid Hotspot Detections",
        source_note="Source: Gold Layer Storytelling Parquet (VIIRS N20 vs N21 & Day/Night Flags)",
        show_legend=True,
    )


def _build_weather_drivers_fig(df: pd.DataFrame) -> go.Figure:
    fig = px.scatter(
        df,
        x="temp_max_c",
        y="fire_event_count",
        size="total_frp_mw",
        color="rh_min_pct",
        hover_name="region_name",
        custom_data=["metric_date", "wind_max_kmh", "anomaly_level", "total_frp_mw"],
        color_continuous_scale="YlOrRd_r",
        labels={
            "temp_max_c": "Daily Max Temperature (°C)",
            "fire_event_count": "Consolidated Fire Events (~1 km²)",
            "rh_min_pct": "Min Humidity (%)",
        },
    )
    fig.update_traces(
        marker=dict(line=dict(width=1, color="#1F2937"), opacity=0.85),
        hovertemplate=(
            "<b>%{hovertext}</b> (%{customdata[0]})<br>"
            "Max Temperature: %{x:.1f} °C<br>"
            "Consolidated Fire Events: %{y:,}<br>"
            "Cumulative Intensity: %{customdata[3]:,.2f} MW<br>"
            "Peak Wind Speed: %{customdata[1]:.1f} km/h<br>"
            "Alert Level: %{customdata[2]}<extra></extra>"
        ),
    )
    return apply_standard_layout(
        fig,
        title="Meteorological Drivers: Fire Events vs. Max Temperature & Min Humidity (Bubble Size = FRP)",
        xaxis_title="Daily Maximum Temperature (°C)",
        yaxis_title="Consolidated Fire Events (~1 km²)",
        source_note="Source: Gold Layer Storytelling Parquet (Joined NASA FIRMS & Open-Meteo Telemetry)",
        height=390,
        show_legend=False,
    )


def _build_narrative_summary(df: pd.DataFrame) -> dbc.Card:
    if df.empty:
        text = "No wildfire events match the current filter criteria. Broaden the date, department, or severity filter."
    else:
        total_det = int(df["detection_count"].sum())
        total_ev = int(df["fire_event_count"].sum())
        total_frp = float(df["total_frp_mw"].sum())
        extreme_cnt = int((df["anomaly_level"] == "Extreme").sum())
        top_row = df.sort_values(["anomaly_ratio", "total_frp_mw"], ascending=[False, False]).iloc[0]
        top_dept = str(top_row["region_name"])
        top_date = str(top_row["metric_date"])
        top_ratio = float(top_row["anomaly_ratio"])
        top_frp = float(top_row["total_frp_mw"])

        text = (
            f"Across the selected scope, satellites detected {total_det:,} thermal hotspots consolidated into "
            f"{total_ev:,} distinct ~1 km² wildfire events releasing {total_frp:,.2f} MW of cumulative radiative power. "
            f"A total of {extreme_cnt} department-day alerts reached 'Extreme' severity (>= 3x weather-adjusted baseline). "
            f"The most critical hotspot concentration occurred in {top_dept} on {top_date}, recording {top_frp:,.2f} MW "
            f"({top_ratio:.1f}x above expected activity under local temperature and humidity conditions), signaling "
            f"immediate priority for regional fire-response brigades."
        )

    return dbc.Card(
        dbc.CardBody(
            [
                html.Div(
                    [
                        dbc.Badge("EXECUTIVE NARRATIVE INSIGHT", color="danger", className="me-2"),
                        html.Span(
                            "Key Takeaway for Environmental & Emergency Decision-Makers",
                            className="fw-bold text-dark small",
                        ),
                    ],
                    className="mb-2",
                ),
                html.P(text, className="mb-0 text-dark", style={"lineHeight": "1.55"}),
            ]
        ),
        className="shadow-sm border-0 mb-3",
        style={"backgroundColor": "#FFF8F6", "borderLeft": f"5px solid {PALETTE['vermilion']}"},
    )


def _empty_figure(message: str, title: str, x_title: str, y_title: str) -> go.Figure:
    fig = go.Figure()
    fig.add_annotation(text=message, showarrow=False, x=0.5, y=0.5, xref="paper", yref="paper",
                       font=dict(size=12, color=PALETTE["grey"]))
    return apply_standard_layout(fig, title=title, xaxis_title=x_title, yaxis_title=y_title,
                                 show_legend=False)


def _build_events_map(story_df: pd.DataFrame, events_df: pd.DataFrame | None,
                      geojson: dict | None) -> go.Figure:
    """Recent fire events on a map, coloured by the department's current level."""
    title = "Recent fire events and current activity level"
    fig = go.Figure()
    shaded = False

    if geojson and story_df is not None and not story_df.empty:
        ranked = (
            story_df.assign(rank=story_df["indicator_level"].map(LEVEL_RANK))
            .dropna(subset=["rank"])
            .groupby("region_id", as_index=False)["rank"].max()
        )
        if not ranked.empty:
            fig.add_trace(go.Choropleth(
                geojson=geojson,
                locations=ranked["region_id"],
                z=ranked["rank"],
                featureidkey="properties.shapeISO",
                colorscale=[[0.0, PALETTE["blue"]], [0.25, PALETTE["green"]],
                            [0.5, PALETTE["orange"]], [0.75, PALETTE["vermilion"]],
                            [1.0, "#B91C1C"]],
                zmin=0,
                zmax=max(len(SEVERITY_ORDER) - 1, 1),
                marker_line_color="white",
                marker_line_width=0.5,
                colorbar=dict(title="Level", thickness=12,
                              tickvals=list(range(len(SEVERITY_ORDER))),
                              ticktext=SEVERITY_ORDER),
                hovertemplate="<b>%{location}</b><br>Highest level index: %{z}<extra></extra>",
                name="Department level",
            ))
            shaded = True

    if events_df is not None and not events_df.empty:
        weight = events_df["detection_count"].astype(float).clip(lower=1.0)
        fig.add_trace(go.Scattergeo(
            lon=events_df["longitude"],
            lat=events_df["latitude"],
            mode="markers",
            marker=dict(size=(weight ** 0.5 * 4).clip(upper=26),
                        color=PALETTE["vermilion"], opacity=0.55,
                        line=dict(width=0.5, color="white")),
            text=(events_df["region_name"].astype(str) + " · "
                  + events_df["metric_date"].astype(str)),
            customdata=events_df[["detection_count", "frp_max_mw"]].to_numpy(),
            hovertemplate=("<b>%{text}</b><br>Detections: %{customdata[0]:,.0f}"
                           "<br>Max FRP: %{customdata[1]:,.1f} MW<extra></extra>"),
            name="Fire events (~1 km cells)",
        ))

    if not fig.data:
        return _empty_figure(
            "No events_*.parquet in datalake_gold/ yet: run the Gold job to build the map",
            title, "Longitude", "Latitude")

    fig.update_geos(
        projection_type="mercator",
        fitbounds="locations",
        visible=not shaded,          # the choropleth already draws the country
        showcountries=not shaded,
        scope="south america",
        bgcolor="white",
    )
    fig.update_layout(height=470)
    return apply_standard_layout(fig, title=title, xaxis_title="", yaxis_title="",
                                 show_legend=True, height=470)


def _build_baseline_fig(baseline_df: pd.DataFrame | None) -> go.Figure:
    """Historical-versus-current: the observed window against its multi-year baseline."""
    title = "Historical versus current — observed window against the archive baseline"
    if baseline_df is None or baseline_df.empty:
        return _empty_figure(
            "No baseline_*.parquet in datalake_gold/ yet: run the Gold job to build it",
            title, "Detections in the window", "Department")

    frame = baseline_df.copy()
    frame["ratio"] = pd.to_numeric(frame["baseline_ratio"], errors="coerce")
    frame = frame.sort_values("ratio", ascending=False).head(12)
    frame = frame.sort_values("baseline_ratio")

    fig = go.Figure()
    fig.add_trace(go.Bar(
        y=frame["region_name"], x=pd.to_numeric(frame["baseline_mean"], errors="coerce"),
        orientation="h", name="Baseline mean (earlier years)", marker_color=PALETTE["sky"],
        hovertemplate="<b>%{y}</b><br>Baseline: %{x:,.1f} detections<extra></extra>",
    ))
    fig.add_trace(go.Bar(
        y=frame["region_name"], x=pd.to_numeric(frame["observed_detections"], errors="coerce"),
        orientation="h", name="Observed", marker_color=PALETTE["vermilion"],
        customdata=frame[["baseline_ratio", "indicator_level"]].to_numpy(),
        hovertemplate=("<b>%{y}</b><br>Observed: %{x:,.0f} detections<br>"
                       "Ratio: %{customdata[0]:.2f} · %{customdata[1]}<extra></extra>"),
    ))
    fig.update_layout(barmode="group")

    first = baseline_df.iloc[0]
    years = int(float(first.get("n_baseline_years", 0) or 0))
    note = (f"Window {first.get('window_label', 'n/a')} · sensor {first.get('sensor', 'n/a')} · "
            f"{years} baseline years · top 12 departments by observed/baseline")
    fig.add_annotation(text=note, xref="paper", yref="paper", x=0, y=-0.22,
                       showarrow=False, font=dict(size=10, color=PALETTE["grey"]),
                       xanchor="left")
    return apply_standard_layout(fig, title=title,
                                 xaxis_title="Detections in the window",
                                 yaxis_title="Department", show_legend=True, height=430)


def _build_indicator_panel(story_df: pd.DataFrame, governance_df: pd.DataFrame,
                           basis: str) -> list:
    """The indicator as a first-class panel: current levels, rules and limitations."""
    counts = (story_df["indicator_level"].value_counts()
              if story_df is not None and not story_df.empty else pd.Series(dtype=int))
    total = int(counts.sum())
    columns = []
    for level in SEVERITY_ORDER:
        count = int(counts.get(level, 0))
        share = (100.0 * count / total) if total else 0.0
        columns.append(dbc.Col(
            dbc.Card(dbc.CardBody([
                html.Div(level.upper(), className="text-muted small fw-semibold"),
                html.H4(f"{count}", className="fw-bold my-1",
                        style={"color": ANOMALY_COLORS.get(level, PALETTE["dark"])}),
                html.Div(f"{share:.0f}% of department-days", className="text-secondary small"),
            ]), className="shadow-sm border-0 h-100",
                style={"borderTop": f"4px solid {ANOMALY_COLORS.get(level, PALETTE['dark'])}"}),
            md=2, width=12))
    columns.append(dbc.Col(
        dbc.Card(dbc.CardBody([
            html.Div("BASELINE USED", className="text-muted small fw-semibold"),
            html.H6("archive window" if basis == "historical_window" else "recent window",
                    className="fw-bold my-1"),
            html.Div("Multi-year baseline for the same calendar window."
                     if basis == "historical_window"
                     else "Median of the days present in the lake, because no archive baseline "
                          "exists for this window yet.",
                     className="text-secondary small"),
        ]), className="shadow-sm border-0 h-100", style={"borderTop": f"4px solid {PALETTE['purple']}"}),
        md=2, width=12))

    band_rows = []
    if governance_df is not None and not governance_df.empty:
        bands = governance_df[governance_df["kpi_name"] == "indicator_band_upper_ratio"]
        for _, row in bands.sort_values("kpi_value").iterrows():
            upper = float(row["kpi_value"])
            band_rows.append(html.Tr([
                html.Td(str(row["dimension"])),
                html.Td("open ended" if upper >= 999.0 else f"<= {upper:.2f}"),
            ]))

    band_table = dbc.Table(
        [html.Thead(html.Tr([html.Th("Level"), html.Th("Upper bound of observed / expected")]))]
        + [html.Tbody(band_rows or [html.Tr([html.Td("not published in this Gold run"), html.Td("-")])])],
        bordered=False, hover=True, responsive=True, size="sm", className="mb-0",
    )

    return [
        html.H5("Wildfire Activity Indicator", className="fw-bold mb-1"),
        html.P("One value per department and day, from observed against expected detections.",
               className="text-muted small mb-3"),
        dbc.Row(columns, className="g-3 mb-3"),
        dbc.Row([
            dbc.Col(dbc.Card(dbc.CardBody([
                html.Div("RULE", className="text-muted small fw-semibold mb-2"),
                html.Code("expected = baseline x weather_factor", className="small"),
                html.Div("level = band of observed / expected", className="small text-muted mt-1"),
                band_table,
            ]), className="shadow-sm border-0 h-100"), md=6),
            dbc.Col(dbc.Card(dbc.CardBody([
                html.Div("LIMITATIONS", className="text-muted small fw-semibold mb-2"),
                html.Ul([html.Li(item, className="small text-muted") for item in INDICATOR_LIMITATIONS],
                        className="mb-0 ps-3"),
            ]), className="shadow-sm border-0 h-100",
                style={"borderLeft": f"5px solid {PALETTE['orange']}"}), md=6),
        ], className="g-3"),
    ]


def create_app() -> Dash:
    app = Dash(
        __name__,
        external_stylesheets=[dbc.themes.FLATLY],
        title="Wildfire Monitoring | Regional Storytelling",
    )

    df_init, fname_init = load_latest_gold("storytelling")
    ts_init = str(df_init["generated_at"].iloc[0]) if not df_init.empty else "N/A"
    date_options = [{"label": d, "value": d} for d in sorted(df_init["metric_date"].astype(str).unique())]
    dept_options = [{"label": r, "value": r} for r in sorted(df_init["region_name"].astype(str).unique())]
    sev_options = [{"label": s, "value": s} for s in SEVERITY_ORDER]

    app.layout = dbc.Container(
        [
            dcc.Interval(id="story-auto-refresh", interval=60_000, n_intervals=0),
            html.Div(
                build_header(
                    dashboard_title="Colombia Wildfire Risk & Environmental Storytelling Dashboard",
                    audience_label="FUNCTIONAL USER / EMERGENCY & ENVIRONMENTAL ANALYSTS",
                    last_updated=ts_init,
                    source_file=fname_init,
                    refresh_btn_id="story-refresh-btn",
                ),
                id="story-header-container",
            ),
            dbc.Card(
                dbc.CardBody(
                    dbc.Row(
                        [
                            dbc.Col(
                                [
                                    html.Label("Filter by Observation Date", className="small fw-semibold text-muted"),
                                    dcc.Dropdown(
                                        id="story-date-filter",
                                        options=date_options,
                                        multi=True,
                                        placeholder="All available dates",
                                    ),
                                ],
                                md=4,
                            ),
                            dbc.Col(
                                [
                                    html.Label("Filter by Department", className="small fw-semibold text-muted"),
                                    dcc.Dropdown(
                                        id="story-dept-filter",
                                        options=dept_options,
                                        multi=True,
                                        placeholder="All 26 active departments",
                                    ),
                                ],
                                md=4,
                            ),
                            dbc.Col(
                                [
                                    html.Label("Filter by Alert Severity Level", className="small fw-semibold text-muted"),
                                    dcc.Dropdown(
                                        id="story-sev-filter",
                                        options=sev_options,
                                        multi=True,
                                        placeholder="All severity levels",
                                    ),
                                ],
                                md=4,
                            ),
                        ],
                        className="g-3",
                    )
                ),
                className="shadow-sm border-0 mb-3",
            ),
            html.Div(id="story-narrative-container"),
            dbc.Row(id="story-kpi-cards", className="g-3 mb-3"),
            dbc.Row(
                [
                    dbc.Col(
                        dbc.Card(dbc.CardBody(dcc.Graph(id="story-map-chart", config={"displayModeBar": True})), className="shadow-sm border-0"),
                        lg=12,
                    ),
                ],
                className="g-3 mb-3",
            ),
            dbc.Row(
                [
                    dbc.Col(
                        dbc.Card(dbc.CardBody(dcc.Graph(id="story-baseline-chart", config={"displayModeBar": True})), className="shadow-sm border-0"),
                        lg=12,
                    ),
                ],
                className="g-3 mb-3",
            ),
            dbc.Row(
                [
                    dbc.Col(
                        dbc.Card(dbc.CardBody(dcc.Graph(id="story-donut-chart", config={"displayModeBar": True})), className="shadow-sm border-0"),
                        lg=5,
                    ),
                    dbc.Col(
                        dbc.Card(dbc.CardBody(dcc.Graph(id="story-top-dept-chart", config={"displayModeBar": True})), className="shadow-sm border-0"),
                        lg=7,
                    ),
                ],
                className="g-3 mb-3",
            ),
            dbc.Row(
                [
                    dbc.Col(
                        dbc.Card(dbc.CardBody(dcc.Graph(id="story-trend-chart", config={"displayModeBar": True})), className="shadow-sm border-0"),
                        lg=6,
                    ),
                    dbc.Col(
                        dbc.Card(dbc.CardBody(dcc.Graph(id="story-source-chart", config={"displayModeBar": True})), className="shadow-sm border-0"),
                        lg=6,
                    ),
                ],
                className="g-3 mb-3",
            ),
            dbc.Row(
                [
                    dbc.Col(
                        dbc.Card(dbc.CardBody(dcc.Graph(id="story-weather-chart", config={"displayModeBar": True})), className="shadow-sm border-0"),
                        lg=12,
                    ),
                ],
                className="g-3 mb-3",
            ),
            dbc.Card(
                dbc.CardBody(html.Div(id="story-indicator-container")),
                className="shadow-sm border-0 mb-4",
            ),
        ],
        fluid=True,
        style={"backgroundColor": PALETTE["bg_page"], "minHeight": "100vh", "padding": "18px 24px"},
    )

    @app.callback(
        Output("story-header-container", "children"),
        Output("story-narrative-container", "children"),
        Output("story-kpi-cards", "children"),
        Output("story-donut-chart", "figure"),
        Output("story-top-dept-chart", "figure"),
        Output("story-trend-chart", "figure"),
        Output("story-source-chart", "figure"),
        Output("story-weather-chart", "figure"),
        Output("story-map-chart", "figure"),
        Output("story-baseline-chart", "figure"),
        Output("story-indicator-container", "children"),
        Input("story-date-filter", "value"),
        Input("story-dept-filter", "value"),
        Input("story-sev-filter", "value"),
        Input("story-refresh-btn", "n_clicks"),
        Input("story-auto-refresh", "n_intervals"),
    )
    def update_storytelling(selected_dates, selected_depts, selected_sevs, _n_clicks, _n_intervals):
        df, fname = load_latest_gold("storytelling")
        df["metric_date"] = df["metric_date"].astype(str)
        last_ts = str(df["generated_at"].iloc[0]) if not df.empty else "N/A"

        filtered = df.copy()
        if selected_dates:
            filtered = filtered[filtered["metric_date"].isin(selected_dates)]
        if selected_depts:
            filtered = filtered[filtered["region_name"].isin(selected_depts)]
        if selected_sevs:
            filtered = filtered[filtered["anomaly_level"].isin(selected_sevs)]

        total_events = int(filtered["fire_event_count"].sum())
        total_detections = int(filtered["detection_count"].sum())
        total_frp = float(filtered["total_frp_mw"].sum())
        active_depts = int(filtered["region_name"].nunique())
        extreme_alerts = int((filtered["anomaly_level"] == "Extreme").sum())

        cards = [
            dbc.Col(
                _kpi_card(
                    "Consolidated Fire Events",
                    f"{total_events:,}",
                    f"From {total_detections:,} raw satellite hotspots",
                    PALETTE["blue"],
                ),
                md=3,
            ),
            dbc.Col(
                _kpi_card(
                    "Cumulative Fire Intensity",
                    f"{total_frp:,.1f} MW",
                    "Total Fire Radiative Power released",
                    PALETTE["vermilion"],
                ),
                md=3,
            ),
            dbc.Col(
                _kpi_card(
                    "Extreme Severity Alerts",
                    f"{extreme_alerts}",
                    "Department-days >= 3x expected baseline",
                    "#B91C1C",
                ),
                md=3,
            ),
            dbc.Col(
                _kpi_card(
                    "Affected Departments",
                    f"{active_depts}",
                    "Colombian ADM1 regions with active burns",
                    PALETTE["green"],
                ),
                md=3,
            ),
        ]

        header = build_header(
            dashboard_title="Colombia Wildfire Risk & Environmental Storytelling Dashboard",
            audience_label="FUNCTIONAL USER / EMERGENCY & ENVIRONMENTAL ANALYSTS",
            last_updated=last_ts,
            source_file=fname,
            refresh_btn_id="story-refresh-btn",
        )

        # The map and the historical panel read their own Gold datasets. Both are
        # optional: a lake that has not been re-run since they were added falls back to
        # an explicit placeholder instead of failing the whole dashboard.
        events_df, _ = load_gold_or_none("events")
        baseline_df, _ = load_gold_or_none("baseline")
        governance_df, _ = load_gold_or_none("governance")

        if events_df is not None and not events_df.empty:
            events_df = events_df.copy()
            events_df["metric_date"] = events_df["metric_date"].astype(str)
            if selected_dates:
                events_df = events_df[events_df["metric_date"].isin(selected_dates)]
            if selected_depts:
                events_df = events_df[events_df["region_name"].isin(selected_depts)]

        basis = "recent_window"
        if "indicator_basis" in filtered.columns and not filtered.empty:
            basis = str(filtered["indicator_basis"].iloc[0])

        return (
            header,
            _build_narrative_summary(filtered),
            cards,
            _build_severity_donut(filtered),
            _build_top_departments_bar(filtered),
            _build_temporal_trend_fig(filtered),
            _build_source_comparison_fig(filtered),
            _build_weather_drivers_fig(filtered),
            _build_events_map(filtered, events_df, load_region_geojson()),
            _build_baseline_fig(baseline_df),
            _build_indicator_panel(filtered, governance_df, basis),
        )

    return app


if __name__ == "__main__":
    app = create_app()
    app.run(host=os.getenv("STORYTELLING_HOST", "127.0.0.1"),
            port=int(os.getenv("STORYTELLING_PORT", "8051")), debug=False)