"""Routes for the diagnosis pages (available to technicians and managers)."""
from flask import flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app import db
from app.diagnosis import bp
from app.diagnosis.forms import ConfirmForm, DiagnosisForm, parts_from_form
from app.models import Diagnosis, FaultCategory, Symptom
from app.services import confirmation_service, diagnosis_service, export_service, obd, symptom_text
from app.services.confirmation_service import ConfirmationError
from app.services.predictor import PredictorUnavailable
from app.services.stock_service import StockError
from app.services.translation import t
from app.services.vehicle_catalogue import OTHER, OTHER_LABEL, get_catalogue

# Shown on every diagnosis result (project coding rules).
DISCLAIMER = "Decision support only. The technician confirms the final fault."

# Below this top probability the result page shows a low-confidence notice.
LOW_CONFIDENCE_THRESHOLD = 0.40


@bp.route("/new", methods=["GET", "POST"])
@login_required
def new():
    """Vehicle details + symptom checklist; on submit, predict and save."""
    catalogue = get_catalogue()
    form = DiagnosisForm()
    form.set_choices(catalogue)
    form.symptoms.choices = [(s.code, s.name) for s in Symptom.query.order_by(Symptom.code)]

    # "Find symptoms" without JavaScript, or a submit with notes or codes but no
    # ticks: tick what they mention and let the technician check it first.
    suggested = None
    if form.is_submitted() and ("suggest" in request.form or not form.symptoms.data):
        suggested = _suggest(form.notes.data, form.obd.data)
        form.symptoms.data = sorted(set(form.symptoms.data or []) | set(suggested["symptoms"]))
        if "suggest" not in request.form and not suggested["symptoms"]:
            suggested = None  # nothing to check: show the normal form errors
    if suggested is None and form.validate_on_submit():
        make, model = form.vehicle  # checked by the form: the model belongs to the make
        try:
            diagnosis = diagnosis_service.create_diagnosis(
                current_user, make, model, form.year.data, form.mileage.data, form.symptoms.data,
                obd.parse_codes(form.obd.data)[0],
            )
        except PredictorUnavailable:
            flash(t("The diagnosis model is not available, so no diagnosis was saved. "
                    "Please tell your manager."), "danger")
        else:
            flash(t("Diagnosis complete."), "success")
            return redirect(url_for("diagnosis.detail", diagnosis_id=diagnosis.id))

    return render_template(
        "diagnosis/new.html",
        form=form,
        groups=diagnosis_service.symptoms_by_group(),
        selected=set(form.symptoms.data or []),
        suggested=suggested,
        models_by_make=catalogue.as_dict(),
        other=OTHER,
        other_label=t(OTHER_LABEL),
    )


def _suggest(notes, codes_text):
    """Symptoms found in the notes and scan codes, plus what each code means."""
    codes, invalid = obd.parse_codes(codes_text)
    found = [obd.describe(code) for code in codes]
    symptoms = set(symptom_text.symptoms_in(notes)) | {s for c in found for s in c["symptoms"]}
    return {"symptoms": sorted(symptoms), "codes": found, "invalid": invalid}


@bp.route("/suggest", methods=["POST"])
@login_required
def suggest():
    """JSON for the "Find symptoms" button. Nothing is saved."""
    return jsonify(_suggest(request.form.get("notes", "")[:1000], request.form.get("obd", "")[:200]))


@bp.route("/<int:diagnosis_id>")
@login_required
def detail(diagnosis_id):
    """Result page: top 3 faults, recommended parts and the confirm form.

    ?fault=<id> picks which fault's recommended parts are shown (one of the
    top 3, or any fault chosen in the confirm form); default: the top match.
    """
    diagnosis = db.get_or_404(Diagnosis, diagnosis_id)
    return _render_detail(diagnosis, ConfirmForm(), request.args.get("fault", type=int))


