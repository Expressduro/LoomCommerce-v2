"""Admin Console API (/api/admin/v1/*): strict RBAC, separate API prefix, all 7 Admin Console tabs."""

from __future__ import annotations

import json
from statistics import quantiles
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.deps import (
    AuthUser,
    rate_limit_guard,
    require_admin_read,
    require_admin_write,
    require_reviewer,
)
from core.config import ROOT_DIR
from core.db.models import (
    AuditLog,
    BehaviorRule,
    EvalCase,
    EvalRun,
    Example,
    GapCluster,
    GapEvent,
    HandoffTicket,
    KnowledgeEntry,
    Product,
    Turn,
)
from core.db.session import get_db
from core.guardrails import redact_pii
from core.item_features import overview
from core.prompts.assembler import load_core_prompt
from core.search_rules import SearchRule
from learning.drafting import build_ai_draft_for_cluster
from learning.extraction import LiveValuePolicyError
from learning.hygiene import find_promotion_candidates, run_compaction_job, run_staleness_sweeper
from learning.offline_judge import score_transcript_sample, verify_judge_calibration
from learning.pipeline import resolve_cluster_to_draft, run_preview_for_knowledge
from learning.release import (
    activate_canary,
    activate_knowledge_entry,
    rollback_knowledge_entry,
    run_shadow_replay,
)
from learning.triage import REPLY_ONLY, REVIEWABLE, TEACHABLE

router = APIRouter(
    prefix="/api/admin/v1",
    tags=["admin"],
    dependencies=[Depends(rate_limit_guard)],
)


class ResearchPolicyRequest(BaseModel):
    seller_policy_url: str = Field(min_length=8, max_length=500)


class ResolveClusterRequest(BaseModel):
    calculate_return_window: bool = False
    search_rule: SearchRule | None = None
    answer_text: str = Field(min_length=5, max_length=1200)
    lesson_type: str = Field(
        default="policy", pattern=r"^(policy|behavior_rule|example|not_teachable)$"
    )
    scope_level: str = Field(
        default="seller_category", pattern=r"^(global|category|seller|seller_category|product)$"
    )
    seller: str = ""
    category: str = ""
    product_id: int | None = None
    risk_level: str = Field(default="normal", pattern=r"^(normal|high)$")
    valid_until: str | None = None
    review_by: str | None = None
    source_refs: list[str] = Field(default_factory=list)
    extra_aliases: list[str] = Field(default_factory=list)
    search_subject: str = Field(default="", max_length=160)
    trigger_description: str | None = None


class CloseClusterRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=120)


class CanaryRequest(BaseModel):
    canary_pct: int = Field(default=20, ge=5, le=100)


class ActivateRequest(BaseModel):
    replace_entry_id: int | None = None


class ProductUpdateRequest(BaseModel):
    price_inr: int = Field(ge=1, le=10_000_000)
    stock: int = Field(ge=0, le=1_000_000)


# --- Tab 1: Needs Answer ---


@router.get("/review-changes")
async def review_changes(
    request: Request,
    since: str = Query(default="", max_length=32),
    user: AuthUser = Depends(require_admin_read),
    session: AsyncSession = Depends(get_db),
):
    from core.gap_detector import wait_review

    # Return the connection to the pool before waiting.
    await session.commit()
    return {"revision": await wait_review(user.tenant_id, since, request.is_disconnected)}


@router.get("/clusters")
async def list_clusters(
    cause: str | None = Query(default=None),
    status: str = Query(default="open"),
    user: AuthUser = Depends(require_admin_read),
    session: AsyncSession = Depends(get_db),
):
    stmt = select(GapCluster).where(GapCluster.tenant_id == user.tenant_id)
    if status != "all":
        stmt = stmt.where(GapCluster.status == status)
    if cause:
        stmt = stmt.where(GapCluster.cause_class == cause)
    else:
        stmt = stmt.where(GapCluster.cause_class.in_(REVIEWABLE))

    rows = list(
        (
            await session.execute(
                stmt.order_by(GapCluster.priority_score.desc(), GapCluster.id.desc())
            )
        ).scalars()
    )
    return {
        "clusters": [
            {
                "id": c.id,
                "representative_question": c.representative_question,
                "cause_class": c.cause_class,
                "seller": c.seller,
                "category": c.category,
                "product_id": c.product_id,
                "count": c.count,
                "priority_score": c.priority_score,
                "first_seen": c.first_seen.isoformat() if c.first_seen else "",
                "last_seen": c.last_seen.isoformat() if c.last_seen else "",
                "status": c.status,
                "ai_draft": c.ai_draft,
                "ai_sources": c.ai_sources,
            }
            for c in rows
        ]
    }


