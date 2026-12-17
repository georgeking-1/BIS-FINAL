"""Stage 4 - API (FastAPI).

Run:   uvicorn app.main:app --port 8000
Docs:  http://127.0.0.1:8000/docs   (interactive, generated from this file)
       docs/API.md                  (hand-written reference with examples)

The dashboard at "/" is plain static HTML/JS. It has no data of its own and
does no statistics: everything it shows comes from the /api/* routes below.
"""
from __future__ import annotations

import csv
import io
import sqlite3
import time
from collections import OrderedDict
from pathlib import Path
from typing import Callable, Literal, Optional

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import analysis as A

STATIC = Path(__file__).parent / "static"

app = FastAPI(
    title="Hospital Quality Explorer API",
    version="1.0.0",
    description="Cleaned CMS Care Compare hospital data and five analyses "
                "(clustering, prediction, group comparison, sensitivity, ownership). "
                "All responses are JSON unless `format=csv` is requested.",
)


# ----------------------------------------------------------------- error format
def error(status: int, code: str, message: str, details=None) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message, "details": details}})


@app.exception_handler(A.AnalysisError)
async def _analysis_error(_: Request, exc: A.AnalysisError):
    return error(422, "invalid_parameter", str(exc))


@app.exception_handler(RequestValidationError)
async def _validation_error(_: Request, exc: RequestValidationError):
    details = [{"parameter": ".".join(str(p) for p in e["loc"][1:]), "problem": e["msg"]} for e in exc.errors()]
    return error(422, "invalid_parameter", "One or more parameters are invalid.", details)


# ----------------------------------------------------------------- result cache
# Analyses are deterministic given (name, params) and the data only changes when
# the pipeline is re-run, so results are memoised in memory. LRU, 256 entries.
_CACHE: "OrderedDict[tuple, dict]" = OrderedDict()
_CACHE_MAX = 256


def run_cached(name: str, fn: Callable[..., dict], **params) -> dict:
    key = (name, tuple(sorted((k, tuple(v) if isinstance(v, list) else v) for k, v in params.items())))
    t0 = time.perf_counter()
    if key in _CACHE:
        _CACHE.move_to_end(key)
        body, cached = _CACHE[key], True
    else:
        body, cached = fn(A.load_hospitals(), **params), False
        _CACHE[key] = body
        if len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)
    return {**body, "meta": {"cached": cached, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1)}}


def split_csv(value: Optional[str]) -> Optional[list[str]]:
    return [v.strip() for v in value.split(",") if v.strip()] if value is not None else None


def query_db(sql: str, args: tuple = ()) -> list[dict]:
    with sqlite3.connect(A.DB_PATH) as con:
        con.row_factory = sqlite3.Row
        return [dict(r) for r in con.execute(sql, args).fetchall()]


# ----------------------------------------------------------------- pipeline + data
@app.get("/api/health", tags=["meta"], summary="Liveness check")
def health():
    return {"status": "ok", "hospitals": int(len(A.load_hospitals())), "cache_entries": len(_CACHE)}


@app.get("/api/pipeline", tags=["meta"], summary="Provenance: raw sources and every cleaning step")
def pipeline():
    """What was downloaded (URL, date, checksum, rows) and the full cleaning log."""
    return {
        "sources": query_db("SELECT * FROM source_manifest"),
        "cleaning_log": query_db("SELECT * FROM cleaning_log ORDER BY \"order\""),
        "tables": {t: query_db(f"SELECT COUNT(*) AS n FROM {t}")[0]["n"]
                   for t in ("hospitals", "measures_long", "measures", "data_dictionary", "footnotes")},
        "footnotes": query_db("SELECT * FROM footnotes"),
    }


@app.get("/api/schema", tags=["data"], summary="Data dictionary for the cleaned hospital table")
def schema():
    """One entry per column: type, description, unit, which direction is better,
    source measure, and percent missing among in-scope hospitals."""
    return {"table": "hospitals", "primary_key": "facility_id",
            "columns": A.jsonable(query_db("SELECT * FROM data_dictionary")),
            "group_columns": A.GROUP_COLUMNS,
            "default_cluster_features": A.DEFAULT_CLUSTER_FEATURES}


