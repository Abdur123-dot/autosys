"""Figures for the /dashboard page (read-only: nothing here changes data).

Manager view:
    cards   total parts, low-stock count, diagnoses this week and the
            prediction agreement rate (how often the confirmed fault matched
            the model's top prediction)
    charts  fault distribution, diagnoses per week, top 5 forecast parts
    tables  most urgent low-stock parts with their suggested order, and the
            most recent diagnoses

Technician view: their own diagnoses this week, their diagnoses still
waiting for confirmation, and their recent diagnoses. Technicians do not see
forecasts (see the user roles).

"This week" starts on Monday 00:00. Dates are compared in UTC because
created_at is stored in UTC (models.utcnow).
"""
from datetime import datetime, timedelta

from app import db
from app.models import Diagnosis, FaultCategory, Forecast, Part, utcnow
from app.services import inventory_service, reorder

WEEKS_SHOWN = 8      # bars on the "diagnoses per week" chart
TOP_FORECAST = 5     # parts on the "top forecast parts" chart
TABLE_ROWS = 5       # rows in the low-stock and recent-diagnoses tables


def week_start(moment):
    """Monday 00:00 of the week that contains `moment` (a datetime)."""
    monday = moment.date() - timedelta(days=moment.weekday())
    return datetime(monday.year, monday.month, monday.day)


def _count_diagnoses(since, user_id=None, unconfirmed=False):
    """Diagnoses created at or after `since` (optionally one user's, or unconfirmed only)."""
    stmt = db.select(db.func.count(Diagnosis.id))
    if since is not None:
        stmt = stmt.where(Diagnosis.created_at >= since)
    if user_id is not None:
        stmt = stmt.where(Diagnosis.user_id == user_id)
    if unconfirmed:
        stmt = stmt.where(Diagnosis.confirmed_fault_id.is_(None))
    return db.session.scalar(stmt)


def agreement_rate():
    """Share of confirmed diagnoses whose confirmed fault equals the prediction.

    Returns:
        (rate between 0 and 1, or None when nothing is confirmed yet,
         number of confirmed diagnoses)
    """
    confirmed, agreed = db.session.execute(
        db.select(
            db.func.count(Diagnosis.id),
            db.func.coalesce(db.func.sum(db.case(
                (Diagnosis.confirmed_fault_id == Diagnosis.predicted_fault_id, 1), else_=0)), 0),
        ).where(Diagnosis.confirmed_fault_id.isnot(None))
    ).one()
    return (agreed / confirmed if confirmed else None), confirmed


def manager_cards(now=None):
    """The four figures at the top of the manager dashboard."""
    now = now or utcnow()
    rate, confirmed = agreement_rate()
    return {
        "total_parts": db.session.scalar(db.select(db.func.count(Part.id))),
        "low_stock": inventory_service.low_stock_count(),
        "diagnoses_this_week": _count_diagnoses(week_start(now)),
        "agreement_rate": rate,
        "confirmed": confirmed,
    }


def fault_distribution():
    """Diagnoses per fault: the confirmed fault where there is one, else the prediction.

    Returns:
        {"labels": [fault names], "counts": [ints]}, most frequent first.
    """
    final_fault = db.func.coalesce(Diagnosis.confirmed_fault_id, Diagnosis.predicted_fault_id)
    rows = db.session.execute(
        db.select(FaultCategory.name, db.func.count(Diagnosis.id).label("n"))
        .join(FaultCategory, FaultCategory.id == final_fault)
        .group_by(FaultCategory.name)
        .order_by(db.desc("n"), FaultCategory.name)
    ).all()
    return {"labels": [r[0] for r in rows], "counts": [r[1] for r in rows]}


def diagnoses_per_week(now=None, weeks=WEEKS_SHOWN):
    """Diagnoses in each of the last `weeks` weeks (this week last), zeros included.

    Returns:
        {"labels": ["03 Nov", ...] (each week's Monday), "counts": [ints]}
    """
    now = now or utcnow()
    starts = [week_start(now) - timedelta(weeks=i) for i in range(weeks - 1, -1, -1)]
    created = db.session.scalars(
        db.select(Diagnosis.created_at).where(Diagnosis.created_at >= starts[0])
    ).all()
    counts = [0] * weeks
    for moment in created:
        index = (week_start(moment) - starts[0]).days // 7
        if index < weeks:  # ignore anything dated after this week
            counts[index] += 1
    return {"labels": [s.strftime("%d %b") for s in starts], "counts": counts}


