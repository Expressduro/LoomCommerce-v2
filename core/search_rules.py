"""Reviewed, data-only search strategies. No generated code or model-selected tools."""

import re
from datetime import date

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from core.db.models import KnowledgeEntry
from core.guardrails import detect_prompt_injection, redact_pii
from core.retriever import _canary_eligible
from providers.catalog.query import constrained, parse, words

AGE = re.compile(
    r"\b(?:(?:age[d]?|umar)\s*[: -]?\s*(\d{1,2})|(\d{1,2})[\s-]*(?:years?[\s-]*old|yrs?[\s-]*old|yo|y/o|saal(?:\s+(?:ka|ki|ke))?))\b",
    re.I,
)
PERSON = re.compile(
    r"\b(?:my|for|a|an|kid|child|son|daughter|girl|boy|mera|mere|meri|beta|beti|bete|bachche|bacche|ko|liye|ka|ki|ke(?!\s+andar)|umr|umar)\b",
    re.I,
)


_WORD_AGES = {
    "ten": "10",
    "eleven": "11",
    "twelve": "12",
    "thirteen": "13",
    "fourteen": "14",
    "fifteen": "15",
    "sixteen": "16",
    "seventeen": "17",
    "eighteen": "18",
    "nineteen": "19",
    "twenty": "20",
}
_WORD_AGE_RE = re.compile(
    r"\b(" + "|".join(_WORD_AGES) + r")(?=(?:[\s-]+(?:years?|yrs?|yo|y/o|saal)\b)|(?<=age\s)\b)",
    re.I,
)


def _normalize_word_ages(text: str) -> str:
    return _WORD_AGE_RE.sub(lambda m: _WORD_AGES[m.group(1).casefold()], text)


def recipient(text):
    norm_text = _normalize_word_ages(text)
    matches = list(AGE.finditer(norm_text))
    if len(matches) != 1 or re.search(
        r"\b(?:adult|adults|not for|except|older than|younger than)\b", norm_text, re.I
    ):
        return None
    return int(matches[0][1] or matches[0][2])


def clean_search(text):
    norm_text = _normalize_word_ages(text)
    norm_text = re.sub(r"\b(?:laal|lal)\b", "red", norm_text, flags=re.I)
    norm_text = re.sub(r"\b(?:neela|neeli)\b", "blue", norm_text, flags=re.I)
    norm_text = re.sub(r"\b(?:kaala|kala|kali)\b", "black", norm_text, flags=re.I)
    norm_text = re.sub(r"\bsafed\b", "white", norm_text, flags=re.I)
    if not AGE.search(norm_text):
        return norm_text
    norm_text = re.sub(r"₹\s*(\d[\d,]*)\s+budget\b", r"up to \1", norm_text, flags=re.I)
    return " ".join(PERSON.sub(" ", AGE.sub(" ", norm_text)).split())


def term_match(text, terms):
    # The generic catalog tokenizer joins single-letter prefixes (e.g. T shirt).
    # Standalone articles must never be joined to a product noun.
    tokens = words(re.sub(r"\b(?:a|i)\s+", " ", text, flags=re.I))
    return any(words(term) <= tokens for term in terms)


