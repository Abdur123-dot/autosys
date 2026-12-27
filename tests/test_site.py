"""Tests for the public site: landing page, privacy, terms and the demo sign-in panel.

Besides "does it render", these check the landing-page rules that are easy to
break by editing copy: real figures only, one primary action, the required
diagnosis notice, no hyphens or exclamation marks in visible text, and no
banned filler words.
"""
import html
import json
import os
import re

import pytest

from app.services import landing_service

ARTIFACTS = os.path.join(os.path.dirname(__file__), "..", "ml", "artifacts")
MODEL_PATH = os.path.join(ARTIFACTS, "diagnosis_model.joblib")
needs_model = pytest.mark.skipif(not os.path.exists(MODEL_PATH), reason="needs the trained model")

BANNED = ["revolutionize", "supercharge", "cutting edge", "effortless", "transform your workflow",
          "take it to the next level", "harness the power", "world class"]
PART_NUMBER = re.compile(r"\b[A-Z]{3}-\d{4}\b")


def visible_text(page):
    """The text a visitor reads: no tags, scripts, styles or attribute values."""
    body = page[page.index("<body"):]
    body = re.sub(r"<(script|style)\b.*?</\1>", " ", body, flags=re.S)
    return html.unescape(re.sub(r"<[^>]+>", " ", body))


@pytest.fixture
def landing(client, seeded):
    return client.get("/").get_data(as_text=True)


# --- routing -----------------------------------------------------------------
def test_landing_is_public_and_signed_in_users_go_to_the_dashboard(client, seeded):
    assert client.get("/").status_code == 200
    client.post("/login", data={"email": "tech@autosys.local", "password": "Tech@123"})
    response = client.get("/")
    assert response.status_code == 302 and response.headers["Location"].endswith("/dashboard")


def test_privacy_and_terms_pages(client, seeded):
    privacy = client.get("/privacy").get_data(as_text=True)
    assert "Customer names, phone numbers, addresses or plate numbers" in privacy
    terms = client.get("/terms").get_data(as_text=True)
    assert "Decision support only" in terms


# --- content and figures -----------------------------------------------------
def test_proof_figures_come_from_the_evaluation_files(seeded):
    with open(os.path.join(ARTIFACTS, "diagnosis_metrics.json")) as f:
        diagnosis = json.load(f)
    with open(os.path.join(ARTIFACTS, "forecast_metrics.json")) as f:
        forecast = json.load(f)
    figures = landing_service.proof_figures()
    assert figures["top3_accuracy"] == round(diagnosis["registry_metrics"]["top3_accuracy"] * 100, 1)
    assert figures["test_complaints"] == diagnosis["test_rows"]
    assert figures["complaints"] == diagnosis["train_rows"] + diagnosis["test_rows"]
    rows = {r["Model"]: r for r in forecast["summary"]}
    naive, best = rows["Naive"]["MASE_median"], rows[forecast["best_model"]]["MASE_median"]
    assert figures["forecast_error_cut"] == round((naive - best) / naive * 100, 1)
    assert figures["coverage"] == round(forecast["registry_metrics"]["coverage_95"] * 100, 1)


def test_landing_shows_the_real_figures(landing):
    figures = landing_service.proof_figures()
    text = visible_text(landing)
    assert f"{figures['top3_accuracy']}%" in text
    assert f"{figures['forecast_error_cut']}%" in text
    assert str(figures["models"]) in text


@needs_model
def test_hero_card_is_a_live_model_result_with_the_required_notice(landing):
    sample = landing_service.sample_diagnosis()
    assert sample is not None
    text = visible_text(landing)
    assert sample["top3"][0]["name"] in text and f"{sample['top3'][0]['percent']}%" in text
    assert "Decision support only. The technician confirms the final fault." in text
    for row in sample["parts"]:
        assert row["part"].part_number in text


def test_landing_without_model_or_results_still_renders(client, seeded, app, tmp_path, monkeypatch):
    monkeypatch.setattr(landing_service, "sample_diagnosis", lambda: None)
    monkeypatch.setitem(app.config, "ML_ARTIFACTS_DIR", str(tmp_path))
    page = client.get("/").get_data(as_text=True)
    assert "Know the fault" in page
    assert "Live model" not in page and 'id="results"' not in page  # no card, no numbers


