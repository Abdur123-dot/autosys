"""Demo workshop activity, so a fresh install does not look empty in a demo.

`flask seed-demo` runs the normal workflow through the normal services, as a
workshop would over the last few weeks:

    technician runs a diagnosis   -> diagnosis_service.create_diagnosis
    (part short?) manager restocks -> stock_service.record_movement("restock")
    technician confirms the fault -> confirmation_service.confirm_diagnosis
                                     (parts used come out of stock)

Nothing is invented about the model:
- each demo diagnosis uses the symptoms of a REAL NHTSA complaint from the
  training data (ml/data/processed/diagnosis.csv), so the prediction, its
  confidence and the "prediction agreement" figure come from the real model;
- the confirmed fault is that complaint's real fault label, so the model is
  sometimes wrong, exactly as it is on the test set.

What IS demo data: the vehicles (common Gulf makes and models, checked
against the vehicle catalogue), the dates and times, who ran each
diagnosis, and which of the recommended parts were used. The services stamp
rows with "now", so afterwards the new rows are moved back to their demo
date (diagnosis, its stock movements and its audit-log rows together), so
the ledger still adds up. Random choices use random_state 42, so the demo
is the same every time. No customer data: vehicles only.
"""
import csv
import random
from datetime import datetime, timedelta, timezone

from app import db
from app.models import AuditLog, Diagnosis, FaultCategory, Part, StockMovement, Symptom, User
from app.services import confirmation_service, diagnosis_service, stock_service
from app.services.vehicle_catalogue import get_catalogue

RANDOM_STATE = 42

# Oman workshops work Saturday to Thursday, about 08:00 to 18:00 local time
# (UTC+4). Times are stored in UTC like everything else.
OMAN_OFFSET = timedelta(hours=4)
OPEN_HOUR, CLOSE_HOUR = 8, 18
FRIDAY = 4  # datetime.weekday(): Monday 0 ... Friday 4

# Vehicles commonly seen in Omani workshops, with a rough share each.
VEHICLES = [
    ("Toyota", "Land Cruiser", 9), ("Toyota", "Hilux", 9), ("Toyota", "Camry", 7),
    ("Toyota", "Corolla", 6), ("Toyota", "Land Cruiser Prado", 5), ("Toyota", "Yaris", 3),
    ("Nissan", "Patrol", 6), ("Nissan", "Sunny", 4), ("Nissan", "Altima", 3),
    ("Hyundai", "Elantra", 4), ("Hyundai", "Accent", 4), ("Hyundai", "Tucson", 3),
    ("Kia", "Sportage", 3), ("Kia", "Cerato", 2), ("Mitsubishi", "Pajero", 3),
    ("Mitsubishi", "L200", 2), ("Lexus", "LX", 2), ("Lexus", "ES", 2),
    ("Honda", "Accord", 2), ("Honda", "Civic", 2), ("Ford", "Ranger", 2),
    ("Chevrolet", "Tahoe", 2), ("GMC", "Yukon", 1), ("MG", "ZS", 2),
    ("Haval", "H6", 1), ("Mazda", "CX-5", 1),
]

# Share of each fault among the jobs (rough workshop mix, brakes most common).
FAULT_MIX = {
    "Brakes": 20, "Engine": 17, "Electrical": 17, "Steering & Suspension": 14,
    "Transmission": 10, "Fuel System": 10, "Cooling": 7, "Exhaust": 5,
}

CONFIRM_SHARE = 0.85      # older diagnoses that have been confirmed
UNCONFIRMED_DAYS = 2      # the last two days are still waiting for confirmation
PARTS_SHARE = 0.6         # confirmed repairs that needed a catalogue part (one part each)
DELIVERY_DAY = 5          # Saturday: the weekly supplier delivery tops up low parts


class DemoDataError(Exception):
    """The demo data cannot be added (for example, diagnoses already exist)."""


