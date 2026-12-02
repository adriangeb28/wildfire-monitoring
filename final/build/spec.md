# Deck specification — Final defense, wildfire monitoring

Immutable constants for every page. Page size **960 × 540 px** (16:9). All sizes below are design
pixels; `univer_compile_svg` owns the point conversion, so SVG uses px and `font-size` in px.

## Palette (Okabe–Ito, identical to the dashboards)

| Role | Hex |
|---|---|
| ink (titles, body) | `#1F2937` |
| muted (captions, secondary) | `#6C757D` |
| rule / hairline | `#D8DEE6` |
| panel background | `#F4F6F9` |
| page background | `#FFFFFF` |
| blue (primary) | `#0072B2` |
| sky (secondary series) | `#56B4E9` |
| green (pass, positive) | `#009E73` |
| orange (caution) | `#E69F00` |
| vermilion (alert) | `#D55E00` |
| crimson (worst) | `#B91C1C` |
| purple (neutral accent) | `#CC79A7` |

## Type

| Role | Family | px | weight |
|---|---|---|---|
| Slide title | Segoe UI, Arial, sans-serif | 34 | 700 |
| Kicker (small caps label above title) | same | 13 | 600 |
| Section number | same | 15 | 700 |
| Card heading | same | 19 | 700 |
| Body | same | 15 | 400 |
| Small / caption | same | 12 | 400 |
| Metric (large number) | same | 40 | 700 |
| Metric unit | same | 16 | 600 |

## Layout grid

Page margin 56 px left and right, 40 px top, 36 px bottom. Content band from y=118 to y=486.
Kicker at y=44, title baseline at y=86. A 4 px accent bar sits at x=56, y=40, width 44, height 4.

## Assets

Workspace-relative from the SVG folder (`final/build/`):

| Asset | Path | Used on |
|---|---|---|
| Architecture diagram | `../figures/w2_architecture.png` | page 5 |
| Sensor seasonality | `../figures/sensor_seasonality_2024.png` | page 8 |
| Indicator validation | `../figures/indicator_validation_2024.png` | page 11 |
| Governance dashboard | `../figures/governance_dashboard_full.png` | page 12 |
| Storytelling dashboard | `../figures/storytelling_dashboard_full.png` | page 13 |
| Silver quality panels | `../figures/silver_dq_overview.png` | page 9 |

## Pages

| # | Structure | Core message | Copy is fixed by |
|---|---|---|---|
| 1 | Hero | A multi-source system for anomalous wildfire activity in Colombia | title deck |
| 2 | Metric band + 2 columns | A raw detection count carries almost no information | section 2 |
| 3 | Two cards | One dashboard, one functional user, one question | section 3 |
| 4 | 4-column table | Four sources, two formats, two owners | table 1 |
| 5 | Full-width image + caption | Bronze → Silver → Gold, orchestrated | figure 1 |
| 6 | 3-step process | Land byte-exact, type and validate, aggregate | section 6.2 |
| 7 | 2 columns | Watermark + content hash; overlap is the recovery policy | section 6.3 |
| 8 | Metric + chart | 8.8× is the instrument, not the fire | section 8.1 |
| 9 | 3 findings + image | The bounding box is not the country | section 8.1 |
| 10 | Formula + band table | expected = baseline × weather factor | section 6.9 |
| 11 | Metric + chart | 25 335 against 19 222; 30 of 30 agree | section 8.2 |
| 12 | Screenshot | Governance: can I trust this data | figure 7 |
| 13 | Screenshot | Storytelling: what changed, and where | figure 8 |
| 14 | Test table | 47 tests, two of them because we broke it | table 3 |
| 15 | Two columns | What it does, and what it does not | sections 10 |
| 16 | Closing | Next: clustering, PostGIS, fitted weather | section 10 |

## Rules

1. Every page carries the accent bar and the kicker, except page 1.
2. Two-column pages put the heavier column on the left.
3. Numbers quoted on slides must match `final/report/report.tex` exactly.
4. No page exceeds 90 words of body copy.
5. Colours are semantic and never decorative: green = verified, orange = caution,
   vermilion/crimson = alert, blue = primary structure.
