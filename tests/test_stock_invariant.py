"""The stock balance rule: qty_in_stock == sum of the part's NON-historical movements.

Historical sales (carparts history and CSV imports) are stored with
is_historical=True and never changed stock, so ledger_balance() leaves
them out. These tests check the rule holds for every part after seeding,
with and without the history, and after normal stock movements.
"""
import os
from datetime import date

import pandas as pd
import pytest

import seed
from app import db
from app.models import Part, StockMovement
from app.services import sales_history, stock_service


@pytest.fixture
def seeded_with_history(app, tmp_path, monkeypatch):
    """Seed data plus the carparts sales history (needs ml/prepare_sales_data.py output)."""
    if not os.path.exists(sales_history.HISTORY_CSV):
        pytest.skip("sales_history.csv missing: run ml/prepare_sales_data.py")
    monkeypatch.setattr(seed, "SYMPTOM_VOCAB_PATH", str(tmp_path / "symptom_vocab.json"))
    seed.seed(with_sales_history=True, with_forecast=False)
    return app


def assert_invariant():
    for part in Part.query:
        assert stock_service.ledger_balance(part.id) == part.qty_in_stock, part.part_number


def test_seed_opening_stock_matches_every_part(seeded):
    assert_invariant()
    for number, *_rest in seed.PARTS:
        part = Part.query.filter_by(part_number=number).one()
        opening = StockMovement.query.filter_by(part_id=part.id, note="Opening stock").one()
        assert opening.type == "adjust" and opening.qty == part.qty_in_stock
        assert opening.is_historical is False


def test_invariant_holds_with_sales_history(seeded_with_history):
    historical = StockMovement.query.filter_by(is_historical=True)
    assert historical.count() > 0
    assert {m.type for m in historical} == {"sale"}
    assert all(m.qty < 0 for m in historical)
    # The plain sum of ALL movements no longer equals stock (history is extra demand) ...
    part = Part.query.filter_by(part_number="ENG-1004").one()
    assert sum(m.qty for m in part.movements) < part.qty_in_stock
    # ... but the ledger balance, which excludes historical rows, does.
    assert_invariant()


def test_invariant_holds_after_movements_and_csv_import(seeded):
    part = Part.query.filter_by(part_number="BRK-2001").one()
    stock_service.record_movement(part.id, "sale", 3)
    stock_service.record_movement(part.id, "restock", 10)
    stock_service.import_sales_csv(b"part_number,date,qty\nBRK-2001,2026-01-05,2\n")
    assert StockMovement.query.filter_by(is_historical=True).count() == 1
    assert_invariant()


def test_history_import_is_idempotent_and_keeps_stock(seeded_with_history):
    stock_before = {p.part_number: p.qty_in_stock for p in Part.query}
    count_before = StockMovement.query.filter_by(is_historical=True).count()

    inserted = sales_history.import_sales_history()

    db.session.expire_all()
    assert inserted == count_before
    assert StockMovement.query.filter_by(is_historical=True).count() == count_before
    assert {p.part_number: p.qty_in_stock for p in Part.query} == stock_before


def test_history_ends_in_the_month_before_today():
    months = sales_history.history_months(51, date(2026, 11, 2))
    assert str(months[0].date()) == "2022-08-01"
    assert str(months[-1].date()) == "2026-10-01"
    # Movements are dated mid-month, all before the current month.
    rows = sales_history.history_movements(date(2026, 11, 2))
    assert rows["date"].max() < pd.Timestamp("2026-11-01")
    assert (rows["date"].dt.day == sales_history.SALE_DAY).all()
    assert (rows["qty"] < 0).all()
