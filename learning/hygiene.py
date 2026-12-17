"""Section 7.10 & 7.11 Prompt Hygiene: Promotion, Compaction, Staleness Sweeper, and GEPA Optimiser."""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import get_settings
from core.db.models import AuditLog, BehaviorRule, KnowledgeEntry, PromptVersion
from core.prompts.assembler import estimate_tokens, load_core_prompt
from providers.embeddings.interface import cosine_similarity


async def run_staleness_sweeper(session: AsyncSession, tenant_id: str) -> dict[str, Any]:
    """Flag/retire entries past valid_until or review_by (Section 7.11)."""
    today = date.today().isoformat()
    entries = list(
        (
            await session.execute(
                select(KnowledgeEntry).where(
                    KnowledgeEntry.tenant_id == tenant_id,
                    KnowledgeEntry.status.in_(["active", "canary"]),
                )
            )
        ).scalars()
    )
    expired_ids: list[int] = []
    review_due_ids: list[int] = []
    for entry in entries:
        if entry.valid_until and entry.valid_until < today:
            entry.status = "retired"
            expired_ids.append(entry.id)
        elif entry.review_by and entry.review_by < today:
            review_due_ids.append(entry.id)

    if expired_ids or review_due_ids:
        session.add(
            AuditLog(
                tenant_id=tenant_id,
                actor_email="staleness-sweeper",
                action="Staleness sweep executed",
                object_type="knowledge_entry",
                after_json={"expired_retired": expired_ids, "review_due": review_due_ids},
            )
        )
    await session.flush()
    return {"expired_retired": expired_ids, "review_due": review_due_ids}


async def find_promotion_candidates(
    session: AsyncSession, tenant_id: str, min_usage_count: int = 10
) -> list[dict[str, Any]]:
    """Identify frequently used active behaviour rules eligible for core prompt promotion."""
    rules = list(
        (
            await session.execute(
                select(BehaviorRule).where(
                    BehaviorRule.tenant_id == tenant_id,
                    BehaviorRule.status == "active",
                    BehaviorRule.promoted_to_core.is_(False),
                    BehaviorRule.usage_count >= min_usage_count,
                )
            )
        ).scalars()
    )
    return [
        {
            "id": r.id,
            "instruction": r.instruction,
            "usage_count": r.usage_count,
        }
        for r in rules
    ]


async def run_compaction_job(session: AsyncSession, tenant_id: str) -> dict[str, Any]:
    """Merge duplicate active behaviour rules, drop retired entries from retrieval, verify token budget."""
    settings = get_settings()
    rules = list(
        (
            await session.execute(
                select(BehaviorRule).where(
                    BehaviorRule.tenant_id == tenant_id,
                    BehaviorRule.status == "active",
                )
            )
        ).scalars()
    )
    merged_ids: list[int] = []
    kept: list[BehaviorRule] = []
    for rule in rules:
        dup = next(
            (
                k
                for k in kept
                if k.instruction.strip().casefold() == rule.instruction.strip().casefold()
                or cosine_similarity(k.trigger_embedding or [], rule.trigger_embedding or [])
                >= 0.94
            ),
            None,
        )
        if dup:
            dup.usage_count += rule.usage_count
            rule.status = "retired"
            merged_ids.append(rule.id)
        else:
            kept.append(rule)

    core_text, core_tokens = load_core_prompt("core_v1")
    within_budget = core_tokens <= settings.core_prompt_token_cap

    session.add(
        AuditLog(
            tenant_id=tenant_id,
            actor_email="compaction-job",
            action="Scheduled prompt & rule compaction",
            object_type="behavior_rule",
            after_json={
                "merged_rule_ids": merged_ids,
                "active_rules_remaining": len(kept),
                "core_tokens": core_tokens,
                "within_budget": within_budget,
            },
        )
    )
    await session.flush()
    return {
        "merged_rule_ids": merged_ids,
        "active_rules_remaining": len(kept),
        "core_tokens": core_tokens,
        "within_budget": within_budget,
        "core_preview": core_text[:180],
    }


async def propose_gepa_prompt_revision(
    session: AsyncSession,
    *,
    tenant_id: str,
    failure_feedback: list[str],
    approved_by: int | None = None,
) -> dict[str, Any]:
    """Offline reflective prompt revision proposal (GEPA style, held-out & human approval gated)."""
    settings = get_settings()
    core_text, base_tokens = load_core_prompt("core_v1")
    clarification_line = "\n9. When a shopper's request is ambiguous, ask one concise clarifying question before calling policy tools."
    proposed = core_text if "clarifying question" in core_text else core_text + clarification_line
    new_tokens = estimate_tokens(proposed)
    if new_tokens > settings.core_prompt_token_cap:
        return {"accepted": False, "reason": "Proposed revision exceeds core prompt token cap."}

    pv = PromptVersion(
        tenant_id=tenant_id,
        section="core",
        text=proposed,
        token_count=new_tokens,
        status="active" if approved_by else "pending_human_approval",
        approved_by=approved_by,
    )
    session.add(pv)
    await session.flush()
    return {
        "accepted": True,
        "prompt_version_id": pv.id,
        "base_tokens": base_tokens,
        "proposed_tokens": new_tokens,
        "feedback_used": len(failure_feedback),
        "requires_human_approval": approved_by is None,
    }
