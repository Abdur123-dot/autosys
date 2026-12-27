"""Tests for the vehicle catalogue and the dropdown fields.

Covers: the catalogue script's cleaning rules, the catalogue file itself,
server-side make/model validation (including "Other…"), year bounds, the
part category dropdown and the diagnosis history filters.
"""
import csv
import io
import json
import os
import sys
from collections import Counter
from datetime import date

import pytest

from app import db
from app.models import Diagnosis, FaultCategory, Part, User
from app.services.vehicle_catalogue import (OTHER, VehicleCatalogue, VehicleChoiceError,
                                            resolve_vehicle)

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ml"))
import build_vehicle_catalogue as builder  # noqa: E402  (the offline script in ml/)

CATALOGUE_PATH = os.path.join(os.path.dirname(__file__), "..", "ml", "artifacts", "vehicle_catalogue.json")
MODEL_PATH = os.path.join(os.path.dirname(__file__), "..", "ml", "artifacts", "diagnosis_model.joblib")
needs_model = pytest.mark.skipif(not os.path.exists(MODEL_PATH), reason="needs the trained model")

NEXT_YEAR = date.today().year + 1
VALID = {"make": "Toyota", "model": "Corolla", "year": "2018", "mileage": "85000",
         "symptoms": ["N02", "H03"]}

# A small catalogue for the service tests, so they do not depend on the real file.
SMALL = VehicleCatalogue([{"make": "Toyota", "models": ["Camry", "Corolla"]},
                          {"make": "Nissan", "models": ["Altima", "Sunny"]}])


def diagnoses():
    return Diagnosis.query.order_by(Diagnosis.id).all()


# --- the catalogue script (ml/build_vehicle_catalogue.py) --------------------
def test_tidy_capitalisation():
    assert builder.tidy("TOYOTA") == "Toyota"
    assert builder.tidy("LAND ROVER") == "Land Rover"
    assert builder.tidy("MERCEDES-BENZ") == "Mercedes-Benz"
    assert builder.tidy("BMW") == "BMW" and builder.tidy("GMC") == "GMC" and builder.tidy("KIA") == "Kia"
    assert builder.tidy("RAV4", "TOYOTA") == "RAV4"
    assert builder.tidy("4RUNNER", "TOYOTA") == "4Runner"
    assert builder.tidy("CR-V", "HONDA") == "CR-V"
    assert builder.tidy("SANTA FE PLUG-IN HYBRID", "HYUNDAI") == "Santa Fe Plug-In Hybrid"
    assert builder.tidy("TOWN AND COUNTRY", "CHRYSLER") == "Town and Country"
    assert builder.tidy("328XI", "BMW") == "328xi" and builder.tidy("IX", "BMW") == "iX"
    assert builder.tidy("350Z", "NISSAN") == "350Z"  # BMW's lower-case rule is BMW only


def test_redundant_records_and_motorcycles_are_left_out():
    assert not builder.is_listed_model("TOYOTA", "REDUNDANT SIENNA")
    assert not builder.is_listed_model("BMW", "R 1200 GS")
    assert not builder.is_listed_model("HONDA", "GL1800")
    assert not builder.is_listed_model("SUZUKI", "GSX-R600")
    assert builder.is_listed_model("BMW", "X5") and builder.is_listed_model("HONDA", "CR-V")


def test_build_catalogue_rules():
    makes = Counter({f"MAKE{i:02d}": 1000 - i for i in range(30)})
    makes["ISUZU"] = 5  # far outside the top 25, but common in Oman
    models = Counter({("MAKE00", "ZETA"): 25, ("MAKE00", "ALPHA"): 30, ("MAKE00", "RARE"): 19,
                      ("MAKE00", "ES 350"): 12, ("MAKE00", "ES350"): 9,  # 21 together
                      ("ISUZU", "NPR"): 20})
    catalogue = {e["make"]: e["models"] for e in builder.build_catalogue(makes, models)}
    assert "Make00" in catalogue and "Make24" in catalogue and "Make25" not in catalogue  # top 25
    assert "Isuzu" in catalogue and catalogue["Isuzu"] == ["NPR"]                          # Oman list
    assert catalogue["Make00"] == ["Alpha", "ES 350", "Zeta"]  # >= 20, A-Z, spellings merged


def test_catalogue_file_covers_the_oman_makes():
    with open(CATALOGUE_PATH, encoding="utf-8") as f:
        data = json.load(f)
    makes = {e["make"]: e["models"] for e in data["makes"]}
    for make in ["Toyota", "Nissan", "Hyundai", "Kia", "Mitsubishi", "Honda", "Lexus", "Ford",
                 "Chevrolet", "GMC", "Mazda", "Suzuki", "Isuzu", "Land Rover", "Mercedes-Benz", "BMW"]:
        assert makes.get(make), f"{make} missing or has no models"
    names = [e["make"] for e in data["makes"]]
    assert names == sorted(names, key=str.lower)
    for models in makes.values():
        assert models == sorted(models, key=str.lower)
        assert not any(m.startswith("Redundant") for m in models)
    assert data["min_complaints_per_model"] == 20


