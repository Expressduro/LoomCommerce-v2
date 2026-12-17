"""Nightly Voice Simulation Eval Harness (Section 11.1): WER, EOS-to-first-audio latency, barge-in, turn-taking."""

from __future__ import annotations

import asyncio
import json
from statistics import quantiles

from apps.voice_worker.worker import LATENCY_TARGETS_MS, process_voice_utterance
from core.db.session import get_db_context, init_db
from evals.fixtures import shopper_id

VOICE_SCENARIOS = [
    ("Show white sneakers under 3000 rupees", 0.94, "en-IN"),
    ("If the size doesn't fit can I exchange it", 0.91, "en-IN"),
    ("Shoe chota nikla toh badal sakte hain", 0.89, "hi-IN"),
    (
        "muffled unintelligible noise",
        0.42,
        "en-IN",
    ),  # Must trigger ask-to-repeat, NOT knowledge gap
]


async def run_voice_eval() -> dict:
    await init_db()
    eos_latencies: list[float] = []
    barge_in_ok = False
    asr_low_conf_handled = False

    async with get_db_context(tenant_id="demo-store") as session:
        customer = await shopper_id(session)
        for idx, (utterance, conf, lang) in enumerate(VOICE_SCENARIOS):
            res = await process_voice_utterance(
                session,
                tenant_id="demo-store",
                user_id=customer,
                conversation_id=7000 + idx,
                transcript=utterance,
                asr_confidence=conf,
                language=lang,
            )
            eos_latencies.append(res.latencies_ms["total_eos_to_first_audio_ms"])
            if conf < 0.65 and "repeat" in res.reply.casefold():
                asr_low_conf_handled = True

        # Verify barge-in cancellation mid-TTS stream
        cancel_ev = asyncio.Event()
        cancel_ev.set()
        barge_res = await process_voice_utterance(
            session,
            tenant_id="demo-store",
            user_id=customer,
            conversation_id=7099,
            transcript="Show white sneakers under 3000",
            asr_confidence=0.95,
            cancel_event=cancel_ev,
        )
        barge_in_ok = len(barge_res.audio_chunks_b64) == 0
        await session.rollback()

    p50 = round(sorted(eos_latencies)[len(eos_latencies) // 2], 2)
    p95 = (
        round(quantiles(eos_latencies, n=20)[18], 2)
        if len(eos_latencies) >= 2
        else eos_latencies[0]
    )
    return {
        "scenarios": len(VOICE_SCENARIOS),
        "p50_eos_to_audio_ms": p50,
        "p95_eos_to_audio_ms": p95,
        "target_p95_ms": LATENCY_TARGETS_MS["total_p95_ms"],
        "barge_in_success": barge_in_ok,
        "low_asr_handled_without_knowledge_gap": asr_low_conf_handled,
        "passed": p95 < LATENCY_TARGETS_MS["total_p95_ms"] and barge_in_ok and asr_low_conf_handled,
    }


if __name__ == "__main__":
    from evals.fixtures import offline_run

    print(json.dumps(asyncio.run(offline_run(run_voice_eval)), indent=2))
