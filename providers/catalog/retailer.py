"""INR seller feeds and on-demand storefront lookups, with no category routing."""

import asyncio
import hashlib
import html
import json
import re
import tempfile
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from core.config import DEFAULT_DATA_DIR, get_settings
from core.guardrails import redact_pii
from providers.catalog.interface import ProductItem, ProductProvider
from providers.catalog.mock_catalog import MockCatalogProvider
from providers.catalog.query import parse, words


class CatalogUnavailable(RuntimeError):
    pass


def clean(s):
    return " ".join(re.sub(r"<[^>]+>", " ", html.unescape(str(s or ""))).split())


def parse_product(product, apparel=False, *, store=None, ajax=False):
    # Preserve the old fixture API. Runtime callers always pass a store record.
    if store is None:
        store = get_settings().catalog_stores[int(apparel)]
    handle = product["handle"]
    title = clean(product["title"])[:160]
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", handle) or not title:
        return []
    category = clean(product.get("product_type") or product.get("type") or title)[:80]
    options = {
        o["name"].strip().casefold(): "option" + str(o["position"])
        for o in product.get("options", [])
        if isinstance(o, dict)
    }
    colour_key = options.get("color", options.get("colour"))
    size_key = next((key for label, key in options.items() if "size" in label), None)
    rows = []
    for v in product["variants"]:
        if v.get("available") is not True:
            continue
        try:
            price = Decimal(str(v["price"])) / (100 if ajax else 1)
            vid = int(v["id"])
            if not price.is_finite() or not 0 < price < 100000000 or not 0 < vid < 2**53:
                continue
        except (ValueError, KeyError, TypeError, InvalidOperation):
            continue
        color = clean(v.get(colour_key))
        size = clean(v.get(size_key))
        image = (v.get("featured_image") or {}).get("src")
        if not image and len({a.get(colour_key) for a in product["variants"]}) == 1:
            first = next(iter(product.get("images") or []), None)
            image = first.get("src") if isinstance(first, dict) else first
        if not isinstance(image, str):
            continue
        if image.startswith("//"):
            image = "https:" + image
        parsed = urlsplit(image)
        if parsed.scheme != "https" or parsed.hostname not in {"cdn.shopify.com", store["host"]}:
            continue
        detail = " · ".join(
            clean(v.get(k))
            for label, k in options.items()
            if k not in {size_key, colour_key} and v.get(k) and v[k] != "Default Title"
        )
        rows.append(
            ProductItem(
                id=vid,
                sku=str(v.get("sku") or vid),
                name=title,
                brand=clean(product.get("vendor") or store["name"])[:80],
                seller=store["name"],
                category=category,
                colour=color,
                sizes_uk=[int(size)] if size.isdecimal() else [],
                apparel_sizes=[size] if size and not size.isdecimal() else [],
                price_inr=int(price) if price == int(price) else float(price),
                stock=None,
                image_url=image,
                purchase_url=f"https://{store['host']}/products/{handle}?variant={vid}",
                variant=detail[:100],
                description=clean(product.get("body_html") or product.get("description"))[:240],
            )
        )
    return rows


