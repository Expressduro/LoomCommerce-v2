"""Shared product query parsing. No department-specific dispatcher."""

import re
from decimal import Decimal
from unicodedata import normalize

from PIL.ImageColor import colormap

# Use the CSS named colour vocabulary, excluding terms commonly used for
# fabrics, foods and product types. Keep store-specific colour names.
COLOURS = (
    set(colormap)
    - {
        "linen",
        "wheat",
        "chocolate",
        "tomato",
        "salmon",
        "snow",
        "honeydew",
        "bisque",
        "peru",
        "plum",
        "azure",
        "orchid",
        "coral",
    }
) | {"cream", "charcoal", "burgundy", "mustard", "lavender", "peach", "mint"}
COLOUR_LABEL = re.compile(r"\b(?:colou?rs?|colurs?|colrs?|clours?)\b", re.I)


def colours(text):
    return list(
        dict.fromkeys(
            w.replace("gray", "grey") for w in re.findall(r"[a-z]+", norm(text)) if w in COLOURS
        )
    )


def without_colours(text):
    return " ".join(w for w in text.split() if w not in COLOURS)


def constrained(subject, low, high, size):
    if size:
        subject += f" size {size}"
    if low is not None:
        subject += f" at least {low}"
    if high is not None:
        subject += f" up to {high}"
    return subject


FILLER = set(
    """a an the but please show get find suggest recommend buy want need can could would will you me i give us for to some looking look shop shopping search have list any do fetch like in of with is are available what where which how much price cost budget rupees rs inr below under less than at most maximum max minimum min more above over between and up upto within around from only on stock new also best top cheap cheapest affordable good great nice latest my your products product item items options option other ones more cheapest first low high priced lowest highest cheaper expensive by sort sorted indian india size uk pair pairs there kindly about something need mujhe muje ek lena hai kharidna khareedna batao bhejo dikhao chahiye chahie mein ka ke ki andar wala take off instead range priced than show recommend brand brands company make model type style kind""".split()
)
AMOUNT = r"(?:₹|rs\.?|inr)?\s*(\d[\d,]*(?:\.\d+)?)\s*(k\b)?"
RANGE = re.compile(r"\b(?:between|from)\s*" + AMOUNT + r"\s*(?:and|to|-)\s*" + AMOUNT)
BOUND = re.compile(
    r"\b(under|below|less than|over|above|more than|maximum|minimum|max|min|within|upto|up to|at most|budget(?: of)?|at least)\s*"
    + AMOUNT
)
SIZE = re.compile(r"\b(?:size|uk)\s*[:\-]?\s*(\d{1,2}|[2-6]?x{0,4}[sml]|small|medium|large)\b")


def norm(text):
    return (
        re.sub("[‐‑‒–—]", "-", normalize("NFKC", text))
        .casefold()
        .replace("’s", "")
        .replace("'s", "")
        .replace("two thousand", "2000")
        .replace("three thousand", "3000")
    )


def money(s, k):
    return int(Decimal(s.replace(",", "")) * (1000 if k else 1))


def parse(query):
    text = norm(query)
    if colours(text):
        text = COLOUR_LABEL.sub(" ", text)
    text = re.sub(
        r"^(?:(?:hi|hey|please|pls|plz)[, ]+)*(?:(?:can|could|would|will) (?:you|u) )?(?:please )?(?:(?:help|guide|assist) (?:me|us) (?:to )?)?",
        "",
        text.strip(),
    )
    text = re.sub(r"(\d[\d,]*(?:\.\d+)?\s*k?)\s+ke\s+neeche\b", r"under \1", text)
    text = re.sub(r"(\d[\d,]*(?:\.\d+)?\s*k?)\s+(?:ke\s+andar|tak|mein|me)\b", r"up to \1", text)
    text = re.sub(r"\b(?:give me the purchase link for|current price of|uh yeah)\b", " ", text)
    low = high = None
    for a, k, b, j in RANGE.findall(text):
        low, high = money(a, k), money(b, j)
    text = RANGE.sub(" ", text)
    for op, n, k in BOUND.findall(text):
        amount = money(n, k)
        if op in {"over", "above", "more than", "minimum", "min", "at least"}:
            low = amount + int(op in {"over", "above", "more than"})
        else:
            high = amount - int(op in {"under", "below", "less than"})
    text = BOUND.sub(" ", text)
    sz = SIZE.search(text)
    size = sz[1] if sz else ""
    size = {"small": "s", "medium": "m", "large": "l"}.get(size, size)
    phrase = " ".join(
        w for w in re.findall(r"[^\W_]+(?:-[^\W_]+)*", SIZE.sub(" ", text)) if w not in FILLER
    )
    return phrase, low, high, size


def words(text):
    text = re.sub(r"\b([a-z])[- ](?=[a-z]{2})", r"\1", norm(text))
    return {
        w[:-3] + "y"
        if w.endswith("ies") and len(w) > 4
        else w[:-1]
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss")
        else w
        for w in re.findall(r"[^\W_]+", text)
    }


def advice(text):
    return bool(
        re.search(
            r"\b(how (?:do|can|should|to)|is .+ (?:good|worth|suitable|better)|what .+ (?:look for|choose|buy|consider)|guide to|tips on|what (?:is|are|does|should|to)|why |compare |better than|should i |what matters|what makes|when should|which .+ (?:better|choose|buy)|differences? between|which (?:is|should)|worth it|buying guide|tips for|explain|pros and cons|vs\.? |versus |better for|help me (?:choose|decide))",
            norm(text),
        )
    ) and not re.search(
        r"\b(?:show|find|search|list|under|below|in stock|price|cost|available)\b", norm(text)
    )
