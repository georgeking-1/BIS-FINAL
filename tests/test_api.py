"""Run with:  python -m pytest -q   (needs data/hospitals.sqlite; build it with the pipeline first)."""
import csv
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
RAW = Path(__file__).resolve().parents[1] / "data" / "raw"


def get(path, **params):
    r = client.get(path, params=params)
    assert r.status_code == 200, r.text
    return r.json()


# ---- validation against known totals in the raw files -------------------------
def test_hospital_count_matches_raw_file():
    manifest = json.loads((RAW / "manifest.json").read_text())
    assert get("/api/hospitals", in_scope=False, limit=1)["total"] == manifest["general"]["rows"]


def test_star_rating_counts_match_raw_file():
    with open(RAW / "general.csv", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    for stars in (1, 5):
        raw_n = sum(r["Hospital overall rating"] == str(stars) for r in rows)
        api_n = sum(h["overall_rating"] == stars for h in _all_hospitals())
        assert raw_n == api_n


def _all_hospitals():
    out, offset = [], 0
    while offset is not None:
        page = get("/api/hospitals", in_scope=False, columns="facility_id,overall_rating", limit=1000, offset=offset)
        out += page["data"]
        offset = page["next_offset"]
    return out


def test_facility_ids_keep_leading_zero():
    h = get("/api/hospitals/010001")
    assert h["hospital"]["state"] == "AL" and len(h["measures"]) > 100


# ---- data endpoints -----------------------------------------------------------
def test_schema_documents_every_column():
    cols = {c["column"] for c in get("/api/schema")["columns"]}
    assert set(get("/api/hospitals", limit=1)["data"][0]) == cols


def test_state_map_reporting_counts_and_means():
    summary = get("/api/summary")
    states = summary["by_state"]
    assert sum(s["n"] for s in states) == summary["n_in_scope"]
    measures = {m["column"]: m for m in summary["measures"]}
    for key, column in [("rating", "overall_rating"), ("readm", "readm_hosp_wide"),
                        ("ed_minutes", "ed_minutes"), ("px_recommend", "px_recommend")]:
        count = 0
        total = 0
        for state in states:
            n = state[f"n_{key}"]
            mean = state[f"mean_{key}"]
            assert 0 <= n <= state["n"]
            assert (mean is None) == (n == 0)
            if n:
                total += n * mean
                count += n
        assert count == measures[column]["n"]
        assert total / count == pytest.approx(measures[column]["mean"], abs=1e-6)


def test_pagination_and_filter():
    p = get("/api/hospitals", state="ma", limit=5)
    assert p["returned"] == 5 and all(r["state"] == "MA" for r in p["data"]) and p["next_offset"] == 5


def test_name_search_uses_literal_substrings():
    with open(RAW / "general.csv", encoding="utf-8-sig") as fh:
        names = [row["Facility Name"].lower() for row in csv.DictReader(fh)]
    for query in ("HoSpItAl", "%", "_"):
        result = get("/api/hospitals", q=query, in_scope=False, limit=1)
        assert result["total"] == sum(query.lower() in name for name in names)


def test_csv_format():
    r = client.get("/api/hospitals", params={"format": "csv", "limit": 3, "columns": "facility_id,state"})
    assert r.headers["content-type"].startswith("text/csv") and r.text.splitlines()[0] == "facility_id,state"


# ---- analyses -----------------------------------------------------------------
def test_clusters_partition_all_used_hospitals():
    r = get("/api/analysis/clusters", k=4)
    assert len(r["clusters"]) == 4
    assert sum(c["n"] for c in r["clusters"]) == r["n_used"] == len(r["points"])
    assert r["n_used"] + r["n_dropped"] == r["n_in_scope"]


def test_clusters_deterministic_for_fixed_seed():
    a, b = get("/api/analysis/clusters", k=3, seed=1), get("/api/analysis/clusters", k=3, seed=1)
    assert [c["n"] for c in a["clusters"]] == [c["n"] for c in b["clusters"]]


@pytest.mark.parametrize("endpoint", ["clusters", "clusters/validation"])
@pytest.mark.parametrize("features", ["", " , ", "ed_minutes", "ed_minutes,ed_minutes",
                                      "ed_minutes,px_recommend,ed_minutes"])
def test_invalid_cluster_feature_lists(endpoint, features):
    response = client.get(f"/api/analysis/{endpoint}", params={"features": features, "missing": "median"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_parameter"


def test_predict_beats_baseline_and_excludes_leaky_features():
    r = get("/api/analysis/predict", target="readm_hosp_wide")
    assert r["metrics"]["r2_cv"] > r["metrics"]["baseline_r2_cv"] + 0.1
    assert abs(r["metrics"]["baseline_r2_cv"]) < 0.01          # mean baseline must score ~0
    used = {i["feature"] for i in r["importance"]}
    assert not used & {"readm_hf", "readm_pn", "readm_copd", "overall_rating"}


def test_prediction_residuals_match_displayed_values_and_mae():
    r = get("/api/analysis/predict", target="readm_hosp_wide")
    points = r["points"]
    assert len(points) == r["n_used"]
    for point in points:
        assert point["residual"] == pytest.approx(point["actual"] - point["predicted"], abs=1e-6)
    # Predictions are rounded to three decimals for display. Metrics use full precision.
    mae = sum(abs(p["residual"]) for p in points) / len(points)
    assert mae == pytest.approx(r["metrics"]["mae_cv"], abs=0.000501)


def test_compare_group_sizes_and_weighted_mean():
    r = get("/api/analysis/compare", measure="ed_minutes", group_by="region", n_boot=200)
    assert sum(g["n"] for g in r["groups"]) == r["n_used"]
    assert abs(r["validation"]["weighted_mean_of_groups"] - r["overall_mean"]) < 1e-6
    assert all(g["ci_low"] <= g["mean"] <= g["ci_high"] for g in r["groups"])


def test_wider_confidence_gives_wider_interval():
    w = lambda c: (lambda g: g["ci_high"] - g["ci_low"])(get("/api/analysis/compare", confidence=c)["groups"][0])
    assert w(0.99) > w(0.80)


def test_sensitivity_has_27_scenarios_and_one_default():
    r = get("/api/analysis/sensitivity")
    assert len(r["scenarios"]) == 27 and sum(s["is_default"] for s in r["scenarios"]) == 1


# ---- error behaviour ----------------------------------------------------------
@pytest.mark.parametrize("path,params", [
    ("/api/analysis/clusters", {"k": 99}),
    ("/api/analysis/clusters", {"features": "not_a_column,ed_minutes"}),
    ("/api/analysis/predict", {"target": "overall_rating"}),
    ("/api/analysis/compare", {"confidence": 1.5}),
    ("/api/analysis/sensitivity", {"x": "ed_minutes", "y": "ed_minutes"}),
    ("/api/hospitals", {"columns": "name; DROP TABLE hospitals"}),
])
def test_invalid_parameters_return_422(path, params):
    r = client.get(path, params=params)
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_parameter"


def test_unknown_hospital_returns_404():
    assert client.get("/api/hospitals/999999").status_code == 404


# ---- ownership analysis ---------------------------------------------------------
def test_ownership_ladder_and_income_sample():
    r = get("/api/analysis/ownership")
    assert [s["key"] for s in r["specs"]] == ["raw", "structure", "state", "state_income_sample", "income"]
    readm = next(x for x in r["results"] if x["measure"] == "readm_hosp_wide")
    # income-adjusted models must use fewer hospitals than the state model (critical access etc. drop out)
    assert readm["specs"]["income"]["n"] == readm["specs"]["state_income_sample"]["n"] < readm["specs"]["state"]["n"]
    assert readm["specs"]["state"]["ci_low"] <= readm["specs"]["state"]["gap"] <= readm["specs"]["state"]["ci_high"]
    # raw gap must equal the plain difference in group means
    assert abs(readm["specs"]["raw"]["gap"] - (readm["mean_for_profit"] - readm["mean_non_profit"])) < 1e-5  # JSON rounds to 6 dp


def test_ownership_income_quintiles_cover_income_sample():
    r = get("/api/analysis/ownership", measure="readm_hosp_wide")
    groups = r["by_income_quintile"]["groups"]
    assert [g["peer_group"] for g in groups] == [1, 2, 3, 4, 5]
    readm = next(x for x in r["results"] if x["measure"] == "readm_hosp_wide")
    assert sum(g["n_for_profit"] + g["n_non_profit"] for g in groups) == readm["specs"]["income"]["n"]


@pytest.mark.parametrize("confidence", [0.80, 0.99])
def test_ownership_uses_selected_confidence(confidence):
    result = get("/api/analysis/ownership", confidence=confidence)
    for row in result["results"]:
        for spec in row["specs"].values():
            if spec:
                assert spec["excludes_zero"] == (spec["ci_low"] > 0 or spec["ci_high"] < 0)
        before = row["specs"]["state_income_sample"]
        after = row["specs"]["income"]
        should_report = bool(before and after and before["excludes_zero"])
        assert (row["share_of_gap_explained_by_income"] is not None) == should_report


@pytest.mark.parametrize("params", [{"comparison": "nonsense"}, {"measure": "name"}, {"confidence": 0.2}])
def test_ownership_invalid_parameters(params):
    r = client.get("/api/analysis/ownership", params=params)
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_parameter"
