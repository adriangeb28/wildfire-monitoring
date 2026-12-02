# Final evaluation checklist

Every point of the 100-point final rubric in `CourseProject.md`, mapped to the file,
figure, table or command that demonstrates it. "Report" means
`final/report/report.pdf`; section numbers are the report's own.

| # | Criterion | Pts | Where it is demonstrated |
|---|---|---|---|
| 1 | Historical ingestion: two sources, different formats, multi-year, idempotent | 15 | Report §6.2, §6.5 and Table 1; `config/sources.yaml` (F1 and F2, CSV vs JSON, 5-day windows, 73 per sensor-year); `ingest.py --mode historical`; `tests/test_pipeline.py::test_silver_is_idempotent` |
| 2 | Incremental ingestion: watermarks, polling, new/changed detection, retries | 15 | Report §6.3 and §6.6; `src/pipeline/silver.py` (SQLite registry, content hash, new/revised/duplicate); `src/pipeline/sources.py` (exponential backoff on 429/5xx); `airflow/dags/bronze_ingestion_dag.py` (every 3 h); `final/figures/07_silver_idempotent.png` |
| 3 | Data modelling and normalisation: canonical model, domain tables, data dictionary | 10 | Report §6.4 and Figure 2 (ER diagram); `sql/schema.sql` (6 operational + 4 domain tables); **`docs/data_dictionary.md`** (every column, unit and rule, plus the four Gold datasets) |
| 4 | Validation, missing values, duplicate handling, quarantine | 10 | Report §6.7, §6.8 and Table 2 (nine findings); `src/pipeline/preprocess.py` (the rule and its evidence together); `tests/test_pipeline.py` (4 quarantine reasons pinned); `final/figures/silver_dq_overview.png` |
| 5 | Event identification and source integration | 10 | Report §6.8 **including its explicit limitations**; `src/pipeline/gold.py::build_events_df` (~1.1 km grid cell); five cross-sensor pairs in `workshop_1/findings.md`. *Scored honestly: the rule is delivered, the evaluation is not.* |
| 6 | Temporal and geographic analysis; historical versus current | 15 | Report §8.2 and Table 3; `reference/calendar_baseline.csv` and `tools/build_calendar_baseline.py`; `tools/validate_baseline_reference.py` (30/30 percentile agreement); `baseline_*.parquet` and the historical-versus-current panel in the storytelling app |
| 7 | Hazard indicator: definition, parameterisation, limitations | 5 | Report §6.9 and Table 4; **`config/indicator.yaml`** (bands, weather model, sensitivity sets, limitations); `src/pipeline/indicator.py`; the indicator panel and its limitation list in the app; `indicator_sensitivity_changed_pct` KPIs |
| 8 | Dashboard and communication to the functional user | 10 | Report §6.10, §8.5, §8.6 and Figures 8–9; `dashboard/governance_app.py` (8050) and `dashboard/storytelling_app.py` (8051), both reading only Gold Parquet; user stories in `docs/report/report.pdf` (Workshop 1) |
| 9 | Engineering quality: tests, logging, configuration, reproducibility | 10 | Report §8.4, §8.7 and Table 5 (**47 tests**); structured logging (`src/pipeline/settings.py`); configuration outside code (`config/*.yaml`, `.env.example`); `tools/check_dashboard_wiring.py`; `final/README.md` rebuild instructions |

**Total: 100 points.**

---

## The five deliverables

| Deliverable | File | Verified how |
|---|---|---|
| Final paper in IEEE format, LaTeX | `final/paper/paper.pdf` | 5 pages, IEEEtran conference, compiled with `pdflatex`, no errors, no undefined references, no overfull box over 15 pt |
| Final poster | `final/poster/poster.pdf` (true size) + `poster/poster.pptx` (editable, half scale) | PDF is 1 page at 2 835 × 4 253 pt = 100 × 150 cm, `univer_lint` zero findings; PPTX package validated, 1 slide at 50 × 75 cm to print at 200 % |
| Final report | `final/report/report.pdf` | 25 pages, 11 figures embedded, table of contents and lists generated, no errors, no undefined references |
| Presentation slides | `final/slides/slides.pdf` + `slides/slides.pptx` | PDF 16 pages, every page rendered and inspected; PPTX 16 slides, package validated, text runs equal to the SVG source on all 16 pages |
| Repository with the full project | tag `v1.0-final` | `git status` clean, tag on the final commit; 47 tests green |

## The PowerPoint files

Both decks are editable `.pptx` generated from the SVG sources by
`tools/build_pptx.py` and validated by `tools/check_pptx.py` (content types,
relationship targets, `r:id` resolution, slide ids, master and layout children, theme
colours). Neither was opened in PowerPoint here — this environment has no Office — so
that is the one claim the checks cannot make.

The poster `.pptx` is at half scale (50 × 75 cm) because PowerPoint caps a page at 56
inches and 150 cm is 59.06; print it at 200 %. The true-size artifact is the PDF.
The Univer editor's own `.pptx` export is unavailable here because its native exchange
binding is at 0.1.1 while the package requires 1.0.1, which is why the PPTX is
generated from SVG instead.

## Commands that produced the evidence

```bash
python tools/build_calendar_baseline.py        # 192 rows, 32 regions, 2019-2024
python tools/validate_baseline_reference.py    # 30/30 percentile agreement
python -m unittest tests.test_indicator tests.test_baseline   # 26 tests, green
python tools/check_dashboard_wiring.py         # 2 apps, 23 names, wiring OK
python tools/build_pptx.py --svg final/build/page-*.svg --out final/slides/slides.pptx
python tools/build_pptx.py --svg final/build/poster.svg --out final/poster/poster.pptx --scale 0.5
python tools/check_pptx.py final/slides/slides.pptx final/poster/poster.pptx
python -m pytest -q                            # 21 pipeline tests in the container
```
