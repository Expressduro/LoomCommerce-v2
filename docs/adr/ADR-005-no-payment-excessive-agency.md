# ADR-005: Read-Only Tools + Purchase Links (No Payment Execution)

- **Context**: OWASP LLM06 (Excessive Agency) warns against giving LLM agents direct payment/order-execution authority.
- **Decision**: Tools (`search_products`, `get_product`, `compare_products`, `check_policy`, `report_gap`, `create_purchase_link`, `handoff_to_human`) never accept payments or place orders; purchase links are validated against an allowlist of seller domains, and order requests route to `TOOL_MISSING`.
- **Consequences**: Eliminates payment-agency risk while creating a realistic capability-gap stream for the engineering backlog.
