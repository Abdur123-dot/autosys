# Viva notes: Sprint F — Linking the modules, dashboards and admin pages

These notes explain Sprint F so you can defend it in a viva: what each file
does, how a confirmed diagnosis travels into stock and the forecast, why each
design decision was made, what the work cannot do, and the questions an
examiner is most likely to ask. Sprint F had two parts:

- **F1** closed the loop between the two modules: confirming a diagnosis
  takes the used parts out of stock, and that usage reaches the forecast.
  It also made database restores safe while the app is running.
- **F2** added the pages that show the system as a whole: the dashboard,
  CSV exports, the ML models page and the audit log.

Numbers come from the development database after `python seed.py`, the
browser checks done during the sprint (November 2026), and the metrics files
in `ml/artifacts/`. Sprint F added 40 tests in five files; the full suite is
193 tests, all passing.

---

## 1. Sprint F in one paragraph

Before Sprint F the diagnosis module and the inventory/forecast module were
two separate programs that happened to share a database. Now, after a
diagnosis, the technician sees the parts the predicted fault usually needs,
with live stock badges, picks the fault they actually found, ticks the parts
they used and confirms. In **one database transaction** the diagnosis is
marked confirmed and one `usage` stock movement is recorded per part; if any
part is short, **nothing** is saved. A diagnosis can be confirmed once only.
Usage is demand, so it shows on `/forecast` straight away as "this month so
far" and enters the model at the first refresh after the month ends. The
confirmed diagnoses can be exported as training data for a future model. F2
then made the results visible: a dashboard for managers (and a smaller one
for technicians), CSV exports that match the on-screen filters, a page that
shows how each ML model was chosen (including the confusion matrix), and a
searchable audit log.

---

## 2. What each file does

| File | Role |
|---|---|
| `app/services/confirmation_service.py` | **New.** `recommended_parts()` (a fault's parts with stock status), `parts_used()` (a diagnosis's usage movements), and `confirm_diagnosis()`, the all-or-nothing confirmation. |
| `app/services/stock_service.py` | `record_movement()` gained `commit=False`, so a caller can group several movements into its own transaction. `search_movements()` now wraps `movements_query()`, which the export reuses. |
| `app/services/forecast_job.py` | `month_to_date()`: this month's demand so far, shown on `/forecast` but never given to the model. `chart_data()` adds it as a separate point. |
| `app/services/diagnosis_service.py` | `diagnoses_query()` (shared by history and its export) and `write_confirmed_csv()` for `flask export-confirmed`. |
| `app/services/dashboard_service.py` | **New.** Every dashboard figure: cards, the three chart series, the urgent low-stock table and the technician summary. Read-only. |
| `app/services/export_service.py` | **New.** Builds the three CSV downloads from the pages' own queries; `safe_cell()` neutralises spreadsheet formulas. |
| `app/services/model_registry.py` | `all_models()`, `metrics_report()` and `report_plots()` read the registry, the metrics JSON and the saved plots for `/admin/models`. |
| `app/services/audit.py` | `search_logs()`, `action_names()` and `details_of()` for `/admin/audit`. |
| `app/services/inventory_service.py` | `parts_query()` split out of `search_parts()` so the export uses the same filters. |
| `app/diagnosis/routes.py`, `forms.py` | `/diagnosis/<id>` shows recommended parts and the confirm form; `POST /diagnosis/<id>/confirm`; `/diagnosis/history/export.csv`. `ConfirmForm` and `parts_from_form()` read the ticked parts. |
| `app/inventory/routes.py` | `/inventory/export.csv` and `/inventory/movements/export.csv`. |
| `app/dashboard/routes.py` | Chooses the manager or technician dashboard. |
| `app/admin/routes.py` | `/admin/models`, `/admin/reports/<file>` (plots, PNG only) and `/admin/audit`. All manager-only. |
| `app/cli.py` | `flask export-confirmed`; `restore-db` now copies with SQLite's backup API (see 4.6). |
| `config.py` | `ML_ARTIFACTS_DIR` and `REPORTS_DIR`, where the admin page reads results from. |
| Templates | `diagnosis/detail.html` (parts, confirm form, Confirmed card), `diagnosis/history.html` (confirmed column, highlight), `forecast/index.html` (orange month-to-date point), `dashboard/index.html`, `dashboard/technician.html`, `dashboard/_widgets.html`, `admin/models.html`, `admin/audit.html`. |
| Tests | `test_confirmation.py` (8), `test_backup_restore.py` (3), `test_dashboard.py` (12), `test_exports.py` (9), `test_admin.py` (8). |

---

## 3. How a confirmation flows into stock and the forecast