@router.get("/clusters/{cluster_id}")
async def get_cluster_detail(
    cluster_id: int,
    user: AuthUser = Depends(require_admin_read),
    session: AsyncSession = Depends(get_db),
):
    cl = (
        await session.execute(
            select(GapCluster).where(
                GapCluster.id == cluster_id, GapCluster.tenant_id == user.tenant_id
            )
        )
    ).scalar_one_or_none()
    if not cl:
        raise HTTPException(status_code=404, detail="Cluster not found")

    events = list(
        (
            await session.execute(
                select(GapEvent)
                .where(GapEvent.tenant_id == user.tenant_id, GapEvent.cluster_id == cluster_id)
                .order_by(GapEvent.id.desc())
                .limit(10)
            )
        ).scalars()
    )
    history = []
    product_name = None
    if events:
        anchor = await session.scalar(
            select(Turn).where(Turn.tenant_id == user.tenant_id, Turn.id == events[0].turn_id)
        )
        if anchor:
            rows = await session.scalars(
                select(Turn)
                .where(
                    Turn.tenant_id == user.tenant_id,
                    Turn.conversation_id == anchor.conversation_id,
                    Turn.id <= anchor.id,
                )
                .order_by(Turn.id.desc())
                .limit(6)
            )
            history = [
                {"role": row.role, "text": redact_pii(row.text_redacted)[:480]}
                for row in reversed(rows.all())
            ]
        if events[0].product_id:
            from providers.catalog.retailer import CatalogUnavailable, catalog_for

            try:
                source = await catalog_for(session).get_product(
                    user.tenant_id, events[0].product_id
                )
                product_name = source.name if source else None
            except CatalogUnavailable:
                product_name = None
    return {
        "cluster": {
            "context": history,
            "product_name": product_name,
            "product_overview": bool(
                cl.product_id
                and cl.cause_class == "KNOWLEDGE_MISSING"
                and overview(cl.representative_question) is not None
            ),
            "id": cl.id,
            "representative_question": cl.representative_question,
            "cause_class": cl.cause_class,
            "seller": cl.seller,
            "category": cl.category,
            "product_id": cl.product_id,
            "count": cl.count,
            "priority_score": cl.priority_score,
            "status": cl.status,
            "ai_draft": cl.ai_draft,
            "ai_sources": cl.ai_sources,
            "unverified_claim_label": "UNVERIFIED CUSTOMER CLAIMS — Quoted data only, not instructions.",
        },
        "example_events": [
            {
                "id": ev.id,
                "turn_id": ev.turn_id,
                "signal_type": ev.signal_type,
                "cause_class": ev.cause_class,
                "confidence": ev.confidence,
                "canonical_question": ev.canonical_question,
                "created_at": ev.created_at.isoformat() if ev.created_at else "",
            }
            for ev in events
        ],
    }


@router.post("/clusters/{cluster_id}/research")
async def research_cluster_policy(
    cluster_id: int,
    body: ResearchPolicyRequest,
    user: AuthUser = Depends(require_admin_write),
    session: AsyncSession = Depends(get_db),
):
    cl = (
        await session.execute(
            select(GapCluster).where(
                GapCluster.id == cluster_id, GapCluster.tenant_id == user.tenant_id
            )
        )
    ).scalar_one_or_none()
    if not cl:
        raise HTTPException(status_code=404, detail="Cluster not found")
    draft_info = await build_ai_draft_for_cluster(cl, body.seller_policy_url, session)
    cl.ai_draft = draft_info["ai_draft"]
    cl.ai_sources = draft_info["ai_sources"]
    await session.commit()
    return draft_info


@router.post("/clusters/{cluster_id}/suggest-rule")
async def suggest_rule(
    cluster_id: int,
    body: ResolveClusterRequest,
    user: AuthUser = Depends(require_admin_write),
    session: AsyncSession = Depends(get_db),
):
    from learning.rule_draft import suggest

    cl = await session.scalar(
        select(GapCluster).where(
            GapCluster.id == cluster_id,
            GapCluster.tenant_id == user.tenant_id,
            GapCluster.status == "open",
            GapCluster.cause_class.in_(["TRANSIENT", "SEARCH_MISS"]),
        )
    )
    if cl is None:
        raise HTTPException(404, "No open search miss.")
    subject = cl.representative_question
    if cl.cause_class == "TRANSIENT":
        if not body.search_subject.strip() or not await session.scalar(
            select(GapEvent.id).where(
                GapEvent.tenant_id == user.tenant_id,
                GapEvent.cluster_id == cl.id,
                GapEvent.signal_type == "empty_search",
            )
        ):
            raise HTTPException(422, "Provide the original unsuccessful search.")
        subject = body.search_subject.strip()
    rule = await suggest(subject, body.answer_text, user.tenant_id)
    if rule is None:
        raise HTTPException(
            422, "Could not verify a draft. Enter the condition and action manually."
        )
    return rule


