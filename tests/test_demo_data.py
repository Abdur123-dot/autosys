"""Tests for the demo data (app/services/demo_data.py, `flask seed-demo`)."""
from datetime import datetime
from pathlib import Path

import pytest

from app import db
from app.models import AuditLog, Diagnosis, Part, StockMovement
from app.services import demo_data, stock_service

CSV = Path(__file__).resolve().parent.parent / "ml" / "data" / "processed" / "diagnosis.csv"
NOW = datetime(2026, 12, 12, 10, 0)  # Saturday 12 December 2026, 14:00 in Oman

pytestmark = pytest.mark.skipif(not CSV.exists(), reason="needs the processed NHTSA data")


def _seed(weeks=2):
    return demo_data.seed_demo(CSV, weeks=weeks, now=NOW)


def test_demo_runs_through_the_services_and_the_ledger_adds_up(seeded):
    summary = _seed()
    assert summary["diagnoses"] == Diagnosis.query.count() > 0
    assert summary["ledger_mismatches"] == 0
    for part in Part.query:
        assert part.qty_in_stock == stock_service.ledger_balance(part.id)
    # every diagnosis and confirmation is audit-logged, as in the real workflow
    assert AuditLog.query.filter_by(action="diagnosis").count() == summary["diagnoses"]
    assert AuditLog.query.filter_by(action="confirm").count() == summary["confirmed"]


def test_demo_dates_are_working_hours_in_the_past(seeded):
    _seed()
    for d in Diagnosis.query:
        local = d.created_at + demo_data.OMAN_OFFSET
        assert d.created_at < NOW
        assert local.weekday() != demo_data.FRIDAY
        assert demo_data.OPEN_HOUR <= local.hour < demo_data.CLOSE_HOUR
    # usage movements carry the date of their diagnosis
    for m in StockMovement.query.filter_by(type="usage"):
        assert m.date == m.diagnosis.created_at


def test_recent_diagnoses_wait_for_confirmation(seeded):
    _seed()
    for d in Diagnosis.query:
        if (NOW - d.created_at).days < demo_data.UNCONFIRMED_DAYS:
            assert d.confirmed_fault_id is None


def test_demo_is_reproducible(seeded):
    import seed

    def run():
        summary = _seed()
        rows = [(d.make, d.model, d.year, d.mileage, d.predicted_fault_id, d.confirmed_fault_id)
                for d in Diagnosis.query.order_by(Diagnosis.id)]
        return summary, rows

    first = run()
    seed.seed(with_sales_history=False, with_forecast=False)  # fresh database again
    assert run() == first


def test_demo_refuses_when_diagnoses_exist(seeded):
    _seed(weeks=1)
    with pytest.raises(demo_data.DemoDataError):
        _seed(weeks=1)


def test_demo_vehicles_are_in_the_catalogue(seeded):
    from app.services.vehicle_catalogue import get_catalogue
    demo_data._check_vehicles(get_catalogue())  # raises if any is missing