# --- landing page rules ------------------------------------------------------
def test_one_primary_action_repeated_at_the_end(landing):
    # The same action everywhere: hero, final CTA, nav and mobile menu.
    assert landing.count('href="/login#demo"') == 4
    assert visible_text(landing).count("Try the demo") == 4
    assert landing.count("<h1") == 1


def test_copy_rules_no_hyphens_exclamations_or_filler(landing):
    text = PART_NUMBER.sub("", visible_text(landing))  # part numbers are data, not copy
    assert not re.search(r"[-‐-―]", text), re.findall(r".{20}[-‐-―].{20}", text)
    assert "!" not in text
    lowered = text.lower()
    assert not [word for word in BANNED if word in lowered]


def test_hero_heading_has_two_lines_and_no_periods(landing):
    hero = landing[landing.index('<h1'):landing.index('</h1>')]
    lines = [visible_text("<body>" + l).strip() for l in re.findall(r'<span class="line[^"]*">(.*?)</span>', hero)]
    assert lines == ["Know the fault", "Have the part"]
    assert "." not in visible_text("<body>" + hero)


def test_ship_requirements(landing):
    assert '<meta name="robots" content="noindex, nofollow">' in landing
    assert 'property="og:image"' in landing and "/static/img/og.png" in landing
    assert 'rel="icon"' in landing and "favicon.svg" in landing
    assert 'class="skip-link' in landing and 'href="#main"' in landing and '<main id="main"' in landing
    assert 'href="/privacy"' in landing and 'href="/terms"' in landing
    assert "<nav" in landing and "<footer" in landing


def test_static_files_are_served(client):
    for path in ["/static/css/tokens.css", "/static/css/site.css", "/static/js/site.js",
                 "/static/vendor/manrope/manrope-latin-wght-normal.woff2",
                 "/static/vendor/geist/GeistMono-Variable.woff2", "/static/vendor/phosphor/Phosphor.woff2",
                 "/static/img/favicon.svg", "/static/img/og.png"]:
        assert client.get(path).status_code == 200, path


# --- demo accounts on the sign-in page ---------------------------------------
def test_demo_accounts_hidden_by_default(client, seeded):
    page = client.get("/login").get_data(as_text=True)
    assert 'id="demo"' not in page and "Tech@123" not in page


def test_demo_accounts_shown_when_enabled(client, seeded, app, monkeypatch):
    monkeypatch.setitem(app.config, "SHOW_DEMO_ACCOUNTS", True)
    page = client.get("/login").get_data(as_text=True)
    assert 'id="demo"' in page
    assert "manager@autosys.local" in page and "tech@autosys.local" in page


# --- React + Framer Motion islands (frontend/islands.jsx) ---------------------
def island_props(page, name):
    """The JSON props of one island, as React will receive them."""
    start = page.index(f'data-island="{name}"')
    tag = page.index('class="island-props">', start) + len('class="island-props">')
    return json.loads(html.unescape(page[tag:page.index("</script>", tag)]))


def test_islands_bundle_is_built_and_loaded_as_a_module(client, landing):
    assert '<script type="module" src="/static/dist/islands.js">' in landing
    bundle = client.get("/static/dist/islands.js")
    assert bundle.status_code == 200 and b"data-island" in bundle.data


def test_tagline_island_has_props_and_a_plain_fallback(landing):
    assert island_props(landing, "tagline") == {"lines": ["Diagnose", "Repair", "Restock"]}
    tagline = landing[landing.index(">", landing.index('data-island="tagline"')) + 1:]
    assert visible_text("<body>" + tagline[:tagline.index("</div>")]).split() == ["Diagnose", "Repair", "Restock"]


@needs_model
def test_hero_island_props_match_the_server_card(landing):
    props = island_props(landing, "hero-card")
    sample = landing_service.sample_diagnosis()
    assert props["top3"] == sample["top3"] and props["topName"] == sample["top3"][0]["name"]
    assert [p["number"] for p in props["parts"]] == [r["part"].part_number for r in sample["parts"]]
    assert props["note"] == "Decision support only. The technician confirms the final fault."
    assert {p["status"] for p in props["parts"]} <= {"ok", "low", "out"}


def test_landing_is_short(landing):
    """The second version was cut down on purpose: few words, numbers instead of paragraphs."""
    words = len(visible_text(landing).split())
    assert words < 300, words  # 296 in the third version (Dec 2026), including nav, footer, live card and panels
