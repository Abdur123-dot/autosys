# UI fixes (for the UI pass)

Small wording and layout issues found during testing, to fix together in the UI pass.

- [x] `/forecast`, "This month so far" line: a quantity of 1 reads "1 units"; it should say
      "1 unit" (`app/templates/forecast/index.html`, both the chart and the no-forecast notice).
      Fixed December 2026 (also the landing forecast panel); test in tests/test_forecast_job.py.
