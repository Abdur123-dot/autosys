# AutoSys – How to run and demo it on Windows

AutoSys is a web app for small car-repair workshops. It suggests the likely fault from the
symptoms a technician ticks, then links that to the parts stock and a demand forecast.
It runs on your own laptop and you use it in a normal web browser. No internet hosting is needed.

---

## 1. One-time setup (about 10–15 minutes, needs internet)

### a) Install Python 3.11
1. Download **Python 3.11** (64-bit "Windows installer") from https://www.python.org/downloads/windows/
2. When you run the installer, **tick "Add python.exe to PATH"** at the bottom of the first screen, then click *Install Now*.

### b) Unzip the project
Right-click `AutoSys_demo.zip` → *Extract All…*, and change the folder to `C:\AutoSys`.
(Avoid putting it inside OneDrive, because syncing can lock the database file.)

### c) Install the app's libraries
Open **Command Prompt** (press Start, type `cmd`, press Enter) and run these one at a time:

```
cd C:\AutoSys
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\python -m pip install -r requirements.txt
```

The last command downloads several libraries and can take 5–10 minutes. Wait until the prompt comes back.

---

## 2. Start the app (every time)

In Command Prompt:

```
cd C:\AutoSys
.venv\Scripts\python run.py
```

When it shows `Running on http://127.0.0.1:5001`, open **Chrome or Edge** and go to:

**http://localhost:5001**

Keep the Command Prompt window open during the demo. Closing it (or pressing `Ctrl+C`) stops the app.

### Logins

| Role | Email | Password |
|---|---|---|
| Manager (sees everything) | manager@autosys.local | Manager@123 |
| Technician | tech@autosys.local | Tech@123 |

---

## 3. Before the professor arrives

1. **Take a backup**, so the demo can be undone afterwards. In a *second* Command Prompt window:
   ```
   cd C:\AutoSys
   .venv\Scripts\flask --app run.py backup-db
   ```
   It prints the backup file name, for example `backups\autosys_20261112_093000.db`. Write it down.
2. Start the app and click through every page once.
3. Zoom the browser to about 125% (`Ctrl` and `+`) so it is readable on a projector.

---

## 4. Demo script (about 12 minutes)

