"""OBD-II scan codes: read them, explain them, and say which fault they point to.

The diagnosis model was trained on symptoms, not on codes, so codes never
change its probabilities. They are shown beside the prediction as separate
evidence. A few codes state a symptom outright (P0300 is a misfire); those
symptoms are offered as ticks on the new-diagnosis page.

The list is app/data/obd_codes.json. A valid code that is not in the list is
still accepted; only its area is described.
"""
import json
import re
from pathlib import Path

from flask import current_app

from app.services.translation import t

# One letter (area), 0-3, then three characters 0-9 or A-F, e.g. P0301.
CODE_PATTERN = re.compile(r"[PCBU][0-3][0-9A-F]{3}")
AREAS = {"P": "engine or transmission", "C": "chassis", "B": "body", "U": "network"}


def load_codes(path):
    """{code: {"description", "fault", "symptoms"}} from the JSON file."""
    return json.loads(Path(path).read_text(encoding="utf-8"))["codes"]


def parse_codes(text):
    """Split typed codes (spaces, commas or semicolons) into valid and invalid ones.

    Returns:
        (valid codes, other words), both upper case, in order, no duplicates.
    """
    words = list(dict.fromkeys(re.split(r"[\s,;]+", (text or "").upper().strip())))
    valid = [w for w in words if CODE_PATTERN.fullmatch(w)]
    return valid, [w for w in words if w and w not in valid]


def describe(code):
    """{"code", "description", "fault" (or None), "symptoms"} for one valid code."""
    known = current_app.extensions["obd_codes"].get(code)
    if known:
        return {"code": code, **known}
    kind = t("Manufacturer code") if code[1] in "13" else t("Code")
    return {"code": code, "fault": None, "symptoms": [],
            "description": t("{kind} for the {area} area. Not in our list: check the service manual.",
                             kind=kind, area=t(AREAS[code[0]]))}
