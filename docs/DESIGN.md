# Hospital Quality Explorer — Design Document

**George King · BIS 634 · December 2026**

How much do US hospitals differ in quality, and which conclusions survive a change in how the data are cleaned? I built the [Hospital Quality Explorer](../README.md) and its [programmatic API](API.md) around those questions. The unit of analysis is a hospital. The project uses public, institution-level measures from the Centers for Medicare & Medicaid Services (CMS).

**Main finding.** Hospitals with higher patient recommendation scores tended to have lower 30-day readmission rates. That association stayed negative across 27 cleaning scenarios. The association between emergency department (ED) time and recommendation changed direction. The dashboard lets a reader investigate why the second claim is less dependable.

**Data version.** All analytical results below use the files retrieved on **17 December 2026**. The repository’s original November manifest identifies an earlier version of one file. Section 2 records the difference and explains how to check a rebuild. [Dashboard screenshots](#13-screenshots) appear at the end.

## 1. Dataset

The registry identifies the hospitals. Four measure files describe outcomes, care delivery and patient experience. Two supporting sources help interpret missing scores and examine differences in the patients hospitals serve.

| CMS source | Identifier | Records | Role |
|---|---|---:|---|
| Hospital General Information | `xubh-q36u` | 5,435 | Hospital ID, location, type, ownership and overall star rating |
| Unplanned Hospital Visits | `632h-zaca` | 67,018 | Readmissions |
| Complications and Deaths | `ynj2-r877` | 95,740 | Mortality and patient safety |
| Hospital Consumer Assessment of Healthcare Providers and Systems (HCAHPS) | `dgck-syfz` | 512,209 | Survey questions, answer percentages, scores and ratings |
| Timely and Effective Care | `yv7e-xc69` | 161,313 | ED time, sepsis care and staff vaccination |
| Footnote Crosswalk | `y9us-9xdf` | 32 | Reasons for suppression or missing scores when coded |
| Hospital Readmissions Reduction Program (HRRP) supplement | FY 2027 | 2,912 hospitals | Dual eligibility, income peer group and readmission payment penalty |

CMS uses hospital measures in public reporting and payment programs. A hospital can score well on one dimension and poorly on another. I wanted to explore those tradeoffs while showing which hospitals contributed to each comparison.

The four measure files contain **836,280 rows across 176 measure IDs**. They use different layouts, embed missing-value markers in numeric fields and cover different periods. The number of hospitals reporting each measure varies considerably. A single analysis sample would hide that variation.

## 2. Acquisition

[The acquisition script](../pipeline/acquire.py) looks up each of the six catalog IDs using the CMS metadata endpoint.

```text
GET https://data.cms.gov/provider-data/api/1/metastore/schemas/dataset/items/{dataset_id}
```

It follows the returned `downloadURL` because file locations change with releases. Bulk CSV downloads require fewer requests than fetching hundreds of pages of individual rows. The client streams CSV files in 64 KiB chunks and allows up to four attempts to establish a request, with backoff for temporary failures. It stages each file before replacing the prior copy. An interrupted transfer can be retried without accepting a partial file as complete.

CMS distributes the [FY 2027 HRRP supplement](https://www.cms.gov/files/zip/fy-2027-hospital-readmissions-reduction-program-supplemental-data-file.zip) separately. The script extracts the tab-separated worksheet from the ZIP. Its July 2023–June 2025 measurement period falls within the July 2022–June 2025 window for hospital-wide readmissions. The first year is missing from the income proxy, so a changing patient population could affect that comparison.

### Which release supports these results?

The [November manifest at the code revision used for this analysis](https://github.com/georgeking-1/BIS-FINAL/blob/55497e8af551690d68a7e2aa502bc67931ece3b0/data/raw/manifest.json) records source URLs, dates, sizes, row counts and SHA-256 checksums. Six of its seven file checksums match the December build. **Complications and Deaths** is the exception.

| Complications and Deaths | November manifest | December analysis |
|---|---:|---:|
| CMS modification date | 20 Oct 2026 | 20 Nov 2026 |
| CMS release date | 12 Nov 2026 | 7 Dec 2026 |
| Rows | 95,740 | 95,740 |
| Bytes | 22,663,173 | 22,645,481 |

The [December CSV](https://data.cms.gov/provider-data/sites/default/files/resources/6af7c44d77436e5a1caac3ce39a83fe9_1795241115/Complications_and_Deaths-Hospital.csv) has the following SHA-256 checksum.

```text
bef8b0df0727a0760529fd3a0c4d5b32e6f1fe2b1e7953e36b322a33762f35e0
```

Together, the six matching checksums and the one above identify all seven inputs. Equal row counts did not guarantee identical contents. Without a row-by-row comparison of both files, I cannot attribute individual changes in the results to particular CMS revisions.

### Reproducing and checking a build

1. Follow the [environment setup](../README.md). Save the previous manifest and raw files before refreshing. The acquisition script updates the working manifest.
2. Run `python -m pipeline.acquire`. Cached files are reused when both byte count and checksum match. Use `--force` only for an intentional refresh. A fresh download can return a newer release.
3. Compare the seven checksums against the reference above. If any differ, obtain the matching archived input where available or label the run as a new snapshot. A checksum identifies a file but cannot restore a missing copy.
4. Run `python -m pipeline.clean`, then `python -m pytest -q`. Start or restart the server with `python -m uvicorn app.main:app --port 8000`. Inspect `GET /api/pipeline` to confirm the source records and cleaning counts, then compare the results in section 7 using the same parameters.

The December inputs were rebuilt in a separate directory and all **41 tests passed**. This checks the implementation against that snapshot. Tests cannot guarantee that CMS definitions will stay unchanged.

## 3. Permissions and ethics

[CMS data-use guidance](https://data.cms.gov/about) permits reuse of US government works and encourages attribution. The project credits CMS as the source of these public reports. CMS does not endorse the analysis. The catalog’s public-access metadata and any source-specific terms should be checked again when adding data.

The files contain hospital-level aggregates. The project collects no individual patient records or protected health information. It retains CMS suppression where a score is unavailable and does not attempt to reconstruct individual records. Since hospitals are named, I report coverage, uncertainty and possible confounders alongside comparisons. An observed difference alone cannot establish that one institution delivered worse care.

## 4. Provider quality

| Consideration | Assessment and consequence |
|---|---|
| Metadata | Dataset IDs, descriptions, data dictionaries, footnotes and release dates make measures traceable. Some missing scores have no score-specific explanation. |
| Licensing | CMS publishes reuse guidance separately. Public-access status alone is insufficient to determine terms for a future third-party source. |
| Update cadence | Care Compare releases are generally quarterly, with individual file updates possible between releases. The HRRP supplement follows a separate annual schedule. |
| Stability | Catalog IDs are more stable than file URLs. A renamed field or retired measure can break a pivot or change the population represented. |
| Reproducibility | A catalog request resolves the current release. Exact reproduction depends on retaining or retrieving the matching files and recording the software environment. |
| Comparability | Some clinical outcomes include CMS risk adjustment. Aggregate files cannot reproduce the underlying patient-level models. Reporting periods and eligibility also differ. |

## 5. Storage format

The rebuilt SQLite database occupies **85.9 MB (81.9 MiB)** in a single file, `data/hospitals.sqlite`.

| Table | Rows | Purpose |
|---|---:|---|
| `hospitals` | 5,435 | One row per facility, with 50 columns |
| `measures_long` | 836,280 | Published scores, dates, denominators, text values and footnotes |
| `measures` | 176 | One name and source for each measure ID |
| `data_dictionary` | 50 | Column descriptions, types, units and interpretation |
| `footnotes` | 32 | CMS footnote meanings |
| `cleaning_log` | 16 | Transformations, counts and tradeoffs |
| `source_manifest` | 7 | Input versions used for this build |

SQLite supports joins, indexed lookups and pagination without a database server. The wide table simplifies modeling. The long table preserves measures that were excluded from the model and lets readers inspect a hospital’s source records. Storing measure names once reduces repeated text at the cost of a join.

CSV remains useful for acquisition and export, but it does not enforce types. SQLite also permits flexible typing, so the cleaner parses and validates values before writing. For many releases, partitioned Parquet would make large column scans more efficient. Concurrent updates would favor a server database.

## 6. Cleaning decisions

[The cleaner](../pipeline/clean.py) records 16 steps in `cleaning_log`. Each row below follows the corresponding step in `GET /api/pipeline`.

| Step | Decision and observed result | Justification and cost |
|---|---|---|
| 1 | Stack four measure files into 836,280 rows. | One schema enables consistent checks. HCAHPS uses the measure ID suffix to select the linear score, star rating or answer percentage. New suffixes need review. |
| 2 | Convert 292,787 missing scores (35.0%) to NULL. Preserve 3,811 ED volume categories as text. | A zero would distort means. The numeric field loses the distinction between unavailable and inapplicable. Available footnotes help, but 17,666 missing scores lack a score-specific explanation. |
| 3 | Check hospital ID and measure ID together. No duplicate keys appeared. | A duplicate could inflate counts. The current code keeps the first row. Conflicting duplicates would require review before accepting that choice. |
| 4 | Normalize 48,888 national-comparison labels into four groups. | Consistent labels simplify filtering. The measure ID supplies context lost when wording is combined. |
| 5 | Convert 1,672,560 date fields to ISO format. | Dates sort consistently. Different measurement periods still need to be compared explicitly. |
| 6 | Keep six-character facility IDs as text. No malformed or duplicate registry IDs appeared. | Preserving the leading zero in `010001` protects joins. Standardizing names can alter capitalization. |
| 7 | Combine 12 ownership labels into five groups. | Larger groups support comparison. Keeping `ownership_raw` lets the ownership analysis separate physician and investor ownership. |
| 8 | Map 56 state, district and territory codes to regions. | Regions summarize geography but hide variation within regions. The state field remains available. |
| 9 | Pivot 23 of 176 measures and left-join the registry. All measure rows matched. | Broadly reported measures favor general hospitals. The other 153 remain in long form. A left join keeps 648 hospitals with no measure rows visible. |
| 10 | Add six context fields, including discharge counts for 4,308 hospitals. | The readmission denominator approximates size. It measures eligible discharges rather than beds or all visits. |
| 11 | Remove one HRRP footer and match 2,911 of 2,912 hospitals. | Dual eligibility approximates economic disadvantage among Medicare stays. Coverage is limited to participating hospitals. An unmatched value stays NULL. |
| 12 | Flag 823 out-of-scope hospitals and keep all registry rows. | Specialized facilities often lack comparable measures. Excluding them limits generalization while avoiding fabricated values. |
| 13 | Flag 759 hospitals with fewer than 100 completed surveys. | Small samples can yield noisy estimates. Deleting them would further favor large facilities. |
| 14 | Check ranges and flag 235 distinct hospitals (5.1% of 4,612 eligible) with an extreme value. No range violations appeared. | An observation beyond three interquartile ranges outside the quartiles can be genuine. Keep it and test alternatives in section 7.4. One hospital can trigger several flags. |
| 15 | Leave missing scores unfilled in storage. In-scope missingness ranges from 7% to 43% across the 23 measures, with a median of 32%. | Each analysis can state its own missing-data rule. These percentages use a different denominator from the 35.0% in step 2. |
| 16 | Write SQLite tables and index hospital IDs, state and measure IDs. | Faster reads require extra storage and a batch rebuild. Restart the service after replacing the database. |

### Who remains in the analysis?

The main sample includes general acute-care, critical-access and Veterans Administration (VA) acute-care facilities. The 823 exclusions comprise 632 psychiatric, 94 children’s, 49 rural emergency, 32 Department of Defense, 11 cancer and 5 long-term care hospitals.

The default clustering analysis requires all nine selected features. Here is the effect of that additional rule.

| Hospital type | In scope | Complete on nine features | Retained |
|---|---:|---:|---:|
| General acute care | 3,094 | 2,483 | 80.3% |
| Critical access | 1,386 | 286 | 20.6% |
| VA acute care | 132 | 0 | 0.0% |
| **Total** | **4,612** | **2,769** | **60.0%** |

Complete cases avoid making up scores but exclude 1,843 hospitals. The stark differences in retention make it unsafe to assume that the retained hospitals represent all eligible facilities. They do not establish why each score is missing. With more time, I would separate ineligibility from missing reports, compare multiple imputation where values could exist, and obtain a separate measure of hospital size.

## 7. Analyses

The Data tab uses `/api/summary` and `/api/correlations` to show distributions, reporting coverage and associations. These are descriptive aids. The five analyses below address distinct questions. Unless a different setting is stated, results use the API defaults and each reporting hospital has equal weight.

### 7.1 Clustering — do hospitals have distinct quality profiles?

**Method.** I chose k-means because it gives each group an interpretable average profile without requiring predefined labels. It tends to find compact groups and will still assign every hospital to a group when boundaries are weak.

The nine default features cover readmissions, mortality, ED time, leaving the ED unseen, staff flu vaccination and four patient-experience scores. Using a subset of the survey measures limits the weight of closely related questions. I standardize each feature by subtracting its mean and dividing by its standard deviation so the numeric scale of minutes cannot dominate percentages. Correlated features can still give one topic extra weight.

**Default fit.** `GET /api/analysis/clusters?k=3&missing=complete&seed=0` uses ten initializations. The dashboard slider covers 2–8 clusters, and the API accepts 2–10. Both default to three. When calling the underlying Python helper directly, pass `k=3` explicitly because its own default is four.

| Profile | Hospitals | Mean stars among rated hospitals | Median discharges | Interpretation |
|---|---:|---:|---:|---|
| 1 | 1,156 | 3.49 | 816 | Higher patient-experience scores and shorter ED visits |
| 2 | 948 | 3.40 | 4,954 | Longest average ED time and lowest mean mortality |
| 3 | 665 | 2.43 | 3,030 | Lower patient-experience scores and higher readmission rates |

The second profile illustrates why a single ranking would lose information. It combines about 213 minutes of ED time with the lowest mean mortality among the three groups.

**Why three?** `GET /api/analysis/clusters/validation` compares six single-start runs per k. The adjusted Rand index (ARI) measures how consistently pairs of hospitals stay together across the 15 pairs of runs. Silhouette measures separation, using at most 2,000 hospitals from the lowest-inertia run for each k to bound the distance calculations.

| k | Silhouette | Mean ARI |
|---:|---:|---:|
| 2 | 0.202 | 0.998 |
| 3 | 0.178 | 0.967 |
| 4 | 0.151 | 0.600 |
| 5 | 0.136 | 0.874 |

Two groups scored highest on separation over the tested range of 2–8. I chose three for exploration because it preserves a more detailed profile with strong agreement across starts. A silhouette of 0.178 indicates substantial overlap. These profiles are useful summaries, with little evidence of sharp boundaries.

**Checks and limitations.** Median filling retains hospitals with at least four of the nine values and fills the other gaps using feature medians. It raises coverage to 4,129 hospitals while silhouette falls to 0.162. Filling near the center can compress differences, and the sample also changes. Mean CMS star ratings differ by 1.07 stars across the default clusters. I withheld stars from clustering, but the ratings draw on related CMS measures, so this is a consistency check with limited independence.

### 7.2 Prediction — how well can we estimate a hospital’s reported rate?

**Method.** I compare ridge regression and a random forest on the same five shuffled folds, with seed 0. Ridge shrinks coefficients to stabilize a linear fit with correlated predictors. The default penalty, α = 10, is a starting value. The forest can capture nonlinear relationships and interactions. Its 80 trees, 40% feature sampling per split and minimum leaf size of five balance flexibility and computation.

Each hospital must have an observed target. The default feature set adds log discharges, emergency services, ownership, region and hospital type to the eligible quality measures. The baseline predicts the training-fold mean. The model that predicts a hospital never trains on that hospital.

| Target | Hospitals | Ridge R² | Forest R² |
|---|---:|---:|---:|
| Hospital-wide readmission | 4,308 | 0.286 | 0.282 |
| Hospital-wide mortality | 4,245 | 0.420 | 0.434 |
| Patient recommendation | 3,154 | 0.292 | 0.352 |
| ED minutes | 4,046 | 0.588 | 0.624 |

**Readmission result.** `GET /api/analysis/predict?target=readm_hosp_wide&model=ridge` explains about 29% of the variation across held-out hospitals. Mean absolute error (MAE) falls from 0.824 to 0.705 percentage points, about a 14% reduction. Ridge has slightly higher R², while forest has marginally lower MAE (0.7045 versus 0.7055). Given that near tie, I prefer the simpler ridge model for readmissions. Forest does better on other targets, especially recommendation scores.

**Validation and leakage.**

- I remove measures in the target’s family and exclude overall star rating. Related readmission rates and a composite rating could indirectly reveal the target.
- Each training fold supplies its own medians and scaling parameters. Category indicators and the minimum count of 20 are determined before splitting. A stricter pipeline would learn those categories within each fold too.
- The API returns residuals as the observed value minus the prediction rounded to three decimals. A residual of +2 means a two-percentage-point underprediction for readmissions. Several large underpredictions appear near fitted rates of 15–16%. The right tail is sparse. Summary metrics use full-precision predictions.
- Readmission fold R² ranges from 0.217 to 0.351. The small difference between methods is weak evidence for choosing a winner. Feature bars describe a separate full-sample refit. They do not estimate causal effects.
- These folds test hospitals from one snapshot. To assess future performance, I would evaluate a later release and prevent overlapping reporting windows or related hospital systems from leaking across splits. I would use nested validation before claiming an optimal penalty.

### 7.3 Group comparison — how large are the differences?

**Method.** For each group I resample hospitals with replacement 1,000 times and recompute the mean. Percentile intervals show uncertainty in that mean without assuming normal raw scores. Skewed ED measures motivated this choice. I skip and list groups with fewer than 20 hospitals. That avoids unstable displays at the cost of losing information about small groups.

The Kruskal–Wallis test compares ranks across all included groups. It can detect distributional differences, including differences in shape. The test does not identify which pair differs or directly test a difference between means. I report the rank effect size ε² alongside the p-value because large samples can detect small differences.

| Comparison | Result | Interpretation |
|---|---|---|
| Readmission by ownership | Non-profit 16.07%, all for-profit 16.47% | The descriptive gap is 0.40 percentage points. The four-group test gives p < 0.0001 and a small ε² of 0.015. |
| Readmission by region | Territories 18.77%, other regions 15.85–16.48% | ε² = 0.072. Only 50 hospitals contribute to the territory mean. |
| ED minutes by volume | Low 124 minutes, very high 198 | ε² = 0.438. The much larger difference is consistent with a relationship between throughput and wait times. |

**Checks.** For `GET /api/analysis/compare?measure=readm_hosp_wide&group_by=ownership` the retained groups total 4,294 hospitals. The tests verify that group sizes reconcile and that the size-weighted mean of group means equals the overall mean over included hospitals. A higher confidence level generally widens the intervals without changing observed means.

Each hospital contributes once. The mean describes the average reporting institution in the included groups. Estimating a patient-level rate would require compatible denominators and case definitions. Shared hospital systems may also reduce the independence assumed by the bootstrap.

### 7.4 Sensitivity — which findings survive different cleaning choices?

**Method.** I recompute Pearson’s correlation for the 27 combinations of three decisions.

| Choice | Alternatives | Why vary it? |
|---|---|---|
| Missing scores | Both selected values observed, all 23 measures observed, or median filling where at least one selected value is observed | Complete profiles can favor larger hospitals. Filling can reduce apparent variation. |
| Outliers | Retain, cap each measure at its 1st and 99th percentiles, or exclude hospitals beyond three interquartile ranges outside the quartiles of either measure | Extreme values can influence correlations while still describing genuine care conditions. |
| Size | No minimum, at least 300 discharges, or at least 1,000 | Volume thresholds can change which hospital types remain. |

**Results.** The default uses observed pairs with no trimming or size threshold.

| Pair | Default hospitals | Default Pearson r | Range over 27 scenarios |
|---|---:|---:|---:|
| Recommendation and readmission | 3,147 | −0.333 | −0.349 to −0.281 |
| ED time and recommendation | 2,904 | −0.139 | −0.142 to +0.066 |

For the first pair, the default 95% interval is −0.364 to −0.302 and Spearman’s rank correlation is −0.325. All 27 intervals exclude zero. The direction holds under the tested assumptions. Averaging r across the other choices, the missing-data rules span about 0.029, compared with just 0.003 for outlier handling.

For the second pair, the largest change occurs across discharge thresholds. Mean r across the other choices moves from −0.075 with no minimum to +0.057 at 1,000 discharges. The correlation can reverse sign. Selection by size changes the population and could contribute to the reversal. The grid cannot identify a causal explanation.

**Limits.** The intervals use Fisher’s transformation and assume independent observations. They omit imputation uncertainty. These scenarios reuse many of the same hospitals. Treat them as one sensitivity analysis. Compare `GET /api/analysis/sensitivity` with `GET /api/analysis/sensitivity?x=ed_minutes&y=px_recommend`.

### 7.5 Ownership — how does the gap change after adjustment?

**Why two ownership comparisons?** Section 7.3 combines investor-owned and physician-owned hospitals. The Ownership tab separates them because their unadjusted readmission differences relative to non-profits point in opposite directions. The default investor-owned comparison gives **+0.511 percentage points**. Physician-owned hospitals give **−0.708**. Selecting `comparison=all_for_profit` gives **+0.397**, consistent with the broader comparison.

**Method.** For each of 14 outcomes, ordinary least squares estimates the gap between a selected for-profit group and non-profits. Each model requires an observed outcome. In the unadjusted model the ownership coefficient equals the difference in group means. Adding covariates changes the comparison to account for measured differences in scale, local context and patient population.

The following results use `GET /api/analysis/ownership?comparison=proprietary&measure=readm_hosp_wide&confidence=0.95`.

| Step | What changes for hospital-wide readmissions | Hospitals | Gap in percentage points | 95% interval |
|---|---|---:|---:|---:|
| 1 | Compare observed means | 3,266 | +0.511 | +0.296 to +0.725 |
| 2 | Add log discharges, critical-access status and ED volume | 3,266 | +0.547 | +0.333 to +0.761 |
| 3 | Add state indicators | 3,266 | +0.408 | +0.248 to +0.569 |
| 4 | Restrict to hospitals with income data. Critical-access status is constant here. | 2,394 | +0.460 | +0.314 to +0.605 |
| 5 | Add the share of Medicare stays involving patients also enrolled in full Medicaid | 2,394 | +0.405 | +0.297 to +0.513 |

**Why step 4 matters.** The sample loses 872 hospitals when the income proxy is required. Only steps 4 and 5 isolate the change associated with adding that predictor on the same hospitals. Using the unrounded estimates, `1 − 0.405028 / 0.459720` gives a relative reduction of **11.9%**, or about **0.055 percentage points** in absolute terms. The intervals describe each estimate separately. They do not test whether the change itself is statistically significant.

**Why state matters.** State indicators account for differences in average levels across states. Clustering standard errors by state allows errors within each state to be related. These serve different purposes. A separate ownership-by-income-group interaction model uses HC1 robust errors, which allow unequal variance but still assume independent hospitals. Hollow markers identify groups with fewer than ten for-profit hospitals.

**Other results.** Across 14 fully adjusted comparisons, 10 gaps point toward poorer outcomes for investor-owned hospitals and three toward better outcomes with individual 95% intervals excluding zero. The sepsis-care interval includes zero. These are exploratory comparisons without a multiple-testing correction. The payment penalty gap is about +0.14 percentage points. Its direction agrees with the readmission result, although the two outcomes share underlying information.

For physician-owned hospitals, adding the proxy changes the gap from −0.634 to −0.185 percentage points. The latter interval spans −0.454 to +0.084. This example shows how pooling ownership groups can conceal differences.

**Validation and limits.** Tests check the unadjusted gap against group means, the sample sizes in steps 4 and 5 and the income group totals. Dual eligibility reflects part of the Medicare population and has different coverage from the main quality measures. Staffing, disease severity, referral patterns and system membership could still differ. These regressions estimate associations and cannot establish what would happen if a hospital changed ownership.

## 8. API design

[FastAPI routes](../app/main.py) validate inputs and call [the analysis functions](../app/analysis.py). I chose separate read-only GET routes because the analyses accept different parameters and a reader can reproduce each query with a URL. JSON supports nested results and metadata. The cleaned records endpoint also supports CSV export. [API.md](API.md) documents schemas, defaults, examples and errors. The running service exposes interactive documentation at `/docs`.

| Request | Response and use |
|---|---|
| `GET /api/pipeline` and `GET /api/schema` | Provenance, cleaning log, column descriptions, units and available measures |
| `GET /api/hospitals?state=CT&limit=5` | Cleaned hospital records and pagination fields such as `next_offset` |
| `GET /api/hospitals/010001` | One registry record and its long-form measures for inspection |
| `GET /api/summary` and `GET /api/correlations?method=spearman` | Counts, means, reporting coverage and pairwise correlations |
| `GET /api/analysis/clusters?k=3` and `GET /api/analysis/clusters/validation` | Profiles, projected coordinates, separation and agreement across seeds |
| `GET /api/analysis/predict?folds=5` | Out-of-fold predictions, residuals, baseline metrics and feature summaries |
| `GET /api/analysis/compare?group_by=ownership` | Group sizes, means, intervals, rank test and effect size |
| `GET /api/analysis/ownership?comparison=proprietary` | Group profiles, five adjustment steps and gaps by income group |
| `GET /api/analysis/sensitivity?x=px_recommend&y=readm_hosp_wide` | Each scenario’s estimates, sample size and interval plus the overall summary |

**Dashboard integration.** The [JavaScript client](../app/static/app.js) fetches the schema, reads controls and requests results from the same server. For example, changing k requests new cluster assignments. The browser positions and labels the points using the returned coordinates. The link below the analysis opens the actual JSON request. A saved offline HTML preview uses fixed responses and cannot demonstrate live API integration.

**Validation and performance.** Invalid parameters such as `k=1` return HTTP 422 with a structured error. An unknown facility ID returns 404. The records query checks requested column names against the schema and binds filter values as SQL parameters. The default record page contains 100 hospitals, with a maximum of 1,000. The browser requests 15 at a time. A per-process cache keeps up to 256 recent analysis results keyed by analysis and parameters. The server also caches hospital data in memory. Refreshing SQLite requires restarting the server to avoid stale results.

## 9. Dashboard design

Seven tabs follow the path from sources to results. Pipeline and Data establish what was measured and who is represented. The remaining tabs let a reader change a parameter, inspect the resulting figure and open the API response.

| View | Why this display | What to watch for |
|---|---|---|
| Pipeline | Six interactive stages connect source records, cleaning counts, storage and API output. A static diagram would drift from the actual run. | Inspect the source dates and log when releases change. |
| Data coverage | Horizontal bars sort measures by missingness. Thousands of hospital rows would make a full missing-value matrix difficult to read. | The bars hide whether the same hospitals are missing several measures. |
| State averages | Geography makes regional patterns easier to recognize than a ranked list. [US Atlas](https://github.com/topojson/us-atlas) boundaries are bundled with the app. Callouts and selectors keep small states and territories accessible. | Large states attract attention. Five approximate color groups show relative magnitude. Darker means a higher value, which can be favorable or unfavorable. Read the reporting count and national mean. |
| Correlations | A matrix compares 24 variables on a common −1 to +1 scale. Spearman measures rank association and Pearson measures linear association. | Cells use different reporting pairs and require at least 30 observations. A coefficient can hide curvature and outliers. |
| Clusters | Principal component analysis (PCA) reduces nine dimensions to two for display. The adjacent centroid heatmap explains which features distinguish the profiles. | Clustering uses all selected features. The default projection retains 57.3% of variance, so two points close on screen can differ in the original features. |
| Cluster validation | Separate panels share the k axis so the reader can compare separation and stability without a dual-axis plot. | Stable assignments can still overlap substantially. |
| Prediction | A diagonal line shows perfect predictions. The separate residual plot shows where signed errors occur, which a single score or error histogram would hide. | Transparent points reduce overlap. A few hospitals at the extremes provide little evidence about error spread there. |
| Feature summaries | Horizontal bars make relative magnitudes easy to scan. Ridge coefficients have direction. Forest impurity importance has no sign. | Correlated features can share importance. Neither chart identifies causes. |
| Compare | Dots and intervals show group means and their uncertainty. A boxplot would emphasize the spread of individual hospital values. | The zoomed axis can exaggerate small differences. Read the units and effect size. |
| Ownership | A profile table precedes the five-step chart. Counts and shading emphasize the same-sample comparison. The separate 14-outcome plot standardizes gaps so different units can share an axis. | Positive standardized gaps mean worse outcomes for the for-profit group. For practical size, use the original units in the focused view. The income-group plot flags small samples. |
| Sensitivity | Three labeled 3 × 3 heatmaps make one rule easy to change at a time. An expandable interval plot retains uncertainty. | The common −1 to +1 scale can hide small differences. Each cell prints r and reveals n, the interval and Spearman’s correlation when selected. |

**Accessibility.** The dashboard combines color with text, marker shapes and numerical labels. Keyboard users can select a state or a heatmap cell. Controls have labels and visible focus, the layout adapts to narrow screens, and light and dark themes follow the device. Tables and API links provide alternatives to graphical marks. Some chart details still depend on hover. Full screen-reader descriptions and keyboard access to every point remain areas for improvement.

## 10. Scalability

The current build has 5,435 hospitals, 836,280 long-form rows and 23 selected measures. Adding releases increases both the number of records and the risk of counting a facility more than once. A multi-release design would include a release or reporting period in the key, track definition changes and account for repeated hospitals in validation.

| Stage | Bottleneck as the data grow | Change I would make |
|---|---|---|
| Acquisition | Repeated full downloads increase transfer time and exposure to rate limits. | Compare source metadata and checksums, fetch changed inputs and archive each release with its manifest. |
| Cleaning | pandas reads whole files as strings and creates intermediate tables. At ten times the volume, memory can become the first constraint. | Process in batches, validate types early and write partitioned Parquet files. Check key uniqueness across batches. |
| Storage | A complete SQLite rebuild takes longer and the database allows one writer. | Query release partitions with DuckDB. For concurrent updates use PostgreSQL and publish validated versions atomically. |
| Clustering | K-means work grows roughly with rows × features × clusters × iterations per start. Doubling rows would roughly quadruple full pairwise distance work for silhouette. | Keep the existing 2,000-point silhouette cap, test mini-batch clustering and monitor profile stability. |
| Modeling | Cross-validation repeats fits. Ownership estimates up to 70 main regressions per request. More prediction features also reduce complete-case coverage. | Precompute defaults. Queue expensive jobs, reuse versioned results and track retention as features change. |
| Bootstrap | A 1,000 by 1,000,000 matrix occupies about 8 GB at eight bytes per entry, before temporary arrays. | Generate resamples in batches and retain only the means needed for interval endpoints. |
| API | Long calculations compete for CPU. Pagination limits record pages but prediction and clustering still send every point. | Include the data version in cache keys, bound job concurrency and provide summary responses with paginated details. |
| Browser | Large scatterplots slow rendering. Doubling the number of measures quadruples correlation cells. | Use density bins or a labeled display sample, retain full-data statistics on the server and let readers filter measures. |

I would measure peak memory, uncached and cached response times, payload size and browser render time at the current size, twice the rows and ten times the rows. These are proposed scaling tests. The estimates above describe expected costs rather than results from a load test.

## 11. Limitations and failure modes

The analysis describes hospitals observed over overlapping periods. It cannot establish individual patient risk, time trends or the effect of changing ownership. The rank correlation between prediction error magnitude and discharge count is about +0.21 for readmissions. Reporting rules, case mix or adjustment of small-sample estimates could contribute. The available data cannot distinguish those explanations.

| Failure | How it could change the answer | Current check and remaining gap |
|---|---|---|
| Renamed or retired measure | A column disappears or loses coverage. | The log records unexpected tokens and the schema reports missingness. Add minimum coverage checks for required fields. |
| Changed suppression or eligibility | Fewer small hospitals contribute, shifting comparisons. | Review reporting counts by hospital type and repeat section 6 on each release. Automated alerts are still needed. |
| Revised definition or reporting period | Two rates with the same label can describe different populations. | Dates are stored for each measure. Check revised dictionaries and window overlap before combining releases. |
| Incomplete download or stale cache | The UI can show a prior snapshot or mixed versions. | Staged files, hashes and retries protect inputs. Verify the build manifest and restart after replacing SQLite. |
| HRRP year or join changes | The income proxy can refer to different patients or periods. | The file is pinned and matched counts are logged. Review unmatched IDs, eligibility and overlapping dates before refreshing. |
| Shared systems and repeated testing | Intervals can be too narrow and some apparent differences can occur by chance. | Main ownership models cluster errors by state. Other methods have weaker dependence safeguards. Confirmatory work would specify primary outcomes and address multiplicity. |
| Model drift | Cluster assignments or prediction accuracy change over time. | Seed checks and cross-validation describe this snapshot. A later release is needed for temporal validation. |

## 12. What I tried and what changed

- **Downloads.** An early custom User-Agent received HTTP 403. The acquisition script uses the default client header and records failed requests through errors.
- **Repeated names.** Storing names on every measure row produced an early database of about 141 MB. Separating the name lookup reduced repeated text. The current file is 85.9 MB.
- **Cluster count.** Four groups looked plausible in projection. The drop in seed agreement from 0.967 at three to 0.600 at four changed the exploratory default.
- **Forest runtime.** An earlier 150-tree version was slow for interactive use. The current 80-tree model samples features and limits leaf size. The comparison in section 7.2 shows why a more complex model offers little practical gain on readmissions.
- **Ownership.** Combining all for-profit hospitals concealed opposite raw differences. Keeping the original CMS labels enabled the focused comparison. The income sample also had constant critical-access status, so the fitted models omit that redundant control.
- **Dashboard feedback.** A shared status line let clustering and validation overwrite each other. Separate messages now show both results.

## 13. Screenshots

**Pipeline.** The six stages connect downloaded sources and checksums to the cleaning log and serving layer.

![Pipeline stages, source files and cleaning log](screenshots/pipeline.png)

**Data.** The state map shows how many hospitals report the selected measure. The national comparison and record browser help interpret the map.

![Reporting coverage, state map, correlations and records](screenshots/data.png)

**Clusters.** The k slider changes the grouping. The projection and centroid heatmap show the profiles alongside separation and stability checks.

![Hospital profiles with validation across cluster counts](screenshots/clusters.png)

**Predict.** The baseline, held-out predictions and residuals show how the model performs. Points above the dashed residual line indicate underprediction.

![Prediction performance, feature bars and residuals](screenshots/predict.png)

**Compare.** The group means differ by up to 0.40 percentage points for readmissions. The plot shows bootstrap intervals and an overall reference line.

![Readmission means and bootstrap intervals by ownership](screenshots/compare.png)

**Ownership.** The highlighted steps compare the same 2,394 hospitals before and after adding the income proxy. The remaining charts compare outcomes and income groups.

![Five adjustments and the income-group comparison](screenshots/ownership.png)

**Sensitivity.** All 27 cells show a negative correlation between recommendation and readmission. The outlined cell identifies the default scenario.

![Three heatmaps with selected correlation and confidence interval](screenshots/sensitivity.png)
