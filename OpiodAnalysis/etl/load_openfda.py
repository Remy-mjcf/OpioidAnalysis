"""
Load openFDA drug shortage and NDC directory records into Postgres.

Usage (from project root):
    python etl/load_openfda.py
"""
from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime

# Allow running as `python etl/load_openfda.py` from the project root.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from psycopg2.extras import Json, execute_values

from etl.db import bulk_upsert, get_connection
from etl.fetch_openfda import fetch_ndc_directory, fetch_shortages

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger(__name__)


def _parse_date(s: str | None) -> str | None:
    """MM/DD/YYYY or YYYYMMDD → YYYY-MM-DD; None if blank/unparseable."""
    if not s:
        return None
    for fmt in ("%m/%d/%Y", "%Y%m%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(s.strip(), fmt).date().isoformat()
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# NDC directory → drug_reference
# ---------------------------------------------------------------------------

def _transform_ndc(record: dict) -> tuple:
    route_list = record.get("route") or []
    return (
        record["product_ndc"],
        record.get("generic_name"),
        record.get("brand_name"),
        record.get("dosage_form"),
        route_list[0] if route_list else None,
        None,           # normalized_name — filled in during fuzzy-match step
        Json(record),
    )


def load_ndc(conn, max_records: int = 5000) -> int:
    log.info("Fetching NDC directory (max %d records)…", max_records)
    records = fetch_ndc_directory(max_records=max_records)
    log.info("  fetched %d NDC records", len(records))

    rows = [_transform_ndc(r) for r in records]
    bulk_upsert(
        conn,
        table="drug_reference",
        columns=[
            "ndc_code", "generic_name", "brand_name", "dosage_form",
            "route", "normalized_name", "source_record",
        ],
        rows=rows,
        conflict_col="ndc_code",
    )
    log.info("  upserted %d rows → drug_reference", len(rows))
    return len(rows)


# ---------------------------------------------------------------------------
# Shortage events → shortage_events
# ---------------------------------------------------------------------------

def _transform_shortage(record: dict) -> tuple:
    openfda = record.get("openfda") or {}
    brand = (openfda.get("brand_name") or [None])[0]

    # therapeutic_category is sometimes a list, sometimes a string
    tc = record.get("therapeutic_category")
    if isinstance(tc, list):
        tc = tc[0] if tc else None

    return (
        record.get("generic_name"),
        brand,
        record.get("status"),
        tc,
        _parse_date(record.get("update_date")),
        _parse_date(record.get("initial_posting_date")),
        Json(record),
    )


def load_shortages(conn, max_records: int = 2000) -> int:
    log.info("Fetching shortage records (max %d)…", max_records)
    records = fetch_shortages(max_records=max_records)
    log.info("  fetched %d shortage records", len(records))

    # Full refresh — shortage data is small and has no natural dedup key.
    with conn.cursor() as cur:
        cur.execute("TRUNCATE shortage_events RESTART IDENTITY")
    conn.commit()

    rows = [_transform_shortage(r) for r in records]
    with conn.cursor() as cur:
        execute_values(
            cur,
            """
            INSERT INTO shortage_events
                (generic_name, proprietary_name, status, therapeutic_category,
                 update_date, initial_posting_date, source_record)
            VALUES %s
            """,
            rows,
        )
    conn.commit()
    log.info("  inserted %d rows → shortage_events", len(rows))
    return len(rows)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    conn = get_connection()
    try:
        ndc_count = load_ndc(conn)
        shortage_count = load_shortages(conn)
        log.info(
            "Done.  drug_reference: %d rows  |  shortage_events: %d rows",
            ndc_count,
            shortage_count,
        )
    finally:
        conn.close()
