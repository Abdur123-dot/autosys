"""Build the vehicle catalogue (makes and their models) for the diagnosis form.

Source: the same NHTSA complaints file as ml/prepare_diagnosis_data.py
(ml/data/raw/FLAT_CMPL.zip). The processed diagnosis.csv is a balanced
SAMPLE (at most 3,000 complaints per fault), which leaves common Omani makes
such as Mitsubishi or Land Rover with almost no models, so this script counts
over ALL vehicle complaints instead.

Steps:
    1. Read make, model, year and product type from the raw file in chunks
       (the 1.6 GB text file is never loaded at once).
    2. Keep vehicle complaints (PROD_TYPE V) for model year 2005+, the same
       population the diagnosis model was trained on.
    3. Count each complaint (ODINO) once: the file has one row per component.
    4. Merge spelling variants of a make (MERCEDES BENZ -> MERCEDES-BENZ) and
       of a model (ES350 / ES 350); drop NHTSA's "REDUNDANT ..." duplicate
       records and motorcycle models (the workshop repairs cars).
    5. Keep the 25 makes with the most complaints, plus the makes common in
       Oman (OMAN_MAKES) if they are not already in.
    6. For each make, keep models with at least MIN_COMPLAINTS complaints,
       sorted alphabetically, with tidy capitalisation (TOYOTA -> Toyota,
       RAV4 stays RAV4).
    7. Add the Gulf-market vehicles from the manual list
       ml/data/gulf_models.json: they are not sold in the US, so NHTSA has
       no complaints about them.
         - "models": Gulf models of makes already in the catalogue (Hilux,
           Patrol, Pajero, ...). Each make records them as "gulf_models".
         - "gulf_only_makes": whole makes with no NHTSA data (MG, Geely,
           Haval, ...), added with "gulf_only": true and 0 complaints.
    8. Write ml/artifacts/vehicle_catalogue.json (read by the web app).

Usage:
    python ml/build_vehicle_catalogue.py
"""
import json
import re
import zipfile
from collections import Counter
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
RAW_ZIP = ROOT / "ml" / "data" / "raw" / "FLAT_CMPL.zip"
OUTPUT_JSON = ROOT / "ml" / "artifacts" / "vehicle_catalogue.json"
GULF_MODELS_JSON = ROOT / "ml" / "data" / "gulf_models.json"

MIN_MODEL_YEAR = 2005   # same window as ml/prepare_diagnosis_data.py
TOP_MAKES = 25          # makes with the most complaints
MIN_COMPLAINTS = 20     # a model needs this many complaints to be listed
CHUNK_SIZE = 200_000

# Makes common in Oman, added if they are not in the top 25 (raw spelling).
OMAN_MAKES = ["TOYOTA", "NISSAN", "HYUNDAI", "KIA", "MITSUBISHI", "HONDA", "LEXUS", "FORD",
              "CHEVROLET", "GMC", "MAZDA", "SUZUKI", "ISUZU", "LAND ROVER", "MERCEDES-BENZ", "BMW"]

# Different spellings of the same make in the raw file.
MAKE_ALIASES = {"MERCEDES BENZ": "MERCEDES-BENZ", "LANDROVER": "LAND ROVER"}

# Raw file columns by position (0-based; CMPL.txt numbers them from 1).
COLUMNS = {1: "odino", 3: "make", 4: "model", 5: "year", 45: "prod_type"}

# --- cleaning ---------------------------------------------------------------
# The complaints file also covers motorcycles; the workshop repairs cars and
# light vans, so motorcycle models of the listed makes are left out.
MOTORCYCLE_MODELS = {
    "BMW": r"^(C|F|G|K|R|S) ?\d{3,4}",                     # R 1200 GS, K1600B, S 1000 RR
    "HONDA": r"^(CBR|CMX|CRF|GL|VTX?|CB|NC|SHADOW|REBEL|GOLD ?WING)\d*",
    "SUZUKI": r"^(AN|GSX|VL|VZR|SV|DL|BOULEVARD|HAYABUSA|BURGMAN)",
}


def is_listed_model(make, model):
    """False for NHTSA's "REDUNDANT ..." duplicate records and for motorcycles."""
    if model.startswith("REDUNDANT"):
        return False
    pattern = MOTORCYCLE_MODELS.get(make)
    return not (pattern and re.match(pattern, model))


def model_key(model):
    """Spellings that differ only in spaces or punctuation count as one model.

    "ES350" and "ES 350", "XL7" and "XL-7" both give the same key.
    """
    return re.sub(r"[^A-Z0-9]", "", model)