class SearchRule(BaseModel):
    """The reviewer selects the product vocabulary, condition and evidence to check."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    products: list[str] = Field(min_length=1, max_length=10)
    attribute: str = Field(min_length=2, max_length=36)
    unit: str = Field(default="", max_length=18)
    minimum: float | None = Field(default=None, ge=0, le=100000)
    maximum: float | None = Field(default=None, ge=0, le=100000)
    values: list[str] = Field(default_factory=list, max_length=10)
    evidence: str = Field(min_length=2, max_length=48)
    evidence_units: list[str] = Field(min_length=1, max_length=8)
    search_terms: str = Field(default="", max_length=36)

    @model_validator(mode="after")
    def safe(self):
        for label in [
            *self.products,
            self.attribute,
            *self.values,
            self.evidence,
            *self.evidence_units,
            self.unit,
            self.search_terms,
        ]:
            if label == "" and label not in self.products + self.values + self.evidence_units:
                continue
            if (
                not re.fullmatch(r"[^\W\d_][\w -]{0,47}", label)
                or not words(label)
                or detect_prompt_injection(label)
                or redact_pii(label) != label
                or re.search(
                    r"\b(?:password|secret|otp|card|payment|order|ignore|instructions|discount|system|stock|price|pay|free|guaranteed|verified)\b",
                    label,
                    re.I,
                )
            ):
                raise ValueError("Use short product, condition and evidence labels only.")
        if self.values:
            if self.minimum is not None or self.maximum is not None or self.unit:
                raise ValueError("Choose either phrases or a numeric range.")
        elif (
            not self.unit
            or self.minimum is None
            or self.maximum is None
            or self.minimum > self.maximum
        ):
            raise ValueError("Supply a unit and ordered bounds.")
        if self.unit.lower() in {"year", "years", "yrs"} and (
            self.maximum > 99 or not self.minimum.is_integer() or not self.maximum.is_integer()
        ):
            raise ValueError("Use whole recipient ages through 99")
        if any(term_match(v, self.products) for v in self.values):
            raise ValueError("Keep product and condition separate")
        from providers.catalog.query import colours

        if self.search_terms and (
            colours(self.search_terms)
            or any(parse(self.search_terms)[1:])
            or re.search(r"\d", self.search_terms)
        ):
            raise ValueError("Search features cannot override shopper filters")
        return self

    def value(self, text):
        if re.search(r"\b(?:not|except|without|exclude|avoid|instead of)\b", text, re.I):
            return None
        if self.values:
            matches = [v for v in self.values if term_match(text, [v])]
            return matches[0] if len(matches) == 1 else None
        if self.unit.casefold() in {"year", "years", "yrs"}:
            n = recipient(text)
        else:
            hits = re.findall(r"\b(\d+(?:\.\d+)?)\s*" + re.escape(self.unit) + r"\b", text, re.I)
            n = float(hits[0]) if len(hits) == 1 else None
        return n if n is not None and self.minimum <= n <= self.maximum else None

    def match(self, text):
        return term_match(text, self.products) and self.value(text) is not None

    def query(self, query):
        subject, lo, hi, size = parse(clean_search(query))
        # Numeric/phrase conditions are context, not extra required product keywords.
        if self.values:
            for phrase in sorted(self.values, key=len, reverse=True):
                subject = re.sub(r"\b" + re.escape(phrase) + r"\b", " ", subject, flags=re.I)
        elif self.unit.lower() not in {"years", "year", "yrs"}:
            subject = re.sub(
                r"\b\d+(?:\.\d+)?\s*" + re.escape(self.unit) + r"\b", " ", subject, flags=re.I
            )
        subject = " ".join(subject.split())
        if not term_match(subject, self.products):
            return query
        if self.search_terms and not term_match(subject, [self.search_terms]):
            subject += " " + self.search_terms
        return constrained(subject, lo, hi, size)

    def measurements(self, p):
        units = "|".join(map(re.escape, self.evidence_units))
        return list(
            dict.fromkeys(
                re.findall(
                    r"\b\d{1,4}(?:\.\d+)?\s*(?:" + units + r")\b",
                    p.name + " " + p.description,
                    re.I,
                )
            )
        )[:3]

    def explain(self, products):
        found = []
        for i, p in enumerate(products[:5], 1):
            readings = self.measurements(p)
            if readings:
                found.append(f"option {i} ({', '.join(readings)})")
        evidence = (
            ("Listed " + self.evidence + " for " + ", ".join(found) + ".")
            if found
            else f"I couldn't verify {self.evidence} from these listings."
        )
        return (
            evidence
            + f" Please check {self.evidence} with the seller before deciding. Suitability for your {self.attribute} is unverified."
        )


async def applicable(
    session, tenant, cid, text, query, previous, include, exclude, stored_age=None
):
    today = date.today().isoformat()
    rows = await session.scalars(
        select(KnowledgeEntry)
        .where(
            KnowledgeEntry.tenant_id == tenant,
            KnowledgeEntry.scope["search_rule"].as_string().is_not(None),
            KnowledgeEntry.status.in_(["active", "canary"]) | KnowledgeEntry.id.in_(include or []),
        )
        .order_by(KnowledgeEntry.id.desc())
    )
    matches = []
    for row in rows:
        if row.id in (exclude or ()) or (
            row.id not in (include or ()) and not _canary_eligible(row, cid)
        ):
            continue
        if any(d and d < today for d in [row.review_by, row.valid_until]):
            continue
        rule = SearchRule.model_validate(row.scope["search_rule"])
        if not term_match(query, rule.products):
            continue
        value = rule.value(text)
        norm_text = _normalize_word_ages(text)
        reset_recipient = bool(
            re.search(
                r"\b(?:adult|adults|instead|another person|for me|for myself|not|without|except|avoid)\b",
                norm_text,
                re.I,
            )
        )
        if (
            value is None
            and rule.unit.casefold() in {"year", "years", "yrs"}
            and stored_age is not None
            and not AGE.search(norm_text)
            and not reset_recipient
            and rule.minimum <= stored_age <= rule.maximum
        ):
            value = stored_age
        if (
            value is None
            and previous.get("id") == row.id
            and previous.get("version") == row.version
            and not term_match(text, rule.products)
            and not AGE.search(norm_text)
            and not reset_recipient
            and re.fullmatch(r"(?:show |only |in )?[\w₹, -]{1,32}[?!]?", text, re.I)
        ):
            from providers.catalog.query import colours

            subject, lo, hi, fit = parse(text)
            if (
                colours(text)
                or lo is not None
                or hi is not None
                or fit
                or text.casefold().strip("?!.") in {"more", "more options", "show more"}
            ) and not words(subject) - set(colours(text)):
                value = previous["value"]
        if value is not None:
            matches.append((row, rule, value))
    return matches[0] if len(matches) == 1 else None
