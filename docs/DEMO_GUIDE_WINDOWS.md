# AutoSys – How to run and demo it on Windows

AutoSys is a web app for small car-repair workshops. It suggests the likely fault from the
symptoms a technician ticks, then links that to the parts stock and a demand forecast.
It runs on your own laptop and you use it in a normal web browser. No internet hosting is needed.

---

## 1. One-time setup (about 15 minutes, needs internet)

1. Install **Python 3.11 (64-bit)** from
   https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe
   On the first screen, **tick "Add python.exe to PATH"**, then click *Install Now*.
2. Right-click the zip file, choose *Extract All...* and extract it to `C:\`.
   You should get the folder `C:\AutoSys` (`C:\autosys-main` from GitHub). Do not use a folder inside OneDrive,
   because syncing can lock the database file.
3. Open `C:\AutoSys` and double-click **SETUP.bat**. Wait for "SETUP IS COMPLETE".

The same setup by hand, in Command Prompt:

```
cd C:\AutoSys
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy demo\autosys_demo.db autosys.db
```

---

## 2. Start the app (every time)

Double-click **START.bat**. The browser opens by itself at **http://127.0.0.1:5001**

Keep the black window open while you use the app. Closing it (or pressing `Ctrl+C`) stops the app.
Stay connected to the internet: the page layout and the charts are loaded from it.

### Logins

| Role | Email | Password |
|---|---|---|
| Manager (sees everything) | manager@autosys.local | Manager@123 |
| Technician | tech@autosys.local | Tech@123 |

---

## 3. Before the professor arrives

1. Double-click **RESET_DEMO.bat** and type `y`, so the numbers below match the screen.
2. Start the app and click through every page once.
3. Zoom the browser to about 125% (`Ctrl` and `+`) so it is readable on a projector.

---

## 4. Demo script (about 12 minutes)

0. **Start on the home page** (http://127.0.0.1:5001 while signed out): the short landing page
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
   - Point at the red notice: *"Decision support only. The technician confirms the final fault."*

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
     menu, went from **2 to 4**: both parts are now **Low** (*Inventory → Low-stock alerts* lists them).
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
   - **Prediction agreement**: the share of the 72 confirmed diagnoses where the technician
     agreed with the model's top fault. It was 60% before the demo and is about 60% after it.
     Say that 70 of these are example diagnoses made for the demonstration.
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

Double-click **RESET_DEMO.bat** and type `y` when it asks. Your present data is saved in the
`backups` folder first.

If the dashboard shows a red **Sales history ends ...** alert (from January 2027), double-click
**UPDATE_DATES.bat** and refresh the page. It moves the sales history to the end of last month and
calculates the forecasts again, so the forecast numbers change. Do this after a reset, not before,
because a reset brings the old dates back.

---

## 6. If something goes wrong

| Problem | Fix |
|---|---|
| "Windows protected your PC" | Click *More info*, then *Run anyway*. Windows shows this for files that came from another computer. |
| "Python 3.11 was not found" | Install Python 3.11 from the address in section 1, then run SETUP.bat again. A newer Python can stay installed next to it. |
| SETUP.bat stops while installing | Check the internet connection and run SETUP.bat again. It continues where it stopped. |
| Setup says **Prophet** is NOT WORKING | The app still runs and shows the saved forecasts. Only *Refresh forecasts* and UPDATE_DATES.bat will not work. |
| Browser says "can't reach this page" | Check that the black window is still open, wait a minute and refresh the page. |
| "Already in use" or another program opens | Close other AutoSys windows. If another program uses the address, open Command Prompt in `C:\AutoSys`, type `set PORT=5002`, then `START.bat`. |
| The page has no colours or layout | The laptop is not connected to the internet. |
| Windows Firewall pop-up | Click **Cancel / Don't allow**. The app only needs your own laptop. |

START.bat opens the app for this laptop only. **Please don't** share it on college Wi-Fi: the demo
passwords are written in this guide.
