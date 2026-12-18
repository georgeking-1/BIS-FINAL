# Hospital Quality Explorer — Design Document

Author: George King · Data release: CMS Care Compare, October 2026 · Retrieved 16 November 2026

This document explains each significant choice in the pipeline, what it cost, and where
the system would fail. Numbers quoted here come from the running system and can be
reproduced with the API calls shown.

## 1. Dataset

**What it is.** Five hospital-level tables from the Centers for Medicare & Medicaid
Services (CMS) Provider Data Catalog, the data behind the public "Care Compare" website:

| File | CMS id | Rows | Shape | Content |
|---|---|---|---|---|
| Hospital General Information | `xubh-q36u` | 5,435 | one row per hospital | name, location, type, ownership, overall star rating |
| Unplanned Hospital Visits | `632h-zaca` | 67,018 | hospital × measure | readmission rates |
| Complications and Deaths | `ynj2-r877` | 95,740 | hospital × measure | mortality and patient-safety indicators |
| Patient Survey (HCAHPS) | `dgck-syfz` | 512,209 | hospital × question × answer | patient-experience scores |
| Timely and Effective Care | `yv7e-xc69` | 161,313 | hospital × measure | ED waiting times, sepsis care, staff vaccination |

A seventh file adds a patient-income measure: the **FY 2027 Hospital Readmissions
Reduction Program (HRRP) supplemental file** (2,912 hospitals). It gives each hospital's
*dual proportion*: the share of its Medicare stays (July 2023 – June 2025) by patients also
enrolled in full Medicaid, which requires low income. It is used only by the ownership analysis.

A sixth small file, the Footnote Crosswalk (`y9us-9xdf`, 32 rows), maps CMS footnote
codes to their meaning and is used to explain why values are missing.

**Why it is interesting.** These are the measures on which US hospitals are publicly
ranked and, in part, paid. Three questions drive the project: do hospitals fall into
distinct quality profiles; does good patient experience go with good clinical outcomes;
and how much of the differences between hospitals is explained by what kind of hospital
it is (size, owner, region) rather than how well it performs.

