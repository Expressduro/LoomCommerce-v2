# Learning validation, 18 December 2026

## What changes after review

A published strategy can add a search feature and check a measurement on fresh listings. The reviewer remains responsible for the product scope, condition and action. A draft can be generated from guidance. Saving a reply alone does not create a strategy or retrain the model.

The planner extracts product, colour, budget, recipient evidence, exact age and indirect age wording in the same tool call. The server checks those fields against the shopper's words. The offline parser also runs without a model. A grade does not establish age and the word “teenager” can include 18 and 19. When an applicable product has an indirect or conflicting age, the agent asks for one age before searching. Its next turn can reuse the product and price constraints in that conversation. A new recipient resets the previous age. Suitability remains unverified.

## Transfer and regression

The 56-case file contains 30 positive requests, 10 requiring clarification and 16 controls. It includes English, Hinglish, spelling errors, prices, measurements and family relationships. The score checks the action, and for positive cases the age and exact parsed search including feature, budget and product. The baseline used the matcher at b9480f4 before edits. The same file became a development regression suite after the first measurement.

| Offline check | First measurement | Final rerun |
| --- | ---: | ---: |
| Transfer cases | 25/56 | 56/56 |
| Separate holdout | 14/16 | 16/16 |

The holdout was added after the first suite passed. Its first two failures were a missing extended relationship and colour word order. Both files have now informed fixes. Only the first holdout measurement estimates performance on unseen examples. The tests exercise matching and query construction, not the whole shopping experience.

The release set has 177 distinct questions after removing repeated and numbered copies. The CI routing check passed all 177. The release gate separately replays before and after a candidate and blocks newly failing rows. A passing route alone does not establish correct product recommendations. Integration tests check final responses, seller evidence, conversation state, refusal boundaries and rollback with synthetic products.

## Free live-model experiment

The model was nvidia/nemotron-3.5-super-vl:free via OpenRouter. Each arm got one batch of the same twelve synthetic shopping requests at temperature zero. Five require the reviewed strategy, two require clarification and five are controls. The baseline has no lesson. The prompt arm receives a written policy. The reviewed arm receives the baseline prompt and applies the validated strategy in code. A complete plan needs the right action, product terms, requested colour and inclusive price ceiling. Invalid outputs count as misses. No shopper data, purchases, paid model, or retail requests were used.

| Arm | Correct action | Complete plan |
| --- | ---: | ---: |
| No lesson | 5/12 | 5/12 |
| Prompt appendix | 12/12 | 8/12 |
| Reviewed strategy | 11/12 | 11/12 |

The reviewed arm failed validation on the 15-inch laptop bag. That case needs a dimension, not an inferred recipient age. The production planner now rejects a dropped measurement and falls back to the original request. The reported score was kept unchanged. The prompt arm made more correct action choices but lost points on full constraints. This is a small live planning experiment with synthetic inputs. It does not measure seller availability, answer quality for real customers, runtime latency per shopper or long-term lift. The live adapter checks the strategy directly and does not run the full storefront.

An earlier pilot named the adjustable feature in the common prompt. It scored 7, 10 and 10 complete plans respectively. Its results are retained separately because that wording cues the baseline. Neither run should be treated as a statistical comparison.

## Reproduction

Run from the repository root with the project environment active.

- `python -m evals.recipient_transfer` scores the offline transfer cases.
- `python -m evals.metrics` runs the isolated routing and safety gates.
- `python -m pytest tests/unit tests/integration tests/security` exercises server behavior.
- `python -m evals.live_planner --free-model nvidia/nemotron-3.5-super-vl:free` is optional. It uses an OpenRouter key and free quota, sends only synthetic tasks and overwrites the latest live results. Availability and outputs may change.

Remaining limits include one condition per strategy, a controlled product vocabulary, imperfect fallback parsing and conservative matching for text replies. The model cannot publish a lesson or authorize transactions.
