"""Unified Learning Pipeline orchestration (Sections 3.3, 7.1-7.9)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.db.models import (
    AuditLog,
    GapCluster,
    GapEvent,
    KnowledgeEntry,
    Resolution,
)
from core.gap_detector import DetectedGapSignal
from learning.clustering import canonicalize_question, find_or_create_cluster
from learning.conflict import ConflictReport, check_knowledge_conflict
from learning.drafting import build_ai_draft_for_cluster
from learning.extraction import extract_structured_lesson
from learning.gates import run_all_gates
from learning.test_generator import persist_generated_eval_cases
from learning.triage import TEACHABLE, classify_cause, route_for_cause
from providers.embeddings.local_multilingual import get_embedding_provider


async def forget_turn_events(session, tenant_id, turn_ids):
    """Remove per-turn evidence while preserving anonymised review history."""
    await session.execute(
        delete(GapEvent).where(GapEvent.tenant_id == tenant_id, GapEvent.turn_id.in_(turn_ids))
    )


async def record_gap_signals(
    *,
    session: AsyncSession,
    tenant_id: str,
    turn_id: int,
    product_id: int | None,
    seller: str,
    category: str,
    signals: list[DetectedGapSignal],
) -> list[dict[str, Any]]:
    recorded: list[dict[str, Any]] = []
    for sig in signals:
        cause = classify_cause(sig.signal_type, sig.cause_hint, sig.question_text)
        canonical = canonicalize_question(sig.question_text)
        commercial_val = 1.5 if product_id else 1.0
        severity = 1.4 if cause in ("KNOWLEDGE_MISSING", "TOOL_MISSING") else 1.0

        cluster = await find_or_create_cluster(
            session,
            tenant_id=tenant_id,
            canonical_question=canonical,
            cause_class=cause,
            seller=seller,
            category=category,
            product_id=product_id,
            commercial_value=commercial_val,
            severity=severity,
            signal_type=sig.signal_type,
        )
        if cause in TEACHABLE and not cluster.ai_draft:
            draft_info = await build_ai_draft_for_cluster(cluster)
            cluster.ai_draft = draft_info["ai_draft"]
            cluster.ai_sources = draft_info["ai_sources"]

        ev = GapEvent(
            tenant_id=tenant_id,
            turn_id=turn_id,
            cluster_id=cluster.id,
            signal_type=sig.signal_type,
            cause_class=cause,
            confidence=sig.confidence,
            canonical_question=canonical,
            product_id=product_id,
            seller=seller,
            category=category,
            status="open",
        )
        session.add(ev)
        await session.flush()
        recorded.append(
            {
                "gap_event_id": ev.id,
                "cluster_id": cluster.id,
                "cause_class": cause,
                "route": route_for_cause(cause),
            }
        )
    return recorded


async def resolve_cluster_to_draft(
    session: AsyncSession,
    *,
    tenant_id: str,
    cluster: GapCluster,
    admin_id: int,
    admin_email: str,
    answer_text: str,
    lesson_type: str,
    scope_tags: dict[str, Any],
    risk_level: str = "normal",
    valid_until: str | None = None,
    review_by: str | None = None,
    source_refs: list[str] | None = None,
    extra_aliases: list[str] | None = None,
    trigger_description: str | None = None,
) -> dict[str, Any]:
    if cluster.cause_class == "TOOL_MISSING" or lesson_type == "not_teachable":
        res = Resolution(
            tenant_id=tenant_id,
            cluster_id=cluster.id,
            admin_id=admin_id,
            answer_text=answer_text,
            lesson_type="not_teachable",
            scope_tags=scope_tags,
            risk_level=risk_level,
            valid_until=valid_until,
            review_by=review_by,
            source_refs=source_refs or [],
            status="routed_to_engineering",
        )
        session.add(res)
        cluster.status = "backlog"
        session.add(
            AuditLog(
                tenant_id=tenant_id,
                actor_id=admin_id,
                actor_email=admin_email,
                action="Routed gap cluster to engineering backlog",
                object_type="gap_cluster",
                object_id=cluster.id,
                after_json={"lesson_type": "not_teachable"},
            )
        )
        await session.flush()
        return {"resolution_id": res.id, "status": "routed_to_engineering"}

    res = Resolution(
        tenant_id=tenant_id,
        cluster_id=cluster.id,
        admin_id=admin_id,
        answer_text=answer_text,
        lesson_type=lesson_type,
        scope_tags=scope_tags,
        risk_level=risk_level,
        valid_until=valid_until,
        review_by=review_by,
        source_refs=source_refs or [],
        status="draft",
    )
    session.add(res)
    await session.flush()

    grouped_questions = list(
        dict.fromkeys(
            q
            for q in (
                await session.scalars(
                    select(GapEvent.canonical_question)
                    .where(
                        GapEvent.tenant_id == tenant_id,
                        GapEvent.cluster_id == cluster.id,
                    )
                    .order_by(GapEvent.id.desc())
                    .limit(12)
                )
            ).all()
            if q and q.strip()
        )
    )
    merged_aliases = list(dict.fromkeys([*(extra_aliases or []), *grouped_questions]))
    trigger = scope_tags.get("search_subject") or cluster.representative_question
    if scope_tags.get("search_help") or scope_tags.get("search_rule"):
        merged_aliases = []

    structured = await extract_structured_lesson(
        answer_text=answer_text,
        lesson_type=lesson_type,
        representative_question=trigger,
        scope=scope_tags,
        valid_until=valid_until,
        resolution_id=res.id,
        extra_questions=merged_aliases,
    )

    provider = get_embedding_provider()
    embed_text = " | ".join([structured["statement"], *structured["canonical_questions"]])
    vec = provider.embed(embed_text)

    # All lesson types share a single versioned release record.
    if lesson_type == "behavior_rule" and trigger_description:
        structured["canonical_questions"] = [
            trigger_description,
            *structured["canonical_questions"],
        ]
    entry = KnowledgeEntry(
        tenant_id=tenant_id,
        resolution_id=res.id,
        type=lesson_type,
        statement=structured["statement"],
        conditions=structured["conditions"],
        exceptions=structured["exceptions"],
        scope=scope_tags,
        canonical_questions=structured["canonical_questions"],
        embedding=vec,
        embedding_version=provider.model_version,
        status="draft",
        version=1,
        provenance={
            "resolution_id": res.id,
            "admin_id": admin_id,
            "admin_email": admin_email,
            "source_refs": source_refs or [],
        },
        owner_id=admin_id,
        valid_until=valid_until,
        review_by=review_by,
    )
    session.add(entry)
    await session.flush()

    conflict: ConflictReport = await check_knowledge_conflict(
        session,
        tenant_id=tenant_id,
        candidate_id=entry.id,
        statement=entry.statement,
        scope=scope_tags,
        canonical_questions=entry.canonical_questions,
    )

    generated = await persist_generated_eval_cases(
        session,
        tenant_id=tenant_id,
        lesson_id=entry.id,
        representative_question=trigger,
        scope=scope_tags,
        statement=entry.statement,
        extra_aliases=extra_aliases,
    )

    session.add(
        AuditLog(
            tenant_id=tenant_id,
            actor_id=admin_id,
            actor_email=admin_email,
            action="Created lesson draft",
            object_type="knowledge_entry",
            object_id=entry.id,
            after_json={
                "resolution_id": res.id,
                "conflict": conflict.decision,
                "generated_cases": len(generated),
            },
        )
    )
    await session.flush()

    return {
        "resolution_id": res.id,
        "knowledge_entry_id": entry.id,
        "lesson_type": lesson_type,
        "structured_lesson": structured,
        "conflict": {
            "decision": conflict.decision,
            "conflicting_entry_id": conflict.conflicting_entry_id,
            "conflicting_statement": conflict.conflicting_statement,
            "similarity": conflict.similarity,
            "reason": conflict.reason,
        },
        "generated_cases_count": len(generated),
    }


async def run_preview_for_knowledge(
    session: AsyncSession, *, tenant_id: str, knowledge_entry_id: int
) -> dict[str, Any]:
    entry = (
        await session.execute(
            select(KnowledgeEntry).where(
                KnowledgeEntry.tenant_id == tenant_id,
                KnowledgeEntry.id == knowledge_entry_id,
            )
        )
    ).scalar_one()
    conflict = await check_knowledge_conflict(
        session,
        tenant_id=tenant_id,
        candidate_id=entry.id,
        statement=entry.statement,
        scope=entry.scope or {},
        canonical_questions=entry.canonical_questions or [],
    )
    passed, gate_results, scores = await run_all_gates(
        session, tenant_id=tenant_id, knowledge_entry=entry
    )
    return {
        "knowledge_entry_id": entry.id,
        "status": entry.status,
        "statement": entry.statement,
        "scope": entry.scope,
        "valid_until": entry.valid_until,
        "conflict": {
            "decision": conflict.decision,
            "conflicting_entry_id": conflict.conflicting_entry_id,
            "conflicting_statement": conflict.conflicting_statement,
            "similarity": conflict.similarity,
            "reason": conflict.reason,
        },
        "passed": passed,
        "gate_results": gate_results,
        "scores": scores,
    }
