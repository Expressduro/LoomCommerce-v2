# General shopping preview

Start `.\scripts\preview.ps1` from the project root. The shopper is at http://localhost:3460 and staff at http://localhost:3461. Use -Temporary for a disposable database. Keep it running while showing a published lesson. Do not expose these demo credentials on a public network.

## Walkthrough

1. Sign in to the storefront. Search for “Bags under ₹3,500” and then “Only under ₹2,500”. Check the selected variant and price against the seller page.
2. Try “Books under ₹500”, “Show electronics under ₹3,000”, “clothes”, “bottles” or a specific title. Listings come from independent INR storefronts. Availability and prices can change. The preview neither takes payment nor places orders.
3. Ask “How do I choose a backpack?” for buying guidance. The interactive preview can send this question to Groq. If cloud advice is disabled, blocked or unavailable, a general checklist appears. Treat this guidance as general information. Use the product cards for seller facts.
4. Select a specific product. Ask a policy question for which you have verified documentation. If the agent lacks evidence, inspect the unanswered question in the staff portal. Use a verified answer, preview the release checks and publish only if all six pass.
5. Ask the question again on the same listing in chat and voice. Verify the citation. Choose an unrelated seller, check that the previous answer is absent, then roll back and repeat the original question.

## Firecrawl web search

With ENABLE_FIRECRAWL_CATALOG=true, the interactive launcher reads FIRECRAWL_API_KEY on the API server. The shopper and voice paths use the same search tool. It sends a short product phrase and optional filters to Firecrawl v2 Search, requests up to four Indian web results with page HTML, and extracts matching INR offers from structured product data or a single product card. No store list or saved demo products are used in this mode. A blank homepage costs no search credits.

The adapter caches results for five minutes in memory and keeps selected products for thirty minutes. Firecrawl may serve a page up to fifteen minutes old. Confirm prices and availability at the source. Search uses credits and some pages are inaccessible, have no parseable price, or omit variants. Only matching priced results are displayed. Open source links are external pages. Order placement is disabled and the purchase-link tool still enforces the existing approved-domain policy. Avoid including personal information in searches.

The -LocalOnly preview and -Test run keep cloud provider keys disabled and use the separate retailer feed path. These modes exercise the local catalog, not open web search. Automated web search tests use mocked HTTP responses. The demo database and search cache are disposable. Do not expose the preview publicly.
