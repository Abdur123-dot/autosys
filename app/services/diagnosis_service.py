"""Diagnosis logic: running a prediction, saving it and reading history."""
import csv
import json
from collections import OrderedDict

from app import db
from app.models import Diagnosis, Symptom
from app.services.audit import log_action
from app.services.predictor import get_predictor

# Order in which symptom groups appear on the checklist.
GROUP_ORDER = ["Noise", "Warning lights", "Leaks", "Performance", "Smell & Smoke", "Handling"]


def symptoms_by_group():
    """Return {group name: [Symptom, ...]} in checklist order."""
    groups = OrderedDict((g, []) for g in GROUP_ORDER)
    for symptom in Symptom.query.order_by(Symptom.code):
        groups.setdefault(symptom.group, []).append(symptom)
    return OrderedDict((g, items) for g, items in groups.items() if items)


def create_diagnosis(user, make, model, year, mileage, symptom_codes, obd_codes=()):
    """Predict the fault, save the diagnosis and its symptoms, and audit-log it.

    Args:
        user: the logged-in User running the diagnosis.
        make, model, year, mileage: vehicle details (no customer data).
        symptom_codes: selected symptom codes.
        obd_codes: scan codes read from the car (stored as evidence; the
            model does not use them, because it was not trained on codes).

    Returns:
        The saved Diagnosis.

    Raises:
        PredictorUnavailable: if the trained model is not loaded (nothing is saved).
    """
    result = get_predictor().predict(symptom_codes)
    top3 = result["top3"]
    best = top3[0] if top3 else None

    diagnosis = Diagnosis(
        user_id=user.id,
        make=make.strip(),
        model=model.strip(),
        year=year,
        mileage=mileage,
        predicted_fault_id=best["fault_id"] if best else None,
        confidence=best["probability"] if best else None,
        top3_json=json.dumps(top3),
        contributing_json=json.dumps(result["contributing_symptoms"]),
        symptoms=Symptom.query.filter(Symptom.code.in_(symptom_codes)).all(),
        obd_codes=" ".join(obd_codes) or None,
    )
    db.session.add(diagnosis)
    db.session.flush()  # assigns diagnosis.id for the audit log

    log_action(
        user.id,
        "diagnosis",
        "diagnosis",
        diagnosis.id,
        {
            "symptoms": list(symptom_codes),
            "predicted": best["fault_name"] if best else None,
            "contributing_symptoms": result["contributing_symptoms"],
            **({"obd_codes": list(obd_codes)} if obd_codes else {}),
        },
        commit=False,
    )
    db.session.commit()
    return diagnosis


def top3_for(diagnosis):
    """Decode the stored top-3 list of a diagnosis."""
    return json.loads(diagnosis.top3_json) if diagnosis.top3_json else []


def contributing_for(diagnosis):
    """The stored contributing symptoms of a diagnosis, as Symptom objects in order."""
    codes = json.loads(diagnosis.contributing_json) if diagnosis.contributing_json else []
    by_code = {s.code: s for s in diagnosis.symptoms}
    return [by_code[c] for c in codes if c in by_code]


# Values of the history page's "Status" filter.
STATUS_FILTERS = {"confirmed": "Confirmed", "unconfirmed": "Not confirmed"}


def diagnoses_query(query="", make="", fault_id=None, status=""):
    """SELECT of diagnoses newest first, optionally filtered (not paginated).

    Shared by the history page and its CSV export, so both apply the same filters.

    Args:
        query: text matched against make or model (case-insensitive).
        make: exact make, ignoring case ("" for all).
        fault_id: a fault category id. Matches the CONFIRMED fault where the
            technician confirmed one, otherwise the prediction (the same rule
            as the dashboard's fault chart).
        status: "confirmed", "unconfirmed" or "" for all.
    """
    stmt = (db.select(Diagnosis)
            # Load the parts-used movements in one extra query, not one per row.
            .options(db.selectinload(Diagnosis.movements))
            .order_by(Diagnosis.created_at.desc(), Diagnosis.id.desc()))
    query = (query or "").strip()
    if query:
        like = f"%{query}%"
        stmt = stmt.where(db.or_(Diagnosis.make.ilike(like), Diagnosis.model.ilike(like)))
    if make:
        stmt = stmt.where(db.func.lower(Diagnosis.make) == make.lower())
    if fault_id:
        final_fault = db.func.coalesce(Diagnosis.confirmed_fault_id, Diagnosis.predicted_fault_id)
        stmt = stmt.where(final_fault == fault_id)
    if status == "confirmed":
        stmt = stmt.where(Diagnosis.confirmed_fault_id.isnot(None))
    elif status == "unconfirmed":
        stmt = stmt.where(Diagnosis.confirmed_fault_id.is_(None))
    return stmt


def search_diagnoses(query="", make="", fault_id=None, status="", page=1, per_page=20):
    """One page of diagnoses_query() (same filters). Returns a Pagination object."""
    return db.paginate(diagnoses_query(query, make, fault_id, status),
                       page=page, per_page=per_page, error_out=False)


def diagnosis_makes():
    """The makes that appear in saved diagnoses, A-Z, for the history filter.

    Makes typed with different capitals ("toyota", "Toyota") are listed once.
    """
    makes = {}
    for make in db.session.scalars(db.select(Diagnosis.make).distinct()):
        makes.setdefault(make.lower(), make)
    return sorted(makes.values(), key=str.lower)


def confirmed_query(demo=False):
    """Confirmed diagnoses, oldest first: the workshop's own, or only the demo ones."""
    return (Diagnosis.query
            .filter(Diagnosis.confirmed_fault_id.isnot(None), Diagnosis.is_demo.is_(demo))
            .order_by(Diagnosis.id))


def write_confirmed_csv(file):
    """Write every real confirmed diagnosis to `file` as CSV, for retraining.

    Demo diagnoses are left out (see Diagnosis.is_demo). ml/train_diagnosis.py
    reads this file.

    Layout follows ml/data/processed/diagnosis.csv: vehicle columns, the
    label column "fault" (here the CONFIRMED fault, i.e. the real answer),
    then one 0/1 column per symptom code. predicted_fault is kept so the
    report can compare the model with the technicians. No customer data.

    Args:
        file: an open text file (or any object with write()).

    Returns:
        Number of diagnoses written.
    """
    codes = [s.code for s in Symptom.query.order_by(Symptom.id)]  # vocab order
    writer = csv.writer(file)
    writer.writerow(["diagnosis_id", "created_at", "make", "model", "year", "mileage",
                     "predicted_fault", "fault", "obd_codes", *codes])
    rows = confirmed_query().all()
    for d in rows:
        selected = {s.code for s in d.symptoms}
        writer.writerow([
            d.id, d.created_at.strftime("%Y-%m-%d %H:%M:%S"), d.make, d.model,
            d.year if d.year is not None else "", d.mileage if d.mileage is not None else "",
            d.predicted_fault.name if d.predicted_fault else "", d.confirmed_fault.name,
            d.obd_codes or "",
            *[int(code in selected) for code in codes],
        ])
    return len(rows)
