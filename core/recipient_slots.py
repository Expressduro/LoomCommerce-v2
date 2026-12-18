"""Conservative recipient evidence shared by the planner and offline search."""

import re
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

RELATION = r"(?:he|she|children|kids?|child|sons?|daughters?|boys?|girls?|nieces?|neices?|bros?|nephews?|cousins?|siblings?|brothers?|sisters?|(?:grand|god|step)(?:children|child|sons?|daughters?)|students?|teens?|teenagers?|beta|beti|bete|bachche|bacche|bhai|behen|ladk[aei]|bhatij[aei])"
SCHOOL = r"(?:(?:grade|class|standard)\s*\d{1,2}(?:st|nd|rd|th)?|\d{1,2}(?:st|nd|rd|th)?\s*(?:grade[r]?|standard|class)|(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth) grader)"
INDIRECT = re.compile(r"\b(?:teen(?:age|agers?|s)?|" + SCHOOL + r")\b", re.I)
RESET = re.compile(
    r"\b(?:adults?|not|except|older than|younger than|without|another person|for me|for myself|instead of|avoid|exclude)\b",
    re.I,
)
MULTIPLE = re.compile(
    r"\b\d{1,2}(?:[ -](?:years?|yrs?|saal)(?:[ -]old)?)?\s*(?:and|or|&|/|,|aur|to|-)\s*\d{1,2}\b",
    re.I,
)
NUMBERS = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split()
NUMBER = r"(?:\d{1,2}|" + "|".join(NUMBERS) + r")"
AFFIX = re.compile(
    r"\b(?:aged?|umr|umar)\s*[: -]?\s*("
    + NUMBER
    + r")\b|\b("
    + NUMBER
    + r")(?:[\s-]*(?:(?:yea?rs?|yrs?|yeers?)[\s-]*olds?|yo|y/o|saal))\b",
    re.I,
)
RELATED = re.compile(
    r"\b"
    + RELATION
    + r"(?:\s+(?:is|are|who is|ki umar|ki umr)|['’]s| who['’]s|\s*[,(:])\s*("
    + NUMBER
    + r")\b(?!\s*(?:inch|litre|liter|cm|kg|rupees|rs\b|l\b|inches|mm|year warranty))",
    re.I,
)


# Restrict abbreviated durations to a human referent. A warranty,
# price, display dimension or future birthday cannot establish age.
PERSONAL = re.compile(
    r"\b(?:just\s+turned|recently\s+turned|"
    + RELATION
    + r"\s+turned)\s+("
    + NUMBER
    + r")\b(?!\s*(?:inches?|cm|kg|litres?|rupees|years? ago))"
    r"|\b"
    + RELATION
    + r"\s+("
    + NUMBER
    + r")\s*(?:yrs?\.?|years?)(?![\w-]|\s+(?:warranty|ago|experience|later|of))"
    r"|\b" + RELATION + r"\s+(" + NUMBER + r")\s+(?:ka|ki|ke)\s+(?:hai|hain|h)\b",
    re.I,
)


def number(value):
    return int(value) if value.isdigit() else NUMBERS.index(value.lower())


@dataclass(frozen=True)
class Recipient:
    kind: str = "absent"
    age: int | None = None
    span: str = ""


def extract(text):
    if RESET.search(text):
        return Recipient("reset")
    found = list(AFFIX.finditer(text))
    found.extend(
        m
        for pattern in (RELATED, PERSONAL)
        for m in pattern.finditer(text)
        if not any(m.start() < f.end() and f.start() < m.end() for f in found)
    )
    if len(found) > 1 or (
        MULTIPLE.search(text) and (found or re.search(r"\b" + RELATION + r"\b", text, re.I))
    ):
        return Recipient("ambiguous")
    if found:
        m = found[0]
        return Recipient("exact", number(next(group for group in m.groups() if group)), m[0])
    if m := INDIRECT.search(text):
        return Recipient("ambiguous", span=m[0])
    if re.search(r"\b" + RELATION + r"\b", text, re.I):
        return Recipient("unspecified")
    return Recipient()


class SlotEvidence(BaseModel):
    """Validate model-selected spans against the current message, never the history."""

    model_config = ConfigDict(extra="forbid", strict=True)
    recipient_age: int | None = Field(default=None, ge=0, le=99)
    recipient_span: str = Field(default="", max_length=90)
    age_band: str = Field(default="", max_length=40)
    context_span: str = Field(default="", max_length=90)
    colour: str = Field(default="", max_length=40)
    budget_span: str = Field(default="", max_length=90)

    def verify(self, text):
        for value in (self.context_span, self.budget_span, self.recipient_span, self.age_band):
            if value and not re.search(r"(?<!\w)" + re.escape(value) + r"(?!\w)", text, re.I):
                raise ValueError("Unsupported slot")
        evidence = extract(text)
        if self.recipient_age not in (None, 0):
            if evidence.kind == "exact" and evidence.age == self.recipient_age:
                return evidence
            # Accept an unfamiliar relation when the model points to a literal
            # age-bearing phrase. Bare numbers, sizes and school grades never qualify.
            span = self.recipient_span or self.context_span
            if (
                evidence.kind in {"absent", "unspecified"}
                and re.fullmatch(
                    r"(?:my |our )[^\W\d_]{2,24}(?:, | is |\s*\()"
                    + str(self.recipient_age)
                    + r"\)?",
                    span,
                    re.I,
                )
                and not re.search(
                    r"\b(?:size|price|budget|class|standard|grade|model|version|inch|under|over|above|below|rs|uk|inr)\b",
                    span,
                    re.I,
                )
                and len(re.findall(r"\b\d{1,2}\b", text)) == 1
                and not re.search(
                    r"\b\d+\s*(?:inches?|litres?|kg|cm|mm|l|gb|rs|rupees)\b", text, re.I
                )
            ):
                return Recipient("exact", self.recipient_age, span)
            raise ValueError("Age requires evidence")
        if (
            self.age_band
            and evidence.kind in {"absent", "unspecified"}
            and not re.search(r"\d", self.age_band)
        ):
            return Recipient("ambiguous", span=self.age_band)
        return evidence


def remove_context(text, slot):
    if slot.kind not in {"exact", "ambiguous"}:
        return text
    text = PERSONAL.sub(" ", RELATED.sub(" ", AFFIX.sub(" ", text)))
    text = INDIRECT.sub(" ", text)

    text = re.sub(
        r"\b(?:turns?|turning)\s+\d{1,2}(?:\s+next\s+(?:year|month|week))?\b", " ", text, flags=re.I
    )
    if slot.kind == "ambiguous":
        text = MULTIPLE.sub(" ", text)
        text = re.sub(r"\b\d{1,2}\s*(?:and|or|aur)\b", " ", text, flags=re.I)
    text = re.sub(
        r"\b(?:"
        + RELATION
        + r"|my|our|for|a|an|mera|mere|meri|ko|liye|ka|ki|ke(?!\s+andar)|umr|umar|needs?|wants?|who|now|he|she|his|her|they|their|are|in|and)\b",
        " ",
        text,
        flags=re.I,
    )
    return " ".join(text.split())
