"""Stage 3 - Analysis.

Pure functions: DataFrame + parameters in, plain dict out. No web code here,
so every analysis can be unit-tested and reused outside the API.

Analyses (beyond descriptive statistics)
    clusters()             k-means hospital profiles, user chooses k
    cluster_validation()   silhouette and seed-stability across a range of k
    predict()              cross-validated regression vs a naive baseline
    compare()              group differences with bootstrap confidence intervals
    sensitivity()          how one finding moves under 27 alternative cleaning choices
    ownership()            for-profit vs non-profit gaps, step by step adjusted for size, state and patient income

Descriptive
    summary(), correlations()
"""
from __future__ import annotations

import math
import sqlite3
from functools import lru_cache
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.formula.api as smf
from scipy import stats
from sklearn.cluster import KMeans
from sklearn.decomposition import PCA
from sklearn.dummy import DummyRegressor
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.metrics import adjusted_rand_score, mean_absolute_error, r2_score, silhouette_score
from sklearn.model_selection import KFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

DB_PATH = Path(__file__).resolve().parents[1] / "data" / "hospitals.sqlite"

GROUP_COLUMNS = ["ownership", "region", "hospital_type", "ed_volume", "state", "overall_rating"]
DEFAULT_CLUSTER_FEATURES = [
    "readm_hosp_wide", "mort_hosp_wide", "ed_minutes", "left_unseen_pct",
    "staff_flu_vax_pct", "px_nurse_comm", "px_staff_responsive", "px_cleanliness", "px_recommend",
]


class AnalysisError(ValueError):
    """Raised for invalid parameters; the API turns it into HTTP 422."""


# ------------------------------------------------------------------ data access
@lru_cache(maxsize=1)
def load_hospitals() -> pd.DataFrame:
    with sqlite3.connect(DB_PATH) as con:
        df = pd.read_sql("SELECT * FROM hospitals", con)
    # Plain object strings and float NaN keep downstream JSON conversion simple.
    for c in df.columns:
        if not pd.api.types.is_numeric_dtype(df[c]):
            df[c] = df[c].astype(object).where(df[c].notna(), None)
    return df


@lru_cache(maxsize=1)
def load_dictionary() -> pd.DataFrame:
    with sqlite3.connect(DB_PATH) as con:
        return pd.read_sql("SELECT * FROM data_dictionary", con)


def measure_columns() -> list[str]:
    d = load_dictionary()
    return d.loc[d["is_measure"] == 1, "column"].tolist()


def labels() -> dict[str, str]:
    d = load_dictionary()
    return dict(zip(d["column"], d["description"]))