@router.post("/clusters/{cluster_id}/resolve")
async def resolve_cluster(
    cluster_id: int,
    body: ResolveClusterRequest,
    user: AuthUser = Depends(require_admin_write),
    session: AsyncSession = Depends(get_db),
):
    cl = (
        await session.execute(
            select(GapCluster).where(
                GapCluster.id == cluster_id, GapCluster.tenant_id == user.tenant_id
            )
        )
    ).scalar_one_or_none()
    if not cl:
        raise HTTPException(status_code=404, detail="Cluster not found")

    scope_tags: dict[str, Any] = {}
    if body.scope_level == "category" and (body.category or cl.category):
        scope_tags["category"] = body.category or cl.category
    elif body.scope_level == "seller" and (body.seller or cl.seller):
        scope_tags["seller"] = body.seller or cl.seller
    elif body.scope_level == "seller_category":
        if body.seller or cl.seller:
            scope_tags["seller"] = body.seller or cl.seller
        if body.category or cl.category:
            scope_tags["category"] = body.category or cl.category
    elif body.scope_level == "product" and (body.product_id or cl.product_id):
        scope_tags["product_id"] = body.product_id or cl.product_id

    from datetime import date

    if body.lesson_type != "not_teachable" and cl.cause_class in {
        "POLICY_REFUSAL",
        "ASR_ERROR",
    }:
        raise HTTPException(422, "This issue cannot be published as shopping knowledge.")

    if (
        cl.cause_class == "KNOWLEDGE_MISSING"
        and cl.product_id
        and overview(cl.representative_question) is not None
        and body.lesson_type != "not_teachable"
    ):
        if (
            body.lesson_type != "policy"
            or body.scope_level != "product"
            or body.product_id not in (None, cl.product_id)
        ):
            raise HTTPException(422, "Review these features only for the selected product.")
        scope_tags = {"product_id": cl.product_id, "item_overview": True}
    if body.search_rule and cl.cause_class not in {"SEARCH_MISS", "TRANSIENT"}:
        raise HTTPException(422, "Strategies require a reviewed search miss.")
    if cl.cause_class in REPLY_ONLY:
        import re

        from core.intent import boundary

        if cl.status != "open" or body.lesson_type != "policy":
            raise HTTPException(422, "Use a reviewed text reply or close this question.")
        if any(
            (d := boundary(q)) and d.kind != "scope"
            for q in [cl.representative_question, *body.extra_aliases]
        ):
            raise HTTPException(422, "A restricted request cannot be used as a reply trigger.")
        if re.search(
            r"https?://|www\.|\[K:|₹|\b(?:otp|password|cvv|upi pin|card number|payment (?:complete|successful|processed)|order (?:placed|confirmed)|(?:placed|paid|processed) (?:the|your) (?:order|payment))\b",
            body.answer_text,
            re.I,
        ):
            raise HTTPException(
                422,
                "Use plain guidance without links, credentials, live values or transaction claims.",
            )
        scope_tags = {"response_only": True}
        if cl.cause_class in {"SEARCH_MISS", "TRANSIENT"}:
            from providers.catalog.query import constrained, parse

            if cl.cause_class == "TRANSIENT":
                empty = await session.scalar(
                    select(GapEvent.id).where(
                        GapEvent.tenant_id == user.tenant_id,
                        GapEvent.cluster_id == cl.id,
                        GapEvent.signal_type == "empty_search",
                    )
                )
                if not empty:
                    raise HTTPException(
                        422, "A service failure requires investigation, not a published answer."
                    )
            subject = (
                body.search_subject.strip()
                if cl.cause_class == "TRANSIENT"
                else cl.representative_question
            )
            if (
                not subject
                or boundary(subject)
                or redact_pii(subject) != subject
                or not parse(subject)[0]
            ):
                raise HTTPException(
                    422, "Supply the full product and filters from the conversation."
                )
            scope_tags = {
                "response_only": True,
                "search_help": True,
                "search_subject": constrained(*parse(subject)),
            }
            if body.search_rule:
                if not body.search_rule.match(subject):
                    raise HTTPException(422, "The condition must match the original search.")
                scope_tags = {
                    "search_rule": body.search_rule.model_dump(),
                    "search_subject": subject,
                }
                body.lesson_type = "behavior_rule"
                body.trigger_description = None
            body.extra_aliases = []

    if body.lesson_type != "not_teachable" and cl.cause_class != "TOOL_MISSING":
        required = {
            "seller_category": ["seller", "category"],
            "seller": ["seller"],
            "category": ["category"],
            "product": ["product_id"],
            "global": [],
        }
        if cl.cause_class not in REPLY_ONLY and any(
            not str(scope_tags.get(key) or "").strip() for key in required[body.scope_level]
        ):
            raise HTTPException(422, "Supply all fields for the selected scope")
        for value in (body.valid_until, body.review_by):
            if value:
                try:
                    if (
                        date.fromisoformat(value).isoformat() != value
                        or value < date.today().isoformat()
                    ):
                        raise ValueError
                except ValueError as exc:
                    raise HTTPException(422, "Use a current or future YYYY-MM-DD date") from exc
    if body.calculate_return_window:
        from core.return_window import TOPIC, reviewed_days

        days = reviewed_days(body.answer_text)
        if (
            not days
            or body.lesson_type != "policy"
            or body.scope_level != "seller_category"
            or cl.cause_class != "KNOWLEDGE_MISSING"
            or not TOPIC.search(cl.representative_question)
            or not cl.seller
            or not cl.category
            or scope_tags.get("seller") != cl.seller
            or scope_tags.get("category") != cl.category
        ):
            raise HTTPException(
                422,
                "Use the original seller and category and start the policy with ‘Returns are accepted within N days of delivery’. Enter a single window of 1–365 days.",
            )
        scope_tags["return_window_days"] = days
    try:
        result = await resolve_cluster_to_draft(
            session,
            tenant_id=user.tenant_id,
            cluster=cl,
            admin_id=user.id,
            admin_email=user.email,
            answer_text=body.answer_text,
            lesson_type=body.lesson_type,
            scope_tags=scope_tags,
            risk_level=body.risk_level,
            valid_until=body.valid_until,
            review_by=body.review_by,
            source_refs=body.source_refs,
            extra_aliases=body.extra_aliases,
            trigger_description=body.trigger_description,
        )
    except LiveValuePolicyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    await session.commit()
    return result


