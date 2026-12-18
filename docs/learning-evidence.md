# Learning evidence · December 2026

[One-slide summary](learning-summary.html) · [Offline tester form](tester-form.html)

## What changed for shoppers

The existing product strategy can modify a live search. A second lesson now checks an elapsed delivery time against a reviewed return policy. In the review queue, choose a returns question for a known seller and category. Check **Check days since delivery** and supply a sourced policy starting with wording such as “Returns are accepted within 14 days of delivery” followed by its conditions. Use the actual seller's window. Preview, evaluate and publish through the existing release process.

The integration test uses a fictional 14-day policy. A shopper asking about a return after 5 days gets an inside-window explanation, at 14 days a cutoff warning and at 21 days an outside-window explanation. The policy conditions remain visible. The calculation requires one cited policy, seller and category scope, and explicit elapsed days. It cannot authorize a refund. Tests cover rejection of invalid scope, seller isolation and rollback. Relative dates, unusual phrasing and ambiguous durations remain limitations. Rules use constrained parsing and reviewer choices. No model weights are updated.

The three reported recipient phrasings (“just turned 16”, “son 15 yrs”, “ladka 15 ka hai”) are now regression examples. They no longer qualify as unseen evidence.

## Live planning experiment

Each cell gives **correct action / correct full plan**, each out of 36. Actions are apply, clarify or skip. Full plans also check expected search words and budget where applicable.

| Groq model | No lesson | Prompt appendix | Reviewed strategy |
|---|---:|---:|---:|
| GPT-OSS 20B | 13 / 11 | 31 / 16 | 36 / 35 |
| GPT-OSS 120B | 10 / 8 | 34 / 21 | 24 / 24 |

[Cases](../evals/datasets/paired_live.json) · [Per-case scores](../evals/results/paired_live.json)

Both models received the same 36 synthetic cases in three shuffled batches of 12, including the earlier pilot cases. Baseline and reviewed processing share the same model outputs. The prompt arm gets a separate call with the lesson appended. The reviewed arm also uses server-side validation and constraint parsing. This compares whole planning approaches. It cannot isolate the effect of memory. It measures neither shopper satisfaction nor final answer quality.

One 120B batch returned zero usable plans for the shared call. All 12 counted as misses in both affected arms. The prompt arm did better on actions on that model. The reviewed approach gave more complete plans on both in this run. Batching correlates errors and the models share a family. Earlier OpenRouter trials hit throttling, timeouts or unusable output. Those format trials are separate from this Groq comparison. Keep invalid outputs in the denominator.

Run `python -m evals.paired_live --run-live-groq` only with authorized quota. Completed batches are cached in the results file. Use a separate clean copy with the results file archived for a fresh measurement. The runner sends synthetic tasks only.

## Accumulating lessons

| Active lessons | Core / peak estimated tokens | Median / p95 ms | Fixed checks | Prior failures |
|---:|---:|---:|---:|---:|
| 5 | 568 / 629 | 9.81 / 15.06 | 48/48 | — |
| 20 | 568 / 629 | 10.31 / 16.09 | 48/48 | 0/5 |
| 50 | 568 / 629 | 8.51 / 13.52 | 48/48 | 0/20 |
| 100 | 568 / 629 | 8.93 / 16.37 | 48/48 | 0/50 |

Run `python -m evals.accumulation`. [Recorded results](../evals/results/accumulation.json). The run inserts synthetic active lessons incrementally into disposable SQLite and exercises the orchestrator. It checks every active lesson and repeats eight fixed scenarios six times per checkpoint. All 100 active checks passed at the final checkpoint. This measures a small set of rule shapes across seller scopes. It excludes network and model latency, concurrent users and the cost of individually publishing 100 lessons. Prompt estimates stayed constant here. Latency varied.

## Independent evaluation is pending

Give the blank offline form to 5–10 independent adult testers. Ask each to write ten requests without AI assistance or seeing the test cases. Use fictional details only. Each person downloads a consented JSON file locally and returns it privately. No automatic upload occurs.

Keep only redacted, consented `shopping-*.json` files in `data/tester-study/`. Freeze the code and rubric before seeing the responses. From the project root run `python -m evals.blind_study` once. Preserve first-score.json with the code revision. The scorer rejects duplicate forms and refuses to overwrite the first score. It measures offline decisions and applicable query filters on 50–100 requests. A filename guard cannot prove independence. Keep later tuning separate and delete private responses when no longer needed.

## Reproduction

Use the project virtual environment. Run `python -m pytest tests/unit tests/security tests/integration` and, with local preview builds ready, `python scripts/check_demo.py --preview --local-only` with LOOM_TEST_PAIRING=1. The latter separates the return journey into a fresh store to keep the suite within the normal request quota.