# --- capitalisation ---------------------------------------------------------
# Short words (3 letters or less) are usually abbreviations (CR-V, ES, SRX)
# and stay in capitals. These are real words or names instead.
TITLE_WORDS = {"FIT", "RIO", "ION", "VUE", "SKY", "ONE", "KIA", "RAM", "FE", "AM", "EVO", "IN",
               "AND"}
# Longer words that are abbreviations and stay in capitals.
UPPER_WORDS = {"PHEV", "CVPI", "AMG"}
# BMW writes the letter after its model number in lower case (328i, 335d).
BMW_NUMBER = re.compile(r"^(M?\d{3})([A-Z]{1,2})$")
BMW_ELECTRIC = {"I3": "i3", "I4": "i4", "I5": "i5", "I7": "i7", "IX": "iX"}


def tidy_part(part, make=""):
    """Capitalise one word, or one piece of a hyphenated word."""
    if part == "AND":
        return "and"
    if part in UPPER_WORDS:
        return part
    if part in TITLE_WORDS:
        return part.title()
    if make == "BMW":
        if part in BMW_ELECTRIC:
            return BMW_ELECTRIC[part]
        match = BMW_NUMBER.match(part)
        if match:
            return match.group(1) + match.group(2).lower()
    if any(ch.isdigit() for ch in part):
        if re.fullmatch(r"\d+[A-Z]{3,}", part):     # 4RUNNER -> 4Runner, 4MATIC -> 4Matic
            return re.sub(r"[A-Z]+$", lambda m: m.group(0).title(), part)
        if re.fullmatch(r"[A-Z]{4,}\d+", part):     # MAZDA3 -> Mazda3, SPECTRA5 -> Spectra5
            return part.title()
        return part                                  # RAV4, F-150, CX-5, GS450H
    if len(part) <= 3:
        return part
    return part.title()


def tidy(name, make=""):
    """Tidy a make or model: 'LAND ROVER' -> 'Land Rover', 'SANTA FE' -> 'Santa Fe'.

    Hyphenated words are tidied piece by piece (CTS-V, C-Max, Plug-In).
    'AND' is lower case only inside a name, never as its first word.
    """
    words = ["-".join(tidy_part(p, make) for p in w.split("-")) for w in name.split()]
    if words and words[0] == "and":
        words[0] = "And"
    return " ".join(words)


def clean(series):
    """Upper-case, trim, squeeze spaces and write '&' as 'AND' (the raw file is inconsistent)."""
    return (series.fillna("").str.upper().str.strip()
            .str.replace("&", " AND ", regex=False).str.replace(r"\s+", " ", regex=True))


# --- counting ---------------------------------------------------------------
def count_complaints(raw_zip=RAW_ZIP):
    """Complaints per make and per (make, model), each complaint counted once.

    Returns:
        (Counter of makes, Counter of (make, model)), total complaints
    """
    seen = set()
    makes, models = Counter(), Counter()
    with zipfile.ZipFile(raw_zip) as archive, archive.open(archive.namelist()[0]) as raw_file:
        reader = pd.read_csv(raw_file, sep="\t", header=None, usecols=list(COLUMNS), dtype=str,
                             quoting=3, encoding="latin-1", on_bad_lines="skip",
                             chunksize=CHUNK_SIZE)
        for chunk in reader:
            chunk = chunk.rename(columns=COLUMNS)
            year = pd.to_numeric(chunk["year"], errors="coerce")
            chunk = chunk[(chunk["prod_type"] == "V") & (year >= MIN_MODEL_YEAR) & (year < 9999)]
            make = clean(chunk["make"]).replace(MAKE_ALIASES)
            model = clean(chunk["model"])
            for odino, mk, md in zip(chunk["odino"], make, model):
                if odino in seen or not mk or not md:
                    continue
                seen.add(odino)
                makes[mk] += 1
                models[(mk, md)] += 1
            print(f"  {len(seen):>9,} complaints counted", end="\r")
    print()
    return makes, models, len(seen)


