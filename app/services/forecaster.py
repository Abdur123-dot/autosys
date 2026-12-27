"""Demand forecasting models behind one common interface.

Every model has the same method:

    fit_predict(series, horizon) -> DataFrame(period, predicted_qty, lower, upper)

    series:  monthly demand in positive units, indexed by the first day of
             each month (pd.DatetimeIndex, no gaps). demand_series() below
             builds it from stock movements.
    horizon: how many months ahead to forecast.
    Result:  one row per future month. lower/upper are a 95% prediction
             interval. Everything is clipped at 0 (demand cannot be negative).

Models (simplest first, the order used for tie-breaks):
    NaiveForecaster    seasonal naive (same month last year) if there are
                       12+ months of history, otherwise the last value.
    CrostonForecaster  Croston's method with the SBA bias correction, made
                       for intermittent demand (many zero months).
    ArimaForecaster    statsmodels ARIMA, order picked by AIC from a small grid.
    ProphetForecaster  Facebook/Meta Prophet with yearly seasonality.
    HybridForecaster   Prophet, with Croston for all-zero Prophet forecasts.

A fifth model, HybridForecaster ("Prophet + Croston fallback"), runs
Prophet but switches to Croston for a part whose Prophet forecast is all
zeros although it sold in the last 12 months (rule: needs_fallback()).

Naive and Croston have no statistical model of their own errors, so their
interval is a residual-based band: +/- 1.96 x the standard deviation of the
in-sample one-step errors. ARIMA and Prophet use their own intervals.
"""
import logging
import math
import warnings

import numpy as np
import pandas as pd

RANDOM_STATE = 42
Z_95 = 1.96  # normal quantile for a 95% interval

# Movement types that are demand (stock leaving to a customer or a repair).
DEMAND_TYPES = ("sale", "usage")


# ---------------------------------------------------------------------------
# Movements -> monthly demand
# ---------------------------------------------------------------------------
def demand_series(movements, start=None, end=None):
    """Monthly demand in positive units from stock movements.

    Demand for a month = -(sum of the qty of its sale and usage movements),
    because the ledger stores stock going out as negative numbers. Restock
    and adjust rows are not demand and are ignored. Months with no demand
    are filled with 0.

    Args:
        movements: DataFrame (or list of dicts) with columns date, type, qty.
        start, end: optional first/last month to cover (any date inside the
            month). Default: the first and last month with demand.

    Returns:
        pd.Series of floats indexed by month start (freq "MS"), named "demand".
    """
    df = pd.DataFrame(movements, columns=["date", "type", "qty"])
    df = df[df["type"].isin(DEMAND_TYPES)]
    month = pd.to_datetime(df["date"], format="ISO8601").dt.to_period("M").dt.to_timestamp()
    monthly = -df["qty"].groupby(month).sum()

    def month_start(value, fallback):
        if value is None:
            return fallback
        return pd.Timestamp(value).to_period("M").to_timestamp()

    first = month_start(start, monthly.index.min() if len(monthly) else None)
    last = month_start(end, monthly.index.max() if len(monthly) else None)
    if first is None or last is None:
        return pd.Series(dtype=float, name="demand")
    index = pd.date_range(first, last, freq="MS")
    return monthly.reindex(index, fill_value=0).astype(float).rename("demand")


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------
def _check_series(series, horizon):
    """Validate the inputs and return the values as a float numpy array."""
    if not isinstance(series.index, pd.DatetimeIndex):
        raise ValueError("series must be indexed by month-start dates.")
    if len(series) == 0:
        raise ValueError("series is empty: at least one month of demand is needed.")
    if horizon < 1:
        raise ValueError("horizon must be at least 1.")
    return series.to_numpy(dtype=float)


def _future_periods(series, horizon):
    """The `horizon` month-start dates following the last month of `series`."""
    first = series.index[-1] + pd.DateOffset(months=1)
    return pd.date_range(first, periods=horizon, freq="MS")


