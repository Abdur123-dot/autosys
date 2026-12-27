"""Tests for the dashboard: dashboard_service figures and both role views."""
import json
from datetime import date, datetime, timedelta

from app import db
from app.models import Diagnosis, FaultCategory, Forecast, Part, User
from app.services import dashboard_service, stock_service

# A fixed "now" so week boundaries are predictable: Thursday 26 Nov 2026, 10:00.
NOW = datetime(2026, 11, 26, 10, 0)


# --- helpers -----------------------------------------------------------------
def fault(name):
    return FaultCategory.query.filter_by(name=name).one()


def user(email):
    return User.query.filter_by(email=email).one()


def add_diagnosis(user_email, predicted, confirmed=None, created_at=NOW):
    """A saved diagnosis without running the model (the dashboard only reads rows)."""
    d = Diagnosis(user_id=user(user_email).id, make="Toyota", model="Corolla", year=2018,
                  mileage=85000, predicted_fault_id=fault(predicted).id, confidence=0.8,
                  confirmed_fault_id=fault(confirmed).id if confirmed else None,
                  created_at=created_at)
    db.session.add(d)
    db.session.commit()
    return d


def dashboard_json(page):
    """The chart data the manager dashboard embeds for Chart.js."""
    start = page.index('id="dashboard-data">') + len('id="dashboard-data">')
    return json.loads(page[start:page.index("</script>", start)])


# --- service -----------------------------------------------------------------
def test_week_starts_on_monday():
    assert dashboard_service.week_start(NOW) == datetime(2026, 11, 23)            # Thu -> Mon
    assert dashboard_service.week_start(datetime(2026, 11, 23, 0, 0)) == datetime(2026, 11, 23)
    assert dashboard_service.week_start(datetime(2026, 11, 29, 23, 59)) == datetime(2026, 11, 23)  # Sun
    assert dashboard_service.week_start(datetime(2026, 11, 30, 9)) == datetime(2026, 11, 30)


def test_manager_cards_count_parts_low_stock_and_this_week(seeded):
    add_diagnosis("tech@autosys.local", "Brakes", created_at=NOW)
    add_diagnosis("tech@autosys.local", "Brakes", created_at=datetime(2026, 11, 23, 0, 5))  # Monday
    add_diagnosis("tech@autosys.local", "Brakes", created_at=datetime(2026, 11, 22, 23, 59))  # last Sunday
    cards = dashboard_service.manager_cards(now=NOW)
    assert cards["total_parts"] == Part.query.count()
    assert cards["low_stock"] == sum(p.is_low_stock for p in Part.query)
    assert cards["diagnoses_this_week"] == 2


def test_agreement_rate_uses_confirmed_diagnoses_only(seeded):
    assert dashboard_service.agreement_rate() == (None, 0)  # nothing confirmed yet
    add_diagnosis("tech@autosys.local", "Brakes", "Brakes")
    add_diagnosis("tech@autosys.local", "Brakes", "Brakes")
    add_diagnosis("tech@autosys.local", "Brakes", "Electrical")
    add_diagnosis("tech@autosys.local", "Brakes")  # unconfirmed: not counted
    rate, confirmed = dashboard_service.agreement_rate()
    assert confirmed == 3 and rate == 2 / 3


def test_fault_distribution_prefers_the_confirmed_fault(seeded):
    add_diagnosis("tech@autosys.local", "Brakes")                  # counts as Brakes
    add_diagnosis("tech@autosys.local", "Brakes", "Electrical")   # counts as Electrical
    add_diagnosis("tech@autosys.local", "Electrical")             # counts as Electrical
    dist = dashboard_service.fault_distribution()
    assert dist == {"labels": ["Electrical", "Brakes"], "counts": [2, 1]}


