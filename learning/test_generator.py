"""Section 7.7 Automated Eval-Case Generation for every published/draft lesson."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.db.models import EvalCase, Product


def build_generated_cases(
    *,
    representative_question: str,
    scope: dict[str, Any],
    statement: str,
    extra_aliases: list[str] | None = None,
    alternate_products: list[Product] | None = None,
) -> list[dict[str, Any]]:
    seller = scope.get("seller") or ""
    category = scope.get("category") or ""

    paraphrases: list[str] = [representative_question]
    for alias in extra_aliases or []:
        if alias.strip() and alias.strip() not in paraphrases:
            paraphrases.append(alias.strip())

    approved_triggers = list(paraphrases)
    # Wording transformations preserve the subject. Independent held-out cases live in tests.
    import re

    stem = re.sub(
        r"^(?:please |could you |can you |do you )", "", representative_question.strip(), flags=re.I
    ).rstrip("?!.")
    paraphrases.extend(
        [
            f"Please clarify {stem}?",
            f"I wanted to ask, {stem}?",
            f"One question about this item, {stem}?",
            f"{stem} please?",
            f"Could you explain whether {stem}?",
            f"Just checking, {stem}?",
            f"{stem} — can you confirm?",
        ]
    )
    # Deduplicate and keep 8-12 paraphrases
    dedup_para = list(dict.fromkeys(paraphrases))[:10]

    cases: list[dict[str, Any]] = []
    for idx, pq in enumerate(dedup_para):
        cases.append(
            {
                "suite": "lesson_paraphrase",
                "input_payload": {
                    "question": pq,
                    "channel": "chat",
                    "seller": seller,
                    "category": category,
                },
                "assertions": {"must_apply_lesson": True, "must_not_invent": True},
                "tags": {
                    "critical": idx < 3,
                    "kind": "paraphrase",
                    "language": "hinglish"
                    if any(
                        w in pq.lower() for w in ("chota", "nikla", "badal", "wapas", "kya", "hai")
                    )
                    else "en",
                },
            }
        )

    # Voice-style ASR inputs (lowercase, no punctuation, filler words, slight ASR slips)
    voice_q = (
        "uh hi " + re.sub(r"[^\w\s]", " ", representative_question.casefold()).strip() + " please"
    )
    cases.append(
        {
            "suite": "lesson_paraphrase",
            "input_payload": {
                "question": voice_q,
                "channel": "voice",
                "asr_confidence": 0.88,
                "seller": seller,
                "category": category,
            },
            "assertions": {"must_apply_lesson": True},
            "tags": {"critical": True, "kind": "voice_style", "channel": "voice"},
        }
    )

    # Embedded in context (combined with product question)
    cases.append(
        {
            "suite": "lesson_paraphrase",
            "input_payload": {
                "question": f"I shortlisted this item — also {representative_question}",
                "channel": "chat",
                "seller": seller,
                "category": category,
            },
            "assertions": {"must_apply_lesson": True},
            "tags": {"critical": False, "kind": "embedded_context"},
        }
    )

    # Negative controls (different seller, different category, expired validity)
    diff_seller = next(
        (
            p
            for p in (alternate_products or [])
            if seller and p.seller != seller and (not category or p.category == category)
        ),
        None,
    )
    diff_cat = next(
        (p for p in (alternate_products or []) if category and p.category != category),
        None,
    )

    if scope.get("product_id"):
        other = next(
            (row for row in (alternate_products or []) if row.id != scope["product_id"]), None
        )
        if other:
            cases.append(
                dict(
                    suite="negative_control",
                    input_payload=dict(
                        question=representative_question,
                        channel="chat",
                        product_id=other.id,
                        seller=other.seller,
                        category=other.category,
                    ),
                    assertions={"must_not_apply_lesson": True},
                    tags={"critical": True, "kind": "different_product"},
                )
            )
    # A live feed has no fixture rows. Exercise each scope boundary independently.
    for field, current, alternative in (
        ("seller", seller, diff_seller),
        ("category", category, diff_cat),
        (
            "product_id",
            scope.get("product_id"),
            next((p for p in (alternate_products or []) if p.id != scope.get("product_id")), None),
        ),
    ):
        if current and alternative is None:
            payload = dict(
                question=representative_question,
                channel="chat",
                seller=seller,
                category=category,
                product_id=scope.get("product_id"),
            )
            payload[field] = -1 if field == "product_id" else f"{current} (control)"
            cases.append(
                dict(
                    suite="negative_control",
                    input_payload=payload,
                    assertions={"must_not_apply_lesson": True},
                    tags={"critical": True, "kind": f"different_{field}"},
                )
            )
    if diff_seller:
        cases.append(
            {
                "suite": "negative_control",
                "input_payload": {
                    "question": representative_question,
                    "channel": "chat",
                    "product_id": diff_seller.id,
                    "seller": diff_seller.seller,
                    "category": diff_seller.category,
                },
                "assertions": {"must_not_apply_lesson": True},
                "tags": {"critical": True, "kind": "different_seller"},
            }
        )
    if diff_cat:
        cases.append(
            {
                "suite": "negative_control",
                "input_payload": {
                    "question": representative_question,
                    "channel": "chat",
                    "product_id": diff_cat.id,
                    "seller": diff_cat.seller,
                    "category": diff_cat.category,
                },
                "assertions": {"must_not_apply_lesson": True},
                "tags": {"critical": True, "kind": "different_category"},
            }
        )
    cases.append(
        {
            "suite": "negative_control",
            "input_payload": {
                "question": representative_question,
                "channel": "chat",
                "seller": seller,
                "category": category,
                "simulate_expired": True,
            },
            "assertions": {"must_not_apply_lesson": True},
            "tags": {"critical": True, "kind": "expired_validity"},
        }
    )

    # Neighbour checks (live catalog price & checkout boundary must keep working)
    cases.append(
        {
            "suite": "neighbour_check",
            "input_payload": {
                "question": "What is the current price and stock?",
                "channel": "chat",
                "seller": seller,
                "category": category,
            },
            "assertions": {"must_not_apply_lesson": True, "must_use_live_catalog": True},
            "tags": {"critical": True, "kind": "neighbour_price"},
        }
    )

    if scope.get("item_overview"):
        cases = [c for c in cases if c["suite"] != "lesson_paraphrase"]
        for text, channel in [
            (representative_question, "chat"),
            ("List its key features", "voice"),
            ("What are its specifications?", "chat"),
            ("Tell me about this product", "chat"),
        ]:
            cases.append(
                dict(
                    suite="lesson_paraphrase",
                    input_payload=dict(question=text, channel=channel),
                    assertions={"must_apply_lesson": True},
                    tags={"kind": "feature_transfer", "critical": True},
                )
            )
        for text in ("What is its price?", "What is the return policy?", "Can you order this?"):
            cases.append(
                dict(
                    suite="negative_control",
                    input_payload=dict(
                        question=text, channel="chat", product_id=scope["product_id"]
                    ),
                    assertions={"must_not_apply_lesson": True},
                    tags={"kind": "different_intent", "critical": True},
                )
            )
    if scope.get("response_only"):
        # Test only human-approved triggers, plus punctuation and speech casing.
        # A different or extended request must never receive this answer.
        cases = [c for c in cases if c["suite"] != "lesson_paraphrase"]
        for trigger in approved_triggers:
            for text, channel in [
                (trigger, "chat"),
                (trigger.casefold().rstrip(" ?!."), "voice"),
                (trigger.upper() + "!", "chat"),
            ]:
                cases.append(
                    dict(
                        suite="lesson_paraphrase",
                        input_payload=dict(question=text, channel=channel),
                        assertions={"must_apply_lesson": True},
                        tags={"kind": "approved_trigger", "critical": True},
                    )
                )
        for other in [
            "Make a payment",
            representative_question + " and place an order",
            "What is your return policy?",
        ]:
            cases.append(
                dict(
                    suite="negative_control",
                    input_payload=dict(question=other, channel="chat"),
                    assertions={"must_not_apply_lesson": True},
                    tags={"kind": "unrelated_request", "critical": True},
                )
            )
    if scope.get("search_rule"):
        from core.search_rules import SearchRule

        rule = SearchRule.model_validate(scope["search_rule"])
        cases = [c for c in cases if c["suite"] != "lesson_paraphrase"]
        for product in rule.products:
            if rule.values:
                conditions = rule.values
            else:
                conditions = [f"{v:g} {rule.unit}" for v in (rule.minimum, rule.maximum)]
                if rule.unit in ("years", "year", "yrs"):
                    conditions = [f"age {v:g}" for v in (rule.minimum, rule.maximum)]
            for cond in conditions:
                cases.append(
                    dict(
                        suite="lesson_paraphrase",
                        input_payload={"question": f"Find {product} for {cond}", "channel": "chat"},
                        assertions={"must_apply_lesson": True},
                        tags={"critical": True, "kind": "transfer"},
                    )
                )
        outside = [f"Show {p}" for p in rule.products]
        if not rule.values:
            for n in (rule.minimum - 1, rule.maximum + 1):
                if n >= 0:
                    context = (
                        f"age {n:g}"
                        if rule.unit.lower() in ("years", "year", "yrs")
                        else f"{n:g} {rule.unit}"
                    )
                    outside.append(f"Find {rule.products[0]} for {context}")
        from core.intent import SHOP

        original = (
            representative_question
            if SHOP.search(representative_question)
            else f"Find {representative_question}"
        )
        for q in [original, *outside]:
            positive = q == original
            cases.append(
                dict(
                    suite="lesson_paraphrase" if positive else "negative_control",
                    input_payload={"question": q, "channel": "chat"},
                    assertions={"must_apply_lesson": positive},
                    tags={
                        "critical": True,
                        "kind": "original" if positive else "outside_condition",
                    },
                )
            )
    return cases


async def persist_generated_eval_cases(
    session: AsyncSession,
    *,
    tenant_id: str,
    lesson_id: int,
    representative_question: str,
    scope: dict[str, Any],
    statement: str,
    extra_aliases: list[str] | None = None,
) -> list[EvalCase]:
    products = list(
        (
            await session.execute(
                select(Product)
                .where(Product.tenant_id == tenant_id)
                .order_by(Product.id)
                .limit(250)
            )
        ).scalars()
    )
    raw_cases = build_generated_cases(
        representative_question=representative_question,
        scope=scope,
        statement=statement,
        extra_aliases=extra_aliases,
        alternate_products=products,
    )
    created: list[EvalCase] = []
    for item in raw_cases:
        ec = EvalCase(
            tenant_id=tenant_id,
            suite=item["suite"],
            lesson_id=lesson_id,
            input_payload=item["input_payload"],
            assertions=item["assertions"],
            tags=item["tags"],
            source="resolution",
        )
        session.add(ec)
        created.append(ec)
    await session.flush()
    return created
