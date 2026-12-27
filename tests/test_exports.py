"""Tests for the CSV exports (parts, stock movements, diagnosis history)."""
import csv
import io

from app import db
from app.models import Diagnosis, FaultCategory, Part, StockMovement, User
from app.services import export_service, stock_service


def rows_of(response):
    """Parse a CSV download into a list of dicts."""
    return list(csv.DictReader(io.StringIO(response.get_data(as_text=True))))


def add_diagnosis(make, model, predicted, confirmed=None):
    tech = User.query.filter_by(email="tech@autosys.local").one()
    fault = lambda name: FaultCategory.query.filter_by(name=name).one().id  # noqa: E731
    d = Diagnosis(user_id=tech.id, make=make, model=model, year=2018, mileage=85000,
                  predicted_fault_id=fault(predicted), confidence=0.8,
                  confirmed_fault_id=fault(confirmed) if confirmed else None)
    db.session.add(d)
    db.session.commit()
    return d


# --- helpers -----------------------------------------------------------------
def test_safe_cell_neutralises_spreadsheet_formulas():
    assert export_service.safe_cell("=HYPERLINK(\"x\")") == "'=HYPERLINK(\"x\")"
    assert export_service.safe_cell("+44") == "'+44"
    assert export_service.safe_cell("@SUM(A1)") == "'@SUM(A1)"
    assert export_service.safe_cell("Brake pads") == "Brake pads"
    assert export_service.safe_cell(-2) == -2       # numbers keep their sign
    assert export_service.safe_cell(None) == ""


# --- parts -------------------------------------------------------------------
def test_parts_export_uses_the_page_filters_and_sort(tech_client):
    response = tech_client.get("/inventory/export.csv?status=low&sort=qty_in_stock&dir=desc")
    assert response.status_code == 200 and response.mimetype == "text/csv"
    assert response.headers["Content-Disposition"].startswith("attachment; filename=parts_")
    rows = rows_of(response)
    low = [p for p in Part.query if 0 < p.qty_in_stock <= p.reorder_point]
    assert len(rows) == len(low) and {r["status"] for r in rows} == {"low"}
    stocks = [int(r["qty_in_stock"]) for r in rows]
    assert stocks == sorted(stocks, reverse=True)


def test_parts_export_covers_every_page_not_just_the_first(tech_client):
    rows = rows_of(tech_client.get("/inventory/export.csv"))
    assert len(rows) == Part.query.count() > 20  # the page shows 20 per page
    assert list(rows[0]) == ["part_number", "name", "category", "unit_price_omr", "qty_in_stock",
                             "reorder_point", "lead_time_days", "status"]


def test_parts_export_search(tech_client):
    rows = rows_of(tech_client.get("/inventory/export.csv?q=brake"))
    assert rows and all("brake" in (r["name"] + r["part_number"]).lower() for r in rows)


# --- movements ---------------------------------------------------------------
def test_movements_export_filters_and_formula_guard(manager_client):
    part = Part.query.filter(Part.qty_in_stock >= 2).order_by(Part.part_number).first()
    stock_service.record_movement(part.id, "sale", 2, note="=1+1")
    response = manager_client.get(f"/inventory/movements/export.csv?filter_type=sale&filter_part={part.id}")
    rows = rows_of(response)
    assert len(rows) == 1
    assert rows[0]["qty"] == "-2" and rows[0]["type"] == "sale"
    assert rows[0]["note"] == "'=1+1"
    assert rows[0]["part_number"] == part.part_number


def test_movements_export_date_range(manager_client):
    rows = rows_of(manager_client.get("/inventory/movements/export.csv?date_from=2000-01-01&date_to=2000-12-31"))
    assert rows == []
    everything = rows_of(manager_client.get("/inventory/movements/export.csv"))
    assert len(everything) == StockMovement.query.count()


def test_movements_export_is_manager_only(tech_client):
    assert tech_client.get("/inventory/movements/export.csv").status_code == 403


# --- diagnosis history -------------------------------------------------------
def test_history_export_with_search_and_confirmed_columns(tech_client):
    confirmed = add_diagnosis("Toyota", "Corolla", "Brakes", "Electrical")
    add_diagnosis("Nissan", "Sunny", "Brakes")
    part = Part.query.filter(Part.qty_in_stock >= 1).first()
    stock_service.record_movement(part.id, "usage", 1, diagnosis_id=confirmed.id)

    response = tech_client.get("/diagnosis/history/export.csv?q=toyota")
    assert response.headers["Content-Disposition"].startswith("attachment; filename=diagnosis_history_")
    rows = rows_of(response)
    assert len(rows) == 1
    row = rows[0]
    assert row["diagnosis_id"] == str(confirmed.id) and row["make"] == "Toyota"
    assert row["predicted_fault"] == "Brakes" and row["confirmed_fault"] == "Electrical"
    assert row["matches_prediction"] == "0"
    assert row["parts_used"] == f"{part.part_number} x1"
    assert row["technician"] == User.query.filter_by(email="tech@autosys.local").one().name
    assert len(rows_of(tech_client.get("/diagnosis/history/export.csv"))) == 2


def test_history_page_export_link_keeps_the_search(tech_client):
    page = tech_client.get("/diagnosis/history?q=corolla").get_data(as_text=True)
    assert "/diagnosis/history/export.csv?q=corolla" in page
    page = tech_client.get("/inventory?status=low&category=Brakes").get_data(as_text=True)
    assert "/inventory/export.csv?" in page and "status=low" in page and "category=Brakes" in page
