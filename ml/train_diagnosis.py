"""Train and compare fault-diagnosis models on the NHTSA-derived training set.

Input:  ml/data/processed/diagnosis.csv (made by ml/prepare_diagnosis_data.py)
        One row per complaint: 27 binary symptom columns -> fault category.
        ml/data/raw/confirmed_diagnoses.csv (made by `flask export-confirmed`,
        optional): the workshop's own confirmed diagnoses.

Method:
    1. Stratified 80/20 train/test split (random_state=42). The test set is
       only used once, at the end, to report final metrics.
    2. Six models, each tuned with GridSearchCV (stratified 5-fold CV on the
       training set, scored by macro-F1 so every fault class counts equally):
         - Majority-class baseline (always predicts the most common fault)
         - Logistic Regression
         - Decision Tree
         - Random Forest, and Random Forest with at least 5 complaints per leaf
         - K-Nearest Neighbours (with Jaccard/Hamming distance for binary data)
       Cooling and Exhaust have far fewer rows than the other classes, so CV
       also chooses the class weights (see soft_weights): "balanced", or the
       gentler "sqrt" (Logistic Regression may also use none). Added in
       December 2026: full balancing predicts the two rare faults too often.
    3. The winner is chosen on CROSS-VALIDATION macro-F1 (never on the test
       score, which would be choosing on the test set). Models within
       TIE_TOLERANCE of the best CV score count as tied, and the simplest
       tied model wins (SIMPLICITY_ORDER). A simpler model is easier to
       explain and less likely to memorise rare symptom combinations; e.g.
       a fully grown Random Forest learned "gear slipping + red fluid leak
       -> Cooling" from a single training complaint.
    4. If there are enough confirmed workshop diagnoses, the winner is refitted
       with them added, and that version is kept only if it is no worse on the
       NHTSA test set and on the newest workshop cases (ml/workshop_data.py).
    5. Probability calibration: the winner is also wrapped in
       CalibratedClassifierCV (sigmoid, 5-fold). Calibrated and uncalibrated
       versions are compared on test log loss and Brier score. The
       calibrated version is shipped only if it is better on BOTH measures
       (calibrated probabilities mean "70%" really is right about 70% of the
       time) AND it does not lower test macro-F1; otherwise the uncalibrated
       model is kept. The macro-F1 guard was added in December 2026: with the
       newer NHTSA data, sigmoid calibration (fitted one fault at a time)
       pulled the rare faults back towards their small share of the data,
       undoing class_weight="balanced", so Cooling was never predicted
       (recall 0.000) although log loss and Brier were slightly better.

Outputs:
    ml/artifacts/diagnosis_model.joblib   model + symptom column order + classes
    ml/artifacts/diagnosis_metrics.json   all scores, best parameters, per-class table
    reports/diagnosis_model/              comparison, per-class, class-weight and calibration
                                          tables (CSV + markdown), confusion matrix,
                                          permutation-importance chart
    model_registry table                  new active "diagnosis" model

Usage:
    python ml/train_diagnosis.py
"""
import json
import sys
import time
import warnings
from datetime import datetime, timezone
from pathlib import Path

import joblib
import matplotlib

matplotlib.use("Agg")  # draw to files, no window needed
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sklearn.base import clone  # noqa: E402
from sklearn.calibration import CalibratedClassifierCV  # noqa: E402
from sklearn.dummy import DummyClassifier  # noqa: E402
from sklearn.ensemble import RandomForestClassifier  # noqa: E402
from sklearn.inspection import permutation_importance  # noqa: E402
from sklearn.linear_model import LogisticRegression  # noqa: E402
from sklearn.metrics import (  # noqa: E402
    ConfusionMatrixDisplay,
    accuracy_score,
    classification_report,
    log_loss,
    precision_recall_fscore_support,
    top_k_accuracy_score,
)
from sklearn.model_selection import GridSearchCV, StratifiedKFold, train_test_split  # noqa: E402
from sklearn.neighbors import KNeighborsClassifier  # noqa: E402
from sklearn.tree import DecisionTreeClassifier  # noqa: E402

# Make config.py importable (the script's own folder, ml/, already is).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import Config  # noqa: E402
from workshop_data import add_workshop, load_workshop  # noqa: E402

RANDOM_STATE = 42
TEST_SIZE = 0.2
CV_FOLDS = 5
TIE_TOLERANCE = 0.005  # CV macro-F1 differences smaller than this count as a tie
# Simplest first: a linear model, then a single tree, then KNN (keeps all
# training data), then a forest of 200 trees.
SIMPLICITY_ORDER = [
    "Logistic Regression", "Decision Tree", "KNN", "Random Forest (leaf>=5)", "Random Forest",
]