def build_catalogue(makes, models):
    """Choose the makes and their models (see the module docstring, steps 5-6)."""
    chosen = [m for m, _ in makes.most_common(TOP_MAKES)]
    chosen += [m for m in OMAN_MAKES if m not in chosen]
    entries = []
    for make in chosen:
        # Group spellings of one model; the total decides, the commonest spelling is shown.
        groups = {}
        for (mk, md), n in models.items():
            if mk == make and is_listed_model(make, md):
                total, best, best_n = groups.get(model_key(md), (0, md, 0))
                groups[model_key(md)] = (total + n, md if n > best_n else best, max(n, best_n))
        listed = sorted({tidy(best, make) for total, best, _ in groups.values()
                         if total >= MIN_COMPLAINTS}, key=str.lower)
        entries.append({"make": tidy(make), "complaints": makes[make], "models": listed,
                        "gulf_only": False})
    return sorted(entries, key=lambda e: e["make"].lower())


def add_gulf_models(entries, gulf_models):
    """Step 7: merge the hand-written Gulf-market models into the catalogue.

    Args:
        entries: the list from build_catalogue() (changed in place).
        gulf_models: {make: [models]} from ml/data/gulf_models.json, written
            as they should appear (no capitalisation is applied).

    A Gulf model that is already listed (same letters and digits, e.g. "Yaris")
    is not added twice. Makes that are not in the catalogue are skipped.

    Returns:
        The makes in gulf_models that are not in the catalogue.
    """
    by_make = {e["make"]: e for e in entries}
    for make, models in gulf_models.items():
        entry = by_make.get(make)
        if entry is None:
            continue
        known = {model_key(m.upper()) for m in entry["models"]}
        added = sorted({m for m in models if model_key(m.upper()) not in known}, key=str.lower)
        entry["models"] = sorted(entry["models"] + added, key=str.lower)
        entry["gulf_models"] = added
    return sorted(set(gulf_models) - set(by_make))


def add_gulf_only_makes(entries, gulf_only_makes):
    """Step 7b: add makes sold in the Gulf but not in the US (MG, Geely, ...).

    Each becomes a catalogue entry flagged "gulf_only": true, with 0 complaints
    (there is no NHTSA data) and its models A-Z, all listed as "gulf_models".
    If such a make is already in the catalogue (it appeared in the US data
    after all), its models are merged with add_gulf_models() instead and it
    keeps its NHTSA figures.

    Returns:
        The names of the makes that were added as new entries.
    """
    # Matched ignoring case, then merged under the catalogue's own spelling.
    present = {e["make"].lower(): e["make"] for e in entries}
    added = []
    for make, models in gulf_only_makes.items():
        if make.lower() in present:
            add_gulf_models(entries, {present[make.lower()]: models})
            continue
        listed = sorted(set(models), key=str.lower)
        entries.append({"make": make, "complaints": 0, "models": listed,
                        "gulf_models": listed, "gulf_only": True})
        added.append(make)
    entries.sort(key=lambda e: e["make"].lower())
    return added


def main():
    print(f"Reading {RAW_ZIP.relative_to(ROOT)} ...")
    makes, models, total = count_complaints()
    catalogue = build_catalogue(makes, models)
    gulf = json.loads(GULF_MODELS_JSON.read_text(encoding="utf-8"))
    skipped = add_gulf_models(catalogue, gulf["models"])
    if skipped:
        print(f"Gulf models skipped (make not in the catalogue): {', '.join(skipped)}")
    new_makes = add_gulf_only_makes(catalogue, gulf.get("gulf_only_makes", {}))
    OUTPUT_JSON.write_text(json.dumps({
        "source": "NHTSA ODI complaints (ml/data/raw/FLAT_CMPL.zip)",
        "built_by": "ml/build_vehicle_catalogue.py",
        "built_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "min_model_year": MIN_MODEL_YEAR,
        "min_complaints_per_model": MIN_COMPLAINTS,
        "complaints_counted": total,
        "gulf_models_from": "ml/data/gulf_models.json",
        "makes": catalogue,
    }, indent=2), encoding="utf-8")

    print(f"{total:,} vehicle complaints (model year {MIN_MODEL_YEAR}+), "
          f"{len(catalogue)} makes, {sum(len(e['models']) for e in catalogue)} models "
          f"({sum(len(e.get('gulf_models', [])) for e in catalogue)} from the Gulf list)")
    if new_makes:
        print(f"Gulf-only makes added: {', '.join(new_makes)}")
    for e in catalogue:
        if e["gulf_only"]:
            gulf_note = " (Gulf-only make)"
        else:
            gulf_note = f" (+{len(e['gulf_models'])} Gulf)" if e.get("gulf_models") else ""
        print(f"  {e['make']:<15} {e['complaints']:>7,} complaints  {len(e['models']):>3} models{gulf_note}")
    print(f"Saved {OUTPUT_JSON.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
