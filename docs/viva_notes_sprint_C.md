# Viva notes: Sprint C — ML fault diagnosis

These notes explain Sprint C so you can defend it in a viva: what each file
does, how data flows from the public NHTSA download to a prediction saved in
the database, why each design decision was made, and the questions an examiner
is most likely to ask. All numbers come from the committed outputs
(`reports/diagnosis_eda/summary.json`, `reports/diagnosis_model/`,
`ml/artifacts/diagnosis_metrics.json`).

> **December 2026 update:** the model was retrained on the newer NHTSA file
> (12 December 2026). Sections 1 to 9 describe the Sprint C run of November 2026
> as it was; section 10 gives the retrain and what changed.

---

> **Updated 26 December 2026:** the shipped model now uses softer class weights (accuracy 63.4%, macro-F1
> 0.577, top-3 85.5%). The figures below are the original Sprint C results; the current ones and the
> reasons are in [viva_notes_improvements.md](viva_notes_improvements.md).

## 1. Sprint C in one paragraph

A technician ticks the symptoms they observe; AutoSys returns the three most
likely fault categories with probabilities and says which symptoms pushed most
towards the top answer. The model was trained offline on **19,099 real vehicle
complaints** from the US NHTSA defects database. Each complaint's *label*
(fault category) comes from the component the owner reported, and its
*features* (27 yes/no symptoms) come from keyword rules applied to the
owner's free-text description. Five model types were tuned and compared;
**Logistic Regression with balanced class weights** was shipped. It gets the
exact fault right **59%** of the time and has the right fault in its top 3
**84%** of the time, against 16% and 47% for a "always guess the most common
fault" baseline. The app treats the output as decision support only.

---

## 2. What each file does

| File | Role |
|---|---|
| `ml/prepare_diagnosis_data.py` | Builds the training set. Streams the 1.6 GB NHTSA file from its zip in chunks, filters, maps components to fault categories, turns complaint text into symptom columns, caps each class, saves the CSV and EDA plots. |
| `ml/artifacts/symptom_vocab.json` | The single source of truth for the 27 symptoms (code, name, group). Read by the web app (seed → `symptoms` table) and by the ML scripts. |
| `ml/artifacts/symptom_keywords.json` | Human-readable keyword rules that decide which symptoms a complaint text contains. Editable without touching code. |
| `ml/data/processed/diagnosis.csv` | The training set: one row per complaint, 27 symptom columns (0/1), the fault label, plus make/model/year/component/text for traceability. |
| `reports/diagnosis_eda/` | Class-count, symptom-frequency and symptoms-per-complaint plots, and `summary.json` with every row count. |
| `ml/train_diagnosis.py` | Splits the data, tunes and compares six models, applies the tie-break and calibration rules, saves the model, metrics, tables and charts, and registers the model in the database. |
| `ml/artifacts/diagnosis_model.joblib` | The shipped model *bundle*: the fitted model, the symptom column order it expects, the class names, version and training date (2.7 KB). |
| `ml/artifacts/diagnosis_metrics.json` | Every score, the chosen parameters, the class-weight and calibration comparisons, per-class metrics and permutation importance. |
| `reports/diagnosis_model/` | Tables for the written report (model comparison, per-class, class-weight, calibration; CSV + markdown), confusion matrix and importance chart. |
| `app/services/predictor.py` | `DiagnosisPredictor`: loads the bundle once at app start-up, builds the feature row in training order, returns top 3 + contributing symptoms. Fails safely if the model file is missing. |
| `app/services/diagnosis_service.py` | Business logic: runs the prediction, saves the diagnosis, its symptoms and contributing symptoms, and writes the audit log in one transaction. |
| `app/services/model_registry.py` | `register_model()`: adds a model to `model_registry` and makes it the only active one for its module. |
| `app/diagnosis/routes.py` | Thin web layer: validates the form, calls the service, decides whether to show the low-confidence notice. |
| `app/templates/diagnosis/detail.html` | Result page: disclaimer, low-confidence notice, probability bars ("<1%" for tiny values), contributing symptoms, vehicle and selected symptoms. |
| `seed.py` | Resets the database; re-registers the trained model from its metrics file so the registry is never empty after a reset. |
| `tests/test_diagnosis.py` | Tests the predictor interface, column order, the Brakes sanity case, the result-page rules and the missing-model behaviour. |

---

## 3. How the data flows

