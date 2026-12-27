"""Small schema upgrades for databases made by an older version of the app.

db.create_all() creates missing TABLES but never adds a new COLUMN to a table
that already exists. This project has two such columns, so a full migration
tool (Alembic) would be more machinery than it needs. Instead,
upgrade_schema() adds any column listed in NEW_COLUMNS that is missing. It
runs when the app starts and after a restore, so old databases and old backups
keep working. It only ever adds columns; existing data is not changed.
"""
from sqlalchemy import inspect, text

from app import db

# (table, column, SQL definition). The default fills the existing rows.
NEW_COLUMNS = [
    ("diagnoses", "is_demo", "BOOLEAN NOT NULL DEFAULT 0"),
    ("diagnoses", "obd_codes", "VARCHAR(200)"),
]


def upgrade_schema():
    """Add missing columns. Returns the list of "table.column" names added."""
    inspector = inspect(db.engine)
    added = []
    for table, column, definition in NEW_COLUMNS:
        if not inspector.has_table(table):
            continue  # a new database: create_all() makes the full table
        if column in {c["name"] for c in inspector.get_columns(table)}:
            continue
        with db.engine.begin() as connection:
            connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {definition}"))
        added.append(f"{table}.{column}")
    return added
