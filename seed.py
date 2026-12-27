"""Reset the database and fill it with starter data.

Usage:
    python seed.py                 reset, seed, then refresh the forecasts
    python seed.py --no-forecast   skip the forecast refresh (faster)

WARNING: this drops every table and recreates it, so all existing data is
lost. Run `flask backup-db` first if you want to keep it.

It creates:
    - 2 login users (a manager and a technician)
    - 8 fault categories
    - 27 symptoms, also written to ml/artifacts/symptom_vocab.json, which the
      ML scripts read so the model and the app use the same symptom codes
    - 41 spare parts, each with an "Opening stock"
      adjustment recorded through stock_service, so for every part
      qty_in_stock == the sum of its (non-historical) movements. Lead times
      and the forecast parts' stock levels are demo-data choices explained
      above PARTS; after the forecast refresh about 5-7 parts are low/out
    - fault_parts links (3-6 typical parts per fault)
    - about 4 years of historical sales for 30 parts from the carparts
      dataset, if ml/prepare_sales_data.py has been run (is_historical rows
      that do not change stock; see app/services/sales_history.py)
    - the trained diagnosis and forecast models in model_registry, if
      ml/train_diagnosis.py / ml/evaluate_forecast.py have been run (their
      metrics files are read from ml/artifacts/)
    - 3-month forecasts for every part with 12+ months of demand, with
      reorder points recalculated from them (app/services/forecast_job.py)
"""
import argparse
import json
import math
import os
from datetime import datetime

import numpy as np

from app import create_app, db
from app.models import (
    AuditLog,
    Diagnosis,
    FaultCategory,
    FaultPart,
    Forecast,
    ModelRegistry,
    Part,
    StockMovement,
    Symptom,
    User,
    diagnosis_symptoms,
)
from app.services import forecast_job, reorder, sales_history, stock_service
from app.services.model_registry import register_model

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
SYMPTOM_VOCAB_PATH = os.path.join(BASE_DIR, "ml", "artifacts", "symptom_vocab.json")
DIAGNOSIS_METRICS_PATH = os.path.join(BASE_DIR, "ml", "artifacts", "diagnosis_metrics.json")
FORECAST_METRICS_PATH = os.path.join(BASE_DIR, "ml", "artifacts", "forecast_metrics.json")

# Development logins (shown in the README). Change them before any real use.
USERS = [
    ("Workshop Manager", "manager@autosys.local", "Manager@123", "manager"),
    ("Workshop Technician", "tech@autosys.local", "Tech@123", "technician"),
]

FAULT_CATEGORIES = [
    ("Engine", "Problems with combustion, ignition, timing or internal engine parts."),
    ("Brakes", "Worn pads or discs, hydraulic faults and ABS issues."),
    ("Electrical", "Battery, charging, starting, lighting and wiring faults."),
    ("Transmission", "Gearbox, clutch and driveline faults affecting gear changes."),
    ("Steering & Suspension", "Worn shocks, joints and steering components affecting handling."),
    ("Cooling", "Coolant leaks, overheating, radiator, thermostat and water pump faults."),
    ("Fuel System", "Fuel delivery, injection and air-fuel mixture problems."),
    ("Exhaust", "Leaks, damaged silencers, catalytic converter and sensor faults."),
]