def _real_complaints(csv_path, symptom_codes):
    """Group the training complaints by fault: {fault: [[symptom codes], ...]}.

    Only complaints with 1 to 4 symptoms are kept: that is what a technician
    typically ticks.
    """
    by_fault = {}
    with open(csv_path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            codes = [c for c in symptom_codes if row.get(c) in ("1", "True", "true")]
            if 1 <= len(codes) <= 4:
                by_fault.setdefault(row["fault"], []).append(codes)
    return by_fault


def _check_vehicles(catalogue):
    """Fail early if a demo vehicle is not in the catalogue (the dropdowns)."""
    missing = [f"{make} {model}" for make, model, _w in VEHICLES
               if model not in catalogue.models(make)]
    if missing:
        raise DemoDataError("Not in the vehicle catalogue: " + ", ".join(missing))


def _working_times(rng, now, weeks):
    """Random job times on working days over the last `weeks` weeks, oldest first."""
    local_now = now + OMAN_OFFSET
    start = (local_now - timedelta(weeks=weeks)).replace(hour=0, minute=0, second=0, microsecond=0)
    times = []
    day = start
    while day.date() <= local_now.date():
        if day.weekday() != FRIDAY:
            jobs = rng.choices([0, 1, 2, 3], weights=[1, 4, 4, 2])[0]
            for _ in range(jobs):
                t = day + timedelta(hours=rng.uniform(OPEN_HOUR, CLOSE_HOUR - 1))
                if t < local_now:
                    times.append(t - OMAN_OFFSET)  # back to UTC
        day += timedelta(days=1)
    return sorted(times)


def _new_ids(model, after_id):
    """Ids of `model` rows created after `after_id`."""
    return [r[0] for r in db.session.query(model.id).filter(model.id > after_id)]


def _max_id(model):
    return db.session.query(db.func.max(model.id)).scalar() or 0


def _backdate(when, before):
    """Move every diagnosis, movement and audit row created since `before` to `when`."""
    for model, column in ((Diagnosis, "created_at"), (StockMovement, "date"),
                          (AuditLog, "created_at")):
        ids = _new_ids(model, before[model])
        if ids:
            db.session.execute(db.update(model).where(model.id.in_(ids)).values({column: when}))
    db.session.commit()


def _weekly_delivery(manager, when, summary):
    """Restock every part at or below its reorder point to twice that point.

    Done through stock_service like any delivery. Parts with reorder point 0
    are left alone.
    """
    before = {m: _max_id(m) for m in (Diagnosis, StockMovement, AuditLog)}
    for part in Part.query.order_by(Part.part_number):
        target = 2 * part.reorder_point
        if part.reorder_point > 0 and part.qty_in_stock <= part.reorder_point:
            stock_service.record_movement(part.id, "restock", target - part.qty_in_stock,
                                          note="Weekly supplier delivery", user_id=manager.id)
            summary["restocks"] += 1
    _backdate(when, before)


def seed_demo(csv_path, weeks=8, now=None):
    """Add a few weeks of realistic workshop activity. Returns a summary dict.

    Args:
        csv_path: the training data (ml/data/processed/diagnosis.csv).
        weeks: how far back the activity goes.
        now: "now" in UTC (tests pass a fixed time).

    Raises:
        DemoDataError: diagnoses already exist, users are missing, or a demo
            vehicle is not in the catalogue. Nothing is added.
    """
    if db.session.query(Diagnosis.id).first() is not None:
        raise DemoDataError("Diagnoses already exist; demo data is only added to a fresh database.")
    technician = User.query.filter_by(role="technician").first()
    manager = User.query.filter_by(role="manager").first()
    if technician is None or manager is None:
        raise DemoDataError("Run seed.py first: a manager and a technician are needed.")
    _check_vehicles(get_catalogue())

    rng = random.Random(RANDOM_STATE)
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    symptom_codes = [s.code for s in Symptom.query.order_by(Symptom.code)]
    complaints = _real_complaints(csv_path, symptom_codes)
    faults = {f.name: f for f in FaultCategory.query}

    summary = {"diagnoses": 0, "confirmed": 0, "matches": 0, "parts_used": 0, "restocks": 0}
    vehicles = [(make, model) for make, model, _w in VEHICLES]
    vehicle_weights = [w for _m, _n, w in VEHICLES]
    fault_names = list(FAULT_MIX)
    fault_weights = list(FAULT_MIX.values())

    delivered = set()
    for when in _working_times(rng, now, weeks):
        local = when + OMAN_OFFSET
        if local.weekday() == DELIVERY_DAY and local.date() not in delivered:
            delivered.add(local.date())
            opening = local.replace(hour=OPEN_HOUR, minute=0, second=0, microsecond=0)
            _weekly_delivery(manager, opening - OMAN_OFFSET, summary)
        fault_name = rng.choices(fault_names, weights=fault_weights)[0]
        codes = rng.choice(complaints[fault_name])
        make, model = rng.choices(vehicles, weights=vehicle_weights)[0]
        year = rng.randint(2010, 2024)
        age = max(now.year - year, 1)
        mileage = int(round(age * rng.uniform(12_000, 26_000), -2))
        user = technician if rng.random() < 0.75 else manager

        before = {m: _max_id(m) for m in (Diagnosis, StockMovement, AuditLog)}
        diagnosis = diagnosis_service.create_diagnosis(user, make, model, year, mileage, codes)
        diagnosis.is_demo = True  # keeps it out of the retraining export
        db.session.commit()
        summary["diagnoses"] += 1

        recent = (now - when) < timedelta(days=UNCONFIRMED_DAYS)
        if not recent and rng.random() < CONFIRM_SHARE:
            fault = faults[fault_name]
            parts = {}
            if rng.random() < PARTS_SHARE:
                options = confirmation_service.recommended_parts(fault.id)
                for item in rng.sample(options, k=min(len(options), 1)):
                    part, qty = item["part"], item["typical_qty"]
                    if part.qty_in_stock < qty:
                        # The workshop orders the part in before the repair.
                        stock_service.record_movement(
                            part.id, "restock", max(qty, part.reorder_point + qty),
                            note="Supplier delivery", user_id=manager.id)
                        summary["restocks"] += 1
                    parts[part.id] = qty
            confirmation_service.confirm_diagnosis(diagnosis.id, user.id, fault.id, parts)
            summary["confirmed"] += 1
            summary["matches"] += diagnosis.predicted_fault_id == fault.id
            summary["parts_used"] += sum(parts.values())

        _backdate(when, before)

    bad = [p.part_number for p in Part.query
           if p.qty_in_stock != stock_service.ledger_balance(p.id)]
    summary["ledger_mismatches"] = len(bad)
    return summary
