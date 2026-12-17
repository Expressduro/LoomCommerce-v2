# Runbook: LLM / Speech Provider Outage

1. **Detection**: Alert `HighProvider429Rate` fires or `/metrics` shows `loom_provider_429_total` climbing.
2. **Automatic Mitigation**: `ModelGatewayRouter` trips the affected provider's circuit breaker at 80% daily quota or on HTTP 402/429 and shifts traffic along `Groq -> Gemini -> OpenRouter -> LocalFallback`. `get_stt_chain()` / `get_tts_chain()` fail over similarly.
3. **Manual Verification**:
   - Inspect `/metrics` and `evals/` health.
   - To force immediate bypass of a failing provider, clear or rotate its key in `.env` or set `DAILY_PROVIDER_REQUEST_CAP_<PROVIDER>=0` and reload.
4. **Follow-up**: Record incident in postmortem template and review provider status page.
