"""Access-control decorators for route functions."""
from functools import wraps

from flask import abort
from flask_login import current_user

from app import login_manager


def role_required(*roles):
    """Allow a route only for users whose role is in `roles`.

    Usage:
        @bp.route("/forecast")
        @login_required
        @role_required("manager")
        def index(): ...

    Anonymous users are sent to the login page; logged-in users with the
    wrong role get the 403 "access denied" page.
    """

    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                return login_manager.unauthorized()
            if current_user.role not in roles:
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator
