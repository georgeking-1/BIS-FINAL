# API reference

Base URL: `http://127.0.0.1:8000`. All routes are `GET`, take query parameters, and
return JSON (`/api/hospitals` can also return CSV). An interactive version of this
page, generated from the code, is at `/docs`; the OpenAPI schema is at `/openapi.json`.

| Route | Purpose |
|---|---|
| `/api/health` | Liveness check |
| `/api/pipeline` | Raw-file provenance and the cleaning log |
| `/api/schema` | Data dictionary of the cleaned table |
| `/api/hospitals` | Cleaned records: filter, select columns, paginate, JSON or CSV |
| `/api/hospitals/{facility_id}` | One hospital with every published measure |
| `/api/summary` | Descriptive statistics |
| `/api/correlations` | Correlation matrix of the measures |
| `/api/analysis/clusters` | Analysis 1: k-means profiles |
| `/api/analysis/clusters/validation` | Analysis 1b: silhouette and seed stability by k |
| `/api/analysis/predict` | Analysis 2: cross-validated prediction |
| `/api/analysis/compare` | Analysis 3: group comparison with bootstrap intervals |
| `/api/analysis/sensitivity` | Analysis 4: sensitivity to cleaning choices |
| `/api/analysis/ownership` | Analysis 5: for-profit vs non-profit, adjusted step by step |

## Conventions

- **Measure columns** are the 23 names with `is_measure = 1` in `/api/schema`
  (for example `readm_hosp_wide`, `ed_minutes`, `px_recommend`).
- **Missing values** are JSON `null`, never a string or `NaN`.
- **Analysis responses** share a shape: `analysis`, `params` (the parameters actually
  used, defaults filled in), counts of hospitals used, the results, `validation`,
  `notes` (caveats), and `meta` (`cached`: boolean, `elapsed_ms`: number).
- **Scope:** analyses use hospitals with `in_scope = 1` (acute care, critical access, VA).

Liveness check, useful before scripting against the API:

```bash
curl "http://127.0.0.1:8000/api/health"
```
```json
{"status": "ok", "hospitals": 5435, "cache_entries": 0}
```

## Errors

| Status | When | Body |
|---|---|---|
| 422 | A parameter is out of range, of the wrong type, or names an unknown column | `{"error": {"code": "invalid_parameter", "message": "...", "details": [...] or null}}` |
| 404 | Unknown `facility_id` | `{"error": {"code": "not_found", "message": "..."}}` |

```bash
curl "http://127.0.0.1:8000/api/analysis/clusters?k=99"
```
```json
{"error": {"code": "invalid_parameter", "message": "One or more parameters are invalid.",
           "details": [{"parameter": "k", "problem": "Input should be less than or equal to 10"}]}}
```

---

## Data

### `GET /api/schema`

No parameters. Response:

| Field | Type | Meaning |
|---|---|---|
| `table`, `primary_key` | string | `"hospitals"`, `"facility_id"` |
| `columns[]` | array | one object per column, below |
| `columns[].column` | string | column name |
| `columns[].type` | string | `text`, `integer` or `real` |
| `columns[].description` | string | plain-language label |
| `columns[].unit` | string or null | `%`, `minutes`, `0-100`, `ratio`, … |
| `columns[].better_direction` | string or null | `lower` or `higher` |
| `columns[].source` | string | raw file and CMS measure id, or `derived` |
| `columns[].is_measure` | 0 or 1 | 1 for the 23 quality measures |
| `columns[].missing_pct_in_scope` | number | percent missing among in-scope hospitals |
| `group_columns` | array of string | valid `group_by` values |
| `default_cluster_features` | array of string | default `features` for clustering |

Example response (real output, lists and long strings shortened):

```json
{
 "table": "hospitals",
 "primary_key": "facility_id",
 "columns": [
  {
   "column": "facility_id",
   "type": "text",
   "description": "CMS Certification Number, 6 characters, primary key",
   "unit": null,
   "better_direction": null,
   "source": "general",
   "is_measure": 0,
   "missing_pct_in_scope": 0.0
  },
  "... 49 more"
 ],
 "group_columns": [
  "ownership",
  "... 5 more"
 ],
 "default_cluster_features": [
  "readm_hosp_wide",
  "... 8 more"
 ]
}
```

### `GET /api/hospitals`

