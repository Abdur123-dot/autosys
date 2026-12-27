"""Custom `flask` command-line commands for managing the database.

    flask init-db              create any missing tables
    flask backup-db            copy the SQLite database into backups/ with a timestamp
    flask restore-db <file>    replace the database with a backup (asks first;
                               safe while the app is running)
    flask refresh-forecasts    forecast every part and update reorder points
    flask export-confirmed     CSV of confirmed diagnoses (symptoms + actual fault)
    flask seed-demo            add 8 weeks of demo workshop activity (backs up first)
    flask shift-history        move the demo sales history to end last month, then
                               refresh the forecasts (backs up first)

Backup and restore only work with SQLite, the database used in this project.
"""
import os
import sqlite3
from datetime import datetime
from pathlib import Path

import click
from flask import current_app

from app import db
from app.services.schema import upgrade_schema


def _sqlite_path():
    """Return the file path of the SQLite database, or stop with an error."""
    url = db.engine.url
    if url.get_backend_name() != "sqlite" or url.database in (None, "", ":memory:"):
        raise click.ClickException("backup/restore only works with a SQLite database file.")
    return url.database


def _backup_to(src_path, dest_path):
    """Copy a SQLite database safely using SQLite's own backup API.

    Used in both directions: live database -> backup file (backup-db) and
    backup file -> live database (restore-db). Unlike a plain file copy,
    SQLite locks both databases while copying, so the copy is consistent
    even if the app is writing at the same moment, and other connections
    to the destination see the new data straight away.
    """
    # Open the source read-only: copying from it must never change it.
    # (as_uri() also escapes spaces or "?" in the path).
    src = sqlite3.connect(Path(src_path).resolve().as_uri() + "?mode=ro", uri=True)
    dest = sqlite3.connect(dest_path)
    with dest:
        src.backup(dest)
    src.close()
    dest.close()


