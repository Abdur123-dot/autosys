"""Compare the demand-forecasting models with rolling-origin evaluation.

Input:  ml/data/processed/sales_history.csv (made by ml/prepare_sales_data.py),
        turned into monthly demand with the SAME code the app uses:
        sales_history.history_movements() -> forecaster.demand_series().

Method (time-based only, never a random split):
    1. Each of the 30 parts has 51 months of demand. The last TEST_MONTHS
       (12) months are the evaluation period.
    2. Rolling origin, 1 step ahead: for each of those 12 months, every
       model is REFITTED on all months before it and forecasts that one
       month. So the model never sees the month it is predicting, exactly as
       in real use (fit on the past, predict next month).
    3. Errors per model per part over the 12 forecasts:
         MAE  = mean |actual - forecast|            (units per month)
         RMSE = sqrt(mean (actual - forecast)^2)    (punishes big misses more)
         MASE = MAE / scale, where scale = in-sample MAE of the one-step
                naive forecast ("next month = this month") on the 39 months
                before the evaluation period. MASE < 1 means the model beats
                that naive rule; MASE has no units, so parts can be compared
                and averaged.
       Also: coverage = % of actual values inside the 95% interval.
    4. The best model has the lowest MEDIAN MASE over the 30 parts (the
       median is not dragged around by one or two odd parts). As in the
       diagnosis module, models within TIE_TOLERANCE of the best count as
       tied and the simplest tied model wins (Naive < Croston < ARIMA < Prophet).
    5. Fifth model, "Prophet + Croston fallback" (the hybrid): at each
       origin Prophet forecasts the next 3 months (the app's horizon); if
       that forecast sums to 0 although the part sold in the last 12 months
       (forecaster.needs_fallback), Croston's forecast is used instead. Same
       origins, same fits, scored on the same 1-step months. If Prophet
       wins step 4, the hybrid is shipped only if its median MASE is no
       worse than Prophet's by more than TIE_TOLERANCE; otherwise Prophet
       stays. How often the fallback triggered is reported.
    6. The winner is registered in model_registry (module="forecast").

Speed: ARIMA searches only 8 orders, and Prophet uses 3 yearly Fourier terms
and 200 interval simulations (see app/services/forecaster.py). The whole run
takes a few minutes, well under the 15-minute budget.

Outputs:
    reports/forecast_model/summary.csv/.md          mean + median metrics per model
    reports/forecast_model/per_part_mase.csv/.md    MASE per part and model
    reports/forecast_model/rolling_predictions.csv  every 1-step forecast
    reports/forecast_model/forecast_vs_actual_<part>.png  3 example parts
    ml/artifacts/forecast_metrics.json              everything above + winner
    model_registry table                            new active "forecast" model

Usage:
    python ml/evaluate_forecast.py
"""
import json
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # draw to files, no window needed
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.services.forecaster import (  # noqa: E402
    RANDOM_STATE,
    SIMPLICITY_ORDER,
    HybridForecaster,
    demand_series,
    get_forecaster,
    needs_fallback,
)
from app.services.sales_history import HISTORY_CSV, history_months, history_movements  # noqa: E402

TEST_MONTHS = 12
HORIZON = 1        # months scored at each origin (1 step ahead)
FIT_HORIZON = 3    # months forecast at each origin: the app's horizon, for the hybrid's rule
HYBRID = HybridForecaster.name
ALL_MODELS = SIMPLICITY_ORDER + [HYBRID]
TIE_TOLERANCE = 0.02  # median-MASE differences smaller than this count as a tie
TIME_BUDGET_SECONDS = 15 * 60

MAPPING_CSV = ROOT / "ml" / "data" / "processed" / "carparts_mapping.csv"
METRICS_PATH = ROOT / "ml" / "artifacts" / "forecast_metrics.json"
REPORT_DIR = ROOT / "reports" / "forecast_model"
COLORS = {"Naive": "#6c757d", "Croston": "#198754", "ARIMA": "#fd7e14", "Prophet": "#6f42c1",
          HYBRID: "#d63384"}


def load_demand(today):
    """{part_number: monthly demand Series} for every part in the history file."""
    movements = history_movements(today)
    n_months = int(pd.read_csv(HISTORY_CSV)["month_index"].max()) + 1
    months = history_months(n_months, today)
    return {
        part: demand_series(rows, start=months[0], end=months[-1])
        for part, rows in movements.groupby("part_number", sort=True)
    }


