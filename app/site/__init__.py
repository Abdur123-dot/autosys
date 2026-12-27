"""site blueprint: the public pages (landing page, privacy, terms).

These pages need no login. The landing page at / explains AutoSys and leads to
one action, the live demo; signed-in users go straight to their dashboard.
"""
from flask import Blueprint

bp = Blueprint("site", __name__)

from app.site import routes  # noqa: E402,F401  (registers the routes on bp)
