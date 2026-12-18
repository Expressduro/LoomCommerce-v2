# LoomCommerce v2 — Self-Learning Voice & Chat Commerce Agent

A self-learning commerce prototype with a shopper storefront, a staff review console and a shared chat and voice agent. See the [portal and demo guide](docs/portal-guide.md) for authentication, testing and rollout limits. See [Teaching a search strategy](docs/search-strategies.md) for the review form, transfer tests and evaluation limits.

## Local demonstration on Windows

With the project environment and Node dependencies installed, run the following from the repository root.

```powershell
.\scripts\dev.ps1 -Offline
```

Open [Storefront](http://localhost:3000) and [Staff console](http://localhost:3001). Add -Rebuild after editing either UI. The temporary demo discards its data on exit.

## Docker configuration for integration testing
For a new local stack, generate credentials once. Existing volumes require their original credentials in `.env.docker`. Keep that file private. Published ports bind to loopback.

```bash
test -f .env || cp .env.example .env
python -m scripts.docker_local
docker compose --env-file .env.docker -f infra/docker-compose.yml up -d --build
```
The proposed deployment includes PostgreSQL 16 + `pgvector` (separate `admin` schema + RLS), LiveKit Server, Langfuse, OpenTelemetry Collector, Prometheus, Grafana, FastAPI, Learning Worker, Voice Worker, Customer Next.js, and Admin Next.js.

## Connecting Live External Providers (`.env`)
Use `.env.example` as a reference. Keep existing secrets private.
- `GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY` -> Live LLM chain
- `DEEPGRAM_API_KEY`, `CARTESIA_API_KEY`, `LIVEKIT_*` -> Live streaming STT, TTS & WebRTC
- `FIRECRAWL_API_KEY` -> Optional seller policy page research & catalog adapter
- `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` -> Live LLM tracing

Offline mode supports typed voice transcripts. Microphone transcription and live integrations need configured providers.

## Local accounts and private configuration

The offline launcher uses synthetic accounts for shopping and staff review. Keep demo mode on localhost. For persistent preview storage and sign-in, see the [Neon and Auth0 guide](docs/neon-development.md).

Keep `.env`, `.env.docker`, `.env.preview`, encrypted credentials and `data/` on your machine. Only share blank example files. Before publishing, review the staged diff and run the Gitleaks pre-commit hook.

## Commit checks

Install the development dependencies, then put the official Gitleaks 8.21.2 binary on PATH or in the virtual environment's executable directory. Run `pre-commit install` from the activated environment. The hooks use Python, Gitleaks and Ruff. Missing tools block the commit. No Go compilation is needed.

## Verification
```powershell
.\scripts\verify.ps1
```

[Learning experiments, limitations and tester form](docs/learning-evidence.md)
