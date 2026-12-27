"""Vehicle makes and models for the new-diagnosis form.

The list comes from ml/artifacts/vehicle_catalogue.json, written offline by
ml/build_vehicle_catalogue.py from the NHTSA complaints data. It is loaded
once at app startup (like the diagnosis model) and kept in
app.extensions["vehicle_catalogue"].

The models come from US complaints plus a hand-written list of Gulf-market
models (ml/data/gulf_models.json: Hilux, Patrol, Pajero, ...). The form offers
the catalogue's makes and the chosen make's models, each with an "Other…"
choice for vehicles that are still not listed (for example makes outside the
catalogue). resolve_vehicle() checks the choice on the
server and returns the make and model as text, which is what the diagnoses
table stores, so the database schema does not change.
"""
import json
import os

from flask import current_app

from app.services.translation import t

# Value of the "Other…" option in the make and model dropdowns.
OTHER = "__other__"
OTHER_LABEL = "Other…"


class VehicleChoiceError(ValueError):
    """Raised when a make/model choice is not allowed; `field` is "make" or "model"."""

    def __init__(self, field, message):
        super().__init__(message)
        self.field = field


class VehicleCatalogue:
    """Makes in alphabetical order, each with its models in alphabetical order."""

    def __init__(self, makes=None):
        # {make: [models]}; an empty catalogue still works (only "Other…" is offered).
        self.models_by_make = {m["make"]: list(m["models"]) for m in (makes or [])}

    @classmethod
    def load(cls, path):
        """Read the catalogue JSON. A missing file gives an empty catalogue, not an error."""
        if not os.path.exists(path):
            return cls()
        with open(path, encoding="utf-8") as f:
            return cls(json.load(f)["makes"])

    def makes(self):
        """Every make, alphabetical (case-insensitive)."""
        return sorted(self.models_by_make, key=str.lower)

    def models(self, make):
        """The models of a make (an empty list for an unknown make)."""
        return self.models_by_make.get(make, [])

    def as_dict(self):
        """{make: [models]} for the page's JavaScript."""
        return {make: self.models(make) for make in self.makes()}


def get_catalogue():
    """The catalogue loaded at startup."""
    return current_app.extensions["vehicle_catalogue"]


def resolve_vehicle(make_choice, make_other, model_choice, model_other, catalogue=None):
    """Turn the form's choices into the make and model to save.

    Rules:
        - A listed make must be followed by one of ITS models, or "Other…"
          with the model typed in.
        - "Other…" as make means the make is typed in, and so is the model.

    Args:
        make_choice, model_choice: the dropdown values (a name, OTHER or "").
        make_other, model_other: the text typed after choosing "Other…".

    Returns:
        (make, model) as text.

    Raises:
        VehicleChoiceError: with the field to show the message on.
    """
    catalogue = catalogue or get_catalogue()
    make_other = (make_other or "").strip()
    model_other = (model_other or "").strip()

    if make_choice == OTHER:
        if not make_other:
            raise VehicleChoiceError("make", "Type the make, or choose it from the list.")
        if not model_other:
            raise VehicleChoiceError("model", "Type the model.")
        return make_other, model_other

    if make_choice not in catalogue.models_by_make:
        raise VehicleChoiceError("make", "Choose a make from the list, or choose Other… and type it.")

    if model_choice == OTHER:
        if not model_other:
            raise VehicleChoiceError("model", "Type the model, or choose it from the list.")
        return make_choice, model_other
    if model_choice not in catalogue.models(make_choice):
        raise VehicleChoiceError(
            "model", t("{model} is not a {make} model. Choose it from the list, or choose Other… and type it.",
                       model=model_choice or t("That model"), make=make_choice))
    return make_choice, model_choice
