# Viva notes: December 2026 improvements

What changed after Sprint F, why, and how to defend it.

## 1. The model can learn from the workshop

**The loop:** technician confirms a fault → `flask export-confirmed` → `python ml/train_diagnosis.py`.
Until now the export existed but training ignored it.

| File | Role |
|---|---|
| `ml/workshop_data.py` | Reads the export, splits it by date, refits the model, decides whether to keep it. |
| `app/models.py` | `Diagnosis.is_demo` marks rows made by `flask seed-demo`. |
| `app/services/schema.py` | Adds that column to databases made before it existed. |
| `/admin/models` | Shows how many confirmed diagnoses have been collected, out of the 100 needed. |

**The rules**
- At least 100 confirmed diagnoses are needed (`MIN_WORKSHOP_DIAGNOSES` in `config.py`).
- They join the training set only. The NHTSA test set never changes, so versions stay comparable.
- The newest 20% are held back as a second test: train on the past, test on later jobs.
- Each counts 5 times as much as a complaint, because a technician who repaired the car
  gives a better label than a keyword rule. The 5 is a judgement, not a tuned value.
- The updated model is used only if NHTSA macro-F1 drops by no more than 0.005 **and**
  top-3 accuracy on the held-back workshop cases does not drop.

**State today:** there are no real confirmed diagnoses yet, so the shipped model is trained on NHTSA
data only. The code path was tested with a simulated file, not with real workshop data.

**"Why not train on the demo diagnoses?"** They are copies of NHTSA complaints, and some of those are
in the test set. Training on them would leak test answers and make the score look better than it is.

**"Is there a weakness?"** Yes: the technician sees the prediction before confirming, so the labels lean
towards the model (confirmation bias). With only 20 held-back cases, the second test is also rough.

## 2. Better balance for the rare faults

**The problem:** with `class_weight="balanced"` the model named Cooling and Exhaust far too often
(precision 0.20 and 0.13).

**What was tried**, by cross-validation on the training set only:

| Idea | CV macro-F1 | Decision |
|---|---|---|
| Before | 0.556 | |
| 9 extra symptoms (sweet smell, fan noise, exhaust smell in the cabin, ...) | 0.557 | No: too rare in the text to help |
| 664 extra Cooling and Exhaust complaints that also name another system | 0.552 | No: the labels are noisy |
| **Square root of the balanced weights** | **0.577** | **Yes** |

**Result on the same 3,822 test complaints:**

| | Balanced (before) | Square root (now) |
|---|---|---|
| Accuracy (first choice) | 0.592 | **0.634** |
| Macro-F1 | 0.546 | **0.577** |
| Top-3 accuracy | 0.850 | **0.855** |
| Cooling precision / recall / F1 | 0.20 / 0.58 / 0.30 | 0.23 / 0.53 / **0.32** |
| Exhaust precision / recall / F1 | 0.13 / **0.65** / 0.22 | 0.42 / 0.28 / **0.34** |

**The cost, said openly:** Exhaust is now the *first* choice for 28% of real exhaust faults, down from
65%. When the model does say Exhaust it is right 42% of the time instead of 13%.
Cooling and Exhaust are still the weakest faults. The limit is the data: most complaints
mention a single, general symptom.

**"Did you tune on the test set?"** No. The weighting was chosen by cross-validation on the training
set; the test scores above were only read afterwards.

## 3. Notes and scan codes

The new diagnosis page has an optional step: type what you noticed, enter OBD-II codes, press **Find symptoms**.

| File | Role |
|---|---|
| `app/services/symptom_text.py` | The keyword rules, now shared by the app and `ml/prepare_diagnosis_data.py`. |
| `app/services/obd.py` | Reads codes, explains them, says which fault group they point to. |
| `app/data/obd_codes.json` | 98 generic codes in our own words. Edit it to add more. |
| `diagnoses.obd_codes` | The codes saved with a diagnosis (new column, added at startup). |

**How it works**
- Notes are read with the *same* rules that built the training data, so the app and the model agree on
  what a phrase means. Moving the rules changed nothing: 3,000 sampled training rows came out identical.
- The matches are only ticked. The technician checks them and runs the diagnosis.
- Notes are never saved, because free text could hold a customer's name. A test checks the whole database for this.
- Codes are saved and shown beside the prediction ("Agrees with top match", "Not in the top 3").

**"Why don't the codes change the prediction?"** The model was trained on symptoms. Only 638 of the 19,107
training complaints mention a code, too few to learn from. Mixing in hand-made weights would make the
percentages meaningless, so codes are shown as separate evidence.

**"Is the code table right?"** The fault group for each code is my judgement, not a standard. Compared with the
fault that owners reported, it agreed in 68% of the 380 mentions it covers: Transmission 90%, Fuel System 81%,
Engine 65%, Exhaust 34%, Cooling 18% (only 11 cases). Owners' labels are noisy too: many file a catalytic
converter code under Engine. A mechanic should review the table before real use.

**Known limits:** the rules read English only and do not understand "no" ("no coolant leak" ticks the leak).

## 4. Phone layout

A technician works at the car, so below 768px wide:
- tables become one card per part or diagnosis (`.table-stack` in `app.css`), with no sideways scrolling. The
  column headings are hidden, so each cell carries its own `data-label`; a test checks none is missing;
- a tab bar at the bottom opens Home, Diagnose, History and Parts;
- on the new diagnosis page, **Run diagnosis** stays at the bottom while the symptoms scroll.

It is the same HTML on every device and only the CSS changes, so there is no separate mobile site to maintain.
Checked at 375px in the browser's phone view, **not** on a real phone in a workshop.

## 5. Arabic interface

The button in the navbar switches between English and Arabic, right to left.

| File | Role |
|---|---|
| `app/services/translation.py` | `t("English text")` returns the Arabic, or the English if there is none. |
| `app/data/ar.json` | The dictionary: English text → Arabic text. |
| `tests/test_arabic.py` | Opens every technician page in Arabic and fails if any text has no translation. |

- **Why no library (Flask-Babel)?** One dictionary file and one small function are enough for two languages,
  easy to explain, and add no dependency.
- **Right to left:** Bootstrap has an official RTL stylesheet; `app.css` covers the rest.
- **Only the display is translated.** The database keeps the English names, so the model, exports and
  forecasts are the same in both languages.
- **What stays English:** pages only managers see (dashboard, forecast, models, stock movements), which say so
  in Arabic; the public site; part names; scan code descriptions; CSV exports.
- **Notes must be typed in English**, because the keyword rules come from English complaints.

**Known limit:** the Arabic was written with an AI assistant and has not been checked by a native speaker.
A Gulf mechanic should review the workshop terms before real use.

**A security fix made on the way:** the "go back to this page" check accepted `/\site.com`, which browsers read
as another website. `is_local_path()` now rejects it for both sign in and the language button.
