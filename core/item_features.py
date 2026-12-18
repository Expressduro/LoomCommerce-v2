"""Evidence checks for a selected item's feature overview, shared by review and serving."""

import re

from core.guardrails import detect_prompt_injection, redact_pii
from providers.catalog.query import norm, words

_OVERVIEW = re.compile(
    r"\b(?:qualities|(?:key |main |technical )?(?:features|specs|specifications|characteristics|highlights)|what makes (?:this|it|that) special|what.s special about|tell me (?:more )?about (?=this|that|it|the selected))\b"
)
_MIXED = re.compile(
    r"\b(?:and|or|except|not|without|but|vs|compare|order|buy|pay|purchase|payment|return|exchange|warranty|stock|price|cost|rating|reviews?|delivery|checkout|discount|shipping|refund|under|above|other|different|support)\b"
)
_FILLER = re.compile(
    r"\b(?:can|could|would|please|you|u|tell|show|list|give|describe|me|what|which|all|about|is|are|of|the|this|that|does|do|have|has|its|it|selected|item|product|one|main|key|technical|some|for)\b"
)


def overview(text):
    """None for other intents, empty for a pronoun, otherwise the retained subject."""
    q = " ".join(norm(text).split()).strip(" ?!.,")
    if (
        not _OVERVIEW.search(q)
        or _MIXED.search(q)
        or detect_prompt_injection(q)
        or re.search(r"[/:;@<>]", q)
    ):
        return None
    subject = " ".join(_FILLER.sub(" ", _OVERVIEW.sub(" ", q)).split())
    return subject if len(subject.split()) <= 6 else None


def matches_selection(subject, product):
    if not subject:
        return True
    tokens = words(
        product["name"] + " " + product.get("category", "") + " " + product.get("brand", "")
    )
    return all(t in tokens for t in words(subject))


def feature_summary(result):
    """Only display concrete facts. A rating or colour alone cannot answer an overview."""
    product = result.result["product"]
    title = product["name"]
    details = result.result.get("details") or ""

    def safe(value):
        return (
            redact_pii(value) == value
            and not detect_prompt_injection(value)
            and not re.search(
                r"\[K:|https?://|@|[<>₹]|payment|password|verify additional details|ignore instructions",
                value,
                re.I,
            )
        )

    facts = []
    for field in details.split(" · "):
        field = field.strip()
        if not safe(field) or re.match(
            r"^(?:seller details|ratings?|colou?r|price|stock|model|brand|sku|reviews?|availability)\b",
            field,
            re.I,
        ):
            continue
        if re.search(r"\b(?:sold by|item from)\b", field, re.I):
            continue
        if field.casefold().startswith("description") and (
            len(words(field)) < 6 or words(field) - {"description"} <= words(title)
        ):
            continue
        if re.search(r"\w+\s*[—:]\s*\S", field) or len(words(field)) >= 5:
            facts.append(field[:260])
    # Dimensions, capacity, power, etc. Do not infer the meaning of an unlabelled value.
    measures = re.findall(
        r"\b\d+(?:\.\d+)?\s*(?:[kmgt]b(?:\s+(?:ssd|hdd|ram))?|mah|wh|[km]?w|hz|kg|g|mm|cm|ml|litres?|l|inches|hours?)\b",
        title,
        re.I,
    )
    if not safe(title):
        measures = []
    if facts:
        return "The seller lists these features: " + " · ".join(facts[:5]), True
    if measures:
        return "The listing title specifies " + ", ".join(dict.fromkeys(measures)) + ".", False
    return "", False
