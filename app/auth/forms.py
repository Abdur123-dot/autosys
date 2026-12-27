"""Forms for the auth blueprint (Flask-WTF adds CSRF protection to each)."""
import re

from flask_wtf import FlaskForm
from wtforms import BooleanField, EmailField, PasswordField, StringField, SubmitField
from wtforms.validators import DataRequired, EqualTo, Length, Regexp, ValidationError

from app.models import User

# Simple email shape check (something@something.something). WTForms' own
# Email validator needs an extra package, which the project avoids.
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


def strong_password(form, field):
    """Password rule: at least 8 characters, with a letter and a number."""
    value = field.data or ""
    if len(value) < 8 or not re.search(r"[A-Za-z]", value) or not re.search(r"\d", value):
        raise ValidationError(
            "Password must be at least 8 characters and contain a letter and a number."
        )


class LoginForm(FlaskForm):
    """Email + password login."""

    email = EmailField(
        "Email",
        validators=[DataRequired(), Regexp(EMAIL_PATTERN, message="Enter a valid email address.")],
    )
    password = PasswordField("Password", validators=[DataRequired()])
    remember = BooleanField("Keep me signed in")
    submit = SubmitField("Sign in")


class RegisterForm(FlaskForm):
    """Manager-only form that creates a technician account."""

    name = StringField("Full name", validators=[DataRequired(), Length(max=100)])
    email = EmailField(
        "Email",
        validators=[
            DataRequired(),
            Length(max=120),
            Regexp(EMAIL_PATTERN, message="Enter a valid email address."),
        ],
    )
    password = PasswordField("Password", validators=[DataRequired(), strong_password])
    confirm = PasswordField(
        "Confirm password",
        validators=[DataRequired(), EqualTo("password", message="Passwords do not match.")],
    )
    submit = SubmitField("Create technician account")

    def validate_email(self, field):
        """Reject an email address that already has an account."""
        if User.query.filter_by(email=field.data.strip().lower()).first():
            raise ValidationError("An account with this email already exists.")
