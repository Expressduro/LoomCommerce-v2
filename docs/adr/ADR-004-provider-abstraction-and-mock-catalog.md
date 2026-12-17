# ADR-004: Free-First, Paid-Ready Model Gateway & Mock-Default Catalog

- **Context**: Free tiers change limits frequently, and scraping live marketplaces poses anti-bot and terms risks.
- **Decision**: Abstract all LLM, STT, TTS, embedding, and catalog providers behind strict interfaces (`gateway/`, `providers/`) with quota-aware fallback chains, 80% circuit breakers, retry caps with jitter, a 200-item seeded mock catalog default, and optional feature-flagged Firecrawl adapter.
- **Consequences**: Swapping or upgrading any vendor is a config change in `.env`, tests run deterministically offline without burning quotas, and live keys activate real providers immediately.