```
NHTSA FLAT_CMPL.zip (2,261,996 component rows, 1995-2026)
  │  prepare_diagnosis_data.py  (streamed in 100,000-row chunks, ~790 MB peak memory)
  ├─ keep vehicles, model year 2005+ ............................ 1,372,840 rows
  ├─ map component -> one of 8 fault categories ................... 845,442 rows
  ├─ merge rows of the same complaint (ODINO); drop complaints
  │  whose components map to >1 category (121,863 dropped) ...... 550,305 complaints
  ├─ keyword rules -> 27 symptom columns; drop "no symptom" ...... 150,272 complaints
  └─ cap each class at 3,000 (random_state=42) .................... 19,099 complaints
        -> ml/data/processed/diagnosis.csv
  │  train_diagnosis.py
  ├─ stratified 80/20 split: 15,279 train / 3,820 test
  ├─ GridSearchCV, stratified 5-fold, macro-F1, on train only
  ├─ tie-break -> Logistic Regression; calibration check -> keep uncalibrated
  └─ save diagnosis_model.joblib + metrics + reports; register in model_registry
  │  app start-up (create_app)
  └─ DiagnosisPredictor.load() reads the bundle ONCE into app.extensions
  │  technician submits /diagnosis/new (make, model, year, mileage, symptoms)
  ├─ form validation (>=1 symptom, year 1980..next year, mileage >= 0)
  ├─ diagnosis_service.create_diagnosis()
  │    ├─ predictor.predict(codes)
  │    │    ├─ build_features: 0/1 row in the exact training column order
  │    │    ├─ predict_proba -> top 3 faults (names mapped to DB fault ids)
  │    │    └─ contributing symptoms: LR coefficient of each selected symptom
  │    │       for the top fault, strongest first (max 3, positive only)
  │    ├─ INSERT diagnoses (predicted_fault_id, confidence, top3_json, contributing_json)
  │    ├─ INSERT diagnosis_symptoms (one row per selected symptom)
  │    └─ INSERT audit_logs (action="diagnosis") — same transaction, one commit
  └─ redirect to /diagnosis/<id>
       └─ page reads top3_json / contributing_json; shows the low-confidence
          notice if top probability < 40%; shows "<1%" instead of 0%
```

Two details worth saying out loud:

- **The column order is guaranteed.** The bundle stores `feature_codes`, and
  the predictor builds the feature row from it, so the app can never feed
  symptoms to the model in the wrong order. A test checks it matches
  `symptom_vocab.json`.
- **The model is loaded once, not per request.** Loading on every request
  would be slow and is against the project's coding rules. If the file is
  missing, the app still starts: managers see a red banner explaining how to
  train the model, technicians see "temporarily unavailable", and nothing is
  saved.

---

## 4. Why each design choice was made

### 4.1 Component-to-fault mapping

**What:** NHTSA components are paths, e.g.
`ENGINE AND ENGINE COOLING:COOLING SYSTEM:RADIATOR ASSEMBLY`. A commented rule
list maps them to our 8 categories (e.g. `SERVICE BRAKES*` → Brakes,
`POWER TRAIN*` → Transmission). The old `ENGINE AND ENGINE COOLING` group is
split by searching the rest of the path for COOLING → Cooling, EXHAUST →
Exhaust, ENGINE → Engine. Air bags, seat belts, structure, driver-assistance
(ADAS) and "unknown" are deliberately not mapped.

**Why:**
- The component field is chosen by the owner, independently of the text we
  extract symptoms from, so the label and the features come from *different
  fields*. That keeps the labelling from being circular.
- Only the part *after* the group name is searched, because the group name
  itself contains the word COOLING. This also keeps
  `POWER TRAIN:...:COOLING UNIT AND LINES` (a transmission cooler) as
  Transmission.
- A bare `ENGINE AND ENGINE COOLING` with no sub-path is ambiguous (engine or
  cooling?), so it is dropped rather than guessed.
- A complaint can name several components. If they map to different
  categories, there is no single correct label, so the complaint is dropped
  (121,863 complaints). Each training row therefore has exactly one label.

**Why model year 2005+, not 2015+:** the first version used 2015+ and found
only 72 Cooling complaints, because modern NHTSA records usually give only the
top-level component. Older records name sub-components far more often, so
widening to 2005+ raised Cooling to 465 and Exhaust to 634.

### 4.2 Keyword symptom rules

