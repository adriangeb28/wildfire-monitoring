from __future__ import annotations

import json
import os
from pathlib import Path

import dash_bootstrap_components as dbc
import pandas as pd
import plotly.graph_objects as go
from dash import html

ROOT_DIR = Path(__file__).resolve().parents[1]
GOLD_DIR = Path(os.getenv("DATALAKE_GOLD", ROOT_DIR / "datalake_gold"))
REFERENCE_DIR = Path(os.getenv("REFERENCE_DIR", ROOT_DIR / "reference"))

#: Level order used by the map colouring and by the indicator panel.
SEVERITY_ORDER = ["Very low", "Low", "Normal", "Elevated", "Extreme"]


def load_region_geojson() -> dict | None:
    """The administrative boundaries, or `None` when the reference file is absent.

    This is a reference layer, not data: the dashboard contract is that *data* comes
    only from the Gold Parquet files, and the polygons are the same kind of artefact as
    the region centroids the pipeline already reads. The map degrades to bare markers
    when the file is missing rather than failing.
    """
    path = REFERENCE_DIR / "regions_col_adm1.geojson"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

PROJECT_TITLE = "Colombia Wildfire Monitoring Lakehouse"
TOPIC_ANGLE = "Near-Real-Time Thermal Anomalies (NASA FIRMS VIIRS) & Meteorological Drivers (Open-Meteo)"
TEAM_NAME = "Team 3: César Ospina, Santiago Alfonso & Adrián Espinosa"

# Colorblind-friendly Okabe-Ito & semantic palette
PALETTE = {
    "blue": "#0072B2",
    "sky": "#56B4E9",
    "orange": "#E69F00",
    "vermilion": "#D55E00",
    "green": "#009E73",
    "purple": "#CC79A7",
    "grey": "#6C757D",
    "dark": "#1F2937",
    "bg_card": "#FFFFFF",
    "bg_page": "#F4F6F9",
}

ANOMALY_COLORS = {
    "Very low": "#0072B2",
    "Low": "#009E73",
    "Normal": "#E69F00",
    "Elevated": "#D55E00",
    "Extreme": "#B91C1C",
}


def load_latest_gold(prefix: str) -> tuple[pd.DataFrame, str]:
    """Load the most recent Gold Parquet file matching <prefix>_*.parquet.

    Returns an empty frame instead of raising when a dataset has never been produced,
    so a panel whose dataset is missing renders an explicit "not available" state
    instead of taking the whole dashboard down. `baseline_*` and `events_*` are newer
    than the rest of the pipeline and a repository that has not re-run Gold yet will
    legitimately not have them.
    """
    files = sorted(GOLD_DIR.glob(f"{prefix}_*.parquet"))
    if not files:
        return pd.DataFrame(), f"no {prefix}_*.parquet in {GOLD_DIR.name}/"
    latest = files[-1]
    return _upgrade_legacy(prefix, pd.read_parquet(latest)), latest.name


def _upgrade_legacy(prefix: str, df: pd.DataFrame) -> pd.DataFrame:
    """Add the columns the final dashboard reads to a Gold file written before them.

    The Gold files committed from the Workshop 3 and 4 runs predate `indicator_level`,
    `indicator_basis` and, in some runs, `region_id`. Without this step the storytelling
    callback raised a KeyError and the whole page stayed blank. The values are derived,
    never invented: `indicator_level` is the same column the older runs called
    `anomaly_level`, those runs always used the recent-window baseline, and `region_id`
    comes from the region name through the reference boundary layer.
    """
    if prefix != "storytelling" or df.empty:
        return df
    df = df.copy()
    if "indicator_level" not in df.columns and "anomaly_level" in df.columns:
        df["indicator_level"] = df["anomaly_level"]
    if "anomaly_level" not in df.columns and "indicator_level" in df.columns:
        df["anomaly_level"] = df["indicator_level"]
    if "indicator_basis" not in df.columns:
        df["indicator_basis"] = "recent_window"
    if "region_id" not in df.columns and "region_name" in df.columns:
        names = _region_name_to_id()
        df["region_id"] = df["region_name"].map(lambda n: names.get(_fold(n)))
    return df


def _fold(text) -> str:
    import unicodedata

    text = unicodedata.normalize("NFKD", str(text))
    return "".join(c for c in text if not unicodedata.combining(c)).strip().lower()


