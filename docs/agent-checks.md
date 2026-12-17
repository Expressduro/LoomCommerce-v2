# Checking LoomCommerce before a demo

## Local demo

Use `.\scripts\preview.ps1` for shopper 3460, staff 3461 and API 8460. On the configured Windows account the preview uses persistent Neon development storage. Use -Temporary for disposable SQLite. The -Test mode always runs isolated from Neon. New chat resets the shopping context. Approved lessons belong to the store and their published scope, independent of a shopper's search history.

## Reproduce the checks

Run these commands in the project directory with preview stopped. The last two checks need Edge and exclusive use of the preview ports. They start isolated services and exit.

```powershell
.\.venv\Scripts\python.exe -m pytest tests/unit tests/integration tests/security -q
$env:RUN_LIVE_EVALS="0"
$env:SHOPPING_ADVICE_KEY=""
$env:ENABLE_FIRECRAWL_CATALOG="false"
.\.venv\Scripts\python.exe -m evals.metrics
.\scripts\preview.ps1 -Test
.\.venv\Scripts\python.exe -m evals.browser_memory
```

The metrics command tests routing on repeated and distinct queries, refusal decisions and gap signals under a fixed policy fixture. Its calibration set is small. Its results are not measured live performance. The browser memory check uses synthetic Firecrawl responses. It withholds a slow response until the browser displays the fast one, tests a strict price boundary, follows an ordinal across requests, and checks that a new chat cannot inherit the previous subject.

For a live check, search for a product, request a premium one under 10k and inspect the subject in the progress message. A price of exactly 10,000 should be excluded. Premium is a search preference, never a quality guarantee. Check the seller before buying. Use a test store to review a missing policy, run release checks, publish, rephrase the question, roll back and ask again. Never publish synthetic policies to a real store.

## Optional services

No external database, SSO or Redis is required for the temporary demo. With the Neon credential installed the normal preview retains lessons between restarts. See [Neon development storage](neon-development.md). Keep secrets out of the browser, logs and git.

- For local configured mode use the existing SQLite default and run `.\scripts\dev.ps1 -Rebuild` without preview switches. The default ports are 3000, 3001 and 8000. Check the configured origins first. This is a different database from preview.
- For an Auth0 test, create a Regular Web Application. Register http://localhost:8000/api/v1/auth/oidc/callback for the configured API. Use the exact OIDC issuer including any trailing slash, RS256, code flow, PKCE and client secret POST. Populate OIDC_ISSUER, OIDC_CLIENT_ID, OIDC_CLIENT_SECRET, OIDC_TENANT and OIDC_ACCOUNTS on the server. Each account key must be the exact verified subject and its value the pre-provisioned numeric user ID for that tenant. Do not infer roles from an email address. For the persistent preview, follow the [separate Auth0 setup](neon-development.md). Verify MFA claims before any public use. A free account alone does not establish MFA support.
- For public storage, create a separate Neon development project first. Use a migration role for schema changes and a distinct restricted runtime role. Verify TLS, vector support, migrations, row policies and deletion and recovery on test data first. Public startup requires active row security on tenant tables and refuses bypass roles. Confirm cross-tenant isolation with real Postgres before enabling access.
- Redis is not wired into this build. Keep single-process coordination local for the demo. Multiple workers would need a shared rate limiter and coordination, with separate isolation tests.

See [Portal guide](portal-guide.md), [Auth0 settings](https://auth0.com/docs/get-started/applications/application-settings), [Auth0 MFA claims](https://auth0.com/docs/secure/multi-factor-authentication/step-up-authentication/configure-step-up-authentication-for-web-apps) and [Neon connections](https://neon.com/docs/get-started/connect-neon).
