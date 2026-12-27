"""Stock movement logic: the ONLY place where Part.qty_in_stock changes.

Every change to stock is recorded as a StockMovement row (project coding
rules). The ledger stores qty with a sign: negative for stock going out
(sale, usage), positive for stock coming in (restock); an adjust row can
be either.

This module also imports historical sales from a CSV file. Those rows are
history only (they happened before the current stock count was taken), so
they are saved as "sale" movements with is_historical=True, WITHOUT changing
qty_in_stock. They feed the demand forecast.

Stock balance rule (checked by tests/test_stock_invariant.py):
    part.qty_in_stock == ledger_balance(part.id)
    i.e. the sum of all NON-historical movements of the part.
"""
import csv
import io
from datetime import datetime

from app import db
from app.models import MOVEMENT_TYPES, Part, StockMovement, utcnow
from app.services.audit import log_action
from app.services.translation import t

# Movement types that take stock out (qty is entered positive, stored negative).
OUTGOING_TYPES = ("sale", "usage")

# Largest CSV file accepted by import_sales_csv (5 MB).
MAX_CSV_BYTES = 5 * 1024 * 1024

# Columns the sales CSV must have, in the order used by the sample template.
CSV_COLUMNS = ("part_number", "date", "qty")
CSV_DATE_FORMAT = "%Y-%m-%d"
CSV_NOTE = "Imported historical sale"

# Contents of the downloadable sample template.
SAMPLE_CSV = "part_number,date,qty\nBRK-2001,2026-01-05,2\nENG-1004,2026-01-05,4\nBRK-2001,2026-01-12,1\n"


class StockError(ValueError):
    """Raised when a stock movement is not allowed (the message is user-friendly)."""


def signed_delta(movement_type, qty):
    """Turn the quantity typed by the user into the signed change to stock.

    sale/usage: qty must be > 0 and is subtracted.
    restock:    qty must be > 0 and is added.
    adjust:     qty is already a signed correction and must not be 0.

    Raises:
        StockError: unknown type or invalid quantity.
    """
    if movement_type not in MOVEMENT_TYPES:
        raise StockError(f"Unknown movement type '{movement_type}'.")
    if not isinstance(qty, int) or isinstance(qty, bool):
        raise StockError("Quantity must be a whole number.")
    if movement_type == "adjust":
        if qty == 0:
            raise StockError("An adjustment cannot be zero.")
        return qty
    if qty <= 0:
        raise StockError("Quantity must be greater than zero.")
    return -qty if movement_type in OUTGOING_TYPES else qty


def record_movement(part_id, type, qty, diagnosis_id=None, note="", user_id=None, audit=True,
                    commit=True):
    """Record one stock movement and update the part's stock, in one transaction.

    Args:
        part_id: id of the Part.
        type: "sale", "usage", "restock" or "adjust".
        qty: for sale/usage/restock a positive quantity; for adjust a signed
            delta (e.g. -2 after finding two damaged items).
        diagnosis_id: the diagnosis a "usage" belongs to (optional).
        note: free-text note (optional).
        user_id: who recorded it, for the audit log.
        audit: write an audit_logs row (default). seed.py passes False for
            the opening stock, which is starter data, not a user action.
        commit: commit straight away (default). Pass False when the caller
            groups several movements into ONE transaction (for example
            confirming a diagnosis): the changes are only flushed, and on an
            error the CALLER must roll back, so nothing is half-saved.

    Returns:
        The saved StockMovement.

    Raises:
        StockError: invalid type/qty, unknown part, or the movement would
            make stock negative. Nothing is saved in that case (with
            commit=False: once the caller rolls back).
    """
    delta = signed_delta(type, qty)
    part = db.session.get(Part, part_id)
    if part is None:
        raise StockError("Part not found.")

    try:
        # One conditional UPDATE: the database adds the delta only if the
        # result stays >= 0. Doing it in SQL (not read-then-write in Python)
        # means two requests at the same time cannot both spend the same stock.
        result = db.session.execute(
            db.update(Part)
            .where(Part.id == part_id, Part.qty_in_stock + delta >= 0)
            .values(qty_in_stock=Part.qty_in_stock + delta)
        )
        if result.rowcount != 1:
            raise StockError(
                t("Not enough stock: {number} ({name}) has {stock} in stock, so {qty} cannot be taken out.",
                  number=part.part_number, name=part.name, stock=part.qty_in_stock, qty=abs(delta))
            )

        movement = StockMovement(
            part_id=part_id,
            type=type,
            qty=delta,
            diagnosis_id=diagnosis_id,
            note=(note or "").strip() or None,
        )
        db.session.add(movement)
        db.session.flush()  # assigns movement.id for the audit log
        if audit:
            log_action(
                user_id,
                "stock_movement",
                "part",
                part_id,
                {"movement_id": movement.id, "type": type, "qty": delta, "diagnosis_id": diagnosis_id},
                commit=False,
            )
        if commit:
            db.session.commit()
    except Exception:
        if commit:
            db.session.rollback()
        raise

    db.session.refresh(part)  # load the new qty_in_stock written by the UPDATE
    return movement


