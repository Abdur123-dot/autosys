"""Content for the public landing page (/), read live from the project's own results.

Nothing on the landing page is typed in by hand: every figure comes from the
evaluation files written by the offline scripts in ml/ (diagnosis_metrics.json,
forecast_metrics.json, vehicle_catalogue.json) or from the database, so the
page can never drift from the real results. If a file is missing, its figures
are simply left out.

The hero shows a LIVE diagnosis: the trained model runs on a fixed sample
vehicle when the page is requested, and the recommended parts show their real
stock. This is read-only: nothing is saved.
"""
import json
import os

from flask import current_app

from app.models import FaultCategory, Symptom
from app.services import confirmation_service
from app.services.predictor import PredictorUnavailable, get_predictor

# The sample shown in the hero: an ABS light plus slipping gears is a real case
# where the model is unsure between two faults, which is why it shows three.
SAMPLE_VEHICLE = {"make": "Toyota", "model": "Hilux", "year": 2019, "mileage": 138400}
SAMPLE_SYMPTOMS = ["W03", "P04"]
PARTS_SHOWN = 4  # recommended parts listed on the hero card


def _read_json(name):
    """One evaluation file from ml/artifacts, or None if it does not exist."""
    path = os.path.join(current_app.config["ML_ARTIFACTS_DIR"], name)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def sample_diagnosis():
    """Run the model on the sample vehicle for the hero card.

    Returns:
        dict with vehicle, symptoms (names), top3 (fault name and percentage),
        parts (recommended parts of the top fault with stock status), or None
        when the model is not loaded (the hero then shows no card).
    """
    try:
        result = get_predictor().predict(SAMPLE_SYMPTOMS)
    except (PredictorUnavailable, ValueError):
        return None
    names = {s.code: s.name for s in Symptom.query.filter(Symptom.code.in_(SAMPLE_SYMPTOMS))}
    top = result["top3"][0]
    fault = FaultCategory.query.filter_by(name=top["fault_name"]).first()
    parts = confirmation_service.recommended_parts(fault.id)[:PARTS_SHOWN] if fault else []
    return {
        "vehicle": SAMPLE_VEHICLE,
        "symptoms": [names.get(code, code) for code in SAMPLE_SYMPTOMS],
        "top3": [{"name": t["fault_name"], "percent": round(t["probability"] * 100, 1)}
                 for t in result["top3"]],
        "parts": parts,
    }


def hero_card_props(sample):
    """The live diagnosis as plain JSON for the React hero card island.

    Same content as the server-rendered card (its fallback), so the page reads
    the same with or without JavaScript.
    """
    from app.services.inventory_service import part_status

    vehicle = sample["vehicle"]
    return {
        "vehicle": f"{vehicle['make']} {vehicle['model']}",
        "mileage": f"{vehicle['year']} · {vehicle['mileage']:,} km",
        "symptoms": sample["symptoms"],
        "top3": sample["top3"],
        "topName": sample["top3"][0]["name"],
        "parts": [{"name": row["part"].name, "number": row["part"].part_number,
                   "qty": row["part"].qty_in_stock, "status": part_status(row["part"])}
                  for row in sample["parts"]],
        "note": "Decision support only. The technician confirms the final fault.",
    }


# Symptoms shown as chips in the "How it works" panel (real symptom codes).
PREVIEW_SYMPTOMS = ["N02", "P04", "H03", "W03"]  # four, so the page stays under 300 words
PREVIEW_TICKED = {"N02", "H03"}  # drawn as ticked, to show what a technician does

# Size of the small forecast chart drawn on the page (SVG user units).
CHART_W, CHART_H, CHART_PAD = 320, 140, 8


def symptom_preview():
    """Real symptom names for the chips, each marked ticked or not."""
    by_code = {s.code: s.name for s in Symptom.query.filter(Symptom.code.in_(PREVIEW_SYMPTOMS))}
    return [{"name": by_code[c], "ticked": c in PREVIEW_TICKED} for c in PREVIEW_SYMPTOMS if c in by_code]