class RetailerCatalog(ProductProvider):
    name = "storefronts"

    def __init__(self, cache_dir=None):
        self.cache_dir = cache_dir or DEFAULT_DATA_DIR / "seller-feeds"
        self.snapshots = {}
        self.degraded = False
        self.rows = {}
        self.index = {}
        self.expiry = 0
        self.lock = asyncio.Lock()
        self.discovery_lock = asyncio.Lock()
        self.lookups = {}
        self.extra = {}
        self.retry_at = 0

    def _add(self, store, product, ajax=False, cached=False):
        try:
            items = parse_product(product, store=store, ajax=ajax)
            # Tags include marketing terms and compatible items, not necessarily what is sold.
            meta = words(store.get("keywords", ""))
            for item in items:
                other = self.rows.get(item.id)
                if other and other.seller != item.seller:
                    continue
                item.cached = cached
                self.rows[item.id] = item
                self.index[item.id] = self._tokens(item, meta)
                if ajax:
                    self.extra[item.id] = (store, product["handle"])
        except (ValueError, KeyError, TypeError, AttributeError, InvalidOperation):
            return

    @staticmethod
    def _tokens(p, meta):
        name = words(p.name)
        direct = name | words(" ".join([p.category, p.brand, p.seller, p.variant, p.colour, p.sku]))
        # A compatibility modifier does not identify the item being sold.
        modifiers = set()
        for m in re.finditer(
            r"\b(\w+)(?: \d+(?:\.\d+)?(?: inch)?)? (?:sleeve|backpack|bag|holder|stand|case|cover|protector|mount|adapter|charger|strap|pouch|cable)s?\b",
            p.name + " | " + p.category,
            re.I,
        ):
            modifiers |= words(m[1])
        if re.search(r"\b(?:holder|accessories|accessory|mount|case|sleeve)s?\b", p.category, re.I):
            modifiers |= words(p.name.split(" for ")[-1]) if " for " in p.name else set()
        return name, direct, direct | meta, modifiers

    async def _feed(self, client, store, path):
        url = "https://" + store["host"] + path
        file = self.cache_dir / (hashlib.sha256(url.encode()).hexdigest() + ".json")
        now = time.time()
        previous = self.snapshots.get(url)
        if previous is None:
            try:
                stamp = file.stat().st_mtime
                products = json.loads(file.read_bytes())["products"]
                if isinstance(products, list) and 0 <= now - stamp < 86400:
                    previous = (stamp, products)
            except (OSError, ValueError, KeyError, TypeError):
                pass
        if previous and 0 <= now - previous[0] < 900:
            return previous[1], False, 0
        delay = 180
        try:
            r = await client.get(url)
            if r.status_code == 429:
                retry = r.headers.get("retry-after", "")
                delay = max(300, int(retry) if retry.isdigit() else 0)
            r.raise_for_status()
            products = r.json()["products"]
            if not isinstance(products, list) or (
                products and not any(isinstance(p, dict) and "variants" in p for p in products)
            ):
                raise ValueError("Malformed feed")
            self.snapshots[url] = (now, products)
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=self.cache_dir, delete=False) as tmp:
                    tmp.write(r.content)
                Path(tmp.name).replace(file)
            except OSError:
                pass
            return products, False, 0
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            if previous and 0 <= now - previous[0] < 86400:
                return previous[1], True, delay
            # Public seller snapshots are reference-only, never live availability.
            collection = re.fullmatch(r"/collections/([a-zA-Z0-9_-]+)/products.json\?.*", path)
            primary = path == store.get("feeds", [path])[0]
            suffix = "." + collection[1] if collection and not primary else ""
            reference = self.cache_dir / (store["host"] + suffix + ".reference.json")
            if not file.exists() and (primary or collection):
                try:
                    saved = json.loads(reference.read_bytes())
                    if (
                        0 <= now - saved["retrieved"] < 86400
                        and urlsplit(saved["source"]).hostname == store["host"]
                        and isinstance(saved["products"], list)
                    ):
                        return saved["products"], True, delay
                except (ValueError, KeyError, TypeError, OSError):
                    pass
            return [], True, delay

    async def refresh(self):
        if time.monotonic() < self.expiry:
            return
        async with self.lock:
            if time.monotonic() < self.expiry:
                return
            if time.monotonic() < self.retry_at:
                raise CatalogUnavailable("Retry shortly")
            feeds = [
                (s, path)
                for s in get_settings().catalog_stores
                for path in s.get("feeds", ["/products.json?limit=90"])
            ]
            async with httpx.AsyncClient(
                timeout=6, limits=httpx.Limits(max_connections=3)
            ) as client:
                replies = await asyncio.gather(
                    *(self._feed(client, s, path) for s, path in feeds),
                    return_exceptions=True,
                )
            self.rows = {}
            self.index = {}
            self.lookups = {}
            delay = 0
            for (store, _), reply in zip(feeds, replies, strict=True):
                if isinstance(reply, BaseException):
                    delay = max(delay, 180)
                    continue
                products, cached, retry = reply
                delay = max(delay, retry)
                for product in products:
                    self._add(store, product, cached=cached)
            self.degraded = delay > 0
            if not self.rows:
                self.retry_at = time.monotonic() + max(180, delay)
                raise CatalogUnavailable("Seller feeds unavailable")
            self.expiry = time.monotonic() + (delay or 900)

    async def _detail(self, client, store, handle):
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,200}", handle):
            return
        r = await client.get(f"https://{store['host']}/products/{handle}.js")
        if r.is_success:
            product = r.json()
            if product.get("handle") == handle:
                self._add(store, product, True)

    async def _discover(self, phrase):
        # Only bounded, normalized product terms can leave the app. Never forward a conversation.
        async with self.discovery_lock:
            if phrase in self.lookups or len(self.lookups) >= 20:
                return
            self.lookups[phrase] = True
            async with httpx.AsyncClient(
                timeout=4, limits=httpx.Limits(max_connections=12)
            ) as client:

                async def lookup(store):
                    r = await client.get(
                        "https://" + store["host"] + "/search/suggest.json",
                        params={"q": phrase, "resources[type]": "product", "resources[limit]": 3},
                    )
                    suggestions = r.json()["resources"]["results"]["products"]
                    return [
                        (store, p["handle"]) for p in suggestions[:3] if p.get("available") is True
                    ]

                found = await asyncio.gather(
                    *(lookup(s) for s in get_settings().catalog_stores), return_exceptions=True
                )
                tasks = [pair for group in found if isinstance(group, list) for pair in group][:10]
                await asyncio.gather(
                    *(self._detail(client, s, h) for s, h in tasks), return_exceptions=True
                )
                while len(self.extra) > 5000:
                    self.extra.pop(next(iter(self.extra)))

    async def search(self, tenant_id, query, filters):
        phrase, lo, hi, size = parse(query)
        if filters.size_uk:
            size = str(filters.size_uk)
        terms = words(phrase)
        if filters.category:
            terms |= words(filters.category)
        if filters.colour:
            terms |= words(filters.colour)
        if (
            query.strip()
            and not terms
            and not (size or lo is not None or hi is not None or filters.brand or filters.seller)
        ):
            return []
        # Bare plural searches generally request a product type. A singular
        # word embedded inside an unrelated title is weak evidence.
        plural = len(terms) == 1 and phrase.endswith("s") and not phrase.endswith("ss")
        low = max(0, lo or 0, filters.min_price_inr or 0)
        high = min(v for v in [hi, filters.max_price_inr, 100000000] if v is not None)
        await self.refresh()

        # Correct only unambiguous adjacent letter swaps grounded in seller data.
        vocabulary = set().union(*(entry[2] for entry in self.index.values()))
        for term in tuple(terms - vocabulary):
            if not term.isalpha() or not 4 <= len(term) <= 25:
                continue
            candidates = {
                term[:i] + term[i + 1] + term[i] + term[i + 2 :] for i in range(len(term) - 1)
            } & vocabulary
            if len(candidates) == 1:
                terms.remove(term)
                terms.update(candidates)

        def rank():
            groups = {}
            for p in self.rows.values():
                if not low <= p.price_inr <= high:
                    continue
                if filters.seller and filters.seller.casefold() != p.seller.casefold():
                    continue
                if filters.brand and filters.brand.casefold() not in p.brand.casefold():
                    continue
                if size and size not in {str(n).casefold() for n in p.sizes_uk + p.apparel_sizes}:
                    continue
                name, direct, full, modifiers = self.index.get(p.id) or self._tokens(p, set())
                if not terms.issubset(full) or (terms and terms <= modifiers):
                    continue
                if (
                    plural
                    and terms <= name
                    and not terms <= words(p.category)
                    and not re.search(r"\b" + re.escape(phrase) + r"\b", p.name, re.I)
                    and not words(p.name.split()[-1]) >= terms
                    and not terms <= words(p.brand + " " + p.seller)
                ):
                    continue
                if filters.colour and p.colour and not words(filters.colour) <= words(p.colour):
                    continue
                key = (p.purchase_url.split("?")[0], p.colour, p.variant)
                if key not in groups or p.price_inr < groups[key][1].price_inr:
                    groups[key] = (
                        len(terms & name) * 2 + len(terms & direct),
                        p.model_copy(deep=True),
                    )
                elif p.price_inr == groups[key][1].price_inr:
                    q = groups[key][1]
                    q.sizes_uk.extend(x for x in p.sizes_uk if x not in q.sizes_uk)
                    q.apparel_sizes.extend(x for x in p.apparel_sizes if x not in q.apparel_sizes)
            cheapest = bool(re.search(r"\b(cheapest|lowest|low to high)\b", query, re.I))
            ranked = sorted(
                groups.values(), key=lambda x: (x[1].price_inr, -x[0]) if cheapest else (-x[0],)
            )
            if not query and not terms:
                by_seller = {}
                for _, p in ranked:
                    by_seller.setdefault(p.seller, []).append(p)
                return [
                    items[i]
                    for i in range(filters.limit)
                    for items in by_seller.values()
                    if i < len(items)
                ][: filters.limit]
            if not cheapest:
                seen = set()
                distinct = []
                others = []
                for score, item in ranked:
                    key = (item.seller, item.name)
                    (others if key in seen else distinct).append((score, item))
                    seen.add(key)
                ranked = sorted(distinct + others, key=lambda pair: -pair[0])
            return [p for _, p in ranked[: filters.limit]]

        result = rank()
        if (
            not result
            and not self.degraded
            and self.index
            and not re.search(
                r"\b(?:address|password|email|mobile number|phone number|otp|pin|account|card number|contact|name is|live at|my number)\b",
                query,
                re.I,
            )
            and get_settings().catalog_discovery
            and 1 <= len(terms) <= 6
            and len(phrase) <= 64
            and redact_pii(query) == query
            and not re.search(r"[@:/]|\d{7,}", query)
            and re.fullmatch(r"[\w -]+", phrase)
        ):
            # A partial feed can contain the right title but only at a different price.
            try:
                await asyncio.wait_for(self._discover(phrase), timeout=6)
            except TimeoutError:
                pass
            result = rank()
        if (
            not result
            and self.degraded
            and not any(terms <= tokens[2] for tokens in self.index.values())
        ):
            raise CatalogUnavailable("Some sellers unavailable")
        return result

    async def get_product(self, tenant_id, product_id):
        await self.refresh()
        if product_id not in self.rows and product_id in self.extra:
            async with httpx.AsyncClient(timeout=5) as client:
                try:
                    await self._detail(client, *self.extra[product_id])
                except (httpx.HTTPError, ValueError, AttributeError) as exc:
                    raise CatalogUnavailable("Seller unavailable") from exc
        return self.rows.get(product_id)

    async def compare_products(self, tenant_id, product_ids):
        return [item for pid in product_ids if (item := await self.get_product(tenant_id, pid))]


retailer = RetailerCatalog()


class ReplayCatalog(MockCatalogProvider):
    """Independent search entry point for deterministic release runs."""

    _fixture_search = MockCatalogProvider.search

    async def search(self, tenant_id, query, filters):
        if self.session.info.get("simulate_empty_listing"):
            return []
        return await self._fixture_search(tenant_id, query, filters)


def catalog_for(session):
    from core.config import evaluation_settings

    if evaluation_settings.get() is not None:
        return ReplayCatalog(session)
    cfg = get_settings()
    if cfg.sample_catalog:
        return MockCatalogProvider(session)
    if cfg.enable_firecrawl_catalog:
        from providers.catalog.firecrawl_adapter import FirecrawlAdapter

        return FirecrawlAdapter(retailer)
    return retailer
