"""Tests for the notes and scan codes on the new-diagnosis page."""
import json

import pytest

from app.models import Diagnosis, FaultCategory, Symptom
from app.services import obd, symptom_text
from tests.test_vehicle_form import VALID

NO_TICKS = {k: v for k, v in VALID.items() if k != "symptoms"}


@pytest.mark.parametrize("text, expected", [
    ("Grinding noise when braking and the brake pedal is soft", ["N02", "H03"]),
    ("Engine overheats, white smoke from the exhaust", ["P05", "S02"]),
    ("Lost power steering", []),  # an "ignore" phrase, not loss of engine power
    ("", []), (None, []),
])
def test_notes_use_the_training_rules(app, text, expected):
    assert symptom_text.symptoms_in(text) == expected


def test_parse_codes():
    assert obd.parse_codes(" p0301, P0420;p0301 hello P9999") == (["P0301", "P0420"], ["HELLO", "P9999"])
    assert obd.parse_codes(None) == ([], [])


def test_every_listed_code_is_valid_and_uses_known_faults_and_symptoms(seeded):
    faults = {f.name for f in FaultCategory.query}
    symptoms = {s.code for s in Symptom.query}
    for code, info in seeded.extensions["obd_codes"].items():
        assert obd.CODE_PATTERN.fullmatch(code), code
        assert info["fault"] in faults and set(info["symptoms"]) <= symptoms, code


def test_unknown_code_is_accepted_without_a_fault(app):
    info = obd.describe("P1326")
    assert info["fault"] is None and info["description"].startswith("Manufacturer code")


def test_suggest_returns_ticks_and_saves_nothing(tech_client):
    data = tech_client.post("/diagnosis/suggest", data={"notes": "brakes grind", "obd": "P0301 abc"}).get_json()
    assert data["symptoms"] == ["N02", "P02"]
    assert data["codes"][0]["description"] == "Misfire in cylinder 1" and data["invalid"] == ["ABC"]
    assert Diagnosis.query.count() == 0


def test_suggest_needs_a_login(client, seeded):
    assert client.post("/diagnosis/suggest").status_code == 302


def test_notes_without_ticks_ask_the_technician_to_check_first(tech_client):
    page = tech_client.post("/diagnosis/new", data={**NO_TICKS, "notes": "brakes grind"}).get_data(as_text=True)
    assert "1 found and ticked below" in page and Diagnosis.query.count() == 0


def test_codes_are_saved_and_shown_but_do_not_change_the_prediction(tech_client):
    tech_client.post("/diagnosis/new", data=VALID)
    tech_client.post("/diagnosis/new", data={**VALID, "obd": "p0420", "notes": "Customer is Ahmed"})
    plain, coded = Diagnosis.query.order_by(Diagnosis.id)
    assert coded.obd_codes == "P0420" and plain.obd_codes is None
    assert json.loads(coded.top3_json) == json.loads(plain.top3_json)
    page = tech_client.get(f"/diagnosis/{coded.id}").get_data(as_text=True)
    assert "Catalytic converter" in page and "Points to Exhaust" in page
    assert "Scan codes" not in tech_client.get(f"/diagnosis/{plain.id}").get_data(as_text=True)


def test_notes_are_never_stored(tech_client):
    from app import db
    tech_client.post("/diagnosis/new", data={**VALID, "notes": "Customer is Ahmed"})
    dump = "\n".join(db.session.connection().connection.driver_connection.iterdump())
    assert Diagnosis.query.count() == 1 and "Ahmed" not in dump
