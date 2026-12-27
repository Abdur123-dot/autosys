"""Tests for app/services/forecaster.py: demand conversion and the four models."""
import numpy as np
import pandas as pd
import pytest

from app.services.forecaster import (
    SIMPLICITY_ORDER,
    CrostonForecaster,
    HybridForecaster,
    NaiveForecaster,
    ProphetForecaster,
    demand_series,
    get_forecaster,
    needs_fallback,
)


def monthly(values, start="2024-01-01"):
    """A monthly demand Series starting at `start`."""
    return pd.Series(values, index=pd.date_range(start, periods=len(values), freq="MS"), dtype=float)


# --- demand_series -----------------------------------------------------------
def test_demand_is_minus_sum_of_sales_and_usage_per_month():
    movements = pd.DataFrame([
        {"date": "2026-01-03", "type": "sale", "qty": -2},
        {"date": "2026-01-20", "type": "usage", "qty": -3},
        {"date": "2026-01-21", "type": "restock", "qty": 10},   # not demand
        {"date": "2026-01-22", "type": "adjust", "qty": -1},    # not demand
        {"date": "2026-03-31 18:00", "type": "sale", "qty": -4},
    ])
    series = demand_series(movements)

    assert list(series.index) == list(pd.date_range("2026-01-01", "2026-03-01", freq="MS"))
    assert series.tolist() == [5.0, 0.0, 4.0]  # February had no demand -> 0


def test_demand_series_start_end_pad_with_zero_months():
    movements = [{"date": "2026-02-10", "type": "sale", "qty": -1}]
    series = demand_series(movements, start="2025-12-15", end="2026-04-01")
    assert series.index[0] == pd.Timestamp("2025-12-01")
    assert series.tolist() == [0.0, 0.0, 1.0, 0.0, 0.0]


def test_demand_series_with_no_demand_is_empty():
    assert demand_series([{"date": "2026-01-01", "type": "restock", "qty": 5}]).empty


# --- common interface --------------------------------------------------------
SERIES = monthly([0, 2, 0, 1, 3, 0, 0, 2, 1, 0, 4, 0, 1, 0, 2, 0, 0, 3, 1, 0, 2, 0, 1, 0])


@pytest.mark.parametrize("name", SIMPLICITY_ORDER)
def test_every_model_returns_the_same_shape(name):
    result = get_forecaster(name).fit_predict(SERIES, 3)

    assert list(result.columns) == ["period", "predicted_qty", "lower", "upper"]
    assert list(result["period"]) == list(pd.date_range("2026-01-01", periods=3, freq="MS"))
    assert (result[["predicted_qty", "lower", "upper"]] >= 0).all().all()  # clipped at 0
    assert (result["lower"] <= result["predicted_qty"]).all()
    assert (result["predicted_qty"] <= result["upper"]).all()


@pytest.mark.parametrize("name", ["Naive", "Croston", "ARIMA"])
def test_short_series_still_forecasts(name):
    result = get_forecaster(name).fit_predict(monthly([2, 0, 3]), 2)
    assert len(result) == 2


def test_bad_input_is_rejected():
    with pytest.raises(ValueError):
        NaiveForecaster().fit_predict(monthly([]), 1)
    with pytest.raises(ValueError):
        NaiveForecaster().fit_predict(monthly([1, 2]), 0)
    with pytest.raises(ValueError):
        NaiveForecaster().fit_predict(pd.Series([1.0, 2.0]), 1)  # no dates
    with pytest.raises(ValueError):
        get_forecaster("LSTM")


# --- Naive -------------------------------------------------------------------
def test_naive_is_seasonal_with_a_year_of_history():
    values = list(range(1, 13)) + [10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120]
    result = NaiveForecaster().fit_predict(monthly(values), 13)
    # Next 12 months copy the last 12; month 13 wraps round to the first again.
    assert result["predicted_qty"].tolist() == [10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120, 10]


def test_naive_uses_last_value_with_less_than_a_year():
    result = NaiveForecaster().fit_predict(monthly([1, 5, 3]), 2)
    assert result["predicted_qty"].tolist() == [3, 3]
    # Random-walk band widens with sqrt(h).
    widths = (result["upper"] - result["predicted_qty"]).to_numpy()
    assert widths[1] == pytest.approx(widths[0] * np.sqrt(2))


# --- Croston (SBA) -----------------------------------------------------------
def test_croston_matches_hand_calculation():
    # Months counted from 0: a sale of 4 in month 1, a sale of 2 in month 4 (interval 3).
    # Start: z = 4, p = 2 (first sale in the 2nd month).
    # Month 4: z = 4 + 0.5*(2-4) = 3, p = 2 + 0.5*(3-2) = 2.5.
    # SBA forecast = (1 - 0.5/2) * 3 / 2.5 = 0.9
    result = CrostonForecaster(alpha=0.5).fit_predict(monthly([0, 4, 0, 0, 2, 0]), 2)
    assert result["predicted_qty"].tolist() == pytest.approx([0.9, 0.9])


def test_croston_all_zero_demand_forecasts_zero():
    result = CrostonForecaster().fit_predict(monthly([0, 0, 0, 0]), 3)
    assert result["predicted_qty"].tolist() == [0, 0, 0]
    assert result["upper"].tolist() == [0, 0, 0]


# --- Prophet + Croston fallback ----------------------------------------------
def test_needs_fallback_rule():
    sold_recently = monthly([3, 0, 1] + [0] * 9 + [1])           # sale in the last 12 months
    no_recent_sales = monthly([3, 2, 1] + [0] * 12)              # last sale 12+ months ago
    assert needs_fallback([0, 0, 0], sold_recently)
    assert not needs_fallback([0, 0.4, 0], sold_recently)        # sums above 0: keep Prophet
    assert not needs_fallback([0, 0, 0], no_recent_sales)        # 0 is a fair forecast here


def test_hybrid_uses_croston_only_when_prophet_forecasts_zero(monkeypatch):
    series = monthly([2, 0, 1, 3, 0, 2, 1, 0, 2, 4, 0, 1])
    zeros = pd.DataFrame({"period": pd.date_range("2025-01-01", periods=3, freq="MS"),
                          "predicted_qty": 0.0, "lower": 0.0, "upper": 0.0})
    monkeypatch.setattr(ProphetForecaster, "fit_predict", lambda self, s, h: zeros)
    hybrid = get_forecaster(HybridForecaster.name)
    result = hybrid.fit_predict(series, 3)
    assert hybrid.model_used == "Croston (fallback)"
    assert result["predicted_qty"].tolist() == CrostonForecaster().fit_predict(series, 3)["predicted_qty"].tolist()

    nonzero = zeros.assign(predicted_qty=1.0, upper=2.0)
    monkeypatch.setattr(ProphetForecaster, "fit_predict", lambda self, s, h: nonzero)
    assert hybrid.fit_predict(series, 3)["predicted_qty"].tolist() == [1.0, 1.0, 1.0]
    assert hybrid.model_used == "Prophet"
    assert NaiveForecaster().model_used == "Naive"  # plain models report their own name