| Parameter | Type | Default | Meaning |
|---|---|---|---|
| `state` | string(2) | – | two-letter code, case-insensitive |
| `region` | string | – | `Northeast`, `Midwest`, `South`, `West`, `Territory` |
| `hospital_type` | string | – | exact CMS type |
| `ownership` | string | – | `Non-profit`, `For-profit`, `Government (state/local)`, `Federal`, `Tribal` |
| `min_rating` | int 1–5 | – | minimum star rating |
| `q` | string | – | case-insensitive literal substring of the hospital name, including any `%` or `_` characters |
| `in_scope` | bool | `true` | only hospital types used in analyses |
| `columns` | string | all | comma-separated column names |
| `sort`, `order` | string, `asc`/`desc` | `facility_id`, `asc` | sort column and direction |
| `limit` | int 1–1000 | 100 | page size |
| `offset` | int ≥ 0 | 0 | rows to skip |
| `format` | `json`/`csv` | `json` | CSV returns the rows only, with a header line |

Response: `total` (int, rows matching the filter), `limit`, `offset`, `returned`,
`next_offset` (int, or null on the last page), `data` (array of row objects keyed by column).

```bash
curl "http://127.0.0.1:8000/api/hospitals?state=VT&min_rating=5&columns=facility_id,name,overall_rating,readm_hosp_wide&limit=2"
```
```json
{"total": 2, "limit": 2, "offset": 0, "returned": 2, "next_offset": null,
 "data": [{"facility_id": "47001F", "name": "White River Jct Va Medical Center", "overall_rating": 5.0, "readm_hosp_wide": 16.0},
          {"facility_id": "471301", "name": "Gifford Medical Center", "overall_rating": 5.0, "readm_hosp_wide": 16.5}]}
```

To download everything, follow `next_offset` until it is null:

```python
import requests
rows, offset = [], 0
while offset is not None:
    page = requests.get("http://127.0.0.1:8000/api/hospitals", params={"limit": 1000, "offset": offset}).json()
    rows += page["data"]
    offset = page["next_offset"]
```

### `GET /api/hospitals/{facility_id}`

Response: `hospital` (one row object) and `measures[]`, each with `measure_id`,
`measure_name`, `source`, `score` (number or null), `score_text` (for categorical
scores), `denominator`, `compared_to_national`, `footnote` (CMS code explaining a
missing value when supplied, otherwise null), `start_date`, `end_date` (ISO dates). 404 if the id is unknown.

```bash
curl "http://127.0.0.1:8000/api/hospitals/010001"
```
Example response (real output, lists and long strings shortened):

```json
{
 "hospital": {
  "facility_id": "010001",
  "name": "Southeast Health Medical Center",
  "city": "Dothan",
  "state": "AL",
  "zip_code": "36301",
  "county": "Houston",
  "hospital_type": "Acute Care Hospitals",
  "ownership_raw": "Government - Hospital District or Authority",
  "emergency_services": 1,
  "birthing_friendly": 1,
  "overall_rating": 4.0,
  "overall_rating_footnote": null,
  "ownership": "Government (state/local)",
  "region": "South",
  "px_cleanliness": 85.0,
  "px_nurse_comm": 91.0,
  "px_doctor_comm": 91.0,
  "px_staff_responsive": 80.0,
  "px_med_comm": 77.0,
  "px_discharge_info": 86.0,
  "px_restfulness": 82.0,
  "px_care_coord": 87.0,
  "px_overall": 90.0,
  "px_recommend": 92.0,
  "mort_hosp_wide": 4.4,
  "readm_hosp_wide": 16.3,
  "staff_flu_vax_pct": 90.0,
  "mort_copd": 9.1,
  "mort_hf": 10.4,
  "mort_pn": 16.9,
  "ed_minutes": 207.0,
  "left_unseen_pct": 3.0,
  "psi_90": 0.96,
  "readm_copd": 20.4,
  "readm_hf": 19.9,
  "readm_pn": 15.6,
  "sepsis_care_pct": 58.0,
  "px_star": 3.0,
  "survey_n": 1977.0,
  "survey_response_pct": 18.0,
  "discharges": 8168.0,
  "ed_volume": "very high",
  "ed_volume_level": 4.0,
  "dual_pct": 18.24,
  "hrrp_peer_group": 2.0,
  "hrrp_penalty_pct": 0.04,
  "in_scope": 1,
  "n_measures_present": 23,
  "low_survey_n": 0,
  "has_extreme_value": 0
 },
 "measures": [
  {
   "measure_id": "COMP_HIP_KNEE",
   "measure_name": "Rate of complications for hip/knee replacement patients",
   "source": "complications",
   "score": 3.8,
   "score_text": null,
   "denominator": 33.0,
   "compared_to_national": null,
   "footnote": null,
   "start_date": "2023-04-01",
   "end_date": "2025-03-31"
  },
  "... 175 more"
 ]
}
```

