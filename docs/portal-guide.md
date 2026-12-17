# LoomCommerce v2 | Portal and demo guide

## Local preview

From the project root, run `.\scripts\preview.ps1` for [Shopper](http://localhost:3460) and [Staff](http://localhost:3461). The normal preview uses [Neon development storage](neon-development.md) when configured for this Windows user. Use -Temporary for a disposable local database. Stop with Enter before changing modes.

The interactive retailer preview uses the server's configured Deepgram key for Nova-3 transcription and English Aura-2 playback. Unclear speech can also go to Groq Whisper. English audio can fall back to Vosk. Recording sends audio to configured providers and may consume credits. Disable Voice Replies to skip speech synthesis. For offline speech, run `.\scripts\preview.ps1 -LocalOnly`. Product feeds still require internet. Automated -Test runs disable external speech and use synthetic test data.


## Start a clean local demonstration

In PowerShell, from the repository root, run the commands below. Use the existing Python environment and compiled Next.js applications. Add the -Rebuild switch after changing frontend code.

```powershell
.\scripts\dev.ps1 -Retailer
```

The retailer demo uses a temporary database, local accounts, Campus Shoes footwear and selected Snitch T-shirts. The seller supplies the product photos, prices and available variants. The cache lasts two minutes. Only part of the seller's collection is indexed. Check the linked seller page before buying. For a voice demo without API keys, type a question and choose Run voice transcript. The browser reads the answer aloud if voice playback is available. Vosk is the last English fallback when installed under data/vosk-model-small-en-us-0.15. In configured mode set LOCAL_SPEECH_MODEL to its absolute folder. The server sends recordings to the configured speech providers in cloud mode.

Use -Offline instead for synthetic fixtures. The offline launcher requires free ports 3000, 3001 and 8000. It creates a temporary SQLite database, uses a synthetic store and turns off external providers and SSO. Keep the terminal open. Press Enter there to stop the three services and discard this session. To use the configured database and providers instead, omit -Offline. That mode can incur costs. Keep real credentials out of screen shares.

Open [Shopper](http://localhost:3000) and [Staff](http://localhost:3001) in two tabs of the same browser. Use localhost consistently. The local demo fills in the synthetic credentials. Staff roles include admin, reviewer and read-only viewer. A login from the other portal routes to the account's actual role. Each portal signs out independently.

## A four-minute walkthrough

1. **Find a product.** Sign in as Priya. Ask “Show white sneakers under ₹3,000”. Select a Campus Shoes sneaker from the results. Show the price and stock from the catalog.
2. **Capture an unknown.** Ask “If the size doesn't fit, can I exchange it, and who pays for pickup?” Show the fallback and the support options. The store records handoff and notification requests as tickets. No external support team or email provider is connected in this demo.
3. **Review the evidence.** Sign into the staff portal or press Refresh. Open Needs answer, then Inspect & Resolve. Expand Recent conversation to show the redacted context. Keep the selected seller and category. Verify the current exchange terms on the official Campus Shoes FAQ before approving. The following example avoids guessing an unconfirmed pickup charge.

   > Campus Shoes arranges pickup for exchanges. Keep the shoes unused with tags, original packaging and invoice. Confirm any pickup fee with the seller.

4. **Check and publish.** Choose Extract Lesson & Preview. Review the positive cases, different seller, different category and expiry checks. Show shadow replay if desired. Publish after the checks pass. High-risk changes need an independent reviewer. Do not use the 20% canary to guarantee an answer in one particular conversation.
5. **Prove reuse.** Keep the same product selected. Ask “Shoe chota nikla toh badal sakte hain? Extra paisa lagega?” Show the answer and knowledge ID. Type “Can I exchange these shoes if they do not fit?” and choose Run voice transcript. This exercises the voice pipeline after transcription. Use Speak with English selected and ask again. Ask about warranty to test the boundary.
6. **Reverse it.** Open Knowledge base and roll back the lesson. Select the same shoe again and repeat the question. The scoped answer should disappear. Show the audit log.

## Connect a real identity provider

Use a confidential OpenID Connect application supporting RS256, HTTPS discovery, client_secret_post and authorization code with S256 PKCE. Register the exact callback URL formed by API_PUBLIC_URL plus /api/v1/auth/oidc/callback. For local configuration this is http://localhost:8000/api/v1/auth/oidc/callback. Configure the server variables in .env.example through your secret manager. Do not copy over an existing .env.

Set OIDC_ISSUER to the exact issuer, OIDC_CLIENT_ID and OIDC_CLIENT_SECRET to the provider credentials and OIDC_TENANT to one provisioned store. OIDC_ACCOUNTS is a JSON object mapping immutable provider subject strings to existing numeric user IDs in that store. Confirm each binding with the identity administrator. Never infer elevated privileges from an email domain or a browser-supplied role. Run in configured mode and restart the API. The SSO button appears when the settings are complete. Local TOTP users sign in with their password and code in the local demo. Public staff access requires the external identity provider to assert MFA in the signed amr array.

The API validates issuer, audience, signature, expiration, nonce and one-use state. It issues short-lived HttpOnly cookies per portal and keeps only digests server-side. Browser requests require the exact configured Origin. Command-line shoppers without Origin retain bearer login. Staff password login is disabled outside local mode. An API logout ends the local portal session. Provider-wide single logout is outside this implementation.

## Verification and release limits

Run the following from the project root while the demo is stopped.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts/check_demo.py
```

The first command skips browser cases. The second starts fresh services and runs them in headless Edge. The review tests cover release controls, seller and category boundaries, follow-ups, mixed catalog requests, redaction paths, permissions, revocation, MFA and signed mock OIDC responses. The dashboard experiment uses synthetic fixtures. Some baseline numbers are simulated. The core prompt count excludes retrieved context and history.

Before using real customer data, use a fresh non-local database without demo users, managed secrets, TLS and distinct same-site origins. Configure NEXT_PUBLIC_API_URL for both frontend builds. Verify provider callbacks, session expiry, microphone consent, real speech recognition, interruption, external catalog data and notification delivery. Exercise Postgres migrations and tenant isolation, backup recovery, retention and deletion of derived material, concurrent release operations and sustained load. The local tests establish prototype behavior only. Anonymised clusters and approved material remain after conversation deletion and require a separate retention policy.
