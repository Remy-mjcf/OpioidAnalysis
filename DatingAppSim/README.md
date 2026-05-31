# Smart Conversation Starters — A/B Test Analysis

An end-to-end product experiment analysis: from sample-size planning through a
ship/no-ship recommendation, built around a simulated dating-app feature test.
The experiment is **simulated with known ground-truth effects**, so every
statistical method can be verified against the truth it's trying to recover.

**Live dashboard:** `streamlit run app.py`

---

## The scenario

A product team ships *Smart Conversation Starters*: when a user opens a new
match, the app suggests an opener tailored to that match. The experiment tests
three metrics under a clean 50/50 randomized assignment:

| Metric | Type | Hypothesis |
|---|---|---|
| Reply within 24h | Primary | Feature **increases** it |
| 7-day retention | Secondary | Feature **increases** it |
| Report / block rate | Guardrail | Feature does **not** change it |

## What the project demonstrates

- **Power analysis & sample-size planning** — choosing N *before* the test from a product-defined minimum detectable effect (MDE).
- **Two-proportion z-tests** with confidence intervals on the lift, and the distinction between **statistical and practical significance**.
- **CUPED variance reduction** using a pre-experiment covariate — tighter CIs at no extra sample cost.
- **The peeking problem** — a simulation showing how repeated significance checks inflate the false-positive rate well above α, with the standard fixes.
- **Segment analysis** — surfacing heterogeneous treatment effects and guarding against Simpson's-paradox reversals.
- **Multiple-comparison correction** (Benjamini–Hochberg) across metrics.
- **A decision framework** that combines statistical significance, practical significance, and guardrail safety into a ship/no-ship call.

## Files

| File | Purpose |
|---|---|
| `simulate.py` | Generates the experiment with known ground-truth effects |
| `analysis.py` | All statistical methods, each small and documented |
| `app.py` | Six-tab Streamlit dashboard |
| `METHODOLOGY.md` | Plain-language reasoning behind every statistical choice |
| `requirements.txt` | Dependencies |

## Run it

```bash
pip install -r requirements.txt
python simulate.py        # optional: writes experiment_data.csv
streamlit run app.py
```

## A note on honesty

The data is simulated, and the README and dashboard say so plainly — the point
is to demonstrate that the analysis **recovers known effects** (a calibration
check you can't do with most real datasets). Methodological choices were
reviewed and verified; `METHODOLOGY.md` explains the reasoning so the work is
fully defensible.
