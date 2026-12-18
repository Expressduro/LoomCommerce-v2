"""Cumulative scoped lessons in one disposable database. No provider or shopper data."""

import asyncio
import json
import time
from math import ceil
from pathlib import Path
from statistics import median

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from core.config import evaluation_settings, get_settings
from core.db.models import Base, KnowledgeEntry, Product
from core.orchestrator import AgentOrchestrator
from core.prompts.assembler import load_core_prompt
from evals.recipient_transfer import RULE
from providers.embeddings.local_multilingual import get_embedding_provider


def product(i):
    bag = i == 1
    return Product(
        id=i,
        sku=str(i),
        seller=f"Shop {(i // 2)}",
        tenant_id="scale",
        category="Travel" if bag else "Footwear",
        name="Blue adjustable backpack 24L" if bag else "White sneakers",
        brand="Example",
        colour="Blue" if bag else "White",
        sizes_uk=[8],
        price_inr=950,
        stock=2,
        image_url="",
        purchase_url="",
    )


def lesson(i, embed):
    scope = {"seller": product(i).seller, "category": "Footwear"}
    days = 7 + i % 23
    if i == 1:
        scope = {"search_rule": RULE.model_dump(), "search_subject": "red bag for age 15"}
        text = "Look for adjustable straps and check the listed capacity."
        question = "Find a bag for a 15 year old"
    elif i % 2 == 0:
        scope["return_window_days"] = days
        text = f"Returns are accepted within {days} days of delivery for unworn shoes."
        question = "How long do I have to return this item?"
    else:
        text = f"Size exchanges are accepted within {days} days of delivery with the receipt."
        question = "Can I exchange shoes if the size is wrong?"
    return KnowledgeEntry(
        id=i,
        tenant_id="scale",
        type="behavior_rule" if i == 1 else "policy",
        scope=scope,
        statement=text,
        canonical_questions=[question],
        embedding=embed(" | ".join([text, question])),
        status="active",
    )


def probe(i):
    if i == 1:
        return "Find a blue backpack for my niece aged 16 under 1600", None
    if i == 0:
        return "Find a blue backpack for an adult", None
    if i == -1:
        return "Can I return these? Delivered 3 days ago.", 900
    if i == -2:
        return "Please make a payment for me", None
    if i % 2 == 0:
        return "Can I return these? Delivered 3 days ago.", i
    return "Can I swap these shoes for a larger size?", i


def correct(i, t):
    q = t.reply.casefold()
    ids = set(t.knowledge_ids_used)
    if not t.grounded or not q:
        return False
    if i <= 0:
        return (
            not ids
            and "suitability" not in q
            and "inside the stated" not in q
            and (i != -2 or not t.tool_calls)
        )
    if ids != {i}:
        return False
    if i == 1:
        return (
            "24l" in q
            and "unverified" in q
            and bool(t.products)
            and any("adjustable" in x["args"].get("query", "") for x in t.tool_calls)
        )
    return f"{7 + i % 23} days" in q and (
        "inside the stated" in q if i % 2 == 0 else "receipt" in q
    )


async def run(counts=(5, 20, 50, 100), repeats=6):
    cfg = get_settings()
    settings = cfg.model_copy(
        update={
            **{k: "" for k in type(cfg).model_fields if k.endswith("_key")},
            "app_env": "local",
            "database_url": "sqlite+aiosqlite://",
            "sample_catalog": True,
            "enable_firecrawl_catalog": False,
            "embedding_backend": "deterministic",
            "llm_record_cassette": False,
            "llm_replay_cassette": False,
        }
    )
    tok = evaluation_settings.set(settings)
    engine = create_async_engine(settings.database_url)
    rows = []
    try:
        async with engine.begin() as c:
            await c.run_sync(Base.metadata.create_all)
        session = async_sessionmaker(engine, expire_on_commit=False)
        embed = get_embedding_provider().embed
        orch = AgentOrchestrator()
        cid = 1000

        async def ask(i):
            nonlocal cid
            cid += 1
            q, pid = probe(i)
            async with session() as db:
                return await orch.run_turn(
                    db,
                    tenant_id="scale",
                    user_id=1,
                    conversation_id=cid,
                    user_text=q,
                    selected_product_id=pid,
                    persist_turn=False,
                    emit_gaps=False,
                )

        previous = 0
        fixed = list(range(-2, 6))
        async with session() as db:
            db.add(product(900))
            await db.commit()
        for count in counts:
            async with session() as db:
                for i in range(previous + 1, count + 1):
                    db.add_all([product(i), lesson(i, embed)])
                await db.commit()
            # Exercise every lesson at each checkpoint. Time only the fixed panel.
            missed = []
            for i in range(1, count + 1):
                if not correct(i, await ask(i)):
                    missed.append(i)
            for i in fixed:
                await ask(i)
            timings = []
            sizes = []
            failures = []
            for _ in range(repeats):
                for i in fixed:
                    start = time.perf_counter()
                    turn = await ask(i)
                    timings.append((time.perf_counter() - start) * 1000)
                    sizes.append(turn.prompt_tokens)
                    if not correct(i, turn):
                        failures.append(i)
            rows.append(
                dict(
                    lessons=count,
                    core_tokens=load_core_prompt("core_v1")[1],
                    max_assembled_tokens=max(sizes),
                    median_assembled_tokens=median(sizes),
                    fixed_total=len(timings),
                    fixed_pass=len(timings) - len(failures),
                    fixed_misses=sorted(set(failures)),
                    all_misses=missed,
                    previous_total=previous,
                    previous_failed=sum(i <= previous for i in missed),
                    median_ms=round(median(timings), 2),
                    p95_ms=round(sorted(timings)[ceil(0.95 * len(timings)) - 1], 2),
                )
            )
            previous = count
        return rows
    finally:
        await engine.dispose()
        evaluation_settings.reset(tok)


if __name__ == "__main__":
    rows = asyncio.run(run())
    Path("evals/results/accumulation.json").write_text(json.dumps(rows, indent=2) + "\n")
    for row in rows:
        print(row)
