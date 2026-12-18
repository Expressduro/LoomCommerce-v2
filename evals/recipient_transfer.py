"""Standalone transfer checks. Cases are separate from reviewed examples and release fixtures."""

import json
from pathlib import Path

from core.search_rules import SearchRule
from providers.catalog.query import parse

RULE = SearchRule(
    products=["bag", "backpack"],
    attribute="recipient age",
    unit="years",
    minimum=13,
    maximum=17,
    evidence="capacity",
    evidence_units=["litres", "L"],
    search_terms="adjustable",
)
CASES = Path(__file__).parent / "datasets" / "recipient_transfer.jsonl"


def run(path=CASES):
    scores = []
    for line in path.read_text(encoding="utf8").splitlines():
        case = json.loads(line)
        q = case["text"]
        if hasattr(RULE, "assess"):
            action, age = RULE.assess(q)
        else:
            action, age = ("apply", RULE.value(q)) if RULE.match(q) else ("skip", None)
        ok = action == case["action"]
        if action == "apply":
            query = RULE.query(q)
            ok = (
                ok
                and age == case["age"]
                and parse(query) == (case["subject"] + " adjustable", None, case["upper"], "")
            )
        scores.append(dict(id=case["id"], passed=ok, action=action))
    return scores


if __name__ == "__main__":
    scores = run()
    print(sum(s["passed"] for s in scores), len(scores))
    print([s["id"] for s in scores if not s["passed"]])
