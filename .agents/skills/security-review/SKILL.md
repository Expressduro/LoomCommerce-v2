---
name: security-review
description: Use before merging changes that touch authentication, RBAC, tools, prompts, or scraped content.
---
1. Verify OWASP Top 10 for LLM Applications (2025) and OWASP Agentic Top 10 (Dec 2025) controls in `docs/threat-model.md`.
2. Verify all customer routes (`/api/v1/*`) cannot access admin tables/routes and customer JWTs receive HTTP 403 on every `/api/admin/v1/*` route.
3. Verify untrusted customer text and scraped pages are delimited and never executed or trusted for `tenant_id`/`user_id`.
4. Run `pytest tests/security` and `ruff check .` before merging.
