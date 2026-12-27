"""Historical sales from the public "carparts" dataset, as stock movements.

ml/prepare_sales_data.py picks 30 carparts series and maps each onto a
seeded part, writing ml/data/processed/sales_history.csv (one row per part
per month, with month_index 0 = the first month). This module turns that
file into "sale" stock movements so the forecasting module has about four
years of demand history to learn from.

How the history is stored (and why the stock balance still adds up):
    - Each non-zero month becomes ONE "sale" movement dated on the 15th,
      with a negative qty (the normal sign for stock going out).
    - The rows have is_historical=True and the note HISTORY_NOTE. They
      happened before the current stock count, so qty_in_stock is NOT
      changed and stock_service.ledger_balance() leaves them out.
    - The dates are shifted so the history always ends in the month before
      the import (see history_months), keeping the same month-to-month
      sequence of values as the original data.

import_sales_history() first deletes earlier rows with HISTORY_NOTE, so it
can be run any number of times (seed.py calls it on every reseed).
"""
import os
from datetime import date

import pandas as pd

from app import db
from app.models import Part, StockMovement
from app.services.audit import log_action

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
HISTORY_CSV = os.path.join(BASE_DIR, "ml", "data", "processed", "sales_history.csv")

# Note on every imported row; also how the import finds its own earlier rows.
HISTORY_NOTE = "Historical sale (carparts dataset)"
# Day of the month the monthly total is dated on (mid-month, so time zones
# or month-end rounding can never push it into the next month).
SALE_DAY = 15


def history_months(n_months, today=None):
    """First days of the n_months months that end in the month before `today`.

    Example: today = 2026-11-02 and n_months = 3 -> 2026-08-01, 2026-09-01,
    2026-10-01. The original dataset months (Jan 1998 - Mar 2002) are moved
    by a whole number of months, so the order of the values is unchanged.
    """
    today = today or date.today()
    last = pd.Timestamp(today.year, today.month, 1) - pd.DateOffset(months=1)
    return pd.date_range(end=last, periods=n_months, freq="MS")


def history_end():
    """Date of the latest imported historical sale, or None if none is imported."""
    return db.session.scalar(
        db.select(db.func.max(StockMovement.date)).where(
            StockMovement.is_historical.is_(True), StockMovement.note == HISTORY_NOTE))


def history_is_stale(today=None):
    """True if the imported history stops before last month.

    The demo history is the carparts dataset moved so it ends last month. As
    the calendar moves on, the months after it would count as zero demand
    and pull the forecasts down (this happened in December 2026). `flask
    shift-history` moves it forward again.
    """
    end = history_end()
    if end is None:
        return False
    last_month = history_months(1, today)[0]
    return pd.Timestamp(end.year, end.month, 1) < last_month


def load_history(path=HISTORY_CSV):
    """Read sales_history.csv (part_number, month_index, source_month, qty)."""
    return pd.read_csv(path)


def history_movements(today=None, path=HISTORY_CSV):
    """The history as movement-shaped rows: part_number, date, type, qty.

    qty is negative (stock going out), zero months are dropped. The same
    rows are used by the import below and by ml/evaluate_forecast.py, so
    the evaluation sees exactly the demand that is in the database.
    """
    history = load_history(path)
    months = history_months(int(history["month_index"].max()) + 1, today)
    rows = history[history["qty"] > 0].copy()
    rows["date"] = months[rows["month_index"].to_numpy()] + pd.Timedelta(days=SALE_DAY - 1)
    rows["type"] = "sale"
    rows["qty"] = -rows["qty"].astype(int)
    return rows[["part_number", "date", "type", "qty"]].reset_index(drop=True)


def import_sales_history(today=None, user_id=None, path=HISTORY_CSV):
    """Replace the carparts history in stock_movements (safe to run again).

    Returns:
        Number of movements inserted.

    Raises:
        FileNotFoundError: sales_history.csv is missing (run
            ml/prepare_sales_data.py first).
        ValueError: the file names a part that is not in the parts table.
    """
    rows = history_movements(today, path)
    parts = {p.part_number: p.id for p in Part.query}
    unknown = sorted(set(rows["part_number"]) - set(parts))
    if unknown:
        raise ValueError(f"Unknown part numbers in {path}: {', '.join(unknown)}")

    try:
        # Delete the previous import first, so running this twice does not
        # double the history.
        db.session.execute(
            db.delete(StockMovement).where(
                StockMovement.is_historical.is_(True), StockMovement.note == HISTORY_NOTE
            )
        )
        db.session.add_all(
            StockMovement(
                part_id=parts[row.part_number],
                type="sale",
                qty=int(row.qty),
                date=row.date.to_pydatetime(),
                note=HISTORY_NOTE,
                is_historical=True,
            )
            for row in rows.itertuples()
        )
        log_action(user_id, "sales_history_import", "stock_movement", None,
                   {"rows": len(rows), "parts": rows["part_number"].nunique()}, commit=False)
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return len(rows)
