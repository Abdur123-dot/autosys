# Viva notes: Sprint D — Inventory module

These notes explain Sprint D so you can defend it in a viva: what each file
does, how a stock change travels from a form to the database, why each design
decision was made, what the module cannot do, and the questions an examiner
is most likely to ask. Numbers refer to the seed data in `seed.py` (41 parts,
5 of them at or below their reorder point) and the tests in
`tests/test_stock.py` (25 tests) and `tests/test_inventory.py` (18 tests).

---

## 1. Sprint D in one paragraph

The inventory module keeps track of the workshop's spare parts. Everyone can
browse the parts list (search, filter by category and status, sort, page
through) and see which parts need reordering. Only managers can add, edit or
delete parts and record stock movements. The core rule is that **stock never
changes on its own**: every change is a row in `stock_movements` (a ledger),
written by one function, `stock_service.record_movement`. That function
refuses any movement that would make stock negative, and it does the check
inside the database so two people working at the same time cannot get around
it. Managers can also import past sales from a CSV file. Those rows become
history for the demand forecast (Sprint E) but do not change today's stock.

---

## 2. What each file does

| File | Role |
|---|---|
| `app/services/stock_service.py` | The **only** code that changes `qty_in_stock`. `signed_delta()` turns a typed quantity into a signed change; `record_movement()` applies it in one transaction with an audit log; `search_movements()` filters the ledger; `import_sales_csv()` validates and imports historical sales. |
| `app/services/inventory_service.py` | Parts logic: `search_parts()` (search, filters, whitelisted sorting, pagination), `part_status()` (OK / Low / Out), `low_stock_parts()` and `low_stock_count()` for alerts and the navbar badge, and `add_part()`, `update_part()` and `delete_part()` with validation and audit logging. |
| `app/inventory/forms.py` | Flask-WTF forms: `PartForm` (unique part number, no negative price, stock, reorder point or lead time), `MovementForm` (sale / restock / adjust, quantity rules) and `ImportForm` (.csv files only). Forms also give CSRF protection. |
| `app/inventory/routes.py` | Thin web layer. Reads the request, calls a service, shows a message, chooses a template. Also injects `low_stock_count` into every page for managers, and turns a too-large upload (HTTP 413) into a friendly message. |
| `app/templates/inventory/index.html` | Parts table with sortable headings, filters, status badges, and Edit/Delete buttons for managers only. |
| `app/templates/inventory/part_form.html` | Add/edit page. Opening stock is shown only when adding; when editing, current stock is displayed but cannot be typed over. |
| `app/templates/inventory/movements.html` | Record-a-movement form, CSV import with the downloadable sample template and the imported/skipped result table, and the filterable movement history. |
| `app/templates/inventory/alerts.html` | Parts at or below their reorder point, furthest below first, with a Restock shortcut for managers. |
| `app/templates/_macros.html` | Added `status_badge()` and `pager()` so every table shows status and page links the same way. |
| `app/templates/base.html` | Red low-stock count badge on the Inventory menu (managers only). |
| `config.py` | `MAX_CONTENT_LENGTH = 6 MB`: Flask refuses very large uploads before reading them. |
| `tests/test_stock.py` | Every movement type, negative-stock rejection (nothing saved), invalid input, and the CSV import cases: valid file, bad rows, unknown part, duplicate, oversized file, bad encoding, Excel BOM. |
| `tests/test_inventory.py` | The pages: search, filter, sort, pagination, technician read-only, add/edit/delete with validation and audit logs, recording a movement, CSV upload, alerts order, navbar badge. |

---

## 3. How a stock change flows from a form to the database

Example: the manager sells 3 front brake pad sets (BRK-2001, 24 in stock).

