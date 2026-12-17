"""Ragas-style retrieval recall & scope precision checks."""

from __future__ import annotations

import asyncio

from core.db.models import KnowledgeEntry
from core.db.session import get_db_context, init_db
from core.retriever import retrieve_context
from providers.embeddings.local_multilingual import get_embedding_provider


async def evaluate_retrieval_recall() -> dict:
    await init_db()
    provider = get_embedding_provider()
    async with get_db_context(tenant_id="demo-store") as session:
        entry = KnowledgeEntry(
            tenant_id="demo-store",
            type="policy",
            statement="Exchanges accepted within 14 days; free pickup for Northline.",
            scope={"seller": "Northline", "category": "Footwear"},
            canonical_questions=[
                "Can I exchange shoes if the size is wrong?",
                "Shoe chota nikla toh badal sakte hain?",
            ],
            embedding=provider.embed(
                "Exchanges accepted within 14 days; free pickup for Northline."
            ),
            status="active",
            valid_until="2099-12-31",
        )
        session.add(entry)
        await session.flush()

        in_scope = await retrieve_context(
            session,
            tenant_id="demo-store",
            query="Shoe chota nikla toh badal sakte hain?",
            conversation_id=1,
            seller="Northline",
            category="Footwear",
        )
        out_scope = await retrieve_context(
            session,
            tenant_id="demo-store",
            query="Can I exchange this?",
            conversation_id=1,
            seller="Northline",
            category="Electronics",
        )
        await session.rollback()

    return {
        "in_scope_recall": any(k["id"] == entry.id for k in in_scope.knowledge),
        "out_of_scope_precision": all(k["id"] != entry.id for k in out_scope.knowledge),
    }


if __name__ == "__main__":
    print(asyncio.run(evaluate_retrieval_recall()))