def _result(series, predicted, lower, upper):
    """Build the output DataFrame, clipping every column at 0."""
    predicted = np.clip(np.asarray(predicted, dtype=float), 0, None)
    lower = np.minimum(np.clip(np.asarray(lower, dtype=float), 0, None), predicted)
    upper = np.maximum(np.clip(np.asarray(upper, dtype=float), 0, None), predicted)
    return pd.DataFrame({
        "period": _future_periods(series, len(predicted)),
        "predicted_qty": predicted,
        "lower": lower,
        "upper": upper,
    })


def _residual_band(predicted, residuals, steps_scale):
    """Residual-based 95% band: predicted +/- 1.96 * sd(residuals) * steps_scale.

    steps_scale (one value per horizon step) widens the band further ahead,
    e.g. sqrt(h) for a random walk. With fewer than 2 residuals the spread
    cannot be estimated, so the band has zero width.
    """
    residuals = np.asarray(residuals, dtype=float)
    residuals = residuals[~np.isnan(residuals)]
    sigma = residuals.std(ddof=1) if len(residuals) > 1 else 0.0
    width = Z_95 * sigma * np.asarray(steps_scale, dtype=float)
    return predicted - width, predicted + width


class Forecaster:
    """Base class: every model provides fit_predict(series, horizon)."""

    name = "Base"

    def fit_predict(self, series, horizon):
        raise NotImplementedError

    @property
    def model_used(self):
        """Name of the model that made the last forecast (stored in forecasts.model_name).

        The same as `name`, except for the hybrid, which may hand over to Croston.
        """
        return self.name


# ---------------------------------------------------------------------------
# 1. Naive
# ---------------------------------------------------------------------------
class NaiveForecaster(Forecaster):
    """Seasonal naive with 12+ months of history, otherwise last value.

    Seasonal naive: the forecast for a month is the demand in the same month
    one year earlier. Last value: every future month equals the last month.
    It is the benchmark the other models must beat.
    """

    name = "Naive"
    season = 12

    def fit_predict(self, series, horizon):
        y = _check_series(series, horizon)
        steps = np.arange(1, horizon + 1)
        if len(y) >= self.season:
            # Step h uses the value from the last year at the same month.
            last_year = y[-self.season:]
            predicted = last_year[(steps - 1) % self.season]
            residuals = y[self.season:] - y[:-self.season]
            # Error grows with the number of whole years ahead.
            scale = np.sqrt(np.ceil(steps / self.season))
        else:
            predicted = np.full(horizon, y[-1])
            residuals = np.diff(y)
            scale = np.sqrt(steps)  # random walk: error grows with sqrt(h)
        lower, upper = _residual_band(predicted, residuals, scale)
        return _result(series, predicted, lower, upper)


