"""Tests for login, logout, registration and role-based access."""
import pytest

from app.models import AuditLog, User
from tests.conftest import login

MANAGER_ONLY = ["/inventory/movements", "/forecast", "/admin/models", "/register"]
ALL_ROLES = [
    "/dashboard", "/diagnosis/new", "/diagnosis/history",
    "/inventory", "/inventory/alerts",
]


def test_login_success_redirects_to_dashboard_and_is_audited(client, seeded):
    response = login(client, "manager@autosys.local", "Manager@123")
    assert response.request.path == "/dashboard"
    assert b"Welcome back" in response.data
    assert AuditLog.query.filter_by(action="login").count() == 1


def test_login_wrong_password_is_rejected(client, seeded):
    response = login(client, "manager@autosys.local", "wrong")
    assert b"Incorrect email or password" in response.data
    assert AuditLog.query.filter_by(action="login_failed").count() == 1


def test_logout_is_audited(manager_client):
    response = manager_client.post("/logout", follow_redirects=True)
    assert response.request.path == "/login"
    assert AuditLog.query.filter_by(action="logout").count() == 1


@pytest.mark.parametrize("path", ALL_ROLES + MANAGER_ONLY)
def test_pages_require_login(client, seeded, path):
    response = client.get(path)
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


@pytest.mark.parametrize("path", ALL_ROLES)
def test_technician_can_open_shared_pages(tech_client, path):
    assert tech_client.get(path).status_code == 200


@pytest.mark.parametrize("path", MANAGER_ONLY)
def test_technician_gets_403_on_manager_pages(tech_client, path):
    response = tech_client.get(path)
    assert response.status_code == 403
    assert b"Access denied" in response.data


@pytest.mark.parametrize("path", ALL_ROLES + MANAGER_ONLY)
def test_manager_can_open_every_page(manager_client, path):
    assert manager_client.get(path).status_code == 200


def test_unknown_page_shows_friendly_404(manager_client):
    response = manager_client.get("/no-such-page")
    assert response.status_code == 404
    assert b"Page not found" in response.data


def test_manager_registers_technician(manager_client):
    response = manager_client.post("/register", data={
        "name": "New Tech", "email": "New.Tech@autosys.local",
        "password": "Garage2024", "confirm": "Garage2024",
    }, follow_redirects=True)
    assert b"Technician account created" in response.data
    user = User.query.filter_by(email="new.tech@autosys.local").one()
    assert user.role == "technician"
    assert AuditLog.query.filter_by(action="user_create", entity_id=user.id).count() == 1


@pytest.mark.parametrize("password", ["short1", "lettersonly", "12345678"])
def test_register_rejects_weak_passwords(manager_client, password):
    response = manager_client.post("/register", data={
        "name": "X", "email": "x@autosys.local", "password": password, "confirm": password,
    })
    assert b"at least 8 characters" in response.data
    assert User.query.filter_by(email="x@autosys.local").first() is None


def test_register_rejects_duplicate_email(manager_client):
    response = manager_client.post("/register", data={
        "name": "X", "email": "tech@autosys.local", "password": "Garage2024", "confirm": "Garage2024",
    })
    assert b"already exists" in response.data
