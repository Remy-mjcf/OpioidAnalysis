"""
Fetch county-level opioid distribution data from the Washington Post ARCOS API.

The WaPo released the DEA ARCOS database (1997-2012). Their public API is
documented at: https://wpinvestigations.github.io/arcospy/

Usage (from project root):
    python etl/fetch_arcos.py                  # WV, OH, KY → data/arcos_raw/
    python etl/fetch_arcos.py --states FL TX   # override state list

If the API is unreachable, the script prints download instructions and exits 1.
The API uses the public key "WaPo" which allows ~150 req/hr without registration.

Alternatively, download the full state TSV files from:
    https://d2ty8gaf6rmowa.cloudfront.net/dea-pain-pill-database/bulk/arcos_all_washpost.tsv.gz
and run load_arcos.py against the decompressed file.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger(__name__)

WAPO_API_BASE = "https://arcos-api.washingtonpost.com/v1"
WAPO_PUBLIC_KEY = "WaPo"

# States hit hardest by the opioid crisis — a representative, manageable subset.
DEFAULT_STATES = ["WV", "OH", "KY"]

# Counties to sample per state; keeping it bounded for the portfolio demo.
# Full county lists can be fetched with the /state_data endpoint.
SAMPLE_COUNTIES: dict[str, list[str]] = {
    "WV": ["MINGO", "WAYNE", "CABELL"],
    "OH": ["SCIOTO", "LAWRENCE", "ADAMS"],
    "KY": ["PIKE", "BOYD", "BREATHITT"],
}


def _get(endpoint: str, params: dict, timeout: int = 30) -> list[dict] | None:
    """
    GET an ARCOS API endpoint. Returns the parsed JSON list, or None on
    connection failure (prints instructions for manual download).
    """
    params = {**params, "key": WAPO_PUBLIC_KEY}
    url = f"{WAPO_API_BASE}/{endpoint}"
    try:
        resp = requests.get(url, params=params, timeout=timeout)
        resp.raise_for_status()
        return resp.json()
    except requests.exceptions.ConnectionError:
        log.error(
            "Cannot reach %s.\n"
            "To download the data manually:\n"
            "  1. Visit https://www.washingtonpost.com/national/2019/07/18/"
            "how-download-use-dea-pain-pills-database/\n"
            "  2. Download a state TSV (e.g. arcos_WV_stcd.tsv.gz) and decompress it.\n"
            "  3. Run: python etl/load_arcos.py --file path/to/arcos_WV.tsv",
            url,
        )
        return None
    except requests.exceptions.HTTPError as exc:
        log.error("HTTP %s from %s: %s", exc.response.status_code, url, exc.response.text[:200])
        return None


def fetch_county_annual(state: str, county: str) -> list[dict]:
    """Annual DOSAGE_UNIT totals for a single county."""
    records = _get("combined_county_annual", {"county": county, "state": state})
    return records or []


def fetch_county_pharmacy(state: str, county: str) -> list[dict]:
    """Per-transaction pharmacy data for a county (larger; use sparingly)."""
    records = _get("pharmacy_data", {"county": county, "state": state})
    return records or []


def run(states: list[str], out_dir: str = "data/arcos_raw") -> None:
    os.makedirs(out_dir, exist_ok=True)

    # Probe the API before iterating all counties.
    probe = _get("combined_county_annual", {"county": "MINGO", "state": "WV"})
    if probe is None:
        sys.exit(1)

    log.info("API reachable. Keys in a county_annual record: %s", list(probe[0].keys()) if probe else "[]")

    all_records: list[dict] = []
    for state in states:
        counties = SAMPLE_COUNTIES.get(state, [])
        log.info("State %s: fetching %d counties", state, len(counties))
        for county in counties:
            records = fetch_county_annual(state, county)
            log.info("  %s/%s → %d annual records", state, county, len(records))
            all_records.extend(records)
            time.sleep(0.5)

    out_path = os.path.join(out_dir, "county_annual.json")
    with open(out_path, "w") as f:
        json.dump(all_records, f)
    log.info("Saved %d records → %s", len(all_records), out_path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--states", nargs="+", default=DEFAULT_STATES)
    parser.add_argument("--out-dir", default="data/arcos_raw")
    args = parser.parse_args()
    run(args.states, args.out_dir)
