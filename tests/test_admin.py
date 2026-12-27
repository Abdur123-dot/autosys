"""Tests for /admin/models and /admin/audit (manager-only)."""
from datetime import datetime

from app import db
from app.models import User
from app.services.audit import log_action
from app.services.model_registry import register_model


# --- /admin/models -----------------------------------------------------------
def test_models_page_shows_registry_metrics_and_plots(manager_client):
    register_model("diagnosis", "Logistic Regression (uncalibrated)", "v1", {"accuracy": 0.594})
    register_model("forecast", "Prophet", "v1", {"mase_median": 0.4996})
    page = manager_client.get("/admin/models").get_data(as_text=True)
    assert "Model registry" in page and "Active" in page
    assert "accuracy</span> 0.594" in page and "mase_median</span> 0.4996" in page
    # Evaluation results read from ml/artifacts/*_metrics.json and reports/.
    assert "Per-fault results" in page and "Models compared" in page
    assert "Median MASE" in page and "Forecast vs actual" in page
    assert "/admin/reports/diagnosis_model/confusion_matrix.png" in page


def test_report_plot_is_served_as_png(manager_client):
    response = manager_client.get("/admin/reports/diagnosis_model/confusion_matrix.png")
    assert response.status_code == 200 and response.mimetype == "image/png"


def test_report_route_only_serves_png_inside_reports(manager_client):
    assert manager_client.get("/admin/reports/diagnosis_model/model_comparison.csv").status_code == 404
    assert manager_client.get("/admin/reports/../config.py").status_code == 404
    assert manager_client.get("/admin/reports/..%2F..%2Fautosys.png").status_code == 404


def test_models_page_without_evaluation_files(manager_client, app, tmp_path, monkeypatch):
    monkeypatch.setitem(app.config, "ML_ARTIFACTS_DIR", str(tmp_path))
    monkeypatch.setitem(app.config, "REPORTS_DIR", str(tmp_path))
    page = manager_client.get("/admin/models").get_data(as_text=True)
    assert "python ml/train_diagnosis.py" in page and "python ml/evaluate_forecast.py" in page


def test_admin_pages_are_manager_only(tech_client):
    for url in ("/admin/models", "/admin/audit", "/admin/reports/diagnosis_model/confusion_matrix.png"):
        assert tech_client.get(url).status_code == 403


# --- /admin/audit ------------------------------------------------------------
def test_audit_log_lists_newest_first_and_links_diagnoses(manager_client):
    manager = User.query.filter_by(email="manager@autosys.local").one()
    log_action(manager.id, "confirm", "diagnosis", 7, {"confirmed": "Brakes"})
    page = manager_client.get("/admin/audit").get_data(as_text=True)
    assert "Audit log" in page
    assert page.index("confirm") < page.index("login")  # newest first
    assert 'href="/diagnosis/7"' in page and "Brakes" in page


def test_audit_log_filters(manager_client):
    manager = User.query.filter_by(email="manager@autosys.local").one()
    log_action(manager.id, "part_edit", "part", 3, {"name": ["Old", "New"]})
    log_action(None, "forecast_refresh", "forecast", None, {"parts_updated": 30})
    old = log_action(manager.id, "part_edit", "part", 4, {"name": ["A", "B"]})
    old.created_at = datetime(2025, 1, 15, 12)
    db.session.commit()

    def entries(query):
        return manager_client.get("/admin/audit?" + query).get_data(as_text=True)

    page = entries("action=part_edit")
    assert "part #3" in page and "part #4" in page and "forecast_refresh</span>" not in page
    page = entries("user=0")
    assert "forecast_refresh" in page and "part_edit</span>" not in page
    page = entries("action=part_edit&date_from=2025-01-01&date_to=2025-01-31")
    assert "part #4" in page and "part #3" not in page
    assert "No audit entries match" in entries("action=part_delete")


def test_audit_log_pagination_keeps_filters(manager_client):
    for i in range(30):
        log_action(None, "stock_movement", "part", i, {"qty": -1}, commit=False)
    db.session.commit()
    page1 = manager_client.get("/admin/audit?action=stock_movement").get_data(as_text=True)
    assert "30 entries" in page1 and "Page 1 of 2" in page1
    assert "action=stock_movement" in page1 and "page=2" in page1
    page2 = manager_client.get("/admin/audit?action=stock_movement&page=2").get_data(as_text=True)
    assert page2.count('font-monospace">stock_movement') == 5
