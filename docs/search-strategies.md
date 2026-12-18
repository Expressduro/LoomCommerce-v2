# Teaching a search strategy

A search hint supplies a reviewed reply after the same filters find nothing. A strategy changes a future catalog request and inspects the returned listings. The model weights stay fixed. Historical hints keep their original scope.

## Try it locally

1. Sign in to the [storefront](http://localhost:3460) and the [review console](http://localhost:3461) using separate browser profiles if needed.
2. Open **Needs answer** and inspect an unsuccessful product search. The editor needs a search miss. A service failure or payment refusal cannot create a strategy. If a live query already returns products it may have no queue entry.
3. Check **Teach a reusable search strategy**. Describe the condition, additional search feature and measurement. Choose **Suggest fields from guidance** to request a draft from the configured model, or fill the fields directly. The suggestion sends the question and reviewer guidance to the model. Do not include secrets or personal data.
4. Review the fields below. List equivalent products separated by commas. Choose one numeric range with a unit or a list of equivalent condition phrases. Do not enter a price or colour as an added feature.
5. Preview and inspect the actual replies, scope controls, regression counts and safety results. Follow the approval and conflict checks before publishing. Only approved releases affect shoppers. Use **Knowledge base** to roll back.

| Field | Recipient example | Numeric example | Usage example |
| --- | --- | --- | --- |
| Equivalent products | bag, backpack | desk, workstation | headphones, earbuds |
| Condition label | recipient age | user height | travel use |
| Unit | years | cm | leave blank |
| Minimum and maximum | 13 and 17 | 160 and 185 | leave blank |
| Condition phrases | leave blank | leave blank | commuting, train travel |
| Add these search terms | adjustable | adjustable | wireless |
| Measurement to check | capacity | height range | battery life |
| Accepted measurement units | L, litres | cm | hours, h |

The reviewer defines the ranges. These examples do not certify fit or suitability. A listed measurement is evidence from a title or description, which may refer to a variant. Confirm it with the seller. A missing measurement stays unverified.

## How to check transfer

The held-out integration test starts with an unsuccessful red college bag query. A different session asks for a blue backpack for a 16-year-old daughter. It checks the outgoing query, a fresh product, capacity evidence and the uncertainty statement. It also checks new budgets, Hinglish, an adult, a different product, a payment request and rollback.

| Offline comparison on the transfer question | Added the reviewed feature to the tool query | Explained measurement and uncertainty |
| --- | --- | --- |
| No lesson | No | No |
| Guidance appended to the assembled prompt | No | No |
| Published structured strategy | Yes | Yes |

This compares the same deterministic shopping path with synthetic listings. Tool selection happens before the assembled answer prompt. The comparison illustrates where the action changes. It cannot rank live LLMs or establish a percentage improvement across real shoppers.

## Evaluation boundaries

The preview replays all 177 dataset rows with and without the candidate in transient SQLite. The current set has 177 distinct questions after folding case. A previously passing row that fails blocks publication. Existing baseline failures remain visible. This measures behavior preservation. The separate transfer tests inspect results beyond retrieval. Model proposals are mocked in tests.

The system depends on approved product names, unit spellings and condition phrases. It abstains when multiple strategies compete. It supports one condition per strategy and numerical evidence in listing text. It does not infer arbitrary synonyms, certify safety, place orders, process payments or automatically widen existing lessons. A reviewed strategy can guide a new search even when the seller inventory changes.

## Reproduce from the repository root

```powershell
.\.venv\Scripts\python.exe -m pytest tests/unit tests/security tests/integration -q -o "addopts="
```

With the local preview stopped and both isolated frontend builds prepared, run the synthetic browser suite.

```powershell
.\.venv\Scripts\python.exe scripts/check_demo.py --preview --local-only
```

See [the transfer and live planning evaluation](learning-validation.md) for measured results and limitations.
