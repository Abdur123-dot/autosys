"""Build the diagnosis training set from NHTSA vehicle complaints.

Source: US NHTSA Office of Defects Investigation (ODI) complaints flat file.
    Data:   https://static.nhtsa.gov/odi/ffdd/cmpl/FLAT_CMPL.zip
    Fields: https://static.nhtsa.gov/odi/ffdd/cmpl/CMPL.txt
Both are saved in ml/data/raw/ (not committed to git; re-download with --download).

Steps:
    1. Read the tab-separated file straight from the zip in chunks, so the
       1.6 GB text file is never loaded into memory at once.
    2. Keep vehicle complaints (not tyres/equipment) for model year 2005+.
       Older complaints often name detailed sub-components, which is where
       most Cooling and Exhaust examples come from.
    3. Map each component description to one of our 8 fault categories
       (map_component and COMPONENT_RULES below). A complaint (ODINO) can
       list several components; it is dropped if none map or if they map to
       more than one category, so every training row has exactly one label.
    4. Turn the complaint text into one 0/1 column per symptom using the
       keyword rules in ml/artifacts/symptom_keywords.json. Drop complaints
       with no symptoms.
    5. Cap every class at 3,000 complaints (random sample, random_state=42).
       The remaining imbalance is handled at training time with
       class_weight="balanced".
    6. Save ml/data/processed/diagnosis.csv and EDA plots in reports/diagnosis_eda/.

Usage:
    python ml/prepare_diagnosis_data.py              # use the files in ml/data/raw/
    python ml/prepare_diagnosis_data.py --download   # download them first
"""
import argparse
import json
import sys
import urllib.request
import zipfile
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # draw to files, no window needed
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

# The keyword rules are shared with the web app, which uses them on the technician's notes.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.services.symptom_text import compile_rules, term_to_regex  # noqa: E402,F401

RANDOM_STATE = 42
MIN_MODEL_YEAR = 2005
MAX_PER_CLASS = 3_000  # complaints kept per fault category at most
MIN_CLASS_WARNING = 300  # classes smaller than this are flagged in the output
CHUNK_SIZE = 100_000  # rows read at a time

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "ml" / "data" / "raw"
RAW_ZIP = RAW_DIR / "FLAT_CMPL.zip"
OUTPUT_CSV = ROOT / "ml" / "data" / "processed" / "diagnosis.csv"
VOCAB_PATH = ROOT / "ml" / "artifacts" / "symptom_vocab.json"
KEYWORDS_PATH = ROOT / "ml" / "artifacts" / "symptom_keywords.json"
EDA_DIR = ROOT / "reports" / "diagnosis_eda"

DOWNLOADS = {
    "https://static.nhtsa.gov/odi/ffdd/cmpl/FLAT_CMPL.zip": RAW_ZIP,
    "https://static.nhtsa.gov/odi/ffdd/cmpl/CMPL.txt": RAW_DIR / "CMPL.txt",
}

# Columns we keep, by position in the file (0-based; CMPL.txt numbers them from 1).
# Everything else (owner city/state, VIN, dealer details, ...) is never loaded.
COLUMNS = {
    1: "odino",        # field 2:  complaint reference number (repeated per component)
    3: "make",         # field 4:  MAKETXT
    4: "model",        # field 5:  MODELTXT
    5: "year",         # field 6:  YEARTXT (9999 = unknown)
    11: "component",   # field 12: COMPDESC, e.g. "SERVICE BRAKES, HYDRAULIC:FOUNDATION COMPONENTS"
    19: "text",        # field 20: CDESCR, the complaint description
    45: "prod_type",   # field 46: PROD_TYPE, V = vehicle (T = tyre, E = equipment, C = child seat)
}

