"""Tests for the phone layout hooks (the styles are in app.css, below 768px)."""
import re

import pytest


def page(client, url):
    return client.get(url).get_data(as_text=True)


def test_tab_bar_marks_the_current_page(tech_client):
    html = page(tech_client, "/diagnosis/history")
    bar = html[html.index('class="tabbar'):]
    bar = bar[:bar.index("</nav>")]
    assert bar.count("<a ") == 4 and bar.count("aria-current") == 1
    assert re.search(r'/diagnosis/history"\s+aria-current="page"', bar)


def test_no_tab_bar_when_signed_out_or_on_the_form(client, seeded, app):
    assert 'class="tabbar' not in page(client, "/login")
    client.post("/login", data={"email": "tech@autosys.local", "password": "Tech@123"})
    html = page(client, "/diagnosis/new")
    assert 'class="tabbar' not in html and "submit-bar" in html


@pytest.mark.parametrize("url", ["/inventory", "/inventory/alerts"])
def test_every_cell_has_a_phone_label(manager_client, url):
    """On phones the column headings are hidden, so each cell must name itself."""
    html = page(manager_client, url)
    table = html[html.index("table-stack"):html.index("</table>")]
    cells = re.findall(r"<td[^>]*>", table)
    assert cells and all("data-label" in c or "stack-" in c for c in cells)