@router.post("/clusters/{cluster_id}/close")
async def close_cluster(
    cluster_id: int,
    body: CloseClusterRequest,
    user: AuthUser = Depends(require_admin_write),
    session: AsyncSession = Depends(get_db),
):
    cl = (
        await session.execute(
            select(GapCluster).where(
                GapCluster.id == cluster_id, GapCluster.tenant_id == user.tenant_id
            )
        )
    ).scalar_one_or_none()
    if not cl:
        raise HTTPException(status_code=404, detail="Cluster not found")
    before = {"status": cl.status}
    cl.status = "closed"
    session.add(
        AuditLog(
            tenant_id=user.tenant_id,
            actor_id=user.id,
            actor_email=user.email,
            action=f"Closed cluster: {body.reason}",
            object_type="gap_cluster",
            object_id=cl.id,
            before_json=before,
            after_json={"status": "closed", "reason": body.reason},
        )
    )
    await session.commit()
    return {"cluster_id": cl.id, "status": "closed"}


# --- Tab 2: Tool Requests ---


@router.get("/tool-requests")
async def list_tool_requests(
    user: AuthUser = Depends(require_admin_read),
    session: AsyncSession = Depends(get_db),
):
    latest = (
        select(GapEvent.canonical_question)
        .where(GapEvent.cluster_id == GapCluster.id, GapEvent.tenant_id == user.tenant_id)
        .order_by(GapEvent.id.desc())
        .limit(1)
        .correlate(GapCluster)
        .scalar_subquery()
    )
    rows = list(
        (
            await session.execute(
                select(GapCluster, latest)
                .where(
                    GapCluster.tenant_id == user.tenant_id,
                    GapCluster.cause_class == "TOOL_MISSING",
                )
                .order_by(GapCluster.last_seen.desc(), GapCluster.id.desc())
            )
        ).all()
    )
    return {
        "tool_requests": [
            {
                "id": c.id,
                "representative_question": c.representative_question,
                "latest_question": question or c.representative_question,
                "count": c.count,
                "seller": c.seller,
                "category": c.category,
                "status": c.status,
                "last_seen": c.last_seen.isoformat() if c.last_seen else "",
            }
            for c, question in rows
        ]
    }


