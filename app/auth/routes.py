"""Routes for login, logout and technician registration."""
from flask import current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user

from app.auth import bp
from app.auth.decorators import role_required
from app.auth.forms import LoginForm, RegisterForm
from app.services.audit import log_action
from app.services.auth_service import authenticate, create_technician, is_local_path
from app.services.translation import t


def _safe_next_url():
    """Return the ?next= page if it is a path on this site, else None.

    Only relative paths are accepted, so a crafted link cannot send the
    user to another website after login (an "open redirect").
    """
    target = request.args.get("next", "")
    return target if is_local_path(target) else None


def _demo_accounts():
    """The seeded demo logins, shown on the sign-in page only when SHOW_DEMO_ACCOUNTS is on.

    They come from seed.py (the one place they are defined), as
    [{"name", "email", "password", "role"}]. Off in production and in tests.
    """
    if not current_app.config.get("SHOW_DEMO_ACCOUNTS"):
        return []
    from seed import USERS  # imported only when needed: seed.py is a script at the project root

    return [{"name": n, "email": e, "password": p, "role": r} for n, e, p, r in USERS]


@bp.route("/login", methods=["GET", "POST"])
def login():
    """Show the login form and sign the user in."""
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))

    form = LoginForm()
    if form.validate_on_submit():
        user = authenticate(form.email.data, form.password.data)
        if user is None:
            flash(t("Incorrect email or password."), "danger")
        else:
            login_user(user, remember=form.remember.data)
            log_action(user.id, "login", "user", user.id)
            flash(t("Welcome back, {name}.", name=user.name), "success")
            return redirect(_safe_next_url() or url_for("dashboard.index"))
    return render_template("auth/login.html", form=form, demo_accounts=_demo_accounts())


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    """Sign the user out (POST only, protected by the CSRF token)."""
    log_action(current_user.id, "logout", "user", current_user.id)
    logout_user()
    flash(t("You have been signed out."), "info")
    return redirect(url_for("auth.login"))


@bp.route("/register", methods=["GET", "POST"])
@login_required
@role_required("manager")
def register():
    """Manager-only: create a new technician account."""
    form = RegisterForm()
    if form.validate_on_submit():
        user = create_technician(form.name.data, form.email.data, form.password.data, current_user)
        flash(f"Technician account created for {user.name} ({user.email}).", "success")
        return redirect(url_for("auth.register"))
    return render_template("auth/register.html", form=form)
