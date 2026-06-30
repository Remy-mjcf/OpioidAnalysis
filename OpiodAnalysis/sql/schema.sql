-- Schema for Controlled Substance Distribution Risk Model project
-- Run once against a fresh Postgres database before running any ETL scripts:
--   psql -d med_intel -f sql/schema.sql

CREATE TABLE IF NOT EXISTS drug_reference (
    ndc_code        TEXT PRIMARY KEY,
    generic_name    TEXT,
    brand_name      TEXT,
    dosage_form     TEXT,
    route           TEXT,
    normalized_name TEXT,           -- filled in during ARCOS fuzzy-matching step
    source_record   JSONB,
    created_at      TIMESTAMP DEFAULT now()
);

CREATE TABLE IF NOT EXISTS shortage_events (
    id                    SERIAL PRIMARY KEY,
    ndc_code              TEXT REFERENCES drug_reference(ndc_code),  -- nullable; matched later
    generic_name          TEXT,
    proprietary_name      TEXT,
    status                TEXT,
    therapeutic_category  TEXT,
    update_date           DATE,
    initial_posting_date  DATE,
    source_record         JSONB,
    created_at            TIMESTAMP DEFAULT now()
);

-- Placeholder for the ARCOS harmonization phase. Created now so the schema
-- is ready as soon as you pull the distribution CSVs.
CREATE TABLE IF NOT EXISTS distribution_records (
    id                  SERIAL PRIMARY KEY,
    ndc_code            TEXT REFERENCES drug_reference(ndc_code),  -- nullable until fuzzy-matched
    drug_name_raw       TEXT,
    transaction_date    DATE,
    buyer_county        TEXT,
    buyer_state         TEXT,
    buyer_business_type TEXT,
    quantity            NUMERIC,
    dosage_unit         TEXT,
    source_record       JSONB,
    created_at          TIMESTAMP DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_shortage_generic_name ON shortage_events (generic_name);
CREATE INDEX IF NOT EXISTS idx_distribution_county_state ON distribution_records (buyer_county, buyer_state);
CREATE INDEX IF NOT EXISTS idx_distribution_date ON distribution_records (transaction_date);
