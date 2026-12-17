# Runbook: Bad Knowledge Entry Reaching Customers (Rollback)

1. **Identify Entry ID**: Locate the cited `[K:<id>]` in customer report or Admin Console -> Knowledge base / Releases & evals.
2. **Immediate Rollback**: Click **Rollback** in Admin Console (or `POST /api/admin/v1/knowledge/{entry_id}/rollback`).
   - Entry status immediately becomes `retired`.
   - Any predecessor entry referenced by `supersedes_id` is restored to `active`.
   - Retrieval cache is invalidated immediately.
3. **Audit Affected Conversations**: The rollback response and `audit_log.after_json.affected_conversations` return every `conversation_id` where `[K:<id>]` was cited so support can proactively follow up.
4. **Root Cause**: Add the missed edge case to `evals/datasets/golden_set.jsonl` before drafting a corrected version.
