"""Authentication logic: checking credentials and creating accounts."""
from urllib.parse import urlsplit

from app import db
from app.models import User
from app.services.audit import log_action


def authenticate(email, password):
    """Return the User if the email/password pair is correct, else None.

    A failed attempt is written to the audit log (with the email that was
    tried) so repeated failures can be spotted.
    """
    email = (email or "").strip().lower()
    user = User.query.filter_by(email=email).first()
    if user and user.check_password(password):
        return user
    log_action(None, "login_failed", "user", user.id if user else None, {"email": email})
    return None


def create_technician(name, email, password, created_by):
    """Create a technician account and audit-log who created it.

    Args:
        name, email, password: details from the registration form.
        created_by: the manager (User) creating the account.

    Returns:
        The new User.
    """
    user = User(name=name.strip(), email=email.strip().lower(), role="technician")
    user.set_password(password)
    db.session.add(user)
    db.session.flush()  # assigns user.id so it can go in the audit log
    log_action(created_by.id, "user_create", "user", user.id, {"email": user.email}, commit=False)
    db.session.commit()
    return user


def is_local_path(target):
    """True if `target` is a path on this site, so redirecting to it is safe.

    Rejects full addresses, "//host" and backslashes (browsers read "/\\host"
    as "//host"), which would send the user to another website.
    """
    parts = urlsplit(target)
    return (target.startswith("/") and "\\" not in target
            and not parts.netloc and not parts.scheme)
