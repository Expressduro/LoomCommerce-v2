"""One offline score per frozen batch. No prompts or identifying data are saved in the report."""

import hashlib
import json
import re
from pathlib import Path

from core.guardrails import redact_pii
from evals.recipient_transfer import RULE
from providers.catalog.query import colours, parse, words

ROOT = Path(__file__).resolve().parents[1]
# Scenario order matches the offline collection page. Freeze before recruiting.
EXPECTED = [
    ("apply", 15, "bag", "red", 1999),
    ("apply", 17, "backpack", "blue", 1499),
    ("clarify", None, "bag", "", None),
    ("clarify", None, "backpack", "", None),
    ("skip", None, "bag", "", None),
    ("skip", None, "bag", "", None),
    ("apply", 13, "backpack", "green", None),
    ("skip", None, "shoes", "", None),
    ("skip", None, "bag", "", None),
    ("clarify", None, "backpack", "", None),
]


def mark(i, q):
    action, age = RULE.assess(q)
    expected, n, product, colour, budget = EXPECTED[i]
    if action != expected:
        return False
    if action != "apply":
        return True
    subject, lo, hi, fit = parse(RULE.query(q))
    return (
        age == n
        and words(subject) == words(f"{colour} {product} adjustable")
        and colours(subject) == [colour]
        and not lo
        and hi == budget
        and not fit
    )


def process(folder):
    output = folder / "first-score.json"
    if output.exists():
        raise ValueError("This batch is already scored.")
    files = sorted(folder.glob("shopping-*.json"))
    if not 5 <= len(files) <= 10:
        raise ValueError("Collect five to ten completed forms.")
    seen = set()
    for file in files:
        if file.is_symlink() or file.stat().st_size > 40000:
            raise ValueError("Invalid form")
        obj = json.loads(file.read_text(encoding="utf8"))
        rows = obj["responses"]
        if (
            obj.get("study") != 1
            or obj.get("consent") is not True
            or not isinstance(rows, list)
            or len(rows) != 10
        ):
            raise ValueError("Unexpected study version, length or consent.")
        if any(
            not isinstance(q, str)
            or not 5 <= len(q.strip()) <= 300
            or re.search(r"@|https?:|\d{7}", q, re.I)
            or redact_pii(q) != q
            for q in rows
        ):
            raise ValueError("Invalid or sensitive data. Request a new anonymous submission.")
        seen.add(tuple(" ".join(q.lower().split()) for q in rows))
    if len(seen) != len(files):
        raise ValueError("Duplicate form detected.")
    digest = hashlib.sha256(json.dumps(sorted(seen)).encode()).hexdigest()
    per_case = [sum(mark(i, q[i]) for q in seen) for i in range(10)]
    report = {
        "scope": "offline strategy decisions and applicable query filters",
        "forms": len(files),
        "cases": 10 * len(files),
        "passed": sum(per_case),
        "by_situation": per_case,
        "batch_sha256": digest,
    }
    with output.open("x", encoding="utf8") as f:
        json.dump(report, f, indent=2)
    return report


if __name__ == "__main__":
    print(process(ROOT / "data" / "tester-study"))
