# Viva notes: Sprint E — Demand forecasting and reordering

These notes explain Sprint E so you can defend it in a viva: what each file
does, how data travels from the carparts dataset to a forecast on the page
and a suggested order, why each design decision was made, what the module
cannot do, and the questions an examiner is most likely to ask. Numbers come
from `reports/forecast_model/`, `reports/sales_eda/`,
`ml/artifacts/forecast_metrics.json` and the development database after
`python seed.py` (run on 2 November 2026). There are 153 tests in total; 44 of
them are in `tests/test_forecaster.py`, `tests/test_forecast_job.py` and
`tests/test_stock_invariant.py`.

---

## 1. Sprint E in one paragraph

The forecasting module predicts how many of each spare part the workshop
will need in the next three months, and turns that into a reorder point and
a suggested order. We had no real workshop sales, so we took four years of
real monthly car-parts sales from a public research dataset (carparts),
mapped 30 of its series onto 30 of our parts and stored them as historical
sales that do not change today's stock. Offline, `ml/evaluate_forecast.py`
compared four models (Naive, Croston, ARIMA, Prophet) with a rolling-origin
test over the last 12 months. Prophet won on median MASE (0.500 against
0.611 for ARIMA) and was registered as the active model. A fifth candidate,
Prophet with a Croston fallback for all-zero forecasts, was tested the same
way and **not** shipped, because it scored worse (0.538). Online, a batch job
(`flask refresh-forecasts`, the Refresh button, or the end of `seed.py`)
forecasts every part with enough history, stores the results in the
`forecasts` table and recalculates reorder points. The `/forecast` page draws
actual demand plus the forecast, and the alerts page suggests how many to
order using an (s, S) inventory policy.

---

## 2. What each file does

| File | Role |
|---|---|
| `ml/prepare_sales_data.py` | Reads `ml/data/raw/carparts.csv` (exported from R), does an ABC analysis, picks the top 30 complete series with at least 18 non-zero months, maps them onto 30 parts (`PART_ORDER`), writes `carparts_mapping.csv` and `sales_history.csv`, saves EDA plots and tables to `reports/sales_eda/`, and imports the history into the dev database. Prints R export instructions if the raw file is missing. |
| `app/services/sales_history.py` | Turns `sales_history.csv` into stock movements. `history_months()` shifts the dates so the history ends in the month before today; `import_sales_history()` deletes the previous import and inserts negative `sale` rows with `is_historical=True` (idempotent). |
| `app/models.py` | New column `StockMovement.is_historical`: past sales that never changed stock. |
| `app/services/stock_service.py` | `ledger_balance()` sums only non-historical movements, so `qty_in_stock == ledger_balance` for every part. CSV-imported sales are now flagged historical too. |
| `app/services/forecaster.py` | The four models behind one interface, `fit_predict(series, horizon) -> DataFrame(period, predicted_qty, lower, upper)`, plus `demand_series()`, which turns movements into monthly demand. Everything is clipped at 0. Also the fifth candidate: `needs_fallback()` (the rule, in one function) and `HybridForecaster` ("Prophet + Croston fallback"); `model_used` tells the job which model really made a forecast. |
| `ml/evaluate_forecast.py` | Rolling-origin evaluation (12 origins, 1 step ahead, refit each time), MAE/RMSE/MASE and interval coverage, winner by median MASE with a 0.02 tie rule, the hybrid's ship-or-not decision and fallback count, plots and tables in `reports/forecast_model/`, `ml/artifacts/forecast_metrics.json`, and registration in `model_registry`. |
| `app/services/forecast_job.py` | `refresh_all_forecasts()`: demand per part over all sale + usage movements (complete months), skip parts with under 12 months, forecast 3 months with the active model, replace the part's `forecasts` rows, update `reorder_point`, audit-log the run. Also read-only helpers for the page (`part_choices`, `chart_data`, `last_refresh`). |
| `app/services/reorder.py` | Safety stock, reorder point s, review quantity Q, order-up-to level S and the suggested order (the (s, S) policy). `suggested_orders()` serves the alerts page. |
| `app/cli.py` | `flask refresh-forecasts`: runs the job and prints parts updated / skipped, reorder-point changes and parts moving into or out of low stock. |
| `app/forecast/routes.py` | `/forecast` (manager only) reads stored forecasts; `POST /forecast/refresh` runs the job and flashes a summary. |
| `app/templates/forecast/index.html` | Part selector (parts with forecasts first), Chart.js line chart with a shaded 95% band, forecast table, reorder panel (s, Q, S), Refresh button that disables itself and shows a spinner. A friendly message replaces the chart for parts without enough history. |
| `app/inventory/routes.py`, `alerts.html` | Alerts page gains a "Suggested order" column (blank for parts without a forecast). |
| `seed.py` | Opening stock through `stock_service`; imports the history; re-registers trained models; lead times by sourcing; demand-based opening stock for the 30 forecast parts; runs the forecast job at the end (`--no-forecast` to skip). |
| `tests/test_stock_invariant.py` | Stock equals the non-historical ledger after seeding, with history, after movements and CSV import; the history import is idempotent; dates end last month. |
| `tests/test_forecaster.py` | Demand aggregation, same output shape for all four models, short series, bad input, seasonal and last-value naive, a hand-calculated Croston, all-zero demand, the fallback rule and the hybrid's hand-over. |
| `tests/test_forecast_job.py` | The hybrid's shipping rule, the stored model name per part, the "Croston (fallback)" label on the page, hand-calculated reorder formulas, historical + live demand, skip rule, reorder point untouched without a forecast, rows replaced not duplicated, audit log, lazy imports, the pages, every low part orders at least 1, and the full seed's stock mix. |