# (code, name, group). The code prefix matches the group's first letter.
SYMPTOMS = [
    ("N01", "Squealing noise when braking", "Noise"),
    ("N02", "Grinding noise when braking", "Noise"),
    ("N03", "Knocking or ticking from the engine", "Noise"),
    ("N04", "Clunking over bumps", "Noise"),
    ("N05", "Whining noise when turning the steering", "Noise"),
    ("N06", "Loud rattling or roaring from underneath", "Noise"),
    ("W01", "Check engine light on", "Warning lights"),
    ("W02", "Battery / charging light on", "Warning lights"),
    ("W03", "ABS warning light on", "Warning lights"),
    ("W04", "Temperature warning light on", "Warning lights"),
    ("W05", "Oil pressure light on", "Warning lights"),
    ("L01", "Coolant leak (green or orange fluid)", "Leaks"),
    ("L02", "Oil leak under the engine", "Leaks"),
    ("L03", "Red fluid leak (transmission or power steering)", "Leaks"),
    ("L04", "Brake fluid leak near a wheel", "Leaks"),
    ("P01", "Engine cranks but will not start", "Performance"),
    ("P02", "Rough idle or engine misfire", "Performance"),
    ("P03", "Loss of power when accelerating", "Performance"),
    ("P04", "Gears slipping or delayed shifting", "Performance"),
    ("P05", "Engine overheating", "Performance"),
    ("P06", "Dim lights or intermittent electrical faults", "Performance"),
    ("S01", "Burning smell", "Smell & Smoke"),
    ("S02", "Blue or white smoke from the exhaust", "Smell & Smoke"),
    ("S03", "Strong fuel smell", "Smell & Smoke"),
    ("H01", "Vehicle pulls to one side", "Handling"),
    ("H02", "Steering wheel vibrates", "Handling"),
    ("H03", "Soft or spongy brake pedal", "Handling"),
]