```
Browser: Stock movements page, form {part_id: 8, type: "sale", qty: 3, note: "walk-in"}
  │  POST /inventory/movements  (with CSRF token)
  ▼
routes.movements()                       app/inventory/routes.py
  ├─ @login_required + @role_required("manager")   -> technicians get 403
  ├─ MovementForm.validate_on_submit()   -> part chosen, qty is a whole number,
  │                                         sale/restock > 0, adjust != 0
  ▼
stock_service.record_movement(8, "sale", 3, note="walk-in", user_id=1)
  ├─ signed_delta("sale", 3) = -3        -> sale/usage subtract
  ├─ UPDATE parts SET qty_in_stock = qty_in_stock + (-3)
  │      WHERE id = 8 AND qty_in_stock + (-3) >= 0
  │      rowcount == 1 ?  yes -> continue ; no -> StockError("Not enough stock ...")
  ├─ INSERT stock_movements (part 8, "sale", qty -3, note "walk-in", date now)
  ├─ INSERT audit_logs ("stock_movement", part 8, {movement_id, type, qty})
  ├─ COMMIT  (all three writes together)  -- on any error: ROLLBACK, nothing saved
  ▼
routes: flash "Recorded sale of 3 × BRK-2001. Stock is now 21." -> redirect (GET)
```

Three things to point out:

1. **Validation happens twice.** The form checks the quantity so the user
   gets a message next to the field; the service checks again, because the
   service may be called from other places (for example the diagnosis
   "confirm and use parts" step) that have no form.
2. **Post/Redirect/Get.** After a successful POST the page redirects, so
   pressing F5 does not record the sale a second time.
3. **One transaction.** The stock change, the ledger row and the audit row
   are committed together or not at all, so the ledger and the stock figure
   cannot disagree after a crash half-way through.

---

## 4. Why each design choice was made

### 4.1 `record_movement` as the single entry point

If several pages each did `part.qty_in_stock -= qty`, every one of them would
have to remember to write the ledger row, check for negative stock and write
the audit log. One forgotten place would make the ledger wrong. With a single
function there is exactly one place to read, test and fix. The rule is in
the project coding rules and in the `Part` model's docstring. Even adding a part follows
it: the part is created at 0 and its opening stock goes through
`record_movement`.

### 4.2 The conditional UPDATE against negative stock

The simple approach is: read the stock in Python, check `stock - 3 >= 0`,
then write the new value. That has a **race condition**: if two managers sell
the last 3 items at the same moment, both read 3, both pass the check, and
both write 0, so 6 items were sold out of 3. Our version puts the check
inside the SQL statement:

```sql
UPDATE parts SET qty_in_stock = qty_in_stock - 3
WHERE id = 8 AND qty_in_stock - 3 >= 0
```

The database runs one UPDATE on a row at a time, so the second request finds
the condition false, changes 0 rows, and we raise `StockError`. "Rows
changed" (`rowcount`) tells us whether the movement was allowed. This works
the same on SQLite and MySQL, so the planned database switch does not affect
it.

### 4.3 Signed quantities

`stock_movements.qty` is stored with a sign: **negative for stock going out**
(sale, usage), **positive for stock coming in** (restock); an adjustment can
be either. The user always types a positive number for sale/usage/restock,
and `signed_delta()` applies the sign. Reasons:

- The ledger can be added up directly: the sum of a part's movements is
  the change in its stock (see 4.4 and the limitation in 6).
- An adjustment needs a direction anyway (+2 found, -2 damaged), so one
  signed column handles every type the same way.

**Consequence for Sprint E:** demand is stock going *out*, so the forecast
must use **demand = −(sum of sale and usage quantities)** per period. Summing
the raw `qty` would give negative demand and every forecast would come out
negative.

### 4.4 Opening stock as an adjustment

A new part with 12 items on the shelf needs those 12 to appear somewhere in
the ledger. Recording them as an `adjust` movement with the note "Opening
stock" means:

- `add_part()` does not break the "only `record_movement` changes stock" rule;
- the ledger explains where every item came from;
- `seed.py` does the same for its 41 parts (an "Opening stock" adjust row
  each), so seeded and hand-added parts behave the same.

It is an *adjust* and not a *restock* because no delivery happened: it is a
stock count taken when the system started, and treating it as a restock
would distort any later analysis of supplier deliveries.

