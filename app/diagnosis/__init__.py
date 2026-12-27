"""diagnosis blueprint: vehicle fault diagnosis (new diagnosis, result, history).

The Blueprint object is created here and registered in app/__init__.py
under the URL prefix "/diagnosis". The routes live in routes.py, which is imported at the bottom
so that it can use `bp` without a circular import.
"""
from flask import Blueprint

bp = Blueprint("diagnosis", __name__, url_prefix="/diagnosis")

from app.diagnosis import routes  # noqa: E402,F401  (registers the routes on bp)