# --- resolve_vehicle (server-side make/model rule) ---------------------------
def test_listed_make_and_model():
    assert resolve_vehicle("Toyota", "", "Corolla", "", SMALL) == ("Toyota", "Corolla")


def test_model_that_does_not_belong_to_the_make_is_rejected():
    with pytest.raises(VehicleChoiceError, match="Altima is not a Toyota model") as error:
        resolve_vehicle("Toyota", "", "Altima", "", SMALL)
    assert error.value.field == "model"


def test_other_model_for_a_listed_make():
    assert resolve_vehicle("Nissan", "", OTHER, " Patrol ", SMALL) == ("Nissan", "Patrol")
    with pytest.raises(VehicleChoiceError, match="Type the model"):
        resolve_vehicle("Nissan", "", OTHER, "", SMALL)


def test_other_make_needs_typed_make_and_model():
    assert resolve_vehicle(OTHER, "Proton", OTHER, "Saga", SMALL) == ("Proton", "Saga")
    with pytest.raises(VehicleChoiceError) as error:
        resolve_vehicle(OTHER, "", OTHER, "Saga", SMALL)
    assert error.value.field == "make"
    with pytest.raises(VehicleChoiceError) as error:
        resolve_vehicle(OTHER, "Proton", "", "", SMALL)
    assert error.value.field == "model"


def test_make_must_come_from_the_list():
    for bad in ("", "Proton", "toyota"):  # not in the list and not "Other…"
        with pytest.raises(VehicleChoiceError) as error:
            resolve_vehicle(bad, "", "Corolla", "", SMALL)
        assert error.value.field == "make"


# --- the new-diagnosis page --------------------------------------------------
def test_form_lists_makes_a_to_z_with_other_last_and_years(tech_client):
    page = tech_client.get("/diagnosis/new").get_data(as_text=True)
    select = page[page.index('<select class="form-select" data-searchable="" id="make"'):]
    select = select[:select.index("</select>")]
    labels = [part.split(">", 1)[1].split("<", 1)[0] for part in select.split("<option")[1:]]
    assert labels[0] == "Choose a make…" and labels[-1] == "Other…"
    assert labels[1:-1] == sorted(labels[1:-1], key=str.lower) and "Toyota" in labels
    assert '<optgroup label="Toyota">' in page            # models grouped by make
    year = page[page.index('id="year"'):]
    year = year[:year.index("</select>")]
    assert f'value="{NEXT_YEAR}"' in year and 'value="1980"' in year and 'value="1979"' not in year
    assert year.index(f'value="{NEXT_YEAR}"') < year.index('value="1980"')  # newest first


def test_mismatched_model_is_rejected_by_the_server(tech_client):
    page = tech_client.post("/diagnosis/new", data={**VALID, "model": "Altima"}).get_data(as_text=True)
    assert "Altima is not a Toyota model" in page
    assert diagnoses() == []


@pytest.mark.parametrize("year, ok", [("1979", False), ("1980", True), (str(NEXT_YEAR), True),
                                      (str(NEXT_YEAR + 1), False), ("", False), ("abc", False)])
def test_year_bounds(tech_client, year, ok):
    from app.diagnosis.forms import DiagnosisForm
    from app.services.vehicle_catalogue import get_catalogue

    with tech_client.application.test_request_context(method="POST", data={**VALID, "year": year}):
        form = DiagnosisForm()
        form.set_choices(get_catalogue())
        form.symptoms.choices = [("N02", ""), ("H03", "")]
        assert form.validate() is ok
        if not ok:
            assert form.year.errors[0] in ("Choose the model year.",
                                           f"Year must be between 1980 and {NEXT_YEAR}.")


@needs_model
def test_valid_listed_vehicle_is_saved_as_text(tech_client):
    assert tech_client.post("/diagnosis/new", data=VALID).status_code == 302
    [d] = diagnoses()
    assert (d.make, d.model, d.year) == ("Toyota", "Corolla", 2018)


@needs_model
def test_other_make_and_model_are_saved_as_typed(tech_client):
    data = {**VALID, "make": OTHER, "make_other": "Proton", "model": OTHER, "model_other": "Saga"}
    assert tech_client.post("/diagnosis/new", data=data).status_code == 302
    [d] = diagnoses()
    assert (d.make, d.model) == ("Proton", "Saga")


def test_other_without_text_shows_the_error(tech_client):
    page = tech_client.post("/diagnosis/new", data={**VALID, "make": OTHER}).get_data(as_text=True)
    assert "Type the make, or choose it from the list." in page
    assert diagnoses() == []


