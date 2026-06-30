"""
Fuzzy-match ARCOS drug names against drug_reference and backfill
distribution_records.ndc_code.

Strategy
--------
1. Load the candidate set: every (ndc_code, generic_name, brand_name) from
   drug_reference.  Build one normalised string per row that concatenates
   generic_name + brand_name so a single match covers both aliases.
2. For each distinct drug_name_raw in distribution_records, run
   rapidfuzz.process.extractOne against the candidate strings.
3. If the best score >= SCORE_THRESHOLD, write that ndc_code back to every
   matching row in distribution_records.
4. Also update drug_reference.normalized_name to the winning drug_name_raw
   (lower-cased) when it is more specific than what is already stored.

Usage (from project root):
    python etl/harmonize.py                    # default threshold = 80
    python etl/harmonize.py --threshold 75     # more lenient
    python etl/harmonize.py --dry-run          # print matches, no DB writes
"""
from __future__ import annotations

import argparse
import logging
import os
import re
import sys

from rapidfuzz import fuzz
from rapidfuzz import process as fuzz_process

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from etl.db import get_connection

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger(__name__)

SCORE_THRESHOLD = 80  # out of 100; matches below this are left as NULL


# ---------------------------------------------------------------------------
# Text normalisation
# ---------------------------------------------------------------------------

_STRIP_PUNCT = re.compile(r"[^a-z0-9 ]+")
_MULTI_SPACE = re.compile(r"\s+")

# Abbreviation expansions — applied before salt stripping.
_ABBREV = {
    r"\bhcl\b": "hydrochloride",
    r"\bhbr\b": "hydrobromide",
    r"\bsulf\b": "sulfate",
    r"\bna\b": "sodium",
    r"\bk\b": "potassium",
}

# Salt / form words that don't distinguish the active ingredient — strip these
# so "OXYCODONE HYDROCHLORIDE" and "OXYCODONE HCL" both become "oxycodone",
# and can't spuriously match "TRAZODONE HYDROCHLORIDE".
_SALTS = re.compile(
    r"\b(hydrochloride|hydrobromide|sulfate|sodium|potassium|acetate|fumarate"
    r"|maleate|tartrate|citrate|phosphate|mesylate|tosylate|monohydrate"
    r"|dihydrate|anhydrous)\b"
)

# Dose / form noise — strip numbers + units and dosage form words.
_DOSE_NOISE = re.compile(
    r"\d+(\.\d+)?\s*(mg|mcg|ml|g|iu|meq|mmol)\b"
    r"|(\btablets?\b|\bcapsules?\b|\binjection\b|\bsolution\b|\bsuspension\b"
    r"|\bextended.release\b|\bimmediate.release\b|\bcontrolled.release\b)"
)


def normalise(s: str | None) -> str:
    """
    Lower-case, expand abbreviations, strip salt forms and dose noise so the
    scorer focuses on the active-ingredient name.
    """
    if not s:
        return ""
    s = s.lower()
    for pat, rep in _ABBREV.items():
        s = re.sub(pat, rep, s)
    s = _SALTS.sub(" ", s)
    s = _DOSE_NOISE.sub(" ", s)
    s = _STRIP_PUNCT.sub(" ", s)
    return _MULTI_SPACE.sub(" ", s).strip()


# ---------------------------------------------------------------------------
# Load reference data
# ---------------------------------------------------------------------------