def test_diagnoses_per_week_fills_empty_weeks(seeded):
    add_diagnosis("tech@autosys.local", "Brakes", created_at=NOW)
    add_diagnosis("tech@autosys.local", "Brakes", created_at=NOW - timedelta(weeks=2))
    add_diagnosis("tech@autosys.local", "Brakes", created_at=NOW - timedelta(weeks=2, hours=1))
    add_diagnosis("tech@autosys.local", "Brakes", created_at=NOW - timedelta(weeks=9))  # too old
    weeks = dashboard_service.diagnoses_per_week(now=NOW)
    assert len(weeks["labels"]) == dashboard_service.WEEKS_SHOWN == 8
    assert weeks["labels"][-1] == "23 Nov"  # this week's Monday, last
    assert weeks["counts"] == [0, 0, 0, 0, 0, 2, 0, 1]


def test_top_forecast_parts_ranked_by_3_month_total(seeded):
    parts = Part.query.order_by(Part.part_number).limit(7).all()
    for rank, part in enumerate(parts):
        for month in range(3):
            db.session.add(Forecast(part_id=part.id, model_name="Naive",
                                    period=date(2026, 12 + month, 1) if month == 0 else date(2027, month, 1),
                                    predicted_qty=float(rank), lower=0, upper=rank + 1))
    db.session.commit()
    top = dashboard_service.top_forecast_parts()
    assert len(top["labels"]) == 5
    assert top["labels"][0].startswith(parts[6].part_number)  # highest rank = biggest forecast
    assert top["totals"] == [18.0, 15.0, 12.0, 9.0, 6.0]


def test_urgent_low_stock_is_furthest_below_first(seeded):
    rows, total = dashboard_service.urgent_low_stock()
    low = [p for p in Part.query if p.is_low_stock]
    assert total == len(low)
    shortfalls = [p.reorder_point - p.qty_in_stock for p, _ in rows]
    assert shortfalls == sorted(shortfalls, reverse=True)
    assert all(suggested is None for _, suggested in rows)  # no forecasts stored in this test DB


# --- pages -------------------------------------------------------------------
def test_manager_dashboard_empty_states(manager_client):
    page = manager_client.get("/dashboard").get_data(as_text=True)
    assert "No confirmed diagnoses yet" in page
    assert "No diagnoses yet." in page
    assert "No forecasts yet" in page
    assert 'id="chart-faults"' not in page  # no empty canvas when there is no data
    assert "Most urgent low-stock parts" in page


def test_manager_dashboard_with_data(manager_client):
    add_diagnosis("tech@autosys.local", "Brakes", "Brakes", created_at=datetime.now())
    add_diagnosis("tech@autosys.local", "Brakes", "Electrical", created_at=datetime.now())
    page = manager_client.get("/dashboard").get_data(as_text=True)
    assert "50%" in page and "of 2 confirmed diagnoses" in page
    assert 'id="chart-faults"' in page and 'id="chart-weeks"' in page
    data = dashboard_json(page)
    assert data["faults"]["counts"] == [1, 1]
    assert sum(data["weeks"]["counts"]) == 2
    assert "Differs" in page  # recent diagnoses table highlights the changed fault


def test_technician_dashboard_shows_only_their_own_work(tech_client):
    add_diagnosis("tech@autosys.local", "Brakes", created_at=datetime.now())
    add_diagnosis("tech@autosys.local", "Brakes", "Brakes", created_at=datetime.now())
    add_diagnosis("manager@autosys.local", "Electrical", created_at=datetime.now())  # not theirs
    page = tech_client.get("/dashboard").get_data(as_text=True)
    assert "My diagnoses this week" in page and "Waiting for confirmation" in page
    summary = dashboard_service.technician_summary(user("tech@autosys.local").id)
    assert summary["my_this_week"] == 2 and summary["awaiting_confirmation"] == 1
    assert len(summary["recent"]) == 2
    # No manager figures, charts or forecasts for a technician.
    assert "Prediction agreement" not in page and "chart-forecast" not in page
    assert "Electrical" not in page


def test_technician_dashboard_empty_state(tech_client):
    page = tech_client.get("/dashboard").get_data(as_text=True)
    assert "You have not run a diagnosis yet" in page