# (part_number, name, category, unit_price OMR, qty_in_stock, reorder_point, lead_time_days)
#
# DELIBERATE DEMO-DATA CHOICES (not real workshop data):
#
# Lead time by sourcing, typical for a workshop in Oman:
#   - Locally stocked (3-7 days): fast-moving consumables and service items a
#     Muscat distributor keeps on the shelf: oils and fluids, filters, spark
#     plugs, brake pads/discs, batteries, bulbs, hoses, gaskets, thermostats,
#     shocks and suspension joints.
#   - Imported (21-45 days): expensive or model-specific parts usually ordered
#     from the UAE, Japan or Europe: electrical modules and sensors (alternator,
#     starter, ABS / crankshaft / oxygen sensors, ignition coil), transmission
#     parts (filter kit, clutch, mount, CV axle), fuel pump and injectors,
#     timing belt kit, brake caliper, engine mount, radiator, water pump,
#     power steering pump and the muffler.
#   No column records this; the lead time itself shows it.
#
# qty_in_stock and reorder_point in this table are used as-is for the 11
# parts without sales history. For the 30 forecast parts they are replaced
# by demand_based_stock() below when the sales history is imported (most
# tests seed without it and keep these table values).
# ELE-3003 (marked "low") starts at its reorder point.
PARTS = [
    # Engine
    ("ENG-1001", "Spark Plug (Iridium)", "Engine", 3.250, 60, 20, 4),
    ("ENG-1002", "Ignition Coil", "Engine", 18.500, 12, 6, 28),
    ("ENG-1003", "Engine Oil 5W-30 Synthetic 4L", "Engine", 12.900, 35, 15, 3),
    ("ENG-1004", "Oil Filter", "Engine", 2.400, 50, 20, 3),
    ("ENG-1005", "Timing Belt Kit", "Engine", 42.000, 4, 3, 30),
    ("ENG-1006", "Valve Cover Gasket", "Engine", 6.750, 3, 4, 7),  # low
    ("ENG-1007", "Engine Mount", "Engine", 22.500, 6, 3, 35),
    # Brakes
    ("BRK-2001", "Front Brake Pad Set", "Brakes", 14.500, 24, 10, 4),
    ("BRK-2002", "Rear Brake Pad Set", "Brakes", 12.000, 18, 8, 4),
    ("BRK-2003", "Front Brake Disc (Rotor)", "Brakes", 19.800, 10, 6, 7),
    ("BRK-2004", "Brake Fluid DOT 4 1L", "Brakes", 3.600, 5, 10, 3),  # low
    ("BRK-2005", "Front Brake Caliper", "Brakes", 38.000, 4, 2, 30),
    ("BRK-2006", "ABS Wheel Speed Sensor", "Brakes", 16.250, 6, 3, 35),
    # Electrical
    ("ELE-3001", "Car Battery 12V 70Ah", "Electrical", 32.000, 10, 5, 3),
    ("ELE-3002", "Alternator", "Electrical", 85.000, 3, 2, 40),
    ("ELE-3003", "Starter Motor", "Electrical", 72.500, 2, 2, 45),  # low
    ("ELE-3004", "Headlight Bulb H4", "Electrical", 2.750, 40, 15, 3),
    ("ELE-3005", "Crankshaft Position Sensor", "Electrical", 14.000, 7, 3, 28),
    # Transmission
    ("TRN-4001", "Automatic Transmission Fluid 4L", "Transmission", 15.500, 20, 8, 5),
    ("TRN-4002", "Transmission Filter Kit", "Transmission", 11.750, 8, 4, 21),
    ("TRN-4003", "Clutch Kit", "Transmission", 68.000, 3, 2, 40),
    ("TRN-4004", "Transmission Mount", "Transmission", 19.000, 5, 2, 30),
    ("TRN-4005", "CV Axle Assembly", "Transmission", 45.000, 4, 2, 35),
    # Steering & Suspension
    ("SUS-5001", "Front Shock Absorber", "Steering & Suspension", 28.500, 8, 4, 7),
    ("SUS-5002", "Rear Shock Absorber", "Steering & Suspension", 24.000, 8, 4, 7),
    ("SUS-5003", "Outer Tie Rod End", "Steering & Suspension", 9.500, 10, 4, 5),
    ("SUS-5004", "Lower Ball Joint", "Steering & Suspension", 11.250, 9, 4, 5),
    ("SUS-5005", "Stabilizer Link", "Steering & Suspension", 6.800, 14, 6, 5),
    ("SUS-5006", "Power Steering Fluid 1L", "Steering & Suspension", 3.900, 15, 6, 3),
    ("SUS-5007", "Power Steering Pump", "Steering & Suspension", 64.000, 2, 1, 45),
    # Cooling
    ("COO-6001", "Radiator", "Cooling", 55.000, 3, 2, 30),
    ("COO-6002", "Water Pump", "Cooling", 26.500, 5, 3, 21),
    ("COO-6003", "Thermostat with Gasket", "Cooling", 8.250, 4, 5, 6),  # low
    ("COO-6004", "Coolant Concentrate 4L", "Cooling", 7.500, 25, 10, 3),
    ("COO-6005", "Upper Radiator Hose", "Cooling", 5.900, 9, 4, 5),
    # Fuel System
    ("FUE-7001", "Fuel Pump Assembly", "Fuel System", 58.000, 3, 2, 40),
    ("FUE-7002", "Fuel Filter", "Fuel System", 6.400, 2, 6, 4),  # low
    ("FUE-7003", "Fuel Injector", "Fuel System", 29.000, 8, 4, 28),
    # Exhaust
    ("EXH-8001", "Oxygen (Lambda) Sensor", "Exhaust", 24.500, 6, 3, 28),
    ("EXH-8002", "Rear Muffler / Silencer", "Exhaust", 36.000, 3, 2, 21),
    ("EXH-8003", "Exhaust Manifold Gasket", "Exhaust", 4.800, 10, 4, 6),
]

# Opening stock of the 30 forecast parts (DELIBERATE DEMO-DATA CHOICE).
# The carparts parts sell only ~0.2-3.7 units a month, so fixed stock levels
# such as 50 oil filters would be decades of stock. Instead each part's
# stock is set from its own recent demand, so the demo shows a realistic mix
# after the seed's forecast refresh. With a fixed random seed (42) the parts
# are shuffled and:
#   - the first STOCK_OUT parts start with 0 (out of stock),
#   - the next STOCK_LOW parts start between 1 and their estimated reorder point,
#   - the rest start at the estimated reorder point plus 1-3 months of demand.
# Together with ELE-3003 that gives about 5-7 low/out parts.
STOCK_SEED = 42
STOCK_OUT = 2
STOCK_LOW = 4
RECENT_MONTHS = 12  # "recent average monthly demand" = mean of the last 12 months


