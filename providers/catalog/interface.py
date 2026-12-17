"""ProductProvider interface and canonical schemas."""

from __future__ import annotations

from abc import ABC, abstractmethod

from pydantic import BaseModel, Field


class ProductSearchFilters(BaseModel):
    category: str | None = None
    brand: str | None = None
    seller: str | None = None
    colour: str | None = None
    size_uk: int | None = None
    max_price_inr: int | None = None
    min_price_inr: int | None = None
    in_stock_only: bool = True
    limit: int = Field(default=6, ge=1, le=50)


class ProductItem(BaseModel):
    id: int
    sku: str
    name: str
    brand: str
    seller: str
    category: str
    colour: str
    sizes_uk: list[int]
    apparel_sizes: list[str] = Field(default_factory=list)
    web_source: bool = False
    cached: bool = False
    variant: str = ""
    price_inr: int | float
    stock: int | None
    image_url: str
    purchase_url: str
    description: str = ""


class ProductProvider(ABC):
    name: str

    @abstractmethod
    async def search(
        self, tenant_id: str, query: str, filters: ProductSearchFilters
    ) -> list[ProductItem]:
        """Search products matching query and filters."""

    @abstractmethod
    async def get_product(self, tenant_id: str, product_id: int) -> ProductItem | None:
        """Fetch live product details by ID."""

    @abstractmethod
    async def compare_products(self, tenant_id: str, product_ids: list[int]) -> list[ProductItem]:
        """Fetch multiple products for side-by-side comparison."""
