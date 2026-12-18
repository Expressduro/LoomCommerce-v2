"""Customer Edge API (/api/v1/*): strictly isolated from admin schema and admin data.

Rule (AGENTS.md & Section 3.1): Customer code MUST NEVER import admin tables or admin routes.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.deps import AuthUser, rate_limit_guard, require_customer
from apps.voice_worker.worker import RECORDING_NOTICE, process_voice_utterance
from core.browser_auth import browser_user
from core.config import get_settings
from core.db.models import Conversation, HandoffTicket, ToolCall, Turn, User
from core.db.session import get_db, get_db_context
from core.gap_detector import notify_review
from core.guardrails import redact_pii
from core.intent import PRIVATE
from core.orchestrator import AgentOrchestrator
from core.security import decode_access_token, get_rate_limiter
from providers.catalog.interface import ProductSearchFilters
from providers.catalog.retailer import catalog_for

router = APIRouter(prefix="/api/v1", tags=["customer"], dependencies=[Depends(rate_limit_guard)])


class CreateConversationRequest(BaseModel):
    channel: str = Field(default="chat", pattern=r"^(chat|voice)$")
    locale: str = Field(default="en-IN", max_length=16)
    voice_recording_consent: bool = False


class ChatStreamRequest(BaseModel):
    conversation_id: int | None = None
    message: str = Field(min_length=1, max_length=1200)
    channel: str = Field(default="chat", pattern=r"^(chat|voice)$")
    locale: str = Field(default="en-IN", max_length=16)
    selected_product_id: int | None = None
    asr_confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class FeedbackRequest(BaseModel):
    rating: str = Field(pattern=r"^(up|down)$")


class HandoffRequest(BaseModel):
    turn_id: int | None = Field(default=None, gt=0)
    conversation_id: int | None = None
    reason: str = Field(min_length=3, max_length=400)
    notify_on_answer: bool = False


@router.get("/products")
async def list_products(
    q: str = Query(default="", max_length=120),
    category: str | None = None,
    colour: str | None = None,
    max_price_inr: int | None = None,
    size_uk: int | None = None,
    limit: int = Query(default=24, ge=1, le=50),
    user: AuthUser = Depends(require_customer),
    session: AsyncSession = Depends(get_db),
):
    provider = catalog_for(session)
    if q.strip() and get_settings().enable_firecrawl_catalog:
        from core.intent import decide

        route = await decide(q, {}, None, f"{user.tenant_id}:{user.id}")
        if route.kind != "search":
            raise HTTPException(422, "Provide a product search, or use chat for other questions.")
        q = route.query
    items = await provider.search(
        user.tenant_id,
        q,
        ProductSearchFilters(
            category=category,
            colour=colour,
            max_price_inr=max_price_inr,
            size_uk=size_uk,
            limit=limit,
        ),
    )
    return {"products": [i.model_dump() for i in items]}


@router.get("/products/{product_id}")
async def get_product(
    product_id: int,
    user: AuthUser = Depends(require_customer),
    session: AsyncSession = Depends(get_db),
):
    item = await catalog_for(session).get_product(user.tenant_id, product_id)
    if not item:
        raise HTTPException(status_code=404, detail="Product not found")
    return {"product": item.model_dump()}


@router.post("/conversations")
async def create_conversation(
    body: CreateConversationRequest,
    user: AuthUser = Depends(require_customer),
    session: AsyncSession = Depends(get_db),
):
    conv = Conversation(
        tenant_id=user.tenant_id,
        user_id=user.id,
        channel=body.channel,
        locale=body.locale,
        consent_flags={"voice_recording_notice_shown": body.voice_recording_consent},
        session_state={"locale": body.locale},
    )
    session.add(conv)
    await session.commit()
    await session.refresh(conv)
    return {
        "conversation_id": conv.id,
        "channel": conv.channel,
        "locale": conv.locale,
        "recording_notice": RECORDING_NOTICE,
    }


def _history_label(text: str | None) -> str:
    label = " ".join(redact_pii(text or "Shopping conversation").split())
    if "://" in label or "@" in label or PRIVATE.search(label):
        return "Private request"
    return label[:140]


@router.get("/conversations")
async def list_conversations(
    user: AuthUser = Depends(require_customer),
    session: AsyncSession = Depends(get_db),
    before: int | None = Query(default=None, gt=0),
):
    # Page on last activity, including chat and voice, without serializing
    # private planner state or the product snapshot cache.
    owned = select(Conversation.id).where(
        Conversation.tenant_id == user.tenant_id, Conversation.user_id == user.id
    )
    activity = (
        select(
            Turn.conversation_id.label("cid"),
            func.max(Turn.id).label("latest"),
            func.count().label("messages"),
        )
        .where(Turn.tenant_id == user.tenant_id, Turn.conversation_id.in_(owned))
        .group_by(Turn.conversation_id)
        .subquery()
    )
    last_question = (
        select(Turn.text_redacted)
        .where(
            Turn.conversation_id == Conversation.id,
            Turn.tenant_id == user.tenant_id,
            Turn.role == "customer",
        )
        .order_by(Turn.id.desc())
        .limit(1)
        .correlate(Conversation)
        .scalar_subquery()
    )
    stmt = (
        select(
            Conversation.id,
            Conversation.channel,
            Conversation.locale,
            Conversation.started_at,
            func.coalesce(
                Conversation.session_state["chat_summary"].as_string(),
                Conversation.session_state["offer_search"].as_string(),
                Conversation.session_state["last_query"].as_string(),
            ),
            activity.c.latest,
            activity.c.messages,
            Turn.created_at,
            last_question,
        )
        .join(activity, activity.c.cid == Conversation.id)
        .join(Turn, Turn.id == activity.c.latest)
        .where(
            Conversation.tenant_id == user.tenant_id,
            Conversation.user_id == user.id,
            Turn.tenant_id == user.tenant_id,
        )
    )
    if before is not None:
        stmt = stmt.where(activity.c.latest < before)
    rows = (await session.execute(stmt.order_by(activity.c.latest.desc()).limit(21))).all()
    return {
        "conversations": [
            dict(
                id=cid,
                channel=channel,
                locale=locale,
                started_at=started.isoformat(),
                updated_at=updated.isoformat(),
                messages=count,
                summary=_history_label(summary or question),
            )
            for cid, channel, locale, started, summary, latest, count, updated, question in rows[
                :20
            ]
        ],
        "next": rows[19][5] if len(rows) > 20 else None,
    }


@router.get("/conversations/{conversation_id}/turns")
async def get_conversation_turns(
    conversation_id: int,
    user: AuthUser = Depends(require_customer),
    session: AsyncSession = Depends(get_db),
):
    conv = (
        await session.execute(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.tenant_id == user.tenant_id,
                Conversation.user_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    turns = list(
        (
            await session.execute(
                select(Turn)
                .where(Turn.tenant_id == user.tenant_id, Turn.conversation_id == conversation_id)
                .order_by(Turn.id.asc())
            )
        ).scalars()
    )
    return {
        "conversation_id": conversation_id,
        "channel": conv.channel,
        "turns": [
            {
                "id": t.id,
                "role": t.role,
                "text": re.sub(r"\s*\[K:\d+\]", "", t.text_redacted)
                if t.role == "assistant"
                else t.text_redacted,
                "feedback": t.feedback,
                "knowledge_ids_used": t.knowledge_ids_used,
                "latency_ms": t.latency_ms,
                "created_at": t.created_at.isoformat() if t.created_at else "",
            }
            for t in turns
        ],
    }


@router.post("/chat/stream")
async def chat_stream(
    body: ChatStreamRequest,
    user: AuthUser = Depends(require_customer),
    session: AsyncSession = Depends(get_db),
):
    conv_id = body.conversation_id
    if conv_id is None:
        conv = Conversation(
            tenant_id=user.tenant_id,
            user_id=user.id,
            channel=body.channel,
            locale=body.locale,
            session_state={"locale": body.locale},
        )
        session.add(conv)
        await session.flush()
        conv_id = conv.id
    else:
        existing = (
            await session.execute(
                select(Conversation).where(
                    Conversation.id == conv_id,
                    Conversation.tenant_id == user.tenant_id,
                    Conversation.user_id == user.id,
                )
            )
        ).scalar_one_or_none()
        if not existing:
            raise HTTPException(status_code=404, detail="Conversation not found")

    if body.selected_product_id is not None:
        # On restart, restore only unexpired cards from this owner's conversation
        # before validating the selected ID (the orchestrator runs afterwards).
        if body.conversation_id is not None and (existing.session_state or {}).get(
            "recent_listings"
        ):
            from providers.catalog.firecrawl_adapter import restore_listings

            restore_listings(user.tenant_id, existing.session_state["recent_listings"])
        if not await catalog_for(session).get_product(user.tenant_id, body.selected_product_id):
            raise HTTPException(status_code=400, detail="Invalid selected product")

    await session.commit()

    async def event_generator():
        orch = AgentOrchestrator()
        async with get_db_context(tenant_id=user.tenant_id) as stream_session:
            yield f"data: {json.dumps({'type': 'meta', 'conversation_id': conv_id})}\n\n"
            async for ev in orch.stream_turn(
                stream_session,
                tenant_id=user.tenant_id,
                user_id=user.id,
                conversation_id=conv_id,
                user_text=body.message,
                channel=body.channel,
                asr_confidence=body.asr_confidence,
                selected_product_id=body.selected_product_id,
            ):
                if ev.get("type") == "tool" and ev.get("tool") == "report_gap":
                    continue
                # Strip internal gap queue identifiers before sending to customer SSE!
                if ev.get("type") == "done" and "turn" in ev:
                    await stream_session.commit()
                    notify_review(user.tenant_id, ev["turn"])
                    safe_turn = dict(ev["turn"])
                    for key in (
                        "gaps_detected",
                        "tool_calls",
                        "rule_ids_used",
                        "provider",
                        "model",
                        "prompt_version",
                    ):
                        safe_turn.pop(key, None)
                    ev = {"type": "done", "turn": safe_turn}
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"},
    )


@router.post("/turns/{turn_id}/feedback")
async def submit_feedback(
    turn_id: int,
    body: FeedbackRequest,
    user: AuthUser = Depends(require_customer),
    session: AsyncSession = Depends(get_db),
):
    turn = (
        await session.execute(
            select(Turn).where(Turn.id == turn_id, Turn.tenant_id == user.tenant_id)
        )
    ).scalar_one_or_none()
    if not turn:
        raise HTTPException(status_code=404, detail="Turn not found")
    conv = (
        await session.execute(
            select(Conversation).where(
                Conversation.id == turn.conversation_id,
                Conversation.user_id == user.id,
                Conversation.tenant_id == user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if not conv:
        raise HTTPException(status_code=404, detail="Turn not found")

    if turn.role != "assistant":
        raise HTTPException(status_code=404, detail="Reply not found")
    # A rating is a quality signal. The agent independently decides whether
    # a knowledge gap exists when it answers, with the original product scope.
    turn.feedback = body.rating
    await session.commit()
    return {"turn_id": turn.id, "feedback": turn.feedback}


async def check_owner(session, tenant_id, user_id, conversation_id):
    if conversation_id is not None and not await session.scalar(
        select(Conversation.id).where(
            Conversation.id == conversation_id,
            Conversation.tenant_id == tenant_id,
            Conversation.user_id == user_id,
        )
    ):
        raise HTTPException(404, "Conversation not found")


@router.post("/handoff")
async def create_handoff(
    body: HandoffRequest,
    user: AuthUser = Depends(require_customer),
    session: AsyncSession = Depends(get_db),
):
    await check_owner(session, user.tenant_id, user.id, body.conversation_id)
    reason = redact_pii(body.reason)
    if body.turn_id is not None:
        reply = await session.scalar(
            select(Turn).where(
                Turn.id == body.turn_id,
                Turn.tenant_id == user.tenant_id,
                Turn.conversation_id == body.conversation_id,
                Turn.role == "assistant",
            )
        )
        if not reply or not body.conversation_id:
            raise HTTPException(404, "Reply not found")
        question = await session.scalar(
            select(Turn.text_redacted)
            .where(
                Turn.tenant_id == user.tenant_id,
                Turn.conversation_id == body.conversation_id,
                Turn.role == "customer",
                Turn.id < reply.id,
            )
            .order_by(Turn.id.desc())
            .limit(1)
        )
        if question:
            reason = redact_pii(question)[:400]
    ticket = HandoffTicket(
        tenant_id=user.tenant_id,
        conversation_id=body.conversation_id,
        user_id=user.id,
        ticket_type="notify_when_answered" if body.notify_on_answer else "human_handoff",
        reason=reason,
        notify_on_answer=body.notify_on_answer,
        status="open",
    )
    session.add(ticket)
    await session.commit()
    await session.refresh(ticket)
    return {
        "ticket_id": ticket.id,
        "ticket_type": ticket.ticket_type,
        "status": ticket.status,
    }


class VoiceUtteranceRequest(BaseModel):
    stream_progress: bool = False
    speak_reply: bool = True
    conversation_id: int | None = None
    transcript: str | None = Field(default=None, max_length=1200)
    audio_b64: str | None = Field(default=None, max_length=6000000)
    asr_confidence: float = Field(default=0.95, ge=0.0, le=1.0)
    language: str = Field(default="en-IN", max_length=16)

    @classmethod
    def _valid_clip(cls, audio):
        return audio.startswith((b"RIFF", b"OggS", b"\x1aE\xdf\xa3", b"ID3", b"\xff\xfb"))

    selected_product_id: int | None = None


@router.post("/voice/utterance")
async def voice_utterance_http(
    body: VoiceUtteranceRequest,
    user: AuthUser = Depends(require_customer),
    session: AsyncSession = Depends(get_db),
):
    await check_owner(session, user.tenant_id, user.id, body.conversation_id)
    conv_id = body.conversation_id or 0
    if not conv_id:
        conv = Conversation(
            tenant_id=user.tenant_id,
            user_id=user.id,
            channel="voice",
            locale=body.language,
            consent_flags={"voice_recording_notice_shown": True},
        )
        session.add(conv)
        await session.flush()
        conv_id = conv.id

    try:
        audio_bytes = base64.b64decode(body.audio_b64, validate=True) if body.audio_b64 else None
    except ValueError as exc:
        raise HTTPException(422, "Invalid audio payload") from exc
    if not get_rate_limiter().allow(f"voice:{user.tenant_id}:{user.id}", limit_per_minute=20):
        raise HTTPException(429, "Voice limit reached. Please retry shortly.")
    if audio_bytes and (body.transcript is not None or not body._valid_clip(audio_bytes)):
        raise HTTPException(422, "Please send one audio recording or a transcript.")
    if not audio_bytes and not (body.transcript or "").strip():
        raise HTTPException(422, "Please provide speech or a transcript")

    async def run(db, progress=None):
        result = await process_voice_utterance(
            db,
            tenant_id=user.tenant_id,
            user_id=user.id,
            conversation_id=conv_id,
            transcript=body.transcript,
            audio_bytes=audio_bytes,
            speak_reply=body.speak_reply,
            asr_confidence=body.asr_confidence,
            language=body.language,
            selected_product_id=body.selected_product_id,
            progress=progress,
        )
        await db.commit()
        notify_review(user.tenant_id, result.turn_payload)
        return _voice_result(conv_id, result)

    if not body.stream_progress:
        return await run(session)

    await session.commit()

    async def events():
        queue = asyncio.Queue()

        async def produce():
            try:
                async with get_db_context(tenant_id=user.tenant_id) as db:
                    data = await run(db, queue.put_nowait)
                    queue.put_nowait({"type": "done", "data": data})
            except Exception:
                queue.put_nowait({"type": "error"})

        job = asyncio.create_task(produce())
        try:
            while True:
                event = await queue.get()
                yield json.dumps(event) + "\n"
                if event["type"] in ("done", "error"):
                    break
        finally:
            if not job.done():
                job.cancel()
            await asyncio.gather(job, return_exceptions=True)

    return StreamingResponse(
        events(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


def _voice_result(conv_id, result):
    from core.shop_trace import event

    event(
        "voice",
        conversation=conv_id,
        stt=result.stt_provider,
        tts=result.tts_provider,
        timing=result.latencies_ms,
        confidence=result.asr_confidence,
    )
    return {
        "conversation_id": conv_id,
        "transcript": result.transcript,
        "asr_confidence": result.asr_confidence,
        "reply": result.reply,
        "clauses": result.clauses,
        "audio_chunks_b64": result.audio_chunks_b64,
        "topic_changed": result.turn_payload.get("topic_changed", False),
        "store_links": result.turn_payload.get("store_links", {}),
        "searched": result.turn_payload.get("searched", False),
        "stt_provider": result.stt_provider,
        "tts_provider": result.tts_provider,
        "latencies_ms": result.latencies_ms,
        "products": result.turn_payload.get("products", []),
        "is_fallback": result.turn_payload.get("is_fallback", False),
        "turn_id": result.turn_payload.get("turn_id"),
        "knowledge_ids_used": result.turn_payload.get("knowledge_ids_used", []),
    }


@router.post("/voice/token")
async def voice_session_token(
    conversation_id: int | None = None,
    user: AuthUser = Depends(require_customer),
):
    settings = get_settings()
    async with get_db_context(tenant_id=user.tenant_id) as db:
        await check_owner(db, user.tenant_id, user.id, conversation_id)
    room_name = f"loom-{user.tenant_id}-{user.id}-{conversation_id or 0}"
    livekit_token = None
    if settings.livekit_url and settings.livekit_api_key and settings.livekit_api_secret:
        try:
            import time as _time

            import jwt as pyjwt

            now = int(_time.time())
            livekit_token = pyjwt.encode(
                {
                    "iss": settings.livekit_api_key,
                    "sub": str(user.id),
                    "nbf": now,
                    "exp": now + 3600,
                    "video": {
                        "room": room_name,
                        "roomJoin": True,
                        "canPublish": True,
                        "canSubscribe": True,
                    },
                },
                settings.livekit_api_secret,
                algorithm="HS256",
            )
        except Exception:
            livekit_token = None

    return {
        "room_name": room_name,
        "livekit_url": settings.livekit_url or None,
        "livekit_token": livekit_token,
        "ws_fallback_url": f"{settings.api_public_url.replace('http', 'ws')}/api/v1/voice/ws",
        "recording_notice": RECORDING_NOTICE,
    }


@router.websocket("/voice/ws")
async def voice_websocket(websocket: WebSocket):
    try:
        async with get_db_context() as db:
            if websocket.headers.get("origin"):
                account = await browser_user(websocket, db)
            else:
                payload = decode_access_token(
                    websocket.headers.get("authorization", "").removeprefix("Bearer ")
                )
                account = await db.scalar(
                    select(User).where(
                        User.id == int(payload["sub"]),
                        User.tenant_id == payload["tenant_id"],
                        User.enabled.is_(True),
                    )
                )
            if not account or account.role != "customer":
                raise ValueError("Invalid role")
            uid, tid = account.id, account.tenant_id
    except Exception:
        await websocket.close(code=4401)
        return

    await websocket.accept()
    await websocket.send_json({"type": "notice", "text": RECORDING_NOTICE, "state": "listening"})
    cancel_event = asyncio.Event()

    try:
        while True:
            try:
                message = await asyncio.wait_for(websocket.receive_text(), timeout=90)
                if len(message) > 6100000:
                    await websocket.close(code=1009)
                    return
                raw = json.loads(message)
            except (ValueError, KeyError, TimeoutError, RecursionError):
                await websocket.close(code=1008)
                return
            if not isinstance(raw, dict):
                continue
            msg_type = raw.get("type")
            if msg_type == "interrupt":
                cancel_event.set()
                await websocket.send_json({"type": "state", "state": "listening"})
                continue

            if msg_type == "utterance":
                if not get_rate_limiter().allow(f"voice:{tid}:{uid}", limit_per_minute=20):
                    await websocket.close(code=1008)
                    return
                if not websocket.headers.get("origin"):
                    try:
                        decode_access_token(
                            websocket.headers.get("authorization", "").removeprefix("Bearer ")
                        )
                    except Exception:
                        await websocket.close(code=4401)
                        return
                cancel_event.clear()
                await websocket.send_json({"type": "state", "state": "thinking"})
                try:
                    body = VoiceUtteranceRequest.model_validate(raw)
                    conv_id = body.conversation_id or 0
                    transcript = body.transcript
                    audio_bytes = (
                        base64.b64decode(body.audio_b64, validate=True) if body.audio_b64 else None
                    )
                    if audio_bytes and (
                        transcript is not None or not body._valid_clip(audio_bytes)
                    ):
                        raise ValueError
                    if not audio_bytes and not (transcript or "").strip():
                        raise ValueError
                    confidence = body.asr_confidence
                    lang = body.language
                    pid = body.selected_product_id
                except ValueError:
                    await websocket.send_json({"type": "error", "message": "Invalid voice payload"})
                    continue

                async with get_db_context(tenant_id=tid) as session:
                    if websocket.headers.get("origin"):
                        try:
                            current = await browser_user(websocket, session)
                            if current.id != uid:
                                raise HTTPException(401)
                        except HTTPException:
                            await websocket.close(code=4401)
                            return
                    if not websocket.headers.get("origin") and not await session.scalar(
                        select(User.id).where(
                            User.id == uid,
                            User.tenant_id == tid,
                            User.enabled.is_(True),
                            User.role == "customer",
                        )
                    ):
                        await websocket.close(code=4401)
                        return
                    if conv_id:
                        try:
                            await check_owner(session, tid, uid, conv_id)
                        except HTTPException:
                            await websocket.send_json(
                                {"type": "error", "message": "Conversation not found"}
                            )
                            continue
                    if not conv_id:
                        conv = Conversation(
                            tenant_id=tid,
                            user_id=uid,
                            channel="voice",
                            locale=lang,
                            consent_flags={"voice_recording_notice_shown": True},
                        )
                        session.add(conv)
                        await session.flush()
                        conv_id = conv.id

                    result = await process_voice_utterance(
                        session,
                        tenant_id=tid,
                        user_id=uid,
                        conversation_id=conv_id,
                        transcript=transcript,
                        audio_bytes=audio_bytes,
                        asr_confidence=confidence,
                        language=lang,
                        selected_product_id=int(pid) if pid else None,
                        cancel_event=cancel_event,
                    )
                    await session.commit()
                    notify_review(tid, result.turn_payload)

                await websocket.send_json({"type": "state", "state": "speaking"})
                await websocket.send_json(
                    {
                        "type": "voice_reply",
                        "conversation_id": conv_id,
                        "transcript": result.transcript,
                        "asr_confidence": result.asr_confidence,
                        "reply": result.reply,
                        "clauses": result.clauses,
                        "audio_chunks_b64": result.audio_chunks_b64,
                        "topic_changed": result.turn_payload.get("topic_changed", False),
                        "store_links": result.turn_payload.get("store_links", {}),
                        "searched": result.turn_payload.get("searched", False),
                        "stt_provider": result.stt_provider,
                        "tts_provider": result.tts_provider,
                        "latencies_ms": result.latencies_ms,
                        "products": result.turn_payload.get("products", []),
                        "is_fallback": result.turn_payload.get("is_fallback", False),
                        "turn_id": result.turn_payload.get("turn_id"),
                    }
                )
                await websocket.send_json({"type": "state", "state": "listening"})
    except WebSocketDisconnect:
        return


@router.delete("/privacy/me")
async def delete_my_data(
    user: AuthUser = Depends(require_customer),
    session: AsyncSession = Depends(get_db),
):
    """India DPDPA deletion-on-request for customer conversation history."""
    conv_ids = list(
        (
            await session.execute(
                select(Conversation.id).where(
                    Conversation.tenant_id == user.tenant_id, Conversation.user_id == user.id
                )
            )
        ).scalars()
    )
    await session.execute(
        delete(HandoffTicket).where(
            HandoffTicket.tenant_id == user.tenant_id, HandoffTicket.user_id == user.id
        )
    )
    if conv_ids:
        turn_ids = select(Turn.id).where(
            Turn.tenant_id == user.tenant_id, Turn.conversation_id.in_(conv_ids)
        )
        from learning.pipeline import forget_turn_events

        await forget_turn_events(session, user.tenant_id, turn_ids)
        await session.execute(
            delete(ToolCall).where(
                ToolCall.tenant_id == user.tenant_id, ToolCall.turn_id.in_(turn_ids)
            )
        )
        await session.execute(
            delete(Turn).where(Turn.tenant_id == user.tenant_id, Turn.conversation_id.in_(conv_ids))
        )
        await session.execute(
            delete(Conversation).where(
                Conversation.tenant_id == user.tenant_id, Conversation.user_id == user.id
            )
        )
    await session.commit()
    return {"deleted_conversations": len(conv_ids), "status": "erased"}
