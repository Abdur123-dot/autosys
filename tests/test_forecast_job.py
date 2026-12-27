"""Tests for the reorder formulas, the forecast batch job and the /forecast page."""
import json
import math
import os
import subprocess
import sys
from datetime import date, datetime

import pandas as pd
import pytest

from app import db
from app.models import AuditLog, Forecast, Part, StockMovement
from app.services import forecast_job, reorder, stock_service
from app.services.model_registry import register_model


# --- helpers -----------------------------------------------------------------
def months_back(n, today=None):
    """First day of the month n months before today's month."""
    return (pd.Timestamp(today or date.today()).to_period("M") - n).to_timestamp().to_pydatetime()


def add_history(part, monthly_qtys, today=None):
    """Historical sales (is_historical, stock unchanged) ending last month, mid-month."""
    n = len(monthly_qtys)
    for i, qty in enumerate(monthly_qtys):
        if qty:
            db.session.add(StockMovement(
                part_id=part.id, type="sale", qty=-qty, is_historical=True,
                date=months_back(n - i).replace(day=15), note="test history",
            ))
    db.session.commit()


def part(number):
    return Part.query.filter_by(part_number=number).one()


@pytest.fixture
def naive_model(seeded):
    """Make the job use the fast Naive model (the real registry may hold Prophet)."""
    register_model("forecast", "Naive", "test", {})
    return seeded


# --- reorder formulas (hand-calculated) --------------------------------------
def test_safety_stock_hand_calculation():
    # Demand 0, 2, 4: mean 2, sample variance ((-2)^2 + 0 + 2^2) / (3-1) = 4, std = 2.
    # Lead time 120 days = 4 months -> sqrt(4) = 2.
    # safety = 1.65 x 2 x 2 = 6.6
    assert reorder.safety_stock([0, 2, 4], 120) == pytest.approx(6.6)
    # 30-day lead time: sqrt(1) = 1 -> 1.65 x 2 = 3.3
    assert reorder.safety_stock([0, 2, 4], 30) == pytest.approx(3.3)


def test_safety_stock_uses_only_the_last_24_months():
    # The 6 huge old months are ignored; the last 24 alternate 0, 2 (std > 0).
    old = [100] * 6
    recent = [0, 2] * 12
    assert reorder.safety_stock(old + recent, 30) == pytest.approx(reorder.safety_stock(recent, 30))
    assert reorder.safety_stock([5], 30) == 0.0  # one month: no std


def test_reorder_point_hand_calculation():
    # avg forecast 3/month, lead 120 days: 3 / 30 x 120 = 12; + safety 6.6 = 18.6 -> s = 19
    assert reorder.reorder_point(3, 120, 6.6) == 19
    # Floating-point dust does not push ceil up: 0.1 x 3 x 10 = 3.0000000000000004 -> 3
    assert reorder.reorder_point(0.1 * 3, 300, 0) == 3


def test_review_quantity_is_at_least_one():
    assert reorder.review_quantity(9) == 9        # 3-month forecast 9 -> Q = 9
    assert reorder.review_quantity(4.2) == 5      # rounded up
    assert reorder.review_quantity(0.3) == 1      # tiny forecast still orders 1
    assert reorder.review_quantity(0) == 1


def test_s_S_policy_hand_calculation():
    # s = 19, Q = 9 -> S = 28.
    assert reorder.suggested_order_qty(19, 9, 5) == 23    # stock 5 <= s: 28 - 5
    assert reorder.suggested_order_qty(19, 9, 19) == 9    # exactly at s: 28 - 19 = Q
    assert reorder.suggested_order_qty(19, 9, 0) == 28    # out of stock: order S
    assert reorder.suggested_order_qty(19, 9, 20) == 0    # above s: healthy, no order
    # The old inconsistency: at the reorder point with a tiny forecast.
    # s = 1, forecast 0.4 -> Q = 1, S = 2: order 1 (the old formula gave 0).
    assert reorder.suggested_order_qty(1, reorder.review_quantity(0.4), 1) == 1


