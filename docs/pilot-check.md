# LoomCommerce · Pilot verification

## Local preview

Run `.\scripts\preview.ps1` for the [shopper](http://localhost:3460) and [staff](http://localhost:3461) portals. See the [storage and sign-in guide](neon-development.md) before using persistent data. Cloud speech and shopping providers can incur charges. Use the offline launcher for isolated testing.

## What the agent learns

A failed exchange question creates an item for review. The reviewer sees the seller and category, checks the answer and runs the release preview. After publication the retriever can select the approved statement for new questions. The agent renders the approved wording with the knowledge ID and exceptions. Rollback removes that eligibility. This is retrieval from reviewed memory. Model weights remain unchanged.

The browser journey exercised English questions, a Hinglish paraphrase, another session, a warranty question outside the lesson, no-result search and rollback. The generated audio went through Edge's test microphone, Web Audio PCM conversion and local Vosk recognition. It recognized the exchange intent despite a transcription error. This does not measure accuracy across accents or real devices.

## Local measurements

A new benchmark runs the shared orchestrator using deterministic embeddings, local inference and isolated SQLite. Before seeding, none of three paraphrases received the test policy. Each row repeats three positive questions and two negative controls four times. The unrelated lessons use other sellers. The numbers exclude browser, audio and external service time.

| Lessons | Concurrent calls | Correct positive | Unrelated uses | Core estimate | Largest assembled estimate | p95 ms |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 4 | 12/12 | 0/8 | 568 | 620 | 171.07 |
| 100 | 4 | 12/12 | 0/8 | 568 | 620 | 159.73 |
| 1,000 | 4 | 12/12 | 0/8 | 568 | 620 | 123.21 |
| 1,000 | 20 | 12/12 | 0/8 | 568 | 620 | 1,067.30 |

Small samples vary between runs. These figures do not establish an accuracy rate for new topics or a throughput guarantee. The older experiment_11_4.py includes simulated comparisons. Keep it separate from the measured test.

## Repeat locally

From the repository root use PowerShell. Stop the preview with Enter before rerunning on the same ports.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m pytest tests/integration/test_measured_learning.py -s -q
.\scripts\preview.ps1 -Test
.\scripts\preview.ps1
```

The preview uses localhost ports 3460, 3461 and 8460. The alternative launcher scripts/dev.ps1 -Retailer -Rebuild uses 3000, 3001 and 8000. Use the optional local-speech dependency and the official vosk-model-small-en-us-0.15 folder under data. To repeat speech automation, set VOICE_WAV to a short synthetic English WAV asking about shoe exchanges before running the browser test. Without a clip, the test uses the transcript path. Verify the linked variant at checkout.

## Public staging checklist

1. Use a dedicated new PostgreSQL database. Keep a tested backup. Run alembic upgrade head with a migration owner. The migration moves staff tables to admin, widens seller IDs and forces tenant policies. Review existing schemas and grants first. Provision a separate LOGIN role loom_runtime with no ownership, no superuser and no BYPASSRLS. Apply core/db/postgres_security.sql as owner. Provision the tenant and staff accounts through a trusted administrator. Never import demo accounts.
2. The combined API service uses one restricted runtime role. Browser authorization separates staff and shoppers. The role can access both schemas. The database test verified isolation between tenants, rather than separate runtime roles per portal. Use one store per deployment. Set APP_ENV=pilot, SAMPLE_CATALOG=false, ALLOW_TENANT_BOOTSTRAP=false, COOKIE_SECURE=true, USE_POSTGRES_RLS=true and a random JWT_SECRET from a secret manager. Disable cassette recording and replay.
3. Use distinct same-site HTTPS hosts for WEB_ORIGIN, ADMIN_ORIGIN and API_PUBLIC_URL. Build both Next apps with NEXT_PUBLIC_API_URL set to the API origin. Configure OIDC_ISSUER, OIDC_CLIENT_ID, OIDC_CLIENT_SECRET, OIDC_TENANT and OIDC_ACCOUNTS. Use the exact API callback /api/v1/auth/oidc/callback. Confirm the signed amr claim contains mfa. Test real sign-in, revocation, expiry, incorrect roles and account removal on staging. Keep staff access restricted.
4. A temporary PostgreSQL 16 instance passed migration, read and write isolation, tenant reset after commit, public-mode startup, hidden diagnostics, customer signup, secure cookie and logout checks. This Windows installation required the pure Python Psycopg driver with PostgreSQL libpq. The asyncpg binary was blocked by Windows Application Control. Verify the target deployment driver separately.
5. Put throttling and body limits at the edge. The application limiter is per process. Check trusted proxy configuration, monitoring without sensitive payloads, storage retention, erasure of derived data, backup restoration, actual human handoff delivery and incident response. Confirm retailer usage rights and provide recording and third-party processing disclosures. Test sustained traffic, overlapping releases, many lessons for the same seller, slow providers and real microphone quality before inviting outside users.

## References

[Official Vosk models](https://alphacephei.com/vosk/models) · [OWASP REST guidance](https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html) · [PostgreSQL row security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)
