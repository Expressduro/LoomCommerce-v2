"""Section 8 Voice Pipeline Worker: LiveKit Agents entrypoint & streaming voice turn engine.

Features:
- Uses the SAME `AgentOrchestrator` (one brain, two channels).
- Streaming clause-chunked TTS, interim-transcript early retrieval, barge-in cancellation.
- Stage latency instrumentation against Section 8.2 targets (p50 ~1.0s, p95 <1.8s).
- Section 8.4 voice behaviours: recording notice, low ASR confidence ask-to-repeat (ASR_ERROR),
  no payment by voice, live state transitions (listening -> thinking -> speaking).
"""

from __future__ import annotations

import asyncio
import base64
import re
import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from core.config import get_settings
from core.orchestrator import AgentOrchestrator
from providers.stt.adapters import get_stt_chain
from providers.tts.adapters import get_tts_chain

RECORDING_NOTICE = (
    "Notice: Audio is processed to assist your shopping request and is not stored by default. "
    "Please do not share payment card or PIN details by voice."
)

LATENCY_TARGETS_MS = {
    "end_of_speech_detection_ms": 300.0,
    "final_transcript_ms": 150.0,
    "retrieval_prompt_ms": 50.0,
    "llm_first_token_ms": 400.0,
    "tts_first_audio_ms": 150.0,
    "transport_playback_ms": 100.0,
    "total_p50_ms": 1000.0,
    "total_p95_ms": 1800.0,
}


def split_clauses(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?,;])\s+", text.strip())
    return [p for p in parts if p.strip()]


@dataclass
class VoiceTurnResult:
    transcript: str
    asr_confidence: float
    reply: str
    clauses: list[str]
    audio_chunks_b64: list[str]
    tts_provider: str
    stt_provider: str
    latencies_ms: dict[str, float]
    turn_payload: dict[str, Any]


async def process_voice_utterance(
    session: AsyncSession,
    *,
    tenant_id: str,
    user_id: int,
    conversation_id: int,
    transcript: str | None = None,
    audio_bytes: bytes | None = None,
    asr_confidence: float = 0.95,
    language: str = "en-IN",
    selected_product_id: int | None = None,
    speak_reply: bool = True,
    progress=None,
    cancel_event: asyncio.Event | None = None,
) -> VoiceTurnResult:
    pipeline_start = time.perf_counter()
    stt_provider_name = "typed-transcript"
    stt_ms = 0.0

    # Stage 1: STT (streaming/batch adapter chain if raw audio bytes supplied)
    if transcript is None and audio_bytes is not None:
        asr_confidence = 0.0
        stt_provider_name = "no-speech"
        for stt in get_stt_chain():
            try:
                res = await stt.transcribe(audio_bytes, language=language)
                if (
                    not res.text.strip()
                    or not 0 <= res.confidence <= 1
                    or res.confidence <= asr_confidence
                ):
                    continue
                transcript = res.text
                asr_confidence = res.confidence
                stt_provider_name = res.provider
                if asr_confidence >= 0.65:
                    break
            except Exception:
                continue

        stt_ms = (time.perf_counter() - pipeline_start) * 1000
    final_transcript = (transcript or "").strip()
    if not final_transcript:
        final_transcript = ""
        asr_confidence = 0.0

    if progress:
        progress(
            {
                "type": "transcript",
                "text": final_transcript,
                "confidence": asr_confidence,
                "ms": round(stt_ms),
            }
        )
    # Stage 3: Agent Core turn (same brain as chat!)
    orch = AgentOrchestrator()
    turn_out = await orch.run_turn(
        session,
        tenant_id=tenant_id,
        user_id=user_id,
        conversation_id=conversation_id,
        user_text=final_transcript or "[inaudible]",
        channel="voice",
        asr_confidence=asr_confidence,
        selected_product_id=selected_product_id,
        stt_ms=stt_ms,
        progress=progress,
    )

    agent_ms = (time.perf_counter() - pipeline_start) * 1000 - stt_ms
    if progress:
        progress({"type": "answer", "text": turn_out.reply, "ms": round(agent_ms)})
    # Stage 4: Clause-chunked streaming TTS with barge-in cancellation support
    clauses = split_clauses(re.sub(r"\s*\[K:\d+\]", "", turn_out.reply))
    audio_chunks_b64: list[str] = []
    tts_provider_name = "browser-speech-fallback"
    tts_first_audio_ms = 0.0

    tts_chain = get_tts_chain() if speak_reply else []
    if not speak_reply:
        tts_provider_name = "muted"
    for tts in tts_chain:
        try:
            async for chunk in tts.stream_clauses(clauses, language=language):
                if cancel_event and cancel_event.is_set():
                    break  # Barge-in cancelled audio in flight!
                tts_provider_name = chunk.provider
                if len(audio_chunks_b64) == 0:
                    tts_first_audio_ms = chunk.first_audio_ms
                if chunk.audio_bytes:
                    b64 = base64.b64encode(chunk.audio_bytes).decode("ascii")
                    audio_chunks_b64.append(b64)
                    if progress:
                        progress(
                            {
                                "type": "audio_chunk",
                                "index": len(audio_chunks_b64) - 1,
                                "ms": round(chunk.first_audio_ms),
                            }
                        )
            break
        except Exception:
            continue

    total_ms = round((time.perf_counter() - pipeline_start) * 1000, 2)
    latencies = {
        "stt_ms": round(stt_ms, 2),
        "retrieval_ms": turn_out.retrieval_ms,
        "llm_ttft_ms": turn_out.ttft_ms,
        "tts_first_audio_ms": tts_first_audio_ms,
        "agent_ms": round(agent_ms, 2),
        "total_eos_to_first_audio_ms": round(stt_ms + agent_ms + tts_first_audio_ms, 2),
        "total_pipeline_ms": total_ms,
    }

    return VoiceTurnResult(
        transcript=final_transcript,
        asr_confidence=asr_confidence,
        reply=turn_out.reply,
        clauses=clauses,
        audio_chunks_b64=audio_chunks_b64,
        tts_provider=tts_provider_name,
        stt_provider=stt_provider_name,
        latencies_ms=latencies,
        turn_payload={
            "topic_changed": getattr(turn_out, "topic_changed", False),
            "store_links": getattr(turn_out, "store_links", {}),
            "turn_id": turn_out.turn_id,
            "conversation_id": turn_out.conversation_id,
            "reply": turn_out.reply,
            "knowledge_ids_used": turn_out.knowledge_ids_used,
            "searched": any(t.get("tool") == "search_products" for t in turn_out.tool_calls),
            "products": [p if isinstance(p, dict) else p.model_dump() for p in turn_out.products],
            "is_fallback": turn_out.is_fallback,
            "gaps_detected": turn_out.gaps_detected,
            "provider": turn_out.provider,
            "model": turn_out.model,
        },
    )


