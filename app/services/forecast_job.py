"""Batch forecasting job: forecast every part's demand and update reorder points.

    refresh_all_forecasts()   run by `flask refresh-forecasts`, by seed.py and
                              by the "Refresh forecasts" button on /forecast

For each part:
    1. Monthly demand = -(sale + usage) per month over ALL its movements,
       historical (carparts history, CSV imports) and live (sales recorded
       in the app, parts used in repairs). Only complete months are used:
       the series ends in the month before today, because a half-finished
       month would look like a drop in demand. A sale recorded today
       therefore counts from the next refresh after this month ends.
    2. Parts with fewer than 12 months of data (counted from their first
       month with demand) are skipped: too little to see a yearly pattern.
    3. The active forecast model in model_registry (picked by
       ml/evaluate_forecast.py) forecasts the next 3 months, with the same
       settings as in the evaluation (Prophet: 3 yearly Fourier terms,
       200 interval samples; see app/services/forecaster.py). Each forecast row
       stores the model that actually made it: with the hybrid model that
       is "Prophet" or, for a part Prophet forecast as all zeros,
       "Croston (fallback)".
    4. The part's rows in the forecasts table are replaced by the new ones.
    5. parts.reorder_point is recalculated from the forecast
       (app/services/reorder.py). Skipped parts keep their reorder point.

The run is written to audit_logs with the parts updated, skipped and how
long it took. Pages only read the forecasts table; they never forecast.

prophet and statsmodels are imported inside the forecaster classes, so
they load only when this job runs, never at app startup.
"""
import time
from datetime import date, datetime, timedelta

from app import db
from app.models import Forecast, Part, StockMovement, utcnow
from app.services import reorder
from app.services.audit import log_action
from app.services.model_registry import active_model

HORIZON = 3          # months ahead
MIN_MONTHS = 12      # parts with less history are skipped
FALLBACK_MODEL = "Naive"  # used only if no forecast model is registered yet


def last_complete_month(today=None):
    """First day of the month before `today` (the last complete month)."""
    this_month = (today or date.today()).replace(day=1)
    return (this_month - timedelta(days=1)).replace(day=1)


def part_demand(part_id, today=None):
    """Monthly demand series of one part, up to the last complete month.

    Uses every sale and usage movement, historical and live. Starts at the
    part's first month with demand; empty if it has never had demand.
    """
    from app.services.forecaster import DEMAND_TYPES, demand_series

    first_of_month = (today or date.today()).replace(day=1)
    this_month = datetime(first_of_month.year, first_of_month.month, 1)  # date column is a DateTime
    rows = db.session.execute(
        db.select(StockMovement.date, StockMovement.type, StockMovement.qty)
        .where(StockMovement.part_id == part_id,
               StockMovement.type.in_(DEMAND_TYPES),
               StockMovement.date < this_month)  # complete months only
    ).all()
    if not rows:
        return demand_series([])
    return demand_series([tuple(r) for r in rows], end=last_complete_month(today))


def month_to_date(part_id, today=None):
    """Demand (sale + usage units) of the current month so far.

    Shown on /forecast as its own point so a repair confirmed today is
    visible at once. It is NOT part of part_demand(): the month is not
    complete, so it is never fed into a forecast model.
    """
    from app.services.forecaster import DEMAND_TYPES

    first_of_month = (today or date.today()).replace(day=1)
    total = db.session.scalar(
        db.select(db.func.coalesce(db.func.sum(StockMovement.qty), 0))
        .where(StockMovement.part_id == part_id,
               StockMovement.type.in_(DEMAND_TYPES),
               StockMovement.date >= datetime(first_of_month.year, first_of_month.month, 1))
    )
    return float(-total)  # outgoing movements are stored negative


def stored_forecasts(part_id):
    """The part's stored forecast rows, earliest period first."""
    return Forecast.query.filter_by(part_id=part_id).order_by(Forecast.period).all()


def forecast_model_name():
    """Name of the active forecast model, or the fallback if none is registered."""
    entry = active_model("forecast")
    return entry.name if entry else FALLBACK_MODEL