def demand_based_stock(path=sales_history.HISTORY_CSV):
    """Opening (qty_in_stock, reorder_point) for each part in the sales history.

    The reorder point is estimated with the same formula the forecast job
    uses (app/services/reorder.py), taking the recent average demand as the
    forecast. The seed's forecast refresh then replaces it with the real one;
    without a refresh (tests, --no-forecast) the estimate stays.

    Returns:
        {part_number: (qty_in_stock, reorder_point)}; empty if the history
        file does not exist (run ml/prepare_sales_data.py).
    """
    if not os.path.exists(path):
        return {}
    history = sales_history.load_history(path)
    lead_time = {number: row[-1] for number, *row in PARTS}
    rng = np.random.default_rng(STOCK_SEED)
    plan = {}
    for i, number in enumerate(rng.permutation(sorted(history["part_number"].unique()))):
        demand = history[history["part_number"] == number].sort_values("month_index")["qty"]
        avg = demand.iloc[-RECENT_MONTHS:].mean()
        lead = lead_time[number]
        estimated_rop = reorder.reorder_point(avg, lead, reorder.safety_stock(demand, lead))
        if i < STOCK_OUT:
            stock = 0
        elif i < STOCK_OUT + STOCK_LOW:
            stock = int(rng.integers(1, estimated_rop + 1))
        else:
            stock = estimated_rop + math.ceil(avg * rng.uniform(1, 3))
        plan[str(number)] = (int(stock), int(estimated_rop))
    return plan


# fault name -> list of (part_number, typical_qty)
FAULT_PARTS = {
    "Engine": [
        ("ENG-1001", 4), ("ENG-1002", 1), ("ENG-1003", 1), ("ENG-1004", 1),
        ("ENG-1005", 1), ("ENG-1006", 1),
    ],
    "Brakes": [
        ("BRK-2001", 1), ("BRK-2002", 1), ("BRK-2003", 2), ("BRK-2004", 1),
        ("BRK-2006", 1),
    ],
    "Electrical": [
        ("ELE-3001", 1), ("ELE-3002", 1), ("ELE-3003", 1), ("ELE-3004", 2),
        ("ELE-3005", 1),
    ],
    "Transmission": [
        ("TRN-4001", 2), ("TRN-4002", 1), ("TRN-4003", 1), ("TRN-4004", 1),
    ],
    "Steering & Suspension": [
        ("SUS-5001", 2), ("SUS-5003", 2), ("SUS-5004", 2), ("SUS-5005", 2),
        ("SUS-5006", 1), ("SUS-5007", 1),
    ],
    "Cooling": [
        ("COO-6001", 1), ("COO-6002", 1), ("COO-6003", 1), ("COO-6004", 1),
        ("COO-6005", 1),
    ],
    "Fuel System": [
        ("FUE-7001", 1), ("FUE-7002", 1), ("FUE-7003", 4), ("EXH-8001", 1),
    ],
    "Exhaust": [
        ("EXH-8001", 1), ("EXH-8002", 1), ("EXH-8003", 1),
    ],
}


def write_symptom_vocab():
    """Save the symptom list to ml/artifacts/symptom_vocab.json.

    This JSON file is the single source of truth for symptom codes shared
    by the web app (symptoms table) and the ML training scripts.
    """
    vocab = [{"code": c, "name": n, "group": g} for c, n, g in SYMPTOMS]
    os.makedirs(os.path.dirname(SYMPTOM_VOCAB_PATH), exist_ok=True)
    with open(SYMPTOM_VOCAB_PATH, "w", encoding="utf-8") as f:
        json.dump(vocab, f, indent=2)
        f.write("\n")
    return vocab