def test_reorder_plan_combines_the_formulas():
    p = Part(lead_time_days=120, qty_in_stock=5)
    plan = reorder.reorder_plan(p, [0, 2, 4], [2, 3, 4])
    assert plan["avg_forecast"] == 3 and plan["forecast_total"] == 9
    assert plan["safety_stock"] == pytest.approx(6.6)
    assert plan["reorder_point"] == 19     # s
    assert plan["review_qty"] == 9         # Q
    assert plan["order_up_to"] == 28       # S = s + Q
    assert plan["suggested_qty"] == 23     # S - stock
    # Pages decide with the part's stored reorder point instead.
    stored = reorder.reorder_plan(p, [0, 2, 4], [2, 3, 4], reorder_pt=4)
    assert stored["reorder_point"] == 19 and stored["order_up_to"] == 13
    assert stored["suggested_qty"] == 0    # stock 5 > stored s 4: healthy


# --- demand aggregation -------------------------------------------------------
def test_demand_counts_historical_and_live_sales_and_usage(seeded):
    p = part("BRK-2001")
    add_history(p, [3, 0])                                       # 2 and 1 months ago
    stock_service.record_movement(p.id, "sale", 2)               # live, this month
    stock_service.record_movement(p.id, "usage", 1)              # live, this month
    stock_service.record_movement(p.id, "restock", 10)           # not demand

    # Run as if it were next month, so this month is complete.
    next_month = months_back(-1).date()
    series = forecast_job.part_demand(p.id, today=next_month)
    assert series.tolist() == [3.0, 0.0, 3.0]
    assert series.index[0] == pd.Timestamp(months_back(2))

    # Today the current (unfinished) month is left out.
    assert forecast_job.part_demand(p.id).tolist() == [3.0, 0.0]


def test_part_with_no_demand_has_an_empty_series(seeded):
    assert forecast_job.part_demand(part("BRK-2001").id).empty


# --- the batch job ------------------------------------------------------------
def test_skip_rule_and_reorder_point_untouched_without_forecast(naive_model):
    long_part, short_part = part("BRK-2001"), part("BRK-2002")
    add_history(long_part, [2, 0, 1, 3, 0, 2, 1, 0, 2, 4, 0, 1])   # exactly 12 months
    add_history(short_part, [5] * 11)                               # 11 months: skipped
    seeded_points = {p.part_number: p.reorder_point for p in Part.query}

    result = forecast_job.refresh_all_forecasts()

    assert result["model"] == "Naive"
    assert result["updated"] == ["BRK-2001"]
    assert "BRK-2002" in result["skipped"]
    assert len(result["skipped"]) == Part.query.count() - 1
    # Only the forecast part has rows, 3 months starting this month.
    rows = Forecast.query.all()
    assert {r.part_id for r in rows} == {long_part.id}
    assert [r.period for r in rows] == [months_back(-i).date() for i in range(3)]
    # Every other part keeps its seeded reorder point.
    for p in Part.query:
        if p.part_number != "BRK-2001":
            assert p.reorder_point == seeded_points[p.part_number], p.part_number


def test_reorder_point_is_recalculated_from_the_forecast(naive_model):
    p = part("BRK-2001")
    history = [2, 0, 1, 3, 0, 2, 1, 0, 2, 4, 0, 1]
    add_history(p, history)

    forecast_job.refresh_all_forecasts()

    # Seasonal naive repeats the same months last year: 2, 0, 1 -> avg 1.
    rows = forecast_job.stored_forecasts(p.id)
    assert [r.predicted_qty for r in rows] == [2, 0, 1]
    safety = 1.65 * pd.Series(history).std() * math.sqrt(p.lead_time_days / 30)
    assert p.reorder_point == math.ceil(1 / 30 * p.lead_time_days + safety)


def test_refresh_replaces_rows_and_is_audited(naive_model):
    add_history(part("BRK-2001"), [1, 2] * 6)
    forecast_job.refresh_all_forecasts(user_id=1)
    forecast_job.refresh_all_forecasts(user_id=1)

    assert Forecast.query.count() == 3  # replaced, not duplicated
    logs = AuditLog.query.filter_by(action="forecast_refresh").all()
    assert len(logs) == 2 and logs[-1].user_id == 1
    details = json.loads(logs[-1].details)
    assert details["model"] == "Naive" and details["parts_updated"] == 1
    assert details["parts_skipped"] == Part.query.count() - 1
    assert "seconds" in details


def test_job_uses_the_active_registry_model(seeded):
    register_model("forecast", "Croston", "test", {})
    add_history(part("BRK-2001"), [3, 0, 0, 2, 0, 0] * 2)  # starts with demand: 12 months
    assert forecast_job.refresh_all_forecasts()["model"] == "Croston"
    assert {r.model_name for r in Forecast.query} == {"Croston"}