def refresh_all_forecasts(user_id=None, today=None):
    """Forecast every part, store the results and update reorder points.

    Args:
        user_id: who started the refresh (None for the CLI / seed.py).
        today: date the run pretends it is (tests use this); default today.

    Returns:
        dict with model, updated / skipped / fallback (lists of part numbers;
        fallback = parts the hybrid model handed to Croston),
        reorder_changes ({part_number: (old, new)}), low_before / low_after
        (sets of low-stock part numbers) and seconds.
    """
    from app.services.forecaster import get_forecaster

    started = time.perf_counter()
    model_name = forecast_model_name()
    created = utcnow()
    low_before = {p.part_number for p in Part.query if p.is_low_stock}
    updated, skipped, fallback, reorder_changes = [], [], [], {}

    for part in Part.query.order_by(Part.part_number):
        demand = part_demand(part.id, today)
        # Old forecasts go in every case: skipped parts must not show stale ones.
        Forecast.query.filter_by(part_id=part.id).delete()
        if len(demand) < MIN_MONTHS:
            skipped.append(part.part_number)
            continue

        # A new forecaster per part, so no state carries over between parts.
        forecaster = get_forecaster(model_name)
        result = forecaster.fit_predict(demand, HORIZON)
        used = forecaster.model_used
        if "fallback" in used:
            fallback.append(part.part_number)
        for row in result.itertuples(index=False):
            db.session.add(Forecast(
                part_id=part.id,
                model_name=used,
                period=row.period.date(),
                predicted_qty=float(row.predicted_qty),
                lower=float(row.lower),
                upper=float(row.upper),
                created_at=created,
            ))

        plan = reorder.reorder_plan(part, demand, result["predicted_qty"])
        if plan["reorder_point"] != part.reorder_point:
            reorder_changes[part.part_number] = (part.reorder_point, plan["reorder_point"])
            part.reorder_point = plan["reorder_point"]
        updated.append(part.part_number)

    low_after = {p.part_number for p in Part.query if p.is_low_stock}
    seconds = round(time.perf_counter() - started, 1)
    # The audit row is committed together with the forecasts (one transaction).
    log_action(user_id, "forecast_refresh", entity="forecast", details={
        "model": model_name,
        "parts_updated": len(updated),
        "parts_skipped": len(skipped),
        "skipped": skipped,
        "fallback": fallback,
        "reorder_point_changes": reorder_changes,
        "seconds": seconds,
    }, commit=False)
    db.session.commit()

    return {
        "model": model_name,
        "updated": updated,
        "skipped": skipped,
        "fallback": fallback,
        "reorder_changes": reorder_changes,
        "low_before": low_before,
        "low_after": low_after,
        "seconds": seconds,
    }


# ---------------------------------------------------------------------------
# Read-only helpers for the /forecast page (no forecasting happens here)
# ---------------------------------------------------------------------------
CHART_MONTHS = 24  # months of actual demand shown on the chart


def part_choices():
    """(parts with a stored forecast, parts without), each by part number."""
    with_ids = set(db.session.scalars(db.select(Forecast.part_id).distinct()))
    parts = Part.query.order_by(Part.part_number).all()
    return [p for p in parts if p.id in with_ids], [p for p in parts if p.id not in with_ids]


def busiest_part():
    """The part with the largest stored forecast (next 3 months), or None.

    The forecast page opens on it, so the first chart a visitor sees shows
    real demand rather than a part that is rarely sold.
    """
    total = db.func.sum(Forecast.predicted_qty)
    part_id = db.session.scalar(
        db.select(Forecast.part_id).group_by(Forecast.part_id)
        .order_by(total.desc(), Forecast.part_id).limit(1))
    return db.session.get(Part, part_id) if part_id else None


def last_refresh():
    """The audit_logs row of the latest forecast refresh, or None."""
    from app.models import AuditLog

    return (AuditLog.query.filter_by(action="forecast_refresh")
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).first())


def chart_data(part, today=None):
    """Everything the /forecast chart needs for one part.

    Returns a dict:
        months_of_history  how many months of demand the part has
        has_forecast       False if the part has no stored forecast
        model, created_at  model name and time of its stored forecast
        plan               reorder numbers (reorder.reorder_plan) or None
        month_to_date      this month's demand so far (not used by the model)
        this_month         label of the current month, e.g. "Nov 2026"
        chart              labels plus actual / forecast / lower / upper /
                           month_to_date lists for Chart.js (None where a
                           line has no value)
    """
    demand = part_demand(part.id, today)
    rows = stored_forecasts(part.id)
    recent = demand.iloc[-CHART_MONTHS:]
    labels = [d.strftime("%b %Y") for d in recent.index] + [r.period.strftime("%b %Y") for r in rows]

    n_actual, n_future = len(recent), len(rows)
    actual = [float(v) for v in recent] + [None] * n_future
    # The forecast lines start at the last actual point so the chart has no gap.
    pad = [None] * max(n_actual - 1, 0)
    joint = [float(recent.iloc[-1])] if n_actual else []
    forecast = pad + joint + [r.predicted_qty for r in rows]
    lower = pad + joint + [r.lower for r in rows]
    upper = pad + joint + [r.upper for r in rows]

    # This month so far: one point on the current month's label (normally the
    # first forecast month), added at the end if the chart has no such label.
    mtd = month_to_date(part.id, today)
    this_month = (today or date.today()).strftime("%b %Y")
    if this_month not in labels:
        labels.append(this_month)
        for line in (actual, forecast, lower, upper):
            line.append(None)
    mtd_line = [mtd if label == this_month else None for label in labels]

    return {
        "months_of_history": len(demand),
        "has_forecast": bool(rows),
        "model": rows[0].model_name if rows else None,
        "created_at": rows[0].created_at if rows else None,
        "plan": (reorder.reorder_plan(part, demand, [r.predicted_qty for r in rows],
                                      reorder_pt=part.reorder_point) if rows else None),
        "rows": rows,
        "month_to_date": mtd,
        "this_month": this_month,
        "chart": {"labels": labels, "actual": actual, "forecast": forecast,
                  "lower": lower, "upper": upper, "month_to_date": mtd_line},
    }
