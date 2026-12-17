"""Direct web search and product-page fetch fallback (zero-credit fallback when Firecrawl fails or returns empty)."""

from __future__ import annotations

import asyncio
import re
import time
from urllib.parse import parse_qs, quote_plus, unquote, urlsplit

import httpx

from core.shop_trace import event
from providers.catalog.interface import ProductItem
from providers.catalog.marketplaces import balanced, targets
from providers.catalog.web_products import extract, public_url

_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-IN,en;q=0.9",
}


def _extract_ddg_urls(html_text: str, limit: int = 5) -> list[str]:
    """Extract clean HTTPS result URLs from DuckDuckGo HTML search results."""
    urls: list[str] = []
    seen: set[str] = set()
    for href in re.findall(r'href=["\']([^"\']+)["\']', html_text, re.I):
        candidate = href
        if "duckduckgo.com/l/?" in href or href.startswith("/l/?"):
            qs = parse_qs(urlsplit(href).query)
            uddg = qs.get("uddg")
            if uddg:
                candidate = unquote(uddg[0])
        clean = public_url(candidate)
        if not clean:
            continue
        host = (urlsplit(clean).hostname or "").lower()
        if any(
            skip in host
            for skip in (
                "duckduckgo.com",
                "youtube.com",
                "facebook.com",
                "instagram.com",
                "twitter.com",
                "x.com",
                "reddit.com",
                "quora.com",
                "wikipedia.org",
            )
        ):
            continue
        if clean not in seen:
            seen.add(clean)
            urls.append(clean)
            if len(urls) >= limit:
                break
    return urls


async def _fetch_html(client: httpx.AsyncClient, url: str) -> tuple[str, str] | None:
    try:
        resp = await client.get(url, headers=_BROWSER_HEADERS, follow_redirects=True)
        if resp.status_code != 200 or not resp.text:
            return None
        actual = public_url(str(resp.url)) or url
        if re.search(
            r"robot check|enter the characters you see below|captcha|access denied",
            resp.text[:8000],
            re.I,
        ):
            return None
        return actual, resp.text
    except (httpx.HTTPError, ValueError):
        return None


async def search_direct_web(
    *,
    phrase: str,
    low: int = 0,
    high: int = 100000000,
    size: str = "",
    limit: int = 5,
    timeout_sec: float = 7.0,
) -> list[ProductItem]:
    """Directly search public store/web pages and extract verified INR listings without Firecrawl."""
    subject = re.sub(r"\b(?:premium|branded)\b", "", phrase).strip() or phrase
    query = " ".join(filter(None, [subject, f"size {size}" if size else ""]))
    started = time.monotonic()

    def elapsed() -> int:
        return round((time.monotonic() - started) * 1000)

    store_urls = targets(query, low, high)
    ddg_query = f"{query} price INR buy India"
    if high < 100000000:
        ddg_query += f" under {high + 1}"
    ddg_url = f"https://html.duckduckgo.com/html/?q={quote_plus(ddg_query)}"

    pool: list[ProductItem] = []
    async with httpx.AsyncClient(timeout=min(5.0, timeout_sec), http2=False) as client:

        async def _store_task(host: str, url: str) -> list[ProductItem]:
            fetched = await _fetch_html(client, url)
            if not fetched:
                event("source", source=f"direct:{host}", status="unavailable", ms=elapsed())
                return []
            actual, raw_html = fetched
            items = await asyncio.to_thread(
                extract, [{"url": actual, "rawHtml": raw_html}], phrase, low, high, 30
            )
            if size:
                items = [
                    p for p in items if re.search(r"\b" + re.escape(size) + r"\b", p.name, re.I)
                ]
            event(
                "source",
                source=f"direct:{host}",
                status="ok" if items else "no_verified_match",
                count=len(items),
                ms=elapsed(),
            )
            return items

        async def _ddg_task() -> list[ProductItem]:
            fetched = await _fetch_html(client, ddg_url)
            if not fetched:
                event("source", source="direct:ddg", status="unavailable", ms=elapsed())
                return []
            _, html_body = fetched
            urls = _extract_ddg_urls(html_body, limit=4)
            if not urls:
                event(
                    "source", source="direct:ddg", status="no_verified_match", count=0, ms=elapsed()
                )
                return []
            pages = await asyncio.gather(*[_fetch_html(client, u) for u in urls])
            rows = [{"url": u, "rawHtml": body} for pair in pages if pair for u, body in [pair]]
            if not rows:
                event("source", source="direct:ddg", status="unavailable", ms=elapsed())
                return []
            items = await asyncio.to_thread(extract, rows, phrase, low, high, 25)
            if size:
                items = [
                    p for p in items if re.search(r"\b" + re.escape(size) + r"\b", p.name, re.I)
                ]
            event(
                "source",
                source="direct:ddg",
                status="ok" if items else "no_verified_match",
                count=len(items),
                ms=elapsed(),
            )
            return items

        tasks = [
            asyncio.create_task(_store_task("amazon.in", store_urls["amazon.in"])),
            asyncio.create_task(_store_task("flipkart.com", store_urls["flipkart.com"])),
            asyncio.create_task(_ddg_task()),
        ]
        pending = set(tasks)
        deadline = started + timeout_sec
        try:
            while pending:
                done, pending = await asyncio.wait(
                    pending,
                    timeout=max(0.0, deadline - time.monotonic()),
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if not done:
                    break
                for t in done:
                    try:
                        pool.extend(t.result())
                    except Exception:
                        continue
                if len(pool) >= limit:
                    deadline = min(deadline, time.monotonic() + 0.25)
        finally:
            for t in pending:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    dedup: dict[int, ProductItem] = {}
    for item in pool:
        dedup.setdefault(item.id, item)
    return balanced(list(dedup.values()))[: max(limit, 10)]


async def fetch_direct_details(item: ProductItem) -> str:
    """Fallback direct fetch for product details when Firecrawl cannot scrape the page."""
    from providers.catalog.firecrawl_adapter import product_facts

    if not item.purchase_url:
        return ""
    async with httpx.AsyncClient(timeout=5.0) as client:
        fetched = await _fetch_html(client, item.purchase_url)
        if not fetched:
            return ""
        _, raw_html = fetched
        return product_facts(raw_html, item.name)