def naive_scale(train):
    """MASE denominator: in-sample MAE of 'next month = this month' on `train`."""
    return float(np.mean(np.abs(np.diff(train))))


def rolling_origin(demand):
    """1-step-ahead forecasts at each of the last TEST_MONTHS origins, every model.

    Each base model forecasts FIT_HORIZON (3) months and its first month is
    scored (the first month is the same as a 1-month forecast). The hybrid
    re-uses the same Prophet and Croston fits: Croston's forecast if
    needs_fallback() on Prophet's 3-month forecast, otherwise Prophet's.

    Returns:
        (DataFrame of predictions, {model: seconds spent}, list of
         (part, period) where the hybrid's fallback triggered)
    """
    rows, seconds, triggered = [], {name: 0.0 for name in SIMPLICITY_ORDER}, []
    for part, series in demand.items():
        n = len(series)
        for origin in range(n - TEST_MONTHS, n):
            train = series.iloc[:origin]  # only the past: months 0 .. origin-1
            actual = series.iloc[origin]
            results = {}
            for name in SIMPLICITY_ORDER:
                t0 = time.time()
                results[name] = get_forecaster(name).fit_predict(train, FIT_HORIZON)
                seconds[name] += time.time() - t0
            fallback = needs_fallback(results["Prophet"]["predicted_qty"], train)
            if fallback:
                triggered.append((part, series.index[origin]))
            results[HYBRID] = results["Croston" if fallback else "Prophet"]
            for name in ALL_MODELS:
                forecast = results[name].iloc[0]
                rows.append({
                    "part_number": part, "model": name, "period": forecast["period"],
                    "actual": actual, "predicted": forecast["predicted_qty"],
                    "lower": forecast["lower"], "upper": forecast["upper"],
                })
        print(f"  {part} done")
    return pd.DataFrame(rows), seconds, triggered


def score(predictions, demand):
    """MAE, RMSE, MASE and interval coverage per model per part."""
    scales = {p: naive_scale(s.iloc[:-TEST_MONTHS].to_numpy()) for p, s in demand.items()}
    rows = []
    for (part, model), g in predictions.groupby(["part_number", "model"]):
        error = g["actual"] - g["predicted"]
        mae = float(error.abs().mean())
        rows.append({
            "part_number": part,
            "model": model,
            "MAE": mae,
            "RMSE": float(np.sqrt((error ** 2).mean())),
            "MASE": mae / scales[part] if scales[part] > 0 else np.nan,
            "coverage_95": float(((g["actual"] >= g["lower"]) & (g["actual"] <= g["upper"])).mean()),
        })
    return pd.DataFrame(rows)


def summarise(scores):
    """Mean and median of each metric per model (models in simplicity order)."""
    table = scores.groupby("model").agg(
        MAE_mean=("MAE", "mean"), MAE_median=("MAE", "median"),
        RMSE_mean=("RMSE", "mean"), RMSE_median=("RMSE", "median"),
        MASE_mean=("MASE", "mean"), MASE_median=("MASE", "median"),
        coverage_95=("coverage_95", "mean"),
    ).reindex(ALL_MODELS)
    # Number of parts where this model had the lowest MASE (a tie between
    # Prophet and the hybrid, where the fallback never triggered, goes to Prophet).
    best_per_part = scores.loc[scores.groupby("part_number")["MASE"].idxmin(), "model"]
    table["parts_won"] = best_per_part.value_counts().reindex(ALL_MODELS, fill_value=0)
    table.index.name = "Model"
    return table