# ---------------------------------------------------------------------------
# 2. Croston (SBA)
# ---------------------------------------------------------------------------
class CrostonForecaster(Forecaster):
    """Croston's method with the Syntetos-Boylan Approximation (SBA).

    Intermittent demand has many zero months, which drags a plain average
    towards zero right after a sale and up right after a big sale. Croston
    splits the series into two smaller problems:
        z = typical SIZE of a sale when one happens
        p = typical INTERVAL (months) between sales
    and forecasts the demand rate per month as z / p. SBA multiplies by
    (1 - alpha / 2) because plain Croston is known to over-forecast.
    """

    name = "Croston"

    def __init__(self, alpha=0.1):
        # Smoothing weight for z and p. 0.1 is the usual choice in the
        # intermittent-demand literature (small = slow, stable updates).
        self.alpha = alpha

    def _fit(self, y):
        """Run Croston over y. Returns (final forecast, one-step fitted values)."""
        a = self.alpha
        correction = 1 - a / 2  # SBA bias correction
        fitted = np.full(len(y), np.nan)
        demand_months = np.flatnonzero(y > 0)

        # Step 0: no sale at all -> forecast 0.
        if len(demand_months) == 0:
            return 0.0, np.zeros(len(y))

        # Step 1: start from the first sale. z = its size, p = months from
        # the start of the series up to and including that sale.
        first = demand_months[0]
        z = y[first]
        p = first + 1
        last_sale = first

        # Step 2: walk forward one month at a time.
        for t in range(first + 1, len(y)):
            # Forecast for month t made at the end of month t-1 (for residuals).
            fitted[t] = correction * z / p
            if y[t] > 0:
                # Step 3: only when a sale happens, update both estimates by
                # exponential smoothing: new = old + alpha * (observed - old).
                interval = t - last_sale
                z = z + a * (y[t] - z)
                p = p + a * (interval - p)
                last_sale = t
            # Step 4: in a zero month nothing is updated; the forecast stays.

        # Step 5: the forecast is the same for every future month.
        return correction * z / p, fitted

    def fit_predict(self, series, horizon):
        y = _check_series(series, horizon)
        rate, fitted = self._fit(y)
        predicted = np.full(horizon, rate)
        # Flat forecast, so the band is the same width for every step.
        lower, upper = _residual_band(predicted, y - fitted, np.ones(horizon))
        return _result(series, predicted, lower, upper)


# ---------------------------------------------------------------------------
# 3. ARIMA
# ---------------------------------------------------------------------------
class ArimaForecaster(Forecaster):
    """ARIMA(p, d, q) from statsmodels, order chosen by the lowest AIC.

    The grid is kept small (p and q in 0..1, d in 0..1: 8 models) so a
    rolling evaluation over 30 parts runs in minutes. With d = 0 a constant
    (mean demand) is included; with d = 1 it is not. AIC rewards a good fit
    but penalises extra parameters, so it guards against over-fitting.
    """

    name = "ARIMA"
    min_months = 6  # fewer months than this: too little data, fall back to naive

    def __init__(self, p_values=(0, 1), d_values=(0, 1), q_values=(0, 1)):
        self.orders = [(p, d, q) for p in p_values for d in d_values for q in q_values]
        self.chosen_order = None

    def _best_fit(self, y):
        """Fit every order in the grid and keep the one with the lowest AIC."""
        from statsmodels.tsa.arima.model import ARIMA

        best, best_aic = None, math.inf
        for order in self.orders:
            trend = "c" if order[1] == 0 else "n"
            try:
                with warnings.catch_warnings():
                    # Convergence notices on short, spiky series are expected.
                    warnings.simplefilter("ignore")
                    result = ARIMA(y, order=order, trend=trend).fit()
            except (ValueError, np.linalg.LinAlgError):
                continue
            if np.isfinite(result.aic) and result.aic < best_aic:
                best, best_aic, self.chosen_order = result, result.aic, order
        return best

    def fit_predict(self, series, horizon):
        y = _check_series(series, horizon)
        result = self._best_fit(y) if len(y) >= self.min_months else None
        if result is None:
            self.chosen_order = None
            return NaiveForecaster().fit_predict(series, horizon)
        frame = result.get_forecast(horizon).summary_frame(alpha=0.05)
        return _result(series, frame["mean"], frame["mean_ci_lower"], frame["mean_ci_upper"])


