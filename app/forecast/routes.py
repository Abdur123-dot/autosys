"""Routes for the forecast page (manager-only).

The page only reads the forecasts table (through forecast_job's read
helpers). Forecasts are computed by the batch job, which the "Refresh
forecasts" button starts with a POST to /forecast/refresh.
"""
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app import db
from app.auth.decorators import role_required
from app.forecast import bp
from app.models import Part
from app.services import forecast_job


@bp.route("")
@login_required
@role_required("manager")
def index():
    """Actual demand plus the stored 3-month forecast for one part."""
    with_forecast, without_forecast = forecast_job.part_choices()
    part_id = request.args.get("part_id", type=int)
    if part_id is None:
        # Default: the part with the largest forecast, else the first part.
        part = forecast_job.busiest_part() or (with_forecast or without_forecast or [None])[0]
    else:
        part = db.session.get(Part, part_id) or abort(404)

    return render_template(
        "forecast/index.html",
        part=part,
        with_forecast=with_forecast,
        without_forecast=without_forecast,
        data=forecast_job.chart_data(part) if part else None,
        min_months=forecast_job.MIN_MONTHS,
        last_refresh=forecast_job.last_refresh(),
        active_model=forecast_job.forecast_model_name(),
    )


@bp.route("/refresh", methods=["POST"])
@login_required
@role_required("manager")
def refresh():
    """Run the forecast job now, then go back to the page with a summary."""
    result = forecast_job.refresh_all_forecasts(user_id=current_user.id)
    flash(f"Forecasts refreshed with {result['model']}: {len(result['updated'])} parts updated, "
          f"{len(result['skipped'])} skipped (less than {forecast_job.MIN_MONTHS} months of data), "
          f"in {result['seconds']} s"
          + (f"; {len(result['fallback'])} used the Croston fallback." if result["fallback"] else "."),
          "success")
    part_id = request.form.get("part_id", type=int)
    return redirect(url_for("forecast.index", part_id=part_id) if part_id else url_for("forecast.index"))
