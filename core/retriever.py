"""Parallel retriever for scoped knowledge, behaviour rules, and worked examples (Section 3.2 & 7.10)."""

from __future__ import annotations

import asyncio
import hashlib
import time
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.db.models import BehaviorRule, Example, KnowledgeEntry
from providers.embeddings.interface import cosine_similarity
from providers.embeddings.local_multilingual import get_embedding_provider

_RETRIEVAL_CACHE: dict[str, tuple[float, Any]] = {}
_CACHE_TTL_SEC = 15.0


def invalidate_retrieval_cache() -> None:
    _RETRIEVAL_CACHE.clear()


def _scope_matches(
    scope: dict[str, Any] | None, seller: str | None, category: str | None, product_id: int | None
) -> bool:
    if not scope:
        return True
    s_seller = (scope.get("seller") or "").strip().lower()
    s_cat = (scope.get("category") or "").strip().lower()
    s_pid = scope.get("product_id")
    if s_pid is not None and product_id != s_pid:
        return False
    if s_seller and (not seller or seller.strip().lower() != s_seller):
        return False
    if s_cat and (not category or category.strip().lower() != s_cat):
        return False
    return True


def _canary_eligible(entry: KnowledgeEntry, conversation_id: int) -> bool:
    if entry.status == "active":
        return True
    if entry.status == "canary":
        bucket = (
            int(hashlib.md5(f"{conversation_id}:{entry.id}".encode()).hexdigest()[:4], 16) % 100
        )
        return bucket < max(0, min(100, entry.canary_pct))
    return False


@dataclass
class RetrievalBundle:
    knowledge: list[dict[str, Any]]
    behavior_rules: list[dict[str, Any]]
    examples: list[dict[str, Any]]
    best_knowledge_score: float
    retrieval_ms: float


