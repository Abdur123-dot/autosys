"""Tests for stock_service: record_movement and the historical sales CSV import."""
from datetime import datetime

import pytest

from app import db
from app.models import AuditLog, Part, StockMovement
from app.services import stock_service
from app.services.stock_service import MAX_CSV_BYTES, StockError, record_movement


def part(number="BRK-2001"):
    """Fetch a seeded part (BRK-2001 starts with 24 in stock)."""
    return Part.query.filter_by(part_number=number).one()


def movements_of(p):
    return StockMovement.query.filter_by(part_id=p.id).count()


# --- record_movement ---------------------------------------------------------
@pytest.mark.parametrize("movement_type, qty, stored_qty, new_stock", [
    ("sale", 4, -4, 20),
    ("usage", 3, -3, 21),
    ("restock", 10, 10, 34),
    ("adjust", 2, 2, 26),
    ("adjust", -5, -5, 19),
])
def test_record_movement_each_type(seeded, movement_type, qty, stored_qty, new_stock):
    p = part()
    movement = record_movement(p.id, movement_type, qty, note="test", user_id=1)

    assert p.qty_in_stock == new_stock
    assert db.session.get(Part, p.id).qty_in_stock == new_stock
    assert movement.type == movement_type and movement.qty == stored_qty
    log = AuditLog.query.filter_by(action="stock_movement").one()
    assert log.entity_id == p.id and log.user_id == 1


def test_usage_links_to_diagnosis(seeded):
    from tests.test_diagnosis import make_diagnosis, top3_with

    diagnosis = make_diagnosis(top3_with([0.6, 0.3, 0.1]))
    movement = record_movement(part().id, "usage", 1, diagnosis_id=diagnosis.id)
    assert movement.diagnosis_id == diagnosis.id


@pytest.mark.parametrize("movement_type, qty", [("sale", 25), ("usage", 25), ("adjust", -25)])
def test_negative_stock_is_rejected_and_nothing_saved(seeded, movement_type, qty):
    p = part()
    before = movements_of(p)
    with pytest.raises(StockError, match="Not enough stock"):
        record_movement(p.id, movement_type, qty)

    db.session.expire_all()
    assert part().qty_in_stock == 24
    assert movements_of(p) == before
    assert AuditLog.query.filter_by(action="stock_movement").count() == 0


def test_taking_exactly_all_stock_is_allowed(seeded):
    p = part()
    record_movement(p.id, "sale", 24)
    assert p.qty_in_stock == 0


@pytest.mark.parametrize("movement_type, qty", [
    ("sale", 0), ("restock", -3), ("usage", -1), ("adjust", 0), ("refund", 1), ("sale", 1.5),
])
def test_invalid_type_or_quantity_is_rejected(seeded, movement_type, qty):
    with pytest.raises(StockError):
        record_movement(part().id, movement_type, qty)
    assert part().qty_in_stock == 24


def test_unknown_part_is_rejected(seeded):
    with pytest.raises(StockError, match="Part not found"):
        record_movement(99999, "restock", 1)


# --- CSV import --------------------------------------------------------------
def csv_bytes(*rows, header="part_number,date,qty"):
    return ("\n".join([header, *rows]) + "\n").encode()


def test_import_valid_file_adds_sales_without_changing_stock(seeded):
    stock_before = {p.part_number: p.qty_in_stock for p in Part.query}
    result = stock_service.import_sales_csv(
        csv_bytes("BRK-2001,2026-01-05,2", "eng-1004,2026-01-06,4", "BRK-2001,2026-02-01,1"),
        user_id=1, filename="sales.csv",
    )

    assert result == {"imported": 3, "skipped": []}
    sales = StockMovement.query.filter_by(type="sale").order_by(StockMovement.date).all()
    assert [(s.part.part_number, s.qty) for s in sales] == [
        ("BRK-2001", -2), ("ENG-1004", -4), ("BRK-2001", -1)]
    assert sales[0].date == datetime(2026, 1, 5)
    db.session.expire_all()
    assert {p.part_number: p.qty_in_stock for p in Part.query} == stock_before
    log = AuditLog.query.filter_by(action="sales_import").one()
    assert '"imported": 3' in log.details


def test_import_skips_bad_rows_with_reasons(seeded):
    result = stock_service.import_sales_csv(csv_bytes(
        "BRK-2001,2026-01-05,2",      # line 2: valid
        "BRK-2001,05/01/2026,2",      # line 3: wrong date format
        "BRK-2001,2026-01-05,0",      # line 4: zero qty
        "BRK-2001,2026-01-05,two",    # line 5: not a number
        "BRK-2001,2026-01-05,-3",     # line 6: negative
        ",2026-01-05,1",              # line 7: missing part number
        "BRK-2001,2999-01-01,1",      # line 8: future date
        "BRK-2001,2026-01-05,2",      # line 9: duplicate of line 2
    ))

    assert result["imported"] == 1
    reasons = dict(result["skipped"])
    assert list(reasons) == [3, 4, 5, 6, 7, 8, 9]
    assert "YYYY-MM-DD" in reasons[3]
    assert "greater than zero" in reasons[4] and "greater than zero" in reasons[6]
    assert "not a whole number" in reasons[5]
    assert "Missing" in reasons[7]
    assert "future" in reasons[8]
    assert "Duplicate" in reasons[9]


def test_import_unknown_part_is_skipped(seeded):
    result = stock_service.import_sales_csv(csv_bytes("XYZ-0000,2026-01-05,1", "BRK-2001,2026-01-05,1"))
    assert result["imported"] == 1
    assert result["skipped"] == [(2, "Unknown part number 'XYZ-0000'.")]


def test_importing_same_file_twice_adds_nothing_new(seeded):
    data = csv_bytes("BRK-2001,2026-01-05,2", "ENG-1004,2026-01-06,4")
    stock_service.import_sales_csv(data)
    result = stock_service.import_sales_csv(data)
    assert result["imported"] == 0 and len(result["skipped"]) == 2
    assert StockMovement.query.filter_by(type="sale").count() == 2


def test_oversized_file_is_rejected(seeded):
    data = csv_bytes("BRK-2001,2026-01-05,2")
    data += b"#" * (MAX_CSV_BYTES - len(data) + 1)
    with pytest.raises(StockError, match="larger than 5 MB"):
        stock_service.import_sales_csv(data)
    assert StockMovement.query.filter_by(type="sale").count() == 0


@pytest.mark.parametrize("data, message", [
    (csv_bytes("BRK-2001,2026-01-05", header="part_number,date"), "Missing column"),
    (b"\xff\xfe\x00bad", "UTF-8"),
])
def test_unreadable_file_is_rejected(seeded, data, message):
    with pytest.raises(StockError, match=message):
        stock_service.import_sales_csv(data)


def test_excel_bom_and_header_case_are_accepted(seeded):
    data = b"\xef\xbb\xbf" + csv_bytes("BRK-2001,2026-01-05,2", header="Part_Number,Date,Qty")
    assert stock_service.import_sales_csv(data)["imported"] == 1
