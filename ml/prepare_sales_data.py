"""Prepare the parts-demand history from the public "carparts" dataset.

Dataset: monthly sales of 2,674 slow-moving car parts, Jan 1998 - Mar 2002
(51 months), from Hyndman et al. "Forecasting with Exponential Smoothing"
(R package expsmooth, object `carparts`). The part numbers are anonymous
codes, so the dataset cannot tell us WHICH part each series is.

Input:  ml/data/raw/carparts.csv  (one column per series, one row per month;
        see RAW_HELP below for how it was exported from R)

Method:
    1. ABC analysis by total units sold over the 51 months: sort the series
       by total, then A = series making up the first 80% of all units,
       B = the next 15%, C = the last 5%.
    2. Pick the top 30 series by total units that have no missing months
       and at least MIN_NONZERO_MONTHS months with a sale (models need some
       demand to learn from). Ties on total are broken by series id, so the
       choice is reproducible.
    3. Map them, in order, onto 30 seeded parts listed in PART_ORDER (the
       highest-volume series goes to the part we expect to sell most, e.g.
       oil filters). The names are ILLUSTRATIVE ONLY: the dataset parts are
       anonymous, so this mapping is a modelling assumption.
    4. Save the history in long format. Dates are NOT fixed here: the import
       (app/services/sales_history.py) shifts them so the history ends in
       the month before the import, keeping the month-to-month sequence.
    5. EDA: demand plots and % zero-demand months per part.
    6. Import the history into the development database (idempotent).

Outputs:
    ml/data/processed/carparts_mapping.csv   series id -> part number (+ ABC info)
    ml/data/processed/sales_history.csv      part_number, month_index, source_month, qty
    reports/sales_eda/                       demand plots, zero-demand table, ABC chart, summary.json
    stock_movements table                    historical "sale" rows (is_historical=True)

Usage:
    python ml/prepare_sales_data.py
"""
import json
import sys
from datetime import date
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # draw to files, no window needed
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from seed import PARTS  # noqa: E402  (part names for the mapping table)

RAW_CSV = ROOT / "ml" / "data" / "raw" / "carparts.csv"
MAPPING_CSV = ROOT / "ml" / "data" / "processed" / "carparts_mapping.csv"
HISTORY_CSV = ROOT / "ml" / "data" / "processed" / "sales_history.csv"
REPORT_DIR = ROOT / "reports" / "sales_eda"

N_SERIES = 30
MIN_NONZERO_MONTHS = 18  # at least ~1 month in 3 with a sale
ABC_LIMITS = (0.80, 0.95)  # cumulative share of units ending class A and class B

# Syntetos-Boylan demand classes (used to explain why Croston is tried):
# ADI = average months between sales, CV2 = squared coefficient of variation
# of the non-zero sale sizes.
ADI_CUTOFF = 1.32
CV2_CUTOFF = 0.49

# 30 seeded parts, from the one we expect to sell most to the one we expect
# to sell least. Expensive, rarely replaced parts (radiator, alternator,
# clutch kit, ...) are left out. Names are illustrative only (see step 3).
PART_ORDER = [
    "ENG-1004", "ENG-1003", "ENG-1001", "BRK-2001", "BRK-2002", "ELE-3004",
    "COO-6004", "BRK-2004", "SUS-5006", "TRN-4001", "FUE-7002", "SUS-5005",
    "BRK-2003", "ELE-3001", "SUS-5003", "SUS-5004", "EXH-8003", "COO-6005",
    "ENG-1002", "EXH-8001", "SUS-5001", "SUS-5002", "COO-6003", "FUE-7003",
    "ENG-1006", "BRK-2006", "ELE-3005", "TRN-4002", "COO-6002", "TRN-4005",
]

