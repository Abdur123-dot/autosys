"""Tests for confirming a diagnosis and using parts (the diagnosis -> inventory -> forecast loop)."""
import csv
import io
import json
import os
from datetime import date

import pandas as pd
import pytest

from app import db
from app.models import AuditLog, Diagnosis, FaultCategory, Part, StockMovement
from app.services import confirmation_service, forecast_job, inventory_service, stock_service
from app.services.confirmation_service import ConfirmationError
from app.services.model_registry import register_model

MODEL_PATH = os.path.join(os.path.dirname(__file__), "..", "ml", "artifacts", "diagnosis_model.joblib")
needs_model = pytest.mark.skipif(
    not os.path.exists(MODEL_PATH), reason="run ml/train_diagnosis.py to create the model"
)

BRAKE_CASE = {"make": "Toyota", "model": "Corolla", "year": "2018", "mileage": "85000",
              "symptoms": ["N02", "H03"]}  # grinding noise when braking + spongy brake pedal


# --- helpers -----------------------------------------------------------------
def run_diagnosis(client):
    """Submit the brake case through the web form; return the saved Diagnosis."""
    response = client.post("/diagnosis/new", data=BRAKE_CASE)
    assert response.status_code == 302
    return db.session.scalars(db.select(Diagnosis).order_by(Diagnosis.id.desc())).first()


def confirm(client, diagnosis, fault_id, parts):
    """POST the confirm form: parts is {part_id: qty} (all ticked)."""
    data = {"fault_id": fault_id}
    for part_id, qty in parts.items():
        data[f"use_{part_id}"] = "on"
        data[f"qty_{part_id}"] = str(qty)
    return client.post(f"/diagnosis/{diagnosis.id}/confirm", data=data, follow_redirects=True)


def usage_rows(diagnosis_id):
    return StockMovement.query.filter_by(type="usage", diagnosis_id=diagnosis_id).all()


def months_back(n, today=None):
    """First day of the month n months before today's month."""
    return (pd.Timestamp(today or date.today()).to_period("M") - n).to_timestamp().to_pydatetime()


def next_month_start(today=None):
    return (pd.Timestamp(today or date.today()).to_period("M") + 1).to_timestamp().date()


# --- recommended parts -------------------------------------------------------
def test_recommended_parts_come_from_fault_parts(seeded):
    brakes = FaultCategory.query.filter_by(name="Brakes").one()
    rows = confirmation_service.recommended_parts(brakes.id)
    assert rows, "seed links parts to Brakes"
    assert {r["part"].id for r in rows} == {fp.part_id for fp in brakes.fault_parts}
    for r in rows:
        assert r["status"] == inventory_service.part_status(r["part"])
        assert r["typical_qty"] >= 1


@needs_model
def test_result_page_lists_parts_and_switches_fault(tech_client):
    diagnosis = run_diagnosis(tech_client)
    top3 = json.loads(diagnosis.top3_json)
    page = tech_client.get(f"/diagnosis/{diagnosis.id}").get_data(as_text=True)
    assert "Recommended parts" in page and "Confirm fault &amp; use parts" in page
    first = confirmation_service.recommended_parts(top3[0]["fault_id"])[0]["part"]
    assert first.name in page

    # Fault #2: its own parts are listed and preselected in the confirm form.
    second_id = top3[1]["fault_id"]
    page = tech_client.get(f"/diagnosis/{diagnosis.id}?fault={second_id}").get_data(as_text=True)
    for row in confirmation_service.recommended_parts(second_id):
        assert row["part"].part_number in page
    assert f'<option selected value="{second_id}">' in page