Example: diagnosis #1 predicted Brakes. The technician confirms Brakes and
ticks Front Brake Pad Set (BRK-2001) × 1 and Front Brake Disc (BRK-2003) × 5.

```
Browser: POST /diagnosis/1/confirm  {fault_id: 2, use_8: on, qty_8: 1, use_10: on, qty_10: 5, csrf_token}
  ▼
routes.confirm()                              app/diagnosis/routes.py
  ├─ @login_required (technicians and managers may confirm)
  ├─ ConfirmForm.validate_on_submit()          -> fault chosen, CSRF ok
  ├─ parts_from_form()                         -> {8: 1, 10: 5}; non-numbers rejected
  ▼
confirmation_service.confirm_diagnosis(1, user, 2, {8: 1, 10: 5})
  ├─ checks: fault exists; each qty 1..100
  ├─ UPDATE diagnoses SET confirmed_fault_id = 2
  │      WHERE id = 1 AND confirmed_fault_id IS NULL      rowcount 0 -> "already confirmed"
  ├─ record_movement(8,  "usage", 1, diagnosis_id=1, commit=False)
  │      UPDATE parts ... WHERE qty_in_stock - 1 >= 0     (Sprint D's guard) + movement + audit row
  ├─ record_movement(10, "usage", 5, diagnosis_id=1, commit=False)
  ├─ INSERT audit_logs ("confirm", diagnosis 1, predicted/confirmed/parts)
  ├─ COMMIT      -- any error: ROLLBACK, so the diagnosis stays unconfirmed and no stock moves
  ▼
Redirect -> "Fault confirmed and 2 part(s) taken out of stock."
  ▼
Later, with no extra step:
  /inventory, navbar, dashboard   BRK-2003 9 -> 4 = its reorder point -> "Low"; badge 6 -> 8
  /forecast?part_id=BRK-2003      orange point "This month so far: 5 units" (not in the model)
  first refresh after the month   part_demand() now includes November -> the model sees the 5
```

Three things to point out:

1. **The transaction spans two tables and several rows.** That is why
   `record_movement` needed `commit=False`: by default it commits by itself,
   which would save the first part before the second was checked.
2. **The confirm-once check is in the UPDATE itself** (`WHERE
   confirmed_fault_id IS NULL`), the same idea as Sprint D's negative-stock
   guard. Two people pressing Confirm at the same moment cannot both succeed
   and both take parts out of stock.
3. **The modules stay loosely coupled.** The confirmation only writes
   ordinary `usage` movements. The forecast job already counted usage as
   demand (Sprint E), so the forecasting code needed no change to pick it up.

---

## 4. Why each choice was made

### 4.1 One transaction, rolled back on any shortage

A repair either happened with those parts or it did not. If the brake pads
were taken out of stock but the disc failed, the stock figure would be wrong
and the diagnosis would still say "not confirmed", so the technician would
confirm again and take the pads a second time. Rolling everything back and
naming the part ("Nothing was saved. Not enough stock: BRK-2001 (Front Brake
Pad Set) has 2 in stock, so 3 cannot be taken out.") leaves a clean state to
retry from. The form keeps the ticks and quantities so nothing has to be
re-typed. `test_insufficient_stock_rolls_back_everything` processes a good
part *first* and a short part second, and checks that the good part's stock,
movement and audit rows were all undone.

### 4.2 Confirm once only

Confirming is what takes stock out. Allowing a second confirmation would
either take the parts twice or need an "undo the old usage" step, which is a
bigger feature (see limitation 3). Refusing is safe and easy to explain.

### 4.3 Recommended parts, but the technician decides

The parts list comes from `fault_parts` (typical parts per fault). The
technician can switch between the top 3 faults, or pick any fault in "Actual
fault", and the list follows. Parts start **unticked** with the typical
quantity filled in: stock should only change because a person said so. The
page keeps the required notice, "Decision support only. The technician
confirms the final fault."

### 4.4 This month is shown, not forecast

The forecast model is trained on **complete** months only (Sprint E, 4.3). A
month that is two days old looks like a collapse in demand, and feeding it in
would drag the forecast down. But a manager who has just used 5 discs expects
to see them. The answer is a separate, clearly labelled orange point, "This
month so far, not yet used in the forecast", drawn without a line. The
integration test proves both halves: the point includes the usage today, and
a refresh dated in the next month has it in the demand series.

### 4.5 Exporting confirmed diagnoses

`flask export-confirmed` writes one row per confirmed diagnosis in the same
layout as the training data (`ml/data/processed/diagnosis.csv`): vehicle
columns, one 0/1 column per symptom, and the confirmed fault as the label.
The training set came from US complaint text, so workshop-confirmed cases are
the most valuable data for a future model. Nothing retrains automatically
(models are trained offline, a project rule); the file is the input to
`ml/train_diagnosis.py` later. It holds vehicle details only.

