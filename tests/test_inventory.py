"""Tests for the inventory pages: parts list, part add/edit/delete, movements, alerts."""
import io

from app.models import AuditLog, Part, StockMovement

NEW_PART = {"part_number": "tst-0001", "name": "Test Wiper Blade", "category": "Electrical",
            "unit_price": "4.500", "opening_stock": "12", "reorder_point": "5",
            "lead_time_days": "3"}


def part(number):
    return Part.query.filter_by(part_number=number).one()


# --- Parts list ----------------------------------------------------------------
def test_parts_list_search_filter_and_status(tech_client):
    page = tech_client.get("/inventory?q=brake+pad").data.decode()
    assert "BRK-2001" in page and "BRK-2002" in page and "ENG-1001" not in page

    page = tech_client.get("/inventory?category=Cooling&status=low").data.decode()
    assert "COO-6003" in page and "COO-6001" not in page
    assert ">Low<" in page


def test_parts_list_sorting(tech_client):
    page = tech_client.get("/inventory?sort=unit_price&dir=desc").data.decode()
    assert page.index("ELE-3002") < page.index("TRN-4003")  # 85.000 before 68.000
    assert "ELE-3004" not in page  # 2.750 is near the end, so not on page 1


def test_parts_list_pagination(tech_client):
    assert b"Page 1 of 3" in tech_client.get("/inventory").data  # 41 parts, 20 per page
    assert b"Page 3 of 3" in tech_client.get("/inventory?page=3").data


def test_technician_is_read_only(tech_client):
    page = tech_client.get("/inventory").data
    assert b"Add part" not in page and b"bi-trash" not in page
    assert tech_client.get("/inventory/parts/new").status_code == 403
    pid = part("BRK-2001").id
    assert tech_client.post(f"/inventory/parts/{pid}/edit", data=NEW_PART).status_code == 403
    assert tech_client.post(f"/inventory/parts/{pid}/delete").status_code == 403


# --- Add / edit / delete ---------------------------------------------------------
def test_manager_adds_part_with_opening_stock_movement(manager_client):
    response = manager_client.post("/inventory/parts/new", data=NEW_PART, follow_redirects=True)
    assert b"Part TST-0001 added" in response.data

    p = part("TST-0001")
    assert p.qty_in_stock == 12
    opening = StockMovement.query.filter_by(part_id=p.id).one()
    assert (opening.type, opening.qty, opening.note) == ("adjust", 12, "Opening stock")
    assert AuditLog.query.filter_by(action="part_add", entity_id=p.id).count() == 1


def test_add_part_validation(manager_client):
    for change, message in [
        ({"part_number": "brk-2001"}, b"already in use"),
        ({"unit_price": "-1"}, b"Price cannot be negative"),
        ({"opening_stock": "-1"}, b"Stock cannot be negative"),
        ({"reorder_point": "-1"}, b"Reorder point cannot be negative"),
    ]:
        response = manager_client.post("/inventory/parts/new", data={**NEW_PART, **change})
        assert response.status_code == 200 and message in response.data
    assert Part.query.filter_by(part_number="TST-0001").count() == 0


def test_manager_edits_part_and_change_is_audited(manager_client):
    p = part("BRK-2001")
    data = {"part_number": "BRK-2001", "name": p.name, "category": p.category,
            "unit_price": "15.000", "reorder_point": "12", "lead_time_days": "5"}
    response = manager_client.post(f"/inventory/parts/{p.id}/edit", data=data, follow_redirects=True)
    assert b"Part BRK-2001 saved" in response.data
    assert float(p.unit_price) == 15.0 and p.reorder_point == 12 and p.qty_in_stock == 24
    log = AuditLog.query.filter_by(action="part_edit", entity_id=p.id).one()
    assert "reorder_point" in log.details and "name" not in log.details


def test_delete_blocked_when_part_has_movements(manager_client):
    p = part("BRK-2001")  # seed recorded its opening stock as a movement
    response = manager_client.post(f"/inventory/parts/{p.id}/delete", follow_redirects=True)
    assert b"cannot be deleted because it has 1 stock movement" in response.data
    assert Part.query.filter_by(part_number="BRK-2001").count() == 1


def test_delete_part_without_movements(manager_client):
    manager_client.post("/inventory/parts/new", data={**NEW_PART, "opening_stock": "0"})
    p = part("TST-0001")
    response = manager_client.post(f"/inventory/parts/{p.id}/delete", follow_redirects=True)
    assert b"Part TST-0001 deleted" in response.data
    assert Part.query.filter_by(part_number="TST-0001").count() == 0
    assert AuditLog.query.filter_by(action="part_delete").count() == 1


# --- Movements page --------------------------------------------------------------
def test_record_sale_through_form(manager_client):
    p = part("BRK-2001")
    response = manager_client.post("/inventory/movements", data={
        "part_id": p.id, "type": "sale", "qty": "3", "note": "walk-in"}, follow_redirects=True)
    assert b"Stock is now 21" in response.data
    assert p.qty_in_stock == 21


def test_sale_larger_than_stock_shows_error(manager_client):
    p = part("BRK-2001")
    response = manager_client.post("/inventory/movements", data={
        "part_id": p.id, "type": "sale", "qty": "99"})
    assert b"Not enough stock" in response.data
    assert p.qty_in_stock == 24


def test_movements_filter_by_type(manager_client):
    p = part("BRK-2001")
    manager_client.post("/inventory/movements", data={"part_id": p.id, "type": "restock", "qty": "5"})
    page = manager_client.get("/inventory/movements?filter_type=restock").data.decode()
    assert page.count(">restock<") == 1 and ">adjust<" not in page


def test_csv_upload_shows_counts_and_reasons(manager_client):
    data = b"part_number,date,qty\nBRK-2001,2026-01-05,2\nNOPE-1,2026-01-05,1\n"
    response = manager_client.post("/inventory/movements/import", data={
        "csv-file": (io.BytesIO(data), "sales.csv")}, content_type="multipart/form-data")
    assert b"1 imported" in response.data and b"1 skipped" in response.data
    assert b"Unknown part number" in response.data


def test_csv_upload_rejects_non_csv(manager_client):
    response = manager_client.post("/inventory/movements/import", data={
        "csv-file": (io.BytesIO(b"x"), "sales.xlsx")}, content_type="multipart/form-data")
    assert b"Only .csv files" in response.data


def test_sample_csv_download(manager_client):
    response = manager_client.get("/inventory/movements/sample.csv")
    assert response.mimetype == "text/csv"
    assert response.data.startswith(b"part_number,date,qty")


# --- Alerts and navbar badge -------------------------------------------------------
def test_alerts_sorted_by_shortfall(tech_client):
    page = tech_client.get("/inventory/alerts").data.decode()
    # FUE-7002 is 4 below, BRK-2004 5 below, ELE-3003 at its reorder point.
    assert page.index("BRK-2004") < page.index("FUE-7002") < page.index("ELE-3003")
    assert "ENG-1001" not in page
    assert "Restock" not in page  # technicians are read-only


def test_navbar_badge_shows_low_stock_count_to_manager(manager_client):
    assert b"5<span class=\"visually-hidden\"> low-stock parts" in manager_client.get("/dashboard").data


def test_navbar_badge_hidden_from_technician(tech_client):
    assert b"low-stock parts" not in tech_client.get("/dashboard").data
