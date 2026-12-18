"""A scoped, reviewed return window can explain timing but cannot authorize a refund."""

import re

WINDOW = re.compile(
    r"Returns (?:are accepted|are allowed) within ([1-9]\d{0,2}) (?:calendar )?days of delivery\b",
    re.I,
)
TOPIC = re.compile(r"\b(?:returns?|returning|returned|wapas|refunds?)\b", re.I)
ELAPSED = re.compile(
    r"\b(?:delivered|received|got it|arrived)\s+(\d{1,4})\s+(?:calendar )?days? ago\b|\b(\d{1,4})\s+days?\s+(?:since|after|from)\s+(?:its |the )?delivery\b",
    re.I,
)


# A question such as "Can I return this after 8 days?" is conditional:
# the customer has not explicitly reported a delivery date.
CONDITIONAL_ELAPSED = re.compile(
    r"\b(?:returns?|returned|returning)\b[^.!?]{0,60}?\bafter\s+(\d{1,4})\s+(?:calendar )?days?\b",
    re.I,
)


def reviewed_days(text):
    match = WINDOW.match(text.strip())
    if (
        not match
        or int(match[1]) > 365
        or len(re.findall(r"\b\d+\s+(?:calendar )?days?\b", text, re.I)) != 1
    ):
        return None
    return int(match[1])


def timing_note(question, entries, cited_ids):
    keys = set(cited_ids)
    if len(keys) != 1 or not TOPIC.search(question):
        return ""
    item = next((k for k in entries if k["id"] in keys), None)
    if not item:
        return ""
    scope = item.get("scope") or {}
    limit = scope.get("return_window_days")
    if not (
        scope.get("seller")
        and scope.get("category")
        and type(limit) is int
        and reviewed_days(item["statement"]) == limit
    ):
        return ""
    matches = list(ELAPSED.finditer(question))
    conditional = list(CONDITIONAL_ELAPSED.finditer(question)) if not matches else []
    if (
        len(matches or conditional) != 1
        or len(re.findall(r"\d+", question)) != 1
        or re.search(
            r"\b(?:not|almost|about|over|more|less|business|working|roughly|nearly|around|weeks?|months?)\b|[-−]\d",
            question,
            re.I,
        )
    ):
        return ""
    elapsed = int(matches[0][1] or matches[0][2]) if matches else int(conditional[0][1])
    if elapsed == limit:
        result = "That is the stated day limit. Check the exact cutoff with the seller."
    elif elapsed < limit:
        result = "That is inside the stated time window."
    else:
        result = "That is outside the stated time window."
    intro = (
        f"If you mean {elapsed} days since delivery:"
        if conditional
        else f"You reported {elapsed} days since delivery."
    )
    return f" {intro} {result} Other conditions may apply. Only the seller can confirm eligibility."