@app.get("/api/hospitals", tags=["data"], summary="Cleaned hospital records (filterable, paginated)")
def hospitals(
    state: Optional[str] = Query(None, description="Two-letter code, e.g. `MA`", min_length=2, max_length=2),
    region: Optional[str] = Query(None, description="Northeast, Midwest, South, West or Territory"),
    hospital_type: Optional[str] = Query(None, description="Exact CMS hospital type"),
    ownership: Optional[str] = Query(None, description="Ownership group, e.g. `Non-profit`"),
    min_rating: Optional[int] = Query(None, ge=1, le=5, description="Minimum overall star rating"),
    q: Optional[str] = Query(None, description="Case-insensitive substring of the hospital name"),
    in_scope: bool = Query(True, description="If true, only hospital types included in analyses"),
    columns: Optional[str] = Query(None, description="Comma-separated column names; default all"),
    sort: str = Query("facility_id", description="Column to sort by"),
    order: Literal["asc", "desc"] = "asc",
    limit: int = Query(100, ge=1, le=1000, description="Page size"),
    offset: int = Query(0, ge=0, description="Rows to skip"),
    format: Literal["json", "csv"] = "json",
):
    valid = list(A.load_hospitals().columns)
    cols = split_csv(columns) or valid
    bad = [c for c in cols + [sort] if c not in valid]
    if bad:
        raise A.AnalysisError(f"Unknown column(s): {bad}. See /api/schema.")

    where, args = [], []
    for col, val in (("state", state.upper() if state else None), ("region", region),
                     ("hospital_type", hospital_type), ("ownership", ownership)):
        if val is not None:
            where.append(f"{col} = ?")
            args.append(val)
    if min_rating is not None:
        where.append("overall_rating >= ?")
        args.append(min_rating)
    if q:
        where.append("instr(lower(name), lower(?)) > 0")
        args.append(q)
    if in_scope:
        where.append("in_scope = 1")
    clause = ("WHERE " + " AND ".join(where)) if where else ""

    # Column names are checked against a whitelist above; values are bound parameters.
    total = query_db(f"SELECT COUNT(*) AS n FROM hospitals {clause}", tuple(args))[0]["n"]
    rows = query_db(f"SELECT {', '.join(cols)} FROM hospitals {clause} ORDER BY {sort} {order.upper()} LIMIT ? OFFSET ?",
                    tuple(args) + (limit, offset))
    if format == "csv":
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
        return Response(buf.getvalue(), media_type="text/csv")
    return {"total": total, "limit": limit, "offset": offset, "returned": len(rows),
            "next_offset": offset + limit if offset + limit < total else None, "data": rows}


@app.get("/api/hospitals/{facility_id}", tags=["data"], summary="One hospital with every published measure")
def hospital(facility_id: str):
    rows = query_db("SELECT * FROM hospitals WHERE facility_id = ?", (facility_id,))
    if not rows:
        return error(404, "not_found", f"No hospital with facility_id '{facility_id}'.")
    measures = query_db(
        "SELECT l.measure_id, m.measure_name, m.source, l.score, l.score_text, l.denominator, "
        "l.compared_to_national, l.footnote, l.start_date, l.end_date "
        "FROM measures_long l JOIN measures m USING (measure_id) WHERE l.facility_id = ? ORDER BY m.source, l.measure_id",
        (facility_id,))
    return {"hospital": rows[0], "measures": measures}


@app.get("/api/summary", tags=["descriptive"], summary="Descriptive statistics (not one of the analyses)")
def summary(group_by: Optional[str] = Query(None, description=f"Optional grouping: one of {A.GROUP_COLUMNS}")):
    return run_cached("summary", A.summary, group_by=group_by)


@app.get("/api/correlations", tags=["descriptive"], summary="Correlation matrix of all measures")
def correlations(method: Literal["spearman", "pearson"] = "spearman"):
    return run_cached("correlations", A.correlations, method=method)


# ----------------------------------------------------------------- analyses
FEATURES_DOC = "Choose at least two distinct measure columns, separated by commas. Omit for the nine defaults in /api/schema."


