"""Routes for the admin pages (manager-only).

/admin/models   the model registry plus each module's evaluation results
/admin/audit    the audit log, filterable and paginated

Both pages only read data: models are trained offline by the scripts in ml/,
and audit rows are written by app/services/audit.py.
"""
from datetime import date

from flask import abort, current_app, render_template, request, send_from_directory
from flask_login import login_required

from app.admin import bp
from app.auth.decorators import role_required
from app.models import User
from app.services import audit, diagnosis_service, model_registry


@bp.route("/models")
@login_required
@role_required("manager")
def models():
    """ML model registry, metrics, confusion matrix and forecast plots."""
    reports = {m: model_registry.metrics_report(m) for m in model_registry.MODULES}
    return render_template(
        "admin/models.html",
        registry=model_registry.all_models(),
        reports=reports,
        workshop_ready=diagnosis_service.confirmed_query().count(),
        workshop_needed=current_app.config["MIN_WORKSHOP_DIAGNOSES"],
        plots={m: model_registry.report_plots(m, reports[m]) for m in model_registry.MODULES},
    )


@bp.route("/reports/<path:filename>")
@login_required
@role_required("manager")
def report_file(filename):
    """Serve a saved evaluation plot from reports/ (PNG images only).

    send_from_directory refuses paths that leave the folder (e.g. "../").
    """
    if not filename.lower().endswith(".png"):
        abort(404)
    return send_from_directory(current_app.config["REPORTS_DIR"], filename)


def _parse_date(value):
    """A YYYY-MM-DD string as a date, or None if empty or invalid."""
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


@bp.route("/audit")
@login_required
@role_required("manager")
def audit_log():
    """The audit log, newest first, filtered by action, user and date range."""
    filters = {
        "action": request.args.get("action", ""),
        # "" = everyone; 0 = no user (seed, CLI, failed login); otherwise a user id.
        "user": request.args.get("user", ""),
        "date_from": _parse_date(request.args.get("date_from", "")),
        "date_to": _parse_date(request.args.get("date_to", "")),
    }
    user_id = int(filters["user"]) if filters["user"].isdigit() else None
    pagination = audit.search_logs(filters["action"], user_id, filters["date_from"],
                                   filters["date_to"], page=request.args.get("page", 1, type=int))
    return render_template(
        "admin/audit.html",
        pagination=pagination,
        filters=filters,
        actions=audit.action_names(),
        users=User.query.order_by(User.name).all(),
        details_of=audit.details_of,
    )
