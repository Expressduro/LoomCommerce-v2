"""Section 7.4 & 7.5 Lesson Extraction and Live-Data Guard."""

from __future__ import annotations

import re
from typing import Any

from core.guardrails import detect_prompt_injection, redact_pii

LIVE_VALUE_ONLY_RE = re.compile(
    r"\b(in stock|units left|only \d+ left|current price is|priced at|price is ₹|mrp is)\b",
    re.I,
)


class LiveValuePolicyError(ValueError):
    """Raised when an admin answer tries to memorise live price or stock (Section 7.4)."""


def validate_not_live_data(answer_text: str) -> None:
    if detect_prompt_injection(answer_text) or redact_pii(answer_text) != answer_text:
        raise LiveValuePolicyError(
            "Remove private information or unsafe instructions before review."
        )
    if LIVE_VALUE_ONLY_RE.search(answer_text) or re.search(
        r"\b(price|costs?|mrp|stock)\b.{0,16}\d|\d+\s*(?:units?|pieces?)\s*(?:available|left)",
        answer_text,
        re.I,
    ):
        raise LiveValuePolicyError(
            "Rejected: 'use a tool'. Live values such as price or stock must come from catalog tools, not learned knowledge."
        )


def _split_exceptions(answer_text: str) -> list[str]:
    exceptions: list[str] = []
    for m in re.finditer(
        r"\b(not valid for[^.;]+|except[^.;]+|excluding[^.;]+|does not apply to[^.;]+)",
        answer_text,
        re.I,
    ):
        exceptions.append(m.group(1).strip())
    return exceptions


async def extract_structured_lesson(
    *,
    answer_text: str,
    lesson_type: str,
    representative_question: str,
    scope: dict[str, Any],
    valid_until: str | None,
    resolution_id: int,
    extra_questions: list[str] | None = None,
) -> dict[str, Any]:
    validate_not_live_data(answer_text)

    canonical_questions = [representative_question]
    for q in extra_questions or []:
        if q.strip() and q.strip() not in canonical_questions:
            canonical_questions.append(q.strip())

    # The human-approved wording is authoritative. Do not allow a model
    # rewrite or prompt echo to change obligations, dates or fees.
    statement = answer_text.strip()
    exceptions = _split_exceptions(statement)
    conditions = dict(scope)

    return {
        "type": lesson_type,
        "canonical_questions": canonical_questions,
        "statement": statement,
        "conditions": conditions,
        "exceptions": exceptions,
        "valid_until": valid_until,
        "source": f"resolution_{resolution_id}",
    }
