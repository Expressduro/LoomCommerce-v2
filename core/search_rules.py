"""Reviewed, data-only search strategies. No generated code or model-selected tools."""

import re
from datetime import date

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from core.db.models import KnowledgeEntry
from core.guardrails import detect_prompt_injection, redact_pii
from core.recipient_slots import extract, remove_context
from core.retriever import _canary_eligible
from providers.catalog.query import constrained, parse, words


def recipient(text):
    return extract(text).age


def clean_search(text):
    norm_text = text
    norm_text = re.sub(r"\b(?:laal|lal)\b", "red", norm_text, flags=re.I)
    norm_text = re.sub(r"\b(?:neela|neeli)\b", "blue", norm_text, flags=re.I)
    norm_text = re.sub(r"\b(?:kaala|kala|kali)\b", "black", norm_text, flags=re.I)
    norm_text = re.sub(r"\bsafed\b", "white", norm_text, flags=re.I)
    if extract(norm_text).kind not in {"exact", "ambiguous"}:
        return norm_text
    norm_text = re.sub(r"₹\s*(\d[\d,]*)\s+budget\b", r"up to \1", norm_text, flags=re.I)
    return remove_context(norm_text, extract(norm_text))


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
    evidence_units: list[str] = Field(default_factory=list, max_length=8)
    evidence_terms: list[str] = Field(
        default_factory=list,
        max_length=8,
        description="Exact affirmative listing phrases to check instead of numeric units.",
    )
    evidence_minimum: float | None = Field(
        default=None,
        ge=0,
        le=100000,
        description="Optional minimum listed measurement explicitly authorized by the reviewer.",
    )
    search_terms: str = Field(default="", max_length=36)

    @model_validator(mode="after")
    def safe(self):
        for label in [
            *self.products,
            self.attribute,
            *self.values,
            self.evidence,
            *self.evidence_units,
            *self.evidence_terms,
            self.unit,
            self.search_terms,
        ]:
            if (
                label == ""
                and label
                not in self.products + self.values + self.evidence_units + self.evidence_terms
            ):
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
        if bool(self.evidence_units) == bool(self.evidence_terms):
            raise ValueError("Choose either numeric evidence units or listing phrases.")
        if self.evidence_minimum is not None and not self.evidence_units:
            raise ValueError("A minimum measurement requires numeric evidence units.")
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

    def assess(self, text, subject=None, slot=None):
        if not term_match(subject or text, self.products):
            return "skip", None
        if self.unit.casefold() in {"year", "years", "yrs"}:
            slot = slot or extract(text)
            if slot.kind == "ambiguous":
                return "clarify", None
            if slot.kind == "exact" and self.minimum <= slot.age <= self.maximum:
                return "apply", slot.age
            return "skip", None
        value = self.value(text)
        return ("apply", value) if value is not None else ("skip", None)

    def match(self, text):
        return self.assess(text)[0] == "apply"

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
        from providers.catalog.query import colours, without_colours

        subject = " ".join(subject.split())
        shades = colours(subject)
        if len(shades) == 1 and subject.split()[-1:] == shades:
            subject = (shades[0] + " " + without_colours(subject)).strip()
        if not term_match(subject, self.products):
            return query
        if self.search_terms and not term_match(subject, [self.search_terms]):
            subject += " " + self.search_terms
        return constrained(subject, lo, hi, size)

    def measurements(self, p):
        listing = p.name + " " + p.description
        if self.evidence_terms:
            found = []
            for phrase in self.evidence_terms:
                hits = list(
                    re.finditer(r"(?<![\w-])" + re.escape(phrase) + r"(?![\w-])", listing, re.I)
                )
                if hits and not any(
                    re.search(
                        r"\b(?:no|not|non|without|never|incompatible|unsupported)\b(?:\s+\w+){0,3}\s*$",
                        listing[max(0, m.start() - 55) : m.start()],
                        re.I,
                    )
                    or re.match(r"\s+(?:not|unsupported|unavailable)\b", listing[m.end() :], re.I)
                    for m in hits
                ):
                    found.append(hits[0][0])
            return found[:3]
        units = "|".join(map(re.escape, self.evidence_units))
        pattern = r"\b\d{1,4}(?:\.\d+)?\s*(?:" + units + r")\b"
        if self.evidence_minimum is not None:
            # A unit can describe multiple features in a listing. Require the
            # reviewed measurement label next to a numeric reading.
            label = r"(?<!\w)" + re.escape(self.evidence) + r"(?!\w)"
            pattern = (
                r"(?:"
                + label
                + r"\s*[:=-]?\s*("
                + pattern
                + r")|("
                + pattern
                + r")\s*"
                + label
                + r"\b)"
            )
            readings = [a or b for a, b in re.findall(pattern, listing, re.I)]
        else:
            readings = re.findall(pattern, listing, re.I)
        return list(dict.fromkeys(readings))[:3]

    def minimum_status(self, readings):
        if not readings or self.evidence_minimum is None:
            return None
        values = [float(re.match(r"\d+(?:\.\d+)?", reading)[0]) for reading in readings]
        if all(value >= self.evidence_minimum for value in values):
            return "meets reviewed minimum"
        if all(value < self.evidence_minimum for value in values):
            return "below reviewed minimum"
        return "mixed readings, check exact variant"

    def rank_products(self, products):
        if not self.evidence_terms and self.evidence_minimum is None:
            return products

        def priority(product):
            readings = self.measurements(product)
            if self.evidence_terms:
                return 0 if readings else 1
            status = self.minimum_status(readings)
            if status == "meets reviewed minimum":
                return 0
            return 2 if status == "below reviewed minimum" else 1

        return sorted(products, key=priority)

    def explain(self, products):
        found = []
        for i, p in enumerate(products[:5], 1):
            readings = self.measurements(p)
            if readings:
                detail = ", ".join(readings)
                if status := self.minimum_status(readings):
                    detail += "; " + status
                found.append(f"option {i} ({detail})")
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
    session, tenant, cid, text, query, previous, include, exclude, stored_age=None, slot=None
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
        slot = slot or extract(text)
        action, value = rule.assess(text, query, slot)
        if action == "clarify":
            return (row, rule, None)
        reset_recipient = slot.kind != "absent"
        if (
            value is None
            and rule.unit.casefold() in {"year", "years", "yrs"}
            and stored_age is not None
            and not reset_recipient
            and rule.minimum <= stored_age <= rule.maximum
        ):
            value = stored_age
        if (
            value is None
            and previous.get("id") == row.id
            and previous.get("version") == row.version
            and not term_match(text, rule.products)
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
