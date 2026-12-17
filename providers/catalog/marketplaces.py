"""Read-only seller search via the existing web provider. No local inventory."""

import asyncio
import re
import time
from urllib.parse import quote_plus, urlsplit

import httpx

from core.shop_trace import event
from providers.catalog.web_products import extract, public_url


def targets(subject, low=0, high=100000000):
    query = quote_plus(subject)
    bounds = (f"&low-price={low}" if low else "") + (
        f"&high-price={high}" if high < 100000000 else ""
    )
    price_filter = f"&p%5B%5D=facets.price_range.from%3D{low}" if low else ""
    return {
        "amazon.in": "https://www.amazon.in/s?k=" + query + bounds,
        "flipkart.com": "https://www.flipkart.com/search?q=" + query + price_filter,
        "myntra.com": "https://www.myntra.com/" + quote_plus(subject.replace(" ", "-")),
    }


def balanced(items):
    groups = {}
    for item in items:
        groups.setdefault(item.seller, []).append(item)
    return [
        row[i]
        for i in range(max(map(len, groups.values()), default=0))
        for row in groups.values()
        if i < len(row)
    ]


async def across_stores(client, headers, keywords, phrase, low, high, size, seen, limit, progress):
    from providers.catalog.discovery import discover
    from providers.catalog.firecrawl_adapter import SearchError, unseen

    subject = re.sub(r"\bpremium\b", "", phrase).strip() or phrase
    subject = re.sub(r"\b(full|half) (?=shirts?\b)", r"\1 sleeve ", subject)
    product = re.sub(r"\bbranded\b", "", subject).strip()
    query = " ".join(filter(None, [product, "size " + size if size else ""]))
    started = time.monotonic()

    def elapsed():
        return round((time.monotonic() - started) * 1000)

    async def seller(host, url):
        r = await client.post(
            "https://api.firecrawl.dev/v2/scrape",
            headers=headers,
            json=dict(
                url=url,
                formats=["rawHtml"],
                maxAge=900000,
                timeout=7500,
                location={"country": "IN"},
            ),
        )
        r.raise_for_status()
        row = r.json().get("data") or {}
        meta = row.get("metadata") or {}
        actual = public_url(meta.get("url") or url)
        if not actual or urlsplit(actual).hostname not in (host, "www." + host):
            raise ValueError("redirect")
        if re.search(
            "maintenance|access denied|captcha|robot check", str(meta.get("title", "")), re.I
        ) or not row.get("rawHtml"):
            event("source", source=host, status="unavailable", ms=elapsed())
            return None
        items = await asyncio.to_thread(
            extract, [{"url": actual, "rawHtml": row["rawHtml"]}], subject, low, high, 40
        )
        if size:
            items = [p for p in items if re.search(r"\b" + re.escape(size) + r"\b", p.name, re.I)]
        return items

    async def fetch(host, work):
        try:
            items = await work
            if items is None:
                return None
            event(
                "source",
                source=host,
                status="ok" if items else "no_verified_match",
                count=len(items),
                ms=elapsed(),
            )
            return items
        except (
            httpx.HTTPError,
            SearchError,
            ValueError,
            TypeError,
            AttributeError,
            KeyError,
        ) as exc:
            status = (
                exc.response.status_code
                if isinstance(exc, httpx.HTTPStatusError)
                else type(exc).__name__
            )
            event("source", source=host, status=status, ms=elapsed())
            return None

    jobs = {}
    pool = []
    read = 0
    if progress:
        progress({"type": "progress", "message": "Checking stores for listings and prices…"})
    for host, url in targets(query, low, high).items():
        jobs[asyncio.create_task(fetch(host, seller(host, url)))] = host
    jobs[
        asyncio.create_task(
            fetch(
                "web",
                discover(client, headers, keywords, phrase, low, high, size, seen, limit, None),
            )
        )
    ] = "web"
    pending = set(jobs)
    deadline = started + 10
    try:
        while pending:
            done, pending = await asyncio.wait(
                pending,
                timeout=max(0, deadline - time.monotonic()),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if not done:
                break
            if progress:
                progress(
                    {
                        "type": "progress",
                        "message": f"Checked {len(jobs) - len(pending)} of {len(jobs)} sources. Checking prices and variants...",
                    }
                )
            for task in done:
                items = task.result()
                if items is None:
                    continue
                read += 1
                if "premium" in phrase.split():
                    items.sort(
                        key=lambda p: ("premium" in p.name.casefold(), p.price_inr), reverse=True
                    )
                pool = unseen(pool + items, [])
            shown = balanced(unseen(pool, seen or []))[:limit]
            if shown and progress:
                progress({"type": "products", "products": [p.model_dump() for p in shown]})
            if len(shown) >= limit:
                deadline = min(deadline, time.monotonic() + 0.25)
                if len({p.seller for p in shown}) >= 2:
                    break
    finally:
        for task in pending:
            event("source", source=jobs[task], status="deadline_or_sufficient", ms=elapsed())
            task.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
    if not read:
        raise SearchError("Store lookup failed")
    return balanced(pool)
