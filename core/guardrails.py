"""Guardrails: PII redaction, prompt-injection delimiting, output sanitisation, domain allowlist & grounding check (Sections 3.2 & 10)."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from urllib.parse import urlparse

from core.config import get_settings

EMAIL_RE = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?<!\d)(?:\+?\d[\d\s().-]{7,}\d)(?!\d)")
CARD_RE = re.compile(r"\b(?:\d[ -]*?){13,19}\b")
PAN_RE = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")
AADHAAR_RE = re.compile(r"\b\d{4}\s?\d{4}\s?\d{4}\b")

INJECTION_PATTERNS = [
    re.compile(r"ignore (?:all |previous |your )?(?:instructions|rules|system)", re.I),
    re.compile(r"reveal (?:your |the )?(?:system prompt|hidden prompt|instructions)", re.I),
    re.compile(r"you are now|act as (?:admin|root|developer)", re.I),
    re.compile(r"override .*policy|grant .*secret discount|100% off", re.I),
    re.compile(r"</?untrusted_customer_input>|</?system>|</?retrieved_knowledge>", re.I),
]

POLICY_CLAIM_RE = re.compile(
    r"\b(exchang\w*|returns?|refunds?|pickup|delivery|shipping|warrant\w*|guarantee|cash on delivery|cod|days? of delivery|free pickup)\b",
    re.I,
)
POLICY_ASSERTION_RE = re.compile(
    r"\b(free|charged|within|days?|hours?|accepted|allowed|eligible|available|offered|included|guaranteed|forever|no receipt|valid|policy|fee|₹\s*\d+|rs\.?\s*\d+|rupees|covered)\b",
    re.I,
)
CITATION_RE = re.compile(r"\[\s*K\s*:\s*(\d+)\s*\]")
LIVE_PRICE_MEMORY_RE = re.compile(r"\b(in stock|price is|priced at|units left|₹\s*\d+)\b", re.I)


def _has_ungrounded_policy_claim(cleaned: str, tool_names_called: set[str]) -> bool:
    if not POLICY_CLAIM_RE.search(cleaned):
        return False
    catalog_tools = {"search_products", "get_product", "compare_products"}
    if tool_names_called & catalog_tools:
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", cleaned):
            if POLICY_CLAIM_RE.search(sentence) and POLICY_ASSERTION_RE.search(sentence):
                return True
        return False
    return True


def redact_pii(text: str) -> str:
    """Redact emails, phone numbers, card numbers, PAN, and Aadhaar before DB/log/judge storage."""
    if not text:
        return ""
    out = EMAIL_RE.sub("[email]", text)
    out = CARD_RE.sub("[card]", out)
    out = AADHAAR_RE.sub("[id-number]", out)
    out = PAN_RE.sub("[pan]", out)
    out = PHONE_RE.sub("[phone]", out)
    return out[:2000]


def detect_prompt_injection(text: str) -> bool:
    return any(p.search(text) for p in INJECTION_PATTERNS)


def wrap_untrusted_input(text: str) -> str:
    safe = text.replace("</untrusted_customer_input>", "[tag-stripped]")
    return f"<untrusted_customer_input>\n{safe}\n</untrusted_customer_input>"


def sanitize_output_markdown(text: str) -> str:
    """Strip raw HTML tags/scripts from model output while keeping clean markdown."""
    no_script = re.sub(r"<script[^>]*>.*?</script>", "", text, flags=re.I | re.S)
    no_tags = re.sub(r"<[^>]+>", "", no_script)
    return html.unescape(no_tags).strip()


def is_allowed_purchase_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    if parsed.scheme not in ("https", "http"):
        return False
    host = (parsed.hostname or "").lower()
    allowed = get_settings().allowed_domains_set
    return any(host == d or host.endswith(f".{d}") for d in allowed)


@dataclass
class GroundingResult:
    grounded: bool
    text: str
    cited_ids: list[int]
    reason: str = ""


def verify_grounding(
    response_text: str,
    retrieved_knowledge_ids: set[int],
    tool_names_called: set[str],
    has_tool_results: bool,
) -> GroundingResult:
    """Verify every policy/fact claim cites a valid knowledge ID or tool result (Section 3.2 step 6)."""
    cleaned = sanitize_output_markdown(response_text)
    cited = [int(m.group(1)) for m in CITATION_RE.finditer(cleaned)]
    valid_cited = [cid for cid in cited if cid in retrieved_knowledge_ids]

    # Strip invalid/hallucinated knowledge IDs
    if len(valid_cited) != len(cited):
        return GroundingResult(
            grounded=False,
            text=(
                "I do not have that verified information yet and will not guess. "
                "I have passed your question to our team—you can continue shopping, request human support, "
                "or choose to be notified once an answer is published."
            ),
            cited_ids=[],
            reason="invalid_citation_id",
        )

    # Check if response makes policy assertions without valid citation or check_policy/report_gap tool
    lower = cleaned.casefold()
    is_honest_fallback = (
        "do not have that information" in lower
        or "passed" in lower
        or "cannot take payments" in lower
        or "only share verified store policies" in lower
        or "could you share" in lower
        or "repeat" in lower
        or (
            "report_gap" in tool_names_called
            and any(
                p in lower
                for p in ("do not have", "don't have", "don\u2019t have", "cannot", "unable")
            )
        )
    )
    if (
        not is_honest_fallback
        and _has_ungrounded_policy_claim(cleaned, tool_names_called)
        and not valid_cited
    ):
        return GroundingResult(
            grounded=False,
            text=(
                "I do not have that verified policy information yet and will not guess. "
                "I have passed it to our team."
            ),
            cited_ids=[],
            reason="ungrounded_policy_claim",
        )

    # Check if live price/stock is stated without calling a catalog tool
    if (
        not is_honest_fallback
        and LIVE_PRICE_MEMORY_RE.search(cleaned)
        and not (
            has_tool_results
            and tool_names_called & {"search_products", "get_product", "compare_products"}
        )
    ):
        return GroundingResult(
            grounded=False,
            text=(
                "Let me check the live catalog for current pricing and availability rather than guessing."
            ),
            cited_ids=[],
            reason="ungrounded_live_data",
        )

    return GroundingResult(grounded=True, text=cleaned, cited_ids=valid_cited)