### 4.6 Restore through SQLite's backup API

`restore-db` used to copy the backup file over the live database file. During
testing, the running app kept showing the **old** data until it was
restarted: it had the database open and did not notice the file being
swapped underneath it. Both commands now use `sqlite3.Connection.backup`,
which copies **through SQLite** with its normal locks, so connections that
are already open see the restored data at once. The backup file is opened
read-only so a restore cannot change it. The confirmation prompt and the
automatic `pre_restore_*.db` safety copy stayed.
`test_restore_is_seen_by_a_connection_that_is_already_open` holds two
connections open across a restore and reads the restored value through both.

### 4.7 The dashboard: few figures, each with a reason

| Figure | Why a manager needs it |
|---|---|
| Parts in catalogue | Scale of the stock being managed. |
| Low-stock parts | The number that needs action today (same rule as the navbar badge). |
| Diagnoses this week | Workload. The week starts Monday 00:00 UTC. |
| Prediction agreement | How often the confirmed fault matched the model's top prediction. See Q3 for what it does and does not mean. |
| Fault distribution | Which faults come in most. Uses the confirmed fault where there is one, else the prediction (stated on the page). |
| Diagnoses per week | The trend over 8 weeks, empty weeks shown as 0 so gaps are visible. |
| Top 5 forecast parts | Where next quarter's demand is, read from the stored forecasts (pages never forecast, a project rule). |
| Urgent low-stock table | Furthest below the reorder point first, with the suggested order from Sprint E's (s, S) policy. |

