"""Arabic interface: a small dictionary instead of a translation library.

The English text in the templates is the key. t("Parts used") returns the
Arabic from app/data/ar.json when the visitor chose Arabic, else the English
text itself, so a missing entry shows English and never breaks a page.

Arabic covers sign in and every page a technician uses. Pages only managers
see (forecast, ML models, stock movements...) and the public site are English
only: current_language() returns "en" there and the page says so.

The choice is kept in a cookie. Nothing stored in the database is translated:
fault and symptom names are looked up when the page is drawn.
"""
import json
from pathlib import Path

from flask import current_app, has_request_context, request
from flask_login import current_user

COOKIE = "autosys_language"
LANGUAGES = ("en", "ar")
MANAGER_ONLY = {"dashboard.index", "auth.register", "inventory.add_part", "inventory.edit_part",
                "inventory.delete_part", "inventory.movements", "inventory.import_sales"}
MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
          "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]


def load_translations(path):
    """{English: Arabic} from the JSON file."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def chosen_language():
    """The language picked by the visitor (cookie), English by default."""
    if has_request_context() and request.cookies.get(COOKIE) == "ar":
        return "ar"
    return "en"


def english_only_page():
    """True on pages that have no Arabic version."""
    if request.blueprint == "site":
        return True
    manager = getattr(current_user, "is_manager", False)
    return bool(manager) and (request.blueprint in ("forecast", "admin") or request.endpoint in MANAGER_ONLY)


def current_language():
    """The language this page is drawn in."""
    return "ar" if chosen_language() == "ar" and not english_only_page() else "en"


def t(text, **values):
    """`text` in the page's language, with {placeholders} filled from `values`."""
    if current_language() == "ar":
        text = current_app.extensions["arabic"].get(text, text)
    return text.format(**values) if values else text


def format_date(value, pattern):
    """strftime with Arabic month and day names on Arabic pages (digits stay 0-9)."""
    if current_language() == "ar":
        pattern = (pattern.replace("%b", MONTHS[value.month - 1]).replace("%B", MONTHS[value.month - 1])
                   .replace("%A", DAYS[value.weekday()]))
    return value.strftime(pattern)