def _points(values, start, count, top):
    """SVG "x,y" points for `values` placed from slot `start` of `count` slots."""
    step = (CHART_W - 2 * CHART_PAD) / max(count - 1, 1)
    usable = CHART_H - 2 * CHART_PAD
    return [(round(CHART_PAD + (start + i) * step, 1),
             round(CHART_H - CHART_PAD - (v / top) * usable, 1)) for i, v in enumerate(values)]


def _path(points):
    return "M" + " L".join(f"{x},{y}" for x, y in points)


def forecast_preview(today=None):
    """A small chart of the part with the largest forecast, as SVG paths.

    Real data from the forecasts and stock_movements tables: the last 12
    months of demand, then the stored 3-month forecast with its 95% band.
    Drawn on the server so the landing page needs no chart library.

    Returns:
        dict (part, total, model, months, paths, width, height) or None if
        nothing has been forecast yet.
    """
    from app.services import forecast_job  # imported here: only this panel needs it

    part = forecast_job.busiest_part()
    if part is None:
        return None
    demand = forecast_job.part_demand(part.id, today).iloc[-12:]
    rows = forecast_job.stored_forecasts(part.id)
    if demand.empty or not rows:
        return None
    actual = [float(v) for v in demand]
    forecast = [r.predicted_qty for r in rows]
    lower = [max(r.lower, 0.0) for r in rows]
    upper = [r.upper for r in rows]
    count = len(actual) + len(rows)
    top = max(actual + upper + [1.0]) * 1.1

    actual_pts = _points(actual, 0, count, top)
    # The forecast and its band start at the last actual point, so there is no gap.
    joint = actual[-1]
    fc_pts = _points([joint] + forecast, len(actual) - 1, count, top)
    up_pts = _points([joint] + upper, len(actual) - 1, count, top)
    lo_pts = _points([joint] + lower, len(actual) - 1, count, top)
    base = CHART_H - CHART_PAD
    area = (_path(actual_pts) + f" L{actual_pts[-1][0]},{base} L{actual_pts[0][0]},{base} Z")
    band = _path(up_pts) + " L" + " L".join(f"{x},{y}" for x, y in reversed(lo_pts)) + " Z"
    return {
        "part": part,
        "total": round(sum(forecast), 1),
        "model": rows[0].model_name,
        "months": [demand.index[0].strftime("%b %Y"), rows[-1].period.strftime("%b %Y")],
        "paths": {"actual": _path(actual_pts), "area": area, "forecast": _path(fc_pts), "band": band},
        "last": fc_pts[-1],
        "split_x": actual_pts[-1][0],
        "width": CHART_W, "height": CHART_H,
    }


def proof_figures():
    """The real results quoted on the page, each with what it measures.

    Returns:
        dict of figures; a group is missing when its source file is missing.
    """
    figures = {}
    diagnosis = _read_json("diagnosis_metrics.json")
    if diagnosis:
        figures["top3_accuracy"] = round(diagnosis["registry_metrics"]["top3_accuracy"] * 100, 1)
        figures["test_complaints"] = diagnosis["test_rows"]
        figures["complaints"] = diagnosis["train_rows"] + diagnosis["test_rows"]
        figures["fault_groups"] = len(diagnosis["per_class"])
    forecast = _read_json("forecast_metrics.json")
    if forecast:
        by_model = {row["Model"]: row for row in forecast["summary"]}
        best = by_model[forecast["best_model"]]["MASE_median"]
        naive = by_model["Naive"]["MASE_median"]
        figures["forecast_error_cut"] = round((naive - best) / naive * 100, 1)
        figures["mase_best"] = round(best, 3)
        figures["mase_naive"] = round(naive, 3)
        figures["coverage"] = round(forecast["registry_metrics"]["coverage_95"] * 100, 1)
        figures["forecast_parts"] = forecast["registry_metrics"]["parts"]
        figures["test_months"] = forecast["registry_metrics"]["test_months"]
        figures["forecast_model"] = forecast["best_model"]
        figures["models_compared"] = sum(1 for row in forecast["summary"] if "fallback" not in row["Model"])
    catalogue = _read_json("vehicle_catalogue.json")
    if catalogue:
        figures["makes"] = len(catalogue["makes"])
        figures["models"] = sum(len(m["models"]) for m in catalogue["makes"])
    figures["symptoms"] = Symptom.query.count()
    return figures
