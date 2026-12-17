# Runbook: Quota Exhaustion

1. **Detection**: Provider approaches 80% of daily allowance (`DAILY_PROVIDER_REQUEST_CAP_*`) or OpenRouter `/api/v1/key` reports low remaining credits.
2. **Mitigation**:
   - Circuit breaker automatically shifts live traffic to the next healthy provider in the chain.
   - Verify `allow_semantic_cache=True` is enabled only for non-price FAQ queries.
   - Run offline CI suites with `LLM_REPLAY_CASSETTE=true` to avoid spending live tokens.
3. **Scale-up**: Upgrade Groq/Gemini tier or top up OpenRouter ($10+ lifetime credit permanently increases OpenRouter free cap from 50/day to 1,000/day).