@app.get("/api/analysis/clusters", tags=["analysis"], summary="1. K-means hospital profiles (user-chosen k)")
def clusters(
    k: int = Query(3, ge=2, le=10, description="Number of clusters"),
    features: Optional[str] = Query(None, description=FEATURES_DOC),
    missing: Literal["complete", "median"] = Query("complete", description="`complete`: only hospitals reporting every feature. `median`: fill gaps with the median"),
    seed: int = Query(0, ge=0, le=9999, description="Random seed for k-means initialisation"),
    min_discharges: int = Query(0, ge=0, description="Exclude hospitals smaller than this"),
):
    return run_cached("clusters", A.clusters, k=k, features=split_csv(features), missing=missing, seed=seed,
                      min_discharges=min_discharges)


@app.get("/api/analysis/clusters/validation", tags=["analysis"], summary="1b. Cluster quality and seed stability across k")
def cluster_validation(
    k_min: int = Query(2, ge=2, le=10), k_max: int = Query(8, ge=2, le=10),
    features: Optional[str] = Query(None, description=FEATURES_DOC),
    missing: Literal["complete", "median"] = "complete",
    n_seeds: int = Query(6, ge=2, le=12, description="Random restarts compared per k"),
    min_discharges: int = Query(0, ge=0),
):
    return run_cached("cluster_validation", A.cluster_validation, k_min=k_min, k_max=k_max,
                      features=split_csv(features), missing=missing, n_seeds=n_seeds, min_discharges=min_discharges)


@app.get("/api/analysis/predict", tags=["analysis"], summary="2. Cross-validated prediction of one measure from the others")
def predict(
    target: str = Query("readm_hosp_wide", description="Measure column to predict"),
    model: Literal["ridge", "forest"] = Query("ridge", description="Ridge regression or random forest"),
    alpha: float = Query(10.0, gt=0, le=10000, description="Ridge penalty (ignored for forest)"),
    folds: int = Query(5, ge=2, le=10, description="Number of cross-validation folds"),
    missing: Literal["complete", "median"] = Query("median", description="`median` imputes inside each training fold"),
    include_structure: bool = Query(True, description="Add size, ownership, region and type as features"),
    seed: int = Query(0, ge=0, le=9999),
):
    return run_cached("predict", A.predict, target=target, model=model, alpha=alpha, folds=folds, missing=missing,
                      include_structure=include_structure, seed=seed)


@app.get("/api/analysis/compare", tags=["analysis"], summary="3. Group comparison with bootstrap confidence intervals")
def compare(
    measure: str = Query("readm_hosp_wide", description="Measure column, or `overall_rating`"),
    group_by: str = Query("ownership", description=f"One of {A.GROUP_COLUMNS}"),
    confidence: float = Query(0.95, ge=0.5, le=0.999, description="Confidence level of the intervals"),
    n_boot: int = Query(1000, ge=100, le=5000, description="Bootstrap resamples"),
    min_group_n: int = Query(20, ge=5, le=500, description="Groups smaller than this are skipped and listed"),
    seed: int = Query(0, ge=0, le=9999),
):
    return run_cached("compare", A.compare, measure=measure, group_by=group_by, confidence=confidence, n_boot=n_boot,
                      min_group_n=min_group_n, seed=seed)


@app.get("/api/analysis/sensitivity", tags=["analysis"], summary="4. One association under 27 alternative cleaning choices")
def sensitivity(
    x: str = Query("px_recommend", description="Measure column"),
    y: str = Query("readm_hosp_wide", description="Measure column"),
):
    return run_cached("sensitivity", A.sensitivity, x=x, y=y)


@app.get("/api/analysis/ownership", tags=["analysis"],
         summary="5. For-profit vs non-profit, adjusted step by step for size, state and patient income")
def ownership(
    comparison: Literal["proprietary", "physician", "all_for_profit"] = Query(
        "proprietary", description="Which for-profit hospitals to compare with non-profits"),
    measure: str = Query("readm_hosp_wide", description=f"Measure for the by-income breakdown; one of {A.OWNERSHIP_MEASURES}"),
    confidence: float = Query(0.95, ge=0.5, le=0.999, description="Confidence level of the intervals"),
):
    return run_cached("ownership", A.ownership, comparison=comparison, measure=measure, confidence=confidence)


# ----------------------------------------------------------------- dashboard
@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
