# ADR-001: One Brain, Two Channels

- **Context**: Building separate chat and voice agents duplicates prompt assembly, tools, guardrails, and failure detection.
- **Decision**: Both FastAPI SSE chat (`apps/api/routers/customer.py`) and the LiveKit/WebSocket voice worker (`apps/voice_worker/worker.py`) import the single `AgentOrchestrator` in `core/orchestrator.py`.
- **Consequences**: Every learned lesson, guardrail, and tool improvement immediately applies to both chat and voice. Voice-specific rules (1-2 sentence conciseness, number read-back, low-ASR repeat prompt) live as channel parameters inside the shared orchestrator.
