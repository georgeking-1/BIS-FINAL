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

### `GET /api/hospitals`

| Parameter | Type | Default | Meaning |
|---|---|---|---|
| `state` | string(2) | – | two-letter code, case-insensitive |
| `region` | string | – | `Northeast`, `Midwest`, `South`, `West`, `Territory` |
| `hospital_type` | string | – | exact CMS type |
| `ownership` | string | – | `Non-profit`, `For-profit`, `Government (state/local)`, `Federal`, `Tribal` |
| `min_rating` | int 1–5 | – | minimum star rating |
| `q` | string | – | substring of the hospital name |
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
missing value), `start_date`, `end_date` (ISO dates). 404 if the id is unknown.

### `GET /api/pipeline`

Response: `sources[]` (file, dataset id, title, URL, release date, retrieval time,
bytes, rows, sha256), `cleaning_log[]` (order, step, what_it_does, affected,
rows_before, rows_after, cost_and_justification), `tables` (row counts), `footnotes[]`.

### `GET /api/summary` and `GET /api/correlations`

`/api/summary?group_by=` (optional, one of `group_columns`) returns counts by category,
the star-rating distribution, per-state averages, and for each measure `n`,
`missing_pct`, `mean`, `sd`, `min`, `p25`, `median`, `p75`, `max`.

`/api/correlations?method=spearman|pearson` returns `columns`, `labels`, `matrix`
(square array) and `pairwise_n` (hospitals behind each cell).

---

## Analyses

### 1. `GET /api/analysis/clusters`

K-means on z-scored measures, with a 2-D PCA projection for plotting.

| Parameter | Type | Default | Meaning |
|---|---|---|---|
| `k` | int 2–10 | 3 | number of clusters |
| `features` | string | 9 default measures | comma-separated measure columns, at least 2 |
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

### 1b. `GET /api/analysis/clusters/validation`

Parameters: `k_min` (2), `k_max` (8), `features`, `missing`, `n_seeds` (6, range 2–12),
`min_discharges`. Response: `by_k[]` with `k`, `silhouette`, `inertia`,
`stability_ari_mean`, `stability_ari_min`, `smallest_cluster`; and `best_k_by_silhouette`.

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
`predicted` (out-of-fold); `validation` (method, baseline, leakage guards).

The first random-forest request for a given parameter set takes about 10 seconds;
repeats are served from cache.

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

### 5. `GET /api/analysis/ownership`

Gap between a for-profit group and non-profit hospitals on 14 measures, under five nested
adjustment steps, plus the gap for one measure within each patient-income group.

| Parameter | Type | Default | Meaning |
|---|---|---|---|
| `comparison` | `proprietary`/`physician`/`all_for_profit` | `proprietary` | which for-profit hospitals to compare with non-profits |
| `measure` | string | `readm_hosp_wide` | measure for the by-income breakdown; one of the 14 in `results` |
| `confidence` | float 0.5–0.999 | 0.95 | level of all confidence intervals |

Response fields:

| Field | Type | Meaning |
|---|---|---|
| `comparison_label` | string | readable name of the for-profit group |
| `specs[]` | array | the five steps: `key` (`raw`, `structure`, `state`, `state_income_sample`, `income`), `label`, `controls` (model formula terms), `income_sample_only` |
| `profiles.for_profit`, `profiles.non_profit` | object | `n`, `median_discharges`, `critical_access_share`, `no_emergency_dept_share`, `no_star_rating_share`, `region_share`, `median_dual_pct`, `dual_pct_known`, `income_quintile_share`, `top_states` |
| `results[]` | array | one per measure: `measure`, `label`, `unit`, `better_direction`, `sd`, `mean_for_profit`, `mean_non_profit`, `specs`, `share_of_gap_explained_by_income` (null unless step 4 shows a clear gap) |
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