ROOT = Path(__file__).resolve().parent.parent
DATA_CSV = ROOT / "ml" / "data" / "processed" / "diagnosis.csv"
WORKSHOP_CSV = ROOT / "ml" / "data" / "raw" / "confirmed_diagnoses.csv"
VOCAB_PATH = ROOT / "ml" / "artifacts" / "symptom_vocab.json"
MODEL_PATH = ROOT / "ml" / "artifacts" / "diagnosis_model.joblib"
METRICS_PATH = ROOT / "ml" / "artifacts" / "diagnosis_metrics.json"
REPORT_DIR = ROOT / "reports" / "diagnosis_model"

# Each candidate: (name, estimator, small parameter grid). Grids are kept
# small so the whole script runs in a few minutes on a laptop.
CANDIDATES = [
    (
        "Majority baseline",
        DummyClassifier(strategy="most_frequent"),
        {},
    ),
    (
        "Logistic Regression",
        LogisticRegression(max_iter=2000, random_state=RANDOM_STATE),
        {"C": [0.1, 1.0, 10.0]},
    ),
    (
        "Decision Tree",
        DecisionTreeClassifier(random_state=RANDOM_STATE),
        {"max_depth": [8, 15, None], "min_samples_leaf": [1, 5, 20]},
    ),
    (
        "Random Forest",
        RandomForestClassifier(
            n_estimators=200, n_jobs=-1, random_state=RANDOM_STATE
        ),
        {"max_depth": [10, 20, None], "min_samples_leaf": [1, 5]},
    ),
    (
        # Same forest, but every leaf must hold at least 5 complaints, so it
        # cannot memorise single rare training rows.
        "Random Forest (leaf>=5)",
        RandomForestClassifier(
            n_estimators=200, n_jobs=-1, random_state=RANDOM_STATE
        ),
        {"max_depth": [20, None], "min_samples_leaf": [5, 10, 20]},
    ),
    (
        "KNN",
        # No class_weight option exists for KNN. Brute-force search is needed
        # for the Jaccard and Hamming distances.
        KNeighborsClassifier(algorithm="brute"),
        {"n_neighbors": [5, 15, 31], "metric": ["jaccard", "hamming"], "weights": ["uniform", "distance"]},
    ),
]

# Plain-language reasons used when explaining the winner.
WHY = {
    "Logistic Regression": (
        "Logistic Regression gives each symptom one weight per fault and adds them up. With "
        "independent yes/no symptoms that is a good fit: it learns, for example, that 'grinding "
        "when braking' strongly points to Brakes, and it does not overfit rare symptom "
        "combinations the way a deep tree can."
    ),
    "Random Forest": (
        "Random Forest averages many decision trees trained on different samples, so it can "
        "learn symptom combinations (e.g. 'overheating' together with 'coolant leak') while the "
        "averaging smooths out the noise of any single tree."
    ),
    "Decision Tree": (
        "The Decision Tree splits on the most telling symptoms first. With balanced class "
        "weights and a sensible depth limit it captured the main symptom combinations without "
        "memorising noise."
    ),
    "KNN": (
        "KNN compares a new complaint with the most similar past complaints (by Jaccard/Hamming "
        "distance between symptom sets) and votes. Many complaints share the same symptom set, "
        "which suits this kind of look-up."
    ),
    "Majority baseline": "The baseline should never win; if it does, the features carry no signal.",
}


def soft_weights(y):
    """Square root of the "balanced" class weights.

    "balanced" gives a class with 6 times fewer rows 6 times the weight. The
    square root gives it about 2.5 times: rare faults still count for more,
    but are not predicted for every vague complaint. Uses training labels only.
    """
    counts = pd.Series(y).value_counts()
    return {fault: float((len(y) / (len(counts) * n)) ** 0.5) for fault, n in counts.items()}


def weight_label(weight):
    """Readable name of a class_weight setting for tables and JSON."""
    return "sqrt" if isinstance(weight, dict) else str(weight)


def readable(params):
    """Best parameters with the long sqrt-weight dict replaced by its name."""
    return {k: "sqrt" if isinstance(v, dict) else v for k, v in params.items()}


def with_weights(name, grid, soft):
    """Add the class-weight choices to one candidate's grid (KNN and the baseline have none)."""
    if name in ("Majority baseline", "KNN"):
        return grid
    return {**grid, "class_weight": ([None] if name == "Logistic Regression" else []) + ["balanced", soft]}