**What:** each symptom has a rule in `symptom_keywords.json`: a list of
groups; a group matches when *all* its terms appear; the symptom is present
if *any* group matches. A trailing `*` means "any word ending" (`squeal*`
matches squealing). Optional `ignore` phrases are removed first to avoid known
false matches (e.g. "lost power steering" must not count as "loss of engine
power"; "pulled over" must not count as "vehicle pulls to one side").

**Why:**
- **Transparent and explainable.** Every symptom decision can be traced to a
  readable rule, which matters for a viva and for a workshop tool. A black-box
  text model would be harder to justify.
- **Matches the app.** The app collects symptoms as checkboxes, so the model
  must learn from the same 27 yes/no features, not from raw text.
- **Editable.** Rules live in JSON, not code, so they can be improved without
  programming.

**Trade-off:** keyword rules miss paraphrases and can misfire. Complaints with
no detected symptom are dropped (most of them), and 83% of the remaining
complaints have exactly one symptom. That sparsity is the main reason accuracy
is limited (see §6).

### 4.3 The 3,000-per-class cap

**What:** after filtering, classes ranged from 46,945 (Engine) to 465
(Cooling). Each class is randomly sampled down to at most 3,000 complaints
(random_state=42); smaller classes are kept whole. Result: six classes of
3,000, Exhaust 634, Cooling 465 — 19,099 rows.

**Why:**
- Without a cap, Engine alone would be 31% of the data and the model would
  lean heavily towards it.
- The first plan ("no class more than 3× the smallest") would have cut every
  class to 1,395 because Cooling is so small, throwing away most of the useful
  data. A fixed cap keeps plenty of examples of the big classes.
- The remaining imbalance (3,000 vs 465, about 6.5×) is handled by class
  weights during training instead of by deleting more data.
- It also keeps training fast (about 70 seconds for all models).

### 4.4 Class weights

**What:** `class_weight="balanced"` makes mistakes on rare classes cost more
in training, in proportion to how rare they are. For Logistic Regression it
was put in the grid (`None` vs `"balanced"`) and cross-validation chose
`"balanced"` (CV macro-F1 0.553 vs 0.544).

**Effect on the small classes (test set):**

| class_weight | Cooling precision / recall | Exhaust precision / recall | Test macro-F1 |
|---|---|---|---|
| None | 0.441 / 0.161 | 0.550 / 0.173 | 0.552 |
| **balanced** | 0.203 / 0.581 | 0.146 / 0.654 | 0.546 |

**How to explain it:** balancing makes the model find most real Cooling and
Exhaust faults (recall roughly 4× higher), at the cost of suggesting them more
often when they are wrong (lower precision). For a decision-support tool that
shows a top-3 list, missing a real cooling fault is worse than listing it as a
possibility, so higher recall is the right trade. The test set slightly
preferred `None`, but the choice correctly follows cross-validation, not the
test set.

### 4.5 The tie-break rule

**What:** scores were compared on 5-fold cross-validation macro-F1. Any model
within **0.005** of the best counts as tied, and the **simplest** tied model
wins (order: Logistic Regression → Decision Tree → KNN → Random Forest
(leaf≥5) → Random Forest).

| Model | CV macro-F1 | Test macro-F1 | Test top-3 |
|---|---|---|---|
| Majority baseline | 0.034 | 0.034 | 0.471 |
| **Logistic Regression** | 0.553 | 0.546 | 0.841 |
| Decision Tree | 0.552 | 0.544 | 0.838 |
| Random Forest | 0.554 | 0.546 | 0.842 |
| Random Forest (leaf≥5) | 0.549 | 0.543 | 0.838 |
| KNN (Hamming, k=31) | 0.549 | 0.537 | 0.837 |

**Why:**
- All five real models are within 0.005 of each other, which is smaller than
  the normal variation between CV folds. The data (mostly single symptoms)
  limits every model equally, so "best by 0.001" is noise, not evidence.
- When accuracy is tied, the simpler model is preferred (Occam's razor; the
  same idea as the "one-standard-error rule"). It is easier to explain, less
  likely to overfit and much smaller (2.7 KB vs 5 MB).
- A concrete failure showed why: the fully grown Random Forest predicted
  **Cooling 75%** for "gear slipping + red fluid leak", because exactly one of
  the four training complaints with that pair was a Cooling complaint and
  class weighting made it count about 6× more. Logistic Regression gives
  **Transmission 96%**.
- Logistic Regression's coefficients give *per-fault* explanations ("which
  selected symptoms pushed towards Brakes"), which tree importances cannot.
- The winner is chosen on CV, never on the test set, so the test scores stay
  an honest estimate.

### 4.6 The calibration rule

**What:** the winner was also wrapped in `CalibratedClassifierCV`
(sigmoid, 5-fold), which adjusts probabilities so that "70%" means right about
70% of the time. Both versions were compared on the test set, and the
calibrated one ships **only if it is better on both log loss and Brier
score**.

| Model | Log loss | Brier | Macro-F1 | Cooling recall |
|---|---|---|---|---|
| **LR (uncalibrated)** | 1.1692 | **0.5123** | **0.546** | 0.581 |
| LR (calibrated) | **1.1597** | 0.5176 | 0.523 | 0.000 |

**Why:**
- The two probability measures disagreed (calibrated was slightly better on
  log loss, worse on Brier), so there was no clear improvement.
- Calibration re-learns the real class frequencies, which undoes the class
  balancing: the calibrated model **never ranked Cooling first** (recall 0).
  Shipping it would have made one fault category effectively invisible.
- Requiring a win on both measures is a conservative, explainable rule: only
  change the shipped model when the evidence agrees.
- The code still supports a calibrated model if a future run qualifies; the
  contributing symptoms then use the LR coefficients averaged across the
  calibration folds.

### 4.7 The 40% low-confidence threshold

**What:** if the top probability is below 40%, the result page shows: "Low
confidence: these symptoms are common to several faults. Add more symptoms if
possible."

**Why 40%:** with 8 classes, a blind guess is 12.5%, and a top answer below
40% means the model thinks it is more likely *wrong* than right. The test set
confirms the cut-off is meaningful:

| Top probability | Share of test complaints | Top-1 correct | Top-3 correct |
|---|---|---|---|
| below 40% | 31% | **25%** | 69% |
| 40-60% | 18% | 44% | 77% |
| 60-80% | 9% | 63% | 91% |
| 80% and above | 42% | **91%** | 97% |

So below 40% the top answer is right only a quarter of the time, and the
honest advice is to gather more symptoms. (The threshold was set as a rule of
thumb first; these figures check it rather than tune it, so it was not fitted
to the test set.) The typical trigger is a single vague symptom such as the
check-engine light, which appears under almost every fault.

**"<1%" instead of 0%:** a logistic model never gives exactly zero, and
showing "0%" would wrongly suggest a fault is impossible.

---

## 5. Results to quote

- Data: 2,261,996 raw rows → **19,099** training complaints, 27 symptoms, 8 faults.
- Shipped model: **Logistic Regression**, `C=10`, `class_weight="balanced"`, uncalibrated.
- Test (3,820 complaints): accuracy **0.594**, macro-F1 **0.546**, top-3 accuracy **0.841**.
- Baseline: accuracy 0.157, macro-F1 0.034, top-3 0.471.
- Best classes: Brakes F1 0.858, Steering & Suspension 0.748. Weakest: Exhaust 0.239, Cooling 0.301.
- Most useful symptoms (permutation importance): strong fuel smell, dim
  lights / intermittent electrical faults, soft or spongy brake pedal.

---

## 6. Limitations (say these before the examiner does)

1. **Sparse features.** 83% of training complaints have exactly one detected
   symptom, so many look identical to the model but have different labels.
   This caps every model at about 0.55 macro-F1.
2. **Label noise.** Owners choose the component themselves and can be wrong.
3. **Keyword rules are not validated.** Their precision has not been measured
   against hand-labelled complaints. Future work: hand-check a random sample of
   100 complaints.
4. **US data, Omani workshop.** NHTSA complaints are about US-market vehicles
   and are safety-related; a workshop's everyday faults may differ.
5. **Low precision for Cooling and Exhaust** is the deliberate price of high
   recall from class weighting.

---

## 7. The five questions an examiner is most likely to ask

### Q1. "Your model is only right 59% of the time. Is it actually useful?"

Yes, for its purpose. It is decision support, not an automatic diagnosis: it
shows three candidates and the technician confirms the fault. The right fault
is in the top 3 for **84%** of unseen complaints, against 47% for the baseline,
and the exact fault is right 59% of the time against 16%. When the model is
confident (80%+, which is 42% of complaints) it is right **91%** of the time,
and when it is not (below 40%) the page says so and asks for more symptoms.
The ceiling comes from the data: 83% of complaints have only one symptom, and
all five model types hit the same ~0.55 macro-F1, which shows the limit is the
information in the symptoms, not the choice of algorithm.

### Q2. "Random Forest scored highest. Why did you ship Logistic Regression?"

Because the scores were tied. The top five models were within 0.005 CV
macro-F1 of each other, which is inside normal fold-to-fold variation, so the
0.001 lead was noise. My pre-stated rule picks the simplest model in a tie.
That was not just a preference: the Random Forest memorised a single training
row and predicted Cooling 75% for transmission symptoms, while Logistic
Regression predicted Transmission 96%. Logistic Regression is also 2.7 KB
instead of 5 MB, and its coefficients explain each prediction per fault, which
I use for the "symptoms that weighed most" list.

### Q3. "How did you make sure your results aren't inflated by data leakage?"

- The 80/20 split is stratified and made **before** any tuning; the test set
  is used once, at the end.
- All tuning (GridSearchCV) and model selection use 5-fold CV on the
  training set only.
- Rows are merged per complaint (ODINO) **before** the split, so the same
  complaint can never be in both train and test.
- The label comes from the component field and the features from the text
  field, so the label is not built from the features.
- `random_state=42` everywhere, so every number can be reproduced.

### Q4. "Why use class weights, and why didn't you calibrate the probabilities?"

Cooling and Exhaust have 465 and 634 examples against 3,000 for the big
classes. Without weights the model almost never predicts them (recall 0.16
and 0.17); with balanced weights recall rises to 0.58 and 0.65. Precision
drops, but in a top-3 decision-support list, missing a real fault is worse
than suggesting a possible one, and cross-validation chose balanced weights
on macro-F1. I did test calibration: it improved log loss slightly but made
the Brier score worse, and it undid the balancing so the model never ranked
Cooling first. My rule ships calibration only if it wins on both measures,
so I kept the uncalibrated model. The trade-off is that the probabilities of
the rare classes are somewhat inflated, which the low-confidence notice helps
cover.

### Q5. "How do you know your symptom keywords and fault labels are correct?"

The rules are deliberately transparent: every symptom decision can be traced
to a readable rule in `symptom_keywords.json`, with `ignore` phrases for known
false matches such as "lost power steering". The component mapping is a
commented list, and ambiguous cases (a bare "engine and engine cooling", or
complaints spanning two categories) are dropped rather than guessed. What I
have *not* done is measure the rules' precision against hand-labelled data,
and owner-chosen components contain some label noise. That is my main
limitation, and the next step would be to hand-check a random sample of about
100 complaints and refine the rules. Because the rules are in JSON, the
dataset can then be rebuilt and the model retrained with two commands.


---

## 10. December 2026 retrain on the newer NHTSA file

**Why:** NHTSA republishes the complaints file daily. The November download was
six weeks old, and newer complaints cover 2025 to 2027 vehicles.

**What was run** (the same two commands, nothing else changed except the guard below):
`python ml/prepare_diagnosis_data.py` then `python ml/train_diagnosis.py`.
The November file is kept as `ml/data/raw/FLAT_CMPL_2026-11-01.zip`.

| | November 2026 | December 2026 |
|---|---|---|
| Raw rows in the NHTSA file | 2,261,996 | 2,277,123 |
| Training complaints after the 3,000 cap | 19,099 | 19,107 |
| Train / test | 15,279 / 3,820 | 15,285 / 3,822 |
| Winning model | Logistic Regression (uncalibrated) | Logistic Regression (uncalibrated) |
| CV macro-F1 | 0.553 | 0.556 |
| Test accuracy | 0.594 | 0.592 |
| Test macro-F1 | 0.546 | 0.546 |
| **Top-3 accuracy** | **0.841** | **0.850** |
| Cooling recall / F1 | 0.581 / 0.301 | 0.581 / 0.299 |
| Exhaust recall / F1 | 0.654 / 0.239 | 0.651 / 0.220 |

The results are essentially the same; top-3 accuracy is up 0.9 points. The test
set is not identical (the random cap picks a slightly different sample from the
larger file), so on the December test set I also scored the November model: macro-F1
0.547 and top-3 0.849. That is about equal, and slightly flattering to November,
because some of those test complaints may have been in its training sample.

**The calibration guard (a real lesson):** the first December run shipped the
*calibrated* model, because the rule was "calibrated ships if it is better on both
log loss and Brier score", and it was (1.135 vs 1.154, 0.506 vs 0.508). But it never
predicted Cooling (recall 0.000) and put Exhaust in its top 3 only 35% of the time.
Sigmoid calibration is fitted one fault at a time, so it pulls rare faults back
towards their small share of the data and undoes `class_weight="balanced"`.
Slightly better probabilities are no use if a fault disappears, so the rule now
also requires that calibration does not lower test macro-F1 (0.535 < 0.546 here).
With the guard the uncalibrated model ships, as it did in November; the guard
would not have changed the November result.

**Likely viva question:** *"You changed the selection rule after seeing the test
results. Isn't that tuning on the test set?"* Answer: yes, it was prompted by the
test results, so I say so openly. The guard does not pick between model types or
hyperparameters; it only stops a post-processing step that destroys a class, and
it chose the same model as the November rule did. A cleaner design would compare
calibration with cross-validation on the training set only; that is listed as future work.

The vehicle dropdowns were rebuilt from the same file (907 models across 37 makes, was 898).
