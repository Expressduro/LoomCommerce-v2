"""Unified Agent Core Orchestrator (Section 1, 3.2, 8.3, 8.4).

One brain, two channels: imported by both FastAPI Chat SSE (`apps/api`) and Voice Worker (`apps/voice_worker`).
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from collections.abc import AsyncIterator, Callable, Coroutine
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import get_settings
from core.db.models import BehaviorRule, Conversation, KnowledgeEntry, Product, ToolCall, Turn
from core.gap_detector import DetectedGapSignal, detect_inline_gaps
from core.guardrails import (
    detect_prompt_injection,
    redact_pii,
    verify_grounding,
    wrap_untrusted_input,
)
from core.intent import CLARIFY, PRIVATE, decide, planned_calls
from core.observability import (
    GAP_EVENTS_COUNTER,
    TURN_COUNTER,
    TURN_LATENCY_MS,
    emit_langfuse_trace,
    trace_span,
)
from core.prompts.assembler import assemble_prompt
from core.retriever import RetrievalBundle, retrieve_context
from core.tools import OPENAI_TOOL_SCHEMAS, ToolExecResult, ToolExecutor, tool_result_to_json
from gateway.interface import LLMMessage, LLMRequest, LLMResponse
from gateway.router import ModelGatewayRouter, get_gateway_router
from providers.catalog.interface import ProductItem
from providers.catalog.retailer import CatalogUnavailable, catalog_for


@dataclass
class TurnOutput:
    turn_id: int
    conversation_id: int
    reply: str
    channel: str
    prompt_version: str
    knowledge_ids_used: list[int]
    rule_ids_used: list[int]
    products: list[ProductItem]
    tool_calls: list[dict[str, Any]]
    gaps_detected: list[dict[str, Any]]
    is_fallback: bool
    provider: str
    model: str
    tokens_in: int
    tokens_out: int
    prompt_tokens: int
    latency_ms: float
    ttft_ms: float
    retrieval_ms: float
    grounded: bool
    store_links: dict[str, str] = field(default_factory=dict)
    topic_changed: bool = False


def _read_back_voice_numbers(text: str) -> str:
    """Section 8.4: ensure sizes/numbers/amounts read cleanly in voice."""
    return re.sub(r"₹\s*(\d[\d,]*)", r"rupees \1", text)


GapCallback = Callable[
    [AsyncSession, str, int, int | None, str, str, list[DetectedGapSignal]],
    Coroutine[Any, Any, list[dict[str, Any]]],
]


def _redact_fields(value):
    if isinstance(value, dict):
        return {key: _redact_fields(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_fields(item) for item in value]
    return redact_pii(value) if isinstance(value, str) else value


class AgentOrchestrator:
    def __init__(
        self,
        router: ModelGatewayRouter | None = None,
        gap_handler: GapCallback | None = None,
    ) -> None:
        self.router = router or get_gateway_router()
        self.gap_handler = gap_handler

    async def _default_gap_handler(
        self,
        session: AsyncSession,
        tenant_id: str,
        turn_id: int,
        product_id: int | None,
        seller: str,
        category: str,
        signals: list[DetectedGapSignal],
    ) -> list[dict[str, Any]]:
        if not signals:
            return []
        from learning.pipeline import record_gap_signals

        return await record_gap_signals(
            session=session,
            tenant_id=tenant_id,
            turn_id=turn_id,
            product_id=product_id,
            seller=seller,
            category=category,
            signals=signals,
        )

    async def run_turn(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        user_id: int,
        conversation_id: int,
        user_text: str,
        channel: str = "chat",
        asr_confidence: float | None = None,
        selected_product_id: int | None = None,
        stt_ms: float = 0.0,
        tts_ms: float = 0.0,
        include_shadow_ids: set[int] | None = None,
        exclude_ids: set[int] | None = None,
        persist_turn: bool = True,
        emit_gaps: bool = True,
        on_holding_phrase: Callable[[str], Coroutine[Any, Any, None]] | None = None,
        progress=None,
    ) -> TurnOutput:
        events: list[dict[str, Any]] = []
        async for ev in self.stream_turn(
            session=session,
            tenant_id=tenant_id,
            user_id=user_id,
            conversation_id=conversation_id,
            user_text=user_text,
            channel=channel,
            asr_confidence=asr_confidence,
            selected_product_id=selected_product_id,
            stt_ms=stt_ms,
            tts_ms=tts_ms,
            include_shadow_ids=include_shadow_ids,
            exclude_ids=exclude_ids,
            persist_turn=persist_turn,
            emit_gaps=emit_gaps,
            on_holding_phrase=on_holding_phrase,
        ):
            if progress and ev["type"] in {"progress", "products"}:
                progress(ev)
            events.append(ev)

        done_ev = next(e for e in reversed(events) if e["type"] == "done")
        return TurnOutput(**done_ev["turn"])

    async def stream_turn(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        user_id: int,
        conversation_id: int,
        user_text: str,
        channel: str = "chat",
        asr_confidence: float | None = None,
        selected_product_id: int | None = None,
        stt_ms: float = 0.0,
        tts_ms: float = 0.0,
        include_shadow_ids: set[int] | None = None,
        exclude_ids: set[int] | None = None,
        persist_turn: bool = True,
        emit_gaps: bool = True,
        on_holding_phrase: Callable[[str], Coroutine[Any, Any, None]] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        turn_start = time.perf_counter()
        redacted_user = redact_pii(user_text)
        if PRIVATE.search(redacted_user):
            redacted_user = "[card]"
        user_text = redacted_user

        # Load conversation + session state + recent turns
        conv = (
            await session.execute(
                select(Conversation).where(
                    Conversation.id == conversation_id, Conversation.tenant_id == tenant_id
                )
            )
        ).scalar_one_or_none()
        if conv is not None and conv.user_id != user_id:
            raise PermissionError("Conversation unavailable")
        if conv is None:
            conv = Conversation(
                id=conversation_id,
                tenant_id=tenant_id,
                user_id=user_id,
                channel=channel,
            )
            session.add(conv)
            await session.flush()

        import secrets

        from core.shop_trace import event as record
        from core.shop_trace import trace

        trace.set(secrets.token_hex(6))
        session_state = dict(conv.session_state or {})
        record(
            "memory",
            conversation=conv.id,
            channel=channel,
            history=len(session_state.get("shown_products", [])),
            budget=session_state.get("search_max"),
            selected=bool(selected_product_id or session_state.get("selected_product_id")),
        )
        eff_product_id = selected_product_id or session_state.get("selected_product_id")
        if session_state.get("recent_listings") and not get_settings().sample_catalog:
            from providers.catalog.firecrawl_adapter import restore_listings

            restore_listings(tenant_id, session_state["recent_listings"])
        low_audio = channel == "voice" and asr_confidence is not None and asr_confidence < 0.65
        yield {"type": "progress", "message": "Checking your question…"}
        recent_turns = list(
            (
                await session.execute(
                    select(Turn)
                    .where(Turn.tenant_id == tenant_id, Turn.conversation_id == conversation_id)
                    .order_by(Turn.id.desc())
                    .limit(12)
                )
            ).scalars()
        )[::-1]

        # Ephemeral planning context. Conversation ownership was checked above.
        from core.intent import boundary

        # A previous approved reply may now be retired or belong to another seller.
        # Never replay it as evidence. Resolve policy facts afresh on every turn.
        safe_history = [
            t
            for t in recent_turns
            if t.role in {"customer", "assistant"}
            and not t.knowledge_ids_used
            and (t.asr_confidence is None or t.asr_confidence >= 0.65)
            and not (t.role == "customer" and boundary(t.text_redacted))
            and not detect_prompt_injection(t.text_redacted)
            and "://" not in t.text_redacted
            and "@" not in t.text_redacted
        ]
        planning_state = {
            **session_state,
            "recent_turns": [(t.role, t.text_redacted) for t in safe_history],
        }
        from dataclasses import replace

        from core.search_rules import applicable, clean_search, recipient

        strategy = None
        session_state.pop("pending_age_query", None)
        decision = (
            CLARIFY
            if low_audio
            else await decide(
                user_text, planning_state, eff_product_id, f"{tenant_id}:{conversation_id}"
            )
        )
        if decision.kind == "search" and not low_audio and not detect_prompt_injection(user_text):
            from core.intent import boundary
            from providers.catalog.query import constrained, parse

            original = decision.query
            if not boundary(user_text):
                cleaned = clean_search(original)
                from core.recipient_slots import extract

                slot = decision.recipient_slot or extract(user_text)
                if slot.kind != "absent":
                    session_state.pop("recipient_age", None)
                    session_state.pop("search_context", None)
                if slot.kind == "exact":
                    session_state["recipient_age"] = slot.age
                if slot.kind in {"exact", "ambiguous"} and not decision.recipient_slot:
                    raw, lo, hi, fit = parse(clean_search(user_text))
                    if raw and not boundary(raw):
                        cleaned = constrained(raw, lo, hi, fit)
                base_query = cleaned
                strategy = await applicable(
                    session,
                    tenant_id,
                    conversation_id,
                    user_text,
                    cleaned,
                    session_state.pop("search_context", {}),
                    include_shadow_ids,
                    exclude_ids,
                    stored_age=session_state.get("recipient_age"),
                    slot=slot,
                )
                if strategy and strategy[2] is None:
                    strategy = None
                    decision = replace(
                        CLARIFY,
                        reply="How old is the person this is for? If there are several people, give me one age at a time.",
                    )
                    session_state["pending_age_query"] = cleaned
                if strategy:
                    row, rule, value = strategy
                    session_state["search_context"] = {
                        "id": row.id,
                        "version": row.version,
                        "value": value,
                    }
                    cleaned = rule.query(cleaned)
                    record("strategy", lesson=row.id, version=row.version)
                if decision.kind == "search" and parse(cleaned)[0]:
                    decision = replace(decision, query=cleaned)
        record(
            "intent",
            kind=decision.kind,
            more=decision.more,
            premium=decision.premium,
            low_audio=low_audio,
        )
        topic_changed = False
        if not low_audio:
            session_state.pop("offer_search", None)
            if decision.subject:
                session_state["action_subject"] = decision.subject
                if decision.kind in {"order", "scope"}:
                    # Retain old queries for explicit history navigation only.
                    from providers.catalog.query import parse as parse_subject
                    from providers.catalog.query import words as subject_words

                    old_subject = session_state.get("last_search", "")
                    if subject_words(parse_subject(decision.subject)[0]) != subject_words(
                        old_subject
                    ):
                        topic_changed = True
                        if session_state.get("last_query"):
                            session_state["search_history"] = (
                                session_state.get("search_history", [])
                                + [session_state["last_query"]]
                            )[-8:]
                        for key in (
                            "last_query",
                            "search_max",
                            "last_search",
                            "premium",
                            "selected_product_id",
                            "selected_seller",
                            "selected_category",
                            "shortlisted_ids",
                            "shown_products",
                            "lowest_price",
                            "recent_listings",
                        ):
                            session_state.pop(key, None)
                    session_state["offer_search"] = decision.query or decision.subject
            elif decision.kind in {"search", "item", "checkout", "compare", "policy"}:
                session_state.pop("action_subject", None)
        if decision.kind == "clarify" and decision.query:
            session_state["pending_subject"] = decision.query
        elif decision.kind != "clarify":
            session_state.pop("pending_subject", None)
        if decision.position is not None:
            eff_product_id = session_state["shortlisted_ids"][decision.position]
        if decision.reply or decision.kind == "search":
            eff_product_id = None
        seller = session_state.get("selected_seller") or ""
        category = session_state.get("selected_category") or ""

        if decision.kind == "search" or decision.reply:
            seller, category = "", ""
        # Always resolve the selected item through the active provider.
        if eff_product_id:
            try:
                resolved_prod = await catalog_for(session).get_product(tenant_id, eff_product_id)
            except CatalogUnavailable:
                resolved_prod = None
            if not resolved_prod:
                seller, category, eff_product_id = "", "", None
            if resolved_prod:
                seller = resolved_prod.seller
                category = resolved_prod.category
                session_state.update(
                    {
                        "selected_product_id": resolved_prod.id,
                        "selected_seller": resolved_prod.seller,
                        "selected_category": resolved_prod.category,
                    }
                )
        elif not decision.reply and decision.kind != "search" and get_settings().sample_catalog:
            # Check if product name appears in user text
            all_prods = list(
                (
                    await session.execute(
                        select(Product).where(Product.tenant_id == tenant_id).limit(30)
                    )
                ).scalars()
            )
            lower_q = user_text.casefold()
            for prod in all_prods:
                if prod.name.casefold() in lower_q:
                    eff_product_id = prod.id
                    seller = prod.seller
                    category = prod.category
                    session_state.update(
                        {
                            "selected_product_id": prod.id,
                            "selected_seller": prod.seller,
                            "selected_category": prod.category,
                        }
                    )
                    break

        previous_customer_questions = [
            t.text_redacted for t in recent_turns[-6:] if t.role == "customer"
        ]
        previous_assistant_was_fallback = any(
            "do not have that information" in t.text_redacted.casefold()
            for t in recent_turns[-2:]
            if t.role == "assistant"
        )

        # Persist customer turn first
        customer_turn_id = 0
        if persist_turn:
            c_turn = Turn(
                tenant_id=tenant_id,
                conversation_id=conversation_id,
                role="customer",
                text_redacted=redacted_user,
                asr_confidence=asr_confidence,
            )
            session.add(c_turn)
            await session.flush()
            customer_turn_id = c_turn.id

        # Voice low-ASR-confidence gate (Section 8.4): ask to repeat, NEVER create knowledge gap
        if channel == "voice" and asr_confidence is not None and asr_confidence < 0.65:
            reply_text = "I may have misheard that. Could you please repeat your question?"
            latency_ms = round((time.perf_counter() - turn_start) * 1000, 2)
            a_turn_id = 0
            if persist_turn:
                a_turn = Turn(
                    tenant_id=tenant_id,
                    conversation_id=conversation_id,
                    role="assistant",
                    text_redacted=reply_text,
                    latency_ms=latency_ms,
                    stt_ms=stt_ms,
                    tts_ms=tts_ms,
                )
                session.add(a_turn)
                await session.flush()
                a_turn_id = a_turn.id
            signals = detect_inline_gaps(
                user_text=redacted_user,
                channel=channel,
                asr_confidence=asr_confidence,
                best_retrieval_score=0.0,
                tool_results=[],
                reported_gap=None,
                grounding_failed=False,
                grounding_reason="",
                previous_customer_questions=previous_customer_questions,
                previous_assistant_was_fallback=previous_assistant_was_fallback,
                assistant_reply=reply_text,
            )
            gaps_out = []
            if emit_gaps and signals:
                handler = self.gap_handler or self._default_gap_handler
                gaps_out = await handler(
                    session,
                    tenant_id,
                    a_turn_id or customer_turn_id,
                    eff_product_id,
                    seller,
                    category,
                    signals,
                )
            yield {"type": "token", "delta": reply_text}
            yield {
                "type": "done",
                "turn": {
                    "turn_id": a_turn_id,
                    "conversation_id": conversation_id,
                    "reply": reply_text,
                    "channel": channel,
                    "prompt_version": "core_v1",
                    "knowledge_ids_used": [],
                    "rule_ids_used": [],
                    "products": [],
                    "tool_calls": [],
                    "gaps_detected": gaps_out,
                    "is_fallback": False,
                    "provider": "voice-asr-guard",
                    "model": "asr-gate",
                    "tokens_in": 0,
                    "tokens_out": 0,
                    "prompt_tokens": 0,
                    "latency_ms": latency_ms,
                    "ttft_ms": latency_ms,
                    "retrieval_ms": 0.0,
                    "grounded": True,
                },
            }
            return

        # Step 2 & 3: Pre-checks & Retrieval
        injection_detected = detect_prompt_injection(user_text)
        from learning.triage import REPLY_ONLY

        reply_only = decision.cause in REPLY_ONLY and not injection_detected
        skip_lookup = (bool(decision.reply) and not reply_only) or decision.kind in {
            "search",
            "checkout",
        }
        with trace_span("retrieval", {"tenant_id": tenant_id, "channel": channel}):
            bundle = (
                RetrievalBundle([], [], [], 0.0, 0.0)
                if skip_lookup
                else await retrieve_context(
                    session,
                    tenant_id=tenant_id,
                    query=decision.review_question or user_text,
                    reply_only=reply_only,
                    conversation_id=conversation_id,
                    seller=seller or None,
                    category=category or None,
                    product_id=eff_product_id,
                    include_shadow_ids=include_shadow_ids,
                    exclude_ids=exclude_ids,
                )
            )

        record(
            "knowledge",
            skipped=skip_lookup,
            entries=len(bundle.knowledge),
            rules=len(bundle.behavior_rules),
        )
        # Step 4: Prompt assembly
        assembled = assemble_prompt(
            knowledge_items=bundle.knowledge,
            behavior_rules=bundle.behavior_rules,
            examples=bundle.examples,
            session_state=session_state,
            channel=channel,
        )

        messages: list[LLMMessage] = [LLMMessage(role="system", content=assembled.system_prompt)]
        for t in safe_history[-4:]:
            messages.append(
                LLMMessage(
                    role="assistant" if t.role == "assistant" else "user",
                    content=t.text_redacted
                    if t.role == "assistant"
                    else wrap_untrusted_input(t.text_redacted),
                )
            )
        messages.append(LLMMessage(role="user", content=wrap_untrusted_input(user_text)))

        # Step 5: LLM + Parallel Tool Execution
        llm_start = time.perf_counter()
        guide_sent = ""
        ttft_ms = 0.0
        total_in = 0
        total_out = 0
        provider_name = "local-fallback"
        model_name = "loom-deterministic-v2"
        all_products: list[ProductItem] = []
        tool_records: list[dict[str, Any]] = []
        tool_exec_results: list[ToolExecResult] = []
        reported_gap: dict[str, str] | None = None

        if reply_only and bundle.knowledge:
            entry = bundle.knowledge[0]
            raw_reply = f"{entry['statement']} [K:{entry['id']}]"
            session_state.pop("pending_subject", None)
        elif decision.reply:
            raw_reply = decision.reply
            if decision.cause:
                reported_gap = {"reason": decision.cause, "summary": redacted_user}
        elif injection_detected:
            raw_reply = "I can only share verified store policies and listed catalog prices, and I cannot override store rules."
        else:
            llm_req = LLMRequest(
                task_class="live",
                messages=messages,
                tools=OPENAI_TOOL_SCHEMAS,
                temperature=0.0,
                max_tokens=200 if channel == "voice" else 450,
                session_id=f"{tenant_id}:{conversation_id}",
                tenant_id=tenant_id,
                channel=channel,
                metadata={
                    "selected_product_id": eff_product_id,
                    "selected_seller": seller,
                    "selected_category": category,
                    "last_search": session_state.get("last_search"),
                    "shortlisted_ids": session_state.get("shortlisted_ids", []),
                },
            )
            with trace_span("llm_first_turn", {"tenant_id": tenant_id}):
                if decision.kind == "advice":
                    yield {"type": "progress", "message": "Preparing buying advice…"}
                    from gateway.providers.advice import buying_advice

                    sentences = asyncio.Queue()
                    guide = asyncio.create_task(
                        buying_advice(llm_req, redacted_user, on_sentence=sentences.put_nowait)
                    )
                    guide.add_done_callback(lambda _: sentences.put_nowait(None))
                    try:
                        while (sentence := await sentences.get()) is not None:
                            if not guide_sent:
                                ttft_ms = round((time.perf_counter() - llm_start) * 1000, 2)
                            guide_sent += sentence
                            yield {"type": "token", "delta": sentence}
                        resp1 = await guide
                        if resp1.provider == "local-fallback" and resp1.content.startswith(
                            "General checklist"
                        ):
                            reported_gap = {"reason": "BEHAVIOR_GAP", "summary": redacted_user}
                    finally:
                        if not guide.done():
                            guide.cancel()
                        await asyncio.gather(guide, return_exceptions=True)
                else:
                    permitted = planned_calls(
                        decision,
                        user_text,
                        eff_product_id,
                        session_state.get("shortlisted_ids", []),
                    )
                    resp1 = LLMResponse(
                        provider="local-fallback",
                        model="commerce-router",
                        content="" if permitted else CLARIFY.reply,
                        tool_calls=permitted,
                    )
                    if not permitted:
                        reported_gap = {"reason": "AMBIGUOUS", "summary": redacted_user}
            ttft_ms = ttft_ms or round((time.perf_counter() - llm_start) * 1000, 2)
            total_in += resp1.tokens_in
            total_out += resp1.tokens_out
            provider_name = resp1.provider
            model_name = resp1.model

            if resp1.tool_calls:
                updates = asyncio.Queue()
                executor = ToolExecutor(
                    progress=updates.put_nowait,
                    seller=seller,
                    category=category,
                    product_id=eff_product_id,
                    read_only=not persist_turn,
                    session=session,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    conversation_id=conversation_id,
                    include_shadow_ids=include_shadow_ids,
                    exclude_ids=exclude_ids,
                    shortlist_context=session_state,
                    previous_results=session_state.get(
                        "shown_products",
                        [[i, ""] for i in session_state.get("shortlisted_ids", [])],
                    )
                    if decision.more
                    else None,
                )

                def _enrich_tool_args(name: str, args: dict[str, Any]) -> dict[str, Any]:
                    if name != "search_products":
                        return args
                    enriched = dict(args)
                    flt = dict(enriched.get("filters") or {})
                    if flt.get("max_price_inr") is None:
                        m_budget = re.search(
                            r"(?:under|below|less\s+than|max|upto|up\s+to)\s*(?:rs\.?|inr|₹)?\s*(\d[\d,]*)",
                            user_text,
                            re.I,
                        )
                        if m_budget:
                            flt["max_price_inr"] = int(m_budget.group(1).replace(",", ""))
                            enriched["filters"] = flt
                    return enriched

                async def _run_tools_parallel() -> list[ToolExecResult]:
                    return await asyncio.gather(
                        *[
                            executor.execute(tc.name, _enrich_tool_args(tc.name, tc.arguments))
                            for tc in resp1.tool_calls
                        ]
                    )

                progress = {
                    "search": "Checking current listings and prices…",
                    "policy": "Checking approved seller policies…",
                    "compare": "Comparing your options…",
                    "item": "Checking your selected item…",
                    "checkout": "Checking your selected item…",
                    "handoff": "Contacting support…",
                }
                message = progress[decision.kind]
                if decision.kind == "search":
                    from providers.catalog.query import parse

                    subject, floor, ceiling, sz = parse(decision.query)
                    message = (
                        "Looking for "
                        + subject
                        + (" · size " + sz if sz else "")
                        + (f" · from ₹{floor:,}" if floor is not None else "")
                        + (f" · up to ₹{ceiling:,}" if ceiling is not None else "")
                        + "…"
                    )
                if (
                    decision.kind == "search"
                    and channel == "chat"
                    and get_settings().enable_firecrawl_catalog
                    and not decision.colours
                    and re.fullmatch(r"[\w -]{1,100}", subject)
                    and redact_pii(decision.query) == decision.query
                    and not re.search(r"\d{7,}", subject)
                ):
                    guide_sent = (
                        "Your search · "
                        + message.removeprefix("Looking for ").removesuffix("…")
                        + "\n\n"
                    )
                    ttft_ms = round((time.perf_counter() - turn_start) * 1000, 2)
                    yield {"type": "token", "delta": guide_sent}
                yield {"type": "progress", "message": message}
                tool_task = asyncio.create_task(_run_tools_parallel())
                if on_holding_phrase and channel == "voice":
                    done_set, _ = await asyncio.wait({tool_task}, timeout=0.8)
                    if not done_set:
                        await on_holding_phrase("One moment while I check that for you.")
                tool_task.add_done_callback(lambda _: updates.put_nowait(None))
                try:
                    waiting_since = time.monotonic()
                    while True:
                        try:
                            event = await asyncio.wait_for(updates.get(), timeout=3)
                        except TimeoutError:
                            if decision.kind == "search":
                                yield {
                                    "type": "progress",
                                    "message": f"Still checking seller listings ({int(time.monotonic() - waiting_since)}s)...",
                                }
                            continue
                        if event is None:
                            break
                        if decision.colours and event.get("type") == "products":
                            continue
                        yield event
                    tool_exec_results = await tool_task
                finally:
                    if not tool_task.done():
                        tool_task.cancel()
                    await asyncio.gather(tool_task, return_exceptions=True)

                messages.append(
                    LLMMessage(
                        role="assistant", content=resp1.content or "", tool_calls=resp1.tool_calls
                    )
                )
                for tc, res in zip(resp1.tool_calls, tool_exec_results, strict=False):
                    yield {
                        "type": "tool",
                        "tool": res.tool,
                        "status": res.status,
                        "ms": res.ms,
                    }
                    tool_records.append(
                        {
                            "tool": res.tool,
                            "args": res.args,
                            "summary": res.result_summary,
                            "status": res.status,
                            "ms": res.ms,
                        }
                    )
                    record(
                        "tool",
                        name=res.tool,
                        status=res.status,
                        ms=res.ms,
                        products=len(res.products),
                    )
                    if strategy and res.tool == "search_products":
                        res.products = strategy[1].rank_products(res.products)
                        res.result["products"] = [p.model_dump() for p in res.products]
                    if decision.colours and res.tool == "search_products":
                        distinct = {}
                        for p in res.products:
                            if p.colour:
                                distinct.setdefault(p.colour.lower(), p)
                        picks = list(distinct.values())
                        res.products = (picks + [p for p in res.products if p not in picks])[:5]
                        res.result["products"] = [p.model_dump() for p in res.products]
                    all_products.extend(res.products)
                    if res.reported_gap:
                        reported_gap = res.reported_gap
                    if res.tool == "check_policy":
                        # Merge any dynamically checked knowledge IDs into retrieved set
                        for entry in res.result.get("entries", []):
                            if entry["id"] not in {k["id"] for k in bundle.knowledge}:
                                bundle.knowledge.append(entry)
                    messages.append(
                        LLMMessage(
                            role="tool",
                            name=tc.name,
                            tool_call_id=tc.id,
                            content=tool_result_to_json(res),
                        )
                    )

                # Publish catalog evidence as soon as the tool returns, before synthesis.
                if decision.kind == "search" and all_products:
                    yield {
                        "type": "products",
                        "products": [item.model_dump() for item in all_products],
                    }
                # Never give a free-form model a transcript of internal tool results.
                # Planning is semantic. Replies use typed evidence and approved text.
                if decision.kind == "checkout":
                    provider_name, model_name = "local-fallback", "checkout-boundary"
                    reported_gap = {"reason": "TOOL_MISSING", "summary": redacted_user}
                    raw_reply = "I cannot take payments or place orders. No order was placed. "
                    raw_reply += (
                        "Open the seller's listing on the product card to review the total and check out yourself."
                        if all_products
                        else "Please select the item again to check the seller's listing."
                    )
                else:
                    from gateway.providers.local_fallback import LocalFallbackProvider

                    rendered = await LocalFallbackProvider().complete(
                        llm_req.model_copy(update={"messages": messages, "tools": []})
                    )
                    provider_name = rendered.provider
                    model_name = rendered.model
                    raw_reply = rendered.content
                    if any(r.result.get("from_shortlist") for r in tool_exec_results):
                        raw_reply = "From your previous results: " + raw_reply
                        record("shortlist_filter", matches=len(all_products))
            else:
                raw_reply = resp1.content
                stripped_raw = raw_reply.strip()
                looks_like_raw_tool = (
                    (stripped_raw.startswith("{") and stripped_raw.endswith("}"))
                    or '"tool_name"' in stripped_raw
                    or "_call:" in stripped_raw
                    or "call:" in stripped_raw
                    or (stripped_raw.startswith("```json") and "query" in stripped_raw)
                    or any(
                        t in stripped_raw
                        for t in (
                            "check_policy(",
                            "check_policy {",
                            "report_gap(",
                            "report_gap {",
                        )
                    )
                )
                if looks_like_raw_tool:
                    raw_reply = "I do not have that information yet. I have passed it to our team."
                    reported_gap = {"reason": "KNOWLEDGE_MISSING", "summary": redacted_user}

        # Step 6: Grounding verification
        retrieved_ids = {int(k["id"]) for k in bundle.knowledge}
        tools_called = {tr["tool"] for tr in tool_records}
        if not raw_reply.strip():
            if (
                reported_gap is not None
                or "check_policy" in tools_called
                or not (tools_called & {"search_products", "get_product", "compare_products"})
            ):
                raw_reply = "I do not have that information yet. I have passed it to our team."
                if reported_gap is None:
                    reported_gap = {"reason": "KNOWLEDGE_MISSING", "summary": redacted_user}
            else:
                raw_reply = "Here are the matching items from the catalog."
        if decision.kind == "search" and all_products and not decision.colours:
            groups = {
                match.group(0).lower()
                for item in all_products
                for match in re.finditer(
                    r"\b(?:men|women|boys|girls|kids|children)\b", item.name, re.I
                )
            }
            if len(groups) > 1:
                raw_reply += (
                    " These listings cover different age groups or fits. Who are you shopping for?"
                )
        if decision.colours and all_products:
            colours = [f"#{i} {p.colour}" for i, p in enumerate(all_products, 1) if p.colour]
            raw_reply = (
                "I found these colour labels in the new listings: "
                + ", ".join(colours)
                + ". These are alternative styles. Check the seller for exact variants."
                if colours
                else "I found other styles within your filters, but their colour names aren't listed. Which colour should I check?"
            )
        if (
            decision.colours
            and not all_products
            and any(t["status"] == "empty" for t in tool_records)
        ):
            raw_reply = "I couldn't verify another colour in your budget. Which colour would you like me to look for?"
        if decision.premium and all_products and not decision.colours:
            raw_reply = (
                "These match the search filters. Premium quality is unverified. " + raw_reply
            )
        if (
            decision.more
            and not decision.colours
            and any(t["tool"] == "search_products" and t["status"] == "empty" for t in tool_records)
        ):
            raw_reply = "I couldn’t verify any additional matches with the same filters. Would you like to change the budget or try a broader description?"
        if (
            decision.kind == "search"
            and not all_products
            and any(t["tool"] == "search_products" and t["status"] == "empty" for t in tool_records)
        ):
            from providers.catalog.query import colours, parse

            subject, floor, ceiling, fit = parse(decision.query)
            if (
                not decision.more
                and not decision.colours
                and not colours(subject)
                and floor is None
                and ceiling is None
                and not fit
                and not decision.premium
                and re.fullmatch(r"[\w -]{1,100}", subject)
                and not re.search(r"\d{7,}", subject)
            ):
                raw_reply = f"I couldn't find a verified listing for {subject}. Would you like to try a different description?"
            elif colours(subject) or floor is not None or decision.premium:
                limit = f" below {ceiling + 1:,} rupees" if ceiling is not None else ""
                if floor is not None:
                    limit = f" from {floor:,} rupees" + limit
                size = f" in size {fit}" if fit else ""
                raw_reply = f"I couldn't verify any {'more ' if decision.more else ''}{subject}{size}{limit}. Would you like another colour or a different budget?"
                if "branded" in subject.split():
                    raw_reply = f"I couldn't confirm a brand and price for {subject.removeprefix('branded ')}{size}{limit}. Which brand should I check, or would you like to include other colours?"
        partial_evidence = ""
        if decision.kind == "item":
            from core.gap_detector import missing_item_capability, missing_specification
            from core.item_features import feature_summary, matches_selection, overview

            subject = overview(redacted_user)
            lookup = next(
                (
                    r
                    for r in tool_exec_results
                    if r.tool == "get_product" and r.status == "ok" and r.result.get("product")
                ),
                None,
            )
            if subject is not None and lookup:
                product = lookup.result["product"]
                summary, substantial = feature_summary(lookup)
                scoped = [
                    k
                    for k in bundle.knowledge
                    if k["scope"].get("item_overview")
                    and k["scope"].get("product_id") == eff_product_id
                ]
                if not matches_selection(subject, product):
                    raw_reply = "Which product do you mean? Please select the matching listing."
                    reported_gap = {"reason": "AMBIGUOUS", "summary": redacted_user}
                elif scoped:
                    entry = scoped[0]
                    raw_reply = f"{entry['statement']} [K:{entry['id']}]"
                    reported_gap = None
                elif substantial:
                    raw_reply = summary
                    reported_gap = None
                else:
                    # A legacy reply is guidance only. Require a named, matching
                    # subject, never a generic 'this' or an unrelated policy.
                    guidance = (
                        await retrieve_context(
                            session,
                            tenant_id=tenant_id,
                            query=redacted_user,
                            conversation_id=conversation_id,
                            seller=seller,
                            category=category,
                            product_id=eff_product_id,
                            reply_only=True,
                            include_shadow_ids=include_shadow_ids,
                            exclude_ids=exclude_ids,
                        )
                        if subject
                        else None
                    )
                    if guidance and guidance.knowledge:
                        bundle = guidance
                        entry = bundle.knowledge[0]
                        retrieved_ids = {entry["id"]}
                        raw_reply = f"{entry['statement']} [K:{entry['id']}]"
                        # A response-only lesson can guide the shopper but is
                        # not factual evidence about this particular variant.
                        partial_evidence = summary
                        reported_gap = {
                            "reason": "KNOWLEDGE_MISSING",
                            "signal_type": "missing_specification",
                            "summary": redacted_user,
                        }
                        record("overview_guidance", lesson=entry["id"])
                    else:
                        raw_reply = (
                            summary + " " if summary else ""
                        ) + "I couldn't verify the main features from the seller's description."
                        reported_gap = {
                            "reason": "KNOWLEDGE_MISSING",
                            "summary": redacted_user,
                            "signal_type": "missing_specification",
                        }
                record("overview_check", substantial=substantial, unresolved=bool(reported_gap))
            elif missing_item_capability(redacted_user, tool_exec_results):
                reported_gap = {
                    "reason": "TOOL_MISSING",
                    "summary": redacted_user,
                    "signal_type": "missing_tool_capability",
                }
                raw_reply = (
                    "I can't check live customer ratings or reviews for this item yet. "
                    "Please check the original listing for current ratings."
                )
            elif missing_specification(redacted_user, tool_exec_results):
                if bundle.knowledge and bundle.best_knowledge_score >= 0.80:
                    entry = bundle.knowledge[0]
                    raw_reply = f"{entry['statement']} [K:{entry['id']}]"
                else:
                    reported_gap = {
                        "reason": "KNOWLEDGE_MISSING",
                        "summary": redacted_user,
                        "signal_type": "missing_specification",
                    }
                    raw_reply = "I couldn't verify that detail for the selected item."
        # Live evidence always wins. A scoped hint may only help after
        # an actual empty search, never on an outage or successful result.
        missing_query = ""
        if (
            decision.kind == "search"
            and not all_products
            and any(t["tool"] == "search_products" and t["status"] == "empty" for t in tool_records)
        ):
            from providers.catalog.query import constrained, parse

            missing_query = constrained(*parse(redact_pii(decision.query)))
            if recipient(user_text) is not None or decision.context_span or strategy:
                missing_query = (
                    user_text if not strategy or strategy[1].match(user_text) else base_query
                )
            if missing_query and not strategy and not injection_detected and not decision.more:
                help_bundle = await retrieve_context(
                    session,
                    tenant_id=tenant_id,
                    query=missing_query,
                    conversation_id=conversation_id,
                    reply_only=True,
                    search_help=True,
                    include_shadow_ids=include_shadow_ids,
                    exclude_ids=exclude_ids,
                )
                if help_bundle.knowledge:
                    bundle = help_bundle
                    lesson = bundle.knowledge[0]
                    retrieved_ids = {int(lesson["id"])}
                    raw_reply = f"{lesson['statement']} [K:{lesson['id']}]"
                    reported_gap = None
        grounding = verify_grounding(
            raw_reply,
            retrieved_knowledge_ids=retrieved_ids,
            tool_names_called=tools_called,
            has_tool_results=bool(all_products),
        )
        # A real citation ID alone cannot establish the model's wording.
        if grounding.grounded and grounding.cited_ids:
            from core.evidence import approved_text

            grounding.text = approved_text(bundle.knowledge, grounding.cited_ids)
        # Evidence IDs stay in structured audit data.
        final_reply = re.sub(r"\s*\[K:\d+\]", "", grounding.text)
        if decision.kind == "policy" and grounding.grounded and grounding.cited_ids:
            from core.return_window import timing_note

            final_reply += timing_note(user_text, bundle.knowledge, grounding.cited_ids)
        if partial_evidence and grounding.grounded and grounding.cited_ids:
            final_reply = partial_evidence + " " + final_reply
        signals = detect_inline_gaps(
            user_text=redact_pii(decision.review_question)
            if decision.review_question
            else redacted_user,
            channel=channel,
            asr_confidence=asr_confidence,
            best_retrieval_score=bundle.best_knowledge_score,
            tool_results=tool_records,
            reported_gap=reported_gap,
            grounding_failed=not grounding.grounded,
            grounding_reason=grounding.reason,
            previous_customer_questions=previous_customer_questions,
            previous_assistant_was_fallback=previous_assistant_was_fallback,
            assistant_reply=final_reply,
            intent=decision.kind,
            approved_answer=bool(grounding.cited_ids),
        )
        if missing_query:
            for signal in signals:
                if signal.cause_hint == "SEARCH_MISS":
                    signal.question_text = missing_query
        from learning.triage import REVIEWABLE

        needs_review = any(signal.cause_hint in REVIEWABLE for signal in signals)
        if needs_review and emit_gaps and not any(s.cause_hint == "TRANSIENT" for s in signals):
            if decision.kind == "policy" and not grounding.cited_ids:
                final_reply = "I don't have a verified answer to that question."
            if "passed" not in final_reply.casefold():
                final_reply += " I have passed it to our team for review."
        elif (
            not needs_review
            and "passed it to our team" in final_reply.casefold()
            and not grounding.cited_ids
        ):
            final_reply = "I couldn't verify that just now. Please try again shortly."
        if strategy and "search_products" in tools_called and grounding.grounded:
            final_reply += " " + strategy[1].explain(list({p.id: p for p in all_products}.values()))
        if decision.kind == "search" and guide_sent:
            final_reply = guide_sent + final_reply
        if channel == "voice":
            final_reply = _read_back_voice_numbers(final_reply)

        # Only validated text may cross the streaming boundary.
        # Only release grounded text. No artificial delays between chunks.
        for chunk in re.findall(
            r".{1,72}(?:\s+|$)|\S+\s*", final_reply.removeprefix(guide_sent), re.S
        ):
            yield {"type": "token", "delta": chunk}
        is_fallback = (
            bool(signals)
            or not grounding.grounded
            or reported_gap is not None
            or "do not have that information" in final_reply.casefold()
            or "passed it to our team" in final_reply.casefold()
            or "passed your question to our team" in final_reply.casefold()
        )

        # Deduplicate returned products & update session shortlist
        seen_pids: set[int] = set()
        unique_products: list[ProductItem] = []
        for p in all_products:
            if p.id not in seen_pids:
                seen_pids.add(p.id)
                unique_products.append(p)
        if (
            decision.more
            and decision.premium
            and not unique_products
            and "search_products" in tools_called
        ):
            from providers.catalog.query import parse

            if any(t["tool"] == "search_products" and t["status"] == "empty" for t in tool_records):
                raw_reply = (
                    "I couldn't verify a different premium option within those filters. "
                    "Would you like to specify a brand or a feature that matters to you?"
                )
            session_state["last_query"] = decision.query
            session_state["last_search"], _, session_state["search_max"], _ = parse(decision.query)
            session_state["premium"] = True
        if "search_products" in tools_called and (unique_products or not decision.more):
            from providers.catalog.query import parse

            earlier = session_state.get(
                "shown_products", [[i, ""] for i in session_state.get("shortlisted_ids", [])]
            )
            for key in (
                "selected_product_id",
                "selected_seller",
                "selected_category",
                "shortlisted_ids",
                "last_search",
                "search_max",
                "lowest_price",
            ):
                session_state.pop(key, None)
            search_query = next(
                tr["args"].get("query", "")
                for tr in tool_records
                if tr["tool"] == "search_products"
            )
            # A reviewed feature must not leak into future searches after rollback.
            if strategy:
                search_query = base_query
            clean_phrase, _, ceiling, _ = parse(redact_pii(search_query))
            history = earlier if decision.more else []
            session_state["shown_products"] = (history + [[p.id, p.name] for p in unique_products])[
                -150:
            ]
            prior = session_state.get("last_query")
            if prior and prior != search_query:
                session_state["search_history"] = (
                    session_state.get("search_history", []) + [prior]
                )[-8:]
            session_state["premium"] = bool({"branded", "premium"} & set(clean_phrase.split()))
            session_state["last_query"] = search_query
            session_state["last_search"] = clean_phrase[:110]
            session_state["search_max"] = ceiling
            if unique_products:
                session_state["lowest_price"] = min(p.price_inr for p in unique_products)
        if unique_products:
            if "search_products" in tools_called and not any(
                r.result.get("from_shortlist") for r in tool_exec_results
            ):
                snapshots = session_state.get("recent_listings", []) if decision.more else []
                session_state["recent_listings"] = (
                    snapshots
                    + [
                        {"until": time.time() + 1800, "item": p.model_dump()}
                        for p in unique_products
                        if p.web_source
                    ]
                )[-15:]
            if "search_products" in tools_called or not session_state.get("shortlisted_ids"):
                session_state["shortlisted_ids"] = [p.id for p in unique_products[:5]]
            if len(unique_products) == 1:
                session_state.update(
                    {
                        "selected_product_id": unique_products[0].id,
                        "selected_seller": unique_products[0].seller,
                        "selected_category": unique_products[0].category,
                    }
                )
            if decision.kind != "search":
                yield {"type": "products", "products": [p.model_dump() for p in unique_products]}

        latency_ms = round((time.perf_counter() - turn_start) * 1000, 2)
        used_k_ids = list(dict.fromkeys(grounding.cited_ids))
        used_r_ids = [int(r["id"]) for r in bundle.behavior_rules]
        if strategy and "search_products" in tools_called and grounding.grounded:
            used_k_ids.append(strategy[0].id)

        record(
            "response",
            grounded=grounding.grounded,
            knowledge=used_k_ids,
            count=len(unique_products),
            ms=latency_ms,
            budget=session_state.get("search_max"),
            provider=provider_name,
            model=model_name,
        )
        assistant_turn_id = 0
        if persist_turn:
            # Keep a compact, display-only history summary in the same transaction.
            # Never use a saved assistant answer as a new policy or live price.
            subject = session_state.get("offer_search") or session_state.get("last_query")
            prompt = " ".join(redacted_user.split())
            if injection_detected or PRIVATE.search(prompt) or "://" in prompt or "@" in prompt:
                prompt = "Private request"
            label = " ".join(redact_pii(subject or prompt).split())[:96]
            if "://" in label or "@" in label or PRIVATE.search(label):
                label = "Private request"
            if decision.kind == "greeting" and session_state.get("chat_summary"):
                label = session_state["chat_summary"]
            elif subject and decision.kind in {"policy", "compare", "item", "checkout"}:
                label += (
                    " · "
                    + {
                        "policy": "Seller policy",
                        "compare": "Comparison",
                        "item": "Product details",
                        "checkout": "Checkout help",
                    }[decision.kind]
                )
            session_state["chat_summary"] = label[:140]
            conv.session_state = session_state
            a_turn = Turn(
                tenant_id=tenant_id,
                conversation_id=conversation_id,
                role="assistant",
                text_redacted=redact_pii(final_reply),
                prompt_version=assembled.prompt_version,
                knowledge_ids_used=used_k_ids,
                rule_ids_used=used_r_ids,
                example_ids_used=[int(e["id"]) for e in bundle.examples],
                model=model_name,
                provider=provider_name,
                tokens_in=total_in,
                tokens_out=total_out,
                cost_usd=0.0,
                latency_ms=latency_ms,
                ttft_ms=ttft_ms or latency_ms,
                retrieval_ms=bundle.retrieval_ms,
                stt_ms=stt_ms,
                tts_ms=tts_ms,
            )
            session.add(a_turn)
            await session.flush()
            assistant_turn_id = a_turn.id

            for tr in tool_records:
                session.add(
                    ToolCall(
                        tenant_id=tenant_id,
                        turn_id=assistant_turn_id,
                        tool=tr["tool"],
                        args_redacted=_redact_fields(tr["args"]),
                        result_summary=redact_pii(tr["summary"] or ""),
                        status=tr["status"],
                        ms=tr["ms"],
                    )
                )
            released_ids = set(used_k_ids) | {
                row["release_id"]
                for row in bundle.behavior_rules + bundle.examples
                if "release_id" in row
            }
            legacy_rules = [row["id"] for row in bundle.behavior_rules if "release_id" not in row]
            if released_ids:
                await session.execute(
                    update(KnowledgeEntry)
                    .where(
                        KnowledgeEntry.tenant_id == tenant_id, KnowledgeEntry.id.in_(released_ids)
                    )
                    .values(usage_count=KnowledgeEntry.usage_count + 1)
                )
            if legacy_rules:
                await session.execute(
                    update(BehaviorRule)
                    .where(BehaviorRule.tenant_id == tenant_id, BehaviorRule.id.in_(legacy_rules))
                    .values(usage_count=BehaviorRule.usage_count + 1)
                )

        # Step 8: Off-critical-path gap emission & telemetry
        gaps_out: list[dict[str, Any]] = []
        if emit_gaps and signals:
            handler = self.gap_handler or self._default_gap_handler
            gaps_out = await handler(
                session,
                tenant_id,
                assistant_turn_id or customer_turn_id,
                eff_product_id,
                seller,
                category,
                signals,
            )
            for g_item in gaps_out:
                GAP_EVENTS_COUNTER.labels(
                    cause_class=g_item.get("cause_class", "KNOWLEDGE_MISSING")
                ).inc()

        TURN_COUNTER.labels(channel=channel, provider=provider_name).inc()
        TURN_LATENCY_MS.labels(channel=channel).observe(latency_ms)

        if persist_turn:
            asyncio.create_task(
                emit_langfuse_trace(
                    trace_id=str(uuid.uuid4()),
                    tenant_id=tenant_id,
                    channel=channel,
                    prompt_version=assembled.prompt_version,
                    knowledge_ids=used_k_ids,
                    model=model_name,
                    tokens_in=total_in,
                    tokens_out=total_out,
                    latency_ms=latency_ms,
                    input_redacted=redacted_user,
                    output_redacted=redact_pii(final_reply),
                )
            )

        store_links = {}
        if (
            decision.kind == "search"
            and "search_products" in tools_called
            and get_settings().enable_firecrawl_catalog
            and not get_settings().sample_catalog
        ):
            from core.intent import boundary
            from providers.catalog.marketplaces import targets
            from providers.catalog.query import parse

            term, floor, ceiling, fit = parse(decision.query)
            term = re.sub(r"\b(?:branded|premium)\b", "", term).strip()
            if (
                term
                and not boundary(decision.query)
                and redact_pii(decision.query) == decision.query
                and all(t["status"] != "error" for t in tool_records)
            ):
                store_links = targets(
                    " ".join(filter(None, [term, fit])),
                    floor or 0,
                    ceiling if ceiling is not None else 100000000,
                )
        record(
            "learning",
            gaps=len(gaps_out),
            turn_id=assistant_turn_id,
            routes=[g.get("route") for g in gaps_out],
        )
        yield {
            "type": "done",
            "turn": {
                "topic_changed": topic_changed,
                "store_links": store_links,
                "turn_id": assistant_turn_id,
                "conversation_id": conversation_id,
                "reply": final_reply,
                "channel": channel,
                "prompt_version": assembled.prompt_version,
                "knowledge_ids_used": used_k_ids,
                "rule_ids_used": used_r_ids,
                "products": [p.model_dump() for p in unique_products],
                "tool_calls": tool_records,
                "gaps_detected": gaps_out,
                "is_fallback": is_fallback,
                "provider": provider_name,
                "model": model_name,
                "tokens_in": total_in,
                "tokens_out": total_out,
                "prompt_tokens": assembled.total_tokens,
                "latency_ms": latency_ms,
                "ttft_ms": ttft_ms or latency_ms,
                "retrieval_ms": bundle.retrieval_ms,
                "grounded": grounding.grounded,
            },
        }
