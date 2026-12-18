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


@pytest.mark.parametrize(
    "text",
    [
        "A 15 inch laptop bag",
        "A bag for my son size 15",
        "Show a bag for my 11 year old and 15 year old",
        "Backpack for an adult age 15",
        "Get a bag under 15",
        "bag for my niece, 15 litres",
    ],
)
def test_disallowed_age_inference(text):
    from core.recipient_slots import SlotEvidence

    with pytest.raises(ValueError):
        SlotEvidence(recipient_age=15).verify(text)


def test_span_grounding_and_reply_boundaries():
    from core.intent import reply_key
    from core.recipient_slots import SlotEvidence

    assert (
        SlotEvidence(recipient_age=16, recipient_span="my ward, 16")
        .verify("red bag for my ward, 16")
        .age
        == 16
    )
    with pytest.raises(ValueError):
        SlotEvidence(recipient_age=16, recipient_span="my ward, 16").verify(
            "red bag for my ward, 160"
        )
    assert reply_key("Would you mind preparing a pizza for me, please?") == reply_key(
        "cook a pizza"
    )
    assert reply_key("Can you cook me a pizza without cheese?") != reply_key("cook a pizza")
    assert reply_key("Could you possibly build me a website?") == reply_key("build a website")
    assert reply_key("Can you buy me a pizza?") != reply_key("cook a pizza")


@pytest.mark.asyncio
async def test_model_recipient_evidence(monkeypatch):
    router = AsyncMock()
    monkeypatch.setattr(agent_harness, "get_gateway_router", lambda: router)
    monkeypatch.setattr(agent_harness, "_has_live_planner_key", lambda: True)
    args = dict(
        action="product_search",
        product_query="duffel",
        recipient_span="my ward, 16",
        recipient_age=16,
        budget_span="under 1800",
        colour="blue",
        item_index=0,
        reason="store search",
    )
    router.complete.return_value = SimpleNamespace(
        provider="fake",
        model="fixture",
        tool_calls=[SimpleNamespace(name="plan_shopping_action", arguments=args)],
    )
    q = "blue duffel for my ward, 16 under 1800"
    decision = await agent_harness.plan_turn_with_llm(q, {}, None, "example")
    assert decision.recipient_slot.age == 16 and parse(decision.query) == (
        "blue duffel",
        None,
        1799,
        "",
    )
    args.update(recipient_span="my teenager", age_band="teenager", recipient_age=15)
    q = "blue duffel for my teenager under 1800"
    assert await agent_harness.plan_turn_with_llm(q, {}, None, "example") is None
    args.pop("recipient_age")
    assert (
        await agent_harness.plan_turn_with_llm(q, {}, None, "example")
    ).recipient_slot.kind == "ambiguous"
    args["budget_span"] = "under 2000"
    assert await agent_harness.plan_turn_with_llm(q, {}, None, "example") is None


def test_transfer_safety_and_diversity():
    from evals.recipient_transfer import run
    from learning.gates import _load_golden_sample

    cases = run()
    assert len(cases) == 56
    assert all(r["passed"] for r in cases)
    golden = _load_golden_sample()
    assert len({case["question"].casefold() for case in golden}) >= 150


@pytest.mark.asyncio
async def test_size_not_age_or_dropped_dimension(monkeypatch):
    router = AsyncMock()
    monkeypatch.setattr(agent_harness, "get_gateway_router", lambda: router)
    monkeypatch.setattr(agent_harness, "_has_live_planner_key", lambda: True)
    args = dict(action="product_search", product_query="laptop bag", item_index=0, reason="search")
    router.complete.return_value = SimpleNamespace(
        provider="fixture",
        model="local",
        tool_calls=[SimpleNamespace(name="plan_shopping_action", arguments=args)],
    )
    q = "Find a bag for a 15 inch laptop"
    assert await agent_harness.plan_turn_with_llm(q, {}, None, "fixture") is None
    args["product_query"] = "15 inch laptop bag"
    result = await agent_harness.plan_turn_with_llm(q, {}, None, "fixture")
    assert result.recipient_slot.age is None and "15 inch" in result.query


