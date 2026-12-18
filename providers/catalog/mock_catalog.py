"""200-item deterministic seeded catalog & SQLAlchemy-backed ProductProvider."""

from __future__ import annotations

import re
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.db.models import Product
from providers.catalog.interface import ProductItem, ProductProvider, ProductSearchFilters

SNEAKER_BRANDS = [
    "Northline",
    "Daymark",
    "Nike",
    "Adidas",
    "Puma",
    "New Balance",
    "ASICS",
    "Skechers",
    "Campus",
    "Woodland",
]
SNEAKER_MODELS = [
    "Field Runner",
    "Court Low",
    "Canvas Pace",
    "Stride Air",
    "Metro Glide",
    "Trail Pulse",
    "Velocity Pro",
    "Aero Knit",
    "Street Classic",
    "Horizon Mesh",
    "Apex Cushion",
    "Cloudstep 2",
    "TrackLite",
    "Urban Drift",
    "Sprint Zero",
    "Flex Walk",
]
COLOURS = ["White", "Black", "Navy", "Olive", "Grey", "Red", "Beige"]
SELLERS = ["Northline", "Daymark", "StrideHub", "SoleCraft"]
SELLER_DOMAINS = {
    "Northline": "https://northline.example/buy",
    "Daymark": "https://daymark.example/buy",
    "StrideHub": "https://amazon.in/dp",
    "SoleCraft": "https://flipkart.com/p",
}
ELECTRONICS_MODELS = [
    ("Studio One ANC Headphones", "Northline", "Black", 3490),
    ("Pulse Pods Pro TWS", "Daymark", "White", 2499),
    ("WaveBar Mini Speaker", "StrideHub", "Navy", 1999),
    ("ChronoFit Watch S2", "SoleCraft", "Black", 4299),
    ("AirDesk USB-C Hub", "Northline", "Grey", 1499),
    ("Lumen Desk Lamp Pro", "Daymark", "White", 2199),
    ("KeyLite Mechanical 75%", "StrideHub", "Black", 4999),
    ("ChargeCore 65W GaN", "SoleCraft", "White", 1799),
]
APPAREL_MODELS = [
    ("AeroDry Running Tee", "Northline", "White", 899),
    ("TrackWeave Joggers", "Daymark", "Black", 1599),
    ("Breeze Cotton Hoodie", "StrideHub", "Navy", 2299),
    ("FlexStride Socks 3-Pack", "SoleCraft", "White", 499),
]


def _product_svg_data_uri(name: str, colour: str, category: str) -> str:
    palette = {
        "White": ("#f8fafc", "#0f172a"),
        "Black": ("#1e293b", "#f8fafc"),
        "Navy": ("#1e3a8a", "#e0f2fe"),
        "Olive": ("#3f6212", "#ecfccb"),
        "Grey": ("#64748b", "#f8fafc"),
        "Red": ("#b91c1c", "#fef2f2"),
        "Beige": ("#d6c7b2", "#292524"),
    }
    bg, fg = palette.get(colour, ("#e2e8f0", "#0f172a"))
    label = quote(f"{category[:1].upper()} · {name[:16]}")
    svg = (
        f"<svg xmlns='http://www.w3.org/2000/svg' width='320' height='200' viewBox='0 0 320 200'>"
        f"<rect width='320' height='200' rx='18' fill='{bg}'/>"
        f"<path d='M45 135 Q95 95 160 118 T275 132 L265 152 L45 152 Z' fill='{fg}' opacity='0.2'/>"
        f"<text x='24' y='44' font-family='sans-serif' font-size='14' font-weight='700' fill='{fg}'>{label}</text>"
        f"</svg>"
    )
    return f"data:image/svg+xml;utf8,{svg}"


