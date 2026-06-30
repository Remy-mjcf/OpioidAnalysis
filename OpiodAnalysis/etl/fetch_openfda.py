"""
Fetch records from the openFDA Drug Shortages and NDC Directory endpoints.

No API key is required for moderate, non-bulk use. See open.fda.gov/apis/
for rate limit details if this script is extended to pull much larger volumes.
"""
from __future__ import annotations

import time
from typing import Optional

import requests

BASE_URL = "https://api.fda.gov/drug"
PAGE_SIZE = 100  # openFDA's max results per request


def _paginated_fetch(
    endpoint: str,
    max_records: int = 1000,
    search: Optional[str] = None,
) -> list[dict]:
    """
    Generic paginated fetcher for an openFDA endpoint.

    endpoint: e.g. "shortages.json" or "ndc.json"
    max_records: safety cap so a run never accidentally pulls an entire dataset
    search: optional openFDA search query string, e.g. 'dosage_form:"TABLET"'
    """
    records: list[dict] = []
    skip = 0

    while len(records) < max_records:
        params = {"limit": PAGE_SIZE, "skip": skip}
        if search:
            params["search"] = search

        resp = requests.get(f"{BASE_URL}/{endpoint}", params=params, timeout=30)

        if resp.status_code == 404:
            # openFDA returns 404 once a search has no more matching results
            break
        resp.raise_for_status()

        batch = resp.json().get("results", [])
        if not batch:
            break

        records.extend(batch)
        skip += PAGE_SIZE
        time.sleep(0.2)  # be polite to the API

    return records[:max_records]


def fetch_shortages(max_records: int = 2000) -> list[dict]:
    """Pull drug shortage records (current + historical)."""
    return _paginated_fetch("shortages.json", max_records=max_records)


def fetch_ndc_directory(max_records: int = 5000, search: Optional[str] = None) -> list[dict]:
    """
    Pull NDC directory records. Without a search filter this endpoint covers
    the entire directory, so pass a filter (e.g. dosage_form) while developing.
    """
    return _paginated_fetch("ndc.json", max_records=max_records, search=search)


if __name__ == "__main__":
    # Quick sanity check: confirms the API is reachable and shows real field
    # names, since openFDA's schema can shift slightly between versions.
    shortages = fetch_shortages(max_records=50)
    print(f"Fetched {len(shortages)} shortage records")
    if shortages:
        print("Sample record keys:", list(shortages[0].keys()))
