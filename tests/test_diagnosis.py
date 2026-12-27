"""Tests for the diagnosis flow with the trained model."""
import json
import os
from datetime import date

import pytest

from app.models import AuditLog, Diagnosis
from app.services.predictor import DiagnosisPredictor, PredictorUnavailable, get_predictor

MODEL_PATH = os.path.join(os.path.dirname(__file__), "..", "ml", "artifacts", "diagnosis_model.joblib")
needs_model = pytest.mark.skipif(
    not os.path.exists(MODEL_PATH), reason="run ml/train_diagnosis.py to create the model"
)

VALID = {"make": "Toyota", "model": "Corolla", "year": "2018", "mileage": "85000",
         "symptoms": ["N02", "H03"]}  # grinding noise when braking + spongy brake pedal


@needs_model
def test_predictor_interface(seeded):
    result = get_predictor().predict(["N02", "H03", "W01"])
    assert len(result["top3"]) == 3
    assert set(result["top3"][0]) == {"fault_id", "fault_name", "probability"}
    assert all(item["fault_id"] is not None for item in result["top3"])
    probs = [item["probability"] for item in result["top3"]]
    assert probs == sorted(probs, reverse=True)
    assert set(result["contributing_symptoms"]) <= {"N02", "H03", "W01"}
    assert len(result["contributing_symptoms"]) <= 3


@needs_model
def test_features_follow_training_column_order(seeded):
    predictor = get_predictor()
    with open(os.path.join(os.path.dirname(MODEL_PATH), "symptom_vocab.json")) as f:
        vocab_codes = [item["code"] for item in json.load(f)]
    assert predictor.feature_codes == vocab_codes
    row = predictor.build_features(["H03"])
    assert row.sum() == 1 and row[0, vocab_codes.index("H03")]


@needs_model
def test_brake_symptoms_predict_brakes_in_top3(seeded):
    result = get_predictor().predict(["N02", "H03"])
    assert "Brakes" in [item["fault_name"] for item in result["top3"]]


@needs_model
def test_unknown_symptom_code_is_rejected(seeded):
    with pytest.raises(ValueError):
        get_predictor().predict(["ZZZ"])


def test_new_page_lists_symptoms_by_group(tech_client):
    page = tech_client.get("/diagnosis/new").data
    for group in [b"Noise", b"Warning lights", b"Leaks", b"Performance", b"Smell &amp; Smoke", b"Handling"]:
        assert group in page


@needs_model
def test_submit_saves_diagnosis_and_shows_result(tech_client):
    response = tech_client.post("/diagnosis/new", data=VALID, follow_redirects=True)
    diagnosis = Diagnosis.query.one()
    assert response.request.path == f"/diagnosis/{diagnosis.id}"
    assert sorted(s.code for s in diagnosis.symptoms) == ["H03", "N02"]
    assert diagnosis.predicted_fault.name == json.loads(diagnosis.top3_json)[0]["fault_name"]

    contributing = json.loads(diagnosis.contributing_json)
    assert contributing and set(contributing) <= {"N02", "H03"}
    assert b"Symptoms that weighed most towards" in response.data
    assert b"Decision support only. The technician confirms the final fault." in response.data
    assert AuditLog.query.filter_by(action="diagnosis", entity_id=diagnosis.id).count() == 1


@pytest.mark.parametrize("change, message", [
    ({"symptoms": []}, b"Select at least one symptom"),
    ({"year": "1979"}, b"Year must be between 1980"),
    ({"year": str(date.today().year + 2)}, b"Year must be between 1980"),
    ({"mileage": "-1"}, b"Mileage cannot be negative"),
])
def test_invalid_input_is_rejected(tech_client, change, message):
    response = tech_client.post("/diagnosis/new", data={**VALID, **change})
    assert response.status_code == 200
    assert message in response.data
    assert Diagnosis.query.count() == 0


@needs_model
def test_next_year_is_allowed(tech_client):
    tech_client.post("/diagnosis/new", data={**VALID, "year": str(date.today().year + 1)})
    assert Diagnosis.query.count() == 1


def table_body(page):
    """The <tbody> of a page's results table."""
    return page[page.index("<tbody>"):page.index("</tbody>")]


