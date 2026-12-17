# ADR-002: Governed Learning Pipeline Instead of Prompt Append

- **Context**: Appending resolved Q&As to the system prompt bloats token usage, adds latency, creates conflicting instructions, and risks breaking unrelated queries.
- **Decision**: Route failures through `triage -> cluster -> admin resolve -> structured extraction -> conflict check -> auto test generation -> 6 release gates -> shadow/canary -> active/rollback`, storing facts in `knowledge_entries`, cross-cutting procedures in `behavior_rules`, and tone examples in `examples`.
- **Consequences**: Core prompt stays under 1,200 tokens indefinitely (`experiment_11_4.py`), every policy answer cites `[K:<id>]`, and any bad entry can be rolled back in one click with affected conversation IDs identified.