### `GET /api/pipeline`

Response: `sources[]` (file, dataset id, title, URL, release date, retrieval time,
bytes, rows, sha256), `cleaning_log[]` (order, step, what_it_does, affected,
rows_before, rows_after, cost_and_justification), `tables` (row counts), `footnotes[]`.

```bash
curl "http://127.0.0.1:8000/api/pipeline"
```
Example response (real output, lists and long strings shortened):

```json
{
 "sources": [
  {
   "file": "general",
   "dataset_id": "xubh-q36u",
   "title": "Hospital General Information",
   "source_modified": "2026-10-26",
   "source_released": "2026-11-12",
   "download_url": "https://data.cms.gov/provider-data/sites/default/files/resources/d3bf87c5505155f549d603...",
   "landing_page": "https://data.cms.gov/provider-data/dataset/xubh-q36u",
   "retrieved_at": "2026-11-17T03:06:59+00:00",
   "bytes": 1461350,
   "rows": 5435,
   "sha256": "ff2a82a7149975fb86348e7f901aa3bcd9f3701e8b0ecd0ab34702df193ff559"
  },
  "... 6 more"
 ],
 "cleaning_log": [
  {
   "order": 1,
   "step": "Stack measure files into one tidy table",
   "what_it_does": "The four measure files (readmissions, mortality/safety, timely care, patient survey) ha...",
   "affected": "836,280 rows from 4 files",
   "rows_before": 836280,
   "rows_after": 836280,
   "cost_and_justification": "No information loss. HCAHPS spreads its value across three columns depending on row typ..."
  },
  "... 15 more"
 ],
 "tables": {
  "hospitals": 5435,
  "measures_long": 836280,
  "measures": 176,
  "data_dictionary": 50,
  "footnotes": 32
 },
 "footnotes": [
  {
   "code": "1",
   "meaning": "The number of cases/patients is too few to report."
  },
  "... 31 more"
 ]
}
```

### `GET /api/summary` and `GET /api/correlations`

`/api/summary?group_by=` (optional, one of `group_columns`) returns counts by category,
the star-rating distribution, per-state averages, and for each measure `n`,
`missing_pct`, `mean`, `sd`, `min`, `p25`, `median`, `p75`, `max`.

Each `by_state` row includes the total in-scope hospital count `n`. The fields
`n_rating`, `n_readm`, `n_ed_minutes` and `n_px_recommend` count the hospitals
contributing to each corresponding mean. A count of zero gives a null mean.

`/api/correlations?method=spearman|pearson` returns `columns`, `labels`, `matrix`
(square array) and `pairwise_n` (hospitals behind each cell).

```bash
curl "http://127.0.0.1:8000/api/summary"
```
Example response (real output, lists and long strings shortened):

```json
{
 "n_hospitals_total": 5435,
 "n_in_scope": 4612,
 "rating_counts": {
  "1": 198,
  "2": 659,
  "3": 981,
  "4": 944,
  "5": 384
 },
 "rating_missing": 1446,
 "measures": [
  {
   "column": "px_cleanliness",
   "label": "Patient experience: cleanliness",
   "n": 3154,
   "missing_pct": 31.613,
   "mean": 86.481,
   "sd": 4.393,
   "min": 68.0,
   "p25": 84.0,
   "median": 87.0,
   "p75": 89.0,
   "max": 99.0
  },
  "... 23 more"
 ]
}
```

```bash
curl "http://127.0.0.1:8000/api/correlations?method=spearman"
```
Example response (real output, lists and long strings shortened):

