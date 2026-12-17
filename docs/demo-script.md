# Learning journey

## Start a clean local demonstration

In PowerShell, from the repository root, run the commands below. Use the existing Python environment and compiled Next.js applications. Add the -Rebuild switch after changing frontend code.

```powershell
.\scripts\dev.ps1 -Offline
```

The offline launcher requires free ports 3000, 3001 and 8000. It creates a temporary SQLite database, uses a synthetic store and turns off external providers and SSO. Keep the terminal open. Press Enter there to stop the three services and discard this session. To use the configured database and providers instead, omit -Offline. That mode can incur costs. Keep real credentials out of screen shares.

Open [Shopper](http://localhost:3000) and [Staff](http://localhost:3001) in two tabs of the same browser. Use localhost consistently. The local demo fills in the synthetic credentials. Staff roles include admin, reviewer and read-only viewer. A login from the other portal routes to the account's actual role. Each portal signs out independently.

## A four-minute walkthrough

1. **Find a product.** Sign in as Priya. Ask “Show white sneakers under ₹3,000”. Select Field Runner White Sneakers sold by Northline. Show the price and stock from the catalog.
2. **Capture an unknown.** Ask “If the size doesn't fit, can I exchange it, and who pays for pickup?” Show the fallback and the support options. The store records handoff and notification requests as tickets. No external support team or email provider is connected in this demo.
3. **Review the evidence.** Sign into the staff portal or press Refresh. Open Needs answer, then Inspect & Resolve. Expand Recent conversation to show the redacted context. Keep the seller Northline and category Footwear. Use this sample policy only in the demo.

   > Size exchanges are accepted within 14 days of delivery. Pickup is free for Northline Footwear.

4. **Check and publish.** Choose Extract Lesson & Preview. Review the positive cases, different seller, different category and expiry checks. Show shadow replay if desired. Publish after the checks pass. High-risk changes need an independent reviewer. Do not use the 20% canary to guarantee an answer in one particular conversation.
5. **Prove reuse.** Keep the same product selected. Ask “Shoe chota nikla toh badal sakte hain? Extra paisa lagega?” Show the answer and knowledge ID. Type “Can I exchange these shoes if they do not fit?” and choose Run voice transcript. This exercises the voice pipeline after transcription. Switch to a Daymark item to show the boundary.
6. **Reverse it.** Open Knowledge base and roll back the Northline lesson. Select Field Runner again and repeat the question. The scoped answer should disappear. Show the audit log.
