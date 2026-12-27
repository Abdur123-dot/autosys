"""Tests for the database models, audit service and seed data."""
import json

import pytest
from sqlalchemy.exc import IntegrityError

import seed
from app import db
from app.models import AuditLog, FaultCategory, Part, StockMovement, Symptom, User
from app.services import stock_service
from app.services.audit import log_action


def make_part(**overrides):
    """Build a Part with sensible defaults; keyword arguments override them."""
    values = dict(part_number="TST-1", name="Test part", category="Engine",
                  unit_price=1.5, qty_in_stock=10, reorder_point=5, lead_time_days=7)
    values.update(overrides)
    return Part(**values)


def test_password_is_hashed_and_checked(app):
    user = User(name="A", email="a@test.local", role="technician")
    user.set_password("Secret@1")
    assert user.password_hash != "Secret@1"
    assert user.check_password("Secret@1")
    assert not user.check_password("wrong")


def test_email_must_be_unique(app):
    for _ in range(2):
        user = User(name="A", email="same@test.local", role="technician")
        user.set_password("x")
        db.session.add(user)
    with pytest.raises(IntegrityError):
        db.session.commit()


def test_part_number_must_be_unique(app):
    db.session.add_all([make_part(), make_part()])
    with pytest.raises(IntegrityError):
        db.session.commit()


def test_invalid_role_is_rejected(app):
    user = User(name="A", email="a@test.local", role="admin")
    user.set_password("x")
    db.session.add(user)
    with pytest.raises(IntegrityError):
        db.session.commit()


def test_foreign_keys_are_enforced(app):
    db.session.add(StockMovement(part_id=999, type="sale", qty=-1))
    with pytest.raises(IntegrityError):
        db.session.commit()


@pytest.mark.parametrize("qty, reorder, expected", [(3, 5, True), (5, 5, True), (6, 5, False)])
def test_is_low_stock(qty, reorder, expected):
    assert make_part(qty_in_stock=qty, reorder_point=reorder).is_low_stock is expected


def test_log_action_stores_dict_details_as_json(app):
    entry = log_action(None, "login_failed", "user", None, {"email": "x@test.local"})
    saved = db.session.get(AuditLog, entry.id)
    assert saved.action == "login_failed"
    assert json.loads(saved.details) == {"email": "x@test.local"}


def test_seed_creates_expected_data(app, tmp_path, monkeypatch):
    vocab_path = tmp_path / "symptom_vocab.json"
    monkeypatch.setattr(seed, "SYMPTOM_VOCAB_PATH", str(vocab_path))
    seed.seed(with_forecast=False)  # seeded reorder points (5 low-stock parts)

    assert User.query.count() == 2
    assert User.query.filter_by(email="manager@autosys.local").one().check_password("Manager@123")
    assert FaultCategory.query.count() == 8
    assert 35 <= Part.query.count() <= 45
    # Demand-based opening stock (seed.demand_based_stock): 2 forecast parts
    # out of stock, a few low, and ELE-3003 at its reorder point.
    low = [p for p in Part.query if p.is_low_stock]
    assert 5 <= len(low) <= 8
    assert sum(p.qty_in_stock == 0 for p in Part.query) == seed.STOCK_OUT
    assert Part.query.filter_by(part_number="ELE-3003").one().is_low_stock

    # Every fault has 3-6 linked parts.
    for fault in FaultCategory.query:
        assert 3 <= len(fault.fault_parts) <= 6

    # JSON vocab and symptoms table hold exactly the same symptoms.
    vocab = json.loads(vocab_path.read_text())
    table = [{"code": s.code, "name": s.name, "group": s.group}
             for s in Symptom.query.order_by(Symptom.id)]
    assert vocab == table

    # Opening-stock movements add up to each part's stock level (historical
    # carparts sales are excluded: they never changed stock).
    for part in Part.query:
        assert stock_service.ledger_balance(part.id) == part.qty_in_stock
