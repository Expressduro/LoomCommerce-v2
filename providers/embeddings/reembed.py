"""Re-embedding utility for LLM08 Vector & Embedding Weaknesses (Section 10.1)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.db.models import BehaviorRule, Example, GapCluster, KnowledgeEntry
from providers.embeddings.local_multilingual import get_embedding_provider


async def reembed_all_entries(session: AsyncSession, tenant_id: str) -> dict[str, int]:
    provider = get_embedding_provider()
    updated = {"knowledge": 0, "rules": 0, "examples": 0, "clusters": 0}

    for entry in (
        await session.execute(select(KnowledgeEntry).where(KnowledgeEntry.tenant_id == tenant_id))
    ).scalars():
        text = " | ".join([entry.statement, *(entry.canonical_questions or [])])
        entry.embedding = provider.embed(text)
        entry.embedding_version = provider.model_version
        updated["knowledge"] += 1

    for rule in (
        await session.execute(select(BehaviorRule).where(BehaviorRule.tenant_id == tenant_id))
    ).scalars():
        rule.trigger_embedding = provider.embed(f"{rule.trigger_description} | {rule.instruction}")
        updated["rules"] += 1

    for ex in (
        await session.execute(select(Example).where(Example.tenant_id == tenant_id))
    ).scalars():
        ex.embedding = provider.embed(ex.input_text)
        updated["examples"] += 1

    for cl in (
        await session.execute(select(GapCluster).where(GapCluster.tenant_id == tenant_id))
    ).scalars():
        cl.embedding = provider.embed(cl.representative_question)
        updated["clusters"] += 1

    await session.commit()
    return updated
