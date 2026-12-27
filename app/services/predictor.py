"""Fault diagnosis predictor.

DiagnosisPredictor is the only thing the rest of the app uses to get a
prediction:

    predictor.predict(["N02", "H03"]) ->
        {
            "top3": [
                {"fault_id": 2, "fault_name": "Brakes", "probability": 0.81},
                ...  # 3 items, highest probability first
            ],
            "contributing_symptoms": ["H03", "N02"],  # up to 3, strongest first
        }

The trained model is made offline by ml/train_diagnosis.py and loaded ONCE
when the app starts (project coding rules). If the model file is missing
the app still starts: predict() raises PredictorUnavailable, and managers
see a warning explaining how to train the model.
"""
import logging
import os

import joblib
import numpy as np
from flask import current_app

from app.models import FaultCategory

logger = logging.getLogger(__name__)

TOP_K = 3  # faults returned
MAX_CONTRIBUTING = 3  # contributing symptoms returned


class PredictorUnavailable(RuntimeError):
    """Raised when a prediction is requested but no trained model is loaded."""


class DiagnosisPredictor:
    """Wraps the trained scikit-learn model behind a stable predict() method."""

    def __init__(self, bundle=None, model_path=None, error=None):
        """Use DiagnosisPredictor.load() instead of calling this directly.

        Args:
            bundle: the dict saved by ml/train_diagnosis.py (model, feature
                codes in training order, class names, version), or None.
            model_path: where the model file was expected.
            error: why the model could not be loaded (shown to managers).
        """
        self.model_path = model_path
        self.error = error
        self.model = bundle["model"] if bundle else None
        self.feature_codes = bundle["feature_codes"] if bundle else []
        self.model_name = bundle.get("model_name") if bundle else None
        self.version = bundle.get("version") if bundle else None
        # Column position of each symptom code, in the exact training order.
        self._column = {code: i for i, code in enumerate(self.feature_codes)}

    @classmethod
    def load(cls, model_path):
        """Load the model file once at startup; never raises."""
        if not os.path.exists(model_path):
            error = f"Diagnosis model file not found: {model_path}"
            logger.warning("%s. Run `python ml/train_diagnosis.py` to create it.", error)
            return cls(model_path=model_path, error=error)
        try:
            bundle = joblib.load(model_path)
            return cls(bundle=bundle, model_path=model_path)
        except Exception as exc:  # corrupt file, incompatible library version, ...
            error = f"Diagnosis model could not be loaded ({exc.__class__.__name__}: {exc})"
            logger.warning(error)
            return cls(model_path=model_path, error=error)

    @property
    def available(self):
        """True when a trained model is loaded and predictions can be made."""
        return self.model is not None

    def build_features(self, symptom_codes):
        """Turn symptom codes into one 0/1 row in the exact training column order."""
        unknown = [c for c in symptom_codes if c not in self._column]
        if unknown:
            raise ValueError(f"Unknown symptom codes: {unknown}")
        row = np.zeros((1, len(self.feature_codes)), dtype=bool)
        for code in symptom_codes:
            row[0, self._column[code]] = True
        return row

    def predict(self, symptom_codes):
        """Predict the 3 most likely faults for the selected symptoms.

        Args:
            symptom_codes: list of symptom codes, e.g. ["N02", "H03"].

        Returns:
            dict with "top3" (list of {fault_id, fault_name, probability},
            highest first) and "contributing_symptoms" (up to 3 codes).

        Raises:
            PredictorUnavailable: if no model is loaded.
            ValueError: if no symptoms (or unknown codes) are given.
        """
        if not self.available:
            raise PredictorUnavailable(self.error or "No diagnosis model is loaded.")
        if not symptom_codes:
            raise ValueError("At least one symptom is required.")

        features = self.build_features(symptom_codes)
        proba = self.model.predict_proba(features)[0]
        classes = list(self.model.classes_)
        best = np.argsort(proba)[::-1][:TOP_K]

        fault_ids = {f.name: f.id for f in FaultCategory.query.all()}
        top3 = [
            {
                "fault_id": fault_ids.get(classes[i]),
                "fault_name": classes[i],
                "probability": round(float(proba[i]), 4),
            }
            for i in best
        ]
        contributing = self.contributing_symptoms(symptom_codes, features, best[0])
        return {"top3": top3, "contributing_symptoms": contributing}

    def contributing_symptoms(self, symptom_codes, features, top_class_index):
        """The selected symptoms that pushed most towards the top prediction.

        - Linear models (Logistic Regression): the symptom's coefficient for
          the predicted fault; a bigger positive weight = stronger evidence.
          For a calibrated model, the coefficients of the underlying models
          are averaged across the calibration folds.
        - Tree models (Decision Tree, Random Forest): the model's feature
          importances, i.e. how much each symptom helps the trees separate
          the faults overall.
        - Other models (KNN): how much the top fault's probability drops when
          that one symptom is removed.
        """
        selected = list(dict.fromkeys(symptom_codes))  # keep order, drop duplicates
        coefficients = _averaged_attribute(self.model, "coef_")
        importances = _averaged_attribute(self.model, "feature_importances_")
        if coefficients is not None:
            weights = coefficients[top_class_index]
            scores = {c: float(weights[self._column[c]]) for c in selected}
        elif importances is not None:
            scores = {c: float(importances[self._column[c]]) for c in selected}
        else:
            base = self.model.predict_proba(features)[0][top_class_index]
            scores = {}
            for code in selected:
                reduced = features.copy()
                reduced[0, self._column[code]] = False
                scores[code] = float(base - self.model.predict_proba(reduced)[0][top_class_index])

        ranked = sorted(selected, key=lambda c: scores[c], reverse=True)
        return [c for c in ranked if scores[c] > 0][:MAX_CONTRIBUTING]


def _averaged_attribute(model, name):
    """Read coef_ or feature_importances_ from a model, or None if it has none.

    A calibrated model (CalibratedClassifierCV) holds one copy of the
    underlying model per CV fold; their values are averaged. The class
    order is the same in every fold and in the calibrated model.
    """
    if hasattr(model, name):
        return getattr(model, name)
    folds = getattr(model, "calibrated_classifiers_", None)
    if folds and all(hasattr(f.estimator, name) for f in folds):
        return np.mean([getattr(f.estimator, name) for f in folds], axis=0)
    return None


def get_predictor():
    """Return the predictor loaded at startup (stored on the app)."""
    return current_app.extensions["predictor"]