### 4.5 CSV import: history only, with duplicate skipping

Sales history from before AutoSys existed is needed to train and test the
forecast. Those sales happened **before** today's stock count, which already
reflects them, so subtracting them again would double-count. That is why
imported rows are saved as `sale` movements dated on their real day **without
changing `qty_in_stock`**, and why the import writes rows directly instead of
calling `record_movement`.

Each row is checked separately and a bad row is skipped with a reason
(unknown part number, date not YYYY-MM-DD, date in the future, quantity not a
positive whole number, missing value). Good rows are still imported, so one
typo does not throw away a file of 5,000 rows, and the manager sees the line
number of every skipped row.

A row with the **same part, date and quantity** as a sale already in the
ledger is skipped as a duplicate. The most likely mistake is uploading the
same file twice. Without this check, all the history would be doubled and
the forecast would predict twice the real demand, with nothing on screen to
show it. The test `test_importing_same_file_twice_adds_nothing_new` proves it.

### 4.6 Upload limits

There are two layers:

1. `MAX_CONTENT_LENGTH = 6 MB` in `config.py`: Flask rejects anything larger
   before reading it into memory (HTTP 413), so nobody can exhaust the
   server's memory with a huge upload. The blueprint's 413 handler turns this
   into a normal message.
2. `MAX_CSV_BYTES = 5 MB` in `stock_service.import_sales_csv()`: the actual
   business rule, checked on the file itself and tested directly
   (`test_oversized_file_is_rejected`).

The limit at the door is a little higher than the rule so a file just over
5 MB still reaches the service and gets the exact message. 5 MB is about
150,000 rows of `part_number,date,qty`, many years of sales for a small
workshop. The import also only accepts `.csv`, decodes it as UTF-8 (with
`utf-8-sig`, so files saved from Excel work) and requires the three columns.

### 4.7 Read-only technician access

Technicians need to see whether a part is in stock while they diagnose a car,
so they can open the parts list and alerts. Changing prices, deleting parts
or recording sales is the manager's responsibility (separation of duties;
see the user roles). This is enforced **on the server**: every changing route
has `@role_required("manager")`, which returns 403. Hiding the buttons in the
templates is only for convenience: a technician who types the URL or sends a
POST by hand still gets 403 (`test_technician_is_read_only`).

### 4.8 Smaller choices worth knowing

- **Deleting a part with movements is blocked**, not cascaded. Its sales
  history feeds the forecast and the audit trail, and deleting it would
  silently change past reports. A part with no history (added with 0 stock)
  can be deleted.
- **Sorting uses a whitelist** (`SORT_COLUMNS`). The URL can only choose from
  known columns, so `?sort=` cannot be used to inject SQL. Part number is
  always the tie-breaker so rows do not jump between pages.
- **Status rules:** Out = 0 in stock; Low = 1 up to the reorder point; OK =
  above it. Alerts list everything at or below the reorder point (Low and
  Out), sorted by `reorder_point - qty_in_stock`, largest gap first.
- **Audit log actions:** `part_add`, `part_edit` (only the changed fields,
  as old → new), `part_delete`, `stock_movement`, `sales_import`.

---

## 5. Results to quote

- 43 Sprint D tests; full suite 109 tests, all passing, no warnings.
- Every movement type is tested (sale −4 → 20, usage −3 → 21, restock +10 →
  34, adjust +2 → 26, adjust −5 → 19, from 24), and taking exactly all stock
  (24 → 0) is allowed.
- A sale, usage or adjustment that would go below zero is rejected, and the
  test checks that **no** movement or audit row was saved and stock stayed at
  24.
- Browser check: restocking BRK-2004 by 10 took it from 5 to 15 and the
  navbar badge from 5 to 4; a CSV of 4 rows gave 2 imported and 2 skipped with
  reasons, and BRK-2001's stock stayed at 24.

---

## 6. Limitations (say these before the examiner does)