# ---------------------------------------------------------------------------
# Component -> fault category mapping
# ---------------------------------------------------------------------------
# NHTSA component descriptions are paths, most general first, e.g.
#   "ENGINE AND ENGINE COOLING:COOLING SYSTEM:RADIATOR ASSEMBLY"
#
# The older "ENGINE AND ENGINE COOLING" group holds three of our categories,
# so it is split by looking at the rest of the path (ENGINE_GROUP_RULES):
#   ...COOLING...  -> Cooling   (radiator, fan, water pump, hoses)
#   ...EXHAUST...  -> Exhaust   (manifold, muffler, catalytic converter,
#                                EGR/PCV/DEF emission control)
#   ...ENGINE...   -> Engine
# Only the part AFTER the group name is searched, because the group name
# itself contains "COOLING". The bare group name with no sub-path is
# ambiguous (engine or cooling?) and is dropped.
# Note: "POWER TRAIN:...:COOLING UNIT AND LINES" (transmission cooler) is
# not in this group, so it correctly stays Transmission.
ENGINE_GROUP = "ENGINE AND ENGINE COOLING"
ENGINE_GROUP_RULES = [  # checked in order on the sub-path
    ("COOLING", "Cooling"),
    ("EXHAUST", "Exhaust"),
    ("ENGINE", "Engine"),
]

# All other components: checked in order; the FIRST prefix that the
# component description starts with decides the category, so specific
# sub-components come before their general parent.
# None means "deliberately not mapped" (the row is dropped).
COMPONENT_RULES = [
    ("ENGINE", "Engine"),
    # Brakes: service (foot) brakes of every type, plus the parking brake.
    ("SERVICE BRAKES", "Brakes"),
    ("PARKING BRAKE", "Brakes"),
    # Electrical: battery, charging, wiring, instruments and lights. Driver
    # assistance systems (ADAS) are software/sensor faults, not workshop
    # electrical repairs, so they are dropped.
    ("ELECTRICAL SYSTEM:ADAS", None),
    ("ELECTRICAL SYSTEM", "Electrical"),
    ("EXTERIOR LIGHTING", "Electrical"),
    # Transmission: NHTSA's "POWER TRAIN" covers gearbox, clutch and driveline.
    ("POWER TRAIN", "Transmission"),
    # Steering & Suspension.
    ("STEERING", "Steering & Suspension"),
    ("SUSPENSION", "Steering & Suspension"),
    # Fuel System: petrol, diesel and the newer combined "fuel/propulsion" group.
    ("FUEL/PROPULSION SYSTEM", "Fuel System"),
    ("FUEL SYSTEM", "Fuel System"),
    # Not mapped (anything not listed above is also dropped): air bags, seat
    # belts, structure, wheels, tyres, speed control, collision avoidance,
    # visibility/wipers, "UNKNOWN OR OTHER", etc.
]


def map_component(component):
    """Return the fault category for one NHTSA component description, or None."""
    component = str(component).strip().upper()

    if component.startswith(ENGINE_GROUP):
        sub_path = component[len(ENGINE_GROUP):].lstrip(":")
        for keyword, category in ENGINE_GROUP_RULES:
            if keyword in sub_path:
                return category
        return None  # bare group name or unknown sub-system: ambiguous

    for prefix, category in COMPONENT_RULES:
        if component.startswith(prefix):
            return category
    return None


def load_symptom_rules():
    """The compiled keyword rules: a list of (code, rule_regex, ignore_regex)."""
    try:
        return compile_rules(VOCAB_PATH, KEYWORDS_PATH)
    except ValueError as error:
        raise SystemExit(str(error))


def add_symptom_columns(df, rules):
    """Add one 0/1 column per symptom code based on df["text"]."""
    text = df["text"].fillna("").str.lower()
    for code, rule_re, ignore_re in rules:
        checked = text.str.replace(ignore_re, " ", regex=True) if ignore_re else text
        df[code] = checked.str.contains(rule_re, regex=True).astype("uint8")
    return df


# ---------------------------------------------------------------------------
# Pipeline steps
# ---------------------------------------------------------------------------
def download_raw_files():
    """Download the NHTSA flat file and field definitions into ml/data/raw/."""
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    for url, dest in DOWNLOADS.items():
        print(f"Downloading {url} ...")
        urllib.request.urlretrieve(url, dest)
        print(f"  saved {dest} ({dest.stat().st_size / 1e6:.0f} MB)")