def test_form_still_works_without_a_catalogue_file(tech_client, tmp_path):
    """No catalogue: only "Other…" is offered, and typed vehicles are accepted."""
    app = tech_client.application
    app.extensions["vehicle_catalogue"] = VehicleCatalogue.load(str(tmp_path / "missing.json"))
    page = tech_client.get("/diagnosis/new").get_data(as_text=True)
    assert "Other…" in page and "<optgroup" not in page


# --- part category dropdown --------------------------------------------------
PART = {"part_number": "TST-0001", "name": "Test Wiper Blade", "unit_price": "2.500",
        "opening_stock": "4", "reorder_point": "1", "lead_time_days": "7"}


def test_part_category_from_the_list(manager_client):
    page = manager_client.get("/inventory/parts/new").get_data(as_text=True)
    assert '<select class="form-select" data-other-target="category-other-box" id="category"' in page
    manager_client.post("/inventory/parts/new", data={**PART, "category": "Electrical"})
    assert Part.query.filter_by(part_number="TST-0001").one().category == "Electrical"


def test_part_category_other_adds_a_new_category(manager_client):
    manager_client.post("/inventory/parts/new",
                        data={**PART, "category": OTHER, "category_other": " Wipers "})
    assert Part.query.filter_by(part_number="TST-0001").one().category == "Wipers"
    page = manager_client.get("/inventory/parts/new").get_data(as_text=True)
    assert '<option value="Wipers">Wipers</option>' in page  # now offered in the list


def test_part_category_errors(manager_client):
    page = manager_client.post("/inventory/parts/new",
                               data={**PART, "category": OTHER}).get_data(as_text=True)
    assert "Type the new category." in page
    page = manager_client.post("/inventory/parts/new",
                               data={**PART, "category": "Made Up"}).get_data(as_text=True)
    assert "Choose a category, or Other… to add a new one." in page
    assert Part.query.filter_by(part_number="TST-0001").count() == 0


# --- diagnosis history filters -----------------------------------------------
def add_diagnosis(make, predicted, confirmed=None):
    tech = User.query.filter_by(email="tech@autosys.local").one()
    fault = lambda name: FaultCategory.query.filter_by(name=name).one().id  # noqa: E731
    d = Diagnosis(user_id=tech.id, make=make, model="X", year=2018, mileage=1,
                  predicted_fault_id=fault(predicted),
                  confirmed_fault_id=fault(confirmed) if confirmed else None)
    db.session.add(d)
    db.session.commit()
    return d


def history_ids(client, query):
    rows = csv.DictReader(io.StringIO(
        client.get("/diagnosis/history/export.csv?" + query).get_data(as_text=True)))
    return sorted(int(r["diagnosis_id"]) for r in rows)


def test_history_filters_make_fault_status(tech_client):
    a = add_diagnosis("Toyota", "Brakes")
    b = add_diagnosis("toyota", "Brakes", "Electrical")  # typed in lower case long ago
    c = add_diagnosis("Nissan", "Electrical", "Electrical")
    page = tech_client.get("/diagnosis/history").get_data(as_text=True)
    make_select = page[page.index('id="make"'):page.index("</select>", page.index('id="make"'))]
    assert make_select.count("<option value=\"Toyota\"") == 1  # one entry per make, any case
    assert "toyota" not in make_select and "Nissan" in make_select

    electrical = FaultCategory.query.filter_by(name="Electrical").one().id
    assert history_ids(tech_client, "make=Toyota") == [a.id, b.id]
    assert history_ids(tech_client, f"fault={electrical}") == [b.id, c.id]  # confirmed fault wins
    assert history_ids(tech_client, "status=confirmed") == [b.id, c.id]
    assert history_ids(tech_client, "status=unconfirmed") == [a.id]
    assert history_ids(tech_client, f"make=toyota&status=confirmed&fault={electrical}") == [b.id]
    assert history_ids(tech_client, "status=bogus") == [a.id, b.id, c.id]  # unknown value ignored


def test_history_page_keeps_filters_in_export_link(tech_client):
    add_diagnosis("Toyota", "Brakes")
    page = tech_client.get("/diagnosis/history?make=Toyota&status=unconfirmed").get_data(as_text=True)
    link = page[page.index("/diagnosis/history/export.csv?"):].split('"')[0]
    assert "make=Toyota" in link and "status=unconfirmed" in link


# --- searchable part pickers -------------------------------------------------
def test_part_pickers_are_searchable_and_show_stock(manager_client):
    page = manager_client.get("/inventory/movements").get_data(as_text=True)
    assert '<select class="form-select" data-searchable="" id="part_id"' in page
    part = Part.query.order_by(Part.part_number).first()
    assert f"{part.part_number} · {part.name} (stock {part.qty_in_stock})" in page
    assert 'id="filter_part" name="filter_part" data-searchable' in page