@bp.route("/<int:diagnosis_id>/confirm", methods=["POST"])
@login_required
def confirm(diagnosis_id):
    """Save the actual fault and take the used parts out of stock (one transaction)."""
    diagnosis = db.get_or_404(Diagnosis, diagnosis_id)
    form = ConfirmForm()
    form.fault_id.choices = _fault_choices()
    parts, errors = parts_from_form(request.form)

    if form.validate_on_submit() and not errors:
        try:
            confirmation_service.confirm_diagnosis(
                diagnosis.id, current_user.id, form.fault_id.data, parts)
        except (ConfirmationError, StockError) as error:
            flash(t("Nothing was saved.") + " " + t(str(error)), "danger")
        else:
            flash(t("Fault confirmed and {count} part(s) taken out of stock.", count=len(parts)) if parts
                  else t("Fault confirmed."), "success")
            return redirect(url_for("diagnosis.detail", diagnosis_id=diagnosis.id))
    for message in errors:
        flash(t(message), "danger")
    return _render_detail(diagnosis, form, form.fault_id.data, posted=request.form)


def _fault_choices():
    """(id, name) of every fault category, for the "Actual fault" list."""
    return [(f.id, t(f.name)) for f in FaultCategory.query.order_by(FaultCategory.name)]


def _render_detail(diagnosis, form, fault_id=None, posted=None):
    """Draw the result page (shared by the GET page and a rejected confirm).

    posted: the submitted form data, so ticks and quantities are kept when
    a confirmation is rejected.
    """
    top3 = diagnosis_service.top3_for(diagnosis)
    form.fault_id.choices = _fault_choices()
    valid_ids = {fid for fid, _ in form.fault_id.choices}
    # Fault whose parts are listed: the requested one, else the top match.
    if fault_id not in valid_ids:
        fault_id = diagnosis.predicted_fault_id
    if not form.is_submitted():
        form.fault_id.data = fault_id  # the confirm form starts on the shown fault
    return render_template(
        "diagnosis/detail.html",
        diagnosis=diagnosis,
        top3=top3,
        low_confidence=bool(top3) and top3[0]["probability"] < LOW_CONFIDENCE_THRESHOLD,
        contributing=diagnosis_service.contributing_for(diagnosis),
        disclaimer=DISCLAIMER,
        obd_codes=[obd.describe(c) for c in (diagnosis.obd_codes or "").split()],
        form=form,
        shown_fault=db.session.get(FaultCategory, fault_id) if fault_id else None,
        recommended=confirmation_service.recommended_parts(fault_id) if fault_id else [],
        parts_used=confirmation_service.parts_used(diagnosis),
        posted=posted,
    )


def _history_filters():
    """Search and filters from the query string (the page and its export share them)."""
    status = request.args.get("status", "")
    return {
        "q": request.args.get("q", "").strip(),
        "make": request.args.get("make", ""),
        "fault": request.args.get("fault", 0, type=int),
        "status": status if status in diagnosis_service.STATUS_FILTERS else "",
    }


@bp.route("/history")
@login_required
def history():
    """Past diagnoses, newest first: text search plus make, fault and status filters."""
    f = _history_filters()
    pagination = diagnosis_service.search_diagnoses(
        f["q"], f["make"], f["fault"], f["status"], page=request.args.get("page", 1, type=int))
    return render_template(
        "diagnosis/history.html",
        pagination=pagination,
        filters=f,
        makes=diagnosis_service.diagnosis_makes(),
        faults=FaultCategory.query.order_by(FaultCategory.name).all(),
        statuses=diagnosis_service.STATUS_FILTERS,
        parts_used=confirmation_service.parts_used,
    )


@bp.route("/history/export.csv")
@login_required
def export_history():
    """Download the diagnosis history as CSV, with the same search and filters as the page."""
    f = _history_filters()
    return export_service.csv_download(
        export_service.diagnoses_csv(f["q"], f["make"], f["fault"], f["status"]), "diagnosis_history")