async def retrieve_context(
    session: AsyncSession,
    *,
    tenant_id: str,
    query: str,
    conversation_id: int,
    seller: str | None = None,
    category: str | None = None,
    product_id: int | None = None,
    include_shadow_ids: set[int] | None = None,
    exclude_ids: set[int] | None = None,
    reply_only: bool = False,
    search_help: bool = False,
    top_k_knowledge: int = 4,
    top_k_rules: int = 3,
    top_k_examples: int = 2,
) -> RetrievalBundle:
    start = time.perf_counter()
    today_iso = date.today().isoformat()
    provider = get_embedding_provider()
    q_vec = provider.embed(query)

    # Fetch tenant rows concurrently (or sequentially on same AsyncSession safely)
    # Exclude unrelated scopes before loading large vector payloads. Recheck in Python.
    def compatible(field, value):
        if session.get_bind().dialect.name == "sqlite":
            key = literal_column("'$.seller'" if field == "seller" else "'$.category'")
            raw = func.json_extract(KnowledgeEntry.scope, key)
            attr = func.lower(func.trim(func.coalesce(raw, literal_column("''"))))
        else:
            attr = func.lower(func.trim(func.coalesce(KnowledgeEntry.scope[field].as_string(), "")))
        return attr.in_(["", (value or "").strip().lower()])

    knowledge = select(KnowledgeEntry).where(
        KnowledgeEntry.tenant_id == tenant_id,
        compatible("seller", seller),
        compatible("category", category),
        KnowledgeEntry.status.in_(["active", "canary"])
        | KnowledgeEntry.id.in_(include_shadow_ids or []),
    )
    rules = select(BehaviorRule).where(
        BehaviorRule.tenant_id == tenant_id, BehaviorRule.status == "active"
    )
    examples = select(Example).where(Example.tenant_id == tenant_id, Example.status == "active")
    if session.get_bind().dialect.name == "postgresql":
        # One statement, one snapshot. Never reuse another request's draft or scope.
        from sqlalchemy import JSON

        def aggregate(q):
            rows = q.subquery()
            return select(func.json_agg(rows.table_valued(), type_=JSON)).scalar_subquery()

        # Scope an immutable set of published rows to this DB transaction only.
        # Reuse across tool calls, never across customers or commit/rollback.
        tx = session.sync_session.get_transaction()
        key = (tenant_id, seller, category)
        cached = session.info.get("published_scope")
        if tx is not None and cached and cached[0] is tx and cached[1] == key:
            published, r_rows, e_rows = cached[2]
        else:
            live = select(KnowledgeEntry).where(
                KnowledgeEntry.tenant_id == tenant_id,
                compatible("seller", seller),
                compatible("category", category),
                KnowledgeEntry.status.in_(["active", "canary"]),
            )
            k, r, e = (
                await session.execute(
                    select(aggregate(live), aggregate(rules), aggregate(examples))
                )
            ).one()
            published = [KnowledgeEntry(**item) for item in (k or [])]
            r_rows = [BehaviorRule(**item) for item in (r or [])]
            e_rows = [Example(**item) for item in (e or [])]
            session.info["published_scope"] = (
                session.sync_session.get_transaction(),
                key,
                (published, r_rows, e_rows),
            )
        k_rows = list(published)
        for candidate_id in include_shadow_ids or ():
            # Use the in-transaction candidate so expiry and negative controls
            # observe changes made by the reviewer. Drafts never enter the cache.
            candidate = await session.get(KnowledgeEntry, candidate_id)
            if candidate is not None and candidate.tenant_id == tenant_id:
                k_rows = [item for item in k_rows if item.id != candidate_id]
                k_rows.append(candidate)
    else:
        k_rows = list((await session.execute(knowledge)).scalars())
        r_rows = list((await session.execute(rules)).scalars())
        e_rows = list((await session.execute(examples)).scalars())

    scored_k: list[tuple[float, KnowledgeEntry]] = []
    typed_rules, typed_examples = [], []
    for entry in k_rows:
        if (entry.scope or {}).get("search_rule"):
            continue  # executable strategies never become policy text
        if entry.statement.startswith("Extract a structured atomic commerce lesson"):
            continue  # quarantine legacy prompt echoes until re-reviewed
        if exclude_ids and entry.id in exclude_ids:
            continue
        is_shadow_allowed = include_shadow_ids and entry.id in include_shadow_ids
        if not is_shadow_allowed and not _canary_eligible(entry, conversation_id):
            continue
        if entry.valid_until and entry.valid_until < today_iso:
            continue
        if entry.review_by and entry.review_by < today_iso:
            continue
        if not _scope_matches(entry.scope, seller, category, product_id):
            continue

        if bool((entry.scope or {}).get("response_only")) != reply_only:
            continue
        if bool((entry.scope or {}).get("search_help")) != search_help:
            continue
        if reply_only:
            from core.intent import reply_key, search_lesson_key

            key = search_lesson_key if search_help else reply_key

            if key(query) and any(key(query) == key(q) for q in entry.canonical_questions or []):
                scored_k.append((1.0, entry))
            continue
        from core.item_features import overview

        feature_question = overview(query)
        if (entry.scope or {}).get("item_overview"):
            if (
                feature_question is not None
                and product_id
                and entry.scope.get("product_id") == product_id
            ):
                scored_k.append((1.0, entry))
            continue
        if feature_question is not None:
            continue
        sim = max(
            cosine_similarity(q_vec, entry.embedding or []),
            cosine_similarity(q_vec, provider.embed(entry.statement)),
        )
        for cq in entry.canonical_questions or []:
            sim = max(sim, cosine_similarity(q_vec, provider.embed(cq)))
        trigger = (entry.canonical_questions or [entry.statement])[0]
        if entry.type == "behavior_rule":
            if sim >= 0.45:
                typed_rules.append(
                    dict(
                        id=entry.id,
                        release_id=entry.id,
                        instruction=entry.statement,
                        trigger_description=trigger,
                        score=round(sim, 4),
                    )
                )
            continue
        if entry.type == "example":
            if sim >= 0.48:
                typed_examples.append(
                    dict(
                        id=entry.id,
                        release_id=entry.id,
                        input_text=trigger,
                        ideal_output=entry.statement,
                        score=round(sim, 4),
                    )
                )
            continue
        if sim >= 0.38:
            scored_k.append((sim, entry))

    scored_k.sort(key=lambda pair: (-pair[0], -pair[1].id))
    best_score = scored_k[0][0] if scored_k else 0.0

    # Small sleep(0) yield to ensure cooperative async scheduling
    await asyncio.sleep(0)

    scored_r: list[tuple[float, BehaviorRule]] = []
    for rule in r_rows:
        if not _scope_matches(rule.scope, seller, category, product_id):
            continue
        sim = cosine_similarity(q_vec, rule.trigger_embedding or [])
        if sim >= 0.45:
            scored_r.append((sim, rule))
    scored_r.sort(key=lambda pair: (-pair[1].priority, -pair[0]))

    scored_e: list[tuple[float, Example]] = []
    for ex in e_rows:
        if not _scope_matches(ex.scope, seller, category, product_id):
            continue
        sim = cosine_similarity(q_vec, ex.embedding or [])
        if sim >= 0.48:
            scored_e.append((sim, ex))
    scored_e.sort(key=lambda pair: -pair[0])

    elapsed_ms = (time.perf_counter() - start) * 1000.0
    return RetrievalBundle(
        knowledge=[
            {
                "id": k.id,
                "type": k.type,
                "statement": k.statement,
                "conditions": k.conditions,
                "exceptions": k.exceptions,
                "scope": k.scope,
                "score": round(score, 4),
            }
            for score, k in scored_k[:top_k_knowledge]
        ],
        behavior_rules=sorted(
            typed_rules
            + [
                {
                    "id": r.id,
                    "instruction": r.instruction,
                    "trigger_description": r.trigger_description,
                    "score": round(score, 4),
                }
                for score, r in scored_r[:top_k_rules]
            ],
            key=lambda item: -item["score"],
        )[:top_k_rules],
        examples=sorted(
            typed_examples
            + [
                {
                    "id": e.id,
                    "input_text": e.input_text,
                    "ideal_output": e.ideal_output,
                    "score": round(score, 4),
                }
                for score, e in scored_e[:top_k_examples]
            ],
            key=lambda item: -item["score"],
        )[:top_k_examples],
        best_knowledge_score=round(best_score, 4),
        retrieval_ms=round(elapsed_ms, 2),
    )