def ledger_balance(part_id):
    """Sum of the part's non-historical movements; always equals qty_in_stock.

    Historical sales (is_historical=True) are left out because they were
    recorded without changing stock (see the module docstring).
    """
    total = db.session.scalar(
        db.select(db.func.coalesce(db.func.sum(StockMovement.qty), 0))
        .where(StockMovement.part_id == part_id, StockMovement.is_historical.is_(False))
    )
    return int(total)


def movements_query(part_id=None, movement_type=None, date_from=None, date_to=None):
    """SELECT of movements newest first, optionally filtered (not paginated).

    Shared by the movements page and its CSV export. date_from / date_to are
    datetime.date values and are both inclusive.
    """
    stmt = db.select(StockMovement).order_by(StockMovement.date.desc(), StockMovement.id.desc())
    if part_id:
        stmt = stmt.where(StockMovement.part_id == part_id)
    if movement_type in MOVEMENT_TYPES:
        stmt = stmt.where(StockMovement.type == movement_type)
    if date_from:
        stmt = stmt.where(StockMovement.date >= datetime.combine(date_from, datetime.min.time()))
    if date_to:
        stmt = stmt.where(StockMovement.date <= datetime.combine(date_to, datetime.max.time()))
    return stmt


def search_movements(part_id=None, movement_type=None, date_from=None, date_to=None,
                     page=1, per_page=25):
    """One page of movements_query() (same filters). Returns a Pagination object."""
    stmt = movements_query(part_id, movement_type, date_from, date_to)
    return db.paginate(stmt, page=page, per_page=per_page, error_out=False)


# ---------------------------------------------------------------------------
# CSV import of historical sales
# ---------------------------------------------------------------------------
def _check_csv_row(row, parts_by_number, today):
    """Validate one CSV row.

    Returns:
        (part, date, qty) if the row is valid, otherwise a string reason.
    """
    number = (row.get("part_number") or "").strip().upper()
    raw_date = (row.get("date") or "").strip()
    raw_qty = (row.get("qty") or "").strip()

    if not number or not raw_date or not raw_qty:
        return "Missing part_number, date or qty."
    part = parts_by_number.get(number)
    if part is None:
        return f"Unknown part number '{number}'."
    try:
        sale_date = datetime.strptime(raw_date, CSV_DATE_FORMAT)
    except ValueError:
        return f"Date '{raw_date}' is not in YYYY-MM-DD format."
    if sale_date.date() > today:
        return f"Date {raw_date} is in the future."
    try:
        qty = int(raw_qty)
    except ValueError:
        return f"Quantity '{raw_qty}' is not a whole number."
    if qty <= 0:
        return "Quantity must be greater than zero."
    return part, sale_date, qty


def import_sales_csv(file_bytes, user_id=None, filename=""):
    """Import historical sales from CSV bytes (columns: part_number, date, qty).

    Valid rows are saved as "sale" movements dated on the given day, marked
    is_historical=True. Current stock is NOT changed, because these sales
    are history. A row identical
    to a sale already in the ledger (same part, date and qty, from an
    earlier import) is skipped so importing the same file twice does no harm.

    Args:
        file_bytes: the raw uploaded file.
        user_id: who imported it, for the audit log.
        filename: original file name, for the audit log.

    Returns:
        {"imported": int, "skipped": [(line number, reason), ...]}

    Raises:
        StockError: the whole file is rejected (too large, not UTF-8 text,
            or missing columns). Nothing is saved.
    """
    if len(file_bytes) > MAX_CSV_BYTES:
        raise StockError("The file is larger than 5 MB.")
    try:
        text = file_bytes.decode("utf-8-sig")  # utf-8-sig also strips an Excel BOM
    except UnicodeDecodeError:
        raise StockError("The file is not a UTF-8 text CSV file.")

    reader = csv.DictReader(io.StringIO(text))
    headers = [h.strip().lower() for h in (reader.fieldnames or [])]
    missing = [c for c in CSV_COLUMNS if c not in headers]
    if missing:
        raise StockError(f"Missing column(s): {', '.join(missing)}. "
                         f"The first row must be: {','.join(CSV_COLUMNS)}")
    reader.fieldnames = headers

    parts_by_number = {p.part_number.upper(): p for p in Part.query}
    # Existing sales as (part_id, date, qty) so duplicates can be spotted quickly.
    seen = set(
        tuple(row) for row in db.session.execute(
            db.select(StockMovement.part_id, StockMovement.date, StockMovement.qty)
            .where(StockMovement.type == "sale")
        )
    )
    today = utcnow().date()
    imported, skipped = 0, []

    try:
        # Line 1 is the header, so data rows start at line 2.
        for line_number, row in enumerate(reader, start=2):
            checked = _check_csv_row(row, parts_by_number, today)
            if isinstance(checked, str):
                skipped.append((line_number, checked))
                continue
            part, sale_date, qty = checked
            key = (part.id, sale_date, -qty)
            if key in seen:
                skipped.append((line_number, "Duplicate of a sale already recorded."))
                continue
            seen.add(key)
            db.session.add(StockMovement(part_id=part.id, type="sale", qty=-qty,
                                         date=sale_date, note=CSV_NOTE, is_historical=True))
            imported += 1

        log_action(user_id, "sales_import", "stock_movement", None,
                   {"file": filename, "imported": imported, "skipped": len(skipped)},
                   commit=False)
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    return {"imported": imported, "skipped": skipped}