# --- the full loop -----------------------------------------------------------
@needs_model
def test_full_loop_diagnose_confirm_stock_forecast(manager_client):
    """diagnose -> confirm with parts -> stock drops -> usage movements ->
    month-to-date point on /forecast -> next month's refresh uses them."""
    register_model("forecast", "Naive", "test", {})  # fast model for the refresh
    diagnosis = run_diagnosis(manager_client)
    fault_id = diagnosis.predicted_fault_id
    rows = confirmation_service.recommended_parts(fault_id)

    # Part A: take it from "In stock" down to exactly its reorder point -> "Low".
    part_a = next(r["part"] for r in rows
                  if r["status"] == "ok" and r["part"].qty_in_stock - r["part"].reorder_point <= 100)
    qty_a = part_a.qty_in_stock - part_a.reorder_point
    part_b = next(r["part"] for r in rows if r["part"].id != part_a.id and r["part"].qty_in_stock >= 1)
    before = {part_a.id: part_a.qty_in_stock, part_b.id: part_b.qty_in_stock}
    assert "In stock" in manager_client.get(f"/diagnosis/{diagnosis.id}").get_data(as_text=True)

    # 12 months of history for part A, so the forecast job can forecast it.
    for n in range(1, 13):
        db.session.add(StockMovement(part_id=part_a.id, type="sale", qty=-2, is_historical=True,
                                     date=months_back(n).replace(day=15), note="test history"))
    db.session.commit()

    response = confirm(manager_client, diagnosis, fault_id, {part_a.id: qty_a, part_b.id: 1})
    page = response.get_data(as_text=True)
    assert "Fault confirmed and 2 part(s) taken out of stock." in page
    assert "Matches prediction" in page and "Confirm fault &amp; use parts" not in page

    # Stock dropped and part A is now low.
    db.session.expire_all()
    assert db.session.get(Part, part_a.id).qty_in_stock == before[part_a.id] - qty_a
    assert db.session.get(Part, part_b.id).qty_in_stock == before[part_b.id] - 1
    assert inventory_service.part_status(db.session.get(Part, part_a.id)) == "low"
    for pid in before:
        assert db.session.get(Part, pid).qty_in_stock == stock_service.ledger_balance(pid)

    # Usage movements linked to the diagnosis, and the audit row.
    assert sorted((m.part_id, m.qty) for m in usage_rows(diagnosis.id)) == \
        sorted([(part_a.id, -qty_a), (part_b.id, -1)])
    assert db.session.get(Diagnosis, diagnosis.id).confirmed_fault_id == fault_id
    audit = AuditLog.query.filter_by(action="confirm", entity_id=diagnosis.id).one()
    assert json.loads(audit.details)["matches_prediction"] is True

    # /forecast: the month-to-date point includes the usage ...
    assert forecast_job.month_to_date(part_a.id) == qty_a
    page = manager_client.get(f"/forecast?part_id={part_a.id}").get_data(as_text=True)
    assert "This month so far" in page and "not yet used in the forecast" in page
    assert f"{qty_a}</span> units" in page
    # ... but this month's series (what the model sees) does not.
    this_month = pd.Timestamp(date.today().replace(day=1))
    assert this_month not in forecast_job.part_demand(part_a.id).index

    # A refresh run "next month" uses the now-complete month, usage included.
    as_of = next_month_start()
    series = forecast_job.part_demand(part_a.id, today=as_of)
    assert series.index[-1] == this_month and series.iloc[-1] == qty_a
    result = forecast_job.refresh_all_forecasts(today=as_of)
    assert part_a.part_number in result["updated"]


# --- rollback and confirm-once -----------------------------------------------
@needs_model
def test_insufficient_stock_rolls_back_everything(tech_client):
    diagnosis = run_diagnosis(tech_client)
    rows = confirmation_service.recommended_parts(diagnosis.predicted_fault_id)
    ok_part = next(r["part"] for r in rows if r["part"].qty_in_stock >= 1)
    short_part = next(r["part"] for r in rows if r["part"].id != ok_part.id)
    stock = {p.id: p.qty_in_stock for p in (ok_part, short_part)}
    too_many = short_part.qty_in_stock + 1
    assert too_many <= confirmation_service.MAX_QTY

    # The OK part is processed first, so its movement must be undone too.
    response = confirm(tech_client, diagnosis, diagnosis.predicted_fault_id,
                       {ok_part.id: 1, short_part.id: too_many})
    page = response.get_data(as_text=True)
    assert "Nothing was saved. Not enough stock" in page
    assert short_part.part_number in page

    db.session.expire_all()
    assert db.session.get(Diagnosis, diagnosis.id).confirmed_fault_id is None
    assert {pid: db.session.get(Part, pid).qty_in_stock for pid in stock} == stock
    assert usage_rows(diagnosis.id) == []
    assert AuditLog.query.filter_by(action="confirm").count() == 0
    assert AuditLog.query.filter_by(action="stock_movement").count() == 0


