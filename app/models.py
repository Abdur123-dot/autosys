"""Database models (one class per table of the design).

Each class maps to one table through Flask-SQLAlchemy. Relationships let
the code navigate between rows (for example `diagnosis.symptoms` or
`part.movements`) without writing joins by hand.

Note: no customer personal data is stored anywhere - only vehicle details.
"""
from datetime import datetime, timezone

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from app import db, login_manager


def utcnow():
    """Current UTC time without timezone info (SQLite stores naive datetimes)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


# Allowed values for the "choice" columns, kept in one place so forms,
# services and check constraints all use the same lists.
ROLES = ("manager", "technician")
MOVEMENT_TYPES = ("sale", "usage", "restock", "adjust")


# ---------------------------------------------------------------------------
# Users and authentication
# ---------------------------------------------------------------------------
class User(UserMixin, db.Model):
    """A workshop staff member who can log in (manager or technician).

    UserMixin supplies what Flask-Login needs (is_authenticated, get_id, ...).
    Passwords are never stored in plain text, only as a salted hash.
    """

    __tablename__ = "users"
    __table_args__ = (
        db.CheckConstraint(f"role IN {ROLES}", name="ck_users_role"),
    )

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="technician")

    diagnoses = db.relationship("Diagnosis", back_populates="user")
    audit_logs = db.relationship("AuditLog", back_populates="user")

    def set_password(self, password):
        """Hash `password` with werkzeug and store the hash."""
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        """Return True if `password` matches the stored hash."""
        return check_password_hash(self.password_hash, password)

    @property
    def is_manager(self):
        """True for managers (who can access every page)."""
        return self.role == "manager"

    def __repr__(self):
        return f"<User {self.email} ({self.role})>"


@login_manager.user_loader
def load_user(user_id):
    """Tell Flask-Login how to reload a user from the id kept in the session."""
    return db.session.get(User, int(user_id))


# ---------------------------------------------------------------------------
# Diagnosis reference data
# ---------------------------------------------------------------------------
class Symptom(db.Model):
    """A symptom a technician can select, e.g. "Grinding noise when braking".

    The same list is stored in ml/artifacts/symptom_vocab.json so the ML
    model and the web app always agree on the symptom codes.
    """

    __tablename__ = "symptoms"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(10), unique=True, nullable=False)
    name = db.Column(db.String(120), nullable=False)
    group = db.Column(db.String(50), nullable=False)  # e.g. Noise, Leaks

    def __repr__(self):
        return f"<Symptom {self.code} {self.name}>"


class FaultCategory(db.Model):
    """A fault class the diagnosis model can predict, e.g. "Brakes"."""

    __tablename__ = "fault_categories"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(60), unique=True, nullable=False)
    description = db.Column(db.String(255))

    # Parts usually needed to repair this fault (via the fault_parts table).
    fault_parts = db.relationship(
        "FaultPart", back_populates="fault", cascade="all, delete-orphan"
    )

    def __repr__(self):
        return f"<FaultCategory {self.name}>"


# ---------------------------------------------------------------------------
# Inventory
# ---------------------------------------------------------------------------
class Part(db.Model):
    """A spare part held in the workshop's stock.

    qty_in_stock must only be changed through a StockMovement row
    (project coding rule), never edited directly.
    """

    __tablename__ = "parts"

    id = db.Column(db.Integer, primary_key=True)
    part_number = db.Column(db.String(30), unique=True, nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    category = db.Column(db.String(60), nullable=False)
    # OMR has 3 decimal places (1 OMR = 1000 baisa).
    unit_price = db.Column(db.Numeric(10, 3), nullable=False, default=0)
    qty_in_stock = db.Column(db.Integer, nullable=False, default=0)
    reorder_point = db.Column(db.Integer, nullable=False, default=0)
    lead_time_days = db.Column(db.Integer, nullable=False, default=7)

    fault_parts = db.relationship(
        "FaultPart", back_populates="part", cascade="all, delete-orphan"
    )
    movements = db.relationship("StockMovement", back_populates="part")
    forecasts = db.relationship("Forecast", back_populates="part")

    @property
    def is_low_stock(self):
        """True when stock has fallen to or below the reorder point."""
        return self.qty_in_stock <= self.reorder_point

    def __repr__(self):
        return f"<Part {self.part_number} {self.name}>"


class FaultPart(db.Model):
    """Link table: which parts a fault typically needs, and how many.

    Used to recommend parts after a diagnosis.
    """

    __tablename__ = "fault_parts"

    fault_id = db.Column(
        db.Integer, db.ForeignKey("fault_categories.id"), primary_key=True
    )
    part_id = db.Column(db.Integer, db.ForeignKey("parts.id"), primary_key=True)
    typical_qty = db.Column(db.Integer, nullable=False, default=1)

    fault = db.relationship("FaultCategory", back_populates="fault_parts")
    part = db.relationship("Part", back_populates="fault_parts")

    def __repr__(self):
        return f"<FaultPart fault={self.fault_id} part={self.part_id} x{self.typical_qty}>"


# ---------------------------------------------------------------------------
# Diagnoses
# ---------------------------------------------------------------------------
# Plain many-to-many table: which symptoms were selected for a diagnosis.
diagnosis_symptoms = db.Table(
    "diagnosis_symptoms",
    db.Column(
        "diagnosis_id", db.Integer, db.ForeignKey("diagnoses.id"), primary_key=True
    ),
    db.Column("symptom_id", db.Integer, db.ForeignKey("symptoms.id"), primary_key=True),
)


class Diagnosis(db.Model):
    """One diagnosis request: vehicle details, selected symptoms and the result.

    predicted_fault_id is the model's answer; confirmed_fault_id is filled in
    when the technician confirms the actual fault (decision support only).
    """

    __tablename__ = "diagnoses"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    make = db.Column(db.String(50), nullable=False)
    model = db.Column(db.String(50), nullable=False)
    year = db.Column(db.Integer)
    mileage = db.Column(db.Integer)  # kilometres
    predicted_fault_id = db.Column(db.Integer, db.ForeignKey("fault_categories.id"))
    confidence = db.Column(db.Float)  # probability of the top prediction, 0-1
    top3_json = db.Column(db.Text)  # JSON list of the 3 best faults with probabilities
    # JSON list of the (up to 3) selected symptom codes that pushed most
    # towards the top prediction, e.g. ["N02", "H03"].
    contributing_json = db.Column(db.Text)
    confirmed_fault_id = db.Column(db.Integer, db.ForeignKey("fault_categories.id"))
    # OBD-II codes read from the car, e.g. "P0301 P0420" (optional).
    obd_codes = db.Column(db.String(200))
    # True for rows made by `flask seed-demo`. They reuse NHTSA complaints, so
    # they must never be exported as workshop training data.
    is_demo = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    user = db.relationship("User", back_populates="diagnoses")
    predicted_fault = db.relationship("FaultCategory", foreign_keys=[predicted_fault_id])
    confirmed_fault = db.relationship("FaultCategory", foreign_keys=[confirmed_fault_id])
    symptoms = db.relationship("Symptom", secondary=diagnosis_symptoms)
    movements = db.relationship("StockMovement", back_populates="diagnosis")

    def __repr__(self):
        return f"<Diagnosis {self.id} {self.make} {self.model}>"


# ---------------------------------------------------------------------------
# Stock movements and forecasting
# ---------------------------------------------------------------------------
class StockMovement(db.Model):
    """Every change to a part's stock level is recorded here.

    type: sale | usage (used in a repair) | restock | adjust (correction).
    qty is positive for stock coming in and negative for stock going out.
    Sales and usage history feed the demand forecast.

    is_historical marks sales that happened BEFORE the current stock count
    was taken (the carparts history and CSV imports). They never changed
    qty_in_stock, so they are left out of the stock balance:
        qty_in_stock == sum(qty of movements where is_historical is False)
    They are still real demand, so the forecast uses them.
    """

    __tablename__ = "stock_movements"
    __table_args__ = (
        db.CheckConstraint(f"type IN {MOVEMENT_TYPES}", name="ck_stock_movements_type"),
    )

    id = db.Column(db.Integer, primary_key=True)
    part_id = db.Column(db.Integer, db.ForeignKey("parts.id"), nullable=False, index=True)
    type = db.Column(db.String(10), nullable=False)
    qty = db.Column(db.Integer, nullable=False)
    diagnosis_id = db.Column(db.Integer, db.ForeignKey("diagnoses.id"))  # set for usage
    date = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    note = db.Column(db.String(255))
    is_historical = db.Column(db.Boolean, nullable=False, default=False, index=True)

    part = db.relationship("Part", back_populates="movements")
    diagnosis = db.relationship("Diagnosis", back_populates="movements")

    def __repr__(self):
        return f"<StockMovement {self.type} {self.qty:+d} part={self.part_id}>"


class Forecast(db.Model):
    """A stored demand forecast for one part, model and period.

    Written by the batch forecasting job; pages only read this table.
    """

    __tablename__ = "forecasts"
    __table_args__ = (
        db.UniqueConstraint("part_id", "model_name", "period", name="uq_forecast_period"),
    )

    id = db.Column(db.Integer, primary_key=True)
    part_id = db.Column(db.Integer, db.ForeignKey("parts.id"), nullable=False, index=True)
    model_name = db.Column(db.String(30), nullable=False)  # e.g. ARIMA, Prophet, Croston
    period = db.Column(db.Date, nullable=False)  # first day of the forecast period
    predicted_qty = db.Column(db.Float, nullable=False)
    lower = db.Column(db.Float)  # lower bound of the prediction interval
    upper = db.Column(db.Float)  # upper bound of the prediction interval
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    part = db.relationship("Part", back_populates="forecasts")

    def __repr__(self):
        return f"<Forecast part={self.part_id} {self.model_name} {self.period}>"


class ModelRegistry(db.Model):
    """Record of every trained ML model, its metrics and which one is in use."""

    __tablename__ = "model_registry"
    __table_args__ = (
        db.UniqueConstraint("module", "name", "version", name="uq_model_version"),
    )

    id = db.Column(db.Integer, primary_key=True)
    module = db.Column(db.String(20), nullable=False)  # "diagnosis" or "forecast"
    name = db.Column(db.String(60), nullable=False)
    version = db.Column(db.String(20), nullable=False)
    metrics_json = db.Column(db.Text)  # JSON dict, e.g. {"accuracy": 0.91}
    trained_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    is_active = db.Column(db.Boolean, nullable=False, default=False)

    def __repr__(self):
        return f"<ModelRegistry {self.module}/{self.name} v{self.version}>"


# ---------------------------------------------------------------------------
# Audit trail
# ---------------------------------------------------------------------------
class AuditLog(db.Model):
    """Who did what and when (written by app/services/audit.py).

    user_id is nullable so actions without a logged-in user (for example a
    failed login) can still be recorded.
    """

    __tablename__ = "audit_logs"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), index=True)
    action = db.Column(db.String(50), nullable=False)  # e.g. login, stock_movement
    entity = db.Column(db.String(50))  # e.g. part, diagnosis
    entity_id = db.Column(db.Integer)
    details = db.Column(db.Text)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    user = db.relationship("User", back_populates="audit_logs")

    def __repr__(self):
        return f"<AuditLog {self.action} {self.entity}:{self.entity_id}>"
