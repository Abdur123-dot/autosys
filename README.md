# AutoSys

## Quick start (Windows)

Needs Python 3.11. Choose **Code > Download ZIP** on GitHub and extract it, then open Command Prompt
in the folder that contains `run.py`:

```
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python seed.py
.venv\Scripts\python -m flask seed-demo
.venv\Scripts\python run.py
```

Then open http://127.0.0.1:5001. The sign-in details are in the table under **Database** below.
`seed.py` creates the database and `seed-demo` fills it with example diagnoses. Run them only once.

## About

Flask web app for small auto-repair workshops: ML vehicle fault diagnosis
plus auto-parts demand forecasting and inventory management.
BSc final-year project, Middle East College, Oman. The requirements are in `docs/requirements.md`.

The sign-in page and every technician page are available in English and Arabic (right to left);
use the button in the navbar. Below 768px the pages switch to a phone layout. What changed in
December 2026 and why: `docs/viva_notes_improvements.md`.

The functional and non-functional requirements are in `docs/requirements.md`. The test cases in the
MEC template are in `docs/test_cases/AutoSys_test_cases.docx`. To run them again on a copy of the
database and rebuild the document:

```bash
python docs/test_cases/run_test_cases.py
python docs/test_cases/build_document.py --created-by "Name"
```

## Requirements

- Python 3.11

## Setup

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Database

```bash
flask init-db                 # create any missing tables (keeps data)
python seed.py                # RESET the database, load starter data, refresh forecasts
python seed.py --no-forecast  # same, without the forecast refresh
flask backup-db               # copy the database to backups/autosys_YYYYMMDD_HHMMSS.db
flask restore-db <file>       # restore a backup (asks first; safe while the app runs)
flask seed-demo               # add 8 weeks of demo diagnoses, confirmations and stock use
                              # (fresh database only; real NHTSA symptom sets; backs up first)
flask shift-history           # move the demo sales history to end last month and refresh
                              # forecasts (the dashboard shows a red alert when it falls behind)
```

Development logins created by `seed.py`:

| Role       | Email                 | Password    |
|------------|-----------------------|-------------|
| Manager    | manager@autosys.local | Manager@123 |
| Technician | tech@autosys.local    | Tech@123    |

## Demand forecasting data and evaluation

```bash
python ml/prepare_sales_data.py   # carparts dataset -> 30 parts' sales history (+ reports/sales_eda/)
python ml/evaluate_forecast.py    # rolling-origin comparison, registers the best model (~1-2 min)
```

`prepare_sales_data.py` reads `ml/data/raw/carparts.csv` (not in git; the script prints
how to export it from the R package expsmooth if it is missing). `seed.py` re-imports the
history on every reset. Historical sales are stored with `is_historical = 1` and do not
change stock, so for every part `qty_in_stock` equals the sum of its non-historical movements.

```bash
flask refresh-forecasts           # 3-month forecast per part + new reorder points (~5 s)
```

The refresh uses the active forecast model in `model_registry` on all sale + usage
movements (historical and live, complete months only), skips parts with less than
12 months of data, and recalculates `reorder_point` for the parts it forecasts
(formulas in `app/services/reorder.py`). The same job runs from the **Refresh
forecasts** button on `/forecast` and at the end of `seed.py`.
The current month is never fed to the model; `/forecast` shows its demand so far as a
separate point ("This month so far, not yet used in the forecast").

### Confirming a diagnosis

On `/diagnosis/<id>` the technician sees the parts the fault usually needs (`fault_parts`)
with live stock badges, picks the actual fault, ticks the parts used and confirms. One
transaction sets `confirmed_fault_id` and records a `usage` movement per part; if any part
is short, nothing is saved. A diagnosis can be confirmed once.

```bash
flask export-confirmed            # confirmed diagnoses -> ml/data/raw/confirmed_diagnoses.csv
flask export-confirmed -o -       # same CSV printed to the screen
```

The export has one 0/1 column per symptom and the confirmed fault as `fault`, like
`ml/data/processed/diagnosis.csv`. Demo diagnoses are left out. Once there are 100, the next
`python ml/train_diagnosis.py` learns from them and keeps the result only if it is no worse
(`ml/workshop_data.py`); `/admin/models` shows the count.

### Vehicle catalogue

The new-diagnosis form offers makes and models from `ml/artifacts/vehicle_catalogue.json`
(the 25 makes with the most NHTSA complaints plus the makes common in Oman; models with at
least 20 complaints), plus Gulf-market models that are not sold in the US, from the
hand-written list `ml/data/gulf_models.json` (Hilux, Land Cruiser Prado, Patrol, Sunny,
Pajero, L200, ...) and Gulf-only makes with no US data (MG, Geely, Changan, Haval, Chery,
Jetour, Renault, Peugeot; flagged `"gulf_only": true`). The list is manual: check it against
dealer sites. Vehicles that are still not listed are typed in with **Other…**.

```bash
python ml/build_vehicle_catalogue.py   # rebuild from ml/data/raw/FLAT_CMPL.zip (~3 min)
```

Long dropdowns are searchable with Tom Select 2.3.1 (Apache-2.0), served from
`app/static/vendor/tom-select/`; the forms still work as plain dropdowns without it.

### Public site and animation islands

`/` is the public landing page (signed-in users go to their dashboard), with `/privacy` and
`/terms`. It uses `app/static/css/tokens.css` (colour, spacing, radius and type tokens, light and
dark) and `site.css`. The animated hero card and tagline are React + Framer Motion "islands":

```bash
npm install          # once (Node 20+); only needed to change the animations
npm run build        # frontend/islands.jsx -> app/static/dist/islands.js (committed)
```

Running the app needs Python only: the built bundle is in the repository. In development the
sign-in page lists the demo accounts (`SHOW_DEMO_ACCOUNTS`), which "Try the live demo" links to.

### Dashboard, exports and admin pages

- `/dashboard`: managers see key figures (parts, low stock, diagnoses this week, how often the
  confirmed fault matched the prediction), three charts and two tables; technicians see their own
  diagnoses. Figures come from `app/services/dashboard_service.py`.
- **Export CSV** on the parts list, stock movements and diagnosis history downloads every row
  that matches the current filters (`app/services/export_service.py`).
- `/admin/models`: the model registry plus the saved evaluation results (metrics JSON in
  `ml/artifacts/`, plots in `reports/`). `/admin/audit`: the audit log, filterable by action,
  user and date.

## Run

```bash
python run.py
```

Then open http://127.0.0.1:5001.

Optional environment variables:

- `SECRET_KEY` – secret key for sessions/CSRF (a development fallback is used if unset)
- `DATABASE_URL` – database URL for development (default: `autosys.db` SQLite file in the project root)
- `FLASK_CONFIG` – `development` (default) or `testing`
- `PORT` – port for the dev server (default: 5001)

## Tests

```bash
pytest
```
