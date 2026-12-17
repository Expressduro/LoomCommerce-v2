# Agent instructions

## What this is
Self-learning voice and chat commerce agent. One Agent Core, two channels (chat SSE + LiveKit/WebRTC voice), separate Customer and Admin origins, and a governed learning pipeline.
Read `docs/problem-statement.md` and `docs/roadmap.md` first.

## Commands
- `make up`: start local Docker stack (`infra/docker-compose.yml`)
- `make dev`: start local API, Customer web app, and Admin console without Docker
- `make test`: unit, integration, and security tests with coverage
- `make evals`: recorded LLM eval suite, Section 11.2 metrics, and Section 11.4 experiment
- `make lint`: ruff, pyright, eslint, tsc

## Rules
- Work one roadmap phase at a time. Do not start the next phase until the current definition of done passes.
- Every change needs tests. Never lower an eval threshold to make a change pass.
- Customer code (`apps/web/`, `apps/api/routers/customer.py`) must never import from the admin schema or admin app.
- No secrets in code, prompts, or logs. Read config only through `core/config.py`.
- All providers sit behind interfaces in `providers/` and `gateway/`.
- Prompts, rules, and thresholds are versioned files, changed only through reviewed pull requests.
- Live data (price, stock) comes from tools only, never from learned knowledge.
- If a requirement conflicts with another, stop and write an ADR in `docs/adr/`.
- Use synthetic data only. Never call real paid services in tests; use recorded responses/cassettes.
