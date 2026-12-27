"""Routes for the public pages. They only read data (nothing is saved)."""
from flask import make_response, redirect, render_template, request, url_for
from flask_login import current_user

from app.services import inventory_service, landing_service, translation
from app.services.auth_service import is_local_path
from app.site import bp


@bp.route("/")
def landing():
    """Landing page for visitors; signed-in users go to their dashboard."""
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))
    sample = landing_service.sample_diagnosis()
    return render_template(
        "site/landing.html",
        sample=sample,
        hero_props=landing_service.hero_card_props(sample) if sample else None,
        figures=landing_service.proof_figures(),
        symptoms=landing_service.symptom_preview(),
        forecast=landing_service.forecast_preview(),
        status_of=inventory_service.part_status,
    )


@bp.route("/privacy")
def privacy():
    """What AutoSys stores and what it does not."""
    return render_template("site/privacy.html")


@bp.route("/terms")
def terms():
    """Terms of use of this academic project."""
    return render_template("site/terms.html")


@bp.route("/language", methods=["POST"])
def set_language():
    """Remember the chosen language for a year and go back to the same page."""
    target = request.form.get("next", "")
    response = make_response(redirect(target if is_local_path(target) else url_for("dashboard.index")))
    language = request.form.get("language")
    if language in translation.LANGUAGES:
        response.set_cookie(translation.COOKIE, language, max_age=365 * 24 * 3600,
                            httponly=True, samesite="Lax")
    return response
