# Controlled Substance Distribution Risk Model

Harmonizes DEA ARCOS distribution data and FDA drug shortage/NDC data into a
Postgres database, then trains and compares tree-based models to flag
distribution anomalies. The final model is served via a Flask API.

## Status

- [x] Project scaffolding
- [x] Database schema (`drug_reference`, `shortage_events`, `distribution_records`)
- [x] openFDA ETL — `etl/load_openfda.py` (5 000 NDC rows + 1 628 shortage events)
- [x] ARCOS ETL — `etl/load_arcos.py` (TSV + county-annual JSON; see §ARCOS below)
- [x] Fuzzy-match harmonization — `etl/harmonize.py` (rapidfuzz `token_sort_ratio`)
- [x] EDA — `notebooks/eda.ipynb` (shortage timeline, duration, categories, cross-source join)
- [x] Feature engineering + model comparison — `notebooks/features_and_models.ipynb`
  - 22 features: lag/rolling distribution stats, shortage history, drug type, geography
  - 4 models: Dummy · Logistic Regression · Random Forest · Gradient Boosting (HGBT)
  - Time-based split at 2010-Q1 · SHAP beeswarm + dependence plots
  - Winning model + metadata saved to `models/`
- [x] Flask API — `app/main.py`
  - `POST /predict` → `{shortage_probability, risk_level, model_name}`
  - `GET  /health`  → `{status, model_loaded}`
  - `GET  /model-info` → feature list, metrics, CV strategy

## Setup

1. Create a virtual environment and install dependencies:
   ```bash
   python -m venv venv
   source venv/bin/activate        # Windows: venv\Scripts\activate
   pip install -r requirements.txt
   ```

2. Create a local Postgres database:
   ```bash
   createdb med_intel
   ```

3. Copy `.env.example` to `.env` and fill in your local DB credentials:
   ```bash
   cp .env.example .env
   ```

4. Apply the schema:
   ```bash
   psql -d med_intel -f sql/schema.sql
   ```

5. Run the openFDA ETL to load your first real data:
   ```bash
   python etl/load_openfda.py
   ```

6. Load ARCOS distribution data (see §ARCOS below) and harmonize drug names:
   ```bash
   python etl/load_arcos.py --file data/sample_arcos.tsv   # synthetic sample
   python etl/harmonize.py                                  # fuzzy-match NDC codes
   ```

## ARCOS Data

The Washington Post published the full DEA ARCOS database (1997–2012) at:
https://www.washingtonpost.com/national/2019/07/18/how-download-use-dea-pain-pills-database/

**Option A — WaPo API (WV / OH / KY counties, ~seconds):**
```bash
python etl/fetch_arcos.py --states WV OH KY
python etl/load_arcos.py --json data/arcos_raw/county_annual.json
```

**Option B — Manual TSV download (full state files, ~hundreds of MB each):**
1. Download a state file, e.g. `arcos_WV_stcd.tsv.gz` from the WaPo S3 bucket
   linked in the article above.
2. Decompress: `gunzip arcos_WV_stcd.tsv.gz`
3. Load: `python etl/load_arcos.py --file arcos_WV_stcd.tsv`
4. Append more states with: `python etl/load_arcos.py --file arcos_OH.tsv --no-truncate`

After loading any ARCOS data, run harmonization to backfill NDC codes:
```bash
python etl/harmonize.py --dry-run   # inspect matches first
python etl/harmonize.py             # apply
```

## Flask API

Start the server:
```bash
FLASK_APP=app/main.py flask run          # dev, port 5000
python app/main.py                        # production-style (host 0.0.0.0)
```

**`GET /health`**
```json
{"status": "ok", "model_loaded": true}
```

**`GET /model-info`** — returns feature list, CV strategy, and held-out test metrics.

**`POST /predict`** — supply all 22 features as a flat JSON object:
```bash
curl -X POST http://localhost:5000/predict \
  -H "Content-Type: application/json" \
  -d '{
    "dosage_units": 500, "lag_1q": 490, "lag_2q": 460, "lag_4q": 370,
    "roll_4q_mean": 455, "roll_4q_std": 50, "qoq_pct": 0.02, "yoy_pct": 0.36,
    "units_per_capita": 0.019, "shortage_events_py": 1, "mme_factor": 100.0,
    "is_injectable": 1, "year": 2011, "quarter_sin": 1.0, "quarter_cos": 0.0,
    "drug_codeine": 0, "drug_fentanyl": 1, "drug_hydrocodone": 0,
    "drug_hydromorphone": 0, "drug_morphine": 0, "state_KY": 0, "state_OH": 0
  }'
```
Response:
```json
{"model_name": "Logistic Regression", "risk_level": "HIGH", "shortage_probability": 0.6643}
```

Risk levels: `LOW` (< 0.20) · `MEDIUM` (0.20 – 0.40) · `HIGH` (≥ 0.40).
Missing features return HTTP 422 with a `missing` list.

## A Note on Field Names

openFDA's exact field names can shift slightly between dataset versions.
`fetch_openfda.py` prints the keys of a sample record when run directly —
run `python etl/fetch_openfda.py` first and sanity-check the field names
against `load_openfda.py`'s transform functions before doing a full load.
