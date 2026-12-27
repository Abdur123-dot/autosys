"""Routes for the inventory pages.

Technicians may view the parts list and alerts (read-only); adding,
editing and deleting parts and everything to do with stock movements is
manager-only (see the user roles). The routes only read the request, call
inventory_service / stock_service and choose a template.
"""
from datetime import date

from flask import Response, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from wtforms.fields.choices import SelectChoice

from app import db
from app.auth.decorators import role_required
from app.inventory import bp
from app.inventory.forms import ImportForm, MovementForm, PartForm
from app.models import MOVEMENT_TYPES, Part
from app.services import export_service, inventory_service, reorder, stock_service
from app.services.inventory_service import InventoryError
from app.services.stock_service import StockError


@bp.app_context_processor
def inject_low_stock_count():
    """Give every template the low-stock count for the managers' navbar badge."""
    if current_user.is_authenticated and current_user.is_manager:
        return {"low_stock_count": inventory_service.low_stock_count()}
    return {"low_stock_count": None}


@bp.errorhandler(413)
def upload_too_large(error):
    """Uploads bigger than MAX_CONTENT_LENGTH are stopped before they reach the view."""
    flash("The file is larger than 5 MB and was not imported.", "danger")
    return redirect(url_for("inventory.movements"))


# ---------------------------------------------------------------------------
# Parts
# ---------------------------------------------------------------------------
def _parts_args():
    """Search, filter and sort values from the query string (page and export share them)."""
    return {
        "q": request.args.get("q", "").strip(),
        "category": request.args.get("category", ""),
        "status": request.args.get("status", ""),
        "sort": request.args.get("sort", "part_number"),
        "dir": "desc" if request.args.get("dir") == "desc" else "asc",
    }


@bp.route("")
@login_required
def index():
    """Parts list with search, filters, sorting and pagination (read-only for technicians)."""
    args = _parts_args()
    pagination = inventory_service.search_parts(
        args["q"], args["category"], args["status"], args["sort"], args["dir"],
        page=request.args.get("page", 1, type=int),
    )
    return render_template(
        "inventory/index.html",
        pagination=pagination,
        args=args,
        categories=inventory_service.categories(),
        status_of=inventory_service.part_status,
    )


@bp.route("/export.csv")
@login_required
def export_parts():
    """Download the parts list as CSV, with the same search, filters and sort as the page."""
    args = _parts_args()
    return export_service.csv_download(
        export_service.parts_csv(args["q"], args["category"], args["status"], args["sort"], args["dir"]),
        "parts")


@bp.route("/parts/new", methods=["GET", "POST"])
@login_required
@role_required("manager")
def add_part():
    """Manager-only: add a part with its opening stock."""
    form = PartForm()
    if form.validate_on_submit():
        try:
            part = inventory_service.add_part(
                form.part_data(),
                form.opening_stock.data or 0,
                current_user.id,
            )
        except (InventoryError, StockError) as error:
            flash(str(error), "danger")
        else:
            flash(f"Part {part.part_number} added.", "success")
            return redirect(url_for("inventory.index", q=part.part_number))
    return render_template("inventory/part_form.html", form=form, part=None)


@bp.route("/parts/<int:part_id>/edit", methods=["GET", "POST"])
@login_required
@role_required("manager")
def edit_part(part_id):
    """Manager-only: edit a part's details (not its stock level)."""
    part = db.get_or_404(Part, part_id)
    form = PartForm(obj=part, part_id=part.id)
    if form.validate_on_submit():
        try:
            changes = inventory_service.update_part(part, form.part_data(), current_user.id)
        except InventoryError as error:
            flash(str(error), "danger")
        else:
            flash(f"Part {part.part_number} saved." if changes else "No changes to save.",
                  "success" if changes else "info")
            return redirect(url_for("inventory.index", q=part.part_number))
    return render_template("inventory/part_form.html", form=form, part=part)


@bp.route("/parts/<int:part_id>/delete", methods=["POST"])
@login_required
@role_required("manager")
def delete_part(part_id):
    """Manager-only: delete a part, unless it has stock movements."""
    part = db.get_or_404(Part, part_id)
    number = part.part_number
    try:
        inventory_service.delete_part(part, current_user.id)
    except InventoryError as error:
        flash(str(error), "warning")
    else:
        flash(f"Part {number} deleted.", "success")
    return redirect(url_for("inventory.index"))


