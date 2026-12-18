"""Inline Gap Detector (Section 7.1): captures explicit, ungrounded, weak-retrieval, tool-failure, ASR, and policy signals."""

from __future__ import annotations

import asyncio
import re
import uuid
from dataclasses import dataclass


@dataclass
class DetectedGapSignal:
    signal_type: str
    cause_hint: str
    confidence: float
    question_text: str


def detect_inline_gaps(
    *,
    user_text: str,
    channel: str,
    asr_confidence: float | None,
    best_retrieval_score: float,
    tool_results: list[dict],
    reported_gap: dict[str, str] | None,
    grounding_failed: bool,
    grounding_reason: str,
    previous_customer_questions: list[str],
    previous_assistant_was_fallback: bool,
    assistant_reply: str,
    intent: str = "",
    approved_answer: bool = False,
) -> list[DetectedGapSignal]:
    signals: list[DetectedGapSignal] = []

    # 1. Voice ASR error: route to Audio issues dashboard, NEVER create a knowledge gap (Section 8.4)
    if channel == "voice" and asr_confidence is not None and asr_confidence < 0.65:
        signals.append(
            DetectedGapSignal(
                signal_type="low_asr_confidence",
                cause_hint="ASR_ERROR",
                confidence=round(1.0 - asr_confidence, 3),
                question_text=user_text,
            )
        )
        return signals

    # One primary outcome per turn. Never turn service errors or refusals into lessons.
    def outcome(signal, cause, score):
        return [DetectedGapSignal(signal, cause, score, user_text)]

    reason = (reported_gap or {}).get("reason")
    if reason in {
        "POLICY_REFUSAL",
        "OUT_OF_SCOPE",
        "TOOL_MISSING",
        "ASR_ERROR",
        "TRANSIENT",
        "AMBIGUOUS",
    }:
        return outcome("explicit_inability", reason, 0.95)
    if any(t.get("status") == "error" for t in tool_results):
        return outcome("tool_failure", "TRANSIENT", 0.85)
    if reason == "KNOWLEDGE_MISSING" and reported_gap.get("signal_type") == "missing_specification":
        return outcome("missing_specification", reason, 0.95)
    if approved_answer and not grounding_failed:
        return []
    if any(t.get("tool") == "check_policy" and t.get("status") == "empty" for t in tool_results):
        return outcome("weak_retrieval", "KNOWLEDGE_MISSING", 0.98)
    if any(
        t.get("tool") in {"search_products", "get_product", "compare_products"}
        and t.get("status") == "empty"
        for t in tool_results
    ):
        return outcome("empty_search", "SEARCH_MISS" if intent == "search" else "TRANSIENT", 0.8)
    if reason in {"KNOWLEDGE_MISSING", "BEHAVIOR_GAP"}:
        sig_name = (reported_gap or {}).get("signal_type") or "explicit_inability"
        return outcome(sig_name, reason, 0.95)
    if intent == "policy" and not approved_answer:
        return outcome("unverified_policy", "KNOWLEDGE_MISSING", 0.90)
    if grounding_failed:
        cause = (
            "KNOWLEDGE_MISSING"
            if intent == "policy" or "policy" in grounding_reason or "citation" in grounding_reason
            else "BEHAVIOR_GAP"
        )
        return outcome("ungrounded_claim:" + grounding_reason, cause, 0.88)
    # A fallback can still occur after a tool reported success. Do not silently
    # discard it or misclassify a successful, cited answer.
    reply = " ".join(assistant_reply.casefold().replace("’", "'").split())
    if intent == "checkout":
        return outcome("unsupported_checkout", "TOOL_MISSING", 0.99)
    if not reply or re.search(
        r"\b(?:i (?:do not|don't) (?:know|have (?:that|a verified) (?:information|answer))|"
        r"i (?:cannot|can't|couldn't) (?:verify|answer|confirm)|i have passed it to our team)\b",
        reply,
    ):
        return outcome(
            "unanswered_reply", "KNOWLEDGE_MISSING" if intent == "item" else "BEHAVIOR_GAP", 0.9
        )
    # Repetition alone is not evidence of a bad answer.
    return []