```json
{
 "method": "spearman",
 "columns": [
  "px_cleanliness",
  "... 23 more"
 ],
 "labels": [
  "Patient experience: cleanliness",
  "... 23 more"
 ],
 "matrix": [
  [
   1.0,
   "... 3 more"
  ],
  "... 2 more"
 ],
 "pairwise_n": [
  [
   3154,
   "... 3 more"
  ],
  "..."
 ],
 "note": "Pairwise deletion: each cell uses the hospitals that report both measures, so n differs...",
 "meta": {
  "cached": false,
  "elapsed_ms": 252.8
 }
}
```

---

## Analyses

### 1. `GET /api/analysis/clusters`

K-means on z-scored measures, with a 2-D PCA projection for plotting.

| Parameter | Type | Default | Meaning |
|---|---|---|---|
| `k` | int 2–10 | 3 | number of clusters |
| `features` | string | 9 default measures | at least two distinct comma-separated measure columns. Empty lists and duplicates return 422 on both clustering endpoints |
| `missing` | `complete`/`median` | `complete` | drop hospitals missing a feature, or fill with the median |
| `seed` | int 0–9999 | 0 | k-means random seed |
| `min_discharges` | int ≥ 0 | 0 | exclude smaller hospitals |

Response fields: `n_in_scope`, `n_used`, `n_dropped`; `feature_labels`;
`pca.explained_variance` (2 numbers) and `pca.loadings`; `clusters[]` with `cluster`
(0 = largest), `n`, `centroid_z` (feature → SD units), `raw_means`,
`mean_overall_rating`, `median_discharges`, `ownership_share`, `type_share`,
`region_share`; `points[]` with `facility_id`, `name`, `state`, `cluster`, `pc1`,
`pc2`, `overall_rating`; `validation.silhouette`, `validation.inertia`,
`validation.external_check` (Kruskal-Wallis p and range of mean star rating across clusters).

```bash
curl "http://127.0.0.1:8000/api/analysis/clusters?k=4&features=readm_hosp_wide,mort_hosp_wide,ed_minutes,px_recommend"
```

```bash
curl "http://127.0.0.1:8000/api/analysis/clusters?k=3"
```
Example response (real output, lists and long strings shortened):

```json
{
 "analysis": "clusters",
 "params": {
  "k": 3,
  "features": [
   "readm_hosp_wide",
   "... 8 more"
  ],
  "missing": "complete",
  "seed": 0,
  "min_discharges": 0
 },
 "n_in_scope": 4612,
 "n_used": 2769,
 "n_dropped": 1843,
 "pca": {
  "explained_variance": [
   0.382,
   0.191
  ]
 },
 "clusters": [
  {
   "cluster": 0,
   "n": 1156,
   "centroid_z": {
    "readm_hosp_wide": -0.256,
    "mort_hosp_wide": 0.25,
    "ed_minutes": -0.613
   },
   "mean_overall_rating": 3.491,
   "median_discharges": 816.0
  }
 ],
 "points": [
  {
   "facility_id": "010001",
   "name": "Southeast Health Medical Center",
   "state": "AL",
   "cluster": 1,
   "pc1": -0.102,
   "pc2": 0.821,
   "overall_rating": 4.0
  },
  "... 2768 more"
 ],
 "validation": {
  "silhouette": 0.178,
  "silhouette_reading": "0.5+ strong structure, 0.25-0.5 weak, below 0.25 clusters overlap heavily",
  "inertia": 16576.599,
  "external_check": {
   "what": "Star rating was not used to form clusters. If clusters are meaningful, mean star rating...",
   "kruskal_wallis_p": 0.0,
   "rating_range_across_clusters": 1.065
  }
 },
 "notes": [
  "Features are z-scored first; otherwise ED minutes (range ~350) would dominate percentag...",
  "The 2-D scatter is a PCA projection for display only. Clustering was done in the full f..."
 ],
 "meta": {
  "cached": false,
  "elapsed_ms": 532.6
 }
}
```

### 1b. `GET /api/analysis/clusters/validation`

Parameters: `k_min` (2), `k_max` (8), `features`, `missing`, `n_seeds` (6, range 2–12),
`min_discharges`. Response: `by_k[]` with `k`, `silhouette`, `inertia`,
`stability_ari_mean`, `stability_ari_min`, `smallest_cluster`; and `best_k_by_silhouette`.