RAW_HELP = """\
ml/data/raw/carparts.csv was not found. Export it from R (package expsmooth):

    install.packages("expsmooth")
    library(expsmooth)
    d <- as.data.frame(carparts)
    d <- cbind(month = format(seq(as.Date("1998-01-01"), by = "month",
                                  length.out = nrow(d)), "%Y-%m"), d)
    write.csv(d, "ml/data/raw/carparts.csv", row.names = FALSE, na = "")

(The package source is https://cran.r-project.org/package=expsmooth; the
data object is data/carparts.rda.)
"""


def load_raw():
    """Read the wide carparts table: index = month (YYYY-MM), one column per series."""
    if not RAW_CSV.exists():
        sys.exit(RAW_HELP)
    raw = pd.read_csv(RAW_CSV, index_col="month")
    raw.columns = raw.columns.astype(str)
    return raw


def abc_analysis(raw):
    """Total units per series with its cumulative share and ABC class."""
    totals = raw.sum(skipna=True)
    table = pd.DataFrame({
        "series_id": totals.index,
        "total_units": totals.to_numpy(),
        "nonzero_months": (raw > 0).sum().to_numpy(),
        "complete": raw.notna().all().to_numpy(),
    })
    # Highest total first; series id breaks ties so the order is reproducible.
    table = table.sort_values(["total_units", "series_id"], ascending=[False, True])
    table["cum_share"] = table["total_units"].cumsum() / table["total_units"].sum()
    table["abc_class"] = np.select(
        [table["cum_share"] <= ABC_LIMITS[0], table["cum_share"] <= ABC_LIMITS[1]], ["A", "B"], "C"
    )
    table["rank"] = np.arange(1, len(table) + 1)
    return table.reset_index(drop=True)


def select_series(abc):
    """Top N_SERIES complete series with at least MIN_NONZERO_MONTHS sale months."""
    eligible = abc[abc["complete"] & (abc["nonzero_months"] >= MIN_NONZERO_MONTHS)]
    if len(eligible) < N_SERIES:
        sys.exit(f"Only {len(eligible)} series meet the selection rule; need {N_SERIES}.")
    return eligible.head(N_SERIES).reset_index(drop=True)


def demand_profile(series):
    """% zero months, ADI, CV2 and Syntetos-Boylan class of one monthly series."""
    nonzero = series[series > 0]
    adi = len(series) / len(nonzero)
    cv2 = (nonzero.std(ddof=0) / nonzero.mean()) ** 2
    if adi < ADI_CUTOFF:
        kind = "smooth" if cv2 < CV2_CUTOFF else "erratic"
    else:
        kind = "intermittent" if cv2 < CV2_CUTOFF else "lumpy"
    return {
        "mean_monthly": series.mean(),
        "pct_zero_months": 100 * (series == 0).mean(),
        "adi": adi,
        "cv2": cv2,
        "demand_class": kind,
    }


def build_mapping(raw, chosen):
    """Join each chosen series to a seeded part and add its demand profile."""
    names = {number: name for number, name, *_ in PARTS}
    rows = []
    for i, row in chosen.iterrows():
        number = PART_ORDER[i]
        rows.append({
            "part_number": number,
            "part_name": names[number],
            "series_id": row["series_id"],
            "abc_rank": int(row["rank"]),
            "abc_class": row["abc_class"],
            "total_units": int(row["total_units"]),
            **demand_profile(raw[row["series_id"]]),
        })
    return pd.DataFrame(rows)


def build_history(raw, mapping):
    """Long table: one row per part per month (zeros kept), month_index 0..50."""
    frames = []
    for row in mapping.itertuples():
        frames.append(pd.DataFrame({
            "part_number": row.part_number,
            "month_index": np.arange(len(raw)),
            "source_month": raw.index,
            "qty": raw[row.series_id].astype(int).to_numpy(),
        }))
    return pd.concat(frames, ignore_index=True)


def to_markdown(df, float_format="{:.2f}"):
    """Render a DataFrame as a GitHub markdown table (no extra package needed)."""
    def fmt(value):
        return float_format.format(value) if isinstance(value, float) else str(value)

    header = "| " + " | ".join(df.columns) + " |"
    divider = "|" + "---|" * len(df.columns)
    rows = ["| " + " | ".join(fmt(v) for v in row) + " |" for row in df.itertuples(index=False)]
    return "\n".join([header, divider] + rows) + "\n"


