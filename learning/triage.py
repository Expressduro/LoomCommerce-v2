"""Section 7.2 Gap Triage: classifies unresolved turns and routes appropriately."""

from __future__ import annotations

import re

CAUSE_CLASSES = (
    "KNOWLEDGE_MISSING",
    "BEHAVIOR_GAP",
    "TOOL_MISSING",
    "POLICY_REFUSAL",
    "ASR_ERROR",
    "AMBIGUOUS",
    "TRANSIENT",
    "SEARCH_MISS",
    "OUT_OF_SCOPE",
)

ROUTE_DESTINATIONS = {
    "KNOWLEDGE_MISSING": "needs_answer",
    "BEHAVIOR_GAP": "needs_answer",
    "TOOL_MISSING": "tool_requests",
    "POLICY_REFUSAL": "policy_refusal_log",
    "ASR_ERROR": "audio_issues",
    "AMBIGUOUS": "needs_answer",
    "TRANSIENT": "needs_answer",
    "SEARCH_MISS": "needs_answer",
    "OUT_OF_SCOPE": "needs_answer",
}


REVIEWABLE = frozenset(
    cause for cause, route in ROUTE_DESTINATIONS.items() if route == "needs_answer"
)


# Reviewable does not imply permission to execute a new action.
REPLY_ONLY = frozenset({"OUT_OF_SCOPE", "AMBIGUOUS", "SEARCH_MISS", "TRANSIENT"})
TEACHABLE = REVIEWABLE - REPLY_ONLY


def classify_cause(signal_type: str, cause_hint: str, question_text: str) -> str:
    if cause_hint in CAUSE_CLASSES:
        return cause_hint
    lower = question_text.casefold()
    if signal_type == "low_asr_confidence":
        return "ASR_ERROR"
    if signal_type == "tool_failure":
        return "TRANSIENT"
    if re.search(r"place .*order|order for me|take .*payment|pay for me|track my shipment", lower):
        return "TOOL_MISSING"
    if re.search(r"secret discount|unauthori[sz]ed|override|free forever", lower):
        return "POLICY_REFUSAL"
    if re.search(r"weather|cricket|politics|recipe|movie", lower):
        return "OUT_OF_SCOPE"
    if len(question_text.split()) <= 2:
        return "AMBIGUOUS"
    if signal_type == "customer_rephrase_after_fallback":
        return "BEHAVIOR_GAP"
    return "KNOWLEDGE_MISSING"


def route_for_cause(cause_class: str) -> str:
    return ROUTE_DESTINATIONS.get(cause_class, "reliability_alerts")