def read_and_filter(rules):
    """Steps 1-3 (row level) and symptom extraction, chunk by chunk.

    Only rows that survive the filters are kept, and only the columns we
    need, so memory stays small. The complaint text is kept only for rows
    with at least one symptom (the others are dropped later anyway).
    """
    counts = {"raw_rows": 0, "vehicle_rows": 0, "mapped_rows": 0}
    kept = []
    # Open the text file inside the zip as a stream. (Passing the .zip path
    # straight to pandas makes it decompress the whole 1.6 GB file into memory.)
    with zipfile.ZipFile(RAW_ZIP) as archive, archive.open(archive.namelist()[0]) as raw_file:
        reader = pd.read_csv(
            raw_file,
            sep="\t",
            header=None,
            usecols=list(COLUMNS),
            dtype=str,
            quoting=3,  # csv.QUOTE_NONE: quotes in complaint text are ordinary characters
            encoding="latin-1",
            on_bad_lines="skip",
            chunksize=CHUNK_SIZE,
        )
        for chunk in reader:
            kept.append(_filter_chunk(chunk, rules, counts))
            print(f"  read {counts['raw_rows']:>9,} rows, kept {counts['mapped_rows']:>7,}", end="\r")
    print()
    return pd.concat(kept, ignore_index=True), counts


def _filter_chunk(chunk, rules, counts):
    """Apply the row filters and symptom extraction to one chunk.

    Updates the running `counts` and returns the rows that are kept.
    """
    chunk = chunk.rename(columns=COLUMNS)
    counts["raw_rows"] += len(chunk)

    year = pd.to_numeric(chunk["year"], errors="coerce")
    chunk = chunk[(chunk["prod_type"] == "V") & (year >= MIN_MODEL_YEAR) & (year < 9999)].copy()
    counts["vehicle_rows"] += len(chunk)

    chunk["fault"] = chunk["component"].map(map_component)
    chunk = chunk[chunk["fault"].notna()].copy()
    counts["mapped_rows"] += len(chunk)

    chunk = add_symptom_columns(chunk, rules)
    symptom_cols = [code for code, _, _ in rules]
    chunk.loc[chunk[symptom_cols].sum(axis=1) == 0, "text"] = ""
    return chunk.drop(columns="prod_type")


def one_row_per_complaint(df, symptom_cols):
    """Merge the per-component rows of each complaint (ODINO).

    Complaints whose components map to more than one category are dropped.
    """
    df["year"] = df["year"].astype(int)
    n_categories = df.groupby("odino")["fault"].nunique()
    single = n_categories[n_categories == 1].index
    df = df[df["odino"].isin(single)]

    agg = {"make": "first", "model": "first", "year": "first", "fault": "first",
           "text": "max",  # identical per complaint ("" only if it had no symptoms)
           "component": lambda s: "; ".join(sorted(set(s)))}
    agg.update({code: "max" for code in symptom_cols})
    merged = df.groupby("odino", as_index=False).agg(agg)
    return merged, int((n_categories > 1).sum())


def downsample(df):
    """Keep at most MAX_PER_CLASS complaints per class (random sample, random_state=42).

    Smaller classes are kept whole; training uses class_weight="balanced"
    to make up for the remaining imbalance.
    """
    parts = [
        group.sample(n=min(len(group), MAX_PER_CLASS), random_state=RANDOM_STATE)
        for _, group in df.groupby("fault")
    ]
    return pd.concat(parts).sort_values("odino").reset_index(drop=True)


