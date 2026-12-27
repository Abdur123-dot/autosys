"""inventory blueprint: parts list, stock movements and low-stock alerts.

The Blueprint object is created here and registered in app/__init__.py
under the URL prefix "/inventory". The routes live in routes.py, which is imported at the bottom
so that it can use `bp` without a circular import.
"""
from flask import Blueprint

bp = Blueprint("inventory", __name__, url_prefix="/inventory")

from app.inventory import routes  # noqa: E402,F401  (registers the routes on bp)