```bash
curl "http://127.0.0.1:8000/api/analysis/clusters/validation?k_min=2&k_max=4"
```
Example response (real output, lists and long strings shortened):

```json
{
 "analysis": "cluster_validation",
 "params": {
  "k_min": 2,
  "k_max": 4,
  "features": [
   "readm_hosp_wide",
   "... 8 more"
  ],
  "missing": "complete",
  "n_seeds": 6,
  "min_discharges": 0
 },
 "n_used": 2769,
 "by_k": [
  {
   "k": 2,
   "silhouette": 0.202,
   "inertia": 19086.061,
   "stability_ari_mean": 0.998,
   "stability_ari_min": 0.996,
   "smallest_cluster": 1339
  },
  "... 2 more"
 ],
 "best_k_by_silhouette": 2,
 "notes": [
  "Adjusted Rand index compares cluster assignments from different random starts: 1 = iden...",
  "Silhouette picks the k with the cleanest separation, which is not necessarily the most ..."
 ],
 "meta": {
  "cached": false,
  "elapsed_ms": 708.9
 }
}
```

### 2. `GET /api/analysis/predict`

Predicts one measure from the others, scored by K-fold cross-validation against a
predict-the-mean baseline.

| Parameter | Type | Default | Meaning |
|---|---|---|---|
| `target` | string | `readm_hosp_wide` | measure column to predict |
| `model` | `ridge`/`forest` | `ridge` | ridge regression or random forest |
| `alpha` | float (0, 10000] | 10 | ridge penalty; ignored for forest |
| `folds` | int 2–10 | 5 | cross-validation folds |
| `missing` | `median`/`complete` | `median` | impute inside each training fold, or use complete cases |
| `include_structure` | bool | `true` | add size, ownership, region, type |
| `seed` | int 0–9999 | 0 | fold shuffle and forest seed |

Response fields: `n_used`, `n_features`, `excluded_for_leakage[]`; `metrics` with
`r2_cv`, `mae_cv`, `rmse_cv`, `baseline_r2_cv`, `baseline_mae_cv`, `fold_r2[]`,
`fold_r2_sd`, `target_sd`; `importance_kind` and `importance[]` (`feature`, `label`,
`group`, `value`), top 20; `points[]` with `facility_id`, `name`, `state`, `actual`,
`predicted` (out-of-fold number rounded to three decimals) and `residual` (number,
`actual - predicted`). Positive residuals indicate underprediction. For rates given as
percentages, the residual is in percentage points. Metrics use unrounded predictions.
`validation` describes the method, baseline and leakage guards.

The first random-forest request for a given parameter set takes about 10 seconds;
repeats are served from cache.

```bash
curl "http://127.0.0.1:8000/api/analysis/predict?target=readm_hosp_wide&model=ridge"
```
Example response (real output, lists and long strings shortened):

```json
{
 "analysis": "predict",
 "params": {
  "target": "readm_hosp_wide",
  "model": "ridge",
  "alpha": 10.0,
  "folds": 5,
  "missing": "median",
  "include_structure": true,
  "seed": 0
 },
 "target_label": "Hospital-wide 30-day readmission rate",
 "n_used": 4308,
 "n_features": 33,
 "excluded_for_leakage": [
  "readm_hosp_wide",
  "... 4 more"
 ],
 "metrics": {
  "r2_cv": 0.286,
  "mae_cv": 0.705,
  "rmse_cv": 0.937,
  "baseline_r2_cv": -0.0,
  "baseline_mae_cv": 0.824,
  "fold_r2_sd": 0.043,
  "target_sd": 1.108
 },
 "importance_kind": "standardised coefficient (change in target per +1 SD of feature)",
 "importance": [
  {
   "feature": "mort_hosp_wide",
   "label": "Hospital-wide 30-day mortality rate",
   "group": "measure",
   "value": 0.342
  },
  "... 19 more"
 ],
 "points": [
  {
   "facility_id": "010001",
   "name": "Southeast Health Medical Center",
   "state": "AL",
   "actual": 16.3,
   "predicted": 16.458,
   "residual": -0.158
  },
  "... 4307 more"
 ],
 "validation": {
  "method": "5-fold cross-validation, shuffled, seed 0. Every plotted prediction is out-of-fold: the...",
  "baseline": "Predict the training-fold mean for every hospital (R2 ~ 0 by construction).",
  "leakage_guards": [
   "Same-family measures removed from features",
   "... 2 more"
  ],
  "residual_vs_size_spearman": 0.212
 },
 "notes": [
  "Coefficients describe association, not causation: these are observational, hospital-lev...",
  "CMS risk-adjusts and shrinks rates toward the national mean, which compresses the targe..."
 ],
 "meta": {
  "cached": false,
  "elapsed_ms": 437.7
 }
}
```