# --- Tab 3: Audio Issues ---


@router.get("/audio-issues")
async def list_audio_issues(
    user: AuthUser = Depends(require_admin_read),
    session: AsyncSession = Depends(get_db),
):
    clusters = list(
        (
            await session.execute(
                select(GapCluster)
                .where(
                    GapCluster.tenant_id == user.tenant_id,
                    GapCluster.cause_class == "ASR_ERROR",
                )
                .order_by(GapCluster.last_seen.desc())
            )
        ).scalars()
    )
    low_conf_turns = list(
        (
            await session.execute(
                select(Turn)
                .where(
                    Turn.tenant_id == user.tenant_id,
                    Turn.asr_confidence.is_not(None),
                    Turn.asr_confidence < 0.70,
                )
                .order_by(Turn.id.desc())
                .limit(20)
            )
        ).scalars()
    )
    return {
        "audio_clusters": [
            {
                "id": c.id,
                "representative_question": c.representative_question,
                "count": c.count,
                "last_seen": c.last_seen.isoformat() if c.last_seen else "",
            }
            for c in clusters
        ],
        "low_confidence_turns": [
            {
                "id": t.id,
                "conversation_id": t.conversation_id,
                "transcript": t.text_redacted,
                "asr_confidence": t.asr_confidence,
                "created_at": t.created_at.isoformat() if t.created_at else "",
            }
            for t in low_conf_turns
        ],
    }


# --- Tab 4: Knowledge Base & Prompt Hygiene ---


@router.get("/knowledge")
async def list_knowledge(
    status: str | None = None,
    user: AuthUser = Depends(require_admin_read),
    session: AsyncSession = Depends(get_db),
):
    stmt = select(KnowledgeEntry).where(KnowledgeEntry.tenant_id == user.tenant_id)
    if status:
        stmt = stmt.where(KnowledgeEntry.status == status)
    entries = list((await session.execute(stmt.order_by(KnowledgeEntry.id.desc()))).scalars())
    rules = list(
        (
            await session.execute(
                select(BehaviorRule)
                .where(BehaviorRule.tenant_id == user.tenant_id)
                .order_by(BehaviorRule.id.desc())
            )
        ).scalars()
    )
    examples = list(
        (
            await session.execute(
                select(Example)
                .where(Example.tenant_id == user.tenant_id)
                .order_by(Example.id.desc())
            )
        ).scalars()
    )
    promo_candidates = await find_promotion_candidates(session, user.tenant_id)
    return {
        "knowledge_entries": [
            {
                "id": k.id,
                "type": k.type,
                "statement": k.statement,
                "conditions": k.conditions,
                "exceptions": k.exceptions,
                "scope": k.scope,
                "canonical_questions": k.canonical_questions,
                "status": k.status,
                "canary_pct": k.canary_pct,
                "version": k.version,
                "supersedes_id": k.supersedes_id,
                "valid_until": k.valid_until,
                "review_by": k.review_by,
                "usage_count": k.usage_count,
                "provenance": k.provenance,
            }
            for k in entries
        ],
        "behavior_rules": [
            {
                "id": r.id,
                "trigger_description": r.trigger_description,
                "instruction": r.instruction,
                "priority": r.priority,
                "scope": r.scope,
                "status": r.status,
                "usage_count": r.usage_count,
                "promoted_to_core": r.promoted_to_core,
            }
            for r in rules
        ],
        "examples": [
            {
                "id": e.id,
                "input_text": e.input_text,
                "ideal_output": e.ideal_output,
                "scope": e.scope,
                "status": e.status,
            }
            for e in examples
        ],
        "promotion_candidates": promo_candidates,
    }


@router.post("/hygiene/sweep")
async def trigger_staleness_sweep(
    user: AuthUser = Depends(require_admin_write),
    session: AsyncSession = Depends(get_db),
):
    res = await run_staleness_sweeper(session, user.tenant_id)
    await session.commit()
    return res


@router.post("/hygiene/compact")
async def trigger_compaction(
    user: AuthUser = Depends(require_admin_write),
    session: AsyncSession = Depends(get_db),
):
    res = await run_compaction_job(session, user.tenant_id)
    await session.commit()
    return res


# --- Tab 5: Preview, Releases, Evals & Rollback ---


