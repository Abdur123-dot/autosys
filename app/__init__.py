"""AutoSys application package.

Uses the Flask "application factory" pattern: the extensions below are
created once at import time without an app, and create_app() builds a
configured Flask app, attaches the extensions to it and registers the
blueprints. This lets tests create a separate app with TestingConfig.
"""
import os
import sqlite3

from flask import Flask
from flask_login import LoginManager
from flask_sqlalchemy import SQLAlchemy
from flask_wtf import CSRFProtect
from sqlalchemy import event
from sqlalchemy.engine import Engine

from config import config

# Flask extensions (bound to an app inside create_app).
db = SQLAlchemy()
login_manager = LoginManager()
csrf = CSRFProtect()

# Where Flask-Login sends users who are not logged in, and the message shown.
login_manager.login_view = "auth.login"
login_manager.login_message = "Please sign in to continue."
login_manager.login_message_category = "warning"


@event.listens_for(Engine, "connect")
def _enable_sqlite_foreign_keys(dbapi_connection, connection_record):
    """SQLite ignores foreign keys unless this is switched on for each connection."""
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def create_app(config_name=None):
    """Create and configure a Flask application.

    Args:
        config_name: key into config.config - "development", "testing" or
            "default". If omitted, the FLASK_CONFIG environment variable is
            used (this is what the `flask` command does), else "default".

    Returns:
        The configured Flask app.
    """
    if config_name is None:
        config_name = os.environ.get("FLASK_CONFIG", "default")

    app = Flask(__name__)
    app.config.from_object(config[config_name])

    # Attach the extensions to this app.
    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)

    # Import the models so SQLAlchemy knows every table, and so the
    # Flask-Login user_loader is registered.
    from app import models  # noqa: F401

    # Database management commands: flask init-db / backup-db / restore-db.
    from app.cli import register_commands

    register_commands(app)

    # Databases made by an older version get any new columns added. Skipped if
    # the SQLite file does not exist yet (connecting would create an empty one).
    from app.services.schema import upgrade_schema

    with app.app_context():
        if db.engine.url.database and os.path.exists(db.engine.url.database):
            upgrade_schema()

    # Load the diagnosis model once at startup (see the project coding rules).
    from app.services.predictor import DiagnosisPredictor

    app.extensions["predictor"] = DiagnosisPredictor.load(app.config["DIAGNOSIS_MODEL_PATH"])

    # The vehicle makes/models for the diagnosis form, also read once at startup.
    from app.services.vehicle_catalogue import VehicleCatalogue

    app.extensions["vehicle_catalogue"] = VehicleCatalogue.load(app.config["VEHICLE_CATALOGUE_PATH"])

    # Keyword rules for the technician's notes, and the scan code list.
    from app.services import obd, symptom_text

    app.extensions["symptom_rules"] = symptom_text.compile_rules(
        app.config["SYMPTOM_VOCAB_PATH"], app.config["SYMPTOM_KEYWORDS_PATH"])
    app.extensions["obd_codes"] = obd.load_codes(app.config["OBD_CODES_PATH"])

    # Icons: the `ph` filter maps Bootstrap Icons names to Phosphor names.
    from app.icons import to_phosphor

    app.add_template_filter(to_phosphor, "ph")

    # Arabic interface: t("English text") in templates, `|day(format)` for dates.
    from app.services import translation

    app.extensions["arabic"] = translation.load_translations(app.config["ARABIC_PATH"])
    app.add_template_global(translation.t, "t")
    app.add_template_filter(translation.format_date, "day")
    login_manager.localize_callback = translation.t  # "Please sign in to continue."

    @app.context_processor
    def inject_language():
        """The page's language and the visitor's choice, for <html> and the switch."""
        return {"language": translation.current_language(), "chosen_language": translation.chosen_language()}

    @app.context_processor
    def inject_predictor_status():
        """Let every template show a warning when the diagnosis model is missing."""
        return {"diagnosis_model": app.extensions["predictor"]}

    # Friendly error pages instead of the plain browser/Werkzeug ones.
    from flask import render_template

    @app.errorhandler(403)
    def forbidden(error):
        return render_template("errors/403.html"), 403

    @app.errorhandler(404)
    def not_found(error):
        return render_template("errors/404.html"), 404

    # Register blueprints (imported here to avoid circular imports).
    from app.admin import bp as admin_bp
    from app.auth import bp as auth_bp
    from app.dashboard import bp as dashboard_bp
    from app.diagnosis import bp as diagnosis_bp
    from app.forecast import bp as forecast_bp
    from app.inventory import bp as inventory_bp
    from app.site import bp as site_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(diagnosis_bp)
    app.register_blueprint(inventory_bp)
    app.register_blueprint(forecast_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(site_bp)  # public pages, including the landing page at /

    return app
