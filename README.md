# Hospital Quality Explorer

**BIS final project.** An end-to-end informatics pipeline on US hospital quality data
from CMS Care Compare: acquisition → cleaning → storage → analysis → API → dashboard.

![Pipeline tab of the dashboard](docs/screenshots/pipeline.png)

| Deliverable | Where |
|---|---|
| Interactive dashboard | `http://127.0.0.1:8000/` after starting the server ([screenshots](docs/screenshots)) |
| Programmatic API | `http://127.0.0.1:8000/api/...`, reference in [docs/API.md](docs/API.md), interactive docs at `/docs` |
| Design document | [docs/DESIGN.md](docs/DESIGN.md) |
| Tests | [tests/test_api.py](tests/test_api.py) |

## The questions

Medicare publishes quality measures for every US hospital: readmission and death rates,
patient-safety indicators, emergency-department waiting times and patient-survey scores.
This project asks:

1. Do hospitals fall into distinct quality profiles, or is quality one continuum?
2. How much of one measure (for example readmissions) can be predicted from the others
   and from what kind of hospital it is?
3. Do groups of hospitals (by ownership, region, type, ED volume) differ, and by how much?
4. Do for-profit hospitals differ from non-profits, and is it explained by size, location or
   how poor their patients are?
5. Do these findings survive if the data are cleaned differently?

## Data

Six files from the [CMS Provider Data Catalog](https://data.cms.gov/provider-data/),
fetched through its metadata API so the current download URL is always used:

| File | CMS id | Rows |
|---|---|---|
| Hospital General Information | `xubh-q36u` | 5,435 |
| Unplanned Hospital Visits (readmissions) | `632h-zaca` | 67,018 |
| Complications and Deaths | `ynj2-r877` | 95,740 |
| Patient Survey (HCAHPS) | `dgck-syfz` | 512,209 |
| Timely and Effective Care | `yv7e-xc69` | 161,313 |
| Footnote Crosswalk | `y9us-9xdf` | 32 |
| HRRP FY 2027 supplemental file (patient-income proxy) | zip on cms.gov | 2,912 |

Works of the US federal government are in the public domain. All rows describe hospitals;
there are no patient records or protected health information. The raw files (about 255 MB)
and the built database (about 80 MB) are not committed; the pipeline recreates them, and
[data/raw/manifest.json](data/raw/manifest.json) records the URL, release date, row count
and SHA-256 of each file used for the results below.

## Pipeline

| Stage | Code | What it does |
|---|---|---|
| 1. Acquire | [pipeline/acquire.py](pipeline/acquire.py) | Resolves each dataset's current file URL, downloads with retries, writes the manifest |
| 2. Clean | [pipeline/clean.py](pipeline/clean.py) | 15 logged steps: parse "Not Available" text to NULL, reshape four file layouts to one, keep leading zeros in hospital ids, normalise categories, flag (not delete) out-of-scope hospitals and outliers |
| 3. Store | `data/hospitals.sqlite` | Wide hospital table, long measure table, data dictionary, footnotes, cleaning log, manifest; indexed |
| 4. Analyse | [app/analysis.py](app/analysis.py) | Five analyses plus descriptive summaries, as pure functions |
| 5. Serve | [app/main.py](app/main.py) | FastAPI: parameter validation, JSON responses, structured errors, result cache |
| 6. Display | [app/static/](app/static) | Static HTML/JS dashboard; holds no data and computes nothing, every panel calls the API |

## Analyses and main results

| Analysis | User parameters | Validation | Result |
|---|---|---|---|
| **Clusters** (k-means) | k, features, missing-value rule, seed | silhouette; agreement across random seeds; star rating as an external check | Three profiles, but weakly separated (silhouette 0.18): quality is a continuum. k = 3 is stable across seeds, k = 4 is not |
| **Predict** (ridge / random forest) | target, model, penalty, folds, missing-value rule | K-fold cross-validation against a mean baseline; leakage guards | Other measures and hospital characteristics explain 29% of readmission variation and 59% of ED time |
| **Compare** (bootstrap) | measure, grouping, confidence level | bootstrap intervals; effect size; totals checked | For-profit hospitals readmit 16.5% vs 16.1% for non-profits: real but small |
| **Ownership** (step-by-step adjusted regression) | for-profit group, measure, confidence level | five nested adjustment steps; CMS's own income-adjusted readmission penalty as a cross-check | Investor-owned hospitals readmit 0.41 points more than non-profits after adjusting for size, state and patient income, and score lower on patient experience and staff vaccination; they are faster in the ED. Income explains only 12% of the readmission gap. Physician-owned hospitals look better mainly because 81% serve the wealthiest patient group |
| **Sensitivity** (27 scenarios) | the two measures | every combination of missing-data, outlier and size rules | "Would recommend" vs readmission holds in all 27 (r −0.35 to −0.28); ED time vs recommendation changes sign, so it is not reported as a finding |

Details, trade-offs, scaling plan and failure modes are in the
[design document](docs/DESIGN.md).

## Run it

Requires Python 3.11 or newer.

```bash
python -m venv .venv
```
```bash
.venv\Scripts\activate
```
(on macOS/Linux: `source .venv/bin/activate`)
```bash
pip install -r requirements.txt
```
```bash
python -m pipeline.acquire
```
```bash
python -m pipeline.clean
```
```bash
uvicorn app.main:app --port 8000
```

Then open `http://127.0.0.1:8000/`. Acquisition takes 1–2 minutes and cleaning under a
minute. A new download may pick up a later CMS release; compare the checksums in the
manifest to see whether your files match.

On Windows, if `pip install` fails with a path-length error, create the virtual
environment in a short path instead (for example `C:\venvs\hq`).

## Use the API without the dashboard

```bash
curl "http://127.0.0.1:8000/api/hospitals?state=MA&min_rating=4&columns=facility_id,name,overall_rating&limit=5"
```
```bash
curl "http://127.0.0.1:8000/api/analysis/clusters?k=3"
```
```bash
curl "http://127.0.0.1:8000/api/analysis/compare?measure=ed_minutes&group_by=ed_volume&confidence=0.9"
```

Invalid parameters return HTTP 422 with a message naming the parameter. Full reference:
[docs/API.md](docs/API.md).

## Tests

```bash
python -m pytest -q
```

24 tests: hospital and star-rating counts checked against the raw files, invariants of
each analysis (cluster sizes add up, the model beats the baseline, leaky features are
excluded, wider confidence gives wider intervals), and API error behaviour including an
SQL-injection attempt. They need the database built first.

## Repository layout

```
pipeline/            acquisition and cleaning
app/analysis.py      analyses
app/main.py          API
app/static/          dashboard (Plotly is vendored, so it works offline)
tests/               tests
docs/DESIGN.md       design document
docs/API.md          API reference
docs/screenshots/    dashboard screenshots
data/raw/manifest.json   provenance of the downloaded files
```

## Limitations in one paragraph

Results describe general acute-care and critical-access hospitals only (823 psychiatric,
children's and other specialty hospitals are flagged out of scope). Missing values are
not random: CMS suppresses small hospitals' rates, so complete-case analyses lean toward
larger hospitals. Scores are CMS's risk-adjusted values from a single release, and every
association is hospital-level and observational, not causal.