# ---------------------------------------------------------------------------
# 4. Prophet
# ---------------------------------------------------------------------------
class ProphetForecaster(Forecaster):
    """Prophet on monthly data: trend + yearly seasonality.

    Settings (Prophet is the slowest model):
        yearly_seasonality=3     3 Fourier terms instead of the default 10;
                                 with only 4 years of monthly data more terms
                                 would chase noise, and fitting is faster.
        uncertainty_samples=200  fewer simulations for the interval than the
                                 default 1000 (speed only; it does not change
                                 predicted_qty).
    Weekly and daily seasonality are off (there is one value per month).
    """

    name = "Prophet"

    def __init__(self, yearly_terms=3, uncertainty_samples=200):
        self.yearly_terms = yearly_terms
        self.uncertainty_samples = uncertainty_samples

    def fit_predict(self, series, horizon):
        y = _check_series(series, horizon)
        if len(y) < 2:  # Prophet needs at least two points
            return NaiveForecaster().fit_predict(series, horizon)

        # Prophet logs an error at import if plotly (only used for its own
        # plots) is missing; we never use those plots, so hide it.
        logging.getLogger("prophet.plot").setLevel(logging.CRITICAL)
        # Imported here: Prophet is slow to import and only this class needs it.
        from cmdstanpy.utils import get_logger
        from prophet import Prophet

        # Hide the "Chain [1] start processing" messages of every fit.
        # get_logger() first, because cmdstanpy sets its logger to INFO the
        # first time it is used.
        get_logger().setLevel(logging.WARNING)
        logging.getLogger("prophet").setLevel(logging.WARNING)

        model = Prophet(
            yearly_seasonality=self.yearly_terms,
            weekly_seasonality=False,
            daily_seasonality=False,
            interval_width=0.95,
            uncertainty_samples=self.uncertainty_samples,
        )
        future = pd.DataFrame({"ds": _future_periods(series, horizon)})
        with warnings.catch_warnings():
            # Prophet's own code uses a pandas option that pandas 3 deprecates;
            # the warning is about Prophet, not our data, so hide it.
            warnings.filterwarnings("ignore", message="The inplace keyword", module="prophet")
            model.fit(pd.DataFrame({"ds": series.index, "y": y}))
            np.random.seed(RANDOM_STATE)  # interval simulation is random: make it repeatable
            forecast = model.predict(future)
        return _result(series, forecast["yhat"], forecast["yhat_lower"], forecast["yhat_upper"])


# ---------------------------------------------------------------------------
# 5. Prophet + Croston fallback
# ---------------------------------------------------------------------------
FALLBACK_RECENT_MONTHS = 12


def needs_fallback(forecast_qty, series):
    """The hybrid's rule: switch to Croston for this part?

    True when the forecast sums to 0 (values are already clipped at 0, so
    every month is 0) although the part had demand in the last 12 months.
    Prophet does this on falling series: its trend line heads below zero
    and is clipped. A forecast of 0 is useless for stocking a part that
    still sells. Croston cannot give 0 once a part has sold (z / p > 0).
    """
    recent = np.asarray(series, dtype=float)[-FALLBACK_RECENT_MONTHS:]
    return float(np.sum(forecast_qty)) == 0 and recent.sum() > 0


class HybridForecaster(Forecaster):
    """Prophet, but Croston for a part whose Prophet forecast is all zeros (needs_fallback)."""

    name = "Prophet + Croston fallback"
    FALLBACK_NAME = "Croston (fallback)"

    def __init__(self):
        self._used = None

    def fit_predict(self, series, horizon):
        result = ProphetForecaster().fit_predict(series, horizon)
        self._used = ProphetForecaster.name
        if needs_fallback(result["predicted_qty"], series):
            result = CrostonForecaster().fit_predict(series, horizon)
            self._used = self.FALLBACK_NAME
        return result

    @property
    def model_used(self):
        return self._used or self.name


# Simplest first: used to break ties when picking the best model. The hybrid
# is not in this list: ml/evaluate_forecast.py compares it with Prophet alone.
SIMPLICITY_ORDER = ["Naive", "Croston", "ARIMA", "Prophet"]
FORECASTERS = {
    "Naive": NaiveForecaster,
    "Croston": CrostonForecaster,
    "ARIMA": ArimaForecaster,
    "Prophet": ProphetForecaster,
    HybridForecaster.name: HybridForecaster,
}


def get_forecaster(name):
    """Return a new forecaster object by name (a key of FORECASTERS)."""
    if name not in FORECASTERS:
        raise ValueError(f"Unknown forecasting model '{name}'.")
    return FORECASTERS[name]()

