"""Tests for learning from confirmed diagnoses (is_demo, the export, ml/workshop_data.py)."""
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sklearn.linear_model import LogisticRegression

from app import create_app, db
from app.models import Diagnosis, FaultCategory, User
from app.services import diagnosis_service, schema

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ml"))
import workshop_data  # noqa: E402

CODES = ["A", "B"]


def _case(is_demo):
    """One confirmed diagnosis, demo or real."""
    fault = FaultCategory.query.first()
    db.session.add(Diagnosis(user_id=User.query.first().id, make="Toyota", model="Hilux",
                             predicted_fault_id=fault.id, confirmed_fault_id=fault.id, is_demo=is_demo))
    db.session.commit()


def _workshop(n, flip=False):
    """n cases, oldest first: symptom A means Brakes, B means Engine (or the reverse)."""
    is_a = np.arange(n) % 2 == 0
    return pd.DataFrame({"created_at": [f"2026-01-01 00:{i // 60:02d}:{i % 60:02d}" for i in range(n)],
                         "fault": np.where(is_a != flip, "Brakes", "Engine"), "A": is_a, "B": ~is_a})


def _nhtsa(n=200):
    data = _workshop(n)
    return data[CODES].to_numpy(dtype=bool), data["fault"].to_numpy()


# --- export and marker -------------------------------------------------------
def test_export_leaves_demo_diagnoses_out(app, seeded, tmp_path):
    _case(is_demo=True)
    _case(is_demo=False)
    out = tmp_path / "confirmed.csv"
    result = app.test_cli_runner().invoke(args=["export-confirmed", "-o", str(out)])
    assert "1 confirmed diagnoses written" in result.output
    assert "1 demo diagnoses left out" in result.output
    assert len(pd.read_csv(out)) == 1
    assert diagnosis_service.confirmed_query().one().is_demo is False


def test_old_database_gets_the_new_column_and_keeps_its_rows(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as old:
        old.execute("CREATE TABLE diagnoses (id INTEGER PRIMARY KEY, make TEXT)")
        old.execute("INSERT INTO diagnoses (make) VALUES ('Toyota')")
    from config import TestingConfig
    monkeypatch.setattr(TestingConfig, "SQLALCHEMY_DATABASE_URI", f"sqlite:///{path}")
    app = create_app("testing")  # upgrades on startup
    with app.app_context():
        assert schema.upgrade_schema() == []  # nothing left to add
        db.engine.dispose()
    with sqlite3.connect(path) as upgraded:
        assert upgraded.execute("SELECT make, is_demo FROM diagnoses").fetchall() == [("Toyota", 0)]


# --- training ----------------------------------------------------------------
def test_load_drops_unusable_rows_and_sorts_by_date(tmp_path):
    path = tmp_path / "confirmed.csv"
    pd.DataFrame({"created_at": ["2026-02-02", "2026-02-01", "2026-02-03", "2026-02-04"],
                  "fault": ["Brakes", "Engine", "Unknown", "Brakes"],
                  "A": [1, 0, 1, 0], "B": [0, 1, 0, 0]}).to_csv(path, index=False)
    data, dropped = workshop_data.load_workshop(path, CODES, {"Brakes", "Engine"})
    assert data["fault"].tolist() == ["Engine", "Brakes"] and dropped == 2
    assert workshop_data.load_workshop(tmp_path / "none.csv", CODES, {"Brakes"})[0].empty


def test_holdout_is_the_newest_cases():
    older, newest = workshop_data.split_by_time(_workshop(100))
    assert (len(older), len(newest)) == (80, 20)
    assert older["created_at"].max() < newest["created_at"].min()


def test_too_few_cases_leave_the_model_unchanged():
    X, y = _nhtsa()
    base = LogisticRegression().fit(X, y)
    model, X_fit, _y, weight, report = workshop_data.add_workshop(
        base, X, y, X, y, _workshop(99), CODES, min_rows=100)
    assert model is base and X_fit is X and weight is None
    assert report["used"] is False and report["available"] == 99


def test_enough_good_cases_are_used_with_their_weight():
    X, y = _nhtsa()
    base = LogisticRegression().fit(X, y)
    model, X_fit, _y, weight, report = workshop_data.add_workshop(
        base, X, y, X, y, _workshop(100), CODES, min_rows=100)
    assert report["used"] is True and model is not base
    assert len(X_fit) == len(X) + 80  # the 20 held-back cases are never trained on
    assert weight[:len(X)].max() == 1 and weight[len(X):].min() == workshop_data.WORKSHOP_WEIGHT


def test_a_model_that_gets_worse_is_rejected():
    X, y = _nhtsa(100)
    base = LogisticRegression().fit(X, y)
    model, *_rest, report = workshop_data.add_workshop(
        base, X, y, X, y, _workshop(400, flip=True), CODES, min_rows=100)
    assert report["used"] is False and model is base
    assert report["after"]["nhtsa_macro_f1"] < report["before"]["nhtsa_macro_f1"]


@pytest.mark.parametrize("f1, top3, expected", [(0.546, 0.85, True), (0.542, 0.90, True),
                                                (0.530, 0.95, False), (0.560, 0.84, False)])
def test_both_tests_must_hold(f1, top3, expected):
    before = {"nhtsa_macro_f1": 0.546, "workshop_top3": 0.85}
    assert workshop_data.decide(before, {"nhtsa_macro_f1": f1, "workshop_top3": top3}) is expected