def seed(with_sales_history=True, with_forecast=True):
    """Drop and recreate all tables, then insert the starter data.

    Args:
        with_sales_history: also import the carparts sales history (if
            ml/data/processed/sales_history.csv exists). Most tests pass
            False so they start from a small, predictable ledger.
        with_forecast: run the forecast job at the end, which also replaces
            the seeded reorder points of forecast parts. Tests pass False
            (it is slow and changes the reorder points they rely on).

    Returns:
        The forecast job's result dict, or None if it was not run.
    """
    db.drop_all()
    db.create_all()

    for name, email, password, role in USERS:
        user = User(name=name, email=email, role=role)
        user.set_password(password)
        db.session.add(user)

    faults = {}
    for name, description in FAULT_CATEGORIES:
        faults[name] = FaultCategory(name=name, description=description)
        db.session.add(faults[name])

    # Insert symptoms from the vocab file contents so both always match.
    for item in write_symptom_vocab():
        db.session.add(Symptom(**item))

    # Parts start at 0; the opening stock is then added as a movement below.
    opening = {number: (qty, rop) for number, _n, _c, _p, qty, rop, _l in PARTS}
    if with_sales_history:  # stock based on demand only makes sense with the demand loaded
        opening.update(demand_based_stock())
    parts = {}
    for number, name, category, price, _qty, _rop, lead in PARTS:
        parts[number] = Part(
            part_number=number,
            name=name,
            category=category,
            unit_price=price,
            qty_in_stock=0,
            reorder_point=opening[number][1],
            lead_time_days=lead,
        )
        db.session.add(parts[number])

    for fault_name, links in FAULT_PARTS.items():
        for number, typical_qty in links:
            db.session.add(
                FaultPart(fault=faults[fault_name], part=parts[number], typical_qty=typical_qty)
            )

    db.session.commit()

    # Opening stock goes through stock_service like every other stock change,
    # so the ledger adds up to qty_in_stock. It is starter data, not a user
    # action, so no audit_logs row is written.
    for number, (qty, _rop) in opening.items():
        if qty > 0:
            stock_service.record_movement(parts[number].id, "adjust", qty,
                                          note="Opening stock", audit=False)

    if with_sales_history and os.path.exists(sales_history.HISTORY_CSV):
        sales_history.import_sales_history()

    register_existing_model("diagnosis", DIAGNOSIS_METRICS_PATH)
    register_existing_model("forecast", FORECAST_METRICS_PATH)

    if with_forecast:
        return forecast_job.refresh_all_forecasts()
    return None


def register_existing_model(module, metrics_path):
    """Re-register a trained model ("diagnosis" or "forecast"), if there is one.

    Resetting the database empties model_registry, but the metrics file in
    ml/artifacts/ written by the training/evaluation script is still there.
    It holds everything needed to list the model again as the active one.
    """
    if not os.path.exists(metrics_path):
        return
    with open(metrics_path, encoding="utf-8") as f:
        info = json.load(f)
    register_model(
        module,
        info["best_model"],
        info["version"],
        info["registry_metrics"],
        trained_at=datetime.fromisoformat(info["trained_at"]),
    )


def print_counts():
    """Print how many rows each table now holds."""
    tables = [
        ("users", User), ("symptoms", Symptom), ("fault_categories", FaultCategory),
        ("parts", Part), ("fault_parts", FaultPart), ("diagnoses", Diagnosis),
        ("stock_movements", StockMovement), ("forecasts", Forecast),
        ("model_registry", ModelRegistry), ("audit_logs", AuditLog),
    ]
    print("Row counts:")
    for name, model in tables:
        print(f"  {name:<20}{db.session.query(model).count():>5}")
    count = db.session.query(diagnosis_symptoms).count()
    print(f"  {'diagnosis_symptoms':<20}{count:>5}")
    low = [p.part_number for p in Part.query.order_by(Part.part_number) if p.is_low_stock]
    print(f"Low-stock parts ({len(low)}): {', '.join(low)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Reset the database and load starter data.")
    parser.add_argument("--no-forecast", action="store_true",
                        help="do not run the forecast refresh at the end")
    args = parser.parse_args()

    app = create_app()
    with app.app_context():
        forecast = seed(with_forecast=not args.no_forecast)
        print(f"Database reset and seeded: {db.engine.url}")
        print(f"Symptom vocabulary written to {SYMPTOM_VOCAB_PATH}")
        if forecast:
            print(f"Forecasts ({forecast['model']}): {len(forecast['updated'])} parts updated, "
                  f"{len(forecast['skipped'])} skipped, {forecast['seconds']} s")
        print_counts()
