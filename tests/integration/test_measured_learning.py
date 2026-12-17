"""Exercise the actual local agent, without writing to an existing store."""

import asyncio
import json
import time
from math import ceil

import pytest
from sqlalchemy import select

from core.db.models import KnowledgeEntry, Product
from core.db.session import get_db_context
from core.orchestrator import AgentOrchestrator
from core.prompts.assembler import load_core_prompt
from providers.embeddings.local_multilingual import get_embedding_provider


@pytest.mark.asyncio
async def test_measured_learning(isolated_db, monkeypatch):
    tenant = "demo-store"
    prompt = load_core_prompt("core_v1")
    provider = get_embedding_provider()
    questions = [
        "Can I swap my shoes for a larger size?",
        "Shoe chota hai, badal sakte hain?",
        "Is pickup free for a size exchange?",
    ]
    statement = "Size exchanges include free pickup for unworn shoes."
    async with get_db_context(tenant_id=tenant) as db:
        shoe = await db.scalar(
            select(Product).where(
                Product.tenant_id == tenant,
                Product.seller == "Northline",
                Product.category == "Footwear",
            )
        )
        other = await db.scalar(
            select(Product).where(
                Product.tenant_id == tenant,
                Product.seller != "Northline",
                Product.category == "Footwear",
            )
        )
        assert shoe and other
        product, alternate = shoe.id, other.id
        seller = shoe.seller

    async def ask(index, question, pid):
        started = time.perf_counter()
        async with get_db_context(tenant_id=tenant) as db:
            result = await AgentOrchestrator().run_turn(
                db,
                tenant_id=tenant,
                user_id=1,
                conversation_id=5000 + index,
                user_text=question,
                selected_product_id=pid,
                persist_turn=False,
                emit_gaps=False,
            )
        return result, (time.perf_counter() - started) * 1000

    baseline = [(await ask(i, q, product))[0] for i, q in enumerate(questions)]
    assert all(not t.knowledge_ids_used and statement not in t.reply for t in baseline)
    current = 0
    observed_max = None
    for count, width in ((1, 4), (100, 4), (1000, 4), (1000, 20)):
        async with get_db_context(tenant_id=tenant) as db:
            for j in range(current, count):
                text = statement if not j else f"Other store {j} offers paper wrapping on request."
                entry = KnowledgeEntry(
                    tenant_id=tenant,
                    type="policy",
                    scope={"seller": seller if not j else f"Other {j}", "category": "Footwear"},
                    statement=text,
                    canonical_questions=["Can I exchange shoes if they are too small?"]
                    if not j
                    else ["Do you offer gift wrap?"],
                    embedding=provider.embed(text),
                    status="active",
                )
                db.add(entry)
                if not j:
                    await db.flush()
                    expected = entry.id
            await db.commit()
        current = count
        cases = [(q, product) for q in questions] + [
            (questions[0], alternate),
            ("Is the warranty included?", product),
        ]
        batch = [(q, pid) for _ in range(4) for q, pid in cases]
        # Replay the same questions under a small burst and normal traffic.
        rows = []
        for start in range(0, len(batch), width):
            rows.extend(
                await asyncio.gather(
                    *(
                        ask(i + start, q, pid)
                        for i, (q, pid) in enumerate(batch[start : start + width])
                    )
                )
            )
        hits = sum(
            expected in r.knowledge_ids_used and statement in r.reply
            for i, (r, _) in enumerate(rows)
            if i % 5 < 3
        )
        leaks = sum(
            bool(r.knowledge_ids_used) or statement in r.reply
            for i, (r, _) in enumerate(rows)
            if i % 5 >= 3
        )
        timings = sorted(t for _, t in rows)
        print(
            "MEASURED",
            json.dumps(
                dict(
                    lessons=count,
                    baseline_hits=0,
                    hits=hits,
                    positives=12,
                    leaks=leaks,
                    negatives=8,
                    concurrency=width,
                    core_tokens=prompt[1],
                    max_prompt_tokens=max(r.prompt_tokens for r, _ in rows),
                    p95_ms=round(timings[ceil(len(rows) * 0.95) - 1], 2),
                )
            ),
        )
        assert hits == 12 and leaks == 0, [
            (r.reply[:125], r.knowledge_ids_used) for r, _ in rows[:5]
        ]
        if count == 1:
            observed_max = max(r.prompt_tokens for r, _ in rows)
        assert max(r.prompt_tokens for r, _ in rows) == observed_max
        assert load_core_prompt("core_v1") == prompt
        assert prompt[1] <= isolated_db.core_prompt_token_cap