# Stable specifications can be verified by staff. Price, stock and current
# availability must always be checked at the source.
FACTS = (
    (
        r"\b(?:fabric|material|made (?:of|from)|composition)\b",
        r"\b(?:material|fabric|cotton|polyester|linen|leather|nylon|wool|silk|denim|steel|wood|plastic|rubber|viscose|suede|aluminium)\b",
    ),
    (r"\b(?:ingredients?|contains? nuts)\b", r"\bingredients?\b"),
    (
        r"\b(?:dimensions?|measurements?)\b",
        r"\b(?:dimensions?|width|height|length|measurements?)\b|\d\s*(?:cm|mm|inches)\b",
    ),
    (r"\b(?:weigh|weight)\b", r"\bweight\b|\d\s*(?:kg|g|grams?|lbs?)\b"),
    (
        r"\b(?:country of origin|where .+ made)\b",
        r"\b(?:country of origin|made in|manufactured in)\b",
    ),
    (
        r"\b(?:wash care|washing instructions|machine wash\w*|how (?:do|can|should) i wash)\b",
        r"\b(?:machine wash\w*|hand wash\w*|dry clean\w*|wash care)\b",
    ),
    (
        r"\b(?:waterproof|water[- ]resistant|rainproof)\b",
        r"\b(?:waterproof|water[- ]resistant|water repellent|not waterproof)\b",
    ),
    (
        r"\b(?:pockets?|compartments?|zipper|closure|strap|handle|detachable|lining)\b",
        r"\b(?:pockets?|compartments?|zipper|closure|strap|handle|detachable|lining)\b",
    ),
    (
        r"\b(?:battery|capacity|compatible|compatibility|bluetooth|waterproof)\b",
        r"\b(?:battery|mah|hours?|capacity|litres?|liters?|compatible|bluetooth|waterproof)\b",
    ),
)

LIVE_ITEM_CAPABILITY_RE = re.compile(
    r"\b(?:customer\s+ratings?|star\s+ratings?|ratings?|reviews?|how\s+many\s+stars|seller\s+rating|user\s+feedback)\b",
    re.I,
)
RATING_EVIDENCE_RE = re.compile(r"\b(?:rating\s*[—:-]\s*\d|\d(?:\.\d)?\s*/\s*5\b|\bstars?\b)", re.I)


def missing_item_capability(question, results):
    """Detect requests for live item data (e.g. customer ratings/reviews) missing from listing details."""
    if not LIVE_ITEM_CAPABILITY_RE.search(question):
        return False
    for result in results:
        if (
            result.tool != "get_product"
            or result.status != "ok"
            or not result.args.get("include_details")
        ):
            continue
        details = result.result.get("details") or ""
        if not RATING_EVIDENCE_RE.search(details):
            return True
    return False


def missing_specification(question, results):
    """Require a selected product and a successful lookup; escalate when details are unverified or missing."""
    for result in results:
        if (
            result.tool != "get_product"
            or result.status != "ok"
            or not result.args.get("include_details")
        ):
            continue
        product = result.result.get("product") or {}
        details = result.result.get("details") or ""
        if not product:
            continue
        if product.get("web_source") and (not details or "verify additional details" in details):
            return True
        evidence = " ".join((product.get("name") or "", details))
        if any(
            re.search(ask, question, re.I) and not re.search(answer, evidence, re.I)
            for ask, answer in FACTS
        ):
            return True
    return False


# Process-local wakeups carry no customer data. The dashboard also polls
# storage for writes from other workers and for recovery after reconnects.
_revisions: dict[str, str] = {}
_waiters: dict[str, set[asyncio.Event]] = {}


def notify_review(tenant_id: str, turn: dict):
    if turn.get("gaps_detected"):
        _revisions[tenant_id] = uuid.uuid4().hex
        for waiter in _waiters.get(tenant_id, ()):
            waiter.set()


async def wait_review(tenant_id: str, since: str, disconnected):
    if since == _revisions.get(tenant_id, "0"):
        event = asyncio.Event()
        listeners = _waiters.setdefault(tenant_id, set())
        listeners.add(event)
        try:
            # Keep each wait shorter than the preview server shutdown grace period.
            for _ in range(4):
                try:
                    await asyncio.wait_for(event.wait(), timeout=1)
                    break
                except TimeoutError:
                    if await disconnected():
                        break
        finally:
            listeners.discard(event)
            if not listeners:
                _waiters.pop(tenant_id, None)
    return _revisions.get(tenant_id, "0")
