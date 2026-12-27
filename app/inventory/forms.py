"""Forms for the inventory pages: part add/edit, stock movement, CSV import."""
from flask_wtf import FlaskForm
from flask_wtf.file import FileAllowed, FileField, FileRequired
from wtforms import DecimalField, IntegerField, SelectField, StringField, SubmitField
from wtforms.fields.choices import SelectChoice
from wtforms.validators import DataRequired, InputRequired, Length, NumberRange, Optional, ValidationError

from app.services.inventory_service import EDITABLE_FIELDS, categories, part_number_taken

# Value of the "Other…" option: a new category typed into category_other.
OTHER = "__other__"


class PartForm(FlaskForm):
    """Add or edit a part.

    opening_stock is only used when adding: after that, stock changes only
    through stock movements, so the edit page hides it.
    """

    part_number = StringField("Part number", validators=[DataRequired(), Length(max=30)])
    name = StringField("Name", validators=[DataRequired(), Length(max=120)])
    # Existing categories, plus "Other…" with a text box for a new one.
    category = SelectField("Category", validate_choice=False)
    category_other = StringField("New category", validators=[Length(max=60)])
    unit_price = DecimalField(
        "Unit price (OMR)", places=3,
        validators=[InputRequired(message="Enter the price."),
                    NumberRange(min=0, message="Price cannot be negative.")],
    )
    opening_stock = IntegerField(
        "Opening stock", default=0,
        validators=[Optional(), NumberRange(min=0, message="Stock cannot be negative.")],
    )
    reorder_point = IntegerField(
        "Reorder point",
        validators=[InputRequired(message="Enter the reorder point."),
                    NumberRange(min=0, message="Reorder point cannot be negative.")],
    )
    lead_time_days = IntegerField(
        "Lead time (days)", default=7,
        validators=[InputRequired(message="Enter the lead time."),
                    NumberRange(min=0, message="Lead time cannot be negative.")],
    )
    submit = SubmitField("Save part")

    def __init__(self, *args, part_id=None, **kwargs):
        """part_id is the part being edited (None when adding)."""
        super().__init__(*args, **kwargs)
        self.part_id = part_id
        self.category.choices = ([("", "Choose a category…")] + [(c, c) for c in categories()]
                                 + [(OTHER, "Other… (new category)")])

    def validate_category(self, field):
        """An existing category, or "Other…" with the new category typed in."""
        if field.data == OTHER:
            if not (self.category_other.data or "").strip():
                raise ValidationError("Type the new category.")
        elif field.data not in categories():
            raise ValidationError("Choose a category, or Other… to add a new one.")

    def part_data(self):
        """The editable fields as a dict for inventory_service, with the category resolved."""
        data = {f: getattr(self, f).data for f in EDITABLE_FIELDS}
        if data["category"] == OTHER:
            data["category"] = self.category_other.data.strip()
        return data

    def validate_part_number(self, field):
        """Part numbers must be unique."""
        if field.data and part_number_taken(field.data, exclude_id=self.part_id):
            raise ValidationError("This part number is already in use.")


class MovementForm(FlaskForm):
    """Record a sale, restock or adjustment.

    "usage" is not offered here: it is recorded from a confirmed diagnosis.
    """

    part_id = SelectField("Part", coerce=int, validators=[DataRequired(message="Choose a part.")])
    type = SelectField(
        "Type",
        choices=[SelectChoice("sale", "Sale (stock out)"),
                 SelectChoice("restock", "Restock (stock in)"),
                 SelectChoice("adjust", "Adjustment (+/-)")],
    )
    qty = IntegerField("Quantity", validators=[InputRequired(message="Enter a quantity.")])
    note = StringField("Note", validators=[Optional(), Length(max=255)])
    submit = SubmitField("Record movement")

    def validate_qty(self, field):
        """Sale/restock need a positive number; an adjustment can be +/- but not 0."""
        if field.data is None:
            return
        if self.type.data == "adjust":
            if field.data == 0:
                raise ValidationError("An adjustment cannot be zero.")
        elif field.data <= 0:
            raise ValidationError("Quantity must be greater than zero.")


class ImportForm(FlaskForm):
    """Upload a CSV of historical sales (part_number, date, qty)."""

    file = FileField("Sales CSV file", validators=[
        FileRequired(message="Choose a CSV file."),
        FileAllowed(["csv"], message="Only .csv files can be imported."),
    ])
    submit = SubmitField("Import sales")
