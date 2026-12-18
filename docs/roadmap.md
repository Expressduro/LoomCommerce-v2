# Phased Roadmap Execution Status (P0–P7)

| Phase | Scope | Implementation Location | Status |
|---|---|---|---|
| **P0 Foundations** | Monorepo, Docker Compose (Postgres+pgvector, LiveKit, Langfuse, OTel, Prometheus, Grafana), `core/config.py`, `AGENTS.md`, ADRs, 200-item catalog | `infra/`, `core/`, `providers/catalog/` | Local SQLite verified, deployment pending |
| **P1 Chat Agent Core** | Model Gateway (`provider fallback`), Agent Core tools, FastAPI SSE API, Next.js Customer UI (`localhost:3460`), tracing | `gateway/`, `core/`, `apps/api/`, `apps/web/` | Local chat tested |
| **P2 Gap Capture & Admin Queue** | Inline gap signals, 8 cause classes, clustering + priority scoring, separate Admin Next.js origin (`localhost:3461`) with RBAC | `core/gap_detector.py`, `learning/triage.py`, `learning/clustering.py`, `apps/admin/` | Role and queue paths tested |
| **P3 Learning Pipeline** | Resolve form, structured extraction, conflict check, auto test generation, 6 release gates, shadow replay, canary, rollback, audit log | `learning/{extraction,conflict,test_generator,gates,release}.py` | Local release lifecycle tested |
| **P4 Voice Channel** | LiveKit worker + WebSocket bridge on shared `AgentOrchestrator`, STT/TTS adapters, barge-in, stage latencies, `ASR_ERROR` routing | `apps/voice_worker/`, `providers/{stt,tts}/` | Transcript path tested, live audio pending |
| **P5 Evals & Hardening** | 177-case golden set, 32-case red-team set, DeepEval, Ragas, Promptfoo, simulators, k6/Locust, Section 11.4 experiment, CI workflows | `evals/`, `tests/`, `.github/workflows/` | Synthetic checks only |
| **P6 Prompt Hygiene** | Rule promotion candidates, scheduled compaction job, staleness sweeper, offline GEPA prompt optimiser, Analytics tab | `learning/hygiene.py`, `apps/admin/` | Deployment scheduling unverified |
| **P7 Release Polish** | Threat model, 5 runbooks, eval report template, changelog, learning journey script, quickstart README | `docs/`, `README.md` | Demo guide updated |

## Prototype assessment, 17 December 2026

Estimated completion is **70%** against the eight engineering phases on pages 27–28 of the build roadmap. This is an equal-weight engineering estimate. It measures implementation and verification together. It does not measure accuracy on real traffic or predict launch safety.

| Phase | Estimate | Evidence and remaining work |
|---|---:|---|
| P0 | 75% | Local preview and persistent database support. Verify a clean deployment and restore. |
| P1 | 85% | Streaming chat, tools, private history and saved shopping state. Evaluate long conversations and live search relevance. |
| P2 | 85% | Role checks, grouped review and escalation. Measure missed gaps and queue noise on representative traffic. |
| P3 | 85% | Tested approval, next-turn retrieval, scope checks and rollback. Broaden independent paraphrase and regression coverage. |
| P4 | 55% | Shared voice path and transcript tests. Measure live microphone quality, interruption and end-to-end latency. |
| P5 | 60% | Local security, regression and synthetic load checks. Verify ongoing CI and provider performance. |
| P6 | 65% | Constant core prompt size in synthetic replay. Verify scheduled compaction and stale knowledge handling in operation. |
| P7 | 50% | Demo and runbooks. Complete MFA recovery, credential protection review, monitoring and deployment rehearsal. |

The problem statement on pages 5–6 prioritizes improvement after human resolution. In an isolated browser journey, a published answer was available on the next matching turn. Saving a draft does not activate it. In synthetic replay at 1, 100 and 1,000 lessons, each run applied 12 of 12 intended matches across three phrasings and zero of eight negative cases. Core instructions stayed at 568 tokens. Repeated fixtures do not establish generalization to unseen shoppers.

Track real capture precision and recall, repeat failures, regressions, time to resolution, reviewer effort and recovered shopping journeys before claiming business impact. Authentication and private history improve the demo but do not substitute for these outcomes.
