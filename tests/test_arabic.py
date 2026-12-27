"""Tests for the Arabic interface (app/services/translation.py)."""
import re
from datetime import datetime

import pytest

from app.models import Diagnosis
from app.services import translation
from app.services.auth_service import is_local_path
from tests.test_vehicle_form import VALID


class Recorder(dict):
    """A dictionary that remembers which texts had no translation."""

    def __init__(self, data):
        super().__init__(data)
        self.missing = set()

    def get(self, key, default=None):
        if key not in self:
            self.missing.add(key)
        return super().get(key, default)


@pytest.fixture
def words(app):
    """The Arabic dictionary, recording anything that was not in it."""
    app.extensions["arabic"] = Recorder(app.extensions["arabic"])
    return app.extensions["arabic"]


def to_arabic(client):
    client.set_cookie(translation.COOKIE, "ar")


def text_of(client, url):
    return client.get(url).get_data(as_text=True)


def test_every_technician_page_is_fully_translated(tech_client, words):
    """Visit each page in Arabic, including errors and messages: no text may be missing."""
    to_arabic(tech_client)
    tech_client.post("/diagnosis/new", data={"mileage": "x", "make": "Toyota", "model": "Altima"})
    tech_client.post("/diagnosis/new", data={**VALID, "obd": "P0420 P1326 C1234 B1000 U3000"}, follow_redirects=True)
    for url in ("/dashboard", "/diagnosis/new", "/diagnosis/1", "/diagnosis/history", "/inventory",
                "/inventory/alerts", "/diagnosis/history?q=nothing", "/inventory?q=nothing", "/missing", "/admin/models"):
        page = text_of(tech_client, url)
        assert 'lang="ar" dir="rtl"' in page and "bootstrap.rtl.min.css" in page, url
    tech_client.post("/diagnosis/suggest", data={"notes": "brakes grind", "obd": "P0301 abc"})
    fault = Diagnosis.query.one().predicted_fault_id
    tech_client.post("/diagnosis/1/confirm", data={"fault_id": fault, "use_1": "on", "qty_1": "999"})
    tech_client.post("/diagnosis/1/confirm", data={"fault_id": fault, "use_1": "on", "qty_1": "99"})
    tech_client.post("/diagnosis/1/confirm", data={"fault_id": fault, "use_1": "on", "qty_1": "1"})
    assert "المكابح" in text_of(tech_client, "/diagnosis/1")
    tech_client.post("/diagnosis/1/confirm", data={"fault_id": fault})
    tech_client.post("/logout")
    tech_client.post("/login", data={"email": "x", "password": "y"})
    tech_client.post("/login", data={"email": "x@y.z", "password": "y"})
    text_of(tech_client, "/dashboard")
    # Messages with values are translated before they reach the template, which
    # looks them up again: ignore those (they already contain Arabic letters).
    assert {text for text in words.missing if not re.search("[\u0600-\u06ff]", text)} == set()


def test_placeholders_match(app):
    """Each Arabic text uses exactly the {placeholders} of its English text."""
    for english, arabic in app.extensions["arabic"].items():
        assert set(re.findall(r"{(\w+)}", english)) == set(re.findall(r"{(\w+)}", arabic)), english


def test_english_is_the_default_and_unchanged(tech_client):
    page = text_of(tech_client, "/dashboard")
    assert 'lang="en" dir="ltr"' in page and "My recent diagnoses" in page


def test_manager_pages_stay_english_and_say_so(manager_client):
    to_arabic(manager_client)
    page = text_of(manager_client, "/admin/audit")
    assert 'lang="en" dir="ltr"' in page and "متاحة باللغة الإنجليزية فقط" in page
    assert 'lang="ar" dir="rtl"' in text_of(manager_client, "/inventory")


def test_switching_language_sets_the_cookie_and_returns(client, seeded):
    response = client.post("/language", data={"language": "ar", "next": "/login?next=%2Finventory"})
    assert response.location == "/login?next=%2Finventory" and "autosys_language=ar" in response.headers["Set-Cookie"]
    assert "تسجيل الدخول" in text_of(client, "/login")
    assert "Set-Cookie" not in client.post("/language", data={"language": "xx"}).headers


@pytest.mark.parametrize("target, safe", [
    ("/inventory?q=a", True), ("", False), ("inventory", False), ("//evil.example", False),
    ("/\\evil.example", False), ("https://evil.example", False),
])
def test_only_local_paths_are_followed(target, safe):
    assert is_local_path(target) is safe


def test_stored_data_stays_english(tech_client):
    """The export used for training must not depend on the language of the page."""
    to_arabic(tech_client)
    tech_client.post("/diagnosis/new", data=VALID)
    assert "Brakes" in Diagnosis.query.one().top3_json
    assert ",Brakes," in text_of(tech_client, "/diagnosis/history/export.csv")


def test_dates(app):
    day = datetime(2026, 12, 26, 9, 5)
    assert translation.format_date(day, "%d %b %Y") == "26 Dec 2026"
    with app.test_request_context("/login", headers={"Cookie": "autosys_language=ar"}):
        assert translation.format_date(day, "%A %d %B %Y") == "السبت 26 ديسمبر 2026"