### 3. `GET /api/analysis/compare`

| Parameter | Type | Default | Meaning |
|---|---|---|---|
| `measure` | string | `readm_hosp_wide` | measure column or `overall_rating` |
| `group_by` | string | `ownership` | `ownership`, `region`, `hospital_type`, `ed_volume`, `state`, `overall_rating` |
| `confidence` | float 0.5–0.999 | 0.95 | level of the bootstrap intervals |
| `n_boot` | int 100–5000 | 1000 | bootstrap resamples |
| `min_group_n` | int 5–500 | 20 | smaller groups are skipped and listed |
| `seed` | int 0–9999 | 0 | bootstrap seed |

```bash
curl "http://127.0.0.1:8000/api/analysis/compare?measure=ed_minutes&group_by=ed_volume&confidence=0.9"
```
```json
{
 "analysis": "compare",
 "params": {"measure": "ed_minutes", "group_by": "ed_volume", "confidence": 0.9, "n_boot": 1000, "min_group_n": 20, "seed": 0},
 "measure_label": "Median minutes in ED before discharge", "unit": "minutes", "better_direction": "lower",
 "n_used": 3727, "overall_mean": 159.100617,
 "groups": [{"group": "low", "n": 1589, "mean": 124.184393, "sd": 30.109592, "ci_low": 122.988389, "ci_high": 125.385211,
             "p10": 90.0, "p25": 105.0, "median": 120.0, "p75": 140.0, "p90": 164.0}, "... 3 more ..."],
 "skipped_small_groups": [],
 "test": {"name": "Kruskal-Wallis", "statistic": 1632.456856, "p_value": 0.0, "epsilon_squared": 0.437673, "effect_reading": "..."},
 "validation": {"ci_method": "Percentile bootstrap, 1000 resamples of hospitals within each group.", "weighted_mean_of_groups": 159.100617},
 "notes": ["..."],
 "meta": {"cached": false, "elapsed_ms": 177.8}
}
```

`groups[]` is sorted by mean. `p_value` is reported as `0.0` when it underflows.

### 4. `GET /api/analysis/sensitivity`

Parameters: `x` (default `px_recommend`) and `y` (default `readm_hosp_wide`), two
different measure columns.

Re-estimates the x–y correlation under 27 scenarios: missing-value handling
(`pairwise`, `full_profile`, `median_impute`) × outlier handling (`keep`, `winsorize`,
`drop`) × minimum size (`0`, `300`, `1000` discharges).

Response fields: `default` (the scenario matching the main pipeline); `scenarios[]`
with `missing`, `outliers`, `min_discharges`, `n`, `pearson_r`, `ci_low`, `ci_high`,
`spearman_rho`, `slope`, `is_default`; `summary` with `r_min`, `r_max`, `r_range`,
`sign_consistent`, `all_cis_exclude_zero`, `mean_r_by_choice`, `most_influential_choice`.

```bash
curl "http://127.0.0.1:8000/api/analysis/sensitivity?x=ed_minutes&y=px_recommend"
```

```bash
curl "http://127.0.0.1:8000/api/analysis/sensitivity?x=px_recommend&y=readm_hosp_wide"
```
Example response (real output, lists and long strings shortened):

