"""Parts inventory logic: searching, filtering, sorting and add/edit/delete.

Stock levels are never edited here. A new part starts at 0 and its opening
stock is recorded through stock_service.record_movement (project rule:
every stock change goes through a stock_movements row).
"""
from app import db
from app.models import Part, StockMovement
from app.services import stock_service
from app.services.audit import log_action

# Status shown as a badge on the parts table.
#   Out: nothing in stock.   Low: 1..reorder_point.   OK: above reorder point.
STATUSES = ("ok", "low", "out")

# Columns the parts table can be sorted by (URL value -> model column).
SORT_COLUMNS = {
    "part_number": Part.part_number,
    "name": Part.name,
    "category": Part.category,
    "unit_price": Part.unit_price,
    "qty_in_stock": Part.qty_in_stock,
    "reorder_point": Part.reorder_point,
}

# Fields a manager may edit on a part (qty_in_stock is deliberately missing).
EDITABLE_FIELDS = ("part_number", "name", "category", "unit_price", "reorder_point", "lead_time_days")


class InventoryError(ValueError):
    """Raised when a part change is not allowed (the message is user-friendly)."""


def part_status(part):
    """Return "out", "low" or "ok" for one part (same rules as the SQL filter)."""
    if part.qty_in_stock <= 0:
        return "out"
    if part.qty_in_stock <= part.reorder_point:
        return "low"
    return "ok"


def categories():
    """Sorted list of distinct part categories (for filters and the form)."""
    return list(db.session.scalars(db.select(Part.category).distinct().order_by(Part.category)))


def parts_query(query="", category="", status="", sort="part_number", direction="asc"):
    """SELECT of the parts matching the search and filters, sorted (not paginated).

    Shared by the parts page (search_parts) and its CSV export, so both
    always apply the same filters.

    Args:
        query: text matched against part number or name (case-insensitive).
        category: exact category, or "" for all.
        status: "ok", "low", "out" or "" for all.
        sort: a key of SORT_COLUMNS (anything else falls back to part_number).
        direction: "asc" or "desc".
    """
    stmt = db.select(Part)

    query = (query or "").strip()
    if query:
        like = f"%{query}%"
        stmt = stmt.where(db.or_(Part.name.ilike(like), Part.part_number.ilike(like)))
    if category:
        stmt = stmt.where(Part.category == category)
    if status == "out":
        stmt = stmt.where(Part.qty_in_stock <= 0)
    elif status == "low":
        stmt = stmt.where(Part.qty_in_stock > 0, Part.qty_in_stock <= Part.reorder_point)
    elif status == "ok":
        stmt = stmt.where(Part.qty_in_stock > Part.reorder_point, Part.qty_in_stock > 0)

    column = SORT_COLUMNS.get(sort, Part.part_number)
    order = column.desc() if direction == "desc" else column.asc()
    # Part number as a tie-breaker keeps the order stable between pages.
    return stmt.order_by(order, Part.part_number.asc())


def search_parts(query="", category="", status="", sort="part_number", direction="asc",
                 page=1, per_page=20):
    """One page of parts_query() (same arguments). Returns a Pagination object."""
    stmt = parts_query(query, category, status, sort, direction)
    return db.paginate(stmt, page=page, per_page=per_page, error_out=False)


def low_stock_parts():
    """Parts at or below their reorder point, the furthest below first."""
    shortfall = Part.reorder_point - Part.qty_in_stock
    return db.session.scalars(
        db.select(Part)
        .where(Part.qty_in_stock <= Part.reorder_point)
        .order_by(shortfall.desc(), Part.part_number)
    ).all()


def low_stock_count():
    """How many parts are at or below their reorder point (navbar badge)."""
    return db.session.scalar(
        db.select(db.func.count(Part.id)).where(Part.qty_in_stock <= Part.reorder_point)
    )


def part_number_taken(part_number, exclude_id=None):
    """True if another part already uses this part number (case-insensitive)."""
    stmt = db.select(Part.id).where(db.func.upper(Part.part_number) == part_number.strip().upper())
    if exclude_id is not None:
        stmt = stmt.where(Part.id != exclude_id)
    return db.session.scalar(stmt) is not None


def _clean(data):
    """Tidy form values before saving: trim text, upper-case the part number."""
    data = dict(data)
    data["part_number"] = data["part_number"].strip().upper()
    data["name"] = data["name"].strip()
    data["category"] = data["category"].strip()
    return data


def _validate(data, exclude_id=None):
    """Business rules shared by add and edit (the form checks these too)."""
    if part_number_taken(data["part_number"], exclude_id):
        raise InventoryError(f"Part number {data['part_number']} is already in use.")
    if data["unit_price"] < 0:
        raise InventoryError("Price cannot be negative.")
    if data["reorder_point"] < 0 or data["lead_time_days"] < 0:
        raise InventoryError("Reorder point and lead time cannot be negative.")


def add_part(data, opening_stock, user_id):
    """Create a part, then record its opening stock as an "adjust" movement.

    Args:
        data: dict with the EDITABLE_FIELDS.
        opening_stock: starting quantity (>= 0).
        user_id: the manager adding it, for the audit log.

    Returns:
        The new Part.
    """
    data = _clean(data)
    _validate(data)
    if opening_stock < 0:
        raise InventoryError("Opening stock cannot be negative.")

    part = Part(qty_in_stock=0, **{f: data[f] for f in EDITABLE_FIELDS})
    db.session.add(part)
    db.session.flush()  # assigns part.id
    log_action(user_id, "part_add", "part", part.id,
               {f: data[f] for f in EDITABLE_FIELDS} | {"opening_stock": opening_stock},
               commit=False)
    db.session.commit()

    if opening_stock > 0:
        stock_service.record_movement(part.id, "adjust", opening_stock,
                                      note="Opening stock", user_id=user_id)
    return part


def update_part(part, data, user_id):
    """Save edits to a part and audit-log which fields changed (old -> new)."""
    data = _clean(data)
    _validate(data, exclude_id=part.id)

    changes = {}
    for field in EDITABLE_FIELDS:
        old, new = getattr(part, field), data[field]
        if old != new:
            changes[field] = [old, new]
            setattr(part, field, new)

    if changes:
        log_action(user_id, "part_edit", "part", part.id, changes, commit=False)
        db.session.commit()
    return changes


def delete_part(part, user_id):
    """Delete a part that has no stock history.

    Raises:
        InventoryError: the part has stock movements (deleting it would
            break the sales history the forecast is built from).
    """
    count = db.session.scalar(
        db.select(db.func.count(StockMovement.id)).where(StockMovement.part_id == part.id)
    )
    if count:
        raise InventoryError(
            f"{part.part_number} cannot be deleted because it has {count} stock "
            f"movement(s). Its history is needed for reports and forecasts."
        )
    log_action(user_id, "part_delete", "part", part.id,
               {"part_number": part.part_number, "name": part.name}, commit=False)
    db.session.delete(part)
    db.session.commit()