def save_plots(before, final, symptom_cols, names):
    """Save class-count and symptom-frequency charts to reports/diagnosis_eda/."""
    EDA_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Class counts before and after downsampling.
    order = before["fault"].value_counts().index
    counts = pd.DataFrame({
        "Before downsampling": before["fault"].value_counts(),
        "After downsampling": final["fault"].value_counts(),
    }).reindex(order)
    ax = counts.plot.bar(figsize=(10, 5), color=["#adb5bd", "#0d6efd"], width=0.8)
    ax.set_title("Complaints per fault category")
    ax.set_xlabel("")
    ax.set_ylabel("Complaints")
    ax.tick_params(axis="x", rotation=30)
    for container in ax.containers:
        ax.bar_label(container, fontsize=8)
    plt.tight_layout()
    plt.savefig(EDA_DIR / "class_counts.png", dpi=150)
    plt.close()

    # 2. How often each symptom appears in the final training set.
    freq = final[symptom_cols].sum().sort_values()
    labels = [f"{code}  {names[code]}" for code in freq.index]
    fig, ax = plt.subplots(figsize=(10, 9))
    ax.barh(labels, freq.values, color="#0d6efd")
    ax.set_title("Symptom frequency in the training set")
    ax.set_xlabel("Complaints with this symptom")
    ax.bar_label(ax.containers[0], fontsize=8, padding=2)
    plt.tight_layout()
    plt.savefig(EDA_DIR / "symptom_frequency.png", dpi=150)
    plt.close()

    # 3. Number of symptoms found per complaint.
    per_row = final[symptom_cols].sum(axis=1)
    fig, ax = plt.subplots(figsize=(8, 4.5))
    per_row.value_counts().sort_index().plot.bar(ax=ax, color="#0d6efd")
    ax.set_title("Symptoms detected per complaint")
    ax.set_xlabel("Number of symptoms")
    ax.set_ylabel("Complaints")
    ax.tick_params(axis="x", rotation=0)
    plt.tight_layout()
    plt.savefig(EDA_DIR / "symptoms_per_complaint.png", dpi=150)
    plt.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--download", action="store_true", help="download the raw files first")
    args = parser.parse_args()

    if args.download:
        download_raw_files()
    if not RAW_ZIP.exists():
        raise SystemExit(f"{RAW_ZIP} not found. Run with --download, or download it manually from "
                         f"{next(iter(DOWNLOADS))}")

    rules = load_symptom_rules()
    symptom_cols = [code for code, _, _ in rules]
    names = {item["code"]: item["name"] for item in json.loads(VOCAB_PATH.read_text())}

    print(f"Reading {RAW_ZIP.name} in chunks of {CHUNK_SIZE:,} rows ...")
    rows, counts = read_and_filter(rules)

    complaints, multi = one_row_per_complaint(rows, symptom_cols)
    counts["single_category_complaints"] = len(complaints)
    counts["multi_category_complaints_dropped"] = multi

    with_symptoms = complaints[complaints[symptom_cols].sum(axis=1) > 0].copy()
    counts["complaints_with_symptoms"] = len(with_symptoms)

    final = downsample(with_symptoms)
    counts["final_rows"] = len(final)

    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    columns = ["odino", "make", "model", "year", "component", "text", "fault"] + symptom_cols
    final[columns].rename(columns={"text": "complaint_text"}).to_csv(OUTPUT_CSV, index=False)

    save_plots(with_symptoms, final, symptom_cols, names)

    # Summary for the written report.
    freq = final[symptom_cols].sum().sort_values(ascending=False)
    summary = {
        "counts": counts,
        "class_distribution_before_downsampling": with_symptoms["fault"].value_counts().to_dict(),
        "class_distribution_final": final["fault"].value_counts().to_dict(),
        "symptom_frequency_final": freq.to_dict(),
    }
    (EDA_DIR / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")

    print("\nRows after each step")
    print(f"  1. raw rows read                              {counts['raw_rows']:>10,}")
    print(f"  2. vehicle complaints, model year {MIN_MODEL_YEAR}+       {counts['vehicle_rows']:>10,}")
    print(f"  3. component maps to a fault category         {counts['mapped_rows']:>10,}  (rows)")
    print(f"     -> merged into one category per complaint  {counts['single_category_complaints']:>10,}  "
          f"(complaints; {multi:,} with >1 category dropped)")
    print(f"  4. at least one symptom detected              {counts['complaints_with_symptoms']:>10,}")
    print(f"  5. after capping at {MAX_PER_CLASS:,} per class          {counts['final_rows']:>10,}")

    print("\nClass distribution (before cap -> final)")
    before = with_symptoms["fault"].value_counts()
    after = final["fault"].value_counts()
    for fault in before.index:
        flag = "   <-- under 300" if after[fault] < MIN_CLASS_WARNING else ""
        print(f"  {fault:<24}{before[fault]:>7,} -> {after[fault]:>6,}{flag}")

    print("\nMost common symptoms")
    for code, n in freq.head(5).items():
        print(f"  {code} {names[code]:<48}{n:>6,}")
    print("Least common symptoms")
    for code, n in freq.tail(5).items():
        print(f"  {code} {names[code]:<48}{n:>6,}")
    rare = freq[freq < 30]
    print("Symptoms in fewer than 30 rows:", "none" if rare.empty else "")
    for code, n in rare.items():
        print(f"  {code} {names[code]:<48}{n:>6,}")

    print(f"\nSaved {OUTPUT_CSV.relative_to(ROOT)} and plots in {EDA_DIR.relative_to(ROOT)}/")


if __name__ == "__main__":
    main()
