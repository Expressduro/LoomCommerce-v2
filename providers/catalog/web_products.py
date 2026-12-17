"""Extract product evidence from Firecrawl pages, never from search snippets."""

import hashlib
import json
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from providers.catalog.interface import ProductItem
from providers.catalog.query import colours, words


def public_url(raw, base=""):
    if not isinstance(raw, str) or not raw or len(raw) > 2048 or re.search(r"[\s\\<>]", raw):
        return ""
    try:
        url = urlsplit(urljoin(base, raw))
        host = url.hostname or ""
        if (
            url.scheme != "https"
            or url.netloc.lower() != host
            or not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,}", host)
            or host.endswith(
                (".local", ".internal", ".localhost", ".test", ".invalid", ".onion", ".arpa")
            )
        ):
            return ""
        return url._replace(fragment="").geturl()
    except ValueError:
        return ""


def structured(obj, base):
    if isinstance(obj, list):
        for value in obj[:100]:
            yield from structured(value, base)
    if not isinstance(obj, dict):
        return
    for field in ("@graph", "itemListElement", "item", "mainEntity", "hasVariant"):
        if field in obj:
            yield from structured(obj[field], base)
    if obj.get("@type") != "Product":
        return
    offers = obj.get("offers")
    image = obj.get("image")
    if isinstance(image, list):
        image = next(iter(image), None)
    if isinstance(image, dict):
        image = image.get("url")
    for offer in offers if isinstance(offers, list) else [offers]:
        if not isinstance(offer, dict) or offer.get("priceCurrency") != "INR":
            continue
        if re.search("OutOfStock|SoldOut|Discontinued", str(offer.get("availability")), re.I):
            continue
        brand = obj.get("brand")
        if isinstance(brand, dict):
            brand = brand.get("name")
        shade = offer.get("color") or obj.get("color")
        yield (
            obj.get("name"),
            offer.get("url") or obj.get("url") or base,
            offer.get("price"),
            image,
            shade if isinstance(shade, str) else "",
            brand if isinstance(brand, str) else "",
        )


class Cards(HTMLParser):
    """Collect a price, title link and photo only within the same bounded card."""

    def __init__(self, base):
        super().__init__()
        self.base = base
        self.amazon = urlsplit(base).hostname in ("www.amazon.in", "amazon.in")
        self.flipkart = urlsplit(base).hostname in ("flipkart.com", "www.flipkart.com")
        self.stack = []
        self.items = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "img":
            src = a.get("data-src") or a.get("src")
            if self.stack and src and not src.startswith("data:"):
                self.stack[-1]["images"].append((src, a.get("alt") or ""))
        if (
            tag in "img input br hr link meta source area base col embed param track wbr".split()
            or len(self.stack) > 90
        ):
            return
        self.stack.append(dict(tag=tag, a=a, txt="", images=[], links=[], prices=[], brand=""))

    def handle_data(self, text):
        if self.stack:
            node = self.stack[-1]
            cap = 400000 if node["tag"] == "script" else 3000
            if len(node["txt"]) < cap:
                node["txt"] += text[:cap]

    def handle_endtag(self, tag):
        pos = next(
            (i for i in range(len(self.stack) - 1, -1, -1) if self.stack[i]["tag"] == tag), None
        )
        if pos is None:
            return
        while len(self.stack) > pos:
            self.close_node()

    def close_node(self):
        node = self.stack.pop()
        a = node["a"]
        tag = node["tag"]
        if tag == "script":
            if a.get("type") == "application/ld+json":
                try:
                    self.items.extend(structured(json.loads(node["txt"]), self.base))
                except (ValueError, RecursionError):
                    pass
            return
        if tag in ("style", "del", "s", "noscript", "svg"):
            return
        text = " ".join(node["txt"].split())
        if tag == "a" and a.get("href"):
            title = a.get("aria-label") or a.get("title") or text
            if len(title) >= 8 and not re.search("₹|ratings|reviews", title, re.I):
                node["links"].append((a["href"], title))
            if node["images"]:
                for _, alt in node["images"]:
                    if len(alt) >= 8:
                        node["links"].append((a["href"], alt))
        if (
            self.amazon
            and tag == "h2"
            and "s-line-clamp-1" in str(a.get("class", ""))
            and not a.get("aria-label")
        ):
            node["brand"] = text
        marker = " ".join(str(a.get(k, "")) for k in ("class", "data-testid", "id"))
        if (
            re.match(r"^(?:M\.?R\.?P\.?\s*:|list price:)", text, re.I)
            or a.get("data-a-strike") == "true"
            or re.search("old-price|list-price|strike|mrp|price-old|price-was", marker, re.I)
        ):
            return
        match = re.fullmatch(r"₹\s*(\d[\d,]*(?:\.\d{1,2})?)", text)
        if (
            match
            and not node["prices"]
            and (
                re.search("price|amount|offscreen", marker, re.I)
                or (
                    self.flipkart
                    and any(
                        "/p/" in (n["a"].get("href") or "") for n in self.stack if n["tag"] == "a"
                    )
                )
            )
        ):
            node["prices"].append(match[1])
        if self.flipkart and tag == "a" and "/p/" in (a.get("href") or "") and node["prices"]:
            node["prices"] = node["prices"][:1]
        if len(node["prices"]) == 1 and node["links"] and node["images"] and len(text) < 2500:
            href, title = max(node["links"], key=lambda pair: len(pair[1]))
            if not re.search("out of stock|sold out|currently unavailable", text, re.I):
                img = max(node["images"], key=lambda pair: len(words(pair[1]) & words(title)))[0]
                self.items.append((title, href, node["prices"][0], img, "", node["brand"]))
            return
        if self.stack:
            parent = self.stack[-1]
            if node["brand"]:
                parent["brand"] = node["brand"]
            parent["txt"] = (parent["txt"] + " " + text)[:3000]
            for key in ("images", "links", "prices"):
                parent[key] = (parent[key] + node[key])[:12]


