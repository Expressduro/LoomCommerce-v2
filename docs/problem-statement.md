# Problem Statement: Self-Learning from Unanswered Queries in a Conversational Commerce Agent

Customers ask conversational shopping agents questions beyond fixed scripts—such as post-wear returns, seller-specific exchange pickup charges, regional COD availability, Hinglish phrasing, or order-placement requests. When an agent fails, that evidence is normally lost in logs or handled by appending ad-hoc lines to the system prompt, which bloats tokens, degrades voice latency, creates contradictions, and breaks existing capabilities.

## Requirements & Constraints Implemented
1. Customers never see the unanswered-question queue, internal notes, or other customers' conversations (separate Admin origin `localhost:3001`, separate `/api/admin/v1/*` API, separate Postgres `admin` schema, and RLS).
2. Customers receive an honest, helpful reply at failure (`I do not have that information yet and will not guess`) with next steps (continue shopping, human handoff, notify opt-in).
3. Repeated forms of the same question cluster into one ranked item via multilingual semantic embeddings.
4. Approved knowledge generalises across new wordings, Hinglish/Hindi, voice-style ASR inputs, and follow-up turns.
5. Core prompt size (`<= 1,200` tokens) and response latency stay flat as learning accumulates (verified in `evals/experiment_11_4.py`).
6. Every learned change is structured, traceable (citations `[K:<id>]` + audit log), tested by 6 release gates, and reversible in one click.
7. Existing capabilities do not degrade (golden regression suite + neighbour checks).
8. Customer PII is redacted before storage, logging, and offline judge evaluation.
9. Live data (price, stock) always comes from live catalog tools, never memorised knowledge.
