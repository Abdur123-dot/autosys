"""Shared pytest fixtures.

Each test gets a fresh app using TestingConfig (in-memory SQLite), with
all tables created, so tests never touch the development database.
"""
import pytest

from app import create_app, db


@pytest.fixture
def app():
    """A Flask app with an empty in-memory database."""
    app = create_app("testing")
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    """A test client for sending requests to the app."""
    return app.test_client()


@pytest.fixture
def seeded(app, tmp_path, monkeypatch):
    """Load the seed data (users, faults, symptoms, parts) into the test DB.

    The symptom vocab JSON is written to a temporary folder so the real
    ml/artifacts/symptom_vocab.json is not touched.
    """
    import seed

    monkeypatch.setattr(seed, "SYMPTOM_VOCAB_PATH", str(tmp_path / "symptom_vocab.json"))
    seed.seed(with_sales_history=False, with_forecast=False)
    return app


def login(client, email, password):
    """Post the login form and follow the redirect."""
    return client.post(
        "/login", data={"email": email, "password": password}, follow_redirects=True
    )


@pytest.fixture
def manager_client(client, seeded):
    """A test client signed in as the demo manager."""
    login(client, "manager@autosys.local", "Manager@123")
    return client


@pytest.fixture
def tech_client(client, seeded):
    """A test client signed in as the demo technician."""
    login(client, "tech@autosys.local", "Tech@123")
    return client