def save_demand_grid(history, mapping, months):
    """6 x 5 grid of monthly demand bars, one panel per mapped part."""
    fig, axes = plt.subplots(6, 5, figsize=(18, 16), sharex=True)
    for ax, row in zip(axes.flat, mapping.itertuples()):
        qty = history.loc[history["part_number"] == row.part_number, "qty"].to_numpy()
        ax.bar(months, qty, width=25, color="#0d6efd")
        ax.set_title(f"{row.part_number} ({row.pct_zero_months:.0f}% zero)", fontsize=9)
        ax.tick_params(labelsize=7)
    for ax in axes[-1]:
        ax.tick_params(axis="x", rotation=45)
    fig.suptitle("Monthly demand per part (carparts series, dates shifted to end last month)")
    fig.supylabel("Units sold per month")
    plt.tight_layout()
    plt.savefig(REPORT_DIR / "demand_by_part.png", dpi=120)
    plt.close()


def save_total_demand(history, months):
    """Total monthly demand over all 30 parts (shows trend/seasonality)."""
    total = history.groupby("month_index")["qty"].sum().to_numpy()
    fig, ax = plt.subplots(figsize=(10, 4))
    ax.plot(months, total, marker="o", color="#0d6efd")
    ax.set_title("Total monthly demand, 30 mapped parts")
    ax.set_ylabel("Units")
    plt.tight_layout()
    plt.savefig(REPORT_DIR / "total_demand.png", dpi=150)
    plt.close()


def save_zero_share_chart(mapping):
    """Horizontal bars: % of months with zero demand, per part."""
    ordered = mapping.sort_values("pct_zero_months")
    colors = ordered["demand_class"].map(
        {"smooth": "#198754", "erratic": "#ffc107", "intermittent": "#0d6efd", "lumpy": "#dc3545"}
    )
    fig, ax = plt.subplots(figsize=(8, 9))
    ax.barh(ordered["part_number"], ordered["pct_zero_months"], color=colors)
    ax.set_xlabel("% of months with zero demand")
    ax.set_title("Zero-demand months per part (colour = Syntetos-Boylan class)")
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in ["#198754", "#ffc107", "#0d6efd", "#dc3545"]]
    ax.legend(handles, ["smooth", "erratic", "intermittent", "lumpy"], loc="lower right")
    plt.tight_layout()
    plt.savefig(REPORT_DIR / "zero_demand_share.png", dpi=150)
    plt.close()


def save_abc_chart(abc):
    """Pareto curve: cumulative share of units against share of series."""
    x = np.arange(1, len(abc) + 1) / len(abc) * 100
    fig, ax = plt.subplots(figsize=(8, 5))
    ax.plot(x, abc["cum_share"] * 100, color="#0d6efd")
    for limit in ABC_LIMITS:
        ax.axhline(limit * 100, color="#6c757d", linestyle="--", linewidth=1)
    ax.set_xlabel("% of series (highest total first)")
    ax.set_ylabel("Cumulative % of units sold")
    ax.set_title("ABC analysis of the 2,674 carparts series")
    plt.tight_layout()
    plt.savefig(REPORT_DIR / "abc_pareto.png", dpi=150)
    plt.close()


def import_into_database():
    """Load the history into the development database (replaces an earlier import)."""
    from sqlalchemy.exc import OperationalError

    from app import create_app, db
    from app.services.sales_history import import_sales_history

    app = create_app()
    with app.app_context():
        db.create_all()
        try:
            count = import_sales_history()
        except (ValueError, OperationalError) as error:
            # Parts missing, or a database made before the is_historical column.
            print(f"Database import skipped ({type(error).__name__}). "
                  "Run `python seed.py`, which recreates the tables and imports the history.")
            return
        print(f"Imported {count} historical sale movements into {db.engine.url}")