def load_reference(conn) -> list[dict]:
    """Return all rows from drug_reference as a list of dicts."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT ndc_code, generic_name, brand_name FROM drug_reference"
        )
        return [
            {"ndc_code": row[0], "generic_name": row[1], "brand_name": row[2]}
            for row in cur.fetchall()
        ]


def build_candidate_strings(refs: list[dict]) -> list[str]:
    """
    One normalised string per drug_reference row.
    Brand name is appended only when it differs from generic_name after
    normalisation — avoids duplicating tokens when they're the same string,
    which would halve the token_sort_ratio score.
    """
    candidates = []
    for r in refs:
        gen = normalise(r.get("generic_name"))
        brand = normalise(r.get("brand_name"))
        if brand and brand != gen:
            candidates.append(f"{gen} {brand}".strip())
        else:
            candidates.append(gen)
    return candidates


# ---------------------------------------------------------------------------
# Load distinct raw drug names to match
# ---------------------------------------------------------------------------

def load_raw_names(conn) -> list[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT drug_name_raw FROM distribution_records "
            "WHERE drug_name_raw IS NOT NULL AND ndc_code IS NULL"
        )
        return [row[0] for row in cur.fetchall()]


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------

def match_names(
    raw_names: list[str],
    refs: list[dict],
    candidates: list[str],
    threshold: int,
) -> list[dict]:
    """
    For each raw name return the best-matching ndc_code (or None if below
    threshold), together with the score and which candidate string won.
    """
    results = []
    for raw in raw_names:
        query = normalise(raw)
        if not query:
            results.append({"raw": raw, "ndc_code": None, "score": 0, "matched": ""})
            continue

        # token_sort_ratio sorts tokens alphabetically before comparing, so it
        # handles word-order variants ("oxycodone and acetaminophen" ↔
        # "acetaminophen and oxycodone") without the partial-match false
        # positives that WRatio introduces for length-asymmetric pairs.
        hit = fuzz_process.extractOne(
            query,
            candidates,
            scorer=fuzz.token_sort_ratio,
            score_cutoff=threshold,
        )
        if hit:
            matched_str, score, idx = hit
            results.append({
                "raw": raw,
                "ndc_code": refs[idx]["ndc_code"],
                "score": round(score, 1),
                "matched": matched_str,
                "generic_name": refs[idx]["generic_name"],
            })
        else:
            results.append({"raw": raw, "ndc_code": None, "score": 0, "matched": ""})

    return results


# ---------------------------------------------------------------------------
# DB writes
# ---------------------------------------------------------------------------

def apply_matches(conn, matches: list[dict]) -> tuple[int, int]:
    """
    Backfill distribution_records.ndc_code and set
    drug_reference.normalized_name for matched pairs.
    Returns (rows_updated_in_distribution, drugs_normalised).
    """
    dist_updated = 0
    norm_updated = 0

    with conn.cursor() as cur:
        for m in matches:
            if m["ndc_code"] is None:
                continue

            cur.execute(
                """
                UPDATE distribution_records
                SET    ndc_code = %s
                WHERE  drug_name_raw = %s
                  AND  ndc_code IS NULL
                """,
                (m["ndc_code"], m["raw"]),
            )
            dist_updated += cur.rowcount

            # Set normalized_name on the reference row if not already set.
            cur.execute(
                """
                UPDATE drug_reference
                SET    normalized_name = %s
                WHERE  ndc_code = %s
                  AND  (normalized_name IS NULL OR normalized_name = '')
                """,
                (m["raw"].lower(), m["ndc_code"]),
            )
            norm_updated += cur.rowcount

    conn.commit()
    return dist_updated, norm_updated


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run(threshold: int = SCORE_THRESHOLD, dry_run: bool = False) -> None:
    conn = get_connection()
    try:
        refs = load_reference(conn)
        log.info("Loaded %d drug_reference rows", len(refs))

        candidates = build_candidate_strings(refs)

        raw_names = load_raw_names(conn)
        log.info("Found %d distinct unmatched drug_name_raw values", len(raw_names))

        if not raw_names:
            log.info("Nothing to match.")
            return

        matches = match_names(raw_names, refs, candidates, threshold)

        matched = [m for m in matches if m["ndc_code"]]
        unmatched = [m for m in matches if not m["ndc_code"]]

        log.info(
            "Results: %d matched (score >= %d)  |  %d unmatched",
            len(matched),
            threshold,
            len(unmatched),
        )

        for m in matched:
            log.info(
                "  MATCH  %-40s → %-35s  ndc=%-15s  score=%.1f",
                m["raw"][:40],
                m.get("generic_name", "")[:35],
                m["ndc_code"],
                m["score"],
            )
        for m in unmatched:
            log.info("  NO MATCH  %s", m["raw"])

        if dry_run:
            log.info("Dry-run — no changes written.")
            return

        dist_n, norm_n = apply_matches(conn, matches)
        log.info(
            "Done. distribution_records updated: %d rows  |  "
            "drug_reference.normalized_name set: %d rows",
            dist_n,
            norm_n,
        )
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fuzzy-match ARCOS → drug_reference")
    parser.add_argument(
        "--threshold",
        type=int,
        default=SCORE_THRESHOLD,
        help="Minimum rapidfuzz score (0–100) to accept a match (default: 80)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print matches without writing to the database",
    )
    args = parser.parse_args()
    run(threshold=args.threshold, dry_run=args.dry_run)
