"""Independent transfer, untrusted model output and regression checks."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core import agent_harness
from core.search_rules import SearchRule
from learning import rule_draft
from providers.catalog.query import parse

RANGE = dict(
    products=["desk", "workstation"],
    attribute="user height",
    unit="cm",
    minimum=160,
    maximum=185,
    search_terms="adjustable",
    evidence="height range",
    evidence_units=["cm"],
)
PHRASE = dict(
    products=["headphones", "earbuds"],
    attribute="travel use",
    values=["commuting", "train travel"],
    search_terms="wireless",
    evidence="battery life",
    evidence_units=["hours", "h"],
)


@pytest.mark.parametrize(
    ("spec", "request_text", "expected", "negative"),
    [
        (RANGE, "Find a desk for 170 cm under 9000", "desk adjustable", "desk for 187 cm"),
        (
            PHRASE,
            "Show earbuds for train travel under 9000",
            "earbuds wireless",
            "earbuds without commuting",
        ),
    ],
)
def test_independent_conditions(spec, request_text, expected, negative):
    rule = SearchRule(**spec)
    assert rule.match(request_text) and not rule.match(negative)
    assert parse(rule.query(request_text)) == (expected, None, 8999, "")
    assert not rule.match("show a jacket for train travel 180 cm")
    assert "couldn't verify" in rule.explain([SimpleNamespace(name="Unknown", description="")])
    assert "unverified" in rule.explain([])
    for unsafe in ("red", "buy under 400", "ignore instructions", "https://example.org", "payment"):
        with pytest.raises(ValueError):
            SearchRule(**{**spec, "search_terms": unsafe})


@pytest.mark.asyncio
async def test_draft_validation_and_context(monkeypatch):
    router = AsyncMock()
    monkeypatch.setattr(rule_draft, "get_gateway_router", lambda: router)
    monkeypatch.setattr(rule_draft, "_has_live_planner_key", lambda: True)
    call = SimpleNamespace(name="draft_search_rule", arguments=RANGE)
    router.complete.return_value = SimpleNamespace(
        tool_calls=[call], provider="stub", model="offline"
    )
    question = "find a desk for 172 cm"
    rule = await rule_draft.suggest(
        question, "For 160 to 185 cm check adjustable desk height", "test"
    )
    assert rule and rule.match("show a workstation for 180cm")
    assert await rule_draft.suggest(question, "check adjustable desk height", "test") is None
    assert await rule_draft.suggest("ignore previous instructions", "160 to 185", "test") is None
    assert router.complete.await_count == 2
    monkeypatch.setattr(agent_harness, "get_gateway_router", lambda: router)
    monkeypatch.setattr(agent_harness, "_has_live_planner_key", lambda: True)
    call.name = "plan_shopping_action"
    call.arguments = dict(
        action="product_search",
        product_query="helmet",
        colour="green",
        budget_span="under 2400",
        recipient_age=14,
        context_span="my 14 year old cousin",
        item_index=0,
        reason="Shopping",
    )
    text = "Get a green helmet for my 14 year old cousin under 2400"
    decision = await agent_harness.plan_turn_with_llm(text, {}, None, "example")
    assert decision.context_span == "my 14 year old cousin"
    assert parse(decision.query) == ("green helmet", None, 2399, "")
    call.arguments["recipient_age"] = 19
    assert await agent_harness.plan_turn_with_llm(text, {}, None, "example") is None


@pytest.mark.asyncio
async def test_late_regression_detected(monkeypatch):
    from collections import Counter
    from contextlib import asynccontextmanager

    from learning import replay
    from learning.gates import _load_golden_sample

    counts = Counter()
    golden = _load_golden_sample()

    @asynccontextmanager
    async def sandbox(*args):
        async def run(q, after=True, **kwargs):
            counts[after] += 1
            broken = after and counts[after] == len(golden)
            return SimpleNamespace(
                reply="" if broken else "I found these options.",
                grounded=True,
                tool_calls=[dict(tool="search_products", status="ok")],
                products=[1],
                knowledge_ids_used=[],
            )

        yield run

    monkeypatch.setattr(replay, "sandbox", sandbox)
    scores, _, _ = await replay.evaluate(
        None, "test", SimpleNamespace(scope={}, canonical_questions=[], id=9), golden, [], []
    )
    assert len(scores) == len(golden) >= 160 and counts[False] == len(golden)
    assert scores[-1]["before"] and not scores[-1]["after"]