0. **Start on the home page** (http://localhost:5001 while signed out): the short landing page
   with a live result from the model. Click **Try the demo**: the sign in page lists both demo
   accounts, and a click fills the form. The sun/moon button switches light and dark on every page.

1. **Sign in as the technician** (`tech@autosys.local`).
   The technician's dashboard shows only their own work: diagnoses this week and those waiting
   for confirmation. They get *Diagnosis* and a read-only *Inventory* menu; the *Forecast*,
   *Admin* and *Stock movements* menus don't appear at all. This is role-based access.

2. **Diagnosis → New diagnosis.** In *Make*, type "toy" and pick **Toyota**; the *Model* list
   then shows only Toyota models: pick **Corolla**. Choose **2018** and enter 85000 km.
   Gulf models such as the Hilux, Patrol and Pajero are in the lists too. A vehicle that is
   not listed at all (for example a Proton Saga) is entered with **Other…**.
   Tick **Grinding noise when braking** and **Soft or spongy brake pedal**, then click *Run diagnosis*.
   - The **top 3 faults** appear with their probabilities, plus the symptoms that weighed most.
   - Point at the yellow notice: *"Decision support only. The technician confirms the final fault."*

3. **Recommended parts** (lower on the same page): the parts this fault usually needs,
   with current stock and an **In stock / Low / Out** badge.
   Click the **2.** and **3.** fault tabs to show that each fault has its own parts.

4. **Show the safety check (nothing is half-saved).** Back on the Brakes tab:
   tick **Front Brake Pad Set** and set its quantity to **3** (only 2 are in stock), then click
   *Confirm fault & use parts*.
   - It refuses with *"Nothing was saved. Not enough stock: BRK-2001 … has 2 in stock"*.
   - Explain: the fault and all the parts are saved together, or none of them are.

5. **Confirm properly.** Change Front Brake Pad Set to **1**, also tick **Front Brake Disc (Rotor)**
   with quantity **5**, and click *Confirm fault & use parts*.
   - The page now shows **Confirmed**, with the parts used.

6. **Show the link to inventory.** Click *Sign out* (top right) and sign in as the **manager**.
   - The **Low-stock parts** card on the dashboard, and the red number next to *Inventory* in the
     menu, went from **6 to 8**: both parts are now **Low** (*Inventory → Low-stock alerts* lists them).
   - *Inventory → Stock movements*: the two "usage" rows, each linked to the diagnosis.

7. **Show the forecast.** Open *Forecast* and pick **BRK-2003 · Front Brake Disc (Rotor)**.
   - The red triangle "This month so far" is the 5 discs just used.
     Explain that the model only learns from **complete** months, so this month is shown but not used yet.
   - The dashed line is the 3-month forecast, and the shaded band is its 95% range.
   - On the right is the reorder plan: when to reorder and how many to order.

8. **History.** Run a second diagnosis with the same symptoms, but in *Actual fault* choose
   **Steering & Suspension**, tick one part and confirm.
   Open *Diagnosis → History*: this row is **highlighted "Differs"**. The technician, not the
   model, makes the final call.

9. **Dashboard** (click *Dashboard* in the menu). It now sums up the demo:
   - **Prediction agreement 50%**: of the 2 confirmed diagnoses, 1 matched the model's top fault.
   - Charts: faults found, diagnoses per week, and the 5 parts with the highest forecast demand.
   - Tables: the most urgent low-stock parts with a suggested order, and the recent diagnoses.

10. **Admin → ML models**: how the models were chosen. Show the **confusion matrix** (which faults
    get mixed up), the per-fault scores, the models that were compared, and the forecast-vs-actual
    plots. Point out that models are trained offline; the app only reads the results.

11. Optional: **Admin → Audit log** lists everything done in the demo (logins, the diagnoses, the
    confirmation, each stock movement). Filter it by *Action* = `confirm`.
    The **Export CSV** button on Inventory, Stock movements and Diagnosis history downloads
    exactly what the filters show.

> Tip: don't press **Refresh forecasts** during the demo unless asked. It works, but it takes
> a few seconds and changes the numbers on screen.

---

## 5. After the demo: put the data back

Stop the app with `Ctrl+C`, then restore the backup from step 3 (use your file name):

```
.venv\Scripts\flask --app run.py restore-db backups\autosys_20261112_093000.db
```

Type `y` when it asks. Or, to reset to fresh starter data instead (takes about a minute),
then add the eight weeks of demo diagnoses back so the pages are not empty:

```
.venv\Scripts\python seed.py
.venv\Scripts\flask --app run.py seed-demo
```

If the dashboard shows a red **Sales history ends ...** alert (the demo is shown in a later
month than it was prepared), run this once and refresh the page:

```
.venv\Scripts\flask --app run.py shift-history
```

---

## 6. If something goes wrong

| Problem | Fix |
|---|---|
| `py` is not recognised | Python was installed without PATH. Re-run the installer, choose *Modify*, and tick *Add Python to environment variables*. |
| `pip install` fails on **prophet** | The app still runs. Only the *Refresh forecasts* button needs prophet, and the forecasts already in the database still show. |
| Browser says "can't reach this page" | Check the Command Prompt window is still open and shows `Running on http://127.0.0.1:5001`. |
| "Address already in use" | Another copy is already running. Close the other Command Prompt window, or run `set PORT=5002` and then start the app again and open http://localhost:5002 |
| Pages show no parts or no data | The database is missing. Run `.venv\Scripts\python seed.py`, then `.venv\Scripts\flask --app run.py seed-demo`, then start the app again. |
| Windows Firewall pop-up | Click **Cancel / Don't allow**. The app only needs your own laptop. |

**Please don't** start it with `--host 0.0.0.0` or share it on college Wi-Fi. It runs in
developer mode, and other people on the network could misuse it.
