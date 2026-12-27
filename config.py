"""Application configuration classes.

create_app() in app/__init__.py picks one of these by name
("development" or "testing"). The database URL is kept here so that
moving from SQLite to MySQL later is only a configuration change.
"""
import os

# Absolute path of the project root folder (the folder containing this file).
BASE_DIR = os.path.abspath(os.path.dirname(__file__))


class Config:
    """Settings shared by every environment."""

    # Used by Flask to sign session cookies and by Flask-WTF for CSRF tokens.
    # Read from the environment; the fallback is only safe for local development.
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-key-change-me")

    # Turn off a Flask-SQLAlchemy feature we do not use (it adds overhead).
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Folder where `flask backup-db` writes database copies.
    BACKUP_DIR = os.path.join(BASE_DIR, "backups")

    # Largest request body Flask accepts. The sales CSV limit is 5 MB
    # (checked in stock_service); this slightly higher cap stops anything
    # far bigger before it is read into memory.
    MAX_CONTENT_LENGTH = 6 * 1024 * 1024

    # Demo accounts are shown on the sign-in page only where this is True
    # (DevelopmentConfig, for the viva demo).
    SHOW_DEMO_ACCOUNTS = False

    # Trained diagnosis model (written by ml/train_diagnosis.py).
    DIAGNOSIS_MODEL_PATH = os.path.join(BASE_DIR, "ml", "artifacts", "diagnosis_model.joblib")

    # Evaluation results shown on /admin/models: the metrics JSON files written
    # by ml/train_diagnosis.py and ml/evaluate_forecast.py, and their saved plots.
    ML_ARTIFACTS_DIR = os.path.join(BASE_DIR, "ml", "artifacts")
    # Makes and models for the diagnosis form (written by ml/build_vehicle_catalogue.py).
    VEHICLE_CATALOGUE_PATH = os.path.join(BASE_DIR, "ml", "artifacts", "vehicle_catalogue.json")
    # Keyword rules that find symptoms in text (shared with ml/prepare_diagnosis_data.py).
    SYMPTOM_VOCAB_PATH = os.path.join(BASE_DIR, "ml", "artifacts", "symptom_vocab.json")
    SYMPTOM_KEYWORDS_PATH = os.path.join(BASE_DIR, "ml", "artifacts", "symptom_keywords.json")
    # OBD-II scan codes: description and the fault group each one points to.
    OBD_CODES_PATH = os.path.join(BASE_DIR, "app", "data", "obd_codes.json")
    # Arabic text of the interface (app/services/translation.py).
    ARABIC_PATH = os.path.join(BASE_DIR, "app", "data", "ar.json")
    REPORTS_DIR = os.path.join(BASE_DIR, "reports")
    # Confirmed workshop diagnoses needed before ml/train_diagnosis.py learns from them.
    MIN_WORKSHOP_DIAGNOSES = 100


class DevelopmentConfig(Config):
    """Local development: debug mode on, SQLite database file in the project root."""

    DEBUG = True
    # Show the seeded demo accounts on the sign-in page (the landing page's
    # "Try the live demo"). Never turn this on for a real workshop.
    SHOW_DEMO_ACCOUNTS = True
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL", "sqlite:///" + os.path.join(BASE_DIR, "autosys.db")
    )


class TestingConfig(Config):
    """Automated tests: fresh in-memory database for every app instance."""

    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    # CSRF is disabled so tests can post forms without fetching a token first.
    WTF_CSRF_ENABLED = False


# Lookup table used by create_app(config_name).
config = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "default": DevelopmentConfig,
}
