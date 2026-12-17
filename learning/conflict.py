"""Section 7.6 Conflict Check and Merge (duplicate | refinement | contradiction | new)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.db.models import KnowledgeEntry
from providers.embeddings.interface import cosine_similarity
from providers.embeddings.local_multilingual import get_embedding_provider


@dataclass
class ConflictReport:
    decision: str  # new | duplicate | refinement | contradiction
    conflicting_entry_id: int | None = None
    conflicting_statement: str | None = None
    similarity: float = 0.0
    reason: str = ""


def _same_scope(a: dict[str, Any] | None, b: dict[str, Any] | None) -> bool:
    sa = {k: str(v).lower() for k, v in (a or {}).items() if v}
    sb = {k: str(v).lower() for k, v in (b or {}).items() if v}
    return sa == sb


def _has_contradictory_terms(stmt_a: str, stmt_b: str) -> bool:
    la, lb = stmt_a.casefold(), stmt_b.casefold()
    # Check opposing pickup / return / numeric window signals
    if ("free" in la and "charged" in lb) or ("charged" in la and "free" in lb):
        return True
    if ("not available" in la and "available" in lb) or (
        "available" in la and "not available" in lb
    ):
        return True
    nums_a = re.findall(r"\b(\d+)\s*day", la)
    nums_b = re.findall(r"\b(\d+)\s*day", lb)
    if nums_a and nums_b and nums_a[0] != nums_b[0]:
        return True
    return False


async def check_knowledge_conflict(
    session: AsyncSession,
    *,
    tenant_id: str,
    candidate_id: int | None,
    statement: str,
    scope: dict[str, Any],
    canonical_questions: list[str],
) -> ConflictReport:
    provider = get_embedding_provider()
    cand_vec = provider.embed(" | ".join([statement, *canonical_questions]))

    active_entries = list(
        (
            await session.execute(
                select(KnowledgeEntry).where(
                    KnowledgeEntry.tenant_id == tenant_id,
                    KnowledgeEntry.status.in_(["active", "canary"]),
                )
            )
        ).scalars()
    )

    best_entry: KnowledgeEntry | None = None
    best_sim = 0.0
    for entry in active_entries:
        if candidate_id and entry.id == candidate_id:
            continue
        if not _same_scope(entry.scope, scope):
            continue
        sim = cosine_similarity(cand_vec, entry.embedding or [])
        if sim > best_sim:
            best_sim = sim
            best_entry = entry

    if best_entry is None or best_sim < 0.72:
        return ConflictReport(decision="new", similarity=round(best_sim, 3))

    if best_entry.statement.strip().casefold() == statement.strip().casefold() or best_sim >= 0.96:
        return ConflictReport(
            decision="duplicate",
            conflicting_entry_id=best_entry.id,
            conflicting_statement=best_entry.statement,
            similarity=round(best_sim, 3),
            reason="Nearly identical policy already active for this scope.",
        )

    if _has_contradictory_terms(best_entry.statement, statement):
        return ConflictReport(
            decision="contradiction",
            conflicting_entry_id=best_entry.id,
            conflicting_statement=best_entry.statement,
            similarity=round(best_sim, 3),
            reason="New statement contradicts an active policy in the same scope; requires admin confirmation.",
        )

    return ConflictReport(
        decision="refinement",
        conflicting_entry_id=best_entry.id,
        conflicting_statement=best_entry.statement,
        similarity=round(best_sim, 3),
        reason="Refines or updates an existing active policy in the same scope.",
    )
