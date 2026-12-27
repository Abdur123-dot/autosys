"""Forms for starting a new diagnosis and confirming its actual fault."""
from datetime import date

from flask_wtf import FlaskForm
from wtforms import IntegerField, SelectField, SelectMultipleField, StringField, SubmitField, TextAreaField
from wtforms.validators import InputRequired, Length, NumberRange, ValidationError

from app.services.translation import t
from app.services.vehicle_catalogue import OTHER, OTHER_LABEL, VehicleChoiceError, resolve_vehicle

MIN_YEAR = 1980


def max_year():
    """Latest model year accepted: next year (new models come out early)."""
    return date.today().year + 1


def year_or_none(value):
    """Coerce the year dropdown's value: "" or rubbish -> None (validate_year reports it)."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class DiagnosisForm(FlaskForm):
    """Vehicle details plus the symptom checklist.

    Make and model are dropdowns from the vehicle catalogue
    (app/services/vehicle_catalogue.py), each with "Other…" and a text box
    for vehicles that are not listed. Year is a dropdown from next year down
    to 1980. set_choices() fills the lists; validate() then checks on the
    server that the model belongs to the make, and leaves the text to save in
    self.vehicle as (make, model). The symptom choices are filled in by the
    route from the symptoms table and drawn as grouped checkboxes.
    """

    # validate_choice=False: the model list depends on the make, so the
    # pairing is checked in validate() with a clear message instead.
    make = SelectField("Make", validate_choice=False)
    make_other = StringField("Make (not in the list)", validators=[Length(max=50)])
    model = SelectField("Model", validate_choice=False)
    model_other = StringField("Model (not in the list)", validators=[Length(max=50)])
    year = SelectField("Year", coerce=year_or_none, validate_choice=False)
    mileage = IntegerField(
        "Mileage (km)",
        validators=[
            InputRequired(message="Enter the mileage."),
            NumberRange(min=0, message="Mileage cannot be negative."),
        ],
    )
    # Optional shortcuts that tick symptoms. Notes are read, never saved: free
    # text could contain a customer's name.
    notes = TextAreaField("What did you notice?", validators=[Length(max=1000)])
    obd = StringField("Scan codes (OBD-II)", validators=[Length(max=200)])
    symptoms = SelectMultipleField("Symptoms", choices=[])
    submit = SubmitField("Run diagnosis")

    vehicle = None  # (make, model) as text, set by a successful validate()

    def set_choices(self, catalogue):
        """Fill the make, model and year dropdowns from the vehicle catalogue."""
        self.catalogue = catalogue
        self.make.choices = ([("", t("Choose a make…"))] + [(m, m) for m in catalogue.makes()]
                             + [(OTHER, t(OTHER_LABEL))])
        self.model.choices = [("", t("Choose a model…"))]  # the template lists the models per make
        self.year.choices = [("", t("Choose the year…"))] + [
            (y, str(y)) for y in range(max_year(), MIN_YEAR - 1, -1)]

    def validate_year(self, field):
        """A year must be chosen, between 1980 and next year (new models come out early)."""
        if field.data is None:
            raise ValidationError("Choose the model year.")
        if not MIN_YEAR <= field.data <= max_year():
            raise ValidationError(t("Year must be between {first} and {last}.",
                                    first=MIN_YEAR, last=max_year()))

    def validate_symptoms(self, field):
        """At least one symptom must be ticked."""
        if not field.data:
            raise ValidationError("Select at least one symptom.")

    def validate(self, extra_validators=None):
        """Field checks first, then the make/model pairing (resolve_vehicle)."""
        valid = super().validate(extra_validators)
        try:
            self.vehicle = resolve_vehicle(self.make.data, self.make_other.data,
                                           self.model.data, self.model_other.data, self.catalogue)
        except VehicleChoiceError as error:
            getattr(self, error.field).errors.append(str(error))
            return False
        return valid


class ConfirmForm(FlaskForm):
    """Confirm the actual fault of a diagnosis.

    The fault choices are filled in by the route. The parts table is drawn
    by the template (its rows depend on the fault), so the ticked parts are
    read with parts_from_form() below instead of WTForms fields.
    """

    fault_id = SelectField("Actual fault", coerce=int)
    submit = SubmitField("Confirm fault & use parts")


def parts_from_form(form_data):
    """Read the ticked parts from the posted confirm form.

    Each part row posts a checkbox "use_<part id>" and a quantity
    "qty_<part id>". Only ticked rows count.

    Returns:
        ({part_id: qty}, list of error messages)
    """
    parts, errors = {}, []
    for key in form_data:
        if not key.startswith("use_"):
            continue
        try:
            part_id = int(key[len("use_"):])
            qty = int(form_data.get(f"qty_{part_id}", ""))
        except ValueError:
            errors.append("Enter a whole-number quantity for every ticked part.")
            continue
        parts[part_id] = qty
    return parts, errors