---

## 3. How data flows: dataset → forecast → suggested order

```
carparts.rda (R package expsmooth, 2,674 series x 51 months, Jan 1998 - Mar 2002)
  │  Rscript: write.csv(...)                   (once, by hand; file not in git)
  ▼
ml/data/raw/carparts.csv
  │  python ml/prepare_sales_data.py
  │    ABC analysis -> top 30 complete series with >= 18 non-zero months
  │    map series 1..30 onto PART_ORDER (ENG-1004, ENG-1003, ...)
  ▼
ml/data/processed/sales_history.csv  (part_number, month_index 0..50, qty)
ml/data/processed/carparts_mapping.csv  (+ reports/sales_eda/*)
  │  sales_history.import_sales_history()      (from prepare script and seed.py)
  │    month_index 0..50 -> Aug 2022 .. Oct 2026 (ends the month before today)
  │    one "sale" row per non-zero month, qty negative, dated the 15th
  ▼
stock_movements  (970 rows with is_historical = 1; stock NOT changed)
  │                                     + live sales / repair usage (is_historical = 0)
  │
  ├─► python ml/evaluate_forecast.py   (offline, ~1 minute)
  │      rolling origin, 4 models -> Prophet wins
  │      -> ml/artifacts/forecast_metrics.json, model_registry (module="forecast", active)
  │
  └─► forecast_job.refresh_all_forecasts()   (CLI / button / seed.py, ~5 s)
         for each part:
           demand_series(sale + usage, complete months)   e.g. 51 months for TRN-4005
           < 12 months? -> skip (11 parts), delete old rows, keep reorder point
           get_forecaster(active model).fit_predict(demand, 3)
           -> forecasts table (3 rows: Nov 2026, Dec 2026, Jan 2027)
           -> reorder.reorder_plan() -> parts.reorder_point = s
         audit_logs: forecast_refresh {parts updated, skipped, seconds}
  ▼
/forecast  reads forecasts + demand -> chart, table, s / Q / S
/inventory/alerts  reads forecasts -> suggested order = S - stock if stock <= s
```

**Worked example: TRN-4005 CV Axle Assembly** (imported, lead time 35 days,
stock 0):

1. Demand: 51 months from August 2022 to October 2026.
2. Prophet forecast: 1.02, 1.51 and 1.58 units for November, December and
   January (95% intervals up to 3.6–4.2). Total 4.11, average 1.37 a month.
3. Safety stock = 1.65 × std of the last 24 months (1.285) × √(35/30)
   = 1.65 × 1.285 × 1.080 = **2.29**.