def _make_backup(prefix="autosys"):
    """Create a timestamped backup in BACKUP_DIR and return its path."""
    db_path = _sqlite_path()
    if not os.path.exists(db_path):
        raise click.ClickException(f"database file not found: {db_path} (run `flask init-db`).")
    backup_dir = current_app.config["BACKUP_DIR"]
    os.makedirs(backup_dir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = os.path.join(backup_dir, f"{prefix}_{stamp}.db")
    _backup_to(db_path, dest)
    return dest


@click.command("init-db")
def init_db_command():
    """Create all tables that do not exist yet (existing data is kept)."""
    import app.models  # noqa: F401  (make sure every model is registered)

    db.create_all()
    click.echo(f"Database ready: {db.engine.url}")


@click.command("backup-db")
def backup_db_command():
    """Copy the database into backups/ as autosys_YYYYMMDD_HHMMSS.db."""
    dest = _make_backup()
    click.echo(f"Backup written to {dest}")


@click.command("restore-db")
@click.argument("backup_file", type=click.Path(exists=True, dir_okay=False))
@click.confirmation_option(
    prompt="This replaces the current database with the backup. Continue?"
)
def restore_db_command(backup_file):
    """Replace the database with BACKUP_FILE.

    The current database is backed up first (as pre_restore_*.db), so a
    restore can itself be undone.

    The data is copied INTO the live database with SQLite's backup API
    (not by overwriting the file), so it is safe while the app is running:
    SQLite takes its normal locks, and connections the app already has open
    read the restored data straight away.
    """
    # Make sure the file really is a SQLite database before touching anything.
    with open(backup_file, "rb") as f:
        if f.read(16) != b"SQLite format 3\x00":
            raise click.ClickException(f"{backup_file} is not a SQLite database file.")

    db_path = _sqlite_path()
    if os.path.exists(db_path):
        safety = _make_backup(prefix="pre_restore")
        click.echo(f"Current database saved to {safety}")

    # Release this command's own pooled connections so none holds a lock.
    db.session.remove()
    db.engine.dispose()
    _backup_to(backup_file, db_path)
    upgrade_schema()  # an old backup may lack columns added since
    click.echo(f"Database restored from {backup_file}")


@click.command("refresh-forecasts")
def refresh_forecasts_command():
    """Forecast every part's demand (3 months) and update reorder points."""
    from app.services.forecast_job import refresh_all_forecasts

    result = refresh_all_forecasts()
    click.echo(f"Model: {result['model']}")
    click.echo(f"Parts updated: {len(result['updated'])}, skipped (< 12 months of data): "
               f"{len(result['skipped'])}, in {result['seconds']} s")
    if result["fallback"]:
        click.echo(f"Croston fallback (all-zero Prophet forecast): "
                   f"{', '.join(result['fallback'])}")
    for number, (old, new) in sorted(result["reorder_changes"].items()):
        click.echo(f"  reorder point {number}: {old} -> {new}")
    into = sorted(result["low_after"] - result["low_before"])
    out = sorted(result["low_before"] - result["low_after"])
    click.echo(f"Moved into low stock: {', '.join(into) or 'none'}")
    click.echo(f"Moved out of low stock: {', '.join(out) or 'none'}")


DEFAULT_EXPORT = os.path.join("ml", "data", "raw", "confirmed_diagnoses.csv")


@click.command("export-confirmed")
@click.option("--output", "-o", default=DEFAULT_EXPORT, show_default=True,
              help="CSV file to write ('-' prints to the screen).")
def export_confirmed_command(output):
    """Export confirmed diagnoses (symptoms + confirmed fault) for retraining.

    Demo diagnoses (from `flask seed-demo`) are left out: they are copies of
    NHTSA complaints, some of them from the test set.

    The file is written to ml/data/raw/ by default, which is not committed
    to git (it is workshop data, though it holds vehicle details only).
    """
    from app.services import diagnosis_service

    if output == "-":
        count = diagnosis_service.write_confirmed_csv(click.get_text_stream("stdout"))
    else:
        os.makedirs(os.path.dirname(output) or ".", exist_ok=True)
        with open(output, "w", newline="", encoding="utf-8") as f:
            count = diagnosis_service.write_confirmed_csv(f)
        click.echo(f"{count} confirmed diagnoses written to {output}")
        demo = diagnosis_service.confirmed_query(demo=True).count()
        if demo:
            click.echo(f"{demo} demo diagnoses left out (they are copies of NHTSA complaints).")


@click.command("seed-demo")
@click.option("--weeks", default=8, show_default=True, type=click.IntRange(1, 26),
              help="How many weeks of activity to add.")
def seed_demo_command(weeks):
    """Add demo diagnoses, confirmations and stock use through the normal services."""
    from app.models import Diagnosis
    from app.services import demo_data

    if db.session.query(Diagnosis.id).first() is not None:  # refuse before backing up
        raise click.ClickException("Diagnoses already exist; demo data is only added to a fresh database.")
    backup = _make_backup()
    click.echo(f"Backup written to {backup}")
    csv_path = Path(current_app.root_path).parent / "ml" / "data" / "processed" / "diagnosis.csv"
    try:
        summary = demo_data.seed_demo(csv_path, weeks=weeks)
    except demo_data.DemoDataError as exc:
        raise click.ClickException(str(exc))
    agree = summary["matches"] / summary["confirmed"] if summary["confirmed"] else 0
    click.echo(f"Added {summary['diagnoses']} diagnoses over {weeks} weeks: "
               f"{summary['confirmed']} confirmed (model's first choice right in {agree:.0%}), "
               f"{summary['parts_used']} parts used, {summary['restocks']} restocks.")
    click.echo(f"Stock matches the ledger: {summary['ledger_mismatches'] == 0}")


@click.command("shift-history")
def shift_history_command():
    """Move the carparts sales history to end last month, then refresh forecasts."""
    from app.services import forecast_job, sales_history

    backup = _make_backup()
    click.echo(f"Backup written to {backup}")
    before = sales_history.history_end()
    count = sales_history.import_sales_history()
    after = sales_history.history_end()
    click.echo(f"Sales history: {count} rows, now ending {after:%b %Y}"
               + (f" (was {before:%b %Y})" if before else ""))
    result = forecast_job.refresh_all_forecasts()
    click.echo(f"Forecasts refreshed with {result['model']}: {len(result['updated'])} parts updated.")


def register_commands(app):
    """Attach the commands above to the Flask app (called from create_app)."""
    app.cli.add_command(init_db_command)
    app.cli.add_command(backup_db_command)
    app.cli.add_command(restore_db_command)
    app.cli.add_command(refresh_forecasts_command)
    app.cli.add_command(export_confirmed_command)
    app.cli.add_command(seed_demo_command)
    app.cli.add_command(shift_history_command)