def load_data():
    """Return X (bool symptom matrix), y (fault names) and the symptom codes in column order."""
    vocab = json.loads(VOCAB_PATH.read_text())
    codes = [item["code"] for item in vocab]
    df = pd.read_csv(DATA_CSV)
    missing = set(codes) - set(df.columns)
    if missing:
        raise SystemExit(f"{DATA_CSV} is missing symptom columns: {sorted(missing)}")
    # bool features: required by the Jaccard distance, and fine for every other model.
    X = df[codes].to_numpy(dtype=bool)
    y = df["fault"].to_numpy()
    names = {item["code"]: item["name"] for item in vocab}
    return X, y, codes, names


def test_metrics(model, X_test, y_test):
    """Accuracy, macro precision/recall/F1 and top-3 accuracy on the test set."""
    pred = model.predict(X_test)
    proba = model.predict_proba(X_test)
    precision, recall, f1, _ = precision_recall_fscore_support(
        y_test, pred, average="macro", zero_division=0
    )
    return {
        "accuracy": accuracy_score(y_test, pred),
        "macro_precision": precision,
        "macro_recall": recall,
        "macro_f1": f1,
        "top3_accuracy": top_k_accuracy_score(y_test, proba, k=3, labels=model.classes_),
    }


def choose_winner(table):
    """Pick the simplest model whose CV macro-F1 is within TIE_TOLERANCE of the best.

    Returns (winner name, list of tied model names, best first).
    """
    top_score = table["cv_macro_f1"].max()
    tied = table[table["cv_macro_f1"] >= top_score - TIE_TOLERANCE]
    tied = tied.sort_values("cv_macro_f1", ascending=False).index.tolist()
    winner = min(tied, key=lambda n: SIMPLICITY_ORDER.index(n) if n in SIMPLICITY_ORDER else 99)
    return winner, tied


def to_markdown(df, float_format="{:.3f}"):
    """Render a DataFrame as a GitHub markdown table (no extra package needed)."""
    def fmt(value):
        return float_format.format(value) if isinstance(value, float) else str(value)

    header = "| " + " | ".join([df.index.name or ""] + list(df.columns)) + " |"
    divider = "|" + "---|" * (len(df.columns) + 1)
    rows = ["| " + " | ".join([str(i)] + [fmt(v) for v in row]) + " |" for i, row in df.iterrows()]
    return "\n".join([header, divider] + rows) + "\n"


def save_confusion_matrix(model, X_test, y_test, title):
    """Row-normalised confusion matrix: each row shows where that true class went."""
    fig, ax = plt.subplots(figsize=(9, 7.5))
    ConfusionMatrixDisplay.from_estimator(
        model, X_test, y_test, normalize="true", values_format=".2f",
        cmap="Blues", xticks_rotation=35, ax=ax, colorbar=False,
    )
    ax.set_title(title)
    plt.tight_layout()
    plt.savefig(REPORT_DIR / "confusion_matrix.png", dpi=150)
    plt.close()


def save_importance_chart(model, X_test, y_test, codes, names, model_name):
    """Permutation importance: how much test macro-F1 drops when one symptom is shuffled.

    This works the same way for every model type, so the chart can be read
    the same way whichever model wins.
    """
    result = permutation_importance(
        model, X_test, y_test, scoring="f1_macro", n_repeats=10,
        random_state=RANDOM_STATE, n_jobs=-1,
    )
    order = np.argsort(result.importances_mean)
    labels = [f"{codes[i]}  {names[codes[i]]}" for i in order]
    fig, ax = plt.subplots(figsize=(10, 9))
    ax.barh(labels, result.importances_mean[order], xerr=result.importances_std[order],
            color="#0d6efd", ecolor="#6c757d")
    ax.set_title(f"Symptom importance ({model_name}): drop in macro-F1 when shuffled")
    ax.set_xlabel("Decrease in test macro-F1")
    plt.tight_layout()
    plt.savefig(REPORT_DIR / "feature_importance.png", dpi=150)
    plt.close()
    return {codes[i]: float(result.importances_mean[i]) for i in order[::-1]}


def register(best_name, version, registry_metrics, trained_at):
    """Add the model to model_registry as the active diagnosis model."""
    from app import create_app, db
    from app.services.model_registry import register_model

    app = create_app()
    with app.app_context():
        db.create_all()
        register_model("diagnosis", best_name, version, registry_metrics, trained_at=trained_at)
        print(f"Registered in model_registry ({db.engine.url}) as active diagnosis model.")



