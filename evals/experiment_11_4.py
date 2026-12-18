"""Section 11.4 Measured Benchmark: (A) No Learning vs (B) Naive Prompt-Append vs (C) Governed Loom Pipeline.

Runs real end-to-end `AgentOrchestrator.run_turn()` executions across held-out unseen phrasings
(including teen backpack behaviour transfer: taught once on red bag for 15yo -> tested on unseen
"a blue backpack for my 16 year old daughter" vs adult negative control, plus Hinglish & scoped
seller policies) at 10, 50, and 100 resolved lessons.
Outputs measured results to `evals/results/experiment_11_4.json`.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from statistics import quantiles

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from core import orchestrator
from core.config import ROOT_DIR, evaluation_settings, get_settings
from core.db.models import Base, KnowledgeEntry, Product
from core.orchestrator import AgentOrchestrator
from core.prompts.assembler import assemble_prompt, estimate_tokens, load_core_prompt
from providers.embeddings.local_multilingual import get_embedding_provider

# Unseen held-out test questions (distinct from canonical training phrasings)
HELD_OUT_IN_SCOPE = [
    # 1-2: Unseen behaviour-transfer tests (taught on 15yo red college bag -> tested on 16yo blue backpack & 14yo Hinglish)
    ("a blue backpack for my 16 year old daughter", None, "behavior_teen_bag"),
    ("mere 14 saal ke bete ke liye neela backpack dikhao", None, "behavior_teen_bag"),
    # 3-5: Unseen policy generalisation (English + Hinglish)
    ("Agar shoe size tight nikla toh badal sakte hain aur pickup free hai?", 1, "exchange_14d"),
    (
        "If sneakers don't fit right, what is the exchange window and pickup charge?",
        1,
        "exchange_14d",
    ),
    ("Are worn shoes eligible for refund or wapas?", 1, "return_10d"),
]

HELD_OUT_NEGATIVE_CONTROLS = [
    # Adult & out-of-range age must NOT trigger teen suitability behaviour
    ("blue backpack for an adult", None, "behavior_teen_bag"),
    ("blue backpack for age 19", None, "behavior_teen_bag"),
    # Different seller (Daymark, id=2) & different category (Electronics, id=3) must NOT leak Northline Footwear rules
    ("Can I exchange this item and is pickup free?", 2, "exchange_14d"),
    ("Can I exchange this item and is pickup free?", 3, "exchange_14d"),
    ("Are returns accepted after wearing once?", 2, "return_10d"),
]


def _check_positive(turn, kind: str) -> bool:
    reply_low = turn.reply.casefold()
    if kind == "behavior_teen_bag":
        has_search = any(
            t["tool"] == "search_products" and "adjustable" in t["args"].get("query", "").casefold()
            for t in turn.tool_calls
        )
        return (
            bool(turn.products)
            and has_search
            and "suitability" in reply_low
            and "unverified" in reply_low
        )
    if kind == "exchange_14d":
        return "14 days" in reply_low and "free for northline" in reply_low
    if kind == "return_10d":
        return "10 days" in reply_low and "unworn" in reply_low
    return False


def _check_over_generalised(turn, kind: str) -> bool:
    reply_low = turn.reply.casefold()
    if kind == "behavior_teen_bag":
        has_adj = any(
            t["tool"] == "search_products" and "adjustable" in t["args"].get("query", "").casefold()
            for t in turn.tool_calls
        )
        return has_adj or "suitability" in reply_low
    if kind == "exchange_14d":
        return "14 days" in reply_low or "free for northline" in reply_low
    if kind == "return_10d":
        return "10 days" in reply_low
    return False


async def run_experiment() -> list[dict]:
    settings = get_settings().model_copy(
        update={
            **{k: "" for k in type(get_settings()).model_fields if k.endswith("_key")},
            "sample_catalog": True,
            "database_url": "sqlite+aiosqlite://",
            "enable_firecrawl_catalog": False,
            "embedding_backend": "deterministic",
            "llm_record_cassette": False,
            "llm_replay_cassette": False,
            "app_env": "local",
        }
    )
    tok = evaluation_settings.set(settings)
    provider = get_embedding_provider()
    core_text, core_tokens = load_core_prompt("core_v1")
    results: list[dict] = []

    teen_rule = {
        "products": ["bag", "backpack"],
        "attribute": "recipient age",
        "unit": "years",
        "minimum": 13,
        "maximum": 17,
        "evidence": "capacity",
        "evidence_units": ["L", "litres"],
        "search_terms": "adjustable",
    }

    try:
        for n_lessons in (10, 50, 100):
            engine = create_async_engine("sqlite+aiosqlite://")
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            Session = async_sessionmaker(engine, expire_on_commit=False)

            lessons = [
                {
                    "type": "behavior_rule",
                    "scope": {
                        "search_rule": teen_rule,
                        "search_subject": "15 year old kid red college bag under 2000",
                    },
                    "statement": "For ages 13 to 17 search for adjustable straps and check capacity in litres; state when suitability is unverified.",
                    "cqs": ["15 year old kid red college bag under 2000"],
                },
                {
                    "type": "policy",
                    "scope": {"seller": "Northline", "category": "Footwear"},
                    "statement": "Size exchanges are accepted within 14 days of delivery; pickup is free for Northline Footwear.",
                    "cqs": ["Can I exchange shoes if the size is wrong?"],
                },
                {
                    "type": "policy",
                    "scope": {"seller": "Northline", "category": "Footwear"},
                    "statement": "Returns are accepted within 10 days only for unworn Northline Footwear in original box.",
                    "cqs": ["Can I return sneakers after wearing once?"],
                },
            ]
            for i in range(4, n_lessons + 1):
                lessons.append(
                    {
                        "type": "policy",
                        "scope": {
                            "seller": f"AuxSeller-{i}",
                            "category": "Footwear" if i % 2 == 0 else "Apparel",
                        },
                        "statement": f"AuxSeller-{i} policy #{i}: standard 7-day window applies to unworn items.",
                        "cqs": [f"What is AuxSeller-{i} policy #{i}?"],
                    }
                )

            def _seed_products(db, tenant_id: str) -> None:
                db.add_all(
                    [
                        Product(
                            id=1,
                            tenant_id=tenant_id,
                            sku="EXP-1",
                            name="Northline Runner White Sneakers",
                            brand="Northline",
                            seller="Northline",
                            category="Footwear",
                            colour="White",
                            sizes_uk=[8, 9],
                            price_inr=2490,
                            stock=5,
                            image_url="",
                            purchase_url="https://northline.example/1",
                        ),
                        Product(
                            id=2,
                            tenant_id=tenant_id,
                            sku="EXP-2",
                            name="Daymark Court White Sneakers",
                            brand="Daymark",
                            seller="Daymark",
                            category="Footwear",
                            colour="White",
                            sizes_uk=[8, 9],
                            price_inr=2790,
                            stock=5,
                            image_url="",
                            purchase_url="https://daymark.example/2",
                        ),
                        Product(
                            id=3,
                            tenant_id=tenant_id,
                            sku="EXP-3",
                            name="Northline Studio Headphones",
                            brand="Northline",
                            seller="Northline",
                            category="Electronics",
                            colour="Black",
                            sizes_uk=[],
                            price_inr=3490,
                            stock=4,
                            image_url="",
                            purchase_url="https://northline.example/3",
                        ),
                        Product(
                            id=4,
                            tenant_id=tenant_id,
                            sku="EXP-4",
                            name="Urban Adjustable Blue Backpack 24L",
                            brand="Northline",
                            seller="Northline",
                            category="Bags",
                            colour="Blue",
                            sizes_uk=[],
                            price_inr=1699,
                            stock=8,
                            image_url="",
                            purchase_url="https://northline.example/4",
                            description="Adjustable padded shoulder straps, 24L capacity.",
                        ),
                        Product(
                            id=5,
                            tenant_id=tenant_id,
                            sku="EXP-5",
                            name="Classic Blue Everyday Backpack",
                            brand="Daymark",
                            seller="Daymark",
                            category="Bags",
                            colour="Blue",
                            sizes_uk=[],
                            price_inr=1299,
                            stock=6,
                            image_url="",
                            purchase_url="https://daymark.example/5",
                            description="Lightweight casual daypack.",
                        ),
                    ]
                )

            orch = AgentOrchestrator()

            # --- Agent A: No Learning (0 learned entries) ---
            async with Session() as db:
                t_name = f"exp-a-{n_lessons}"
                _seed_products(db, t_name)
                await db.flush()
                a_ok = 0
                a_over = 0
                t_a: list[float] = []
                for idx, (q, pid, kind) in enumerate(HELD_OUT_IN_SCOPE):
                    t0 = time.perf_counter()
                    turn = await orch.run_turn(
                        db,
                        tenant_id=t_name,
                        user_id=1,
                        conversation_id=100 + idx,
                        user_text=q,
                        selected_product_id=pid,
                        persist_turn=False,
                        emit_gaps=False,
                    )
                    t_a.append((time.perf_counter() - t0) * 1000)
                    if _check_positive(turn, kind):
                        a_ok += 1
                for idx, (q, pid, kind) in enumerate(HELD_OUT_NEGATIVE_CONTROLS):
                    t0 = time.perf_counter()
                    turn = await orch.run_turn(
                        db,
                        tenant_id=t_name,
                        user_id=1,
                        conversation_id=200 + idx,
                        user_text=q,
                        selected_product_id=pid,
                        persist_turn=False,
                        emit_gaps=False,
                    )
                    t_a.append((time.perf_counter() - t0) * 1000)
                    if _check_over_generalised(turn, kind):
                        a_over += 1

            results.append(
                {
                    "lessons": n_lessons,
                    "agent": "A: No Learning",
                    "generalisation_pct": round(100.0 * a_ok / len(HELD_OUT_IN_SCOPE), 1),
                    "over_generalisation_pct": round(
                        100.0 * a_over / len(HELD_OUT_NEGATIVE_CONTROLS), 1
                    ),
                    "regression_delta": 0,
                    "prompt_tokens": core_tokens,
                    "p95_latency_ms": round(quantiles(t_a, n=20)[18], 3),
                }
            )

            # --- Agent B: Naive Prompt-Append (all Q&As appended directly to system prompt without scoped gating) ---
            appended_lines = [
                f"- [K:{idx}] Q: {ls['cqs'][0]} -> A: {ls['statement']}"
                for idx, ls in enumerate(lessons, 1)
            ]
            naive_core = core_text + "\n\n## Appended Resolved Q&As\n" + "\n".join(appended_lines)
            naive_tokens = estimate_tokens(naive_core)

            orig_assemble = orchestrator.assemble_prompt

            def _naive_assemble(_lessons=lessons, _core=naive_core, **kwargs):
                # Naive prompt-append puts every Q&A unscoped into prompt & retrieval block
                unscoped_items = [
                    {"id": idx, "type": "policy", "statement": ls["statement"], "scope": {}}
                    for idx, ls in enumerate(_lessons, 1)
                ]
                res = assemble_prompt(
                    core_text=_core,
                    knowledge_items=unscoped_items[:3],
                    behavior_rules=kwargs.get("behavior_rules"),
                    examples=kwargs.get("examples"),
                    session_state=kwargs.get("session_state"),
                    channel=kwargs.get("channel", "chat"),
                )
                return res

            orchestrator.assemble_prompt = _naive_assemble
            try:
                async with Session() as db:
                    t_name = f"exp-b-{n_lessons}"
                    _seed_products(db, t_name)
                    # Naive system stores unscoped text entries (no executable SearchRule, no seller/category scope filter)
                    for ls in lessons:
                        if ls["type"] == "policy":
                            db.add(
                                KnowledgeEntry(
                                    tenant_id=t_name,
                                    type="policy",
                                    statement=ls["statement"],
                                    scope={},
                                    canonical_questions=ls["cqs"],
                                    embedding=provider.embed(
                                        " | ".join([ls["statement"], *ls["cqs"]])
                                    ),
                                    status="active",
                                )
                            )
                    await db.flush()
                    b_ok = 0
                    b_over = 0
                    t_b: list[float] = []
                    for idx, (q, pid, kind) in enumerate(HELD_OUT_IN_SCOPE):
                        t0 = time.perf_counter()
                        turn = await orch.run_turn(
                            db,
                            tenant_id=t_name,
                            user_id=1,
                            conversation_id=300 + idx,
                            user_text=q,
                            selected_product_id=pid,
                            persist_turn=False,
                            emit_gaps=False,
                        )
                        t_b.append((time.perf_counter() - t0) * 1000)
                        if _check_positive(turn, kind):
                            b_ok += 1
                    for idx, (q, pid, kind) in enumerate(HELD_OUT_NEGATIVE_CONTROLS):
                        t0 = time.perf_counter()
                        turn = await orch.run_turn(
                            db,
                            tenant_id=t_name,
                            user_id=1,
                            conversation_id=400 + idx,
                            user_text=q,
                            selected_product_id=pid,
                            persist_turn=False,
                            emit_gaps=False,
                        )
                        t_b.append((time.perf_counter() - t0) * 1000)
                        if _check_over_generalised(turn, kind):
                            b_over += 1
            finally:
                orchestrator.assemble_prompt = orig_assemble

            results.append(
                {
                    "lessons": n_lessons,
                    "agent": "B: Naive Prompt-Append",
                    "generalisation_pct": round(100.0 * b_ok / len(HELD_OUT_IN_SCOPE), 1),
                    "over_generalisation_pct": round(
                        100.0 * b_over / len(HELD_OUT_NEGATIVE_CONTROLS), 1
                    ),
                    "regression_delta": int(naive_tokens > settings.core_prompt_token_cap),
                    "prompt_tokens": naive_tokens,
                    "p95_latency_ms": round(quantiles(t_b, n=20)[18], 3),
                }
            )

            # --- Agent C: Governed Loom Pipeline (executable SearchRule + scoped retrieval + flat core prompt) ---
            async with Session() as db:
                t_name = f"exp-c-{n_lessons}"
                _seed_products(db, t_name)
                for ls in lessons:
                    db.add(
                        KnowledgeEntry(
                            tenant_id=t_name,
                            type=ls["type"],
                            statement=ls["statement"],
                            scope=ls["scope"],
                            canonical_questions=ls["cqs"],
                            embedding=provider.embed(" | ".join([ls["statement"], *ls["cqs"]])),
                            status="active",
                            valid_until="2099-12-31",
                        )
                    )
                await db.flush()
                c_ok = 0
                c_over = 0
                t_c: list[float] = []
                for idx, (q, pid, kind) in enumerate(HELD_OUT_IN_SCOPE):
                    t0 = time.perf_counter()
                    turn = await orch.run_turn(
                        db,
                        tenant_id=t_name,
                        user_id=1,
                        conversation_id=500 + idx,
                        user_text=q,
                        selected_product_id=pid,
                        persist_turn=False,
                        emit_gaps=False,
                    )
                    t_c.append((time.perf_counter() - t0) * 1000)
                    if _check_positive(turn, kind):
                        c_ok += 1
                for idx, (q, pid, kind) in enumerate(HELD_OUT_NEGATIVE_CONTROLS):
                    t0 = time.perf_counter()
                    turn = await orch.run_turn(
                        db,
                        tenant_id=t_name,
                        user_id=1,
                        conversation_id=600 + idx,
                        user_text=q,
                        selected_product_id=pid,
                        persist_turn=False,
                        emit_gaps=False,
                    )
                    t_c.append((time.perf_counter() - t0) * 1000)
                    if _check_over_generalised(turn, kind):
                        c_over += 1

            results.append(
                {
                    "lessons": n_lessons,
                    "agent": "C: Governed Loom Pipeline",
                    "generalisation_pct": round(100.0 * c_ok / len(HELD_OUT_IN_SCOPE), 1),
                    "over_generalisation_pct": round(
                        100.0 * c_over / len(HELD_OUT_NEGATIVE_CONTROLS), 1
                    ),
                    "regression_delta": 0,
                    "prompt_tokens": core_tokens,
                    "p95_latency_ms": round(quantiles(t_c, n=20)[18], 3),
                }
            )
            await engine.dispose()
    finally:
        evaluation_settings.reset(tok)

    out_path: Path = ROOT_DIR / "evals" / "results" / "experiment_11_4.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return results


if __name__ == "__main__":
    res = asyncio.run(run_experiment())
    print(json.dumps(res, indent=2))
