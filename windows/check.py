"""Check that AutoSys can run on this computer (used by SETUP.bat). Changes no data."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)


def check_app():
    from app import create_app
    from app.models import Diagnosis, Part
    app = create_app()
    with app.app_context():
        print(f"  Database: {Part.query.count()} parts, {Diagnosis.query.count()} diagnoses")
    page = app.test_client().get("/login")
    assert page.status_code == 200, f"the sign-in page answered {page.status_code}"
    print("  Sign-in page: OK")


def check_forecast():
    import pandas as pd
    from app.services.forecaster import ProphetForecaster
    months = pd.date_range("2024-01-01", periods=36, freq="MS")
    result = ProphetForecaster().fit_predict(pd.Series([2.0, 0, 3, 1] * 9, index=months), 3)
    assert len(result["predicted_qty"]) == 3
    print("  Forecast library (Prophet): OK")


if __name__ == "__main__":
    check_app()
    try:
        check_forecast()
    except Exception as error:  # the app still works without it
        print(f"  Forecast library (Prophet): NOT WORKING ({type(error).__name__}: {error})")
        print("  The app still runs and shows the saved forecasts. Only 'Refresh forecasts'")
        print("  and UPDATE_DATES.bat will not work.")
