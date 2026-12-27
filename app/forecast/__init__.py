"""forecast blueprint: parts demand forecasts (read from the forecasts table).

The Blueprint object is created here and registered in app/__init__.py
under the URL prefix "/forecast". The routes live in routes.py, which is imported at the bottom
so that it can use `bp` without a circular import.
"""
from flask import Blueprint

bp = Blueprint("forecast", __name__, url_prefix="/forecast")

from app.forecast import routes  # noqa: E402,F401  (registers the routes on bp)
