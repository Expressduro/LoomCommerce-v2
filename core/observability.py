"""OpenTelemetry spans, Prometheus metrics, and optional Langfuse trace export (Section 13)."""

from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Any

import httpx
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from prometheus_client import Counter, Histogram

from core.config import get_settings

_provider = TracerProvider()
trace.set_tracer_provider(_provider)
_tracer = trace.get_tracer("loomcommerce.agent")

TURN_COUNTER = Counter(
    "loom_turns_total",
    "Total customer turns processed",
    ["channel", "provider"],
)
TURN_LATENCY_MS = Histogram(
    "loom_turn_latency_ms",
    "End-to-end turn latency in milliseconds",
    ["channel"],
    buckets=(50, 100, 250, 500, 800, 1200, 1800, 3000, 5000),
)
GAP_EVENTS_COUNTER = Counter(
    "loom_gap_events_total",
    "Total gap signals captured",
    ["cause_class"],
)
PROVIDER_429_COUNTER = Counter(
    "loom_provider_429_total",
    "Provider 429/circuit-breaker events",
    ["provider"],
)
HIGH_RISK_PUBLISH_COUNTER = Counter(
    "loom_high_risk_publishes_total",
    "High-risk knowledge publishes",
)


@contextmanager
def trace_span(name: str, attributes: dict[str, Any] | None = None):
    with _tracer.start_as_current_span(name) as span:
        if attributes:
            for k, v in attributes.items():
                if v is not None:
                    span.set_attribute(k, str(v) if not isinstance(v, (int, float, bool)) else v)
        yield span


async def emit_langfuse_trace(
    *,
    trace_id: str,
    tenant_id: str,
    channel: str,
    prompt_version: str,
    knowledge_ids: list[int],
    model: str,
    tokens_in: int,
    tokens_out: int,
    latency_ms: float,
    input_redacted: str,
    output_redacted: str,
) -> None:
    """Best-effort async trace emission to Langfuse when keys are configured."""
    settings = get_settings()
    if not settings.langfuse_public_key or not settings.langfuse_secret_key:
        return
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            await client.post(
                f"{settings.langfuse_host.rstrip('/')}/api/public/ingestion",
                auth=(settings.langfuse_public_key, settings.langfuse_secret_key),
                json={
                    "batch": [
                        {
                            "id": trace_id,
                            "type": "trace-create",
                            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                            "body": {
                                "id": trace_id,
                                "name": f"loom-{channel}-turn",
                                "input": input_redacted,
                                "output": output_redacted,
                                "metadata": {
                                    "tenant_id": tenant_id,
                                    "channel": channel,
                                    "prompt_version": prompt_version,
                                    "knowledge_ids": knowledge_ids,
                                    "model": model,
                                    "tokens_in": tokens_in,
                                    "tokens_out": tokens_out,
                                    "latency_ms": round(latency_ms, 2),
                                },
                            },
                        }
                    ]
                },
            )
    except Exception:
        pass