@pytest.mark.parametrize(
    "query,age",
    [
        ("Get a bag for my son 15 yrs under 2000", 15),
        ("Blue backpack for my niece who just turned 16", 16),
        ("Ladka 15 ka hai red bag chahiye", 15),
        ("My daughter recently turned fourteen, find a bag", 14),
        ("Find a black bag for a ladki 13 ki hai", 13),
    ],
)
def test_personal_age_descriptions(query, age):
    from evals.recipient_transfer import RULE

    assert RULE.assess(query) == ("apply", age)
    assert set(parse(RULE.query(query))[0].split()) <= {
        "red",
        "blue",
        "black",
        "bag",
        "backpack",
        "adjustable",
    }


@pytest.mark.parametrize(
    "q",
    [
        "bag with 15 yrs warranty",
        "bag for my son 15 yrs warranty",
        "bag just turned 16 inches",
        "bag for a 15 inch computer",
        "bag for son 18 yrs and daughter 15 yrs",
    ],
)
def test_age_duration_and_multi_recipient_safety(q):
    from evals.recipient_transfer import RULE

    assert not RULE.match(q)


@pytest.mark.asyncio
async def test_accumulated_scopes():
    from evals.accumulation import run

    rows = await run((5, 20), 1)
    assert len({r["core_tokens"] for r in rows}) == 1
    assert all(not x["all_misses"] and not x["fixed_misses"] for x in rows)


def test_window_requires_unambiguous_report():
    from core.return_window import timing_note

    item = dict(
        id=2,
        statement="Returns are accepted within 12 days of delivery.",
        scope=dict(seller="A", category="B", return_window_days=12),
    )
    for q in [
        "Can I return it? Delivered about 9 days ago.",
        "Return after 2 weeks?",
        "Can I return it? Received 4 days ago or 20 days ago.",
        "Return it? Not delivered 21 days ago.",
        "Can I return it? Delivered 4 business days ago.",
    ]:
        assert not timing_note(q, [item], [2])
    for ids in [[], [2, 3], [4]]:
        assert not timing_note("Return? Delivered 3 days ago", [item], ids)


def test_listing_evidence_modes_and_prioritization():
    numeric = SearchRule(
        **{
            **PHRASE,
            "evidence": "memory",
            "evidence_units": ["GB"],
            "evidence_minimum": 16,
        }
    )

    def listing(description):
        return SimpleNamespace(name="Sample", description=description)

    below = listing("8 GB memory and 512 GB storage")
    unrelated = listing("512 GB storage")
    above = listing("Memory: 32 GB, 512 GB SSD")
    assert numeric.rank_products([below, unrelated, above]) == [above, unrelated, below]
    assert "below reviewed minimum" in numeric.explain([below])
    assert "meets reviewed minimum" in numeric.explain([above])
    assert "couldn't verify memory" in numeric.explain([listing("128 GB VRAM, no stated memory")])

    textual = SearchRule(
        **{
            **PHRASE,
            "evidence": "weather protection",
            "evidence_units": [],
            "evidence_terms": ["water resistant"],
        }
    )
    affirmative = listing("Water resistant enclosure")
    assert textual.rank_products([unrelated, affirmative]) == [affirmative, unrelated]
    assert "Listed weather protection" in textual.explain([affirmative])
    for description in (
        "Not water resistant",
        "Non-water resistant",
        "Water resistant not supported",
        "Indoor use only",
    ):
        assert "couldn't verify weather protection" in textual.explain([listing(description)])
    with pytest.raises(ValueError):
        SearchRule(**{**PHRASE, "evidence_terms": ["water resistant"]})


def test_conditional_return_timing():
    from core.return_window import timing_note

    item = dict(
        id=2,
        statement="Returns are accepted within 12 days of delivery.",
        scope=dict(seller="A", category="B", return_window_days=12),
    )
    assert "If you mean 8 days since delivery" in timing_note(
        "Can I return it after 8 days?", [item], [2]
    )
    assert "inside" in timing_note("Can I return it after 8 days?", [item], [2])
    assert "outside" in timing_note("Can I return it after 19 days?", [item], [2])
    assert not timing_note("Can I return it after about 8 days?", [item], [2])