```json
{
 "analysis": "sensitivity",
 "params": {
  "x": "px_recommend",
  "y": "readm_hosp_wide"
 },
 "x_label": "Patient experience: would recommend hospital",
 "y_label": "Hospital-wide 30-day readmission rate",
 "default": {
  "missing": "pairwise",
  "outliers": "keep",
  "min_discharges": 0,
  "n": 3147,
  "pearson_r": -0.333,
  "ci_low": -0.364,
  "ci_high": -0.302,
  "spearman_rho": -0.325,
  "slope": -0.082,
  "is_default": true
 },
 "scenarios": [
  {
   "missing": "pairwise",
   "outliers": "keep",
   "min_discharges": 0,
   "n": 3147,
   "pearson_r": -0.333,
   "ci_low": -0.364,
   "ci_high": -0.302,
   "spearman_rho": -0.325,
   "slope": -0.082,
   "is_default": true
  },
  "... 26 more"
 ],
 "summary": {
  "n_scenarios": 27,
  "r_min": -0.349,
  "r_max": -0.281,
  "r_range": 0.068,
  "sign_consistent": true,
  "all_cis_exclude_zero": true,
  "most_influential_choice": "missing"
 },
 "notes": [
  "pairwise = hospitals reporting both measures; full_profile = hospitals reporting all 23...",
  "... 2 more"
 ],
 "meta": {
  "cached": false,
  "elapsed_ms": 577.0
 }
}
```

### 5. `GET /api/analysis/ownership`

Gap between a for-profit group and non-profit hospitals on 14 measures, under five nested
adjustment steps, plus the gap for one measure within each patient-income group.
The five steps use state-clustered standard errors. The income-group interaction
model uses HC1 heteroskedasticity-robust standard errors. Each step reports
`excludes_zero` using the requested confidence interval before rounding.

| Parameter | Type | Default | Meaning |
|---|---|---|---|
| `comparison` | `proprietary`/`physician`/`all_for_profit` | `proprietary` | which for-profit hospitals to compare with non-profits |
| `measure` | string | `readm_hosp_wide` | measure for the by-income breakdown and dashboard five-step chart, one of the 14 in `results` |
| `confidence` | float 0.5–0.999 | 0.95 | level of all confidence intervals |

Response fields:

| Field | Type | Meaning |
|---|---|---|
| `comparison_label` | string | readable name of the for-profit group |
| `specs[]` | array | the five steps: `key` (`raw`, `structure`, `state`, `state_income_sample`, `income`), `label`, `controls` (model formula terms), `income_sample_only` |
| `profiles.for_profit`, `profiles.non_profit` | object | `n`, `median_discharges`, `critical_access_share`, `no_emergency_dept_share`, `no_star_rating_share`, `region_share`, `median_dual_pct`, `dual_pct_known`, `income_quintile_share`, `top_states` |
| `results[]` | array | one per measure: `measure`, `label`, `unit`, `better_direction`, `sd`, `mean_for_profit`, `mean_non_profit`, `specs`, `share_of_gap_explained_by_income` (requires both income-sample models and a step 4 interval excluding zero at the selected confidence level) |
| `results[].specs.<key>` | object or null | `gap` (for-profit minus non-profit, measure units), `ci_low`, `ci_high`, `p_value`, `n`, `n_for_profit`, `worse_sd` (gap in SDs, positive = for-profit worse), `worse_sd_low`, `worse_sd_high`; null if either group has fewer than 10 hospitals |
| `by_income_quintile.groups[]` | array | `peer_group` (1 = wealthiest patients … 5 = poorest), `gap`, `ci_low`, `ci_high`, `n_for_profit`, `n_non_profit`, `reliable` (at least 10 for-profit hospitals), `dual_pct_min`, `dual_pct_max` |

```bash
curl "http://127.0.0.1:8000/api/analysis/ownership?comparison=physician&measure=px_recommend"
```

Abbreviated response (default parameters):

```json
{
 "analysis": "ownership",
 "params": {"comparison": "proprietary", "measure": "readm_hosp_wide", "confidence": 0.95},
 "comparison_label": "Proprietary (investor-owned)",
 "results": [{"measure": "readm_hosp_wide", "mean_for_profit": 16.584783, "mean_non_profit": 16.074256,
              "specs": {"raw": {"gap": 0.510526, "...": "..."}, "income": {"gap": 0.405, "n": 2394, "...": "..."}},
              "share_of_gap_explained_by_income": 0.11897}, "... 13 more ..."],
 "by_income_quintile": {"measure": "readm_hosp_wide",
                        "groups": [{"peer_group": 1, "gap": 0.33, "n_for_profit": 150, "reliable": true, "...": "..."}, "..."]},
 "meta": {"cached": false, "elapsed_ms": 2900}
}
```

The first request for a parameter set fits 70 regressions and takes about 3 seconds; repeats
are served from cache. Invalid `comparison`, `measure` or `confidence` returns HTTP 422.