@needs_model
def test_double_confirm_is_rejected(tech_client):
    diagnosis = run_diagnosis(tech_client)
    part = next(r["part"] for r in confirmation_service.recommended_parts(diagnosis.predicted_fault_id)
                if r["part"].qty_in_stock >= 2)
    confirm(tech_client, diagnosis, diagnosis.predicted_fault_id, {part.id: 1})
    after_first = db.session.get(Part, part.id).qty_in_stock

    other = FaultCategory.query.filter(FaultCategory.id != diagnosis.predicted_fault_id).first()
    page = confirm(tech_client, diagnosis, other.id, {part.id: 1}).get_data(as_text=True)
    assert "already been confirmed" in page

    db.session.expire_all()
    assert db.session.get(Diagnosis, diagnosis.id).confirmed_fault_id == diagnosis.predicted_fault_id
    assert db.session.get(Part, part.id).qty_in_stock == after_first
    assert len(usage_rows(diagnosis.id)) == 1

    # Service level too.
    with pytest.raises(ConfirmationError, match="already been confirmed"):
        confirmation_service.confirm_diagnosis(diagnosis.id, None, other.id, {})


@needs_model
def test_bad_quantity_is_rejected(tech_client):
    diagnosis = run_diagnosis(tech_client)
    part = confirmation_service.recommended_parts(diagnosis.predicted_fault_id)[0]["part"]
    page = confirm(tech_client, diagnosis, diagnosis.predicted_fault_id, {part.id: 0}).get_data(as_text=True)
    assert "between 1 and 100" in page
    page = tech_client.post(f"/diagnosis/{diagnosis.id}/confirm", data={
        "fault_id": diagnosis.predicted_fault_id, f"use_{part.id}": "on", f"qty_{part.id}": "x"},
        follow_redirects=True).get_data(as_text=True)
    assert "whole-number quantity" in page
    assert db.session.get(Diagnosis, diagnosis.id).confirmed_fault_id is None


# --- history and export ------------------------------------------------------
@needs_model
def test_history_highlights_a_different_confirmed_fault(tech_client):
    diagnosis = run_diagnosis(tech_client)
    other = FaultCategory.query.filter(FaultCategory.id != diagnosis.predicted_fault_id).first()
    part = next(r["part"] for r in confirmation_service.recommended_parts(other.id)
                if r["part"].qty_in_stock >= 1)
    page = confirm(tech_client, diagnosis, other.id, {part.id: 1}).get_data(as_text=True)
    assert "Differs from prediction" in page and part.part_number in page

    history = tech_client.get("/diagnosis/history").get_data(as_text=True)
    assert 'class="table-warning"' in history and "Differs" in history
    assert f"{part.part_number} × 1" in history


@needs_model
def test_export_confirmed_csv(app, tech_client, tmp_path):
    confirmed = run_diagnosis(tech_client)
    run_diagnosis(tech_client)  # left unconfirmed: must not be exported
    confirm(tech_client, confirmed, confirmed.predicted_fault_id, {})

    out = tmp_path / "confirmed.csv"
    result = app.test_cli_runner().invoke(args=["export-confirmed", "-o", str(out)])
    assert result.exit_code == 0, result.output
    assert "1 confirmed diagnoses written" in result.output

    rows = list(csv.DictReader(io.StringIO(out.read_text())))
    assert len(rows) == 1
    row = rows[0]
    assert row["diagnosis_id"] == str(confirmed.id)
    assert row["fault"] == confirmed.confirmed_fault.name
    assert row["N02"] == "1" and row["H03"] == "1" and row["W01"] == "0"