def _region_name_to_id() -> dict:
    geo = load_region_geojson() or {"features": []}
    return {_fold(f["properties"].get("shapeName")): f["properties"].get("shapeISO")
            for f in geo.get("features", [])}


def load_gold_or_none(prefix: str) -> tuple[pd.DataFrame | None, str]:
    """Like `load_latest_gold`, but `None` when the dataset is absent.

    Used by the panels added for the final delivery, so they can distinguish "no file
    yet" (show the build command) from "file present but empty" (show an empty chart).
    """
    files = sorted(GOLD_DIR.glob(f"{prefix}_*.parquet"))
    if not files:
        return None, f"no {prefix}_*.parquet"
    latest = files[-1]
    return _upgrade_legacy(prefix, pd.read_parquet(latest)), latest.name


def missing_dataset_card(title: str, detail: str) -> dbc.Card:
    """A panel placeholder that tells the reader how to produce the missing dataset."""
    return dbc.Card(
        dbc.CardBody(
            [
                html.H5(title, className="fw-bold mb-1"),
                html.P(detail, className="text-muted small mb-1"),
                html.Code("python -c \"from pipeline.gold import run_gold_pipeline as r; print(r())\"",
                          className="small"),
            ]
        ),
        className="shadow-sm border-0 mb-3",
        style={"borderLeft": f"5px solid {PALETTE['orange']}"},
    )


def build_header(
    dashboard_title: str,
    audience_label: str,
    last_updated: str,
    source_file: str,
    refresh_btn_id: str,
) -> dbc.Card:
    """Reusable header card with project metadata, last-updated timestamp, and manual refresh."""
    return dbc.Card(
        dbc.CardBody(
            dbc.Row(
                [
                    dbc.Col(
                        [
                            html.Div(
                                [
                                    dbc.Badge(
                                        audience_label,
                                        color="primary",
                                        className="me-2",
                                    ),
                                    html.Span(
                                        PROJECT_TITLE,
                                        className="text-muted fw-semibold small",
                                    ),
                                ],
                                className="mb-1",
                            ),
                            html.H3(dashboard_title, className="mb-1 fw-bold text-dark"),
                            html.P(TOPIC_ANGLE, className="mb-0 text-secondary small"),
                        ],
                        md=7,
                    ),
                    dbc.Col(
                        [
                            html.Div(
                                TEAM_NAME,
                                className="small fw-semibold text-dark text-md-end",
                            ),
                            html.Div(
                                f"Last Updated (UTC): {last_updated}",
                                id=f"{refresh_btn_id}-timestamp",
                                className="small text-muted text-md-end",
                            ),
                            html.Div(
                                f"Gold Source: {source_file}",
                                id=f"{refresh_btn_id}-filename",
                                className="small text-muted text-md-end mb-2",
                            ),
                            html.Div(
                                dbc.Button(
                                    "Refresh Gold Data",
                                    id=refresh_btn_id,
                                    color="primary",
                                    size="sm",
                                    outline=True,
                                ),
                                className="text-md-end",
                            ),
                        ],
                        md=5,
                        className="d-flex flex-column justify-content-center",
                    ),
                ],
                className="align-items-center",
            )
        ),
        className="shadow-sm border-0 mb-3",
        style={"borderLeft": f"5px solid {PALETTE['blue']}"},
    )


def apply_standard_layout(
    fig: go.Figure,
    title: str,
    xaxis_title: str,
    yaxis_title: str,
    source_note: str = "Source: Gold Layer Parquet (NASA FIRMS VIIRS & Open-Meteo)",
    height: int = 360,
    show_legend: bool = True,
) -> go.Figure:
    """Apply consistent typography, margins, gridlines, and source annotation to Plotly figures."""
    fig.update_layout(
        title=dict(text=title, font=dict(size=15, color=PALETTE["dark"]), x=0.01),
        xaxis_title=xaxis_title,
        yaxis_title=yaxis_title,
        height=height,
        template="plotly_white",
        paper_bgcolor="white",
        plot_bgcolor="white",
        showlegend=show_legend,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1.0),
        margin=dict(l=60, r=25, t=65, b=65),
        font=dict(family="Segoe UI, Roboto, Arial, sans-serif", size=12, color=PALETTE["dark"]),
    )
    fig.add_annotation(
        text=source_note,
        xref="paper",
        yref="paper",
        x=0,
        y=-0.22,
        showarrow=False,
        font=dict(size=10, color=PALETTE["grey"]),
        xanchor="left",
    )
    return fig