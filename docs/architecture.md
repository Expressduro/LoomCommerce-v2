# System Architecture Overview

```
Customer Browser (http://localhost:3000)         Admin Browser (http://localhost:3001)
   apps/web (Next.js, SSE + Voice WS)               apps/admin (Next.js, 7 Governance Tabs)
                 |                                                |
                 v  /api/v1/* (customer JWT)                      v  /api/admin/v1/* (admin/reviewer/viewer JWT)
        +------------------------------------------------------------------+
        |                FastAPI Edge Service (apps/api)                   |
        |   Auth/TOTP · Rate Limiter · CORS · SSE Stream · Voice WS        |
        +------------------------------------------------------------------+
                 |                                                |
                 v                                                v
   +---------------------------+                  +--------------------------------+
   |   Agent Core (core/)      |                  | Learning Service (learning/)   |
   |  - Prompt Assembler       |<--- also used -->| - Triage (8 classes)           |
   |  - Retriever (scoped)     |      by Voice    | - Clustering & Priority        |
   |  - Tools (7 schemas)      |      Worker      | - Extraction & Conflict Check  |
   |  - Guardrails & Grounding |                  | - Test Gen & 6 Release Gates   |
   |  - Inline Gap Detector    |                  | - Shadow / Canary / Rollback   |
   +---------------------------+                  | - Compaction / Staleness / GEPA|
                 |                                +--------------------------------+
                 v                                                |
   +---------------------------+                                  v
   |  Model Gateway (gateway/) |                  +--------------------------------+
   | Groq -> Gemini ->         |                  | Postgres 16 + pgvector         |
   | OpenRouter -> Local       |                  | (or SQLite WAL local dev)      |
   | 80% Circuit Breaker       |                  | - public schema (customer_api) |
   +---------------------------+                  | - admin schema (admin_api)     |
                                                  +--------------------------------+
```
