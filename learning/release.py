"""Section 7.9 Release Lifecycle: Shadow replay, Canary, Activate, Second-Approver & One-Click Rollback."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import get_settings
from core.db.models import (
    AuditLog,
    Conversation,
    EvalRun,
    GapCluster,
    KnowledgeEntry,
    Resolution,
    Turn,
)
from core.observability import HIGH_RISK_PUBLISH_COUNTER
from core.orchestrator import AgentOrchestrator
from core.retriever import invalidate_retrieval_cache
from learning.conflict import check_knowledge_conflict

HIGH_RISK_TOPICS = ("payment", "legal", "safety", "refund")


def requires_second_approver(risk_level: str, statement: str) -> bool:
    if risk_level == "high":
        return True
    lower = statement.casefold()
    return any(tok in lower for tok in HIGH_RISK_TOPICS)


async def _eligible(session, tenant_id, knowledge_entry, replace_entry_id=None):
    if knowledge_entry.tenant_id != tenant_id or knowledge_entry.status not in {
        "draft",
        "shadow",
        "canary",
        "pending_approval",
    }:
        raise ValueError("Only unpublished candidates may proceed")
    today = datetime.now(UTC).date().isoformat()
    if any(d and d < today for d in (knowledge_entry.valid_until, knowledge_entry.review_by)):
        raise ValueError("Lesson expired or overdue for review")
    # Require passing eval run
    latest_run = (
        await session.execute(
            select(EvalRun)
            .where(
                EvalRun.tenant_id == tenant_id,
                EvalRun.target_type == "knowledge_entry",
                EvalRun.target_id == knowledge_entry.id,
            )
            .order_by(EvalRun.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if not latest_run or not latest_run.passed:
        raise ValueError("Release blocked: candidate entry has not passed all 6 eval gates.")

    from learning.gates import _load_golden_sample

    replay = (latest_run.scores or {}).get("golden_cases", [])
    if [r["id"] for r in replay] != [r["id"] for r in _load_golden_sample()] or any(
        r["before"] and not r["after"] for r in replay
    ):
        raise ValueError("Preview this candidate again with the full regression suite.")

    # Check high-risk second-approver rule (Section 7.4 & 10.2)
    res = (
        await session.execute(
            select(Resolution).where(
                Resolution.tenant_id == tenant_id, Resolution.id == knowledge_entry.resolution_id
            )
        )
    ).scalar_one_or_none()
    if not res:
        raise ValueError("Missing resolution")
    conflict = await check_knowledge_conflict(
        session,
        tenant_id=tenant_id,
        candidate_id=knowledge_entry.id,
        statement=knowledge_entry.statement,
        scope=knowledge_entry.scope,
        canonical_questions=knowledge_entry.canonical_questions,
    )
    if conflict.conflicting_entry_id != replace_entry_id:
        raise ValueError(
            "Review the current conflicting lesson and explicitly select its replacement"
        )
    return res


async def run_shadow_replay(
    session: AsyncSession,
    *,
    tenant_id: str,
    knowledge_entry: KnowledgeEntry,
    last_n: int = 10,
) -> list[dict[str, Any]]:
    """Replay last N customer turns offline with and without the candidate entry, diffing answers."""
    if knowledge_entry.status not in {"draft", "shadow"}:
        raise ValueError("Only draft candidates may enter shadow")
    turns = list(
        (
            await session.execute(
                select(Turn, Conversation.user_id)
                .join(Conversation, Conversation.id == Turn.conversation_id)
                .where(
                    Conversation.tenant_id == tenant_id,
                    Turn.tenant_id == tenant_id,
                    Turn.role == "customer",
                )
                .order_by(Turn.id.desc())
                .limit(last_n)
            )
        ).all()
    )
    orch = AgentOrchestrator()
    diffs: list[dict[str, Any]] = []
    for t, owner_id in turns:
        without_res = await orch.run_turn(
            session,
            tenant_id=tenant_id,
            user_id=owner_id,
            conversation_id=t.conversation_id,
            user_text=t.text_redacted,
            channel="chat",
            exclude_ids={knowledge_entry.id},
            persist_turn=False,
            emit_gaps=False,
        )
        with_res = await orch.run_turn(
            session,
            tenant_id=tenant_id,
            user_id=owner_id,
            conversation_id=t.conversation_id,
            user_text=t.text_redacted,
            channel="chat",
            include_shadow_ids={knowledge_entry.id},
            persist_turn=False,
            emit_gaps=False,
        )
        diffs.append(
            {
                "turn_id": t.id,
                "conversation_id": t.conversation_id,
                "question": t.text_redacted,
                "before_reply": without_res.reply,
                "after_reply": with_res.reply,
                "changed": without_res.reply != with_res.reply,
                "cited_new_entry": knowledge_entry.id in with_res.knowledge_ids_used,
            }
        )

    knowledge_entry.status = "shadow"
    latest_run = (
        await session.execute(
            select(EvalRun)
            .where(
                EvalRun.tenant_id == tenant_id,
                EvalRun.target_type == "knowledge_entry",
                EvalRun.target_id == knowledge_entry.id,
            )
            .order_by(EvalRun.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if latest_run:
        latest_run.shadow_diffs = diffs
    await session.flush()
    return diffs


async def activate_canary(
    session: AsyncSession,
    *,
    tenant_id: str,
    knowledge_entry: KnowledgeEntry,
    actor_id: int,
    actor_email: str,
    canary_pct: int = 20,
) -> KnowledgeEntry:
    res = await _eligible(session, tenant_id, knowledge_entry)
    if requires_second_approver(res.risk_level, knowledge_entry.statement) and not res.reviewer_id:
        raise ValueError("High-risk lessons require independent approval before exposure")
    before = {"status": knowledge_entry.status, "canary_pct": knowledge_entry.canary_pct}
    knowledge_entry.status = "canary"
    knowledge_entry.canary_pct = max(5, min(100, canary_pct))
    session.add(
        AuditLog(
            tenant_id=tenant_id,
            actor_id=actor_id,
            actor_email=actor_email,
            action=f"Started canary ({knowledge_entry.canary_pct}%)",
            object_type="knowledge_entry",
            object_id=knowledge_entry.id,
            before_json=before,
            after_json={"status": "canary", "canary_pct": knowledge_entry.canary_pct},
        )
    )
    invalidate_retrieval_cache()
    await session.flush()
    return knowledge_entry


async def activate_knowledge_entry(
    session: AsyncSession,
    *,
    tenant_id: str,
    knowledge_entry: KnowledgeEntry,
    actor_id: int,
    actor_email: str,
    actor_role: str,
    replace_entry_id: int | None = None,
) -> dict[str, Any]:
    res = await _eligible(session, tenant_id, knowledge_entry, replace_entry_id)
    is_high_risk = bool(res and requires_second_approver(res.risk_level, knowledge_entry.statement))
    if is_high_risk and res and res.reviewer_id is None:
        if actor_role == "reviewer" and actor_id != res.admin_id:
            res.reviewer_id = actor_id
        else:
            knowledge_entry.status = "pending_approval"
            await session.flush()
            raise PermissionError(
                "High-risk topic requires approval from a second user with 'reviewer' role."
            )

    if replace_entry_id:
        prior = (
            await session.execute(
                select(KnowledgeEntry).where(
                    KnowledgeEntry.tenant_id == tenant_id,
                    KnowledgeEntry.id == replace_entry_id,
                )
            )
        ).scalar_one_or_none()
        if not prior or prior.status != "active" or prior.scope != knowledge_entry.scope:
            raise ValueError("Replacement requires an active lesson with matching scope")
        if prior:
            prior.status = "retired"
            knowledge_entry.supersedes_id = prior.id
            knowledge_entry.version = prior.version + 1

    before = {"status": knowledge_entry.status, "version": knowledge_entry.version}
    knowledge_entry.status = "active"
    knowledge_entry.canary_pct = 100
    if res:
        res.status = "published"
        cluster = await session.scalar(
            select(GapCluster).where(
                GapCluster.id == res.cluster_id, GapCluster.tenant_id == tenant_id
            )
        )
        if cluster:
            cluster.status = "resolved"

    if is_high_risk:
        HIGH_RISK_PUBLISH_COUNTER.inc()

    # Unusual publish volume alert check (Section 10.2)
    one_hour_ago = datetime.now(UTC) - timedelta(hours=1)
    recent_publishes = (
        await session.execute(
            select(func.count(AuditLog.id)).where(
                AuditLog.tenant_id == tenant_id,
                AuditLog.action.like("Published%"),
                AuditLog.ts >= one_hour_ago,
            )
        )
    ).scalar_one()
    volume_alert = recent_publishes >= get_settings().high_risk_publish_alert_threshold

    session.add(
        AuditLog(
            tenant_id=tenant_id,
            actor_id=actor_id,
            actor_email=actor_email,
            action="Published knowledge entry" + (" (high-risk reviewed)" if is_high_risk else ""),
            object_type="knowledge_entry",
            object_id=knowledge_entry.id,
            before_json=before,
            after_json={
                "status": "active",
                "version": knowledge_entry.version,
                "supersedes_id": knowledge_entry.supersedes_id,
                "volume_alert": volume_alert,
            },
        )
    )
    invalidate_retrieval_cache()
    await session.flush()
    return {
        "status": "active",
        "version": knowledge_entry.version,
        "high_risk": is_high_risk,
        "unusual_publish_volume_alert": volume_alert,
    }


async def rollback_knowledge_entry(
    session: AsyncSession,
    *,
    tenant_id: str,
    knowledge_entry: KnowledgeEntry,
    actor_id: int,
    actor_email: str,
) -> dict[str, Any]:
    """One-click rollback: retire entry, restore predecessor if valid, find every affected conversation ID."""
    if knowledge_entry.status not in {"active", "canary"}:
        raise ValueError("Only live lessons can be rolled back")
    before = {"status": knowledge_entry.status}
    knowledge_entry.status = "retired"

    restored_id: int | None = None
    if knowledge_entry.supersedes_id:
        prior = (
            await session.execute(
                select(KnowledgeEntry).where(
                    KnowledgeEntry.tenant_id == tenant_id,
                    KnowledgeEntry.id == knowledge_entry.supersedes_id,
                )
            )
        ).scalar_one_or_none()
        if prior and prior.status == "retired":
            prior.status = "active"
            restored_id = prior.id

    # Find every conversation where this entry was cited (Section 7.9 step 4 & Runbook)
    all_turns = list(
        (
            await session.execute(
                select(Turn).where(Turn.tenant_id == tenant_id, Turn.role == "assistant")
            )
        ).scalars()
    )
    affected_conversations = sorted(
        {t.conversation_id for t in all_turns if knowledge_entry.id in (t.knowledge_ids_used or [])}
    )

    session.add(
        AuditLog(
            tenant_id=tenant_id,
            actor_id=actor_id,
            actor_email=actor_email,
            action="Rolled back knowledge entry",
            object_type="knowledge_entry",
            object_id=knowledge_entry.id,
            before_json=before,
            after_json={
                "status": "retired",
                "restored_id": restored_id,
                "affected_conversations": affected_conversations,
            },
        )
    )
    invalidate_retrieval_cache()
    await session.flush()
    return {
        "retired_id": knowledge_entry.id,
        "restored_id": restored_id,
        "affected_conversation_ids": affected_conversations,
    }
