"""admin blueprint: manager-only administration (ML model registry).

The Blueprint object is created here and registered in app/__init__.py
under the URL prefix "/admin". The routes live in routes.py, which is imported at the bottom
so that it can use `bp` without a circular import.
"""
from flask import Blueprint

bp = Blueprint("admin", __name__, url_prefix="/admin")

from app.admin import routes  # noqa: E402,F401  (registers the routes on bp)