def jsonable(obj):
    """Recursively convert numpy/pandas values and NaN/inf to JSON-safe Python."""
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, np.ndarray, pd.Series)):
        return [jsonable(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (float, np.floating)):
        f = float(obj)
        return None if (math.isnan(f) or math.isinf(f)) else round(f, 6)
    if obj is pd.NA or obj is pd.NaT:
        return None
    return obj


# ------------------------------------------------------------------ shared prep
def _check_measures(cols: list[str]) -> None:
    valid = set(measure_columns())
    bad = [c for c in cols if c not in valid]
    if bad:
        raise AnalysisError(f"Unknown measure column(s): {bad}. See /api/schema for valid names.")


def _scope(df: pd.DataFrame, min_discharges: int = 0) -> pd.DataFrame:
    out = df[df["in_scope"] == 1]
    if min_discharges > 0:
        out = out[out["discharges"] >= min_discharges]
    return out


def _handle_missing(df: pd.DataFrame, cols: list[str], missing: str) -> pd.DataFrame:
    if missing == "complete":
        return df.dropna(subset=cols)
    if missing == "median":
        # Hospitals with nothing reported for these columns carry no information; drop those,
        # then fill the remaining gaps with the column median.
        out = df[df[cols].notna().sum(axis=1) >= max(1, len(cols) // 2)].copy()
        out[cols] = out[cols].fillna(out[cols].median())
        return out
    raise AnalysisError("missing must be 'complete' or 'median'")


def _handle_outliers(df: pd.DataFrame, cols: list[str], outliers: str) -> pd.DataFrame:
    if outliers == "keep":
        return df
    out = df.copy()
    if outliers == "winsorize":
        for c in cols:
            lo, hi = out[c].quantile([0.01, 0.99])
            out[c] = out[c].clip(lo, hi)
        return out
    if outliers == "drop":
        keep = pd.Series(True, index=out.index)
        for c in cols:
            q1, q3 = out[c].quantile([0.25, 0.75])
            keep &= out[c].isna() | out[c].between(q1 - 3 * (q3 - q1), q3 + 3 * (q3 - q1))
        return out[keep]
    raise AnalysisError("outliers must be 'keep', 'winsorize' or 'drop'")


# ------------------------------------------------------------------ descriptive
def summary(df: pd.DataFrame, group_by: str | None = None) -> dict:
    s = _scope(df)
    cols = measure_columns() + ["overall_rating"]
    lab = labels()

    def describe(frame: pd.DataFrame) -> list[dict]:
        rows = []
        for c in cols:
            v = frame[c].dropna()
            rows.append({
                "column": c, "label": lab[c], "n": int(len(v)),
                "missing_pct": float(100 * (1 - len(v) / max(len(frame), 1))),
                "mean": v.mean(), "sd": v.std(), "min": v.min(), "p25": v.quantile(.25),
                "median": v.median(), "p75": v.quantile(.75), "max": v.max(),
            })
        return rows

    out = {
        "n_hospitals_total": int(len(df)), "n_in_scope": int(len(s)),
        "counts": {g: s[g].fillna("Not available").value_counts().to_dict()
                   for g in ["hospital_type", "ownership", "region", "ed_volume"]},
        "rating_counts": s["overall_rating"].dropna().astype(int).value_counts().sort_index().to_dict(),
        "rating_missing": int(s["overall_rating"].isna().sum()),
        "by_state": (s.groupby("state").agg(n=("facility_id", "size"), mean_rating=("overall_rating", "mean"),
                                           mean_readm=("readm_hosp_wide", "mean"), mean_ed_minutes=("ed_minutes", "mean"),
                                           mean_px_recommend=("px_recommend", "mean"),
                                           n_rating=("overall_rating", "count"),
                                           n_readm=("readm_hosp_wide", "count"),
                                           n_ed_minutes=("ed_minutes", "count"),
                                           n_px_recommend=("px_recommend", "count"))
                     .reset_index().to_dict("records")),
        "measures": describe(s),
    }
    if group_by:
        if group_by not in GROUP_COLUMNS:
            raise AnalysisError(f"group_by must be one of {GROUP_COLUMNS}")
        out["group_by"] = group_by
        out["groups"] = {str(k): describe(g) for k, g in s.groupby(group_by)}
    return jsonable(out)


def correlations(df: pd.DataFrame, method: str = "spearman") -> dict:
    if method not in ("spearman", "pearson"):
        raise AnalysisError("method must be 'spearman' or 'pearson'")
    cols = measure_columns() + ["overall_rating"]
    s = _scope(df)[cols]
    corr = s.corr(method=method, min_periods=30)
    n = s.notna().astype(int)
    return jsonable({
        "method": method, "columns": cols, "labels": [labels()[c] for c in cols],
        "matrix": corr.values.tolist(), "pairwise_n": (n.T @ n).values.tolist(),
        "note": "Pairwise deletion: each cell uses the hospitals that report both measures, so n differs by cell.",
    })


# ------------------------------------------------------------------ 1. clustering
def _cluster_matrix(df, features, missing, min_discharges):
    _check_measures(features)
    if len(features) < 2 or len(set(features)) != len(features):
        raise AnalysisError("Choose at least two features without duplicates.")
    s = _scope(df, min_discharges)
    used = _handle_missing(s, features, missing)
    if len(used) < 50:
        raise AnalysisError(f"Only {len(used)} hospitals have these features; too few to cluster.")
    z = StandardScaler().fit_transform(used[features].to_numpy(float))
    return s, used, z


def clusters(df: pd.DataFrame, k: int = 4, features: list[str] | None = None, missing: str = "complete",
             seed: int = 0, min_discharges: int = 0) -> dict:
    """k-means on z-scored measures. Star rating is deliberately NOT a feature, so
    its distribution across clusters is an independent check on the clusters."""
    if features is None:
        features = DEFAULT_CLUSTER_FEATURES
    if not 2 <= k <= 10:
        raise AnalysisError("k must be between 2 and 10.")
    s, used, z = _cluster_matrix(df, features, missing, min_discharges)

    km = KMeans(n_clusters=k, n_init=10, random_state=seed).fit(z)
    # Relabel clusters by size (largest = 0) so labels are stable across seeds.
    order = np.argsort(-np.bincount(km.labels_, minlength=k))
    remap = {old: new for new, old in enumerate(order)}
    lab = np.array([remap[x] for x in km.labels_])
    centers = km.cluster_centers_[order]

    pca = PCA(n_components=2, random_state=0).fit(z)
    xy = pca.transform(z)
    sil = silhouette_score(z, lab, sample_size=min(2000, len(z)), random_state=0)

    used = used.assign(cluster=lab, pc1=xy[:, 0], pc2=xy[:, 1])
    names = labels()
    profile = []
    for c in range(k):
        g = used[used["cluster"] == c]
        profile.append({
            "cluster": c, "n": int(len(g)),
            "centroid_z": dict(zip(features, centers[c])),
            "raw_means": {f: g[f].mean() for f in features},
            "mean_overall_rating": g["overall_rating"].mean(),
            "rating_n": int(g["overall_rating"].notna().sum()),
            "median_discharges": g["discharges"].median(),
            "ownership_share": g["ownership"].value_counts(normalize=True).round(3).to_dict(),
            "type_share": g["hospital_type"].value_counts(normalize=True).round(3).to_dict(),
            "region_share": g["region"].value_counts(normalize=True).round(3).to_dict(),
        })

    rated = used.dropna(subset=["overall_rating"])
    kw = stats.kruskal(*[g["overall_rating"].to_numpy() for _, g in rated.groupby("cluster")]) if rated["cluster"].nunique() > 1 else None

    return jsonable({
        "analysis": "clusters",
        "params": {"k": k, "features": features, "missing": missing, "seed": seed, "min_discharges": min_discharges},
        "n_in_scope": int(len(s)), "n_used": int(len(used)), "n_dropped": int(len(s) - len(used)),
        "feature_labels": {f: names[f] for f in features},
        "pca": {"explained_variance": pca.explained_variance_ratio_.tolist(),
                "loadings": {f: pca.components_[:, i].tolist() for i, f in enumerate(features)}},
        "clusters": profile,
        "points": used[["facility_id", "name", "state", "cluster", "pc1", "pc2", "overall_rating"]].round(3).to_dict("records"),
        "validation": {
            "silhouette": sil,
            "silhouette_reading": "0.5+ strong structure, 0.25-0.5 weak, below 0.25 clusters overlap heavily",
            "inertia": km.inertia_,
            "external_check": {
                "what": "Star rating was not used to form clusters. If clusters are meaningful, mean star rating should differ between them.",
                "kruskal_wallis_p": kw.pvalue if kw else None,
                "rating_range_across_clusters": (max(p["mean_overall_rating"] for p in profile if p["rating_n"])
                                                 - min(p["mean_overall_rating"] for p in profile if p["rating_n"]))
                if any(p["rating_n"] for p in profile) else None,
            },
        },
        "notes": [
            "Features are z-scored first; otherwise ED minutes (range ~350) would dominate percentages (range ~10).",
            "The 2-D scatter is a PCA projection for display only. Clustering was done in the full feature space, "
            "so clusters that look overlapping in 2-D may be separated along other dimensions.",
        ],
    })


def cluster_validation(df: pd.DataFrame, k_min: int = 2, k_max: int = 8, features: list[str] | None = None,
                       missing: str = "complete", n_seeds: int = 6, min_discharges: int = 0) -> dict:
    """For each k: silhouette, inertia, and agreement (adjusted Rand index) between
    runs started from different random seeds. Stable k -> ARI near 1."""
    if features is None:
        features = DEFAULT_CLUSTER_FEATURES
    if not (2 <= k_min <= k_max <= 10):
        raise AnalysisError("Require 2 <= k_min <= k_max <= 10.")
    if not 2 <= n_seeds <= 12:
        raise AnalysisError("n_seeds must be between 2 and 12.")
    _, used, z = _cluster_matrix(df, features, missing, min_discharges)
    rows = []
    for k in range(k_min, k_max + 1):
        # n_init=1 on purpose: we want to see raw seed-to-seed variation.
        runs = [KMeans(n_clusters=k, n_init=1, random_state=s).fit(z) for s in range(n_seeds)]
        aris = [adjusted_rand_score(a.labels_, b.labels_) for a, b in combinations(runs, 2)]
        best = min(runs, key=lambda r: r.inertia_)
        rows.append({
            "k": k,
            "silhouette": silhouette_score(z, best.labels_, sample_size=min(2000, len(z)), random_state=0),
            "inertia": best.inertia_,
            "stability_ari_mean": float(np.mean(aris)), "stability_ari_min": float(np.min(aris)),
            "smallest_cluster": int(np.bincount(best.labels_).min()),
        })
    best_k = max(rows, key=lambda r: r["silhouette"])["k"]
    return jsonable({
        "analysis": "cluster_validation",
        "params": {"k_min": k_min, "k_max": k_max, "features": features, "missing": missing, "n_seeds": n_seeds,
                   "min_discharges": min_discharges},
        "n_used": int(len(used)), "by_k": rows, "best_k_by_silhouette": best_k,
        "notes": ["Adjusted Rand index compares cluster assignments from different random starts: 1 = identical, 0 = chance.",
                  "Silhouette picks the k with the cleanest separation, which is not necessarily the most useful k."],
    })


# ------------------------------------------------------------------ 2. prediction
def _family(col: str) -> str:
    return col.split("_")[0]


def predict(df: pd.DataFrame, target: str = "readm_hosp_wide", model: str = "ridge", alpha: float = 10.0,
            folds: int = 5, missing: str = "median", include_structure: bool = True, seed: int = 0) -> dict:
    """Can other publicly reported measures predict `target`? K-fold cross-validated,
    compared with a predict-the-mean baseline."""
    _check_measures([target])
    if model not in ("ridge", "forest"):
        raise AnalysisError("model must be 'ridge' or 'forest'")
    if not 2 <= folds <= 10:
        raise AnalysisError("folds must be between 2 and 10.")
    if not 0 < alpha <= 10000:
        raise AnalysisError("alpha must be in (0, 10000].")

    # Leakage guard 1: drop every measure from the target's own family
    # (e.g. heart-failure readmissions are literally part of hospital-wide readmissions).
    # Leakage guard 2: the star rating is never a feature - CMS computes it FROM these measures.
    excluded = [c for c in measure_columns() if _family(c) == _family(target)]
    num = [c for c in measure_columns() if c not in excluded]

    s = _scope(df).dropna(subset=[target])
    if missing == "complete":
        s = s.dropna(subset=num)
    elif missing != "median":
        raise AnalysisError("missing must be 'complete' or 'median'")
    if len(s) < 100:
        raise AnalysisError(f"Only {len(s)} usable hospitals; too few for cross-validation.")

    X = s[num].copy()
    feature_group = {c: "measure" for c in num}
    if include_structure:
        X["log_discharges"] = np.log10(s["discharges"].clip(lower=1))
        X["emergency_services"] = s["emergency_services"]
        feature_group.update({"log_discharges": "structure", "emergency_services": "structure"})
        for col in ("ownership", "region", "hospital_type"):
            d = pd.get_dummies(s[col], prefix=col, dtype=float)
            d = d.loc[:, d.sum() >= 20]  # ignore categories with <20 hospitals
            X = pd.concat([X, d], axis=1)
            feature_group.update({c: "structure" for c in d.columns})
    y = s[target].to_numpy(float)
    names = list(X.columns)
    Xv = X.to_numpy(float)

    def make():
        # Imputer and scaler live inside the pipeline, so they are re-fit on each
        # training fold only. Test-fold values never influence the medians/scales.
        est = Ridge(alpha=alpha) if model == "ridge" else RandomForestRegressor(
            n_estimators=80, min_samples_leaf=5, max_features=0.4, n_jobs=2, random_state=seed)
        return make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), est)

    oof = np.full(len(y), np.nan)
    base = np.full(len(y), np.nan)
    fold_r2, fold_base = [], []
    for tr, te in KFold(folds, shuffle=True, random_state=seed).split(Xv):
        m = make().fit(Xv[tr], y[tr])
        oof[te] = m.predict(Xv[te])
        base[te] = DummyRegressor(strategy="mean").fit(Xv[tr], y[tr]).predict(Xv[te])
        fold_r2.append(r2_score(y[te], oof[te]))
        fold_base.append(r2_score(y[te], base[te]))

    final = make().fit(Xv, y)
    est = final[-1]
    if model == "ridge":
        imp = est.coef_  # per 1 SD of the feature, in target units
        imp_kind = "standardised coefficient (change in target per +1 SD of feature)"
    else:
        imp = est.feature_importances_
        imp_kind = "impurity importance (share of variance reduction; unsigned)"
    lab = labels()
    importance = sorted(
        [{"feature": n, "label": lab.get(n, n.replace("_", " ")), "group": feature_group[n], "value": float(v)}
         for n, v in zip(names, imp)], key=lambda r: -abs(r["value"]))

    resid = y - oof
    return jsonable({
        "analysis": "predict",
        "params": {"target": target, "model": model, "alpha": alpha if model == "ridge" else None, "folds": folds,
                   "missing": missing, "include_structure": include_structure, "seed": seed},
        "target_label": lab[target], "n_used": int(len(y)), "n_features": len(names),
        "excluded_for_leakage": excluded + ["overall_rating"],
        "metrics": {
            "r2_cv": r2_score(y, oof), "mae_cv": mean_absolute_error(y, oof),
            "rmse_cv": float(np.sqrt(np.mean(resid ** 2))),
            "baseline_r2_cv": r2_score(y, base), "baseline_mae_cv": mean_absolute_error(y, base),
            "fold_r2": fold_r2, "fold_r2_sd": float(np.std(fold_r2)),
            "target_sd": float(np.std(y)),
        },
        "importance_kind": imp_kind, "importance": importance[:20],
        "points": [{"facility_id": f, "name": n, "state": st, "actual": a, "predicted": p,
                    "residual": a - p}
                   for f, n, st, a, p in zip(s["facility_id"], s["name"], s["state"], y, np.round(oof, 3))],
        "validation": {
            "method": f"{folds}-fold cross-validation, shuffled, seed {seed}. Every plotted prediction is out-of-fold: "
                      "the model that produced it never saw that hospital.",
            "baseline": "Predict the training-fold mean for every hospital (R2 ~ 0 by construction).",
            "leakage_guards": ["Same-family measures removed from features", "Star rating never used as a feature",
                               "Imputation and scaling fitted inside each training fold"],
            "residual_vs_size_spearman": stats.spearmanr(np.abs(resid), s["discharges"], nan_policy="omit").statistic,
        },
        "notes": [
            "Coefficients describe association, not causation: these are observational, hospital-level data.",
            "CMS risk-adjusts and shrinks rates toward the national mean, which compresses the target's variance "
            "and caps the R2 any model can reach.",
        ],
    })


# ------------------------------------------------------------------ 3. group comparison
def compare(df: pd.DataFrame, measure: str = "readm_hosp_wide", group_by: str = "ownership", confidence: float = 0.95,
            n_boot: int = 1000, min_group_n: int = 20, seed: int = 0) -> dict:
    """Group means with percentile-bootstrap confidence intervals, plus a
    Kruskal-Wallis test and effect size."""
    if measure != "overall_rating":
        _check_measures([measure])
    if group_by not in GROUP_COLUMNS or group_by == measure:
        raise AnalysisError(f"group_by must be one of {[g for g in GROUP_COLUMNS if g != measure]}")
    if not 0.5 <= confidence <= 0.999:
        raise AnalysisError("confidence must be between 0.5 and 0.999.")
    if not 100 <= n_boot <= 5000:
        raise AnalysisError("n_boot must be between 100 and 5000.")

    s = _scope(df).dropna(subset=[measure, group_by])
    rng = np.random.default_rng(seed)
    a = (1 - confidence) / 2
    groups, arrays, skipped = [], [], []
    for name, g in s.groupby(group_by):
        v = g[measure].to_numpy(float)
        if len(v) < min_group_n:
            skipped.append({"group": str(name), "n": int(len(v))})
            continue
        boots = v[rng.integers(0, len(v), size=(n_boot, len(v)))].mean(axis=1)
        groups.append({
            "group": str(int(name)) if isinstance(name, float) and name.is_integer() else str(name),
            "n": int(len(v)), "mean": v.mean(), "sd": v.std(ddof=1),
            "ci_low": np.quantile(boots, a), "ci_high": np.quantile(boots, 1 - a),
            "p10": np.quantile(v, .10), "p25": np.quantile(v, .25), "median": np.median(v),
            "p75": np.quantile(v, .75), "p90": np.quantile(v, .90),
        })
        arrays.append(v)
    if len(groups) < 2:
        raise AnalysisError("Fewer than two groups have enough hospitals to compare.")
    groups.sort(key=lambda r: r["mean"])

    kw = stats.kruskal(*arrays)
    n_tot = sum(len(v) for v in arrays)
    eps2 = (kw.statistic - len(arrays) + 1) / (n_tot - len(arrays))
    d = load_dictionary().set_index("column")
    return jsonable({
        "analysis": "compare",
        "params": {"measure": measure, "group_by": group_by, "confidence": confidence, "n_boot": n_boot,
                   "min_group_n": min_group_n, "seed": seed},
        "measure_label": d.loc[measure, "description"], "unit": d.loc[measure, "unit"],
        "better_direction": d.loc[measure, "better_direction"],
        "n_used": n_tot, "overall_mean": float(np.concatenate(arrays).mean()),
        "groups": groups, "skipped_small_groups": skipped,
        "test": {"name": "Kruskal-Wallis", "statistic": kw.statistic, "p_value": kw.pvalue,
                 "epsilon_squared": max(eps2, 0.0),
                 "effect_reading": "epsilon-squared: <0.01 negligible, 0.01-0.08 small, 0.08-0.26 medium, >0.26 large"},
        "validation": {
            "ci_method": f"Percentile bootstrap, {n_boot} resamples of hospitals within each group.",
            "sanity_check": "Group sizes sum to n_used; the size-weighted mean of group means equals overall_mean.",
            "weighted_mean_of_groups": sum(g["mean"] * g["n"] for g in groups) / n_tot,
        },
        "notes": [
            "Each hospital counts once regardless of size, so this compares the average hospital, not the average patient.",
            "With thousands of hospitals almost any difference is 'statistically significant'. Read the effect size "
            "and the actual gap between groups, not the p-value.",
            "Groups differ in size, location and case mix; a gap between groups is not evidence that the grouping causes it.",
        ],
    })


# ------------------------------------------------------------------ 4. sensitivity
def sensitivity(df: pd.DataFrame, x: str = "px_recommend", y: str = "readm_hosp_wide") -> dict:
    """Re-estimate one headline association under every combination of three
    cleaning choices (3 x 3 x 3 = 27 scenarios) to see whether the conclusion
    depends on choices we made."""
    _check_measures([x, y])
    if x == y:
        raise AnalysisError("x and y must be different measures.")
    all_measures = measure_columns()
    base = _scope(df)
    scenarios = []
    for missing in ("pairwise", "full_profile", "median_impute"):
        for outliers in ("keep", "winsorize", "drop"):
            for min_dis in (0, 300, 1000):
                s = base if min_dis == 0 else base[base["discharges"] >= min_dis]
                if missing == "pairwise":            # hospitals reporting both x and y
                    s = s.dropna(subset=[x, y])
                elif missing == "full_profile":      # hospitals reporting all 23 measures
                    s = s.dropna(subset=all_measures)
                else:                                # fill gaps with the median
                    s = s[s[[x, y]].notna().any(axis=1)].copy()
                    s[[x, y]] = s[[x, y]].fillna(s[[x, y]].median())
                s = _handle_outliers(s, [x, y], outliers)
                n = len(s)
                if n < 30:
                    continue
                r = stats.pearsonr(s[x], s[y]).statistic
                rho = stats.spearmanr(s[x], s[y]).statistic
                zr, se = np.arctanh(r), 1 / math.sqrt(n - 3)   # Fisher z interval
                slope = np.polyfit(s[x], s[y], 1)[0]
                scenarios.append({
                    "missing": missing, "outliers": outliers, "min_discharges": min_dis, "n": int(n),
                    "pearson_r": r, "ci_low": math.tanh(zr - 1.96 * se), "ci_high": math.tanh(zr + 1.96 * se),
                    "spearman_rho": rho, "slope": slope,
                    "is_default": missing == "pairwise" and outliers == "keep" and min_dis == 0,
                })
    rs = np.array([sc["pearson_r"] for sc in scenarios])
    default = next(sc for sc in scenarios if sc["is_default"])

    def spread(key):
        out = {}
        for level in dict.fromkeys(sc[key] for sc in scenarios):
            out[str(level)] = float(np.mean([sc["pearson_r"] for sc in scenarios if sc[key] == level]))
        return out

    by_choice = {k: spread(k) for k in ("missing", "outliers", "min_discharges")}
    lab = labels()
    return jsonable({
        "analysis": "sensitivity", "params": {"x": x, "y": y},
        "x_label": lab[x], "y_label": lab[y],
        "default": default, "scenarios": scenarios,
        "summary": {
            "n_scenarios": len(scenarios), "r_min": rs.min(), "r_max": rs.max(), "r_range": rs.max() - rs.min(),
            "sign_consistent": bool((rs > 0).all() or (rs < 0).all()),
            "all_cis_exclude_zero": bool(all(sc["ci_low"] > 0 or sc["ci_high"] < 0 for sc in scenarios)),
            "mean_r_by_choice": by_choice,
            "most_influential_choice": max(by_choice, key=lambda k: max(by_choice[k].values()) - min(by_choice[k].values())),
        },
        "notes": [
            "pairwise = hospitals reporting both measures; full_profile = hospitals reporting all 23 measures "
            "(larger, urban-leaning); median_impute = missing values replaced by the median.",
            "Median imputation pulls correlations toward zero because imputed hospitals all sit at the same point. "
            "It is included to show that cost, not because it is recommended here.",
            "Intervals use the Fisher z approximation and treat hospitals as independent.",
        ],
    })


# ------------------------------------------------------------------ 5. ownership
OWNERSHIP_MEASURES = [
    "readm_hosp_wide", "readm_hf", "readm_pn", "mort_hosp_wide", "psi_90", "ed_minutes", "left_unseen_pct",
    "staff_flu_vax_pct", "sepsis_care_pct", "px_recommend", "px_discharge_info", "px_nurse_comm",
    "overall_rating", "hrrp_penalty_pct",
]
OWNERSHIP_GROUPS = {
    "proprietary": ("Proprietary (investor-owned)", ["Proprietary"]),
    "physician": ("Physician-owned", ["Physician"]),
    "all_for_profit": ("All for-profit", ["Proprietary", "Physician"]),
}
# Nested adjustment ladder. Each step adds controls; step 4 repeats step 3 on the
# smaller sample that has income data, so step 4 -> 5 isolates the effect of income.
OWNERSHIP_SPECS = [
    ("raw", "No adjustment", "1", False),
    ("structure", "+ size, hospital type, ED volume", "logd + cah + C(edv)", False),
    ("state", "+ state", "logd + cah + C(edv) + C(state)", False),
    ("state_income_sample", "Same, hospitals with income data", "logd + C(edv) + C(state)", True),
    ("income", "+ low-income patient share", "logd + C(edv) + C(state) + dual_pct", True),
]


def _ownership_frame(df: pd.DataFrame, comparison: str) -> pd.DataFrame:
    if comparison not in OWNERSHIP_GROUPS:
        raise AnalysisError(f"comparison must be one of {list(OWNERSHIP_GROUPS)}")
    fp_labels = OWNERSHIP_GROUPS[comparison][1]
    s = _scope(df)
    s = s[s["ownership_raw"].isin(fp_labels) | (s["ownership"] == "Non-profit")].copy()
    s["fp"] = s["ownership_raw"].isin(fp_labels).astype(int)
    s["logd"] = np.log10(s["discharges"].clip(lower=1))
    s["cah"] = (s["hospital_type"] == "Critical Access Hospitals").astype(int)
    s["edv"] = s["ed_volume"].fillna("none")
    return s


def _fp_gap(data: pd.DataFrame, measure: str, rhs: str, alpha: float) -> dict | None:
    x = data.dropna(subset=[measure])
    if x["fp"].sum() < 10 or (x["fp"] == 0).sum() < 10:
        return None
    # Drop controls that do not vary in this sample (e.g. no critical access hospitals
    # report the HRRP penalty), which would otherwise make the design matrix singular.
    terms = [t for t in rhs.split(" + ")
             if not (t in ("cah", "dual_pct") and x[t].nunique() < 2)
             and not (t.startswith("C(") and x[t[2:-1]].nunique() < 2)]
    rhs = " + ".join(terms) or "1"
    # Standard errors clustered by state: hospitals in one state share markets and regulation.
    r = smf.ols(f"{measure} ~ fp + {rhs}", data=x).fit(
        cov_type="cluster", cov_kwds={"groups": pd.factorize(x["state"])[0]})
    lo, hi = r.conf_int(alpha=alpha).loc["fp"]
    return {"gap": r.params["fp"], "ci_low": lo, "ci_high": hi, "p_value": r.pvalues["fp"],
            "excludes_zero": bool(lo > 0 or hi < 0),
            "n": int(r.nobs), "n_for_profit": int(x["fp"].sum())}


def ownership(df: pd.DataFrame, comparison: str = "proprietary", measure: str = "readm_hosp_wide",
              confidence: float = 0.95) -> dict:
    """Gap between for-profit and non-profit hospitals on each measure under a ladder of
    increasingly strict adjustments, plus the gap by patient-income quintile for one measure."""
    if measure not in OWNERSHIP_MEASURES:
        raise AnalysisError(f"measure must be one of {OWNERSHIP_MEASURES}")
    if not 0.5 <= confidence <= 0.999:
        raise AnalysisError("confidence must be between 0.5 and 0.999.")
    alpha = 1 - confidence
    s = _ownership_frame(df, comparison)
    sized = s.dropna(subset=["logd"])
    income = sized.dropna(subset=["dual_pct"])
    d = load_dictionary().set_index("column")

    results = []
    for m in OWNERSHIP_MEASURES:
        sd = float(s[m].std())
        direction = d.loc[m, "better_direction"]
        sign = 1 if direction == "lower" else -1
        row = {"measure": m, "label": d.loc[m, "description"], "unit": d.loc[m, "unit"],
               "better_direction": direction, "sd": sd,
               "mean_for_profit": s.loc[s["fp"] == 1, m].mean(), "mean_non_profit": s.loc[s["fp"] == 0, m].mean(),
               "specs": {}}
        for key, _, rhs, needs_income in OWNERSHIP_SPECS:
            data = income if needs_income else (s if key == "raw" else sized)
            g = _fp_gap(data, m, rhs, alpha)
            if g:
                # "worse_sd": the gap in standard deviations, signed so that positive = for-profit worse.
                ends = sorted([sign * g["ci_low"] / sd, sign * g["ci_high"] / sd])
                g.update(worse_sd=sign * g["gap"] / sd, worse_sd_low=ends[0], worse_sd_high=ends[1])
            row["specs"][key] = g
        a, b = row["specs"].get("state_income_sample"), row["specs"].get("income")
        # Only meaningful when there is a clear gap to explain (otherwise the ratio of two
        # near-zero numbers can be anything).
        row["share_of_gap_explained_by_income"] = (
            1 - b["gap"] / a["gap"]) if a and b and a["excludes_zero"] else None
        results.append(row)

    # Gap for the chosen measure within each income quintile (interaction model).
    by_income = []
    x = income.dropna(subset=[measure]).copy()
    if x["fp"].sum() >= 25:
        x["q"] = x["hrrp_peer_group"].astype(int)
        r = smf.ols(f"{measure} ~ fp * C(q) + logd + C(edv) + C(state)", data=x).fit(cov_type="HC1")
        V, z = r.cov_params(), stats.norm.ppf(1 - alpha / 2)
        q0 = x["q"].min()
        for q in sorted(x["q"].unique()):
            terms = ["fp"] + ([f"fp:C(q)[T.{q}]"] if q != q0 else [])
            terms = [t for t in terms if t in r.params.index]
            est = float(r.params[terms].sum())
            se = float(np.sqrt(V.loc[terms, terms].values.sum()))
            sub = x[x["q"] == q]
            by_income.append({"peer_group": int(q), "gap": est, "ci_low": est - z * se, "ci_high": est + z * se,
                              "n_for_profit": int(sub["fp"].sum()), "n_non_profit": int((sub["fp"] == 0).sum()),
                              "reliable": bool(sub["fp"].sum() >= 10),
                              "dual_pct_min": sub["dual_pct"].min(), "dual_pct_max": sub["dual_pct"].max()})

    def profile(g: pd.DataFrame) -> dict:
        return {"n": int(len(g)), "median_discharges": g["discharges"].median(),
                "critical_access_share": (g["hospital_type"] == "Critical Access Hospitals").mean(),
                "no_emergency_dept_share": 1 - g["emergency_services"].mean(),
                "no_star_rating_share": g["overall_rating"].isna().mean(),
                "region_share": g["region"].value_counts(normalize=True).to_dict(),
                "median_dual_pct": g["dual_pct"].median(), "dual_pct_known": int(g["dual_pct"].notna().sum()),
                "income_quintile_share": {str(int(k)): v for k, v in
                                          g["hrrp_peer_group"].value_counts(normalize=True).sort_index().items()},
                "top_states": g["state"].value_counts().head(5).to_dict()}

    return jsonable({
        "analysis": "ownership",
        "params": {"comparison": comparison, "measure": measure, "confidence": confidence},
        "comparison_label": OWNERSHIP_GROUPS[comparison][0],
        "specs": [{"key": k, "label": lab, "controls": rhs, "income_sample_only": inc}
                  for k, lab, rhs, inc in OWNERSHIP_SPECS],
        "profiles": {"for_profit": profile(s[s["fp"] == 1]), "non_profit": profile(s[s["fp"] == 0])},
        "results": results,
        "by_income_quintile": {"measure": measure, "label": d.loc[measure, "description"], "groups": by_income},
        "validation": {
            "method": "The five OLS adjustment steps use standard errors clustered by state. "
                      "The income-quintile interaction model uses HC1 heteroskedasticity-robust standard errors.",
            "ladder": "Each step adds controls. Step 4 repeats step 3 on hospitals with income data, so the change "
                      "from step 4 to step 5 is the effect of adding income alone.",
            "income_proxy": "dual_pct: share of Medicare stays by patients also on full Medicaid (CMS HRRP FY 2027 "
                            "file). Available only for inpatient-payment-system acute hospitals, so steps 4-5 exclude "
                            "critical access, VA and Maryland hospitals.",
            "cross_check": "CMS's own readmission penalty (hrrp_penalty_pct) already compares hospitals only within "
                           "their income quintile.",
        },
        "notes": [
            "Positive 'worse_sd' means the for-profit group does worse on that measure, in standard deviations.",
            "The income proxy covers Medicare patients only; it says nothing about privately insured or uninsured patients.",
            "Observational, hospital-level comparison: a gap that survives adjustment is not proof that ownership causes it.",
        ],
    })