4. s = ceil(1.37 / 30 × 35 + 2.29) = ceil(1.60 + 2.29) = ceil(3.89) = **4**.
5. Q = max(1, ceil(4.11)) = **5**. S = s + Q = **9**.
6. Stock 0 ≤ s = 4, so the suggested order is S − 0 = **9**.

The module link from the project brief: when a technician confirms a
diagnosis and uses a part, a `usage` movement is written. That is live
demand, and the next refresh after the month ends includes it.

---

## 4. Why each choice was made

### 4.1 The carparts dataset and the date shift

- **Why a public dataset:** a new workshop app has no sales history, and
  inventing numbers would make any model comparison meaningless. carparts
  (Hyndman's R package expsmooth) is real monthly car-parts sales, widely
  used in research on intermittent demand, so examiners can check it and
  results can be compared with published work. Most open retail datasets are
  daily supermarket sales, which look nothing like spare parts.
- **Why these 30 series:** ABC analysis ranks series by total units (class A
  = the parts making up the first 80% of units). We took the top 30 that are
  complete (165 of the 2,674 series have missing months) and have at least
  18 non-zero months, so every model has something to learn from. They are
  ABC ranks 1–39, all class A. Even so they sell only about 1.7 units a
  month on average, with 36.6% zero months: 21 are intermittent and 9 lumpy
  in the Syntetos–Boylan classification (ADI ≥ 1.32; lumpy if also CV² ≥ 0.49).
- **Why shift the dates:** the data covers January 1998 to March 2002. Left
  as-is, the app would show 1998 sales on a 2026 dashboard and the newest
  history would be 24 years old. The import moves the whole series forward
  by a whole number of months so it ends in the month before today (October
  2026). The order of the 51 values is unchanged, so trends and gaps between
  sales are kept. **Trade-off:** calendar months no longer line up (January
  1998 becomes August 2022), so the "yearly season" is in the right rhythm
  but not on the original months. Lining them up would have meant dropping
  5 months of data. The shift is recalculated on each import, so the history
  always ends last month.

### 4.2 `is_historical`

Sprint D's rule is "qty_in_stock = sum of the part's movements". The
history adds 970 negative `sale` rows for sales that happened before the
workshop's current stock was counted. If they counted, the sum would no
longer equal the stock. Changing the stock to match would wipe it out.
The flag separates the two jobs of the ledger: **every row is demand
history; only non-historical rows make up the stock balance.**
`stock_service.ledger_balance()` sums only `is_historical = 0`, and
`tests/test_stock_invariant.py` checks the rule for every part. A separate
table for history was the alternative, but then the forecast would have to
merge two tables. With one ledger, `demand_series()` just reads sale and
usage rows whatever their flag.

### 4.3 Complete months only

The job's series ends with **last month**. On 2 November, November has two
days of sales. Treating that as a full month would look like a sudden
collapse in demand, and every model would forecast too low. The cost is that
a sale recorded today is used from the first refresh after November ends.
For monthly planning with lead times of days to weeks, that delay is
acceptable.

### 4.4 Rolling-origin evaluation

Time series must not be randomly split: a random split would train on
September 2026 to "predict" March 2026, which is using the future. Rolling
origin copies how the model is really used. For each of the last 12 months,
fit only on the months before it, forecast that month, compare, then move
forward one month and refit. That gives 12 honest forecasts per part, 360 in
total for each model. Refitting each time is slower than fitting once but
answers the right question: how well does the model do with the data it
would have had then? The full run takes about a minute (66 s; ARIMA 23 s,
Prophet 42 s), well under the 15-minute budget.

### 4.5 MASE

- **MAPE** divides by the actual value, and a third of our months are
  zero, so it is undefined.
- **MAE and RMSE** are in units, so a part selling 3 a month and one selling
  0.2 a month are not comparable.
- **MASE** (Hyndman & Koehler, 2006) divides the model's MAE by the MAE of
  the naive forecast ("next month = this month") on the training data (the
  first 39 months). It has no units, works with zeros, and reads simply:
  **MASE < 1 means better than naive**.
- **Median, not mean, across parts:** one bad part (BRK-2003, MASE about
  4) pulls the mean up for every model. The median is what a typical part
  gets.
- **Tie rule:** models within 0.02 of the best median count as tied, and the
  simplest wins (Naive < Croston < ARIMA < Prophet). A complex model must
  earn its place. It didn't matter here: Prophet won by 0.11.

### 4.6 Why Prophet won on intermittent demand

| Model | MAE mean | RMSE mean | MASE mean | **MASE median** | 95% coverage | Parts won |
|---|---|---|---|---|---|---|
| Naive | 1.381 | 1.932 | 0.861 | 0.731 | 0.958 | 5 |
| Croston | 1.259 | 1.460 | 0.796 | 0.685 | 0.969 | 4 |
| ARIMA | 1.181 | 1.426 | 0.757 | 0.611 | 0.969 | 4 |
| Prophet | 1.077 | 1.458 | 0.692 | **0.500** | 0.931 | 15 |
| Prophet + Croston fallback | 1.146 | 1.463 | 0.735 | 0.538 | 0.944 | 2 |

(Parts won counts all five models, so the hybrid took one part each from
Prophet and Croston compared with the four-model run. Prophet's coverage
moved from 0.928 to 0.931 because each origin now forecasts 3 months, which
changes the random interval simulation; its point forecasts are identical.)

Explain it like this:

- On spiky data with many zeros, the forecast that minimises absolute error
  is a smooth level, not one that chases the last spike. Naive copies last
  month (often 0 or a spike), so it misses by the full amount; that is why
  all models score below 1.
- Many of these series **change level** over the four years (BRK-2001 fell
  from 2.9 a month in its first two years to 0.75 in the last). Prophet's
  piecewise-linear trend follows such shifts quickly. Croston with α = 0.1
  adapts slowly by design, and the small ARIMA grid has limited room.
- The 3 Fourier terms add a gentle yearly shape where one exists.
- **Be honest about the margin:** Prophet is best on MAE and MASE but not
  on RMSE (ARIMA 1.426 vs Prophet 1.458), so it makes slightly more large
  misses. It won on 15 of 30 parts, not all of them. No single model suits
  every part; the app uses one model for simplicity.
- **Part of its win is forecasting zero.** Prophet's one-step forecast
  was 0 in 111 of the 360 test months. On intermittent demand the next month
  is often 0, and MAE/MASE reward a forecast of 0 whenever that happens (the
  forecast that minimises absolute error is the *median*, and a third of
  months are zero). Section 4.13 shows what happened when we tried to stop
  Prophet forecasting zeros.

### 4.7 Croston (SBA)

Croston (1972) is the classic method for intermittent demand. Instead of
smoothing a series that is mostly zeros, it splits it in two and only
updates when a sale happens:

1. z = smoothed **size** of a sale: z ← z + α(sale − z)
2. p = smoothed **interval** between sales: p ← p + α(interval − p)
3. Forecast per month = z / p (e.g. 4 units every 2.5 months = 1.6 a month)

Plain Croston is known to over-forecast, so the Syntetos–Boylan
Approximation (SBA) multiplies by (1 − α/2): with α = 0.1 that is × 0.95.
`test_croston_matches_hand_calculation` checks a worked example (α = 0.5 →
0.9). It has no error model of its own, so its interval is a residual band:
±1.96 × the standard deviation of its one-step training errors.

### 4.8 Prophet's Fourier terms and settings

Prophet draws the yearly pattern as a sum of sine and cosine waves (a
Fourier series). `yearly_seasonality=3` uses 3 harmonics: 3 sine and
3 cosine terms, so 6 parameters. The default of 10 harmonics would be 20
parameters fitted to 51 noisy monthly values, enough to memorise noise
rather than learn a pattern. Three harmonics give a smooth curve with up to
three peaks a year. Weekly and daily seasonality are off because there is
one value per month. `uncertainty_samples=200` (default 1,000) only affects
how the interval is simulated, not the forecast itself, and makes each fit
faster. `np.random.seed(42)` makes that simulation repeatable. The same
settings are used in the evaluation and in the live job, so the app runs the
model that was tested.

### 4.9 Lazy imports

Prophet (with its Stan back end) and statsmodels are heavy. They are
imported **inside** the forecaster classes, so they load only when the
forecast job or evaluation runs. App startup stayed at about 2.2 s and the
existing 129 tests still took about 45 s, the same as before Sprint E.
`test_app_startup_does_not_import_prophet_or_statsmodels` checks this in a
fresh Python process. Pages never forecast: they read the `forecasts`
table, as the project brief requires.

### 4.10 Safety stock

    safety_stock = 1.65 × std(monthly demand, last 24 months) × √(L / 30)

- **1.65** is the normal z-value for a 95% service level per replenishment
  cycle (stock runs out in about 1 cycle in 20).
- **std of the last 24 months** measures how uncertain demand is. It is
  the sample std (ddof = 1) and includes zero months, which are part of the
  variation. Two years is recent enough to reflect current behaviour and
  long enough for a stable estimate.
- **√(L / 30)** converts a monthly std into a lead-time std. If months
  are independent, variance grows in proportion to time, so std grows with
  its square root. An imported part with a 35-day wait needs more safety
  stock than a 3-day local part.

### 4.11 The (s, S) policy: s, Q and S

This is the (s, S) "min-max" policy with continuous review (Silver, Pyke &
Thomas, *Inventory and Production Management in Supply Chains*, 2017):

| Symbol | Formula | Meaning |
|---|---|---|
| s | ceil(avg forecast / 30 × L + safety stock) | **Reorder point**: enough to cover the wait for an order, plus a buffer |
| Q | max(1, ceil(3-month forecast total)) | **Review-period quantity**: what the next 3 months should use |
| S | s + Q | **Order-up-to level** |
| order | S − stock if stock ≤ s, else 0 | How many to order now |

**Why we switched to it.** The first version suggested
max(0, 3-month forecast + safety − stock). That gave COO-6004 (stock 1,
reorder point 1) a low-stock alert *and* a suggested order of 0, which is
contradictory. The reorder point looked at the lead time, the order size at
3 months, and they could disagree. In (s, S) the alert and the order use the
same test (stock ≤ s). If stock ≤ s and Q ≥ 1, then S − stock = s + Q −
stock ≥ Q ≥ 1, so **every alert gets an order of at least 1 and every
healthy part gets 0.** A test checks this for all parts. The pages decide
with the part's stored reorder point, the same number the alert uses, so a
manager's hand edit cannot make them disagree.

### 4.12 Demo-data lead times and opening stock

Both are **deliberate demo-data choices**, commented as such in `seed.py`:

- **Lead times by sourcing:** fast-moving consumables a Muscat distributor
  keeps on the shelf (oils, filters, pads, bulbs, batteries, gaskets) take
  3–7 days. 18 expensive or model-specific parts usually imported from the
  UAE, Japan or Europe (alternator, starter, sensors, transmission parts,
  fuel pump, injectors, radiator, power steering pump and others) take
  21–45 days. No new column is needed; the lead time itself shows it.
- **Opening stock:** the first seed gave parts that sell 1–2 a month stock
  levels such as 50, which was years of stock. Now each forecast part's
  stock comes from its own last-12-month average. With random seed 42 the 30
  parts are shuffled: 2 start at 0, 4 between 1 and their estimated reorder
  point, and the rest 1–3 months of demand above it. After the seed's
  refresh, 6 parts are low (2 out): ENG-1006 and TRN-4005 out; SUS-5002,
  COO-6004, SUS-5004 and ELE-3003 low. That mix lets the alerts page and
  suggested orders be demonstrated. Tests that seed without history keep the
  original table values, so earlier tests stay stable.

### 4.13 The Croston fallback: tested, not shipped

**The problem.** In the live job, Prophet forecast 0 for all three months
on 8 of the 30 parts. For example, BRK-2001's demand fell from 2.9 a month
in its first two years to 0.75 in the last, so Prophet's trend line points
below zero and is clipped. A zero forecast is useless for stocking a part
that still sells.

**The candidate fix.** `needs_fallback()` in `forecaster.py`: if the
3-month forecast sums to 0 (after clipping) while the part had any demand
in the last 12 months, use Croston, which cannot forecast 0 once a part has
sold. `HybridForecaster` ("Prophet + Croston fallback") applies it, and
each forecast row stores the model that actually made it ("Prophet" or
"Croston (fallback)"), which `/forecast` shows as "Model: …".

**The evidence rule, set before running it.** The hybrid ships only if its
median MASE is no worse than Prophet's by more than the 0.02 tie
tolerance. It is tested as a fifth model in the same rolling-origin run:
same 12 origins, same fits (Prophet forecasts 3 months at each origin so
the rule sees what the app would see), scored on the same months.

**The result.** The fallback triggered in **53 of 360 forecasts, on 12 of 30
parts**. Median MASE was **0.538 vs 0.500**, 0.038 worse, more than 0.02.
It helped 2 parts (COO-6004 0.573 → 0.511, SUS-5004 0.493 → 0.429) and hurt
10 (e.g. FUE-7003 0.241 → 0.635, BRK-2002 0.153 → 0.359). **So Prophet stays
active**, and the live refresh uses no fallback (0 parts).

**Why it lost.** When Prophet's forecast falls to 0, the part's demand
really is falling, and in 34 of the 53 test months where the fallback
triggered (64%), the actual demand *was* 0. Croston, which still remembers the busier past, forecast a small
positive amount and was penalised for it. The fallback's real benefit
(never planning for zero demand on a part that still sells) is a stocking
benefit that MASE does not measure. A cost-based measure, such as stock-outs
or holding cost in a simulation of the (s, S) policy, could favour the
hybrid. We kept to the rule we set in advance rather than changing the
metric after seeing the result. The code is in place: registering the hybrid
in `model_registry` switches it on with no code change.

---

## 5. Results to quote

- **Data:** 30 parts × 51 months; 36.6% zero months; 21 intermittent and 9
  lumpy; about 1.7 units per part per month.
- **Evaluation:** Prophet median MASE 0.500 vs ARIMA 0.611, Croston 0.685,
  Naive 0.731; Prophet best on 15 of 30 parts; 95% interval coverage 0.931.
- **Croston fallback:** triggered in 53 of 360 test forecasts (12 parts);
  hybrid median MASE 0.538, so not shipped; 0 parts use it live.
- **Runtime:** evaluation 66 s; forecast refresh 4.8 s for 30 parts;
  app startup unchanged at about 2.2 s.
- **Live job:** 30 parts forecast, 11 skipped (no history); after the seed, 6
  parts low or out, each with a suggested order ≥ 1 (ELE-3003 blank, no
  forecast).
- **Tests:** 153 pass.

---

## 6. Limitations (say these before the examiner does)

1. **BRK-2003 is badly forecast by every model** (MASE 3.8–4.6). Its
   training months averaged 1.08 units, then the test year averaged 3.67: a
   level jump no model could see coming from the past alone. Its 59% zero
   months make it hard anyway. It is why mean MASE is much higher than
   median. A real system would flag such parts for a human to review.
2. **Prophet's 95% interval covers 93.1% of actuals, not 95%.** About 25 of
   360 test months fell outside against 18 expected. The intervals are a
   little too narrow: Prophet assumes roughly normal errors, while spiky
   counts have heavier tails. The other models over-cover (0.96–0.97). For
   reorder decisions the safety stock does not use these intervals, so the
   effect is on the chart's band, not on the orders.
3. **Part names are illustrative.** carparts series are anonymous numbers;
   saying series 21017605 is an "Oil Filter" is a modelling assumption,
   noted in the mapping CSV. The demand patterns are real; the labels are
   not.
4. **Low-volume parts and zero forecasts.** With about 1–2 units a month,
   reorder points are 1–4 and rounding up dominates the formula: ceil turns
   0.3 into 1. Prophet still forecasts 0 for all three months on 8 of the 30
   parts, because a Croston fallback was tested and lost on the agreed rule
   (median MASE 0.538 vs 0.500; triggered in 53 of 360 forecasts on 12
   parts; see 4.13). The (s, S) policy still behaves sensibly (safety stock
   keeps s ≥ 1 and Q ≥ 1, so a low part still gets an order). Future work:
   judge the fallback on stocking cost rather than MASE, or try a damped
   trend.
5. **Evaluation horizon vs use.** Models were compared 1 month ahead, but
   the job forecasts 3 months. Errors usually grow with the horizon, so the
   evaluation is somewhat optimistic for months 2 and 3.
6. **One model for all parts.** Per-part model choice would beat Prophet on
   15 parts, but it risks picking a winner by luck on just 12 test months.
7. **Normal assumption in safety stock.** The formula assumes roughly normal
   demand. Intermittent demand is skewed, and textbooks prefer the std of
   forecast errors over the std of demand. Both were simplified for a
   transparent formula.
8. **Date shift** keeps the order of months but not the calendar months
   (see 4.1). No statistical significance test (e.g. Diebold–Mariano) was run
   on the differences between models.

---

## 7. The five questions an examiner is most likely to ask

### Q1. "Why did you use a 25-year-old dataset, and isn't shifting the dates cheating?"

The app is new, so it has no sales history, and invented numbers would make
the model comparison meaningless. carparts is real auto-parts demand used in
published forecasting research, so the results can be checked. What matters
for forecasting is the *pattern*: how often parts sell, how much, trends and
gaps. The shift keeps all of that, because the 51 values keep their order;
only the labels on the time axis change, so the history ends last month as
it would in a live workshop. I state the cost: calendar months don't match
the original, so the yearly season isn't tied to real months, and the part
names are illustrative.

### Q2. "Why MASE? And how can all your models beat naive?"

MAPE breaks on zero months, and a third of our months are zero. MAE and RMSE
depend on each part's scale. MASE is the model's MAE divided by the naive
method's MAE on the training data, so it has no units and reads as "below 1
beats naive". All models beat naive because naive is a weak benchmark on
intermittent data: it copies last month's 0 or spike and misses by the full
amount, while a smooth forecast near the average misses by less. I chose the
winner by **median** MASE because one part, BRK-2003, distorts the mean.

### Q3. "Croston is designed for intermittent demand. Why did Prophet win?"

Croston assumes demand is stable and only smooths the size of sales and the
gaps between them, slowly by design (α = 0.1). Many of these series change
level over four years. BRK-2001 fell from about 2.9 to 0.75 a month, and
Prophet's piecewise trend follows such shifts faster. Prophet won by
0.11 MASE and was best on 15 of 30 parts. It is not best everywhere: it is
worse than ARIMA on RMSE, its intervals cover 93% instead of 95%, and part
of its score comes from forecasting 0 on falling series, which MASE
rewards when the month really is empty. I tested a Croston fallback for
those zero forecasts as a fifth model, with the rule set in advance: ship it
only if no more than 0.02 worse. It was 0.038 worse, so Prophet stayed. All
models sit behind one interface, so switching model is a registry change,
not a code change.

### Q4. "Explain your reorder policy. Why does a part at its reorder point get an order?"

It is an (s, S) policy. s, the reorder point, is the expected demand during
the lead time plus safety stock. That safety stock is 1.65 × the std of
monthly demand over the last 24 months × √(lead time / 30), for a 95% service
level. Q is the forecast for the next three months, at least 1. S = s + Q is
the level we refill to. When stock is at or below s, we order S − stock;
otherwise nothing. Because S is always at least one above s, any part on the
alerts page gets at least 1. My first version gave a part an alert and a
suggested order of 0. That contradiction is why I switched. Worked example:
TRN-4005 has s = 4, Q = 5, S = 9 and stock 0, so we order 9.

### Q5. "How do you know your evaluation isn't leaking future data?"

It is rolling-origin: for each of the last 12 months the model is refitted
using **only** months before it, then forecasts that one month. There is no
random splitting; the project brief forbids it for time series. The MASE
scale also comes from the first 39 months only. The models' settings were
fixed before the evaluation (a small ARIMA grid chosen by AIC, 3 Prophet
Fourier terms), not tuned on the test year. The same settings run in the
live job, so what the page shows is what was tested. The live job also uses
only complete months, so a half-finished month never gets into the training
data.
