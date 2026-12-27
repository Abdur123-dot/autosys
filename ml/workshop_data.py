"""Add the workshop's own confirmed diagnoses to the diagnosis training data.

This closes the learning loop of the project:

    technician confirms a fault -> flask export-confirmed -> ml/train_diagnosis.py

The rules, and why:
    1. At least MIN_WORKSHOP_DIAGNOSES (config.py) confirmed cases are needed.
       A handful of cases would add noise, and could not be tested.
    2. Workshop cases NEVER enter the NHTSA test set, so the scores of every
       model version are measured on the same 3,822 complaints.
    3. The newest 20% of the workshop cases are held back as a second test set.
       The split is by date, not random: the model is trained on the past and
       tested on later jobs, as it would be used.
    4. Each workshop case counts WORKSHOP_WEIGHT times as much as a complaint.
       A technician who repaired the car gives a more reliable label than a
       keyword rule, and without a weight a few hundred cases would vanish
       among 15,000 complaints.
    5. The updated model is used only if it is no worse on BOTH tests (see
       decide()). Otherwise the NHTSA-only model is kept.

Known limit: the technician sees the prediction before confirming, so the
labels lean towards what the model already says (confirmation bias).
"""
import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.metrics import f1_score
from sklearn.utils.validation import has_fit_parameter

WORKSHOP_WEIGHT = 5
HOLDOUT_SHARE = 0.2
MACRO_F1_TOLERANCE = 0.005  # same size as TIE_TOLERANCE: smaller drops are noise


def load_workshop(path, codes, faults):
    """Read the `flask export-confirmed` file, oldest case first.

    Rows that cannot be used are dropped: an unknown fault, or no symptoms.

    Returns:
        (DataFrame with created_at, fault and one bool column per symptom,
         number of rows dropped). Empty if the file does not exist.
    """
    columns = ["created_at", "fault", *codes]
    if not path.exists():
        return pd.DataFrame(columns=columns), 0
    df = pd.read_csv(path)
    missing = set(columns) - set(df.columns)
    if missing:
        raise SystemExit(f"{path} is missing columns {sorted(missing)}: run flask export-confirmed again.")
    df[codes] = df[codes].astype(bool)
    usable = df["fault"].isin(set(faults)) & df[codes].any(axis=1)
    kept = df.loc[usable, columns].sort_values("created_at", kind="stable").reset_index(drop=True)
    return kept, int((~usable).sum())


def split_by_time(df, share=HOLDOUT_SHARE):
    """(older cases for training, newest `share` for testing). df must be oldest first."""
    n_holdout = max(1, round(len(df) * share))
    return df.iloc[:-n_holdout], df.iloc[-n_holdout:]


def top3_share(model, X, y):
    """Share of cases whose true fault is among the model's three best guesses."""
    best = np.argsort(-model.predict_proba(X), axis=1)[:, :3]
    return float(np.mean([truth in model.classes_[row] for truth, row in zip(y, best)]))


def decide(before, after):
    """Use the updated model? Only if it is no worse on both test sets."""
    return (after["nhtsa_macro_f1"] >= before["nhtsa_macro_f1"] - MACRO_F1_TOLERANCE
            and after["workshop_top3"] >= before["workshop_top3"])


def add_workshop(base, X_train, y_train, X_test, y_test, workshop, codes, min_rows, dropped=0):
    """Refit `base` with the workshop cases added and keep the better model.

    Args:
        base: the chosen model, already fitted on the NHTSA training set.
        workshop: DataFrame from load_workshop().

    Returns:
        (model, X_train, y_train, sample_weight, report). When the workshop
        cases are not used, the inputs come back unchanged with weight None.
        `report` is a dict for diagnosis_metrics.json.
    """
    report = {"available": len(workshop), "dropped": dropped, "minimum": min_rows, "used": False}
    unchanged = (base, X_train, y_train, None)
    if len(workshop) < min_rows:
        report["reason"] = f"{len(workshop)} confirmed diagnoses, {min_rows} needed"
        return *unchanged, report

    older, newest = split_by_time(workshop)
    X_new, y_new = newest[codes].to_numpy(dtype=bool), newest["fault"].to_numpy()
    X_all = np.vstack([X_train, older[codes].to_numpy(dtype=bool)])
    y_all = np.concatenate([y_train, older["fault"].to_numpy()])
    # KNN has no sample weights: there each workshop case simply counts once.
    weight = None
    if has_fit_parameter(base, "sample_weight"):
        weight = np.concatenate([np.ones(len(y_train)), np.full(len(older), float(WORKSHOP_WEIGHT))])
    updated = clone(base)
    updated.fit(X_all, y_all, **({} if weight is None else {"sample_weight": weight}))

    def scores(model):
        return {"nhtsa_macro_f1": round(float(f1_score(y_test, model.predict(X_test), average="macro",
                                                       zero_division=0)), 4),
                "workshop_top3": round(top3_share(model, X_new, y_new), 4)}

    before, after = scores(base), scores(updated)
    report.update({"train_rows": len(older), "holdout_rows": len(newest),
                   "weight": WORKSHOP_WEIGHT if weight is not None else 1,
                   "before": before, "after": after, "used": bool(decide(before, after))})
    if not report["used"]:
        report["reason"] = "the updated model was worse on at least one test"
        return *unchanged, report
    report["reason"] = "no worse on both tests"
    return updated, X_all, y_all, weight, report
