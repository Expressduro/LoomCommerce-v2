---
name: add-eval-case
description: Use when adding or editing eval cases or golden-set entries. Do not use for unit tests.
---
1. Add the case to `evals/datasets/golden_set.jsonl` with tags (`critical` or `normal`, `channel`: `chat|voice`, `language`: `en|hi|hinglish`).
2. Include at least one paraphrase and one negative control where applicable.
3. Run `python evals/metrics.py` (or `make evals`) and confirm all CI thresholds still hold without lowering any gate target.
