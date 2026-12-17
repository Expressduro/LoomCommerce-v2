"""Section 7.3 Clustering & Priority Scoring."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.db.models import GapCluster
from core.guardrails import redact_pii
from providers.embeddings.interface import cosine_similarity
from providers.embeddings.local_multilingual import get_embedding_provider, matched_policy_concepts

CANONICAL_CATEGORIES = frozenset({"footwear", "electronics", "apparel"})
SCOPE_INDEPENDENT_CAUSES = frozenset(
    {"TOOL_MISSING", "OUT_OF_SCOPE", "AMBIGUOUS", "ASR_ERROR", "POLICY_REFUSAL"}
)


def canonicalize_question(question_text: str) -> str:
    redacted = redact_pii(question_text)
    cleaned = re.sub(r"\s+", " ", redacted).strip()
    return cleaned[:280]


def compute_priority_score(
    *,
    count: int,
    last_seen: datetime,
    commercial_value: float = 1.0,
    severity: float = 1.0,
) -> float:
    now = datetime.now(UTC)
    ls = last_seen if last_seen.tzinfo else last_seen.replace(tzinfo=UTC)
    hours_ago = max(0.0, (now - ls).total_seconds() / 3600.0)
    recency_weight = 1.0 / (1.0 + (hours_ago / 24.0))
    return round(count * recency_weight * commercial_value * severity, 4)


def _scope_compatible(
    cl: GapCluster,
    *,
    cause_class: str,
    seller: str,
    category: str,
    product_id: int | None,
    signal_type: str,
) -> bool:
    if cause_class in SCOPE_INDEPENDENT_CAUSES:
        return True
    if signal_type == "missing_specification":
        return cl.product_id == product_id
    if (cl.seller or "").strip().lower() != (seller or "").strip().lower():
        return False
    cl_cat = (cl.category or "").strip().lower()
    in_cat = (category or "").strip().lower()
    if cl_cat in CANONICAL_CATEGORIES and in_cat in CANONICAL_CATEGORIES and cl_cat != in_cat:
        return False
    return True


async def find_or_create_cluster(
    session: AsyncSession,
    *,
    tenant_id: str,
    canonical_question: str,
    cause_class: str,
    seller: str,
    category: str,
    product_id: int | None,
    commercial_value: float = 1.0,
    severity: float = 1.0,
    similarity_threshold: float = 0.72,
    borderline_threshold: float = 0.55,
    signal_type: str = "",
) -> GapCluster:
    provider = get_embedding_provider()
    q_vec = provider.embed(canonical_question)
    q_concepts = matched_policy_concepts(canonical_question)

    open_clusters = list(
        (
            await session.execute(
                select(GapCluster).where(
                    GapCluster.tenant_id == tenant_id,
                    GapCluster.status == "open",
                    GapCluster.cause_class == cause_class,
                )
            )
        ).scalars()
    )

    best_cluster: GapCluster | None = None
    best_sim = 0.0
    for cl in open_clusters:
        if not _scope_compatible(
            cl,
            cause_class=cause_class,
            seller=seller,
            category=category,
            product_id=product_id,
            signal_type=signal_type,
        ):
            continue
        if cause_class in {"OUT_OF_SCOPE", "AMBIGUOUS", "SEARCH_MISS"}:
            from core.intent import reply_key, search_lesson_key

            key = search_lesson_key if cause_class == "SEARCH_MISS" else reply_key
            if not key(canonical_question) or key(canonical_question) != key(
                cl.representative_question
            ):
                continue
            sim = 1.0
        else:
            sim = cosine_similarity(q_vec, cl.embedding or [])
            if sim < similarity_threshold:
                cl_concepts = matched_policy_concepts(cl.representative_question)
                if (
                    q_concepts
                    and cl_concepts
                    and (q_concepts & cl_concepts)
                    and (sim >= borderline_threshold or (q_concepts == cl_concepts and sim >= 0.35))
                ) or (cause_class == "TOOL_MISSING" and sim >= borderline_threshold):
                    sim = similarity_threshold
        if sim > best_sim:
            best_sim = sim
            best_cluster = cl

    now = datetime.now(UTC)
    if best_cluster is not None and best_sim >= similarity_threshold:
        best_cluster.count += 1
        best_cluster.last_seen = now
        best_cluster.commercial_value = max(best_cluster.commercial_value, commercial_value)
        best_cluster.severity = max(best_cluster.severity, severity)
        best_cluster.priority_score = compute_priority_score(
            count=best_cluster.count,
            last_seen=now,
            commercial_value=best_cluster.commercial_value,
            severity=best_cluster.severity,
        )
        await session.flush()
        return best_cluster

    cluster = GapCluster(
        tenant_id=tenant_id,
        representative_question=canonical_question,
        cause_class=cause_class,
        embedding=q_vec,
        seller=seller,
        category=category,
        product_id=product_id,
        count=1,
        first_seen=now,
        last_seen=now,
        commercial_value=commercial_value,
        severity=severity,
        priority_score=compute_priority_score(
            count=1, last_seen=now, commercial_value=commercial_value, severity=severity
        ),
        status="open",
        ai_sources=[],
    )
    session.add(cluster)
    await session.flush()
    return cluster
