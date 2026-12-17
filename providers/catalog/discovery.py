"""Bounded seller discovery. Search snippets never become product facts."""

import asyncio
import re
from urllib.parse import urlsplit

import httpx

from providers.catalog.web_products import extract, public_url


async def discover(client, headers, keywords, phrase, low, high, size, seen, limit, progress):
    from providers.catalog.firecrawl_adapter import SearchError, unseen

    premium = "premium" in phrase.split()
    subject = re.sub(r"\bpremium\b", "", phrase).strip() if premium else phrase
    if not subject:
        return []

    def emit(message, items=None):
        if progress:
            progress({"type": "progress", "message": message})
            if items:
                progress({"type": "products", "products": [p.model_dump() for p in items]})

    async def post(path, payload):
        response = await client.post(
            "https://api.firecrawl.dev/v2/" + path, headers=headers, json=payload
        )
        errors = {
            401: "Firecrawl rejected the API credentials.",
            403: "Firecrawl rejected the API credentials.",
            402: "Firecrawl search credits have run out.",
            429: "Firecrawl rate limit reached. Please wait before retrying.",
        }
        if response.status_code in errors:
            raise SearchError(errors[response.status_code])
        response.raise_for_status()
        return response.json()["data"]

    async def page(row):
        url = public_url(row.get("url"))
        if not url:
            return None
        try:
            if not row.get("rawHtml"):
                data = await post(
                    "scrape",
                    {"url": url, "formats": ["rawHtml"], "maxAge": 900000, "timeout": 6500},
                )
                if not isinstance(data, dict):
                    return None
                actual = public_url((data.get("metadata") or {}).get("url") or url)
                if not actual or urlsplit(actual).hostname != urlsplit(url).hostname:
                    return None
                row = {"url": actual, "rawHtml": data.get("rawHtml")}
            if not isinstance(row.get("rawHtml"), str) or not row["rawHtml"]:
                return None
            items = await asyncio.to_thread(extract, [row], subject, low, high, 40)
            if size:
                items = [
                    p for p in items if re.search(r"\b" + re.escape(size) + r"\b", p.name, re.I)
                ]
            if premium:
                items.sort(
                    key=lambda p: ("premium" in p.name.casefold(), p.price_inr), reverse=True
                )
            return items
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            return None

    # Request page evidence together to avoid bursts of concurrent scrape requests.
    inline = len(subject.split()) >= 2
    if inline and not size and not low and high == 100000000 and " inurl:" not in keywords:
        keywords = f'"{subject}" online buy India'
    pool = []
    visited = set()
    read = 0
    # Never fan out again when an inline page fails.
    for attempt in range(2):
        if attempt:
            if pool or (inline and visited) or len(visited) >= 6 or not premium:
                break
            emit("Checking other listings for the same item and budget…")
            keywords = re.sub(r"\bpremium\s*", "", keywords) + " inurl:products"
        payload = {"query": keywords, "country": "IN", "limit": 6, "timeout": 5000}
        if inline:
            payload.update(
                limit=4,
                timeout=10500,
                scrapeOptions={"formats": ["rawHtml"], "maxAge": 900000, "timeout": 7000},
            )
            emit("Searching seller pages for prices and product details…")
        data = await post("search", payload)
        rows = data["web"]
        if not isinstance(rows, list):
            raise SearchError("Firecrawl returned unreadable search results.")
        picked = []
        for row in rows:
            url = public_url(row.get("url")) if isinstance(row, dict) else ""
            if url and url not in visited:
                visited.add(url)
                if inline:
                    if not row.get("rawHtml"):
                        continue
                    actual = public_url((row.get("metadata") or {}).get("url") or url)
                    if not actual or urlsplit(actual).hostname != urlsplit(url).hostname:
                        continue
                picked.append(row)
                if len(picked) == (4 if inline else 3 if premium else 6) or len(visited) >= 6:
                    break
        for offset in range(0, len(picked), 4 if inline else 3):
            batch = picked[offset : offset + (4 if inline else 3)]
            emit(f"Checking {len(batch)} seller pages for matching prices…")
            tasks = [asyncio.create_task(page(row)) for row in batch]
            try:
                for done in asyncio.as_completed(tasks):
                    try:
                        items = await done
                    except SearchError:
                        if pool:
                            return pool
                        raise
                    if items is None:
                        continue
                    read += 1
                    pool = unseen(pool + items, [])
                    shown = unseen(pool, seen or [])[:limit]
                    emit(
                        f"Checked {read} pages · {len(shown)} matching listings",
                        shown if items else None,
                    )
                    if len(shown) >= limit:
                        return pool
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            if unseen(pool, seen or []):
                break
    if visited and not read:
        raise SearchError("Firecrawl could not read the seller pages. Please try again.")
    return pool