def test_stock_usage_updates_the_low_stock_card(manager_client):
    """Using a part down to its reorder point raises the low-stock count on the page."""
    before = dashboard_service.manager_cards()["low_stock"]
    part = next(p for p in Part.query.order_by(Part.part_number) if not p.is_low_stock)
    stock_service.record_movement(part.id, "usage", part.qty_in_stock - part.reorder_point)
    _, total = dashboard_service.urgent_low_stock()
    assert total == before + 1
    page = manager_client.get("/dashboard").get_data(as_text=True)
    assert f"All {before + 1}</a>" in page


# --- command banner and week-on-week change ----------------------------------
def test_week_change_compares_this_week_with_last(seeded):
    add_diagnosis("tech@autosys.local", "Brakes", created_at=NOW)
    add_diagnosis("tech@autosys.local", "Brakes", created_at=NOW - timedelta(days=1))
    add_diagnosis("tech@autosys.local", "Brakes", created_at=NOW - timedelta(weeks=1))
    assert dashboard_service.week_change(now=NOW) == {"this_week": 2, "last_week": 1, "change": 1}


def test_command_banner_figures(seeded):
    from app.services.audit import log_action

    add_diagnosis("tech@autosys.local", "Brakes")                    # waiting for confirmation
    add_diagnosis("tech@autosys.local", "Brakes", "Brakes")          # confirmed
    banner = dashboard_service.command_banner(now=NOW)
    assert banner["low_stock"] == sum(p.is_low_stock for p in Part.query)
    assert banner["out_of_stock"] == Part.query.filter(Part.qty_in_stock <= 0).count()
    assert banner["unconfirmed"] == 1
    assert banner["forecast_refreshed"] is None and banner["forecast_stale"] is True

    entry = log_action(None, "forecast_refresh", "forecast", None, {"model": "Naive"})
    entry.created_at = NOW - timedelta(days=3)
    db.session.commit()
    banner = dashboard_service.command_banner(now=NOW)
    assert banner["forecast_age_days"] == 3 and banner["forecast_stale"] is False


def test_manager_banner_alerts_link_to_the_work(manager_client):
    add_diagnosis("tech@autosys.local", "Brakes", created_at=datetime.now())
    page = manager_client.get("/dashboard").get_data(as_text=True)
    assert "Workshop today" in page
    assert "parts need reordering" in page and 'href="/inventory/alerts"' in page
    assert "1 diagnosis waits for confirmation" in page and "status=unconfirmed" in page
    assert "Forecasts not refreshed yet" in page
    assert 'href="/diagnosis/new"' in page


def test_technician_banner_shows_their_waiting_work(tech_client):
    add_diagnosis("tech@autosys.local", "Brakes", created_at=datetime.now())
    page = tech_client.get("/dashboard").get_data(as_text=True)
    assert "1 of your diagnoses waits for confirmation" in page
    assert "Forecasts" not in page  # technicians never see forecasts


def test_banner_flags_sales_history_that_stops_before_last_month(manager_client):
    from app.services import sales_history

    if not __import__("os").path.exists(sales_history.HISTORY_CSV):
        return  # needs ml/data/processed/sales_history.csv
    # History imported two months ago ends three months before today: stale.
    sales_history.import_sales_history(today=date.today() - timedelta(days=62))
    banner = dashboard_service.command_banner()
    assert banner["history_stale"] is True
    page = manager_client.get("/dashboard").get_data(as_text=True)
    assert "Sales history ends " + banner["history_end"].strftime("%b %Y") in page

    # `flask shift-history` re-imports it to end last month: no alert.
    sales_history.import_sales_history()
    assert dashboard_service.command_banner()["history_stale"] is False
    assert "Sales history ends" not in manager_client.get("/dashboard").get_data(as_text=True)


def test_banner_has_no_history_alert_without_history(seeded):
    assert dashboard_service.command_banner()["history_stale"] is False