def test_app_startup_does_not_import_prophet_or_statsmodels():
    code = ("import sys; from app import create_app; create_app('testing'); "
            "print(any(m.split('.')[0] in ('prophet', 'statsmodels') for m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


# --- pages --------------------------------------------------------------------
def test_forecast_page_shows_chart_and_friendly_message(naive_model, manager_client):
    add_history(part("BRK-2001"), [2, 0, 1, 3, 0, 2, 1, 0, 2, 4, 0, 1])
    forecast_job.refresh_all_forecasts()

    page = manager_client.get("/forecast").get_data(as_text=True)
    assert "BRK-2001" in page and 'id="forecast-chart"' in page  # default: first part with a forecast
    assert "With forecast (1)" in page
    # Chart.js paints the lowest "order" on top: the forecast line must not hide under the band.
    assert "data: d.forecast, order: 1" in page and page.count("order: 3") == 2

    short = manager_client.get(f"/forecast?part_id={part('BRK-2002').id}").get_data(as_text=True)
    assert "forecast-chart" not in short
    assert "0 months of demand history" in short and "at least 12 months" in short


def test_forecast_page_opens_on_the_part_with_the_largest_forecast(naive_model, manager_client):
    add_history(part("BRK-2001"), [1] * 12)
    add_history(part("BRK-2003"), [6] * 12)
    forecast_job.refresh_all_forecasts()
    assert forecast_job.busiest_part().part_number == "BRK-2003"
    page = manager_client.get("/forecast").get_data(as_text=True)
    assert f'value="{part("BRK-2003").id}" selected' in page


def test_one_unit_this_month_is_singular(naive_model, manager_client):
    brk = part("BRK-2001")
    add_history(brk, [2, 0, 1, 3, 0, 2, 1, 0, 2, 4, 0, 1])
    forecast_job.refresh_all_forecasts()
    stock_service.record_movement(brk.id, "restock", 5)
    stock_service.record_movement(brk.id, "sale", 1)  # one unit this month
    page = manager_client.get(f"/forecast?part_id={brk.id}").get_data(as_text=True)
    import re
    text = " ".join(re.sub(r"<[^>]+>", " ", page).split())  # visible text, one space between words
    assert "1 unit" in text and "1 units" not in text


def test_forecast_page_is_manager_only(tech_client):
    assert tech_client.get("/forecast").status_code == 403
    assert tech_client.post("/forecast/refresh").status_code == 403


def test_refresh_button_flashes_summary(naive_model, manager_client):
    add_history(part("BRK-2001"), [1, 2] * 6)
    page = manager_client.post("/forecast/refresh", follow_redirects=True).get_data(as_text=True)
    assert "Forecasts refreshed with Naive: 1 parts updated" in page


def test_alerts_show_suggested_order_only_for_forecast_parts(naive_model, manager_client):
    low = [p for p in Part.query if p.is_low_stock]
    forecast_part, other = low[0], low[1]
    add_history(forecast_part, [5] * 12)
    forecast_job.refresh_all_forecasts()

    suggested = reorder.suggested_orders(Part.query.all())
    assert set(suggested) == {forecast_part.id}
    page = manager_client.get("/inventory/alerts").get_data(as_text=True)
    assert "Suggested order" in page
    # Constant demand 5/month: safety 0, s = ceil(5 / 30 x L), Q = 15, S = s + 15.
    s = math.ceil(5 / 30 * forecast_part.lead_time_days)
    assert forecast_part.reorder_point == s
    stock = forecast_part.qty_in_stock
    assert suggested[forecast_part.id] == (s + 15 - stock if stock <= s else 0)
    assert other.id not in suggested


def test_every_low_part_gets_an_order_and_healthy_parts_none(naive_model):
    # Give every part 12 months of small, uneven demand so all get a forecast,
    # including tiny ones (avg < 1/month) that used to give an order of 0.
    for i, p in enumerate(Part.query.order_by(Part.part_number)):
        # Starts with demand so every part has the full 12 months.
        add_history(p, [1] + [int((i + m) % 3 == 0) for m in range(10)] + [1])
    forecast_job.refresh_all_forecasts()

    parts = Part.query.all()
    suggested = reorder.suggested_orders(parts)
    assert set(suggested) == {p.id for p in parts}
    low = [p for p in parts if p.is_low_stock]
    assert low, "the seed has low-stock parts"
    for p in parts:
        if p.is_low_stock:
            assert suggested[p.id] >= 1, p.part_number
        else:
            assert suggested[p.id] == 0, p.part_number


def test_full_seed_gives_the_demo_stock_mix(app, tmp_path, monkeypatch):
    """After seed.py's own forecast refresh: 5-7 parts low/out, 1-2 out, ELE-3003 low."""
    import os

    import seed
    from app.services import sales_history

    if not (os.path.exists(sales_history.HISTORY_CSV) and os.path.exists(seed.FORECAST_METRICS_PATH)):
        pytest.skip("needs ml/prepare_sales_data.py and ml/evaluate_forecast.py output")
    monkeypatch.setattr(seed, "SYMPTOM_VOCAB_PATH", str(tmp_path / "symptom_vocab.json"))
    result = seed.seed()

    assert len(result["updated"]) == 30
    low = [p for p in Part.query if p.is_low_stock]
    assert 5 <= len(low) <= 7
    assert 1 <= sum(p.qty_in_stock == 0 for p in low) <= 2
    assert "ELE-3003" in {p.part_number for p in low}
    # (s, S) policy: every low/out part with a forecast gets an order of at least 1.
    suggested = reorder.suggested_orders(low)
    assert set(suggested) == {p.id for p in low} - {part("ELE-3003").id}
    assert all(qty >= 1 for qty in suggested.values())


def test_job_records_the_model_that_made_each_forecast(seeded, monkeypatch):
    from app.services.forecaster import CrostonForecaster, HybridForecaster, ProphetForecaster

    register_model("forecast", HybridForecaster.name, "test", {})
    falling, steady = part("BRK-2001"), part("BRK-2002")
    add_history(falling, [4, 3, 2, 1, 1, 0, 1, 0, 0, 1, 0, 1])
    add_history(steady, [2] * 12)

    # Stand-in for Prophet: all zeros for the falling part, 2/month otherwise.
    def fake_prophet(self, series, horizon):
        result = CrostonForecaster().fit_predict(series, horizon)
        return result.assign(predicted_qty=0.0 if series.iloc[0] == 4 else 2.0)
    monkeypatch.setattr(ProphetForecaster, "fit_predict", fake_prophet)

    result = forecast_job.refresh_all_forecasts()
    assert result["fallback"] == ["BRK-2001"]
    assert {r.model_name for r in forecast_job.stored_forecasts(falling.id)} == {"Croston (fallback)"}
    assert {r.model_name for r in forecast_job.stored_forecasts(steady.id)} == {"Prophet"}


def test_forecast_page_shows_the_fallback_model(seeded, manager_client):
    p = part("BRK-2001")
    add_history(p, [1, 2] * 6)
    for i in range(3):
        db.session.add(Forecast(part_id=p.id, model_name="Croston (fallback)",
                                period=months_back(-i).date(), predicted_qty=0.5, lower=0, upper=2))
    db.session.commit()
    page = manager_client.get(f"/forecast?part_id={p.id}").get_data(as_text=True)
    assert "Model: Croston (fallback)" in page
    assert "so Croston was used instead" in page


# --- evaluate_forecast.choose_winner: when the hybrid ships ------------------
def _summary(medians):
    return pd.DataFrame({"MASE_median": medians}).rename_axis("Model")


def _choose(medians):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "ml"))
    import evaluate_forecast

    return evaluate_forecast.choose_winner(_summary(medians))


def test_hybrid_ships_only_within_tolerance_of_prophet():
    hybrid = "Prophet + Croston fallback"
    base = {"Naive": 0.73, "Croston": 0.68, "ARIMA": 0.61, "Prophet": 0.50}
    winner, _tied, decision = _choose({**base, hybrid: 0.515})   # 0.015 worse: tie -> ship
    assert winner == hybrid and decision.startswith("shipped")
    winner, _tied, decision = _choose({**base, hybrid: 0.538})   # 0.038 worse: keep Prophet
    assert winner == "Prophet" and decision.startswith("not shipped")
    # Not even considered when Prophet is not the base winner.
    winner, _tied, decision = _choose({**base, "ARIMA": 0.45, hybrid: 0.40})
    assert winner == "ARIMA" and decision.startswith("not considered")