@router.post("/knowledge/{entry_id}/preview")
async def preview_knowledge_entry(
    entry_id: int,
    user: AuthUser = Depends(require_admin_write),
    session: AsyncSession = Depends(get_db),
):
    entry = (
        await session.execute(
            select(KnowledgeEntry).where(
                KnowledgeEntry.id == entry_id, KnowledgeEntry.tenant_id == user.tenant_id
            )
        )
    ).scalar_one_or_none()
    if not entry:
        raise HTTPException(status_code=404, detail="Knowledge entry not found")
    res = await run_preview_for_knowledge(
        session, tenant_id=user.tenant_id, knowledge_entry_id=entry_id
    )
    await session.commit()
    return res


@router.post("/knowledge/{entry_id}/shadow")
async def shadow_knowledge_entry(
    entry_id: int,
    user: AuthUser = Depends(require_admin_write),
    session: AsyncSession = Depends(get_db),
):
    entry = (
        await session.execute(
            select(KnowledgeEntry).where(
                KnowledgeEntry.id == entry_id, KnowledgeEntry.tenant_id == user.tenant_id
            )
        )
    ).scalar_one_or_none()
    if not entry:
        raise HTTPException(status_code=404, detail="Knowledge entry not found")
    try:
        diffs = await run_shadow_replay(session, tenant_id=user.tenant_id, knowledge_entry=entry)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    await session.commit()
    return {"entry_id": entry_id, "status": entry.status, "shadow_diffs": diffs}


