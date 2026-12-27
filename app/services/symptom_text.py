"""Find symptoms in plain English text with the keyword rules.

The same rules (ml/artifacts/symptom_keywords.json) are used twice:
    - ml/prepare_diagnosis_data.py turned complaint texts into training data;
    - the new-diagnosis page ticks symptoms from the technician's notes.
Sharing them means a note is read exactly as the training texts were. Known
limit: the rules do not understand "no", so "no coolant leak" ticks the leak.
That is why the technician checks the ticks before running the diagnosis.
"""
import json
import re
from pathlib import Path

from flask import current_app


def term_to_regex(term):
    """Whole-word/phrase regex for a keyword; a trailing * means "any ending"."""
    if term.endswith("*"):
        return r"\b" + re.escape(term[:-1])
    return r"\b" + re.escape(term) + r"\b"


def compile_rules(vocab_path, keywords_path):
    """Load the symptom codes and their keyword rules.

    Returns a list of (code, rule_regex, ignore_regex). Each symptom's rule
    is compiled into ONE regex so the text is scanned once per symptom:
    every group becomes a chain of look-aheads "(?=.*term1)(?=.*term2)"
    (all terms must appear, in any order), and the groups are joined with
    "|" (any group may match).

    Raises:
        ValueError: the two files do not list the same symptoms.
    """
    codes = [item["code"] for item in json.loads(Path(vocab_path).read_text(encoding="utf-8"))]
    rules = json.loads(Path(keywords_path).read_text(encoding="utf-8"))["rules"]
    if set(codes) != set(rules):
        raise ValueError(f"symptom_keywords.json does not match symptom_vocab.json: "
                         f"missing={sorted(set(codes) - set(rules))} extra={sorted(set(rules) - set(codes))}")
    compiled = []
    for code in codes:
        rule = rules[code]
        groups = ["".join(f"(?=.*?{term_to_regex(t)})" for t in group) for group in rule["any_of"]]
        rule_re = re.compile("^(?:" + "|".join(groups) + ")", re.DOTALL)
        ignore = rule.get("ignore", [])
        ignore_re = re.compile("|".join(term_to_regex(p) for p in ignore)) if ignore else None
        compiled.append((code, rule_re, ignore_re))
    return compiled


def symptoms_in(text, rules=None):
    """Codes of the symptoms mentioned in `text`, in vocab order."""
    text = (text or "").lower()
    if rules is None:
        rules = current_app.extensions["symptom_rules"]
    return [code for code, rule_re, ignore_re in rules
            if rule_re.search(ignore_re.sub(" ", text) if ignore_re else text)]