def main():
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    MAPPING_CSV.parent.mkdir(parents=True, exist_ok=True)

    raw = load_raw()
    abc = abc_analysis(raw)
    chosen = select_series(abc)
    mapping = build_mapping(raw, chosen)
    history = build_history(raw, mapping)

    # Mapping file: the first line says the names are illustrative.
    with open(MAPPING_CSV, "w", encoding="utf-8", newline="") as f:
        f.write("# Part names are illustrative only: the carparts series are anonymous, "
                "so this mapping is a modelling assumption.\n")
        mapping.to_csv(f, index=False, float_format="%.4f")
    history.to_csv(HISTORY_CSV, index=False)

    # EDA uses the same date shift the import will use.
    from app.services.sales_history import history_months
    months = history_months(len(raw), date.today())
    profile_cols = ["part_number", "part_name", "series_id", "abc_class", "total_units",
                    "mean_monthly", "pct_zero_months", "adi", "cv2", "demand_class"]
    zero_table = mapping[profile_cols]
    zero_table.to_csv(REPORT_DIR / "zero_demand.csv", index=False, float_format="%.3f")
    (REPORT_DIR / "zero_demand.md").write_text(
        "# Demand profile of the 30 mapped parts\n\n"
        f"51 months per part. ADI = average months between sales; CV2 = squared coefficient "
        f"of variation of non-zero sales. Syntetos-Boylan class: ADI >= {ADI_CUTOFF} is "
        f"intermittent/lumpy, CV2 >= {CV2_CUTOFF} is erratic/lumpy. "
        "Part names are illustrative (the dataset parts are anonymous).\n\n"
        + to_markdown(zero_table)
    )
    save_demand_grid(history, mapping, months)
    save_total_demand(history, months)
    save_zero_share_chart(mapping)
    save_abc_chart(abc)

    class_counts = abc["abc_class"].value_counts().sort_index()
    summary = {
        "dataset": "carparts (Hyndman et al., R package expsmooth)",
        "source_months": [raw.index[0], raw.index[-1]],
        "n_months": len(raw),
        "n_series_total": int(raw.shape[1]),
        "n_series_with_missing": int((~abc["complete"]).sum()),
        "abc_limits": list(ABC_LIMITS),
        "abc_class_counts": {k: int(v) for k, v in class_counts.items()},
        "selection_rule": (f"top {N_SERIES} by total units, complete, "
                           f">= {MIN_NONZERO_MONTHS} non-zero months"),
        "selected_abc_ranks": [int(r) for r in chosen["rank"]],
        "shifted_months_as_of_run": [str(months[0].date()), str(months[-1].date())],
        "mean_pct_zero_months": round(float(mapping["pct_zero_months"].mean()), 2),
        "demand_class_counts": mapping["demand_class"].value_counts().to_dict(),
        "units_per_month_mean": round(float(history["qty"].mean()), 3),
    }
    (REPORT_DIR / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")

    pd.set_option("display.width", 160)
    print(f"carparts: {raw.shape[1]:,} series x {len(raw)} months "
          f"({raw.index[0]} to {raw.index[-1]}); {summary['n_series_with_missing']} have missing months")
    print(f"ABC classes (by total units): {summary['abc_class_counts']}")
    print(f"Selected {N_SERIES} series (ABC ranks {chosen['rank'].min()}-{chosen['rank'].max()}), "
          f"history shifted to {months[0]:%Y-%m} .. {months[-1]:%Y-%m}\n")
    print(zero_table.round(2).to_string(index=False))
    print(f"\nMean % zero-demand months: {summary['mean_pct_zero_months']}%. "
          f"Demand classes: {summary['demand_class_counts']}")
    print(f"Saved {MAPPING_CSV.relative_to(ROOT)}, {HISTORY_CSV.relative_to(ROOT)} "
          f"and plots in {REPORT_DIR.relative_to(ROOT)}/")
    import_into_database()


if __name__ == "__main__":
    main()