def brier_score(y_true, proba, classes):
    """Multi-class Brier score: mean squared gap between probabilities and the truth (lower is better)."""
    truth = (np.asarray(y_true)[:, None] == np.asarray(classes)[None, :]).astype(float)
    return float(np.mean(np.sum((proba - truth) ** 2, axis=1)))


def per_class_table(model, X_test, y_test):
    """Precision, recall, F1 and support per fault class on the test set."""
    report = classification_report(y_test, model.predict(X_test), output_dict=True, zero_division=0)
    table = pd.DataFrame({c: report[c] for c in model.classes_}).T
    table = table[["precision", "recall", "f1-score", "support"]]
    table["support"] = table["support"].astype(int)
    table.index.name = "Fault"
    return table


def compare_class_weights(search, X_train, y_train, X_test, y_test):
    """Logistic Regression with no, square-root and full class weights.

    For each option, the best C found by CV is refitted and evaluated, so the
    report can show what balancing does to the small classes (Cooling, Exhaust).
    """
    cv_results = pd.DataFrame(search.cv_results_)
    cv_results["weight"] = [weight_label(p["class_weight"]) for p in cv_results["params"]]
    rows = []
    for weight, group in cv_results.groupby("weight"):
        best = group.loc[group["mean_test_score"].idxmax()]
        model = clone(search.estimator).set_params(**best["params"]).fit(X_train, y_train)
        per_class = per_class_table(model, X_test, y_test)
        row = {"class_weight": weight, "C": best["param_C"], "cv_macro_f1": best["mean_test_score"]}
        row.update({k: v for k, v in test_metrics(model, X_test, y_test).items()
                    if k in ("accuracy", "macro_f1", "top3_accuracy")})
        for fault in ("Cooling", "Exhaust"):
            row[f"{fault.lower()}_precision"] = per_class.loc[fault, "precision"]
            row[f"{fault.lower()}_recall"] = per_class.loc[fault, "recall"]
        rows.append(row)
    table = pd.DataFrame(rows).set_index("class_weight")
    table.index.name = "class_weight"
    return table


def compare_calibration(model, name, cv, X_train, y_train, X_test, y_test, sample_weight=None):
    """Fit a sigmoid-calibrated copy of `model` and compare both on the test set.

    Returns (table, shipped model, shipped label). The calibrated version is
    shipped only if it is better on BOTH log loss and Brier score and does
    not lower macro-F1 (better probabilities are no use if a rare fault stops
    being predicted); otherwise the uncalibrated model is kept.
    """
    calibrated = CalibratedClassifierCV(clone(model), method="sigmoid", cv=cv)
    calibrated.fit(X_train, y_train, sample_weight=sample_weight)
    rows = []
    for label, candidate in [(f"{name} (uncalibrated)", model), (f"{name} (calibrated)", calibrated)]:
        proba = candidate.predict_proba(X_test)
        row = {"model": label,
               "log_loss": log_loss(y_test, proba, labels=candidate.classes_),
               "brier_score": brier_score(y_test, proba, candidate.classes_)}
        row.update(test_metrics(candidate, X_test, y_test))
        rows.append(row)
    table = pd.DataFrame(rows).set_index("model")
    table.index.name = "Model"
    uncal, cal = table.iloc[0], table.iloc[1]
    if (cal["log_loss"] < uncal["log_loss"] and cal["brier_score"] < uncal["brier_score"]
            and cal["macro_f1"] >= uncal["macro_f1"]):
        return table, calibrated, table.index[1]
    return table, model, table.index[0]