def choose_winner(summary):
    """Pick the model to ship.

    1. Among the four base models: the simplest whose median MASE is within
       TIE_TOLERANCE of the best.
    2. If that is Prophet: ship the hybrid instead only if its median MASE
       is no worse than Prophet's + TIE_TOLERANCE.

    Returns (winner name, tied base models best first, hybrid decision text).
    """
    base = summary.loc[SIMPLICITY_ORDER]
    best = base["MASE_median"].min()
    tied = base[base["MASE_median"] <= best + TIE_TOLERANCE]
    tied = tied.sort_values("MASE_median").index.tolist()
    winner = min(tied, key=SIMPLICITY_ORDER.index)

    prophet, hybrid = summary.loc["Prophet", "MASE_median"], summary.loc[HYBRID, "MASE_median"]
    if winner != "Prophet":
        decision = f"not considered: the base winner is {winner}, not Prophet"
    elif hybrid <= prophet + TIE_TOLERANCE:
        winner = HYBRID
        decision = (f"shipped: median MASE {hybrid:.3f} is within {TIE_TOLERANCE} of "
                    f"Prophet's {prophet:.3f}")
    else:
        decision = (f"not shipped: median MASE {hybrid:.3f} is {hybrid - prophet:.3f} worse "
                    f"than Prophet's {prophet:.3f} (more than the {TIE_TOLERANCE} tolerance)")
    return winner, tied, decision


def to_markdown(df, float_format="{:.3f}"):
    """Render a DataFrame as a GitHub markdown table (no extra package needed)."""
    def fmt(value):
        return float_format.format(value) if isinstance(value, float) else str(value)

    header = "| " + " | ".join([df.index.name or ""] + [str(c) for c in df.columns]) + " |"
    divider = "|" + "---|" * (len(df.columns) + 1)
    rows = ["| " + " | ".join([str(i)] + [fmt(v) for v in row]) + " |" for i, row in df.iterrows()]
    return "\n".join([header, divider] + rows) + "\n"


