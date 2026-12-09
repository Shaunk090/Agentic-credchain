"""Random Forest credit-score model: training, loading and prediction.

Used by the /predict route (called by the frontend) and by the
credit-assessment workflow (workflows/credit_assessment).
"""
import math
import threading
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import joblib
import pandas as pd
from sklearn.ensemble import RandomForestRegressor

BASE_DIR = Path(__file__).parent
MODEL_DIR = BASE_DIR / "model"
MODEL_PATH = MODEL_DIR / "credit_model.pkl"
COLUMNS_PATH = MODEL_DIR / "columns.pkl"
CSV_PATH = BASE_DIR / "data/training_data.csv"

# Features the model is trained on. features_from_submission() below and the
# backend's server/utils/modelFeatures.js build exactly these.
#
# Two training columns are deliberately left out:
#  - SIZE: ranges 15-22 and has no relationship with credit_score
#    (correlation -0.01). It is not employment duration, and the app collects
#    nothing it could be mapped from.
#  - liquidity_ratio: the app collects nothing it could be derived from.
# Dropping both slightly improves cross-validated accuracy (R^2 0.862 -> 0.865)
# and stops the model from being fed out-of-range placeholder values.
NUMERIC_FEATURES = [
    "income",               # monthly income (INR)
    "dues",                 # total monthly dues (INR)
    "default_rate",         # share of dues paid late (0-1)
    "cost_to_income",       # dues / income (dues when income <= 0)
    "platform_rating",      # 0-10 scale (app's 1-5 stars x 2)
    "work_hours_per_week",
]
CATEGORICAL_FEATURES = ["platform"]
FEATURES = CATEGORICAL_FEATURES + NUMERIC_FEATURES
TARGET = "credit_score"
RANDOM_STATE = 42  # fixed so retraining gives the same scores

_model = None
_columns = None
_known_platforms = []
lock = threading.Lock()


def _load_training_data():
    df = pd.read_csv(CSV_PATH)
    return df[FEATURES], df[TARGET]


def train_model():
    """Train on the CSV, save to disk and load into memory."""
    global _model, _columns, _known_platforms
    try:
        X_raw, y = _load_training_data()
        X = pd.get_dummies(X_raw)

        model = RandomForestRegressor(random_state=RANDOM_STATE)
        model.fit(X, y)

        MODEL_DIR.mkdir(exist_ok=True)
        joblib.dump(model, MODEL_PATH)
        joblib.dump(X.columns.tolist(), COLUMNS_PATH)

        _model, _columns = model, X.columns.tolist()
        _known_platforms = sorted(X_raw["platform"].unique().tolist())
        print(f"✅ Model trained on {len(X)} rows and saved to {MODEL_PATH}")
        return True
    except Exception as e:
        print(f"❌ Training error: {str(e)}")
        return False


def _expected_columns():
    X_raw, _ = _load_training_data()
    return pd.get_dummies(X_raw).columns.tolist(), sorted(X_raw["platform"].unique().tolist())


def ensure_model():
    """Load the saved model, or train one if it is missing or was trained on
    a different feature set (e.g. an older model that used SIZE)."""
    global _model, _columns, _known_platforms
    with lock:
        if _model is not None:
            return True
        expected, platforms = _expected_columns()
        if MODEL_PATH.exists() and COLUMNS_PATH.exists():
            try:
                columns = joblib.load(COLUMNS_PATH)
                if columns == expected:
                    _model, _columns = joblib.load(MODEL_PATH), columns
                    _known_platforms = platforms
                    return True
                print("ℹ️ Saved model uses an outdated feature set; retraining.")
            except Exception as e:
                print(f"ℹ️ Could not load saved model ({e}); retraining.")
        return train_model()


def retrain():
    with lock:
        return train_model()


def _normalise_platform(value):
    """Match free-text platform names to training categories, ignoring case
    and surrounding spaces. Unknown platforms get no platform column set."""
    text = str(value or "").strip().lower()
    for name in _known_platforms:
        if name.lower() == text:
            return name
    return "Other"


def validate_features(data) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if not isinstance(data, dict):
        return None, "Request body must be a JSON object"
    missing = [f for f in NUMERIC_FEATURES if f not in data or data[f] is None]
    if missing:
        return None, f"Missing required features: {', '.join(missing)}"
    row = {}
    for f in NUMERIC_FEATURES:
        try:
            value = float(data[f])
        except (TypeError, ValueError):
            return None, f"Feature '{f}' must be a number"
        if not math.isfinite(value):
            return None, f"Feature '{f}' must be a finite number"
        row[f] = value
    row["platform"] = _normalise_platform(data.get("platform"))
    return row, None


def predict_row(row: Dict[str, Any]) -> float:
    """Score one validated feature row (see validate_features)."""
    df = pd.DataFrame([row])[FEATURES]
    df = pd.get_dummies(df).reindex(columns=_columns, fill_value=0)
    return round(float(_model.predict(df)[0]), 2)


def features_from_submission(platform: Optional[str], submission) -> Dict[str, Any]:
    """Model features from a submission (agents' Submission model). Mirrors
    server/utils/modelFeatures.js so the workflow scores exactly like /predict."""
    dues = submission.dues or []
    income = submission.monthly_income or 0
    total = sum(d.amount or 0 for d in dues)
    late = sum(1 for d in dues if d.is_late)
    return {
        "platform": platform or "",
        "income": income,
        "dues": total,
        "default_rate": round(late / len(dues), 4) if dues else 0,
        "cost_to_income": round(total / income, 4) if income > 0 else total,
        "platform_rating": (submission.platform_rating or 0) * 2,
        "work_hours_per_week": submission.weekly_hours or 0,
    }


# Bands as shown on the applicant's credit score page (CreditScore.jsx).
SCORE_BANDS = [(750, "Excellent"), (650, "Good"), (500, "Fair"), (0, "Needs Improvement")]


def score_band(score: float) -> str:
    return next(label for floor, label in SCORE_BANDS if round(score) >= floor)


class MissingModelInput(ValueError):
    """The submission lacks a value the model needs. Scoring it with a 0 in its
    place would produce a misleading score, so no score is given."""


MODEL_INPUTS = {"monthly_income": "monthly income", "weekly_hours": "weekly hours",
                "platform_rating": "platform rating", "dues": "dues"}


def score_submission(platform: Optional[str], submission) -> float:
    missing = [label for field, label in MODEL_INPUTS.items() if getattr(submission, field) is None]
    if missing:
        raise MissingModelInput(f"missing {', '.join(missing)}")
    if not ensure_model():
        raise RuntimeError("Credit-score model could not be trained")
    row, error = validate_features(features_from_submission(platform, submission))
    if error:
        raise ValueError(error)
    return predict_row(row)
