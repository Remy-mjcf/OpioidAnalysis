"""
Flask API for the controlled-substance shortage risk model.

Endpoints
---------
POST /predict    — feature vector → shortage probability + risk level
GET  /health     — liveness probe
GET  /model-info — model metadata (features, metrics, cutoff)
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import joblib
import numpy as np
from dotenv import load_dotenv
from flask import Flask, jsonify, request

load_dotenv(Path(__file__).parent.parent / ".env")

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_MODELS_DIR = Path(__file__).parent.parent / "models"
_MODEL_PATH = _MODELS_DIR / "best_model.pkl"
_META_PATH  = _MODELS_DIR / "model_meta.json"

# ---------------------------------------------------------------------------
# Load model once at startup
# ---------------------------------------------------------------------------
try:
    _model = joblib.load(_MODEL_PATH)
    with open(_META_PATH) as f:
        _meta = json.load(f)
    _features: list[str] = _meta["features"]
    log.info("Model loaded: %s  (%d features)", _meta.get("model_name"), len(_features))
    _model_ready = True
except Exception as exc:
    log.error("Failed to load model: %s", exc)
    _model = None
    _meta  = {}
    _features = []
    _model_ready = False

# ---------------------------------------------------------------------------
# Risk bucketing — calibrated to the training base rate (~22 %)
# ---------------------------------------------------------------------------
_RISK_THRESHOLDS = (
    (0.40, "HIGH"),
    (0.20, "MEDIUM"),
)

def _risk_level(prob: float) -> str:
    for threshold, label in _RISK_THRESHOLDS:
        if prob >= threshold:
            return label
    return "LOW"

# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------
app = Flask(__name__)


@app.get("/health")
def health():
    return jsonify({"status": "ok", "model_loaded": _model_ready}), 200


@app.get("/model-info")
def model_info():
    if not _model_ready:
        return jsonify({"error": "Model not loaded"}), 503
    return jsonify(_meta), 200


@app.post("/predict")
def predict():
    if not _model_ready:
        return jsonify({"error": "Model not loaded"}), 503

    body = request.get_json(silent=True)
    if body is None:
        return jsonify({"error": "Request body must be JSON"}), 400

    # Validate — every feature must be present
    missing = [f for f in _features if f not in body]
    if missing:
        return jsonify({
            "error": "Missing features",
            "missing": missing,
            "required": _features,
        }), 422

    # Extra keys are ignored; build the feature vector in model-training order
    try:
        X = np.array([[float(body[f]) for f in _features]])
    except (TypeError, ValueError) as exc:
        return jsonify({"error": f"Non-numeric feature value: {exc}"}), 422

    prob = float(_model.predict_proba(X)[0, 1])

    return jsonify({
        "shortage_probability": round(prob, 4),
        "risk_level":           _risk_level(prob),
        "model_name":           _meta.get("model_name"),
    }), 200


if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
