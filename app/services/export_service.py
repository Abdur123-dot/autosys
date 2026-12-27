"""CSV exports of the parts list, stock movements and diagnosis history.

Each export takes the SAME filters as its page and uses the same query
(inventory_service.parts_query, stock_service.movements_query,
diagnosis_service.diagnoses_query), so the file holds exactly what the page
lists, on every page of results, not only the visible one.

The diagnosis export holds vehicle details only; there is no customer data
in the database (project rule).
"""
import csv
import io

from flask import Response

from app import db
from app.models import utcnow
from app.services import confirmation_service, diagnosis_service, inventory_service, stock_service

# A spreadsheet treats a cell starting with one of these as a formula, so a
# note such as "=HYPERLINK(...)" could run when the file is opened in Excel.
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value):
    """Return a value that is safe to put in a CSV cell.

    Text starting with a formula character gets a leading apostrophe, which
    spreadsheets show as plain text. Numbers are left alone (a negative qty
    stays a number), and None becomes an empty cell.
    """
    if value is None:
        return ""
    if isinstance(value, str) and value.startswith(FORMULA_STARTS):
        return "'" + value
    return value


def to_csv(header, rows):
    """Build CSV text from a header row and an iterable of rows."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    for row in rows:
        writer.writerow([safe_cell(v) for v in row])
    return out.getvalue()


def csv_download(text, basename):
    """A download response for CSV text, named e.g. parts_20261129.csv."""
    filename = f"{basename}_{utcnow():%Y%m%d}.csv"
    return Response(text, mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={filename}"})


def parts_csv(query="", category="", status="", sort="part_number", direction="asc"):
    """The parts list with the page's search, filters and sort order."""
    parts = db.session.scalars(
        inventory_service.parts_query(query, category, status, sort, direction)).all()
    header = ["part_number", "name", "category", "unit_price_omr", "qty_in_stock",
              "reorder_point", "lead_time_days", "status"]
    rows = ([p.part_number, p.name, p.category, f"{p.unit_price:.3f}", p.qty_in_stock,
             p.reorder_point, p.lead_time_days, inventory_service.part_status(p)] for p in parts)
    return to_csv(header, rows)


def movements_csv(part_id=None, movement_type=None, date_from=None, date_to=None):
    """Stock movements with the page's filters, newest first.

    qty keeps its sign (negative = stock out). is_historical marks imported
    past sales that did not change the stock count.
    """
    movements = db.session.scalars(
        stock_service.movements_query(part_id, movement_type, date_from, date_to)).all()
    header = ["date", "part_number", "part_name", "type", "qty", "is_historical",
              "diagnosis_id", "note"]
    rows = ([m.date.strftime("%Y-%m-%d %H:%M:%S"), m.part.part_number, m.part.name, m.type,
             m.qty, int(m.is_historical), m.diagnosis_id, m.note] for m in movements)
    return to_csv(header, rows)


def diagnoses_csv(query="", make="", fault_id=None, status=""):
    """Diagnosis history with the page's search and filters, newest first."""
    diagnoses = db.session.scalars(
        diagnosis_service.diagnoses_query(query, make, fault_id, status)).all()
    header = ["diagnosis_id", "created_at", "make", "model", "year", "mileage_km", "symptoms",
              "predicted_fault", "confidence", "confirmed_fault", "matches_prediction",
              "parts_used", "technician"]

    def row(d):
        confirmed = d.confirmed_fault
        parts = confirmation_service.parts_used(d)
        return [
            d.id, d.created_at.strftime("%Y-%m-%d %H:%M:%S"), d.make, d.model, d.year, d.mileage,
            ";".join(sorted(s.code for s in d.symptoms)),
            d.predicted_fault.name if d.predicted_fault else None,
            f"{d.confidence:.3f}" if d.confidence is not None else None,
            confirmed.name if confirmed else None,
            (int(d.confirmed_fault_id == d.predicted_fault_id) if confirmed else None),
            ";".join(f"{part.part_number} x{qty}" for part, qty in parts),
            d.user.name,
        ]

    return to_csv(header, (row(d) for d in diagnoses))
