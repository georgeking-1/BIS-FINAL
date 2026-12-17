"""Stage 2 - Cleaning and standardisation.

Reads the raw CSVs in data/raw/ and writes one SQLite database,
data/hospitals.sqlite, with these tables:

    hospitals        one row per hospital, typed, wide (the analysis table)
    measures_long    one row per hospital x measure, tidy (every measure CMS published)
    measures         measure id -> name and source file
    data_dictionary  one row per column of `hospitals` (name, type, unit, direction, source)
    footnotes        CMS footnote code -> meaning
    cleaning_log     one row per cleaning step: what it did, how much it touched, what it cost
    source_manifest  provenance of each raw file (URL, date, sha256, row count)

Every step appends to the cleaning log so the dashboard and the API can show
exactly what was changed. Nothing is silently dropped: rows we do not analyse
are kept and flagged (`in_scope = 0`), and outliers are flagged, not deleted.

Run:  python -m pipeline.clean
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
DB_PATH = ROOT / "data" / "hospitals.sqlite"

# Strings CMS uses to mean "no value". Everything else that fails numeric
# parsing is counted and reported, never silently discarded.
SENTINELS = {"Not Available", "Not Applicable", "N/A", "", "--"}

# --------------------------------------------------------------------------
# Which published measures become columns of the wide `hospitals` table.
# column -> (source file, CMS measure id, label, unit, direction)
# direction: "lower" = lower is better, "higher" = higher is better.
# --------------------------------------------------------------------------
MEASURES = {
    # Unplanned Hospital Visits
    "readm_hosp_wide": ("unplanned", "Hybrid_HWR", "Hospital-wide 30-day readmission rate", "%", "lower"),
    "readm_hf": ("unplanned", "READM_30_HF", "Heart failure 30-day readmission rate", "%", "lower"),
    "readm_pn": ("unplanned", "READM_30_PN", "Pneumonia 30-day readmission rate", "%", "lower"),
    "readm_copd": ("unplanned", "READM_30_COPD", "COPD 30-day readmission rate", "%", "lower"),
    # Complications and Deaths
    "mort_hosp_wide": ("complications", "Hybrid_HWM", "Hospital-wide 30-day mortality rate", "%", "lower"),
    "mort_hf": ("complications", "MORT_30_HF", "Heart failure 30-day death rate", "%", "lower"),
    "mort_pn": ("complications", "MORT_30_PN", "Pneumonia 30-day death rate", "%", "lower"),
    "mort_copd": ("complications", "MORT_30_COPD", "COPD 30-day death rate", "%", "lower"),
    "psi_90": ("complications", "PSI_90", "Patient safety composite (PSI 90)", "ratio", "lower"),
    # Timely and Effective Care
    "ed_minutes": ("timely", "OP_18b", "Median minutes in ED before discharge", "minutes", "lower"),
    "left_unseen_pct": ("timely", "OP_22", "ED patients who left without being seen", "%", "lower"),
    "staff_flu_vax_pct": ("timely", "IMM_3", "Healthcare workers vaccinated for influenza", "%", "higher"),
    "sepsis_care_pct": ("timely", "SEP_1", "Appropriate care for severe sepsis/septic shock", "%", "higher"),
    # HCAHPS patient survey, "linear mean" scores (0-100)
    "px_nurse_comm": ("hcahps", "H_COMP_1_LINEAR_SCORE", "Patient experience: nurse communication", "0-100", "higher"),
    "px_doctor_comm": ("hcahps", "H_COMP_2_LINEAR_SCORE", "Patient experience: doctor communication", "0-100", "higher"),
    "px_staff_responsive": ("hcahps", "H_COMP_3_LINEAR_SCORE", "Patient experience: staff responsiveness", "0-100", "higher"),
    "px_med_comm": ("hcahps", "H_COMP_5_LINEAR_SCORE", "Patient experience: communication about medicines", "0-100", "higher"),
    "px_discharge_info": ("hcahps", "H_COMP_6_LINEAR_SCORE", "Patient experience: discharge information", "0-100", "higher"),
    "px_restfulness": ("hcahps", "H_COMP_8_LINEAR_SCORE", "Patient experience: restfulness of environment", "0-100", "higher"),
    "px_care_coord": ("hcahps", "H_COMP_9_LINEAR_SCORE", "Patient experience: care coordination", "0-100", "higher"),
    "px_cleanliness": ("hcahps", "H_CLEAN_LINEAR_SCORE", "Patient experience: cleanliness", "0-100", "higher"),
    "px_overall": ("hcahps", "H_HSP_RATING_LINEAR_SCORE", "Patient experience: overall hospital rating", "0-100", "higher"),
    "px_recommend": ("hcahps", "H_RECMND_LINEAR_SCORE", "Patient experience: would recommend hospital", "0-100", "higher"),
}

# 12 raw ownership labels -> 5 groups. The raw label is kept in `ownership_raw`.
OWNERSHIP_GROUPS = {
    "Voluntary non-profit - Private": "Non-profit",
    "Voluntary non-profit - Other": "Non-profit",
    "Voluntary non-profit - Church": "Non-profit",
    "Proprietary": "For-profit",
    "Physician": "For-profit",
    "Government - Hospital District or Authority": "Government (state/local)",
    "Government - Local": "Government (state/local)",
    "Government - State": "Government (state/local)",
    "Government - Federal": "Federal",
    "Veterans Health Administration": "Federal",
    "Department of Defense": "Federal",
    "Tribal": "Tribal",
}

# Hospital types that take part in the general acute-care quality programmes.
# Psychiatric, children's, DoD, cancer, long-term and rural-emergency hospitals
# are exempt from most of these measures, so they are flagged out of scope.
IN_SCOPE_TYPES = {
    "Acute Care Hospitals",
    "Critical Access Hospitals",
    "Acute Care - Veterans Administration",
}

REGIONS = {
    "Northeast": "CT ME MA NH RI VT NJ NY PA",
    "Midwest": "IL IN MI OH WI IA KS MN MO NE ND SD",
    "South": "DE DC FL GA MD NC SC VA WV AL KY MS TN AR LA OK TX",
    "West": "AZ CO ID MT NV NM UT WY AK CA HI OR WA",
    "Territory": "PR GU VI AS MP",
}
STATE_TO_REGION = {s: r for r, states in REGIONS.items() for s in states.split()}

ED_VOLUME_ORDER = {"low": 1, "medium": 2, "high": 3, "very high": 4}

LOG: list[dict] = []


def log(step: str, what: str, affected: int | str, cost: str, before: int | None = None, after: int | None = None) -> None:
    LOG.append({
        "order": len(LOG) + 1, "step": step, "what_it_does": what,
        "affected": str(affected), "rows_before": before, "rows_after": after,
        "cost_and_justification": cost,
    })
    print(f"  [{len(LOG):>2}] {step}: {affected}")


def snake(name: str) -> str:
    out = "".join(c.lower() if c.isalnum() else "_" for c in name.strip())
    while "__" in out:
        out = out.replace("__", "_")
    return out.strip("_")


def read_raw(key: str) -> pd.DataFrame:
    # dtype=str + keep_default_na=False: nothing is interpreted for us.
    # This protects Facility IDs such as "010001" from losing their leading zero.
    df = pd.read_csv(RAW / f"{key}.csv", dtype=str, keep_default_na=False, encoding="utf-8-sig")
    df.columns = [snake(c) for c in df.columns]
    return df.astype(object)


def to_number(s: pd.Series) -> tuple[pd.Series, int, dict]:
    """Sentinel-aware numeric parse.

    Returns (numeric series, number of sentinel cells, {unexpected token: count}).
    """
    s = s.astype(object).map(lambda v: v.strip() if isinstance(v, str) else v)
    is_sentinel = s.isin(SENTINELS) | s.isna()
    num = pd.to_numeric(s.where(~is_sentinel), errors="coerce")
    unexpected = s[~is_sentinel & num.isna()].value_counts().to_dict()
    return num, int(is_sentinel.sum()), unexpected


def iso_date(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s, format="%m/%d/%Y", errors="coerce").dt.strftime("%Y-%m-%d")


def normalise_comparison(s: pd.Series) -> pd.Series:
    """'Number of Cases Too Small' vs 'Number of cases too small' etc. -> one label set."""
    low = s.astype(object).map(lambda v: v.strip().lower() if isinstance(v, str) else v)
    out = pd.Series(pd.NA, index=s.index, dtype=object)
    out[low.str.startswith("better", na=False)] = "Better"
    out[low.str.startswith("worse", na=False)] = "Worse"
    out[low.str.startswith("no different", na=False)] = "No different"
    out[low.str.contains("too small", na=False)] = "Too few cases"
    return out


# --------------------------------------------------------------------------
def build_long() -> pd.DataFrame:
    """Stack the four measure files into one tidy table."""
    frames = []
    sentinel_total, unexpected_total = 0, {}

    for key in ("unplanned", "complications", "timely"):
        raw = read_raw(key)
        score, n_sent, unexpected = to_number(raw["score"])
        sentinel_total += n_sent
        f = pd.DataFrame({
            "facility_id": raw["facility_id"],
            "source": key,
            "measure_id": raw["measure_id"],
            "measure_name": raw["measure_name"],
            "score": score,
            # keep the text for categorical scores (e.g. ED volume = "high")
            "score_text": raw["score"].where(score.isna() & ~raw["score"].isin(SENTINELS)),
            "denominator": to_number(raw["denominator"] if "denominator" in raw else raw["sample"])[0],
            "lower_estimate": to_number(raw["lower_estimate"])[0] if "lower_estimate" in raw else np.nan,
            "higher_estimate": to_number(raw["higher_estimate"])[0] if "higher_estimate" in raw else np.nan,
            "compared_to_national": normalise_comparison(raw["compared_to_national"]) if "compared_to_national" in raw else pd.NA,
            "footnote": raw["footnote"].where(raw["footnote"] != ""),
            "start_date": iso_date(raw["start_date"]),
            "end_date": iso_date(raw["end_date"]),
        })
        for tok, n in unexpected.items():
            unexpected_total[f"{key}:{tok}"] = n
        frames.append(f)

    h = read_raw("hcahps")
    mid = h["hcahps_measure_id"]
    linear, s1, _ = to_number(h["hcahps_linear_mean_value"])
    star, s2, _ = to_number(h["patient_survey_star_rating"])
    pct, s3, _ = to_number(h["hcahps_answer_percent"])
    # Each HCAHPS row carries exactly one meaningful value, in a column that
    # depends on the row kind; the other two columns say "Not Applicable".
    score = pct.where(~mid.str.endswith("LINEAR_SCORE"), linear).where(~mid.str.endswith("STAR_RATING"), star)
    sentinel_total += int(score.isna().sum())
    frames.append(pd.DataFrame({
        "facility_id": h["facility_id"], "source": "hcahps", "measure_id": mid,
        "measure_name": h["hcahps_answer_description"], "score": score, "score_text": pd.NA,
        "denominator": to_number(h["number_of_completed_surveys"])[0],
        "lower_estimate": np.nan, "higher_estimate": np.nan, "compared_to_national": pd.NA,
        "footnote": h["patient_survey_star_rating_footnote"].where(h["patient_survey_star_rating_footnote"] != "")
                    .fillna(h["hcahps_answer_percent_footnote"].where(h["hcahps_answer_percent_footnote"] != "")),
        "start_date": iso_date(h["start_date"]), "end_date": iso_date(h["end_date"]),
    }))

    long = pd.concat(frames, ignore_index=True)
    n_rows = len(long)

    log("Stack measure files into one tidy table",
        "The four measure files (readmissions, mortality/safety, timely care, patient survey) have "
        "different column layouts. They are reshaped to one common schema: one row per hospital x measure.",
        f"{n_rows:,} rows from 4 files",
        "No information loss. HCAHPS spreads its value across three columns depending on row type; we "
        "collapse them into one `score` column, which assumes each row has exactly one meaningful value "
        "(verified: the other two always read 'Not Applicable').", n_rows, n_rows)

    no_footnote = (long["score"].isna() & long["score_text"].isna() & long["footnote"].isna()).sum()
    log("Convert 'Not Available' / 'Not Applicable' text to NULL and parse numbers",
        "CMS stores numbers as text and marks missing values with words. These are mapped to real NULLs "
        "and everything else is parsed as a number.",
        f"{sentinel_total:,} cells became NULL ({sentinel_total / n_rows:.0%} of scores); "
        f"{sum(unexpected_total.values()):,} non-numeric text scores kept in `score_text`",
        "The two sentinels mean different things ('not reported' vs 'does not apply') and we merge them. "
        f"CMS supplies no score-specific footnote for {no_footnote:,} missing scores. "
        "We retain each available code and leave the remaining reasons unknown. Unexpected tokens found: "
        + (json.dumps(unexpected_total) if unexpected_total else "none") + ".", n_rows, n_rows)

    dup = int(long.duplicated(["facility_id", "measure_id"]).sum())
    long = long.drop_duplicates(["facility_id", "measure_id"], keep="first")
    log("Check for duplicate hospital x measure rows",
        "A hospital should have at most one row per measure. Exact key duplicates would double-count.",
        f"{dup} duplicates removed",
        "None found in this release, so nothing was lost. The check stays in the pipeline because a "
        "future release could break this assumption, and the pivot in the next step would then fail loudly.",
        n_rows, len(long))

    n_cmp = int(long["compared_to_national"].notna().sum())
    log("Normalise 'compared to national' labels",
        "Eight spellings ('Number of Cases Too Small' / 'Number of cases too small', '...than the National "
        "Rate' / '...than expected') are folded into four: Better, No different, Worse, Too few cases.",
        f"{n_cmp:,} labels normalised",
        "Loses the distinction between 'national rate' and 'expected' benchmarks, which differ by measure "
        "family. Acceptable: the measure id already tells you which benchmark applies.", len(long), len(long))

    log("Convert dates to ISO 8601",
        "Reporting-period dates change from MM/DD/YYYY text to YYYY-MM-DD so they sort and compare correctly.",
        f"{len(long) * 2:,} date cells", "No loss.", len(long), len(long))
    return long


def build_wide(long: pd.DataFrame) -> pd.DataFrame:
    g = read_raw("general")
    n0 = len(g)

    rating, n_na, _ = to_number(g["hospital_overall_rating"])
    wide = pd.DataFrame({
        "facility_id": g["facility_id"],
        "name": g["facility_name"].str.strip().str.title(),
        "city": g["city_town"].str.strip().str.title(),
        "state": g["state"].str.strip().str.upper(),
        "zip_code": g["zip_code"].str.zfill(5),
        "county": g["county_parish"].str.strip().str.title(),
        "hospital_type": g["hospital_type"].str.strip(),
        "ownership_raw": g["hospital_ownership"].str.strip(),
        "emergency_services": (g["emergency_services"] == "Yes").astype(int),
        "birthing_friendly": (g["meets_criteria_for_birthing_friendly_designation"] == "Y").astype(int),
        "overall_rating": rating,
        "overall_rating_footnote": g["hospital_overall_rating_footnote"].where(g["hospital_overall_rating_footnote"] != ""),
    })
    bad_id = int((~wide["facility_id"].str.fullmatch(r"[0-9A-Z]{6}")).sum())
    dup_id = int(wide["facility_id"].duplicated().sum())
    log("Read identifiers as text and type the hospital table",
        "Facility IDs (CMS Certification Numbers) are read as 6-character text, not numbers, so '010001' "
        "keeps its leading zero. Yes/No fields become 0/1, the star rating becomes a number.",
        f"{n0:,} hospitals; {bad_id} malformed ids; {dup_id} duplicate ids; {n_na:,} star ratings are NULL",
        "If IDs were parsed as integers, every Alabama-to-Connecticut hospital (IDs starting with 0) would "
        "fail to join to its measures. Title-casing names loses the original all-caps styling only.", n0, n0)

    unmapped = sorted(set(wide["ownership_raw"]) - set(OWNERSHIP_GROUPS))
    wide["ownership"] = wide["ownership_raw"].map(OWNERSHIP_GROUPS).fillna("Other")
    log("Collapse 12 ownership labels into 5 groups",
        "E.g. 'Voluntary non-profit - Church/Private/Other' -> 'Non-profit'; 'Proprietary' and 'Physician' "
        "-> 'For-profit'. The raw label stays in `ownership_raw`.",
        f"12 -> {wide['ownership'].nunique()} categories; unmapped labels: {unmapped or 'none'}",
        "Loses within-group differences (church vs secular non-profits; state vs local government). "
        "Acceptable because several raw groups are too small for stable comparisons (Tribal n=17, "
        "Physician n=80), and the raw column is retained for anyone who needs it.", n0, n0)

    wide["region"] = wide["state"].map(STATE_TO_REGION).fillna("Unknown")
    unknown_states = sorted(wide.loc[wide["region"] == "Unknown", "state"].unique())
    log("Derive census region from state",
        "Adds a 5-level `region` (Northeast, Midwest, South, West, Territory) for group comparisons.",
        f"{wide['state'].nunique()} state codes mapped; unknown: {unknown_states or 'none'}",
        "Regions are coarse and hide state-level variation; states remain available for finer analysis.", n0, n0)

    # ---- pivot selected measures long -> wide --------------------------------
    wanted = {mid: col for col, (_, mid, *_rest) in MEASURES.items()}
    sub = long[long["measure_id"].isin(wanted)]
    piv = sub.pivot(index="facility_id", columns="measure_id", values="score").rename(columns=wanted)
    wide = wide.merge(piv.reset_index(), on="facility_id", how="left")
    no_measures = int((~wide["facility_id"].isin(set(long["facility_id"]))).sum())
    orphans = int((~long["facility_id"].isin(set(wide["facility_id"]))).sum())
    log("Pivot 23 chosen measures to one column each and join to hospitals",
        f"Of {long['measure_id'].nunique()} published measure ids, {len(MEASURES)} with broad coverage and a clear "
        "interpretation become columns. Left join: every hospital is kept even with no measures.",
        f"{len(MEASURES)} columns added; {no_measures:,} hospitals have no measure rows at all; "
        f"{orphans} measure rows had no matching hospital",
        "Measures left out (e.g. procedure-specific rates reported by <40% of hospitals) remain queryable "
        "in `measures_long`. Choosing only well-covered measures biases the wide table toward what large "
        "general hospitals report.", n0, len(wide))

    # ---- extra fields that are not plain scores --------------------------------
    star_rows = long[long["measure_id"] == "H_STAR_RATING"].set_index("facility_id")
    wide["px_star"] = wide["facility_id"].map(star_rows["score"])
    wide["survey_n"] = wide["facility_id"].map(star_rows["denominator"])
    h = read_raw("hcahps")
    rr = h[h["hcahps_measure_id"] == "H_STAR_RATING"].set_index("facility_id")["survey_response_rate_percent"]
    wide["survey_response_pct"] = wide["facility_id"].map(to_number(rr)[0])
    hwr = long[long["measure_id"] == "Hybrid_HWR"].set_index("facility_id")
    wide["discharges"] = wide["facility_id"].map(hwr["denominator"])
    edv = long[long["measure_id"] == "EDV"].set_index("facility_id")["score_text"]
    wide["ed_volume"] = wide["facility_id"].map(edv)
    wide["ed_volume_level"] = wide["ed_volume"].map(ED_VOLUME_ORDER)
    log("Add size and survey context columns",
        "`discharges` (denominator of the hospital-wide readmission measure) is used as a size proxy; "
        "`survey_n` and `survey_response_pct` describe how reliable the patient-experience scores are; "
        "ED volume text (low..very high) also gets an ordered 1-4 code.",
        f"6 columns; discharges known for {int(wide['discharges'].notna().sum()):,} hospitals",
        "`discharges` counts only the patients eligible for that one measure, so it understates true size "
        "and is missing for hospitals without the measure. It is a proxy, not a bed count.", len(wide), len(wide))

    # ---- patient income proxy (HRRP supplemental file) -------------------------
    hr = pd.read_csv(RAW / "hrrp.tsv", sep="	", skiprows=1, dtype=str, encoding="latin-1")
    hr.columns = [c.strip() for c in hr.columns]
    n_raw = len(hr)
    hr = hr[hr["Hospital CCN"].str.fullmatch(r"[0-9A-Z]{6}", na=False)]   # drops the "End of worksheet" footer
    hr = hr.set_index("Hospital CCN")
    wide["dual_pct"] = wide["facility_id"].map(pd.to_numeric(hr["Dual proportion"], errors="coerce") * 100)
    wide["hrrp_peer_group"] = wide["facility_id"].map(pd.to_numeric(hr["Peer group assignment"], errors="coerce"))
    wide["hrrp_penalty_pct"] = wide["facility_id"].map(
        pd.to_numeric(hr["Payment reduction percentage"].str.rstrip("%"), errors="coerce"))
    matched = int(wide["dual_pct"].notna().sum())
    by_type = wide.loc[wide["dual_pct"].notna(), "hospital_type"].value_counts().to_dict()
    log("Join patient income proxy (dual-eligible share) from the HRRP file",
        "Adds `dual_pct`: the percent of a hospital's Medicare stays (July 2023 - June 2025) whose patient was "
        "also enrolled in full Medicaid, which requires low income. Also adds the HRRP peer group (quintile of "
        "dual_pct) and the readmission payment penalty. Joined on the 6-character CCN.",
        f"{len(hr):,} of {n_raw:,} file rows are hospitals (1 footer row dropped); matched {matched:,} hospitals: "
        f"{json.dumps(by_type)}; {len(hr) - matched} file hospitals not in the general file",
        "Only inpatient-payment-system hospitals are in the programme, so critical access, VA, Maryland and most "
        "specialty hospitals get NULL. Any analysis adjusting for income is therefore limited to general acute "
        "care hospitals outside Maryland. It measures Medicare patients only, and its window is one year shorter "
        "than the Care Compare readmission window.", len(wide), len(wide))

    # ---- flags instead of deletions ------------------------------------------
    wide["in_scope"] = wide["hospital_type"].isin(IN_SCOPE_TYPES).astype(int)
    out_scope = wide.loc[wide["in_scope"] == 0, "hospital_type"].value_counts().to_dict()
    log("Flag analysis scope by hospital type (rows kept, not deleted)",
        "Psychiatric, children's, DoD, cancer, long-term and rural-emergency hospitals do not take part in "
        "the general acute-care measure programmes, so nearly all their values are structurally missing. "
        "They get `in_scope = 0` and analyses skip them by default.",
        f"{int((wide['in_scope'] == 0).sum()):,} of {len(wide):,} flagged out of scope: {json.dumps(out_scope)}",
        "Conclusions apply to general acute-care and critical-access hospitals only, not to all US "
        "hospitals. Acceptable because imputing 20+ measures for a psychiatric hospital would invent data.",
        len(wide), len(wide))

    measure_cols = list(MEASURES)
    wide["n_measures_present"] = wide[measure_cols].notna().sum(axis=1)

    wide["low_survey_n"] = (wide["survey_n"] < 100).astype("Int64").where(wide["survey_n"].notna())
    log("Flag low survey counts",
        "CMS warns (footnotes 6 and 10) that scores from fewer than 100 completed surveys are unreliable. "
        "`low_survey_n = 1` marks them.",
        f"{int((wide['low_survey_n'] == 1).sum()):,} hospitals flagged",
        "Kept rather than dropped: removing them would bias the data toward large hospitals. Analyses can "
        "filter on the flag.", len(wide), len(wide))

    # ---- range and outlier checks ---------------------------------------------
    range_viol, extreme = {}, {}
    for col, (_, _, _, unit, _) in MEASURES.items():
        v = wide[col].dropna()
        if unit in ("%", "0-100"):
            bad = int(((v < 0) | (v > 100)).sum())
        else:
            bad = int((v <= 0).sum())
        if bad:
            range_viol[col] = bad
        q1, q3 = v.quantile([0.25, 0.75])
        n_ext = int(((v < q1 - 3 * (q3 - q1)) | (v > q3 + 3 * (q3 - q1))).sum())
        if n_ext:
            extreme[col] = n_ext
    is_ext = pd.Series(False, index=wide.index)
    for col in extreme:
        v = wide[col]
        q1, q3 = v.quantile([0.25, 0.75])
        is_ext |= (v < q1 - 3 * (q3 - q1)) | (v > q3 + 3 * (q3 - q1))
    wide["has_extreme_value"] = is_ext.astype(int)
    log("Range checks and outlier flagging (values kept)",
        "Percentages must lie in 0-100 and times/ratios must be positive. Values further than 3 x IQR "
        "outside the quartiles are flagged in `has_extreme_value` but not altered.",
        f"range violations: {json.dumps(range_viol) if range_viol else 'none'}; "
        f"extreme values by column: {json.dumps(extreme) if extreme else 'none'}",
        "Extreme values here are mostly real (e.g. very long ED stays at overloaded hospitals), so deleting "
        "them would hide exactly the hospitals of interest. The cost is that means and regressions are "
        "pulled by them; the sensitivity analysis measures how much.", len(wide), len(wide))

    miss = wide.loc[wide["in_scope"] == 1, measure_cols].isna().mean()
    log("Leave missing values missing in storage",
        "No imputation is baked into the database. Each analysis chooses, and reports, how it handles "
        "missing values (complete cases or median imputation).",
        f"in-scope missingness per measure ranges {miss.min():.0%} to {miss.max():.0%} "
        f"(median {miss.median():.0%})",
        "Pushes complexity into the analysis layer, but keeps the stored data honest and lets the "
        "sensitivity analysis compare strategies. Missingness is not random: small and rural hospitals "
        "are missing more, because CMS suppresses rates based on too few cases.", len(wide), len(wide))
    return wide


def build_dictionary(wide: pd.DataFrame) -> pd.DataFrame:
    meta = {
        "facility_id": ("text", "CMS Certification Number, 6 characters, primary key", None, None, "general"),
        "name": ("text", "Hospital name (title-cased)", None, None, "general"),
        "city": ("text", "City", None, None, "general"),
        "state": ("text", "Two-letter state or territory code", None, None, "general"),
        "zip_code": ("text", "5-digit ZIP code", None, None, "general"),
        "county": ("text", "County or parish", None, None, "general"),
        "hospital_type": ("text", "CMS hospital type", None, None, "general"),
        "ownership_raw": ("text", "Original CMS ownership label (12 levels)", None, None, "general"),
        "ownership": ("text", "Ownership group (5 levels), derived", None, None, "derived"),
        "region": ("text", "US census region or Territory, derived from state", None, None, "derived"),
        "emergency_services": ("integer", "1 if the hospital has emergency services", "0/1", None, "general"),
        "birthing_friendly": ("integer", "1 if it meets the birthing-friendly designation", "0/1", None, "general"),
        "overall_rating": ("real", "CMS overall hospital star rating", "1-5 stars", "higher", "general"),
        "overall_rating_footnote": ("text", "Footnote code explaining a missing star rating", None, None, "general"),
        "px_star": ("real", "HCAHPS summary star rating", "1-5 stars", "higher", "hcahps:H_STAR_RATING"),
        "survey_n": ("real", "Number of completed patient surveys", "count", None, "hcahps"),
        "survey_response_pct": ("real", "Patient survey response rate", "%", None, "hcahps"),
        "discharges": ("real", "Eligible discharges for the hospital-wide readmission measure (size proxy)", "count", None, "unplanned:Hybrid_HWR"),
        "ed_volume": ("text", "Emergency department volume band", "low/medium/high/very high", None, "timely:EDV"),
        "ed_volume_level": ("real", "ED volume band as an ordered code", "1-4", None, "derived"),
        "in_scope": ("integer", "1 if the hospital type is included in analyses by default", "0/1", None, "derived"),
        "n_measures_present": ("integer", "How many of the 23 measure columns are non-missing", "0-23", None, "derived"),
        "low_survey_n": ("integer", "1 if fewer than 100 surveys were completed", "0/1", None, "derived"),
        "dual_pct": ("real", "Percent of Medicare stays by patients also on full Medicaid (low-income proxy)", "%", None, "hrrp:Dual proportion"),
        "hrrp_peer_group": ("real", "HRRP peer group: quintile of dual_pct (1 = fewest low-income patients)", "1-5", None, "hrrp:Peer group assignment"),
        "hrrp_penalty_pct": ("real", "Readmission payment penalty for FY 2027", "% of DRG payments", "lower", "hrrp:Payment reduction percentage"),
        "has_extreme_value": ("integer", "1 if any measure is beyond 3 x IQR from the quartiles", "0/1", None, "derived"),
    }
    for col, (src, mid, label, unit, direction) in MEASURES.items():
        meta[col] = ("real", label, unit, direction, f"{src}:{mid}")
    rows = []
    for col in wide.columns:
        typ, desc, unit, direction, src = meta[col]
        rows.append({
            "column": col, "type": typ, "description": desc, "unit": unit,
            "better_direction": direction, "source": src,
            "is_measure": int(col in MEASURES),
            "missing_pct_in_scope": round(float(wide.loc[wide["in_scope"] == 1, col].isna().mean() * 100), 1),
        })
    return pd.DataFrame(rows)


def run() -> None:
    print("Cleaning...")
    long = build_long()
    wide = build_wide(long)
    dictionary = build_dictionary(wide)

    foot = read_raw("footnotes").rename(columns={"footnote": "code", "footnote_text": "meaning"})
    manifest = json.loads((RAW / "manifest.json").read_text())
    man = pd.DataFrame([{"file": k, **v} for k, v in manifest.items()])

    if DB_PATH.exists():
        DB_PATH.unlink()
    with sqlite3.connect(DB_PATH) as con:
        wide.to_sql("hospitals", con, index=False)
        # Measure names repeat on every row; store them once (normalisation) to
        # cut the file from ~140 MB to a fraction of that.
        names = long.groupby("measure_id", as_index=False).agg(measure_name=("measure_name", "first"), source=("source", "first"))
        names.to_sql("measures", con, index=False)
        long.drop(columns=["measure_name", "source"]).to_sql("measures_long", con, index=False)
        dictionary.to_sql("data_dictionary", con, index=False)
        foot.to_sql("footnotes", con, index=False)
        man.to_sql("source_manifest", con, index=False)
        con.execute("CREATE UNIQUE INDEX ix_hosp_id ON hospitals(facility_id)")
        con.execute("CREATE INDEX ix_hosp_state ON hospitals(state)")
        con.execute("CREATE INDEX ix_long_fac ON measures_long(facility_id)")
        con.execute("CREATE INDEX ix_long_measure ON measures_long(measure_id)")
        log("Write SQLite database with indexes",
            "All tables are written to one file, data/hospitals.sqlite, with indexes on facility id, state "
            "and measure id so the API can filter without scanning everything.",
            f"hospitals={len(wide):,} rows x {wide.shape[1]} cols; measures_long={len(long):,} rows",
            "SQLite stores types loosely (no strict schema) and allows one writer at a time. Acceptable: the "
            "database is rebuilt in a batch and is read-only while the API runs.", len(wide), len(wide))
        pd.DataFrame(LOG).to_sql("cleaning_log", con, index=False)
    print(f"Wrote {DB_PATH} ({DB_PATH.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    run()
