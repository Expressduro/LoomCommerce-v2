# Runbook: Suspected Prompt Injection or Learning Poisoning Incident

1. **Detection**: Unusual high-risk publish volume alert (`loom_high_risk_publishes_total > 5/hr`) or suspicious text inside `gap_clusters` / `audit_log`.
2. **Containment**:
   - Disable compromised staff account (`enabled = false` in `users`).
   - Roll back any unauthorised `knowledge_entries` via `POST /api/admin/v1/knowledge/{id}/rollback`.
   - Rotate `JWT_SECRET` and affected provider API keys.
3. **Verification**: Run `pytest tests/security` and inspect `audit_log` before/after snapshots.