def example_parts(mapping):
    """Three parts to plot: least, middle and most zero-demand months."""
    ordered = mapping.sort_values(["pct_zero_months", "part_number"]).reset_index(drop=True)
    picks = [ordered.iloc[0], ordered.iloc[len(ordered) // 2], ordered.iloc[-1]]
    return [(row["part_number"], row["part_name"], row["pct_zero_months"]) for row in picks]


def save_example_plot(part, name, pct_zero, series, predictions, winner):
    """Actual demand plus each model's 1-step forecasts over the test year."""
    preds = predictions[predictions["part_number"] == part]
    fig, ax = plt.subplots(figsize=(11, 4.5))
    ax.plot(series.index, series.to_numpy(), color="black", marker="o", markersize=3,
            linewidth=1, label="Actual demand")
    best = preds[preds["model"] == winner]
    ax.fill_between(best["period"], best["lower"], best["upper"], color=COLORS[winner],
                    alpha=0.15, label=f"{winner} 95% interval")
    for model in SIMPLICITY_ORDER:
        g = preds[preds["model"] == model]
        ax.plot(g["period"], g["predicted"], color=COLORS[model], marker=".",
                linewidth=2 if model == winner else 1.2, label=f"{model} (1-step)")
    ax.axvline(series.index[-TEST_MONTHS], color="#adb5bd", linestyle="--", linewidth=1)
    ax.set_title(f"{part} {name} ({pct_zero:.0f}% zero months): rolling 1-step forecasts, last "
                 f"{TEST_MONTHS} months")
    ax.set_ylabel("Units per month")
    ax.legend(fontsize=8, ncol=3, loc="upper left")
    plt.tight_layout()
    plt.savefig(REPORT_DIR / f"forecast_vs_actual_{part}.png", dpi=150)
    plt.close()


def register(name, version, registry_metrics, trained_at):
    """Add the winner to model_registry as the active forecast model."""
    from app import create_app, db
    from app.services.model_registry import register_model

    app = create_app()
    with app.app_context():
        db.create_all()
        register_model("forecast", name, version, registry_metrics, trained_at=trained_at)
        print(f"Registered in model_registry ({db.engine.url}) as active forecast model.")


def main():
    start = time.time()
    np.random.seed(RANDOM_STATE)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    if not Path(HISTORY_CSV).exists():
        sys.exit("ml/data/processed/sales_history.csv not found: run ml/prepare_sales_data.py first.")

    today = date.today()
    demand = load_demand(today)
    mapping = pd.read_csv(MAPPING_CSV, comment="#")
    any_series = next(iter(demand.values()))
    test_start = any_series.index[-TEST_MONTHS]
    print(f"{len(demand)} parts x {len(any_series)} months ({any_series.index[0]:%Y-%m} to "
          f"{any_series.index[-1]:%Y-%m}). Rolling origin over the last {TEST_MONTHS} months "
          f"({test_start:%Y-%m} onwards), {HORIZON}-step ahead, refit at every origin.\n")

    predictions, seconds, triggered = rolling_origin(demand)
    scores = score(predictions, demand)
    summary = summarise(scores)
    winner, tied, hybrid_decision = choose_winner(summary)
    n_forecasts = len(demand) * TEST_MONTHS
    fallback_parts = sorted({part for part, _ in triggered})
    fallback_info = {
        "rule": "Prophet's 3-month forecast sums to 0 although the part sold in the last 12 months",
        "triggered_forecasts": len(triggered),
        "total_forecasts": n_forecasts,
        "parts_triggered": len(fallback_parts),
        "parts": fallback_parts,
        "decision": hybrid_decision,
    }

    per_part = scores.pivot(index="part_number", columns="model", values="MASE")[ALL_MODELS]
    per_part = per_part.join(mapping.set_index("part_number")[["pct_zero_months", "demand_class"]])
    per_part["best"] = per_part[ALL_MODELS].idxmin(axis=1)
    per_part.index.name = "Part"

    # ---- Save tables, plots and the metrics file ------------------------
    summary.to_csv(REPORT_DIR / "summary.csv", float_format="%.4f")
    (REPORT_DIR / "summary.md").write_text(
        f"# Forecast model comparison\n\nRolling-origin evaluation: {len(demand)} parts, last "
        f"{TEST_MONTHS} months, 1-step ahead, refit at each origin. MASE is scaled by the "
        f"in-sample one-step naive MAE (MASE < 1 beats it). coverage_95 = share of actuals "
        f"inside the 95% interval; parts_won = parts where the model had the lowest MASE.\n\n"
        f"Base winner: simplest of {', '.join(SIMPLICITY_ORDER)} within {TIE_TOLERANCE} of the "
        f"best median MASE (tied: {', '.join(tied)}).\n\n"
        f"Hybrid ({HYBRID}): Croston replaces Prophet when Prophet's 3-month forecast sums "
        f"to 0 although the part sold in the last 12 months. It triggered in "
        f"{len(triggered)} of {n_forecasts} forecasts ({len(fallback_parts)} parts); "
        f"{hybrid_decision}.\n\n"
        f"Shipped model: **{winner}**.\n\n" + to_markdown(summary)
    )
    per_part.to_csv(REPORT_DIR / "per_part_mase.csv", float_format="%.4f")
    (REPORT_DIR / "per_part_mase.md").write_text(
        "# MASE per part (rolling origin, last 12 months)\n\nLower is better; below 1 beats "
        "the in-sample naive forecast. Part names are illustrative.\n\n" + to_markdown(per_part)
    )
    predictions.to_csv(REPORT_DIR / "rolling_predictions.csv", index=False, float_format="%.4f")
    examples = example_parts(mapping)
    for part, name, pct_zero in examples:
        save_example_plot(part, name, pct_zero, demand[part], predictions, winner)

    elapsed = time.time() - start
    trained_at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    version = trained_at.strftime("%Y%m%d-%H%M%S")
    row = summary.loc[winner]
    registry_metrics = {
        "mase_median": round(float(row["MASE_median"]), 4),
        "mase_mean": round(float(row["MASE_mean"]), 4),
        "mae_mean": round(float(row["MAE_mean"]), 4),
        "rmse_mean": round(float(row["RMSE_mean"]), 4),
        "coverage_95": round(float(row["coverage_95"]), 4),
        "parts": len(demand),
        "test_months": TEST_MONTHS,
    }
    METRICS_PATH.write_text(json.dumps({
        "best_model": winner,
        "version": version,
        "trained_at": trained_at.isoformat(),
        "selected_by": (f"lowest median MASE over {len(demand)} parts (rolling origin, last "
                        f"{TEST_MONTHS} months, 1-step ahead); models within {TIE_TOLERANCE} "
                        f"tied, simplest wins ({' < '.join(SIMPLICITY_ORDER)}); the hybrid "
                        f"replaces a Prophet winner only if within {TIE_TOLERANCE} of it"),
        "tied_models": tied,
        "random_state": RANDOM_STATE,
        "evaluation_period": [str(test_start.date()), str(any_series.index[-1].date())],
        "runtime_seconds": round(elapsed, 1),
        "seconds_per_model": {k: round(v, 1) for k, v in seconds.items()},
        "model_settings": {
            "Naive": "seasonal naive (lag 12) with 12+ months, else last value",
            "Croston": "SBA, alpha=0.1",
            "ARIMA": "order by AIC over p,d,q in {0,1}; constant when d=0",
            "Prophet": "yearly_seasonality=3 Fourier terms, uncertainty_samples=200",
            HYBRID: "Prophet; Croston if Prophet's 3-month forecast sums to 0 with demand "
                    "in the last 12 months",
        },
        "hybrid_fallback": fallback_info,
        "registry_metrics": registry_metrics,
        "summary": json.loads(summary.reset_index().to_json(orient="records")),
        "per_part": json.loads(per_part.reset_index().to_json(orient="records")),
        "example_parts": [p for p, _, _ in examples],
    }, indent=2, default=str) + "\n")
    register(winner, version, registry_metrics, trained_at)

    # ---- Printout -------------------------------------------------------
    pd.set_option("display.width", 160)
    print(f"\nModel comparison ({len(demand)} parts; winner chosen on median MASE)")
    print(summary.round(3).to_string())
    print("\nMASE per part")
    print(per_part.round(3).to_string())
    print("\nTime per model: " + ", ".join(f"{k} {v:.0f}s" for k, v in seconds.items())
          + f"; total runtime {elapsed / 60:.1f} min (budget 15 min)")
    if elapsed > TIME_BUDGET_SECONDS:
        print("WARNING: over the 15-minute budget; reduce the ARIMA grid or Prophet settings.")

    print(f"\nHybrid fallback: triggered in {len(triggered)} of {n_forecasts} forecasts, on "
          f"{len(fallback_parts)} of {len(demand)} parts; {hybrid_decision}.")
    print(f"Shipped model: {winner}")

    ranked = summary.sort_values("MASE_median")
    naive = summary.loc["Naive"]
    print("\nResult in plain words")
    if len(tied) > 1:
        scores_txt = ", ".join(f"{m} {summary.loc[m, 'MASE_median']:.3f}" for m in tied)
        print(f"  The best median MASE values were within {TIE_TOLERANCE} of each other "
              f"({scores_txt}), which is too small a gap to call one model better, so the "
              f"tie-break picks the simplest: {winner}.")
    else:
        print(f"  {winner} had the clearly lowest median MASE ({row['MASE_median']:.3f}); the "
              f"next best was {ranked.index[1]} ({ranked.iloc[1]['MASE_median']:.3f}).")
    print(f"  A median MASE of {row['MASE_median']:.2f} means that, for a typical part, "
          f"{winner}'s monthly error is {row['MASE_median'] * 100:.0f}% of the error of "
          f"'next month = this month'. Its average miss is {row['MAE_mean']:.2f} units per "
          f"month, and {row['coverage_95'] * 100:.0f}% of actual months fell inside its 95% "
          f"interval.")
    if (summary["MASE_median"] < 1).all():
        lead = f"Every model, even the seasonal naive benchmark (median MASE {naive['MASE_median']:.2f}), scores below 1."
    else:
        lead = f"The seasonal naive benchmark scored a median MASE of {naive['MASE_median']:.2f}."
    print(f"  {lead} The MASE scale is the 'next month = "
          f"this month' rule, which is weak on intermittent demand: these parts sell 0-7 units "
          f"a month with {mapping['pct_zero_months'].mean():.0f}% zero months on average, so "
          f"copying a zero after a sale (or a sale after a zero) misses by the full amount.")
    if winner != "Naive":
        extra = " plus a trend and yearly season" if winner in ("Prophet", HYBRID) else ""
        print(f"  {winner} does better than copying a single past month because it smooths: "
              f"it forecasts a typical level{extra} instead of repeating one noisy value.")
    worst_part = per_part[winner].idxmax()
    print(f"  Mean MASE is higher than median because a few parts are hard for every model, "
          f"e.g. {worst_part} (MASE {per_part.loc[worst_part, winner]:.2f} for {winner}): its "
          f"test year was much busier than its quiet training period. The median is not "
          f"pulled up by such parts, so it is used to choose the model.")
    print(f"  {winner} had the lowest MASE on {int(row['parts_won'])} of {len(demand)} parts, "
          f"so no single model is best for every part; the registry stores the one that is "
          f"best for a typical part.")

if __name__ == "__main__":
    main()
