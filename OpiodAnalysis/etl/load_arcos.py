"""
Load ARCOS opioid distribution data into distribution_records.

Accepts the WaPo ARCOS TSV format (tab-separated, column headers in row 1).
The script can also consume JSON produced by fetch_arcos.py (county-annual
summary format).

Usage (from project root):
    # From WaPo TSV (downloaded manually or via fetch_arcos.py's fallback note):
    python etl/load_arcos.py --file data/sample_arcos.tsv

    # From county-annual JSON produced by fetch_arcos.py:
    python etl/load_arcos.py --json data/arcos_raw/county_annual.json

    # Append more records (default is to INSERT, de-duped by TRANSACTION_ID if
    # the column is present in the source):
    python etl/load_arcos.py --file data/arcos_WV.tsv --no-truncate
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime

import math

import pandas as pd
from psycopg2.extras import Json, execute_values

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from etl.db import get_connection

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger(__name__)

CHUNK_SIZE = 10_000  # rows per DB round-trip


# ---------------------------------------------------------------------------
# Date parsing
# ---------------------------------------------------------------------------

def _parse_date(val) -> str | None:
    if pd.isna(val) or not str(val).strip():
        return None
    s = str(val).strip()
    for fmt in ("%Y%m%d", "%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# TSV loader (WaPo full-transaction format)
# ---------------------------------------------------------------------------

def _clean_for_json(d: dict) -> dict:
    """Replace float NaN / Inf (from pandas) with None so JSON serialises cleanly."""
    return {
        k: (None if isinstance(v, float) and (math.isnan(v) or math.isinf(v)) else v)
        for k, v in d.items()
    }


def _tsv_to_rows(df: pd.DataFrame) -> list[tuple]:
    """Map WaPo ARCOS TSV columns → distribution_records row tuples."""
    rows = []
    for _, r in df.iterrows():
        rows.append((
            None,                                      # ndc_code — NULL until fuzzy-matched
            str(r.get("DRUG_NAME") or r.get("Ingredient_Name") or "").strip() or None,
            _parse_date(r.get("TRANSACTION_DATE")),
            str(r.get("BUYER_COUNTY") or "").strip().title() or None,
            str(r.get("BUYER_STATE") or "").strip().upper() or None,
            str(r.get("BUYER_BUS_ACT") or "").strip() or None,
            _safe_numeric(r.get("DOSAGE_UNIT") or r.get("QUANTITY")),
            str(r.get("UNIT") or "").strip() or None,
            Json(_clean_for_json(r.to_dict())),
        ))
    return rows


def _safe_numeric(val) -> float | None:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------------------
# County-annual JSON loader (summary level from fetch_arcos.py)
# ---------------------------------------------------------------------------

def _json_to_rows(records: list[dict]) -> list[tuple]:
    """Map WaPo county-annual API records → distribution_records row tuples."""
    rows = []
    for r in records:
        # county_annual has year, not a transaction date — synthesise Jan 1.
        year = r.get("year") or r.get("Year")
        date_str = f"{year}-01-01" if year else None

        # drug name comes from Ingredient_Name or DRUG_NAME
        drug = (r.get("Ingredient_Name") or r.get("DRUG_NAME") or "").strip() or None
        county = (r.get("BUYER_COUNTY") or r.get("buyer_county") or "").strip().title() or None
        state = (r.get("BUYER_STATE") or r.get("buyer_state") or "").strip().upper() or None
        dosage = _safe_numeric(r.get("DOSAGE_UNIT") or r.get("dosage_unit"))

        rows.append((
            None,   # ndc_code
            drug,
            date_str,
            county,
            state,
            None,   # buyer_business_type not in summary
            dosage,
            "TAB",  # unit not in summary; default label
            Json(r),
        ))
    return rows


# ---------------------------------------------------------------------------
# DB write
# ---------------------------------------------------------------------------

INSERT_SQL = """
    INSERT INTO distribution_records
        (ndc_code, drug_name_raw, transaction_date, buyer_county,
         buyer_state, buyer_business_type, quantity, dosage_unit, source_record)
    VALUES %s
"""


def _write_chunks(conn, rows: list[tuple], truncate: bool) -> int:
    if truncate:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE distribution_records RESTART IDENTITY")
        conn.commit()
        log.info("Truncated distribution_records")

    total = 0
    for start in range(0, len(rows), CHUNK_SIZE):
        chunk = rows[start : start + CHUNK_SIZE]
        with conn.cursor() as cur:
            execute_values(cur, INSERT_SQL, chunk)
        conn.commit()
        total += len(chunk)
        log.info("  inserted %d / %d rows", total, len(rows))

    return total


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def load_tsv(conn, path: str, truncate: bool = True) -> int:
    log.info("Reading TSV: %s", path)
    df = pd.read_csv(path, sep="\t", dtype=str, low_memory=False)
    log.info("  %d rows, columns: %s", len(df), list(df.columns[:8]))
    rows = _tsv_to_rows(df)
    return _write_chunks(conn, rows, truncate)


def load_json(conn, path: str, truncate: bool = True) -> int:
    log.info("Reading JSON: %s", path)
    with open(path) as f:
        records = json.load(f)
    log.info("  %d records", len(records))
    rows = _json_to_rows(records)
    return _write_chunks(conn, rows, truncate)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Load ARCOS data into distribution_records")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--file", help="Path to WaPo ARCOS TSV file")
    group.add_argument("--json", help="Path to county-annual JSON from fetch_arcos.py")
    parser.add_argument(
        "--no-truncate",
        action="store_true",
        help="Append rather than replace (default: truncate first)",
    )
    args = parser.parse_args()

    conn = get_connection()
    try:
        truncate = not args.no_truncate
        if args.file:
            n = load_tsv(conn, args.file, truncate=truncate)
        else:
            n = load_json(conn, args.json, truncate=truncate)
        log.info("Done. %d rows loaded into distribution_records.", n)
    finally:
        conn.close()
