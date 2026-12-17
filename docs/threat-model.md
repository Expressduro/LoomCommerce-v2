# Threat Model (OWASP LLM Top 10 2025, OWASP Agentic Top 10 & Learning Threats)

| ID | Risk | Controls Implemented in LoomCommerce v2 |
|---|---|---|
| LLM01 | Prompt injection | Customer text wrapped in `<untrusted_customer_input>`, scraped pages wrapped in `<untrusted_scraped_data>`, tool allowlist, server-side `tenant_id`/`user_id` injection, `detect_prompt_injection()` + red-team CI suite (`evals/datasets/red_team.jsonl`). |
| LLM02 | Sensitive info disclosure | `redact_pii()` masks emails, phones, cards, PAN, Aadhaar before DB/log/judge; retrieval filtered by `tenant_id` & scope; separate Customer/Admin origins & Postgres schemas (`postgres_security.sql`). |
| LLM03 | Supply chain | Pinned `pyproject.toml`, `pip-audit`, `npm audit`, `gitleaks` pre-commit/CI, Trivy container scan in `.github/workflows/pr-ci.yml`. |
| LLM04 | Data & model poisoning | Customer text NEVER enters knowledge directly; admin resolution + 6 gates + shadow/canary + provenance + rollback required. |
| LLM05 | Improper output handling | `sanitize_output_markdown()` strips HTML/scripts; tool args validated via Pydantic v2; `is_allowed_purchase_url()` enforces seller domain allowlist. |
| LLM06 | Excessive agency | Read-only catalog/policy tools + ticket creation (`handoff_to_human`) + allowlisted seller purchase links; zero payment or order execution. |
| LLM07 | System prompt leakage | Core prompt contains zero secrets or auth logic; injection detectors block extraction attempts. |
| LLM08 | Vector/embedding weaknesses | Only approved/canary entries indexed; scope filters enforced at retrieval; `embedding_version` tracked with `providers/embeddings/reembed.py`. |
| LLM09 | Misinformation | `verify_grounding()` requires `[K:<id>]` or live tool result; `valid_until`/`review_by` + staleness sweeper; honest fallback on missing data. |
| LLM10 | Unbounded consumption | Per-session token caps (`SESSION_MAX_TOKENS`), 80% daily quota circuit breakers, retry caps with jitter, IP/session rate limiting. |
| Learning | Admin social-engineering & compromised account | Redacted customer transcripts displayed under explicit `UNVERIFIED CUSTOMER CLAIMS` label; high-risk topics (`payment`, `legal`, `safety`, `refund`) require a second user with `reviewer` role; TOTP MFA; unusual publish volume alerting; append-only `audit_log`. |
| Privacy | India DPDPA | Minimal PII retention, automated redaction, voice non-storage by default, `DELETE /api/v1/privacy/me` erasure endpoint. |
