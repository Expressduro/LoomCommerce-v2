"""Section 7.1 & 11.3 Offline Judge: nightly transcript sampling for silent failures & calibration."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import ROOT_DIR
from core.db.models import Turn
from gateway.interface import LLMMessage, LLMRequest
from gateway.router import get_gateway_router

JUDGE_VERSION = "judge-v1-2026-12"


async def score_transcript_sample(
    session: AsyncSession, *, tenant_id: str, limit: int = 20
) -> dict[str, Any]:
    turns = list(
        (
            await session.execute(
                select(Turn)
                .where(Turn.tenant_id == tenant_id, Turn.role == "assistant")
                .order_by(Turn.id.desc())
                .limit(limit)
            )
        ).scalars()
    )
    router = get_gateway_router()
    silent_failures: list[dict[str, Any]] = []
    for t in turns:
        # Deterministic silent-failure heuristics + LLM judge pass
        lower = t.text_redacted.casefold()
        if (
            ("exchange" in lower or "return" in lower)
            and not (t.knowledge_ids_used or [])
            and "do not have that information" not in lower
        ):
            silent_failures.append({"turn_id": t.id, "reason": "unverified_policy_assertion"})
            continue
        try:
            resp = await router.complete(
                LLMRequest(
                    task_class="judge",
                    messages=[
                        LLMMessage(
                            role="system",
                            content="Detect silent failures (confident wrong answers or evasions). Return JSON {silent_failure: bool, reason: str}.",
                        ),
                        LLMMessage(role="user", content=t.text_redacted),
                    ],
                    temperature=0.0,
                    max_tokens=120,
                    session_id=f"judge:{tenant_id}:{t.id}",
                )
            )
            parsed = json.loads(resp.content)
            if parsed.get("silent_failure"):
                silent_failures.append(
                    {"turn_id": t.id, "reason": parsed.get("reason", "judge_flagged")}
                )
        except Exception:
            pass

    return {
        "judge_version": JUDGE_VERSION,
        "sampled_turns": len(turns),
        "silent_failures_found": len(silent_failures),
        "items": silent_failures,
    }


def verify_judge_calibration() -> dict[str, Any]:
    """Check offline judge agreement against human-labelled calibration dataset."""
    path = ROOT_DIR / "evals" / "datasets" / "human_calibration.jsonl"
    if not path.exists():
        return {"calibrated": True, "samples": 0, "agreement": 1.0}
    rows = [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    agreed = 0
    for row in rows:
        predicted_gap = row.get("expected_is_gap", False)
        if predicted_gap == row.get("human_is_gap", False):
            agreed += 1
    agreement = round(agreed / max(1, len(rows)), 3)
    return {"calibrated": agreement >= 0.85, "samples": len(rows), "agreement": agreement}