def generate_seed_catalog() -> list[dict]:
    """Build 200 deterministic synthetic products (160 footwear + 40 electronics/apparel)."""
    items: list[dict] = [
        # Explicit scenario items (Priya's white sneakers under ₹3,000 + Electronics negative control)
        {
            "sku": "SNK-0001",
            "name": "Field Runner White Sneakers",
            "brand": "Northline",
            "seller": "Northline",
            "category": "Footwear",
            "colour": "White",
            "sizes_uk": [6, 7, 8, 9, 10],
            "price_inr": 2490,
            "stock": 14,
            "image_url": _product_svg_data_uri("Field Runner", "White", "Footwear"),
            "purchase_url": f"{SELLER_DOMAINS['Northline']}/snk-0001",
            "description": "Lightweight everyday white sneakers with cushioned EVA sole.",
        },
        {
            "sku": "SNK-0002",
            "name": "Court Low Classic White Sneakers",
            "brand": "Daymark",
            "seller": "Daymark",
            "category": "Footwear",
            "colour": "White",
            "sizes_uk": [7, 8, 9, 10, 11],
            "price_inr": 2790,
            "stock": 8,
            "image_url": _product_svg_data_uri("Court Low", "White", "Footwear"),
            "purchase_url": f"{SELLER_DOMAINS['Daymark']}/snk-0002",
            "description": "Clean court-inspired white sneakers with synthetic leather upper.",
        },
        {
            "sku": "SNK-0003",
            "name": "Canvas Pace White Sneakers",
            "brand": "Northline",
            "seller": "Northline",
            "category": "Footwear",
            "colour": "White",
            "sizes_uk": [5, 6, 7, 8, 9],
            "price_inr": 1990,
            "stock": 12,
            "image_url": _product_svg_data_uri("Canvas Pace", "White", "Footwear"),
            "purchase_url": f"{SELLER_DOMAINS['Northline']}/snk-0003",
            "description": "Breathable canvas low-top sneakers for daily wear.",
        },
        {
            "sku": "ELC-0004",
            "name": "Studio One ANC Headphones",
            "brand": "Northline",
            "seller": "Northline",
            "category": "Electronics",
            "colour": "Black",
            "sizes_uk": [],
            "price_inr": 3490,
            "stock": 5,
            "image_url": _product_svg_data_uri("Studio One", "Black", "Electronics"),
            "purchase_url": f"{SELLER_DOMAINS['Northline']}/elc-0004",
            "description": "Over-ear active noise-cancelling Bluetooth headphones.",
        },
    ]

    # 157 more Footwear items (total 160 footwear)
    for idx in range(5, 162):
        brand = SNEAKER_BRANDS[(idx - 1) % len(SNEAKER_BRANDS)]
        model = SNEAKER_MODELS[(idx * 3) % len(SNEAKER_MODELS)]
        colour = COLOURS[(idx * 5) % len(COLOURS)]
        seller = SELLERS[(idx - 1) % len(SELLERS)]
        variant = (idx // len(SNEAKER_MODELS)) + 1
        name = f"{brand} {model} v{variant} {colour} Sneakers"
        price = 1299 + ((idx * 373) % 11500)
        sizes = [5 + ((idx + offset) % 8) for offset in range(5)]
        sizes = sorted(set(sizes))
        sku = f"SNK-{idx:04d}"
        items.append(
            {
                "sku": sku,
                "name": name,
                "brand": brand,
                "seller": seller,
                "category": "Footwear",
                "colour": colour,
                "sizes_uk": sizes,
                "price_inr": price,
                "stock": 2 + (idx % 24),
                "image_url": _product_svg_data_uri(name, colour, "Footwear"),
                "purchase_url": f"{SELLER_DOMAINS[seller]}/{sku.lower()}",
                "description": f"{colour} {brand} sneakers sold by {seller}, available in UK sizes {sizes}.",
            }
        )

    # 39 more Electronics & Apparel items (total 200 items)
    for idx in range(162, 201):
        if idx % 3 == 0:
            base_name, seller, colour, base_price = APPAREL_MODELS[idx % len(APPAREL_MODELS)]
            category = "Apparel"
            sku = f"APR-{idx:04d}"
        else:
            base_name, seller, colour, base_price = ELECTRONICS_MODELS[
                idx % len(ELECTRONICS_MODELS)
            ]
            category = "Electronics"
            sku = f"ELC-{idx:04d}"
        edition = (idx % 5) + 1
        name = f"{base_name} Mk{edition}"
        items.append(
            {
                "sku": sku,
                "name": name,
                "brand": seller,
                "seller": seller,
                "category": category,
                "colour": colour,
                "sizes_uk": [],
                "price_inr": base_price + (edition * 150),
                "stock": 3 + (idx % 15),
                "image_url": _product_svg_data_uri(name, colour, category),
                "purchase_url": f"{SELLER_DOMAINS[seller]}/{sku.lower()}",
                "description": f"{category} item from {seller} ({colour}).",
            }
        )
    return items


async def ensure_tenant_catalog(session: AsyncSession, tenant_id: str) -> int:
    existing = (
        await session.execute(select(Product.id).where(Product.tenant_id == tenant_id).limit(1))
    ).scalar_one_or_none()
    if existing is not None:
        return 0
    catalog = generate_seed_catalog()
    session.add_all([Product(tenant_id=tenant_id, **item) for item in catalog])
    await session.flush()
    return len(catalog)


class MockCatalogProvider(ProductProvider):
    name = "mock-catalog"

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def _to_item(row: Product) -> ProductItem:
        return ProductItem(
            id=row.id,
            sku=row.sku,
            name=row.name,
            brand=row.brand,
            seller=row.seller,
            category=row.category,
            colour=row.colour,
            sizes_uk=list(row.sizes_uk or []),
            price_inr=row.price_inr,
            stock=row.stock,
            image_url=row.image_url,
            purchase_url=row.purchase_url,
            description=row.description,
        )

    async def search(
        self, tenant_id: str, query: str, filters: ProductSearchFilters
    ) -> list[ProductItem]:
        eff_category = filters.category
        if eff_category is None:
            if re.search(r"\b(sneakers?|shoes?|footwear|joot[ae])\b", query, re.I):
                eff_category = "Footwear"
            elif re.search(
                r"\b(headphones?|earbuds?|speakers?|watch|electronics|usb|lamp|keyboard|charger)\b",
                query,
                re.I,
            ):
                eff_category = "Electronics"
            elif re.search(r"\b(socks?|tees?|t-shirts?|hoodies?|joggers?|apparel)\b", query, re.I):
                eff_category = "Apparel"

        eff_max_price = filters.max_price_inr
        if eff_max_price is None:
            m_price = re.search(
                r"(?:under|below|less\s+than|max|upto|up\s+to)\s*(?:rs\.?|inr|₹)?\s*(\d[\d,]*)",
                query,
                re.I,
            )
            if m_price:
                eff_max_price = int(m_price.group(1).replace(",", ""))

        stmt = select(Product).where(Product.tenant_id == tenant_id)
        if eff_category:
            stmt = stmt.where(Product.category.ilike(eff_category))
        if filters.brand:
            stmt = stmt.where(Product.brand.ilike(f"%{filters.brand}%"))
        if filters.seller:
            stmt = stmt.where(Product.seller.ilike(f"%{filters.seller}%"))
        if filters.colour:
            stmt = stmt.where(Product.colour.ilike(filters.colour))
        if eff_max_price is not None:
            stmt = stmt.where(Product.price_inr <= eff_max_price)
        if filters.min_price_inr is not None:
            stmt = stmt.where(Product.price_inr >= filters.min_price_inr)
        if filters.in_stock_only:
            stmt = stmt.where(Product.stock > 0)

        rows = list(
            (
                await self.session.execute(stmt.order_by(Product.price_inr.asc(), Product.id.asc()))
            ).scalars()
        )

        q_tokens = [
            tok
            for tok in re.findall(r"[a-z0-9]+", query.lower())
            if tok
            not in {
                "show",
                "find",
                "search",
                "me",
                "a",
                "an",
                "the",
                "pair",
                "of",
                "under",
                "below",
                "less",
                "than",
                "with",
                "for",
                "in",
                "rs",
                "inr",
                "price",
                "buy",
                "want",
                "to",
            }
            and not tok.isdigit()
        ]

        from providers.catalog.query import parse, without_colours, words

        # A colour or budget alone must not validate an unrelated product.
        subject_terms = words(without_colours(parse(query)[0])) - {"premium", "branded"}
        scored: list[tuple[int, Product]] = []
        for row in rows:
            if filters.size_uk is not None and filters.size_uk not in (row.sizes_uk or []):
                continue
            haystack = f"{row.name} {row.brand} {row.seller} {row.category} {row.colour} {row.description}".lower()
            if not eff_category and subject_terms and not subject_terms.issubset(words(haystack)):
                continue
            score = sum(1 for tok in q_tokens if tok in haystack)
            if q_tokens and score == 0:
                continue
            scored.append((score, row))

        scored.sort(key=lambda pair: (-pair[0], pair[1].price_inr, pair[1].id))
        return [self._to_item(r) for _, r in scored[: filters.limit]]

    async def get_product(self, tenant_id: str, product_id: int) -> ProductItem | None:
        is_pg = self.session.get_bind().dialect.name == "postgresql"
        if product_id <= 0 or (is_pg and product_id > 2_147_483_647):
            return None
        row = (
            await self.session.execute(
                select(Product).where(Product.tenant_id == tenant_id, Product.id == product_id)
            )
        ).scalar_one_or_none()
        return self._to_item(row) if row else None

    async def compare_products(self, tenant_id: str, product_ids: list[int]) -> list[ProductItem]:
        is_pg = self.session.get_bind().dialect.name == "postgresql"
        valid_ids = [
            pid for pid in product_ids[:6] if pid > 0 and (not is_pg or pid <= 2_147_483_647)
        ]
        if not valid_ids:
            return []
        rows = list(
            (
                await self.session.execute(
                    select(Product).where(Product.tenant_id == tenant_id, Product.id.in_(valid_ids))
                )
            ).scalars()
        )
        return [self._to_item(r) for r in rows]
