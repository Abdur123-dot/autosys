"""Routes for the dashboard blueprint.

The dashboard only reads figures from dashboard_service; managers see the
whole workshop, technicians see their own diagnoses.
"""
from flask import render_template
from flask_login import current_user, login_required

from app.dashboard import bp
from app.services import dashboard_service, inventory_service


@bp.route("/dashboard")
@login_required
def index():
    """Landing page after login: key figures, charts and tables for the user's role."""
    if not current_user.is_manager:
        return render_template("dashboard/technician.html",
                               summary=dashboard_service.technician_summary(current_user.id),
                               banner=dashboard_service.command_banner())

    urgent, low_total = dashboard_service.urgent_low_stock()
    return render_template(
        "dashboard/index.html",
        cards=dashboard_service.manager_cards(),
        charts={
            "faults": dashboard_service.fault_distribution(),
            "weeks": dashboard_service.diagnoses_per_week(),
            "forecast": dashboard_service.top_forecast_parts(),
            "stock": dashboard_service.stock_health(),
        },
        urgent=urgent,
        low_total=low_total,
        recent=dashboard_service.recent_diagnoses(),
        banner=dashboard_service.command_banner(),
        change=dashboard_service.week_change(),
        inventory_status=inventory_service.part_status,
    )
