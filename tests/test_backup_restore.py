"""Tests for `flask backup-db` and `flask restore-db` (SQLite backup API)."""
import os
import sqlite3

import pytest

from app import create_app, db
from app.models import Part
from app.services import stock_service
from config import TestingConfig


@pytest.fixture
def file_app(tmp_path, monkeypatch):
    """An app on a SQLite FILE (backup/restore do not work on :memory:)."""
    db_file = tmp_path / "live.db"
    monkeypatch.setattr(TestingConfig, "SQLALCHEMY_DATABASE_URI", f"sqlite:///{db_file}")
    monkeypatch.setattr(TestingConfig, "BACKUP_DIR", str(tmp_path / "backups"))
    app = create_app("testing")
    with app.app_context():
        db.create_all()
        db.session.add(Part(part_number="TST-1", name="Test part", category="Test"))
        db.session.commit()
        stock_service.record_movement(Part.query.one().id, "restock", 5, audit=False)
        yield app, str(db_file)
        db.session.remove()
        db.engine.dispose()


def stock_via(conn):
    """TST-1's qty_in_stock read through a plain sqlite3 connection."""
    return conn.execute("SELECT qty_in_stock FROM parts WHERE part_number = 'TST-1'").fetchone()[0]


def backups(app, prefix):
    folder = app.config["BACKUP_DIR"]
    return sorted(os.path.join(folder, f) for f in os.listdir(folder) if f.startswith(prefix))


def test_restore_is_seen_by_a_connection_that_is_already_open(file_app):
    app, db_file = file_app
    runner = app.test_cli_runner()

    # Back up with 5 in stock, then restock 3 more (8 in stock).
    result = runner.invoke(args=["backup-db"])
    assert result.exit_code == 0, result.output
    [backup_file] = backups(app, "autosys_")
    part_id = Part.query.one().id
    stock_service.record_movement(part_id, "restock", 3, audit=False)

    # Connections opened BEFORE the restore, like a running app's: a plain
    # sqlite3 one and one from the app's own SQLAlchemy engine.
    held = sqlite3.connect(db_file)
    engine_conn = db.engine.connect()
    assert stock_via(held) == 8
    assert engine_conn.exec_driver_sql("SELECT qty_in_stock FROM parts").scalar() == 8
    engine_conn.rollback()  # end the read, as a finished request would

    result = runner.invoke(args=["restore-db", "--yes", backup_file])
    assert result.exit_code == 0, result.output

    # The same open connections now read the restored data.
    assert stock_via(held) == 5
    assert engine_conn.exec_driver_sql("SELECT qty_in_stock FROM parts").scalar() == 5
    held.close()
    engine_conn.close()
    db.session.expire_all()
    assert db.session.get(Part, part_id).qty_in_stock == 5

    # The pre-restore safety copy holds the state before the restore (8).
    [safety] = backups(app, "pre_restore_")
    with sqlite3.connect(safety) as conn:
        assert stock_via(conn) == 8
    # Restoring read the backup without changing it.
    with sqlite3.connect(backup_file) as conn:
        assert stock_via(conn) == 5


def test_restore_asks_for_confirmation(file_app):
    app, db_file = file_app
    runner = app.test_cli_runner()
    runner.invoke(args=["backup-db"])
    [backup_file] = backups(app, "autosys_")
    stock_service.record_movement(Part.query.one().id, "restock", 3, audit=False)

    result = runner.invoke(args=["restore-db", backup_file], input="n\n")
    assert result.exit_code != 0 and "Continue?" in result.output
    with sqlite3.connect(db_file) as conn:
        assert stock_via(conn) == 8  # unchanged
    assert backups(app, "pre_restore_") == []


def test_restore_rejects_a_file_that_is_not_sqlite(file_app, tmp_path):
    app, _ = file_app
    bogus = tmp_path / "notes.txt"
    bogus.write_text("not a database")
    result = app.test_cli_runner().invoke(args=["restore-db", "--yes", str(bogus)])
    assert result.exit_code != 0 and "is not a SQLite database file" in result.output