1. **Identical real sales on the same day are dropped on import.** Two
   genuine sales of the same part and quantity on the same date look like a
   duplicate and the second is skipped. CSV rows have no unique sale or
   invoice number to tell them apart. If the source system exports daily
   totals, which is usual, this does not happen.
2. **"Stock = sum of movements" holds only if imported history is left
   out.** For movements recorded in the app (including opening stock), the
   sum equals `qty_in_stock`. Imported sales are history from *before* the
   opening count, so they are in the ledger but not in the stock figure.
   Today they are identified by their note ("Imported historical sale"). A
   cleaner design would be a separate flag or movement type for them.
3. **Adding a part takes two transactions.** The part is saved first, then
   its opening stock is recorded. The opening quantity is validated as ≥ 0
   beforehand so the second step cannot be refused, but in theory a crash
   between the two would leave the part at 0.
4. **No units, suppliers, locations or batches.** Stock is a single whole
   number per part.
5. **Historical dates are days, not times.** Imported sales are stored at
   midnight. That is enough for daily, weekly or monthly forecasts.
6. **Usage is not yet recorded from diagnoses.** `record_movement` already
   accepts `diagnosis_id`; the "confirm fault and use parts" step that calls
   it is a later sprint.
7. **The navbar wraps onto two lines between 992 and 1199 px wide.** This is
   not caused by the badge. It is planned for Sprint I polish.

---

## 7. The five questions an examiner is most likely to ask

### Q1. "What stops stock from going negative if two people sell the last item at the same time?"

The check is inside the database UPDATE, not in Python:
`UPDATE parts SET qty_in_stock = qty_in_stock - n WHERE id = ? AND
qty_in_stock - n >= 0`. The database applies updates to one row one at a
time, so the second request finds the condition false, changes no rows, and
`record_movement` raises "Not enough stock". If I had read the stock, checked
it in Python and then written it, both requests could pass the check before
either wrote. The stock change, ledger row and audit row are committed in one
transaction, so a failure saves nothing. The tests check exactly that: no
movement, no audit row, stock unchanged.

### Q2. "Why have a stock_movements table at all? Why not just update qty_in_stock?"

A single number tells you *how many* you have but not *why*. The ledger
gives three things: (1) an explanation for every change (who, when, sale or
damage), which a workshop needs when the shelf count does not match;
(2) the **sales and usage history that the demand forecast is trained on**,
which links the inventory and forecasting modules; and (3) a check that can
be repeated: the movements recorded in the app add up to the current stock.
Making `record_movement` the only function that changes stock is what keeps
that check true.

### Q3. "Why are sales stored as negative numbers, and what does that mean for your forecast?"

So that every movement type uses one signed column and the ledger can simply
be summed: outgoing negative, incoming positive, adjustments either way. The
user never types a minus sign for a sale; `signed_delta()` applies it. The
consequence is that demand is the *negative* of the sum of sale and usage
quantities. Sprint E's forecast computes demand = −Σ(sale + usage qty) per
period. Without that minus sign every forecast would be negative.

### Q4. "Your CSV import doesn't change stock. Isn't that inconsistent?"

It is deliberate. The CSV holds sales from *before* the system went live.
The current stock count was taken after those sales, so it already reflects
them. Subtracting them again would double-count, and a long history could
easily add up to more than is on the shelf, which would be refused as
negative stock. The forecast needs the dates and quantities, not a
second stock deduction. The trade-off is that imported rows are history-only
entries in the ledger, which I list as a limitation. I also protect against
the most likely user error, uploading the same file twice, by skipping rows
identical to an existing sale. The cost is that two genuinely identical sales
on one day would be merged, which is acceptable because exports are normally
daily totals.

### Q5. "How do you enforce that technicians can't change inventory?"

On the server, not just in the page. Every route that changes data (add,
edit, delete, movements, import) has `@login_required` and
`@role_required("manager")`, which returns 403 for a technician. The
templates also hide the buttons, but that is only for convenience. The test
`test_technician_is_read_only` sends the POST requests directly, as a
technician, and checks for 403. All forms also carry a CSRF token, so another
website cannot make a logged-in manager's browser submit a change.
