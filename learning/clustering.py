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
    if cl_cat and in_cat and cl_cat != in_cat and not (product_id and cl.product_id == product_id):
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

    # A published strategy defines a shared meaning across its reviewed synonyms
    # and ranges. Cluster later misses by this identity, never by price alone.
    strategy_groups = []
    if cause_class == "SEARCH_MISS" and open_clusters:
        from core.db.models import KnowledgeEntry
        from core.search_rules import SearchRule

        today = datetime.now(UTC).date().isoformat()
        active = await session.scalars(
            select(KnowledgeEntry).where(
                KnowledgeEntry.tenant_id == tenant_id,
                KnowledgeEntry.status == "active",
                KnowledgeEntry.scope["search_rule"].as_string().is_not(None),
            )
        )
        strategy_groups = [
            (entry.id, SearchRule.model_validate(entry.scope["search_rule"]))
            for entry in active
            if not any(d and d < today for d in (entry.review_by, entry.valid_until))
        ]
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
        from core.item_features import overview

        if cause_class == "KNOWLEDGE_MISSING" and (
            overview(canonical_question) is not None
            or overview(cl.representative_question) is not None
        ):
            if (
                product_id != cl.product_id
                or overview(canonical_question) is None
                or overview(cl.representative_question) is None
            ):
                continue
            sim = 1.0
        elif cause_class in {"OUT_OF_SCOPE", "AMBIGUOUS", "SEARCH_MISS"}:
            from core.intent import reply_key, search_lesson_key

            key = search_lesson_key if cause_class == "SEARCH_MISS" else reply_key
            if cause_class == "SEARCH_MISS":
                from core.search_rules import clean_search, recipient
                from providers.catalog.query import parse, without_colours, words

                def context_key(text):
                    matched = [rid for rid, rule in strategy_groups if rule.match(text)]
                    if len(matched) == 1:
                        return ("strategy", matched[0])
                    age = recipient(text)
                    if age is None:
                        return search_lesson_key(text)
                    subject, _, _, size = parse(clean_search(text))
                    return ("recipient", age, tuple(sorted(words(without_colours(subject)))), size)

                key = context_key
            left, right = key(canonical_question), key(cl.representative_question)
            if not left or not right:
                continue
            if left != right:
                # Keep prices, sizes, colours and numerical conditions intact.
                # A search with the same constraints and a sufficiently specific
                # shared subject can group with a more conversational wording.
                if (
                    cause_class != "SEARCH_MISS"
                    or len(left) != 4
                    or len(right) != 4
                    or not isinstance(left[0], tuple)
                    or not isinstance(right[0], tuple)
                ):
                    continue
                from providers.catalog.query import colours

                a, b = set(left[0]), set(right[0])
                shared = a & b
                if (
                    left[1:] != right[1:]
                    or set(colours(canonical_question)) != set(colours(cl.representative_question))
                    or {w for w in a if w.isdigit()} != {w for w in b if w.isdigit()}
                    or len(shared) < 3
                    or not (a <= b or b <= a)
                    or len(shared) / len(a | b) < 0.5
                    or {"not", "without", "except", "avoid", "exclude"} & (a ^ b)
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
