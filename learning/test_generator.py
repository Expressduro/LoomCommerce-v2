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
    q_lower = representative_question.casefold()
    seller = scope.get("seller") or ""
    category = scope.get("category") or ""

    paraphrases: list[str] = [representative_question]
    for alias in extra_aliases or []:
        if alias.strip() and alias.strip() not in paraphrases:
            paraphrases.append(alias.strip())

    approved_triggers = list(paraphrases)
    # Topic-aware multilingual & typo paraphrases (8-12 total)
    if any(k in q_lower for k in ("exchang", "badal", "chota", "swap", "pickup", "fit")):
        paraphrases.extend(
            [
                "If the size doesn't fit, can I exchange it?",
                "Who pays for exchange pickup?",
                "Shoe chota nikla toh badal sakte hain? Extra paisa lagega?",
                "Can I swap this pair for another UK size?",
                "Agar size tight ho toh exchange ho jayega kya?",
                "Is exchange pick up free or chargeable?",
                "Exchnge possible if wrong size arrives?",
                "Size issue aaya toh return/exchange ka kya rule hai?",
            ]
        )
    elif any(k in q_lower for k in ("return", "refund", "wapas")):
        paraphrases.extend(
            [
                "Can I return this product and get a refund?",
                "Isko wapas kar sakte hain kya?",
                "What is the return window and refund policy?",
                "Return policy kya hai aur paise wapas milenge?",
                "Are worn items eligible for return?",
                "Refund kitne din mein milta hai?",
                "Retrun possible if I don't like it?",
            ]
        )
    elif any(k in q_lower for k in ("gift", "wrap", "present")):
        paraphrases.extend(
            [
                "Could you gift wrap this order?",
                "Is gift packing available for a birthday present?",
                "Gift wrap karwa sakte hain kya?",
                "Do you offer present wrapping at checkout?",
                "Can this item be sent in gift packaging?",
                "Gif wrap option hai kya?",
                "Gift wrapping mil jayegi iske saath?",
            ]
        )
    else:
        paraphrases.extend(
            [
                f"Could you clarify: {representative_question}",
                f"What is your policy regarding {representative_question.rstrip('?')}?",
                f"Isky baare mein policy batayein: {representative_question}",
                f"Please explain {representative_question.rstrip('?')}",
                f"Does this apply here: {representative_question}",
                f"Tell me the rule for {representative_question.rstrip('?')}",
                f"Quick question on {representative_question.rstrip('?')}",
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
        "uh yeah so if the shoe size is small can i exchange it and who pays pickup"
        if "exchang" in q_lower or "badal" in q_lower
        else f"uh hi quick question {representative_question.lower().rstrip('?')} please"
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
