"""Stage 1 - Acquisition.

Downloads five hospital-level datasets from the CMS Provider Data Catalog
(the data behind Medicare "Care Compare") and records a manifest so the
download is reproducible and auditable.

How it works
------------
CMS publishes each dataset under a stable identifier (e.g. ``xubh-q36u``).
The *file URL* changes at every quarterly refresh, so we never hard-code it.
Instead we ask the catalog's metadata API for the dataset record and read the
current ``downloadURL`` from it:

    GET https://data.cms.gov/provider-data/api/1/metastore/schemas/dataset/items/{id}

Run:  python -m pipeline.acquire            (skips files already present)
      python -m pipeline.acquire --force    (re-download everything)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import io
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
MANIFEST = RAW_DIR / "manifest.json"
METASTORE = "https://data.cms.gov/provider-data/api/1/metastore/schemas/dataset/items/{id}"

# key -> CMS dataset identifier. The key becomes the local file name.
DATASETS = {
    "general": "xubh-q36u",        # Hospital General Information (one row per hospital)
    "unplanned": "632h-zaca",      # Unplanned Hospital Visits (readmissions), long format
    "complications": "ynj2-r877",  # Complications and Deaths (mortality), long format
    "hcahps": "dgck-syfz",         # Patient survey (HCAHPS), long format
    "timely": "yv7e-xc69",         # Timely and Effective Care (ED waits etc.), long format
    "footnotes": "y9us-9xdf",      # Footnote Crosswalk (code -> meaning), used to explain missingness
}

# Patient income proxy. Not in the Provider Data Catalog: CMS posts it as a zip on
# the yearly inpatient payment-rule pages. FY 2027 covers discharges July 2023 -
# June 2025, which overlaps the Care Compare readmission window (July 2022 - June 2025).
HRRP = {
    "key": "hrrp",
    "title": "FY 2027 IPPS Final Rule: Hospital Readmissions Reduction Program Supplemental Data File",
    "zip_url": "https://www.cms.gov/files/zip/fy-2027-hospital-readmissions-reduction-program-supplemental-data-file.zip",
    "landing_page": "https://www.cms.gov/medicare/payment/prospective-payment-systems/acute-inpatient-pps/archived-supplemental-data-files/fy-2027-ipps-final-rule-hospital-readmissions-reduction-program-supplemental-data-file",
    "member": "FR FY 2027 Tab.txt",   # tab-separated export of the main worksheet
}

# Note: CMS's edge firewall returned 403 for a custom User-Agent string during
# development, so we send the requests library default.
HEADERS: dict = {}


def get_with_retry(url: str, *, stream: bool = False, tries: int = 4) -> requests.Response:
    """GET with exponential backoff. Government endpoints occasionally 5xx/429."""
    last: Exception | None = None
    for attempt in range(tries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=120, stream=stream)
            if r.status_code in (429, 500, 502, 503, 504):
                raise requests.HTTPError(f"HTTP {r.status_code}")
            r.raise_for_status()
            return r
        except Exception as exc:  # noqa: BLE001 - retry on anything network-ish
            last = exc
            time.sleep(2 ** attempt)
    raise RuntimeError(f"Failed to fetch {url}: {last}")


def acquire(force: bool = False) -> dict:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}

    for key, dataset_id in DATASETS.items():
        dest = RAW_DIR / f"{key}.csv"
        if dest.exists() and key in manifest and not force:
            print(f"[skip] {key}: already downloaded ({manifest[key]['rows']} rows)")
            continue

        meta = get_with_retry(METASTORE.format(id=dataset_id)).json()
        url = meta["distribution"][0]["downloadURL"]
        print(f"[get ] {key}: {url}")

        sha = hashlib.sha256()
        with get_with_retry(url, stream=True) as r, open(dest, "wb") as fh:
            for chunk in r.iter_content(chunk_size=1 << 16):
                fh.write(chunk)
                sha.update(chunk)

        with open(dest, "rb") as fh:
            rows = sum(1 for _ in fh) - 1  # minus header

        manifest[key] = {
            "dataset_id": dataset_id,
            "title": meta.get("title"),
            "source_modified": meta.get("modified"),
            "source_released": meta.get("released"),
            "download_url": url,
            "landing_page": f"https://data.cms.gov/provider-data/dataset/{dataset_id}",
            "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "bytes": dest.stat().st_size,
            "rows": rows,
            "sha256": sha.hexdigest(),
        }
        MANIFEST.write_text(json.dumps(manifest, indent=2))

    acquire_hrrp(manifest, force)
    return manifest


def acquire_hrrp(manifest: dict, force: bool = False) -> None:
    """Download the HRRP supplemental zip and keep its main worksheet, unchanged, as hrrp.tsv."""
    dest = RAW_DIR / f"{HRRP['key']}.tsv"
    if dest.exists() and HRRP["key"] in manifest and not force:
        print(f"[skip] {HRRP['key']}: already downloaded ({manifest[HRRP['key']]['rows']} rows)")
        return
    print(f"[get ] {HRRP['key']}: {HRRP['zip_url']}")
    blob = get_with_retry(HRRP["zip_url"]).content
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        name = next(n for n in z.namelist() if n.endswith(HRRP["member"]) and "Case Info" not in n)
        data = z.read(name)
        member_date = "%04d-%02d-%02d" % z.getinfo(name).date_time[:3]
    dest.write_bytes(data)
    manifest[HRRP["key"]] = {
        "dataset_id": "HRRP-FY2027-supplemental",
        "title": HRRP["title"],
        "source_modified": member_date,
        "source_released": None,
        "download_url": HRRP["zip_url"],
        "landing_page": HRRP["landing_page"],
        "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "bytes": len(data),
        "rows": data.count(b"\n") - 2,  # minus title line and header line
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    MANIFEST.write_text(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--force", action="store_true", help="re-download even if files exist")
    args = ap.parse_args()
    m = acquire(force=args.force)
    print(json.dumps({k: {"rows": v["rows"], "modified": v["source_modified"]} for k, v in m.items()}, indent=2))
