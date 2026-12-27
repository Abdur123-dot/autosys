"""Model registry service: record trained ML models and which one is active.

Also reads the evaluation results for the /admin/models page: the metrics
JSON files written by the offline scripts (ml/train_diagnosis.py,
ml/evaluate_forecast.py) and the plots they saved in reports/. The page only
reads these files; models are never trained or evaluated by the web app.
"""
import json
import os

from flask import current_app

from app import db
from app.models import ModelRegistry, utcnow

MODULES = ("diagnosis", "forecast")


def register_model(module, name, version, metrics, trained_at=None):
    """Add a model to model_registry as the active one for its module.

    Every earlier model of the same module is marked inactive, so exactly
    one model per module ("diagnosis" or "forecast") is active.

    Args:
        module: "diagnosis" or "forecast".
        name: model name, e.g. "Logistic Regression".
        version: version string, e.g. "20261101-233000".
        metrics: dict of evaluation metrics (stored as JSON).
        trained_at: when the model was trained (defaults to now, UTC).

    Returns:
        The new ModelRegistry row.
    """
    ModelRegistry.query.filter_by(module=module, is_active=True).update({"is_active": False})
    entry = ModelRegistry(
        module=module,
        name=name,
        version=version,
        metrics_json=json.dumps(metrics),
        trained_at=trained_at or utcnow(),
        is_active=True,
    )
    db.session.add(entry)
    db.session.commit()
    return entry


def active_model(module):
    """Return the active ModelRegistry row for a module, or None."""
    return ModelRegistry.query.filter_by(module=module, is_active=True).first()


def all_models():
    """Every registered model, grouped by module, newest first.

    Returns:
        {"diagnosis": [(ModelRegistry, metrics dict), ...], "forecast": [...]}
    """
    grouped = {module: [] for module in MODULES}
    rows = ModelRegistry.query.order_by(ModelRegistry.trained_at.desc(), ModelRegistry.id.desc())
    for row in rows:
        metrics = json.loads(row.metrics_json) if row.metrics_json else {}
        grouped.setdefault(row.module, []).append((row, metrics))
    return grouped


def metrics_report(module):
    """The full evaluation report of a module (ml/artifacts/<module>_metrics.json).

    Returns:
        The decoded dict, or None if the file does not exist yet (the page
        then tells the manager which script to run).
    """
    path = os.path.join(current_app.config["ML_ARTIFACTS_DIR"], f"{module}_metrics.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def report_plots(module, report=None):
    """Saved evaluation plots of a module that exist on disk.

    Returns:
        list of (title, path relative to REPORTS_DIR), for admin.report_file.
    """
    if module == "diagnosis":
        wanted = [("Confusion matrix (test set)", "diagnosis_model/confusion_matrix.png"),
                  ("Symptom importance (permutation)", "diagnosis_model/feature_importance.png")]
    else:
        parts = (report or {}).get("example_parts", [])
        wanted = [(f"Forecast vs actual: {p}", f"forecast_model/forecast_vs_actual_{p}.png")
                  for p in parts]
    reports_dir = current_app.config["REPORTS_DIR"]
    return [(title, rel) for title, rel in wanted if os.path.exists(os.path.join(reports_dir, rel))]
