"""Agent Core strict-schema Tool Layer (Section 3.5 & 10.1 LLM01/LLM05/LLM06).

Every tool call is server-authorised using caller's tenant_id and user_id;
the LLM can never supply or override tenant_id or user_id.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from core.db.models import HandoffTicket
from core.guardrails import is_allowed_purchase_url, redact_pii
from core.retriever import retrieve_context
from providers.catalog.interface import ProductItem, ProductSearchFilters
from providers.catalog.retailer import catalog_for


class SearchProductsArgs(BaseModel):
    query: str = Field(default="", max_length=200)
    filters: ProductSearchFilters = Field(default_factory=ProductSearchFilters)


class GetProductArgs(BaseModel):
    include_details: bool = False
    product_id: int = Field(ge=1)


class CompareProductsArgs(BaseModel):
    product_ids: list[int] = Field(min_length=1, max_length=6)


class CheckPolicyArgs(BaseModel):
    topic: str = Field(min_length=1, max_length=200)
    seller: str = Field(default="", max_length=80)
    category: str = Field(default="", max_length=80)


class ReportGapArgs(BaseModel):
    reason: str = Field(min_length=1, max_length=64)
    summary: str = Field(min_length=1, max_length=400)


class CreatePurchaseLinkArgs(BaseModel):
    product_id: int = Field(ge=1)


class HandoffToHumanArgs(BaseModel):
    reason: str = Field(min_length=1, max_length=400)


OPENAI_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_products",
            "description": "Search live store catalog by query, category, colour, brand, UK size, or budget.",
            "parameters": SearchProductsArgs.model_json_schema(),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_product",
            "description": "Get live price, stock, sizes, and seller for a specific product ID.",
            "parameters": GetProductArgs.model_json_schema(),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "compare_products",
            "description": "Compare multiple products side by side.",
            "parameters": CompareProductsArgs.model_json_schema(),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_policy",
            "description": "Look up approved store policy knowledge scoped to seller and category.",
            "parameters": CheckPolicyArgs.model_json_schema(),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "report_gap",
            "description": "Signal that a customer question could not be answered or needs a missing tool.",
            "parameters": ReportGapArgs.model_json_schema(),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_purchase_link",
            "description": "Return an allowlisted link to the seller's checkout page. Never takes payment.",
            "parameters": CreatePurchaseLinkArgs.model_json_schema(),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "handoff_to_human",
            "description": "Escalate the conversation to a human support specialist.",
            "parameters": HandoffToHumanArgs.model_json_schema(),
        },
    },
]


@dataclass
class ToolExecResult:
    tool: str
    args: dict[str, Any]
    result: dict[str, Any]
    result_summary: str
    status: str
    ms: float
    products: list[ProductItem] = field(default_factory=list)
    reported_gap: dict[str, str] | None = None


class ToolExecutor:
    def __init__(
        self,
        session: AsyncSession,
        tenant_id: str,
        user_id: int,
        conversation_id: int,
        include_shadow_ids: set[int] | None = None,
        exclude_ids: set[int] | None = None,
        seller: str = "",
        category: str = "",
        product_id: int | None = None,
        read_only: bool = False,
        previous_results: list | None = None,
        shortlist_context: dict | None = None,
        progress=None,
    ) -> None:
        self.session = session
        self.tenant_id = tenant_id
        self.user_id = user_id
        self.conversation_id = conversation_id
        self.include_shadow_ids = include_shadow_ids
        self.exclude_ids = exclude_ids
        self.scope = (seller, category, product_id)
        self.read_only = read_only
        self.previous_results = previous_results
        self.shortlist_context = shortlist_context or {}
        self.progress = progress
        self.catalog = catalog_for(session)

    async def _filter_shortlist(self, args: SearchProductsArgs) -> list[ProductItem]:
        """Only reuse verified, unexpired listings for the same subject and fit."""
        from providers.catalog.query import colours, parse, without_colours, words

        ctx = self.shortlist_context
        f = args.filters
        if (
            not f.colour
            or self.previous_results is not None
            or not ctx.get("shortlisted_ids")
            or f.brand
            or f.seller
            or f.category
        ):
            return []
        prior, _, _, old_fit = parse(ctx.get("last_query") or ctx.get("last_search", ""))
        phrase, lo, hi, fit = parse(args.query)
        if (
            not prior
            or old_fit != fit
            or words(without_colours(phrase)) != words(without_colours(prior))
        ):
            return []
        shade = colours(f.colour)
        if len(shade) != 1 or colours(phrase) != shade:
            return []
        # Never infer colour from a search URL, image or product category.
        matches = []
        for pid in ctx["shortlisted_ids"][:5]:
            item = await self.catalog.get_product(self.tenant_id, pid)
            if not item or not item.web_source or item.stock == 0:
                continue
            if colours(item.colour) != shade or colours(item.name) not in ([], shade):
                continue
            if any(v is not None and item.price_inr < v for v in (lo, f.min_price_inr)):
                continue
            if any(v is not None and item.price_inr > v for v in (hi, f.max_price_inr)):
                continue
            matches.append(item)
        return matches[: f.limit]

    async def execute(self, name: str, raw_args: dict[str, Any]) -> ToolExecResult:
        start = time.perf_counter()
        try:
            if name == "search_products":
                args = SearchProductsArgs.model_validate(raw_args)
                from providers.catalog.firecrawl_adapter import FirecrawlAdapter, unseen

                if self.read_only and isinstance(self.catalog, FirecrawlAdapter):
                    return ToolExecResult(
                        tool=name,
                        args=raw_args,
                        result={"error": "External lookup disabled during replay"},
                        result_summary="External lookup disabled during replay",
                        status="error",
                        ms=0,
                    )
                reused = False
                if isinstance(self.catalog, FirecrawlAdapter) and (
                    matches := await self._filter_shortlist(args)
                ):
                    items = matches
                    reused = True
                elif isinstance(self.catalog, FirecrawlAdapter):
                    items = await self.catalog.search(
                        self.tenant_id,
                        args.query,
                        args.filters,
                        seen=self.previous_results,
                        progress=self.progress,
                    )
                elif self.previous_results is None:
                    items = await self.catalog.search(self.tenant_id, args.query, args.filters)
                else:
                    pool = await self.catalog.search(
                        self.tenant_id, args.query, args.filters.model_copy(update={"limit": 50})
                    )
                    items = unseen(pool, self.previous_results)[: args.filters.limit]
                payload = {
                    "products": [i.model_dump() for i in items],
                    "web_search": getattr(self.catalog, "name", "") == "firecrawl",
                }
                if reused:
                    payload["from_shortlist"] = True
                summary = f"Found {len(items)} products"
                status = "ok" if items else "empty"
                return ToolExecResult(
                    tool=name,
                    args=args.model_dump(),
                    result=payload,
                    result_summary=summary,
                    status=status,
                    ms=round((time.perf_counter() - start) * 1000, 2),
                    products=items,
                )

            if name == "get_product":
                args = GetProductArgs.model_validate(raw_args)
                item = await self.catalog.get_product(self.tenant_id, args.product_id)
                payload = {"product": item.model_dump() if item else None}
                if item and args.include_details:
                    if item.web_source and not self.read_only:
                        payload["details"] = await self.catalog.details(self.tenant_id, item)
                    else:
                        payload["details"] = item.description
                summary = f"{item.name} ₹{item.price_inr}" if item else "Not found"
                return ToolExecResult(
                    tool=name,
                    args=args.model_dump(),
                    result=payload,
                    result_summary=summary,
                    status="ok" if item else "empty",
                    ms=round((time.perf_counter() - start) * 1000, 2),
                    products=[item] if item else [],
                )

            if name == "compare_products":
                args = CompareProductsArgs.model_validate(raw_args)
                items = await self.catalog.compare_products(self.tenant_id, args.product_ids)
                payload = {
                    "products": [i.model_dump() for i in items],
                    "web_search": getattr(self.catalog, "name", "") == "firecrawl",
                }
                return ToolExecResult(
                    tool=name,
                    args=args.model_dump(),
                    result=payload,
                    result_summary=f"Compared {len(items)} products",
                    status="ok" if items else "empty",
                    ms=round((time.perf_counter() - start) * 1000, 2),
                    products=items,
                )

            if name == "check_policy":
                args = CheckPolicyArgs.model_validate(raw_args)
                bundle = await retrieve_context(
                    self.session,
                    tenant_id=self.tenant_id,
                    query=args.topic,
                    conversation_id=self.conversation_id,
                    seller=self.scope[0] or None,
                    category=self.scope[1] or None,
                    product_id=self.scope[2],
                    include_shadow_ids=self.include_shadow_ids,
                    exclude_ids=self.exclude_ids,
                    top_k_knowledge=3,
                )
                return ToolExecResult(
                    tool=name,
                    args=args.model_dump(),
                    result={"entries": bundle.knowledge, "best_score": bundle.best_knowledge_score},
                    result_summary=f"Matched {len(bundle.knowledge)} policy entries",
                    status="ok" if bundle.knowledge else "empty",
                    ms=round((time.perf_counter() - start) * 1000, 2),
                )

            if name == "report_gap":
                args = ReportGapArgs.model_validate(raw_args)
                return ToolExecResult(
                    tool=name,
                    args=args.model_dump(),
                    result={"recorded": True, "reason": args.reason},
                    result_summary=f"Gap signaled: {args.reason}",
                    status="ok",
                    ms=round((time.perf_counter() - start) * 1000, 2),
                    reported_gap={"reason": args.reason, "summary": redact_pii(args.summary)},
                )

            if name == "create_purchase_link":
                args = CreatePurchaseLinkArgs.model_validate(raw_args)
                item = await self.catalog.get_product(self.tenant_id, args.product_id)
                if not item:
                    return ToolExecResult(
                        tool=name,
                        args=args.model_dump(),
                        result={"allowed": False, "error": "Product not found"},
                        result_summary="Product not found",
                        status="empty",
                        ms=round((time.perf_counter() - start) * 1000, 2),
                    )
                allowed = is_allowed_purchase_url(item.purchase_url)
                return ToolExecResult(
                    tool=name,
                    args=args.model_dump(),
                    result={
                        "allowed": allowed,
                        "seller": item.seller,
                        "purchase_url": item.purchase_url if allowed else "",
                    },
                    result_summary=f"Purchase link {'issued' if allowed else 'blocked'}",
                    status="ok" if allowed else "blocked",
                    ms=round((time.perf_counter() - start) * 1000, 2),
                    products=[item],
                )

            if name == "handoff_to_human":
                args = HandoffToHumanArgs.model_validate(raw_args)
                if self.read_only:
                    return ToolExecResult(
                        tool=name,
                        args={},
                        result={"status": "simulation"},
                        result_summary="Simulation only",
                        status="ok",
                        ms=0,
                    )
                ticket = HandoffTicket(
                    tenant_id=self.tenant_id,
                    conversation_id=self.conversation_id,
                    user_id=self.user_id,
                    ticket_type="human_handoff",
                    reason=redact_pii(args.reason),
                    status="open",
                )
                self.session.add(ticket)
                await self.session.flush()
                return ToolExecResult(
                    tool=name,
                    args=args.model_dump(),
                    result={"ticket_id": ticket.id, "status": "open"},
                    result_summary=f"Handoff ticket #{ticket.id} created",
                    status="ok",
                    ms=round((time.perf_counter() - start) * 1000, 2),
                )

            return ToolExecResult(
                tool=name,
                args=raw_args,
                result={"error": "Tool not in allowlist"},
                result_summary="Blocked unknown tool",
                status="error",
                ms=round((time.perf_counter() - start) * 1000, 2),
            )
        except Exception as exc:
            from providers.catalog.firecrawl_adapter import SearchError

            if isinstance(exc, SearchError):
                return ToolExecResult(
                    tool=name,
                    args=raw_args,
                    result={
                        "error": "Search is busy. Please try again in a minute."
                        if "rate limit" in str(exc) or "busy" in str(exc)
                        else "Search is temporarily unavailable. Please try again shortly.",
                        "web_search": True,
                    },
                    result_summary=str(exc),
                    status="error",
                    ms=round((time.perf_counter() - start) * 1000, 2),
                )
            return ToolExecResult(
                tool=name,
                args=raw_args,
                result={"error": "Tool unavailable"},
                result_summary="Tool unavailable",
                status="error",
                ms=round((time.perf_counter() - start) * 1000, 2),
            )


def tool_result_to_json(res: ToolExecResult) -> str:
    return json.dumps(res.result, ensure_ascii=False)