**Why it is non-trivial.** Numbers are stored as text with word sentinels ("Not
Available", "Not Applicable"); 35% of all scores are missing, for at least eight
different documented reasons; the four measure files have four different layouts;
category labels are inconsistently capitalised; measures cover different reporting
periods; and missingness is strongly related to hospital size.

## 2. Acquisition

`pipeline/acquire.py` uses the catalog's metadata API:

```
GET https://data.cms.gov/provider-data/api/1/metastore/schemas/dataset/items/{dataset_id}
```

The response contains the current CSV `downloadURL`. The script downloads that file in
64 KiB chunks with up to four attempts to establish the request (exponential backoff on HTTP 429/5xx), and writes
`data/raw/manifest.json` with the URL, CMS release date, retrieval time, byte size, row
count and SHA-256 of each file.

**Why resolve the URL through the API instead of hard-coding it.** The file URL contains
a hash that changes at every release; the dataset id is permanent. Hard-coded URLs would
break within three months.

**Why bulk CSV and not the row-level query API.** CMS also offers a paged datastore
query endpoint. For 836,000 rows that would be hundreds of sequential requests, slower
and more exposed to rate limits than one file download, and it would return exactly the
same data.

**Reproducing it.** `python -m pipeline.acquire` reuses files whose size and SHA-256
match the manifest. Each file is staged in the destination directory and replaced only
after the write completes. Rerun the command after an interrupted transfer. Use
`--force` to refresh all files. CMS may have published a newer release, so compare
the new checksums with the committed manifest.

**What did not work.** The first version sent a descriptive `User-Agent` header. CMS's
edge firewall returned HTTP 403 for it, while the `requests` default was accepted. The
script now sends the default.

**The income file is not in the catalog.** CMS posts the HRRP supplemental file as a zip on
its yearly inpatient payment-rule pages. `acquire_hrrp()` downloads the zip, keeps the main
worksheet unchanged as `data/raw/hrrp.tsv`, and records it in the same manifest. Its URL is
pinned to the FY 2027 release on purpose: a different year would cover a different period.
The FY 2027 file was chosen because its window (July 2023 – June 2025) sits inside the Care
Compare readmission window (July 2022 – June 2025).

## 3. Permissions and ethics

- **Licence.** The data are produced by a US federal agency and published as open data
  (`accessLevel: public` in the catalog metadata). Works of the US government are in the
  public domain under 17 U.S.C. § 105. The catalog record does not carry an explicit
  licence field, which is a weakness of the provider (see §4).
- **No personal data.** Every row describes a hospital. There are no patient records and
  no PHI. CMS suppresses any rate based on too few cases (footnote 1) before
  publication, so small counts cannot be used to re-identify patients.
- **Named institutions.** Hospitals are named. The dashboard therefore avoids ranking
  language, shows uncertainty, and states that associations are not causal. A hospital
  with a poor score here may serve a sicker or poorer population.

## 4. Provider quality

| Aspect | Assessment |
|---|---|
| Metadata | Good. DCAT-style JSON per dataset: title, description, issued/modified/released dates, contact, link to a PDF data dictionary. |
| Licence clarity | Adequate, not ideal. Public access is stated; no machine-readable licence field. Public-domain status follows from federal law, not from the record. |
| Update cadence | Roughly quarterly. Each file carries its own `modified` date (19–26 October 2026 here), so files in one download can be from slightly different days. |
| Stability | Dataset ids are stable. File URLs are not. Measures are added and retired between releases (footnote 27 is literally "Retired"), so schema drift is expected. |
| Reproducibility | Weak on the provider side: the catalog serves only the current release at these URLs; older releases are in separate archive downloads. This project compensates with the manifest and checksums. |
| Fitness | Measures are risk-adjusted by CMS using models we cannot inspect from this data. We take the published scores as given. |

## 5. Storage format

One SQLite file, `data/hospitals.sqlite` (82 MB):

| Table | Rows | Role |
|---|---|---|
| `hospitals` | 5,435 × 50 columns | wide, typed analysis table |
| `measures_long` | 836,280 | every published hospital × measure value |
| `measures` | 176 | measure id → name and source file |
| `data_dictionary` | 47 | documents every column of `hospitals` |
| `footnotes` | 32 | CMS footnote code → meaning |
| `cleaning_log` | 15 | what each cleaning step did and cost |
| `source_manifest` | 6 | provenance of each raw file |

**Why SQLite.** The data are relational (hospitals, measures, a many-to-many fact table)
and the API needs filtered, sorted, paginated reads. SQLite gives typed columns, indexes
and SQL in a single file with no server, and it ships with Python.

**Why not the alternatives.** CSV has no types, which is the exact problem being fixed
(leading zeros in ids, numbers as text). JSON would need the whole file parsed for every
filtered request. Parquet would be the better choice for column scans over tens of
millions of rows, but it has no indexes for single-hospital lookups and adds a
dependency; at this size it buys nothing. A server database (PostgreSQL) is the scaling
path in §10 but is unnecessary for one read-only user.

**What did not work.** The first build was 141 MB because the measure name was repeated
on all 836,280 rows. Moving names into their own `measures` table cut it to 82 MB.

## 6. Cleaning decisions

The cleaning log is generated by the code as it runs and is served at `/api/pipeline`,
so the counts below are measured, not estimated.

| # | Step | Effect | What it costs | Why acceptable |
|---|---|---|---|---|
| 1 | Stack four measure files into one tidy table | 836,280 rows, one schema | Assumes each HCAHPS row holds exactly one meaningful value among three columns | Verified: the other two always read "Not Applicable" |
| 2 | Sentinels → NULL, parse numbers | 293,939 cells (35%) become NULL; 3,811 text scores (ED volume bands) kept separately | Merges "Not Available" (not reported) with "Not Applicable" (does not apply) | Retain available score footnotes. The cleaning log counts missing scores without a code, including HCAHPS linear scores. Their reasons remain unknown. |
| 3 | Duplicate check on hospital × measure | 0 found | None now | Guards the pivot against a future release that breaks the assumption |
| 4 | Normalise "compared to national" labels | 47,676 labels, 8 spellings → 4 | Loses "national rate" vs "expected" wording | The measure id already determines which benchmark applies |
| 5 | Dates to ISO 8601 | 1.67 M cells | None | — |
| 6 | Read ids as text; type the hospital table | 5,435 hospitals, 0 malformed, 0 duplicates | Title-casing loses original capitals | Parsing ids as integers would turn `010001` into `10001` and break every join for states whose ids start with 0 |
| 7 | Collapse ownership 12 → 5 groups | all labels mapped | Hides church vs secular non-profits, state vs local government | Raw label kept; several raw groups are too small to compare (Tribal 17, Physician 80) |
| 8 | Derive census region | 56 state codes mapped | Regions hide state variation | State is still available as a grouping |
| 9 | Pivot 23 of 176 measures to columns | 648 hospitals have no measure rows | Selection favours measures that large general hospitals report | The other 153 stay queryable in `measures_long` |
| 10 | Add size and survey context | `discharges` known for 4,308 | `discharges` counts patients eligible for one measure, not beds | It is labelled a proxy everywhere |
| 10b | Join patient income proxy from the HRRP file | 2,911 of 2,912 file hospitals matched (all general acute care); 1 footer row dropped | Critical access, VA, Maryland and specialty hospitals get NULL because they are outside the programme; Medicare patients only; window one year shorter than Care Compare's | Stored as `dual_pct` (%), with the CMS income quintile and readmission penalty; the ownership analysis says on screen which hospitals the income-adjusted steps cover |
| 11 | Flag scope, do not delete | 823 out of scope (632 psychiatric, 94 children's, 49 rural emergency, 32 DoD, 11 cancer, 5 long-term) | Conclusions cover general acute and critical-access hospitals only | These types are exempt from the programmes, so their values are structurally absent; imputing them would invent data |
| 12 | Flag low survey counts | 759 hospitals with < 100 surveys | Noisy scores stay in | Dropping them would bias toward large hospitals; the flag allows filtering |
| 13 | Range checks; flag extreme values | 0 range violations; 240 hospitals (5.2%) have a value beyond 3 × IQR | Means and regressions are pulled by them | They are mostly real (overloaded EDs, 132 in "left without being seen"); the sensitivity analysis measures the effect |
| 14 | No imputation in storage | missingness 7%–43% per measure, median 32% | Each analysis must handle missing values | Keeps stored data honest and lets strategies be compared |

**The most consequential decision is how missing values are handled, because
missingness is not random.** CMS suppresses rates built on too few cases, so small and
rural hospitals are missing more. Complete-case clustering on nine features keeps 2,769
of 4,612 in-scope hospitals and drops 1,843, which are disproportionately critical-access
hospitals. Any statement from that analysis describes mid-size and large hospitals.

**With more time:** multiple imputation with size and type as predictors, instead of the
two crude options offered (complete cases or median); and joining an external bed-count
file so that size is not itself a measure with missing values.

## 7. Analyses

Descriptive summaries (`/api/summary`, `/api/correlations`, the Data tab) orient the
reader and are not counted below.

### 7.1 Clustering — do hospitals fall into distinct profiles?

**Method.** K-means on z-scored measures; user chooses k (2–10), the features, the
missing-value rule and the seed. Nine default features span outcomes, ED flow, staff
vaccination and patient experience. Z-scoring is required: otherwise ED minutes (range
≈ 350) would outweigh percentages (range ≈ 10). Only four of the ten highly correlated
patient-experience scores are included by default, so that one survey does not dominate
the distance.

**Result at k = 3** (`/api/analysis/clusters?k=3`):

| Cluster | n | Profile | Mean stars | Median discharges |
|---|---|---|---|---|
| 1 | 1,156 | Patient experience +0.6 to +0.8 SD, short ED stays (−0.6 SD) | 3.49 | 816 |
| 2 | 948 | Long ED stays (+0.8 SD), lowest mortality (−0.6 SD), 99.6% acute care | 3.40 | 4,954 |
| 3 | 665 | Patient experience about −1 SD, readmissions +0.7 SD, low staff vaccination | 2.43 | 3,030 |

**Surprises.** (a) The clusters are not well separated: silhouette is 0.18, which means
quality is a continuum and the clusters are regions of it, not types. The dashboard says
so in plain words. (b) Cluster 2 has the longest ED stays and the lowest mortality: the
large busy hospitals are slow but clinically strong, so "good" is not one dimension.
(c) k = 4 looks reasonable on screen but is unstable (below).

**Validation.**
- *Seed stability* (`/api/analysis/clusters/validation`): the adjusted Rand index between
  runs from different random starts is 1.00 at k = 2, 0.97 at k = 3, **0.60 at k = 4**,
  0.87 at k = 5. At k = 4 two runs can disagree on which hospitals belong together, so
  the default is k = 3.
- *External check*: star rating is deliberately not a feature. Mean stars still differ by
  1.07 between clusters (Kruskal-Wallis p < 0.0001), so the clusters capture something
  the star rating also sees.
- *What it does not guarantee*: that three is the "true" number, or that a hospital near
  a boundary is meaningfully different from its neighbour in the next cluster.

### 7.2 Prediction — how much of one measure is explained by the rest?

**Method.** Ridge regression (user-set penalty α) or random forest, scored by K-fold
cross-validation (user-set folds) against a predict-the-mean baseline.

**Results** (5 folds, ridge α = 10 unless noted):

| Target | CV R² | Forest R² | Reading |
|---|---|---|---|
| Hospital-wide readmission | 0.29 | 0.28 | ridge explained 29% of the variation across held-out hospitals |
| Hospital-wide mortality | 0.42 | 0.43 | size and Territory status matter most |
| "Would recommend" score | 0.29 | 0.35 | for-profit ownership and readmissions lower it |
| ED minutes | 0.59 | 0.63 | mostly hospital size and region |

**Surprises.** The random forest scored slightly below ridge on readmissions. These
results give little reason to prefer the more complex model here. They cannot establish
that the underlying relationship is linear. ED time had the highest R² of these four
targets. Size and region contribute to that prediction.

**Validation and leakage.**
- Every plotted prediction is out-of-fold. The API also returns each hospital’s actual
  value minus its displayed prediction. A point at +2 for readmissions means the
  model underpredicted by two percentage points. A few large positive errors stand out
  near predicted rates of 15–16%. Sparse observations at the high end make it hard to
  judge how consistently the model performs there.
- Measures from the target's own family are removed from the features. Heart-failure
  readmissions are a component of hospital-wide readmissions; leaving them in would
  inflate R² without telling us anything.
- The star rating is never a feature, because CMS computes it from these measures. For the
  same reason the API refuses `target=overall_rating`.
- Median imputation and scaling are fitted inside each training fold through a
  scikit-learn pipeline, so test-fold values never influence them.
- Fold-to-fold R² ranges from 0.22 to 0.35 for readmissions, so the second decimal of
  0.29 is not meaningful.
- *Not guaranteed*: performance on a future release (no temporal split is possible with
  one snapshot), or any causal reading of the coefficients.

### 7.3 Group comparison — do groups differ, and by how much?

**Method.** Group means with percentile-bootstrap confidence intervals (user-set
confidence level, 1,000 resamples), a Kruskal-Wallis test and the ε² effect size. The
bootstrap is used because several measures are skewed (ED "left without being seen").

**Results.**
- Readmission by ownership: non-profit 16.07% vs for-profit 16.47%. Statistically clear
  (p < 0.0001), but ε² = 0.015, a small effect: a gap of 0.4 percentage points.
- Readmission by region: Territory hospitals average 18.8% against 15.9–16.5% elsewhere
  (ε² = 0.07, n = 50).
- ED minutes by ED volume: 124 minutes (low) to 198 (very high), ε² = 0.44, a large
  effect, and a useful sanity check because the direction is known in advance.

**Validation.** Group sizes sum to the number used, and the size-weighted mean of group
means equals the overall mean (tested). A wider confidence level gives a wider interval
(tested). Groups under 20 hospitals are skipped and listed rather than shown with
meaningless intervals.

**Not guaranteed.** Each hospital counts once whatever its size, so this compares the
average hospital, not the average patient. Groups differ in case mix and location;
differences between them are not effects of the grouping.

### 7.4 Sensitivity — does a finding survive different cleaning choices?

**Method.** One correlation is re-estimated under 3 × 3 × 3 = 27 scenarios: missing-value
handling (hospitals with both values / hospitals with all 23 measures / median
imputation) × outliers (keep / winsorise 1–99% / drop beyond 3 × IQR) × minimum size
(0 / 300 / 1,000 discharges).

**Results.**
- *Patient recommendation vs readmission*: r = −0.33 by default and between −0.35 and
  −0.28 in all 27 scenarios, every interval excluding zero. **Robust.** Hospitals that
  patients recommend have lower readmission rates, however the data are cleaned.
- *ED minutes vs patient recommendation*: r ranges from −0.14 to **+0.07** and changes
  sign. **Fragile.** Among all hospitals longer ED stays go with lower scores; among large
  hospitals only, the relation disappears or reverses. Hospital size confounds both, so
  this association should not be reported as a finding.

**Surprise.** Outlier handling barely matters (mean r changes in the third decimal).
Which hospitals are included (missing-data rule and size threshold) matters far more.
Median imputation consistently pulls correlations toward zero, which is the expected
cost of putting many hospitals at one identical value.

### 7.5 Ownership — do for-profit hospitals differ from non-profits, and why?

**Question.** For-profit hospitals looked worse on several measures in the group comparison
(§7.3). Is that because of ownership, or because for-profits are a different kind of hospital
in different places, serving different patients?

**Method.** For each of 14 measures, a regression of the measure on a for-profit indicator,
adding controls one step at a time (`/api/analysis/ownership`):

| Step | Controls | Sample |
|---|---|---|
| 1 | none (the plain difference in means) | all in-scope for-profit and non-profit hospitals |
| 2 | + size (log discharges), critical access status, ED volume | hospitals with a size value |
| 3 | + state (fixed effects) | same |
| 4 | same as step 3 | only hospitals with income data |
| 5 | + low-income patient share (`dual_pct`) | same as step 4 |

Step 4 exists so that the change from step 4 to step 5 isolates the effect of adding income;
comparing step 3 with step 5 would mix the income control with the change of sample. Standard
errors for these five regressions are clustered by state, because hospitals in one state
share markets and regulation. The separate income-quintile interaction model uses HC1
heteroskedasticity-robust standard errors, which assume independence across hospitals.
The user chooses which for-profit group to compare (investor-owned, physician-owned, or both),
the measure for the five-step chart and income groups, and the confidence level.

For readmissions, the state-adjusted gap is +0.408 percentage points across 3,266
hospitals. Restricting the sample to 2,394 with income data moves it to +0.460.
Adding the share of patients eligible for both Medicare and Medicaid on that same
sample gives +0.405. The relative reduction of about 12% uses steps 4 and 5.
Rounding steps 3 and 5 to two decimals gives +0.41 for both and obscures this change.
The intervals describe individual estimates. They do not test the change between steps.

**Who the groups are.** Investor-owned hospitals are 58% in the South (non-profits 29%), only 9%
critical access (29%), and smaller (median 1,366 vs 1,750 discharges). They do not serve poorer
patients on average: their median low-income share is 19.1% against 20.9%, although they are
over-represented in both the wealthiest (28% vs 17%) and the poorest (21% vs 19%) income groups.

**Results, investor-owned vs non-profit** (gap = for-profit minus non-profit):

| Measure | 1. Raw | 3. + size, type, ED, state | 5. + income | Reduction from step 4 to 5 |
|---|---|---|---|---|
| Readmission rate (pts) | +0.51 | +0.41 | +0.41 | 12% |
| Heart failure readmission (pts) | +0.41 | +0.37 | +0.31 | 17% |
| 30-day mortality (pts) | +0.26 | +0.14 | +0.13 | 7% |
| "Would recommend" (0-100) | −3.0 | −2.9 | −2.8 | 11% |
| Discharge information (0-100) | −3.3 | −2.6 | −2.4 | 9% |
| Staff flu vaccination (pts) | −14.2 | −11.9 | −12.6 | 1% |
| CMS star rating | −0.53 | −0.50 | −0.39 | 20% |
| Readmission payment penalty (pts) | +0.08 | +0.14 | +0.14 | 3% |
| Minutes in the ED | −16.0 | −14.5 | −16.8 | (for-profits faster) |
| ED patients leaving unseen (pts) | −0.29 | −0.27 | −0.35 | (for-profits better) |
| Patient safety composite (PSI 90) | −0.04 | −0.02 | −0.03 | (for-profits better) |
| Sepsis care (pts) | −0.9 | −3.1 | −2.4 | not significant at any step |

After full adjustment investor-owned hospitals are clearly worse on 10 of 14 measures and clearly
better on 3. Within each of the five income groups the readmission gap stays positive, from
+0.33 to +0.60 points, with every 95% interval above zero.

**Surprises.**
- *Location explains about half of the mortality gap and almost none of the patient-experience
  gap.* Adding state moves mortality from +0.26 to +0.14 but leaves "would recommend" unchanged.
- *Income adjustment changes the estimate modestly.* Low-income share correlates with
  readmissions (rank correlation 0.24). Adding it reduces the estimated ownership gap
  by 12% in this sample. The proxy misses patients outside Medicare.
- *Size adjustment increases the estimated penalty gap.* The raw gap is +0.085 percentage
  points across 2,425 hospitals. Among the 2,394 with discharge counts, the gap is +0.092
  before adjustment, +0.142 after adjusting for log discharges and +0.146 after also
  controlling for ED volume. All hospitals with penalty data are general acute-care
  hospitals, so the model drops the constant critical-access indicator.
- *Physician-owned hospitals tell the opposite story.* Unadjusted, they have 0.71 points lower
  readmission than non-profits. 81% of them are in the wealthiest income group (median
  low-income share 4.9%), 47% have no emergency department and 77% have no star rating. Adding
  income removes 71% of their readmission advantage (−0.63 to −0.18). Their good numbers are
  largely about who their patients are.

**Validation.**
- *Arithmetic check (tested):* the step-1 gap equals the difference in group means; steps 4 and 5
  use exactly the same hospitals; the income-group sample sizes add up to the step-5 sample.
- *External cross-check:* CMS's own readmission penalty already compares each hospital only with
  others in the same income group. Investor-owned hospitals still pay a 0.14-point larger penalty,
  which agrees with the step-5 result from an independent calculation.
- *Matched pairs (exploratory, not in the API):* pairing each investor-owned hospital with the
  nearest-sized non-profit in the same state and type (604 pairs) gave the same signs and similar
  sizes: readmission +0.47 points, star rating −0.57.
- *What it does not guarantee:* that nothing else explains the gaps. Unmeasured differences in
  case mix, rural isolation, nurse staffing, or system membership could. The income measure
  covers Medicare patients only.

## 8. API design

REST-style, read-only, JSON over `GET`. Full reference in [API.md](API.md); interactive
documentation generated from the code at `/docs`.

| Decision | Reason | Alternative rejected |
|---|---|---|
| One route per analysis | Each has different parameters; separate routes give each its own validation and documentation | One `POST /analysis` with a type selector: less discoverable, weaker validation |
| `GET` with query parameters | Analyses are read-only and deterministic, so requests are cacheable, bookmarkable and can be pasted into a browser or `curl` | `POST` bodies |
| Parameters validated with ranges | Bad input fails fast with HTTP 422 and a structured message naming the parameter | Silently clamping values, which hides mistakes |
| Responses echo `params` with defaults filled in | A saved response is self-describing and reproducible | — |
| Responses carry `validation` and `notes` | Caveats travel with the numbers to programmatic users who never see the dashboard | Caveats only in the UI |
| Pagination on `/api/hospitals` (`limit` ≤ 1000, `next_offset`) | Bounded response size as the table grows | Returning everything |
| Column names checked against a whitelist; values bound as SQL parameters | Prevents SQL injection (tested) | String-built queries |
| In-memory LRU cache keyed by (analysis, parameters) | Results are deterministic until the pipeline is re-run; a repeated random-forest request drops from about 10 s to under 0.5 s | Recomputing each time |

**How the dashboard uses it.** The page is static HTML and JavaScript with no data and no
statistics of its own. On load it calls `/api/schema` to fill the dropdowns. Each panel
calls one route and draws the JSON. The request URL and timing are printed under every
panel and link to the raw response, so the dashboard documents its own API use.

## 9. Dashboard design

Seven tabs follow the pipeline in order: Pipeline, Data, then the five analyses. Each
analysis tab opens with the question it answers and ends with a one-sentence plain-language
conclusion generated from the result.

| View | Chosen | Obvious alternative and why not | What it may hide |
|---|---|---|---|
| Pipeline | Six clickable stage cards with live counts, plus the source and cleaning-log tables | A static diagram would drift out of date; these numbers come from `/api/pipeline` | — |
| Missingness | Sorted horizontal bars | A hospital × measure missingness matrix shows patterns but is unreadable at 4,612 rows | Whether the same hospitals are missing across measures |
| State averages | Geographic map with labelled callouts for small states, a territory selector and a national comparison | Equal tiles gave small states more space but made geography harder to recognise. Simplified Census boundaries from [US Atlas](https://github.com/topojson/us-atlas) are bundled for offline use. | Area reflects geography. The detail panel reports hospital counts and the number contributing to each selected mean. |
| Correlations | Heatmap, diverging blue–grey–red, fixed −1 to +1 scale | 24 × 24 scatterplots are unreadable | Non-linear relations; differing n per cell (shown on hover) |
| Clusters | PCA scatter coloured **and** shaped by cluster, beside a centroid heatmap | The scatter alone shows separation but not meaning; the heatmap alone shows meaning but not overlap | The two axes keep only 57% of the variance; the caption says so |
| Cluster validation | Two stacked small charts sharing the k axis | One chart with two y-axes invites comparing unrelated scales | — |
| Prediction | Predicted-vs-actual scatter with the perfect-prediction diagonal; headline tiles put the baseline next to the model | An R² number alone hides how the model fails: here it visibly compresses predictions toward the mean | Overplotting in the centre (reduced with transparency) |
| Residuals | Signed out-of-fold errors against predicted values with a dashed zero line | A histogram hides where underprediction and overprediction occur along the prediction range | Overlapping points and sparse tails can disguise changes in spread. This is a visual diagnostic. |
| Importance | Horizontal bars, coloured by "quality measure" vs "hospital characteristic" | A coefficient table is harder to scan | Correlated features share importance |
| Group comparison | Dot with confidence-interval bar, and a dashed overall-mean line | **Bar chart:** bars must start at zero, and 16.07 vs 16.47 would look identical. **Box plot:** shows spread of hospitals, not uncertainty of the mean, which is the question asked | The axis is zoomed, which can exaggerate small gaps; the caption warns, and the effect size is stated in words |
| Ownership: who they are | Side-by-side profile table (size, critical access, region, income) before any gap is shown | Jumping straight to the gaps invites a causal reading; showing how different the groups are first explains why adjustment is needed | — |
| Ownership: selected measure | Five dots with confidence intervals, hospital counts and values in the original units. Shading pairs steps 4 and 5. | A before-and-after chart skips the sample restriction. Here readers can see how much the estimate moves when the sample shrinks. | Even on the same sample, changes in the adjusted gap cannot establish causation. |
| Ownership: gaps | Forest plot, one row per measure, three markers (raw, state-adjusted, income-adjusted) in standard-deviation units, signed so right = for-profit worse | **Grouped bar chart:** bars for 14 measures × 3 steps in different units cannot share an axis; standardising and signing by "worse" puts all on one scale and makes "does it cross zero" the visual question | SD units hide the real size; the table below gives every gap in the measure's own units |
| Ownership: by income | Dot with interval for each of the five CMS income groups; hollow dots where fewer than 10 for-profits | A single interaction coefficient hides whether the gap is consistent; five dots show it directly | The groups are quintiles of all programme hospitals, not equal-sized for each ownership type |
| Sensitivity | Three labelled 3 × 3 heatmaps with the same −1 to +1 scale. Each panel uses a different missing-data rule. | A long interval plot repeats labels and makes it harder to isolate one cleaning choice. Reading down changes the outlier rule and reading across raises the discharge threshold. | Colour hides fine differences. Each button prints r and reveals n, the 95% interval and Spearman ρ. Expand the interval plot to check uncertainty across scenarios. A star marks the default there. |

**Parameters change interpretation, and the interface shows that.** Raising k splits
clusters but the stability chart shows when the split stops being reproducible. Raising
the confidence level widens the intervals. Raising the ridge penalty shrinks coefficients
toward zero without much change in R², which shows the coefficients are less certain
than the fit.

**Accessibility and interpretability.**
- Colours are a colour-blind-checked palette; clusters and scenario groups use marker
  shape as well as colour, so identity never depends on colour alone.
- Diverging scales have a neutral grey midpoint; magnitude uses a single hue.
- Every chart has a caption saying how to read it, and each has either a table of the
  same numbers or a link to the raw JSON.
- Controls are native HTML elements with labels and visible keyboard focus; the layout
  reflows to one column on narrow screens; light and dark themes follow the system setting.
- Jargon is explained where it appears ("silhouette (how well separated clusters are)").
- Not done: screen-reader descriptions of the charts themselves. The tables and JSON
  links are the fallback.

## 10. Scalability

Current size: n = 5,435 hospitals, 836,280 measure rows, p = 23 measure columns.
Measured on a laptop: cleaning under a minute; clustering 0.8 s; validation 2.6 s; ridge
0.5 s; random forest about 10 s; compare 0.15 s; sensitivity 0.7 s.

Hospital counts cannot grow much, but the same pipeline applied to ward-level or
physician-level data, or to twenty years of quarterly releases, would raise n by 10× to 1,000×.

| Stage | What breaks as n (rows) or p (measures) grows | First symptom |
|---|---|---|
| Acquisition | One 173 MB file is fine; 100 quarterly releases is about 25 GB downloaded serially | hours of download, rate limiting |
| Cleaning | pandas loads each file fully as Python strings (about 5–10× the file size in memory) | out-of-memory at roughly 10× |
| Storage | SQLite handles the volume, but allows one writer and a full rebuild replaces the file | rebuild time; no concurrent refresh |
| Clustering | k-means is O(n·k·p·iterations): fine. The silhouette is O(n²): already sampled at 2,000 points. Seed-stability multiplies the cost by the number of seeds and k values | validation takes minutes |
| Prediction | Random forest is about O(trees · n log n · p) per fold: 10 s now, minutes at 10× | request timeouts |
| Comparison | Bootstrap allocates an n_boot × n matrix per group: 1,000 × 1 M values = 8 GB | memory error |
| Ownership | 70 regressions per request, each with ~50 state dummy columns (≈ 3 s now); cost grows with measures × states × rows | slow first request; more so with county or hospital-system fixed effects |
| API | Analyses run inside the request, on one process; a long forest blocks other users. Cluster and predict responses include every point (about 0.5 MB now) | slow responses, large payloads |
| Dashboard | SVG scatter plots slow down beyond about 10,000 points | laggy hover and zoom |
| p grows | Complete-case filtering loses more hospitals with every added measure; distances become less meaningful in high dimensions; the correlation heatmap becomes unreadable past about 50 | shrinking, biased samples |

**Changes, in the order I would make them:**

1. **Pre-compute and persist default results.** Run each analysis at its default
   parameters at the end of the pipeline and store the JSON. The first page view then
   costs nothing. (The in-memory cache already does this after the first request.)
2. **Background jobs for slow analyses.** `POST` returns a job id, the client polls
   `GET /jobs/{id}`. Removes request timeouts and stops one forest from blocking the server.
3. **Return summaries, not points.** Send a 2-D binned density (or a fixed random sample of
   2,000 points) for scatter plots instead of every hospital, and switch the charts to
   WebGL rendering. Payload and rendering become independent of n.
4. **Parquet plus DuckDB for the long table**, partitioned by release. Cleaning becomes
   streaming and columnar instead of all-in-memory; then PostgreSQL if concurrent writes
   are needed.
5. **Cheaper algorithms:** MiniBatchKMeans; histogram gradient boosting instead of a
   random forest; bootstrap in chunks or analytic intervals for large groups.
6. **Incremental acquisition:** compare the catalog's `modified` date with the manifest
   and download only files that changed.

## 11. Limitations and failure modes

**Most fragile assumptions.**
1. *Published scores are comparable across hospitals.* They are risk-adjusted by CMS models
   that also shrink small hospitals toward the national mean. That is why prediction
   errors are smaller for small hospitals (Spearman +0.21 between absolute error and
   size): they have been made to look average.
2. *Missing values can be ignored or filled.* They are not missing at random (§6).
3. *One snapshot.* Measures cover different windows (some July 2022–June 2025, others
   calendar 2025). Correlating them assumes hospital performance is stable across windows.
4. *Hospitals are independent.* Many belong to systems that share management, so
   confidence intervals are somewhat too narrow.
5. *Ecological data.* Everything is hospital-level. "Hospitals with higher recommendation
   scores have lower readmissions" says nothing about individual patients.

**What would break the system or the conclusions.**

| Failure | Effect | Current defence | Gap |
|---|---|---|---|
| Schema drift: column renamed, measure retired | Pivot produces an empty column or the script raises a KeyError | Unexpected non-numeric tokens and unmapped categories are counted in the cleaning log | No hard check that each expected measure has a minimum number of values |
| CMS changes a suppression rule | Missingness shifts; complete-case samples change composition | Missingness per column is in `/api/schema` | No alert when it moves between releases |
| Measure redefined (e.g. the hospital-wide measures became "hybrid" versions) | Values not comparable with older releases | Reporting periods are stored per row | No cross-release comparison is attempted |
| Download blocked or rate-limited | Acquisition fails | Retries with backoff; raw files are kept, so cleaning and serving still work | No mirror |
| Stale cache | API serves results from the old database after a rebuild | Cache lives in process memory | The server must be restarted after re-running the pipeline; a cache key including the manifest checksum would fix it |
| Income file goes out of step | A new HRRP year covers a different window, or CMS renames its worksheet columns; the income adjustment silently compares mismatched periods or fails to join | URL pinned to FY 2027; footer row and CCN pattern checked; match count logged (2,911 of 2,912) | No check that the HRRP window still overlaps the Care Compare window |
| k-means instability | Different clusters on a different seed | Stability chart; default k = 3 | Users can still choose an unstable k |
| Model brittleness | Coefficients change with a new release | Fold-to-fold R² spread is shown | No temporal validation |

**Not attempted.** No causal claims; no patient-level inference; no ranking of individual
hospitals; no time trends.

## 12. What I tried that did not work

- A custom User-Agent on downloads: blocked with HTTP 403 (§2).
- Storing measure names on every row: 141 MB database (§5).
- k = 4 as the default cluster count: looked good, failed the stability check (§7.1).
- A random forest with 150 full-depth trees: 23 s per request. Reducing to 80 trees with
  feature subsampling gave 10 s and the same R² to two decimals.
- Sharing one status line between clustering and its validation: the second result
  overwrote the first, found while testing in the browser.
- Installing the Python environment inside the project folder: on Windows, pip failed
  with a path-length error on a deeply nested folder. The environment now lives in a
  short path outside the project, and the README says so.
- Fitting the ownership regressions with every control on every sample: critical-access
  status is constant among hospitals with income data, which made the design matrix
  singular. Controls that do not vary in a sample are now dropped before fitting.
- Using the raw ownership groups from cleaning: "For-profit" mixed investor-owned and
  physician-owned hospitals, which behave in opposite ways (§7.5), so the ownership
  analysis goes back to the raw CMS label to separate them.

## 13. Screenshots

**Pipeline tab.** The six stages with live counts from `/api/pipeline`, the raw sources
with checksums, and the generated cleaning log. Demonstrates that the dashboard shows the
whole pipeline, not only final plots.

![Pipeline tab](screenshots/pipeline.png)

**Data tab.** Headline tiles, star-rating distribution, missingness by measure, state
map with state and national reporting counts, correlation heatmap and the paginated record browser. Demonstrates the descriptive
orientation and the data endpoint in use.

![Data tab](screenshots/data.png)

**Clusters tab.** The k slider, PCA scatter, centroid heatmap, cluster table, and the
silhouette and stability charts. Demonstrates a user-controlled parameter and its validation.

![Clusters tab](screenshots/clusters.png)

**Predict tab.** Model against baseline, out-of-fold predicted-vs-actual scatter, feature
importance and signed residuals. Points above the dashed zero line show underprediction.

![Predict tab](screenshots/predict.png)

**Compare tab.** Group means with bootstrap intervals, the overall-mean reference line, and
a readmission gap of 0.40 percentage points between the highest and lowest group means.

![Compare tab](screenshots/compare.png)

**Ownership tab.** The highlighted steps compare the same 2,394 hospitals before and
after income adjustment. The plots below compare 14 outcomes and show the selected
outcome within each income group.

![Ownership tab](screenshots/ownership.png)

**Sensitivity tab.** All 27 cells show a negative correlation between recommendation
and readmission. The outlined cell shows the default and the panel below gives its interval.

![Sensitivity tab](screenshots/sensitivity.png)
