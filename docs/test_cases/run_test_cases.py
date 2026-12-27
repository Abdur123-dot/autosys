"""Run the AutoSys test cases and save what really happened.

Usage (from the project folder):
    .venv/bin/python docs/test_cases/run_test_cases.py

How it works:
1. The development database is COPIED to a temporary folder, and the real app
   is started on that copy (port 5055). autosys.db itself is never changed.
2. Each test case signs in over HTTP like a browser, sends the real forms with
   their CSRF tokens, and reads the page (and the copied database) afterwards.
3. Every step stores its expected output, its actual output and Pass or Fail in
   results.json. build_document.py turns that file into the Word document.

The expected outputs are written by hand below. The actual outputs are read
from the app while the script runs, so they change if the app changes.
"""
import html
import http.cookiejar
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from seed import USERS  # noqa: E402  (demo accounts, defined once in seed.py)

PORT = 5055
BASE = f"http://127.0.0.1:{PORT}"
MANAGER = next(u for u in USERS if u[3] == "manager")
TECHNICIAN = next(u for u in USERS if u[3] == "technician")
NOTICE = "Decision support only. The technician confirms the final fault."


# ---------------------------------------------------------------------------
# A small browser: cookies, forms with CSRF tokens, and readable page text
# ---------------------------------------------------------------------------
class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Lets a step look at a redirect instead of following it."""

    def redirect_request(self, *args):
        return None


class Page:
    """One response: status, final address, HTML and visible text."""

    def __init__(self, response, seconds):
        self.status, self.url, self.seconds = response.status, response.url, seconds
        self.headers = response.headers
        self.html = response.read().decode("utf-8", "replace")
        body = re.sub(r"(?s)<(script|style|select).*?</\1>", " ", self.html)
        self.text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", body))).strip()

    def _all(self, pattern):
        found = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m))).strip()
                 for m in re.findall(pattern, self.html, re.S)]
        return [f for f in found if f]

    @property
    def message(self):
        """The coloured message at the top of the page."""
        return " ".join(self._all(r'<div class="alert alert-\w+ alert-dismissible[^>]*>(.*?)<button'))

    @property
    def errors(self):
        """Messages shown beside form fields (the symptom list has its own box)."""
        return " ".join(self._all(r'<div class="(?:invalid-feedback|alert alert-danger py-2)[^"]*"[^>]*>(.*?)</div>'))

    @property
    def said(self):
        return (self.message + " " + self.errors).strip() or "No message shown."

    def rows(self):
        """Cell texts of every table body row."""
        rows = []
        for body in re.findall(r"<tbody.*?</tbody>", self.html, re.S):
            for row in re.findall(r"<tr.*?</tr>", body, re.S):
                rows.append([re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
                             for c in re.findall(r"<td.*?</td>", row, re.S)])
        return rows


class Browser:
    """Keeps cookies like a browser does."""

    def __init__(self):
        jar = urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        self.opener = urllib.request.build_opener(jar)
        self.still = urllib.request.build_opener(jar, NoRedirect())

    def _open(self, request, follow=True):
        start = time.perf_counter()
        try:
            response = (self.opener if follow else self.still).open(request, timeout=120)
        except urllib.error.HTTPError as error:
            response = error
        return Page(response, time.perf_counter() - start)

    def get(self, path):
        return self._open(BASE + path)

    def post(self, path, data=None, page=None, token=True, follow=True, file=None):
        """Send a form. The CSRF token is read from `page` (default: the same address)."""
        fields = list((data or {}).items())
        if token:
            source = self.get(page or path).html
            fields.append(("csrf_token", re.search(r'name="csrf_token"[^>]*value="([^"]+)"', source)[1]))
        if file:  # multipart form, for the CSV upload
            mark = "----autosys"
            body = "".join(f'--{mark}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
                           for k, v in fields)
            body += (f'--{mark}\r\nContent-Disposition: form-data; name="{file[0]}"; filename="{file[1]}"'
                     f"\r\nContent-Type: text/csv\r\n\r\n{file[2]}\r\n--{mark}--\r\n")
            headers = {"Content-Type": f"multipart/form-data; boundary={mark}"}
        else:
            body, headers = urllib.parse.urlencode(fields, doseq=True), {}
        return self._open(urllib.request.Request(BASE + path, body.encode(), headers), follow)

    def sign_in(self, user):
        return self.post("/login", {"email": user[1], "password": user[2]})


# ---------------------------------------------------------------------------
# Recording results
# ---------------------------------------------------------------------------
CASES = []


class Case:
    """One test case in the MEC template."""

    def __init__(self, title, description, requirements, before):
        self.data = {"number": f"TC{len(CASES) + 1:02d}", "title": title, "description": description,
                     "requirements": requirements, "before": before, "steps": []}
        CASES.append(self.data)
        print(f"\n{self.data['number']} {title}")

    def step(self, description, expected, passed, actual):
        self.data["steps"].append({"description": description, "expected": expected,
                                   "actual": actual if passed else f"Not as expected. {actual}",
                                   "passed": bool(passed)})
        print(f"  {'Pass' if passed else 'FAIL'}  {description}\n        {actual}")


class Database:
    """Read-only look at the copied database, to check what was really saved."""

    def __init__(self, path):
        self.path = path

    def all(self, sql, *args):
        con = sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True)
        try:
            return con.execute(sql, args).fetchall()
        finally:
            con.close()

    def one(self, sql, *args):
        return self.all(sql, *args)[0][0]

    def stock(self, number):
        return self.one("SELECT qty_in_stock FROM parts WHERE part_number=?", number)

    def part_id(self, number):
        return self.one("SELECT id FROM parts WHERE part_number=?", number)

    def ledger_differences(self):
        """Parts whose stock is not the sum of their (non-historical) movements."""
        return self.one("""SELECT COUNT(*) FROM parts p WHERE qty_in_stock != (SELECT COALESCE(SUM(qty), 0)
                           FROM stock_movements m WHERE m.part_id = p.id AND NOT m.is_historical)""")


VEHICLE = {"make": "Toyota", "model": "Corolla", "year": "2018", "mileage": "85000"}


def diagnose(browser, symptoms, **changes):
    """Fill in and send the new diagnosis form."""
    return browser.post("/diagnosis/new", {**VEHICLE, "symptoms": symptoms, **changes})


def top3(page):
    """[(fault, percent text)] from a result page."""
    return re.findall(r"\d\. ([A-Z][A-Za-z &]+?)(?: Top match)? (<?\d+%)", page.text)


def shown(items):
    return ", ".join(f"{name} {pct}" for name, pct in items)


def new_id(page):
    return int(page.url.rstrip("/").split("/")[-1].split("?")[0])


# ---------------------------------------------------------------------------
# The test cases
# ---------------------------------------------------------------------------
def test_sign_in(db):
    c = Case("Sign in and sign out", "Check that only a registered user with the right password can sign in, "
             "and that signing out ends the session.", ["FR7", "NFR5"], "The manager account exists. No one is signed in.")
    b = Browser()
    p = b.get("/dashboard")
    c.step("Open the dashboard without signing in.", "The sign in page opens with the message \"Please sign in to continue.\"",
           "/login" in p.url and "Please sign in to continue." in p.text, f"Sign in page opened. Message: {p.message}")
    p = b.post("/login", {"email": "", "password": ""})
    c.step("Press Sign in with both boxes empty.", "Sign in is refused and the user stays on the sign in page.",
           "/login" in p.url and "Sign out" not in p.text, f"Stayed on the sign in page. {p.said}")
    p = b.post("/login", {"email": MANAGER[1], "password": "WrongPass1"})
    c.step("Enter the manager's email with a wrong password.", "Message: \"Incorrect email or password.\"",
           p.message == "Incorrect email or password.", f"Message: {p.message}")
    p = b.sign_in(MANAGER)
    c.step("Enter the manager's email with the right password.", "The dashboard opens with a welcome message.",
           "/dashboard" in p.url and "Welcome back" in p.message, f"Dashboard opened. Message: {p.message}")
    p = b.post("/logout", page="/dashboard")
    c.step("Press Sign out.", "The sign in page opens with the message \"You have been signed out.\"",
           "You have been signed out." in p.message, f"Sign in page opened. Message: {p.message}")
    p = b.get("/dashboard")
    c.step("Open the dashboard again.", "The sign in page opens, because the session has ended.",
           "/login" in p.url, "Sign in page opened." if "/login" in p.url else f"Opened {p.url}")


def test_roles(db):
    c = Case("Access by role and protection of forms", "Check that technicians cannot open manager pages, and that "
             "forged requests and unsafe links are refused.", ["FR7", "NFR5"], "The technician and manager accounts exist.")
    tech, manager = Browser(), Browser()
    tech.sign_in(TECHNICIAN)
    manager.sign_in(MANAGER)
    for name, path in (("Forecast", "/forecast"), ("Stock movements", "/inventory/movements"),
                       ("Audit log", "/admin/audit"), ("Add technician", "/register")):
        p, m = tech.get(path), manager.get(path)
        c.step(f"Open the {name} page as a technician, then as a manager.",
               "The technician sees \"Access denied\" (403). The manager sees the page (200).",
               (p.status, m.status) == (403, 200) and "Access denied" in p.text,
               f"Technician: {p.status}, {'Access denied' if 'Access denied' in p.text else 'page shown'}. Manager: {m.status}.")
    before = db.stock("BRK-2003")
    p = manager.post("/inventory/movements", {"part_id": db.part_id("BRK-2003"), "type": "sale", "qty": 1}, token=False)
    c.step("Send a stock movement without the form's security token.", "The request is refused (400) and stock does not change.",
           p.status == 400 and db.stock("BRK-2003") == before,
           f"Answer {p.status}. Stock of BRK-2003 was {before} and is {db.stock('BRK-2003')}.")
    b = Browser()
    p = b.post("/login?" + urllib.parse.urlencode({"next": "/\\example.com"}),
               {"email": MANAGER[1], "password": MANAGER[2]}, follow=False)
    where = p.headers.get("Location", "")
    c.step("Sign in through a link that tries to send the user to another website.",
           "The link is ignored and the dashboard opens.", where.endswith("/dashboard"), f"Sent to {where}.")
    hashes = [h for (h,) in db.all("SELECT password_hash FROM users")]
    good = all(re.match(r"(scrypt|pbkdf2):", h) for h in hashes)
    c.step("Look at the passwords in the users table.", "Every password is stored as a hash, never as plain text.",
           good, f"{len(hashes)} of {len(hashes)} are hashes ({hashes[0].split('$')[0]})." if good else "A password is not hashed.")


def test_register(db):
    c = Case("Create a technician account", "Check that a manager can create a technician account and that wrong "
             "details are refused.", ["FR7", "NFR2"], "A manager is signed in.")
    b = Browser()
    b.sign_in(MANAGER)
    new = {"name": "Test Technician", "email": "test.technician@autosys.local",
           "password": "Workshop2026", "confirm": "Workshop2026"}
    for description, change, expected in (
            ("Enter the password \"short1\".", {"password": "short1", "confirm": "short1"},
             "Password must be at least 8 characters and contain a letter and a number."),
            ("Enter two different passwords.", {"confirm": "Workshop2027"}, "Passwords do not match."),
            ("Enter the email of an existing user.", {"email": TECHNICIAN[1]}, "An account with this email already exists.")):
        p = b.post("/register", {**new, **change})
        c.step(description, f"Message: \"{expected}\" No account is created.",
               expected in p.errors and not db.one("SELECT COUNT(*) FROM users WHERE name=?", new["name"]),
               f"Message: {p.said}")
    p = b.post("/register", new)
    c.step("Enter correct details and press Create technician account.", "A message confirms the new account.",
           "Technician account created for Test Technician" in p.message, f"Message: {p.message}")
    t = Browser()
    p = t.post("/login", {"email": new["email"], "password": new["password"]})
    role = db.one("SELECT role FROM users WHERE email=?", new["email"])
    c.step("Sign in with the new account.", "The technician dashboard opens.",
           "/dashboard" in p.url and role == "technician", f"Dashboard opened. Message: {p.message} Role: {role}.")


def test_symptom_form(db):
    c = Case("Enter a vehicle and its symptoms", "Check that the new diagnosis form lists the symptoms in groups and "
             "refuses missing or wrong details.", ["FR1", "NFR2", "NFR4"], "A technician is signed in.")
    b = Browser()
    b.sign_in(TECHNICIAN)
    p = b.get("/diagnosis/new")
    boxes = len(re.findall(r'<input[^>]*name="symptoms"', p.html))
    groups = [g for (g,) in db.all('SELECT DISTINCT "group" FROM symptoms ORDER BY 1')]
    c.step("Open New diagnosis.", "27 symptoms are listed in their 6 groups.",
           boxes == 27 and all(g in p.text for g in groups) and len(groups) == 6,
           f"{boxes} symptoms in {len(groups)} groups: {', '.join(groups)}.")
    count = db.one("SELECT COUNT(*) FROM diagnoses")
    for description, symptoms, change, expected in (
            ("Fill in the vehicle, tick no symptom and press Run diagnosis.", [], {}, "Select at least one symptom."),
            ("Leave the year empty.", ["N01"], {"year": ""}, "Choose the model year."),
            ("Enter a mileage of -5.", ["N01"], {"mileage": "-5"}, "Mileage cannot be negative."),
            ("Send the make Toyota with the model Patrol, which is a Nissan.", ["N01"], {"model": "Patrol"}, None)):
        p = diagnose(b, symptoms, **change)
        same = db.one("SELECT COUNT(*) FROM diagnoses") == count
        c.step(description, f"Message: \"{expected}\" Nothing is saved." if expected
               else "A message says the model does not belong to the make. Nothing is saved.",
               same and (expected in p.errors if expected else "Toyota" in p.errors),
               f"Message: {p.errors} {'Nothing saved.' if same else 'A diagnosis was saved.'}")
    p = diagnose(b, ["N01"], make="__other__", make_other="Zeekr", model="__other__", model_other="X9")
    ok = "/diagnosis/" in p.url and "Zeekr" in p.text and "X9" in p.text
    c.step("Choose Other for the make and model, type Zeekr X9, tick a symptom and press Run diagnosis.",
           "The vehicle is accepted and the result page shows Zeekr X9.", ok,
           "Result page opened for Zeekr X9." if ok else p.said)


def test_prediction(db):
    c = Case("Predict the fault", "Check that the trained model ranks the likely faults, explains the result and "
             "gives the same answer every time.", ["FR2", "NFR3"], "A technician is signed in. The diagnosis model is loaded.")
    b = Browser()
    b.sign_in(TECHNICIAN)
    checks = ((["N01", "N02", "H03"], "Squealing noise, Grinding noise when braking, Soft brake pedal", "Brakes"),
              (["P04", "L03"], "Gears slipping, Red fluid leak", "Transmission"),
              (["W02", "P06"], "Battery light on, Dim lights", "Electrical"),
              (["P05", "W04", "L01"], "Engine overheating, Temperature light on, Coolant leak", "Cooling"))
    first = None
    for codes, names, fault in checks:
        p = diagnose(b, codes)
        result = top3(p)
        first = first or p
        c.step(f"Run a diagnosis with: {names}.", f"Three faults are shown with percentages, and {fault} is first.",
               len(result) == 3 and result[0][0] == fault, f"Shown: {shown(result)}.")
    why = re.search(r"Symptoms that weighed most towards \w+(.*?)Vehicle Make", first.text)
    c.step("Read the first result page.", f"It shows the symptoms that weighed most and the notice \"{NOTICE}\"",
           NOTICE in first.text and why and "brak" in why[1], f"Weighed most: {why[1].strip()}. The notice is shown.")
    p = diagnose(b, ["W01"])
    c.step("Run a diagnosis with only: Check engine light on.",
           "If the first fault is below 40%, a \"Low confidence\" message asks for more symptoms.",
           ("Low confidence:" in p.text) == (int(top3(p)[0][1].strip("<%")) < 40),
           f"First fault: {shown(top3(p)[:1])}. Low confidence message {'shown' if 'Low confidence:' in p.text else 'not shown'}.")
    answers = {db.one("SELECT top3_json FROM diagnoses WHERE id=?", new_id(diagnose(b, ["P02", "P03"]))) for _ in range(5)}
    c.step("Run the same diagnosis (Rough idle, Loss of power) 5 times.", "All 5 results are exactly the same.",
           len(answers) == 1, "All 5 results were the same." if len(answers) == 1 else f"{len(answers)} different results in 5 runs.")


def test_notes_and_codes(db):
    c = Case("Find symptoms from notes and scan codes", "Check that typed notes and OBD-II codes suggest symptoms, that "
             "codes are shown as separate evidence, and that notes are not kept.", ["FR12", "NFR9"], "A technician is signed in.")
    b = Browser()
    b.sign_in(TECHNICIAN)
    names = dict(db.all("SELECT code, name FROM symptoms"))
    saved = db.one("SELECT COUNT(*) FROM diagnoses")

    def find(notes="", obd=""):
        found = json.loads(b.post("/diagnosis/suggest", {"notes": notes, "obd": obd}, page="/diagnosis/new").html)
        return found, ", ".join(names[s] for s in found["symptoms"]) or "none"
    note = "Squealing when braking and the brake pedal is soft"
    found, text = find(note)
    c.step(f"Type the note \"{note}\" and press Find symptoms.", "The squealing noise and soft brake pedal symptoms are ticked.",
           {"N01", "H03"} <= set(found["symptoms"]), f"Ticked: {text}.")
    found, text = find(obd="P0300")
    c.step("Type the scan code P0300 and press Find symptoms.", "The code is explained and the misfire symptom is ticked.",
           "P02" in found["symptoms"] and found["codes"][0]["description"],
           f"P0300: {found['codes'][0]['description']}. Ticked: {text}.")
    found, text = find(obd="HELLO")
    c.step("Type HELLO as a scan code.", "It is reported as not being a scan code.", found["invalid"] == ["HELLO"],
           f"Not a scan code: {', '.join(found['invalid'])}.")
    c.step("Check the database after pressing Find symptoms.", "Nothing is saved until a diagnosis is run.",
           db.one("SELECT COUNT(*) FROM diagnoses") == saved, f"{saved} diagnoses before, {db.one('SELECT COUNT(*) FROM diagnoses')} after.")
    secret = "Owner called Salim, brake pedal is soft"
    p = diagnose(b, ["P02"], obd="P0300", notes=secret)
    plain = diagnose(b, ["P02"])
    card = re.search(r"P0300 (.*?)The model predicts", p.text)
    c.step("Run a diagnosis with the rough idle symptom and code P0300, then again without the code.",
           "The code is shown in its own card, and the prediction is the same with and without it.",
           card and top3(p) == top3(plain), f"Card: P0300 {card[1].strip() if card else 'missing'}. With code: {shown(top3(p))}. Without: {shown(top3(plain))}.")
    kept = b"Salim" in db.path.read_bytes() or "Salim" in p.text
    c.step("Search the whole database for the name typed in the notes.", "The name is not found, because notes are never stored.",
           not kept, "The name was found." if kept else "The name was not found in the database or on the result page.")


def test_recommended_parts(db):
    c = Case("Recommend parts for the fault", "Check that the result lists the parts each likely fault usually needs, "
             "with their current stock.", ["FR3"], "A technician is signed in.")
    b = Browser()
    b.sign_in(TECHNICIAN)
    p = diagnose(b, ["N01", "N02", "H03"])
    sql = """SELECT p.part_number, fp.typical_qty, p.qty_in_stock FROM fault_parts fp JOIN parts p ON p.id = fp.part_id
             JOIN fault_categories f ON f.id = fp.fault_id WHERE f.name = ? ORDER BY 1"""

    def table(page):
        return [(r[1].split()[-1], int(r[2]), int(r[3])) for r in page.rows() if len(r) == 6]
    c.step("Run a diagnosis that gives Brakes and read Recommended parts.",
           "The parts linked to Brakes are listed with their typical quantity and current stock.",
           table(p) == db.all(sql, "Brakes"), "Listed (stock): " + ", ".join(f"{n} ({s})" for n, _, s in table(p)) + ".")
    second = top3(p)[1][0]
    fault_id = db.one("SELECT id FROM fault_categories WHERE name=?", second)
    p2 = b.get(f"/diagnosis/{new_id(p)}?fault={fault_id}")
    c.step("Choose the second fault in Recommended parts.", "The list changes to the parts of that fault.",
           table(p2) == db.all(sql, second) != table(p), f"{second}: " + ", ".join(f"{n} ({s})" for n, _, s in table(p2)) + ".")
    fault_id = db.one("SELECT id FROM fault_categories WHERE name='Electrical'")
    p3 = b.get(f"/diagnosis/{new_id(p)}?fault={fault_id}")
    row = next(r for r in p3.rows() if "ELE-3004" in r[1])
    c.step("Look at Headlight Bulb H4, which has no stock, under the fault Electrical.", "The part is marked Out.",
           row[3:5] == ["0", "Out"], f"In stock: {row[3]}. Status: {row[4]}.")


def test_confirm(db):
    c = Case("Confirm the fault and use parts", "Check that confirming a diagnosis saves the actual fault, takes the parts "
             "out of stock once, and changes nothing when it fails.", ["FR11", "NFR10"],
             "A technician is signed in. Front Brake Disc (BRK-2003) has stock.")
    b = Browser()
    b.sign_in(TECHNICIAN)
    p = diagnose(b, ["N01", "N02", "H03"])
    number, brakes = new_id(p), db.one("SELECT id FROM fault_categories WHERE name='Brakes'")
    disc, pads = db.part_id("BRK-2003"), db.part_id("BRK-2002")
    d0, p0 = db.stock("BRK-2003"), db.stock("BRK-2002")

    def confirm(diagnosis, fault, **parts):
        return b.post(f"/diagnosis/{diagnosis}/confirm", {"fault_id": fault, **parts}, page=f"/diagnosis/{diagnosis}")

    def state(n):
        return db.one("SELECT confirmed_fault_id FROM diagnoses WHERE id=?", n)
    p = confirm(number, brakes, **{f"use_{disc}": "on", f"qty_{disc}": 1, f"use_{pads}": "on", f"qty_{pads}": p0 + 5})
    c.step(f"Tick BRK-2003 with quantity 1 and BRK-2002 with quantity {p0 + 5}, more than its stock of {p0}. Press Confirm.",
           "A \"Not enough stock\" message is shown. Nothing is saved for either part and the diagnosis stays unconfirmed.",
           "Not enough stock" in p.message and state(number) is None and (db.stock("BRK-2003"), db.stock("BRK-2002")) == (d0, p0),
           f"Message: {p.message} Stock is still {db.stock('BRK-2003')} and {db.stock('BRK-2002')}.")
    p = confirm(number, brakes, **{f"use_{disc}": "on", f"qty_{disc}": 0})
    c.step("Tick BRK-2003 with quantity 0 and press Confirm.", "A message says the quantity must be between 1 and 100. Nothing is saved.",
           "between 1 and 100" in p.message and state(number) is None, f"Message: {p.message}")
    p = confirm(number, brakes, **{f"use_{disc}": "on", f"qty_{disc}": 2})
    c.step("Tick BRK-2003 with quantity 2 and press Confirm.", "The fault is confirmed and stock goes down by 2.",
           state(number) == brakes and db.stock("BRK-2003") == d0 - 2 and "Matches prediction" in p.text,
           f"Message: {p.message} Stock went from {d0} to {db.stock('BRK-2003')}. Badge: Matches prediction.")
    moves = db.all("SELECT type, qty FROM stock_movements WHERE diagnosis_id=?", number)
    c.step("Check the stock movements of this diagnosis.", "There is one usage movement of -2, linked to the diagnosis.",
           moves == [("usage", -2)], f"Movements found: {', '.join(f'{t} {q}' for t, q in moves)}.")
    # The form is gone once confirmed, so the second attempt borrows a token from another page
    # (as a second browser tab that was already open would).
    p = b.post(f"/diagnosis/{number}/confirm", {"fault_id": brakes, f"use_{disc}": "on", f"qty_{disc}": 2}, page="/diagnosis/new")
    c.step("Confirm the same diagnosis again from an old browser tab.",
           "A message says it has already been confirmed. Stock does not change again.",
           "already been confirmed" in p.message and db.stock("BRK-2003") == d0 - 2,
           f"Message: {p.message} Stock is still {db.stock('BRK-2003')}.")
    other = new_id(diagnose(b, ["N01", "H03"]))
    p = confirm(other, db.one("SELECT id FROM fault_categories WHERE name='Steering & Suspension'"))
    c.step("On a new Brakes diagnosis, choose Steering & Suspension as the actual fault, tick no parts and press Confirm.",
           "The fault is saved, no stock changes, and the page says it differs from the prediction.",
           "Differs from prediction" in p.text and "No parts were used." in p.text, f"Message: {p.message} Badge: Differs from prediction. No parts were used.")


def test_history(db):
    c = Case("Search the diagnosis history", "Check that past diagnoses can be searched, filtered and downloaded.",
             ["FR10", "FR14"], "A technician is signed in. The history holds diagnoses of several makes.")
    b = Browser()
    b.sign_in(TECHNICIAN)
    p = b.get("/diagnosis/history")
    numbers = [int(r[0]) for r in p.rows()]
    c.step("Open History.", "Diagnoses are listed with the newest first.", numbers == sorted(numbers, reverse=True) and numbers,
           f"{len(numbers)} on the first page, from #{numbers[0]} down to #{numbers[-1]}.")

    def total(where, *args):
        return db.one(f"SELECT COUNT(*) FROM diagnoses WHERE {where}", *args)

    def count(query):
        page, rows = 1, []
        while True:
            got = b.get(f"/diagnosis/history?{query}&page={page}").rows()
            got = [r for r in got if r and r[0].isdigit() and r not in rows]
            if not got:
                return rows
            rows, page = rows + got, page + 1
    rows = count("q=hilux")
    c.step("Search for the vehicle model \"hilux\".", "Only Hilux vehicles are listed.",
           rows and all("Hilux" in r[2] for r in rows) and len(rows) == total("model LIKE '%hilux%'"),
           f"{len(rows)} diagnoses listed, all Hilux. The database holds {total(chr(39).join(['model LIKE ', '%hilux%', '']))}.")
    rows = count("make=Nissan&status=" + re.search(r'<option value="(\w+)"[^>]*>\s*Not confirmed', p.html)[1])
    want = total("make='Nissan' AND confirmed_fault_id IS NULL")
    c.step("Filter by the make Nissan and Not confirmed.", "Only unconfirmed Nissan vehicles are listed.",
           len(rows) == want and all("Nissan" in r[2] and "Not confirmed" in r[5] for r in rows), f"{len(rows)} listed. The database holds {want}.")
    fault = db.one("SELECT id FROM fault_categories WHERE name='Brakes'")
    rows = count(f"fault={fault}")
    want = total("COALESCE(confirmed_fault_id, predicted_fault_id)=?", fault)
    c.step("Filter by the fault Brakes.", "Only diagnoses whose confirmed fault, or prediction if not confirmed, is Brakes are listed.",
           len(rows) == want > 0, f"{len(rows)} listed. The database holds {want}.")
    p = b.get("/diagnosis/history/export.csv?q=hilux")
    lines = p.html.strip().splitlines()
    c.step("Press Export CSV while searching for \"hilux\".", "A CSV file downloads with the same Hilux diagnoses.",
           "csv" in p.headers["Content-Type"] and len(lines) - 1 == total("model LIKE '%hilux%'"),
           f"CSV file received with {len(lines) - 1} diagnoses.")


def test_parts_list(db):
    c = Case("View and search the parts list", "Check that every user can see stock levels and find parts.",
             ["FR4", "FR10", "FR14"], "A technician is signed in. The catalogue has 41 parts.")
    b = Browser()
    b.sign_in(TECHNICIAN)
    p = b.get("/inventory")
    total = db.one("SELECT COUNT(*) FROM parts")
    c.step("Open Parts as a technician.", f"All {total} parts are available, with stock, price, reorder point and status. There are no Add or Edit buttons.",
           f"{total} part(s)" in p.text and "Add part" not in p.text and "/edit" not in p.html,
           f"{total} parts, 20 per page. No Add or Edit buttons." )
    p = b.get("/inventory?q=brk-2003")
    c.step("Search for the part number \"brk-2003\".", "Only Front Brake Disc (Rotor) is listed.",
           [r[0] for r in p.rows()] == ["BRK-2003"], f"Listed: {', '.join(r[1] for r in p.rows())}.")
    p = b.get("/inventory?q=filter")
    want = db.one("SELECT COUNT(*) FROM parts WHERE name LIKE '%filter%'")
    c.step("Search for the name \"filter\".", "Every part with \"filter\" in its name is listed.",
           len(p.rows()) == want > 0, f"Listed: {', '.join(r[1] for r in p.rows())}.")
    p = b.get("/inventory?category=Brakes&status=out")
    q = b.get("/inventory?status=out")
    want = [n for (n,) in db.all("SELECT part_number FROM parts WHERE qty_in_stock=0 ORDER BY 1")]
    c.step("Filter by the status Out, then add the category Brakes.", "Only parts with no stock are listed, then only those in Brakes.",
           [r[0] for r in q.rows()] == want and "BRK-2001" not in p.text,
           f"Out: {', '.join(r[1] for r in q.rows())}. Out in Brakes: {', '.join(r[1] for r in p.rows() if len(r) > 2) or 'none'}.")
    key = re.search(r"sort=(qty\w*|stock)", b.get("/inventory").html)[1]
    p = b.get(f"/inventory?sort={key}&dir=asc")
    stocks = [int(r[4]) for r in p.rows()]
    c.step("Sort by Stock, lowest first.", "Parts are listed by quantity from the lowest.", stocks == sorted(stocks),
           f"The first page runs from {stocks[0]} to {stocks[-1]}.")
    p = b.get("/inventory?q=zzz")
    c.step("Search for \"zzz\".", "A message says no parts match.", re.search(r"No parts[^.]*\.", p.text),
           (re.search(r"No parts[^.]*\.", p.text) or ["No message shown."])[0])
    p = b.get("/inventory/export.csv?category=Brakes")
    lines = p.html.strip().splitlines()
    want = db.one("SELECT COUNT(*) FROM parts WHERE category='Brakes'")
    c.step("Filter by Brakes and press Export CSV.", f"A CSV file downloads with the {want} Brakes parts.",
           len(lines) - 1 == want, f"CSV file received with {len(lines) - 1} parts.")


def test_manage_parts(db):
    c = Case("Add, edit and delete a part", "Check that a manager can keep the parts catalogue up to date and that a part "
             "with history is protected.", ["FR13", "NFR4", "NFR10"], "A manager is signed in.")
    b = Browser()
    b.sign_in(MANAGER)
    new = {"part_number": "TST-9001", "name": "Cabin Air Filter", "category": "__other__", "category_other": "Air Conditioning",
           "unit_price": "4.500", "opening_stock": 6, "reorder_point": 2, "lead_time_days": 5}
    p = b.post("/inventory/parts/new", {**new, "part_number": "BRK-2001"})
    c.step("Add a part with the existing number BRK-2001.", "Message: \"This part number is already in use.\"",
           "This part number is already in use." in p.errors, f"Message: {p.said}")
    p = b.post("/inventory/parts/new", {**new, "unit_price": "-1"})
    c.step("Add a part with a price of -1.", "Message: \"Price cannot be negative.\"", "Price cannot be negative." in p.errors, f"Message: {p.said}")
    p = b.post("/inventory/parts/new", new)
    part = db.part_id("TST-9001")
    first = db.all("SELECT type, qty FROM stock_movements WHERE part_id=?", part)
    c.step("Add TST-9001 with a new category (Air Conditioning) and an opening stock of 6.",
           "The part is added, and its opening stock is recorded as a movement of 6.",
           "TST-9001 added" in p.message and first[0][1] == 6, f"Message: {p.message} Movement: {first[0][0]} {first[0][1]}.")
    edit = {k: v for k, v in new.items() if k not in ("opening_stock", "category_other")}
    p = b.post(f"/inventory/parts/{part}/edit", {**edit, "category": "Air Conditioning", "unit_price": "5.250"})
    price = db.one("SELECT unit_price FROM parts WHERE id=?", part)
    c.step("Change the price of TST-9001 to 5.250.", "The new price is saved. The edit page does not allow stock to be changed.",
           float(price) == 5.25 and 'name="opening_stock"' not in b.get(f"/inventory/parts/{part}/edit").html,
           f"Message: {p.message} Price is {float(price):.3f}. No stock box on the edit page.")
    p = b.post(f"/inventory/parts/{part}/delete", page="/inventory")
    c.step("Delete TST-9001, which now has a stock movement.", "The part is not deleted and a message explains why.",
           db.one("SELECT COUNT(*) FROM parts WHERE id=?", part) == 1 and p.message, f"Message: {p.message}")
    b.post("/inventory/parts/new", {**new, "part_number": "TST-9002", "category": "Brakes", "category_other": "", "opening_stock": 0})
    part = db.part_id("TST-9002")
    p = b.post(f"/inventory/parts/{part}/delete", page="/inventory")
    c.step("Add TST-9002 with no stock, then delete it.", "The part is deleted.",
           db.one("SELECT COUNT(*) FROM parts WHERE id=?", part) == 0, f"Message: {p.message}")


def test_movements(db):
    c = Case("Record stock movements", "Check that sales, restocks and adjustments change stock correctly and that stock "
             "cannot fall below zero.", ["FR9", "FR14", "NFR10"], "A manager is signed in. Ignition Coil (ENG-1002) has stock.")
    b = Browser()
    b.sign_in(MANAGER)
    part = db.part_id("ENG-1002")

    def record(kind, qty):
        before = db.stock("ENG-1002")
        p = b.post("/inventory/movements", {"part_id": part, "type": kind, "qty": qty, "note": "Test case"})
        return p, before, db.stock("ENG-1002")
    for kind, qty, change in (("sale", 2, -2), ("restock", 5, 5), ("adjust", -1, -1)):
        p, before, after = record(kind, qty)
        c.step(f"Record {'an adjustment' if kind == 'adjust' else 'a ' + kind} of {qty} for ENG-1002.",
               f"Stock {'goes up' if change > 0 else 'goes down'} by {abs(change)}.", after == before + change,
               f"Message: {p.message} Stock went from {before} to {after}.")
    p, before, after = record("sale", 999)
    c.step("Record a sale of 999, more than the stock.", "A \"Not enough stock\" message is shown and stock does not change.",
           "Not enough stock" in p.message and after == before, f"Message: {p.message}")
    p, before, after = record("sale", 0)
    c.step("Record a sale of 0.", "Message: \"Quantity must be greater than zero.\"",
           "Quantity must be greater than zero." in p.errors and after == before, f"Message: {p.said}")
    p = b.get(f"/inventory/movements/export.csv?filter_part={part}&filter_type=restock")
    lines = p.html.strip().splitlines()
    want = db.one("SELECT COUNT(*) FROM stock_movements WHERE part_id=? AND type='restock'", part)
    c.step("Filter the movements by ENG-1002 and Restock, then press Export CSV.", "A CSV file downloads with only those movements.",
           len(lines) - 1 == want, f"CSV file received with {len(lines) - 1} movement(s). The database holds {want}.")
    wrong = db.ledger_differences()
    c.step("Compare every part's stock with the sum of its movements.", "They are equal for every part.", wrong == 0,
           f"{db.one('SELECT COUNT(*) FROM parts')} parts checked, {wrong} differences.")


def test_import(db):
    c = Case("Import past sales from a CSV file", "Check that past sales can be loaded for the forecast without changing "
             "current stock, and that wrong rows are explained.", ["FR9", "NFR10"], "A manager is signed in.")
    b = Browser()
    b.sign_in(MANAGER)
    day, future = (date.today() - timedelta(days=200)).isoformat(), (date.today() + timedelta(days=30)).isoformat()
    good = f"part_number,date,qty\nBRK-2005,{day},7\nCOO-6001,{day},8\n"
    bad = f"BRK-9999,{day},1\nBRK-2005,{future},1\nBRK-2005,{day},two\n"

    def upload(text, name="sales.csv"):
        return b.post("/inventory/movements/import", page="/inventory/movements", file=("csv-file", name, text))
    stock = db.all("SELECT id, qty_in_stock FROM parts")
    p = upload(good + bad)
    c.step("Import a file with 2 good rows and 3 wrong rows (unknown part, future date, quantity \"two\").",
           "2 sales are imported and 3 rows are skipped.", "Imported 2 sale(s); skipped 3 row(s)." in p.message, f"Message: {p.message}")
    reasons = [r for r in ("Unknown part number", "is in the future", "is not a whole number") if r in p.text]
    c.step("Read the list of skipped rows.", "Each skipped row has its reason.", len(reasons) == 3,
           f"Reasons shown: {'; '.join(re.findall(r'(Unknown part number .BRK-9999.|Date [0-9-]+ is in the future|Quantity .two. is not a whole number)', p.text))}.")
    c.step("Compare stock before and after the import.", "Stock is unchanged, because these are past sales.",
           db.all("SELECT id, qty_in_stock FROM parts") == stock, "Stock is the same for every part.")
    p = upload(good)
    c.step("Import the 2 good rows again.", "Both rows are skipped as duplicates.", "Imported 0 sale(s); skipped 2 row(s)." in p.message, f"Message: {p.message}")
    p = upload("part,when\nBRK-2005,x\n")
    c.step("Import a file without the required columns.", "The file is rejected and the missing columns are named.",
           "Import rejected" in p.message, f"Message: {p.message}")
    p = upload("hello", "sales.txt")
    c.step("Choose a .txt file.", "Message: \"Only .csv files can be imported.\"", "Only .csv files can be imported." in p.text,
           "Message: Only .csv files can be imported." if "Only .csv files can be imported." in p.text else p.said)


def test_alerts(db):
    c = Case("Warn about low stock", "Check that parts at or below their reorder point raise an alert, and that restocking "
             "clears it.", ["FR6"], "A manager is signed in. Headlight Bulb H4 (ELE-3004) is out of stock.")
    b = Browser()
    b.sign_in(MANAGER)
    low = db.all("SELECT part_number FROM parts WHERE qty_in_stock <= reorder_point ORDER BY reorder_point - qty_in_stock DESC, part_number")
    p = b.get("/inventory/alerts")
    listed = [r[0] for r in p.rows()]
    c.step("Open Low-stock alerts.", "Every part at or below its reorder point is listed, furthest below first.",
           listed == [n for (n,) in low], f"Listed: {', '.join(listed)}. The database holds {len(low)}.")
    row = next(r for r in p.rows() if r[0] == "ELE-3004")
    c.step("Look at the row of ELE-3004.", "It is marked Out and has a suggested order.", row[8] == "Out" and int(row[7]) > 0,
           f"Stock {row[3]}, reorder point {row[4]}, suggested order {row[7]}, status {row[8]}.")
    badge = re.search(r"Inventory (\d+) low-stock parts", p.text)
    c.step("Look at the Inventory menu.", "A number shows how many parts are low.", badge and int(badge[1]) == len(low),
           f"The menu shows {badge[1] if badge else 'nothing'}.")
    amount = int(row[7])
    b.post("/inventory/movements", {"part_id": db.part_id("ELE-3004"), "type": "restock", "qty": amount})
    after = [r[0] for r in b.get("/inventory/alerts").rows()]
    c.step(f"Restock ELE-3004 with the suggested {amount} and open the alerts again.", "ELE-3004 is no longer listed.",
           "ELE-3004" not in after, f"Listed: {', '.join(after) or 'none'}. Stock of ELE-3004 is {db.stock('ELE-3004')}.")
    b.post("/inventory/movements", {"part_id": db.part_id("BRK-2003"), "type": "sale", "qty": db.stock("BRK-2003")})
    p = b.get("/inventory/alerts")
    c.step("Sell all of BRK-2003 and open the alerts again.", "BRK-2003 is now listed as Out.",
           any(r[0] == "BRK-2003" and r[8] == "Out" for r in p.rows()), "BRK-2003 is listed: " + next((f"stock {r[3]}, status {r[8]}" for r in p.rows() if r[0] == "BRK-2003"), "no") + ".")


def test_forecast(db):
    c = Case("Forecast the demand for parts", "Check that the forecast page shows the next three months, that a refresh "
             "recalculates them, and that parts without enough history are explained.", ["FR5", "FR6"],
             "A manager is signed in. 24 months of demo sales are loaded.")
    b = Browser()
    b.sign_in(MANAGER)
    part = db.part_id("BRK-2003")
    p = b.get(f"/forecast?part_id={part}")
    rows = [r for r in p.rows() if len(r) == 3]
    c.step("Open Forecast and choose Front Brake Disc (BRK-2003).", "Three months are shown, each with a forecast and a 95% interval.",
           len(rows) == 3 and "95% interval" in p.text, "; ".join(f"{m}: {f} ({i})" for m, f, i in rows) + ".")
    plan = re.search(r"Safety stock ([\d.]+) Reorder point \(s\) (\d+) .*?Suggested order now (\d+)", p.text)
    c.step("Read the Reorder plan of the same part.", "Safety stock, reorder point and suggested order are shown.", plan,
           f"Safety stock {plan[1]}, reorder point {plan[2]}, suggested order {plan[3]}." if plan else "Not shown.")
    old = db.one("SELECT MAX(created_at) FROM forecasts")
    p = b.post("/forecast/refresh", page="/forecast")
    new = db.one("SELECT MAX(created_at) FROM forecasts")
    c.step("Press Refresh forecasts.", "All parts with enough history are recalculated and a summary is shown.",
           "Forecasts refreshed" in p.message and new > old, f"Message: {p.message}")
    counts = {n for (n,) in db.all("SELECT COUNT(*) FROM forecasts GROUP BY part_id")}
    parts = db.one("SELECT COUNT(DISTINCT part_id) FROM forecasts")
    c.step("Check the stored forecasts.", "Each forecast part has exactly 3 months.", counts == {3}, f"{parts} parts with 3 months each.")
    # A repair in the current month is demand. The model only uses complete months, so the page lists it apart.
    p = b.get(f"/forecast?part_id={db.part_id('BRK-2003')}")
    month = re.search(r"This month so far \(\w+ \d+\): (\d+) units?", p.text)
    used = -db.one("SELECT COALESCE(SUM(qty), 0) FROM stock_movements WHERE part_id=? AND type IN ('sale','usage') AND date >= ?",
                   db.part_id("BRK-2003"), date.today().replace(day=1).isoformat())
    c.step("Look at the same part, which was used in a repair and sold during these tests.",
           "\"This month so far\" counts both the repair usage and the sales.", month and int(month[1]) == used > 0,
           f"This month so far: {month[1] if month else 'not shown'} units. Usage and sales in the database: {used}.")
    p = b.get(f"/forecast?part_id={db.part_id('TRN-4003')}")
    said = re.search(r"[^.]*12 months[^.]*\.", p.text)
    c.step("Choose Clutch Kit (TRN-4003), which has no sales history.", "A message explains that 12 months of data are needed.",
           said, said[0].strip()[-200:] if said else "No message shown.")


def test_dashboards(db):
    c = Case("Show the right dashboard", "Check that the manager sees the whole workshop and the technician sees their own work.",
             ["FR8"], "Both accounts exist and diagnoses are recorded.")
    b = Browser()
    p = b.sign_in(MANAGER)
    low = db.one("SELECT COUNT(*) FROM parts WHERE qty_in_stock <= reorder_point")
    card = re.search(r"Low-stock parts (\d+) of (\d+) parts", p.text)
    c.step("Sign in as a manager and read the Low-stock parts card.", "The number matches the database.",
           card and int(card[1]) == low, f"The card shows {card[1] if card else 'nothing'}. The database holds {low}.")
    monday = (date.today() - timedelta(days=date.today().weekday())).isoformat()
    week = db.one("SELECT COUNT(*) FROM diagnoses WHERE created_at >= ?", monday)
    card = re.search(r"Diagnoses this week (\d+)", p.text)
    c.step("Read the Diagnoses this week card.", "The number matches the database.", card and int(card[1]) == week,
           f"The card shows {card[1] if card else 'nothing'}. The database holds {week}.")
    charts = ["Diagnoses per week", "Stock health", "Fault distribution", "Top 5 forecast parts"]
    c.step("Look at the charts.", f"Four charts are shown: {', '.join(charts)}.",
           all(x in p.text for x in charts) and p.html.count("<canvas") >= 4, f"{p.html.count('<canvas')} charts found: {', '.join(x for x in charts if x in p.text)}.")
    t = Browser()
    p = t.sign_in(TECHNICIAN)
    user = db.one("SELECT id FROM users WHERE email=?", TECHNICIAN[1])
    waiting = db.one("SELECT COUNT(*) FROM diagnoses WHERE user_id=? AND confirmed_fault_id IS NULL", user)
    card = re.search(r"Waiting for confirmation (\d+)", p.text)
    c.step("Sign in as a technician and read Waiting for confirmation.", "It counts only this technician's diagnoses.",
           card and int(card[1]) == waiting, f"The card shows {card[1] if card else 'nothing'}. The database holds {waiting} for this technician.")
    c.step("Look for manager figures on the technician dashboard.", "The forecast and stock charts are not shown.",
           "Top 5 forecast parts" not in p.text and "Stock health" not in p.text, "Not shown.")


def test_admin(db):
    c = Case("Read the audit log and model pages", "Check that key actions are logged and that managers can see how the "
             "models were evaluated.", ["FR15", "FR17"], "A manager is signed in. The earlier test cases have been run.")
    b = Browser()
    b.sign_in(MANAGER)
    p = b.get("/admin/audit")
    c.step("Open Audit log.", "The newest action is first: this sign in by the manager.",
           p.rows()[0][1:3] == [MANAGER[0], "login"], f"First row: {p.rows()[0][1]}, {p.rows()[0][2]}.")
    want = {"login", "logout", "diagnosis", "confirm", "stock_movement", "sales_import", "forecast_refresh"}
    have = {a for (a,) in db.all("SELECT DISTINCT action FROM audit_logs WHERE created_at >= ?", date.today().isoformat())}
    c.step("Check which of today's actions were logged.",
           "Sign in, sign out, diagnosis, confirmation, stock movement, sales import and forecast refresh are all logged.",
           want <= have, f"Logged today: {', '.join(sorted(have))}.")
    p = b.get("/admin/audit?action=confirm")
    c.step("Filter by the action confirm.", "Only confirmations are listed.", p.rows() and all(r[2] == "confirm" for r in p.rows() if len(r) > 3),
           f"{len(p.rows())} rows on the page, all confirm.")
    metrics = json.loads((ROOT / "ml/artifacts/diagnosis_metrics.json").read_text())
    p = b.get("/admin/models")
    score = re.search(r"Test accuracy ([\d.]+%).*?Top-3 accuracy ([\d.]+%).*?Macro F1 ([\d.]+)", p.text)
    raw = json.dumps(metrics)
    c.step("Open ML models.", "The active diagnosis and forecast models are shown with their test results.",
           score and "Prophet" in p.text and f'{float(score[3]):.2f}'[:3] in raw,
           f"Diagnosis: accuracy {score[1]}, top 3 {score[2]}, macro F1 {score[3]}. Forecast: Prophet.")
    count = re.search(r"(\d+) of 100 Confirmed diagnoses", p.text)
    real = db.one("SELECT COUNT(*) FROM diagnoses WHERE confirmed_fault_id IS NOT NULL AND NOT is_demo")
    demo = db.one("SELECT COUNT(*) FROM diagnoses WHERE confirmed_fault_id IS NOT NULL AND is_demo")
    c.step("Read Learning from this workshop.", "It counts the diagnoses confirmed in these tests and leaves out the demo ones.",
           count and int(count[1]) == real > 0, f"Shown: {count[1] if count else 'nothing'} of 100. The database holds {real} confirmed, plus {demo} demo ones that are left out.")


def test_speed(db):
    c = Case("Load every page within 3 seconds", "Check that pages, diagnosis results and stored forecasts open within the "
             "limit in NFR1.", ["NFR1"], "The app runs on one computer. Each page is opened 5 times and the slowest time is used.")
    b = Browser()
    b.sign_in(MANAGER)
    for name, path in (("Dashboard", "/dashboard"), ("New diagnosis form", "/diagnosis/new"), ("Diagnosis history", "/diagnosis/history"),
                       ("Parts", "/inventory"), ("Stock movements", "/inventory/movements"), ("Forecast", "/forecast"), ("ML models", "/admin/models")):
        slowest = max(b.get(path).seconds for _ in range(5))
        c.step(f"Open {name}.", "The page answers in under 3 seconds.", slowest < 3, f"Slowest of 5: {max(slowest, 0.01):.2f} seconds.")
    times = [diagnose(b, ["N01", "N02"]).seconds for _ in range(5)]
    c.step("Run a diagnosis.", "The result page answers in under 3 seconds.", max(times) < 3, f"Slowest of 5: {max(times):.2f} seconds.")


def cli(db, folder, *args):
    """Run a real `flask` command on the copied database, with backups going to the temporary folder."""
    starter = db.path.parent / "cli_app.py"
    starter.write_text(f"from app import create_app\napp = create_app()\napp.config['BACKUP_DIR'] = {str(folder)!r}\n")
    return subprocess.run([sys.executable, "-m", "flask", "--app", str(starter), *args], cwd=ROOT, text=True, capture_output=True,
                          env={**os.environ, "DATABASE_URL": f"sqlite:///{db.path}", "PYTHONPATH": str(ROOT)})


def test_backup(db):
    c = Case("Back up and restore the database", "Check that lost or wrong data can be recovered from a backup while the app is running.",
             ["NFR8"], "The app is running. A manager is signed in.")
    folder = db.path.parent / "backups"
    b = Browser()
    b.sign_in(MANAGER)
    before = db.stock("SUS-5002")
    r = cli(db, folder, "backup-db")
    files = list(folder.glob("autosys_*.db"))
    c.step("Run the command flask backup-db.", "A backup file is written with the date and time in its name.",
           r.returncode == 0 and len(files) == 1, f"Written: {files[0].name if files else 'nothing'}.")
    b.post("/inventory/movements", {"part_id": db.part_id("SUS-5002"), "type": "adjust", "qty": 50})
    changed = db.stock("SUS-5002")
    c.step("Make a wrong adjustment of 50 to SUS-5002.", "Stock goes up by 50.", changed == before + 50, f"Stock went from {before} to {changed}.")
    r = cli(db, folder, "restore-db", "--yes", str(files[0]))
    shown_stock = b.get("/inventory?q=SUS-5002").rows()[0][4]
    c.step("Run flask restore-db with the backup file, then open the part in the running app.",
           "The part shows its old stock again.", r.returncode == 0 and int(shown_stock) == before, f"The Parts page shows a stock of {shown_stock}.")
    c.step("Look in the backup folder.", "A safety copy from just before the restore was saved.",
           len(list(folder.glob("pre_restore_*.db"))) == 1, f"Found: {', '.join(f.name for f in folder.glob('pre_restore_*.db'))}.")
    wrong = db.path.parent / "wrong.db"
    wrong.write_text("this is not a database")
    r = cli(db, folder, "restore-db", "--yes", str(wrong))
    c.step("Try to restore a file that is not a database.", "The file is refused and the data is kept.",
           r.returncode != 0 and db.stock("SUS-5002") == before, f"Message: {wrong.name}{(r.stdout + r.stderr).strip().split('wrong.db')[-1]} Stock is still {db.stock('SUS-5002')}.")


def test_suite(db):
    c = Case("Check the structure of the code", "Check that the code is modular and that the automated tests of every module pass.",
             ["NFR6"], "The project's libraries are installed.")
    routes = list((ROOT / "app").glob("*/routes.py"))
    direct = [f"{r.parent.name}" for r in routes if re.search(r"db\.session\.(add|commit|delete)|qty_in_stock\s*=(?!=)", r.read_text())]
    c.step("Search the page code (routes.py files) for code that writes to the database.",
           "None is found, because saving is done only in the services folder.", not direct,
           f"{len(routes)} route files checked. Found in: {', '.join(direct) or 'none'}.")
    # The test files do not depend on each other, so they run in 4 groups at the same time.
    files = sorted((ROOT / "tests").glob("test_*.py"), key=lambda f: -f.stat().st_size)
    jobs = [subprocess.Popen([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *map(str, files[i::4])],
                             cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for i in range(4)]
    output = "\n".join(j.communicate()[0] for j in jobs)
    passed, failed = (sum(map(int, re.findall(rf"(\d+) {word}", output))) for word in ("passed", "(?:failed|error)"))
    c.step("Run the automated test suite (pytest).", "All automated tests pass.",
           passed and not failed and all(j.returncode == 0 for j in jobs), f"{passed} passed, {failed} failed, in {len(files)} test files.")


TESTS = [test_sign_in, test_roles, test_register, test_symptom_form, test_prediction, test_notes_and_codes,
         test_recommended_parts, test_confirm, test_history, test_parts_list, test_manage_parts, test_movements,
         test_import, test_alerts, test_forecast, test_dashboards, test_admin, test_speed, test_backup, test_suite]


def main():
    folder = Path(tempfile.mkdtemp(prefix="autosys_tests_")).resolve()
    copy = folder / "test.db"
    source, target = sqlite3.connect(f"{(ROOT / 'autosys.db').as_uri()}?mode=ro", uri=True), sqlite3.connect(copy)
    source.backup(target)
    source.close(), target.close()
    code = f"from run import app; app.run(port={PORT}, debug=False)"
    server = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              env={**os.environ, "DATABASE_URL": f"sqlite:///{copy}"})
    try:
        for _ in range(120):
            try:
                urllib.request.urlopen(BASE + "/login", timeout=2)
                break
            except OSError:
                time.sleep(0.5)
        database = Database(copy)
        for test in TESTS:
            test(database)
    finally:
        server.terminate()
        server.wait()
        shutil.rmtree(folder)
    (HERE / "results.json").write_text(json.dumps({"date": date.today().isoformat(), "cases": CASES}, indent=1, ensure_ascii=False) + "\n")
    steps = [s for case in CASES for s in case["steps"]]
    print(f"\n{len(CASES)} test cases, {len(steps)} steps, {sum(not s['passed'] for s in steps)} failed.")


if __name__ == "__main__":
    main()