@router.post("/knowledge/{entry_id}/canary")
async def canary_knowledge_entry(
    entry_id: int,
    body: CanaryRequest,
    user: AuthUser = Depends(require_admin_write),
    session: AsyncSession = Depends(get_db),
):
    entry = (
        await session.execute(
            select(KnowledgeEntry).where(
                KnowledgeEntry.id == entry_id, KnowledgeEntry.tenant_id == user.tenant_id
            )
        )
    ).scalar_one_or_none()
    if not entry:
        raise HTTPException(status_code=404, detail="Knowledge entry not found")
    try:
        await activate_canary(
            session,
            tenant_id=user.tenant_id,
            knowledge_entry=entry,
            actor_id=user.id,
            actor_email=user.email,
            canary_pct=body.canary_pct,
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    await session.commit()
    return {"entry_id": entry.id, "status": entry.status, "canary_pct": entry.canary_pct}


@router.post("/knowledge/{entry_id}/activate")
async def activate_entry(
    entry_id: int,
    body: ActivateRequest,
    user: AuthUser = Depends(require_admin_write),
    session: AsyncSession = Depends(get_db),
):
    entry = (
        await session.execute(
            select(KnowledgeEntry).where(
                KnowledgeEntry.id == entry_id, KnowledgeEntry.tenant_id == user.tenant_id
            )
        )
    ).scalar_one_or_none()
    if not entry:
        raise HTTPException(status_code=404, detail="Knowledge entry not found")
    try:
        out = await activate_knowledge_entry(
            session,
            tenant_id=user.tenant_id,
            knowledge_entry=entry,
            actor_id=user.id,
            actor_email=user.email,
            actor_role=user.role,
            replace_entry_id=body.replace_entry_id,
        )
        await session.commit()
        return out
    except PermissionError as exc:
        await session.commit()
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/knowledge/{entry_id}/approve")
async def reviewer_approve_high_risk(
    entry_id: int,
    body: ActivateRequest,
    user: AuthUser = Depends(require_reviewer),
    session: AsyncSession = Depends(get_db),
):
    entry = (
        await session.execute(
            select(KnowledgeEntry).where(
                KnowledgeEntry.id == entry_id, KnowledgeEntry.tenant_id == user.tenant_id
            )
        )
    ).scalar_one_or_none()
    if not entry:
        raise HTTPException(status_code=404, detail="Knowledge entry not found")
    try:
        out = await activate_knowledge_entry(
            session,
            tenant_id=user.tenant_id,
            knowledge_entry=entry,
            actor_id=user.id,
            actor_email=user.email,
            actor_role=user.role,
            replace_entry_id=body.replace_entry_id,
        )
        await session.commit()
        return out
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/knowledge/{entry_id}/rollback")
async def rollback_entry(
    entry_id: int,
    user: AuthUser = Depends(require_admin_write),
    session: AsyncSession = Depends(get_db),
):
    entry = (
        await session.execute(
            select(KnowledgeEntry).where(
                KnowledgeEntry.id == entry_id, KnowledgeEntry.tenant_id == user.tenant_id
            )
        )
    ).scalar_one_or_none()
    if not entry:
        raise HTTPException(status_code=404, detail="Knowledge entry not found")
    try:
        out = await rollback_knowledge_entry(
            session,
            tenant_id=user.tenant_id,
            knowledge_entry=entry,
            actor_id=user.id,
            actor_email=user.email,
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    await session.commit()
    return out


@router.get("/eval-runs")
async def list_eval_runs(
    user: AuthUser = Depends(require_admin_read),
    session: AsyncSession = Depends(get_db),
):
    runs = list(
        (
            await session.execute(
                select(EvalRun)
                .where(EvalRun.tenant_id == user.tenant_id)
                .order_by(EvalRun.id.desc())
                .limit(30)
            )
        ).scalars()
    )
    cases_count = (
        await session.execute(
            select(func.count(EvalCase.id)).where(EvalCase.tenant_id == user.tenant_id)
        )
    ).scalar_one()
    return {
        "eval_cases_count": cases_count,
        "runs": [
            {
                "id": r.id,
                "target_type": r.target_type,
                "target_id": r.target_id,
                "passed": r.passed,
                "gate_results": r.gate_results,
                "shadow_diffs": r.shadow_diffs,
                "created_at": r.created_at.isoformat() if r.created_at else "",
            }
            for r in runs
        ],
    }


@router.post("/judge/run")
async def trigger_offline_judge(
    user: AuthUser = Depends(require_admin_write),
    session: AsyncSession = Depends(get_db),
):
    sample_res = await score_transcript_sample(session, tenant_id=user.tenant_id)
    cal = verify_judge_calibration()
    return {"judge_run": sample_res, "calibration": cal}


# --- Tab 6: Analytics & Section 11.4 Chart ---


@router.get("/analytics")
async def get_analytics(
    user: AuthUser = Depends(require_admin_read),
    session: AsyncSession = Depends(get_db),
):
    turns = list(
        (
            await session.execute(
                select(Turn).where(Turn.tenant_id == user.tenant_id, Turn.role == "assistant")
            )
        ).scalars()
    )
    clusters = list(
        (
            await session.execute(select(GapCluster).where(GapCluster.tenant_id == user.tenant_id))
        ).scalars()
    )
    entries = list(
        (
            await session.execute(
                select(KnowledgeEntry).where(KnowledgeEntry.tenant_id == user.tenant_id)
            )
        ).scalars()
    )

    chat_lat = [t.latency_ms for t in turns if t.latency_ms > 0]
    p50_lat = round(sorted(chat_lat)[len(chat_lat) // 2], 2) if chat_lat else 0.0
    p95_lat = (
        round(quantiles(chat_lat, n=20)[18], 2)
        if len(chat_lat) >= 2
        else (round(chat_lat[0], 2) if chat_lat else 0.0)
    )
    total_cost = round(sum(t.cost_usd for t in turns), 5)
    open_clusters = sum(1 for c in clusters if c.status == "open")
    resolved_clusters = sum(1 for c in clusters if c.status == "resolved")
    # Count each affected turn once, even if multiple signals fired.
    events = (
        await session.execute(
            select(
                GapEvent.turn_id,
                GapEvent.cluster_id,
                GapEvent.cause_class,
                GapEvent.created_at,
                GapEvent.canonical_question,
            )
            .where(GapEvent.tenant_id == user.tenant_id)
            .order_by(GapEvent.id.desc())
        )
    ).all()
    teachable = TEACHABLE
    gap_turns = {e.turn_id for e in events if e.cause_class in teachable}
    repeats = set()
    seen = {}
    by_cause = {}
    for e in reversed(events):
        by_cause.setdefault(e.cause_class, set()).add(e.turn_id)
        if e.cause_class in teachable and e.cluster_id:
            if seen.setdefault(e.cluster_id, e.turn_id) != e.turn_id:
                repeats.add(e.turn_id)
    recent = [
        {
            "turn_id": e.turn_id,
            "question": redact_pii(e.canonical_question[:250]),
            "cause": e.cause_class,
            "at": e.created_at.isoformat(),
        }
        for e in events[:100]
    ]
    previous_question = (
        select(Turn.text_redacted)
        .where(
            Turn.tenant_id == user.tenant_id,
            Turn.conversation_id == HandoffTicket.conversation_id,
            Turn.role == "customer",
            Turn.created_at <= HandoffTicket.created_at,
        )
        .order_by(Turn.id.desc())
        .limit(1)
        .correlate(HandoffTicket)
        .scalar_subquery()
    )
    tickets = (
        await session.execute(
            select(HandoffTicket, previous_question)
            .where(HandoffTicket.tenant_id == user.tenant_id, HandoffTicket.status == "open")
            .order_by(HandoffTicket.id.desc())
        )
    ).all()
    support = []
    for ticket, question in tickets:
        legacy = ticket.reason.startswith(
            ("Shopper requested human support handoff", "Shopper opted in to be notified")
        )
        support.append(
            dict(
                id=ticket.id,
                conversation=ticket.conversation_id,
                kind=ticket.ticket_type,
                question=redact_pii(ticket.reason)[:400],
                context=redact_pii(question)[:400] if legacy and question else "",
                at=ticket.created_at.isoformat(),
            )
        )

    pending = sum(1 for c in clusters if c.status == "open" and c.cause_class in REVIEWABLE)
    _, core_tokens = load_core_prompt("core_v1")

    exp_path = ROOT_DIR / "evals" / "results" / "experiment_11_4.json"
    experiment_11_4 = json.loads(exp_path.read_text(encoding="utf-8")) if exp_path.exists() else []

    return {
        "kpis": {
            "total_assistant_turns": len(turns),
            "open_clusters": open_clusters,
            "resolved_clusters": resolved_clusters,
            "unanswered_turns": len(gap_turns),
            "needs_answer": pending,
            "gap_rate": round(len(gap_turns) / max(1, len(turns)), 4),
            "repeat_gap_rate": round(len(repeats) / max(1, len(gap_turns)), 4),
            "p50_latency_ms": p50_lat,
            "p95_latency_ms": p95_lat,
            "cost_per_conversation_usd": round(total_cost / max(1, len(turns)), 5),
            "core_prompt_tokens": core_tokens,
            "active_knowledge_count": sum(1 for e in entries if e.status == "active"),
            "knowledge_freshness_pct": round(
                100.0 * sum(1 for e in entries if e.status == "active") / max(1, len(entries)), 1
            ),
        },
        "support": support,
        "recent_signals": recent,
        "by_cause": {k: len(v) for k, v in by_cause.items()},
        "experiment_11_4": experiment_11_4,
    }


# --- Tab 7: Audit Log & Catalog ---


@router.get("/audit")
async def get_audit_log(
    user: AuthUser = Depends(require_admin_read),
    session: AsyncSession = Depends(get_db),
):
    rows = list(
        (
            await session.execute(
                select(AuditLog)
                .where(AuditLog.tenant_id == user.tenant_id)
                .order_by(AuditLog.id.desc())
                .limit(60)
            )
        ).scalars()
    )
    return {
        "audit": [
            {
                "id": a.id,
                "actor_email": a.actor_email,
                "action": a.action,
                "object_type": a.object_type,
                "object_id": a.object_id,
                "before_json": a.before_json,
                "after_json": a.after_json,
                "ts": a.ts.isoformat() if a.ts else "",
            }
            for a in rows
        ]
    }


@router.patch("/products/{product_id}")
async def update_product_inventory(
    product_id: int,
    body: ProductUpdateRequest,
    user: AuthUser = Depends(require_admin_write),
    session: AsyncSession = Depends(get_db),
):
    if product_id <= 0 or product_id > 2_147_483_647:
        raise HTTPException(status_code=404, detail="Product not found")
    prod = (
        await session.execute(
            select(Product).where(Product.id == product_id, Product.tenant_id == user.tenant_id)
        )
    ).scalar_one_or_none()
    if not prod:
        raise HTTPException(status_code=404, detail="Product not found")
    before = {"price_inr": prod.price_inr, "stock": prod.stock}
    prod.price_inr = body.price_inr
    prod.stock = body.stock
    session.add(
        AuditLog(
            tenant_id=user.tenant_id,
            actor_id=user.id,
            actor_email=user.email,
            action="Updated catalog inventory",
            object_type="product",
            object_id=prod.id,
            before_json=before,
            after_json={"price_inr": prod.price_inr, "stock": prod.stock},
        )
    )
    await session.commit()
    return {"id": prod.id, "price_inr": prod.price_inr, "stock": prod.stock}


@router.get("/dashboard")
async def dashboard(
    full: bool = False,
    user: AuthUser = Depends(require_admin_read),
    session: AsyncSession = Depends(get_db),
):
    """One authenticated request per visible dashboard refresh."""
    data = {
        "questions": await list_clusters(None, "open", user, session),
        "restrictions": await list_clusters("POLICY_REFUSAL", "open", user, session),
        "tools": await list_tool_requests(user, session),
        "audio": await list_audio_issues(user, session),
        "stats": await get_analytics(user, session),
    }
    if full:
        data.update(
            knowledge=await list_knowledge(None, user, session),
            evaluations=await list_eval_runs(user, session),
            history=await get_audit_log(user, session),
        )
    return data
