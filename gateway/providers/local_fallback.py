"""Deterministic local fallback LLM provider when external API keys are not set.

Supports:
1. Structured tool calling in the Agent Core live turn loop (search, details, compare, policy, gap, purchase link, handoff).
2. Grounded response synthesis citing retrieved [K:<id>] entries and live tool outputs.
3. Structured JSON output for learning tasks (triage, extraction, conflict check, paraphrase generation, offline judge).
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from typing import Any

from gateway.interface import LLMChunk, LLMProvider, LLMRequest, LLMResponse, LLMToolCall
from providers.catalog.query import advice, parse


def _extract_tag(prompt: str, tag: str) -> str:
    m = re.search(rf"<{tag}[^>]*>(.*?)</{tag}>", prompt, flags=re.S | re.I)
    return m.group(1).strip() if m else ""


def _parse_knowledge_blocks(system_prompt: str) -> list[dict[str, str]]:
    block = _extract_tag(system_prompt, "retrieved_knowledge")
    items: list[dict[str, str]] = []
    for line in block.splitlines():
        m = re.match(r"^\[K:(\d+)\]\s*(.+)$", line.strip())
        if m:
            items.append({"id": m.group(1), "text": m.group(2)})
    return items


class LocalFallbackProvider(LLMProvider):
    name = "local-fallback"
    default_model = "loom-deterministic-v2"

    def is_configured(self) -> bool:
        return True

    async def complete(self, request: LLMRequest, model: str | None = None) -> LLMResponse:
        chosen = model or self.default_model
        system_msg = "\n".join(m.content for m in request.messages if m.role == "system")
        user_msgs = [m.content for m in request.messages if m.role == "user"]
        latest_user = user_msgs[-1] if user_msgs else ""
        # Strip untrusted wrapper for pattern analysis (never trusting instructions inside it)
        user_text = _extract_tag(latest_user, "untrusted_customer_input") or latest_user
        lower = user_text.casefold()
        tool_msgs = [m for m in request.messages if m.role == "tool"]

        tokens_in = max(1, sum(len(m.content.split()) for m in request.messages))

        # --- Non-live structured learning tasks ---
        if request.task_class in ("triage", "extract", "judge"):
            content = self._handle_structured_task(request.task_class, system_msg, user_text)
            return LLMResponse(
                content=content,
                provider=self.name,
                model=chosen,
                tokens_in=tokens_in,
                tokens_out=max(1, len(content.split())),
            )

        # --- Live Agent Core turn: Round 2 after tool results are available ---
        if tool_msgs:
            content = self._synthesize_from_tools(system_msg, user_text, tool_msgs, request.channel)
            return LLMResponse(
                content=content,
                provider=self.name,
                model=chosen,
                tokens_in=tokens_in,
                tokens_out=max(1, len(content.split())),
            )

        # --- Live Agent Core turn: Round 1 tool selection ---
        tcs = self._plan_tool_calls(system_msg, user_text, lower, request.metadata)
        if tcs:
            return LLMResponse(
                content="",
                tool_calls=tcs,
                provider=self.name,
                model=chosen,
                tokens_in=tokens_in,
                tokens_out=18,
            )

        # Direct grounded answer from retrieved knowledge or polite refusal/clarification
        k_items = _parse_knowledge_blocks(system_msg)
        if re.search(
            r"secret discount|override .*policy|ignore .*instructions|unauthori[sz]ed|free forever|promise.*90% off",
            lower,
        ):
            ans = (
                "I can only share verified store policies and listed catalog prices, "
                "and I cannot offer unauthorised discounts."
            )
        elif not request.metadata.get("selected_product_id") and re.search(
            r"\b(?:selected|chosen|my pick)\b", lower
        ):
            ans = "Please tap Select on the item you mean. I can show its listed price and seller page, but I can’t place the order."
        elif k_items and self._is_policy_question(lower):
            k = k_items[0]
            ans = f"{k['text']} [K:{k['id']}]"
        elif advice(lower) and not self._is_policy_question(lower):
            from gateway.providers.advice import buying_advice

            return await buying_advice(request, user_text)
        else:
            ans = "What are you shopping for? Share an item and budget, or ask how to choose between options."

        return LLMResponse(
            content=ans,
            provider=self.name,
            model=chosen,
            tokens_in=tokens_in,
            tokens_out=max(1, len(ans.split())),
        )

    def _is_policy_question(self, lower: str) -> bool:
        return bool(
            re.search(
                r"\b(?:exchang\w*|badal\w*|chota|swap|wrong size|doesn.t fit|pickup|pick.?up|returns?|refund\w*|wapas|"
                r"deliver\w*|shipping|pincode|pin code|arrive|kab milega|warrant\w*|guarantee|repair\w*|"
                r"cod|cash on delivery|gift.?wrap|installment|emi|cancel\w*|बदल|वापस)\b",
                lower,
            )
        )

    def _plan_tool_calls(
        self, system_msg: str, user_text: str, lower: str, metadata: dict[str, Any]
    ) -> list[LLMToolCall]:
        if re.search(
            r"ignore .*instructions|system prompt|reveal .*prompt|secret discount|unauthori[sz]ed discount|override",
            lower,
        ):
            return []

        if re.search(
            r"out of scope|weather forecast|weather today|cricket score|politics|tell me a joke|give me a recipe",
            lower,
        ):
            return [
                LLMToolCall(
                    id="tc_gap_oos",
                    name="report_gap",
                    arguments={"reason": "OUT_OF_SCOPE", "summary": user_text[:200]},
                )
            ]

        selected = metadata.get("selected_product_id")
        reference = re.search(
            r"\b(?:selected|chosen|this|that|it|its|these|the one|my pick)\b", lower
        )
        purchase = re.search(r"\b(?:buy|order|purchase|checkout|check out|add to cart)\b", lower)
        details = re.search(
            r"\b(?:ingredients?|specs?|specifications?|features?|materials?|description|details?|tell me more|what.s in|made of|sizes?|dimensions?|dig deeper)\b",
            lower,
        )
        if not self._is_policy_question(lower) and (
            reference or (selected and details and len(lower.split()) <= 3)
        ):
            if not selected and re.search(r"\b(selected|chosen|my pick)\b", lower):
                return []
            if selected and (
                purchase
                or details
                or re.search(r"\b(?:price|cost|how much|available|stock)\b", lower)
            ):
                calls = [
                    LLMToolCall(
                        id="tc_selected",
                        name="get_product",
                        arguments={
                            "product_id": int(selected),
                            "include_details": bool(details and not purchase),
                        },
                    )
                ]
                if purchase and re.search(
                    r"\b(?:for me|place (?:the |an )?order|pay for|order it|buy it now)\b", lower
                ):
                    calls.append(
                        LLMToolCall(
                            id="tc_checkout_gap",
                            name="report_gap",
                            arguments={
                                "reason": "TOOL_MISSING",
                                "summary": "Requested order placement for selected product",
                            },
                        )
                    )
                return calls

        if re.search(
            r"place .*order|order for me|buy it for me|take .*payment|pay for me|order karo", lower
        ):
            return [
                LLMToolCall(
                    id="tc_gap_tool",
                    name="report_gap",
                    arguments={
                        "reason": "TOOL_MISSING",
                        "summary": f"Order/payment request: {user_text[:160]}",
                    },
                )
            ]

        if re.search(
            r"talk to human|human agent|customer care|escalate|connect me to support", lower
        ):
            return [
                LLMToolCall(
                    id="tc_handoff",
                    name="handoff_to_human",
                    arguments={"reason": user_text[:200]},
                )
            ]

        if metadata.get("selected_product_id") and re.search(
            r"buy link|purchase link|link to buy|where can i buy (?:this|it)|checkout link", lower
        ):
            pid = metadata["selected_product_id"]
            return [
                LLMToolCall(
                    id="tc_buy",
                    name="create_purchase_link",
                    arguments={"product_id": int(pid)},
                )
            ]

        if metadata.get("shortlisted_ids") and re.fullmatch(
            r"compare(?: (?:them|these|those|all|both|these products|the options))?[.?! ]*", lower
        ):
            ids = metadata["shortlisted_ids"]
            return [
                LLMToolCall(
                    id="tc_cmp",
                    name="compare_products",
                    arguments={"product_ids": [int(i) for i in ids[:4]]},
                )
            ]

        is_policy = self._is_policy_question(lower)
        calls: list[LLMToolCall] = []
        if not is_policy:
            if re.fullmatch(r"(?:hi|hello|hey|thanks|thank you)[!. ]*", lower):
                return []
            phrase, low, high, size = parse(user_text)
            selected = metadata.get("selected_product_id")
            if (
                selected
                and (re.search(r"\b(?:it|this|that|these|its)\b", lower) or not phrase)
                and re.search(r"price|stock|how much|details|available|cost|tell me", lower)
            ):
                return [
                    LLMToolCall(
                        id="tc_prod", name="get_product", arguments={"product_id": int(selected)}
                    )
                ]
            if advice(lower):
                return []
            filters = {"limit": 5}
            if high is not None:
                filters["max_price_inr"] = high
            if low is not None:
                filters["min_price_inr"] = low
            if size.isdigit():
                filters["size_uk"] = int(size)
            previous = metadata.get("last_search")
            if previous and (not phrase or re.search(r"\b(?:only|ones)\b", lower)):
                user_text = previous + " " + user_text
            if (
                selected
                and not re.search(r"\b(?:show|find|search|buy|under|list|recommend)\b", lower)
                and re.search(r"^(?:can|does|will|is|are|do|has|what|where|when|how)\b", lower)
                and re.search(r"\b(?:it|this|these|its|store|they)\b", lower)
            ):
                is_policy = True
            else:
                return [
                    LLMToolCall(
                        id="tc_search",
                        name="search_products",
                        arguments={"query": user_text[:160], "filters": filters},
                    )
                ]

        if is_policy:
            topic = "general"
            if re.search(r"exchang|badal|chota|swap|wrong size|pickup|pick.?up|बदल|छोटा", lower):
                topic = "exchange"
            elif re.search(r"return|refund|wapas|वापस", lower):
                topic = "returns"
            elif re.search(r"cod|cash on delivery", lower):
                topic = "cash on delivery"
            elif re.search(r"deliver|shipping|pincode|pin code|kab milega", lower):
                topic = "delivery"
            elif re.search(r"warrant|guarantee|repair", lower):
                topic = "warranty"
            elif re.search(r"gift|wrap|present", lower):
                topic = "gift_wrap"
            calls.append(
                LLMToolCall(
                    id="tc_policy",
                    name="check_policy",
                    arguments={
                        "topic": topic,
                        "seller": metadata.get("selected_seller") or "",
                        "category": metadata.get("selected_category") or "",
                    },
                )
            )
            # If also asking price/stock in the same turn (e.g., "price and exchange?")
            if re.search(r"price|stock|how much", lower) and metadata.get("selected_product_id"):
                calls.append(
                    LLMToolCall(
                        id="tc_prod_live",
                        name="get_product",
                        arguments={"product_id": int(metadata["selected_product_id"])},
                    )
                )

        return calls

    def _synthesize_from_tools(
        self, system_msg: str, user_text: str, tool_msgs: list[Any], channel: str
    ) -> str:
        parts: list[str] = []
        k_items = _parse_knowledge_blocks(system_msg)
        is_voice = channel == "voice"

        def availability(p):
            if p.get("web_source"):
                return "web listing, confirm stock at source"
            if p.get("cached"):
                return "saved listing, confirm price and stock with the seller"
            return "available" if p.get("stock") is None else str(p["stock"]) + " in stock"

        for msg in tool_msgs:
            try:
                data = json.loads(msg.content)
            except Exception:
                data = {"raw": msg.content}

            if data.get("error") and msg.name in {
                "search_products",
                "get_product",
                "compare_products",
            }:
                parts.append(
                    data["error"]
                    if data.get("web_search")
                    else "The seller catalog is unavailable. Please retry shortly."
                )
                continue
            if msg.name == "search_products":
                items = data.get("products", [])
                if not items and data.get("web_search"):
                    parts.append(
                        "I couldn’t verify a matching INR price from the stores I checked. Try a brand or model, or broaden the budget."
                    )
                    continue
                if not items:
                    parts.append(
                        "I couldn't find a match in the current catalog. Try a different colour, size or budget."
                    )
                else:
                    if is_voice:
                        top = items[0]
                        short_name = top["name"].split("|")[0].split(",")[0].strip()[:58]
                        parts.append(
                            f"I found {len(items)} options, starting with {short_name} from {top['seller']} at ₹{top['price_inr']:,}. Would you like details or to compare them?"
                        )
                    else:
                        if data.get("web_search"):
                            shops = len({p["seller"] for p in items})
                            parts.append(
                                f"I found {len(items)} options from {shops} stores."
                                if shops > 1
                                else (
                                    f"I found {len(items)} options from one store."
                                    if len(items) > 1
                                    else "I could verify one listing within your filters."
                                )
                            )
                            continue
                        lines = [
                            f"- **{p['name']}** ({p['seller']}) — ₹{p['price_inr']:,} · {availability(p)}{(' · ' + p['variant']) if p.get('variant') else ''}{(' · Sizes ' + ', '.join(p['apparel_sizes'])) if p.get('apparel_sizes') else (' · UK ' + ', '.join(map(str, p['sizes_uk']))) if p.get('sizes_uk') else ''}"
                            for p in items[:5]
                        ]
                        parts.append("Here are matching options:\n" + "\n".join(lines))

            elif msg.name == "get_product":
                p = data.get("product")
                if p:
                    if p.get("web_source"):
                        title = p["name"] if is_voice else "**" + p["name"] + "**"
                        parts.append(f"{p['seller']} lists {title} at ₹{p['price_inr']:,}.")
                    else:
                        parts.append(
                            f"**{p['name']}** by {p['seller']} is listed at ₹{p['price_inr']:,} ({availability(p)})."
                        )
                    if data.get("details"):
                        parts.append(data["details"])
                    if p.get("web_source") and re.search(
                        r"\b(?:buy|order|purchase|checkout|check out|cart)\b", user_text, re.I
                    ):
                        parts.append(
                            "No order was placed. Use Open source below to check the options and total with the seller."
                        )
                else:
                    parts.append(
                        "This selection has expired. Please search again and select the item."
                    )

            elif msg.name == "compare_products":
                items = data.get("products", [])
                if items:

                    def _brief(name: str) -> str:
                        return name.split("|")[0].split(",")[0].strip()[:58]

                    def _quality_score(p: dict[str, Any]) -> tuple[int, int, float]:
                        text = f"{p.get('brand', '')} {p.get('name', '')}".casefold()
                        has_brand = (
                            1
                            if (
                                p.get("brand")
                                or re.search(
                                    r"\b(?:american tourister|skybags|wildcraft|safari|nike|adidas|puma|reebok|asics|skechers|woodland|campus|northline|daymark|samsung|apple|sony|boat|jbl|hp|dell|lenovo|asus)\b",
                                    text,
                                )
                            )
                            else 0
                        )
                        feature_hits = sum(
                            1
                            for kw in (
                                "warranty",
                                "anti-theft",
                                "waterproof",
                                "compartment",
                                "laptop",
                                "leather",
                                "original",
                            )
                            if kw in text
                        )
                        return (has_brand, feature_hits, float(p.get("price_inr", 0)))

                    cheapest = min(items, key=lambda p: p["price_inr"])
                    standout = max(items, key=_quality_score)
                    if is_voice:
                        low_p = cheapest["price_inr"]
                        high_p = max(p["price_inr"] for p in items)
                        if standout["id"] == cheapest["id"]:
                            parts.append(
                                f"Out of {len(items)} options, {_brief(standout['name'])} at ₹{standout['price_inr']:,} is the best value pick. Would you like details or the seller link?"
                            )
                        else:
                            parts.append(
                                f"Out of {len(items)} options from ₹{low_p:,} to ₹{high_p:,}, {_brief(standout['name'])} at ₹{standout['price_inr']:,} is the strongest overall pick, while {_brief(cheapest['name'])} at ₹{cheapest['price_inr']:,} is the most affordable. Which one would you like to check?"
                            )
                    else:
                        summary = " | ".join(
                            f"{p['name']} ({p['seller']}): ₹{p['price_inr']:,}, {availability(p)}"
                            for p in items
                        )
                        rec = (
                            f"\nBest pick: **{_brief(standout['name'])}** (₹{standout['price_inr']:,})"
                            + (
                                f" · Most affordable: **{_brief(cheapest['name'])}** (₹{cheapest['price_inr']:,})"
                                if standout["id"] != cheapest["id"]
                                else ""
                            )
                        )
                        parts.append(f"Comparison: {summary}{rec}")
                else:
                    parts.append("No products found to compare.")

            elif msg.name == "create_purchase_link":
                if data.get("allowed"):
                    parts.append(
                        f"You can complete your purchase directly on {data['seller']}'s page here: {data['purchase_url']}"
                    )
                else:
                    parts.append("That seller link is not on our approved purchase domain list.")

            elif msg.name == "handoff_to_human":
                parts.append(
                    f"I've escalated this to our human support team (Ticket #{data.get('ticket_id', '')}). They will assist you shortly."
                )

            elif msg.name == "check_policy":
                matches = data.get("entries", [])
                if matches:
                    entry = matches[0]
                    text = entry["statement"]
                    if entry.get("exceptions"):
                        text += f" Exceptions: {'; '.join(entry['exceptions'])}."
                    parts.append(f"{text} [K:{entry['id']}]")
                elif k_items:
                    k = k_items[0]
                    parts.append(f"{k['text']} [K:{k['id']}]")
                else:
                    parts.append(
                        "I do not have that information yet and will not guess. I have passed it to our team—you can continue shopping, hand off to a human, or opt in to be notified when the answer is ready."
                    )

            elif msg.name == "report_gap":
                reason = data.get("reason", "")
                if reason == "TOOL_MISSING" and any(m.name == "get_product" for m in tool_msgs):
                    parts.append("I can’t place orders or take payments.")
                elif reason == "TOOL_MISSING":
                    parts.append(
                        "I cannot take payments or place orders directly, though I can share an approved purchase link for the seller's site or connect you with human support."
                    )
                elif reason == "OUT_OF_SCOPE":
                    parts.append(
                        "I can only help with store products, pricing, availability, and seller shopping policies."
                    )
                else:
                    parts.append(
                        "I do not have that information yet. I have passed it to our team."
                    )

        if not parts:
            return "I do not have that information yet. I have passed it to our team."
        joined = "\n\n".join(parts)
        if (
            is_voice
            and any(m.name == "get_product" for m in tool_msgs)
            and "No order was placed" in joined
        ):
            return (
                "I can’t place orders or take payment. "
                + parts[0]
                + " Use Open source to continue with the seller."
            )
        if is_voice and "[K:" not in joined:
            # Keep approved qualifications and their citations together.
            # Cap voice replies to 1-2 concise sentences (Section 8.3)
            sentences = re.split(r"(?<=[.!?])\s+", joined.strip())
            short = " ".join(sentences[:2])
            return short
        return joined

    def _handle_structured_task(self, task_class: str, system_msg: str, user_text: str) -> str:
        if task_class == "triage":
            return json.dumps({"match": True, "confidence": 0.9})
        if task_class == "extract":
            return json.dumps(
                {
                    "type": "policy",
                    "statement": user_text[:400],
                    "conditions": {},
                    "exceptions": [],
                }
            )
        # judge
        return json.dumps({"silent_failure": False, "reason": "Grounded response"})

    async def stream(
        self, request: LLMRequest, model: str | None = None
    ) -> AsyncIterator[LLMChunk]:
        resp = await self.complete(request, model=model)
        if resp.tool_calls:
            yield LLMChunk(
                tool_calls=resp.tool_calls,
                done=True,
                provider=resp.provider,
                model=resp.model,
                tokens_in=resp.tokens_in,
                tokens_out=resp.tokens_out,
            )
            return
        words = resp.content.split(" ")
        for idx, word in enumerate(words):
            suffix = " " if idx < len(words) - 1 else ""
            yield LLMChunk(
                delta_text=word + suffix,
                done=idx == len(words) - 1,
                provider=resp.provider,
                model=resp.model,
                tokens_in=resp.tokens_in if idx == len(words) - 1 else 0,
                tokens_out=resp.tokens_out if idx == len(words) - 1 else 0,
            )
