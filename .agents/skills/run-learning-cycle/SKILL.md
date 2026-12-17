---
name: run-learning-cycle
description: Use to simulate a gap, resolve it, extract the lesson, run the 6 release gates, and inspect the report locally.
---
1. Run `python scripts/seed.py` to ensure synthetic tenant and catalog exist.
2. Trigger a gap via customer turn or `python -m learning.worker --simulate-exchange-demo`.
3. Verify triage -> cluster -> draft -> extract -> conflict check -> test gen -> 6 gates -> shadow -> canary -> activate -> rollback.
4. Print gate scores and verify prompt token count did not grow.
