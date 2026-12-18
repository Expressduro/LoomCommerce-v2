"""Explicit, synthetic benchmark. Shared model outputs for baseline and validation."""

import json
import random
import time
from pathlib import Path

import httpx

from core.config import get_settings
from evals.live_planner import LESSON, PROMPT, score
from gateway.providers.groq import GroqProvider

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "results" / "paired_live.json"
MODELS = ["openai/gpt-oss-20b", "openai/gpt-oss-120b"]


def tasks():
    data = json.loads((ROOT / "datasets" / "paired_live.json").read_text(encoding="utf8"))
    assert len(data) == 36 and len({x[0] for x in data}) == len(data)
    return data


def grade(plans, batch, arm):
    results = []
    for i, t in batch:
        try:
            [plan] = [
                x
                for x in plans
                if isinstance(x, dict) and type(x.get("id")) is int and x["id"] == i
            ]
            if type(plan.get("upper")) not in (int, type(None)) or not isinstance(
                plan.get("product"), str
            ):
                raise ValueError()
            card = score(plan, t, arm)
        except (ValueError, KeyError, TypeError, AttributeError):
            card = dict(action="invalid", action_ok=False, plan_ok=False)
        results.append(dict(id=i, expected=t[1], **card))
    return results


def request(model, batch, append):
    if model not in MODELS:
        raise ValueError("Use listed models only")
    key = get_settings().groq_api_key
    if not key:
        raise RuntimeError("Missing API configuration")
    body = dict(
        model=model,
        temperature=0,
        max_tokens=3400,
        reasoning_effort="low",
        response_format={"type": "json_object"},
        messages=[
            dict(role="system", content=PROMPT + (LESSON if append else "")),
            dict(role="user", content=json.dumps([dict(id=i, text=t[0]) for i, t in batch])),
        ],
    )
    for attempt in range(3):
        try:
            r = httpx.post(
                GroqProvider.BASE_URL,
                headers={"Authorization": "Bearer " + key},
                json=body,
                timeout=110,
            )
            r.raise_for_status()
            response = r.json()
            if response.get("model", "").split(":")[0] != model.split(":")[0]:
                raise ValueError("Unexpected model")
            try:
                choice = response["choices"][0]
                content = (
                    (choice["message"]["content"] or "")
                    .strip()
                    .removeprefix("```json")
                    .removeprefix("```")
                    .removesuffix("```")
                    .strip()
                )
                if choice["finish_reason"] == "length":
                    print("truncated", model, flush=True)
                plans = json.loads(content)["plans"]
                return plans if isinstance(plans, list) else []
            except (ValueError, KeyError, TypeError, IndexError):
                return []
        except (httpx.HTTPError, ValueError) as error:
            print(
                type(error).__name__,
                getattr(getattr(error, "response", None), "status_code", ""),
                flush=True,
            )
            if (
                isinstance(error, httpx.HTTPStatusError)
                and error.response.status_code == 429
                and attempt < 2
            ):
                time.sleep(36)
                continue
            return None


def main():
    data = list(enumerate(tasks()))
    random.Random(2859).shuffle(data)
    rows = json.loads(OUT.read_text()) if OUT.exists() else []
    from concurrent.futures import ThreadPoolExecutor

    def evaluate(job):
        b, model, append, batch = job
        plans = request(model, batch, append)
        print(model, b, append, len(plans) if plans is not None else "unavailable", flush=True)
        if plans is None:
            return None
        result = {
            arm: grade(plans, batch, arm)
            for arm in (["prompt"] if append else ["baseline", "reviewed"])
        }
        return dict(model=model, batch=b, append=append, scores=result)

    jobs = []
    for b, start in enumerate(range(0, len(data), 12)):
        batch = data[start : start + 12]
        for m, model in enumerate(MODELS):
            for append in [False, True] if (b + m) % 2 == 0 else [True, False]:
                if any(
                    r["model"] == model and r["batch"] == b and r["append"] == append for r in rows
                ):
                    continue
                jobs.append((b, model, append, batch))
    with ThreadPoolExecutor(2) as pool:
        for row in pool.map(evaluate, jobs):
            if row:
                rows.append(row)
                OUT.write_text(json.dumps(rows, indent=2) + "\n")
    for model in MODELS:
        for arm in ["baseline", "prompt", "reviewed"]:
            scores = [
                case for r in rows if r["model"] == model for case in r["scores"].get(arm, [])
            ]
            print(
                model,
                arm,
                len(scores),
                sum(x["action_ok"] for x in scores),
                sum(x["plan_ok"] for x in scores),
            )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--run-live-groq",
        action="store_true",
        required=True,
        help="Send synthetic cases to Groq using configured quota",
    )
    parser.parse_args()
    main()