# ---------------------------------------------------------------------------
# Stock movements (manager only)
# ---------------------------------------------------------------------------
def _parse_date(value):
    """Turn a YYYY-MM-DD query-string value into a date (None if blank/invalid)."""
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _movement_form():
    """MovementForm with the part list filled in (and pre-selected from ?part_id=)."""
    form = MovementForm()
    parts = Part.query.order_by(Part.part_number).all()
    form.part_id.choices = [SelectChoice(0, "Choose a part...")] + [
        SelectChoice(p.id, f"{p.part_number} · {p.name} (stock {p.qty_in_stock})") for p in parts
    ]
    if request.method == "GET":
        form.part_id.data = request.args.get("part_id", 0, type=int)
        if request.args.get("type") in ("sale", "restock", "adjust"):
            form.type.data = request.args["type"]
    return form


def _movement_filters():
    """History filters from the query string (the page and its export share them)."""
    return {
        "part_id": request.args.get("filter_part", 0, type=int),
        "type": request.args.get("filter_type", ""),
        "date_from": _parse_date(request.args.get("date_from", "")),
        "date_to": _parse_date(request.args.get("date_to", "")),
    }


def _render_movements(form, import_form, import_result=None):
    """Draw the movements page: record form, CSV import and the filtered history."""
    filters = _movement_filters()
    pagination = stock_service.search_movements(
        filters["part_id"], filters["type"], filters["date_from"], filters["date_to"],
        page=request.args.get("page", 1, type=int),
    )
    return render_template(
        "inventory/movements.html",
        form=form,
        import_form=import_form,
        import_result=import_result,
        pagination=pagination,
        filters=filters,
        parts=Part.query.order_by(Part.part_number).all(),
        movement_types=MOVEMENT_TYPES,
        max_csv_mb=stock_service.MAX_CSV_BYTES // (1024 * 1024),
    )


@bp.route("/movements", methods=["GET", "POST"])
@login_required
@role_required("manager")
def movements():
    """Manager-only: record a sale, restock or adjustment and list recent movements."""
    form = _movement_form()
    if form.validate_on_submit():
        try:
            movement = stock_service.record_movement(
                form.part_id.data, form.type.data, form.qty.data,
                note=form.note.data, user_id=current_user.id,
            )
        except StockError as error:
            flash(str(error), "danger")
        else:
            part = movement.part
            flash(f"Recorded {movement.type} of {abs(movement.qty)} × {part.part_number}. "
                  f"Stock is now {part.qty_in_stock}.", "success")
            return redirect(url_for("inventory.movements"))
    return _render_movements(form, ImportForm(prefix="csv"))


@bp.route("/movements/import", methods=["POST"])
@login_required
@role_required("manager")
def import_sales():
    """Manager-only: import historical sales from a CSV file (stock is not changed)."""
    import_form = ImportForm(prefix="csv")
    result = None
    if import_form.validate_on_submit():
        upload = import_form.file.data
        try:
            result = stock_service.import_sales_csv(
                upload.read(), user_id=current_user.id, filename=upload.filename
            )
        except StockError as error:
            flash(f"Import rejected: {error}", "danger")
        else:
            flash(f"Imported {result['imported']} sale(s); skipped {len(result['skipped'])} row(s).",
                  "success" if result["imported"] else "warning")
    return _render_movements(_movement_form(), import_form, result)


@bp.route("/movements/export.csv")
@login_required
@role_required("manager")
def export_movements():
    """Download the stock movements as CSV, with the same filters as the history table."""
    f = _movement_filters()
    return export_service.csv_download(
        export_service.movements_csv(f["part_id"], f["type"], f["date_from"], f["date_to"]),
        "stock_movements")


@bp.route("/movements/sample.csv")
@login_required
@role_required("manager")
def sample_csv():
    """Download a small example of the sales CSV format."""
    return Response(
        stock_service.SAMPLE_CSV,
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=sales_import_template.csv"},
    )


# ---------------------------------------------------------------------------
# Alerts
# ---------------------------------------------------------------------------
@bp.route("/alerts")
@login_required
def alerts():
    """Parts at or below their reorder point, furthest below first (read-only for technicians).

    The suggested order qty comes from the stored forecast (blank for parts without one).
    """
    parts = inventory_service.low_stock_parts()
    return render_template(
        "inventory/alerts.html",
        parts=parts,
        status_of=inventory_service.part_status,
        suggested=reorder.suggested_orders(parts),
    )