@needs_model
def test_history_newest_first_and_search(tech_client):
    tech_client.post("/diagnosis/new", data=VALID)
    # The Patrol is in the catalogue through the Gulf-market list (ml/data/gulf_models.json).
    tech_client.post("/diagnosis/new", data={**VALID, "make": "Nissan", "model": "Patrol"})

    # Look at the table only: the Make filter dropdown lists both makes too.
    rows = table_body(tech_client.get("/diagnosis/history").data.decode())
    assert rows.index("Nissan") < rows.index("Toyota")

    rows = table_body(tech_client.get("/diagnosis/history?q=patrol").data.decode())
    assert "Nissan" in rows and "Toyota" not in rows


def test_missing_diagnosis_is_404(tech_client):
    assert tech_client.get("/diagnosis/999").status_code == 404


# --- Result page display rules -----------------------------------------------
def make_diagnosis(top3):
    """Save a diagnosis with a hand-made top-3 list (no model needed)."""
    from app import db
    from app.models import Symptom, User

    diagnosis = Diagnosis(
        user_id=User.query.filter_by(role="technician").first().id,
        make="Toyota", model="Hilux", year=2015, mileage=120000,
        predicted_fault_id=top3[0]["fault_id"], confidence=top3[0]["probability"],
        top3_json=json.dumps(top3), contributing_json=json.dumps(["W01"]),
        symptoms=[Symptom.query.filter_by(code="W01").one()],
    )
    db.session.add(diagnosis)
    db.session.commit()
    return diagnosis


def top3_with(probabilities):
    return [{"fault_id": i + 1, "fault_name": name, "probability": p}
            for i, (name, p) in enumerate(zip(["Engine", "Fuel System", "Exhaust"], probabilities))]


def test_tiny_probability_shows_as_less_than_one_percent(tech_client):
    diagnosis = make_diagnosis(top3_with([0.991, 0.006, 0.003]))
    page = tech_client.get(f"/diagnosis/{diagnosis.id}").data.decode()
    assert "99%" in page
    assert page.count('dir="ltr">&lt;1%') == 2  # not mirrored to ">1%" in Arabic
    assert ">0%<" not in page


def test_low_confidence_notice_below_40_percent(tech_client):
    diagnosis = make_diagnosis(top3_with([0.31, 0.22, 0.17]))
    page = tech_client.get(f"/diagnosis/{diagnosis.id}").data
    assert b"Low confidence:" in page
    assert b"these symptoms are common to several faults. Add more symptoms if possible." in page


def test_no_low_confidence_notice_at_40_percent_or_more(tech_client):
    diagnosis = make_diagnosis(top3_with([0.40, 0.35, 0.25]))
    assert b"Low confidence:" not in tech_client.get(f"/diagnosis/{diagnosis.id}").data


def test_contributing_symptoms_from_calibrated_logistic_regression():
    """For a calibrated model, contributions use LR coefficients averaged over the folds."""
    import numpy as np
    from sklearn.calibration import CalibratedClassifierCV
    from sklearn.linear_model import LogisticRegression

    rng = np.random.default_rng(42)
    X = rng.integers(0, 2, size=(300, 3)).astype(bool)
    y = np.where(X[:, 0], "A", np.where(X[:, 1], "B", "C"))  # symptom S1 decides class A
    model = CalibratedClassifierCV(LogisticRegression(), method="sigmoid", cv=3).fit(X, y)
    predictor = DiagnosisPredictor(bundle={"model": model, "feature_codes": ["S1", "S2", "S3"]})

    features = predictor.build_features(["S1", "S3"])
    top_index = list(model.classes_).index("A")
    assert predictor.contributing_symptoms(["S3", "S1"], features, top_index)[0] == "S1"


# --- Missing model file ------------------------------------------------------
@pytest.fixture
def no_model(app):
    """Replace the loaded predictor with one whose model file does not exist."""
    app.extensions["predictor"] = DiagnosisPredictor.load("/nonexistent/diagnosis_model.joblib")
    return app


def test_missing_model_does_not_crash_predictor(no_model):
    predictor = no_model.extensions["predictor"]
    assert not predictor.available
    assert "not found" in predictor.error
    with pytest.raises(PredictorUnavailable):
        predictor.predict(["N02"])


def test_missing_model_warns_manager(no_model, manager_client):
    page = manager_client.get("/dashboard").data
    assert b"The diagnosis model is not loaded" in page
    assert b"train_diagnosis.py" in page


def test_missing_model_technician_gets_message_not_crash(no_model, tech_client):
    assert b"temporarily unavailable" in tech_client.get("/diagnosis/new").data
    response = tech_client.post("/diagnosis/new", data=VALID)
    assert response.status_code == 200
    assert b"model is not available" in response.data
    assert Diagnosis.query.count() == 0