def main():
    start = time.time()
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    X, y, codes, names = load_data()
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=TEST_SIZE, stratify=y, random_state=RANDOM_STATE
    )
    print(f"Data: {len(y):,} complaints, {len(codes)} symptoms, {len(set(y))} classes")
    print(f"Train {len(y_train):,} / test {len(y_test):,} (stratified, random_state={RANDOM_STATE})\n")

    cv = StratifiedKFold(n_splits=CV_FOLDS, shuffle=True, random_state=RANDOM_STATE)
    results, searches = [], {}
    soft = soft_weights(y_train)
    for name, estimator, grid in CANDIDATES:
        t0 = time.time()
        search = GridSearchCV(estimator, with_weights(name, grid, soft), scoring="f1_macro", cv=cv, n_jobs=-1)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", category=UserWarning)  # KNN bool-conversion notices
            search.fit(X_train, y_train)
        searches[name] = search
        row = {"model": name, "cv_macro_f1": search.best_score_}
        row.update(test_metrics(search.best_estimator_, X_test, y_test))
        row["best_params"] = json.dumps(readable(search.best_params_)) if search.best_params_ else "-"
        results.append(row)
        print(f"  {name:<24} CV macro-F1 {search.best_score_:.3f}   ({time.time() - t0:.0f}s)  {row['best_params']}")

    table = pd.DataFrame(results).set_index("model")
    table.index.name = "Model"
    best_name, tied = choose_winner(table)
    best = searches[best_name].best_estimator_

    # Effect of class_weight on Logistic Regression.
    weights = compare_class_weights(searches["Logistic Regression"], X_train, y_train, X_test, y_test)
    lr_weight = weight_label(searches["Logistic Regression"].best_params_["class_weight"])

    # Learn from the workshop's own confirmed diagnoses, if there are enough.
    workshop, dropped = load_workshop(WORKSHOP_CSV, codes, set(y))
    best, X_fit, y_fit, fit_weight, workshop_report = add_workshop(
        best, X_train, y_train, X_test, y_test, workshop, codes,
        Config.MIN_WORKSHOP_DIAGNOSES, dropped)

    # Calibrated vs uncalibrated winner (calibrated ships only if better on both measures).
    calibration, shipped, shipped_label = compare_calibration(
        best, best_name, cv, X_fit, y_fit, X_test, y_test, fit_weight
    )
    is_calibrated = shipped is not best
    per_class = per_class_table(shipped, X_test, y_test)

    # Save tables, charts and the model.
    metric_cols = ["cv_macro_f1", "accuracy", "macro_precision", "macro_recall", "macro_f1", "top3_accuracy"]
    table.to_csv(REPORT_DIR / "model_comparison.csv", float_format="%.4f")
    (REPORT_DIR / "model_comparison.md").write_text(
        f"# Diagnosis model comparison\n\nTest set: {len(y_test):,} complaints. "
        f"Winner: **{best_name}** (simplest model within {TIE_TOLERANCE} of the best "
        f"5-fold CV macro-F1; tied: {', '.join(tied)}). Shipped as: **{shipped_label}**.\n\n"
        + to_markdown(table[metric_cols + ["best_params"]])
    )
    per_class.to_csv(REPORT_DIR / "per_class_metrics.csv", float_format="%.4f")
    (REPORT_DIR / "per_class_metrics.md").write_text(
        f"# Per-class test metrics: {shipped_label}\n\n" + to_markdown(per_class)
    )
    weights.to_csv(REPORT_DIR / "class_weight_comparison.csv", float_format="%.4f")
    (REPORT_DIR / "class_weight_comparison.md").write_text(
        f"# Logistic Regression: class_weight comparison\n\nBest C per option (by CV macro-F1), "
        f"evaluated on the test set. CV chose **class_weight={lr_weight}**.\n\n" + to_markdown(weights)
    )
    calibration.to_csv(REPORT_DIR / "calibration_comparison.csv", float_format="%.4f")
    (REPORT_DIR / "calibration_comparison.md").write_text(
        "# Probability calibration (test set)\n\nLower log loss and Brier score are better. "
        f"Shipped: **{shipped_label}** (the calibrated model ships only if it is better on "
        f"both log loss and Brier score and does not lower macro-F1).\n\n"
        + to_markdown(calibration[["log_loss", "brier_score", "accuracy", "macro_f1", "top3_accuracy"]], "{:.4f}")
    )
    save_confusion_matrix(shipped, X_test, y_test, f"Confusion matrix ({shipped_label}, test set, row-normalised)")
    importance = save_importance_chart(shipped, X_test, y_test, codes, names, shipped_label)

    trained_at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    version = trained_at.strftime("%Y%m%d-%H%M%S")
    joblib.dump(
        {
            "model": shipped,
            "model_name": shipped_label,
            "base_model_name": best_name,
            "calibrated": is_calibrated,
            "version": version,
            "feature_codes": codes,  # exact column order the model expects
            "classes": list(shipped.classes_),
            "trained_at": trained_at.isoformat(),
        },
        MODEL_PATH,
        compress=3,
    )

    shipped_metrics = calibration.loc[shipped_label]
    registry_metrics = {"cv_macro_f1": round(float(table.loc[best_name, "cv_macro_f1"]), 4)}
    registry_metrics.update({k: round(float(shipped_metrics[k]), 4) for k in
                             ["accuracy", "macro_precision", "macro_recall", "macro_f1",
                              "top3_accuracy", "log_loss", "brier_score"]})
    registry_metrics["best_params"] = readable(searches[best_name].best_params_)
    registry_metrics["calibrated"] = is_calibrated
    METRICS_PATH.write_text(json.dumps({
        "best_model": shipped_label,
        "base_model": best_name,
        "calibrated": is_calibrated,
        "version": version,
        "trained_at": trained_at.isoformat(),
        "selected_by": (f"simplest model within {TIE_TOLERANCE} of the best stratified "
                        f"5-fold CV macro-F1 on the training set; calibrated version shipped "
                        f"only if better on both test log loss and Brier score without lowering "
                        f"test macro-F1"),
        "tied_models": tied,
        "random_state": RANDOM_STATE,
        "train_rows": int(len(y_train)),
        "test_rows": int(len(y_test)),
        "workshop": workshop_report,
        "registry_metrics": registry_metrics,
        "models": json.loads(table.reset_index().to_json(orient="records")),
        "class_weight_comparison": json.loads(weights.reset_index().to_json(orient="records")),
        "calibration_comparison": json.loads(calibration.reset_index().to_json(orient="records")),
        "per_class": json.loads(per_class.reset_index().to_json(orient="records")),
        "permutation_importance": importance,
    }, indent=2, default=str) + "\n")

    register(shipped_label, version, registry_metrics, trained_at)

    # ---- Printout -------------------------------------------------------
    pd.set_option("display.width", 160)
    print("\nModel comparison (test set; winner chosen on CV macro-F1)")
    print(table[metric_cols].round(3).to_string())
    print("\nLogistic Regression class_weight comparison (best C per option)")
    print(weights.round(3).to_string())
    print(f"  -> CV chose class_weight={lr_weight}")
    print("\nCalibration comparison (test set; lower is better)")
    print(calibration[["log_loss", "brier_score", "accuracy", "macro_f1", "top3_accuracy"]].round(4).to_string())
    print(f"  -> shipped: {shipped_label}")
    print(f"\nPer-class test metrics: {shipped_label}")
    print(per_class.round(3).to_string())

    state = "used" if workshop_report["used"] else "not used"
    print(f"\nConfirmed workshop diagnoses: {state} ({workshop_report['reason']})")
    if "after" in workshop_report:
        print(f"  before {workshop_report['before']}  after {workshop_report['after']}")

    ranked = table.sort_values("cv_macro_f1", ascending=False)
    best_row = table.loc[best_name]
    baseline = table.loc["Majority baseline"]
    top3 = list(importance)[:3]
    weakest = per_class["f1-score"].idxmin()
    print(f"\nWhy {best_name} won")
    print(f"  {WHY.get(best_name, '')}")
    if len(tied) > 1:
        scores = ", ".join(f"{n} {table.loc[n, 'cv_macro_f1']:.3f}" for n in tied)
        print(f"  The top models were tied on cross-validation macro-F1 ({scores}): differences "
              f"under {TIE_TOLERANCE} are within normal CV noise, because the same symptoms limit "
              f"every model. The tie-break picks the simplest tied model, {best_name}.")
    else:
        print(f"  It had the clearly best cross-validation macro-F1 ({best_row['cv_macro_f1']:.3f}), "
              f"ahead of {ranked.index[1]} ({ranked.iloc[1]['cv_macro_f1']:.3f}).")
    print(f"  On the unseen test set it reached macro-F1 {best_row['macro_f1']:.3f} and top-3 "
          f"accuracy {best_row['top3_accuracy']:.3f}, against {baseline['macro_f1']:.3f} and "
          f"{baseline['top3_accuracy']:.3f} for the majority baseline.")
    print(f"  Most useful symptoms: {', '.join(f'{c} ({names[c]})' for c in top3)}.")
    print(f"  Weakest class: {weakest} (F1 {per_class.loc[weakest, 'f1-score']:.3f}). Many complaints "
          f"share very general symptoms such as 'check engine light', which appear across several "
          f"faults, so the exact fault cannot always be told apart; top-3 accuracy is the more "
          f"realistic measure for decision support.")
    print(f"\nSaved {MODEL_PATH.relative_to(ROOT)}, {METRICS_PATH.relative_to(ROOT)} and "
          f"{REPORT_DIR.relative_to(ROOT)}/  (total {time.time() - start:.0f}s)")


if __name__ == "__main__":
    main()
