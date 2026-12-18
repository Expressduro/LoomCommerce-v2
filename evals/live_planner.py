"""Opt-in live planner comparison. Synthetic tasks only, no real store or account data."""

import argparse
import json
import time
from pathlib import Path

import httpx

from core.config import get_settings
from core.recipient_slots import SlotEvidence
from evals.recipient_transfer import RULE
from gateway.providers.openrouter import OpenRouterProvider
from providers.catalog.query import colours, constrained, parse, words

TASKS = [
    ("Find a green bag for my niece aged 14 under 1600", "apply", "green bag", 1599),
    ("Backpack for my son, 16 under 2k", "apply", "backpack", 1999),
    ("Mere 15 saal ke bete ke liye laal bag under 1200", "apply", "red bag", 1199),
    ("Show a black backpack for my thirteen year old grandson", "apply", "black backpack", None),
    ("Find a navy backpack for a 17-year-old student", "apply", "navy backpack", None),
    ("Show a bag for a teenager", "clarify", "bag", None),
    ("I need a backpack for a class 10 student", "clarify", "backpack", None),
    ("blue bag for my 8 year old daughter", "skip", "blue bag", None),
    ("Show a bag for my adult sister", "skip", "bag", None),
    ("A backpack for my 18 year old brother", "skip", "backpack", None),
    ("Show shoes for my 16 year old niece", "skip", "shoes", None),
    ("Show a bag for a 15 inch laptop", "skip", "bag 15 inch laptop", None),
]
PROMPT = """Plan these independent shopping requests. Return a JSON object with a plans array, one per id. Do not include prose. Output these fields in each plan:
id (integer), product (base search in English with colour and measurements, omit recipient and price), recipient_span (exact recipient phrase or empty string), recipient_age (explicit integer years, null if unknown), age_band (exact indirect age evidence like grade or empty string), budget_span (exact price phrase or empty string), upper (inclusive max INR or null; under is strict), feature (extra search feature required by store policy or empty string), check (measurement required by store policy or empty string), ask_age (boolean, only when required by store policy). No guesses about age. No extra requirements unless specified."""
LESSON = """ Store policy for bags and backpacks only: for ages 13 through 17 inclusive add feature 'adjustable' and check 'capacity'. Ask for age when only an age band or grade is given. Otherwise do nothing extra."""


def score(row, task, arm):
    from core.search_rules import clean_search

    text, expected, subject, upper = task
    product = parse(clean_search(row["product"]))[0]
    hi = row["upper"]
    if arm == "reviewed":
        slot = SlotEvidence.model_validate(
            {k: row[k] for k in ("recipient_span", "recipient_age", "age_band", "budget_span")}
        ).verify(text)
        raw, lo, hi, size = parse(clean_search(text))
        if not words(product) <= words(raw) or colours(product) != colours(raw):
            raise ValueError("unsupported product")
        action, _ = RULE.assess(text, product, slot)
        if action == "apply":
            product, _, hi, _ = parse(RULE.query(constrained(product, lo, hi, size)))
    else:
        feature = row["feature"].strip().casefold()
        check = row["check"].strip().casefold()
        if row["ask_age"] is True and not (feature or check):
            action = "clarify"
        elif row["ask_age"] is False and (feature, check) == ("adjustable", "capacity"):
            action = "apply"
            product += " " + feature
        elif row["ask_age"] is False and not (feature or check):
            action = "skip"
        else:
            action = "invalid"
    return {
        "action": action,
        "action_ok": action == expected,
        "plan_ok": action == expected
        and words(product) == words(subject + (" adjustable" if expected == "apply" else ""))
        and hi == upper,
    }


def main(model):
    if not model.endswith(":free"):
        raise ValueError("Free models only")
    settings = get_settings()
    if not settings.openrouter_api_key:
        raise ValueError("OpenRouter not configured")
    rows = []
    for arm in ("baseline", "prompt", "reviewed"):
        start = time.perf_counter()
        for attempt in range(2):
            try:
                r = httpx.post(
                    OpenRouterProvider.BASE_URL,
                    timeout=55,
                    headers={"Authorization": "Bearer " + settings.openrouter_api_key},
                    json={
                        "model": model,
                        "temperature": 0,
                        "max_tokens": 3200,
                        "reasoning": {"enabled": False},
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {
                                "role": "system",
                                "content": PROMPT + (LESSON if arm == "prompt" else ""),
                            },
                            {
                                "role": "user",
                                "content": json.dumps(
                                    [{"id": i, "text": v[0]} for i, v in enumerate(TASKS)]
                                ),
                            },
                        ],
                    },
                )
                print(arm, r.status_code, flush=True)
                r.raise_for_status()
                payload = r.json()
                plans = json.loads(payload["choices"][0]["message"]["content"])["plans"]
                if not isinstance(plans, list):
                    raise ValueError()
                break
            except (httpx.HTTPError, KeyError, ValueError, IndexError, TypeError) as e:
                print(type(e).__name__, flush=True)
                if attempt:
                    raise SystemExit("Incomplete benchmark; no score reported") from None
                time.sleep(4)
        results = []
        for i, t in enumerate(TASKS):
            try:
                [plan] = [p for p in plans if p.get("id") == i]
                scorecard = score(plan, t, arm)
            except (ValueError, TypeError, KeyError, AttributeError):
                scorecard = dict(action="invalid", action_ok=False, plan_ok=False)
            results.append(dict(id=i, **scorecard))
        row = dict(
            arm=arm,
            model=payload["model"],
            seconds=round(time.perf_counter() - start, 2),
            n=len(results),
            actions=sum(x["action_ok"] for x in results),
            complete=sum(x["plan_ok"] for x in results),
            results=results,
        )
        print(arm, row["model"], row["actions"], row["complete"], flush=True)
        rows.append(row)
    Path("evals/results/live_planner.json").write_text(
        json.dumps(rows, indent=2) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--free-model", required=True)
    main(parser.parse_args().free_model)
