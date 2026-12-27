"""Confirming a diagnosis: the link between the diagnosis and inventory modules.

After a diagnosis the technician sees the parts the predicted fault usually
needs (fault_parts), confirms the ACTUAL fault and ticks the parts used.
confirm_diagnosis() then, in ONE database transaction:

    1. sets diagnoses.confirmed_fault_id (only if it is still empty, so a
       diagnosis can be confirmed once only),
    2. records one "usage" stock movement per part used, through
       stock_service.record_movement (stock goes down),
    3. writes a "confirm" row to audit_logs.

If any step fails (for example a part does not have enough stock) the whole
transaction is rolled back: the diagnosis stays unconfirmed and no stock
changes. The usage movements are demand, so they feed the next forecast.
"""
from app import db
from app.models import Diagnosis, FaultCategory, FaultPart, Part
from app.services import inventory_service, stock_service
from app.services.audit import log_action
from app.services.translation import t

# Largest quantity of one part accepted on the confirm form (catches typos).
MAX_QTY = 100


class ConfirmationError(ValueError):
    """Raised when a confirmation is not allowed (the message is user-friendly)."""


def recommended_parts(fault_id):
    """Parts the fault usually needs, with their current stock status.

    Returns:
        list of dicts {part, typical_qty, status} sorted by part number,
        where status is "ok", "low" or "out" (inventory_service.part_status).
    """
    links = (FaultPart.query.filter_by(fault_id=fault_id)
             .join(Part).order_by(Part.part_number).all())
    return [{"part": link.part, "typical_qty": link.typical_qty,
             "status": inventory_service.part_status(link.part)} for link in links]


def parts_used(diagnosis):
    """The usage movements recorded when the diagnosis was confirmed.

    Returns:
        list of (Part, qty used as a positive number), by part number.
    """
    rows = [m for m in diagnosis.movements if m.type == "usage"]
    return sorted(((m.part, -m.qty) for m in rows), key=lambda item: item[0].part_number)


def confirm_diagnosis(diagnosis_id, user_id, fault_id, parts):
    """Confirm the actual fault and take the used parts out of stock, all-or-nothing.

    Args:
        diagnosis_id: the Diagnosis to confirm.
        user_id: the technician/manager confirming it (for the audit log).
        fault_id: the actual fault (FaultCategory id) found in the workshop.
        parts: {part_id: qty used} for the ticked parts; may be empty when
            no parts were needed.

    Returns:
        The confirmed Diagnosis.

    Raises:
        ConfirmationError: unknown diagnosis/fault, already confirmed, or a
            bad quantity. Nothing is saved.
        stock_service.StockError: a part does not have enough stock (the
            message names the part). Nothing is saved.
    """
    diagnosis = db.session.get(Diagnosis, diagnosis_id)
    if diagnosis is None:
        raise ConfirmationError("Diagnosis not found.")
    fault = db.session.get(FaultCategory, fault_id)
    if fault is None:
        raise ConfirmationError("Choose the actual fault.")
    for part_id, qty in parts.items():
        if not isinstance(qty, int) or not 1 <= qty <= MAX_QTY:
            raise ConfirmationError(t("Each quantity used must be between 1 and {most}.", most=MAX_QTY))

    try:
        # Conditional UPDATE: only succeeds while confirmed_fault_id is still
        # empty. Done in SQL so two people pressing Confirm at the same time
        # cannot both confirm (and both take parts out of stock).
        result = db.session.execute(
            db.update(Diagnosis)
            .where(Diagnosis.id == diagnosis_id, Diagnosis.confirmed_fault_id.is_(None))
            .values(confirmed_fault_id=fault_id)
        )
        if result.rowcount != 1:
            raise ConfirmationError("This diagnosis has already been confirmed.")

        used = []
        for part_id, qty in parts.items():
            # commit=False: every movement joins this one transaction.
            movement = stock_service.record_movement(
                part_id, "usage", qty, diagnosis_id=diagnosis_id,
                note=f"Used in repair (diagnosis #{diagnosis_id})",
                user_id=user_id, commit=False,
            )
            used.append({"part_number": movement.part.part_number, "qty": qty})

        log_action(user_id, "confirm", "diagnosis", diagnosis_id, {
            "predicted": diagnosis.predicted_fault.name if diagnosis.predicted_fault else None,
            "confirmed": fault.name,
            "matches_prediction": diagnosis.predicted_fault_id == fault_id,
            "parts_used": used,
        }, commit=False)
        db.session.commit()
    except Exception:
        # Undo everything: the confirmed fault and any movements already added.
        db.session.rollback()
        raise

    db.session.refresh(diagnosis)
    return diagnosis