# --- Gulf-market models (ml/data/gulf_models.json) ---------------------------
def test_add_gulf_models_merges_without_duplicates():
    entries = [{"make": "Toyota", "complaints": 10, "models": ["Camry", "Yaris"]}]
    skipped = builder.add_gulf_models(entries, {"Toyota": ["Hilux", "YARIS", "Fortuner"],
                                                "Proton": ["Saga"]})
    assert entries[0]["models"] == ["Camry", "Fortuner", "Hilux", "Yaris"]  # A-Z, Yaris once
    assert entries[0]["gulf_models"] == ["Fortuner", "Hilux"]
    assert skipped == ["Proton"]  # makes outside the catalogue are not added


def test_catalogue_file_has_the_gulf_models():
    with open(CATALOGUE_PATH, encoding="utf-8") as f:
        makes = {e["make"]: e for e in json.load(f)["makes"]}
    with open(os.path.join(os.path.dirname(CATALOGUE_PATH), "..", "data", "gulf_models.json"),
              encoding="utf-8") as f:
        gulf = json.load(f)["models"]
    for make, models in gulf.items():
        assert set(models) <= set(makes[make]["models"]), make
    assert "Hilux" in makes["Toyota"]["gulf_models"] and "Patrol" in makes["Nissan"]["models"]


def test_gulf_model_is_accepted_from_the_list(tech_client):
    from app.services.vehicle_catalogue import get_catalogue

    with tech_client.application.app_context():
        assert resolve_vehicle("Toyota", "", "Hilux", "", get_catalogue()) == ("Toyota", "Hilux")
        assert resolve_vehicle("Mitsubishi", "", "Pajero", "", get_catalogue()) == ("Mitsubishi", "Pajero")


def test_add_gulf_only_makes_flags_new_makes_and_merges_known_ones():
    entries = [{"make": "Toyota", "complaints": 10, "models": ["Camry"], "gulf_only": False}]
    added = builder.add_gulf_only_makes(entries, {"MG": ["ZS", "HS", "ZS"], "toyota": ["Hilux"]})
    assert added == ["MG"]
    mg = next(e for e in entries if e["make"] == "MG")
    assert mg == {"make": "MG", "complaints": 0, "models": ["HS", "ZS"], "gulf_models": ["HS", "ZS"],
                  "gulf_only": True}
    toyota = next(e for e in entries if e["make"] == "Toyota")
    # Already in the catalogue (whatever the capitals): merged, keeps its NHTSA figures.
    assert toyota["gulf_only"] is False and toyota["complaints"] == 10
    assert toyota["models"] == ["Camry", "Hilux"] and toyota["gulf_models"] == ["Hilux"]
    assert [e["make"] for e in entries] == ["MG", "Toyota"]  # still A-Z


def test_catalogue_file_flags_gulf_only_makes():
    with open(CATALOGUE_PATH, encoding="utf-8") as f:
        makes = {e["make"]: e for e in json.load(f)["makes"]}
    with open(os.path.join(os.path.dirname(CATALOGUE_PATH), "..", "data", "gulf_models.json"),
              encoding="utf-8") as f:
        gulf = json.load(f)
    assert "MANUAL LIST" in gulf["note"] and "dealer" in gulf["note"]
    gulf_only = gulf["gulf_only_makes"]
    assert set(gulf_only) == {"MG", "Geely", "Changan", "Haval", "Chery", "Jetour", "Renault", "Peugeot"}
    for make, entry in makes.items():
        assert entry["gulf_only"] is (make in gulf_only), make
    for make, models in gulf_only.items():
        assert makes[make]["models"] == sorted(models, key=str.lower)
        assert makes[make]["complaints"] == 0


@pytest.mark.parametrize("make, model", [("MG", "ZS"), ("Haval", "H6")])
def test_gulf_only_make_and_model_validate_from_the_list(tech_client, make, model):
    """MG ZS and Haval H6 are chosen from the dropdowns, not typed via "Other…"."""
    from app.diagnosis.forms import DiagnosisForm
    from app.services.vehicle_catalogue import get_catalogue

    app = tech_client.application
    with app.app_context():
        assert resolve_vehicle(make, "", model, "", get_catalogue()) == (make, model)
    with app.test_request_context(method="POST", data={**VALID, "make": make, "model": model}):
        form = DiagnosisForm()
        form.set_choices(get_catalogue())
        form.symptoms.choices = [("N02", ""), ("H03", "")]
        assert form.validate(), form.errors
        assert form.vehicle == (make, model)
    page = tech_client.get("/diagnosis/new").get_data(as_text=True)
    assert f'<option value="{make}">{make}</option>' in page and f'<optgroup label="{make}">' in page