Technicians get their own view: their diagnoses this week, those still
waiting for confirmation, and their recent diagnoses. They do not see
forecasts or other technicians' work, matching the user roles. Every
chart and table has an **empty state** ("No forecasts yet. Run Refresh
forecasts…") instead of a blank box, because a new installation has no data.

### 4.8 Exports use the page's own query

The risk with exports is that the file and the screen disagree, for example
the page filters "low" stock but the file has every part. Each search
function was split into a query builder (`parts_query`, `movements_query`,
`diagnoses_query`) and a pagination wrapper. The page paginates the query;
the export runs the **same** query without pagination, so the file holds
every matching row, not just page 1. Text cells starting with `=`, `+`, `-`
or `@` get a leading apostrophe, because Excel would otherwise run a note
such as `=HYPERLINK(...)` as a formula ("CSV injection"). Numbers are left
alone, so a usage of −2 is still a number. Movements are manager-only, like
the page; parts and history are open to technicians, like their pages.

### 4.9 The ML models page reads results, it never trains

Training takes minutes and needs the raw datasets, so it stays offline in
`ml/`. The scripts already saved their results (`*_metrics.json`) and plots
(`reports/`). `/admin/models` reads them and shows the registry, the headline
scores, the per-fault table, the models that were compared, the confusion
matrix and the forecast-vs-actual plots. If the files are missing, the page
names the script to run. The plots are served by a manager-only route that
accepts **PNG files inside `reports/` only**; `send_from_directory` refuses
paths such as `../config.py`, and a test checks that.

### 4.10 The audit log page

Audit rows were written from Sprint A but there was no way to read them.
`/admin/audit` lists them newest first, 25 per page, filterable by action,
user and date range; the filters survive paging. "No user" is its own choice
because the seed, CLI commands and failed logins have no user. Diagnosis
entries link to the diagnosis. The page is read-only: there is no route that
edits or deletes audit rows.

---

## 5. Results to quote

- 40 Sprint F tests; full suite 193 tests, all passing.
- Integration test: diagnose → confirm with parts → stock drops → usage rows
  linked to the diagnosis → month-to-date point includes them → a refresh
  dated next month has them in the demand series.
- Browser check (F1): confirming BRK-2001 × 1 and BRK-2003 × 5 took BRK-2003
  from 9 to 4 (Low), the low-stock badge from 6 to 8, and put "5 units" on the
  forecast page. Asking for 3 pads with 2 in stock saved nothing; a second
  confirm was refused. The stock-equals-ledger check passed on all 41 parts.
- Browser check (F2): with 3 diagnoses (2 confirmed, 1 of them changed) the
  dashboard showed 3 this week and **50%** agreement; all three charts drew
  with no console errors. Exports returned 41 parts, 1,009 movements and the
  filtered diagnoses. A restore while the server ran showed on the next page
  load, with no restart.
- Model results now visible in the app: diagnosis test accuracy 63.4%,
  **top-3 accuracy 85.5%**, macro F1 0.577 (model retrained on the December
  2026 NHTSA file; November: 59.4% and 84.1%); forecast median MASE 0.500 with
  93.1% coverage of the 95% interval.

---

## 6. Limitations (say these before the examiner does)

1. **Agreement rate is not accuracy.** The technician sees the prediction
   before confirming, so they may be nudged towards it, and only confirmed
   diagnoses count. With few confirmations the percentage jumps around. The
   proper measure of the model is the offline test set (Q3).
2. **Times are UTC.** Oman is UTC+4. A repair confirmed on the 1st before
   04:00 local time is stored in the previous month, and "this week" starts
   Monday 04:00 local time. Oman's working week also starts on Sunday, so a
   workshop might prefer Sunday weeks.
3. **A confirmation cannot be edited or undone.** A wrong confirmation needs
   a manual stock adjustment by the manager. A proper "reverse confirmation"
   would add back each usage movement and clear the confirmed fault in one
   transaction.
4. **Only the shown fault's parts can be ticked.** The service accepts any
   part, but the page lists the `fault_parts` of the selected fault. A repair
   that needed an unlisted part has to record it separately.
5. **Fault distribution mixes confirmed and predicted faults.** It is the
   best answer available while many diagnoses are unconfirmed, and the page
   says so, but it is not purely "faults found".
6. **Exports build the whole file in memory.** Fine for a small workshop
   (1,009 movements is about 100 KB); a very large ledger would need a
   streamed download.
7. **The audit log lives in the same database.** It cannot be edited from
   the app, but someone with the database file could change it. A
   tamper-proof log would need a separate append-only store.
8. **Restore replaces everything,** including users. Anyone logged in as a
   user who does not exist in the backup is effectively logged out.

---

## 7. The five questions an examiner is most likely to ask

### Q1. "What happens if the second part is out of stock after the first was already taken?"

Nothing is saved. The confirmation, every usage movement and the audit rows
are in one transaction. `record_movement` normally commits by itself, so I
added `commit=False`, which only flushes; `confirm_diagnosis` commits once at
the end or rolls everything back on any error. The stock check itself is the
Sprint D conditional UPDATE, so it is also safe when two people use the last
item at once. The message names the part, the form keeps what was typed, and
`test_insufficient_stock_rolls_back_everything` checks that the first part's
stock, movement and audit rows were undone.

### Q2. "Usage happens today, but your forecast ignores this month. Isn't that out of date?"

It is a deliberate trade-off. A month in progress always looks low (two days
into November, demand looks like a collapse), so feeding it to the model
would push every forecast down. The model sees complete months only, and the
current month is shown separately on the chart as "This month so far, not yet
used in the forecast", so the manager still sees today's usage. At the first
refresh after the month ends, that month is complete and enters the model.
The integration test proves both: the point includes the usage now, and a
refresh dated next month has it in the series.

### Q3. "Your dashboard says 50% agreement. Is your model only 50% accurate?"

No. Agreement is an operational figure: of the diagnoses a technician
confirmed, how often the confirmed fault was the model's first choice. It is
biased, because the technician saw the prediction first, and with two
confirmations it means very little. The model's accuracy was measured offline
on a held-out test set of 3,822 complaints: 63.4% for the first choice and
85.5% for the right fault being in the top 3, which is why the page shows
three faults, not one. Both are on `/admin/models` with the confusion matrix.
Over time, agreement on many real confirmations would be useful evidence of
how the model does on Omani workshop cases, and `flask export-confirmed`
turns those cases into training data.

### Q4. "Why did you change backup and restore? What was wrong with copying the file?"

I found it during testing. With the app running, I restored a backup by
copying the file, and the app kept showing the old data until I restarted
it. The app holds the database open, and copying a file underneath SQLite
bypasses its locking. Now both commands use `sqlite3.Connection.backup`,
SQLite's own online backup, which takes the proper locks and writes through
SQLite, so open connections see the new data straight away. The test opens
two connections, restores, and reads the restored value through both. I
kept the confirmation prompt and the automatic safety copy, so a restore can
itself be undone.

### Q5. "How do you know an export contains what the user filtered, and is it safe to open?"

The page and its export call the same query function with the same filters;
the page adds pagination, the export does not. So the file has every
matching row, not only the visible 20, and the tests check that (for
example, every exported part has status "low" when the low filter is on, and
the full export has all 41 parts although the page shows 20). For safety,
text cells that start with `=`, `+`, `-` or `@` get a leading apostrophe so a
spreadsheet treats them as text, not a formula. Access follows the pages:
the movements export is manager-only and returns 403 to a technician.
