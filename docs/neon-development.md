# Neon development storage

Use `.\scripts\preview.ps1` on the configured Windows account. The terminal reports the storage mode. Open [Shopper](http://localhost:3460), [Admin](http://localhost:3461) or [Health](http://localhost:8460/health). Press Enter in the hosting terminal to stop. Conversations, feedback, review queues, lessons, tests and audit records persist. Authentication tokens and cached product cards may expire or reset. Use synthetic data only.

## Deployment boundary

- Use a dedicated Neon development branch and the database `neondb`. Keep demo data separate from production.
- Copy `.env.preview.example` to `.env.preview` in the repository root. Set NEON_HOST to the hostname only and NEON_BRANCH to the branch ID. For optional Google sign-in set AUTH0_ISSUER to the HTTPS Auth0 tenant URL with a trailing slash, AUTH0_CLIENT_ID to the application ID and ADMIN_EMAIL_SHA256 to the lowercase SHA-256 hex digest of the trimmed lowercase staff email. Leave all three blank for database-only use. Keep both credentials in the Windows store.
- The preview reads a Windows DPAPI credential for `loom_runtime` from the current user's LocalAppData LoomCommerce directory. The API child alone uses the decrypted password. There is no owner password in the project. The account requires the exact branch, verified TLS, the demo tenant and row security. The ordinary configured server in scripts/dev.ps1 still uses its own environment settings.
- If the credential file is absent the launcher announces temporary storage. With an installed credential, a failed Neon connection stops startup. Use `.\scripts\preview.ps1 -Temporary` for intentional disposable SQLite operation or `.\scripts\preview.ps1 -Test` for isolated tests. Stop the running preview before switching.
- To verify access from a second process run `.\.venv\Scripts\python.exe -m scripts.check_neon`. It prints counts, checks that another tenant cannot see or insert records, then rolls back. It prints no credentials or message bodies.
- Provision another Windows account only with the development runtime password, using `.\.venv\Scripts\python.exe -m scripts.neon_local` in a trusted terminal. Never enter the database owner's password there.
- Schema revision 0003_pilot includes seven public and ten admin application tables. The vector extension is available. Existing lesson embeddings still use the application's JSON representation. Future migrations require a separate migration identity. Use a fresh non-demo database, restricted roles, external identity, MFA and secure origins before public deployment.
- Initial browser validation writes synthetic demo records. A rolled-back lesson is retained for audit. Keep the old SQLite backup private and outside version control.

## Auth0 development sign-in

Start the persistent preview as usual. Staff use [Auth0 with Google](http://localhost:3461). Only the designated verified Google account may access the local admin account. Other verified Auth0 subjects get separate shopper profiles. In the [shopper portal](http://localhost:3460), register with email and password or use a shopper Google account. Keep using the same sign-in method to reopen that profile’s chats. Profiles are never merged based on an email match.

To enable staff passwords in this preview, sign in with the designated Google account. Within five minutes open **Password & MFA**, enter the verified email and a unique password of at least 15 characters, then add the private key to an authenticator. Enter its code and select **Verify & Enable**. Previous sessions are revoked. Use a fresh code for each sign-in, including Google. Retain secure access to the authenticator. There is no self-service recovery flow.  Portal sign-out revokes the local session only. Use Google account switching or a separate browser profile when testing identities.

Create an Auth0 Regular Web Application. Its callback is exactly `http://localhost:8460/api/v1/auth/oidc/callback`. The API handles code exchange with PKCE. The preview stores an encrypted per-user credential in the Windows LocalAppData LoomCommerce directory. To provision a new Windows account with the same configuration, run `./.venv/Scripts/python.exe -m scripts.auth0_local` from the project and paste the matching client secret into the masked form. Never commit secrets. The admin email is matched by digest in the preview launcher. Neon stores an alias derived from the issuer and subject for each SSO user.

Check that the startup log reports Auth0 enabled. Temporary test runs use local credentials. This preview is loopback-only and includes synthetic shopper accounts. Production requires separate credentials, secure origins, pre-provisioned staff and provider MFA.