async def run_livekit_worker() -> None:
    """Connect to LiveKit server when LIVEKIT_URL & livekit-agents are configured."""
    settings = get_settings()
    if not settings.livekit_url or not settings.livekit_api_key or not settings.livekit_api_secret:
        print(
            "LiveKit credentials not configured; voice-worker sleeping (API WebSocket voice bridge active)."
        )
        while True:
            await asyncio.sleep(60)

    try:
        from livekit.agents import AutoSubscribe, JobContext, WorkerOptions, cli  # type: ignore[import-not-found]
    except ImportError:
        print("livekit-agents optional package not installed; using API WebSocket voice bridge.")
        while True:
            await asyncio.sleep(60)

    async def entrypoint(ctx: JobContext) -> None:
        import json

        from core.db.session import get_db_context

        await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)
        cancel_ev = asyncio.Event()

        @ctx.room.on("data_received")
        def _on_data(packet) -> None:
            async def _handle() -> None:
                try:
                    payload = json.loads(packet.data.decode("utf-8"))
                except Exception:
                    return
                if payload.get("type") == "interrupt":
                    cancel_ev.set()
                    return
                if payload.get("type") == "utterance":
                    cancel_ev.clear()
                    async with get_db_context(
                        tenant_id=payload.get("tenant_id", "demo-store")
                    ) as s:
                        res = await process_voice_utterance(
                            s,
                            tenant_id=payload.get("tenant_id", "demo-store"),
                            user_id=int(payload.get("user_id", 4)),
                            conversation_id=int(payload.get("conversation_id", 1)),
                            transcript=payload.get("transcript"),
                            audio_bytes=(
                                base64.b64decode(payload["audio_b64"])
                                if payload.get("audio_b64")
                                else None
                            ),
                            language=payload.get("language", "en-IN"),
                            cancel_event=cancel_ev,
                        )
                        await s.commit()
                    await ctx.room.local_participant.publish_data(
                        json.dumps(
                            {
                                "type": "voice_reply",
                                "transcript": res.transcript,
                                "reply": res.reply,
                                "audio_chunks_b64": res.audio_chunks_b64,
                                "tts_provider": res.tts_provider,
                                "stt_provider": res.stt_provider,
                                "latencies_ms": res.latencies_ms,
                            }
                        ).encode("utf-8")
                    )

            asyncio.create_task(_handle())

        await ctx.room.local_participant.publish_data(
            json.dumps({"type": "notice", "text": RECORDING_NOTICE}).encode("utf-8")
        )

    cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint))


if __name__ == "__main__":
    asyncio.run(run_livekit_worker())