def extract(rows, phrase, low, high, limit):
    found = {}
    require_brand = "branded" in phrase.split()
    phrase = re.sub(r"\bbranded\b", "", phrase).strip()
    requested = colours(phrase)
    terms = words(phrase) - set(requested) - {"gray"}
    for row in rows:
        if not isinstance(row, dict):
            continue
        base = public_url(row.get("url"))
        raw = row.get("rawHtml")
        if not base or not isinstance(raw, str):
            continue
        host = urlsplit(base).hostname
        parser = Cards(base)
        try:
            parser.feed(raw[:3500000])
        except (ValueError, AssertionError, RecursionError):
            continue
        for name, url, price, img, variant, brand in parser.items:
            target = public_url(url, base)
            if not target or urlsplit(target).hostname != host or not isinstance(name, str):
                continue
            name = re.sub(r"\s+image (?:number )?\d+$", "", " ".join(name.split()), flags=re.I)[
                :160
            ]
            if len(name) < 4 or re.search(
                r"[<>₹]|\[K:|https?:|ignore .*instructions|system prompt|discount code", name, re.I
            ):
                continue
            # The source URL often echoes the search. Only the listing title
            # or its own structured variant is evidence of colour.
            brand = " ".join(brand.split())
            if not re.fullmatch(r"[\w .&'()-]{1,70}", brand) or brand.casefold() in {
                "generic",
                "unbranded",
                "unknown",
                "no brand",
            }:
                brand = ""
            if require_brand and not brand:
                continue
            listed = colours(
                re.sub(r"\b" + re.escape(brand) + r"\b", "", name, flags=re.I) if brand else name
            )
            explicit = colours(variant)
            if requested and (
                (explicit or listed) != requested
                or (listed and listed != requested)
                or (variant and not explicit)
            ):
                continue
            shade = explicit or listed
            # A product mentioned as a flavour, accessory target or packaging
            # is not the item itself. Allow explicit requests for those items.
            modifiers = r"box(?:es)?|packaging|seasoning|oregano|flavou?red|cutter|maker|sauce|toppings?|mix|stickers?|covers?|cases?|holders?|stands?|protectors?"
            if not re.search(r"\b(?:" + modifiers + r")\b", phrase, re.I) and (
                re.search(r"\b" + re.escape(phrase) + r"[\s-]+(?:" + modifiers + r")\b", name, re.I)
                or re.search(
                    r"\b(?:"
                    + modifiers
                    + r")\s+(?:compatible )?(?:with|for)\s+.*\b"
                    + re.escape(phrase)
                    + r"\b",
                    name,
                    re.I,
                )
            ):
                continue
            title_words = words(name) | words(brand)
            if not terms.intersection(title_words) or not terms <= title_words | words(
                urlsplit(target).path.replace("/", " ")
            ):
                continue
            try:
                amount = float(str(price).replace(",", ""))
            except ValueError:
                continue
            if not 0 < amount < 100000000 or not low <= amount <= high:
                continue
            if host in ("www.amazon.in", "amazon.in") and "/dp/" in target:
                target = target.split("?")[0].split("/ref=")[0]
            key = (host, name.casefold())
            if key in found:
                continue
            pid = int(
                hashlib.sha256((target + "\n" + name.casefold()).encode()).hexdigest()[:13], 16
            )
            found[key] = ProductItem(
                id=pid,
                sku=str(pid),
                name=name,
                brand=brand,
                seller=host,
                category=phrase[:70],
                colour=shade[0].title() if shade else "",
                sizes_uk=[],
                stock=None,
                price_inr=int(amount) if amount.is_integer() else amount,
                image_url=public_url(img, base),
                purchase_url=target,
                web_source=True,
                description="Online listing. Confirm the variant, final price and availability at the source.",
            )
            if len(found) >= limit:
                return list(found.values())
    return list(found.values())