def top_forecast_parts(limit=TOP_FORECAST):
    """Parts with the highest total stored forecast (next 3 months).

    Returns:
        {"labels": ["BRK-2003 · Front Brake Disc", ...], "totals": [floats]}
    """
    total = db.func.sum(Forecast.predicted_qty).label("total")
    rows = db.session.execute(
        db.select(Part.part_number, Part.name, total)
        .join(Forecast, Forecast.part_id == Part.id)
        .group_by(Part.id)
        .order_by(db.desc("total"), Part.part_number)
        .limit(limit)
    ).all()
    return {"labels": [f"{r[0]} · {r[1]}" for r in rows], "totals": [round(r[2], 1) for r in rows]}


def stock_health():
    """How many parts are in stock, low (1 up to the reorder point) and out (0).

    Same rules as inventory_service.part_status. Returns
    {"labels": [...], "counts": [ok, low, out]} for the dashboard's doughnut.
    """
    out = db.session.scalar(db.select(db.func.count(Part.id)).where(Part.qty_in_stock <= 0))
    low = db.session.scalar(db.select(db.func.count(Part.id)).where(
        Part.qty_in_stock > 0, Part.qty_in_stock <= Part.reorder_point))
    total = db.session.scalar(db.select(db.func.count(Part.id)))
    return {"labels": ["In stock", "Low", "Out"], "counts": [total - low - out, low, out]}


def urgent_low_stock(limit=TABLE_ROWS):
    """The most urgent low-stock parts with their suggested order.

    Returns:
        (list of (Part, suggested qty or None), total number of low-stock parts)
    """
    parts = inventory_service.low_stock_parts()  # furthest below the reorder point first
    shown = parts[:limit]
    suggested = reorder.suggested_orders(shown)
    return [(p, suggested.get(p.id)) for p in shown], len(parts)


def recent_diagnoses(limit=TABLE_ROWS, user_id=None):
    """The newest diagnoses (optionally only one user's)."""
    stmt = db.select(Diagnosis).order_by(Diagnosis.created_at.desc(), Diagnosis.id.desc())
    if user_id is not None:
        stmt = stmt.where(Diagnosis.user_id == user_id)
    return db.session.scalars(stmt.limit(limit)).all()


def technician_summary(user_id, now=None):
    """Figures for a technician's own dashboard."""
    now = now or utcnow()
    return {
        "my_this_week": _count_diagnoses(week_start(now), user_id=user_id),
        "awaiting_confirmation": _count_diagnoses(None, user_id=user_id, unconfirmed=True),
        "recent": recent_diagnoses(user_id=user_id),
    }


# ---------------------------------------------------------------------------
# Command banner: what needs attention today (manager dashboard)
# ---------------------------------------------------------------------------
STALE_FORECAST_DAYS = 31   # forecasts older than this are flagged on the banner


def week_change(now=None):
    """Diagnoses this week against last week.

    Returns:
        {"this_week": n, "last_week": n, "change": this_week - last_week}
    """
    counts = diagnoses_per_week(now=now, weeks=2)["counts"]
    return {"this_week": counts[1], "last_week": counts[0], "change": counts[1] - counts[0]}


def command_banner(now=None):
    """The figures behind the dashboard's top banner, all from the database.

    Returns:
        dict with low_stock, out_of_stock, unconfirmed (diagnoses waiting for a
        confirmed fault), forecast_refreshed (datetime or None), forecast_age_days
        (None if never refreshed), forecast_stale (older than STALE_FORECAST_DAYS),
        history_end (date of the last imported historical sale, or None) and
        history_stale (that history stops before last month).
    """
    from app.services import sales_history
    from app.services.forecast_job import last_refresh

    now = now or utcnow()
    out = db.session.scalar(db.select(db.func.count(Part.id)).where(Part.qty_in_stock <= 0))
    refreshed = last_refresh()
    refreshed_at = refreshed.created_at if refreshed else None
    age = (now - refreshed_at).days if refreshed_at else None
    return {
        "today": now,
        "low_stock": inventory_service.low_stock_count(),
        "out_of_stock": out,
        "unconfirmed": _count_diagnoses(None, unconfirmed=True),
        "forecast_refreshed": refreshed_at,
        "forecast_age_days": age,
        "forecast_stale": age is None or age > STALE_FORECAST_DAYS,
        "history_end": sales_history.history_end(),
        "history_stale": sales_history.history_is_stale(now.date()),
    }
